"""An edit of the condition of a sensor task never records a completion.

Auto-clear completes a task when the reading goes back to normal. An edit of the limit,
the template, the entity or the mode can also make the condition false. Then the task
goes back to waiting: no completion, no stock change and no completion event.
"""

from __future__ import annotations

import asyncio
from typing import Any
from unittest.mock import patch

import pytest
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from custom_components.home_keeper import assets as asset_model
from custom_components.home_keeper.const import DOMAIN

from .conftest import coordinator

PROBE = "sensor.probe"
OTHER = "sensor.other"


def _limit(value: float, comparison: str = ">", **more: Any) -> dict[str, Any]:
    return {
        "entity_id": PROBE,
        "mode": "threshold",
        "comparison": comparison,
        "value": value,
        "clear_on_recover": True,
        **more,
    }


def _state(key: str, text: str, **more: Any) -> dict[str, Any]:
    """ "Is" with the key ``state``, and "is not" with the key ``not_state``."""
    return {
        "entity_id": PROBE,
        "mode": "state",
        key: text,
        "clear_on_recover": True,
        **more,
    }


def _template(limit: int) -> dict[str, Any]:
    return {
        "entity_id": PROBE,
        "mode": "template",
        "template": f"{{{{ state | float(0) > {limit} }}}}",
        "clear_on_recover": True,
    }


@pytest.fixture
def hk_store() -> dict[str, Any]:
    """1 appliance with a counted filter that is 1 above its reorder limit."""
    asset = asset_model.build_asset(
        {
            "name": "Boiler",
            "kind": "virtual",
            "parts": [
                {"name": "Filter", "type": "consumable", "stock": 2, "reorder_at": 1}
            ],
        },
        now=dt_util.now(),
    )
    return {"tasks": {}, "assets": {asset["id"]: asset}}


class _Home:
    """1 linked sensor task, and every Home Keeper event since the last reset."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self.events: list[str] = []
        self.task_id = ""

        @callback
        def record(event: Event) -> None:
            if event.event_type.startswith(DOMAIN):
                self.events.append(event.event_type.removeprefix(f"{DOMAIN}_"))

        hass.bus.async_listen("*", record)

    async def call(self, service: str, **data: Any) -> None:
        await self.hass.services.async_call(DOMAIN, service, data, blocking=True)

    async def tick(self) -> None:
        """Run the pass that the 5-minute clock runs."""
        await self.hass.async_block_till_done()
        await coordinator(self.hass).async_refresh()
        await self.hass.async_block_till_done()

    async def set(self, value: str, entity_id: str = PROBE) -> None:
        self.hass.states.async_set(entity_id, value)
        await self.tick()

    @property
    def task(self) -> dict[str, Any]:
        return coordinator(self.hass).store.get_tasks()[self.task_id]

    @property
    def part(self) -> dict[str, Any]:
        (asset,) = coordinator(self.hass).store.get_assets().values()
        return asset["parts"][0]

    async def link(self) -> None:
        (asset_id,) = coordinator(self.hass).store.get_assets()
        await self.call(
            "set_task_consumable",
            task_id=self.task_id,
            parts=[{"asset_id": asset_id, "part_id": self.part["id"]}],
        )

    async def due_task(self, sensor: dict[str, Any]) -> None:
        """Add a linked task on *sensor* and make it due with a reading of 35."""
        self.hass.states.async_set(PROBE, "5")
        self.hass.states.async_set(OTHER, "5")
        await self.call(
            "add_task", name="Clean", recurrence_type="sensor", sensor=sensor
        )
        (self.task_id,) = coordinator(self.hass).store.get_tasks()
        await self.link()
        await self.set("35")
        await self.check_due()

    async def check_due(self) -> None:
        await self.tick()
        assert self.task["next_due"] is not None
        assert "task_overdue" in self.events
        self.events.clear()

    async def edit(self, sensor: dict[str, Any]) -> None:
        await self.call("update_task", task_id=self.task_id, sensor=sensor)
        await self.tick()

    def check_waiting(self) -> None:
        """The task waits, with no trace of a completion."""
        assert self.task["next_due"] is None
        assert self.task["completions"] == []
        assert self.task["last_completed"] is None
        assert self.part["stock"] == 2
        assert self.events.count("task_overdue_resolved") == 1
        assert not {"task_completed", "part_low_stock"} & set(self.events)


@pytest.fixture
def home(hass: HomeAssistant, hk: Any) -> _Home:
    return _Home(hass)


@pytest.mark.parametrize(
    ("before", "after"),
    [
        (_limit(30), _limit(50)),
        (_limit(30), _limit(30, "<")),
        (_limit(30), _template(50)),
        (_limit(30), {**_limit(30), "entity_id": OTHER}),
        (_limit(30), {"entity_id": PROBE, "mode": "usage", "target": 100}),
        (
            _limit(30),
            {"entity_id": PROBE, "mode": "availability", "clear_on_recover": True},
        ),
        (_template(30), _template(50)),
        (_template(30), {**_limit(50)}),
        (
            {
                "entity_id": PROBE,
                "mode": "state",
                "state": "35",
                "clear_on_recover": True,
            },
            {
                "entity_id": PROBE,
                "mode": "state",
                "state": "40",
                "clear_on_recover": True,
            },
        ),
        (_state("state", "35"), _state("not_state", "35")),
        (_state("not_state", "5"), _state("state", "5")),
        (_state("not_state", "5"), _state("not_state", "35")),
        (_limit(30), _state("not_state", "35")),
        # No Auto-clear: the edit, not the reading, made the condition false.
        (
            {**_limit(30), "clear_on_recover": False},
            {**_limit(50), "clear_on_recover": False},
        ),
        (
            {"entity_id": PROBE, "mode": "usage", "target": 20, "baseline": 0},
            {"entity_id": PROBE, "mode": "usage", "target": 100, "baseline": 0},
        ),
    ],
)
async def test_an_edit_that_ends_the_condition_only_makes_the_task_wait(
    home: _Home, before: dict[str, Any], after: dict[str, Any]
) -> None:
    await home.due_task(before)
    await home.edit(after)
    home.check_waiting()


async def test_the_updated_event_says_that_the_task_is_not_due(home: _Home) -> None:
    """The event names ``next_due`` only when the edit ended the due date."""
    changed: list[list[str]] = []
    home.hass.bus.async_listen(
        f"{DOMAIN}_task_updated",
        callback(lambda event: changed.append(event.data["changed_fields"])),
    )
    await home.due_task(_limit(30))
    changed.clear()
    await home.edit(_limit(32))
    await home.edit(_limit(50))
    await home.edit(_limit(60))
    assert changed == [["sensor"], ["next_due", "sensor"], ["sensor"]]


async def test_the_task_still_works_after_the_edit(home: _Home) -> None:
    await home.due_task(_limit(30))
    await home.edit(_limit(50))
    await home.set("60")
    assert home.task["next_due"] is not None
    await home.set("20")
    assert home.task["next_due"] is None
    assert len(home.task["completions"]) == 1
    assert home.part["stock"] == 1


async def test_an_edit_that_keeps_the_condition_keeps_the_due_date(home: _Home) -> None:
    await home.due_task(_limit(30))
    due = home.task["next_due"]
    await home.edit(_limit(33))
    assert home.task["next_due"] == due
    assert "task_overdue_resolved" not in home.events


async def test_an_is_not_task_ignores_no_state_and_clears_at_the_known_one(
    home: _Home,
) -> None:
    home.hass.states.async_set(PROBE, "ready")
    await home.call(
        "add_task",
        name="Look at the printer",
        recurrence_type="sensor",
        sensor=_state("not_state", "ready"),
    )
    (home.task_id,) = coordinator(home.hass).store.get_tasks()
    for no_state in ("unavailable", "unknown"):
        await home.set(no_state)
        assert home.task["next_due"] is None
    home.hass.states.async_remove(PROBE)
    await home.tick()
    assert home.task["next_due"] is None
    await home.set("printing")
    assert home.task["next_due"] is not None
    await home.set("unavailable")
    assert home.task["next_due"] is not None
    await home.set("ready")
    assert home.task["next_due"] is None
    assert len(home.task["completions"]) == 1


async def test_an_edit_to_is_not_ends_a_hold(home: _Home) -> None:
    """The hold of "is" does not go on as the hold of "is not"."""
    hold = {"for_seconds": 600}
    await home.due_task(_limit(30))
    await home.call("complete_task", task_id=home.task_id)
    await home.edit(_state("state", "35", **hold))
    await home.edit(_state("not_state", "35", **hold))
    watcher = coordinator(home.hass).sensor_watcher
    assert home.task["next_due"] is None
    assert watcher._hold_timers == {}


async def test_an_edit_there_and_back_makes_the_task_due_again(home: _Home) -> None:
    await home.due_task(_limit(30))
    store = coordinator(home.hass).store
    # No pass runs between the 2 edits.
    await store.update_task(home.task_id, {"sensor": _limit(50)})
    await store.update_task(home.task_id, {"sensor": _limit(30)})
    await home.tick()
    assert home.task["next_due"] is not None
    assert home.task["completions"] == []


async def test_auto_clear_switched_on_after_the_reading_was_normal(home: _Home) -> None:
    await home.due_task({**_limit(30), "clear_on_recover": False})
    await home.set("20")
    assert home.task["next_due"] is not None
    await home.edit(_limit(30))
    home.check_waiting()


async def test_an_edit_keeps_a_due_task_that_the_user_must_complete(
    home: _Home,
) -> None:
    """With no Auto-clear, a reading that went back to normal does not end the work."""
    await home.due_task({**_limit(30), "clear_on_recover": False})
    await home.set("20")
    await home.edit({**_limit(50), "clear_on_recover": False})
    assert home.task["next_due"] is not None


async def test_an_edit_with_no_reading_waits_for_one(home: _Home) -> None:
    """The task stays due until a reading answers, and that answer is no completion."""
    await home.due_task(_limit(30))
    await home.set("unavailable")
    await home.edit(_limit(50))
    assert home.task["next_due"] is not None
    assert home.events == ["task_updated"]
    await home.set("35")
    home.check_waiting()
    await home.set("60")
    assert home.task["next_due"] is not None
    await home.set("35")
    assert len(home.task["completions"]) == 1


async def test_a_true_reading_after_an_undecided_edit_keeps_auto_clear(
    home: _Home,
) -> None:
    await home.due_task(_limit(30))
    await home.set("unavailable")
    await home.edit(_limit(50))
    await home.set("60")
    assert home.task["completions"] == []
    await home.set("35")
    assert len(home.task["completions"]) == 1


async def test_a_completion_ends_an_undecided_edit(home: _Home) -> None:
    await home.due_task(_limit(30))
    await home.set("unavailable")
    await home.edit(_limit(50))
    await home.call("complete_task", task_id=home.task_id)
    await home.tick()
    await home.set("60")
    await home.set("35")
    assert len(home.task["completions"]) == 2


@pytest.mark.allowed_log(
    "did not render", reason="the template of the edit gives no answer, on purpose"
)
@pytest.mark.parametrize(
    "broken",
    [
        {**_limit(30), "entity_id": "sensor.not_there"},
        {**_template(30), "template": "{{ state }}"},
    ],
)
async def test_a_condition_with_no_answer_keeps_the_task_due(
    home: _Home, broken: dict[str, Any]
) -> None:
    await home.due_task(_template(30))
    await home.edit(broken)
    await home.set("20")
    assert home.task["next_due"] is not None
    assert home.task["completions"] == []
    await home.edit(_template(30))
    home.check_waiting()


@pytest.mark.parametrize("reading_first", [True, False])
@pytest.mark.parametrize("reading", ["36", "49"])
async def test_an_edit_and_a_reading_at_the_same_time(
    home: _Home, reading_first: bool, reading: str
) -> None:
    await home.due_task(_limit(30))
    edit = home.call("update_task", task_id=home.task_id, sensor=_limit(50))
    if reading_first:
        home.hass.states.async_set(PROBE, reading)
        await edit
    else:
        task = home.hass.async_create_task(edit)
        home.hass.states.async_set(PROBE, reading)
        await task
    await home.tick()
    home.check_waiting()


async def test_an_edit_during_an_arm_does_not_leave_the_task_due(home: _Home) -> None:
    """The pass that arms waits for the notes. An edit in that time decides."""
    await home.due_task(_limit(30))
    await home.call("update_task", task_id=home.task_id, sensor=_limit(40))
    await home.tick()
    home.events.clear()
    sync = coordinator(home.hass).declarative_sync
    waiting, go = asyncio.Event(), asyncio.Event()

    async def slow_notes(_task_id: str) -> None:
        waiting.set()
        await go.wait()

    with patch.object(sync, "async_refresh_task_notes", slow_notes):
        home.hass.states.async_set(PROBE, "45")
        await waiting.wait()
        await coordinator(home.hass).store.update_task(
            home.task_id, {"sensor": _limit(50)}
        )
        go.set()
        await home.tick()
    assert home.task["next_due"] is None
    assert home.task["completions"] == []
    assert home.part["stock"] == 2


async def test_a_restart_directly_after_the_edit(
    home: _Home, hass_storage: dict[str, Any]
) -> None:
    await home.due_task(_limit(30))
    store = coordinator(home.hass).store
    await store.update_task(home.task_id, {"sensor": _limit(50)})
    entry = home.hass.config_entries.async_entries(DOMAIN)[0]
    # A restart has no edge state. A reload with an empty map is the same.
    assert await home.hass.config_entries.async_unload(entry.entry_id)
    for key in [k for k in home.hass.data if str(k).startswith(f"{DOMAIN}_sensor")]:
        del home.hass.data[key]
    assert await home.hass.config_entries.async_setup(entry.entry_id)
    await home.tick()
    assert home.task["next_due"] is None
    assert home.task["completions"] == []
    assert home.part["stock"] == 2


async def test_an_import_with_a_new_limit(home: _Home) -> None:
    await home.due_task(_limit(30))
    document = {
        "home_keeper": {"format": 1},
        "tasks": [
            {
                "id": home.task_id,
                "name": "Clean",
                "recurrence_type": "sensor",
                "sensor": _limit(50),
            }
        ],
    }
    await home.hass.services.async_call(
        DOMAIN,
        "import_data",
        {"document": document},
        blocking=True,
        return_response=True,
    )
    await home.tick()
    assert home.task["sensor"]["value"] == 50
    home.check_waiting()


async def test_is_not_goes_through_the_services_the_export_and_the_import(
    home: _Home,
) -> None:
    rule = _state("not_state", "35")
    await home.due_task(_limit(30))

    async def ask(service: str, **data: Any) -> Any:
        return await home.hass.services.async_call(
            DOMAIN, service, data, blocking=True, return_response=True
        )

    await home.edit(rule)
    home.check_waiting()
    (listed,) = (await ask("list_tasks"))["tasks"]
    assert listed["sensor"] == rule
    document = (await ask("export_data"))["document"]
    (exported,) = document["tasks"]
    assert exported["sensor"] == rule
    await home.edit(_limit(30))
    await ask("import_data", document=document)
    assert home.task["sensor"] == rule


async def test_a_companion_with_is_not_makes_a_task_due(home: _Home) -> None:
    entity_id = (
        er.async_get(home.hass)
        .async_get_or_create("sensor", "demo", "x", original_name="Printer")
        .entity_id
    )
    await home.set("ready", entity_id)
    await home.hass.services.async_call(
        DOMAIN,
        "add_declarative_companion",
        {
            "name": "Printers",
            "selection": {"target_integration": "demo", "domain": "sensor"},
            "trigger": {"mode": "state", "not_state": "ready"},
            "task_template": {"name_template": "Look at it"},
        },
        blocking=True,
        return_response=True,
    )
    await home.tick()
    (home.task_id,) = coordinator(home.hass).store.get_tasks()
    assert home.task["sensor"]["not_state"] == "ready"
    await home.set("unavailable", entity_id)
    assert home.task["next_due"] is None
    await home.set("error", entity_id)
    assert home.task["next_due"] is not None


async def test_deleting_a_false_completion_keeps_the_task_waiting(home: _Home) -> None:
    """The repair for an entry that an older version wrote gives the stock back."""
    await home.due_task(_limit(30))
    await home.set("20")
    (entry,) = home.task["completions"]
    assert home.part["stock"] == 1
    await home.call("delete_completion", task_id=home.task_id, ts=entry["ts"])
    await home.tick()
    assert home.task["completions"] == []
    assert home.task["next_due"] is None
    assert home.part["stock"] == 2


async def _companion_task(home: _Home, entity_id: str) -> str:
    """A companion with a limit of 30, and its due and linked task."""
    home.hass.states.async_set(entity_id, "5")
    response = await home.hass.services.async_call(
        DOMAIN,
        "add_declarative_companion",
        {
            "name": "Filters",
            "selection": {"target_integration": "demo", "domain": "sensor"},
            "trigger": _companion_limit(30),
            "task_template": {"name_template": "Filter"},
        },
        blocking=True,
        return_response=True,
    )
    await home.tick()
    (home.task_id,) = coordinator(home.hass).store.get_tasks()
    await home.link()
    await home.set("35", entity_id)
    await home.check_due()
    assert response is not None
    return str(response["companion"]["id"])


def _companion_limit(value: float) -> dict[str, Any]:
    trigger = _limit(value)
    del trigger["entity_id"]
    return trigger


@pytest.fixture
def demo_entity(hass: HomeAssistant) -> str:
    return (
        er.async_get(hass)
        .async_get_or_create("sensor", "demo", "filter", suggested_object_id="filter")
        .entity_id
    )


async def test_a_new_limit_of_a_companion(home: _Home, demo_entity: str) -> None:
    companion_id = await _companion_task(home, demo_entity)
    await home.hass.services.async_call(
        DOMAIN,
        "update_declarative_companion",
        {"id": companion_id, "trigger": _companion_limit(50)},
        blocking=True,
        return_response=True,
    )
    await home.tick()
    assert home.task["sensor"]["value"] == 50
    home.check_waiting()


async def test_an_entity_rename_keeps_the_task_due(
    home: _Home, demo_entity: str
) -> None:
    await _companion_task(home, demo_entity)
    due = home.task["next_due"]
    er.async_get(home.hass).async_update_entity(
        demo_entity, new_entity_id="sensor.renamed"
    )
    # The new id has no state yet, as for the moment that Home Assistant adds it again.
    await coordinator(home.hass).declarative_sync._async_reconcile_and_maybe_reload()
    await home.tick()
    assert home.task["sensor"]["entity_id"] == "sensor.renamed"
    assert home.task["next_due"] == due
    await home.set("35", "sensor.renamed")
    assert home.task["next_due"] == due
    assert home.task["completions"] == []
