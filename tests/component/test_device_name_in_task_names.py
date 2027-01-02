"""An unnamed appliance takes the name of its device in its task names."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from pytest_homeassistant.common import MockConfigEntry, async_capture_events

from custom_components.home_keeper import reconcile

from .conftest import coordinator

SHOPPING = "todo.shopping_list"


@pytest.fixture
def hk_store() -> dict[str, Any]:
    return {"tasks": {}, "assets": {}}


@pytest.fixture(autouse=True)
async def shopping_list(
    hass: HomeAssistant, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The list of the household. It exists before Home Keeper sets up.

    The config folder of the harness does not exist, and an add that Home Assistant
    cannot save is a failed add for the sync. So this test has its own folder.
    """
    monkeypatch.setattr(hass.config, "config_dir", str(tmp_path))
    hass.http = MagicMock()
    hass.config.components.add("http")
    MockConfigEntry(domain="shopping_list").add_to_hass(hass)
    assert await async_setup_component(hass, "shopping_list", {})
    await hass.async_block_till_done()


@pytest.fixture
def device(hass: HomeAssistant) -> dr.DeviceEntry:
    other = MockConfigEntry(domain="coffee")
    other.add_to_hass(hass)
    return dr.async_get(hass).async_get_or_create(
        config_entry_id=other.entry_id,
        identifiers={("coffee", "1")},
        name="Linea Mini",
    )


async def _call(hass: HomeAssistant, service: str, **data: Any) -> None:
    await hass.services.async_call("home_keeper", service, data, blocking=True)
    await hass.async_block_till_done()


async def _add_appliance(
    hass: HomeAssistant, device_id: str, unit: str = "uses", **extra: Any
) -> None:
    await _call(
        hass,
        "add_asset",
        kind="existing",
        device_id=device_id,
        parts=[
            {
                "name": "Descaler",
                "type": "wear",
                "replace_interval": 20,
                "replace_unit": unit,
            }
        ],
        **extra,
    )


def _names(hass: HomeAssistant) -> set[str]:
    return {task["name"] for task in coordinator(hass).store.get_tasks().values()}


def _ids(hass: HomeAssistant) -> set[str]:
    return set(coordinator(hass).store.get_tasks())


async def test_the_device_names_the_tasks_and_a_rename_follows(
    hass: HomeAssistant, hk, device: dr.DeviceEntry
) -> None:
    await _add_appliance(hass, device.id)
    assert _names(hass) == {"Replace Descaler (Linea Mini)", "Use Linea Mini"}
    ids = _ids(hass)
    registry = er.async_get(hass)
    entities = {e.entity_id: e.unique_id for e in registry.entities.values()}

    devices = dr.async_get(hass)
    devices.async_update_device(device.id, name_by_user="Espresso")
    await hass.async_block_till_done()
    assert _names(hass) == {"Replace Descaler (Espresso)", "Use Espresso"}
    # The integration gives the device a new name. The name of the user stays first.
    devices.async_update_device(device.id, name="Linea Mini 2")
    await hass.async_block_till_done()
    assert _names(hass) == {"Replace Descaler (Espresso)", "Use Espresso"}
    devices.async_update_device(device.id, name_by_user=None)
    await hass.async_block_till_done()
    assert _names(hass) == {"Replace Descaler (Linea Mini 2)", "Use Linea Mini 2"}

    assert _ids(hass) == ids
    assert {e.entity_id: e.unique_id for e in registry.entities.values()} == entities


async def test_the_name_of_the_appliance_is_first(
    hass: HomeAssistant, hk, device: dr.DeviceEntry
) -> None:
    await _add_appliance(hass, device.id, name="Coffee machine")
    dr.async_get(hass).async_update_device(device.id, name_by_user="Espresso")
    await hass.async_block_till_done()
    assert _names(hass) == {"Replace Descaler (Coffee machine)", "Use Coffee machine"}


async def test_an_unrelated_change_writes_nothing(
    hass: HomeAssistant, hk, device: dr.DeviceEntry, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _add_appliance(hass, device.id)
    other = dr.async_get(hass).async_get_or_create(
        config_entry_id=device.config_entry_id,
        identifiers={("coffee", "2")},
        name="Grinder",
    )
    passes = MagicMock()
    store = coordinator(hass).store
    monkeypatch.setattr(store, "reconcile_part_tasks", passes)
    devices = dr.async_get(hass)
    devices.async_update_device(device.id, sw_version="2")
    devices.async_update_device(other.id, name_by_user="Mill")
    await hass.async_block_till_done()
    passes.assert_not_called()


async def test_present_tasks_get_the_new_name_at_setup(
    hass: HomeAssistant, hk, device: dr.DeviceEntry
) -> None:
    """A task that has the old fallback name keeps its id and gets the device name."""
    await _add_appliance(hass, device.id)
    ids = _ids(hass)
    for task in coordinator(hass).store.get_tasks().values():
        task["name"] = task["name"].replace("Linea Mini", "Appliance")
    entry = coordinator(hass).entry
    await coordinator(hass).store.reconcile_part_tasks()
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert _names(hass) == {"Replace Descaler (Linea Mini)", "Use Linea Mini"}
    assert _ids(hass) == ids


async def _sync_the_list(hass: HomeAssistant) -> None:
    """Put all tasks on the shopping list."""
    await _call(
        hass,
        "set_options",
        profiles=[
            {
                "name": "All",
                "filter": {"status": "all"},
                "sync": {"entity_id": SHOPPING},
            }
        ],
    )


async def _items(hass: HomeAssistant) -> list[tuple[str, str]]:
    """The ``(uid, text)`` of each item on the shopping list."""
    reply = await hass.services.async_call(
        "todo",
        "get_items",
        {"entity_id": SHOPPING},
        blocking=True,
        return_response=True,
    )
    return [(i["uid"], i["summary"]) for i in reply[SHOPPING]["items"]]


async def test_a_synced_list_renames_the_item(
    hass: HomeAssistant, hk, device: dr.DeviceEntry
) -> None:
    await _add_appliance(hass, device.id, unit="days")
    await _sync_the_list(hass)
    before = await _items(hass)
    assert before
    assert all("Linea Mini" in name for _uid, name in before)
    dr.async_get(hass).async_update_device(device.id, name_by_user="Espresso")
    await hass.async_block_till_done()
    assert await _items(hass) == [
        (uid, name.replace("Linea Mini", "Espresso")) for uid, name in before
    ]


async def test_the_upgrade_renames_the_item(
    hass: HomeAssistant, hk, device: dr.DeviceEntry, monkeypatch
) -> None:
    """An older version wrote the item. The upgrade adds no second one."""
    with monkeypatch.context() as older:
        older.setattr(reconcile, "appliance_name", lambda asset, _names: "")
        await _add_appliance(hass, device.id, unit="days")
        await _sync_the_list(hass)
        before = await _items(hass)
    assert [name for _uid, name in before] == ["Replace Descaler (Appliance)"]
    assert await hass.config_entries.async_reload(coordinator(hass).entry.entry_id)
    await hass.async_block_till_done()
    assert await _items(hass) == [(before[0][0], "Replace Descaler (Linea Mini)")]


OLD_NAME = "Replace Descaler (Appliance)"


async def test_a_call_with_the_old_name_finds_the_task(
    hass: HomeAssistant, hk, device: dr.DeviceEntry
) -> None:
    """An automation from before 0.41.0 continues to work, also after a rename."""
    await _add_appliance(hass, device.id, unit="days")
    [task_id] = _ids(hass)
    dr.async_get(hass).async_update_device(device.id, name_by_user="Espresso")
    await hass.async_block_till_done()
    await _call(hass, "complete_task", task_id=OLD_NAME)
    task = coordinator(hass).store.get_tasks()[task_id]
    assert task["name"] == "Replace Descaler (Espresso)"
    assert len(task["completions"]) == 1


async def test_a_task_that_has_the_old_name_now_is_first(
    hass: HomeAssistant, hk, device: dr.DeviceEntry
) -> None:
    await _add_appliance(hass, device.id, unit="days")
    [made] = _ids(hass)
    await _call(
        hass,
        "add_task",
        name=OLD_NAME,
        recurrence_type="floating",
        interval=1,
        unit="days",
    )
    await _call(hass, "complete_task", task_id=OLD_NAME)
    for task_id, task in coordinator(hass).store.get_tasks().items():
        assert len(task["completions"]) == (0 if task_id == made else 1)


async def test_an_old_name_of_2_tasks_is_refused(
    hass: HomeAssistant, hk, device: dr.DeviceEntry
) -> None:
    """As before 0.41.0: the call names no single task, so it changes none."""
    other = dr.async_get(hass).async_get_or_create(
        config_entry_id=device.config_entry_id,
        identifiers={("coffee", "2")},
        name="Office machine",
    )
    await _add_appliance(hass, device.id, unit="days")
    await _add_appliance(hass, other.id, unit="days")
    with pytest.raises(ServiceValidationError) as err:
        await _call(hass, "delete_task", task_id=OLD_NAME)
    assert err.value.translation_key == "task_ambiguous"
    assert len(_ids(hass)) == 2


async def test_the_old_name_is_not_for_an_appliance_with_a_name(
    hass: HomeAssistant, hk, device: dr.DeviceEntry
) -> None:
    await _add_appliance(hass, device.id, unit="days", name="Coffee machine")
    with pytest.raises(ServiceValidationError) as err:
        await _call(hass, "complete_task", task_id=OLD_NAME)
    assert err.value.translation_key == "task_not_found"


@pytest.mark.allowed_log(
    r"references (missing device|unknown device_id)",
    reason="the test removes the device",
)
async def test_a_missing_device_keeps_its_name_until_it_comes_back(
    hass: HomeAssistant, hk, device: dr.DeviceEntry
) -> None:
    await _add_appliance(hass, device.id, unit="days")
    await _sync_the_list(hass)
    items = await _items(hass)
    devices = dr.async_get(hass)
    devices.async_remove_device(device.id)
    await hass.async_block_till_done()
    assert await hass.config_entries.async_reload(coordinator(hass).entry.entry_id)
    await hass.async_block_till_done()
    assert _names(hass) == {"Replace Descaler (Linea Mini)"}
    assert await _items(hass) == items
    for name in ("Linea Mini", "Linea Micra"):
        back = devices.async_get_or_create(
            config_entry_id=device.config_entry_id,
            identifiers={("coffee", "1")},
            name=name,
        )
        await hass.async_block_till_done()
        assert back.id == device.id
        assert _names(hass) == {f"Replace Descaler ({name})"}
        # The entities are on the device again at once, also with the same name.
        registry = er.async_get(hass)
        entities = er.async_entries_for_device(registry, device.id)
        assert len([e for e in entities if hass.states.get(e.entity_id)]) == 3


async def test_the_integration_renames_a_device_that_the_user_did_not(
    hass: HomeAssistant, hk, device: dr.DeviceEntry
) -> None:
    await _add_appliance(hass, device.id, unit="days")
    dr.async_get(hass).async_update_device(device.id, name="Linea Micra")
    await hass.async_block_till_done()
    assert _names(hass) == {"Replace Descaler (Linea Micra)"}


async def test_the_old_name_finds_a_disabled_task(
    hass: HomeAssistant, hk, device: dr.DeviceEntry
) -> None:
    await _add_appliance(hass, device.id, unit="days")
    [task_id] = _ids(hass)
    await _call(hass, "update_task", task_id=task_id, enabled=False)
    await _call(hass, "update_task", task_id=OLD_NAME, enabled=True)
    assert coordinator(hass).store.get_tasks()[task_id]["enabled"] is True


async def test_the_old_name_counts_an_appliance_on_a_device_with_no_name(
    hass: HomeAssistant, hk, device: dr.DeviceEntry
) -> None:
    """Its task has the old name now. The call was ambiguous before, and it still is."""
    nameless = dr.async_get(hass).async_get_or_create(
        config_entry_id=device.config_entry_id, identifiers={("coffee", "2")}
    )
    dr.async_get(hass).async_update_device(nameless.id, name=None)
    await _add_appliance(hass, device.id, unit="days")
    await _add_appliance(hass, nameless.id, unit="days")
    assert _names(hass) == {"Replace Descaler (Linea Mini)", OLD_NAME}
    with pytest.raises(ServiceValidationError) as err:
        await _call(hass, "complete_task", task_id=OLD_NAME)
    assert err.value.translation_key == "task_ambiguous"


async def test_the_name_appliance_gives_the_old_text_back(
    hass: HomeAssistant, hk, device: dr.DeviceEntry
) -> None:
    """The CHANGELOG and the guide tell the user to do this."""
    await _add_appliance(hass, device.id, unit="days")
    [asset_id] = coordinator(hass).store.get_assets()
    await _call(hass, "update_asset", asset_id=asset_id, name="Appliance")
    assert _names(hass) == {OLD_NAME}
    device_after = dr.async_get(hass).async_get(device.id)
    assert device_after is not None
    assert (device_after.name, device_after.name_by_user) == ("Linea Mini", None)


async def test_the_device_page_does_not_repeat_the_device(
    hass: HomeAssistant, hk, device: dr.DeviceEntry
) -> None:
    await _add_appliance(hass, device.id, unit="days")

    def shown() -> set[str]:
        registry = er.async_get(hass)
        return {
            state.name
            for e in er.async_entries_for_device(registry, device.id)
            if (state := hass.states.get(e.entity_id)) is not None
        }

    assert shown() == {
        "Linea Mini Replace Descaler: Mark done",
        "Linea Mini Replace Descaler: Next due",
        "Linea Mini Replace Descaler: Overdue",
    }
    dr.async_get(hass).async_update_device(device.id, name_by_user="Espresso")
    await hass.async_block_till_done()
    assert {name.split(":")[0] for name in shown()} == {"Espresso Replace Descaler"}


async def test_the_stored_device_name_is_not_in_the_update_event(
    hass: HomeAssistant, hk, device: dr.DeviceEntry
) -> None:
    await _add_appliance(hass, device.id, unit="days")
    [asset] = coordinator(hass).store.list_assets()
    assert asset["device_name"] == "Linea Mini"
    seen = async_capture_events(hass, "home_keeper_asset_updated")
    await _call(hass, "update_asset", asset_id=asset["id"], name="Coffee machine")
    assert [event.data["changed_fields"] for event in seen] == [["name"]]
    [asset] = coordinator(hass).store.list_assets()
    assert asset["device_name"] is None


@pytest.mark.allowed_log(
    r"references (missing device|unknown device_id)",
    reason="the test removes the device",
)
async def test_the_device_name_is_saved_when_no_task_changes(
    hass: HomeAssistant, hk, device: dr.DeviceEntry
) -> None:
    await _call(hass, "add_asset", kind="existing", device_id=device.id)
    store = coordinator(hass).store
    assert store.get_tasks() == {}
    # Only the saved file has the name for the new setup, because the device is gone.
    dr.async_get(hass).async_remove_device(device.id)
    await hass.async_block_till_done()
    assert await hass.config_entries.async_reload(coordinator(hass).entry.entry_id)
    await hass.async_block_till_done()
    assert coordinator(hass).store is not store
    [asset] = coordinator(hass).store.list_assets()
    assert asset["device_name"] == "Linea Mini"
