"""A data change adds, removes or makes again entities, with no config entry reload.

Before, each change of the entity set reloaded the entry, so every Home Keeper
entity went ``unavailable`` and back, and the call held the event loop for 1 long
step. These tests pin the new behavior on each path that used to reload.
"""

from __future__ import annotations

from typing import Any

import pytest
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.home_keeper.const import DOMAIN, EVENT_REGISTER_COMPANIONS
from custom_components.home_keeper.entity import DynamicEntities, EntityFamily

from .conftest import coordinator

KINDS = {"button": "done", "sensor": "next_due", "binary_sensor": "overdue"}


def _task_entities(hass: HomeAssistant, task_id: str) -> dict[str, str | None]:
    reg = er.async_get(hass)
    return {
        domain: reg.async_get_entity_id(domain, DOMAIN, f"{DOMAIN}_{task_id}_{kind}")
        for domain, kind in KINDS.items()
    }


async def _call(hass: HomeAssistant, service: str, data: dict[str, Any]) -> Any:
    return await hass.services.async_call(
        DOMAIN, service, data, blocking=True, return_response=service == "add_task"
    )


class Watch:
    """Records each entity that goes unavailable, and each setup of the entry."""

    def __init__(self, hass: HomeAssistant, entry: MockConfigEntry) -> None:
        self.unavailable: list[str] = []
        self.setups = 0
        self._entry = entry

        @callback
        def changed(event: Event) -> None:
            new = event.data.get("new_state")
            if new is not None and new.state == STATE_UNAVAILABLE:
                self.unavailable.append(event.data["entity_id"])

        hass.bus.async_listen("state_changed", changed)
        self._first = coordinator(hass)

    def reloaded(self, hass: HomeAssistant) -> bool:
        """A reload makes a new coordinator."""
        return coordinator(hass) is not self._first


def _own_device(hass: HomeAssistant, task_id: str) -> dr.DeviceEntry | None:
    """The device that Home Keeper made for *task_id*, or None."""
    entry = coordinator(hass).entry
    return dr.async_get(hass).async_get_device_by_identifier(
        (DOMAIN, task_id), entry.entry_id
    )


def _appliance(hass: HomeAssistant) -> dict[str, Any]:
    return coordinator(hass).store.list_assets()[0]


async def _device_task(hass: HomeAssistant, name: str = "Descale") -> str:
    response = await _call(
        hass,
        "add_task",
        {
            "name": name,
            "interval": 1,
            "unit": "months",
            "device_id": _appliance(hass)["device_id"],
        },
    )
    return str(response["task_id"])


async def test_add_task_adds_its_entities_with_no_reload(hass: HomeAssistant, hk):
    watch = Watch(hass, hk)
    task_id = await _device_task(hass)
    # The call answers once the entities are in place.
    entities = _task_entities(hass, task_id)
    assert all(entities.values()), entities
    assert all(hass.states.get(eid) is not None for eid in entities.values())
    await hass.async_block_till_done()
    assert not watch.reloaded(hass)
    assert watch.unavailable == []


async def test_delete_task_removes_its_entities(hass: HomeAssistant, hk):
    task_id = await _device_task(hass)
    before = _task_entities(hass, task_id)
    watch = Watch(hass, hk)
    await _call(hass, "delete_task", {"task_id": task_id})
    assert _task_entities(hass, task_id) == dict.fromkeys(KINDS)
    assert all(hass.states.get(str(eid)) is None for eid in before.values())
    await hass.async_block_till_done()
    assert not watch.reloaded(hass)
    assert watch.unavailable == []


async def test_a_rename_keeps_the_entity_id_and_shows_the_new_name(
    hass: HomeAssistant, hk
):
    task_id = await _device_task(hass, "Descale")
    before = _task_entities(hass, task_id)
    await _call(hass, "update_task", {"task_id": task_id, "name": "Clean the filter"})
    assert _task_entities(hass, task_id) == before
    state = hass.states.get(str(before["button"]))
    assert state is not None
    assert "Clean the filter" in state.attributes["friendly_name"]


async def test_disable_and_enable_remove_and_add_the_entities(hass: HomeAssistant, hk):
    task_id = await _device_task(hass)
    await _call(hass, "update_task", {"task_id": task_id, "enabled": False})
    assert _task_entities(hass, task_id) == dict.fromkeys(KINDS)
    await _call(hass, "update_task", {"task_id": task_id, "enabled": True})
    assert all(_task_entities(hass, task_id).values())


@pytest.mark.allowed_log(
    "references unknown device_id",
    reason="a task on a device that is in no registry warns once, on purpose",
)
async def test_a_self_owned_task_device_goes_with_its_task(hass: HomeAssistant, hk):
    """A task whose device is in no registry gets a device of its own.

    When the task goes, the prune of the entity pass removes that device, as the
    prune at setup did after a reload.
    """
    response = await _call(
        hass,
        "add_task",
        {"name": "Descale", "interval": 1, "unit": "months", "device_id": "gone"},
    )
    task_id = str(response["task_id"])
    assert all(_task_entities(hass, task_id).values())
    own = _own_device(hass, task_id)
    assert own is not None
    await _call(hass, "delete_task", {"task_id": task_id})
    assert _task_entities(hass, task_id) == dict.fromkeys(KINDS)
    assert _own_device(hass, task_id) is None


async def test_a_task_change_does_not_ping_the_companions(hass: HomeAssistant, hk):
    """Setup asks the companions to register again. A task change no longer does.

    A reload used to run setup, so each change of the entity set sent the ping. The
    registry of companions lives through a reload, so the ping is setup work only.
    """
    pings: list[Event] = []
    hass.bus.async_listen(EVENT_REGISTER_COMPANIONS, pings.append)
    await _call(hass, "delete_task", {"task_id": await _device_task(hass)})
    await hass.async_block_till_done()
    assert pings == []


async def test_a_new_part_with_stock_gets_its_number(hass: HomeAssistant, hk):
    asset = _appliance(hass)
    part = asset["parts"][0]
    reg = er.async_get(hass)
    uid = f"{DOMAIN}_asset_{asset['id']}_part_{part['id']}_stock"
    assert reg.async_get_entity_id("number", DOMAIN, uid) is None
    await _call(
        hass,
        "adjust_part_stock",
        {"asset_id": asset["id"], "part_id": part["id"], "delta": 2},
    )
    entity_id = reg.async_get_entity_id("number", DOMAIN, uid)
    assert entity_id is not None
    state = hass.states.get(entity_id)
    assert state is not None and float(state.state) == 2


async def test_a_tracked_date_gets_a_sensor_and_loses_it(hass: HomeAssistant, hk):
    asset = _appliance(hass)
    meta = {
        "label": "Warranty ends",
        "type": "date",
        "value": "2030-01-01",
        "track": True,
    }
    await _call(hass, "update_asset", {"asset_id": asset["id"], "metadata": [meta]})
    stored = coordinator(hass).store.get_asset(asset["id"]) or {}
    meta_id = stored["metadata"][0]["id"]
    reg = er.async_get(hass)
    uid = f"{DOMAIN}_asset_{asset['id']}_meta_{meta_id}"
    entity_id = reg.async_get_entity_id("sensor", DOMAIN, uid)
    assert entity_id is not None
    assert hass.states.get(entity_id) is not None
    await _call(hass, "update_asset", {"asset_id": asset["id"], "metadata": []})
    assert reg.async_get_entity_id("sensor", DOMAIN, uid) is None


async def test_a_build_that_raises_leaves_the_entities_as_they_were(
    hass: HomeAssistant, hk
) -> None:
    """A pass builds its new entities before it removes any.

    The removals await, and the data can change in between, so a build from the
    data that the pass read must come first. A build that raises then removes
    nothing, and the tracker still knows each entity.
    """

    class Old:
        hass = None
        entity_id = None

    def build(uid: str) -> Any:
        raise RuntimeError(f"no data for {uid}")

    family = EntityFamily(
        owns=lambda uid: uid.startswith("probe_"),
        desired=lambda: {"probe_1": "new signature"},
        build=build,
    )
    tracker = DynamicEntities(hass, hk, coordinator(hass), "sensor", [family])
    old = Old()
    tracker._live["probe_1"] = ("old signature", old)
    with pytest.raises(RuntimeError):
        await tracker._async_pass()
    assert tracker._live == {"probe_1": ("old signature", old)}
