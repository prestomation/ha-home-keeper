"""WebSocket API for the Home Keeper sidebar panel.

The admin panel uses these typed commands for snappy reads and CRUD without
round-tripping through entities. Each mutation refreshes the coordinator (and
waits on add/delete until the per-task entities appear or disappear).
"""

from __future__ import annotations

import copy
import functools
from collections.abc import Awaitable, Callable
from typing import Any

import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import Unauthorized
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.util import dt as dt_util

from . import (
    appliance_report,
    automatic_skip,
    caller,
    companions,
    cost_summary,
    declarative_companion_sync,
    declarative_presets,
    deprecations,
    devices,
    manuals,
    models,
    notifier,
    options,
    panel_tabs,
    profiles,
    recurrence,
)
from .assets import AssetValidationError
from .backend_i18n import resolve_exception
from .const import (
    COMPLETION_ENTRY_FIELDS,
    OPTION_COST_WINDOWS,
    OPTION_PROFILES,
    REC_FIXED,
    SENSOR_MODE_TEMPLATE,
    SIGNAL_DATA_CHANGED,
)
from .coordinator import (
    HomeKeeperCoordinator,
    async_delete_orphaned_tasks,
    find_coordinator,
    task_has_entities,
)
from .models import TaskValidationError
from .reconcile import has_link_form, refuse_mixed_link_forms
from .schema_validators import finite_float
from .shopping_sync import own_todo_entity_ids
from .task_entities import update_changes_entities
from .transfer_runner import (
    async_export_document,
    async_import_document,
)


def _coordinator(hass: HomeAssistant) -> HomeKeeperCoordinator | None:
    return find_coordinator(hass)


def _err(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
    code: str,
    key: str,
    **params: Any,
) -> None:
    """Send a websocket error with text localized to ``hass.config.language``.

    ``connection.send_error`` needs the final string immediately — unlike a
    ``ServiceValidationError``'s ``translation_key``, nothing downstream localizes
    it later — so it's resolved here from the same ``exceptions`` strings.json
    category via :func:`backend_i18n.resolve_exception`. See ``backend_i18n.py``.
    """
    text = resolve_exception(hass.config.language, key, **params)
    connection.send_error(msg["id"], code, text)


def _not_loaded(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    _err(hass, connection, msg, "not_loaded", "integration_not_loaded")


def _area_ok(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
    payload: dict,
) -> bool:
    """Validate a payload's area_id against HA areas; send an error if unknown."""
    area_id = payload.get("area_id")
    if devices.area_exists(hass, area_id):
        return True
    _err(hass, connection, msg, "invalid_area", "unknown_area", area_id=area_id)
    return False


def _check_template_binding(
    connection: websocket_api.ActiveConnection, payload: dict
) -> None:
    """Refuse a ``template``-mode sensor binding from a non-admin connection.

    The websocket twin of ``_verify_template_binding`` in ``__init__.py``. These task
    commands are open to every signed-in user, like the services, but Home Keeper
    renders a template binding, and Jinja reaches registry helpers a non-admin cannot
    otherwise enumerate. So only the mode is admin-only. Home Assistant answers the
    raised ``Unauthorized`` with the ``unauthorized`` error code.
    """
    sensor = payload.get("sensor")
    if (
        isinstance(sensor, dict)
        and sensor.get("mode") == SENSOR_MODE_TEMPLATE
        and not connection.user.is_admin
    ):
        raise Unauthorized


# The three-argument shape Home Assistant calls a command with, and the
# four-argument one the handlers below are written against — same thing plus the
# resolved coordinator. ``_with_coordinator`` turns the second into the first.
_Command = Callable[
    [HomeAssistant, websocket_api.ActiveConnection, dict[str, Any]], Awaitable[None]
]
_Handler = Callable[
    [
        HomeAssistant,
        websocket_api.ActiveConnection,
        dict[str, Any],
        HomeKeeperCoordinator,
    ],
    Awaitable[None],
]

# Which ``exceptions`` string a store KeyError reports under, per id field.
_NOT_FOUND_KEYS = {"task_id": "task_not_found", "asset_id": "asset_not_found"}


def _with_coordinator(
    *, not_found: str | None = None
) -> Callable[[_Handler], _Command]:
    """Resolve the coordinator for a command, and translate the store's exceptions.

    Every command needs the loaded coordinator and answers ``integration_not_loaded``
    without one; nearly every mutating one then turns the same store exceptions into
    the same websocket errors. Both live here rather than pasted at the top of each
    handler. The wrapped handler receives the coordinator as a fourth argument and
    the decorated result keeps the three-argument signature HA calls.

    ``not_found`` names the message field a store ``KeyError`` reports (``task_id``
    or ``asset_id``); omit it and a ``KeyError`` propagates, which is what a handler
    with its own not-found message (``unknown_part``, ``unknown_document``) wants.
    """

    def decorate(handler: _Handler) -> _Command:
        @functools.wraps(handler)
        async def wrapped(
            hass: HomeAssistant,
            connection: websocket_api.ActiveConnection,
            msg: dict[str, Any],
        ) -> None:
            coord = _coordinator(hass)
            if coord is None:
                _not_loaded(hass, connection, msg)
                return
            try:
                await handler(hass, connection, msg, coord)
            except KeyError:
                if not_found is None:
                    raise
                _err(
                    hass,
                    connection,
                    msg,
                    "not_found",
                    _NOT_FOUND_KEYS[not_found],
                    **{not_found: msg[not_found]},
                )
            except TaskValidationError as err:
                _err(
                    hass,
                    connection,
                    msg,
                    "invalid_task",
                    "invalid_task",
                    error=str(err),
                )
            except AssetValidationError as err:
                _err(
                    hass,
                    connection,
                    msg,
                    "invalid_asset",
                    "invalid_asset",
                    error=str(err),
                )
            except options.ProfileInUseError as err:
                _err(
                    hass,
                    connection,
                    msg,
                    "profile_in_use",
                    "profile_in_use",
                    profiles=err.profiles,
                    notifications=err.notifications,
                )

        return wrapped

    return decorate


@callback
def async_register(hass: HomeAssistant) -> None:
    """Register all Home Keeper websocket commands."""
    websocket_api.async_register_command(hass, caller.websocket(ws_subscribe))
    websocket_api.async_register_command(hass, caller.websocket(ws_get_tasks))
    websocket_api.async_register_command(hass, caller.websocket(ws_add_task))
    websocket_api.async_register_command(hass, caller.websocket(ws_update_task))
    websocket_api.async_register_command(hass, caller.websocket(ws_delete_task))
    websocket_api.async_register_command(
        hass, caller.websocket(ws_delete_orphaned_tasks)
    )
    websocket_api.async_register_command(hass, caller.websocket(ws_set_task_consumable))
    websocket_api.async_register_command(hass, caller.websocket(ws_complete_task))
    websocket_api.async_register_command(hass, caller.websocket(ws_update_completion))
    websocket_api.async_register_command(hass, caller.websocket(ws_move_completion))
    websocket_api.async_register_command(hass, caller.websocket(ws_delete_completion))
    websocket_api.async_register_command(
        hass, caller.websocket(ws_delete_archived_completion)
    )
    websocket_api.async_register_command(hass, caller.websocket(ws_snooze_task))
    websocket_api.async_register_command(hass, caller.websocket(ws_skip_task))
    websocket_api.async_register_command(hass, caller.websocket(ws_check_step))
    websocket_api.async_register_command(hass, caller.websocket(ws_set_due_today))
    websocket_api.async_register_command(hass, caller.websocket(ws_move_occurrence))
    websocket_api.async_register_command(
        hass, caller.websocket(ws_upcoming_occurrences)
    )
    websocket_api.async_register_command(hass, caller.websocket(ws_update_skip))
    websocket_api.async_register_command(hass, caller.websocket(ws_move_skip))
    websocket_api.async_register_command(hass, caller.websocket(ws_delete_skip))
    websocket_api.async_register_command(hass, caller.websocket(ws_get_assets))
    websocket_api.async_register_command(hass, caller.websocket(ws_add_asset))
    websocket_api.async_register_command(hass, caller.websocket(ws_update_asset))
    websocket_api.async_register_command(hass, caller.websocket(ws_delete_asset))
    websocket_api.async_register_command(hass, caller.websocket(ws_archive_asset))
    websocket_api.async_register_command(hass, caller.websocket(ws_restore_asset))
    websocket_api.async_register_command(hass, caller.websocket(ws_adjust_part_stock))
    websocket_api.async_register_command(hass, caller.websocket(ws_add_asset_document))
    websocket_api.async_register_command(
        hass, caller.websocket(ws_remove_asset_document)
    )
    websocket_api.async_register_command(
        hass, caller.websocket(ws_update_asset_document)
    )
    websocket_api.async_register_command(hass, caller.websocket(ws_sign_document_url))
    websocket_api.async_register_command(hass, caller.websocket(ws_remove_part_file))
    websocket_api.async_register_command(hass, caller.websocket(ws_sign_part_file_url))
    websocket_api.async_register_command(hass, caller.websocket(ws_remove_task_photo))
    websocket_api.async_register_command(
        hass, caller.websocket(ws_set_task_photo_cover)
    )
    websocket_api.async_register_command(
        hass, caller.websocket(ws_sign_task_photo_urls)
    )
    websocket_api.async_register_command(
        hass, caller.websocket(ws_export_appliance_report)
    )
    websocket_api.async_register_command(hass, caller.websocket(ws_export_data))
    websocket_api.async_register_command(hass, caller.websocket(ws_import_data))
    websocket_api.async_register_command(hass, caller.websocket(ws_get_options))
    websocket_api.async_register_command(hass, caller.websocket(ws_get_spend))
    websocket_api.async_register_command(hass, caller.websocket(ws_set_options))
    websocket_api.async_register_command(hass, caller.websocket(ws_get_companions))
    websocket_api.async_register_command(hass, caller.websocket(ws_get_panel_tabs))
    websocket_api.async_register_command(hass, caller.websocket(ws_get_profiles))
    websocket_api.async_register_command(
        hass, caller.websocket(ws_list_declarative_companions)
    )
    websocket_api.async_register_command(
        hass, caller.websocket(ws_add_declarative_companion)
    )
    websocket_api.async_register_command(
        hass, caller.websocket(ws_update_declarative_companion)
    )
    websocket_api.async_register_command(
        hass, caller.websocket(ws_delete_declarative_companion)
    )
    websocket_api.async_register_command(
        hass, caller.websocket(ws_list_declarative_presets)
    )
    websocket_api.async_register_command(
        hass, caller.websocket(ws_preview_declarative_companion)
    )
    websocket_api.async_register_command(
        hass, caller.websocket(ws_installed_integrations)
    )
    websocket_api.async_register_command(hass, caller.websocket(ws_list_entity_keys))


@websocket_api.websocket_command({vol.Required("type"): "home_keeper/subscribe"})
@callback
def ws_subscribe(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Send an empty message now and after each change of the data.

    Open to each signed-in user: the message holds no data, and the page then reads the
    data with the commands that it can already use. The subscription is on the
    dispatcher and not on the store, so it stays after a reload of the entry.
    """

    @callback
    def _changed() -> None:
        connection.send_message(websocket_api.event_message(msg["id"], {}))

    connection.subscriptions[msg["id"]] = async_dispatcher_connect(
        hass, SIGNAL_DATA_CHANGED, _changed
    )
    connection.send_result(msg["id"])
    _changed()


@websocket_api.websocket_command({vol.Required("type"): "home_keeper/get_tasks"})
@websocket_api.async_response
@_with_coordinator()
async def ws_get_tasks(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
    coord: HomeKeeperCoordinator,
) -> None:
    connection.send_result(msg["id"], {"tasks": coord.store.list_tasks()})


@websocket_api.websocket_command(
    {
        vol.Required("type"): "home_keeper/add_task",
        vol.Required("task"): dict,
    }
)
@websocket_api.async_response
@_with_coordinator()
async def ws_add_task(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
    coord: HomeKeeperCoordinator,
) -> None:
    # Lazy: ``__init__`` imports this module at setup, so a module-level import
    # back would be a cycle. The service schema is the 1 check of the fields. A
    # ``vol.Invalid`` goes to Home Assistant, which answers ``invalid_format``.
    from . import ADD_TASK_SCHEMA

    fields = ADD_TASK_SCHEMA(msg["task"])
    _check_template_binding(connection, fields)
    if not _area_ok(hass, connection, msg, fields):
        return
    task = await coord.store.add_task(fields)
    # The same split repair as the service (``devices.async_heal_after_contribution``).
    # Wait for the entities when the repair ran or the new task owns some; else a
    # refresh suffices.
    healed = await devices.async_heal_after_contribution(
        hass, coord.entry, coord.store, task
    )
    if healed or task_has_entities(task):
        await coord.async_refresh_entities()
    else:
        await coord.async_request_refresh()
    connection.send_result(msg["id"], {"task": task})


@websocket_api.websocket_command(
    {
        vol.Required("type"): "home_keeper/update_task",
        vol.Required("task_id"): str,
        vol.Required("updates"): dict,
    }
)
@websocket_api.async_response
@_with_coordinator(not_found="task_id")
async def ws_update_task(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
    coord: HomeKeeperCoordinator,
) -> None:
    # Lazy for the reason in ``ws_add_task``. The service schema also needs
    # ``task_id``, so it goes in for the check and comes out after.
    from . import UPDATE_TASK_SCHEMA

    fields = UPDATE_TASK_SCHEMA({**msg["updates"], "task_id": msg["task_id"]})
    del fields["task_id"]
    _check_template_binding(connection, fields)
    if not _area_ok(hass, connection, msg, fields):
        return
    before = coord.store.get_task(msg["task_id"])
    task = await coord.store.update_task(msg["task_id"], fields)
    # Only a change of the per-task entities of a task on a device waits for the
    # platforms; otherwise a coordinator refresh is enough.
    if update_changes_entities(before, task):
        await coord.async_refresh_entities()
    else:
        await coord.async_request_refresh()
    connection.send_result(msg["id"], {"task": task})


@websocket_api.websocket_command(
    {
        vol.Required("type"): "home_keeper/delete_task",
        vol.Required("task_id"): str,
        vol.Optional("force", default=False): bool,
    }
)
@websocket_api.async_response
@_with_coordinator()
async def ws_delete_task(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
    coord: HomeKeeperCoordinator,
) -> None:
    existing = coord.store.get_task(msg["task_id"])
    await coord.store.delete_task(msg["task_id"], force=msg.get("force", False))
    # Wait for the platforms only if the deleted task owned per-task entities.
    if task_has_entities(existing):
        await coord.async_refresh_entities()
    else:
        await coord.async_request_refresh()
    connection.send_result(msg["id"], {"ok": True})


@websocket_api.websocket_command(
    {vol.Required("type"): "home_keeper/delete_orphaned_tasks"}
)
@websocket_api.require_admin
@websocket_api.async_response
@_with_coordinator()
async def ws_delete_orphaned_tasks(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
    coord: HomeKeeperCoordinator,
) -> None:
    # Admin-only, like its service twin: it deletes tasks in bulk.
    deleted = await async_delete_orphaned_tasks(coord)
    connection.send_result(msg["id"], {"deleted": deleted})


@websocket_api.websocket_command(
    {
        vol.Required("type"): "home_keeper/set_task_consumable",
        vol.Required("task_id"): str,
        # Both null clears the links; both set links the task to that 1 part. Send
        # both keys, or `parts` (`has_link_form`).
        vol.Optional("asset_id"): vol.Any(str, None),
        vol.Optional("part_id"): vol.Any(str, None),
        # What this one task takes; absent, the part's own per-use amount decides.
        vol.Optional("quantity"): vol.Any(vol.Coerce(float), None),
        # The whole list of links (#493); an empty list clears them. Ids only.
        vol.Optional("parts"): [
            {
                vol.Required("asset_id"): str,
                vol.Required("part_id"): str,
                vol.Optional("quantity"): vol.Any(vol.Coerce(float), None),
            }
        ],
    }
)
@websocket_api.async_response
@_with_coordinator(not_found="task_id")
async def ws_set_task_consumable(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
    coord: HomeKeeperCoordinator,
) -> None:
    # Before the store: a refused message changes nothing. Home Assistant answers a
    # vol.Invalid with invalid_format, the code the old schema gave.
    if not has_link_form(msg):
        raise vol.Invalid("send parts, or both asset_id and part_id")
    deprecations.warn_single_consumable_link(
        msg, deprecations.WS_SINGLE_CONSUMABLE_LINK
    )
    if "parts" in msg:
        refuse_mixed_link_forms(msg)
        task = await coord.store.set_task_consumables(msg["task_id"], msg["parts"])
    else:
        task = await coord.store.set_task_consumable(
            msg["task_id"],
            msg.get("asset_id"),
            msg.get("part_id"),
            quantity=msg.get("quantity"),
        )
    # Linking only rewrites the task's source; the per-task entity set is unchanged,
    # so a refresh is enough (no entry reload).
    await coord.async_request_refresh()
    connection.send_result(msg["id"], {"task": task})


def _ws_metadata(msg: dict[str, Any]) -> dict[str, Any]:
    """Lift the optional per-completion keys out of a websocket message.

    Driven off the shared field list rather than a local literal so a new completion
    field reaches the store instead of being silently dropped here.
    """
    return {k: msg[k] for k in COMPLETION_ENTRY_FIELDS if k in msg}


@websocket_api.websocket_command(
    {
        vol.Required("type"): "home_keeper/complete_task",
        vol.Required("task_id"): str,
        vol.Optional("completed_at"): str,
        vol.Optional("note"): str,
        vol.Optional("cost"): vol.Coerce(float),
        vol.Optional("photo"): str,
        vol.Optional("who"): str,
        vol.Optional("reading"): vol.Coerce(float),
    }
)
@websocket_api.async_response
@_with_coordinator(not_found="task_id")
async def ws_complete_task(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
    coord: HomeKeeperCoordinator,
) -> None:
    completed_at = None
    if "completed_at" in msg:
        completed_at = dt_util.parse_datetime(msg["completed_at"])
        if completed_at is None:
            _err(hass, connection, msg, "invalid_format", "invalid_completed_at")
            return
    try:
        task = await coord.store.complete_task(
            msg["task_id"], completed_at, metadata=_ws_metadata(msg)
        )
    except TaskValidationError as err:
        # Not the decorator's generic "that task is invalid": a refused completion
        # (a required field missing, a tag scan demanded) reads differently.
        _err(hass, connection, msg, "not_allowed", "complete_failed", error=str(err))
        return
    # Completing an auto-buy task bumps stock (restocked) → its reminder is removed;
    # settle so those device entities are (un)registered (else a plain refresh).
    await coord.async_settle_buy_tasks()
    connection.send_result(msg["id"], {"task": task})


@websocket_api.websocket_command(
    {
        vol.Required("type"): "home_keeper/update_completion",
        vol.Required("task_id"): str,
        vol.Required("ts"): str,
        vol.Optional("note"): str,
        vol.Optional("cost"): vol.Coerce(float),
        vol.Optional("photo"): str,
        vol.Optional("who"): str,
        vol.Optional("reading"): vol.Coerce(float),
    }
)
@websocket_api.async_response
@_with_coordinator(not_found="task_id")
async def ws_update_completion(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
    coord: HomeKeeperCoordinator,
) -> None:
    task = await coord.store.update_completion(
        msg["task_id"], msg["ts"], _ws_metadata(msg)
    )
    await coord.async_request_refresh()
    connection.send_result(msg["id"], {"task": task})


@websocket_api.websocket_command(
    {
        vol.Required("type"): "home_keeper/move_completion",
        vol.Required("task_id"): str,
        vol.Required("old_ts"): str,
        vol.Required("new_ts"): str,
    }
)
@websocket_api.async_response
@_with_coordinator(not_found="task_id")
async def ws_move_completion(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
    coord: HomeKeeperCoordinator,
) -> None:
    task = await coord.store.move_completion(
        msg["task_id"], msg["old_ts"], msg["new_ts"]
    )
    await coord.async_request_refresh()
    connection.send_result(msg["id"], {"task": task})


@websocket_api.websocket_command(
    {
        vol.Required("type"): "home_keeper/delete_completion",
        vol.Required("task_id"): str,
        vol.Required("ts"): str,
    }
)
@websocket_api.async_response
@_with_coordinator(not_found="task_id")
async def ws_delete_completion(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
    coord: HomeKeeperCoordinator,
) -> None:
    task = await coord.store.delete_completion(msg["task_id"], msg["ts"])
    # The undo can give stock back to a part and lift it above its reorder point, which
    # removes its Buy task; settle it (else a plain refresh).
    await coord.async_settle_buy_tasks()
    connection.send_result(msg["id"], {"task": task})


# ── Snooze and skip ──────────────────────────────────────────────────────────
#
# The panel talks websocket, so these exist for it to have anything to call; the
# ``home_keeper.snooze_task`` / ``skip_task`` services remain the integration contract
# and these delegate to the same store methods. ``until`` is an ISO string here rather
# than the service's ``hours``/``until`` pair: the panel resolves its preset to a real
# instant before sending, so the wire carries the answer, not the arithmetic.


@websocket_api.websocket_command(
    {
        vol.Required("type"): "home_keeper/snooze_task",
        vol.Required("task_id"): str,
        vol.Required("until"): str,
    }
)
@websocket_api.async_response
async def ws_snooze_task(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    until = dt_util.parse_datetime(msg["until"])
    if until is None:
        _err(hass, connection, msg, "not_allowed", "invalid_task", error=msg["until"])
        return
    if until.tzinfo is None:
        until = until.replace(tzinfo=dt_util.now().tzinfo)
    coord = _coordinator(hass)
    if coord is None:
        _not_loaded(hass, connection, msg)
        return
    try:
        task = await coord.store.snooze_task(msg["task_id"], until)
    except KeyError:
        _err(
            hass, connection, msg, "not_found", "task_not_found", task_id=msg["task_id"]
        )
        return
    except TaskValidationError as err:
        _err(hass, connection, msg, "not_allowed", "invalid_task", error=str(err))
        return
    await coord.async_request_refresh()
    connection.send_result(msg["id"], {"task": task})


@websocket_api.websocket_command(
    {
        vol.Required("type"): "home_keeper/move_occurrence",
        vol.Required("task_id"): str,
        vol.Required("occurrence"): str,
        vol.Required("to"): str,
    }
)
@websocket_api.async_response
async def ws_move_occurrence(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Move one date of a fixed task's schedule (``home_keeper.move_occurrence``)."""
    zone = dt_util.now().tzinfo
    moments = []
    for key in ("occurrence", "to"):
        moment = dt_util.parse_datetime(msg[key])
        if moment is None:
            _err(hass, connection, msg, "not_allowed", "invalid_task", error=msg[key])
            return
        moments.append(moment if moment.tzinfo else moment.replace(tzinfo=zone))
    coord = _coordinator(hass)
    if coord is None:
        _not_loaded(hass, connection, msg)
        return
    try:
        task = await coord.store.move_occurrence(msg["task_id"], *moments)
    except KeyError:
        _err(
            hass, connection, msg, "not_found", "task_not_found", task_id=msg["task_id"]
        )
        return
    except TaskValidationError as err:
        _err(hass, connection, msg, "not_allowed", "invalid_task", error=str(err))
        return
    await coord.async_request_refresh()
    connection.send_result(msg["id"], {"task": task})


@websocket_api.websocket_command(
    {
        vol.Required("type"): "home_keeper/upcoming_occurrences",
        vol.Optional("task_id"): str,
        vol.Optional("rrule"): str,
        vol.Optional("anchor"): str,
        vol.Optional("active_season"): vol.Any(dict, list, None),
        vol.Optional("automatic_skip"): vol.Any(dict, None),
        vol.Optional("count", default=4): vol.All(int, vol.Range(min=1, max=12)),
    }
)
@websocket_api.async_response
async def ws_upcoming_occurrences(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """The next dates of a fixed schedule: a stored task's, or a draft's.

    With ``task_id`` it reads the stored task, moves included (the panel's Upcoming
    block and the card's "A later date" list). With ``rrule`` and ``anchor`` it reads
    a draft, so the task form previews the dates with the same engine that will
    compute them. Read-only. A bad draft rule, or a draft rule with no date in its
    season, answers ``invalid_rule`` with the message that ``models`` gives, which
    the form shows as is. The expansion runs in the executor.

    ``skip_at`` is when Automatic skip skips a date: the date that a stored task shows,
    or the first date of a draft. It is ``null`` when that never happens. With
    ``task_id``, ``automatic_skip`` asks for the answer that a new setting would give.
    """
    now = dt_util.now()
    task: dict[str, Any]
    if "task_id" in msg:
        coord = _coordinator(hass)
        if coord is None:
            _not_loaded(hass, connection, msg)
            return
        stored = coord.data.get(msg["task_id"])
        if stored is None:
            _err(
                hass,
                connection,
                msg,
                "not_found",
                "task_not_found",
                task_id=msg["task_id"],
            )
            return
        task = stored
        if "automatic_skip" in msg:
            try:
                late = models.normalize_automatic_skip(
                    msg["automatic_skip"],
                    stored["recurrence_type"],
                    stored.get("managed_by"),
                )
            except TaskValidationError as err:
                _err(
                    hass,
                    connection,
                    msg,
                    "invalid_rule",
                    "invalid_task",
                    error=str(err),
                )
                return
            task = {**stored, "automatic_skip": late}
    else:
        try:
            task = {
                "recurrence_type": REC_FIXED,
                "rrule": models.normalize_rrule(msg.get("rrule") or ""),
                "anchor": _draft_anchor(msg.get("anchor"), now),
                "active_season": models.normalize_active_season(msg["active_season"])
                if msg.get("active_season")
                else None,
            }
            if late := models.normalize_automatic_skip(
                msg.get("automatic_skip"), REC_FIXED, None
            ):
                task["automatic_skip"] = late
            # The season check is the bounded season walk, so it runs in the
            # executor too.
            await hass.async_add_executor_job(models.require_season_date, task)
        except TaskValidationError as err:
            _err(hass, connection, msg, "invalid_rule", "invalid_task", error=str(err))
            return
    if task.get("recurrence_type") != REC_FIXED:
        connection.send_result(msg["id"], {"occurrences": [], "skip_at": None})
        return
    # The walk is CPU work, so it runs in the executor, on a copy of the task: a
    # write on the loop cannot change the dict while the walk reads it.
    task = copy.deepcopy(task)
    rows = await hass.async_add_executor_job(
        functools.partial(
            recurrence.upcoming_occurrences, task, now=now, count=msg["count"]
        )
    )
    if "task_id" not in msg and rows:
        # A draft has no due date. The form shows the limit of its first date.
        task["next_due"] = rows[0]["start"]
    skip_at = await hass.async_add_executor_job(
        functools.partial(automatic_skip.limit_of, task, now=now)
    )
    connection.send_result(
        msg["id"],
        {"occurrences": rows, "skip_at": skip_at.isoformat() if skip_at else None},
    )


def _draft_anchor(value: str | None, now: Any) -> str:
    """A draft's anchor as an aware ISO string; a naive one is read in HA's zone."""
    moment = dt_util.parse_datetime(value) if value else None
    if moment is None:
        raise TaskValidationError(f"invalid anchor datetime: {value!r}")
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=now.tzinfo)
    return str(moment.replace(microsecond=0).isoformat())


@websocket_api.websocket_command(
    {
        vol.Required("type"): "home_keeper/skip_task",
        vol.Required("task_id"): str,
        vol.Optional("metadata"): dict,
    }
)
@websocket_api.async_response
async def ws_skip_task(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    coord = _coordinator(hass)
    if coord is None:
        _not_loaded(hass, connection, msg)
        return
    try:
        task = await coord.store.skip_task(msg["task_id"], metadata=msg.get("metadata"))
    except KeyError:
        _err(
            hass, connection, msg, "not_found", "task_not_found", task_id=msg["task_id"]
        )
        return
    except TaskValidationError as err:
        _err(hass, connection, msg, "not_allowed", "invalid_task", error=str(err))
        return
    await coord.async_request_refresh()
    connection.send_result(msg["id"], {"task": task})


@websocket_api.websocket_command(
    {
        vol.Required("type"): "home_keeper/check_step",
        vol.Required("task_id"): str,
        # An id only. The service also takes the text of the step.
        vol.Required("step_id"): str,
        # The new value, never "the opposite" of the stored one.
        vol.Required("done"): bool,
    }
)
@websocket_api.async_response
@_with_coordinator(not_found="task_id")
async def ws_check_step(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
    coord: HomeKeeperCoordinator,
) -> None:
    try:
        task = await coord.store.check_step(msg["task_id"], msg["step_id"], msg["done"])
    except KeyError:
        if coord.store.get_task(msg["task_id"]) is None:
            raise
        _err(hass, connection, msg, "not_found", "unknown_step", step_id=msg["step_id"])
        return
    await coord.async_request_refresh()
    connection.send_result(msg["id"], {"task": task})


@websocket_api.websocket_command(
    {
        vol.Required("type"): "home_keeper/set_due_today",
        vol.Required("task_id"): str,
    }
)
@websocket_api.async_response
async def ws_set_due_today(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    coord = _coordinator(hass)
    if coord is None:
        _not_loaded(hass, connection, msg)
        return
    try:
        task = await coord.store.set_due_today(msg["task_id"])
    except KeyError:
        _err(
            hass, connection, msg, "not_found", "task_not_found", task_id=msg["task_id"]
        )
        return
    except TaskValidationError as err:
        _err(hass, connection, msg, "not_allowed", "invalid_task", error=str(err))
        return
    await coord.async_request_refresh()
    connection.send_result(msg["id"], {"task": task})


@websocket_api.websocket_command(
    {
        vol.Required("type"): "home_keeper/update_skip",
        vol.Required("task_id"): str,
        vol.Required("ts"): str,
        vol.Required("metadata"): dict,
    }
)
@websocket_api.async_response
async def ws_update_skip(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    coord = _coordinator(hass)
    if coord is None:
        _not_loaded(hass, connection, msg)
        return
    try:
        task = await coord.store.update_skip(msg["task_id"], msg["ts"], msg["metadata"])
    except KeyError:
        _err(
            hass, connection, msg, "not_found", "task_not_found", task_id=msg["task_id"]
        )
        return
    except TaskValidationError as err:
        _err(hass, connection, msg, "not_allowed", "invalid_task", error=str(err))
        return
    await coord.async_request_refresh()
    connection.send_result(msg["id"], {"task": task})


@websocket_api.websocket_command(
    {
        vol.Required("type"): "home_keeper/move_skip",
        vol.Required("task_id"): str,
        vol.Required("old_ts"): str,
        vol.Required("new_ts"): str,
    }
)
@websocket_api.async_response
async def ws_move_skip(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    coord = _coordinator(hass)
    if coord is None:
        _not_loaded(hass, connection, msg)
        return
    try:
        task = await coord.store.move_skip(msg["task_id"], msg["old_ts"], msg["new_ts"])
    except KeyError:
        _err(
            hass, connection, msg, "not_found", "task_not_found", task_id=msg["task_id"]
        )
        return
    except TaskValidationError as err:
        _err(hass, connection, msg, "not_allowed", "invalid_task", error=str(err))
        return
    await coord.async_request_refresh()
    connection.send_result(msg["id"], {"task": task})


@websocket_api.websocket_command(
    {
        vol.Required("type"): "home_keeper/delete_skip",
        vol.Required("task_id"): str,
        vol.Required("ts"): str,
    }
)
@websocket_api.async_response
async def ws_delete_skip(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    coord = _coordinator(hass)
    if coord is None:
        _not_loaded(hass, connection, msg)
        return
    try:
        task = await coord.store.delete_skip(msg["task_id"], msg["ts"])
    except KeyError:
        _err(
            hass, connection, msg, "not_found", "task_not_found", task_id=msg["task_id"]
        )
        return
    except TaskValidationError as err:
        _err(hass, connection, msg, "not_allowed", "invalid_task", error=str(err))
        return
    await coord.async_request_refresh()
    connection.send_result(msg["id"], {"task": task})


@websocket_api.websocket_command(
    {
        vol.Required("type"): "home_keeper/delete_archived_completion",
        vol.Required("asset_id"): str,
        vol.Required("task_id"): str,
        vol.Required("ts"): str,
    }
)
@websocket_api.require_admin
@websocket_api.async_response
@_with_coordinator(not_found="asset_id")
async def ws_delete_archived_completion(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
    coord: HomeKeeperCoordinator,
) -> None:
    asset = await coord.store.delete_archived_completion(
        msg["asset_id"], msg["task_id"], msg["ts"]
    )
    await coord.async_request_refresh()
    connection.send_result(msg["id"], {"asset": asset})


@websocket_api.websocket_command({vol.Required("type"): "home_keeper/get_assets"})
@websocket_api.async_response
@_with_coordinator()
async def ws_get_assets(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
    coord: HomeKeeperCoordinator,
) -> None:
    """Return the appliances in full, to every user.

    Not ``require_admin``: the panel shows the appliances to every user as a read
    view, and the dashboard card reads them to resolve a task's card links. The
    writes to an appliance are admin-only.
    """
    connection.send_result(msg["id"], {"assets": coord.store.list_assets()})


@websocket_api.websocket_command(
    {
        vol.Required("type"): "home_keeper/add_asset",
        vol.Required("asset"): dict,
    }
)
@websocket_api.require_admin
@websocket_api.async_response
@_with_coordinator()
async def ws_add_asset(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
    coord: HomeKeeperCoordinator,
) -> None:
    if not _area_ok(hass, connection, msg, msg["asset"]):
        return
    asset = await coord.store.add_asset(msg["asset"])
    await devices.async_apply_asset_change(hass, coord.entry, coord.store)
    # Re-read so the response carries the provisioned device_id.
    connection.send_result(
        msg["id"], {"asset": coord.store.get_asset(asset["id"]) or asset}
    )


@websocket_api.websocket_command(
    {
        vol.Required("type"): "home_keeper/update_asset",
        vol.Required("asset_id"): str,
        vol.Required("updates"): dict,
    }
)
@websocket_api.require_admin
@websocket_api.async_response
@_with_coordinator(not_found="asset_id")
async def ws_update_asset(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
    coord: HomeKeeperCoordinator,
) -> None:
    if not _area_ok(hass, connection, msg, msg["updates"]):
        return
    before = dict(coord.store.get_asset(msg["asset_id"]) or {})
    asset = await coord.store.update_asset(msg["asset_id"], msg["updates"])
    # A no-op edit must not reconcile the devices and entities (#467 audit, R2).
    if asset != before:
        await devices.async_apply_asset_change(hass, coord.entry, coord.store)
    connection.send_result(
        msg["id"], {"asset": coord.store.get_asset(asset["id"]) or asset}
    )


@websocket_api.websocket_command(
    {
        vol.Required("type"): "home_keeper/delete_asset",
        vol.Required("asset_id"): str,
        # Bypass a managed appliance's deletion protection, like ``delete_task``.
        vol.Optional("force", default=False): bool,
    }
)
@websocket_api.require_admin
@websocket_api.async_response
@_with_coordinator()
async def ws_delete_asset(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
    coord: HomeKeeperCoordinator,
) -> None:
    # Lazy: ``__init__`` imports this module at setup, so a module-level import
    # back would be a cycle (the same idiom ``store``/``manuals`` use).
    from . import _delete_asset

    await _delete_asset(hass, coord, msg["asset_id"], force=msg.get("force", False))
    connection.send_result(msg["id"], {"ok": True})


@websocket_api.websocket_command(
    {
        vol.Required("type"): "home_keeper/archive_asset",
        vol.Required("asset_id"): str,
    }
)
@websocket_api.require_admin
@websocket_api.async_response
@_with_coordinator()
async def ws_archive_asset(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
    coord: HomeKeeperCoordinator,
) -> None:
    asset = await coord.store.archive_asset(msg["asset_id"])
    if asset is None:
        _err(
            hass,
            connection,
            msg,
            "not_found",
            "asset_not_found",
            asset_id=msg["asset_id"],
        )
        return
    connection.send_result(msg["id"], {"asset": asset})


@websocket_api.websocket_command(
    {
        vol.Required("type"): "home_keeper/restore_asset",
        vol.Required("asset_id"): str,
    }
)
@websocket_api.require_admin
@websocket_api.async_response
@_with_coordinator()
async def ws_restore_asset(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
    coord: HomeKeeperCoordinator,
) -> None:
    asset = await coord.store.restore_asset(msg["asset_id"])
    if asset is None:
        _err(
            hass,
            connection,
            msg,
            "not_found",
            "asset_not_found",
            asset_id=msg["asset_id"],
        )
        return
    connection.send_result(msg["id"], {"asset": asset})


@websocket_api.websocket_command(
    {
        vol.Required("type"): "home_keeper/adjust_part_stock",
        vol.Required("asset_id"): str,
        vol.Required("part_id"): str,
        # Fractional, like stock itself — 0.33 of a bottle is a real adjustment.
        # ``finite_float`` refuses NaN and both infinities, which Coerce(float)
        # accepts from the text "nan" and "inf" (B05-5). Never use infinite
        # Range bounds: probatio's generated code fails on them.
        vol.Required("delta"): finite_float,
    }
)
@websocket_api.require_admin
@websocket_api.async_response
@_with_coordinator()
async def ws_adjust_part_stock(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
    coord: HomeKeeperCoordinator,
) -> None:
    try:
        # The coordinator settles the buy tasks and the stock entities.
        report = await coord.async_adjust_part_stock(
            msg["asset_id"], msg["part_id"], msg["delta"]
        )
    except KeyError:
        # Names the part, not the appliance: the asset is known here, the part isn't.
        _err(
            hass,
            connection,
            msg,
            "not_found",
            "unknown_part",
            asset_id=msg["asset_id"],
            part_id=msg["part_id"],
        )
        return
    # The asset for the panel, which redraws the appliance, and the same stock report
    # the service returns, for any other client.
    connection.send_result(
        msg["id"], {"asset": coord.store.get_asset(msg["asset_id"]), **report}
    )


@websocket_api.websocket_command(
    {
        vol.Required("type"): "home_keeper/add_asset_document",
        vol.Required("asset_id"): str,
        vol.Required("document"): dict,
    }
)
@websocket_api.require_admin
@websocket_api.async_response
@_with_coordinator(not_found="asset_id")
async def ws_add_asset_document(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
    coord: HomeKeeperCoordinator,
) -> None:
    document = dict(msg["document"])
    # Files are uploaded through the HTTP view; this command only adds links.
    if document.get("kind", "link") != "link":
        _err(hass, connection, msg, "invalid_asset", "link_documents_only")
        return
    document["kind"] = "link"
    await coord.store.add_asset_document(msg["asset_id"], document)
    # Documents touch no device/entity/task; the store already saved and fired the
    # event, so no device reconcile or entry reload is needed.
    connection.send_result(msg["id"], {"asset": coord.store.get_asset(msg["asset_id"])})


@websocket_api.websocket_command(
    {
        vol.Required("type"): "home_keeper/remove_asset_document",
        vol.Required("asset_id"): str,
        vol.Required("document_id"): str,
    }
)
@websocket_api.require_admin
@websocket_api.async_response
@_with_coordinator()
async def ws_remove_asset_document(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
    coord: HomeKeeperCoordinator,
) -> None:
    try:
        asset = await coord.store.remove_asset_document(
            msg["asset_id"], msg["document_id"]
        )
    except KeyError:
        # Names the document, not the appliance (either being missing lands here).
        _err(
            hass,
            connection,
            msg,
            "not_found",
            "unknown_document",
            document_id=msg["document_id"],
        )
        return
    # Documents touch no device/entity/task; no device reconcile or entry reload needed.
    connection.send_result(msg["id"], {"asset": asset})


@websocket_api.websocket_command(
    {
        vol.Required("type"): "home_keeper/update_asset_document",
        vol.Required("asset_id"): str,
        vol.Required("document_id"): str,
        vol.Required("changes"): dict,
    }
)
@websocket_api.require_admin
@websocket_api.async_response
@_with_coordinator()
async def ws_update_asset_document(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
    coord: HomeKeeperCoordinator,
) -> None:
    try:
        await coord.store.update_asset_document(
            msg["asset_id"], msg["document_id"], msg["changes"]
        )
    except KeyError:
        # Names the document, not the appliance (either being missing lands here).
        _err(
            hass,
            connection,
            msg,
            "not_found",
            "unknown_document",
            document_id=msg["document_id"],
        )
        return
    connection.send_result(msg["id"], {"asset": coord.store.get_asset(msg["asset_id"])})


@websocket_api.websocket_command(
    {
        vol.Required("type"): "home_keeper/sign_document_url",
        vol.Required("asset_id"): str,
        vol.Required("document_id"): str,
    }
)
@websocket_api.async_response
@_with_coordinator()
async def ws_sign_document_url(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
    coord: HomeKeeperCoordinator,
) -> None:
    """Mint a short-lived signed URL the browser can open for a file document."""
    signed = await manuals.async_sign_document_url(
        hass, msg["asset_id"], msg["document_id"]
    )
    if signed is None:
        _err(
            hass,
            connection,
            msg,
            "not_found",
            "unknown_document",
            document_id=msg["document_id"],
        )
        return
    connection.send_result(msg["id"], {"url": signed})


@websocket_api.websocket_command(
    {
        vol.Required("type"): "home_keeper/remove_part_file",
        vol.Required("asset_id"): str,
        vol.Required("part_id"): str,
    }
)
@websocket_api.require_admin
@websocket_api.async_response
@_with_coordinator()
async def ws_remove_part_file(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
    coord: HomeKeeperCoordinator,
) -> None:
    try:
        asset = await coord.store.remove_part_file(msg["asset_id"], msg["part_id"])
    except KeyError:
        # Names the part, not the appliance: the asset is known here, the part isn't.
        _err(
            hass,
            connection,
            msg,
            "not_found",
            "unknown_part",
            asset_id=msg["asset_id"],
            part_id=msg["part_id"],
        )
        return
    connection.send_result(msg["id"], {"asset": asset})


@websocket_api.websocket_command(
    {
        vol.Required("type"): "home_keeper/sign_part_file_url",
        vol.Required("asset_id"): str,
        vol.Required("part_id"): str,
    }
)
@websocket_api.async_response
@_with_coordinator()
async def ws_sign_part_file_url(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
    coord: HomeKeeperCoordinator,
) -> None:
    """Mint a short-lived signed URL the browser can open for a part's file."""
    signed = await manuals.async_sign_part_file_url(
        hass, msg["asset_id"], msg["part_id"]
    )
    if signed is None:
        _err(hass, connection, msg, "not_found", "unknown_part_file")
        return
    connection.send_result(msg["id"], {"url": signed})


async def _task_photo_op(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
    op: Any,
) -> None:
    """Run a photo store call and send back the task, or a not-found error."""
    try:
        task = await op(msg["task_id"], msg["photo_id"])
    except KeyError as err:
        if err.args and err.args[0] == msg["task_id"]:
            _err(
                hass,
                connection,
                msg,
                "not_found",
                "task_not_found",
                task_id=msg["task_id"],
            )
        else:
            _err(
                hass,
                connection,
                msg,
                "not_found",
                "unknown_task_photo",
                photo_id=msg["photo_id"],
            )
        return
    connection.send_result(msg["id"], {"task": task})


@websocket_api.websocket_command(
    {
        vol.Required("type"): "home_keeper/remove_task_photo",
        vol.Required("task_id"): str,
        vol.Required("photo_id"): str,
    }
)
@websocket_api.async_response
@_with_coordinator()
async def ws_remove_task_photo(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
    coord: HomeKeeperCoordinator,
) -> None:
    await _task_photo_op(hass, connection, msg, coord.store.remove_task_photo)


@websocket_api.websocket_command(
    {
        vol.Required("type"): "home_keeper/set_task_photo_cover",
        vol.Required("task_id"): str,
        vol.Required("photo_id"): str,
    }
)
@websocket_api.async_response
@_with_coordinator()
async def ws_set_task_photo_cover(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
    coord: HomeKeeperCoordinator,
) -> None:
    await _task_photo_op(hass, connection, msg, coord.store.set_task_photo_cover)


@websocket_api.websocket_command(
    {
        vol.Required("type"): "home_keeper/sign_task_photo_urls",
        vol.Required("photos"): vol.All(
            [
                {
                    vol.Required("task_id"): str,
                    vol.Required("photo_id"): str,
                    vol.Optional("thumb", default=False): bool,
                }
            ],
            vol.Length(max=500),
        ),
    }
)
@websocket_api.async_response
@_with_coordinator()
async def ws_sign_task_photo_urls(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
    coord: HomeKeeperCoordinator,
) -> None:
    """Sign many task photo URLs at once (the list signs every visible cover).

    A photo that is gone gets ``url: null`` rather than failing the whole batch: the
    list may still show a row that was removed a moment ago.
    """
    urls = [
        {
            "task_id": ref["task_id"],
            "photo_id": ref["photo_id"],
            "thumb": ref["thumb"],
            "url": await manuals.async_sign_task_photo_url(
                hass, ref["task_id"], ref["photo_id"], thumb=ref["thumb"]
            ),
        }
        for ref in msg["photos"]
    ]
    connection.send_result(msg["id"], {"urls": urls})


@websocket_api.websocket_command(
    {vol.Required("type"): "home_keeper/export_appliance_report"}
)
@websocket_api.require_admin
@websocket_api.async_response
@_with_coordinator()
async def ws_export_appliance_report(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
    coord: HomeKeeperCoordinator,
) -> None:
    """Return the appliance report plus a ready-to-save CSV.

    Admin-only: the report puts every serial number, cost and value total in 1 file
    to save. Each appliance record is open through ``get_assets`` (SECURITY.md).
    """
    report = appliance_report.build_report(
        coord.store.list_assets(),
        area_names=devices.area_names(hass),
        today=dt_util.now().date(),
    )
    csv = appliance_report.report_to_csv(report, lang=hass.config.language)
    connection.send_result(msg["id"], {"report": report, "csv": csv})


@websocket_api.websocket_command(
    {
        vol.Required("type"): "home_keeper/export_data",
        # Home Keeper sections, ``settings`` and companion domains, as for the
        # service. A bundle is binary, so the panel downloads it over HTTP
        # (``transfer_http.HomeKeeperBundleExportView``), and this command has no kind.
        vol.Optional("include"): [str],
    }
)
@websocket_api.require_admin
@websocket_api.async_response
@_with_coordinator()
async def ws_export_data(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
    coord: HomeKeeperCoordinator,
) -> None:
    """Return the portable document plus a ready-to-save YAML file.

    Admin-only: the document is every task, note, serial number and cost in the
    store, which a non-admin household member should not be able to walk off with.
    """
    connection.send_result(
        msg["id"],
        await async_export_document(
            hass, coord, dict(msg), context=connection.context(msg)
        ),
    )


@websocket_api.websocket_command(
    {
        vol.Required("type"): "home_keeper/import_data",
        # A mapping, or the whole file as text. Kept identical to
        # ``IMPORT_DATA_SCHEMA``: a gate the service twin does not share is not a gate.
        vol.Exclusive("document", "source"): vol.Any(dict, str),
        vol.Exclusive("bundle", "source"): str,
        vol.Optional("dry_run", default=False): bool,
        vol.Optional("match", default="auto"): vol.In(("auto", "none")),
        vol.Optional("include_settings", default=False): bool,
    }
)
@websocket_api.require_admin
@websocket_api.async_response
@_with_coordinator()
async def ws_import_data(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
    coord: HomeKeeperCoordinator,
) -> None:
    """Plan an import and, unless this is a dry run, apply it.

    The panel's preview and its real import are the *same* call with ``dry_run``
    flipped, so what the preview shows is what the import does — a second code path
    for the preview could only ever be a second thing to keep in step.

    Admin-only: it writes tasks and appliances wholesale. Mirrors
    ``handle_import_data``'s ``_verify_admin``.
    """
    if "document" not in msg and "bundle" not in msg:
        _err(
            hass,
            connection,
            msg,
            websocket_api.ERR_INVALID_FORMAT,
            "import_needs_document",
        )
        return
    connection.send_result(
        msg["id"],
        await async_import_document(
            hass, coord, dict(msg), context=connection.context(msg)
        ),
    )


@websocket_api.websocket_command({vol.Required("type"): "home_keeper/get_options"})
@websocket_api.async_response
@_with_coordinator()
async def ws_get_options(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
    coord: HomeKeeperCoordinator,
) -> None:
    """Return the config-entry options for the panel's Settings tab.

    Also returns ``notify_targets`` — the allowed notify services available
    right now — so the Notifications card can offer them as a checklist instead of
    making the user type service names, and ``own_todo_entities``, which the
    shopping-list picker excludes so it can't be pointed at Home Keeper's own list.
    """
    connection.send_result(
        msg["id"],
        {
            "options": options.with_built_in_profile(
                options.current_options(coord.entry), coord.store.todo_entity_id
            ),
            "notify_targets": notifier.available_targets(hass),
            "own_todo_entities": own_todo_entity_ids(hass),
        },
    )


@websocket_api.websocket_command({vol.Required("type"): "home_keeper/get_spend"})
@websocket_api.async_response
@_with_coordinator()
async def ws_get_spend(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
    coord: HomeKeeperCoordinator,
) -> None:
    """Return the spend totals and their records for the panel (#460).

    Open to all users, as the cost sensors are: it gives the same numbers. The
    windows come from the ``cost_windows`` option. ``records`` is every completion
    with a cost, newest first, so the panel can list the records of each total.
    """
    assets = coord.store.list_assets()
    records = cost_summary.spend_records(
        coord.store.list_tasks(), assets, tz=dt_util.get_default_time_zone()
    )
    windows = cost_summary.normalize_windows(
        options.current_options(coord.entry).get(OPTION_COST_WINDOWS)
    )
    summary = cost_summary.spend_summary(records, now=dt_util.now(), windows=windows)
    connection.send_result(
        msg["id"],
        {
            **summary,
            "purchases": cost_summary.purchase_total(assets),
            "records": records,
        },
    )


@websocket_api.websocket_command(
    {
        vol.Required("type"): "home_keeper/set_options",
        vol.Required("options"): dict,
    }
)
@websocket_api.require_admin
@websocket_api.async_response
@_with_coordinator()
async def ws_set_options(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
    coord: HomeKeeperCoordinator,
) -> None:
    """Persist options from the Settings tab (delegates to the shared service path).

    ``async_set_options`` updates the entry, then applies the change live (the
    problem-sensor sync among it) or reloads it for a change of entities. Mirrors
    the ``home_keeper.set_options`` service. Admin-only:
    mutating config-entry options (profiles, notification targets, problem-sensor
    exclusions) is administration, which HA core reserves for admins — a non-admin
    could otherwise wipe another user's saved settings.
    """
    merged = await options.async_set_options(hass, coord.entry, msg["options"])
    connection.send_result(
        msg["id"],
        {"options": options.with_built_in_profile(merged, coord.store.todo_entity_id)},
    )


@websocket_api.websocket_command({vol.Required("type"): "home_keeper/get_companions"})
@websocket_api.async_response
@_with_coordinator()
async def ws_get_companions(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
    coord: HomeKeeperCoordinator,
) -> None:
    """Return the companion rows for the Settings → Companions section.

    Merges self-registered companions (the push path) with catalog detection of
    popular upstreams whose glue isn't installed yet (the pull path). See
    companions.py. The registry is keyed off ``hass``, not the coordinator, which is
    only wanted here for the loaded check every other command makes.
    """
    connection.send_result(
        msg["id"], {"companions": companions.async_list_companions(hass)}
    )


@websocket_api.websocket_command(
    {
        vol.Required("type"): "home_keeper/get_panel_tabs",
        vol.Optional("language"): vol.All(str, vol.Length(max=35)),
    }
)
@websocket_api.require_admin
@callback
def ws_get_panel_tabs(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Return the companion tabs for the panel's tab bar and Settings → Companions.

    Admin-only: only the panel reads it, and a tab is code that runs in the panel.
    The title of each tab is in *language*, the language of the panel, else in the
    Home Assistant language, else in English. The registry is on ``hass``, so the
    command needs no loaded entry. Every tab is in the reply. The panel leaves out
    the tabs that the ``hidden_panel_tabs`` option names.
    """
    language = msg.get("language") or hass.config.language
    connection.send_result(
        msg["id"], {"tabs": panel_tabs.async_list_panel_tabs(hass, language)}
    )


@websocket_api.websocket_command({vol.Required("type"): "home_keeper/get_profiles"})
@websocket_api.async_response
@_with_coordinator()
async def ws_get_profiles(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
    coord: HomeKeeperCoordinator,
) -> None:
    """Return the profiles (filters) for the dashboard card's profile picker.

    A lightweight read so the Lovelace card can resolve a selected profile without
    pulling the whole options object. The panel itself reads profiles from
    ``get_options``.
    """
    connection.send_result(
        msg["id"],
        {
            "profiles": profiles.with_built_in(
                options.current_options(coord.entry)[OPTION_PROFILES],
                coord.store.todo_entity_id,
            )
        },
    )


# ── declarative companions ────────────────────────────────────────────────────


@websocket_api.websocket_command(
    {vol.Required("type"): "home_keeper/list_declarative_companions"}
)
@websocket_api.async_response
async def ws_list_declarative_companions(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Return every stored declarative-companion spec for the panel to render."""
    coord = _coordinator(hass)
    if coord is None:
        _not_loaded(hass, connection, msg)
        return
    connection.send_result(
        msg["id"],
        {
            "companions": list(coord.store.get_declarative_companions().values()),
        },
    )


@websocket_api.websocket_command(
    {
        vol.Required("type"): "home_keeper/add_declarative_companion",
        vol.Required("companion"): dict,
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_add_declarative_companion(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Persist a new declarative-companion spec (delegates to the service path).

    Admin-only: creates deletion-protected managed tasks bound to the config
    entry and triggers a re-reconcile that may add entities. Mirrors the
    ``home_keeper.add_declarative_companion`` service.
    """
    coord = _coordinator(hass)
    if coord is None:
        _not_loaded(hass, connection, msg)
        return
    try:
        spec = await coord.store.async_add_declarative_companion(msg["companion"])
        await declarative_companion_sync.async_settle(coord)
    except TaskValidationError as err:
        _err(
            hass,
            connection,
            msg,
            "invalid_declarative_companion",
            "invalid_declarative_companion",
            error=str(err),
        )
        return
    connection.send_result(msg["id"], {"companion": spec})


@websocket_api.websocket_command(
    {
        vol.Required("type"): "home_keeper/update_declarative_companion",
        # NOT "id": every websocket message carries the connection's own message
        # id, and the frontend client stamps it over whatever the caller put
        # there. A spec id sent as "id" never arrives — it is replaced by an
        # integer, which then fails this schema.
        vol.Required("companion_id"): str,
        vol.Required("updates"): dict,
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_update_declarative_companion(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    coord = _coordinator(hass)
    if coord is None:
        _not_loaded(hass, connection, msg)
        return
    try:
        spec = await coord.store.async_update_declarative_companion(
            msg["companion_id"], msg["updates"]
        )
        await declarative_companion_sync.async_settle(coord)
    except KeyError:
        _err(
            hass,
            connection,
            msg,
            "not_found",
            "declarative_companion_not_found",
            spec_id=msg["companion_id"],
        )
        return
    except TaskValidationError as err:
        _err(
            hass,
            connection,
            msg,
            "invalid_declarative_companion",
            "invalid_declarative_companion",
            error=str(err),
        )
        return
    connection.send_result(msg["id"], {"companion": spec})


@websocket_api.websocket_command(
    {
        vol.Required("type"): "home_keeper/delete_declarative_companion",
        # See the note on the update command: "id" is the message envelope's own
        # field, so a spec id sent under that name never reaches this handler.
        vol.Required("companion_id"): str,
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_delete_declarative_companion(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    coord = _coordinator(hass)
    if coord is None:
        _not_loaded(hass, connection, msg)
        return
    removed = await coord.store.async_delete_declarative_companion(msg["companion_id"])
    await declarative_companion_sync.async_settle(coord)
    # B03-2: wait until the platforms remove the device-page entities of the removed
    # tasks.
    if removed:
        await coord.async_refresh_entities()
    connection.send_result(msg["id"], {"ok": True, "entity_set_changed": removed})


@websocket_api.websocket_command(
    {vol.Required("type"): "home_keeper/list_declarative_presets"}
)
@websocket_api.async_response
async def ws_list_declarative_presets(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Return the shipped declarative-companion presets for the picker.

    Description strings live in ``backend_strings/<lang>.json`` (the same catalog
    channel Battery Notes uses); resolve them per this HA's configured language
    so the panel doesn't need to know which locale to render.

    Each preset also carries ``matches``: how many entities its default selection
    matches now, or ``None`` while the reconciler is not set up. The picker puts the
    integration presets that match first, and the Tasks tab suggests every preset
    that matches. The command stays open to every user: it reads no caller input and
    returns counts only, never an entity name, and any user can already read every
    state.
    """
    from .backend_i18n import resolve_string  # local import: no HA dep in presets

    coord = _coordinator(hass)
    if coord is None:
        _not_loaded(hass, connection, msg)
        return
    lang = hass.config.language
    # The picker puts an integration preset first only when some entity would match
    # it: an installed integration can have none of the entities a preset selects.
    # The counts are kept between calls until the registry changes.
    sync = coord.declarative_sync
    # The shipped presets, then the ones that companions registered.
    merged = companions.async_merged_presets(hass)
    counts: dict[str, int] = (
        sync.preset_match_counts(merged) if sync is not None else {}
    )
    names = {
        row["domain"]: row.get("name") for row in companions.async_list_companions(hass)
    }
    presets_out = []
    for preset in merged:
        # An integration preset fills the integration's name into a string that
        # every integration shares; the general presets have no placeholders.
        args = preset.get("name_args", {})
        name = resolve_string(lang, preset["name_key"], **args)
        presets_out.append(
            {
                "id": preset["id"],
                "name": name,
                # An integration preset's text also says its limit, so a user can
                # tell what the preset does before they add it.
                "description": declarative_presets.preset_description(
                    preset, lang, resolve_string
                ),
                "icon": preset["icon"],
                "requires_integration": preset["requires_integration"],
                # The picker lists the presets made for one integration apart from the
                # general ones, and hides those for an integration that is not there.
                "group": "integration" if "name_args" in preset else "general",
                # The entities the preset would match now. The picker sorts only the
                # integration presets by it; the Tasks tab suggests any that match.
                "matches": counts.get(preset["id"]),
                # The one limit the trigger compares with, or ``None``. The preview
                # draws each reading against it.
                "limit": preset.get("limit"),
                # The integration preset's brand name, shape and limit as a short
                # phrase. A companion row shows them; a general preset has none.
                "brand": preset.get("brand"),
                "shape": preset.get("shape"),
                "limit_text": declarative_presets.limit_text(
                    preset, lang, resolve_string
                ),
                # Seeded in the household's language, so a new companion is saved
                # with task text a user can read.
                "default_spec": declarative_presets.localized_default_spec(
                    preset, lang, name
                ),
                # ``builtin`` or ``companion``. A companion preset names its
                # companion, by the name it registered with, else by its domain.
                "source": preset.get("source", "builtin"),
                "provided_by": _provided_by(preset, names),
            }
        )
    connection.send_result(msg["id"], {"presets": presets_out})


def _provided_by(
    preset: declarative_presets.PresetDefinition, names: dict[str, Any]
) -> dict[str, str] | None:
    """The companion that registered *preset*, or ``None`` for a shipped preset."""
    domain = preset.get("provided_by")
    if domain is None:
        return None
    return {"domain": domain, "name": str(names.get(domain) or domain)}


@websocket_api.websocket_command(
    {
        vol.Required("type"): "home_keeper/preview_declarative_companion",
        vol.Required("companion"): dict,
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_preview_declarative_companion(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Return the live match count + first-10 rendered names for a draft spec.

    The panel's Add/Edit dialog polls this on debounce so the user sees "matches
    out of N" as they narrow the selection. Never writes — read-only introspection
    over the current entity registry. The 500-match hard cap surfaces as an
    ``over_cap`` result the panel renders as a red banner.

    **Admin-only, and it has to be.** "Read-only" stopped being the whole story when a
    draft spec grew a ``template`` trigger: this command takes caller-supplied Jinja
    and renders it against the registries, then hands back the answer. That is a
    general-purpose template oracle, and ``__init__._verify_template_binding`` gates
    the same power on ``add_task`` for exactly that reason — ``device_attr``,
    ``area_id`` and ``integration_entities`` reach things a non-admin cannot otherwise
    enumerate. The panel shows the companion dialog only to an admin, so no user loses
    a surface; this closes the websocket that walked around it. The name and notes
    templates were rendered here before the trigger was, so part of this is older than
    that mode.

    ``api_surface.py`` carries the matching ``admin_only=True`` and
    ``tests/unit/test_api_surface.py`` fails if the two drift apart.

    A blank ``template`` is deliberately **not** an error here: the preview normalizes
    with ``allow_missing_template=True`` so the match list still renders while the user
    is writing one. Saving it still fails, in ``models.normalize_sensor``.
    """
    from . import declarative_companions as dc  # avoid an import cycle at top

    coord = _coordinator(hass)
    if coord is None:
        _not_loaded(hass, connection, msg)
        return
    try:
        # Normalize the draft so bad input fails the same way an add would — except
        # for the one field a draft is expected to be part-way through.
        # A draft also has a blank name and an empty trigger value (F06-3).
        spec = dc.normalize_declarative_companion(
            msg["companion"], allow_missing_template=True, draft=True
        )
    except TaskValidationError as err:
        _err(
            hass,
            connection,
            msg,
            "invalid_declarative_companion",
            "invalid_declarative_companion",
            error=str(err),
        )
        return
    sync = coord.declarative_sync
    if sync is None:
        _not_loaded(hass, connection, msg)
        return
    connection.send_result(msg["id"], sync.preview(spec))


@websocket_api.websocket_command(
    {
        vol.Required("type"): "home_keeper/list_entity_keys",
        vol.Required("integration"): str,
        vol.Optional("domain"): vol.Any(str, None),
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_list_entity_keys(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Return the entity keys of one integration, for the companion dialog's key list.

    Home Assistant shows a ``translation_key`` on no screen, so the dialog offers the
    keys it finds in the entity registry: each with a count and one example entity.
    Admin-only like the preview it sits beside: it names every entity of the
    integration, and the panel shows the dialog that calls it only to an admin.
    """
    coord = _coordinator(hass)
    if coord is None:
        _not_loaded(hass, connection, msg)
        return
    sync = coord.declarative_sync
    if sync is None:
        _not_loaded(hass, connection, msg)
        return
    connection.send_result(
        msg["id"], sync.entity_keys(msg["integration"], msg.get("domain") or None)
    )


@websocket_api.websocket_command(
    {vol.Required("type"): "home_keeper/installed_integrations"}
)
@websocket_api.async_response
async def ws_installed_integrations(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Return sorted, deduped integration domains from the entity registry.

    Feeds the Add-declarative-companion dialog's integration-picker autocomplete.
    """
    coord = _coordinator(hass)
    if coord is None:
        _not_loaded(hass, connection, msg)
        return
    sync = coord.declarative_sync
    if sync is None:
        _not_loaded(hass, connection, msg)
        return
    connection.send_result(msg["id"], {"integrations": sync.installed_integrations()})
