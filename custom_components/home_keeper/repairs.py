"""The repair flow for a synced to-do list whose tasks are all gone.

Home Keeper cannot tell a person who completed all of them from a list that lost its
items, so the repair issue asks. ``todo_questions.py`` makes the issue, and the sync
does what the answer says. Home Assistant shows repair issues to admins only.
"""

from __future__ import annotations

from typing import Any

from homeassistant.components.repairs import RepairsFlow
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir

from .const import DOMAIN
from .coordinator import HomeKeeperCoordinator
from .todo_sync_driver import TodoSyncDriver


class TasksGoneFlow(RepairsFlow):
    """Ask whether the tasks that are gone from a list are completed."""

    def __init__(self, entity_id: str) -> None:
        self._entity_id = entity_id
        # The tasks that the user sees. More tasks can go while this is on the screen.
        self._asked: dict[str, frozenset[str]] = {}

    def _syncs(self) -> list[TodoSyncDriver]:
        entries = self.hass.config_entries.async_loaded_entries(DOMAIN)
        coordinators: list[HomeKeeperCoordinator] = [x.runtime_data for x in entries]
        syncs = [s for x in coordinators for s in (x.todo_list_sync, x.shopping_sync)]
        return [sync for sync in syncs if sync is not None]

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> Any:
        """Show the 2 answers."""
        for sync in self._syncs():
            self._asked[type(sync).__name__] = sync.async_asked(self._entity_id)
        issue = ir.async_get(self.hass).async_get_issue(DOMAIN, self.issue_id)
        return self.async_show_menu(
            step_id="init",
            menu_options=["complete", "put_back"],
            description_placeholders=issue.translation_placeholders if issue else None,
        )

    async def async_step_complete(
        self, user_input: dict[str, Any] | None = None
    ) -> Any:
        """The user completed them."""
        return await self._answer(completed=True)

    async def async_step_put_back(
        self, user_input: dict[str, Any] | None = None
    ) -> Any:
        """The user did not, so the tasks go on the list again."""
        return await self._answer(completed=False)

    async def _answer(self, *, completed: bool) -> Any:
        for sync in self._syncs():
            keys = self._asked.get(type(sync).__name__, frozenset())
            await sync.async_answer(keys, completed=completed)
        return self.async_create_entry(data={})


async def async_create_fix_flow(
    hass: HomeAssistant,
    issue_id: str,
    data: dict[str, str | int | float | None] | None,
) -> RepairsFlow:
    """Make the flow for an issue of Home Keeper."""
    return TasksGoneFlow(str((data or {}).get("entity_id") or ""))
