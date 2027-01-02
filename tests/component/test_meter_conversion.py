"""The meter of each usage task after an upgrade from version 0.40.0.

``storage-0.40.0-meters.json`` is a storage document that the services of version 0.40.0
wrote, with 1 task for each way that a meter start changes. ``expected`` has the start
and the due date of each task in that version, now and after an undo of each entry.
"""

from __future__ import annotations

import copy
import json
import logging
from pathlib import Path
from typing import Any

import pytest
from homeassistant.core import HomeAssistant

from custom_components.home_keeper import meter_log
from custom_components.home_keeper.const import DOMAIN

from .conftest import STORAGE_KEY, coordinator

FIXTURE = Path(__file__).parent.parent / "fixtures" / "storage-0.40.0-meters.json"
OLD = json.loads(FIXTURE.read_text())
BROKEN = "broken"


def _start(task: dict[str, Any]) -> float | None:
    return (task.get("sensor") or {}).get("baseline")


@pytest.fixture
def hk_store() -> dict[str, Any]:
    return copy.deepcopy(OLD["storage"])


@pytest.mark.usefixtures("hk")
async def test_an_upgrade_changes_no_start_no_due_date_and_no_undo(
    hass: HomeAssistant,
) -> None:
    store = coordinator(hass).store
    converted = copy.deepcopy(store.get_tasks())
    for name, want in OLD["expected"].items():
        task = store.get_task(want["id"])
        assert (_start(task), task["next_due"]) == (want["start"], want["next_due"]), (
            name
        )
        for log, delete in (
            ("completions", store.delete_completion),
            ("skips", store.delete_skip),
        ):
            for entry in converted[want["id"]].get(log) or []:
                store._tasks[want["id"]] = copy.deepcopy(converted[want["id"]])
                after = await delete(want["id"], entry["ts"])
                undo = want["undo"][entry["ts"]]
                assert (_start(after), after["next_due"]) == (
                    undo["start"],
                    undo["next_due"],
                ), (name, entry)


@pytest.mark.usefixtures("hk")
async def test_a_second_load_changes_nothing(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    store = coordinator(hass).store
    saved = copy.deepcopy(hass_storage[STORAGE_KEY]["data"]["tasks"])
    usage = [t for t in saved.values() if meter_log.usage_binding(t)]
    assert len(usage) == 13
    assert all(meter_log.COUNT_START in task for task in usage)
    del hass_storage[STORAGE_KEY]["data"]["problem_notes"]
    writes = []
    save = store._save

    async def count() -> None:
        writes.append(1)
        await save()

    store._save = count
    await store.load()
    assert store.get_tasks() == saved
    assert writes == []


class TestABadTask:
    """1 task with a log that raises. The others are converted."""

    @pytest.fixture
    def hk_store(self, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
        stored = copy.deepcopy(OLD["storage"])
        bad = stored["tasks"][OLD["expected"]["plain"]["id"]]
        bad["name"] = BROKEN
        convert = meter_log.convert

        def raises(task: dict[str, Any]) -> bool:
            if task["name"] == BROKEN:
                task["completions"].clear()
                raise KeyError("ts")
            return convert(task)

        monkeypatch.setattr(meter_log, "convert", raises)
        return stored

    @pytest.mark.allowed_log(
        "Could not convert the meter log of task .* .broken.",
        reason="the log of 1 task raises, on purpose",
    )
    @pytest.mark.usefixtures("hk")
    async def test_it_keeps_its_start_and_its_log(
        self, hass: HomeAssistant, caplog: pytest.LogCaptureFixture
    ) -> None:
        store = coordinator(hass).store
        for want in OLD["expected"].values():
            task = store.get_task(want["id"])
            assert _start(task) == want["start"]
        bad = store.get_task(OLD["expected"]["plain"]["id"])
        assert len(bad["completions"]) == 3
        lines = [
            r for r in caplog.get_records("setup") if "meter log" in r.getMessage()
        ]
        assert [r.levelno for r in lines] == [logging.WARNING]
        assert BROKEN in lines[0].getMessage()
        await hass.services.async_call(
            DOMAIN,
            "complete_task",
            {"task_id": bad["id"], "reading": 7000},
            blocking=True,
        )
        assert _start(store.get_task(bad["id"])) == 7000
