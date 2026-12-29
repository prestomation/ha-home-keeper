"""The service and the websocket command take the linked parts only in ``parts``."""

import json
from typing import Any
from unittest.mock import MagicMock

import pytest
import voluptuous as vol
from homeassistant.components.websocket_api.connection import ActiveConnection
from homeassistant.core import HomeAssistant

from custom_components.home_keeper import SET_TASK_CONSUMABLE_SCHEMA
from custom_components.home_keeper.testing import async_setup_fake_home_keeper

from .conftest import coordinator

COMMAND = "home_keeper/set_task_consumable"


def _task_and_part(hass: HomeAssistant) -> tuple[str, dict[str, Any]]:
    """A task with no link yet, and the ids of a part it can take."""
    store = coordinator(hass).store
    asset = next(a for a in store.get_assets().values() if a.get("parts"))
    task = next(t for t in store.get_tasks().values() if not t.get("source"))
    return task["id"], {"asset_id": asset["id"], "part_id": asset["parts"][0]["id"]}


def _links(hass: HomeAssistant, task_id: str) -> list[dict[str, Any]]:
    source = coordinator(hass).store.get_tasks()[task_id].get("source") or {}
    return list(source.get("parts", []))


def _refused(link: dict[str, Any]) -> list[dict[str, Any]]:
    """Each call that names no ``parts``, or names a removed field."""
    return [
        {},
        link,
        {"asset_id": None, "part_id": None},
        {"parts": [], **link},
        {"parts": [], "quantity": 2},
    ]


def test_a_companion_can_find_parts_in_the_schema() -> None:
    # Pawsistant reads the keys of the dict to see if this Home Keeper takes a list.
    assert set(SET_TASK_CONSUMABLE_SCHEMA.schema) == {"task_id", "parts"}


async def test_the_service_takes_only_the_list(hass: HomeAssistant, hk) -> None:
    task_id, link = _task_and_part(hass)

    async def call(**data: Any) -> None:
        await hass.services.async_call(
            "home_keeper",
            "set_task_consumable",
            {"task_id": task_id, **data},
            blocking=True,
        )

    await call(parts=[{**link, "quantity": 2}])
    linked = [{**link, "quantity": 2}]
    assert _links(hass, task_id) == linked
    for data in _refused(link):
        with pytest.raises(vol.Invalid):
            await call(**data)
        assert _links(hass, task_id) == linked, data
    await call(parts=[])
    assert _links(hass, task_id) == []


async def test_the_websocket_command_takes_only_the_list(
    hass: HomeAssistant, hk, hass_admin_user
) -> None:
    # ``hass.http`` is a mock here, so the message goes to the connection itself. It
    # checks the schema of the command, as it does for a message of a real client.
    task_id, link = _task_and_part(hass)
    replies: list[Any] = []
    connection = ActiveConnection(
        MagicMock(), hass, replies.append, hass_admin_user, MagicMock(), None
    )

    async def send(**data: Any) -> dict[str, Any]:
        msg = {"id": len(replies) + 1, "type": COMMAND, "task_id": task_id, **data}
        connection.async_handle(msg)
        await hass.async_block_till_done()
        reply: dict[str, Any] = replies[-1]
        if isinstance(reply, bytes):
            reply = json.loads(reply)
        assert reply["id"] == msg["id"]
        return reply

    assert (await send(parts=[{**link, "quantity": 2}]))["success"]
    linked = [{**link, "quantity": 2}]
    assert _links(hass, task_id) == linked
    for data in _refused(link):
        reply = await send(**data)
        assert not reply["success"], data
        assert reply["error"]["code"] == "invalid_format", data
        assert _links(hass, task_id) == linked, data
    assert (await send(parts=[]))["success"]
    assert _links(hass, task_id) == []


async def test_the_fake_for_companions_refuses_what_the_service_refuses(
    hass: HomeAssistant,
) -> None:
    fake = await async_setup_fake_home_keeper(hass)

    async def call(service: str, **data: Any) -> None:
        await hass.services.async_call("home_keeper", service, data, blocking=True)

    service = hass.services.async_services()["home_keeper"]["set_task_consumable"]
    assert set(service.schema.schema) == set(SET_TASK_CONSUMABLE_SCHEMA.schema)
    await call("add_task", name="Water filter", interval=6, unit="months")
    await call("add_asset", name="Water system", parts=[{"name": "Filter"}])
    [task_id] = fake.tasks
    [asset] = fake.assets.values()
    link = {"asset_id": asset["id"], "part_id": asset["parts"][0]["id"]}
    await call("set_task_consumable", task_id=task_id, parts=[link])
    for data in _refused(link):
        with pytest.raises(vol.Invalid):
            await call("set_task_consumable", task_id=task_id, **data)
        assert fake.tasks[task_id]["source"] == {"parts": [link]}, data
    await call("set_task_consumable", task_id=task_id, parts=[])
    assert fake.tasks[task_id]["source"] is None
