"""The checklist of steps in a task (#658).

A task holds an ordered list ``steps`` of ``{id, text, done, indent}``. A user checks
off each step while they work. Done and Skip clear the steps for the next time, and an
undo puts the checks back.

**A group step sums up its sub-steps.** ``indent`` is 0 or 1. The indented steps
directly below a step are its sub-steps (:func:`sub_steps`). The ``done`` of a step that
has sub-steps is calculated: it is true when each sub-step is done. :func:`settled` is
the 1 function that calculates it. Each function that reads or writes the list here goes
through it, so a group and its sub-steps never disagree. Only a step with no sub-steps
counts.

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
"""Key on a completion or skip: how many steps counted at that time."""

STEPS_GROUPS_CHECKED = "steps_groups_checked"
"""Key on a completion or skip: the ids of the group steps that were done.

Only an undo reads it. A group step that loses its sub-steps after the Done is a normal
step, and the undo gives it the check that it showed before the Done.
"""

LOG_KEYS = (STEPS_CHECKED, STEPS_TOTAL, STEPS_GROUPS_CHECKED)


def sub_steps(steps: list[dict[str, Any]], index: int) -> list[dict[str, Any]]:
    """The indented steps directly below ``steps[index]``. A sub-step has none."""
    if steps[index].get("indent") == 1:
        return []
    subs = []
    for step in steps[index + 1 :]:
        if step.get("indent") != 1:
            break
        subs.append(step)
    return subs


# parity: step_checks
def settled(steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """*steps* with the ``done`` of each group step calculated from its sub-steps."""
    out = []
    for index, step in enumerate(steps):
        if subs := sub_steps(steps, index):
            step = {**step, "done": all(sub.get("done") is True for sub in subs)}
        out.append(step)
    return out


def task_steps(task: dict[str, Any]) -> list[dict[str, Any]]:
    """The settled steps of *task*. A task with no ``steps`` key has none."""
    raw = task.get("steps")
    if not isinstance(raw, list):
        return []
    return settled([step for step in raw if isinstance(step, dict)])


def _by_kind(steps: list[dict[str, Any]], *, groups: bool) -> list[dict[str, Any]]:
    """The group steps of *steps*, or the steps with no sub-steps."""
    return [s for i, s in enumerate(steps) if bool(sub_steps(steps, i)) == groups]


def _checked_ids(steps: list[dict[str, Any]]) -> list[str]:
    return [step["id"] for step in steps if step.get("done") is True]


def settle_stored(task: dict[str, Any]) -> bool:
    """Settle the steps of a task from storage. Return whether a check changed."""
    steps = task_steps(task)
    if not steps or steps == task["steps"]:
        return False
    task["steps"] = steps
    return True


# parity: step_counts
def step_counts(task: dict[str, Any]) -> dict[str, int]:
    """How many steps of *task* are done, and how many count.

    A group step does not count, because it sums up its sub-steps.
    """
    steps = _by_kind(task_steps(task), groups=False)
    return {
        "done": sum(1 for step in steps if step.get("done") is True),
        "total": len(steps),
    }


def find_step(task: dict[str, Any], step_id: str) -> dict[str, Any] | None:
    """The step of *task* with the id *step_id*, or None."""
    return next((s for s in task_steps(task) if s.get("id") == step_id), None)


def _with_checks(task: dict[str, Any], ids: set[str], done: bool) -> None:
    """Set ``done`` on the steps of *task* that *ids* names.

    A group step in *ids* changes nothing, because its sub-steps decide.
    """
    task["steps"] = settled(
        [
            {**step, "done": done} if step.get("id") in ids else step
            for step in task_steps(task)
        ]
    )


# parity: step_targets
def step_targets(steps: list[dict[str, Any]], step_id: str) -> list[str]:
    """The ids that a check of *step_id* sets: its sub-steps, or the step itself.

    The list is empty for a step that is not in *steps*.
    """
    for index, step in enumerate(steps):
        if step.get("id") == step_id:
            return [s["id"] for s in sub_steps(steps, index) or [step]]
    return []


def check(task: dict[str, Any], step_id: str, done: bool) -> bool:
    """Set 1 step of *task* to *done*. Return whether a check changed.

    For a group step, the call sets each of its sub-steps. The value is absolute, so the
    same call 2 times changes the step 1 time. Raises ``KeyError`` for a step that the
    task does not have.
    """
    steps = task_steps(task)
    targets = set(step_targets(steps, step_id))
    if not targets:
        raise KeyError(step_id)
    if all((s.get("done") is True) == done for s in steps if s["id"] in targets):
        return False
    _with_checks(task, targets, done)
    return True


def for_import(sent: Any, stored: dict[str, Any]) -> Any:
    """The ``steps`` of an import record, for the task *stored* that is already here.

    The checks of *stored* stay, because they are newer than the file or as new. So each
    step of the file goes without its ``done``. A step with no ``id`` takes the id of
    the stored step with the same text, so its check stays too. The validation is in
    ``models.normalize_steps``, so a bad value goes through as it is.
    """
    if not isinstance(sent, list):
        return sent
    used = [step.get("id") for step in sent if isinstance(step, dict)]
    free = [step for step in task_steps(stored) if step["id"] not in used]
    out: list[Any] = []
    for raw in sent:
        if not isinstance(raw, dict):
            out.append(raw)
            continue
        step = {key: value for key, value in raw.items() if key != "done"}
        if step.get("id") in (None, ""):
            text = str(step.get("text") or "").strip()
            same = next((s for s in free if s["text"] == text), None)
            if same is not None:
                free.remove(same)
                step["id"] = same["id"]
        out.append(step)
    return out


def _ids(value: Any) -> list[str]:
    """The step ids in a stored ``steps_checked`` value."""
    return [i for i in value if isinstance(i, str)] if isinstance(value, list) else []


def log_record(entry: dict[str, Any]) -> dict[str, Any]:
    """The step record of a completion or skip *entry*, or ``{}`` if it has none."""
    total = entry.get(STEPS_TOTAL)
    if isinstance(total, bool) or not isinstance(total, int) or total < 1:
        return {}
    record = {STEPS_CHECKED: _ids(entry.get(STEPS_CHECKED)), STEPS_TOTAL: total}
    if groups := _ids(entry.get(STEPS_GROUPS_CHECKED)):
        record[STEPS_GROUPS_CHECKED] = groups
    return record


def clear_for_next_time(
    task: dict[str, Any],
    ts: str,
    *,
    before: dict[str, Any],
    latest: bool = True,
    log: str = "completions",
) -> None:
    """Clear the steps of *task* after a Done or a Skip at *ts*.

    The log entry at *ts* keeps the ids of the checked steps and the number of steps
    that count, so that an undo can put the checks back (:func:`restore`). *log* names
    the list that holds the entry. *before* is the task as it was before the Done. A
    second Done at the same instant replaces the entry of the first one, so the record
    of that entry stays on the new one.

    With *latest* false (see ``sensor_tasks.is_latest_decision``), the Done only fills
    in the log, so the steps stay as they are.
    """
    replaced = [e for e in before.get(log) or [] if e.get("ts") == ts]
    record = log_record(replaced[0]) if replaced else {}
    steps = task_steps(task)
    if latest and steps:
        counted = _by_kind(steps, groups=False)

        def both(key: str, now: list[str]) -> list[str]:
            return list(dict.fromkeys([*record.get(key, []), *now]))

        checked = both(STEPS_CHECKED, _checked_ids(counted))
        groups = both(STEPS_GROUPS_CHECKED, _checked_ids(_by_kind(steps, groups=True)))
        # The ids of a replaced entry can name steps that do not count now.
        total = max(len(counted), len(checked))
        record = {STEPS_CHECKED: checked, STEPS_TOTAL: total}
        if groups:
            record[STEPS_GROUPS_CHECKED] = groups
        task["steps"] = [{**step, "done": False} for step in steps]
    for entry in task.get(log) or []:
        if entry.get("ts") == ts:
            entry.update(record)


def restore(task: dict[str, Any], entry: dict[str, Any]) -> None:
    """Check again the steps that the removed log *entry* had cleared.

    A step that was checked after the Done stays checked. A step that was removed after
    the Done stays removed. Call it only when *entry* was the latest Done or Skip.

    The list can have another structure than at the Done. A step that has sub-steps now
    gets its check from them. A group step that has none now gets the check that it
    showed at the Done.
    """
    ids = {*_ids(entry.get(STEPS_CHECKED)), *_ids(entry.get(STEPS_GROUPS_CHECKED))}
    if ids:
        _with_checks(task, ids, True)
