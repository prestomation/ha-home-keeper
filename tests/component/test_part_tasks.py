"""What people set on the tasks that Home Keeper makes from an appliance part (#561)."""

from __future__ import annotations

import copy
from typing import Any

import pytest
from homeassistant.auth.models import User
from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import HomeAssistantError, Unauthorized
from homeassistant.setup import async_setup_component

from custom_components.home_keeper.const import DOMAIN
from custom_components.home_keeper.reconcile import part_role, part_source

from .conftest import coordinator

ANA, BEN = "person.ana", "person.ben"
MEMBERS = [ANA, BEN]
SET = {
    "assignee": ANA,
    "rotation": {"mode": "round_robin", "members": MEMBERS},
    "labels": ["plumbing"],
    "notes": "Shut off the water first.",
}


@pytest.fixture
def hk_store() -> dict[str, Any]:
    return {"tasks": {}, "assets": {}}


@pytest.fixture
def hk_options() -> dict[str, Any]:
    def profile(name: str, filt: dict[str, Any]) -> dict[str, Any]:
        return {"id": name, "name": name, "filter": {"status": "all", **filt}}

    return {
        "profiles": [
            profile("ana", {"assignees": [ANA]}),
            profile("plumbing", {"labels": ["plumbing"]}),
        ]
    }


@pytest.fixture(autouse=True)
async def people(hass: HomeAssistant) -> None:
    names = [{"id": n.lower(), "name": n} for n in ("Ana", "Ben")]
    assert await async_setup_component(hass, "person", {"person": names})


async def _call(hass: HomeAssistant, service: str, data: dict, **kwargs: Any) -> Any:
    reply = await hass.services.async_call(
        DOMAIN, service, data, blocking=True, **kwargs
    )
    await hass.async_block_till_done()
    return reply


def _part(**extra: Any) -> dict[str, Any]:
    return {
        "name": "Anode rod",
        "type": "wear",
        "replace_interval": 12,
        "replace_unit": "months",
        **extra,
    }


COUNTED = {"replace_interval": 3, "replace_unit": "uses"}


async def _heater(hass: HomeAssistant, **part: Any) -> str:
    await _call(hass, "add_asset", {"name": "Heater", "parts": [_part(**part)]})
    (asset_id,) = coordinator(hass).store.get_assets()
    return asset_id


def _part_tasks(hass: HomeAssistant) -> dict[str, dict[str, Any]]:
    """The part tasks by role."""
    tasks = coordinator(hass).store.get_tasks().values()
    return {part_role(t): t for t in tasks if part_source(t)}


def _kept(task: dict[str, Any]) -> dict[str, Any]:
    rotation = {k: v for k, v in task["rotation"].items() if k != "since"}
    fields = {key: task[key] for key in ("assignee", "labels", "notes")}
    return {**fields, "rotation": rotation}


async def _set(hass: HomeAssistant, task: dict[str, Any], **kwargs: Any) -> None:
    await _call(hass, "update_task", {"task_id": task["id"], **SET}, **kwargs)


async def _edit_part(hass: HomeAssistant, asset_id: str, **changes: Any) -> None:
    part = coordinator(hass).store.get_assets()[asset_id]["parts"][0]
    data = {"asset_id": asset_id, "parts": [{**_part(**changes), "id": part["id"]}]}
    await _call(hass, "update_asset", data)


async def test_the_reconciler_keeps_what_people_set(hass: HomeAssistant, hk) -> None:
    asset_id = await _heater(hass)
    task = _part_tasks(hass)["replace"]
    await _set(hass, task)

    def check(name: str, recurrence: str) -> None:
        now = _part_tasks(hass)["replace"]
        assert now["id"] == task["id"]
        assert (now["name"], now["recurrence_type"]) == (name, recurrence)
        assert _kept(now) == SET

    await _call(hass, "update_asset", {"asset_id": asset_id, "name": "Boiler"})
    check("Replace Anode rod (Boiler)", "floating")
    await _edit_part(hass, asset_id, name="Rod", replace_interval=6)
    check("Replace Rod (Boiler)", "floating")
    assert _part_tasks(hass)["replace"]["interval"] == 6
    await _edit_part(hass, asset_id, name="Rod", **COUNTED)
    check("Replace Rod (Boiler)", "triggered")
    await _edit_part(hass, asset_id, name="Rod")
    check("Replace Rod (Boiler)", "floating")
    await _call(hass, "archive_asset", {"asset_id": asset_id})
    await _call(hass, "restore_asset", {"asset_id": asset_id})
    check("Replace Rod (Boiler)", "floating")
    assert await hass.config_entries.async_reload(hk.entry_id)
    await hass.async_block_till_done()
    check("Replace Rod (Boiler)", "floating")


async def test_done_passes_a_replacement_task_on(hass: HomeAssistant, hk) -> None:
    await _heater(hass)
    task = _part_tasks(hass)["replace"]
    await _set(hass, task)
    await _call(hass, "complete_task", {"task_id": task["id"]})
    assert _part_tasks(hass)["replace"]["assignee"] == BEN


async def test_each_use_passes_the_use_task_on(hass: HomeAssistant, hk) -> None:
    await _heater(hass, **COUNTED)
    tasks = _part_tasks(hass)
    for task in tasks.values():
        await _set(hass, task)
    use, replace = tasks["use"]["id"], tasks["replace"]["id"]
    seen = []
    for _ in range(3):
        await _call(hass, "complete_task", {"task_id": use})
        now = _part_tasks(hass)
        seen.append((now["use"]["assignee"], now["replace"]["assignee"]))
    # A use does not pass on the replacement, also when it makes the replacement due.
    assert seen == [(BEN, ANA), (ANA, ANA), (BEN, ANA)]
    assert _part_tasks(hass)["replace"]["next_due"] is not None
    await _call(hass, "complete_task", {"task_id": replace})
    now = _part_tasks(hass)
    assert (now["use"]["assignee"], now["replace"]["assignee"]) == (BEN, BEN)


async def test_a_user_who_is_not_an_admin_can_assign_a_part_task(
    hass: HomeAssistant, hk, hass_read_only_user: User
) -> None:
    asset_id = await _heater(hass)
    context = Context(user_id=hass_read_only_user.id)
    await _set(hass, _part_tasks(hass)["replace"], context=context)
    assert _kept(_part_tasks(hass)["replace"]) == SET
    with pytest.raises(Unauthorized):
        data = {"asset_id": asset_id, "name": "Boiler"}
        await _call(hass, "update_asset", data, context=context)


@pytest.mark.parametrize(
    ("updates", "names"),
    [
        ({"interval": 3}, "sets interval"),
        ({"interval": 3, "unit": "days"}, "sets interval, unit"),
        ({"name": "Mine"}, "sets its name"),
        ({"tag_id": "t"}, "sets its NFC/RFID tag"),
    ],
)
async def test_a_change_to_a_field_of_the_part_is_refused(
    hass: HomeAssistant, hk, updates: dict[str, Any], names: str
) -> None:
    await _heater(hass)
    task = copy.deepcopy(_part_tasks(hass)["replace"])
    with pytest.raises(HomeAssistantError, match=names):
        data = {"task_id": task["id"], "labels": ["a"], **updates}
        await _call(hass, "update_task", data)
    assert _part_tasks(hass)["replace"] == task


async def test_an_import_keeps_what_people_set(hass: HomeAssistant, hk) -> None:
    asset_id = await _heater(hass, **COUNTED)
    tasks = _part_tasks(hass)
    await _set(hass, tasks["replace"])
    use = {"task_id": tasks["use"]["id"], "assignee": BEN}
    await _call(hass, "update_task", use)
    since = _part_tasks(hass)["replace"]["rotation"]["since"]
    exported = await _call(hass, "export_data", {}, return_response=True)
    document = exported["document"]

    events: list[dict[str, Any]] = []
    hass.bus.async_listen(
        "home_keeper_task_updated", lambda event: events.append(dict(event.data))
    )

    async def import_it() -> None:
        data = {"document": document}
        reply = await _call(hass, "import_data", data, return_response=True)
        assert reply["ok"], reply
        now = _part_tasks(hass)
        assert _kept(now["replace"]) == SET
        assert now["replace"]["rotation"]["since"] == since
        assert (now["use"]["assignee"], now["use"]["rotation"]) == (BEN, None)

    # The same install: nothing changes.
    await import_it()
    assert events == []
    # An install that lost what people set: 1 event for each task.
    for task in _part_tasks(hass).values():
        empty = {"assignee": None, "rotation": None, "labels": [], "notes": ""}
        await _call(hass, "update_task", {"task_id": task["id"], **empty})
    events.clear()
    await import_it()
    assert sorted(sorted(e["changed_fields"]) for e in events) == [
        ["assignee"],
        ["assignee", "labels", "notes", "rotation"],
    ]
    # An install with no appliance.
    await _call(hass, "delete_asset", {"asset_id": asset_id})
    assert _part_tasks(hass) == {}
    await import_it()


async def test_profiles_find_a_part_task(hass: HomeAssistant, hk) -> None:
    await _heater(hass)
    await _set(hass, _part_tasks(hass)["replace"])
    hass.services.async_register("notify", "mobile_app_ana", lambda call: None)
    for profile in ("ana", "plumbing"):
        data = {"profile": profile, "target": ["mobile_app_ana"]}
        reply = await _call(hass, "notify", data, return_response=True)
        assert reply["matched"] == 1, profile
