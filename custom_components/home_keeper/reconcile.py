"""Pure logic for the wear-part → maintenance-task reconciliation.

A wear part with a ``replace_interval`` yields a floating maintenance task attached
to the asset's device (so it reuses the existing to-do/calendar/per-task entities).
The task is keyed by ``source = {"part": {asset_id, part_id}}`` so the reconciler
exclusively owns it.

This module imports nothing from Home Assistant: it is a pure transformation over
plain dicts (assets, tasks) that :class:`store.HomeKeeperStore` wraps with
persistence. Keeping it pure lets the create/anchor/heal/orphan branches be
unit-tested directly (see ``tests/unit/test_reconcile.py``).
"""

from __future__ import annotations

from collections.abc import Callable, Container, Iterable, Mapping
from datetime import UTC, datetime, tzinfo
from typing import Any, TypeGuard

from . import due_cause, models, recurrence, schedule_edit
from .assets import (
    find_part,
    part_action,
    part_carried_uses,
    part_counts_uses,
    part_is_low,
    part_replace_backstop,
    part_tag_role,
    part_use_target,
    part_wants_buy_task,
    same_unit,
    stock_owner,
    use_retention_cap,
)
from .const import (
    APPLIANCE_FALLBACK_NAMES,
    BUY_TASK_NAME_TEMPLATES,
    DEFAULT_LANGUAGE,
    PART_ACTION_REPLACE,
    PART_ROLE_REPLACE,
    PART_ROLE_USE,
    PART_WEAR,
    REC_FLOATING,
    REC_ONE_OFF,
    REC_TRIGGERED,
    REC_USE,
    TASK_SOURCE_BUY,
    TASK_SOURCE_PART,
    TASK_SOURCE_PARTS,
    USE_TASK_NAME_TEMPLATES,
    WEAR_TASK_NAME_TEMPLATES,
    resolve_action_task_naming,
)

# English defaults so the pure reconciler is usable (and unit-testable) without a
# caller resolving the locale; ``store.reconcile_part_tasks`` passes the strings
# resolved from ``hass.config.language`` (see const.resolve_wear_task_naming).
_DEFAULT_NAME_TEMPLATE = WEAR_TASK_NAME_TEMPLATES[DEFAULT_LANGUAGE]
_DEFAULT_BUY_NAME_TEMPLATE = BUY_TASK_NAME_TEMPLATES[DEFAULT_LANGUAGE]


# The name the reconciler last gave a buy reminder, kept in its ``source.buy`` so a
# later pass can tell its own name from one a user typed. Internal: buy reminders are
# not exported (``transfer.is_portable_task``), so this is not a contract.
BUY_GENERATED_NAME = "generated_name"


def _name_is_ours(task: dict[str, Any], name: str) -> bool:
    """Whether *name* is the one the reconciler gave *task*, so it may rename it.

    A reminder minted by this version records the name it was given
    (:data:`BUY_GENERATED_NAME`), and only that exact name is ours: a user who types
    "Buy Sheba" keeps it, although it reads like a generated one. A reminder from an
    older version has no record, so the shape of the name decides
    (:func:`is_generated_buy_name`).
    """
    buy = task["source"][TASK_SOURCE_BUY]
    if BUY_GENERATED_NAME in buy:
        return name == buy[BUY_GENERATED_NAME]
    return is_generated_buy_name(name)


def is_generated_buy_name(name: str) -> bool:
    """Whether *name* still reads as a generated "Buy {part}" name, in any language.

    The reconciler renames a buy reminder when its part is renamed or the household
    changes language, but only while the name is still one it wrote. A name that
    matches none of :data:`BUY_TASK_NAME_TEMPLATES` was typed by someone (through
    ``update_task``), and that name is theirs to keep. The check is on the shape,
    not the part: after a part rename the old name holds the *old* part name.
    """
    for template in BUY_TASK_NAME_TEMPLATES.values():
        prefix, _, suffix = template.partition("{part}")
        if (
            len(name) > len(prefix) + len(suffix)
            and name.startswith(prefix)
            and name.endswith(suffix)
        ):
            return True
    return False


_DEFAULT_APPLIANCE_FALLBACK = APPLIANCE_FALLBACK_NAMES[DEFAULT_LANGUAGE]
_DEFAULT_USE_NAME_TEMPLATE = USE_TASK_NAME_TEMPLATES[DEFAULT_LANGUAGE]


def part_source(task: dict[str, Any]) -> dict[str, Any] | None:
    """Return a task's ``{asset_id, part_id}`` part provenance, or None.

    This is a reconciler-derived task (from a wear part). A task that a user linked
    by hand keeps its links in ``source.parts`` (#493). Only a document that the load
    has not migrated yet still holds such a link here, with ``"manual": True`` in the
    part dict; :func:`is_manual_part_link` tells the two apart where ownership matters
    (the reconciler must not own a hand link).
    """
    source = task.get("source")
    if isinstance(source, dict) and isinstance(source.get(TASK_SOURCE_PART), dict):
        part = source[TASK_SOURCE_PART]
        # Require the identifying keys before treating this as a part source. A
        # malformed reserved shape (e.g. a caller passing ``source={"part": {...}}``
        # without asset_id/part_id) must not reach the bracket accesses in the
        # reconciler — otherwise it raises KeyError inside async_setup_entry and the
        # entry fails to set up on every restart until storage is hand-edited.
        if "asset_id" in part and "part_id" in part:
            return part
    return None


def is_manual_part_link(task: dict[str, Any]) -> bool:
    """True when a task's part link was set by the user, not the reconciler.

    The reconciler exclusively owns the wear-part tasks it generates (it creates,
    updates, and *deletes* them as parts change). A manual link reuses the same
    ``source.part`` shape so it consumes stock on completion, but must be invisible
    to the reconciler — otherwise the next reconcile pass would delete it as an
    "orphan" (its part has no ``replace_interval``). The ``manual`` flag is the
    discriminator that keeps the two apart with no storage migration: existing
    derived tasks lack it and stay reconciler-owned.
    """
    src = part_source(task)
    return bool(src and src.get("manual"))


def _is_link(value: Any) -> TypeGuard[dict[str, Any]]:
    """True when *value* names a part: a dict with a text ``asset_id`` and ``part_id``.

    A hand-edited id that is a list or a dict could not be a dict key or a set member,
    so a check here keeps it from raising ``TypeError`` in a reconcile pass.
    """
    return (
        isinstance(value, dict)
        and isinstance(value.get("asset_id"), str)
        and isinstance(value.get("part_id"), str)
    )


def consumable_links(task: dict[str, Any]) -> list[dict[str, Any]]:
    """The consumable links that a user set on *task*, in ``source.parts`` (#493).

    An entry with no text ``asset_id`` or ``part_id`` is skipped, so a hand-edited
    document cannot crash a completion. An old manual link in ``source.part`` is not
    read here: :func:`migrate_consumable_link` moves it into the list on load, and
    ``add_task``, ``update_task`` and import refuse both namespaces.
    """
    source = task.get("source")
    links = source.get(TASK_SOURCE_PARTS) if isinstance(source, dict) else None
    if not isinstance(links, list):
        return []
    return [link for link in links if _is_link(link)]


def own_amounts(
    tasks: Iterable[dict[str, Any]],
) -> dict[tuple[str, str], list[str]]:
    """``{(asset id, part id): [task name, …]}``: the tasks with their own amount."""
    found: dict[tuple[str, str], list[str]] = {}
    for task in tasks:
        for link in consumable_links(task):
            if link.get("quantity") is not None:
                key = (link["asset_id"], link["part_id"])
                found.setdefault(key, []).append(task["name"])
    return found


def drop_old_amounts(
    tasks: dict[str, dict[str, Any]], moved: Container[tuple[str, str]]
) -> dict[str, dict[str, Any]]:
    """``{task id: new record}``: the tasks that lose their amount of a *moved* part.

    *moved* is :func:`assets.parts_with_new_unit`. The link stays, so a completion takes
    the amount of the part.
    """
    dropped: dict[str, dict[str, Any]] = {}
    for task_id, task in tasks.items():
        links = consumable_links(task)
        kept = [
            {k: v for k, v in link.items() if k != "quantity"}
            if (link["asset_id"], link["part_id"]) in moved
            else link
            for link in links
        ]
        if kept != links:
            dropped[task_id] = {
                **task,
                "source": {**task["source"], TASK_SOURCE_PARTS: kept},
            }
    return dropped


def old_stocks(
    moved: Mapping[tuple[str, str], str],
    before: dict[str, dict[str, Any]],
    tasks: Iterable[dict[str, Any]],
) -> dict[tuple[str, str], bool]:
    """``{(asset id, part id): stated}``: each stock whose numbers can have a new unit.

    *moved* is :func:`assets.parts_with_new_unit` with ``linked=True``, and *before* and
    *tasks* are the store before the change. *stated* says that the change reaches an
    amount that the user gave for this stock. Without one, each completion took 1, and a
    new unit can be a better name ("filter" to "filters"). A stock that had no unit is
    not here, because its first unit only names the number.
    """
    own = own_amounts(tasks)
    owners: dict[tuple[str, str], tuple[str, str]] = {}
    stated: set[tuple[str, str]] = set()
    for key in moved:
        asset = before[key[0]]
        part = find_part(asset, key[1]) or {}
        owner, held = stock_owner(before, asset, part)
        owners[key] = (owner["id"], held["id"])
        if part.get("consume_quantity") is not None or key in own:
            stated.add(owners[key])
    return {
        key: owners[key] in stated
        for key, unit in moved.items()
        if not same_unit(unit, "")
    }


def forget_old_stock(
    tasks: dict[str, dict[str, Any]], stocks: Mapping[tuple[str, str], bool]
) -> dict[str, dict[str, Any]]:
    """``{task id: new record}``: the tasks whose completions moved one of *stocks*.

    *stocks* is :func:`old_stocks`. A deleted completion must not give back (or take
    back) a number in the old unit. So the record of the completion loses its
    ``quantity``, and keeps the ids: an old entry names its part only there. If no
    amount is stated, only a completion that took more than 1 loses it: an amount that
    the user removed since then was stated at that time.
    """

    def forget(name: str, record: Any) -> Any:
        if not isinstance(record, dict) or "quantity" not in record:
            return record
        key = (str(record.get("asset_id")), str(record.get("part_id")))
        if key not in stocks:
            return record
        if not stocks[key] and (name == "stock_added" or record["quantity"] <= 1):
            return record
        return {k: v for k, v in record.items() if k != "quantity"}

    found: dict[str, dict[str, Any]] = {}
    for task_id, task in tasks.items():
        entries = []
        for entry in task.get("completions") or []:
            new = {
                key: [forget(key, r) for r in entry[key]]
                if isinstance(entry[key], list)
                else forget(key, entry[key])
                for key in ("stock_drawn", "stock_added")
                if key in entry
            }
            entries.append({**entry, **new})
        if entries != (task.get("completions") or []):
            found[task_id] = {**task, "completions": entries}
    return found


def stock_links(task: dict[str, Any]) -> list[dict[str, Any]]:
    """The part links whose stock a completion of *task* draws.

    A wear part's derived task draws its own part. Any other task draws each of its
    consumable links (:func:`consumable_links`).
    """
    src = part_source(task)
    if src is not None:
        return [src]
    return consumable_links(task)


def migrate_consumable_link(task: dict[str, Any]) -> bool:
    """Move an old manual ``source.part`` link into the ``source.parts`` list.

    Returns True when the task changed. A list that is already there wins, and the
    old link is dropped. A malformed old link is dropped too, because it never drew
    stock. A wear part's ``source.part`` stays. The store runs this on load, so the
    stored document holds 1 shape.
    """
    source = task.get("source")
    if not isinstance(source, dict):
        return False
    legacy = source.get(TASK_SOURCE_PART)
    if not (isinstance(legacy, dict) and legacy.get("manual")):
        return False
    migrated = {key: value for key, value in source.items() if key != TASK_SOURCE_PART}
    if TASK_SOURCE_PARTS not in migrated and _is_link(legacy):
        migrated[TASK_SOURCE_PARTS] = [
            {
                key: legacy[key]
                for key in ("asset_id", "part_id", "quantity")
                if key in legacy
            }
        ]
    task["source"] = migrated or None
    return True


def prune_consumable_links(
    task: dict[str, Any], keep: Callable[[dict[str, Any]], bool]
) -> dict[str, Any] | None:
    """The task's ``source`` with the consumable links that *keep* refuses removed.

    Returns the same ``source`` object when no link goes, so a caller can test
    ``is``. The last link that goes takes the ``parts`` key with it, and a source
    with no key left is ``None``. Every other namespace stays, because it belongs to
    the integration that made the task. The input is not changed.
    """
    source = task.get("source")
    if not isinstance(source, dict):
        return None
    links = consumable_links(task)
    kept = [link for link in links if keep(link)]
    if len(kept) == len(links):
        return source
    pruned = {key: value for key, value in source.items() if key != TASK_SOURCE_PARTS}
    if kept:
        pruned[TASK_SOURCE_PARTS] = kept
    return pruned or None


def refuse_mixed_link_forms(data: Mapping[str, Any]) -> None:
    """Refuse a link request that sends the ``parts`` list and a 1-link field.

    ``parts`` sets the whole list, and ``asset_id``/``part_id``/``quantity`` set a
    list of 1. A caller that sends both forms gets an error, so the service never
    guesses which form the caller meant.
    """
    # Presence, not truth: a quantity of 0 or an empty id is still a second form.
    single = [
        key for key in ("asset_id", "part_id", "quantity") if data.get(key) is not None
    ]
    if "parts" in data and single:
        raise models.TaskValidationError(
            f"send parts, or {', '.join(single)}, not both"
        )


def has_link_form(data: Mapping[str, Any]) -> bool:
    """Whether a link request names its form: ``parts``, or both 1-link keys.

    The websocket command refuses a message without a form. Before #493 its schema
    required ``asset_id`` and ``part_id``, and a message without them was an error. A
    message that only names the task must not clear the links in silence. A null value
    still counts as present: ``asset_id: null, part_id: null`` is the old way to clear.
    """
    return "parts" in data or ("asset_id" in data and "part_id" in data)


# parity: buy_task
def buy_source(task: dict[str, Any]) -> dict[str, Any] | None:
    """Return a buy task's ``{asset_id, part_id}`` provenance, or None.

    A buy task carries ``source = {"buy": {"asset_id", "part_id"}}`` and is owned
    exclusively by :func:`reconcile_buy_tasks`. Both identifying keys are required
    before treating the reserved shape as a real buy source (mirrors
    :func:`part_source`'s crash-safety guard).
    """
    source = task.get("source")
    if isinstance(source, dict) and isinstance(source.get(TASK_SOURCE_BUY), dict):
        buy = source[TASK_SOURCE_BUY]
        if "asset_id" in buy and "part_id" in buy:
            return buy
    return None


def part_role(task: dict[str, Any]) -> str:
    """Which half of a wear part a derived task is: ``use`` or ``replace``.

    An **absent** role reads as ``replace``. That is the whole migration story for
    counted wear items: every derived task written before they existed lacks the key
    and keeps its identity, so the reconciler recognizes it, updates it, and never
    orphans it as a stranger.
    """
    src = part_source(task)
    if src is None:
        return PART_ROLE_REPLACE
    role = src.get("role")
    return PART_ROLE_USE if role == PART_ROLE_USE else PART_ROLE_REPLACE


def is_use_task(task: dict[str, Any]) -> bool:
    """True when *task* is the use half of a counted wear item.

    Read at the store's completion chokepoint, where it is what keeps a use from
    consuming a spare and stamping ``last_replaced``. Checks the recurrence type as
    well as the role, so a malformed source cannot turn an ordinary replacement task
    into a silent no-op on stock.
    """
    return task.get("recurrence_type") == REC_USE and part_role(task) == PART_ROLE_USE


def _parse_ts(value: Any) -> datetime | None:
    """Parse a stored ISO timestamp, tolerating the malformed (returns ``None``).

    Same forgiving contract as :func:`qualify_iso`: a completion log is user-editable
    through the history dialog and travels through import, so one bad entry must not
    take the whole count down with it.
    """
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None
    return parsed


def _sortable(value: Any) -> tuple[int, float]:
    """A total order over completion timestamps, unparseable ones sorting oldest.

    A history that has seen a timezone change holds mixed offsets, so entries are
    compared as instants rather than as strings. The leading flag keeps a malformed
    entry at the bottom instead of raising, which is what makes the trim below drop it
    first — the right outcome for a row nothing can read.
    """
    parsed = _parse_ts(value)
    if parsed is None:
        return (0, 0.0)
    if parsed.tzinfo is None:
        return (1, parsed.replace(tzinfo=UTC).timestamp())
    return (1, parsed.timestamp())


def cycle_start(replace_task: dict[str, Any]) -> str | None:
    """When the current count cycle started, or ``None`` before it has ever started.

    The later of 2 instants: the replacement task's ``last_completed``, and its most
    recent skip. A completion is the obvious one — the part was replaced, so the next
    count starts from zero.

    A skip has to count for the same reason. ``recurrence.skip_occurrence`` leaves
    ``last_completed`` alone by contract and sets ``next_due`` to None, which is the
    exact state :func:`settle_use_tasks` arms from — so without the skip here the
    task re-arms on the next coordinator tick and fires a fresh
    ``home_keeper_task_triggered``. Skip on a counted wear item was a no-op that
    bounced straight back. It is the same failure ``store.skip_task`` resets a usage
    meter for (#268), and the same answer: a skip means "not this cycle", so it
    starts the next one.

    An entry that cannot be parsed is ignored rather than treated as the epoch, so
    one bad row in a user-edited history does not restart the count.
    """
    best: str | None = None
    best_key = (0, 0.0)
    candidates = [replace_task.get("last_completed")]
    candidates += [entry.get("ts") for entry in replace_task.get("skips") or []]
    for value in candidates:
        if not value:
            continue
        key = _sortable(value)
        if key[0] and key > best_key:
            best, best_key = str(value), key
    return best


# parity: use_count
def uses_since_replacement(
    use_task: dict[str, Any], replace_task: dict[str, Any]
) -> int:
    """How many uses have been recorded since the current cycle started.

    The count *is* the use task's completion log, filtered to the entries later than
    :func:`cycle_start`. There is no stored counter, and so nothing to keep in sync:
    completing or skipping the replacement task moves the marker forward and the next
    count starts from zero by construction.

    A replacement task that has never been completed or skipped counts every entry,
    which is right for a part in its first cycle.
    """
    completions = use_task.get("completions") or []
    since = cycle_start(replace_task)
    if since is None:
        return len(completions)
    marker = _sortable(since)
    return sum(1 for entry in completions if _sortable(entry.get("ts")) > marker)


def counted_uses(
    use_task: dict[str, Any],
    replace_task: dict[str, Any],
    part: dict[str, Any],
) -> int:
    """The figure every surface shows: the log since the cycle started, plus any carry.

    :func:`uses_since_replacement` answers for the log alone and stays that way, because
    :func:`trim_use_completions` protects the live *window* and the carry is not in it —
    routing the carry through the trim would inflate what it keeps for entries that do
    not exist.

    The carry applies only while :func:`cycle_start` is ``None``, which is exactly the
    state a replacement task minted by :func:`reconcile_part_tasks` is in. So an import
    restores the count, and the first completion or skip of the replacement half retires
    the carry by itself. There is deliberately no reset: a reset is a write path, and a
    write path is a thing that can go out of step with the log it is meant to track.
    """
    counted = uses_since_replacement(use_task, replace_task)
    if cycle_start(replace_task) is not None:
        return counted
    return counted + part_carried_uses(part)


def replacement_backstop_due(
    part: dict[str, Any],
    replace_task: dict[str, Any],
    *,
    tz: tzinfo | None,
) -> datetime | None:
    """When a counted wear item's time backstop comes due, or ``None`` if it has none.

    "Every 25 wears, **or** every 12 months, whichever comes first." The backstop
    measures from the same instant the count does — :func:`cycle_start` — so one
    completion or skip resets both halves and they can never disagree about which
    cycle they are in. While the cycle has never started it falls back to the part's
    recorded ``last_replaced`` and then to the task's ``created``, which is the ladder
    ``sensor_tasks.backstop_due`` already walks for a usage task.
    """
    backstop = part_replace_backstop(part)
    if backstop is None:
        return None
    raw = (
        cycle_start(replace_task)
        or qualify_iso(part.get("last_replaced"), tz)
        or replace_task.get("created")
    )
    anchor = _parse_ts(raw)
    if anchor is None:
        return None
    if anchor.tzinfo is None:
        anchor = anchor.replace(tzinfo=tz) if tz is not None else anchor.astimezone()
    elif tz is not None:
        # Count on Home Assistant's wall clock, not the stored offset (B07-4).
        anchor = anchor.astimezone(tz)
    return recurrence.add_interval(
        anchor, int(backstop["interval"]), str(backstop["unit"])
    )


def replacement_is_due(
    part: dict[str, Any],
    use_task: dict[str, Any],
    replace_task: dict[str, Any],
    *,
    now: datetime,
) -> bool:
    """True when a counted wear item has earned its replacement task.

    Whichever comes first: the count reaching the target, or the optional time
    backstop elapsing. There is deliberately no "both must be met" combinator — a
    usage task offers one because a service interval has a real "no earlier than"
    floor, and a wear item does not.
    """
    target = part_use_target(part)
    if target and counted_uses(use_task, replace_task, part) >= target:
        return True
    due = replacement_backstop_due(part, replace_task, tz=now.tzinfo)
    return due is not None and due <= now


def trim_use_completions(
    use_task: dict[str, Any], replace_task: dict[str, Any], *, cap: int
) -> bool:
    """Trim *use_task*'s completion log to *cap*, protecting the live count.

    Returns ``True`` when entries were dropped. The window the reminder depends on is
    "uses since the last replacement", so an entry inside it is **never** trimmed even
    when it puts the log over the cap: losing one silently lowers the count and the
    replacement task then never comes due, with nothing on any surface to say why.
    Every other entry is history, kept newest-first for the cadence report.
    """
    completions = list(use_task.get("completions") or [])
    protected = uses_since_replacement(use_task, replace_task)
    keep = max(cap, protected)
    if len(completions) <= keep:
        return False
    completions.sort(key=lambda entry: _sortable(entry.get("ts")))
    use_task["completions"] = completions[-keep:]
    return True


def counted_part_pairs(
    assets: dict[str, dict[str, Any]], tasks: dict[str, dict[str, Any]]
) -> list[tuple[dict[str, Any], dict[str, Any], dict[str, Any], dict[str, Any]]]:
    """Every ``(asset, part, use_task, replace_task)`` a counted wear item owns.

    The settle step's one lookup. A part whose pair is incomplete — mid-reconcile, or
    a storage document edited by hand — is skipped rather than half-processed, because
    the count is meaningless without both halves.
    """
    by_key: dict[tuple[str, str, str], dict[str, Any]] = {}
    for task in tasks.values():
        src = part_source(task)
        if src and not src.get("manual"):
            by_key[(src["asset_id"], src["part_id"], part_role(task))] = task

    pairs = []
    for asset in assets.values():
        for part in asset.get("parts", []):
            if not part_counts_uses(part):
                continue
            asset_id = asset.get("id")
            part_id = part.get("id")
            if not asset_id or not part_id:
                # A record with no id cannot be the target of a task's source, so
                # there is no pair to find. Skipped rather than looked up as
                # ``(None, ...)``, which can only ever miss.
                continue
            use_task = by_key.get((asset_id, part_id, PART_ROLE_USE))
            replace_task = by_key.get((asset_id, part_id, PART_ROLE_REPLACE))
            if use_task is not None and replace_task is not None:
                pairs.append((asset, part, use_task, replace_task))
    return pairs


def settle_use_tasks(
    assets: dict[str, dict[str, Any]],
    tasks: dict[str, dict[str, Any]],
    *,
    now: datetime,
) -> tuple[list[str], bool]:
    """Decide which replacement tasks to arm, and trim the use logs.

    Returns ``(task_ids_to_arm, trimmed)``. Pure: it arms nothing itself, because
    arming fires ``home_keeper_task_triggered`` and that belongs at the store's
    chokepoint. The trim *is* applied here, in place, since it is ordinary data
    hygiene with no event of its own — the caller persists when ``trimmed`` is true.

    A replacement task that is already armed is left alone, so a household that lets
    the count run past the target does not get a fresh event on every tick. A
    **disabled** one is left alone too, matching ``sensor_watcher``, its twin for
    usage tasks: arming it would fire ``home_keeper_task_triggered`` at a device
    trigger nobody asked for, and leave it overdue the moment it is re-enabled.
    """
    to_arm: list[str] = []
    trimmed = False
    for _asset, part, use_task, replace_task in counted_part_pairs(assets, tasks):
        if (
            replace_task.get("next_due") is None
            and replace_task.get("enabled", True)
            and replacement_is_due(part, use_task, replace_task, now=now)
        ):
            to_arm.append(replace_task["id"])
        if trim_use_completions(use_task, replace_task, cap=use_retention_cap(part)):
            trimmed = True
    return to_arm, trimmed


def replacements_to_release(
    assets: dict[str, dict[str, Any]],
    tasks: dict[str, dict[str, Any]],
    *,
    now: datetime,
) -> list[str]:
    """The ids of the due replacement tasks whose limit is not reached any more.

    The count comes from the log and never jumps, so each pass can ask the question
    again: a higher limit, a deleted use and a corrected date all answer it the same
    way. Only a task that its limit made due is in the list. One that a person
    triggered stays due (:mod:`due_cause`), and so does a disabled one.
    """
    return [
        replace_task["id"]
        for _asset, part, use_task, replace_task in counted_part_pairs(assets, tasks)
        if due_cause.cause_of(replace_task) == due_cause.CAUSE_LIMIT
        and replace_task.get("enabled", True)
        and not replacement_is_due(part, use_task, replace_task, now=now)
    ]


def qualify_iso(value: str | None, tz: tzinfo | None) -> str | None:
    """Parse an ISO date/datetime and return an aware ISO string (or None).

    A part's ``last_replaced`` is a date-only string; the recurrence engine
    compares the derived ``next_due`` against an aware ``now``, so a naive value
    must be qualified to Home Assistant's timezone first. A value outside the
    window of ``recurrence.in_window`` gives ``None``, the same as no value, because
    the date math on it overflows.
    """
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=tz) if tz is not None else parsed.astimezone()
    if not recurrence.in_window(parsed):
        return None
    return parsed.isoformat()


def _replace_name_template(
    part: dict[str, Any], name_template: str, language: str | None
) -> str:
    """The ``"<Action> {part} ({asset})"`` template for *part*.

    ``replace`` returns *name_template* verbatim rather than re-resolving it. That is
    what keeps the caller's contract ("pass me the strings") true for the default
    action, and it is why every wear part written before actions existed generates the
    byte-identical name it already had.
    """
    action = part_action(part)
    if action == PART_ACTION_REPLACE:
        return name_template
    return resolve_action_task_naming(action, language)


def _tag_fields(part: dict[str, Any], role: str) -> dict[str, Any]:
    """The ``tag_id``/``require_tag_scan`` pair a derived task of *role* carries.

    The part's binding goes to exactly one of its tasks — :func:`assets.part_tag_role`
    says which — and the other gets the empty pair, so switching a part between
    months and uses moves the tag from one task to the other rather than leaving it on
    both. ``require_tag_scan`` is tied to the tag here as well as at validation: a
    ``True`` beside a ``None`` tag is what ``models.merge_update`` refuses.
    """
    if role != part_tag_role(part):
        return {"tag_id": None, "require_tag_scan": False}
    tag_id = part.get("tag_id") or None
    return {
        "tag_id": tag_id,
        "require_tag_scan": tag_id is not None and bool(part.get("require_tag_scan")),
    }


def adopt_part_tags(
    assets: dict[str, dict[str, Any]], tasks: dict[str, dict[str, Any]]
) -> bool:
    """Move a tag bound to a derived task straight onto the part that owns it.

    Before parts carried a tag, ``home_keeper.update_task`` was the only way to bind
    one to a wear part's task, and the 0.24 notes said a tag scan counts a use. Now
    that :func:`reconcile_part_tasks` writes the task's binding from the part, such a
    tag would be cleared on the first pass after the upgrade. The store runs this
    **when it loads** and copies the tag up instead: a part that already names a tag
    keeps its own, and a task whose role is not the one the part's tag goes to is left
    for the reconciler to clear (:func:`stray_part_tags` names those). It runs on every
    load, but only the first one after the upgrade finds anything: from then on the
    reconciler writes the task's tag from the part, and ``update_task`` refuses to
    change it (:func:`is_part_owned_tag_update`). Never on every reconcile pass —
    there it would put back a tag a user had just cleared on the part, because the
    task still wore it. Mutates *assets* in place and returns ``True`` when a part
    changed.
    """
    parts = {
        (asset["id"], part["id"]): part
        for asset in assets.values()
        for part in asset.get("parts", [])
        if part.get("id")
    }
    changed = False
    for task in tasks.values():
        src = part_source(task)
        if src is None or src.get("manual") or not task.get("tag_id"):
            continue
        part = parts.get((src["asset_id"], src["part_id"]))
        if part is None or part.get("tag_id") or part_role(task) != part_tag_role(part):
            continue
        part["tag_id"] = task["tag_id"]
        part["require_tag_scan"] = bool(task.get("require_tag_scan"))
        changed = True
    return changed


def stray_part_tags(
    assets: dict[str, dict[str, Any]], tasks: dict[str, dict[str, Any]]
) -> list[dict[str, Any]]:
    """The derived tasks whose tag the next reconcile pass will clear or replace.

    Run after :func:`adopt_part_tags`. What is left is a tag the part cannot hold: a
    tag on a counted wear item's maintenance task (the part's tag goes to its use
    task), or a second tag when the part already names one. The store logs each one,
    so a sticker that stops working after the upgrade is not a silent change.
    Returns ``{task_id, name, tag_id}`` for each.
    """
    parts = {
        (asset["id"], part["id"]): part
        for asset in assets.values()
        for part in asset.get("parts", [])
        if part.get("id")
    }
    stray: list[dict[str, Any]] = []
    for task in tasks.values():
        src = part_source(task)
        if src is None or src.get("manual") or not task.get("tag_id"):
            continue
        part = parts.get((src["asset_id"], src["part_id"]))
        if part is None:
            continue
        if task["tag_id"] != _tag_fields(part, part_role(task))["tag_id"]:
            stray.append(
                {
                    "task_id": task["id"],
                    "name": task.get("name"),
                    "tag_id": task["tag_id"],
                }
            )
    return stray


def is_part_owned_tag_update(task: dict[str, Any], updates: dict[str, Any]) -> bool:
    """Whether *updates* would change a tag that the task's wear part owns.

    A wear part's derived task takes its ``tag_id`` / ``require_tag_scan`` from the
    part on every reconcile pass. A change made on the task itself would stay until
    the next pass and then go away without a message, so ``update_task`` refuses it
    and points to the part. A value equal to the current one is not a change, so a
    caller that sends the whole task back is not refused. A manual consumable link is
    the user's own task and keeps its tag.
    """
    src = part_source(task)
    if src is None or src.get("manual"):
        return False
    if "tag_id" in updates and models.normalize_tag_id(updates["tag_id"]) != task.get(
        "tag_id"
    ):
        return True
    return "require_tag_scan" in updates and bool(updates["require_tag_scan"]) != bool(
        task.get("require_tag_scan")
    )


def is_part_owned_name_update(task: dict[str, Any], updates: dict[str, Any]) -> bool:
    """Whether *updates* would change a name that the task's part owns (B09-5).

    The reconciler writes the name of a wear item task and a use task on every pass.
    A rename made on the task stays until the next pass and then goes away with no
    event, so ``update_task`` refuses it and points to the part. The same name, with
    or without outer spaces, is not a change. A manual consumable link keeps its name.
    """
    src = part_source(task)
    if src is None or src.get("manual") or "name" not in updates:
        return False
    return str(updates["name"]).strip() != task.get("name")


def part_task_roles(part: dict[str, Any]) -> tuple[str, ...]:
    """The roles of the tasks that *part* needs now. With no interval it needs none."""
    if part.get("type") != PART_WEAR or not part.get("replace_interval"):
        return ()
    if part_counts_uses(part):
        return (PART_ROLE_REPLACE, PART_ROLE_USE)
    return (PART_ROLE_REPLACE,)


def is_paused_part_task(
    task: dict[str, Any], assets: dict[str, dict[str, Any]]
) -> bool:
    """Whether *task* is a wear task that its part exists for but does not need now.

    :func:`reconcile_part_tasks` keeps such a task disabled, with all that the user
    wrote on it. It comes back when the part gets its interval again.
    """
    src = part_source(task)
    if src is None or src.get("manual"):
        return False
    asset = assets.get(src["asset_id"]) or {}
    return any(
        part.get("id") == src["part_id"]
        and part_role(task) not in part_task_roles(part)
        for part in asset.get("parts") or []
    )


def resume_part_tasks(
    before: dict[str, Any],
    after: dict[str, Any],
    tasks: dict[str, dict[str, Any]],
    *,
    now: datetime,
) -> dict[str, dict[str, Any]]:
    """Enable the paused wear tasks that an edit of an appliance needs again.

    *before* and *after* are the appliance before and after 1 update. Returns
    ``{task_id: updated task}``. The input is not mutated. Only a role that the edit
    adds is enabled, so a task that the user disabled stays off on any other edit.

    A replacement task of a counted item keeps an old due date only if a new limit is
    reached, or if a person or an automation asked for it (:mod:`due_cause`). Its old
    limits are gone, so :func:`clear_unreached_limits` cannot decide.
    """
    old_roles = {
        part.get("id"): part_task_roles(part) for part in before.get("parts") or []
    }
    added = {
        (part.get("id"), role)
        for part in after.get("parts") or []
        for role in part_task_roles(part)
        if role not in old_roles.get(part.get("id"), ())
    }
    resumed: dict[str, dict[str, Any]] = {}
    for tid, task in tasks.items():
        src = part_source(task)
        if src is None or src.get("manual") or src["asset_id"] != after.get("id"):
            continue
        if (src["part_id"], part_role(task)) in added and not task.get("enabled", True):
            resumed[tid] = {**task, "enabled": True}
    pairs = counted_part_pairs({after["id"]: after}, {**tasks, **resumed})
    for _asset, part, use_task, replace_task in pairs:
        if (
            replace_task["id"] in resumed
            and due_cause.cause_of(replace_task) != due_cause.CAUSE_REQUEST
            and not replacement_is_due(part, use_task, replace_task, now=now)
        ):
            due_cause.release(replace_task)
    return resumed


def reconcile_part_tasks(
    assets: dict[str, dict[str, Any]],
    tasks: dict[str, dict[str, Any]],
    *,
    name_template: str = _DEFAULT_NAME_TEMPLATE,
    appliance_fallback: str = _DEFAULT_APPLIANCE_FALLBACK,
    use_name_template: str = _DEFAULT_USE_NAME_TEMPLATE,
    language: str | None = None,
    now: datetime,
) -> tuple[dict[str, dict[str, Any]], bool]:
    """Compute the task map derived from wear parts.

    Returns ``(new_tasks, changed)``. ``new_tasks`` is a fresh dict (the input is
    not mutated); ``changed`` is ``True`` when it differs from ``tasks``. Tasks
    without a part source are carried through untouched.

    ``name_template`` (with ``{part}``/``{asset}`` placeholders) and
    ``appliance_fallback`` (substituted for an unnamed appliance) are the localized
    strings for the generated task name; the caller resolves them from
    ``hass.config.language`` (see ``const.resolve_wear_task_naming``). Defaulting to
    English keeps this function pure and independently testable. Because the name is
    recomputed here on every pass, a language change is picked up as ordinary name
    drift — the existing ``before.get("name") != name`` branch rewrites it.

    ``name_template`` covers the ``replace`` action only, which is what every wear part
    used before actions existed. The other 6 actions resolve from *language* through
    ``const.resolve_action_task_naming``, and ``use_name_template`` names the use task
    a counted wear item generates. Both stay parameters rather than a language lookup
    inside, so this function keeps its "pass me the strings" contract.

    **A counted wear item owns 2 tasks**, so the index below is keyed by
    ``(asset_id, part_id, role)`` rather than by the part alone. Keyed by the part, the
    2 tasks collide, the second overwrites the first, and the orphan sweep deletes
    whichever one lost.

    **A task that its part does not need now is paused, not deleted**: the part has no
    interval, or it no longer counts uses. The task holds notes, photos and a history
    that the user wrote, so it stays, disabled. :func:`resume_part_tasks` enables it
    again. Only a part that is gone takes its tasks with it.
    """
    result = dict(tasks)

    desired: dict[tuple[str, str, str], tuple[dict, dict]] = {}
    parts_by_id: dict[tuple[str, str], tuple[dict, dict]] = {}
    for asset in assets.values():
        for part in asset.get("parts", []):
            parts_by_id[(asset["id"], part.get("id"))] = (asset, part)
            for role in part_task_roles(part):
                desired[(asset["id"], part["id"], role)] = (asset, part)

    def task_name(asset: dict[str, Any], part: dict[str, Any], role: str) -> str:
        """The localized name of the *role* task of *part*."""
        asset_name = asset.get("name") or appliance_fallback
        if role == PART_ROLE_USE:
            # A part may name its use task outright ("Wear rain jacket"); otherwise it
            # gets the localized "Use {asset}". The part is not named either way — the
            # household taps this to record using the *thing*, not the component that
            # wears out.
            return part.get("use_task_name") or use_name_template.format(
                asset=asset_name
            )
        return _replace_name_template(part, name_template, language).format(
            part=part["name"], asset=asset_name
        )

    def drift(
        before: dict[str, Any], asset: dict[str, Any], part: dict[str, Any], role: str
    ) -> dict[str, Any]:
        """The fields that the part owns on its task and that differ from *before*."""
        updates: dict[str, Any] = {}
        name = task_name(asset, part, role)
        if before.get("name") != name:
            updates["name"] = name
        if before.get("device_id") != asset.get("device_id"):
            updates["device_id"] = asset.get("device_id")
        if before.get("area_id") != asset.get("area_id"):
            updates["area_id"] = asset.get("area_id")
        tag = _tag_fields(part, role)
        if (
            before.get("tag_id") != tag["tag_id"]
            or bool(before.get("require_tag_scan")) != tag["require_tag_scan"]
        ):
            # Both keys together, always: ``merge_update`` validates the pair, and
            # a tag cleared on its own while the flag stood would be refused.
            updates.update(tag)
        return updates

    existing_by_key: dict[tuple[str, str, str], str] = {}
    for tid, task in result.items():
        src = part_source(task)
        # Skip manually-linked tasks: they reuse the part-source shape (to consume
        # stock on completion) but are user-owned, so the reconciler must never
        # update or orphan-delete them.
        if src and not src.get("manual"):
            existing_by_key[(src["asset_id"], src["part_id"], part_role(task))] = tid

    changed = False

    # Pause the tasks that a part does not need now, and remove those of a part that
    # is gone. A paused task still follows its part's name, device, area and tag.
    for key, tid in existing_by_key.items():
        if key in desired:
            continue
        owner = parts_by_id.get(key[:2])
        if owner is None:
            del result[tid]
            changed = True
            continue
        before = result[tid]
        updates = drift(before, *owner, key[2])
        if before.get("enabled", True):
            updates["enabled"] = False
        if updates:
            result[tid] = models.merge_update(before, updates, now=now)
            changed = True

    # Create or update the rest.
    for key, (asset, part) in desired.items():
        role = key[2]
        counted = part_counts_uses(part)
        # The replacement half of a counted wear item is ``triggered``: dormant until
        # the settle step arms it, which is the existing shape for "something else
        # decides when this is due". A time-measured part keeps its floating cadence.
        rec_type = (
            REC_USE
            if role == PART_ROLE_USE
            else (REC_TRIGGERED if counted else REC_FLOATING)
        )
        # A part's last_replaced is a date-only string; qualify it to HA's tz so the
        # derived next_due is timezone-aware. A naive next_due otherwise crashes the
        # next-due sensor, overdue binary_sensor, and the calendar (which compare it
        # against an aware "now").
        anchored = qualify_iso(part.get("last_replaced"), now.tzinfo)
        existing_tid = existing_by_key.get(key)
        if existing_tid is None:
            # ``role`` is written only for a use task. An absent role already reads
            # as ``replace`` (see part_role), so stamping it on the replacement half
            # would put a second shape in storage for a value that never changes
            # meaning — and would rewrite the source of every wear part in the wild
            # for no gain.
            part_link: dict[str, Any] = {
                "asset_id": asset["id"],
                "part_id": part["id"],
            }
            if role == PART_ROLE_USE:
                part_link["role"] = PART_ROLE_USE
            payload: dict[str, Any] = {
                "name": task_name(asset, part, role),
                "recurrence_type": rec_type,
                "device_id": asset.get("device_id"),
                "area_id": asset.get("area_id"),
                "source": {"part": part_link},
                **_tag_fields(part, role),
            }
            if rec_type == REC_FLOATING:
                payload["interval"] = part["replace_interval"]
                payload["unit"] = part["replace_unit"]
            task = models.build_task(payload, now=now)
            if rec_type == REC_TRIGGERED:
                # ``build_task`` creates a triggered task **armed**: compute_next_due
                # returns ``now`` for it (the re-arm contract). A counted wear item
                # has earned nothing yet, so left alone every one of them would ship
                # overdue the moment the part is saved. Start it dormant, exactly as
                # build_task itself does for a sensor task.
                task["next_due"] = None
            elif rec_type == REC_FLOATING and anchored:
                # Anchor the floating clock to the recorded replacement. With no
                # recorded replacement we leave last_completed unset (build_task's
                # default), so the part reads as due now rather than "assumed fresh" a
                # full interval out: an unknown replacement history is better surfaced
                # now — the user can backdate the replacement or mark it done — than
                # silently hidden for a cycle.
                task["last_completed"] = anchored
                task["next_due"] = recurrence.compute_next_due(
                    task, now=now
                ).isoformat()
            result[task["id"]] = task
            changed = True
        else:
            # Only pass fields that actually changed. Passing interval/unit
            # unconditionally would re-trigger a next_due recompute on every
            # reconcile (setup, any asset edit), needlessly churning the schedule.
            before = result[existing_tid]
            updates = drift(before, asset, part, role)
            if before.get("recurrence_type") != rec_type:
                # The unit was switched between time and uses (or the storage document
                # predates counted wear items). This is a real conversion, not drift:
                # a floating task becomes triggered and vice versa.
                updates["recurrence_type"] = rec_type
            if rec_type == REC_FLOATING:
                if before.get("interval") != part["replace_interval"]:
                    updates["interval"] = part["replace_interval"]
                if before.get("unit") != part["replace_unit"]:
                    updates["unit"] = part["replace_unit"]
            merged = (
                models.merge_update(before, updates, now=now) if updates else before
            )
            if (
                rec_type == REC_TRIGGERED
                and before.get("recurrence_type") != REC_TRIGGERED
            ):
                # Same trap as creation, reached the other way: ``merge_update`` arms a
                # task converted *into* triggered, because a stale schedule date would
                # otherwise read as armed at an arbitrary instant. Switching a part
                # from "every 6 months" to "every 25 wears" has earned nothing, so the
                # replacement task starts the new cycle dormant and the settle step
                # arms it on the first target it actually reaches.
                merged = {**merged, "next_due": None}
            # Heal a legacy timezone-naive last_completed (older builds stored a
            # date-only last_replaced verbatim, yielding a naive next_due that crashed
            # the sensors/calendar). Only re-qualify a naive value — never overwrite a
            # real (already-aware) completion timestamp.
            lc = merged.get("last_completed")
            healed = qualify_iso(lc, now.tzinfo) if lc else None
            if healed and healed != lc:
                merged = dict(merged)
                merged["last_completed"] = healed
                if rec_type == REC_FLOATING:
                    # Only a floating task derives a due date from its last completion.
                    # The other 2 roles are dormant by definition, and recomputing
                    # would raise for a use task and arm a replacement task that has
                    # earned nothing.
                    merged["next_due"] = recurrence.compute_next_due(
                        merged, now=now
                    ).isoformat()
            if (
                anchored
                and rec_type == REC_FLOATING
                and before.get("recurrence_type") != REC_FLOATING
            ):
                # A counted part switched back to time (B09-3). The replacement task
                # was dormant, so its last_completed can be older than the part's
                # recorded replacement, or empty. Start the time cycle from the later
                # of the 2, as creation does. This runs once, on the conversion, so a
                # later undo of a completion is never snapped back to the part date.
                last = qualify_iso(merged.get("last_completed"), now.tzinfo)
                if last is None or datetime.fromisoformat(
                    anchored
                ) > datetime.fromisoformat(last):
                    merged = {**merged, "last_completed": anchored}
                    merged["next_due"] = recurrence.compute_next_due(
                        merged, now=now
                    ).isoformat()
            if merged is not before:
                result[existing_tid] = merged
                changed = True

    # Clear each consumable link whose target part no longer exists (the part was
    # removed while the appliance remains). Left dangling, the link silently no-ops on
    # completion — the user would think they're drawing down stock but aren't. The task
    # itself survives, and so do its links to parts that still exist. Any other
    # namespace on the same ``source`` belongs to the integration that made the
    # task, and a part that was deleted somewhere else is no reason to drop it.
    existing_parts = {
        (asset.get("id"), part.get("id"))
        for asset in assets.values()
        for part in asset.get("parts", [])
        if part.get("id")
    }
    for tid, task in list(result.items()):
        source = prune_consumable_links(
            task, lambda link: (link["asset_id"], link["part_id"]) in existing_parts
        )
        if source is not task.get("source"):
            result[tid] = {**task, "source": source}
            changed = True

    return result, changed


def reanchor_edited_parts(
    before: dict[str, Any],
    after: dict[str, Any],
    tasks: dict[str, dict[str, Any]],
    *,
    now: datetime,
) -> dict[str, dict[str, Any]]:
    """Move a wear part's task when an edit changes ``last_replaced`` (B09-3).

    :func:`reconcile_part_tasks` anchors a floating task to ``last_replaced`` only
    when it creates the task. This function applies a later edit of that date:
    *before* and *after* are the appliance before and after one update. Returns
    ``{task_id: updated task}`` for each task it moved. The input is not mutated.

    Only an edit starts this. A completion also writes ``last_replaced``, but not
    through an appliance update, so undoing or moving a completion never snaps the
    task back to the part's date. A task keeps its schedule when it has a recorded
    completion at or after the new date, because that completion is newer evidence.
    """
    old_dates = {
        part.get("id"): part.get("last_replaced")
        for part in before.get("parts") or []
        if isinstance(part, dict)
    }
    edited: dict[Any, str] = {}
    for part in after.get("parts") or []:
        part_id = part.get("id")
        # A new part has no task yet; the reconcile anchors it when it creates one.
        if part_id not in old_dates:
            continue
        if part.get("last_replaced") == old_dates[part_id]:
            continue
        anchored = qualify_iso(part.get("last_replaced"), now.tzinfo)
        if anchored:
            edited[part_id] = anchored

    moved: dict[str, dict[str, Any]] = {}
    if not edited:
        return moved
    for tid, task in tasks.items():
        src = part_source(task)
        if not src or src.get("manual") or src.get("asset_id") != after.get("id"):
            continue
        anchored = edited.get(src.get("part_id"))
        if anchored is None:
            continue
        if task.get("recurrence_type") != REC_FLOATING:
            continue
        if part_role(task) != PART_ROLE_REPLACE:
            continue
        anchor_at = datetime.fromisoformat(anchored)
        if any(
            datetime.fromisoformat(stamp) >= anchor_at
            for entry in task.get("completions") or []
            if (stamp := qualify_iso(entry.get("ts"), now.tzinfo))
        ):
            continue
        if task.get("last_completed") == anchored:
            continue
        updated = {**task, "last_completed": anchored}
        schedule_edit.after_edit(task, updated, now=now)
        moved[tid] = updated
    return moved


#: Completion entry key of a buy task: the level of the part after the Done, as
#: ``{"stock", "reorder_at"}``. Store bookkeeping like ``stock_added``, not metadata.
BUY_LEVEL = "buy_level"


def buy_level(part: dict[str, Any]) -> dict[str, Any]:
    """The level that a completed buy task keeps: the count and the reorder number."""
    return {"stock": part["stock"], "reorder_at": part.get("reorder_at")}


def _needs_next_buy(level: dict[str, Any], part: dict[str, Any]) -> bool:
    """Whether a low *part* got lower than *level*: less stock, or a higher number."""
    return part["stock"] < level["stock"] or part["reorder_at"] > level["reorder_at"]


def _raised_level(level: dict[str, Any], part: dict[str, Any]) -> dict[str, Any]:
    """*level* after *part* got better but stayed low, so a later drop counts again."""
    return {
        "stock": max(level["stock"], part["stock"]),
        "reorder_at": min(level["reorder_at"], part["reorder_at"]),
    }


def _new_buy_task(
    asset: dict[str, Any], part: dict[str, Any], name: str, *, now: datetime
) -> dict[str, dict[str, Any]]:
    """A new open buy task for *part*, as ``{task_id: task}``."""
    task = models.build_task(
        {
            "name": name,
            "recurrence_type": REC_ONE_OFF,
            "device_id": asset.get("device_id"),
            "area_id": asset.get("area_id"),
            "source": {
                "buy": {
                    "asset_id": asset["id"],
                    "part_id": part["id"],
                    BUY_GENERATED_NAME: name,
                }
            },
        },
        now=now,
    )
    return {task["id"]: task}


def clear_unreached_limits(
    before: dict[str, Any],
    after: dict[str, Any],
    tasks: dict[str, dict[str, Any]],
    *,
    now: datetime,
) -> dict[str, dict[str, Any]]:
    """Make a replacement task dormant when an edit leaves no limit that is reached.

    Only a counted wear item has such a task. A months-only item has a floating task,
    which :func:`reanchor_edited_parts` and :func:`reconcile_part_tasks` move.

    :func:`settle_use_tasks` only arms a task. Without this step, a task that the old
    limits made due stays due after the user raises them. *before* and *after* are the
    appliance before and after one update. Returns ``{task_id: updated task}`` for each
    task that it cleared. The input is not mutated.

    The stored reason decides (:mod:`due_cause`): a task that a person or an automation
    made due stays due. A task from an older version has no reason. There, the task
    was made due by the limits if the part is due by its old values at the same *now*.
    A snoozed or a disabled task follows the same rule. No completion or skip is
    recorded.
    """
    old_parts = {part.get("id"): part for part in before.get("parts") or []}
    cleared: dict[str, dict[str, Any]] = {}
    pairs = counted_part_pairs({after["id"]: after}, tasks)
    for _asset, part, use_task, replace_task in pairs:
        old = old_parts.get(part["id"])
        if old is None or not part_counts_uses(old):
            continue
        if replace_task.get("next_due") is None or replacement_is_due(
            part, use_task, replace_task, now=now
        ):
            continue
        cause = due_cause.cause_of(replace_task)
        if cause == due_cause.CAUSE_LIMIT or (
            cause is None and replacement_is_due(old, use_task, replace_task, now=now)
        ):
            cleared[replace_task["id"]] = {**replace_task}
            due_cause.release(cleared[replace_task["id"]])
    return cleared


def reconcile_buy_tasks(
    assets: dict[str, dict[str, Any]],
    tasks: dict[str, dict[str, Any]],
    *,
    name_template: str = _DEFAULT_BUY_NAME_TEMPLATE,
    now: datetime,
) -> tuple[dict[str, dict[str, Any]], bool]:
    """Compute the task map with auto-created "buy" tasks synced to low parts.

    Returns ``(new_tasks, changed)``. A buy task is **desired** for every ``(asset,
    part)`` where the part opts in (``part_wants_buy_task``) *and* is currently low
    (``part_is_low``). The task is a one-off ``"Buy {part}"`` reminder attached to the
    asset's device, keyed by ``source = {"buy": {asset_id, part_id}}`` so the
    reconciler exclusively owns it.

    Idempotency is **per low episode**: the existing index counts a buy task for a
    part whether it is open *or already completed*, so completing the reminder does
    not respawn it at once. If the part stays low and then gets lower than the level
    of that completion (:data:`BUY_LEVEL`), a new reminder replaces the completed one.
    A completion with no level comes from an older version, and it takes the level of
    this pass. The buy task is orphan-removed the moment
    its key leaves the desired set — the part restocked above the threshold, opted
    out, or was deleted — which also ends the episode and re-arms the next one.

    Pure: the input maps are not mutated, and the name is localized by the caller
    (``store.reconcile_buy_tasks`` resolves ``hass.config.language``). Only an
    **open** reminder is updated. Its name follows a part rename and a change of
    language, the same drift the wear-part reconciler corrects, but only while it is
    still a generated name (:func:`is_generated_buy_name`). A name someone typed is
    kept. Its device and area follow the appliance. A completed reminder is a record,
    so it is left as it was.
    """
    result = dict(tasks)

    desired: dict[tuple[str, str], tuple[dict, dict]] = {}
    for asset in assets.values():
        for part in asset.get("parts", []):
            if part_wants_buy_task(part) and part_is_low(part):
                desired[(asset["id"], part["id"])] = (asset, part)

    # Index existing buy tasks by their part key — open OR completed — so a completed
    # reminder still "occupies" the episode and blocks a duplicate.
    existing_by_key: dict[tuple[str, str], str] = {}
    for tid, task in result.items():
        src = buy_source(task)
        if src:
            existing_by_key[(src["asset_id"], src["part_id"])] = tid

    changed = False

    # Remove orphaned buy tasks (part restocked / opted out / part or asset gone).
    for key, tid in list(existing_by_key.items()):
        if key not in desired:
            del result[tid]
            existing_by_key.pop(key, None)
            changed = True

    # Create a buy task for each desired key that has none, and keep the name of an
    # open one in step with its part and the language.
    for key, (asset, part) in desired.items():
        name = name_template.format(part=part["name"])
        if key in existing_by_key:
            tid = existing_by_key[key]
            current = result[tid]
            if recurrence.one_off_completed(current):
                entries = current.get("completions") or []
                last = recurrence.latest_completion(entries)
                if last is None:
                    continue
                level = last.get(BUY_LEVEL) or buy_level(part)
                if not _needs_next_buy(level, part):
                    level = _raised_level(level, part)
                    if level != last.get(BUY_LEVEL):
                        result[tid] = {
                            **current,
                            "completions": [
                                {**e, BUY_LEVEL: level} if e is last else e
                                for e in entries
                            ],
                        }
                        changed = True
                    continue
                del result[tid]
                result.update(_new_buy_task(asset, part, name, now=now))
                changed = True
                continue
            updates: dict[str, Any] = {}
            stored = str(current.get("name") or "")
            if stored != name and _name_is_ours(current, stored):
                updates["name"] = name
            # An open reminder follows its appliance to a new device or area, the
            # same as a wear item task (B09-6).
            for field in ("device_id", "area_id"):
                if current.get(field) != asset.get(field):
                    updates[field] = asset.get(field)
            if updates:
                updated = models.merge_update(current, updates, now=now)
                if "name" in updates:
                    source = current["source"]
                    buy = {**source[TASK_SOURCE_BUY], BUY_GENERATED_NAME: name}
                    updated["source"] = {**source, TASK_SOURCE_BUY: buy}
                result[tid] = updated
                changed = True
            continue
        result.update(_new_buy_task(asset, part, name, now=now))
        changed = True

    return result, changed
