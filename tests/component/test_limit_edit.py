"""An edit of a limit clears a task that only the old limit made due.

The part of the report counts uses, with a limit of 30 uses or 3 months. It was
replaced 5 months ago, so its replacement task is due. The edit to 250 uses or 12
months leaves no limit that is reached.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.util import dt as dt_util
from pytest_homeassistant.common import MockConfigEntry

from custom_components.home_keeper import assets as asset_model
from custom_components.home_keeper import reconcile
from custom_components.home_keeper.const import (
    DOMAIN,
    EVENT_TASK_COMPLETED,
    EVENT_TASK_OVERDUE_RESOLVED,
    EVENT_TASK_TRIGGERED,
    EVENT_TASK_UPDATED,
)

from .conftest import coordinator
from .test_todo_sync_burst import FamilyList, family, hk_options  # noqa: F401

# The options sync a profile onto the list, so the list must be there before setup.
pytestmark = pytest.mark.usefixtures("family")

OLD_LIMITS = {
    "replace_interval": 30,
    "replace_unit": "uses",
    "replace_also_every": {"interval": 3, "unit": "months"},
}
NEW_LIMITS = {
    "replace_interval": 250,
    "replace_also_every": {"interval": 12, "unit": "months"},
}


def _part(**extra: Any) -> dict[str, Any]:
    replaced = (dt_util.now() - timedelta(days=152)).date().isoformat()
    return {
        "name": "Coating",
        "type": "wear",
        "last_replaced": replaced,
        **OLD_LIMITS,
        **extra,
    }


@pytest.fixture
def hk_store(request: pytest.FixtureRequest) -> dict[str, Any]:
    extra = getattr(request, "param", {})
    asset = asset_model.build_asset(
        {"name": "Rain jacket", "kind": "virtual", "parts": [_part()], **extra},
        now=dt_util.now(),
    )
    return {"tasks": {}, "assets": {asset["id"]: asset}}


def _replacement(hass: HomeAssistant) -> dict[str, Any]:
    [task] = [
        task
        for task in coordinator(hass).store.list_tasks()
        if reconcile.part_source(task) and not reconcile.is_use_task(task)
    ]
    return task


async def _edit(
    hass: HomeAssistant, changes: dict[str, Any], *, service: str = "update_asset"
) -> None:
    [asset] = coordinator(hass).store.list_assets()
    # The service takes no null for a field that the part does not have.
    part = {k: v for k, v in asset["parts"][0].items() if v is not None}
    await hass.services.async_call(
        DOMAIN,
        service,
        {"asset_id": asset["id"], "parts": [{**part, **changes}]},
        blocking=True,
    )
    await hass.async_block_till_done()


async def _refresh(hass: HomeAssistant) -> None:
    await coordinator(hass).async_refresh()
    await hass.async_block_till_done()


def _record(hass: HomeAssistant, *names: str) -> list[Event]:
    seen: list[Event] = []

    @callback
    def add(event: Event) -> None:
        seen.append(event)

    for name in names:
        hass.bus.async_listen(name, add)
    return seen


async def test_a_raised_limit_clears_the_task_that_it_made_due(
    hass: HomeAssistant,
    family: FamilyList,  # noqa: F811
    hk: MockConfigEntry,
) -> None:
    await _refresh(hass)
    task = _replacement(hass)
    assert task["next_due"] is not None
    [line] = [item for item in family.todo_items or [] if item.summary == task["name"]]
    seen = _record(
        hass,
        EVENT_TASK_COMPLETED,
        EVENT_TASK_OVERDUE_RESOLVED,
        EVENT_TASK_TRIGGERED,
        EVENT_TASK_UPDATED,
    )

    await _edit(hass, NEW_LIMITS)
    await _refresh(hass)

    cleared = _replacement(hass)
    assert cleared["id"] == task["id"]
    assert cleared["next_due"] is None
    assert cleared["completions"] == []
    assert not cleared.get("skips")
    assert cleared["last_completed"] is None
    # The end of the overdue period is announced 1 time, and no completion is.
    assert [event.event_type for event in seen] == [
        EVENT_TASK_UPDATED,
        EVENT_TASK_OVERDUE_RESOLVED,
    ]
    assert {event.data["task_id"] for event in seen} == {task["id"]}
    assert seen[0].data["changed_fields"] == ["next_due"]
    # The synced list drops the line. A ticked line would read as a completion.
    assert line.uid not in {item.uid for item in family.todo_items or []}


async def test_a_task_that_a_person_made_due_stays_due(
    hass: HomeAssistant, hk: MockConfigEntry
) -> None:
    await _edit(hass, NEW_LIMITS)
    task_id = _replacement(hass)["id"]
    assert _replacement(hass)["next_due"] is None
    await hass.services.async_call(
        DOMAIN, "trigger_task", {"task_id": task_id}, blocking=True
    )
    due = _replacement(hass)["next_due"]
    assert due is not None

    await _edit(hass, {"replace_interval": 200})
    assert _replacement(hass)["next_due"] == due


async def test_a_lowered_limit_makes_the_task_due(
    hass: HomeAssistant, hk: MockConfigEntry
) -> None:
    await _edit(hass, NEW_LIMITS)
    assert _replacement(hass)["next_due"] is None
    await _edit(hass, OLD_LIMITS)
    assert _replacement(hass)["next_due"] is not None


async def test_a_stock_edit_keeps_the_task_due(
    hass: HomeAssistant, hk: MockConfigEntry
) -> None:
    due = _replacement(hass)["next_due"]
    assert due is not None
    await _edit(hass, {"stock": 4, "reorder_at": 1})
    assert _replacement(hass)["next_due"] == due


@pytest.mark.parametrize(
    "hk_store",
    [{"managed_by": {"integration": "glue", "display_name": "Glue"}}],
    indirect=True,
)
async def test_the_edit_of_an_owner_clears_the_task_too(
    hass: HomeAssistant, hk: MockConfigEntry
) -> None:
    assert _replacement(hass)["next_due"] is not None
    await _edit(hass, NEW_LIMITS, service="update_managed_asset")
    assert _replacement(hass)["next_due"] is None


@pytest.mark.parametrize("target", [500, 110])
async def test_a_raised_meter_target_clears_a_sensor_task_only_below_it(
    hass: HomeAssistant, hk: MockConfigEntry, target: int
) -> None:
    sensor = {"entity_id": "sensor.hours", "mode": "usage", "target": 100}
    hass.states.async_set("sensor.hours", "0")
    reply = await hass.services.async_call(
        DOMAIN,
        "add_task",
        {"name": "Oil", "recurrence_type": "sensor", "sensor": sensor},
        blocking=True,
        return_response=True,
    )
    task_id = str(reply["task_id"])
    await _refresh(hass)
    hass.states.async_set("sensor.hours", "120")
    await _refresh(hass)
    task = coordinator(hass).store.get_tasks()[task_id]
    assert task["next_due"] is not None
    seen = _record(hass, EVENT_TASK_UPDATED, EVENT_TASK_OVERDUE_RESOLVED)

    await hass.services.async_call(
        DOMAIN,
        "update_task",
        {"task_id": task_id, "sensor": {**task["sensor"], "target": target}},
        blocking=True,
    )
    await _refresh(hass)
    edited = coordinator(hass).store.get_tasks()[task_id]
    assert (edited["next_due"] is None) is (target == 500)
    names = [event.event_type for event in seen]
    if target == 500:
        assert names == [EVENT_TASK_UPDATED, EVENT_TASK_OVERDUE_RESOLVED]
        assert seen[0].data["changed_fields"] == ["next_due", "sensor"]
    else:
        assert names == [EVENT_TASK_UPDATED]
        assert seen[0].data["changed_fields"] == ["sensor"]
    assert edited["completions"] == []
    assert edited["sensor"]["baseline"] == 0
