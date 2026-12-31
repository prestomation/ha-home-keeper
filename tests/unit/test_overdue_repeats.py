"""The repeat of the overdue notification of a recurring task (#637).

``recurrence.overdue_repeat_passed`` says if a repeat date passed between 2 checks,
and ``transitions.overdue_repeats`` applies it to the edge state of the last pass.
Each scenario runs the passes of the coordinator in order: ``detect_transitions``,
then ``auto_crossings`` and ``overdue_repeats`` on the state before the pass.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import hk_models as models
import hk_recurrence as r
import hk_transitions as t
import pytest
from hk_const import EVENT_TASK_OVERDUE

TZ = ZoneInfo("Europe/London")
#: A Monday.
MONDAY = datetime(2026, 6, 1, 9, tzinfo=TZ)
MINUTE = timedelta(minutes=1)
DAY = timedelta(days=1)
WEEK = timedelta(weeks=1)


def _floating(due, interval=1, unit="weeks", **extra):
    task = models.build_task(
        {"name": "x", "interval": interval, "unit": unit, **extra}, now=due
    )
    return {**task, "id": "t1", "next_due": due.isoformat()}


def _fixed(due, rule="FREQ=WEEKLY", **extra):
    task = models.build_task(
        {
            "name": "x",
            "recurrence_type": "fixed",
            "rrule": rule,
            "anchor": due.isoformat(),
            **extra,
        },
        now=due - MINUTE,
    )
    assert datetime.fromisoformat(task["next_due"]) == due
    return {**task, "id": "t1"}


def _passed(task, since, now):
    return r.overdue_repeat_passed(task, since=since, now=now)


class Home:
    """1 task and the passes of the coordinator on it."""

    def __init__(self, task, start):
        self.tasks = {"t1": task}
        self.events: list[str] = []
        self.state: t.StateMap = {}
        self.restart(start)

    def restart(self, now):
        """No edge state, and a first pass that sends nothing."""
        _, self.state = t.detect_transitions({}, self.tasks, now=now)

    def look(self, now):
        """1 pass. Return the pairs that send a notification."""
        fired, state = t.detect_transitions(self.state, self.tasks, now=now)
        self.events += [name for name, _ in fired]
        sent = t.auto_crossings(self.state, fired)
        sent += t.overdue_repeats(self.state, self.tasks, now=now)
        self.state = state
        return sent

    def sends(self, start, end, step=timedelta(hours=1)):
        """Each time between *start* and *end* that a pass sends."""
        times = []
        now = start.astimezone(UTC)
        while now <= end:
            local = now.astimezone(TZ)
            sent = self.look(local)
            assert sent in ([], [("overdue", "t1")])
            times += [local] * len(sent)
            now += step
        return times


SENT = [("overdue", "t1")]


@pytest.mark.parametrize("make", [_floating, _fixed])
def test_a_weekly_task_sends_each_week_and_fires_1_event(make):
    home = Home(make(MONDAY), MONDAY - DAY)
    assert home.sends(MONDAY - DAY, MONDAY + 3 * WEEK) == [
        MONDAY - DAY + 24 * timedelta(hours=1),
        MONDAY + WEEK,
        MONDAY + 2 * WEEK,
        MONDAY + 3 * WEEK,
    ]
    assert home.events.count(EVENT_TASK_OVERDUE) == 1


@pytest.mark.parametrize(
    "task",
    [_floating(MONDAY, 1, "days"), _fixed(MONDAY, "FREQ=DAILY")],
    ids=["floating", "fixed"],
)
def test_the_exact_edges_of_a_repeat_date(task):
    date = MONDAY + DAY
    second = timedelta(seconds=1)
    assert not _passed(task, MONDAY, date - second)
    assert _passed(task, MONDAY, date)
    assert _passed(task, date - second, date)
    # The pass at the date counted it, so the pass after it does not.
    assert not _passed(task, date, date + second)
    # The due date is the overdue crossing, so it is no repeat.
    assert not _passed(task, MONDAY - DAY, MONDAY)


@pytest.mark.parametrize(
    ("interval", "unit", "date"),
    [
        (3, "days", MONDAY + 3 * DAY),
        (2, "weeks", MONDAY + 2 * WEEK),
        (3, "months", MONDAY.replace(month=9)),
        (12, "months", MONDAY.replace(year=2027)),
        (8, "months", MONDAY.replace(year=2027, month=2)),
    ],
)
def test_a_floating_task_uses_its_interval(interval, unit, date):
    task = _floating(MONDAY, interval, unit)
    assert not _passed(task, MONDAY, date - MINUTE)
    assert _passed(task, date - MINUTE, date)
    assert not _passed(task, date, date + DAY)


def test_a_monthly_floating_task_counts_from_its_due_date():
    """January 31, then the last day of February, then March 31."""
    due = datetime(2026, 1, 31, 9, tzinfo=TZ)
    task = _floating(due, 1, "months")
    home = Home(task, due)
    assert home.sends(due + DAY, datetime(2026, 5, 1, tzinfo=TZ)) == [
        datetime(2026, 2, 28, 9, tzinfo=TZ),
        datetime(2026, 3, 31, 9, tzinfo=TZ),
        datetime(2026, 4, 30, 9, tzinfo=TZ),
    ]


def test_a_monthly_fixed_task_follows_its_schedule():
    due = datetime(2026, 1, 31, 9, tzinfo=TZ)
    home = Home(_fixed(due, "FREQ=MONTHLY"), due)
    assert home.sends(due + DAY, datetime(2026, 4, 2, tzinfo=TZ)) == [
        datetime(2026, 2, 28, 9, tzinfo=TZ),
        datetime(2026, 3, 31, 9, tzinfo=TZ),
    ]


def test_a_fixed_task_uses_each_date_of_its_schedule():
    home = Home(_fixed(MONDAY, "FREQ=WEEKLY;BYDAY=MO,TH"), MONDAY)
    assert home.sends(MONDAY + MINUTE, MONDAY + WEEK + DAY, 5 * MINUTE) == [
        MONDAY + 3 * DAY + MINUTE,
        MONDAY + WEEK + MINUTE,
    ]


@pytest.mark.parametrize(
    "day",
    [datetime(2026, 3, 27, 9, tzinfo=TZ), datetime(2026, 10, 23, 9, tzinfo=TZ)],
    ids=["spring", "autumn"],
)
@pytest.mark.parametrize("fixed", [False, True])
def test_the_wall_time_stays_across_a_daylight_saving_change(day, fixed):
    task = _fixed(day, "FREQ=DAILY") if fixed else _floating(day, 1, "days")
    # Storage keeps only the UTC offset.
    offset = day.astimezone(UTC).astimezone(
        datetime.fromisoformat(day.isoformat()).tzinfo
    )
    task["next_due"] = offset.isoformat()
    home = Home(task, day)
    assert home.sends(day, day + 4 * DAY) == [day + n * DAY for n in range(1, 5)]


@pytest.mark.parametrize(
    "due",
    [datetime(2026, 3, 27, 1, 30, tzinfo=TZ), datetime(2026, 10, 23, 1, 30, tzinfo=TZ)],
    ids=["hour that does not exist", "hour that comes 2 times"],
)
@pytest.mark.parametrize("fixed", [False, True])
def test_a_date_in_the_changed_hour_sends_1_time(due, fixed):
    task = _fixed(due, "FREQ=DAILY") if fixed else _floating(due, 1, "days")
    home = Home(task, due)
    sent = home.sends(due, due + 3 * DAY + DAY / 2, 5 * MINUTE)
    assert [when.date() for when in sent] == [(due + n * DAY).date() for n in (1, 2, 3)]


def test_a_long_gap_gives_1_repeat():
    for task in (_floating(MONDAY, 1, "days"), _fixed(MONDAY, "FREQ=DAILY")):
        home = Home(task, MONDAY)
        later = MONDAY + 400 * DAY + MINUTE
        assert home.look(later) == SENT
        assert home.look(later + 5 * MINUTE) == []
        assert home.look(MONDAY + 401 * DAY) == SENT


def test_a_restart_sends_no_repeat_and_the_next_date_sends():
    home = Home(_floating(MONDAY), MONDAY)
    assert home.look(MONDAY + WEEK) == SENT
    home.restart(MONDAY + WEEK + MINUTE)
    assert home.look(MONDAY + WEEK + 5 * MINUTE) == []
    # Off for 2 repeat dates.
    home.restart(MONDAY + 3 * WEEK + DAY)
    assert home.look(MONDAY + 3 * WEEK + 2 * DAY) == []
    assert home.look(MONDAY + 4 * WEEK) == SENT


@pytest.mark.parametrize("make", [_floating, _fixed])
def test_a_snooze_starts_again_from_the_new_date(make):
    task = make(MONDAY)
    home = Home(task, MONDAY)
    snoozed = MONDAY + 2 * DAY
    r.defer(task, snoozed, now=MONDAY + MINUTE)
    assert home.look(MONDAY + 2 * MINUTE) == []
    assert home.look(snoozed) == SENT
    # A floating task counts its interval from the new date. A fixed task keeps the
    # dates of its schedule.
    date = snoozed + WEEK if make is _floating else MONDAY + WEEK
    assert home.look(date - MINUTE) == []
    assert home.look(date) == SENT


@pytest.mark.parametrize("make", [_floating, _fixed])
def test_a_skip_starts_again_from_the_new_date(make):
    task = make(MONDAY)
    home = Home(task, MONDAY)
    r.skip_occurrence(task, now=MONDAY + DAY)
    due = datetime.fromisoformat(task["next_due"])
    assert home.look(MONDAY + DAY) == []
    # 1 pass that finds the due date and a repeat date sends 1 time.
    assert home.look(due + WEEK) == SENT
    assert home.look(due + 2 * WEEK - MINUTE) == []
    assert home.look(due + 2 * WEEK) == SENT


@pytest.mark.parametrize("make", [_floating, _fixed])
def test_done_stops_the_repeat_and_undo_starts_it_again(make):
    task = make(MONDAY)
    if make is _floating:
        # The undo counts the due date from the completion before.
        r.apply_completion(task, MONDAY - WEEK, now=MONDAY - WEEK)
    home = Home(task, MONDAY)
    done = MONDAY + WEEK + DAY
    assert home.look(MONDAY + WEEK) == SENT
    r.apply_completion(task, done, now=done)
    assert home.look(done) == []
    r.remove_completion(task, done.isoformat(), now=done + MINUTE)
    assert datetime.fromisoformat(task["next_due"]) == MONDAY
    # The week that sent before Done does not send again.
    assert home.look(done + MINUTE) == []
    assert home.look(done + 2 * MINUTE) == []
    assert home.look(MONDAY + 2 * WEEK) == SENT


def test_due_today_does_not_repeat_on_the_occurrence_that_it_moved():
    task = _fixed(MONDAY + WEEK)
    r.defer(task, MONDAY + 6 * DAY, now=MONDAY + 6 * DAY)
    since = MONDAY + 6 * DAY
    assert not _passed(task, since, MONDAY + WEEK + DAY)
    assert _passed(task, since, MONDAY + 2 * WEEK)


def test_an_old_deferral_does_not_hold_back_a_repeat():
    """A due date on the schedule has no deferral, whatever the record says."""
    task = _fixed(MONDAY)
    task["deferred_from"] = (MONDAY + 10 * WEEK).isoformat()
    assert _passed(task, MONDAY, MONDAY + WEEK)


def test_a_moved_date_is_a_repeat_date():
    task = _fixed(MONDAY)
    moved = MONDAY + WEEK + DAY
    task["moved_occurrences"] = [
        {"from": (MONDAY + WEEK).isoformat(), "to": moved.isoformat()}
    ]
    assert not _passed(task, MONDAY, moved - MINUTE)
    assert _passed(task, MONDAY, moved)


def test_a_disabled_task_sends_nothing_and_no_burst_when_it_is_enabled():
    task = _floating(MONDAY)
    home = Home(task, MONDAY)
    task["enabled"] = False
    assert home.look(MONDAY + WEEK) == []
    assert home.look(MONDAY + 2 * WEEK) == []
    task["enabled"] = True
    assert home.look(MONDAY + 2 * WEEK + DAY) == []
    assert home.look(MONDAY + 3 * WEEK) == SENT


def test_a_task_that_is_disabled_at_the_repeat_date_sends_nothing():
    task = _floating(MONDAY)
    home = Home(task, MONDAY)
    task["enabled"] = False
    assert home.look(MONDAY + WEEK) == []


def test_a_task_with_no_enabled_key_counts_as_enabled():
    task = _floating(MONDAY)
    del task["enabled"]
    assert Home(task, MONDAY).look(MONDAY + WEEK) == SENT


@pytest.mark.parametrize("make", [_floating, _fixed])
def test_an_out_of_season_task_sends_nothing_until_the_season(make):
    season = [{"start": "05-01", "end": "06-20"}]
    task = make(MONDAY, active_season=season)
    home = Home(task, MONDAY)
    assert home.sends(MONDAY + DAY, datetime(2027, 5, 12, tzinfo=TZ)) == [
        MONDAY + WEEK,
        MONDAY + 2 * WEEK,
        datetime(2027, 5, 3, 9, tzinfo=TZ),
        datetime(2027, 5, 10, 9, tzinfo=TZ),
    ]
    # A gap that ends out of season sends nothing for a date in the season.
    assert not _passed(task, MONDAY, datetime(2026, 7, 1, tzinfo=TZ))
    # A gap that ends in the season, before its first date, sends nothing.
    out = datetime(2026, 7, 1, tzinfo=TZ)
    assert not _passed(task, out, datetime(2027, 5, 1, 12, tzinfo=TZ))


@pytest.mark.parametrize("rec_type", ["one-off", "triggered", "sensor", "use"])
def test_a_type_with_no_interval_never_repeats(rec_type):
    task = {
        "id": "t1",
        "recurrence_type": rec_type,
        "next_due": MONDAY.isoformat(),
        "interval": 1,
        "unit": "weeks",
        "rrule": "FREQ=WEEKLY",
        "anchor": MONDAY.isoformat(),
    }
    assert not _passed(task, MONDAY, MONDAY + 4 * WEEK)


def test_a_task_with_no_type_is_floating():
    task = {"next_due": MONDAY.isoformat(), "interval": 1, "unit": "weeks"}
    assert _passed(task, MONDAY, MONDAY + WEEK)


def test_a_dormant_task_has_no_repeat():
    assert not _passed({**_floating(MONDAY), "next_due": None}, MONDAY, MONDAY + WEEK)


def test_a_schedule_with_no_more_dates_has_no_repeat(monkeypatch):
    def _none(task, *, after):
        raise ValueError("no occurrence")

    task = _fixed(MONDAY)
    monkeypatch.setattr(r, "next_task_occurrence", _none)
    assert not _passed(task, MONDAY, MONDAY + WEEK)


def test_a_task_that_the_last_pass_did_not_see_overdue_gives_no_repeat():
    task = _floating(MONDAY)
    later = MONDAY + 2 * WEEK
    assert t.overdue_repeats({}, {"t1": task}, now=later) == []
    _, before = t.detect_transitions({}, {"t1": task}, now=MONDAY - DAY)
    # The overdue crossing of this pass sends, so there is no repeat.
    assert t.overdue_repeats(before, {"t1": task}, now=later) == []


def test_a_task_with_no_repeat_does_not_stop_the_tasks_after_it():
    tasks = {
        "new": {**_floating(MONDAY), "id": "new"},
        "a": {**_floating(MONDAY, 2), "id": "a"},
        "b": {**_floating(MONDAY), "id": "b"},
    }
    seen = {tid: tasks[tid] for tid in ("a", "b")}
    _, state = t.detect_transitions({}, seen, now=MONDAY)
    assert t.overdue_repeats(state, tasks, now=MONDAY + WEEK) == [("overdue", "b")]
