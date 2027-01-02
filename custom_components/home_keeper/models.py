"""Task model helpers for Home Keeper.

A task is stored as a plain ``dict`` (JSON-serializable) so it round-trips through
the HA ``Store`` helper and the websocket/service APIs without any conversion. This
module centralizes construction, validation, and normalization of those dicts. It
imports the recurrence engine but nothing from Home Assistant, keeping it
unit-testable.
"""

from __future__ import annotations

import calendar as _calendar
import math
import uuid
from collections.abc import Iterable
from datetime import UTC, datetime, time, timedelta, tzinfo
from typing import Any

from . import automatic_skip, due_cause, lifecycle, recurrence, schedule_edit
from .const import (
    COMPLETION_DETAIL_MODES,
    COMPLETION_DETAIL_NONE,
    COMPLETION_DETAIL_REQUIRED,
    COMPLETION_METADATA_FIELDS,
    FREQ_MONTHLY,
    FREQS,
    MAX_ENTITY_ID_LEN,
    MAX_EXTERNAL_ID_LEN,
    MAX_INTERVAL,
    MAX_MOVED_OCCURRENCES,
    MAX_SEASON_WINDOWS,
    MAX_SENSOR_STATE_LEN,
    MAX_SENSOR_TEMPLATE_LEN,
    MAX_SENSOR_UNIT_LEN,
    MAX_SNOOZE_HOURS,
    MAX_STEP_ID_LEN,
    MAX_STEP_TEXT_LEN,
    MAX_TASK_STEPS,
    MAX_URL_LEN,
    REC_FIXED,
    REC_FLOATING,
    REC_ONE_OFF,
    REC_SENSOR,
    REC_TRIGGERED,
    REC_USE,
    RECURRENCE_TYPES,
    SENSOR_COMBINATOR_ANY,
    SENSOR_COMBINATORS,
    SENSOR_COMPARISONS,
    SENSOR_MODE_AVAILABILITY,
    SENSOR_MODE_STATE,
    SENSOR_MODE_THRESHOLD,
    SENSOR_MODE_USAGE,
    SENSOR_MODES,
    UNITS,
)
from .steps import settled as settled_steps

# Binding fields that only mean anything for a ``usage`` meter. The edge-driven modes
# (``threshold``, ``state``) reject them rather than storing a setting that never
# applies.
USAGE_ONLY_SENSOR_FIELDS = ("also_every", "combinator", "unit", "target", "baseline")
# The mirror of the tuple above: the fields only an edge-driven mode reads.
EDGE_ONLY_SENSOR_FIELDS = ("for_seconds", "clear_on_recover")


class TaskValidationError(ValueError):
    """Raised when task input fails validation."""


def check_datetime(value: datetime, field: str) -> datetime:
    """Return *value*, or raise ``TaskValidationError`` if it is outside the window.

    The window is ``recurrence.DATETIME_MIN`` to ``recurrence.DATETIME_MAX``, after
    conversion to UTC. Every write of a task datetime goes through this check, so
    the date math that reads a stored value cannot go past year 9999.
    """
    if not recurrence.in_window(value):
        raise TaskValidationError(
            f"{field} must be between {recurrence.DATETIME_MIN.year} and "
            f"{recurrence.DATETIME_MAX.year} UTC, got {value.isoformat()}"
        )
    return value


#: The top-level task keys that hold 1 ISO datetime.
_TASK_DATETIME_KEYS = (
    "created",
    "next_due",
    "last_completed",
    "anchor",
    "due",
    "deferred_from",
)
#: The task lists of entries, and the keys of an entry that hold 1 ISO datetime.
_TASK_DATETIME_LISTS = {
    "completions": ("ts", "prior_due"),
    "skips": ("ts", "prior_due", automatic_skip.NOT_DONE_BY),
    "moved_occurrences": ("from", "to"),
}


def _clamped(raw: object, tz: tzinfo) -> str | None:
    """The fixed value for *raw*, or ``None`` if *raw* stays as it is.

    Older builds stored a part date as is, which gave a naive ``last_completed``
    and ``next_due``. A naive value gets *tz*, as each writer does, and is then
    tested against the window. A value outside the window gets the nearest edge.
    """
    if not isinstance(raw, str):
        return None
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        return None
    naive = parsed.tzinfo is None
    if naive:
        parsed = parsed.replace(tzinfo=tz)
    if recurrence.in_window(parsed):
        return parsed.isoformat() if naive else None
    # Compare the instants. A wall time is wrong near an edge: 2199-12-31 23:00 at
    # UTC-2 is after the top edge. Python compares 2 aware datetimes without a
    # conversion to UTC, so this comparison does not overflow where astimezone does.
    if parsed >= recurrence.DATETIME_MAX:
        return (recurrence.DATETIME_MAX - timedelta(seconds=1)).isoformat()
    return recurrence.DATETIME_MIN.isoformat()


def clamp_task_datetimes(task: dict[str, Any], *, tz: tzinfo) -> list[str]:
    """Fix each stored datetime of *task* that is naive or outside the window.

    The store calls this on load with Home Assistant's zone as *tz*, so a value that
    an older version accepted cannot stop setup. A naive value gets *tz*. A value
    outside the window moves to its nearest edge. A value that is not an ISO
    datetime stays as it is. Returns the task keys that changed.
    """
    changed: list[str] = []
    for key in _TASK_DATETIME_KEYS:
        edge = _clamped(task.get(key), tz)
        if edge is not None:
            task[key] = edge
            changed.append(key)
    for key, entry_keys in _TASK_DATETIME_LISTS.items():
        entries = task.get(key)
        if not isinstance(entries, list):
            continue
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            for entry_key in entry_keys:
                edge = _clamped(entry.get(entry_key), tz)
                if edge is not None:
                    entry[entry_key] = edge
                    if key not in changed:
                        changed.append(key)
    return changed


class StoreClosedError(RuntimeError):
    """A write reached a store that an unload closed (X02-2).

    A reload builds a new store that loads the file again. A pass that started
    before the unload still holds the old store, and its save would write the old
    snapshot over the new one. The closed store refuses the save instead.

    Defined here, in the pure core, so the upload view can catch it with no import
    of ``store``. ``store`` imports it from here.
    """


def _finite_float(value: Any, field: str) -> float:
    """Parse *value* to a float, rejecting NaN/Infinity.

    ``float("nan")`` passes every ``<``/``<=`` comparison (all False), so a bare
    ``float()`` would let NaN/inf slip past the range gates and persist — and NaN
    serializes to ``null`` on the JSON round-trip, producing exactly the junk state
    validation exists to prevent. Callers use this instead of ``float()`` for any
    numeric field that is stored.
    """
    try:
        result = float(value)
    except (TypeError, ValueError) as err:
        raise TaskValidationError(f"{field} must be a number") from err
    if not math.isfinite(result):
        raise TaskValidationError(f"{field} must be a finite number")
    return result


def normalize_completion_metadata(
    data: Any, *, allow_reading: bool = False
) -> dict[str, Any]:
    """Clean optional per-completion metadata into a dict of non-empty keys.

    Accepts a mapping with any of ``note`` / ``cost`` / ``photo`` / ``who`` and
    returns only the keys that carry a value: strings are stripped (blanks dropped),
    ``cost`` is coerced to a non-negative ``float``, and ``photo`` / ``who`` are
    opaque id strings (an image-upload id and a ``person`` entity id respectively).
    The result is what gets merged into a completion's history entry, so an empty
    input yields an empty dict (a plain timestamped completion). Pure — no HA imports.

    ``allow_reading`` opts in to the captured ``reading`` key — the bound sensor's
    value at completion time. It is off by default and a disallowed ``reading``
    **raises** rather than being dropped, mirroring :func:`_reject_fields`: silently
    discarding it would let a caller believe a floating task's history recorded a
    meter it has no sensor to read. Unlike ``cost`` there is no ``>= 0`` floor — a
    net-energy or temperature sensor legitimately reads below zero, and
    ``sensor.baseline`` (the number this has to stay comparable with) has none either.
    """
    if not isinstance(data, dict) or not data:
        return {}
    result: dict[str, Any] = {}
    reading = data.get("reading")
    if reading is not None and reading != "":
        if not allow_reading:
            raise TaskValidationError(
                "reading is only valid for a sensor task with a numeric binding"
            )
        result["reading"] = _finite_float(reading, "reading")
    note = str(data.get("note") or "").strip()
    if note:
        result["note"] = note
    cost = data.get("cost")
    if cost is not None and cost != "":
        cost_value = _finite_float(cost, "cost")
        if cost_value < 0:
            raise TaskValidationError("cost must be >= 0")
        result["cost"] = cost_value
    photo = str(data.get("photo") or "").strip()
    if photo:
        # ``photo`` is rendered into an ``href``/``img src`` in the panel, so reject
        # anything that isn't http(s) or a site-relative path (the shape
        # ``ha-picture-upload`` produces) — otherwise a ``javascript:``/``data:`` URI
        # becomes stored XSS the moment someone views the history. Defence-in-depth
        # matches the frontend ``isSafeImageUrl`` guard.
        lowered = photo.lower()
        is_http = lowered.startswith(("http://", "https://"))
        is_site_relative = photo.startswith("/") and not photo.startswith("//")
        if not (is_http or is_site_relative):
            raise TaskValidationError(
                "photo must be an http(s) URL or a site-relative path"
            )
        result["photo"] = _at_most(photo, MAX_URL_LEN, "photo")
    who = str(data.get("who") or "").strip()
    if who:
        result["who"] = _at_most(who, MAX_ENTITY_ID_LEN, "who")
    return result


def normalize_entry_edit_metadata(
    data: Any, *, allow_reading: bool, stored_reading: Any
) -> dict[str, Any]:
    """Clean the metadata for an edit of a logged completion or skip.

    When the task records readings, this is :func:`normalize_completion_metadata`.
    When it does not (its type or sensor mode changed after the entry was logged), the
    entry can still keep the reading it has. An edit form sends that reading back, so a
    reading equal to *stored_reading* is not a change, and an absent one does not
    clear it: the reading box is not shown for this task, so the user cannot mean to
    clear it. Only a new, different reading is refused (F10-1).
    """
    if allow_reading:
        return normalize_completion_metadata(data, allow_reading=True)
    rest = dict(data) if isinstance(data, dict) else {}
    reading = rest.pop("reading", None)
    changed = reading is not None and reading != ""
    if changed and (
        stored_reading is None or _finite_float(reading, "reading") != stored_reading
    ):
        raise TaskValidationError(
            "reading is only valid for a sensor task with a numeric binding"
        )
    result = normalize_completion_metadata(rest)
    if stored_reading is not None:
        result["reading"] = stored_reading
    return result


def task_records_reading(task: Any) -> bool:
    """Whether completing *task* should record the bound sensor's reading.

    True for a sensor task in a **numeric** mode (``usage`` or ``threshold``). A
    ``state`` binding compares a string (``on`` / ``docked``), so there is no number
    to log. This is the single gate for the whole feature — the store consults it
    before capturing, the metadata normalizer before accepting, and the panel before
    offering the field — so widening it later (a future numeric mode) is one line.
    Pure — takes a plain task dict, no HA imports.
    """
    if not isinstance(task, dict) or task.get("recurrence_type") != REC_SENSOR:
        return False
    cfg = task.get("sensor")
    if not isinstance(cfg, dict):
        return False
    return cfg.get("mode", SENSOR_MODE_USAGE) in (
        SENSOR_MODE_USAGE,
        SENSOR_MODE_THRESHOLD,
    )


def normalize_completion_required_fields(value: Any, mode: str) -> list[str]:
    """Normalize a task's ``completion_required_fields`` for capture *mode*.

    Keeps only recognised metadata field names (order-preserving, de-duplicated).
    The list is only meaningful when *mode* is ``required`` — for ``none`` /
    ``optional`` it is forced empty (nothing is mandatory). When ``required`` with no
    explicit list, it defaults to ``["note"]`` so v1's single capture-mode picker has
    a sensible mandatory field; a future per-field editor simply passes its own list.
    """
    if mode != COMPLETION_DETAIL_REQUIRED:
        return []
    # Deliberately the *metadata* list, not COMPLETION_ENTRY_FIELDS: a captured field
    # like ``reading`` is filled in by Home Keeper, so demanding it would gate the
    # completion on something the user was never asked for — and on a task with no
    # sensor bound, on something that can never arrive at all.
    allowed = set(COMPLETION_METADATA_FIELDS)
    result: list[str] = []
    if isinstance(value, (list, tuple)):
        for item in value:
            field = str(item).strip()
            if field in allowed and field not in result:
                result.append(field)
    return result or ["note"]


def _normalize_also_every(data: Any) -> dict[str, Any]:
    """Validate a usage binding's optional time backstop (``{interval, unit}``).

    Same interval/unit rules as a floating task's cadence, so "or every 6 months"
    means exactly what it does everywhere else in Home Keeper.
    """
    if not isinstance(data, dict):
        raise TaskValidationError("sensor.also_every must be a mapping")
    raw_interval = data.get("interval", 1)
    if raw_interval in (None, ""):
        raw_interval = 1
    try:
        interval = int(raw_interval)
    # int() of an infinite float raises OverflowError (B05-6).
    except (TypeError, ValueError, OverflowError) as err:
        raise TaskValidationError(
            "sensor.also_every.interval must be a valid integer"
        ) from err
    if interval < 1:
        raise TaskValidationError("sensor.also_every.interval must be >= 1")
    if interval > MAX_INTERVAL:
        raise TaskValidationError(
            f"sensor.also_every.interval must be <= {MAX_INTERVAL}"
        )
    unit = data.get("unit")
    if unit not in UNITS:
        raise TaskValidationError(f"invalid sensor.also_every.unit: {unit!r}")
    return {"interval": interval, "unit": unit}


MAX_FOR_SECONDS = 365 * 24 * 3600
"""The longest ``for_seconds`` hold a sensor binding can ask for: 1 year."""


def _normalize_for_seconds(data: dict[str, Any]) -> int:
    """Validate the optional ``for_seconds`` hold shared by edge-driven modes.

    ``threshold`` and ``state`` both let a condition be required to *persist* before
    the task arms ("the door has been open for 10 minutes"), so the rule lives here
    rather than in each branch.
    """
    raw_for = data.get("for_seconds") or 0
    try:
        for_seconds = int(raw_for)
    # int() of an infinite float raises OverflowError (B05-6).
    except (TypeError, ValueError, OverflowError) as err:
        raise TaskValidationError("sensor.for_seconds must be an integer") from err
    if for_seconds < 0:
        raise TaskValidationError("sensor.for_seconds must be >= 0")
    # A bound keeps the value inside a 64-bit integer, which the store file can hold,
    # and inside the range of a timedelta (B04-8).
    if for_seconds > MAX_FOR_SECONDS:
        raise TaskValidationError(
            f"sensor.for_seconds must be at most {MAX_FOR_SECONDS} (1 year)"
        )
    return for_seconds


def _reject_fields(data: dict[str, Any], fields: tuple[str, ...], mode: str) -> None:
    """Fail when a binding carries fields that belong to a different mode.

    Silently dropping them would let the panel save an "every 300 h" target onto a
    state task and leave the user believing it applies.
    """
    for name in fields:
        if data.get(name) not in (None, "", {}):
            raise TaskValidationError(
                f"sensor.{name} is not valid for a {mode}-mode sensor task"
            )


def normalize_sensor(
    data: Any,
    *,
    allow_missing_entity: bool = False,
    allow_missing_template: bool = False,
    allow_missing_value: bool = False,
) -> dict[str, Any]:
    """Validate and normalize a sensor-based task's ``sensor`` binding.

    A sensor task derives its armed/dormant state from a bound entity. The
    binding always carries ``entity_id`` and ``mode``; the rest is mode-specific:

    * ``usage`` (a meter) — ``target`` (> 0): arm when the reading advances ``target``
      units past ``baseline``. ``baseline`` (the reading captured at creation / last
      completion) is carried through if present; a fresh task leaves it unset for the
      watcher to stamp from the live reading. An optional ``also_every``
      (``{interval, unit}``) adds a **time backstop** — the "or every 6 months" half of
      a real service interval, measured from the last completion (or the task's
      creation if it has never been completed) — combined with the meter target by
      ``combinator`` (``any``, the default, = whichever comes first; ``all`` = both).
      An optional ``unit`` labels the meter in the UI.
    * ``threshold`` — ``comparison`` (one of :data:`SENSOR_COMPARISONS`) against a
      numeric ``value``, with an optional non-negative ``for_seconds`` hold.
    * ``state`` — a ``state`` string the entity must enter, with the same optional
      ``for_seconds`` hold. This is the binary-sensor mode (``on``/``off``), though any
      state-y entity works.
    * ``availability`` — arm when the entity (or a bound ``attribute``) is
      ``unavailable``/``unknown`` / missing for at least ``for_seconds``. **Inverts**
      the "no reading = do nothing" policy of the other three modes: this mode
      exists precisely to task the user when a device stops reporting. An entity
      that starts life unavailable does NOT arm a fresh task (see
      ``sensor_watcher.async_baseline``); only a live transition from available →
      unavailable does.
    * ``template`` — a Jinja ``template`` string (non-empty, at most
      :data:`MAX_SENSOR_TEMPLATE_LEN`) that arms while it renders true, with the same
      optional ``for_seconds`` hold. It is the mode for a condition the other four
      cannot say, such as "this entity has not reported for 24 hours". A render error
      is indeterminate, not false — it neither arms nor clears. Takes no
      ``attribute``: a template reads ``attributes.<key>`` itself, and a second hop
      would silently change what ``state`` means inside the template.

    ``threshold``, ``state``, ``availability`` and ``template`` also accept
    ``clear_on_recover``: when set, an armed task clears itself once the condition
    goes away again, instead of waiting to be completed by hand.

    An optional ``attribute`` reads that entity attribute instead of the state. Raises
    :class:`TaskValidationError` on any malformed field so bad input fails at the edge
    rather than persisting. Pure — no HA imports.

    ``allow_missing_entity`` opts out of the "``entity_id`` is required" gate — used
    by ``declarative_companions`` to validate a spec's trigger block without stamping
    a placeholder entity id (the reconciler stamps the real id per matching entity
    when it materializes the task).

    ``allow_missing_template`` opts out of the "``sensor.template`` is required" gate,
    for the declarative companion **preview** alone. A draft is read on every
    keystroke, and the instant a user picks Template mode the box is empty by
    definition — failing the whole command there threw away the match list at the
    one moment the user most wants to see which entities they are about to write a
    template against. The empty source reaches
    ``sensor_watcher.render_template_result``, which answers "sensor.template is empty"
    per row, so the preview still says what it cannot decide. Nothing that **saves** a
    binding passes this: ``add_task``, ``update_task`` and the add/update companion
    commands all leave it at ``False``.

    ``allow_missing_value`` opts out of the gates for an empty ``target`` (usage),
    ``value`` (threshold) and ``state`` (state), for the same preview alone (F06-3).
    The companion dialog leaves the box empty after a switch to one of these modes,
    and the match list does not depend on the box. An empty field is left out of
    the result. A field that is set is still checked.
    """
    if not isinstance(data, dict):
        raise TaskValidationError("a sensor task requires a sensor configuration")
    entity_id = str(data.get("entity_id") or "").strip()
    if not entity_id and not allow_missing_entity:
        raise TaskValidationError("sensor.entity_id is required")
    mode = data.get("mode") or SENSOR_MODE_USAGE
    if mode not in SENSOR_MODES:
        raise TaskValidationError(f"invalid sensor mode: {mode!r}")
    result: dict[str, Any] = {}
    if entity_id:
        result["entity_id"] = _at_most(entity_id, MAX_ENTITY_ID_LEN, "sensor.entity_id")
    result["mode"] = mode
    attribute = str(data.get("attribute") or "").strip()
    if attribute:
        result["attribute"] = _at_most(attribute, MAX_ENTITY_ID_LEN, "sensor.attribute")

    if mode == SENSOR_MODE_USAGE:
        # A meter has no condition to hold or to recover from, so these 2 do nothing
        # here. Dropping them quietly let a caller save "for 10 minutes" onto a usage
        # task and believe it applied, which is what :func:`_reject_fields` exists to
        # stop. Only a truthy value is refused: a form that always sends
        # ``for_seconds: 0`` or ``clear_on_recover: false`` is saying nothing.
        for name in EDGE_ONLY_SENSOR_FIELDS:
            if data.get(name):
                raise TaskValidationError(
                    f"sensor.{name} is not valid for a usage-mode sensor task"
                )
        target_raw = data.get("target")
        if target_raw is None or target_raw == "":
            if not allow_missing_value:
                raise TaskValidationError("sensor.target must be a number")
        else:
            target = _finite_float(target_raw, "sensor.target")
            if target <= 0:
                raise TaskValidationError("sensor.target must be > 0")
            result["target"] = target
        baseline_raw = data.get("baseline")
        if baseline_raw is not None and baseline_raw != "":
            result["baseline"] = _finite_float(baseline_raw, "sensor.baseline")
        unit_label = str(data.get("unit") or "").strip()
        if unit_label:
            if len(unit_label) > MAX_SENSOR_UNIT_LEN:
                raise TaskValidationError(
                    f"sensor.unit must be <= {MAX_SENSOR_UNIT_LEN} characters"
                )
            result["unit"] = unit_label
        also_every = data.get("also_every")
        if also_every not in (None, "", {}):
            result["also_every"] = _normalize_also_every(also_every)
            combinator = data.get("combinator") or SENSOR_COMBINATOR_ANY
            if combinator not in SENSOR_COMBINATORS:
                raise TaskValidationError(f"invalid sensor.combinator: {combinator!r}")
            result["combinator"] = combinator
    elif mode == SENSOR_MODE_THRESHOLD:
        _reject_fields(data, (*USAGE_ONLY_SENSOR_FIELDS, "template"), "threshold")
        comparison = data.get("comparison")
        if comparison not in SENSOR_COMPARISONS:
            raise TaskValidationError(f"invalid sensor comparison: {comparison!r}")
        value_raw = data.get("value")
        result["comparison"] = comparison
        if value_raw is None or value_raw == "":
            if not allow_missing_value:
                raise TaskValidationError("sensor.value must be a number")
        else:
            result["value"] = _finite_float(value_raw, "sensor.value")
        if for_seconds := _normalize_for_seconds(data):
            result["for_seconds"] = for_seconds
        if data.get("clear_on_recover"):
            result["clear_on_recover"] = True
    elif mode == SENSOR_MODE_STATE:
        _reject_fields(
            data,
            (*USAGE_ONLY_SENSOR_FIELDS, "comparison", "value", "template"),
            "state",
        )
        # A bare ``state: on`` in YAML is the boolean ``True``, and ``str()`` stored it
        # as ``"True"``, which no entity reports (B08-2). YAML also reads yes and no
        # as booleans, so a mapping to ``on`` and ``off`` would guess.
        state = str(_reject_boolean(data.get("state"), "sensor.state") or "").strip()
        if not state and not allow_missing_value:
            raise TaskValidationError("sensor.state is required")
        if len(state) > MAX_SENSOR_STATE_LEN:
            raise TaskValidationError(
                f"sensor.state must be <= {MAX_SENSOR_STATE_LEN} characters"
            )
        if state:
            result["state"] = state
        if for_seconds := _normalize_for_seconds(data):
            result["for_seconds"] = for_seconds
        if data.get("clear_on_recover"):
            result["clear_on_recover"] = True
    elif mode == SENSOR_MODE_AVAILABILITY:
        # Inverts the "no reading = do nothing" policy: this mode arms *because* the
        # entity is unavailable/unknown (or the bound ``attribute`` is missing) for
        # ``for_seconds``. Rejects every numeric/state-comparison field — the
        # condition is simply "no reading", no operator or target to configure.
        _reject_fields(
            data,
            (*USAGE_ONLY_SENSOR_FIELDS, "comparison", "value", "state", "template"),
            "availability",
        )
        if for_seconds := _normalize_for_seconds(data):
            result["for_seconds"] = for_seconds
        # ``clear_on_recover`` defaults to True in this mode (an offline device
        # returning to reachable *is* the recovery signal); the panel still surfaces
        # a checkbox, and an explicit ``False`` disables auto-clear. Always stored, so
        # a second pass reads the same value: a dropped ``False`` would come back as
        # the default True on the next normalize (F06-2).
        clear_on_recover = data.get("clear_on_recover")
        result["clear_on_recover"] = (
            True if clear_on_recover is None else bool(clear_on_recover)
        )
    else:  # SENSOR_MODE_TEMPLATE
        # The condition is one Jinja template, so every operator and target field
        # belongs to another mode. ``attribute`` goes too: a template reads
        # ``attributes.<key>`` itself, and a second, invisible attribute hop would
        # silently change what ``state`` means inside the template.
        _reject_fields(
            data,
            (*USAGE_ONLY_SENSOR_FIELDS, "comparison", "value", "state", "attribute"),
            "template",
        )
        template = str(data.get("template") or "").strip()
        if not template and not allow_missing_template:
            raise TaskValidationError("sensor.template is required")
        if len(template) > MAX_SENSOR_TEMPLATE_LEN:
            raise TaskValidationError(
                f"sensor.template must be <= {MAX_SENSOR_TEMPLATE_LEN} characters"
            )
        result["template"] = template
        if for_seconds := _normalize_for_seconds(data):
            result["for_seconds"] = for_seconds
        if data.get("clear_on_recover"):
            result["clear_on_recover"] = True
    return result


def _require(data: dict, key: str) -> Any:
    if key not in data or data[key] in (None, ""):
        raise TaskValidationError(f"missing required field: {key!r}")
    return data[key]


def normalize_tag_id(value: Any) -> str | None:
    """Normalize a task's ``tag_id`` — the NFC/RFID tag that completes it.

    The value is a Home Assistant tag id (from the ``tag`` integration), stored so a
    ``tag_scanned`` event can be routed back to every task bound to it. ``None``, an
    empty string, or whitespace means "no tag" and normalizes to ``None`` so
    unlinking a tag is expressible; anything that isn't a string fails loudly at the
    edge rather than persisting junk that could never match a scan.
    """
    if value is None:
        return None
    if not isinstance(value, str):
        raise TaskValidationError("tag_id must be a string")
    return value.strip() or None


def _at_most(text: str, limit: int, field: str) -> str:
    """Return *text*, or raise ``TaskValidationError`` if it is over *limit* long."""
    if len(text) > limit:
        raise TaskValidationError(f"{field} must be at most {limit} characters")
    return text


def _link_id(value: Any, field: str) -> str | None:
    """A task's ``device_id`` or ``area_id``: text, or ``None`` for no link.

    The device and area registries take only text. A stored list or object makes
    platform setup raise, so each write path stops it here.
    """
    if value is None or value == "":
        return None
    if not isinstance(value, str):
        raise TaskValidationError(f"{field} must be text")
    return value


def normalize_snooze_hours(value: Any) -> int | None:
    """Normalize a task's ``snooze_hours`` — how long Snooze moves this task.

    ``None`` or an empty string means "no length of its own": the snooze dialog opens
    on its usual preset and a notification's Snooze button uses the notification's
    own ``snooze_hours``. Anything else must be a whole number of hours, 1 or more.
    A boolean is refused, because ``True`` is an ``int`` in Python and would store as
    a 1-hour snooze.
    """
    if value is None or value == "":
        return None
    if isinstance(value, float) and value.is_integer():
        hours = int(value)
    elif isinstance(value, int) and not isinstance(value, bool):
        hours = value
    elif isinstance(value, str) and value.strip().removeprefix("-").isdigit():
        hours = int(value.strip())
    else:
        raise TaskValidationError("snooze_hours must be a whole number of hours")
    if hours < 1:
        raise TaskValidationError("snooze_hours must be at least 1")
    if hours > MAX_SNOOZE_HOURS:
        raise TaskValidationError(f"snooze_hours must be {MAX_SNOOZE_HOURS} or less")
    return hours


def normalize_automatic_skip(
    value: Any, rec_type: str, managed_by: Any
) -> dict[str, str] | None:
    """Normalize ``automatic_skip``, the time of day when a task is late enough to skip.

    ``None`` means that the task never skips a date by itself. Anything else is
    ``{"at": "HH:MM"}``, on a fixed schedule only. A task that only its integration can
    complete stays due until its condition ends, so it cannot have the setting.
    """
    if value is None:
        return None
    at = recurrence.clock_time(value.get("at")) if isinstance(value, dict) else None
    if at is None:
        raise TaskValidationError(
            'automatic_skip must be an object such as {"at": "09:00"}, with a time of '
            "day, or null"
        )
    if rec_type != REC_FIXED:
        raise TaskValidationError("automatic_skip needs a task on a fixed schedule")
    if lifecycle.is_completion_blocked({"managed_by": managed_by}):
        raise TaskValidationError(
            "automatic_skip cannot be set on a task that only its integration completes"
        )
    return {"at": at}


def _reject_boolean(value: Any, field: str) -> Any:
    """Refuse a boolean where text belongs, instead of storing its repr.

    YAML 1.1 reads a bare ``no``, ``yes``, ``on`` and ``off`` as a boolean, and the
    import document's loader keeps that resolver on purpose: ``enabled: no`` is what a
    reader of Home Assistant YAML expects, and ``archived`` and ``require_tag_scan``
    are real booleans. The cost landed on the text fields, where ``str()`` turned the
    value into Python's own repr — a task written ``name: no`` was stored as
    ``"False"``, silently, on the one import meant to carry it.

    The published JSON Schema has always typed these fields ``string``, so this makes
    the code agree with the contract it already publishes rather than narrowing it.

    ``isinstance``, not a truth test: ``False`` has to be caught as surely as ``True``.
    A number is still coerced, because an unquoted ``part_number: 4711`` is an ordinary
    thing to write and means exactly what it looks like.
    """
    if isinstance(value, bool):
        raise TaskValidationError(
            f"{field} must be text. YAML reads a bare yes, no, on and off as true or "
            "false, so put quotation marks around the value."
        )
    return value


def normalize_external_id(value: Any) -> str:
    """Normalize the caller's stable key for a task or an appliance.

    The import/export document matches a record on its Home Keeper id first, then on
    this, then on its name (see ``transfer.py``). Home Keeper never interprets the
    string — it exists so a migration script, or a document written for one, can name
    a record in the author's own vocabulary ("centriq-4711", "furnace-filter") and
    have a re-run update that record instead of creating a second one.

    Absent, ``None`` and whitespace all normalize to ``""``, which means "no key" and
    never matches anything — otherwise every keyless record would collide with every
    other one.
    """
    if value is None:
        return ""
    text = str(_reject_boolean(value, "external_id")).strip()
    if len(text) > MAX_EXTERNAL_ID_LEN:
        raise TaskValidationError(
            f"external_id must be at most {MAX_EXTERNAL_ID_LEN} characters"
        )
    return text


def normalize_labels(value: Any) -> list[str]:
    """Normalize a task's ``labels`` into a de-duplicated list of HA label ids.

    Accepts a list/tuple of strings (Home Assistant label ids), a single string,
    or ``None``; blanks and duplicates are dropped while order is preserved.
    Labels reference HA's shared label registry, so the same id (e.g. ``"dog"``)
    can sit on a task here and on a device/area in the registry — that's what
    lets the dashboard card filter across both. Anything that isn't a string or
    list fails loudly at the edge rather than persisting junk.
    """
    if value in (None, "", []):
        return []
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, (list, tuple)):
        raise TaskValidationError("labels must be a list of label ids")
    seen: set[str] = set()
    result: list[str] = []
    for item in value:
        label = str(item).strip()
        if label and label not in seen:
            seen.add(label)
            result.append(label)
    return result


def normalize_card_links(value: Any) -> list[dict[str, str]]:
    """Normalize a task's ``card_links`` — references to appliance links to surface
    on the dashboard task card.

    Each entry is an ``{"asset_id", "entry_id"}`` pair pointing at an appliance
    document of kind ``link`` or a metadata entry of type ``link``. The card resolves
    the reference to a live name/URL at render time and silently drops any that no
    longer exist, so this stays a pure shape check — it never reaches into the asset
    store (keeping ``models.py`` free of HA/store imports). Accepts a list of such
    dicts (or ``None``/empty); blanks and duplicates are dropped, order preserved.
    Anything that isn't a list of objects fails loudly at the edge rather than
    persisting junk.
    """
    if value in (None, "", []):
        return []
    if not isinstance(value, (list, tuple)):
        raise TaskValidationError("card_links must be a list")
    seen: set[tuple[str, str]] = set()
    result: list[dict[str, str]] = []
    for item in value:
        if not isinstance(item, dict):
            raise TaskValidationError("each card_links entry must be an object")
        asset_id = str(item.get("asset_id", "")).strip()
        entry_id = str(item.get("entry_id", "")).strip()
        if not asset_id or not entry_id:
            continue
        key = (asset_id, entry_id)
        if key in seen:
            continue
        seen.add(key)
        result.append({"asset_id": asset_id, "entry_id": entry_id})
    return result


def normalize_task_chips(value: Any) -> list[dict[str, str]]:
    """Normalize a task's ``task_chips`` — integration-provided metadata chips shown
    in both the sidebar panel task list and the dashboard card.

    Each chip is a ``{"label": str, "icon"?: "mdi:*", "url"?: "https?://..."}`` dict.
    ``label`` is required and non-empty. ``icon`` must start with ``mdi:`` if present.
    ``url`` must be an http(s) URL if present. Chips without a label are silently
    dropped; anything that isn't a list fails loudly at the service edge.
    """
    if value in (None, "", []):
        return []
    if not isinstance(value, (list, tuple)):
        raise TaskValidationError("task_chips must be a list")
    result: list[dict[str, str]] = []
    for item in value:
        if not isinstance(item, dict):
            raise TaskValidationError("each task_chips entry must be an object")
        label = str(item.get("label", "")).strip()
        if not label:
            continue
        chip: dict[str, str] = {"label": label}
        if icon := str(item.get("icon", "")).strip():
            if not (icon.startswith("mdi:") and len(icon) > 4):
                raise TaskValidationError(
                    f"task_chips icon must be 'mdi:<name>' with a non-empty"
                    f" name: {icon!r}"
                )
            chip["icon"] = icon
        if url := str(item.get("url", "")).strip():
            lower = url.lower()
            if not (lower.startswith("http://") or lower.startswith("https://")):
                raise TaskValidationError(
                    f"task_chips url must be an http(s) URL: {url!r}"
                )
            chip["url"] = _at_most(url, MAX_URL_LEN, "task_chips url")
        result.append(chip)
    return result


def _normalize_step(raw: Any, index: int) -> dict[str, Any]:
    """1 step as ``{id, text, done, indent}``, the last 2 as sent or ``None``."""
    if not isinstance(raw, dict):
        raise TaskValidationError(f"steps[{index}] must be an object")
    # A step is 1 line, so a line break in the text becomes a space.
    text = " ".join(str(raw.get("text") or "").split())
    if not text:
        raise TaskValidationError(f"steps[{index}] needs a text")
    raw_id = raw.get("id")
    if raw_id not in (None, "") and not isinstance(raw_id, str):
        raise TaskValidationError(f"steps[{index}].id must be text")
    step_id = (raw_id or "").strip() or str(uuid.uuid4())
    done = raw.get("done")
    if done is not None and not isinstance(done, bool):
        raise TaskValidationError(f"steps[{index}].done must be true or false")
    indent = raw.get("indent")
    if indent is not None and (type(indent) is not int or indent not in (0, 1)):
        raise TaskValidationError(f"steps[{index}].indent must be 0 or 1")
    return {
        "id": _at_most(step_id, MAX_STEP_ID_LEN, f"steps[{index}].id"),
        "text": _at_most(text, MAX_STEP_TEXT_LEN, f"steps[{index}].text"),
        "done": done,
        "indent": indent,
    }


def normalize_steps(value: Any, stored: Any = None) -> list[dict[str, Any]]:
    """Validate the ``steps`` of a task (#658): ``{id, text, done, indent}``, in order.

    A step with no ``id`` is new and gets one. A step with no ``done`` or no ``indent``
    keeps the value that the *stored* step with the same id has, so an edit of the text
    never changes a check. Only an import sends ``done`` (see
    :func:`refuse_step_checks`).

    ``indent`` is 0 or 1. The first step has no step above it, so its indent is 0.
    The ``done`` of a step that has sub-steps is calculated (``steps.settled``), also
    when an import sends one. A step that loses its last sub-step keeps the check that
    it showed, because that check is the stored value.
    """
    if value is None:
        return []
    if not isinstance(value, list):
        raise TaskValidationError("steps must be a list")
    if len(value) > MAX_TASK_STEPS:
        raise TaskValidationError(f"a task has at most {MAX_TASK_STEPS} steps")
    known = settled_steps(
        [s for s in (stored if isinstance(stored, list) else []) if isinstance(s, dict)]
    )
    checked = {step.get("id") for step in known if step.get("done") is True}
    indented = {step.get("id") for step in known if step.get("indent") == 1}
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, raw in enumerate(value):
        step = _normalize_step(raw, index)
        if step["id"] in seen:
            raise TaskValidationError(f"steps[{index}] has the id of another step")
        seen.add(step["id"])
        if step["done"] is None:
            step["done"] = step["id"] in checked
        if step["indent"] is None:
            step["indent"] = int(step["id"] in indented)
        if index == 0:
            step["indent"] = 0
        out.append(step)
    return settled_steps(out)


def refuse_step_checks(data: dict[str, Any]) -> None:
    """Refuse ``done`` in the ``steps`` of a task add or edit.

    ``check_step`` is the 1 way to check off a step. A list with checks in it is a copy
    from an earlier time, so it would remove a check that another person made since. An
    import keeps the checks, because it builds the task with this module directly.
    """
    steps = data.get("steps")
    for step in steps if isinstance(steps, list) else []:
        if isinstance(step, dict) and "done" in step:
            raise TaskValidationError(
                "steps cannot set done here; use check_step to check off a step"
            )


def _validate_season_window(data: Any, *, index: int | None = None) -> dict:
    """Validate a single ``{"start": "MM-DD", "end": "MM-DD"}`` window."""
    prefix = f"active_season[{index}]" if index is not None else "active_season"
    if not isinstance(data, dict):
        raise TaskValidationError(f"{prefix} must be an object")
    start = data.get("start")
    end = data.get("end")
    if not start or not end:
        raise TaskValidationError(f"{prefix} requires start and end")
    for label, mmdd in (("start", start), ("end", end)):
        try:
            parts = str(mmdd).split("-")
            month, day = int(parts[0]), int(parts[1])
        except (ValueError, IndexError) as err:
            raise TaskValidationError(
                f"{prefix} {label} must be MM-DD: {mmdd!r}"
            ) from err
        if month < 1 or month > 12:
            raise TaskValidationError(f"{prefix} {label} month must be 1-12: {month}")
        # Leap year, so February 29 is a valid season boundary.
        max_day = _calendar.monthrange(2000, month)[1]
        if day < 1 or day > max_day:
            raise TaskValidationError(
                f"{prefix} {label} day must be 1-{max_day} for month {month}: {day}"
            )
    return {"start": str(start), "end": str(end)}


def normalize_active_season(data: Any) -> list[dict]:
    """Validate and normalize an ``active_season`` value.

    Accepts a single ``{"start": "MM-DD", "end": "MM-DD"}`` window or a list of
    windows. Validates each and returns a list. Month must be 1-12 and day valid
    for that month (using leap year 2000 for Feb to allow 29).
    """
    if isinstance(data, dict):
        return [_validate_season_window(data)]
    if isinstance(data, list):
        if not data:
            raise TaskValidationError("active_season list must not be empty")
        if len(data) > MAX_SEASON_WINDOWS:
            raise TaskValidationError(
                f"active_season holds at most {MAX_SEASON_WINDOWS} windows"
            )
        return [_validate_season_window(w, index=i) for i, w in enumerate(data)]
    raise TaskValidationError("active_season must be an object or a list of objects")


def normalize_rrule(value: Any) -> str:
    """Validate a fixed schedule's RRULE and return its canonical text.

    The message names the problem in words a user can act on, because the panel and
    the service both show it as is.
    """
    try:
        return recurrence.normalize_rule(value)
    except recurrence.RuleError as err:
        reasons = {
            "syntax": "the rule is not valid iCalendar RRULE text",
            "freq": "the rule needs FREQ=DAILY, WEEKLY, MONTHLY or YEARLY",
            "forbidden": f"the rule cannot use {err.detail}",
            "empty": "the rule has no dates",
            "length": "the rule is too long",
        }
        raise TaskValidationError(
            f"invalid rrule: {reasons.get(err.reason, err.reason)}"
        ) from err


def normalize_moved_occurrences(value: Any, *, tz: Any = None) -> list[dict]:
    """Validate a fixed task's ``moved_occurrences``: ``[{"from": ISO, "to": ISO}]``.

    A naive time is read in *tz*, as a naive anchor is. Each ``from`` may appear once.
    Whether ``from`` really is a date of the rule is checked by the engine when a date
    is moved; an imported list is trusted to the same extent as an imported anchor.
    """
    if value in (None, ""):
        return []
    if not isinstance(value, list):
        raise TaskValidationError("moved_occurrences must be a list")
    if len(value) > MAX_MOVED_OCCURRENCES:
        raise TaskValidationError(
            f"moved_occurrences may hold at most {MAX_MOVED_OCCURRENCES} entries"
        )
    result: list[dict] = []
    seen: set[float] = set()
    for index, row in enumerate(value):
        if not isinstance(row, dict):
            raise TaskValidationError(f"moved_occurrences[{index}] must be an object")
        pair: list[str] = []
        for key in ("from", "to"):
            try:
                moment = datetime.fromisoformat(row[key])
            except (KeyError, TypeError, ValueError) as err:
                raise TaskValidationError(
                    f"moved_occurrences[{index}] needs a valid {key!r} datetime"
                ) from err
            if moment.tzinfo is None:
                moment = moment.replace(tzinfo=tz) if tz else moment.astimezone()
            moment = check_datetime(
                moment.replace(microsecond=0), f"moved_occurrences[{index}].{key}"
            )
            pair.append(moment.isoformat())
        key_instant = datetime.fromisoformat(pair[0]).timestamp()
        if key_instant in seen:
            raise TaskValidationError(
                f"moved_occurrences[{index}] moves a date that is already moved"
            )
        seen.add(key_instant)
        result.append({"from": pair[0], "to": pair[1]})
    return result


def _rule_after_legacy_edit(rule: str, freq: Any, interval: Any) -> str:
    """*rule* with a legacy ``freq``/``interval`` edit applied.

    ``update_task`` still takes the legacy fields. Changing only the interval keeps
    the rule's days (every 2 weeks on Tue and Fri stays on Tue and Fri); changing the
    frequency makes a plain rule of the new one with the same interval, because a
    weekday list means nothing to a daily rule.
    """
    parts = recurrence.rule_parts(rule)
    if freq not in (None, "") and freq not in FREQS:
        raise TaskValidationError(f"invalid freq: {freq!r}")
    if freq not in (None, "") and freq != parts.get("FREQ"):
        # A new frequency keeps the interval, as the legacy pair always did.
        parts = {"FREQ": str(freq), "INTERVAL": parts.get("INTERVAL", "1")}
    if interval not in (None, ""):
        parts["INTERVAL"] = str(interval)
    return ";".join(f"{k}={v}" for k, v in parts.items())


def drop_malformed_link_ids(task: dict) -> list[str]:
    """Remove a stored ``device_id`` or ``area_id`` that is not text, in place.

    An older release stored the task fields of the websocket commands without a
    schema, so a stored value can be a list or a dict. The device registry raises
    ``TypeError`` on such a value. Returns the names of the removed fields, in a
    fixed order. A load-time shim, like the others: no storage-version bump.
    """
    dropped = []
    for key in ("device_id", "area_id"):
        value = task.get(key)
        if value is not None and not isinstance(value, str):
            task[key] = None
            dropped.append(key)
    return dropped


def migrate_legacy_fixed_schedule(task: dict, *, now: datetime | None = None) -> bool:
    """Convert a stored fixed task's ``freq``/``interval`` to ``rrule``, in place.

    Fixed schedules were a frequency and an interval before they were RRULEs. The
    rule is the same schedule, with one deliberate change that the rule engine owns:
    a monthly task on the 29th to 31st returns to its day after a short month instead
    of staying on the 28th. Returns ``True`` when the task changed. Additive, like
    the other load-time migrations: no storage-version bump.

    Two stored values would read as off the new schedule, and so as a snooze, unless
    they move with it (*now* gives Home Assistant's zone for the check):

    * an anchor with a fraction of a second, which the rule engine drops, and the
      ``next_due`` derived from it;
    * the ``next_due`` of a month-end task that the old engine left on the 28th. It
      moves to the new date in the same month.
    """
    if task.get("recurrence_type") != REC_FIXED:
        return False
    changed = False
    legacy_freq = None
    if not task.get("rrule"):
        freq = task.get("freq")
        if freq not in FREQS:
            return False
        try:
            interval = int(task.get("interval") or 1)
        except (TypeError, ValueError):
            interval = 1
        task["rrule"] = recurrence.legacy_rule(freq, max(1, interval))
        legacy_freq = freq
        changed = True
    for key in ("freq", "interval"):
        if key in task:
            del task[key]
            changed = True
    if "moved_occurrences" not in task:
        task["moved_occurrences"] = []
        changed = True
    try:
        anchor = datetime.fromisoformat(task["anchor"])
        due = datetime.fromisoformat(task["next_due"]) if task.get("next_due") else None
    except (KeyError, TypeError, ValueError):
        return changed
    if anchor.microsecond:
        task["anchor"] = anchor.replace(microsecond=0).isoformat()
        anchor = anchor.replace(microsecond=0)
        if due is not None and due.microsecond:
            due = due.replace(microsecond=0)
            task["next_due"] = due.isoformat()
        changed = True
    zone = now.tzinfo if now is not None else None
    # A snooze is off the schedule on purpose, so it keeps its date. The old engine
    # left a month-end date only on day 28, 29 or 30.
    if (
        legacy_freq == FREQ_MONTHLY
        and due is not None
        and not task.get("deferred_from")
        and due.astimezone(zone).day >= 28
        and anchor.astimezone(zone).day > 28
        and not recurrence.is_rule_occurrence(anchor, task["rrule"], due, tz=zone)
        and due.astimezone(zone).time() == anchor.astimezone(zone).time()
    ):
        local = due.astimezone(zone)
        month_start = local.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        realigned = recurrence.next_fixed_occurrence(
            anchor, task["rrule"], after=month_start - timedelta(microseconds=1)
        )
        task["next_due"] = realigned.isoformat()
        changed = True
    return changed


def _wall_time_exists(value: datetime) -> bool:
    """True if the wall time of *value* exists in its timezone.

    A wall time in a daylight-saving gap does not survive a trip through UTC: the
    trip gives a different wall time. A time in the repeated hour does survive it.
    """
    back = value.astimezone(UTC).astimezone(value.tzinfo)
    return back.replace(tzinfo=None) == value.replace(tzinfo=None)


def normalize_fields(data: dict, *, tz: Any = None) -> dict:
    """Validate and normalize the user-supplied fields of a task.

    Returns a dict containing only the recurrence-defining fields plus name/notes/
    device/area. Does not assign an id or compute next_due (see :func:`build_task`
    and :func:`merge_update`).

    ``tz`` is the timezone used to qualify a naive fixed-schedule anchor (the
    caller passes Home Assistant's configured tz, e.g. ``dt_util.now().tzinfo``);
    if omitted, the system local tz is used as a fallback.
    """
    name = str(_reject_boolean(_require(data, "name"), "name")).strip()
    if not name:
        raise TaskValidationError("name must not be empty")

    rec_type = data.get("recurrence_type", REC_FLOATING)
    if rec_type not in RECURRENCE_TYPES:
        raise TaskValidationError(f"invalid recurrence_type: {rec_type!r}")

    detail_mode = data.get("completion_detail") or COMPLETION_DETAIL_NONE
    if detail_mode not in COMPLETION_DETAIL_MODES:
        raise TaskValidationError(f"invalid completion_detail: {detail_mode!r}")

    fields: dict[str, Any] = {
        "name": name,
        # ``str(None)`` would store the literal "None"; coalesce to "" so an explicit
        # ``notes: null`` (reachable via the websocket updates dict) clears the field.
        "notes": str(_reject_boolean(data.get("notes"), "notes") or ""),
        "recurrence_type": rec_type,
        "device_id": _link_id(data.get("device_id"), "device_id"),
        "area_id": _link_id(data.get("area_id"), "area_id"),
        "enabled": bool(data.get("enabled", True)),
        # Per-task completion-capture mode + the fields it makes mandatory. Stored on
        # every task kind (the dialog applies regardless of recurrence). See const.py.
        "completion_detail": detail_mode,
        "completion_required_fields": normalize_completion_required_fields(
            data.get("completion_required_fields"), detail_mode
        ),
        "active_season": None,
    }

    # A triggered (condition-driven) task has no schedule at all: no interval, unit,
    # freq, or anchor. Its state is carried entirely by next_due (None = dormant, a
    # timestamp = armed/due), managed by the owning integration via add/complete/
    # trigger. Return early so we don't validate or store schedule fields it lacks.
    if rec_type == REC_TRIGGERED:
        return fields

    # A sensor-based task has no clock-driven cadence either: its schedule fields are
    # replaced by a ``sensor`` binding that the watcher evaluates to arm/clear it. Its
    # state is carried by next_due (None = dormant, a timestamp = armed). Validate the
    # binding and return early so we don't validate or store interval/unit/freq.
    if rec_type == REC_SENSOR:
        fields["sensor"] = normalize_sensor(data.get("sensor"))
        return fields

    # A use task (a counted wear item's "I used it once" surface) has no cadence and
    # no state either: ``next_due`` is ``None`` for its whole life, because nothing
    # ever arms it. The count lives in ``completions``; the replacement task beside it
    # is what comes due. Return early so we neither validate nor store interval/unit/
    # freq/due, exactly as the 3 dateless types above do.
    if rec_type == REC_USE:
        return fields

    # A do-once task has no cadence (no interval/unit/freq) — only a single ``due``
    # datetime. Its state is carried by next_due (the due date, or None once
    # completed). Qualify a naive value with the caller tz exactly like a fixed
    # anchor (the panel's <input type="datetime-local"> yields a naive value), then
    # return early so we don't validate or store schedule fields it lacks.
    if rec_type == REC_ONE_OFF:
        due = _require(data, "due")
        try:
            parsed_due = datetime.fromisoformat(due)
        except (TypeError, ValueError) as err:
            raise TaskValidationError(f"invalid due datetime: {due!r}") from err
        if parsed_due.tzinfo is None:
            parsed_due = (
                parsed_due.replace(tzinfo=tz)
                if tz is not None
                else parsed_due.astimezone()
            )
        fields["due"] = check_datetime(parsed_due, "due").isoformat()
        return fields

    # Default to 1 when interval is absent *or* explicitly unset. ``merge_update``
    # always carries an ``interval`` key forward, so for a task that never had one
    # (e.g. converting a triggered task to floating/fixed) the value is ``None``;
    # ``dict.get("interval", 1)`` would return that ``None`` rather than the default,
    # so coalesce here to keep the conversion working like a fresh creation.
    raw_interval = data.get("interval", 1)
    if raw_interval in (None, ""):
        raw_interval = 1
    try:
        interval = int(raw_interval)
    # int() of an infinite float raises OverflowError (B05-6).
    except (TypeError, ValueError, OverflowError) as err:
        raise TaskValidationError("interval must be a valid integer") from err
    if interval < 1:
        raise TaskValidationError("interval must be >= 1")
    if interval > MAX_INTERVAL:
        raise TaskValidationError(f"interval must be <= {MAX_INTERVAL}")
    fields["interval"] = interval

    if rec_type == REC_FLOATING:
        unit = data.get("unit")
        if unit not in UNITS:
            raise TaskValidationError(f"invalid unit: {unit!r}")
        fields["unit"] = unit
    else:  # REC_FIXED
        anchor = _require(data, "anchor")
        try:
            parsed_anchor = datetime.fromisoformat(anchor)
        except (TypeError, ValueError) as err:
            raise TaskValidationError(f"invalid anchor datetime: {anchor!r}") from err
        # The panel's <input type="datetime-local"> yields a naive value (no
        # offset). The recurrence engine compares the anchor against an aware
        # ``now``, so a naive anchor would raise a TypeError. Interpret the naive
        # wall-clock time in the caller-provided tz (Home Assistant's configured
        # zone) — falling back to the system tz only if none was passed — and
        # store the offset-qualified ISO string. ``replace`` keeps the wall-clock
        # reading (correct for zoneinfo/DST) rather than shifting it.
        if parsed_anchor.tzinfo is None:
            parsed_anchor = (
                parsed_anchor.replace(tzinfo=tz)
                if tz is not None
                else parsed_anchor.astimezone()
            )
            # A wall time in a daylight-saving gap has no instant. The stored offset
            # makes it the time 1 hour later, and the engine keeps that later time for
            # every occurrence. Refuse it, so that the schedule keeps the time that the
            # user typed (recurrence G3).
            if tz is not None and not _wall_time_exists(parsed_anchor):
                raise TaskValidationError(
                    f"anchor {anchor} does not exist in {tz}, because the clock skips "
                    "it for daylight saving time. Pick a different time."
                )
        # RFC 5545 counts in whole seconds, so the rule engine drops a fraction.
        # Storing it would make the anchor itself read as off the schedule.
        parsed_anchor = check_datetime(parsed_anchor.replace(microsecond=0), "anchor")
        # The schedule is an RRULE. The legacy ``freq``/``interval`` pair is still
        # accepted (services, old exports) and converted, so existing automations
        # keep working; only the rule is stored.
        raw_rule = data.get("rrule")
        if raw_rule not in (None, ""):
            fields["rrule"] = normalize_rrule(raw_rule)
        else:
            freq = data.get("freq")
            if freq not in FREQS:
                raise TaskValidationError(f"invalid freq: {freq!r}")
            fields["rrule"] = recurrence.legacy_rule(freq, interval)
        fields.pop("interval")
        # ``normalize_rule`` checks the rule alone. The days that the rule takes from
        # the first date can still leave it with no date, for example a yearly rule
        # in June that starts on the 31st.
        try:
            recurrence.next_fixed_occurrence(
                parsed_anchor,
                fields["rrule"],
                after=parsed_anchor - timedelta(seconds=1),
            )
        except ValueError as err:
            raise TaskValidationError(
                "invalid rrule: the rule has no dates from its first date"
            ) from err
        fields["anchor"] = parsed_anchor.isoformat()
        fields["moved_occurrences"] = normalize_moved_occurrences(
            data.get("moved_occurrences"), tz=tz
        )

    season = data.get("active_season")
    if season not in (None, "", {}, []):
        fields["active_season"] = normalize_active_season(season)
        if rec_type == REC_FIXED:
            require_season_date(fields)

    return fields


def require_season_date(task: dict) -> None:
    """Refuse a fixed *task* whose rule has no date in its ``active_season``.

    The check is the bounded walk that ``next_due`` and the calendar use
    (``recurrence.next_in_season_occurrence``), from the first date. So a task that
    passes always gets a date in its season, and the walk of a task that fails
    cannot run long on each refresh.
    """
    season = task.get("active_season")
    if not season:
        return
    anchor = datetime.fromisoformat(task["anchor"])
    try:
        found = recurrence.next_in_season_occurrence(
            # A start 2 seconds early gives the same date: dates are whole seconds.
            task,
            season,
            after=anchor - timedelta(seconds=1),  # pragma: no mutate
        )
    except ValueError:
        found = None
    if found is None:
        raise TaskValidationError(
            "invalid rrule: the rule has no date in the active season. "
            "Change the rule or the season."
        )


def validate_source(source: Any) -> None:
    """Reject a ``source`` that is not a mapping.

    ``source`` is opaque provenance — Home Keeper never reads inside another
    integration's namespace — but the *shape* is not opaque. Every reconciler reads
    it as ``{namespace: payload}``, and ``store`` walks ``source.values()`` outright
    when it repoints device ids. A string would pass every ``isinstance`` guard by
    being skipped, then break that walk with ``'str' object has no attribute
    'values'`` long after the write that stored it.

    The service schemas have always typed this ``dict``; this is the same rule for
    the paths that do not go through voluptuous.
    """
    if source is not None and not isinstance(source, dict):
        raise TaskValidationError("source must be a mapping")


def merge_source(
    existing: Any, update: Any, *, reserved: Iterable[str]
) -> dict[str, Any] | None:
    """The ``source`` of a task after an ``update_task`` call (B02-4).

    Each namespace in *update* replaces the stored one, and a namespace set to
    ``None`` is removed. The other stored namespaces stay, so an integration
    changes only its own (see "Every writer merges into ``source``" in
    ``docs/INTEGRATING.md``). A *reserved* namespace belongs to a Home Keeper
    reconciler, so a call that names one is rejected, as ``add_task`` does.
    """
    validate_source(update)
    if not update:
        return existing if isinstance(existing, dict) else None
    blocked = sorted(set(update) & set(reserved))
    if blocked:
        raise TaskValidationError(
            f"source keys {blocked} are reserved for Home Keeper's own task "
            "reconcilers and cannot be set via update_task"
        )
    merged = dict(existing) if isinstance(existing, dict) else {}
    for namespace, payload in update.items():
        if payload is None:
            merged.pop(namespace, None)
        else:
            merged[namespace] = payload
    return merged or None


def validate_managed_by(managed_by: Any) -> None:
    """Validate a task's optional ``managed_by`` ownership block.

    A ``deletion_protected`` task must record ``config_entry_id`` — that's how Home
    Keeper detects the managing integration going away and lifts protection so the
    task can be cleaned up. Without it, protection would be a permanent trap (only the
    ``force`` service could remove the task). Rejecting it at creation keeps every
    protected task cleanable. See docs/INTEGRATING.md §6.
    """
    if managed_by is None:
        return
    if not isinstance(managed_by, dict):
        raise TaskValidationError("managed_by must be a mapping")
    if managed_by.get("deletion_protected") and not managed_by.get("config_entry_id"):
        raise TaskValidationError(
            "managed_by.deletion_protected requires config_entry_id so the task can "
            "still be cleaned up if the managing integration is removed"
        )


def deletion_blocked(task: dict, *, orphaned: bool, force: bool = False) -> bool:
    """Whether a task's deletion should be refused.

    Deletion is only blocked for a ``deletion_protected`` managed task while its
    managing integration is still present (``orphaned`` is ``False``). The moment the
    owner is gone — uninstalled, disabled, or failing to load — the task is orphaned
    and must remain deletable so the user can clean it up; otherwise the protection
    becomes a trap (the "delete it from X instead" instruction points nowhere). A
    ``force`` delete bypasses protection entirely (the power-user escape hatch).
    """
    if force:
        return False
    managed_by = task.get("managed_by")
    if not (isinstance(managed_by, dict) and managed_by.get("deletion_protected")):
        return False
    return not orphaned


def _coerce_seed(value: Any, *, tz: Any) -> datetime:
    """Parse a ``last_completed`` seed into an aware datetime.

    Accepts a datetime (passed straight through) or an ISO string. A naive value is
    qualified with *tz* (the caller's configured zone) just like a fixed anchor, so
    the recurrence engine can compare it against an aware ``now``.
    """
    if isinstance(value, datetime):
        parsed = value
    else:
        try:
            parsed = datetime.fromisoformat(value)
        except (TypeError, ValueError) as err:
            raise TaskValidationError(
                f"invalid last_completed datetime: {value!r}"
            ) from err
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=tz) if tz is not None else parsed.astimezone()
    return check_datetime(parsed, "last_completed")


def infer_recurrence_type(data: dict) -> str:
    """The recurrence a *creation* call means when it does not name one.

    ``services.yaml`` marks ``name`` as ``add_task``'s only required field, but the
    old default — floating — needs a ``unit`` that has no default of its own, so the
    simplest possible call (``{name: "Take out bins"}``) failed validation. The
    obvious reading of a bare name is "remind me to do this once", which is a one-off,
    and ``build_task`` already defaults a one-off's ``due`` to now for exactly that
    case.

    Naming a schedule field still means a schedule, so the calls that work today keep
    working: ``{name, interval, unit}`` stays floating rather than silently becoming a
    do-once task that discards the cadence it was given. A *partial* schedule
    (``interval`` with no ``unit``) resolves to floating too and fails validation
    naming the missing field — the caller asked for a cadence, so saying what is
    missing beats quietly giving them something else.

    Creation only. ``merge_update`` always carries the existing ``recurrence_type``
    forward, so an edit never arrives here without one.
    """
    explicit = data.get("recurrence_type")
    if explicit:
        return str(explicit)
    if data.get("interval") is not None or data.get("unit") is not None:
        return REC_FLOATING
    if (
        data.get("rrule") is not None
        or data.get("freq") is not None
        or data.get("anchor") is not None
    ):
        return REC_FIXED
    return REC_ONE_OFF


def build_task(data: dict, *, now: datetime, due_time: time | None = None) -> dict:
    """Create a brand-new task dict (with id, history, and computed next_due).

    An optional ``last_completed`` seed records an initial completion so the task
    starts measured from a known "last done" date rather than due-now. Used by
    integrations that already know when the activity last happened (e.g. Pawsistant
    passing a pet's most recent logged event). Without it, a floating task is due now.

    A call that names no ``recurrence_type`` gets one inferred from the schedule
    fields it did pass — see `infer_recurrence_type`.

    A one-off task without an explicit ``due`` defaults to *now* (due today), so the
    service / a caller can create a do-once task with just a name.

    *due_time* is the set due time for floating tasks (see
    ``recurrence.snap_to_due_time``), or ``None``.
    """
    rec_type = infer_recurrence_type(data)
    if rec_type != data.get("recurrence_type"):
        data = {**data, "recurrence_type": rec_type}
    if rec_type == REC_ONE_OFF and not data.get("due"):
        data = {**data, "due": now.isoformat()}
    fields = normalize_fields(data, tz=now.tzinfo)
    validate_source(data.get("source"))
    validate_managed_by(data.get("managed_by"))
    tag_id = normalize_tag_id(data.get("tag_id"))
    require_tag_scan = bool(data.get("require_tag_scan"))
    if require_tag_scan and tag_id is None:
        raise TaskValidationError("require_tag_scan needs a linked tag")
    task: dict[str, Any] = {
        "id": str(uuid.uuid4()),
        "created": now.isoformat(),
        "last_completed": None,
        "completions": [],
        # Deliberately *not* a completion. A skip records that an occurrence was
        # passed over on purpose, so it never counts toward the completion tally,
        # the cadence average or ``last_completed``. Read everywhere with
        # ``.get("skips", [])`` — documents written before this existed lack it.
        "skips": [],
        # Optional provenance, e.g. {"part": {"asset_id", "part_id"}} for a task
        # derived from an asset wear part. Owned by its reconciler when present.
        "source": data.get("source"),
        # Optional well-known ownership block that Home Keeper inspects (unlike the
        # opaque ``source``). Declares which fields are locked, deletion protection,
        # and display metadata. See docs/INTEGRATING.md §6.
        "managed_by": data.get("managed_by"),
        # HA label-registry ids attached to this task. Free-form, many-to-many, and
        # used (alongside device/area labels) to scope the dashboard card.
        # An author-chosen stable key for import/export. Independent of recurrence
        # and identity, like labels, and normalized here rather than in
        # ``normalize_fields`` so an update can only set it when it is actually sent.
        "external_id": normalize_external_id(data.get("external_id")),
        "labels": normalize_labels(data.get("labels")),
        # References to appliance links (documents/metadata) the dashboard card shows
        # on this task's row. Independent of recurrence/identity, like labels.
        "card_links": normalize_card_links(data.get("card_links")),
        # Integration-provided metadata chips shown in both the panel task list and the
        # dashboard card. Each chip is {label, icon?, url?}. Integration-owned; the
        # panel does not expose an editor for this field.
        "task_chips": normalize_task_chips(data.get("task_chips")),
        # The checklist of the task. See ``steps.py``.
        "steps": normalize_steps(data.get("steps")),
        # The NFC/RFID tag that completes this task, and whether a scan is the *only*
        # way to complete it (a physical presence check: you have to be at the thing).
        "tag_id": tag_id,
        "require_tag_scan": require_tag_scan,
        # How long Snooze moves this task, in hours, or None for the usual lengths.
        "snooze_hours": normalize_snooze_hours(data.get("snooze_hours")),
        **fields,
    }
    if late := normalize_automatic_skip(
        data.get(automatic_skip.AUTOMATIC_SKIP), rec_type, data.get("managed_by")
    ):
        task[automatic_skip.AUTOMATIC_SKIP] = late
    seed = data.get("last_completed")
    if seed not in (None, ""):
        # Recording the seed as a completion both stamps last_completed and lets the
        # recurrence engine derive next_due (floating -> seed + interval; fixed stays
        # anchor-driven, the seed just becomes its first history entry). A sensor task
        # takes one too: it anchors the time backstop (``sensor.also_every``), so a
        # task created for a machine serviced three months ago is three months into its
        # calendar interval rather than starting the clock today. ``apply_completion``
        # leaves a sensor task dormant, so this records history without arming it.
        #
        # When a sensor binding also carries an explicit ``baseline``, the date and the
        # reading describe one event — "serviced then, at that reading" — so the seeded
        # entry records the reading too. That makes the feature's invariant true from
        # the very first row: a usage task's baseline is the reading on its latest
        # completion, which is what lets a history edit re-anchor the meter.
        meta: dict[str, Any] = {}
        baseline = (fields.get("sensor") or {}).get("baseline")
        if baseline is not None and task_records_reading(task):
            meta["reading"] = baseline
        recurrence.apply_completion(
            task,
            _coerce_seed(seed, tz=now.tzinfo),
            now=now,
            metadata=meta,
            due_time=due_time,
        )
    elif task["recurrence_type"] in (REC_SENSOR, REC_USE):
        # A sensor task is born dormant: the watcher arms it (via ``trigger_task``)
        # only once the live reading actually meets its condition. ``compute_next_due``
        # would read as due-now (the re-arm contract), so set ``None`` directly. A use
        # task is born with no due date for the same mechanical reason and never
        # leaves that state — its seed completion above counts as 1 use and still
        # arms nothing.
        task["next_due"] = None
    else:
        task["next_due"] = recurrence.compute_next_due(
            task, now=now, due_time=due_time
        ).isoformat()
    return task


def _same_schedule_value(key: str, new: Any, old: Any) -> bool:
    """Whether 2 values of a schedule field mean the same schedule (B08-1).

    ``due`` and ``anchor`` compare as instants, to the second: the panel keeps
    milliseconds or no fraction, and a service keeps microseconds. ``active_season``
    compares as the (month, day) pairs of its windows, so ``"4-1"`` and ``"04-01"``
    are equal. Text that does not parse compares as text.
    """
    if key == "active_season":
        return _season_key(new) == _season_key(old)
    try:
        return datetime.fromisoformat(str(new)).replace(
            microsecond=0
        ) == datetime.fromisoformat(str(old)).replace(microsecond=0)
    except ValueError:
        return bool(new == old)


def _season_key(season: Any) -> list[tuple[tuple[int, int], tuple[int, int]]]:
    """The windows of *season* as (month, day) pairs.

    Both values went through :func:`normalize_active_season`, so they parse.
    """
    if not season:
        return []
    return [
        (recurrence._parse_mmdd(w["start"]), recurrence._parse_mmdd(w["end"]))
        for w in recurrence._normalize_season(season)
    ]


# Fields that only some recurrence types use. A type change removes the ones that
# the new type does not use (see merge_update).
_TYPE_SCHEDULE_KEYS = ("interval", "unit", "freq", "anchor", "due", "sensor")


def merge_update(
    existing: dict, updates: dict, *, now: datetime, due_time: time | None = None
) -> dict:
    """Return *existing* updated with *updates*, recomputing next_due if needed.

    Only the recurrence-relevant fields trigger a next_due recompute; editing the
    name or notes leaves the schedule untouched.

    When the task has a ``managed_by`` block with ``locked_fields``, those fields
    are stripped from *updates* before merging so the managing integration's values
    are never overwritten by user edits or automation.
    """
    # Enforce locked fields declared by the managing integration.
    managed_by = existing.get("managed_by")
    if managed_by and isinstance(managed_by, dict):
        locked = set(managed_by.get("locked_fields") or [])
        if locked:
            updates = {k: v for k, v in updates.items() if k not in locked}

    merged = dict(existing)
    old_type = existing.get("recurrence_type")
    type_changed = (
        "recurrence_type" in updates and updates["recurrence_type"] != old_type
    )
    # Build a candidate field set from existing + updates, then normalize so the
    # same validation applies to edits as to creation.
    candidate = {
        "name": updates.get("name", existing.get("name")),
        "notes": updates.get("notes", existing.get("notes", "")),
        "recurrence_type": updates.get(
            "recurrence_type", existing.get("recurrence_type")
        ),
        "interval": updates.get("interval", existing.get("interval")),
        "device_id": updates.get("device_id", existing.get("device_id")),
        "area_id": updates.get("area_id", existing.get("area_id")),
        "enabled": updates.get("enabled", existing.get("enabled", True)),
        "unit": updates.get("unit", existing.get("unit")),
        "freq": updates.get("freq", existing.get("freq")),
        "rrule": updates.get("rrule", existing.get("rrule")),
        "moved_occurrences": updates.get(
            "moved_occurrences", existing.get("moved_occurrences")
        ),
        "anchor": updates.get("anchor", existing.get("anchor")),
        "due": updates.get("due", existing.get("due")),
        "sensor": updates.get("sensor", existing.get("sensor")),
        "completion_detail": updates.get(
            "completion_detail", existing.get("completion_detail")
        ),
        "completion_required_fields": updates.get(
            "completion_required_fields", existing.get("completion_required_fields")
        ),
        "active_season": updates.get("active_season", existing.get("active_season")),
    }
    # A legacy ``freq``/``interval`` edit of a task that already has a rule changes
    # that rule rather than replacing it, so the days it holds survive.
    if (
        candidate["recurrence_type"] == REC_FIXED
        and "rrule" not in updates
        and existing.get("rrule")
        and ("freq" in updates or "interval" in updates)
    ):
        candidate["rrule"] = _rule_after_legacy_edit(
            existing["rrule"], updates.get("freq"), updates.get("interval")
        )
        # The rule is now what changed, so ``next_due`` must follow it below.
        updates = {**updates, "rrule": candidate["rrule"]}
    if type_changed:
        # A type change reads the due date and the sensor binding only from the
        # update. A value stored for an earlier type is stale: an old due date made
        # a task converted back to one-off overdue at once (B08-7).
        candidate["due"] = updates.get("due")
        candidate["sensor"] = updates.get("sensor")
    # Converting a task to one-off without supplying a due date defaults to now (due
    # today), mirroring build_task — so the conversion can't fail for a missing due
    # (the panel always sends one, but a service caller may not).
    if candidate["recurrence_type"] == REC_ONE_OFF and not candidate.get("due"):
        candidate["due"] = now.isoformat()
    fields = normalize_fields(candidate, tz=now.tzinfo)
    merged.update(fields)
    if type_changed:
        # Remove the schedule fields that the new type does not use, so the task
        # has the shape that build_task gives it (B08-7).
        for key in _TYPE_SCHEDULE_KEYS:
            if key not in fields:
                merged.pop(key, None)
    if merged.get("recurrence_type") == REC_FIXED:
        # The rule replaced the legacy pair; a stale copy would contradict it.
        merged.pop("freq", None)
        merged.pop("interval", None)
        # A move is of a date on the rule, so it follows that date or goes with it.
        if merged.get("rrule") != existing.get("rrule") or merged.get(
            "anchor"
        ) != existing.get("anchor"):
            merged["moved_occurrences"] = schedule_edit.rehome_moves(merged, now)
    else:
        merged.pop("rrule", None)
        merged.pop("moved_occurrences", None)

    # Preserve a usage meter's accumulated baseline across edits. The panel's edit
    # payload rebuilds the ``sensor`` binding from form fields and sends ``baseline``
    # only when the user changed the box, so without this a plain rename or target
    # tweak would drop it and the watcher would re-anchor to the current reading —
    # silently resetting "12,000 of 15,000" to zero. Carry the old baseline forward
    # only when the binding still points at the same entity in usage mode and the
    # update didn't set one explicitly; changing the entity (a genuinely new meter)
    # re-baselines.
    #
    # The old binding must be a usage binding of a sensor task that reads the same
    # quantity: the same entity and the same attribute. A different attribute is a
    # different meter, and a sensor block kept from before a type change is stale
    # (B08-5).
    new_sensor = merged.get("sensor")
    old_sensor = existing.get("sensor")
    if (
        isinstance(new_sensor, dict)
        and new_sensor.get("mode") == SENSOR_MODE_USAGE
        and old_type == REC_SENSOR
        and isinstance(old_sensor, dict)
        and old_sensor.get("mode") == SENSOR_MODE_USAGE
        and old_sensor.get("entity_id") == new_sensor.get("entity_id")
        and old_sensor.get("attribute") == new_sensor.get("attribute")
        and "baseline" not in new_sensor
        and old_sensor.get("baseline") is not None
    ):
        new_sensor["baseline"] = old_sensor["baseline"]
    if type_changed:
        # The reason a task is due belongs to its type.
        merged.pop(due_cause.DUE_CAUSE, None)
    else:
        due_cause.mark_edited(merged, old_sensor, new_sensor)

    # Labels are independent of recurrence/identity, so handle them outside
    # normalize_fields: only rewrite when the caller actually sent ``labels`` (a
    # plain rename must not spuriously stamp ``labels: []`` onto a task that never
    # had the field, which would surface as a phantom "labels changed" event).
    if "labels" in updates:
        merged["labels"] = normalize_labels(updates["labels"])

    # Card-link references are likewise independent of recurrence/identity; only
    # rewrite them when the caller actually sent ``card_links`` so a plain rename
    # doesn't wipe a task's chosen links (normalize_fields never touches them).
    if "card_links" in updates:
        merged["card_links"] = normalize_card_links(updates["card_links"])

    # Integration chips follow the same pattern: only rewrite when explicitly sent so
    # a routine update_task call can't accidentally clear chips set at creation time.
    if "task_chips" in updates:
        merged["task_chips"] = normalize_task_chips(updates["task_chips"])

    # The checklist follows the same rule, so a rename keeps the steps. A step keeps its
    # check by id.
    if "steps" in updates:
        merged["steps"] = normalize_steps(updates["steps"], existing.get("steps"))

    # The stable import/export key follows the same only-when-sent rule. This is what
    # makes an import that omits ``external_id`` on an update leave the stored key
    # alone rather than clearing it — a re-import would otherwise stop matching the
    # very records it just wrote.
    if "external_id" in updates:
        merged["external_id"] = normalize_external_id(updates["external_id"])

    # The tag binding follows the same only-when-sent rule, so a plain rename can't
    # unlink a task's tag or drop its scan requirement.
    if "tag_id" in updates:
        merged["tag_id"] = normalize_tag_id(updates["tag_id"])
    if "require_tag_scan" in updates:
        merged["require_tag_scan"] = bool(updates["require_tag_scan"])
    # The snooze length follows the same rule: send ``None`` to clear it.
    if "snooze_hours" in updates:
        hours = updates["snooze_hours"]
        # An older version stored any length, and the panel sends the stored value
        # back on each save. Cut that value to the limit, so the save works.
        if (
            hours == existing.get("snooze_hours")
            and isinstance(hours, int)
            # At the limit, ">" and ">=" give the same value, so mutmut skips it.
            and hours > MAX_SNOOZE_HOURS  # pragma: no mutate
        ):
            hours = MAX_SNOOZE_HOURS
        merged["snooze_hours"] = normalize_snooze_hours(hours)
    # Automatic skip follows the same rule, and a change to another type removes it.
    # It never changes ``next_due``: the clock reads it (``automatic_skip.py``).
    if automatic_skip.AUTOMATIC_SKIP in updates:
        late = normalize_automatic_skip(
            updates[automatic_skip.AUTOMATIC_SKIP],
            merged["recurrence_type"],
            managed_by,
        )
        merged.pop(automatic_skip.AUTOMATIC_SKIP, None)
        if late:
            merged[automatic_skip.AUTOMATIC_SKIP] = late
    elif merged["recurrence_type"] != REC_FIXED:
        merged.pop(automatic_skip.AUTOMATIC_SKIP, None)
    # Checked against the *merged* task rather than the payload: requiring a scan with
    # no tag to scan would lock the task out of every completion surface, and that
    # state is reachable by clearing the tag alone (leaving the flag standing) just as
    # easily as by setting the flag alone.
    if merged.get("require_tag_scan") and not merged.get("tag_id"):
        raise TaskValidationError("require_tag_scan needs a linked tag")

    # A triggered or sensor task has no schedule: its next_due is owned by the arm /
    # complete chokepoints (armed timestamp vs dormant None), so editing
    # name/notes/device/threshold must never recompute it (that would re-arm a dormant
    # "monitored" task). Re-targeting the sensor binding does not arm the task either;
    # the watcher re-evaluates it on the next tick / state change.
    recurrence_keys = {
        "recurrence_type",
        "interval",
        "unit",
        "freq",
        "rrule",
        "moved_occurrences",
        "anchor",
        "due",
        "sensor",
        "active_season",
    }
    new_type = merged.get("recurrence_type")
    # Recompute only when a recurrence field's *value* actually changed — not merely
    # because the key is present in the payload. The panel's edit form always sends
    # recurrence_type/due (and interval/unit for scheduled tasks), so keying off
    # presence recomputed next_due on every rename: it resurrected a completed one-off
    # (next_due derived from its past ``due``) and silently cancelled a snooze
    # (next_due snapped back to the schedule). Comparing merged-vs-existing keeps a
    # no-op field edit a no-op while still rescheduling on a genuine change.
    #
    # The comparison is by meaning, not by text (B08-1). The panel sends a date as UTC
    # text with milliseconds, and a service stores it with the local offset and
    # microseconds. The same instant in 2 forms is not a change, so the stored text
    # stays and ``next_due`` stays.
    for key in ("due", "anchor", "active_season"):
        if key in updates and _same_schedule_value(
            key, merged.get(key), existing.get(key)
        ):
            merged[key] = existing.get(key)
    recurrence_changed = any(
        key in updates and merged.get(key) != existing.get(key)
        for key in recurrence_keys
    )
    if (
        new_type in (REC_FIXED, REC_FLOATING)
        and not type_changed
        and recurrence_changed
    ):
        schedule_edit.after_edit(existing, merged, now=now, due_time=due_time)
    elif new_type not in (REC_TRIGGERED, REC_SENSOR, REC_USE) and recurrence_changed:
        merged["next_due"] = recurrence.compute_next_due(
            merged, now=now, due_time=due_time
        ).isoformat()
    elif new_type == REC_USE:
        # A use task has no due date to recompute, in either direction. Converting an
        # existing scheduled task into one drops its stale schedule date (carried
        # verbatim it would render as permanently overdue on a task nothing can
        # complete out of that state), and editing a use task's name must not invent
        # one. Unconditional, unlike the 2 branches below: there is no state here to
        # preserve, so the from-type does not matter.
        merged["next_due"] = None
    elif new_type == REC_SENSOR and old_type != REC_SENSOR:
        # Converting an existing (e.g. floating, due-now) task into a sensor task: it
        # starts dormant like a freshly-built one, so the watcher arms it only when the
        # bound reading meets the condition (rather than inheriting a stale due date).
        merged["next_due"] = None
    elif new_type == REC_TRIGGERED and old_type != REC_TRIGGERED:
        # Converting a scheduled (floating/fixed/one-off) or sensor task into a
        # condition-driven one: the old next_due is a stale schedule date that has no
        # meaning for a triggered task — carried verbatim it would render as "armed" at
        # an arbitrary past/future instant. Reset to the fresh-build state — armed now,
        # exactly like ``build_task`` creates a triggered task — so the owner can
        # complete it to dormancy or let it re-arm on the next condition.
        merged["next_due"] = recurrence.compute_next_due(merged, now=now).isoformat()
    return merged
