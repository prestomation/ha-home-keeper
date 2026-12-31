"""Unit tests for the pure overdue / due-soon edge detector.

These exercise the fire-once-per-crossing semantics with an injected ``now`` (no HA
runtime): a task announces due-soon then overdue against the same ``next_due`` exactly
once each, re-arms when its schedule moves, and never fires while dormant or disabled.
"""

from datetime import UTC, datetime, timedelta

import hk_transitions as t
from hk_const import (
    EVENT_TASK_DUE_SOON,
    EVENT_TASK_OVERDUE,
    EVENT_TASK_OVERDUE_RESOLVED,
)

TZ = UTC
NOW = datetime(2026, 6, 18, 12, 0, tzinfo=TZ)


def _task(tid="t1", *, next_due, enabled=True, recurrence_type="floating"):
    return {
        "id": tid,
        "name": "Task",
        "next_due": next_due.isoformat() if next_due else None,
        "enabled": enabled,
        "recurrence_type": recurrence_type,
    }


def _names(fired):
    return [name for name, _ in fired]


def test_overdue_fires_once_and_not_again():
    task = _task(next_due=NOW - timedelta(days=2))
    tasks = {"t1": task}

    fired, state = t.detect_transitions({}, tasks, now=NOW)
    assert _names(fired) == [EVENT_TASK_OVERDUE]
    assert fired[0][1]["days_overdue"] == 2
    assert state["t1"]["overdue_fired"] is True

    # Still overdue next cycle, same next_due -> no repeat.
    fired2, state2 = t.detect_transitions(state, tasks, now=NOW + timedelta(hours=1))
    assert fired2 == []
    assert state2["t1"]["overdue_fired"] is True


def test_due_soon_then_overdue_both_fire_once_for_one_next_due():
    next_due = NOW + timedelta(days=1)  # within the 3-day window, not yet overdue
    tasks = {"t1": _task(next_due=next_due)}

    fired, state = t.detect_transitions({}, tasks, now=NOW)
    assert _names(fired) == [EVENT_TASK_DUE_SOON]
    assert fired[0][1]["due_in_hours"] == 24.0

    # Time passes to just after the due date — overdue fires, due-soon does not repeat.
    later = next_due + timedelta(minutes=5)
    fired2, state2 = t.detect_transitions(state, tasks, now=later)
    assert _names(fired2) == [EVENT_TASK_OVERDUE]
    assert state2["t1"] == {
        "next_due": tasks["t1"]["next_due"],
        "due_soon_fired": True,
        "overdue_fired": True,
        "announced": [
            ("due_soon", tasks["t1"]["next_due"]),
            ("overdue", tasks["t1"]["next_due"]),
        ],
        "checked": later,
    }


def test_reschedule_rearms_announcements():
    task = _task(next_due=NOW - timedelta(days=1))
    fired, state = t.detect_transitions({}, {"t1": task}, now=NOW)
    assert _names(fired) == [EVENT_TASK_OVERDUE]

    # Completed/rescheduled: next_due moves into the future -> flags reset, nothing
    # fires now, and a later crossing fires again.
    rescheduled = _task(next_due=NOW + timedelta(days=30))
    fired2, state2 = t.detect_transitions(state, {"t1": rescheduled}, now=NOW)
    # The task was overdue, so its end is announced, and nothing else.
    assert _names(fired2) == [EVENT_TASK_OVERDUE_RESOLVED]
    assert state2["t1"]["overdue_fired"] is False


def test_preserved_baseline_fires_pending_transition_after_reload():
    # Regression (coordinator reload handoff): a task tracked as due-soon-but-not-yet-
    # overdue crosses next_due while the entry is reloading. As long as the prior edge
    # state is *preserved* (the coordinator seeds it from the process-lifetime store on
    # reload rather than baselining a fresh empty map), the overdue fires on the first
    # refresh after the reload instead of being silently swallowed.
    due = NOW + timedelta(hours=1)
    task_soon = _task(next_due=due)
    fired, state = t.detect_transitions({}, {"t1": task_soon}, now=NOW)
    assert _names(fired) == [EVENT_TASK_DUE_SOON]  # due-soon announced, overdue pending

    # Reload happens; the same (preserved) state is carried into the new coordinator.
    # An hour later the task is overdue against the same next_due -> overdue fires.
    later = due + timedelta(minutes=1)
    fired2, _ = t.detect_transitions(state, {"t1": task_soon}, now=later)
    assert _names(fired2) == [EVENT_TASK_OVERDUE]


def test_dormant_and_disabled_never_fire():
    dormant = _task("d", next_due=None, recurrence_type="triggered")
    disabled = _task("x", next_due=NOW - timedelta(days=5), enabled=False)
    fired, state = t.detect_transitions({}, {"d": dormant, "x": disabled}, now=NOW)
    assert fired == []
    # Tracked but quiet: both carry state so re-arm/re-enable starts fresh.
    assert set(state) == {"d", "x"}


def test_one_off_armed_fires_overdue_then_completed_goes_quiet():
    # An armed one-off announces overdue once; once completed (next_due -> None) it
    # is dormant and never fires again.
    armed = _task("o", next_due=NOW - timedelta(days=1), recurrence_type="one-off")
    fired, state = t.detect_transitions({}, {"o": armed}, now=NOW)
    assert _names(fired) == [EVENT_TASK_OVERDUE]

    completed = _task("o", next_due=None, recurrence_type="one-off")
    fired2, _state2 = t.detect_transitions(state, {"o": completed}, now=NOW)
    # The task was overdue, so its end is announced, and nothing else.
    assert _names(fired2) == [EVENT_TASK_OVERDUE_RESOLVED]


def test_triggered_task_fires_overdue_on_arm():
    dormant = _task("d", next_due=None, recurrence_type="triggered")
    _, state = t.detect_transitions({}, {"d": dormant}, now=NOW)

    armed = _task("d", next_due=NOW, recurrence_type="triggered")
    fired, _state2 = t.detect_transitions(state, {"d": armed}, now=NOW)
    assert _names(fired) == [EVENT_TASK_OVERDUE]


def test_deleted_task_drops_out_of_state():
    task = _task(next_due=NOW - timedelta(days=1))
    _, state = t.detect_transitions({}, {"t1": task}, now=NOW)
    assert "t1" in state
    fired, state2 = t.detect_transitions(state, {}, now=NOW)
    assert fired == [] and state2 == {}


# ── auto_crossings (B16-6) ─────────────────────────────────────────────────────


def test_b16_6_a_snooze_of_an_overdue_task_sends_no_due_soon_push():
    overdue = _task(next_due=NOW - timedelta(days=1))
    _, state = t.detect_transitions({}, {"t1": overdue}, now=NOW)
    snoozed = _task(next_due=NOW + timedelta(hours=24))
    fired, _ = t.detect_transitions(state, {"t1": snoozed}, now=NOW)
    # The new date is already in the window, so no due_soon event fires for it.
    # The task was overdue, so its end is announced, and nothing else.
    assert _names(fired) == [EVENT_TASK_OVERDUE_RESOLVED]
    assert t.auto_crossings(state, fired) == []


def test_b16_6_completing_a_due_soon_task_sends_no_due_soon_push():
    due_soon = _task(next_due=NOW + timedelta(days=1))
    _, state = t.detect_transitions({}, {"t1": due_soon}, now=NOW)
    assert state["t1"]["overdue_fired"] is False
    completed = _task(next_due=NOW + timedelta(days=2))
    fired, _ = t.detect_transitions(state, {"t1": completed}, now=NOW)
    assert fired == []
    assert t.auto_crossings(state, fired) == []


def test_b16_6_a_time_crossing_still_sends():
    later = _task(next_due=NOW + timedelta(days=5))
    _, state = t.detect_transitions({}, {"t1": later}, now=NOW)
    fired, _ = t.detect_transitions(state, {"t1": later}, now=NOW + timedelta(days=3))
    assert t.auto_crossings(state, fired) == [("due_soon", "t1")]
    # A new task has no prior state, so it sends too.
    new = _task(next_due=NOW + timedelta(days=1))
    fired, _ = t.detect_transitions({}, {"t1": new}, now=NOW)
    assert t.auto_crossings({}, fired) == [("due_soon", "t1")]


def test_b16_6_overdue_after_a_snooze_still_sends():
    overdue = _task(next_due=NOW - timedelta(days=1))
    _, state = t.detect_transitions({}, {"t1": overdue}, now=NOW)
    moved = _task(next_due=NOW - timedelta(hours=1))
    fired, _ = t.detect_transitions(state, {"t1": moved}, now=NOW)
    assert _names(fired) == [EVENT_TASK_OVERDUE]
    assert t.auto_crossings(state, fired) == [("overdue", "t1")]


def test_b16_6_auto_crossings_skips_other_events_and_a_missing_task_id():
    fired = [
        ("home_keeper_task_completed", {"task_id": "t1"}),
        (EVENT_TASK_OVERDUE, {}),
        (EVENT_TASK_OVERDUE, {"task_id": ""}),
        (EVENT_TASK_OVERDUE, {"task_id": "t2"}),
    ]
    assert t.auto_crossings({}, fired) == [("overdue", "t2")]
    assert (
        t.auto_crossings(
            {"t2": {"due_soon_fired": True}}, [(EVENT_TASK_DUE_SOON, {"task_id": "t2"})]
        )
        == []
    )
    assert t.auto_crossings(
        {"t2": {"due_soon_fired": False, "overdue_fired": False}},
        [(EVENT_TASK_DUE_SOON, {"task_id": "t2"})],
    ) == [("due_soon", "t2")]
    # A held-back due_soon does not stop the events after it.
    held_back_then_overdue = [
        (EVENT_TASK_DUE_SOON, {"task_id": "t2"}),
        (EVENT_TASK_OVERDUE, {"task_id": "t3"}),
    ]
    assert t.auto_crossings(
        {"t2": {"overdue_fired": True}}, held_back_then_overdue
    ) == [("overdue", "t3")]


# ── a completion that moves next_due into the window (R4) ──────────────────────


def test_completing_a_short_interval_task_fires_no_due_soon():
    # A 2-day task is overdue, the user completes it, and the new next_due is 2 days
    # away: already inside the 3-day window. That date was never "entered", so the
    # completion must not fire due_soon for it.
    overdue = _task(next_due=NOW - timedelta(hours=1))
    _, state = t.detect_transitions({}, {"t1": overdue}, now=NOW)
    completed = _task(next_due=NOW + timedelta(days=2))
    fired, state2 = t.detect_transitions(state, {"t1": completed}, now=NOW)
    # The task was overdue, so its end is announced, and nothing else.
    assert _names(fired) == [EVENT_TASK_OVERDUE_RESOLVED]
    assert state2["t1"]["due_soon_fired"] is True
    assert state2["t1"]["overdue_fired"] is False
    # Later passes stay quiet until the new date is overdue.
    fired, state3 = t.detect_transitions(
        state2, {"t1": completed}, now=NOW + timedelta(days=1)
    )
    assert fired == []
    fired, _ = t.detect_transitions(
        state3, {"t1": completed}, now=NOW + timedelta(days=2, minutes=1)
    )
    assert _names(fired) == [EVENT_TASK_OVERDUE]


def test_completing_a_long_interval_task_fires_due_soon_on_entering_the_window():
    due_soon = _task(next_due=NOW + timedelta(days=1))
    _, state = t.detect_transitions({}, {"t1": due_soon}, now=NOW)
    completed = _task(next_due=NOW + timedelta(days=30))
    fired, state2 = t.detect_transitions(state, {"t1": completed}, now=NOW)
    assert fired == []
    assert state2["t1"]["due_soon_fired"] is False
    fired, _ = t.detect_transitions(
        state2, {"t1": completed}, now=NOW + timedelta(days=28)
    )
    assert _names(fired) == [EVENT_TASK_DUE_SOON]


def test_a_move_of_a_never_announced_task_into_the_window_still_fires():
    far = _task(next_due=NOW + timedelta(days=20))
    _, state = t.detect_transitions({}, {"t1": far}, now=NOW)
    moved = _task(next_due=NOW + timedelta(days=1))
    fired, _ = t.detect_transitions(state, {"t1": moved}, now=NOW)
    assert _names(fired) == [EVENT_TASK_DUE_SOON]


def test_a_disabled_task_moved_into_the_window_announces_when_enabled_again():
    overdue = _task(next_due=NOW - timedelta(hours=1))
    _, state = t.detect_transitions({}, {"t1": overdue}, now=NOW)
    moved_off = _task(next_due=NOW + timedelta(days=2), enabled=False)
    fired, state2 = t.detect_transitions(state, {"t1": moved_off}, now=NOW)
    # The task was overdue, so its end is announced, and nothing else.
    assert _names(fired) == [EVENT_TASK_OVERDUE_RESOLVED]
    assert state2["t1"]["due_soon_fired"] is False
    moved_on = _task(next_due=NOW + timedelta(days=2))
    fired, _ = t.detect_transitions(state2, {"t1": moved_on}, now=NOW)
    assert _names(fired) == [EVENT_TASK_DUE_SOON]


def test_a_task_with_no_enabled_key_counts_as_enabled():
    def bare(next_due):
        task = _task(next_due=next_due)
        del task["enabled"]
        return task

    fired, state = t.detect_transitions(
        {}, {"t1": bare(NOW - timedelta(hours=1))}, now=NOW
    )
    assert _names(fired) == [EVENT_TASK_OVERDUE]
    fired, state2 = t.detect_transitions(
        state, {"t1": bare(NOW + timedelta(days=2))}, now=NOW
    )
    # The task was overdue, so its end is announced, and nothing else.
    assert _names(fired) == [EVENT_TASK_OVERDUE_RESOLVED]
    assert state2["t1"]["due_soon_fired"] is True
    fired, _ = t.detect_transitions({}, {"t2": bare(NOW + timedelta(days=1))}, now=NOW)
    assert _names(fired) == [EVENT_TASK_DUE_SOON]


def test_due_in_hours_is_in_hours_with_one_decimal():
    next_due = NOW + timedelta(hours=71.96)
    fired, _ = t.detect_transitions({}, {"t1": _task(next_due=next_due)}, now=NOW)
    assert fired[0][1]["due_in_hours"] == 72.0
    next_due = NOW + timedelta(hours=2.34)
    fired, _ = t.detect_transitions({}, {"t1": _task(next_due=next_due)}, now=NOW)
    assert fired[0][1]["due_in_hours"] == 2.3


# ── overdue resolved (#467) ──────────────────────────────────────────────────


def _overdue_state(task):
    """The edge state after *task* announced its overdue crossing."""
    fired, state = t.detect_transitions({}, {task["id"]: task}, now=NOW)
    assert _names(fired) == [EVENT_TASK_OVERDUE]
    return state


def _resolved(fired):
    return [payload for name, payload in fired if name == EVENT_TASK_OVERDUE_RESOLVED]


DUE = NOW - timedelta(days=3)


def _moved(next_due):
    """The overdue task after a completion, skip, snooze or move to *next_due*."""
    return _task(next_due=next_due)


def test_resolved_fires_once_when_an_overdue_task_moves_to_the_future():
    """A completion, a skip, a snooze and a moved occurrence all move next_due."""
    state = _overdue_state(_task(next_due=DUE))
    later = NOW + timedelta(hours=1)
    task = _moved(NOW + timedelta(days=30))

    fired, state = t.detect_transitions(state, {"t1": task}, now=later)

    [payload] = _resolved(fired)
    assert _names(fired) == [EVENT_TASK_OVERDUE_RESOLVED]
    assert payload["task_id"] == "t1"
    assert payload["overdue_since"] == DUE.isoformat()
    assert payload["days_overdue"] == 3
    assert state["t1"]["overdue_fired"] is False

    # No second event for the same overdue period.
    fired, _ = t.detect_transitions(state, {"t1": task}, now=later + timedelta(days=1))
    assert _resolved(fired) == []


def test_resolved_fires_when_an_overdue_task_is_disabled():
    task = _task(next_due=DUE)
    state = _overdue_state(task)
    disabled = _task(next_due=DUE, enabled=False)

    fired, state = t.detect_transitions(state, {"t1": disabled}, now=NOW)

    [payload] = _resolved(fired)
    assert payload["overdue_since"] == DUE.isoformat()
    assert state["t1"]["overdue_fired"] is False
    fired, state = t.detect_transitions(state, {"t1": disabled}, now=NOW)
    assert fired == []

    # Enabled again while still overdue: a new overdue period starts.
    fired, _ = t.detect_transitions(state, {"t1": task}, now=NOW)
    assert _names(fired) == [EVENT_TASK_OVERDUE]


def test_resolved_fires_when_a_sensor_clear_makes_the_task_dormant():
    state = _overdue_state(_task(next_due=DUE, recurrence_type="sensor"))
    dormant = _task(next_due=None, recurrence_type="sensor")

    fired, state = t.detect_transitions(state, {"t1": dormant}, now=NOW)

    assert _names(fired) == [EVENT_TASK_OVERDUE_RESOLVED]
    assert _resolved(fired)[0]["days_overdue"] == 3
    assert state["t1"]["overdue_fired"] is False


def test_resolved_does_not_fire_for_a_task_that_was_never_overdue():
    task = _task(next_due=NOW + timedelta(days=1))
    fired, state = t.detect_transitions({}, {"t1": task}, now=NOW)
    assert _names(fired) == [EVENT_TASK_DUE_SOON]

    fired, _ = t.detect_transitions(
        state, {"t1": _moved(NOW + timedelta(days=30))}, now=NOW
    )
    assert fired == []
    fired, _ = t.detect_transitions(
        state, {"t1": _task(next_due=NOW + timedelta(days=1), enabled=False)}, now=NOW
    )
    assert fired == []


def test_resolved_does_not_fire_while_the_new_date_is_still_overdue():
    """A backdated completion can leave next_due in the past: still overdue."""
    state = _overdue_state(_task(next_due=DUE))
    still = _moved(NOW - timedelta(days=1))

    fired, state = t.detect_transitions(state, {"t1": still}, now=NOW)

    assert _resolved(fired) == []
    assert _names(fired) == [EVENT_TASK_OVERDUE]
    assert state["t1"]["overdue_fired"] is True


def test_resolved_does_not_fire_for_a_deleted_task():
    """A deleted task has no payload to describe; task_deleted is its record."""
    state = _overdue_state(_task(next_due=DUE))
    fired, state = t.detect_transitions(state, {}, now=NOW)
    assert fired == []
    assert state == {}


def test_a_resolved_crossing_sends_no_automatic_notification():
    state = _overdue_state(_task(next_due=DUE))
    fired, _ = t.detect_transitions(
        state, {"t1": _moved(NOW + timedelta(days=30))}, now=NOW
    )
    assert t.auto_crossings(state, fired) == []


def test_a_task_with_no_enabled_key_that_stays_overdue_does_not_resolve():
    """A missing ``enabled`` key means enabled, so the task is still overdue."""
    bare = _task(next_due=DUE)
    del bare["enabled"]
    fired, state = t.detect_transitions({}, {"t1": bare}, now=NOW)
    assert _names(fired) == [EVENT_TASK_OVERDUE]
    fired, state = t.detect_transitions(state, {"t1": bare}, now=NOW)
    assert fired == []
    assert state["t1"]["overdue_fired"] is True


def test_announced_keeps_the_latest_pairs_oldest_first():
    """A pair that comes again moves to the end, and the oldest pair drops out."""
    dates = [NOW + timedelta(days=4 * n) for n in range(t.ANNOUNCED_MEMORY + 1)]
    state: dict = {}
    for when in dates:
        tasks = {"t1": _task(next_due=when)}
        # Out of the window first, so the new date enters it and announces.
        _, state = t.detect_transitions(state, tasks, now=when - timedelta(days=9))
        _, state = t.detect_transitions(state, tasks, now=when - timedelta(days=1))
    pairs = state["t1"]["announced"]
    assert len(pairs) == t.ANNOUNCED_MEMORY
    assert pairs[0] == ("due_soon", dates[1].isoformat())
    assert pairs[-1] == ("due_soon", dates[-1].isoformat())
    # A date that fell out of the memory announces due soon again.
    back = {"t1": _task(next_due=dates[0])}
    _, state = t.detect_transitions(state, back, now=dates[0] - timedelta(days=9))
    fired, _ = t.detect_transitions(state, back, now=dates[0] - timedelta(days=1))
    assert _names(fired) == [EVENT_TASK_DUE_SOON]


def test_a_pair_that_comes_again_moves_to_the_end():
    first = NOW + timedelta(days=1)
    second = NOW + timedelta(days=2)
    state = {
        "t1": {
            "next_due": second.isoformat(),
            "due_soon_fired": True,
            "overdue_fired": False,
            "announced": [
                ("overdue", first.isoformat()),
                ("due_soon", second.isoformat()),
            ],
        }
    }
    tasks = {"t1": _task(next_due=first)}
    fired, state = t.detect_transitions(state, tasks, now=first + timedelta(hours=1))
    # The bus gets the overdue of the old date again, with no push.
    assert _names(fired) == [EVENT_TASK_OVERDUE]
    assert state["t1"]["announced"] == [
        ("due_soon", second.isoformat()),
        ("overdue", first.isoformat()),
    ]


def test_an_overdue_of_a_new_date_still_sends_a_push():
    prev = {"t1": {"announced": [("overdue", "2026-01-01T00:00:00+00:00")]}}
    fired = [(EVENT_TASK_OVERDUE, {"task_id": "t1", "next_due": "2026-02-01"})]
    assert t.auto_crossings(prev, fired) == [("overdue", "t1")]
    old = [
        (EVENT_TASK_OVERDUE, {"task_id": "t1", "next_due": "2026-01-01T00:00:00+00:00"})
    ]
    assert t.auto_crossings(prev, old) == []


def test_a_held_back_overdue_does_not_stop_the_crossings_after_it():
    prev = {"t1": {"announced": [("overdue", "2026-01-01T00:00:00+00:00")]}}
    fired = [
        (
            EVENT_TASK_OVERDUE,
            {"task_id": "t1", "next_due": "2026-01-01T00:00:00+00:00"},
        ),
        (
            EVENT_TASK_OVERDUE,
            {"task_id": "t2", "next_due": "2026-01-01T00:00:00+00:00"},
        ),
    ]
    assert t.auto_crossings(prev, fired) == [("overdue", "t2")]
