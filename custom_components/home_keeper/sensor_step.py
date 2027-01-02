"""1 evaluation of 1 sensor task, for the watcher and for the preview of a meter value.

``sensor_watcher`` runs :func:`evaluate` with the live observation of the bound entity
and applies the result. The dialog that sets a meter asks :func:`preview` first, which
runs the same function with the proposed value and writes nothing. So the dialog cannot
say a thing that the watcher does not do.

The rules are in ``sensor_tasks``. This module adds what the watcher remembers between
2 evaluations (:class:`Memory`): the edge state of a condition, and the first low
reading of a usage meter.

Pure: no Home Assistant import. The time and the observation come in as arguments.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from . import sensor_tasks
from .const import (
    SENSOR_MODE_AVAILABILITY,
    SENSOR_MODE_STATE,
    SENSOR_MODE_TEMPLATE,
    SENSOR_MODE_USAGE,
)


@dataclass(frozen=True, slots=True)
class Memory:
    """What the watcher remembers about 1 task."""

    edge: dict[str, Any] | None = None
    """``{"condition_met", "crossed_at", "condition"}`` of a mode with an edge.
    ``condition_met`` is ``None`` when the baseline is unknown (B14-1). ``condition`` is
    the binding that the other 2 were decided against."""
    low: tuple[float, Any] | None = None
    """The first reading of a usage meter below its baseline, and the report time of the
    entity state that it came from."""


@dataclass(frozen=True, slots=True)
class Step:
    """The result of 1 evaluation: what to do, and what to remember."""

    action: str | None
    memory: Memory
    baseline: float | None = None
    """The new baseline of a ``rebaseline`` action."""
    hold_due_at: datetime | None = None
    """When a pending hold ends, and the task needs the next evaluation."""


def carried_edge(
    task: dict[str, Any], edge: dict[str, Any] | None
) -> tuple[bool | None, datetime | None]:
    """The carried ``(condition_met, crossed_at)`` of *task*, if it still applies.

    Edge state answers a question about one condition, so an edit to the task, or to
    the companion that owns it, retires it: the fingerprint recorded with the state no
    longer matches the binding, and the evaluation starts from "nothing seen yet". A
    standing condition then reads as a fresh crossing and arms after its hold, which
    is what a person editing a task expects.
    """
    if edge is None or edge.get("condition") != sensor_tasks.condition_fingerprint(
        task
    ):
        return False, None
    return edge.get("condition_met"), edge.get("crossed_at")


def edge_unknown(task: dict[str, Any], edge: dict[str, Any] | None) -> bool:
    """Whether the carried baseline of *task* is unknown (see B14-1)."""
    return edge is not None and carried_edge(task, edge)[0] is None


def _evaluate_usage(
    task: dict[str, Any], reading: float | None, stamp: Any, memory: Memory, now: Any
) -> Step:
    prior = memory.low
    candidate: float | None = None
    if prior is not None and (reading is None or stamp is None or stamp != prior[1]):
        # A new report of the entity (or no reading, which leaves the candidate as it
        # is). The same report seen by a second pass is not a second reading, so it
        # does not confirm the reset (B14-3).
        candidate = prior[0]
    decision = sensor_tasks.evaluate_usage(
        task, reading=reading, reset_candidate=candidate, now=now
    )
    low = decision["reset_candidate"]
    if low is not None:
        kept = stamp if reading is not None or prior is None else prior[1]
        low = (low, kept)
    return Step(decision["action"], Memory(low=low), baseline=decision.get("baseline"))


def evaluate(
    task: dict[str, Any], *, observed: Any, stamp: Any, memory: Memory, now: datetime
) -> Step:
    """Evaluate *task* against what its entity shows, and return the :class:`Step`.

    *observed* is in the form of the mode: a number or ``None`` for ``usage`` and
    ``threshold``, the state text for ``state``, a status for ``availability`` and the
    verdict for ``template``. *stamp* is the time of the report of the entity.
    """
    cfg = sensor_tasks.sensor_config(task)
    assert cfg is not None
    mode = cfg.get("mode")
    if mode == SENSOR_MODE_USAGE:
        return _evaluate_usage(task, observed, stamp, memory, now)
    met_prev, crossed_at = carried_edge(task, memory.edge)
    carried: dict[str, Any] = {
        "condition_met_prev": met_prev,
        "crossed_at": crossed_at,
        "now": now,
    }
    if mode == SENSOR_MODE_STATE:
        decision = sensor_tasks.evaluate_state(task, state=observed, **carried)
    elif mode == SENSOR_MODE_AVAILABILITY:
        decision = sensor_tasks.evaluate_availability(task, status=observed, **carried)
    elif mode == SENSOR_MODE_TEMPLATE:
        decision = sensor_tasks.evaluate_template(task, result=observed, **carried)
    else:
        decision = sensor_tasks.evaluate_threshold(task, reading=observed, **carried)
    edge = {
        "condition_met": decision["condition_met"],
        "crossed_at": decision["crossed_at"],
        "condition": sensor_tasks.condition_fingerprint(task),
    }
    return Step(
        decision["action"], Memory(edge=edge), hold_due_at=decision["hold_due_at"]
    )


# ── the preview of a meter value ─────────────────────────────────────────────
# What the value does to 1 task. The panel has a text for each.
RESULT_NONE = "none"  # no change of state: due stays due, and waiting goes on
RESULT_DUE = "due"  # due at once
RESULT_HOLD = "hold"  # due after ``hold_seconds``, if the value stays
RESULT_TIME = "time"  # the use is reached, and the time limit still waits
RESULT_COMPLETE = "complete"  # the task completes itself
RESULT_WAIT = "wait"  # no longer due, with no completion
RESULT_LOW = "low"  # below the start of the count, which shows 0
RESULT_RESTART = "restart"  # the count starts again at this value

_ACTION_RESULTS = {
    sensor_tasks.ACTION_ARM: RESULT_DUE,
    sensor_tasks.ACTION_CLEAR: RESULT_COMPLETE,
    sensor_tasks.ACTION_RELEASE: RESULT_WAIT,
}

#: The keys of a task that the dialog needs. ``get_tasks`` gives them to each user too.
_TASK_KEYS = ("id", "name", "enabled", "recurrence_type", "next_due", "sensor")


def _preview_task(
    task: dict[str, Any], *, value: float, memory: Memory, now: datetime
) -> dict[str, Any]:
    """What *value* does to 1 task. See :func:`preview`."""
    cfg = sensor_tasks.sensor_config(task) or {}
    usage = cfg.get("mode") == SENSOR_MODE_USAGE
    row: dict[str, Any] = {
        "task": {key: task.get(key) for key in _TASK_KEYS},
        "result": RESULT_NONE,
        "hold_seconds": None,
        "used": None,
        "target": None,
        "time_due": None,
    }
    if usage:
        baseline = cfg.get("baseline")
        row["used"] = 0.0 if baseline is None else max(0.0, value - float(baseline))
        row["target"] = float(cfg["target"])
        due_at = sensor_tasks.backstop_due(task, cfg, tz=now.tzinfo)
        row["time_due"] = due_at.isoformat() if due_at else None
    if not task.get("enabled", True):
        # The watcher does not evaluate a task that is turned off.
        return row
    observed: Any = value
    if cfg.get("mode") == SENSOR_MODE_AVAILABILITY:
        observed = sensor_tasks.AVAILABILITY_AVAILABLE
    # The stamp equals no other one, because the value comes with a new report.
    step = evaluate(task, observed=observed, stamp=object(), memory=memory, now=now)
    armed = task.get("next_due") is not None
    if step.hold_due_at is not None:
        row["result"] = RESULT_HOLD
        row["hold_seconds"] = math.ceil((step.hold_due_at - now).total_seconds())
    elif step.action in _ACTION_RESULTS:
        row["result"] = _ACTION_RESULTS[step.action]
    elif step.action == sensor_tasks.ACTION_REBASELINE:
        # A task with no start takes its first value as the start, as it always does.
        row["used"] = 0.0
        if cfg.get("baseline") is not None and not armed:
            row["result"] = RESULT_RESTART
    elif armed:
        # It stays due, and its completion sets a new start for the count.
        pass
    elif step.memory.low is not None:
        row["result"] = RESULT_LOW
    elif usage and row["used"] >= row["target"]:
        row["result"] = RESULT_TIME
    return row


def preview(
    tasks: Mapping[str, dict[str, Any]],
    memory_of: Callable[[str], Memory],
    *,
    entity_id: str,
    attribute: str | None,
    value: float,
    now: datetime,
) -> dict[str, Any]:
    """What the watcher does with each task of *entity_id* when it reports *value*.

    ``tasks`` has 1 row for each task that compares the number, or that waits for the
    entity to be available. ``others`` names the ``state`` and ``template`` tasks that
    also use the entity. Home Assistant decides the text of a new state, and a template
    can read anything, so only the real change can tell what happens to them.
    """
    rows: list[dict[str, Any]] = []
    others: list[dict[str, Any]] = []
    only = frozenset({entity_id})
    for tid, task in tasks.items():
        cfg = sensor_tasks.sensor_config(task)
        if cfg is None or not sensor_tasks.reads_any(cfg, only):
            continue
        mode = cfg.get("mode")
        if mode != SENSOR_MODE_TEMPLATE and (cfg.get("attribute") or None) != (
            attribute or None
        ):
            continue
        if mode in (SENSOR_MODE_STATE, SENSOR_MODE_TEMPLATE):
            if task.get("enabled", True):
                others.append({"id": tid, "name": task.get("name")})
            continue
        try:
            row = _preview_task(task, value=value, memory=memory_of(tid), now=now)
        except (KeyError, TypeError, ValueError):
            # The watcher logs such a task and goes on with the other ones.
            others.append({"id": tid, "name": task.get("name")})
            continue
        rows.append(row)
    return {"tasks": rows, "others": others}
