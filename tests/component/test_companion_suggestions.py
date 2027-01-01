"""The suggestion for a robot that comes through MQTT, with the real device registry."""

from __future__ import annotations

from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from pytest_homeassistant.common import MockConfigEntry


async def _suggested(hass: HomeAssistant) -> set[str]:
    response = await hass.services.async_call(
        "home_keeper", "list_companions", {}, blocking=True, return_response=True
    )
    return {c["domain"] for c in response["companions"] if c["status"] == "suggested"}


async def test_only_a_valetudo_robot_brings_the_suggestion(
    hass: HomeAssistant, hk
) -> None:
    mqtt = MockConfigEntry(domain="mqtt")
    mqtt.add_to_hass(hass)
    registry = dr.async_get(hass)
    registry.async_get_or_create(
        config_entry_id=mqtt.entry_id,
        identifiers={("mqtt", "plug")},
        manufacturer="Tasmota",
    )
    assert await _suggested(hass) == set()

    robot = registry.async_get_or_create(
        config_entry_id=mqtt.entry_id,
        identifiers={("mqtt", "robot")},
        manufacturer="Valetudo",
    )
    assert await _suggested(hass) == {"home_keeper_valetudo"}

    registry.async_remove_device(robot.id)
    assert await _suggested(hass) == set()
