"""Why a condition-driven task is due, and when it stops being due.

``next_due`` says that a task is due. It does not say why, so an edit of the limit
could not tell a due date that the old limit made from one that a person asked for.
This module keeps the reason next to the date, in :data:`DUE_CAUSE`:

``{"kind": <kind>, "next_due": <iso>, "check": "condition" | "hold"}``

* ``kind`` — ``limit``: a count, a meter or a sensor condition was reached.
  ``request``: a person, an automation or an integration triggered the task.
  ``chosen``: a snooze or a due-today moved the date of a scheduled task. A date with
  no cause on such a task comes from its schedule, or from an older version.
* ``next_due`` — the due date that the cause explains. The cause counts only while the
  task still has that date (:func:`cause_of`). A completion leaves the cause in place,
  so an undo that puts the date back puts the reason back too. A date that an older
  version wrote has no cause, and a stale cause is ignored.
* ``check`` — present after an edit of the limit, until 1 definite reading has decided
  whether the task is still due (:func:`settle_check`). It is stored, so a restart
  directly after the edit does not lose the decision.

Pure: this module imports only ``const``.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from .const import REC_SENSOR

DUE_CAUSE = "due_cause"
"""Task key: why the task is due. Internal, and it does not travel in an export."""

CAUSE_LIMIT = "limit"
CAUSE_REQUEST = "request"
CAUSE_CHOSEN = "chosen"

CHECK_CONDITION = "condition"
CHECK_HOLD = "hold"

#: The keys of a ``sensor`` block that do not decide whether its limit is reached.
#: ``for_seconds`` is compared on its own, because only a longer hold matters.
_NOT_THE_LIMIT = frozenset({"clear_on_recover", "for_seconds"})


def _stored(task: dict[str, Any]) -> dict[str, Any] | None:
    cause = task.get(DUE_CAUSE)
    return cause if isinstance(cause, dict) else None


def cause_of(task: dict[str, Any]) -> str | None:
    """Why *task* is due now. ``None`` when it is not due or the reason is unknown."""
    cause = _stored(task)
    due = task.get("next_due")
    if cause is None or not due or cause.get("next_due") != due:
        return None
    kind = cause.get("kind")
    return kind if isinstance(kind, str) else None


def set_cause(task: dict[str, Any], kind: str) -> None:
    """Record *kind* as the reason for the present due date of *task*."""
    task[DUE_CAUSE] = {"kind": kind, "next_due": task["next_due"]}


def follow(task: dict[str, Any], old_due: str | None) -> None:
    """Keep the reason of a condition task after its date moved from *old_due*."""
    cause = _stored(task)
    if cause is not None and old_due and cause.get("next_due") == old_due:
        task[DUE_CAUSE] = {**cause, "next_due": task["next_due"]}


def end_choice(task: dict[str, Any]) -> None:
    """Forget a chosen date that the schedule has just given to *task* itself.

    The choice was for an occurrence that is dealt with now. Without this, a snooze
    onto a schedule date explains that date again when the schedule arrives there.
    """
    if cause_of(task) == CAUSE_CHOSEN:
        del task[DUE_CAUSE]


def adopt_limit(task: dict[str, Any]) -> None:
    """Read a due date with no reason as made by the limit.

    A task that came due before the reason was stored has none. The first edit of its
    limit calls this, because the limit is the usual reason. Until then it stays due.
    """
    if task.get("next_due") and cause_of(task) is None:
        set_cause(task, CAUSE_LIMIT)


def _limit(sensor: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in sensor.items() if k not in _NOT_THE_LIMIT}


def mark_edited(task: dict[str, Any], old_sensor: Any, new_sensor: Any) -> None:
    """Ask for 1 new check of a sensor task when its limit changed.

    Call it for every write of the ``sensor`` block that is an edit, never for an
    entity id that Home Assistant renamed. A dormant task keeps the request on its
    last cause, so an undo of its completion meets the new limit.
    """
    if (
        task.get("recurrence_type") != REC_SENSOR
        or not isinstance(old_sensor, dict)
        or not isinstance(new_sensor, dict)
    ):
        return
    if _limit(old_sensor) != _limit(new_sensor):
        check = CHECK_CONDITION
    elif int(new_sensor.get("for_seconds") or 0) > int(
        old_sensor.get("for_seconds") or 0
    ):
        check = CHECK_HOLD
    else:
        return
    adopt_limit(task)
    cause = _stored(task)
    if cause is not None and cause.get("kind") == CAUSE_LIMIT:
        task[DUE_CAUSE] = {**cause, "check": check}


def pending_check(task: dict[str, Any]) -> str | None:
    """The check that an edit asked for on a due *task*, or ``None``."""
    if cause_of(task) != CAUSE_LIMIT:
        return None
    check = (_stored(task) or {}).get("check")
    return check if check in (CHECK_CONDITION, CHECK_HOLD) else None


def settle_check(
    task: dict[str, Any], *, reached: bool, for_seconds: int, now: datetime
) -> bool:
    """Whether a due *task* with a pending check stays due under its new limit.

    *reached* says whether the condition is true now. A longer hold also needs the
    condition to have stood for that time, counted from the due date. A snoozed task
    has a later date, so the time it stood is unknown and it stays due.
    """
    if not reached:
        return False
    if pending_check(task) != CHECK_HOLD:
        return True
    stood = (now - datetime.fromisoformat(task["next_due"])).total_seconds()
    return stood < 0 or stood >= for_seconds


def clear_check(task: dict[str, Any]) -> bool:
    """Take the pending check off *task*. Return whether there was one."""
    cause = _stored(task)
    if cause is None or "check" not in cause:
        return False
    task[DUE_CAUSE] = {k: v for k, v in cause.items() if k != "check"}
    return True


def release(task: dict[str, Any]) -> None:
    """Make *task* dormant with no completion, because its limit is not reached."""
    task["next_due"] = None
    task.pop(DUE_CAUSE, None)
