"""Persistent task storage for Home Keeper.

A single JSON document under ``.storage/home_keeper`` holds all tasks (there are
typically only a handful, so no partitioning is needed). All mutations funnel
through this class; the coordinator reads from it and is refreshed after each
change so entities stay in sync within the current HA tick.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Awaitable, Callable, Collection, Container, Mapping
from datetime import datetime, time, tzinfo
from typing import Any, Final

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import Context, HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from . import (
    assets,
    caller,
    declarative_companions,
    due_cause,
    events,
    lifecycle,
    models,
    notifications,
    recurrence,
    schedule_edit,
    sensor_tasks,
    sensor_watcher,
    steps,
    tags,
    task_photos,
    undo_chain,
)
from .assets import STOCK_LOW, STOCK_OUT, STOCK_RESTOCKED
from .const import (
    ASSET_KIND_VIRTUAL,
    COMPLETION_ENTRY_FIELDS,
    DOMAIN,
    EVENT_ASSET_ARCHIVED,
    EVENT_ASSET_CREATED,
    EVENT_ASSET_DELETED,
    EVENT_ASSET_RESTORED,
    EVENT_ASSET_UPDATED,
    EVENT_DECLARATIVE_COMPANION_ADDED,
    EVENT_DECLARATIVE_COMPANION_REMOVED,
    EVENT_DECLARATIVE_COMPANION_UPDATED,
    EVENT_PART_LOW_STOCK,
    EVENT_PART_OUT_OF_STOCK,
    EVENT_PART_RESTOCKED,
    EVENT_TASK_COMPLETED,
    EVENT_TASK_COMPLETION_UPDATED,
    EVENT_TASK_CREATED,
    EVENT_TASK_DELETED,
    EVENT_TASK_DUE_TODAY_SET,
    EVENT_TASK_OCCURRENCE_MOVED,
    EVENT_TASK_SKIP_REMOVED,
    EVENT_TASK_SKIP_UPDATED,
    EVENT_TASK_SKIPPED,
    EVENT_TASK_SNOOZED,
    EVENT_TASK_STEP_CHECKED,
    EVENT_TASK_TRIGGERED,
    EVENT_TASK_UNCOMPLETED,
    EVENT_TASK_UPDATED,
    MAX_DECLARATIVE_COMPANIONS,
    ORIGIN_PROBLEM_SENSOR_SYNC,
    ORIGIN_SENSOR_RECOVER,
    SENSOR_MODE_TEMPLATE,
    SENSOR_MODE_USAGE,
    SIGNAL_DATA_CHANGED,
    SIGNAL_DECLARATIVE_SPECS_CHANGED,
    SKIP_ENTRY_FIELDS,
    STORAGE_KEY,
    STORAGE_VERSION,
    TASK_SOURCE_BUY,
    TASK_SOURCE_DECLARATIVE_COMPANION,
    TASK_SOURCE_PART,
    TASK_SOURCE_PARTS,
    TASK_SOURCE_PROBLEM_SENSOR,
    resolve_buy_task_naming,
    resolve_use_task_naming,
    resolve_wear_task_naming,
)
from .models import StoreClosedError
from .problem_tasks import problem_sensor_entity_id as _problem_entity
from .problem_tasks import problem_source as _problem_source
from .problem_tasks import reconcile_problem_tasks as _reconcile_problem_tasks
from .problem_tasks import remember as _remember_problem_task
from .problem_tasks import rename_problem_entity as _rename_problem_entity
from .reconcile import BUY_LEVEL
from .reconcile import adopt_part_tags as _adopt_part_tags
from .reconcile import buy_level as _buy_level
from .reconcile import buy_source as _buy_source
from .reconcile import clear_unreached_limits as _clear_unreached_limits
from .reconcile import drop_old_amounts as _drop_old_amounts
from .reconcile import forget_old_stock as _forget_old_stock
from .reconcile import is_manual_part_link as _is_manual_part_link
from .reconcile import is_part_owned_name_update as _is_part_owned_name_update
from .reconcile import is_part_owned_tag_update as _is_part_owned_tag_update
from .reconcile import is_paused_part_task as _is_paused_part_task
from .reconcile import is_use_task as _is_use_task
from .reconcile import migrate_consumable_link as _migrate_consumable_link
from .reconcile import old_stocks as _old_stocks
from .reconcile import own_amounts as _own_amounts
from .reconcile import part_source as _part_source
from .reconcile import prune_consumable_links as _prune_consumable_links
from .reconcile import qualify_iso as _qualify_iso
from .reconcile import reanchor_edited_parts as _reanchor_edited_parts
from .reconcile import reconcile_buy_tasks as _reconcile_buy_tasks
from .reconcile import reconcile_part_tasks as _reconcile_part_tasks
from .reconcile import replacements_to_release as _replacements_to_release
from .reconcile import resume_part_tasks as _resume_part_tasks
from .reconcile import settle_use_tasks as _settle_use_tasks
from .reconcile import stock_links as _stock_links
from .reconcile import stray_part_tags as _stray_part_tags
from .task_entities import owns_entities, update_changes_entities

# Stock transition -> the bus event it fires (STOCK_NONE maps to nothing).
_STOCK_EVENT = {
    STOCK_LOW: EVENT_PART_LOW_STOCK,
    STOCK_OUT: EVENT_PART_OUT_OF_STOCK,
    STOCK_RESTOCKED: EVENT_PART_RESTOCKED,
}

_LOGGER = logging.getLogger(__name__)

# Completion entry key: the part's ``last_replaced`` before this completion stamped
# it. Store bookkeeping like ``stock_drawn``, not metadata (B01-3).
LAST_REPLACED_BEFORE: Final = "last_replaced_before"

# ``assets.parts_with_new_unit`` and ``reconcile.old_stocks`` of 1 change.
NewUnits = tuple[dict[tuple[str, str], str], dict[tuple[str, str], bool]]

# The most consumable links 1 task takes (#493). A real job takes a few parts. The
# cap keeps a script error from writing a list without end into the task.
MAX_CONSUMABLE_LINKS: Final = 20


def _check_moment(value: Any, field: str, *, tz: tzinfo | None = None) -> None:
    """Raise ``TaskValidationError`` if *value* is a datetime outside the window.

    *value* is a datetime or an ISO string. A naive value is read in *tz*, the zone
    of the ``now`` that the write uses. With no *tz*, the zone comes from the clock.
    Text that is not a date is left to the caller, which reports it.
    """
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return
    if not isinstance(value, datetime):
        return
    if value.tzinfo is None:
        value = value.replace(tzinfo=tz if tz is not None else dt_util.now().tzinfo)
    models.check_datetime(value, field)


def _local_date(when: Any) -> str:
    """Return the local calendar date of *when* as ``YYYY-MM-DD``.

    *when* is a datetime or an ISO timestamp. ``as_local`` first (#250): a bare
    ``.date()`` takes the calendar date in the offset the caller supplied.
    """
    if isinstance(when, str):
        parsed = dt_util.parse_datetime(when)
        when = parsed if parsed is not None else when
    if hasattr(when, "date"):
        return str(dt_util.as_local(when).date().isoformat())
    return str(when)[:10]


def _completion_entry(task: dict[str, Any], when: Any) -> dict[str, Any] | None:
    """Return the completion entry of *task* recorded at *when*, if any."""
    ts = when.isoformat() if hasattr(when, "isoformat") else str(when)
    return next((c for c in task.get("completions", []) if c.get("ts") == ts), None)


def _qualified_ts(value: str, now: datetime) -> str:
    """The ``ts`` that a move to *value* stores: a time with no zone is local."""
    when = dt_util.parse_datetime(value) or now
    if when.tzinfo is None:
        when = when.replace(tzinfo=now.tzinfo)
    return when.isoformat()


def _replaced_before(
    entry: dict[str, Any], links: list[dict[str, Any]]
) -> dict[tuple[str, str], Any]:
    """``{(asset_id, part_id): last_replaced before}`` for each part *entry* stamped.

    A completion entry keeps a ``last_replaced_before`` list with 1 record for each
    part (#493). An entry stored before the list keeps 1 bare date, or no key at all
    (before B01-3). That entry belongs to the part that its ``stock_drawn`` names, or
    else to the task's only part link (*links*). With several links and no draw, the
    part is unknown, so it is none.
    """
    stamped = entry.get(LAST_REPLACED_BEFORE)
    if isinstance(stamped, list):
        return {
            (str(r.get("asset_id")), str(r.get("part_id"))): r.get("last_replaced")
            for r in stamped
            if isinstance(r, dict)
        }
    drawn = entry.get("stock_drawn")
    if isinstance(drawn, dict):
        owner: dict[str, Any] = drawn
    elif len(links) == 1:
        owner = links[0]
    else:
        return {}
    return {(str(owner.get("asset_id")), str(owner.get("part_id"))): stamped}


def _set_replaced_before(
    entry: dict[str, Any], key: tuple[str, str], value: Any
) -> None:
    """Store *value* as the date that *entry* replaced on the part *key*."""
    stamped = entry.get(LAST_REPLACED_BEFORE)
    if not isinstance(stamped, list):
        # An entry from before the list belongs to 1 part (:func:`_replaced_before`).
        # One with no key at all never knew the date, so it stays without.
        if LAST_REPLACED_BEFORE in entry:
            entry[LAST_REPLACED_BEFORE] = value
        return
    for record in stamped:
        if (str(record.get("asset_id")), str(record.get("part_id"))) == key:
            record["last_replaced"] = value


# Source namespaces Home Keeper writes itself. They name no contributor device, so
# the split-duplicate merge never groups tasks by them (B17-1).
_RESERVED_SOURCE_NAMESPACES = frozenset(
    {
        TASK_SOURCE_PART,
        TASK_SOURCE_PARTS,
        TASK_SOURCE_BUY,
        TASK_SOURCE_PROBLEM_SENSOR,
        TASK_SOURCE_DECLARATIVE_COMPANION,
    }
)

# One edit to an already-loaded asset, as ``_mutate_asset`` runs it. Returning
# ``_UNCHANGED`` means the operation decided there was nothing to do, so the asset is
# neither saved nor announced — distinct from ``None``, which several of the ``assets``
# helpers use to mean "no such sub-record", an error rather than a no-op.
_AssetOp = Callable[[dict[str, Any]], Awaitable[Any]]
_UNCHANGED: Final = object()


def _refuse_moves(data: dict[str, Any]) -> None:
    """Refuse ``moved_occurrences`` in a task add or edit.

    ``move_occurrence`` is the 1 way to move a date. It checks that the date is on the
    rule and that the new date is free, and it fires ``task_occurrence_moved``. A list
    written through ``add_task`` or ``update_task`` would skip all 3. An import keeps
    the list, because it builds the task with ``models`` directly.
    """
    if "moved_occurrences" in data:
        raise models.TaskValidationError(
            "moved_occurrences cannot be set here; use move_occurrence to move a date"
        )


def _log_entry(task: dict[str, Any], log: str, ts: str) -> dict[str, Any] | None:
    """The entry of *task* at *ts* in *log* (``completions`` or ``skips``), or None."""
    return next((e for e in task.get(log) or [] if e.get("ts") == ts), None)


def _reject_synced_problem(task: dict[str, Any], origin: str | None) -> None:
    """Raise unless *origin* authorizes mutating a problem-sensor-synced task.

    A synced task mirrors a ``device_class: problem`` binary sensor and is owned by
    the sync. Every user-facing surface (to-do, button, service, websocket, panel)
    calls without :data:`ORIGIN_PROBLEM_SENSOR_SYNC`, so this rejects them with a
    clear message; only the internal sync (which passes the marker) may arm or clear
    the task. The problem itself has to be resolved in the originating integration.
    """
    if _problem_source(task) is None or origin == ORIGIN_PROBLEM_SENSOR_SYNC:
        return
    entity_id = _problem_entity(task) or "the originating integration"
    raise models.TaskValidationError(
        f"This task mirrors the problem sensor {entity_id} and can't be cleared in "
        "Home Keeper. Resolve the problem in the originating integration — the task "
        "clears automatically when the sensor returns to OK."
    )


# The system origins that may complete a ``completion_blocked`` task: the sensor
# watcher when the condition recovers, and the problem-sensor sync.
_BLOCKED_COMPLETION_ORIGINS: Final = frozenset(
    {ORIGIN_SENSOR_RECOVER, ORIGIN_PROBLEM_SENSOR_SYNC}
)


def _is_blocked_task_owner(task: dict[str, Any], origin: str | None) -> bool:
    """Whether *origin* names the integration that owns *task*.

    A glue that sets ``completion_blocked`` mirrors a state that only it can read, so
    it clears the task with its own domain as the origin. Home Keeper owns its own
    blocked tasks through the system origins only, so its domain is not an owner here.
    """
    managed_by = task.get("managed_by")
    if not isinstance(managed_by, dict):
        return False
    return bool(origin) and origin != DOMAIN and origin == managed_by.get("integration")


def _reject_completion_blocked(task: dict[str, Any], origin: str | None) -> None:
    """Raise unless *origin* may complete a task whose owner withholds Done.

    The owner of a ``completion_blocked`` task clears it when the condition recovers:
    the watcher for a declarative companion with ``clear_on_recover``, the
    problem-sensor sync, or the glue named in ``managed_by.integration``. A completion
    by hand while the condition is still true records work that was not done (#377).
    The panel, the card, the to-do list and the notification already withhold Done;
    this stops the device-page button, the service and an automation too.
    """
    if not notifications.is_completion_blocked(task):
        return
    if origin in _BLOCKED_COMPLETION_ORIGINS or _is_blocked_task_owner(task, origin):
        return
    raise models.TaskValidationError(
        "Home Keeper completes this task when the watched condition recovers, so it "
        "can't be marked done by hand."
    )


def _owner_gone(hass: HomeAssistant, record: dict[str, Any]) -> bool:
    """Whether the integration that owns a managed *record* is no longer present.

    *record* is a task or an appliance. The owner is gone when
    ``managed_by.config_entry_id`` names a config entry that is not loaded: the
    integration was uninstalled, disabled, or fails to set up. Without a recorded
    entry id we cannot prove the owner is gone, so the record counts as owned and
    ``force`` is the way out.
    """
    managed_by = record.get("managed_by")
    if not isinstance(managed_by, dict):
        return False
    entry_id = managed_by.get("config_entry_id")
    if not entry_id:
        return False
    entry = hass.config_entries.async_get_entry(entry_id)
    return entry is None or entry.state is not ConfigEntryState.LOADED


def _check_deletable(hass: HomeAssistant, task: dict[str, Any], *, force: bool) -> None:
    """Raise ``TaskValidationError`` when *task* must not be deleted here."""
    if _part_source(task) and not _is_manual_part_link(task):
        # Derived from a wear part; deleting it here would just be recreated by
        # the next reconcile. Direct the user to manage the part instead. A *manual*
        # consumable link is user-owned, so it is freely deletable (the link is just
        # dropped along with the task).
        raise models.TaskValidationError(
            "This task is managed by an appliance wear part; remove the part to "
            "delete it."
        )
    if _buy_source(task):
        # System-managed auto-buy reminder; the reconciler would recreate it while
        # the part is still low. Direct the user to restock or turn off the option.
        raise models.TaskValidationError(
            "This is an auto-created buy reminder; restock the part or turn off "
            "its auto-buy option to remove it."
        )
    managed_by = task.get("managed_by")
    orphaned = _owner_gone(hass, task)
    if models.deletion_blocked(task, orphaned=orphaned, force=force):
        display_name = (managed_by or {}).get("display_name") or "an integration"
        raise models.TaskValidationError(
            f"This task is managed by {display_name}. "
            f"Delete it from {display_name} instead."
        )


def _reject_scan_required(task: dict[str, Any], origin: str | None) -> None:
    """Raise unless *origin* authorizes completing a scan-only task.

    A task with ``require_tag_scan`` is completable only by physically scanning its
    NFC/RFID tag, which is what makes "done" mean "somebody was actually standing in
    front of it". Every human-facing surface (to-do, button, notification tap, panel,
    bare ``complete_task`` service) calls without an authorizing marker, so this
    rejects them with a clear message; see ``tags.SCAN_ALLOWED_ORIGINS`` for the
    system origins that pass.
    """
    if tags.completion_allowed(task, origin):
        return
    raise models.TaskValidationError(
        "This task requires a physical tag scan to complete. Scan its NFC/RFID tag "
        "to mark it done."
    )


def _edit_metadata(
    task: dict[str, Any], log: str, ts: str, metadata: dict[str, Any]
) -> dict[str, Any]:
    """Clean the metadata for an edit of the entry at *ts* in *log*.

    *log* is ``completions`` or ``skips``. The entry's stored reading goes with it, so
    an edit of a task that no longer records readings keeps that reading (F10-1).
    """
    stored = next(
        (e.get("reading") for e in task.get(log) or [] if e.get("ts") == ts), None
    )
    return models.normalize_entry_edit_metadata(
        metadata,
        allow_reading=models.task_records_reading(task),
        stored_reading=stored,
    )


def _changed_fields(before: dict[str, Any], after: dict[str, Any]) -> list[str]:
    """Top-level keys whose value differs between *before* and *after*.

    Drives the ``changed_fields`` payload on the update events (and the decision to
    suppress a no-op update event entirely). Backend-managed bookkeeping keys that
    aren't user-meaningful are ignored so a reschedule doesn't spam ``next_due``/
    ``completions`` churn as "changes". The exception is an edit of a sensor task that
    sent it back to waiting (:meth:`HomeKeeperStore._settle_definition`): no other
    event says that the task is not due now, so ``next_due`` is in the list.
    """
    ignore = {"completions", "skips", "last_completed", "next_due", "created"}
    ignore.add(due_cause.DUE_CAUSE)
    if (
        before.get("recurrence_type")
        == after.get("recurrence_type")
        == recurrence.REC_SENSOR
        and before.get("next_due")
        and not after.get("next_due")
    ):
        # An edit ended the condition, so the task is not due any more. That is no
        # reschedule, and an automation that waits for a completion gets none.
        ignore.discard("next_due")
    keys = (set(before) | set(after)) - ignore
    return sorted(k for k in keys if before.get(k) != after.get(k))


class HomeKeeperStore:
    """Wrapper around HA's Store helper holding the task dictionary."""

    def __init__(self, hass: HomeAssistant) -> None:
        self._hass = hass
        # Set by close() when the config entry unloads. See StoreClosedError.
        self._closed = False
        self._store: Store = Store(hass, STORAGE_VERSION, STORAGE_KEY)
        self._tasks: dict[str, dict[str, Any]] = {}
        # The ids of the tasks that had photos at the last save. A task in this set
        # that the next save no longer holds was deleted, by any of the many paths
        # that remove a task, so its photo folder goes then (see ``_save``).
        self._photo_task_ids: set[str] = set()
        self._assets: dict[str, dict[str, Any]] = {}
        # Durable free-text notes for problem-sensor mirrors, keyed by the sensor
        # ``entity_id`` (not the task id). Kept outside the task so a note survives the
        # task being deleted and later recreated — sync toggled off/on, or the sensor
        # temporarily excluded — and re-hydrates onto the fresh task the next time the
        # same problem fires. See ``reconcile_problem_sensor_tasks`` / ``update_task``.
        self._problem_notes: dict[str, str] = {}
        self._problem_steps: dict[str, list[dict[str, Any]]] = {}
        # Which item on which external to-do list mirrors which auto-buy reminder
        # (``"<asset_id>:<part_id>" -> {entity_id, summary, uid}``). Bookkeeping for
        # ``shopping_sync.py``, kept out of the task so it survives the reminder
        # being deleted — the moment the mirror most needs it, since that is when
        # the item has to come off the list. See ``get_shopping_items``.
        self._shopping_items: dict[str, dict[str, Any]] = {}
        # Declarative-companion specs, keyed by ``spec["id"]``. Loaded absent on a
        # pre-declarative store as an empty dict (see ``load``). Each spec is a
        # dict validated by ``declarative_companions.normalize_declarative_companion``
        # — never taken from disk unvalidated. The reconciler
        # (``declarative_companion_sync.py``) reads this map to materialize
        # managed sensor tasks; store mutations dispatch
        # ``SIGNAL_DECLARATIVE_SPECS_CHANGED`` so it re-reconciles without an
        # entry reload.
        self._declarative_companions: dict[str, dict[str, Any]] = {}
        # Which item on which external to-do list stands for which task, for which
        # profile (``todo_list.sync_key(profile_id, task_id) -> {entity_id, uid,
        # summary, due, last_completed, added_at}``). Keyed per *profile* rather than
        # per task
        # because two syncs can hold the same task on two different lists, and one
        # entry could not describe both. Bookkeeping for ``todo_list_sync.py``,
        # kept out of the task for the same reason as the shopping map: the moment
        # it matters most is after the task — or the sync — is deleted, since that
        # is when the item has to come off the list. See ``get_todo_list_items``.
        self._todo_list_items: dict[str, dict[str, Any]] = {}
        # What the sync learned about each synced list. See ``get_todo_lists``.
        self._todo_lists: dict[str, dict[str, Any]] = {}
        # The set due time for floating tasks (#438), or ``None`` in the
        # ``completion`` mode. Setup sets it from the options with
        # ``async_apply_due_time``, and every recurrence call below passes it on.
        self._due_time: time | None = None
        # The entity id of the Home Keeper to-do list. The to-do entity sets it when
        # Home Assistant adds the entity. The task events carry it, so the logbook
        # shows their rows on the to-do list.
        self.todo_entity_id: str | None = None
        # The caller of the last event of each task (``_fire``). The coordinator gives
        # it to ``home_keeper_task_overdue_resolved``: the change that ended the
        # overdue period is the last change to the task.
        self._task_callers: dict[str, Context | None] = {}

    async def async_apply_due_time(self, due_time: time | None) -> None:
        """Set the set due time, and give the stored future floating dates their time.

        With no set time, the dates get the time of the last completion again.

        Setup calls this after ``load`` on each entry load, and
        ``coordinator.async_apply_options`` calls it when the due time options
        change, with no reload (#467). Each moved task fires
        ``home_keeper_task_updated`` with ``changed_fields: ["next_due"]``.
        """
        was_set = self._due_time is not None
        self._due_time = due_time
        moved = schedule_edit.retime_floating(
            self._tasks, due_time, now=dt_util.now(), was_set=was_set
        )
        if not moved:
            return
        await self._save()
        for task in moved:
            self._fire(
                EVENT_TASK_UPDATED,
                self._task_event_data(task, extra={"changed_fields": ["next_due"]}),
            )

    async def load(self) -> None:
        """Load tasks and assets from disk (no-op safe on first run).

        The ``assets``, ``problem_notes``, ``problem_steps``, ``shopping_items`` and
        ``declarative_companions`` keys are additive — documents written before
        they existed simply lack them, so we default to empty without a storage
        ``todo_list_items`` and ``todo_lists`` keys are additive — documents written
        before they existed simply lack them, so we default to empty without a storage
        migration.
        """
        data = await self._store.async_load()
        if data and isinstance(data.get("tasks"), dict):
            self._tasks = data["tasks"]
        else:
            self._tasks = {}

        if data and isinstance(data.get("assets"), dict):
            self._assets = data["assets"]
        else:
            self._assets = {}
        if data and isinstance(data.get("problem_notes"), dict):
            self._problem_notes = data["problem_notes"]
        else:
            self._problem_notes = {}
        if data and isinstance(data.get("problem_steps"), dict):
            self._problem_steps = data["problem_steps"]
        else:
            self._problem_steps = {}
        if data and isinstance(data.get("shopping_items"), dict):
            self._shopping_items = data["shopping_items"]
        else:
            self._shopping_items = {}
        if data and isinstance(data.get("declarative_companions"), dict):
            # Re-validate on load so a hand-edited storage file that violates
            # length/regex/mode invariants can't propagate corruption into the
            # reconciler. Bad specs are dropped with a warning rather than failing
            # HA startup — losing one spec is recoverable, refusing to load is not.
            loaded: dict[str, dict[str, Any]] = {}
            for spec_id, raw in data["declarative_companions"].items():
                try:
                    spec = declarative_companions.normalize_declarative_companion(raw)
                except models.TaskValidationError as err:
                    _LOGGER.warning(
                        "Dropping malformed declarative-companion spec %s: %s",
                        spec_id,
                        err,
                    )
                    continue
                loaded[spec["id"]] = spec
            self._declarative_companions = loaded
        else:
            self._declarative_companions = {}
        if data and isinstance(data.get("todo_list_items"), dict):
            self._todo_list_items = data["todo_list_items"]
        else:
            self._todo_list_items = {}
        if data and isinstance(data.get("todo_lists"), dict):
            self._todo_lists = data["todo_lists"]
        else:
            self._todo_lists = {}
        # Additive migrations (no storage-version bump): fold a legacy
        # ``part_numbers`` string into structured ``parts`` and drop links to
        # assets that no longer exist.
        changed = False
        for asset in self._assets.values():
            if assets.migrate_legacy_part_numbers(asset):
                changed = True
            if assets.migrate_documents_from_manual_url(asset):
                changed = True
            assets.backfill_part_fields(asset)
        for label in assets.drop_broken_stock_sources(self._assets):
            changed = True
            _LOGGER.warning(
                "%s has a stock_source that is not a part with its own stock. The "
                "value is removed",
                label,
            )
        if self._clean_relationship_links():
            changed = True
        # A fixed task stored before schedules were RRULEs carries ``freq`` and
        # ``interval``. Convert it to the rule it means, once.
        zone = dt_util.get_default_time_zone()
        for task_id, task in self._tasks.items():
            # An earlier build stored a check on a step that has sub-steps.
            if steps.settle_stored(task):
                changed = True
            # A device_id or area_id that is not text stops platform setup, so it
            # goes before any reader sees it.
            for key in models.drop_malformed_link_ids(task):
                changed = True
                _LOGGER.warning(
                    "Task %s (%s) has a stored %s that is not text. "
                    "The value is removed",
                    task.get("id"),
                    task.get("name"),
                    key,
                )
            # An older version accepted any year, and an older build stored a naive
            # part date. Either one makes the date math raise, so fix it here.
            if clamped := models.clamp_task_datetimes(task, tz=zone):
                _LOGGER.warning(
                    "Fixed the %s of task %s: a naive value gets the Home Assistant "
                    "time zone, and a value outside the years %s to %s moves to "
                    "the nearest edge",
                    ", ".join(clamped),
                    task_id,
                    recurrence.DATETIME_MIN.year,
                    recurrence.DATETIME_MAX.year,
                )
                changed = True
            if models.migrate_legacy_fixed_schedule(task, now=dt_util.now()):
                changed = True
            # A manual consumable link stored before a task took a list of them
            # moves into ``source.parts`` (#493), once.
            if _migrate_consumable_link(task):
                changed = True
        # A tag bound to a wear part's derived task before parts carried one moves
        # onto the part here, or the first reconcile after the upgrade would clear
        # it. Load-time only: on every pass it would also undo a tag a user just
        # cleared on the part (see reconcile.adopt_part_tags). A tag the part cannot
        # hold is logged, because the next reconcile clears it.
        if _adopt_part_tags(self._assets, self._tasks):
            changed = True
        for stray in _stray_part_tags(self._assets, self._tasks):
            _LOGGER.warning(
                "Task %s (%s) has NFC/RFID tag %s, but its wear part now sets the "
                "tag of its tasks. The tag is removed from the task. Set it on the "
                "part in the appliance editor",
                stray["task_id"],
                stray["name"],
                stray["tag_id"],
            )
        self._photo_task_ids = self._tasks_with_photos()
        if changed:
            await self._save()

    def _fire(self, event_type: str, data: dict[str, Any]) -> None:
        """Fire a store event with the context of the caller (#467).

        The caller is the service call, websocket command or entity action that
        changes the data (``caller.py``). With no caller, Home Assistant gives the
        event a new context.
        """
        context = caller.current()
        if (task_id := data.get("task_id")) is not None:
            if event_type == EVENT_TASK_DELETED:
                self._task_callers.pop(task_id, None)
            else:
                self._task_callers[task_id] = context
        self._hass.bus.async_fire(event_type, data, context=context)

    def caller_of(self, task_id: str) -> Context | None:
        """The caller of the last event of the task, or None."""
        return self._task_callers.get(task_id)

    def _task_event_data(
        self, task: dict[str, Any], *, extra: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """``events.task_event_data`` with the entity id of the to-do list."""
        return events.task_event_data(task, extra=extra, entity_id=self.todo_entity_id)

    def _completion_event_data(
        self,
        task: dict[str, Any],
        when: Any,
        origin: str | None,
        *,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """``events.completion_event_data`` with the entity id of the to-do list."""
        return events.completion_event_data(
            task,
            when,
            origin,
            metadata=metadata,
            entity_id=self.todo_entity_id,
        )

    def _tasks_with_photos(self) -> set[str]:
        return {
            task_id
            for task_id, task in self._tasks.items()
            if task_photos.photos_of(task)
        }

    def close(self) -> None:
        """Refuse every later save. The config entry unload calls this (X02-2)."""
        self._closed = True

    async def _save(self) -> None:
        if self._closed:
            raise StoreClosedError(
                "Home Keeper store is closed: a write started before an unload"
            )
        await self._store.async_save(
            {
                "tasks": self._tasks,
                "assets": self._assets,
                "problem_notes": self._problem_notes,
                "problem_steps": self._problem_steps,
                "shopping_items": self._shopping_items,
                "declarative_companions": self._declarative_companions,
                "todo_list_items": self._todo_list_items,
                "todo_lists": self._todo_lists,
            }
        )
        async_dispatcher_send(self._hass, SIGNAL_DATA_CHANGED)
        # Delete the photo folders of the tasks this save dropped. After the save,
        # so a failed save never leaves a task that names deleted files.
        gone = self._photo_task_ids - self._tasks.keys()
        self._photo_task_ids = self._tasks_with_photos()
        if gone:
            from . import manuals  # lazy: manuals -> devices would cycle at load

            await manuals.async_delete_task_photo_dirs(self._hass, sorted(gone))

    async def async_persist(self) -> None:
        """Flush the current in-memory state to disk.

        For callers that mutate task/asset dicts in place (e.g. device-registry
        reconciliation refreshing an asset's identifiers snapshot) and need the
        change persisted without going through a typed mutation method.
        """
        await self._save()

    async def async_remove(self) -> None:
        """Delete the persisted document (used on integration removal)."""
        await self._store.async_remove()
        self._tasks = {}
        self._assets = {}
        self._problem_notes = {}
        self._problem_steps = {}
        self._shopping_items = {}
        self._declarative_companions = {}
        self._todo_list_items = {}
        self._todo_lists = {}

    # ── reads ────────────────────────────────────────────────────────────────
    def get_tasks(self) -> dict[str, dict[str, Any]]:
        """Return the full task map (id -> task dict)."""
        return self._tasks

    def get_shopping_items(self) -> dict[str, dict[str, Any]]:
        """The shopping-list mirror's bookkeeping (see ``shopping_sync.py``)."""
        return self._shopping_items

    async def async_set_shopping_items(self, items: dict[str, dict[str, Any]]) -> bool:
        """Replace the mirror bookkeeping; persists only on a real change.

        Fires no event, and deliberately so: this records which line on somebody
        else's to-do list stands for which reminder, not a Home Keeper state
        change anyone can act on — the reminder's own created/completed/deleted
        events already say everything observable. Same reasoning as
        ``set_sensor_baseline(silent=True)``.

        The unchanged check is not an optimization detail: a pass runs on every
        edit to the watched list, and most of them settle to exactly what was
        already stored.
        """
        if items == self._shopping_items:
            return False
        self._shopping_items = items
        await self._save()
        return True

    def get_todo_list_items(self) -> dict[str, dict[str, Any]]:
        """The to-do list syncs' bookkeeping (see ``todo_list_sync.py``)."""
        return self._todo_list_items

    def get_todo_lists(self) -> dict[str, dict[str, Any]]:
        """What the sync learned about each synced list, by entity id.

        ``shows_completed`` is true for a list that keeps showing completed items.
        """
        return self._todo_lists

    async def async_set_todo_list_items(
        self,
        items: dict[str, dict[str, Any]],
        lists: dict[str, dict[str, Any]] | None = None,
    ) -> bool:
        """Replace the todo-list-sync bookkeeping; persists only on a real change.

        Fires no event, for the same reason as ``async_set_shopping_items``: this
        records which line on somebody else's to-do list stands for which task on
        which profile, not a Home Keeper state change anyone can act on — the task's
        own created/completed/deleted events already say everything observable.

        The unchanged check is not an optimization detail: a pass runs on every task
        mutation and every edit to a synced list, and most of them settle to
        exactly what was already stored.
        """
        lists = self._todo_lists if lists is None else lists
        if items == self._todo_list_items and lists == self._todo_lists:
            return False
        self._todo_list_items, self._todo_lists = items, lists
        await self._save()
        return True

    def get_task(self, task_id: str) -> dict[str, Any] | None:
        return self._tasks.get(task_id)

    def list_tasks(self) -> list[dict[str, Any]]:
        return list(self._tasks.values())

    # ── mutations ──────────────────────────────────────────────────────────────
    async def add_task(self, data: dict[str, Any]) -> dict[str, Any]:
        """Create and persist a new task; returns the created task dict.

        ``source`` is opaque provenance a caller may attach, but the ``part``,
        ``problem_sensor`` and ``buy`` namespaces are *reserved* — the reconcilers own
        tasks that carry them (and will silently delete a task whose reserved source
        doesn't match a live part/sensor). Reject them here so an external ``add_task``
        can't mint a task that masquerades as reconciler-owned and then vanishes on the
        next reconcile pass. Home Keeper's own reconcilers build such tasks via
        ``models.build_task`` directly, not through this service path.
        """
        source = data.get("source")
        if isinstance(source, dict):
            reserved = {
                TASK_SOURCE_PART,
                TASK_SOURCE_PARTS,
                TASK_SOURCE_PROBLEM_SENSOR,
                TASK_SOURCE_BUY,
            } & set(source)
            if reserved:
                raise models.TaskValidationError(
                    f"source keys {sorted(reserved)} are reserved for Home Keeper's "
                    "own task reconcilers and cannot be set via add_task"
                )
        _refuse_moves(data)
        models.refuse_step_checks(data)
        await self._warm_rule(data)
        task = models.build_task(data, now=dt_util.now(), due_time=self._due_time)
        self._check_template_syntax(task)
        self._tasks[task["id"]] = task
        await self._save()
        _LOGGER.debug("Added task %s (%s)", task["id"], task["name"])
        self._fire(EVENT_TASK_CREATED, self._task_event_data(task))
        return task

    def _check_template_syntax(self, task: dict[str, Any]) -> None:
        """Refuse a ``template``-mode binding whose Jinja does not compile.

        A syntax error can never render, so the task would never become due. Without
        this check the error shows only as a log warning on each state change. A
        template that compiles but fails to render (an unknown name, say) is still
        accepted: that depends on the live state, and the watcher treats it as
        "decides nothing".
        """
        sensor = task.get("sensor")
        if not isinstance(sensor, dict) or sensor.get("mode") != SENSOR_MODE_TEMPLATE:
            return
        # Imported here so the pure unit tests, which stub Home Assistant, can load
        # this module without the template engine.
        from homeassistant.helpers.template import TemplateError

        from . import template_context

        try:
            template_context.ensure_valid(self._hass, str(sensor.get("template") or ""))
        except TemplateError as err:
            raise models.TaskValidationError(
                f"sensor.template is not a valid template: {err}"
            ) from err

    async def _warm_rule(self, data: dict[str, Any]) -> None:
        """Check a new ``rrule`` in an executor, before the event loop builds the task.

        The check of a rule with no date takes seconds. Call this before the task is
        read from ``self._tasks``: an await between that read and the write would let
        a second write come in between and get lost.
        """
        if isinstance(rule := data.get("rrule"), str):
            await self._hass.async_add_executor_job(recurrence.warm_rule, rule)

    async def update_task(
        self, task_id: str, updates: dict[str, Any]
    ) -> dict[str, Any]:
        await self._warm_rule(updates)
        existing = self._tasks.get(task_id)
        if existing is None:
            raise KeyError(task_id)
        _refuse_moves(updates)
        models.refuse_step_checks(updates)
        # The reconciler writes a wear part task's tag from its part, so a change
        # made here would be undone on the next pass without a message.
        if _is_part_owned_tag_update(existing, updates):
            raise models.TaskValidationError(
                "This task is auto-generated from an appliance wear part, and the "
                "part sets its NFC/RFID tag. Set the tag on the part in the "
                "appliance editor."
            )
        if _is_part_owned_name_update(existing, updates):
            raise models.TaskValidationError(
                "This task is auto-generated from an appliance part, and the part "
                "sets its name. Change the part in the appliance editor."
            )
        if updates.get("enabled") and _is_paused_part_task(existing, self._assets):
            raise models.TaskValidationError(
                "This task is off because its appliance part does not need it now. "
                "Set the replacement interval of the part to turn it on again."
            )
        # ``merge_update`` does not read ``source``, so it is merged here (B02-4). A
        # locked ``source`` stays as it is, like any other locked field.
        source_update = updates.get("source")
        managed_by = existing.get("managed_by")
        if isinstance(managed_by, dict) and "source" in (
            managed_by.get("locked_fields") or []
        ):
            source_update = None
        source = models.merge_source(
            existing.get("source"), source_update, reserved=_RESERVED_SOURCE_NAMESPACES
        )
        merged = models.merge_update(
            existing, updates, now=dt_util.now(), due_time=self._due_time
        )
        if source_update:
            merged["source"] = source
        if "sensor" in updates:
            self._check_template_syntax(merged)
        # Mirror the note and the steps of a problem-sensor task into the durable,
        # entity-keyed side-stores, so they outlive the task (the mirror is
        # deleted/recreated as the sensor is excluded or the sync is toggled). Locked
        # fields keep name/schedule owned by the sync, but a user can edit these 2.
        remembered = _remember_problem_task(
            merged, self._problem_notes, self._problem_steps
        )
        self._settle_definition(existing, merged)
        if merged == existing and not remembered:
            # An edit that changes no field writes nothing and announces nothing.
            # Each save writes the whole document (#467 audit, S3).
            return existing
        self._tasks[task_id] = merged
        await self._save()
        # Fire only on a real change; carry which fields moved so automations can react
        # selectively (e.g. a rename vs. a schedule change).
        changed = _changed_fields(existing, merged)
        if changed:
            self._fire(
                EVENT_TASK_UPDATED,
                self._task_event_data(merged, extra={"changed_fields": changed}),
            )
        return merged

    @callback
    def _settle_definition(self, before: dict[str, Any], after: dict[str, Any]) -> bool:
        """Send a due sensor task back to waiting if an edit ended its condition.

        Every writer of a ``sensor`` block calls this between the change and the save,
        with no await, so the watcher never reads an old due date with a new
        condition. It would take that for a reading that went back to normal, and
        Auto-clear would record a completion that nobody made. The task gets no
        completion and no stock change. The coordinator fires
        ``home_keeper_task_overdue_resolved`` on its next refresh. Returns whether the
        task went back to waiting.

        If the reading went back to normal just before the edit, and the watcher did
        not see it yet, the task also waits with no completion. A usage task whose
        ``also_every`` time has passed stays due after any change of its limit.

        A task that a person or an automation triggered stays due. With no reading, the
        check that :func:`due_cause.mark_edited` set waits for the first one.
        """
        if (
            after.get("next_due") is None
            or due_cause.cause_of(after) == due_cause.CAUSE_REQUEST
            or sensor_tasks.definition(before) == sensor_tasks.definition(after)
        ):
            return False
        now = dt_util.now()
        is_met = sensor_watcher.read_condition(self._hass, after, now=now)
        if is_met is None:
            # An import does not go through ``merge_update``, so ask here too.
            due_cause.mark_edited(after, before.get("sensor"), after.get("sensor"))
            return False
        if not sensor_tasks.edit_ends_due(
            before,
            after,
            was_met=sensor_watcher.read_condition(self._hass, before, now=now),
            is_met=is_met,
        ):
            if not is_met and due_cause.cause_of(before) is None:
                # An older version stored no reason, and the old limit was not reached
                # either. So this is probably a request, and no later reading ends it.
                after.pop(due_cause.DUE_CAUSE, None)
            if due_cause.pending_check(after) == due_cause.CHECK_CONDITION:
                due_cause.clear_check(after)
            return False
        due_cause.release(after)
        sensor_watcher.async_forget_edge(self._hass, after["id"])
        _LOGGER.debug("Task %s waits: an edit ended its condition", after["id"])
        return True

    async def set_task_consumable(
        self,
        task_id: str,
        asset_id: str | None,
        part_id: str | None,
        *,
        quantity: float | None = None,
    ) -> dict[str, Any]:
        """Link a task to 1 consumable part, or clear every link.

        The 1-link form of :meth:`set_task_consumables`, kept for the
        ``asset_id``/``part_id`` service fields. A link replaces the whole list, so
        a second call points the task at another part, as it did before a task took
        a list. Pass both ids as ``None`` to clear. ``quantity`` states what this
        task takes of the part; ``None`` keeps the part's own amount.
        """
        if asset_id is None and part_id is None:
            return await self.set_task_consumables(task_id, [])
        return await self.set_task_consumables(
            task_id, [{"asset_id": asset_id, "part_id": part_id, "quantity": quantity}]
        )

    async def set_task_consumables(
        self, task_id: str, links: list[dict[str, Any]]
    ) -> dict[str, Any]:
        """Set the list of consumable parts that a task takes (#493).

        Each link is ``{asset_id, part_id, quantity?}``. A completion of the task
        draws each part's amount off its own ``stock``: the link's ``quantity`` when
        it states one, else the part's per-use amount. Each part fires its own
        low/out-of-stock event when it crosses its reorder threshold, as a wear
        part's replacement does. This is how a user wires any task (a sensor task
        armed by a filter-life entity, a water system with 2 filters) to the parts it
        uses. An empty list clears every link.

        The list replaces the old one. It is **merged into** the task's ``source``
        under the ``parts`` key, and clearing it pops only that key. Another
        integration's namespace on the same task has to survive a user linking or
        unlinking a consumable. The reconciler does not own a linked task, so the
        task stays the user's to edit and delete.

        Raises ``KeyError`` for an unknown task; ``TaskValidationError`` for an
        unknown asset/part, a half-specified link, the same part twice, more than
        ``MAX_CONSUMABLE_LINKS`` links, or a task already owned by another source (a
        reconciler-derived wear-part task, a buy reminder or a synced ``problem``
        sensor). Nothing is written when a link is refused.
        """
        existing = self._tasks.get(task_id)
        if existing is None:
            raise KeyError(task_id)
        _reject_synced_problem(existing, None)
        # A reconciler-derived part task is already bound to its part; re-pointing it by
        # hand would just be undone on the next reconcile. Only a user-owned task (no
        # part source) or an existing manual link may be (re)linked or cleared.
        src = _part_source(existing)
        if src is not None and not src.get("manual"):
            raise models.TaskValidationError(
                "This task is auto-generated from an appliance wear part and is "
                "already linked to it — manage its part in the appliance editor."
            )
        # A buy reminder restocks its part when it is completed. A consumable link
        # on it would make the completion consume stock instead (a part link wins in
        # ``complete_task``), so a buy reminder takes no link.
        if _buy_source(existing) is not None and links:
            raise models.TaskValidationError(
                "A buy reminder restocks its part, so it cannot be linked to a "
                "consumable."
            )
        clean = self._clean_consumable_links(links)

        source = dict(existing.get("source") or {})
        if clean:
            source[TASK_SOURCE_PARTS] = clean
        else:
            source.pop(TASK_SOURCE_PARTS, None)
        if source == (existing.get("source") or {}):
            return existing  # the same links — no-op, no event
        existing["source"] = source or None
        await self._save()
        _LOGGER.debug(
            "Set consumable links for task %s -> %s", task_id, existing.get("source")
        )
        self._fire(
            EVENT_TASK_UPDATED,
            self._task_event_data(existing, extra={"changed_fields": ["source"]}),
        )
        return existing

    def _clean_consumable_links(
        self, links: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        """Validate *links* and give back their stored form, in the given order.

        Raises ``TaskValidationError`` for the first link that is refused.
        """
        if len(links) > MAX_CONSUMABLE_LINKS:
            raise models.TaskValidationError(
                f"a task takes at most {MAX_CONSUMABLE_LINKS} consumables"
            )
        clean: list[dict[str, Any]] = []
        seen: set[tuple[str, str]] = set()
        for raw in links:
            asset_id = raw.get("asset_id")
            part_id = raw.get("part_id")
            if not asset_id or not part_id:
                raise models.TaskValidationError(
                    "linking a consumable needs both asset_id and part_id"
                )
            asset = self._assets.get(asset_id)
            if asset is None:
                raise models.TaskValidationError(f"unknown asset: {asset_id!r}")
            if assets.find_part(asset, part_id) is None:
                raise models.TaskValidationError(
                    f"asset {asset_id!r} has no part {part_id!r}"
                )
            if (asset_id, part_id) in seen:
                raise models.TaskValidationError(
                    f"the part {part_id!r} is in the list twice"
                )
            seen.add((asset_id, part_id))
            link: dict[str, Any] = {"asset_id": asset_id, "part_id": part_id}
            try:
                amount = assets.normalize_link_quantity(raw.get("quantity"))
            except assets.AssetValidationError as err:
                raise models.TaskValidationError(str(err)) from err
            if amount is not None:
                link["quantity"] = amount
            clean.append(link)
        return clean

    async def trigger_task(
        self,
        task_id: str,
        *,
        origin: str | None = None,
        cause: str = due_cause.CAUSE_REQUEST,
    ) -> dict[str, Any]:
        """Arm a condition-driven (``triggered``) or sensor-based task so it's due-now.

        Sets ``next_due`` to now, moving the task from dormant to active. This is the
        owner-facing counterpart to ``complete_task`` (which clears it back to
        dormant): an integration calls it when the condition it monitors becomes true
        again (e.g. a battery drops low after a prior replacement), and the sensor-task
        watcher calls it when a bound reading meets the task's condition. Idempotent:
        an armed task keeps its due date (``lifecycle.arm``), so a repeated trigger
        does not announce the task as overdue again. The triggered event fires for each
        call. Only valid for ``triggered`` / ``sensor`` tasks; rejects others so callers
        don't accidentally strand a scheduled task on a fixed due date.

        *cause* is why the task is due (:mod:`due_cause`). The watcher and the use
        count pass ``limit``. Every other caller asks for the task, so an edit of its
        limit does not take the due date away, also when the limit made it due first.
        """
        existing = self._tasks.get(task_id)
        if existing is None:
            raise KeyError(task_id)
        if not lifecycle.allows(existing, lifecycle.TRIGGER):
            raise models.TaskValidationError(
                "trigger_task is only valid for triggered or sensor-based tasks"
            )
        _reject_synced_problem(existing, origin)
        armed = lifecycle.arm(existing, now=dt_util.now())
        if armed or (
            cause == due_cause.CAUSE_REQUEST and due_cause.cause_of(existing) != cause
        ):
            due_cause.set_cause(existing, cause)
            await self._save()
        _LOGGER.debug("Triggered task %s (due %s)", task_id, existing["next_due"])
        self._fire(EVENT_TASK_TRIGGERED, self._task_event_data(existing))
        return existing

    async def release_task(self, task_id: str) -> None:
        """Make a due task dormant with no completion: its limit is not reached.

        An edit or a correction took the reason of the due date away, so there is
        nothing to do and nothing was done. Fires ``home_keeper_task_updated`` with
        ``changed_fields: ["next_due"]``. The coordinator then sees the task leave the
        overdue state, and it fires ``home_keeper_task_overdue_resolved``.
        """
        task = self._tasks.get(task_id)
        if task is None or not task.get("next_due"):
            return
        due_cause.release(task)
        await self._save()
        _LOGGER.debug("Task %s is no longer due under its limit", task_id)
        self._fire(
            EVENT_TASK_UPDATED,
            self._task_event_data(task, extra={"changed_fields": ["next_due"]}),
        )

    async def confirm_due(self, task_id: str) -> None:
        """Take the pending check off a task that stays due under its edited limit."""
        task = self._tasks.get(task_id)
        if task is not None and due_cause.clear_check(task):
            await self._save()

    async def snooze_task(
        self, task_id: str, until: Any, *, origin: str | None = None
    ) -> dict[str, Any]:
        """Push a task's ``next_due`` to *until* without recording a completion.

        "Remind me later": unlike :meth:`complete_task` this advances *only*
        ``next_due`` — recurrence, ``last_completed`` and the completion history are
        untouched — so the schedule isn't advanced, just deferred. Because
        ``next_due`` changes, the coordinator re-arms the edge-triggered
        overdue/due-soon events for the new date (a fresh reminder fires when the
        snooze lapses). *until* is a timezone-aware datetime (the caller computes it
        from the requested duration). Rejects a **dormant** task
        (``next_due is None``) — there's no due date to defer.
        Fires ``home_keeper_task_snoozed``.

        Unlike ``complete_task``/``skip_task`` this **accepts a synced problem-sensor
        task**. Those reject the other two because both assert the problem is dealt
        with, which only the originating integration can decide. Snooze asserts
        nothing of the sort: it defers the reminder and leaves the problem standing.
        It also survives the sync — ``problem_tasks.reconcile_problem_tasks`` reads
        armed as ``next_due is not None``, so a snoozed mirror stays armed while its
        sensor is bad and still auto-clears when the sensor returns to OK. Without it
        a walk notification had no button that could move such a task on, so it was
        left out of walks entirely (#248).
        """
        existing = self._tasks.get(task_id)
        if existing is None:
            raise KeyError(task_id)
        if not lifecycle.allows(existing, lifecycle.SNOOZE):
            # A dormant task (a completed one-off, or a condition/sensor task not yet
            # armed) has no due date to defer; snoozing it would silently re-arm
            # something that was intentionally off every time surface.
            raise models.TaskValidationError(
                "This task is dormant (no due date) — snooze only defers a task that "
                "is currently scheduled. Re-arm it instead (undo a completion, or wait "
                "for its condition/sensor)."
            )
        now = dt_util.now()
        _check_moment(until, "until", tz=now.tzinfo)
        if existing.get("recurrence_type") == recurrence.REC_FLOATING:
            # With a set due time, a snooze lands on the first set time at or after
            # *until*, so it never ends earlier than the user asked (#438).
            until = recurrence.snap_to_due_time(
                dt_util.as_local(until), self._due_time, round_up=True
            )
        # ``defer`` also keeps the grid occurrence of a fixed task, so a later Done
        # moves the schedule past it (B07-5).
        recurrence.defer(existing, until, now=now)
        await self._save()
        _LOGGER.debug("Snoozed task %s until %s", task_id, existing["next_due"])
        self._fire(
            EVENT_TASK_SNOOZED,
            self._task_event_data(
                existing,
                extra={"snoozed_until": existing["next_due"], "origin": origin},
            ),
        )
        return existing

    async def move_occurrence(
        self,
        task_id: str,
        occurrence: datetime,
        to: datetime,
        *,
        origin: str | None = None,
    ) -> dict[str, Any]:
        """Move one date of a fixed task's schedule to *to*, or undo a move.

        *occurrence* is the date on the rule, or the current date of a move (what a
        calendar shows). Moving it back to its own date undoes the move. The other
        dates do not change. ``next_due`` is recomputed only when the date the task
        shows is the one that moved, so a snooze keeps its date.

        Fires ``home_keeper_task_occurrence_moved``. Like ``snooze_task`` this is a
        usage action, not an edit of the task, so a managed task's locked fields do
        not stop it: the rule itself does not change.
        """
        existing = self._tasks.get(task_id)
        if existing is None:
            raise KeyError(task_id)
        if not lifecycle.allows(existing, lifecycle.MOVE_OCCURRENCE):
            raise models.TaskValidationError(
                "Only a task on a fixed schedule has dates to move. Snooze a task of "
                "another kind instead."
            )
        now = dt_util.now()
        _check_moment(occurrence, "occurrence", tz=now.tzinfo)
        _check_moment(to, "to", tz=now.tzinfo)
        try:
            _, original, previous_to = recurrence.move_occurrence(
                existing, occurrence, to, now=now
            )
        except ValueError as err:
            raise models.TaskValidationError(str(err)) from err
        if to.tzinfo is None:
            to = to.replace(tzinfo=original.tzinfo)
        if previous_to is None and to == original:
            # Moving an unmoved date to itself changes nothing; say nothing.
            return existing
        await self._save()
        _LOGGER.debug("Moved occurrence %s of task %s to %s", original, task_id, to)
        self._fire(
            EVENT_TASK_OCCURRENCE_MOVED,
            self._task_event_data(
                existing,
                extra=events.occurrence_moved_extra(
                    original.isoformat(),
                    to.isoformat(),
                    previous_to.isoformat() if previous_to else None,
                    origin=origin,
                ),
            ),
        )
        return existing

    async def set_due_today(
        self, task_id: str, *, origin: str | None = None
    ) -> dict[str, Any]:
        """Move a task's ``next_due`` to now, whatever its periodic schedule says.

        The mirror image of :meth:`snooze_task`: "I want to do this today, not on its
        usual date." Like snooze, this touches *only* ``next_due`` — recurrence,
        ``last_completed`` and the completion history are untouched, so no completion
        is recorded and the recurrence rule is unchanged. Because ``next_due``
        changes, the coordinator re-arms the edge-triggered overdue/due-soon events
        for the new (immediate) date. Rejects a **dormant** task
        (``next_due is None``) — there's no scheduled due date to move.
        Fires ``home_keeper_task_due_today_set``.

        It does **not** promise the later schedule is unaffected, and snooze does not
        either. A floating task measures from its last completion, so completing it
        on the earlier date starts the next interval from there: the schedule shifts
        earlier, permanently, which is the point of asking for it today.

        Like ``snooze_task`` (and unlike ``complete_task``/``skip_task``), this
        **accepts a synced problem-sensor task**: it asserts nothing about the
        problem being resolved, only that the reminder should land now rather than
        on its own schedule, so it survives the sync the same way a snooze does.

        The panel and the card withhold the action on a task that is already due or
        overdue (see ``deferVerbs``). The store keeps the date of an overdue task as
        it is: the task is due already. A move to now made the next refresh read a
        new overdue crossing, and sent a second overdue push for the same task. That
        call saves nothing and fires no event.
        """
        existing = self._tasks.get(task_id)
        if existing is None:
            raise KeyError(task_id)
        if not lifecycle.allows(existing, lifecycle.DUE_TODAY):
            # A dormant task (a completed one-off, or a condition/sensor task not yet
            # armed) has no scheduled due date to move; see snooze_task's identical
            # guard, which this mirrors.
            raise models.TaskValidationError(
                "This task is dormant (no due date) — due today only moves a task "
                "that is currently scheduled. Re-arm it instead (undo a "
                "completion, or wait for its condition/sensor)."
            )
        now = dt_util.now()
        if recurrence.is_overdue(existing, now=now):
            return existing
        recurrence.defer(existing, now, now=now)
        await self._save()
        _LOGGER.debug("Set task %s due now (%s)", task_id, existing["next_due"])
        self._fire(
            EVENT_TASK_DUE_TODAY_SET,
            self._task_event_data(existing, extra={"origin": origin}),
        )
        return existing

    async def skip_task(
        self,
        task_id: str,
        *,
        origin: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Advance a task to its next occurrence with **no** completion recorded.

        "Skip this one": delegates the (pure) recurrence math to
        :func:`recurrence.skip_occurrence` — floating jumps a fresh interval, fixed
        advances one scheduled occurrence, and one-off/triggered/sensor go dormant.
        ``completions`` and ``last_completed`` are untouched, so a skip never counts
        as a completion anywhere; the skip itself is logged in ``skips`` with the
        optional *metadata* (``note``/``who``, plus ``reading`` for a meter task).
        Rejects a synced problem-sensor task, and a ``completion_blocked`` task
        unless the owner's origin comes with it. Fires
        ``home_keeper_task_skipped``.

        For a **usage** sensor task it also resets the meter, exactly as a completion
        does: skipping "every 5,000 miles" starts the next 5,000 from the reading the
        skip was taken at. Without that the task would re-arm on the next watcher tick
        — ``evaluate_usage`` would still see the old baseline exceeded — which made
        skipping a meter task a no-op that bounced straight back (#268).
        """
        existing = self._tasks.get(task_id)
        if existing is None:
            raise KeyError(task_id)
        _reject_synced_problem(existing, origin)
        # A skip sends the armed task dormant, so it dismisses the condition too.
        _reject_completion_blocked(existing, origin)
        now = dt_util.now()
        records_reading = models.task_records_reading(existing)
        # A skip entry keeps only the skip fields (B03-5). ``cost`` and ``photo`` are
        # completion fields, and ``update_skip`` cannot clear them from a skip.
        clean_metadata = {
            key: value
            for key, value in models.normalize_completion_metadata(
                metadata, allow_reading=records_reading
            ).items()
            if key in SKIP_ENTRY_FIELDS
        }
        # Same resolution order as ``complete_task``: the caller's number wins (a skip
        # logged for an earlier moment carries the reading the user typed for it),
        # otherwise read the bound entity now. The same figure anchors the meter below,
        # so the history row and the progress bar can't disagree.
        reading: float | None = clean_metadata.get("reading")
        if records_reading and reading is None:
            reading = sensor_watcher.read_sensor_value(
                self._hass, sensor_tasks.sensor_config(existing)
            )
            if reading is not None:
                clean_metadata["reading"] = reading
        updated = recurrence.skip_occurrence(
            dict(existing), now=now, metadata=clean_metadata, due_time=self._due_time
        )
        # Record the baseline this skip is about to replace *on the skip*, before the
        # reset below overwrites it, so deleting the skip restores the meter progress
        # the user had (see ``delete_skip``). Mirrors ``complete_task``.
        self._stamp_meter_start(updated, now, entries="skips")
        self._reset_usage_baseline(updated, reading)
        steps.clear_for_next_time(
            updated, now.isoformat(), before=existing, log="skips"
        )
        self._tasks[task_id] = updated
        await self._save()
        _LOGGER.debug("Skipped task %s; next due %s", task_id, updated.get("next_due"))
        self._fire(
            EVENT_TASK_SKIPPED,
            self._task_event_data(
                updated, extra={"ts": now.isoformat(), "origin": origin}
            ),
        )
        return updated

    async def check_step(
        self, task_id: str, step_id: str, done: bool, *, origin: str | None = None
    ) -> dict[str, Any]:
        """Set 1 step of a task to *done* or not done (#658). Return the task.

        For a step with sub-steps, the call sets each sub-step, in 1 save with 1 event.
        The call never sends the list, so 2 people can check off steps of 1 task at the
        same time. There is no ``await`` between the read and the write. A call that
        changes nothing saves nothing and fires nothing.

        Any user can check off a step, as any user can complete a task. The last step
        does not complete the task. Raises ``KeyError`` for an unknown task or step.
        """
        existing = self._tasks.get(task_id)
        if existing is None:
            raise KeyError(task_id)
        updated = dict(existing)
        if not steps.check(updated, step_id, done):
            return existing
        self._tasks[task_id] = updated
        # Built before the save, so that the counts are those of this change.
        extra = events.step_checked_extra(
            steps.find_step(updated, step_id) or {},
            steps.step_counts(updated),
            origin=origin,
        )
        await self._save()
        self._fire(EVENT_TASK_STEP_CHECKED, self._task_event_data(updated, extra=extra))
        return updated

    async def set_sensor_baseline(
        self, task_id: str, baseline: float, *, silent: bool = True
    ) -> dict[str, Any]:
        """Stamp a usage sensor task's meter ``baseline``.

        Called by the sensor watcher to anchor a fresh usage task to its first live
        reading and to re-anchor after a meter reset. That is internal state, not a
        user action, so it persists without firing a lifecycle event (mirroring the
        wear-part reconcile edits) — hence ``silent`` defaulting to true.

        The ``set_task_meter`` service passes ``silent=False``: re-anchoring a meter by
        hand *is* a user action ("I serviced this last month, start counting from
        there"), so it fires ``home_keeper_task_updated`` like any other edit.
        A no-op for a non-sensor task or an unchanged value.

        Rejects NaN and infinity with ``TaskValidationError`` (B02-8), as
        ``models`` does for every other stored number.
        """
        task = self._tasks.get(task_id)
        if task is None:
            raise KeyError(task_id)
        baseline = models._finite_float(baseline, "sensor.baseline")
        cfg = task.get("sensor")
        if not isinstance(cfg, dict):
            return task
        if cfg.get("baseline") != baseline:
            if not silent:
                due_cause.mark_edited(task, cfg, {**cfg, "baseline": baseline})
            cfg["baseline"] = baseline
            await self._save()
            _LOGGER.debug("Set usage baseline for task %s -> %s", task_id, baseline)
            if not silent:
                self._fire(
                    EVENT_TASK_UPDATED,
                    self._task_event_data(task, extra={"changed_fields": ["sensor"]}),
                )
        return task

    async def delete_task(self, task_id: str, *, force: bool = False) -> None:
        task = self._tasks.get(task_id)
        if task is not None:
            _check_deletable(self._hass, task, force=force)
        if task_id in self._tasks:
            removed = self._tasks[task_id]
            self._archive_task_history(removed)
            del self._tasks[task_id]
            await self._save()
            self._fire(EVENT_TASK_DELETED, self._task_event_data(removed))

    async def delete_tasks(self, task_ids: Collection[str]) -> list[dict[str, Any]]:
        """Delete several tasks with one save (X08-2).

        The bulk twin of :meth:`delete_task` for the one-off purge. Each save writes
        the whole document, so one save per task made a large purge write the file
        once for each task. A task that :meth:`delete_task` would refuse, or that is
        gone, is skipped, and the others still go. Each deleted task fires its own
        ``task_deleted`` event after the save. Returns the deleted tasks.
        """
        removed: list[dict[str, Any]] = []
        for task_id in task_ids:
            task = self._tasks.get(task_id)
            if task is None:
                continue
            try:
                _check_deletable(self._hass, task, force=False)
            except models.TaskValidationError as err:
                _LOGGER.debug("Skipping delete of task %s: %s", task_id, err)
                continue
            self._archive_task_history(task)
            del self._tasks[task_id]
            removed.append(task)
        if removed:
            await self._save()
            for task in removed:
                self._fire(EVENT_TASK_DELETED, self._task_event_data(task))
        return removed

    async def delete_orphaned_tasks(self) -> list[dict[str, Any]]:
        """Delete every managed task whose owning integration is gone, in one save.

        The bulk twin of :meth:`delete_task` behind the panel's "Remove orphaned
        tasks" (X08-1). "Orphaned" is :meth:`managed_task_orphaned`, the same rule a
        single delete uses to lift deletion protection. A task that a single delete
        would refuse (a wear-part or buy task) is left in place, and the others still
        go. Each deleted task fires its own ``task_deleted`` event after the one save.
        Returns the deleted tasks, so the caller can reload the entry once if any of
        them owned per-task entities.
        """
        removed: list[dict[str, Any]] = []
        for task_id, task in list(self._tasks.items()):
            if not self.managed_task_orphaned(task):
                continue
            try:
                _check_deletable(self._hass, task, force=False)
            except models.TaskValidationError:
                continue
            self._archive_task_history(task)
            del self._tasks[task_id]
            removed.append(task)
        if removed:
            await self._save()
            for task in removed:
                self._fire(EVENT_TASK_DELETED, self._task_event_data(task))
        return removed

    def managed_task_orphaned(self, task: dict[str, Any]) -> bool:
        """Whether a managed task's owner is gone (:func:`_owner_gone`)."""
        return _owner_gone(self._hass, task)

    def _archive_task_history(self, task: dict[str, Any]) -> None:
        """Preserve a deleted task's completion history on its appliance, if any.

        Reference-counting retention: a task's history outlives the task only while
        an appliance still references it. A standalone task's history is dropped
        with it (``find_archiving_asset`` returns None). Mutates the asset in place;
        the caller persists via ``_save``.
        """
        asset = assets.find_archiving_asset(self._assets, task)
        if asset is None:
            return
        entry = assets.build_archived_history(
            task, archived_at=dt_util.now().isoformat()
        )
        assets.append_task_history(asset, entry)

    async def detach_tasks_from_device(self, device_id: str) -> list[str]:
        """Clear ``device_id`` on every task pointing at *device_id*.

        Used when a virtual asset device is deleted: its tasks fall back to being
        standalone rather than dangling against a now-removed device. Returns the
        ids of the tasks that changed (so the caller can decide whether the
        per-task entity set needs rebuilding).
        """
        changed: list[str] = []
        for tid, task in self._tasks.items():
            if task.get("device_id") == device_id:
                task["device_id"] = None
                changed.append(tid)
        if changed:
            await self._save()
            for tid in changed:
                self._fire(
                    EVENT_TASK_UPDATED,
                    self._task_event_data(
                        self._tasks[tid], extra={"changed_fields": ["device_id"]}
                    ),
                )
        return changed

    # ── asset reads ────────────────────────────────────────────────────────────
    def get_assets(self) -> dict[str, dict[str, Any]]:
        """Return the full asset map (id -> asset dict)."""
        return self._assets

    def get_asset(self, asset_id: str) -> dict[str, Any] | None:
        return self._assets.get(asset_id)

    def list_assets(self) -> list[dict[str, Any]]:
        return list(self._assets.values())

    # ── asset mutations ────────────────────────────────────────────────────────
    async def add_asset(self, data: dict[str, Any]) -> dict[str, Any]:
        """Create and persist a new asset; returns the created asset dict."""
        self._validate_parent(None, data.get("parent_asset_id"))
        asset = assets.build_asset(data, now=dt_util.now())
        after = {**self._assets, asset["id"]: asset}
        assets.check_stock_sources(after, asset)
        sent = data.get("parts") or []
        assets.check_shared_amounts(self._assets, after, asset["id"], sent, {})
        self._assets[asset["id"]] = asset
        await self._save()
        _LOGGER.debug("Added asset %s (%s)", asset["id"], asset.get("name"))
        self._fire(EVENT_ASSET_CREATED, events.asset_event_data(asset))
        return asset

    async def update_asset(
        self, asset_id: str, updates: dict[str, Any]
    ) -> dict[str, Any]:
        existing = self._assets.get(asset_id)
        if existing is None:
            raise KeyError(asset_id)
        prospective_parent = updates.get(
            "parent_asset_id", existing.get("parent_asset_id")
        )
        self._validate_parent(
            asset_id,
            prospective_parent,
            check_kind=prospective_parent != existing.get("parent_asset_id"),
        )
        now = dt_util.now()
        merged = assets.merge_update(existing, updates, now=now)
        if merged == existing:
            # An edit that changes no field writes nothing and announces nothing
            # (#467 audit, R2). Nothing moved, so no part task moves.
            return existing
        after = {**self._assets, asset_id: merged}
        kept = {part["id"] for part in merged["parts"]}
        gone = [p for p in existing.get("parts") or [] if p["id"] not in kept]
        assets.refuse_used_stock(after, merged, gone)
        assets.check_stock_sources(after, merged)
        assets.check_shared_amounts(
            self._assets,
            after,
            asset_id,
            updates.get("parts") or [],
            _own_amounts(self._tasks.values()),
        )
        moved = assets.parts_with_new_unit(self._assets, after)
        resized = assets.drop_old_amounts(self._assets, after, moved)
        merged = resized.pop(asset_id, merged)
        units = assets.parts_with_new_unit(self._assets, after, linked=True)
        stocks = _old_stocks(units, self._assets, self._tasks.values())
        others = self._apply_old_amounts(resized, moved, stocks)
        self._assets[asset_id] = merged
        # An edit of a wear part's "Last replaced" date moves its task (B09-3).
        reanchored = _reanchor_edited_parts(existing, merged, self._tasks, now=now)
        self._tasks.update(reanchored)
        resumed = self._resume_part_tasks(existing, merged)
        # A raised limit clears the task that the old limit made due.
        cleared = _clear_unreached_limits(existing, merged, self._tasks, now=now)
        self._tasks.update(cleared)
        await self._save()
        await self._delete_dropped_part_files(
            asset_id, existing.get("parts"), merged.get("parts")
        )
        self._fire_reanchored(reanchored)
        for event_type, data in resumed:
            self._fire(event_type, data)
        self._fire_cleared(cleared)
        changed = _changed_fields(existing, merged)
        if changed:
            self._fire(
                EVENT_ASSET_UPDATED,
                events.asset_event_data(merged, extra={"changed_fields": changed}),
            )
        self._emit_stock_crossings(existing, merged)
        for event_type, data in others:
            self._fire(event_type, data)
        return merged

    def _apply_old_amounts(
        self,
        resized: dict[str, dict[str, Any]],
        moved: Container[tuple[str, str]],
        stocks: Mapping[tuple[str, str], bool],
        written: Container[str] = (),
    ) -> list[tuple[str, dict[str, Any]]]:
        """Put in the appliances and the tasks that lose an amount in an old unit.

        *resized* is ``assets.drop_old_amounts``, and *stocks* is
        ``reconcile.old_stocks``, for the completions of before the change. The caller
        writes the tasks in *written* itself. Returns the events to fire after the save.
        """
        self._assets.update(resized)
        rest = {k: v for k, v in self._tasks.items() if k not in written}
        self._tasks.update(forgot := _forget_old_stock(rest, stocks))
        tasks = _drop_old_amounts({**rest, **forgot}, moved)
        self._tasks.update(tasks)
        pairs = [
            (
                EVENT_ASSET_UPDATED,
                events.asset_event_data(asset, extra={"changed_fields": ["parts"]}),
            )
            for asset in resized.values()
        ]
        for task in tasks.values():
            data = self._task_event_data(task, extra={"changed_fields": ["source"]})
            pairs.append((EVENT_TASK_UPDATED, data))
        return pairs

    def _fire_reanchored(self, reanchored: dict[str, dict[str, Any]]) -> None:
        """Announce each task that an edit of its part's replacement date moved."""
        for task in reanchored.values():
            self._fire(
                EVENT_TASK_UPDATED,
                self._task_event_data(
                    task, extra={"changed_fields": ["last_completed", "next_due"]}
                ),
            )

    def _resume_part_tasks(
        self, before: dict[str, Any], after: dict[str, Any]
    ) -> list[tuple[str, dict[str, Any]]]:
        """Enable the paused wear tasks that this edit of an appliance needs again.

        Every writer of ``parts`` calls this before its save, and fires the returned
        ``(event type, data)`` pairs after it.
        """
        resumed = _resume_part_tasks(before, after, self._tasks, now=dt_util.now())
        pairs = []
        for task_id, task in resumed.items():
            was_due = self._tasks[task_id].get("next_due") is not None
            fields = ["enabled"]
            if was_due and task.get("next_due") is None:
                fields.append("next_due")
            data = self._task_event_data(task, extra={"changed_fields": fields})
            pairs.append((EVENT_TASK_UPDATED, data))
        self._tasks.update(resumed)
        return pairs

    def _fire_cleared(self, cleared: dict[str, dict[str, Any]]) -> None:
        """Announce each task that an edit of its part's limits made dormant.

        The coordinator then fires ``home_keeper_task_overdue_resolved`` for a task
        that was overdue. This event gives that one its caller.
        """
        for task in cleared.values():
            self._fire(
                EVENT_TASK_UPDATED,
                self._task_event_data(task, extra={"changed_fields": ["next_due"]}),
            )

    async def async_import_records(
        self,
        *,
        assets_to_write: list[tuple[str, dict[str, Any], bool]],
        tasks_to_write: list[tuple[str, dict[str, Any], bool]],
        new_units: NewUnits = ({}, {}),
    ) -> NewUnits:
        """Write a planned import: fully built records, under ids chosen for them.

        The import path needs two things the ordinary CRUD methods cannot give it.
        It needs to write a record under a *stated* id — ``build_task`` and
        ``build_asset`` mint their own, and a restore that re-minted them would hand
        every task new entities and orphan every automation pointing at the old ones.
        And it needs a task to arrive with its history already on it: ``transfer``
        folds a decade of completions in before the record gets here, so exactly one
        created/updated event fires per record rather than one per completion. A
        backfill is a record of a decade, not a decade of things happening now, and
        firing each one would replay through notifications and to-do sync as if it
        were.

        Everything else is unchanged. This is still the ``store`` chokepoint: one
        save for the whole batch, and the same ``home_keeper_*_created`` /
        ``_updated`` events every other write path fires, so an import is as
        observable as a panel edit. The plan is validated in full before any of it
        reaches here (``transfer.plan_import``), which is what lets the batch be
        applied without a half-written store on the way.

        Each entry is ``(record_id, record, is_new)``. Appliances are written first
        because a task points at an appliance's device.

        Returns the parts that got a new unit (``assets.parts_with_new_unit``) and the
        stocks whose unit is new (``reconcile.old_stocks``). A caller that writes the
        tasks in a second call gives them back as *new_units*: its plan can be older
        than the units.
        """
        events_to_fire: list[tuple[str, dict[str, Any]]] = []
        stored = dict(self._assets)
        # (asset_id, parts before, parts after) for each appliance the import merged
        # into, so the files of parts it removed are deleted after the save (B06-3).
        replaced_parts: list[tuple[str, Any, Any]] = []
        # The appliance before and after, for a changed "Last replaced" (B09-3).
        merged_assets: list[tuple[dict[str, Any], dict[str, Any]]] = []
        for asset_id, record, is_new in assets_to_write:
            existing = self._assets.get(asset_id)
            self._assets[asset_id] = record
            if existing is not None:
                replaced_parts.append(
                    (asset_id, existing.get("parts"), record.get("parts"))
                )
                merged_assets.append((existing, record))
            if is_new or existing is None:
                events_to_fire.append(
                    (EVENT_ASSET_CREATED, events.asset_event_data(record))
                )
            elif changed := _changed_fields(existing, record):
                events_to_fire.append(
                    (
                        EVENT_ASSET_UPDATED,
                        events.asset_event_data(
                            record, extra={"changed_fields": changed}
                        ),
                    )
                )
        # The plan settled the amounts of each record in the file. Here are the others.
        written = {asset_id for asset_id, _record, _new in assets_to_write}
        moved = assets.parts_with_new_unit(stored, self._assets)
        resized = assets.drop_old_amounts(stored, self._assets, moved)
        others = {k: v for k, v in resized.items() if k not in written}
        units = assets.parts_with_new_unit(stored, self._assets, linked=True)
        stocks = _old_stocks(units, stored, self._tasks.values())
        # A file has no links and no stock records, so a planned task still has those of
        # the store. They are in the old unit.
        planned = {task_id: record for task_id, record, _new in tasks_to_write}
        events_to_fire.extend(self._apply_old_amounts(others, moved, stocks, planned))
        planned |= _forget_old_stock(planned, new_units[1] | stocks)
        planned |= _drop_old_amounts(planned, new_units[0] | moved)
        for task_id, _record, is_new in tasks_to_write:
            record = planned[task_id]
            existing = self._tasks.get(task_id)
            if existing is not None:
                self._settle_definition(existing, record)
            self._tasks[task_id] = record
            if is_new or existing is None:
                events_to_fire.append(
                    (EVENT_TASK_CREATED, self._task_event_data(record))
                )
            else:
                # ``_changed_fields`` ignores the history on purpose — a reschedule
                # must not read as an edit. For an import the history often *is* the
                # change (backfilling years onto a task that already exists), so name
                # it explicitly rather than letting the one event nobody else fires
                # go unfired.
                changed = _changed_fields(existing, record)
                for log in ("completions", "skips"):
                    if len(record.get(log, [])) != len(existing.get(log, [])):
                        changed = sorted({*changed, log})
                if changed:
                    events_to_fire.append(
                        (
                            EVENT_TASK_UPDATED,
                            self._task_event_data(
                                record, extra={"changed_fields": changed}
                            ),
                        )
                    )
        # A task the import wrote carries its own schedule; only a task it left
        # alone follows its appliance's changed "Last replaced" date (B09-3).
        imported_task_ids = {task_id for task_id, _record, _new in tasks_to_write}
        untouched = {
            tid: task
            for tid, task in self._tasks.items()
            if tid not in imported_task_ids
        }
        now = dt_util.now()
        cleared: dict[str, dict[str, Any]] = {}
        for before, after in merged_assets:
            reanchored = _reanchor_edited_parts(before, after, untouched, now=now)
            self._tasks.update(reanchored)
            untouched.update(reanchored)
            for task in reanchored.values():
                events_to_fire.append(
                    (
                        EVENT_TASK_UPDATED,
                        self._task_event_data(
                            task,
                            extra={"changed_fields": ["last_completed", "next_due"]},
                        ),
                    )
                )
            events_to_fire.extend(self._resume_part_tasks(before, after))
            limits_cleared = _clear_unreached_limits(before, after, untouched, now=now)
            self._tasks.update(limits_cleared)
            cleared.update(limits_cleared)
        await self._save()
        for asset_id, parts_before, parts_after in replaced_parts:
            await self._delete_dropped_part_files(asset_id, parts_before, parts_after)
        _LOGGER.debug(
            "Imported %d appliances and %d tasks",
            len(assets_to_write),
            len(tasks_to_write),
        )
        # Fire only once the batch is on disk: a listener that reads the store back
        # (the to-do sync does) must not see a half-applied import.
        for event_type, data in events_to_fire:
            self._fire(event_type, data)
        self._fire_cleared(cleared)
        return moved, stocks

    async def _mutate_task_photos(self, task_id: str, op: _AssetOp) -> Any:
        """Run *op* against a task's photos, then save and fire ``task_updated``.

        The task twin of :meth:`_mutate_asset`. *op* raises ``KeyError`` for a
        photo it cannot find. :data:`_UNCHANGED` hands the task back with no save
        and no event.
        """
        task = self._tasks.get(task_id)
        if task is None:
            raise KeyError(task_id)
        result = await op(task)
        if result is _UNCHANGED:
            return task
        await self._save()
        self._fire(
            EVENT_TASK_UPDATED,
            self._task_event_data(task, extra={"changed_fields": ["photos"]}),
        )
        return result

    async def add_task_photo(
        self, task_id: str, photo: dict[str, Any]
    ) -> dict[str, Any]:
        """Add an uploaded photo to a task; return the stored entry.

        Only the upload view calls this, after the file is on disk. Raises
        ``KeyError`` for an unknown task and ``TaskValidationError`` for a full list
        or a bad entry.
        """

        async def append(task: dict[str, Any]) -> dict[str, Any]:
            return task_photos.append_photo(
                task, photo, created=dt_util.now().isoformat()
            )

        return await self._mutate_task_photos(task_id, append)

    async def remove_task_photo(self, task_id: str, photo_id: str) -> dict[str, Any]:
        """Remove a photo from a task and delete its files; return the task.

        Raises ``KeyError`` for an unknown task or photo. The save comes before the
        file delete. If the delete does not finish, a file stays on disk with no
        record, and the setup sweep removes it. The other order can leave a record
        whose file is gone.
        """
        removed: list[dict[str, Any]] = []

        async def remove(task: dict[str, Any]) -> dict[str, Any]:
            photo = task_photos.remove_photo(task, photo_id)
            if photo is None:
                raise KeyError(photo_id)
            removed.append(photo)
            return task

        task = await self._mutate_task_photos(task_id, remove)
        from . import manuals  # lazy: manuals -> devices would cycle at load

        await manuals.async_delete_task_photo(
            self._hass, task_id, photo_id, removed[0]["filename"]
        )
        return task

    async def set_task_photo_cover(self, task_id: str, photo_id: str) -> dict[str, Any]:
        """Make a photo the cover (the first photo) of a task; return the task.

        Raises ``KeyError`` for an unknown task or photo. A photo that is already
        the cover saves nothing and fires nothing.
        """

        async def cover(task: dict[str, Any]) -> Any:
            return task if task_photos.make_cover(task, photo_id) else _UNCHANGED

        return await self._mutate_task_photos(task_id, cover)

    async def _mutate_asset(
        self, asset_id: str, op: _AssetOp, *, changed_field: str
    ) -> Any:
        """Run *op* against an asset, then persist and announce the change.

        The documents/part-file editors all share one shape: find the asset (or
        ``KeyError`` on its id), hand it to an ``assets`` helper, save, and fire
        ``home_keeper_asset_updated`` naming the field that changed. *op* owns the
        middle — raising ``KeyError`` itself for a sub-record it can't find, and
        returning what its own caller returns (an entry, or the asset). Returning
        :data:`_UNCHANGED` hands the asset back with no save and no event.
        """
        asset = self._assets.get(asset_id)
        if asset is None:
            raise KeyError(asset_id)
        result = await op(asset)
        if result is _UNCHANGED:
            return asset
        await self._save()
        self._fire(
            EVENT_ASSET_UPDATED,
            events.asset_event_data(asset, extra={"changed_fields": [changed_field]}),
        )
        return result

    async def add_asset_document(
        self, asset_id: str, document: dict[str, Any]
    ) -> dict[str, Any]:
        """Attach a document (link or uploaded file) to an asset; return the entry.

        Stamps ``created`` (this is the clock-aware chokepoint; ``assets`` is HA-free)
        and fires ``home_keeper_asset_updated`` with ``changed_fields=["documents"]``.
        Raises ``KeyError`` for an unknown asset and ``AssetValidationError`` for an
        invalid document.
        """

        async def append(asset: dict[str, Any]) -> dict[str, Any]:
            return assets.append_document(
                asset, document, created=dt_util.now().isoformat()
            )

        return await self._mutate_asset(asset_id, append, changed_field="documents")

    async def remove_asset_document(
        self, asset_id: str, document_id: str
    ) -> dict[str, Any]:
        """Detach a document from an asset; delete its on-disk blob if it was a file.

        Returns the updated asset. Raises ``KeyError`` for an unknown asset or
        document. Fires ``home_keeper_asset_updated`` with documents in changed_fields.
        """

        async def remove(asset: dict[str, Any]) -> dict[str, Any]:
            from . import manuals  # lazy: manuals -> devices would cycle at load

            removed = assets.remove_document(asset, document_id)
            if removed is None:
                raise KeyError(document_id)
            if removed.get("kind") == "file" and removed.get("filename"):
                await manuals.async_delete_document(
                    self._hass, asset_id, document_id, removed["filename"]
                )
            return asset

        return await self._mutate_asset(asset_id, remove, changed_field="documents")

    async def update_asset_document(
        self, asset_id: str, document_id: str, changes: dict[str, Any]
    ) -> dict[str, Any]:
        """Edit a document (link name/url, or a file's display name); return the entry.

        Raises ``KeyError`` for an unknown asset or document, and
        ``AssetValidationError`` for invalid changes. Fires
        ``home_keeper_asset_updated`` (changed_fields: ``["documents"]``).
        """

        async def update(asset: dict[str, Any]) -> dict[str, Any]:
            entry = assets.update_document(asset, document_id, changes)
            if entry is None:
                raise KeyError(document_id)
            return entry

        return await self._mutate_asset(asset_id, update, changed_field="documents")

    async def set_part_file(
        self, asset_id: str, part_id: str, file_meta: dict[str, Any]
    ) -> dict[str, Any]:
        """Attach (or replace) a part's single file; return the updated part.

        *file_meta* is ``{filename, content_type, size}`` (already validated/sniffed
        by the caller — see ``manuals.HomeKeeperPartFileView``). Raises ``KeyError``
        for an unknown asset or part. Fires ``home_keeper_asset_updated`` with
        ``changed_fields=["parts"]``.
        """

        async def attach(asset: dict[str, Any]) -> dict[str, Any]:
            updated = assets.set_part_file(asset, part_id, file_meta)
            if updated is None:
                raise KeyError(part_id)
            return updated

        return await self._mutate_asset(asset_id, attach, changed_field="parts")

    async def remove_part_file(self, asset_id: str, part_id: str) -> dict[str, Any]:
        """Detach a part's file; delete its on-disk blob if it had one.

        Returns the updated asset. Raises ``KeyError`` for an unknown asset or part.
        A part with no attached file is a no-op (idempotent — no save, no event).
        Otherwise fires ``home_keeper_asset_updated`` with
        ``changed_fields=["parts"]``.
        """

        async def detach(asset: dict[str, Any]) -> Any:
            from . import manuals  # lazy: manuals -> devices would cycle at load

            if assets.find_part(asset, part_id) is None:
                raise KeyError(part_id)
            removed = assets.clear_part_file(asset, part_id)
            if removed is None:
                return _UNCHANGED  # already fileless — idempotent, nothing to announce
            if removed.get("filename"):
                await manuals.async_delete_part_file(
                    self._hass, asset_id, part_id, removed["filename"]
                )
            return asset

        return await self._mutate_asset(asset_id, detach, changed_field="parts")

    async def _delete_dropped_part_files(
        self, asset_id: str, before: Any, after: Any
    ) -> None:
        """Delete the file of each part the update removed (B06-3).

        Call it after ``_save``: if the save fails, the record still names the file.
        """
        dropped = assets.dropped_part_files(before or [], after or [])
        if not dropped:
            return
        from . import manuals  # lazy: manuals -> devices would cycle at load

        for part_id, filename in dropped:
            await manuals.async_delete_part_file(
                self._hass, asset_id, part_id, filename
            )

    def _validate_parent(
        self,
        asset_id: str | None,
        parent_asset_id: str | None,
        *,
        check_kind: bool = True,
    ) -> None:
        """Reject a parent link to a missing asset or one that forms a cycle.

        With *check_kind*, also reject a parent that is not a virtual appliance
        (B17-8). Only a virtual appliance has a Home Keeper device to nest under.
        ``update_asset`` sets it only when the call changes the parent, so an edit
        of an appliance with an older stored link still works.
        """
        if not parent_asset_id:
            return
        if parent_asset_id not in self._assets:
            raise assets.AssetValidationError(
                "parent_asset_id is not a known appliance"
            )
        if check_kind and self._assets[parent_asset_id].get("kind") != (
            ASSET_KIND_VIRTUAL
        ):
            raise assets.AssetValidationError(
                "parent_asset_id must name a virtual appliance"
            )
        if asset_id and assets.would_create_cycle(
            self._assets, asset_id, parent_asset_id
        ):
            raise assets.AssetValidationError(
                "parent relationship would create a cycle"
            )

    def _clean_relationship_links(self) -> bool:
        """Null any parent_asset_id pointing at an asset that no longer exists."""
        changed = False
        ids = set(self._assets)
        for asset in self._assets.values():
            if asset.get("parent_asset_id") and asset["parent_asset_id"] not in ids:
                asset["parent_asset_id"] = None
                changed = True
        return changed

    async def async_repoint_device_ids(self, mapping: dict[str, str]) -> int:
        """Rewrite dead device ids to their live replacements; return how many changed.

        Used by the HA 2026.8 split repair (``devices.async_heal_split_device_ids``).
        Deliberately bypasses ``models.merge_update``: that enforces a contributor's
        ``locked_fields``, and every glue locks ``device_id`` — which is precisely why
        an affected user can't fix these by hand. This is a migration correcting a
        pointer Home Assistant invalidated, not an edit of the contributor's intent.

        Rewrites the copy inside each ``source`` namespace as well. That is not
        optional: contributors match their existing tasks on their own copy, so healing
        only ``task["device_id"]`` leaves them unable to find the task and they create a
        duplicate instead (measured in ``tests/upgrade``).

        One write for the batch, then one ``home_keeper_task_updated`` event per task
        that moved, with ``device_id`` and ``source`` as its changed fields.
        """
        changed = 0
        moved: list[tuple[dict[str, Any], list[str]]] = []
        for task in self._tasks.values():
            fields: list[str] = []
            if (new_id := mapping.get(task.get("device_id") or "")) is not None:
                task["device_id"] = new_id
                changed += 1
                fields.append("device_id")
            for payload in (task.get("source") or {}).values():
                if not isinstance(payload, dict):
                    continue
                if (new_id := mapping.get(payload.get("device_id") or "")) is not None:
                    payload["device_id"] = new_id
                    changed += 1
                    if "source" not in fields:
                        fields.append("source")
            if fields:
                moved.append((task, fields))
        if changed:
            await self._save()
        for task, fields in moved:
            self._fire(
                EVENT_TASK_UPDATED,
                self._task_event_data(task, extra={"changed_fields": fields}),
            )
        return changed

    async def async_repoint_sensor_entity(
        self, old_entity_id: str, new_entity_id: str
    ) -> list[str]:
        """Point every sensor binding on *old_entity_id* at *new_entity_id*.

        Home Assistant does not rewrite integration storage when a user renames an
        entity id, so the sensor watcher calls this on the rename (X10-1). Disabled
        tasks are rewritten too: a task that is enabled later must not bring the
        old id back. One write for all tasks, then one ``home_keeper_task_updated``
        event per task. Bypasses ``models.merge_update`` like
        :meth:`async_repoint_device_ids`: this follows a pointer that Home Assistant
        moved, it is not an edit, so a locked ``sensor`` field must not stop it.
        Returns the ids of the tasks that changed.
        """
        if not old_entity_id or not new_entity_id or old_entity_id == new_entity_id:
            return []
        changed: list[dict[str, Any]] = []
        for task in self._tasks.values():
            binding = task.get("sensor")
            if isinstance(binding, dict) and binding.get("entity_id") == old_entity_id:
                task["sensor"] = {**binding, "entity_id": new_entity_id}
                changed.append(task)
        if not changed:
            return []
        await self._save()
        for task in changed:
            self._fire(
                EVENT_TASK_UPDATED,
                self._task_event_data(task, extra={"changed_fields": ["sensor"]}),
            )
        return [task["id"] for task in changed]

    async def async_set_declarative_notes(self, task_id: str, notes: str) -> bool:
        """Write the notes a declarative companion rendered; return whether they moved.

        Bypasses ``models.merge_update`` on purpose, like
        :meth:`async_repoint_device_ids`: a spec with a notes template locks ``notes``
        so a person's edit cannot be undone on the next pass, and that same lock would
        drop the reconciler's own write. Only the reconciler calls this, for a task it
        owns.
        """
        task = self._tasks.get(task_id)
        if task is None or task.get("notes") == notes:
            return False
        task["notes"] = notes
        await self._save()
        self._fire(
            EVENT_TASK_UPDATED,
            self._task_event_data(task, extra={"changed_fields": ["notes"]}),
        )
        return True

    async def async_repoint_asset_device_ids(self, mapping: dict[str, str]) -> int:
        """Rewrite dead asset device ids to their live replacements; return how many.

        The asset half of ``async_repoint_device_ids``, sharing its mapping so a
        device's task and its asset are always repointed together (see
        ``devices.async_heal_split_device_ids``). One write for the whole batch
        rather than one per asset, because this runs during setup.

        ``related_device_ids`` moves too (X03-8): a task relates to an appliance
        through that list, so a dead id there drops the task from the appliance.
        Each appliance that moved fires 1 ``home_keeper_asset_updated`` event.
        """
        changed = 0
        moved: list[tuple[dict[str, Any], list[str]]] = []
        for asset in self._assets.values():
            fields: list[str] = []
            if (new_id := mapping.get(asset.get("device_id") or "")) is not None:
                asset["device_id"] = new_id
                changed += 1
                fields.append("device_id")
            related = asset.get("related_device_ids") or []
            if any(device_id in mapping for device_id in related):
                asset["related_device_ids"] = list(
                    dict.fromkeys(mapping.get(d, d) for d in related)
                )
                changed += 1
                fields.append("related_device_ids")
            if fields:
                moved.append((asset, fields))
        if changed:
            await self._save()
        for asset, fields in moved:
            self._fire(
                EVENT_ASSET_UPDATED,
                events.asset_event_data(asset, extra={"changed_fields": fields}),
            )
        return changed

    async def async_merge_split_duplicates(self, canonical: dict[str, str]) -> int:
        """Merge contributed tasks the device split duplicated; return how many went.

        When Home Assistant 2026.8 renumbered a device, a contributor looking for its
        task by its own stored device id found nothing and created a second one. The
        user can remove neither by hand: contributed tasks are deletion-protected and
        their ``device_id`` is locked. So this has to do it.

        *canonical* maps every split device id back to the composite it came from, which
        is what makes the two recognisable as one thing — they point at different live
        devices (each half of the same original) and so would otherwise look unrelated.
        Two tasks are the same only when the contributor's whole ``source`` payload
        matches once device ids are canonicalized, which for every known contributor
        means the same device *and* item (bambu-lab distinguishes firmware from each
        maintenance item there, Pawsistant keys on a schedule id). A group merges only
        when its payloads name at least 2 different halves of one split device, and
        Home Keeper's own namespaces (part, buy, problem sensor, declarative
        companion) never form a group: 2 tasks linked to one part are 2 tasks.

        The survivor keeps the **history** (oldest wins ties) but adopts the **newest**
        task's ``device_id``: the newer one was created by the contributor *after* the
        split, so its id is that contributor's own current answer for where the task
        belongs. Adopting anything else just gets the task duplicated again on the next
        reconcile.

        Never removes a task carrying completions, so no recorded completion can be
        lost. Deletions go through ``delete_task`` so ``home_keeper_task_deleted`` still
        fires and contributors stay in step, with ``force=True`` because contributed
        tasks are deletion-protected — that protection exists to stop a *user* deleting
        something their integration will recreate, and here the integration created the
        duplicate and has no way to clean it up itself.
        """

        # Only a device id that came out of a split can make two tasks one thing.
        # Without this, two tasks that only share an identical payload (two tasks
        # linked to one part, B17-1) looked like duplicates on every setup.
        composites = set(canonical.values())

        def root_of(device_id: Any) -> str | None:
            """Return the composite *device_id* came from, or None if not split."""
            if not isinstance(device_id, str):
                return None
            root = canonical.get(device_id, device_id)
            return root if root in composites else None

        groups: dict[str, list[dict[str, Any]]] = {}
        raw_ids: dict[str, set[str]] = {}
        roots: dict[str, str] = {}
        for task in self._tasks.values():
            for namespace, payload in (task.get("source") or {}).items():
                # Our own namespaces are not contributors: their payloads carry no
                # device and can be the same on unrelated tasks.
                if namespace in _RESERVED_SOURCE_NAMESPACES:
                    continue
                if not isinstance(payload, dict):
                    continue
                raw = payload.get("device_id")
                root = root_of(raw)
                if root is None:
                    continue
                normalized = json.dumps(
                    {**payload, "device_id": root}, sort_keys=True, default=str
                )
                key = f"{namespace}|{normalized}"
                groups.setdefault(key, []).append(task)
                raw_ids.setdefault(key, set()).add(str(raw))
                roots[key] = root

        removed = 0
        for key, group in groups.items():
            # A real split duplicate points at two different halves of one device.
            # Tasks that name the same half are two tasks, not one.
            if len(group) < 2 or len(raw_ids[key]) < 2:
                continue
            root = roots[key]
            by_age = sorted(group, key=lambda t: t.get("created") or "")
            # Rank by position rather than `by_age.index(task)`: `list.index` compares
            # with `==`, so it would resolve two value-equal tasks to the same position.
            # Distinct ids make that unreachable today, which is exactly the kind of
            # invariant that quietly stops holding.
            _, survivor = max(
                enumerate(by_age),
                key=lambda pair: (len(pair[1].get("completions") or []), -pair[0]),
            )
            adopted = by_age[-1].get("device_id")

            # Move the survivor only between halves of the same split device. An id
            # that did not come from this split is the user's choice; keep it.
            if root_of(adopted) == root:
                if root_of(survivor.get("device_id")) == root:
                    survivor["device_id"] = adopted
                for payload in (survivor.get("source") or {}).values():
                    if (
                        isinstance(payload, dict)
                        and root_of(payload.get("device_id")) == root
                    ):
                        payload["device_id"] = adopted

            for duplicate in group:
                # Skipping a duplicate that carries completions leaves it in place,
                # which is the intended trade: a leftover task is recoverable, a
                # deleted completion history is not.
                if duplicate is survivor or (duplicate.get("completions") or []):
                    continue
                # Already gone through another namespace's group, or managed by a
                # wear part or a buy reminder, which ``delete_task`` refuses.
                if duplicate["id"] not in self._tasks or _buy_source(duplicate):
                    continue
                if _part_source(duplicate) and not _is_manual_part_link(duplicate):
                    continue
                await self.delete_task(duplicate["id"], force=True)
                removed += 1

        if removed:
            await self._save()
        return removed

    async def set_asset_device_id(self, asset_id: str, device_id: str) -> None:
        """Record the registry device id an asset resolved to.

        Written for a virtual asset when its device is provisioned, and for an
        existing-device asset when reconciliation recovers it under a new id.
        """
        asset = self._assets.get(asset_id)
        if asset is not None and asset.get("device_id") != device_id:
            asset["device_id"] = device_id
            await self._save()

    def managed_asset_orphaned(self, asset: dict[str, Any]) -> bool:
        """Whether a managed appliance's owner is gone (:func:`_owner_gone`)."""
        return _owner_gone(self._hass, asset)

    async def update_managed_asset(
        self,
        asset_id: str,
        *,
        name: str | None = None,
        parts: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """The owner's door into a managed appliance: its name and its part list.

        Only an appliance with a ``managed_by`` block can be written this way, and the
        write goes through the locks rather than around them: *name* sets the locked
        name (the owner's own option), and *parts* is applied by
        ``assets.apply_managed_parts``, which keeps every stock field the household
        owns. Raises ``KeyError`` for an unknown appliance and ``AssetValidationError``
        for one no integration owns.
        """
        asset = self._assets.get(asset_id)
        if asset is None:
            raise KeyError(asset_id)
        if not assets.asset_is_managed(asset):
            raise assets.AssetValidationError(
                "update_managed_asset only writes an appliance an integration owns; "
                "use update_asset."
            )
        before = dict(asset)
        if name is not None:
            renamed = str(name).strip()
            if not renamed:
                raise assets.AssetValidationError("name must not be empty")
            asset["name"] = renamed
        if parts is not None:
            asset["parts"] = assets.apply_managed_parts(
                before.get("parts") or [],
                parts,
                used=frozenset(assets.stock_users(self._assets, asset_id)),
                today=dt_util.now().date(),
            )
        changed = _changed_fields(before, asset)
        if not changed:
            return asset
        # The owner's edit moves and clears tasks as an edit of the user does.
        now = dt_util.now()
        reanchored = _reanchor_edited_parts(before, asset, self._tasks, now=now)
        self._tasks.update(reanchored)
        resumed = self._resume_part_tasks(before, asset)
        cleared = _clear_unreached_limits(before, asset, self._tasks, now=now)
        self._tasks.update(cleared)
        await self._save()
        await self._delete_dropped_part_files(
            asset_id, before.get("parts"), asset.get("parts")
        )
        self._fire_reanchored(reanchored)
        for event_type, data in resumed:
            self._fire(event_type, data)
        self._fire_cleared(cleared)
        self._fire(
            EVENT_ASSET_UPDATED,
            events.asset_event_data(asset, extra={"changed_fields": changed}),
        )
        return asset

    async def delete_asset(
        self, asset_id: str, *, force: bool = False
    ) -> dict[str, Any] | None:
        """Remove an asset; returns the removed asset (for device cleanup) or None.

        Drops the tasks **derived** from this asset's wear parts, but only **unlinks**
        a user-owned task that was linked to its consumables (dropping the dangling
        links and keeping its other links, the rest of its ``source``, the task and
        its history). Also detaches any child asset that named it as a parent (so the
        child becomes standalone).

        A ``deletion_protected`` appliance whose owner is still loaded is refused, the
        same way a protected task is. So is one with a part whose stock a part of
        another appliance uses. ``force`` bypasses both, and those parts then have no
        stock.
        """
        doomed = self._assets.get(asset_id)
        if doomed is not None:
            managed_by = doomed.get("managed_by")
            orphaned = self.managed_asset_orphaned(doomed)
            if assets.deletion_blocked(doomed, orphaned=orphaned, force=force):
                display_name = (managed_by or {}).get(
                    "display_name"
                ) or "an integration"
                raise assets.AssetValidationError(
                    f"This appliance is managed by {display_name}. "
                    f"Delete it from {display_name} instead."
                )
            others = {k: v for k, v in self._assets.items() if k != asset_id}
            if not force:
                assets.refuse_used_stock(others, doomed, doomed.get("parts") or [])
        asset = self._assets.pop(asset_id, None)
        if asset is None:
            return None
        cut_off = []
        used = assets.stock_users(self._assets, asset_id)
        units = {
            (user["id"], part["id"]): assets.part_stock_unit(
                assets.find_part(asset, part_id) or {}
            )
            for part_id, users in used.items()
            for user, part in users
        }
        stocks = _old_stocks(
            units, {**self._assets, asset_id: asset}, self._tasks.values()
        )
        for users in used.values():
            for user, part in users:
                part["stock_source"] = None
                if (user["id"], part["id"]) in stocks:
                    # The unit goes with the stock, so no amount in it can stay.
                    part["consume_quantity"] = None
                if user not in cut_off:
                    cut_off.append(user)
        dropped_ids = set()
        unlinked = []
        for tid, t in self._tasks.items():
            # An auto-created buy task for this appliance's part goes with it (it
            # carries a ``buy`` source, not ``part``, so the loop below would skip it).
            buy = _buy_source(t)
            if buy is not None and buy.get("asset_id") == asset_id:
                dropped_ids.add(tid)
                continue
            # A user-owned consumable link: keep the task, just drop the links that
            # now dangle (their consumables are gone with the appliance). Links to
            # other appliances stay, and so does another integration's namespace on
            # the same task: it names the thing that made the task, which this
            # appliance is not.
            source = _prune_consumable_links(
                t, lambda link: link["asset_id"] != asset_id
            )
            if source is not t.get("source"):
                t["source"] = source
                unlinked.append(t)
                continue
            src = _part_source(t)
            if src is None or src.get("asset_id") != asset_id:
                continue
            if not _is_manual_part_link(t):
                dropped_ids.add(tid)
        resized = self._apply_old_amounts({}, stocks, stocks)
        dropped = [self._tasks[tid] for tid in dropped_ids]
        self._tasks = {
            tid: t for tid, t in self._tasks.items() if tid not in dropped_ids
        }
        for child in self._assets.values():
            if child.get("parent_asset_id") == asset_id:
                child["parent_asset_id"] = None
        await self._save()
        # Drop any uploaded-document blobs the appliance owned (best-effort cleanup).
        from . import manuals  # lazy import: avoids a load-time import cycle

        await manuals.async_delete_asset_documents(self._hass, asset_id)
        for user in cut_off:
            self._fire(
                EVENT_ASSET_UPDATED,
                events.asset_event_data(user, extra={"changed_fields": ["parts"]}),
            )
        for event_type, data in resized:
            self._fire(event_type, data)
        # The appliance and the wear-part tasks it owned are both gone — announce each.
        for task in dropped:
            self._fire(EVENT_TASK_DELETED, self._task_event_data(task))
        # A surviving manual-link task lost its consumable — announce the source change.
        for task in unlinked:
            self._fire(
                EVENT_TASK_UPDATED,
                self._task_event_data(task, extra={"changed_fields": ["source"]}),
            )
        self._fire(EVENT_ASSET_DELETED, events.asset_event_data(asset))
        return asset

    async def archive_asset(self, asset_id: str) -> dict[str, Any] | None:
        """Hide an asset from the default view without deleting its data.

        Unlike ``delete_asset`` this leaves the device registry entry, its
        entities, and any attached tasks untouched — archiving is reversible via
        ``restore_asset``. An archived asset keeps its first stamp, with no save and
        no event.
        """
        asset = self._assets.get(asset_id)
        if asset is None:
            return None
        if asset.get("archived_at"):
            return asset
        asset["archived_at"] = dt_util.utcnow().isoformat()
        await self._save()
        self._fire(EVENT_ASSET_ARCHIVED, events.asset_event_data(asset))
        return asset

    async def restore_asset(self, asset_id: str) -> dict[str, Any] | None:
        """Undo ``archive_asset``, returning the asset to the default view.

        An asset that is not archived is returned as it is, with no save and no event.
        """
        asset = self._assets.get(asset_id)
        if asset is None:
            return None
        if not asset.get("archived_at"):
            return asset
        asset["archived_at"] = None
        await self._save()
        self._fire(EVENT_ASSET_RESTORED, events.asset_event_data(asset))
        return asset

    async def reconcile_part_tasks(self) -> bool:
        """Create/update/pause/remove the maintenance tasks derived from wear parts.

        Delegates the (pure) computation to :func:`reconcile.reconcile_part_tasks`
        and persists the result. Returns ``True`` if any task changed.

        The generated task name is localized to Home Assistant's configured language
        (``hass.config.language`` — the household's primary language) here, at the HA
        boundary, so the pure reconciler stays language-agnostic. A language change
        relocalizes every generated name as ordinary name drift on the next reconcile
        (the ``__init__`` EVENT_CORE_CONFIG_UPDATE listener reloads the entry to force
        one immediately).
        """
        old_tasks = self._tasks
        language = self._hass.config.language
        name_template, appliance_fallback = resolve_wear_task_naming(language)
        new_tasks, changed = _reconcile_part_tasks(
            self._assets,
            old_tasks,
            name_template=name_template,
            appliance_fallback=appliance_fallback,
            use_name_template=resolve_use_task_naming(language),
            language=language,
            now=dt_util.now(),
        )
        # The pure reconciler measures a wear-part task from ``last_replaced`` with
        # no set due time. Snap its future dates here (#438).
        if schedule_edit.retime_floating(new_tasks, self._due_time, now=dt_util.now()):
            changed = True
        if changed:
            # A part-derived task dropped here means its wear part was removed while
            # the appliance remains; preserve its history on the appliance. (Deleting
            # the whole appliance drops its derived tasks via delete_asset, before any
            # reconcile, so this only archives part removals — not appliance deletes.)
            removed = [task for tid, task in old_tasks.items() if tid not in new_tasks]
            for task in removed:
                if _part_source(task):
                    self._archive_task_history(task)
            self._tasks = new_tasks
            await self._save()
            # Wear-part tasks are created/removed here, bypassing add_task/delete_task,
            # so fire their lifecycle events directly (else this whole class of task is
            # silent to automations). Reconcile-time *edits* are intentionally not fired
            # as updates — they're internal churn (name/interval re-derivation), not a
            # user action.
            for task in removed:
                self._fire(EVENT_TASK_DELETED, self._task_event_data(task))
            for tid, task in new_tasks.items():
                if tid not in old_tasks:
                    self._fire(EVENT_TASK_CREATED, self._task_event_data(task))
            # A consumable link whose part was removed is cleared by the reconcile (the
            # task survives with its other links); announce the source change. A paused
            # task leaves the to-do list and its entities go, so announce that too.
            for tid, task in new_tasks.items():
                old = old_tasks.get(tid)
                if old is None:
                    continue
                fields = []
                if old.get("enabled", True) != task.get("enabled", True):
                    fields.append("enabled")
                if old.get("source") != task.get("source"):
                    fields.append("source")
                if fields:
                    self._fire(
                        EVENT_TASK_UPDATED,
                        self._task_event_data(task, extra={"changed_fields": fields}),
                    )
        return changed

    async def reconcile_buy_tasks(self) -> bool:
        """Create/remove the auto-generated "buy" tasks synced to low spare parts.

        Delegates the (pure) diff to :func:`reconcile.reconcile_buy_tasks` and persists
        the result. A buy task exists exactly while its part opts in
        (``create_buy_task``) and is low; it's created when the part crosses low and
        removed once restocked / opted out / the part or asset is gone. A completed one
        is replaced when a part that stayed low gets lower. Because these
        tasks bypass ``add_task``/``delete_task``, fire their lifecycle events here.

        Returns ``True`` when the per-task **entity set** changed (a buy task that owns
        device-page entities was created or removed) so the caller can decide between a
        full entry reload and a plain coordinator refresh — mirroring
        :meth:`reconcile_problem_sensor_tasks`.
        """
        old_tasks = self._tasks
        name_template = resolve_buy_task_naming(self._hass.config.language)
        new_tasks, changed = _reconcile_buy_tasks(
            self._assets,
            old_tasks,
            name_template=name_template,
            now=dt_util.now(),
        )
        if not changed:
            return False
        removed = [task for tid, task in old_tasks.items() if tid not in new_tasks]
        # A removed buy task's completions (if any) belong to its appliance record.
        for task in removed:
            if _buy_source(task):
                self._archive_task_history(task)
        self._tasks = new_tasks
        await self._save()
        entity_set_changed = False
        for task in removed:
            self._fire(EVENT_TASK_DELETED, self._task_event_data(task))
            if owns_entities(task):
                entity_set_changed = True
        for tid, task in new_tasks.items():
            if tid not in old_tasks:
                self._fire(EVENT_TASK_CREATED, self._task_event_data(task))
                if owns_entities(task):
                    entity_set_changed = True
        return entity_set_changed

    async def settle_use_tasks(self) -> bool:
        """Arm the replacement task of every counted wear item that has earned it.

        Returns ``True`` when anything changed. A use is a **completion**, which is a
        store mutation rather than an asset edit, so the reconciler alone never sees
        it — this is the counting half's settle step, and it mirrors
        :meth:`reconcile_buy_tasks` exactly.

        Two things bring a replacement task due, whichever comes first: the count
        reaching the part's target, and the optional time backstop elapsing. Both are
        decided by the pure :func:`reconcile.settle_use_tasks`; arming happens here,
        through :meth:`trigger_task`, so a counted wear item fires the same
        ``home_keeper_task_triggered`` every other armed task does and needs no event
        of its own.

        The same pass trims each use task's completion log. That trim never touches an
        entry newer than the last replacement — those entries *are* the live count, and
        dropping one lowers it silently, so the reminder would simply never arrive.
        """
        to_arm, trimmed = _settle_use_tasks(
            self._assets, self._tasks, now=dt_util.now()
        )
        if trimmed:
            await self._save()
        armed = False
        for task_id in to_arm:
            # The decision above was made before an await. A task that was deleted
            # or armed since then is skipped: trigger_task raises KeyError for the
            # first, and arms the second a second time (X03-11).
            task = self._tasks.get(task_id)
            if task is None or task.get("next_due") is not None:
                continue
            # Through trigger_task rather than by assignment: it is the chokepoint that
            # fires the triggered event, and it saves.
            await self.trigger_task(task_id, cause=due_cause.CAUSE_LIMIT)
            armed = True
        # After the arming, because both answer the same question for the same tasks.
        to_release = _replacements_to_release(
            self._assets, self._tasks, now=dt_util.now()
        )
        for task_id in to_release:
            await self.release_task(task_id)
        return trimmed or armed or bool(to_release)

    async def async_rename_problem_sensor(
        self, old_entity_id: str, new_entity_id: str
    ) -> bool:
        """Move a problem-sensor mirror to the new ``entity_id`` of its sensor (B18-2).

        The sync calls this for an entity-registry rename, before it reconciles, so the
        reconcile finds the same task under the new id. The change happens before the
        first ``await``, so a reconcile that runs next sees it. Delegates to
        :func:`problem_tasks.rename_problem_entity`; returns whether a mirror moved.
        """
        if not _rename_problem_entity(
            self._tasks,
            (self._problem_notes, self._problem_steps),
            old_entity_id,
            new_entity_id,
        ):
            return False
        await self._save()
        return True

    async def reconcile_problem_sensor_tasks(
        self, eligible: dict[str, dict[str, Any]], *, config_entry_id: str
    ) -> bool:
        """Sync the triggered tasks mirroring ``device_class: problem`` sensors.

        *eligible* maps ``entity_id`` -> ``{"name", "device_id", "area_id",
        "is_problem"}`` for the sensors that should be synced (the HA-aware filtering
        — option on, exclusions, skipping Home Keeper's own entities — happens in
        ``problem_sync.py``; an empty map removes every synced task, e.g. when the
        option is turned off). Delegates the diff to the pure
        :func:`problem_tasks.reconcile_problem_tasks`, persists, and fires the
        matching lifecycle events. Returns ``True`` when the per-task **entity set**
        changed (a task was created or removed) so the caller can decide between a
        full entry reload and a plain coordinator refresh. A mirror that moves to
        another device, or gets a new name, changes its entity set too (B18-4).
        """
        # One clock reading for the recorded clear and for its event, so the event's
        # ``completed_at`` is the ``ts`` of the history entry (B18-9).
        now = dt_util.now()
        # Taken before the pass, because it changes a matched task in place.
        before = {tid: dict(task) for tid, task in self._tasks.items()}
        new_tasks, ops, changed = _reconcile_problem_tasks(
            eligible,
            self._tasks,
            config_entry_id=config_entry_id,
            now=now,
            notes_by_entity=self._problem_notes,
            steps_by_entity=self._problem_steps,
            lang=self._hass.config.language,
        )
        if not changed:
            return False
        # A deleted task's completions belong to its appliance, as for delete_task
        # (B01-4). Archive them before the task list is replaced.
        for kind, task in ops:
            if kind == "deleted":
                self._archive_task_history(task)
        self._tasks = new_tasks
        await self._save()
        entity_set_changed = False
        for kind, task in ops:
            if kind == "created":
                self._fire(EVENT_TASK_CREATED, self._task_event_data(task))
                entity_set_changed = True
            elif kind == "deleted":
                self._fire(EVENT_TASK_DELETED, self._task_event_data(task))
                entity_set_changed = True
            elif kind == "updated":
                old = before.get(task["id"], {})
                self._fire(
                    EVENT_TASK_UPDATED,
                    self._task_event_data(
                        task, extra={"changed_fields": _changed_fields(old, task)}
                    ),
                )
                if update_changes_entities(old, task):
                    entity_set_changed = True
            elif kind == "armed":
                self._fire(EVENT_TASK_TRIGGERED, self._task_event_data(task))
            elif kind == "cleared":
                self._fire(
                    EVENT_TASK_COMPLETED,
                    self._completion_event_data(task, now, ORIGIN_PROBLEM_SENSOR_SYNC),
                )
        return entity_set_changed

    # ── declarative companions ─────────────────────────────────────────────────
    def get_declarative_companions(self) -> dict[str, dict[str, Any]]:
        """Return the full declarative-companion spec map (id -> spec dict)."""
        return self._declarative_companions

    def get_declarative_companion(self, spec_id: str) -> dict[str, Any] | None:
        return self._declarative_companions.get(spec_id)

    async def async_add_declarative_companion(
        self, data: dict[str, Any]
    ) -> dict[str, Any]:
        """Validate and persist a new declarative-companion spec.

        Rejects a spec whose id already exists (an update goes through
        :meth:`async_update_declarative_companion`) and enforces
        ``MAX_DECLARATIVE_COMPANIONS`` — a misbehaving companion (or a runaway
        panel loop) can't fill the store. Stamps ``created``/``updated``
        timestamps here so the panel doesn't need to.

        Persists, fires ``home_keeper_declarative_companion_added``, and
        dispatches ``SIGNAL_DECLARATIVE_SPECS_CHANGED`` so the reconciler
        re-materializes managed tasks without waiting for an entry reload.
        """
        spec = declarative_companions.normalize_declarative_companion(data)
        if spec["id"] in self._declarative_companions:
            raise models.TaskValidationError(
                f"declarative companion with id {spec['id']!r} already exists"
            )
        if len(self._declarative_companions) >= MAX_DECLARATIVE_COMPANIONS:
            raise models.TaskValidationError(
                f"cannot register more than {MAX_DECLARATIVE_COMPANIONS} "
                "declarative companions"
            )
        now_iso = dt_util.now().isoformat()
        spec.setdefault("created", now_iso)
        spec["updated"] = now_iso
        self._declarative_companions[spec["id"]] = spec
        await self._save()
        self._fire(
            EVENT_DECLARATIVE_COMPANION_ADDED,
            events.declarative_companion_event_data(spec),
        )
        async_dispatcher_send(self._hass, SIGNAL_DECLARATIVE_SPECS_CHANGED)
        return spec

    async def async_update_declarative_companion(
        self, spec_id: str, updates: dict[str, Any]
    ) -> dict[str, Any]:
        """Merge *updates* into the existing spec and persist.

        The spec is re-normalized as a whole after merging, so a bad edit fails
        the same way an add would (rather than silently persisting an invalid
        field). Reset the ``created`` timestamp — updates must never rewrite
        history; carry it through untouched.
        """
        existing = self._declarative_companions.get(spec_id)
        if existing is None:
            raise KeyError(spec_id)
        merged = {**existing, **updates, "id": spec_id}
        spec = declarative_companions.normalize_declarative_companion(merged)
        spec["created"] = existing.get("created") or dt_util.now().isoformat()
        spec["updated"] = dt_util.now().isoformat()
        self._declarative_companions[spec_id] = spec
        # A change to the task labels reaches the tasks that exist now. Only this
        # method holds both label sets, and the reconcile pass leaves labels alone
        # (see ``declarative_companions.apply_template_label_diff``).
        new_tasks, label_ops, labels_changed = (
            declarative_companions.apply_template_label_diff(
                spec_id,
                (existing.get("task_template") or {}).get("labels") or [],
                spec["task_template"]["labels"],
                self._tasks,
            )
        )
        if labels_changed:
            self._tasks = new_tasks
        await self._save()
        for _kind, task in label_ops:
            self._fire(
                EVENT_TASK_UPDATED,
                self._task_event_data(task, extra={"changed_fields": ["labels"]}),
            )
        self._fire(
            EVENT_DECLARATIVE_COMPANION_UPDATED,
            events.declarative_companion_event_data(spec),
        )
        async_dispatcher_send(self._hass, SIGNAL_DECLARATIVE_SPECS_CHANGED)
        return spec

    async def async_delete_declarative_companion(self, spec_id: str) -> bool:
        """Remove a spec and every managed task it materialized.

        Uses ``declarative_companions.collect_orphans_for_removed_spec`` to
        compute the delete plan in the pure module (so the same logic tests
        without HA). Fires ``home_keeper_task_deleted`` per orphaned task and
        ``home_keeper_declarative_companion_removed`` once; returns whether the
        entity set changed (any managed task removed with per-task entities
        needs the caller to reload).
        """
        existing = self._declarative_companions.pop(spec_id, None)
        if existing is None:
            return False
        new_tasks, ops = declarative_companions.collect_orphans_for_removed_spec(
            spec_id, self._tasks
        )
        # A deleted task's completions belong to its appliance, as for delete_task
        # (B01-4). Archive them before the task list is replaced.
        for kind, task in ops:
            if kind == "deleted":
                self._archive_task_history(task)
        self._tasks = new_tasks
        await self._save()
        entity_set_changed = False
        for kind, task in ops:
            if kind == "deleted":
                self._fire(EVENT_TASK_DELETED, self._task_event_data(task))
                if owns_entities(task):
                    entity_set_changed = True
        self._fire(
            EVENT_DECLARATIVE_COMPANION_REMOVED,
            events.declarative_companion_event_data(existing),
        )
        async_dispatcher_send(self._hass, SIGNAL_DECLARATIVE_SPECS_CHANGED)
        return entity_set_changed

    async def pause_declarative_companion_tasks(self, spec_id: str) -> bool:
        """Switch off the tasks of a disabled companion, keeping them and their history.

        The disabled half of :meth:`reconcile_declarative_companion_tasks`. Delegates
        the decision to :func:`declarative_companions.pause_spec_tasks` and fires the
        same ``home_keeper_task_updated`` event per changed task. Returns whether the
        per-task **entity set** changed: a paused task on a device loses its
        device-page entities, and only an entry reload removes them.
        """
        new_tasks, ops, changed = declarative_companions.pause_spec_tasks(
            spec_id, self._tasks
        )
        if not changed:
            return False
        self._tasks = new_tasks
        await self._save()
        entity_set_changed = False
        for _kind, task in ops:
            self._fire(
                EVENT_TASK_UPDATED,
                self._task_event_data(task, extra={"changed_fields": ["enabled"]}),
            )
            # The pass pauses only a task that was enabled, so it owned entities
            # before the pass if it is on a device.
            if owns_entities({**task, "enabled": True}):
                entity_set_changed = True
        return entity_set_changed

    async def reconcile_declarative_companion_tasks(
        self,
        spec: dict[str, Any],
        matches: dict[tuple[str, str], dict[str, Any]],
        rendered_by_key: dict[tuple[str, str], tuple[str, str]],
        *,
        config_entry_id: str,
        dormant: Collection[tuple[str, str]] = (),
        stale: Collection[tuple[str, str]] = (),
    ) -> tuple[bool, list[str]]:
        """Materialize / update / orphan the managed tasks for *spec*.

        *dormant* and *stale* pass through to the pure pass: the keys of disabled
        entities the spec selects (a task with history is paused, else removed) and
        the keys whose render had no live state (their names and notes are kept).

        Called from ``declarative_companion_sync.py`` after it has built the
        registry snapshot, expanded the spec (:func:`expand_spec`) and rendered
        each match's Jinja templates. Delegates the diff to the pure
        :func:`declarative_companions.reconcile_declarative_tasks` and fires the
        matching ``home_keeper_task_*`` events per op. Arm/clear transitions on
        the materialized tasks are the sensor watcher's responsibility, not this
        reconcile pass — the tasks look like ordinary sensor tasks to it.

        Returns ``(entity_set_changed, created_task_ids)``. The flag says whether
        the per-task **entity set** changed (a task was created or removed) so the
        caller can decide between a full entry reload and a plain coordinator
        refresh. The ids name the tasks this pass created, which the caller hands to
        the sensor watcher so its next baseline pass leaves their edge unset — a
        task made a moment ago must arm on a condition that is already true.
        """
        # Taken before the pass, because the reconcile rewrites a matched task in
        # place: reading the old fields off ``self._tasks`` afterwards sees the new
        # ones. Each field is replaced, not changed in place, so a shallow copy of
        # the tasks of this spec is enough.
        before = {
            tid: dict(t)
            for tid, t in self._tasks.items()
            if (key := declarative_companions.task_key(t)) is not None
            and key[0] == spec["id"]
        }
        new_tasks, ops, changed = declarative_companions.reconcile_declarative_tasks(
            spec,
            matches,
            self._tasks,
            rendered_by_key,
            config_entry_id=config_entry_id,
            now=dt_util.now(),
            # Localizes the completion prompt on a companion that auto-clears, the
            # same way the problem-sensor sync localizes its own.
            lang=self._hass.config.language,
            dormant=dormant,
            stale=stale,
        )
        if not changed:
            return False, []
        # A deleted task's completions belong to its appliance, as for delete_task
        # (B01-4). Archive them before the task list is replaced.
        settled_ids: list[str] = []
        for kind, task in ops:
            if kind == "deleted":
                self._archive_task_history(task)
            elif kind in ("updated", "resumed"):
                old = before[task["id"]]
                # The match key is the registry id, so a new entity id is a rename of
                # the same entity and not a new condition.
                entity_id = task["sensor"]["entity_id"]
                old = {
                    **old,
                    "sensor": {**(old.get("sensor") or {}), "entity_id": entity_id},
                }
                if self._settle_definition(old, task) and kind == "updated":
                    settled_ids.append(task["id"])
        self._tasks = new_tasks
        await self._save()
        entity_set_changed = False
        # A settled task counts as new for the baseline of the watcher at setup. Its
        # entity can have no reading yet, and the new condition can be true already.
        created_ids = settled_ids
        for kind, task in ops:
            if kind == "created":
                created_ids.append(task["id"])
                self._fire(EVENT_TASK_CREATED, self._task_event_data(task))
                if owns_entities(task):
                    entity_set_changed = True
            elif kind == "deleted":
                self._fire(EVENT_TASK_DELETED, self._task_event_data(task))
                if owns_entities(task):
                    entity_set_changed = True
            elif kind == "resumed":
                # The companion that had paused this task is on again. It is an update
                # to everything that reads tasks, and a task made just now to the
                # sensor watcher, which must arm it on a condition that became true
                # while the companion was off.
                created_ids.append(task["id"])
                edited = _changed_fields(before.get(task["id"], {}), task)
                fields = [f for f in ("enabled", "next_due") if f in edited]
                self._fire(
                    EVENT_TASK_UPDATED,
                    self._task_event_data(task, extra={"changed_fields": fields}),
                )
                if owns_entities(task):
                    entity_set_changed = True
            elif kind == "paused":
                # The entity of this task is disabled (B12-1). The task stays, with
                # its history, and its device-page entities go on the reload.
                self._fire(
                    EVENT_TASK_UPDATED,
                    self._task_event_data(task, extra={"changed_fields": ["enabled"]}),
                )
                if owns_entities(before.get(task["id"], {})):
                    entity_set_changed = True
            elif kind == "updated":
                # The fields the pass really changed (B12-4). An automation that
                # filters on ``changed_fields`` reads the same list as for an edit.
                old = before.get(task["id"], {})
                self._fire(
                    EVENT_TASK_UPDATED,
                    self._task_event_data(
                        task, extra={"changed_fields": _changed_fields(old, task)}
                    ),
                )
                # A new rendered name, a companion rename or a new ``clear_on_recover``
                # changes the names or the button on the device page, which only an
                # entry reload makes again.
                if update_changes_entities(old, task):
                    entity_set_changed = True
        return entity_set_changed, created_ids

    async def complete_task(
        self,
        task_id: str,
        completed_at: Any | None = None,
        *,
        origin: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Mark a task completed and advance its recurrence.

        *metadata* is the optional per-completion context (``note``/``cost``/
        ``photo``/``who``); it is cleaned here via
        ``models.normalize_completion_metadata`` and recorded on the new history
        entry. The cleaned mapping is also echoed in the completion event so
        listeners see the same data that was stored.

        For a part-derived task, also stamp the part's ``last_replaced`` so the
        appliance record reflects the maintenance.

        Fires the ``home_keeper_task_completed`` event so external integrations can
        mirror the completion. This is the single chokepoint every completion surface
        funnels through (the to-do list, the device mark-done button, and the
        ``complete_task`` service), so firing here — rather than in the service handler
        — is what makes completion observable from anywhere. ``origin`` is a
        caller-supplied marker echoed back in the event so a contributing integration
        can ignore the echo of a completion it initiated. Two gates also read it:
        a problem-sensor-synced task accepts only the sync's marker, a
        ``completion_blocked`` task accepts only its owner's origin, and a
        ``require_tag_scan`` task accepts only ``tags.SCAN_ALLOWED_ORIGINS``. It is
        trusted as given (any service caller may pass any marker), so those gates are
        household accountability, not a security boundary — the same trust level as
        every HA automation.
        """
        existing = self._tasks.get(task_id)
        if existing is None:
            raise KeyError(task_id)
        _reject_synced_problem(existing, origin)
        _reject_completion_blocked(existing, origin)
        _reject_scan_required(existing, origin)
        now = dt_util.now()
        _check_moment(completed_at, "completed_at", tz=now.tzinfo)
        when = completed_at or now
        if when.tzinfo is None:
            # ``cv.datetime`` accepts offset-less strings as naive datetimes;
            # qualify with HA's configured zone (mirrors ``models._coerce_seed``)
            # so the event payload / part stamp / recurrence math all stay aware.
            when = when.replace(tzinfo=now.tzinfo)
        records_reading = models.task_records_reading(existing)
        clean_metadata = models.normalize_completion_metadata(
            metadata, allow_reading=records_reading
        )
        # Capture where the meter stood. The caller's own number wins — a back-dated
        # completion logged through the panel carries the reading the user typed for
        # *that* moment, and the live sensor is no longer any guide to it — otherwise
        # we read the bound entity now. The same number then anchors the meter below,
        # so the history row and the progress bar can never disagree.
        reading: float | None = clean_metadata.get("reading")
        if records_reading and reading is None:
            reading = sensor_watcher.read_sensor_value(
                self._hass, sensor_tasks.sensor_config(existing)
            )
            if reading is not None:
                clean_metadata["reading"] = reading
        updated = recurrence.apply_completion(
            dict(existing),
            when,
            now=now,
            metadata=clean_metadata,
            due_time=self._due_time,
        )
        # Record the baseline this completion is about to replace *on the completion*
        # (``meter_start``), before the reset below overwrites it. Undoing the
        # completion then restores exactly the meter progress the user had, rather
        # than leaving it stranded at zero (see ``delete_completion``).
        # A completion older than the latest completion or skip only fills in the
        # log. The meter stays on the baseline that the later decision set (B07-3), and
        # the steps stay too: their checks are for the job that comes next (#658).
        latest = sensor_tasks.is_latest_decision(existing, when)
        if latest:
            self._stamp_meter_start(updated, when)
            self._reset_usage_baseline(updated, reading)
        steps.clear_for_next_time(
            updated, when.isoformat(), before=existing, latest=latest
        )
        self._tasks[task_id] = updated
        # A task carries at most one reserved source, so exactly one stock side-effect
        # applies: a part-linked completion *consumes* spares, a buy reminder
        # *restocks*. Branch (rather than call both self-guarding helpers) so a
        # malformed both-sources task can never both consume and restock on one
        # completion — a part link wins, mirroring add_task's reserved-key guard.
        if _stock_links(updated):
            self._stamp_part_replacement(updated, when)
        elif _buy_source(updated):
            self._stamp_buy_restock(updated, when)
        await self._save()
        _LOGGER.debug(
            "Completed task %s; next due %s", task_id, updated.get("next_due")
        )
        self._fire(
            EVENT_TASK_COMPLETED,
            self._completion_event_data(updated, when, origin, metadata=clean_metadata),
        )
        return updated

    async def update_completion(
        self, task_id: str, ts: str, metadata: dict[str, Any]
    ) -> dict[str, Any]:
        """Amend a recorded completion's fields (note/cost/photo/who, and ``reading``).

        Edits the entry identified by ISO timestamp *ts* without touching the
        **schedule** — amending the maintenance log never moves ``ts``,
        ``last_completed`` or ``next_due``.

        One thing it does move, deliberately: correcting the ``reading`` on the
        **latest** completion of a **usage** sensor task re-anchors ``sensor.baseline``
        to it. That isn't rewinding a schedule, it's keeping a derived value in step
        with the fact it derives from — the baseline is *defined* as the reading at the
        last completion (see :meth:`_reset_usage_baseline`), so leaving it behind would
        make the store contradict its own history: "serviced at 45,000" beside a
        progress bar counting from 48,000. The task may consequently arm on the
        watcher's next tick, which is the correct answer (if the last change really was
        10,000 miles ago, it really is due). ``delete_completion`` moves the baseline
        for the same reason in reverse: undoing the anchoring completion restores the
        baseline that completion had replaced (recorded on it as ``meter_start``), so
        the meter reverts to the progress the user had. ``move_completion`` changes
        the baseline only when the move changes which completion is the latest.

        Cleans the fields the same way as :meth:`complete_task`, persists, and fires
        ``home_keeper_task_completion_updated`` (carrying ``meter_baseline`` when the
        anchor moved). Raises ``KeyError`` for an unknown task and
        ``TaskValidationError`` when no completion matches *ts* (or the input is
        invalid). Returns the updated task.
        """
        existing = self._tasks.get(task_id)
        if existing is None:
            raise KeyError(task_id)
        # A synced problem task's history is owned by the sync, not the user.
        _reject_synced_problem(existing, None)
        clean_metadata = _edit_metadata(existing, "completions", ts, metadata)
        try:
            updated, _replaced_photo = recurrence.update_completion(
                dict(existing),
                ts,
                clean_metadata,
                fields=tuple(COMPLETION_ENTRY_FIELDS),
            )
        except ValueError as err:
            raise models.TaskValidationError(str(err)) from err
        moved_baseline = self._reanchor_from_completion(updated, ts)
        self._tasks[task_id] = updated
        await self._save()
        # NOTE: a replaced/cleared photo's image-upload blob is cleaned up at the
        # HA boundary once the panel actually uploads images (frontend phase).
        extra: dict[str, Any] = {"ts": ts}
        if moved_baseline is not None:
            extra["meter_baseline"] = moved_baseline
        self._fire(
            EVENT_TASK_COMPLETION_UPDATED,
            self._task_event_data(updated, extra=extra),
        )
        return updated

    def _reanchor_from_completion(self, task: dict[str, Any], ts: str) -> float | None:
        """Move a usage meter's baseline to the reading just edited onto *ts*.

        Only the entry that currently **anchors** the meter — the most recent
        completion or skip — moves it, so editing an older row is pure bookkeeping and
        leaves it alone. Returns the new baseline when it moved,
        else ``None`` — the caller puts that in the event so a listener can see the
        anchor followed. Clearing a reading is not a re-anchor: the user removed a
        number, they didn't assert a new one.
        """
        cfg = sensor_tasks.sensor_config(task)
        if cfg is None or cfg.get("mode") != SENSOR_MODE_USAGE:
            return None
        # Only the entry currently anchoring the meter re-anchors it, and a later skip
        # may hold that role — correcting the reading on a completion a skip has since
        # superseded is pure bookkeeping.
        if ts != sensor_tasks.latest_decision_ts(task):
            return None
        entry = next(
            (c for c in task.get("completions", []) if c.get("ts") == ts), None
        )
        reading = (entry or {}).get("reading")
        if reading is None or reading == cfg.get("baseline"):
            return None
        cfg["baseline"] = reading
        _LOGGER.debug(
            "Re-anchored usage baseline for task %s to %s from an edited completion",
            task.get("id"),
            reading,
        )
        return float(reading)

    async def delete_completion(
        self, task_id: str, ts: str, *, origin: str | None = None
    ) -> dict[str, Any]:
        """Remove one completion from a task (undo an accidental "done").

        Re-derives ``last_completed``/``next_due`` from the remaining history and
        persists. Returns the updated task.

        Fires ``home_keeper_task_uncompleted`` carrying the ``ts`` that was removed,
        so a contributing integration can undo its own mirror of that one completion
        (``ts`` is the completion's identity everywhere else in this class, so it is
        the only thing that makes the event actionable). ``origin`` is the same opaque
        caller marker :meth:`complete_task` takes, echoed back purely so a caller can
        ignore the echo of an undo it initiated.

        ``recurrence.remove_completion`` is a documented no-op for a ``ts`` that isn't
        in the history; skip the save and the event in that case rather than announce
        an undo of a completion that was never there.
        """
        existing = self._tasks.get(task_id)
        if existing is None:
            raise KeyError(task_id)
        # A synced problem task's history is owned by the sync (arm/clear), not the
        # user; don't let the panel/websocket rewrite it.
        _reject_synced_problem(existing, None)
        removed_entry = _log_entry(existing, "completions", ts)
        if removed_entry is None:
            # Copy for the same reason the removal path does: this method's contract is
            # "returns the task", and handing back the live stored dict would make the
            # no-op branch the one place a caller could mutate the store by accident.
            return dict(existing)
        # A skip resets the meter too, so the anchor is whichever of the two happened
        # last — undoing a completion that a later skip has since superseded must not
        # rewind the baseline the skip set.
        was_latest = ts == sensor_tasks.latest_decision_ts(existing)
        now = dt_util.now()
        # First the date on the part, because a wear task with no completion left
        # counts from it, as it did before its first completion.
        remaining = [
            e for e in existing.get("completions", []) if e is not removed_entry
        ]
        self._restamp_last_replaced(
            {**existing, "completions": remaining}, removed_entry
        )
        updated = recurrence.remove_completion(
            dict(existing),
            ts,
            now=now,
            due_time=self._due_time,
            start=self._wear_start(existing),
        )
        sensor_tasks.unlink_meter_start(updated, removed_entry)
        # Undoing the anchoring completion of a usage meter restores the baseline it
        # moved — putting the partial progress the user had back, instead of leaving
        # the meter stuck at zero. Only the anchoring entry counts, so undoing an
        # older row leaves the baseline alone.
        should_set, restored = sensor_tasks.baseline_after_delete(
            updated, removed_entry, was_latest=was_latest
        )
        if should_set:
            cfg = sensor_tasks.sensor_config(updated)
            if cfg is not None:
                cfg["baseline"] = restored
        # Only the latest Done or Skip cleared the steps of the job that is open now.
        if was_latest:
            steps.restore(updated, removed_entry)
        # Auto-clear completes a due task with a normal reading, so an undo that made
        # this task due again would only write the same completion once more.
        if (
            updated.get("next_due") is not None
            and sensor_tasks.auto_clears(updated)
            and sensor_watcher.read_condition(self._hass, updated, now=now) is False
        ):
            due_cause.release(updated)
        self._tasks[task_id] = updated
        # A completion of a linked task took stock. Its undo gives that stock back, so
        # a mistaken tick does not leave the count one short.
        self._return_stock_drawn(removed_entry)
        await self._save()
        self._fire(
            EVENT_TASK_UNCOMPLETED,
            self._task_event_data(updated, extra={"ts": ts, "origin": origin}),
        )
        return updated

    async def move_completion(
        self, task_id: str, old_ts: str, new_ts: str
    ) -> dict[str, Any]:
        """Re-timestamp a recorded completion (back-date or correct it).

        Unlike :meth:`update_completion` (metadata only, ``ts`` never moves), this
        edits the timestamp itself and re-derives ``last_completed``/``next_due``
        from the resulting history — the same re-derive :meth:`delete_completion`
        already does, since the moved entry isn't necessarily the new latest.

        Modeled as "undo, then redo at the new time": fires
        ``home_keeper_task_uncompleted`` then ``home_keeper_task_completed`` so
        automations/integrations that already react to those two events see the
        move without a new event type to learn. Both carry no ``origin`` — a move is
        always a user edit from the panel; an integration re-times its own mirror with
        ``delete_completion`` + ``complete_task``, which take the marker. Raises
        ``KeyError`` for an unknown task and ``TaskValidationError`` when no completion
        matches *old_ts*.
        """
        existing = self._tasks.get(task_id)
        if existing is None:
            raise KeyError(task_id)
        # A synced problem task's history is owned by the sync, not the user.
        _reject_synced_problem(existing, None)
        now = dt_util.now()
        _check_moment(new_ts, "new_completed_at", tz=now.tzinfo)
        # A copy, because the move can change the entry in place.
        moved_entry = dict(
            next(
                (e for e in existing.get("completions", []) if e.get("ts") == old_ts),
                {},
            )
        )
        try:
            updated = recurrence.move_completion(
                dict(existing), old_ts, new_ts, now=now, due_time=self._due_time
            )
        except ValueError as err:
            raise models.TaskValidationError(str(err)) from err
        # Mirror recurrence.move_completion's own naive-timestamp qualification so
        # the entry we look up (for the echoed metadata) matches exactly what was
        # persisted, then use its ``ts`` as the completed-event ``when``.
        when_ts = _qualified_ts(new_ts, now)
        if moved_entry:
            self._restamp_last_replaced(updated, moved_entry, moved_to=when_ts)
            sensor_tasks.move_meter_start(updated, moved_entry, when_ts)
        self._tasks[task_id] = updated
        await self._save()
        moved = next(
            (e for e in updated.get("completions", []) if e.get("ts") == when_ts),
            None,
        )
        metadata = {
            key: moved[key]
            for key in models.COMPLETION_METADATA_FIELDS
            if moved and key in moved
        }
        self._fire(
            EVENT_TASK_UNCOMPLETED,
            self._task_event_data(updated, extra={"ts": old_ts, "origin": None}),
        )
        self._fire(
            EVENT_TASK_COMPLETED,
            self._completion_event_data(updated, when_ts, None, metadata=metadata),
        )
        return updated

    async def update_skip(
        self, task_id: str, ts: str, metadata: dict[str, Any]
    ) -> dict[str, Any]:
        """Amend a recorded skip's fields (``note``/``who``, and ``reading``).

        The skip twin of :meth:`update_completion`: edits the entry identified by ISO
        timestamp *ts* without moving ``ts`` or touching the schedule. Correcting the
        ``reading`` on the skip that currently anchors a **usage** meter re-anchors
        ``sensor.baseline`` to it, for the same reason the completion path does — the
        baseline is defined as the reading at the last decision, so leaving it behind
        would make the store contradict its own history.

        Fires ``home_keeper_task_skip_updated`` (carrying ``meter_baseline`` when the
        anchor moved). Raises ``KeyError`` for an unknown task and
        ``TaskValidationError`` when no skip matches *ts*.
        """
        existing = self._tasks.get(task_id)
        if existing is None:
            raise KeyError(task_id)
        # A synced problem task's history is owned by the sync, not the user.
        _reject_synced_problem(existing, None)
        clean_metadata = _edit_metadata(existing, "skips", ts, metadata)
        try:
            updated = recurrence.update_skip(
                dict(existing),
                ts,
                clean_metadata,
                fields=tuple(SKIP_ENTRY_FIELDS),
            )
        except ValueError as err:
            raise models.TaskValidationError(str(err)) from err
        moved_baseline = self._reanchor_from_skip(updated, ts)
        self._tasks[task_id] = updated
        await self._save()
        extra: dict[str, Any] = {"ts": ts}
        if moved_baseline is not None:
            extra["meter_baseline"] = moved_baseline
        self._fire(
            EVENT_TASK_SKIP_UPDATED,
            self._task_event_data(updated, extra=extra),
        )
        return updated

    def _reanchor_from_skip(self, task: dict[str, Any], ts: str) -> float | None:
        """Move a usage meter's baseline to the reading just edited onto skip *ts*.

        The skip twin of :meth:`_reanchor_from_completion`; see it for the reasoning.
        """
        cfg = sensor_tasks.sensor_config(task)
        if cfg is None or cfg.get("mode") != SENSOR_MODE_USAGE:
            return None
        if ts != sensor_tasks.latest_decision_ts(task):
            return None
        entry = next((s for s in task.get("skips", []) if s.get("ts") == ts), None)
        reading = (entry or {}).get("reading")
        if reading is None or reading == cfg.get("baseline"):
            return None
        cfg["baseline"] = reading
        _LOGGER.debug(
            "Re-anchored usage baseline for task %s to %s from an edited skip",
            task.get("id"),
            reading,
        )
        return float(reading)

    async def delete_skip(self, task_id: str, ts: str) -> dict[str, Any]:
        """Remove one skip from a task (undo an accidental or regretted skip).

        Unlike :meth:`delete_completion` there is no schedule to re-derive: a skip
        never set ``last_completed``, and ``next_due`` was advanced at the time rather
        than computed from the log, so recomputing it here would be guesswork about a
        schedule the user may since have moved on from. Deleting the skip that
        anchored a **usage** meter *does* restore the baseline it replaced, recorded
        on it as ``meter_start`` — otherwise the progress the user had stays lost.
        Deleting the last skip of a one-off with no completion makes it due again
        at its ``due`` date (see ``recurrence.remove_skip``).

        Fires ``home_keeper_task_skip_removed``. A ``ts`` that isn't in the log is a
        no-op: no save, and no event announcing the undo of a skip never taken.
        """
        existing = self._tasks.get(task_id)
        if existing is None:
            raise KeyError(task_id)
        _reject_synced_problem(existing, None)
        removed_entry = _log_entry(existing, "skips", ts)
        if removed_entry is None:
            # Copy for the same reason delete_completion's no-op branch does: the
            # contract is "returns the task", and handing back the live stored dict
            # would make this the one path a caller could mutate the store by accident.
            return dict(existing)
        was_latest = ts == sensor_tasks.latest_decision_ts(existing)
        updated = recurrence.remove_skip(dict(existing), ts)
        sensor_tasks.unlink_meter_start(updated, removed_entry)
        should_set, restored = sensor_tasks.baseline_after_delete(
            updated, removed_entry, was_latest=was_latest
        )
        if should_set:
            cfg = sensor_tasks.sensor_config(updated)
            if cfg is not None:
                cfg["baseline"] = restored
        # Only the latest Done or Skip cleared the steps of the job that is open now.
        if was_latest:
            steps.restore(updated, removed_entry)
        self._tasks[task_id] = updated
        await self._save()
        self._fire(
            EVENT_TASK_SKIP_REMOVED,
            self._task_event_data(updated, extra={"ts": ts}),
        )
        return updated

    async def move_skip(self, task_id: str, old_ts: str, new_ts: str) -> dict[str, Any]:
        """Re-timestamp a recorded skip (back-date or correct it).

        The skip twin of :meth:`move_completion`, minus the re-derivation — see
        :meth:`delete_skip` for why a skip's timestamp does not drive the schedule.
        Modelled as a single ``home_keeper_task_skip_updated`` rather than the
        remove/re-add pair ``move_completion`` fires: nothing downstream mirrors a
        skip the way an integration mirrors a completion, so there is no undo/redo
        for a listener to follow. Raises ``KeyError`` for an unknown task and
        ``TaskValidationError`` when no skip matches *old_ts*.
        """
        existing = self._tasks.get(task_id)
        if existing is None:
            raise KeyError(task_id)
        _reject_synced_problem(existing, None)
        now = dt_util.now()
        _check_moment(new_ts, "new_ts", tz=now.tzinfo)
        try:
            updated = recurrence.move_skip(dict(existing), old_ts, new_ts, now=now)
        except ValueError as err:
            raise models.TaskValidationError(str(err)) from err
        old = next(e for e in existing["skips"] if e.get("ts") == old_ts)
        sensor_tasks.move_meter_start(updated, old, _qualified_ts(new_ts, now))
        self._tasks[task_id] = updated
        await self._save()
        self._fire(
            EVENT_TASK_SKIP_UPDATED,
            self._task_event_data(updated, extra={"ts": old_ts}),
        )
        return updated

    async def delete_archived_completion(
        self, asset_id: str, task_id: str, ts: str
    ) -> dict[str, Any]:
        """Remove one completion from an appliance's archived task history.

        Returns the updated asset. Raises ``KeyError`` if the asset is unknown.
        """
        asset = self._assets.get(asset_id)
        if asset is None:
            raise KeyError(asset_id)
        if assets.remove_archived_completion(asset, task_id, ts):
            await self._save()
            # The asset's archived history changed — fire asset_updated so listeners
            # (and the events contract) see it, mirroring every other asset mutation.
            self._fire(
                EVENT_ASSET_UPDATED,
                events.asset_event_data(
                    asset, extra={"changed_fields": ["archived_history"]}
                ),
            )
        return asset

    def _stamp_meter_start(
        self, task: dict[str, Any], when: Any, *, entries: str = "completions"
    ) -> None:
        """Record the pre-reset baseline on the log entry at *when*.

        For a usage task, the entry keeps ``meter_start`` — the meter baseline in
        effect *before* this completion or skip reset it — so undoing it
        (:meth:`delete_completion` / :meth:`delete_skip`) can put the meter back
        exactly where it was. Called before :meth:`_reset_usage_baseline` overwrites
        the baseline. *entries* names the log to stamp into, since both reset the
        meter for the same reason.

        Internal bookkeeping, deliberately not a ``COMPLETION_*_FIELDS`` metadata
        key: it is stamped by the store and survives ``update_completion`` (which
        only touches its ``fields``) and ``move_completion`` (whole-entry).
        """
        cfg = sensor_tasks.sensor_config(task)
        if cfg is None or cfg.get("mode") != SENSOR_MODE_USAGE:
            return
        ts = when.isoformat()
        entry = next((c for c in task.get(entries, []) if c.get("ts") == ts), None)
        if entry is not None:
            entry["meter_start"] = cfg.get("baseline")

    def _reset_usage_baseline(
        self, task: dict[str, Any], reading: float | None
    ) -> None:
        """Re-anchor a usage sensor task's meter baseline to the reading at completion.

        Completing a usage task ("I changed the oil") resets its counter just as
        completing a floating task resets its clock: the next arming is measured from
        the reading at completion. *reading* is resolved once by the caller — the
        number the completion also recorded in its history entry — so the log and the
        anchor are the same figure by construction. ``None`` (the bound entity was
        unavailable, or the caller supplied nothing) clears the baseline so the watcher
        re-anchors on the first valid reading *after* completion rather than measuring
        from the now stale pre-completion baseline, which could otherwise immediately
        re-arm the task if the meter advanced past target while the entity was away.
        """
        cfg = sensor_tasks.sensor_config(task)
        if cfg is None or cfg.get("mode") != SENSOR_MODE_USAGE:
            return
        cfg["baseline"] = reading

    def _stamp_part_replacement(self, task: dict[str, Any], when: Any) -> None:
        """Stamp and draw each part that a completion of *task* replaces.

        A wear part's task replaces its own part. A linked task replaces each of its
        consumable links (#493). A link whose appliance or part is gone is skipped,
        and the rest still draw. The completion entry records, for each part, the
        ``last_replaced`` it overwrote and the stock it really took, so an undo puts
        back each one.
        """
        links = _stock_links(task)
        if not links:
            return
        if _is_use_task(task):
            # A counted wear item's *use* task carries a part source too, because it
            # is derived from the same part. It records that the thing was used once —
            # not that the part was renewed. Without this gate every wear of the jacket
            # would stamp the DWR treatment as done and draw a spare out of inventory,
            # so the count would arm a reminder for maintenance that never happened
            # while the stock quietly emptied.
            return
        # ``as_local`` first (#250): *when* carries the offset the caller supplied — UTC
        # for a completion back-dated through the panel's date picker — and a bare
        # ``.date()`` would take the calendar date in that offset. ``last_replaced`` is
        # a date-only string that ``reconcile`` re-anchors the part's recurrence to, so
        # a one-day shift here shifts the whole wear cycle. The ``hasattr`` guard keeps
        # the true branch a datetime: a plain ``date`` has no ``.date()`` method.
        when_date = _local_date(when)
        # A future completion must not stamp a future date. The appliance refuses a
        # future ``last_replaced``, so the part could not be saved until that day
        # (B05-3).
        when_date = min(when_date, dt_util.as_local(dt_util.now()).date().isoformat())
        entry = _completion_entry(task, when)
        for link in links:
            asset = self._assets.get(link["asset_id"])
            part = assets.find_part(asset, link["part_id"]) if asset else None
            if asset is None or part is None:
                continue
            if entry is not None:
                # The date this completion replaces. An undo puts it back when no
                # other replacement remains (B01-3).
                entry.setdefault(LAST_REPLACED_BEFORE, []).append(
                    {
                        "asset_id": asset.get("id"),
                        "part_id": part.get("id"),
                        "last_replaced": part.get("last_replaced"),
                    }
                )
            part["last_replaced"] = when_date
            # Completing a replacement consumes the link's amount when it states one,
            # and the part's per-use amount otherwise (one whole spare unless the
            # part says otherwise); signal a low/out-of-stock crossing so users can
            # automate a reorder. The stock can be on another part (#589).
            amount = assets.part_draw(part, link.get("quantity"))
            holder, held = assets.stock_owner(self._assets, asset, part)
            before = held.get("stock")
            self._emit_stock_event(
                assets.consume_part_stock(held, quantity=amount), holder, held
            )
            self._stamp_stock_drawn(entry, holder, held, before)

    @staticmethod
    def _stamp_stock_drawn(
        entry: dict[str, Any] | None,
        asset: dict[str, Any],
        part: dict[str, Any],
        before: float | None,
    ) -> None:
        """Record on the completion entry how much stock it really took of *part*.

        ``stock_drawn`` is a list with 1 record for each part that the completion
        took from. It is what :meth:`delete_completion` gives back. It is the amount
        the count really moved, not the amount asked for: the count stops at zero, so
        a completion of an empty part takes nothing and its undo must add nothing.
        Internal bookkeeping like ``meter_start``, so it survives
        ``update_completion`` and ``move_completion``.
        """
        if before is None or entry is None:
            return
        drawn = assets.stock_delta(before, part.get("stock"))
        if drawn >= 0:
            return
        entry.setdefault("stock_drawn", []).append(
            {
                "asset_id": asset.get("id"),
                "part_id": part.get("id"),
                "quantity": -drawn,
            }
        )

    def _return_stock_drawn(self, entry: dict[str, Any]) -> None:
        """Give back the stock a deleted completion took (see ``_stamp_stock_drawn``).

        Does nothing for a part whose appliance, record or count has gone since,
        because there is no count left to correct. A record with no ``quantity`` is from
        before the stock got a new unit (``reconcile.forget_old_stock``). A completion
        stored before a task took a list of parts holds 1 dict, which reads as a list
        of 1.
        """
        # ``stock_drawn`` gives back a draw. ``stock_added`` takes back the restock
        # that a completed buy reminder added (B01-5).
        for key, sign in (("stock_drawn", 1.0), ("stock_added", -1.0)):
            moved = entry.get(key)
            records = moved if isinstance(moved, list) else [moved]
            for record in records:
                if not isinstance(record, dict):
                    continue
                asset = self._assets.get(str(record.get("asset_id")))
                if asset is None:
                    continue
                part = assets.find_part(asset, str(record.get("part_id")))
                if part is None or not assets.part_tracks_stock(part):
                    continue
                quantity = sign * float(record.get("quantity") or 0)
                transition = assets.adjust_part_stock(part, quantity)
                self._emit_stock_event(transition, asset, part)

    def _wear_start(self, task: dict[str, Any]) -> str | None:
        """The date that a time wear *task* counts from when it has no completion.

        It is the date its part was last replaced, as when the task was made
        (:func:`reconcile.reconcile_part_tasks`). Every other task has none.
        """
        source = _part_source(task)
        if (
            not source
            or _is_manual_part_link(task)
            or task.get("recurrence_type") != recurrence.REC_FLOATING
        ):
            return None
        asset = self._assets.get(source["asset_id"])
        part = assets.find_part(asset, source["part_id"]) if asset else None
        if part is None:
            return None
        return _qualify_iso(part.get("last_replaced"), dt_util.now().tzinfo)

    def _restamp_last_replaced(
        self,
        task: dict[str, Any],
        entry: dict[str, Any],
        *,
        moved_to: str | None = None,
    ) -> None:
        """Correct ``last_replaced`` after *entry* was deleted or moved (B01-3).

        *entry* is the entry as it was, and *task* holds the log as it is now. For each
        part that *entry* stamped, the other entries get the right date to put back
        (:mod:`undo_chain`). Then, if the part still shows the date that *entry*
        stamped, the new date comes from the latest completion left in *task* that
        stamped the same part. If none is left, the date that *entry* replaced comes
        back.
        """
        if _is_use_task(task) or LAST_REPLACED_BEFORE not in entry:
            return
        today = dt_util.as_local(dt_util.now()).date().isoformat()
        stamped_date = min(_local_date(entry.get("ts")), today)
        links = _stock_links(task)
        for key, prior in _replaced_before(entry, links).items():
            asset = self._assets.get(key[0])
            part = assets.find_part(asset, key[1]) if asset else None
            current = part.get("last_replaced") if part else None
            chain = {
                c["ts"]: undo_chain.Link(
                    at=datetime.fromisoformat(c["ts"]),
                    before=_replaced_before(c, links)[key],
                    after=min(_local_date(c["ts"]), today),
                )
                for c in task.get("completions") or []
                if c.get("ts") and key in _replaced_before(c, links)
            }
            old = undo_chain.Link(
                at=datetime.fromisoformat(entry["ts"]), before=prior, after=stamped_date
            )
            if moved_to is None:
                undo_chain.remove(chain.values(), old)
            else:
                others = [link for ts, link in chain.items() if ts != moved_to]
                undo_chain.move(others, old, chain[moved_to], current)
            for c in task.get("completions") or []:
                if c.get("ts") in chain:
                    _set_replaced_before(c, key, chain[c["ts"]].before)
            if part is None or current != stamped_date:
                continue
            remaining = [link.after for link in chain.values()]
            part["last_replaced"] = max(remaining) if remaining else prior

    def _stamp_buy_restock(self, task: dict[str, Any], when: Any = None) -> None:
        """On completing an auto-created buy task, restock its part.

        Adds the part's ``restock_quantity`` (default 1, and decimal like every other
        spare quantity — a bottle's worth can be 0.5 of a crate) to ``stock`` and
        emits the resulting stock transition — normally a ``restocked`` crossing, which
        the next buy-task reconcile turns into removal of this now-satisfied reminder.
        Buy tasks never carry a ``part`` source, so ``_stamp_part_replacement`` leaves
        them untouched (no double-mutation).

        The entry also records the level of the part after the restock (``buy_level``).
        If the part is still low, :func:`reconcile.reconcile_buy_tasks` makes the next
        reminder when the part gets lower than that.
        """
        src = _buy_source(task)
        if not src:
            return
        asset = self._assets.get(src["asset_id"])
        if not asset:
            return
        part_id = src.get("part_id")
        part = assets.find_part(asset, part_id) if part_id is not None else None
        if part is not None:
            qty = assets.part_restock_quantity(part)
            before = part.get("stock")
            self._emit_stock_event(assets.adjust_part_stock(part, qty), asset, part)
            # Record the amount the count really moved, so an undo of this
            # completion takes back the same amount (B01-5).
            added = assets.stock_delta(before, part.get("stock"))
            entry = _completion_entry(task, when) if when is not None else None
            if entry is None:
                return
            if added > 0:
                entry["stock_added"] = {
                    "asset_id": asset.get("id"),
                    "part_id": part.get("id"),
                    "quantity": added,
                }
            # With no reorder number there is no level. The next pass removes the task,
            # or it takes the level of the part then.
            if assets.part_has_reorder(part):
                entry[BUY_LEVEL] = _buy_level(part)

    def _emit_stock_event(
        self, transition: str, asset: dict[str, Any], part: dict[str, Any]
    ) -> None:
        """Fire the bus event for a stock *transition* (low / out / restocked), if any.

        Edge-triggered: ``assets.stock_transition`` returns the crossing this change
        caused (or ``none``), so users can automate a reorder / shopping-list add /
        "back in stock" notification however they like.

        These stay the general-purpose hook even now that auto-buy reminders can be
        mirrored onto a configured to-do list (``shopping_sync.py``): that mirror is
        opt-in, covers only parts using ``create_buy_task``, and writes through Home
        Assistant's own ``todo`` services. Home Keeper still owns no shopping
        integration of its own.
        """
        event = _STOCK_EVENT.get(transition)
        if event is not None:
            self._fire(event, events.stock_event_data(asset, part))

    def _emit_stock_crossings(
        self, before: dict[str, Any], after: dict[str, Any]
    ) -> None:
        """Fire the stock event of each part that an edit of an appliance moved.

        An import does not call this. It is a record of a state, so it fires 1 event
        for each appliance and not 1 for each low part.
        ``update_managed_asset`` does not call it either: an owner cannot write the
        stock or the reorder number (:data:`assets.PART_USER_KEYS`).
        """
        for transition, part in assets.stock_crossings(
            before.get("parts") or [], after.get("parts") or []
        ):
            self._emit_stock_event(transition, after, part)

    async def adjust_part_stock(
        self, asset_id: str, part_id: str, delta: float
    ) -> dict[str, Any]:
        """Change a part's on-hand spare quantity by ``delta`` (clamped at zero).

        A part that uses the stock of another part changes that stock.

        Persists and fires the matching edge-triggered stock event once when the
        adjustment crosses a threshold — low-stock, out-of-stock, or restocked (a
        decrease while already low never nags). Returns the part's
        :func:`assets.stock_report`: the new count and the delta really applied.
        Raises ``KeyError`` for an unknown asset or part.
        """
        asset = self._assets.get(asset_id)
        if asset is None:
            raise KeyError(asset_id)
        part = assets.find_part(asset, part_id)
        if part is None:
            raise KeyError(part_id)
        asset, part = assets.stock_owner(self._assets, asset, part)
        before = part.get("stock")
        transition = assets.adjust_part_stock(part, delta)
        await self._save()
        self._emit_stock_event(transition, asset, part)
        return assets.stock_report(part, assets.stock_delta(before, part.get("stock")))
