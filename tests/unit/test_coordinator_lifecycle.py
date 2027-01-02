"""Coordinator lookup and edge state across the entry lifecycle.

* X13-2: ``find_coordinator`` returns only the coordinator of a ``LOADED`` entry.
* B18-6: an unload for a disabled entry drops its edge state, so the entry that is
  enabled again sets a silent baseline.
* B15-5: a stock change that starts the count of a part reloads the entry, so the
  part gets its stock entities.
* X08-5: the settle writes only the part entities before the refresh, not every
  entity twice.

``coordinator.py`` loads the way ``test_coordinator_purge.py`` loads it.
"""

from __future__ import annotations

import ast
import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_coordinator_purge import coordinator

_COMPONENT = Path(__file__).resolve().parents[2] / "custom_components" / "home_keeper"


def _coord() -> object:
    return object.__new__(coordinator.HomeKeeperCoordinator)


class _Entries:
    def __init__(self, entries: list) -> None:
        self._entries = entries

    def async_entries(self, domain: str) -> list:
        assert domain == coordinator.DOMAIN
        return self._entries


def _hass(*entries) -> SimpleNamespace:
    return SimpleNamespace(config_entries=_Entries(list(entries)), data={})


# ── X13-2 ────────────────────────────────────────────────────────────────────
def test_x13_2_a_loaded_entry_gives_its_coordinator():
    coord = _coord()
    entry = SimpleNamespace(
        state=coordinator.ConfigEntryState.LOADED, runtime_data=coord
    )
    assert coordinator.find_coordinator(_hass(entry)) is coord


def test_x13_2_a_failed_setup_gives_no_coordinator():
    # Home Assistant keeps runtime_data on an entry whose setup failed.
    entry = SimpleNamespace(state="setup_error", runtime_data=_coord())
    assert coordinator.find_coordinator(_hass(entry)) is None


def test_x13_2_the_loaded_entry_wins_over_a_failed_one():
    coord = _coord()
    failed = SimpleNamespace(state="setup_error", runtime_data=_coord())
    loaded = SimpleNamespace(
        state=coordinator.ConfigEntryState.LOADED, runtime_data=coord
    )
    assert coordinator.find_coordinator(_hass(failed, loaded)) is coord


def test_x13_2_a_loaded_entry_without_a_coordinator_gives_none():
    entry = SimpleNamespace(state=coordinator.ConfigEntryState.LOADED, runtime_data=1)
    assert coordinator.find_coordinator(_hass(entry)) is None


# ── Reload gap ───────────────────────────────────────────────────────────────
@pytest.mark.parametrize("state", ["NOT_LOADED", "SETUP_IN_PROGRESS"])
def test_an_enabled_entry_in_a_reload_gap_is_reloading(state):
    entry = SimpleNamespace(
        state=getattr(coordinator.ConfigEntryState, state), disabled_by=None
    )
    assert coordinator.entry_is_reloading(_hass(entry)) is True


@pytest.mark.parametrize(
    ("state", "disabled_by"),
    [
        ("LOADED", None),
        ("SETUP_ERROR", None),
        ("SETUP_RETRY", None),
        ("MIGRATION_ERROR", None),
        ("FAILED_UNLOAD", None),
        ("NOT_LOADED", "user"),
    ],
)
def test_an_entry_that_does_not_come_back_is_not_reloading(state, disabled_by):
    entry = SimpleNamespace(
        state=getattr(coordinator.ConfigEntryState, state), disabled_by=disabled_by
    )
    assert coordinator.entry_is_reloading(_hass(entry)) is False


def test_no_entry_is_not_reloading():
    assert coordinator.entry_is_reloading(_hass()) is False


def _wait_in_gap(monkeypatch, entry, *, then=None, after=0):
    """Run the wait on a fake clock. *then* runs after *after* sleeps."""
    clock = SimpleNamespace(now=100.0, sleeps=0)

    async def sleep(seconds):
        clock.now += seconds
        clock.sleeps += 1
        if then and clock.sleeps == after:
            then()

    monkeypatch.setattr(
        coordinator, "time", SimpleNamespace(monotonic=lambda: clock.now)
    )
    monkeypatch.setattr(coordinator, "asyncio", SimpleNamespace(sleep=sleep))
    found = asyncio.run(coordinator.async_coordinator_after_reload(_hass(entry)))
    return found, clock.now - 100.0


def _gap_entry() -> SimpleNamespace:
    state = coordinator.ConfigEntryState.NOT_LOADED
    return SimpleNamespace(state=state, disabled_by=None, runtime_data=None)


def test_the_wait_ends_when_the_reload_ends(monkeypatch):
    entry, coord = _gap_entry(), _coord()

    def load():
        entry.state = coordinator.ConfigEntryState.LOADED
        entry.runtime_data = coord

    found, waited = _wait_in_gap(monkeypatch, entry, then=load, after=3)
    assert found is coord
    assert waited == pytest.approx(0.15)


def test_the_wait_for_a_reload_stops_after_3_seconds(monkeypatch):
    found, waited = _wait_in_gap(monkeypatch, _gap_entry())
    assert found is None
    assert waited == pytest.approx(3.0, abs=0.06)


def test_the_wait_stops_at_once_when_the_setup_fails(monkeypatch):
    entry = _gap_entry()

    def fail():
        entry.state = coordinator.ConfigEntryState.SETUP_ERROR

    found, waited = _wait_in_gap(monkeypatch, entry, then=fail, after=2)
    assert found is None
    assert waited == pytest.approx(0.1)


def test_a_loaded_entry_needs_no_wait(monkeypatch):
    coord = _coord()
    state = coordinator.ConfigEntryState.LOADED
    entry = SimpleNamespace(state=state, disabled_by=None, runtime_data=coord)
    assert _wait_in_gap(monkeypatch, entry) == (coord, 0.0)


# ── B18-6 ────────────────────────────────────────────────────────────────────
def _hass_with_edges() -> SimpleNamespace:
    hass = _hass()
    store = coordinator._edge_state_store(hass)
    store["entry-1"] = {"t1": "overdue"}
    store["entry-2"] = {"t2": "due_soon"}
    return hass


def test_b18_6_a_disabled_entry_drops_its_edge_state():
    hass = _hass_with_edges()
    entry = SimpleNamespace(entry_id="entry-1", disabled_by="user")
    assert coordinator.discard_edge_state_if_disabled(hass, entry) is True
    assert coordinator._edge_state_store(hass) == {"entry-2": {"t2": "due_soon"}}


def test_b18_6_a_reload_keeps_the_edge_state():
    hass = _hass_with_edges()
    entry = SimpleNamespace(entry_id="entry-1", disabled_by=None)
    assert coordinator.discard_edge_state_if_disabled(hass, entry) is False
    assert coordinator._edge_state_store(hass) == {
        "entry-1": {"t1": "overdue"},
        "entry-2": {"t2": "due_soon"},
    }


def test_b18_6_the_unload_drops_the_edge_state_of_a_disabled_entry():
    """``async_unload_entry`` calls the helper after the platforms unload.

    ``__init__.py`` imports all of Home Assistant, so this reads its source, as
    ``test_lifecycle_handlers.py`` does. ``tests/integration`` drives the unload.
    """
    tree = ast.parse((_COMPONENT / "__init__.py").read_text())
    unload = next(
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.AsyncFunctionDef) and node.name == "async_unload_entry"
    )
    calls = [
        ast.unparse(node)
        for node in ast.walk(unload)
        if isinstance(node, ast.Call)
        and ast.unparse(node.func) == "discard_edge_state_if_disabled"
    ]
    assert calls == ["discard_edge_state_if_disabled(hass, entry)"]
    # The sensor watcher keeps its edge state for a reload too, and drops it here.
    assert "async_discard_edge_state(hass, entry.entry_id)" in ast.unparse(unload)


# ── B15-5 and X08-5: the stock settle ────────────────────────────────────────
class _StockStore:
    def __init__(self, part: dict) -> None:
        self.asset = {"id": "a1", "parts": [part]}
        self.buy_changed = False

    def get_asset(self, asset_id):
        return self.asset if asset_id == "a1" else None

    async def adjust_part_stock(self, asset_id, part_id, delta):
        part = self.asset["parts"][0]
        part["stock"] = (part.get("stock") or 0) + delta
        return {"stock": part["stock"], "applied_delta": delta}

    async def settle_use_tasks(self):
        return None

    async def reconcile_buy_tasks(self):
        return self.buy_changed


class _SettleHass:
    def __init__(self) -> None:
        self.created: list = []

    def async_create_task(self, coro):
        self.created.append(coro)
        coro.close()


def _stock_coord(part: dict, monkeypatch):
    coord = _coord()
    coord.store = _StockStore(part)
    coord.hass = _SettleHass()
    coord.shopping_sync = None
    log: list = []

    def _update_listeners():
        log.append("update_listeners")

    async def _refresh():
        log.append("refresh")

    async def _refresh_entities():
        log.append("refresh_entities")

    coord.async_update_listeners = _update_listeners
    coord.async_request_refresh = _refresh
    coord.async_refresh_entities = _refresh_entities
    monkeypatch.setattr(
        coordinator,
        "async_dispatcher_send",
        lambda hass, signal, *args: log.append(("signal", signal)),
        raising=False,
    )
    return coord, log


@pytest.mark.parametrize(
    ("part", "expected"),
    [
        ({"id": "p1"}, (False, False)),
        ({"id": "p1", "stock": 0}, (True, False)),
        ({"id": "p1", "stock": 2, "reorder_at": 1}, (True, True)),
        ({"id": "p1", "reorder_at": 1}, (False, False)),
    ],
)
def test_b15_5_part_entity_kinds(part, expected):
    assert coordinator.part_entity_kinds({"parts": [part]}, "p1") == expected


def test_b15_5_part_entity_kinds_of_a_missing_part():
    assert coordinator.part_entity_kinds(None, "p1") == (False, False)
    assert coordinator.part_entity_kinds({"parts": []}, "p1") == (False, False)


def test_b15_5_a_part_that_starts_its_count_waits_for_its_entities(monkeypatch):
    """The part now needs a spares number: the call waits until it is there."""
    coord, log = _stock_coord({"id": "p1", "reorder_at": 1}, monkeypatch)
    report = asyncio.run(coord.async_adjust_part_stock("a1", "p1", 2))
    assert report == {"stock": 2, "applied_delta": 2}
    assert coord.hass.created == []
    signal = ("signal", coordinator.SIGNAL_PART_STOCK_CHANGED)
    assert log == [signal, "refresh_entities"]


def test_b15_5_a_tracked_part_only_refreshes(monkeypatch):
    coord, log = _stock_coord({"id": "p1", "stock": 3, "reorder_at": 1}, monkeypatch)
    asyncio.run(coord.async_adjust_part_stock("a1", "p1", -1))
    assert coord.hass.created == []
    assert log == [("signal", coordinator.SIGNAL_PART_STOCK_CHANGED), "refresh"]


def test_x08_5_the_settle_writes_only_the_part_entities_early(monkeypatch):
    coord, log = _stock_coord({"id": "p1", "stock": 3}, monkeypatch)
    asyncio.run(coord.async_settle_buy_tasks())
    assert "update_listeners" not in log
    assert log == [("signal", coordinator.SIGNAL_PART_STOCK_CHANGED), "refresh"]


def test_x08_5_a_buy_task_change_waits_for_its_entities(monkeypatch):
    """A new or gone buy task changes the entity set: no reload, the call waits."""
    coord, log = _stock_coord({"id": "p1", "stock": 3}, monkeypatch)
    coord.store.buy_changed = True
    asyncio.run(coord.async_settle_buy_tasks())
    assert coord.hass.created == []
    signal = ("signal", coordinator.SIGNAL_PART_STOCK_CHANGED)
    assert log == [signal, "refresh_entities"]


def test_x08_5_the_part_entities_listen_for_the_signal():
    tree = ast.parse((_COMPONENT / "entity.py").read_text())
    part_entity = next(
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.ClassDef) and node.name == "HomeKeeperPartEntity"
    )
    assert (
        "async_dispatcher_connect(self.hass, SIGNAL_PART_STOCK_CHANGED, "
        "self.async_write_ha_state)" in ast.unparse(part_entity)
    )


# ── B18-5: the clock ─────────────────────────────────────────────────────────
def test_b18_5_the_clock_refreshes_every_scan_interval(monkeypatch):
    coord = _coord()
    coord.hass = object()
    tracked: list = []
    refreshes: list = []

    def _track(hass, action, interval):
        tracked.append((hass, action, interval))
        return "unsubscribe"

    async def _refresh():
        refreshes.append(True)

    monkeypatch.setattr(coordinator, "async_track_time_interval", _track)
    coord.async_request_refresh = _refresh

    assert coord.async_start_clock() == "unsubscribe"
    [(hass, action, interval)] = tracked
    assert hass is coord.hass
    assert interval == coordinator.SCAN_INTERVAL
    asyncio.run(action(None))
    assert refreshes == [True]


def _source_of(module: str, name: str) -> str:
    tree = ast.parse((_COMPONENT / module).read_text())
    return ast.unparse(
        next(
            node
            for node in ast.walk(tree)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and node.name == name
        )
    )


def test_b18_5_the_coordinator_has_no_interval_of_its_own():
    # The base class interval stops with no listener or with polling off.
    assert "update_interval=None" in _source_of("coordinator.py", "__init__")


def test_b18_5_setup_starts_the_clock_for_the_entry():
    assert "entry.async_on_unload(coordinator.async_start_clock())" in _source_of(
        "__init__.py", "_async_setup_entry"
    )


# ── An unknown device id is reported once per task ───────────────────────────
# Each per-task entity asks for its device link, a task has several entities, and a
# reload asks again for all of them. One bad ``device_id`` filled the log with the same
# warning hundreds of times in a test run.


def _coord_with_device(known: set[str], hass: SimpleNamespace | None = None) -> object:
    coord = _coord()
    coord.hass = hass or SimpleNamespace(data={})
    coord._existing_device = lambda device_id: (
        SimpleNamespace(id=device_id) if device_id in known else None
    )
    return coord


def _task(task_id: str = "t1", device_id: str | None = "gone") -> dict:
    return {"id": task_id, "name": "Filter", "device_id": device_id}


def _unknown_device_warnings(caplog) -> list[str]:
    return [r.getMessage() for r in caplog.records if "unknown device_id" in r.message]


def test_an_unknown_device_is_reported_once_for_all_the_entities_of_a_task(caplog):
    coord = _coord_with_device(set())
    for _ in range(5):
        info, device = coord.device_link_for_task(_task())
        assert device is None
        assert info is not None  # the self-owned fallback still applies each time
    assert len(_unknown_device_warnings(caplog)) == 1


def test_each_task_with_an_unknown_device_is_reported_on_its_own(caplog):
    coord = _coord_with_device(set())
    for task_id in ("t1", "t2", "t1", "t2"):
        coord.device_link_for_task(_task(task_id))
    assert len(_unknown_device_warnings(caplog)) == 2


def test_a_task_that_points_at_another_unknown_device_is_reported_again(caplog):
    coord = _coord_with_device(set())
    coord.device_link_for_task(_task(device_id="gone"))
    coord.device_link_for_task(_task(device_id="other"))
    assert len(_unknown_device_warnings(caplog)) == 2


def test_a_device_that_comes_back_and_goes_again_is_reported_again(caplog):
    known: set[str] = set()
    coord = _coord_with_device(known)
    coord.device_link_for_task(_task())
    known.add("gone")
    info, device = coord.device_link_for_task(_task())
    assert info is None and device is not None
    known.discard("gone")
    coord.device_link_for_task(_task())
    assert len(_unknown_device_warnings(caplog)) == 2


def test_a_task_with_no_device_is_never_reported(caplog):
    coord = _coord_with_device(set())
    coord.device_link_for_task(_task(device_id=None))
    assert _unknown_device_warnings(caplog) == []


def test_a_reload_does_not_report_the_same_unknown_device_again(caplog):
    # A reload makes a new coordinator on the same hass. The memory belongs to hass,
    # so 1 stale id is 1 warning for each run, not 1 for each reload.
    hass = SimpleNamespace(data={})
    for _ in range(3):
        coord = _coord_with_device(set(), hass)
        coord.device_link_for_task(_task())
        coord.device_link_for_task(_task())
    assert len(_unknown_device_warnings(caplog)) == 1
