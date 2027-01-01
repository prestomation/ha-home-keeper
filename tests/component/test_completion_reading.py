"""A meter reading on any completion and skip (#598), through the real services.

The pure rules are in ``tests/unit/test_completion_metadata.py``. This file checks the
service schemas, the live sensor and the export, which the unit tier cannot reach.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
import voluptuous as vol
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
from pytest_homeassistant.common import async_capture_events

from custom_components.home_keeper.const import DOMAIN

from .conftest import coordinator


@pytest.fixture
def hk_store() -> dict[str, Any]:
    return {"tasks": {}, "assets": {}}


async def _call(hass: HomeAssistant, service: str, *, response=False, **data: Any):
    result = await hass.services.async_call(
        DOMAIN, service, data, blocking=True, return_response=response
    )
    await hass.async_block_till_done()
    return result


async def _add(hass: HomeAssistant, **data: Any) -> str:
    return (await _call(hass, "add_task", response=True, name="T", **data))["task_id"]


def _task(hass: HomeAssistant, task_id: str) -> dict[str, Any]:
    return coordinator(hass).store.get_task(task_id)


@pytest.mark.usefixtures("hk")
async def test_each_service_takes_a_reading_and_the_unit(hass: HomeAssistant) -> None:
    schedule = {"recurrence_type": "floating", "interval": 7, "unit": "days"}
    task_id = await _add(hass, **schedule, reading_unit="km")
    await _call(hass, "complete_task", task_id=task_id, reading=71271)
    await _call(hass, "skip_task", task_id=task_id, reading=0)
    task = _task(hass, task_id)
    due = task["next_due"]
    assert task["reading_unit"] == "km"
    assert task["completions"][-1]["reading"] == 71271.0
    assert task["skips"][-1]["reading"] == 0.0

    for service, log in (
        ("update_completion", "completions"),
        ("update_skip", "skips"),
    ):
        ts = _task(hass, task_id)[log][-1]["ts"]
        await _call(hass, service, task_id=task_id, ts=ts, reading=-5.5)
        assert _task(hass, task_id)[log][-1]["reading"] == -5.5
    await _call(hass, "update_task", task_id=task_id, reading_unit=None)
    assert _task(hass, task_id)["reading_unit"] is None
    assert _task(hass, task_id)["next_due"] == due


@pytest.mark.usefixtures("hk")
async def test_an_on_off_sensor_task_keeps_only_a_typed_reading(
    hass: HomeAssistant,
) -> None:
    hass.states.async_set("sensor.washer", "1")
    sensor = {"entity_id": "sensor.washer", "mode": "state", "state": "1"}
    task_id = await _add(hass, recurrence_type="sensor", sensor=sensor)
    await _call(hass, "complete_task", task_id=task_id)
    assert "reading" not in _task(hass, task_id)["completions"][-1]
    await _call(hass, "complete_task", task_id=task_id, reading=12)
    assert _task(hass, task_id)["completions"][-1]["reading"] == 12.0


@pytest.mark.usefixtures("hk")
async def test_a_unit_that_is_too_long_is_refused(hass: HomeAssistant) -> None:
    with pytest.raises(Exception, match="at most 16 characters"):
        await _add(hass, reading_unit="x" * 17)
    with pytest.raises(vol.Invalid):
        await _add(hass, reading_unit=["km"])
    assert coordinator(hass).store.list_tasks() == []


@pytest.mark.usefixtures("hk")
async def test_a_moved_completion_sends_its_reading(hass: HomeAssistant) -> None:
    events = async_capture_events(hass, "home_keeper_task_completed")
    task_id = await _add(hass)
    await _call(hass, "complete_task", task_id=task_id, reading=5)
    ts = _task(hass, task_id)["completions"][-1]["ts"]
    await _call(
        hass,
        "move_completion",
        task_id=task_id,
        old_ts=ts,
        new_completed_at=dt_util.now() - timedelta(days=2),
    )
    assert [event.data["reading"] for event in events] == [5.0, 5.0]


@pytest.mark.usefixtures("hk")
@pytest.mark.parametrize(
    ("binding", "unit"), [({}, "km"), ({"attribute": "trip"}, "mi")]
)
async def test_a_deleted_meter_task_keeps_the_unit_that_the_history_showed(
    hass: HomeAssistant, binding: dict[str, Any], unit: str
) -> None:
    attributes = {"unit_of_measurement": "km", "trip": 3}
    hass.states.async_set("sensor.odometer", "71271", attributes)
    await _call(hass, "add_asset", name="Car")
    device_id = coordinator(hass).store.list_assets()[0]["device_id"]
    sensor = {"entity_id": "sensor.odometer", "mode": "usage", "target": 10, **binding}
    task_id = await _add(
        hass,
        recurrence_type="sensor",
        sensor=sensor,
        device_id=device_id,
        reading_unit="mi",
    )
    await _call(hass, "complete_task", task_id=task_id)
    await _call(hass, "delete_task", task_id=task_id)
    [entry] = coordinator(hass).store.list_assets()[0]["task_history"]
    assert entry["reading_unit"] == unit
