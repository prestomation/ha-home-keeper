"""The checklist of a task (#658), through the real services and entities."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from homeassistant.core import Event, HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from pytest_homeassistant.common import async_capture_events

from .conftest import coordinator

TODO = "todo.home_keeper_tasks"
CHECKED = "home_keeper_task_step_checked"


async def _call(hass: HomeAssistant, name: str, /, **data: Any) -> Any:
    returns = name == "add_task"
    return await hass.services.async_call(
        "home_keeper", name, data, blocking=True, return_response=returns
    )


async def _add(hass: HomeAssistant, count: int = 2, **data: Any) -> str:
    steps = [{"text": f"Step {n}"} for n in range(count)]
    fields = {"name": "Winter prep", "interval": 12, "unit": "months", **data}
    task_id = (await _call(hass, "add_task", steps=steps, **fields))["task_id"]
    await hass.async_block_till_done()
    return task_id


def _task(hass: HomeAssistant, task_id: str) -> dict[str, Any]:
    task = coordinator(hass).store.get_task(task_id)
    assert task is not None
    return task


def _done(hass: HomeAssistant, task_id: str) -> list[bool]:
    return [step["done"] for step in _task(hass, task_id)["steps"]]


async def test_20_checks_at_the_same_time_all_stay(hass: HomeAssistant, hk) -> None:
    events: list[Event] = async_capture_events(hass, CHECKED)
    task_id = await _add(hass, 20)
    ids = [step["id"] for step in _task(hass, task_id)["steps"]]
    await asyncio.gather(
        *(_call(hass, "check_step", task_id=task_id, step_id=i, done=True) for i in ids)
    )
    assert _done(hass, task_id) == [True] * 20
    assert sorted(e.data["steps_done"] for e in events) == list(range(1, 21))
    assert _task(hass, task_id)["completions"] == []


async def test_the_same_check_2_times_fires_1_event(hass: HomeAssistant, hk) -> None:
    events: list[Event] = async_capture_events(hass, CHECKED)
    task_id = await _add(hass)
    for _ in range(2):
        await _call(
            hass, "check_step", task_id="Winter prep", step_id="Step 1", done=True
        )
    assert _done(hass, task_id) == [False, True]
    assert len(events) == 1
    assert events[0].data["step_text"] == "Step 1"


@pytest.mark.parametrize("step_id", ["Paint", "Step"])
async def test_a_step_that_is_not_there_is_an_error(
    hass: HomeAssistant, hk, step_id: str
) -> None:
    task_id = await _add(hass)
    with pytest.raises(ServiceValidationError) as err:
        await _call(hass, "check_step", task_id=task_id, step_id=step_id, done=True)
    assert err.value.translation_key == "unknown_step"
    assert _done(hass, task_id) == [False, False]


async def test_a_text_of_2_steps_is_an_error(hass: HomeAssistant, hk) -> None:
    task_id = await _add(hass)
    steps = [{"text": "Drain"}, {"text": "Drain"}]
    await _call(hass, "update_task", task_id=task_id, steps=steps)
    with pytest.raises(ServiceValidationError) as err:
        await _call(hass, "check_step", task_id=task_id, step_id="Drain", done=True)
    assert err.value.translation_key == "step_ambiguous"


@pytest.mark.parametrize("service", ["add_task", "update_task"])
async def test_a_list_with_a_check_is_refused(
    hass: HomeAssistant, hk, service: str
) -> None:
    task_id = await _add(hass)
    fields = (
        {"name": "New", "interval": 1, "unit": "days"}
        if service == "add_task"
        else {"task_id": task_id}
    )
    with pytest.raises(Exception, match="done"):
        await _call(hass, service, steps=[{"text": "A", "done": True}], **fields)
    assert _done(hass, task_id) == [False, False]


async def test_the_to_do_item_has_no_step_text(hass: HomeAssistant, hk) -> None:
    await _add(hass, notes="Use the ladder")
    response = await hass.services.async_call(
        "todo", "get_items", {"entity_id": TODO}, blocking=True, return_response=True
    )
    (item,) = [i for i in response[TODO]["items"] if i["summary"] == "Winter prep"]
    assert item["description"] == "Use the ladder"


async def test_a_tick_on_the_to_do_list_clears_the_steps(
    hass: HomeAssistant, hk
) -> None:
    task_id = await _add(hass)
    await _call(hass, "check_step", task_id=task_id, step_id="Step 0", done=True)
    await hass.services.async_call(
        "todo",
        "update_item",
        {"entity_id": TODO, "item": task_id, "status": "completed"},
        blocking=True,
    )
    task = _task(hass, task_id)
    assert _done(hass, task_id) == [False, False]
    assert task["completions"][0]["steps_checked"] == [task["steps"][0]["id"]]
    assert task["completions"][0]["steps_total"] == 2
