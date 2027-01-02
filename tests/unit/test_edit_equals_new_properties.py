"""An edit gives the task that a new one with the same history would be.

A due date is stored, so an edit can leave a date that only the old definition explains.
Each case makes a task with definition A, plays a history and edits it to B. It also
makes a task with B and plays the same history. Both must agree on the due date.

* ``FIELDS`` names every field that ``models.merge_update`` accepts. A new field with no
  row fails, so nobody adds one without an answer to "does it move the due date?".
* ``_is_right`` names each decision that makes the 2 tasks differ on purpose.

Run just these: `pytest tests/unit -m property`.
"""

from __future__ import annotations

import ast
import copy
import inspect
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import hk_due_cause as dc
import hk_lifecycle as lifecycle
import hk_models as models
import hk_reconcile as rc
import hk_recurrence as r
import hk_sensor_tasks as sensor_tasks
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

pytestmark = pytest.mark.property

TZ = ZoneInfo("America/Los_Angeles")
START = datetime(2026, 3, 2, 12, tzinfo=TZ)

DEFINITION = "it decides the due date, so a case edits it"
DECISION = "the user gives a new date, so the old history does not count"
NO_EFFECT = "it does not move the due date"

FIELDS = {
    "interval": DEFINITION,
    "unit": DEFINITION,
    "freq": DEFINITION,  # The old spelling of ``rrule``.
    "rrule": DEFINITION,
    "anchor": DEFINITION,
    "active_season": DEFINITION,
    "sensor": DEFINITION,
    "due": DECISION,
    "recurrence_type": DECISION,
    "moved_occurrences": DECISION,
    "snooze_hours": NO_EFFECT,
    "automatic_skip": NO_EFFECT,
    "name": NO_EFFECT,
    "notes": NO_EFFECT,
    "steps": NO_EFFECT,
    "device_id": NO_EFFECT,
    "area_id": NO_EFFECT,
    "enabled": NO_EFFECT,
    "completion_detail": NO_EFFECT,
    "completion_required_fields": NO_EFFECT,
    "labels": NO_EFFECT,
    "card_links": NO_EFFECT,
    "task_chips": NO_EFFECT,
    "external_id": NO_EFFECT,
    "tag_id": NO_EFFECT,
    "require_tag_scan": NO_EFFECT,
}


def _accepted_fields() -> set[str]:
    """Each key that the source of ``merge_update`` reads from *updates*."""
    found: set[str] = set()
    for node in ast.walk(ast.parse(inspect.getsource(models.merge_update))):
        key = None
        if isinstance(node, ast.Compare) and isinstance(node.ops[0], ast.In):
            if getattr(node.comparators[0], "id", None) == "updates":
                key = node.left
        elif isinstance(node, ast.Subscript):
            if getattr(node.value, "id", None) == "updates":
                key = node.slice
        elif (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and getattr(node.func.value, "id", None) == "updates"
            and node.args
        ):
            key = node.args[0]
        if isinstance(key, ast.Constant) and isinstance(key.value, str):
            found.add(key.value)
        elif isinstance(
            key, ast.Attribute
        ):  # Such as ``automatic_skip.AUTOMATIC_SKIP``.
            found.add(getattr(getattr(models, key.value.id), key.attr))
    return found


def test_each_field_of_an_edit_has_a_class():
    assert _accepted_fields() == set(FIELDS)


# ── schedules ────────────────────────────────────────────────────────────────

_SUMMER = [{"start": "04-01", "end": "10-31"}]
_FLOATING = st.builds(
    lambda every, season: {
        "name": "x",
        "recurrence_type": "floating",
        "interval": every[0],
        "unit": every[1],
        "active_season": season,
    },
    st.sampled_from([(7, "days"), (30, "days"), (1, "months"), (6, "months")]),
    st.sampled_from([None, _SUMMER]),
)
_FIXED = st.builds(
    lambda rule, hour, season: {
        "name": "x",
        "recurrence_type": "fixed",
        "rrule": rule,
        "anchor": (START.replace(hour=hour) - timedelta(days=14)).isoformat(),
        "active_season": season,
    },
    st.sampled_from(["FREQ=DAILY", "FREQ=WEEKLY", "FREQ=MONTHLY"]),
    st.sampled_from([7, 18]),
    st.sampled_from([None, _SUMMER]),
)
_DEFINITIONS = {"floating": _FLOATING, "fixed": _FIXED}


def _play_schedule(task: dict, actions: tuple[str, ...], hours: list[int]) -> datetime:
    now = START
    for action, wait in zip(actions, hours, strict=False):
        now += timedelta(hours=wait)
        if action == "done":
            r.apply_completion(task, now, now=now)
        elif action == "skip":
            r.skip_occurrence(task, now=now)
        elif action == "snooze":
            r.defer(task, r.snooze_from(task, now) + timedelta(days=2), now=now)
        elif action == "undo":
            r.remove_completion(task, task["completions"][-1]["ts"], now=now)
    return now + timedelta(hours=1)


def _is_right(field: str, actions: tuple[str, ...], drawn: tuple) -> bool:
    """Whether an edit of *field* gives the due date of a new task, or a decision.

    These decisions are the cases where a new task is not the measure:

    1. A date that the user chose, and a missed date of a fixed task, stay. In a new
       season that does not have the date, the season decides.
    2. An edit of a fixed schedule makes no date in the past. The new task has been due
       since a date that the user of the edited task never saw.
    3. After a Done or a Skip, a new time of day keeps the day that is on the board, if
       that time has not passed.
    4. After a Done or a Skip, a new rule or season gives its first date that is not on
       a day that is done. The new task would take its own date as done.
    """
    a, b, hours = drawn
    b = {**a, field: b[field], **({"unit": b["unit"]} if field == "interval" else {})}
    task = models.build_task(copy.deepcopy(a), now=START)
    new = models.build_task(copy.deepcopy(b), now=START)
    now = _play_schedule(task, actions, hours)
    _play_schedule(new, actions, hours)
    edited = models.merge_update(task, copy.deepcopy(b), now=now)
    shown, got, expected = (
        datetime.fromisoformat(each["next_due"]).astimezone(TZ)
        for each in (task, edited, new)
    )
    season, fixed = b["active_season"], a["recurrence_type"] == "fixed"
    if a[field] == b[field]:
        return got == shown
    if actions[-1] == "snooze" or (fixed and shown <= now):
        if not season or r.in_season(shown, season):
            return got == shown
        return r.in_season(got, season)
    if fixed and actions[-1] in ("done", "skip"):
        if field == "anchor":
            at_new_time = datetime.combine(shown.date(), got.timetz())
            return got == (at_new_time if at_new_time > now else expected)
        first = r.compute_next_due(new, now=now)
        day_done = (now - timedelta(hours=1)).date()
        if first.date() == day_done != shown.date():
            first = r.compute_next_due(new, now=first)
        return first <= got <= max(first, shown) and r.is_task_occurrence(new, got)
    if fixed and expected <= now:
        return got == r.compute_next_due(new, now=now)
    return got == expected


_HISTORIES: tuple[tuple[str, ...], ...] = (
    ("wait",),
    ("done",),
    ("skip",),
    ("snooze",),
    ("done", "skip"),
    ("done", "snooze"),
    ("done", "undo"),
)
_SCHEDULE_CASES = [
    (kind, field, actions)
    for kind, fields in {
        "floating": ("interval", "active_season"),
        "fixed": ("rrule", "anchor", "active_season"),
    }.items()
    for field in fields
    for actions in _HISTORIES
]


@pytest.mark.parametrize(
    "case", _SCHEDULE_CASES, ids=lambda c: "-".join((c[0], c[1], *c[2]))
)
def test_a_schedule_edit_equals_a_new_task(case):
    kind, field, actions = case
    definitions = _DEFINITIONS[kind]
    waits = st.lists(st.sampled_from([1, 24, 24 * 8, 24 * 40]), min_size=2, max_size=2)

    @settings(max_examples=150, deadline=None, database=None, derandomize=True)
    @given(st.tuples(definitions, definitions, waits))
    def check(drawn):
        assert _is_right(field, actions, drawn)

    check()


# ── sensor limits ────────────────────────────────────────────────────────────


def _evaluate(task: dict, edge: dict, reading: float, now: datetime) -> None:
    """1 pass of the sensor watcher over *task*, with the pure decisions it uses."""
    cfg = task["sensor"]
    if cfg["mode"] == "usage":
        decision = sensor_tasks.evaluate_usage(task, reading=reading, now=now)
    else:
        if edge.get("condition") != sensor_tasks.condition_fingerprint(task):
            edge.clear()
            edge["condition"] = sensor_tasks.condition_fingerprint(task)
        decision = sensor_tasks.evaluate_threshold(
            task,
            reading=reading,
            condition_met_prev=edge.get("met", False),
            crossed_at=edge.get("crossed"),
            now=now,
        )
        edge.update(met=decision["condition_met"], crossed=decision["crossed_at"])
    action = decision["action"]
    if action == sensor_tasks.ACTION_ARM:
        lifecycle.arm(task, now=now)
        dc.set_cause(task, dc.CAUSE_LIMIT)
    elif action == sensor_tasks.ACTION_CLEAR:
        r.apply_completion(task, now, now=now)
    elif action == sensor_tasks.ACTION_RELEASE:
        dc.release(task)
    elif action == sensor_tasks.ACTION_KEEP:
        dc.clear_check(task)


_BACKSTOP = st.sampled_from(
    [None, {"interval": 1, "unit": "months"}, {"interval": 6, "unit": "months"}]
)
_USAGE = st.builds(
    lambda target, also, combinator: {
        "entity_id": "sensor.m",
        "mode": "usage",
        "target": target,
        "baseline": 0,
        **({"also_every": also, "combinator": combinator} if also else {}),
    },
    st.sampled_from([50, 100, 500]),
    _BACKSTOP,
    st.sampled_from(["any", "all"]),
)
_STEPS = st.lists(
    st.tuples(
        st.sampled_from(["read", "read", "read", "snooze", "done", "undo"]),
        st.sampled_from([0, 20, 60, 200]),
        st.sampled_from([1, 24 * 20, 24 * 40]),
    ),
    max_size=8,
)


def _play_sensor(sensor: dict, steps: list, edit: dict | None) -> dict:
    """Play *steps* on a new task. With *edit*, change its sensor block at the end."""
    task = models.build_task(
        {"name": "x", "recurrence_type": "sensor", "sensor": copy.deepcopy(sensor)},
        now=START,
    )
    now, reading, edge = START, 0.0, {}
    before_done: list[tuple[str, float | None]] = []
    _evaluate(task, edge, reading, now)
    for action, rise, hours in steps:
        now += timedelta(hours=hours)
        reading += rise
        _evaluate(task, edge, reading, now)
        if action == "snooze" and task["next_due"]:
            r.defer(task, now + timedelta(days=1), now=now)
        elif action == "done":
            r.apply_completion(task, now, now=now)
            before_done.append((now.isoformat(), task["sensor"].get("baseline")))
            if "baseline" in task["sensor"]:
                task["sensor"] = {**task["sensor"], "baseline": reading}
        elif action == "undo" and before_done:
            ts, baseline = before_done.pop()
            r.remove_completion(task, ts, now=now)
            if baseline is not None:
                task["sensor"] = {**task["sensor"], "baseline": baseline}
        _evaluate(task, edge, reading, now)
    if edit is not None:
        # The panel sends no baseline, so the meter keeps its start.
        update = {k: v for k, v in edit.items() if k != "baseline"}
        task = models.merge_update(task, {"sensor": update}, now=now)
    for _ in range(2):
        now += timedelta(minutes=5)
        _evaluate(task, edge, reading, now)
    return task


@given(a=_USAGE, b=_USAGE, steps=_STEPS)
def test_a_meter_limit_edit_equals_a_new_task(a, b, steps):
    edited, new = _play_sensor(a, steps, b), _play_sensor(b, steps, None)
    assert bool(edited["next_due"]) == bool(new["next_due"])
    assert len(edited["completions"]) == len(new["completions"])


def _threshold(value: int, clear: bool) -> dict:
    return {
        "entity_id": "sensor.h",
        "mode": "threshold",
        "comparison": ">=",
        "value": value,
        "clear_on_recover": clear,
    }


@given(
    a=st.sampled_from([30, 100]),
    b=st.sampled_from([30, 50, 100, 300]),
    clear=st.booleans(),
    steps=_STEPS.map(lambda steps: [s for s in steps if s[0] in ("read", "snooze")]),
)
def test_a_condition_edit_equals_a_new_task(a, b, clear, steps):
    """The readings only rise and nobody presses Done.

    A crossing that recovered or that a Done dealt with is not in the task, so there an
    edit starts again with the reading of now (``sensor_tasks.condition_fingerprint``).
    """
    edited = _play_sensor(_threshold(a, clear), steps, _threshold(b, clear))
    new = _play_sensor(_threshold(b, clear), steps, None)
    assert bool(edited["next_due"]) == bool(new["next_due"])
    assert edited["completions"] == new["completions"] == []


# ── counted wear items ───────────────────────────────────────────────────────

_PART = st.builds(
    lambda target, also: {
        "id": "p1",
        "name": "DWR",
        "type": "wear",
        "replace_interval": target,
        "replace_unit": "uses",
        "replace_also_every": also,
        "action": "replace",
        "use_noun": "wear",
        "use_task_name": "",
    },
    st.sampled_from([2, 3, 6]),
    _BACKSTOP,
)


def _settle(assets: dict, tasks: dict, now: datetime) -> None:
    to_arm, _trimmed = rc.settle_use_tasks(assets, tasks, now=now)
    for tid in to_arm:
        lifecycle.arm(tasks[tid], now=now)
        dc.set_cause(tasks[tid], dc.CAUSE_LIMIT)
    for tid in rc.replacements_to_release(assets, tasks, now=now):
        dc.release(tasks[tid])


def _play_counted(part: dict, steps: list, edit: dict | None) -> tuple[bool, int]:
    now = START
    assets = {"a1": {"id": "a1", "name": "Jacket", "parts": [part]}}
    tasks, _changed = rc.reconcile_part_tasks(assets, {}, now=now)
    use = next(t for t in tasks.values() if rc.part_role(t) == "use")
    replace = next(t for t in tasks.values() if rc.part_role(t) == "replace")
    for action, hours in steps:
        now += timedelta(hours=hours)
        _settle(assets, tasks, now)
        if action == "use":
            r.apply_completion(use, now, now=now)
        elif action == "delete use" and use["completions"]:
            r.remove_completion(use, use["completions"][-1]["ts"], now=now)
        elif action == "done":
            r.apply_completion(replace, now, now=now)
        elif action == "undo" and replace["completions"]:
            r.remove_completion(replace, replace["completions"][-1]["ts"], now=now)
        elif action == "snooze" and replace["next_due"]:
            r.defer(replace, now + timedelta(days=1), now=now)
        _settle(assets, tasks, now)
    if edit is not None:
        after = {**assets["a1"], "parts": [edit]}
        tasks.update(rc.clear_unreached_limits(assets["a1"], after, tasks, now=now))
        assets = {"a1": after}
        tasks, _changed = rc.reconcile_part_tasks(assets, tasks, now=now)
    _settle(assets, tasks, now)
    replace = next(t for t in tasks.values() if rc.part_role(t) == "replace")
    return bool(replace["next_due"]), len(replace["completions"])


@given(
    a=_PART,
    b=_PART,
    steps=st.lists(
        st.tuples(
            st.sampled_from(
                ["use", "use", "use", "delete use", "done", "undo", "snooze", "wait"]
            ),
            st.sampled_from([1, 24 * 20, 24 * 40]),
        ),
        max_size=10,
    ),
)
def test_a_use_limit_edit_equals_a_new_item(a, b, steps):
    assert _play_counted(a, steps, b) == _play_counted(b, steps, None)
