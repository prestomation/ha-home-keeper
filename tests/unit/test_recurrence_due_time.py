"""Unit tests for the set due time of floating tasks (#438)."""

import copy
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

import hk_recurrence as r
import hk_schedule_edit as se
import pytest

TZ = ZoneInfo("America/Los_Angeles")
EIGHT = time(8, 0)


def dt(y, m, d, hh=0, mm=0):
    return datetime(y, m, d, hh, mm, tzinfo=TZ)


def floating(**extra):
    return {
        "recurrence_type": "floating",
        "interval": 90,
        "unit": "days",
        "completions": [],
        "last_completed": None,
        "next_due": None,
        **extra,
    }


# ── snap_to_due_time ─────────────────────────────────────────────────────────


def test_snap_without_a_due_time_returns_the_value():
    value = dt(2027, 1, 5, 22, 42)
    assert r.snap_to_due_time(value, None) is value
    assert r.snap_to_due_time(value, None, round_up=True) is value


def test_snap_keeps_the_date():
    assert r.snap_to_due_time(dt(2027, 1, 5, 22, 42), EIGHT) == dt(2027, 1, 5, 8)
    assert r.snap_to_due_time(dt(2027, 1, 5, 0, 5), EIGHT) == dt(2027, 1, 5, 8)


def test_snap_round_up_moves_to_the_next_set_time():
    # Later than the set time: the next day.
    assert r.snap_to_due_time(dt(2027, 1, 5, 23), EIGHT, round_up=True) == dt(
        2027, 1, 6, 8
    )
    # Earlier than the set time: the same day.
    assert r.snap_to_due_time(dt(2027, 1, 5, 7), EIGHT, round_up=True) == dt(
        2027, 1, 5, 8
    )
    # At the set time: no change.
    assert r.snap_to_due_time(dt(2027, 1, 5, 8), EIGHT, round_up=True) == dt(
        2027, 1, 5, 8
    )


def test_snap_keeps_wall_time_across_daylight_saving():
    # 2027-03-14 is the spring change in Los Angeles. The offset changes, the
    # wall time does not.
    snapped = r.snap_to_due_time(dt(2027, 3, 14, 22), EIGHT)
    assert (snapped.hour, snapped.minute) == (8, 0)
    assert snapped.utcoffset() != dt(2027, 3, 13, 8).utcoffset()


# ── completion, skip and compute_next_due ────────────────────────────────────


def test_completion_is_due_at_the_set_time_on_its_date():
    now = dt(2026, 10, 7, 22, 42)
    task = r.apply_completion(floating(), now, now=now, due_time=EIGHT)
    assert task["next_due"] == dt(2027, 1, 5, 8).isoformat()


def test_completion_without_a_due_time_keeps_the_clock_time():
    now = dt(2026, 10, 7, 22, 42)
    task = r.apply_completion(floating(), now, now=now)
    assert task["next_due"] == dt(2027, 1, 5, 22, 42).isoformat()


def test_completion_records_no_prior_due_when_the_date_is_the_snapped_one():
    # The live calculation snaps too, so a due date that a completion set is not
    # read as a moved date (``_keeps_prior_due``).
    first = dt(2026, 10, 7, 22, 42)
    task = r.apply_completion(floating(), first, now=first, due_time=EIGHT)
    second = dt(2027, 1, 5, 9)
    task = r.apply_completion(task, second, now=second, due_time=EIGHT)
    assert r.PRIOR_DUE not in task["completions"][-1]


def test_skip_is_due_at_the_set_time():
    now = dt(2026, 10, 7, 22, 59)
    task = floating(interval=1, next_due=dt(2026, 10, 7, 8).isoformat())
    task = r.skip_occurrence(task, now=now, due_time=EIGHT)
    assert task["next_due"] == dt(2026, 10, 8, 8).isoformat()


def test_never_completed_task_stays_due_now():
    now = dt(2026, 10, 7, 6)
    assert r.compute_next_due(floating(), now=now, due_time=EIGHT) == now


def test_compute_next_due_snaps_a_completed_task():
    task = floating(last_completed=dt(2026, 10, 7, 22, 42).isoformat())
    due = r.compute_next_due(task, now=dt(2026, 10, 8), due_time=EIGHT)
    assert due == dt(2027, 1, 5, 8)


def test_snap_stays_inside_the_season():
    # 90 days from 7 Oct is 5 Jan, outside an April to September season. The clamp
    # moves to 1 April at midnight, and the snap keeps that date.
    task = floating(active_season={"start": "04-01", "end": "09-30"})
    now = dt(2026, 10, 7, 22, 42)
    task = r.apply_completion(task, now, now=now, due_time=EIGHT)
    assert task["next_due"] == dt(2027, 4, 1, 8).isoformat()


def test_undo_rewinds_to_the_snapped_date():
    first = dt(2026, 7, 1, 21)
    second = dt(2026, 10, 7, 22, 42)
    task = r.apply_completion(floating(), first, now=first, due_time=EIGHT)
    task = r.apply_completion(task, second, now=second, due_time=EIGHT)
    task = r.remove_completion(task, second.isoformat(), now=second, due_time=EIGHT)
    assert task["next_due"] == dt(2026, 9, 29, 8).isoformat()


def test_move_completion_recomputes_the_snapped_date():
    first = dt(2026, 10, 7, 22, 42)
    task = r.apply_completion(floating(), first, now=first, due_time=EIGHT)
    moved = dt(2026, 10, 9, 23, 30)
    task = r.move_completion(
        task, first.isoformat(), moved.isoformat(), now=moved, due_time=EIGHT
    )
    assert task["next_due"] == dt(2027, 1, 7, 8).isoformat()


def test_fixed_tasks_do_not_snap():
    anchor = dt(2026, 1, 1, 19)
    task = {
        "recurrence_type": "fixed",
        "freq": "DAILY",
        "interval": 1,
        "anchor": anchor.isoformat(),
    }
    due = r.compute_next_due(task, now=dt(2026, 10, 7, 9), due_time=EIGHT)
    assert due == dt(2026, 10, 7, 19)


# ── retime_floating ──────────────────────────────────────────────────────────


def due_on(when, **extra):
    """A task that its interval of 90 days makes due at *when*."""
    last = when - timedelta(days=90)
    return floating(last_completed=last.isoformat(), next_due=when.isoformat(), **extra)


def test_the_set_time_moves_only_future_floating_dates():
    now = dt(2026, 10, 7, 10)
    tasks = {
        "fixed": {
            "recurrence_type": "fixed",
            "next_due": dt(2027, 1, 5, 19).isoformat(),
        },
        "due_now": due_on(dt(2026, 10, 7, 9)),
        "exactly_now": due_on(now),
        "dormant": floating(next_due=None),
        "snapped": due_on(dt(2027, 2, 1, 8)),
        "future": due_on(dt(2027, 1, 5, 22, 42)),
        "later_today": due_on(dt(2026, 10, 7, 22, 42)),
    }
    before = copy.deepcopy(tasks)
    moved = se.retime_floating(tasks, EIGHT, now=now)
    assert moved == [tasks["future"], tasks["later_today"]]
    assert tasks["future"]["next_due"] == dt(2027, 1, 5, 8).isoformat()
    # A task due later today becomes due at the set time today, which can be
    # earlier than now. It is due today, so that is the point.
    assert tasks["later_today"]["next_due"] == dt(2026, 10, 7, 8).isoformat()
    for name in ("fixed", "due_now", "exactly_now", "dormant", "snapped"):
        assert tasks[name] == before[name]


def test_a_load_with_no_set_time_moves_nothing():
    tasks = {"a": due_on(dt(2027, 1, 5, 22, 42))}
    tasks["a"]["next_due"] = dt(2027, 1, 5, 8).isoformat()
    assert se.retime_floating(tasks, None, now=dt(2026, 10, 7)) == []
    assert tasks["a"]["next_due"] == dt(2027, 1, 5, 8).isoformat()


def test_the_end_of_the_set_time_gives_the_time_of_the_last_completion():
    tasks = {
        "a": due_on(dt(2027, 1, 5, 22, 42)),
        "skipped": due_on(dt(2026, 12, 1)),
    }
    tasks["skipped"]["skips"] = [{"ts": dt(2026, 10, 1, 7).isoformat()}]
    tasks["skipped"]["next_due"] = dt(2026, 12, 30, 7).isoformat()
    now = dt(2026, 10, 7)
    assert len(se.retime_floating(tasks, EIGHT, now=now)) == 2
    assert tasks["a"]["next_due"] == dt(2027, 1, 5, 8).isoformat()
    moved = se.retime_floating(tasks, None, now=now, was_set=True)
    assert moved == [tasks["a"], tasks["skipped"]]
    assert tasks["a"]["next_due"] == dt(2027, 1, 5, 22, 42).isoformat()
    assert tasks["skipped"]["next_due"] == dt(2026, 12, 30, 7).isoformat()
    assert se.retime_floating(tasks, None, now=now, was_set=True) == []


@pytest.mark.parametrize("old", [False, True])
@pytest.mark.parametrize("due_time", [EIGHT, None])
def test_a_change_of_the_option_never_moves_a_snooze(old, due_time):
    """An older version stored no reason. A date off the schedule is a snooze."""
    now = dt(2026, 10, 7, 12)
    task = due_on(dt(2026, 10, 7, 9))
    r.defer(task, dt(2026, 10, 8, 18), now=now)
    if old:
        del task["due_cause"]
    assert se.retime_floating({"a": task}, due_time, now=now, was_set=True) == []
    assert task["next_due"] == dt(2026, 10, 8, 18).isoformat()


def test_the_stored_offset_is_read_in_the_local_zone():
    # A stored ISO string keeps only an offset. 06:42 UTC on 6 Jan is 22:42 on
    # 5 Jan in Los Angeles, so the local date is 5 Jan.
    task = {**due_on(dt(2027, 1, 5, 22, 42)), "next_due": "2027-01-06T06:42:00+00:00"}
    se.retime_floating({"a": task}, EIGHT, now=dt(2026, 10, 7))
    assert task["next_due"] == dt(2027, 1, 5, 8).isoformat()


def test_a_season_start_gets_the_set_time():
    """A task that was never done waits for its season."""
    season = [{"start": "04-01", "end": "10-31"}]
    created = dt(2026, 12, 1, 12).isoformat()
    task = floating(active_season=season, created=created)
    task["next_due"] = dt(2027, 4, 1).isoformat()
    now = dt(2026, 12, 2)
    se.retime_floating({"a": task}, EIGHT, now=now)
    assert task["next_due"] == dt(2027, 4, 1, 8).isoformat()
    se.retime_floating({"a": task}, None, now=now, was_set=True)
    assert task["next_due"] == dt(2027, 4, 1).isoformat()
