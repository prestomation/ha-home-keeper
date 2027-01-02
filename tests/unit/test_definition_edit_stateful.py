"""An edit of a sensor definition never records a completion: the state machine.

The real store and the real sensor watcher run on 1 task with Auto-clear and a linked
part that counts its stock. The rules change the reading, edit the condition, run a
pass, complete, undo and restart, in any order. So an edit and a reading can come with
no pass between them. The machine checks:

1. An edit, and the pass after it, add no completion and leave the stock as it is.
2. A due task with a readable entity has a condition that is true, after each pass.
3. The stock is the first stock minus the completions in the log.

The step tests at the end hold 1 sequence each. Run just these:
`pytest tests/unit -m property`.
"""

from __future__ import annotations

import asyncio
import os
import types
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from hypothesis import settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, invariant, rule

try:
    from homeassistant.util import dt as dt_util

    from custom_components.home_keeper import assets, sensor_watcher
    from custom_components.home_keeper import store as store_mod
except ImportError as err:  # pragma: no cover - the lane without a real HA
    pytest.skip(
        f"the store needs a real Home Assistant: {err}", allow_module_level=True
    )

pytestmark = pytest.mark.property

PROBE = "sensor.probe"
_STOCK = 1000
_START = datetime(2026, 3, 1, 12, tzinfo=UTC)
_READINGS = st.sampled_from(["10", "20", "30", "40", "unavailable"])
_LIMITS = st.sampled_from([15, 25, 35])


class _Disk:
    """Home Assistant's ``Store`` helper, in memory."""

    def __init__(self, *_args: object) -> None:
        pass

    async def async_save(self, _data: dict) -> None:
        await asyncio.sleep(0)


class _Home:
    """The store and the watcher over a fake ``hass`` with 1 entity."""

    def __init__(self) -> None:
        self.now = _START
        self.states: dict[str, Any] = {}
        self.fired: list[str] = []
        self.hass = types.SimpleNamespace(
            data={},
            states=types.SimpleNamespace(get=self.states.get),
            bus=types.SimpleNamespace(
                async_fire=lambda name, data, context=None: self.fired.append(name)
            ),
        )
        self.clock = types.SimpleNamespace(
            **{**vars(dt_util), "now": lambda: self.now, "as_local": lambda when: when}
        )
        self.store = self._run(lambda: self._make_store())
        self.set("10")
        self._run(lambda: self._start_watcher())

    def _run(self, make: Any) -> Any:
        """Run 1 step with the fake disk and the fake clock."""
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(store_mod, "Store", _Disk)
            patch.setattr(store_mod, "dt_util", self.clock)
            patch.setattr(store_mod, "async_dispatcher_send", lambda *args: None)
            patch.setattr(sensor_watcher, "dt_util", self.clock)
            patch.setattr(
                sensor_watcher,
                "async_track_state_change_event",
                lambda *args: lambda: None,
            )
            # A hold runs out at the next pass, and not in a timer.
            patch.setattr(
                sensor_watcher, "async_track_point_in_time", lambda *args: lambda: None
            )
            return asyncio.run(make())

    async def _make_store(self) -> Any:
        store = store_mod.HomeKeeperStore(self.hass)
        asset = assets.build_asset(
            {
                "name": "Boiler",
                "kind": "virtual",
                "parts": [{"name": "Filter", "type": "consumable", "stock": _STOCK}],
            },
            now=self.now,
        )
        store._assets[asset["id"]] = asset
        self.part = asset["parts"][0]
        task = await store.add_task(
            {
                "name": "Clean",
                "recurrence_type": "sensor",
                "sensor": self.binding(">", 25),
            }
        )
        self.task_id = task["id"]
        await store.set_task_consumable(self.task_id, asset["id"], self.part["id"])
        return store

    async def _start_watcher(self) -> None:
        """A watcher with no edge state, as after a restart."""
        self.hass.data.clear()
        coordinator = types.SimpleNamespace(
            store=self.store, declarative_sync=None, async_request_refresh=None
        )
        entry: Any = types.SimpleNamespace(entry_id="e1")
        self.watcher = sensor_watcher.SensorTaskWatcher(self.hass, entry, coordinator)
        await self.watcher.async_baseline()

    @staticmethod
    def binding(comparison: str, limit: int) -> dict[str, Any]:
        return {
            "entity_id": PROBE,
            "mode": "threshold",
            "comparison": comparison,
            "value": limit,
            "clear_on_recover": True,
        }

    @property
    def task(self) -> dict[str, Any]:
        return self.store.get_tasks()[self.task_id]

    @property
    def due(self) -> bool:
        return self.task["next_due"] is not None

    def set(self, value: str) -> None:
        self.states[PROBE] = types.SimpleNamespace(
            state=value, attributes={}, last_updated=self.now, last_reported=self.now
        )

    def step(self) -> None:
        self.now += timedelta(minutes=1)

    def edit(self, binding: dict) -> None:
        self.step()
        self._run(lambda: self.store.update_task(self.task_id, {"sensor": binding}))

    def tick(self) -> None:
        self.step()
        self._run(lambda: self.watcher.async_evaluate(refresh=False))

    def complete(self) -> None:
        self.step()
        self._run(lambda: self.store.complete_task(self.task_id))

    def undo(self, ts: str) -> None:
        self._run(lambda: self.store.delete_completion(self.task_id, ts))

    def restart(self) -> None:
        self._run(self._start_watcher)

    def met(self) -> bool | None:
        """The condition for the reading now, worked out from the binding alone."""
        state = self.states[PROBE].state
        cfg = self.task["sensor"]
        if state == "unavailable":
            return None
        if cfg["mode"] == "state":
            wanted = cfg.get("state", cfg.get("not_state"))
            return (state == wanted) is ("state" in cfg)
        value = float(cfg["value"])
        reading = float(state)
        return reading > value if cfg["comparison"] == ">" else reading < value


def _state_rule(key: str, text: str) -> dict[str, Any]:
    return {
        "entity_id": PROBE,
        "mode": "state",
        key: text,
        "clear_on_recover": True,
    }


#: A limit, or a state rule with "is" or "is not".
_BINDINGS = st.one_of(
    st.builds(_Home.binding, st.sampled_from("<>"), _LIMITS),
    st.builds(
        _state_rule,
        st.sampled_from(["state", "not_state"]),
        st.sampled_from(["10", "30"]),
    ),
)


class DefinitionEdits(RuleBasedStateMachine):
    def __init__(self) -> None:
        super().__init__()
        self.home = _Home()

    def _trace(self) -> tuple[list[str], Any]:
        home = self.home
        return [e["ts"] for e in home.task["completions"]], home.part["stock"]

    @rule(value=_READINGS)
    def reading_and_pass(self, value):
        self.home.set(value)
        self.home.tick()

    @rule(value=_READINGS, binding=_BINDINGS)
    def edit_with_a_new_reading(self, value, binding):
        """A reading that the watcher did not evaluate before the edit."""
        before = self._trace()
        same = binding == self.home.task["sensor"]
        self.home.set(value)
        self.home.edit(binding)
        assert self._trace() == before
        if not same:
            self.home.tick()
            assert self._trace() == before

    @rule(binding=_BINDINGS, restart=st.booleans())
    def edit(self, binding, restart):
        self.home.tick()
        before = self._trace()
        self.home.edit(binding)
        if restart:
            self.home.restart()
        self.home.tick()
        assert self._trace() == before

    @rule(value=_READINGS, binding=_BINDINGS)
    def edit_with_no_reading(self, value, binding):
        """The first reading after the edit completes nothing, whatever it says."""
        self.home.set("unavailable")
        self.home.tick()
        before, due = self._trace(), self.home.due
        if binding == self.home.task["sensor"]:
            return
        self.home.edit(binding)
        self.home.tick()
        assert self.home.due == due
        self.home.set(value)
        self.home.tick()
        assert self._trace() == before

    @rule()
    def restart(self):
        self.home.restart()

    @rule()
    def done(self):
        self.home.complete()

    @rule(data=st.data())
    def delete_an_entry(self, data):
        entries = self.home.task["completions"]
        if entries:
            count = len(entries)
            self.home.undo(data.draw(st.sampled_from(entries))["ts"])
            self.home.tick()
            assert len(self.home.task["completions"]) == count - 1

    @invariant()
    def stock_follows_the_log(self):
        used = len(self.home.task["completions"])
        assert self.home.part["stock"] == _STOCK - used

    @invariant()
    def a_due_task_has_a_true_condition(self):
        # Only a pass can end a due date for a reading that went back to normal.
        self.home.tick()
        if self.home.due:
            assert self.home.met() is not False


DefinitionEdits.TestCase.settings = settings(
    # Fixed in CI. `HK_STATEFUL_EXAMPLES` lets a developer search longer by hand.
    max_examples=int(os.environ.get("HK_STATEFUL_EXAMPLES", "600")),
    stateful_step_count=12,
    deadline=None,
    # `HK_STATEFUL_SEARCH=1` draws new sequences on each run for a long search.
    derandomize=not os.environ.get("HK_STATEFUL_SEARCH"),
    database=None,
)
TestDefinitionEdits = DefinitionEdits.TestCase


def _due_home() -> _Home:
    home = _Home()
    home.set("30")
    home.tick()
    assert home.due
    return home


def test_a_higher_limit_makes_the_task_wait():
    home = _due_home()
    home.edit(home.binding(">", 35))
    assert not home.due
    home.tick()
    assert home.task["completions"] == []
    assert home.part["stock"] == _STOCK
    assert "home_keeper_task_completed" not in home.fired


def test_a_reading_that_goes_back_to_normal_still_completes_the_task():
    home = _due_home()
    home.set("10")
    home.tick()
    assert len(home.task["completions"]) == 1
    assert home.part["stock"] == _STOCK - 1
