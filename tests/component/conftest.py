"""The component tier: the real integration in Home Assistant's own test harness.

Run it with ``bash ci/test-python-component.sh``. It runs with ``--confcutdir`` set
to this folder, so ``tests/conftest.py`` does not load: that file puts stub parent
packages in ``sys.modules`` for the pure core, and the real package cannot load
beside them. For the same reason the unit lane ignores this folder.

2 checks are autouse, so a new test gets them with no extra work:

* **Loop steps.** Asyncio debug mode is on and every event-loop step of the test
  body is timed. A step over :data:`LOOP_STEP_BUDGET` fails the test. A test that
  must do a long step says why with ``@pytest.mark.loop_steps_opt_out(reason=...)``,
  and ``test_opt_outs.py`` lists every such test.
* **Logs.** A WARNING or ERROR from Home Keeper or from Home Assistant's template
  helper fails the test, so the log gate of the Docker lanes is not the first to see
  it. A test that provokes one on purpose names it with
  ``@pytest.mark.allowed_log(pattern, reason=...)``.
"""

from __future__ import annotations

import asyncio
import gc
import logging
import re
import time
from collections.abc import AsyncIterator, Iterator
from contextlib import ExitStack
from datetime import timedelta
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from pytest_homeassistant.common import MockConfigEntry

from custom_components.home_keeper import assets as asset_model
from custom_components.home_keeper import models, recurrence
from custom_components.home_keeper.const import DOMAIN, STORAGE_KEY, STORAGE_VERSION
from custom_components.home_keeper.coordinator import (
    HomeKeeperCoordinator,
    find_coordinator,
)

#: The longest event-loop step a component test may take, with asyncio debug on.
#: The service calls of a companion measure 5 to 60 ms on a store of 300 tasks
#: (``test_service_loop_steps.py``). A shared CI runner is several times slower and
#: varies, so the budget is about 4 times that.
LOOP_STEP_BUDGET = 0.25

#: The loggers whose WARNING and ERROR records fail a test.
CHECKED_LOGGERS = ("custom_components.home_keeper", "homeassistant.helpers.template")


class LoopSteps:
    """Times every event-loop step (each ``Handle._run``) while it is on.

    The time of a full garbage collection does not count. It walks all objects of the
    test run, takes some 100 ms and comes in any step of any test.
    """

    def __init__(self) -> None:
        self.on = False
        self._started = self._collecting = self._collected = 0.0
        self._clear()

    def _on_gc(self, phase: str, info: dict[str, int]) -> None:
        if info["generation"] < 2:
            return
        if phase == "start":
            self._collecting = time.perf_counter()
        else:
            # Another thread can start it before the step. It stops the loop too.
            begin = max(self._collecting, self._started)
            self._collected += time.perf_counter() - begin

    def _clear(self) -> None:
        self.longest = 0.0
        self.where = ""
        self.samples: list[float] = []

    async def start_over(self) -> None:
        """End the current step, then forget every step so far.

        A step is timed when it ends. So the work before this call is in the same step
        as the work after it, unless the step ends here. There is no other way to clear
        the times, so a test cannot count its own preparation.
        """
        await asyncio.sleep(0)
        self._clear()

    @staticmethod
    def describe(handle: asyncio.Handle) -> str:
        owner = getattr(handle._callback, "__self__", None)
        if isinstance(owner, asyncio.Task):
            coro = owner.get_coro()
            return getattr(coro, "__qualname__", repr(coro))
        callback = handle._callback
        return str(getattr(callback, "__qualname__", repr(callback)))[:200]

    def install(self) -> Iterator[None]:
        original = asyncio.events.Handle._run
        steps = self

        def timed(handle: asyncio.Handle) -> None:
            if not steps.on:
                return original(handle)
            steps._collected = 0.0
            start = steps._started = time.perf_counter()
            try:
                return original(handle)
            finally:
                spent = time.perf_counter() - start - steps._collected
                steps.samples.append(spent)
                if spent > steps.longest:
                    steps.longest = spent
                    steps.where = steps.describe(handle)

        asyncio.events.Handle._run = timed  # type: ignore[method-assign]
        gc.callbacks.append(steps._on_gc)
        try:
            yield
        finally:
            gc.callbacks.remove(steps._on_gc)
            asyncio.events.Handle._run = original  # type: ignore[method-assign]


@pytest.fixture(autouse=True)
async def loop_steps(request: pytest.FixtureRequest) -> AsyncIterator[LoopSteps]:
    """Fail a test whose body holds the event loop longer than the budget."""
    steps = LoopSteps()
    loop = asyncio.get_running_loop()
    debug, slow = loop.get_debug(), loop.slow_callback_duration
    loop.set_debug(True)
    loop.slow_callback_duration = 0.05
    gen = steps.install()
    next(gen)
    steps.on = True
    try:
        yield steps
    finally:
        steps.on = False
        next(gen, None)
        loop.set_debug(debug)
        loop.slow_callback_duration = slow
    if request.node.get_closest_marker("loop_steps_opt_out") is not None:
        return
    assert steps.longest <= LOOP_STEP_BUDGET, (
        f"1 event-loop step took {steps.longest * 1000:.0f} ms in {steps.where} "
        f"(budget {LOOP_STEP_BUDGET * 1000:.0f} ms)"
    )


@pytest.fixture(autouse=True)
def checked_logs(
    request: pytest.FixtureRequest, caplog: pytest.LogCaptureFixture
) -> Iterator[None]:
    """Fail a test that logs a WARNING or ERROR from a checked logger."""
    caplog.set_level(logging.WARNING)
    yield
    allowed = [
        re.compile(marker.args[0])
        for marker in request.node.iter_markers("allowed_log")
    ]
    bad = [
        f"{record.name} {record.levelname}: {record.getMessage()}"
        for record in caplog.get_records("call") + caplog.get_records("setup")
        if record.levelno >= logging.WARNING
        and record.name.startswith(CHECKED_LOGGERS)
        and not any(pattern.search(record.getMessage()) for pattern in allowed)
    ]
    assert bad == [], "Home Keeper logged a warning or an error:\n" + "\n".join(bad)


def build_store(*, tasks: int = 6, assets: int = 2, history: int = 3) -> dict[str, Any]:
    """A store document of *tasks* tasks and *assets* virtual appliances.

    Each task has *history* completions.
    """
    now = dt_util.now()
    task_map: dict[str, Any] = {}
    asset_map: dict[str, Any] = {}
    for i in range(assets):
        asset = asset_model.build_asset(
            {
                "name": f"Appliance {i}",
                "kind": "virtual",
                "manufacturer": "Acme",
                "parts": [{"name": f"Filter {i}-{p}"} for p in range(2)],
            },
            now=now,
        )
        asset_map[asset["id"]] = asset
    for i in range(tasks):
        data: dict[str, Any] = {"name": f"Task {i}", "notes": "Some notes"}
        if i % 3 == 0:
            data["rrule"] = f"FREQ=WEEKLY;INTERVAL={1 + i % 2};BYDAY=MO,TH"
            data["anchor"] = (now - timedelta(days=400)).isoformat()
        else:
            data["interval"] = 1 + i % 12
            data["unit"] = "weeks"
        # As the store does it: each completion is made at its own time, oldest first.
        last = now - timedelta(days=i % 30)
        task = models.build_task(data, now=last - timedelta(weeks=history))
        for week in reversed(range(history)):
            done = last - timedelta(weeks=week)
            recurrence.apply_completion(task, done, now=done)
        task_map[task["id"]] = task
    return {"tasks": task_map, "assets": asset_map}


@pytest.fixture
def hk_store() -> dict[str, Any]:
    """The store the integration loads. A test module can override it."""
    return build_store()


@pytest.fixture
def hk_options() -> dict[str, Any]:
    """The options of the config entry. A test module can override it."""
    return {}


@pytest.fixture
async def hk(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    hass_storage: dict[str, Any],
    hk_store: dict[str, Any],
    hk_options: dict[str, Any],
    loop_steps: LoopSteps,
) -> AsyncIterator[MockConfigEntry]:
    """Home Keeper set up on *hk_store*. Setup does not count for the loop steps.

    The panel, the card and the HTTP views need the frontend package, which the
    test harness does not have. They register once at setup and play no part in a
    service call, so they are stubbed. ``hass.http`` is a mock for the same reason.
    """
    hass_storage[STORAGE_KEY] = {
        "version": STORAGE_VERSION,
        "minor_version": 1,
        "key": STORAGE_KEY,
        "data": hk_store,
    }
    hass.http = MagicMock()
    hass.config.components.update({"http", "frontend"})
    base = "custom_components.home_keeper"
    with ExitStack() as stack:
        stack.enter_context(patch(f"{base}.panel.async_register_panel", AsyncMock()))
        stack.enter_context(patch(f"{base}.card.async_register_card", AsyncMock()))
        stack.enter_context(
            patch(f"{base}.manuals.async_register_http", lambda hass: None)
        )
        stack.enter_context(
            patch(f"{base}.transfer_http.async_register_http", lambda hass: None)
        )
        entry = MockConfigEntry(domain=DOMAIN, title="Home Keeper", options=hk_options)
        entry.add_to_hass(hass)
        assert await async_setup_component(hass, DOMAIN, {})
        await hass.async_block_till_done()
        await loop_steps.start_over()
        yield entry
        loop_steps.on = False


def coordinator(hass: HomeAssistant) -> HomeKeeperCoordinator:
    coord = find_coordinator(hass)
    assert coord is not None
    return coord
