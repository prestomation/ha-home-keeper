"""Each way into Home Keeper waits in each step of a real entry reload."""

from __future__ import annotations

import asyncio

import pytest
from homeassistant.config_entries import ConfigEntryDisabler, ConfigEntryState
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from pytest_homeassistant.common import MockConfigEntry, async_capture_events

from custom_components.home_keeper import (
    companions,
    manuals,
    transfer_http,
    websocket_api,
)
from custom_components.home_keeper.coordinator import (
    entry_is_reloading,
    find_coordinator,
)


async def test_a_reload_counts_as_reloading_in_each_step(
    hass: HomeAssistant, hk
) -> None:
    """No step of a reload looks like an entry that does not come back.

    The states come from Home Assistant, so a state that it adds fails here.
    """
    entry = hass.config_entries.async_entries("home_keeper")[0]
    seen: dict[ConfigEntryState, bool] = {}

    @callback
    def record() -> None:
        seen[entry.state] = entry_is_reloading(hass)

    entry.async_on_state_change(record)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()

    assert seen.pop(ConfigEntryState.LOADED) is False
    assert ConfigEntryState.UNLOAD_IN_PROGRESS in seen
    assert ConfigEntryState.SETUP_IN_PROGRESS in seen
    assert all(seen.values()), seen
    assert find_coordinator(hass) is not None


async def test_a_service_call_in_each_step_of_a_reload_gets_its_answer(
    hass: HomeAssistant, hk
) -> None:
    """Home Assistant reloads the entry 30 s after a person enables an entity.

    An automation that calls a service at that moment must not stop with an error.
    """
    entry = hass.config_entries.async_entries("home_keeper")[0]
    calls: dict[ConfigEntryState, asyncio.Task] = {}

    async def add(name: str) -> dict:
        return await hass.services.async_call(
            "home_keeper",
            "add_task",
            {
                "name": name,
                "recurrence_type": "floating",
                "interval": 1,
                "unit": "months",
            },
            blocking=True,
            return_response=True,
        )

    @callback
    def call() -> None:
        if entry.state is not ConfigEntryState.LOADED:
            calls[entry.state] = hass.async_create_task(add(entry.state.value))

    entry.async_on_state_change(call)
    assert await hass.config_entries.async_reload(entry.entry_id)
    added = await asyncio.gather(*calls.values())

    assert {
        ConfigEntryState.UNLOAD_IN_PROGRESS,
        ConfigEntryState.SETUP_IN_PROGRESS,
    } <= set(calls)
    # The new store holds each task, so no call wrote to the store that closed.
    coord = find_coordinator(hass)
    assert coord is not None
    assert {a["task_id"] for a in added} <= set(coord.store.get_tasks())


async def test_a_service_call_with_a_disabled_entry_fails_at_once(
    hass: HomeAssistant, hk
) -> None:
    """A disabled entry does not come back in a moment, so there is no wait."""
    entry = hass.config_entries.async_entries("home_keeper")[0]
    await hass.config_entries.async_set_disabled_by(
        entry.entry_id, ConfigEntryDisabler.USER
    )
    async with asyncio.timeout(1):
        with pytest.raises(HomeAssistantError) as err:
            await hass.services.async_call(
                "home_keeper", "list_tasks", {}, blocking=True, return_response=True
            )
    assert err.value.translation_key == "integration_not_loaded"


@pytest.mark.parametrize(
    "lookup",
    [
        manuals._coordinator_after_reload,
        transfer_http._coordinator,
        websocket_api._coordinator,
    ],
    ids=["files", "transfer", "websocket"],
)
async def test_each_lookup_of_a_view_or_a_command_waits_for_the_reload(
    hass: HomeAssistant, hk, lookup
) -> None:
    """A tap in the panel and an upload work in the gap, as a service call does."""
    entry = hass.config_entries.async_entries("home_keeper")[0]
    lookups: list[asyncio.Task] = []

    @callback
    def look() -> None:
        if entry.state is not ConfigEntryState.LOADED:
            lookups.append(hass.async_create_task(lookup(hass)))

    entry.async_on_state_change(look)
    assert await hass.config_entries.async_reload(entry.entry_id)
    found = await asyncio.gather(*lookups)

    assert len(found) >= 2
    assert set(found) == {find_coordinator(hass)}


async def test_a_companion_that_registers_during_the_setup_is_not_new(
    hass: HomeAssistant, hk
) -> None:
    """Home Keeper asks the companions to register while it sets up.

    The answer must arrive in the setup. After it, the registry is live, and the event
    ``home_keeper_companion_connected`` would run the automations of the user.
    """
    MockConfigEntry(domain="acme_glue").add_to_hass(hass)
    entry = hass.config_entries.async_entries("home_keeper")[0]
    assert await hass.config_entries.async_unload(entry.entry_id)
    hass.data.pop(companions.DATA_COMPANIONS, None)
    connected = async_capture_events(hass, "home_keeper_companion_connected")
    states: list[ConfigEntryState] = []

    async def register(_event: Event) -> None:
        await hass.services.async_call(
            "home_keeper",
            "register_companion",
            {"domain": "acme_glue", "name": "Acme"},
            blocking=True,
        )
        states.append(entry.state)

    hass.bus.async_listen("home_keeper_register_companions", register)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert states == [ConfigEntryState.SETUP_IN_PROGRESS]
    assert connected == []
