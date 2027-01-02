"""The built-in profile "All tasks" and use tasks in a profile, against Home Assistant.

``todo.home_keeper_tasks`` reads the tasks itself, and the built-in profile selects
tasks through the profile filter. These tests hold the 2 to the same set of tasks.
"""

import time
import uuid

import pytest
from conftest import call_service, get_state
from ha_registry import entity_registry, ws_command, ws_send
from test_admin_gates import non_admin, non_admin_token  # noqa: F401

BUILT_IN_ID = "home_keeper_all_tasks"
TODO = "todo.home_keeper_tasks"
LIST = "todo.family_chores"
RUN = uuid.uuid4().hex[:8]
ALL = {"status": "all", "labels": [], "areas": [], "devices": []}


def _response(resp):
    return resp.get("service_response", resp)


def _profiles(session):
    return _response(
        call_service(session, "home_keeper", "list_profiles", {}, return_response=True)
    )["profiles"]


def _tasks(ha):
    return _response(
        call_service(ha, "home_keeper", "list_tasks", {}, return_response=True)
    )["tasks"]


def _items(ha, entity_id):
    data = {"entity_id": entity_id, "status": ["needs_action"]}
    body = _response(call_service(ha, "todo", "get_items", data, return_response=True))
    return body[entity_id]["items"]


def _poll(fn, timeout=40):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if value := fn():
            return value
        time.sleep(0.5)
    return None


@pytest.fixture
def clean_options(ha):
    yield
    call_service(
        ha, "home_keeper", "set_options", {"profiles": [], "notifications": []}
    )


@pytest.fixture
def use_task(ha):
    """A use task, made by an appliance with a counted wear item."""
    name = f"Profile washer {RUN}"
    call_service(
        ha,
        "home_keeper",
        "add_asset",
        {
            "name": name,
            "parts": [
                {
                    "name": f"Drum {uuid.uuid4().hex[:6]}",
                    "type": "wear",
                    "replace_interval": 50,
                    "replace_unit": "uses",
                }
            ],
        },
    )
    resp = call_service(ha, "home_keeper", "list_assets", {}, return_response=True)
    asset = next(a for a in _response(resp)["assets"] if a["name"] == name)

    def find():
        return next(
            (
                t
                for t in _tasks(ha)
                if t["recurrence_type"] == "use"
                and t["source"]["part"]["asset_id"] == asset["id"]
            ),
            None,
        )

    yield _poll(find)
    call_service(ha, "home_keeper", "delete_asset", {"asset_id": asset["id"]})


def test_every_reader_gets_the_built_in_profile_first(ha, non_admin, non_admin_token):  # noqa: F811
    token = ha.headers["Authorization"].split(" ", 1)[1]
    panel = ws_command(ha, "home_keeper/get_options")["options"]["profiles"]
    lists = [panel, _profiles(ha), _profiles(non_admin)]
    for reader in (token, non_admin_token):
        reply = ws_send(reader, {"type": "home_keeper/get_profiles"})
        lists.append(reply["result"]["profiles"])
    for listed in lists:
        assert listed[0]["id"] == BUILT_IN_ID
        assert listed[0]["name"] == "All tasks"
        assert listed[0]["sync"]["entity_id"] == TODO
        assert [p["id"] for p in listed].count(BUILT_IN_ID) == 1


def test_a_save_cannot_delete_change_or_store_the_built_in_profile(ha, clean_options):
    before = _profiles(ha)[0]
    changed = {**before, "name": "Hacked", "filter": {"status": "overdue"}}
    for sent in ([], [changed]):
        call_service(ha, "home_keeper", "set_options", {"profiles": sent})
        assert _profiles(ha) == [before]
    data = {"include": ["settings"]}
    export = _response(
        call_service(ha, "home_keeper", "export_data", data, return_response=True)
    )
    assert export["document"]["profiles"] == []
    # No count sensor either: ``sensor.home_keeper_tasks`` counts every task.
    uids = {e.get("unique_id") for e in entity_registry(ha)}
    assert f"home_keeper_profile_{BUILT_IN_ID}_tasks" not in uids


def test_the_built_in_filter_selects_the_tasks_of_the_to_do_list(
    ha, use_task, clean_options
):
    """A copy of the built-in filter counts exactly the items of the list."""
    copy = {"id": "it_copy", "name": f"Copy {RUN}"}
    call_service(
        ha,
        "home_keeper",
        "set_options",
        {"profiles": [{**copy, "filter": _profiles(ha)[0]["filter"]}]},
    )
    uid = "home_keeper_profile_it_copy_tasks"
    entry = _poll(
        lambda: next((e for e in entity_registry(ha) if e["unique_id"] == uid), None)
    )
    assert entry
    items = _items(ha, TODO)
    assert use_task["id"] in {i["uid"] for i in items}

    def same():
        state = get_state(ha, entry["entity_id"])
        return state and state["state"] == str(len(_items(ha, TODO)))

    assert _poll(same), (get_state(ha, entry["entity_id"]), len(items))


def test_a_notification_with_the_built_in_profile_sends_dated_tasks(ha, use_task):
    resp = call_service(
        ha,
        "home_keeper",
        "notify",
        {"profile": BUILT_IN_ID, "target": "persistent_notification"},
        return_response=True,
    )
    dated = [t for t in _tasks(ha) if t["enabled"] and t["next_due"]]
    assert _response(resp)["matched"] == len(dated)


def test_a_use_task_syncs_to_a_list_and_a_tick_counts_a_use(
    ha, use_task, clean_options
):
    """The item has no date, and it comes back after the tick for the next use."""
    name = use_task["name"]
    asset_device = use_task["device_id"]
    profile = {
        "id": "it_use_sync",
        "name": f"Use sync {RUN}",
        "filter": {**ALL, "devices": [asset_device], "include_use_tasks": True},
        "sync": {"entity_id": LIST, "two_way": True, "vanish_as_completed": False},
    }

    def item():
        return next((i for i in _items(ha, LIST) if i["summary"] == name), None)

    call_service(ha, "home_keeper", "set_options", {"profiles": [profile]})
    first = _poll(item)
    assert first and not first.get("due"), first
    time.sleep(3)  # a second pass must not add the item again
    assert [i["summary"] for i in _items(ha, LIST)].count(name) == 1

    call_service(
        ha,
        "todo",
        "update_item",
        {"entity_id": LIST, "item": first["uid"], "status": "completed"},
    )

    def counted():
        task = next(t for t in _tasks(ha) if t["id"] == use_task["id"])
        return len(task["completions"]) == 1

    assert _poll(counted)
    again = _poll(lambda: (i := item()) and i["uid"] != first["uid"] and i)
    assert again, "the use task should be on the list for the next use"
    call_service(ha, "home_keeper", "set_options", {"profiles": []})
    assert _poll(lambda: item() is None), "a deleted profile takes its items off"
