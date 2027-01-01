"""The completion action as a state machine, in real Home Assistant (#660).

Each rule is 1 thing that a user, a sensor or Home Assistant does: Done, Done with an
old date, Undo, a change of the choice, a rename, an entity that goes and comes back,
an import, a reload, a restart and time. The rules come in any order.

The invariants:

1. Each completion makes at most 1 call, and a call always belongs to a Done.
2. An undo while the run waits means no call, for ever.
3. A result is "done" only if the call was made and the entity agrees at that moment.
4. A choice that is broken for longer than the wait has a notice, and a choice that
   works has none.
5. No run waits after its 10 seconds.

The nightly run on the Home Assistant beta runs this file too, so a change in Home
Assistant that breaks a rule shows before a user gets it.

The machine is synchronous, so it runs in a thread and gives each step to the loop of
Home Assistant. 1 Home Assistant serves every example: the setup takes most of the
time, and each example deletes its task.
"""

from __future__ import annotations

import asyncio
from collections import Counter
from collections.abc import Coroutine
from datetime import timedelta
from typing import Any

import pytest
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from hypothesis import HealthCheck, settings
from hypothesis import strategies as st
from hypothesis.stateful import (
    RuleBasedStateMachine,
    initialize,
    invariant,
    precondition,
    rule,
    run_state_machine_as_test,
)

from custom_components.home_keeper.const import DOMAIN, ORIGIN_SENSOR_RECOVER

from .action_home import COUNTER, HELPER, SCRIPT, ActionHome

pytestmark = pytest.mark.property

RENAMED = "input_boolean.filter_renamed"
CHOICES = ("helper", COUNTER, SCRIPT, None)

# The script counts up, so its effect does not depend on the other choices.
SCRIPTS = {
    "reset_all": {
        "sequence": [
            {"action": "input_button.press"}
            | {"target": {"entity_id": "input_button.reset"}}
        ]
    }
}


@pytest.fixture
def hk_store() -> dict[str, Any]:
    return {"tasks": {}, "assets": {}}


class Watch:
    """What Home Assistant saw: the calls of the runs, and each result that is wrong."""

    def __init__(self, home: ActionHome) -> None:
        self.home = home
        self.calls: Counter[str] = Counter()
        self.wrong: list[str] = []
        home.hass.bus.async_listen("call_service", self._handle_call)
        home.hass.bus.async_listen(
            "home_keeper_task_action_finished", self._handle_result
        )

    @callback
    def _handle_call(self, event: Event) -> None:
        # The script makes its own call with the context of the run. It is not a
        # second run, so only the call that Home Keeper makes counts.
        if (event.data["domain"], event.data["service"]) in {
            ("input_boolean", "turn_off"),
            ("counter", "reset"),
            ("script", "reset_all"),
        }:
            self.calls[event.context.id] += 1

    @callback
    def _handle_result(self, event: Event) -> None:
        if event.data["result"] != "done":
            return
        entity_id = event.data["action_entity_id"]
        if self.calls[event.context.id] != 1:
            self.wrong.append(f"{entity_id} is done with no call")
        wanted = {COUNTER: "3", HELPER: "off", RENAMED: "off"}.get(entity_id)
        if wanted is not None and self.home.state(entity_id) != wanted:
            self.wrong.append(f"{entity_id} is done, but it is not {wanted}")


class CompletionActionMachine(RuleBasedStateMachine):
    home: ActionHome
    watch: Watch
    loop: asyncio.AbstractEventLoop

    def __init__(self) -> None:
        super().__init__()
        self.task_id = ""
        self.choice: str | None = "helper"
        self.helper = HELPER
        self.gone: set[str] = set()
        self.broken_for = 0.0
        self.allowed: set[str] = set()
        # The run that must come to its end, if nothing stops it.
        self.expected: str | None = None
        self.forbidden: set[str] = set()

    def run_step(self, step: Coroutine[Any, Any, Any]) -> Any:
        return asyncio.run_coroutine_threadsafe(step, self.loop).result(timeout=60)

    # ── what the machine knows ───────────────────────────────────────────────
    def entity(self, choice: str | None) -> str | None:
        return self.helper if choice == "helper" else choice

    @property
    def broken(self) -> bool:
        return self.choice is not None and self.entity(self.choice) in self.gone

    def entries(self) -> list[dict[str, Any]]:
        return self.home.entries(self.task_id)

    # ── rules ────────────────────────────────────────────────────────────────
    @initialize()
    def add_the_task(self) -> None:
        self.task_id = self.run_step(self.home.add(self.helper))

    @rule()
    def done(self) -> None:
        async def step() -> None:
            # The helper is dirty again, so the action has work to do.
            for entity_id, value in ((self.helper, "on"), (COUNTER, "5")):
                if (state := self.home.hass.states.get(entity_id)) is not None:
                    self.home.hass.states.async_set(entity_id, value, state.attributes)
            await self.home.done(self.task_id)

        self.run_step(step())
        result = self.entries()[-1].get("action_result")
        if self.choice is None:
            assert result is None
            return
        assert result is not None
        assert result["state"] == "waiting"
        assert result["entity_id"] == self.entity(self.choice)
        self.allowed.add(result["context_id"])
        self.expected = result["context_id"]

    @rule()
    def a_sensor_completes_it(self) -> None:
        self.run_step(self.home.done(self.task_id, origin=ORIGIN_SENSOR_RECOVER))
        assert "action_result" not in self.entries()[-1]

    @precondition(lambda self: self.entries())
    @rule(days=st.integers(1, 400))
    def done_with_an_old_date(self, days: int) -> None:
        oldest = min(dt_util.parse_datetime(e["ts"]) for e in self.entries())
        ts = (oldest - timedelta(days=days)).isoformat()
        self.run_step(self.home.done(self.task_id, completed_at=ts))
        (entry,) = [e for e in self.entries() if e["ts"] == ts]
        assert "action_result" not in entry

    @precondition(lambda self: self.entries())
    @rule(data=st.data())
    def undo(self, data: st.DataObject) -> None:
        index = data.draw(st.integers(0, len(self.entries()) - 1))
        entry = self.entries()[index]
        result = entry.get("action_result") or {}
        if result.get("context_id") == self.expected:
            self.expected = None
        if result.get("state") == "waiting":
            self.forbidden.add(result["context_id"])
        self.run_step(self.home.undo(self.task_id, entry["ts"]))

    @rule(seconds=st.sampled_from([1, 4, 9, 12, 65, 65]))
    def time_passes(self, seconds: int) -> None:
        self.run_step(self.home.wait(seconds))
        if self.broken:
            self.broken_for += seconds
        if seconds > 10:
            results = [e.get("action_result") or {} for e in self.entries()]
            states = {r.get("context_id"): r.get("state") for r in results}
            assert not {"waiting", "started"} & set(states.values())
            if self.expected is not None:
                assert states[self.expected] in ("done", "failed")

    @rule(choice=st.sampled_from(CHOICES))
    def choose(self, choice: str | None) -> None:
        entity_id = self.entity(choice)
        action = {"entity_id": entity_id} if entity_id else None
        self.run_step(
            self.home.call(
                "update_task", task_id=self.task_id, completion_action=action
            )
        )
        if choice != self.choice:
            self.broken_for = 0.0
            self.expected = None
        self.choice = choice

    @precondition(lambda self: self.choice is not None and not self.broken)
    @rule()
    def the_entity_of_the_choice_goes(self) -> None:
        self.an_entity_goes(self.choice)

    @rule(choice=st.sampled_from(["helper", COUNTER, SCRIPT]))
    def another_entity_goes(self, choice: str) -> None:
        self.an_entity_goes(choice)

    def an_entity_goes(self, choice: str | None) -> None:
        entity_id = self.entity(choice)
        if entity_id is None or entity_id in self.gone:
            return

        async def step() -> None:
            self.home.hass.states.async_remove(entity_id)
            await self.home.settle(background=False)

        self.run_step(step())
        self.gone.add(entity_id)

    @precondition(lambda self: self.gone)
    @rule(data=st.data())
    def an_entity_comes_back(self, data: st.DataObject) -> None:
        entity_id = data.draw(st.sampled_from(sorted(self.gone)))

        async def step() -> None:
            await _bring_back(self.home, entity_id)

        self.run_step(step())
        self.gone.discard(entity_id)
        if not self.broken:
            self.broken_for = 0.0

    @precondition(lambda self: self.helper not in self.gone)
    @rule()
    def a_user_renames_the_helper(self) -> None:
        new = RENAMED if self.helper == HELPER else HELPER

        async def step() -> None:
            registry = er.async_get(self.home.hass)
            registry.async_update_entity(self.helper, new_entity_id=new)
            await self.home.settle(background=False)

        self.run_step(step())
        self.helper = new
        if self.choice == "helper":
            action = self.home.store.get_task(self.task_id)["completion_action"]
            assert action == {"entity_id": new}

    @rule()
    def an_import_writes_the_task_again(self) -> None:
        """A backup has no results, and an import starts no run."""
        before = {
            e["action_result"]["context_id"]
            for e in self.entries()
            if "action_result" in e
        }

        async def step() -> None:
            saved = await self.home.call("export_data", response=True)
            assert "action_result" not in str(saved)
            report = await self.home.call(
                "import_data", response=True, document=saved["document"]
            )
            assert report["ok"], report

        self.run_step(step())
        after = [e["action_result"] for e in self.entries() if "action_result" in e]
        assert {result["context_id"] for result in after} <= before

    @rule()
    def home_keeper_reloads(self) -> None:
        self.run_step(self.home.reload())
        self.new_wait()

    @rule()
    def home_assistant_restarts(self) -> None:
        self.run_step(self.home.restart())
        self.new_wait()

    def new_wait(self) -> None:
        """A new start counts the wait again, but it keeps a notice."""
        if self.home.notice(self.task_id) is None:
            self.broken_for = 0.0

    # ── invariants ───────────────────────────────────────────────────────────
    @invariant()
    def each_completion_makes_at_most_1_call(self) -> None:
        calls = self.watch.calls
        assert all(count == 1 for count in calls.values()), calls
        assert set(calls) <= self.allowed
        assert not set(calls) & self.forbidden

    @invariant()
    def a_done_result_is_true(self) -> None:
        assert self.watch.wrong == []

    @invariant()
    def a_broken_choice_has_a_notice(self) -> None:
        if not self.task_id:
            return
        notice = self.home.notice(self.task_id)
        if not self.broken:
            assert notice is None
        elif self.broken_for > 60:
            assert notice is not None
            assert notice.translation_key == "completion_action_missing"

    def teardown(self) -> None:
        async def step() -> None:
            # Read the state, and not what the machine believes: a failed example
            # can stop between the 2, and the next example must start the same.
            if self.home.store.get_task(self.task_id):
                await self.home.call("delete_task", task_id=self.task_id)
            registry = er.async_get(self.home.hass)
            for entity_id in (HELPER, RENAMED, COUNTER, SCRIPT):
                if registry.async_get(entity_id):
                    await _bring_back(self.home, entity_id)
            if registry.async_get(RENAMED):
                registry.async_update_entity(RENAMED, new_entity_id=HELPER)
                await self.home.settle(background=False)
            self.home.ahead = 0.0
            self.watch.calls.clear()
            self.watch.wrong.clear()

        self.run_step(step())


async def _bring_back(home: ActionHome, entity_id: str) -> None:
    """Write the state that the real entity has, as its integration does."""
    if home.hass.states.get(entity_id) is None:
        value, attributes = {
            COUNTER: ("5", {"initial": 3}),
            SCRIPT: ("off", {"last_triggered": None, "mode": "single", "current": 0}),
        }.get(entity_id, ("on", {}))
        home.hass.states.async_set(entity_id, value, attributes)
    await home.settle(background=False)


async def test_the_completion_action_in_any_order(hass: HomeAssistant, hk) -> None:
    home = ActionHome(hass, hk)
    await home.set_up_helpers(SCRIPTS)
    CompletionActionMachine.home = home
    CompletionActionMachine.watch = Watch(home)
    CompletionActionMachine.loop = asyncio.get_running_loop()
    await asyncio.to_thread(
        run_state_machine_as_test,
        CompletionActionMachine,
        settings=settings(
            max_examples=100,
            stateful_step_count=25,
            deadline=None,
            suppress_health_check=list(HealthCheck),
        ),
    )
    assert DOMAIN in hass.config.components
