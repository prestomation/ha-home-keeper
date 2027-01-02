"""Store paths behind two panel fixes.

X08-1 / F07-5: "Remove orphaned tasks" deletes every orphaned managed task in one
store save, instead of one ``delete_task`` (and one entry reload) per task.

F10-1 and #598: each completion and skip takes a meter reading, on each type of task.
An edit form sends the stored reading back, and that is not a change of the meter.

The harness is ``test_store_consumable.py``'s: a fake ``Store`` and a fake ``hass``.
"""

from __future__ import annotations

import copy
import sys
from unittest.mock import MagicMock

import pytest
from asserts import raises_exactly
from test_store_consumable import NOW, _run, _task, store, store_mod  # noqa: F401

EVENT_TASK_DELETED = "home_keeper_task_deleted"


def _managed(store, entry_id: str, **extra):  # noqa: F811
    managed_by = {
        "integration": "glue",
        "display_name": "Glue",
        "config_entry_id": entry_id,
        **extra,
    }
    task = _task(store)
    task["managed_by"] = managed_by
    return task


# ── X08-1: delete_orphaned_tasks ─────────────────────────────────────────────


def test_x08_1_deletes_every_orphan_in_one_save(store):  # noqa: F811
    gone_a = _managed(store, "gone")
    gone_b = _managed(store, "gone", deletion_protected=True)
    live = _managed(store, "entry1", deletion_protected=True)
    plain = _task(store)
    saves_before = store._store.saves

    removed = _run(store.delete_orphaned_tasks())

    assert sorted(t["id"] for t in removed) == sorted([gone_a["id"], gone_b["id"]])
    assert set(store._tasks) == {live["id"], plain["id"]}
    assert store._store.saves == saves_before + 1
    fired = store._hass.bus.of(EVENT_TASK_DELETED)
    assert sorted(e["task_id"] for e in fired) == sorted([gone_a["id"], gone_b["id"]])


def test_x08_1_leaves_a_task_a_single_delete_would_refuse(store):  # noqa: F811
    wear = _managed(store, "gone")
    wear["source"] = {"part": {"asset_id": "a1", "part_id": "p1"}}
    buy = _managed(store, "gone")
    buy["source"] = {"buy": {"asset_id": "a1", "part_id": "p1"}}
    orphan = _managed(store, "gone")

    removed = _run(store.delete_orphaned_tasks())

    assert [t["id"] for t in removed] == [orphan["id"]]
    assert wear["id"] in store._tasks
    assert buy["id"] in store._tasks


def test_x08_1_saves_nothing_when_there_is_no_orphan(store):  # noqa: F811
    _managed(store, "entry1")
    _task(store)
    saves_before = store._store.saves

    assert _run(store.delete_orphaned_tasks()) == []
    assert store._store.saves == saves_before
    assert store._hass.bus.of(EVENT_TASK_DELETED) == []


def test_x08_1_single_delete_still_refuses_a_protected_live_task(store):  # noqa: F811
    live = _managed(store, "entry1", deletion_protected=True)
    with raises_exactly(
        sys.modules["hk.models"].TaskValidationError,
        "This task is managed by Glue. Delete it from Glue instead.",
    ):
        _run(store.delete_task(live["id"]))
    _run(store.delete_task(live["id"], force=True))
    assert live["id"] not in store._tasks


# ── F10-1 and #598: a reading on each completion and skip ────────────────────

TS = "2026-06-01T10:00:00-04:00"
ON_OFF = {"entity_id": "binary_sensor.leak", "mode": "state", "state": "on"}
METER = {"entity_id": "sensor.odometer", "mode": "usage", "target": 100}
KINDS = {
    "floating": {},
    "fixed": {"recurrence_type": "fixed", "freq": "MONTHLY", "anchor": "2026-06-01"},
    "one_off": {"recurrence_type": "one-off", "due": "2026-07-01"},
    "triggered": {"recurrence_type": "triggered"},
    "on_off_sensor": {"recurrence_type": "sensor", "sensor": ON_OFF},
}
# The entry fields that differ between 2 completions of equal tasks.
SCHEDULE = ("next_due", "anchor", "enabled", "sensor")


def _with_history(store, **overrides):  # noqa: F811
    task = _task(store, **overrides)
    task["completions"] = [{"ts": TS, "reading": 55.0, "note": "old"}]
    task["skips"] = [{"ts": TS, "reading": 55.0, "note": "old skip"}]
    return task


@pytest.fixture
def no_live_read(monkeypatch):
    """Fail on a read of a sensor: each of these tasks keeps only what is typed."""

    def read(*_args, **_kwargs):
        raise AssertionError("this task must not read its sensor")

    monkeypatch.setattr(store_mod.sensor_watcher, "read_sensor_value", read)


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("method", ["complete_task", "skip_task"])
def test_598_a_typed_reading_is_logged_and_the_schedule_is_the_same(
    store,  # noqa: F811
    no_live_read,
    kind,
    method,
):
    if (kind, method) in {("one_off", "skip_task"), ("triggered", "skip_task")}:
        pytest.skip("this type of task has no skip")
    log = "completions" if method == "complete_task" else "skips"
    plain = _task(store, **copy.deepcopy(KINDS[kind]))
    typed = _task(store, **copy.deepcopy(KINDS[kind]))

    without = _run(getattr(store, method)(plain["id"]))
    with_reading = _run(
        getattr(store, method)(typed["id"], metadata={"reading": "84210"})
    )

    assert "reading" not in without[log][-1]
    assert with_reading[log][-1]["reading"] == 84210.0
    assert [with_reading.get(k) for k in SCHEDULE] == [without.get(k) for k in SCHEDULE]


@pytest.mark.parametrize(
    ("method", "log"), [("update_completion", "completions"), ("update_skip", "skips")]
)
def test_598_an_edit_corrects_adds_and_clears_a_reading(
    store,  # noqa: F811
    method,
    log,
):
    task = _with_history(store)
    edit = getattr(store, method)
    for sent, stored in (
        ({"reading": 55.0, "note": "n"}, {"reading": 55.0, "note": "n"}),
        ({"reading": 60}, {"reading": 60.0}),
        ({"note": "n"}, {"note": "n"}),
        ({"reading": 0}, {"reading": 0.0}),
    ):
        updated = _run(edit(task["id"], TS, sent))
        assert updated[log][0] == {"ts": TS, **stored}


@pytest.mark.parametrize("method", ["update_completion", "update_skip"])
@pytest.mark.parametrize(
    ("by_hand", "reading", "start"),
    [
        # The reading is 55. A start by hand is later than it, so it stays.
        (None, 55.0, 55.0),
        (None, 60.0, 60.0),
        (None, None, 55.0),
        (70.0, 55.0, 70.0),
        (70.0, 60.0, 70.0),
        (70.0, None, 70.0),
    ],
)
def test_598_an_edit_of_the_latest_reading_moves_the_meter_start(
    store,  # noqa: F811
    method,
    by_hand,
    reading,
    start,
):
    task = _with_history(
        store, recurrence_type="sensor", sensor={**METER, "baseline": 10}
    )
    if method == "update_skip":
        task["completions"] = []
    else:
        task["skips"] = []
    task["last_completed"] = TS if method == "update_completion" else None
    if by_hand is not None:
        _run(store.set_sensor_baseline(task["id"], by_hand, silent=False))
    store._fire = MagicMock()
    updated = _run(
        getattr(store, method)(task["id"], TS, {"note": "new", "reading": reading})
    )
    assert updated["sensor"]["baseline"] == start
    # The event names the new start only if the edit moved it.
    event = store._fire.call_args.args[1]
    moved = by_hand is None and reading == 60.0
    assert event.get("meter_baseline") == (60.0 if moved else None)


# ── B09-5: a rename of a part-owned task is refused, not reverted later ──────


def test_b09_5_update_task_refuses_a_rename_of_a_wear_item_task(store):  # noqa: F811
    task = _task(store)
    task["source"] = {"part": {"asset_id": "a1", "part_id": "p1"}}
    with pytest.raises(sys.modules["hk.models"].TaskValidationError, match="part"):
        _run(store.update_task(task["id"], {"name": "Swap the filter"}))
    assert store._tasks[task["id"]]["name"] == "Replace battery"


@pytest.mark.parametrize(
    "hand_link",
    [
        # The old shape, which only an unmigrated document holds.
        {"part": {"asset_id": "a1", "part_id": "p1", "manual": True}},
        # Every hand link after the load (#493).
        {"parts": [{"asset_id": "a1", "part_id": "p1"}]},
    ],
    ids=["old-part", "parts"],
)
def test_b09_5_update_task_keeps_a_rename_of_a_manual_link(store, hand_link):  # noqa: F811
    task = _task(store)
    task["source"] = hand_link
    updated = _run(store.update_task(task["id"], {"name": "Swap the filter"}))
    assert updated["name"] == "Swap the filter"
