"""A tick that lands while the to-do list sync is busy.

``TodoSyncDriver.async_sync`` runs at most ``_MAX_PASSES`` passes. A new task that
someone ticks off at once uses all of them: the add, the pass that the tick lands in,
the completion, and the line of the next occurrence. The change that the last pass
makes asks for 1 more pass, and that pass gives the new line its uid. The driver lost
the request, so the line had no uid until the next refresh, up to 10 seconds later. A
tick on the line in that time did not count, and a deleted line did not come back,
until the hold of 20 minutes was over (``todo_items.UNCONFIRMED_GRACE``).
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from datetime import timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from homeassistant.components.todo import (
    TodoItem,
    TodoItemStatus,
    TodoListEntity,
    TodoListEntityFeature,
)
from homeassistant.components.todo.const import DATA_COMPONENT
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from pytest_homeassistant.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.home_keeper import shopping_sync, todo_list_sync
from custom_components.home_keeper.const import DOMAIN
from custom_components.home_keeper.todo_items import ABSENT_GRACE
from custom_components.home_keeper.todo_sync_driver import (
    FOLLOW_UP_DELAY,
    TodoSyncDriver,
)

from .conftest import coordinator

LIST = "todo.family"
NAME = "Clean the gutters"


async def _io() -> None:
    """Let the loop run, as the file or network access of a real list does."""
    await asyncio.sleep(0)
    await asyncio.sleep(0)


class FamilyList(TodoListEntity):
    """A list of another integration that keeps ticked lines, like ``local_todo``."""

    entity_id = LIST
    _attr_name = "Family"
    _attr_should_poll = False
    _attr_supported_features = (
        TodoListEntityFeature.CREATE_TODO_ITEM
        | TodoListEntityFeature.UPDATE_TODO_ITEM
        | TodoListEntityFeature.DELETE_TODO_ITEM
        | TodoListEntityFeature.SET_DUE_DATE_ON_ITEM
    )

    def __init__(self) -> None:
        self._attr_todo_items: list[TodoItem] = []
        self._made = 0

    async def async_create_todo_item(self, item: TodoItem) -> None:
        self._made += 1
        item.uid = f"line-{self._made}"
        self._attr_todo_items.append(item)
        self.async_write_ha_state()
        await _io()

    async def async_update_todo_item(self, item: TodoItem) -> None:
        items = self._attr_todo_items
        items[[i.uid for i in items].index(item.uid)] = item
        self.async_write_ha_state()
        await _io()

    async def async_delete_todo_items(self, uids: list[str]) -> None:
        self._attr_todo_items = [i for i in self._attr_todo_items if i.uid not in uids]
        self.async_write_ha_state()
        await _io()

    def tick(self, uid: str) -> None:
        """A person ticks a line on a phone."""
        item = next(i for i in self._attr_todo_items if i.uid == uid)
        item.status = TodoItemStatus.COMPLETED
        self.async_write_ha_state()

    def open_uids(self) -> list[str]:
        return [
            str(i.uid)
            for i in self._attr_todo_items
            if i.status == TodoItemStatus.NEEDS_ACTION
        ]


@pytest.fixture
def hk_store() -> dict[str, Any]:
    return {"tasks": {}, "assets": {}}


@pytest.fixture
def hk_options() -> dict[str, Any]:
    return {
        "profiles": [
            {
                "id": "family",
                "name": "Family",
                "filter": {"status": "all"},
                "sync": {
                    "entity_id": LIST,
                    "two_way": True,
                    "vanish_as_completed": False,
                },
            }
        ]
    }


@pytest.fixture
async def family(hass: HomeAssistant) -> FamilyList:
    """The list of the household, there before Home Keeper reads it."""
    hass.config.components.add("http")
    # For the action ``homeassistant.update_entity``.
    assert await async_setup_component(hass, "homeassistant", {})
    assert await async_setup_component(hass, "todo", {})
    entity = FamilyList()
    await hass.data[DATA_COMPONENT].async_add_entities([entity])
    return entity


def _after_read(sync: TodoSyncDriver, hook: Callable[[int], None]) -> list[int]:
    """Call *hook* with the pass number, after each pass has read the lists."""
    reads: list[int] = []
    read_lists = sync._read_lists

    async def _read(*args: Any, **kwargs: Any) -> Any:
        snapshots = await read_lists(*args, **kwargs)
        reads.append(len(reads) + 1)
        hook(reads[-1])
        await _io()
        return snapshots

    sync._read_lists = _read  # type: ignore[method-assign]
    return reads


async def _add_and_tick_at_once(hass: HomeAssistant, family: FamilyList) -> str:
    """Add a task, and tick its line while the pass after the add is at work."""
    sync = coordinator(hass).todo_list_sync
    assert sync is not None

    def _tick(number: int) -> None:
        if number == 2:
            family.tick("line-1")

    reads = _after_read(sync, _tick)
    reply = await hass.services.async_call(
        DOMAIN,
        "add_task",
        {"name": NAME, "recurrence_type": "floating", "interval": 1, "unit": "days"},
        blocking=True,
        return_response=True,
    )
    await hass.async_block_till_done()
    # The add, the tick, the completion and the next line: the whole budget.
    assert reads == [1, 2, 3, 4]
    assert family.open_uids() == ["line-2"]
    return str(reply["task_id"])


async def _let_the_burst_end(hass: HomeAssistant) -> None:
    """Fire the follow-up run, but not the refresh that can wait up to 10 s."""
    async_fire_time_changed(
        hass, dt_util.utcnow() + timedelta(seconds=FOLLOW_UP_DELAY + 0.5)
    )
    await hass.async_block_till_done()


def _completions(hass: HomeAssistant, task_id: str) -> int:
    return len(coordinator(hass).store.get_tasks()[task_id]["completions"])


async def test_a_tick_on_the_next_line_counts_after_a_burst(
    hass: HomeAssistant, family: FamilyList, hk: MockConfigEntry
) -> None:
    task_id = await _add_and_tick_at_once(hass, family)
    assert _completions(hass, task_id) == 1
    await _let_the_burst_end(hass)

    family.tick("line-2")
    await hass.async_block_till_done()
    assert _completions(hass, task_id) == 2


async def test_a_deleted_line_comes_back_after_a_burst(
    hass: HomeAssistant,
    family: FamilyList,
    hk: MockConfigEntry,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    task_id = await _add_and_tick_at_once(hass, family)
    await _let_the_burst_end(hass)

    await family.async_delete_todo_items(["line-2"])
    await hass.async_block_till_done()
    # The line can still come back, so Home Keeper waits before it adds another one.
    assert family.open_uids() == []
    sync = coordinator(hass).todo_list_sync
    assert sync is not None
    later = time.monotonic() + ABSENT_GRACE.total_seconds()
    monkeypatch.setattr(
        todo_list_sync, "time", SimpleNamespace(monotonic=lambda: later)
    )
    await sync.async_sync(force=True)
    await hass.async_block_till_done()
    assert family.open_uids() == ["line-3"]
    assert _completions(hass, task_id) == 1


class CachedList(FamilyList):
    """A list that asks its server only sometimes, and that skips full reads.

    ``get_items`` gives what the entity has in memory, as for CalDAV or Google Tasks.
    """

    entity_id = "todo.cached"
    _attr_name = "Cached"

    def __init__(self) -> None:
        super().__init__()
        self.server: list[TodoItem] = []
        self.skips, self.asked = 3, 0
        self.error: Exception | None = None

    async def async_create_todo_item(self, item: TodoItem) -> None:
        await super().async_create_todo_item(item)
        self.server = list(self._attr_todo_items)

    async def async_update(self) -> None:
        self.asked += 1
        if self.error is not None:
            raise self.error
        if self.skips:
            self.skips -= 1
            return
        self._attr_todo_items = list(self.server)

    def gives_no_items(self) -> None:
        """The last read of the server was wrong."""
        self._attr_todo_items = []
        self.async_write_ha_state()


@pytest.mark.parametrize("outcome", ["wrong", "gone", "error"])
async def test_only_a_new_answer_of_the_server_completes_a_task(
    hass: HomeAssistant,
    family: FamilyList,
    hk: MockConfigEntry,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    outcome: str,
) -> None:
    cached = CachedList()
    await hass.data[DATA_COMPONENT].async_add_entities([cached])
    profile = hk.options["profiles"][0]
    to_cached = {"entity_id": cached.entity_id, "vanish_as_completed": True}
    hass.config_entries.async_update_entry(
        hk,
        options={"profiles": [profile | {"sync": profile["sync"] | to_cached}]},
    )
    reply = await hass.services.async_call(
        DOMAIN,
        "add_task",
        {"name": NAME, "recurrence_type": "floating", "interval": 1, "unit": "days"},
        blocking=True,
        return_response=True,
    )
    await hass.async_block_till_done()
    sync = coordinator(hass).todo_list_sync
    assert sync is not None
    await sync.async_sync(force=True)
    assert cached.open_uids() == ["line-1"]
    assert cached.asked == 0

    if outcome == "gone":
        cached.server = []
    if outcome == "error":
        cached.error = OSError("the server is down")
    cached.gives_no_items()
    await hass.async_block_till_done()
    assert cached.asked == 0
    later = time.monotonic() + ABSENT_GRACE.total_seconds()
    monkeypatch.setattr(
        todo_list_sync, "time", SimpleNamespace(monotonic=lambda: later)
    )
    await sync.async_sync(force=True)
    await hass.async_block_till_done()
    assert cached.asked == (1 if outcome == "error" else 4)
    task_id = str(reply["task_id"])
    assert _completions(hass, task_id) == (1 if outcome == "gone" else 0)
    if outcome == "error":
        assert "Update for todo.cached fails" in caplog.text
        caplog.clear()


@pytest.fixture
async def real_http(hass: HomeAssistant) -> Any:
    """The web server, for the API of the repair issues. ``hk`` replaces it later."""
    assert await async_setup_component(hass, "http", {})
    return hass.http


ISSUE_ID = f"todo_list_tasks_gone_{LIST}"


async def _add_tasks(hass: HomeAssistant, *names: str) -> list[str]:
    task_ids = []
    for name in names:
        reply = await hass.services.async_call(
            DOMAIN,
            "add_task",
            {
                "name": name,
                "recurrence_type": "floating",
                "interval": 1,
                "unit": "days",
            },
            blocking=True,
            return_response=True,
        )
        task_ids.append(str(reply["task_id"]))
    await hass.async_block_till_done()
    return task_ids


async def _all_gone(
    hass: HomeAssistant, family: FamilyList, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The list loses all items, and shows none for 5 minutes."""
    sync = coordinator(hass).todo_list_sync
    assert sync is not None
    await sync.async_sync(force=True)
    family._attr_todo_items = []
    await sync.async_sync(force=True)
    # 1 second more: the sum of a float and 300 can be rounded down.
    later = todo_list_sync.time.monotonic() + ABSENT_GRACE.total_seconds() + 1
    for module in (shopping_sync, todo_list_sync):
        clock = SimpleNamespace(monotonic=lambda: later)
        monkeypatch.setattr(module, "time", clock)
    await sync.async_sync(force=True)
    await hass.async_block_till_done()


async def _vanish_as_completed(
    hass: HomeAssistant, hk: MockConfigEntry, real_http: Any
) -> None:
    hass.http = real_http
    assert await async_setup_component(hass, "repairs", {})
    profile = hk.options["profiles"][0]
    sync_all = profile["sync"] | {"vanish_as_completed": True}
    hass.config_entries.async_update_entry(
        hk, options={"profiles": [profile | {"sync": sync_all}]}
    )


@pytest.mark.parametrize("answer", ["complete", "put_back"])
async def test_the_user_answers_when_all_tasks_are_gone(
    hass: HomeAssistant,
    real_http: Any,
    family: FamilyList,
    hk: MockConfigEntry,
    hass_client: Any,
    monkeypatch: pytest.MonkeyPatch,
    answer: str,
) -> None:
    """The list loses 2 tasks at once, and a repair issue asks what that means."""
    await _vanish_as_completed(hass, hk, real_http)
    task_ids = await _add_tasks(hass, NAME, "Sweep the chimney")
    await _all_gone(hass, family, monkeypatch)
    assert [_completions(hass, task_id) for task_id in task_ids] == [0, 0]
    issues = ir.async_get(hass)
    issue = issues.async_get_issue(DOMAIN, ISSUE_ID)
    assert issue is not None
    assert issue.translation_placeholders == {
        "list": "Family",
        "tasks": f"- {NAME}\n- Sweep the chimney",
    }

    client = await hass_client()
    flow = await (
        await client.post(
            "/api/repairs/issues/fix", json={"handler": DOMAIN, "issue_id": ISSUE_ID}
        )
    ).json()
    assert flow["menu_options"] == ["complete", "put_back"]
    assert flow["description_placeholders"] == issue.translation_placeholders
    url = f"/api/repairs/issues/fix/{flow['flow_id']}"
    done = await (await client.post(url, json={"next_step_id": answer})).json()
    assert done["type"] == "create_entry"
    await hass.async_block_till_done()
    assert issues.async_get_issue(DOMAIN, ISSUE_ID) is None
    count = 1 if answer == "complete" else 0
    assert [_completions(hass, task_id) for task_id in task_ids] == [count, count]
    assert len(family.open_uids()) == 2


async def test_a_task_goes_while_the_question_is_open_or_ignored(
    hass: HomeAssistant,
    real_http: Any,
    family: FamilyList,
    hk: MockConfigEntry,
    hass_client: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The answer is for the tasks on the screen, and a new task ends "Ignore"."""
    await _vanish_as_completed(hass, hk, real_http)
    first = await _add_tasks(hass, NAME, "Sweep the chimney")
    await _all_gone(hass, family, monkeypatch)
    client = await hass_client()
    flow = await (
        await client.post(
            "/api/repairs/issues/fix", json={"handler": DOMAIN, "issue_id": ISSUE_ID}
        )
    ).json()
    issues = ir.async_get(hass)
    issues.async_ignore(DOMAIN, ISSUE_ID, True)
    sync = coordinator(hass).todo_list_sync
    assert sync is not None
    await sync.async_sync(force=True)
    ignored = issues.async_get_issue(DOMAIN, ISSUE_ID)
    assert ignored is not None
    assert ignored.dismissed_version is not None

    third = await _add_tasks(hass, "Clean the pump")
    await _all_gone(hass, family, monkeypatch)
    issue = issues.async_get_issue(DOMAIN, ISSUE_ID)
    assert issue is not None
    assert issue.dismissed_version is None
    assert [_completions(hass, task_id) for task_id in first + third] == [0, 0, 0]

    url = f"/api/repairs/issues/fix/{flow['flow_id']}"
    await client.post(url, json={"next_step_id": "complete"})
    await hass.async_block_till_done()
    assert [_completions(hass, task_id) for task_id in first + third] == [1, 1, 0]
    # Home Assistant deletes the issue after the answer. The next pass asks again.
    await sync.async_sync(force=True)
    issue = issues.async_get_issue(DOMAIN, ISSUE_ID)
    assert issue is not None
    assert issue.translation_placeholders is not None
    assert issue.translation_placeholders["tasks"] == "- Clean the pump"


@pytest.mark.parametrize("answer", ["complete", "put_back"])
async def test_1_question_is_for_a_task_and_a_buy_task(
    hass: HomeAssistant,
    real_http: Any,
    family: FamilyList,
    hk: MockConfigEntry,
    hass_client: Any,
    monkeypatch: pytest.MonkeyPatch,
    answer: str,
) -> None:
    """2 syncs write to the list, and each one has only 1 line on it."""
    await _vanish_as_completed(hass, hk, real_http)
    profile = hk.options["profiles"][0]
    sync_all = profile["sync"] | {"include_buy_tasks": True}
    options = {"profiles": [profile | {"filter": {"status": "all"}, "sync": sync_all}]}
    hass.config_entries.async_update_entry(hk, options=options)
    [task_id] = await _add_tasks(hass, NAME)
    part = {"name": "Salt", "type": "consumable", "stock": 0, "reorder_at": 1}
    part |= {"create_buy_task": True, "restock_quantity": 4}
    asset = {"name": "Softener", "parts": [part]}
    await hass.services.async_call(DOMAIN, "add_asset", asset, blocking=True)
    await hass.async_block_till_done()
    buys = coordinator(hass).shopping_sync
    assert buys is not None
    await buys.async_sync(force=True)
    assert len(family.open_uids()) == 2

    def stock() -> Any:
        [found] = coordinator(hass).store.list_assets()
        return found["parts"][0]["stock"]

    family._attr_todo_items = []
    await buys.async_sync(force=True)
    await _all_gone(hass, family, monkeypatch)
    await buys.async_sync(force=True)
    assert (_completions(hass, task_id), stock()) == (0, 0)
    issue = ir.async_get(hass).async_get_issue(DOMAIN, ISSUE_ID)
    assert issue is not None
    assert issue.translation_placeholders is not None
    assert "Salt" in issue.translation_placeholders["tasks"]
    assert NAME in issue.translation_placeholders["tasks"]

    client = await hass_client()
    flow = await (
        await client.post(
            "/api/repairs/issues/fix", json={"handler": DOMAIN, "issue_id": ISSUE_ID}
        )
    ).json()
    url = f"/api/repairs/issues/fix/{flow['flow_id']}"
    await (await client.post(url, json={"next_step_id": answer})).json()
    await hass.async_block_till_done()
    assert ir.async_get(hass).async_get_issue(DOMAIN, ISSUE_ID) is None
    expected = (1, 4) if answer == "complete" else (0, 0)
    assert (_completions(hass, task_id), stock()) == expected
