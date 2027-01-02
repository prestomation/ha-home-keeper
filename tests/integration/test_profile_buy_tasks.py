"""Buy tasks on the to-do list of a profile, against real to-do lists.

2 lists are in the fixture: the shopping list and ``todo.family_chores``. A buy task can
be on both, and a tick on 1 of them restocks the part 1 time.
"""

import time

import pytest
import yaml
from conftest import call_service
from test_admin_gates import non_admin, non_admin_token  # noqa: F401
from test_built_in_profile import _poll, _profiles, _response, _tasks
from test_transfer import _import

SHOP = "todo.shopping_list"
CHORES = "todo.family_chores"
PART = "Profile cartridge"
LINE = f"Buy {PART} (×4)"
PID = "it_buy_sync"


def _items(ha, entity_id):
    """The lines of the part on a list, whatever their text style or status."""
    data = {"entity_id": entity_id, "status": ["needs_action", "completed"]}
    body = _response(call_service(ha, "todo", "get_items", data, return_response=True))
    return [item for item in body[entity_id]["items"] if PART in item["summary"]]


def _open(ha, entity_id):
    return [i["summary"] for i in _items(ha, entity_id) if i["status"] != "completed"]


def _set(ha, **options):
    call_service(ha, "home_keeper", "set_options", options)


def _profile(entity_id=CHORES, *, filt=None, **sync):
    return {
        "id": PID,
        "name": "Buy sync",
        "filter": {"status": "all", **(filt or {})},
        "sync": {"entity_id": entity_id, "include_buy_tasks": True, **sync},
    }


@pytest.fixture
def low_part(ha):
    """A function that makes the part low. The fixture cleans up what the test made."""
    name = "Profile buy appliance"
    part = {
        "name": PART,
        "type": "consumable",
        "stock": 2,
        "reorder_at": 1,
        "create_buy_task": True,
        "restock_quantity": 4,
    }
    call_service(ha, "home_keeper", "add_asset", {"name": name, "parts": [part]})

    def asset():
        resp = call_service(ha, "home_keeper", "list_assets", {}, return_response=True)
        return next(a for a in _response(resp)["assets"] if a["name"] == name)

    made = asset()
    ids = {"asset_id": made["id"], "part_id": made["parts"][0]["id"]}

    def use_one():
        call_service(ha, "home_keeper", "adjust_part_stock", {**ids, "delta": -1})
        return lambda: asset()["parts"][0]["stock"]

    yield use_one
    _set(ha, profiles=[], notifications=[], shopping_list_entity="")
    call_service(ha, "home_keeper", "delete_asset", {"asset_id": made["id"]})
    for entity_id in (SHOP, CHORES):
        if left := [item["uid"] for item in _items(ha, entity_id)]:
            data = {"entity_id": entity_id, "item": left}
            call_service(ha, "todo", "remove_item", data)


def test_a_tick_on_1_of_2_lists_restocks_once_and_ticks_the_other(ha, low_part):
    _set(ha, shopping_list_entity=SHOP, profiles=[_profile(line_style="product_only")])
    stock = low_part()
    assert _poll(lambda: _open(ha, SHOP) == [LINE])
    assert _poll(lambda: _open(ha, CHORES) == [PART])
    # A tick on an item with no uid does not count; the next pass reads the uid.
    time.sleep(2)
    [item] = _items(ha, CHORES)
    assert item["description"] == "×4"
    done = {"entity_id": CHORES, "item": item["uid"], "status": "completed"}
    call_service(ha, "todo", "update_item", done)
    assert _poll(lambda: stock() == 5), stock()
    assert _poll(lambda: [i["status"] for i in _items(ha, SHOP)] == ["completed"]), (
        _items(ha, SHOP)
    )
    time.sleep(3)
    assert stock() == 5
    assert _open(ha, SHOP) == [] and _open(ha, CHORES) == []


def test_a_list_that_both_use_has_the_line_once(ha, low_part):
    _set(ha, shopping_list_entity=SHOP)
    low_part()
    assert _poll(lambda: _open(ha, SHOP) == [LINE])
    uid = _items(ha, SHOP)[0]["uid"]
    # The list keeps its item when a profile starts to use it too.
    _set(ha, profiles=[_profile(SHOP, filt={"buy_tasks": "only"})])
    time.sleep(3)
    assert [i["uid"] for i in _items(ha, SHOP)] == [uid]
    # The shopping list goes off. The profile still wants the line.
    _set(ha, shopping_list_entity="")
    time.sleep(3)
    assert [i["uid"] for i in _items(ha, SHOP)] == [uid]
    _set(ha, profiles=[_profile("")])
    assert _poll(lambda: not _items(ha, SHOP)), "a sync that is off takes its line off"


def test_a_saved_profile_gets_no_buy_task_on_its_list(ha, low_part):
    profile = _profile(filt={"exclude_shopping": False})
    del profile["sync"]["include_buy_tasks"]
    _set(ha, profiles=[profile])
    low_part()
    assert _poll(lambda: any(PART in t["name"] for t in _tasks(ha)))
    time.sleep(3)
    assert _items(ha, CHORES) == []


def _matched(ha, **data):
    data["target"] = "persistent_notification"
    resp = call_service(ha, "home_keeper", "notify", data, return_response=True)
    return _response(resp)["matched"]


def test_a_saved_notification_keeps_a_profile_with_the_old_key(
    ha,
    low_part,
    non_admin,  # noqa: F811
    non_admin_token,  # noqa: F811
):
    low_part()
    assert _poll(lambda: any(PART in t["name"] for t in _tasks(ha)))
    note = {
        "id": "it_buy_note",
        "name": "Digest",
        "profile_id": PID,
        "targets": ["persistent_notification"],
    }
    _set(ha, profiles=[_profile("")], notifications=[note])
    everything = _matched(ha, notification="it_buy_note")
    _set(ha, profiles=[_profile("", filt={"exclude_shopping": True})])
    buys = sum(bool((t.get("source") or {}).get("buy")) for t in _tasks(ha))
    assert buys >= 1
    assert _matched(ha, notification="it_buy_note") == everything - buys
    for session in (ha, non_admin):
        filt = next(p for p in _profiles(session) if p["id"] == PID)["filter"]
        assert (filt["buy_tasks"], filt["exclude_shopping"]) == ("exclude", True)
    _set(ha, profiles=[_profile("", filt={"buy_tasks": "only"})])
    assert _matched(ha, profile=PID) == buys


def test_a_backup_from_an_older_version_imports_with_both_keys(ha, low_part):
    old = _profile("", filt={"exclude_shopping": True})
    del old["sync"]["include_buy_tasks"]
    document = {"home_keeper": {"format": 1}, "profiles": [old]}
    _import(ha, yaml.safe_dump(document), dry_run=False, include_settings=True)
    profile = next(p for p in _profiles(ha) if p["id"] == PID)
    assert profile["filter"]["buy_tasks"] == "exclude"
    assert profile["sync"]["include_buy_tasks"] is False
    assert profile["sync"]["line_style"] == "with_verb"


def _shopping(ha):
    return next(p for p in _profiles(ha) if p["id"] == "home_keeper_shopping")


def test_the_old_option_makes_the_shopping_profile(ha, low_part, non_admin):  # noqa: F811
    """The list works as before, and each user sees the profile."""
    _set(ha, shopping_list_entity=SHOP, shopping_line_style="product_only")
    stock = low_part()
    assert _poll(lambda: _open(ha, SHOP) == [f"{PART} (×4)"])
    [line] = _items(ha, SHOP)

    shopping = _shopping(ha)
    assert shopping["name"] == "Shopping"
    assert shopping["filter"]["buy_tasks"] == "only"
    assert shopping["sync"]["entity_id"] == SHOP
    assert shopping in _profiles(non_admin)

    # The same line gets the other text, and a tick buys the part.
    shopping["sync"]["line_style"] = "with_verb"
    _set(ha, profiles=[shopping])
    assert _poll(lambda: _open(ha, SHOP) == [LINE])
    assert [i["uid"] for i in _items(ha, SHOP)] == [line["uid"]]
    data = {"entity_id": SHOP, "item": line["uid"], "status": "completed"}
    call_service(ha, "todo", "update_item", data)
    assert _poll(lambda: stock() == 5)


def test_a_deleted_shopping_profile_takes_its_line_back(ha, low_part):
    """A profiles list alone keeps the profile. The cleared list deletes it."""
    _set(ha, shopping_list_entity=SHOP)
    low_part()
    assert _poll(lambda: _open(ha, SHOP) == [LINE])
    [line] = _items(ha, SHOP)
    shopping = _shopping(ha)
    _set(ha, profiles=[])
    assert _shopping(ha) == shopping
    assert _items(ha, SHOP) == [line]

    _set(ha, profiles=[], shopping_list_entity="")
    assert _poll(lambda: _items(ha, SHOP) == [])
    assert all(p["id"] != "home_keeper_shopping" for p in _profiles(ha))
