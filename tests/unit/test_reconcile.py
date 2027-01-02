"""Unit tests for the pure wear-part → task reconciler (``reconcile.py``).

These exercise the create/anchor/heal/orphan/update branches directly, without a
Home Assistant runtime. The store wraps this with persistence (integration tests).
"""

from datetime import UTC, datetime, timedelta, timezone

import hk_reconcile as rc
import hk_recurrence as r
import pytest

TZ = timezone(timedelta(hours=-4))
NOW = datetime(2026, 6, 13, 10, tzinfo=TZ)


def _asset(aid="a1", name="Heater", parts=None, **extra):
    return {"id": aid, "name": name, "parts": parts or [], **extra}


def _wear_part(pid="p1", name="Anode", interval=12, unit="months", **extra):
    return {
        "id": pid,
        "name": name,
        "type": "wear",
        "replace_interval": interval,
        "replace_unit": unit,
        **extra,
    }


def _reconcile(assets, tasks=None):
    return rc.reconcile_part_tasks(assets, tasks or {}, now=NOW)


def _only(tasks):
    assert len(tasks) == 1, tasks
    return next(iter(tasks.values()))


# ── the name of an appliance with no name of its own ──────────────────────────
@pytest.mark.parametrize(
    ("asset", "device_names", "expected"),
    [
        ({"name": "Heater", "device_id": "d1"}, {"d1": "Boiler"}, "Heater"),
        ({"name": "", "device_id": "d1"}, {"d1": "Boiler"}, "Boiler"),
        ({"device_id": "d1"}, {"d1": "Boiler"}, "Boiler"),
        ({"name": "", "device_id": "d1"}, {"d1": ""}, ""),
        ({"name": "", "device_id": "d1"}, {"d2": "Boiler"}, ""),
        ({"name": "", "device_id": None}, {"d1": "Boiler"}, ""),
        ({"name": ""}, {"d1": "Boiler"}, ""),
        ({"name": "", "device_id": "d1", "device_name": "Old"}, {}, "Old"),
        ({"name": "", "device_id": "d1", "device_name": "Old"}, {"d1": ""}, ""),
        ({"name": "", "device_id": "d1", "device_name": "Old"}, None, ""),
        ({"name": "", "device_id": None, "device_name": "Old"}, {}, ""),
        ({"name": "Heater", "device_id": "d1"}, None, "Heater"),
    ],
)
def test_appliance_name(asset, device_names, expected):
    assert rc.appliance_name(asset, device_names) == expected


def test_the_device_names_both_tasks_of_a_counted_part():
    asset = _asset(name="", device_id="d1", parts=[_wear_part(unit="uses")])
    old, _ = rc.reconcile_part_tasks({"a1": asset}, {}, now=NOW)
    assert {t["name"] for t in old.values()} == {
        "Replace Anode (Appliance)",
        "Use Appliance",
    }
    new, changed = rc.reconcile_part_tasks(
        {"a1": asset}, old, device_names={"d1": "Boiler"}, now=NOW
    )
    assert changed is True
    assert {t["name"] for t in new.values()} == {"Replace Anode (Boiler)", "Use Boiler"}
    # The same tasks, with only the name changed.
    assert set(new) == set(old)
    for tid, task in new.items():
        assert {**task, "name": ""} == {**old[tid], "name": ""}
    again, changed = rc.reconcile_part_tasks(
        {"a1": asset}, new, device_names={"d1": "Boiler"}, now=NOW
    )
    assert (again, changed) == (new, False)


# ── creation / anchoring ──────────────────────────────────────────────────────
def test_creates_task_anchored_on_last_replaced():
    asset = _asset(device_id="dev1", parts=[_wear_part(last_replaced="2025-05-01")])
    tasks, changed = _reconcile({"a1": asset})
    assert changed is True
    task = _only(tasks)
    assert task["name"] == "Replace Anode (Heater)"
    assert task["device_id"] == "dev1"
    assert task["source"]["part"] == {"asset_id": "a1", "part_id": "p1"}
    anchor = datetime.fromisoformat("2025-05-01").replace(tzinfo=TZ)
    assert task["last_completed"] == anchor.isoformat()
    assert (
        task["next_due"]
        == r.compute_floating_next_due(anchor, 12, "months", now=NOW).isoformat()
    )


def test_creates_task_due_now_when_no_last_replaced():
    asset = _asset(parts=[_wear_part()])
    tasks, _ = _reconcile({"a1": asset})
    task = _only(tasks)
    # No recorded replacement → due now (not "assumed fresh" a full interval out).
    # An unknown replacement history is surfaced now; the user can backdate the
    # replacement or mark it done.
    assert task["last_completed"] is None
    assert task["next_due"] == NOW.isoformat()


def test_uses_appliance_fallback_when_asset_name_blank():
    asset = _asset(name="", parts=[_wear_part()])
    task = _only(_reconcile({"a1": asset})[0])
    # Default (English) fallback word; mirrors the panel's appliance.fallbackName.
    assert task["name"] == "Replace Anode (Appliance)"


# ── localized generated name (hass.config.language, resolved by the store) ─────
def test_localized_name_template_is_applied_on_create():
    # The store passes the language-resolved template + fallback in; the reconciler
    # formats the name with them (this is how a Polish household gets a Polish name).
    asset = _asset(parts=[_wear_part()])
    tasks, _ = rc.reconcile_part_tasks(
        {"a1": asset},
        {},
        name_template="Wymień {part} ({asset})",
        appliance_fallback="Urządzenie",
        now=NOW,
    )
    assert _only(tasks)["name"] == "Wymień Anode (Heater)"


def test_localized_appliance_fallback_is_applied_when_asset_name_blank():
    asset = _asset(name="", parts=[_wear_part()])
    tasks, _ = rc.reconcile_part_tasks(
        {"a1": asset},
        {},
        name_template="Wymień {part} ({asset})",
        appliance_fallback="Urządzenie",
        now=NOW,
    )
    assert _only(tasks)["name"] == "Wymień Anode (Urządzenie)"


def test_language_change_rewrites_generated_name_as_drift():
    # A task created in English is re-reconciled with a Polish template: the name
    # differs, so the existing drift branch updates it (this is what an entry reload
    # after a language change triggers — no bespoke migration needed).
    asset = _asset(parts=[_wear_part()])
    english, _ = _reconcile({"a1": asset})
    assert _only(english)["name"] == "Replace Anode (Heater)"
    tid = _only(english)["id"]
    polish, changed = rc.reconcile_part_tasks(
        {"a1": asset},
        english,
        name_template="Wymień {part} ({asset})",
        appliance_fallback="Urządzenie",
        now=NOW,
    )
    assert changed is True
    assert polish[tid]["name"] == "Wymień Anode (Heater)"


# ── what does NOT create a task ───────────────────────────────────────────────
def test_consumable_part_creates_no_task():
    asset = _asset(parts=[{"id": "p1", "name": "Filter", "type": "consumable"}])
    tasks, changed = _reconcile({"a1": asset})
    assert tasks == {} and changed is False


def test_wear_part_without_interval_creates_no_task():
    asset = _asset(
        parts=[{"id": "p1", "name": "Belt", "type": "wear", "replace_interval": None}]
    )
    tasks, changed = _reconcile({"a1": asset})
    assert tasks == {} and changed is False


def test_non_part_tasks_are_carried_through_untouched():
    standalone = {"id": "t9", "name": "Standalone", "source": None}
    tasks, changed = _reconcile({}, {"t9": standalone})
    assert changed is False
    assert tasks["t9"] is standalone


def test_malformed_part_source_does_not_crash_reconcile():
    # Regression: a task carrying a reserved-but-malformed part source (dict without
    # asset_id/part_id) must be ignored, not reach the bracket access that would raise
    # KeyError inside async_setup_entry and brick the entry on every restart.
    bad = {"id": "tbad", "name": "Bogus", "source": {"part": {"foo": 1}}}
    tasks, changed = _reconcile({}, {"tbad": bad})
    assert changed is False
    assert tasks["tbad"] is bad  # carried through untouched, no crash


# ── idempotency ───────────────────────────────────────────────────────────────
def test_second_reconcile_is_idempotent():
    asset = _asset(device_id="dev1", parts=[_wear_part(last_replaced="2025-05-01")])
    first, _ = _reconcile({"a1": asset})
    second, changed = _reconcile({"a1": asset}, first)
    assert changed is False
    assert second == first


# ── orphan removal ────────────────────────────────────────────────────────────
def test_removes_task_when_part_disappears():
    asset = _asset(parts=[_wear_part()])
    created, _ = _reconcile({"a1": asset})
    # Part removed from the asset entirely.
    empty_asset = _asset(parts=[])
    tasks, changed = _reconcile({"a1": empty_asset}, created)
    assert changed is True and tasks == {}


@pytest.mark.parametrize(
    "part", [_wear_part(interval=None), {"id": "p1", "name": "Anode", "type": "x"}]
)
def test_pauses_task_when_wear_cadence_cleared(part):
    created, _ = _reconcile({"a1": _asset(parts=[_wear_part()])})
    before = _only(created)
    before["notes"] = "Mine"
    tasks, changed = _reconcile({"a1": _asset(parts=[part])}, created)
    assert changed is True
    assert _only(tasks) == {**before, "enabled": False}
    again, changed = _reconcile({"a1": _asset(parts=[part])}, tasks)
    assert changed is False and again == tasks


def test_a_paused_task_follows_its_part():
    created, _ = _reconcile({"a1": _asset(parts=[_wear_part()])})
    paused, _ = _reconcile({"a1": _asset(parts=[_wear_part(interval=None)])}, created)
    moved = _asset(
        name="Boiler",
        device_id="d9",
        area_id="attic",
        parts=[_wear_part(name="Rod", interval=None, tag_id="t")],
    )
    tasks, changed = _reconcile({"a1": moved}, paused)
    task = _only(tasks)
    assert changed is True
    assert task["name"] == "Replace Rod (Boiler)"
    assert (task["device_id"], task["area_id"], task["tag_id"]) == ("d9", "attic", "t")
    assert task["enabled"] is False
    gone, changed = _reconcile({"a1": _asset(name="Boiler")}, tasks)
    assert changed is True and gone == {}


def _edit(before_part, after_part, tasks):
    before = _asset(parts=[before_part] if before_part else [])
    return rc.resume_part_tasks(before, _asset(parts=[after_part]), tasks, now=NOW)


def _part_task(enabled, part_id="p1", asset_id="a1", **link):
    part = {"asset_id": asset_id, "part_id": part_id, **link}
    task = {"id": "t1", "source": {"part": part}}
    return {"t1": task if enabled is None else {**task, "enabled": enabled}}


def test_a_new_interval_resumes_the_paused_task():
    tasks = _part_task(False)
    resumed = _edit(_wear_part(interval=None), _wear_part(), tasks)
    assert resumed == {"t1": {**tasks["t1"], "enabled": True}}
    assert tasks["t1"]["enabled"] is False
    assert set(_edit(None, _wear_part(), tasks)) == {"t1"}


@pytest.mark.parametrize(
    ("old", "new", "tasks"),
    [
        (12, 6, _part_task(False)),
        (12, None, _part_task(False)),
        (None, 12, _part_task(True)),
        (None, 12, _part_task(None)),
        (None, 12, _part_task(False, part_id="p2")),
        (None, 12, _part_task(False, asset_id="a2")),
        (None, 12, _part_task(False, role="use")),
        (None, 12, _part_task(False, manual=True)),
        (None, 12, {"t1": {"id": "t1", "enabled": False}}),
    ],
)
def test_every_other_task_stays_as_it_is(old, new, tasks):
    assert _edit(_wear_part(interval=old), _wear_part(interval=new), tasks) == {}


@pytest.mark.parametrize(("limit", "due"), [(3, True), (4, False)])
def test_a_resumed_counted_item_is_due_only_at_its_new_limit(limit, due):
    counted = {**_wear_part(interval=limit), "replace_unit": "uses"}
    replace = {**_part_task(False)["t1"], "next_due": "2026-06-01T10:00:00+00:00"}
    done = [{"ts": f"2026-06-0{day}T10:00:00+00:00"} for day in (1, 2, 3)]
    use = {**_part_task(False, role="use")["t1"], "id": "u1", "completions": done}
    tasks = {"t1": replace, "u1": use}
    resumed = _edit({**counted, "replace_interval": None}, counted, tasks)
    next_due = replace["next_due"] if due else None
    assert resumed == {
        "t1": {**replace, "enabled": True, "next_due": next_due},
        "u1": {**use, "enabled": True},
    }
    # A task that the edit does not enable keeps its due date.
    on = {"t1": {**replace, "enabled": True}, "u1": use}
    assert set(_edit({**counted, "replace_interval": None}, counted, on)) == {"u1"}


def test_resume_goes_past_a_task_that_does_not_match():
    tasks = {
        "none": {"id": "none", "enabled": False},
        "other": {**_part_task(False, part_id="p2")["t1"], "id": "other"},
        **_part_task(False),
    }
    assert set(_edit(_wear_part(interval=None), _wear_part(), tasks)) == {"t1"}


@pytest.mark.parametrize(
    ("part", "tasks", "paused"),
    [
        (_wear_part(), _part_task(True), False),
        (_wear_part(interval=None), _part_task(True), True),
        (_wear_part(), _part_task(True, role="use"), True),
        (_wear_part(unit="uses"), _part_task(True, role="use"), False),
        (_wear_part(unit="uses"), _part_task(True), False),
        (_wear_part(interval=None), _part_task(True, manual=True), False),
        (_wear_part(interval=None), _part_task(True, part_id="p2"), False),
        (_wear_part(interval=None), _part_task(True, asset_id="a2"), False),
        (_wear_part(interval=None), {"t1": {"id": "t1"}}, False),
    ],
)
def test_is_paused_part_task(part, tasks, paused):
    assets = {"a1": _asset(parts=[part])}
    assert rc.is_paused_part_task(tasks["t1"], assets) is paused


def test_no_task_is_paused_on_an_appliance_with_no_part_list():
    task = _part_task(False)["t1"]
    assert rc.is_paused_part_task(task, {"a1": {"id": "a1"}}) is False
    assert rc.is_paused_part_task(task, {"a1": {"id": "a1", "parts": None}}) is False


# ── updates ───────────────────────────────────────────────────────────────────
def test_renaming_asset_updates_task_name():
    created, _ = _reconcile({"a1": _asset(parts=[_wear_part()])})
    renamed = _asset(name="Boiler", parts=[_wear_part()])
    tasks, changed = _reconcile({"a1": renamed}, created)
    assert changed is True
    assert _only(tasks)["name"] == "Replace Anode (Boiler)"


def test_changing_interval_rebases_off_anchor_not_now():
    # A task anchored on last_replaced=2025-05-01; bumping 12→24 months should
    # extend from the anchor (2027-05-01), not restart from now.
    asset = _asset(parts=[_wear_part(interval=12, last_replaced="2025-05-01")])
    created, _ = _reconcile({"a1": asset})
    bumped = _asset(parts=[_wear_part(interval=24, last_replaced="2025-05-01")])
    tasks, changed = _reconcile({"a1": bumped}, created)
    assert changed is True
    anchor = datetime.fromisoformat("2025-05-01").replace(tzinfo=TZ)
    assert (
        _only(tasks)["next_due"]
        == r.compute_floating_next_due(anchor, 24, "months", now=NOW).isoformat()
    )


def test_changing_device_id_updates_task():
    created, _ = _reconcile({"a1": _asset(device_id="dev1", parts=[_wear_part()])})
    moved = _asset(device_id="dev2", parts=[_wear_part()])
    tasks, changed = _reconcile({"a1": moved}, created)
    assert changed is True and _only(tasks)["device_id"] == "dev2"


def test_changing_area_id_updates_task():
    created, _ = _reconcile({"a1": _asset(area_id="area1", parts=[_wear_part()])})
    moved = _asset(area_id="area2", parts=[_wear_part()])
    tasks, changed = _reconcile({"a1": moved}, created)
    assert changed is True and _only(tasks)["area_id"] == "area2"


def test_changing_replace_unit_updates_task():
    created, _ = _reconcile({"a1": _asset(parts=[_wear_part(unit="months")])})
    changed_unit = _asset(parts=[_wear_part(unit="weeks")])
    tasks, changed = _reconcile({"a1": changed_unit}, created)
    assert changed is True and _only(tasks)["unit"] == "weeks"


def test_updating_one_of_several_part_tasks_writes_to_the_right_task():
    # Regression: the update branch wrote ``result[tid]`` using a stale loop variable
    # left over from the orphan/index loops instead of ``existing_tid``. With two or
    # more part-tasks present, renaming a non-last one corrupted a *different* task's
    # slot (the rename landed on the wrong id, dropping a task entirely).
    a1 = _asset(aid="a1", name="Heater", parts=[_wear_part(pid="p1")])
    a2 = _asset(aid="a2", name="Boiler", parts=[_wear_part(pid="p2")])
    created, _ = _reconcile({"a1": a1, "a2": a2})
    assert len(created) == 2

    # Rename only the first asset; the second is untouched.
    a1_renamed = _asset(aid="a1", name="HeaterRENAMED", parts=[_wear_part(pid="p1")])
    tasks, changed = _reconcile({"a1": a1_renamed, "a2": a2}, created)

    assert changed is True
    # Both tasks survive, each still keyed to its own part, with names applied to the
    # correct task (no cross-contamination).
    by_asset = {t["source"]["part"]["asset_id"]: t for t in tasks.values()}
    assert set(by_asset) == {"a1", "a2"}
    assert by_asset["a1"]["name"] == "Replace Anode (HeaterRENAMED)"
    assert by_asset["a2"]["name"] == "Replace Anode (Boiler)"


# ── timezone healing vs. real completions ─────────────────────────────────────
def test_heals_legacy_naive_last_completed():
    # Simulate a task persisted by an older build: naive last_completed/next_due.
    created, _ = _reconcile(
        {"a1": _asset(parts=[_wear_part(last_replaced="2025-05-01")])}
    )
    task = _only(created)
    tid = task["id"]
    task["last_completed"] = "2025-05-01T00:00:00"  # naive (no tz)
    task["next_due"] = "2026-05-01T00:00:00"  # naive
    tasks, changed = _reconcile(
        {"a1": _asset(parts=[_wear_part(last_replaced="2025-05-01")])}, created
    )
    assert changed is True
    healed = tasks[tid]
    assert healed["last_completed"].endswith("-04:00")  # now aware
    assert datetime.fromisoformat(healed["next_due"]).tzinfo is not None


def test_real_aware_completion_is_not_reverted():
    # A real completion (aware, later than the part's last_replaced anchor) must
    # survive reconcile untouched — the regression that prompted this extraction.
    asset = _asset(parts=[_wear_part(last_replaced="2025-05-01")])
    created, _ = _reconcile({"a1": asset})
    task = _only(created)
    tid = task["id"]
    completion = datetime(2026, 6, 1, 9, tzinfo=TZ).isoformat()
    task["last_completed"] = completion
    task["next_due"] = r.compute_floating_next_due(
        datetime(2026, 6, 1, 9, tzinfo=TZ), 12, "months", now=NOW
    ).isoformat()
    tasks, changed = _reconcile({"a1": asset}, created)
    assert changed is False
    assert tasks[tid]["last_completed"] == completion


# ── helpers ───────────────────────────────────────────────────────────────────
def test_part_source_extracts_provenance():
    assert rc.part_source({"source": {"part": {"asset_id": "a", "part_id": "p"}}}) == {
        "asset_id": "a",
        "part_id": "p",
    }
    assert rc.part_source({"source": None}) is None
    assert rc.part_source({}) is None
    assert rc.part_source({"source": {"part": "notadict"}}) is None


# ── manual consumable links ───────────────────────────────────────────────────
def _manual_link_task(tid="m1", aid="a1", pid="p1"):
    """A user-owned task manually linked to a consumable (note ``manual: True``)."""
    return {
        "id": tid,
        "name": "Replace fridge filter",
        "recurrence_type": "sensor",
        "source": {"part": {"asset_id": aid, "part_id": pid, "manual": True}},
    }


def _listed_task(tid="m1", aid="a1", pid="p1"):
    """A user-owned task linked to a consumable through ``source.parts`` (#493)."""
    return {
        "id": tid,
        "name": "Replace filter",
        "source": {"parts": [{"asset_id": aid, "part_id": pid}]},
    }


def test_is_manual_part_link_discriminates():
    assert rc.is_manual_part_link(_manual_link_task()) is True
    # A reconciler-derived task (no manual flag) is not a manual link.
    derived = {"source": {"part": {"asset_id": "a1", "part_id": "p1"}}}
    assert rc.is_manual_part_link(derived) is False
    assert rc.is_manual_part_link({"source": None}) is False


def test_manual_link_is_not_orphan_deleted():
    # A manual link to a *consumable* (no wear cadence -> not in ``desired``) must
    # survive reconcile; the pre-fix bug deleted it as an orphan.
    asset = _asset(parts=[{"id": "p1", "name": "Filter", "type": "consumable"}])
    link = _manual_link_task()
    tasks, changed = _reconcile({"a1": asset}, {"m1": link})
    assert changed is False
    assert tasks["m1"] is link


def test_manual_link_is_not_updated_by_reconcile():
    # Even when the linked part IS a wear part with a cadence, the manual link is
    # left untouched (the reconciler owns only its own derived task, if any).
    asset = _asset(device_id="dev1", parts=[_wear_part(pid="p1", name="Anode")])
    link = _manual_link_task(pid="p1")
    tasks, changed = _reconcile({"a1": asset}, {"m1": dict(link)})
    # The manual link is carried through verbatim...
    assert tasks["m1"] == link
    # ...and a separate reconciler-derived task is created for the wear part.
    derived = [
        t for t in tasks.values() if rc.part_source(t) and not rc.is_manual_part_link(t)
    ]
    assert len(derived) == 1
    assert changed is True


def test_manual_link_cleared_when_part_removed():
    # The consumable the task is linked to is removed while the appliance survives →
    # the manual link is cleared (task lives on as a standalone task) rather than left
    # dangling to silently no-op on completion.
    asset = _asset(parts=[{"id": "p1", "name": "Filter", "type": "consumable"}])
    link = _listed_task(pid="p1")
    _reconcile({"a1": asset}, {"m1": dict(link)})  # part present → kept (sanity)
    empty = _asset(parts=[])
    tasks, changed = _reconcile({"a1": empty}, {"m1": link})
    assert changed is True
    assert tasks["m1"]["source"] is None
    # Idempotent: a second pass over the now-cleared task changes nothing.
    _again, changed2 = _reconcile({"a1": empty}, tasks)
    assert changed2 is False


def test_clearing_a_dangling_link_keeps_the_tasks_other_namespaces():
    # The part is gone, so the link goes — but the namespace of the integration that
    # made the task stays. Setting ``source = None`` here orphaned every glue task on
    # an appliance whose part list moved.
    asset = _asset(parts=[])
    link = _listed_task(pid="p1")
    link["source"]["battery_notes"] = {"device_id": "dev1"}
    tasks, changed = _reconcile({"a1": asset}, {"m1": link})
    assert changed is True
    assert tasks["m1"]["source"] == {"battery_notes": {"device_id": "dev1"}}
    # Idempotent: the second pass sees no part link and changes nothing.
    _again, changed2 = _reconcile({"a1": asset}, tasks)
    assert changed2 is False


def test_manual_link_cleared_when_whole_asset_gone():
    # The linked asset no longer exists at all (e.g. mid-reconcile) → link cleared.
    link = _listed_task(aid="ghost", pid="p1")
    tasks, changed = _reconcile({}, {"m1": link})
    assert changed is True
    assert tasks["m1"]["source"] is None


def test_qualify_iso():
    assert rc.qualify_iso("2025-05-01", TZ) == "2025-05-01T00:00:00-04:00"
    # Already-aware values are returned unchanged.
    assert (
        rc.qualify_iso("2025-05-01T12:00:00-04:00", TZ) == "2025-05-01T12:00:00-04:00"
    )
    assert rc.qualify_iso(None, TZ) is None
    assert rc.qualify_iso("", TZ) is None
    assert rc.qualify_iso("not-a-date", TZ) is None


# ── auto-buy tasks (reconcile_buy_tasks) ───────────────────────────────────────
def _consumable(
    pid="p1", name="Filter", stock=0, reorder_at=1, create_buy_task=True, **extra
):
    return {
        "id": pid,
        "name": name,
        "type": "consumable",
        "stock": stock,
        "reorder_at": reorder_at,
        "create_buy_task": create_buy_task,
        **extra,
    }


def _buy_reconcile(assets, tasks=None):
    return rc.reconcile_buy_tasks(assets, tasks or {}, now=NOW)


def test_creates_buy_task_when_low():
    asset = _asset(device_id="dev1", parts=[_consumable(stock=0, reorder_at=2)])
    tasks, changed = _buy_reconcile({"a1": asset})
    assert changed is True
    task = _only(tasks)
    assert task["name"] == "Buy Filter"
    assert task["recurrence_type"] == "one-off"
    assert task["device_id"] == "dev1"
    buy = {"asset_id": "a1", "part_id": "p1", "generated_name": "Buy Filter"}
    assert task["source"]["buy"] == buy
    assert rc.buy_source(task) == buy


def test_no_buy_task_when_not_low():
    asset = _asset(parts=[_consumable(stock=5, reorder_at=2)])
    tasks, changed = _buy_reconcile({"a1": asset})
    assert changed is False
    assert tasks == {}


def test_no_buy_task_when_option_off():
    asset = _asset(parts=[_consumable(stock=0, reorder_at=1, create_buy_task=False)])
    tasks, changed = _buy_reconcile({"a1": asset})
    assert changed is False
    assert tasks == {}


def test_no_buy_task_without_reorder_threshold():
    # Low is undefined without a reorder threshold, so nothing is desired.
    asset = _asset(parts=[_consumable(stock=0, reorder_at=None)])
    tasks, changed = _buy_reconcile({"a1": asset})
    assert changed is False
    assert tasks == {}


def test_removes_buy_task_when_restocked():
    asset = _asset(parts=[_consumable(stock=0, reorder_at=1)])
    tasks, _ = _buy_reconcile({"a1": asset})
    assert len(tasks) == 1
    # Restock above the threshold → the reminder is orphan-removed.
    asset["parts"][0]["stock"] = 5
    tasks2, changed = _buy_reconcile({"a1": asset}, tasks)
    assert changed is True
    assert tasks2 == {}


def test_idempotent_while_still_low():
    asset = _asset(parts=[_consumable(stock=0, reorder_at=1)])
    tasks, _ = _buy_reconcile({"a1": asset})
    # A second pass while still low creates no duplicate.
    tasks2, changed = _buy_reconcile({"a1": asset}, tasks)
    assert changed is False
    assert len(tasks2) == 1


def test_no_respawn_when_completed_task_present_and_still_low():
    asset = _asset(parts=[_consumable(stock=0, reorder_at=1)])
    tasks, _ = _buy_reconcile({"a1": asset})
    task = _only(tasks)
    # Simulate the user completing the reminder (still low, stock not yet updated):
    # a completed buy task still "occupies" the episode and blocks a duplicate.
    task["last_completed"] = NOW.isoformat()
    tasks2, changed = _buy_reconcile({"a1": asset}, {task["id"]: task})
    assert changed is False
    assert len(tasks2) == 1


def test_each_part_gets_its_own_answer_after_the_done():
    """A part with no new reminder does not stop the pass for the parts after it."""

    def pass_with(stocks, tasks):
        parts = [
            _consumable(pid=pid, name=pid, stock=stock, reorder_at=9)
            for pid, stock in stocks.items()
        ]
        return _buy_reconcile({"a1": _asset(parts=parts)}, tasks)[0]

    def by_part(tasks):
        return {rc.buy_source(task)["part_id"]: task for task in tasks.values()}

    stocks = {"none": 5, "same": 5, "less": 5, "less2": 5}
    tasks = pass_with(stocks, {})
    for part_id, task in by_part(tasks).items():
        task["next_due"] = None
        task["last_completed"] = "2026-06-01T10:00:00+00:00"
        # The order of the stored log is not the order in time: the newest one counts.
        level = {"stock": 5, "reorder_at": 9}
        old = {"stock": 1, "reorder_at": 9}
        task["completions"] = [
            {"ts": "2026-06-01T10:00:00+00:00", "buy_level": level},
            {"ts": "2026-05-01T10:00:00+00:00", "buy_level": old},
        ]
        if part_id == "none":
            task["completions"] = []
    before = {part_id: task["id"] for part_id, task in by_part(tasks).items()}
    after = by_part(pass_with({**stocks, "less": 4, "less2": 4}, tasks))
    replaced = {
        part_id for part_id in stocks if after[part_id]["id"] != before[part_id]
    }
    assert replaced == {"less", "less2"}
    assert after["less"]["recurrence_type"] == "one-off"


def test_a_buy_completion_with_no_valid_time_stops_no_pass():
    asset = _asset(parts=[_consumable(stock=0, reorder_at=1)])
    tasks, _ = _buy_reconcile({"a1": asset})
    task = _only(tasks)
    task["last_completed"] = NOW.isoformat()
    task["next_due"] = None
    task["completions"] = [{"ts": "not a time"}, {}]
    after, changed = _buy_reconcile({"a1": asset}, tasks)
    assert (after, changed) == (tasks, False)


def test_removes_buy_task_when_part_gone():
    asset = _asset(parts=[_consumable(stock=0, reorder_at=1)])
    tasks, _ = _buy_reconcile({"a1": asset})
    empty = _asset(parts=[])
    tasks2, changed = _buy_reconcile({"a1": empty}, tasks)
    assert changed is True
    assert tasks2 == {}


def test_buy_task_carries_area_from_asset():
    asset = _asset(area_id="garage", parts=[_consumable()])
    task = _only(_buy_reconcile({"a1": asset})[0])
    assert task["area_id"] == "garage"


def test_a_part_nobody_has_counted_opens_no_buy_task():
    # A managed appliance's new part starts untracked (``stock`` is None), and an
    # untracked part is not low — so an integration adding a battery type cannot
    # open a Buy reminder for a shelf nobody has looked at.
    asset = _asset(
        device_id="dev1",
        parts=[_consumable(stock=None, reorder_at=2, create_buy_task=True)],
    )
    tasks, changed = _buy_reconcile({"a1": asset})
    assert tasks == {}
    assert changed is False


def test_an_open_buy_task_follows_a_part_rename():
    asset = _asset(parts=[_consumable(stock=0, reorder_at=1)])
    tasks, _ = _buy_reconcile({"a1": asset})
    before = _only(tasks)
    asset["parts"][0]["name"] = "Pleated filter"
    tasks2, changed = _buy_reconcile({"a1": asset}, tasks)
    assert changed is True
    after = _only(tasks2)
    assert after["name"] == "Buy Pleated filter"
    # Renamed in place: the same reminder, not a delete and a fresh one, and it
    # records the new name as its own.
    assert after["id"] == before["id"]
    assert after["source"]["buy"] == {
        **before["source"]["buy"],
        "generated_name": "Buy Pleated filter",
    }


def test_an_open_buy_task_follows_a_language_change():
    # The household switches Home Assistant to German: the English name was
    # generated, so it drifts to the German template on the next reconcile.
    asset = _asset(parts=[_consumable(stock=0, reorder_at=1)])
    tasks, _ = _buy_reconcile({"a1": asset})
    tasks2, changed = rc.reconcile_buy_tasks(
        {"a1": asset}, tasks, name_template="{part} kaufen", now=NOW
    )
    assert changed is True
    assert _only(tasks2)["name"] == "Filter kaufen"
    # …and back again, because "Filter kaufen" is generated too.
    tasks3, changed = _buy_reconcile({"a1": asset}, tasks2)
    assert changed is True
    assert _only(tasks3)["name"] == "Buy Filter"


def test_a_buy_task_name_the_user_typed_is_kept():
    asset = _asset(parts=[_consumable(stock=0, reorder_at=1)])
    tasks, _ = _buy_reconcile({"a1": asset})
    task = _only(tasks)
    task["name"] = "Nassfutter"
    asset["parts"][0]["name"] = "Wet food"
    tasks2, changed = _buy_reconcile({"a1": asset}, {task["id"]: task})
    assert changed is False
    assert _only(tasks2)["name"] == "Nassfutter"


def test_a_completed_buy_task_keeps_its_name():
    asset = _asset(parts=[_consumable(stock=0, reorder_at=1)])
    tasks, _ = _buy_reconcile({"a1": asset})
    task = _only(tasks)
    # Completing a one-off stamps it and clears its due date.
    task["last_completed"] = NOW.isoformat()
    task["next_due"] = None
    asset["parts"][0]["name"] = "Pleated filter"
    tasks2, changed = _buy_reconcile({"a1": asset}, {task["id"]: task})
    assert changed is False
    assert _only(tasks2)["name"] == "Buy Filter"


def test_b09_6_an_open_buy_task_follows_the_appliance_device_and_area():
    asset = _asset(
        device_id="devOld",
        area_id="areaOld",
        parts=[_consumable(stock=0, reorder_at=1)],
    )
    tasks, _ = _buy_reconcile({"a1": asset})
    before = _only(tasks)
    asset["device_id"] = "devNew"
    asset["area_id"] = "areaNew"
    tasks2, changed = _buy_reconcile({"a1": asset}, tasks)
    assert changed is True
    after = _only(tasks2)
    assert (after["device_id"], after["area_id"]) == ("devNew", "areaNew")
    # The same reminder, with its name and source as they were.
    assert after["id"] == before["id"]
    assert after["name"] == "Buy Filter"
    assert after["source"] == before["source"]


def test_b09_6_an_open_buy_task_follows_a_device_change_alone():
    asset = _asset(device_id="devOld", parts=[_consumable(stock=0, reorder_at=1)])
    tasks, _ = _buy_reconcile({"a1": asset})
    asset["device_id"] = None
    tasks2, changed = _buy_reconcile({"a1": asset}, tasks)
    assert changed is True
    assert _only(tasks2)["device_id"] is None
    assert _only(tasks2)["area_id"] is None


def test_b09_6_a_completed_buy_task_stays_on_its_device():
    asset = _asset(device_id="devOld", parts=[_consumable(stock=0, reorder_at=1)])
    tasks, _ = _buy_reconcile({"a1": asset})
    task = _only(tasks)
    task["last_completed"] = NOW.isoformat()
    task["next_due"] = None
    asset["device_id"] = "devNew"
    tasks2, changed = _buy_reconcile({"a1": asset}, {task["id"]: task})
    assert changed is False
    assert _only(tasks2)["device_id"] == "devOld"


def test_an_unchanged_buy_task_name_is_not_rewritten():
    # A generated name that already matches is not "drift": the pass reports no
    # change, so the store does not save for nothing.
    asset = _asset(parts=[_consumable(stock=0, reorder_at=1)])
    tasks, _ = _buy_reconcile({"a1": asset})
    tasks2, changed = _buy_reconcile({"a1": asset}, tasks)
    assert changed is False
    assert tasks2 == tasks


@pytest.mark.parametrize(
    "name",
    ["Buy Filter", "Filter kaufen", "Filter kopen", "Kup Filter", "购买 Filter"],
)
def test_a_generated_buy_name_is_recognized_in_any_language(name):
    assert rc.is_generated_buy_name(name) is True


@pytest.mark.parametrize(
    "name",
    [
        "Nassfutter",
        # Only the verb, with no part in it, is not a generated name.
        "Buy ",
        " kaufen",
        "",
        # The verb must sit where the template puts it.
        "Filter Buy",
        "kaufen Filter",
    ],
)
def test_a_typed_name_is_not_mistaken_for_a_generated_one(name):
    assert rc.is_generated_buy_name(name) is False


def test_renaming_one_buy_task_does_not_stop_the_next_part_getting_one():
    # The rename of an existing reminder must not end the walk over the parts: a
    # second part that just went low still gets its own reminder in the same pass.
    first = _consumable(pid="p1", name="Filter", stock=0, reorder_at=1)
    asset = _asset(parts=[first])
    tasks, _ = _buy_reconcile({"a1": asset})
    first["name"] = "Pleated filter"
    asset["parts"].append(_consumable(pid="p2", name="Gasket", stock=0, reorder_at=1))
    tasks2, changed = _buy_reconcile({"a1": asset}, tasks)
    assert changed is True
    assert sorted(t["name"] for t in tasks2.values()) == [
        "Buy Gasket",
        "Buy Pleated filter",
    ]


def test_a_typed_name_that_reads_like_a_generated_one_is_kept():
    # "Buy Sheba" has the shape of a generated name, but it is not the name the
    # reconciler gave this reminder, so it is the user's (#372 review).
    asset = _asset(parts=[_consumable(stock=0, reorder_at=1)])
    tasks, _ = _buy_reconcile({"a1": asset})
    task = _only(tasks)
    task["name"] = "Buy Sheba"
    tasks2, changed = _buy_reconcile({"a1": asset}, {task["id"]: task})
    assert changed is False
    assert _only(tasks2)["name"] == "Buy Sheba"


def test_a_reminder_from_an_older_version_is_judged_by_its_shape():
    # No record of the generated name: the shape decides, so an old generated name
    # still follows a part rename, and a typed name without the verb is kept.
    asset = _asset(parts=[_consumable(stock=0, reorder_at=1)])
    tasks, _ = _buy_reconcile({"a1": asset})
    task = _only(tasks)
    del task["source"]["buy"]["generated_name"]
    asset["parts"][0]["name"] = "Pleated filter"
    tasks2, changed = _buy_reconcile({"a1": asset}, {task["id"]: task})
    assert changed is True
    assert _only(tasks2)["name"] == "Buy Pleated filter"
    assert _only(tasks2)["source"]["buy"]["generated_name"] == "Buy Pleated filter"

    old = _only(_buy_reconcile({"a1": asset})[0])
    del old["source"]["buy"]["generated_name"]
    old["name"] = "Nassfutter"
    tasks3, changed = _buy_reconcile({"a1": asset}, {old["id"]: old})
    assert changed is False
    assert _only(tasks3)["name"] == "Nassfutter"


# ── an edited last_replaced moves the task (B09-3) ────────────────────────────
def _edited(before_part, after_part, *, aid="a1"):
    """The appliance before and after an edit of one wear part."""
    return _asset(aid, parts=[before_part]), _asset(aid, parts=[after_part])


def test_b09_3_setting_last_replaced_later_moves_the_task():
    """B09-3: a date set on an existing part re-anchors its floating task."""
    before, after = _edited(_wear_part(), _wear_part(last_replaced="2026-05-01"))
    tasks, _ = _reconcile({"a1": before})
    task = _only(tasks)
    assert task["last_completed"] is None

    moved = rc.reanchor_edited_parts(before, after, tasks, now=NOW)

    anchor = datetime.fromisoformat("2026-05-01").replace(tzinfo=TZ)
    assert list(moved) == [task["id"]]
    assert moved[task["id"]]["last_completed"] == anchor.isoformat()
    assert (
        moved[task["id"]]["next_due"]
        == r.compute_floating_next_due(anchor, 12, "months", now=NOW).isoformat()
    )
    assert task["last_completed"] is None, "the input task is not mutated"
    # The reconcile that follows the edit leaves the moved task alone.
    again, changed = _reconcile({"a1": after}, {**tasks, **moved})
    assert changed is False
    assert again[task["id"]]["last_completed"] == anchor.isoformat()


def test_b09_3_correcting_last_replaced_earlier_moves_an_uncompleted_task():
    before, after = _edited(
        _wear_part(last_replaced="2026-05-01"), _wear_part(last_replaced="2026-03-01")
    )
    tasks, _ = _reconcile({"a1": before})
    moved = rc.reanchor_edited_parts(before, after, tasks, now=NOW)
    anchor = datetime.fromisoformat("2026-03-01").replace(tzinfo=TZ)
    assert _only(moved)["last_completed"] == anchor.isoformat()


def test_b09_3_an_unchanged_date_moves_nothing():
    part = _wear_part(last_replaced="2026-05-01")
    before, after = _edited(part, dict(part))
    tasks, _ = _reconcile({"a1": before})
    # Even a task whose schedule differs from the part is left alone: only an edit
    # of the date moves it.
    tid = _only(tasks)["id"]
    tasks[tid] = {**tasks[tid], "last_completed": None}
    assert rc.reanchor_edited_parts(before, after, tasks, now=NOW) == {}


def test_b09_3_a_cleared_date_moves_nothing():
    before, after = _edited(_wear_part(last_replaced="2026-05-01"), _wear_part())
    tasks, _ = _reconcile({"a1": before})
    assert rc.reanchor_edited_parts(before, after, tasks, now=NOW) == {}


def test_b09_3_a_task_already_on_the_new_date_is_not_reported():
    before, after = _edited(_wear_part(), _wear_part(last_replaced="2026-05-01"))
    tasks, _ = _reconcile({"a1": after})
    assert rc.reanchor_edited_parts(before, after, tasks, now=NOW) == {}


def test_b09_3_a_recorded_completion_on_the_new_date_keeps_the_schedule():
    before, after = _edited(_wear_part(), _wear_part(last_replaced="2026-05-01"))
    tasks, _ = _reconcile({"a1": before})
    tid = _only(tasks)["id"]
    # Exactly at local midnight of the new date: a completion stamps the part with
    # its own local date, so this is the case an undo must not snap back to.
    done = r.apply_completion(
        dict(tasks[tid]), datetime(2026, 5, 1, tzinfo=TZ), now=NOW
    )
    # The completion alone blocks the move, whatever last_completed says.
    tasks[tid] = {**done, "last_completed": None}
    assert rc.reanchor_edited_parts(before, after, tasks, now=NOW) == {}


def test_b09_3_a_naive_completion_stamp_is_read_in_the_home_timezone():
    before, after = _edited(_wear_part(), _wear_part(last_replaced="2026-05-01"))
    tasks, _ = _reconcile({"a1": before})
    tid = _only(tasks)["id"]
    # Local midnight of the new date, stored without an offset.
    tasks[tid] = {**tasks[tid], "completions": [{"ts": "2026-05-01T00:00:00"}]}
    assert rc.reanchor_edited_parts(before, after, tasks, now=NOW) == {}


def test_b09_3_skipped_tasks_and_parts_before_the_edited_one_do_not_stop_it():
    """Every skip moves on to the next task or part; none ends the search."""
    new_part = _wear_part(pid="p0", name="Belt", last_replaced="2026-05-01")
    same = _wear_part(pid="p2", name="Filter", last_replaced="2026-01-01")
    before = _asset(parts=[same, _wear_part()])
    after = _asset(parts=[new_part, same, _wear_part(last_replaced="2026-05-01")])
    reconciled, _ = _reconcile({"a1": before})
    target = next(
        t for t in reconciled.values() if t["source"]["part"]["part_id"] == "p1"
    )
    link = target["source"]["part"]
    distractors = {
        "plain": {**target, "id": "plain", "source": None},
        "manual": {
            **target,
            "id": "manual",
            "source": {"part": {**link, "manual": True}},
        },
        # A hand link after the load (#493): it names the part in ``parts``.
        "linked": {
            **target,
            "id": "linked",
            "source": {"parts": [{"asset_id": link["asset_id"], "part_id": "p1"}]},
        },
        "elsewhere": {
            **target,
            "id": "elsewhere",
            "source": {"part": {**link, "asset_id": "a2"}},
        },
        "other_part": {
            **target,
            "id": "other_part",
            "source": {"part": {**link, "part_id": "p2"}},
        },
        "triggered": {**target, "id": "triggered", "recurrence_type": "triggered"},
        "use": {**target, "id": "use", "source": {"part": {**link, "role": "use"}}},
        "done": {
            **target,
            "id": "done",
            "completions": [{"ts": datetime(2026, 5, 2, tzinfo=TZ).isoformat()}],
        },
        "anchored": {
            **target,
            "id": "anchored",
            "last_completed": datetime(2026, 5, 1, tzinfo=TZ).isoformat(),
        },
    }
    tasks = {**distractors, target["id"]: target}
    moved = rc.reanchor_edited_parts(before, after, tasks, now=NOW)
    assert list(moved) == [target["id"]]


def test_b09_3_an_earlier_recorded_completion_does_not_block_the_move():
    before, after = _edited(_wear_part(), _wear_part(last_replaced="2026-05-01"))
    tasks, _ = _reconcile({"a1": before})
    tid = _only(tasks)["id"]
    tasks[tid] = r.apply_completion(
        dict(tasks[tid]), datetime(2026, 4, 30, 23, tzinfo=TZ), now=NOW
    )
    moved = rc.reanchor_edited_parts(before, after, tasks, now=NOW)
    anchor = datetime.fromisoformat("2026-05-01").replace(tzinfo=TZ)
    assert moved[tid]["last_completed"] == anchor.isoformat()


def test_b09_3_only_the_edited_parts_own_replace_task_moves():
    other = _wear_part(pid="p2", name="Filter")
    before = _asset(parts=[_wear_part(), other])
    after = _asset(parts=[_wear_part(last_replaced="2026-05-01"), other])
    tasks, _ = _reconcile({"a1": before})
    # A hand link to the same part (old and new shape), a task of another appliance
    # with the same part id, and a plain task all stay as they are.
    tasks["manual"] = {
        "id": "manual",
        "recurrence_type": "floating",
        "last_completed": None,
        "source": {"part": {"asset_id": "a1", "part_id": "p1", "manual": True}},
    }
    tasks["linked"] = {
        "id": "linked",
        "recurrence_type": "floating",
        "last_completed": None,
        "source": {"parts": [{"asset_id": "a1", "part_id": "p1"}]},
    }
    tasks["elsewhere"] = {
        "id": "elsewhere",
        "recurrence_type": "floating",
        "last_completed": None,
        "source": {"part": {"asset_id": "a2", "part_id": "p1"}},
    }
    tasks["plain"] = {"id": "plain", "recurrence_type": "floating", "source": None}
    moved = rc.reanchor_edited_parts(before, after, tasks, now=NOW)
    assert len(moved) == 1
    assert _only(moved)["source"]["part"] == {"asset_id": "a1", "part_id": "p1"}


def test_b09_3_a_new_part_is_left_to_the_reconcile():
    before = _asset(parts=[])
    after = _asset(parts=[_wear_part(last_replaced="2026-05-01")])
    tasks, _ = _reconcile({"a1": after})
    tid = _only(tasks)["id"]
    tasks[tid] = {**tasks[tid], "last_completed": None}
    assert rc.reanchor_edited_parts(before, after, tasks, now=NOW) == {}


def test_b09_3_a_counted_parts_tasks_do_not_move():
    counted = {"replace_unit": "uses", "replace_interval": 25}
    before, after = _edited(
        _wear_part(**counted), _wear_part(last_replaced="2026-05-01", **counted)
    )
    tasks, _ = _reconcile({"a1": before})
    assert len(tasks) == 2
    assert rc.reanchor_edited_parts(before, after, tasks, now=NOW) == {}


def test_b09_3_a_use_role_task_does_not_move():
    """A floating task that names the use role is not the replacement half."""
    before, after = _edited(_wear_part(), _wear_part(last_replaced="2026-05-01"))
    tasks, _ = _reconcile({"a1": before})
    tid = _only(tasks)["id"]
    use_link = {"asset_id": "a1", "part_id": "p1", "role": "use"}
    tasks[tid] = {**tasks[tid], "source": {"part": use_link}}
    assert rc.reanchor_edited_parts(before, after, tasks, now=NOW) == {}


# ── a counted part switched back to time (B09-3) ─────────────────────────────
_COUNTED = {"replace_unit": "uses", "replace_interval": 25}


def _replace_task(tasks):
    return next(t for t in tasks.values() if rc.part_role(t) == "replace")


def _switched_to_months(last_replaced, *, last_completed=None):
    """Reconcile a counted part, then the same part measured in months."""
    counted = _wear_part(last_replaced=last_replaced, **_COUNTED)
    tasks, _ = _reconcile({"a1": _asset(parts=[counted])})
    replace = _replace_task(tasks)
    assert replace["recurrence_type"] == "triggered"
    if last_completed is not None:
        tasks[replace["id"]] = {**replace, "last_completed": last_completed}
    timed = _wear_part(last_replaced=last_replaced, interval=6)
    new_tasks, changed = _reconcile({"a1": _asset(parts=[timed])}, tasks)
    assert changed is True
    return _replace_task(new_tasks)


def test_b09_3_switching_a_counted_part_to_months_starts_from_last_replaced():
    """B09-3: the time cycle starts from the part's date, not from now."""
    task = _switched_to_months("2026-05-01")
    anchor = datetime(2026, 5, 1, tzinfo=TZ)
    assert task["recurrence_type"] == "floating"
    assert task["last_completed"] == anchor.isoformat()
    assert task["next_due"] == datetime(2026, 11, 1, tzinfo=TZ).isoformat()


def test_b09_3_switching_to_months_keeps_a_later_completion():
    later = datetime(2026, 5, 20, 9, tzinfo=TZ).isoformat()
    task = _switched_to_months("2026-05-01", last_completed=later)
    assert task["last_completed"] == later
    assert task["next_due"] == datetime(2026, 11, 20, 9, tzinfo=TZ).isoformat()


def test_b09_3_switching_to_months_moves_past_an_earlier_completion():
    earlier = datetime(2026, 4, 30, 23, tzinfo=TZ).isoformat()
    task = _switched_to_months("2026-05-01", last_completed=earlier)
    assert task["last_completed"] == datetime(2026, 5, 1, tzinfo=TZ).isoformat()


def test_b09_3_switching_to_months_with_no_date_stays_due_now():
    task = _switched_to_months(None)
    assert task["last_completed"] is None
    assert task["next_due"] == NOW.isoformat()


def test_b09_3_an_existing_floating_task_is_not_moved_by_the_reconcile():
    """Only the conversion re-anchors. An edit goes through reanchor_edited_parts."""
    tasks, _ = _reconcile({"a1": _asset(parts=[_wear_part()])})
    dated = _asset(parts=[_wear_part(last_replaced="2026-05-01")])
    again, changed = _reconcile({"a1": dated}, tasks)
    assert changed is False
    assert _only(again)["last_completed"] is None


# ── a last_replaced outside the date window ──────────────────────────────────
@pytest.mark.parametrize("last_replaced", ["0001-01-01", "1899-12-31", "9999-12-31"])
def test_a_last_replaced_outside_the_window_reads_as_no_replacement(last_replaced):
    # In a zone east of UTC, year 1 overflows when the engine converts it.
    east = datetime(2026, 6, 13, 10, tzinfo=timezone(timedelta(hours=14)))
    asset = _asset(parts=[_wear_part(interval=6, last_replaced=last_replaced)])
    tasks, _ = rc.reconcile_part_tasks({"a1": asset}, {}, now=east)
    (task,) = tasks.values()
    assert task["last_completed"] is None
    assert task["next_due"] == east.isoformat()


def test_qualify_iso_keeps_a_date_inside_the_window():
    assert rc.qualify_iso("1900-01-01", UTC) == "1900-01-01T00:00:00+00:00"
    assert rc.qualify_iso("2199-12-31", UTC) == "2199-12-31T00:00:00+00:00"


# ── the events and the absence of the device that names an appliance ──────────
@pytest.mark.parametrize(
    ("event", "expected"),
    [
        ({"action": "update", "changes": {"name": "Old"}}, True),
        ({"action": "update", "changes": {"name_by_user": None}}, True),
        ({"action": "update", "changes": {"sw_version": "1"}}, False),
        ({"action": "update", "changes": None}, False),
        ({"action": "update"}, False),
        ({"action": "create"}, True),
        ({"action": "remove"}, False),
        ({"action": "remove", "changes": {"name": "Old"}}, False),
    ],
)
def test_device_event_names_tasks(event, expected):
    assert rc.device_event_names_tasks({"device_id": "d1", **event}, {"d1"}) is expected
    assert rc.device_event_names_tasks({"device_id": "d2", **event}, {"d1"}) is False


def _named_by_device(names, part=None, tasks=None, asset=None, **kw):
    fields = {"name": "", "device_id": "d1", "device_name": "Boiler", **(asset or {})}
    asset = _asset(parts=[part or _wear_part()], **fields)
    return _only(
        rc.reconcile_part_tasks(
            {"a1": asset}, tasks or {}, device_names=names, now=NOW, **kw
        )[0]
    )


@pytest.mark.parametrize(
    ("part", "asset", "kw", "expected"),
    [
        ({}, {}, {}, "Replace Anode (Boiler)"),
        # What a user changes while the device is missing.
        ({"name": "Filter"}, {}, {}, "Replace Filter (Boiler)"),
        ({"name": "Anode"}, {"name": "Heater"}, {}, "Replace Anode (Heater)"),
        ({}, {}, {"name_template": "Wymień {part} ({asset})"}, "Wymień Anode (Boiler)"),
        # No name was ever stored, or the appliance has no device.
        ({}, {"device_name": None}, {}, "Replace Anode (Appliance)"),
        ({}, {"device_id": None}, {}, "Replace Anode (Appliance)"),
    ],
)
def test_a_missing_device_gives_its_last_name(part, asset, kw, expected):
    assert _named_by_device({}, _wear_part(**part), None, asset, **kw)["name"] == (
        expected
    )


def test_a_device_with_no_name_is_not_missing():
    assert _named_by_device({"d1": ""})["name"] == "Replace Anode (Appliance)"


def test_device_names_to_store():
    assets = {
        "new": {"name": "", "device_id": "d1"},
        "old": {"name": "", "device_id": "d1", "device_name": "Old"},
        "same": {"name": "", "device_id": "d1", "device_name": "Boiler"},
        "nameless": {"name": "", "device_id": "d2", "device_name": "Old"},
        "named": {"name": "Heater", "device_id": "d1", "device_name": "Old"},
        "missing": {"name": "", "device_id": "gone", "device_name": "Old"},
        "virtual": {"name": "", "device_id": None},
    }
    names = {"d1": "Boiler", "d2": ""}
    assert rc.device_names_to_store(assets, names) == {
        "new": "Boiler",
        "old": "Boiler",
        "nameless": "",
    }


@pytest.mark.parametrize(
    ("role", "over", "asset", "expected"),
    [
        ("replace", {}, {}, True),
        ("use", {}, {}, True),
        ("use", {"use_task_name": "Wear jacket (Boiler)"}, {}, False),
        ("replace", {"use_task_name": "Wear jacket (Boiler)"}, {}, True),
        ("replace", {}, {"name": "Heater"}, False),
    ],
)
def test_is_named_by_device(role, over, asset, expected):
    parts = [
        _wear_part("other", use_task_name="Other"),
        _wear_part(unit="uses", **over),
    ]
    asset = _asset(**{"name": "", "device_id": "d1", "parts": parts[1:], **asset})
    tasks, _ = rc.reconcile_part_tasks({"a1": asset}, {}, now=NOW)
    [task] = [t for t in tasks.values() if rc.part_role(t) == role]
    asset["parts"] = parts
    assert rc.is_named_by_device(task, {"a1": asset}) is expected
    assert rc.is_named_by_device(task, {}) is False
    linked = {**task, "source": {"part": {**task["source"]["part"], "manual": True}}}
    assert rc.is_named_by_device(linked, {"a1": asset}) is False
    assert rc.is_named_by_device({"id": "mine", "source": {}}, {"a1": asset}) is False


def test_old_made_task_names_leaves_other_tasks_out():
    asset = _asset(name="", device_id="d1", parts=[_wear_part()])
    made, _ = rc.reconcile_part_tasks(
        {"a1": asset}, {}, device_names={"d1": "Boiler"}, now=NOW
    )
    mine = {"id": "mine", "name": "Mine", "source": {}}
    linked = {
        "id": "linked",
        "name": "Linked",
        "source": {"part": {"asset_id": "a1", "part_id": "p1", "manual": True}},
    }
    tasks = {**made, "mine": mine, "linked": linked}
    old = rc.old_made_task_names({"a1": asset}, tasks, now=NOW)
    assert old == {_only(made)["id"]: {"name": "Replace Anode (Appliance)"}}
    # A part with no task yet makes none here.
    assert rc.old_made_task_names({"a1": asset}, {}, now=NOW) == {}
