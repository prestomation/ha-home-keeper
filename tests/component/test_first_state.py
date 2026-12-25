"""A companion task that is made while its entity has no reading gets its texts later.

An entity with no state, or one that is ``unknown`` or ``unavailable``, has no reading.
The first reading starts 1 reconcile pass. No later state does.
"""

from __future__ import annotations

import asyncio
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


async def _add(
    hass: HomeAssistant, trigger: dict[str, Any] | None = None, **task_template: str
) -> str:
    response = await hass.services.async_call(
        DOMAIN,
        "add_declarative_companion",
        {
            "name": "Filters",
            "selection": {"target_integration": "demo", "domain": "sensor"},
            "trigger": trigger or {"mode": "threshold", "comparison": "<", "value": 10},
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


MISSING = pytest.mark.parametrize("missing", ["unknown", "unavailable"])


@MISSING
async def test_a_task_made_with_no_reading_waits_for_the_first(
    hass: HomeAssistant, hk: Any, entity_id: str, missing: str
) -> None:
    hass.states.async_set(entity_id, missing)
    await _add(hass, name_template="Filter at {{ state }}", notes_template=NOTES)
    assert (_task(hass)["name"], _task(hass)["notes"]) == ("Filter", "")
    with _count_passes(hass) as passes, _count_saves(hass) as saves:
        hass.states.async_set(entity_id, "80")
        await _wait(hass)
    assert (_task(hass)["name"], _task(hass)["notes"]) == ("Filter at 80", "Filter: 80")
    assert (passes.call_count, saves.call_count) == (1, 1)


@MISSING
async def test_a_normal_text_stays_when_the_entity_goes_away(
    hass: HomeAssistant, hk: Any, entity_id: str, missing: str
) -> None:
    hass.states.async_set(entity_id, "80")
    await _add(hass, name_template="Filter at {{ state }}", notes_template=NOTES)
    sync = coordinator(hass).declarative_sync
    hass.states.async_set(entity_id, missing)
    with _count_saves(hass) as saves:
        # A registry event for another entity starts such a pass.
        await sync._async_reconcile_and_maybe_reload()
        await _wait(hass)
        with _count_passes(hass) as passes:
            hass.states.async_set(entity_id, "79")
            await _wait(hass)
    assert (_task(hass)["name"], _task(hass)["notes"]) == ("Filter at 80", "Filter: 80")
    assert (passes.call_count, saves.call_count) == (0, 0)


@MISSING
async def test_a_word_that_an_older_version_stored_is_replaced(
    hass: HomeAssistant, hk: Any, entity_id: str, missing: str
) -> None:
    await _add(hass, notes_template=NOTES)
    _task(hass)["notes"] = f"Filter: {missing}"
    await coordinator(hass).store._save()
    assert await hass.config_entries.async_reload(hk.entry_id)
    hass.states.async_set(entity_id, missing)
    await _wait(hass)
    hass.states.async_set(entity_id, "80")
    await _wait(hass)
    assert _task(hass)["notes"] == "Filter: 80"


async def test_an_edit_with_no_reading_shows_after_the_next_reading(
    hass: HomeAssistant, hk: Any, entity_id: str
) -> None:
    hass.states.async_set(entity_id, "80")
    spec_id = await _add(hass, notes_template=NOTES)
    hass.states.async_set(entity_id, "unavailable")
    # The name needs no reading, so it changes at once.
    await hass.services.async_call(
        DOMAIN,
        "update_declarative_companion",
        {
            "id": spec_id,
            "task_template": {
                "name_template": "New name",
                "notes_template": "Now {{ state }}",
            },
        },
        blocking=True,
        return_response=True,
    )
    await _wait(hass)
    assert (_task(hass)["name"], _task(hass)["notes"]) == ("New name", "Filter: 80")
    hass.states.async_set(entity_id, "79")
    await _wait(hass)
    assert _task(hass)["notes"] == "Now 79"


async def test_a_text_that_has_all_its_attributes_is_there_at_once(
    hass: HomeAssistant, hk: Any, entity_id: str
) -> None:
    hass.states.async_set(entity_id, "unknown", {"tip": "Rinse it"})
    await _add(hass, notes_template="{{ attributes.get('tip') }}")
    assert _task(hass)["notes"] == "Rinse it"


@pytest.mark.parametrize("domain", ["button", "event", "scene"])
async def test_an_entity_that_nobody_used_yet_says_so(
    hass: HomeAssistant, hk: Any, domain: str
) -> None:
    # The state is the time of the last use. ``unknown`` can last for years here.
    entity_id = (
        er.async_get(hass)
        .async_get_or_create(domain, "demo", "x", original_name="Reset")
        .entity_id
    )
    hass.states.async_set(entity_id, "unknown")
    await hass.services.async_call(
        DOMAIN,
        "add_declarative_companion",
        {
            "name": "Resets",
            "selection": {"target_integration": "demo", "domain": domain},
            "trigger": {"mode": "state", "state": "x"},
            "task_template": {
                "name_template": "Reset",
                "notes_template": "Last used: {{ state }}",
            },
        },
        blocking=True,
        return_response=True,
    )
    await _wait(hass)
    assert _task(hass)["notes"] == "Last used: unknown"
    used = "2026-12-24T08:00:00+00:00"
    hass.states.async_set(entity_id, used)
    await _wait(hass)
    assert _task(hass)["notes"] == f"Last used: {used}"


@pytest.mark.parametrize(
    "trigger",
    [
        {"mode": "availability"},
        {"mode": "template", "template": "{{ state == 'unavailable' }}"},
    ],
    ids=lambda trigger: trigger["mode"],
)
async def test_a_task_about_an_unavailable_device_says_unavailable(
    hass: HomeAssistant, hk: Any, entity_id: str, trigger: dict[str, Any]
) -> None:
    hass.states.async_set(entity_id, "80")
    await _add(hass, trigger=trigger, notes_template=NOTES)
    # The refresh is debounced. It makes the watcher listen to the entity.
    await coordinator(hass).async_refresh()
    hass.states.async_set(entity_id, "unavailable")
    await _wait(hass)
    assert _task(hass)["next_due"] is not None
    assert _task(hass)["notes"] == "Filter: unavailable"


async def test_an_arm_with_no_reading_keeps_the_notes(
    hass: HomeAssistant, hk: Any, entity_id: str
) -> None:
    hass.states.async_set(entity_id, "80")
    trigger = {"mode": "template", "template": "{{ state | float(0) < 10 }}"}
    await _add(hass, trigger=trigger, notes_template=NOTES)
    # The refresh is debounced. It makes the watcher listen to the entity.
    await coordinator(hass).async_refresh()
    hass.states.async_set(entity_id, "unavailable")
    await _wait(hass)
    assert _task(hass)["next_due"] is not None
    assert _task(hass)["notes"] == "Filter: 80"


async def _write_each(hass: HomeAssistant, ids: list[str], **attributes: Any) -> None:
    """Write ``unknown`` in blocks, so the test makes no long event-loop step itself."""
    for start in range(0, len(ids), 50):
        for entity_id in ids[start : start + 50]:
            hass.states.async_set(entity_id, "unknown", attributes)
        await asyncio.sleep(0)


async def test_many_entities_that_stay_unknown_cost_nothing(
    hass: HomeAssistant, hk: Any
) -> None:
    registry = er.async_get(hass)
    ids: list[str] = []
    for i in range(500):
        ids.append(
            registry.async_get_or_create("sensor", "demo", f"filter_{i}").entity_id
        )
        if i % 50 == 0:
            await asyncio.sleep(0)
    await _write_each(hass, ids)
    await _add(hass, notes_template=NOTES)
    sync = coordinator(hass).declarative_sync
    with _count_passes(hass) as passes, _count_saves(hass) as saves:
        for count in range(3):
            await _write_each(hass, ids, count=count)
            await _wait(hass)
        assert (passes.call_count, saves.call_count) == (0, 0)
    with _count_saves(hass) as saves:
        await sync._async_reconcile_and_maybe_reload()
        assert saves.call_count == 0
