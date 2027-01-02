---
title: Services and events rules
summary: How to add a service, a websocket command, an event or another surface that integrators use.
---

# Services and events rules

How the surfaces work is in [events-api](../../docs/design/events-api.md). Integrators read
[INTEGRATING.md](../../docs/INTEGRATING.md) and [EVENTS.md](../../docs/EVENTS.md).

## Services are the contract

- **Every action that changes or exports Home Keeper data is a `home_keeper.*` service.**
  This covers task and appliance CRUD, exports, stock adjustments and each new action.
  Automations, scripts, voice and other integrations build on services. A websocket
  command is only a UI speed-up and never replaces a service.
- **A new action is a service first.** Write the handler in `__init__.py`, register it in
  `_register_services`, add a `services.yaml` entry, and add `strings.json` text with
  parity in every `translations/<lang>.json`. A websocket command, if any, calls the same
  `HomeKeeperStore` method. Never give it a second code path.
- **Record the privilege of each new surface.** Set `admin_only` or `admin_methods` in
  `api_surface.py`, and give the reason in the PR's Security section
  ([architecture.md](architecture.md#how-to-decide)).
- **Never use an infinite or NaN bound in a schema.** `vol.Range(min=-math.inf, ...)` breaks
  under probatio (Home Assistant 2026.10 and later): its generated code fails with
  `NameError` after about 30 calls, until a restart. Use `schema_validators.finite_float`.
  `tests/unit/test_schema_validators.py` scans every schema for the pattern.
- A websocket command is optional. If the service already does what the panel needs, the
  panel can call it through `call_service` with `return_response: true`. Settings,
  Notifications, **Test** (`api.runNotification`) does this on purpose.
- **The panel can call a native action for an entity of another integration,** such as
  `input_number.set_value` in the Meters card (`api.setMeterValue`). It changes no Home Keeper
  data, so it needs no `home_keeper.*` service. It uses the user's own connection, so Home
  Assistant checks the permission.
- **A preview has no service twin.** `home_keeper/preview_meter` and
  `home_keeper/preview_declarative_companion` write nothing, and only a dialog of the panel
  reads the reply. State the reason in `api_surface.py`. Run the real rules in the preview,
  never a copy of them in the frontend.
- **Register services once, in `async_setup`, and never remove them.** A reload unloads the
  entry. A handler finds the coordinator for each call and raises the localized
  `integration_not_loaded` while no entry is loaded.
- A read-only or report service uses `SupportsResponse.ONLY`. A mutation reloads or
  refreshes exactly as the matching CRUD service does.
- A service or websocket call that starts a reload in the background waits for it before it
  answers, so the caller's next call does not meet an unloaded entry.

## Deprecation

- **Keep an old input form for a while, and say so.** Accept the old form, and log 1
  warning per form per Home Assistant run through `deprecations.warn_once`, not 1 per
  call. The text names the new form and says that the old form will be removed in a later
  release. Never warn about stored data that the load still reads.
- Mark the old field `advanced: true` and "(deprecated)" in `services.yaml`,
  `strings.json` and every locale, and in the docs that name it.
- Record the planned removal in the PR body and in `IDEAS.md`. The removal deletes the
  `DEPRECATIONS` entry, so a search for its key finds each place to change.

## Name or id

- **Every `*_id` service field accepts a name as well as an id, id first.** Keep it 1
  field. Never add a `task_name` field beside `task_id`, and never rename the key.
- `resolve.py` does the lookup: exact id, then exact name, then a trimmed, case-folded
  name. Parts and documents resolve inside their resolved appliance. The handlers wrap it
  with `_task_ref`, `_asset_ref`, `_part_ref` and `_document_ref`.
- **An ambiguous name raises `<kind>_ambiguous` with every candidate id.** It never
  guesses, because Home Keeper names are not unique and `delete_task` resolves names too.
  A name that matches no object goes to the handler unchanged, so its not-found error
  quotes what the user typed.
- Websocket commands take ids only.

## Companion capabilities

- **A `capabilities` token that changes what Home Keeper does is declared** in
  `api_surface.COMPANION_CAPABILITIES`, with the services it needs. The contract for
  integrators goes in [INTEGRATING.md](../../docs/INTEGRATING.md).
- **Call a companion service with the caller's `Context`** and a time limit, so the
  companion's admin check sees the user, and a slow companion cannot hold the call.

## Uploads

- **An uploaded file is the 1 mutation that is not a service.** A binary cannot go through
  a service or the websocket, so it goes through the `HomeAssistantView`s in `manuals.py`
  and `transfer_http.py`. The import upload calls the same runner as `import_data`.
  The metadata still goes through the store, so the event fires. Removal is a service.
- **Stream an upload to disk.** Never read a whole file into memory, and never add a
  `bytes`-returning read or write on this path. Validation works from the header and the
  size. The caller always ends with `async_discard_upload`.
- A generic `add_asset` or `update_asset` never writes or removes a file document or a
  part file. Only the upload view and the remove services can.
- A document mutation does not call `devices.async_apply_asset_change`. It changes no
  device, so the save and the event are the whole job.
- Keep the pure upload checks (type sniff, allowlist, size, file name, path guard) in
  `documents.py`. Details are in [documents-photos](../../docs/design/documents-photos.md).

## Events

- **Every state change fires a `home_keeper_<noun>_<verb>` event.** Build the payload with a
  pure function in `events.py`, so the test fake in `testing.py` and integrators test
  against the payload that ships.
- **Fire at the `store.py` chokepoint**, not in a handler, so every surface is observed.
  Each path that changes the task or asset map counts, including the reconcile, detach and
  cascade paths. The 1 exception is the summary pair `home_keeper_data_exported` and
  `_imported`, which `transfer_runner.py` fires, because an import also calls companions.
- **Fire a transition once per crossing.** Detect it in pure code
  (`transitions.detect_transitions`, `assets.stock_transition`), fire it from the
  coordinator, and set a silent baseline on startup so a restart replays nothing.
- Backfilled history from an import fires no completion event.
- An event needs no new service. It observes a change that a service already makes.
- A change to in-memory registration that is not store state, such as the panel tab
  registry, fires no event. Give the reason in its `SURFACE_KINDS` row. The 1 exception is the
  companion presets: their 2 events fire only after start and on a change, and they carry
  `mirrored=False` in `api_surface.py`, so they are no trigger and no event type.

## The declared surface

- **`api_surface.py` declares every surface an integrator can touch**: services, events
  and payloads, triggers, device triggers, entity platforms and attributes, options, websocket
  commands and HTTP views. A new one is not done until it has a spec there.
  `tests/unit/test_api_surface.py` parses the source and fails on drift.
- **A new fired event with a payload is also a trigger and an event type**, unless it is
  `mirrored=False`. `trigger.py`
  and `event.py` take the list from `api_surface.TRIGGERS`. Add its key to `triggers.yaml`
  and `icons.json`, and its `triggers` name and description to `strings.json` and all
  locales. Its `name` is the same text as its event type label on the `event` entity.
  `tests/unit/test_triggers_yaml.py` fails on a gap. A task, stock or asset payload takes a
  target. If a target fits a new payload, give it a rule in `trigger_targets.py`.
- To keep a large payload key off the recorder, add it to `EVENT_ENTITY_DROPPED_FIELDS`
  with a reason.
- Do not add a device trigger. `device_trigger.py` keeps the 10 that automations use.
- **The runtime reads the model.** `trigger.py` builds its triggers from `TRIGGERS`, and
  `device_trigger.py` builds its maps from `triggers_for()`. Never write a second literal
  list beside a modelled one.
- **The model holds names and structure only.** Labels and descriptions come from
  `services.yaml` and `strings.json` when the reference is generated. Never put a
  user-facing sentence in `api_surface.py`. `EventSpec.summary` and
  `CompanionCapabilitySpec.summary` are the 2 exceptions.
- **The API reference is generated, never written.** `ci/generate_api_docs.py` renders it
  into the gitignored `website/developer/`. A canonical doc links to it by its site URL.
- `SURFACE_KINDS` also lists the surfaces that Home Keeper does not offer, each with a
  reason. A new kind of surface gets a row there first.
- `docs/EVENTS.md` keeps only what a table cannot say: context, edge rules, restart
  behavior and example automations.

## Errors and escaping

- A service handler raises a localized `ServiceValidationError` for bad input
  ([architecture.md](architecture.md#localized-text)). A websocket command answers with
  `connection.send_error`.
- Escape all user content with `escapeHTML` before it goes into `innerHTML`. Rich user
  text goes through `markdown.ts` ([frontend.md](frontend.md#markdown)).
