"""When a task with Automatic skip is late enough to skip (#280).

A task on a fixed schedule can hold ``automatic_skip: {"at": "HH:MM"}``. Its limit is
the first time that the local clock shows ``at`` after the due time. At the limit, Home
Keeper skips the date, and the task waits for the next one.

The limit counts from the date on the schedule, so a snooze or a due-today does not
move it, and a moved date does. It is calculated on each call and never stored. So it
follows the clock through a daylight-saving change, and an edit of the time applies at
once.

Each function takes ``now`` in Home Assistant's zone. Dates compare as instants,
because 2 datetimes in the same zone compare by wall clock.

Pure: this module imports only the pure core.
"""

from __future__ import annotations

from datetime import datetime, time, timedelta
from typing import Any, NamedTuple

from . import due_cause, lifecycle, recurrence
from .const import REC_FIXED

AUTOMATIC_SKIP = "automatic_skip"
"""Task key: ``{"at": "HH:MM"}``. A task with no limit does not have the key."""

NOT_DONE_BY = "not_done_by"
"""Skip entry key: the limit that made Home Keeper skip the date."""

#: Each limit is less than this after its date: 1 day, and up to 1 hour more on the day
#: that the clock goes back. The walk in :func:`due_to_skip` can start this far back.
_LONGEST = timedelta(hours=26)


class LateSkip(NamedTuple):
    """A skip that is due now."""

    limit: datetime
    """The limit of the date that the task shows."""
    past: datetime
    """The schedule moves past this date. It is the last one whose limit has passed."""


def limit_after(date: datetime, at: str) -> datetime:
    """The first time after *date* that the clock in the zone of *date* shows *at*.

    A time in the hour that a spring change skips is 1 hour later, as it is for a
    schedule date. A time that an autumn change gives 2 times is the first of the 2.
    """
    hour, minute = (int(part) for part in at.split(":"))
    day = date.date()
    while True:
        found = datetime.combine(day, time(hour, minute), tzinfo=date.tzinfo)
        if found.timestamp() > date.timestamp():
            return found
        day += timedelta(days=1)


def shown_date(task: dict[str, Any], *, now: datetime) -> datetime | None:
    """The date on the schedule that *task* is due for.

    A snooze or a due-today keeps that date in ``deferred_from``. A date with no such
    record stands for itself.
    """
    due = recurrence.local_date_of(task.get("next_due"), now)
    if due is None:
        return None
    chosen = due_cause.cause_of(task) == due_cause.CAUSE_CHOSEN
    if not chosen and recurrence.is_task_occurrence(task, due):
        return due
    deferred = recurrence.local_date_of(task.get(recurrence.DEFERRED_FROM), now)
    if deferred is not None and recurrence.is_task_occurrence(task, deferred):
        return deferred
    return due


def limit_of(task: dict[str, Any], *, now: datetime) -> datetime | None:
    """When Home Keeper skips the date that *task* shows, or ``None`` for never."""
    setting = task.get(AUTOMATIC_SKIP)
    if (
        not setting
        or task.get("recurrence_type") != REC_FIXED
        or not task.get("enabled", True)
        or lifecycle.is_completion_blocked(task)
    ):
        return None
    shown = shown_date(task, now=now)
    return None if shown is None else limit_after(shown, setting["at"])


def log_record(entry: dict[str, Any]) -> dict[str, str]:
    """The limit that a skip *entry* keeps, or ``{}`` if it has no valid one.

    An import reads the entry from a file, so the value is checked as each date is.
    """
    by = entry.get(NOT_DONE_BY)
    try:
        limit = datetime.fromisoformat(by) if isinstance(by, str) else None
    except ValueError:
        limit = None
    if limit is None or limit.tzinfo is None or not recurrence.in_window(limit):
        return {}
    return {NOT_DONE_BY: limit.isoformat()}


def due_to_skip(task: dict[str, Any], *, now: datetime) -> LateSkip | None:
    """The skip that *task* needs at *now*, or ``None``.

    After a long stop, 1 skip moves the schedule past each date whose limit has passed.
    A later date that is due but still inside its limit stays open.
    """
    limit = limit_of(task, now=now)
    if limit is None or limit.timestamp() > now.timestamp():
        return None
    shown = shown_date(task, now=now)
    assert shown is not None
    at = task[AUTOMATIC_SKIP]["at"]
    # Each date up to here is past its limit, so the walk does not visit them.
    past = max(shown, now - _LONGEST, key=datetime.timestamp)
    try:
        while True:
            date = recurrence.next_date(task, after=past)
            if limit_after(date, at).timestamp() > now.timestamp():
                return LateSkip(limit, past)
            past = date
    except ValueError:
        # A rule with no later date. Validation refuses it, so only a store that was
        # changed by hand has one.
        return None
