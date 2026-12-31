"""The due date of a scheduled task after an edit of its schedule.

``next_due`` holds more than the schedule: a snooze, a due-today, a skip, a date that
was done early and a date that was missed. An edit must change only the schedule. So
these rules ask what the present date stands for under the old schedule, and then give
the date under the new one:

1. A date that the user chose (a snooze or a due-today) stays.
2. A fixed task that is overdue stays overdue, until Done or Skip.
3. A floating task counts the new interval from its last completion or skip. One that
   was never done keeps its date.
4. A fixed task moves to the next date of the new schedule, but not to a day that a
   completion or a skip dealt with already.

A new active season is stronger than rules 1 and 2: a date outside it does not stay.

A task from an older version does not say that its date was chosen (:mod:`due_cause`).
There, a date that the old schedule does not give is one that the user chose.

Pure: this module imports only the pure core.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from typing import Any

from . import due_cause, recurrence
from .const import REC_FLOATING

#: A walk over the dates of a schedule stops here. A daily task that was done early
#: each day for a year stays below it.
_MAX_WALK = 500


def after_edit(
    before: dict[str, Any],
    after: dict[str, Any],
    *,
    now: datetime,
    due_time: time | None = None,
) -> None:
    """Set ``next_due`` of *after*, a copy of *before* with an edited schedule.

    Both have the same type, fixed or floating.
    """
    shown = recurrence.local_date_of(before.get("next_due"), now)
    if shown is None:
        new = recurrence.compute_next_due(after, now=now, due_time=due_time)
    elif after.get("recurrence_type") == REC_FLOATING:
        if _floating_stays(before, shown, now) and _season_allows(before, after, shown):
            return
        new = _floating_date(after, shown, now=now, due_time=due_time)
    else:
        chosen = _is_chosen(before) or not recurrence.is_task_occurrence(before, shown)
        if (chosen or shown <= now) and _season_allows(before, after, shown):
            _rehome_shown(before, after, shown, now)
            return
        done = set() if chosen else _days_dealt_with(before, shown, now)
        new = _next_fixed(after, now, done)
    after["next_due"] = new.isoformat()


def _is_chosen(task: dict[str, Any]) -> bool:
    return due_cause.cause_of(task) == due_cause.CAUSE_CHOSEN


def _season_allows(
    before: dict[str, Any], after: dict[str, Any], shown: datetime
) -> bool:
    """Whether a date that stays is not outside a season that the edit changed."""
    season = after.get("active_season")
    return (
        not season
        or season == before.get("active_season")
        or recurrence.in_season(shown, season)
    )


# ── floating ─────────────────────────────────────────────────────────────────


def _last_decision(task: dict[str, Any], now: datetime) -> datetime | None:
    """The later one of the last completion and the last skip of *task*."""
    stamps = [task.get("last_completed")]
    stamps += [entry.get("ts") for entry in task.get("skips") or []]
    found = [recurrence.local_date_of(stamp, now) for stamp in stamps]
    return max((when for when in found if when is not None), default=None)


def _floating_date(
    task: dict[str, Any], shown: datetime, *, now: datetime, due_time: time | None
) -> datetime:
    """The date that the schedule of a floating *task* gives.

    A task that was never done is due since it was made.
    """
    base = _last_decision(task, now)
    if base is not None:
        return recurrence.floating_due(base, task, due_time=due_time)
    created = recurrence.local_date_of(task.get("created"), now) or shown
    return recurrence.clamp_season(created, task)


def _floating_stays(before: dict[str, Any], shown: datetime, now: datetime) -> bool:
    """Whether the present date does not come from the interval or the season.

    With no stored reason, a date on the same day as a date of the schedule comes from
    the schedule. The set due time moves only the time. An older version counted an
    edited interval from the last completion, also when a skip was later.
    """
    if _is_chosen(before):
        return True
    dates = [_floating_date(before, shown, now=now, due_time=None)]
    dates.append(_floating_date({**before, "skips": []}, shown, now=now, due_time=None))
    return shown.date() not in {when.date() for when in dates}


# ── fixed ────────────────────────────────────────────────────────────────────


def _next(task: dict[str, Any], after: datetime) -> datetime:
    return recurrence.clamp_season(
        recurrence.next_task_occurrence(task, after=after), task
    )


def _on_day(task: dict[str, Any], day: date, now: datetime) -> datetime | None:
    """The first date of *task* on the local *day*, or ``None``."""
    midnight = datetime.combine(day, time(), tzinfo=now.tzinfo)
    found = _next(task, midnight - timedelta(seconds=1))
    return found if found.date() == day else None


def _days_dealt_with(task: dict[str, Any], shown: datetime, now: datetime) -> set[date]:
    """The days from today on that need no new date.

    Those are the day of the last completion or skip, and each day after *now* that
    the schedule has before *shown*: it was done or skipped early. The day of *shown*
    is still open.
    """
    days: set[date] = set()
    base = _last_decision(task, now)
    if base is not None:
        days.add(base.date())
    probe = now
    for _ in range(_MAX_WALK):
        probe = _next(task, probe)
        if probe >= shown:
            break
        days.add(probe.date())
    days.discard(shown.date())
    return days


def _next_fixed(task: dict[str, Any], now: datetime, done: set[date]) -> datetime:
    new = _next(task, now)
    for _ in range(_MAX_WALK):
        if new.date() not in done:
            break
        new = _next(task, new)
    return new


def rehome_moves(task: dict[str, Any], now: datetime) -> list[dict[str, Any]]:
    """The moved dates of *task* that still belong to its edited schedule.

    A move belongs to 1 date of the schedule. After an edit of the time, that date is
    on the same day, so the move goes with it. A move of a day that the schedule does
    not have goes away.
    """
    rows: list[dict[str, Any]] = []
    plain = {**task, "moved_occurrences": None, "active_season": None}
    for move in task.get("moved_occurrences") or []:
        source = recurrence.local_date_of(move["from"], now)
        assert source is not None
        found = _on_day(plain, source.date(), now)
        if found is not None:
            rows.append({**move, "from": found.isoformat()})
    return rows


def _rehome_shown(
    before: dict[str, Any], after: dict[str, Any], shown: datetime, now: datetime
) -> None:
    """Record which date of the new schedule a date that stays stands for.

    A Done or a Skip then moves the schedule past that date, and it does not come back
    at its new time.
    """
    source: datetime | None = shown
    if not recurrence.is_task_occurrence(before, shown):
        source = recurrence.local_date_of(before.get(recurrence.DEFERRED_FROM), now)
    found = _on_day(after, source.date(), now) if source is not None else None
    if found is None:
        after.pop(recurrence.DEFERRED_FROM, None)
    else:
        after[recurrence.DEFERRED_FROM] = found.isoformat()
