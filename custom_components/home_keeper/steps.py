"""The checklist of steps in a task (#658).

A task holds an ordered list ``steps`` of ``{id, text, done, indent}``. A user checks
off each step while they work. Done and Skip clear the steps for the next time, and an
undo puts the checks back. ``indent`` is 0 or 1 and changes only the look: an indented
step has its own check and counts as 1 step.

**1 function clears the steps**, :func:`clear_for_next_time`. Each path that completes
or skips a task calls it: ``store.complete_task``, ``store.skip_task``, the problem
sensor sync and the test fake. ``recurrence.apply_completion`` never clears, because an
import replays an old history through it. ``tests/unit/test_architecture.py`` fails on a
new path that does not follow this rule.

``models.normalize_steps`` checks the input. Each function here makes a new list, so a
copy of a task never shares a changed step with the stored task.

Pure: this module imports only the standard library.
"""

from __future__ import annotations

from typing import Any

STEPS_CHECKED = "steps_checked"
"""Key on a completion or skip: the ids of the steps that were checked at that time."""

STEPS_TOTAL = "steps_total"
"""Key on a completion or skip: how many steps the task had at that time."""


def task_steps(task: dict[str, Any]) -> list[dict[str, Any]]:
    """The steps of *task*. A task with no ``steps`` key has none."""
    raw = task.get("steps")
    if not isinstance(raw, list):
        return []
    return [step for step in raw if isinstance(step, dict)]


# parity: step_counts
def step_counts(task: dict[str, Any]) -> dict[str, int]:
    """How many steps of *task* are done, and how many it has."""
    steps = task_steps(task)
    return {
        "done": sum(1 for step in steps if step.get("done") is True),
        "total": len(steps),
    }


def find_step(task: dict[str, Any], step_id: str) -> dict[str, Any] | None:
    """The step of *task* with the id *step_id*, or None."""
    return next((s for s in task_steps(task) if s.get("id") == step_id), None)


def _with_checks(task: dict[str, Any], ids: set[str], done: bool) -> None:
    """Set ``done`` on the steps of *task* that *ids* names."""
    task["steps"] = [
        {**step, "done": done} if step.get("id") in ids else step
        for step in task_steps(task)
    ]


def check(task: dict[str, Any], step_id: str, done: bool) -> bool:
    """Set 1 step of *task* to *done*. Return whether the step changed.

    The value is absolute, so the same call 2 times changes the step 1 time. Raises
    ``KeyError`` for a step that the task does not have.
    """
    step = find_step(task, step_id)
    if step is None:
        raise KeyError(step_id)
    if (step.get("done") is True) == done:
        return False
    _with_checks(task, {step_id}, done)
    return True


def _ids(value: Any) -> list[str]:
    """The step ids in a stored ``steps_checked`` value."""
    return [i for i in value if isinstance(i, str)] if isinstance(value, list) else []


def log_record(entry: dict[str, Any]) -> dict[str, Any]:
    """The step record of a completion or skip *entry*, or ``{}`` if it has none."""
    total = entry.get(STEPS_TOTAL)
    if isinstance(total, bool) or not isinstance(total, int) or total < 1:
        return {}
    return {STEPS_CHECKED: _ids(entry.get(STEPS_CHECKED)), STEPS_TOTAL: total}


def clear_for_next_time(
    task: dict[str, Any],
    ts: str,
    *,
    log: str = "completions",
    replaced: dict[str, Any] | None = None,
) -> None:
    """Clear the steps of *task* after a Done or a Skip at *ts*.

    The log entry at *ts* keeps the ids of the checked steps and the number of steps, so
    that an undo can put the checks back (:func:`restore`). *log* names the list that
    holds the entry. *replaced* is the entry that was at the same *ts* before. A second
    Done at the same instant replaces the first one, so its ids stay on the new entry.

    Call it only for the latest Done or Skip. An older one fills in the log and must
    leave the steps alone.
    """
    steps = task_steps(task)
    if not steps:
        return
    checked = _ids((replaced or {}).get(STEPS_CHECKED))
    checked += [
        step["id"]
        for step in steps
        if step.get("done") is True and step["id"] not in checked
    ]
    for entry in task.get(log) or []:
        if entry.get("ts") == ts:
            entry[STEPS_CHECKED] = checked
            entry[STEPS_TOTAL] = len(steps)
    task["steps"] = [{**step, "done": False} for step in steps]


def restore(task: dict[str, Any], entry: dict[str, Any]) -> None:
    """Check again the steps that the removed log *entry* had cleared.

    A step that was checked after the Done stays checked. A step that was removed after
    the Done stays removed. Call it only when *entry* was the latest Done or Skip.
    """
    if ids := _ids(entry.get(STEPS_CHECKED)):
        _with_checks(task, set(ids), True)
