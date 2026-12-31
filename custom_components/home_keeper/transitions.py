"""Pure edge-detection for Home Keeper's time-based task events.

The coordinator wakes periodically (and after every mutation) and holds the current
task map, but a due date passing is not itself a mutation — nothing *calls* anything
when ``now`` crosses a task's ``next_due``. This module turns "what the tasks look
like now" plus "what we already announced" into the set of `home_keeper_task_overdue`
/ `home_keeper_task_due_soon` events to fire, **edge-triggered** so each is announced
at most once per ``next_due`` value. When an announced overdue task stops being
overdue, it fires `home_keeper_task_overdue_resolved` once (#467).

An automatic *notification* is different: :func:`overdue_repeats` sends it again each
time the interval of an overdue recurring task passes (#637). The bus gets no event.

It imports nothing from Home Assistant (only the pure ``recurrence``/``events`` core
and ``const``), so the crossing logic — fire-once, reset-on-reschedule, skip
dormant/disabled — is unit-testable with an injected ``now``. The coordinator owns the
small state map and does the actual ``hass.bus`` firing; see
``coordinator._async_update_data``.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from . import events, recurrence
from .const import EVENT_TASK_DUE_SOON, EVENT_TASK_OVERDUE, EVENT_TASK_OVERDUE_RESOLVED

# How far ahead of ``next_due`` a task counts as "due soon". Matches the binary
# sensor's ``due_soon`` attribute window so the event and the entity agree.
DUE_SOON_WINDOW = timedelta(days=3)

# How many announced ``(kind, next_due)`` pairs a task keeps. An undo puts back a date
# that already announced, and the pair stops a second announcement of that date.
ANNOUNCED_MEMORY = 8

# Per-task edge state carried between coordinator refreshes. Keyed by task id:
#   {"next_due": <iso|None>, "due_soon_fired": bool, "overdue_fired": bool,
#    "announced": [(kind, next_due), ...], "checked": <datetime>}
# The two flags are independent because a task crosses *due-soon first, then overdue*
# against the **same** ``next_due`` — a bare next_due key couldn't fire both. The flags
# reset whenever ``next_due`` changes (a completion/reschedule/re-arm), which naturally
# re-arms the next announcement. ``announced`` holds the latest pairs, oldest first.
# ``checked`` is the time of the pass, which :func:`overdue_repeats` counts from.
TaskEdgeState = dict[str, Any]
StateMap = dict[str, TaskEdgeState]


def detect_transitions(
    prev: StateMap,
    tasks: dict[str, dict[str, Any]],
    *,
    now: Any,
    window: timedelta = DUE_SOON_WINDOW,
) -> tuple[list[tuple[str, dict[str, Any]]], StateMap]:
    """Return ``(fired, next_state)`` for the current *tasks* against *prev* state.

    ``fired`` is a list of ``(event_name, payload)`` ready for the caller to put on the
    bus; ``next_state`` is the new per-task edge state to carry forward. A task fires
    ``due_soon`` once when it enters the window and ``overdue`` once when it reaches
    ``next_due`` — never again for the same ``next_due``. Dormant (``next_due is None``)
    and disabled tasks never fire (they're still tracked, so re-arming/re-enabling
    starts fresh). Tasks absent from *tasks* drop out of the state (deleted tasks can't
    leak stale flags).

    A task that announced ``overdue`` and is not overdue now fires
    ``overdue_resolved`` once: its new date is in the future, it is dormant, or it is
    disabled. A deleted task fires nothing: ``home_keeper_task_deleted`` records it.
    """
    fired: list[tuple[str, dict[str, Any]]] = []
    next_state: StateMap = {}

    for tid, task in tasks.items():
        next_due = task.get("next_due")
        prior = prev.get(tid)
        announced = list((prior or {}).get("announced") or [])
        if prior is not None and prior.get("next_due") == next_due:
            due_soon_fired = bool(prior.get("due_soon_fired"))
            overdue_fired = bool(prior.get("overdue_fired"))
        else:
            # New task, or its schedule moved — re-arm both announcements.
            due_soon_fired = False
            overdue_fired = False
            if (
                prior is not None
                and (prior.get("due_soon_fired") or prior.get("overdue_fired"))
                and next_due is not None
                and task.get("enabled", True)
                and recurrence.is_due_soon(task, window, now=now)
            ):
                # The old date was announced and the user moved it (a completion
                # or a snooze). A new date that is already in the window did not
                # enter it, so it is not announced as due soon.
                due_soon_fired = True
            if ("due_soon", next_due) in announced:
                # An undo puts back a date that already announced due soon.
                due_soon_fired = True

        if task.get("enabled", True) and next_due is not None:
            parsed = recurrence._parse(next_due)
            if not due_soon_fired and recurrence.is_due_soon(task, window, now=now):
                due_in_hours = round((parsed - now).total_seconds() / 3600, 1)
                fired.append(
                    (
                        EVENT_TASK_DUE_SOON,
                        events.task_event_data(
                            task, extra={"due_in_hours": due_in_hours}
                        ),
                    )
                )
                due_soon_fired = True
                _remember(announced, ("due_soon", next_due))
            if not overdue_fired and recurrence.is_overdue(task, now=now):
                days_overdue = (now - parsed).days
                fired.append(
                    (
                        EVENT_TASK_OVERDUE,
                        events.task_event_data(
                            task, extra={"days_overdue": days_overdue}
                        ),
                    )
                )
                overdue_fired = True
                _remember(announced, ("overdue", next_due))

        live = task.get("enabled", True) and recurrence.is_overdue(task, now=now)
        if prior is not None and prior.get("overdue_fired") and not live:
            since = prior["next_due"]
            fired.append(
                (
                    EVENT_TASK_OVERDUE_RESOLVED,
                    events.task_event_data(
                        task,
                        extra={
                            "overdue_since": since,
                            "days_overdue": (now - recurrence._parse(since)).days,
                        },
                    ),
                )
            )
            overdue_fired = False

        next_state[tid] = {
            "next_due": next_due,
            "due_soon_fired": due_soon_fired,
            "overdue_fired": overdue_fired,
            "announced": announced[-ANNOUNCED_MEMORY:],
            "checked": now,
        }

    return fired, next_state


def _remember(announced: list[tuple[str, Any]], pair: tuple[str, Any]) -> None:
    """Move *pair* to the end of *announced*, so the oldest pair drops out first."""
    if pair in announced:
        announced.remove(pair)
    announced.append(pair)


#: The ``auto`` trigger kind of a notification that each fired event matches.
AUTO_KINDS = {EVENT_TASK_OVERDUE: "overdue", EVENT_TASK_DUE_SOON: "due_soon"}


def auto_crossings(
    prev: StateMap, fired: list[tuple[str, dict[str, Any]]]
) -> list[tuple[str, str]]:
    """The ``(kind, task_id)`` pairs that can send an automatic notification.

    *prev* is the edge state before the pass that returned *fired*. Every fired event
    still goes on the bus. But a ``due_soon`` event for a task that had already
    announced its old ``next_due`` does not send a notification (B16-6). A user who
    snoozes or completes a due task moves ``next_due``, and the new date is often
    inside the window. A push at that moment answers the action that the user just
    did. The ``overdue`` event of the new date still sends.

    An ``overdue`` event for a date that already announced overdue does not send a
    notification either. An undo of Done puts back the old date, and the event goes on
    the bus again so that an automation sees the open overdue, but the push is old.
    """
    crossed: list[tuple[str, str]] = []
    for name, payload in fired:
        kind = AUTO_KINDS.get(name)
        task_id = payload.get("task_id")
        if kind is None or not task_id:
            continue
        # A due_soon event fires only for a next_due that has not announced it, so a
        # prior flag that is set belongs to the old next_due.
        prior = prev.get(str(task_id)) or {}
        announced = prior.get("due_soon_fired") or prior.get("overdue_fired")
        if kind == "due_soon" and announced:
            continue
        if kind == "overdue" and (
            ("overdue", payload.get("next_due")) in (prior.get("announced") or [])
        ):
            continue
        crossed.append((kind, str(task_id)))
    return crossed


def overdue_repeats(
    prev: StateMap, tasks: dict[str, dict[str, Any]], *, now: datetime
) -> list[tuple[str, str]]:
    """The ``("overdue", task_id)`` pairs whose overdue notification sends again (#637).

    *prev* is the edge state before this pass. A recurring task that stays overdue
    sends its automatic notification again on each repeat date
    (:func:`recurrence.overdue_repeat_passed`). Only the notification repeats: no
    event goes on the bus, because ``home_keeper_task_overdue`` announces a date once.

    The dates between the last pass and *now* count as 1 repeat. A restart has no
    edge state, so its first pass gives no repeat, and the next date sends. A task
    that was not overdue on this ``next_due`` in the last pass gives none: a new
    ``next_due`` starts again, and its first notification is the overdue crossing.
    """
    repeats: list[tuple[str, str]] = []
    for tid, task in tasks.items():
        prior = prev.get(tid)
        if (
            prior is None
            or not prior["overdue_fired"]
            or prior["next_due"] != task.get("next_due")
            or not task.get("enabled", True)
        ):
            continue
        if recurrence.overdue_repeat_passed(task, since=prior["checked"], now=now):
            repeats.append(("overdue", tid))
    return repeats
