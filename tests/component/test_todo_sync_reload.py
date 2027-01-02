"""A settings save that reloads the entry while a to-do list sync is at work.

The reload closes the store of the old entry, so the last save of the pass raises. That
was an error in the log. The new entry reads the list again, so the tick counts 1 time.
"""

from __future__ import annotations

from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant.common import MockConfigEntry

from custom_components.home_keeper.const import DOMAIN

from .conftest import coordinator

# The fixtures of the list and of the profile that syncs onto it.
from .test_todo_sync_burst import (
    NAME,
    FamilyList,
    family,  # noqa: F401
    hk_options,  # noqa: F401
    hk_store,  # noqa: F401
)


async def test_a_reload_during_a_pass_logs_no_error_and_keeps_the_tick(
    hass: HomeAssistant,
    family: FamilyList,  # noqa: F811
    hk: MockConfigEntry,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reply = await hass.services.async_call(
        DOMAIN,
        "add_task",
        {"name": NAME, "recurrence_type": "floating", "interval": 1, "unit": "days"},
        blocking=True,
        return_response=True,
    )
    await hass.async_block_till_done()
    task_id = str(reply["task_id"])
    old = coordinator(hass).store
    complete = old.complete_task

    async def _complete_then_save_the_settings(*args: Any, **kwargs: Any) -> Any:
        done = await complete(*args, **kwargs)
        # New spend periods need new entities, so this save reloads the entry.
        await hass.services.async_call(
            DOMAIN, "set_options", {"cost_windows": [7, 60]}, blocking=True
        )
        return done

    monkeypatch.setattr(old, "complete_task", _complete_then_save_the_settings)
    family.tick(family.open_uids()[0])
    await hass.async_block_till_done()

    assert coordinator(hass).store is not old
    task = coordinator(hass).store.get_tasks()[task_id]
    assert len(task["completions"]) == 1
