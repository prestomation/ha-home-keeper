"""Measure the longest event-loop step of each Home Keeper service handler.

Run it as a script in a fresh interpreter:
``python tests/component/loop_steps_harness.py``.
It prints 1 JSON object. For each measured call it gives the longest step of each
round in seconds (``samples``), the longest of all (``longest``), and the coroutine
or callback that took it (``where``). It gives the numbers of a PR's before and
after table. The gate is ``test_service_loop_steps.py`` in this folder.

It must run in its own process. ``tests/conftest.py`` puts stub parent packages in
``sys.modules`` for the pure core, and the real integration package cannot load
beside them.

The harness boots a real Home Assistant (the test harness of
``pytest-homeassistant``), seeds a store of realistic size, sets up
the integration, and then makes the calls that a companion makes with
``blocking=True``. Asyncio debug mode is on, as under ``PYTHONASYNCIODEBUG=1``, and
every loop step is timed.
"""

from __future__ import annotations

import asyncio
import cProfile
import json
import os
import pstats
import sys
import tempfile
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import timedelta
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_ROOT))

# A store of the size a busy home has: many tasks with a long history, and
# appliances with parts. The numbers are well above a typical store, so a real
# install sees less.
N_TASKS = int(os.environ.get("HK_STEPS_TASKS", "300"))
N_ASSETS = int(os.environ.get("HK_STEPS_ASSETS", "30"))
N_HISTORY = int(os.environ.get("HK_STEPS_HISTORY", "12"))
N_ROUNDS = int(os.environ.get("HK_STEPS_ROUNDS", "3"))
# Set HK_STEPS_PROFILE=<call name> to print a profile of the longest step of that call.
PROFILE = os.environ.get("HK_STEPS_PROFILE", "")


class StepClock:
    """Times each loop step (each ``Handle._run``) while it is on."""

    def __init__(self) -> None:
        self.longest = 0.0
        self.where = ""
        self.on = False
        self.profile: cProfile.Profile | None = None

    @contextmanager
    def install(self) -> Iterator[None]:
        original = asyncio.events.Handle._run
        clock = self

        def timed(handle: asyncio.events.Handle) -> None:
            if not clock.on:
                return original(handle)
            owner = getattr(handle._callback, "__self__", None)
            profiler = cProfile.Profile() if PROFILE else None
            start = time.perf_counter()
            try:
                if profiler is None:
                    return original(handle)
                return profiler.runcall(original, handle)
            finally:
                spent = time.perf_counter() - start
                if spent > clock.longest:
                    clock.longest = spent
                    clock.where = _describe(handle, owner)
                    clock.profile = profiler

        asyncio.events.Handle._run = timed  # type: ignore[method-assign]
        try:
            yield
        finally:
            asyncio.events.Handle._run = original  # type: ignore[method-assign]

    @contextmanager
    def measure(self) -> Iterator[None]:
        self.longest = 0.0
        self.where = ""
        self.on = True
        try:
            yield
        finally:
            self.on = False


def _describe(handle: asyncio.events.Handle, owner: Any) -> str:
    """Name the coroutine that a step resumed, or the callback it ran."""
    if isinstance(owner, asyncio.Task):
        coro = owner.get_coro()
        return getattr(coro, "__qualname__", repr(coro))
    return getattr(handle._callback, "__qualname__", repr(handle._callback))[:200]


def _seed_store(config_dir: Path) -> None:
    from homeassistant.util import dt as dt_util

    from custom_components.home_keeper import assets as asset_model
    from custom_components.home_keeper import models, recurrence

    now = dt_util.now()
    task_map: dict[str, Any] = {}
    asset_map: dict[str, Any] = {}
    for i in range(N_ASSETS):
        asset = asset_model.build_asset(
            {
                "name": f"Appliance {i}",
                "kind": "virtual",
                "manufacturer": "Acme",
                "model": f"Model {i}",
                "notes": "A note " * 20,
                "parts": [
                    {"name": f"Filter {i}-{p}", "part_number": f"F{i}{p}"}
                    for p in range(3)
                ],
            },
            now=now,
        )
        asset_map[asset["id"]] = asset
    for i in range(N_TASKS):
        data: dict[str, Any] = {"name": f"Task {i}", "notes": "Some notes " * 10}
        if i % 3 == 0:
            # A fixed schedule, so the calendar and next_due walk a rule.
            data["rrule"] = f"FREQ=WEEKLY;INTERVAL={1 + i % 2};BYDAY=MO,TH"
            data["anchor"] = (now - timedelta(days=400)).isoformat()
        else:
            data["interval"] = 1 + i % 12
            data["unit"] = "weeks"
        # Each completion is made at its own time, oldest first. The last one is some
        # days ago, so some tasks are overdue.
        last = now - timedelta(days=i % 30)
        task = models.build_task(data, now=last - timedelta(weeks=N_HISTORY))
        for week in reversed(range(N_HISTORY)):
            done = last - timedelta(weeks=week)
            recurrence.apply_completion(task, done, now=done)
        task_map[task["id"]] = task
    storage = config_dir / ".storage"
    storage.mkdir(parents=True, exist_ok=True)
    (storage / "home_keeper").write_text(
        json.dumps(
            {
                "version": 1,
                "minor_version": 1,
                "key": "home_keeper",
                "data": {"tasks": task_map, "assets": asset_map},
            }
        )
    )


@contextmanager
def _no_http() -> Iterator[None]:
    """Skip the panel, the card and the HTTP views: they need the frontend package.

    They register once at setup and play no part in a service call.
    """
    base = "custom_components.home_keeper"
    with (
        patch(f"{base}.panel.async_register_panel", AsyncMock()),
        patch(f"{base}.card.async_register_card", AsyncMock()),
        patch(f"{base}.manuals.async_register_http", lambda hass: None),
        patch(f"{base}.transfer_http.async_register_http", lambda hass: None),
    ):
        yield


async def _run(config_dir: Path) -> dict[str, Any]:
    from homeassistant import loader
    from homeassistant.helpers import frame
    from homeassistant.setup import async_setup_component
    from pytest_homeassistant.common import (
        MockConfigEntry,
        async_test_home_assistant,
    )

    import custom_components.home_keeper  # noqa: F401  (load the patch targets)

    _seed_store(config_dir)
    loop = asyncio.get_running_loop()
    clock = StepClock()
    results: dict[str, Any] = {}

    async with async_test_home_assistant(config_dir=str(config_dir)) as hass:
        hass.data.pop(loader.DATA_CUSTOM_COMPONENTS)
        frame.async_setup(hass)
        # The calendar and the shopping list register HTTP views. A mock takes
        # them: a real server would need a free port, and a port picked before the
        # bind can be taken by another process in between.
        hass.http = MagicMock()
        hass.config.components.update({"http", "frontend"})
        # A to-do list that 1 profile syncs onto, so each task change also runs
        # the profile sync, as on a real install with a synced list.
        MockConfigEntry(domain="shopping_list").add_to_hass(hass)
        assert await async_setup_component(hass, "shopping_list", {})
        MockConfigEntry(
            domain="home_keeper",
            title="Home Keeper",
            options={
                "profiles": [
                    {
                        "name": "Everything",
                        "sync": {"entity_id": "todo.shopping_list"},
                    }
                ]
            },
        ).add_to_hass(hass)
        with _no_http():
            assert await async_setup_component(hass, "home_keeper", {})
            await hass.async_block_till_done()
            await _attach_tasks_to_devices(hass)

            loop.set_debug(True)
            loop.slow_callback_duration = 0.05

            async def call(service: str, data: dict[str, Any]) -> Any:
                return await hass.services.async_call(
                    "home_keeper",
                    service,
                    data,
                    blocking=True,
                    return_response=service == "add_task",
                )

            def record(name: str) -> None:
                best = results.setdefault(
                    name, {"longest": 0.0, "where": "", "samples": []}
                )
                best["samples"].append(round(clock.longest, 4))
                if clock.longest > best["longest"]:
                    best["longest"] = round(clock.longest, 4)
                    best["where"] = clock.where
                if name == PROFILE and clock.profile is not None:
                    pstats.Stats(clock.profile, stream=sys.stderr).sort_stats(
                        "cumulative"
                    ).print_stats(40)

            with clock.install():
                for rnd in range(N_ROUNDS):
                    with clock.measure():
                        await call(
                            "add_asset",
                            {
                                "name": f"Car {rnd}",
                                "managed_by": {
                                    "integration": "car_keeper",
                                    "display_name": "Car Keeper",
                                },
                                "source": {"car_keeper": {"vin": f"VIN{rnd}"}},
                                "parts": [{"name": "Oil filter"}],
                            },
                        )
                        await hass.async_block_till_done()
                    record("add_asset")
                    coord = _coordinator(hass)
                    car = next(
                        a
                        for a in coord.store.list_assets()
                        if a["name"] == f"Car {rnd}"
                    )

                    with clock.measure():
                        response = await call(
                            "add_task",
                            {
                                "name": f"Oil change {rnd}",
                                "interval": 6,
                                "unit": "months",
                                "device_id": car["device_id"],
                                "managed_by": {
                                    "integration": "car_keeper",
                                    "display_name": "Car Keeper",
                                },
                                "source": {"car_keeper": {"kind": "oil"}},
                            },
                        )
                        await hass.async_block_till_done()
                    record("add_task")
                    task_id = response["task_id"]

                    with clock.measure():
                        await call("complete_task", {"task_id": task_id})
                        await hass.async_block_till_done()
                    record("complete_task")

                    with clock.measure():
                        await call(
                            "update_asset",
                            {"asset_id": car["id"], "notes": f"Odometer {rnd}"},
                        )
                        await hass.async_block_till_done()
                    record("update_asset")

                    with clock.measure():
                        await call("delete_task", {"task_id": task_id})
                        await hass.async_block_till_done()
                    record("delete_task")

        loop.set_debug(False)
        await hass.async_stop(force=True)
    return results


async def _attach_tasks_to_devices(hass: Any) -> None:
    """Put every third task on an appliance, so the reload builds its entities."""
    coord = _coordinator(hass)
    devices = [a["device_id"] for a in coord.store.list_assets() if a["device_id"]]
    for i, task in enumerate(coord.store.list_tasks()):
        if i % 3 == 2:
            task["device_id"] = devices[i % len(devices)]
    await coord.store.async_persist()
    assert await hass.config_entries.async_reload(coord.entry.entry_id)
    await hass.async_block_till_done()


def _coordinator(hass: Any) -> Any:
    from custom_components.home_keeper.coordinator import find_coordinator

    coord = find_coordinator(hass)
    assert coord is not None
    return coord


def main() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        results = asyncio.run(_run(Path(tmp)))
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
