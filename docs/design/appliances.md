---
title: Appliances and parts
summary: Appliance records, their devices, and the parts, spares and wear tasks they own.
implements:
  - custom_components/home_keeper/assets.py
  - custom_components/home_keeper/devices.py
  - custom_components/home_keeper/device_compat.py
  - custom_components/home_keeper/reconcile.py
  - custom_components/home_keeper/appliance_report.py
  - custom_components/home_keeper/frontend/src/panel-asset-editors.ts
  - custom_components/home_keeper/frontend/src/panel-asset-form.ts
  - custom_components/home_keeper/frontend/src/stock-stepper.ts
related: [store, coordinator-entities, completions, documents-photos, transfer, events-api]
source_hash: 029c9802ad95
---

# Appliances and parts

An appliance ("asset" in code) is a JSON record about a physical thing: make, model, cost,
documents, metadata and parts. It owns a virtual device or points at a device of another
integration. Wear parts generate maintenance tasks, and the part counts the spare stock.

## Goals

- **G1. Metadata without a device.** An appliance keeps its data with or without a device.
- **G2. One device page per thing.** Tasks, part entities and tracked dates meet on one
  device page. Home Keeper never edits a device that it does not own.
- **G3. Survive registry churn.** A re-created or split device does not strand an appliance.
- **G4. Parts drive tasks.** Only the reconciler creates, updates and deletes wear tasks.
- **G5. Count uses with no counter.** A use count comes from a completion log.
- **G6. Stock is the household's.** No owner, sync or edit path deletes a spare count.

## Non-goals

- Linking task entities to a device (`coordinator-entities`), file storage
  (`documents-photos`), backup (`transfer`), completions (`completions`), events
  (`events-api`).

## Design

### The record

<<<<<<< HEAD
`assets.build_asset`, `merge_update` and `merge_part_update` validate the input, with no Home
Assistant imports. `update_part` adds or removes no part. To clear a tag, also send
`require_tag_scan: false`.
=======
`assets.build_asset`, `merge_update` and `merge_part_update` (1 part, only the sent fields)
normalize the input and raise `AssetValidationError`. No Home Assistant imports. `update_part`
adds or removes no parts. To clear a tag that needs a scan, also send `require_tag_scan: false`.
>>>>>>> feat/update-part-service

- `kind`, `virtual` (Home Keeper owns a device) or `existing` (another device), never changes.
- `manufacturer`, `model`, `serial_number` are first-class; `notes` is Markdown; `cost`
  feeds the report. `metadata` is a list of `{id, type, label, value}` (`text`, `link`,
  `date`). A `date` entry with `track: true` becomes a `date` sensor.
- `parent_asset_id` (virtual only) nests a device. `assets.would_create_cycle` stops loops.
- `managed_by` and `source` are create-only. An update with `managed_by: null` hands the
  appliance back to the user. `task_history` keeps completions of deleted tasks.

### Virtual and existing devices

`devices.async_reconcile_assets` runs at setup and after each change, parents first.
- **Virtual.** `devices._reconcile_virtual` registers `(home_keeper, asset_<id>)`, not the bare
  task id of a task device. It syncs name, make, model, parent and a `configuration_url` to the
  appliance page, and writes the device id back. Any user can list devices, so no serial number.
- **Existing.** `devices._reconcile_existing` refreshes an `identifiers`/`connections`
  snapshot. If the id is gone, `devices._resolve_by_snapshot` finds the new device of the owner.
- **Move.** If an appliance has a new device and its old id is gone from the registry,
  `devices._async_repoint_device_ids` moves the tasks, the related devices and the options
  to the new id. The store fires an updated event for each task and appliance that moves.
- **Prune.** An `asset_` device with no appliance is removed. A delete removes the virtual
  device, detaches its tasks, drops derived and buy tasks, and drops links to its parts.

### The per-entry device split

Home Assistant 2026.8 made device identifiers unique per config entry. Entities link to a
foreign device through `device_entry`. 2 setup steps repair data from the merge model:

- `devices.async_detach_legacy_merged_devices` removes our entry from a foreign device that
  has another entry, so the split has nothing of ours to divide.
- `devices.async_heal_split_device_ids` (setup, and `async_heal_after_contribution` after a
  contributed add) maps each stale id to a live device. A stale id still resolves to a
  composite, so `devices._split_successor` takes its split that is not ours, or an appliance
  snapshot match. Tasks, appliances and options share 1 mapping. It first merges the
  contributor tasks that the split duplicated (`store.async_merge_split_duplicates`).

`device_compat.py` (imports `TYPE_CHECKING`-only) holds each registry read that changed shape.

### Parts and spares

A part is `consumable` or `wear` (`assets._normalize_part`). Stock is decimal (`assets._round_stock`
keeps a whole value an `int`). `assets.stock_crossing` gives `low`, `out` or `restocked` to fire.
`reconcile.reconcile_buy_tasks` keeps a "Buy" task for a low part, and a new one below `buy_level`.

A task takes parts through `source.parts`, a list of `{asset_id, part_id, quantity}` from
`store.set_task_consumables`. A completion draws each part in `reconcile.stock_links` and
keeps lists in `stock_drawn` and `last_replaced_before`, so an undo gives each part back. The
load moves an old manual `source.part` into the list (`reconcile.migrate_consumable_link`). A
save drops links to a removed part, so the Remove part confirm names those tasks.

`assets.PART_USER_KEYS` (stock) and `assets.PART_OWNER_KEYS` split every part key. On a managed
appliance the user edits only stock. The owner writes the rest (`assets.apply_managed_parts`),
and a part it drops stays if the part tracks stock.

### Wear tasks and counted wear

`reconcile.reconcile_part_tasks` keys tasks by `source.part`. A part that needs no task now keeps it
disabled. `reconcile.resume_part_tasks` enables it, due only if a counted item is at its new limit.
An unnamed appliance takes its device name, and stores it as `device_name` for a missing device
(`reconcile.appliance_name`). `resolve.resolve_task_id` also finds the task by its old name.

- **Time wear:** 1 `floating` task anchored to `last_replaced` (`reconcile.qualify_iso`). A
  completion stamps `last_replaced` and consumes stock (`store._stamp_part_replacement`). Delete and
  move correct it (`store._restamp_last_replaced`, `store._wear_start`).
- **Counted wear** (`replace_unit: "uses"`, `assets.part_counts_uses`): a `use` task whose
  `next_due` is always `None`, and a dormant `triggered` replacement task. A use completion
  records only a completion (`reconcile.is_use_task` gates the stamp).

`reconcile.uses_since_replacement` counts use completions after `reconcile.cycle_start`, the last
completion or skip of the replacement task, as instants (no offset means UTC).
`reconcile.counted_uses` adds an imported `carried_uses` until the first cycle starts.
`store.settle_use_tasks` arms a replacement task at the target or past the `replace_also_every`
backstop. With no completion, it releases an enabled task that is below the limit that made it due
(`reconcile.replacements_to_release`). An edit does this in its own save
(`reconcile.clear_unreached_limits`). There, a task with no `due_cause` goes only if the old limits
were reached. `reconcile.trim_use_completions` keeps `assets.use_retention_cap` or all live uses.

### Appliance report and panel

`appliance_report.build_report` gives 1 row per appliance plus totals: cost, spares value
(unit cost times stock) and a grand total. `appliance_report.report_to_csv` localizes the
headers and escapes formula-like cells. The `export_appliance_report` service is admin-only.
`panel-asset-form.ts` renders the drawer and hides locked fields. The editors in
`panel-asset-editors.ts` change `_assetEdit.asset` in place. `stock-stepper.ts` merges stock taps.

## Trade-offs

- **Entity linking on a foreign device** over **always owning a device**: our entities stay
  on the real device page with no duplicate. Device triggers and per-device diagnostics come
  from config entries, so a linked foreign device offers neither. Virtual devices keep both.
- **Count from the completion log** over **a stored counter**: no reset path can drift, and
  each use keeps its note and photo. The cost is a retention rule and a target cap
  (`MAX_USE_TARGET`, 250), so the 500-entry completion cap never cuts the live count.
- **2 tasks per counted part** over **1**: a use and a renewal are different events.
- **A list of links on a task** over **parts that a wear item names**: any task takes parts.

## One-way doors

- Appliance: `kind`, `(home_keeper, asset_<id>)`, `metadata`, `parts`, `managed_by`,
  `source`, `task_history`.
- Part: `type`, `replace_interval`, `replace_unit` (with `uses`), `replace_also_every`,
  `action`, `use_noun`, `use_task_name`, `carried_uses`, the stock fields.
- Task: `recurrence_type: "use"`, `source.part` with `role` (absent is `replace`),
  `source.parts`, and `source.buy`. The `export_appliance_report` response keys.
- Completion entry: the `stock_drawn` and `last_replaced_before` lists, and `buy_level`.
