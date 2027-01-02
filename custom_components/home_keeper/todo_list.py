"""Pure planning for to-do list sync — profile-filtered tasks on external to-do lists.

A *to-do list sync* keeps an existing Home Assistant to-do list (a ``todo.*`` entity —
a Todoist project, Google Tasks, a local family list) in step with the Home Keeper
tasks a profile selects, so chores show up where the household already looks. The
sync is two-way: completing the task in Home Keeper ticks the item off, and
ticking the item off completes the task.

**A sync is a profile.** There is no separate sync record: a profile carries a
``sync`` block (``profiles.normalize_sync``) naming the one list it syncs onto,
and clearing that ``entity_id`` is both the off switch and the delete. One list per
profile, at most — a household that wants two lists writes two profiles, which it
needed anyway to say what goes on each. So every sync has a real filter behind it
and none can name a profile that is gone.

Like ``shopping.py`` this module imports nothing from Home Assistant: it is a pure
transformation over plain dicts, so every branch of the state machine is
unit-testable without an HA runtime (see ``tests/unit/test_todo_list.py``).
``todo_list_sync.py`` is the Home-Assistant-aware half that reads the lists,
executes the plan, and feeds tick-offs back into the store.

The rules that shape a plan:

* **A list carries what its profile surfaces right now.** The profile's ``status``
  is also the sync's timing — ``overdue`` puts a task on the list when it falls
  due, ``due_soon`` three days ahead, ``all`` as soon as it is scheduled. A task
  that stops matching (completed, rescheduled, disabled, filtered out) has its
  open item removed. Auto-buy reminders are skipped whatever the profile says:
  the shopping-list sync owns them, and two syncs would fight over one line.
* **A completion-blocked task is on the list, but a tick does not take.** A
  synced ``problem`` sensor and a declarative companion that clears on recover close
  only when their sensor recovers. They are on the list as a reminder of what to fix
  (#370), so the household sees the same tasks the Profile shows. A tick on such an item
  never completes the task: the entry is dropped and pass two puts a fresh open item
  back, the same result a refused ``require_tag_scan`` completion gets. The item goes
  away when the sensor recovers and the task completes or is removed.
* **A completed item is never touched.** Whoever ticked it off, the entry stays as
  their record. When the task recurs and falls due again, a *fresh* item is added
  alongside the old one — that is the history Todoist users expect.
* **A vanished item may mean "done".** Unlike the shopping-list sync, which leaves a
  deleted line deleted, a sync whose ``vanish_as_completed`` toggle is on treats
  a tracked open item that disappeared as completed — required for providers like
  Todoist whose ``todo`` entity drops completed items instead of reporting them.
  The completion is **uid-gated**: an entry that never captured a uid has no proof
  its add ever landed, so it is held (see below) and eventually re-added, never
  completed. With the toggle off (or two-way sync off) a vanished item is treated
  as deleted and recreated — the strict self-healing reading.
* **A write's own outcome outranks a later read of the list.** ``todo.add_item``
  answers with nothing, so a fresh entry carries no uid and is matched by summary on
  a later pass. Some lists do not make an added item readable straight away — Home
  Assistant's CalDAV entity refreshes its cached items in a fire-and-forget task,
  where ``local_todo`` and Todoist both await theirs — so "I cannot see it" is *not*
  proof the add failed. Reading it that way added the item a second time, and the
  duplicate was permanent: the bookkeeping points at one copy, so every later edit
  moved only that one and deleting the task orphaned the other. An unconfirmed entry
  is therefore **held** rather than re-added, for :data:`UNCONFIRMED_GRACE` — long
  enough to clear the slowest provider's visibility lag, after which a genuinely lost
  add is repaired rather than leaving the task with no item for good.
* **Two-way is per profile.** With ``two_way`` off the inbound direction is inert:
  ticks and vanishes never complete tasks; a ticked item freezes its bookkeeping
  entry so the sync does not argue with the user by re-adding the task.
* **A due date moved on the list moves the task (#398).** With two-way sync on, an
  item with a uid whose date reads as neither the date we last wrote nor the date we
  write now was rescheduled by someone on the list. The task is snoozed to that date
  rather than having its old date written back over the user's. A cleared date, a
  date that will not parse, and any edit on a one-way sync are overwritten as before.

Bookkeeping (persisted by the store, silently) is a flat map
``sync_key(profile_id, task_id) -> entry`` with entries shaped
``{"entity_id", "uid", "summary", "due", "last_completed", "added_at"}``.
``added_at`` stamps when an item was added but not yet seen on the list, and is
dropped the moment one is resolved; it is what bounds the hold described above.
``older`` goes with it: the uids of the lines that read the same when we added ours,
each with whether it was open then.
``summary`` is the title Home Keeper last wrote. When an item with a uid reads
differently, someone renamed it on the list: the entry then holds the item's own title
and ``user_named: True``, and the sync stops renaming that item.
``last_completed``
snapshots the task's own ``last_completed`` at bind time; a live value strictly
newer means "completed inside Home Keeper since it was synced", while an undone
completion moves the value backwards and therefore reads as plain content drift.
``due`` snapshots the date we last wrote, so :func:`needs_pass` can spot a
rescheduled task without reading a single list — the content *diff* still
compares against the live item, because the list is what the household sees.
Per-profile keying lets two profiles hold the same task on two lists.

Content is capability-gated *here*, not in the driver: the driver passes each
entity's supported extras (:data:`CAP_DUE_DATE`, :data:`CAP_DESCRIPTION`), and the
planner neither emits nor diffs a field the list cannot hold — otherwise a list
without due dates would be told to update the same item forever.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import Any

from . import profiles
from .notifications import is_completion_blocked
from .reconcile import buy_source
from .todo_items import (
    ABSENT_GRACE,
    CAP_DESCRIPTION,
    CAP_DUE_DATE,
    REPLACES,
    STATUS_COMPLETED,
    STATUS_NEEDS_ACTION,
    UNCONFIRMED_GRACE,
    ItemIndex,
    absent_from,
    find_open,
    hold_absent,
    item_identity,
    item_is_open,
    order_key,
    replaced_by_next,
    resolve_tracked,
    same_text,
    uids_held,
    uids_reading,
)
from .todo_items import add_unconfirmed as _add_unconfirmed
from .transitions import DUE_SOON_WINDOW

__all__ = [
    "ABSENT_GRACE",
    "CAP_DESCRIPTION",
    "CAP_DUE_DATE",
    "GONE_AT",
    "STATUS_COMPLETED",
    "STATUS_NEEDS_ACTION",
    "UNCONFIRMED_GRACE",
    "AddOp",
    "CompleteOp",
    "RemoveOp",
    "RescheduleOp",
    "TodoListPlan",
    "UpdateOp",
    "completed_since",
    "desired_by_sync",
    "gone_since",
    "lists_to_read",
    "needs_pass",
    "plan_sync",
    "reschedule_until",
    "sync_key",
]


# Separator joining a profile id to a task id in a bookkeeping key. Either half can
# hold a ``:`` of its own: an imported task id can be a ``urn:uuid:`` form, and a
# profile id from a set_options call is kept as sent. See split_sync_key.
_KEY_SEP = ":"

# The key of an entry that waits for the answer of the user: when its line went.
GONE_AT = "gone_at"

# The key of an entry whose add failed. It has no line. It stays only for its
# ``REPLACES``, until the next pass adds the task.
NOT_ADDED = "not_added"


def split_sync_key(key: str, profile_ids: Iterable[str]) -> tuple[str, str]:
    """Split a bookkeeping key into ``(profile_id, task_id)``.

    The key starts with the id of a profile that still exists, if one matches.
    The longest such id wins. A profile id with a ``:`` then splits correctly, and
    the key no longer reads as the key of a deleted profile on each pass (B19-2).
    A key that no profile matches splits at its first ``:``.
    """
    matches = [pid for pid in profile_ids if key.startswith(f"{pid}{_KEY_SEP}")]
    if matches:
        profile_id = max(matches, key=len)
        return profile_id, key[len(profile_id) + len(_KEY_SEP) :]
    profile_id, _, task_id = key.partition(_KEY_SEP)
    return profile_id, task_id


def sync_key(profile_id: str, task_id: str) -> str:
    """The bookkeeping key for one task's item on one profile's list."""
    return f"{profile_id}{_KEY_SEP}{task_id}"


def _target(profile: dict[str, Any]) -> str:
    """The list *profile* syncs to — ``""`` when its sync is switched off."""
    return str(profile["sync"]["entity_id"])


@dataclass(frozen=True)
class AddOp:
    """Put a new item on *entity_id* for the task tracked as *key*.

    ``due`` and ``description`` are ``None`` when the list does not support them
    (or there is nothing to say); the driver omits absent fields from the call.
    """

    key: str
    entity_id: str
    summary: str
    due: str | None = None
    description: str | None = None


@dataclass(frozen=True)
class UpdateOp:
    """Tick *item* off, rename it, or move its due date/description.

    ``None`` means "leave that field alone"; an empty-string ``description``
    clears one the task no longer carries.
    """

    key: str
    entity_id: str
    item: str
    status: str | None = None
    rename: str | None = None
    due: str | None = None
    description: str | None = None


@dataclass(frozen=True)
class RemoveOp:
    """Take *item* off *entity_id* — its task is no longer synced there."""

    key: str
    entity_id: str
    item: str


@dataclass(frozen=True)
class CompleteOp:
    """Complete a Home Keeper task because its item was ticked off (or vanished).

    *at* is the time of the first read without the item, or ``None`` for now.
    """

    key: str
    task_id: str
    at: datetime | None = None


@dataclass(frozen=True)
class RescheduleOp:
    """Move a task's ``next_due`` to *due* because its item's date was changed."""

    key: str
    task_id: str
    due: str


@dataclass(frozen=True)
class TodoListPlan:
    """Everything one sync pass wants done.

    ``absent`` says since when each held line is off its list. The next pass needs it
    (see ``todo_items.hold_absent``). ``shown`` is the proof of :class:`_Missing`
    for each missing line, and ``read`` is what each list showed in its last good read.
    The next pass needs them too. ``ask`` holds the keys of the marked
    entries that were away for the whole time, so the driver must ask the user. ``left``
    holds those on a list that nobody can read and that their profile does not use: no
    answer can do something there, so the driver asks nothing about them.

    ``tracked`` is the bookkeeping map as it will read **once every operation has
    succeeded**. Each op carries the ``key`` it belongs to so the driver can put
    an entry back when its call fails: a remove that did not happen must stay
    tracked, or the item it left behind is orphaned on the list forever. Failure
    is therefore always "try again next pass", never a compensating write.
    """

    add: list[AddOp] = field(default_factory=list)
    update: list[UpdateOp] = field(default_factory=list)
    remove: list[RemoveOp] = field(default_factory=list)
    complete: list[CompleteOp] = field(default_factory=list)
    reschedule: list[RescheduleOp] = field(default_factory=list)
    tracked: dict[str, dict[str, Any]] = field(default_factory=dict)
    absent: dict[str, float] = field(default_factory=dict)
    shown: dict[str, set[str]] = field(default_factory=dict)
    read: dict[str, set[str]] = field(default_factory=dict)
    ask: set[str] = field(default_factory=set)
    left: set[str] = field(default_factory=set)


def completed_since(snapshot: str | None, last_completed: str | None) -> bool:
    """Whether *last_completed* records a completion made since *snapshot* was taken.

    The two are compared as instants rather than as text: the same moment can be
    written several ways (a ``Z`` suffix, a different offset, a trailing
    microsecond), and ordering the strings would read a change of spelling as a
    completion. A missing snapshot is older than any completion — that is a task
    bound to a sync before it had ever been done.

    Undoing a completion moves ``last_completed`` backwards, or clears it
    entirely, and that is deliberately *not* a completion: the item stays open
    and the task simply reads as content drift on the next pass. Anything
    unparsable answers "no" for the same reason — inventing a completion ticks
    off an item nobody finished, while missing one costs only an update.
    """
    if last_completed is None:
        return False
    try:
        current = datetime.fromisoformat(last_completed)
        if not snapshot:
            return True
        return current > datetime.fromisoformat(snapshot)
    except (TypeError, ValueError):
        return False


def _as_date(value: str) -> str | None:
    """*value* as an ISO date when it is one, else ``None``."""
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError:
        return None


def _live_date(value: Any, *, now: datetime) -> str:
    """The date a list item is due, read in *now*'s zone.

    A list can give the due date as a datetime. One with a zone, often UTC, is
    converted to *now*'s zone first, the zone :func:`desired_by_sync` writes the
    date in, or a UTC list reads as a move of 1 day. A date, a datetime with no
    zone, and a midnight keep their own date: a list can store the date we wrote
    as midnight in UTC, and read in a zone west of UTC that midnight is the day
    before. Each pass would then move the task 1 day back.
    """
    text = str(value or "")
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return text[:10]
    if parsed.tzinfo is not None and parsed.time() != time.min:
        return parsed.astimezone(now.tzinfo).date().isoformat()
    return text[:10]


def reschedule_until(next_due: str, day: str, *, now: datetime) -> datetime:
    """The instant a task moved to *day* on a list is next due.

    A list holds a date only, so the task keeps the local time of day it already
    had. The date is read in *now*'s zone, the zone :func:`desired_by_sync` wrote it
    in. With a named zone the new date gets its own offset when a DST change falls
    between the two dates.
    """
    current = datetime.fromisoformat(next_due).astimezone(now.tzinfo)
    return datetime.combine(date.fromisoformat(day), current.time(), tzinfo=now.tzinfo)


def desired_by_sync(
    synced: list[dict[str, Any]],
    tasks: list[dict[str, Any]],
    *,
    now: datetime,
    window: timedelta = DUE_SOON_WINDOW,
) -> dict[str, dict[str, dict[str, Any]]]:
    """What every sync wants on its list: ``profile_id -> task_id -> want``.

    *synced* are the profiles themselves, each carrying the ``sync`` block that
    says which list it syncs onto; one with no list is switched off and is
    skipped, so the result names exactly the profiles that are syncing.

    *tasks* arrive **already enriched**: the driver resolves each task's
    effective labels, area and device (the ones it inherits from its device or
    area) before calling, so the profile matcher here selects exactly the tasks
    the panel and the card show for that same profile.

    Auto-buy reminders are skipped whatever a profile says: the shopping-list
    sync owns those, and two syncs fighting over one line helps nobody. A
    completion-blocked task is wanted like any other, with ``blocked`` set so
    :func:`plan_sync` knows a tick on its item must not complete it. A
    nameless task is skipped too — an empty summary is not something a to-do list
    can hold. The ``due`` a want carries is date-only, because that is the
    granularity a to-do list works in and a time would leave the item drifting.
    """
    wanted: dict[str, dict[str, dict[str, Any]]] = {}
    for profile in synced:
        if not _target(profile):
            continue
        filt = profiles.normalize_filter(profile.get("filter"))
        wants: dict[str, dict[str, Any]] = {}
        for task in tasks:
            if not profiles.matches_filter(task, filt, now=now, window=window):
                continue
            if buy_source(task) is not None:
                continue
            name = str(task.get("name") or "").strip()
            if not name:
                continue
            # A use task has no date, which a want carries as "". The date is taken
            # in Home Assistant's own zone, as the native to-do list takes it
            # (#250): the panel stores a one-off due or a snooze in UTC, and its
            # date in UTC can be a day away from the local one (X04-1).
            due = ""
            if task.get("next_due") is not None:
                due = (
                    datetime.fromisoformat(task["next_due"])
                    .astimezone(now.tzinfo)
                    .date()
                    .isoformat()
                )
            wants[str(task["id"])] = {
                "task_id": str(task["id"]),
                "name": name,
                "due": due,
                "notes": str(task.get("notes") or ""),
                "last_completed": task.get("last_completed"),
                "blocked": is_completion_blocked(task),
            }
        wanted[str(profile["id"])] = wants
    return wanted


def _entry(
    entity_id: str,
    item_uid: Any,
    want: dict[str, Any],
    *,
    added_at: str | None = None,
) -> dict[str, Any]:
    """The bookkeeping entry binding *want* to the item now holding it.

    *added_at* is set only where we have added an item we have not seen back yet, so
    resolving one against the live list clears it by simply not passing it on.
    """
    return {
        "entity_id": entity_id,
        "uid": item_uid,
        "summary": str(want["name"]),
        "due": str(want["due"]),
        "last_completed": want["last_completed"],
        "added_at": added_at,
    }


@dataclass(frozen=True)
class _Missing:
    """A tracked line that is not in this read, and that a person can have ticked off.

    Providers that hide a completed item report nothing else, so for a sync that opted
    in this is how a tick reaches Home Keeper at all. But a list that is empty by
    mistake looks the same. An outage can last for hours, so no wait is long enough.

    So Home Keeper asks the user when 2 or more lines are gone and nothing proves that
    the list gave a real answer. The proof is an item that the list showed in the last
    read before the line went, and in each read since. An item that is newer proves
    nothing: a list that lost its items can still take new ones. After a restart no such
    read is known, so there is no proof.

    *gone_at* marks the entry for that question. The mark is set in the first read and
    is stored, so that a restart, or a person who completes 1 of the tasks in Home
    Keeper, does not turn 2 missing lines into 1. A marked line never completes its task
    with no answer, also when other lines come back. The mark stays until the line is
    back or the entry goes, because an option can go off and on again.
    """

    key: str
    task_id: str
    entry: dict[str, Any]
    gone_at: str | None


def _means_done(
    entry: dict[str, Any], profile: dict[str, Any], want: dict[str, Any] | None
) -> bool:
    """Whether a check-off is a possible reason for a missing line of *entry*."""
    sync = profile["sync"]
    return bool(
        want is not None
        # A person who leaves a broken list for another one did not complete the tasks
        # on it.
        and entry.get("entity_id") == _target(profile)
        # An entry that never captured a uid has no proof that its add ever landed.
        and entry.get("uid")
        and sync["two_way"]
        and sync["vanish_as_completed"]
        and not want["blocked"]
        # Completed in Home Keeper already: the line going away is that completion, not
        # a second one.
        and not completed_since(entry.get("last_completed"), want["last_completed"])
    )


def gone_since(entry: dict[str, Any], *, now: datetime) -> datetime:
    """When the line of a marked entry went, for the completion of its task.

    The clock can have been wrong at that time, so a moment that cannot be right is now.
    """
    try:
        moment = datetime.fromisoformat(str(entry.get(GONE_AT)))
        possible = moment <= now and completed_since(
            entry.get("last_completed"), moment.isoformat()
        )
    except (TypeError, ValueError):
        return now
    return moment if possible else now


def plan_sync(
    *,
    synced: list[dict[str, Any]],
    tracked: dict[str, dict[str, Any]],
    desired: dict[str, dict[str, dict[str, Any]]],
    items_by_entity: dict[str, list[dict[str, Any]]],
    capabilities: dict[str, frozenset[str]],
    now: datetime,
    uptime: float,
    absent: dict[str, float],
    gone: frozenset[str] = frozenset(),
    shown: Mapping[str, set[str]] | None = None,
    read: Mapping[str, set[str]] | None = None,
    keeps_completed: Collection[str] = (),
    answers: Mapping[str, bool] | None = None,
    also_gone: Mapping[str, int] | None = None,
) -> TodoListPlan:
    """Decide what every sync wants done this pass.

    *synced* are the profiles, *tracked* is what we wrote last time, *desired*
    is :func:`desired_by_sync` over the current tasks, *items_by_entity* holds
    the live contents of every list we could read, and *capabilities* says which
    optional fields each list can actually hold.

    A list absent from *items_by_entity* could not be read — it is unavailable,
    or the integration behind it is not loaded — so nothing is planned for it and
    its bookkeeping is carried forward untouched. An unreadable list is not an
    empty one, and that distinction is what stops a broken to-do integration from
    quietly deleting a sync's memory of what it put there.

    *absent* is ``absent`` of the last plan, and *uptime* is the clock that it uses. A
    line that is not on its list is held until ``todo_items.hold_absent`` says that it
    is gone. Until then this pass does not complete its task, add it again or forget
    it. A list that could not be read drops out of ``absent``, so the time starts again.

    *gone* names the lists that do not exist at all any more: no state and no
    entity registry entry (the entity was renamed, or its integration removed). An
    entry on such a list that no profile syncs to now is dropped, because its line
    went with the list. Carrying it forward would keep its key taken for good, so
    the task would never reach the list the profile now points at (B10-2).

    *shown* and *read* are those of the last plan. *keeps_completed* names the lists
    that show completed lines, so a missing line there never completes a task. *answers*
    says, for each key that the question of the user showed, if they completed the task.
    *also_gone* is how many lines of buy tasks are gone from each list.

    A task completes at most once per pass, however many profiles hold it: two
    ticks in one snapshot are one household telling Home Keeper one thing (B10-3).

    A profile that was deleted, or whose list was cleared, does get its items
    taken back off: with the sync living inside the profile those are the same
    gesture, and either way nothing would keep those lines in step again.

    The claim set and the settled set span the **whole** plan rather than one
    profile, because two profiles can point at one list: without that, both would
    resolve to the same line and each would undo the other's work.
    """
    plan = TodoListPlan()
    # What each list showed before this pass. A list that cannot be read keeps it.
    before = dict(read or {})
    plan.read.update(before)
    plan.read.update(
        (entity_id, {item_identity(item) for item in found})
        for entity_id, found in items_by_entity.items()
    )
    by_id = {str(profile["id"]): profile for profile in synced}
    # Item identities already spoken for this pass, so two tasks that read the
    # same — or two syncs on one list — can never fight over one line.
    claimed: set[tuple[str, str]] = set()
    # Each list by uid and by text, built once: a lookup per entry would scan the
    # whole list, and a pass would cost the square of its length on the event loop.
    indexes = {
        entity_id: ItemIndex(live) for entity_id, live in items_by_entity.items()
    }
    uids = uids_held(tracked)
    # Keys pass one has finished with, which pass two must not put back on the
    # list. Only inbound completions land here: the household ticked the item off
    # and a second copy would undo exactly what they just did.
    settled: set[str] = set()
    # Tasks this pass already completes, so a second profile's tick adds nothing.
    completing: set[str] = set()
    # Tasks this pass already reschedules: one date per task, the first one read.
    rescheduling: set[str] = set()

    # The earlier lines of each task that gets a new line in this pass.
    replaces: dict[str, list[str]] = {}

    def held(key: str, entry: dict[str, Any], *, target: str = "") -> bool:
        kept = hold_absent(
            entry,
            since=absent.get(key),
            uptime=uptime,
            now=now,
            # A task that waits for an old list does not reach the new one.
            empty=entry["entity_id"] == target and not items_by_entity[target],
        )
        if kept is None:
            replaces[key] = replaced_by_next(entry)
            return False
        plan.tracked[key], plan.absent[key] = kept
        return True

    def complete(key: str, task_id: str, at: datetime | None = None) -> None:
        settled.add(key)
        if task_id not in completing:
            completing.add(task_id)
            plan.complete.append(CompleteOp(key, task_id, at))

    def prove(key: str, entity_id: str) -> None:
        # Also for a line that means nothing now: an option can go off and on again.
        first = (shown or {}).get(key, before.get(entity_id, set()))
        plan.shown[key] = plan.read[entity_id] & first

    missing: dict[str, list[_Missing]] = {}
    # How many lines are gone from each list, also those that complete nothing.
    gone_lines: Counter[str] = Counter(also_gone)

    for key in sorted(tracked):
        marked = tracked[key]
        entry = {name: value for name, value in marked.items() if name != GONE_AT}
        profile_id, task_id = split_sync_key(key, by_id)
        entity_id = str(entry.get("entity_id") or "")
        summary = str(entry.get("summary") or "")
        profile = by_id.get(profile_id)
        items = indexes.get(entity_id)
        if entry.get(REPLACES):
            replaces[key] = entry[REPLACES]
        if items is None and shown and key in shown:
            plan.shown[key] = shown[key]
        if entry.get(NOT_ADDED) and items is not None:
            # The add failed, so there is no line to find. A task that is still wanted
            # is added below.
            continue

        if profile is None or not _target(profile):
            # The profile was deleted, or its list was cleared. Turning a sync
            # off clears what it wrote — leaving the chores behind would strand
            # them somewhere nothing updates them any more.
            if items is None:
                if entity_id not in gone:
                    plan.tracked[key] = dict(marked)
                    plan.left.add(key)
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
                gone_lines[entity_id] += 1
                prove(key, entity_id)
                held(key, marked)
                continue
            claimed.add((entity_id, item_identity(item)))
            if item_is_open(item) and not entry.get("adopted"):
                plan.remove.append(RemoveOp(key, entity_id, item_identity(item)))
            continue

        target = _target(profile)
        # A profile still syncing is always in *desired* — it is its own filter,
        # so there is nothing left for it to fail to resolve.
        want = desired[profile_id].get(task_id)
        done = entity_id not in keeps_completed and _means_done(entry, profile, want)
        if items is None:
            if entity_id == target or entity_id not in gone:
                plan.tracked[key] = dict(marked)
                if entity_id != target:
                    plan.left.add(key)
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
            # Not in this read. That is no proof that the line is gone, or that an
            # add failed, so the entry is held **verbatim**: for an entry with no uid
            # the summary is the handle, and it has to keep saying what we wrote.
            gone_lines[entity_id] += 1
            prove(key, entity_id)
            answer = (answers or {}).get(key) if GONE_AT in marked else None
            if done and answer is not None:
                # The entry goes, so a task that stays due gets a new line.
                if answer:
                    complete(key, task_id, gone_since(marked, now=now))
                else:
                    replaces[key] = replaced_by_next(entry)
            elif done:
                missing.setdefault(entity_id, []).append(
                    _Missing(key, task_id, entry, marked.get(GONE_AT))
                )
            else:
                held(key, marked, target=target)
            continue

        identity = item_identity(item)
        claimed.add((entity_id, identity))
        for uid in entry.get(REPLACES, ()):
            # An earlier line came back, and the task has a new one.
            for old in items.by_uid.get(uid, ()):
                if item_is_open(old) and same_text(str(old["summary"]), summary):
                    claimed.add((entity_id, uid))
                    plan.remove.append(RemoveOp(key, entity_id, uid))

        if not item_is_open(item):
            # Ticked off on the list. If Home Keeper has not recorded that
            # completion itself, the tick is the household telling it so.
            if want is not None and not completed_since(
                entry.get("last_completed"), want["last_completed"]
            ):
                if entry.get("added_at") and not _add_unconfirmed(entry, now=now):
                    # An add we have not confirmed, resolving to a *ticked-off*
                    # line: on a list that keeps completed items this is the
                    # predecessor we ticked off ourselves last cycle, matched by
                    # summary because our new item is not readable yet. Reading it
                    # as the household's tick completes the task a second time and
                    # strands the new item for good. Wait for a list that can show
                    # it — an open item wins over a ticked one the moment it can.
                    plan.tracked[key] = dict(entry)
                    continue
                if profile["sync"]["two_way"]:
                    if want["blocked"]:
                        # Only the sensor recovering clears this task. Drop the
                        # entry so pass two puts a fresh open item back.
                        continue
                    complete(key, task_id)
                else:
                    # Inbound is inert, so the tick means nothing to Home Keeper —
                    # but freezing the entry keeps pass two from putting the chore
                    # straight back and arguing with whoever ticked it.
                    plan.tracked[key] = dict(entry)
            continue

        if entry.get("adopted"):
            # A line someone wrote before Home Keeper wanted it. A tick on it still
            # counts (above), but Home Keeper never removes, ticks off, renames or
            # rewrites it, and never reads its date as a move. When the task no
            # longer needs it, the entry is dropped and the line stays as written.
            if (
                entity_id == target
                and want is not None
                and not completed_since(
                    entry.get("last_completed"), want["last_completed"]
                )
            ):
                bound = _entry(entity_id, item.get("uid") or entry.get("uid"), want)
                bound["summary"] = summary
                bound["adopted"] = True
                if entry.get(REPLACES):
                    bound[REPLACES] = entry[REPLACES]
                plan.tracked[key] = bound
            else:
                settled.add(key)
            continue
        if want is None:
            plan.remove.append(RemoveOp(key, entity_id, identity))
            continue
        if completed_since(entry.get("last_completed"), want["last_completed"]):
            # Completed inside Home Keeper since we bound this item: tick it off
            # so the household sees it done rather than watching the line vanish.
            # The key is not settled — a recurring task that is due again gets a
            # *fresh* item in this same pass, alongside the one just ticked off,
            # which is the history a to-do list is for.
            plan.update.append(
                UpdateOp(key, entity_id, identity, status=STATUS_COMPLETED)
            )
            continue
        if entity_id != target:
            # The sync was pointed at a different list. Clear the old line;
            # pass two puts the chore on the new one.
            plan.remove.append(RemoveOp(key, entity_id, identity))
            continue

        caps = capabilities.get(entity_id, frozenset())
        name = str(want["name"])
        live = str(item.get("summary") or "")
        written = str(entry.get("summary") or "")
        # An item with a uid that reads as neither what we last wrote nor what we
        # write now was renamed by someone on the list. Their name wins: the title
        # is left alone from now on, while completion, the due date and the notes
        # still sync. A list that stores a title in another case or space did not
        # rename it (todo_items.same_text).
        user_named = bool(entry.get("user_named")) or (
            bool(item.get("uid"))
            and bool(written)
            and not same_text(live, written)
            and not same_text(live, name)
        )
        rename = name if not user_named and not same_text(live, name) else None
        due = None
        moved = None
        live_due = _live_date(item.get("due"), now=now)
        if CAP_DUE_DATE in caps and live_due != str(want["due"]):
            # A list that cannot hold a due date is never told one: comparing a
            # field it drops would rewrite the same item on every pass forever.
            # A date that reads as neither what we last wrote nor what we write now
            # was moved by someone on the list. On a two-way sync their date wins
            # and the task follows it, the same as a tick (#398). A task with no
            # date cannot move, so the date on its item is cleared.
            if (
                profile["sync"]["two_way"]
                and want["due"]
                and item.get("uid")
                and entry.get("due")
                and live_due != str(entry["due"])
                and task_id not in rescheduling
            ):
                moved = _as_date(live_due)
            if moved is None:
                due = str(want["due"])
            else:
                rescheduling.add(task_id)
                plan.reschedule.append(RescheduleOp(key, task_id, moved))
        notes = str(want["notes"])
        description = None
        if CAP_DESCRIPTION in caps and not same_text(
            str(item.get("description") or ""), notes
        ):
            # "" clears a description the task no longer carries. A list that
            # stores the notes trimmed holds them already.
            description = notes
        if rename is not None or due is not None or description is not None:
            plan.update.append(
                UpdateOp(
                    key,
                    entity_id,
                    identity,
                    rename=rename,
                    due=due,
                    description=description,
                )
            )
        bound = _entry(entity_id, item.get("uid") or entry.get("uid"), want)
        if moved is not None:
            # Once the task moves, the date we want is this one. Until then the
            # date on the list is the last one we agree on, so a reschedule that
            # fails is written back over on the next pass rather than tried again.
            bound["due"] = moved
        if entry.get("uid") not in (None, bound["uid"]):
            # Another line with the same text took the place of ours.
            bound[REPLACES] = replaced_by_next(entry)
        elif entry.get(REPLACES):
            bound[REPLACES] = entry[REPLACES]
        if user_named:
            bound["summary"] = live
            bound["user_named"] = True
        plan.tracked[key] = bound

    for entity_id, lines in missing.items():
        # If 1 line has no proof or waits for an answer, nothing on this list is proof:
        # an item that came in the loss can be in the last read before another one went.
        waits = any(line.gone_at for line in lines) or (
            gone_lines[entity_id] > 1
            and any(not plan.shown[line.key] for line in lines)
        )
        for line in lines:
            since = absent.get(line.key)
            kept = hold_absent(line.entry, since=since, uptime=uptime, now=now)
            went = absent_from(since=since, uptime=uptime, now=now)
            # A mark stays, also when other lines come back: that is no proof that a
            # person ticked this one.
            if waits:
                plan.tracked[line.key] = {
                    **line.entry,
                    GONE_AT: line.gone_at or went.isoformat(),
                }
                plan.absent[line.key] = uptime if since is None else since
                if kept is None:
                    plan.ask.add(line.key)
            elif kept is None:
                complete(line.key, line.task_id, went)
            else:
                plan.tracked[line.key], plan.absent[line.key] = kept

    for profile_id in sorted(desired):
        profile = by_id.get(profile_id)
        if profile is None:
            continue
        target = _target(profile)
        items = indexes.get(target)
        if items is None:
            continue
        caps = capabilities.get(target, frozenset())
        wants = desired[profile_id]
        # The soonest task first, as on the Home Keeper list: most lists show a new
        # item at the end. An item that is on the list keeps its position.
        for task_id in sorted(
            wants,
            key=lambda tid: order_key(
                wants[tid]["due"] or None, wants[tid]["name"], tid
            ),
        ):
            key = sync_key(profile_id, task_id)
            if key in plan.tracked or key in settled:
                continue
            want = wants[task_id]
            name = str(want["name"])
            earlier = replaces.get(key, [])
            if earlier and tracked[key]["entity_id"] != target:
                earlier = []  # a uid means nothing on another list
            existing = find_open(items, entity_id=target, summary=name, claimed=claimed)
            if existing is not None:
                # Adopt a matching line rather than stacking a duplicate on top
                # of it — someone may have written it themselves, or our own
                # bookkeeping may have been lost. It is marked ``adopted``, so
                # pass one never changes it.
                claimed.add((target, item_identity(existing)))
                adopted = _entry(target, existing.get("uid"), want)
                # An earlier line of ours that came back is ours again.
                others = [uid for uid in earlier if uid != existing.get("uid")]
                if len(others) == len(earlier):
                    adopted["adopted"] = True
                if others:
                    adopted[REPLACES] = others
                plan.tracked[key] = adopted
                continue
            notes = str(want["notes"])
            plan.add.append(
                AddOp(
                    key,
                    target,
                    name,
                    due=str(want["due"]) or None if CAP_DUE_DATE in caps else None,
                    description=notes if CAP_DESCRIPTION in caps and notes else None,
                )
            )
            # No uid: ``todo.add_item`` answers with nothing. The next pass binds
            # one by summary (see ``todo_items.resolve_tracked``), and until then
            # the summary is a perfectly good handle for
            # ``update_item``/``remove_item``. The stamp starts the hold that keeps
            # a list too slow to show the new item from earning a second one.
            fresh = _entry(target, None, want, added_at=now.isoformat())
            if older := uids_reading(items, name):
                fresh["older"] = older
            if earlier:
                fresh[REPLACES] = earlier
            plan.tracked[key] = fresh
    # A completion moves the date itself, so a move read in the same pass adds
    # nothing to it.
    plan.reschedule[:] = [op for op in plan.reschedule if op.task_id not in completing]
    return plan


def lists_to_read(
    tracked: dict[str, dict[str, Any]], synced: list[dict[str, Any]]
) -> list[str]:
    """Every to-do list a pass must snapshot: each sync's, plus any we hold.

    A tracked entry names the list its item is on, so switching a profile's target
    — even twice, even while Home Assistant was down — still leaves a trail back
    to whatever needs clearing.
    """
    entities = {_target(profile) for profile in synced}
    entities |= {str(entry.get("entity_id") or "") for entry in tracked.values()}
    entities.discard("")
    return sorted(entities)


def needs_pass(
    *,
    tracked: dict[str, dict[str, Any]],
    desired: dict[str, dict[str, dict[str, Any]]],
    synced: list[dict[str, Any]],
) -> bool:
    """Whether Home Keeper's own state has drifted from what it last synced.

    Reading a to-do list means a service call per list, and most of what pokes
    the syncs — a completion on an unrelated task, an options save that touched
    something else — changes nothing they care about. This answers "is there
    anything to do?" from the bookkeeping and the wanted map alone, so settled
    syncs cost nothing.

    It cannot see the household's side of the loop (an item ticked off on someone's
    phone is invisible here), so the surfaces that watch for *that* — the lists'
    own state changes, and the periodic sweep — ask for a full pass regardless.
    """
    by_id = {str(profile["id"]): profile for profile in synced}
    for key, entry in tracked.items():
        profile_id, task_id = split_sync_key(key, by_id)
        profile = by_id.get(profile_id)
        if profile is None or not _target(profile):
            return True
        want = desired[profile_id].get(task_id)
        if want is None or entry.get(NOT_ADDED):
            return True
        if str(entry.get("entity_id") or "") != _target(profile):
            return True
        named = entry.get("user_named") or entry.get("adopted")
        if not named and str(want["name"]) != str(entry.get("summary") or ""):
            return True
        if str(want["due"]) != str(entry.get("due") or ""):
            return True
        if completed_since(entry.get("last_completed"), want["last_completed"]):
            return True
    for profile_id, wants in desired.items():
        for task_id in wants:
            if sync_key(profile_id, task_id) not in tracked:
                return True
    return False
