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
@pytest.mark.parametrize(("binding", "unit"), [({}, "km"), ({"attribute": "trip"}, "")])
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


USAGE = {"entity_id": "sensor.odometer", "mode": "usage", "target": 1000}


@pytest.mark.usefixtures("hk")
async def test_an_old_reading_does_not_move_the_meter_of_a_converted_task(
    hass: HomeAssistant,
) -> None:
    """The store gives each action to the pure rules (``MeterLog`` tests the rules)."""
    hass.states.async_set("sensor.odometer", "5100")
    task_id = await _add(
        hass, recurrence_type="floating", interval=7, unit="days", reading_unit="mm"
    )
    for days, reading in ((3, 1.5), (2, 1.25)):
        when = dt_util.now() - timedelta(days=days)
        await _call(
            hass, "complete_task", task_id=task_id, reading=reading, completed_at=when
        )
    sensor = {**USAGE, "baseline": 5000}
    await _call(
        hass, "update_task", task_id=task_id, recurrence_type="sensor", sensor=sensor
    )
    ts = _task(hass, task_id)["completions"][-1]["ts"]
    await _call(hass, "update_completion", task_id=task_id, ts=ts, reading=1)
    assert _task(hass, task_id)["sensor"]["baseline"] == 5000
    await _call(hass, "delete_completion", task_id=task_id, ts=ts)
    assert _task(hass, task_id)["sensor"]["baseline"] == 5000
    assert _task(hass, task_id)["next_due"] is None


@pytest.mark.usefixtures("hk")
@pytest.mark.parametrize(
    ("record", "edit", "delete", "log"),
    [
        ("complete_task", "update_completion", "delete_completion", "completions"),
        ("skip_task", "update_skip", "delete_skip", "skips"),
    ],
)
async def test_an_undo_after_a_correction_gives_the_corrected_reading(
    hass: HomeAssistant, record: str, edit: str, delete: str, log: str
) -> None:
    hass.states.async_set("sensor.odometer", "200")
    task_id = await _add(
        hass, recurrence_type="sensor", sensor={**USAGE, "baseline": 0}
    )
    for reading in (100, 200):
        await _call(hass, record, task_id=task_id, reading=reading)
    first, second = (entry["ts"] for entry in _task(hass, task_id)[log])
    await _call(hass, edit, task_id=task_id, ts=first, reading=150)
    assert _task(hass, task_id)["sensor"]["baseline"] == 200
    await _call(hass, delete, task_id=task_id, ts=second)
    assert _task(hass, task_id)["sensor"]["baseline"] == 150
    await _call(hass, delete, task_id=task_id, ts=first)
    assert _task(hass, task_id)["sensor"]["baseline"] == 0


@pytest.mark.usefixtures("hk")
@pytest.mark.parametrize(("by_hand", "after_undo"), [(False, 100), (True, 500)])
@pytest.mark.parametrize(
    ("log", "service", "undo"),
    [
        ("completions", "complete_task", "delete_completion"),
        ("skips", "skip_task", "delete_skip"),
    ],
)
async def test_an_undo_of_an_entry_with_no_reading(
    hass: HomeAssistant,
    log: str,
    service: str,
    undo: str,
    by_hand: bool,
    after_undo: float,
) -> None:
    """The first reading after it belongs to the entry. A number of the user stays."""
    task_id = await _add(
        hass, recurrence_type="sensor", sensor={**USAGE, "baseline": 100}
    )
    await _call(hass, service, task_id=task_id)
    assert _task(hass, task_id)["sensor"]["baseline"] is None
    if by_hand:
        await _call(hass, "set_task_meter", task_id=task_id, baseline=500)
    else:
        await coordinator(hass).store.set_sensor_baseline(task_id, 500)
    [entry] = _task(hass, task_id)[log]
    assert entry["meter_set"] == (None if by_hand else 500)
    await _call(hass, undo, task_id=task_id, ts=entry["ts"])
    assert _task(hass, task_id)["sensor"]["baseline"] == after_undo


@pytest.mark.usefixtures("hk")
async def test_a_late_done_after_a_start_by_hand(hass: HomeAssistant) -> None:
    """The latest Done sets the start. An older one only fills in the log."""
    task_id = await _add(
        hass, recurrence_type="sensor", sensor={**USAGE, "baseline": 100}
    )
    await _call(hass, "set_task_meter", task_id=task_id, baseline=500)
    hour_ago, *older = [
        (dt_util.now() - timedelta(hours=hours)).isoformat() for hours in (1, 2, 9)
    ]
    for when, reading in ((hour_ago, 300), (older[0], 200)):
        await _call(
            hass,
            "complete_task",
            task_id=task_id,
            completed_at=when,
            reading=reading,
        )
        assert _task(hass, task_id)["sensor"]["baseline"] == 300
    # A move past the older Done, to 9 hours ago, and back.
    for old_ts, new_ts, start in (
        (hour_ago, older[1], 500),
        (older[1], hour_ago, 300),
    ):
        move = {"old_ts": old_ts, "new_completed_at": new_ts}
        await _call(hass, "move_completion", task_id=task_id, **move)
        assert _task(hass, task_id)["sensor"]["baseline"] == start
    await _call(hass, "delete_completion", task_id=task_id, ts=hour_ago)
    assert _task(hass, task_id)["sensor"]["baseline"] == 500
    # An older Done that becomes the latest one sets the start.
    await _call(hass, "complete_task", task_id=task_id, completed_at=hour_ago)
    await _call(hass, "set_task_meter", task_id=task_id, baseline=600)
    half = (dt_util.now() - timedelta(minutes=30)).isoformat()
    move = {"old_ts": older[0], "new_completed_at": half}
    await _call(hass, "move_completion", task_id=task_id, **move)
    assert _task(hass, task_id)["sensor"]["baseline"] == 200


@pytest.mark.usefixtures("hk")
async def test_a_moved_skip_sets_the_start(hass: HomeAssistant) -> None:
    """A skip that becomes the latest entry sets the start, as a new one does."""
    sensor = {**USAGE, "baseline": 100}
    task_id = await _add(hass, recurrence_type="sensor", sensor=sensor)
    three, two, one = [
        (dt_util.now() - timedelta(hours=hours)).isoformat() for hours in (3, 2, 1)
    ]
    await _call(hass, "skip_task", task_id=task_id, reading=300)
    now = _task(hass, task_id)["skips"][0]["ts"]
    await _call(hass, "move_skip", task_id=task_id, old_ts=now, new_ts=three)
    await _call(hass, "complete_task", task_id=task_id, completed_at=two, reading=200)
    await _call(hass, "set_task_meter", task_id=task_id, baseline=500)
    await _call(hass, "move_skip", task_id=task_id, old_ts=three, new_ts=one)
    assert _task(hass, task_id)["sensor"]["baseline"] == 300


@pytest.mark.usefixtures("hk")
async def test_an_import_of_old_work_keeps_the_start(hass: HomeAssistant) -> None:
    sensor = {**USAGE, "baseline": 100_000}
    task_id = await _add(hass, recurrence_type="sensor", sensor=sensor)
    entry = {"completed_at": "2019-05-01", "reading": 20_000}
    record = {"id": task_id, "name": "T", "history": [entry]}
    document = {"home_keeper": {"format": 1}, "tasks": [record]}
    await _call(hass, "import_data", response=True, document=document)
    task = _task(hass, task_id)
    assert [e["reading"] for e in task["completions"]] == [20_000]
    assert task["sensor"]["baseline"] == 100_000
