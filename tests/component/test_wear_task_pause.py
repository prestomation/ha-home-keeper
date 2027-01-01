"""A change of the interval of a wear part never deletes what the user wrote.

A cleared interval turns the wear task off and keeps it. A set interval turns the same
task on. So its notes, photos, snooze, history and use log stay.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util

from custom_components.home_keeper import assets as asset_model
from custom_components.home_keeper.const import DOMAIN

from .conftest import coordinator

MONTHS = {"replace_interval": 12, "replace_unit": "months"}
USES = {"replace_interval": 25, "replace_unit": "uses"}
CLEARED = {"replace_interval": None, "replace_unit": None}


@pytest.fixture
def hk_store() -> dict[str, Any]:
    """1 appliance with 1 wear part that has no interval."""
    asset = asset_model.build_asset(
        {
            "name": "Boiler",
            "kind": "virtual",
            "parts": [
                {"name": "Anode", "type": "wear", "use_task_name": "Heat the water"}
            ],
        },
        now=dt_util.now(),
    )
    return {"tasks": {}, "assets": {asset["id"]: asset}}


class _Home:
    """The appliance, its wear tasks, and every Home Keeper event."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self.events: list[tuple[str, dict[str, Any]]] = []

        @callback
        def record(event: Event) -> None:
            if event.event_type.startswith(f"{DOMAIN}_task_"):
                name = event.event_type.removeprefix(f"{DOMAIN}_task_")
                self.events.append((name, dict(event.data)))

        hass.bus.async_listen("*", record)

    async def call(self, service: str, **data: Any) -> None:
        await self.hass.services.async_call(DOMAIN, service, data, blocking=True)
        await self.hass.async_block_till_done()

    @property
    def store(self) -> Any:
        return coordinator(self.hass).store

    @property
    def asset(self) -> dict[str, Any]:
        (asset,) = self.store.get_assets().values()
        return asset

    @property
    def tasks(self) -> dict[str, dict[str, Any]]:
        """The wear tasks by role."""
        return {
            task["source"]["part"].get("role", "replace"): task
            for task in self.store.get_tasks().values()
        }

    async def edit_part(self, **fields: Any) -> None:
        part = {**self.asset["parts"][0], **fields}
        sent = {key: value for key, value in part.items() if value is not None}
        await self.call("update_asset", asset_id=self.asset["id"], parts=[sent])

    async def edit_owned_part(self, **fields: Any) -> None:
        """The same edit through the door of an integration that owns the appliance."""
        part = {**self.asset["parts"][0], **fields}
        await self.store.update_managed_asset(self.asset["id"], parts=[part])
        await self.store.reconcile_part_tasks()

    def names(self) -> list[str]:
        return [name for name, _data in self.events]


@pytest.fixture
def home(hass: HomeAssistant, hk: Any) -> _Home:
    return _Home(hass)


async def _write(home: _Home) -> dict[str, Any]:
    """Add everything a user can put on the wear task, and return the task."""
    task_id = home.tasks["replace"]["id"]
    await home.call("complete_task", task_id=task_id)
    await home.call("update_task", task_id=task_id, notes="Turn off the gas first")
    until = dt_util.now() + timedelta(days=400)
    await home.call("snooze_task", task_id=task_id, until=until.isoformat())
    await home.store.add_task_photo(
        task_id, {"filename": "a.jpg", "content_type": "image/jpeg", "size": 3}
    )
    await coordinator(home.hass).async_refresh()
    await home.hass.async_block_till_done()
    return dict(home.tasks["replace"])


async def test_a_cleared_interval_keeps_the_task(home: _Home) -> None:
    await home.edit_part(**MONTHS)
    before = await _write(home)
    home.events.clear()

    await home.edit_part(**CLEARED)

    assert home.tasks == {"replace": {**before, "enabled": False}}
    assert home.names() == ["updated"]
    assert home.events[0][1]["changed_fields"] == ["enabled"]
    assert not home.asset.get("task_history")

    home.events.clear()
    await home.edit_part(**MONTHS)
    assert home.tasks == {"replace": before}
    assert home.names() == ["updated"]
    assert home.events[0][1]["changed_fields"] == ["enabled"]


async def test_a_change_of_the_counting_unit_keeps_the_use_log(home: _Home) -> None:
    await home.edit_part(**USES)
    use_id = home.tasks["use"]["id"]
    for _ in range(3):
        await home.call("complete_task", task_id=use_id)
    await home.call("update_task", task_id=use_id, notes="Count each bath")

    await home.edit_part(**MONTHS)
    assert home.tasks["use"]["enabled"] is False
    assert home.tasks["replace"]["recurrence_type"] == "floating"

    await home.edit_part(**USES)
    use = home.tasks["use"]
    assert (use["id"], use["enabled"], use["notes"]) == (
        use_id,
        True,
        "Count each bath",
    )
    assert len(use["completions"]) == 3
    assert use["name"] == "Heat the water"


@pytest.mark.parametrize(("limit", "due"), [(5, False), (3, True), (2, True)])
async def test_a_new_limit_decides_if_the_task_is_due(
    home: _Home, limit: int, due: bool
) -> None:
    """A due counted item gets an empty interval, then a limit again."""
    await home.edit_part(replace_interval=3, replace_unit="uses")
    for _ in range(3):
        await home.call("complete_task", task_id=home.tasks["use"]["id"])
    assert home.tasks["replace"]["next_due"] is not None

    await home.edit_part(**CLEARED)
    home.events.clear()
    await home.edit_part(replace_interval=limit, replace_unit="uses")

    task = home.tasks["replace"]
    assert task["enabled"] is True
    assert (task["next_due"] is not None) is due
    assert task["completions"] == []
    assert "completed" not in home.names()
    fields = {
        e["task_id"]: e["changed_fields"] for n, e in home.events if n == "updated"
    }
    assert fields[task["id"]] == (["enabled"] if due else ["enabled", "next_due"])


async def test_a_task_that_a_person_made_due_is_still_due_after_the_pause(
    home: _Home,
) -> None:
    """A new limit that is not reached does not end a request (``due_cause``)."""
    await home.edit_part(replace_interval=3, replace_unit="uses")
    await home.call("trigger_task", task_id=home.tasks["replace"]["id"])
    due = home.tasks["replace"]["next_due"]
    assert due is not None

    await home.edit_part(**CLEARED)
    await home.edit_part(replace_interval=5, replace_unit="uses")
    assert home.tasks["replace"]["enabled"] is True
    assert home.tasks["replace"]["next_due"] == due


async def test_an_owner_edit_turns_the_task_off_and_on(home: _Home) -> None:
    home.asset["managed_by"] = {"integration": "glue", "display_name": "Glue"}
    await home.edit_owned_part(**MONTHS)
    task_id = home.tasks["replace"]["id"]

    await home.edit_owned_part(**CLEARED)
    assert home.tasks["replace"]["enabled"] is False
    await home.edit_owned_part(**MONTHS)
    assert home.tasks["replace"]["id"] == task_id
    assert home.tasks["replace"]["enabled"] is True


async def test_an_import_turns_the_task_off_and_on(home: _Home) -> None:
    await home.edit_part(**MONTHS)
    before = dict(home.tasks["replace"])
    for fields in (CLEARED, MONTHS):
        asset = home.asset
        record = {**asset, "parts": [{**asset["parts"][0], **fields}]}
        await home.store.async_import_records(
            assets_to_write=[(asset["id"], record, False)], tasks_to_write=[]
        )
        await home.store.reconcile_part_tasks()
        assert home.tasks["replace"]["enabled"] is (fields is MONTHS)
    assert home.tasks["replace"] == before


async def test_a_paused_task_cannot_be_enabled_or_deleted(home: _Home) -> None:
    await home.edit_part(**MONTHS)
    await home.edit_part(**CLEARED)
    task_id = home.tasks["replace"]["id"]

    with pytest.raises(HomeAssistantError, match="replacement interval"):
        await home.call("update_task", task_id=task_id, enabled=True)
    with pytest.raises(HomeAssistantError, match="remove the part"):
        await home.call("delete_task", task_id=task_id)
    await home.call("update_task", task_id=task_id, notes="Still mine")
    assert home.tasks["replace"]["notes"] == "Still mine"
    assert home.tasks["replace"]["enabled"] is False


async def test_a_removed_part_still_removes_its_paused_task(home: _Home) -> None:
    await home.edit_part(**MONTHS)
    await home.call("complete_task", task_id=home.tasks["replace"]["id"])
    await home.edit_part(**CLEARED)
    home.events.clear()

    await home.call("update_asset", asset_id=home.asset["id"], parts=[])

    assert home.tasks == {}
    assert home.names() == ["deleted"]
    assert len(home.asset["task_history"]) == 1


async def test_a_task_the_user_disabled_stays_off(home: _Home) -> None:
    """Only a new interval turns a task on. Another edit of the part does not."""
    await home.edit_part(**MONTHS)
    task_id = home.tasks["replace"]["id"]
    await home.call("update_task", task_id=task_id, enabled=False)
    await home.edit_part(replace_interval=6)
    assert home.tasks["replace"]["enabled"] is False
    await home.call("update_task", task_id=task_id, enabled=True)
    assert home.tasks["replace"]["enabled"] is True
