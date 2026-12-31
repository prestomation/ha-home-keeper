"""A due task follows an edit of its limit, in the real integration.

The pure rules are in ``tests/unit/test_due_cause.py``. This file drives them through
the services, the tick, the watcher and a restart, and it counts the events. ``Home``
moves only ``dt_util.now``, because the loop-step check of this tier reads the other
clocks.
"""

from __future__ import annotations

import copy
from datetime import datetime, timedelta
from typing import Any

import pytest
from homeassistant.const import MATCH_ALL
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from custom_components.home_keeper import due_cause
from custom_components.home_keeper.const import DOMAIN

from .conftest import coordinator

COUNTED = {
    "name": "DWR",
    "type": "wear",
    "replace_interval": 3,
    "replace_unit": "uses",
}
MONTH = {"interval": 1, "unit": "months"}
YEAR = {"interval": 12, "unit": "months"}


@pytest.fixture
def hk_store() -> dict[str, Any]:
    return {"tasks": {}, "assets": {}}


class Home:
    """The integration, driven by its services, with a record of its events."""

    def __init__(self, hass: HomeAssistant, entry) -> None:
        self.hass, self.entry, self.time = hass, entry, dt_util.now()
        self.events: list[tuple[str, dict[str, Any]]] = []

        @callback
        def record(event: Event) -> None:
            if event.event_type.startswith("home_keeper_"):
                name = event.event_type.removeprefix("home_keeper_")
                self.events.append((name, dict(event.data)))

        hass.bus.async_listen(MATCH_ALL, record)

    @property
    def store(self):
        return coordinator(self.hass).store

    async def call(self, service: str, /, *, response: bool = False, **data: Any):
        result = await self.hass.services.async_call(
            DOMAIN, service, data, blocking=True, return_response=response
        )
        await self.hass.async_block_till_done()
        return result

    async def tick(self, **delta: float) -> None:
        self.time += timedelta(seconds=1, **delta)
        await coordinator(self.hass).async_refresh()
        await self.hass.async_block_till_done()

    async def read(self, entity_id: str, value: str) -> None:
        self.hass.states.async_set(entity_id, value)
        await self.hass.async_block_till_done()
        await self.tick()

    async def sensor_task(self, sensor: dict[str, Any]) -> str:
        result = await self.call(
            "add_task", response=True, name="T", recurrence_type="sensor", sensor=sensor
        )
        await self.tick()
        return result["task_id"]

    async def edit(self, task_id: str, sensor: dict[str, Any]) -> None:
        await self.call("update_task", task_id=task_id, sensor=sensor)
        await self.tick()

    async def counted(self, uses: int = 3, **part: Any) -> tuple[str, str, str]:
        """An appliance with 1 counted item. Returns the ids: asset, use, replace."""
        await self.call("add_asset", name="Jacket", parts=[{**COUNTED, **part}])
        await self.tick()
        roles = {
            task["source"]["part"].get("role", "replace"): task["id"]
            for task in self.store.list_tasks()
            if (task.get("source") or {}).get("part")
        }
        for _ in range(uses):
            await self.call("complete_task", task_id=roles["use"])
            await self.tick(minutes=5)
        return self.store.list_assets()[0]["id"], roles["use"], roles["replace"]

    async def edit_part(self, asset_id: str, **change: Any) -> None:
        part = self.store.get_asset(asset_id)["parts"][0]
        kept = {k: v for k, v in part.items() if v is not None and "file" not in k}
        await self.call("update_asset", asset_id=asset_id, parts=[{**kept, **change}])
        await self.tick()

    def task(self, task_id: str) -> dict[str, Any]:
        return self.store.get_task(task_id)

    def due(self, task_id: str) -> bool:
        return self.task(task_id)["next_due"] is not None

    def names(self) -> list[str]:
        return [name for name, _data in self.events]


@pytest.fixture
async def home(hass: HomeAssistant, hk, monkeypatch: pytest.MonkeyPatch) -> Home:
    home = Home(hass, hk)
    monkeypatch.setattr(dt_util, "now", lambda time_zone=None: home.time)
    return home


def usage(**change: Any) -> dict[str, Any]:
    return {
        "entity_id": "sensor.m",
        "mode": "usage",
        "target": 100,
        "baseline": 0,
        **change,
    }


def threshold(value: int, **change: Any) -> dict[str, Any]:
    return {
        "entity_id": "sensor.h",
        "mode": "threshold",
        "comparison": ">=",
        "value": value,
        **change,
    }


@pytest.mark.parametrize("clear", [False, True])
async def test_a_higher_limit_takes_the_due_date_away(home: Home, clear: bool) -> None:
    await home.read("sensor.h", "20")
    task_id = await home.sensor_task(threshold(30, clear_on_recover=clear))
    await home.read("sensor.h", "35")
    assert home.due(task_id)
    home.events.clear()

    await home.edit(task_id, threshold(50, clear_on_recover=clear))
    await home.tick(hours=1)
    assert not home.due(task_id)
    assert home.task(task_id)["completions"] == []
    assert home.names() == ["task_updated", "task_overdue_resolved"]
    assert home.events[0][1]["changed_fields"] == ["next_due", "sensor"]

    # The new limit works as on a new task.
    await home.read("sensor.h", "55")
    assert home.due(task_id)


async def test_a_limit_that_is_still_reached_sends_no_second_overdue(
    home: Home,
) -> None:
    await home.read("sensor.h", "20")
    task_id = await home.sensor_task(threshold(30))
    await home.read("sensor.h", "35")
    before = home.task(task_id)["next_due"]
    home.events.clear()
    await home.edit(task_id, threshold(33))
    await home.tick(hours=1)
    assert home.task(task_id)["next_due"] == before
    assert home.names() == ["task_updated"]
    # The check ran 1 time: a reading below the limit later is no edit.
    await home.read("sensor.h", "20")
    assert home.due(task_id)


@pytest.mark.parametrize(
    ("before", "after", "reading", "days"),
    [
        ({}, {"target": 500}, "150", 0),
        ({"also_every": MONTH}, {"also_every": YEAR}, "10", 40),
        ({"also_every": YEAR}, {"also_every": YEAR, "combinator": "all"}, "150", 0),
    ],
)
async def test_a_meter_task_follows_its_limits(
    home: Home, before: dict, after: dict, reading: str, days: int
) -> None:
    await home.read("sensor.m", reading)
    task_id = await home.sensor_task(usage(**before))
    await home.tick(days=days)
    assert home.due(task_id)
    await home.edit(task_id, usage(**after))
    assert not home.due(task_id)


async def test_a_new_meter_start_takes_the_due_date_away(home: Home) -> None:
    await home.read("sensor.m", "150")
    task_id = await home.sensor_task(usage())
    assert home.due(task_id)
    await home.call("set_task_meter", task_id=task_id)
    await home.tick()
    assert not home.due(task_id)


async def test_no_reading_for_a_moment_waits_for_the_next_one(home: Home) -> None:
    await home.read("sensor.m", "150")
    task_id = await home.sensor_task(usage())
    await home.read("sensor.m", "unavailable")
    await home.edit(task_id, usage(target=500))
    await home.tick(hours=1)
    assert home.due(task_id)
    home.events.clear()
    await home.read("sensor.m", "151")
    assert not home.due(task_id)
    assert home.events[0][0] == "task_updated"
    assert home.events[0][1]["changed_fields"] == ["next_due"]


@pytest.mark.parametrize(("reading", "due"), [("35", False), ("60", True)])
async def test_a_restart_directly_after_an_edit_keeps_the_check(
    home: Home, reading: str, due: bool
) -> None:
    await home.read("sensor.h", "20")
    task_id = await home.sensor_task(threshold(30, clear_on_recover=True))
    await home.read("sensor.h", "35")
    # The edit is saved, and no pass has a reading before the restart.
    home.hass.states.async_set("sensor.h", "unavailable")
    await home.hass.async_block_till_done()
    await home.edit(task_id, threshold(50, clear_on_recover=True))
    assert due_cause.pending_check(home.task(task_id)) == "condition"

    assert await home.hass.config_entries.async_unload(home.entry.entry_id)
    home.hass.states.async_remove("sensor.h")
    assert await home.hass.config_entries.async_setup(home.entry.entry_id)
    await home.hass.async_block_till_done()
    assert home.due(task_id)
    await home.read("sensor.h", reading)
    assert home.due(task_id) is due
    assert home.task(task_id)["completions"] == []


@pytest.mark.parametrize(
    "stored",
    [
        # Version 0.39 writes no reason, and it keeps a reason that it does not know.
        None,
        {"kind": "limit", "next_due": "2020-01-01T00:00:00+00:00"},
    ],
)
@pytest.mark.parametrize("reached", [True, False])
async def test_a_task_that_an_older_version_made_due_waits_for_an_edit(
    home: Home, stored: dict | None, reached: bool
) -> None:
    await home.read("sensor.m", "150")
    task_id = await home.sensor_task(usage())
    asset_id, use, replace = await home.counted()
    for each in (task_id, replace):
        task = home.store._tasks[each]
        task["next_due"] = (home.time - timedelta(days=1)).isoformat()
        task.pop(due_cause.DUE_CAUSE, None)
        if stored:
            task[due_cause.DUE_CAUSE] = copy.deepcopy(stored)
    if not reached:
        # The old limit does not explain the due date, so a person could have made it.
        await home.read("sensor.m", "50")
        await home.call(
            "delete_completion",
            task_id=use,
            ts=home.task(use)["completions"][0]["ts"],
        )
    await home.tick(hours=1)
    assert home.due(task_id)
    assert home.due(replace)

    await home.edit(task_id, usage(target=500))
    await home.edit_part(asset_id, replace_interval=250)
    assert home.due(task_id) is not reached
    assert home.due(replace) is not reached
    await home.tick(hours=1)
    assert home.due(task_id) is not reached
    assert home.due(replace) is not reached


async def test_a_requested_task_stays_due_after_an_edit(home: Home) -> None:
    await home.read("sensor.h", "20")
    task_id = await home.sensor_task(threshold(30, clear_on_recover=True))
    await home.call("trigger_task", task_id=task_id)
    asset_id, _use, replace = await home.counted(uses=1)
    await home.call("trigger_task", task_id=replace)
    await home.edit(task_id, threshold(50, clear_on_recover=True))
    await home.edit_part(asset_id, replace_interval=250)
    await home.tick(hours=1)
    assert home.due(task_id)
    assert home.due(replace)
    assert home.task(task_id)["completions"] == []


async def test_a_request_for_a_due_task_outlives_its_limit(home: Home) -> None:
    asset_id, _use, replace = await home.counted()
    due = home.task(replace)["next_due"]
    await home.call("trigger_task", task_id=replace)
    await home.edit_part(asset_id, replace_interval=250)
    assert home.task(replace)["next_due"] == due


async def test_a_counted_item_follows_its_limit(home: Home) -> None:
    asset_id, _use, replace = await home.counted()
    assert home.due(replace)
    home.events.clear()
    await home.edit_part(asset_id, replace_interval=250)
    assert not home.due(replace)
    assert home.task(replace)["completions"] == []
    assert home.names().count("task_overdue_resolved") == 1
    # A lower limit makes it due again.
    await home.edit_part(asset_id, replace_interval=2)
    assert home.due(replace)


async def test_a_deleted_use_takes_the_due_date_away(home: Home) -> None:
    _asset, use, replace = await home.counted()
    last = home.task(use)["completions"][-1]["ts"]
    await home.call("delete_completion", task_id=use, ts=last)
    await home.tick()
    assert not home.due(replace)


async def test_a_snoozed_counted_item_goes_away_with_its_limit(home: Home) -> None:
    asset_id, _use, replace = await home.counted()
    await home.call("snooze_task", task_id=replace, hours=48)
    assert home.due(replace)
    await home.edit_part(asset_id, replace_interval=250)
    assert not home.due(replace)


async def test_an_undo_after_a_higher_limit_does_not_bring_the_date_back(
    home: Home,
) -> None:
    asset_id, _use, replace = await home.counted()
    await home.call("complete_task", task_id=replace)
    await home.edit_part(asset_id, replace_interval=250)
    done = home.task(replace)["completions"][-1]["ts"]
    await home.call("delete_completion", task_id=replace, ts=done)
    await home.tick()
    assert not home.due(replace)


async def test_an_edit_of_a_companion_moves_its_tasks(home: Home) -> None:
    registry = er.async_get(home.hass)
    entity_id = registry.async_get_or_create(
        "sensor", "x", "bat", suggested_object_id="bat"
    ).entity_id
    await home.read(entity_id, "80")

    def trigger(value: int) -> dict[str, Any]:
        return {
            "mode": "threshold",
            "comparison": "<=",
            "value": value,
            "clear_on_recover": True,
        }

    result = await home.call(
        "add_declarative_companion",
        response=True,
        name="Batteries",
        selection={"domain": "sensor", "entity_regex": "sensor.bat.*"},
        trigger=trigger(20),
        task_template={"name_template": "Replace {{ friendly_name }}"},
    )
    await home.tick()
    await home.read(entity_id, "15")
    (task,) = home.store.list_tasks()
    assert home.due(task["id"])

    # A renamed entity is not an edit.
    registry.async_update_entity(entity_id, new_entity_id="sensor.battery_new")
    await home.hass.async_block_till_done()
    assert due_cause.pending_check(home.task(task["id"])) is None
    await home.read("sensor.battery_new", "15")
    assert home.due(task["id"])

    await home.call(
        "update_declarative_companion",
        response=True,
        id=result["companion"]["id"],
        trigger=trigger(10),
    )
    await home.tick()
    assert not home.due(task["id"])
    assert home.task(task["id"])["completions"] == []


# ── an undo gives the state of "never done" ──────────────────────────────────

FILTER = {
    "name": "Filter",
    "type": "wear",
    "replace_interval": 6,
    "replace_unit": "months",
}


async def _wear(home: Home, last_replaced: str | None) -> tuple[str, str]:
    dates = {"last_replaced": last_replaced} if last_replaced else {}
    await home.call("add_asset", name="Purifier", parts=[{**FILTER, **dates}])
    await home.tick()
    (task,) = home.store.list_tasks()
    return home.store.list_assets()[0]["id"], task["id"]


def _state(home: Home, asset_id: str, task_id: str) -> tuple[Any, ...]:
    task = home.task(task_id)
    part = home.store.get_asset(asset_id)["parts"][0]
    return (task["next_due"], task["last_completed"], part.get("last_replaced"))


async def test_an_undo_of_the_first_done_gives_the_due_date_back(home: Home) -> None:
    start = (home.time - timedelta(days=30)).date().isoformat()
    asset_id, task_id = await _wear(home, start)
    before = _state(home, asset_id, task_id)
    assert before[2] == start
    home.events.clear()

    await home.call("complete_task", task_id=task_id)
    await home.tick(minutes=1)
    ts = home.task(task_id)["completions"][-1]["ts"]
    await home.call("delete_completion", task_id=task_id, ts=ts)
    await home.tick(hours=1)
    assert _state(home, asset_id, task_id) == before
    assert "task_overdue" not in home.names()


async def test_an_undo_with_an_unknown_date_is_due_as_before(home: Home) -> None:
    asset_id, task_id = await _wear(home, None)
    assert _state(home, asset_id, task_id)[1:] == (None, None)
    await home.call("complete_task", task_id=task_id)
    ts = home.task(task_id)["completions"][-1]["ts"]
    await home.call("delete_completion", task_id=task_id, ts=ts)
    assert _state(home, asset_id, task_id)[1:] == (None, None)


@pytest.mark.parametrize("order", [(0, 1, 2), (1, 0, 2), (2, 1, 0), (1, 2, 0)])
@pytest.mark.parametrize("move", [False, True])
async def test_an_undo_of_every_done_in_any_order(
    home: Home, order: tuple[int, ...], move: bool
) -> None:
    start = (home.time - timedelta(days=400)).date().isoformat()
    asset_id, task_id = await _wear(home, start)
    await home.read("sensor.m", "0")
    meter = await home.sensor_task(usage(target=100000))
    before = _state(home, asset_id, task_id)
    for reading in ("100", "200", "300"):
        await home.read("sensor.m", reading)
        await home.call("complete_task", task_id=task_id)
        await home.call("complete_task", task_id=meter)
        await home.tick(days=10)
    for each in (task_id, meter):
        stamps = [entry["ts"] for entry in home.task(each)["completions"]]
        if move:
            # The newest Done goes before the oldest one.
            await home.call(
                "move_completion",
                task_id=each,
                old_ts=stamps[2],
                new_completed_at=home.time - timedelta(days=60),
            )
            stamps = [entry["ts"] for entry in home.task(each)["completions"]]
        for index in order:
            await home.call("delete_completion", task_id=each, ts=stamps[index])
    assert _state(home, asset_id, task_id) == before
    assert home.task(meter)["sensor"]["baseline"] == 0


async def test_a_moved_done_moves_the_meter_start(home: Home) -> None:
    await home.read("sensor.m", "0")
    task_id = await home.sensor_task(usage(target=100000))
    for reading in ("100", "200"):
        await home.read("sensor.m", reading)
        await home.call("complete_task", task_id=task_id)
        await home.tick(days=5)
    newest = home.task(task_id)["completions"][-1]["ts"]
    await home.call(
        "move_completion",
        task_id=task_id,
        old_ts=newest,
        new_completed_at=home.time - timedelta(days=60),
    )
    assert home.task(task_id)["sensor"]["baseline"] == 100


# ── edits of a schedule ──────────────────────────────────────────────────────


async def _schedules(home: Home) -> dict[str, str]:
    """A task for each state that an edit must keep, with its id."""
    home.time = home.time.replace(hour=12, minute=0, second=0, microsecond=0)
    start = home.time.replace(hour=11) - timedelta(days=7)
    weekly = {
        "recurrence_type": "fixed",
        "rrule": "FREQ=WEEKLY",
        "anchor": start.isoformat(),
    }
    monthly = {"recurrence_type": "floating", "interval": 30, "unit": "days"}
    ids = {}
    for name, fields in {
        "never done": monthly,
        "snoozed": monthly,
        "skipped": monthly,
        "missed": weekly,
        "done early": weekly,
        "snoozed date": weekly,
    }.items():
        result = await home.call("add_task", response=True, name=name, **fields)
        ids[name] = result["task_id"]
    await home.call("complete_task", task_id=ids["snoozed"])
    await home.call("snooze_task", task_id=ids["snoozed"], hours=24 * 50)
    await home.call("skip_task", task_id=ids["skipped"])
    await home.call("complete_task", task_id=ids["done early"])
    await home.call("snooze_task", task_id=ids["snoozed date"], hours=24 * 10)
    await home.tick(days=7)
    return ids


async def test_a_schedule_edit_keeps_what_the_user_did(home: Home) -> None:
    ids = await _schedules(home)
    before = {name: home.task(tid)["next_due"] for name, tid in ids.items()}
    assert "task_overdue" in home.names()
    home.events.clear()

    new_time = (home.time.replace(hour=10, second=0) - timedelta(days=14)).isoformat()
    for tid in ids.values():
        fixed = home.task(tid)["recurrence_type"] == "fixed"
        change = {"anchor": new_time} if fixed else {"interval": 31}
        await home.call("update_task", task_id=tid, **change)
        await home.tick()
    after = {name: home.task(tid)["next_due"] for name, tid in ids.items()}

    for name in ("never done", "snoozed", "missed", "snoozed date"):
        assert after[name] == before[name]
    moved = {
        name: datetime.fromisoformat(after[name]) - datetime.fromisoformat(before[name])
        for name in ("skipped", "done early")
    }
    assert moved == {"skipped": timedelta(days=1), "done early": -timedelta(hours=1)}
    # A task that was overdue is still overdue, and it is not announced again.
    assert set(home.names()) == {"task_updated"}
    assert all(home.task(tid)["enabled"] for tid in ids.values())


async def test_the_upgrade_with_no_edit_changes_no_date(home: Home) -> None:
    """A task that an older version snoozed or skipped has no stored reason."""
    ids = await _schedules(home)
    for tid in ids.values():
        home.store._tasks[tid].pop(due_cause.DUE_CAUSE, None)
    await home.store._save()
    before = {tid: home.task(tid)["next_due"] for tid in ids.values()}
    assert await home.hass.config_entries.async_reload(home.entry.entry_id)
    await home.hass.async_block_till_done()
    await home.tick(hours=1)
    assert {tid: home.task(tid)["next_due"] for tid in ids.values()} == before


async def test_a_new_wear_interval_keeps_a_snooze(home: Home) -> None:
    replaced = (home.time - timedelta(days=30)).date().isoformat()
    part = {
        "name": "Filter",
        "type": "wear",
        "replace_interval": 6,
        "replace_unit": "months",
        "last_replaced": replaced,
    }
    await home.call("add_asset", name="Purifier", parts=[part])
    await home.tick()
    [task] = home.store.list_tasks()
    [asset] = home.store.list_assets()
    due = task["next_due"]
    await home.edit_part(asset["id"], replace_interval=7)
    assert home.task(task["id"])["next_due"] > due
    await home.call("snooze_task", task_id=task["id"], hours=24 * 300)
    snoozed = home.task(task["id"])["next_due"]
    await home.edit_part(asset["id"], replace_interval=8)
    assert home.task(task["id"])["next_due"] == snoozed


async def test_a_new_replacement_date_of_the_owner_moves_the_task(home: Home) -> None:
    """An owner integration corrects the date of a months-only part."""

    def part(days: int) -> dict[str, Any]:
        replaced = (home.time - timedelta(days=days)).date().isoformat()
        return {**FILTER, "id": "p1", "last_replaced": replaced}

    owner = {"integration": "glue", "display_name": "Glue"}
    await home.call("add_asset", name="Purifier", parts=[part(30)], managed_by=owner)
    await home.tick()
    [task] = home.store.list_tasks()
    [asset] = home.store.list_assets()
    due = datetime.fromisoformat(task["next_due"])
    home.events.clear()

    await home.call("update_managed_asset", asset_id=asset["id"], parts=[part(10)])
    moved = datetime.fromisoformat(home.task(task["id"])["next_due"])
    assert timedelta(days=17) < moved - due < timedelta(days=23)
    assert home.names().count("task_updated") == 1


@pytest.mark.parametrize("off", [False, True])
async def test_a_companion_that_was_off_uses_its_new_target(
    home: Home, off: bool
) -> None:
    registry = er.async_get(home.hass)
    entity_id = registry.async_get_or_create(
        "sensor", "x", "hrs", suggested_object_id="hrs"
    ).entity_id
    await home.read(entity_id, "0")
    result = await home.call(
        "add_declarative_companion",
        response=True,
        name="Hours",
        selection={"domain": "sensor", "entity_regex": "sensor.hrs.*"},
        trigger={"mode": "usage", "target": 100},
        task_template={"name_template": "Service {{ friendly_name }}"},
    )
    companion = result["companion"]["id"]
    await home.tick()
    [task] = home.store.list_tasks()
    await home.read(entity_id, "150")
    assert home.due(task["id"])

    async def change(**fields: Any) -> None:
        await home.call(
            "update_declarative_companion", response=True, id=companion, **fields
        )
        await home.tick()

    if off:
        await change(enabled=False)
        assert home.task(task["id"])["enabled"] is False
    await change(trigger={"mode": "usage", "target": 500})
    if off:
        await change(enabled=True)
    after = home.task(task["id"])
    assert after["enabled"] is True
    assert after["next_due"] is None
    assert after["completions"] == []
