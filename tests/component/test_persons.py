"""Tasks and the real ``person`` integration of Home Assistant (#561)."""

from typing import Any

from homeassistant.core import Context, HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component

from .conftest import coordinator


async def _person(hass: HomeAssistant, name: str, user_id: str | None = None) -> str:
    """Make a person as the Home Assistant settings page does. Returns its item id."""
    from homeassistant.components import person

    await person.async_create_person(hass, name, user_id=user_id)
    await hass.async_block_till_done()
    entry = er.async_get(hass).async_get(f"person.{name.lower()}")
    assert entry is not None
    return entry.unique_id


async def _call(hass: HomeAssistant, service: str, data: dict, **kwargs: Any) -> Any:
    result = await hass.services.async_call(
        "home_keeper", service, data, blocking=True, **kwargs
    )
    await hass.async_block_till_done()
    return result


async def _add(hass: HomeAssistant, **extra: Any) -> str:
    data = {"name": "Bins", "interval": 1, "unit": "weeks", **extra}
    return (await _call(hass, "add_task", data, return_response=True))["task_id"]


def _task(hass: HomeAssistant, task_id: str) -> dict:
    return coordinator(hass).store.get_tasks()[task_id]


async def test_done_records_the_person_of_the_user(
    hass: HomeAssistant, hk, hass_admin_user
) -> None:
    assert await async_setup_component(hass, "person", {})
    await _person(hass, "Ana", hass_admin_user.id)
    task_id = await _add(hass)
    await _call(
        hass,
        "complete_task",
        {"task_id": task_id},
        context=Context(user_id=hass_admin_user.id),
    )
    assert _task(hass, task_id)["completions"][0]["who"] == "person.ana"


async def test_a_renamed_person_keeps_the_task_and_a_deleted_one_leaves(
    hass: HomeAssistant, hk
) -> None:
    from homeassistant.components.person import DATA_PERSON

    assert await async_setup_component(hass, "person", {})
    await _person(hass, "Ana")
    ben = await _person(hass, "Ben")
    await _person(hass, "Cy")
    members = ["person.ana", "person.ben", "person.cy"]
    task_id = await _add(hass, rotation={"members": members})

    er.async_get(hass).async_update_entity(
        "person.ana", new_entity_id="person.ana_maria"
    )
    await hass.async_block_till_done()
    assert _task(hass, task_id)["assignee"] == "person.ana_maria"
    assert _task(hass, task_id)["rotation"]["members"][0] == "person.ana_maria"

    # A disabled person is still a person.
    er.async_get(hass).async_update_entity(
        "person.cy", disabled_by=er.RegistryEntryDisabler.USER
    )
    await hass.async_block_till_done()
    assert hass.states.get("person.cy") is None

    await hass.data[DATA_PERSON].storage_collection.async_delete_item(ben)
    await hass.async_block_till_done()
    assert "person.ben" in _task(hass, task_id)["rotation"]["members"]
    await _call(hass, "complete_task", {"task_id": task_id})
    assert _task(hass, task_id)["assignee"] == "person.cy"
    assert _task(hass, task_id)["rotation"]["members"] == [
        "person.ana_maria",
        "person.cy",
    ]


async def test_done_on_a_notification_records_the_person_of_the_phone(
    hass: HomeAssistant, hk, hass_admin_user
) -> None:
    """The app fires the tap with the user of the phone. The completion runs in a task
    that starts after the callback returns, and it still has that user."""
    from custom_components.home_keeper import notifications

    assert await async_setup_component(hass, "person", {})
    await _person(hass, "Ana", hass_admin_user.id)
    task_id = await _add(hass)
    action = notifications.encode_action(
        "complete", task_id, "n1", notifications.due_token(_task(hass, task_id))
    )
    hass.bus.async_fire(
        "mobile_app_notification_action",
        {"action": action},
        context=Context(user_id=hass_admin_user.id),
    )
    await hass.async_block_till_done()
    assert _task(hass, task_id)["completions"][0]["who"] == "person.ana"
