"""No service call that a companion makes holds the event loop for a long step.

A companion such as Car Keeper calls ``add_asset``, ``add_task``, ``complete_task``,
``update_asset`` and ``delete_task`` with ``blocking=True``. Home Assistant runs the
handler as an eager task inside the step of the caller, so a handler that does not
yield shows as 1 slow callback under ``PYTHONASYNCIODEBUG=1``. The handlers that
change the entity set reload the config entry, and the reload adds every Home Keeper
entity again in 1 step. That step is mostly Home Assistant's own work for each
entity, so the test cannot fail on it alone: it fails when Home Keeper's share grows.

It runs in the ``loop-steps`` job of ``test.yml`` (see the gate below).
``loop_steps_harness.py`` does the measurement in a fresh interpreter (see its
docstring) with asyncio debug mode on, on a store of 300 tasks and 30 appliances.

The budget is 250 ms for the median of 3 rounds. On the machine that set it, the
median was 57 to 62 ms for each reloading handler (91 to 128 ms before the calendar
and count fixes), and 4 ms for ``complete_task``. That is about 4 times the measured
step: a CI runner is slower, and a shared one varies, so a smaller margin fails for
no change. A single round can take 3 times the median when a garbage collection
falls in the step, so the test reads the median, not the longest round. The work
that the 2 fixes removed has exact tests that fail without them:
``test_the_event_builds_1_calendar_event`` and
``test_each_task_goes_through_the_filter_once``.
"""

from __future__ import annotations

import json
import os
import statistics
import subprocess
import sys
from pathlib import Path

import pytest

# The harness loads the real integration, which needs a current Home Assistant. The
# unit lane's Python makes pip go back to an old one, so this file runs only where
# HK_LOOP_STEPS_GATE is set: the `loop-steps` job in test.yml, which checks that it
# ran. The exact tests of the work it guards run in the unit lane.
if not os.environ.get("HK_LOOP_STEPS_GATE"):
    pytest.skip(
        "opt-in gate: set HK_LOOP_STEPS_GATE=1 (the loop-steps job does)",
        allow_module_level=True,
    )
pytest.importorskip("pytest_homeassistant_custom_component")

HARNESS = Path(__file__).with_name("loop_steps_harness.py")
BUDGET_SECONDS = 0.25
CALLS = ("add_asset", "add_task", "complete_task", "update_asset", "delete_task")


@pytest.fixture(scope="module")
def steps() -> dict:
    env = {
        **os.environ,
        "HK_STEPS_TASKS": "300",
        "HK_STEPS_ASSETS": "30",
        "HK_STEPS_ROUNDS": "3",
        "HK_STEPS_PROFILE": "",
    }
    run = subprocess.run(
        [sys.executable, str(HARNESS)],
        capture_output=True,
        text=True,
        env=env,
        timeout=600,
        check=False,
    )
    assert run.returncode == 0, run.stderr[-4000:]
    return json.loads(run.stdout)


def test_every_call_was_measured(steps):
    """A harness that stopped early must not pass the budget by measuring nothing."""
    assert set(steps) == set(CALLS)
    for name in CALLS:
        assert len(steps[name]["samples"]) == 3, name
        assert min(steps[name]["samples"]) > 0, name


@pytest.mark.parametrize("name", CALLS)
def test_the_longest_step_is_within_budget(steps, name):
    median = statistics.median(steps[name]["samples"])
    assert median <= BUDGET_SECONDS, (
        f"home_keeper.{name} held the event loop for {median * 1000:.0f} ms "
        f"(budget {BUDGET_SECONDS * 1000:.0f} ms) in {steps[name]['where']}; "
        f"rounds: {steps[name]['samples']}"
    )
