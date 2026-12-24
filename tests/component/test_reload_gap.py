"""A file view waits in every step of a real entry reload, and only there."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, callback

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
