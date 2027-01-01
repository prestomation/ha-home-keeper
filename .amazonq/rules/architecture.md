---
title: Architecture rules
summary: The admin and usage split, the privilege gate, the pure core, entities, options and localized text.
---

# Architecture rules

How the integration is built is in [docs/design/architecture.md](../../docs/design/architecture.md).
This file gives the rules for code that changes it.

## Administration and usage

- **Administration lives in the panel.** Task and appliance create, edit and delete,
  recurrence settings and device links belong there. Never put management UI in a card.
- **The panel is also a read view.** Any user opens it. `HomeKeeperPanel._readOnly` hides
  each control that calls an admin-only command, and Settings shows an "admin only" card.
- **Usage goes through native entities**: the `todo` list, the `calendar`, and the
  per-task `button`, `sensor` and `binary_sensor` entities. Prefer them and Home
  Assistant's own cards to a custom usage card.
- All task mutations go through `HomeKeeperStore`. Entities and the panel read through
  `HomeKeeperCoordinator` and never write storage.

## Privilege model

Writes are admin-only and reads are open ([SECURITY.md](../../docs/SECURITY.md)).

- The panel is registered with `require_admin=False`. A write that only the panel uses is
  administration. Hide its control from a non-admin, and gate it in the backend too.
- **Gate both halves of an admin-only operation.** Put `@websocket_api.require_admin` on
  the websocket command, and call `_verify_admin(call)` in its service handler. A gate on
  the command alone is no gate: `call_service` goes around it. The list of gated
  operations is in the architecture design doc. Add a new admin operation to that list.
- A call with no `context.user_id` comes from an automation or the core and is trusted.
- **An open command can have an admin-only field.** `completion_action` starts an entity with
  no user, so only an admin changes it. The add and update commands and services each check
  `completion_actions.changes_action`.
- Raise the bare `Unauthorized`. It is the 1 exception to localized exceptions, and the
  websocket and REST layers map it to `unauthorized` and 401.
- Usage stays open: task reads, create, edit, delete, complete, snooze and skip, task
  photos, profiles, the companion list, and the reads of the panel and the card.
- **2 stock writes stay open.** Do not gate the spares `number` entity or
  `set_task_consumable` ([SECURITY.md](../../docs/SECURITY.md#open-stock-writes)).
- `register_companion` is admin-only. A companion with `import_export` gets the admin's
  context during an export or import, so a user must not choose which domain that is.
- `register_presets` and `unregister_presets` are admin-only. A preset decides which tasks the
  home gets, and its text shows in the panel.
- **An appliance read is the full record for every user.** Home Keeper has no private
  appliance field.
- **Allowlist notify targets where they are stored.** `notifications.split_targets` keeps
  `mobile_app_*` and `persistent_notification` and drops the rest. A rejected `target:`
  on `home_keeper.notify` fails the call.
- Serve only built assets (`frontend/dist/`) as a static path. Home Assistant serves
  static paths before authentication.

### How to decide

Use this list for each new service, websocket command, HTTP method and event. Write the
result in the plan's Security section ([pr-workflow.md](pr-workflow.md)).

- **Open: a task and its data.** A field, file or list on a task follows the task. A user
  who can create a task can also edit it, delete it and add its photos.
- **Open: a read of Home Keeper data**, such as a read that the panel, the card or a native
  entity needs.
- **Admin-only: writes to appliances and parts.** They own Home Assistant devices.
- **Admin-only: settings, profiles and notification delivery**, and each operation that
  can send text to a place the caller cannot reach.
- **Admin-only: bulk and whole-store operations**: the orphan delete, import, export and
  the appliance report.
- **Admin-only: each operation that shows what Home Assistant hides from a user**, such
  as a template preview or an entity registry list.
- **A reply never leaks.** A reply holds only data that the caller can already read. If
  the reply would leak, project it or gate the operation.
- **An upload always needs a real user.** A signed URL never writes.
- **If no rule fits, ask the maintainer.** Write the answer in the plan, then add the rule
  here.

## Pure core

- The pure modules never import `homeassistant`. The module map in the design doc lists
  them. Pass in the time and the time zone from the caller.
- Recurrence functions take an explicit `now`. They never read a clock.
- `options.py` and `device_compat.py` import HA only under `TYPE_CHECKING`, so their unit
  tests run without the HA harness. Keep it that way.
- All datetimes are timezone-aware. Use `homeassistant.util.dt` at the HA boundary.
- **Qualify a naive wall-clock value** (from `<input type="datetime-local">`) with
  `dt_util.now().tzinfo` through `replace(tzinfo=...)`. Never shift it with `astimezone()`
  and never leave it naive.

## Entities and devices

How the entities work is in [coordinator-entities](../../docs/design/coordinator-entities.md).

- Entity `unique_id`s are anchored to the task `id`, so they survive a rename.
- Per-task device entities exist only for **enabled, device-attached** tasks
  (`coordinator.device_attached_task_ids()`). `todo` and `calendar` skip disabled and
  **dormant** tasks (`next_due is None`).
- **A surface that lists tasks needs an explicit dormancy skip.** Only a surface that
  compares `next_due` gets it for free.
- **Link an entity to a device through `device_entry`.** Never create a second device for
  hardware that another integration owns, and never copy its identifiers.
- **On a foreign device, add entities only.** Never write its metadata or its
  `configuration_url`. Enrich only Home Keeper's own virtual appliance devices.
- A virtual device's `configuration_url` is `homeassistant://home-keeper/appliances/<id>`,
  with no `navigate/` segment. Do not set `entry_type=service` on an appliance device.
- **A data change never reloads the entry.** A platform adds every entity of a task, a part
  or an appliance through `entity.async_track_dynamic_entities`, with an `EntityFamily` that
  reads the data. The tracker adds, removes and makes them again on each coordinator update.
  A handler that changes the entity set awaits `coordinator.async_refresh_entities`, so it
  answers when the entities are in place. Else it calls `async_request_refresh`.
- Only an options change may reload. `tests/unit/test_architecture.py` holds the allowed
  places, each with a reason, and fails on a new `async_reload`, on a platform that calls
  `async_add_entities` by hand, and on a `Template(` outside `template_context.py`.
- **Read the device registry only through `device_compat.py`.** HA 2026.9 can answer with a
  `ChildDeviceEntry`, and `DeviceRegistry.devices` changed shape. A child device is a valid
  link target. Add a helper there for each new attribute that you read.
- Validate `area_id` at the HA boundary (`devices.area_exists`), never in the pure model.

## Options

- `options.py` owns every option key, default and coercion. Add a new option to
  `_empty_options` **and** `_normalize`, then to all 3 surfaces: the flow schema and
  `FLOW_OPTIONS`, `SET_OPTIONS_SCHEMA`, and `settingsSchema` in `forms.ts`, with
  `strings.json` and `services.yaml` parity. `tests/unit/test_options.py` fails on a gap.
- **The options flow merges. It never replaces.** Return
  `options.merge_flow_input(entry, user_input)` from `async_create_entry`, never
  `user_input`. HA stores the result as the whole options object, so a raw return deletes
  every panel-only key (profiles, notifications, dismissed companions).
- The `set_options` service is the canonical write path. It awaits the live apply or
  the reload, so the change is in effect when the call returns.
- A single-value picker in the panel needs a clear coercion: `ha-form` emits `undefined`
  on clear, and JSON drops it.

## Localized text

- **Every user-facing exception is localized.** Construct `ServiceValidationError` and
  `HomeAssistantError` with `translation_domain=DOMAIN` and a `translation_key` in
  `strings.json` `exceptions`. Never raise with an f-string.
  `tests/unit/test_exception_translations.py` fails on one.
- **Resolve websocket and HTTP error text eagerly.** `connection.send_error` and
  `json_message` show the message as is. Use `backend_i18n.resolve_exception` through the
  `_err` helpers in `websocket_api.py`. Never pass a bare string.
- Text that is not an exception and has no place in `strings.json` (a completion prompt,
  a catalog description, CSV headers) uses `backend_i18n.resolve_string` and
  `backend_strings/<lang>.json`. A pure module takes `lang: str = "en"` as a parameter.
- **Load the tables in the executor before the first read.** `backend_i18n.preload` runs
  in `async_setup_entry`. Add each new table to `preload`.
- **Notification text is resolved in Python at send time**, from
  `notification_strings/<lang>.json`, because the phone gets it outside the frontend.
  hassfest rejects a new top-level category in `strings.json`, so these files are separate.
  Store each plural as `.one`, `.few`, `.many` and `.other` in every locale.
- Babel is the 1 Python runtime dependency, for CLDR plural rules.

## Notification delivery

Details are in [profiles-notifications](../../docs/design/profiles-notifications.md).

- **Store a delivery field once, in Home Keeper's own words.** Every payload builder goes
  through `notifications.payload_data`, which writes both the Android and the iOS keys.
  Do not branch per target.
- An unset delivery field sends no key. Keep each new field to that rule.
- Never send `notification_icon_color`: Android reads it before `color`. Read the
  companion app source before you trust its docs about a payload key.
- A field that does nothing on 1 platform says so in its label and helper text.
- `normalize_icon` and `normalize_color` clamp a bad value to `""`. They never pass it on.

## Companions and contributions

- Companions are described in [companions-presets](../../docs/design/companions-presets.md).
  Store a self-registered descriptor as is, and never import a companion.
- **A companion panel tab is a Python API, never a service.** A tab is code that runs in
  the admin panel, so only in-process code registers one, through
  `panel_tabs.async_register_panel_tab`. `register_companion` never accepts a tab. Details
  are in [panel-tabs](../../docs/design/panel-tabs.md).
- Keep the companion catalog short. Do not add inline settings for a companion: the
  Configure link opens the companion's own integration page.
- A declarative companion is only called a declarative companion, never a recipe. In
  code, "spec" names its stored form.
- The dedicated upsert service for contributed tasks is not built. Contributors use
  `add_task` and the events. `const.SIGNAL_TASK_CONTRIBUTION` is the reserved hook. Do not
  build it without a decision (see `IDEAS.md`).
