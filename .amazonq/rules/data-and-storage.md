---
title: Data and storage rules
summary: Rules for the task and appliance data, sensor tasks, completions, syncs and the import and export document.
---

# Data and storage rules

The store is in [store](../../docs/design/store.md), the task model in
[recurrence](../../docs/design/recurrence.md), and the appliance model in
[appliances](../../docs/design/appliances.md).

## Tasks

- Tasks are plain JSON dicts in storage, never model objects. The key list is in the
  recurrence design doc. Treat an absent additive key as its empty default.
- Keep recurrence math in the pure `recurrence.py`, with an explicit `now`.
- `one-off`, `triggered` and `sensor` tasks have no cadence fields. A completed one-off
  and a dormant triggered or sensor task have `next_due=None`. Every time surface drops them.
- `labels[]` are Home Assistant label-registry ids. `merge_update` writes `labels` only
  when the caller sends the key. Do not remove the id of a deleted label.
- A `source` dict is merged, never replaced. Each namespace has 1 owner. Home Keeper owns
  `part`, `parts`, `buy` and `declarative_companion`. A writer changes only its own key, and an
  unlink pops only that key.
- `task_chips` is set only by the integration that owns the task, and the task form does
  not show it. `card_links` is the user's link from a card task to appliance documents.
- **A fixed schedule is an RFC 5545 RRULE.** `rrule` holds the body only, with no `RRULE:`
  prefix and no DTSTART. `anchor` is the DTSTART. Validate a rule only with
  `recurrence.normalize_rule`, so the service, the import and the panel refuse the same rules.
- **Store the rule, never the legacy pair.** Services and old exports still accept `freq`
  and `interval`, and `models.normalize_fields` converts them on the way in. The store
  converts the stored tasks 1 time on load. No task stores both.
- **A moved date goes in `moved_occurrences`**, never as EXDATE or RDATE in the rule text.
  Each entry is `{from, to}`, and `from` is always the date on the rule. Only
  `move_occurrence` writes the list: `add_task` and `update_task` refuse it, and an import
  keeps it.
- **A move is a usage action, as a snooze is.** Do not gate `move_occurrence` to admins.
- **A glue integration sets a default interval but never locks it.** Leave `sensor` out of
  `managed_by.locked_fields`. Use `completion_blocked` only for a read-only mirror.
  Only the owner clears it: a glue sends its `managed_by.integration` as `origin`.

## Sensor tasks

Details are in [sensor-tasks](../../docs/design/sensor-tasks.md).

- The arming math is pure (`sensor_tasks.py`). `sensor_watcher.py` only reads entities
  and applies decisions through the store.
- **Edge state is baselined at startup**, so a restart never arms a task. Tasks that a
  declarative companion has just made are marked new
  (`sensor_watcher.async_mark_tasks_new`) on the path that reloads, and the baseline
  consumes the mark.
- **A hold measures unbroken truth.** An indeterminate reading decides nothing and ends a
  pending hold. Route a missing reading through the evaluator. Do not skip the task.
- Carried edge state is stamped with `sensor_tasks.condition_fingerprint`. A changed
  condition retires it.
- **A change of a definition is not a recovery.** Each writer of a `sensor` block calls
  `store._settle_definition` before its save, with no await between them.
- **A new recurrence dimension goes in the `sensor` block** with a branch in the pure
  evaluator, never in `interval`, `unit` or `rrule`. Anchor a time dimension to
  `last_completed`, then `created`, never to the meter baseline. A dimension that does not
  need the reading is evaluated also when the entity is unavailable.
- **A usage meter's `baseline` is the reading on its latest completion.** Correcting that
  reading re-anchors it. Deleting or moving a completion does not. The watcher fills a
  baseline only when there is none, so a user-set start survives.
- The reconciler owns every key of a managed `sensor` block except `baseline`.

## Declarative companions

Details are in [companions-presets](../../docs/design/companions-presets.md).

- A disabled declarative companion pauses its tasks. It never deletes them.
- Every registry event goes through the reconcile debouncer. A spec change starts its own
  pass, and its service waits for the pass and the reload before it answers.
- A declarative companion owns the notes only when it has a notes template. Re-render the
  notes at the arm transition, before `trigger_task`.
- **A preset or companion template reads an attribute only with `.get()`**:
  `attributes.get('latest_version')`. The name and notes render gives `attributes` as
  `template_context.Attributes`, where a missing key reads `None` with no warning, so a
  saved `attributes.x` is quiet too. `.get()` is the second guard. The strict trigger
  render takes a plain dict: a missing key there is an error. A test renders every preset
  against an entity with no attributes (`tests/unit/test_preset_templates_render.py`).
- **A preset of a new kind needs a row in `KINDS`** in `tests/component/sparse_world.py`. The
  component tier runs every preset on entities that have only the attributes they must have.
  A new kind is a new shape, or a new general preset.
- Template labels are added and removed only on a spec save. The reconcile pass never
  writes labels on a task that exists.

## Completions

Details are in [completions](../../docs/design/completions.md).

- A completion is `{ ts }` plus optional `note`, `cost`, `photo` (a URL) and `who` (a
  `person` entity id). `ts` is its identity. Clean input with
  `models.normalize_completion_metadata`.
- **Editing the log never rewinds or re-arms a task**, except the usage baseline rule above.
- **An edit of a limit clears a task that only the old limit made due**, with no completion. A
  task that a person made due stays due (`due_cause`, `clear_unreached_limits`).
- `COMPLETION_METADATA_FIELDS` is what a user types and what a task can require.
  `COMPLETION_CAPTURED_FIELDS` is what Home Keeper fills in. Never make a captured field
  requirable. Iterate `COMPLETION_ENTRY_FIELDS` when you copy an entry.
- **Required fields are a panel prompt, not a store rule.** `store.complete_task` never
  rejects a completion for a missing field, because the `todo` checkbox, the button and
  automations cannot show a dialog. Read the required fields from
  `completion_required_fields`, never from a fixed field.
- **`completion_blocked` decides who can press Done**, on every surface.
  `clear_on_recover` sets it for a declarative companion's task.

- **A new path that completes or skips a task calls `steps.clear_for_next_time`** after the
  log entry, and only for the latest Done or Skip. Never clear steps in `recurrence.py`,
  because an import replays old history through it ([task-steps](../../docs/design/task-steps.md)).
- **Only `check_step` and an import write the `done` of a step.** `add_task` and `update_task`
  refuse it, and the store keeps the check of each id.

## Appliances, parts and stock

- Keep appliance metadata apart from device creation. An `existing` appliance never
  changes its device. Prefer native device fields and keep only the gap in the asset.
- A wear part's task is made by `store.reconcile_part_tasks`. Reuse `models.build_task`
  and the per-task entities. Never build a parallel part sensor.
- **A wear task that its part does not need now is disabled, never deleted.** Its notes,
  photos and history belong to the user. Each writer of `parts` calls
  `store._resume_part_tasks` between the change and the save.
- Generated task names (wear and buy) are localized to `hass.config.language` when they
  are written. The pure reconciler takes the template as an argument.
- `reconcile_part_tasks` skips the consumable links in `source.parts`. Read them only
  through `reconcile.consumable_links`. The load migrates an old manual `source.part`, and
  every writer refuses that shape, so no reader takes it.
- **A completion records each part it draws.** `stock_drawn` and `last_replaced_before`
  are lists with 1 record for each part. The undo also reads the old dict and bare date.
- **An integration can own an appliance, never the stock on its parts.** `PART_USER_KEYS`
  stay the user's on every path. A part that the owner drops is removed only if it tracks
  no stock. A new part field goes in `PART_USER_KEYS` or `PART_OWNER_KEYS`.
- **Stock quantities are decimal, and a whole value stays an `int`.** Write through
  `assets._round_stock`, and reject NaN and infinity. The per-completion amounts read as 1
  when unset or bad.
- Buy tasks are level-triggered. Settle them through `coordinator.async_settle_buy_tasks`,
  never from the stock event.
- **Each writer of `stock` or `reorder_at` fires the crossing** (`assets.stock_crossing`). Only
  an import does not, because it fires 1 event for each record.
- `archived_at` is set only by `archive_asset` and `restore_asset`. Archiving hides an
  appliance. It does not remove its device, entities or tasks.
- Reject a parent cycle with `assets.would_create_cycle`.
- **A change of a file and its record runs in `manuals.async_run_to_end`.** A lost connection or a
  script that stops cancels the caller, and a stop between the 2 leaves 1 without the other.

## Syncs

Details are in [sync](../../docs/design/sync.md).

- **A to-do list sync is a profile.** Its `sync` block lives in the profile. There is no
  sync record and no sync id.
- Both list syncs subclass `TodoSyncDriver`. Share a method only when both bodies are the
  same except a log string. `problem_sync.py` is not a subclass.
- **A failed call is retried, never compensated.** Keep the bookkeeping entry when a call raises.
- **An unreadable list is not an empty list.** Plan nothing for it.
- **Never touch a completed item**, and never sync onto Home Keeper's own to-do entity.
- Every `todo.*` call is best-effort. A sync pass must never fail a completion.
- Hold an unconfirmed add until `UNCONFIRMED_GRACE` ends. A list that does not show an item
  yet is not proof that the add failed.
- Problem-sensor mirrors accept snooze only. `complete_task` and `skip_task` reject them
  unless the origin is the sync. Never offer a button that the store will refuse.

## Import and export

Details are in [transfer](../../docs/design/transfer.md).

- **A new persisted field travels, or it says why not.** Export passes every field except
  the `EXCLUDED_*` keys, each with a reason. `tests/unit/test_transfer_roundtrip.py`
  proves that a field round-trips. When it goes red, make the field travel or exclude it.
- A new top-level storage key goes in a document section or in `EXCLUDED_STORE_KEYS`.
  `test_transfer_coverage.py` fails otherwise.
- A nested record list (such as parts) is stripped with its own excluded keys.
- A record's fields are the service's fields. Never restate the field list in `transfer.py`.
- Match records by `id`, then `external_id`, then `name`. An ambiguous match raises.
- Validate everything before anything is written. An unknown field is a named warning, and a
  newer `format` is an error.
- **Validate every section before a write, companion sections included.** Dry-run each
  companion's `import_data` first. Apply only when no section has an error.
- **Never read a companion section.** Store the companion's export response as is, under
  its domain. A new Home Keeper section name goes in `transfer.RESERVED_SECTIONS`.
- **Extract a bundle only through `transfer_bundle.safe_extract`**, into a run folder that a
  `finally` deletes. Count real bytes, never the sizes in the zip headers.
- **An import never deletes.** A record, profile or notification that the file does not
  name stays.
