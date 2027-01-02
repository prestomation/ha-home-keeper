"""Item matching shared by the two to-do list syncs.

``shopping.py`` and ``todo_list.py`` plan against the same thing — somebody
else's ``todo.*`` list, read back over ``todo.get_items`` as plain dicts — and
both have to answer the same questions about it before either state machine gets
a look in: how is this item addressed in a service call, has it been ticked off,
which live item is the one a bookkeeping entry points at, and is there already an
open item reading like this? Those are facts about a to-do list rather than about
either sync, so they live here once and the planners keep only what genuinely
differs between them — what a *vanished* line means, what a key is, when a line
is wanted at all.

:func:`order_key` is the 1 order of tasks on a to-do list. The Home Keeper list
(``todo.py``) and the add loop of the profile sync (``todo_list.py``) both use it.

Pure like the planners it serves: nothing here imports Home Assistant, so every
branch is unit-testable without an HA runtime (see
``tests/unit/test_todo_items.py``).
"""

from __future__ import annotations

import unicodedata
from collections.abc import Collection, Mapping
from datetime import UTC, datetime, timedelta
from typing import Any

__all__ = [
    "ABSENT_GRACE",
    "CAP_DESCRIPTION",
    "CAP_DUE_DATE",
    "STATUS_COMPLETED",
    "STATUS_NEEDS_ACTION",
    "UNCONFIRMED_GRACE",
    "ItemIndex",
    "add_unconfirmed",
    "added_stamp",
    "find_open",
    "hold_absent",
    "item_identity",
    "item_is_open",
    "lines_gone",
    "order_key",
    "resolve_tracked",
    "same_text",
    "uids_held",
    "uids_reading",
]

# ``TodoItemStatus`` values, as the ``todo.get_items`` response spells them.
STATUS_NEEDS_ACTION = "needs_action"
STATUS_COMPLETED = "completed"

# Optional to-do item fields a list may or may not support, as capability tokens
# the sync drivers derive from the entity's ``supported_features``
# (``SET_DUE_DATE_ON_ITEM`` / ``SET_DESCRIPTION_ON_ITEM``). A planner only writes or
# compares these fields for entities whose capability set includes them: a list that
# drops a field would otherwise be rewritten on every pass, forever.
CAP_DUE_DATE = "due"
CAP_DESCRIPTION = "description"

# How long an entry whose add we could not confirm is held before it is re-added.
# It is a *staleness budget*, not a formula: it has to comfortably clear the slowest
# provider's visibility lag, and the slowest known is Home Assistant's CalDAV entity,
# which polls every 15 minutes. A grace below that could fire before the provider had
# any chance to show the item, recreating the duplicate this exists to prevent.
#
# Wall clock rather than a count of passes, deliberately: ``TodoSyncDriver`` runs up
# to four passes back to back with no delay between them, so "unseen for two passes"
# can elapse in milliseconds — entirely inside the window we are waiting out.
#
# What comes back to look once it expires is each sync's periodic sweep (every
# ``coordinator.SCAN_INTERVAL``), because a grace running out is neither a store
# mutation nor a list state change and so wakes nothing by itself. That sweep has to
# stay unconditional for this to repair at all; its docstring says so.
UNCONFIRMED_GRACE = timedelta(minutes=20)

# The same hold on a list that shows no items at all. A list that is empty by mistake
# can still take new lines, so each repeated add is 1 more line when it works again.
EMPTY_LIST_GRACE = timedelta(days=1)

# How long a line that Home Keeper saw before must stay off the list before it counts
# as gone. A list can give no items, or only some of them, for 1 read: during a slow
# start, or after an error of its service. Each line that is missing then would read as
# a check-off, and a wrong completion cannot be told from a real one later.
#
# It is the time from the first read without the line to the last one, with no read in
# between that shows it, so it needs 2 reads at least. The sweep reads the lists every
# ``coordinator.SCAN_INTERVAL``, so a real check-off completes the task in 5 to 10
# minutes. There is 1 time for all cases. A shorter time for a few missing lines would
# not help a list with 1 or 2 tasks, which is then empty or half empty.
ABSENT_GRACE = timedelta(minutes=5)

# The key of an entry that holds the uids of its earlier lines, and how many of them.
# Home Keeper put a new line on the list when they were gone. If an old one comes back,
# it goes, or the task is on the list 2 times.
REPLACES = "replaces"
MAX_REPLACES = 5


def _text_key(text: str) -> str:
    """The form of *text* that :func:`same_text` compares."""
    return "".join(text.split()).casefold()


def same_text(live: str, ours: str) -> bool:
    """Whether the *live* text on a list is the text Home Keeper wrote as *ours*.

    Case and white space do not count, because a list can change them when it
    stores a line ("500 ml" can come back as "500ML", a title can come back in
    lower case, a note can come back trimmed).
    """
    return _text_key(live) == _text_key(ours)


def _name_key(name: str) -> str:
    """The form of *name* that sorts, with no case and no accents.

    ``NFKD`` splits an accented letter into the letter and its accent, so "Évier"
    sorts with the names in "e". A letter with no such split, such as "ø" or "ł",
    keeps its code point and sorts after "z".
    """
    folded = name.casefold()
    if folded.isascii():
        return folded
    return "".join(
        char
        for char in unicodedata.normalize("NFKD", folded)
        if not unicodedata.combining(char)
    )


def order_key(due: str | None, name: str, task_id: str) -> tuple[bool, str, str, str]:
    """Where a task goes on a to-do list: by due date, then name, then id.

    *due* is the date that the list shows, as ``YYYY-MM-DD`` in the time zone of
    Home Assistant. A time of day would give an order that the user cannot see. A
    task with no date goes last. The id keeps 2 tasks with the same date and name
    in the same order each time.
    """
    return (due is None, due or "", _name_key(name), task_id)


class ItemIndex:
    """The items of 1 list by uid and by text, built once for a pass.

    A planner asks about each tracked entry and each wanted task. Without an index,
    each question scans the whole list, so a pass costs the square of the list
    length, on the event loop. The index keeps the order of the list inside each
    group, so the first match is the same item that a scan finds.
    """

    def __init__(self, items: list[dict[str, Any]]) -> None:
        self.by_uid: dict[str, list[dict[str, Any]]] = {}
        self.by_text: dict[str, list[dict[str, Any]]] = {}
        for item in items:
            uid = item.get("uid")
            if isinstance(uid, str):
                self.by_uid.setdefault(uid, []).append(item)
            key = _text_key(str(item.get("summary") or ""))
            self.by_text.setdefault(key, []).append(item)


def _index(items: list[dict[str, Any]] | ItemIndex) -> ItemIndex:
    return items if isinstance(items, ItemIndex) else ItemIndex(items)


def _by_text(
    items: list[dict[str, Any]] | ItemIndex,
    *,
    entity_id: str,
    summary: str,
    claimed: set[tuple[str, str]],
) -> list[dict[str, Any]]:
    """The unclaimed items that read as *summary*, best match first.

    An open item comes before a ticked-off one. With the same status, an item
    with the exact text comes before one that differs only in case or space.
    """
    found = [
        item
        for item in _index(items).by_text.get(_text_key(summary), ())
        if (entity_id, item_identity(item)) not in claimed
    ]
    return sorted(
        found,
        key=lambda item: (not item_is_open(item), item.get("summary") != summary),
    )


def item_identity(item: dict[str, Any]) -> str:
    """How a to-do item is addressed in a service call.

    ``todo.update_item`` / ``todo.remove_item`` accept either the item's uid or
    its summary, so a list that does not hand out uids is still addressable.
    """
    uid = item.get("uid")
    if isinstance(uid, str) and uid:
        return uid
    return str(item.get("summary") or "")


def item_is_open(item: dict[str, Any]) -> bool:
    """True unless the item has been ticked off."""
    return item.get("status") != STATUS_COMPLETED


def resolve_tracked(
    items: list[dict[str, Any]] | ItemIndex,
    *,
    entity_id: str,
    uid: Any,
    summary: str,
    claimed: set[tuple[str, str]],
    older: Mapping[str, bool] | None = None,
    taken: Collection[str] = (),
) -> dict[str, Any] | None:
    """Find the live item a tracked entry points at.

    The uid is authoritative when we captured one. Otherwise we fall back to the
    summary — that is how a freshly added item is picked up on the next pass
    (``todo.add_item`` returns nothing, so there is no uid to record at the
    time), and how a sync re-attaches to its own items if the bookkeeping is
    ever lost. The text matches as :func:`same_text` says. An open item wins
    over a ticked-off one, and then the exact text wins.

    When we captured a uid and no live item carries it, only an *open* item with
    the same text can take its place: the list recreated our line under a new uid.
    A ticked-off item with the same text is some earlier record, never ours, and
    reading it as our line turns a deleted item into a completed task (B09-1).

    *older* are the uids that read the same when we added our line, and whether each
    one was open then (:func:`uids_reading`). One that was ticked off is our line only
    if it is open again: a list can reuse its item. One that was open is never ours: the
    same pass ticks it off, and a list can show that late.

    *taken* are the uids that all entries hold (:func:`uids_held`). The text never
    finds one of those: with 2 tasks of the same name, a missing line of the first
    would take the line of the second, and the second would read as gone.
    """
    index = _index(items)
    bound = isinstance(uid, str) and bool(uid)
    if bound:
        for item in index.by_uid.get(uid, ()):
            if (entity_id, item_identity(item)) not in claimed:
                return item
    by_summary = [
        item
        for item in _by_text(
            index, entity_id=entity_id, summary=summary, claimed=claimed
        )
        if item.get("uid") not in taken and not _is_older(item, older or {})
    ]
    if by_summary and item_is_open(by_summary[0]):
        return by_summary[0]
    if bound:
        return None
    return by_summary[0] if by_summary else None


def uids_held(tracked: Mapping[str, dict[str, Any]]) -> dict[str, set[str]]:
    """The uids that the tracked entries hold, or held before, by list."""
    held: dict[str, set[str]] = {}
    for entry in tracked.values():
        entity_id = str(entry.get("entity_id") or "")
        for uid in (entry.get("uid"), *entry.get(REPLACES, ())):
            if uid:
                held.setdefault(entity_id, set()).add(str(uid))
    return held


def _is_older(item: dict[str, Any], older: Mapping[str, bool]) -> bool:
    """Whether *item* was there before our line (see :func:`resolve_tracked`)."""
    was_open = older.get(str(item.get("uid")))
    return was_open is not None and (was_open or not item_is_open(item))


def uids_reading(
    items: list[dict[str, Any]] | ItemIndex, summary: str
) -> dict[str, bool]:
    """The uids of all items that read as *summary*, and whether each one is open.

    Taken when Home Keeper adds a line with that text. The new line has no uid yet,
    and if it never shows, for example because someone renamed or deleted it first,
    the ticked-off line of the last time would read as a tick on it.
    """
    found = _index(items).by_text.get(_text_key(summary), ())
    return {str(item["uid"]): item_is_open(item) for item in found if item.get("uid")}


def find_open(
    items: list[dict[str, Any]] | ItemIndex,
    *,
    entity_id: str,
    summary: str,
    claimed: set[tuple[str, str]],
) -> dict[str, Any] | None:
    """An un-ticked item already reading *summary*, if the list has one.

    The text matches as :func:`same_text` says, so a line the list stored in
    another case is adopted, not added a second time.
    """
    found = _by_text(items, entity_id=entity_id, summary=summary, claimed=claimed)
    return found[0] if found and item_is_open(found[0]) else None


def added_stamp(entry: dict[str, Any], *, now: datetime) -> str:
    """The stamp to hold *entry* under, replacing one that cannot be trusted.

    Re-stamping rather than keeping whatever is there matters because the hold is
    open-ended until the stamp ages out: a value that is unparsable, or in the
    future because the clock jumped backwards before NTP corrected it, would never
    age out at all. That turns "hold, never duplicate" into "hold, never deliver" —
    a silent, permanent absence, which is the failure this whole path exists to
    avoid, only pointing the other way.
    """
    stamped = entry.get("added_at")
    try:
        # ``str`` because the store holds these entries as opaque JSON and hands
        # back whatever is in the document: a number, or a value some other write
        # left behind, must read as "cannot be trusted" rather than raise.
        if stamped and datetime.fromisoformat(str(stamped)) <= now:
            return str(stamped)
    except (TypeError, ValueError):
        pass
    return now.isoformat()


def add_unconfirmed(
    entry: dict[str, Any],
    *,
    now: datetime,
    grace: timedelta = UNCONFIRMED_GRACE,
) -> bool:
    """Whether the hold on an add we could not confirm has run out.

    "I cannot see it" is not proof the add failed, so the answer is normally no,
    and both unreadable cases answer no as well: a missing stamp starts the clock
    this pass, and an unparsable one is not evidence of anything. The safe
    direction is always the one that cannot duplicate.
    """
    stamped = entry.get("added_at")
    if not stamped:
        return False
    try:
        return now - datetime.fromisoformat(str(stamped)) > grace
    except (TypeError, ValueError):
        return False


def replaced_by_next(entry: dict[str, Any]) -> list[str]:
    """The ``REPLACES`` of the new line for a task whose line in *entry* is gone.

    A line that a person wrote is not ours to remove, so it is not in there.
    """
    earlier = [str(uid) for uid in entry.get(REPLACES, ())]
    if entry.get("uid") and not entry.get("adopted"):
        earlier.append(str(entry["uid"]))
    return earlier[-MAX_REPLACES:]


def lists_to_refresh(
    tracked: dict[str, dict[str, Any]], *, absent: dict[str, float], uptime: float
) -> set[str]:
    """The lists on which this pass can conclude that a line is gone.

    ``todo.get_items`` gives what the entity has in memory. Most lists ask their server
    only each 1 to 30 minutes, so 2 reads can be 1 old answer. The driver must get a new
    answer from these lists before it reads them, or leave them out of the pass.
    """
    return {
        str(tracked[key].get("entity_id") or "")
        for key, since in absent.items()
        if key in tracked and uptime - since >= ABSENT_GRACE.total_seconds()
    }


def completed_shown(
    items_by_entity: dict[str, list[dict[str, Any]]],
    *,
    since: dict[tuple[str, str], float],
    uptime: float,
) -> tuple[dict[tuple[str, str], float], set[str]]:
    """Since when each completed line shows, and the lists that keep such lines.

    A list that keeps them shows each check-off, so a missing line on it was removed. 1
    read is no proof: an entity can show its own change until its server hides the line.
    """
    shown = {
        (entity_id, item_identity(item)): since.get(
            (entity_id, item_identity(item)), uptime
        )
        for entity_id, items in items_by_entity.items()
        for item in items
        if not item_is_open(item)
    }
    keeps = {
        entity_id
        for (entity_id, _), first in shown.items()
        if uptime - first >= ABSENT_GRACE.total_seconds()
    }
    return shown, keeps


def absent_from(*, since: float | None, uptime: float, now: datetime) -> datetime:
    """The wall time of the first read without a line, for its completion.

    Worked out from the clock that never jumps. *now* can be corrected after the start
    of a device, so a stored wall time can be wrong by years.
    """
    away = timedelta(seconds=uptime - since) if since is not None else timedelta(0)
    return (now.astimezone(UTC) - away).astimezone(now.tzinfo)


def lines_gone(
    tracked: Mapping[str, dict[str, Any]],
    items_by_entity: Mapping[str, list[dict[str, Any]]],
) -> dict[str, int]:
    """How many entries of the other sync have a line that is not in this read, by list.

    1 list can hold lines of both syncs. A line that a person took off some time ago
    (``dismissed``) does not count, nor does a line that no pass saw yet (``added_at``).
    """
    gone: dict[str, int] = {}
    claimed: set[tuple[str, str]] = set()
    uids = uids_held(tracked)
    for key in sorted(tracked):
        entry = tracked[key]
        entity_id = str(entry.get("entity_id") or "")
        items = items_by_entity.get(entity_id)
        if items is None or entry.get("dismissed"):
            continue
        line = resolve_tracked(
            items,
            entity_id=entity_id,
            uid=entry.get("uid"),
            summary=str(entry.get("summary") or ""),
            claimed=claimed,
            older=entry.get("older"),
            taken=uids.get(entity_id, ()),
        )
        if line is not None:
            claimed.add((entity_id, item_identity(line)))
        elif not entry.get("added_at"):
            gone[entity_id] = gone.get(entity_id, 0) + 1
    return gone


def hold_absent(
    entry: dict[str, Any],
    *,
    since: float | None,
    uptime: float,
    now: datetime,
    empty: bool = False,
) -> tuple[dict[str, Any], float] | None:
    """What to keep for a tracked line that is not on its list in this read.

    The 1 rule of the profile sync for "absent". ``None`` means that the line is gone.
    Otherwise the line can still come back, so the planner keeps the entry, plans
    nothing for it, and gives the float back as *since* on the next pass.

    *since* is the *uptime* of the first read without the line, or ``None`` when the
    last read showed it. The read that ends the hold needs a new answer from the list
    (:func:`lists_to_refresh`). Both are seconds on a clock that never jumps: a device
    with no clock battery corrects its wall clock soon after the start, which is also
    when a list can be empty by mistake. They are not stored, so a restart starts the
    time again and can never make a line gone sooner.

    An entry with no uid points at a line that no pass saw yet, or at a list that gives
    no uids. The line can be late, so it counts as gone only when its add is old enough
    too (:func:`add_unconfirmed`). That is later on a list that is *empty*.
    """
    first = uptime if since is None else since
    gone = uptime - first >= ABSENT_GRACE.total_seconds()
    if entry.get("uid"):
        return None if gone else (dict(entry), first)
    grace = EMPTY_LIST_GRACE if empty else UNCONFIRMED_GRACE
    if gone and add_unconfirmed(entry, now=now, grace=grace):
        return None
    return {**entry, "added_at": added_stamp(entry, now=now)}, first
