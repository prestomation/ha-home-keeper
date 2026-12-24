"""A companion task that is made before its entity has a state gets its texts later.

The first live state of the entity starts 1 reconcile pass. No later state does.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any
from unittest.mock import patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.home_keeper import declarative_companion_sync as sync_mod
from custom_components.home_keeper.const import DOMAIN

from .conftest import coordinator

NOTES = "{{ friendly_name }}: {{ state }}"


@pytest.fixture
def hk_store() -> dict[str, Any]:
    return {"tasks": {}, "assets": {}}


@pytest.fixture
def entity_id(hass: HomeAssistant) -> str:
    """A registered entity with no state."""
    registry = er.async_get(hass)
    return registry.async_get_or_create(
        "sensor", "demo", "filter", suggested_object_id="filter", original_name="Filter"
    ).entity_id


async def _add(hass: HomeAssistant, **task_template: str) -> str:
    response = await hass.services.async_call(
        DOMAIN,
        "add_declarative_companion",
        {
            "name": "Filters",
            "selection": {"target_integration": "demo", "domain": "sensor"},
            "trigger": {"mode": "threshold", "comparison": "<", "value": 10},
            "task_template": {"name_template": "Filter", **task_template},
        },
        blocking=True,
        return_response=True,
    )
    # The registry event of the entity has a trailing pass. Let it run first.
    await _wait(hass)
    assert response is not None
    return str(response["companion"]["id"])


def _task(hass: HomeAssistant) -> dict[str, Any]:
    (task,) = coordinator(hass).store.get_tasks().values()
    return task


async def _wait(hass: HomeAssistant) -> None:
    """Let the pass of a first state run."""
    await hass.async_block_till_done()
    async_fire_time_changed(
        hass,
        dt_util.utcnow() + timedelta(seconds=sync_mod.RECONCILE_DEBOUNCE_SECONDS + 1),
    )
    await hass.async_block_till_done()


def _count_passes(hass: HomeAssistant) -> Any:
    sync = coordinator(hass).declarative_sync
    return patch.object(sync, "_reconcile_all", wraps=sync._reconcile_all)


def _count_saves(hass: HomeAssistant) -> Any:
    store = coordinator(hass).store
    return patch.object(store, "_save", wraps=store._save)


async def test_the_first_state_gives_the_texts_and_later_states_start_no_pass(
    hass: HomeAssistant, hk: Any, entity_id: str
) -> None:
    await _add(hass, name_template="Filter at {{ state }}", notes_template=NOTES)
    assert (_task(hass)["name"], _task(hass)["notes"]) == ("Filter", "")
    with _count_passes(hass) as passes, _count_saves(hass) as saves:
        hass.states.async_set(entity_id, "80")
        await hass.async_block_till_done()
        hass.states.async_set(entity_id, "79")
        await _wait(hass)
        assert _task(hass)["name"] == "Filter at 79"
        assert _task(hass)["notes"] == "Filter: 79"
        assert (passes.call_count, saves.call_count) == (1, 1)
        for state in ("78", "unavailable", "77"):
            hass.states.async_set(entity_id, state)
            await _wait(hass)
        hass.states.async_remove(entity_id)
        await _wait(hass)
        hass.states.async_set(entity_id, "76")
        await _wait(hass)
        assert (passes.call_count, saves.call_count) == (1, 1)


async def test_a_pass_that_changes_no_text_writes_nothing(
    hass: HomeAssistant, hk: Any, entity_id: str
) -> None:
    version = "Version: {{ attributes.get('latest_version') or 'unknown' }}"
    await _add(hass, notes_template=version)
    hass.states.async_set(entity_id, "80")
    await _wait(hass)
    assert _task(hass)["notes"] == "Version: unknown"
    with _count_saves(hass) as saves:
        await coordinator(hass).declarative_sync._async_reconcile_and_maybe_reload()
        await _wait(hass)
    assert saves.call_count == 0


async def test_a_restored_state_is_not_the_first_state(
    hass: HomeAssistant, hk: Any, entity_id: str
) -> None:
    await _add(hass, notes_template=NOTES)
    with _count_passes(hass) as passes:
        hass.states.async_set(entity_id, "unavailable", {"restored": True})
        await _wait(hass)
        assert passes.call_count == 0
        assert _task(hass)["notes"] == ""
        hass.states.async_set(entity_id, "80")
        await _wait(hass)
    assert _task(hass)["notes"] == "Filter: 80"


async def test_a_state_that_arrives_during_the_pass_is_not_lost(
    hass: HomeAssistant, hk: Any, entity_id: str
) -> None:
    store = coordinator(hass).store
    reconcile = store.reconcile_declarative_companion_tasks

    async def slow(*args: Any, **kwargs: Any) -> Any:
        result = await reconcile(*args, **kwargs)
        hass.states.async_set(entity_id, "80")
        return result

    with patch.object(store, "reconcile_declarative_companion_tasks", slow):
        await _add(hass, notes_template=NOTES)
    await _wait(hass)
    assert _task(hass)["notes"] == "Filter: 80"


async def test_the_wait_survives_a_reload_and_an_old_none_is_replaced(
    hass: HomeAssistant, hk: Any, entity_id: str
) -> None:
    await _add(hass, notes_template=NOTES)
    # The text that a version before 0.40.0b9 stored.
    _task(hass)["notes"] = "Filter: None"
    await coordinator(hass).store._save()
    assert await hass.config_entries.async_reload(hk.entry_id)
    await hass.async_block_till_done()
    assert _task(hass)["notes"] == "Filter: None"
    hass.states.async_set(entity_id, "80")
    await _wait(hass)
    assert _task(hass)["notes"] == "Filter: 80"


async def test_an_unload_cancels_the_wait(
    hass: HomeAssistant, hk: Any, entity_id: str
) -> None:
    await _add(hass, notes_template=NOTES)
    with _count_passes(hass) as passes:
        hass.states.async_set(entity_id, "80")
        await hass.async_block_till_done()
        assert await hass.config_entries.async_unload(hk.entry_id)
        await _wait(hass)
    assert passes.call_count == 0


async def test_the_notes_of_a_user_stay(
    hass: HomeAssistant, hk: Any, entity_id: str
) -> None:
    # A companion with no notes template leaves the notes to the user.
    await _add(hass, name_template="Filter at {{ state }}")
    await hass.services.async_call(
        DOMAIN,
        "update_task",
        {"task_id": _task(hass)["id"], "notes": "Filter: None"},
        blocking=True,
    )
    hass.states.async_set(entity_id, "80")
    await _wait(hass)
    assert _task(hass)["name"] == "Filter at 80"
    assert _task(hass)["notes"] == "Filter: None"


async def test_a_text_that_reads_no_state_is_there_at_once(
    hass: HomeAssistant, hk: Any, entity_id: str
) -> None:
    await _add(hass, notes_template="Buy a filter for {{ friendly_name }}")
    assert _task(hass)["notes"] == "Buy a filter for Filter"
    with _count_passes(hass) as passes:
        hass.states.async_set(entity_id, "80")
        await _wait(hass)
    assert passes.call_count == 0


async def test_the_preview_shows_no_none(
    hass: HomeAssistant, hk: Any, entity_id: str
) -> None:
    spec_id = await _add(hass, notes_template=NOTES)
    coord = coordinator(hass)
    spec = coord.store.get_declarative_companion(spec_id)
    (row,) = coord.declarative_sync.preview(spec)["matched"]
    assert (row["rendered_name"], row["rendered_notes"]) == ("Filter", "")


async def test_a_burst_of_first_states_starts_1_pass(
    hass: HomeAssistant, hk: Any
) -> None:
    # The ``loop_steps`` fixture also holds this pass to its budget.
    registry = er.async_get(hass)
    ids = [
        registry.async_get_or_create("sensor", "demo", f"filter_{i}").entity_id
        for i in range(100)
    ]
    await _add(hass, notes_template=NOTES)
    with _count_passes(hass) as passes, _count_saves(hass) as saves:
        for entity_id in ids:
            hass.states.async_set(entity_id, "80")
        await _wait(hass)
        assert (passes.call_count, saves.call_count) == (1, 1)
    notes = [task["notes"] for task in coordinator(hass).store.get_tasks().values()]
    assert len(notes) == 100
    assert all(text.endswith(": 80") for text in notes)
