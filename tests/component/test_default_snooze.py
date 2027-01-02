"""The ``default_snooze_hours`` option on the real integration (#664)."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

import pytest
from homeassistant.core import Context, Event, HomeAssistant, ServiceCall, callback
from homeassistant.exceptions import Unauthorized
from homeassistant.util import dt as dt_util

from custom_components.home_keeper import models
from custom_components.home_keeper.options import current_options

from .conftest import coordinator

PROFILE = {"id": "p1", "name": "Due", "filter": {"status": "overdue"}}


def _notification(**fields: Any) -> dict[str, Any]:
    return {
        "id": "n1",
        "name": "Walk",
        "profile_id": "p1",
        "targets": ["mobile_app_phone"],
        "actions": ["snooze"],
        "snooze_hours": None,
        **fields,
    }


@pytest.fixture
def hk_store() -> dict[str, Any]:
    """1 task that is due since yesterday, so a snooze counts from now."""
    now = dt_util.now()
    task = models.build_task({"name": "Mop", "interval": 1, "unit": "weeks"}, now=now)
    task["next_due"] = (now - timedelta(days=1)).isoformat()
    return {"tasks": {task["id"]: task}, "assets": {}}


@pytest.fixture
def hk_options() -> dict[str, Any]:
    return {"profiles": [PROFILE], "notifications": [_notification()]}


@pytest.fixture
def cards(hass: HomeAssistant) -> list[dict[str, Any]]:
    """What the phone gets."""
    sent: list[dict[str, Any]] = []

    @callback
    def _notify(call: ServiceCall) -> None:
        sent.append(dict(call.data))

    hass.services.async_register("notify", "mobile_app_phone", _notify)
    return sent


async def _call(hass: HomeAssistant, service: str, **data: Any) -> None:
    await hass.services.async_call("home_keeper", service, data, blocking=True)
    await hass.async_block_till_done()


def _task(hass: HomeAssistant) -> dict[str, Any]:
    (task,) = coordinator(hass).store.get_tasks().values()
    return task


def _hours_from_now(hass: HomeAssistant) -> int:
    left = datetime.fromisoformat(_task(hass)["next_due"]) - dt_util.now()
    return round(left / timedelta(hours=1))


async def _send_and_tap(hass: HomeAssistant, cards: list[dict[str, Any]]) -> str:
    """Send the notification, tap Snooze, and return the text of the button."""
    await _call(hass, "notify", notification="Walk")
    (button,) = cards[-1]["data"]["actions"]
    hass.bus.async_fire("mobile_app_notification_action", {"action": button["action"]})
    await hass.async_block_till_done()
    return button["title"]


async def test_the_service_uses_the_default_with_no_reload(
    hass: HomeAssistant, hk
) -> None:
    before = coordinator(hass)
    states: list[str] = []

    @callback
    def _changed(event: Event) -> None:
        new = event.data["new_state"]
        if new is not None and new.state == "unavailable":
            states.append(new.entity_id)

    hass.bus.async_listen("state_changed", _changed)
    await _call(hass, "set_options", default_snooze_hours=72)

    assert coordinator(hass) is before
    assert states == []
    await _call(hass, "snooze_task", task_id="Mop")
    assert _hours_from_now(hass) == 72


async def test_the_service_keeps_24_hours_with_no_default(
    hass: HomeAssistant, hk
) -> None:
    await _call(hass, "snooze_task", task_id="Mop")
    assert _hours_from_now(hass) == 24


async def test_the_hours_of_the_call_win_over_the_default(
    hass: HomeAssistant, hk
) -> None:
    await _call(hass, "set_options", default_snooze_hours=72)
    await _call(hass, "snooze_task", task_id="Mop", hours=2)
    assert _hours_from_now(hass) == 2


@pytest.mark.parametrize(("default", "expected"), [(None, 24), (72, 1)])
async def test_the_service_reads_the_length_of_the_task_once_a_default_is_set(
    hass: HomeAssistant, hk, default: int | None, expected: int
) -> None:
    await _call(hass, "set_options", default_snooze_hours=default)
    await _call(hass, "update_task", task_id="Mop", snooze_hours=1)
    await _call(hass, "snooze_task", task_id="Mop")
    assert _hours_from_now(hass) == expected


async def test_an_empty_value_clears_the_default(hass: HomeAssistant, hk) -> None:
    await _call(hass, "set_options", default_snooze_hours=72)
    await _call(hass, "set_options", default_snooze_hours=None)
    assert current_options(hk)["default_snooze_hours"] is None
    await _call(hass, "snooze_task", task_id="Mop")
    assert _hours_from_now(hass) == 24


async def test_a_tap_uses_the_default(hass: HomeAssistant, hk, cards) -> None:
    await _call(hass, "set_options", default_snooze_hours=72)
    assert "72" in await _send_and_tap(hass, cards)
    assert _hours_from_now(hass) == 72


async def test_a_tap_with_no_default_is_24_hours(
    hass: HomeAssistant, hk, cards
) -> None:
    assert "24" in await _send_and_tap(hass, cards)
    assert _hours_from_now(hass) == 24


async def test_a_length_of_the_notification_wins_over_the_default(
    hass: HomeAssistant, hk, cards
) -> None:
    await _call(
        hass,
        "set_options",
        default_snooze_hours=72,
        notifications=[_notification(snooze_hours=24)],
    )
    assert "24" in await _send_and_tap(hass, cards)
    assert _hours_from_now(hass) == 24


async def test_a_send_with_no_saved_notification_uses_the_default(
    hass: HomeAssistant, hk, cards
) -> None:
    await _call(hass, "set_options", default_snooze_hours=72)
    await _call(hass, "notify", profile="Due", target=["mobile_app_phone"])
    snooze = next(
        a for a in cards[-1]["data"]["actions"] if "::snooze::" in a["action"]
    )
    assert "72" in snooze["title"]
    hass.bus.async_fire("mobile_app_notification_action", {"action": snooze["action"]})
    await hass.async_block_till_done()
    assert _hours_from_now(hass) == 72


async def test_only_an_admin_sets_the_default(
    hass: HomeAssistant, hk, hass_read_only_user
) -> None:
    with pytest.raises(Unauthorized):
        await hass.services.async_call(
            "home_keeper",
            "set_options",
            {"default_snooze_hours": 72},
            blocking=True,
            context=Context(user_id=hass_read_only_user.id),
        )
    assert current_options(hk)["default_snooze_hours"] is None
