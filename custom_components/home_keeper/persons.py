"""The Home Assistant persons that a task can name (#561).

:mod:`assignment` holds the rules and imports no Home Assistant code. This module
answers the 3 questions that need Home Assistant: which person a user is, which persons
are gone, and which person got a new entity id.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import TYPE_CHECKING

from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers import entity_registry as er

from . import options

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry

    from .coordinator import HomeKeeperCoordinator

_PERSON_DOMAIN = "person"


def person_of_user(hass: HomeAssistant, user_id: str | None) -> str | None:
    """The entity id of the person that *user_id* belongs to, or ``None``.

    Home Assistant lets 1 user belong to at most 1 person.
    """
    if user_id is None:
        return None
    for state in hass.states.async_all(_PERSON_DOMAIN):
        if state.attributes.get("user_id") == user_id:
            return state.entity_id
    return None


def gone(hass: HomeAssistant, entity_ids: Iterable[str]) -> set[str]:
    """The ids in *entity_ids* that no person has.

    The entity registry decides, not the state. Home Assistant loads the registry
    before it sets up an integration, and a person that is disabled or not loaded yet
    keeps its registry entry. Home Assistant deletes the entry only when a user
    deletes the person. So a slow start never removes a person from a task.
    """
    return {
        entity_id
        for entity_id in entity_ids
        if er.async_get(hass).async_get(entity_id) is None
        and hass.states.get(entity_id) is None
    }


@callback
def async_follow_renames(
    hass: HomeAssistant, entry: ConfigEntry, coordinator: HomeKeeperCoordinator
) -> None:
    """Follow a person who gets a new entity id, until the entry unloads.

    A rename leaves no entry at the old id, so without this the person looks gone and
    a profile for the person selects nothing. The follow-up writes the tasks and the
    profiles and never the registry, so it cannot start itself.
    """

    async def _follow(old: str, new: str) -> None:
        if await options.async_rename_person(hass, entry, old, new):
            await coordinator.async_request_refresh()

    @callback
    def _on_registry_update(event: Event[er.EventEntityRegistryUpdatedData]) -> None:
        old = str(event.data.get("old_entity_id") or "")
        if old.startswith(f"{_PERSON_DOMAIN}."):
            hass.async_create_task(_follow(old, event.data["entity_id"]))

    entry.async_on_unload(
        hass.bus.async_listen(er.EVENT_ENTITY_REGISTRY_UPDATED, _on_registry_update)
    )
