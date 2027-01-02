"""The store's consumable link, and what a managed appliance may do to a task.

``store.py`` is Home Assistant-coupled, but the paths here touch nothing beyond the
storage document and the bus, so a fake ``Store`` and a fake ``hass`` are the whole
harness — the same technique ``test_todo_list_sync.py`` uses. The integration tier
drives these same services against a real container; what this file holds is the
rule that no other tier can state cheaply: **a source dict is merged, never
replaced**. Every writer pops its own key and leaves the rest, because another
integration's namespace on the same task is the only record of what made the task.
"""

from __future__ import annotations

import asyncio
import importlib.util
import sys
import types
from collections.abc import Iterator
from contextlib import contextmanager, nullcontext
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import hk_assets as assets_model
import pytest
from asserts import raises_exactly
from ha_stubs import install_ha_stubs

_COMPONENT_DIR = (
    Path(__file__).resolve().parent.parent.parent / "custom_components" / "home_keeper"
)

TZ = timezone(timedelta(hours=-4))
NOW = datetime(2026, 6, 13, 10, tzinfo=TZ)

GLUE = "battery_notes"


@contextmanager
def _borrowed(modules: dict[str, types.ModuleType]) -> Iterator[None]:
    """Register *modules* while the store's body executes, then put back what was."""
    saved = {name: sys.modules.get(name) for name in modules}
    sys.modules.update(modules)
    try:
        yield
    finally:
        for name, prior in saved.items():
            if prior is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = prior


def _load_store() -> types.ModuleType:
    """Load the real ``store.py`` under ``hk`` with doubles for its HA-aware kin."""
    install_ha_stubs()
    watcher = types.ModuleType("hk.sensor_watcher")
    watcher.read_sensor_value = lambda *args, **kwargs: None
    manuals = types.ModuleType("hk.manuals")

    async def _delete_documents(hass: object, asset_id: str) -> None:
        return None

    async def _run_to_end(hass: object, work: Any, name: str) -> Any:
        return await work

    manuals.async_delete_asset_documents = _delete_documents
    manuals.async_run_to_end = _run_to_end
    manuals.reserved_photo = lambda hass, task_id, photo_id: nullcontext()
    spec = importlib.util.spec_from_file_location(
        "hk.store", str(_COMPONENT_DIR / "store.py")
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    with _borrowed(
        {
            "hk.sensor_watcher": watcher,
            "hk.manuals": manuals,
            "hk.store": module,
        }
    ):
        spec.loader.exec_module(module)
    sys.modules.setdefault("hk.manuals", manuals)
    # Pin the clock: the recurrence dates these tests read are facts about the
    # fixtures, not about today. The shared stub tree keeps no clock of its own.
    module.dt_util = types.SimpleNamespace(
        now=lambda: NOW,
        utcnow=lambda: NOW,
        get_default_time_zone=lambda: TZ,
        as_local=lambda when: when,
        parse_datetime=lambda text: datetime.fromisoformat(text),
    )
    return module


store_mod = _load_store()
# Each save sends a signal, and the real dispatcher needs more than a fake ``hass``.
store_mod.async_dispatcher_send = lambda *args: None
TaskValidationError = sys.modules["hk.models"].TaskValidationError
AssetValidationError = assets_model.AssetValidationError


class _FakeStore:
    """Home Assistant's ``Store`` helper: one in-memory document."""

    def __init__(self, hass: object, version: int, key: str) -> None:
        self.data: dict | None = None
        self.saves = 0

    async def async_load(self) -> dict | None:
        return self.data

    async def async_save(self, data: dict) -> None:
        self.saves += 1
        self.data = data

    async def async_remove(self) -> None:
        self.data = None


class _FakeBus:
    def __init__(self) -> None:
        self.fired: list[tuple[str, dict]] = []

    def async_fire(self, event: str, data: dict, context: object = None) -> None:
        self.fired.append((event, data))

    def of(self, event: str) -> list[dict]:
        return [data for name, data in self.fired if name == event]


class _FakeEntries:
    """``hass.config_entries``: which owner entries are loaded right now."""

    def __init__(self, loaded: set[str] | None = None) -> None:
        self.loaded = loaded if loaded is not None else {"entry1"}

    def async_get_entry(self, entry_id: str):
        state = sys.modules["homeassistant.config_entries"].ConfigEntryState
        if entry_id not in self.loaded:
            return None
        return types.SimpleNamespace(state=state.LOADED)


class _FakeHass:
    def __init__(self) -> None:
        self.bus = _FakeBus()
        self.config_entries = _FakeEntries()
        self.config = types.SimpleNamespace(language="en")


def _run(coro):
    return asyncio.run(coro)


@pytest.fixture
def store():
    """A loaded store with no records, its ``Store`` replaced by the fake."""
    prior = store_mod.Store
    store_mod.Store = _FakeStore
    try:
        instance = store_mod.HomeKeeperStore(_FakeHass())
        yield instance
    finally:
        store_mod.Store = prior


def _asset(store, **overrides):
    """One appliance with a stocked consumable, written straight into the store."""
    data = {
        "name": "Batteries",
        "parts": [{"name": "AAA", "stock": 4, "reorder_at": 1}],
        **overrides,
    }
    asset = assets_model.build_asset(data, now=NOW)
    store._assets[asset["id"]] = asset
    return asset


def _task(store, **overrides):
    """One ordinary floating task, written straight into the store."""
    models = sys.modules["hk.models"]
    task = models.build_task(
        {"name": "Replace battery", "interval": 6, "unit": "months", **overrides},
        now=NOW,
    )
    store._tasks[task["id"]] = task
    return task


# ── set_task_consumable merges ───────────────────────────────────────────────


def test_linking_a_consumable_keeps_a_foreign_namespace(store):
    asset = _asset(store)
    part = asset["parts"][0]
    task = _task(store, source={GLUE: {"device_id": "dev1"}})

    linked = _run(
        store.set_task_consumable(task["id"], asset["id"], part["id"], quantity=2)
    )

    assert linked["source"][GLUE] == {"device_id": "dev1"}
    assert linked["source"]["parts"] == [
        {"asset_id": asset["id"], "part_id": part["id"], "quantity": 2}
    ]


def test_a_link_without_a_quantity_states_none(store):
    asset = _asset(store)
    part = asset["parts"][0]
    task = _task(store)
    linked = _run(store.set_task_consumable(task["id"], asset["id"], part["id"]))
    assert "quantity" not in linked["source"]["parts"][0]


def test_relinking_the_same_part_and_quantity_is_a_no_op(store):
    asset = _asset(store)
    part = asset["parts"][0]
    task = _task(store)
    _run(store.set_task_consumable(task["id"], asset["id"], part["id"], quantity=2))
    fired = len(store._hass.bus.fired)

    _run(store.set_task_consumable(task["id"], asset["id"], part["id"], quantity=2))
    assert len(store._hass.bus.fired) == fired, "an unchanged link announces nothing"

    # A changed quantity is a real change, and is applied in place.
    changed = _run(
        store.set_task_consumable(task["id"], asset["id"], part["id"], quantity=3)
    )
    assert changed["source"]["parts"][0]["quantity"] == 3
    assert len(store._hass.bus.fired) == fired + 1


def test_unlinking_pops_only_the_part_key(store):
    asset = _asset(store)
    part = asset["parts"][0]
    task = _task(store, source={GLUE: {"device_id": "dev1"}})
    _run(store.set_task_consumable(task["id"], asset["id"], part["id"]))

    cleared = _run(store.set_task_consumable(task["id"], None, None))
    assert cleared["source"] == {GLUE: {"device_id": "dev1"}}

    # And a task whose only namespace was the link ends with no source at all.
    plain = _task(store, name="Plain")
    _run(store.set_task_consumable(plain["id"], asset["id"], part["id"]))
    assert _run(store.set_task_consumable(plain["id"], None, None))["source"] is None


def test_unlinking_a_task_that_only_carries_a_foreign_namespace_is_a_no_op(store):
    task = _task(store, source={GLUE: {"device_id": "dev1"}})
    fired = len(store._hass.bus.fired)
    cleared = _run(store.set_task_consumable(task["id"], None, None))
    assert cleared["source"] == {GLUE: {"device_id": "dev1"}}
    assert len(store._hass.bus.fired) == fired


def test_a_link_quantity_must_be_usable(store):
    asset = _asset(store)
    part = asset["parts"][0]
    task = _task(store)
    with raises_exactly(TaskValidationError, "quantity must be greater than zero"):
        _run(store.set_task_consumable(task["id"], asset["id"], part["id"], quantity=0))


def test_a_buy_reminder_takes_no_consumable_link(store):
    # A buy reminder restocks its part. A ``part`` source wins on completion, so a
    # link would turn the restock into a draw-down.
    asset = _asset(store)
    part = asset["parts"][0]
    task = _task(store, name="Buy AAA")
    task["source"] = {"buy": {"asset_id": asset["id"], "part_id": part["id"]}}
    fired = len(store._hass.bus.fired)

    with raises_exactly(
        TaskValidationError,
        "A buy reminder restocks its part, so it cannot be linked to a consumable.",
    ):
        _run(store.set_task_consumable(task["id"], asset["id"], part["id"]))

    assert task["source"] == {"buy": {"asset_id": asset["id"], "part_id": part["id"]}}
    assert len(store._hass.bus.fired) == fired
    # Clearing stays a no-op on a buy reminder, not an error.
    assert _run(store.set_task_consumable(task["id"], None, None)) is task


def test_completing_a_linked_task_takes_the_links_quantity(store):
    asset = _asset(store)
    part = asset["parts"][0]
    task = _task(store)
    _run(store.set_task_consumable(task["id"], asset["id"], part["id"], quantity=2))

    _run(store.complete_task(task["id"]))
    assert part["stock"] == 2, "the link's quantity, not the part's single spare"

    # The second completion crosses the reorder threshold and says so once.
    _run(store.complete_task(task["id"]))
    assert part["stock"] == 0
    assert store._hass.bus.of("home_keeper_part_out_of_stock")


def test_completing_a_link_without_a_quantity_takes_the_parts_own_amount(store):
    asset = _asset(
        store, parts=[{"name": "Bottle", "stock": 1, "consume_quantity": 0.5}]
    )
    part = asset["parts"][0]
    task = _task(store)
    _run(store.set_task_consumable(task["id"], asset["id"], part["id"]))
    _run(store.complete_task(task["id"]))
    assert part["stock"] == 0.5


# ── undoing a completion gives its stock back ────────────────────────────────


def _completed_ts(store, task_id):
    return store._tasks[task_id]["completions"][-1]["ts"]


def test_a_completion_records_what_it_took(store):
    asset = _asset(store)
    part = asset["parts"][0]
    task = _task(store)
    _run(store.set_task_consumable(task["id"], asset["id"], part["id"], quantity=2))
    _run(store.complete_task(task["id"]))
    entry = store._tasks[task["id"]]["completions"][-1]
    assert entry["stock_drawn"] == [
        {"asset_id": asset["id"], "part_id": part["id"], "quantity": 2}
    ]


def test_deleting_a_completion_gives_its_stock_back(store):
    asset = _asset(store)
    part = asset["parts"][0]
    task = _task(store)
    _run(store.set_task_consumable(task["id"], asset["id"], part["id"], quantity=2))
    _run(store.complete_task(task["id"]))
    assert part["stock"] == 2
    _run(store.delete_completion(task["id"], _completed_ts(store, task["id"])))
    assert part["stock"] == 4, "a mistaken tick must not leave the count short"


def test_undo_gives_back_only_what_the_empty_part_really_gave(store):
    # The count stops at zero. A completion that asked for 2 but found 1 took 1, so
    # its undo adds 1, not 2, and does not make a spare up.
    asset = _asset(store, parts=[{"name": "AAA", "stock": 1, "reorder_at": 1}])
    part = asset["parts"][0]
    task = _task(store)
    _run(store.set_task_consumable(task["id"], asset["id"], part["id"], quantity=2))
    _run(store.complete_task(task["id"]))
    assert part["stock"] == 0
    [drawn] = store._tasks[task["id"]]["completions"][-1]["stock_drawn"]
    assert drawn["quantity"] == 1
    _run(store.delete_completion(task["id"], _completed_ts(store, task["id"])))
    assert part["stock"] == 1


def test_a_completion_of_an_empty_part_records_nothing(store):
    asset = _asset(store, parts=[{"name": "AAA", "stock": 0}])
    part = asset["parts"][0]
    task = _task(store)
    _run(store.set_task_consumable(task["id"], asset["id"], part["id"]))
    _run(store.complete_task(task["id"]))
    assert "stock_drawn" not in store._tasks[task["id"]]["completions"][-1]
    _run(store.delete_completion(task["id"], _completed_ts(store, task["id"])))
    assert part["stock"] == 0


def test_the_undo_fires_the_restocked_event(store):
    asset = _asset(store, parts=[{"name": "AAA", "stock": 2, "reorder_at": 1}])
    part = asset["parts"][0]
    task = _task(store)
    _run(store.set_task_consumable(task["id"], asset["id"], part["id"]))
    _run(store.complete_task(task["id"]))
    assert store._hass.bus.of("home_keeper_part_low_stock")
    _run(store.delete_completion(task["id"], _completed_ts(store, task["id"])))
    [restocked] = store._hass.bus.of("home_keeper_part_restocked")
    assert restocked["stock"] == 2


def test_the_undo_leaves_a_part_that_stopped_counting(store):
    # The user cleared the count after the completion. There is no count left to
    # correct, so the undo must not start one.
    asset = _asset(store)
    part = asset["parts"][0]
    task = _task(store)
    _run(store.set_task_consumable(task["id"], asset["id"], part["id"]))
    _run(store.complete_task(task["id"]))
    part["stock"] = None
    _run(store.delete_completion(task["id"], _completed_ts(store, task["id"])))
    assert part["stock"] is None


def test_the_undo_survives_a_deleted_appliance(store):
    asset = _asset(store)
    part = asset["parts"][0]
    task = _task(store)
    _run(store.set_task_consumable(task["id"], asset["id"], part["id"]))
    _run(store.complete_task(task["id"]))
    ts = _completed_ts(store, task["id"])
    del store._assets[asset["id"]]
    _run(store.delete_completion(task["id"], ts))
    assert not store._tasks[task["id"]]["completions"]


# ── adjust_part_stock reports the count ──────────────────────────────────────


def test_adjust_part_stock_reports_the_new_count(store):
    asset = _asset(store, parts=[{"name": "Rolls", "stock": 3, "reorder_at": 1}])
    part = asset["parts"][0]
    report = _run(store.adjust_part_stock(asset["id"], part["id"], -2))
    assert report == {
        "stock": 1,
        "applied_delta": -2,
        "reorder_at": 1,
        "unit": "",
        "status": "low",
    }


def test_adjust_part_stock_reports_the_delta_it_really_applied(store):
    asset = _asset(store, parts=[{"name": "Rolls", "stock": 1}])
    part = asset["parts"][0]
    report = _run(store.adjust_part_stock(asset["id"], part["id"], -3))
    assert (report["stock"], report["applied_delta"], report["status"]) == (
        0,
        -1,
        "out",
    )


# ── deleting an appliance ────────────────────────────────────────────────────


def test_deleting_an_appliance_keeps_a_linked_tasks_other_namespaces(store):
    asset = _asset(store)
    part = asset["parts"][0]
    task = _task(store, source={GLUE: {"device_id": "dev1"}})
    _run(store.set_task_consumable(task["id"], asset["id"], part["id"]))

    _run(store.delete_asset(asset["id"]))

    assert task["source"] == {GLUE: {"device_id": "dev1"}}, (
        "deleting the appliance must not orphan the integration that made the task"
    )
    assert store._tasks[task["id"]] is task


def test_deleting_an_appliance_clears_a_link_that_was_the_only_source(store):
    asset = _asset(store)
    part = asset["parts"][0]
    task = _task(store)
    _run(store.set_task_consumable(task["id"], asset["id"], part["id"]))
    _run(store.delete_asset(asset["id"]))
    assert task["source"] is None


def _protected(store):
    return _asset(
        store,
        source={GLUE: {"role": "battery_stock"}},
        managed_by={
            "integration": GLUE,
            "display_name": "Battery Notes",
            "config_entry_id": "entry1",
            "deletion_protected": True,
            "locked_fields": ["name", "parts"],
        },
    )


def test_a_protected_appliance_is_not_deletable_while_its_owner_is_loaded(store):
    asset = _protected(store)
    with raises_exactly(
        AssetValidationError,
        "This appliance is managed by Battery Notes. "
        "Delete it from Battery Notes instead.",
    ):
        _run(store.delete_asset(asset["id"]))
    assert asset["id"] in store._assets


def test_a_protected_appliance_is_deletable_once_its_owner_is_gone(store):
    asset = _protected(store)
    store._hass.config_entries.loaded = set()
    assert _run(store.delete_asset(asset["id"])) is not None
    assert asset["id"] not in store._assets


def test_force_deletes_a_protected_appliance(store):
    asset = _protected(store)
    assert _run(store.delete_asset(asset["id"], force=True)) is not None
    assert asset["id"] not in store._assets


def test_an_appliance_with_no_entry_id_counts_as_owned(store):
    # Nothing proves the owner is gone, so protection holds and force is the way out.
    asset = _asset(
        store,
        managed_by={"integration": GLUE, "display_name": "Battery Notes"},
    )
    assert store.managed_asset_orphaned(asset) is False
    assert store.managed_asset_orphaned(_asset(store, name="Plain")) is False


# ── the owner's door ─────────────────────────────────────────────────────────


def test_update_managed_asset_writes_the_locked_name_and_parts(store):
    asset = _protected(store)
    stored_part = asset["parts"][0]

    updated = _run(
        store.update_managed_asset(
            asset["id"],
            name="Battery stock",
            parts=[
                {"id": stored_part["id"], "name": "AAA", "notes": "Used by 3 devices"},
                {"name": "CR2032"},
            ],
        )
    )

    assert updated["name"] == "Battery stock"
    aaa, cr = updated["parts"]
    assert aaa["notes"] == "Used by 3 devices"
    assert aaa["stock"] == 4, "the household's count is not the owner's to write"
    assert cr["stock"] is None, "a part nobody has counted starts untracked"
    (event,) = store._hass.bus.of("home_keeper_asset_updated")
    assert set(event["changed_fields"]) == {"name", "parts"}
    assert event["managed_by"]["integration"] == GLUE


def test_update_managed_asset_refuses_an_appliance_nobody_owns(store):
    asset = _asset(store)
    with raises_exactly(
        AssetValidationError,
        "update_managed_asset only writes an appliance an integration owns; "
        "use update_asset.",
    ):
        _run(store.update_managed_asset(asset["id"], name="Mine"))
    with pytest.raises(KeyError):
        _run(store.update_managed_asset("nope", name="Mine"))


def test_update_managed_asset_announces_nothing_when_it_changes_nothing(store):
    asset = _protected(store)
    fired = len(store._hass.bus.fired)
    _run(store.update_managed_asset(asset["id"], name=asset["name"]))
    assert len(store._hass.bus.fired) == fired
    # A second identical apply of the same parts is a no-op too.
    _run(
        store.update_managed_asset(
            asset["id"],
            parts=[{"id": asset["parts"][0]["id"], "name": "AAA"}],
        )
    )
    assert len(store._hass.bus.fired) == fired


def test_update_managed_asset_refuses_an_empty_name(store):
    asset = _protected(store)
    with raises_exactly(AssetValidationError, "name must not be empty"):
        _run(store.update_managed_asset(asset["id"], name="   "))
    assert asset["name"] == "Batteries"


# ── the split-duplicate merge (B17-1) ────────────────────────────────────────
# These run the REAL ``async_merge_split_duplicates``. ``test_device_heal.py``
# replaces it with a fake, so nothing else covers what it deletes.


def _dated_task(store, created, **overrides):
    task = _task(store, **overrides)
    task["created"] = created
    return task


def _battery_tasks(store, devices, *, canonical_payload=False):
    """One 'Replace battery' task per device, each linked to one AAA part."""
    asset = _asset(store)
    part = asset["parts"][0]
    tasks = []
    for index, device in enumerate(devices):
        task = _dated_task(
            store,
            f"2026-01-0{index + 1}T00:00:00+00:00",
            name=f"Replace battery {index}",
            device_id=device,
            source={GLUE: {"device_id": device}},
        )
        _run(store.set_task_consumable(task["id"], asset["id"], part["id"], quantity=2))
        tasks.append(task)
    return tasks


def _snapshot(store):
    return {
        tid: (task["device_id"], dict(task["source"][GLUE]))
        for tid, task in store._tasks.items()
    }


def test_b17_1_merge_with_no_split_keeps_tasks_linked_to_one_part(store):
    """B17-1: an empty map (no split anywhere) deletes and moves nothing."""
    _battery_tasks(store, ["dev_hall", "dev_kitchen", "dev_bedroom"])
    before = _snapshot(store)
    assert len(before) == 3

    assert _run(store.async_merge_split_duplicates({})) == 0

    assert _snapshot(store) == before
    assert store._hass.bus.of("home_keeper_task_deleted") == []


def test_b17_1_two_manual_links_to_one_part_are_not_merged_by_a_split_elsewhere(
    store,
):
    """B17-1: a real split of another device does not turn the merge on for parts."""
    asset = _asset(store)
    part = asset["parts"][0]
    first = _dated_task(store, "2026-01-01T00:00:00+00:00", device_id="dev_kitchen")
    second = _dated_task(store, "2026-02-01T00:00:00+00:00", device_id="dev_garage")
    for task in (first, second):
        _run(store.set_task_consumable(task["id"], asset["id"], part["id"], quantity=2))
    assert first["source"]["parts"] == second["source"]["parts"]

    split = {"zw_half": "composite", "sb_half": "composite"}
    assert _run(store.async_merge_split_duplicates(split)) == 0

    assert set(store._tasks) == {first["id"], second["id"]}
    assert (first["device_id"], second["device_id"]) == ("dev_kitchen", "dev_garage")


def test_b17_1_tasks_on_the_same_half_of_a_split_are_not_merged(store):
    split = {"zw_half": "composite", "sb_half": "composite"}
    older = _dated_task(
        store,
        "2026-01-01T00:00:00+00:00",
        device_id="zw_half",
        source={GLUE: {"device_id": "zw_half", "item": "filter"}},
    )
    newer = _dated_task(
        store,
        "2026-02-01T00:00:00+00:00",
        device_id="zw_half",
        source={GLUE: {"device_id": "zw_half", "item": "filter"}},
    )
    assert _run(store.async_merge_split_duplicates(split)) == 0
    assert set(store._tasks) == {older["id"], newer["id"]}


def test_b17_1_a_real_split_duplicate_is_still_merged(store):
    """The repair the merge exists for: 2 copies on 2 halves of one device."""
    split = {"zw_half": "composite", "sb_half": "composite"}
    older = _dated_task(
        store,
        "2026-01-01T00:00:00+00:00",
        device_id="zw_half",
        source={GLUE: {"device_id": "zw_half", "item": "filter"}},
    )
    newer = _dated_task(
        store,
        "2026-02-01T00:00:00+00:00",
        device_id="sb_half",
        source={GLUE: {"device_id": "sb_half", "item": "filter"}},
    )
    # Another item on the same device is a different task, not a duplicate.
    other = _dated_task(
        store,
        "2026-01-15T00:00:00+00:00",
        device_id="zw_half",
        source={GLUE: {"device_id": "zw_half", "item": "firmware"}},
    )

    assert _run(store.async_merge_split_duplicates(split)) == 1

    assert set(store._tasks) == {older["id"], other["id"]}
    # The survivor (oldest on a tie) takes the newest copy's device.
    assert older["device_id"] == "sb_half"
    assert older["source"][GLUE]["device_id"] == "sb_half"
    assert other["device_id"] == "zw_half"
    deleted = store._hass.bus.of("home_keeper_task_deleted")
    assert [event["task_id"] for event in deleted] == [newer["id"]]


def test_b17_1_a_duplicate_on_the_undivided_composite_id_is_merged(store):
    """A task still on the dead composite id and one on a live half are one."""
    split = {"sb_half": "composite"}
    older = _dated_task(
        store,
        "2026-01-01T00:00:00+00:00",
        device_id="composite",
        source={GLUE: {"device_id": "composite", "item": "filter"}},
    )
    _dated_task(
        store,
        "2026-02-01T00:00:00+00:00",
        device_id="sb_half",
        source={GLUE: {"device_id": "sb_half", "item": "filter"}},
    )
    assert _run(store.async_merge_split_duplicates(split)) == 1
    assert list(store._tasks) == [older["id"]]
    assert older["device_id"] == "sb_half"


def test_b17_1_the_survivor_keeps_a_device_the_user_chose(store):
    """Only a device id that came from the split is rewritten on the survivor."""
    split = {"zw_half": "composite", "sb_half": "composite"}
    older = _dated_task(
        store,
        "2026-01-01T00:00:00+00:00",
        device_id="dev_user_choice",
        source={GLUE: {"device_id": "zw_half", "item": "filter"}},
    )
    _dated_task(
        store,
        "2026-02-01T00:00:00+00:00",
        device_id="sb_half",
        source={GLUE: {"device_id": "sb_half", "item": "filter"}},
    )
    assert _run(store.async_merge_split_duplicates(split)) == 1
    assert older["device_id"] == "dev_user_choice"
    # The contributor's own payload still follows its device.
    assert older["source"][GLUE]["device_id"] == "sb_half"


def test_b17_1_a_copy_with_completions_is_never_deleted(store):
    split = {"zw_half": "composite", "sb_half": "composite"}
    older = _dated_task(
        store,
        "2026-01-01T00:00:00+00:00",
        device_id="zw_half",
        source={GLUE: {"device_id": "zw_half", "item": "filter"}},
    )
    newer = _dated_task(
        store,
        "2026-02-01T00:00:00+00:00",
        device_id="sb_half",
        source={GLUE: {"device_id": "sb_half", "item": "filter"}},
    )
    newer["completions"] = [{"ts": NOW.isoformat()}]
    older["completions"] = [{"ts": NOW.isoformat()}]
    assert _run(store.async_merge_split_duplicates(split)) == 0
    assert set(store._tasks) == {older["id"], newer["id"]}


def test_b17_1_a_wear_part_task_in_a_group_is_skipped_not_raised_on(store):
    """``delete_task`` refuses a derived part task; the merge must not abort."""
    split = {"zw_half": "composite", "sb_half": "composite"}
    older = _dated_task(
        store,
        "2026-01-01T00:00:00+00:00",
        device_id="zw_half",
        source={GLUE: {"device_id": "zw_half", "item": "filter"}},
    )
    derived = _dated_task(
        store,
        "2026-02-01T00:00:00+00:00",
        device_id="sb_half",
        source={
            GLUE: {"device_id": "sb_half", "item": "filter"},
            "part": {"asset_id": "a1", "part_id": "p1"},
        },
    )
    buy = _dated_task(
        store,
        "2026-03-01T00:00:00+00:00",
        device_id="sb_half",
        source={
            GLUE: {"device_id": "sb_half", "item": "filter"},
            "buy": {"asset_id": "a1", "part_id": "p1"},
        },
    )
    assert _run(store.async_merge_split_duplicates(split)) == 0
    assert set(store._tasks) == {older["id"], derived["id"], buy["id"]}


# ── bulk deletes keep the completion history (B01-4) ─────────────────────────


def _purifier_with_task(store, source):
    """An appliance on a device, and a task with one completion on that device."""
    asset = _asset(store, name="Air purifier")
    asset["device_id"] = "dev_purifier"
    task = _task(store, name="Replace HEPA filter", device_id="dev_purifier")
    task["source"] = source
    task["completions"] = [{"ts": NOW.isoformat()}]
    return asset, task


def _archived_ids(asset):
    return [entry["task_id"] for entry in asset.get("task_history") or []]


def test_b01_4_deleting_a_declarative_companion_archives_its_tasks_history(
    store, monkeypatch
):
    """B01-4: the companion's tasks keep their completions on the appliance."""
    monkeypatch.setattr(store_mod, "async_dispatcher_send", lambda *args: None)
    link = {"spec_id": "spec1", "entity_registry_id": "reg1"}
    asset, task = _purifier_with_task(store, {"declarative_companion": link})
    store._declarative_companions["spec1"] = {"id": "spec1", "name": "HEPA"}

    _run(store.async_delete_declarative_companion("spec1"))

    assert task["id"] not in store._tasks
    assert _archived_ids(asset) == [task["id"]]
    assert asset["task_history"][0]["completions"] == [{"ts": NOW.isoformat()}]


def test_b01_4_a_companion_reconcile_that_deletes_a_task_archives_it(store):
    link = {"spec_id": "spec1", "entity_registry_id": "reg1"}
    asset, task = _purifier_with_task(store, {"declarative_companion": link})
    spec = {"id": "spec1", "name": "HEPA", "task_template": {}}

    # No entity matches the companion any more, so its task is an orphan.
    _run(
        store.reconcile_declarative_companion_tasks(
            spec, {}, {}, config_entry_id="entry1"
        )
    )

    assert task["id"] not in store._tasks
    assert _archived_ids(asset) == [task["id"]]


def test_b01_4_a_problem_sensor_sync_that_deletes_a_task_archives_it(store):
    source = {"problem_sensor": {"entity_id": "binary_sensor.purifier_filter"}}
    asset, task = _purifier_with_task(store, source)

    _run(store.reconcile_problem_sensor_tasks({}, config_entry_id="entry1"))

    assert task["id"] not in store._tasks
    assert _archived_ids(asset) == [task["id"]]


# ── reconciler updates fire task_updated with real fields (B18-4, B12-4) ─────

_PROBLEM = "binary_sensor.sump_problem"


def _problem(device_id=None, area_id=None, name="Sump problem"):
    meta = {"name": name, "device_id": device_id, "area_id": area_id}
    return {_PROBLEM: {**meta, "is_problem": True}}


def _updated(store):
    return store._hass.bus.of(store_mod.EVENT_TASK_UPDATED)


def test_b18_4_a_rehomed_problem_mirror_fires_updated_and_reloads(store):
    assert _run(store.reconcile_problem_sensor_tasks(_problem(), config_entry_id="e"))
    assert _updated(store) == []
    # The sensor moves to a device: the mirror gets device-page entities.
    moved = _problem(device_id="dev1")
    assert _run(store.reconcile_problem_sensor_tasks(moved, config_entry_id="e"))
    assert [e["changed_fields"] for e in _updated(store)] == [["device_id"]]
    assert _updated(store)[0]["device_id"] == "dev1"


def test_b18_4_an_area_move_fires_updated_without_a_reload(store):
    _run(store.reconcile_problem_sensor_tasks(_problem(), config_entry_id="e"))
    moved = _problem(area_id="cellar")
    assert not _run(store.reconcile_problem_sensor_tasks(moved, config_entry_id="e"))
    assert [e["changed_fields"] for e in _updated(store)] == [["area_id"]]


def test_b18_4_a_rename_on_a_device_reloads(store):
    _run(store.reconcile_problem_sensor_tasks(_problem("dev1"), config_entry_id="e"))
    renamed = _problem("dev1", name="Sump pump problem")
    assert _run(store.reconcile_problem_sensor_tasks(renamed, config_entry_id="e"))
    assert [e["changed_fields"] for e in _updated(store)] == [["name"]]


def _companion(store, area_id):
    dc = sys.modules["hk.declarative_companions"]
    spec = dc.normalize_declarative_companion(
        {
            "id": "spec1",
            "name": "Leak",
            "selection": {"target_integration": "demo"},
            "trigger": {"mode": "state", "state": "on"},
            "task_template": {"name_template": "Check {{ friendly_name }}"},
        }
    )
    entity = {
        "entity_registry_id": "reg1",
        "entity_id": "binary_sensor.leak",
        "device_id": None,
        "area_id": area_id,
    }
    key = ("spec1", "reg1")
    match = {
        "entity_registry_id": "reg1",
        "entity": entity,
        "sensor": {"entity_id": "binary_sensor.leak", "mode": "state", "state": "on"},
    }
    return _run(
        store.reconcile_declarative_companion_tasks(
            spec, {key: match}, {key: ("Check leak", "")}, config_entry_id="e"
        )
    )


def test_b12_4_a_companion_update_names_the_fields_it_changed(store, monkeypatch):
    monkeypatch.setattr(store_mod, "async_dispatcher_send", lambda *args: None)
    _companion(store, area_id=None)
    assert _updated(store) == []
    reloaded, _created = _companion(store, area_id="kitchen")
    assert reloaded is False
    assert [e["changed_fields"] for e in _updated(store)] == [["area_id"]]


# ── an appliance edit (B05-1, B06-3, B09-3, B15-3) ───────────────────────────


@pytest.fixture
def deleted_part_files(monkeypatch):
    """Record the part files the store asks ``manuals`` to delete."""
    calls: list[tuple[str, str, str]] = []

    async def _delete(hass: object, asset_id: str, part_id: str, name: str) -> None:
        calls.append((asset_id, part_id, name))

    holders = [sys.modules["hk.manuals"]]
    package = sys.modules.get("hk")
    if package is not None and hasattr(package, "manuals"):
        holders.append(package.manuals)
    for holder in holders:
        monkeypatch.setattr(holder, "async_delete_part_file", _delete, raising=False)
    return calls


_FILE = {"filename": "receipt.pdf", "content_type": "application/pdf", "size": 64}


def test_b06_3_removing_a_part_deletes_its_file(store, deleted_part_files):
    """B06-3: a part the update leaves out has its file deleted from disk."""
    asset = _asset(store, parts=[{"name": "Filter"}, {"name": "Belt"}])
    filter_part, belt = asset["parts"]
    assets_model.set_part_file(asset, filter_part["id"], _FILE)
    assets_model.set_part_file(asset, belt["id"], _FILE)

    _run(
        store.update_asset(asset["id"], {"parts": [{"id": belt["id"], "name": "Belt"}]})
    )

    assert deleted_part_files == [(asset["id"], filter_part["id"], "receipt.pdf")]
    assert store._assets[asset["id"]]["parts"][0]["file_name"] == "receipt.pdf"


def test_b05_1_a_notes_edit_keeps_and_deletes_no_part_file(store, deleted_part_files):
    """B05-1: the inline Notes edit sends only ``notes``."""
    asset = _asset(store)
    assets_model.set_part_file(asset, asset["parts"][0]["id"], _FILE)

    updated = _run(store.update_asset(asset["id"], {"notes": "Spares in the drawer"}))

    assert updated["parts"][0]["file_name"] == "receipt.pdf"
    assert deleted_part_files == []


def test_b06_3_a_managed_owner_dropping_a_part_deletes_its_file(
    store, deleted_part_files
):
    asset = _protected(store)
    # The owner can remove only a part that tracks no stock.
    asset["parts"][0]["stock"] = None
    part = asset["parts"][0]
    assets_model.set_part_file(asset, part["id"], _FILE)

    _run(store.update_managed_asset(asset["id"], parts=[{"name": "AA"}]))

    assert deleted_part_files == [(asset["id"], part["id"], "receipt.pdf")]


def test_b09_3_editing_last_replaced_moves_the_wear_task(store):
    """B09-3: the store applies the edit and announces the moved task."""
    wear = {"name": "Filter", "type": "wear", "replace_interval": 6}
    asset = _asset(store, parts=[wear])
    _run(store.reconcile_part_tasks())
    task = next(iter(store._tasks.values()))
    assert task["last_completed"] is None
    part = asset["parts"][0]

    _run(
        store.update_asset(
            asset["id"],
            {"parts": [{**wear, "id": part["id"], "last_replaced": "2026-05-01"}]},
        )
    )

    moved = store._tasks[task["id"]]
    anchor = datetime(2026, 5, 1, tzinfo=TZ)
    assert moved["last_completed"] == anchor.isoformat()
    assert moved["next_due"] == datetime(2026, 11, 1, tzinfo=TZ).isoformat()
    updated = store._hass.bus.of("home_keeper_task_updated")
    assert [(e["task_id"], e["changed_fields"]) for e in updated] == [
        (task["id"], ["last_completed", "next_due"])
    ]
    # The reconcile that runs after an appliance edit leaves the new date in place.
    _run(store.reconcile_part_tasks())
    assert store._tasks[task["id"]]["last_completed"] == anchor.isoformat()


def test_b15_3_a_restock_past_the_maximum_keeps_the_appliance_editable(store):
    """B15-3: stock stops at the spares maximum, so a later rename still saves."""
    asset = _asset(store, parts=[{"name": "Descaler", "stock": 9500}])
    part = asset["parts"][0]

    report = _run(store.adjust_part_stock(asset["id"], part["id"], 1000))

    assert (report["stock"], report["applied_delta"]) == (10000, 500)
    renamed = _run(store.update_asset(asset["id"], {"name": "Kettle"}))
    assert renamed["name"] == "Kettle"
    parts = [{"id": part["id"], "name": "Descaler", "stock": part["stock"]}]
    assert _run(store.update_asset(asset["id"], {"parts": parts}))["parts"][0][
        "stock"
    ] == (10000)


# ── an import merge (B06-3 and B09-3 on the import path) ─────────────────────


def _import_merge(store, asset, parts, *, tasks_to_write=()):
    """Write an import that merges *parts* into *asset*, as transfer_runner does."""
    record = assets_model.merge_update(asset, {"parts": parts}, now=NOW)
    _run(
        store.async_import_records(
            assets_to_write=[(asset["id"], record, False)],
            tasks_to_write=list(tasks_to_write),
        )
    )
    return record


def test_b06_3_an_import_that_removes_a_part_deletes_its_file(
    store, deleted_part_files
):
    asset = _asset(store, parts=[{"name": "Filter"}, {"name": "Belt"}])
    filter_part, belt = asset["parts"]
    assets_model.set_part_file(asset, filter_part["id"], _FILE)
    assets_model.set_part_file(asset, belt["id"], _FILE)

    _import_merge(store, asset, [{"id": belt["id"], "name": "Belt"}])

    assert deleted_part_files == [(asset["id"], filter_part["id"], "receipt.pdf")]
    assert store._assets[asset["id"]]["parts"][0]["file_name"] == "receipt.pdf"


def test_b06_3_an_import_of_a_new_appliance_deletes_no_file(store, deleted_part_files):
    record = assets_model.build_asset({"name": "New", "parts": []}, now=NOW)
    _run(
        store.async_import_records(
            assets_to_write=[(record["id"], record, True)], tasks_to_write=[]
        )
    )
    assert deleted_part_files == []


_WEAR = {"name": "Filter", "type": "wear", "replace_interval": 6}


def _wear_asset_and_task(store):
    asset = _asset(store, parts=[_WEAR])
    _run(store.reconcile_part_tasks())
    task = next(iter(store._tasks.values()))
    assert task["last_completed"] is None
    return asset, task


def test_b09_3_an_import_that_changes_last_replaced_moves_the_wear_task(store):
    asset, task = _wear_asset_and_task(store)
    part = asset["parts"][0]

    _import_merge(
        store, asset, [{**_WEAR, "id": part["id"], "last_replaced": "2026-05-01"}]
    )

    moved = store._tasks[task["id"]]
    assert moved["last_completed"] == datetime(2026, 5, 1, tzinfo=TZ).isoformat()
    assert moved["next_due"] == datetime(2026, 11, 1, tzinfo=TZ).isoformat()
    updated = store._hass.bus.of("home_keeper_task_updated")
    assert [(e["task_id"], e["changed_fields"]) for e in updated] == [
        (task["id"], ["last_completed", "next_due"])
    ]


def test_b09_3_an_import_keeps_the_schedule_of_a_task_it_writes(store):
    """A task in the same import carries its own schedule; it is not moved."""
    asset, task = _wear_asset_and_task(store)
    part = asset["parts"][0]
    imported = {**task, "name": "Imported"}

    _import_merge(
        store,
        asset,
        [{**_WEAR, "id": part["id"], "last_replaced": "2026-05-01"}],
        tasks_to_write=[(task["id"], imported, False)],
    )

    assert store._tasks[task["id"]] is imported
    assert imported["last_completed"] is None


# ── low findings: undo of a replacement and of a restock ─────────────────────


def _wear_part_with_date(store, last_replaced="2026-05-01"):
    asset = _asset(
        store,
        parts=[{**_WEAR, "stock": 4, "reorder_at": 1, "last_replaced": last_replaced}],
    )
    _run(store.reconcile_part_tasks())
    task = next(iter(store._tasks.values()))
    return asset["parts"][0], task


def test_b01_3_undoing_the_only_replacement_restores_last_replaced(store):
    part, task = _wear_part_with_date(store)
    _run(store.complete_task(task["id"]))
    assert part["last_replaced"] == "2026-06-13"
    _run(store.delete_completion(task["id"], _completed_ts(store, task["id"])))
    assert part["last_replaced"] == "2026-05-01"


def test_b01_3_undoing_the_latest_replacement_falls_back_to_the_one_before(store):
    part, task = _wear_part_with_date(store)
    _run(
        store.complete_task(task["id"], completed_at=datetime(2026, 6, 1, 9, tzinfo=TZ))
    )
    _run(store.complete_task(task["id"]))
    assert part["last_replaced"] == "2026-06-13"
    _run(store.delete_completion(task["id"], _completed_ts(store, task["id"])))
    assert part["last_replaced"] == "2026-06-01"


def test_b01_3_undoing_an_older_replacement_keeps_last_replaced(store):
    part, task = _wear_part_with_date(store)
    _run(
        store.complete_task(task["id"], completed_at=datetime(2026, 6, 1, 9, tzinfo=TZ))
    )
    first = _completed_ts(store, task["id"])
    _run(store.complete_task(task["id"]))
    _run(store.delete_completion(task["id"], first))
    assert part["last_replaced"] == "2026-06-13"


def test_b01_3_a_manual_date_after_the_completion_is_kept_on_undo(store):
    part, task = _wear_part_with_date(store)
    _run(store.complete_task(task["id"]))
    # The user then corrects the date on the part by hand.
    part["last_replaced"] = "2026-06-10"
    _run(store.delete_completion(task["id"], _completed_ts(store, task["id"])))
    assert part["last_replaced"] == "2026-06-10"


def test_b01_3_moving_a_replacement_moves_last_replaced(store):
    part, task = _wear_part_with_date(store)
    _run(store.complete_task(task["id"]))
    old = _completed_ts(store, task["id"])
    new = datetime(2026, 6, 2, 9, tzinfo=TZ).isoformat()
    _run(store.move_completion(task["id"], old, new))
    assert part["last_replaced"] == "2026-06-02"


def test_b01_3_moving_an_older_replacement_keeps_last_replaced(store):
    part, task = _wear_part_with_date(store)
    _run(
        store.complete_task(task["id"], completed_at=datetime(2026, 6, 1, 9, tzinfo=TZ))
    )
    first = _completed_ts(store, task["id"])
    _run(store.complete_task(task["id"]))
    _run(
        store.move_completion(
            task["id"], first, datetime(2026, 5, 20, 9, tzinfo=TZ).isoformat()
        )
    )
    assert part["last_replaced"] == "2026-06-13"


def test_b05_3_a_future_completion_stamps_today_not_the_future(store):
    part, task = _wear_part_with_date(store)
    _run(
        store.complete_task(
            task["id"], completed_at=datetime(2026, 6, 14, 8, tzinfo=TZ)
        )
    )
    assert part["last_replaced"] == "2026-06-13"
    # The appliance stays editable.
    asset = next(iter(store._assets.values()))
    assets_model.merge_update(asset, {"notes": "ok"}, now=NOW)
    assets_model.merge_update(asset, {"parts": asset["parts"]}, now=NOW)
    # The undo still finds the date that the completion stamped.
    _run(store.delete_completion(task["id"], _completed_ts(store, task["id"])))
    assert part["last_replaced"] == "2026-05-01"


def _buy_task(store, asset, part):
    return _task(
        store,
        name="Buy filter",
        source={"buy": {"asset_id": asset["id"], "part_id": part["id"]}},
    )


def test_b01_5_undoing_a_buy_completion_takes_back_its_restock(store):
    asset = _asset(
        store,
        parts=[{"name": "Filter", "stock": 1, "reorder_at": 3, "restock_quantity": 1}],
    )
    part = asset["parts"][0]
    task = _buy_task(store, asset, part)
    _run(store.complete_task(task["id"]))
    assert part["stock"] == 2
    entry = store._tasks[task["id"]]["completions"][-1]
    assert entry["stock_added"] == {
        "asset_id": asset["id"],
        "part_id": part["id"],
        "quantity": 1,
    }
    _run(store.delete_completion(task["id"], entry["ts"]))
    assert part["stock"] == 1


def test_b01_5_undo_takes_back_only_what_the_capped_restock_added(store):
    asset = _asset(
        store,
        parts=[
            {
                "name": "Rinse aid",
                "stock": 9998,
                "reorder_at": 1,
                "restock_quantity": 5,
            }
        ],
    )
    part = asset["parts"][0]
    task = _buy_task(store, asset, part)
    _run(store.complete_task(task["id"]))
    assert part["stock"] == 10000
    entry = store._tasks[task["id"]]["completions"][-1]
    assert entry["stock_added"]["quantity"] == 2
    _run(store.delete_completion(task["id"], entry["ts"]))
    assert part["stock"] == 9998


def test_b01_5_the_undo_of_a_restock_fires_the_low_event(store):
    asset = _asset(
        store,
        parts=[{"name": "Filter", "stock": 1, "reorder_at": 1, "restock_quantity": 1}],
    )
    part = asset["parts"][0]
    task = _buy_task(store, asset, part)
    _run(store.complete_task(task["id"]))
    assert part["stock"] == 2
    _run(store.delete_completion(task["id"], _completed_ts(store, task["id"])))
    assert part["stock"] == 1
    assert len(store._hass.bus.of("home_keeper_part_low_stock")) == 1


def test_b18_9_a_problem_clear_event_carries_the_recorded_ts(store, monkeypatch):
    # A clock that moves on each read, like the real one across the save.
    ticks = iter(NOW + timedelta(seconds=n) for n in range(100))
    monkeypatch.setattr(store_mod.dt_util, "now", lambda: next(ticks))
    meta = {"name": "Filter", "device_id": None, "area_id": None}
    entity = "binary_sensor.purifier_filter"
    _run(
        store.reconcile_problem_sensor_tasks(
            {entity: {**meta, "is_problem": True}}, config_entry_id="entry1"
        )
    )
    _run(
        store.reconcile_problem_sensor_tasks(
            {entity: {**meta, "is_problem": False}}, config_entry_id="entry1"
        )
    )
    task = next(iter(store._tasks.values()))
    completed = store._hass.bus.of("home_keeper_task_completed")
    assert len(completed) == 1
    assert completed[0]["completed_at"] == task["last_completed"]
    assert completed[0]["completed_at"] == task["completions"][-1]["ts"]


def _triggered(store, *, armed):
    task = _task(store, recurrence_type="triggered")
    task["next_due"] = NOW.isoformat() if armed else None
    return task


def test_x03_11_settle_skips_a_task_deleted_or_armed_since_the_decision(
    store, monkeypatch
):
    dormant = _triggered(store, armed=False)
    already = _triggered(store, armed=True)
    monkeypatch.setattr(
        store_mod,
        "_settle_use_tasks",
        lambda assets, tasks, now: (
            ["deleted-meanwhile", already["id"], dormant["id"]],
            False,
        ),
    )
    assert _run(store.settle_use_tasks()) is True
    triggered = store._hass.bus.of("home_keeper_task_triggered")
    assert [e["task_id"] for e in triggered] == [dormant["id"]]
    assert store._tasks[dormant["id"]]["next_due"] == NOW.isoformat()


def test_x03_11_settle_with_nothing_left_to_arm_reports_no_change(store, monkeypatch):
    already = _triggered(store, armed=True)
    monkeypatch.setattr(
        store_mod,
        "_settle_use_tasks",
        lambda assets, tasks, now: (["deleted-meanwhile", already["id"]], False),
    )
    assert _run(store.settle_use_tasks()) is False
    assert store._hass.bus.of("home_keeper_task_triggered") == []


def test_x08_2_delete_tasks_saves_once_and_fires_each_event(store):
    first = _task(store, name="One")
    second = _task(store, name="Two")
    asset = _asset(store)
    buy = _task(
        store,
        name="Buy AAA",
        source={"buy": {"asset_id": asset["id"], "part_id": asset["parts"][0]["id"]}},
    )
    saves = store._store.saves
    removed = _run(store.delete_tasks([first["id"], "gone", buy["id"], second["id"]]))
    assert [t["id"] for t in removed] == [first["id"], second["id"]]
    assert store._store.saves == saves + 1
    assert set(store._tasks) == {buy["id"]}
    deleted = store._hass.bus.of("home_keeper_task_deleted")
    assert [e["task_id"] for e in deleted] == [first["id"], second["id"]]


def test_x08_2_delete_tasks_with_nothing_to_delete_does_not_save(store):
    saves = store._store.saves
    assert _run(store.delete_tasks(["gone"])) == []
    assert store._store.saves == saves
    assert store._hass.bus.of("home_keeper_task_deleted") == []


def test_x02_2_a_closed_store_refuses_to_save(store):
    task = _task(store)
    _run(store.async_persist())
    saved = store._store.saves
    store.close()
    with raises_exactly(
        store_mod.StoreClosedError,
        "Home Keeper store is closed: a write started before an unload",
    ):
        _run(store.complete_task(task["id"]))
    assert store._store.saves == saved


def test_x02_2_the_unload_closes_the_store():
    import ast

    source = (_COMPONENT_DIR / "__init__.py").read_text(encoding="utf-8")
    unload = next(
        node
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.AsyncFunctionDef) and node.name == "async_unload_entry"
    )
    assert "coordinator.store.close()" in ast.unparse(unload)


# ── The entity id of the to-do list on task events (#467) ────────────────────


def test_task_events_carry_the_to_do_entity_id(store) -> None:
    """The logbook ties a task event to the to-do list by this key."""
    task = _task(store)
    _run(store.complete_task(task["id"]))
    assert store._hass.bus.of("home_keeper_task_completed")[-1]["entity_id"] is None
    store.todo_entity_id = "todo.home_keeper_tasks"
    _run(store.skip_task(task["id"]))
    _run(store.complete_task(task["id"]))
    for event in ("home_keeper_task_skipped", "home_keeper_task_completed"):
        assert store._hass.bus.of(event)[-1]["entity_id"] == "todo.home_keeper_tasks"


def test_a_moved_completion_reads_as_a_pair_of_logbook_rows(store) -> None:
    """A move fires uncompleted then completed. The rows name the 2 days (#467)."""
    events = sys.modules["hk.events"]
    task = _task(store)
    _run(store.complete_task(task["id"]))
    old_ts = store._tasks[task["id"]]["completions"][-1]["ts"]
    earlier = (NOW - timedelta(days=3)).isoformat()
    _run(store.move_completion(task["id"], old_ts, earlier))
    fired = NOW.timestamp()
    removed = store._hass.bus.of("home_keeper_task_uncompleted")[-1]
    added = store._hass.bus.of("home_keeper_task_completed")[-1]
    rows = [
        events.logbook_message(name, data, fired_ts=fired, tz=TZ)
        for name, data in (
            ("home_keeper_task_uncompleted", removed),
            ("home_keeper_task_completed", added),
        )
    ]
    assert rows == ["had a completion removed", "was completed on 2026-06-10"]
    # Move it back: the removed completion is now the one on another day.
    _run(store.move_completion(task["id"], earlier, old_ts))
    removed = store._hass.bus.of("home_keeper_task_uncompleted")[-1]
    added = store._hass.bus.of("home_keeper_task_completed")[-1]
    assert (
        events.logbook_message(
            "home_keeper_task_uncompleted", removed, fired_ts=fired, tz=TZ
        )
        == "had its completion on 2026-06-10 removed"
    )
    assert (
        events.logbook_message(
            "home_keeper_task_completed", added, fired_ts=fired, tz=TZ
        )
        == "was completed"
    )


# ── several consumables on 1 task (#493) ─────────────────────────────────────


def _water(store):
    """The reporter's case: 1 water system with 2 different filters in stock."""
    return _asset(
        store,
        name="Water system",
        parts=[
            {"name": "Sediment filter", "stock": 4, "reorder_at": 1},
            {"name": "Carbon filter", "stock": 2, "reorder_at": 1},
        ],
    )


def _links(asset, *quantities):
    out = []
    for part, quantity in zip(asset["parts"], quantities, strict=False):
        link = {"asset_id": asset["id"], "part_id": part["id"]}
        if quantity is not None:
            link["quantity"] = quantity
        out.append(link)
    return out


def test_493_a_task_takes_a_list_of_consumables(store):
    asset = _water(store)
    task = _task(store, source={GLUE: {"device_id": "dev1"}})
    linked = _run(store.set_task_consumables(task["id"], _links(asset, None, 2)))
    assert linked["source"] == {
        GLUE: {"device_id": "dev1"},
        "parts": _links(asset, None, 2),
    }
    [event] = store._hass.bus.of("home_keeper_task_updated")
    assert event["changed_fields"] == ["source"]
    assert event["source"]["parts"] == _links(asset, None, 2)


def test_493_the_single_link_call_writes_a_list_of_1(store):
    asset = _water(store)
    part = asset["parts"][1]
    task = _task(store)
    linked = _run(
        store.set_task_consumable(task["id"], asset["id"], part["id"], quantity=2)
    )
    assert linked["source"] == {
        "parts": [{"asset_id": asset["id"], "part_id": part["id"], "quantity": 2}]
    }


def test_493_the_single_link_call_replaces_the_whole_list(store):
    asset = _water(store)
    task = _task(store)
    _run(store.set_task_consumables(task["id"], _links(asset, None, None)))
    part = asset["parts"][0]
    linked = _run(store.set_task_consumable(task["id"], asset["id"], part["id"]))
    assert linked["source"] == {"parts": _links(asset, None)}


def test_493_an_empty_list_clears_every_link(store):
    asset = _water(store)
    task = _task(store, source={GLUE: {"device_id": "dev1"}})
    _run(store.set_task_consumables(task["id"], _links(asset, None, None)))
    cleared = _run(store.set_task_consumables(task["id"], []))
    assert cleared["source"] == {GLUE: {"device_id": "dev1"}}
    assert len(store._hass.bus.of("home_keeper_task_updated")) == 2


def test_493_the_same_list_again_is_a_no_op(store):
    asset = _water(store)
    task = _task(store)
    _run(store.set_task_consumables(task["id"], _links(asset, 1, 2)))
    saves = store._store.saves
    fired = len(store._hass.bus.fired)
    _run(store.set_task_consumables(task["id"], _links(asset, 1, 2)))
    assert (store._store.saves, len(store._hass.bus.fired)) == (saves, fired)


def test_493_an_empty_list_on_a_plain_task_is_a_no_op(store):
    task = _task(store)
    fired = len(store._hass.bus.fired)
    assert _run(store.set_task_consumables(task["id"], [])) is task
    assert task["source"] is None
    assert len(store._hass.bus.fired) == fired


def test_493_a_list_refuses_the_same_part_twice(store):
    asset = _water(store)
    task = _task(store)
    twice = _links(asset, None) + _links(asset, 2)
    message = f"the part {asset['parts'][0]['id']!r} is in the list twice"
    with raises_exactly(TaskValidationError, message):
        _run(store.set_task_consumables(task["id"], twice))
    assert task["source"] is None


def test_493_a_list_refuses_an_unknown_part_and_writes_nothing(store):
    asset = _water(store)
    task = _task(store)
    bad = [*_links(asset, None), {"asset_id": asset["id"], "part_id": "nope"}]
    message = f"asset {asset['id']!r} has no part 'nope'"
    with raises_exactly(TaskValidationError, message):
        _run(store.set_task_consumables(task["id"], bad))
    with raises_exactly(TaskValidationError, "unknown asset: 'gone'"):
        _run(
            store.set_task_consumables(
                task["id"], [{"asset_id": "gone", "part_id": "p"}]
            )
        )
    with raises_exactly(
        TaskValidationError, "linking a consumable needs both asset_id and part_id"
    ):
        _run(store.set_task_consumables(task["id"], [{"asset_id": asset["id"]}]))
    with raises_exactly(TaskValidationError, "quantity must be greater than zero"):
        _run(store.set_task_consumables(task["id"], _links(asset, 0)))
    assert task["source"] is None
    assert not store._hass.bus.fired


def test_493_a_list_has_a_limit(store):
    asset = _asset(
        store,
        parts=[
            {"name": f"P{n}", "stock": 1}
            for n in range(store_mod.MAX_CONSUMABLE_LINKS + 1)
        ],
    )
    task = _task(store)
    links = _links(asset, *([None] * len(asset["parts"])))
    with raises_exactly(
        TaskValidationError,
        f"a task takes at most {store_mod.MAX_CONSUMABLE_LINKS} consumables",
    ):
        _run(store.set_task_consumables(task["id"], links))
    linked = _run(
        store.set_task_consumables(task["id"], links[: store_mod.MAX_CONSUMABLE_LINKS])
    )
    assert len(linked["source"]["parts"]) == store_mod.MAX_CONSUMABLE_LINKS


def test_493_a_wear_task_takes_no_list(store):
    asset = _asset(store, parts=[{**_WEAR, "stock": 4}])
    _run(store.reconcile_part_tasks())
    task = next(iter(store._tasks.values()))
    with raises_exactly(
        TaskValidationError,
        "This task is auto-generated from an appliance wear part and is "
        "already linked to it — manage its part in the appliance editor.",
    ):
        _run(store.set_task_consumables(task["id"], _links(asset, None)))


def test_493_a_buy_reminder_takes_no_list(store):
    asset = _water(store)
    task = _task(store, name="Buy filter")
    task["source"] = {"buy": {"asset_id": asset["id"], "part_id": "p"}}
    with raises_exactly(
        TaskValidationError,
        "A buy reminder restocks its part, so it cannot be linked to a consumable.",
    ):
        _run(store.set_task_consumables(task["id"], _links(asset, None)))
    assert _run(store.set_task_consumables(task["id"], [])) is task


def test_493_an_unknown_task_raises_key_error(store):
    with pytest.raises(KeyError):
        _run(store.set_task_consumables("nope", []))


def test_493_add_task_refuses_the_list_namespace(store):
    with raises_exactly(
        TaskValidationError,
        "source keys ['parts'] are reserved for Home Keeper's own task reconcilers "
        "and cannot be set via add_task",
    ):
        _run(store.add_task({"name": "x", "source": {"parts": []}}))


def test_493_a_completion_draws_every_linked_part(store):
    asset = _water(store)
    sediment, carbon = asset["parts"]
    task = _task(store)
    _run(store.set_task_consumables(task["id"], _links(asset, 2, None)))
    _run(store.complete_task(task["id"]))
    assert (sediment["stock"], carbon["stock"]) == (2, 1)
    entry = store._tasks[task["id"]]["completions"][-1]
    assert entry["stock_drawn"] == [
        {"asset_id": asset["id"], "part_id": sediment["id"], "quantity": 2},
        {"asset_id": asset["id"], "part_id": carbon["id"], "quantity": 1},
    ]
    assert entry["last_replaced_before"] == [
        {"asset_id": asset["id"], "part_id": sediment["id"], "last_replaced": None},
        {"asset_id": asset["id"], "part_id": carbon["id"], "last_replaced": None},
    ]
    assert sediment["last_replaced"] == carbon["last_replaced"] == "2026-06-13"
    # Each part fires its own crossing.
    [low] = store._hass.bus.of("home_keeper_part_low_stock")
    assert low["part_id"] == carbon["id"]


def test_493_the_undo_gives_back_every_part(store):
    asset = _water(store)
    sediment, carbon = asset["parts"]
    sediment["last_replaced"] = "2026-01-02"
    task = _task(store)
    _run(store.set_task_consumables(task["id"], _links(asset, 2, None)))
    _run(store.complete_task(task["id"]))
    _run(store.delete_completion(task["id"], _completed_ts(store, task["id"])))
    assert (sediment["stock"], carbon["stock"]) == (4, 2)
    assert (sediment["last_replaced"], carbon["last_replaced"]) == ("2026-01-02", None)
    [restocked] = store._hass.bus.of("home_keeper_part_restocked")
    assert restocked["part_id"] == carbon["id"]


def test_493_a_move_restamps_every_part(store):
    asset = _water(store)
    task = _task(store)
    _run(store.set_task_consumables(task["id"], _links(asset, None, None)))
    _run(store.complete_task(task["id"]))
    new = datetime(2026, 6, 2, 9, tzinfo=TZ).isoformat()
    _run(store.move_completion(task["id"], _completed_ts(store, task["id"]), new))
    assert [p["last_replaced"] for p in asset["parts"]] == ["2026-06-02"] * 2


def test_493_a_missing_part_is_skipped_and_the_rest_still_draw(store):
    asset = _water(store)
    sediment, carbon = asset["parts"]
    task = _task(store)
    _run(store.set_task_consumables(task["id"], _links(asset, None, None)))
    asset["parts"].remove(sediment)
    _run(store.complete_task(task["id"]))
    assert carbon["stock"] == 1
    entry = store._tasks[task["id"]]["completions"][-1]
    assert [d["part_id"] for d in entry["stock_drawn"]] == [carbon["id"]]


def test_493_a_link_to_a_deleted_appliance_draws_nothing(store):
    asset = _water(store)
    task = _task(store)
    _run(store.set_task_consumables(task["id"], _links(asset, None, None)))
    del store._assets[asset["id"]]
    _run(store.complete_task(task["id"]))
    entry = store._tasks[task["id"]]["completions"][-1]
    assert "stock_drawn" not in entry
    assert "last_replaced_before" not in entry


def test_493_a_task_with_an_empty_list_completes_as_a_plain_task(store):
    task = _task(store, source={"parts": []})
    _run(store.complete_task(task["id"]))
    entry = store._tasks[task["id"]]["completions"][-1]
    assert "stock_drawn" not in entry
    assert "last_replaced_before" not in entry


def test_493_an_old_link_loads_into_the_list(store):
    asset = _water(store)
    part = asset["parts"][0]
    legacy = _task(store)
    legacy["source"] = {
        "part": {
            "asset_id": asset["id"],
            "part_id": part["id"],
            "manual": True,
            "quantity": 2,
        },
        GLUE: {"device_id": "dev1"},
    }
    store._store.data = {"tasks": dict(store._tasks), "assets": dict(store._assets)}
    _run(store.load())
    loaded = store._tasks[legacy["id"]]
    assert loaded["source"] == {
        GLUE: {"device_id": "dev1"},
        "parts": [{"asset_id": asset["id"], "part_id": part["id"], "quantity": 2}],
    }
    assert store._store.saves == 1, "the migration is saved once"
    _run(store.load())
    assert store._store.saves == 1, "a migrated document is not saved again"
    # It behaves as before: the completion draws the link's 2.
    _run(store.complete_task(legacy["id"]))
    assert store._assets[asset["id"]]["parts"][0]["stock"] == 2


def test_493_an_old_completion_entry_still_undoes(store):
    # A completion stored before the lists: 1 dict and 1 bare date.
    asset = _water(store)
    part = asset["parts"][0]
    task = _task(store)
    _run(store.set_task_consumable(task["id"], asset["id"], part["id"], quantity=2))
    _run(store.complete_task(task["id"]))
    entry = store._tasks[task["id"]]["completions"][-1]
    entry["stock_drawn"] = {
        "asset_id": asset["id"],
        "part_id": part["id"],
        "quantity": 2,
    }
    entry["last_replaced_before"] = "2026-01-02"
    _run(store.delete_completion(task["id"], entry["ts"]))
    assert part["stock"] == 4
    assert part["last_replaced"] == "2026-01-02"


def test_493_mixed_old_and_new_tasks_each_draw_their_parts(store):
    asset = _water(store)
    sediment, carbon = asset["parts"]
    old = _task(store, name="Old")
    old["source"] = {
        "part": {"asset_id": asset["id"], "part_id": sediment["id"], "manual": True}
    }
    new = _task(store, name="New")
    _run(store.set_task_consumables(new["id"], _links(asset, None, 2)))
    # The old shape reaches a running store only through a load, which migrates it.
    store._store.data = {"tasks": dict(store._tasks), "assets": dict(store._assets)}
    _run(store.load())
    sediment, carbon = store._assets[asset["id"]]["parts"]
    _run(store.complete_task(old["id"]))
    _run(store.complete_task(new["id"]))
    assert (sediment["stock"], carbon["stock"]) == (2, 0)


def test_493_removing_1_part_keeps_the_other_link(store):
    asset = _water(store)
    sediment, carbon = asset["parts"]
    task = _task(store)
    _run(store.set_task_consumables(task["id"], _links(asset, None, None)))
    asset["parts"].remove(sediment)
    _run(store.reconcile_part_tasks())
    assert store._tasks[task["id"]]["source"] == {
        "parts": [{"asset_id": asset["id"], "part_id": carbon["id"]}]
    }


def test_493_deleting_an_appliance_keeps_links_to_other_appliances(store):
    water = _water(store)
    other = _asset(store, name="Fridge", parts=[{"name": "Fridge filter", "stock": 1}])
    task = _task(store, source={GLUE: {"device_id": "dev1"}})
    links = _links(water, None) + _links(other, None)
    _run(store.set_task_consumables(task["id"], links))
    _run(store.delete_asset(water["id"]))
    assert store._tasks[task["id"]]["source"] == {
        GLUE: {"device_id": "dev1"},
        "parts": _links(other, None),
    }
    _run(store.delete_asset(other["id"]))
    assert store._tasks[task["id"]]["source"] == {GLUE: {"device_id": "dev1"}}


# ── review fixes (#493) ──────────────────────────────────────────────────────


def test_493_r1_undo_does_not_stamp_a_part_linked_after_the_older_completion(store):
    # Linked to the sediment filter only, completed on 1 June. The carbon filter is
    # linked later, and today's completion is undone: the carbon filter was never
    # replaced on 1 June, so it goes back to no date.
    asset = _water(store)
    sediment, carbon = asset["parts"]
    task = _task(store)
    _run(store.set_task_consumables(task["id"], _links(asset, None)))
    _run(
        store.complete_task(task["id"], completed_at=datetime(2026, 6, 1, 9, tzinfo=TZ))
    )
    _run(store.set_task_consumables(task["id"], _links(asset, None, None)))
    _run(store.complete_task(task["id"]))
    _run(store.delete_completion(task["id"], _completed_ts(store, task["id"])))
    assert carbon["last_replaced"] is None
    assert sediment["last_replaced"] == "2026-06-01"


def test_493_r1_undo_falls_back_to_the_last_completion_that_stamped_the_part(store):
    asset = _water(store)
    sediment, carbon = asset["parts"]
    task = _task(store)
    _run(store.set_task_consumables(task["id"], _links(asset, None, None)))
    _run(
        store.complete_task(task["id"], completed_at=datetime(2026, 6, 1, 9, tzinfo=TZ))
    )
    _run(store.complete_task(task["id"]))
    _run(store.delete_completion(task["id"], _completed_ts(store, task["id"])))
    assert sediment["last_replaced"] == carbon["last_replaced"] == "2026-06-01"


def _old_entry(store, task, part, last_replaced, *, drawn=True):
    """The last completion of *task*, rewritten in the shape before the lists."""
    entry = store._tasks[task["id"]]["completions"][-1]
    entry["last_replaced_before"] = last_replaced
    if drawn:
        entry["stock_drawn"] = {
            "asset_id": part["asset_id"],
            "part_id": part["part_id"],
            "quantity": 1,
        }
    else:
        entry.pop("stock_drawn", None)
    return entry


def test_493_r2_an_old_bare_date_goes_to_the_part_its_draw_names(store):
    # The old entry drew the carbon filter. The links were reordered since, so the
    # first link is now the sediment filter. The bare date belongs to the carbon one.
    asset = _water(store)
    sediment, carbon = asset["parts"]
    task = _task(store)
    _run(store.set_task_consumables(task["id"], _links(asset, None, None)[::-1]))
    _run(store.complete_task(task["id"]))
    link_carbon = {"asset_id": asset["id"], "part_id": carbon["id"]}
    entry = _old_entry(store, task, link_carbon, "2026-01-02")
    sediment["last_replaced"] = "2026-06-13"  # as the completion stamped it
    _run(store.set_task_consumables(task["id"], _links(asset, None, None)))
    _run(store.delete_completion(task["id"], entry["ts"]))
    assert carbon["last_replaced"] == "2026-01-02"
    assert sediment["last_replaced"] == "2026-06-13", "not the part of the old date"


def test_493_r2_an_old_bare_date_with_no_draw_needs_exactly_1_link(store):
    asset = _water(store)
    sediment, carbon = asset["parts"]
    task = _task(store)
    _run(store.set_task_consumables(task["id"], _links(asset, None, None)))
    _run(store.complete_task(task["id"]))
    link = {"asset_id": asset["id"], "part_id": sediment["id"]}
    entry = _old_entry(store, task, link, "2026-01-02", drawn=False)
    _run(store.delete_completion(task["id"], entry["ts"]))
    # 2 links and no draw to name the part: the bare date goes nowhere.
    assert sediment["last_replaced"] == carbon["last_replaced"] == "2026-06-13"

    single = _task(store, name="Single")
    _run(store.set_task_consumables(single["id"], _links(asset, None)))
    _run(store.complete_task(single["id"]))
    entry = _old_entry(store, single, link, "2026-01-03", drawn=False)
    _run(store.delete_completion(single["id"], entry["ts"]))
    assert sediment["last_replaced"] == "2026-01-03"


def test_493_r1_a_wear_completion_from_before_b01_3_still_counts_on_undo(store):
    # An entry stored before last_replaced_before existed has no key. On the 1 part
    # of a wear task it still counts as a replacement of that part.
    part, task = _wear_part_with_date(store)
    _run(
        store.complete_task(task["id"], completed_at=datetime(2026, 6, 1, 9, tzinfo=TZ))
    )
    old = store._tasks[task["id"]]["completions"][-1]
    old.pop("last_replaced_before")
    old.pop("stock_drawn", None)
    _run(store.complete_task(task["id"]))
    _run(store.delete_completion(task["id"], _completed_ts(store, task["id"])))
    assert part["last_replaced"] == "2026-06-01"


# ── a paused companion and its device entities ──────────────────────────────


def _companion_task(store, *, device_id):
    task = _task(
        store,
        device_id=device_id,
        source={
            "declarative_companion": {
                "spec_id": "spec1",
                "entity_registry_id": "reg1",
                "entity_id": "sensor.x",
            }
        },
    )
    return task


def test_pausing_a_companion_reports_the_entity_set_of_a_device_task(store):
    # A disabled task owns no device entities, so the pause must ask for the reload
    # that removes them. The store said the entity set never changes on a pause.
    task = _companion_task(store, device_id="dev1")
    assert _run(store.pause_declarative_companion_tasks("spec1")) is True
    assert store._tasks[task["id"]]["enabled"] is False
    # Paused already: nothing changes again.
    assert _run(store.pause_declarative_companion_tasks("spec1")) is False


def test_pausing_a_companion_task_with_no_device_needs_no_reload(store):
    task = _companion_task(store, device_id=None)
    assert _run(store.pause_declarative_companion_tasks("spec1")) is False
    assert store._tasks[task["id"]]["enabled"] is False
    assert store._hass.bus.of("home_keeper_task_updated")


@pytest.mark.parametrize(
    ("quantity", "message"),
    [
        (10_001, "quantity must be <= 10000"),
        (1e300, "quantity must be <= 10000"),
        (float("inf"), "quantity must be a number"),
        (float("nan"), "quantity must be a number"),
        (-1, "quantity must not be negative"),
    ],
)
def test_a_link_quantity_has_a_finite_range(store, quantity, message):
    asset = _asset(store)
    part = asset["parts"][0]
    task = _task(store)
    with raises_exactly(TaskValidationError, message):
        _run(
            store.set_task_consumable(
                task["id"], asset["id"], part["id"], quantity=quantity
            )
        )


def test_a_task_takes_at_most_20_consumable_links(store):
    asset = _asset(store, parts=[{"name": f"P{n}", "stock": 1} for n in range(21)])
    task = _task(store)
    links = [{"asset_id": asset["id"], "part_id": p["id"]} for p in asset["parts"]]
    with pytest.raises(TaskValidationError):
        _run(store.set_task_consumables(task["id"], links))


# ── the rule check runs in the executor ─────────────────────────────────────
class _ExecutorHass(_FakeHass):
    def __init__(self) -> None:
        super().__init__()
        self.jobs: list[tuple] = []

    async def async_add_executor_job(self, target, *args):
        self.jobs.append((target, *args))
        return await asyncio.to_thread(target, *args)


@pytest.fixture
def executor_store():
    prior = store_mod.Store
    store_mod.Store = _FakeStore
    try:
        yield store_mod.HomeKeeperStore(_ExecutorHass())
    finally:
        store_mod.Store = prior


_RULE = "FREQ=WEEKLY;BYDAY=MO"
_FIXED = {"name": "Bins", "rrule": _RULE, "anchor": "2026-06-08T07:00:00-04:00"}


def test_add_task_checks_the_rule_in_the_executor(executor_store):
    recurrence = sys.modules["hk.recurrence"]
    _run(executor_store.add_task(dict(_FIXED)))
    assert executor_store._hass.jobs == [(recurrence.warm_rule, _RULE)]


def test_update_task_checks_a_new_rule_in_the_executor(executor_store):
    recurrence = sys.modules["hk.recurrence"]
    task = _run(executor_store.add_task(dict(_FIXED)))
    executor_store._hass.jobs.clear()
    _run(executor_store.update_task(task["id"], {"rrule": "FREQ=WEEKLY;BYDAY=TU"}))
    assert executor_store._hass.jobs == [(recurrence.warm_rule, "FREQ=WEEKLY;BYDAY=TU")]


def test_update_task_without_a_rule_uses_no_executor(executor_store):
    task = _run(executor_store.add_task(dict(_FIXED)))
    executor_store._hass.jobs.clear()
    _run(executor_store.update_task(task["id"], {"name": "Bins out"}))
    assert executor_store._hass.jobs == []


def test_a_rule_with_no_date_is_still_refused_after_the_check(executor_store):
    with pytest.raises(TaskValidationError, match="the rule has no dates"):
        _run(
            executor_store.add_task(
                {**_FIXED, "rrule": "FREQ=DAILY;BYMONTH=2;BYMONTHDAY=31"}
            )
        )


# ── a raised limit clears the task that only the old limit made due ──────────
_COUNTED = {
    "name": "Coating",
    "type": "wear",
    "last_replaced": "2026-01-13",
    "replace_interval": 30,
    "replace_unit": "uses",
    "replace_also_every": {"interval": 3, "unit": "months"},
}
_RAISED = {
    "replace_interval": 250,
    "replace_also_every": {"interval": 12, "unit": "months"},
}


def _due_coating(store):
    """A coating past its 3 months, and its replacement task, which is due."""
    asset = _asset(store, parts=[_COUNTED])
    _run(store.reconcile_part_tasks())
    _run(store.settle_use_tasks())
    [task] = [t for t in store._tasks.values() if t["next_due"]]
    store._hass.bus.fired.clear()
    return asset, task


def test_an_import_that_raises_the_limits_clears_the_due_task(store):
    asset, task = _due_coating(store)
    _import_merge(store, asset, [{**asset["parts"][0], **_RAISED}])
    assert store._tasks[task["id"]]["next_due"] is None
    assert store._tasks[task["id"]]["completions"] == []
    assert [e["changed_fields"] for e in _updated(store)] == [["next_due"]]


def test_an_import_that_writes_the_task_keeps_the_schedule_of_the_file(store):
    asset, task = _due_coating(store)
    _import_merge(
        store,
        asset,
        [{**asset["parts"][0], **_RAISED}],
        tasks_to_write=[(task["id"], dict(task), False)],
    )
    assert store._tasks[task["id"]]["next_due"] == task["next_due"]
    assert _updated(store) == []


@pytest.mark.parametrize(("raised", "due"), [(500, False), (110, True)])
def test_a_companion_with_a_raised_target_clears_its_due_task(
    store, monkeypatch, raised, due
):
    dc = sys.modules["hk.declarative_companions"]
    watcher = types.SimpleNamespace(
        read_condition=lambda hass, task, now: task["sensor"]["target"] <= 120,
        async_forget_edge=lambda hass, task_id: None,
    )
    monkeypatch.setattr(store_mod, "sensor_watcher", watcher)
    key = ("spec1", "reg1")
    entity_id = "sensor.printer_hours"
    entity = {
        "entity_registry_id": "reg1",
        "entity_id": entity_id,
        "device_id": None,
        "area_id": None,
    }

    def reconcile(target):
        sensor = {"entity_id": entity_id, "mode": "usage", "target": target}
        spec = dc.normalize_declarative_companion(
            {
                "id": "spec1",
                "name": "Hours",
                "selection": {"target_integration": "demo"},
                "trigger": {"mode": "usage", "target": target},
                "task_template": {"name_template": "Grease"},
            }
        )
        match = {"entity_registry_id": "reg1", "entity": entity, "sensor": sensor}
        _run(
            store.reconcile_declarative_companion_tasks(
                spec, {key: match}, {key: ("Grease", "")}, config_entry_id="e"
            )
        )

    reconcile(100)
    [task] = store._tasks.values()
    task["sensor"]["baseline"] = 0
    _run(store.trigger_task(task["id"], cause="limit"))

    reconcile(raised)

    [task] = store._tasks.values()
    assert (task["next_due"] is not None) is due
    fields = ["sensor"] if due else ["next_due", "sensor"]
    assert [e["changed_fields"] for e in _updated(store)] == [fields]
    assert task["completions"] == []
