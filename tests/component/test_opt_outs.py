"""The checks and the store of the component tier work, and each opt-out has a reason.

A check that cannot fail checks nothing, so the first 2 tests make each one fire.
The last test lists each test that opts out of a check: a new opt-out is a change of
this list, so it shows in review.
"""

from __future__ import annotations

import ast
import asyncio
import logging
import time
from pathlib import Path

import pytest
from homeassistant.core import HomeAssistant

from .conftest import LOOP_STEP_BUDGET, LoopSteps, coordinator

HERE = Path(__file__).parent

#: Every test that opts out of the loop-step budget, as ``file::test``.
LOOP_STEP_OPT_OUTS = {
    "test_opt_outs.py::test_the_loop_step_monitor_sees_a_long_step",
}
#: Every test that allows a warning log, as ``file::test``.
ALLOWED_LOGS = {
    "test_definition_edit.py::test_a_condition_with_no_answer_keeps_the_task_due",
    "test_opt_outs.py::test_the_log_check_sees_an_allowed_warning",
    "test_dynamic_entities.py::test_a_self_owned_task_device_goes_with_its_task",
}


def _long_work() -> None:
    time.sleep(LOOP_STEP_BUDGET + 0.05)


@pytest.mark.loop_steps_opt_out(reason="it makes a long step to test the monitor")
async def test_the_loop_step_monitor_sees_a_long_step(loop_steps: LoopSteps) -> None:
    # A step is timed when it ends, so the long step is a callback of its own.
    done = asyncio.get_running_loop().create_future()

    def long_step() -> None:
        _long_work()
        done.set_result(None)

    asyncio.get_running_loop().call_soon(long_step)
    await done
    assert loop_steps.longest > LOOP_STEP_BUDGET
    assert loop_steps.where.endswith("long_step")


async def test_a_long_preparation_does_not_count(loop_steps: LoopSteps) -> None:
    _long_work()
    await loop_steps.start_over()
    await asyncio.sleep(0)
    assert 0 < loop_steps.longest <= LOOP_STEP_BUDGET


@pytest.mark.allowed_log("on purpose", reason="it tests the log check")
async def test_the_log_check_sees_an_allowed_warning(
    caplog: pytest.LogCaptureFixture,
) -> None:
    logging.getLogger("custom_components.home_keeper.test").warning("on purpose")
    assert "on purpose" in caplog.text


async def test_the_store_of_the_tests_has_completions(hass: HomeAssistant, hk) -> None:
    """Completions under a key that the store does not read would be lost."""
    tasks = coordinator(hass).store.list_tasks()
    assert [len(task["completions"]) for task in tasks] == [3] * 6
    assert all(t["last_completed"] == t["completions"][-1]["ts"] for t in tasks)


def _marked(marker: str) -> set[str]:
    """``file::test`` for each test function under a mark with a ``reason``."""
    found: set[str] = set()
    for path in sorted(HERE.glob("test_*.py")):
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
            if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                continue
            for deco in node.decorator_list:
                if not (
                    isinstance(deco, ast.Call)
                    and isinstance(deco.func, ast.Attribute)
                    and deco.func.attr == marker
                ):
                    continue
                reason = {kw.arg: kw.value for kw in deco.keywords}.get("reason")
                assert isinstance(reason, ast.Constant) and str(reason.value).strip(), (
                    f"{path.name}::{node.name}: {marker} needs a reason"
                )
                found.add(f"{path.name}::{node.name}")
    return found


def test_every_opt_out_is_listed() -> None:
    assert _marked("loop_steps_opt_out") == LOOP_STEP_OPT_OUTS
    assert _marked("allowed_log") == ALLOWED_LOGS
