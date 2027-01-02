"""An update of the coordinator does each walk over the tasks 1 time.

The first ``add_task`` after a start runs the whole update in the step of the call. Home
Assistant reads some properties 2 or 3 times for 1 state write, and 3 spend sensors read
the same history. With 5000 tasks, those repeats were more than 1 third of the time that
the loop was blocked. This test counts the walks, so the speed of the machine has no
effect.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import ExitStack
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from homeassistant.core import HomeAssistant

from custom_components.home_keeper import cost_summary, entity, notifier
from custom_components.home_keeper.calendar import HomeKeeperCalendarEntity
from custom_components.home_keeper.todo import HomeKeeperTodoListEntity

from .conftest import coordinator


@pytest.fixture
def walks() -> Iterator[dict[str, MagicMock]]:
    """Count each walk over all the tasks, and let it run."""
    targets = {
        "companions": (entity, "companion_tasks_by_device"),
        "filter": (notifier, "effective_filter_tasks"),
        "spend": (cost_summary, "spend_records"),
        "event": (HomeKeeperCalendarEntity, "_soonest_event"),
        "items": (HomeKeeperTodoListEntity, "_items"),
    }
    with ExitStack() as stack:
        yield {
            name: stack.enter_context(
                patch.object(
                    owner, attr, autospec=True, side_effect=getattr(owner, attr)
                )
            )
            for name, (owner, attr) in targets.items()
        }


@pytest.fixture
def hk_options() -> dict[str, Any]:
    """2 profiles, so 3 count sensors read the tasks."""
    return {
        "profiles": [
            {"id": key, "name": key, "filter": {"status": "all"}} for key in ("a", "b")
        ]
    }


async def test_an_update_walks_over_the_tasks_once_for_each_value(
    hass: HomeAssistant, hk, walks
) -> None:
    coord = coordinator(hass)
    device_id = coord.store.list_assets()[0]["device_id"]
    for task in coord.store.list_tasks()[:2]:
        task["device_id"] = device_id
    await coord.async_refresh_entities()
    for mock in walks.values():
        mock.reset_mock()

    coord.async_update_listeners()
    counts = {name: mock.call_count for name, mock in walks.items()}
    assert counts == dict.fromkeys(walks, 1)


async def test_the_next_update_shows_a_changed_task(hass: HomeAssistant, hk) -> None:
    """Nothing stays from the update before, and a read between updates is live."""
    coord = coordinator(hass)
    await coord.async_refresh()
    before = int(hass.states.get("todo.home_keeper_tasks").state)
    spend = "sensor.home_keeper_maintenance_spend_all_time"
    assert float(hass.states.get(spend).state) == 0

    task = await coord.store.add_task({"name": "New", "interval": 1, "unit": "weeks"})
    entity = hass.data["todo"].get_entity("todo.home_keeper_tasks")
    assert task["id"] in {item.uid for item in entity.todo_items}
    await coord.store.complete_task(task["id"], metadata={"cost": 12.5})
    await coord.async_refresh()

    assert int(hass.states.get("todo.home_keeper_tasks").state) == before + 1
    assert float(hass.states.get(spend).state) == 12.5
