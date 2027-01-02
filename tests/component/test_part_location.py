"""An area on a part: both fronts refuse 1 that Home Assistant does not have."""

from __future__ import annotations

import copy
from typing import Any
from unittest.mock import MagicMock

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr

from custom_components.home_keeper.const import DOMAIN

from .conftest import coordinator


@pytest.fixture
def hk_store() -> dict[str, Any]:
    return {"tasks": {}, "assets": {}}


@pytest.fixture
def garage(hass: HomeAssistant) -> str:
    return ar.async_get(hass).async_create("Garage").id


def _boiler(hass: HomeAssistant) -> dict[str, Any]:
    return coordinator(hass).store.list_assets()[0]


async def _call(hass: HomeAssistant, service: str, **data: Any) -> None:
    await hass.services.async_call(DOMAIN, service, data, blocking=True)
    await hass.async_block_till_done()


async def _ws(hass: HomeAssistant, command: str, **data: Any) -> MagicMock:
    """Run a websocket command as an admin and return the connection it answered on."""
    handler, _schema = hass.data["websocket_api"][f"{DOMAIN}/{command}"]
    connection = MagicMock()
    connection.user.is_admin = True
    handler(hass, connection, {"id": 1, "type": f"{DOMAIN}/{command}", **data})
    await hass.async_block_till_done(wait_background_tasks=True)
    return connection


async def _add(hass: HomeAssistant, area_id: str) -> dict[str, Any]:
    part = {"name": "Anode", "area_id": area_id, "where": "Shelf 2"}
    await _call(hass, "add_asset", name="Boiler", parts=[part])
    return _boiler(hass)


async def test_the_services_store_a_known_area_and_refuse_another(
    hass: HomeAssistant, hk: Any, garage: str
) -> None:
    with pytest.raises(ServiceValidationError) as refused:
        await _add(hass, "attic")
    assert refused.value.translation_key == "unknown_area"
    assert refused.value.translation_placeholders == {"area_id": "attic"}
    assert coordinator(hass).store.list_assets() == []
    boiler = await _add(hass, garage)
    (part,) = boiler["parts"]
    assert (part["area_id"], part["where"]) == (garage, "Shelf 2")
    edit = {"id": part["id"], "name": "Anode", "area_id": "attic"}
    with pytest.raises(ServiceValidationError) as refused:
        await _call(hass, "update_asset", asset_id=boiler["id"], parts=[edit])
    assert refused.value.translation_key == "unknown_area"
    assert _boiler(hass)["parts"] == [part]


async def test_the_websocket_commands_refuse_an_unknown_area(
    hass: HomeAssistant, hk: Any, garage: str
) -> None:
    bad = [{"name": "Bolt"}, {"name": "Anode", "area_id": "attic"}]
    connection = await _ws(hass, "add_asset", asset={"name": "Boiler", "parts": bad})
    assert connection.send_error.call_args.args[1] == "invalid_area"
    assert coordinator(hass).store.list_assets() == []
    boiler = await _add(hass, garage)
    connection = await _ws(
        hass, "update_asset", asset_id=boiler["id"], updates={"parts": bad}
    )
    assert connection.send_error.call_args.args[1] == "invalid_area"
    assert _boiler(hass) == boiler


@pytest.mark.parametrize("area", [["x"], {"a": 1}, 7])
async def test_an_area_that_is_not_text_is_a_validation_error(
    hass: HomeAssistant, hk: Any, garage: str, area: Any
) -> None:
    """The area registry raises a TypeError on a list, so it never gets one."""
    boiler = copy.deepcopy(await _add(hass, garage))
    part = {"id": boiler["parts"][0]["id"], "name": "Anode", "area_id": area}
    for command, data in (
        ("add_asset", {"asset": {"name": "Pump", "area_id": area}}),
        ("add_asset", {"asset": {"name": "Pump", "parts": [part]}}),
        ("update_asset", {"asset_id": boiler["id"], "updates": {"area_id": area}}),
        ("update_asset", {"asset_id": boiler["id"], "updates": {"parts": [part]}}),
    ):
        connection = await _ws(hass, command, **data)
        (_id, code, message) = connection.send_error.call_args.args[:3]
        assert (code, "area_id must be text" in message) == ("invalid_asset", True), (
            command
        )
    assert coordinator(hass).store.list_assets() == [boiler]


async def test_a_deleted_area_does_not_stop_a_later_edit(
    hass: HomeAssistant, hk: Any, garage: str
) -> None:
    boiler = copy.deepcopy(await _add(hass, garage))
    ar.async_get(hass).async_delete(garage)
    part = {**boiler["parts"][0], "stock": 4}
    connection = await _ws(
        hass, "update_asset", asset_id=boiler["id"], updates={"parts": [part]}
    )
    connection.send_error.assert_not_called()
    sent = {"id": part["id"], "name": "Anode", "area_id": garage, "stock": 5}
    await _call(hass, "update_asset", asset_id=boiler["id"], parts=[sent])
    (stored,) = _boiler(hass)["parts"]
    assert (stored["stock"], stored["area_id"], stored["where"]) == (
        5,
        garage,
        "Shelf 2",
    )
    # Another part cannot take the deleted area.
    bolt = {"name": "Bolt", "area_id": garage}
    with pytest.raises(ServiceValidationError) as refused:
        await _call(hass, "update_asset", asset_id=boiler["id"], parts=[sent, bolt])
    assert refused.value.translation_key == "unknown_area"


class TestUpgrade:
    """A store from before the fields."""

    @pytest.fixture
    def hk_store(self) -> dict[str, Any]:
        from homeassistant.util import dt as dt_util

        from custom_components.home_keeper import assets

        asset = assets.build_asset(
            {"name": "Boiler", "parts": [{"name": "Anode", "stock": 2}]},
            now=dt_util.now(),
        )
        for key in ("area_id", "where"):
            del asset["parts"][0][key]
        return {"tasks": {}, "assets": {asset["id"]: asset}}

    async def test_an_edit_with_no_change_fires_no_event(
        self, hass: HomeAssistant, hk: Any
    ) -> None:
        events: list[Any] = []
        hass.bus.async_listen(f"{DOMAIN}_asset_updated", events.append)
        boiler = copy.deepcopy(_boiler(hass))
        await _ws(
            hass,
            "update_asset",
            asset_id=boiler["id"],
            updates={"parts": boiler["parts"]},
        )
        assert events == []


async def test_the_report_has_the_area_of_the_device(
    hass: HomeAssistant, hk: Any, garage: str
) -> None:
    await _call(hass, "add_asset", name="Wine cooler")
    device_id = _boiler(hass)["device_id"]
    dr.async_get(hass).async_update_device(device_id, area_id=garage)
    connection = await _ws(hass, "export_appliance_report")
    (row,) = connection.send_result.call_args.args[1]["report"]["assets"]
    answer = await hass.services.async_call(
        DOMAIN, "export_appliance_report", {}, blocking=True, return_response=True
    )
    assert row["area"] == answer["report"]["assets"][0]["area"] == "Garage"
