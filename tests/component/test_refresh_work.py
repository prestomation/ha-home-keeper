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
from unittest.mock import MagicMock, patch

import pytest
from homeassistant.core import HomeAssistant

from custom_components.home_keeper import cost_summary
from custom_components.home_keeper.calendar import HomeKeeperCalendarEntity
from custom_components.home_keeper.todo import HomeKeeperTodoListEntity

from .conftest import coordinator


@pytest.fixture
def walks() -> Iterator[dict[str, MagicMock]]:
    """Count each walk over all the tasks, and let it run."""
    targets = {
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


async def test_an_update_walks_over_the_tasks_once_for_each_value(
    hass: HomeAssistant, hk, walks
) -> None:
    await coordinator(hass).async_refresh()
    await hass.async_block_till_done()
    assert {name: mock.call_count for name, mock in walks.items()} == {
        "spend": 1,
        "event": 1,
        "items": 1,
    }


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
