"""DataUpdateCoordinator for Home Keeper.

Reads tasks from the local :class:`HomeKeeperStore` (no network). A periodic
refresh keeps time-based state (overdue / due-soon) current even when no
mutations occur; every mutation also triggers an immediate refresh.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.core import HomeAssistant

try:
    from homeassistant.helpers.device_registry import DeviceInfo
except ImportError:  # pragma: no cover - older HA fallback
    from homeassistant.helpers.entity import DeviceInfo  # type: ignore[no-redef]
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util

from . import (
    assets,
    companions,
    notifications,
    notifier,
    recurrence,
    transitions,
)
from .const import (
    ASSET_KIND_VIRTUAL,
    DOMAIN,
    EVENT_TASK_OVERDUE_RESOLVED,
    OPTION_NOTIFICATIONS,
    OPTION_ONE_OFF_RETENTION_DAYS,
    OPTION_TASK_DEVICE_ENTITIES,
    SIGNAL_PART_STOCK_CHANGED,
)
from .device_compat import resolve_device
from .options import (
    APPLY_DUE_TIME,
    APPLY_NOTIFICATIONS,
    APPLY_PROBLEM_SYNC,
    APPLY_SHOPPING,
    APPLY_TASK_ENTITIES,
    APPLY_TODO_LISTS,
    apply_steps,
    current_options,
    due_time_of,
    reload_needed,
    take_retention_grace,
)
from .reconcile import buy_source
from .store import HomeKeeperStore
from .task_entities import (
    owns_entities,
    switched_disabled_by,
    task_entity_unique_ids,
)

if TYPE_CHECKING:
    from .problem_sync import ProblemSensorSync
    from .sensor_watcher import SensorTaskWatcher
    from .shopping_sync import ShoppingListSync
    from .todo_list_sync import TodoListSync

_LOGGER = logging.getLogger(__name__)

SCAN_INTERVAL = timedelta(minutes=5)

# hass.data namespace holding the transition edge-state map per config entry, so it
# survives a config-entry *reload* (an options change) even though the
# coordinator object is recreated. A genuine HA *restart* starts with an empty
# hass.data, which is how we still baseline silently on restart (no overdue storm).
_EDGE_STATE_STORE = f"{DOMAIN}_edge_state"
_UNKNOWN_DEVICE_STORE = f"{DOMAIN}_unknown_device_warned"


def _unknown_device_store(hass: HomeAssistant) -> set[tuple[str, str]]:
    """``(task id, device id)`` pairs already reported as an unknown device.

    It belongs to ``hass``, not to a coordinator: each per-task entity asks for its
    device link, and a reload makes a new coordinator, so a per-coordinator set would
    warn again for each reload. A stale id now warns once for each run.
    """
    return hass.data.setdefault(_UNKNOWN_DEVICE_STORE, set())


def _edge_state_store(hass: HomeAssistant) -> dict[str, transitions.StateMap]:
    """The process-lifetime edge-state map keyed by config-entry id."""
    return hass.data.setdefault(_EDGE_STATE_STORE, {})


def discard_edge_state(hass: HomeAssistant, entry_id: str) -> None:
    """Drop an entry's persisted edge state (called when the entry is removed)."""
    _edge_state_store(hass).pop(entry_id, None)


def discard_edge_state_if_disabled(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Drop the edge state when an unload is for a disabled entry (B18-6).

    The edge state is kept across a reload, so a reload does not lose a crossing.
    A disabled entry can stay off for days. If it kept the edge state, the first
    refresh after the user enables it again sends an event and a notification for
    each crossing in that time. Home Assistant sets ``disabled_by`` before the
    unload, so the unload can tell the 2 cases apart. With no edge state, the setup
    sets a silent baseline, as at a restart.
    """
    if entry.disabled_by is not None:
        discard_edge_state(hass, entry.entry_id)
        return True
    return False


def part_entity_kinds(asset: dict[str, Any] | None, part_id: str) -> tuple[bool, bool]:
    """Which stock entities a part has: a spares ``number``, a low-stock sensor.

    A change of this pair changes the entity set, so the caller waits for the
    platforms to add or remove them (B15-5).
    """
    part = assets.find_part(asset or {}, part_id) or {}
    return assets.part_tracks_stock(part), assets.part_has_reorder(part)


def task_has_entities(task: dict[str, Any] | None) -> bool:
    """True when a task owns per-task entities (button/sensor/binary_sensor).

    Those exist only for an enabled, device-attached task. Adding or deleting a task
    that owns some waits for the platforms (``async_refresh_entities``). For one that
    owns none a plain, debounced refresh suffices. The rule is
    :func:`task_entities.owns_entities`.
    """
    return owns_entities(task)


async def async_delete_orphaned_tasks(coord: HomeKeeperCoordinator) -> list[str]:
    """Delete every orphaned managed task, then refresh once (X08-1).

    Shared by the ``delete_orphaned_tasks`` service and its websocket twin. One store
    save for the whole batch and 1 refresh, which also removes the per-task entities
    of the deleted tasks. Returns the deleted task ids.
    """
    removed = await coord.store.delete_orphaned_tasks()
    if any(task_has_entities(task) for task in removed):
        await coord.async_refresh_entities()
    elif removed:
        await coord.async_request_refresh()
    return [task["id"] for task in removed]


class HomeKeeperCoordinator(DataUpdateCoordinator[dict[str, dict[str, Any]]]):
    """Coordinator exposing the current task map to all entities."""

    def __init__(
        self, hass: HomeAssistant, entry: ConfigEntry, store: HomeKeeperStore
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name="Home Keeper",
            # No interval of the base class (B18-5). Home Assistant schedules that
            # one only while an entity listens and while the entry allows polling.
            # ``async_start_clock`` runs the refresh for time-based work instead.
            update_interval=None,
            # Pass the entry explicitly — HA deprecated inferring it from a ContextVar
            # (removal 2025.11). The base stores it as ``self.config_entry``; ``entry``
            # is a read-only alias so existing call sites don't churn.
            config_entry=entry,
        )
        self.store = store
        # The problem-sensor sync helper, attached during async_setup_entry.
        self.problem_sync: ProblemSensorSync | None = None
        # The declarative-companion reconciler, attached during async_setup_entry.
        # Kept as an ``Any`` on the coordinator to avoid a coordinator↔sync
        # import cycle at type-check time (the sync imports the coordinator's type).
        self.declarative_sync: Any | None = None
        # The sensor-based-task watcher, attached during async_setup_entry (after its
        # edge state / usage baselines are seeded, so the periodic tick below only ever
        # reacts to genuine transitions).
        self.sensor_watcher: SensorTaskWatcher | None = None
        # The shopping-list mirror, attached during async_setup_entry.
        self.shopping_sync: ShoppingListSync | None = None
        # The to-do list syncs (profile-filtered tasks on external to-do lists),
        # attached during async_setup_entry.
        self.todo_list_sync: TodoListSync | None = None
        # Edge state for the time-based task events (overdue / due-soon). Carried
        # across refreshes so each is fired at most once per ``next_due``; see
        # transitions.detect_transitions. Seeded from the process-lifetime store so it
        # survives a config-entry reload — otherwise a reload (triggered by an
        # options change) would recreate the coordinator with an
        # empty map and silently baseline any transition that happened since the last
        # refresh, losing the overdue/due-soon event forever.
        prior = _edge_state_store(hass).get(entry.entry_id)
        self._had_prior_edge_state = prior is not None
        self._edge_state: transitions.StateMap = dict(prior) if prior else {}
        # Firing is gated until setup finishes (enable_transition_events) so the
        # several refreshes during async_setup_entry silently *baseline* current state
        # — an HA restart never replays an "overdue" storm for tasks already overdue.
        self._events_enabled = False
        # The options this entry runs with. Setup applied them before it made the
        # coordinator, so ``async_apply_options`` compares a change with these.
        self.applied_options: dict[str, Any] = current_options(entry)
        # 1 options change at a time, so a 2nd change compares with the 1st.
        self._options_lock = asyncio.Lock()
        # The entity passes of the platforms (``entity.DynamicEntities``) that are
        # not done yet. ``async_settle_entities`` waits for them.
        self._entity_passes: set[asyncio.Task[None]] = set()

    def track_entity_pass(self, task: asyncio.Task[None]) -> None:
        """Keep a platform's entity pass until it is done (``entity.py``)."""
        self._entity_passes.add(task)
        task.add_done_callback(self._entity_passes.discard)

    async def async_settle_entities(self) -> None:
        """Wait until the entities match the data.

        Each coordinator update starts 1 entity pass for each platform
        (``entity.DynamicEntities``). A pass that removes an entity also prunes the
        devices that it leaves empty.
        """
        # Only the passes that exist now: the refresh of the caller started its
        # own before this. A sync that keeps the coordinator busy starts more, and
        # waiting for those too could wait for ever.
        if passes := list(self._entity_passes):
            await asyncio.gather(*passes)

    async def async_refresh_entities(self) -> None:
        """Refresh now, then wait until the entities match the new data.

        For a change that adds or removes an entity. ``async_request_refresh`` is
        debounced and can run later, but a service call answers only once its
        entities are in place.
        """
        await self.async_refresh()
        await self.async_settle_entities()

    @property
    def entry(self) -> ConfigEntry:
        """The config entry (alias for the base coordinator's ``config_entry``)."""
        entry = self.config_entry
        assert entry is not None  # always set: we pass config_entry= in __init__
        return entry

    def async_start_clock(self) -> Callable[[], None]:
        """Refresh every ``SCAN_INTERVAL``, and return the callback that stops it.

        Overdue and due-soon events, the automatic notifications, the one-off purge
        and the time backstop of a counted wear item come from this clock. The
        caller passes the callback to ``entry.async_on_unload`` (B18-5).
        """

        async def _tick(_now: Any) -> None:
            await self.async_request_refresh()

        return async_track_time_interval(self.hass, _tick, SCAN_INTERVAL)

    def enable_transition_events(self) -> None:
        """Start firing overdue/due-soon events (called once setup is complete).

        Until this is called, refreshes still update the edge state but fire nothing,
        so the post-restart steady state is baselined silently and only genuine
        transitions observed while running are announced.
        """
        self._events_enabled = True

    def _persist_edge_state(self) -> None:
        """Save the edge state to the process-lifetime store so it survives a reload."""
        _edge_state_store(self.hass)[self.entry.entry_id] = self._edge_state

    async def async_adjust_part_stock(
        self, asset_id: str, part_id: str, delta: float
    ) -> dict[str, Any]:
        """Change a part's stock, then settle the buy tasks and the stock entities.

        Shared by the ``adjust_part_stock`` service and its websocket twin. A change
        on a part that has no stock starts the count (``assets.adjust_part_stock``),
        and the part then needs a spares number and maybe a low-stock sensor. The
        settle waits until the platforms have made them (B15-5). Raises
        ``KeyError`` for an unknown appliance or part.
        """
        before = part_entity_kinds(self.store.get_asset(asset_id), part_id)
        report = await self.store.adjust_part_stock(asset_id, part_id, delta)
        after = part_entity_kinds(self.store.get_asset(asset_id), part_id)
        await self.async_settle_buy_tasks(entities_changed=before != after)
        return report

    async def async_settle_buy_tasks(self, *, entities_changed: bool = False) -> None:
        """Reconcile part-derived tasks after a stock/completion change, then settle.

        Covers both halves: the auto-buy lifecycle below, and the counted wear items
        settled first (a use completion may have brought a replacement task due).

        The single decision point for the buy-task lifecycle at the HA boundary: any
        surface that can change a part's low/enabled state (stock adjust, task
        completion) calls this instead of a bare refresh. If a buy task that owns
        per-task device entities was created or removed, it refreshes at once and
        waits until the platforms have added or removed those entities. Otherwise a
        plain refresh suffices.

        The shopping-list mirror runs on **both** sides of the reconcile, and both
        before the entities are settled. Before, because a reminder that was just
        completed still exists for exactly this moment — the mirror can tick its
        shopping-list line off, instead of watching the reconcile delete the
        reminder and then having to guess why the line is stale. After, for
        whatever the reconcile created or retired. Neither pass reads a to-do list
        unless something actually drifted, so a settle that changes nothing is
        free.

        *entities_changed* asks for the wait even when no buy task changed, for a
        caller that changed the entity set itself (B15-5).
        """
        if self.shopping_sync is not None:
            await self.shopping_sync.async_sync()
        # The counting half of a wear part settles here too, rather than at the 12 call
        # sites this method already has. Everything that can change a part's low state
        # is also everything that can complete a use task — this method's own docstring
        # names task completion as one of the two — so folding it in picks all of them
        # up, and a household that completes a use through *any* surface gets its
        # replacement task armed in the same pass.
        await self.store.settle_use_tasks()
        entity_set_changed = await self.store.reconcile_buy_tasks()
        if self.shopping_sync is not None:
            await self.shopping_sync.async_sync()
        if entity_set_changed or entities_changed:
            async_dispatcher_send(self.hass, SIGNAL_PART_STOCK_CHANGED)
            await self.async_refresh_entities()
        else:
            # The part entities (spares number, low-stock sensor) read the store, not
            # the refreshed data, so they can show the new count now. The refresh
            # below is debounced, and a count that waits up to 10 seconds behind the
            # tap that changed it reads as a tap that did nothing. Only the part
            # entities listen to this signal. ``async_update_listeners`` wrote every
            # entity, and the refresh then wrote each one again (X08-5).
            async_dispatcher_send(self.hass, SIGNAL_PART_STOCK_CHANGED)
            await self.async_request_refresh()

    async def async_apply_options(self) -> None:
        """Apply the entry's current options, with no reload when that is possible.

        A reload makes Home Assistant write ``unavailable`` for each entity and then
        the state again, so each reload puts many rows in the logbook (#467). This
        reloads only when ``options.reload_needed`` says that entities must come or
        go, or when the problem-sensor reconcile changed the entity set. Else it runs
        the steps of ``options.apply_steps`` and refreshes once. A step that raises
        falls back to 1 reload, which applies every option from setup.

        The options can change again while a step awaits. The update listener of
        that write does nothing while ``async_set_options`` applies, so this reads
        the options again after the steps, until nothing is left to apply.
        """
        async with self._options_lock:
            applied_live = False
            while (new := current_options(self.entry)) != self.applied_options:
                if not await self._async_apply_live_or_fail(new):
                    await self.hass.config_entries.async_reload(self.entry.entry_id)
                    return
                self.applied_options = new
                applied_live = True
            if applied_live:
                await self.async_request_refresh()

    async def _async_apply_live_or_fail(self, new: dict[str, Any]) -> bool:
        """Apply *new* to the running entry. False when only a reload can apply it."""
        old = self.applied_options
        # A failed setup keeps ``runtime_data``, so this coordinator can be one
        # whose syncs and store are closed. Only a reload applies options then.
        loaded = (
            self.entry.state is ConfigEntryState.LOADED
            and getattr(self.entry, "runtime_data", None) is self
        )
        if not loaded or reload_needed(old, new):
            return False
        try:
            return await self._async_apply_live(old, new)
        except Exception:
            _LOGGER.exception(
                "Could not apply the Home Keeper options without a reload; "
                "reloading the entry"
            )
            return False

    async def _async_apply_live(self, old: dict[str, Any], new: dict[str, Any]) -> bool:
        """Run the live steps from *old* to *new*. False when a reload is needed."""
        steps = apply_steps(old, new)
        # The synced tasks that came or went change the entity set: the platforms add
        # or remove their entities, with no reload, when the refresh at the end runs.
        problem_tasks_changed = (
            APPLY_PROBLEM_SYNC in steps
            and self.problem_sync is not None
            and await self.problem_sync.async_apply_options()
        )
        if APPLY_DUE_TIME in steps:
            await self.store.async_apply_due_time(due_time_of(new))
        if APPLY_NOTIFICATIONS in steps:
            # Warn once for each change about a notify target the allowlist drops,
            # as setup does. A read of the options does not warn (B16-11).
            notifications.normalize_notifications(
                self.entry.options.get(OPTION_NOTIFICATIONS)
            )
        if APPLY_SHOPPING in steps and self.shopping_sync is not None:
            await self.shopping_sync.async_apply_options()
        if APPLY_TODO_LISTS in steps and self.todo_list_sync is not None:
            await self.todo_list_sync.async_apply_options()
        if APPLY_TASK_ENTITIES in steps:
            self._switch_task_entities(enabled=new[OPTION_TASK_DEVICE_ENTITIES])
        if problem_tasks_changed:
            await self.async_refresh_entities()
        return True

    def _switch_task_entities(self, *, enabled: bool) -> None:
        """Disable or enable the per-task entities in the entity registry (#496).

        This runs only when the option changes. An entity that the user enables by
        hand while the option is off stays enabled until the option goes off again
        (on, then off), which disables it again. Off needs no reload: Home
        Assistant removes a disabled entity from its platform. On needs no reload from
        here either: Home Assistant reloads the entry by itself after an entity is
        enabled, and that reload adds the entities.
        """
        registry = er.async_get(self.hass)
        uids = task_entity_unique_ids(self.data or {})
        for entry in er.async_entries_for_config_entry(registry, self.entry.entry_id):
            if entry.unique_id not in uids:
                continue
            new = switched_disabled_by(entry.disabled_by, enabled=enabled)
            if new != entry.disabled_by:
                registry.async_update_entity(
                    entry.entity_id,
                    disabled_by=None if new is None else er.RegistryEntryDisabler(new),
                )

    async def _async_update_data(self) -> dict[str, dict[str, Any]]:
        await self._purge_expired_one_offs()
        # Settle counted wear items on the periodic tick as well as on completion. A
        # use completion routes through ``async_settle_buy_tasks``, but the *time*
        # backstop ("or every 12 months") is brought due by the clock alone: no task
        # is completed and nothing mutates, so only this tick notices that a jacket is
        # due for its yearly treatment. Same blind spot the to-do list sweep below
        # covers, and the same fix.
        await self.store.settle_use_tasks()
        # Re-evaluate sensor-based tasks against their bound readings before reading the
        # task map, so a freshly-armed task surfaces as overdue/due-soon in this same
        # cycle. No refresh request here — the transition detection below runs next.
        if self.sensor_watcher is not None:
            await self.sensor_watcher.async_evaluate(refresh=False)
        tasks = self.store.get_tasks()
        now = dt_util.now()
        fired, next_state = transitions.detect_transitions(
            self._edge_state, tasks, now=now
        )
        if self._events_enabled:
            prev_state = self._edge_state
            self._edge_state = next_state
            self._persist_edge_state()
            for event_name, payload in fired:
                payload["entity_id"] = self.store.todo_entity_id
                # A crossing is the clock, so it has no caller. The change that ended
                # an overdue period is the last change to the task, so its end has
                # the caller of that change (#467).
                context = None
                if event_name == EVENT_TASK_OVERDUE_RESOLVED:
                    context = self.store.caller_of(payload["task_id"])
                self.hass.bus.async_fire(event_name, payload, context=context)
            # Automatic notification source: send each notification whose auto
            # trigger matches a transition that fired this cycle, for a task in its
            # profile (once per notification, deduped). The task id goes with the
            # kind so the notifier can check the profile (B16-1). A due-soon event
            # that a snooze or a completion caused sends no push (B16-6).
            # A recurring task that stays overdue sends again each time its interval
            # passes, with no event (#637).
            crossed = transitions.auto_crossings(prev_state, fired)
            crossed += transitions.overdue_repeats(prev_state, tasks, now=now)
            if crossed:
                await notifier.async_send_auto(self.hass, self, crossed)
        elif not self._had_prior_edge_state:
            # Fresh start (HA restart / first setup): adopt the detected state as the
            # silent baseline so a task already overdue at startup doesn't replay.
            self._edge_state = next_state
            self._persist_edge_state()
        # else: this is a config-entry *reload* still inside setup (events not yet
        # enabled). Preserve the prior edge state instead of baselining over it, so a
        # transition that occurred during the reload fires on the first refresh after
        # enable_transition_events rather than being silently swallowed.
        # Re-detect companions on the same cadence so a popular upstream installed at
        # runtime (e.g. Battery Notes) surfaces a suggestion, and an
        # installed/removed glue updates — edge-triggered + silently baselined inside
        # the registry (a no-op until it's live).
        companions.async_reconcile(self.hass)
        # Sweep the mirrored shopping list on the same cadence. The list's state is
        # only its outstanding-item count, so one item ticked off while another is
        # added produces no state change for the listener to catch; this is the
        # backstop. A no-op until something is actually mirrored.
        if self.shopping_sync is not None:
            self.shopping_sync.async_schedule_sweep()
        # And sweep the to-do list syncs on the same cadence, for the same blind
        # spot — plus one of their own: a task *falling due* mutates nothing, so no
        # task event fires for it and only this periodic tick notices that a chore
        # now belongs on a synced list. A no-op until a sync is configured or
        # something has been put on a list.
        if self.todo_list_sync is not None:
            self.todo_list_sync.async_schedule_sweep()
        return tasks

    async def _purge_expired_one_offs(self) -> None:
        """Auto-delete completed one-off tasks past the configured retention window.

        Runs on every periodic refresh (the single time-based chokepoint). The
        retention is a config-entry option in days; ``0`` (the default) keeps
        completed one-offs forever, so this is a no-op until the user opts in.
        """
        if take_retention_grace(self.entry.entry_id):
            # The write before this refresh lowered the retention. Wait one
            # periodic tick before a lower value can delete tasks, so a value that
            # is only on its way to a higher number deletes no task (see
            # ``options.take_retention_grace``).
            return
        retention = int(
            current_options(self.entry).get(OPTION_ONE_OFF_RETENTION_DAYS, 0)
        )
        if retention <= 0:
            return
        now = dt_util.now()
        expired = [
            task
            for task in self.store.get_tasks().values()
            # Skip auto-buy reminders: they're one-offs but reconciler-owned, so purging
            # a completed-but-still-low one would just respawn it (and delete_task would
            # reject it anyway). The reconciler removes them when the part restocks.
            if buy_source(task) is None
            and recurrence.one_off_expired(task, retention, now=now)
        ]
        if not expired:
            return
        # One save for the whole purge, not one per task (X08-2). The store skips a
        # task that it must not delete.
        await self.store.delete_tasks([task["id"] for task in expired])
        # This runs inside the refresh, and the refresh updates the listeners when it
        # ends. The entity passes then remove the per-task entities of the purged
        # tasks, so nothing more is needed here.

    def device_attached_task_ids(self) -> list[str]:
        """Enabled task ids attached to a device (so get per-task entities)."""
        return [tid for tid, task in self.data.items() if owns_entities(task)]

    def _existing_device(self, device_id: str | None) -> dr.DeviceEntry | None:
        """Resolve ``device_id`` to a registry device, or ``None``.

        Single source of truth for "is this an existing device we can merge onto?"
        so the DeviceInfo and name-prefix decisions can't drift apart.
        """
        return resolve_device(dr.async_get(self.hass), device_id)

    def task_uses_existing_device(self, task: dict[str, Any]) -> bool:
        """True when the task's per-task entities merge onto an existing device.

        In that case several tasks can share one device page, so each entity's
        name is prefixed with the task name to disambiguate. Self-owned task
        devices (no ``device_id`` or an unknown one) need no prefix because the
        device itself is already named after the task.
        """
        return self._existing_device(task.get("device_id")) is not None

    def device_entry_for_device_id(
        self, device_id: str | None
    ) -> dr.DeviceEntry | None:
        """The registry device an entity should be linked to, or ``None`` to skip it.

        Entities attach to a device they don't own by setting ``entity.device_entry``
        (with no ``device_info``) — see :meth:`device_link_for_task` for why copying
        identifiers no longer works.
        """
        return self._existing_device(device_id)

    def virtual_asset_parts(
        self, predicate: Callable[[dict[str, Any]], bool]
    ) -> list[tuple[dict[str, Any], dict[str, Any], dr.DeviceEntry]]:
        """``(asset, part, device_entry)`` for virtual-asset parts matching *predicate*.

        The shared source for the per-part stock entities (the stock ``number`` and the
        low-stock ``binary_sensor``). Limited to **owned** (virtual) appliances with a
        resolvable device — we don't add stock entities onto a foreign/guest device — so
        both platforms agree on which parts get entities. ``predicate`` selects the part
        kind (tracks-stock vs has-reorder).
        """
        out: list[tuple[dict[str, Any], dict[str, Any], dr.DeviceEntry]] = []
        for asset in self.store.list_assets():
            if asset.get("kind") != ASSET_KIND_VIRTUAL:
                continue
            device = self.device_entry_for_device_id(asset.get("device_id"))
            if device is None:
                continue
            for part in asset.get("parts", []) or []:
                if predicate(part):
                    out.append((asset, part, device))
        return out

    def device_link_for_task(
        self, task: dict[str, Any]
    ) -> tuple[DeviceInfo | None, dr.DeviceEntry | None]:
        """``(device_info, device_entry)`` for a per-task entity — set both verbatim.

        Exactly one is ever non-``None``:

        * **Attached to a device that resolves** → ``(None, device)``. The entity is
          linked by assigning ``entity.device_entry``, which puts it on that device's
          page without claiming the device.
        * **Otherwise** → ``(DeviceInfo(...), None)``, a self-owned device named after
          the task, so its entities still group under Home Keeper.

        This used to copy the target device's ``identifiers``/``connections`` into a
        ``DeviceInfo``, which is how Home Assistant merged entities onto a device
        another integration owned. **HA 2026.8 made identifiers unique per config
        entry**, so that copy stopped merging and instead forked a duplicate device —
        one owned by us, carrying no ``name``, which is why affected users saw a raw
        GUID where a device name belonged (#183). Entity-level linking is the
        supported replacement; ``async_device_info_to_link_from_device_id`` is
        deprecated upstream and now returns ``None``.

        The trade-off, recorded here because it is invisible from the code: our config
        entry is no longer attached to that device, and Home Assistant sources device
        triggers and per-device diagnostics from ``device.config_entries``. So
        ``device_trigger.py`` and ``async_get_device_diagnostics`` are no longer
        offered on a device we merely link to. Tasks on Home Keeper's own appliance
        devices keep both. See ``docs/design/appliances.md``.
        """
        device_id = task.get("device_id")
        device = self._existing_device(device_id)
        if device is not None:
            # A device that returns is reported again if it goes again.
            _unknown_device_store(self.hass).discard((task["id"], device_id))
            return None, device
        warned = _unknown_device_store(self.hass)
        if device_id and (task["id"], device_id) not in warned:
            warned.add((task["id"], device_id))
            _LOGGER.warning(
                "Home Keeper task %s references unknown device_id %s; "
                "falling back to a self-owned device",
                task["id"],
                device_id,
            )
        return (
            DeviceInfo(
                identifiers={(DOMAIN, task["id"])},
                name=task["name"],
                manufacturer="Home Keeper",
                model="Maintenance task",
            ),
            None,
        )


# How long a bus event waits for the coordinator while the entry sets up.
_WAIT_FOR_COORDINATOR_S = 30.0
_WAIT_STEP_S = 0.5


async def async_wait_for_coordinator(
    hass: HomeAssistant,
    *,
    timeout: float = _WAIT_FOR_COORDINATOR_S,
    step: float = _WAIT_STEP_S,
) -> HomeKeeperCoordinator | None:
    """The loaded coordinator, after a wait while the entry sets up (X02-5).

    A notification tap or a tag scan is an event that Home Assistant does not
    send again. If it arrives during an entry reload, the listener waits here for
    the new coordinator, for at most *timeout* seconds. With no enabled Home
    Keeper entry, there is no coordinator to wait for, so this returns ``None``
    at once.
    """
    deadline = time.monotonic() + timeout
    while (coord := find_coordinator(hass)) is None:
        enabled = any(
            entry.disabled_by is None
            for entry in hass.config_entries.async_entries(DOMAIN)
        )
        if not enabled or time.monotonic() >= deadline:
            return None
        await asyncio.sleep(step)
    return coord


def find_coordinator(hass: HomeAssistant) -> HomeKeeperCoordinator | None:
    """The loaded Home Keeper coordinator, or None while no entry is loaded.

    The coordinator hangs off the config entry's ``runtime_data``, so everything
    outside the entry's own setup — websocket commands, services, device triggers,
    the document views — starts by finding it here. Returning None rather than
    raising is deliberate: an entry is momentarily unloaded during every reload, and
    each caller has its own way of saying so.

    Only a ``LOADED`` entry counts (X13-2). Home Assistant keeps ``runtime_data`` on
    an entry whose setup failed after the coordinator was assigned, and that
    coordinator is shut down. A caller that used it wrote to a store that no entity
    reads, and the panel did not show that Home Keeper is not loaded.
    """
    for entry in hass.config_entries.async_entries(DOMAIN):
        if entry.state is not ConfigEntryState.LOADED:
            continue
        coord = getattr(entry, "runtime_data", None)
        if isinstance(coord, HomeKeeperCoordinator):
            return coord
    return None


def entry_is_reloading(hass: HomeAssistant) -> bool:
    """Whether an enabled Home Keeper entry is on its way to ``LOADED``.

    In the gap of a reload :func:`find_coordinator` finds nothing, but a caller that can
    wait should wait. A disabled entry, an entry that failed and an integration with no
    entry do not come back in a moment, so they do not count.

    The check names the states that stay, not the states of a reload:
    ``UNLOAD_IN_PROGRESS`` is missing from the old Home Assistant of the unit tests.
    """
    settled = (
        ConfigEntryState.LOADED,
        ConfigEntryState.SETUP_ERROR,
        ConfigEntryState.SETUP_RETRY,
        ConfigEntryState.MIGRATION_ERROR,
        ConfigEntryState.FAILED_UNLOAD,
    )
    return any(
        entry.disabled_by is None and entry.state not in settled
        for entry in hass.config_entries.async_entries(DOMAIN)
    )


# A reload takes tens of milliseconds. No wait when no entry is coming back.
_RELOAD_WAIT_S = 3.0
_RELOAD_POLL_S = 0.05


async def async_coordinator_after_reload(
    hass: HomeAssistant,
) -> HomeKeeperCoordinator | None:
    """The loaded coordinator. During a reload, wait for it, for a short time.

    A caller cannot know that a reload comes. Home Assistant reloads the entry 30 s
    after a person enables an entity, and a change of a profile name reloads it too.
    Without the wait, a service call in that gap stops a script with an error, and a
    request for a file gets a 404 for a file that exists.

    Unlike :func:`async_wait_for_coordinator`, this gives up at once for an entry
    that failed, because someone waits for the answer.
    """
    deadline = time.monotonic() + _RELOAD_WAIT_S
    while (coord := find_coordinator(hass)) is None:
        if not entry_is_reloading(hass) or time.monotonic() >= deadline:
            return None
        await asyncio.sleep(_RELOAD_POLL_S)
    return coord


async def async_apply_entry_options(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Apply *entry*'s options, from the config-entry update listener (#467).

    Home Assistant runs the listener as a task, so the entry can unload before the
    task runs, and the unload deletes ``runtime_data``. Such an entry is reloaded,
    which sets it up with the new options.
    """
    coordinator = getattr(entry, "runtime_data", None)
    if isinstance(coordinator, HomeKeeperCoordinator):
        await coordinator.async_apply_options()
    else:
        await hass.config_entries.async_reload(entry.entry_id)
