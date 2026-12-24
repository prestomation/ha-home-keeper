"""The component tier sets up the integration and makes a service call."""

from homeassistant.core import HomeAssistant

from .conftest import coordinator


async def test_the_integration_sets_up_and_answers(hass: HomeAssistant, hk) -> None:
    response = await hass.services.async_call(
        "home_keeper",
        "add_task",
        {"name": "Smoke", "interval": 1, "unit": "weeks"},
        blocking=True,
        return_response=True,
    )
    assert response["task_id"] in coordinator(hass).store.get_tasks()
