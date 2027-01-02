"""Unit tests for the pure shopping-list mirror planner (``shopping.py``).

The planner decides, from three inputs — what we mirrored last pass, which
auto-buy reminders exist now, and what is actually on the to-do list — which
items to add, tick off, rename or remove, and which reminders the shopper has
already ticked off for us. Every branch is exercised here without a Home
Assistant runtime; ``shopping_sync.py`` (the driver that reads the list and
applies the plan) has its own suite.
"""

from datetime import datetime, timedelta, timezone

import hk_shopping as sh
import pytest

TARGET = "todo.shopping_list"
OTHER = "todo.groceries"
KEY = "asset1:part1"
NOW = datetime(2026, 6, 15, 9, 0, tzinfo=timezone(timedelta(hours=-4)))
ADDED = NOW.isoformat()


# ── fixtures ──────────────────────────────────────────────────────────────────


def _buy_task(tid="t1", name="Buy Anode rod", asset="asset1", part="part1", **extra):
    """A minted auto-buy reminder, open unless *extra* says otherwise."""
    return {
        "id": tid,
        "name": name,
        "recurrence_type": "one-off",
        "next_due": "2026-06-13T10:00:00-04:00",
        "last_completed": None,
        "source": {"buy": {"asset_id": asset, "part_id": part}},
        **extra,
    }


def _completed(task):
    """The same reminder after it was completed (a one-off goes dormant)."""
    return {**task, "next_due": None, "last_completed": "2026-06-14T09:00:00-04:00"}


def _assets(asset="asset1", part="part1", **part_fields):
    """The asset map holding the part a reminder points at."""
    return {
        asset: {
            "id": asset,
            "name": "Water heater",
            "parts": [{"id": part, "name": "Anode rod", **part_fields}],
        }
    }


def _item(summary="Buy Anode rod", uid="i1", status=sh.STATUS_NEEDS_ACTION):
    return {"uid": uid, "summary": summary, "status": status}


def _tracked(entity_id=TARGET, summary="Buy Anode rod", uid="i1", key=KEY):
    line = {"entity_id": entity_id, "summary": summary, "uid": uid, "task_id": "t1"}
    return {key: line}


def _on(desired, target):
    """*desired* as ``wanted_lines`` gives it for 1 list. No list wants nothing."""
    if not target:
        return {}
    return {key: {"entity_id": target, **want} for key, want in desired.items()}


def _plan_gone(*, tracked, **kwargs):
    """1 pass in which a line that is not on its list is absent long enough."""
    return sh.plan_sync(
        tracked=tracked, uptime=1000.0, absent=dict.fromkeys(tracked, 0.0), **kwargs
    )


def _plan_sync(*, desired, target, **kwargs):
    return _plan_gone(desired=_on(desired, target), **kwargs)


def _needs_pass(*, desired, target, **kwargs):
    return sh.needs_pass(desired=_on(desired, target), **kwargs)


def _plan(tracked=None, desired=None, items=None, target=TARGET, entity=None):
    """Run one pass. *items* is the target list's contents (None = unreadable)."""
    by_entity = {}
    if items is not None:
        by_entity[entity or target or TARGET] = items
    return _plan_sync(
        now=NOW,
        tracked=tracked or {},
        desired=desired or {},
        items_by_entity=by_entity,
        target=target,
    )


# ── normalize_target ──────────────────────────────────────────────────────────


def test_normalize_target_accepts_a_todo_entity_and_tidies_it():
    assert sh.normalize_target("  Todo.Shopping_List  ") == "todo.shopping_list"
    assert sh.normalize_target("todo.shopping_list") == "todo.shopping_list"


def test_normalize_target_rejects_everything_that_is_not_a_todo_entity():
    assert sh.normalize_target("") == ""
    assert sh.normalize_target("   ") == ""
    assert sh.normalize_target("sensor.shopping_list") == ""
    assert sh.normalize_target("todo.") == ""
    assert sh.normalize_target("shopping_list") == ""
    assert sh.normalize_target(None) == ""
    assert sh.normalize_target(42) == ""
    assert sh.normalize_target(["todo.shopping_list"]) == ""
    # An entity id is exactly domain.object_id — one dot, both halves filled.
    assert sh.normalize_target("todo.shopping.list") == ""
    assert sh.normalize_target(".shopping_list") == ""


# ── buy_tasks_by_part ─────────────────────────────────────────────────────────


def test_buy_tasks_by_part_indexes_only_buy_reminders():
    # The unrelated tasks come first on purpose: skipping one must not stop the
    # walk before it reaches the reminder.
    tasks = {
        "t2": {"id": "t2", "name": "Replace filter", "source": {"part": {}}},
        "t3": {"id": "t3", "name": "Vacuum"},
        "t4": _buy_task(tid="t4", name="", asset="a9", part="p9"),
        "stored-under-something-else": _buy_task(tid="t1"),
    }
    indexed = sh.buy_tasks_by_part(tasks)
    assert indexed == {
        KEY: {
            "task_id": "t1",
            "name": "Buy Anode rod",
            "amount": "",
            "completed": False,
        }
    }


def test_buy_tasks_by_part_marks_a_completed_reminder():
    indexed = sh.buy_tasks_by_part({"t1": _completed(_buy_task())})
    assert indexed[KEY]["completed"] is True


def test_buy_tasks_by_part_skips_a_nameless_reminder():
    # An empty summary is not something a to-do list can hold.
    assert sh.buy_tasks_by_part({"t1": _buy_task(name="   ")}) == {}
    assert sh.buy_tasks_by_part({"t1": _buy_task(name="")}) == {}


def test_buy_tasks_by_part_tidies_the_summary_it_will_put_on_the_list():
    indexed = sh.buy_tasks_by_part({"t1": _buy_task(name="  Buy Anode rod  ")})
    assert indexed[KEY]["name"] == "Buy Anode rod"


def test_the_line_carries_the_amount_a_measured_part_wants():
    # The reported case: a part kept in millilitres should say how many to buy,
    # not just name itself.
    indexed = sh.buy_tasks_by_part(
        {"t1": _buy_task()}, _assets(stock_unit="ml", restock_quantity=500)
    )
    assert sh.line_for(indexed[KEY]) == ("Buy Anode rod (500 ml)", None)


def test_the_line_carries_a_multiplier_when_a_part_restocks_several():
    indexed = sh.buy_tasks_by_part({"t1": _buy_task()}, _assets(restock_quantity=3))
    assert sh.line_for(indexed[KEY]) == ("Buy Anode rod (×3)", None)


@pytest.mark.parametrize(
    "assets",
    [
        # One plain spare says nothing — the common line is unchanged.
        _assets(restock_quantity=1),
        _assets(),
        # Neither does a part the reminder can no longer reach: the reconciler is
        # about to retire it, and a line briefly missing its amount beats a raise.
        _assets(asset="somewhere-else"),
        _assets(part="some-other-part"),
        {},
        None,
    ],
)
def test_the_line_stays_a_plain_name_when_there_is_no_amount_to_add(assets):
    indexed = sh.buy_tasks_by_part({"t1": _buy_task()}, assets)
    assert sh.line_for(indexed[KEY]) == ("Buy Anode rod", None)


def test_the_amount_lands_inside_the_tidied_name():
    indexed = sh.buy_tasks_by_part(
        {"t1": _buy_task(name="  Buy Anode rod  ")}, _assets(stock_unit="ml")
    )
    assert sh.line_for(indexed[KEY]) == ("Buy Anode rod (1 ml)", None)


def test_buy_tasks_by_part_falls_back_to_the_map_key_for_a_task_without_an_id():
    task = _buy_task()
    del task["id"]
    assert (
        sh.buy_tasks_by_part({"stored-under": task})[KEY]["task_id"] == "stored-under"
    )


def test_buy_tasks_by_part_keeps_the_first_of_two_open_reminders():
    tasks = {"a": _buy_task(tid="a"), "b": _buy_task(tid="b")}
    assert sh.buy_tasks_by_part(tasks)[KEY]["task_id"] == "a"


def test_buy_tasks_by_part_prefers_the_open_reminder_for_a_part():
    tasks = {
        "done": _completed(_buy_task(tid="done")),
        "open": _buy_task(tid="open"),
    }
    assert sh.buy_tasks_by_part(tasks)[KEY]["task_id"] == "open"
    # …whichever order storage happens to hand them over in.
    assert sh.buy_tasks_by_part(dict(reversed(tasks.items())))[KEY]["task_id"] == "open"


def test_buy_tasks_by_part_ignores_a_malformed_buy_source():
    tasks = {"t1": {"id": "t1", "name": "Buy X", "source": {"buy": {"asset_id": "a"}}}}
    assert sh.buy_tasks_by_part(tasks) == {}


# ── normalize_items ───────────────────────────────────────────────────────────


def test_normalize_items_reads_the_service_response():
    response = {TARGET: {"items": [_item(), "junk"]}}
    assert sh.normalize_items(response, TARGET) == [_item()]


def test_normalize_items_returns_none_for_anything_unreadable():
    # None means "we could not see this list", which is not the same as "empty".
    assert sh.normalize_items(None, TARGET) is None
    assert sh.normalize_items({}, TARGET) is None
    assert sh.normalize_items({TARGET: []}, TARGET) is None
    assert sh.normalize_items({TARGET: {}}, TARGET) is None
    assert sh.normalize_items({OTHER: {"items": []}}, TARGET) is None
    assert sh.normalize_items({TARGET: {"items": []}}, TARGET) == []


# ── adding ────────────────────────────────────────────────────────────────────


def test_an_open_reminder_is_added_to_the_target_list():
    plan = _plan(desired=sh.buy_tasks_by_part({"t1": _buy_task()}), items=[])
    assert plan.add == [sh.AddOp(KEY, TARGET, "Buy Anode rod")]
    assert plan.tracked == {
        KEY: {
            "entity_id": TARGET,
            "summary": "Buy Anode rod",
            "uid": None,
            "task_id": "t1",
            "added_at": ADDED,
        }
    }
    assert plan.update == [] and plan.remove == [] and plan.complete == []


def test_a_reminder_already_completed_is_never_added():
    plan = _plan(
        desired=sh.buy_tasks_by_part({"t1": _completed(_buy_task())}), items=[]
    )
    assert plan.add == []
    assert plan.tracked == {}


def test_an_existing_matching_item_is_adopted_instead_of_duplicated():
    plan = _plan(
        desired=sh.buy_tasks_by_part({"t1": _buy_task()}),
        items=[_item(uid="theirs")],
    )
    assert plan.add == []
    assert plan.tracked == {
        KEY: {
            "entity_id": TARGET,
            "summary": "Buy Anode rod",
            "uid": "theirs",
            "task_id": "t1",
            "adopted": True,
        }
    }


# ── an adopted line is the shopper's ─────────────────────────────────────────


def _adopted(entity_id=TARGET, summary="Buy Anode rod", uid="theirs"):
    return {
        KEY: {
            "entity_id": entity_id,
            "summary": summary,
            "uid": uid,
            "task_id": "t1",
            "adopted": True,
        }
    }


def test_an_adopted_line_keeps_its_text_when_the_reminder_is_renamed():
    plan = _plan(
        tracked=_adopted(),
        desired=sh.buy_tasks_by_part({"t1": _buy_task(name="Buy Magnesium rod")}),
        items=[_item(uid="theirs")],
    )
    assert plan.update == [] and plan.remove == [] and plan.add == []
    assert plan.tracked == _adopted()


def test_an_adopted_line_stays_when_the_reminder_goes():
    plan = _plan(tracked=_adopted(), desired={}, items=[_item(uid="theirs")])
    assert plan.remove == [] and plan.update == []
    assert plan.tracked == {}


def test_an_adopted_line_is_not_ticked_off_when_the_reminder_completes():
    plan = _plan(
        tracked=_adopted(),
        desired=sh.buy_tasks_by_part({"t1": _completed(_buy_task())}),
        items=[_item(uid="theirs")],
    )
    assert plan.update == [] and plan.remove == [] and plan.add == []
    assert plan.tracked == {}


def test_an_adopted_line_stays_on_the_old_list_when_the_target_moves():
    plan = _plan(
        tracked=_adopted(),
        desired=sh.buy_tasks_by_part({"t1": _buy_task()}),
        items=[_item(uid="theirs")],
        target=OTHER,
        entity=TARGET,
    )
    assert plan.remove == [] and plan.update == [] and plan.add == []
    assert plan.tracked == {}


def test_an_adopted_line_is_let_go_when_the_mirror_is_switched_off():
    plan = _plan(
        tracked=_adopted(),
        desired=sh.buy_tasks_by_part({"t1": _buy_task()}),
        items=[_item(uid="theirs")],
        target="",
        entity=TARGET,
    )
    assert plan.remove == [] and plan.update == []
    assert plan.tracked == {}


def test_a_tick_on_an_adopted_line_still_buys_the_part():
    plan = _plan(
        tracked=_adopted(),
        desired=sh.buy_tasks_by_part({"t1": _buy_task()}),
        items=[_item(uid="theirs", status=sh.STATUS_COMPLETED)],
    )
    assert plan.complete == [sh.CompleteOp(KEY, "t1")]
    assert plan.update == [] and plan.remove == [] and plan.add == []


def test_an_adopted_line_binds_the_uid_it_resolves_to():
    plan = _plan(
        tracked=_adopted(uid=None),
        desired=sh.buy_tasks_by_part({"t1": _buy_task()}),
        items=[_item(uid="late")],
    )
    assert plan.tracked == _adopted(uid="late")


def test_a_ticked_off_lookalike_is_not_adopted():
    # Last week's "Buy Anode rod", already bought, must not stand in for this
    # week's reminder — that would leave the shopper nothing to buy.
    plan = _plan(
        desired=sh.buy_tasks_by_part({"t1": _buy_task()}),
        items=[_item(uid="old", status=sh.STATUS_COMPLETED)],
    )
    assert plan.add == [sh.AddOp(KEY, TARGET, "Buy Anode rod")]


def test_two_reminders_reading_the_same_never_share_one_item():
    desired = sh.buy_tasks_by_part(
        {
            "t1": _buy_task(tid="t1", asset="a1", part="p1"),
            "t2": _buy_task(tid="t2", asset="a2", part="p2"),
        }
    )
    plan = _plan(desired=desired, items=[_item(uid="only")])
    assert len(plan.add) == 1
    adopted = [k for k, v in plan.tracked.items() if v["uid"] == "only"]
    assert len(adopted) == 1


def test_nothing_is_added_when_the_target_list_cannot_be_read():
    plan = _plan(desired=sh.buy_tasks_by_part({"t1": _buy_task()}), items=None)
    assert plan.add == []
    assert plan.tracked == {}


def test_nothing_is_added_when_no_list_is_configured():
    plan = _plan(desired=sh.buy_tasks_by_part({"t1": _buy_task()}), target="", items=[])
    assert plan.add == []
    assert plan.tracked == {}


# ── keeping a mirrored item in step ───────────────────────────────────────────


def test_an_open_reminder_keeps_its_item_and_captures_the_uid():
    plan = _plan(
        tracked=_tracked(uid=None),
        desired=sh.buy_tasks_by_part({"t1": _buy_task()}),
        items=[_item(uid="captured")],
    )
    assert plan.add == [] and plan.update == [] and plan.remove == []
    assert plan.tracked == {
        KEY: {
            "entity_id": TARGET,
            "summary": "Buy Anode rod",
            "uid": "captured",
            "task_id": "t1",
        }
    }


def test_a_renamed_reminder_renames_its_item():
    # The reconciler renames an open reminder when its part is renamed or the
    # household changes language, and the line follows.
    plan = _plan(
        tracked=_tracked(),
        desired=sh.buy_tasks_by_part({"t1": _buy_task(name="Anodenstab kaufen")}),
        items=[_item()],
    )
    assert plan.update == [sh.UpdateOp(KEY, TARGET, "i1", rename="Anodenstab kaufen")]
    assert plan.tracked == {
        KEY: {
            "entity_id": TARGET,
            "summary": "Anodenstab kaufen",
            "uid": "i1",
            "task_id": "t1",
        }
    }
    assert plan.remove == [] and plan.add == []


@pytest.mark.parametrize("uid", ["i1", None])
def test_a_line_already_on_the_list_gains_its_amount_in_place(uid):
    # The upgrade path, and why the amount needs no migration: an entry mirrored
    # before amounts existed still resolves, because resolve_tracked matches on the
    # summary we *stored*, not the one we now want. It is then renamed in place —
    # not left orphaned beside a duplicate. A uid-less entry (todo.add_item answers
    # with nothing, so a freshly added line has none) takes the same path, with the
    # old summary as its handle.
    plan = _plan(
        tracked=_tracked(uid=uid),
        desired=sh.buy_tasks_by_part(
            {"t1": _buy_task()}, _assets(stock_unit="ml", restock_quantity=500)
        ),
        items=[_item(uid=uid)],
    )
    assert plan.update == [
        sh.UpdateOp(
            KEY, TARGET, uid or "Buy Anode rod", rename="Buy Anode rod (500 ml)"
        )
    ]
    assert plan.add == [] and plan.remove == []
    assert plan.tracked == {
        KEY: {
            "entity_id": TARGET,
            "summary": "Buy Anode rod (500 ml)",
            "uid": uid,
            "task_id": "t1",
        }
    }


def test_a_line_already_carrying_its_amount_is_left_alone():
    # The other half of the upgrade: once renamed, the mirror must go quiet. A
    # summary that never matches what we want would rename the same line on every
    # pass, forever.
    desired = sh.buy_tasks_by_part(
        {"t1": _buy_task()}, _assets(stock_unit="ml", restock_quantity=500)
    )
    tracked = _tracked(summary="Buy Anode rod (500 ml)")
    plan = _plan(
        tracked=tracked,
        desired=desired,
        items=[_item(summary="Buy Anode rod (500 ml)")],
    )
    assert plan.add == [] and plan.update == [] and plan.remove == []
    assert not _needs_pass(tracked=tracked, desired=desired, target=TARGET)


def test_needs_pass_notices_an_amount_that_changed():
    # Editing the part's restock quantity has to reach the list.
    assert _needs_pass(
        tracked=_tracked(),
        desired=sh.buy_tasks_by_part({"t1": _buy_task()}, _assets(restock_quantity=2)),
        target=TARGET,
    )


def test_completing_the_reminder_in_home_keeper_ticks_the_item_off():
    plan = _plan(
        tracked=_tracked(),
        desired=sh.buy_tasks_by_part({"t1": _completed(_buy_task())}),
        items=[_item()],
    )
    assert plan.update == [sh.UpdateOp(KEY, TARGET, "i1", status=sh.STATUS_COMPLETED)]
    assert plan.remove == []
    assert plan.tracked == {}


def test_a_reminder_that_went_away_unbought_takes_its_item_with_it():
    plan = _plan(tracked=_tracked(), desired={}, items=[_item()])
    assert plan.remove == [sh.RemoveOp(KEY, TARGET, "i1")]
    assert plan.tracked == {}


def test_switching_the_target_list_moves_the_item():
    # B11-4: the remove comes first. The add waits for the next pass, so the remove
    # and the add never share the key's bookkeeping.
    plan = _plan_sync(
        now=NOW,
        tracked=_tracked(entity_id=OTHER),
        desired=sh.buy_tasks_by_part({"t1": _buy_task()}),
        items_by_entity={OTHER: [_item()], TARGET: []},
        target=TARGET,
    )
    assert plan.remove == [sh.RemoveOp(KEY, OTHER, "i1", moved=True)]
    assert plan.add == []
    assert plan.tracked == {}
    # The next pass, after the remove landed, adds the line to the new list.
    plan = _plan_sync(
        now=NOW,
        tracked={},
        desired=sh.buy_tasks_by_part({"t1": _buy_task()}),
        items_by_entity={OTHER: [], TARGET: []},
        target=TARGET,
    )
    assert plan.add == [sh.AddOp(KEY, TARGET, "Buy Anode rod")]
    assert plan.tracked == {
        KEY: {
            "entity_id": TARGET,
            "summary": "Buy Anode rod",
            "uid": None,
            "task_id": "t1",
            "added_at": ADDED,
        }
    }


def test_turning_the_mirror_off_clears_the_items_it_put_there():
    plan = _plan_sync(
        now=NOW,
        tracked=_tracked(),
        desired=sh.buy_tasks_by_part({"t1": _buy_task()}),
        items_by_entity={TARGET: [_item()]},
        target="",
    )
    assert plan.remove == [sh.RemoveOp(KEY, TARGET, "i1")]
    assert plan.add == []
    assert plan.tracked == {}


def test_an_item_addressed_by_summary_when_the_list_hands_out_no_uid():
    plan = _plan(
        tracked=_tracked(uid=None),
        desired={},
        items=[{"summary": "Buy Anode rod", "status": sh.STATUS_NEEDS_ACTION}],
    )
    assert plan.remove == [sh.RemoveOp(KEY, TARGET, "Buy Anode rod")]


def test_an_unreadable_list_leaves_its_bookkeeping_untouched():
    tracked = _tracked()
    plan = _plan_sync(
        tracked=tracked, desired={}, items_by_entity={}, target=TARGET, now=NOW
    )
    assert plan.remove == [] and plan.update == [] and plan.add == []
    assert plan.tracked == tracked


# ── the shopper's side ────────────────────────────────────────────────────────


def test_b11_1_deleting_the_new_line_beside_an_old_ticked_one_buys_nothing():
    # B11-1 / B09-1: last episode's ticked line "old" is still on the list. The
    # shopper deletes this episode's line "new". The old line is not ours, so it
    # is not read as "bought": the reminder stays open and nothing is restocked.
    tracked = _tracked(uid="new")
    plan = _plan(
        tracked=tracked,
        desired=sh.buy_tasks_by_part({"t1": _buy_task()}),
        items=[_item(uid="old", status=sh.STATUS_COMPLETED)],
    )
    assert plan.complete == [] and plan.add == []
    assert plan.tracked == {KEY: {**tracked[KEY], "dismissed": True}}


def _unconfirmed(minutes_ago=0):
    """A fresh add stamped *minutes_ago*, not seen back on the list yet."""
    stamp = (NOW - timedelta(minutes=minutes_ago)).isoformat()
    return {KEY: {**_tracked(uid=None)[KEY], "added_at": stamp}}


def test_b09_2_an_unconfirmed_add_is_not_bought_by_an_old_ticked_line():
    # B09-2: the list (CalDAV) cannot show the new line yet, and last episode's
    # ticked line reads the same. The entry is held, not completed.
    plan = _plan(
        tracked=_unconfirmed(minutes_ago=5),
        desired=sh.buy_tasks_by_part({"t1": _buy_task()}),
        items=[_item(uid="old", status=sh.STATUS_COMPLETED)],
    )
    assert plan.complete == [] and plan.add == []
    assert plan.tracked == _unconfirmed(minutes_ago=5)


def test_b09_2_a_held_add_with_a_stamp_it_cannot_trust_is_stamped_now():
    tracked = {KEY: {**_tracked(uid=None)[KEY], "added_at": "whenever"}}
    plan = _plan(
        tracked=tracked,
        desired=sh.buy_tasks_by_part({"t1": _buy_task()}),
        items=[_item(uid="old", status=sh.STATUS_COMPLETED)],
    )
    assert plan.complete == []
    assert plan.tracked[KEY]["added_at"] == ADDED


def test_b09_2_a_tick_after_the_hold_runs_out_is_read_as_bought():
    # The hold is bounded: past the grace the ticked line is the shopper's tick.
    plan = _plan(
        tracked=_unconfirmed(minutes_ago=21),
        desired=sh.buy_tasks_by_part({"t1": _buy_task()}),
        items=[_item(uid="old", status=sh.STATUS_COMPLETED)],
    )
    assert plan.complete == [sh.CompleteOp(KEY, "t1")]


def test_b09_2_a_held_add_binds_once_the_list_shows_the_new_line():
    # The open line wins over the old record, and the stamp goes.
    plan = _plan(
        tracked=_unconfirmed(minutes_ago=5),
        desired=sh.buy_tasks_by_part({"t1": _buy_task()}),
        items=[
            _item(uid="old", status=sh.STATUS_COMPLETED),
            _item(uid="new"),
        ],
    )
    assert plan.complete == []
    assert plan.tracked == _tracked(uid="new")


def test_b10_2_a_line_on_a_list_that_is_gone_moves_to_the_new_one():
    # B10-2: the old list does not exist any more, so its line went with it.
    plan = _plan_sync(
        now=NOW,
        tracked=_tracked(entity_id=OTHER),
        desired=sh.buy_tasks_by_part({"t1": _buy_task()}),
        items_by_entity={TARGET: []},
        target=TARGET,
        gone=frozenset({OTHER}),
    )
    assert plan.add == [sh.AddOp(KEY, TARGET, "Buy Anode rod")]
    assert plan.tracked[KEY]["entity_id"] == TARGET


def test_b10_2_a_target_that_is_gone_keeps_its_bookkeeping():
    tracked = _tracked()
    plan = _plan_sync(
        now=NOW,
        tracked=tracked,
        desired=sh.buy_tasks_by_part({"t1": _buy_task()}),
        items_by_entity={},
        target=TARGET,
        gone=frozenset({TARGET}),
    )
    assert plan.tracked == tracked


def test_b09_2_b10_2_a_gone_or_held_line_never_stops_the_next_part():
    # Each part is planned on its own: a line on a list that is gone, a held
    # add, and a deleted line are each followed by a part that still completes.
    held = (NOW - timedelta(minutes=5)).isoformat()
    tracked = {
        "a:1gone": {
            "entity_id": OTHER,
            "summary": "Buy oil",
            "uid": "g",
            "task_id": "t1",
        },
        "a:2held": {
            "entity_id": TARGET,
            "summary": "Buy filter",
            "uid": None,
            "task_id": "t1",
            "added_at": held,
        },
        "a:3deleted": {
            "entity_id": TARGET,
            "summary": "Buy fuse",
            "uid": "d",
            "task_id": "t1",
        },
        "a:4ticked": {
            "entity_id": TARGET,
            "summary": "Buy bulb",
            "uid": "t",
            "task_id": "t1",
        },
    }
    desired = {
        key: {"task_id": "t1", "name": entry["summary"], "completed": False}
        for key, entry in tracked.items()
    }
    plan = _plan_sync(
        now=NOW,
        tracked=tracked,
        desired=desired,
        items_by_entity={
            TARGET: [
                _item("Buy filter", "old", sh.STATUS_COMPLETED),
                _item("Buy bulb", "t", sh.STATUS_COMPLETED),
            ]
        },
        target=TARGET,
        gone=frozenset({OTHER}),
    )
    assert plan.complete == [sh.CompleteOp("a:4ticked", "t1")]
    assert plan.add == [sh.AddOp("a:1gone", TARGET, "Buy oil")]
    assert plan.tracked["a:2held"] == tracked["a:2held"]
    deleted = {**tracked["a:3deleted"], "dismissed": True}
    assert plan.tracked["a:3deleted"] == deleted


def test_ticking_the_item_off_completes_the_home_keeper_reminder():
    plan = _plan(
        tracked=_tracked(),
        desired=sh.buy_tasks_by_part({"t1": _buy_task()}),
        items=[_item(status=sh.STATUS_COMPLETED)],
    )
    assert plan.complete == [sh.CompleteOp(KEY, "t1")]
    # The item they just ticked off is left exactly as it is — and no second copy
    # is put back on the list while Home Keeper catches up.
    assert plan.update == [] and plan.remove == [] and plan.add == []
    assert plan.tracked == {}


def test_a_ticked_off_item_whose_reminder_is_already_done_is_left_alone():
    plan = _plan(
        tracked=_tracked(),
        desired=sh.buy_tasks_by_part({"t1": _completed(_buy_task())}),
        items=[_item(status=sh.STATUS_COMPLETED)],
    )
    assert plan.complete == []
    assert plan.update == [] and plan.remove == []
    assert plan.tracked == {}


def test_a_ticked_off_item_whose_reminder_is_gone_is_left_alone():
    plan = _plan(
        tracked=_tracked(), desired={}, items=[_item(status=sh.STATUS_COMPLETED)]
    )
    assert plan.complete == [] and plan.remove == []
    assert plan.tracked == {}


def test_deleting_the_item_by_hand_is_not_argued_with():
    # No re-add: the shopper took it off the list on purpose. The bookkeeping is
    # kept so the mirror stays quiet for the rest of this low spell.
    tracked = _tracked()
    plan = _plan(
        tracked=tracked,
        desired=sh.buy_tasks_by_part({"t1": _buy_task()}),
        items=[],
    )
    assert plan.add == [] and plan.remove == [] and plan.update == []
    assert plan.tracked == {KEY: {**tracked[KEY], "dismissed": True}}


def test_a_deleted_item_stops_being_tracked_once_its_reminder_ends():
    plan = _plan(tracked=_tracked(), desired={}, items=[])
    assert plan.tracked == {}
    assert plan.remove == []


# ── lists_to_read ─────────────────────────────────────────────────────────────


def test_lists_to_read_covers_the_target_and_anything_still_held():
    tracked = {
        "a:1": {"entity_id": OTHER, "summary": "x", "uid": None, "task_id": "t1"},
        "a:2": {"entity_id": TARGET, "summary": "y", "uid": None, "task_id": "t1"},
        "a:3": {"entity_id": "", "summary": "z", "uid": None, "task_id": "t1"},
    }
    assert sh.lists_to_read(tracked, targets={TARGET}) == [OTHER, TARGET]


def test_lists_to_read_still_names_a_left_behind_list_when_the_mirror_is_off():
    # Turning the mirror off must not blind it to the list it has to tidy up.
    tracked = {
        "a:1": {"entity_id": OTHER, "summary": "x", "uid": None, "task_id": "t1"}
    }
    assert sh.lists_to_read(tracked, targets=set()) == [OTHER]
    assert sh.lists_to_read({}, targets=set()) == []
    assert sh.lists_to_read({}, targets={TARGET}) == [TARGET]


# ── needs_pass ────────────────────────────────────────────────────────────────


def _needs(tracked=None, desired=None, target=TARGET):
    return _needs_pass(tracked=tracked or {}, desired=desired or {}, target=target)


def test_needs_pass_is_false_for_a_settled_mirror():
    # The common case: nothing changed, so no to-do list is read at all.
    assert (
        _needs(tracked=_tracked(), desired=sh.buy_tasks_by_part({"t1": _buy_task()}))
        is False
    )
    assert _needs() is False


def test_needs_pass_ignores_the_text_of_an_adopted_line():
    # Home Keeper never rewrites an adopted line, so a new name is nothing to do.
    renamed = sh.buy_tasks_by_part({"t1": _buy_task(name="Buy Magnesium rod")})
    adopted = {KEY: {"entity_id": TARGET, "summary": "Buy Anode rod", "adopted": True}}
    assert _needs(tracked=adopted, desired=renamed) is False
    assert _needs(tracked=_tracked(), desired=renamed) is True
    done = sh.buy_tasks_by_part({"t1": _completed(_buy_task())})
    assert _needs(tracked=adopted, desired=done) is True


def test_needs_pass_notices_a_new_reminder():
    assert _needs(desired=sh.buy_tasks_by_part({"t1": _buy_task()})) is True


def test_needs_pass_ignores_a_reminder_that_is_already_done():
    assert (
        _needs(desired=sh.buy_tasks_by_part({"t1": _completed(_buy_task())})) is False
    )


def test_needs_pass_notices_a_reminder_that_ended():
    assert _needs(tracked=_tracked(), desired={}) is True


def test_needs_pass_notices_a_reminder_completed_in_home_keeper():
    assert (
        _needs(
            tracked=_tracked(),
            desired=sh.buy_tasks_by_part({"t1": _completed(_buy_task())}),
        )
        is True
    )


def test_needs_pass_notices_a_rename():
    assert (
        _needs(
            tracked=_tracked(),
            desired=sh.buy_tasks_by_part({"t1": _buy_task(name="Anodenstab kaufen")}),
        )
        is True
    )


def test_needs_pass_notices_the_target_moving_or_being_cleared():
    desired = sh.buy_tasks_by_part({"t1": _buy_task()})
    assert _needs(tracked=_tracked(entity_id=OTHER), desired=desired) is True
    assert _needs(tracked=_tracked(), desired=desired, target="") is True


def test_needs_pass_does_not_add_without_a_target():
    assert _needs(desired=sh.buy_tasks_by_part({"t1": _buy_task()}), target="") is False


# ── the retry contract ────────────────────────────────────────────────────────


def test_every_operation_names_the_reminder_it_belongs_to():
    # The driver puts a tracked entry back when a call fails, so each op has to
    # say which entry that is.
    add = _plan(desired=sh.buy_tasks_by_part({"t1": _buy_task()}), items=[]).add[0]
    assert add.key == KEY
    removal = _plan(tracked=_tracked(), desired={}, items=[_item()]).remove[0]
    assert removal.key == KEY
    tick = _plan(
        tracked=_tracked(),
        desired=sh.buy_tasks_by_part({"t1": _completed(_buy_task())}),
        items=[_item()],
    ).update[0]
    assert tick.key == KEY
    done = _plan(
        tracked=_tracked(),
        desired=sh.buy_tasks_by_part({"t1": _buy_task()}),
        items=[_item(status=sh.STATUS_COMPLETED)],
    ).complete[0]
    assert done.key == KEY


# ── which list item a tracked entry points at ─────────────────────────────────


def test_the_uid_wins_over_a_lookalike_summary():
    plan = _plan(
        tracked=_tracked(uid="i1", summary="Buy Anode rod"),
        desired={},
        items=[
            _item(uid="other", summary="Buy Anode rod"),
            _item(uid="i1", summary="Buy anode rod (renamed by hand)"),
        ],
    )
    assert plan.remove == [sh.RemoveOp(KEY, TARGET, "i1")]


def test_a_uid_that_no_longer_exists_falls_back_to_the_summary():
    # A list that hands out fresh uids (or an item recreated by hand) still
    # matches on the text we put there.
    plan = _plan(
        tracked=_tracked(uid="gone"),
        desired={},
        items=[_item(uid="fresh", summary="Buy Anode rod")],
    )
    assert plan.remove == [sh.RemoveOp(KEY, TARGET, "fresh")]


def test_an_open_item_wins_over_a_ticked_off_one_reading_the_same():
    plan = _plan(
        tracked=_tracked(uid=None),
        desired={},
        items=[
            _item(uid="old", status=sh.STATUS_COMPLETED),
            _item(uid="live"),
        ],
    )
    assert plan.remove == [sh.RemoveOp(KEY, TARGET, "live")]


def test_a_ticked_off_item_is_matched_when_it_is_the_only_one():
    # The tick we are looking for is on last week's line, because that is the
    # line we added; falling through to it is what closes the loop.
    plan = _plan(
        tracked=_tracked(uid=None),
        desired=sh.buy_tasks_by_part({"t1": _buy_task()}),
        items=[_item(uid="old", status=sh.STATUS_COMPLETED)],
    )
    assert plan.complete == [sh.CompleteOp(KEY, "t1")]


def test_two_entries_reading_the_same_never_resolve_to_one_item():
    tracked = {
        "a1:p1": {
            "entity_id": TARGET,
            "summary": "Buy Anode rod",
            "uid": None,
            "task_id": "t1",
        },
        "a2:p2": {
            "entity_id": TARGET,
            "summary": "Buy Anode rod",
            "uid": None,
            "task_id": "t1",
        },
    }
    plan = _plan(tracked=tracked, desired={}, items=[_item(uid="only")])
    assert plan.remove == [sh.RemoveOp("a1:p1", TARGET, "only")]


def test_an_item_with_no_uid_at_all_is_addressed_by_its_text():
    plan = _plan(
        tracked=_tracked(uid=None),
        desired={},
        items=[{"summary": "Buy Anode rod", "status": sh.STATUS_NEEDS_ACTION}],
    )
    assert plan.remove == [sh.RemoveOp(KEY, TARGET, "Buy Anode rod")]


def test_an_item_with_a_blank_uid_is_addressed_by_its_text():
    plan = _plan(
        tracked=_tracked(uid=None),
        desired={},
        items=[_item(uid="")],
    )
    assert plan.remove == [sh.RemoveOp(KEY, TARGET, "Buy Anode rod")]


def test_a_tracked_entry_with_no_list_of_its_own_is_carried_untouched():
    tracked = {KEY: {"summary": "Buy Anode rod", "uid": "i1"}}
    plan = _plan(tracked=tracked, desired={}, items=[_item()])
    assert plan.remove == [] and plan.add == []
    assert plan.tracked == tracked


def test_a_deleted_item_whose_reminder_was_completed_stops_being_tracked():
    plan = _plan(
        tracked=_tracked(),
        desired=sh.buy_tasks_by_part({"t1": _completed(_buy_task())}),
        items=[],
    )
    assert plan.tracked == {}
    assert plan.update == [] and plan.remove == []


# ── several parts at once ─────────────────────────────────────────────────────


def test_each_part_is_planned_independently_in_one_pass():
    """A household has more than one low part, and they are rarely in step.

    Every branch of the walk ends in a ``continue`` — one part being handled
    must never stop the next from being looked at.
    """
    tracked = {
        # Already mirrored and still wanted: left alone.
        "a:keep": {
            "entity_id": TARGET,
            "summary": "Buy filter",
            "uid": "k",
            "task_id": "t1",
        },
        # Reminder ended unbought: its line comes off.
        "a:gone": {
            "entity_id": TARGET,
            "summary": "Buy belt",
            "uid": "g",
            "task_id": "t1",
        },
        # Completed in Home Keeper: its line is ticked off.
        "a:done": {
            "entity_id": TARGET,
            "summary": "Buy bulb",
            "uid": "d",
            "task_id": "t1",
        },
        # Ticked off at the shop: the reminder gets completed.
        "a:shop": {
            "entity_id": TARGET,
            "summary": "Buy fuse",
            "uid": "s",
            "task_id": "t1",
        },
        # Renamed (the household switched language).
        "a:name": {
            "entity_id": TARGET,
            "summary": "Buy soap",
            "uid": "n",
            "task_id": "t1",
        },
        # On the list we no longer mirror onto.
        "a:moved": {
            "entity_id": OTHER,
            "summary": "Buy oil",
            "uid": "m",
            "task_id": "t1",
        },
    }
    desired = {
        "a:keep": {"task_id": "t-keep", "name": "Buy filter", "completed": False},
        "a:done": {"task_id": "t-done", "name": "Buy bulb", "completed": True},
        "a:shop": {"task_id": "t1", "name": "Buy fuse", "completed": False},
        "a:name": {"task_id": "t-name", "name": "Seife kaufen", "completed": False},
        "a:moved": {"task_id": "t-moved", "name": "Buy oil", "completed": False},
        # Brand new: nothing on the list for it yet.
        "a:new": {"task_id": "t-new", "name": "Buy anode", "completed": False},
    }
    plan = _plan_sync(
        now=NOW,
        tracked=tracked,
        desired=desired,
        items_by_entity={
            TARGET: [
                _item("Buy filter", "k"),
                _item("Buy belt", "g"),
                _item("Buy bulb", "d"),
                _item("Buy fuse", "s", sh.STATUS_COMPLETED),
                _item("Buy soap", "n"),
            ],
            OTHER: [_item("Buy oil", "m")],
        },
        target=TARGET,
    )
    # The moved line goes on the new list in the next pass (B11-4).
    assert plan.add == [sh.AddOp("a:new", TARGET, "Buy anode")]
    assert plan.remove == [
        sh.RemoveOp("a:gone", TARGET, "g"),
        sh.RemoveOp("a:moved", OTHER, "m", moved=True),
    ]
    assert plan.update == [
        sh.UpdateOp("a:done", TARGET, "d", status=sh.STATUS_COMPLETED),
        sh.UpdateOp("a:name", TARGET, "n", rename="Seife kaufen"),
    ]
    assert plan.complete == [sh.CompleteOp("a:shop", "t1")]
    assert plan.tracked == {
        "a:keep": {
            "entity_id": TARGET,
            "summary": "Buy filter",
            "uid": "k",
            "task_id": "t-keep",
        },
        "a:name": {
            "entity_id": TARGET,
            "summary": "Seife kaufen",
            "uid": "n",
            "task_id": "t-name",
        },
        "a:new": {
            "entity_id": TARGET,
            "summary": "Buy anode",
            "uid": None,
            "task_id": "t-new",
            "added_at": ADDED,
        },
    }


def test_a_blank_uid_on_a_tracked_entry_is_not_treated_as_a_uid():
    # "" is the absence of a uid, not a uid to match on — matching it would bind
    # the entry to whichever unrelated item also lacks one.
    plan = _plan(
        tracked=_tracked(uid=""),
        desired={},
        items=[
            _item(uid="", summary="Milk"),
            _item(uid="x", summary="Buy Anode rod"),
        ],
    )
    assert plan.remove == [sh.RemoveOp(KEY, TARGET, "x")]


# ── line style (product_only) ─────────────────────────────────────────────────


def test_product_only_titles_the_line_with_the_part_name():
    indexed = sh.buy_tasks_by_part(
        {"t1": _buy_task(name="Anodenstab kaufen")},
        _assets(),
        style=sh.LINE_STYLE_PRODUCT_ONLY,
    )
    assert indexed[KEY]["name"] == "Anode rod"


def test_with_verb_keeps_the_reminder_name():
    indexed = sh.buy_tasks_by_part(
        {"t1": _buy_task(name="Anodenstab kaufen")},
        _assets(),
        style=sh.LINE_STYLE_WITH_VERB,
    )
    assert indexed[KEY]["name"] == "Anodenstab kaufen"


@pytest.mark.parametrize("assets", [None, {}, _assets(part="some-other-part")])
def test_product_only_falls_back_to_the_reminder_name_without_a_part(assets):
    indexed = sh.buy_tasks_by_part(
        {"t1": _buy_task()}, assets, style=sh.LINE_STYLE_PRODUCT_ONLY
    )
    assert indexed[KEY]["name"] == "Buy Anode rod"


def test_product_only_falls_back_when_the_part_name_is_blank():
    assets = _assets()
    assets["asset1"]["parts"][0]["name"] = "   "
    indexed = sh.buy_tasks_by_part(
        {"t1": _buy_task()}, assets, style=sh.LINE_STYLE_PRODUCT_ONLY
    )
    assert indexed[KEY]["name"] == "Buy Anode rod"


def test_product_only_tidies_the_part_name():
    assets = _assets()
    assets["asset1"]["parts"][0]["name"] = "  Anode rod  "
    indexed = sh.buy_tasks_by_part(
        {"t1": _buy_task()}, assets, style=sh.LINE_STYLE_PRODUCT_ONLY
    )
    assert indexed[KEY]["name"] == "Anode rod"


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("with_verb", "with_verb"),
        ("product_only", "product_only"),
        ("verb", "with_verb"),
        ("", "with_verb"),
        (None, "with_verb"),
        (["product_only"], "with_verb"),
    ],
)
def test_normalize_line_style(value, expected):
    assert sh.normalize_line_style(value) == expected


def test_the_amount_uses_the_decimal_mark_of_the_language():
    indexed = sh.buy_tasks_by_part(
        {"t1": _buy_task()},
        _assets(stock_unit="kg", restock_quantity=1.5),
        lang="de",
    )
    assert indexed[KEY]["amount"] == "1,5 kg"


# ── line_for (amount as description) ──────────────────────────────────────────

_DESC = frozenset({sh.CAP_DESCRIPTION})


def test_line_for_puts_the_amount_in_the_description_when_the_list_can_hold_one():
    want = {"name": "Anode rod", "amount": "500 ml"}
    assert sh.line_for(want, _DESC) == ("Anode rod", "500 ml")


def test_line_for_suffixes_the_amount_when_the_list_has_no_description():
    want = {"name": "Anode rod", "amount": "500 ml"}
    assert sh.line_for(want) == ("Anode rod (500 ml)", None)


def test_line_for_with_no_amount():
    want = {"name": "Anode rod", "amount": ""}
    assert sh.line_for(want, _DESC) == ("Anode rod", "")
    assert sh.line_for(want) == ("Anode rod", None)


def _desired(amount="500 ml", name="Buy Anode rod", completed=False):
    return {
        KEY: {"task_id": "t1", "name": name, "amount": amount, "completed": completed}
    }


def _plan_caps(tracked=None, desired=None, items=None, caps=_DESC):
    return _plan_sync(
        now=NOW,
        tracked=tracked or {},
        desired=desired or {},
        items_by_entity={TARGET: items or []},
        target=TARGET,
        capabilities={TARGET: caps},
    )


def test_a_new_line_carries_its_amount_as_the_description():
    plan = _plan_caps(desired=_desired())
    assert plan.add == [sh.AddOp(KEY, TARGET, "Buy Anode rod", "500 ml")]
    assert plan.tracked[KEY] == {
        "entity_id": TARGET,
        "summary": "Buy Anode rod",
        "uid": None,
        "task_id": "t1",
        "description": "500 ml",
        "added_at": ADDED,
    }


def test_a_new_line_without_an_amount_sends_no_description():
    plan = _plan_caps(desired=_desired(amount=""))
    assert plan.add == [sh.AddOp(KEY, TARGET, "Buy Anode rod", None)]
    assert "description" not in plan.tracked[KEY]


def test_a_list_without_descriptions_gets_the_suffix():
    plan = _plan_caps(desired=_desired(), caps=frozenset())
    assert plan.add == [sh.AddOp(KEY, TARGET, "Buy Anode rod (500 ml)", None)]


def test_an_old_suffixed_line_moves_its_amount_into_the_description():
    # The upgrade path on a list that holds descriptions: the line mirrored with a
    # suffix is ours (it still reads as we wrote it), so it is renamed, not
    # mistaken for a user rename.
    item = {**_item(summary="Buy Anode rod (500 ml)"), "description": ""}
    plan = _plan_caps(
        tracked=_tracked(summary="Buy Anode rod (500 ml)"),
        desired=_desired(),
        items=[item],
    )
    assert plan.update == [
        sh.UpdateOp(KEY, TARGET, "i1", rename="Buy Anode rod", description="500 ml")
    ]
    assert plan.tracked[KEY] == {
        "entity_id": TARGET,
        "summary": "Buy Anode rod",
        "uid": "i1",
        "task_id": "t1",
        "description": "500 ml",
    }


def test_a_changed_amount_updates_only_the_description():
    item = {**_item(), "description": "500 ml"}
    tracked = {KEY: {**_tracked()[KEY], "description": "500 ml"}}
    plan = _plan_caps(tracked=tracked, desired=_desired(amount="1 l"), items=[item])
    assert plan.update == [sh.UpdateOp(KEY, TARGET, "i1", description="1 l")]


def test_a_settled_line_with_a_description_needs_no_update():
    item = {**_item(), "description": "500 ml"}
    tracked = {KEY: {**_tracked()[KEY], "description": "500 ml"}}
    plan = _plan_caps(tracked=tracked, desired=_desired(), items=[item])
    assert plan.update == []
    assert plan.tracked == tracked


def test_a_description_home_keeper_wrote_is_cleared_when_the_amount_goes():
    item = {**_item(), "description": "500 ml"}
    tracked = {KEY: {**_tracked()[KEY], "description": "500 ml"}}
    plan = _plan_caps(tracked=tracked, desired=_desired(amount=""), items=[item])
    assert plan.update == [sh.UpdateOp(KEY, TARGET, "i1", description="")]
    assert "description" not in plan.tracked[KEY]


def test_a_description_home_keeper_did_not_write_is_never_cleared():
    # An adopted line may carry the shopper's own note.
    item = {**_item(), "description": "the blue one"}
    plan = _plan_caps(tracked=_tracked(), desired=_desired(amount=""), items=[item])
    assert plan.update == []


def test_a_list_without_descriptions_is_never_compared_on_one():
    item = {**_item(summary="Buy Anode rod (500 ml)"), "description": "junk"}
    plan = _plan_caps(
        tracked=_tracked(summary="Buy Anode rod (500 ml)"),
        desired=_desired(),
        items=[item],
        caps=frozenset(),
    )
    assert plan.update == []
    assert "description" not in plan.tracked[KEY]


# ── a line the user renamed on the list ───────────────────────────────────────


def test_a_line_renamed_on_the_list_keeps_the_new_name():
    item = _item(summary="Anode rod, magnesium")
    plan = _plan(
        tracked=_tracked(),
        desired=sh.buy_tasks_by_part({"t1": _buy_task()}),
        items=[item],
    )
    assert plan.update == []
    assert plan.tracked[KEY] == {
        "entity_id": TARGET,
        "summary": "Anode rod, magnesium",
        "uid": "i1",
        "task_id": "t1",
        "user_named": True,
    }


def test_a_user_named_line_is_not_renamed_by_a_later_change():
    # Home Keeper renames the reminder (a language change), but the user already
    # named the line: their name stays.
    tracked = {
        KEY: {
            "entity_id": TARGET,
            "summary": "Anode rod, magnesium",
            "uid": "i1",
            "task_id": "t1",
            "user_named": True,
        }
    }
    plan = _plan(
        tracked=tracked,
        desired=sh.buy_tasks_by_part({"t1": _buy_task(name="Anodenstab kaufen")}),
        items=[_item(summary="Anode rod, magnesium")],
    )
    assert plan.update == []
    assert plan.tracked == tracked


def test_a_user_named_line_still_gets_its_amount():
    item = {**_item(summary="Anode rod, magnesium"), "description": ""}
    plan = _plan_caps(tracked=_tracked(), desired=_desired(), items=[item])
    assert plan.update == [sh.UpdateOp(KEY, TARGET, "i1", description="500 ml")]
    assert plan.tracked[KEY]["user_named"] is True


def test_a_user_named_line_is_still_completed_from_the_list():
    item = _item(summary="Anode rod, magnesium", status=sh.STATUS_COMPLETED)
    plan = _plan(
        tracked=_tracked(),
        desired=sh.buy_tasks_by_part({"t1": _buy_task()}),
        items=[item],
    )
    assert plan.complete == [sh.CompleteOp(KEY, "t1")]


def test_needs_pass_ignores_the_title_of_a_user_named_line():
    tracked = {
        KEY: {
            "entity_id": TARGET,
            "summary": "Anode rod, magnesium",
            "uid": "i1",
            "task_id": "t1",
            "user_named": True,
        }
    }
    desired = sh.buy_tasks_by_part({"t1": _buy_task()})
    assert _needs_pass(tracked=tracked, desired=desired, target=TARGET) is False


def test_needs_pass_notices_a_new_description():
    tracked = {KEY: {**_tracked()[KEY]}}
    assert (
        _needs_pass(
            tracked=tracked,
            desired=_desired(),
            target=TARGET,
            capabilities={TARGET: _DESC},
        )
        is True
    )
    tracked[KEY]["description"] = "500 ml"
    assert (
        _needs_pass(
            tracked=tracked,
            desired=_desired(),
            target=TARGET,
            capabilities={TARGET: _DESC},
        )
        is False
    )


def test_product_only_falls_back_when_the_part_has_no_name():
    assets = _assets()
    assets["asset1"]["parts"][0]["name"] = None
    indexed = sh.buy_tasks_by_part(
        {"t1": _buy_task()}, assets, style=sh.LINE_STYLE_PRODUCT_ONLY
    )
    assert indexed[KEY]["name"] == "Buy Anode rod"


def test_needs_pass_is_quiet_for_a_line_with_no_amount_and_no_description():
    # A list that holds descriptions, a part with no amount, and nothing written:
    # there is nothing to do, so no list is read.
    assert (
        _needs_pass(
            tracked=_tracked(),
            desired=_desired(amount=""),
            target=TARGET,
            capabilities={TARGET: _DESC},
        )
        is False
    )


def test_a_shopper_note_is_not_recorded_as_ours_and_survives_the_next_pass():
    # Found in review: the note was copied into the bookkeeping on pass 1, so
    # pass 2 read it as Home Keeper's own description and cleared it.
    item = {**_item(), "description": "blue bottle"}
    first = _plan_caps(tracked=_tracked(), desired=_desired(amount=""), items=[item])
    assert first.update == []
    assert "description" not in first.tracked[KEY]
    assert (
        _needs_pass(
            tracked=first.tracked,
            desired=_desired(amount=""),
            target=TARGET,
            capabilities={TARGET: _DESC},
        )
        is False
    )
    second = _plan_caps(
        tracked=first.tracked, desired=_desired(amount=""), items=[item]
    )
    assert second.update == []


def test_a_description_already_in_step_is_recorded_as_ours():
    # The line already reads what we want: record it, so a later empty amount
    # clears it.
    item = {**_item(), "description": "500 ml"}
    plan = _plan_caps(tracked=_tracked(), desired=_desired(), items=[item])
    assert plan.update == []
    assert plan.tracked[KEY]["description"] == "500 ml"


def test_a_late_rename_on_the_list_is_not_taken_for_a_user_rename():
    # The list still shows our new title from the last pass only now: it matches
    # the name we want, so it is ours.
    plan = _plan(
        tracked=_tracked(summary="Buy Anode rod (×4)"),
        desired=sh.buy_tasks_by_part({"t1": _buy_task()}),
        items=[_item(summary="Buy Anode rod")],
    )
    assert plan.update == []
    assert "user_named" not in plan.tracked[KEY]
    assert plan.tracked[KEY]["summary"] == "Buy Anode rod"


def test_an_adopted_line_keeps_the_shopper_note_instead_of_the_amount():
    # Found in review: the amount was written over the note of an adopted line on
    # the next pass, and needs_pass asked for that pass on every settle.
    item = {**_item(), "description": "Lenor, blue bottle"}
    plan = _plan_caps(tracked=_tracked(), desired=_desired(), items=[item])
    assert plan.update == []
    assert plan.tracked[KEY]["user_described"] is True
    assert "description" not in plan.tracked[KEY]
    assert (
        _needs_pass(
            tracked=plan.tracked,
            desired=_desired(),
            target=TARGET,
            capabilities={TARGET: _DESC},
        )
        is False
    )


def test_the_amount_is_written_when_the_shopper_note_goes():
    tracked = {KEY: {**_tracked()[KEY], "user_described": True}}
    item = {**_item(), "description": ""}
    plan = _plan_caps(tracked=tracked, desired=_desired(), items=[item])
    assert plan.update == [sh.UpdateOp(KEY, TARGET, "i1", description="500 ml")]
    assert "user_described" not in plan.tracked[KEY]
    assert plan.tracked[KEY]["description"] == "500 ml"


def test_a_note_home_keeper_wrote_is_still_updated_to_a_new_amount():
    # Only a note with no description from Home Keeper counts as the shopper's.
    item = {**_item(), "description": "500 ml"}
    tracked = {KEY: {**_tracked()[KEY], "description": "500 ml"}}
    plan = _plan_caps(tracked=tracked, desired=_desired(amount="1 l"), items=[item])
    assert plan.update == [sh.UpdateOp(KEY, TARGET, "i1", description="1 l")]
    assert "user_described" not in plan.tracked[KEY]


# ── B11-3: a note typed over the amount is the shopper's ──────────────────────


def test_b11_3_a_note_typed_over_the_amount_is_kept():
    item = {**_item(), "description": "500 ml, the blue Lenor bottle"}
    tracked = {KEY: {**_tracked()[KEY], "description": "500 ml"}}
    plan = _plan_caps(tracked=tracked, desired=_desired(), items=[item])
    assert plan.update == []
    assert plan.tracked[KEY]["user_described"] is True
    # The shopper's note is not recorded as ours, so a later pass keeps it too.
    assert "description" not in plan.tracked[KEY]
    again = _plan_caps(tracked=plan.tracked, desired=_desired(), items=[item])
    assert again.update == []
    assert (
        _needs_pass(
            tracked=plan.tracked,
            desired=_desired(),
            target=TARGET,
            capabilities={TARGET: _DESC},
        )
        is False
    )


def test_b11_3_a_list_that_changes_case_or_spaces_is_not_a_shopper_note():
    item = {**_item(), "description": " 500ML "}
    tracked = {KEY: {**_tracked()[KEY], "description": "500 ml"}}
    plan = _plan_caps(tracked=tracked, desired=_desired(), items=[item])
    assert plan.update == []
    assert "user_described" not in plan.tracked[KEY]
    assert plan.tracked[KEY]["description"] == "500 ml"
    # A new amount is still written over it.
    plan = _plan_caps(tracked=tracked, desired=_desired(amount="1 l"), items=[item])
    assert plan.update == [sh.UpdateOp(KEY, TARGET, "i1", description="1 l")]


def test_b11_3_a_list_that_shows_the_new_amount_late_catches_up():
    # Home Keeper wrote "1 l" last pass. The list still shows "500 ml", so the pass
    # holds the line as a note. When the list shows "1 l", the note flag goes.
    item = {**_item(), "description": "500 ml"}
    tracked = {KEY: {**_tracked()[KEY], "description": "1 l"}}
    plan = _plan_caps(tracked=tracked, desired=_desired(amount="1 l"), items=[item])
    assert plan.update == []
    caught_up = {**_item(), "description": "1 l"}
    plan = _plan_caps(
        tracked=plan.tracked, desired=_desired(amount="1 l"), items=[caught_up]
    )
    assert plan.update == []
    assert "user_described" not in plan.tracked[KEY]
    assert plan.tracked[KEY]["description"] == "1 l"


def test_b11_3_same_text_ignores_case_and_white_space_only():
    assert sh._same_text("500 ML", "500 ml") is True
    assert sh._same_text(" 500\tml ", "500ml") is True
    assert sh._same_text("500 ml", "50 ml") is False
    assert sh._same_text("", "") is True


# ── a list that stores the title in another case ──────────────────────────────


def test_a_title_stored_in_lower_case_is_not_a_user_rename():
    desired = sh.buy_tasks_by_part({"t1": _buy_task()})
    plan = _plan(
        tracked=_tracked(), desired=desired, items=[_item(summary="buy anode rod")]
    )
    assert plan.update == []
    assert "user_named" not in plan.tracked[KEY]
    # So a later rename of the reminder still reaches the line.
    renamed = sh.buy_tasks_by_part({"t1": _buy_task(name="Buy Magnesium rod")})
    later = _plan(
        tracked=plan.tracked, desired=renamed, items=[_item(summary="buy anode rod")]
    )
    assert [op.rename for op in later.update] == ["Buy Magnesium rod"]


def test_a_title_in_upper_case_on_a_list_with_no_uid_gets_no_rename():
    plan = _plan(
        tracked=_tracked(uid=None),
        desired=sh.buy_tasks_by_part({"t1": _buy_task()}),
        items=[_item(summary="BUY ANODE ROD", uid=None)],
    )
    assert plan.update == []


# ── wanted_lines ──────────────────────────────────────────────────────────────


def _wanted(*lists, tasks=None, tracked=None):
    tasks = tasks if tasks is not None else {"t1": _buy_task()}
    return sh.wanted_lines(list(lists), tasks, _assets(), tracked=tracked or {})


def test_the_first_owner_of_a_shared_list_decides_how_the_line_works():
    wanted = _wanted(
        sh.BuyList(TARGET, style=sh.LINE_STYLE_PRODUCT_ONLY, two_way=False),
        sh.BuyList(TARGET, vanish=True),
    )
    assert list(wanted) == [KEY]
    line = wanted[KEY]
    assert (line["name"], line["two_way"], line["vanish"]) == (
        "Anode rod",
        False,
        False,
    )


def test_a_later_owner_wants_the_reminder_that_the_first_one_does_not_select():
    tasks = {"t1": _buy_task(), "t2": _buy_task("t2", "Buy Filter", part="part2")}
    wanted = _wanted(
        sh.BuyList(TARGET, task_ids=frozenset({"t2"})),
        sh.BuyList(TARGET, task_ids=frozenset({"t1"}), vanish=True),
        tasks=tasks,
    )
    assert {key: want["vanish"] for key, want in wanted.items()} == {
        KEY: True,
        "asset1:part2": False,
    }


def test_an_open_reminder_wins_over_the_completed_one_of_an_earlier_owner():
    tasks = {
        "t1": _completed(_buy_task()),
        "t2": _buy_task("t2"),
    }
    wanted = _wanted(
        sh.BuyList(TARGET, task_ids=frozenset()), sh.BuyList(TARGET), tasks=tasks
    )
    assert wanted[KEY]["task_id"] == "t2"
    assert wanted[KEY]["completed"] is False


def test_a_completed_reminder_is_wanted_whatever_the_owner_selects():
    wanted = _wanted(
        sh.BuyList(TARGET, task_ids=frozenset()),
        tasks={"t1": _completed(_buy_task())},
    )
    assert wanted[KEY]["completed"] is True


def test_a_line_keeps_its_key_when_the_order_of_the_owners_changes():
    tracked = {**_tracked(), **_tracked(entity_id=OTHER, key=f"{KEY}@{OTHER}")}
    for lists in ((TARGET, OTHER), (OTHER, TARGET)):
        wanted = _wanted(*(sh.BuyList(entity) for entity in lists), tracked=tracked)
        assert {key: want["entity_id"] for key, want in wanted.items()} == {
            KEY: TARGET,
            f"{KEY}@{OTHER}": OTHER,
        }


def test_a_new_line_takes_the_free_key_that_an_older_version_knows():
    tracked = _tracked(entity_id=OTHER, key=f"{KEY}@{OTHER}")
    wanted = _wanted(sh.BuyList(OTHER), sh.BuyList(TARGET), tracked=tracked)
    assert {key: want["entity_id"] for key, want in wanted.items()} == {
        f"{KEY}@{OTHER}": OTHER,
        KEY: TARGET,
    }


def test_no_list_wants_nothing():
    assert _wanted() == {}


def test_an_unreadable_list_does_not_stop_the_next_one():
    wanted = _wanted(sh.BuyList(OTHER), sh.BuyList(TARGET))
    plan = _plan_gone(now=NOW, tracked={}, desired=wanted, items_by_entity={TARGET: []})
    assert plan.add == [sh.AddOp(f"{KEY}@{TARGET}", TARGET, "Buy Anode rod")]


def test_a_line_never_seen_on_the_list_does_not_count_as_bought():
    wanted = _wanted(sh.BuyList(TARGET, vanish=True))
    tracked = _unconfirmed(minutes_ago=21)
    plan = _plan_gone(
        now=NOW, tracked=tracked, desired=wanted, items_by_entity={TARGET: []}
    )
    assert plan.complete == []
    # It counts as a line of the list no more.
    assert plan.tracked == {KEY: {**tracked[KEY], "dismissed": True}}


@pytest.mark.parametrize(
    "before", [{"vanish": False}, {"vanish": True, "two_way": False}]
)
def test_a_line_deleted_before_vanish_was_on_does_not_count_as_bought(before):
    """The user took the line off when that meant "not this one"."""
    plan = _plan_gone(
        now=NOW,
        tracked=_tracked(),
        desired=_wanted(sh.BuyList(TARGET, **before)),
        items_by_entity={TARGET: []},
    )
    assert plan.tracked == {KEY: {**_tracked()[KEY], "dismissed": True}}
    later = _plan_gone(
        now=NOW,
        tracked=plan.tracked,
        desired=_wanted(sh.BuyList(TARGET, vanish=True)),
        items_by_entity={TARGET: []},
    )
    assert (later.complete, later.add) == ([], [])
    assert later.tracked == plan.tracked


def test_a_deleted_line_that_comes_back_can_count_as_bought_again():
    wanted = _wanted(sh.BuyList(TARGET, vanish=True))
    tracked = {KEY: {**_tracked()[KEY], "dismissed": True}}
    back = _plan_gone(
        now=NOW,
        tracked=tracked,
        desired=wanted,
        items_by_entity={TARGET: [_item()]},
    )
    assert "dismissed" not in back.tracked[KEY]
    gone = _plan_gone(
        now=NOW, tracked=back.tracked, desired=wanted, items_by_entity={TARGET: []}
    )
    assert [op.task_id for op in gone.complete] == ["t1"]


def test_a_line_that_moves_list_does_not_count_as_bought():
    wanted = _wanted(sh.BuyList(TARGET, vanish=True))
    plan = _plan_gone(
        now=NOW,
        tracked=_tracked(entity_id=OTHER),
        desired=wanted,
        items_by_entity={OTHER: [], TARGET: []},
    )
    assert plan.complete == []


def test_needs_pass_reads_the_capabilities_of_each_list():
    wanted = {KEY: {**_desired()[KEY], "entity_id": TARGET}}
    tracked = {KEY: {**_tracked()[KEY], "summary": "Buy Anode rod (500 ml)"}}
    quiet = {OTHER: _DESC, TARGET: frozenset()}
    assert not sh.needs_pass(tracked=tracked, desired=wanted, capabilities=quiet)
    assert sh.needs_pass(tracked=tracked, desired=wanted, capabilities={TARGET: _DESC})


# ── absent lines and the reminder that a line stands for ──────────────────────


def _passes(*reads, tracked=None, wanted=None, minutes=5):
    """1 pass for each read of the target list, *minutes* apart. Gives the plans."""
    plans, tracked, absent = [], tracked or _tracked(), {}
    for number, items in enumerate(reads):
        plan = sh.plan_sync(
            now=NOW + timedelta(minutes=minutes * number),
            tracked=tracked,
            desired=_wanted(sh.BuyList(TARGET, vanish=True))
            if wanted is None
            else wanted,
            items_by_entity={} if items is None else {TARGET: items},
            uptime=minutes * number * 60.0,
            absent=absent,
        )
        plans.append(plan)
        tracked, absent = plan.tracked, plan.absent
    return plans


def test_a_line_counts_as_bought_only_when_it_stays_away():
    first, second = _passes([], [])
    assert (first.complete, first.add, first.tracked) == ([], [], _tracked())
    # The time of the first read without the line.
    assert second.complete == [sh.CompleteOp(KEY, "t1", NOW)]
    assert second.tracked == {}


@pytest.mark.parametrize("between", [None, [_item()]])
def test_a_read_that_shows_the_line_or_fails_starts_the_time_again(between):
    plans = _passes([], between, [])
    assert [plan.complete for plan in plans] == [[], [], []]
    assert plans[-1].tracked == _tracked()


def test_a_line_that_went_with_an_older_reminder_buys_nothing():
    """List away, stock back by hand, low again, list back without the line."""
    wanted = {KEY: {**_wanted(sh.BuyList(TARGET, vanish=True))[KEY], "task_id": "t2"}}
    first, second = _passes([], [], wanted=wanted)
    assert (first.complete, first.add) == ([], [])
    assert second.complete == []
    assert second.add == [sh.AddOp(KEY, TARGET, "Buy Anode rod")]
    assert second.tracked[KEY]["task_id"] == "t2"


def test_an_open_line_stands_for_the_new_reminder():
    wanted = {KEY: {**_wanted(sh.BuyList(TARGET))[KEY], "task_id": "t2"}}
    assert sh.needs_pass(tracked=_tracked(), desired=wanted)
    (plan,) = _passes([_item()], wanted=wanted)
    assert (plan.add, plan.remove, plan.update) == ([], [], [])
    assert plan.tracked[KEY]["task_id"] == "t2"


def _of_an_older_version():
    return {KEY: {k: v for k, v in _tracked()[KEY].items() if k != "task_id"}}


def test_an_entry_of_an_older_version_gets_the_reminder_of_now():
    old = _of_an_older_version()
    wanted = _wanted(sh.BuyList(TARGET, vanish=True))
    assert not sh.needs_pass(tracked=old, desired=wanted)
    (seen,) = _passes([_item()], tracked=old)
    assert seen.tracked == _tracked()
    (ticked,) = _passes([_item(status=sh.STATUS_COMPLETED)], tracked=old)
    assert ticked.complete == [sh.CompleteOp(KEY, "t1")]
    held, gone = _passes([], [], tracked=old)
    assert held.tracked == old
    assert gone.complete == []
    assert gone.tracked == {KEY: {**_tracked()[KEY], "dismissed": True}}


def test_a_deleted_line_does_not_keep_the_reminder_off_another_list():
    """Delete the line on list A, then select list B."""
    tracked = {KEY: {**_tracked(entity_id=OTHER)[KEY], "dismissed": True}}
    plan = sh.plan_sync(
        now=NOW,
        tracked=tracked,
        desired=_wanted(sh.BuyList(TARGET)),
        items_by_entity={OTHER: [], TARGET: []},
        uptime=0.0,
        absent={},
    )
    assert plan.add == [sh.AddOp(KEY, TARGET, "Buy Anode rod")]
    assert plan.tracked[KEY]["entity_id"] == TARGET


def test_a_late_line_is_taken_back_when_nothing_wants_it_any_more():
    """The stock is back before a slow list shows the line."""
    late = _unconfirmed()
    first, second, third = _passes([], [], [_item()], tracked=late, wanted={})
    assert first.tracked == second.tracked == late
    assert third.remove == [sh.RemoveOp(KEY, TARGET, "i1")]
    *_, last = _passes([], [], tracked=late, wanted={}, minutes=21)
    assert last.tracked == {}


def test_an_old_ticked_line_never_buys_for_the_new_line():
    old = _item(uid="old", status=sh.STATUS_COMPLETED)
    wanted = _wanted(sh.BuyList(TARGET, vanish=True))
    first = _passes([old], tracked={"x": _tracked()[KEY]}, wanted=wanted)[0]
    assert first.tracked[KEY]["older"] == {"old": False}
    later = _passes([old], [old], tracked=first.tracked, minutes=21)
    assert [plan.complete for plan in later] == [[], []]


def test_2_parts_with_the_same_text_do_not_take_the_line_of_the_other():
    tracked = {**_tracked(), **_tracked(uid="i2", key="b:b")}
    wanted = {
        key: {**_wanted(sh.BuyList(TARGET, vanish=True))[KEY], "task_id": "t1"}
        for key in tracked
    }
    (plan,) = _passes([_item(uid="i2")], tracked=tracked, wanted=wanted)
    assert plan.tracked["b:b"]["uid"] == "i2"
    assert list(plan.absent) == [KEY]


def test_a_tick_on_the_old_list_does_not_keep_the_reminder_off_the_new_one():
    """The new list has two-way sync off, so the tick buys nothing."""
    plan = sh.plan_sync(
        now=NOW,
        tracked=_tracked(entity_id=OTHER),
        desired=_wanted(sh.BuyList(TARGET, two_way=False)),
        items_by_entity={OTHER: [_item(status=sh.STATUS_COMPLETED)], TARGET: []},
        uptime=0.0,
        absent={},
    )
    assert plan.complete == []
    assert plan.add == [sh.AddOp(KEY, TARGET, "Buy Anode rod")]


# ── what the driver asks between 2 passes ─────────────────────────────────────


def test_a_reminder_is_bought_once():
    op = sh.CompleteOp(KEY, "t1")
    tasks = {"t1": _buy_task()}
    assert sh.still_to_buy(op, tasks=tasks, bought=set())
    assert sh.still_to_buy(op, tasks={}, bought={"t2"})
    assert not sh.still_to_buy(op, tasks=tasks, bought={"t1"})
    done = {"t1": _completed(_buy_task())}
    assert not sh.still_to_buy(op, tasks=done, bought=set())


def test_a_bought_reminder_with_a_line_on_another_list_needs_a_second_pass():
    assert sh.other_lines_to_tick(_tracked(), bought={"t1"})
    assert not sh.other_lines_to_tick(_tracked(), bought={"t2"})
    assert not sh.other_lines_to_tick({}, bought={"t1"})


def test_a_line_that_left_its_old_list_needs_a_second_pass():
    plan = sh.SyncPlan(remove=[sh.RemoveOp(KEY, OTHER, "i1", moved=True)])
    assert sh.lines_to_move(plan, {})
    assert not sh.lines_to_move(plan, _tracked())
    gone = sh.SyncPlan(remove=[sh.RemoveOp(KEY, OTHER, "i1")])
    assert not sh.lines_to_move(gone, {})


def test_the_shopping_list_goes_before_the_profiles():
    sync = {
        "entity_id": OTHER,
        "line_style": "product_only",
        "two_way": False,
        "vanish_as_completed": True,
    }
    owners = [{"id": "p1", "sync": sync}, {"id": "p2", "sync": sync}]
    first = sh.BuyList(TARGET)
    lists = sh.buy_lists(
        first, owners, selects=lambda profile: frozenset({profile["id"]})
    )
    assert lists == [
        first,
        sh.BuyList(OTHER, "product_only", False, True, frozenset({"p1"})),
        sh.BuyList(OTHER, "product_only", False, True, frozenset({"p2"})),
    ]


def test_a_new_line_on_a_list_with_no_such_text_has_no_older_lines():
    assert "older" not in _plan(desired=_desired(), items=[]).tracked[KEY]


def test_a_missing_line_does_not_take_the_line_of_another_part():
    """2 parts with the same text. The line of the first one is gone."""
    other = "asset2:part2"
    tracked = {**_tracked(uid="gone"), **_tracked(uid="i2", key=other)}
    tracked[other]["task_id"] = "t2"
    wanted = _desired(amount=None)[KEY]
    plan = _plan(
        tracked=tracked,
        desired={KEY: wanted, other: {**wanted, "task_id": "t2"}},
        items=[_item(uid="i2", status=sh.STATUS_COMPLETED)],
    )
    assert plan.complete == [sh.CompleteOp(other, "t2")]


def _without_line(entry, absent=None, *, uptime=0.0, items=()):
    """1 pass in which the list shows *items*."""
    return sh.plan_sync(
        now=NOW,
        tracked={KEY: entry},
        desired=_on(_desired(), TARGET),
        items_by_entity={TARGET: list(items)},
        absent=absent or {},
        uptime=uptime,
    )


def test_a_line_that_is_gone_for_5_minutes_was_taken_off():
    [entry] = _tracked().values()
    first = _without_line(entry, uptime=10.0)
    assert (first.tracked, first.absent) == ({KEY: entry}, {KEY: 10.0})
    held = _without_line(entry, first.absent, uptime=309.0)
    assert (held.tracked, held.absent) == ({KEY: entry}, {KEY: 10.0})
    off = _without_line(entry, held.absent, uptime=310.0)
    assert (off.tracked, off.absent) == ({KEY: {**entry, "dismissed": True}}, {})
    later = _without_line(off.tracked[KEY], uptime=9999.0)
    assert (later.tracked, later.absent, later.add) == (off.tracked, {}, [])


def test_a_late_line_was_not_taken_off():
    late = {**_unconfirmed(minutes_ago=19)[KEY]}
    assert _without_line(late, {KEY: 0.0}, uptime=900.0).tracked == {KEY: late}
    old = {**_unconfirmed(minutes_ago=21)[KEY]}
    assert _without_line(old, {KEY: 0.0}, uptime=900.0).tracked[KEY]["dismissed"]


def test_a_line_with_no_uid_that_comes_back_ticked_off_counts_at_once():
    """The list gives no uids. The line was there, so it is no late add."""
    entry = _tracked(uid=None)[KEY]
    gone = _without_line(entry)
    assert gone.tracked == {KEY: entry}
    ticked = _item(uid=None, status=sh.STATUS_COMPLETED)
    back = _without_line(gone.tracked[KEY], gone.absent, uptime=60.0, items=[ticked])
    assert [op.key for op in back.complete] == [KEY]
