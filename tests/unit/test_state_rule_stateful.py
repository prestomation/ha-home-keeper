"""An "is not" rule is the "is" rule turned around: the state machine.

The real store and the real sensor watcher run on 2 tasks. Task A reads an entity with
many states, as a printer. Task B reads an entity that is a copy of it with 2 states:
the known one and ``other``. So "A is not ready" and "B is other" are the same rule, and
"A is ready" and "B is ready" too. The rules report states, edit both tasks, let time
pass for a hold, complete, skip, trigger, reload and restart. The machine checks:

1. Both tasks have the same due state, completions and skips after each step.
2. No state, or a state that a pass already handled, makes no task due.
3. After Done or Skip, a task is due again only after its condition was false. An edit,
   or a request of a person, starts again.

Run just these: `pytest tests/unit -m property`.
"""

from __future__ import annotations

import os
import types
from datetime import timedelta
from typing import Any

import pytest
from hypothesis import settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, initialize, rule

# The module skips itself, and so this one, in the lane without a real Home Assistant.
from test_definition_edit_stateful import _START, _Home

from custom_components.home_keeper import sensor_watcher
from custom_components.home_keeper import store as store_mod

pytestmark = pytest.mark.property

KNOWN = "ready"
MANY, COPY = "sensor.printer", "sensor.copy"
_NO_STATE = ("unavailable", "unknown", "", None)
#: The entity is unavailable and still has its attributes.
_OFFLINE = "offline"
_STATES = st.sampled_from(
    [KNOWN, KNOWN, "printing", "error", "Ready", _OFFLINE, *_NO_STATE]
)
#: The known value of an attribute can be a boolean, a number or a list.
_KNOWN_VALUES = st.sampled_from([KNOWN, True, 21.0, ["a", "b"]])


class _Pair(_Home):
    """Task A on the entity with many states, and task B on its copy."""

    #: The raw value that :data:`KNOWN` stands for.
    known: Any = KNOWN

    async def _make_store(self) -> Any:
        store = store_mod.HomeKeeperStore(self.hass)
        self.ids = {}
        for entity_id in (MANY, COPY):
            sensor = {"entity_id": entity_id, "mode": "state", "state": KNOWN}
            task = await store.add_task(
                {"name": entity_id, "recurrence_type": "sensor", "sensor": sensor}
            )
            self.ids[entity_id] = task["id"]
        return store

    def report(self, state: str | None, attribute: str | None, is_not: bool) -> None:
        """Both entities report *state*, as their state or in an attribute.

        "Is not" reads no value in an attribute that holds a text such as ``unknown``,
        and "is" reads that text. So the copy has no value there for "is not".
        """
        offline, state = state == _OFFLINE, KNOWN if state == _OFFLINE else state
        if offline and attribute is None:
            state = "unavailable"
        copy = state if state in _NO_STATE or state == KNOWN else "other"
        if is_not and attribute is not None and state in _NO_STATE:
            copy = None
        for entity_id, value in ((MANY, state), (COPY, copy)):
            if value is None and attribute is None:
                self.states.pop(entity_id, None)
                continue
            self.states[entity_id] = types.SimpleNamespace(
                state="unavailable" if offline else "on" if attribute else value,
                attributes={attribute: self.known if value == KNOWN else value}
                if attribute
                else {},
                last_updated=self.now,
                last_reported=self.now,
            )

    def each(self, make: Any) -> None:
        for task_id in self.ids.values():
            self._run(lambda task_id=task_id: make(task_id))

    def look(self, entity_id: str) -> tuple[Any, ...]:
        task = self.store.get_tasks()[self.ids[entity_id]]
        return (
            task["next_due"],
            len(task["completions"]),
            len(task.get("skips") or []),
        )

    @property
    def is_due(self) -> bool:
        return self.look(MANY)[0] is not None

    def reload(self) -> None:
        """A new watcher that keeps the edge state, as a reload of the entry does."""
        coordinator = types.SimpleNamespace(
            store=self.store, declarative_sync=None, async_request_refresh=None
        )
        entry: Any = types.SimpleNamespace(entry_id="e1")
        self.watcher = sensor_watcher.SensorTaskWatcher(self.hass, entry, coordinator)
        self._run(self.watcher.async_baseline)


class StateRules(RuleBasedStateMachine):
    @initialize(
        attribute=st.sampled_from([None, None, "mode"]),
        is_not=st.booleans(),
        hold=st.sampled_from([0, 0, 300]),
        clear=st.booleans(),
        known=_KNOWN_VALUES,
    )
    def start(self, attribute, is_not, hold, clear, known=KNOWN):
        self.pair = _Pair()
        if attribute:
            self.pair.known = known
        self.attribute = attribute
        self.state: str | None = KNOWN
        self.requested = False
        self.last_met: bool | None = None
        self.pair.report(KNOWN, attribute, is_not)
        self.edit(is_not, hold, clear)

    def _met(self) -> bool | None:
        if self.state == _OFFLINE:
            return None
        if self.state in _NO_STATE:
            # "Is ready" reads the text of an attribute, as it always did.
            text = self.state is not None and self.attribute is not None
            return False if text and not self.is_not else None
        return (self.state != KNOWN) is self.is_not

    def _check(self) -> None:
        assert self.pair.look(MANY) == self.pair.look(COPY)

    def _pass(self) -> None:
        was_due, met = self.pair.is_due, self._met()
        self.pair.tick()
        if met is not None:
            self.edited = False
            self.last_met = met
        self._check()
        if met is False:
            self.may_arm = True
        if self.pair.is_due and not was_due:
            assert met is True
            assert self.may_arm
        if met is None:
            assert self.pair.is_due == was_due
        if met is False and self.clear and was_due:
            assert not self.pair.is_due or self.requested
        if self.pair.is_due:
            self.may_arm = False

    @rule(state=_STATES)
    def report(self, state):
        self.state = state
        self.pair.report(state, self.attribute, self.is_not)
        self._pass()

    @rule(seconds=st.sampled_from([0, 30, 60, 300]))
    def wait(self, seconds):
        self.pair.now += timedelta(seconds=seconds)
        self._pass()

    @rule(is_not=st.booleans(), hold=st.sampled_from([0, 0, 300]), clear=st.booleans())
    def edit(self, is_not, hold, clear):
        before = self.pair.look(MANY)[1:]
        self.pair.report(self.state, self.attribute, is_not)
        more = {"mode": "state", "for_seconds": hold, "clear_on_recover": clear}
        if self.attribute:
            more["attribute"] = self.attribute
        known = str(self.pair.known)
        rules = {
            MANY: {"not_state" if is_not else "state": known},
            COPY: {"state": "other" if is_not else known},
        }
        for entity_id, task_id in self.pair.ids.items():
            sensor = {"entity_id": entity_id, **more, **rules[entity_id]}
            self.pair._run(
                lambda task_id=task_id, sensor=sensor: self.pair.store.update_task(
                    task_id, {"sensor": sensor}
                )
            )
        self.is_not, self.clear = is_not, clear
        self.may_arm = self.edited = True
        self._check()
        # An edit completes nothing.
        assert self.pair.look(MANY)[1:] == before

    @rule()
    def done(self):
        self.pair.step()
        self.pair.each(self.pair.store.complete_task)
        self._decided()

    @rule()
    def skip(self):
        if self.pair.is_due:
            self.pair.step()
            self.pair.each(self.pair.store.skip_task)
            self._decided()

    def _decided(self) -> None:
        self.requested = False
        # The condition is false already, or no pass had an answer for the edit yet.
        self.may_arm = self.edited or self.last_met is False
        self._check()
        self._pass()

    @rule()
    def request(self):
        self.pair.step()
        self.pair.each(self.pair.store.trigger_task)
        self.requested = True
        self._check()

    @rule()
    def reload(self):
        self.pair.reload()
        self._pass()

    @rule()
    def restart(self):
        self.pair.restart()
        self._pass()


StateRules.TestCase.settings = settings(
    # Fixed in CI. `HK_STATEFUL_EXAMPLES` lets a developer search longer by hand.
    max_examples=int(os.environ.get("HK_STATEFUL_EXAMPLES", "300")),
    stateful_step_count=15,
    deadline=None,
    # `HK_STATEFUL_SEARCH=1` draws new sequences on each run for a long search.
    derandomize=not os.environ.get("HK_STATEFUL_SEARCH"),
    database=None,
)
TestStateRules = StateRules.TestCase


# ── 1 sequence each ──────────────────────────────────────────────────────────


def _machine(*, hold: int = 0, clear: bool = False) -> StateRules:
    machine = StateRules()
    machine.start(attribute=None, is_not=True, hold=hold, clear=clear)
    machine.report(KNOWN)
    assert not machine.pair.is_due
    return machine


def test_a_task_is_due_when_the_state_leaves_the_known_one():
    machine = _machine()
    for no_state in _NO_STATE:
        machine.report(no_state)
        assert not machine.pair.is_due
    machine.report("printing")
    assert machine.pair.is_due


def test_after_done_the_state_must_go_back_and_leave_again():
    machine = _machine()
    machine.report("printing")
    machine.done()
    for state in ("error", "unavailable", "printing"):
        machine.report(state)
        assert not machine.pair.is_due
    machine.report(KNOWN)
    machine.report("error")
    assert machine.pair.is_due


@pytest.mark.parametrize("start_again", ["restart", "reload"])
def test_a_start_does_not_make_a_completed_task_due_again(start_again):
    machine = _machine()
    machine.report("printing")
    machine.done()
    getattr(machine, start_again)()
    machine.wait(60)
    assert not machine.pair.is_due
    machine.report(KNOWN)
    machine.report("printing")
    assert machine.pair.is_due


def test_auto_clear_completes_the_task_when_the_known_state_is_back():
    machine = _machine(clear=True)
    machine.report("printing")
    machine.report("unavailable")
    assert machine.pair.is_due
    machine.report(KNOWN)
    assert machine.pair.look(MANY) == (None, 1, 0)


def test_no_state_ends_a_hold():
    # Each pass takes 1 minute more.
    machine = _machine(hold=300)
    machine.report("printing")
    machine.wait(60)
    machine.report("unavailable")
    machine.report("printing")
    machine.wait(30)
    assert not machine.pair.is_due
    machine.wait(300)
    assert machine.pair.is_due


def test_an_edit_from_is_to_is_not_ends_the_due_date_with_no_completion():
    machine = _machine()
    machine.edit(False, 0, True)
    machine.wait(0)
    assert machine.pair.is_due
    machine.edit(True, 0, True)
    machine.wait(0)
    assert machine.pair.look(MANY) == (None, 0, 0)
    assert machine.pair.now > _START
