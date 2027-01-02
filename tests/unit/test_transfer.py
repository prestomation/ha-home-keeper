"""The import/export document's behaviour: the primary-key ladder, and what it refuses.

The round-trip test proves a record survives the journey. This one covers the
decisions made along the way — which stored record an incoming one *is*, what happens
when that is ambiguous, and the things the document deliberately will not carry.
"""

import copy
from datetime import UTC, datetime, timedelta, timezone
from itertools import pairwise

import hk_meter_log as meter_log
import hk_transfer as tr
import pytest

TZ = timezone(timedelta(hours=-4))
NOW = datetime(2026, 6, 13, 10, tzinfo=TZ)


def _doc(**sections) -> dict:
    return {"home_keeper": {"format": 1}, **sections}


def _task(**kw) -> dict:
    return tr.models.build_task({"name": "Furnace filter", **kw}, now=NOW)


def _plan(document, *, tasks=None, assets=None, **kw):
    return tr.plan_import(
        document, tasks=tasks or {}, assets=assets or {}, now=NOW, **kw
    )


def _errors(plan) -> list[str]:
    return [p.message for p in plan.problems if p.severity == "error"]


def _warnings(plan) -> list[str]:
    return [p.message for p in plan.problems if p.severity == "warning"]


# ── The primary-key ladder ───────────────────────────────────────────────────


def test_a_record_matches_on_its_home_keeper_id_first():
    stored = _task(external_id="other", name="Something else")
    plan = _plan(
        _doc(tasks=[{"id": stored["id"], "name": "Renamed"}]),
        tasks={stored["id"]: stored},
    )
    (record,) = plan.records
    assert (record.action, record.matched_by) == ("update", "id")
    assert record.record_id == stored["id"]


def test_a_record_matches_on_its_external_id_when_it_has_no_home_keeper_id():
    stored = _task(external_id="furnace-filter", name="Something else entirely")
    plan = _plan(
        _doc(tasks=[{"external_id": "furnace-filter", "name": "Replace filter"}]),
        tasks={stored["id"]: stored},
    )
    (record,) = plan.records
    assert (record.action, record.matched_by) == ("update", "external_id")
    assert record.record_id == stored["id"]


def test_a_record_matches_on_its_name_last():
    stored = _task()
    plan = _plan(
        _doc(tasks=[{"name": "Furnace filter", "notes": "MERV 13"}]),
        tasks={stored["id"]: stored},
    )
    (record,) = plan.records
    assert (record.action, record.matched_by) == ("update", "name")


def test_a_name_match_tolerates_case_and_whitespace():
    stored = _task()
    plan = _plan(
        _doc(tasks=[{"name": "  furnace FILTER  "}]), tasks={stored["id"]: stored}
    )
    assert plan.records[0].matched_by == "name"


def test_an_id_that_names_nothing_creates_rather_than_falling_through_to_the_name():
    # The steps are independent on purpose. Falling through would let a stale id from
    # another install silently overwrite a same-named task that has nothing to do
    # with it — the one outcome a migration must never produce.
    stored = _task()
    plan = _plan(
        _doc(
            tasks=[
                {"id": "11111111-2222-3333-4444-555555555555", "name": "Furnace filter"}
            ]
        ),
        tasks={stored["id"]: stored},
    )
    (record,) = plan.records
    assert (record.action, record.matched_by) == ("create", None)
    # A free, well-formed id is kept, so a restore preserves entity unique_ids.
    assert record.record_id == "11111111-2222-3333-4444-555555555555"


def test_an_empty_external_id_never_matches_another_keyless_record():
    stored = _task()  # external_id == ""
    plan = _plan(_doc(tasks=[{"name": "Water filter"}]), tasks={stored["id"]: stored})
    assert plan.records[0].action == "create"


def test_a_name_matching_two_stored_tasks_is_an_error_not_a_guess():
    one, two = _task(), _task()
    plan = _plan(
        _doc(tasks=[{"name": "Furnace filter"}]),
        tasks={one["id"]: one, two["id"]: two},
    )
    assert not plan.ok
    assert not plan.records
    assert "matches several tasks" in _errors(plan)[0]


def test_match_none_creates_everything():
    stored = _task()
    plan = _plan(
        _doc(tasks=[{"name": "Furnace filter"}]),
        tasks={stored["id"]: stored},
        match="none",
    )
    assert [r.action for r in plan.records] == ["create"]


def test_two_document_records_cannot_upsert_onto_the_same_stored_one():
    stored = _task()
    plan = _plan(
        _doc(tasks=[{"name": "Furnace filter"}, {"name": "Furnace filter"}]),
        tasks={stored["id"]: stored},
    )
    actions = [r.action for r in plan.records]
    assert actions == ["update", "create"]
    assert plan.records[1].record_id != stored["id"]


# ── History ──────────────────────────────────────────────────────────────────


def test_history_is_replayed_in_date_order_whatever_order_it_is_written_in():
    # apply_completion stamps last_completed from whichever entry it is handed, so
    # replaying the oldest last would leave the task claiming it was done in 2019.
    plan = _plan(
        _doc(
            tasks=[
                {
                    "name": "Furnace filter",
                    "interval": 3,
                    "unit": "months",
                    "history": [
                        {"completed_at": "2019-01-05"},
                        {"completed_at": "2026-03-04"},
                        {"completed_at": "2022-06-01"},
                    ],
                }
            ]
        )
    )
    task = plan.records[0].payload
    assert [e["ts"][:10] for e in task["completions"]] == [
        "2019-01-05",
        "2022-06-01",
        "2026-03-04",
    ]
    assert task["last_completed"].startswith("2026-03-04")
    assert plan.completions == 3


def test_a_bare_date_is_qualified_with_the_callers_zone():
    # One naive datetime in the history poisons every later comparison in the store.
    plan = _plan(
        _doc(tasks=[{"name": "T", "history": [{"completed_at": "2026-03-04"}]}])
    )
    ts = plan.records[0].payload["completions"][0]["ts"]
    assert datetime.fromisoformat(ts).tzinfo is not None


def test_history_carries_its_metadata():
    plan = _plan(
        _doc(
            tasks=[
                {
                    "name": "T",
                    "history": [
                        {
                            "completed_at": "2026-03-04",
                            "note": "Used a MERV 13",
                            "cost": 24.5,
                            "who": "person.chris",
                        }
                    ],
                }
            ]
        )
    )
    entry = plan.records[0].payload["completions"][0]
    assert entry["note"] == "Used a MERV 13"
    assert entry["cost"] == 24.5
    assert entry["who"] == "person.chris"


def _metered(baseline, *readings):
    """A usage task where each completion set the meter to the next of *readings*."""
    task = {
        "recurrence_type": "sensor",
        "sensor": {"mode": "usage", "entity_id": "sensor.km", "baseline": baseline},
        "completions": [
            {
                "ts": f"2026-03-0{day}T00:00:00+00:00",
                "reading": value,
                "meter_start": start,
            }
            for day, (start, value) in enumerate(pairwise(readings), start=1)
        ],
        "skips": [],
    }
    meter_log.convert(task)
    for entry in task["completions"]:
        del entry["meter_start"]
    return task


def _import_over(task, *entries, start=None):
    """Import completions as ``(day, fields)`` over *task*, as the plan does."""
    history = [{"completed_at": f"2026-03-0{d}", **fields} for d, fields in entries]
    now, merged = datetime(2026, 3, 9, tzinfo=UTC), dict(task)
    tr.apply_history(merged, history, [], now=now, meter_start=start)
    return merged


def test_an_import_over_the_log_keeps_the_start_of_the_meter():
    stored = _metered(300.0, 0.0, 100.0, 200.0, 300.0)
    merged = _import_over(stored, (1, {"reading": 100.0, "note": "new"}), (4, {}))
    assert merged["completions"][0]["note"] == "new"
    assert meter_log.baseline(merged) == 300.0


@pytest.mark.parametrize(
    ("day", "reading", "start", "before_the_latest"),
    [(2, 250.0, 300.0, 250.0), (3, 350.0, 350.0, 200.0), (2, 0.0, 300.0, 0.0)],
)
def test_an_import_that_corrects_a_reading_corrects_the_meter(
    day, reading, start, before_the_latest
):
    stored = _metered(300.0, 0.0, 100.0, 200.0, 300.0)
    before = copy.deepcopy(stored)
    merged = _import_over(stored, (day, {"reading": reading}))
    assert meter_log.baseline(merged) == start
    # A preview must not change the stored task.
    assert stored == before
    merged["completions"].pop()
    assert meter_log.baseline(merged) == before_the_latest


def test_an_import_keeps_the_start_of_the_file():
    """Also of an export from a version with no ``count_start``."""
    stored = _metered(200.0, 0.0, 100.0, 200.0)
    merged = _import_over(stored, (2, {"reading": 250.0}), start=700.0)
    assert meter_log.baseline(merged) == 700.0
    same = _import_over(stored, (2, {"reading": 250.0}), start=250.0)
    assert same["count_start"] == stored["count_start"]


def test_an_import_into_a_new_task_has_the_start_of_the_file():
    task = {
        "name": "T",
        "recurrence_type": "sensor",
        "sensor": {"mode": "usage", "entity_id": "sensor.km", "target": 5},
        "history": [{"completed_at": "2026-03-01", "reading": 100}],
    }
    for sent, start in (({}, 100.0), ({"baseline": ""}, 100.0), ({"baseline": 7}, 7.0)):
        sensor = {**task["sensor"], **sent}
        plan = _plan(_doc(tasks=[{**task, "sensor": sensor}]))
        assert meter_log.baseline(plan.records[0].payload) == start


def test_a_meter_that_waits_for_its_sensor_waits_after_an_import():
    """The export has ``null``, and not the older reading of the log."""
    task = {**_metered(None, 0.0, 100.0), "count_start": {"value": 0.0}}
    task["sensor"]["target"] = 5
    task["completions"].append({"ts": "2026-03-09T00:00:00+00:00", "meter_set": None})
    meter_log.write_output(task)
    assert task["sensor"]["baseline"] is None
    plan = _plan(tr.build_document([{**task, "id": "t", "name": "T"}], [], now=NOW))
    assert meter_log.baseline(plan.records[0].payload) is None


def test_a_new_meter_with_no_start_has_none_after_an_import():
    """The first meter came back, so its older reading is of this meter again."""
    sensor = {"mode": "usage", "entity_id": "sensor.a", "target": 5}
    task = {**_task(recurrence_type="sensor", sensor=sensor), "id": "t"}
    task["completions"] = [{"ts": "2026-03-09T00:00:00+00:00", "reading": 100.0}]
    for entity in ("sensor.b", "sensor.a"):
        sent = {"sensor": {**sensor, "entity_id": entity}}
        task = tr.models.merge_update(task, sent, now=NOW)
    meter_log.write_output(task)
    plan = _plan(tr.build_document([task], [], now=NOW))
    assert meter_log.baseline(plan.records[0].payload) is None


def test_an_import_with_no_reading_keeps_the_number_for_the_undo():
    merged = _import_over(_metered(200.0, 0.0, 100.0, 200.0), (1, {}))
    assert merged["completions"][0]["meter_set"] == 100.0


def test_an_import_keeps_the_mark_of_an_earlier_meter():
    """In a stored log, and in an export."""
    old = {"ts": "2026-03-01T00:00:00+00:00", "reading": 1.5, "old_meter": "sensor.old"}
    stored = {**_metered(5000.0, 0.0), "completions": [old]}
    merged = _import_over(stored, (1, {"reading": 2.5}))
    assert merged["completions"] == [{**old, "reading": 2.5}]
    assert meter_log.baseline(merged) == 5000.0

    # The stored entry knows best. A backup can be from the time of a wrong sensor.
    stored = _metered(100.0, 0.0, 100.0)
    fields = {"reading": 100.0, "old_meter": "sensor.km"}
    assert _import_over(stored, (1, fields))["completions"] == stored["completions"]

    out = tr._entry_out(old, when_key="completed_at", allowed=["reading"])
    assert out == {"completed_at": old["ts"], "reading": 1.5, "old_meter": "sensor.old"}
    plan = _plan(
        _doc(
            tasks=[
                {
                    "name": "T",
                    "history": [out],
                    "skips": [{"skipped_at": "2026-03-02", "old_meter": "sensor.old"}],
                }
            ]
        )
    )
    payload = plan.records[0].payload
    assert payload["completions"][0]["old_meter"] == "sensor.old"
    assert payload["skips"][0]["old_meter"] == "sensor.old"
    assert not plan.problems

    # An empty name is a reading from a time with no meter.
    out = tr._entry_out(
        {**old, "old_meter": ""}, when_key="completed_at", allowed=["reading"]
    )
    plan = _plan(_doc(tasks=[{"name": "T", "history": [out]}]))
    assert plan.records[0].payload["completions"][0]["old_meter"] == ""


def test_over_the_cap_the_newest_history_is_what_survives():
    # The history cap keeps the tail of the list, so replaying out of order would
    # keep the oldest entries and throw away everything recent.
    first = datetime(2000, 1, 5).date()
    history = [
        {"completed_at": (first + timedelta(days=n)).isoformat()} for n in range(600)
    ]
    plan = _plan(
        _doc(tasks=[{"name": "T", "interval": 1, "unit": "days", "history": history}])
    )
    kept = plan.records[0].payload["completions"]
    assert len(kept) == 500
    assert kept[0]["ts"].startswith((first + timedelta(days=100)).isoformat())
    assert kept[-1]["ts"].startswith((first + timedelta(days=599)).isoformat())


def test_a_backdated_skip_is_logged_without_inventing_a_due_date():
    plan = _plan(
        _doc(
            tasks=[
                {
                    "name": "T",
                    "interval": 3,
                    "unit": "months",
                    "history": [{"completed_at": "2026-03-04"}],
                    "skips": [{"skipped_at": "2025-09-01", "note": "Away"}],
                }
            ]
        )
    )
    task = plan.records[0].payload
    assert [e["ts"][:10] for e in task["skips"]] == ["2025-09-01"]
    assert task["skips"][0]["note"] == "Away"
    # The completion after it is what set the due date, not the skip.
    assert task["next_due"].startswith("2026-06-04")
    assert plan.skips == 1


def test_an_unparseable_date_is_reported_against_its_own_entry():
    plan = _plan(
        _doc(tasks=[{"name": "T", "history": [{"completed_at": "last spring"}]}])
    )
    assert not plan.ok
    problem = plan.problems[0]
    assert problem.path == "tasks[0].history[0].completed_at"
    assert "is not a date" in problem.message


# ── What the document will not carry ─────────────────────────────────────────


def test_a_reconciler_owned_task_is_refused_on_the_way_in():
    plan = _plan(
        _doc(
            tasks=[
                {
                    "name": "Filter",
                    "source": {"part": {"asset_id": "a", "part_id": "p"}},
                }
            ]
        )
    )
    assert not plan.ok
    assert "reconcilers own" in _errors(plan)[0]


def test_a_managed_task_is_refused_on_the_way_in():
    plan = _plan(
        _doc(
            tasks=[
                {"name": "Walk the dog", "managed_by": {"integration": "pawsistant"}}
            ]
        )
    )
    assert not plan.ok
    assert "another integration as its owner" in _errors(plan)[0]


@pytest.mark.parametrize(
    "source",
    [
        {"part": {"asset_id": "a", "part_id": "p"}},
        {"buy": {"asset_id": "a", "part_id": "p"}},
        {"problem_sensor": {"entity_id": "binary_sensor.x"}},
        {"declarative_companion": {"spec_id": "s"}},
    ],
)
def test_a_reconciler_owned_task_is_left_out_of_the_export(source):
    task = _task()
    task["source"] = source
    document = tr.build_document([task], [], now=NOW)
    assert document["tasks"] == []


def test_a_managed_task_is_left_out_of_the_export():
    task = _task()
    task["managed_by"] = {"integration": "pawsistant"}
    assert tr.build_document([task], [], now=NOW)["tasks"] == []


def _managed_asset(**extra):
    """An appliance an integration owns, as the store holds it."""
    return tr.assets_model.build_asset(
        {
            "name": "Batteries",
            "parts": [{"name": "AAA", "stock": 4}],
            **extra,
        },
        now=NOW,
    )


def test_an_appliance_an_integration_owns_is_left_out_of_the_export():
    # The owner rebuilds it on the other side from the devices it reads, so a copy
    # would restore an appliance the next reconcile pass rewrites.
    managed = _managed_asset(managed_by={"integration": "battery_notes"})
    assert tr.build_document([], [managed], now=NOW)["appliances"] == []
    sourced = _managed_asset(source={"battery_notes": {"role": "battery_stock"}})
    assert tr.build_document([], [sourced], now=NOW)["appliances"] == []
    # The household's own appliance still travels.
    assert len(tr.build_document([], [_managed_asset()], now=NOW)["appliances"]) == 1


def test_is_portable_asset_reads_both_marks():
    assert tr.is_portable_asset(_managed_asset()) is True
    assert tr.is_portable_asset({"managed_by": {"integration": "x"}}) is False
    assert tr.is_portable_asset({"source": {"x": {}}}) is False
    assert tr.is_portable_asset({}) is True


def test_a_task_on_a_managed_appliances_device_still_names_its_appliance():
    # The appliance does not travel, but the task does, and the name is what the
    # owner's rebuilt appliance is found by on the other side. A device id is not.
    managed = _managed_asset(managed_by={"integration": "battery_notes"})
    managed["device_id"] = "dev_batteries"
    task = _task()
    task["device_id"] = "dev_batteries"
    document = tr.build_document([task], [managed], now=NOW)
    assert document["appliances"] == []
    assert document["tasks"][0]["appliance"] == "Batteries"


def test_an_appliance_an_integration_owns_is_refused_on_the_way_in():
    plan = _plan(
        _doc(appliances=[{"name": "Batteries", "managed_by": {"integration": "bn"}}])
    )
    assert not plan.ok
    assert _only(plan)["path"] == "appliances[0].managed_by"
    assert "names an integration as its owner" in _errors(plan)[0]

    sourced = _plan(_doc(appliances=[{"name": "Batteries", "source": {"bn": {}}}]))
    assert not sourced.ok
    assert _only(sourced)["path"] == "appliances[0].source"


def test_task_photos_are_counted_and_do_not_travel():
    task = tr.models.build_task(
        {"name": "Fix insulation", "interval": 1, "unit": "months"}, now=NOW
    )
    photo = {
        "id": "p1",
        "name": "Gap",
        "filename": "gap.jpg",
        "content_type": "image/jpeg",
        "size": 10,
        "created": "",
    }
    task["photos"] = [photo, {**photo, "id": "p2"}]
    bare = tr.models.build_task(
        {"name": "Sweep", "interval": 1, "unit": "months"}, now=NOW
    )
    owned = tr.models.build_task(
        {
            "name": "Owned",
            "interval": 1,
            "unit": "months",
            "managed_by": {"integration": "x"},
        },
        now=NOW,
    )
    owned["photos"] = [photo]
    document = tr.build_document([task, bare, owned], [], now=NOW)
    assert document["home_keeper"]["skipped"] == {"task_photos": 2}
    assert all("photos" not in t for t in document["tasks"])


def test_no_task_photos_means_no_skipped_count():
    task = tr.models.build_task(
        {"name": "Sweep", "interval": 1, "unit": "months"}, now=NOW
    )
    task["photos"] = []
    document = tr.build_document([task], [], now=NOW)
    assert "skipped" not in document["home_keeper"]


def test_an_uploaded_file_is_counted_rather_than_passed_over_in_silence():
    asset = tr.assets_model.build_asset({"name": "Furnace"}, now=NOW)
    asset["documents"] = [
        {"id": "d1", "kind": "link", "name": "Manual", "url": "https://example.com/m"},
        {
            "id": "d2",
            "kind": "file",
            "name": "Receipt",
            "filename": "r.pdf",
            "content_type": "application/pdf",
            "size": 10,
        },
    ]
    document = tr.build_document([], [asset], now=NOW)
    assert document["home_keeper"]["skipped"] == {"file_documents": 1}
    assert [d["kind"] for d in document["appliances"][0]["documents"]] == ["link"]


# ── Forward and backward compatibility ───────────────────────────────────────


def test_an_unknown_field_is_a_named_warning_not_a_failure():
    # An older Home Keeper must be able to read a newer document — but silently
    # discarding what the author wrote is how a migration loses data unnoticed.
    plan = _plan(_doc(tasks=[{"name": "T", "priority": "high"}]))
    assert plan.ok
    assert plan.records[0].action == "create"
    assert '"priority" is not a field' in _warnings(plan)[0]


def test_an_unknown_section_is_a_named_warning_not_a_failure():
    plan = _plan(_doc(tasks=[], declarative_companions=[{"name": "x"}]))
    assert plan.ok
    assert '"declarative_companions" is not a section' in _warnings(plan)[0]


def test_a_newer_format_is_refused_with_a_version_to_act_on():
    plan = _plan({"home_keeper": {"format": 99}, "tasks": [{"name": "T"}]})
    assert not plan.ok
    assert "Update Home Keeper" in _errors(plan)[0]


def test_a_document_with_no_envelope_is_refused():
    assert not _plan({"tasks": [{"name": "T"}]}).ok


def test_a_document_that_is_not_a_mapping_is_refused():
    assert not _plan([{"name": "T"}]).ok


# ── Guard rails ──────────────────────────────────────────────────────────────


def test_a_section_over_the_record_cap_is_refused_whole():
    plan = _plan(_doc(tasks=[{"name": f"T{i}"} for i in range(2001)]))
    assert not plan.ok
    assert not plan.records
    assert "Split the document" in _errors(plan)[0]


def test_an_invalid_record_blocks_the_whole_import():
    # All-or-nothing validation is what makes a plain (non-dry-run) import safe to
    # hand a generated file: a document that is wrong anywhere writes nothing.
    plan = _plan(_doc(tasks=[{"name": "Good"}, {"name": "", "interval": 1}]))
    assert not plan.ok
    assert len(plan.records) == 1  # planned, but the caller must not apply it


def test_an_unknown_match_mode_is_refused():
    assert not _plan(_doc(tasks=[]), match="sideways").ok


def test_planning_never_mutates_the_stored_records():
    stored = _task()
    before = dict(stored)
    _plan(
        _doc(
            tasks=[
                {
                    "name": "Furnace filter",
                    "notes": "changed",
                    "history": [{"completed_at": "2026-01-01"}],
                }
            ]
        ),
        tasks={stored["id"]: stored},
    )
    assert stored == before


# ── Appliance references ─────────────────────────────────────────────────────


def test_an_appliance_in_the_document_wins_over_a_same_named_stored_one():
    # A file describing an appliance and its tasks together must wire them to each
    # other, not to whatever already answers to that name.
    existing = tr.assets_model.build_asset({"name": "Furnace"}, now=NOW)
    existing["device_id"] = "dev_old"
    plan = _plan(
        _doc(
            appliances=[{"external_id": "new-furnace", "name": "Furnace"}],
            tasks=[{"name": "Filter", "appliance": "new-furnace"}],
        ),
        assets={existing["id"]: existing},
    )
    task = next(r for r in plan.records if r.section == "tasks")
    appliance = next(r for r in plan.records if r.section == "appliances")
    assert tr.planned_asset_id(task.payload["device_id"]) == appliance.record_id


def test_a_task_naming_an_appliance_nobody_has_is_refused():
    plan = _plan(_doc(tasks=[{"name": "Filter", "appliance": "Boiler"}]))
    assert not plan.ok
    assert "has nothing to attach to" in _errors(plan)[0]


def test_a_stored_appliance_can_be_named_by_external_id():
    stored = tr.assets_model.build_asset(
        {"name": "Furnace", "external_id": "centriq-4711"}, now=NOW
    )
    stored["device_id"] = "dev_furnace"
    plan = _plan(
        _doc(tasks=[{"name": "Filter", "appliance": "centriq-4711"}]),
        assets={stored["id"]: stored},
    )
    assert plan.records[0].payload["device_id"] == "dev_furnace"


def test_a_device_id_from_another_install_falls_back_to_the_appliance():
    stored = tr.assets_model.build_asset({"name": "Furnace"}, now=NOW)
    stored["device_id"] = "dev_here"
    plan = _plan(
        _doc(
            tasks=[
                {"name": "Filter", "device_id": "dev_elsewhere", "appliance": "Furnace"}
            ]
        ),
        assets={stored["id"]: stored},
        device_ids=frozenset({"dev_here"}),
    )
    assert plan.records[0].payload["device_id"] == "dev_here"


def test_a_device_id_from_another_install_with_no_appliance_imports_standalone():
    plan = _plan(
        _doc(tasks=[{"name": "Filter", "device_id": "dev_elsewhere"}]),
        device_ids=frozenset({"dev_here"}),
    )
    assert plan.ok
    assert plan.records[0].payload["device_id"] is None
    assert "was imported without an appliance" in _warnings(plan)[0]


# ── Export shape ─────────────────────────────────────────────────────────────


def test_the_export_states_its_format_so_a_reader_knows_what_it_is_holding():
    document = tr.build_document([], [], version="0.22.0b5", now=NOW)
    assert document["home_keeper"]["format"] == tr.TRANSFER_FORMAT
    assert document["home_keeper"]["version"] == "0.22.0b5"
    assert document["home_keeper"]["exported_at"] == NOW.isoformat()


def test_include_narrows_the_export_to_the_sections_asked_for():
    task, asset = _task(), tr.assets_model.build_asset({"name": "F"}, now=NOW)
    document = tr.build_document([task], [asset], now=NOW, include=["tasks"])
    assert "tasks" in document
    assert "appliances" not in document


def test_the_export_omits_empty_values_so_the_file_stays_readable():
    document = tr.build_document([_task()], [], now=NOW)
    record = document["tasks"][0]
    assert "notes" not in record  # "" — set on every task, meaningful on few
    assert "labels" not in record
    assert record["name"] == "Furnace filter"


def test_the_yaml_form_is_something_a_person_can_read():
    text = tr.document_to_yaml(tr.build_document([_task()], [], now=NOW))
    # The modeline first, the document from line 2. An editor reads the first line to
    # find the schema; a person reads the second to find their data.
    lines = text.splitlines()
    assert lines[0] == f"# yaml-language-server: $schema={tr.TRANSFER_SCHEMA_URL}"
    assert lines[1] == "home_keeper:"
    assert text.endswith("\n")
    assert "name: Furnace filter" in text


# ── Every planned payload is a whole record ──────────────────────────────────


@pytest.mark.parametrize("section", ["tasks", "appliances"])
def test_a_planned_payload_is_always_a_complete_record(section):
    """The applier writes a payload into the store verbatim, so a fragment corrupts it.

    An update is built by merging, and it is the *merged record* that must be planned
    — never the updates that produced it. Handing the applier a bare updates mapping
    replaced a whole appliance with a fragment that had no ``id``, and the next device
    reconcile tripped over it (``KeyError: 'id'``). Nothing in the plan's own shape
    said that was wrong, so this asks the question directly, for both sections and for
    both actions.
    """
    stored_task = _task(external_id="k")
    stored_asset = tr.assets_model.build_asset(
        {"name": "Furnace", "external_id": "k"}, now=NOW
    )
    document = _doc(
        tasks=[
            {"external_id": "k", "name": "Updated task"},
            {"external_id": "fresh-task", "name": "New task"},
        ],
        appliances=[
            {"external_id": "k", "name": "Updated appliance"},
            {"external_id": "fresh-appliance", "name": "New appliance"},
        ],
    )
    plan = _plan(
        document,
        tasks={stored_task["id"]: stored_task},
        assets={stored_asset["id"]: stored_asset},
    )
    assert plan.ok, _errors(plan)
    planned = plan.for_section(section)
    assert {r.action for r in planned} == {"create", "update"}
    for record in planned:
        # The id the store will file it under has to be *in* the record, or the
        # record and its key disagree the moment anything reads the store back.
        assert record.payload.get("id") == record.record_id, record.action
        assert record.payload.get("name"), record.action
        assert "created" in record.payload, record.action


def test_an_appliance_update_keeps_the_fields_the_document_left_out():
    stored = tr.assets_model.build_asset(
        {
            "name": "Furnace",
            "external_id": "furnace",
            "manufacturer": "Carrier",
            "serial_number": "1234",
        },
        now=NOW,
    )
    plan = _plan(
        _doc(appliances=[{"external_id": "furnace", "name": "Furnace (renamed)"}]),
        assets={stored["id"]: stored},
    )
    payload = plan.records[0].payload
    assert payload["name"] == "Furnace (renamed)"
    assert payload["manufacturer"] == "Carrier"
    assert payload["serial_number"] == "1234"


# ── Nested appliances ────────────────────────────────────────────────────────


def test_a_child_appliance_names_its_parent_from_the_same_document():
    # A nested tree has to survive as a tree. Without resolution the author's own
    # parent key would ride through as an id, and the store's link cleanup would
    # quietly null it on the next load — losing the tree with nothing said.
    plan = _plan(
        _doc(
            appliances=[
                {"external_id": "hvac", "name": "HVAC"},
                {
                    "external_id": "furnace",
                    "name": "Furnace",
                    "parent_asset_id": "hvac",
                },
            ]
        )
    )
    assert plan.ok, _errors(plan)
    parent, child = plan.records
    assert child.payload["parent_asset_id"] == parent.record_id


def test_a_child_appliance_can_name_a_parent_already_in_home_keeper():
    stored = tr.assets_model.build_asset(
        {"name": "HVAC", "external_id": "hvac"}, now=NOW
    )
    plan = _plan(
        _doc(appliances=[{"name": "Furnace", "parent_asset_id": "hvac"}]),
        assets={stored["id"]: stored},
    )
    assert plan.records[0].payload["parent_asset_id"] == stored["id"]


def test_a_parent_nobody_has_is_refused_rather_than_silently_dropped():
    plan = _plan(_doc(appliances=[{"name": "Furnace", "parent_asset_id": "hvac"}]))
    assert not plan.ok
    assert "List the parent before its children" in _errors(plan)[0]


def _stored_assets(*names) -> dict:
    built = [
        tr.assets_model.build_asset({"name": n.title(), "external_id": n}, now=NOW)
        for n in names
    ]
    return {a["id"]: a for a in built}


def test_an_appliance_cannot_be_made_its_own_parent():
    # Every other write path refuses this through `store._validate_parent`, and an
    # import writes built records straight in — so without the check it is the one
    # way to put a loop in the store.
    stored = _stored_assets("boiler")
    plan = _plan(
        _doc(appliances=[{"external_id": "boiler", "parent_asset_id": "boiler"}]),
        assets=stored,
    )
    assert not plan.ok
    assert "would sit under itself" in _errors(plan)[0]
    assert plan.records == ()


def test_two_appliances_cannot_be_made_each_others_parent():
    # The pair is what is wrong, not either edge: taken one at a time each looks
    # harmless, which is why this is judged against the projected graph.
    stored = _stored_assets("boiler", "pump")
    plan = _plan(
        _doc(
            appliances=[
                {"external_id": "boiler", "parent_asset_id": "pump"},
                {"external_id": "pump", "parent_asset_id": "boiler"},
            ]
        ),
        assets=stored,
    )
    assert not plan.ok
    # Both ends are named, because changing either one opens the loop.
    assert len(_errors(plan)) == 2
    assert plan.records == ()


def test_a_loop_closed_through_an_appliance_the_document_leaves_alone():
    # The document moves one appliance; the rest of the chain is already stored.
    # Nothing in this document is wrong on its own.
    stored = _stored_assets("hvac", "furnace")
    hvac, furnace = (a for a in stored.values())
    furnace["parent_asset_id"] = hvac["id"]
    plan = _plan(
        _doc(appliances=[{"external_id": "hvac", "parent_asset_id": "furnace"}]),
        assets=stored,
    )
    assert not plan.ok
    assert "would sit under itself" in _errors(plan)[0]


def test_a_parent_loop_problem_points_at_the_parent_key():
    stored = _stored_assets("boiler")
    plan = _plan(
        _doc(appliances=[{"external_id": "boiler", "parent_asset_id": "boiler"}]),
        assets=stored,
    )
    assert _only(plan)["path"] == "appliances[0].parent_asset_id"


def test_a_loop_takes_the_tasks_that_named_that_appliance_down_with_it():
    # A rejected appliance stops being something a task can attach to. The task is
    # refused in its own right rather than planned with nothing to attach to, so the
    # preview never shows a task landing on an appliance that will not be written.
    stored = _stored_assets("boiler")
    plan = _plan(
        _doc(
            appliances=[{"external_id": "boiler", "parent_asset_id": "boiler"}],
            tasks=[{"name": "Flush it", "appliance": "boiler"}],
        ),
        assets=stored,
    )
    assert not plan.ok
    assert plan.records == ()
    assert [p.path for p in plan.problems] == [
        "appliances[0].parent_asset_id",
        "tasks[0].appliance",
    ]


def test_nesting_that_forms_no_loop_is_left_alone():
    stored = _stored_assets("hvac")
    plan = _plan(
        _doc(
            appliances=[
                {"name": "Furnace", "parent_asset_id": "hvac"},
                {"name": "Burner", "parent_asset_id": "Furnace"},
            ]
        ),
        assets=stored,
    )
    assert plan.ok, _errors(plan)
    assert len(plan.records) == 2


# ── A problem says *where*, not just what ────────────────────────────────────
#
# Every problem carries a section, an index and a path, and the panel draws all
# three: the path is what tells somebody which record of two hundred to open.
# Asserting only the message leaves them free to be wrong, which is how a report
# ends up pointing at `tasks[0]` for a fault in `tasks[57]`.


def _only(plan) -> dict:
    (problem,) = plan.problems
    return problem.as_dict()


def test_a_task_problem_points_at_the_record_it_came_from():
    plan = _plan(
        _doc(
            tasks=[{"name": "Fine"}, {"name": "Fine too"}, {"name": "", "interval": 1}]
        )
    )
    assert _only(plan) == {
        "section": "tasks",
        "index": 2,
        "path": "tasks[2]",
        "message": "missing required field: 'name'",
        "severity": "error",
    }


def test_an_appliance_problem_points_at_the_record_it_came_from():
    plan = _plan(_doc(appliances=[{"name": "Fine"}, {"name": "", "kind": "virtual"}]))
    problem = _only(plan)
    assert (problem["section"], problem["index"], problem["path"]) == (
        "appliances",
        1,
        "appliances[1]",
    )
    assert problem["severity"] == "error"


def test_an_unknown_field_warning_names_the_field_in_its_path():
    plan = _plan(_doc(tasks=[{"name": "T"}, {"name": "T2", "priority": "high"}]))
    assert _only(plan) == {
        "section": "tasks",
        "index": 1,
        "path": "tasks[1].priority",
        "message": '"priority" is not a field this version of Home Keeper reads, so '
        "it was ignored",
        "severity": "warning",
    }


def test_an_unknown_section_warning_names_the_section():
    plan = _plan(_doc(declarative_companions=[]))
    assert _only(plan) == {
        "section": "declarative_companions",
        "index": None,
        "path": "declarative_companions",
        "message": '"declarative_companions" is not a section this version of Home '
        "Keeper reads, so it was left alone",
        "severity": "warning",
    }


def test_a_section_that_is_not_a_list_says_which_section():
    plan = _plan(_doc(tasks={"name": "not a list"}))
    assert _only(plan) == {
        "section": "tasks",
        "index": None,
        "path": "tasks",
        "message": '"tasks" must be a list',
        "severity": "error",
    }


def test_a_record_that_is_not_a_mapping_says_which_one():
    plan = _plan(_doc(tasks=[{"name": "T"}, "just a string"]))
    problem = _only(plan)
    assert (problem["section"], problem["index"], problem["path"]) == (
        "tasks",
        1,
        "tasks[1]",
    )
    assert problem["message"] == "each record must be a mapping"


def test_the_record_cap_problem_names_the_section_and_the_limit():
    plan = _plan(_doc(tasks=[{"name": f"T{i}"} for i in range(2001)]))
    assert _only(plan) == {
        "section": "tasks",
        "index": None,
        "path": "tasks",
        "message": '"tasks" has 2001 records; at most 2000 can be imported at once. '
        "Split the document.",
        "severity": "error",
    }


def test_a_history_that_is_not_a_list_says_so_at_its_own_path():
    plan = _plan(_doc(tasks=[{"name": "T", "history": "2026-03-04"}]))
    assert _only(plan) == {
        "section": "tasks",
        "index": 0,
        "path": "tasks[0].history",
        "message": '"history" must be a list',
        "severity": "error",
    }


def test_a_history_entry_with_no_date_says_which_entry():
    plan = _plan(
        _doc(tasks=[{"name": "T", "history": [{"completed_at": "2026-01-01"}, {}]}])
    )
    assert _only(plan) == {
        "section": "tasks",
        "index": 0,
        "path": "tasks[0].history[1]",
        "message": 'each entry needs a "completed_at" date',
        "severity": "error",
    }


def test_a_skip_entry_with_no_date_names_the_skip_key():
    plan = _plan(_doc(tasks=[{"name": "T", "skips": [{"note": "no date"}]}]))
    problem = _only(plan)
    assert problem["path"] == "tasks[0].skips[0]"
    assert problem["message"] == 'each entry needs a "skipped_at" date'


def test_an_envelope_problem_is_attributed_to_the_envelope():
    plan = _plan({"tasks": []})
    assert _only(plan) == {
        "section": "home_keeper",
        "index": None,
        "path": "home_keeper",
        "message": 'the document needs a "home_keeper" block naming its format',
        "severity": "error",
    }


def test_a_reserved_source_problem_points_at_the_source_key():
    plan = _plan(_doc(tasks=[{"name": "T", "source": {"buy": {"asset_id": "a"}}}]))
    problem = _only(plan)
    assert problem["path"] == "tasks[0].source"
    assert problem["index"] == 0


def test_a_managed_by_problem_points_at_the_managed_by_key():
    plan = _plan(_doc(tasks=[{"name": "T", "managed_by": {"integration": "x"}}]))
    assert _only(plan)["path"] == "tasks[0].managed_by"


def test_a_source_home_keeper_does_not_reserve_is_carried_through():
    # Only the *reserved* namespaces are refused. An integration's own opaque
    # provenance is exactly what `source` is for, and a check that tested
    # "has any source at all" would reject it.
    plan = _plan(_doc(tasks=[{"name": "T", "source": {"pawsistant": {"pet": "7"}}}]))
    assert plan.ok, _errors(plan)
    assert plan.records[0].payload["source"] == {"pawsistant": {"pet": "7"}}


def test_a_source_that_is_not_a_mapping_is_refused_rather_than_stored():
    # An import builds records without going through the service schemas, which are
    # what types this `dict` everywhere else. A plausible hand-written `source: part`
    # would otherwise be stored verbatim and break `store.async_repoint_device_ids`
    # much later, with nothing to connect the crash to the document that caused it.
    plan = _plan(_doc(tasks=[{"name": "T", "source": "part"}]))
    assert not plan.ok
    assert _errors(plan) == ["source must be a mapping"]
    assert plan.records == ()


def test_an_ambiguous_name_problem_points_at_the_record():
    one, two = _task(), _task()
    plan = _plan(
        _doc(tasks=[{"name": "Furnace filter"}]),
        tasks={one["id"]: one, two["id"]: two},
    )
    problem = _only(plan)
    assert (problem["section"], problem["index"], problem["path"]) == (
        "tasks",
        0,
        "tasks[0]",
    )
    assert one["id"] in problem["message"] and two["id"] in problem["message"]


def test_an_ambiguous_appliance_name_problem_points_at_the_record():
    one = tr.assets_model.build_asset({"name": "Furnace"}, now=NOW)
    two = tr.assets_model.build_asset({"name": "Furnace"}, now=NOW)
    plan = _plan(
        _doc(appliances=[{"name": "Furnace"}]),
        assets={one["id"]: one, two["id"]: two},
    )
    problem = _only(plan)
    assert problem["section"] == "appliances"
    assert "matches several appliances" in problem["message"]


def test_a_missing_appliance_problem_points_at_the_appliance_key():
    plan = _plan(_doc(tasks=[{"name": "T", "appliance": "Boiler"}]))
    assert _only(plan)["path"] == "tasks[0].appliance"


def test_a_missing_parent_problem_points_at_the_parent_key():
    plan = _plan(_doc(appliances=[{"name": "F", "parent_asset_id": "nope"}]))
    assert _only(plan)["path"] == "appliances[0].parent_asset_id"


def test_a_stale_device_warning_points_at_the_device_key():
    plan = _plan(
        _doc(tasks=[{"name": "T", "device_id": "dev_elsewhere"}]),
        device_ids=frozenset({"dev_here"}),
    )
    assert _only(plan) == {
        "section": "tasks",
        "index": 0,
        "path": "tasks[0].device_id",
        "message": 'no device "dev_elsewhere" exists here, so the task was imported '
        "without an appliance. Name the appliance instead.",
        "severity": "warning",
    }


# ── The exported record's exact shape ────────────────────────────────────────


def test_an_exported_appliance_carries_every_field_under_its_own_name():
    asset = tr.assets_model.build_asset(
        {
            "name": "Furnace",
            "external_id": "centriq-4711",
            "manufacturer": "Carrier",
            "model": "59TP6A",
            "serial_number": "1234",
            "notes": "Installed by ABC.",
            "icon": "mdi:fire",
            "cost": 4200,
            "area_id": "area_base",
            "parts": [{"name": "Filter"}],
            "metadata": [{"type": "text", "label": "Breaker", "value": "B14"}],
        },
        now=NOW,
    )
    asset["device_id"] = "dev_furnace"
    asset["archived_at"] = NOW.isoformat()
    record = tr.build_document(
        [], [asset], area_names={"area_base": "Basement"}, now=NOW
    )["appliances"][0]

    assert record["id"] == asset["id"]
    assert record["external_id"] == "centriq-4711"
    assert record["name"] == "Furnace"
    assert record["manufacturer"] == "Carrier"
    assert record["model"] == "59TP6A"
    assert record["serial_number"] == "1234"
    assert record["notes"] == "Installed by ABC."
    assert record["icon"] == "mdi:fire"
    assert record["cost"] == 4200
    assert record["area"] == "Basement"
    assert record["area_id"] == "area_base"
    assert record["device_id"] == "dev_furnace"
    assert record["archived"] is True
    assert [p["name"] for p in record["parts"]] == ["Filter"]
    assert [m["label"] for m in record["metadata"]] == ["Breaker"]
    # The raw timestamp is re-shaped as the boolean, not carried as well.
    assert "archived_at" not in record
    # Registry snapshots of *this* install's device never travel.
    assert "identifiers" not in record and "connections" not in record


def test_an_unarchived_appliance_says_nothing_about_archiving():
    asset = tr.assets_model.build_asset({"name": "Furnace"}, now=NOW)
    record = tr.build_document([], [asset], now=NOW)["appliances"][0]
    assert "archived" not in record


def test_an_appliance_with_no_area_omits_both_area_keys():
    asset = tr.assets_model.build_asset({"name": "Furnace"}, now=NOW)
    record = tr.build_document([], [asset], now=NOW)["appliances"][0]
    assert "area" not in record and "area_id" not in record


def test_an_area_with_no_name_falls_back_to_its_id():
    # A task can outlive the area it named. Emitting the bare id keeps the record
    # honest rather than dropping the attachment silently.
    task = _task()
    task["area_id"] = "area_gone"
    record = tr.build_document([task], [], area_names={}, now=NOW)["tasks"][0]
    assert record["area"] == "area_gone"


def test_an_exported_task_names_its_appliance_by_name_when_it_has_no_key():
    asset = tr.assets_model.build_asset({"name": "Furnace"}, now=NOW)
    asset["device_id"] = "dev_furnace"
    task = _task()
    task["device_id"] = "dev_furnace"
    record = tr.build_document([task], [asset], now=NOW)["tasks"][0]
    assert record["appliance"] == "Furnace"


def test_history_entries_are_re_keyed_for_the_document():
    task = _task()
    tr.recurrence.apply_completion(
        task, datetime(2026, 3, 4, 9, tzinfo=TZ), now=NOW, metadata={"note": "n"}
    )
    tr.recurrence.record_skip(task, datetime(2026, 4, 1, 9, tzinfo=TZ))
    record = tr.build_document([task], [], now=NOW)["tasks"][0]
    assert record["history"][0]["completed_at"].startswith("2026-03-04")
    assert record["history"][0]["note"] == "n"
    assert record["skips"][0]["skipped_at"].startswith("2026-04-01")
    # `ts` is the storage key; the document uses the service's vocabulary.
    assert "ts" not in record["history"][0]


@pytest.mark.parametrize("unit", ["km", None])
def test_a_reading_and_its_unit_survive_the_round_trip(unit):
    # #598: the reading belongs to the entry, so a file with no unit keeps it too.
    task = tr.models.build_task({"name": "Oil change", "reading_unit": unit}, now=NOW)
    when = datetime(2026, 3, 4, 9, tzinfo=TZ)
    tr.recurrence.apply_completion(task, when, now=NOW, metadata={"reading": 84210.5})
    tr.recurrence.record_skip(task, when + timedelta(days=9), metadata={"reading": 0.0})

    document = tr.build_document([task], [], now=NOW)
    assert document["tasks"][0].get("reading_unit") == unit
    plan = _plan(document)

    assert plan.problems == ()
    imported = plan.records[0].payload
    assert imported["reading_unit"] == unit
    assert [e["reading"] for e in imported["completions"]] == [84210.5]
    assert [e["reading"] for e in imported["skips"]] == [0.0]
    assert imported["next_due"] == task["next_due"]


def test_the_export_counts_only_uploaded_files_as_skipped():
    asset = tr.assets_model.build_asset({"name": "Furnace"}, now=NOW)
    asset["documents"] = [
        {"id": "d1", "kind": "link", "name": "M", "url": "https://example.com/m"},
    ]
    assert "skipped" not in tr.build_document([], [asset], now=NOW)["home_keeper"]


def test_the_yaml_form_keeps_non_ascii_readable_and_the_document_order():
    document = {"home_keeper": {"format": 1}, "tasks": [{"name": "Cambiar filtro ñ"}]}
    text = tr.document_to_yaml(document)
    # Not \\u00f1 escapes: somebody has to read and edit this file.
    assert "ñ" in text
    # Envelope first, as written — sorting the keys would bury it mid-file.
    assert text.index("home_keeper") < text.index("tasks")


def test_the_yaml_form_indents_a_record_under_the_section_that_holds_it():
    text = tr.document_to_yaml({"home_keeper": {"format": 1}, "tasks": [{"name": "F"}]})
    # PyYAML's own default puts the dash in the first column, which reads as though
    # the record were a sibling of the section rather than one of its items.
    assert "\ntasks:\n  - name: F" in text


def test_the_yaml_form_writes_a_multi_line_note_as_a_block():
    text = tr.document_to_yaml({"tasks": [{"notes": "First line.\n\nThird line."}]})
    # The alternative is a quoted scalar with the blank line folded away, which is
    # unreadable for the markdown notes a task actually holds.
    assert "notes: |-" in text
    assert "\n      First line." in text


def test_the_yaml_form_repeats_a_shared_record_rather_than_pointing_at_it():
    shared = {"name": "F"}
    text = tr.document_to_yaml({"tasks": [shared, shared]})
    # A YAML anchor would be unreadable by our own loader, which refuses one. Two
    # references to one dict is not a thing an export can produce today, but it is a
    # thing a caller could hand ``document_to_yaml`` directly.
    assert "&" not in text and "*" not in text
    assert text.count("name: F") == 2


@pytest.mark.parametrize(
    "value",
    ["2026-03-04", "2026-01-15T09:00:00", "no", "on", "123", "null", "1.0"],
    ids=["date", "datetime", "norway", "on", "digits", "null", "float"],
)
def test_a_string_that_looks_like_another_type_survives_the_round_trip(value):
    """The export quotes what it must, so no reader has to guess.

    Every one of these is a plain scalar YAML would resolve to a date, a bool, an int
    or None. PyYAML's emitter checks each against its own resolvers and quotes it, so
    a task named ``no`` comes back a string rather than ``False``.
    """
    document = {"home_keeper": {"format": 1}, "tasks": [{"name": value}]}
    assert tr.parse_document(tr.document_to_yaml(document)) == document


def test_a_bare_date_a_person_typed_is_read_as_text():
    """A hand-written file is not quoted, and must still mean what it says.

    Stock ``SafeLoader`` returns ``datetime.date(2026, 3, 4)`` here, which reaches
    ``datetime.fromisoformat`` as a non-string and raises, and which the store cannot
    write. Dropping the implicit timestamp resolver is what keeps this text.
    """
    parsed = tr.parse_document("a: 2026-03-04\nb: 2026-01-15T09:00:00\n")
    assert parsed == {"a": "2026-03-04", "b": "2026-01-15T09:00:00"}


def test_a_bare_yes_or_no_a_person_typed_is_still_a_boolean():
    """The other half of the dialect, stated so it cannot be dropped by accident.

    Home Assistant's own loader reads ``no`` as false and people write Home Assistant
    YAML every day. Making it the string ``"no"`` would leave ``enabled: no`` truthy,
    which fails in the more surprising direction.
    """
    assert tr.parse_document("enabled: no\narchived: on\n") == {
        "enabled": False,
        "archived": True,
    }


def test_json_still_reads_because_yaml_is_a_superset_of_it():
    document = tr.parse_document('{"home_keeper": {"format": 1}, "tasks": []}')
    assert document == {"home_keeper": {"format": 1}, "tasks": []}


def test_a_syntax_error_names_the_line_and_the_column():
    with pytest.raises(tr.DocumentSyntaxError) as caught:
        tr.parse_document("tasks:\n  - name: A\n   bad: B\n")
    problem = caught.value.as_problem()
    # 1-based, because that is what the editor showing the file counts in.
    assert caught.value.line == 3
    assert problem.path == "line 3, column 4"
    assert problem.severity == "error"
    assert "not valid YAML" in problem.message


def test_a_syntax_error_with_no_mark_still_reports_a_problem():
    error = tr.DocumentSyntaxError("broken", line=None, column=None)
    assert error.as_problem().path == "home_keeper"


def test_an_anchor_is_refused_because_expanding_one_is_the_attack():
    """A billion-laughs bomb is pure alias expansion.

    ``MAX_IMPORT_RECORDS`` cannot see it: by the time there are records to count, the
    document has already been expanded in memory. The format has never used an anchor,
    so refusing one costs nothing and closes the hole outright.
    """
    bomb = "a: &x [1, 1]\nb: &y [*x, *x]\nc: [*y, *y]\n"
    with pytest.raises(tr.DocumentSyntaxError) as caught:
        tr.parse_document(bomb)
    assert "anchor or an alias" in caught.value.message


def test_a_deeply_nested_document_is_refused_rather_than_crashing_the_handler():
    """``RecursionError`` is a ``RuntimeError``, not a ``yaml.YAMLError``.

    PyYAML parses by recursive descent, so nested flow collections exhaust the stack.
    Catching only ``YAMLError`` would let that escape into the websocket handler.
    """
    with pytest.raises(tr.DocumentSyntaxError):
        tr.parse_document("a: " + "[" * 40000 + "]" * 40000)


def test_a_document_over_the_byte_cap_is_refused_before_it_is_parsed():
    at_cap = "#" + "x" * (tr.MAX_IMPORT_BYTES - 2) + "\n"
    assert len(at_cap.encode()) == tr.MAX_IMPORT_BYTES
    assert tr.parse_document(at_cap) is None
    with pytest.raises(tr.DocumentSyntaxError) as caught:
        tr.parse_document(at_cap + "x")
    assert caught.value.line is None
    assert "larger than" in caught.value.message


def test_the_byte_cap_counts_bytes_and_not_characters():
    """A multi-byte character costs what it costs on the wire.

    ``len(text)`` would let a document of astral characters through at four times the
    intended size, which is the whole point of having a cap.
    """
    over = "#" + "é" * tr.MAX_IMPORT_BYTES
    assert len(over) < tr.MAX_IMPORT_BYTES * 2
    with pytest.raises(tr.DocumentSyntaxError):
        tr.parse_document(over)


def test_plan_import_reads_text_as_well_as_a_mapping():
    document = _doc(tasks=[{"name": "Furnace filter", "interval": 1, "unit": "months"}])
    from_mapping = _plan(document)
    from_text = _plan(tr.document_to_yaml(document))
    assert from_text.ok and from_mapping.ok

    def without_the_new_id(plan):
        # A created record claims a fresh uuid on each pass, so that one key differs
        # between two runs of the same document and says nothing about the parser.
        return [
            {k: v for k, v in r.as_dict().items() if k != "id"} for r in plan.records
        ]

    assert without_the_new_id(from_text) == without_the_new_id(from_mapping)
    assert from_text.records[0].payload["name"] == "Furnace filter"


def test_unreadable_text_is_reported_as_a_problem_rather_than_raised():
    plan = _plan("tasks:\n  - name: A\n   bad: B\n")
    assert not plan.ok
    assert len(plan.problems) == 1
    assert plan.problems[0].path.startswith("line ")


def test_text_that_reads_as_a_list_is_refused_by_the_one_mapping_rule():
    plan = _plan("- name: A\n")
    assert [p.message for p in plan.problems] == ["the document must be a mapping"]


# ── Guard-rail details ───────────────────────────────────────────────────────


def test_a_bare_id_that_is_not_a_uuid_is_replaced_rather_than_stored():
    # The id keys the store, so a value that is not one would be a record nobody
    # can address. Minting a fresh one keeps the import going.
    plan = _plan(_doc(tasks=[{"id": "not-a-uuid", "name": "T"}]))
    assert plan.records[0].record_id != "not-a-uuid"
    assert plan.records[0].payload["id"] == plan.records[0].record_id


def test_two_new_records_stating_the_same_id_do_not_both_take_it():
    same = "11111111-2222-3333-4444-555555555555"
    plan = _plan(_doc(tasks=[{"id": same, "name": "One"}, {"id": same, "name": "Two"}]))
    first, second = plan.records
    assert first.record_id == same
    assert second.record_id != same


def test_an_area_named_by_its_own_id_resolves_to_itself():
    plan = _plan(
        _doc(tasks=[{"name": "T", "area": "area_base"}]),
        area_ids={"Basement": "area_base"},
    )
    assert plan.records[0].payload["area_id"] == "area_base"


def test_an_area_name_match_ignores_case_and_spaces():
    plan = _plan(
        _doc(tasks=[{"name": "T", "area": "  basement  "}]),
        area_ids={"Basement": "area_base"},
    )
    assert plan.records[0].payload["area_id"] == "area_base"


def test_an_area_id_beats_an_area_name_that_disagrees_with_it():
    plan = _plan(
        _doc(tasks=[{"name": "T", "area": "Kitchen", "area_id": "area_base"}]),
        area_ids={"Basement": "area_base", "Kitchen": "area_kitchen"},
    )
    assert plan.records[0].payload["area_id"] == "area_base"


def test_an_appliance_reference_can_be_the_stored_appliances_own_id():
    stored = tr.assets_model.build_asset({"name": "Furnace"}, now=NOW)
    stored["device_id"] = "dev_furnace"
    plan = _plan(
        _doc(tasks=[{"name": "T", "appliance": stored["id"]}]),
        assets={stored["id"]: stored},
    )
    assert plan.records[0].payload["device_id"] == "dev_furnace"


def test_a_stored_appliance_with_no_device_is_not_a_usable_reference():
    # An unprovisioned appliance has no device for a task to hang on, so naming it
    # is an error rather than a task quietly imported unattached.
    stored = tr.assets_model.build_asset({"name": "Furnace"}, now=NOW)
    plan = _plan(
        _doc(tasks=[{"name": "T", "appliance": "Furnace"}]),
        assets={stored["id"]: stored},
    )
    assert not plan.ok


def test_planned_asset_id_only_answers_for_its_own_placeholder():
    assert tr.planned_asset_id("dev_real") is None
    assert tr.planned_asset_id(None) is None


def test_a_parent_can_be_named_by_the_stored_appliances_id():
    stored = tr.assets_model.build_asset({"name": "HVAC"}, now=NOW)
    plan = _plan(
        _doc(appliances=[{"name": "Furnace", "parent_asset_id": stored["id"]}]),
        assets={stored["id"]: stored},
    )
    assert plan.records[0].payload["parent_asset_id"] == stored["id"]


# ── One external_id names one record ─────────────────────────────────────────
#
# Found by exploratory testing: each of these imported cleanly, and the damage only
# showed on the *next* run of the same document, where two stored records answered to
# one key and every import failed with "matches several" until somebody edited the
# store by hand. ``external_id`` exists so a migration script can be run twice, so the
# run that breaks the second run is the one to refuse.


def test_two_new_tasks_cannot_claim_one_external_id():
    plan = _plan(
        _doc(
            tasks=[
                {"name": "A", "external_id": "same"},
                {"name": "B", "external_id": "same"},
            ]
        )
    )
    assert not plan.ok
    assert plan.records == ()
    assert len(_errors(plan)) == 2
    # The whole message, because every part of it is the fix: the key, both places,
    # and the rule that explains why either one is wrong.
    assert _errors(plan)[0] == (
        '"same" is the external_id of 2 records in this document (tasks[0], '
        "tasks[1]). An external_id names one record, so give each of these one of "
        "its own."
    )
    assert {p.path for p in plan.problems} == {
        "tasks[0].external_id",
        "tasks[1].external_id",
    }
    # The section and the index are what the panel groups a problem row by.
    assert {p.section for p in plan.problems} == {"tasks"}
    assert sorted(p.index for p in plan.problems) == [0, 1]


def test_a_second_record_cannot_claim_the_external_id_of_the_one_just_updated():
    # The subtler half: record 0 upserts onto the stored task by its key, and record 1
    # is a *create* carrying the same key. Neither looks wrong on its own, and the
    # result is the same pair of records sharing one key.
    stored = _task(external_id="k")
    plan = _plan(
        _doc(
            tasks=[
                {"name": "First", "external_id": "k"},
                {"name": "Second", "external_id": "k"},
            ]
        ),
        tasks={stored["id"]: stored},
    )
    assert not plan.ok
    assert plan.records == ()


def test_two_new_appliances_cannot_claim_one_external_id():
    plan = _plan(
        _doc(
            appliances=[
                {"name": "A", "external_id": "same"},
                {"name": "B", "external_id": "same"},
            ]
        )
    )
    assert not plan.ok
    assert plan.records == ()
    assert '"same" is the external_id of 2 records' in _errors(plan)[0]


def test_a_clashing_appliance_takes_its_children_out_of_the_plan_with_it():
    # A dropped appliance must not leave a task or a child pointing at it, the same way
    # a looping parent does not.
    plan = _plan(
        _doc(
            appliances=[
                {"name": "A", "external_id": "dup"},
                {"name": "B", "external_id": "dup"},
            ],
            tasks=[{"name": "T", "appliance": "dup"}],
        )
    )
    assert not plan.ok
    assert [r.section for r in plan.records] == []


def test_three_records_sharing_one_external_id_all_say_so():
    plan = _plan(_doc(tasks=[{"name": n, "external_id": "s"} for n in ("A", "B", "C")]))
    assert len(_errors(plan)) == 3
    assert "of 3 records" in _errors(plan)[0]


def test_a_shared_key_is_allowed_when_every_record_states_its_own_id():
    """The exemption, and why it exists.

    A store can already hold two tasks under one ``external_id`` — nothing upstream
    makes the key unique. An export writes an ``id`` on every record, so re-importing
    one matches on step 1 and never reaches the key. Refusing the group outright made
    that export impossible to import, which breaks restoring a backup. Found by
    ``test_transfer_properties.py``, which generated exactly that store.
    """
    plan = _plan(
        _doc(
            tasks=[
                {
                    "id": "0198e7c0-0000-4000-8000-00000000000a",
                    "name": "A",
                    "external_id": "k",
                },
                {
                    "id": "0198e7c0-0000-4000-8000-00000000000b",
                    "name": "B",
                    "external_id": "k",
                },
            ]
        )
    )
    assert plan.ok, _errors(plan)
    assert [r.record_id for r in plan.records] == [
        "0198e7c0-0000-4000-8000-00000000000a",
        "0198e7c0-0000-4000-8000-00000000000b",
    ]


def test_one_record_without_an_id_is_enough_to_refuse_the_group():
    # The mixed case: the record with an id would be found again, the one without it
    # would not, so the group still has a member that falls through to the key.
    plan = _plan(
        _doc(
            tasks=[
                {
                    "id": "0198e7c0-0000-4000-8000-00000000000a",
                    "name": "A",
                    "external_id": "k",
                },
                {"name": "B", "external_id": "k"},
            ]
        )
    )
    assert not plan.ok
    assert '"k" is the external_id of 2 records' in _errors(plan)[0]


def test_an_id_that_is_not_a_uuid_does_not_earn_the_exemption():
    # `_claim_id` only keeps a stated id when it is a well-formed uuid; anything else
    # gets a fresh one the document does not carry, so the key is the only way back.
    plan = _plan(
        _doc(
            tasks=[
                {"id": "not-a-uuid", "name": "A", "external_id": "k"},
                {"id": "also-not", "name": "B", "external_id": "k"},
            ]
        )
    )
    assert not plan.ok


def test_an_export_of_a_store_with_a_shared_key_still_imports():
    # The property, said as a case: two stored tasks under one key, out and back.
    first = _task(external_id="k")
    second = _task(name="Second", external_id="k")
    document = tr.build_document([first, second], [], area_names={}, now=NOW)
    plan = _plan(tr.document_to_yaml(document))
    assert plan.ok, _errors(plan)
    assert len(plan.records) == 2


def test_two_separate_collisions_are_both_reported():
    # Four records, two clashing pairs. The scan has to carry on past the first pair:
    # stopping there would report half the document and leave the rest to fail on the
    # next run, which is the failure this check exists to end.
    plan = _plan(
        _doc(
            tasks=[
                {"name": "A", "external_id": "one"},
                {"name": "B", "external_id": "one"},
                {"name": "C", "external_id": "two"},
                {"name": "D", "external_id": "two"},
            ]
        )
    )
    assert not plan.ok
    assert len(_errors(plan)) == 4
    assert {p.path for p in plan.problems} == {
        f"tasks[{i}].external_id" for i in range(4)
    }
    assert sum('"two"' in m for m in _errors(plan)) == 2


def test_distinct_external_ids_are_left_alone():
    plan = _plan(
        _doc(
            tasks=[{"name": "A", "external_id": "a"}, {"name": "B", "external_id": "b"}]
        )
    )
    assert plan.ok
    assert len(plan.records) == 2
    assert plan.problems == ()


def test_records_with_no_external_id_are_not_a_collision():
    # The empty key is the common case — two unrelated records both omitting it must
    # not read as two records claiming "".
    plan = _plan(_doc(tasks=[{"name": "A"}, {"name": "B"}]))
    assert plan.ok
    assert len(plan.records) == 2


def test_one_record_per_external_id_survives_a_second_import():
    # The property the check exists to protect: run the same document twice and the
    # second run updates rather than failing.
    document = _doc(tasks=[{"name": "A", "external_id": "a"}])
    first = _plan(document)
    stored = {r.record_id: r.payload for r in first.records}
    second = _plan(document, tasks=stored)
    assert second.ok
    assert [r.action for r in second.records] == ["update"]
    assert second.records[0].matched_by == "external_id"


# ── A dropped field inside a history entry is named too ──────────────────────


def test_an_unknown_key_in_a_history_entry_is_a_named_warning():
    # The record-level rule applied one level down. A spreadsheet migration writing
    # `notes` for `note` used to lose the column in silence, on the one import whose
    # whole purpose was to carry it.
    plan = _plan(
        _doc(
            tasks=[
                {
                    "name": "T",
                    "history": [{"completed_at": "2026-03-04", "notes": "MERV 13"}],
                }
            ]
        )
    )
    assert plan.ok
    assert _errors(plan) == []
    assert _warnings(plan) == [
        '"notes" is not a field this version of Home Keeper reads, so it was ignored'
    ]
    assert plan.problems[0].path == "tasks[0].history[0].notes"
    assert plan.problems[0].section == "tasks"
    assert plan.problems[0].index == 0
    # And the entry still lands — it is a warning, not a rejection.
    assert plan.records[0].payload["completions"][0].get("note") is None
    assert len(plan.records[0].payload["completions"]) == 1


def test_an_unknown_key_in_a_skip_entry_is_a_named_warning():
    plan = _plan(
        _doc(
            tasks=[
                {"name": "T", "skips": [{"skipped_at": "2026-03-04", "reason": "Away"}]}
            ]
        )
    )
    assert plan.ok
    assert plan.problems[0].path == "tasks[0].skips[0].reason"


def test_the_documented_history_fields_draw_no_warning():
    plan = _plan(
        _doc(
            tasks=[
                {
                    "name": "T",
                    "history": [
                        {
                            "completed_at": "2026-03-04",
                            "note": "MERV 13",
                            "cost": 24.5,
                            "who": "person.me",
                        }
                    ],
                }
            ]
        )
    )
    assert plan.ok
    assert plan.problems == ()


def test_every_entry_with_an_unknown_key_is_named_not_just_the_first():
    plan = _plan(
        _doc(
            tasks=[
                {
                    "name": "T",
                    "history": [
                        {"completed_at": "2026-03-04", "notes": "a"},
                        {"completed_at": "2026-04-04", "price": 1},
                    ],
                }
            ]
        )
    )
    assert plan.ok
    assert [p.path for p in plan.problems] == [
        "tasks[0].history[0].notes",
        "tasks[0].history[1].price",
    ]
    assert len(plan.records[0].payload["completions"]) == 2


def test_a_malformed_entry_names_itself_and_lets_the_next_one_be_checked_too():
    # Two bad entries, and the second must be reported as well — the loop moves on
    # from a rejected entry rather than abandoning the list.
    plan = _plan(
        _doc(
            tasks=[
                {
                    "name": "T",
                    "history": [
                        {"completed_at": "last spring"},
                        {"completed_at": ""},
                        {"completed_at": "2026-04-04", "bogus": 1},
                    ],
                }
            ]
        )
    )
    assert not plan.ok
    assert _errors(plan) == [
        '"last spring" is not a date. Use 2026-03-04, or a full timestamp.',
        'each entry needs a "completed_at" date',
    ]
    assert [p.section for p in plan.problems] == ["tasks"] * 3
    assert [p.index for p in plan.problems] == [0, 0, 0]
    # And the third entry was still reached, so the scan did not stop at the first.
    assert _warnings(plan) == [
        '"bogus" is not a field this version of Home Keeper reads, so it was ignored'
    ]


def test_the_position_of_the_offending_entry_is_in_the_path():
    plan = _plan(
        _doc(
            tasks=[
                {
                    "name": "T",
                    "history": [
                        {"completed_at": "2026-03-04"},
                        {"completed_at": "2026-04-04", "bogus": 1},
                    ],
                }
            ]
        )
    )
    assert plan.problems[0].path == "tasks[0].history[1].bogus"


# ── An area nobody has is reported, not assumed ──────────────────────────────


def test_an_area_name_that_matches_nothing_is_a_named_warning():
    # The name is still kept — the panel shows an unknown area id as its own text, so
    # the author's word for the room beats nothing. But the record is not attached to
    # any Home Assistant area, and only the warning says so.
    plan = _plan(_doc(tasks=[{"name": "T", "area": "Attic"}]), area_ids={})
    assert plan.ok
    assert plan.records[0].payload["area_id"] == "Attic"
    assert _warnings(plan) == [
        'no area called "Attic" exists here, so the record keeps the name as '
        "written. Create the area and set it again to attach it."
    ]
    assert plan.problems[0].path == "tasks[0].area"
    assert plan.problems[0].section == "tasks"
    assert plan.problems[0].index == 0


def test_an_area_that_resolves_draws_no_warning():
    plan = _plan(
        _doc(tasks=[{"name": "T", "area": "  basement "}]),
        area_ids={"Basement": "area_base"},
    )
    assert plan.ok
    assert plan.records[0].payload["area_id"] == "area_base"
    assert plan.problems == ()


def test_an_appliance_reports_an_unresolvable_area_the_same_way():
    plan = _plan(_doc(appliances=[{"name": "A", "area": "Attic"}]), area_ids={})
    assert plan.ok
    assert plan.problems[0].path == "appliances[0].area"
    assert plan.problems[0].section == "appliances"
    assert plan.problems[0].index == 0


def test_a_stated_area_id_on_this_install_is_kept_with_no_warning():
    # This keeps a same-install re-import silent.
    plan = _plan(
        _doc(tasks=[{"name": "T", "area_id": "area_base"}]),
        area_ids={"Basement": "area_base"},
    )
    assert plan.ok
    assert plan.problems == ()
    assert plan.records[0].payload["area_id"] == "area_base"


def test_without_an_area_registry_a_stated_area_id_is_kept():
    plan = _plan(_doc(tasks=[{"name": "T", "area_id": "area_base"}]))
    assert plan.problems == ()
    assert plan.records[0].payload["area_id"] == "area_base"


# ── The envelope, and what a syntax error says ───────────────────────────────


def test_a_format_that_is_not_a_number_says_what_to_write_instead():
    # `format: yes` is a YAML 1.1 boolean, and a bool is an int in Python, so `True`
    # used to pass for format 1. It is also not answered by "Update Home Keeper".
    plan = _plan({"home_keeper": {"format": True}, "tasks": [{"name": "T"}]})
    assert not plan.ok
    assert "is not a format number" in _errors(plan)[0]
    assert "Update Home Keeper" not in _errors(plan)[0]


def test_a_bare_yes_as_the_format_is_refused_through_the_parser_too():
    plan = _plan("home_keeper:\n  format: yes\n")
    assert not plan.ok
    assert "is not a format number" in _errors(plan)[0]


def test_an_alias_is_refused_without_advice_about_indentation():
    # The message used to end "Check the indentation." whatever the failure was, which
    # sent the reader of an anchor refusal to look at the one thing that was fine.
    plan = _plan("home_keeper: &a\n  format: 1\ntasks: *a\n")
    assert not plan.ok
    message = _errors(plan)[0]
    assert "cannot use an anchor or an alias" in message
    assert "indentation" not in message


def test_a_tab_indent_still_reports_a_line_and_a_column():
    plan = _plan("home_keeper:\n\tformat: 1\n")
    assert not plan.ok
    assert plan.problems[0].path == "line 2, column 1"


# ── A YAML boolean is not text ───────────────────────────────────────────────
#
# Found in a browser: a task written `name: no` imported clean and landed called
# "False". YAML 1.1 reads a bare no/yes/on/off as a boolean and the document's loader
# keeps that resolver on purpose (`enabled: no` has to mean false), so the fix belongs
# on the text fields, where `str()` was storing Python's repr. The published JSON
# Schema has always typed these `string`, so this is the code catching up with the
# contract rather than a new rule.


@pytest.mark.parametrize("written", ["no", "yes", "on", "off", "true", "false"])
def test_a_bare_yaml_boolean_is_refused_as_a_task_name(written):
    plan = _plan(f"home_keeper:\n  format: 1\ntasks:\n  - name: {written}\n")
    assert not plan.ok
    assert plan.records == ()
    # The whole sentence. It has to name the field *and* teach the fix, because the
    # file looks right to the person who wrote it: half a message is a message that
    # sends them back to the same line with nothing new to try.
    assert _errors(plan) == [
        "name must be text. YAML reads a bare yes, no, on and off as true or false, "
        "so put quotation marks around the value."
    ]


def test_the_same_word_in_quotation_marks_is_an_ordinary_name():
    plan = _plan('home_keeper:\n  format: 1\ntasks:\n  - name: "no"\n')
    assert plan.ok
    assert plan.records[0].payload["name"] == "no"


def test_a_task_name_is_never_stored_as_a_python_repr():
    # The specific damage: `str(False)` is "False", and that is what used to land.
    plan = _plan(_doc(tasks=[{"name": False}]))
    assert not plan.ok
    assert plan.records == ()


@pytest.mark.parametrize("field", ["notes", "external_id"])
def test_a_boolean_is_refused_in_the_other_task_text_fields(field):
    plan = _plan(_doc(tasks=[{"name": "T", field: False}]))
    assert not plan.ok
    assert f"{field} must be text" in _errors(plan)[0]


@pytest.mark.parametrize(
    "field", ["name", "manufacturer", "model", "serial_number", "notes", "external_id"]
)
def test_a_boolean_is_refused_in_the_appliance_text_fields(field):
    record = {"name": "A"}
    record[field] = False
    plan = _plan(_doc(appliances=[record]))
    assert not plan.ok
    # `assets` carries its own copy of the guard, so its message is pinned separately.
    assert _errors(plan) == [
        f"{field} must be text. YAML reads a bare yes, no, on and off as true or "
        "false, so put quotation marks around the value."
    ]


@pytest.mark.parametrize("field", ["name", "part_number", "vendor", "notes"])
def test_a_boolean_is_refused_inside_a_part(field):
    part = {"name": "Filter"}
    part[field] = False
    plan = _plan(_doc(appliances=[{"name": "A", "parts": [part]}]))
    assert not plan.ok
    assert "must be text" in _errors(plan)[0]


@pytest.mark.parametrize(
    ("field", "written"), [("enabled", "no"), ("require_tag_scan", "no")]
)
def test_a_real_boolean_field_still_reads_a_bare_word(field, written):
    # The other half, and the reason the loader keeps YAML's boolean resolver: these
    # fields *are* booleans, and `enabled: no` is what a writer of Home Assistant YAML
    # expects. A fix that dropped the resolver would have broken these instead.
    plan = _plan(
        f"home_keeper:\n  format: 1\ntasks:\n  - name: T\n    {field}: {written}\n"
    )
    assert plan.ok, _errors(plan)


def test_an_appliance_still_reads_a_bare_archived_word():
    plan = _plan(
        "home_keeper:\n  format: 1\nappliances:\n  - name: A\n    archived: yes\n"
    )
    assert plan.ok, _errors(plan)
    assert plan.records[0].payload["archived_at"]


def test_a_number_is_still_coerced_to_text():
    # Only booleans are refused. An unquoted `part_number: 4711` is an ordinary thing
    # to write and means what it looks like, so it keeps working.
    plan = _plan(
        "home_keeper:\n  format: 1\nappliances:\n"
        "  - name: A\n    parts: [{name: Filter, part_number: 4711}]\n"
    )
    assert plan.ok, _errors(plan)
    assert plan.records[0].payload["parts"][0]["part_number"] == "4711"


def test_an_exported_document_round_trips_a_name_that_looks_like_a_boolean():
    # The exporter quotes such a value, so Home Keeper's own file never trips the new
    # rule. This is the assertion that keeps that true.
    task = _task(name="no")
    document = tr.build_document([task], [], area_names={}, now=NOW)
    text = tr.document_to_yaml(document)
    assert "name: 'no'" in text
    plan = _plan(text)
    assert plan.ok, _errors(plan)
    assert plan.records[0].payload["name"] == "no"


def test_replaying_history_does_not_walk_a_fixed_schedule_forward():
    # A completion moves a fixed task one occurrence on, which is right for a press
    # today and wrong for a replay: three imported completions would otherwise land the
    # task three days into the future. ``next_due`` is excluded from the document
    # because it is derived, so the import restates it from the anchor.
    doc = _doc(
        tasks=[
            {
                "name": "Bin day",
                "recurrence_type": "fixed",
                "freq": "DAILY",
                "interval": 1,
                # Later in the day than NOW, so the schedule is the shape that drifts.
                "anchor": "2026-06-13T18:00:00-04:00",
                "history": [
                    {"completed_at": "2026-06-10T18:00:00-04:00"},
                    {"completed_at": "2026-06-11T18:00:00-04:00"},
                    {"completed_at": "2026-06-12T18:00:00-04:00"},
                ],
            }
        ]
    )
    task = _plan(doc).records[0].payload
    assert task["next_due"] == "2026-06-13T18:00:00-04:00"
    assert len(task["completions"]) == 3


def test_an_import_with_no_history_leaves_a_fixed_task_where_it_was():
    # Only a replayed completion can drag the schedule. With none in the document the
    # stored due date stands, so a snoozed task stays snoozed through an import.
    stored = _task(
        name="Bin day",
        recurrence_type="fixed",
        freq="DAILY",
        interval=1,
        anchor="2026-06-13T18:00:00-04:00",
    )
    stored["next_due"] = "2026-06-20T18:00:00-04:00"  # snoozed a week out
    plan = _plan(
        _doc(tasks=[{"name": "Bin day", "notes": "Green bin"}]),
        tasks={stored["id"]: stored},
    )
    (record,) = plan.records
    assert record.action == "update"
    assert record.payload["next_due"] == "2026-06-20T18:00:00-04:00"


# ── a counted wear item's count crosses the document ─────────────────────────
def _counted_install(uses: int, *, target: int = 25):
    """A stored appliance with a counted wear part, its 2 derived tasks, and a count.

    Built through the real reconciler, so the pair is the shape a live install holds
    rather than a second description of one.
    """
    asset = tr.assets_model.build_asset(
        {
            "name": "Rain jacket",
            "external_id": "jacket-1",
            "parts": [
                {
                    "name": "DWR coating",
                    "type": "wear",
                    "replace_interval": target,
                    "replace_unit": "uses",
                    "use_noun": "wears",
                }
            ],
        },
        now=NOW,
    )
    tasks, _ = tr.reconcile.reconcile_part_tasks({asset["id"]: asset}, {}, now=NOW)
    use_task = next(t for t in tasks.values() if tr.reconcile.is_use_task(t))
    for i in range(uses):
        entry = {"ts": (NOW - timedelta(hours=uses - i)).isoformat()}
        use_task.setdefault("completions", []).append(entry)
        use_task["last_completed"] = entry["ts"]
    return asset, list(tasks.values()), use_task


def test_the_export_states_a_counted_wear_item_s_live_count_on_its_part():
    asset, tasks, _ = _counted_install(24)
    document = tr.build_document(tasks, [asset], now=NOW)
    part = document["appliances"][0]["parts"][0]
    assert part["carried_uses"] == 24
    # The 2 derived tasks themselves stay out, exactly as before.
    assert document["tasks"] == []


def test_an_ordinary_export_says_nothing_about_a_count_it_does_not_have():
    """Only a part with a count to state carries the key, so a file stays readable."""
    asset, tasks, _ = _counted_install(0)
    document = tr.build_document(tasks, [asset], now=NOW)
    assert "carried_uses" not in document["appliances"][0]["parts"][0]


def test_a_counted_wear_item_keeps_its_count_across_an_import():
    """The whole point: 24 of 25 wears must not come back as 0 of 25.

    The count *is* the use task's completion log, and neither derived task is
    portable — so an import rebuilds both halves empty. Without the carry the jacket
    silently restarted its cycle, while a months-measured part survived on
    ``last_replaced``.
    """
    asset, tasks, _ = _counted_install(24)
    document = tr.build_document(tasks, [asset], now=NOW)
    plan = tr.plan_import(tr.document_to_yaml(document), tasks={}, assets={}, now=NOW)
    assert plan.ok, plan.problems

    (record,) = plan.for_section("appliances")
    imported = {record.payload["id"]: record.payload}
    fresh, _ = tr.reconcile.reconcile_part_tasks(imported, {}, now=NOW)
    by_role = {tr.reconcile.part_role(t): t for t in fresh.values()}
    part = record.payload["parts"][0]

    # The rebuilt log really is empty; the carry is what answers.
    assert by_role["use"]["completions"] == []
    assert tr.reconcile.counted_uses(by_role["use"], by_role["replace"], part) == 24


def test_the_carried_count_arms_the_replacement_on_the_importing_install():
    """One more use after the move must still bring the reminder up."""
    asset, tasks, _ = _counted_install(24, target=25)
    document = tr.build_document(tasks, [asset], now=NOW)
    plan = tr.plan_import(tr.document_to_yaml(document), tasks={}, assets={}, now=NOW)
    (record,) = plan.for_section("appliances")
    imported = {record.payload["id"]: record.payload}
    fresh, _ = tr.reconcile.reconcile_part_tasks(imported, {}, now=NOW)
    by_role = {tr.reconcile.part_role(t): t for t in fresh.values()}
    by_role["use"]["completions"] = [{"ts": NOW.isoformat()}]

    to_arm, _ = tr.reconcile.settle_use_tasks(imported, fresh, now=NOW)
    assert to_arm == [by_role["replace"]["id"]]


def test_a_re_import_onto_the_same_install_does_not_add_the_count_twice():
    """The stored part keeps its own carry, because its live pair is the truth here.

    ``_merge_parts`` restores it the way it restores the upload-only file keys. Without
    that, importing a household's own export would add the document's figure to a count
    that install already has.
    """
    asset, tasks, _ = _counted_install(24)
    document = tr.build_document(tasks, [asset], now=NOW)
    stored = {asset["id"]: asset}
    plan = tr.plan_import(
        tr.document_to_yaml(document),
        tasks={t["id"]: t for t in tasks},
        assets=stored,
        now=NOW,
    )
    assert plan.ok, plan.problems
    (record,) = plan.for_section("appliances")
    assert record.action == "update"
    merged = tr.assets_model.merge_update(asset, record.payload, now=NOW)
    assert merged["parts"][0]["carried_uses"] == 0


# ── A part is a record too, so the export treats it like one ─────────────────
#
# `_strip` gave the appliance and the task their readable shape, and the parts list
# went past it untouched: `out["parts"]` is the *stored* list, so every part exported
# every key the builder writes, including the ten it leaves null. The published JSON
# Schema types `stock` and its neighbours as `number`, so a real export of an ordinary
# wear part failed the schema Home Keeper publishes for it, and `update_asset` refused
# the parts array a replay handed back.


def _one_part(**overrides) -> dict:
    """One exported part, from a stored appliance holding exactly one."""
    spec = {"name": "DWR", "type": "wear", **overrides}
    asset = tr.assets_model.build_asset(
        {"name": "Rain jacket", "parts": [spec]}, now=NOW
    )
    return tr.build_document([], [asset], now=NOW)["appliances"][0]["parts"][0]


def test_an_exported_part_states_no_empty_value():
    """A stored part holds ten nulls and six empty strings; a document holds none.

    The same promise `_strip` already made for the record above it, and the same
    reason: an absent key and an empty one mean the same thing to `_normalize_part`,
    so the file says only what is true of the part.
    """
    part = _one_part(replace_interval=25, replace_unit="uses")
    empty = {key: value for key, value in part.items() if value in (None, "", [], {})}
    assert not empty, f"exported with nothing to say: {sorted(empty)}"


def test_an_exported_part_keeps_a_zero_and_a_false():
    """Dropping the empties must not drop a stated zero: 0 in stock is a fact."""
    part = _one_part(type="consumable", stock=0, create_buy_task=False)
    assert part["stock"] == 0
    assert part["create_buy_task"] is False


def test_an_exported_part_leaves_its_uploaded_file_behind():
    """The file itself cannot travel, so the 3 keys that name it must not either.

    They are also the keys `_PART_SCHEMA` refuses, so an automation replaying an
    exported appliance through `update_asset` got a 400 on a document Home Keeper
    wrote itself.
    """
    asset = tr.assets_model.build_asset(
        {"name": "Rain jacket", "parts": [{"name": "DWR", "type": "wear"}]}, now=NOW
    )
    tr.assets_model.set_part_file(
        asset,
        asset["parts"][0]["id"],
        {"filename": "dwr-sheet.pdf", "content_type": "application/pdf", "size": 9124},
    )
    part = tr.build_document([], [asset], now=NOW)["appliances"][0]["parts"][0]
    for key, _reason in tr.EXCLUDED_PART_KEYS:
        assert key not in part


def test_the_envelope_counts_a_part_s_file_as_one_left_behind():
    """The count exists so nobody discovers the loss a month later.

    A part's attached file is lost by the same rule as an appliance's uploaded
    manual, so it is reported by the same figure.
    """
    asset = tr.assets_model.build_asset(
        {"name": "Rain jacket", "parts": [{"name": "DWR", "type": "wear"}]}, now=NOW
    )
    tr.assets_model.set_part_file(
        asset,
        asset["parts"][0]["id"],
        {"filename": "dwr-sheet.pdf", "content_type": "application/pdf", "size": 9124},
    )
    document = tr.build_document([], [asset], now=NOW)
    assert document["home_keeper"]["skipped"] == {"file_documents": 1}


# ── Restore onto another install (B04-2, B04-3) ──────────────────────────────


def _asset(**kw) -> dict:
    return tr.assets_model.build_asset(kw, now=NOW)


def _task_on(device_id: str, **kw) -> dict:
    task = _task(**kw)
    task["device_id"] = device_id
    return task


def test_b04_2_a_nested_tree_restores_onto_an_empty_install():
    # The export names the parent by its uuid. On an empty install that uuid is only
    # in the document, so a planned appliance has to answer to its id.
    parent = _asset(name="HVAC")
    child = _asset(name="Furnace", parent_asset_id=parent["id"])
    document = tr.build_document([], [parent, child], now=NOW)
    assert document["appliances"][1]["parent_asset_id"] == parent["id"]
    plan = _plan(document)
    assert plan.ok, _errors(plan)
    restored_parent, restored_child = plan.records
    assert restored_parent.record_id == parent["id"]
    assert restored_child.payload["parent_asset_id"] == parent["id"]


def test_b04_2_a_parent_whose_id_is_remapped_is_still_found_by_that_id():
    # A stated id that is not a uuid gets a fresh one, and the child still finds it.
    plan = _plan(
        _doc(
            appliances=[
                {"id": "hvac-1", "name": "HVAC"},
                {"name": "Furnace", "parent_asset_id": "hvac-1"},
            ]
        )
    )
    assert plan.ok, _errors(plan)
    parent, child = plan.records
    assert parent.record_id != "hvac-1"
    assert child.payload["parent_asset_id"] == parent.record_id


def test_b04_2_a_task_on_an_unnamed_appliance_names_it_by_id_not_device():
    appliance = _asset(kind="existing", device_id="dev-old")
    task = _task_on("dev-old")
    document = tr.build_document([task], [appliance], now=NOW)
    assert document["tasks"][0]["appliance"] == appliance["id"]
    # And that id resolves on an install that has neither record nor device.
    plan = _plan(document, device_ids=frozenset())
    assert plan.ok, _errors(plan)
    planned_task = next(r for r in plan.records if r.section == "tasks")
    assert tr.planned_asset_id(planned_task.payload["device_id"]) == appliance["id"]


def test_b04_2_an_older_file_naming_an_appliance_by_its_device_still_imports():
    # Files written before B04-2 named an unnamed appliance by its device id.
    plan = _plan(
        _doc(
            appliances=[{"kind": "existing", "device_id": "dev-old"}],
            tasks=[{"name": "Filter", "appliance": "dev-old"}],
        ),
        device_ids=frozenset(),
    )
    assert plan.ok, _errors(plan)
    appliance, task = plan.records
    assert tr.planned_asset_id(task.payload["device_id"]) == appliance.record_id


def test_b04_2_a_task_can_name_a_stored_appliance_by_id():
    stored = _asset(name="Furnace")
    stored["device_id"] = "dev_furnace"
    plan = _plan(
        _doc(tasks=[{"name": "Filter", "appliance": stored["id"]}]),
        assets={stored["id"]: stored},
    )
    assert plan.records[0].payload["device_id"] == "dev_furnace"


def test_b04_3_tasks_on_same_named_appliances_keep_their_own_appliance():
    hall = _asset(name="Smoke detector", notes="Hall")
    bedroom = _asset(name="Smoke detector", notes="Bedroom")
    hall["device_id"], bedroom["device_id"] = "dev-hall", "dev-bed"
    tasks = [
        _task_on("dev-hall", name="Test hall alarm"),
        _task_on("dev-bed", name="Test bedroom alarm"),
    ]
    document = tr.build_document(tasks, [hall, bedroom], now=NOW)
    assert [t["appliance"] for t in document["tasks"]] == [hall["id"], bedroom["id"]]
    plan = _plan(document, device_ids=frozenset())
    assert plan.ok, _errors(plan)
    by_name = {r.name: r.payload["device_id"] for r in plan.records}
    assert tr.planned_asset_id(by_name["Test hall alarm"]) == hall["id"]
    assert tr.planned_asset_id(by_name["Test bedroom alarm"]) == bedroom["id"]


def test_b04_3_a_unique_name_and_an_external_id_still_name_the_appliance():
    furnace = _asset(name="Furnace", device_id="dev-f", kind="existing")
    boiler = _asset(
        name="Boiler", external_id="boiler-1", device_id="dev-b", kind="existing"
    )
    document = tr.build_document(
        [_task_on("dev-f"), _task_on("dev-b")], [furnace, boiler], now=NOW
    )
    assert [t["appliance"] for t in document["tasks"]] == ["Furnace", "boiler-1"]


def test_b04_3_a_shared_name_on_a_managed_appliance_is_kept():
    # The owner builds that appliance again with a new id, so only its name can
    # find it on the other side.
    managed = _managed_asset(managed_by={"integration": "battery_notes"})
    other = _managed_asset()
    managed["device_id"], other["device_id"] = "dev-m", "dev-o"
    document = tr.build_document(
        [_task_on("dev-m"), _task_on("dev-o")], [managed, other], now=NOW
    )
    assert [t["appliance"] for t in document["tasks"]] == ["Batteries", other["id"]]


def test_b04_3_a_name_two_document_appliances_share_is_refused_not_guessed():
    plan = _plan(
        _doc(
            appliances=[{"name": "Smoke detector"}, {"name": "Smoke detector"}],
            tasks=[{"name": "Test alarm", "appliance": "Smoke detector"}],
        )
    )
    assert not plan.ok
    (problem,) = [p for p in plan.problems if p.severity == "error"]
    assert (problem.section, problem.index) == ("tasks", 0)
    assert problem.path == "tasks[0].appliance"
    ids = sorted(r.record_id for r in plan.records if r.section == "appliances")
    assert problem.message == (
        f'"Smoke detector" names several appliances ({", ".join(ids)}), so Home '
        "Keeper cannot tell which one this means. Use the appliance's id or its "
        "external_id."
    )
    assert not [r for r in plan.records if r.section == "tasks"]


def test_b04_3_a_parent_name_two_document_appliances_share_is_refused():
    plan = _plan(
        _doc(
            appliances=[
                {"name": "HVAC"},
                {"name": "HVAC"},
                {"name": "Furnace", "parent_asset_id": "HVAC"},
            ]
        )
    )
    assert not plan.ok
    (problem,) = [p for p in plan.problems if p.severity == "error"]
    assert (problem.section, problem.index) == ("appliances", 2)
    assert problem.path == "appliances[2].parent_asset_id"
    assert "names several appliances" in problem.message
    assert [r.name for r in plan.records] == ["HVAC", "HVAC"]


def test_b04_3_a_name_two_stored_appliances_share_is_a_problem_not_a_crash():
    one, two = _asset(name="Toilet"), _asset(name="Toilet")
    one["device_id"], two["device_id"] = "dev-1", "dev-2"
    stored = {one["id"]: one, two["id"]: two}
    plan = _plan(
        _doc(
            tasks=[{"name": "Clean", "appliance": "Toilet"}],
            appliances=[{"name": "Seat", "parent_asset_id": "Toilet"}],
        ),
        assets=stored,
    )
    assert not plan.ok
    assert sorted(p.path for p in plan.problems if p.severity == "error") == [
        "appliances[0].parent_asset_id",
        "tasks[0].appliance",
    ]
    assert plan.records == ()


# ── History onto a stored task (B04-4) ───────────────────────────────────────


def _stored_with(*dates, **kw) -> dict:
    task = _task(external_id="filter", interval=3, unit="months", **kw)
    for date in dates:
        tr.recurrence.apply_completion(
            task, datetime.fromisoformat(date).replace(tzinfo=TZ), now=NOW
        )
    return task


def _update(stored, history=(), skips=()):
    record = {"external_id": "filter", "history": list(history)}
    if skips:
        record["skips"] = list(skips)
    plan = _plan(_doc(tasks=[record]), tasks={stored["id"]: stored})
    assert plan.ok, _errors(plan)
    (planned,) = plan.records
    assert planned.action == "update"
    return planned.payload


def test_b04_4_running_a_file_again_does_not_move_the_task_back():
    stored = _stored_with("2026-03-01", "2026-06-01")
    before = (stored["last_completed"], stored["next_due"])
    payload = _update(stored, [{"completed_at": "2026-03-01"}])
    assert (payload["last_completed"], payload["next_due"]) == before
    assert [e["ts"][:10] for e in payload["completions"]] == [
        "2026-03-01",
        "2026-06-01",
    ]


def test_b04_4_the_same_newest_date_keeps_the_stored_due_date():
    # A re-import of the task's own export must not undo a snooze.
    stored = _stored_with("2026-06-01")
    stored["next_due"] = "2026-12-24T09:00:00-04:00"
    payload = _update(stored, [{"completed_at": "2026-06-01T00:00:00-04:00"}])
    assert payload["next_due"] == "2026-12-24T09:00:00-04:00"
    assert len(payload["completions"]) == 1


def test_b04_4_a_newer_date_in_the_file_moves_the_task_on():
    stored = _stored_with("2026-01-01")
    payload = _update(stored, [{"completed_at": "2026-05-01"}])
    assert payload["last_completed"].startswith("2026-05-01")
    assert payload["next_due"].startswith("2026-08-01")
    assert [e["ts"][:10] for e in payload["completions"]] == [
        "2026-01-01",
        "2026-05-01",
    ]


def test_b04_4_a_stored_task_never_done_takes_the_files_dates():
    stored = _stored_with()
    payload = _update(stored, [{"completed_at": "2026-05-01"}])
    assert payload["last_completed"].startswith("2026-05-01")
    assert payload["next_due"].startswith("2026-08-01")


def test_b04_4_a_file_with_only_skips_keeps_the_stored_dates():
    stored = _stored_with("2026-06-01")
    before = (stored["last_completed"], stored["next_due"])
    payload = _update(stored, skips=[{"skipped_at": "2026-02-01"}])
    assert (payload["last_completed"], payload["next_due"]) == before


def test_b04_4_a_backfill_past_the_cap_keeps_the_newest_entries():
    start = datetime(2025, 1, 1)
    recent = [(start + timedelta(days=i)).date().isoformat() for i in range(400)]
    stored = _stored_with(*recent)
    old = [
        {"completed_at": (datetime(2015, 1, 1) + timedelta(days=i)).date().isoformat()}
        for i in range(200)
    ]
    payload = _update(stored, old)
    kept = [e["ts"][:10] for e in payload["completions"]]
    assert len(kept) == 500
    assert kept[-400:] == recent
    assert kept[:100] == [e["completed_at"] for e in old[100:]]
    assert payload["last_completed"] == stored["last_completed"]


def test_b04_4_an_entry_at_a_stored_instant_replaces_it():
    stored = _stored_with("2026-03-01", "2026-06-01")
    payload = _update(
        stored, [{"completed_at": "2026-03-01T00:00:00-04:00", "note": "from file"}]
    )
    entries = payload["completions"]
    assert [e["ts"][:10] for e in entries] == ["2026-03-01", "2026-06-01"]
    assert entries[0]["note"] == "from file"


def test_b04_4_skips_merge_by_date_with_the_stored_ones():
    stored = _stored_with()
    tr.recurrence.record_skip(stored, datetime(2026, 4, 1, tzinfo=TZ))
    payload = _update(
        stored, skips=[{"skipped_at": "2026-05-01"}, {"skipped_at": "2026-01-01"}]
    )
    assert [e["ts"][:10] for e in payload["skips"]] == [
        "2026-01-01",
        "2026-04-01",
        "2026-05-01",
    ]


def _stored_fixed() -> dict:
    stored = _task(
        external_id="filter",
        recurrence_type="fixed",
        freq="DAILY",
        interval=1,
        anchor="2026-06-01T18:00:00-04:00",
    )
    stored["next_due"] = "2026-06-12T18:00:00-04:00"
    tr.recurrence.apply_completion(
        stored, datetime(2026, 6, 12, 18, tzinfo=TZ), now=NOW
    )
    return stored


def test_b07_1_an_import_keeps_the_prior_due_of_a_stored_completion():
    # The stored completion replaced a due date a user saw, so an undo after the
    # import must still put that date back. Only the replayed entries lose theirs.
    stored = _stored_fixed()
    payload = _update(stored, [{"completed_at": "2026-06-05T18:00:00-04:00"}])
    older, newer = payload["completions"]
    assert tr.recurrence.PRIOR_DUE not in older
    assert newer[tr.recurrence.PRIOR_DUE] == "2026-06-12T18:00:00-04:00"
    assert payload["last_completed"] == stored["last_completed"]
    assert payload["next_due"] == stored["next_due"]


def test_b07_1_a_newer_replayed_completion_carries_no_prior_due():
    stored = _stored_fixed()
    payload = _update(stored, [{"completed_at": "2026-06-13T09:00:00-04:00"}])
    stored_entry, replayed = payload["completions"]
    assert stored_entry[tr.recurrence.PRIOR_DUE] == "2026-06-12T18:00:00-04:00"
    assert tr.recurrence.PRIOR_DUE not in replayed
    assert payload["last_completed"] == "2026-06-13T09:00:00-04:00"
    assert payload["next_due"] == "2026-06-13T18:00:00-04:00"


def test_a_replayed_completion_carries_no_pruned_moves_but_a_stored_one_does():
    stored = _stored_fixed()
    kept = [{"from": "2026-06-01T18:00:00-04:00", "to": "2026-06-01T19:00:00-04:00"}]
    stored["completions"][0][tr.recurrence.PRUNED_MOVES] = kept
    # An old move in the stored task is pruned when the replayed entry advances it.
    stored["moved_occurrences"] = [
        {"from": "2026-06-02T18:00:00-04:00", "to": "2026-06-02T19:00:00-04:00"}
    ]
    payload = _update(stored, [{"completed_at": "2026-06-13T09:00:00-04:00"}])
    stored_entry, replayed = payload["completions"]
    assert stored_entry[tr.recurrence.PRUNED_MOVES] == kept
    assert tr.recurrence.PRUNED_MOVES not in replayed


# ── A consumable link the user made (B09-4) ──────────────────────────────────


def _linked_task(**kw) -> dict:
    task = _task(**kw)
    task["source"] = {"parts": [{"asset_id": "a", "part_id": "p"}]}
    return task


def test_b09_4_a_task_linked_by_hand_to_a_consumable_is_exported():
    task = _linked_task()
    tr.recurrence.apply_completion(task, NOW, now=NOW)
    assert tr.is_portable_task(task) is True
    document = tr.build_document([task], [], now=NOW)
    (out,) = document["tasks"]
    assert out["name"] == "Furnace filter"
    assert "source" not in out
    assert len(out["history"]) == 1
    assert document["home_keeper"]["skipped"] == {"consumable_links": 1}


def test_b09_4_the_envelope_counts_links_and_files_together():
    asset = _asset(
        name="Coffee machine",
        documents=[{"kind": "link", "title": "Manual", "url": "https://x.test/m"}],
    )
    asset["documents"].append({"kind": "file", "title": "Receipt", "id": "d1"})
    document = tr.build_document(
        [_linked_task(), _linked_task(name="Descale"), _task(name="Plain")],
        [asset],
        now=NOW,
    )
    assert len(document["tasks"]) == 3
    assert document["home_keeper"]["skipped"] == {
        "file_documents": 1,
        "consumable_links": 2,
    }


def test_b09_4_no_links_means_no_skipped_block():
    document = tr.build_document([_task()], [], now=NOW)
    assert "skipped" not in document["home_keeper"]


def test_b09_4_a_linked_task_left_out_for_its_owner_is_not_counted():
    managed = _linked_task()
    managed["managed_by"] = {"integration": "x"}
    assert tr.count_consumable_links([managed]) == 0
    assert tr.count_consumable_links([_linked_task(), _task()]) == 1


def test_b09_4_the_exported_link_task_imports_on_a_new_install():
    document = tr.build_document([_linked_task()], [], now=NOW)
    plan = _plan(document)
    assert plan.ok, _errors(plan)
    assert plan.records[0].payload.get("source") is None


def test_b04_4_a_stored_task_with_no_skips_key_takes_an_update():
    # A task stored by an older release can have no ``skips`` key. The merge read
    # ``task["skips"]`` and the import failed with a server error.
    stored = _stored_with("2026-06-01")
    del stored["skips"]
    payload = _update(stored, [{"completed_at": "2026-03-01"}])
    assert payload["skips"] == []
    assert [e["ts"][:10] for e in payload["completions"]] == [
        "2026-03-01",
        "2026-06-01",
    ]


# ── Low-severity review fixes (B04-5 … B04-11) ───────────────────────────────

FIXED_ID = "6f2c4f0e-6d1a-4c0b-9a51-6e1f0f6c5a11"


def test_b04_10_a_list_or_mapping_in_a_key_field_is_a_problem_not_a_crash():
    plan = _plan(
        _doc(
            tasks=[
                {"name": "A", "id": [1]},
                {"name": "B", "device_id": [1]},
                {"name": "C", "external_id": {"x": 1}},
                {"name": "D"},
            ],
            appliances=[{"name": "Fridge", "id": {"x": 1}}],
        ),
        device_ids={"dev1"},
    )
    paths = sorted(p.path for p in plan.problems if p.severity == "error")
    assert paths == [
        "appliances[0].id",
        "tasks[0].id",
        "tasks[1].device_id",
        "tasks[2].external_id",
    ]
    assert all("must be text" in m for m in _errors(plan))
    # The good record is still planned, at its own index.
    assert [(r.index, r.name) for r in plan.records] == [(3, "D")]


def test_b04_10_an_ambiguous_parent_or_appliance_is_a_problem_not_a_crash():
    stored = {a["id"]: a for a in (_asset(name="Smoke"), _asset(name="Smoke"))}
    for asset in stored.values():
        asset["device_id"] = f"dev-{asset['id']}"
    plan = _plan(
        _doc(
            appliances=[{"name": "Child", "parent_asset_id": "Smoke"}],
            tasks=[{"name": "T", "appliance": "Smoke"}],
        ),
        assets=stored,
    )
    assert not plan.ok
    paths = sorted(p.path for p in plan.problems)
    assert paths == ["appliances[0].parent_asset_id", "tasks[0].appliance"]


def test_b04_5_two_records_that_state_one_id_are_refused():
    record = {"id": FIXED_ID, "name": "Filter", "external_id": "filter"}
    plan = _plan(_doc(tasks=[dict(record), dict(record), {"name": "Other"}]))
    assert not plan.ok
    problems = [p for p in plan.problems if p.severity == "error"]
    assert [p.path for p in problems] == ["tasks[0].id", "tasks[1].id"]
    assert f'"{FIXED_ID}" is the id of 2 records' in problems[0].message
    assert "(tasks[0], tasks[1])" in problems[0].message


def test_b04_5_distinct_ids_are_not_refused():
    other = "0d7a1c52-0f0e-4f3a-8a4e-0b6a8d1c2e33"
    plan = _plan(
        _doc(tasks=[{"id": FIXED_ID, "name": "A"}, {"id": other, "name": "B"}])
    )
    assert plan.ok
    assert sorted(r.record_id for r in plan.records) == sorted([FIXED_ID, other])


def test_b04_6_an_area_id_from_another_install_falls_back_to_the_area_name():
    plan = _plan(
        _doc(
            tasks=[{"name": "T", "area_id": "living_room", "area": "Lounge"}],
            appliances=[{"name": "TV", "area_id": "living_room", "area": "Lounge"}],
        ),
        area_ids={"Lounge": "lounge"},
    )
    assert plan.problems == ()
    assert [r.payload["area_id"] for r in plan.records] == ["lounge", "lounge"]


def test_b04_6_an_unknown_area_id_with_no_name_is_kept_with_a_warning():
    plan = _plan(
        _doc(tasks=[{"name": "T", "area_id": "living_room"}]),
        area_ids={"Lounge": "lounge"},
    )
    assert plan.ok
    assert [p.path for p in plan.problems] == ["tasks[0].area_id"]
    assert 'no area with the id "living_room" exists here' in _warnings(plan)[0]
    assert plan.records[0].payload["area_id"] == "living_room"


def test_b04_7_an_existing_appliance_on_a_device_not_here_is_named():
    doc = _doc(
        appliances=[{"name": "Washer", "kind": "existing", "device_id": "dev-old"}]
    )
    plan = _plan(doc, device_ids={"dev-new"})
    assert plan.ok
    assert [p.path for p in plan.problems] == ["appliances[0].device_id"]
    assert 'no device "dev-old" exists here' in _warnings(plan)[0]
    # The same appliance on its own install, and with no registry to check: silent.
    assert _plan(doc, device_ids={"dev-old"}).problems == ()
    assert _plan(doc).problems == ()


def test_b04_7_an_update_of_an_existing_appliance_is_checked_too():
    stored = _asset(name="Washer", kind="existing", device_id="dev-old")
    plan = _plan(
        _doc(appliances=[{"id": stored["id"], "name": "Washer"}]),
        assets={stored["id"]: stored},
        device_ids={"dev-new"},
    )
    assert plan.records[0].action == "update"
    assert [p.path for p in plan.problems] == ["appliances[0].device_id"]


def test_b04_7_a_virtual_appliance_is_not_checked():
    plan = _plan(
        _doc(appliances=[{"name": "Fridge", "device_id": "dev-old"}]),
        device_ids=set(),
    )
    assert plan.problems == ()


def test_b04_8_tags_for_types_json_does_not_have_are_refused():
    for tag in ("!!binary aGVsbG8=", "!!set {a, b}", "!!timestamp 2026-01-01"):
        text = f"home_keeper:\n  format: 1\ntasks:\n- name: T\n  notes: {tag}\n"
        plan = _plan(text)
        assert not plan.ok, tag
        assert plan.problems[0].path.startswith("line "), tag
    for tag in ("!!omap [a: 1]", "!!pairs [a: 1]"):
        text = f"home_keeper:\n  format: 1\ntasks:\n- name: T\n  source: {tag}\n"
        assert not _plan(text).ok, tag
    # Tags for JSON types still load.
    text = (
        "home_keeper:\n  format: 1\ntasks:\n- name: !!str T\n"
        "  interval: !!int 3\n  unit: days\n"
    )
    plan = _plan(text)
    assert plan.ok
    assert plan.records[0].payload["interval"] == 3


def test_b04_11_archived_true_archives_a_matched_appliance():
    stored = _asset(name="Old fridge")
    plan = _plan(
        _doc(appliances=[{"id": stored["id"], "name": "Old fridge", "archived": True}]),
        assets={stored["id"]: stored},
    )
    assert plan.records[0].action == "update"
    assert plan.records[0].payload["archived_at"] == NOW.isoformat()


def test_b04_11_archived_false_restores_and_a_missing_key_keeps_the_value():
    stored = _asset(name="Old fridge")
    stored["archived_at"] = "2026-01-01T00:00:00+00:00"
    doc = _doc(
        appliances=[{"id": stored["id"], "name": "Old fridge", "archived": False}]
    )
    plan = _plan(doc, assets={stored["id"]: dict(stored)})
    assert plan.records[0].payload["archived_at"] is None
    plan = _plan(
        _doc(appliances=[{"id": stored["id"], "name": "Old fridge"}]),
        assets={stored["id"]: dict(stored)},
    )
    assert plan.records[0].payload["archived_at"] == "2026-01-01T00:00:00+00:00"
    # archived: true on an archived appliance keeps the first time.
    plan = _plan(
        _doc(appliances=[{"id": stored["id"], "name": "Old fridge", "archived": True}]),
        assets={stored["id"]: dict(stored)},
    )
    assert plan.records[0].payload["archived_at"] == "2026-01-01T00:00:00+00:00"


# ── X03-6: replan_tasks ──────────────────────────────────────────────────────


def test_x03_6_replan_merges_into_the_task_as_it_is_now():
    stored = _task()
    document = _doc(
        appliances=[{"name": "Furnace"}],
        tasks=[
            {"id": stored["id"], "name": "Furnace filter", "notes": "MERV 13"},
            {"name": "New", "id": "not-a-uuid", "appliance": "Furnace"},
        ],
    )
    plan = _plan(document, tasks={stored["id"]: stored})
    assert plan.ok
    live = dict(stored)
    live["enabled"] = False
    replanned = tr.replan_tasks(
        document, plan, tasks={stored["id"]: live}, assets={}, now=NOW
    )
    assert replanned.ok
    by_name = {r.name: r for r in replanned.records}
    assert by_name["Furnace filter"].payload["enabled"] is False
    assert by_name["Furnace filter"].payload["notes"] == "MERV 13"
    # The appliance record is the first plan's own, and the new task keeps its id
    # and its reference to that appliance.
    assert by_name["Furnace"] is plan.for_section("appliances")[0]
    first_new = next(r for r in plan.records if r.name == "New")
    assert by_name["New"].record_id == first_new.record_id
    assert by_name["New"].payload["id"] == first_new.record_id
    appliance_id = plan.for_section("appliances")[0].record_id
    assert tr.planned_asset_id(by_name["New"].payload["device_id"]) == appliance_id


def test_x03_6_replan_keeps_the_first_problems_of_other_sections():
    document = _doc(
        appliances=[{"name": "A", "bogus": 1}],
        tasks=[{"name": "T", "bogus": 2}],
    )
    plan = _plan(document)
    replanned = tr.replan_tasks(document, plan, tasks={}, assets={}, now=NOW)
    assert sorted(p.path for p in replanned.problems) == [
        "appliances[0].bogus",
        "tasks[0].bogus",
    ]
    assert replanned.completions == plan.completions


def test_x03_6_replan_reports_a_task_that_is_now_a_create():
    stored = _task()
    document = _doc(tasks=[{"name": "Furnace filter"}])
    plan = _plan(document, tasks={stored["id"]: stored})
    assert plan.records[0].action == "update"
    replanned = tr.replan_tasks(document, plan, tasks={}, assets={}, now=NOW)
    assert replanned.records[0].action == "create"
    assert replanned.records[0].record_id != stored["id"]


# ── A list of consumable links (#493) ────────────────────────────────────────


def _listed_task(**kw) -> dict:
    task = _task(**kw)
    task["source"] = {
        "parts": [
            {"asset_id": "a", "part_id": "p1"},
            {"asset_id": "a", "part_id": "p2", "quantity": 2},
        ]
    }
    return task


def test_493_a_task_with_a_list_of_links_is_exported_without_them():
    task = _listed_task()
    assert tr.is_portable_task(task) is True
    document = tr.build_document([task], [], now=NOW)
    (out,) = document["tasks"]
    assert "source" not in out
    assert document["home_keeper"]["skipped"] == {"consumable_links": 2}


def test_493_each_link_counts_and_old_and_new_tasks_add_up():
    assert tr.count_consumable_links([_listed_task(), _linked_task()]) == 3
    empty = _task()
    empty["source"] = {"parts": []}
    assert tr.count_consumable_links([empty]) == 0
    managed = _listed_task()
    managed["managed_by"] = {"integration": "x"}
    assert tr.count_consumable_links([managed]) == 0


def test_493_a_wear_task_beside_a_list_key_stays_out():
    task = _task()
    task["source"] = {"part": {"asset_id": "a", "part_id": "p"}, "parts": []}
    assert tr.is_portable_task(task) is False


def test_493_import_refuses_the_list_namespace():
    document = tr.build_document([_task()], [], now=NOW)
    document["tasks"][0]["source"] = {"parts": [{"asset_id": "a", "part_id": "p"}]}
    plan = _plan(document)
    assert not plan.ok
    # The links are not rebuilt from anything: the message says to link them again.
    assert _errors(plan) == [
        "this task carries consumable links (source.parts), and import does not take "
        "them. Remove the parts key from the file, import the task, and link the "
        "parts again."
    ]


def test_493_a_reconciler_source_keeps_its_own_message():
    document = tr.build_document([_task()], [], now=NOW)
    document["tasks"][0]["source"] = {
        "part": {"asset_id": "a", "part_id": "p"},
        "parts": [],
    }
    plan = _plan(document)
    assert _errors(plan) == [
        "this task claims a source Home Keeper's own reconcilers own. Import the "
        "appliance and its parts instead; the task is rebuilt from them."
    ]
    [problem] = plan.problems
    assert (problem.section, problem.index, problem.path) == (
        "tasks",
        0,
        "tasks[0].source",
    )
