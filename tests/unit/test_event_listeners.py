"""Notification taps and tag scans during an entry reload (X02-5).

The 2 bus listeners were scoped to the config entry. They stopped at each unload
and started again only at the end of setup, so a tap or a scan in that time
reached no handler, and Home Assistant does not send it again. They now listen for
the Home Assistant run, and each event waits for the loaded coordinator.

* ``coordinator.async_wait_for_coordinator`` is the wait.
* ``tag_listener`` loads here with a fake ``hk.coordinator``, put in
  ``sys.modules`` only while the listener starts.
* ``__init__.py`` starts both listeners in ``async_setup``, checked on the source.
"""

from __future__ import annotations

import ast
import asyncio
import contextvars
import importlib.util
import sys
import types
from datetime import UTC, datetime
from pathlib import Path

import hk_caller as caller
from ha_stubs import install_ha_stubs
from notifier_harness import load_notifier
from test_coordinator_purge import coordinator

_COMPONENT = Path(__file__).resolve().parents[2] / "custom_components" / "home_keeper"


# ── the wait ─────────────────────────────────────────────────────────────────
class _Entries:
    def __init__(self, entries) -> None:
        self.entries = entries

    def async_entries(self, domain):
        return self.entries


def _entry(*, loaded=None, disabled_by=None):
    state = coordinator.ConfigEntryState.LOADED if loaded else "setup_in_progress"
    return types.SimpleNamespace(
        state=state, runtime_data=loaded, disabled_by=disabled_by
    )


def _live() -> object:
    return object.__new__(coordinator.HomeKeeperCoordinator)


def test_x02_5_the_wait_gives_a_coordinator_that_loads_later():
    entry = _entry()
    hass = types.SimpleNamespace(config_entries=_Entries([entry]))
    coord = _live()

    async def _run():
        async def _load_soon():
            await asyncio.sleep(0)
            await asyncio.sleep(0)
            entry.state = coordinator.ConfigEntryState.LOADED
            entry.runtime_data = coord

        loader = asyncio.ensure_future(_load_soon())
        found = await coordinator.async_wait_for_coordinator(hass, step=0)
        await loader
        return found

    assert asyncio.run(_run()) is coord


def test_x02_5_the_wait_gives_a_loaded_coordinator_at_once():
    coord = _live()
    hass = types.SimpleNamespace(config_entries=_Entries([_entry(loaded=coord)]))
    found = asyncio.run(
        coordinator.async_wait_for_coordinator(hass, timeout=0, step=1000)
    )
    assert found is coord


def test_x02_5_the_wait_stops_with_no_enabled_entry():
    hass = types.SimpleNamespace(config_entries=_Entries([_entry(disabled_by="user")]))
    # A step of 1000 s would hang the test if the wait slept once.
    assert asyncio.run(coordinator.async_wait_for_coordinator(hass, step=1000)) is None


def test_x02_5_the_wait_stops_with_no_entry():
    hass = types.SimpleNamespace(config_entries=_Entries([]))
    assert asyncio.run(coordinator.async_wait_for_coordinator(hass, step=1000)) is None


def test_x02_5_the_wait_stops_at_the_timeout():
    hass = types.SimpleNamespace(config_entries=_Entries([_entry()]))
    assert (
        asyncio.run(coordinator.async_wait_for_coordinator(hass, timeout=0, step=0))
        is None
    )


# ── the notification listener ────────────────────────────────────────────────
notifier = load_notifier()


class _Bus:
    def __init__(self) -> None:
        self.listeners: dict = {}

    def async_listen(self, event_type, listener):
        self.listeners[event_type] = listener
        return lambda: None


class _Hass:
    def __init__(self) -> None:
        self.bus = _Bus()
        self.pending: list = []

    def async_create_task(self, coro):
        # A task gets a copy of the context variables, as in Home Assistant.
        self.pending.append((coro, contextvars.copy_context()))

    def run_pending(self) -> None:
        async def _run():
            loop = asyncio.get_running_loop()
            while self.pending:
                coro, context = self.pending.pop(0)
                await loop.create_task(coro, context=context)

        asyncio.run(_run())


def _tap_event(action):
    context = types.SimpleNamespace(id="tap-ctx", user_id="ann")
    return types.SimpleNamespace(data={"action": action}, context=context)


def test_a_tap_runs_with_a_child_of_the_tap_context():
    """A Done on a phone names the user of the phone as the caller (#561)."""
    hass = _Hass()
    seen: list = []

    async def _none(_hass):
        seen.append(caller.current())
        return None

    original = notifier._async_live_coordinator
    notifier._async_live_coordinator = _none
    try:
        notifier.async_setup_notifications(hass)
        action = notifier.notifications.encode_action("complete", "t1", "n1", "tok")
        hass.bus.listeners[notifier.EVENT_MOBILE_APP_ACTION](_tap_event(action))
        assert caller.current() is None
        hass.run_pending()
    finally:
        notifier._async_live_coordinator = original
    [context] = seen
    assert (context.user_id, context.parent_id) == ("ann", "tap-ctx")


def test_x02_5_a_tap_with_no_coordinator_is_dropped_after_the_wait():
    hass = _Hass()
    asked: list = []

    async def _none(_hass):
        asked.append(_hass)
        return None

    original = notifier._async_live_coordinator
    notifier._async_live_coordinator = _none
    try:
        notifier.async_setup_notifications(hass)
        action = notifier.notifications.encode_action("complete", "t1", "n1", "tok")
        hass.bus.listeners[notifier.EVENT_MOBILE_APP_ACTION](_tap_event(action))
        hass.run_pending()
    finally:
        notifier._async_live_coordinator = original
    assert asked == [hass]


# ── the tag listener ─────────────────────────────────────────────────────────
def _load_tag_listener():
    install_ha_stubs()
    spec = importlib.util.spec_from_file_location(
        "hk.tag_listener_under_test", str(_COMPONENT / "tag_listener.py")
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


tag_listener = _load_tag_listener()
# The repeat guard reads the clock on each scan. Without Home Assistant the stub
# ``dt_util.now`` raises, so the clock is pinned here, as ``notifier_harness`` pins
# it for the notifier. A test that moves the clock patches it again.
tag_listener.dt_util = types.SimpleNamespace(
    now=lambda: datetime(2026, 6, 1, 9, tzinfo=UTC)
)


class _TagStore:
    def __init__(self) -> None:
        self.completed: list[str] = []
        self.callers: list = []

    def list_tasks(self):
        return [{"id": "t1", "name": "Filter", "tag_id": "tag-1", "enabled": True}]

    async def complete_task(self, task_id, *, origin=None):
        self.completed.append(task_id)
        self.callers.append(caller.current())


class _TagCoord:
    def __init__(self) -> None:
        self.store = _TagStore()
        self.settled = 0

    async def async_settle_buy_tasks(self):
        self.settled += 1


def _start_tag_listener(hass, *, now, later):
    """Start the listener with a fake ``hk.coordinator``.

    *now* is what ``find_coordinator`` gives, *later* what the wait gives.
    """
    waited: list = []

    async def _wait(_hass):
        waited.append(_hass)
        return later

    fake = types.ModuleType("hk.coordinator")
    fake.find_coordinator = lambda _hass: now
    fake.async_wait_for_coordinator = _wait
    saved = sys.modules.get("hk.coordinator")
    sys.modules["hk.coordinator"] = fake
    try:
        tag_listener.async_setup_tag_listener(hass)
    finally:
        if saved is None:
            sys.modules.pop("hk.coordinator", None)
        else:
            sys.modules["hk.coordinator"] = saved
    return waited


def _scan_event(tag_id="tag-1"):
    context = types.SimpleNamespace(id="scan-ctx", user_id="ann")
    return types.SimpleNamespace(data={"tag_id": tag_id}, context=context)


def _scan(hass, tag_id="tag-1"):
    hass.bus.listeners[tag_listener.EVENT_HA_TAG_SCANNED](_scan_event(tag_id))
    hass.run_pending()


def test_x02_5_a_scan_during_a_reload_completes_after_setup(monkeypatch):
    hass = _Hass()
    coord = _TagCoord()
    monkeypatch.setattr(
        tag_listener.tags, "tasks_for_tag", lambda tasks, tag_id: list(tasks)
    )
    waited = _start_tag_listener(hass, now=None, later=coord)
    _scan(hass)
    assert waited == [hass]
    assert coord.store.completed == ["t1"]
    assert coord.settled == 1


def test_x02_5_a_scan_with_a_loaded_entry_does_not_wait(monkeypatch):
    hass = _Hass()
    coord = _TagCoord()
    monkeypatch.setattr(
        tag_listener.tags, "tasks_for_tag", lambda tasks, tag_id: list(tasks)
    )
    waited = _start_tag_listener(hass, now=coord, later=None)
    _scan(hass)
    assert waited == []
    assert coord.store.completed == ["t1"]


def test_x02_5_an_unbound_tag_makes_no_task(monkeypatch):
    hass = _Hass()
    coord = _TagCoord()
    monkeypatch.setattr(tag_listener.tags, "tasks_for_tag", lambda tasks, tag_id: [])
    _start_tag_listener(hass, now=coord, later=None)
    hass.bus.listeners[tag_listener.EVENT_HA_TAG_SCANNED](_scan_event("other"))
    assert hass.pending == []


def test_x02_5_a_scan_that_waits_in_vain_does_nothing(monkeypatch):
    hass = _Hass()
    monkeypatch.setattr(
        tag_listener.tags, "tasks_for_tag", lambda tasks, tag_id: list(tasks)
    )
    waited = _start_tag_listener(hass, now=None, later=None)
    _scan(hass)
    assert waited == [hass]


def test_a_tag_scanned_again_within_10_seconds_acts_once(monkeypatch):
    # A reader that reads one tap 2 times, or a hand that taps again, completed a
    # recurring task 2 times. The second scan of the same tag is ignored.
    from datetime import timedelta

    start = datetime(2026, 6, 1, 9, tzinfo=UTC)
    clock = [start]
    monkeypatch.setattr(
        tag_listener,
        "dt_util",
        types.SimpleNamespace(now=lambda: clock[0]),
    )
    monkeypatch.setattr(
        tag_listener.tags, "tasks_for_tag", lambda tasks, tag_id: list(tasks)
    )
    hass = _Hass()
    coord = _TagCoord()
    _start_tag_listener(hass, now=coord, later=None)
    _scan(hass)
    clock[0] = start + timedelta(seconds=9)
    _scan(hass)
    assert coord.store.completed == ["t1"]
    clock[0] = start + timedelta(seconds=11)
    _scan(hass)
    assert coord.store.completed == ["t1", "t1"]


# ── the registration ─────────────────────────────────────────────────────────
def _function_source(name: str) -> str:
    tree = ast.parse((_COMPONENT / "__init__.py").read_text())
    return ast.unparse(
        next(
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.AsyncFunctionDef) and node.name == name
        )
    )


def test_x02_5_the_listeners_start_once_for_the_run():
    setup = _function_source("async_setup")
    assert "notifier.async_setup_notifications(hass)" in setup
    assert "tag_listener.async_setup_tag_listener(hass)" in setup
    entry_setup = _function_source("_async_setup_entry")
    assert "async_setup_notifications" not in entry_setup
    assert "async_setup_tag_listener" not in entry_setup


def test_a_scan_completes_with_a_child_of_the_scan_context(monkeypatch):
    """The completion has the user of the scan, and the scan as its parent (#467)."""
    for now, later in ((None, _TagCoord()), (_TagCoord(), None)):
        hass = _Hass()
        coord = later or now
        monkeypatch.setattr(
            tag_listener.tags, "tasks_for_tag", lambda tasks, tag_id: list(tasks)
        )
        _start_tag_listener(hass, now=now, later=later)
        _scan(hass)
        [context] = coord.store.callers
        assert (context.user_id, context.parent_id) == ("ann", "scan-ctx")
        assert caller.current() is None


def test_a_scan_during_a_reload_keeps_its_context_on_a_real_task(monkeypatch):
    """The entry loads after the scan callback returns, on a real asyncio task (#467).

    ``hass.async_create_task`` is ``loop.create_task`` here, as in Home Assistant.
    The task copies the context variables when it is created, inside the block, so
    the completion still has the scan context after the block ends.
    """
    coord = _TagCoord()
    loaded = asyncio.Event()
    monkeypatch.setattr(
        tag_listener.tags, "tasks_for_tag", lambda tasks, tag_id: list(tasks)
    )

    async def _run():
        loop = asyncio.get_running_loop()
        tasks = []
        hass = types.SimpleNamespace(
            bus=_Bus(),
            async_create_task=lambda coro: tasks.append(loop.create_task(coro)),
        )

        async def _wait(_hass):
            await loaded.wait()
            return coord

        fake = types.ModuleType("hk.coordinator")
        fake.find_coordinator = lambda _hass: None
        fake.async_wait_for_coordinator = _wait
        saved = sys.modules.get("hk.coordinator")
        sys.modules["hk.coordinator"] = fake
        try:
            tag_listener.async_setup_tag_listener(hass)
            hass.bus.listeners[tag_listener.EVENT_HA_TAG_SCANNED](_scan_event())
        finally:
            if saved is None:
                sys.modules.pop("hk.coordinator", None)
            else:
                sys.modules["hk.coordinator"] = saved
        # The callback has returned and the block has ended. Now the entry loads.
        assert caller.current() is None
        await asyncio.sleep(0)
        assert coord.store.callers == []
        loaded.set()
        await asyncio.gather(*tasks)

    asyncio.run(_run())
    [context] = coord.store.callers
    assert (context.user_id, context.parent_id) == ("ann", "scan-ctx")
