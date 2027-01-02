"""Pure evaluation logic for sensor-based tasks (usage meters / numeric thresholds).

A sensor-based task (``recurrence_type == "sensor"``) carries a ``sensor`` binding
(see :func:`models.normalize_sensor`) and derives its armed/dormant state from a
live numeric reading. This module turns "the task's stored state + the current
reading + the prior edge state" into a single **decision** the store/watcher then
applies. It imports nothing from Home Assistant, so every branch — the comparison
operators, the meter delta, the rising-edge + hold detection, the meter-reset
re-baseline — is unit-testable with plain dicts and an injected ``now`` (the
HA-aware reading enumeration and state subscription live in ``sensor_watcher.py``).

Three modes:

* ``usage`` (a meter) — generalizes ``floating`` from elapsed *time* to elapsed
  sensor *units*: armed when ``reading - baseline >= target``. ``baseline`` is the
  reading captured at creation / last completion (the store resets it on completion);
  a reading below the baseline means the meter was reset/replaced, so we re-baseline
  rather than stay stuck. Stateless beyond the persisted ``baseline``. An optional
  ``also_every`` adds a **time backstop** so a usage task can express a real service
  interval — "every 300 hours *or* 6 months, whichever comes first" — with
  ``combinator`` choosing whichever-first (``any``) or both-required (``all``).
* ``threshold`` — armed on the ``false -> true`` rising edge of a comparison against
  a fixed value, after an optional ``for_seconds`` hold. The "was the condition true
  last tick" flag and the crossing timestamp are carried by the caller (held in
  coordinator memory, baselined on startup) so a restart never replays a spurious arm.
* ``state`` — the same rising edge, but the condition is ``entity state == state``
  rather than a numeric comparison. This is what makes a **binary sensor** usable: a
  robot vacuum's "water tank low" or a device's ``battery_almost_empty`` report
  ``on``/``off``, so the numeric modes can never see them. Because it compares the
  state *string* it is not binary-only — ``vacuum.x == "docked"`` works the same way.

``threshold`` and ``state`` differ only in how "is the condition true right now" is
computed, so the edge machinery they share — rising-edge detection, the hold timer,
consuming a crossing so a steady-true sensor never re-arms, and the optional
``clear_on_recover`` — lives once in :func:`_evaluate_edge` and both delegate to it.

Every edge decision also reports **when its pending hold completes**
(:func:`hold_due_at`). A hold ends in its own time, so the watcher books one
re-evaluation for that moment. It does not wait for a state change, which a quiet — or
absent — entity never sends.

A hold measures **unbroken** truth. A reading that says nothing — a missing,
``unavailable`` or ``unknown`` entity — decides nothing and ends a pending hold, so
the next true reading starts the clock again (:func:`_evaluate_indeterminate`).
"""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta, tzinfo
from itertools import pairwise
from typing import Any

from . import due_cause, recurrence, undo_chain
from .const import (
    REC_SENSOR,
    SENSOR_CMP_EQ,
    SENSOR_CMP_GE,
    SENSOR_CMP_GT,
    SENSOR_CMP_LE,
    SENSOR_CMP_LT,
    SENSOR_CMP_NE,
    SENSOR_COMBINATOR_ALL,
    SENSOR_MODE_AVAILABILITY,
    SENSOR_MODE_STATE,
    SENSOR_MODE_TEMPLATE,
    SENSOR_MODE_THRESHOLD,
    SENSOR_MODE_USAGE,
)

# The key of a log entry that has no reading and still set a baseline: the user cleared
# the reading, or the sensor was unavailable and the next reading set the baseline.
# Bookkeeping of the store like ``meter_start``, not a field of the user.
METER_SET = "meter_set"
# The bookkeeping of a log entry for its meter.
METER_KEYS = ("meter_start", METER_SET)
# The key of a log entry with a reading of a different meter than the one that the task
# reads now. Its value names that meter (see :func:`meter_id`), so the key goes away
# again when the task gets that meter back. The entry stays out of the count.
OLD_METER = "old_meter"


def meter_record(entry: dict[str, Any]) -> dict[str, Any]:
    """The :data:`OLD_METER` key of a log *entry*, or ``{}`` if it has none."""
    meter = entry.get(OLD_METER)
    return {OLD_METER: meter} if isinstance(meter, str) else {}


# Decision actions returned by the evaluators (the store/watcher dispatches on these):
ACTION_ARM = "arm"  # set next_due = now and fire EVENT_TASK_TRIGGERED
ACTION_REBASELINE = "rebaseline"  # persist a new usage baseline (silent bookkeeping)
# Clear an armed threshold/state task because its condition recovered and the binding
# opted into ``clear_on_recover``. The watcher applies it as a real completion.
ACTION_CLEAR = "clear"
# The 2 results of the check that an edit of the limit asks for (``due_cause``): the
# task is no longer due, with no completion, or it stays due under the new limit.
ACTION_RELEASE = "release"
ACTION_KEEP = "keep"


# The modes whose decision needs carried edge state (was the condition true last
# tick, when did it cross). ``usage`` is the odd one out: it compares the live
# reading against a persisted ``baseline``, so it carries no edge at all.
_EDGE_MODES = (
    SENSOR_MODE_THRESHOLD,
    SENSOR_MODE_STATE,
    SENSOR_MODE_AVAILABILITY,
    SENSOR_MODE_TEMPLATE,
)


# parity: edge_sensor_modes
def holds_edge_state(mode: Any) -> bool:
    """Whether a binding in *mode* carries rising-edge state between evaluations.

    The watcher baselines that edge state on startup so an already-true condition
    does not replay as a fresh crossing. A task made after the last baseline pass
    must be left out of it, and this is the test that says which tasks have an edge
    to leave out. An unknown mode reads as ``usage`` everywhere else, so it reads as
    "no edge" here too.
    """
    return mode in _EDGE_MODES


def sensor_config(task: dict[str, Any]) -> dict[str, Any] | None:
    """Return the ``sensor`` binding of a sensor task, or ``None``."""
    if task.get("recurrence_type") != REC_SENSOR:
        return None
    cfg = task.get("sensor")
    return cfg if isinstance(cfg, dict) else None


def bound_entity_id(task: dict[str, Any]) -> str | None:
    """The entity id a sensor task is bound to, or ``None``."""
    cfg = sensor_config(task)
    return cfg.get("entity_id") if cfg else None


def parse_reading(raw: Any) -> float | None:
    """Coerce a raw state / attribute value to ``float``, or ``None`` if not numeric.

    ``unknown`` / ``unavailable`` / empty values come through as non-numeric and are
    reported as ``None`` so the caller skips evaluation (never arming/clearing on a
    missing reading).
    """
    if raw is None:
        return None
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    # A NaN or an infinity is not a reading (B14-9). It compares as false or true to
    # every limit, so it is indeterminate, the same as ``unavailable``.
    return value if math.isfinite(value) else None


def compare(reading: float, comparison: str, value: float) -> bool:
    """Evaluate ``reading <comparison> value`` for a threshold task."""
    if comparison == SENSOR_CMP_GE:
        return reading >= value
    if comparison == SENSOR_CMP_LE:
        return reading <= value
    if comparison == SENSOR_CMP_GT:
        return reading > value
    if comparison == SENSOR_CMP_LT:
        return reading < value
    if comparison == SENSOR_CMP_EQ:
        return reading == value
    if comparison == SENSOR_CMP_NE:
        return reading != value
    raise ValueError(f"unknown comparison: {comparison!r}")


def latest_decision_ts(task: dict[str, Any]) -> str | None:
    """The timestamp of the most recent deliberate decision about *task*.

    The later of the last completion and the last skip, or ``None`` when there has
    been neither. Both reset a usage meter's baseline, so this is the entry that
    currently *anchors* the meter — which is what tells an undo whether it is
    restoring the anchor or just tidying an older row.

    A skip counts as a decision ("I looked, it doesn't need doing") and that is what
    makes skipping a usage task work: with the default ``combinator: "any"`` an
    elapsed time backstop re-arms the task no matter where the meter stands, so
    advancing only the baseline would leave a skipped task bouncing straight back on
    the next watcher tick.
    """
    stamps = [
        raw
        for raw in (
            task.get("last_completed"),
            *(entry.get("ts") for entry in task.get("skips", [])),
        )
        if raw
    ]
    # ISO-8601 with a consistent offset sorts lexicographically, but a store that has
    # seen a timezone change can hold mixed offsets, so compare parsed instants.
    parsed = []
    for raw in stamps:
        try:
            when = recurrence._parse(raw)
        except ValueError:
            continue
        if when is not None:
            parsed.append((when, raw))
    return max(parsed)[1] if parsed else None


def is_latest_decision(task: dict[str, Any], when: datetime) -> bool:
    """Whether a Done or a Skip at *when* is the latest decision about *task*.

    *task* is the task before that decision. A second decision at the same instant is
    the latest one too. Only the latest decision resets the meter and clears the steps.
    An older one fills in the log.
    """
    latest = recurrence._parse(latest_decision_ts(task))
    return latest is None or when >= latest


def is_latest_entry(task: dict[str, Any], log: str, ts: str) -> bool:
    """Whether the entry at *ts* in *log* is the latest Done or Skip of *task*.

    At 1 instant, a skip is before a completion. An undo of the latest entry puts back
    what that entry reset: the meter and the steps.
    """
    after = log == "skips" and _entry_at(task, "completions", ts) is not None
    return ts == latest_decision_ts(task) and not after


def backstop_due(
    task: dict[str, Any], cfg: dict[str, Any], *, tz: tzinfo | None = None
) -> datetime | None:
    """When a usage task's time backstop comes due, or ``None`` if it has none.

    The backstop measures time since the last decision about the task (see
    :func:`latest_decision_ts`), falling back to ``created`` while there has been
    none. Deliberately *not* anchored to the meter baseline: a meter reset — a
    replaced controller, a rolled-over counter — is not a decision about the task,
    and must not silently push the calendar half of the interval out.
    """
    also_every = cfg.get("also_every")
    if not isinstance(also_every, dict):
        return None
    raw_anchor = latest_decision_ts(task) or task.get("created")
    if not raw_anchor:
        return None
    try:
        anchor = recurrence._parse(raw_anchor)
    except ValueError:
        return None
    if anchor is None:
        return None
    if tz is not None:
        # Count the interval on Home Assistant's wall clock, not in the stored UTC
        # offset, so a daylight-saving change does not move it by 1 hour (B07-4).
        anchor = anchor.astimezone(tz)
    try:
        return recurrence.add_interval(
            anchor, int(also_every["interval"]), str(also_every["unit"])
        )
    except (OverflowError, ValueError):
        # The backstop comes due after year 9999, so it has no date.
        return None


# ── The start of a usage meter, and the log entries that set it ──────────────────
#
# A completion or a skip of a usage task starts the count again from its reading. The
# entry keeps ``meter_start``: the baseline from before it, so that an undo can put it
# back. An entry with no ``meter_start`` never set this meter. Such an entry is from
# before the key existed, from a different type of task, or from a late Done that only
# filled in the log. So its reading can be a different quantity, and it does not move
# the baseline unless the baseline is that same reading.


def _usage_config(task: dict[str, Any]) -> dict[str, Any] | None:
    """The sensor binding of *task* if it counts the use of a meter, else ``None``."""
    cfg = sensor_config(task)
    return cfg if cfg and cfg.get("mode") == SENSOR_MODE_USAGE else None


def _entry_at(task: dict[str, Any], log: str, ts: str) -> dict[str, Any] | None:
    """The entry of *log* (``completions`` or ``skips``) at *ts*."""
    return next((e for e in task.get(log) or [] if e.get("ts") == ts), None)


def _meter_value(entry: dict[str, Any]) -> Any:
    """The baseline that *entry* set: its reading, or the reading it had at first."""
    reading = entry.get("reading")
    return entry.get(METER_SET) if reading is None else reading


def _order(log: str, entry: dict[str, Any]) -> tuple[datetime, bool]:
    """The place of *entry* in time. At 1 instant, a skip is before a completion."""
    return (datetime.fromisoformat(entry["ts"]), log == "completions")


def _sets_baseline(task: dict[str, Any], log: str, entry: dict[str, Any]) -> bool:
    """Whether the baseline of *task* comes from *entry*, by the order of the log.

    That is the latest entry that reset the meter. A late Done only fills in the log,
    so it does not take this role from an older entry.
    """
    if "meter_start" not in entry:
        return is_latest_entry(task, log, entry["ts"])
    at = _order(log, entry)
    return all(link.at <= at for _entry, link in _meter_links(task))


def baseline_after_delete(
    task: dict[str, Any],
    removed: dict[str, Any],
    *,
    was_latest: bool,
) -> tuple[bool, float | None]:
    """Decide the baseline after the completion or skip *removed* left *task*.

    Returns ``(should_set, new_baseline)``. *was_latest* says that the baseline came
    from *removed* by the order of the log. Then the undo puts back ``meter_start``, so
    the progress of the user (3,000 of 10,000 miles) comes back. A baseline that is not
    the reading of *removed* is one that the user or a meter reset set later, and it
    stays. An entry with no reading and no ``METER_SET`` is from before that key
    existed, so its undo always puts the old baseline back if it knows one.

    An entry from before ``meter_start`` existed has only its reading. If the baseline
    is that reading, the reading of the latest completion that stays is the one from
    before it. With no such reading the baseline is ``None``, and the watcher starts
    again from its next valid reading.
    """
    cfg = _usage_config(task)
    if cfg is None or not was_latest:
        return (False, None)
    value = _meter_value(removed)
    baseline = cfg.get("baseline")
    if "meter_start" in removed:
        start = removed["meter_start"]
        older = value is None and METER_SET not in removed and start is not None
        return (True, start) if value == baseline or older else (False, None)
    if value is None or value != baseline or OLD_METER in removed:
        return (False, None)
    latest = _entry_at(task, "completions", task.get("last_completed") or "") or {}
    return (True, None if OLD_METER in latest else latest.get("reading"))


def set_baseline(task: dict[str, Any], baseline: float) -> None:
    """Start the count of *task* from *baseline*, a reading that the watcher took.

    With no baseline now, the sensor was not available at the latest completions and
    skips. Then *baseline* is the first reading after them, so it is also the value
    that they set. An undo of 1 of them then knows which number to take away.
    """
    cfg = _usage_config(task)
    if cfg is None:
        return
    if cfg.get("baseline") is None:
        linked = sorted(_meter_links(task), key=lambda pair: pair[1].at, reverse=True)
        for entry, link in linked:
            if link.after is not None:
                break
            entry[METER_SET] = baseline
            if link.before is not None:
                break
            entry["meter_start"] = baseline
    cfg["baseline"] = baseline


def record_decision(
    task: dict[str, Any],
    log: str,
    ts: str,
    reading: float | None,
    *,
    before: dict[str, Any],
) -> None:
    """Reset the meter of *task* to *reading* for the new entry at *ts* in *log*.

    *before* is the task without the new entry. An entry older than the latest
    completion or skip only fills in the log, and the baseline stays where the later
    decision set it (B07-3). ``None`` as *reading* clears the baseline, so the watcher
    starts from the first valid reading after the completion and not from a stale one.

    A second entry at the same instant takes the place of the first one. So it keeps
    the ``meter_start`` of the first, and an undo gives the state from before both.
    """
    cfg = _usage_config(task)
    entry = _entry_at(task, log, ts)
    if cfg is None or entry is None:
        return
    first = _entry_at(before, log, ts)
    if first is not None and "meter_start" in first:
        entry["meter_start"] = first["meter_start"]
        if not _sets_baseline(task, log, entry):
            edit_reading(task, log, ts, first)
            return
    else:
        if not is_latest_decision(before, datetime.fromisoformat(ts)):
            return
        if log == "skips" and _entry_at(before, "completions", ts):
            return
        entry["meter_start"] = cfg.get("baseline")
    if reading is None:
        # :func:`set_baseline` writes the first reading after this entry here.
        entry[METER_SET] = None
    cfg["baseline"] = reading


def edit_reading(
    task: dict[str, Any], log: str, ts: str, old: dict[str, Any]
) -> float | None:
    """Move the meter after an edit of the entry at *ts*, and return the new baseline.

    *old* is the entry from before the edit. Returns ``None`` when the baseline stays.

    Only the entry that the baseline comes from moves it. An edit of an older one
    corrects the ``meter_start`` of the next entry, so a later undo gives the corrected
    reading. An edit form sends each field back, so the same reading moves nothing: a
    note edit must not undo ``set_task_meter``. A cleared reading moves nothing too,
    because the user removed a number and gave no new one. The entry then keeps the
    number in ``METER_SET``, so the log stays a chain.
    """
    cfg = _usage_config(task)
    entry = _entry_at(task, log, ts)
    if cfg is None or entry is None or OLD_METER in entry:
        return None
    was, reading = _meter_value(old), entry.get("reading")
    if reading is None:
        if was is not None or METER_SET in old:
            entry[METER_SET] = was
        return None
    entry.pop(METER_SET, None)
    if reading == was:
        return None
    baseline = cfg.get("baseline")
    if not _sets_baseline(task, log, entry):
        if "meter_start" in entry:
            at = _order(log, entry)
            linked = _meter_links(task)
            undo_chain.correct([link for _e, link in linked], at, was, reading)
            _store_meter_links(linked)
        return None
    if "meter_start" not in entry:
        if was is None:
            # The user gives this meter a reading now, so the entry sets it from here.
            entry["meter_start"] = baseline
        elif was != baseline:
            return None
    if reading == baseline:
        return None
    cfg["baseline"] = reading
    return float(reading)


def keep_meter(
    task: dict[str, Any], replaced: list[tuple[str, dict[str, Any]]]
) -> None:
    """Keep the meter bookkeeping of the entries that an import replaced in *task*.

    *replaced* is the log name and the stored entry for each one. A different reading in
    the document corrects the chain, as :func:`edit_reading` does. But the document has
    a baseline of its own. So the baseline of the task moves only if it is still the
    reading that the import replaced.
    """
    # Each entry gets its stored start first, because a correction changes the start of
    # the next entry, which can be in the document too.
    for log, stored in replaced:
        entry = _entry_at(task, log, stored["ts"])
        if entry is not None:
            entry.pop(OLD_METER, None)
            keys = (*METER_KEYS, OLD_METER)
            entry.update({key: stored[key] for key in keys if key in stored})
    cfg = _usage_config(task)
    if cfg is None:
        return
    for log, stored in sorted(replaced, key=lambda pair: _order(*pair)):
        if "meter_start" not in stored:
            continue
        baseline = cfg.get("baseline")
        edit_reading(task, log, stored["ts"], stored)
        if baseline != _meter_value(stored):
            cfg["baseline"] = baseline


def delete_decision(
    task: dict[str, Any], log: str, removed: dict[str, Any], *, before: dict[str, Any]
) -> None:
    """Undo what *removed* did to the meter of *task*. *before* still has the entry."""
    was_latest = _sets_baseline(before, log, removed)
    unlink_meter_start(task, log, removed)
    should_set, baseline = baseline_after_delete(task, removed, was_latest=was_latest)
    cfg = _usage_config(task)
    if should_set and cfg is not None:
        cfg["baseline"] = baseline


def move_decision(
    task: dict[str, Any],
    log: str,
    old: dict[str, Any],
    new_ts: str,
    *,
    before: dict[str, Any],
) -> None:
    """Move the meter with the entry *old*, which is at *new_ts* in *task* now.

    *before* is the task from before the move. An entry that was at *new_ts* already is
    gone, so this undoes that one first.
    """
    replaced = _entry_at(before, log, new_ts)
    if replaced is not None and replaced.get("ts") != old.get("ts"):
        # The moved entry stands at its old place while the other one goes.
        old = dict(old)
        others = [e for e in task.get(log) or [] if e.get("ts") != new_ts]
        between = {**task, log: [*others, old]}
        delete_decision(between, log, replaced, before=before)
        moved = _entry_at(task, log, new_ts)
        if moved is not None and "meter_start" in old:
            moved["meter_start"] = old["meter_start"]
    move_meter_start(task, log, old, new_ts)


def meter_id(task: dict[str, Any]) -> str:
    """Which meter a usage *task* reads: its entity and attribute, else ``""``."""
    cfg = _usage_config(task)
    if cfg is None:
        return ""
    return ":".join(filter(None, (cfg.get("entity_id"), cfg.get("attribute"))))


def rename_meter(task: dict[str, Any], old_id: str, new_id: str) -> bool:
    """Follow a renamed entity in the :data:`OLD_METER` names of *task*.

    Returns whether a name changed.
    """
    changed = False
    for log in ("completions", "skips"):
        for entry in task.get(log) or []:
            entity, colon, attribute = str(entry.get(OLD_METER, "")).partition(":")
            if entity == old_id:
                entry[OLD_METER] = f"{new_id}{colon}{attribute}"
                changed = True
    return changed


def change_meter(task: dict[str, Any], before: dict[str, Any]) -> None:
    """Sort the log of *task* after a change of its meter. *before* is the old task.

    The entries of the old meter get :data:`OLD_METER`. The entries of the new one, from
    an earlier time, lose it. The meter starts go away, because an undo of an old entry
    must not put one of them on the new meter. The logs are new lists, so *before* does
    not change.
    """
    old, new = meter_id(before), meter_id(task)
    if old == new:
        return
    for log in ("completions", "skips"):
        entries = []
        for entry in task.get(log) or []:
            meter = entry.get(OLD_METER, old)
            entry = {k: v for k, v in entry.items() if k not in METER_KEYS}
            entry.pop(OLD_METER, None)
            entries.append(entry if meter == new else {**entry, OLD_METER: meter})
        if entries:
            task[log] = entries


def _meter_links(
    task: dict[str, Any],
) -> list[tuple[dict[str, Any], undo_chain.Link]]:
    """Each completion and skip of *task* that reset the meter, with its link."""
    return [
        (entry, meter_link(log, entry))
        for log in ("completions", "skips")
        for entry in task.get(log) or []
        if "meter_start" in entry
    ]


def meter_link(log: str, entry: dict[str, Any]) -> undo_chain.Link:
    """The meter start that *entry* replaced, and the baseline that it set."""
    return undo_chain.Link(
        at=_order(log, entry),
        before=entry["meter_start"],
        after=_meter_value(entry),
    )


def _store_meter_links(
    linked: list[tuple[dict[str, Any], undo_chain.Link]],
) -> None:
    for entry, link in linked:
        entry["meter_start"] = link.before


def unlink_meter_start(task: dict[str, Any], log: str, removed: dict[str, Any]) -> None:
    """Close the chain of meter starts after *removed* left the log of *task*."""
    if "meter_start" not in removed:
        return
    linked = _meter_links(task)
    undo_chain.remove([link for _entry, link in linked], meter_link(log, removed))
    _store_meter_links(linked)


def move_meter_start(
    task: dict[str, Any], log: str, old: dict[str, Any], new_ts: str
) -> None:
    """Close the chain of meter starts after the entry *old* moved to *new_ts*.

    *task* holds the moved entry. The baseline of the meter moves too, when the entry
    was the latest one or is the latest one now.
    """
    cfg = _usage_config(task)
    if cfg is None or "meter_start" not in old:
        return
    linked = _meter_links(task)
    target = _entry_at(task, log, new_ts)
    moved = next(link for entry, link in linked if entry is target)
    others = [link for _entry, link in linked if link is not moved]
    cfg["baseline"] = undo_chain.move(
        others, meter_link(log, old), moved, cfg.get("baseline")
    )
    _store_meter_links(linked)


def usage_intervals(task: dict[str, Any]) -> list[float]:
    """The usage recorded between consecutive completions of *task*, oldest first.

    A usage task logs the meter reading at each completion, so the difference between
    two consecutive readings is the usage that service interval ran: an oil change
    logged at 134,800 km and then at 150,200 km ran 15,400 km. Returns an empty list
    when fewer than two completions carry a reading.

    Only completions count. A skip also resets the meter, but it is the record of work
    that was *not* done, so an interval that spans one is still one service interval
    and is reported whole. This matches the panel, where a skip never counts toward
    the completion tally or the cadence.

    Entries are ordered by parsed timestamp, not by position: ``completions`` keeps
    insertion order, so a back-dated completion sits at the end of the list, and a
    store that has seen a timezone change can hold mixed offsets.

    An entry with :data:`OLD_METER` has no reading of this meter. There is no interval
    across it, because the meter did not see all of the use. A negative difference is
    dropped, because the meter was reset or replaced between the two completions (see
    :func:`evaluate_usage`) and there is no usage figure to report. A zero difference
    is kept: two completions at the same reading are 0 units apart, which is a real
    answer.
    """
    dated: list[tuple[datetime, float | None]] = []
    for entry in task.get("completions", []):
        raw_reading = entry.get("reading")
        reading: float | None = None
        if OLD_METER not in entry:
            if isinstance(raw_reading, bool) or not isinstance(
                raw_reading, (int, float)
            ):
                continue
            reading = float(raw_reading)
            if not math.isfinite(reading):
                continue
        raw_ts = entry.get("ts")
        if not raw_ts:
            continue
        try:
            when = recurrence._parse(raw_ts)
        except ValueError:
            continue
        # Here for the type checker only: ``_parse`` returns ``None`` just for a
        # ``None`` input, which the falsy guard above already skipped.
        if when is None:  # pragma: no cover, no mutate - unreachable
            continue  # pragma: no mutate - already required a truthy stamp
        # A stamp with no UTC offset cannot be ordered against one that has one:
        # Python refuses to compare the two at all, which would raise out of the
        # entity's attributes, and the panel's JavaScript would silently read it as
        # the viewer's own zone. Neither is an answer, so both sides drop it. Nothing
        # Home Keeper writes is offset-free; hand-edited storage can be.
        if when.tzinfo is None:
            continue
        dated.append((when, reading))
    dated.sort(key=lambda pair: pair[0])
    readings = [reading for _when, reading in dated]
    return [
        now - last
        for last, now in pairwise(readings)
        if last is not None and now is not None and now >= last
    ]


# parity: usage_intervals
def usage_interval_stats(task: dict[str, Any]) -> dict[str, float]:
    """Summary figures over :func:`usage_intervals`, or ``{}`` when there are none.

    ``last`` is the most recent interval, ``average`` is the mean, and ``shortest``
    and ``longest`` are the range. Together they answer "did this one run short?",
    which a list of readings alone does not.

    Empty for a task that is not a usage meter, so a caller does not check the mode
    itself. A ``threshold`` task records a reading too, but that reading is a
    measurement (airflow at 58%) and not a meter that only climbs, so the difference
    between two of them is not usage.
    """
    cfg = sensor_config(task)
    if cfg is None or cfg.get("mode") != SENSOR_MODE_USAGE:
        return {}
    intervals = usage_intervals(task)
    if not intervals:
        return {}
    return {
        "last": intervals[-1],
        "average": sum(intervals) / len(intervals),
        "shortest": min(intervals),
        "longest": max(intervals),
    }


def evaluate_usage(
    task: dict[str, Any],
    *,
    reading: float | None,
    reset_candidate: float | None = None,
    now: datetime,
) -> dict[str, Any]:
    """Decide the action for a usage (meter) task given the live ``reading``.

    Returns a decision dict carrying both the action and the next
    ``reset_candidate`` edge state (the caller holds it across ticks, mirroring the
    threshold evaluator's carried edge state):

    * ``{"action": "rebaseline", "baseline": <reading>, "reset_candidate": None}`` —
      no baseline yet (fresh task), or a **second consecutive** below-baseline
      reading (a debounced meter reset / replacement); stamp the current reading and
      clear the candidate.
    * ``{"action": None, "reset_candidate": <reading>}`` — a *first* below-baseline
      reading. Don't re-baseline yet: a momentary sensor blip to 0 (or any transient
      dip) looks identical to a real reset, so we require it to persist for two ticks.
    * ``{"action": "arm", "reset_candidate": None}`` — dormant and the task's condition
      is met: the meter advanced ``target`` units past the baseline, and/or the time
      backstop elapsed, per ``combinator``.
    * ``{"action": None, "reset_candidate": None}`` — nothing to do; any pending
      reset candidate is cleared because this reading is at/above the baseline.

    Re-baselining is checked before arming, so a meter reset can never both reset and
    arm in the same evaluation.

    ``reading`` is **optional**: a task carrying a time backstop must still be able to
    come due while its bound entity is unavailable (a printer that's been unplugged for
    a year still needs its annual service). With no reading, the meter half simply can't
    be met and the baseline is left alone.
    """
    cfg = sensor_config(task)
    assert cfg is not None
    raw_baseline = cfg.get("baseline")
    if reading is not None:
        if raw_baseline is None:
            return {
                "action": ACTION_REBASELINE,
                "baseline": reading,
                "reset_candidate": None,
            }
        if reading < float(raw_baseline):
            # Meter reset / rolled over / part replaced — but debounce it: a single
            # below-baseline reading may be a transient blip. Only re-anchor once a
            # prior tick already saw a below-baseline reading.
            if reset_candidate is not None:
                return {
                    "action": ACTION_REBASELINE,
                    "baseline": reading,
                    "reset_candidate": None,
                }
            return {"action": None, "reset_candidate": reading}
        # At/above baseline: any pending reset candidate was a blip — clear it.
        reset_candidate = None

    if due_cause.pending_check(task) is not None:
        reached = usage_condition(task, reading=reading, now=now)
        if reached is None:
            return {"action": None, "reset_candidate": reset_candidate}
        return {
            "action": ACTION_KEEP if reached else ACTION_RELEASE,
            "reset_candidate": None,
        }

    armed = task.get("next_due") is not None
    if not armed and usage_condition(task, reading=reading, now=now):
        return {"action": ACTION_ARM, "reset_candidate": None}
    return {"action": None, "reset_candidate": reset_candidate}


def usage_condition(
    task: dict[str, Any], *, reading: float | None, now: datetime
) -> bool | None:
    """Whether the condition of a usage task is true, or ``None`` if unknown.

    It is unknown when there is no *reading* and the time backstop does not decide.
    A meter with no baseline has not advanced, so its half is false.
    """
    cfg = sensor_config(task)
    assert cfg is not None
    baseline = cfg.get("baseline")
    usage_met: bool | None = None
    if reading is not None:
        usage_met = baseline is not None and reading - float(baseline) >= float(
            cfg["target"]
        )
    due_at = backstop_due(task, cfg, tz=now.tzinfo)
    if due_at is None:
        return usage_met
    # The time half decides alone when it is false for ``all`` or true for ``any``.
    time_met = now >= due_at
    if time_met == (cfg.get("combinator") == SENSOR_COMBINATOR_ALL):
        return usage_met
    return time_met


def condition_fingerprint(task: dict[str, Any]) -> tuple[Any, ...]:
    """What the carried edge state of *task* was measured against.

    The caller holds "was the condition true last tick" and "when did it cross" in
    memory, and both are answers about **one** condition. Edit the task — or edit the
    declarative companion that owns it — and the answers describe a question nobody
    is asking any more: a task moved from "below 20%" to "below 50%" carried a
    ``condition_met`` that had been decided against the old limit, so a battery already
    at 30% stayed dormant until it rose above 50% and fell back through it.

    So the caller compares this fingerprint with the one it recorded and starts the
    edge afresh when they differ. The entity and the condition are in it. The hold and
    ``clear_on_recover`` are not: neither decides whether the condition is true, and
    a longer hold applies to the crossing already running without discarding it.
    """
    cfg = sensor_config(task) or {}
    return (
        cfg.get("entity_id"),
        cfg.get("attribute"),
        cfg.get("mode"),
        cfg.get("comparison"),
        cfg.get("value"),
        cfg.get("state"),
        # A ``template`` binding keeps its whole condition in this one string, so
        # leaving it out would make every template edit invisible here — exactly the
        # "below 20%" to "below 50%" bug the docstring describes, with no other field
        # changing to cover for it.
        cfg.get("template"),
    )


def definition(task: dict[str, Any]) -> tuple[Any, ...]:
    """What decides when *task* is due, and if a normal reading completes it.

    :func:`condition_fingerprint` with the usage fields and ``clear_on_recover``.
    The ``baseline`` is progress and the hold is a delay, so they are not in it.
    """
    cfg = sensor_config(task) or {}
    return (
        condition_fingerprint(task),
        cfg.get("target"),
        cfg.get("also_every"),
        cfg.get("combinator"),
        auto_clears(task),
    )


def auto_clears(task: dict[str, Any]) -> bool:
    """Whether a reading that goes back to normal completes *task* (Auto-clear)."""
    return bool((sensor_config(task) or {}).get("clear_on_recover"))


def edit_ends_due(
    before: dict[str, Any],
    after: dict[str, Any],
    *,
    was_met: bool | None,
    is_met: bool | None,
) -> bool:
    """Whether a changed definition sends the due task *after* back to waiting.

    *was_met* and *is_met* answer the old and the new condition for the reading at the
    time of the edit. ``None`` means that the reading decides nothing. Then the task
    stays due, and the first definite reading decides (:mod:`due_cause`).

    With Auto-clear, a due task stands for a condition that is true. With no
    Auto-clear, the user completes the task, also after the reading went back to
    normal. So the task waits only if the edit itself, and not the reading, made the
    condition false. A meter does not go back, so there the edit always decides for a
    task that its limit made due.
    """
    return is_met is False and (
        was_met is True
        or auto_clears(before)
        or auto_clears(after)
        or (
            (sensor_config(after) or {}).get("mode") == SENSOR_MODE_USAGE
            and due_cause.cause_of(before) == due_cause.CAUSE_LIMIT
        )
    )


def hold_due_at(
    task: dict[str, Any], *, crossed_at: datetime | None, now: datetime
) -> datetime | None:
    """When a pending ``for_seconds`` hold completes, or ``None`` if none is pending.

    A hold is pending when the task carries an unconsumed crossing (*crossed_at*), is
    still dormant, and that crossing is younger than ``for_seconds``. The caller books
    one re-evaluation for the returned moment, because the hold ends in its own time.
    A bound entity that has gone quiet — or gone away, which is the very thing the
    ``availability`` mode watches for — sends no further state change, so without that
    booking the task waits for whatever periodic pass comes next.

    A hold that is already due returns ``None``. A timer cannot help there: the same
    evaluation arms the task if it can, so only new information about the entity moves
    a task that stayed dormant.
    """
    cfg = sensor_config(task)
    if cfg is None or crossed_at is None or task.get("next_due") is not None:
        return None
    # Add in UTC (X04-8). Python adds to a datetime in its own zone as wall-clock
    # time, so a hold across a DST change gets 1 hour shorter or longer.
    due = _utc(crossed_at) + timedelta(seconds=int(cfg.get("for_seconds") or 0))
    return due if due > now else None


def _decided_since(task: dict[str, Any], crossed_at: datetime) -> bool:
    """Whether a completion or a skip of *task* came at or after *crossed_at*.

    :func:`latest_decision_ts` gives only a stamp that parses.
    """
    raw = latest_decision_ts(task)
    decided = recurrence._parse(raw) if raw is not None else None
    return decided is not None and _utc(decided) >= _utc(crossed_at)


def _utc(moment: datetime) -> datetime:
    """*moment* in UTC, so that subtraction and addition count real seconds."""
    return moment.astimezone(UTC)


def _evaluate_indeterminate(
    *, condition_met_prev: bool | None, crossed_at: datetime | None
) -> dict[str, Any]:
    """The decision for a reading that says nothing: decide nothing, break the hold.

    An indeterminate reading is a missing / ``unavailable`` / ``unknown`` entity for
    the ``state`` and ``threshold`` modes, and an entity that is not in the state
    machine yet for ``availability``. It is neither a match nor a recovery, so the
    action is always ``None``: a Zigbee dropout must not arm a task, and it must not
    complete a ``clear_on_recover`` one either.

    It does end a **pending hold**. A hold says the condition must be true for
    ``for_seconds`` without a break, and time with no reading is not time the
    condition was true. Carrying the crossing through the gap banked that time: a
    device that dropped off the network for an hour armed its task the moment it came
    back in the trigger state, whatever the hold said (#336). So an unconsumed
    crossing is dropped, and ``condition_met`` goes with it, because a carried
    ``True`` with no crossing cannot start the fresh hold the next true reading needs.

    A task with no pending crossing keeps its carried ``condition_met``: the condition
    was already met without a crossing (baselined at startup) or the crossing was
    consumed by an arm, and there the "no reading is not a recovery" rule is the whole
    decision. That is what stops a dropout from re-arming a task the user dealt with.
    """
    if crossed_at is not None:
        return {
            "action": None,
            "condition_met": False,
            "crossed_at": None,
            "hold_due_at": None,
        }
    return {
        "action": None,
        "condition_met": condition_met_prev,
        "crossed_at": None,
        "hold_due_at": None,
    }


def _evaluate_edge(
    task: dict[str, Any],
    cfg: dict[str, Any],
    *,
    met: bool,
    condition_met_prev: bool | None,
    crossed_at: datetime | None,
    now: datetime,
) -> dict[str, Any]:
    """Shared rising-edge + hold machinery for the ``threshold`` and ``state`` modes.

    Both modes answer the same question — "has the condition just become true, and has
    it stayed true long enough?" — and differ only in how *met* was computed, so the
    edge logic lives here once rather than in two copies that can drift.

    Returns ``{"action": "arm" | "clear" | None, "condition_met": bool,
    "crossed_at": dt|None, "hold_due_at": dt|None}``. ``hold_due_at`` is when the
    caller must evaluate this task again for its hold to complete (see
    :func:`hold_due_at`).

    ``crossed_at`` tracks an *unconsumed* rising edge: it is set when the condition
    goes ``false -> true`` and cleared the moment the task arms (or the condition
    recovers). So the task arms once per genuine crossing, after the optional
    ``for_seconds`` hold, and never re-arms while the condition merely stays true
    (including the steady-true state after a completion) — only a fresh false -> true
    crossing arms it again. ``condition_met``/``crossed_at`` are the caller's carried
    edge state (in coordinator memory, baselined on startup so an already-true sensor
    at boot — recorded as ``condition_met=True, crossed_at=None`` — does not arm).
    ``condition_met_prev=None`` means the baseline is unknown: the entity had no
    reading when the caller took it. The first definite reading then becomes the
    baseline and does not arm. A task that is armed does not keep a crossing, so a
    completion made while the condition is still true does not arm it again. A
    completion or a skip made during a pending hold consumes that crossing too.

    When the binding sets ``clear_on_recover``, a *falling* edge on an armed task also
    clears it (problem-sensor-mirror behaviour), so "fill the water tank" resolves
    itself if the tank is refilled without anyone pressing Done.
    """
    for_seconds = int(cfg.get("for_seconds") or 0)
    armed = task.get("next_due") is not None

    if due_cause.pending_check(task) is not None:
        # An edit changed the limit of a due task. The old limit made it due, so this
        # reading decides under the new one, and a condition that is false now is not
        # a recovery: the task goes dormant with no completion.
        keep = due_cause.settle_check(
            task, reached=met, for_seconds=for_seconds, now=now
        )
        # A hold that is longer now goes on from the date the task came due.
        waiting = datetime.fromisoformat(task["next_due"]) if met and not keep else None
        return {
            "action": ACTION_KEEP if keep else ACTION_RELEASE,
            "condition_met": met,
            "crossed_at": waiting,
            "hold_due_at": hold_due_at(
                {**task, "next_due": None}, crossed_at=waiting, now=now
            ),
        }

    if met and condition_met_prev is None:
        # The first definite reading after an unknown baseline is a baseline too, not
        # a crossing (B14-1). An entity that was not loaded yet when the watcher took
        # its baseline reports its real state later, and a condition that was true
        # all along must not read as a new crossing on each restart.
        return {
            "action": None,
            "condition_met": True,
            "crossed_at": None,
            "hold_due_at": None,
        }

    if not met:
        # Condition false: clear the hold so the next crossing starts fresh. An armed
        # task also clears itself if it opted in — the work stopped being needed.
        # A task that a person triggered is due without the condition, so only a
        # condition that was true can recover.
        recovered = (
            condition_met_prev or due_cause.cause_of(task) != due_cause.CAUSE_REQUEST
        )
        action = (
            ACTION_CLEAR
            if armed and cfg.get("clear_on_recover") and recovered
            else None
        )
        return {
            "action": action,
            "condition_met": False,
            "crossed_at": None,
            "hold_due_at": None,
        }

    # Condition is true. A rising edge starts a fresh (unconsumed) hold timer; a
    # continuation keeps whatever timer we had (``None`` once consumed/baselined).
    new_crossed_at = now if not condition_met_prev else crossed_at
    action = None
    if armed:
        # The armed state already stands for the condition, so a crossing seen now is
        # consumed at once (B14-5). If it stays, a completion made while the
        # condition is still true arms the task again on the next pass.
        new_crossed_at = None
    elif new_crossed_at is not None and _decided_since(task, new_crossed_at):
        # Done or Skip during the hold: the user dealt with this crossing, so it must
        # not arm the task when the hold ends. Only a new crossing arms it again.
        new_crossed_at = None
    elif new_crossed_at is not None:
        held = (_utc(now) - _utc(new_crossed_at)).total_seconds()
        if held >= for_seconds:
            action = ACTION_ARM
            new_crossed_at = None  # consume this crossing so we don't re-arm on it
    return {
        "action": action,
        "condition_met": True,
        "crossed_at": new_crossed_at,
        "hold_due_at": hold_due_at(task, crossed_at=new_crossed_at, now=now),
    }


def evaluate_threshold(
    task: dict[str, Any],
    *,
    reading: float | None,
    condition_met_prev: bool | None,
    crossed_at: datetime | None,
    now: datetime,
) -> dict[str, Any]:
    """Decide the action for a threshold task and return the next edge state.

    The condition is the binding's numeric ``comparison`` against ``value``; see
    :func:`_evaluate_edge` for the edge/hold semantics and the returned shape.

    ``reading`` is ``None`` when the bound entity is missing, ``unavailable``,
    ``unknown`` or not a number. Like the ``None`` state in :func:`evaluate_state`,
    that decides nothing — the task never arms on bad data — and it breaks a pending
    hold (see :func:`_evaluate_indeterminate`).
    """
    cfg = sensor_config(task)
    assert cfg is not None
    if reading is None:
        return _evaluate_indeterminate(
            condition_met_prev=condition_met_prev, crossed_at=crossed_at
        )
    return _evaluate_edge(
        task,
        cfg,
        met=compare(reading, cfg["comparison"], float(cfg["value"])),
        condition_met_prev=condition_met_prev,
        crossed_at=crossed_at,
        now=now,
    )


def evaluate_state(
    task: dict[str, Any],
    *,
    state: str | None,
    condition_met_prev: bool | None,
    crossed_at: datetime | None,
    now: datetime,
) -> dict[str, Any]:
    """Decide the action for a ``state`` task and return the next edge state.

    The condition is ``state == cfg["state"]`` — a plain string comparison, which is
    what lets a binary sensor (``on``/``off``) drive a task at all. See
    :func:`_evaluate_edge` for the edge/hold semantics and the returned shape.

    ``state`` is ``None`` when the bound entity is missing, ``unavailable`` or
    ``unknown``. That is **not** a recovery: treating a Zigbee dropout as "the
    condition went away" would silently complete every ``clear_on_recover`` task the
    first time its device fell off the mesh. A ``None`` state therefore decides
    nothing, and it ends a pending hold — see :func:`_evaluate_indeterminate`.
    """
    cfg = sensor_config(task)
    assert cfg is not None
    if state is None:
        return _evaluate_indeterminate(
            condition_met_prev=condition_met_prev, crossed_at=crossed_at
        )
    return _evaluate_edge(
        task,
        cfg,
        met=state == cfg["state"],
        condition_met_prev=condition_met_prev,
        crossed_at=crossed_at,
        now=now,
    )


# Availability statuses computed by ``sensor_watcher._availability_status`` and fed
# to :func:`evaluate_availability`. Kept as string constants (not a bool) because a
# missing entity (``"missing"``) is neither available nor unavailable — it's the
# "not yet loaded" indeterminate state that must not trigger a transition.
AVAILABILITY_AVAILABLE = "available"
AVAILABILITY_UNAVAILABLE = "unavailable"
AVAILABILITY_MISSING = "missing"


def evaluate_availability(
    task: dict[str, Any],
    *,
    status: str,
    condition_met_prev: bool | None,
    crossed_at: datetime | None,
    now: datetime,
) -> dict[str, Any]:
    """Decide the action for an ``availability`` task and return the next edge state.

    The condition is "the entity is unavailable" (``status == "unavailable"``). This
    is the mirror of :func:`evaluate_state` — same edge/hold machinery, opposite
    interpretation of "no reading": unavailability is the *signal*, not something to
    ignore. See :func:`_evaluate_edge` for the returned shape.

    ``status == "missing"`` is indeterminate (the entity is not yet loaded — e.g.
    early in HA startup), so it fabricates neither an arm nor a clear and it ends a
    pending hold. Mirrors the ``problem_sync`` "indeterminate does not fabricate"
    invariant. See :func:`_evaluate_indeterminate`.
    """
    cfg = sensor_config(task)
    assert cfg is not None
    if status == AVAILABILITY_MISSING:
        return _evaluate_indeterminate(
            condition_met_prev=condition_met_prev, crossed_at=crossed_at
        )
    return _evaluate_edge(
        task,
        cfg,
        met=status == AVAILABILITY_UNAVAILABLE,
        condition_met_prev=condition_met_prev,
        crossed_at=crossed_at,
        now=now,
    )


def evaluate_template(
    task: dict[str, Any],
    *,
    result: bool | None,
    condition_met_prev: bool | None,
    crossed_at: datetime | None,
    now: datetime,
) -> dict[str, Any]:
    """Decide the action for a ``template`` task and return the next edge state.

    The condition is simply *result* — the rendered template, already read as a
    boolean by the caller (``sensor_watcher.read_template_result``). Keeping the
    render on the HA-bound side is what lets this module stay pure and unit-testable:
    the decision here is the same edge/hold machinery the other modes use, and only
    the way *met* was computed differs. See :func:`_evaluate_edge` for the returned
    shape.

    ``result`` is ``None`` when the template could not be rendered, or when what it
    rendered is not a boolean. That is **indeterminate**, the policy
    :func:`evaluate_state` applies to a missing entity: it decides nothing and it ends
    a pending hold (see :func:`_evaluate_indeterminate`). Reading a broken template as
    "the condition went away" is the dangerous half — it would auto-complete every
    ``clear_on_recover`` task the first time a typo shipped, across every entity the
    declarative companion matched, and the completions would look like real ones.
    """
    cfg = sensor_config(task)
    assert cfg is not None
    if result is None:
        return _evaluate_indeterminate(
            condition_met_prev=condition_met_prev, crossed_at=crossed_at
        )
    return _evaluate_edge(
        task,
        cfg,
        met=result,
        condition_met_prev=condition_met_prev,
        crossed_at=crossed_at,
        now=now,
    )
