"""Shared bases and registry helpers for Home Keeper's device-page entities.

Two families live on a device page, and each has a base here:

* :class:`HomeKeeperTaskEntity` — per-task (mark-done button, next-due sensor,
  overdue binary sensor). Each lives on a device page, so when several tasks are
  attached to the same existing device their entity names would otherwise collide
  ("Mark done", "Mark done", …). This base prefixes the translated name with a
  short task label in that case (see :func:`task_entities.entity_name_prefix`: the
  companion name for a declarative companion task, else the task name without the
  device name), and leaves it bare for a self-owned task device, which is already
  named after the task.
* :class:`HomeKeeperPartEntity` — per-part on a virtual appliance (spare-stock
  number, low-stock binary sensor). Part names are free-form, so the translated
  name carries the part name as a placeholder rather than localizing it.

The name placeholder is fixed at construction via the supported
``_attr_translation_placeholders`` attribute. Home Assistant caches an entity's
computed ``name``, so a rename takes effect when :class:`DynamicEntities` makes the
entity again (its signature holds :func:`task_entities.entity_set_key`).

:func:`prune_registry_entries` is the other half of the platforms' shared shape: every
one of them drops the registry entries whose source (task, part, metadata entry) is
gone before adding the live ones.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Hashable, Sequence
from dataclasses import dataclass
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_platform
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import AddEntitiesCallback, EntityPlatform
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import assets as asset_model
from .const import DOMAIN, OPTION_TASK_DEVICE_ENTITIES, SIGNAL_PART_STOCK_CHANGED
from .coordinator import HomeKeeperCoordinator
from .task_entities import (
    companion_tasks_by_device,
    entity_name_prefix,
    entity_set_key,
    task_entity_unique_id,
)


def task_name_prefix(
    coordinator: HomeKeeperCoordinator,
    task: dict[str, Any],
    device: dr.DeviceEntry | None,
) -> str:
    """The ``task_name`` placeholder of a per-task entity on *device*.

    Empty on a self-owned task device, which is named after the task already.
    """
    if device is None:
        return ""
    companions = coordinator.memo.once(
        "companion_tasks",
        lambda: companion_tasks_by_device(coordinator.data.values()),
    )
    label = entity_name_prefix(
        task,
        device.name_by_user or device.name,
        companions.get(task.get("device_id"), ()),
    )
    return f"{label}: " if label else ""


def task_entity_signature(coordinator: HomeKeeperCoordinator, task_id: str) -> Hashable:
    """What a per-task entity fixes when it is made.

    The tracker makes the entity again when this changes. Home Assistant caches
    the name, so a rename, a move to another device or a new name prefix needs a
    new entity.
    """
    task = coordinator.data.get(task_id, {})
    _info, device = coordinator.device_link_for_task(task)
    return (
        entity_set_key(task),
        device.id if device is not None else None,
        task_name_prefix(coordinator, task, device),
    )


class HomeKeeperTaskEntity(CoordinatorEntity[HomeKeeperCoordinator]):
    """A per-task entity whose translated name disambiguates by task name."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: HomeKeeperCoordinator, task_id: str) -> None:
        super().__init__(coordinator)
        self._task_id = task_id
        task = coordinator.data.get(task_id, {})
        # Set here rather than in each platform so the three per-task entities can't
        # drift apart on which device they land on. Exactly one of these is non-None:
        # a self-owned device we describe, or an existing device we link to without
        # claiming it. See coordinator.device_link_for_task.
        self._attr_device_info, self.device_entry = coordinator.device_link_for_task(
            task
        )
        prefix = task_name_prefix(coordinator, task, self.device_entry)
        self._attr_translation_placeholders = {"task_name": prefix}
        # Home Assistant reads this only when it registers the entity the first time.
        # With the option off, a new task's entities start disabled (#496). The
        # coordinator switches the entities that exist when the option changes.
        self._attr_entity_registry_enabled_default = bool(
            coordinator.applied_options.get(OPTION_TASK_DEVICE_ENTITIES, True)
        )

    @property
    def _task(self) -> dict[str, Any]:
        return self.coordinator.data.get(self._task_id, {})


class HomeKeeperPartEntity(CoordinatorEntity[HomeKeeperCoordinator]):
    """An entity for one wear part of a virtual appliance, on the appliance's page.

    Subclasses differ only in their unique-id shape (passed in, since it is also
    what ``async_setup_entry`` prunes against) and in what they read off the part.
    """

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: HomeKeeperCoordinator,
        asset_id: str,
        part: dict[str, Any],
        device: dr.DeviceEntry,
        *,
        unique_id: str,
    ) -> None:
        super().__init__(coordinator)
        self._asset_id = asset_id
        self._part_id = part["id"]
        # Part names are free-form, so the translated name carries the name as a
        # placeholder ("Anode rod spares") rather than localizing the part itself.
        self._attr_translation_placeholders = {"part": part.get("name") or ""}
        self._attr_unique_id = unique_id
        # Linked, not owned: the appliance device belongs to whoever created it.
        self.device_entry = device

    async def async_added_to_hass(self) -> None:
        """Also write the state when the coordinator says a stock changed."""
        await super().async_added_to_hass()
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass, SIGNAL_PART_STOCK_CHANGED, self.async_write_ha_state
            )
        )

    def _part(self) -> dict[str, Any] | None:
        """The part's stored record, or None once it (or its appliance) is gone."""
        asset = self.coordinator.store.get_asset(self._asset_id) or {}
        return asset_model.find_part(asset, self._part_id)


def prune_registry_entries(
    hass: HomeAssistant,
    entry: ConfigEntry,
    domain: str,
    keep: Callable[[str], bool | None],
) -> None:
    """Remove this entry's *domain* registry entries whose source no longer exists.

    Every platform does this before adding its live entities: a task deleted or
    detached, a part removed, a metadata entry un-tracked all leave an orphan behind
    otherwise. *keep* classifies one unique id — ``True`` to keep it, ``False`` to
    remove it, and ``None`` when the id belongs to no family this platform owns, which
    must be left strictly alone (several platforms share a config entry, and a domain
    can carry more than one unique-id shape).
    """
    reg = er.async_get(hass)
    for entity_entry in reg.entities.get_entries_for_config_entry_id(entry.entry_id):
        if entity_entry.domain != domain:
            continue
        if keep(entity_entry.unique_id or "") is False:
            reg.async_remove(entity_entry.entity_id)


@dataclass(frozen=True)
class EntityFamily:
    """1 kind of per-task, per-part or per-asset entity on a platform.

    *owns* says if a unique id is of this family, so the tracker never touches the
    entities of another family. *desired* gives each unique id that must exist now,
    with its signature: what the entity fixes when it is made. *build* makes the
    entity for 1 unique id.
    """

    owns: Callable[[str], bool]
    desired: Callable[[], dict[str, Hashable]]
    build: Callable[[str], Entity]


class DynamicEntities:
    """Keeps the entities of some families equal to the data, with no entry reload.

    Made by :func:`async_track_dynamic_entities`. On each coordinator update it adds
    the entities that the data now asks for, removes the ones whose task, part or
    appliance is gone (also from the entity registry), and makes an entity again when
    its signature changed (the registry entry, and so the ``entity_id``, stays).

    Passes run 1 at a time and read the data when they start, so a burst of updates
    ends on the latest data. The coordinator keeps the task of each pass, so a
    service handler can wait until the entities are in place
    (``HomeKeeperCoordinator.async_settle_entities``).
    """

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        coordinator: HomeKeeperCoordinator,
        domain: str,
        families: Sequence[EntityFamily],
    ) -> None:
        self._hass = hass
        self._entry = entry
        self._coordinator = coordinator
        self._domain = domain
        self._families = tuple(families)
        self._live: dict[str, tuple[Hashable, Entity]] = {}
        self._lock = asyncio.Lock()
        self._platform: EntityPlatform | None = None

    def _desired(self) -> dict[str, tuple[EntityFamily, Hashable]]:
        out: dict[str, tuple[EntityFamily, Hashable]] = {}
        for family in self._families:
            for uid, signature in family.desired().items():
                out[uid] = (family, signature)
        return out

    def _owned(self, uid: str) -> bool:
        return any(family.owns(uid) for family in self._families)

    def initial(self) -> list[Entity]:
        """Prune the registry and make the entities that the data asks for now."""
        desired = self._desired()

        def keep(uid: str) -> bool | None:
            return (uid in desired) if self._owned(uid) else None

        prune_registry_entries(self._hass, self._entry, self._domain, keep)
        entities: list[Entity] = []
        for uid, (family, signature) in desired.items():
            entity = family.build(uid)
            self._live[uid] = (signature, entity)
            entities.append(entity)
        self._platform = entity_platform.async_get_current_platform()
        return entities

    @callback
    def async_schedule(self) -> None:
        """Start a pass for the data of this coordinator update."""
        self._coordinator.track_entity_pass(
            self._hass.async_create_task(
                self._async_pass(), f"home_keeper {self._domain} entities"
            )
        )

    async def _async_pass(self) -> None:
        """Bring the entities in line with the data.

        A removed entity can leave Home Keeper on a device with no entity of its
        own. So a pass that removed one runs the device prune that setup runs. Each
        platform has its own pass, and the last one to remove an entity of a device
        finds it empty.
        """
        async with self._lock:
            desired = self._desired()
            gone = [uid for uid in self._live if uid not in desired]
            stale = [
                uid
                for uid, (signature, _entity) in self._live.items()
                if uid in desired and desired[uid][1] != signature
            ]
            new = [uid for uid in desired if uid not in self._live]
            if not (gone or stale or new):
                return
            # Build first, from the data that was just read: the removals below
            # await, and the data can change in between. A build that raises
            # leaves every entity as it was.
            built = {uid: desired[uid][0].build(uid) for uid in stale + new}
            registry = er.async_get(self._hass)
            for uid in gone + stale:
                _signature, entity = self._live.pop(uid)
                entity_id = entity.entity_id
                if entity.hass is not None:
                    await entity.async_remove(force_remove=True)
                if uid in gone and entity_id and registry.async_get(entity_id):
                    registry.async_remove(entity_id)
            to_add: list[Entity] = []
            for uid, entity in built.items():
                self._live[uid] = (desired[uid][1], entity)
                to_add.append(entity)
            if to_add and self._platform is not None:
                await self._platform.async_add_entities(to_add)
            if gone:
                # Imported here: ``devices`` reaches most of Home Assistant, and the
                # platform unit tests load this module over a small stub tree.
                from . import devices

                await devices.async_prune_orphaned_devices(self._hass, self._entry)


def async_track_dynamic_entities(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
    domain: str,
    families: Sequence[EntityFamily],
    *,
    static: Sequence[Entity] = (),
) -> None:
    """Add a platform's entities, and keep its per-task and per-asset ones current.

    This is the only way a platform adds entities that belong to a task, a part or
    an appliance. A change to the data then adds, removes or makes such an entity
    again with no config entry reload, so the other entities never go unavailable.
    *static* entities (the counts, the calendar) are added as they are.
    ``tests/unit/test_architecture.py`` fails a platform that adds those entities by
    hand.
    """
    coordinator: HomeKeeperCoordinator = entry.runtime_data
    tracker = DynamicEntities(hass, entry, coordinator, domain, families)
    entities = tracker.initial()
    entry.async_on_unload(coordinator.async_add_listener(tracker.async_schedule))
    async_add_entities([*entities, *static])


def task_entity_family(
    coordinator: HomeKeeperCoordinator,
    kind: str,
    build: Callable[[HomeKeeperCoordinator, str], Entity],
    *,
    wants: Callable[[dict[str, Any]], bool] = lambda _task: True,
) -> EntityFamily:
    """The *kind* entities of the device-attached tasks that *wants* accepts."""
    prefix = f"{DOMAIN}_"
    suffix = f"_{kind}"

    def owns(uid: str) -> bool:
        return uid.startswith(prefix) and uid.endswith(suffix)

    def desired() -> dict[str, Hashable]:
        return {
            task_entity_unique_id(task_id, kind): task_entity_signature(
                coordinator, task_id
            )
            for task_id in coordinator.device_attached_task_ids()
            if wants(coordinator.data[task_id])
        }

    return EntityFamily(
        owns=owns,
        desired=desired,
        build=lambda uid: build(coordinator, uid[len(prefix) : -len(suffix)]),
    )


def part_entity_family(
    coordinator: HomeKeeperCoordinator,
    predicate: Callable[[dict[str, Any]], bool],
    unique_id: Callable[[str, str], str],
    owns: Callable[[str], bool],
    build: Callable[
        [HomeKeeperCoordinator, str, dict[str, Any], dr.DeviceEntry], Entity
    ],
) -> EntityFamily:
    """The entities of the parts that *predicate* accepts, on virtual appliances.

    *unique_id* gives the unique id of an ``(asset id, part id)`` pair. The part
    name is fixed at construction, so a rename makes the entity again.
    """

    def rows() -> dict[str, tuple[dict[str, Any], dict[str, Any], dr.DeviceEntry]]:
        return {
            unique_id(asset["id"], part["id"]): (asset, part, device)
            for asset, part, device in coordinator.virtual_asset_parts(predicate)
        }

    def desired() -> dict[str, Hashable]:
        return {
            uid: (device.id, part.get("name") or "")
            for uid, (_asset, part, device) in rows().items()
        }

    def make(uid: str) -> Entity:
        asset, part, device = rows()[uid]
        return build(coordinator, asset["id"], part, device)

    return EntityFamily(owns=owns, desired=desired, build=make)
