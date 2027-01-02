"""Automatic skip in the real integration (#280): the start, the events and the cards.

The ``clock`` fixture moves only ``dt_util.now``, as in ``test_overdue_repeats.py``.
The limits themselves are in ``tests/unit/test_automatic_skip.py``.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
import voluptuous as vol
from homeassistant.const import EVENT_HOMEASSISTANT_STARTED
from homeassistant.core import Context, CoreState, HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from pytest_homeassistant.common import (
    async_capture_events,
    async_fire_time_changed,
    async_mock_service,
)

from custom_components.home_keeper import caller, models
from custom_components.home_keeper.const import (
    EVENT_TASK_OVERDUE,
    EVENT_TASK_OVERDUE_RESOLVED,
    EVENT_TASK_SKIPPED,
)
from custom_components.home_keeper.coordinator import _EDGE_STATE_STORE

from .conftest import Clock, coordinator, pass_at

MINUTE = timedelta(minutes=1)
DAY = timedelta(days=1)
WEEK = timedelta(weeks=1)


@pytest.fixture
def hk_options() -> dict[str, Any]:
    return {
        "notifications": [
            {
                "id": "n1",
                "name": "Chores",
                "targets": ["mobile_app_phone"],
                "auto": {"overdue": True, "due_soon": False},
            }
        ]
    }


@pytest.fixture
def due() -> datetime:
    """The due time of the tasks: 19:00, 2 days from today."""
    now = dt_util.now()
    return now.replace(hour=19, minute=0, second=0, microsecond=0) + 2 * DAY


@pytest.fixture
def limit(due: datetime) -> datetime:
    return due.replace(hour=9) + DAY


@pytest.fixture
def hk_store(due: datetime) -> dict[str, Any]:
    """A weekly bin with a limit of 09:00, and the same task with no limit."""
    now = dt_util.now()
    spec = {"rrule": "FREQ=WEEKLY", "anchor": due.isoformat()}
    late = models.build_task(
        {**spec, "name": "Bin", "automatic_skip": {"at": "09:00"}}, now=now
    )
    plain = models.build_task({**spec, "name": "Plants"}, now=now)
    return {
        "tasks": {"bin": {**late, "id": "bin"}, "plants": {**plain, "id": "plants"}},
        "assets": {},
    }


def _task(hass: HomeAssistant, task_id: str = "bin") -> dict[str, Any]:
    task = coordinator(hass).store.get_task(task_id)
    assert task is not None
    return task


def _due(hass: HomeAssistant, task_id: str = "bin") -> datetime:
    return datetime.fromisoformat(_task(hass, task_id)["next_due"])


async def test_a_late_task_is_skipped_1_time_with_1_event(
    hass: HomeAssistant,
    hk,
    clock: Clock,
    due: datetime,
    limit: datetime,
) -> None:
    cards = async_mock_service(hass, "notify", "mobile_app_phone")
    overdue = async_capture_events(hass, EVENT_TASK_OVERDUE)
    resolved = async_capture_events(hass, EVENT_TASK_OVERDUE_RESOLVED)
    skipped = async_capture_events(hass, EVENT_TASK_SKIPPED)

    await pass_at(hass, clock, due + MINUTE)
    assert sorted(e.data["task_id"] for e in overdue) == ["bin", "plants"]
    assert len(cards) == 1
    await pass_at(hass, clock, limit - MINUTE)
    assert skipped == []
    # A refresh for a user finds the limit. The skip is still the clock's.
    with caller.caller(Context(user_id="someone")):
        await pass_at(hass, clock, limit + MINUTE)
    for minutes in (6, 11):
        await pass_at(hass, clock, limit + minutes * MINUTE)

    (event,) = skipped
    assert event.data["task_id"] == "bin"
    assert event.data["origin"] == "automatic_skip"
    assert event.context.user_id is None
    assert [e.data["task_id"] for e in resolved] == ["bin"]
    assert len(overdue) == 2
    assert len(cards) == 1
    assert _due(hass) == due + WEEK
    assert _task(hass)["completions"] == []
    assert [e["not_done_by"] for e in _task(hass)["skips"]] == [limit.isoformat()]
    # The task with no limit stays overdue.
    assert _due(hass, "plants") == due
    assert _task(hass, "plants")["skips"] == []


async def test_a_date_that_is_skipped_in_the_same_pass_sends_no_overdue(
    hass: HomeAssistant,
    hk,
    clock: Clock,
    due: datetime,
    limit: datetime,
) -> None:
    await hass.services.async_call(
        "home_keeper", "delete_task", {"task_id": "plants"}, blocking=True
    )
    cards = async_mock_service(hass, "notify", "mobile_app_phone")
    overdue = async_capture_events(hass, EVENT_TASK_OVERDUE)
    skipped = async_capture_events(hass, EVENT_TASK_SKIPPED)
    await pass_at(hass, clock, due - MINUTE)
    await pass_at(hass, clock, limit)
    assert len(skipped) == 1
    assert overdue == []
    assert cards == []


async def test_a_start_after_the_limit_skips_when_the_automations_listen(
    hass: HomeAssistant,
    hk,
    clock: Clock,
    due: datetime,
    limit: datetime,
    tmp_path: Path,
) -> None:
    """3 weeks off give 1 skip, and an automation on the skip runs."""
    # The automation component writes its blueprints there.
    hass.config.config_dir = str(tmp_path)
    cards = async_mock_service(hass, "notify", "mobile_app_phone")
    ran = async_mock_service(hass, "test", "ran")
    overdue = async_capture_events(hass, EVENT_TASK_OVERDUE)
    skipped = async_capture_events(hass, EVENT_TASK_SKIPPED)
    assert await hass.config_entries.async_unload(hk.entry_id)
    hass.data.pop(_EDGE_STATE_STORE)
    clock.move_to(limit + 3 * WEEK + MINUTE)

    hass.set_state(CoreState.starting)
    assert await hass.config_entries.async_setup(hk.entry_id)
    assert await async_setup_component(
        hass,
        "automation",
        {
            "automation": {
                "triggers": {
                    "trigger": "home_keeper.task_skipped",
                    "target": {"entity_id": "todo.home_keeper_tasks"},
                },
                "actions": {"action": "test.ran"},
            }
        },
    )
    await hass.async_block_till_done()
    await coordinator(hass).async_refresh()
    assert skipped == []
    hass.set_state(CoreState.running)
    hass.bus.async_fire(EVENT_HOMEASSISTANT_STARTED)
    await hass.async_block_till_done()
    assert skipped == []

    for ticks in (1, 2):
        async_fire_time_changed(hass, dt_util.utcnow() + ticks * 6 * MINUTE)
        await hass.async_block_till_done()
    assert len(skipped) == 1
    assert len(ran) == 1
    assert _due(hass) == due + 4 * WEEK
    assert _task(hass)["skips"][0]["not_done_by"] == limit.isoformat()
    assert overdue == []
    assert cards == []


async def test_the_first_refresh_after_a_reload_skips(
    hass: HomeAssistant,
    hk,
    clock: Clock,
    limit: datetime,
) -> None:
    async_mock_service(hass, "notify", "mobile_app_phone")
    skipped = async_capture_events(hass, EVENT_TASK_SKIPPED)
    clock.move_to(limit)
    assert await hass.config_entries.async_reload(hk.entry_id)
    await pass_at(hass, clock, limit)
    assert len(skipped) == 1


async def test_the_services_set_change_and_remove_the_limit(
    hass: HomeAssistant, hk
) -> None:
    async def call(name: str, /, **data: Any) -> Any:
        return await hass.services.async_call(
            "home_keeper", name, data, blocking=True, return_response=name == "add_task"
        )

    fields = {"rrule": "FREQ=DAILY", "anchor": dt_util.now().isoformat()}
    added = await call("add_task", name="Dog", automatic_skip={"at": "21:00"}, **fields)
    task_id = added["task_id"]
    assert _task(hass, task_id)["automatic_skip"] == {"at": "21:00"}
    await call("update_task", task_id=task_id, automatic_skip={"at": "22:15:00"})
    assert _task(hass, task_id)["automatic_skip"] == {"at": "22:15"}
    await call("update_task", task_id=task_id, automatic_skip=None)
    assert "automatic_skip" not in _task(hass, task_id)

    with pytest.raises(ServiceValidationError):
        await call("add_task", name="Cat", automatic_skip={"at": "21:00"})
    for bad in ("21:00", {}, {"at": "21:00", "days": 1}):
        with pytest.raises(vol.Invalid):
            await call("update_task", task_id=task_id, automatic_skip=bad)
