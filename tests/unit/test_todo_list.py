"""Unit tests for the pure todo-list-sync planner (``todo_list.py``).

A task sync *is* a profile: the ``sync`` block on a profile names the external
to-do list its tasks are kept in step with, and clearing that entity is the off
switch. The planner decides, from four inputs — what each profile synced last
pass, which tasks it wants there now, what is actually on the lists, and which
optional fields those lists can hold — what to add, update, remove, and which
tasks the household has ticked off for us. Every branch is exercised here without
a Home Assistant runtime; ``todo_list_sync.py`` (the driver that reads the lists
and applies the plan) has its own suite. The ``sync`` block's own coercion rules
live with the rest of the profile, in ``test_profiles.py``.
"""

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import hk_profiles as profiles
import hk_todo_items as ti
import hk_todo_list as tm
import pytest

LIST = "todo.family"
OTHER = "todo.chores"
GHOST = "todo.gone"

M1 = "m1"
M2 = "m2"
T1 = "t1"
KEY = tm.sync_key(M1, T1)

NAME = "Change the filter"
DUE = "2026-06-14"

# 09:00 on the 15th, in the household's own offset.
NOW = datetime(2026, 6, 15, 9, 0, tzinfo=timezone(timedelta(hours=-4)))
OVERDUE_ISO = "2026-06-14T09:00:00-04:00"
SOON_ISO = "2026-06-17T09:00:00-04:00"
FAR_ISO = "2026-09-14T09:00:00-04:00"
DONE_ISO = "2026-06-15T08:00:00-04:00"
OLD_ISO = "2026-05-01T08:00:00-04:00"

# The clock of the absence, in seconds: any value, because only a difference counts.
UPTIME = 5000.0
GRACE_S = tm.ABSENT_GRACE.total_seconds()
# The first read without the line, for a line that is away for the whole grace.
GONE_AT = NOW - tm.ABSENT_GRACE

BOTH = frozenset({tm.CAP_DUE_DATE, tm.CAP_DESCRIPTION})
CAPS = {LIST: BOTH, OTHER: BOTH, GHOST: BOTH}


# ── fixtures ──────────────────────────────────────────────────────────────────


def _synced_profile(mid=M1, entity_id=LIST, filt=None, **sync):
    """A profile syncing onto *entity_id* — the whole of what a sync is now.

    No *filt* means the profile's own default: every enabled, scheduled task that
    is overdue.
    """
    return profiles.normalize_profile(
        {
            "id": mid,
            "name": mid,
            "filter": filt or {},
            "sync": {"entity_id": entity_id, **sync},
        }
    )


def _task(tid=T1, name=NAME, due=OVERDUE_ISO, **extra):
    """An ordinary, enabled, overdue task as the driver hands it over."""
    return {
        "id": tid,
        "name": name,
        "next_due": due,
        "last_completed": None,
        "enabled": True,
        "notes": "",
        **extra,
    }


def _want(tid=T1, name=NAME, due=DUE, notes="", last_completed=None, blocked=False):
    return {
        "task_id": tid,
        "name": name,
        "due": due,
        "notes": notes,
        "last_completed": last_completed,
        "blocked": blocked,
    }


# What a declarative companion that clears on recover stamps on its task (#370).
COMPANION_MANAGED_BY = {"integration": "home_keeper", "completion_blocked": True}


def _desired(wants, profile_id=M1):
    """``{profile_id: {task_id: want}}`` for one sync."""
    return {profile_id: {want["task_id"]: want for want in wants}}


def _item(summary=NAME, uid="i1", status=tm.STATUS_NEEDS_ACTION, **extra):
    """A list item already in step with what we wanted, unless *extra* says so."""
    return {
        "uid": uid,
        "summary": summary,
        "status": status,
        "due": DUE,
        "description": "",
        **extra,
    }


def _entry(
    entity_id=LIST, uid="i1", summary=NAME, due=DUE, last_completed=None, added_at=None
):
    return {
        "entity_id": entity_id,
        "uid": uid,
        "summary": summary,
        "due": due,
        "last_completed": last_completed,
        "added_at": added_at,
    }


def _added(minutes_ago=0, **kw):
    """A uid-less entry stamped *minutes_ago* — an add we have not seen back yet."""
    kw.setdefault("uid", None)
    return _entry(added_at=(NOW - timedelta(minutes=minutes_ago)).isoformat(), **kw)


def _tracked(entry=None, key=KEY):
    return {key: _entry() if entry is None else entry}


def _plan(
    *,
    synced=None,
    tracked=None,
    desired=None,
    items=None,
    lists=None,
    caps=None,
    now=NOW,
    gone=frozenset(),
    absent=None,
    uptime=UPTIME,
    **more,
):
    """Run one pass. *items* is LIST's contents (None = unreadable list)."""
    if lists is None:
        lists = {} if items is None else {LIST: items}
    return tm.plan_sync(
        synced=[_synced_profile()] if synced is None else synced,
        tracked=tracked or {},
        desired=desired or {},
        items_by_entity=lists,
        capabilities=CAPS if caps is None else caps,
        now=now,
        uptime=uptime,
        absent={} if absent is None else absent,
        gone=gone,
        **more,
    )


def _plan_gone(**kw):
    """A pass in which each missing line has been off its list for the full grace."""
    lists = kw.get("lists") or {LIST: kw.get("items", [])}
    read = {k: {item["uid"] for item in items} for k, items in lists.items()}
    kw = {"read": read, **kw}
    return _plan(absent=dict.fromkeys(kw["tracked"], UPTIME - GRACE_S), **kw)


# ── sync_key ────────────────────────────────────────────────────────────────


def test_sync_key_names_one_task_on_one_profiles_list():
    assert tm.sync_key("m1", "t1") == "m1:t1"
    # A known profile id splits it, so a profile id may hold a colon (B19-2)...
    key = tm.sync_key("kids:chores", "t1")
    assert tm.split_sync_key(key, ["kids:chores"]) == ("kids:chores", "t1")
    # ...and the longest known id wins.
    assert tm.split_sync_key(key, ["kids", "kids:chores"]) == ("kids:chores", "t1")
    assert tm.split_sync_key(key, ["kids:chores", "kids"]) == ("kids:chores", "t1")
    # A task id may hold one too.
    assert tm.split_sync_key("m1:t:1", ["m1"]) == ("m1", "t:1")
    # A key no profile matches splits at its first colon.
    assert tm.split_sync_key("m1:t:1", []) == ("m1", "t:1")
    assert tm.split_sync_key("m1:t:1", ["m"]) == ("m1", "t:1")
    assert tm.split_sync_key("m1", []) == ("m1", "")


def test_b19_2_a_profile_id_with_a_colon_settles():
    pid = "kids:chores"
    key = tm.sync_key(pid, T1)
    synced = [_synced_profile(mid=pid)]
    tracked = {key: _entry(uid="i1")}
    desired = _desired([_want()], profile_id=pid)
    plan = _plan(
        synced=synced, tracked=tracked, desired=desired, items=[_item(uid="i1")]
    )
    assert plan.add == []
    assert plan.remove == []
    assert plan.tracked == tracked
    assert tm.needs_pass(tracked=tracked, desired=desired, synced=synced) is False


def test_b10_6_a_key_splits_after_the_longest_known_profile_id():
    key = tm.sync_key("kids:weekly", "t1")
    assert tm.split_sync_key(key, ["kids:weekly"]) == ("kids:weekly", "t1")
    assert tm.split_sync_key(key, ["kids", "kids:weekly"]) == ("kids:weekly", "t1")
    assert tm.split_sync_key(key, ["kids:weekly", "kids"]) == ("kids:weekly", "t1")
    # A known id must be followed by the separator, not only be a prefix.
    assert tm.split_sync_key("kidsx:t1", ["kids"]) == ("kidsx", "t1")
    # A key of a deleted profile splits at its first colon.
    assert tm.split_sync_key(key, ["m1"]) == ("kids", "weekly:t1")
    assert tm.split_sync_key("m1:t:1", ["m1"]) == ("m1", "t:1")


def test_b10_6_a_colon_in_a_profile_id_gives_a_settled_pass():
    profile = _synced_profile("kids:weekly")
    key = tm.sync_key("kids:weekly", T1)
    tracked = _tracked(key=key)
    desired = _desired([_want()], profile_id="kids:weekly")
    assert tm.needs_pass(tracked=tracked, desired=desired, synced=[profile]) is False
    plan = _plan(synced=[profile], tracked=tracked, desired=desired, items=[_item()])
    assert (plan.add, plan.update, plan.remove, plan.complete) == ([], [], [], [])
    assert plan.tracked == tracked


# ── completed_since ───────────────────────────────────────────────────────────


def test_completed_since_reads_a_first_completion_against_no_snapshot():
    assert tm.completed_since(None, DONE_ISO) is True
    assert tm.completed_since("", DONE_ISO) is True


def test_completed_since_is_false_for_the_very_same_instant():
    assert tm.completed_since(DONE_ISO, DONE_ISO) is False


def test_completed_since_notices_a_newer_completion():
    assert tm.completed_since("2026-06-15T08:00:00-04:00", "2026-06-15T08:00:01-04:00")


def test_completed_since_reads_an_undone_completion_as_no_completion():
    # Undo moves the value backwards, or clears it: the item stays open.
    assert tm.completed_since(DONE_ISO, "2026-05-01T08:00:00-04:00") is False
    assert tm.completed_since(DONE_ISO, None) is False
    assert tm.completed_since(None, None) is False


def test_completed_since_compares_instants_rather_than_text():
    # One moment, two spellings: a change of offset is not a completion…
    assert tm.completed_since("2026-06-15T12:00:00+00:00", DONE_ISO) is False
    # …and a later completion is caught even when its text sorts earlier.
    assert tm.completed_since("2026-06-15T12:00:00+00:00", "2026-06-15T09:00:00-04:00")


def test_completed_since_refuses_to_guess_from_anything_unparsable():
    assert tm.completed_since(None, "whenever") is False
    assert tm.completed_since("rubbish", DONE_ISO) is False
    assert tm.completed_since(None, "") is False
    # A naive stamp cannot be ordered against an aware one, so it says nothing.
    assert tm.completed_since(DONE_ISO, "2026-06-16T09:00:00") is False


# ── desired_by_sync ─────────────────────────────────────────────────────────


def test_desired_by_sync_selects_what_its_profile_surfaces():
    # The skipped tasks come first on purpose: skipping one must not stop the
    # walk before it reaches the task that belongs on the list.
    tasks = [
        _task("off", name="Disabled", enabled=False),
        _task("dormant", name="Dormant", due=None),
        _task(
            "buy",
            name="Buy anode rod",
            source={"buy": {"asset_id": "a1", "part_id": "p1"}},
        ),
        _task("blank", name="   "),
        _task("nameless", name=None),
        _task("soon", name="Descale", due=SOON_ISO),
        _task("later", name="Service the boiler", due=FAR_ISO),
        _task("due", notes="Under the sink"),
    ]
    assert tm.desired_by_sync([_synced_profile()], tasks, now=NOW) == {
        M1: {
            "due": {
                "task_id": "due",
                "name": NAME,
                "due": DUE,
                "notes": "Under the sink",
                "last_completed": None,
                "blocked": False,
            }
        }
    }


def test_desired_by_sync_wants_a_completion_blocked_task_and_flags_it():
    # A synced problem sensor and a companion that clears on recover close only when
    # their sensor recovers. They go on the list as a reminder (#370), flagged so
    # the planner never reads a tick on their item as a completion. Keyed off the
    # same ``managed_by.completion_blocked`` the panel and notifications read.
    tasks = [
        _task(
            "sensor",
            name="Leak detected",
            source={"problem_sensor": {"entity_id": "binary_sensor.leak"}},
            managed_by=COMPANION_MANAGED_BY,
        ),
        _task("companion", name="Update the router", managed_by=COMPANION_MANAGED_BY),
        _task(
            "manual",
            name="Reset the meter",
            managed_by={"integration": "home_keeper", "completion_blocked": False},
        ),
    ]
    assert tm.desired_by_sync([_synced_profile()], tasks, now=NOW) == {
        M1: {
            "sensor": _want("sensor", name="Leak detected", blocked=True),
            "companion": _want("companion", name="Update the router", blocked=True),
            "manual": _want("manual", name="Reset the meter"),
        }
    }


def test_desired_by_sync_takes_its_timing_from_the_profiles_own_status():
    tasks = [_task("due"), _task("soon", due=SOON_ISO), _task("later", due=FAR_ISO)]
    soon = tm.desired_by_sync(
        [_synced_profile(filt={"status": "due_soon"})], tasks, now=NOW
    )
    assert sorted(soon[M1]) == ["due", "soon"]
    every = tm.desired_by_sync(
        [_synced_profile(filt={"status": "all"})], tasks, now=NOW
    )
    assert sorted(every[M1]) == ["due", "later", "soon"]


def test_desired_by_sync_applies_a_profiles_other_filters_too():
    synced = [_synced_profile(filt={"status": "all", "areas": ["kitchen"]})]
    tasks = [_task("in", area_id="kitchen"), _task("out", area_id="garage")]
    assert sorted(tm.desired_by_sync(synced, tasks, now=NOW)[M1]) == ["in"]


def test_desired_by_sync_honours_a_widened_due_soon_window():
    synced = [_synced_profile(filt={"status": "due_soon"})]
    tasks = [_task("later", due=FAR_ISO)]
    assert tm.desired_by_sync(synced, tasks, now=NOW) == {M1: {}}
    wide = tm.desired_by_sync(synced, tasks, now=NOW, window=timedelta(days=120))
    assert sorted(wide[M1]) == ["later"]


def test_desired_by_sync_tidies_the_summary_it_will_put_on_the_list():
    wanted = tm.desired_by_sync(
        [_synced_profile()], [_task(name=f"  {NAME}  ")], now=NOW
    )
    assert wanted[M1][T1]["name"] == NAME


def test_desired_by_sync_reduces_a_due_instant_to_the_date_a_list_holds():
    task = _task(due="2026-06-14T23:30:00-04:00")
    wanted = tm.desired_by_sync([_synced_profile()], [task], now=NOW)
    assert wanted[M1][T1]["due"] == DUE


def test_x04_1_a_utc_due_is_dated_in_home_assistants_zone_not_utc():
    # X04-1: the panel stores a one-off due (and a snooze) in UTC. 19:00 on the
    # 5th in a UTC-7 zone is 02:00 on the 6th in UTC, and the native to-do list
    # dates it the 5th (#250), so the synced list has to say the 5th too.
    evening = datetime(2026, 10, 5, 19, 0, tzinfo=timezone(timedelta(hours=-7)))
    task = _task(due="2026-10-06T02:00:00+00:00")
    wanted = tm.desired_by_sync([_synced_profile()], [task], now=evening)
    assert wanted[M1][T1]["due"] == "2026-10-05"


def test_x04_1_a_utc_due_lands_on_the_local_date_east_of_utc_too():
    # X04-1, the other side: 22:30 UTC on the 4th is 00:30 on the 5th in UTC+2.
    morning = datetime(2026, 10, 5, 9, 0, tzinfo=timezone(timedelta(hours=2)))
    task = _task(due="2026-10-04T22:30:00+00:00")
    wanted = tm.desired_by_sync([_synced_profile()], [task], now=morning)
    assert wanted[M1][T1]["due"] == "2026-10-05"


def test_desired_by_sync_carries_a_task_without_notes_as_an_empty_description():
    task = _task()
    del task["notes"]
    wanted = tm.desired_by_sync([_synced_profile()], [task], now=NOW)
    assert wanted[M1][T1]["notes"] == ""


def test_desired_by_sync_does_not_carry_the_steps():
    steps = [{"id": "a", "text": "Drain", "done": True}]
    wanted = tm.desired_by_sync([_synced_profile()], [_task()], now=NOW)
    with_steps = tm.desired_by_sync([_synced_profile()], [_task(steps=steps)], now=NOW)
    assert with_steps == wanted


def test_desired_by_sync_carries_the_completion_stamp_it_binds_against():
    task = _task(last_completed=DONE_ISO)
    wanted = tm.desired_by_sync([_synced_profile()], [task], now=NOW)
    assert wanted[M1][T1]["last_completed"] == DONE_ISO


def test_desired_by_sync_skips_a_profile_whose_sync_is_switched_off():
    # A cleared picker is the off switch, so the profile is left out of the wanted
    # map altogether — which is also how the planner knows to tidy its list.
    synced = [_synced_profile(entity_id=""), _synced_profile(mid=M2)]
    wanted = tm.desired_by_sync(synced, [_task()], now=NOW)
    assert sorted(wanted) == [M2]


def test_desired_by_sync_gives_each_profile_its_own_selection():
    synced = [
        _synced_profile(),
        _synced_profile(mid=M2, entity_id=OTHER, filt={"status": "all"}),
    ]
    tasks = [_task("due"), _task("later", due=FAR_ISO)]
    wanted = tm.desired_by_sync(synced, tasks, now=NOW)
    assert sorted(wanted[M1]) == ["due"]
    assert sorted(wanted[M2]) == ["due", "later"]


# ── putting a chore on the list ───────────────────────────────────────────────


def test_a_due_task_with_no_item_yet_is_added_to_the_list():
    plan = _plan(desired=_desired([_want(notes="Under the sink")]), items=[])
    assert plan.add == [
        tm.AddOp(KEY, LIST, NAME, due=DUE, description="Under the sink")
    ]
    assert plan.tracked == {KEY: _added()}
    assert plan.update == [] and plan.remove == [] and plan.complete == []


def test_new_items_are_added_by_due_date_then_name_then_id():
    # The ids are in the reverse order, so an add by id fails here.
    wants = [
        _want("t1", "Paint", "2026-09-14"),
        _want("t3", "Wash", "2026-06-14"),
        _want("t2", "wash", "2026-06-14"),
        _want("t4", "Évier", "2026-06-14"),
        _want("t5", "dryer", "2026-06-14"),
        _want("t6", "Zip", "2026-05-01"),
    ]
    plan = _plan(desired=_desired(wants), items=[])
    assert [op.key for op in plan.add] == [
        tm.sync_key(M1, tid) for tid in ("t6", "t5", "t4", "t2", "t3", "t1")
    ]
    # The order does not depend on the list support for due dates.
    bare = _plan(desired=_desired(wants), items=[], caps={})
    assert [op.key for op in bare.add] == [op.key for op in plan.add]


def test_a_use_task_with_no_date_is_added_last():
    wants = [_want("t1", "Air filter", ""), _want("t2", "Wash", "2026-06-14")]
    plan = _plan(desired=_desired(wants), items=[])
    assert [op.summary for op in plan.add] == ["Wash", "Air filter"]


def test_an_item_on_the_list_keeps_its_position():
    # A sooner task is added at the end. No op moves the item that is there.
    later = _want("t1", "Paint", "2026-09-14")
    sooner = _want("t2", "Wash", "2026-06-14")
    plan = _plan(
        desired=_desired([later, sooner]),
        tracked={KEY: _entry(summary="Paint", due="2026-09-14")},
        items=[_item("Paint", due="2026-09-14")],
    )
    assert [op.summary for op in plan.add] == ["Wash"]
    assert plan.update == [] and plan.remove == []


def test_the_task_that_is_due_first_adopts_an_item_with_its_name():
    wants = [_want("t1", due="2026-09-14"), _want("t2", due="2026-06-14")]
    plan = _plan(desired=_desired(wants), items=[_item()])
    assert plan.tracked[tm.sync_key(M1, "t2")]["adopted"] is True
    assert [op.key for op in plan.add] == [tm.sync_key(M1, "t1")]


def test_a_list_that_holds_neither_extra_is_told_neither():
    # A list without due dates would otherwise be told one it silently drops.
    plan = _plan(
        desired=_desired([_want(notes="Under the sink")]), items=[], caps={LIST: BOTH}
    )
    assert plan.add == [
        tm.AddOp(KEY, LIST, NAME, due=DUE, description="Under the sink")
    ]
    bare = _plan(desired=_desired([_want(notes="Under the sink")]), items=[], caps={})
    assert bare.add == [tm.AddOp(KEY, LIST, NAME, due=None, description=None)]


def test_a_task_with_no_notes_is_added_without_a_description():
    plan = _plan(desired=_desired([_want()]), items=[])
    assert plan.add == [tm.AddOp(KEY, LIST, NAME, due=DUE, description=None)]


def test_the_next_pass_binds_the_uid_of_the_item_it_added():
    # ``todo.add_item`` answers with nothing, so the uid is captured by summary.
    plan = _plan(
        tracked=_tracked(_entry(uid=None)),
        desired=_desired([_want()]),
        items=[_item(uid="captured")],
    )
    assert plan.add == [] and plan.update == [] and plan.remove == []
    assert plan.complete == []
    assert plan.tracked == {KEY: _entry(uid="captured")}


def test_an_open_item_already_reading_the_same_is_adopted():
    plan = _plan(desired=_desired([_want()]), items=[_item(uid="theirs")])
    assert plan.add == []
    assert plan.tracked == {KEY: _adopted()}


# ── an adopted item is the household's ───────────────────────────────────────


def _adopted(**kw):
    kw.setdefault("uid", "theirs")
    return {**_entry(**kw), "adopted": True}


def test_an_adopted_item_is_never_rewritten():
    # A new name, a new date and new notes: all are Home Keeper's to write on its
    # own items only. The date on the item is not a move either.
    plan = _plan(
        tracked={KEY: _adopted()},
        desired=_desired([_want(name="Swap the filter", due="2026-06-20", notes="N")]),
        items=[_item(uid="theirs", due="2026-06-18", description="Mine")],
    )
    assert plan.update == [] and plan.remove == [] and plan.add == []
    assert plan.reschedule == [] and plan.complete == []
    assert plan.tracked == {KEY: _adopted(due="2026-06-20")}


def test_an_adopted_item_stays_when_the_task_stops_matching():
    plan = _plan(
        tracked={KEY: _adopted()}, desired=_desired([]), items=[_item(uid="theirs")]
    )
    assert plan.remove == [] and plan.update == []
    assert plan.tracked == {}


def test_an_adopted_item_is_not_ticked_off_when_the_task_completes():
    plan = _plan(
        tracked={KEY: _adopted()},
        desired=_desired([_want(last_completed=DONE_ISO)]),
        items=[_item(uid="theirs")],
    )
    assert plan.update == [] and plan.remove == []
    # Settled: the same pass must not put a second line next to it.
    assert plan.add == [] and plan.tracked == {}


def test_an_adopted_item_stays_on_the_old_list_when_the_sync_moves():
    plan = _plan(
        synced=[_synced_profile(entity_id=OTHER)],
        tracked={KEY: _adopted()},
        desired=_desired([_want()]),
        lists={LIST: [_item(uid="theirs")]},
    )
    assert plan.remove == [] and plan.update == [] and plan.add == []
    assert plan.tracked == {}


def test_an_adopted_item_stays_when_the_profile_is_deleted():
    plan = _plan(synced=[], tracked={KEY: _adopted()}, items=[_item(uid="theirs")])
    assert plan.remove == []
    assert plan.tracked == {}


def test_a_tick_on_an_adopted_item_still_completes_the_task():
    plan = _plan(
        tracked={KEY: _adopted()},
        desired=_desired([_want()]),
        items=[_item(uid="theirs", status=tm.STATUS_COMPLETED)],
    )
    assert plan.complete == [tm.CompleteOp(KEY, T1)]
    assert plan.update == [] and plan.remove == []


def test_needs_pass_ignores_the_name_of_an_adopted_item():
    renamed = _desired([_want(name="Swap the filter")])
    assert _needs(tracked={KEY: _adopted()}, desired=renamed) is False
    assert _needs(tracked=_tracked(), desired=renamed) is True


def test_a_ticked_off_lookalike_is_never_adopted():
    # Last month's line, already done, must not stand in for this month's chore.
    plan = _plan(
        desired=_desired([_want()]),
        items=[_item(uid="old", status=tm.STATUS_COMPLETED)],
    )
    assert plan.add == [tm.AddOp(KEY, LIST, NAME, due=DUE)]
    assert plan.tracked == {KEY: {**_added(), "older": {"old": False}}}


# ── keeping a synced chore in step ──────────────────────────────────────────


def test_an_item_that_still_says_the_right_thing_is_left_alone():
    plan = _plan(
        tracked=_tracked(),
        desired=_desired([_want(notes="Under the sink")]),
        items=[_item(description="Under the sink")],
    )
    assert plan.add == [] and plan.update == [] and plan.remove == []
    assert plan.complete == []
    assert plan.tracked == _tracked()


def test_a_rename_a_new_date_and_new_notes_are_one_update():
    plan = _plan(
        tracked=_tracked(),
        desired=_desired(
            [_want(name="Change the water filter", due="2026-07-01", notes="Under it")]
        ),
        items=[_item()],
    )
    assert plan.update == [
        tm.UpdateOp(
            KEY,
            LIST,
            "i1",
            rename="Change the water filter",
            due="2026-07-01",
            description="Under it",
        )
    ]
    assert plan.remove == [] and plan.add == [] and plan.complete == []
    assert plan.tracked == {
        KEY: _entry(summary="Change the water filter", due="2026-07-01")
    }


def test_a_due_date_a_list_cannot_hold_is_never_diffed():
    # The churn guard: diffing a field the list drops would rewrite the same
    # item on every pass, forever.
    plan = _plan(
        tracked=_tracked(),
        desired=_desired([_want(due="2026-07-01")]),
        items=[_item(due=None)],
        caps={LIST: frozenset()},
    )
    assert plan.update == []
    # The bookkeeping still records what we wanted, so needs_pass stays quiet.
    assert plan.tracked[KEY]["due"] == "2026-07-01"
    # A list we could not read the capabilities of is read as holding neither.
    unknown = _plan(
        tracked=_tracked(),
        desired=_desired([_want(due="2026-07-01")]),
        items=[_item(due=None)],
        caps={},
    )
    assert unknown.update == []


def test_a_description_a_list_cannot_hold_is_never_diffed():
    plan = _plan(
        tracked=_tracked(),
        desired=_desired([_want(notes="Under the sink")]),
        items=[_item(description=None)],
        caps={LIST: frozenset({tm.CAP_DUE_DATE})},
    )
    assert plan.update == []


def test_an_items_due_datetime_is_compared_as_the_date_we_asked_for():
    # Some providers answer with a datetime; only the date half is ours.
    plan = _plan(
        tracked=_tracked(),
        desired=_desired([_want()]),
        items=[_item(due="2026-06-14T00:00:00+00:00")],
    )
    assert plan.update == []


def test_notes_cleared_in_home_keeper_clear_the_items_description():
    plan = _plan(
        tracked=_tracked(),
        desired=_desired([_want()]),
        items=[_item(description="Under the sink")],
    )
    assert plan.update == [tm.UpdateOp(KEY, LIST, "i1", description="")]


# ── the household's side ──────────────────────────────────────────────────────


def test_ticking_the_item_off_completes_the_task():
    plan = _plan(
        tracked=_tracked(),
        desired=_desired([_want()]),
        items=[_item(status=tm.STATUS_COMPLETED)],
    )
    assert plan.complete == [tm.CompleteOp(KEY, T1)]
    # The line they ticked is left as it is, and no second copy goes back on the
    # list while Home Keeper catches up.
    assert plan.add == [] and plan.update == [] and plan.remove == []
    assert plan.tracked == {}


def test_a_one_way_sync_never_completes_a_task_from_a_tick():
    tracked = _tracked()
    plan = _plan(
        synced=[_synced_profile(two_way=False)],
        tracked=tracked,
        desired=_desired([_want()]),
        items=[_item(status=tm.STATUS_COMPLETED)],
    )
    # Frozen, not forgotten: still being tracked is what stops the chore going
    # straight back on the list and arguing with whoever ticked it off.
    assert plan.complete == [] and plan.add == []
    assert plan.update == [] and plan.remove == []
    assert plan.tracked == tracked


def test_a_tick_on_a_completion_blocked_item_bounces_back_open():
    # Only the sensor recovering clears this task (#370). The tick does not
    # complete it: the entry is dropped and a fresh open item goes back on.
    plan = _plan(
        tracked=_tracked(),
        desired=_desired([_want(blocked=True)]),
        items=[_item(status=tm.STATUS_COMPLETED)],
    )
    assert plan.complete == []
    assert plan.add == [tm.AddOp(KEY, LIST, NAME, due=DUE)]
    assert plan.update == [] and plan.remove == []


def test_a_bounced_tick_does_not_stop_the_walk_before_the_next_task():
    # The blocked key sorts first, so a walk that stopped at it would never see
    # the ordinary tick behind it, or the vanish behind that.
    blocked, ticked, gone = (tm.sync_key(M1, t) for t in ("a", "b", "c"))
    plan = _plan_gone(
        tracked={
            blocked: _entry(uid="ia", summary="A"),
            ticked: _entry(uid="ib", summary="B"),
            gone: _entry(uid="ic", summary="C"),
        },
        desired=_desired(
            [
                _want("a", name="A", blocked=True),
                _want("b", name="B"),
                _want("c", name="C", blocked=True),
            ]
        ),
        items=[
            _item("A", uid="ia", status=tm.STATUS_COMPLETED),
            _item("B", uid="ib", status=tm.STATUS_COMPLETED),
        ],
    )
    assert plan.complete == [tm.CompleteOp(ticked, "b")]
    assert plan.add == [
        tm.AddOp(blocked, LIST, "A", due=DUE),
        tm.AddOp(gone, LIST, "C", due=DUE),
    ]


def test_a_one_way_tick_on_a_completion_blocked_item_is_frozen_as_ever():
    tracked = _tracked()
    plan = _plan(
        synced=[_synced_profile(two_way=False)],
        tracked=tracked,
        desired=_desired([_want(blocked=True)]),
        items=[_item(status=tm.STATUS_COMPLETED)],
    )
    assert plan.complete == [] and plan.add == []
    assert plan.tracked == tracked


def test_a_frozen_entry_is_released_once_its_task_stops_being_synced():
    plan = _plan(
        synced=[_synced_profile(two_way=False)],
        tracked=_tracked(),
        desired={M1: {}},
        items=[_item(status=tm.STATUS_COMPLETED)],
    )
    assert plan.tracked == {}
    assert plan.complete == [] and plan.remove == [] and plan.update == []


def test_a_tick_home_keeper_already_knows_about_is_not_sent_back():
    # Home Keeper completed the task first, so the ticked line is only the
    # record of that and nothing travels back inbound. The task is due again,
    # so the next one goes on the list beside it.
    plan = _plan(
        tracked=_tracked(),
        desired=_desired([_want(due="2026-09-14", last_completed=DONE_ISO)]),
        items=[_item(status=tm.STATUS_COMPLETED)],
    )
    assert plan.complete == [] and plan.update == [] and plan.remove == []
    assert plan.add == [tm.AddOp(KEY, LIST, NAME, due="2026-09-14")]
    fresh = _added(due="2026-09-14", last_completed=DONE_ISO)
    assert plan.tracked == {KEY: {**fresh, "older": {"i1": False}}}


# ── completed inside Home Keeper ──────────────────────────────────────────────


def test_a_completion_older_than_the_binding_is_not_a_new_completion():
    # The task was last done before this item ever went on the list, so the
    # stamp the entry was bound against *is* that completion, not a newer one.
    entry = _entry(last_completed=OLD_ISO)
    want = _want(last_completed=OLD_ISO)
    settled = _plan(tracked={KEY: entry}, desired=_desired([want]), items=[_item()])
    assert settled.update == [] and settled.add == [] and settled.complete == []
    assert settled.tracked == {KEY: entry}
    # …and a tick on that same item is still someone completing it now.
    ticked = _plan(
        tracked={KEY: entry},
        desired=_desired([want]),
        items=[_item(status=tm.STATUS_COMPLETED)],
    )
    assert ticked.complete == [tm.CompleteOp(KEY, T1)]


def test_completing_the_task_ticks_the_item_off_and_the_next_one_is_fresh():
    # A sync on an "all" profile still wants the task: completing a recurring
    # chore schedules it again. The ticked-off line stays as the record and the
    # new one goes on beside it — the history a to-do list is for.
    plan = _plan(
        tracked=_tracked(),
        desired=_desired([_want(due="2026-09-14", last_completed=DONE_ISO)]),
        items=[_item()],
    )
    assert plan.update == [tm.UpdateOp(KEY, LIST, "i1", status=tm.STATUS_COMPLETED)]
    assert plan.add == [tm.AddOp(KEY, LIST, NAME, due="2026-09-14")]
    assert plan.remove == [] and plan.complete == []
    fresh = _added(due="2026-09-14", last_completed=DONE_ISO)
    assert plan.tracked == {KEY: {**fresh, "older": {"i1": True}}}


def test_b10_9_a_completion_that_leaves_the_profile_removes_the_item():
    # The task no longer matches the profile after its completion (a one-off that
    # is done, or an overdue task that is rescheduled), so the item is removed.
    plan = _plan(
        tracked=_tracked(),
        desired={M1: {}},
        items=[_item()],
    )
    assert plan.remove == [tm.RemoveOp(KEY, LIST, "i1")]
    assert plan.tracked == {}


def test_an_undone_completion_reads_as_drift_and_never_as_a_tick():
    plan = _plan(
        tracked=_tracked(_entry(due="2026-09-14", last_completed=DONE_ISO)),
        desired=_desired([_want(due=DUE, last_completed=None)]),
        items=[_item(due="2026-09-14")],
    )
    assert plan.complete == [] and plan.remove == []
    assert plan.update == [tm.UpdateOp(KEY, LIST, "i1", due=DUE)]
    assert plan.tracked == {KEY: _entry()}


# ── an item that is simply gone ───────────────────────────────────────────────


def test_a_vanished_item_completes_the_task_when_the_sync_opted_in():
    # Todoist's todo entity drops a completed item rather than reporting it, so
    # for a sync that opted in this is how a tick reaches Home Keeper at all.
    plan = _plan_gone(tracked=_tracked(), desired=_desired([_want()]), items=[])
    assert plan.complete == [tm.CompleteOp(KEY, T1, GONE_AT)]
    assert plan.add == [] and plan.remove == [] and plan.update == []
    assert plan.tracked == {}


def test_a_vanished_completion_blocked_item_is_put_back_rather_than_completed():
    # Todoist drops a ticked item, but only the sensor recovering clears this
    # task (#370), so the vanish is read as a deletion and the item goes back.
    plan = _plan_gone(
        tracked=_tracked(), desired=_desired([_want(blocked=True)]), items=[]
    )
    assert plan.complete == []
    assert plan.add == [tm.AddOp(KEY, LIST, NAME, due=DUE)]


def test_a_vanished_item_we_never_confirmed_is_never_completed():
    # No uid means no proof our add ever landed, and completing a task on the
    # strength of a write we cannot confirm is the one mistake with no undo.
    plan = _plan(tracked=_tracked(_added()), desired=_desired([_want()]), items=[])
    assert plan.complete == []


def test_an_add_we_have_not_seen_back_yet_is_held_rather_than_repeated():
    # The CalDAV shape: the add landed, but the list cannot show it yet. Adding a
    # second one here is what minted duplicates nobody could tell apart.
    plan = _plan(tracked=_tracked(_added()), desired=_desired([_want()]), items=[])
    assert plan.add == [] and plan.complete == []
    assert plan.tracked == {KEY: _added()}


def test_an_add_still_missing_when_the_hold_runs_out_is_put_on_again():
    # Waiting longer will not tell us what happened to it, and a chore with no
    # line at all is worse than a second one.
    plan = _plan_gone(
        tracked=_tracked(_added(minutes_ago=21)),
        desired=_desired([_want()]),
        items=[_item(summary="Milk", uid="x")],
    )
    assert plan.add == [tm.AddOp(KEY, LIST, NAME, due=DUE)]
    assert plan.tracked == {KEY: _added()}


@pytest.mark.parametrize("hours", [23, 25])
def test_an_empty_list_gets_a_repeated_add_only_after_a_day(hours):
    # An empty answer can be wrong for hours, and each repeated add is 1 more line.
    plan = _plan_gone(
        tracked=_tracked(_added(minutes_ago=60 * hours)),
        desired=_desired([_want()]),
        items=[],
    )
    assert len(plan.add) == (1 if hours > 24 else 0)


def test_an_add_is_still_held_just_short_of_the_hold_running_out():
    plan = _plan(
        tracked=_tracked(_added(minutes_ago=19)),
        desired=_desired([_want()]),
        items=[],
    )
    assert plan.add == []
    # The original stamp is what keeps running: re-stamping each pass would push
    # the deadline out forever and the hold would never end.
    assert plan.tracked == {KEY: _added(minutes_ago=19)}


def test_a_stamp_already_in_the_past_is_the_one_the_hold_keeps_running_on():
    entry = _added(minutes_ago=19)
    assert ti.added_stamp(entry, now=NOW) == entry["added_at"]


def test_a_stamp_that_cannot_be_trusted_is_replaced_with_now():
    # Unparsable, absent, and from the future all mean the same thing: there is no
    # deadline here, so start one rather than holding without end.
    assert ti.added_stamp({"added_at": "whenever"}, now=NOW) == NOW.isoformat()
    assert ti.added_stamp({"added_at": None}, now=NOW) == NOW.isoformat()
    assert ti.added_stamp({}, now=NOW) == NOW.isoformat()
    assert ti.added_stamp(_added(minutes_ago=-1), now=NOW) == NOW.isoformat()


def test_a_stamp_taken_at_this_very_instant_is_kept_as_it_is():
    entry = _added()
    assert ti.added_stamp(entry, now=NOW) == entry["added_at"]


def test_the_hold_runs_out_strictly_after_the_grace_not_at_it():
    # Pins the boundary itself: exactly one grace old is still held.
    entry = _entry(uid=None, added_at=(NOW - tm.UNCONFIRMED_GRACE).isoformat())
    assert tm._add_unconfirmed(entry, now=NOW) is False
    assert tm._add_unconfirmed(entry, now=NOW + timedelta(seconds=1)) is True


def test_an_unconfirmed_add_with_no_stamp_starts_its_hold_now():
    # Bookkeeping written before the stamp existed, and the adopt path on a list
    # that hands out no uids: hold one grace rather than duplicating on sight.
    plan = _plan(
        tracked=_tracked(_entry(uid=None)), desired=_desired([_want()]), items=[]
    )
    assert plan.add == []
    assert plan.tracked == {KEY: _added()}


def test_a_stamp_that_cannot_be_read_is_replaced_rather_than_trusted():
    # "Hold, never duplicate" must not become "hold, never deliver": a stamp that
    # cannot be parsed would otherwise never age out, and the chore would never
    # reach the list at all.
    plan = _plan(
        tracked=_tracked(_entry(uid=None, added_at="whenever")),
        desired=_desired([_want()]),
        items=[],
    )
    assert plan.add == []
    assert plan.tracked == {KEY: _added()}


def test_a_stamp_from_the_future_is_replaced_rather_than_trusted():
    # A clock that jumped backwards before NTP corrected it. Left alone, ``now``
    # never gets past it and the hold never ends.
    plan = _plan(
        tracked=_tracked(_added(minutes_ago=-90)),
        desired=_desired([_want()]),
        items=[],
    )
    assert plan.add == []
    assert plan.tracked == {KEY: _added()}


def test_a_held_add_keeps_the_text_it_wrote_when_the_task_is_renamed():
    # The summary is the handle for a uid-less entry, so it has to keep saying
    # what went onto the list — not what we now want — or nothing would ever
    # match the line we are waiting for.
    plan = _plan(
        tracked=_tracked(_added()),
        desired=_desired([_want(name="Change the water filter")]),
        items=[],
    )
    assert plan.add == []
    assert plan.tracked[KEY]["summary"] == NAME


def test_a_held_add_binds_its_uid_once_the_list_can_show_it():
    plan = _plan(
        tracked=_tracked(_added()),
        desired=_desired([_want()]),
        items=[_item(uid="landed")],
    )
    assert plan.add == []
    assert plan.tracked == {KEY: _entry(uid="landed")}
    assert plan.tracked[KEY]["added_at"] is None


def test_a_vanished_item_is_re_added_when_the_sync_reads_deletion_as_deletion():
    plan = _plan_gone(
        synced=[_synced_profile(vanish_as_completed=False)],
        tracked=_tracked(),
        desired=_desired([_want()]),
        items=[],
    )
    assert plan.complete == []
    assert plan.add == [tm.AddOp(KEY, LIST, NAME, due=DUE)]


def test_a_vanished_item_is_re_added_when_the_sync_is_one_way():
    plan = _plan_gone(
        synced=[_synced_profile(two_way=False)],
        tracked=_tracked(),
        desired=_desired([_want()]),
        items=[],
    )
    assert plan.complete == []
    assert plan.add == [tm.AddOp(KEY, LIST, NAME, due=DUE)]


def test_b10_1_deleting_the_bound_item_beside_an_old_ticked_record_re_adds_it():
    # B10-1 / B09-1: last cycle's ticked line "old" stays on the list as the
    # record. The household deletes this cycle's line "i1". The uid is gone, and
    # the old record reads the same, but it is not our line: with vanish read as
    # deletion, the chore goes back on the list and nothing is completed.
    plan = _plan_gone(
        synced=[_synced_profile(vanish_as_completed=False)],
        tracked=_tracked(),
        desired=_desired([_want()]),
        items=[_item(uid="old", status=tm.STATUS_COMPLETED)],
    )
    assert plan.complete == []
    assert plan.add == [tm.AddOp(KEY, LIST, NAME, due=DUE)]


def test_b10_1_a_one_way_sync_re_adds_a_deleted_item_beside_an_old_record():
    # B10-1: with two-way off the old record froze the entry, so the deleted
    # chore never came back.
    plan = _plan_gone(
        synced=[_synced_profile(two_way=False)],
        tracked=_tracked(),
        desired=_desired([_want()]),
        items=[_item(uid="old", status=tm.STATUS_COMPLETED)],
    )
    assert plan.complete == []
    assert plan.add == [tm.AddOp(KEY, LIST, NAME, due=DUE)]


def test_b10_3_a_vanished_item_completed_in_home_keeper_is_not_completed_again():
    # B10-3: Home Keeper recorded the completion, then the line went. The line
    # going is that completion, not a second one.
    plan = _plan_gone(
        tracked=_tracked(_entry(last_completed=OLD_ISO)),
        desired=_desired([_want(last_completed=DONE_ISO)]),
        items=[],
    )
    assert plan.complete == []
    assert plan.add == [tm.AddOp(KEY, LIST, NAME, due=DUE)]


def test_b10_3_a_vanished_item_with_no_new_completion_still_completes_the_task():
    # B10-3, the other half: the snapshot and the task agree, so the line going
    # is the household's tick and the task completes.
    plan = _plan_gone(
        tracked=_tracked(_entry(last_completed=OLD_ISO)),
        desired=_desired([_want(last_completed=OLD_ISO)]),
        items=[],
    )
    assert plan.complete == [tm.CompleteOp(KEY, T1, GONE_AT)]


def test_b10_3_two_profiles_ticking_one_task_complete_it_once():
    # B10-3: two profiles hold one task on two lists and both lines are ticked in
    # one snapshot. That is one chore done, so one completion, and neither list
    # gets the chore straight back.
    key2 = tm.sync_key(M2, T1)
    plan = _plan(
        synced=[_synced_profile(), _synced_profile(mid=M2, entity_id=OTHER)],
        tracked={KEY: _entry(), key2: _entry(entity_id=OTHER, uid="o1")},
        desired={M1: {T1: _want()}, M2: {T1: _want()}},
        lists={
            LIST: [_item(status=tm.STATUS_COMPLETED)],
            OTHER: [_item(uid="o1", status=tm.STATUS_COMPLETED)],
        },
    )
    assert plan.complete == [tm.CompleteOp(KEY, T1)]
    assert plan.add == [] and plan.tracked == {}


def test_b10_3_two_profiles_whose_lines_vanish_together_complete_the_task_once():
    key2 = tm.sync_key(M2, T1)
    plan = _plan_gone(
        synced=[_synced_profile(), _synced_profile(mid=M2, entity_id=OTHER)],
        tracked={KEY: _entry(), key2: _entry(entity_id=OTHER, uid="o1")},
        desired={M1: {T1: _want()}, M2: {T1: _want()}},
        lists={LIST: [], OTHER: []},
    )
    assert plan.complete == [tm.CompleteOp(KEY, T1, GONE_AT)]
    assert plan.add == [] and plan.tracked == {}


def test_b10_3_two_tasks_ticked_in_one_pass_still_complete_each():
    # The dedupe is per task: two different tasks both complete.
    key2 = tm.sync_key(M1, "t2")
    plan = _plan(
        tracked={KEY: _entry(), key2: _entry(uid="i2", summary="Other")},
        desired=_desired([_want(), _want(tid="t2", name="Other")]),
        items=[
            _item(status=tm.STATUS_COMPLETED),
            _item(summary="Other", uid="i2", status=tm.STATUS_COMPLETED),
        ],
    )
    assert plan.complete == [tm.CompleteOp(KEY, T1), tm.CompleteOp(key2, "t2")]


def test_a_vanished_item_whose_task_stopped_matching_is_simply_forgotten():
    plan = _plan_gone(tracked=_tracked(), desired={M1: {}}, items=[])
    assert plan.complete == [] and plan.add == [] and plan.remove == []
    assert plan.tracked == {}


# ── a line that is missing for a while ────────────────────────────────────────


def _pass(since, uptime, *, items=(), want=True, synced=None, entry=None, lists=None):
    """1 pass at *uptime*, with the line missing since *since* (None = it was there)."""
    return _plan(
        synced=synced,
        tracked=_tracked(entry),
        desired=_desired([_want()] if want else []),
        items=list(items),
        lists=lists,
        uptime=uptime,
        absent={} if since is None else {KEY: since},
    )


def test_the_first_read_without_the_line_completes_nothing():
    # A list can give no items for 1 read: a slow start, an error of its service.
    plan = _pass(None, 100.0)
    assert plan.complete == [] and plan.add == []
    assert plan.tracked == _tracked()
    assert plan.absent == {KEY: 100.0}


def test_the_line_counts_as_gone_at_the_end_of_the_grace_and_not_before():
    early = _pass(100.0, 100.0 + GRACE_S - 1)
    assert early.complete == [] and early.add == []
    # The time keeps running from the first read without the line.
    assert early.absent == {KEY: 100.0} and early.tracked == _tracked()
    done = _pass(100.0, 100.0 + GRACE_S)
    assert done.complete == [tm.CompleteOp(KEY, T1, GONE_AT)]
    assert done.absent == {} and done.tracked == {}


def test_a_read_that_shows_the_line_starts_the_time_again():
    assert _pass(100.0, 200.0, items=[_item()]).absent == {}


def test_a_list_that_cannot_be_read_starts_the_time_again():
    plan = _pass(100.0, 9000.0, lists={})
    assert plan.complete == [] and plan.absent == {}
    assert plan.tracked == _tracked()


@pytest.mark.parametrize("toggle", ["two_way", "vanish_as_completed"])
def test_a_missing_line_is_not_added_twice_when_a_deletion_is_a_deletion(toggle):
    # The line can come back, and then a second copy would stay for good.
    plan = _pass(None, 100.0, synced=[_synced_profile(**{toggle: False})])
    assert plan.add == [] and plan.tracked == _tracked()


@pytest.mark.parametrize("synced", [None, []])
def test_a_missing_line_that_nobody_wants_now_is_removed_when_it_comes_back(synced):
    held = _pass(None, 100.0, want=False, synced=synced)
    assert held.tracked == _tracked()
    back = _pass(100.0, 200.0, want=False, synced=synced, items=[_item()])
    assert back.remove == [tm.RemoveOp(KEY, LIST, "i1")]
    assert back.tracked == {}


def test_a_late_add_that_nobody_wants_now_is_held_until_it_shows():
    held = _pass(None, 100.0, want=False, entry=_added())
    assert held.tracked == {KEY: _added()}
    back = _pass(None, 200.0, want=False, entry=_added(), items=[_item()])
    assert back.remove == [tm.RemoveOp(KEY, LIST, "i1")]


def test_the_record_of_the_last_time_is_never_a_tick_on_the_new_line():
    # Home Keeper added this line next to the ticked one. Someone deleted or renamed
    # it before a pass saw it, so only the old record reads the same.
    tracked = _tracked({**_added(minutes_ago=21), "older": {"old": False}})
    record = _item(uid="old", status=tm.STATUS_COMPLETED)
    plan = _plan_gone(tracked=tracked, desired=_desired([_want()]), items=[record])
    assert plan.complete == []
    assert plan.add == [tm.AddOp(KEY, LIST, NAME, due=DUE)]
    # A tick on the new line still counts.
    ticked = _item(uid="new", status=tm.STATUS_COMPLETED)
    plan = _plan(tracked=tracked, desired=_desired([_want()]), items=[record, ticked])
    assert plan.complete == [tm.CompleteOp(KEY, T1)]


@pytest.mark.parametrize("was_open", [True, False])
def test_an_older_line_that_is_open_is_ours_only_if_the_list_reused_it(was_open):
    # A list can open its ticked item again for the new line. But a line that was
    # open at the add is the one that the same pass ticked off, shown late.
    plan = _plan(
        tracked=_tracked({**_added(), "older": {"old": was_open}}),
        desired=_desired([_want()]),
        items=[_item(uid="old")],
    )
    assert plan.tracked[KEY]["uid"] == (None if was_open else "old")


def test_a_sync_that_is_off_waits_for_its_late_line_beside_the_old_record():
    entry = {**_added(), "older": {"old": False}}
    record = _item(uid="old", status=tm.STATUS_COMPLETED)
    held = _plan(synced=[], tracked=_tracked(entry), items=[record])
    assert held.tracked == {KEY: entry}
    shown = _plan(synced=[], tracked=_tracked(entry), items=[record, _item(uid="new")])
    assert shown.remove == [tm.RemoveOp(KEY, LIST, "new")]


@pytest.mark.parametrize("synced", [None, []])
def test_a_missing_line_does_not_take_the_line_of_a_task_with_the_same_name(synced):
    # 2 filters with 1 name. The line of the first goes away. If it took the line of
    # the second, the second task would complete instead.
    other = tm.sync_key(M1, "t2")
    plan = _plan(
        synced=synced,
        tracked={KEY: _entry(uid="i1"), other: _entry(uid="i2")},
        desired=_desired([_want(), _want("t2")]),
        items=[_item(uid="i2")],
    )
    assert plan.absent == {KEY: UPTIME}
    assert plan.tracked[KEY] == _entry(uid="i1")
    assert plan.complete == []


# ── a task that stopped being synced ────────────────────────────────────────


def test_a_task_that_stopped_matching_has_its_open_item_removed():
    plan = _plan(tracked=_tracked(), desired={M1: {}}, items=[_item()])
    assert plan.remove == [tm.RemoveOp(KEY, LIST, "i1")]
    assert plan.add == [] and plan.update == [] and plan.complete == []
    assert plan.tracked == {}


def test_a_task_that_stopped_matching_leaves_a_ticked_off_item_as_the_record():
    plan = _plan(
        tracked=_tracked(),
        desired={M1: {}},
        items=[_item(status=tm.STATUS_COMPLETED)],
    )
    assert plan.remove == [] and plan.update == [] and plan.complete == []
    assert plan.tracked == {}


# ── moving, switching off, deleting ───────────────────────────────────────────


def test_pointing_a_sync_at_another_list_moves_the_chore():
    plan = _plan(
        tracked=_tracked(_entry(entity_id=OTHER)),
        desired=_desired([_want()]),
        lists={OTHER: [_item()], LIST: []},
    )
    assert plan.remove == [tm.RemoveOp(KEY, OTHER, "i1")]
    assert plan.add == [tm.AddOp(KEY, LIST, NAME, due=DUE)]
    assert plan.tracked == {KEY: _added()}


def test_deleting_a_sync_clears_what_it_wrote():
    # Turning a sync off clears its chores: leaving them behind strands them
    # on a list nothing updates any more.
    plan = _plan(synced=[], tracked=_tracked(), desired={}, items=[_item()])
    assert plan.remove == [tm.RemoveOp(KEY, LIST, "i1")]
    assert plan.add == [] and plan.complete == []
    assert plan.tracked == {}


def test_clearing_a_syncs_list_clears_what_it_wrote():
    plan = _plan(
        synced=[_synced_profile(entity_id="")],
        tracked=_tracked(),
        desired={},
        items=[_item()],
    )
    assert plan.remove == [tm.RemoveOp(KEY, LIST, "i1")]
    assert plan.tracked == {}


def test_a_deleted_sync_leaves_a_ticked_off_item_as_the_record():
    plan = _plan(
        synced=[],
        tracked=_tracked(),
        desired={},
        items=[_item(status=tm.STATUS_COMPLETED)],
    )
    assert plan.remove == [] and plan.update == [] and plan.complete == []
    assert plan.tracked == {}


def test_a_deleted_sync_forgets_an_item_that_is_already_gone():
    plan = _plan_gone(synced=[], tracked=_tracked(), desired={}, items=[])
    assert plan.remove == [] and plan.complete == []
    assert plan.tracked == {}


def test_a_deleted_sync_finds_its_line_by_uid_after_someone_renamed_it():
    plan = _plan(
        synced=[],
        tracked=_tracked(),
        desired={},
        items=[_item(summary="Filter (renamed by hand)")],
    )
    assert plan.remove == [tm.RemoveOp(KEY, LIST, "i1")]


def test_two_deleted_entries_reading_the_same_never_clear_one_line_twice():
    plan = _plan(
        synced=[],
        tracked={"m5:a": _added(), "m6:a": _added()},
        desired={},
        items=[_item(uid="only")],
    )
    assert plan.remove == [tm.RemoveOp("m5:a", LIST, "only")]
    # The line of the second one can still be on its way, so it is held.
    assert plan.tracked == {"m6:a": _added()}


# ── lists we could not see, and synced we could not plan ─────────────────────


def test_an_unreadable_list_is_left_strictly_alone():
    # Unreadable is not empty: a to-do integration that failed to load must not
    # make the sync forget what it put there.
    tracked = _tracked()
    plan = _plan(tracked=tracked, desired=_desired([_want()]), items=None)
    assert plan.add == [] and plan.remove == []
    assert plan.update == [] and plan.complete == []
    assert plan.tracked == tracked


def test_an_unreadable_list_is_left_alone_while_tidying_up_too():
    tracked = _tracked()
    plan = _plan(synced=[], tracked=tracked, desired={}, items=None)
    assert plan.remove == [] and plan.complete == []
    assert plan.tracked == tracked


def test_an_entry_naming_a_list_nobody_read_is_carried_forward():
    tracked = _tracked(_entry(entity_id=GHOST))
    plan = _plan(tracked=tracked, desired=_desired([_want()]), items=[_item()])
    assert plan.remove == [] and plan.update == []
    assert plan.tracked[KEY] == tracked[KEY]


def test_a_chore_moved_onto_a_list_nobody_could_read_still_leaves_the_old_one():
    # Half a move: the old line comes off, and the new one waits for a pass that
    # can actually see where it is going.
    plan = _plan(
        synced=[_synced_profile(entity_id=GHOST)],
        tracked=_tracked(),
        desired=_desired([_want()]),
        lists={LIST: [_item()]},
    )
    assert plan.remove == [tm.RemoveOp(KEY, LIST, "i1")]
    assert plan.add == [] and plan.tracked == {}


def test_b10_2_a_chore_on_a_list_that_is_gone_moves_to_the_new_one():
    # B10-2: the old list was renamed or its integration removed, and the profile
    # now points at LIST. The old line went with the old list, so the chore goes
    # on the new list rather than waiting for a list that will never come back.
    plan = _plan(
        tracked=_tracked(_entry(entity_id=GHOST)),
        desired=_desired([_want()]),
        items=[],
        gone=frozenset({GHOST}),
    )
    assert plan.remove == []
    assert plan.add == [tm.AddOp(KEY, LIST, NAME, due=DUE)]
    assert plan.tracked == {KEY: _added()}


def test_b10_2_a_chore_already_on_the_new_list_is_adopted_when_the_old_is_gone():
    # B10-2, entity rename: the line is already on the list under its new id. The
    # planner cannot tell it from a line a person wrote, so it is adopted.
    plan = _plan(
        tracked=_tracked(_entry(entity_id=GHOST)),
        desired=_desired([_want()]),
        items=[_item(uid="n1")],
        gone=frozenset({GHOST}),
    )
    assert plan.add == []
    assert plan.tracked == {KEY: _adopted(uid="n1")}


def test_b10_2_a_target_that_is_gone_keeps_its_bookkeeping():
    # A configured list that does not exist is a setting to fix, not a move:
    # nothing is dropped until the user points the profile somewhere else.
    tracked = _tracked()
    plan = _plan(
        tracked=tracked,
        desired=_desired([_want()]),
        items=None,
        gone=frozenset({LIST}),
    )
    assert plan.tracked == tracked


def test_b10_2_a_deleted_sync_on_a_list_that_is_gone_forgets_its_entry():
    plan = _plan(
        synced=[],
        tracked=_tracked(),
        desired={},
        items=None,
        gone=frozenset({LIST}),
    )
    assert plan.remove == [] and plan.tracked == {}


def test_a_wanted_sync_that_is_not_configured_at_all_is_skipped():
    plan = _plan(desired={"ghost": {T1: _want()}, M1: {T1: _want()}}, items=[])
    assert plan.add == [tm.AddOp(KEY, LIST, NAME, due=DUE)]
    assert sorted(plan.tracked) == [KEY]


def test_one_unreadable_list_does_not_stop_another_sync_being_planned():
    plan = _plan(
        synced=[_synced_profile(), _synced_profile(mid=M2, entity_id=OTHER)],
        desired={M1: {T1: _want()}, M2: {T1: _want()}},
        lists={OTHER: []},
    )
    assert plan.add == [tm.AddOp(tm.sync_key(M2, T1), OTHER, NAME, due=DUE)]


# ── several synced, one list ─────────────────────────────────────────────────


def test_two_syncs_hold_the_same_task_on_two_lists():
    plan = _plan(
        synced=[_synced_profile(), _synced_profile(mid=M2, entity_id=OTHER)],
        desired={M1: {T1: _want()}, M2: {T1: _want()}},
        lists={LIST: [], OTHER: []},
    )
    assert plan.add == [
        tm.AddOp("m1:t1", LIST, NAME, due=DUE),
        tm.AddOp("m2:t1", OTHER, NAME, due=DUE),
    ]
    assert plan.tracked["m1:t1"]["entity_id"] == LIST
    assert plan.tracked["m2:t1"]["entity_id"] == OTHER


def test_two_syncs_on_one_list_never_share_a_line():
    plan = _plan(
        synced=[_synced_profile(), _synced_profile(mid=M2)],
        desired={M1: {T1: _want()}, M2: {T1: _want()}},
        items=[_item(uid="only")],
    )
    # The first adopts the line that is there; the second gets one of its own.
    assert plan.add == [tm.AddOp("m2:t1", LIST, NAME, due=DUE)]
    assert plan.tracked["m1:t1"]["uid"] == "only"
    assert plan.tracked["m2:t1"]["uid"] is None


def test_two_tasks_reading_the_same_never_share_a_line():
    # One line, two tasks reading the same: the first claims it, and the second is
    # left holding an add it cannot confirm. It waits rather than putting a second
    # line up — the one line already there may well be its own.
    plan = _plan(
        tracked={"m1:t1": _entry(uid=None), "m1:t2": _entry(uid=None)},
        desired={M1: {T1: _want(), "t2": _want(tid="t2")}},
        items=[_item(uid="only")],
    )
    assert plan.tracked["m1:t1"]["uid"] == "only"
    assert plan.tracked["m1:t2"]["uid"] is None
    assert plan.tracked["m1:t2"]["added_at"] == NOW.isoformat()
    assert plan.add == []


# ── which list item a tracked entry points at ─────────────────────────────────


def test_the_uid_wins_over_a_lookalike_summary():
    plan = _plan(
        tracked=_tracked(),
        desired={M1: {}},
        items=[
            _item(uid="other"),
            _item(uid="i1", summary="Change the filter (renamed by hand)"),
        ],
    )
    assert plan.remove == [tm.RemoveOp(KEY, LIST, "i1")]


def test_a_uid_that_no_longer_exists_falls_back_to_the_summary():
    plan = _plan(
        tracked=_tracked(_entry(uid="gone")),
        desired={M1: {}},
        items=[_item(uid="fresh")],
    )
    assert plan.remove == [tm.RemoveOp(KEY, LIST, "fresh")]


def test_an_open_item_wins_over_a_ticked_off_one_reading_the_same():
    plan = _plan(
        tracked=_tracked(_entry(uid=None)),
        desired={M1: {}},
        items=[_item(uid="old", status=tm.STATUS_COMPLETED), _item(uid="live")],
    )
    assert plan.remove == [tm.RemoveOp(KEY, LIST, "live")]


def test_a_ticked_off_item_is_matched_when_it_is_the_only_one():
    # The tick we are looking for is on the line we added, so falling through to
    # it is what closes the loop.
    plan = _plan(
        tracked=_tracked(_entry(uid=None)),
        desired=_desired([_want()]),
        items=[_item(uid="old", status=tm.STATUS_COMPLETED)],
    )
    assert plan.complete == [tm.CompleteOp(KEY, T1)]


def test_an_unconfirmed_add_never_reads_the_line_it_replaced_as_a_tick():
    # A recurring chore just completed inside Home Keeper: the old line is ticked
    # off, the fresh one is not readable yet, and matching by summary lands on the
    # predecessor. Reading that as the household's tick would complete the task a
    # second time and strand the new line for good — so it waits instead.
    plan = _plan(
        tracked=_tracked(_added(last_completed=DONE_ISO)),
        desired=_desired([_want(last_completed=DONE_ISO)]),
        items=[_item(uid="old", status=tm.STATUS_COMPLETED)],
    )
    assert plan.complete == []
    assert plan.add == [] and plan.update == [] and plan.remove == []
    assert plan.tracked == {KEY: _added(last_completed=DONE_ISO)}


def test_a_tick_still_lands_once_the_unconfirmed_add_has_waited_its_grace():
    plan = _plan(
        tracked=_tracked(_added(minutes_ago=21, last_completed=DONE_ISO)),
        desired=_desired([_want(last_completed=DONE_ISO)]),
        items=[_item(uid="old", status=tm.STATUS_COMPLETED)],
    )
    assert plan.complete == [tm.CompleteOp(KEY, T1)]


def test_an_item_with_no_uid_at_all_is_addressed_by_its_text():
    plan = _plan(
        tracked=_tracked(_entry(uid=None)),
        desired={M1: {}},
        items=[{"summary": NAME, "status": tm.STATUS_NEEDS_ACTION}],
    )
    assert plan.remove == [tm.RemoveOp(KEY, LIST, NAME)]
    # "" is the absence of a uid, not a uid, so it is addressed by text too.
    blank = _plan(
        tracked=_tracked(_entry(uid=None)),
        desired={M1: {}},
        items=[_item(uid="")],
    )
    assert blank.remove == [tm.RemoveOp(KEY, LIST, NAME)]


def test_a_uid_we_hold_outlives_a_response_that_stopped_reporting_one():
    # Some providers answer without uids. Forgetting ours would throw away the
    # binding we have, so the item's uid only replaces it when there is one.
    plan = _plan(
        tracked=_tracked(),
        desired=_desired([_want()]),
        items=[{"summary": NAME, "status": tm.STATUS_NEEDS_ACTION, "due": DUE}],
    )
    assert plan.update == []
    assert plan.tracked == {KEY: _entry(uid="i1")}


def test_a_task_id_with_a_colon_of_its_own_still_finds_its_sync():
    # Only the first colon separates the two halves of a key: task ids are
    # opaque and may well hold one.
    key = tm.sync_key(M1, "t:1")
    desired = {M1: {"t:1": _want(tid="t:1")}}
    plan = _plan(tracked={key: _entry()}, desired=desired, items=[_item()])
    assert plan.remove == [] and plan.update == [] and plan.add == []
    assert plan.tracked == {key: _entry()}
    assert (
        tm.needs_pass(
            tracked={key: _entry()}, desired=desired, synced=[_synced_profile()]
        )
        is False
    )


def test_a_blank_uid_is_the_absence_of_a_uid_on_both_sides():
    # "" is not a uid to match on: matching it would bind the entry to whichever
    # unrelated item also lacks one.
    plan = _plan(
        tracked=_tracked(_entry(uid="")),
        desired={M1: {}},
        items=[_item(uid="", summary="Something else"), _item(uid="x")],
    )
    assert plan.remove == [tm.RemoveOp(KEY, LIST, "x")]


# ── lists_to_read ─────────────────────────────────────────────────────────────


def test_lists_to_read_covers_every_sync_and_everything_still_held():
    tracked = {
        "m1:t1": _entry(entity_id=OTHER),
        "m1:t2": _entry(entity_id=LIST),
        "m2:t1": _entry(entity_id=LIST),
    }
    synced = [_synced_profile(), _synced_profile(mid=M2, entity_id="")]
    assert tm.lists_to_read(tracked, synced) == [OTHER, LIST]


def test_lists_to_read_still_names_a_list_a_deleted_sync_left_behind():
    # Deleting a sync must not blind the next pass to the list it has to tidy.
    assert tm.lists_to_read({"m1:t1": _entry(entity_id=OTHER)}, []) == [OTHER]
    assert tm.lists_to_read({}, []) == []
    assert tm.lists_to_read({}, [_synced_profile()]) == [LIST]


def test_lists_to_read_says_nothing_about_an_entry_with_no_list_of_its_own():
    assert tm.lists_to_read({"m1:t1": {"summary": NAME}}, []) == []
    assert tm.lists_to_read({"m1:t1": {"entity_id": ""}}, []) == []


# ── needs_pass ────────────────────────────────────────────────────────────────


def _needs(tracked=None, desired=None, synced=None):
    return tm.needs_pass(
        tracked=tracked or {},
        desired=desired or {},
        synced=[_synced_profile()] if synced is None else synced,
    )


def test_needs_pass_is_false_for_a_settled_sync():
    # The common case: nothing changed, so no to-do list is read at all.
    assert _needs(tracked=_tracked(), desired=_desired([_want()])) is False
    assert _needs() is False
    # Including one whose task was last done before it was ever synced: the
    # stamp it is bound against is that completion, not a newer one.
    old = _desired([_want(last_completed=OLD_ISO)])
    assert _needs(tracked={KEY: _entry(last_completed=OLD_ISO)}, desired=old) is False


def test_needs_pass_notices_a_task_that_started_matching():
    assert _needs(desired=_desired([_want()])) is True


def test_needs_pass_notices_a_task_that_stopped_matching():
    assert _needs(tracked=_tracked(), desired={M1: {}}) is True


def test_needs_pass_notices_a_rename():
    renamed = _desired([_want(name="Change the water filter")])
    assert _needs(tracked=_tracked(), desired=renamed) is True


def test_needs_pass_notices_a_rescheduled_task():
    assert _needs(tracked=_tracked(), desired=_desired([_want(due="2026-07-01")])) is (
        True
    )


def test_needs_pass_notices_a_completion_made_inside_home_keeper():
    done = _desired([_want(last_completed=DONE_ISO)])
    assert _needs(tracked=_tracked(), desired=done) is True


def test_needs_pass_notices_a_profile_that_went_away_or_lost_its_list():
    desired = _desired([_want()])
    assert _needs(tracked=_tracked(), desired=desired, synced=[]) is True
    assert (
        _needs(
            tracked=_tracked(), desired=desired, synced=[_synced_profile(entity_id="")]
        )
        is True
    )


def test_needs_pass_notices_a_profile_pointed_at_another_list():
    tracked = {KEY: _entry(entity_id=OTHER)}
    assert _needs(tracked=tracked, desired=_desired([_want()])) is True


def test_needs_pass_keeps_looking_past_an_entry_that_is_in_step():
    # One settled chore must not end the walk before the drifted one behind it.
    tracked = {
        tm.sync_key(M2, T1): _entry(),  # in step…
        KEY: _entry(summary="Stale name"),  # …and this one has drifted
    }
    desired = {M1: {T1: _want()}, M2: {T1: _want()}}
    synced = [_synced_profile(), _synced_profile(mid=M2)]
    assert tm.needs_pass(tracked=tracked, desired=desired, synced=synced) is True


def test_needs_pass_notices_a_profile_switched_off_with_items_still_out_there():
    # Clearing a profile's list drops it out of the wanted map altogether, so its
    # bookkeeping is the only thing left saying there is tidying up to do.
    assert _needs(
        tracked=_tracked(), desired={}, synced=[_synced_profile(entity_id="")]
    ) is (True)
    assert _needs(tracked=_tracked(), desired={}, synced=[]) is True


# ── the retry contract ────────────────────────────────────────────────────────


def test_every_operation_names_the_task_it_belongs_to():
    # The driver puts a tracked entry back when a call fails, so every op has to
    # say which entry that is.
    added = _plan(desired=_desired([_want()]), items=[]).add[0]
    assert added.key == KEY
    removed = _plan(tracked=_tracked(), desired={M1: {}}, items=[_item()]).remove[0]
    assert removed.key == KEY
    ticked = _plan(
        tracked=_tracked(),
        desired=_desired([_want(last_completed=DONE_ISO)]),
        items=[_item()],
    ).update[0]
    assert ticked.key == KEY
    done = _plan(
        tracked=_tracked(),
        desired=_desired([_want()]),
        items=[_item(status=tm.STATUS_COMPLETED)],
    ).complete[0]
    assert done.key == KEY


# ── everything at once ────────────────────────────────────────────────────────


def test_every_tracked_entry_is_planned_independently_in_one_pass():
    """A household runs several syncing profiles, never in step with each other.

    Every branch of the walk ends by moving on to the next entry — one chore
    being handled must never stop the next from being looked at.
    """
    synced = [
        _synced_profile("m1", LIST),
        _synced_profile("m3", ""),  # a profile whose sync was switched off
        _synced_profile("m9", OTHER),
    ]
    desired = {
        "m1": {
            "a": _want("a", name="Descale the kettle"),
            "c": _want("c", name="Clean the gutters"),
            "d": _want(
                "d",
                name="Change the smoke alarm",
                due="2026-09-14",
                last_completed=DONE_ISO,
            ),
            "e": _want("e", name="Bleed the radiators"),
            "f": _want("f", name="Wash the windows"),
            "h": _want("h", name="Sweep the chimney"),
            "i": _want("i", name="Oil the hinges"),
            "k": _want("k", name="Test the RCD"),
            "m": _want("m", name="Prune the hedge"),
            "z": _want("z", name="Defrost the freezer"),
        },
        "m9": {"a": _want("a", name="Rake the leaves")},
    }
    tracked = {
        # In step: left exactly as it is.
        "m1:a": _entry(uid="ia", summary="Descale the kettle"),
        # Its task stopped matching: the open line comes off.
        "m1:b": _entry(uid="ib", summary="Mop the floor"),
        # Ticked off on the list while the task is open: the task gets completed.
        "m1:c": _entry(uid="ic", summary="Clean the gutters"),
        # Completed inside Home Keeper: tick the line off, add the next one.
        "m1:d": _entry(uid="id", summary="Change the smoke alarm"),
        # Vanished, and we hold a uid: the sync reads that as done.
        "m1:e": _entry(uid="ie", summary="Bleed the radiators"),
        # Vanished with no uid to vouch for it, and the hold has run out: put it
        # back rather than leaving the chore with no line at all.
        "m1:f": _added(minutes_ago=21, summary="Wash the windows"),
        # Vanished, and nobody wants it any more.
        "m1:g": _entry(uid="ig", summary="Polish the taps"),
        # Left on the list this sync used to point at.
        "m1:h": _entry(entity_id=OTHER, uid="ih", summary="Sweep the chimney"),
        # On a list nobody could read.
        "m1:i": _entry(entity_id=GHOST, uid="ii", summary="Oil the hinges"),
        # Ticked off, and its task stopped matching: the line is the record.
        "m1:j": _entry(uid="ij", summary="Hoover the stairs"),
        # Its profile is still there, with its list picker cleared.
        "m3:a": _entry(uid="i3", summary="Book the service"),
        # Its profile was deleted outright.
        "m5:a": _entry(uid="i5a", summary="Change the batteries"),
        "m5:b": _entry(uid="i5b", summary="Flush the boiler"),
        "m5:c": _entry(uid="i5c", summary="Seal the deck"),
        "m5:d": _entry(entity_id=GHOST, uid="i5d", summary="Wax the car"),
        # Added a moment ago and not readable back yet: held, never repeated.
        "m1:m": _added(summary="Prune the hedge"),
        # Renamed since it was synced.
        "m9:a": _entry(entity_id=OTHER, uid="i9", summary="Rake up the leaves"),
    }
    plan = tm.plan_sync(
        uptime=UPTIME,
        absent=dict.fromkeys(tracked, UPTIME - GRACE_S),
        synced=synced,
        tracked=tracked,
        desired=desired,
        items_by_entity={
            LIST: [
                _item("Descale the kettle", "ia"),
                _item("Mop the floor", "ib"),
                _item("Clean the gutters", "ic", tm.STATUS_COMPLETED),
                _item("Change the smoke alarm", "id"),
                _item("Hoover the stairs", "ij", tm.STATUS_COMPLETED),
                _item("Book the service", "i3"),
                _item("Change the batteries", "i5a"),
                _item("Flush the boiler", "i5b", tm.STATUS_COMPLETED),
                _item("Test the RCD", "ik"),
            ],
            OTHER: [
                _item("Sweep the chimney", "ih"),
                _item("Rake up the leaves", "i9"),
            ],
        },
        read={LIST: {"ia"}},
        capabilities=CAPS,
        now=NOW,
    )
    assert plan.remove == [
        tm.RemoveOp("m1:b", LIST, "ib"),
        tm.RemoveOp("m1:h", OTHER, "ih"),
        tm.RemoveOp("m3:a", LIST, "i3"),
        tm.RemoveOp("m5:a", LIST, "i5a"),
    ]
    assert plan.update == [
        tm.UpdateOp("m1:d", LIST, "id", status=tm.STATUS_COMPLETED),
        tm.UpdateOp("m9:a", OTHER, "i9", rename="Rake the leaves"),
    ]
    assert plan.complete == [
        tm.CompleteOp("m1:c", "c"),
        tm.CompleteOp("m1:e", "e", GONE_AT),
    ]
    assert plan.add == [
        # By due date, then by name.
        tm.AddOp("m1:z", LIST, "Defrost the freezer", due=DUE),
        tm.AddOp("m1:h", LIST, "Sweep the chimney", due=DUE),
        tm.AddOp("m1:f", LIST, "Wash the windows", due=DUE),
        tm.AddOp("m1:d", LIST, "Change the smoke alarm", due="2026-09-14"),
    ]
    assert plan.tracked == {
        "m1:a": _entry(uid="ia", summary="Descale the kettle"),
        "m1:d": {
            **_added(
                summary="Change the smoke alarm",
                due="2026-09-14",
                last_completed=DONE_ISO,
            ),
            # The line that this pass ticks off.
            "older": {"id": True},
        },
        "m1:f": _added(summary="Wash the windows"),
        "m1:h": _added(summary="Sweep the chimney"),
        "m1:i": _entry(entity_id=GHOST, uid="ii", summary="Oil the hinges"),
        # Adopted: a line already reading the same is never duplicated.
        "m1:k": {**_entry(uid="ik", summary="Test the RCD"), "adopted": True},
        # Held: its add is unconfirmed and still inside the grace.
        "m1:m": _added(summary="Prune the hedge"),
        "m1:z": _added(summary="Defrost the freezer"),
        "m5:d": _entry(entity_id=GHOST, uid="i5d", summary="Wax the car"),
        "m9:a": _entry(entity_id=OTHER, uid="i9", summary="Rake the leaves"),
    }


# ── a line the user renamed on the list ───────────────────────────────────────


def test_a_line_renamed_on_the_list_keeps_the_new_name():
    plan = _plan(
        tracked=_tracked(),
        desired=_desired([_want(due="2026-07-01")]),
        items=[_item(summary="Filter, the big one")],
    )
    # The title is left alone; the due date still syncs.
    assert plan.update == [tm.UpdateOp(KEY, LIST, "i1", due="2026-07-01")]
    assert plan.tracked == {
        KEY: {
            **_entry(summary="Filter, the big one", due="2026-07-01"),
            "user_named": True,
        }
    }


def test_a_user_named_line_is_not_renamed_when_the_task_is():
    tracked = _tracked({**_entry(summary="Filter, the big one"), "user_named": True})
    plan = _plan(
        tracked=tracked,
        desired=_desired([_want(name="Change the water filter")]),
        items=[_item(summary="Filter, the big one")],
    )
    assert plan.update == []
    assert plan.tracked == tracked


def test_a_line_without_a_uid_is_never_taken_for_a_user_rename():
    # Without a uid the summary is the only handle, so a different title means a
    # different item; the planner does not guess.
    plan = _plan(
        tracked=_tracked(_entry(uid=None)),
        desired=_desired([_want(name="Change the water filter")]),
        items=[_item(uid=None)],
    )
    assert plan.update == [
        tm.UpdateOp(KEY, LIST, NAME, rename="Change the water filter")
    ]
    assert "user_named" not in plan.tracked[KEY]


def test_needs_pass_ignores_the_title_of_a_user_named_line():
    tracked = _tracked({**_entry(summary="Filter, the big one"), "user_named": True})
    renamed = _desired([_want(name="Change the water filter")])
    assert _needs(tracked=tracked, desired=renamed) is False


def test_a_title_that_already_reads_as_the_new_name_is_not_a_user_rename():
    plan = _plan(
        tracked=_tracked(),
        desired=_desired([_want(name="Change the water filter")]),
        items=[_item(summary="Change the water filter")],
    )
    assert plan.update == []
    assert "user_named" not in plan.tracked[KEY]


# ── a date the user moved on the list (#398) ──────────────────────────────────

MOVED = "2026-06-20"


def test_398_a_date_moved_on_the_list_moves_the_task():
    plan = _plan(
        tracked=_tracked(),
        desired=_desired([_want()]),
        items=[_item(due=MOVED)],
    )
    # Their date wins: the task follows it, and the item is not written back.
    assert plan.reschedule == [tm.RescheduleOp(KEY, T1, MOVED)]
    assert plan.update == []
    assert plan.tracked == {KEY: _entry(due=MOVED)}


def test_398_a_moved_datetime_is_read_as_its_date():
    plan = _plan(
        tracked=_tracked(),
        desired=_desired([_want()]),
        items=[_item(due=f"{MOVED}T00:00:00+00:00")],
    )
    assert plan.reschedule == [tm.RescheduleOp(KEY, T1, MOVED)]


def test_398_a_moved_date_still_lets_the_title_and_notes_sync():
    plan = _plan(
        tracked=_tracked(),
        desired=_desired([_want(notes="Under it")]),
        items=[_item(due=MOVED)],
    )
    assert plan.update == [tm.UpdateOp(KEY, LIST, "i1", description="Under it")]
    assert plan.reschedule == [tm.RescheduleOp(KEY, T1, MOVED)]


def test_398_a_one_way_sync_writes_its_own_date_back():
    plan = _plan(
        synced=[_synced_profile(two_way=False)],
        tracked=_tracked(),
        desired=_desired([_want()]),
        items=[_item(due=MOVED)],
    )
    assert plan.reschedule == []
    assert plan.update == [tm.UpdateOp(KEY, LIST, "i1", due=DUE)]
    assert plan.tracked == _tracked()


@pytest.mark.parametrize(
    ("entry", "item"),
    [
        # No uid: the summary is the only handle, so the planner does not guess.
        (_entry(uid=None), _item(uid=None, due=MOVED)),
        # An entry that never recorded a date has nothing to compare with.
        (_entry(due=""), _item(due=MOVED)),
        # A task must have a date, so a cleared one is put back.
        (_entry(), _item(due=None)),
        # A date that does not parse is not a date to move a task to.
        (_entry(), _item(due="next week")),
    ],
    ids=["no-uid", "no-written-date", "cleared", "unparsable"],
)
def test_398_only_a_real_date_on_a_known_item_moves_the_task(entry, item):
    plan = _plan(tracked=_tracked(entry), desired=_desired([_want()]), items=[item])
    assert plan.reschedule == []
    assert [op.due for op in plan.update] == [DUE]
    assert plan.tracked[KEY]["due"] == DUE


def test_398_our_own_new_date_on_the_list_is_not_a_move():
    # Home Keeper moved the task, and the list already shows the new date.
    plan = _plan(
        tracked=_tracked(_entry(due="2026-06-10")),
        desired=_desired([_want()]),
        items=[_item()],
    )
    assert plan.reschedule == [] and plan.update == []
    assert plan.tracked == _tracked()


def test_398_a_list_without_due_dates_never_moves_a_task():
    plan = _plan(
        tracked=_tracked(),
        desired=_desired([_want()]),
        items=[_item(due=MOVED)],
        caps={LIST: frozenset()},
    )
    assert plan.reschedule == [] and plan.update == []


def test_398_a_task_moved_on_two_lists_moves_once_and_the_other_follows():
    other = tm.sync_key(M2, T1)
    plan = _plan(
        synced=[_synced_profile(), _synced_profile(M2, entity_id=OTHER)],
        tracked={KEY: _entry(), other: _entry(entity_id=OTHER, uid="i2")},
        desired={**_desired([_want()]), **_desired([_want()], profile_id=M2)},
        lists={
            LIST: [_item(due=MOVED)],
            OTHER: [_item(uid="i2", due="2026-06-25")],
        },
    )
    # The first one read wins. The second gets the task's date for now, and the
    # moved date on the next pass, once the task has moved.
    assert plan.reschedule == [tm.RescheduleOp(KEY, T1, MOVED)]
    assert plan.update == [tm.UpdateOp(other, OTHER, "i2", due=DUE)]
    assert plan.tracked[other]["due"] == DUE


def test_398_a_task_completed_in_the_same_pass_is_not_moved_too():
    other = tm.sync_key(M2, T1)
    plan = _plan(
        synced=[_synced_profile(), _synced_profile(M2, entity_id=OTHER)],
        tracked={KEY: _entry(), other: _entry(entity_id=OTHER, uid="i2")},
        desired={**_desired([_want()]), **_desired([_want()], profile_id=M2)},
        lists={
            LIST: [_item(due=MOVED)],
            OTHER: [_item(uid="i2", status=tm.STATUS_COMPLETED)],
        },
    )
    assert plan.complete == [tm.CompleteOp(other, T1)]
    assert plan.reschedule == []


def test_398_a_moved_task_needs_no_pass_once_it_has_moved():
    plan = _plan(
        tracked=_tracked(), desired=_desired([_want()]), items=[_item(due=MOVED)]
    )
    moved = _desired([_want(due=MOVED)])
    assert _needs(tracked=plan.tracked, desired=moved) is False


def test_398_reschedule_until_keeps_the_tasks_time_of_day():
    until = tm.reschedule_until("2026-06-14T13:30:00+00:00", MOVED, now=NOW)
    assert until.isoformat() == "2026-06-20T09:30:00-04:00"


def test_398_reschedule_until_gives_the_new_date_its_own_offset():
    zone = ZoneInfo("America/New_York")
    now = datetime(2026, 10, 30, 12, 0, tzinfo=zone)
    until = tm.reschedule_until("2026-10-30T09:00:00-04:00", "2026-11-03", now=now)
    assert until.isoformat() == "2026-11-03T09:00:00-05:00"


# ── a list that changes what it stores ────────────────────────────────────────
# A list can store a title or a note in another form: other case, other white
# space. A UTC list can give a due date as a UTC datetime. None of that is a change
# by a person, and none of it may give an op on each pass.


def test_r5_a_list_that_stores_the_title_in_lower_case_gets_no_second_add():
    first = _plan(desired=_desired([_want()]), items=[])
    assert [op.summary for op in first.add] == [NAME]
    stored = [_item(summary=NAME.lower(), uid="i1")]
    for minutes in (5, 25):
        later = _plan(
            tracked=first.tracked,
            desired=_desired([_want()]),
            items=stored,
            now=NOW + timedelta(minutes=minutes),
        )
        assert later.add == []
        assert later.update == []
        assert later.tracked[KEY]["uid"] == "i1"
        assert later.tracked[KEY]["added_at"] is None
        assert "user_named" not in later.tracked[KEY]


def test_r5_a_lost_entry_adopts_an_item_that_differs_only_in_case_and_space():
    plan = _plan(
        desired=_desired([_want()]),
        items=[_item(summary="  change THE   filter ", uid="i9")],
    )
    assert plan.add == []
    assert plan.tracked[KEY]["adopted"] is True
    assert plan.tracked[KEY]["uid"] == "i9"


def test_r5_a_list_with_no_uid_that_changes_case_gets_no_rename_each_pass():
    plan = _plan(
        tracked=_tracked(_entry(uid=None)),
        desired=_desired([_want()]),
        items=[_item(summary=NAME.upper(), uid=None)],
    )
    assert plan.update == []
    assert plan.add == []


def test_r5_a_case_change_is_not_a_user_rename_so_a_task_rename_still_syncs():
    tracked = _tracked(_entry(uid="i1"))
    lowered = [_item(summary=NAME.lower(), uid="i1")]
    settled = _plan(tracked=tracked, desired=_desired([_want()]), items=lowered)
    assert settled.update == []
    renamed = _plan(
        tracked=settled.tracked,
        desired=_desired([_want(name="Swap the filter")]),
        items=lowered,
    )
    assert renamed.update == [tm.UpdateOp(KEY, LIST, "i1", rename="Swap the filter")]


def test_r5_an_exact_title_wins_over_one_that_differs_only_in_case():
    plan = _plan(
        tracked=_tracked(_added(5)),
        desired=_desired([_want()]),
        items=[_item(summary=NAME.lower(), uid="i8"), _item(uid="i1")],
    )
    assert plan.tracked[KEY]["uid"] == "i1"
    assert plan.update == []


def test_r6_a_list_that_trims_the_notes_gets_no_update_each_pass():
    notes = "Use the blue filter. "
    plan = _plan(
        tracked=_tracked(),
        desired=_desired([_want(notes=notes)]),
        items=[_item(description=notes.strip())],
    )
    assert plan.update == []


def test_r6_new_notes_still_reach_the_list():
    plan = _plan(
        tracked=_tracked(),
        desired=_desired([_want(notes="Use the red filter.")]),
        items=[_item(description="Use the blue filter.")],
    )
    assert plan.update == [
        tm.UpdateOp(KEY, LIST, "i1", description="Use the red filter.")
    ]


def test_r7_a_utc_datetime_due_on_the_list_is_read_in_the_local_zone():
    now = datetime(2026, 6, 15, 9, 0, tzinfo=timezone(timedelta(hours=2)))
    plan = _plan(
        tracked=_tracked(),
        desired=_desired([_want()]),
        items=[_item(due="2026-06-13T22:00:00+00:00")],
        now=now,
    )
    assert plan.reschedule == []
    assert plan.update == []


def test_r7_a_utc_datetime_that_is_a_real_move_still_moves_the_task():
    now = datetime(2026, 6, 15, 9, 0, tzinfo=timezone(timedelta(hours=2)))
    plan = _plan(
        tracked=_tracked(),
        desired=_desired([_want()]),
        items=[_item(due="2026-06-19T22:00:00+00:00")],
        now=now,
    )
    assert plan.reschedule == [tm.RescheduleOp(KEY, T1, "2026-06-20")]


def test_r7_a_naive_datetime_due_keeps_its_own_date():
    now = datetime(2026, 6, 15, 9, 0, tzinfo=timezone(timedelta(hours=2)))
    plan = _plan(
        tracked=_tracked(),
        desired=_desired([_want()]),
        items=[_item(due="2026-06-14T23:30:00")],
        now=now,
    )
    assert plan.reschedule == []
    assert plan.update == []


def test_r7_a_list_that_stores_the_date_as_utc_midnight_keeps_that_date():
    # West of UTC, that midnight is the evening before. Read as a move, each pass
    # would take the task 1 day back.
    plan = _plan(
        tracked=_tracked(),
        desired=_desired([_want()]),
        items=[_item(due=f"{DUE}T00:00:00+00:00")],
    )
    assert plan.reschedule == []
    assert plan.update == []


def test_r7_live_date_reads_each_form_of_a_due_date():
    east = datetime(2026, 6, 15, 9, 0, tzinfo=timezone(timedelta(hours=2)))
    assert tm._live_date(None, now=east) == ""
    assert tm._live_date("", now=east) == ""
    assert tm._live_date(DUE, now=east) == DUE
    assert tm._live_date("2026-06-13T22:00:00+00:00", now=east) == DUE
    assert tm._live_date("2026-06-14T00:00:00+00:00", now=east) == DUE
    assert tm._live_date("2026-06-14T23:30:00", now=east) == DUE
    # A value that does not parse keeps its first 10 characters, as before.
    assert tm._live_date("2026-06-14 at noon", now=east) == DUE


# ── cost of a pass ───────────────────────────────────────────────────────────
# The planner runs on the event loop in 1 step. It looked up each tracked entry by a
# scan of the whole list, so a list of N items cost N x N reads (1.4 s for 5000 tasks).


class _CountingList(list):
    """A list that counts each item that an iteration hands out."""

    reads = 0

    def __iter__(self):
        for item in super().__iter__():
            type(self).reads += 1
            yield item


def _settled(count):
    """*count* tasks, each tracked and on the list: the planner has nothing to do."""
    wants, tracked, items = [], {}, _CountingList()
    for number in range(count):
        tid, name = f"t{number}", f"Task {number}"
        wants.append(_want(tid=tid, name=name))
        entry = _entry(uid=f"u{number}", summary=name)
        tracked[tm.sync_key(M1, tid)] = entry
        items.append(_item(summary=name, uid=f"u{number}"))
    return _desired(wants), tracked, items


@pytest.mark.parametrize("count", [100, 400])
def test_a_settled_pass_reads_each_item_a_few_times_not_once_per_entry(count):
    desired, tracked, items = _settled(count)
    _CountingList.reads = 0
    plan = _plan(tracked=tracked, desired=desired, items=items)
    assert plan.add == [] and plan.update == [] and plan.remove == []
    assert _CountingList.reads <= 5 * count, _CountingList.reads


def test_a_pass_that_adds_every_task_reads_the_list_a_few_times_not_once_per_task():
    # The same holds for the add path: it asks whether an open item reads like the task.
    count = 300
    desired, _, _ = _settled(count)
    items = _CountingList(
        _item(summary=f"Other {n}", uid=f"o{n}") for n in range(count)
    )
    _CountingList.reads = 0
    plan = _plan(tracked={}, desired=desired, items=items)
    assert len(plan.add) == count
    assert _CountingList.reads <= 5 * count, _CountingList.reads


# ── tasks with no due date ───────────────────────────────────────────────────


def test_a_use_task_is_wanted_with_no_due_date():
    use = _task(due=None, recurrence_type="use")
    profile = _synced_profile(filt={"include_use_tasks": True})
    wanted = tm.desired_by_sync([profile], [use], now=NOW)
    assert wanted == {M1: {T1: _want(due="")}}
    assert tm.desired_by_sync([_synced_profile()], [use], now=NOW) == {M1: {}}


def test_a_task_with_no_date_is_added_with_no_date():
    plan = _plan(desired=_desired([_want(due="")]), items=[])
    assert [(op.summary, op.due) for op in plan.add] == [(NAME, None)]


def test_a_task_with_no_date_is_settled_on_an_item_with_no_date():
    wants = _desired([_want(due="")])
    tracked = _tracked(_entry(due=""))
    plan = _plan(tracked=tracked, desired=wants, items=[_item(due=None)])
    assert (plan.add, plan.update, plan.remove, plan.reschedule) == ([], [], [], [])
    assert plan.tracked == tracked
    assert not tm.needs_pass(
        tracked=plan.tracked, desired=wants, synced=[_synced_profile()]
    )


def test_a_date_on_the_item_of_a_task_with_no_date_is_cleared():
    # A person set the date on the list, or the task had a date before.
    wants = _desired([_want(due="")])
    for due in ("", DUE):
        plan = _plan(
            tracked=_tracked(_entry(due=due)),
            desired=wants,
            items=[_item(due="2026-07-01")],
        )
        assert plan.reschedule == []
        assert [op.due for op in plan.update] == [""]
        assert plan.tracked[KEY]["due"] == ""


# ── all lines of a list are gone ──────────────────────────────────────────────

KEY2 = tm.sync_key(M1, "t2")
NOW_ISO = NOW.isoformat()


def _two(**first):
    return {
        KEY: {**_entry(), **first},
        KEY2: _entry(uid="i2", summary="Sweep the chimney"),
    }


def _two_wanted(**first):
    return _desired([_want(**first), _want("t2", "Sweep the chimney")])


def _marked(tracked, at=NOW_ISO):
    return {key: {**entry, tm.GONE_AT: at} for key, entry in tracked.items()}


def _pass_two(plan=None, *, seconds=0.0, items=(), now=NOW, **more):
    """1 pass over 2 tasks, after *plan* if there is one."""
    return _plan(
        **{
            "tracked": plan.tracked if plan else _two(),
            "desired": _two_wanted(),
            "items": list(items),
            "absent": plan.absent if plan else {},
            "shown": plan.shown if plan else {},
            "read": plan.read if plan else {LIST: {item["uid"] for item in items}},
            "uptime": UPTIME + seconds,
            "now": now,
            **more,
        }
    )


def test_all_lines_gone_at_once_ask_and_never_complete():
    first = _pass_two()
    assert first.tracked == _marked(_two())
    assert (first.complete, first.add, first.ask) == ([], [], set())
    assert first.shown == {KEY: set(), KEY2: set()}
    early = _pass_two(first, seconds=GRACE_S - 1)
    assert early.ask == set()
    later = _pass_two(early, seconds=GRACE_S, now=NOW + tm.ABSENT_GRACE)
    assert later.ask == {KEY, KEY2}
    assert (later.complete, later.add) == ([], [])
    # The mark keeps the time of the first read.
    assert later.tracked == _marked(_two())


def test_an_item_that_stayed_proves_that_the_others_are_done():
    """A person ticks 2 tasks, and their own line is still on the list."""
    theirs = _item("Milk", uid="milk")
    first = _pass_two(items=[theirs])
    assert first.shown == {KEY: {"milk"}, KEY2: {"milk"}}
    assert first.tracked == _two()
    plan = _pass_two(first, seconds=GRACE_S, items=[theirs])
    assert plan.complete == [
        tm.CompleteOp(KEY, T1, GONE_AT),
        tm.CompleteOp(KEY2, "t2", GONE_AT),
    ]
    assert plan.ask == set()


def test_an_item_that_is_newer_proves_nothing():
    first = _pass_two(items=[_item("Milk", uid="milk")])
    plan = _pass_two(first, seconds=GRACE_S, items=[_item("Bread", uid="bread")])
    assert plan.complete == []
    assert plan.ask == {KEY, KEY2}
    assert plan.tracked == _marked(_two(), at=GONE_AT.isoformat())


def test_lines_that_go_one_after_the_other_are_asked_together():
    first = _pass_two(items=[_item("Sweep the chimney", uid="i2")])
    assert first.tracked == _two()
    assert first.shown == {KEY: {"i2"}}
    second = _pass_two(first, seconds=GRACE_S)
    assert second.complete == []
    assert second.ask == {KEY}
    assert second.absent == {KEY: UPTIME, KEY2: UPTIME + GRACE_S}


def test_a_restart_and_a_completion_in_home_keeper_keep_the_question():
    """2 lines were gone. 1 of the tasks is done since, so only 1 line is left."""
    wanted = _two_wanted(last_completed=NOW_ISO)
    plan = _pass_two(tracked=_marked(_two()), desired=wanted)
    assert plan.complete == []
    assert plan.tracked[KEY2] == _marked(_two())[KEY2]
    # The line of the task that is done needs no answer, and gets a new line.
    later = _pass_two(plan, seconds=GRACE_S, desired=wanted)
    assert (later.complete, later.ask) == ([], {KEY2})
    assert tm.GONE_AT not in later.tracked[KEY]


def test_a_single_line_that_is_gone_completes_with_no_question():
    tracked, desired = {KEY: _entry()}, _desired([_want()])
    first = _plan(tracked=tracked, desired=desired, items=[])
    assert first.tracked == tracked
    plan = _plan_gone(tracked=tracked, desired=desired, items=[], shown=first.shown)
    assert plan.complete == [tm.CompleteOp(KEY, T1, GONE_AT)]


def test_a_line_that_comes_back_is_no_proof_for_the_others():
    """The list can still be wrong, so the question stays for the other line."""
    chimney = _item("Sweep the chimney", uid="i2")
    marked = _pass_two(tracked=_marked(_two()), absent=dict.fromkeys(_two(), 1.0))
    back = _pass_two(marked, seconds=GRACE_S, items=[chimney])
    later = _pass_two(back, seconds=3 * GRACE_S, items=[chimney])
    for plan in (back, later):
        assert (plan.complete, plan.add, plan.ask) == ([], [], {KEY})
        assert plan.tracked == {KEY: _marked(_two())[KEY], KEY2: _two()[KEY2]}


def test_an_item_that_came_in_the_loss_never_becomes_proof():
    """A line comes back and goes again, while the question about the other is open."""
    milk = _item("Milk", uid="milk")
    lost = _pass_two(items=[])
    back = _pass_two(lost, items=[milk, _item()])
    again = _pass_two(back, items=[milk])
    later = _pass_two(again, seconds=GRACE_S, items=[milk])
    assert (later.complete, later.ask) == ([], {KEY, KEY2})


def test_an_option_that_goes_off_and_on_gives_no_proof():
    """Each pass with the option off still knows what the list showed before."""
    milk = _item("Milk", uid="milk")
    off = [_synced_profile(vanish_as_completed=False)]
    lost = _pass_two(items=[milk], read={LIST: {"i1", "i2"}})
    held = _pass_two(lost, items=[milk], synced=off)
    assert (held.complete, held.ask) == ([], set())
    for between in (held, _pass_two(held, lists={}, synced=off)):
        again = _pass_two(between, items=[milk])
        assert again.tracked == _marked(_two())
        later = _pass_two(again, seconds=GRACE_S, items=[milk])
        assert (later.complete, later.ask) == ([], {KEY, KEY2})


def test_a_list_that_goes_off_and_on_gives_no_proof():
    """The same for a profile whose list is cleared and selected again."""
    milk = _item("Milk", uid="milk")
    lost = _pass_two(items=[milk], read={LIST: {"i1", "i2"}})
    held = _pass_two(lost, items=[milk], synced=[_synced_profile(M1, "")])
    again = _pass_two(held, items=[milk])
    later = _pass_two(again, seconds=GRACE_S, items=[milk])
    assert (later.complete, later.ask) == ([], {KEY, KEY2})


def test_a_list_that_cannot_be_read_keeps_the_proof():
    """Else an item that came after the line went counts as proof."""
    milk, chimney = _item("Milk", uid="milk"), _item("Sweep the chimney", uid="i2")
    gone = _pass_two(items=[chimney, milk], read={LIST: {"i1", "i2"}})
    away = _pass_two(gone, lists={})
    lost = _pass_two(away, items=[milk])
    later = _pass_two(lost, seconds=GRACE_S, items=[milk])
    assert (later.complete, later.ask) == ([], {KEY, KEY2})


def test_after_a_restart_an_item_that_is_there_proves_nothing():
    """It can be newer than the lines that are gone."""
    milk = _item("Milk", uid="milk")
    first = _pass_two(items=[milk], read={})
    assert first.tracked == _marked(_two())
    plan = _pass_two(first, seconds=GRACE_S, items=[milk])
    assert (plan.complete, plan.ask) == ([], {KEY, KEY2})
    # 1 line is not a loss of all lines, so it needs no proof.
    alone = {"tracked": {KEY: _entry()}, "desired": _desired([_want()])}
    first = _pass_two(items=[milk], read={}, **alone)
    assert first.tracked == alone["tracked"]
    done = _pass_two(first, seconds=GRACE_S, items=[milk], desired=alone["desired"])
    assert done.complete == [tm.CompleteOp(KEY, T1, GONE_AT)]


def test_an_item_that_came_when_the_lines_went_proves_nothing():
    milk = _item("Milk", uid="milk")
    seen = _pass_two(items=[_item(), _item("Sweep the chimney", uid="i2")])
    assert seen.read == {LIST: {"i1", "i2"}}
    away = _pass_two(seen, lists={})
    assert away.read == seen.read
    lost = _pass_two(away, items=[milk])
    later = _pass_two(lost, seconds=GRACE_S, items=[milk])
    assert (later.complete, later.ask) == ([], {KEY, KEY2})


def test_a_failed_add_is_tried_again_and_takes_back_its_earlier_line():
    entry = {**_entry(uid=None), "replaces": ["old"], tm.NOT_ADDED: True}
    wants = _desired([_want()])
    assert tm.needs_pass(
        tracked=_tracked(entry), desired=wants, synced=[_synced_profile()]
    )
    again = _plan(tracked=_tracked(entry), desired=wants, items=[])
    assert [op.key for op in again.add] == [KEY]
    assert again.tracked[KEY]["replaces"] == ["old"]
    assert tm.NOT_ADDED not in again.tracked[KEY]
    back = _plan(tracked=_tracked(entry), desired=wants, items=[_item(uid="old")])
    assert (back.add, back.tracked) == ([], {KEY: _entry(uid="old")})
    # A line of a person stays the line of that person.
    typed = _plan(tracked=_tracked(entry), desired=wants, items=[_item(uid="typed")])
    assert typed.add == []
    assert typed.tracked[KEY]["adopted"] is True
    # A list that cannot be read, and a task that is not wanted any more.
    same = _plan(tracked=_tracked(entry), desired=wants, lists={})
    assert same.tracked == _tracked(entry)
    gone = _plan(tracked=_tracked(entry), desired=_desired([]), items=[])
    assert (gone.tracked, gone.add, gone.absent) == ({}, [], {})


def test_the_answer_completes_the_tasks_or_puts_them_back():
    at = "2026-06-15T08:30:00-04:00"
    tracked = _marked(_two(), at=at)
    yes = _pass_two(tracked=tracked, **_asked(True))
    when = datetime.fromisoformat(at)
    assert yes.complete == [
        tm.CompleteOp(KEY, T1, when),
        tm.CompleteOp(KEY2, "t2", when),
    ]
    assert (yes.tracked, yes.add) == ({}, [])
    no = _pass_two(tracked=tracked, **_asked(False))
    assert no.complete == []
    assert [op.key for op in no.add] == [KEY, KEY2]
    # An answer about another task, a list that cannot be read, and a line with no
    # mark change nothing.
    for more in ({"answers": {"m1:t9": True}}, {**_asked(True), "lists": {}}):
        same = _pass_two(tracked=tracked, **more)
        assert (same.complete, same.add, same.tracked) == ([], [], tracked)
    unmarked = _pass_two(**_asked(True))
    assert (unmarked.complete, unmarked.add) == ([], [])


def test_the_answer_is_only_about_the_tasks_in_the_question():
    plan = _pass_two(tracked=_marked(_two()), lists={LIST: []}, answers={KEY: True})
    assert [op.key for op in plan.complete] == [KEY]
    assert set(plan.tracked) == {KEY2}
    assert tm.GONE_AT in plan.tracked[KEY2]


def test_a_line_that_completes_nothing_counts_as_gone_too():
    # The second line is new and has no uid, or its task cannot be completed there.
    for second in ({**_two()[KEY2], "uid": None}, {**_two()[KEY2], "entity_id": LIST}):
        tracked = {KEY: _two()[KEY], KEY2: second}
        wants = _desired([_want(), _want("t2", "Sweep the chimney", blocked=True)])
        first = _pass_two(tracked=tracked, lists={LIST: []}, desired=wants)
        assert tm.GONE_AT in first.tracked[KEY]
        later = _pass_two(first, seconds=GRACE_S, lists={LIST: []}, desired=wants)
        assert later.complete == []
        assert KEY in later.ask


def test_old_lines_that_come_back_after_put_them_back_go_away():
    no = _pass_two(tracked=_marked(_two()), lists={LIST: []}, **_asked(False))
    assert no.tracked[KEY]["replaces"] == [_two()[KEY]["uid"]]
    old = [_item(summary=e["summary"], uid=e["uid"]) for e in _two().values()]
    new = [_item(summary=op.summary, uid=f"new-{op.key}") for op in no.add]
    plan = _pass_two(no, lists={LIST: old + new})
    assert sorted(op.item for op in plan.remove) == sorted(i["uid"] for i in old)
    assert {k: e["uid"] for k, e in plan.tracked.items()} == {
        k: f"new-{k}" for k in (KEY, KEY2)
    }
    assert plan.add == []
    # The list can show the new lines first, and the old ones much later.
    bound = _pass_two(no, lists={LIST: new})
    assert bound.tracked[KEY]["replaces"] == [_two()[KEY]["uid"]]
    later = _pass_two(bound, lists={LIST: old + new})
    assert len(later.remove) == len(old)


def test_a_task_keeps_its_earlier_lines_over_a_completion_and_an_adoption():
    """Each line that Home Keeper put on the list for a task goes if it comes back."""
    lost = {**_entry(uid="new"), "replaces": ["old"]}
    back = _item(uid="old")
    done = _plan(
        tracked=_tracked(lost),
        desired=_desired([_want(last_completed=NOW_ISO)]),
        items=[_item(uid="new")],
    )
    assert done.tracked[KEY]["replaces"] == ["old"]
    # A person writes the line before Home Keeper does.
    gone = _marked(_two())
    same = _pass_two(tracked=gone, items=[_item(uid="theirs")])
    assert (same.tracked[KEY]["uid"], same.tracked[KEY]["replaces"]) == (
        "theirs",
        ["i1"],
    )
    renamed = {**gone[KEY], "summary": "Our words", "user_named": True}
    theirs = _pass_two(
        tracked=gone | {KEY: renamed}, items=[_item(uid="theirs")], **_asked(False)
    )
    assert theirs.tracked[KEY]["adopted"] is True
    assert theirs.tracked[KEY]["replaces"] == ["i1"]
    for _ in range(2):
        theirs = _pass_two(theirs, items=[_item(uid="theirs"), _item(uid="i1")])
        assert [op.item for op in theirs.remove] == ["i1"]
        assert theirs.tracked[KEY]["uid"] == "theirs"
    # The list moved, so a uid of the old list means nothing.
    other = _plan(
        tracked=_tracked({**lost, "entity_id": OTHER}),
        desired=_desired([_want()]),
        lists={LIST: [_item(uid="old")], OTHER: [_item(uid="new")]},
    )
    assert other.add == []
    # The new line goes and the old one comes back: it is ours again, and the new one
    # is the earlier line now.
    lost["summary"] = "Our words"
    again = _plan_gone(
        tracked=_tracked(lost),
        desired=_desired([_want()]),
        items=[back],
        keeps_completed={LIST},
    )
    assert again.tracked[KEY]["uid"] == "old"
    assert "adopted" not in again.tracked[KEY]
    assert again.tracked[KEY]["replaces"] == ["new"]


def _asked(completed):
    return {"answers": dict.fromkeys((KEY, KEY2), completed)}


@pytest.mark.parametrize(
    "at",
    [
        "not a time",
        None,
        "2026-06-15T10:00:00-04:00",
        "2026-05-01T08:00:00-04:00",
        "2026-06-15T08:00:00",
    ],
)
def test_a_time_that_cannot_be_right_is_now(at):
    entry = {**_entry(last_completed=OLD_ISO), tm.GONE_AT: at}
    assert tm.gone_since(entry, now=NOW) == NOW
    good = {**entry, tm.GONE_AT: NOW_ISO}
    assert tm.gone_since(good, now=NOW + timedelta(hours=1)) == NOW
    assert tm.gone_since({**good, "last_completed": None}, now=NOW) == NOW


def test_a_missing_line_on_a_list_that_shows_completed_items_was_removed():
    first = _pass_two(keeps_completed={LIST})
    assert first.tracked == _two()
    plan = _pass_two(first, seconds=GRACE_S, keeps_completed={LIST})
    assert (plan.complete, plan.ask) == ([], set())
    assert [op.key for op in plan.add] == [KEY, KEY2]
    # What the sync learns during the question takes the question back.
    learned = _pass_two(tracked=_marked(_two()), keeps_completed={LIST})
    later = _pass_two(learned, seconds=GRACE_S, keeps_completed={LIST})
    assert (later.complete, learned.ask, later.ask) == ([], set(), set())
    assert [op.key for op in later.add] == [KEY, KEY2]
    assert all(tm.GONE_AT not in entry for entry in later.tracked.values())


@pytest.mark.parametrize("sync", [{"two_way": False}, {"vanish_as_completed": False}])
def test_no_question_when_a_missing_line_means_nothing(sync):
    synced = [_synced_profile(**sync)]
    marked = _marked(_two())
    # The mark stays while the line is gone: the option can go on again.
    for lists in ({LIST: []}, {}):
        plan = _pass_two(tracked=marked, synced=synced, lists=lists)
        assert (plan.tracked, plan.ask, plan.complete) == (marked, set(), [])


def test_2_profiles_on_1_list_are_counted_together():
    key = tm.sync_key(M2, "t2")
    tracked = {KEY: _entry(), key: _entry(uid="i2", summary="Sweep the chimney")}
    plan = _plan(
        synced=[_synced_profile(), _synced_profile(M2)],
        tracked=tracked,
        desired={
            **_desired([_want()]),
            **_desired([_want("t2", "Sweep the chimney")], M2),
        },
        items=[],
    )
    assert plan.tracked == _marked(tracked)


def test_2_lists_are_counted_apart():
    key = tm.sync_key(M2, "t2")
    tracked = {KEY: _entry(), key: _entry(OTHER, "i2", "Sweep the chimney")}
    plan = _plan(
        synced=[_synced_profile(), _synced_profile(M2, OTHER)],
        tracked=tracked,
        desired={
            **_desired([_want()]),
            **_desired([_want("t2", "Sweep the chimney")], M2),
        },
        lists={LIST: [], OTHER: []},
    )
    assert plan.tracked == tracked
