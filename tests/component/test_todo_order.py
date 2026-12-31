"""The order of the to-do lists, on the real integration (#699).

The Home Keeper list and the new items of a synced list both show the task that is
due first at the top. ``todo.get_items`` is the read that scripts use, and it gives
the entity order that the phone widgets show.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any
from unittest.mock import MagicMock

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from pytest_homeassistant.common import MockConfigEntry

from .conftest import coordinator

HOME_KEEPER = "todo.home_keeper_tasks"
SHOPPING = "todo.shopping_list"


@pytest.fixture
def hk_store() -> dict[str, Any]:
    return {"tasks": {}, "assets": {}}


@pytest.fixture(autouse=True)
async def shopping_list(hass: HomeAssistant) -> None:
    """The list of the household. It exists before Home Keeper sets up."""
    hass.http = MagicMock()
    hass.config.components.add("http")
    MockConfigEntry(domain="shopping_list").add_to_hass(hass)
    assert await async_setup_component(hass, "shopping_list", {})
    await hass.async_block_till_done()


async def _summaries(hass: HomeAssistant, entity_id: str) -> list[str]:
    reply = await hass.services.async_call(
        "todo",
        "get_items",
        {"entity_id": entity_id},
        blocking=True,
        return_response=True,
    )
    return [item["summary"] for item in reply[entity_id]["items"]]


async def _call(hass: HomeAssistant, service: str, **data: Any) -> None:
    await hass.services.async_call("home_keeper", service, data, blocking=True)
    await hass.async_block_till_done()


async def _add_one_off(hass: HomeAssistant, name: str, days: int) -> None:
    noon = dt_util.now().replace(hour=12, minute=0, second=0, microsecond=0)
    due = (noon + timedelta(days=days)).isoformat()
    await _call(hass, "add_task", name=name, recurrence_type="one-off", due=due)


async def test_the_list_is_in_due_order_and_follows_a_change(
    hass: HomeAssistant, hk
) -> None:
    await _add_one_off(hass, "Paint", 9)
    await _add_one_off(hass, "zip", 0)
    await _add_one_off(hass, "Évier", 0)
    await _add_one_off(hass, "Wash", -3)
    # A counted wear item makes a use task, which has no date. Stock at the
    # reorder level makes a buy task.
    await _call(
        hass,
        "add_asset",
        name="Pan",
        parts=[
            {
                "name": "Coating",
                "type": "wear",
                "replace_interval": 3,
                "replace_unit": "uses",
                "use_noun": "wears",
            },
            {
                "name": "Filter",
                "type": "consumable",
                "stock": 0,
                "reorder_at": 1,
                "create_buy_task": True,
            },
        ],
    )
    tasks = coordinator(hass).store.get_tasks().values()
    use = next(t["name"] for t in tasks if t["recurrence_type"] == "use")
    buy = next(t for t in tasks if (t.get("source") or {}).get("buy"))
    assert buy["next_due"]

    listed = await _summaries(hass, HOME_KEEPER)
    assert listed == ["Wash", buy["name"], "Évier", "zip", "Paint", use]

    until = (dt_util.now() + timedelta(days=30)).isoformat()
    await _call(hass, "snooze_task", task_id="Wash", until=until)
    listed = await _summaries(hass, HOME_KEEPER)
    assert listed == [buy["name"], "Évier", "zip", "Paint", "Wash", use]


async def test_a_new_profile_sync_adds_its_items_in_due_order(
    hass: HomeAssistant, hk
) -> None:
    for name, days in (("Paint", 9), ("zip", 0), ("Évier", 0), ("Wash", -3)):
        await _add_one_off(hass, name, days)
    profile = {
        "id": "everyone",
        "name": "Everyone",
        "filter": {"status": "all"},
        "sync": {"entity_id": SHOPPING},
    }
    await _call(hass, "set_options", profiles=[profile])
    assert await _summaries(hass, SHOPPING) == ["Wash", "Évier", "zip", "Paint"]

    # A sooner task goes at the end, and the present items keep their position.
    await _add_one_off(hass, "Sweep", -9)
    assert await _summaries(hass, SHOPPING) == [
        "Wash",
        "Évier",
        "zip",
        "Paint",
        "Sweep",
    ]
