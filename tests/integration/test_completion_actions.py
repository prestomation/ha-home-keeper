"""The action after Done against a real Home Assistant (#660).

The nightly run does these tests on the Home Assistant beta too. So they find a
renamed action, a changed field or a helper that answers in a new way before a user
gets that release. Nothing here is a mock: a real entity of each kind, Done, 10
seconds, and the real state must change.
"""

import time
import uuid

import pytest
from conftest import HA_URL, call_service, get_state, poll_state
from ha_registry import ws_send

#: 10 seconds after Done, and time for the call and the save.
TIMEOUT = 40

FLAG = "input_boolean.hk_action_flag"
SCRIPT_FLAG = "input_boolean.hk_action_script_flag"
BUTTON = "button.hk_action_button"
INPUT_BUTTON = "input_button.hk_action_press"
COUNTER = "counter.hk_action_counter"
SCRIPT = "script.hk_action_script"
BROKEN_SCRIPT = "script.hk_action_broken_script"

#: The actions that Home Keeper calls.
SERVICES = ["button.press", "input_button.press", "input_boolean.turn_off"]
SERVICES += ["counter.reset", "script.hk_action_script"]


def _ws(ha, message):
    token = ha.headers["Authorization"].split(" ", 1)[1]
    reply = ws_send(token, message)
    assert reply.get("success"), reply
    return reply["result"]


def _task(ha, task_id):
    resp = call_service(ha, "home_keeper", "list_tasks", {}, return_response=True)
    tasks = resp.get("service_response", resp)["tasks"]
    return next(task for task in tasks if task["id"] == task_id)


def _wait(read, accept, what):
    deadline = time.monotonic() + TIMEOUT
    seen = None
    while time.monotonic() < deadline:
        if accept(seen := read()):
            return seen
        time.sleep(1)
    raise TimeoutError(f"{what}. Last seen: {seen}")


def _result(ha, task_id):
    """Wait for the last state of the newest run."""

    def read():
        completions = _task(ha, task_id)["completions"]
        return completions[-1].get("action_result") if completions else None

    return _wait(read, lambda r: r and r["state"] in ("done", "failed"), "no result")


def _notice(ha, task_id):
    issues = _ws(ha, {"type": "repairs/list_issues"})["issues"]
    wanted = f"completion_action_{task_id}"
    return next(
        (i for i in issues if (i["domain"], i["issue_id"]) == ("home_keeper", wanted)),
        None,
    )


@pytest.fixture
def add_task(ha):
    made = []

    def add(entity_id):
        data = {
            "name": f"Action {uuid.uuid4().hex[:6]}",
            "interval": 30,
            "unit": "days",
            "completion_action": {"entity_id": entity_id},
        }
        resp = call_service(ha, "home_keeper", "add_task", data, return_response=True)
        made.append(resp.get("service_response", resp)["task_id"])
        return made[-1]

    yield add
    for task_id in made:
        call_service(ha, "home_keeper", "delete_task", {"task_id": task_id})


def _done(ha, task_id):
    call_service(ha, "home_keeper", "complete_task", {"task_id": task_id})


def test_home_assistant_has_each_action(ha):
    domains = {
        d["domain"]: d["services"] for d in ha.get(f"{HA_URL}/api/services").json()
    }
    for name in SERVICES:
        domain, action = name.split(".")
        assert action in domains.get(domain, {}), f"{name} is gone"


@pytest.mark.parametrize(
    ("entity_id", "watched", "prepare", "expected"),
    [
        (FLAG, FLAG, ("input_boolean", "turn_on"), "off"),
        (COUNTER, COUNTER, ("counter", "increment"), "2"),
        (SCRIPT, SCRIPT_FLAG, ("input_boolean", "turn_on"), "off"),
        (BUTTON, BUTTON, None, None),
        (INPUT_BUTTON, INPUT_BUTTON, None, None),
    ],
    ids=["input_boolean", "counter", "script", "button", "input_button"],
)
def test_done_uses_the_real_entity(ha, add_task, entity_id, watched, prepare, expected):
    task_id = add_task(entity_id)
    if prepare:
        call_service(ha, *prepare, {"entity_id": watched})
    before = get_state(ha, watched)["state"]
    assert before != expected
    _done(ha, task_id)
    # Nothing happens at once: an undo must be able to stop it.
    time.sleep(3)
    assert get_state(ha, watched)["state"] == before
    poll_state(
        ha,
        watched,
        lambda s: s == expected if expected else s != before,
        timeout=TIMEOUT,
    )
    result = _result(ha, task_id)
    assert (result["state"], result.get("error")) == ("done", None)
    assert _notice(ha, task_id) is None


def test_undo_stops_it(ha, add_task):
    task_id = add_task(FLAG)
    call_service(ha, "input_boolean", "turn_on", {"entity_id": FLAG})
    _done(ha, task_id)
    ts = _task(ha, task_id)["completions"][-1]["ts"]
    call_service(ha, "home_keeper", "delete_completion", {"task_id": task_id, "ts": ts})
    time.sleep(15)
    assert get_state(ha, FLAG)["state"] == "on"


def test_a_script_with_an_unknown_action_fails_with_a_notice(ha, add_task):
    """Home Assistant shows nothing for this, so Home Keeper must."""
    task_id = add_task(BROKEN_SCRIPT)
    _done(ha, task_id)
    result = _result(ha, task_id)
    assert (result["state"], result["error"], result["message"]) == (
        "failed",
        "unknown_action",
        "hk_gone.no_such_action",
    )
    notice = _wait(lambda: _notice(ha, task_id), bool, "no notice")
    assert notice["translation_key"] == "completion_action_unknown_action"
    placeholders = notice["translation_placeholders"]
    assert placeholders["action"] == "hk_gone.no_such_action"
    assert placeholders["script_url"].endswith("/hk_action_broken_script")
    # Another choice repairs it.
    call_service(
        ha,
        "home_keeper",
        "update_task",
        {"task_id": task_id, "completion_action": {"entity_id": SCRIPT}},
    )
    assert _notice(ha, task_id) is None


def test_a_helper_that_a_user_deletes_fails_with_a_notice(ha, add_task):
    name = f"HK gone {uuid.uuid4().hex[:6]}"
    helper = _ws(ha, {"type": "input_boolean/create", "name": name})
    entity_id = f"input_boolean.{helper['id']}"
    poll_state(ha, entity_id, lambda s: s == "off")
    task_id = add_task(entity_id)
    _ws(ha, {"type": "input_boolean/delete", "input_boolean_id": helper["id"]})
    _done(ha, task_id)
    result = _result(ha, task_id)
    assert (result["state"], result["error"]) == ("failed", "missing")
    notice = _wait(lambda: _notice(ha, task_id), bool, "no notice")
    assert notice["translation_key"] == "completion_action_missing"
    assert notice["translation_placeholders"]["entity"] == entity_id
