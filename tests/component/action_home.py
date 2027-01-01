"""A home with 1 entity of each kind that a completion action can use (#660).

The entities are the real ones of Home Assistant. Only the time moves by hand.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from homeassistant.const import MATCH_ALL
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from pytest_homeassistant.common import async_fire_time_changed

from custom_components.home_keeper import action_runner
from custom_components.home_keeper.const import DOMAIN

from .conftest import coordinator

HELPER = "input_boolean.filter_dirty"
COUNTER = "counter.cycles"
INPUT_BUTTON = "input_button.reset"
BUTTON = "button.vacuum_reset"
SCRIPT = "script.reset_all"

SCRIPTS: dict[str, Any] = {
    "reset_all": {
        "sequence": [
            {"action": "input_boolean.turn_off", "target": {"entity_id": HELPER}},
        ]
    },
}


class ActionHome:
    """The integration with real helpers, and a record of the calls and the events."""

    def __init__(self, hass: HomeAssistant, entry: Any) -> None:
        self.hass, self.entry = hass, entry
        self.ahead = 0.0
        self.calls: list[tuple[str, str]] = []
        self.events: list[tuple[str, dict[str, Any]]] = []
        self.contexts: list[Any] = []

        @callback
        def record(event: Event) -> None:
            data = event.data
            if event.event_type == "call_service" and data["domain"] != DOMAIN:
                self.calls.append((data["domain"], data["service"]))
            elif event.event_type.startswith("home_keeper_"):
                name = event.event_type.removeprefix("home_keeper_")
                self.events.append((name, dict(data)))
                self.contexts.append(event.context)

        hass.bus.async_listen(MATCH_ALL, record)

    async def set_up_helpers(self, scripts: dict[str, Any] | None = None) -> None:
        hass = self.hass
        assert await async_setup_component(
            hass,
            "input_boolean",
            {"input_boolean": {"filter_dirty": {"initial": True}}},
        )
        assert await async_setup_component(
            hass, "counter", {"counter": {"cycles": {"initial": 3}}}
        )
        assert await async_setup_component(
            hass, "input_button", {"input_button": {"reset": {}}}
        )
        assert await async_setup_component(hass, "button", {})
        await self.set_up_scripts(SCRIPTS if scripts is None else scripts)
        await self.settle()

    async def set_up_scripts(self, scripts: dict[str, Any]) -> None:
        assert await async_setup_component(self.hass, "script", {"script": scripts})
        await self.hass.async_block_till_done()

    async def settle(self, *, background: bool = True) -> None:
        await self.hass.async_block_till_done(wait_background_tasks=background)

    async def wait(self, seconds: float, *, background: bool = True) -> None:
        """Move the clock of the timers by *seconds*.

        In 2 steps, because a timer that an earlier timer makes again does not fire
        in the same step.
        """
        for step in (min(seconds, 3.0), max(seconds - 3.0, 0.0)):
            self.ahead += step
            when = dt_util.utcnow() + timedelta(seconds=self.ahead)
            async_fire_time_changed(self.hass, when)
            await self.settle(background=background)

    async def refresh(self) -> None:
        """Do 1 pass of the coordinator now. New timers count from here."""
        self.ahead = 0.0
        await coordinator(self.hass).async_refresh()
        await self.settle(background=False)

    # ── Home Keeper ──────────────────────────────────────────────────────────
    @property
    def store(self) -> Any:
        return coordinator(self.hass).store

    async def call(self, service: str, /, *, response: bool = False, **data: Any):
        result = await self.hass.services.async_call(
            DOMAIN, service, data, blocking=True, return_response=response
        )
        await self.hass.async_block_till_done()
        return result

    async def add(self, entity_id: str | None = HELPER, **data: Any) -> str:
        fields: dict[str, Any] = {
            "name": "Clean the filter",
            "interval": 30,
            "unit": "days",
            **data,
        }
        if entity_id is not None:
            fields["completion_action"] = {"entity_id": entity_id}
        result = await self.call("add_task", response=True, **fields)
        return result["task_id"]

    async def done(self, task_id: str, **data: Any) -> str:
        """Complete the task; return the ``ts`` of the new completion."""
        before = {e["ts"] for e in self.entries(task_id)}
        await self.call("complete_task", task_id=task_id, **data)
        new = [e["ts"] for e in self.entries(task_id) if e["ts"] not in before]
        return new[0] if new else ""

    async def undo(self, task_id: str, ts: str) -> None:
        await self.call("delete_completion", task_id=task_id, ts=ts)

    def entries(self, task_id: str) -> list[dict[str, Any]]:
        return self.store.get_task(task_id)["completions"]

    def result(self, task_id: str, index: int = -1) -> dict[str, Any] | None:
        return self.entries(task_id)[index].get("action_result")

    def outcome(self, task_id: str, index: int = -1) -> tuple[str, str | None]:
        result = self.result(task_id, index)
        assert result is not None
        return result["state"], result.get("error")

    def finished(self) -> list[dict[str, Any]]:
        return [data for name, data in self.events if name == "task_action_finished"]

    def notice(self, task_id: str) -> ir.IssueEntry | None:
        issue_id = f"completion_action_{task_id}"
        return ir.async_get(self.hass).async_get_issue(DOMAIN, issue_id)

    # ── Home Assistant ───────────────────────────────────────────────────────
    def state(self, entity_id: str) -> str | None:
        state = self.hass.states.get(entity_id)
        return state.state if state else None

    async def turn_on(self, entity_id: str = HELPER) -> None:
        await self.hass.services.async_call(
            "input_boolean", "turn_on", {"entity_id": entity_id}, blocking=True
        )
        await self.settle()
        self.calls.clear()

    def remove(self, entity_id: str) -> None:
        """Remove the entity, as the delete button of a helper does."""
        registry = er.async_get(self.hass)
        if registry.async_get(entity_id):
            registry.async_remove(entity_id)
        self.hass.states.async_remove(entity_id)

    async def reload(self) -> None:
        await self.hass.config_entries.async_reload(self.entry.entry_id)
        await self.settle(background=False)

    async def restart(self) -> None:
        """Load the saved file in a Home Keeper that knows nothing of the runs."""
        await self.hass.config_entries.async_unload(self.entry.entry_id)
        self.hass.data.pop(action_runner._RUNS, None)
        await self.hass.config_entries.async_setup(self.entry.entry_id)
        await self.settle(background=False)
