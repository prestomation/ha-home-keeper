"""Each way to complete a task clears its steps (#658), against a real HA container.

Every test makes a task with 2 steps, checks the first one, and completes the task a
different way. The checks must be clear after it, and the history entry must keep which
step was checked. The panel and the card both use the websocket command.
"""

from __future__ import annotations

import time
import uuid

import pytest
from conftest import HA_URL, call_service
from ha_registry import entity_registry, find_device, ws_command, ws_send

FLAG = "input_boolean.hk_demo_flag"
TANK = "binary_sensor.hk_demo_water_tank_low"
SYNC_LIST = "todo.family_chores"
OWN_LIST = "todo.home_keeper_tasks"
STUB_DOMAIN = "home_keeper_battery_notes"
STUB_DEVICE_KEY = "e2e_battery_device"


def _task(ha, task_id):
    resp = call_service(ha, "home_keeper", "list_tasks", {}, return_response=True)
    tasks = resp.get("service_response", resp)["tasks"]
    return next((t for t in tasks if t["id"] == task_id), None)


def _poll(fn, timeout=60):
    """The first truthy *fn()*. A read right after a settings change can fail."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if value := fn():
                return value
        except Exception:
            pass
        time.sleep(0.5)
    return None


def _ws(ha, **payload):
    token = ha.headers["Authorization"].split(" ", 1)[1]
    reply = ws_send(token, payload)
    assert reply.get("success"), reply
    return reply["result"]


@pytest.fixture
def make(ha):
    """Make tasks with 2 steps, the first one checked. They go when the test ends."""
    made = []

    def _make(*, checked=(True, False), **over):
        data = {
            "name": f"Steps {uuid.uuid4().hex[:8]}",
            "recurrence_type": "floating",
            "interval": 1,
            "unit": "months",
            "steps": [
                {"text": "Drain the hose"},
                {"text": "Cover the pump"},
            ],
            **over,
        }
        resp = call_service(ha, "home_keeper", "add_task", data, return_response=True)
        task_id = resp.get("service_response", resp)["task_id"]
        made.append(task_id)
        call_service(
            ha,
            "home_keeper",
            "check_step",
            {"task_id": task_id, "step_id": "Drain the hose", "done": True},
        )
        task = _task(ha, task_id)
        assert [s["done"] for s in task["steps"]] == list(checked)
        return task

    yield _make
    for task_id in made:
        call_service(ha, "home_keeper", "delete_task", {"task_id": task_id})


def _assert_cleared(ha, task, log="completions"):
    after = _poll(lambda: (t := _task(ha, task["id"])) and t[log] and t)
    assert after, f"nothing in {log}"
    assert [s["done"] for s in after["steps"]] == [False, False]
    assert len(after[log]) == 1
    assert after[log][0]["steps_checked"] == [task["steps"][0]["id"]]
    assert after[log][0]["steps_total"] == 2
    return after


def test_the_service(ha, make):
    task = make()
    call_service(ha, "home_keeper", "complete_task", {"task_id": task["id"]})
    after = _assert_cleared(ha, task)

    # Undo puts the check back, and keeps one that came after the Done.
    call_service(
        ha,
        "home_keeper",
        "check_step",
        {"task_id": task["id"], "step_id": "Cover the pump", "done": True},
    )
    call_service(
        ha,
        "home_keeper",
        "delete_completion",
        {"task_id": task["id"], "ts": after["completions"][0]["ts"]},
    )
    assert [s["done"] for s in _task(ha, task["id"])["steps"]] == [True, True]


def test_a_skip(ha, make):
    task = make()
    call_service(ha, "home_keeper", "skip_task", {"task_id": task["id"]})
    _assert_cleared(ha, task, "skips")


def test_the_panel_and_the_card(ha, make):
    task = make()
    second = task["steps"][1]["id"]
    check = {"task_id": task["id"], "step_id": second}
    for done in (True, False):
        result = _ws(ha, type="home_keeper/check_step", done=done, **check)
        assert result["task"]["steps"][1]["done"] is done
    _ws(ha, type="home_keeper/complete_task", task_id=task["id"])
    _assert_cleared(ha, task)


def test_the_to_do_list(ha, make):
    task = make()
    item = {"entity_id": OWN_LIST, "item": task["id"], "status": "completed"}
    call_service(ha, "todo", "update_item", item)
    _assert_cleared(ha, task)


def test_the_button_on_the_device_page(ha, make):
    device = find_device(ha, STUB_DOMAIN, STUB_DEVICE_KEY)
    assert device, "the stub device is missing"
    task = make(device_id=device["id"])
    unique_id = f"home_keeper_{task['id']}_done"
    button = _poll(
        lambda: next(
            (e for e in entity_registry(ha) if e.get("unique_id") == unique_id), None
        )
    )
    assert button, "the task has no Mark done button"
    entity_id = button["entity_id"]
    assert _poll(lambda: ha.get(f"{HA_URL}/api/states/{entity_id}").ok)
    call_service(ha, "button", "press", {"entity_id": entity_id})
    _assert_cleared(ha, task)


def test_a_tag_scan(ha, make):
    tag = f"hk-itest-steps-{uuid.uuid4().hex[:8]}"
    task = make(tag_id=tag)
    r = ha.post(f"{HA_URL}/api/events/tag_scanned", json={"tag_id": tag})
    r.raise_for_status()
    _assert_cleared(ha, task)


def test_a_button_in_a_notification(ha, make):
    task = make()
    action = f"home_keeper::complete::{task['id']}::steps::{task['next_due']}"
    r = ha.post(
        f"{HA_URL}/api/events/mobile_app_notification_action", json={"action": action}
    )
    r.raise_for_status()
    _assert_cleared(ha, task)


def test_a_group_through_done_and_undo(ha, make):
    texts = [("Roof", 0), ("Gutters", 1), ("Tiles", 1), ("Drain the hose", 0)]
    group = [{"text": text, "indent": indent} for text, indent in texts]
    task = make(steps=group, checked=[False, False, False, True])

    def check(step_id, done):
        data = {"task_id": task["id"], "step_id": step_id, "done": done}
        call_service(ha, "home_keeper", "check_step", data)
        return [s["done"] for s in _task(ha, task["id"])["steps"]]

    assert check("Roof", True) == [True, True, True, True]
    assert check("Tiles", False) == [False, True, False, True]
    assert check("Tiles", True) == [True, True, True, True]
    call_service(ha, "home_keeper", "complete_task", {"task_id": task["id"]})
    after = _task(ha, task["id"])
    assert [s["done"] for s in after["steps"]] == [False] * 4
    (entry,) = after["completions"]
    ids = [s["id"] for s in after["steps"]]
    assert entry["steps_checked"] == ids[1:]
    assert entry["steps_total"] == 3
    assert entry["steps_groups_checked"] == ids[:1]
    # The group loses its sub-steps, and the undo gives it the check that it showed.
    kept = [{"id": ids[0], "text": "Roof"}, {"id": ids[3], "text": "Drain the hose"}]
    data = {"task_id": task["id"], "steps": kept}
    call_service(ha, "home_keeper", "update_task", data)
    data = {"task_id": task["id"], "ts": entry["ts"]}
    call_service(ha, "home_keeper", "delete_completion", data)
    assert [s["done"] for s in _task(ha, task["id"])["steps"]] == [True, True]


def test_a_list_that_a_profile_syncs_to(ha, make):
    before = ws_command(ha, "home_keeper/get_options")["options"].get("profiles", [])
    label = f"steps_{uuid.uuid4().hex[:8]}"
    task = make(labels=[label])
    profile = {
        "id": label,
        "name": "Steps sync",
        "filter": {"status": "all", "labels": [label], "areas": [], "devices": []},
        "sync": {
            "entity_id": SYNC_LIST,
            "two_way": True,
            "vanish_as_completed": False,
        },
    }

    def item():
        resp = call_service(
            ha,
            "todo",
            "get_items",
            {"entity_id": SYNC_LIST, "status": ["needs_action"]},
            return_response=True,
        )
        items = resp.get("service_response", resp)[SYNC_LIST]["items"]
        return next((i for i in items if i["summary"] == task["name"]), None)

    call_service(ha, "home_keeper", "set_options", {"profiles": [*before, profile]})
    try:
        found = _poll(item)
        assert found, "the task is not on the synced list"
        assert "Drain the hose" not in (found.get("description") or "")
        # Let the pass that the add started bind the line's uid. Before that, a tick
        # completes nothing.
        time.sleep(5)
        done = {"item": found["uid"], "status": "completed"}
        call_service(ha, "todo", "update_item", {"entity_id": SYNC_LIST, **done})
        _assert_cleared(ha, task)
        # Let the pass that completed the task end. The save below reloads the entry,
        # and a pass that still saves then logs an error.
        time.sleep(5)
    finally:
        call_service(ha, "home_keeper", "set_options", {"profiles": before})
        _poll(lambda: item() is None, timeout=30)
        call_service(ha, "todo", "remove_completed_items", {"entity_id": SYNC_LIST})


def test_a_sensor_that_recovers(ha, make):
    def flag(on):
        service = "turn_on" if on else "turn_off"
        call_service(ha, "input_boolean", service, {"entity_id": FLAG})

    flag(False)
    try:
        sensor = {"entity_id": TANK, "mode": "state", "state": "on"}
        task = make(
            recurrence_type="sensor", sensor={**sensor, "clear_on_recover": True}
        )
        flag(True)
        assert _poll(lambda: _task(ha, task["id"])["next_due"])
        flag(False)
        _assert_cleared(ha, task)
    finally:
        flag(False)
