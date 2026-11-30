"""Integration tests for assets (virtual devices + asset metadata).

Run against the real Home Assistant Docker container. Verifies that a seeded
virtual asset provisions a registry device with metadata date sensors, that a task
can attach to that virtual device (its per-task entities merge onto the same page),
and that the asset CRUD services round-trip.
"""

from datetime import UTC, datetime, timedelta

import pytest
import requests
from conftest import call_service, list_states


def _find_state(ha, predicate):
    return [s for s in list_states(ha) if predicate(s)]


def test_seeded_virtual_asset_has_warranty_date_sensor(ha):
    # The seeded "Garage water heater" has a tracked "Warranty expiry" date metadata
    # entry, which is surfaced as a date sensor on its (virtual) device page.
    warranty = _find_state(
        ha,
        lambda s: s["entity_id"].startswith("sensor.") and "warranty" in s["entity_id"],
    )
    assert warranty, "expected a warranty-expiry date sensor for the virtual asset"
    assert any(s["state"] == "2032-05-01" for s in warranty)


def test_seeded_virtual_asset_has_purchase_and_install_sensors(ha):
    # The seed tracks "Purchase date" and "Install date" metadata entries (so each is
    # a date sensor); the entity_id derives from the device name + the entry label.
    ids = [s["entity_id"] for s in list_states(ha)]
    assert any("purchase_date" in eid for eid in ids)
    assert any("install_date" in eid for eid in ids)
    # No manufacture-date entry was seeded, so there's no sensor for it.
    assert not any("manufacture_date" in eid for eid in ids)


def test_list_assets_service_returns_response(ha):
    resp = call_service(ha, "home_keeper", "list_assets", {}, return_response=True)
    payload = resp.get("service_response", resp)
    assert "assets" in payload
    names = [a.get("name") for a in payload["assets"]]
    assert "Garage water heater" in names
    # The seeded virtual asset should have been provisioned a real device id.
    seeded = next(a for a in payload["assets"] if a["name"] == "Garage water heater")
    assert seeded["device_id"], "virtual asset should have a provisioned device_id"


def test_add_asset_then_attach_task_creates_device_entities(ha):
    # 1. Provision a fresh virtual appliance.
    call_service(
        ha,
        "home_keeper",
        "add_asset",
        {"name": "Test dehumidifier", "manufacturer": "Frigidaire"},
    )

    def _find_new_asset():
        resp = call_service(ha, "home_keeper", "list_assets", {}, return_response=True)
        payload = resp.get("service_response", resp)
        for a in payload["assets"]:
            if a["name"] == "Test dehumidifier" and a.get("device_id"):
                return a
        return None

    # Poll until the asset is listed with a provisioned device id.
    asset = None
    import time

    for _ in range(20):
        asset = _find_new_asset()
        if asset:
            break
        time.sleep(1)
    assert asset, "added asset was not provisioned with a device id"

    # 2. Attach a task to the virtual device; its per-task button must appear on
    #    that device page.
    call_service(
        ha,
        "home_keeper",
        "add_task",
        {
            "name": "Empty dehumidifier tank",
            "recurrence_type": "floating",
            "interval": 2,
            "unit": "days",
            "device_id": asset["device_id"],
        },
    )

    def _has_mark_done():
        return any(
            "mark_done" in s["entity_id"] and "dehumidifier" in s["entity_id"]
            for s in list_states(ha)
        )

    for _ in range(20):
        if _has_mark_done():
            break
        time.sleep(1)
    assert _has_mark_done(), "task attached to a virtual device got no device entities"


def test_existing_device_asset_persists_identifier_snapshot(ha):
    # Provision a virtual appliance (a real registry device), then attach an
    # "existing"-kind metadata asset to that device. Reconciliation must persist the
    # device's identifiers snapshot onto the asset (the bug fix) so cross-restart
    # recovery can work — verify it shows up in list_assets.
    import time

    call_service(ha, "home_keeper", "add_asset", {"name": "Snapshot host device"})

    def _device_id_for(name):
        resp = call_service(ha, "home_keeper", "list_assets", {}, return_response=True)
        payload = resp.get("service_response", resp)
        for a in payload["assets"]:
            if a["name"] == name and a.get("device_id"):
                return a["device_id"]
        return None

    device_id = None
    for _ in range(20):
        device_id = _device_id_for("Snapshot host device")
        if device_id:
            break
        time.sleep(1)
    assert device_id, "virtual host device was not provisioned"

    call_service(
        ha,
        "home_keeper",
        "add_asset",
        {
            "kind": "existing",
            "device_id": device_id,
            "metadata": [
                {"type": "text", "label": "Warranty provider", "value": "ACME"}
            ],
        },
    )

    def _existing_asset():
        resp = call_service(ha, "home_keeper", "list_assets", {}, return_response=True)
        payload = resp.get("service_response", resp)
        for a in payload["assets"]:
            if a.get("kind") == "existing" and a.get("device_id") == device_id:
                return a
        return None

    asset = None
    for _ in range(20):
        asset = _existing_asset()
        if asset and asset.get("identifiers"):
            break
        time.sleep(1)
    assert asset, "existing-device asset not found"
    # The snapshot was refreshed from the live device AND persisted.
    assert asset["identifiers"], "device identifiers snapshot was not persisted"


def test_add_asset_rejects_bad_document_url(ha):
    # Backend validation surfaces a service error for a non-http(s) document link.
    from conftest import HA_URL

    r = ha.post(
        f"{HA_URL}/api/services/home_keeper/add_asset",
        json={
            "name": "Bad url asset",
            "documents": [{"kind": "link", "url": "javascript:alert(1)"}],
        },
    )
    assert r.status_code >= 400, (
        "expected validation error for a malicious document url"
    )


def test_wear_part_creates_maintenance_task_with_device_entities(ha):
    # The seeded water heater's anode rod is a wear item (replace every 12 months),
    # so a derived task exists and lands a mark-done button on the appliance device.
    resp = call_service(ha, "home_keeper", "list_tasks", {}, return_response=True)
    tasks = resp.get("service_response", resp)["tasks"]
    anode_tasks = [t for t in tasks if "Anode rod" in t.get("name", "")]
    assert anode_tasks, "expected a derived task for the wear part"
    assert anode_tasks[0].get("source", {}).get("part"), "task should carry part source"
    # Its per-task entities appear; the button merges onto the appliance device, so
    # its entity_id derives from the device name ("Garage water heater").
    mark_done = [
        s["entity_id"] for s in list_states(ha) if "mark_done" in s["entity_id"]
    ]
    assert any("garage_water_heater" in eid for eid in mark_done), mark_done


def _all_tasks(ha):
    resp = call_service(ha, "home_keeper", "list_tasks", {}, return_response=True)
    return resp.get("service_response", resp)["tasks"]


def _anode_task(ha):
    return next(t for t in _all_tasks(ha) if "Anode rod" in t.get("name", ""))


def test_cannot_delete_derived_part_task(ha):
    # A wear-part task is owned by its part; deleting it directly must be rejected
    # (otherwise the next reconcile would just recreate it as a "zombie").
    from conftest import HA_URL

    anode = _anode_task(ha)
    r = ha.post(
        f"{HA_URL}/api/services/home_keeper/delete_task", json={"task_id": anode["id"]}
    )
    assert r.status_code >= 400, (
        f"deleting a derived task should be rejected, got {r.status_code}"
    )
    resp = call_service(ha, "home_keeper", "list_tasks", {}, return_response=True)
    assert any(
        t["id"] == anode["id"] for t in resp.get("service_response", resp)["tasks"]
    ), "the derived task must still exist after a rejected delete"


def test_completing_derived_part_task_survives_reconcile(ha):
    # Regression: a reconcile must not re-anchor a completed derived task back to the
    # part's last_replaced (which would wipe out the completion).
    import time

    anode = _anode_task(ha)
    asset_id = anode["source"]["part"]["asset_id"]
    call_service(ha, "home_keeper", "complete_task", {"task_id": anode["id"]})
    after_complete = next(t for t in _all_tasks(ha) if t["id"] == anode["id"])
    lc, nd = after_complete["last_completed"], after_complete["next_due"]
    assert lc, "completion should set last_completed"
    # Editing the asset triggers a reconcile of its part tasks.
    call_service(
        ha,
        "home_keeper",
        "update_asset",
        {"asset_id": asset_id, "manufacturer": "poke"},
    )
    time.sleep(1)
    after_reconcile = next(t for t in _all_tasks(ha) if t["id"] == anode["id"])
    assert after_reconcile["last_completed"] == lc, (
        "reconcile must not revert the completion"
    )
    assert after_reconcile["next_due"] == nd


def _part_tasks_for(ha, asset_id):
    """Tasks derived from a specific asset's parts (robust to shared-state runs)."""
    resp = call_service(ha, "home_keeper", "list_tasks", {}, return_response=True)
    return [
        t
        for t in resp.get("service_response", resp)["tasks"]
        if (t.get("source") or {}).get("part", {}).get("asset_id") == asset_id
    ]


def _newest_asset_named(ha, name):
    resp = call_service(ha, "home_keeper", "list_assets", {}, return_response=True)
    matches = [
        a for a in resp.get("service_response", resp)["assets"] if a["name"] == name
    ]
    return matches[-1] if matches else None


def test_removing_wear_part_deletes_its_derived_task(ha):
    # Add an appliance with a wear part (creates a derived task), then update the
    # appliance with an empty parts list — the derived task must be removed (no
    # orphaning). update flows through async_apply_asset_change -> reconcile_part_tasks.
    import time
    import uuid

    name = f"Test HVAC {uuid.uuid4().hex[:8]}"
    call_service(
        ha,
        "home_keeper",
        "add_asset",
        {
            "name": name,
            "parts": [
                {
                    "name": "Belt",
                    "type": "wear",
                    "replace_interval": 6,
                    "replace_unit": "months",
                }
            ],
        },
    )
    asset = None
    for _ in range(20):
        asset = _newest_asset_named(ha, name)
        if asset and _part_tasks_for(ha, asset["id"]):
            break
        time.sleep(1)
    assert asset and _part_tasks_for(ha, asset["id"]), (
        "wear part should have created a task"
    )

    call_service(
        ha, "home_keeper", "update_asset", {"asset_id": asset["id"], "parts": []}
    )

    for _ in range(20):
        if not _part_tasks_for(ha, asset["id"]):
            break
        time.sleep(1)
    assert not _part_tasks_for(ha, asset["id"]), (
        "derived task should be removed with its part"
    )
    call_service(ha, "home_keeper", "delete_asset", {"asset_id": asset["id"]})


def test_wear_part_next_due_does_not_drift_on_asset_edit(ha):
    # Regression: a wear part with no last_replaced must keep a stable next_due when
    # the asset is edited. Reconciliation must not re-pass interval/unit and re-anchor
    # the floating clock to "now" on every edit.
    import time
    import uuid

    name = f"Drift probe {uuid.uuid4().hex[:8]}"
    call_service(
        ha,
        "home_keeper",
        "add_asset",
        {
            "name": name,
            "parts": [
                {
                    "name": "Filter",
                    "type": "wear",
                    "replace_interval": 3,
                    "replace_unit": "months",
                }
            ],
        },
    )
    asset = None
    for _ in range(20):
        asset = _newest_asset_named(ha, name)
        if asset and _part_tasks_for(ha, asset["id"]):
            break
        time.sleep(1)
    assert asset and _part_tasks_for(ha, asset["id"]), (
        "wear part should have created a task"
    )
    due_before = _part_tasks_for(ha, asset["id"])[0]["next_due"]

    call_service(
        ha,
        "home_keeper",
        "update_asset",
        {"asset_id": asset["id"], "name": name + " v2"},
    )

    due_after = _part_tasks_for(ha, asset["id"])[0]["next_due"]
    call_service(ha, "home_keeper", "delete_asset", {"asset_id": asset["id"]})
    assert due_after == due_before, f"next_due drifted: {due_before} -> {due_after}"


def test_back_dated_part_completion_stamps_the_local_date(ha):
    """Regression (#250): last_replaced took the date in the completion's own offset.

    Same root cause as the to-do due date, one layer deeper. A completion back-dated
    through the panel's date picker arrives on a UTC offset, and the store's part stamp
    used to call ``.date()`` on it directly. The container runs on America/New_York, so
    02:00 UTC belongs to the previous local day — and because ``reconcile`` re-anchors
    the part's recurrence to ``last_replaced``, a one-day shift here moves the whole
    wear cycle, not just a label.
    """
    import time
    import uuid

    # Yesterday in UTC, at 02:00 — 21:00 or 22:00 the day before in New York, which
    # side of a DST change it lands on. Always in the past, so it stays valid whenever
    # the suite runs (a future last_replaced is rejected on the asset-edit path).
    utc_day = (datetime.now(UTC) - timedelta(days=1)).date()
    completed_at = f"{utc_day.isoformat()}T02:00:00+00:00"
    expected_local = (utc_day - timedelta(days=1)).isoformat()

    name = f"Timezone part probe {uuid.uuid4().hex[:8]}"
    call_service(
        ha,
        "home_keeper",
        "add_asset",
        {
            "name": name,
            "parts": [
                {
                    "name": "Gasket",
                    "type": "wear",
                    "replace_interval": 12,
                    "replace_unit": "months",
                }
            ],
        },
    )
    asset = None
    for _ in range(20):
        asset = _newest_asset_named(ha, name)
        if asset and _part_tasks_for(ha, asset["id"]):
            break
        time.sleep(1)
    assert asset and _part_tasks_for(ha, asset["id"]), (
        "wear part should have created a task"
    )
    try:
        task = _part_tasks_for(ha, asset["id"])[0]
        call_service(
            ha,
            "home_keeper",
            "complete_task",
            {"task_id": task["id"], "completed_at": completed_at},
        )
        refreshed = _newest_asset_named(ha, name)
        part = next(p for p in refreshed["parts"] if p["name"] == "Gasket")
        assert part["last_replaced"] == expected_local, (
            f"completed at {completed_at}; last_replaced must be the local date"
        )
    finally:
        call_service(ha, "home_keeper", "delete_asset", {"asset_id": asset["id"]})


def test_subdevice_has_warranty_independent_and_parent_seeded(ha):
    # Both the shades parent and the radio-shade subdevice are provisioned virtual
    # devices; list_assets reflects the parent link.
    resp = call_service(ha, "home_keeper", "list_assets", {}, return_response=True)
    assets = resp.get("service_response", resp)["assets"]
    radio = next(a for a in assets if a["name"] == "Radio shade controller")
    shades = next(a for a in assets if a["name"] == "Living room shades")
    assert radio["parent_asset_id"] == shades["id"]
    assert radio["device_id"] and shades["device_id"]


def test_related_device_can_be_attached(ha):
    # Create a virtual appliance, then relate it to an existing device id and confirm
    # the relationship round-trips (panel-only association for foreign devices).
    call_service(
        ha,
        "home_keeper",
        "add_asset",
        {"name": "Living room piano", "icon": "mdi:piano"},
    )
    resp = call_service(ha, "home_keeper", "list_assets", {}, return_response=True)
    assets = resp.get("service_response", resp)["assets"]
    piano = next(a for a in assets if a["name"] == "Living room piano")
    # Relate it to the seeded water heater's (virtual) device as a foreign device.
    wh = next(a for a in assets if a["name"] == "Garage water heater")
    call_service(
        ha,
        "home_keeper",
        "update_asset",
        {"asset_id": piano["id"], "related_device_ids": [wh["device_id"]]},
    )
    resp = call_service(ha, "home_keeper", "list_assets", {}, return_response=True)
    assets = resp.get("service_response", resp)["assets"]
    piano = next(a for a in assets if a["id"] == piano["id"])
    assert piano["related_device_ids"] == [wh["device_id"]]


def test_add_asset_rejects_unknown_area(ha):
    from conftest import HA_URL

    r = ha.post(
        f"{HA_URL}/api/services/home_keeper/add_asset",
        json={"name": "Bad area asset", "area_id": "no_such_area_xyz"},
    )
    assert r.status_code >= 400, "expected rejection of an unknown area_id"


def test_delete_asset_removes_it_from_listing(ha):
    call_service(ha, "home_keeper", "add_asset", {"name": "Temp asset to delete"})
    resp = call_service(ha, "home_keeper", "list_assets", {}, return_response=True)
    payload = resp.get("service_response", resp)
    target = next(a for a in payload["assets"] if a["name"] == "Temp asset to delete")

    call_service(ha, "home_keeper", "delete_asset", {"asset_id": target["id"]})

    resp = call_service(ha, "home_keeper", "list_assets", {}, return_response=True)
    payload = resp.get("service_response", resp)
    assert all(a["id"] != target["id"] for a in payload["assets"])


def test_archive_asset_hides_data_without_deleting_it(ha):
    # Archiving is reversible and non-destructive: the record (and its provisioned
    # device) stay put, only ``archived_at`` gets stamped.
    call_service(ha, "home_keeper", "add_asset", {"name": "Temp asset to archive"})
    asset = next(a for a in _assets(ha) if a["name"] == "Temp asset to archive")
    assert not asset.get("archived_at")
    device_id = asset["device_id"]

    call_service(ha, "home_keeper", "archive_asset", {"asset_id": asset["id"]})

    archived = next(a for a in _assets(ha) if a["id"] == asset["id"])
    assert archived["archived_at"]
    # Still the same record, still provisioned on the same device — not deleted.
    assert archived["device_id"] == device_id


def test_restore_asset_undoes_archive(ha):
    call_service(ha, "home_keeper", "add_asset", {"name": "Temp asset to restore"})
    asset = next(a for a in _assets(ha) if a["name"] == "Temp asset to restore")
    call_service(ha, "home_keeper", "archive_asset", {"asset_id": asset["id"]})
    assert next(a for a in _assets(ha) if a["id"] == asset["id"])["archived_at"]

    call_service(ha, "home_keeper", "restore_asset", {"asset_id": asset["id"]})

    restored = next(a for a in _assets(ha) if a["id"] == asset["id"])
    assert not restored.get("archived_at")


def test_archive_asset_rejects_unknown_id(ha):
    from conftest import HA_URL

    r = ha.post(
        f"{HA_URL}/api/services/home_keeper/archive_asset",
        json={"asset_id": "does-not-exist"},
    )
    assert r.status_code >= 400


def _assets(ha):
    resp = call_service(ha, "home_keeper", "list_assets", {}, return_response=True)
    return resp.get("service_response", resp)["assets"]


def _tasks(ha):
    resp = call_service(ha, "home_keeper", "list_tasks", {}, return_response=True)
    return resp.get("service_response", resp)["tasks"]


def test_deleting_a_task_assigned_to_an_appliance_archives_its_history(ha):
    # Reference-counting retention: a task attached to an appliance keeps its
    # completion history on that appliance after the task itself is deleted.
    call_service(ha, "home_keeper", "add_asset", {"name": "Archive test heater"})
    asset = next(a for a in _assets(ha) if a["name"] == "Archive test heater")
    assert asset["device_id"], "virtual asset should be provisioned a device"

    add = call_service(
        ha,
        "home_keeper",
        "add_task",
        {
            "name": "Archive test flush",
            "recurrence_type": "floating",
            "interval": 6,
            "unit": "months",
            "device_id": asset["device_id"],
        },
        return_response=True,
    )
    task_id = add.get("service_response", add)["task_id"]

    call_service(ha, "home_keeper", "complete_task", {"task_id": task_id})
    call_service(ha, "home_keeper", "delete_task", {"task_id": task_id})

    # The task is gone...
    assert all(t["id"] != task_id for t in _tasks(ha))
    # ...but its history is preserved on the appliance.
    asset = next(a for a in _assets(ha) if a["name"] == "Archive test heater")
    history = asset.get("task_history", [])
    entry = next((h for h in history if h["task_id"] == task_id), None)
    assert entry is not None, (
        "deleted task's history should be archived on the appliance"
    )
    assert entry["task_name"] == "Archive test flush"
    assert len(entry["completions"]) == 1

    call_service(ha, "home_keeper", "delete_asset", {"asset_id": asset["id"]})


def test_deleting_a_standalone_task_does_not_archive(ha):
    # A task with no appliance association just disappears — nothing to retain.
    add = call_service(
        ha,
        "home_keeper",
        "add_task",
        {
            "name": "Standalone no-archive",
            "recurrence_type": "floating",
            "interval": 1,
            "unit": "weeks",
        },
        return_response=True,
    )
    task_id = add.get("service_response", add)["task_id"]
    call_service(ha, "home_keeper", "complete_task", {"task_id": task_id})
    call_service(ha, "home_keeper", "delete_task", {"task_id": task_id})

    for asset in _assets(ha):
        assert all(h["task_id"] != task_id for h in asset.get("task_history", [])), (
            "a standalone task's history must not be archived anywhere"
        )


def _water_heater(ha):
    return next(a for a in _assets(ha) if a["name"] == "Garage water heater")


def test_export_appliance_report_service_returns_report_and_csv(ha):
    # The appliance report rolls the appliance metadata up for an insurance record.
    resp = call_service(
        ha, "home_keeper", "export_appliance_report", {}, return_response=True
    )
    payload = resp.get("service_response", resp)
    report = payload["report"]
    assert "assets" in report and "totals" in report
    wh = next(r for r in report["assets"] if r["name"] == "Garage water heater")
    assert wh["cost"] == 649.0
    # Serial number is a first-class identity column on the insurance record.
    assert wh["serial_number"] == "RH-2021-0099823"
    # Other descriptive metadata (warranty, dates…) is flattened into details.
    assert "Warranty expiry:" in wh["details"]
    assert report["totals"]["asset_count"] >= 1
    assert report["totals"]["total_cost"] >= 649.0
    # A ready-to-save CSV is included, with a header row naming the columns.
    csv = payload["csv"]
    assert csv.splitlines()[0].startswith("Name,")
    assert "Garage water heater" in csv


def test_adjust_part_stock_service_clamps_and_restocks(ha):
    wh = _water_heater(ha)
    part = next(p for p in wh["parts"] if p["name"] == "Anode rod")
    # Force to zero (clamped at zero) regardless of prior state, then restock by 2.
    call_service(
        ha,
        "home_keeper",
        "adjust_part_stock",
        {"asset_id": wh["id"], "part_id": part["id"], "delta": -100},
    )
    part = next(p for p in _water_heater(ha)["parts"] if p["name"] == "Anode rod")
    assert part["stock"] == 0
    call_service(
        ha,
        "home_keeper",
        "adjust_part_stock",
        {"asset_id": wh["id"], "part_id": part["id"], "delta": 2},
    )
    part = next(p for p in _water_heater(ha)["parts"] if p["name"] == "Anode rod")
    assert part["stock"] == 2


def test_adjust_part_stock_service_keeps_working_after_many_calls(ha):
    # Regression: probatio compiles a schema after about 30 calls. An infinite Range
    # bound on `delta` then failed with NameError until Home Assistant restarted.
    wh = _water_heater(ha)
    part = next(p for p in wh["parts"] if p["name"] == "Anode rod")
    for _ in range(120):
        call_service(
            ha,
            "home_keeper",
            "adjust_part_stock",
            {"asset_id": wh["id"], "part_id": part["id"], "delta": 0.5},
        )
        call_service(
            ha,
            "home_keeper",
            "adjust_part_stock",
            {"asset_id": wh["id"], "part_id": part["id"], "delta": -0.5},
        )


def test_adjust_part_stock_rejects_unknown_part(ha):
    from conftest import HA_URL

    wh = _water_heater(ha)
    r = ha.post(
        f"{HA_URL}/api/services/home_keeper/adjust_part_stock",
        json={"asset_id": wh["id"], "part_id": "no_such_part", "delta": 1},
    )
    assert r.status_code >= 400, "expected rejection for an unknown part_id"


def test_add_asset_service_accepts_part_stock(ha):
    # Regression: the add/update_asset service schema must accept stock/reorder_at on
    # parts (the websocket path always did) — otherwise the documented service errors.
    call_service(
        ha,
        "home_keeper",
        "add_asset",
        {
            "name": "Stocked widget",
            "parts": [
                {"name": "Spare", "type": "consumable", "stock": 4, "reorder_at": 1}
            ],
        },
    )
    asset = next(a for a in _assets(ha) if a["name"] == "Stocked widget")
    part = asset["parts"][0]
    assert part["stock"] == 4 and part["reorder_at"] == 1
    call_service(ha, "home_keeper", "delete_asset", {"asset_id": asset["id"]})


def test_add_asset_service_accepts_a_measured_part(ha):
    # Same regression, one field-set later (issue #220): the service schema must
    # accept a unit, a per-completion amount, and *decimal* quantities. Coercing
    # stock to an int here would silently store 0 for half a bottle.
    call_service(
        ha,
        "home_keeper",
        "add_asset",
        {
            "name": "Measured widget",
            "parts": [
                {
                    "name": "Softener",
                    "type": "consumable",
                    "stock": 1.5,
                    "reorder_at": 0.5,
                    "stock_unit": "bottles",
                    "consume_quantity": 0.33,
                    "create_buy_task": True,
                    "restock_quantity": 2.5,
                }
            ],
        },
    )
    asset = next(a for a in _assets(ha) if a["name"] == "Measured widget")
    part = asset["parts"][0]
    assert part["stock"] == 1.5 and part["reorder_at"] == 0.5
    assert part["stock_unit"] == "bottles"
    assert part["consume_quantity"] == 0.33
    assert part["restock_quantity"] == 2.5
    # A fractional delta must survive the service boundary too.
    call_service(
        ha,
        "home_keeper",
        "adjust_part_stock",
        {"asset_id": asset["id"], "part_id": part["id"], "delta": -0.25},
    )
    part = next(a for a in _assets(ha) if a["id"] == asset["id"])["parts"][0]
    assert part["stock"] == 1.25
    call_service(ha, "home_keeper", "delete_asset", {"asset_id": asset["id"]})


def test_measured_part_stock_number_carries_its_unit(ha):
    # The seeded "Descaling solution" is measured in millilitres, so its stock
    # `number` must report that unit and step finely enough to hold a decimal.
    stock = _find_state(
        ha,
        lambda s: (
            s["entity_id"].startswith("number.") and "descaling" in s["entity_id"]
        ),
    )
    assert stock, "expected a stock number for the measured part"
    attrs = stock[0]["attributes"]
    assert attrs.get("unit_of_measurement") == "ml"
    assert attrs.get("step", 1) < 1
    assert float(stock[0]["state"]) == 750


def test_low_stock_event_fires_on_crossing_not_on_restock(ha):
    # A `home_keeper_part_low_stock` event must fire once when stock crosses from
    # not-low into low, and NOT on a restock. A configuration.yaml automation mirrors
    # the event into input_text.hk_last_low_stock_part as "<part_id>@<stock>".
    import time

    from conftest import get_state

    wh = _water_heater(ha)
    pid = next(p for p in wh["parts"] if p["name"] == "Anode rod")["id"]
    sentinel = "input_text.hk_last_low_stock_part"

    def _reset():
        call_service(
            ha, "input_text", "set_value", {"entity_id": sentinel, "value": "none"}
        )

    def _captured():
        st = get_state(ha, sentinel)
        return st["state"] if st else None

    # Restock well above the threshold (reorder_at=2) so the next drop is a crossing.
    call_service(
        ha,
        "home_keeper",
        "adjust_part_stock",
        {"asset_id": wh["id"], "part_id": pid, "delta": 10},
    )
    _reset()
    # Drop across the threshold but stay above zero -> a *low-stock* crossing (a drop
    # all the way to zero is the more specific `part_out_of_stock` event instead). Land
    # at the threshold so the part reads low without being out.
    part = next(p for p in _water_heater(ha)["parts"] if p["id"] == pid)
    target = max(1, part["reorder_at"])
    call_service(
        ha,
        "home_keeper",
        "adjust_part_stock",
        {"asset_id": wh["id"], "part_id": pid, "delta": target - part["stock"]},
    )
    deadline = time.monotonic() + 10
    captured = None
    while time.monotonic() < deadline:
        captured = _captured()
        if captured and captured != "none":
            break
        time.sleep(0.5)
    assert captured == f"{pid}@{target}", (
        f"expected a low-stock event for {pid}, got {captured!r}"
    )

    # A restock that leaves the part not-low must NOT re-fire the event.
    _reset()
    call_service(
        ha,
        "home_keeper",
        "adjust_part_stock",
        {"asset_id": wh["id"], "part_id": pid, "delta": 10},
    )
    time.sleep(2)
    assert _captured() == "none", "a restock must not fire a low-stock event"


def _add_consumable_appliance(ha, name, *, stock, reorder_at):
    """Create a virtual appliance with one stocked consumable; return (asset, part)."""
    import time

    call_service(
        ha,
        "home_keeper",
        "add_asset",
        {
            "name": name,
            "parts": [
                {
                    "name": "Water filter",
                    "type": "consumable",
                    "stock": stock,
                    "reorder_at": reorder_at,
                }
            ],
        },
    )
    for _ in range(20):
        asset = next((a for a in _assets(ha) if a["name"] == name), None)
        if asset and asset.get("parts"):
            return asset, asset["parts"][0]
        time.sleep(1)
    raise AssertionError(f"appliance {name!r} was not provisioned with its part")


def _add_floating_task(ha, name):
    add = call_service(
        ha,
        "home_keeper",
        "add_task",
        {"name": name, "recurrence_type": "floating", "interval": 6, "unit": "months"},
        return_response=True,
    )
    return add.get("service_response", add)["task_id"]


def test_manual_consumable_link_consumes_stock_on_completion(ha):
    # The headline flow: link an arbitrary task to a consumable, then completing it
    # draws down one spare and crosses the reorder threshold -> a low-stock event.
    import time
    import uuid

    from conftest import get_state

    name = f"Fridge {uuid.uuid4().hex[:8]}"
    asset, part = _add_consumable_appliance(ha, name, stock=2, reorder_at=1)
    task_id = _add_floating_task(ha, f"Replace filter {name}")

    # Link the task to the consumable.
    call_service(
        ha,
        "home_keeper",
        "set_task_consumable",
        {
            "task_id": task_id,
            "parts": [{"asset_id": asset["id"], "part_id": part["id"]}],
        },
    )
    linked = next(t for t in _all_tasks(ha) if t["id"] == task_id)
    assert linked["source"]["parts"] == [
        {"asset_id": asset["id"], "part_id": part["id"]}
    ]

    # Arm the low-stock sentinel automation, then complete the task: stock 2 -> 1,
    # which lands at reorder_at (==1) and fires home_keeper_part_low_stock.
    sentinel = "input_text.hk_last_low_stock_part"
    call_service(
        ha, "input_text", "set_value", {"entity_id": sentinel, "value": "none"}
    )
    call_service(ha, "home_keeper", "complete_task", {"task_id": task_id})

    fresh_part = next(p for p in _assets_part(ha, asset["id"]))
    assert fresh_part["stock"] == 1, "completing a linked task must consume one spare"

    deadline = time.monotonic() + 10
    captured = None
    while time.monotonic() < deadline:
        st = get_state(ha, sentinel)
        captured = st["state"] if st else None
        if captured and captured != "none":
            break
        time.sleep(0.5)
    assert captured == f"{part['id']}@1", (
        f"expected a low-stock event for {part['id']}, got {captured!r}"
    )


def _assets_part(ha, asset_id):
    asset = next(a for a in _assets(ha) if a["id"] == asset_id)
    return list(asset.get("parts", []))


def test_manual_link_survives_reconcile_and_can_be_cleared(ha):
    # A manually-linked task must NOT be orphan-deleted by a reconcile (the part has
    # no wear cadence), and clearing the link drops the part source.
    import time
    import uuid

    name = f"Fridge {uuid.uuid4().hex[:8]}"
    asset, part = _add_consumable_appliance(ha, name, stock=5, reorder_at=1)
    task_id = _add_floating_task(ha, f"Replace filter {name}")
    call_service(
        ha,
        "home_keeper",
        "set_task_consumable",
        {
            "task_id": task_id,
            "parts": [{"asset_id": asset["id"], "part_id": part["id"]}],
        },
    )

    # Editing the asset triggers a part-task reconcile.
    call_service(
        ha, "home_keeper", "update_asset", {"asset_id": asset["id"], "model": "X"}
    )
    time.sleep(1)
    assert any(t["id"] == task_id for t in _all_tasks(ha)), (
        "a manually-linked task must survive reconcile"
    )

    # Clearing the link (an empty parts list) drops the source.
    call_service(
        ha, "home_keeper", "set_task_consumable", {"task_id": task_id, "parts": []}
    )
    cleared = next(t for t in _all_tasks(ha) if t["id"] == task_id)
    assert not (cleared.get("source") or {}).get("parts"), "link should be cleared"


def test_set_task_consumable_rejects_derived_task(ha):
    # A reconciler-derived wear-part task is already bound to its part; re-linking it
    # by hand must be rejected.
    from conftest import HA_URL

    anode = _anode_task(ha)
    asset_id = anode["source"]["part"]["asset_id"]
    part_id = anode["source"]["part"]["part_id"]
    r = ha.post(
        f"{HA_URL}/api/services/home_keeper/set_task_consumable",
        json={
            "task_id": anode["id"],
            "parts": [{"asset_id": asset_id, "part_id": part_id}],
        },
    )
    assert r.status_code >= 400, (
        f"linking a derived task should be rejected, got {r.status_code}"
    )


def test_manual_link_task_is_deletable(ha):
    # Regression: a manually-linked task is user-owned and must be freely deletable —
    # the wear-part delete guard must not block it (unlike a reconciler-derived task).
    import uuid

    name = f"Fridge {uuid.uuid4().hex[:8]}"
    asset, part = _add_consumable_appliance(ha, name, stock=3, reorder_at=1)
    task_id = _add_floating_task(ha, f"Replace filter {name}")
    call_service(
        ha,
        "home_keeper",
        "set_task_consumable",
        {
            "task_id": task_id,
            "parts": [{"asset_id": asset["id"], "part_id": part["id"]}],
        },
    )
    # Deleting it must succeed (no "managed by an appliance wear part" rejection).
    call_service(ha, "home_keeper", "delete_task", {"task_id": task_id})
    assert all(t["id"] != task_id for t in _all_tasks(ha)), (
        "a manually-linked task must be deletable"
    )


def test_deleting_asset_unlinks_manual_link_task(ha):
    # Regression: deleting the appliance must NOT delete a user's manually-linked task —
    # it only clears the (now-dangling) link, keeping the task as a standalone task.
    import uuid

    name = f"Fridge {uuid.uuid4().hex[:8]}"
    asset, part = _add_consumable_appliance(ha, name, stock=3, reorder_at=1)
    task_id = _add_floating_task(ha, f"Replace filter {name}")
    call_service(
        ha,
        "home_keeper",
        "set_task_consumable",
        {
            "task_id": task_id,
            "parts": [{"asset_id": asset["id"], "part_id": part["id"]}],
        },
    )
    call_service(ha, "home_keeper", "delete_asset", {"asset_id": asset["id"]})
    survivor = next((t for t in _all_tasks(ha) if t["id"] == task_id), None)
    assert survivor is not None, (
        "deleting the appliance must not delete the user's task"
    )
    assert not (survivor.get("source") or {}).get("parts"), (
        "the dangling consumable link should be cleared"
    )


def _add_water_system(ha, name):
    """The reporter's case (#493): 1 appliance with 2 stocked filters."""
    import time

    call_service(
        ha,
        "home_keeper",
        "add_asset",
        {
            "name": name,
            "parts": [
                {"name": "Sediment filter", "type": "consumable", "stock": 4},
                {
                    "name": "Carbon filter",
                    "type": "consumable",
                    "stock": 2,
                    "reorder_at": 1,
                },
            ],
        },
    )
    for _ in range(20):
        asset = next((a for a in _assets(ha) if a["name"] == name), None)
        if asset and len(asset.get("parts") or []) == 2:
            return asset
        time.sleep(1)
    raise AssertionError(f"appliance {name!r} was not provisioned with its parts")


def test_493_a_task_takes_a_list_of_consumables_by_name(ha):
    # The service resolves each appliance and part name, like the 1-link fields.
    import uuid

    name = f"Water system {uuid.uuid4().hex[:8]}"
    asset = _add_water_system(ha, name)
    sediment, carbon = asset["parts"]
    task_id = _add_floating_task(ha, f"Replace filters {name}")
    try:
        call_service(
            ha,
            "home_keeper",
            "set_task_consumable",
            {
                "task_id": task_id,
                "parts": [
                    {"asset_id": name, "part_id": "Sediment filter", "quantity": 2},
                    {"asset_id": asset["id"], "part_id": carbon["id"]},
                ],
            },
        )
        linked = next(t for t in _all_tasks(ha) if t["id"] == task_id)
        assert linked["source"]["parts"] == [
            {"asset_id": asset["id"], "part_id": sediment["id"], "quantity": 2},
            {"asset_id": asset["id"], "part_id": carbon["id"]},
        ]

        call_service(ha, "home_keeper", "complete_task", {"task_id": task_id})
        stock = {p["id"]: p["stock"] for p in _assets_part(ha, asset["id"])}
        assert stock == {sediment["id"]: 2, carbon["id"]: 1}

        # An empty list clears every link.
        call_service(
            ha, "home_keeper", "set_task_consumable", {"task_id": task_id, "parts": []}
        )
        cleared = next(t for t in _all_tasks(ha) if t["id"] == task_id)
        assert not (cleared.get("source") or {}).get("parts")
    finally:
        call_service(ha, "home_keeper", "delete_task", {"task_id": task_id})
        call_service(ha, "home_keeper", "delete_asset", {"asset_id": asset["id"]})


def test_493_the_list_and_a_single_link_together_are_refused(ha):
    import uuid

    from conftest import HA_URL

    name = f"Water system {uuid.uuid4().hex[:8]}"
    asset = _add_water_system(ha, name)
    part = asset["parts"][0]
    task_id = _add_floating_task(ha, f"Replace filters {name}")
    try:
        r = ha.post(
            f"{HA_URL}/api/services/home_keeper/set_task_consumable",
            json={
                "task_id": task_id,
                "asset_id": asset["id"],
                "part_id": part["id"],
                "parts": [{"asset_id": asset["id"], "part_id": part["id"]}],
            },
        )
        # The service raises ServiceValidationError. Home Assistant 2026.1 answers it
        # with 500 and no message over REST; later releases answer 400 with the text.
        assert r.status_code in (400, 500), r.text
        if r.status_code == 400:
            assert "send parts, or asset_id, part_id, not both" in r.text
        unchanged = next(t for t in _all_tasks(ha) if t["id"] == task_id)
        assert not (unchanged.get("source") or {}).get("parts")
    finally:
        call_service(ha, "home_keeper", "delete_task", {"task_id": task_id})
        call_service(ha, "home_keeper", "delete_asset", {"asset_id": asset["id"]})


def test_493_the_websocket_command_sets_a_list(ha):
    import uuid

    from ha_registry import ws_send

    token = ha.headers["Authorization"].split(" ", 1)[1]
    name = f"Water system {uuid.uuid4().hex[:8]}"
    asset = _add_water_system(ha, name)
    sediment, carbon = asset["parts"]
    task_id = _add_floating_task(ha, f"Replace filters {name}")
    try:
        msg = ws_send(
            token,
            {
                "type": "home_keeper/set_task_consumable",
                "task_id": task_id,
                "parts": [
                    {"asset_id": asset["id"], "part_id": sediment["id"]},
                    {"asset_id": asset["id"], "part_id": carbon["id"], "quantity": 2},
                ],
            },
        )
        assert msg.get("success"), msg
        assert msg["result"]["task"]["source"]["parts"] == [
            {"asset_id": asset["id"], "part_id": sediment["id"]},
            {"asset_id": asset["id"], "part_id": carbon["id"], "quantity": 2},
        ]
        refused = ws_send(
            token,
            {
                "type": "home_keeper/set_task_consumable",
                "task_id": task_id,
                "parts": [{"asset_id": asset["id"], "part_id": sediment["id"]}] * 2,
            },
        )
        assert not refused.get("success"), refused
        # A message that names no form is a schema error, and the links stay: a
        # client that forgot the fields must not lose them.
        for partial in ({}, {"asset_id": asset["id"]}, {"part_id": sediment["id"]}):
            bare = ws_send(
                token,
                {
                    "type": "home_keeper/set_task_consumable",
                    "task_id": task_id,
                    **partial,
                },
            )
            assert not bare.get("success"), bare
            assert bare["error"]["code"] == "invalid_format", bare
        kept = next(t for t in _all_tasks(ha) if t["id"] == task_id)
        assert len(kept["source"]["parts"]) == 2, "a refused message must not clear"
        # The 1-link form with no ids still clears the list.
        cleared = ws_send(
            token,
            {
                "type": "home_keeper/set_task_consumable",
                "task_id": task_id,
                "asset_id": None,
                "part_id": None,
            },
        )
        assert cleared.get("success"), cleared
        assert not (cleared["result"]["task"].get("source") or {}).get("parts")
    finally:
        call_service(ha, "home_keeper", "delete_task", {"task_id": task_id})
        call_service(ha, "home_keeper", "delete_asset", {"asset_id": asset["id"]})


# ── An appliance an integration owns ─────────────────────────────────────────
#
# The battery-stock shape: a glue keeps one appliance with a part per battery type,
# the household keeps every count on it. These run against the real container because
# the locks have to hold across the real service layer, not only in the model.


def _managed_appliance(ha, name, parts):
    """Create an appliance this test owns, with ``name`` and ``parts`` locked."""
    import time

    call_service(
        ha,
        "home_keeper",
        "add_asset",
        {
            "name": name,
            "parts": parts,
            "source": {"battery_notes": {"role": "battery_stock"}},
            "managed_by": {
                "integration": "battery_notes",
                "display_name": "Battery Notes",
                "locked_fields": ["name", "parts"],
            },
        },
    )
    for _ in range(20):
        asset = next((a for a in _assets(ha) if a["name"] == name), None)
        if asset and asset.get("parts"):
            return asset
        time.sleep(1)
    raise AssertionError(f"appliance {name!r} was not provisioned with its parts")


def test_a_managed_appliance_keeps_its_owners_parts_and_the_users_counts(ha):
    import uuid

    name = f"Batteries {uuid.uuid4().hex[:8]}"
    asset = _managed_appliance(ha, name, [{"name": "AAA", "type": "consumable"}])
    aaa = asset["parts"][0]
    assert asset["managed_by"]["integration"] == "battery_notes"
    assert aaa["stock"] is None, "a part nobody has counted starts untracked"

    # The household counts the drawer, through the ordinary appliance edit.
    call_service(
        ha,
        "home_keeper",
        "update_asset",
        {
            "asset_id": asset["id"],
            "name": "Not my name to set",
            "parts": [{"id": aaa["id"], "name": "Renamed", "stock": 4}],
        },
    )
    after = next(a for a in _assets(ha) if a["id"] == asset["id"])
    assert after["name"] == name, "the owner's name is locked"
    assert after["parts"][0]["name"] == "AAA", "the owner's part name is locked"
    assert after["parts"][0]["stock"] == 4, "the count is the household's"

    # The owner re-states its catalog: a new type arrives, the counted one survives
    # with its count, and the part the owner dropped is gone only because nobody had
    # counted it.
    call_service(
        ha,
        "home_keeper",
        "update_managed_asset",
        {
            "asset_id": asset["id"],
            "name": f"{name} pool",
            "parts": [
                {"id": aaa["id"], "name": "AAA", "notes": "Used by 2 devices"},
                {"name": "CR2032", "type": "consumable"},
            ],
        },
    )
    owned = next(a for a in _assets(ha) if a["id"] == asset["id"])
    assert owned["name"] == f"{name} pool", "the owner writes its own locked name"
    by_name = {p["name"]: p for p in owned["parts"]}
    assert set(by_name) == {"AAA", "CR2032"}
    assert by_name["AAA"]["stock"] == 4
    assert by_name["AAA"]["notes"] == "Used by 2 devices"
    assert by_name["CR2032"]["stock"] is None


def test_update_managed_asset_refuses_an_appliance_nobody_owns(ha):
    import uuid

    name = f"Fridge {uuid.uuid4().hex[:8]}"
    asset, _part = _add_consumable_appliance(ha, name, stock=2, reorder_at=1)
    with pytest.raises(requests.HTTPError):
        call_service(
            ha,
            "home_keeper",
            "update_managed_asset",
            {"asset_id": asset["id"], "name": "Mine now"},
        )


def test_a_consumable_link_carries_its_own_quantity(ha):
    import uuid

    name = f"Batteries {uuid.uuid4().hex[:8]}"
    asset = _managed_appliance(
        ha,
        name,
        [{"name": "AAA", "type": "consumable", "stock": 4, "reorder_at": 1}],
    )
    part = asset["parts"][0]
    task_id = _add_floating_task(ha, f"Replace battery {name}")
    call_service(
        ha,
        "home_keeper",
        "set_task_consumable",
        {
            "task_id": task_id,
            "asset_id": asset["id"],
            "part_id": part["id"],
            "quantity": 2,
        },
    )
    linked = next(t for t in _all_tasks(ha) if t["id"] == task_id)
    assert linked["source"]["parts"][0]["quantity"] == 2

    call_service(ha, "home_keeper", "complete_task", {"task_id": task_id})
    fresh = next(a for a in _assets(ha) if a["id"] == asset["id"])
    assert fresh["parts"][0]["stock"] == 2, "the completion takes the link's quantity"


def test_b15_5_a_stock_change_that_starts_the_count_adds_the_stock_entities(ha):
    # A part with no stock has no spares number and no low-stock sensor. A stock
    # change starts the count, and the entry reload then adds both entities.
    import time

    name = "B15-5 untracked part"
    call_service(
        ha,
        "home_keeper",
        "add_asset",
        {
            "name": name,
            "parts": [{"name": "Belt", "type": "consumable", "reorder_at": 1}],
        },
    )
    asset = next(a for a in _assets(ha) if a["name"] == name)
    part = asset["parts"][0]
    assert part.get("stock") is None

    def _stock_entities():
        return _find_state(
            ha,
            lambda s: (
                s["entity_id"].split(".")[0] in ("number", "binary_sensor")
                and s["attributes"].get("part_id") == part["id"]
            ),
        )

    try:
        assert _stock_entities() == []
        call_service(
            ha,
            "home_keeper",
            "adjust_part_stock",
            {"asset_id": asset["id"], "part_id": part["id"], "delta": 2},
        )
        found = []
        for _ in range(20):
            found = _stock_entities()
            if len(found) == 2:
                break
            time.sleep(1)
        domains = sorted(s["entity_id"].split(".")[0] for s in found)
        assert domains == ["binary_sensor", "number"]
        number = next(s for s in found if s["entity_id"].startswith("number."))
        assert float(number["state"]) == 2
    finally:
        call_service(ha, "home_keeper", "delete_asset", {"asset_id": asset["id"]})


def test_493_the_old_link_form_warns_once_per_run(ha):
    # The asset_id/part_id form still works, and logs 1 deprecation warning per run for
    # each surface: not 1 per call, and none for the parts form.
    import uuid

    from conftest import HA_URL
    from ha_registry import ws_send

    def warnings(surface: str) -> int:
        log = ha.get(f"{HA_URL}/api/error_log", timeout=30).text
        return log.count(f"fields of {surface} are deprecated")

    token = ha.headers["Authorization"].split(" ", 1)[1]
    name = f"Water system {uuid.uuid4().hex[:8]}"
    asset = _add_water_system(ha, name)
    part = asset["parts"][0]
    task_id = _add_floating_task(ha, f"Replace filters {name}")
    old = {"task_id": task_id, "asset_id": asset["id"], "part_id": part["id"]}
    try:
        for _ in range(2):
            call_service(ha, "home_keeper", "set_task_consumable", old)
            msg = ws_send(token, {"type": "home_keeper/set_task_consumable", **old})
            assert msg.get("success"), msg
        linked = next(t for t in _all_tasks(ha) if t["id"] == task_id)
        assert linked["source"]["parts"] == [
            {"asset_id": asset["id"], "part_id": part["id"]}
        ], "the old form still sets a list of 1"
        assert warnings("home_keeper.set_task_consumable") == 1
        assert warnings("the home_keeper/set_task_consumable websocket command") == 1

        # The parts form adds no warning.
        call_service(
            ha, "home_keeper", "set_task_consumable", {"task_id": task_id, "parts": []}
        )
        assert warnings("home_keeper.set_task_consumable") == 1
    finally:
        call_service(ha, "home_keeper", "delete_task", {"task_id": task_id})
        call_service(ha, "home_keeper", "delete_asset", {"asset_id": asset["id"]})


def test_493_a_falsy_single_field_beside_parts_is_refused_on_both_surfaces(ha):
    # quantity 0 or an empty asset_id beside a parts list is a second form. It is
    # refused, not dropped in silence.
    import uuid

    from conftest import HA_URL
    from ha_registry import ws_send

    token = ha.headers["Authorization"].split(" ", 1)[1]
    name = f"Water system {uuid.uuid4().hex[:8]}"
    asset = _add_water_system(ha, name)
    part = asset["parts"][0]
    task_id = _add_floating_task(ha, f"Replace filters {name}")
    parts = [{"asset_id": asset["id"], "part_id": part["id"]}]
    try:
        for extra in ({"quantity": 0}, {"asset_id": ""}):
            r = ha.post(
                f"{HA_URL}/api/services/home_keeper/set_task_consumable",
                json={"task_id": task_id, "parts": parts, **extra},
            )
            assert r.status_code in (400, 500), (extra, r.text)
            msg = ws_send(
                token,
                {
                    "type": "home_keeper/set_task_consumable",
                    "task_id": task_id,
                    "parts": parts,
                    **extra,
                },
            )
            assert not msg.get("success"), (extra, msg)
            assert "not both" in msg["error"]["message"], msg
        unchanged = next(t for t in _all_tasks(ha) if t["id"] == task_id)
        assert not (unchanged.get("source") or {}).get("parts")
    finally:
        call_service(ha, "home_keeper", "delete_task", {"task_id": task_id})
        call_service(ha, "home_keeper", "delete_asset", {"asset_id": asset["id"]})
