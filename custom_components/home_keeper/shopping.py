"""Pure planning for the shopping-list mirror of auto-buy reminders.

An auto-buy reminder (``source = {"buy": {asset_id, part_id}}``, minted by
``reconcile.reconcile_buy_tasks`` while a part is low) can be mirrored onto an
existing Home Assistant to-do list — a shopping list — so it reaches voice
assistants and list widgets instead of living only on
``todo.home_keeper_tasks``. This module owns the whole decision: given what we
mirrored last time, what Home Keeper wants bought now, and what is actually on
the list, it returns the operations to apply. ``shopping_sync.py`` is the
Home-Assistant-aware half that reads the list, executes the plan, and feeds
tick-offs back into the store.

Like ``reconcile.py`` this imports nothing from Home Assistant: it is a pure
transformation over plain dicts, so every branch of the state machine is
unit-testable without an HA runtime (see ``tests/unit/test_shopping.py``).

Two rules shape the plan:

* **The list mirrors what Home Keeper currently wants bought.** An item we put
  there is removed once its reminder goes away unbought — the stock was topped
  up by hand, auto-buy was switched off, the part was deleted.
* **A completed item is never touched.** Whoever ticked it off — the shopper on
  their phone, or Home Keeper when the reminder was completed elsewhere — the
  entry stays as their record. Finding one ticked off while its reminder is
  still open is the *reverse* direction: Home Keeper completes the reminder,
  which restocks the part.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from .assets import find_part, part_restock_label
from .reconcile import buy_source
from .recurrence import one_off_completed
from .todo_gone import GONE_AT, NOT_ADDED, GoneLines, Missing, gone_since
from .todo_items import (
    ABSENT_GRACE,
    CAP_DESCRIPTION,
    REPLACES,
    STATUS_COMPLETED,
    STATUS_NEEDS_ACTION,
    add_unconfirmed,
    find_open,
    hold_ticked,
    item_identity,
    item_is_open,
    replaced_by_next,
    resolve_tracked,
    returned_lines,
    uids_held,
    uids_reading,
)
from .todo_items import same_text as _same_text

__all__ = [
    "LINE_STYLES",
    "LINE_STYLE_PRODUCT_ONLY",
    "LINE_STYLE_WITH_VERB",
    "STATUS_COMPLETED",
    "STATUS_NEEDS_ACTION",
    "TODO_DOMAIN",
    "AddOp",
    "BuyList",
    "CompleteOp",
    "RemoveOp",
    "SyncPlan",
    "UpdateOp",
    "buy_tasks_by_part",
    "line_for",
    "lists_to_read",
    "needs_pass",
    "normalize_items",
    "normalize_line_style",
    "normalize_target",
    "part_key",
    "plan_sync",
    "source_key",
    "wanted_lines",
]

# How a reminder's line is titled on the shopping list: the reminder's own name
# ("Buy fabric softener"), or the part's name alone ("Fabric softener"). The first is
# the default; the values are stored in the entry options and accepted by
# ``set_options``, so they are a contract.
LINE_STYLE_WITH_VERB = "with_verb"
LINE_STYLE_PRODUCT_ONLY = "product_only"
LINE_STYLES = (LINE_STYLE_WITH_VERB, LINE_STYLE_PRODUCT_ONLY)

# The only entity domain a mirror target may live in.
TODO_DOMAIN = "todo"

# Separator for the ``asset_id``/``part_id`` pair that keys a mirrored item. The
# part — not the buy task — is the identity: a reminder is deleted and minted
# afresh for each low episode, and the mirror has to survive that.
_KEY_SEP = ":"

# Separator for the list in the key of a part that is on more than 1 list. The first
# list of a part has the bare part key, which is the only key an older version knows.
_LIST_SEP = "@"


def part_key(asset_id: str, part_id: str) -> str:
    """The tracking key for one part's mirrored reminder."""
    return f"{asset_id}{_KEY_SEP}{part_id}"


def normalize_line_style(value: Any) -> str:
    """Coerce a configured line style to one of :data:`LINE_STYLES`.

    Anything unknown reads as the default, so a stored value from a future version
    (or a typo in a hand-written ``set_options`` call) never stops the mirror.
    """
    return value if value in LINE_STYLES else LINE_STYLE_WITH_VERB


def normalize_target(value: Any) -> str:
    """Coerce a configured mirror target to a ``todo.*`` entity id, or ``""``.

    ``""`` is the off switch, and it is also what anything unusable collapses to
    — a blank string, a non-string, an entity in some other domain, anything not
    shaped like an entity id at all. Keeping the rule here (rather than in
    ``options.py``) means the options flow, the ``set_options`` service and the
    panel all coerce identically, and the rule itself is covered by the unit
    suite.
    """
    if not isinstance(value, str):
        return ""
    entity_id = value.strip().lower()
    parts = entity_id.split(".")
    # An entity id is exactly ``domain.object_id`` — one dot, both halves filled.
    if len(parts) != 2 or parts[0] != TODO_DOMAIN or not parts[1]:
        return ""
    return entity_id


def buy_tasks_by_part(
    tasks: dict[str, dict[str, Any]],
    assets: dict[str, dict[str, Any]] | None = None,
    *,
    style: str = LINE_STYLE_WITH_VERB,
    lang: str | None = None,
) -> dict[str, dict[str, Any]]:
    """Index the auto-buy reminders in *tasks* by their part key.

    Each value is ``{"task_id", "name", "amount", "completed"}`` — everything the
    planner needs, so it never has to know the task schema. A reminder with no name
    is skipped: an empty summary is not something a to-do list can hold.

    ``name`` is the title of the line on the shopping list. With the default
    *style* that is the reminder's own name ("Buy fabric softener"); with
    ``product_only`` it is the part's name alone ("Fabric softener"), so the line
    reads like one the household wrote by hand. The reminder keeps its full name
    everywhere else (the panel, the calendar, a notification), where the verb says
    what to do. A part that is gone falls back to the reminder's name.

    ``amount`` is how much to buy ("500 ml", "×2"), or ``""`` for the ordinary
    one-spare part, formatted for *lang*. Where it goes — the item's description
    or a suffix on the title — depends on the list, so :func:`line_for` decides
    that per list.
    """
    indexed: dict[str, dict[str, Any]] = {}
    for task_id, task in tasks.items():
        source = buy_source(task)
        if source is None:
            continue
        name = str(task.get("name") or "").strip()
        if not name:
            continue
        part = _source_part(assets, source)
        if style == LINE_STYLE_PRODUCT_ONLY and part is not None:
            name = str(part.get("name") or "").strip() or name
        entry = {
            "task_id": str(task.get("id") or task_id),
            "name": name,
            "amount": part_restock_label(part, lang) if part is not None else "",
            "completed": one_off_completed(task),
        }
        key = source_key(source)
        # The reconciler keeps at most one buy task per part. If storage somehow
        # holds both a completed one and a fresh one, mirror the open one.
        current = indexed.get(key)
        if current is None or (current["completed"] and not entry["completed"]):
            indexed[key] = entry
    return indexed


@dataclass(frozen=True)
class BuyList:
    """1 to-do list that gets buy reminders, and how a line on it works.

    *task_ids* are the reminders its owner selects, or ``None`` for each of them.
    *two_way* off means that a tick on the list completes nothing. *vanish* on means
    that a line somebody removed counts as bought.
    """

    entity_id: str
    style: str = LINE_STYLE_WITH_VERB
    two_way: bool = True
    vanish: bool = False
    task_ids: frozenset[str] | None = None


def buy_lists(
    shopping_list: BuyList,
    owners: list[dict[str, Any]],
    *,
    selects: Callable[[dict[str, Any]], frozenset[str]],
) -> list[BuyList]:
    """Every list that gets buy reminders, the first owner of a shared list first.

    The *shopping_list* of the settings goes first, then the profiles in their order.
    *owners* are the profiles that sync buy tasks, and *selects* gives the ids of the
    reminders that the filter of a profile selects.
    """
    return [shopping_list] + [
        BuyList(
            entity_id=profile["sync"]["entity_id"],
            style=profile["sync"]["line_style"],
            two_way=profile["sync"]["two_way"],
            vanish=profile["sync"]["vanish_as_completed"],
            task_ids=selects(profile),
        )
        for profile in owners
    ]


def wanted_lines(
    lists: list[BuyList],
    tasks: dict[str, dict[str, Any]],
    assets: dict[str, dict[str, Any]] | None = None,
    *,
    tracked: dict[str, dict[str, Any]],
    lang: str | None = None,
) -> dict[str, dict[str, Any]]:
    """Every line wanted on every list: ``tracking key -> want``.

    A want is a :func:`buy_tasks_by_part` entry plus the ``entity_id`` it belongs on
    and the ``two_way`` and ``vanish`` of that list. Two owners of 1 list give 1 line
    for each part, and the first owner decides how the line reads and works.

    A completed reminder is wanted whatever an owner selects: it has no due date any
    more, so a filter cannot match it, and its line must be ticked off.

    A line that is on a list keeps its key from *tracked*, so a change in the order of
    the owners moves nothing. A new line takes the bare part key when it is free.
    """
    by_part: dict[str, dict[str, dict[str, Any]]] = {}
    for owner in lists:
        selected = {
            task_id: task
            for task_id, task in tasks.items()
            if owner.task_ids is None
            or task_id in owner.task_ids
            or one_off_completed(task)
        }
        indexed = buy_tasks_by_part(selected, assets, style=owner.style, lang=lang)
        for part, line in indexed.items():
            wants = by_part.setdefault(part, {})
            current = wants.get(owner.entity_id)
            if current is None or (current["completed"] and not line["completed"]):
                wants[owner.entity_id] = {
                    **line,
                    "entity_id": owner.entity_id,
                    "two_way": owner.two_way,
                    "vanish": owner.vanish,
                }
    desired: dict[str, dict[str, Any]] = {}
    for key in sorted(tracked):
        wants = by_part.get(key.split(_LIST_SEP, 1)[0], {})
        want = wants.pop(str(tracked[key].get("entity_id") or ""), None)
        if want is not None:
            desired[key] = want
    for part, wants in by_part.items():
        for entity_id, want in wants.items():
            key = part if part not in desired else f"{part}{_LIST_SEP}{entity_id}"
            desired[key] = want
    return desired


def line_for(
    want: dict[str, Any], caps: frozenset[str] = frozenset()
) -> tuple[str, str | None]:
    """The ``(summary, description)`` one wanted reminder reads as on a list.

    A list that can hold a description gets the amount there, under the title —
    "Fabric softener" over "500 ml", the way a shopping app shows a line someone
    typed. Any other list gets it as a suffix, "Fabric softener (500 ml)", and a
    description of ``None``: that list is never sent one, and never compared on
    one, because it would drop the value and the next pass would write it again.
    """
    name = str(want["name"])
    amount = str(want.get("amount") or "")
    if CAP_DESCRIPTION in caps:
        return name, amount
    return (f"{name} ({amount})" if amount else name), None


def source_key(source: dict[str, Any]) -> str:
    """The tracking key for a ``buy_source`` mapping."""
    return part_key(str(source["asset_id"]), str(source["part_id"]))


def _source_part(
    assets: dict[str, dict[str, Any]] | None, source: dict[str, Any]
) -> dict[str, Any] | None:
    """The part one reminder points at, or ``None`` when it is gone.

    Total by design: an asset or part the reminder points at may be gone by the time
    a pass runs (the reconciler retires the task moments later), and a line that
    briefly loses its amount is far better than a mirror pass that raises.
    """
    if not assets:
        return None
    asset = assets.get(str(source["asset_id"]))
    if asset is None:
        return None
    return find_part(asset, str(source["part_id"]))


def normalize_items(response: Any, entity_id: str) -> list[dict[str, Any]] | None:
    """Extract *entity_id*'s items from a ``todo.get_items`` response.

    Returns ``None`` when the response carries nothing for that entity, which the
    planner reads as *unknown* — a list we could not see is left strictly alone
    rather than guessed at. An entity that genuinely holds nothing answers with
    an empty list, which is a very different instruction.
    """
    if not isinstance(response, dict):
        return None
    payload = response.get(entity_id)
    if not isinstance(payload, dict):
        return None
    items = payload.get("items")
    if not isinstance(items, list):
        return None
    return [item for item in items if isinstance(item, dict)]


@dataclass(frozen=True)
class AddOp:
    """Put a new item on *entity_id* for the reminder tracked as *key*."""

    key: str
    entity_id: str
    summary: str
    description: str | None = None


@dataclass(frozen=True)
class UpdateOp:
    """Tick *item* off, rename it, set its description, or a mix of those."""

    key: str
    entity_id: str
    item: str
    status: str | None = None
    rename: str | None = None
    description: str | None = None


@dataclass(frozen=True)
class RemoveOp:
    """Take *item* off *entity_id* — it is not wanted any more.

    *moved* says that the reminder goes on another list after this.
    """

    key: str
    entity_id: str
    item: str
    moved: bool = False


@dataclass(frozen=True)
class CompleteOp:
    """Complete a Home Keeper reminder because its item was ticked off (or vanished).

    *at* is the time of the first read without the item, or ``None`` for now.
    """

    key: str
    task_id: str
    at: datetime | None = None


@dataclass(frozen=True)
class SyncPlan:
    """Everything one mirror pass wants done.

    ``tracked`` is the bookkeeping map as it will read **once every operation
    has succeeded**. Each op carries the ``key`` it belongs to so the driver can
    put an entry back when its call fails: a remove that did not happen must
    stay tracked, or the item it left behind is orphaned on the list forever
    with nothing left to remember it by. Failure is therefore always "try again
    next pass", never a compensating write.
    """

    add: list[AddOp] = field(default_factory=list)
    update: list[UpdateOp] = field(default_factory=list)
    remove: list[RemoveOp] = field(default_factory=list)
    complete: list[CompleteOp] = field(default_factory=list)
    tracked: dict[str, dict[str, Any]] = field(default_factory=dict)
    absent: dict[str, float] = field(default_factory=dict)
    shown: dict[str, set[str]] = field(default_factory=dict)
    read: dict[str, set[str]] = field(default_factory=dict)
    ask: set[str] = field(default_factory=set)
    left: set[str] = field(default_factory=set)


def still_to_buy(
    op: CompleteOp, *, tasks: dict[str, dict[str, Any]], bought: set[str]
) -> bool:
    """Whether *op* is the first completion of its reminder.

    *bought* are the reminders that this pass completed: a tick on 2 lists is 1
    purchase. *tasks* are the tasks now, because somebody can complete one while the
    pass reads the lists. Each completion restocks the part.
    """
    task = tasks.get(op.task_id)
    return op.task_id not in bought and not (
        task is not None and one_off_completed(task)
    )


def other_lines_to_tick(
    settled: dict[str, dict[str, Any]], *, bought: set[str]
) -> bool:
    """Whether a reminder that this pass completed still has a line on another list.

    If so, a second pass must tick that line off before the reminder goes away, because
    after that the line would be removed.
    """
    return any(entry.get("task_id") in bought for entry in settled.values())


def lines_to_move(plan: SyncPlan, settled: dict[str, dict[str, Any]]) -> bool:
    """Whether a line left its old list, so that a second pass puts it on the new one.

    The planner waits for the remove, so a failed one adds nothing (B11-4).
    """
    return any(op.moved and op.key not in settled for op in plan.remove)


def plan_sync(
    *,
    tracked: dict[str, dict[str, Any]],
    desired: dict[str, dict[str, Any]],
    items_by_entity: dict[str, list[dict[str, Any]]],
    now: datetime,
    uptime: float,
    absent: dict[str, float],
    capabilities: dict[str, frozenset[str]] | None = None,
    gone: frozenset[str] = frozenset(),
    shown: Mapping[str, set[str]] | None = None,
    read: Mapping[str, set[str]] | None = None,
    keeps_completed: Collection[str] = (),
    answers: Mapping[str, bool] | None = None,
    others: Mapping[str, list[dict[str, Any]]] | None = None,
) -> SyncPlan:
    """Decide what to do about the mirror this pass.

    *tracked* is what we mirrored last time (``key -> {entity_id, summary, uid,
    task_id, description?, user_named?, user_described?, adopted?, dismissed?,
    older?}``), *desired* is :func:`wanted_lines` over the current task map,
    *items_by_entity* holds the live contents of every list we could read, and
    *capabilities* says which optional fields each list can hold (see
    :func:`line_for`).

    ``summary`` in *tracked* is the text Home Keeper last wrote. An item that has a
    uid and reads differently was renamed by the user, so it is marked
    ``user_named`` and its title is left alone from then on: the user's name for the
    thing wins. Completion, the description and removal still sync.

    A line that holds a note Home Keeper did not write is marked ``user_described``,
    and its note is not replaced with the amount while the note is there.

    An open line that already read as the reminder is adopted, not duplicated, and
    marked ``adopted``. Home Keeper changes only lines it added: a tick on an
    adopted line completes the reminder, but Home Keeper never removes, ticks off,
    renames or rewrites it. It lets go of the line instead.

    A list absent from *items_by_entity* could not be read — it is unavailable,
    or the integration behind it is not loaded — so nothing is planned for it and
    its bookkeeping is carried forward untouched. That is what keeps a broken
    shopping list from quietly deleting the mirror's memory of it. A list in
    *gone* does not exist at all any more (no state, no registry entry): an entry
    on it that is not wanted there is dropped, because its line went with the list,
    and pass two can then put the reminder on the new list (B10-2).

    A fresh add carries ``added_at`` (stamped from *now*) until a pass sees the
    line. While it does, a ticked-off line with the same text is last episode's
    record, not our new line (``todo_items.hold_ticked``).

    *absent* is ``absent`` of the last plan, on the clock of *uptime*. A line that is
    not on its list is held for ``todo_items.ABSENT_GRACE``, and a late add for longer.

    ``task_id`` is the reminder that the line stood for when a pass last saw it. A part
    that is low again has a new reminder with the same key. A tick or an absence that
    this pass sees for the first time can be from the time of the old reminder, so it
    buys nothing for the new one, which gets a line of its own. An entry of an older
    version has no ``task_id``: a tick on its line counts, an absence does not.

    *shown*, *read*, *keeps_completed*, *answers* and *others* are those of
    ``todo_list.plan_sync``. A line that is gone means the same in both syncs
    (``todo_gone``).
    """
    plan = SyncPlan()
    caps_by_entity = capabilities or {}
    # Item identities already spoken for this pass, so two parts whose reminders
    # happen to read the same can never fight over one list entry.
    claimed: set[tuple[str, str]] = set()
    # Keys pass one has finished with, which pass two must not re-add. Only the
    # reverse direction lands here: its reminder is still open (Home Keeper has
    # not completed it yet) but the shopper already ticked the item off, and
    # putting a second copy on the list would undo exactly what they just did.
    settled: set[str] = set()
    uids = uids_held(tracked)
    # The earlier lines of each reminder that gets a new line in this pass.
    replaces: dict[str, list[str]] = {}
    # The reminders that the user said they bought, and when the line went.
    bought: list[tuple[Missing, datetime]] = []
    gone_lines = GoneLines(
        plan,
        items_by_entity,
        shown=shown,
        read=read,
        absent=absent,
        others=others,
        uptime=uptime,
        now=now,
    )

    for key in sorted(tracked):
        marked = tracked[key]
        entry = {name: value for name, value in marked.items() if name != GONE_AT}
        entity_id = str(entry.get("entity_id") or "")
        summary = str(entry.get("summary") or "")
        want = desired.get(key)
        target = str(want["entity_id"]) if want is not None else ""
        task_id = entry.get("task_id")
        same_task = want is not None and task_id == want["task_id"]
        if task_id is None and want is not None:
            # An entry of an older version. Its line stands for the reminder of now.
            entry = {**entry, "task_id": want["task_id"]}
        if entry.get(REPLACES):
            replaces[key] = entry[REPLACES]

        # Whether a check-off is a possible reason if the line is gone. Its owner asks
        # for that reading. It needs the uid, because a line that no pass saw on the
        # list did not leave it.
        done = (
            want is not None
            and same_task
            and entity_id == target
            and entity_id not in keeps_completed
            and want.get("two_way", True)
            and bool(want.get("vanish"))
            and not want["completed"]
            and bool(entry.get("uid"))
        )
        if entity_id != target:
            plan.left.add(key)
        items = items_by_entity.get(entity_id)
        if items is None:
            gone_lines.unread(key)
            if entity_id == target or entity_id not in gone:
                plan.tracked[key] = dict(marked)
            continue
        if entry.get(NOT_ADDED):
            # The add failed, so there is no line to find. A reminder that is still
            # wanted is added below.
            continue

        item = resolve_tracked(
            items,
            entity_id=entity_id,
            uid=entry.get("uid"),
            summary=summary,
            claimed=claimed,
            older=entry.get("older"),
            taken=uids.get(entity_id, ()),
        )
        if item is None:
            if not entry.get("dismissed"):
                gone_lines.is_gone(key, entity_id)
                if want is not None and done:
                    gone_at = marked.get(GONE_AT)
                    line = Missing(key, str(want["task_id"]), entry, gone_at)
                    answer = (answers or {}).get(key) if gone_at else None
                    if answer is None:
                        gone_lines.can_be_done(entity_id, line)
                    elif answer:
                        bought.append((line, gone_since(marked, now=now)))
                    else:
                        # The entry goes, so the reminder gets a new line.
                        replaces[key] = replaced_by_next(entry)
                    continue
                # No new ``added_at`` here, as ``hold_absent`` sets: a line with no uid
                # that comes back ticked off would read as a late add (``hold_ticked``).
                since = absent.get(key, uptime)
                late = entry.get("added_at") and not add_unconfirmed(entry, now=now)
                if uptime - since < ABSENT_GRACE.total_seconds() or late:
                    plan.tracked[key], plan.absent[key] = dict(tracked[key]), since
                    continue
            # Someone deleted our item off the list. Take that as "not this one,
            # thanks" and leave it deleted — re-adding it every five minutes
            # would just be an argument. Keep the bookkeeping while the reminder
            # is open so the mirror stays quiet, and let it go when the reminder
            # does. A line that went while gone did not mean bought (*done*, above) is
            # marked ``dismissed``, and never counts later. A new reminder, or another
            # list, gets a line of its own from pass two.
            if (
                want is not None
                and not want["completed"]
                and entity_id == target
                and (same_task or task_id is None)
            ):
                plan.tracked[key] = {**entry, "dismissed": True}
            continue

        # The line is on the list, so an earlier deletion counts no more.
        entry = {k: v for k, v in entry.items() if k != "dismissed"}
        identity = item_identity(item)
        claimed.add((entity_id, identity))
        for uid in returned_lines(entry, items, summary=summary):
            claimed.add((entity_id, uid))
            plan.remove.append(RemoveOp(key, entity_id, uid))

        if not item_is_open(item):
            # Ticked off. If the reminder is still open, that tick is the user
            # telling Home Keeper they bought it.
            if (
                want is not None
                and not want["completed"]
                and (same_task or task_id is None)
            ):
                if not want.get("two_way", True):
                    # The owner wants no answer from this list. Keep the entry, or
                    # the next pass would add a second line. A tick on the old list
                    # does not keep the reminder off this one.
                    if entity_id == target:
                        plan.tracked[key] = dict(entry)
                    continue
                if (held := hold_ticked(entry, now=now)) is not None:
                    plan.tracked[key] = held
                    continue
                plan.complete.append(CompleteOp(key, str(want["task_id"])))
                settled.add(key)
            continue

        if entry.get("adopted"):
            # A line the shopper wrote before Home Keeper wanted it. A tick on it
            # still counts (above), but Home Keeper never removes, ticks off,
            # renames or rewrites it. When the reminder no longer needs it, the
            # entry is dropped and the line stays as the shopper wrote it.
            if entity_id == target and want is not None and not want["completed"]:
                plan.tracked[key] = {
                    "entity_id": entity_id,
                    "summary": summary,
                    "uid": item.get("uid"),
                    "task_id": want["task_id"],
                    "adopted": True,
                }
                if entry.get(REPLACES):
                    plan.tracked[key][REPLACES] = entry[REPLACES]
            else:
                settled.add(key)
            continue

        if want is None:
            # The reminder went away without anyone buying anything, or its list no
            # longer gets buy reminders.
            plan.remove.append(RemoveOp(key, entity_id, identity))
            continue
        if entity_id != target:
            # The reminder moved to another list: clear the item
            # from the list it is on. The next pass puts it on the new list, after
            # the remove lands. An add in this pass shares the key with the remove,
            # so a failed remove and its add overwrite each other's bookkeeping
            # (B11-4).
            plan.remove.append(
                RemoveOp(key, entity_id, identity, moved=not want["completed"])
            )
            settled.add(key)
            continue
        if want["completed"]:
            # Completed inside Home Keeper — tick the mirror off to match, so the
            # shopper sees it done rather than watching the line vanish.
            plan.update.append(
                UpdateOp(key, entity_id, identity, status=STATUS_COMPLETED)
            )
            continue

        caps = caps_by_entity.get(entity_id, frozenset())
        name, description = line_for(want, caps)
        wanted = description
        live = str(item.get("summary") or "")
        # A title that is neither what we last wrote nor what we write now was
        # typed by someone. One that matches the new name is a list that showed our
        # rename late, which is not a user rename.
        # A list that stores a title in another case or space did not rename it.
        user_named = bool(entry.get("user_named")) or (
            bool(item.get("uid"))
            and bool(summary)
            and not _same_text(live, summary)
            and not _same_text(live, name)
        )
        rename = name if not user_named and not _same_text(live, name) else None
        current = str(item.get("description") or "")
        recorded = str(entry.get("description") or "")
        # A note that is neither what Home Keeper last wrote nor what it writes now
        # was typed by someone: on an adopted line, on a line with no amount, or
        # over the amount (B11-3). This is the rule for a title, above. Never write
        # the amount over the note or clear it. The flag is not kept: when the note
        # goes, the next pass writes the amount. A list that shows our write late
        # reads as a note until it shows the write.
        user_described = bool(current) and not any(
            _same_text(current, ours) for ours in (recorded, wanted) if ours
        )
        if description is not None and (
            _same_text(current, description) or user_described
        ):
            description = None
        if rename is not None or description is not None:
            plan.update.append(
                UpdateOp(
                    key, entity_id, identity, rename=rename, description=description
                )
            )
        new_entry: dict[str, Any] = {
            "entity_id": entity_id,
            "summary": live if user_named else name,
            "uid": item.get("uid"),
            "task_id": want["task_id"],
        }
        if entry.get("uid") not in (None, item.get("uid")):
            # Another line with the same text took the place of ours.
            new_entry[REPLACES] = replaced_by_next(entry)
        elif entry.get(REPLACES):
            new_entry[REPLACES] = entry[REPLACES]
        if user_named:
            new_entry["user_named"] = True
        if user_described and current != wanted:
            new_entry["user_described"] = True
        # Record only a description Home Keeper wrote. Recording the shopper's own
        # note here would make the next pass read it as ours, and clear it.
        written: str | None = None
        if description is not None:
            written = description
        elif wanted and _same_text(current, wanted):
            written = wanted
        elif recorded and _same_text(current, recorded):
            written = recorded
        if CAP_DESCRIPTION in caps and written:
            new_entry["description"] = written
        plan.tracked[key] = new_entry

    for line, went in [*bought, *gone_lines.settle()]:
        plan.complete.append(CompleteOp(line.key, line.task_id, went))
        settled.add(line.key)

    for key in sorted(desired):
        if key in plan.tracked or key in settled:
            continue
        want = desired[key]
        if want["completed"]:
            # Never open a shopping entry for something already bought.
            continue
        target = str(want["entity_id"])
        items = items_by_entity.get(target)
        if items is None:
            continue
        caps = caps_by_entity.get(target, frozenset())
        name, description = line_for(want, caps)
        earlier = replaces.get(key, [])
        if earlier and tracked[key]["entity_id"] != target:
            earlier = []  # a uid means nothing on another list
        existing = find_open(items, entity_id=target, summary=name, claimed=claimed)
        if existing is not None:
            # Adopt a matching entry rather than stacking a duplicate on top of
            # it — the shopper may have written it themselves, or our own
            # bookkeeping may have been lost. It is marked ``adopted``, so pass
            # one never changes it.
            claimed.add((target, item_identity(existing)))
            plan.tracked[key] = {
                "entity_id": target,
                "summary": name,
                "uid": existing.get("uid"),
                "task_id": want["task_id"],
            }
            # An earlier line of ours that came back is ours again.
            left = [uid for uid in earlier if uid != existing.get("uid")]
            if len(left) == len(earlier):
                plan.tracked[key]["adopted"] = True
            if left:
                plan.tracked[key][REPLACES] = left
            continue
        plan.add.append(AddOp(key, target, name, description or None))
        # No uid: ``todo.add_item`` answers with nothing. The next pass binds one
        # by summary (see ``todo_items.resolve_tracked``), and until then the
        # summary is a perfectly good handle for ``update_item``/``remove_item``.
        added: dict[str, Any] = {
            "entity_id": target,
            "summary": name,
            "uid": None,
            "task_id": want["task_id"],
            "added_at": now.isoformat(),
        }
        if older := uids_reading(items, name):
            added["older"] = older
        if earlier:
            added[REPLACES] = earlier
        if description:
            added["description"] = description
        plan.tracked[key] = added
    return plan


def lists_to_read(
    tracked: dict[str, dict[str, Any]], *, targets: set[str]
) -> list[str]:
    """Every to-do list a pass must snapshot: *targets* plus any we still hold.

    A tracked entry names the list its item is on, so switching targets — even
    twice, even while Home Assistant was down — still leaves a trail back to
    whatever needs clearing.
    """
    entities = {
        str(entry.get("entity_id") or "")
        for entry in tracked.values()
        if entry.get("entity_id")
    }
    return sorted(entities | targets)


def needs_pass(
    *,
    tracked: dict[str, dict[str, Any]],
    desired: dict[str, dict[str, Any]],
    capabilities: dict[str, frozenset[str]] | None = None,
) -> bool:
    """Whether Home Keeper's own state has drifted from what it last mirrored.

    *capabilities* are keyed by list, and come from the state of each entity, so the
    answer still costs no list read.

    Reading a to-do list means a service call, and most reasons the mirror is
    poked — a completion somewhere else, a stock nudge on an unrelated part —
    change nothing it cares about. This answers "is there anything to do?" from
    the two maps alone, so a settled mirror costs nothing.

    It cannot see the shopper's side of the loop (an item ticked off on their
    phone is invisible here), so the surfaces that watch for *that* — the list's
    own state changes, and the periodic sweep — ask for a full pass regardless.
    """
    for key, entry in tracked.items():
        want = desired.get(key)
        if want is None or want["completed"] or entry.get(NOT_ADDED):
            return True
        target = str(want["entity_id"])
        if str(entry.get("entity_id") or "") != target:
            return True
        if entry.get("task_id", want["task_id"]) != want["task_id"]:
            return True
        if entry.get("adopted"):
            continue
        caps = (capabilities or {}).get(target, frozenset())
        name, description = line_for(want, caps)
        if not entry.get("user_named") and name != str(entry.get("summary") or ""):
            return True
        if (
            description is not None
            and not entry.get("user_described")
            and description != str(entry.get("description") or "")
        ):
            return True
    return any(
        key not in tracked and not want["completed"] for key, want in desired.items()
    )
