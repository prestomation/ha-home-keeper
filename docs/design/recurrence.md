---
title: Task model and recurrence
summary: Builds and validates the task dict and computes when each task is due next.
implements:
  - custom_components/home_keeper/recurrence.py
  - custom_components/home_keeper/schedule_edit.py
  - custom_components/home_keeper/late_skip.py
  - custom_components/home_keeper/models.py
  - custom_components/home_keeper/frontend/src/defer.ts
  - custom_components/home_keeper/frontend/src/defer-dialogs.ts
  - custom_components/home_keeper/frontend/src/panel-defer.ts
  - custom_components/home_keeper/frontend/src/rrule.ts
  - custom_components/home_keeper/frontend/src/panel-rule.ts
max_lines: 200
exception: 6 recurrence types plus the RRULE engine and moved dates of a fixed schedule
related: [store, completions, sensor-tasks, appliances, events-api, transfer, frontend]
source_hash: 8b1dcb6a381e
---

# Task model and recurrence

A task is a plain JSON dict. `models.py` builds, validates and merges it. `recurrence.py`
calculates `next_due` from the task and an explicit `now`. The 5 frontend modules give the
panel and the dashboard card the Snooze, Skip and Due today actions and the schedule form.

## Goals

- **G1. One task shape.** Creation and edit share 1 validation, so every path stores the
  same keys for a recurrence type.
- **G2. Six recurrence types.** Each type in `const.RECURRENCE_TYPES` has 1 rule for
  `next_due` on creation, completion, skip and undo.
- **G3. Local wall time.** A schedule keeps the time of day that the user set, across a
  daylight-saving change and after a reload from storage.
- **G4. Defer without loss.** Snooze, skip and due today move the due date and never change
  the completion log or lose a fixed occurrence.
- **G5. Pure core.** Both Python modules import only the standard library, `dateutil.rrule`
  and `const.py`, and take time and zone as arguments, so unit tests and mutmut run without
  Home Assistant.

## Non-goals

- Arming a sensor or use task from a reading lives in `sensor-tasks`.
- The completion log lives in `completions`; storage and events in `store` and `events-api`.

## Design

### Task dict

`models.build_task` gives `id`, `created`, `name`, `notes`, `recurrence_type`, `device_id`,
`area_id`, `enabled`, `last_completed`, `next_due`, `completions`, `skips`, `active_season`,
`snooze_hours`, `source`, `managed_by` and display fields. `normalize_fields` adds the type keys:

| Type | Schedule keys | Created as | After completion |
|---|---|---|---|
| `floating` | `interval`, `unit` | due `now` | `completed_at` + interval |
| `fixed` | `rrule`, `anchor`, `moved_occurrences` | next schedule date | next schedule date |
| `one-off` | `due` | `due` (default `now`) | `None` (dormant) |
| `triggered` | none | `now` (armed) | `None` (dormant) |
| `sensor` | `sensor` block | `None` (dormant) | `None` (dormant) |
| `use` | none | `None` | `None` (always) |

`models.infer_recurrence_type` picks a type when a creation call names none: `interval` or `unit`
gives `floating`, `rrule`, `freq` or `anchor` gives `fixed`, and a bare name gives `one-off`. A
`last_completed` seed goes through `recurrence.apply_completion` first.

`models.merge_update` runs `normalize_fields` on the stored task plus the update:

- Fields in `managed_by.locked_fields` are removed from the update first.
- A type change reads `due` and `sensor` only from the update, and removes each key in
  `_TYPE_SCHEDULE_KEYS` that the new type does not use.
- `next_due` is calculated again only if a recurrence field changed its value
  (`models._same_schedule_value`), so a rename keeps a snooze and a finished one-off done. A fixed
  or floating task then follows [Edit of a schedule](#edit-of-a-schedule).
- A legacy `freq` or `interval` edit rewrites the rule. A new rule keeps or drops each move.
- Labels, card links, chips, `external_id`, the tag and `snooze_hours` change only if sent.

### Edit of a schedule

`schedule_edit.after_edit` gives the date of an edited `fixed` or `floating` task, also for
`reconcile.reanchor_edited_parts`. A `chosen` date (`due_cause`, from `defer`) and a missed fixed
date stay, unless a changed season excludes them. A floating task counts from its last completion or
skip, and one never done keeps its date. A fixed task takes its next new date, but not on a day that
is done or skipped. With no stored reason, a date that the old schedule does not give is chosen.
`schedule_edit.rehome_moves` keeps a move only if the new rule has its original day.

### Fixed schedules

`rrule` is an RFC 5545 RRULE body, and `anchor` is its DTSTART and gives the time of day.
`recurrence.normalize_rule` removes an `RRULE:` prefix, needs a FREQ in `const.RULE_FREQS`, and
refuses `const.RULE_FORBIDDEN_PARTS`, a rule over `MAX_RULE_LENGTH`, and a rule with no date in 20
years. The store runs the slow probe first in an executor (`recurrence.warm_rule`).
`recurrence.legacy_rule` converts `freq` and `interval` on input and in
`models.migrate_legacy_fixed_schedule`. `dateutil.rrule` expands the rule on naive local wall time.
`recurrence.effective_rule` first writes out each day that dateutil takes from DTSTART. A plain
monthly rule on the 29th to 31st becomes "that day or the last day of a shorter month". A yearly
rule on February 29 falls on February 28 in other years. `recurrence._fast_forward_start` moves an
old start by whole periods to near the probe. `recurrence._on_schedule` tells if a moment is a
schedule date.

`moved_occurrences` holds at most `MAX_MOVED_OCCURRENCES` `{from, to}` pairs. The engine removes
each `from` and adds each `to`. `recurrence.move_occurrence` takes the rule date or the current
`to`. A move to its own date undoes it, and a `to` in the past or on a schedule date is refused.
`next_due` changes only if it is the moved date or the new date is earlier, so a snooze stays.
`recurrence.prune_moves` drops past moves. `store.add_task` and `store.update_task` refuse
`moved_occurrences`, so each move is checked.

### Schedule form

Repeats, Every, Monthly on and the day buttons are views of `rrule`, the 1 copy of the rule.
`rrule.parseSimple` reads a rule, and `rrule.buildSimple` and `rrule.toggleDay` write it. Monthly on
offers `rrule.monthlyChoices`: the day of the first date or its weekday in the month (`2TU`, or
`-1TU` in the last 7 days). With `null` from `rrule.parseSimple`, only Reset to simple
(`rrule.resetToSimple`) is enabled. `panel-rule.ts` repaints each view in place, so the rule box
keeps focus. The card form uses `forms.reconcileRuleEdit`. `home_keeper/upcoming_occurrences` (in
the executor) gives the next dates and `skip_at`.

### How `next_due` is calculated

`recurrence.compute_next_due` derives a date from the task state alone. Floating adds the interval
to `last_completed`; with no completion it is `now`, and a missed task stays overdue. Fixed returns
the first schedule date after `now`. Triggered and sensor return `now`, which arms them. One-off
returns `due`. Use raises `ValueError`, and each caller skips it. `recurrence.add_months` clamps the
day (Jan 31 + 1 month is Feb 28) for a floating task. In the `set_time` due time mode the store
passes `due_time` to each call. `recurrence.floating_due` adds the interval, clamps to the season,
and `snap_to_due_time` sets that time on the date. A due `now` does not snap, and a floating snooze
rounds up. On load and due time change, `schedule_edit.retime_floating` retimes future floating
dates. `chosen` and off-schedule days stay. Every datetime is aware. `recurrence._regrid` and
`recurrence._local` move the stored anchor and `last_completed` into the zone of `now`, so 10:00
stays 10:00 after a clock change. A naive input gets the configured zone, and
`models.normalize_fields` refuses a naive fixed anchor in a daylight-saving gap. A stored datetime
is from `recurrence.DATETIME_MIN` (1900 UTC) to `recurrence.DATETIME_MAX` (2200 UTC).
`models.check_datetime` refuses an input outside it in `build_task`, `merge_update`, the store
mutations and the import. On load, `models.clamp_task_datetimes` gives a naive value the configured
zone and moves a value outside to the edge.

### Completion and skip

`recurrence.apply_completion` writes the log entry and moves `next_due`. An older completion only
fills in the log. For a fixed task, `_advance_fixed_schedule` moves past `max(now, next_due)`: Done
before the time of day clears today's date, and an overdue task passes all missed ones. The entry
keeps `prior_due` and, for a fixed task, `pruned_moves` for `remove_completion`; a floating entry
only as the first one, or after a deferral. A wear `start` fills an empty log.
`recurrence.skip_occurrence` writes to `skips` only and keeps `last_completed`. A floating task
becomes due 1 interval from `now`. A fixed task moves as it does on completion. Every other type
becomes dormant. A one-off is due again only when its completion log and its skip log are both
empty, after `remove_skip` or `remove_completion`.

`skip_if_late: {"at": "HH:MM"}` is on a fixed task that is not `completion_blocked`.
`late_skip.limit_after` calculates the limit: the first such clock time after the date on the
schedule, which a snooze keeps in `deferred_from`. `late_skip.due_to_skip` walks past each date
whose limit has passed, and the 1 skip has the first limit in `not_done_by`. The clock starts it.

### Snooze and due today

Both call `recurrence.defer`, which sets `next_due`, marks a scheduled task `chosen` and records no
log entry. On a fixed task it keeps the grid occurrence in `deferred_from`, so a later completion
loses none. `recurrence.snooze_from` counts a snooze from a due date later than `now`. Both need a
`next_due`. Due today keeps the date of an overdue task. `defer.deferVerbs` decides which of the 3
actions a task shows. `defer.snoozeTarget` repeats `snooze_from` and the set-time round-up, and
refuses a custom date that is not later. `defer-dialogs.ts` holds the menu and both dialogs;
`panel-defer.ts` binds them to the panel. The dialog also moves a later date of a fixed task.

### Dormant, disabled and one-off

A task with `next_due` set to `None` is dormant. `recurrence.is_overdue` and
`recurrence.is_due_soon` return false for it, and a surface that lists tasks skips it. A disabled
task keeps `next_due` but leaves the to-do list, the calendar, the per-task entities and the
transition events. `recurrence.one_off_expired` adds the retention option to `one_off_completed`,
and the coordinator deletes an expired task. For an overdue task in season,
`recurrence.overdue_repeat_passed` finds a date in a period: an interval past `next_due` (floating),
or a later schedule date except `deferred_from` (fixed).

### Seasons

`active_season` is 1 to `MAX_SEASON_WINDOWS` (12) `{"start": "MM-DD", "end": "MM-DD"}` windows. A
window can wrap the year end. `recurrence.clamp_season` moves a date outside it to the next season
start. `recurrence.next_in_season_occurrence` serves the fixed clamp, the calendar and
`upcoming_occurrences`. The walk stops after `MAX_SEASON_STEPS` (100) steps, or past 1 `_horizon`,
in which `normalize_rule` needs a date. `models.require_season_date` refuses a rule that has none.

## Trade-offs

- **`next_due` as stored state** over **a date derived on each read**: the log holds no deferral.
  The reason (`due_cause`) is stored with it, so an edit can take a date away.
- **A stored `chosen` reason** over **a guess from the date**: a snooze onto a schedule date stays.
- **Never completed means due now** over **due 1 interval later**: a seed date opts out.
- **Skips in their own list** over **a flag on a completion**: no reader must filter.
- **Moves in their own list** over **EXDATE and RDATE in the rule**: the form edits the rule
  text only, and a rule change keeps each move that still fits.
- **Re-home into the zone of `now`** over **storing a zone name**: ISO text holds no zone.

## One-way doors

- Stored: `recurrence_type` values, `interval`, `unit`, `rrule`, `anchor`, `moved_occurrences`
  (`from`, `to`), `due`, `next_due`, `last_completed`, `enabled`, `active_season`, `snooze_hours`,
  `skips`, `skip_if_late` (`at`), `not_done_by`,
  internal `prior_due`, `pruned_moves`, `deferred_from`, `due_cause`.
- Services: `add_task`, `update_task` (also the legacy `freq`), `snooze_task`, `skip_task`,
  `set_due_today`, `move_occurrence`, `trigger_task` ([INTEGRATING](../INTEGRATING.md)).
- Options: `due_time_mode` (`completion`, `set_time`) and `due_time` (`HH:MM`).
