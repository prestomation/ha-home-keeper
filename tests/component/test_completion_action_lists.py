"""The caller of a completion that comes from a line on a to-do list (#660).

A script of a run can tick a line on a list that Home Keeper syncs. The completion for
that line must be in the chain of the run, or 2 tasks could complete each other
without end through the list.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock

import pytest
from homeassistant.components.todo import TodoListEntityFeature
from homeassistant.core import Context, HomeAssistant
from homeassistant.setup import async_setup_component
from pytest_homeassistant.common import MockConfigEntry

from custom_components.home_keeper.action_runner import async_new_run
from custom_components.home_keeper.const import OPTION_SHOPPING_LIST_ENTITY

from .action_home import HELPER, SCRIPT, ActionHome
from .conftest import coordinator

LIST = "todo.shopping_list"


def _tick(item: str) -> dict[str, Any]:
    data = {"entity_id": LIST, "item": item, "status": "completed"}
    return {"action": "todo.update_item", "data": data}


@pytest.fixture(autouse=True)
async def shopping_list(hass: HomeAssistant) -> None:
    """The list of Home Assistant itself. It exists before Home Keeper sets up."""
    hass.http = MagicMock()
    hass.config.components.add("http")
    MockConfigEntry(domain="shopping_list").add_to_hass(hass)
    assert await async_setup_component(hass, "shopping_list", {})
    await hass.async_block_till_done()


@pytest.fixture
def hk_store() -> dict[str, Any]:
    return {"tasks": {}, "assets": {}}


@pytest.fixture
def hk_options() -> dict[str, Any]:
    sync = {"entity_id": LIST, "two_way": True, "vanish_as_completed": False}
    family = {"id": "f", "name": "F", "filter": {"status": "all"}, "sync": sync}
    return {"profiles": [family], OPTION_SHOPPING_LIST_ENTITY: LIST}


async def _buy_task(home: ActionHome) -> str:
    """A buy reminder with a completion action, and its line on the shopping list."""
    part = {"name": "Ink", "stock": 1, "reorder_at": 2, "create_buy_task": True}
    await home.call("add_asset", name="Printer", parts=[part])
    (task_id,) = [
        task["id"]
        for task in home.store.get_tasks().values()
        if (task.get("source") or {}).get("buy")
    ]
    await home.call(
        "update_task", task_id=task_id, completion_action={"entity_id": HELPER}
    )
    await coordinator(home.hass).async_settle_buy_tasks()
    return task_id


async def _lines(home: ActionHome) -> list[str]:
    found = await home.hass.services.async_call(
        "todo",
        "get_items",
        {"entity_id": LIST, "status": ["needs_action"]},
        blocking=True,
        return_response=True,
    )
    return [item["summary"] for item in found[LIST]["items"]]


async def _home(hass: HomeAssistant, hk, kind: str) -> tuple[ActionHome, str, str]:
    """A home, a task with a line on the list, and the text of that line."""
    home = ActionHome(hass, hk)
    line = "Clean the filter" if kind == "synced" else "Buy Ink"
    await home.set_up_helpers({"reset_all": {"sequence": [_tick(line)]}})
    task_id = await home.add() if kind == "synced" else await _buy_task(home)
    await home.settle()
    assert line in await _lines(home)
    return home, task_id, line


@pytest.mark.parametrize("kind", ["synced", "shopping"])
async def test_a_line_that_a_run_ticks_starts_no_run(
    hass: HomeAssistant, hk, kind: str
) -> None:
    home, task_id, _line = await _home(hass, hk, kind)
    first = await home.add(SCRIPT, name="Order a filter")
    await home.done(first)
    for _ in range(3):
        await home.wait(11)
    assert home.outcome(first) == ("done", None)
    assert len(home.entries(task_id)) == 1
    assert home.result(task_id) is None
    assert ("input_boolean", "turn_off") not in home.calls


@pytest.mark.parametrize("kind", ["synced", "shopping"])
async def test_a_line_that_a_person_ticks_starts_the_run(
    hass: HomeAssistant, hk, hass_admin_user, kind: str
) -> None:
    home, task_id, line = await _home(hass, hk, kind)
    call = _tick(line)
    await hass.services.async_call(
        "todo",
        "update_item",
        call["data"],
        blocking=True,
        context=Context(user_id=hass_admin_user.id),
    )
    await home.settle()
    (context,) = [
        context
        for (name, data), context in zip(home.events, home.contexts, strict=True)
        if name == "task_completed" and data["task_id"] == task_id
    ]
    assert context.user_id == hass_admin_user.id
    await home.wait(11)
    assert home.outcome(task_id) == ("done", None)


async def test_a_change_is_the_cause_of_1_read_only(hass: HomeAssistant, hk) -> None:
    """A later tick with no known cause does not get the context of an older change."""
    await _home(hass, hk, "synced")
    sync = coordinator(hass).todo_list_sync
    assert sync is not None
    context = Context()
    seen: list[Context | None] = []
    read_lists = sync._read_lists

    async def _read(*args: Any, **kwargs: Any) -> Any:
        snapshots = await read_lists(*args, **kwargs)
        seen.append(sync._cause(LIST))
        return snapshots

    sync._read_lists = _read  # type: ignore[method-assign]
    data = {"entity_id": LIST, "item": "Milk"}
    await hass.services.async_call("todo", "add_item", data, True, context)
    await hass.async_block_till_done()
    await sync.async_sync(force=True)
    assert seen[0] is context
    assert seen[-1] is None


async def test_a_write_of_home_keeper_does_not_hide_a_tick(
    hass: HomeAssistant, hk
) -> None:
    """The tick of a run lands while a pass writes another line."""
    home, task_id, line = await _home(hass, hk, "synced")
    sync = coordinator(hass).todo_list_sync
    assert sync is not None
    run = async_new_run(hass, None)
    assert run is not None
    sync._running = True
    data = _tick(line)["data"]
    await hass.services.async_call(
        "todo", "update_item", data, blocking=True, context=Context(id=run)
    )
    feature = TodoListEntityFeature.CREATE_TODO_ITEM
    line = {"entity_id": LIST, "item": "Another task"}
    assert await sync._call(LIST, feature, "add_item", line)
    sync._running = False
    await sync.async_sync(force=True)
    await home.settle()
    assert len(home.entries(task_id)) == 1
    assert home.result(task_id) is None
