"""Unit tests for the pure profile (saved-filter) helpers."""

from datetime import datetime, timedelta, timezone

import hk_profiles as p
import pytest

TZ = timezone(timedelta(hours=-4))


def dt(y, m, d, hh=0, mm=0):
    return datetime(y, m, d, hh, mm, tzinfo=TZ)


def task(tid, name, next_due, **extra):
    base = {
        "id": tid,
        "name": name,
        "next_due": next_due.isoformat() if next_due else None,
        "enabled": True,
        "recurrence_type": "floating",
    }
    base.update(extra)
    return base


# ── profile normalization ───────────────────────────────────────────────────


def test_normalize_profile_defaults_and_id():
    prof = p.normalize_profile({"name": "Me"})
    assert prof["name"] == "Me"
    assert prof["id"]  # generated
    # A nameless profile still has to read as something in every picker it fills.
    assert p.normalize_profile({})["name"] == "Tasks"
    assert p.normalize_profile({"name": ""})["name"] == "Tasks"
    assert prof["filter"]["status"] == p.STATUS_OVERDUE
    assert prof["filter"] == {
        "labels": [],
        "areas": [],
        "devices": [],
        "companions": [],
        "exclude_labels": [],
        "exclude_areas": [],
        "exclude_devices": [],
        "exclude_companions": [],
        "buy_tasks": "include",
        "exclude_shopping": False,
        "include_use_tasks": False,
        "status": "overdue",
    }


def test_normalize_profile_preserves_id_and_coerces_filter():
    prof = p.normalize_profile(
        {"id": "x", "name": "Kitchen", "filter": {"status": "all", "labels": ["k"]}}
    )
    assert prof["id"] == "x"
    assert prof["filter"]["status"] == "all"
    assert prof["filter"]["labels"] == ["k"]


def test_normalize_profile_bad_status_falls_back():
    assert p.normalize_profile({"filter": {"status": "nope"}})["filter"]["status"] == (
        "overdue"
    )


# ── the to-do list a profile syncs onto ─────────────────────────────────────


def test_a_profile_saved_before_sync_existed_reads_back_switched_off():
    # The migration case: every stored profile predates the block, and
    # ``current_options`` re-normalizes on every read, so this is the whole
    # migration. Off means the driver plans nothing for it.
    prof = p.normalize_profile({"id": "x", "name": "Kitchen"})
    assert prof["sync"] == {
        "entity_id": "",
        "two_way": True,
        "vanish_as_completed": True,
        "include_buy_tasks": False,
        "line_style": "with_verb",
    }


def test_normalize_sync_reads_the_buy_task_keys():
    sync = p.normalize_sync({"include_buy_tasks": 1, "line_style": "product_only"})
    assert sync["include_buy_tasks"] is True
    assert sync["line_style"] == "product_only"
    assert p.normalize_sync({"line_style": "loud"})["line_style"] == "with_verb"


@pytest.mark.parametrize(
    ("choice", "switch", "entity_id", "expected"),
    [
        ("include", False, "todo.shop", False),
        ("include", True, "todo.shop", True),
        ("exclude", True, "todo.shop", False),
        ("only", False, "todo.shop", True),
        ("only", True, "", False),
    ],
)
def test_which_profiles_put_buy_tasks_on_their_list(
    choice, switch, entity_id, expected
):
    profile = p.normalize_profile(
        {
            "filter": {"buy_tasks": choice},
            "sync": {"entity_id": entity_id, "include_buy_tasks": switch},
        }
    )
    assert p.syncs_buy_tasks(profile) is expected


def test_normalize_sync_defaults_both_toggles_on():
    sync = p.normalize_sync({"entity_id": "todo.family"})
    assert sync["entity_id"] == "todo.family"
    assert sync["two_way"] is True
    assert sync["vanish_as_completed"] is True


def test_normalize_sync_makes_the_two_toggles_booleans():
    sync = p.normalize_sync({"two_way": 0, "vanish_as_completed": "yes"})
    assert sync["two_way"] is False
    assert sync["vanish_as_completed"] is True


def test_normalize_sync_coerces_the_target_through_the_shared_rule():
    # The same coercion the shopping mirror's target uses, so a typo switches the
    # sync off rather than half-working.
    assert p.normalize_sync({"entity_id": "  Todo.Family  "})["entity_id"] == (
        "todo.family"
    )
    assert p.normalize_sync({"entity_id": "sensor.family"})["entity_id"] == ""
    assert p.normalize_sync({"entity_id": None})["entity_id"] == ""
    assert p.normalize_sync({})["entity_id"] == ""


def test_normalize_sync_survives_something_that_is_not_a_mapping():
    assert p.normalize_sync("nonsense")["entity_id"] == ""
    assert p.normalize_sync(None)["two_way"] is True


def test_normalize_sync_drops_a_key_it_does_not_declare():
    # Rebuilt from a fixed key set, so the block doubles as the allowlist.
    assert "profile_id" not in p.normalize_sync({"profile_id": "p1"})


def test_normalize_profile_coerces_the_sync_block_it_is_given():
    prof = p.normalize_profile(
        {"id": "x", "name": "Kitchen", "sync": {"entity_id": "todo.family"}}
    )
    assert prof["sync"]["entity_id"] == "todo.family"
    assert prof["sync"]["two_way"] is True


def test_synced_profiles_keeps_only_the_ones_actually_syncing():
    off = p.normalize_profile({"id": "a", "name": "Off"})
    on = p.normalize_profile(
        {"id": "b", "name": "On", "sync": {"entity_id": "todo.family"}}
    )
    cleared = p.normalize_profile(
        {"id": "c", "name": "Typo", "sync": {"entity_id": "sensor.nope"}}
    )
    assert [prof["id"] for prof in p.synced_profiles([off, on, cleared])] == ["b"]
    assert p.synced_profiles([]) == []


def test_resolve_profile_by_id_then_name():
    profiles = [p.normalize_profile({"id": "a", "name": "Me"})]
    assert p.resolve_profile(profiles, "a")["name"] == "Me"
    assert p.resolve_profile(profiles, "Me")["id"] == "a"
    assert p.resolve_profile(profiles, "nope") is None
    assert p.resolve_profile(profiles, None) is None


# ── filtering & queue ───────────────────────────────────────────────────────


def test_matches_filter_status_overdue_vs_due_soon():
    now = dt(2026, 6, 13, 12)
    overdue = task("1", "A", dt(2026, 6, 10))
    soon = task("2", "B", dt(2026, 6, 14))
    far = task("3", "C", dt(2026, 9, 1))
    assert p.matches_filter(overdue, {"status": "overdue"}, now=now)
    assert not p.matches_filter(soon, {"status": "overdue"}, now=now)
    assert p.matches_filter(soon, {"status": "due_soon"}, now=now)
    assert p.matches_filter(overdue, {"status": "due_soon"}, now=now)
    assert not p.matches_filter(far, {"status": "due_soon"}, now=now)
    assert p.matches_filter(far, {"status": "all"}, now=now)


def test_matches_filter_defaults_to_overdue_without_a_status():
    # The default has to be `overdue`, not "everything": a filter block with no status
    # that matched every dated task would push the whole list at once.
    now = dt(2026, 6, 13, 12)
    assert p.matches_filter(task("1", "A", dt(2026, 6, 10)), {}, now=now)
    assert not p.matches_filter(task("2", "B", dt(2026, 6, 20)), {}, now=now)


def test_matches_filter_excludes_disabled_and_dormant():
    now = dt(2026, 6, 13, 12)
    f = {"status": "all"}
    assert not p.matches_filter(
        task("1", "A", dt(2026, 6, 10), enabled=False), f, now=now
    )
    assert not p.matches_filter(task("2", "B", None), f, now=now)


def test_matches_filter_includes_an_armed_problem_sensor_task():
    # #248: these were dropped outright, under every status, so a synced problem never
    # showed under any Profile. An armed one carries next_due = when the sensor went
    # bad, so it belongs to every tier exactly like any other overdue task.
    now = dt(2026, 6, 13, 12)
    armed = task(
        "1", "A", dt(2026, 6, 10), source={"problem_sensor": {"entity_id": "x"}}
    )
    assert p.matches_filter(armed, {"status": "all"}, now=now)
    assert p.matches_filter(armed, {"status": "overdue"}, now=now)
    assert p.matches_filter(armed, {"status": "due_soon"}, now=now)
    # The include/exclude lists still apply to it like any other task.
    assert not p.matches_filter(armed, {"status": "all", "labels": ["mine"]}, now=now)


def test_matches_filter_excludes_a_dormant_problem_sensor_task():
    # Sensor back to OK -> the sync clears next_due, and an undated task is out.
    now = dt(2026, 6, 13, 12)
    dormant = task("1", "A", None, source={"problem_sensor": {"entity_id": "x"}})
    assert not p.matches_filter(dormant, {"status": "all"}, now=now)


def test_matches_filter_labels_areas_devices():
    now = dt(2026, 6, 13, 12)
    t = task(
        "1", "A", dt(2026, 6, 10), labels=["mine"], area_id="kitchen", device_id="dev1"
    )
    assert p.matches_filter(t, {"status": "all", "labels": ["mine"]}, now=now)
    assert not p.matches_filter(t, {"status": "all", "labels": ["hers"]}, now=now)
    assert p.matches_filter(t, {"status": "all", "areas": ["kitchen"]}, now=now)
    assert not p.matches_filter(t, {"status": "all", "areas": ["garage"]}, now=now)
    assert p.matches_filter(t, {"status": "all", "devices": ["dev1"]}, now=now)
    assert not p.matches_filter(t, {"status": "all", "devices": ["dev2"]}, now=now)


# ── exclusions ──────────────────────────────────────────────────────────────


def test_normalize_filter_reads_every_input_key():
    # A distinct value per key, so a slot fed from the wrong key — or one that is never
    # read at all and silently comes back empty — lands somewhere visible.
    raw = {
        "labels": ["l"],
        "areas": ["a"],
        "devices": ["d"],
        "companions": ["c"],
        "exclude_labels": ["xl"],
        "exclude_areas": ["xa"],
        "exclude_devices": ["xd"],
        "exclude_companions": ["xc"],
        "buy_tasks": "exclude",
        "exclude_shopping": True,
        "include_use_tasks": True,
        "status": "all",
    }
    assert p.normalize_filter(raw) == raw


@pytest.mark.parametrize(
    ("raw", "choice", "old_key"),
    [
        ({}, "include", False),
        ({"exclude_shopping": False}, "include", False),
        ({"exclude_shopping": True}, "exclude", True),
        ({"buy_tasks": "only"}, "only", False),
        # The new key wins, also over an old key that says something else.
        ({"buy_tasks": "include", "exclude_shopping": True}, "include", False),
        ({"buy_tasks": "exclude", "exclude_shopping": False}, "exclude", True),
        ({"buy_tasks": "other", "exclude_shopping": True}, "exclude", True),
    ],
)
def test_normalize_filter_answers_both_buy_keys(raw, choice, old_key):
    filt = p.normalize_filter(raw)
    assert filt["buy_tasks"] == choice
    assert filt["exclude_shopping"] is old_key
    assert p.normalize_filter(filt) == filt


def test_buy_tasks_only_selects_nothing_but_buy_tasks():
    now = dt(2026, 6, 13, 12)
    buy = task("1", "Buy softener", dt(2026, 6, 10))
    buy["source"] = {"buy": {"asset_id": "a1", "part_id": "p1"}}
    chore = task("2", "Clean gutters", dt(2026, 6, 10))
    only = {"status": "all", "buy_tasks": "only"}
    assert p.matches_filter(buy, only, now=now)
    assert not p.matches_filter(chore, only, now=now)


def test_normalize_filter_defaults_and_coerces_exclusions():
    filt = p.normalize_filter(
        {"exclude_labels": ["pro", None, ""], "exclude_devices": ("dev1",)}
    )
    # None/"" are dropped, tuples are accepted, and the untouched list still defaults.
    assert filt["exclude_labels"] == ["pro"]
    assert filt["exclude_devices"] == ["dev1"]
    assert filt["exclude_areas"] == []


def test_matches_filter_exclusions_drop_a_task():
    now = dt(2026, 6, 13, 12)
    t = task(
        "1", "A", dt(2026, 6, 10), labels=["mine"], area_id="kitchen", device_id="dev1"
    )
    assert not p.matches_filter(
        t, {"status": "all", "exclude_labels": ["mine"]}, now=now
    )
    assert not p.matches_filter(
        t, {"status": "all", "exclude_areas": ["kitchen"]}, now=now
    )
    assert not p.matches_filter(
        t, {"status": "all", "exclude_devices": ["dev1"]}, now=now
    )
    # An exclusion the task doesn't hit leaves it alone.
    assert p.matches_filter(t, {"status": "all", "exclude_labels": ["hers"]}, now=now)
    assert p.matches_filter(t, {"status": "all", "exclude_areas": ["garage"]}, now=now)
    assert p.matches_filter(t, {"status": "all", "exclude_devices": ["dev2"]}, now=now)


def test_exclude_shopping_drops_the_auto_buy_reminders():
    # The reported workaround it replaces: keeping "Buy softener" out of a spoken
    # digest meant a script filtering on source.buy by hand (#220).
    now = dt(2026, 6, 13, 12)
    buy = task("1", "Buy softener", dt(2026, 6, 10))
    buy["source"] = {"buy": {"asset_id": "a1", "part_id": "p1"}}
    chore = task("2", "Clean gutters", dt(2026, 6, 10))

    on = {"status": "all", "exclude_shopping": True}
    assert not p.matches_filter(buy, on, now=now)
    # Only the buy reminders go — everything else the profile selected stays.
    assert p.matches_filter(chore, on, now=now)


def test_exclude_shopping_is_off_unless_asked_for():
    # A profile saved before the toggle existed has no such key, and must keep
    # every task it had. An inverted check here would silently empty a digest.
    now = dt(2026, 6, 13, 12)
    buy = task("1", "Buy softener", dt(2026, 6, 10))
    buy["source"] = {"buy": {"asset_id": "a1", "part_id": "p1"}}
    assert p.matches_filter(buy, {"status": "all"}, now=now)
    assert p.matches_filter(buy, {"status": "all", "exclude_shopping": False}, now=now)


def test_exclude_shopping_reads_a_real_buy_source_only():
    # buy_source wants both ids; a half-formed source is not a buy reminder, and a
    # wear-part task is a different mechanism entirely.
    now = dt(2026, 6, 13, 12)
    on = {"status": "all", "exclude_shopping": True}
    half = task("1", "A", dt(2026, 6, 10))
    half["source"] = {"buy": {"asset_id": "a1"}}
    wear = task("2", "B", dt(2026, 6, 10))
    wear["source"] = {"part": {"asset_id": "a1", "part_id": "p1"}}
    assert p.matches_filter(half, on, now=now)
    assert p.matches_filter(wear, on, now=now)


def test_matches_filter_empty_exclusions_exclude_nothing():
    # The failure that would hurt most: an inverted check turning "no exclusions" into
    # "exclude everything" empties every profile at once.
    now = dt(2026, 6, 13, 12)
    t = task(
        "1", "A", dt(2026, 6, 10), labels=["mine"], area_id="kitchen", device_id="dev1"
    )
    assert p.matches_filter(
        t,
        {
            "status": "all",
            "exclude_labels": [],
            "exclude_areas": [],
            "exclude_devices": [],
        },
        now=now,
    )
    # A filter block predating exclusions omits the keys entirely.
    assert p.matches_filter(t, {"status": "all"}, now=now)


def test_matches_filter_exclusion_beats_a_satisfied_include():
    now = dt(2026, 6, 13, 12)
    t = task("1", "A", dt(2026, 6, 10), labels=["mine", "pro"], area_id="kitchen")
    assert p.matches_filter(t, {"status": "all", "labels": ["mine"]}, now=now)
    assert not p.matches_filter(
        t, {"status": "all", "labels": ["mine"], "exclude_labels": ["pro"]}, now=now
    )
    assert not p.matches_filter(
        t,
        {"status": "all", "areas": ["kitchen"], "exclude_areas": ["kitchen"]},
        now=now,
    )


def test_matches_filter_unset_area_or_device_survives_an_exclusion():
    # A task with no area must not be dropped by "exclude the garage" — it isn't there.
    now = dt(2026, 6, 13, 12)
    t = task("1", "A", dt(2026, 6, 10))
    assert p.matches_filter(t, {"status": "all", "exclude_areas": ["garage"]}, now=now)
    assert p.matches_filter(t, {"status": "all", "exclude_devices": ["dev1"]}, now=now)


def test_due_queue_applies_exclusions():
    # The queue is what a notification actually sends, so the exclusion has to survive
    # the trip through due_queue, not just the bare predicate.
    now = dt(2026, 6, 13, 12)
    tasks = [
        task("1", "Mine", dt(2026, 6, 1), labels=["mine"]),
        task("2", "Call someone", dt(2026, 6, 8), labels=["pro"]),
    ]
    q = p.due_queue(tasks, {"status": "overdue", "exclude_labels": ["pro"]}, now=now)
    assert [t["name"] for t in q] == ["Mine"]


def test_due_queue_orders_most_overdue_first():
    now = dt(2026, 6, 13, 12)
    tasks = [
        task("1", "Later", dt(2026, 6, 12)),
        task("2", "Earliest", dt(2026, 6, 1)),
        task("3", "Middle", dt(2026, 6, 8)),
        task("4", "Future", dt(2026, 12, 1)),  # filtered out by overdue
    ]
    q = p.due_queue(tasks, {"status": "overdue"}, now=now)
    assert [t["name"] for t in q] == ["Earliest", "Middle", "Later"]


def test_due_queue_sorts_equal_dates_by_name_and_uses_the_window():
    now = dt(2026, 6, 13, 12)
    due = dt(2026, 6, 20)
    tasks = [task("1", "B", due), task("2", "A", due), task("3", "C", due)]
    wide = p.due_queue(
        tasks, {"status": "due_soon"}, now=now, window=timedelta(days=10)
    )
    assert [t["name"] for t in wide] == ["A", "B", "C"]
    assert p.due_queue(tasks, {"status": "due_soon"}, now=now) == []


# ── companions (filter by the integration that owns the task) ───────────────


def _owned(tid="1", integration="battery_notes"):
    """An overdue task owned by *integration*, as a companion's add_task creates it."""
    return task(
        tid,
        "Replace battery",
        dt(2026, 6, 10),
        managed_by={"integration": integration, "display_name": "Battery Notes"},
    )


def test_companions_selects_only_the_named_owner():
    now = dt(2026, 6, 13, 12)
    assert p.matches_filter(
        _owned(), {"status": "all", "companions": ["battery_notes"]}, now=now
    )
    assert not p.matches_filter(
        _owned(integration="printer_glue"),
        {"status": "all", "companions": ["battery_notes"]},
        now=now,
    )


def test_companions_matches_any_of_several():
    now = dt(2026, 6, 13, 12)
    filt = {"status": "all", "companions": ["battery_notes", "dog_glue"]}
    assert p.matches_filter(_owned(integration="dog_glue"), filt, now=now)
    assert not p.matches_filter(_owned(integration="printer_glue"), filt, now=now)


def test_an_unowned_task_is_never_selected_by_a_companions_list():
    # A task the user made in the panel has no managed_by block, so it belongs to no
    # companion. It must not leak into "just the battery tasks".
    now = dt(2026, 6, 13, 12)
    hand_made = task("2", "Water plants", dt(2026, 6, 10))
    assert not p.matches_filter(
        hand_made, {"status": "all", "companions": ["battery_notes"]}, now=now
    )
    # ...and the same task is untouched by an exclude list, which is the other half of
    # the rule: excluding a companion must not sweep up everything unowned.
    assert p.matches_filter(
        hand_made, {"status": "all", "exclude_companions": ["battery_notes"]}, now=now
    )


def test_an_explicitly_null_managed_by_owns_nothing():
    # `managed_by: None` is not the same shape as an absent key, and both reach the
    # matcher: `add_task` stores what it is given. They must read the same.
    now = dt(2026, 6, 13, 12)
    t = task("5", "Nulled", dt(2026, 6, 10), managed_by=None)
    assert not p.matches_filter(
        t, {"status": "all", "companions": ["battery_notes"]}, now=now
    )
    assert p.matches_filter(
        t, {"status": "all", "exclude_companions": ["battery_notes"]}, now=now
    )


def test_a_managed_by_without_an_integration_key_owns_nothing():
    # managed_by is a free-form dict at the service boundary, so a block missing the
    # required key must read as "unowned" rather than crash or match everything.
    now = dt(2026, 6, 13, 12)
    t = task("3", "Odd", dt(2026, 6, 10), managed_by={"display_name": "Nameless"})
    assert not p.matches_filter(
        t, {"status": "all", "companions": ["battery_notes"]}, now=now
    )
    assert p.matches_filter(
        t, {"status": "all", "exclude_companions": ["battery_notes"]}, now=now
    )


def test_exclude_companions_drops_the_owner_and_wins_over_an_include():
    now = dt(2026, 6, 13, 12)
    assert not p.matches_filter(
        _owned(), {"status": "all", "exclude_companions": ["battery_notes"]}, now=now
    )
    assert p.matches_filter(
        _owned(integration="dog_glue"),
        {"status": "all", "exclude_companions": ["battery_notes"]},
        now=now,
    )
    # Exclusions are applied last and win, exactly as they do for labels/areas/devices.
    assert not p.matches_filter(
        _owned(),
        {
            "status": "all",
            "companions": ["battery_notes"],
            "exclude_companions": ["battery_notes"],
        },
        now=now,
    )


def test_an_empty_companions_list_selects_every_owner():
    now = dt(2026, 6, 13, 12)
    assert p.matches_filter(_owned(), {"status": "all", "companions": []}, now=now)
    assert p.matches_filter(_owned(integration="dog_glue"), {"status": "all"}, now=now)


def test_companions_is_anded_with_the_other_axes():
    # Each axis narrows: the right owner in the wrong area is still dropped.
    now = dt(2026, 6, 13, 12)
    t = task(
        "4",
        "Replace battery",
        dt(2026, 6, 10),
        area_id="kitchen",
        managed_by={"integration": "battery_notes", "display_name": "Battery Notes"},
    )
    filt = {"status": "all", "companions": ["battery_notes"], "areas": ["garage"]}
    assert not p.matches_filter(t, filt, now=now)
    assert p.matches_filter(t, {**filt, "areas": ["kitchen"]}, now=now)


def test_normalize_filter_coerces_companion_lists():
    filt = p.normalize_filter(
        {"companions": ["battery_notes", None, ""], "exclude_companions": ("dog_glue",)}
    )
    # None/"" are dropped so an unowned task can never be named by a list, and a tuple
    # is accepted like the other axes.
    assert filt["companions"] == ["battery_notes"]
    assert filt["exclude_companions"] == ["dog_glue"]


# ── companion keys for Home Keeper's own sources ────────────────────────────


def _declarative(spec_id="leak"):
    return task(
        "d",
        "Kitchen leak",
        dt(2026, 6, 10),
        managed_by={"integration": "home_keeper", "display_name": "Leak sensors"},
        source={
            "declarative_companion": {
                "spec_id": spec_id,
                "entity_registry_id": "r1",
                "entity_id": "binary_sensor.kitchen_leak",
            }
        },
    )


def _problem():
    return task(
        "p",
        "NAS problem",
        dt(2026, 6, 10),
        managed_by={"integration": "home_keeper", "display_name": "Home Keeper"},
        source={"problem_sensor": {"entity_id": "binary_sensor.nas_problem"}},
    )


def test_companion_keys_of_a_declarative_companion_task():
    assert p.companion_keys(_declarative()) == {
        "home_keeper",
        "home_keeper:declarative:leak",
    }


def test_companion_keys_of_a_synced_problem_sensor():
    assert p.companion_keys(_problem()) == {
        "home_keeper",
        "home_keeper:problem_sensors",
    }


def test_companion_keys_of_an_outside_companion_ignore_its_source():
    # An outside integration's ``source`` is its own namespace. A key there that
    # happens to share a Home Keeper name must not give the task a Home Keeper key.
    owned = _owned()
    owned["source"] = {
        "problem_sensor": {"entity_id": "binary_sensor.x"},
        "declarative_companion": {"spec_id": "leak"},
    }
    assert p.companion_keys(owned) == {"battery_notes"}


def test_a_problem_sensor_source_that_is_not_a_mapping_adds_no_key():
    t = _problem()
    t["source"] = {"problem_sensor": "binary_sensor.nas_problem"}
    assert p.companion_keys(t) == {"home_keeper"}


def test_a_declarative_source_without_a_spec_id_adds_no_key():
    t = _declarative()
    t["source"] = {"declarative_companion": {"entity_id": "binary_sensor.kitchen_leak"}}
    assert p.companion_keys(t) == {"home_keeper"}


def test_companion_keys_of_a_task_nobody_claims_is_empty():
    assert p.companion_keys(task("h", "Water plants", dt(2026, 6, 10))) == set()


def test_companion_keys_tolerate_a_source_that_is_not_a_mapping():
    t = _declarative()
    t["source"] = "legacy"
    assert p.companion_keys(t) == {"home_keeper"}


def test_a_declarative_key_selects_only_that_specs_tasks():
    now = dt(2026, 6, 13, 12)
    filt = {"status": "all", "companions": ["home_keeper:declarative:leak"]}
    assert p.matches_filter(_declarative("leak"), filt, now=now)
    assert not p.matches_filter(_declarative("pulse"), filt, now=now)
    assert not p.matches_filter(_problem(), filt, now=now)


def test_the_problem_sensors_key_selects_only_synced_problem_sensors():
    now = dt(2026, 6, 13, 12)
    filt = {"status": "all", "companions": ["home_keeper:problem_sensors"]}
    assert p.matches_filter(_problem(), filt, now=now)
    assert not p.matches_filter(_declarative(), filt, now=now)


def test_the_home_keeper_domain_still_selects_both_kinds():
    # A Profile saved before the narrower keys existed keeps every task it had.
    now = dt(2026, 6, 13, 12)
    filt = {"status": "all", "companions": ["home_keeper"]}
    assert p.matches_filter(_declarative(), filt, now=now)
    assert p.matches_filter(_problem(), filt, now=now)


def test_a_declarative_key_in_exclude_companions_drops_only_that_spec():
    now = dt(2026, 6, 13, 12)
    filt = {"status": "all", "exclude_companions": ["home_keeper:declarative:leak"]}
    assert not p.matches_filter(_declarative("leak"), filt, now=now)
    assert p.matches_filter(_declarative("pulse"), filt, now=now)
    assert p.matches_filter(_problem(), filt, now=now)


# ── the service-only "none" status ──────────────────────────────────────────


def test_with_status_replaces_the_status_and_leaves_the_original_alone():
    # A per-call override must not reach the stored profile: `resolve_profile` hands
    # back the live options entry, so mutating in place would leak "everything" into
    # a profile the user saved as "overdue".
    filt = p.normalize_filter({"status": "overdue", "labels": ["dog"]})
    widened = p.with_status(filt, "all")
    assert widened["status"] == "all"
    assert filt["status"] == "overdue"
    assert widened["labels"] == ["dog"]


def test_with_status_accepts_every_service_status():
    filt = p.normalize_filter({"status": "overdue"})
    for status in p.SERVICE_STATUSES:
        assert p.with_status(filt, status)["status"] == status
    assert p.STATUS_NONE in p.SERVICE_STATUSES


def test_with_status_leaves_the_filter_alone_for_no_override():
    # The ordinary case: a call that did not ask for one. An unknown value falls back
    # the same way rather than raising, matching every other clamp in this module.
    filt = p.normalize_filter({"status": "due_soon"})
    for value in (None, "", "sometimes", 3):
        assert p.with_status(filt, value)["status"] == "due_soon"


def test_status_none_matches_nothing_that_every_other_status_would():
    now = dt(2026, 6, 13, 12)
    overdue = task("t", "X", dt(2026, 6, 1))
    assert p.matches_filter(overdue, p.normalize_filter({"status": "all"}), now=now)
    none = p.with_status(p.normalize_filter({"status": "all"}), p.STATUS_NONE)
    assert p.matches_filter(overdue, none, now=now) is False
    assert p.due_queue([overdue], none, now=now) == []


def test_a_stored_none_status_reads_back_as_overdue():
    # The boundary that keeps "match nothing" a per-call option and never a saved
    # profile. `STATUSES` stays three-valued so this clamp does the work; widening it
    # "for symmetry" would let a user save a profile that can never select anything.
    assert p.normalize_filter({"status": "none"})["status"] == "overdue"
    assert p.normalize_profile({"filter": {"status": "none"}})["filter"]["status"] == (
        "overdue"
    )
    assert p.STATUS_NONE not in p.STATUSES


# ── use tasks ────────────────────────────────────────────────────────────────


def test_include_use_tasks_is_off_for_a_saved_profile_and_survives_a_save():
    assert p.normalize_filter({})["include_use_tasks"] is False
    assert p.normalize_filter({"include_use_tasks": 1})["include_use_tasks"] is True


def test_status_none_matches_no_use_task():
    now = dt(2026, 6, 13, 12)
    use = task("u", "Hours", None, recurrence_type="use")
    filt = p.normalize_filter({"status": "all", "include_use_tasks": True})
    assert p.matches_filter(use, filt, now=now) is True
    assert p.matches_filter(use, p.with_status(filt, p.STATUS_NONE), now=now) is False


def test_the_notification_queue_holds_dated_tasks_only():
    # A use task never ends, so a walk that sends it would never reach its end.
    now = dt(2026, 6, 13, 12)
    use = task("u", "Hours", None, recurrence_type="use")
    late = task("t", "Filter", dt(2026, 6, 1))
    filt = p.normalize_filter({"status": "all", "include_use_tasks": True})
    assert [t["id"] for t in p.due_queue([use, late], filt, now=now)] == ["t"]


# ── the built-in profile ─────────────────────────────────────────────────────


def test_the_built_in_profile_is_first_and_names_the_home_keeper_list():
    mine = p.normalize_profile({"id": "x", "name": "Mine"})
    listed = p.with_built_in([mine], "todo.renamed")
    assert listed[1:] == [mine]
    assert listed[0] == {
        "id": "home_keeper_all_tasks",
        "name": "All tasks",
        "filter": {
            **p.normalize_filter({}),
            "status": "all",
            "include_use_tasks": True,
        },
        "sync": {
            "entity_id": "todo.renamed",
            "two_way": True,
            "vanish_as_completed": False,
            "include_buy_tasks": False,
            "line_style": "with_verb",
        },
    }


def test_the_built_in_profile_has_no_list_while_the_entity_is_missing():
    assert p.with_built_in([], None)[0]["sync"]["entity_id"] == ""
    assert p.with_built_in([])[0]["sync"]["entity_id"] == ""


def test_the_built_in_profile_selects_dated_use_and_buy_tasks():
    now = dt(2026, 6, 13, 12)
    filt = p.with_built_in([])[0]["filter"]
    buy = {"buy": {"asset_id": "a", "part_id": "b"}}
    for item in (
        task("a", "Far", dt(2027, 6, 1)),
        task("b", "Late", dt(2026, 6, 1)),
        task("c", "Hours", None, recurrence_type="use"),
        task("d", "Buy filter", dt(2026, 6, 13), recurrence_type="one-off", source=buy),
    ):
        assert p.matches_filter(item, filt, now=now), item["name"]
    waits = task("e", "Waits", None, recurrence_type="triggered")
    assert not p.matches_filter(waits, filt, now=now)
    off = task("f", "Off", dt(2026, 6, 1), enabled=False)
    assert not p.matches_filter(off, filt, now=now)


def test_the_built_in_profile_is_never_stored():
    listed = p.with_built_in([p.normalize_profile({"id": "x", "name": "Mine"})])
    assert [q["id"] for q in p.normalize_profiles(listed)] == ["x"]


def test_a_user_profile_wins_the_name_of_the_built_in_profile():
    mine = p.normalize_profile({"id": "x", "name": "All tasks"})
    assert p.resolve_profile(p.with_built_in([mine]), "All tasks")["id"] == "x"
    assert p.resolve_profile(p.with_built_in([]), "All tasks")["id"] == (
        p.BUILT_IN_ALL_TASKS_ID
    )
    by_id = p.resolve_profile(p.with_built_in([mine]), p.BUILT_IN_ALL_TASKS_ID)
    assert by_id["id"] == p.BUILT_IN_ALL_TASKS_ID


def test_the_first_of_2_profiles_with_1_name_wins():
    twins = [p.normalize_profile({"id": i, "name": "Twin"}) for i in ("z", "a")]
    assert p.resolve_profile(twins, "Twin")["id"] == "z"
