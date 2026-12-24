"""Unit tests for the coordinator's one-off purge → deferred reload (N5).

``HomeKeeperCoordinator._purge_expired_one_offs`` auto-deletes completed one-off
tasks past the retention window. ``store.delete_task`` only mutates the store — the
entity registry is cleaned by reloading the config entry. So when a purged task owned
per-task entities (device-attached + enabled) the coordinator must trigger an entry
reload; and because the purge runs inside ``_async_update_data`` (the coordinator's
own refresh), that reload must be **deferred** via ``hass.async_create_task`` rather
than awaited inline (awaiting inline would tear down this coordinator mid-refresh).

The coordinator imports Home Assistant heavily, so — like ``test_calendar.py`` — we
load it over the shared stub tree in ``ha_stubs.py``, register fakes for its
HA-aware sibling modules, then load ``coordinator.py`` under the synthetic ``hk``
package and drive ``_purge_expired_one_offs`` against a fake store/hass. The real
store/entity wiring is exercised by the integration suite.
"""

from __future__ import annotations

import asyncio
import importlib.util
import sys
import types
from datetime import datetime, timedelta, timezone
from pathlib import Path

import hk_options as real_options  # type: ignore[import-not-found]
from fakes import FakeTaskSnapshotStore
from ha_stubs import install_ha_stubs

_COMPONENT_DIR = (
    Path(__file__).resolve().parent.parent.parent / "custom_components" / "home_keeper"
)

TZ = timezone(timedelta(hours=-4))
NOW = datetime(2026, 6, 1, tzinfo=TZ)


def _load_coordinator():
    """Load ``coordinator.py`` under ``hk`` with fake HA-aware sibling modules."""
    existing = sys.modules.get("hk.coordinator")
    # ``test_calendar.py`` registers a bare *stub* ``hk.coordinator`` (just a
    # ``HomeKeeperCoordinator`` placeholder) to satisfy calendar.py's relative
    # import. Only reuse a module that's the *real* one (carries the const import).
    if existing is not None and hasattr(existing, "OPTION_ONE_OFF_RETENTION_DAYS"):
        return existing
    sys.modules.pop("hk.coordinator", None)
    install_ha_stubs()

    # Fake the HA-aware siblings coordinator imports so we don't drag in the whole
    # integration surface. models/recurrence/transitions are the real pure modules
    # (loaded by tests/conftest.py); companions/notifier/options/store are fakes.
    companions = types.ModuleType("hk.companions")
    companions.async_reconcile = lambda hass: None
    sys.modules["hk.companions"] = companions

    notifier = types.ModuleType("hk.notifier")

    async def _async_send_auto(hass, coord, kinds):  # pragma: no cover - unused
        return None

    notifier.async_send_auto = _async_send_auto
    sys.modules["hk.notifier"] = notifier

    options = types.ModuleType("hk.options")
    options.current_options = lambda entry: entry.options
    # The grace is the real one: the tests below lower the retention through the
    # real ``async_set_options`` and then watch the purge that reads it.
    options.take_retention_grace = real_options.take_retention_grace
    # The live options apply (#467) uses the real pure rules.
    for name in (
        "APPLY_DUE_TIME",
        "APPLY_NOTIFICATIONS",
        "APPLY_PROBLEM_SYNC",
        "APPLY_SHOPPING",
        "APPLY_TODO_LISTS",
        "APPLY_TASK_ENTITIES",
        "apply_steps",
        "due_time_of",
        "reload_needed",
    ):
        setattr(options, name, getattr(real_options, name))
    sys.modules["hk.options"] = options

    store_mod = types.ModuleType("hk.store")

    class HomeKeeperStore:
        pass

    store_mod.HomeKeeperStore = HomeKeeperStore
    sys.modules["hk.store"] = store_mod

    spec = importlib.util.spec_from_file_location(
        "hk.coordinator", str(_COMPONENT_DIR / "coordinator.py")
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["hk.coordinator"] = module
    spec.loader.exec_module(module)
    # Pin the coordinator's clock to our fixed NOW directly on the loaded module, so
    # the purge is deterministic. The shared ``homeassistant.util.dt`` stub keeps no
    # clock of its own — its ``now()`` deliberately raises — so this is where the
    # suite says what time it is.
    module.dt_util = types.SimpleNamespace(now=lambda: NOW)
    return module


coordinator = _load_coordinator()


# ── fakes ────────────────────────────────────────────────────────────────────
class _FakeConfigEntries:
    def __init__(self) -> None:
        self.reloaded: list[str] = []

    def async_reload(self, entry_id: str):
        # Record the call synchronously (before the coroutine is awaited) so the test
        # sees the reload target even though the scheduled task is never driven to
        # completion. Returns a coroutine, mirroring HA's coroutine function.
        self.reloaded.append(entry_id)
        return self._noop()

    async def _noop(self) -> None:
        return None


class _FakeHass:
    def __init__(self) -> None:
        self.config_entries = _FakeConfigEntries()
        self.created: list = []

    def async_create_task(self, coro):
        # Record that a task was scheduled, then close the coroutine so it doesn't
        # warn about never being awaited (we assert on scheduling, not execution).
        self.created.append(coro)
        coro.close()


class _FakeEntry:
    def __init__(self, retention: int) -> None:
        self.entry_id = "entry-1"
        self.options = {coordinator.OPTION_ONE_OFF_RETENTION_DAYS: retention}


class _FakeStore(FakeTaskSnapshotStore):
    """The shared snapshot store, plus the one write the purge makes.

    The inherited ``get_tasks()`` copy is what lets the purge delete while it
    walks the table.
    """

    def __init__(self, tasks: dict) -> None:
        super().__init__(tasks)
        self.deleted: list[str] = []
        # One entry per call: the purge deletes with one call, so one save (X08-2).
        self.calls: list[list[str]] = []

    async def delete_tasks(self, tids: list[str]) -> list[dict]:
        self.calls.append(list(tids))
        removed = []
        for tid in tids:
            if tid in self._tasks:
                self.deleted.append(tid)
                removed.append(self._tasks.pop(tid))
        return removed


def _make_coord(tasks: dict, *, retention: int = 30):
    # The grace set is module state in the real ``options``. Start each coordinator
    # without one, whatever an earlier test wrote.
    real_options._RETENTION_GRACE.discard("entry-1")
    coord = object.__new__(coordinator.HomeKeeperCoordinator)
    coord.config_entry = _FakeEntry(retention)
    coord.store = _FakeStore(tasks)
    coord.hass = _FakeHass()
    return coord


def _one_off(tid: str, *, days_ago: int, device_id: str | None, enabled: bool = True):
    return {
        "id": tid,
        "name": f"Task {tid}",
        "recurrence_type": "one-off",
        "enabled": enabled,
        "device_id": device_id,
        "next_due": None,
        "last_completed": (NOW - timedelta(days=days_ago)).isoformat(),
    }


# ── tests ────────────────────────────────────────────────────────────────────
def test_purge_with_entities_leaves_them_to_the_refresh():
    """An expired device-attached one-off is deleted, with no reload.

    The purge runs inside the refresh. When the refresh ends it updates the
    listeners, and the entity passes of the platforms remove the task's entities.
    """
    tasks = {"t1": _one_off("t1", days_ago=60, device_id="dev-1")}
    coord = _make_coord(tasks)
    asyncio.run(coord._purge_expired_one_offs())
    assert coord.store.deleted == ["t1"]
    assert coord.hass.created == []
    assert coord.hass.config_entries.reloaded == []


def test_purge_without_entities_no_reload():
    """An expired device-less one-off is deleted but needs no entry reload."""
    tasks = {"t1": _one_off("t1", days_ago=60, device_id=None)}
    coord = _make_coord(tasks)
    asyncio.run(coord._purge_expired_one_offs())
    assert coord.store.deleted == ["t1"]
    assert coord.hass.created == []
    assert coord.hass.config_entries.reloaded == []


def test_purge_disabled_device_task_no_reload():
    """A disabled device-attached task owns no per-task entities → no reload."""
    tasks = {"t1": _one_off("t1", days_ago=60, device_id="dev-1", enabled=False)}
    coord = _make_coord(tasks)
    asyncio.run(coord._purge_expired_one_offs())
    assert coord.store.deleted == ["t1"]
    assert coord.hass.created == []


def test_purge_of_a_mixed_batch_does_not_reload():
    """Expired tasks with and without entities go in 1 delete and no reload."""
    tasks = {
        "with": _one_off("with", days_ago=60, device_id="dev-1"),
        "without": _one_off("without", days_ago=60, device_id=None),
    }
    coord = _make_coord(tasks)
    asyncio.run(coord._purge_expired_one_offs())
    assert set(coord.store.deleted) == {"with", "without"}
    assert coord.hass.created == []
    assert coord.hass.config_entries.reloaded == []


def test_x08_2_the_purge_deletes_every_expired_task_in_one_call():
    tasks = {
        "a": _one_off("a", days_ago=60, device_id=None),
        "b": _one_off("b", days_ago=60, device_id=None),
        "fresh": _one_off("fresh", days_ago=5, device_id=None),
    }
    coord = _make_coord(tasks)
    asyncio.run(coord._purge_expired_one_offs())
    assert [sorted(call) for call in coord.store.calls] == [["a", "b"]]
    assert coord.hass.created == []


def test_x08_2_a_task_the_store_keeps_does_not_ask_for_a_reload():
    tasks = {"t1": _one_off("t1", days_ago=60, device_id="dev-1")}
    coord = _make_coord(tasks)

    async def _keep_all(tids):
        coord.store.calls.append(list(tids))
        return []

    coord.store.delete_tasks = _keep_all
    asyncio.run(coord._purge_expired_one_offs())
    assert coord.store.calls == [["t1"]]
    assert coord.hass.created == []


def test_purge_noop_when_nothing_expired():
    """Retention not yet elapsed → nothing deleted, no reload."""
    tasks = {"t1": _one_off("t1", days_ago=5, device_id="dev-1")}
    coord = _make_coord(tasks)
    asyncio.run(coord._purge_expired_one_offs())
    assert coord.store.deleted == []
    assert coord.store.calls == []
    assert coord.hass.created == []


def test_purge_disabled_when_retention_zero():
    """Retention 0 (keep-forever default) purges nothing."""
    tasks = {"t1": _one_off("t1", days_ago=999, device_id="dev-1")}
    coord = _make_coord(tasks, retention=0)
    asyncio.run(coord._purge_expired_one_offs())
    assert coord.store.deleted == []
    assert coord.hass.created == []


# ── a lowered retention waits one tick (X12-1) ─────────────────────────────
class _FakeWriteEntries:
    """The two calls ``async_set_options`` makes, with no reload behind them."""

    def async_update_entry(self, entry, *, options) -> None:
        entry.options = options

    async def async_reload(self, entry_id: str) -> None:
        return None


def _write_retention(coord, days: int) -> None:
    hass = types.SimpleNamespace(config_entries=_FakeWriteEntries())
    asyncio.run(
        real_options.async_set_options(
            hass,
            coord.config_entry,
            {
                coordinator.OPTION_ONE_OFF_RETENTION_DAYS: days,
            },
        )
    )


def test_x12_1_the_reload_that_lowers_retention_deletes_no_task():
    """X12-1: the panel used to save "3" on the way to "30", and the reload of that
    save deleted every one-off completed more than 3 days ago. The first purge after a
    write that lowers the retention now skips, and the next periodic one applies it."""
    tasks = {"t1": _one_off("t1", days_ago=10, device_id=None)}
    coord = _make_coord(tasks, retention=0)
    _write_retention(coord, 3)

    asyncio.run(coord._purge_expired_one_offs())
    assert coord.store.deleted == []

    # One tick later the stored value applies, as the user asked.
    asyncio.run(coord._purge_expired_one_offs())
    assert coord.store.deleted == ["t1"]


def test_x12_1_the_next_keystroke_replaces_the_partial_value_before_a_purge():
    """X12-1: "3" then "30". The partial value never reaches a purge."""
    tasks = {"t1": _one_off("t1", days_ago=10, device_id=None)}
    coord = _make_coord(tasks, retention=0)
    _write_retention(coord, 3)
    asyncio.run(coord._purge_expired_one_offs())  # the reload of the "3"
    _write_retention(coord, 30)
    asyncio.run(coord._purge_expired_one_offs())  # the reload of the "30"
    asyncio.run(coord._purge_expired_one_offs())  # a later tick
    assert coord.store.deleted == []


def test_x12_1_a_raised_retention_purges_in_its_own_reload():
    """X12-1: only a lower value waits. A higher one can delete no more than before,
    so its reload purges at once, as it always did."""
    tasks = {"t1": _one_off("t1", days_ago=60, device_id=None)}
    coord = _make_coord(tasks, retention=10)
    _write_retention(coord, 30)
    asyncio.run(coord._purge_expired_one_offs())
    assert coord.store.deleted == ["t1"]


# ── settling a stock change ──────────────────────────────────────────────────
class _SettleStore:
    def __init__(self, entity_set_changed: bool) -> None:
        self._changed = entity_set_changed

    async def settle_use_tasks(self) -> None:
        return None

    async def reconcile_buy_tasks(self) -> bool:
        return self._changed


def _settle_coord(entity_set_changed: bool):
    coord = object.__new__(coordinator.HomeKeeperCoordinator)
    coord.store = _SettleStore(entity_set_changed)
    coord.hass = _FakeHass()
    coord.shopping_sync = None
    coord.config_entry = _FakeEntry(30)
    calls: list[str] = []
    coord.async_update_listeners = lambda: calls.append("listeners")

    async def _refresh() -> None:
        calls.append("refresh")

    async def _refresh_entities() -> None:
        calls.append("refresh_entities")

    coord.async_request_refresh = _refresh
    coord.async_refresh_entities = _refresh_entities
    return coord, calls


def test_a_stock_change_shows_at_once_before_the_debounced_refresh(monkeypatch):
    # The spares number reads the store, so it can show the new count now. The
    # refresh is debounced, and waiting for it left a card's badge a count behind for
    # up to 10 seconds after the tap that changed it. Only the part entities get the
    # early write, by the signal (X08-5).
    coord, calls = _settle_coord(entity_set_changed=False)
    monkeypatch.setattr(
        coordinator,
        "async_dispatcher_send",
        lambda hass, signal: calls.append(signal),
    )
    asyncio.run(coord.async_settle_buy_tasks())
    assert calls == [coordinator.SIGNAL_PART_STOCK_CHANGED, "refresh"]


def test_a_buy_task_change_waits_for_its_entities(monkeypatch):
    coord, calls = _settle_coord(entity_set_changed=True)
    monkeypatch.setattr(
        coordinator,
        "async_dispatcher_send",
        lambda hass, signal: calls.append(signal),
    )
    asyncio.run(coord.async_settle_buy_tasks())
    assert calls == [coordinator.SIGNAL_PART_STOCK_CHANGED, "refresh_entities"]
    assert coord.hass.created == []
