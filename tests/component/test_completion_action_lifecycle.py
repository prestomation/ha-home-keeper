"""When a completion action runs, when it does not, and what a restart does (#660)."""

from __future__ import annotations

import asyncio
from datetime import timedelta
from typing import Any
from unittest.mock import patch

import pytest
from homeassistant.core import Context, CoreState, HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from pytest_homeassistant.common import async_fire_time_changed

from custom_components.home_keeper import models
from custom_components.home_keeper.const import (
    DOMAIN,
    ORIGIN_PROBLEM_SENSOR_SYNC,
    ORIGIN_SENSOR_RECOVER,
    ORIGIN_TAG_SCAN,
    ORIGIN_TODO_SYNC,
)

from .action_home import COUNTER, HELPER, INPUT_BUTTON, SCRIPT, ActionHome

TURN_OFF = ("input_boolean", "turn_off")


@pytest.fixture
def hk_store() -> dict[str, Any]:
    return {"tasks": {}, "assets": {}}


@pytest.fixture
async def home(hass: HomeAssistant, hk) -> ActionHome:
    home = ActionHome(hass, hk)
    await home.set_up_helpers()
    return home


def _call(action: str, **data: Any) -> dict[str, Any]:
    return {"action": action, "data": data}


# ── Undo ─────────────────────────────────────────────────────────────────────
async def test_undo_in_the_10_seconds_stops_the_run(home: ActionHome) -> None:
    task_id = await home.add()
    ts = await home.done(task_id)
    await home.wait(5)
    await home.undo(task_id, ts)
    await home.wait(60)
    assert home.calls == []
    assert home.state(HELPER) == "on"
    assert home.finished() == []


async def test_undo_after_the_run_does_not_run_it_again(home: ActionHome) -> None:
    task_id = await home.add()
    ts = await home.done(task_id)
    await home.wait(11)
    await home.undo(task_id, ts)
    await home.wait(60)
    assert home.calls == [TURN_OFF]


async def test_undo_during_the_save_of_the_start_makes_no_call(
    home: ActionHome, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The start is saved before the call, and an undo can come in between."""
    task_id = await home.add()
    ts = await home.done(task_id)
    store = home.store
    save, undone = store._save, []

    async def save_with_undo() -> None:
        await save()
        if not undone:
            undone.append(ts)
            await store.delete_completion(task_id, ts)

    monkeypatch.setattr(store, "_save", save_with_undo)
    await home.wait(11)
    assert undone == [ts]
    assert home.calls == []


async def test_delete_of_the_task_stops_the_run(home: ActionHome) -> None:
    task_id = await home.add()
    await home.done(task_id)
    await home.call("delete_task", task_id=task_id)
    await home.wait(60)
    assert home.calls == []


async def test_an_open_run_does_not_go_to_the_history_of_the_appliance(
    home: ActionHome,
) -> None:
    await home.call("add_asset", name="Vacuum")
    asset = home.store.list_assets()[0]
    task_id = await home.add(device_id=asset["device_id"])
    await home.done(task_id)
    await home.wait(11)
    await home.done(task_id)
    await home.call("delete_task", task_id=task_id)
    (group,) = home.store.get_asset(asset["id"])["task_history"]
    states = [e.get("action_result", {}).get("state") for e in group["completions"]]
    assert states == ["done", None]


# ── More than 1 Done ─────────────────────────────────────────────────────────
async def test_a_second_done_replaces_the_run_that_waits(home: ActionHome) -> None:
    task_id = await home.add()
    await home.done(task_id)
    await home.wait(5)
    await home.done(task_id)
    await home.wait(11)
    await home.wait(60)
    assert home.calls == [TURN_OFF]
    assert home.result(task_id, 0) is None
    assert home.outcome(task_id, 1) == ("done", None)


async def test_undo_of_the_second_done_keeps_the_first_run(home: ActionHome) -> None:
    task_id = await home.add()
    await home.done(task_id)
    await home.wait(5)
    second = await home.done(task_id)
    await home.undo(task_id, second)
    await home.wait(11)
    assert home.calls == [TURN_OFF]
    assert home.outcome(task_id) == ("done", None)


async def test_2_completions_with_time_between_run_2_times(home: ActionHome) -> None:
    task_id = await home.add()
    for _ in range(2):
        await home.turn_on()
        await home.done(task_id)
        await home.wait(11)
        assert home.calls == [TURN_OFF]
        assert home.state(HELPER) == "off"


# ── Each way to complete a task, and each other change ───────────────────────
@pytest.mark.parametrize("origin", [None, ORIGIN_TAG_SCAN, ORIGIN_TODO_SYNC, "other"])
async def test_each_way_to_complete_starts_it(home: ActionHome, origin) -> None:
    task_id = await home.add()
    await home.done(task_id, **({"origin": origin} if origin else {}))
    await home.wait(11)
    assert home.calls == [TURN_OFF]


async def test_the_to_do_list_starts_it(home: ActionHome, hass: HomeAssistant) -> None:
    await home.add()
    (todo,) = hass.states.async_entity_ids("todo")
    await hass.services.async_call(
        "todo",
        "update_item",
        {"entity_id": todo, "item": "Clean the filter", "status": "completed"},
        blocking=True,
    )
    home.calls.clear()
    await home.wait(11)
    assert home.calls == [TURN_OFF]


@pytest.mark.parametrize("origin", [ORIGIN_SENSOR_RECOVER, ORIGIN_PROBLEM_SENSOR_SYNC])
async def test_a_sensor_completion_starts_nothing(home: ActionHome, origin) -> None:
    task_id = await home.add()
    await home.done(task_id, origin=origin)
    assert home.result(task_id) is None
    await home.wait(60)
    assert home.calls == []


async def test_auto_clear_of_a_sensor_task_starts_nothing(
    home: ActionHome, hass: HomeAssistant
) -> None:
    sensor = {
        "entity_id": "sensor.dust",
        "mode": "threshold",
        "comparison": ">",
        "value": 50,
        "clear_on_recover": True,
    }
    hass.states.async_set("sensor.dust", "10")
    task_id = await home.add(recurrence_type="sensor", sensor=sensor)
    await home.refresh()
    for value in ("80", "10"):
        hass.states.async_set("sensor.dust", value)
        await home.settle()
    (entry,) = home.entries(task_id)
    assert "action_result" not in entry
    await home.wait(60)
    assert home.calls == []


async def test_a_completion_with_an_old_date_starts_nothing(home: ActionHome) -> None:
    task_id = await home.add()
    await home.done(task_id)
    await home.wait(11)
    home.calls.clear()
    old = (dt_util.now() - timedelta(days=40)).isoformat()
    await home.done(task_id, completed_at=old)
    await home.wait(60)
    assert home.calls == []
    (entry,) = [e for e in home.entries(task_id) if e["ts"] == old]
    assert "action_result" not in entry


async def test_no_other_change_starts_it(home: ActionHome) -> None:
    """Skip, snooze, due today, an edit, a move and a change of the detail."""
    last = (dt_util.now() - timedelta(days=3)).isoformat()
    task_id = await home.add(last_completed=last)
    await home.call("skip_task", task_id=task_id)
    await home.call("snooze_task", task_id=task_id, hours=5)
    await home.call("set_due_today", task_id=task_id)
    await home.call("update_task", task_id=task_id, name="New name", interval=5)
    ts = home.entries(task_id)[0]["ts"]
    await home.call("update_completion", task_id=task_id, ts=ts, note="Done well")
    new = (dt_util.now() - timedelta(days=1)).isoformat()
    await home.call("move_completion", task_id=task_id, old_ts=ts, new_completed_at=new)
    await home.wait(60)
    assert home.calls == []


async def test_a_task_with_steps_and_an_action(home: ActionHome) -> None:
    """A check starts nothing. Done clears the steps and starts the run, 1 time each."""
    task_id = await home.add(steps=[{"text": "Open the lid"}, {"text": "Clean it"}])

    def checks() -> list[bool]:
        return [step["done"] for step in home.store.get_tasks()[task_id]["steps"]]

    step_id = home.store.get_tasks()[task_id]["steps"][0]["id"]
    await home.call("check_step", task_id=task_id, step_id=step_id, done=True)
    await home.wait(11)
    assert (home.calls, checks()) == ([], [True, False])
    ts = await home.done(task_id)
    assert checks() == [False, False]
    await home.call("delete_completion", task_id=task_id, ts=ts)
    await home.wait(11)
    assert (home.calls, checks()) == ([], [True, False])
    await home.done(task_id)
    await home.wait(11)
    assert (home.calls, checks()) == ([TURN_OFF], [False, False])
    assert home.outcome(task_id) == ("done", None)


async def test_a_move_of_the_completion_keeps_its_run(home: ActionHome) -> None:
    task_id = await home.add()
    ts = await home.done(task_id)
    new = (dt_util.now() - timedelta(hours=1)).isoformat()
    await home.call("move_completion", task_id=task_id, old_ts=ts, new_completed_at=new)
    await home.wait(11)
    assert home.calls == [TURN_OFF]
    assert home.outcome(task_id) == ("done", None)


async def test_an_import_starts_nothing(home: ActionHome) -> None:
    now = dt_util.now()
    record = {
        "name": "Imported",
        "interval": 1,
        "unit": "months",
        "completion_action": {"entity_id": HELPER},
        "history": [{"completed_at": (now - timedelta(seconds=2)).isoformat()}],
    }
    document = {"home_keeper": {"format": 1}, "tasks": [record]}
    report = await home.call("import_data", response=True, document=document)
    assert report["ok"], report
    (task,) = home.store.list_tasks()
    assert task["completion_action"] == {"entity_id": HELPER}
    assert len(task["completions"]) == 1
    assert any(HELPER in problem["message"] for problem in report["problems"])
    await home.wait(60)
    assert home.calls == []


# ── A change of the choice ───────────────────────────────────────────────────
@pytest.mark.parametrize("choice", [None, {"entity_id": COUNTER}])
async def test_a_changed_choice_stops_the_run(home: ActionHome, choice) -> None:
    task_id = await home.add()
    await home.done(task_id)
    await home.call("update_task", task_id=task_id, completion_action=choice)
    await home.wait(60)
    assert home.calls == []
    assert home.result(task_id) is None


async def test_a_rename_is_followed(home: ActionHome, hass: HomeAssistant) -> None:
    """The entity of the action, and the run that waits, get the new id."""
    from homeassistant.helpers import entity_registry as er

    task_id = await home.add()
    await home.done(task_id)
    new_id = "input_boolean.filter_needs_work"
    er.async_get(hass).async_update_entity(HELPER, new_entity_id=new_id)
    await home.settle()
    assert home.store.get_task(task_id)["completion_action"] == {"entity_id": new_id}
    changed = [d["changed_fields"] for n, d in home.events if n == "task_updated"]
    assert changed == [["completion_action"]]
    assert home.state(new_id) == "on"
    await home.wait(11)
    assert home.state(new_id) == "off"
    assert home.outcome(task_id) == ("done", None)


# ── Loops ────────────────────────────────────────────────────────────────────
async def test_a_script_that_completes_its_own_task_stops(
    hass: HomeAssistant, hk
) -> None:
    home = ActionHome(hass, hk)
    step = _call(f"{DOMAIN}.complete_task", task_id="Clean the filter")
    await home.set_up_helpers({"reset_all": {"sequence": [step]}})
    task_id = await home.add(SCRIPT)
    await home.done(task_id)
    for _ in range(5):
        await home.wait(11)
    assert home.calls == [("script", "reset_all")]
    assert len(home.entries(task_id)) == 2
    assert home.result(task_id, 1) is None


async def test_2_tasks_that_complete_each_other_stop(hass: HomeAssistant, hk) -> None:
    home = ActionHome(hass, hk)
    await home.set_up_helpers(
        {
            name: {"sequence": [_call(f"{DOMAIN}.complete_task", task_id=other)]}
            for name, other in (("first", "Task 2"), ("second", "Task 1"))
        }
    )
    first = await home.add("script.first", name="Task 1")
    second = await home.add("script.second", name="Task 2")
    await home.done(first)
    for _ in range(5):
        await home.wait(11)
    assert home.calls == [("script", "first")]
    assert (len(home.entries(first)), len(home.entries(second))) == (1, 1)


async def test_an_automation_chain_through_a_helper_stops(
    home: ActionHome, hass: HomeAssistant
) -> None:
    """Done turns the helper off, and an automation completes the task for that."""
    config = {
        "automation": {
            "trigger": {"platform": "state", "entity_id": HELPER, "to": "off"},
            "action": [
                _call("input_boolean.turn_on", entity_id=HELPER),
                _call(f"{DOMAIN}.complete_task", task_id="Clean the filter"),
            ],
        }
    }
    assert await async_setup_component(hass, "automation", config)
    task_id = await home.add()
    await home.done(task_id)
    for _ in range(5):
        await home.wait(11)
    assert home.calls.count(TURN_OFF) == 1
    assert len(home.entries(task_id)) == 2


async def test_a_chain_with_more_steps_stops(home: ActionHome) -> None:
    """A completion that a run caused is in the chain too, with what it causes."""
    task_id = await home.add()
    await home.done(task_id)
    await home.wait(11)
    context = next(
        context
        for (name, _data), context in zip(home.events, home.contexts, strict=True)
        if name == "task_action_finished"
    )
    for _ in range(3):
        context = Context(parent_id=context.id)
        await home.hass.services.async_call(
            DOMAIN,
            "complete_task",
            {"task_id": task_id},
            blocking=True,
            context=context,
        )
        assert home.result(task_id) is None


async def test_the_run_names_its_cause_and_no_user(
    home: ActionHome, hass: HomeAssistant
) -> None:
    contexts = []
    hass.bus.async_listen(
        "state_changed",
        lambda event: (
            contexts.append(event.context)
            if event.data["entity_id"] == HELPER
            else None
        ),
    )
    task_id = await home.add()
    cause = Context()
    await hass.services.async_call(
        DOMAIN, "complete_task", {"task_id": task_id}, blocking=True, context=cause
    )
    await home.wait(11)
    (context,) = contexts
    assert (context.parent_id, context.user_id) == (cause.id, None)
    assert context.id == home.result(task_id)["context_id"]


# ── Scripts: errors, long runs and busy scripts ──────────────────────────────
@pytest.mark.parametrize(
    ("step", "error", "message"),
    [
        (_call("light.no_such_action"), "unknown_action", "light.no_such_action"),
        (
            _call("input_boolean.turn_off", wrong_field=1, entity_id=HELPER),
            "error",
            "wrong_field",
        ),
        (
            {"action": "{{ 'light.' ~ 'gone' }}", "data": {}},
            "unknown_action",
            "light.gone",
        ),
    ],
)
async def test_a_script_that_fails_gives_its_error(
    hass: HomeAssistant, hk, step, error, message
) -> None:
    home = ActionHome(hass, hk)
    await home.set_up_helpers({"reset_all": {"sequence": [step]}})
    task_id = await home.add(SCRIPT)
    await home.done(task_id)
    await home.wait(11)
    assert home.outcome(task_id) == ("failed", error)
    assert message in home.result(task_id)["message"]
    assert home.finished()[0]["error"] == error


LONG = {
    "reset_all": {
        "mode": "single",
        "sequence": [
            {"wait_for_trigger": {"platform": "event", "event_type": "go_on"}},
            _call("input_boolean.turn_off", entity_id=HELPER),
        ],
    }
}


@pytest.fixture
async def long_home(hass: HomeAssistant, hk) -> ActionHome:
    home = ActionHome(hass, hk)
    await home.set_up_helpers(LONG)
    return home


async def test_a_long_script_has_no_time_limit(
    long_home: ActionHome, hass: HomeAssistant
) -> None:
    home = long_home
    task_id = await home.add(SCRIPT)
    await home.done(task_id)
    await home.wait(11, background=False)
    await home.wait(3600, background=False)
    assert home.outcome(task_id) == ("started", None)
    assert home.finished() == []
    hass.bus.async_fire("go_on")
    await home.settle()
    assert home.outcome(task_id) == ("done", None)
    assert home.state(HELPER) == "off"


async def test_done_while_the_script_runs_does_not_count_as_a_run(
    long_home: ActionHome, hass: HomeAssistant
) -> None:
    """Home Assistant ignores the second call of a single script with no error."""
    home = long_home
    task_id = await home.add(SCRIPT)
    await home.done(task_id)
    await home.wait(11, background=False)
    await home.done(task_id)
    await home.wait(11, background=False)
    assert home.outcome(task_id, 0) == ("started", None)
    assert home.outcome(task_id, 1) == ("failed", "not_started")
    hass.bus.async_fire("go_on")
    await home.settle()
    assert home.outcome(task_id, 0) == ("done", None)


async def test_the_result_of_a_long_script_survives_a_reload(
    long_home: ActionHome, hass: HomeAssistant
) -> None:
    home = long_home
    task_id = await home.add(SCRIPT)
    await home.done(task_id)
    await home.wait(11, background=False)
    await home.reload()
    assert home.outcome(task_id) == ("started", None)
    hass.bus.async_fire("go_on")
    await home.settle()
    assert home.outcome(task_id) == ("done", None)


async def test_a_script_that_ends_while_the_entry_is_unloaded(
    long_home: ActionHome, hass: HomeAssistant
) -> None:
    home = long_home
    task_id = await home.add(SCRIPT)
    await home.done(task_id)
    await home.wait(11, background=False)
    await hass.config_entries.async_unload(home.entry.entry_id)
    hass.bus.async_fire("go_on")
    await home.settle()
    await hass.config_entries.async_setup(home.entry.entry_id)
    await home.settle()
    assert home.outcome(task_id) == ("done", None)
    assert home.calls.count(("script", "reset_all")) == 1


async def test_a_script_that_the_stop_of_home_assistant_ends_has_no_known_result(
    long_home: ActionHome, hass: HomeAssistant
) -> None:
    """Such a script raises no error, so it must not count as done."""
    home = long_home
    task_id = await home.add(SCRIPT)
    await home.done(task_id)
    await home.wait(11, background=False)
    hass.set_state(CoreState.stopping)
    hass.bus.async_fire("go_on")
    await home.settle()
    assert home.outcome(task_id) == ("started", None)
    assert home.finished() == []
    hass.set_state(CoreState.running)
    await home.restart()
    assert home.outcome(task_id) == ("failed", "interrupted")
    assert home.calls.count(("script", "reset_all")) == 1


async def test_a_result_waits_if_the_store_closes_during_its_save(
    long_home: ActionHome, hass: HomeAssistant
) -> None:
    """The unload of the entry closes the store while the script still runs."""
    home = long_home
    task_id = await home.add(SCRIPT)
    await home.done(task_id)
    await home.wait(11, background=False)
    with patch.object(
        home.store, "async_finish_action", side_effect=models.StoreClosedError
    ) as save:
        hass.bus.async_fire("go_on")
        await home.settle()
    assert save.await_count == 1
    assert home.outcome(task_id) == ("started", None)
    await home.reload()
    assert home.outcome(task_id) == ("done", None)
    assert [data["result"] for data in home.finished()] == ["done"]


async def test_a_script_that_a_user_renames_during_its_run(
    long_home: ActionHome, hass: HomeAssistant
) -> None:
    home = long_home
    task_id = await home.add(SCRIPT)
    await home.done(task_id)
    await home.wait(11, background=False)
    new = "script.reset_everything"
    er.async_get(hass).async_update_entity(SCRIPT, new_entity_id=new)
    await home.settle(background=False)
    hass.bus.async_fire("go_on")
    await home.settle()
    assert home.outcome(task_id) == ("done", None)
    result = home.result(task_id)
    assert result is not None and result["entity_id"] == new


async def test_undo_during_a_long_script_keeps_no_result(
    long_home: ActionHome, hass: HomeAssistant
) -> None:
    home = long_home
    task_id = await home.add(SCRIPT)
    ts = await home.done(task_id)
    await home.wait(11, background=False)
    await home.undo(task_id, ts)
    hass.bus.async_fire("go_on")
    await home.settle()
    assert home.entries(task_id) == []
    assert home.finished() == []


async def test_a_script_that_completes_the_task_in_its_own_run_can_be_the_action(
    hass: HomeAssistant, hk
) -> None:
    """A script that a person started, and that is active 10 seconds later.

    Home Assistant refuses a script that is in the stack of its caller. The run has a
    stack of its own, so a queued script runs again.
    """
    home = ActionHome(hass, hk)
    step = _call(f"{DOMAIN}.complete_task", task_id="Clean the filter")
    await home.set_up_helpers(
        {"reset_all": {"mode": "queued", "sequence": [step, {"delay": 12}]}}
    )
    task_id = await home.add(SCRIPT)
    await hass.services.async_call("script", "turn_on", {"entity_id": SCRIPT})
    await home.settle(background=False)
    for _ in range(4):
        await home.wait(13, background=False)
    await home.settle()
    assert home.outcome(task_id, 0) == ("done", None)


# ── Reload and restart ───────────────────────────────────────────────────────
async def test_a_run_that_waits_survives_a_reload(home: ActionHome) -> None:
    task_id = await home.add()
    await home.done(task_id)
    await home.reload()
    assert home.calls == []
    await home.wait(11)
    await home.wait(60)
    assert home.calls == [TURN_OFF]
    assert home.outcome(task_id) == ("done", None)


async def test_a_run_that_waits_survives_a_short_restart(home: ActionHome) -> None:
    task_id = await home.add()
    await home.done(task_id)
    await home.restart()
    await home.wait(11)
    assert home.calls == [TURN_OFF]


def _stored(state: str, *, minutes_ago: float) -> dict[str, Any]:
    now = dt_util.now()
    at = (now - timedelta(minutes=minutes_ago)).isoformat()
    task = models.build_task(
        {"name": "x", "interval": 30, "completion_action": {"entity_id": HELPER}}
        | {"unit": "days"},
        now=now,
    )
    result = {"entity_id": HELPER, "state": state, "at": at, "context_id": "run"}
    task["completions"] = [{"ts": at, "action_result": result}]
    return task


@pytest.mark.parametrize(
    ("state", "minutes_ago", "outcome", "calls"),
    [
        ("waiting", 4, ("done", None), [TURN_OFF]),
        ("waiting", 6, ("failed", "interrupted"), []),
        ("started", 1, ("failed", "interrupted"), []),
        ("started", 600, ("failed", "interrupted"), []),
        ("done", 1, ("done", None), []),
        ("failed", 1, ("failed", None), []),
    ],
)
async def test_what_a_restart_does(
    home: ActionHome, state, minutes_ago, outcome, calls
) -> None:
    """A late run does not start, and a started run never starts again."""
    task = _stored(state, minutes_ago=minutes_ago)
    home.store.get_tasks()[task["id"]] = task
    await home.store.async_persist()
    await home.restart()
    await home.wait(1)
    assert home.outcome(task["id"]) == outcome
    assert home.calls == calls
    events = [e["error"] for e in home.finished()]
    assert events == ([] if state in ("done", "failed") else [outcome[1]])


async def test_a_run_waits_until_home_assistant_has_started(
    home: ActionHome, hass: HomeAssistant
) -> None:
    from homeassistant.const import EVENT_HOMEASSISTANT_STARTED

    task = _stored("waiting", minutes_ago=1)
    home.store.get_tasks()[task["id"]] = task
    await home.store.async_persist()
    await hass.config_entries.async_unload(home.entry.entry_id)
    hass.set_state(CoreState.starting)
    await hass.config_entries.async_setup(home.entry.entry_id)
    await home.wait(30)
    assert home.calls == []
    hass.set_state(CoreState.running)
    hass.bus.async_fire(EVENT_HOMEASSISTANT_STARTED)
    await home.settle()
    await home.wait(1)
    assert home.calls == [TURN_OFF]


async def test_the_start_is_in_the_file_before_the_call(
    home: ActionHome, hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    """A stop during the call must not make the run start 2 times."""
    seen: list[str] = []
    gate = asyncio.Event()

    async def probe(_call: Any) -> None:
        (task,) = hass_storage["home_keeper"]["data"]["tasks"].values()
        seen.append(task["completions"][0]["action_result"]["state"])
        gate.set()

    hass.services.async_register("input_boolean", "turn_off", probe)
    task_id = await home.add()
    await home.done(task_id)
    await home.wait(11)
    assert gate.is_set()
    assert seen == ["started"]


async def test_a_user_who_is_not_an_administrator_starts_it(
    home: ActionHome, hass: HomeAssistant, hass_read_only_user
) -> None:
    """Each signed-in user can complete a task and start its action."""
    task_id = await home.add()
    await hass.services.async_call(
        DOMAIN,
        "complete_task",
        {"task_id": task_id},
        blocking=True,
        context=Context(user_id=hass_read_only_user.id),
    )
    await home.wait(11)
    assert home.outcome(task_id) == ("done", None)


async def test_the_same_completion_again_starts_nothing(home: ActionHome) -> None:
    """An automation that runs 2 times sends the same date 2 times."""
    task_id = await home.add(INPUT_BUTTON)
    ts = "2026-01-02T10:00:00+00:00"
    await home.done(task_id, completed_at=ts)
    await home.wait(11)
    first = home.result(task_id)
    assert first is not None
    await home.done(task_id, completed_at=ts)
    await home.wait(11)
    assert len(home.entries(task_id)) == 1
    assert home.calls == [("input_button", "press")]
    assert home.result(task_id) == first


# ── A script that ends before its last step ──────────────────────────────────
_OFF = {"action": "input_boolean.turn_off", "target": {"entity_id": HELPER}}
_FALSE = {"condition": "template", "value_template": "{{ false }}"}
_TRUE = {"condition": "template", "value_template": "{{ true }}"}
_WAIT = {"wait_template": "{{ false }}", "timeout": 0.01, "continue_on_timeout": False}


@pytest.mark.parametrize(
    ("step", "expected", "message"),
    [
        ({"stop": "Pump is off", "error": True}, ("failed", "stopped"), "Pump is off"),
        (_WAIT, ("failed", "stopped"), None),
        ({"stop": "Nothing to do"}, ("done", None), None),
        (_FALSE, ("done", None), None),
        ({"condition": "and", "conditions": [_TRUE, _FALSE]}, ("done", None), None),
    ],
)
async def test_a_script_that_ends_before_its_last_step(
    hass: HomeAssistant, hk, step, expected, message
) -> None:
    """Home Assistant raises no error for these. The trace of the script tells it."""
    home = ActionHome(hass, hk)
    await home.set_up_helpers({"reset_all": {"sequence": [step, _OFF]}})
    task_id = await home.add(SCRIPT)
    await home.done(task_id)
    await home.wait(11, background=False)
    await asyncio.sleep(0.05)
    await home.settle()
    assert home.state(HELPER) == "on"
    assert home.outcome(task_id) == expected
    result = home.result(task_id)
    assert result is not None
    assert result.get("message") == message


async def test_a_script_that_a_user_stops_is_a_failure(hass: HomeAssistant, hk) -> None:
    home = ActionHome(hass, hk)
    await home.set_up_helpers({"reset_all": {"sequence": [{"delay": 1000}, _OFF]}})
    task_id = await home.add(SCRIPT)
    await home.done(task_id)
    await home.wait(11, background=False)
    assert home.outcome(task_id) == ("started", None)
    await hass.services.async_call("script", "turn_off", {"entity_id": SCRIPT})
    await home.settle()
    assert home.outcome(task_id) == ("failed", "stopped")


async def test_a_script_that_a_user_stops_in_its_queue_is_a_failure(
    hass: HomeAssistant, hk
) -> None:
    home = ActionHome(hass, hk)
    await home.set_up_helpers(
        {"reset_all": {"mode": "queued", "sequence": [{"delay": 1000}, _OFF]}}
    )
    task_id = await home.add(SCRIPT)
    # The first run of the script waits, so no step here can wait for all tasks.
    first = asyncio.create_task(
        hass.services.async_call("script", "reset_all", {}, blocking=True)
    )
    await asyncio.sleep(0.05)
    data = {"task_id": task_id}
    await hass.services.async_call(DOMAIN, "complete_task", data, blocking=True)
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=11))
    await asyncio.sleep(0.05)
    assert home.outcome(task_id) == ("started", None)
    await hass.services.async_call("script", "turn_off", {"entity_id": SCRIPT})
    await first
    await home.settle()
    assert home.outcome(task_id) == ("failed", "stopped")
    assert [data["error"] for data in home.finished()] == ["stopped"]


@pytest.mark.parametrize("has_entry", [True, False])
async def test_an_import_cannot_choose_an_entity_of_home_keeper(
    home: ActionHome, hass: HomeAssistant, has_entry: bool
) -> None:
    """Also an entity that no entry owns any more, as the form does."""
    entry = home.entry if has_entry else None
    own = er.async_get(hass).async_get_or_create(
        "button", DOMAIN, "own", config_entry=entry
    )
    task = {
        "name": "Clean the filter",
        "interval": 30,
        "unit": "days",
        "completion_action": {"entity_id": own.entity_id},
    }
    document = {"home_keeper": {"format": 1}, "tasks": [task]}
    report = await home.call("import_data", response=True, document=document)
    problems = [p for p in report["problems"] if p["severity"] == "error"]
    assert [p["path"] for p in problems] == ["tasks[0].completion_action"]
    assert home.store.get_tasks() == {}
