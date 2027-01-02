"""What an edit of a schedule does to the due date (`schedule_edit`).

`test_edit_equals_new_properties.py` holds the general rule. These are the cases with a
name: moved dates, seasons, a daylight-saving change, a set due time, and a task that
an older version stored with no reason.
"""

from __future__ import annotations

import copy
from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

import hk_due_cause as dc
import hk_models as models
import hk_reconcile as rc
import hk_recurrence as r
import hk_schedule_edit as se
import pytest

TZ = ZoneInfo("America/Los_Angeles")
SUMMER = [{"start": "04-01", "end": "10-31"}]


def at(month: int, day: int, hour: int = 12, minute: int = 0) -> datetime:
    return datetime(2026, month, day, hour, minute, tzinfo=TZ)


def fixed(now: datetime, rrule: str = "FREQ=WEEKLY", hour: int = 18, **extra) -> dict:
    """A schedule that starts on Monday, February 2."""
    return models.build_task(
        {
            "name": "Bins",
            "recurrence_type": "fixed",
            "rrule": rrule,
            "anchor": at(2, 2, hour).isoformat(),
            **extra,
        },
        now=now,
    )


def floating(now: datetime, every: int = 30, **extra) -> dict:
    return models.build_task(
        {
            "name": "Filter",
            "recurrence_type": "floating",
            "interval": every,
            "unit": "days",
            **extra,
        },
        now=now,
    )


def done(task: dict, when: datetime) -> dict:
    return r.apply_completion(task, when, now=when)


def snoozed(task: dict, until: datetime, now: datetime, *, old: bool = False) -> dict:
    r.defer(task, until, now=now)
    if old:
        del task[dc.DUE_CAUSE]
    return task


def edit(task: dict, now: datetime, due_time: time | None = None, **updates) -> dict:
    stored = copy.deepcopy(task)
    result = models.merge_update(task, updates, now=now, due_time=due_time)
    assert task == stored
    return result


def due(task: dict) -> datetime:
    return datetime.fromisoformat(task["next_due"]).astimezone(TZ)


def new_time(hour: int) -> str:
    return at(2, 2, hour).isoformat()


# ── a date that the user chose ───────────────────────────────────────────────


@pytest.mark.parametrize("old", [False, True])
def test_an_edit_keeps_a_snooze(old):
    """An older version stored no reason. A date off the schedule is a snooze."""
    task = snoozed(done(floating(at(1, 1)), at(1, 1)), at(4, 1), at(2, 1), old=old)
    assert due(edit(task, at(2, 2), interval=31)) == at(4, 1)
    task = snoozed(fixed(at(3, 1)), at(3, 5, 9), at(3, 2), old=old)
    assert due(edit(task, at(3, 2), anchor=new_time(19))) == at(3, 5, 9)


def test_a_snooze_to_a_day_of_the_schedule_is_known_by_its_reason():
    base = done(floating(at(1, 1)), at(1, 1))
    known = snoozed(base, at(1, 31, 20), at(1, 5))
    assert due(edit(known, at(1, 6), interval=60)) == at(1, 31, 20)


def test_a_due_today_stays_due():
    task = snoozed(done(floating(at(1, 1)), at(1, 1)), at(1, 5), at(1, 5))
    assert due(edit(task, at(1, 6), interval=60)) == at(1, 5)


def test_a_done_after_the_edit_of_a_snoozed_task_moves_past_its_date():
    """The snoozed date does not come back at its new time."""
    now = at(3, 2, 12)
    task = snoozed(fixed(now), at(3, 2, 15), now)
    task = edit(task, now, anchor=new_time(19))
    assert due(done(task, at(3, 2, 16))) == at(3, 9, 19)


def test_a_snooze_of_a_day_that_the_new_rule_does_not_have():
    now = at(3, 2, 12)
    task = snoozed(fixed(now), at(3, 3, 15), now)
    task = edit(task, now, rrule="FREQ=WEEKLY;BYDAY=WE")
    assert r.DEFERRED_FROM not in task
    assert due(task) == at(3, 3, 15)
    assert due(done(task, at(3, 3, 16))) == at(3, 4, 18)


# ── a skip and a date that is done ───────────────────────────────────────────


def test_an_interval_counts_from_a_skip():
    task = r.skip_occurrence(done(floating(at(1, 1)), at(1, 1)), now=at(1, 31))
    assert due(edit(task, at(2, 1), interval=35)) == at(3, 7)


def test_an_interval_counts_from_a_later_done():
    task = r.skip_occurrence(floating(at(1, 1)), now=at(1, 10))
    done(task, at(1, 20))
    assert due(edit(task, at(1, 21), interval=10)) == at(1, 30)


def test_a_date_that_an_older_version_counted_from_the_done_is_not_a_snooze():
    task = r.skip_occurrence(done(floating(at(1, 1)), at(1, 1)), now=at(1, 20))
    task["next_due"] = at(2, 5).isoformat()
    # 35 days after the Done, as an older version wrote it.
    task["interval"] = 35
    assert due(edit(task, at(1, 21), interval=40)) == at(3, 1)


def test_a_task_that_was_never_done_keeps_its_date():
    task = floating(at(1, 1))
    assert due(edit(task, at(1, 11), interval=60)) == at(1, 1)


@pytest.mark.parametrize("act", ["done", "skip"])
def test_a_date_that_was_dealt_with_early_does_not_come_back(act):
    now = at(3, 2, 12)
    task = fixed(at(3, 1))
    if act == "done":
        done(task, now)
    else:
        r.skip_occurrence(task, now=now)
    assert due(task) == at(3, 9, 18)
    assert due(edit(task, at(3, 2, 13), anchor=new_time(19))) == at(3, 9, 19)


def test_2_early_dones_deal_with_2_dates():
    task = done(done(fixed(at(3, 1)), at(3, 2, 8)), at(3, 2, 9))
    assert due(task) == at(3, 16, 18)
    assert due(edit(task, at(3, 2, 13), anchor=new_time(19))) == at(3, 16, 19)


def test_a_day_that_is_done_gets_no_new_date():
    """Done late today, then the time moves to later today."""
    task = done(fixed(at(3, 1), hour=7), at(3, 2, 12))
    assert due(edit(task, at(3, 2, 13), anchor=new_time(18))) == at(3, 9, 18)
    # Also when the old rule did not have the day.
    task = done(fixed(at(3, 1), rrule="FREQ=WEEKLY;BYDAY=TU"), at(3, 4, 9))
    task = edit(task, at(3, 4, 10), rrule="FREQ=WEEKLY;BYDAY=WE")
    assert due(task) == at(3, 11, 18)


def test_a_new_rule_can_come_before_the_date_on_the_board():
    task = done(fixed(at(3, 1), rrule="FREQ=MONTHLY"), at(2, 3))
    assert due(edit(task, at(2, 3), rrule="FREQ=WEEKLY")) == at(2, 9, 18)


# ── a missed date ────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "updates",
    [
        {"anchor": new_time(19)},
        {"rrule": "FREQ=WEEKLY;BYDAY=FR"},
        {"interval": 2},
        {"active_season": [{"start": "02-01", "end": "10-31"}]},
    ],
)
def test_an_overdue_task_stays_overdue(updates):
    task = fixed(at(3, 1))
    assert due(edit(task, at(3, 4), **updates)) == at(3, 2, 18)


def test_the_missed_date_does_not_come_back_after_its_done():
    task = edit(fixed(at(3, 1)), at(3, 2, 18, 10), anchor=new_time(19))
    assert due(task) == at(3, 2, 18)
    assert due(done(copy.deepcopy(task), at(3, 2, 18, 30))) == at(3, 9, 19)
    skipped = r.skip_occurrence(copy.deepcopy(task), now=at(3, 2, 18, 30))
    assert due(skipped) == at(3, 9, 19)


def test_2_edits_of_an_overdue_task_keep_its_date():
    task = edit(fixed(at(3, 1)), at(3, 4), anchor=new_time(19))
    task = edit(task, at(3, 4), anchor=new_time(20))
    assert due(task) == at(3, 2, 18)
    assert due(done(task, at(3, 4))) == at(3, 9, 20)


# ── seasons ──────────────────────────────────────────────────────────────────


def test_a_new_season_ends_a_date_outside_it():
    missed = edit(fixed(at(3, 1)), at(3, 4), active_season=SUMMER)
    assert due(missed) == at(4, 6, 18)
    chosen = snoozed(done(floating(at(1, 1)), at(1, 1)), at(3, 1), at(2, 1))
    assert due(edit(chosen, at(2, 1), active_season=SUMMER)) == at(4, 1, 0)
    # The snooze stays when the season has its date.
    chosen = snoozed(done(floating(at(1, 1)), at(1, 1)), at(5, 1), at(2, 1))
    assert due(edit(chosen, at(2, 1), active_season=SUMMER)) == at(5, 1)


def test_an_edit_in_a_season_that_stays_keeps_a_snooze_out_of_it():
    task = done(floating(at(5, 1), active_season=SUMMER), at(5, 1))
    snoozed(task, at(11, 20), at(5, 31))
    assert due(edit(task, at(6, 1), interval=20)) == at(11, 20)


def test_a_move_to_the_season_start_is_no_snooze():
    task = done(floating(at(5, 1), every=200, active_season=SUMMER), at(5, 1))
    assert due(task) == datetime(2027, 4, 1, tzinfo=TZ)
    assert due(edit(task, at(5, 2), interval=30)) == at(5, 31)


# ── moved dates ──────────────────────────────────────────────────────────────


def _moved(to: datetime) -> dict:
    task = fixed(at(3, 1))
    r.move_occurrence(task, at(3, 2, 18), to, now=at(3, 1))
    assert due(task) == to
    return task


def test_a_moved_date_stays_moved_after_an_edit_of_the_time():
    task = edit(_moved(at(3, 4, 9)), at(3, 1), anchor=new_time(19))
    assert due(task) == at(3, 4, 9)
    [move] = task["moved_occurrences"]
    assert datetime.fromisoformat(move["from"]) == at(3, 2, 19)
    assert due(done(task, at(3, 4, 10))) == at(3, 9, 19)


def test_a_moved_date_goes_with_the_day_that_the_rule_drops():
    task = edit(_moved(at(3, 4, 9)), at(3, 1), rrule="FREQ=WEEKLY;BYDAY=TU")
    assert task["moved_occurrences"] == []
    assert due(task) == at(3, 3, 18)


@pytest.mark.parametrize("bad", [{"from": "x", "to": "y"}, {"to": "y"}, "x"])
def test_an_edit_drops_a_moved_date_that_is_not_valid(bad):
    task = _moved(at(3, 4, 9))
    [good] = task["moved_occurrences"]
    task["moved_occurrences"] = [bad, good]
    [move] = se.rehome_moves(task, at(3, 1))
    assert move == good


def test_a_moved_date_that_is_done_does_not_come_back():
    task = done(_moved(at(3, 4, 9)), at(3, 3))
    assert due(task) == at(3, 9, 18)
    assert due(edit(task, at(3, 3, 13), anchor=new_time(19))) == at(3, 9, 19)


def test_a_season_does_not_drop_a_moved_date():
    task = fixed(at(3, 1), active_season=SUMMER)
    task["moved_occurrences"] = [
        {"from": at(3, 2, 18).isoformat(), "to": at(4, 2, 9).isoformat()}
    ]
    task["anchor"] = new_time(19)
    [move] = se.rehome_moves(task, at(3, 1))
    assert datetime.fromisoformat(move["from"]) == at(3, 2, 19)


# ── daylight saving, zones and the set due time ──────────────────────────────


def test_a_daylight_saving_change_is_no_snooze():
    """March 8 has 23 hours. The clock time stays, and the edit counts again."""
    task = done(floating(at(3, 1)), at(3, 1))
    assert due(task) == at(3, 31)
    assert due(edit(task, at(3, 9), interval=31)) == at(4, 1)
    late = done(fixed(at(3, 1), rrule="FREQ=DAILY", hour=2), at(3, 7, 3))
    # 02:00 does not exist on March 8. The next date is that day at 03:00.
    assert due(late).astimezone(UTC) == datetime(2026, 3, 8, 10, tzinfo=UTC)
    assert due(edit(late, at(3, 7, 9), anchor=new_time(4))) == at(3, 8, 4)


def test_a_date_that_is_stored_in_another_zone_is_read_in_the_local_one():
    task = done(floating(at(1, 1, 20)), at(1, 1, 20))
    task["next_due"] = due(task).astimezone(UTC).isoformat()
    assert due(edit(task, at(1, 2), interval=31)) == at(2, 1, 20)


def test_a_set_due_time_is_no_snooze():
    nine = time(9)
    task = done(floating(at(1, 1)), at(1, 1))
    task["next_due"] = at(1, 31, 9).isoformat()
    assert due(edit(task, at(1, 2), due_time=nine, interval=31)) == at(2, 1, 9)
    # The option went back, and the stored date still has the set time.
    assert due(edit(task, at(1, 2), interval=31)) == at(2, 1)


# ── the other callers ────────────────────────────────────────────────────────


def test_a_type_change_starts_again():
    task = snoozed(done(floating(at(1, 1)), at(1, 1)), at(4, 1), at(2, 1))
    task = edit(
        task, at(2, 2), recurrence_type="fixed", rrule="FREQ=DAILY", anchor=new_time(18)
    )
    assert due(task) == at(2, 2, 18)
    assert dc.DUE_CAUSE not in task


def test_a_schedule_with_no_date_gets_one():
    task = {**fixed(at(3, 1)), "next_due": None}
    assert due(edit(task, at(3, 4), anchor=new_time(19))) == at(3, 9, 19)


@pytest.mark.parametrize(("snooze", "expected"), [(False, at(8, 1)), (True, at(9, 9))])
def test_a_corrected_replacement_date_keeps_a_snooze(snooze, expected):
    source = {"part": {"asset_id": "a1", "part_id": "p1"}}
    task = {**floating(at(1, 1), source=source), "interval": 6, "unit": "months"}
    task["last_completed"] = at(1, 1, 0).isoformat()
    task["next_due"] = at(7, 1, 0).isoformat()
    if snooze:
        snoozed(task, at(9, 9), at(2, 1))
    part = {"id": "p1", "last_replaced": "2026-01-01"}
    before = {"id": "a1", "parts": [part]}
    after = {"id": "a1", "parts": [{**part, "last_replaced": "2026-02-01"}]}
    [moved] = rc.reanchor_edited_parts(
        before, after, {task["id"]: task}, now=at(2, 2)
    ).values()
    assert due(moved) == (expected if snooze else at(8, 1, 0))


def test_a_long_run_of_early_dones_ends():
    task = fixed(at(3, 1), rrule="FREQ=DAILY")
    task["next_due"] = (at(3, 1, 18) + timedelta(days=5 * 365)).isoformat()
    assert due(
        edit(
            task,
            at(3, 1),
            anchor=new_time(
                18,
            ),
        )
    ) == due(task)
