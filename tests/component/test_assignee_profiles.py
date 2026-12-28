"""A profile that selects the tasks of a person, in each place that reads it (#561)."""

from __future__ import annotations

from typing import Any

import pytest
from homeassistant.components.todo.const import DATA_COMPONENT
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component

from custom_components.home_keeper import notifications
from custom_components.home_keeper.const import DOMAIN
from custom_components.home_keeper.sensor import _profile_count_uid

from .conftest import coordinator
from .test_todo_sync_burst import FamilyList

ANA, BEN = "person.ana", "person.ben"


class AnaList(FamilyList):
    entity_id = "todo.ana"
    _attr_name = "Ana"


class BenList(FamilyList):
    entity_id = "todo.ben"
    _attr_name = "Ben"


def _profile(name: str, filt: dict[str, Any], todo: str = "") -> dict[str, Any]:
    return {
        "id": name.lower(),
        "name": name,
        "filter": {"status": "all", **filt},
        "sync": {"entity_id": todo, "two_way": True, "vanish_as_completed": True},
    }


@pytest.fixture
def hk_store() -> dict[str, Any]:
    return {"tasks": {}, "assets": {}}


@pytest.fixture
def hk_options() -> dict[str, Any]:
    return {
        "profiles": [
            _profile("Ana", {"assignees": [ANA]}, "todo.ana"),
            _profile("Ben", {"assignees": [BEN]}, "todo.ben"),
            _profile("Nobody", {"exclude_assignees": [ANA, BEN]}),
        ],
        "notifications": [
            {
                "id": "walk",
                "name": "Walk",
                "profile_id": "ana",
                "targets": ["mobile_app_ana"],
                "actions": ["complete"],
                "style": "walk",
            }
        ],
    }


@pytest.fixture
async def people(hass: HomeAssistant) -> None:
    names = [{"id": n.lower(), "name": n} for n in ("Ana", "Ben")]
    assert await async_setup_component(hass, "person", {"person": names})


@pytest.fixture
async def lists(hass: HomeAssistant, people: None) -> tuple[AnaList, BenList]:
    hass.config.components.add("http")
    assert await async_setup_component(hass, "todo", {})
    both = AnaList(), BenList()
    await hass.data[DATA_COMPONENT].async_add_entities(both)
    return both


async def _call(hass: HomeAssistant, service: str, data: dict, **kwargs: Any) -> Any:
    reply = await hass.services.async_call(
        DOMAIN, service, data, blocking=True, **kwargs
    )
    await hass.async_block_till_done()
    return reply


async def _add(hass: HomeAssistant, name: str = "Bins", **extra: Any) -> str:
    data = {"name": name, "interval": 1, "unit": "weeks", **extra}
    return (await _call(hass, "add_task", data, return_response=True))["task_id"]


def _task(hass: HomeAssistant, task_id: str) -> dict:
    return coordinator(hass).store.get_tasks()[task_id]


async def _totals(hass: HomeAssistant) -> dict[str, int]:
    """The ``total`` of the count sensor of each profile."""
    await coordinator(hass).async_refresh()
    await hass.async_block_till_done()
    return {
        name: hass.states.get(entity_id).attributes["total"]
        for name in ("ana", "ben", "nobody")
        if (
            entity_id := er.async_get(hass).async_get_entity_id(
                "sensor", DOMAIN, _profile_count_uid(name)
            )
        )
    }


async def test_a_completion_moves_the_task_to_the_next_list(
    hass: HomeAssistant, lists: tuple[AnaList, BenList], hk
) -> None:
    ana, ben = lists
    task_id = await _add(hass, rotation={"members": [ANA, BEN]})
    assert (len(ana.open_uids()), len(ben.open_uids())) == (1, 0)

    await _call(hass, "complete_task", {"task_id": task_id})
    assert (len(ana.open_uids()), len(ben.open_uids())) == (0, 1)
    # The line that left the list of Ana is not a completion by Ana.
    assert len(_task(hass, task_id)["completions"]) == 1

    # A tick on the list of Ben passes the task on too.
    ben.tick(ben.open_uids()[0])
    await hass.async_block_till_done()
    assert (len(ana.open_uids()), len(ben.open_uids())) == (1, 0)
    assert len(_task(hass, task_id)["completions"]) == 2


async def test_a_pick_by_hand_moves_the_task_to_the_other_list(
    hass: HomeAssistant, lists: tuple[AnaList, BenList], hk
) -> None:
    ana, ben = lists
    task_id = await _add(hass, assignee=ANA)
    await _call(hass, "update_task", {"task_id": task_id, "assignee": BEN})
    assert (len(ana.open_uids()), len(ben.open_uids())) == (0, 1)
    assert _task(hass, task_id)["completions"] == []


async def test_a_renamed_person_keeps_the_profile_and_the_line(
    hass: HomeAssistant, lists: tuple[AnaList, BenList], hk
) -> None:
    ana, _ben = lists
    task_id = await _add(hass, assignee=ANA)
    before = ana.open_uids()

    er.async_get(hass).async_update_entity(ANA, new_entity_id="person.ana_maria")
    await hass.async_block_till_done()

    profiles = (await _call(hass, "list_profiles", {}, return_response=True))[
        "profiles"
    ]
    assert profiles[0]["filter"]["assignees"] == ["person.ana_maria"]
    assert profiles[2]["filter"]["exclude_assignees"] == ["person.ana_maria", BEN]
    assert _task(hass, task_id)["assignee"] == "person.ana_maria"
    # The same line: the task did not leave the list and come back.
    assert ana.open_uids() == before
    assert ana._made == 1
    assert _task(hass, task_id)["completions"] == []


async def test_the_count_sensors_follow_the_person(
    hass: HomeAssistant, lists: tuple[AnaList, BenList], hk
) -> None:
    task_id = await _add(hass, rotation={"members": [ANA, BEN]})
    await _add(hass, "Gutters")
    assert await _totals(hass) == {"ana": 1, "ben": 0, "nobody": 1}
    await _call(hass, "complete_task", {"task_id": task_id})
    assert await _totals(hass) == {"ana": 0, "ben": 1, "nobody": 1}


async def test_done_sends_the_next_task_of_the_same_person(
    hass: HomeAssistant, lists: tuple[AnaList, BenList], hk
) -> None:
    sent: list[dict[str, Any]] = []

    async def _notify(call: ServiceCall) -> None:
        sent.append(dict(call.data))

    hass.services.async_register("notify", "mobile_app_ana", _notify)
    both = {"rotation": {"members": [ANA, BEN]}}
    first = await _add(hass, "Bins", **both)
    await _add(hass, "Dishes", assignee=ANA)
    await _add(hass, "Gutters", assignee=BEN)
    await _add(hass, "Lawn")

    reply = await _call(hass, "notify", {"notification": "walk"}, return_response=True)
    assert reply["matched"] == 2
    assert "Bins" in str(sent[-1])

    hass.bus.async_fire(
        "mobile_app_notification_action",
        {
            "action": notifications.encode_action(
                "complete", first, "walk", notifications.due_token(_task(hass, first))
            )
        },
    )
    await hass.async_block_till_done()
    assert _task(hass, first)["assignee"] == BEN
    assert len(sent) == 2
    assert "Dishes" in str(sent[-1])

    # A call that names a profile and no saved notification reads the person too.
    data = {"profile": "Ben", "target": ["mobile_app_ana"]}
    reply = await _call(hass, "notify", data, return_response=True)
    assert reply["matched"] == 2
