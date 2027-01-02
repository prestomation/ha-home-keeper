"""When a broken completion action gets its repair notice (#660).

``find_fault`` says what is wrong with a choice, and ``notice_step`` says when the user
learns it. The model at the end works out the second answer on its own, from the whole
history of the checks.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import hk_completion_actions as ca
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

START = datetime(2026, 12, 31, 12, tzinfo=UTC)
HELPER = "input_boolean.filter_dirty"
SCRIPT = "script.reset_all"


def _task(entity_id: str | None, **result) -> dict:
    ended = {"state": ca.FAILED, "entity_id": entity_id, "at": START.isoformat()}
    done = {"ts": "a", "action_result": {**ended, **result}}
    return {
        "completion_action": {"entity_id": entity_id} if entity_id else None,
        "completions": [done] if result else [],
    }


def _steps(*actions: str, template: bool = False, text: str = "h1") -> ca.ScriptSteps:
    return ca.ScriptSteps(ca.ScriptCalls(frozenset(actions), template), text)


def _find(task, error=None, *, restored=False, services=(), script=None):
    return ca.find_fault(
        task,
        error,
        restored=restored,
        has_service={"input_boolean.turn_off", *services}.__contains__,
        read_script=lambda: script,
    )


UNKNOWN = {"error": "unknown_action", "message": "light.gone"}


# ── What is wrong ────────────────────────────────────────────────────────────
@pytest.mark.parametrize("entity_id", [None, HELPER, SCRIPT])
def test_a_good_choice_has_no_fault(entity_id):
    assert _find(_task(entity_id), script=_steps("input_boolean.turn_off")) is None


def test_no_choice_has_no_fault_whatever_the_last_run_did():
    assert _find(_task(None, **UNKNOWN), "missing") is None


@pytest.mark.parametrize(
    ("entity_id", "restored", "wait"),
    [
        (HELPER, False, 60),
        (HELPER, True, 600),
        # Only a reload of the scripts can add a script.
        (SCRIPT, False, 60),
        (SCRIPT, True, 60),
    ],
)
def test_an_entity_that_is_gone(entity_id, restored, wait):
    fault = _find(_task(entity_id, **UNKNOWN), "missing", restored=restored)
    assert fault == (ca.NOTICE_MISSING, "", wait)


def test_an_action_that_home_assistant_removed():
    fault = _find(_task("counter.cycles", **UNKNOWN))
    assert fault == (ca.NOTICE_NO_SERVICE, "counter.reset", 60)


def test_an_entity_that_used_an_unknown_action():
    task = _task(HELPER, **UNKNOWN)
    assert _find(task) == (ca.NOTICE_ENTITY_ACTION, "light.gone", 60)
    assert _find(task, services=["light.gone"]) is None


@pytest.mark.parametrize(
    ("entity_id", "error", "notice"),
    [
        (HELPER, "unavailable", None),
        (HELPER, "own_entity", None),
        (SCRIPT, "unavailable", ca.NOTICE_SCRIPT_INVALID),
        (SCRIPT, "own_entity", None),
    ],
)
def test_an_entity_that_is_there_but_cannot_be_used(entity_id, error, notice):
    fault = _find(_task(entity_id), error, script=_steps("light.gone"))
    assert (fault and fault.notice) == notice


@pytest.mark.parametrize(
    ("script", "last_hash", "services", "action"),
    [
        # Home Assistant does not give the steps: only the run tells.
        (None, None, (), "light.gone"),
        (None, "h1", (), "light.gone"),
        (None, None, ("light.gone",), None),
        # The steps name the action.
        (_steps("light.gone"), None, (), "light.gone"),
        (_steps("light.gone"), "h0", (), "light.gone"),
        (_steps("light.gone"), None, ("light.gone",), None),
        # A template can name it, until a user edits the script.
        (_steps(template=True), None, (), "light.gone"),
        (_steps(template=True), "h1", (), "light.gone"),
        (_steps(template=True), "h0", (), None),
        # The script does not use it any more.
        (_steps("input_boolean.turn_off"), "h1", (), None),
        # Another unknown action in the steps, the first one by name.
        (_steps("b.gone", "a.gone"), None, (), "a.gone"),
        (_steps("b.gone", "light.gone"), "h1", (), "light.gone"),
        (_steps("b.gone", "light.gone"), "h0", (), "b.gone"),
    ],
)
def test_a_script_with_an_unknown_action(script, last_hash, services, action):
    extra = {"script_hash": last_hash} if last_hash else {}
    task = _task(SCRIPT, **UNKNOWN, **extra)
    fault = _find(task, script=script, services=services)
    assert fault == (action and (ca.NOTICE_UNKNOWN_ACTION, action, 60))


def test_a_script_that_never_ran_is_checked_too():
    assert _find(_task(SCRIPT), script=None) is None
    fault = _find(_task(SCRIPT), script=_steps("light.gone"))
    assert fault == (ca.NOTICE_UNKNOWN_ACTION, "light.gone", 60)


# ── When the user learns it ──────────────────────────────────────────────────
FAULTS = (
    ca.Fault(ca.NOTICE_MISSING, wait=60),
    ca.Fault(ca.NOTICE_MISSING, wait=600),
    ca.Fault(ca.NOTICE_NO_SERVICE, "counter.reset", wait=60),
)
_CHECK = st.tuples(
    st.just("check"),
    st.sampled_from([0, 1, 59, 60, 61, 599, 600]),
    st.sampled_from([None, *FAULTS]),
)
_RUN = st.tuples(
    st.just("run"), st.sampled_from([None, "missing", "unknown_action", "error"])
)


@pytest.mark.property
@settings(max_examples=400)
@given(st.lists(st.one_of(_CHECK, _CHECK, _RUN, st.just(("restart",))), max_size=14))
def test_notice_step_agrees_with_the_history(steps):
    """A notice shows if the fault lasted, if a run proved it, or if it showed before.

    Kills each change of the wait, of the 3 parts of the proof and of the reset.
    """
    now, runs, started = 0.0, 0, START
    clock, ended, shown = ca.NoticeClock(), {}, False
    # The model: since when this notice is the fault, and what the last run proved.
    streak: tuple[str, float] | None = None
    proved = False
    for step in steps:
        if step[0] == "run":
            runs += 1
            at = (START + timedelta(seconds=now)).isoformat()
            ended = {"at": at, "context_id": f"run{runs}", "error": step[1]}
            proved = step[1] in ("missing", "unknown_action")
            continue
        if step[0] == "restart":
            # Later than the last run. The notice stays, but it is not active.
            now += 1
            started = START + timedelta(seconds=now)
            clock, shown, streak, proved = ca.NoticeClock(), False, None, False
            continue
        _, seconds, fault = step
        now += seconds
        clock, wait = ca.notice_step(
            clock, fault, ended, now=now, started=started, shown=shown
        )
        if fault is None:
            streak, proved, shown = None, False, False
            assert wait is None
            continue
        if streak is None or streak[0] != fault.notice:
            streak = (fault.notice, now)
        left = streak[1] + fault.wait - now
        expected = 0 if proved or shown or left <= 0 else left
        assert wait == expected
        shown = wait == 0


def test_a_run_in_the_same_moment_as_the_start_is_a_proof():
    ended = {"at": START.isoformat(), "context_id": "a", "error": "missing"}
    _clock, wait = ca.notice_step(
        ca.NoticeClock(), FAULTS[0], ended, now=5, started=START, shown=False
    )
    assert wait == 0
