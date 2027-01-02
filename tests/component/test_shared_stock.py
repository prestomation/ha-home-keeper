"""2 parts that use 1 stock: 1 set of entities, 1 event, and the refused deletes."""

from __future__ import annotations

import dataclasses
from typing import Any
from unittest.mock import MagicMock

import pytest
from homeassistant.core import Event, HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.util import dt as dt_util

from custom_components.home_keeper import transfer
from custom_components.home_keeper.const import DOMAIN

from .conftest import coordinator


@pytest.fixture
def hk_store() -> dict[str, Any]:
    return {"tasks": {}, "assets": {}}


async def _call(hass: HomeAssistant, service: str, **data: Any) -> Any:
    response = service == "import_data"
    result = await hass.services.async_call(
        DOMAIN, service, data, blocking=True, return_response=response
    )
    await hass.async_block_till_done()
    return result


def _asset(hass: HomeAssistant, name: str) -> dict[str, Any]:
    return next(a for a in coordinator(hass).store.list_assets() if a["name"] == name)


def _part(hass: HomeAssistant, name: str) -> dict[str, Any]:
    return _asset(hass, name)["parts"][0]


def _stock_entities(hass: HomeAssistant) -> dict[str, str]:
    return {
        s.entity_id: s.state
        for s in hass.states.async_all(("number", "binary_sensor"))
        if "filter" in s.entity_id or "cartridge" in s.entity_id
    }


async def _home(hass: HomeAssistant) -> None:
    """A fridge that holds 3 filters, and a tap that takes 2 of them at a time."""
    stock = {"name": "Filter", "stock": 3, "reorder_at": 1}
    await _call(hass, "add_asset", name="Fridge", parts=[stock])
    source = {"asset_id": "Fridge", "part_id": "Filter"}
    user = {"name": "Cartridge", "consume_quantity": 2, "stock_source": source}
    await _call(hass, "add_asset", name="Tap", parts=[user])


async def test_the_names_become_ids_and_only_the_holder_has_entities(
    hass: HomeAssistant, hk: Any
) -> None:
    await _call(
        hass,
        "add_asset",
        name="Fridge",
        parts=[{"name": "Filter", "stock": 3, "reorder_at": 1}],
    )
    before = _stock_entities(hass)
    assert len(before) == 2
    source = {"asset_id": "Fridge", "part_id": "Filter"}
    user = {"name": "Cartridge", "stock_source": source}
    await _call(hass, "add_asset", name="Tap", parts=[user])
    assert _part(hass, "Tap")["stock_source"] == {
        "asset_id": _asset(hass, "Fridge")["id"],
        "part_id": _part(hass, "Fridge")["id"],
    }
    assert _stock_entities(hass) == before


async def test_1_call_can_add_the_holder_and_the_link_to_it(
    hass: HomeAssistant, hk: Any
) -> None:
    await _call(hass, "add_asset", name="Fridge")
    fridge = _asset(hass, "Fridge")["id"]
    link = {"asset_id": "Fridge", "part_id": "new"}
    user = {"name": "Spare", "stock_source": link}
    parts = [{"id": "new", "name": "Filter", "stock": 5}, user]
    await _call(hass, "update_asset", asset_id="Fridge", parts=parts)
    stored = _asset(hass, "Fridge")["parts"]
    assert stored[1]["stock_source"] == {"asset_id": fridge, "part_id": "new"}
    await _call(hass, "add_asset", name="Tap")
    other = {"id": "x", "name": "P", "stock_source": {**link, "part_id": "x"}}
    with pytest.raises(ServiceValidationError):
        await _call(hass, "update_asset", asset_id="Tap", parts=[other])


async def test_an_empty_link_from_an_export_gives_the_part_its_own_stock(
    hass: HomeAssistant, hk: Any
) -> None:
    await _home(hass)
    part = {"id": _part(hass, "Tap")["id"], "name": "Cartridge", "stock": 4}
    sent = {**part, "stock_source": "", "area_id": "", "where": ""}
    await _call(hass, "update_asset", asset_id="Tap", parts=[sent])
    stored = _part(hass, "Tap")
    assert (stored["stock_source"], stored["stock"]) == (None, 4)


async def test_an_amount_in_the_old_unit_is_refused(
    hass: HomeAssistant, hk: Any
) -> None:
    oil = {"name": "Oil", "stock": 9, "stock_unit": "bottles"}
    fuel = {"name": "Fuel", "stock_unit": "ml", "consume_quantity": 250}
    await _call(hass, "add_asset", name="Cellar", parts=[oil])
    await _call(hass, "add_asset", name="Mower", parts=[{**fuel, "stock": 900}])
    part = {**fuel, "id": _part(hass, "Mower")["id"]}
    part["stock_source"] = {"asset_id": "Cellar", "part_id": "Oil"}
    with pytest.raises(ServiceValidationError, match="of Fuel is in 'ml'"):
        await _call(hass, "update_asset", asset_id="Mower", parts=[part])
    assert _part(hass, "Mower")["stock"] == 900
    part |= {"consume_quantity": 1, "stock_unit": "bottles"}
    await _call(hass, "update_asset", asset_id="Mower", parts=[part])
    assert _part(hass, "Mower")["consume_quantity"] == 1
    # Null states that the amount has no unit, for a stock that has none.
    await _call(hass, "add_asset", name="Shelf", parts=[{"name": "Bag", "stock": 5}])
    part["stock_source"] = {"asset_id": "Shelf", "part_id": "Bag"}
    with pytest.raises(ServiceValidationError, match="send null as stock_unit"):
        await _call(
            hass, "update_asset", asset_id="Mower", parts=[{**part, "stock_unit": ""}]
        )
    part["stock_unit"] = None
    await _call(hass, "update_asset", asset_id="Mower", parts=[part])
    shelf = _asset(hass, "Shelf")["id"]
    assert _part(hass, "Mower")["stock_source"]["asset_id"] == shelf


async def test_a_new_unit_removes_the_old_amounts(hass: HomeAssistant, hk: Any) -> None:
    oil = {"name": "Oil", "stock": 900, "stock_unit": "ml"}
    await _call(hass, "add_asset", name="Cellar", parts=[oil])
    fuel = {"name": "Fuel", "consume_quantity": 250, "stock_unit": "ml"}
    fuel["stock_source"] = {"asset_id": "Cellar", "part_id": "Oil"}
    await _call(hass, "add_asset", name="Mower", parts=[fuel])
    oil["id"] = _part(hass, "Cellar")["id"]
    for unit, amount in (("mL", 250), ("bottles", None)):
        part = {**oil, "stock_unit": unit}
        await _call(hass, "update_asset", asset_id="Cellar", parts=[part])
        assert _part(hass, "Mower")["consume_quantity"] == amount


@pytest.mark.parametrize("second_plan", [True, False])
async def test_an_import_does_not_bring_an_old_amount_back(
    hass: HomeAssistant, hk: Any, monkeypatch: Any, second_plan: bool
) -> None:
    """The import writes the appliances and then the tasks. The tasks come from a second
    plan, or from the first one if the second has an error."""
    oil = {"name": "Oil", "stock": 900, "stock_unit": "ml"}
    await _call(hass, "add_asset", name="Cellar", parts=[oil])
    await _call(hass, "add_task", name="Refill", interval=1, unit="months")
    store = coordinator(hass).store
    (task,) = store.get_tasks().values()
    (asset,) = store.get_assets().values()
    part_id = asset["parts"][0]["id"]
    await store.set_task_consumable(task["id"], asset["id"], part_id, quantity=250)
    left = None
    if second_plan:
        plan_again = transfer.replan_tasks
        left = 2

        def amount_in_between(*args: Any, **kwargs: Any) -> Any:
            """A new amount, in the new unit, that comes between the 2 writes."""
            tasks = kwargs["tasks"]
            (link,) = tasks[task["id"]]["source"]["parts"]
            assert "quantity" not in link
            link["quantity"] = left
            return plan_again(*args, **kwargs)

        monkeypatch.setattr(transfer, "replan_tasks", amount_in_between)
    else:
        monkeypatch.setattr(
            transfer,
            "replan_tasks",
            lambda _document, plan, **_kwargs: dataclasses.replace(
                plan, problems=(transfer.Problem("tasks", 0, "tasks[0]", "no"),)
            ),
        )
    document = transfer.build_document([task], [asset], now=dt_util.now())
    document["appliances"][0]["parts"][0]["stock_unit"] = "bottles"
    document["tasks"][0]["notes"] = "New"
    await _call(hass, "import_data", document=document)
    (now,) = store.get_tasks().values()
    assert now["notes"] == "New"
    (link,) = now["source"]["parts"]
    assert link.get("quantity") == left


async def test_a_completion_draws_the_shared_stock_and_fires_1_event(
    hass: HomeAssistant, hk: Any
) -> None:
    await _home(hass)
    events: list[Event] = []
    hass.bus.async_listen(f"{DOMAIN}_part_low_stock", events.append)
    await _call(hass, "add_task", name="Clean the tap", interval=3, unit="months")
    (task,) = coordinator(hass).store.list_tasks()
    link = {"asset_id": _asset(hass, "Tap")["id"], "part_id": _part(hass, "Tap")["id"]}
    await _call(hass, "set_task_consumable", task_id=task["id"], parts=[link])
    await _call(hass, "complete_task", task_id=task["id"])
    assert _part(hass, "Fridge")["stock"] == 1
    assert _part(hass, "Tap")["stock"] is None
    assert [(e.data["part_id"], e.data["stock"]) for e in events] == [
        (_part(hass, "Fridge")["id"], 1)
    ]
    assert sorted(_stock_entities(hass).values()) == ["1.0", "on"]
    done = coordinator(hass).store.get_task(task["id"])["completions"][0]["ts"]
    await _call(hass, "delete_completion", task_id=task["id"], ts=done)
    assert _part(hass, "Fridge")["stock"] == 3


async def test_a_used_stock_cannot_be_deleted_and_the_error_names_the_user(
    hass: HomeAssistant, hk: Any
) -> None:
    await _home(hass)
    fridge = _asset(hass, "Fridge")
    with pytest.raises(ServiceValidationError, match=r"Cartridge.*Tap"):
        await _call(hass, "delete_asset", asset_id=fridge["id"])
    with pytest.raises(ServiceValidationError, match=r"Cartridge.*Tap"):
        await _call(hass, "update_asset", asset_id=fridge["id"], parts=[])
    handler, _schema = hass.data["websocket_api"][f"{DOMAIN}/delete_asset"]
    connection = MagicMock()
    connection.user.is_admin = True
    handler(hass, connection, {"id": 1, "asset_id": fridge["id"]})
    await hass.async_block_till_done(wait_background_tasks=True)
    assert "Cartridge" in connection.send_error.call_args.args[2]
    assert _asset(hass, "Fridge") == fridge
    await _call(hass, "delete_asset", asset_id=fridge["id"], force=True)
    assert _part(hass, "Tap")["stock_source"] is None


async def test_an_import_links_2_new_appliances_by_name(
    hass: HomeAssistant, hk: Any
) -> None:
    source = {"asset_id": "Fridge", "part_id": "Filter"}
    document = {
        "home_keeper": {"format": 1},
        "appliances": [
            {"name": "Tap", "parts": [{"name": "Cartridge", "stock_source": source}]},
            {"name": "Fridge", "parts": [{"name": "Filter", "stock": 3}]},
        ],
    }
    report = await _call(hass, "import_data", document=document)
    assert report["problems"] == []
    link = _part(hass, "Tap")["stock_source"]
    assert link["asset_id"] == _asset(hass, "Fridge")["id"]
    assert link["part_id"] == _part(hass, "Fridge")["id"]
