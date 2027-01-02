"""Unit tests for the shopping-list mirror driver (``shopping_sync.py``).

The driver is what stands between a pure plan and someone else's to-do list, so
what is pinned here is its behaviour when that list misbehaves: a failed call
must leave the bookkeeping able to retry, an unreadable list must plan nothing
at all, and none of it may ever raise into the completion or stock adjustment
that triggered the pass.

Like ``test_coordinator_purge.py`` this loads the **real** file under the
synthetic ``hk`` package, over the shared HA stub tree in ``ha_stubs.py``, so the
shipped code is what runs. The real end-to-end wiring against
``todo.shopping_list`` lives in the integration suite.
"""

from __future__ import annotations

import asyncio
import importlib.util
import sys
import types
from datetime import datetime, timedelta, timezone
from pathlib import Path

import hk_shopping as sh
import pytest
from fakes import FakeCallLater, FakeSyncCoordinator, FakeSyncStore, FakeTodoHass
from ha_stubs import install_ha_stubs

_COMPONENT_DIR = (
    Path(__file__).resolve().parent.parent.parent / "custom_components" / "home_keeper"
)

TARGET = "todo.shopping_list"
OURS = "todo.home_keeper_tasks"
KEY = "asset1:part1"
NOW = datetime(2026, 6, 15, 9, 0, tzinfo=timezone(timedelta(hours=-4)))

# Everything the built-in shopping list supports.
_ALL_FEATURES = 1 | 2 | 4 | 8


def _load_module() -> types.ModuleType:
    """Load ``shopping_sync.py`` as ``hk.shopping_sync`` with fake siblings."""
    existing = sys.modules.get("hk.shopping_sync")
    if existing is not None:
        return existing
    install_ha_stubs()
    spec = importlib.util.spec_from_file_location(
        "hk.shopping_sync", str(_COMPONENT_DIR / "shopping_sync.py")
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["hk.shopping_sync"] = module
    spec.loader.exec_module(module)
    # Another suite can leave an ``hk.options`` that gives the options back as they
    # are, so the driver gets the real module, from its own file.
    options_spec = importlib.util.spec_from_file_location(
        "hk.shopping_sync_options", str(_COMPONENT_DIR / "options.py")
    )
    assert options_spec and options_spec.loader
    real_options = importlib.util.module_from_spec(options_spec)
    options_spec.loader.exec_module(real_options)
    module.current_options = real_options.current_options
    # Pin the clock that stamps a fresh add: the shared stub tree keeps none.
    module.dt_util = types.SimpleNamespace(now=lambda: NOW)
    return module


shopping_sync = _load_module()
ORIGIN = sys.modules["hk.const"].ORIGIN_SHOPPING_LIST
TaskValidationError = sys.modules["hk.models"].TaskValidationError


@pytest.fixture(autouse=True)
def registry():
    """Give the driver an entity registry of our own, restored afterwards.

    Patches the binding on the loaded module rather than the shared
    ``homeassistant.helpers.entity_registry`` stub, which other suites also
    write to.
    """
    entries: dict[str, object] = {}
    fake = types.SimpleNamespace(
        async_get=lambda _hass: types.SimpleNamespace(entities=entries)
    )
    # The shared driver reads the registry too, to tell a list that is gone
    # from one that is only down (B10-2).
    driver = sys.modules["hk.todo_sync_driver"]
    original, original_driver = shopping_sync.er, driver.er
    shopping_sync.er = driver.er = fake
    try:
        yield entries
    finally:
        shopping_sync.er, driver.er = original, original_driver


# ── fakes ─────────────────────────────────────────────────────────────────────


def _buy_task(tid="t1", name="Buy Anode rod", completed=False):
    return {
        "id": tid,
        "name": name,
        "recurrence_type": "one-off",
        "next_due": None if completed else "2026-06-13T10:00:00-04:00",
        "last_completed": "2026-06-14T09:00:00-04:00" if completed else None,
        "source": {"buy": {"asset_id": "asset1", "part_id": "part1"}},
    }


def _item(summary="Buy Anode rod", uid="i1", status=sh.STATUS_NEEDS_ACTION):
    return {"uid": uid, "summary": summary, "status": status}


def _asset(unit="", restock=None):
    """The appliance ``_buy_task``'s reminder points at, holding one part."""
    part = {"id": "part1", "name": "Anode rod", "stock_unit": unit}
    if restock is not None:
        part["restock_quantity"] = restock
    return {"asset1": {"id": "asset1", "name": "Water heater", "parts": [part]}}


class _FakeStore(FakeSyncStore):
    """The shared driver store, plus this driver's own mirroring bookkeeping."""

    def __init__(self, tasks=None, items=None, assets=None):
        super().__init__(tasks)
        self._shopping = items or {}
        # The mirror reads these to put the restock amount on the line; an empty
        # map is the plain "buy one spare" case every other test here wants.
        self._assets = assets if assets is not None else {}

    def get_assets(self):
        return self._assets

    def get_shopping_items(self):
        return self._shopping

    async def async_set_shopping_items(self, items):
        if items == self._shopping:
            return False
        self._shopping = items
        self.writes += 1
        return True


class _FakeHass(FakeTodoHass):
    """The shared to-do hass, with every list advertising one feature set."""

    def __init__(self, lists=None, features=_ALL_FEATURES, missing=()):
        lists = lists if lists is not None else {TARGET: []}
        super().__init__(lists)
        self._states = {
            entity_id: types.SimpleNamespace(
                state="0", attributes={"supported_features": features}
            )
            for entity_id in lists
            if entity_id not in missing
        }


def _sync(hass, store, *, target=TARGET, force=True, style=None):
    """Build a driver over the fakes and run one full ``async_sync``."""
    options = {"shopping_list_entity": target}
    if style is not None:
        options["shopping_line_style"] = style
    entry = types.SimpleNamespace(
        options=options,
        async_on_unload=lambda _cb: None,
    )
    coordinator = FakeSyncCoordinator(store)
    sync = shopping_sync.ShoppingListSync(hass, entry, coordinator)
    asyncio.run(sync.async_sync(force=force))
    return sync, coordinator


def _services(hass, service):
    return [data for name, data in hass.services.calls if name == service]


# ── the happy path ────────────────────────────────────────────────────────────


def test_a_low_part_puts_an_item_on_the_list_and_is_remembered():
    hass = _FakeHass({TARGET: []})
    store = _FakeStore(tasks={"t1": _buy_task()})
    _sync(hass, store)
    assert _services(hass, "add_item") == [
        {"entity_id": TARGET, "item": "Buy Anode rod"}
    ]
    assert store.get_shopping_items() == {
        KEY: {
            "entity_id": TARGET,
            "summary": "Buy Anode rod",
            "uid": None,
            "task_id": "t1",
            "added_at": NOW.isoformat(),
        }
    }


def test_a_measured_part_puts_its_amount_on_the_line():
    # The whole point of threading the asset map through: the amount has to reach
    # the service call, not just the planner.
    hass = _FakeHass({TARGET: []})
    store = _FakeStore(tasks={"t1": _buy_task()}, assets=_asset(unit="ml", restock=500))
    _sync(hass, store)
    assert _services(hass, "add_item") == [
        {"entity_id": TARGET, "item": "Buy Anode rod (500 ml)"}
    ]
    assert store.get_shopping_items() == {
        KEY: {
            "entity_id": TARGET,
            "summary": "Buy Anode rod (500 ml)",
            "uid": None,
            "task_id": "t1",
            "added_at": NOW.isoformat(),
        }
    }


def test_a_settled_mirror_reads_no_lists_at_all():
    # The chokepoint fires on every completion and stock nudge; almost none of
    # them concern the mirror, and none of those should cost a service call.
    hass = _FakeHass({TARGET: [_item()]})
    store = _FakeStore(
        tasks={"t1": _buy_task()},
        items={
            KEY: {
                "entity_id": TARGET,
                "summary": "Buy Anode rod",
                "uid": "i1",
                "task_id": "t1",
            }
        },
    )
    _sync(hass, store, force=False)
    assert hass.services.reads == []
    assert hass.services.calls == []
    assert store.writes == 0


def test_ticking_the_item_off_completes_the_reminder_and_settles():
    hass = _FakeHass({TARGET: [_item(status=sh.STATUS_COMPLETED)]})
    store = _FakeStore(
        tasks={"t1": _buy_task()},
        items={
            KEY: {
                "entity_id": TARGET,
                "summary": "Buy Anode rod",
                "uid": "i1",
                "task_id": "t1",
            }
        },
    )
    _, coordinator = _sync(hass, store)
    assert store.completed == [("t1", ORIGIN)]
    assert coordinator.settles == 1
    # The item they ticked off is theirs — we do not delete or re-add it.
    assert _services(hass, "remove_item") == []
    assert _services(hass, "add_item") == []
    assert store.get_shopping_items() == {}


def test_a_retired_reminder_takes_its_item_off_the_list():
    hass = _FakeHass({TARGET: [_item()]})
    store = _FakeStore(
        items={
            KEY: {
                "entity_id": TARGET,
                "summary": "Buy Anode rod",
                "uid": "i1",
                "task_id": "t1",
            }
        }
    )
    _sync(hass, store)
    assert _services(hass, "remove_item") == [{"entity_id": TARGET, "item": ["i1"]}]
    assert store.get_shopping_items() == {}


# ── when the list misbehaves ──────────────────────────────────────────────────


def test_an_unreadable_list_plans_nothing_and_forgets_nothing():
    hass = _FakeHass({TARGET: [_item()]})
    hass.services.get_items_error = RuntimeError("boom")
    before = {
        KEY: {
            "entity_id": TARGET,
            "summary": "Buy Anode rod",
            "uid": "i1",
            "task_id": "t1",
        }
    }
    store = _FakeStore(items=dict(before))
    _sync(hass, store)
    assert hass.services.calls == []
    assert store.get_shopping_items() == before


def test_a_missing_list_plans_nothing():
    hass = _FakeHass({TARGET: []}, missing=(TARGET,))
    store = _FakeStore(tasks={"t1": _buy_task()})
    _sync(hass, store)
    assert hass.services.reads == []
    assert hass.services.calls == []
    assert store.get_shopping_items() == {}


def test_a_failed_add_is_not_recorded_as_mirrored():
    hass = _FakeHass({TARGET: []})
    hass.services.fail.add("add_item")
    store = _FakeStore(tasks={"t1": _buy_task()})
    _sync(hass, store)
    assert _services(hass, "add_item")  # it was attempted
    assert store.get_shopping_items() == {}  # …and not believed


def test_a_failed_remove_keeps_the_entry_so_the_next_pass_retries():
    # Forgetting the entry would strand that line on the list with nothing left
    # to remember it by.
    hass = _FakeHass({TARGET: [_item()]})
    hass.services.fail.add("remove_item")
    before = {
        KEY: {
            "entity_id": TARGET,
            "summary": "Buy Anode rod",
            "uid": "i1",
            "task_id": "t1",
        }
    }
    store = _FakeStore(items=dict(before))
    _sync(hass, store)
    assert store.get_shopping_items() == before


def test_a_list_that_cannot_delete_is_not_asked_to():
    create_only = 1 | 4
    hass = _FakeHass({TARGET: [_item()]}, features=create_only)
    before = {
        KEY: {
            "entity_id": TARGET,
            "summary": "Buy Anode rod",
            "uid": "i1",
            "task_id": "t1",
        }
    }
    store = _FakeStore(items=dict(before))
    _sync(hass, store)
    assert hass.services.calls == []
    assert store.get_shopping_items() == before


def test_a_list_that_cannot_create_is_not_asked_to():
    hass = _FakeHass({TARGET: []}, features=2 | 4)
    store = _FakeStore(tasks={"t1": _buy_task()})
    _sync(hass, store)
    assert hass.services.calls == []
    assert store.get_shopping_items() == {}


def test_a_refused_completion_gets_a_fresh_line_and_does_not_settle():
    """The same rule as in the profile sync: the tick did not take, so ask again."""
    hass = _FakeHass({TARGET: [_item(status=sh.STATUS_COMPLETED)]})
    before = {
        KEY: {
            "entity_id": TARGET,
            "summary": "Buy Anode rod",
            "uid": "i1",
            "task_id": "t1",
        }
    }
    store = _FakeStore(tasks={"t1": _buy_task()}, items=dict(before))
    store.complete_error = TaskValidationError("nope")
    _, coordinator = _sync(hass, store)
    assert store.completed == []
    assert coordinator.settles == 0
    assert store.get_shopping_items() == {}
    _sync(hass, store)
    assert _adds(hass) == [(TARGET, "Buy Anode rod")]


def test_a_pass_never_raises_into_whatever_triggered_it():
    # A completion or a stock adjustment awaits this; it must not be the thing
    # that fails.
    hass = _FakeHass({TARGET: []})

    async def _explode(*args, **kwargs):
        raise RuntimeError("the shopping list is on fire")

    hass.services.async_call = _explode
    store = _FakeStore(tasks={"t1": _buy_task()})
    _sync(hass, store)  # no exception escapes
    assert store.get_shopping_items() == {}


# ── guards ────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("unloaded", [True, False])
def test_a_pass_that_an_unload_stops_logs_no_error(caplog, unloaded):
    """A reload closes the store during a pass. The next start runs a full pass."""
    hass = _FakeHass({TARGET: [_item(status=sh.STATUS_COMPLETED)]})
    items = {KEY: {"entity_id": TARGET, "summary": "Buy Anode rod", "uid": "i1"}}
    entry = types.SimpleNamespace(options={"shopping_list_entity": TARGET})
    coordinator = FakeSyncCoordinator(
        _CompletingStore(tasks={"t1": _buy_task()}, items=items)
    )
    sync = shopping_sync.ShoppingListSync(hass, entry, coordinator)

    async def _closed():
        if unloaded:
            sync._async_stop()
        raise sys.modules["hk.models"].StoreClosedError("closed")

    coordinator.async_settle_buy_tasks = _closed
    asyncio.run(sync.async_sync(force=True))
    errors = [r for r in caplog.records if r.levelname == "ERROR"]
    assert len(errors) == (0 if unloaded else 1)
    assert sync._running is False


def test_home_keepers_own_list_is_refused(registry):
    # Mirroring our own list onto itself is a loop, and ours accepts no new
    # items anyway — so the pass must not even read it.
    hass = _FakeHass({OURS: []})
    registry[OURS] = types.SimpleNamespace(
        entity_id=OURS, domain="todo", platform="home_keeper"
    )
    store = _FakeStore(tasks={"t1": _buy_task()})
    _sync(hass, store, target=OURS)
    assert hass.services.reads == []
    assert hass.services.calls == []
    assert store.get_shopping_items() == {}


def test_a_foreign_todo_list_is_not_mistaken_for_ours(registry):
    registry[TARGET] = types.SimpleNamespace(
        entity_id=TARGET, domain="todo", platform="shopping_list"
    )
    hass = _FakeHass({TARGET: []})
    store = _FakeStore(tasks={"t1": _buy_task()})
    _sync(hass, store)
    assert _services(hass, "add_item")


def test_a_pass_running_already_is_folded_in_rather_than_nested():
    hass = _FakeHass({TARGET: []})
    store = _FakeStore(tasks={"t1": _buy_task()})
    entry = types.SimpleNamespace(
        options={"shopping_list_entity": TARGET}, async_on_unload=lambda _cb: None
    )
    sync = shopping_sync.ShoppingListSync(hass, entry, FakeSyncCoordinator(store))
    sync._running = True
    asyncio.run(sync.async_sync(force=True))
    assert hass.services.calls == []
    assert sync._pending is True


@pytest.mark.parametrize("target", ["", "sensor.not_a_list"])
def test_no_usable_target_means_no_mirroring(target):
    hass = _FakeHass({TARGET: []})
    store = _FakeStore(tasks={"t1": _buy_task()})
    _sync(hass, store, target=target)
    assert hass.services.reads == []
    assert hass.services.calls == []
    assert store.get_shopping_items() == {}


def test_the_periodic_sweep_costs_nothing_until_something_is_mirrored():
    hass = _FakeHass({TARGET: []})
    off = types.SimpleNamespace(options={}, async_on_unload=lambda _cb: None)
    sync = shopping_sync.ShoppingListSync(hass, off, FakeSyncCoordinator(_FakeStore()))
    sync.async_schedule_sweep()
    assert hass.tasks == []
    entry = types.SimpleNamespace(
        options={"shopping_list_entity": TARGET}, async_on_unload=lambda _cb: None
    )

    mirrored = _FakeStore(
        items={
            KEY: {
                "entity_id": TARGET,
                "summary": "Buy Anode rod",
                "uid": "i1",
                "task_id": "t1",
            }
        }
    )
    sync2 = shopping_sync.ShoppingListSync(hass, entry, FakeSyncCoordinator(mirrored))
    sync2.async_schedule_sweep()
    assert len(hass.tasks) == 1


def test_a_mirror_that_cannot_settle_says_so(caplog, monkeypatch):
    """The pass budget guarantees termination; it should not hide a failure.

    A burst of changes can use the budget once, so only the follow-up run warns
    (``test_todo_list_sync.py`` covers the shared rules of that run).
    """
    call_later = FakeCallLater()
    monkeypatch.setattr(
        sys.modules["hk.todo_sync_driver"], "async_call_later", call_later
    )
    hass = _FakeHass({TARGET: []})
    entry = types.SimpleNamespace(
        options={"shopping_list_entity": TARGET}, async_on_unload=lambda _cb: None
    )
    sync = shopping_sync.ShoppingListSync(
        hass, entry, FakeSyncCoordinator(_FakeStore())
    )
    passes = []

    async def _never_settles(*, force):
        passes.append(force)
        return True

    sync._sync_once = _never_settles
    with caplog.at_level("WARNING"):
        asyncio.run(sync.async_sync(force=True))
        assert "did not settle" not in caplog.text
        asyncio.run(call_later.fire())
    assert len(passes) == 2 * sync._MAX_PASSES
    assert "did not settle" in caplog.text
    # The guard is released either way, so the next change is not locked out.
    assert sync._running is False and sync._pending is False


def test_a_settling_mirror_stays_quiet(caplog):
    hass = _FakeHass({TARGET: []})
    store = _FakeStore(tasks={"t1": _buy_task()})
    with caplog.at_level("WARNING"):
        _sync(hass, store)
    assert "did not settle" not in caplog.text


def test_a_reminder_still_open_after_a_tick_off_gets_a_fresh_line(caplog):
    """The shopper ticked it off, but the reminder outlived the restock.

    That happens when the restock quantity does not lift the part above its
    threshold: the reminder stays open, so the mirror puts a new line on the
    list rather than adopting the one already ticked off. Convergence here is
    what keeps the pass budget out of it.
    """
    hass = _FakeHass({TARGET: [_item(status=sh.STATUS_COMPLETED)]})
    store = _FakeStore(
        tasks={"t1": _buy_task()},
        items={
            KEY: {
                "entity_id": TARGET,
                "summary": "Buy Anode rod",
                "uid": "i1",
                "task_id": "t1",
            }
        },
    )

    async def _complete(task_id, *, origin=None):
        store.completed.append((task_id, origin))  # reminder stays low, so stays open

    store.complete_task = _complete
    with caplog.at_level("WARNING"):
        _sync(hass, store)
    assert store.completed == [("t1", ORIGIN)]
    assert _services(hass, "add_item") == [
        {"entity_id": TARGET, "item": "Buy Anode rod"}
    ]
    # The line they ticked off is left exactly as it is.
    assert _services(hass, "remove_item") == []
    assert "did not settle" not in caplog.text


_DESCRIPTION_FEATURE = 64  # TodoListEntityFeature.SET_DESCRIPTION_ON_ITEM


def test_a_list_with_descriptions_gets_the_amount_there():
    hass = _FakeHass({TARGET: []}, features=_ALL_FEATURES | _DESCRIPTION_FEATURE)
    store = _FakeStore(tasks={"t1": _buy_task()}, assets=_asset(unit="ml", restock=500))
    _sync(hass, store)
    assert _services(hass, "add_item") == [
        {"entity_id": TARGET, "item": "Buy Anode rod", "description": "500 ml"}
    ]
    assert store.get_shopping_items() == {
        KEY: {
            "entity_id": TARGET,
            "summary": "Buy Anode rod",
            "uid": None,
            "task_id": "t1",
            "added_at": NOW.isoformat(),
            "description": "500 ml",
        }
    }


def test_a_changed_amount_sends_the_description_on_update():
    hass = _FakeHass(
        {TARGET: [{**_item(), "description": "500 ml"}]},
        features=_ALL_FEATURES | _DESCRIPTION_FEATURE,
    )
    store = _FakeStore(
        tasks={"t1": _buy_task()},
        items={
            KEY: {
                "entity_id": TARGET,
                "summary": "Buy Anode rod",
                "uid": "i1",
                "task_id": "t1",
                "description": "500 ml",
            }
        },
        assets=_asset(unit="ml", restock=750),
    )
    # Not forced: the amount change alone has to be enough to start a pass.
    _sync(hass, store, force=False)
    assert _services(hass, "update_item") == [
        {"entity_id": TARGET, "item": "i1", "description": "750 ml"}
    ]


def test_product_only_puts_the_part_name_on_the_line():
    hass = _FakeHass({TARGET: []})
    store = _FakeStore(tasks={"t1": _buy_task()}, assets=_asset(unit="ml", restock=500))
    _sync(hass, store, style="product_only")
    assert _services(hass, "add_item") == [
        {"entity_id": TARGET, "item": "Anode rod (500 ml)"}
    ]


def test_the_amount_is_formatted_in_the_household_language():
    hass = _FakeHass({TARGET: []})
    hass.config.language = "de"
    store = _FakeStore(tasks={"t1": _buy_task()}, assets=_asset(unit="kg", restock=1.5))
    _sync(hass, store)
    assert _services(hass, "add_item") == [
        {"entity_id": TARGET, "item": "Buy Anode rod (1,5 kg)"}
    ]


# ── B11-4: a target switch removes first, then adds ───────────────────────────

_OLD = "todo.groceries"


def _moved_store():
    old = {
        KEY: {
            "entity_id": _OLD,
            "summary": "Buy Anode rod",
            "uid": "i1",
            "task_id": "t1",
        }
    }
    return _FakeStore(tasks={"t1": _buy_task()}, items=dict(old)), old


def test_b11_4_a_target_switch_removes_then_adds_in_the_next_pass():
    hass = _FakeHass({_OLD: [_item()], TARGET: []})
    store, _old = _moved_store()
    _sync(hass, store)
    calls = [(name, data["entity_id"]) for name, data in hass.services.calls]
    assert calls == [("remove_item", _OLD), ("add_item", TARGET)]
    assert store.get_shopping_items() == {
        KEY: {
            "entity_id": TARGET,
            "summary": "Buy Anode rod",
            "uid": None,
            "task_id": "t1",
            "added_at": NOW.isoformat(),
        }
    }


@pytest.mark.parametrize("add_fails", [False, True])
def test_b11_4_a_failed_remove_keeps_the_old_line_and_adds_nothing(add_fails):
    # The remove and the add shared one key, so a failed remove lost its
    # bookkeeping to the add. The add now waits until the remove lands.
    hass = _FakeHass({_OLD: [_item()], TARGET: []})
    hass.services.fail.add("remove_item")
    if add_fails:
        hass.services.fail.add("add_item")
    store, old = _moved_store()
    _sync(hass, store)
    assert _services(hass, "add_item") == []
    assert store.get_shopping_items() == old


# ── a live options change (#467) ─────────────────────────────────────────────
def test_an_options_change_moves_the_watch_to_the_new_list(monkeypatch):
    """With no reload, the target listener must follow the new list."""
    watched: list[list[str]] = []
    stopped: list[list[str]] = []

    def _track(_hass, entity_ids, _handler):
        ids = list(entity_ids)
        watched.append(ids)
        return lambda: stopped.append(ids)

    monkeypatch.setattr(shopping_sync, "async_track_state_change_event", _track)
    other = "todo.groceries"
    hass = _FakeHass({TARGET: [], other: []})
    entry = types.SimpleNamespace(
        options={"shopping_list_entity": TARGET}, async_on_unload=lambda _cb: None
    )
    sync = shopping_sync.ShoppingListSync(
        hass, entry, FakeSyncCoordinator(_FakeStore())
    )
    sync.async_start_listeners()
    sync._started = True
    forced: list[bool] = []

    async def _record(*, force=False):
        forced.append(force)

    sync.async_sync = _record
    entry.options = {"shopping_list_entity": other}
    asyncio.run(sync.async_apply_options())

    assert watched == [[TARGET], [other]]
    assert stopped == [[TARGET]]
    assert forced == [True]

    # A cleared picker turns the mirror off and stops the watch.
    entry.options = {"shopping_list_entity": ""}
    asyncio.run(sync.async_apply_options())
    assert stopped == [[TARGET], [other]]
    assert watched == [[TARGET], [other]]


# ── the lists of profiles ─────────────────────────────────────────────────────

GROCERIES = "todo.groceries"


def _profile(entity_id=GROCERIES, *, buy_tasks="include", pid="p1", labels=(), **sync):
    """A normalized profile."""
    return shopping_sync.profiles.normalize_profile(
        {
            "id": pid,
            "filter": {"status": "all", "buy_tasks": buy_tasks, "labels": labels},
            "sync": {"entity_id": entity_id, "include_buy_tasks": True, **sync},
        }
    )


def _clock(seconds):
    """Set the clock that does not jump. ``_plain_clock`` takes it back."""
    shopping_sync.time = types.SimpleNamespace(monotonic=lambda: float(seconds))


@pytest.fixture(autouse=True)
def _plain_clock():
    original = shopping_sync.time
    _clock(0)
    yield
    shopping_sync.time = original


def test_a_line_moves_off_a_list_that_cannot_delete():
    """The old line stays there, but the new list must get the reminder."""
    hass = _FakeHass({TARGET: [], GROCERIES: [_item()]}, features=1 | 4)
    before = {KEY: {**_on_2_lists()[KEY], "entity_id": GROCERIES}}
    store = _FakeStore(tasks={"t1": _buy_task()}, items=before)
    _sync(hass, store)
    assert _adds(hass) == [(TARGET, "Buy Anode rod")]
    assert store.get_shopping_items()[KEY]["entity_id"] == TARGET


def test_a_line_waits_for_an_old_list_that_goes_away_during_the_pass():
    hass = _FakeHass({TARGET: [], GROCERIES: [_item()]})
    before = {KEY: {**_on_2_lists()[KEY], "entity_id": GROCERIES}}
    store = _FakeStore(tasks={"t1": _buy_task()}, items=before)
    read = hass.services.async_call

    async def _read_then_lose(domain, service, data, **kwargs):
        answer = await read(domain, service, data, **kwargs)
        if data["entity_id"] == GROCERIES:
            hass._states.pop(GROCERIES, None)
        return answer

    hass.services.async_call = _read_then_lose
    _sync(hass, store)
    assert _adds(hass) == []
    assert store.get_shopping_items() == before


def test_a_tick_for_the_last_reminder_buys_nothing_for_the_new_one():
    """The list was away while the part had stock and got low again."""
    hass = _FakeHass({TARGET: [_item(status=sh.STATUS_COMPLETED)]})
    store = _FakeStore(tasks={"t2": _buy_task("t2")}, items={KEY: _on_2_lists()[KEY]})
    _sync(hass, store)
    assert store.completed == []
    assert _adds(hass) == [(TARGET, "Buy Anode rod")]
    assert store.get_shopping_items()[KEY]["task_id"] == "t2"


def test_a_failed_rename_still_gives_the_line_to_the_new_reminder():
    """Otherwise the next tick counts for the last reminder, and buys nothing."""
    hass = _FakeHass({TARGET: [_item()]})
    hass.services.fail.add("update_item")
    task = _buy_task("t2", "Buy 2 anode rods")
    store = _FakeStore(tasks={"t2": task}, items={KEY: _on_2_lists()[KEY]})
    _sync(hass, store)
    entry = store.get_shopping_items()[KEY]
    assert (entry["task_id"], entry["summary"]) == ("t2", "Buy Anode rod")


def _profile_sync(hass, store, *profiles, target="", force=True):
    """Run 1 ``async_sync`` with *profiles* and the shopping list *target*."""
    entry = types.SimpleNamespace(
        options={"shopping_list_entity": target, "profiles": list(profiles)},
        async_on_unload=lambda _cb: None,
    )
    coordinator = FakeSyncCoordinator(store)
    sync = shopping_sync.ShoppingListSync(hass, entry, coordinator)
    asyncio.run(sync.async_sync(force=force))
    return sync, coordinator


@pytest.fixture(autouse=True)
def _own_labels(monkeypatch):
    """The stub tree has no device or area registry: a task has its own labels only."""
    monkeypatch.setattr(
        shopping_sync.notifier,
        "effective_filter_tasks",
        lambda _hass, tasks: tasks,
        raising=False,
    )


def _adds(hass):
    return [(d["entity_id"], d["item"]) for d in _services(hass, "add_item")]


def test_a_profile_puts_its_buy_tasks_on_its_list():
    hass = _FakeHass({GROCERIES: []})
    store = _FakeStore(tasks={"t1": _buy_task()}, assets=_asset())
    _profile_sync(hass, store, _profile(line_style="product_only"))
    assert _adds(hass) == [(GROCERIES, "Anode rod")]
    assert store.get_shopping_items()[KEY]["entity_id"] == GROCERIES


@pytest.mark.parametrize(
    "profile",
    [
        _profile(include_buy_tasks=False),
        _profile(buy_tasks="exclude"),
        _profile(""),
        _profile(labels=("other",)),
        _profile(OURS),
    ],
)
def test_a_profile_that_does_not_select_buy_tasks_adds_none(registry, profile):
    registry[OURS] = types.SimpleNamespace(
        entity_id=OURS, platform="home_keeper", domain="todo"
    )
    hass = _FakeHass({GROCERIES: [], OURS: []})
    _profile_sync(hass, _FakeStore(tasks={"t1": _buy_task()}), profile)
    assert hass.services.calls == []


def test_a_list_that_the_shopping_list_and_2_profiles_share_gets_1_line():
    hass = _FakeHass({TARGET: []})
    store = _FakeStore(tasks={"t1": _buy_task()}, assets=_asset())
    profiles = [
        _profile(TARGET, line_style="product_only"),
        _profile(TARGET, buy_tasks="only", pid="p2"),
    ]
    _profile_sync(hass, store, *profiles, target=TARGET)
    assert _adds(hass) == [(TARGET, "Buy Anode rod")]
    assert list(store.get_shopping_items()) == [KEY]


def test_2_lists_each_get_a_line_and_the_shopping_list_keeps_its_key():
    hass = _FakeHass({TARGET: [_item()], GROCERIES: []})
    tracked = {
        KEY: {
            "entity_id": TARGET,
            "summary": "Buy Anode rod",
            "uid": "i1",
            "task_id": "t1",
        }
    }
    store = _FakeStore(tasks={"t1": _buy_task()}, items=dict(tracked))
    _profile_sync(hass, store, _profile(), target=TARGET)
    assert _adds(hass) == [(GROCERIES, "Buy Anode rod")]
    items = store.get_shopping_items()
    assert items[KEY] == tracked[KEY]
    assert items[f"{KEY}@{GROCERIES}"]["entity_id"] == GROCERIES
    assert len(items) == 2


def _on_2_lists():
    return {
        KEY: {
            "entity_id": TARGET,
            "summary": "Buy Anode rod",
            "uid": "i1",
            "task_id": "t1",
        },
        f"{KEY}@{GROCERIES}": {
            "entity_id": GROCERIES,
            "summary": "Buy Anode rod",
            "uid": "g1",
            "task_id": "t1",
        },
    }


class _CompletingStore(_FakeStore):
    """A store in which a completion shows on the task, as in the real one."""

    async def complete_task(self, task_id, **kwargs):
        await super().complete_task(task_id, **kwargs)
        self._tasks = {**self.get_tasks(), task_id: _buy_task(task_id, completed=True)}

    def retire_bought(self):
        """The part has stock again, so the reconciler removes the reminder."""
        self._tasks = {
            task_id: task
            for task_id, task in self.get_tasks().items()
            if not task["last_completed"]
        }


def test_a_tick_on_1_list_buys_once_and_ticks_the_other_list():
    hass = _FakeHass(
        {TARGET: [_item(status=sh.STATUS_COMPLETED)], GROCERIES: [_item(uid="g1")]}
    )
    store = _CompletingStore(tasks={"t1": _buy_task()}, items=_on_2_lists())
    _, coordinator = _profile_sync(hass, store, _profile(), target=TARGET)
    assert store.completed == [("t1", ORIGIN)]
    assert coordinator.settles == 1
    assert _services(hass, "update_item") == [
        {"entity_id": GROCERIES, "item": "g1", "status": sh.STATUS_COMPLETED}
    ]
    assert _services(hass, "remove_item") == []
    assert store.get_shopping_items() == {}


def test_a_tick_on_2_lists_in_1_pass_buys_once():
    done = sh.STATUS_COMPLETED
    hass = _FakeHass(
        {TARGET: [_item(status=done)], GROCERIES: [_item(uid="g1", status=done)]}
    )
    store = _CompletingStore(tasks={"t1": _buy_task()}, items=_on_2_lists())
    _profile_sync(hass, store, _profile(), target=TARGET)
    assert store.completed == [("t1", ORIGIN)]


def test_with_two_way_off_a_tick_buys_nothing_and_adds_no_second_line():
    hass = _FakeHass({GROCERIES: [_item(status=sh.STATUS_COMPLETED)]})
    tracked = {
        KEY: {
            "entity_id": GROCERIES,
            "summary": "Buy Anode rod",
            "uid": "i1",
            "task_id": "t1",
        }
    }
    store = _FakeStore(tasks={"t1": _buy_task()}, items=dict(tracked))
    _profile_sync(hass, store, _profile(two_way=False))
    assert store.completed == []
    assert hass.services.calls == []
    assert store.get_shopping_items() == tracked


@pytest.mark.parametrize(
    ("sync", "bought"),
    [
        ({"vanish_as_completed": True}, True),
        ({"vanish_as_completed": False}, False),
        ({"vanish_as_completed": True, "two_way": False}, False),
    ],
)
def test_a_line_removed_from_a_profile_list_follows_the_profile(sync, bought):
    hass = _FakeHass({GROCERIES: []})
    items = {
        KEY: {
            "entity_id": GROCERIES,
            "summary": "Buy Anode rod",
            "uid": "i1",
            "task_id": "t1",
        }
    }
    store = _CompletingStore(tasks={"t1": _buy_task()}, items=items)
    driver, _ = _profile_sync(hass, store, _profile(**sync))
    # 1 read without the line is no proof.
    assert (store.completed, store.get_shopping_items()) == ([], items)
    _clock(300)
    asyncio.run(driver.async_sync(force=True))
    assert store.completed == ([("t1", ORIGIN)] if bought else [])
    assert _adds(hass) == []


def test_a_profile_that_stops_asking_takes_its_lines_back():
    hass = _FakeHass({TARGET: [_item()], GROCERIES: [_item(uid="g1")]})
    store = _FakeStore(tasks={"t1": _buy_task()}, items=_on_2_lists())
    off = _profile(include_buy_tasks=False)
    _profile_sync(hass, store, off, target=TARGET, force=False)
    assert _services(hass, "remove_item") == [{"entity_id": GROCERIES, "item": ["g1"]}]
    assert list(store.get_shopping_items()) == [KEY]


def test_the_sweep_looks_for_a_buy_task_that_a_profile_selects_now():
    """A new label or the end of a snooze changes no list and no stored line."""
    hass = _FakeHass({GROCERIES: []})
    entry = types.SimpleNamespace(
        options={"profiles": [_profile()]}, async_on_unload=lambda _cb: None
    )
    store = _FakeStore(tasks={"t1": _buy_task()})
    sync = shopping_sync.ShoppingListSync(hass, entry, FakeSyncCoordinator(store))
    # Before Home Assistant has started, the list can have no state yet.
    sync.async_schedule_sweep()
    assert hass.tasks == []
    asyncio.run(sync.async_initial_sync())
    store._shopping = {}
    hass.tasks.clear()
    sync.async_schedule_sweep()
    assert len(hass.tasks) == 1


def test_a_reminder_completed_during_the_pass_restocks_once():
    """Somebody marks the task done in the panel while the lists are read."""
    hass = _FakeHass({TARGET: [_item(status=sh.STATUS_COMPLETED)]})
    items = {
        KEY: {
            "entity_id": TARGET,
            "summary": "Buy Anode rod",
            "uid": "i1",
            "task_id": "t1",
        }
    }
    store = _CompletingStore(tasks={"t1": _buy_task()}, items=items)
    read = hass.services.async_call

    async def _slow_read(domain, service, *args, **kwargs):
        if service == "get_items":
            store._tasks = {"t1": _buy_task(completed=True)}
        return await read(domain, service, *args, **kwargs)

    hass.services.async_call = _slow_read
    _sync(hass, store)
    assert store.completed == []


def test_each_list_of_a_profile_is_watched():
    entry = types.SimpleNamespace(
        options={"shopping_list_entity": TARGET, "profiles": [_profile()]},
        async_on_unload=lambda _cb: None,
    )
    sync = shopping_sync.ShoppingListSync(
        _FakeHass(), entry, FakeSyncCoordinator(_FakeStore())
    )
    assert sync._watched_lists() == [TARGET, GROCERIES]


# ── the profile "Shopping" ────────────────────────────────────────────────────

SHOPPING_ID = "home_keeper_shopping"


def _shopping(**changes):
    """The profile "Shopping" as it is stored: with no list of its own."""
    profile = shopping_sync.profiles.shopping_profile()
    profile["filter"].update(changes.pop("filter", {}))
    profile["sync"].update(changes)
    return profile


def test_the_shopping_profile_keeps_a_disabled_buy_task_on_the_list():
    """The shopping list setting never read the ``enabled`` flag."""
    line = {KEY: _on_2_lists()[KEY]}
    hass = _FakeHass({TARGET: [_item()]})
    store = _FakeStore(tasks={"t1": {**_buy_task(), "enabled": False}}, items=line)
    _profile_sync(hass, store, target=TARGET)
    assert _services(hass, "remove_item") == []
    assert store.get_shopping_items() == line


def test_a_changed_filter_of_the_shopping_profile_selects():
    hass = _FakeHass({TARGET: []})
    store = _FakeStore(tasks={"t1": _buy_task()})
    shopping = _shopping(filter={"labels": ["garden"]})
    _profile_sync(hass, store, shopping, target=TARGET)
    assert hass.services.calls == []


def test_the_shopping_profile_sets_the_text_on_a_shared_list():
    """It is first, wherever it is in the saved profiles."""
    hass = _FakeHass({TARGET: []})
    store = _FakeStore(tasks={"t1": _buy_task()}, assets=_asset())
    other = _profile(TARGET, line_style="product_only")
    _profile_sync(hass, store, other, _shopping(), target=TARGET)
    assert _adds(hass) == [(TARGET, "Buy Anode rod")]
