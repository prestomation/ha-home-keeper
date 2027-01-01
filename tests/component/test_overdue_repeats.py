"""The repeated overdue notification in the real integration (#637).

The ``clock`` fixture moves only ``dt_util.now``, because the loop-step check of this
tier reads the other clocks. The phone is a mock ``notify`` service, so each test counts
the cards that leave Home Assistant.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
from pytest_homeassistant.common import async_capture_events, async_mock_service

from custom_components.home_keeper import models
from custom_components.home_keeper.const import EVENT_TASK_OVERDUE
from custom_components.home_keeper.coordinator import _EDGE_STATE_STORE

from .conftest import coordinator

WEEK = timedelta(weeks=1)
HOUR = timedelta(hours=1)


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
def hk_store() -> dict[str, Any]:
    """2 weekly tasks that are overdue since 1 hour, 1 fixed and 1 floating."""
    now = dt_util.now()
    due = now - HOUR
    fixed = models.build_task(
        {"name": "Fixed", "rrule": "FREQ=WEEKLY", "anchor": due.isoformat()}, now=now
    )
    floating = models.build_task(
        {"name": "Floating", "interval": 1, "unit": "weeks"}, now=now
    )
    tasks = [{**task, "next_due": due.isoformat()} for task in (fixed, floating)]
    return {"tasks": {task["id"]: task for task in tasks}, "assets": {}}


class Clock:
    def __init__(self) -> None:
        self.time = dt_util.now()

    def move_to(self, when: datetime) -> None:
        self.time = when


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    clock = Clock()
    monkeypatch.setattr(dt_util, "now", lambda time_zone=None: clock.time)
    return clock


async def _pass(hass: HomeAssistant, clock: Clock, when: datetime) -> None:
    clock.move_to(when)
    await coordinator(hass).async_refresh()
    await hass.async_block_till_done()


async def test_a_repeat_sends_1_card_and_no_event(
    hass: HomeAssistant, hk, clock: Clock
) -> None:
    cards = async_mock_service(hass, "notify", "mobile_app_phone")
    events = async_capture_events(hass, EVENT_TASK_OVERDUE)
    start = dt_util.now()

    await _pass(hass, clock, start + WEEK - 2 * HOUR)
    assert cards == []
    # Both tasks repeat in this pass, and the notification sends 1 time.
    await _pass(hass, clock, start + WEEK)
    assert len(cards) == 1
    await _pass(hass, clock, start + WEEK + HOUR)
    assert len(cards) == 1
    assert events == []


async def test_a_reload_keeps_the_time_of_the_last_pass(
    hass: HomeAssistant, hk, clock: Clock
) -> None:
    cards = async_mock_service(hass, "notify", "mobile_app_phone")
    start = dt_util.now()
    await _pass(hass, clock, start + WEEK)
    assert len(cards) == 1

    assert await hass.config_entries.async_reload(hk.entry_id)
    await hass.async_block_till_done()
    await _pass(hass, clock, start + WEEK + HOUR)
    assert len(cards) == 1

    # A repeat date that passes during the reload sends 1 time after it.
    clock.move_to(start + 2 * WEEK)
    assert await hass.config_entries.async_reload(hk.entry_id)
    await hass.async_block_till_done()
    await _pass(hass, clock, start + 2 * WEEK + HOUR)
    assert len(cards) == 2


async def test_a_restart_sends_no_repeat_until_the_next_date(
    hass: HomeAssistant, hk, clock: Clock
) -> None:
    cards = async_mock_service(hass, "notify", "mobile_app_phone")
    start = dt_util.now()

    assert await hass.config_entries.async_unload(hk.entry_id)
    # A restart starts with an empty ``hass.data``. 3 repeat dates pass.
    hass.data.pop(_EDGE_STATE_STORE)
    clock.move_to(start + 3 * WEEK + HOUR)
    assert await hass.config_entries.async_setup(hk.entry_id)
    await hass.async_block_till_done()
    await _pass(hass, clock, start + 3 * WEEK + 2 * HOUR)
    assert cards == []
    await _pass(hass, clock, start + 4 * WEEK)
    assert len(cards) == 1
