"""Why a task is due, and when an edit of its limit takes the due date away."""

from __future__ import annotations

import copy
from datetime import datetime, timedelta, timezone

import hk_due_cause as dc
import hk_models as models
import hk_reconcile as rc
import hk_recurrence as r
import hk_sensor_tasks as sensor_tasks
import pytest

TZ = timezone(timedelta(hours=-8))
NOW = datetime(2026, 3, 2, 12, tzinfo=TZ)
DUE = (NOW - timedelta(hours=1)).isoformat()

THRESHOLD = {
    "entity_id": "sensor.h",
    "mode": "threshold",
    "comparison": ">=",
    "value": 30,
}
USAGE = {"entity_id": "sensor.m", "mode": "usage", "target": 100, "baseline": 0}


def _task(sensor=THRESHOLD, *, due=DUE, cause="limit", **extra):
    task = models.build_task(
        {"name": "x", "recurrence_type": "sensor", "sensor": dict(sensor)}, now=NOW
    )
    task["next_due"] = due
    if cause and due:
        dc.set_cause(task, cause)
    return {**task, **extra}


# ── the reason ───────────────────────────────────────────────────────────────


def test_a_cause_counts_only_for_its_own_date():
    task = _task()
    assert task[dc.DUE_CAUSE] == {"kind": "limit", "next_due": DUE}
    assert dc.cause_of(task) == "limit"
    task["next_due"] = NOW.isoformat()  # An older version moved the date.
    assert dc.cause_of(task) is None
    task["next_due"] = None
    assert dc.cause_of(task) is None


@pytest.mark.parametrize(
    "stored", [None, "limit", {}, {"next_due": DUE}, {"kind": 5, "next_due": DUE}]
)
def test_a_damaged_cause_reads_as_unknown(stored):
    task = _task(cause=None, **{dc.DUE_CAUSE: stored})
    assert dc.cause_of(task) is None
    assert dc.pending_check(task) is None
    assert dc.clear_check(task) is False


def test_a_dormant_task_with_an_empty_cause_has_no_reason():
    task = {"next_due": None, dc.DUE_CAUSE: {"kind": "limit", "next_due": None}}
    assert dc.cause_of(task) is None


def test_a_snooze_keeps_the_reason():
    task = _task()
    r.defer(task, NOW + timedelta(days=1), now=NOW)
    assert dc.cause_of(task) == "limit"


def test_a_snooze_does_not_give_a_stale_reason_a_new_date():
    task = _task()
    task["next_due"] = NOW.isoformat()
    r.defer(task, NOW + timedelta(days=1), now=NOW)
    assert dc.cause_of(task) is None


def test_follow_needs_an_old_date():
    task = {"next_due": DUE, dc.DUE_CAUSE: {"kind": "limit", "next_due": None}}
    dc.follow(task, None)
    assert dc.cause_of(task) is None


def test_an_undo_puts_the_reason_back():
    task = _task()
    r.apply_completion(task, NOW, now=NOW)
    assert dc.cause_of(task) is None
    r.remove_completion(task, NOW.isoformat(), now=NOW)
    assert (task["next_due"], dc.cause_of(task)) == (DUE, "limit")


def test_adopt_limit_keeps_a_known_reason_and_a_dormant_task():
    asked = _task(cause="request")
    dc.adopt_limit(asked)
    assert dc.cause_of(asked) == "request"
    dormant = _task(due=None)
    dc.adopt_limit(dormant)
    assert dc.DUE_CAUSE not in dormant
    old = _task(cause=None)
    dc.adopt_limit(old)
    assert dc.cause_of(old) == "limit"


def test_release_takes_the_date_and_the_reason():
    task = _task()
    dc.release(task)
    assert task["next_due"] is None
    assert dc.DUE_CAUSE not in task
    dc.release(task)  # A second release does nothing.


# ── an edit asks for 1 check ─────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("change", "check"),
    [
        ({"value": 50}, "condition"),
        ({"comparison": ">"}, "condition"),
        ({"entity_id": "sensor.other"}, "condition"),
        ({"value": 50, "for_seconds": 60}, "condition"),
        ({"for_seconds": 60}, "hold"),
        ({"clear_on_recover": True}, None),
        ({}, None),
    ],
)
@pytest.mark.parametrize("cause", ["limit", None])
def test_only_an_edit_of_the_limit_asks_for_a_check(change, check, cause):
    task = _task(cause=cause)
    edited = models.merge_update(
        task, {"name": "y", "sensor": {**THRESHOLD, **change}}, now=NOW
    )
    assert dc.pending_check(edited) == check
    assert edited["next_due"] == DUE
    # The stored task is not changed in place.
    assert dc.pending_check(task) is None


def test_a_shorter_hold_asks_for_no_check():
    task = _task({**THRESHOLD, "for_seconds": 60})
    edited = models.merge_update(task, {"sensor": dict(THRESHOLD)}, now=NOW)
    assert dc.pending_check(edited) is None


def test_a_requested_task_gets_no_check():
    edited = models.merge_update(
        _task(cause="request"), {"sensor": {**THRESHOLD, "value": 50}}, now=NOW
    )
    assert dc.pending_check(edited) is None
    assert dc.cause_of(edited) == "request"


def test_an_edit_of_a_dormant_task_that_was_never_due_stores_nothing():
    edited = models.merge_update(
        _task(due=None), {"sensor": {**THRESHOLD, "value": 50}}, now=NOW
    )
    assert dc.DUE_CAUSE not in edited


def test_an_edit_after_a_done_is_checked_when_the_done_is_undone():
    task = _task()
    r.apply_completion(task, NOW, now=NOW)
    task = models.merge_update(task, {"sensor": {**THRESHOLD, "value": 50}}, now=NOW)
    assert dc.pending_check(task) is None
    r.remove_completion(task, NOW.isoformat(), now=NOW)
    assert dc.pending_check(task) == "condition"


def test_a_type_change_drops_the_reason():
    edited = models.merge_update(
        _task(),
        {"recurrence_type": "floating", "interval": 7, "unit": "days"},
        now=NOW,
    )
    assert dc.DUE_CAUSE not in edited


def test_mark_edited_ignores_what_is_not_a_sensor_block():
    task = _task()
    dc.mark_edited(task, None, {**THRESHOLD, "value": 50})
    dc.mark_edited(task, THRESHOLD, None)
    assert dc.pending_check(task) is None
    other = {**task, "recurrence_type": "triggered"}
    dc.mark_edited(other, THRESHOLD, {**THRESHOLD, "value": 50})
    assert dc.pending_check(other) is None


def test_an_unknown_check_is_no_check():
    task = _task()
    task[dc.DUE_CAUSE]["check"] = "later"
    assert dc.pending_check(task) is None


def test_clear_check_keeps_the_reason():
    task = _task()
    task[dc.DUE_CAUSE]["check"] = "condition"
    assert dc.clear_check(task) is True
    assert task[dc.DUE_CAUSE] == {"kind": "limit", "next_due": DUE}
    assert dc.clear_check(task) is False


# ── the check of a condition ─────────────────────────────────────────────────


def _edited(sensor, *, due=DUE, **change):
    return models.merge_update(
        _task(sensor, due=due), {"sensor": {**sensor, **change}}, now=NOW
    )


def _threshold(task, reading, *, prev=False, now=NOW):
    return sensor_tasks.evaluate_threshold(
        task, reading=reading, condition_met_prev=prev, crossed_at=None, now=now
    )


@pytest.mark.parametrize("clear", [False, True])
# ``None`` is a restart directly after the edit: the watcher knows no earlier reading.
@pytest.mark.parametrize("prev", [False, True, None])
def test_a_higher_limit_releases_the_task_and_never_clears_it(clear, prev):
    task = _edited({**THRESHOLD, "clear_on_recover": clear}, value=50)
    assert _threshold(task, 35, prev=prev) == {
        "action": "release",
        "condition_met": False,
        "crossed_at": None,
        "hold_due_at": None,
    }


@pytest.mark.parametrize("prev", [False, True, None])
def test_a_limit_that_is_still_reached_keeps_the_task(prev):
    task = _edited(THRESHOLD, value=33)
    assert _threshold(task, 35, prev=prev) == {
        "action": "keep",
        "condition_met": True,
        "crossed_at": None,
        "hold_due_at": None,
    }


def test_no_reading_leaves_the_check_for_later():
    task = _edited(THRESHOLD, value=50)
    assert _threshold(task, None)["action"] is None
    assert dc.pending_check(task) == "condition"


def test_a_longer_hold_goes_on_from_the_due_date():
    task = _edited(THRESHOLD, for_seconds=7200)  # The task came due 1 hour ago.
    crossed = NOW - timedelta(hours=1)
    assert _threshold(task, 35) == {
        "action": "release",
        "condition_met": True,
        "crossed_at": crossed,
        "hold_due_at": crossed + timedelta(hours=2),
    }
    assert _threshold(task, 20)["action"] == "release"
    assert _threshold(task, 20)["crossed_at"] is None


def test_a_longer_hold_that_is_over_keeps_the_task():
    assert _threshold(_edited(THRESHOLD, for_seconds=3600), 35)["action"] == "keep"
    assert _threshold(_edited(THRESHOLD, for_seconds=3601), 35)["action"] == "release"


def test_a_longer_hold_keeps_a_snoozed_task():
    later = (NOW + timedelta(seconds=1)).isoformat()
    task = _edited(THRESHOLD, due=later, for_seconds=60)
    assert _threshold(task, 35)["action"] == "keep"
    at_now = _edited(THRESHOLD, due=NOW.isoformat(), for_seconds=60)
    assert _threshold(at_now, 35)["action"] == "release"


def test_a_snoozed_task_goes_away_when_its_limit_is_not_reached():
    later = (NOW + timedelta(days=3)).isoformat()
    assert _threshold(_edited(THRESHOLD, due=later, value=50), 35)["action"] == (
        "release"
    )


def test_a_requested_task_clears_only_on_a_real_recovery():
    task = _task({**THRESHOLD, "clear_on_recover": True}, cause="request")
    assert _threshold(task, 20, prev=False)["action"] is None
    assert _threshold(task, 20, prev=None)["action"] is None
    assert _threshold(task, 20, prev=True)["action"] == "clear"
    limit = _task({**THRESHOLD, "clear_on_recover": True})
    assert _threshold(limit, 20, prev=False)["action"] == "clear"


# ── the check of a meter ─────────────────────────────────────────────────────


def _usage(task, reading, *, now=NOW, candidate=None):
    return sensor_tasks.evaluate_usage(
        task, reading=reading, reset_candidate=candidate, now=now
    )


def test_a_higher_target_releases_the_meter_task():
    assert _usage(_edited(USAGE, target=500), 150) == {
        "action": "release",
        "reset_candidate": None,
    }
    assert _usage(_edited(USAGE, target=150), 150)["action"] == "keep"
    # With no edit, a reading below the target never takes the date away.
    assert _usage(_task(USAGE), 99)["action"] is None


def test_a_dip_of_the_meter_leaves_the_check_for_later():
    task = _edited({**USAGE, "baseline": 100}, target=500)
    assert _usage(task, 0) == {"action": None, "reset_candidate": 0}


@pytest.mark.parametrize(
    ("combinator", "days", "reading", "action"),
    [
        ("any", 40, None, "keep"),  # The time limit decides with no reading.
        ("any", 1, None, None),
        ("any", 1, 50, "release"),
        ("all", 40, None, None),
        ("all", 1, None, "release"),
        ("all", 40, 150, "keep"),
        ("all", 40, 50, "release"),
    ],
)
def test_a_meter_with_a_time_limit(combinator, days, reading, action):
    sensor = {
        **USAGE,
        "target": 40,
        "also_every": {"interval": 1, "unit": "months"},
        "combinator": combinator,
    }
    task = _edited(sensor, target=100)
    assert _usage(task, reading, now=NOW + timedelta(days=days))["action"] == action


# ── counted wear items ───────────────────────────────────────────────────────


def _counted(uses=3, target=3, *, due=DUE, cause="limit", **part):
    part = {
        "id": "p1",
        "name": "DWR",
        "type": "wear",
        "replace_interval": target,
        "replace_unit": "uses",
        "replace_also_every": None,
        "last_replaced": None,
        "action": "replace",
        "use_noun": "wear",
        "use_task_name": "",
        **part,
    }
    assets = {"a1": {"id": "a1", "name": "Jacket", "parts": [part]}}
    tasks, _changed = rc.reconcile_part_tasks(assets, {}, now=NOW)
    by_role = {rc.part_role(task): task for task in tasks.values()}
    for i in range(uses):
        at = NOW - timedelta(days=uses - i)
        r.apply_completion(by_role["use"], at, now=at)
    replace = by_role["replace"]
    replace["next_due"] = due
    if cause and due:
        dc.set_cause(replace, cause)
    return assets, tasks, replace


def _released(assets, tasks):
    return rc.replacements_to_release(assets, tasks, now=NOW)


def test_a_counted_item_is_released_when_its_limit_is_not_reached():
    assets, tasks, replace = _counted(uses=2)
    assert _released(assets, tasks) == [replace["id"]]
    assert _released(*_counted(uses=3)[:2]) == []


@pytest.mark.parametrize("kept", [{"cause": "request"}, {"cause": None}, {"due": None}])
def test_only_the_limit_releases_a_counted_item(kept):
    assert _released(*_counted(uses=2, **kept)[:2]) == []


def test_a_disabled_counted_item_keeps_its_date():
    assets, tasks, replace = _counted(uses=2)
    replace["enabled"] = False
    assert _released(assets, tasks) == []


def _edited_part(assets, tasks, **change):
    before = assets["a1"]
    after = {**before, "parts": [{**before["parts"][0], **change}]}
    return list(rc.clear_unreached_limits(before, after, tasks, now=NOW).values())


def test_an_edit_releases_an_old_due_item_that_its_old_limit_made_due():
    assets, tasks, replace = _counted(cause=None)
    [cleared] = _edited_part(assets, tasks, replace_interval=250)
    assert cleared["next_due"] is None
    assert replace["next_due"] is not None


def test_an_edit_keeps_an_old_due_item_that_its_old_limit_did_not_make_due():
    assets, tasks, _replace = _counted(uses=2, cause=None)
    assert _edited_part(assets, tasks, replace_interval=250) == []
    # With a stored reason, the old limit is not a question.
    assets, tasks, _replace = _counted(uses=2)
    [cleared] = _edited_part(assets, tasks, replace_interval=250)
    assert "due_cause" not in cleared


def test_an_edit_keeps_a_dormant_or_requested_item():
    for kept in ({"due": None}, {"cause": "request"}):
        assets, tasks, _replace = _counted(**kept)
        assert _edited_part(assets, tasks, replace_interval=9) == []


@pytest.mark.parametrize(
    ("kind", "stays"), [("request", True), ("limit", False), (None, False)]
)
def test_a_paused_task_keeps_only_a_request_after_a_new_limit(kind, stays):
    """The new limit is not reached, and the old limits are gone."""
    due = NOW.isoformat()

    def task(role):
        part = {"asset_id": "a1", "part_id": "p1", "role": role}
        return {
            "id": role,
            "enabled": False,
            "completions": [],
            "skips": [],
            "source": {"part": part},
        }

    replace = {**task("replace"), "next_due": due}
    if kind:
        replace["due_cause"] = {"kind": kind, "next_due": due}
    tasks = {"replace": replace, "use": {**task("use"), "next_due": None}}
    stored = copy.deepcopy(tasks)
    old = {"id": "p1", "type": "wear", "replace_interval": None}
    new = {**old, "replace_interval": 5, "replace_unit": "uses"}
    resumed = rc.resume_part_tasks(
        {"id": "a1", "parts": [old]}, {"id": "a1", "parts": [new]}, tasks, now=NOW
    )
    assert tasks == stored
    assert resumed["replace"]["enabled"] is True
    assert (resumed["replace"]["next_due"] == due) is stays
    assert ("due_cause" in resumed["replace"]) is stays
