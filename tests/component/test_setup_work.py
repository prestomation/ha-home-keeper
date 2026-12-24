"""The setup work that an entry reload used to run on each data change.

A data change no longer reloads the entry, so each part of that work has its own
trigger. The device prune and the companion ping are in ``test_dynamic_entities.py``.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.home_keeper import HOUSEKEEPING_INTERVAL

from .conftest import coordinator


async def test_housekeeping_runs_each_day(hass: HomeAssistant, hk) -> None:
    """The file cleanups of setup also run once a day."""
    base = "custom_components.home_keeper"
    with (
        patch(f"{base}.manuals.async_sweep_task_photos", AsyncMock()) as sweep,
        patch(f"{base}.manuals.async_cleanup_temp_uploads", AsyncMock()) as uploads,
        patch(f"{base}.async_cleanup_runs", AsyncMock()) as runs,
    ):
        async_fire_time_changed(hass, dt_util.utcnow() + HOUSEKEEPING_INTERVAL)
        await hass.async_block_till_done()
    assert timedelta(days=1) == HOUSEKEEPING_INTERVAL
    assert sweep.await_count == uploads.await_count == runs.await_count == 1
    # The sweep reads the live tasks.
    assert sweep.await_args.args[1] is coordinator(hass).store.get_tasks()


@pytest.fixture(autouse=True)
async def shopping_list(hass: HomeAssistant) -> None:
    """The list the profile below syncs onto. It exists before Home Keeper sets up."""
    hass.http = MagicMock()
    hass.config.components.add("http")
    MockConfigEntry(domain="shopping_list").add_to_hass(hass)
    assert await async_setup_component(hass, "shopping_list", {})
    await hass.async_block_till_done()


@pytest.fixture
def hk_options() -> dict[str, Any]:
    return {
        "profiles": [
            {
                "id": "all",
                "name": "Everything",
                "filter": {"status": "all"},
                "sync": {"entity_id": "todo.shopping_list"},
            }
        ]
    }


async def test_a_new_task_reaches_the_synced_list(hass: HomeAssistant, hk) -> None:
    """A task change runs the to-do list sync, as before, with no reload."""
    first = coordinator(hass)
    device_id = first.store.list_assets()[0]["device_id"]
    await hass.services.async_call(
        "home_keeper",
        "add_task",
        {"name": "Descale", "interval": 1, "unit": "weeks", "device_id": device_id},
        blocking=True,
        return_response=True,
    )
    await hass.async_block_till_done()
    items = await hass.services.async_call(
        "todo",
        "get_items",
        {"entity_id": "todo.shopping_list"},
        blocking=True,
        return_response=True,
    )
    summaries = [item["summary"] for item in items["todo.shopping_list"]["items"]]
    assert "Descale" in summaries
    assert coordinator(hass) is first


async def test_a_contributed_task_runs_the_split_repair(
    hass: HomeAssistant, hk
) -> None:
    """The split repair, with its merge of contributed copies, runs after an add.

    A contributor that matches its task on its own copy of a device id makes a
    second task for the other half of a split device. Setup merges such copies, and
    an add of a task on a device once reloaded the entry, so setup ran right after
    the contributor made the copy. Now the add runs the repair itself. A task that
    no integration contributed (no ``source``) needs no repair.
    """
    with patch(
        "custom_components.home_keeper.devices.async_heal_split_device_ids",
        AsyncMock(),
    ) as heal:
        for data in (
            {"name": "Own task", "interval": 1, "unit": "weeks"},
            {
                "name": "Replace battery",
                "interval": 1,
                "unit": "weeks",
                "source": {"battery_glue": {"device_id": "abc"}},
            },
        ):
            await hass.services.async_call(
                "home_keeper",
                "add_task",
                data,
                blocking=True,
                return_response=True,
            )
    assert heal.await_count == 1
