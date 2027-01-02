"""The ``usage`` in the replies of ``list_tasks`` and ``list_assets``.

The figures must be those of the entities, and a caller that sends a listed part back
to ``update_asset`` must keep working.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
import voluptuous as vol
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


async def test_the_listed_parts_go_back_as_they_are(hass: HomeAssistant, hk):
    """The guide says so. The reply has null fields, file fields and ``usage``."""
    await _add_machine(hass)
    machine = await _machine(hass)
    assert None in machine["parts"][0].values()
    assert {"usage", "file_name"} <= set(machine["parts"][0])
    await _call(hass, "update_asset", {"asset_id": NAME, "parts": machine["parts"]})
    assert (await _machine(hass))["parts"] == machine["parts"]
    machine["parts"][0]["replace_interval"] = 70
    await _call(hass, "update_asset", {"asset_id": NAME, "parts": machine["parts"]})
    after = (await _machine(hass))["parts"]
    assert after[0]["usage"]["target"] == 70
    assert after[1] == machine["parts"][1]


async def test_the_listed_parts_make_a_new_appliance(hass: HomeAssistant, hk):
    await _add_machine(hass)
    parts = (await _machine(hass))["parts"]
    await _call(hass, "add_asset", {"name": "Second machine", "parts": parts})
    [second] = [
        a
        for a in coordinator(hass).store.list_assets()
        if a["name"] == "Second machine"
    ]
    assert [p["name"] for p in second["parts"]] == [p["name"] for p in parts]


@pytest.mark.parametrize("key", ["id", "name", "type", "stok"])
async def test_null_is_refused_where_a_part_needs_a_value(
    hass: HomeAssistant, hk, key: str
):
    """No id would make a new part, and no type would make a consumable."""
    await _add_machine(hass)
    before = (await _machine(hass))["parts"]
    count = len(coordinator(hass).store.list_assets())
    parts = [{**before[0], key: None}, *before[1:]]
    for service in ("update_asset", "add_asset"):
        target = {"asset_id": NAME} if service == "update_asset" else {"name": "B"}
        with pytest.raises(vol.Invalid):
            await _call(hass, service, {**target, "parts": parts})
    assert (await _machine(hass))["parts"] == before
    assert len(coordinator(hass).store.list_assets()) == count
