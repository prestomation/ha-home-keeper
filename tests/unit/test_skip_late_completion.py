"""A completion that belongs to a skipped date does not use up the next date.

Each test is on a weekly task for Monday at 09:00. January 5, 12, 19 and 26 are Mondays.
"""

import types
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import hk_models as models
import hk_recurrence as r
import hk_transfer as tr
import pytest
from test_store_consumable import _FakeHass, _FakeStore, _run, store_mod

NY = ZoneInfo("America/New_York")


def at(day, hour=9, minute=0):
    return datetime(2026, 1, day, hour, minute, tzinfo=NY)


def _mondays(now=None):
    return models.build_task(
        {
            "name": "x",
            "recurrence_type": "fixed",
            "rrule": "FREQ=WEEKLY",
            "anchor": datetime(2025, 12, 1, 9, tzinfo=NY).isoformat(),
        },
        now=now or at(1),
    )


def _skipped(now):
    """The task after a skip of Monday January 5 at *now*. The next date is the 12th."""
    task = _mondays()
    r.skip_occurrence(task, now=now)
    assert task["next_due"] == at(12).isoformat()
    return task


def _due(task):
    return datetime.fromisoformat(task["next_due"])


def _done(task, when, now=None):
    r.apply_completion(task, when, now=now or when)
    return task["completions"][-1]


@pytest.mark.parametrize(
    ("skipped_at", "done_at"),
    [
        (at(5, 12), at(5, 10)),  # Done before the skip.
        (at(5, 8), at(5, 18)),  # Skipped in the morning, done in the evening.
        (at(2), at(5, 23, 59)),  # Skipped early, done on the day.
        (at(2), at(3)),  # Skipped early, and done early.
        (at(7), at(6)),  # Skipped when overdue, done between the two.
        (at(5, 12), at(5, 12)),  # The same instant.
    ],
)
def test_late_completion_of_a_skipped_date_keeps_the_next_date(skipped_at, done_at):
    task = _skipped(skipped_at)
    entry = _done(task, done_at, now=at(8))
    assert _due(task) == at(12)
    assert task["last_completed"] == done_at.isoformat()
    assert entry == {"ts": done_at.isoformat(), r.PRIOR_DUE: None}


def test_the_day_is_read_in_the_zone_of_home_assistant():
    task = _skipped(at(5, 8))
    _done(task, at(5, 23).astimezone(ZoneInfo("UTC")), now=at(6))
    assert _due(task) == at(12)


def test_a_completion_from_a_day_after_the_skipped_date_is_for_the_next_date():
    task = _skipped(at(5, 8))
    _done(task, at(6, 0))
    assert _due(task) == at(19)


def test_only_1_completion_belongs_to_the_skipped_date():
    task = _skipped(at(5, 8))
    _done(task, at(5, 10))
    _done(task, at(5, 11))
    assert _due(task) == at(19)
    r.remove_completion(task, at(5, 11).isoformat(), now=at(6))
    assert _due(task) == at(12)


def test_work_on_the_day_of_an_overdue_skip_keeps_the_next_date():
    task = _skipped(at(7, 8))
    _done(task, at(7, 18))
    assert _due(task) == at(12)


def test_an_edit_of_the_schedule_ends_the_wait_for_the_skipped_day():
    task = _mondays(at(5, 8))
    _done(task, at(5, 8))
    r.skip_occurrence(task, now=at(6))
    assert _due(task) == at(19)
    task = models.merge_update(task, {"rrule": "FREQ=WEEKLY;BYDAY=TH"}, now=at(6))
    assert _due(task) == at(8)
    _done(task, at(7))
    assert _due(task) == at(15)


def test_a_normal_completion_sent_2_times_uses_up_1_date():
    task = _mondays()
    r.move_occurrence(task, at(5), at(6), now=at(1))
    for _ in range(2):
        entry = _done(task, at(8))
        assert _due(task) == at(12)
    assert set(entry) == {"ts", r.PRIOR_DUE, r.PRUNED_MOVES}
    r.remove_completion(task, at(8).isoformat(), now=at(8))
    assert _due(task) == at(6)


def test_a_completion_sent_2_times_keeps_the_next_date():
    task = _skipped(at(5, 8))
    _done(task, at(5, 10))
    _done(task, at(5, 10))
    assert _due(task) == at(12)
    assert len(task["completions"]) == 1


def test_a_completion_at_the_instant_of_the_skip_is_the_1_completion():
    task = _skipped(at(5, 8))
    _done(task, at(5, 8))
    _done(task, at(5, 9))
    assert _due(task) == at(19)


def test_an_earlier_completion_does_not_use_up_the_skipped_date():
    task = _mondays(at(1))
    _done(task, at(1))  # For January 5, so the 12th shows.
    r.skip_occurrence(task, now=at(8))
    _done(task, at(12), now=at(13))
    assert _due(task) == at(19)


def test_a_skip_with_no_stored_date_covers_its_own_day():
    for done_at, due in ((at(2, 7), at(12)), (at(2, 10), at(12)), (at(3), at(19))):
        task = _skipped(at(2, 8))
        del task["skips"][0][r.PRIOR_DUE]
        _done(task, done_at, now=at(6))
        assert _due(task) == due


def test_the_last_skip_decides():
    task = _skipped(at(5, 8))
    r.skip_occurrence(task, now=at(5, 9))
    _done(task, at(12), now=at(13))
    assert _due(task) == at(19)


def test_each_of_2_skipped_dates_has_its_own_completion():
    task = _skipped(at(2, 8))
    r.skip_occurrence(task, now=at(2, 9))
    _done(task, at(5, 18))
    _done(task, at(12, 18))
    assert _due(task) == at(19)
    _done(task, at(12, 19))
    assert _due(task) == at(26)


def test_the_completion_of_an_old_skip_does_not_cover_a_later_day():
    task = _skipped(at(5, 8))
    r.skip_occurrence(task, now=at(12, 8))
    _done(task, at(12, 18))
    assert _due(task) == at(19)
    _done(task, at(12, 19))
    assert _due(task) == at(26)


def test_a_completion_from_between_2_skips_does_not_take_the_later_one():
    task = _skipped(at(5, 8))
    _done(task, at(5, 9))
    _done(task, at(6))  # For the 12th.
    r.skip_occurrence(task, now=at(7))  # Of the 19th.
    _done(task, at(19, 18))
    assert _due(task) == at(26)


def test_a_skip_that_is_moved_to_the_future_does_not_count():
    task = _skipped(at(5, 8))
    r.move_skip(task, at(5, 8).isoformat(), at(30).isoformat(), now=at(6))
    _done(task, at(12, 10))
    assert _due(task) == at(19)


def test_a_skip_that_is_moved_to_the_future_keeps_its_date_on_an_undo():
    task = _mondays()
    _done(task, at(1))
    r.skip_occurrence(task, now=at(2))
    r.move_skip(task, at(2).isoformat(), at(30).isoformat(), now=at(3))
    r.remove_completion(task, at(1).isoformat(), now=at(3))
    assert _due(task) == at(19)


# ── a snooze, a due today and a moved date ───────────────────────────────────


def test_a_snooze_of_the_next_date_stays():
    task = _skipped(at(5, 8))
    r.defer(task, at(14), now=at(5, 9))
    _done(task, at(5, 18), now=at(6))
    assert _due(task) == at(14)


def test_a_skip_of_a_snoozed_date_covers_the_snoozed_day():
    task = _mondays()
    r.defer(task, at(7), now=at(5, 10))
    r.skip_occurrence(task, now=at(6))
    _done(task, at(7, 18))
    assert _due(task) == at(12)


def test_a_skip_of_a_date_snoozed_past_the_next_one_covers_the_day_of_the_skip():
    for done_at, due in ((at(6, 18), at(12)), (at(9), at(19))):
        task = _mondays()
        r.defer(task, at(14), now=at(5, 10))
        r.skip_occurrence(task, now=at(6))
        assert task["skips"][0][r.PRIOR_DUE] == at(5).isoformat()
        _done(task, done_at)
        assert _due(task) == due


def test_a_skip_of_a_date_snoozed_past_the_next_one_covers_the_day_before_the_snooze():
    task = _mondays()
    r.defer(task, at(14), now=at(2))
    r.skip_occurrence(task, now=at(2, 10))
    _done(task, at(5, 18))
    assert _due(task) == at(12)


def test_done_after_a_due_today_is_for_the_next_date():
    task = _skipped(at(5, 8))
    r.defer(task, at(5, 9, 30), now=at(5, 9, 30))
    _done(task, at(5, 10))
    assert _due(task) == at(19)
    r.remove_completion(task, at(5, 10).isoformat(), now=at(5, 11))
    assert _due(task) == at(5, 9, 30)


def test_undo_keeps_a_due_today_from_after_the_completion():
    task = _skipped(at(5, 8))
    _done(task, at(5, 9))
    r.defer(task, at(5, 10), now=at(5, 10))
    r.remove_completion(task, at(5, 9).isoformat(), now=at(5, 11))
    assert _due(task) == at(5, 10)


def test_a_skip_of_a_moved_date_covers_the_new_day():
    task = _mondays()
    r.move_occurrence(task, at(5), at(7), now=at(1))
    r.skip_occurrence(task, now=at(6))
    _done(task, at(7, 18))
    assert _due(task) == at(12)


def test_a_moved_next_date_stays():
    task = _skipped(at(5, 8))
    r.move_occurrence(task, at(12), at(9), now=at(5, 9))
    _done(task, at(5, 18), now=at(6))
    assert _due(task) == at(9)
    _done(task, at(9))
    assert _due(task) == at(19)


@pytest.mark.parametrize("deal", [r.skip_occurrence, _done])
def test_a_move_of_the_next_date_does_not_bring_back_a_date_dealt_with_early(deal):
    task = _mondays()
    if deal is _done:
        _done(task, at(2))
    else:
        r.skip_occurrence(task, now=at(2))
    r.move_occurrence(task, at(12), at(13), now=at(3))
    assert _due(task) == at(13)
    # Past the date after it, which then comes first.
    r.move_occurrence(task, at(12), at(20), now=at(3))
    assert _due(task) == at(19)


def test_a_move_of_an_early_done_date_to_an_earlier_day_shows_that_day():
    task = _mondays()
    _done(task, at(2))
    r.move_occurrence(task, at(12), at(4), now=at(3))
    assert _due(task) == at(4)


# ── undo ─────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("done_at", [at(5, 7), at(5, 18)])
def test_undo_of_the_late_completion_keeps_the_due_date(done_at):
    task = _skipped(at(5, 8))
    _done(task, done_at, now=at(6))
    r.defer(task, at(14), now=at(6))
    r.remove_completion(task, done_at.isoformat(), now=at(13))
    assert _due(task) == at(14)
    assert task["last_completed"] is None


def test_undo_of_the_skip_keeps_the_completion_and_the_due_date():
    task = _skipped(at(5, 8))
    _done(task, at(5, 18), now=at(6))
    r.remove_skip(task, at(5, 8).isoformat())
    assert _due(task) == at(12)
    assert len(task["completions"]) == 1


def test_undo_of_both_does_not_lose_an_overdue_date():
    task = _skipped(at(5, 8))
    _done(task, at(5, 18), now=at(6))
    r.remove_skip(task, at(5, 8).isoformat())
    r.remove_completion(task, at(5, 18).isoformat(), now=at(13))
    assert _due(task) == at(12)


def test_undo_with_no_stored_date_still_goes_back():
    task = _mondays(at(5, 7))
    entry = _done(task, at(5, 8))
    del entry[r.PRIOR_DUE]
    r.remove_completion(task, at(5, 8).isoformat(), now=at(5, 8))
    assert _due(task) == at(5)


# ── a move of the completion ─────────────────────────────────────────────────


@pytest.mark.parametrize("new", [at(5, 7), at(5, 18)])
def test_a_move_onto_the_skipped_date_gives_the_next_date_back(new):
    task = _skipped(at(5, 8))
    _done(task, at(6))
    assert _due(task) == at(19)
    r.move_completion(task, at(6).isoformat(), new.isoformat(), now=at(6))
    assert _due(task) == at(12)
    assert task["completions"] == [{"ts": new.isoformat(), r.PRIOR_DUE: None}]
    # An undo of the entry has no old date to put back.
    r.defer(task, at(14), now=at(6))
    r.remove_completion(task, new.isoformat(), now=at(6))
    assert _due(task) == at(14)


def test_a_move_gives_a_moved_date_back_with_its_record():
    task = _skipped(at(5, 8))
    r.move_occurrence(task, at(12), at(9), now=at(5, 9))
    moves = [dict(m) for m in task["moved_occurrences"]]
    _done(task, at(20))
    assert task["moved_occurrences"] == []
    r.move_completion(task, at(20).isoformat(), at(5, 18).isoformat(), now=at(20))
    assert _due(task) == at(9)
    assert task["moved_occurrences"] == moves


def test_a_move_gives_a_snoozed_date_back():
    task = _skipped(at(5, 8))
    r.defer(task, at(14), now=at(5, 9))
    _done(task, at(6))
    r.move_completion(task, at(6).isoformat(), at(5, 18).isoformat(), now=at(6))
    assert _due(task) == at(14)


@pytest.mark.parametrize("chosen", [at(7), at(22)])
def test_a_move_keeps_a_date_that_the_user_chose_after_the_completion(chosen):
    task = _skipped(at(5, 8))
    _done(task, at(6))
    r.defer(task, chosen, now=at(7))
    r.move_completion(task, at(6).isoformat(), at(5, 18).isoformat(), now=at(7))
    assert _due(task) == chosen


def test_a_move_gives_an_overdue_date_back_that_was_done_late():
    for now in (at(13), at(20), at(28)):
        task = _skipped(at(5, 8))
        _done(task, at(13), now=min(now, at(20)))
        r.move_completion(
            task, at(13).isoformat(), at(5, 18).isoformat(), now=now + timedelta(days=7)
        )
        assert _due(task) == at(12)


def test_a_move_gives_no_date_of_an_old_schedule_back():
    task = _skipped(at(5, 8))
    _done(task, at(6))
    task = models.merge_update(task, {"rrule": "FREQ=WEEKLY;BYDAY=TH"}, now=at(6))
    due = _due(task)
    r.move_completion(task, at(6).isoformat(), at(5, 18).isoformat(), now=at(6))
    assert _due(task) == due


def test_a_move_to_another_day_keeps_the_due_date():
    task = _skipped(at(5, 8))
    _done(task, at(7))
    r.move_completion(task, at(7).isoformat(), at(6).isoformat(), now=at(7))
    assert _due(task) == at(19)
    r.remove_completion(task, at(6).isoformat(), now=at(7))
    assert _due(task) == at(12)


def test_a_move_of_an_older_completion_onto_the_skipped_date_keeps_the_due_date():
    task = _mondays(at(1))
    old = at(1) - timedelta(hours=1)
    _done(task, old, now=old)  # For January 5.
    r.skip_occurrence(task, now=at(12, 8))
    assert _due(task) == at(19)
    r.move_completion(task, old.isoformat(), at(12, 18).isoformat(), now=at(13))
    assert _due(task) == at(19)
    r.remove_completion(task, at(12, 18).isoformat(), now=at(13))
    assert _due(task) == at(19)


def test_a_move_to_before_another_completion_gives_1_date_back():
    task = _skipped(at(5, 8))
    _done(task, at(6))
    _done(task, at(7))
    assert _due(task) == at(26)
    r.move_completion(task, at(7).isoformat(), at(5, 18).isoformat(), now=at(8))
    # The one on January 6 is still for the 12th.
    assert _due(task) == at(19)


def test_an_older_completion_does_not_bring_its_moves_back():
    task = _mondays()
    r.move_occurrence(task, at(5), at(6), now=at(1))
    entry = _done(task, at(8))
    assert entry[r.PRUNED_MOVES]
    r.skip_occurrence(task, now=at(12, 8))
    r.move_completion(task, at(8).isoformat(), at(12, 18).isoformat(), now=at(13))
    assert _due(task) == at(19)
    assert task["moved_occurrences"] == []


def test_a_move_off_the_skipped_date_keeps_the_due_date():
    task = _skipped(at(5, 8))
    _done(task, at(5, 18))
    r.defer(task, at(22), now=at(6))
    r.move_completion(task, at(5, 18).isoformat(), at(6).isoformat(), now=at(7))
    assert _due(task) == at(22)
    r.remove_completion(task, at(6).isoformat(), now=at(7))
    assert _due(task) == at(22)


def test_an_undo_after_a_move_off_the_skipped_date_keeps_a_later_snooze():
    task = _skipped(at(5, 8))
    _done(task, at(5, 18))
    r.move_completion(task, at(5, 18).isoformat(), at(6).isoformat(), now=at(7))
    r.defer(task, at(22), now=at(8))
    r.remove_completion(task, at(6).isoformat(), now=at(8))
    assert _due(task) == at(22)


# ── an import of the same dates again ────────────────────────────────────────


def test_an_import_keeps_what_the_log_knows_of_the_dates():
    task = _skipped(at(2, 8))
    _done(task, at(5, 18))
    _done(task, at(6))
    logs = [[dict(e) for e in task[key]] for key in ("completions", "skips")]
    task["skips"][0]["note"] = "old"
    tr.apply_history(
        task,
        [{"completed_at": at(5, 18).isoformat()}, {"completed_at": at(6).isoformat()}],
        [{"skipped_at": at(2, 8).isoformat()}],
        now=at(8),
    )
    assert [task["completions"], task["skips"]] == logs
    assert _due(task) == at(19)
    r.remove_completion(task, at(6).isoformat(), now=at(8))
    assert _due(task) == at(12)
    r.remove_completion(task, at(5, 18).isoformat(), now=at(8))
    assert _due(task) == at(12)


# ── other types ──────────────────────────────────────────────────────────────


def test_a_floating_task_counts_from_the_late_completion():
    task = models.build_task({"name": "x", "interval": 7, "unit": "days"}, now=at(1))
    r.skip_occurrence(task, now=at(5))
    assert task["skips"] == [{"ts": at(5).isoformat()}]
    _done(task, at(4), now=at(6))
    assert _due(task) == at(11)


# ── through the store ────────────────────────────────────────────────────────


@pytest.fixture
def monday(monkeypatch):
    """The store with the task, and a function that sets the clock."""
    monkeypatch.setattr(store_mod, "Store", _FakeStore)
    store = store_mod.HomeKeeperStore(_FakeHass())

    def clock(now):
        monkeypatch.setattr(
            store_mod,
            "dt_util",
            types.SimpleNamespace(**{**vars(store_mod.dt_util), "now": lambda: now}),
        )

    clock(at(1))
    task = _mondays()
    store._tasks[task["id"]] = task
    return store, task["id"], clock


def test_the_store_keeps_the_next_date_for_a_late_completion(monday):
    store, task_id, clock = monday
    clock(at(5, 8))
    _run(store.skip_task(task_id))
    clock(at(6))
    _run(store.complete_task(task_id, at(5, 18)))
    assert _due(store.get_task(task_id)) == at(12)
    _run(store.delete_completion(task_id, at(5, 18).isoformat()))
    assert _due(store.get_task(task_id)) == at(12)
    _run(store.complete_task(task_id))
    assert _due(store.get_task(task_id)) == at(19)
    _run(store.move_completion(task_id, at(6).isoformat(), at(5, 18).isoformat()))
    assert _due(store.get_task(task_id)) == at(12)


def test_a_to_do_tick_on_the_skipped_day_keeps_the_next_date_1_time(monday):
    store, task_id, clock = monday
    clock(at(5, 8))
    _run(store.skip_task(task_id))
    for minute, due in ((10, at(12)), (20, at(19))):
        clock(at(5, 18, minute))
        _run(store.complete_task(task_id, origin="home_keeper_todo_sync"))
        assert _due(store.get_task(task_id)) == due
