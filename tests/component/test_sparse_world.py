"""Every preset runs on entities that have only the attributes they must have (#653).

``sparse_world.py`` makes the entities from the presets. Each test adds 1 preset as a
user does, and then changes the state of its entities. Any WARNING or ERROR of any
logger fails the test, and each task must arm, stay or clear as the state says.
"""

from __future__ import annotations

import gc
import logging
import re
from collections.abc import Iterator
from datetime import timedelta
from typing import Any
from unittest.mock import patch

import pytest
from homeassistant.const import ATTR_RESTORED, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import REQUEST_REFRESH_DEFAULT_COOLDOWN
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.home_keeper import (
    companions,
    declarative_companions,
    declarative_presets,
    preset_registry,
)
from custom_components.home_keeper.const import DOMAIN

from . import sparse_world
from .conftest import coordinator

COMPANIONS = {
    **sparse_world.stub_registrations(),
    "sparse_companion": sparse_world.SPARSE_COMPANION,
}


def _companion_presets() -> list[Any]:
    """``(companion, preset id)`` for each preset of each companion."""
    return [
        pytest.param(name, preset_id, id=preset_id)
        for name, data in COMPANIONS.items()
        for preset_id in preset_registry.build_registration(
            data["domain"], data["rows"], data.get("duty_names")
        ).preset_ids
    ]


@pytest.fixture
def hk_store() -> dict[str, Any]:
    """An empty store, so each task in a test is from its preset."""
    return {"tasks": {}, "assets": {}}


@pytest.fixture(autouse=True)
def quiet_logs(caplog: pytest.LogCaptureFixture) -> Iterator[None]:
    """Fail on a WARNING or ERROR of any logger, not only of the checked ones.

    The asyncio line about a slow callback is a time measurement. The ``loop_steps``
    fixture times the same steps against ``LOOP_STEP_BUDGET``.
    """
    yield
    bad = [
        f"{record.name} {record.levelname}: {record.getMessage()}"
        for record in caplog.get_records("call")
        if record.levelno >= logging.WARNING
        and not (record.name == "asyncio" and record.msg.startswith("Executing "))
    ]
    assert bad == [], "A sparse entity made a warning or an error:\n" + "\n".join(bad)


@pytest.fixture(autouse=True)
def no_garbage_collection() -> Iterator[None]:
    """Keep a full garbage collection out of the timed event-loop steps.

    So many tests in 1 process make a full collection long: 160 ms, where the longest
    step of the code is 15 ms. The budget must measure the code.
    """
    gc.disable()
    try:
        yield
    finally:
        gc.enable()


#: What a template renders for an entity with no reading.
NO_READING = re.compile(r"\b(?:None|unknown|unavailable)\b")


class Home:
    """The entities of 1 preset, and what its tasks must do."""

    def __init__(self, hass: HomeAssistant, preset: Any, *, device: bool) -> None:
        self.hass = hass
        self.preset = preset
        self.kind = sparse_world.kind_of(preset)
        self.trigger = preset["default_spec"]["trigger"]
        self.entities = sparse_world.add_entities(hass, preset, device=device)
        self.armed = False

    def write(self, state: str | None, attributes: dict[str, Any]) -> None:
        """Give each entity *state*, or no state."""
        for entity_id in self.entities:
            if state is None:
                self.hass.states.async_remove(entity_id)
            else:
                self.hass.states.async_set(entity_id, state, attributes)

    def decides(self, attributes: dict[str, Any]) -> bool:
        return all(attributes.get(name) for name in self.kind.needs)

    async def settle(self) -> None:
        """Let the timers run: the hold of the trigger and the refresh debouncer.

        A task with no device-page entities waits for the debounced refresh. Only Home
        Assistant's clock moves. A frozen process clock also freezes the one that the
        ``loop_steps`` fixture reads.
        """
        await self.hass.async_block_till_done()
        later = dt_util.now()
        # The refresh starts the hold, so the hold comes second.
        for wait in (
            REQUEST_REFRESH_DEFAULT_COOLDOWN,
            self.trigger.get("for_seconds"),
        ):
            if not wait:
                continue
            later += timedelta(seconds=wait + 1)
            with patch.object(dt_util, "now", return_value=later):
                async_fire_time_changed(self.hass, later)
                await self.hass.async_block_till_done()

    async def add(self) -> str:
        """Add the preset as the panel does, and return the id of the companion."""
        response = await self.hass.services.async_call(
            DOMAIN,
            "add_declarative_companion",
            self.preset["default_spec"],
            blocking=True,
            return_response=True,
        )
        assert response is not None
        await self.settle()
        return str(response["companion"]["id"])

    def check(self, where: str) -> None:
        """1 task for each entity, with clean text, armed or dormant as expected."""
        tasks = coordinator(self.hass).store.get_tasks().values()
        bound = {task["sensor"]["entity_id"]: task for task in tasks}
        assert sorted(bound) == sorted(self.entities), (
            f"{where}: preset {self.preset['id']} does not select its sparse entities. "
            "Correct add_entities in tests/component/sparse_world.py."
        )
        for entity_id, task in bound.items():
            assert task["name"].strip(), f"{where}: {entity_id} has no task name"
            for text in (task["name"], task["notes"] or ""):
                assert "{{" not in text, f"{where}: {entity_id} shows a template"
                assert "None" not in text, f"{where}: {text}"
            assert (task["next_due"] is not None) is self.armed, (
                f"{where}: the task of {entity_id} must be "
                f"{'armed' if self.armed else 'dormant'}"
            )

    def preview(self) -> None:
        """The panel's live preview renders the same templates."""
        sync = coordinator(self.hass).declarative_sync
        assert sync is not None
        result = sync.preview(
            declarative_companions.normalize_declarative_companion(
                self.preset["default_spec"]
            )
        )
        assert result["count"] == len(self.entities)

    def check_no_reading(self, where: str) -> None:
        """No text shows a word for a missing reading as if it was a reading."""
        for task in coordinator(self.hass).store.get_tasks().values():
            for text in (task["name"], task["notes"] or ""):
                assert not NO_READING.search(text), f"{where}: {text}"

    async def check_first_reading(self, where: str) -> None:
        """The first reading gives each task its normal notes, and no task arms."""
        state = self.kind.calm(self.trigger)
        self.write(state, {})
        await self.settle()
        self.check(f"first reading after {where}")
        source = self.preset["default_spec"]["task_template"]["notes_template"]
        for task in coordinator(self.hass).store.get_tasks().values():
            assert task["notes"], f"{task['name']} has no notes after {where}"
            if "{{ state }}" in source:
                assert state in task["notes"], f"{where}: {task['notes']}"


async def _run(hass: HomeAssistant, preset: Any, *, device: bool) -> None:
    home = Home(hass, preset, device=device)
    nothing: dict[str, Any] = {}
    nones: dict[str, Any] = dict(sparse_world.none_attributes(preset))
    worlds = {"no attributes": nothing, "None attributes": nones}
    if home.kind.needs:
        worlds["needed attributes only"] = dict(home.kind.needs)

    # The preset is added while the entities are in each of these states.
    starts: list[tuple[str, str | None, dict[str, Any]]] = [
        ("no state", None, nothing),
        ("unknown", STATE_UNKNOWN, nothing),
        ("unavailable", STATE_UNAVAILABLE, nothing),
        ("restored", STATE_UNAVAILABLE, {ATTR_RESTORED: True}),
    ]
    for world, attributes in worlds.items():
        starts.append((f"calm, {world}", home.kind.calm(home.trigger), attributes))
        starts.append((f"due, {world}", home.kind.due(home.trigger), attributes))
    spec_id: str | None = None
    for where, state, attributes in starts:
        home.write(state, attributes)
        await hass.async_block_till_done()
        if spec_id is not None:
            await hass.services.async_call(
                DOMAIN, "delete_declarative_companion", {"id": spec_id}, blocking=True
            )
        spec_id = await home.add()
        home.armed = where.startswith("due") and home.decides(attributes)
        home.check(f"added while {where}")
        home.preview()
        if state in (None, STATE_UNKNOWN, STATE_UNAVAILABLE):
            home.check_no_reading(where)
            await home.check_first_reading(where)

    # Then the state changes. The last start left the preset in place.
    for world, attributes in worlds.items():
        for step in ("calm", "due", "unknown", "unavailable", "gone", "due", "calm"):
            if step in ("calm", "due"):
                state = getattr(home.kind, step)(home.trigger)
                if home.decides(attributes):
                    home.armed = step == "due"
            else:
                # No reading decides nothing: an armed task stays armed.
                state = None if step == "gone" else step
            home.write(state, attributes if step in ("calm", "due") else nothing)
            await home.settle()
            home.check(f"changed to {step}, {world}")
            home.preview()


def _first_of_each_kind() -> list[Any]:
    """1 shipped preset for each row of ``sparse_world.KINDS``."""
    first: dict[tuple[str, str], Any] = {}
    for preset in declarative_presets.CATALOG_PRESETS:
        first.setdefault(sparse_world.kind_key(preset), preset)
    return list(first.values())


@pytest.mark.parametrize(
    "preset", declarative_presets.CATALOG_PRESETS, ids=lambda preset: preset["id"]
)
async def test_a_shipped_preset_runs_on_sparse_entities(
    hass: HomeAssistant, hk: Any, preset: Any
) -> None:
    await _run(hass, preset, device=True)


@pytest.mark.parametrize(
    "preset", _first_of_each_kind(), ids=lambda preset: preset["id"]
)
async def test_a_kind_of_preset_runs_on_entities_with_no_device(
    hass: HomeAssistant, hk: Any, preset: Any
) -> None:
    await _run(hass, preset, device=False)


@pytest.mark.parametrize(("companion", "preset_id"), _companion_presets())
async def test_a_companion_preset_runs_on_sparse_entities(
    hass: HomeAssistant, hk: Any, companion: str, preset_id: str
) -> None:
    await hass.services.async_call(
        DOMAIN,
        "register_presets",
        COMPANIONS[companion],
        blocking=True,
        return_response=True,
    )
    merged = {p["id"]: p for p in companions.async_merged_presets(hass)}
    await _run(hass, merged[preset_id], device=True)


def test_each_companion_stub_with_presets_is_read() -> None:
    assert "pawsistant" in COMPANIONS


def test_every_shape_is_in_the_sparse_companion() -> None:
    rows = sparse_world.SPARSE_COMPANION["rows"]
    used = {duty["shape"] for row in rows for duty in row["duties"]}
    assert used == set(declarative_presets.SHAPES)


def test_a_preset_of_a_new_kind_fails_with_the_row_to_add() -> None:
    preset = {"id": "new_one", "default_spec": {"selection": {"domain": "lock"}}}
    with pytest.raises(
        sparse_world.NoSparseEntityError,
        match=r"new_one has no sparse entity\. Add a row for \('new_one', 'lock'\)",
    ):
        sparse_world.kind_of(preset)


def test_every_row_of_the_table_is_in_use() -> None:
    used = {sparse_world.kind_key(p) for p in declarative_presets.CATALOG_PRESETS}
    assert used == set(sparse_world.KINDS)
