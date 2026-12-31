"""The ``usage`` in the replies of ``list_tasks`` and ``list_assets``.

The figures must be those of the entities, and a caller that sends a listed part back
to ``update_asset`` must keep working.
"""

from __future__ import annotations

import json
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from custom_components.home_keeper.const import DOMAIN

from .conftest import coordinator

NAME = "Coffee machine"


async def _call(hass: HomeAssistant, service: str, data: dict[str, Any]) -> Any:
    reply = service.startswith("list_") or service == "add_task"
    return await hass.services.async_call(
        DOMAIN, service, data, blocking=True, return_response=reply
    )


async def _tasks(hass: HomeAssistant) -> dict[str, dict[str, Any]]:
    reply = await _call(hass, "list_tasks", {})
    json.dumps(reply)
    return {task["name"]: task for task in reply["tasks"]}


async def _machine(hass: HomeAssistant) -> dict[str, Any]:
    reply = await _call(hass, "list_assets", {})
    json.dumps(reply)
    return next(a for a in reply["assets"] if a["name"] == NAME)


async def _add_machine(hass: HomeAssistant) -> None:
    descaler = {
        "name": "Descaler",
        "type": "wear",
        "replace_interval": 3,
        "replace_unit": "uses",
        "replace_also_every": {"interval": 12, "unit": "months"},
    }
    parts = [descaler, {"name": "Cup"}]
    await _call(hass, "add_asset", {"name": NAME, "parts": parts})


async def test_a_counted_part_and_its_tasks_count_together(hass: HomeAssistant, hk):
    await _add_machine(hass)
    await _call(hass, "complete_task", {"task_id": f"Use {NAME}"})
    tasks = await _tasks(hass)
    used = tasks[f"Use {NAME}"]["usage"]
    assert (used["consumed"], used["target"], used["remaining"]) == (1, 3, 2)
    assert used["unit"] == "uses"
    assert used["backstop_due"] is not None
    assert tasks[f"Replace Descaler ({NAME})"]["usage"] == used
    parts = (await _machine(hass))["parts"]
    assert parts[0]["usage"] == used
    assert "usage" not in parts[1]
    for _ in range(2):
        await _call(hass, "complete_task", {"task_id": f"Use {NAME}"})
    tasks = await _tasks(hass)
    due = tasks[f"Replace Descaler ({NAME})"]
    # The count that the reply shows is the one that makes the task due.
    assert due["usage"]["remaining"] == 0
    assert due["next_due"] is not None
    await _call(hass, "complete_task", {"task_id": due["id"]})
    assert (await _machine(hass))["parts"][0]["usage"]["consumed"] == 0


async def test_a_meter_task_has_the_figures_of_its_sensor(hass: HomeAssistant, hk):
    hass.states.async_set("sensor.odometer", "7500")
    device_id = coordinator(hass).store.list_assets()[0]["device_id"]
    reply = await _call(
        hass,
        "add_task",
        {
            "name": "Change the oil",
            "recurrence_type": "sensor",
            "device_id": device_id,
            "sensor": {
                "entity_id": "sensor.odometer",
                "mode": "usage",
                "target": 10000,
                "baseline": 5000,
                "unit": "km",
                "also_every": {"interval": 12, "unit": "months"},
            },
        },
    )
    used = (await _tasks(hass))["Change the oil"]["usage"]
    entity_id = er.async_get(hass).async_get_entity_id(
        "sensor", DOMAIN, f"{DOMAIN}_{reply['task_id']}_next_due"
    )
    state = hass.states.get(str(entity_id))
    assert state is not None
    shown = {key: state.attributes[f"usage_{key}"] for key in used if key[0] != "b"}
    assert {**shown, "backstop_due": state.attributes["backstop_due"]} == used
    assert used["consumed"] == 2500
    assert state.attributes["usage_baseline"] == 5000
    hass.states.async_set("sensor.odometer", "unavailable")
    used = (await _tasks(hass))["Change the oil"]["usage"]
    assert (used["consumed"], used["target"]) == (None, 10000)


async def test_the_reply_does_not_change_the_store(hass: HomeAssistant, hk):
    await _add_machine(hass)
    await _tasks(hass)
    await _machine(hass)
    store = coordinator(hass).store
    assert all("usage" not in t for t in store.list_tasks())
    assert all("usage" not in p for a in store.list_assets() for p in a["parts"])


async def test_a_listed_part_goes_back_to_update_asset(hass: HomeAssistant, hk):
    """A script takes the parts, drops the empty fields, changes 1 and sends all."""
    await _add_machine(hass)
    machine = await _machine(hass)
    parts = [
        {k: v for k, v in part.items() if v is not None} for part in machine["parts"]
    ]
    assert "usage" in parts[0]
    parts[0]["replace_interval"] = 70
    await _call(hass, "update_asset", {"asset_id": NAME, "parts": parts})
    part = (await _machine(hass))["parts"][0]
    assert part["usage"]["target"] == 70
