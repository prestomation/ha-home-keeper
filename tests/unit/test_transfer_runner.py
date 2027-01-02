"""The Home Assistant half of import and export: ``transfer_runner.py``.

``transfer.py`` decides what an import does and is tested on its own. This suite
drives the runner that the service and its websocket twin share, with fakes for the
registries and the store, for two things only the runner can get wrong:

* **B04-1.** The runner read ``.id`` off each item of ``DeviceRegistry.devices``.
  Before Home Assistant 2026.9 those items are id strings, so every import and every
  dry run failed. From 2026.9 the collection lists main devices only, so a child
  device read as not on this install.
* **B03-3.** PyYAML is pure Python here, so reading or writing a large document
  takes seconds. The runner must do that work in the executor, off the event loop.

The module is loaded under the synthetic ``hk`` package by ``transfer_harness``.
Its HA-importing siblings (``devices``, ``coordinator``, ``companions``) are faked
only while it loads, so the fakes do not leak into the suites that load the real
ones.
"""

from __future__ import annotations

import asyncio
import dataclasses
import tempfile
import threading
import types
from collections import UserDict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import hk_transfer as tr
import pytest
from transfer_harness import FakeHass, load_runner

_COMPONENT_DIR = (
    Path(__file__).resolve().parent.parent.parent / "custom_components" / "home_keeper"
)
TZ = timezone(timedelta(hours=-4))
NOW = datetime(2026, 6, 13, 10, tzinfo=TZ)


runner = load_runner()


class _Device:
    def __init__(self, device_id: str) -> None:
        self.id = device_id


class _DeviceItems(UserDict):
    """The pre-2026.9 ``devices``: a ``UserDict`` keyed by id, so it iterates ids."""


class _OldRegistry:
    def __init__(self, *devices: _Device) -> None:
        self.devices = _DeviceItems({d.id: d for d in devices})

    def async_get(self, device_id):
        return self.devices.get(device_id)


class _NewRegistry:
    """2026.9: ``devices`` lists main devices; ``async_get`` answers a child too."""

    def __init__(self, main: list[_Device], children: list[_Device]) -> None:
        self.devices = list(main)
        self._by_id = {d.id: d for d in [*main, *children]}

    def async_get(self, device_id):
        return self._by_id.get(device_id)


class _Store:
    def __init__(self, tasks=None, assets=None) -> None:
        self._tasks = tasks or {}
        self._assets = assets or {}

    def get_tasks(self):
        return self._tasks

    def get_assets(self):
        return self._assets

    def list_tasks(self):
        return list(self._tasks.values())

    def list_assets(self):
        return list(self._assets.values())


class _Hass(FakeHass):
    def __init__(self) -> None:
        super().__init__(Path(tempfile.mkdtemp()))


def _coord(store: _Store | None = None) -> Any:
    async def _refresh_entities() -> None:
        return None

    return types.SimpleNamespace(
        store=store or _Store(),
        entry=types.SimpleNamespace(entry_id="e"),
        async_refresh_entities=_refresh_entities,
    )


def _dry_run(registry, document) -> dict:
    runner.dr = types.SimpleNamespace(async_get=lambda hass: registry)
    data = {"document": document, "dry_run": True}
    return asyncio.run(runner.async_import_document(_Hass(), _coord(), data))


def _tasks_on(*device_ids: str) -> dict:
    return {
        "home_keeper": {"format": 1},
        "tasks": [
            {"name": f"Task {i}", "device_id": device_id}
            for i, device_id in enumerate(device_ids)
        ],
    }


def _device_warnings(report: dict) -> list[str]:
    return [p["path"] for p in report["problems"] if p["path"].endswith("device_id")]


def test_b04_1_a_dry_run_works_on_the_pre_2026_9_registry():
    report = _dry_run(_OldRegistry(_Device("dev-a")), _tasks_on("dev-a", "dev-gone"))
    assert report["ok"] is True
    assert report["dry_run"] is True
    assert _device_warnings(report) == ["tasks[1].device_id"]


def test_b04_1_a_task_on_a_child_device_keeps_its_device():
    registry = _NewRegistry([_Device("dev-a")], [_Device("dev-child")])
    report = _dry_run(registry, _tasks_on("dev-a", "dev-child", "dev-gone"))
    assert report["ok"] is True
    assert _device_warnings(report) == ["tasks[2].device_id"]


def test_b03_3_the_import_reads_its_text_off_the_event_loop(monkeypatch):
    threads: list[int] = []
    original = tr.parse_document

    def spy(text):
        threads.append(threading.get_ident())
        return original(text)

    monkeypatch.setattr(tr, "parse_document", spy)
    loop_thread: list[int] = []
    hass = _Hass()  # made before the loop: its temp dir is a blocking call

    async def run():
        loop_thread.append(threading.get_ident())
        runner.dr = types.SimpleNamespace(async_get=lambda hass: _OldRegistry())
        data = {"document": "home_keeper: {format: 1}\ntasks: []\n", "dry_run": True}
        return await runner.async_import_document(hass, _coord(), data)

    report = asyncio.run(run())
    assert report["ok"] is True
    assert len(threads) == 1
    assert threads[0] != loop_thread[0]


@pytest.mark.parametrize("dry_run", [True, False])
def test_b03_3_a_syntax_error_from_the_executor_is_a_problem_row(dry_run):
    runner.dr = types.SimpleNamespace(async_get=lambda hass: _OldRegistry())
    data = {"document": "tasks: [\n", "dry_run": dry_run}
    report = asyncio.run(runner.async_import_document(_Hass(), _coord(), data))
    assert report["ok"] is False
    assert report["dry_run"] is dry_run
    (problem,) = report["problems"]
    assert problem["path"].startswith("line ")
    assert problem["message"].startswith("this file is not valid YAML")


def test_b03_3_the_export_writes_its_yaml_off_the_event_loop(monkeypatch):
    calls: list[tuple[int, Any]] = []
    original = tr.document_to_yaml

    def spy(document):
        calls.append((threading.get_ident(), document))
        return original(document)

    monkeypatch.setattr(tr, "document_to_yaml", spy)
    task = tr.models.build_task({"name": "Furnace filter"}, now=NOW)
    store = _Store(tasks={task["id"]: task})
    loop_thread: list[int] = []
    hass = _Hass()  # made before the loop: its temp dir is a blocking call

    async def run():
        loop_thread.append(threading.get_ident())
        return await runner.async_export_document(hass, _coord(store), {})

    result = asyncio.run(run())
    ((thread, handed),) = calls
    assert thread != loop_thread[0]
    # The executor gets its own copy, and the text says what the document says.
    assert handed == result["document"]
    assert handed is not result["document"]
    assert tr.parse_document(result["yaml"]) == result["document"]


# ── X03-6: a task that changes during provisioning keeps the change ──────────


class _WritingStore(_Store):
    """A store that applies an import, as ``store.async_import_records`` does."""

    def __init__(self, tasks=None, assets=None) -> None:
        super().__init__(tasks, assets)
        self.task_writes: list[tuple[str, dict, bool]] = []
        self.new_units: list[Any] = []

    def get_asset(self, asset_id):
        return self._assets.get(asset_id)

    async def async_import_records(
        self, *, assets_to_write, tasks_to_write, new_units=({}, {})
    ):
        for asset_id, record, _is_new in assets_to_write:
            self._assets[asset_id] = record
        for task_id, record, is_new in tasks_to_write:
            self._tasks[task_id] = record
            self.task_writes.append((task_id, record, is_new))
        self.new_units.append(new_units)
        await asyncio.sleep(0)
        return ("moved", "stocks") if assets_to_write else new_units

    async def reconcile_part_tasks(self):
        return False

    async def reconcile_buy_tasks(self):
        return False


class _ReloadingHass(_Hass):
    """A hass whose config entries reload (``FakeHass`` counts the reloads)."""


def test_x03_6_a_completion_during_provisioning_is_not_overwritten(monkeypatch):
    stored = tr.models.build_task({"name": "Furnace filter"}, now=NOW)
    gone = tr.models.build_task({"name": "Old task"}, now=NOW)
    store = _WritingStore(tasks={stored["id"]: stored, gone["id"]: gone})
    done_at = NOW + timedelta(minutes=1)

    async def provision(hass, entry, store_):
        # A completion and a delete land while the device is provisioned.
        task = dict(store_.get_tasks()[stored["id"]])
        tr.recurrence.apply_completion(task, done_at, now=done_at)
        store_.get_tasks()[stored["id"]] = task
        del store_.get_tasks()[gone["id"]]

    monkeypatch.setattr(runner.devices, "async_reconcile_assets", provision)
    runner.dr = types.SimpleNamespace(async_get=lambda hass: _OldRegistry())
    document = {
        "home_keeper": {"format": 1},
        "appliances": [{"name": "Furnace"}],
        "tasks": [
            {"id": stored["id"], "name": "Furnace filter", "notes": "MERV 13"},
            {"name": "New task", "id": "not-a-uuid"},
        ],
    }
    report = asyncio.run(
        runner.async_import_document(
            _ReloadingHass(), _coord(store), {"document": document}
        )
    )

    assert report["ok"] is True
    written = store.get_tasks()[stored["id"]]
    assert written["notes"] == "MERV 13"
    assert written["last_completed"] == done_at.isoformat()
    assert len(written["completions"]) == 1
    # The deleted task is not in the document, so it stays deleted.
    assert gone["id"] not in store.get_tasks()
    # The report names the ids that were written.
    reported = {r["name"]: r["id"] for r in report["records"]}
    assert {tid for tid, _r, _n in store.task_writes} == {
        reported["Furnace filter"],
        reported["New task"],
    }


@pytest.mark.parametrize("second_plan", [True, False])
def test_only_a_task_of_the_first_plan_gets_the_new_units(monkeypatch, second_plan):
    """A second plan starts from the stored tasks, which are in the new units."""
    store = _WritingStore()

    async def provision(hass, entry, store_):
        return None

    monkeypatch.setattr(runner.devices, "async_reconcile_assets", provision)
    runner.dr = types.SimpleNamespace(async_get=lambda hass: _OldRegistry())
    if not second_plan:
        fault = tr.Problem("tasks", 0, "tasks[0]", "no")
        monkeypatch.setattr(
            tr,
            "replan_tasks",
            lambda _document, plan, **_kwargs: dataclasses.replace(
                plan, problems=(fault,)
            ),
        )
    document = {
        "home_keeper": {"format": 1},
        "appliances": [{"name": "Furnace"}],
        "tasks": [{"name": "Furnace filter"}],
    }
    asyncio.run(
        runner.async_import_document(
            _ReloadingHass(), _coord(store), {"document": document}
        )
    )
    empty = ({}, {})
    assert store.new_units == [empty, empty if second_plan else ("moved", "stocks")]


# ── the plan of an import runs off the event loop ────────────────────────────


def test_the_import_plan_runs_off_the_event_loop(monkeypatch):
    calls: list[tuple[int, dict[str, Any]]] = []
    original = tr.plan_import

    def spy(document, **kwargs):
        calls.append((threading.get_ident(), kwargs))
        return original(document, **kwargs)

    monkeypatch.setattr(tr, "plan_import", spy)
    stored = tr.models.build_task({"name": "Furnace filter"}, now=NOW)
    store = _Store(tasks={stored["id"]: stored})
    loop_thread: list[int] = []
    hass = _Hass()  # made before the loop: its temp dir is a blocking call

    async def run():
        loop_thread.append(threading.get_ident())
        runner.dr = types.SimpleNamespace(
            async_get=lambda hass: _OldRegistry(_Device("dev-a"))
        )
        data = {"document": _tasks_on("dev-a", "dev-gone"), "dry_run": True}
        return await runner.async_import_document(hass, _coord(store), data)

    report = asyncio.run(run())
    assert report["ok"] is True
    assert _device_warnings(report) == ["tasks[1].device_id"]
    ((thread, kwargs),) = calls
    assert thread != loop_thread[0]
    # The plan reads plain copies that were made on the loop.
    assert kwargs["tasks"] == store.get_tasks()
    assert kwargs["tasks"] is not store.get_tasks()
    assert kwargs["tasks"][stored["id"]] is not stored
    assert kwargs["device_ids"] == {"dev-a"}


def test_a_completion_while_the_import_plans_is_kept(monkeypatch):
    stored = tr.models.build_task({"name": "Furnace filter"}, now=NOW)
    store = _WritingStore(tasks={stored["id"]: stored})
    done_at = NOW + timedelta(minutes=1)
    original = tr.plan_import

    def plan_then_complete(document, **kwargs):
        plan = original(document, **kwargs)
        # A completion lands in the store while the plan is made.
        task = dict(store.get_tasks()[stored["id"]])
        tr.recurrence.apply_completion(task, done_at, now=done_at)
        store.get_tasks()[stored["id"]] = task
        return plan

    monkeypatch.setattr(tr, "plan_import", plan_then_complete)
    runner.dr = types.SimpleNamespace(async_get=lambda hass: _OldRegistry())
    document = {
        "home_keeper": {"format": 1},
        "tasks": [{"id": stored["id"], "name": "Furnace filter", "notes": "MERV 13"}],
    }
    report = asyncio.run(
        runner.async_import_document(
            _ReloadingHass(), _coord(store), {"document": document}
        )
    )

    assert report["ok"] is True
    written = store.get_tasks()[stored["id"]]
    assert written["notes"] == "MERV 13"
    assert written["last_completed"] == done_at.isoformat()
    assert len(written["completions"]) == 1
