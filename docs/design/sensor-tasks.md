---
title: Sensor tasks and problem sensors
summary: Tasks that arm from a live entity reading, and tasks that mirror problem binary sensors.
implements:
  - custom_components/home_keeper/due_cause.py
  - custom_components/home_keeper/sensor_tasks.py
  - custom_components/home_keeper/sensor_watcher.py
  - custom_components/home_keeper/template_context.py
  - custom_components/home_keeper/problem_tasks.py
  - custom_components/home_keeper/problem_sync.py
related: [recurrence, store, coordinator-entities, completions, companions-presets, events-api]
source_hash: 4d11f1a65704
---

# Sensor tasks and problem sensors

2 features let entities decide when a task is due. A **sensor task** (`const.REC_SENSOR`) is bound
to 1 entity by a user. A **problem-sensor mirror** is a `triggered` task for each problem
`binary_sensor`. Each is a pure decision module plus a driver with listeners.

## Goals

- **G1. Due on use, not only on time.** A task comes due when a meter advances by a
  target, when a reading crosses a limit, or when an entity enters a state.
- **G2. No false arms.** A restart, a missing entity or a dropout must not arm a task
  or record a completion that did not occur.
- **G3. Pure decisions.** The arm, clear and re-baseline rules run in unit tests with
  plain dicts and an explicit time.
- **G4. Problems mirror themselves.** A problem sensor that turns on arms its task, and
  the task clears itself when the sensor returns to OK.

## Non-goals

- The watcher does not create or delete sensor tasks. A user, a glue integration or a
  declarative companion makes them (see `companions-presets`).
- A sensor task has no predicted due date. `next_due` is `None` (dormant) or the arm
  time, so the calendar and the due-soon window do not show a dormant one.

## Design

`models.normalize_sensor` validates the `sensor` block: `entity_id`, `mode`, an optional `attribute`
and the mode fields, and rejects the fields of other modes. The 4 edge modes also take `for_seconds`
(a hold of 1 year at most) and `clear_on_recover`, true by default for `availability` only.

| Mode | Fields | Due when |
| --- | --- | --- |
| `usage` | `target`, `baseline`, `unit`, `also_every`, `combinator` | `reading - baseline >= target`, or the time backstop is due |
| `threshold` | `comparison`, `value` | the numeric comparison becomes true |
| `state` | 1 of `state`, `not_state` | the state string equals `state`, or is not `not_state` |
| `availability` | (none) | the entity becomes `unavailable` or `unknown` |
| `template` | `template` (no `attribute`) | the template renders true |

`sensor_watcher.render_template_result` is strict: a typo or a number is an error. It accepts `bool`
or true/yes/on/enable and false/no/off/disable. Errors log 1 time per task, at DEBUG if
`sensor_watcher._expected_failure` (no reading, or no unit for a life preset), else WARNING.
`template_context.template_variables` gives the [Settings](../guide/views/settings.md) variables,
`state`, `attributes`, `device_id` and `area_id`. `cached_template` keeps 64.

### Usage meters

`sensor_tasks.evaluate_usage` returns `arm`, `rebaseline`, no action or the result of a check. The
`baseline` is the meter reading at the latest completion or skip, as its history entry records it
(`store._reset_usage_baseline`). A first reading fills an empty one. `store._stamp_meter_start`
keeps the old baseline on the entry, and `sensor_tasks.baseline_after_delete` restores it, and
`unlink_meter_start` and `move_meter_start` fix the other entries.

- **Debounced reset.** 1 reading below the baseline is only a candidate. A second one, from a new
  entity report (`last_reported`), re-anchors the meter.
- **Time backstop.** `also_every` (`interval`, `unit`) counts from `sensor_tasks.latest_decision_ts`
  or `created`, in local time (`sensor_tasks.backstop_due`). A meter reset does not move it.
  `combinator` `any` arms on the first limit met; `all` needs both. With no reading, only a task
  with `also_every` is evaluated, so it comes due on time.

### Edge modes

`threshold`, `state`, `availability` and `template` share `sensor_tasks._evaluate_edge`, with their
own "condition met" test, `condition_met`, `crossed_at` and `sensor_tasks.condition_fingerprint`.

- A false-to-true change sets `crossed_at`. The task arms when the condition stays true for
  `for_seconds`, and the arm consumes the crossing. An armed task consumes a new crossing at once,
  so a steady true, or a completion while true, does not re-arm. A completion or skip during the
  hold consumes it too (`sensor_tasks._decided_since`).
- A false condition drops the crossing. With `clear_on_recover` it clears an armed task, but a
  task with a `request` reason only after the condition was true.
- An indeterminate reading (no state, `unavailable`, `unknown`, no boolean from a template, or for
  `not_state` such a text in an attribute) decides no action and ends a pending hold.
- A changed fingerprint (a condition field) drops the carried state: an edited task arms if true.

### The watcher

- **Baseline.** `SensorTaskWatcher` applies the decisions, and setup first runs
  `sensor_watcher.async_baseline`. Each edge task records its condition with no crossing, or `None`
  for no reading. The first definite reading after `None` is a baseline too. Kept edge state stays.
- **New tasks.** At setup the first companion pass marks its new and settled ids
  (`async_mark_tasks_new`). With no edge, a task arms on a true condition.
- **Triggers.** A state listener evaluates the tasks bound to the changed entity, or a template
  that names it. The 5-minute tick evaluates all tasks. A hold books a timer. 1 pass runs at a
  time; a request during a pass adds 1 more. A task that raises is logged and skipped.
- **Apply.** `arm` renders the companion notes, then calls `store.trigger_task` for the `limit`
  reason, unless the definition changed in that time. `rebaseline` calls `store.set_sensor_baseline`
  with no event. `clear` calls `store.complete_task` with `ORIGIN_SENSOR_RECOVER` if the task is
  still armed. `release` and `keep` call `store.release_task` or `confirm_due`.
- **Kept for a reload.** Edge state is in `hass.data` per entry; a disable or a removal drops it
  (`sensor_watcher.async_discard_edge_state`). Unload cancels the timers. Reset candidates are in
  memory. `store.async_repoint_sensor_entity` follows an entity id rename.

### Why a task is due

Task key `due_cause` holds `{kind, next_due, check}`, and counts only for that `next_due`, so an
undo restores it. `kind` is `limit`, `request` or `chosen`
([recurrence](recurrence.md#edit-of-a-schedule)). A request replaces a limit, no edit removes it.
**An edit settles the task.** Each `sensor` block writer calls `store._settle_definition` before its
save, with no await, so no pass mixes old and new. It reads both conditions of a changed
`sensor_tasks.definition` live, and `sensor_tasks.edit_ends_due` can make the task dormant in that
save: no completion, no stock change. With no Auto-clear, a task stays due if its reading went to
normal before the edit, except on a usage meter. With no reading, a longer hold or `set_task_meter`,
the stored `check` (`mark_edited`) waits for a reading. A longer hold counts from the due date, and
a snoozed, true task stays due. With no stored reason, only an edit of a reached limit ends it.

### Problem-sensor sync

`ProblemSensorSync` runs when `sync_problem_sensors` is on. It lists each enabled problem
`binary_sensor` except Home Keeper's own and the exclusions (entity, device, area, label).
`problem_sync._is_problem` gives `True`, `False` or `None`. The name is the trimmed sensor
`friendly_name`, but with no live state a mirror keeps its name. Passes run 1 at a time
(`_pass_lock`); the requests during a pass give 1 more pass. `problem_tasks.reconcile_problem_tasks`
is the pure diff. It returns the new task map, a changed flag and ordered ops (`created`, `deleted`,
`updated`, `armed`, `cleared`). `None` never arms or clears. `cleared` records a completion with the
sync origin and clears the [steps](task-steps.md). `problem_tasks.build_managed_by` locks the name,
type, device and area and sets `completion_blocked`. `store._reject_synced_problem` refuses
complete, skip and trigger from users; snooze is allowed. A user can edit `notes` and `steps`, and
`problem_tasks.remember` keeps both by entity id. `rename_problem_entity` moves a mirror to a new
id. A new or deleted mirror, or a new name or device, waits for the entities.

## Trade-offs

- **The edit settles the task** over **a mark for the watcher**: 1 save holds the result or `check`.
- **Edge state in `hass.data`** over **stored edge state**: a restart re-baselines from live
  readings, so an old crossing cannot replay as a false arm.
- **A check after an edit** over **a check on each reading**: a dropout or reset takes no date away.
- **Indeterminate ends the hold** over **keeping the crossing**: no reading is no true condition.
- **The key `not_state`** over **an operator**: an older version would read "is not" as "is".
- **Strict boolean templates** over **truthy results**: a number or typo cannot arm or clear.

## One-way doors

- The `sensor` block keys and modes, `source.problem_sensor`, `problem_notes` and `problem_steps`.
- The completion origins `home_keeper_sensor_recover` and `home_keeper_problem_sensor_sync`, and the
  template variable names, which saved templates use.
- `reading` and `meter_start` on completion and skip entries, and the task key `due_cause`.
