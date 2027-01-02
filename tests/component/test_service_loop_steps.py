"""No service call that a companion makes holds the event loop for a long step.

A companion such as Car Keeper calls ``add_asset``, ``add_task``, ``complete_task``,
``update_asset`` and ``delete_task`` with ``blocking=True``. Home Assistant runs the
handler as an eager task inside the step of the caller, so a handler that does not
yield shows as 1 slow callback under ``PYTHONASYNCIODEBUG=1``.

The store is large: 300 tasks (1 in 3 on an appliance device, 1 in 3 on a fixed
schedule, 12 completions each) and 30 appliances. The autouse monitor of
``conftest.py`` fails a test whose longest step is over ``LOOP_STEP_BUDGET``.
"""

from __future__ import annotations

from typing import Any

import pytest
from homeassistant.core import HomeAssistant

from .conftest import LOOP_STEP_BUDGET, LoopSteps, build_store, coordinator

CAR_KEEPER = {"integration": "car_keeper", "display_name": "Car Keeper"}


@pytest.fixture
def hk_store() -> dict[str, Any]:
    return build_store(tasks=300, assets=30, history=12)


@pytest.fixture
async def big(hass: HomeAssistant, hk, loop_steps: LoopSteps) -> None:
    """Put 1 task in 3 on an appliance device, then reload.

    The device ids exist only after setup. The reload is setup work, so it does not
    count for the loop steps.
    """
    coord = coordinator(hass)
    devices = [a["device_id"] for a in coord.store.list_assets()]
    for i, task in enumerate(coord.store.list_tasks()):
        if i % 3 == 2:
            task["device_id"] = devices[i % len(devices)]
    await coord.store.async_persist()
    assert await hass.config_entries.async_reload(hk.entry_id)
    await hass.async_block_till_done()
    stored = coordinator(hass).store.list_tasks()
    assert [len(task["completions"]) for task in stored] == [12] * 300
    await loop_steps.start_over()


async def _call(hass: HomeAssistant, service: str, data: dict[str, Any]) -> Any:
    return await hass.services.async_call(
        "home_keeper",
        service,
        data,
        blocking=True,
        return_response=service == "add_task",
    )


async def _car(hass: HomeAssistant) -> dict[str, Any]:
    await _call(
        hass,
        "add_asset",
        {
            "name": "Car",
            "managed_by": CAR_KEEPER,
            "source": {"car_keeper": {"vin": "VIN1"}},
            "parts": [{"name": "Oil filter"}],
        },
    )
    return next(a for a in coordinator(hass).store.list_assets() if a["name"] == "Car")


async def _oil_change(hass: HomeAssistant, car: dict[str, Any]) -> str:
    response = await _call(
        hass,
        "add_task",
        {
            "name": "Oil change",
            "interval": 6,
            "unit": "months",
            "device_id": car["device_id"],
            "managed_by": CAR_KEEPER,
            "source": {"car_keeper": {"kind": "oil"}},
        },
    )
    return str(response["task_id"])


async def test_add_asset(hass: HomeAssistant, big, loop_steps: LoopSteps) -> None:
    await _car(hass)
    await hass.async_block_till_done()
    assert 0 < loop_steps.longest <= LOOP_STEP_BUDGET


async def test_add_task(hass: HomeAssistant, big, loop_steps: LoopSteps) -> None:
    car = await _car(hass)
    await loop_steps.start_over()
    await _oil_change(hass, car)
    await hass.async_block_till_done()
    assert 0 < loop_steps.longest <= LOOP_STEP_BUDGET


async def test_complete_task(hass: HomeAssistant, big, loop_steps: LoopSteps) -> None:
    task_id = await _oil_change(hass, await _car(hass))
    await loop_steps.start_over()
    await _call(hass, "complete_task", {"task_id": task_id})
    await hass.async_block_till_done()
    assert 0 < loop_steps.longest <= LOOP_STEP_BUDGET


async def test_update_asset(hass: HomeAssistant, big, loop_steps: LoopSteps) -> None:
    car = await _car(hass)
    await loop_steps.start_over()
    await _call(hass, "update_asset", {"asset_id": car["id"], "notes": "Odometer 1"})
    await hass.async_block_till_done()
    assert 0 < loop_steps.longest <= LOOP_STEP_BUDGET


async def test_delete_task(hass: HomeAssistant, big, loop_steps: LoopSteps) -> None:
    task_id = await _oil_change(hass, await _car(hass))
    await loop_steps.start_over()
    await _call(hass, "delete_task", {"task_id": task_id})
    await hass.async_block_till_done()
    assert 0 < loop_steps.longest <= LOOP_STEP_BUDGET
