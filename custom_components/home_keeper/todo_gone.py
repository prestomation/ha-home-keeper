"""What it means when lines are gone from a to-do list. Pure: no Home Assistant.

Both syncs use this (``todo_list.py`` for the tasks, ``shopping.py`` for the buy tasks),
because 1 list can hold lines of both, and the rule counts the lines of the list.

A list such as Todoist drops a completed item, so a line that is gone is how a
check-off reaches Home Keeper at all. But a list that is empty by mistake looks the
same. An outage can last for hours, so no wait is long enough.

So Home Keeper asks the user when 2 or more lines are gone and nothing proves that the
list gave a real answer. The proof is an item that the list showed in the last read
before the line went, and in each read since. An item that is newer proves nothing: a
list that lost its items can still take new ones. After a restart no such read is known,
so there is no proof.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol

from .todo_items import (
    absent_from,
    hold_absent,
    item_identity,
    resolve_tracked,
    uids_held,
)

__all__ = [
    "GONE_AT",
    "NOT_ADDED",
    "GoneLines",
    "Missing",
    "completed_since",
    "gone_since",
    "lines_gone",
]

# The key of an entry that waits for the answer of the user: when its line went.
GONE_AT = "gone_at"

# The key of an entry whose add failed. It has no line. It stays only for its
# ``todo_items.REPLACES``, until the next pass adds the task.
NOT_ADDED = "not_added"


@dataclass(frozen=True)
class Missing:
    """A line that is not in this read, and whose task a check-off can complete.

    *gone_at* marks the entry for the question to the user. The mark is set in the first
    read and is stored, so that a restart, or a person who completes 1 of the tasks in
    Home Keeper, does not turn 2 missing lines into 1. A marked line never completes its
    task with no answer, also when other lines come back. The mark stays until the line
    is back or the entry goes, because an option can go off and on again.
    """

    key: str
    task_id: str
    entry: dict[str, Any]
    gone_at: str | None


class _Plan(Protocol):
    """The part of the plan of each sync that :class:`GoneLines` fills."""

    @property
    def tracked(self) -> dict[str, dict[str, Any]]: ...
    @property
    def absent(self) -> dict[str, float]: ...
    @property
    def shown(self) -> dict[str, set[str]]: ...
    @property
    def read(self) -> dict[str, set[str]]: ...
    @property
    def ask(self) -> set[str]: ...


class GoneLines:
    """The lines that are gone from the lists in 1 pass of 1 sync.

    *shown*, *read* and *absent* are those of the last plan, and *uptime* is the clock
    of *absent*. *others* are the lines of the other sync that are gone from each list
    (:func:`lines_gone`).
    """

    def __init__(
        self,
        plan: _Plan,
        items_by_entity: Mapping[str, list[dict[str, Any]]],
        *,
        shown: Mapping[str, set[str]] | None,
        read: Mapping[str, set[str]] | None,
        absent: Mapping[str, float],
        others: Mapping[str, list[dict[str, Any]]] | None,
        uptime: float,
        now: datetime,
    ) -> None:
        self._plan = plan
        self._shown = shown or {}
        # What each list showed before this pass. A list that cannot be read keeps it.
        self._before = dict(read or {})
        self._absent = absent
        self._others = others or {}
        self._uptime = uptime
        self._now = now
        # How many lines are gone from each list, also those that complete nothing.
        self._count: Counter[str] = Counter()
        self._missing: dict[str, list[Missing]] = {}
        plan.read.update(self._before)
        plan.read.update(
            (entity_id, {item_identity(item) for item in found})
            for entity_id, found in items_by_entity.items()
        )

    def unread(self, key: str) -> None:
        """The list of this entry cannot be read, so its proof stays as it was."""
        if key in self._shown:
            self._plan.shown[key] = self._shown[key]

    def is_gone(self, key: str, entity_id: str) -> None:
        """Count a line that is not in this read, and keep its proof.

        Also for a line that means nothing now: an option can go off and on again.
        """
        self._count[entity_id] += 1
        first = self._shown.get(key, self._before.get(entity_id, set()))
        self._plan.shown[key] = self._plan.read[entity_id] & first

    def can_be_done(self, entity_id: str, line: Missing) -> None:
        """Let :meth:`settle` decide about this line."""
        self._missing.setdefault(entity_id, []).append(line)

    def settle(self) -> list[tuple[Missing, datetime]]:
        """The lines that a person checked off, and when each one went.

        Each other line stays in the plan, and ``ask`` gets those for the user.
        """
        done = []
        for entity_id, lines in self._missing.items():
            others = self._others.get(entity_id, [])
            # If 1 line has no proof or waits for an answer, nothing on this list is
            # proof: an item that came in the loss can be in the last read before
            # another one went.
            waits = (
                any(line.gone_at for line in lines)
                or any(GONE_AT in entry for entry in others)
                or (
                    self._count[entity_id] + len(others) > 1
                    and any(not self._plan.shown[line.key] for line in lines)
                )
            )
            for line in lines:
                since = self._absent.get(line.key)
                kept = hold_absent(
                    line.entry, since=since, uptime=self._uptime, now=self._now
                )
                went = absent_from(since=since, uptime=self._uptime, now=self._now)
                # A mark stays, also when other lines come back: that is no proof that
                # a person ticked this one.
                if waits:
                    self._plan.tracked[line.key] = {
                        **line.entry,
                        GONE_AT: line.gone_at or went.isoformat(),
                    }
                    self._plan.absent[line.key] = (
                        self._uptime if since is None else since
                    )
                    if kept is None:
                        self._plan.ask.add(line.key)
                elif kept is None:
                    done.append((line, went))
                else:
                    self._plan.tracked[line.key], self._plan.absent[line.key] = kept
        return done


def lines_gone(
    tracked: Mapping[str, dict[str, Any]],
    items_by_entity: Mapping[str, list[dict[str, Any]]],
) -> dict[str, list[dict[str, Any]]]:
    """The entries of the other sync whose lines are not in this read, by list.

    An entry with no line counts for nothing: its add failed, no pass saw its line yet
    (``added_at``), or a person took the line off some time ago (``dismissed``).
    """
    gone: dict[str, list[dict[str, Any]]] = {}
    claimed: set[tuple[str, str]] = set()
    uids = uids_held(tracked)
    for key in sorted(tracked):
        entry = tracked[key]
        entity_id = str(entry.get("entity_id") or "")
        items = items_by_entity.get(entity_id)
        if items is None or entry.get(NOT_ADDED) or entry.get("dismissed"):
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
            gone.setdefault(entity_id, []).append(entry)
    return gone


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
