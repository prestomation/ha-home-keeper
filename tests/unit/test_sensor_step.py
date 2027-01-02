"""1 evaluation of a sensor task, and the preview of a meter value (``sensor_step``).

``test_meter_preview_stateful.py`` compares the preview with the real watcher. These
tests hold the exact rows, the memory between 2 evaluations, and which tasks are asked.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import hk_sensor_step as step
import pytest

NOW = datetime(2026, 6, 1, 12, tzinfo=timezone(timedelta(hours=-4)))
METER = "input_number.odometer"


def _usage(**extra) -> dict:
    return {"entity_id": METER, "mode": "usage", "target": 100, "baseline": 40, **extra}


def _limit(**extra) -> dict:
    return {
        "entity_id": METER,
        "mode": "threshold",
        "comparison": ">=",
        "value": 80,
        **extra,
    }


def _task(sensor: dict, **extra) -> dict:
    return {
        "id": "t",
        "name": "Task",
        "recurrence_type": "sensor",
        "enabled": True,
        "created": NOW.isoformat(),
        "next_due": None,
        "notes": "not for the dialog",
        "sensor": sensor,
        **extra,
    }


def _edge(task: dict, met: bool | None, crossed_at=None) -> step.Memory:
    return step.Memory(
        edge={
            "condition_met": met,
            "crossed_at": crossed_at,
            "condition": step.sensor_tasks.condition_fingerprint(task),
        }
    )


def _preview(tasks, value, memory=None, *, entity_id=METER, attribute=None):
    return step.preview(
        {task["id"]: task for task in tasks},
        lambda tid: (memory or {}).get(tid, step.Memory()),
        entity_id=entity_id,
        attribute=attribute,
        value=value,
        now=NOW,
    )


def _row(task, value, memory=None) -> dict:
    (row,) = _preview([task], value, {"t": memory} if memory else None)["tasks"]
    return row


# ── the rows ─────────────────────────────────────────────────────────────────
def test_a_row_has_the_use_and_only_the_fields_that_the_dialog_needs():
    task = _task(_usage())
    assert _row(task, 139) == {
        "task": {
            "id": "t",
            "name": "Task",
            "enabled": True,
            "recurrence_type": "sensor",
            "next_due": None,
            "sensor": task["sensor"],
        },
        "result": "none",
        "hold_seconds": None,
        "used": 99.0,
        "target": 100.0,
        "time_due": None,
    }
    row = _row(task, 140)
    assert (row["result"], row["used"]) == ("due", 100.0)


def test_a_threshold_row_has_no_use():
    row = _row(_task(_limit()), 79)
    assert (row["result"], row["used"], row["target"]) == ("none", None, None)
    assert _row(_task(_limit()), 80)["result"] == "due"


def test_a_low_value_shows_no_use_and_the_second_one_starts_again():
    task = _task(_usage())
    first = _row(task, 39)
    assert (first["result"], first["used"]) == ("low", 0.0)
    second = _row(task, 30, step.Memory(low=(39.0, NOW)))
    assert (second["result"], second["used"]) == ("restart", 0.0)
    back = _row(task, 50, step.Memory(low=(39.0, NOW)))
    assert (back["result"], back["used"]) == ("none", 10.0)


def test_a_due_task_stays_due_below_the_start_of_its_count():
    task = _task(_usage(), next_due=NOW.isoformat())
    assert _row(task, 39)["result"] == "none"
    assert _row(task, 30, step.Memory(low=(39.0, NOW)))["result"] == "none"


def test_a_task_with_no_start_takes_the_value_as_its_start():
    row = _row(_task(_usage(baseline=None)), 5000)
    assert (row["result"], row["used"]) == ("none", 0.0)


def test_both_limits_say_that_the_time_still_waits():
    every = {"interval": 1, "unit": "months"}
    both = _usage(also_every=every, combinator="all")
    row = _row(_task(both), 140)
    assert (row["result"], row["used"]) == ("time", 100.0)
    assert row["time_due"] == "2026-07-01T12:00:00-04:00"
    assert _row(_task(both), 139)["result"] == "none"
    due = _task(both, next_due=NOW.isoformat())
    assert _row(due, 140)["result"] == "none"
    for days, result in ((30, "time"), (31, "due")):
        old = _task(both, created=(NOW - timedelta(days=days)).isoformat())
        assert _row(old, 140)["result"] == result


def test_a_due_task_stays_due_or_completes_or_waits():
    due = NOW.isoformat()
    limit = {"kind": "limit", "next_due": due}
    task = _task(_limit(), next_due=due, due_cause=limit)
    assert _row(task, 70, _edge(task, True))["result"] == "none"
    clears = _task(_limit(clear_on_recover=True), next_due=due, due_cause=limit)
    assert _row(clears, 70, _edge(clears, True))["result"] == "complete"
    checked = {**limit, "check": "condition"}
    edited = _task(_limit(), next_due=due, due_cause=checked)
    assert _row(edited, 70)["result"] == "wait"
    assert _row(edited, 80)["result"] == "none"
    counted = _task(_usage(), next_due=due, due_cause=checked)
    assert _row(counted, 139)["result"] == "wait"


def test_a_hold_gives_the_seconds_that_are_left():
    task = _task(_limit(for_seconds=60))
    row = _row(task, 80, _edge(task, False))
    assert (row["result"], row["hold_seconds"]) == ("hold", 60)
    crossed = NOW - timedelta(seconds=19, milliseconds=500)
    row = _row(task, 80, _edge(task, True, crossed))
    assert (row["result"], row["hold_seconds"]) == ("hold", 41)


def test_a_longer_hold_after_an_edit_goes_on_from_the_due_date():
    since = (NOW - timedelta(seconds=20)).isoformat()
    cause = {"kind": "limit", "next_due": since, "check": "hold"}
    task = _task(_limit(for_seconds=60), next_due=since, due_cause=cause)
    row = _row(task, 80)
    assert (row["result"], row["hold_seconds"]) == ("hold", 40)


def test_a_task_that_is_turned_off_does_not_change():
    row = _row(_task(_usage(), enabled=False), 500)
    assert (row["result"], row["used"]) == ("none", 460.0)


def test_a_value_makes_the_entity_available():
    task = _task({"entity_id": METER, "mode": "availability", "clear_on_recover": True})
    assert _row(task, 1, _edge(task, False))["result"] == "none"
    task["next_due"] = NOW.isoformat()
    assert _row(task, 1, _edge(task, True))["result"] == "complete"


# ── which tasks ──────────────────────────────────────────────────────────────
def test_the_reply_has_the_tasks_of_the_entity_and_names_the_others():
    def named(tid, sensor, **extra):
        return _task(sensor, id=tid, name=tid.title(), **extra)

    state = {"entity_id": METER, "mode": "state", "state": "5"}
    other = {"entity_id": "sensor.x", "mode": "template"}
    tasks = [
        named("use", _usage()),
        named("attr", _usage(attribute="total")),
        named("empty", _limit(attribute="")),
        named("elsewhere", _usage(entity_id="sensor.x")),
        named("state", state),
        named("state_attr", {**state, "attribute": "total"}),
        named("off", state, enabled=False),
        named("reads", {**other, "template": f"{{{{ states('{METER}') }}}}"}),
        named("reads_not", {**other, "template": "{{ true }}"}),
        {"id": "fixed", "name": "Fixed", "recurrence_type": "fixed"},
    ]
    reply = _preview(tasks, 50)
    assert [row["task"]["id"] for row in reply["tasks"]] == ["use", "empty"]
    assert reply["others"] == [
        {"id": "state", "name": "State"},
        {"id": "reads", "name": "Reads"},
    ]
    reply = _preview(tasks, 50, attribute="total")
    assert [row["task"]["id"] for row in reply["tasks"]] == ["attr"]
    assert [row["id"] for row in reply["others"]] == ["state_attr", "reads"]
    assert _preview(tasks, 50, entity_id="sensor.none") == {"tasks": [], "others": []}


def test_a_task_that_cannot_be_evaluated_does_not_stop_the_others():
    broken = _task(_limit(comparison="near"), id="bad", name="Bad")
    reply = _preview([broken, _task(_usage())], 140)
    assert [row["result"] for row in reply["tasks"]] == ["due"]
    assert reply["others"] == [{"id": "bad", "name": "Bad"}]


# ── the memory ───────────────────────────────────────────────────────────────
def _evaluate(task, observed, memory, stamp=NOW) -> step.Step:
    return step.evaluate(task, observed=observed, stamp=stamp, memory=memory, now=NOW)


def test_the_same_report_does_not_confirm_a_low_value():
    task = _task(_usage())
    first = _evaluate(task, 30.0, step.Memory())
    assert (first.action, first.memory.low) == (None, (30.0, NOW))
    again = _evaluate(task, 30.0, first.memory)
    assert (again.action, again.memory.low) == (None, (30.0, NOW))
    later = _evaluate(task, 31.0, first.memory, NOW + timedelta(seconds=1))
    assert (later.action, later.baseline) == ("rebaseline", 31.0)
    assert later.memory == step.Memory()


def test_a_low_value_keeps_its_report_while_there_is_no_reading():
    task = _task(_usage(also_every={"interval": 1, "unit": "months"}))
    kept = _evaluate(task, None, step.Memory(low=(30.0, "old")), None)
    assert kept.memory.low == (30.0, "old")
    # A state with no report time counts as a new one.
    assert _evaluate(task, 31.0, kept.memory, None).action == "rebaseline"


def test_an_edit_retires_the_edge_state():
    task = _task(_limit())
    met = _edge(task, True)
    assert step.carried_edge(task, met.edge) == (True, None)
    assert _evaluate(task, 90.0, met).action is None
    edited = _task(_limit(value=85))
    assert step.carried_edge(edited, met.edge) == (False, None)
    assert _evaluate(edited, 90.0, met).action == "arm"
    assert step.carried_edge(task, None) == (False, None)


def test_only_an_unknown_baseline_is_unknown():
    task = _task(_limit())
    assert step.edge_unknown(task, _edge(task, None).edge) is True
    assert step.edge_unknown(task, _edge(task, False).edge) is False
    assert step.edge_unknown(task, None) is False
    assert step.edge_unknown(_task(_limit(value=1)), _edge(task, None).edge) is False


@pytest.mark.parametrize(
    ("sensor", "true", "false"),
    [
        (_limit(), 80.0, 79.0),
        ({"entity_id": METER, "mode": "state", "state": "on"}, "on", "off"),
        ({"entity_id": METER, "mode": "availability"}, "unavailable", "available"),
        ({"entity_id": METER, "mode": "template", "template": "x"}, True, False),
    ],
)
def test_each_mode_with_an_edge_keeps_the_condition(sensor, true, false):
    task = _task(sensor)
    before = _evaluate(task, false, step.Memory())
    assert (before.action, before.memory) == (None, _edge(task, False))
    after = _evaluate(task, true, before.memory)
    assert (after.action, after.memory) == ("arm", _edge(task, True))
