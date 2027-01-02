"""The automation that the guide gives for a linked task (#280), from the page itself.

The page is ``docs/guide/tasks/snooze-and-skip.md``. A user copies this text, so a
typing error or a renamed service in it must fail here.
"""

from __future__ import annotations

import re
import time
from pathlib import Path

import yaml
from conftest import HA_URL, call_service, get_state

_PAGE = Path(__file__).resolve().parents[2] / "docs/guide/tasks/snooze-and-skip.md"


def _guide_automation() -> dict:
    section = _PAGE.read_text().split("\n### Linked task\n")[1]
    block = re.search(r"```yaml\n(.*?)```", section, re.DOTALL)
    assert block is not None
    return yaml.safe_load(block[1])


def _task(ha, task_id: str) -> dict:
    resp = call_service(ha, "home_keeper", "list_tasks", {}, return_response=True)
    tasks = resp.get("service_response", resp)["tasks"]
    return next(t for t in tasks if t["id"] == task_id)


def _add(ha, name: str, anchor: str, **fields) -> str:
    data = {"name": name, "rrule": "FREQ=WEEKLY", "anchor": anchor, **fields}
    resp = call_service(ha, "home_keeper", "add_task", data, return_response=True)
    return resp.get("service_response", resp)["task_id"]


def _wait(check, what: str, timeout: float = 20) -> None:
    deadline = time.monotonic() + timeout
    while not check():
        assert time.monotonic() < deadline, what
        time.sleep(0.5)


def test_the_guide_automation_skips_the_linked_task(ha):
    url = f"{HA_URL}/api/config/automation/config/hk_guide_linked_task"
    config = {"alias": "HK guide linked task", **_guide_automation()}
    tasks = []
    try:
        late = {"automatic_skip": {"at": "09:00"}}
        out = _add(ha, "Take the bin out", "2030-01-02T19:00:00", **late)
        tasks.append(out)
        back = _add(ha, "Bring the bin in", "2030-01-03T20:00:00")
        tasks.append(back)
        other = _add(ha, "Water the plants", "2030-01-02T19:00:00")
        tasks.append(other)
        ha.post(url, json=config).raise_for_status()

        def is_on() -> bool:
            state = get_state(ha, "automation.hk_guide_linked_task")
            return state is not None and state["state"] == "on"

        _wait(is_on, "the automation did not turn on")

        # A skip of a different task does nothing. The automation runs in order, so the
        # second skip shows that it also read the first one.
        call_service(ha, "home_keeper", "skip_task", {"task_id": other})
        call_service(ha, "home_keeper", "skip_task", {"task_id": out})
        _wait(lambda: _task(ha, back)["skips"], "the linked task has no skip")
        linked = _task(ha, back)
        assert len(linked["skips"]) == 1
        assert linked["next_due"].startswith("2030-01-10T20:00:00")
        assert linked["completions"] == []
        assert _task(ha, out)["next_due"].startswith("2030-01-09T19:00:00")
    finally:
        ha.delete(url)
        for task_id in tasks:
            call_service(ha, "home_keeper", "delete_task", {"task_id": task_id})
