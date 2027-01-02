"""What an edit of a sensor definition does to a due task, in the pure core.

``test_definition_edit_stateful.py`` drives the same rule through the store and the
watcher.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import hk_sensor_tasks as s
import pytest

NOW = datetime(2026, 3, 1, 12, tzinfo=UTC)


def _task(**sensor):
    base = {"entity_id": "sensor.probe", "mode": "threshold", "comparison": ">"}
    return {"recurrence_type": "sensor", "sensor": {**base, "value": 30, **sensor}}


def _due_by_limit(**sensor):
    due = NOW.isoformat()
    cause = {"kind": "limit", "next_due": due}
    return {**_task(**sensor), "next_due": due, "due_cause": cause}


AUTO = {"clear_on_recover": True}
METER = {"mode": "usage", "target": 5}


# ── the definition ───────────────────────────────────────────────────────────
@pytest.mark.parametrize(
    "change",
    [
        {"entity_id": "sensor.other"},
        {"attribute": "level"},
        {"mode": "usage"},
        {"comparison": "<"},
        {"value": 50},
        {"state": "on"},
        {"not_state": "on"},
        {"template": "{{ true }}"},
        {"target": 100},
        {"also_every": {"interval": 1, "unit": "months"}},
        {"combinator": "all"},
        {"clear_on_recover": True},
    ],
)
def test_each_field_that_decides_the_due_state_is_in_the_definition(change):
    assert s.definition(_task(**change)) != s.definition(_task())


@pytest.mark.parametrize(
    "change", [{"baseline": 12}, {"for_seconds": 60}, {"clear_on_recover": False}]
)
def test_progress_and_the_hold_are_not_in_the_definition(change):
    assert s.definition(_task(**change)) == s.definition(_task())


def test_a_task_of_another_type_has_an_empty_definition():
    floating = {**_task(**AUTO, target=1), "recurrence_type": "floating"}
    assert s.definition(floating) == ((None,) * 8, None, None, None, False)


def test_auto_clears_reads_the_binding_of_a_sensor_task_only():
    assert s.auto_clears(_task(**AUTO)) is True
    assert s.auto_clears(_task()) is False
    assert s.auto_clears({**_task(**AUTO), "recurrence_type": "floating"}) is False


# ── the decision ─────────────────────────────────────────────────────────────
@pytest.mark.parametrize(
    ("before", "after", "was_met", "is_met", "ends"),
    [
        # Auto-clear: the new condition must be true now.
        (_task(**AUTO), _task(value=50, **AUTO), True, False, True),
        (_task(**AUTO), _task(value=50, **AUTO), False, False, True),
        (_task(**AUTO), _task(value=50, **AUTO), True, True, False),
        (_task(**AUTO), _task(value=50, **AUTO), None, None, False),
        (_task(**AUTO), _task(value=50, **AUTO), True, None, False),
        # Only Auto-clear changed: the condition is the one that made the task due.
        (_task(), _task(**AUTO), None, None, False),
        (_task(), _task(**AUTO), False, False, True),
        (_task(), _task(**AUTO), True, True, False),
        # No Auto-clear: the user completes the task, unless the edit ended it.
        (_task(), _task(value=50), True, False, True),
        (_task(), _task(value=50), False, False, False),
        (_task(), _task(value=50), None, False, False),
        (_task(), _task(value=50), True, None, False),
        (_task(), _task(value=50), True, True, False),
        # Auto-clear was on, so the task was due for a true condition.
        (_task(**AUTO), _task(value=50), None, False, True),
        (_task(**AUTO), _task(value=50), None, None, False),
        # A meter does not go back to normal, so the edit always decides, if the
        # limit made the task due. An older version stored no reason.
        (_due_by_limit(**METER), _task(**{**METER, "target": 9}), False, False, True),
        (_due_by_limit(**METER), _task(**{**METER, "target": 9}), None, False, True),
        (_due_by_limit(**METER), _task(**{**METER, "target": 9}), True, True, False),
        (_task(**METER), _task(**{**METER, "target": 9}), False, False, False),
        (_task(**METER), _task(**{**METER, "target": 9}), True, False, True),
    ],
)
def test_edit_ends_due(before, after, was_met, is_met, ends):
    assert s.edit_ends_due(before, after, was_met=was_met, is_met=is_met) is ends


# ── the condition of a usage meter ───────────────────────────────────────────
def _meter(baseline=100.0, *, months_ago=None, combinator="any"):
    sensor = {"entity_id": "sensor.probe", "mode": "usage", "target": 50.0}
    if baseline is not None:
        sensor["baseline"] = baseline
    if months_ago is not None:
        sensor["also_every"] = {"interval": 1, "unit": "months"}
        sensor["combinator"] = combinator
    created = NOW - timedelta(days=31 * (months_ago or 0))
    return {
        "recurrence_type": "sensor",
        "sensor": sensor,
        "created": created.isoformat(),
    }


@pytest.mark.parametrize(
    ("task", "reading", "met"),
    [
        (_meter(), 149.0, False),
        (_meter(), 150.0, True),
        (_meter(), None, None),
        (_meter(baseline=None), 500.0, False),
        # The time backstop, not due and due.
        (_meter(months_ago=0), 149.0, False),
        (_meter(months_ago=0), 150.0, True),
        (_meter(months_ago=0), None, None),
        (_meter(months_ago=2), 149.0, True),
        (_meter(months_ago=2), None, True),
        (_meter(months_ago=0, combinator="all"), 150.0, False),
        (_meter(months_ago=0, combinator="all"), None, False),
        (_meter(months_ago=2, combinator="all"), 149.0, False),
        (_meter(months_ago=2, combinator="all"), 150.0, True),
        (_meter(months_ago=2, combinator="all"), None, None),
    ],
)
def test_usage_condition(task, reading, met):
    assert s.usage_condition(task, reading=reading, now=NOW) is met


def test_the_time_backstop_is_due_at_its_exact_moment():
    task = _meter(months_ago=2)
    due = s.backstop_due(task, task["sensor"], tz=UTC)
    assert s.usage_condition(task, reading=None, now=due) is True
