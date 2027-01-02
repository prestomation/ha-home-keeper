"""Automatic skip (#280): ``automatic_skip.py``, its input rules and the store.

The sequences with Done, snooze, move and undo are in ``test_recurrence_stateful.py``,
and the clock changes are in ``test_automatic_skip_properties.py``.
"""

from __future__ import annotations

import types
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

import hk_automatic_skip as automatic_skip
import hk_models as models
import hk_recurrence as r
import hk_transfer as transfer
import pytest
from test_store_consumable import _run, store, store_mod  # noqa: F401

TZ = ZoneInfo("America/New_York")
# Wednesday, January 6, 2027 at 19:00. The limit is Thursday at 09:00.
WED = datetime(2027, 1, 6, 19, tzinfo=TZ)
LIMIT = datetime(2027, 1, 7, 9, tzinfo=TZ)
WEEK = timedelta(days=7)
MINUTE = timedelta(minutes=1)


def _spec(**fields) -> dict:
    return {
        "name": "Take the bin out",
        "recurrence_type": "fixed",
        "rrule": "FREQ=WEEKLY",
        "anchor": (WED - 4 * WEEK).isoformat(),
        "automatic_skip": {"at": "09:00"},
        **fields,
    }


def _bin(**fields) -> dict:
    return models.build_task(_spec(**fields), now=WED - timedelta(hours=12))


def _due(task: dict) -> datetime:
    return datetime.fromisoformat(task["next_due"])


def _skip(task: dict, now: datetime) -> automatic_skip.LateSkip | None:
    """What the store does with the answer at *now*."""
    late = automatic_skip.due_to_skip(task, now=now)
    if late is not None:
        r.skip_occurrence(task, now=now, past=late.past)
    return late


# ── the limit ────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("date", "at", "limit"),
    [
        (WED, "09:00", LIMIT),
        (WED, "19:01", WED + MINUTE),
        (WED, "23:59", WED.replace(hour=23, minute=59)),
        # The due time itself is not after the due time.
        (WED, "19:00", WED + timedelta(days=1)),
        (WED, "00:00", datetime(2027, 1, 7, tzinfo=TZ)),
        # The clock skips 02:30 on March 14, and gives 01:30 2 times on November 7.
        (
            datetime(2027, 3, 13, 19, tzinfo=TZ),
            "02:30",
            datetime(2027, 3, 14, 3, 30, tzinfo=TZ),
        ),
        (
            datetime(2027, 11, 6, 19, tzinfo=TZ),
            "01:30",
            datetime(2027, 11, 7, 1, 30, tzinfo=TZ),
        ),
        (
            datetime(2027, 11, 7, 1, 45, tzinfo=TZ),
            "01:30",
            datetime(2027, 11, 8, 1, 30, tzinfo=TZ),
        ),
    ],
)
def test_the_limit_is_the_first_such_time_after_the_date(date, at, limit):
    assert automatic_skip.limit_after(date, at).timestamp() == limit.timestamp()


def test_the_limit_of_the_date_that_a_task_shows():
    assert automatic_skip.limit_of(_bin(), now=WED - timedelta(hours=12)) == LIMIT


@pytest.mark.parametrize(
    "fields",
    [
        {"automatic_skip": None},
        {"enabled": False},
        {"next_due": None},
        {"recurrence_type": "floating", "interval": 7, "unit": "days"},
        {"managed_by": {"integration": "glue", "completion_blocked": True}},
    ],
)
def test_a_task_that_never_skips_has_no_limit(fields):
    task = {**_bin(), **fields}
    assert automatic_skip.limit_of(task, now=LIMIT + WEEK) is None
    assert automatic_skip.due_to_skip(task, now=LIMIT + WEEK) is None


def test_a_task_with_no_enabled_key_has_a_limit():
    task = _bin()
    del task["enabled"]
    assert automatic_skip.limit_of(task, now=WED) == LIMIT


# ── the skip ─────────────────────────────────────────────────────────────────


def test_a_date_that_is_not_done_is_skipped_at_its_limit():
    task = _bin()
    assert _skip(task, LIMIT - MINUTE) is None
    assert _due(task) == WED
    assert _skip(task, LIMIT) == (LIMIT, WED)
    assert _due(task) == WED + WEEK
    assert _skip(task, LIMIT) is None


def test_done_before_the_limit_keeps_the_next_date():
    task = _bin()
    r.apply_completion(task, WED, now=WED + MINUTE)
    assert _skip(task, LIMIT) is None
    assert _due(task) == WED + WEEK


def test_a_long_stop_makes_1_skip():
    task = _bin()
    late = _skip(task, LIMIT + 3 * WEEK + MINUTE)
    # The entry names the limit of the date that the task showed.
    assert late.limit == LIMIT
    assert _due(task) == WED + 4 * WEEK
    assert len(task["skips"]) == 1


def test_a_later_date_exactly_at_its_limit_is_in_the_same_skip():
    task = _bin()
    _skip(task, LIMIT + WEEK)
    assert _due(task) == WED + 2 * WEEK
    assert automatic_skip.due_to_skip(task, now=LIMIT + WEEK) is None


def test_a_later_date_inside_its_limit_stays_open():
    # Each day at 19:00, and the computer was off from Wednesday to Friday at 20:00.
    # Thursday is past its limit, and Friday is not.
    task = _bin(rrule="FREQ=DAILY")
    friday = WED + timedelta(days=2)
    assert _skip(task, friday + timedelta(hours=1)) is not None
    assert _due(task) == friday


def test_a_limit_at_the_due_time_leaves_the_new_date():
    task = _bin(rrule="FREQ=DAILY", automatic_skip={"at": "19:00"})
    thursday = WED + timedelta(days=1)
    assert _skip(task, thursday) == (thursday, WED)
    assert _due(task) == thursday


def test_a_snooze_does_not_move_the_limit():
    task = _bin()
    snoozed = LIMIT + timedelta(hours=8)
    r.defer(task, snoozed, now=WED)
    assert automatic_skip.limit_of(task, now=WED) == LIMIT
    assert _skip(task, LIMIT) is not None
    assert _due(task) == WED + WEEK


def test_a_snooze_onto_a_later_date_keeps_that_date():
    # Wednesday is snoozed for 24 hours, so it is due on the date of Thursday. The
    # skip is of Wednesday only.
    task = _bin(rrule="FREQ=DAILY")
    thursday = WED + timedelta(days=1)
    r.defer(task, thursday, now=WED)
    assert _skip(task, LIMIT) == (LIMIT, WED)
    assert _due(task) == thursday


def test_a_snooze_of_1_week_makes_1_skip_only():
    """The snooze ends on the date that the skip gives, so that date is open then."""
    task = _bin()
    r.defer(task, WED + WEEK, now=WED - MINUTE)
    assert _skip(task, LIMIT) is not None
    assert _due(task) == WED + WEEK
    assert _skip(task, LIMIT + 5 * MINUTE) is None
    assert automatic_skip.limit_of(task, now=LIMIT) == LIMIT + WEEK


def test_an_old_snooze_date_is_open_when_the_schedule_gets_there():
    task = _bin()
    r.defer(task, WED + 2 * WEEK, now=WED - MINUTE)
    assert _skip(task, LIMIT) is not None
    assert _due(task) == WED + WEEK
    done = WED + WEEK
    r.apply_completion(task, done, now=done)
    assert _due(task) == WED + 2 * WEEK
    assert _skip(task, done + MINUTE) is None
    assert automatic_skip.limit_of(task, now=done) == LIMIT + 2 * WEEK


def test_an_undo_gives_back_a_snooze_onto_a_schedule_date():
    task = _bin()
    r.defer(task, WED + WEEK, now=WED - MINUTE)
    before = {k: task[k] for k in ("next_due", "due_cause", "deferred_from")}
    r.apply_completion(task, WED, now=WED)
    r.remove_completion(task, task["completions"][0]["ts"], now=WED)
    assert {k: task[k] for k in before} == before


def test_a_second_snooze_does_not_move_the_limit():
    """The first one ends on a date of the schedule, which has a limit of its own."""
    task = _bin()
    r.defer(task, WED + WEEK, now=WED)
    r.defer(task, WED + WEEK + timedelta(days=1), now=WED)
    assert automatic_skip.limit_of(task, now=WED) == LIMIT
    assert _skip(task, LIMIT) is not None
    assert _due(task) == WED + WEEK


def test_an_edit_of_the_schedule_time_keeps_the_date_of_a_snooze():
    task = _bin()
    r.defer(task, WED + WEEK, now=WED)
    later = (WED - 4 * WEEK).replace(hour=20).isoformat()
    task = models.merge_update(task, {"anchor": later}, now=WED)
    assert _due(task) == WED + WEEK
    assert automatic_skip.limit_of(task, now=WED) == LIMIT


def test_a_due_today_does_not_move_the_limit():
    task = _bin()
    monday = WED - timedelta(days=2)
    r.defer(task, monday, now=monday)
    assert automatic_skip.limit_of(task, now=monday) == LIMIT


def test_a_moved_date_moves_the_limit():
    task = _bin()
    friday = WED + timedelta(days=2)
    r.move_occurrence(task, WED, friday, now=WED - MINUTE)
    assert automatic_skip.limit_of(task, now=WED) == LIMIT + timedelta(days=2)
    assert _skip(task, LIMIT) is None
    assert _skip(task, LIMIT + timedelta(days=2)) is not None
    assert _due(task) == WED + WEEK


def test_a_skip_drops_the_old_moves():
    task = _bin()
    friday = WED + timedelta(days=2)
    r.move_occurrence(task, WED, friday, now=WED - MINUTE)
    assert len(task["moved_occurrences"]) == 1
    _skip(task, LIMIT + timedelta(days=2))
    _skip(task, LIMIT + WEEK)
    assert task["moved_occurrences"] == []


def test_a_date_with_no_record_of_its_schedule_date_stands_for_itself():
    # A store from an older version: a snooze with no ``deferred_from``.
    task = {**_bin(), "next_due": (WED + timedelta(hours=3)).isoformat()}
    assert automatic_skip.limit_of(task, now=WED) == LIMIT
    task["next_due"] = (WED + timedelta(hours=16)).isoformat()
    task[r.DEFERRED_FROM] = (WED - MINUTE).isoformat()
    assert automatic_skip.limit_of(task, now=WED) == LIMIT + timedelta(days=1)


def test_the_next_date_is_in_the_season():
    task = _bin(active_season=[{"start": "12-01", "end": "01-10"}])
    assert _skip(task, LIMIT) is not None
    assert _due(task) == datetime(2027, 12, 1, 19, tzinfo=TZ)


def test_a_rule_with_no_later_date_skips_nothing():
    task = {**_bin(), "rrule": "FREQ=YEARLY;BYMONTH=2;BYMONTHDAY=30"}
    assert automatic_skip.due_to_skip(task, now=LIMIT) is None


# ── the setting ──────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "at", ["09:00", "9:00", "09:00:00", " 09:00 ", time(9, 0, 30)], ids=str
)
def test_a_time_of_day_is_stored_in_1_form(at):
    assert _bin(automatic_skip={"at": at})["automatic_skip"] == {"at": "09:00"}


@pytest.mark.parametrize(
    "value", [{}, {"at": ""}, {"at": "24:00"}, {"at": "9"}, {"at": None}, "09:00", True]
)
def test_a_value_that_is_not_a_time_is_an_error(value):
    with pytest.raises(models.TaskValidationError, match="automatic_skip must be"):
        _bin(automatic_skip=value)
    with pytest.raises(models.TaskValidationError, match="automatic_skip must be"):
        models.merge_update(_bin(), {"automatic_skip": value}, now=WED)


def test_only_a_fixed_schedule_takes_the_setting():
    floating = {"name": "x", "interval": 1, "unit": "days"}
    with pytest.raises(models.TaskValidationError, match="fixed schedule"):
        models.build_task({**floating, "automatic_skip": {"at": "09:00"}}, now=WED)
    task = models.build_task({**floating, "automatic_skip": None}, now=WED)
    assert "automatic_skip" not in task
    with pytest.raises(models.TaskValidationError, match="fixed schedule"):
        models.merge_update(task, {"automatic_skip": {"at": "09:00"}}, now=WED)


def test_a_task_that_only_its_integration_completes_cannot_have_the_setting():
    owner = {
        "integration": "glue",
        "display_name": "Glue",
        "completion_blocked": True,
    }
    with pytest.raises(models.TaskValidationError, match="only its integration"):
        _bin(managed_by=owner)
    task = _bin(managed_by=owner, automatic_skip=None)
    with pytest.raises(models.TaskValidationError, match="only its integration"):
        models.merge_update(task, {"automatic_skip": {"at": "09:00"}}, now=WED)


def test_an_edit_changes_or_removes_the_setting_and_no_date():
    task = _bin()
    r.defer(task, WED + timedelta(hours=1), now=WED)
    renamed = models.merge_update(task, {"name": "Bin"}, now=WED)
    assert renamed["automatic_skip"] == {"at": "09:00"}
    later = models.merge_update(task, {"automatic_skip": {"at": "10:30"}}, now=WED)
    assert later["automatic_skip"] == {"at": "10:30"}
    off = models.merge_update(task, {"automatic_skip": None}, now=WED)
    assert "automatic_skip" not in off
    assert {t["next_due"] for t in (renamed, later, off)} == {task["next_due"]}


def test_a_new_recurrence_type_removes_the_setting():
    update = {"recurrence_type": "floating", "interval": 1, "unit": "weeks"}
    assert "automatic_skip" not in models.merge_update(_bin(), update, now=WED)


def test_the_integration_can_lock_the_setting():
    owner = {
        "integration": "glue",
        "display_name": "Glue",
        "locked_fields": ["automatic_skip"],
    }
    task = _bin(managed_by=owner)
    kept = models.merge_update(task, {"automatic_skip": None}, now=WED)
    assert kept["automatic_skip"] == {"at": "09:00"}


# ── the record of the skip ───────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("value", "kept"),
    [
        (LIMIT.isoformat(), True),
        (None, False),
        ("", False),
        ("soon", False),
        (9, False),
        ("2027-01-07T09:00:00", False),
        ("9000-01-07T09:00:00+00:00", False),
    ],
)
def test_only_a_date_is_read_from_a_skip(value, kept):
    record = automatic_skip.log_record({"ts": LIMIT.isoformat(), "not_done_by": value})
    assert record == ({"not_done_by": value} if kept else {})


def test_the_setting_and_the_record_travel_in_a_file():
    task = _bin()
    late = automatic_skip.due_to_skip(task, now=LIMIT)
    metadata = {"not_done_by": late.limit.isoformat()}
    r.skip_occurrence(task, now=LIMIT, metadata=metadata, past=late.past)
    text = transfer.document_to_yaml(transfer.build_document([task], [], now=LIMIT))
    plan = transfer.plan_import(text, tasks={}, assets={}, now=LIMIT)
    assert plan.ok
    assert not plan.problems
    (record,) = plan.records
    assert record.payload["automatic_skip"] == {"at": "09:00"}
    assert record.payload["skips"] == task["skips"]
    assert record.payload["skips"][0]["not_done_by"] == LIMIT.isoformat()


@pytest.mark.parametrize(
    ("log", "value"),
    [("skips", "soon"), ("history", LIMIT.isoformat())],
)
def test_a_record_that_is_not_read_is_named(log, value):
    when = {"skips": "skipped_at", "history": "completed_at"}[log]
    entry = {when: LIMIT.isoformat(), "not_done_by": value}
    document = transfer.build_document([], [], now=LIMIT)
    document["tasks"] = [{**_spec(), log: [entry]}]
    plan = transfer.plan_import(document, tasks={}, assets={}, now=LIMIT)
    assert plan.ok
    assert [p.path for p in plan.problems] == [f"tasks[0].{log}[0].not_done_by"]


# ── the store ────────────────────────────────────────────────────────────────


@pytest.fixture
def at(monkeypatch):
    """Set the clock of the store."""

    def _set(now: datetime) -> None:
        fields = {**vars(store_mod.dt_util), "now": lambda: now}
        monkeypatch.setattr(store_mod, "dt_util", types.SimpleNamespace(**fields))

    return _set


def _skipped(store) -> list[dict]:  # noqa: F811
    return store._hass.bus.of("home_keeper_task_skipped")


def test_the_store_skips_each_late_task_1_time(store, at):  # noqa: F811
    at(WED - timedelta(hours=12))
    late = _run(store.add_task(_spec()))["id"]
    other = _run(store.add_task(_spec(name="Plants", automatic_skip=None)))["id"]
    off = _run(store.add_task(_spec(name="Off", enabled=False)))["id"]
    at(LIMIT + MINUTE)
    _run(store.skip_late_tasks())
    _run(store.skip_late_tasks())
    (event,) = _skipped(store)
    assert event["task_id"] == late
    assert event["origin"] == "automatic_skip"
    assert event["ts"] == (LIMIT + MINUTE).isoformat()
    task = store.get_task(late)
    assert task["skips"] == [
        {"ts": (LIMIT + MINUTE).isoformat(), "not_done_by": LIMIT.isoformat()}
    ]
    assert _due(task) == WED + WEEK
    assert task["completions"] == []
    assert task["last_completed"] is None
    for task_id in (other, off):
        assert _due(store.get_task(task_id)) == WED
        assert store.get_task(task_id)["skips"] == []


def test_an_edit_of_the_note_keeps_the_record(store, at):  # noqa: F811
    at(WED - timedelta(hours=12))
    task_id = _run(store.add_task(_spec()))["id"]
    at(LIMIT)
    _run(store.skip_late_tasks())
    _run(store.update_skip(task_id, LIMIT.isoformat(), {"note": "Away"}))
    (entry,) = store.get_task(task_id)["skips"]
    assert entry["note"] == "Away"
    assert entry["not_done_by"] == LIMIT.isoformat()


def test_a_skip_by_hand_has_no_limit_and_passes_all_dates(store, at):  # noqa: F811
    at(WED - timedelta(hours=12))
    task_id = _run(store.add_task(_spec(rrule="FREQ=DAILY")))["id"]
    at(WED + timedelta(days=2, hours=1))
    _run(store.skip_task(task_id))
    task = store.get_task(task_id)
    assert "not_done_by" not in task["skips"][0]
    assert _due(task) == WED + timedelta(days=3)
