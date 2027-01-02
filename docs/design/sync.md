---
title: To-do, calendar and list sync
summary: Shows tasks as a to-do list and a calendar, and syncs them to external to-do lists.
implements:
  - custom_components/home_keeper/todo.py
  - custom_components/home_keeper/todo_items.py
  - custom_components/home_keeper/todo_list.py
  - custom_components/home_keeper/todo_list_sync.py
  - custom_components/home_keeper/todo_sync_driver.py
  - custom_components/home_keeper/repairs.py
  - custom_components/home_keeper/calendar.py
  - custom_components/home_keeper/shopping.py
  - custom_components/home_keeper/shopping_sync.py
  - custom_components/home_keeper/frontend/src/shopping-preview.ts
related: [profiles-notifications, appliances, coordinator-entities, store, recurrence]
source_hash: f1d2789582ea
---

# To-do, calendar and list sync

Home Keeper shows its tasks as 1 native to-do list and 1 calendar. 2 syncs write to external lists:
a profile syncs its tasks onto 1 list, and the buy reminders go onto 1 list. Both read changes back.

## Goals

- **G1. Native surfaces.** Every live task is a to-do item and a calendar event. The built-in
  profile "All tasks" has this to-do list as its list. A tick on the item completes the task
  through the recurrence engine.
- **G2. Profile sync.** A profile puts the tasks it selects on 1 external list. A tick, a
  vanish or a date change on that list comes back into Home Keeper.
- **G3. Hold, never duplicate.** An add that the list cannot show yet is held, not sent
  again. A duplicate item is permanent, so a late item is the better failure.
- **G4. Shopping list mirror.** Each open buy reminder is 1 line on the shopping list. A
  tick on the line means "bought" and restocks the part.
- **G5. Never break the caller.** A broken list costs a log line. A failed call is retried
  on the next pass and never compensated.

## Non-goals

- Import of foreign items. A bare summary cannot carry a recurrence, a device or a history.
- Time of day on a synced item. A to-do list holds a date, so the sync writes a date.
- Task selection (`profiles.matches_filter`) and buy reminders (`reconcile.reconcile_buy_tasks`).

## Design

### Own to-do and calendar entities

`todo.HomeKeeperTodoListEntity` lists 1 item per enabled task, with `uid` = task id. A `one-off`,
`triggered` or `sensor` task with no `next_due` is dormant and not listed. A `use` task has no date
and is listed. The due date is the local date of `next_due` (`recurrence.stored_moment`).
`todo_items.order_key` sorts by that date (none is last), then name with no case or accents, then
id. It declares only `UPDATE_TODO_ITEM`. A tick calls `store.complete_task`, then
`coordinator.async_settle_buy_tasks`. A tick on a completed one-off is ignored. A new summary or
description goes to `name` and `notes` by `store.update_task`. A `TaskValidationError` becomes a
translated `HomeAssistantError`. The store gets the `entity_id` for the logbook.

The read-only `calendar.HomeKeeperCalendarEntity` makes 1-hour events, `uid` `{task_id}_{start}`. It
shows no `triggered` or `sensor` task. Each other task is 1 event at a readable `next_due`.
`calendar._fixed_events` expands a `fixed` task with its moves, inside its `active_season`. The
dates from now to `next_due` are left out (`calendar._due_ahead`); a snooze or a due today is its
own event. `event` builds 1 event, the soonest. Range queries run in an executor thread.

### Pure planners and HA drivers

`todo_list.py` and `shopping.py` plan, with the shared item rules of `todo_items.py`.
`todo_list_sync.py` and `shopping_sync.py` read the lists and apply the plan. A plan holds ops plus
the bookkeeping after every op succeeds; `_apply` restores the entry of a failed op. The base class
`todo_sync_driver.TodoSyncDriver` holds the re-entrancy guard and the 4-pass budget (`_run_passes`),
`_read_lists`, `_gone_lists`, `_call`, `_capabilities` and `_warn_once`. A list that is unavailable
or does not answer is left out of the snapshot. The planner then keeps its entries, so an unreadable
list never reads as an empty one. No driver writes to our own list (`own_todo_entity_ids`).

### Item matching and the hold

`todo_items.resolve_tracked` finds the item of an entry by `uid` first, then by summary, an open
item before a ticked one. Text compares by `todo_items.same_text`, which ignores case and white
space, and an exact text wins. A `claimed` set spans the whole plan, so 2 entries never share 1
item. A planner adopts an open item with the same text (`todo_items.find_open`) before it adds one,
and marks the entry `adopted: True`. Home Keeper changes only items it added: a tick on an adopted
item still counts, but it is never removed, ticked off, renamed or rewritten, and its date is never
a move. When the item is not needed, the entry goes and the item stays. Due date and description (by
`same_text`) are written and compared only when the list supports them (`CAP_DUE_DATE`,
`CAP_DESCRIPTION`), or each pass rewrites them.

The `add_item` service returns no uid, so a new entry has `uid: None` and `added_at`. The CalDAV
entity shows a new item late, so a pass that cannot find the item keeps the entry verbatim. The item
is added again after `todo_items.UNCONFIRMED_GRACE` (20 minutes, above the 15-minute CalDAV poll).
`todo_items.added_stamp` replaces a bad or future stamp, so a hold ends. During a hold, a ticked
item with the same summary is not a tick, and never if its uid is in `older`.

### Profile sync

A sync is a profile: its `sync` block is `{entity_id, two_way, vanish_as_completed}` from
`profiles.normalize_sync`. Both toggles default on; `entity_id: ""` is off. The built-in profile is
not stored, so no sync runs for it. A use task has no date: its want has `due: ""`, and a date that
someone puts on its item is cleared. `todo_list.desired_by_sync` gives the wanted tasks of a profile
(name, local due date, notes, `last_completed`, `blocked`), minus the buy reminders of the mirror.
The store key `todo_list_items` maps `todo_list.sync_key` (profile id, task id) to `{entity_id, uid,
summary, due, last_completed, added_at}`, plus `user_named` and `adopted`. When
`todo_list.completed_since` finds a newer `last_completed`, Home Keeper completed the task, so the
item is ticked off. When the task is due again, a new item goes next to it. Adds use `order_key`.

- **Tick.** With `two_way` on, the driver calls `store.complete_task` with `ORIGIN_TODO_SYNC`. Else
  the entry freezes. A task that is blocked or refuses the completion gets a new open item.
- **Vanish.** `todo_items.hold_absent` holds an absent item until no read shows it for
  `ABSENT_GRACE` (5 minutes). An unreadable list or a restart starts the time again. Before the last
  read, `_refresh` gets a new answer: 4 `update_entity` calls, as CalDAV skips 3. If `_means_done`
  then allows it, the task completes, at the time of the first read. Else the item is added again.
  On a list that shows completed items (`completed_shown`), an absent item never completes a task.
- **All gone.** If 2 or more items of a list are absent and no item of the first such read is left,
  nothing completes. The entries get `gone_at` (see `_Missing`), and a repair issue asks the user.
- **Rename.** An item with a `uid` whose summary is neither the last written name nor the
  new name (by `same_text`) gets `user_named: True`, and the sync never renames it again.
- **Date move.** With `two_way` on, a date that is neither `due` in the entry nor the wanted date
  gives a `RescheduleOp`. `todo_list._live_date` reads a datetime in the local zone, except a
  midnight. `store.snooze_task` then changes only `next_due`, at the same local time of day. A
  completion in the same pass wins. If the snooze fails, the next pass writes the task date back.
- **Profile removed.** A deleted or switched-off profile removes its open items from the list.

### Shopping list mirror

The `shopping_list_entity` option names the list. `shopping.buy_tasks_by_part` keys each reminder by
`shopping.part_key`, because each low episode makes a new reminder. The `shopping_line_style` option
sets the title: the reminder name or the part name. `shopping.line_for` puts the amount in the
description, or in brackets after the title. A tick completes the reminder with
`ORIGIN_SHOPPING_LIST`. A deleted line stays deleted. A note that a person wrote is kept
(`user_described`). `coordinator.async_settle_buy_tasks` runs the mirror before and after the
reconcile. `shopping-preview.ts` is the panel copy of both functions, for the Settings preview.

### When a pass runs

The first pass waits for Home Assistant to start. After a task event or a settle, a pass reads the
lists only if `needs_pass` finds drift. A list state change and the 5-minute sweep force a read;
only the sweep sees a task fall due or a hold end. If a burst uses the budget, 1 follow-up run
starts after `FOLLOW_UP_DELAY`. An options change moves the watch (`_watch_lists`).

## Trade-offs

- **A sync inside a profile** over **a sync record**: a sync never points at a missing filter.
- **A question** over **a longer grace**: an outage can last for longer than each grace.
- **Vanish means done, with a uid only** over **vanish means deleted**: Todoist needs it.
- **Retry** over **compensating writes**: a failed call keeps its entry, so no item is orphaned.

## One-way doors

- Profile `sync` keys `entity_id`, `two_way`, `vanish_as_completed`.
- Options `shopping_list_entity` and `shopping_line_style` (`with_verb`, `product_only`).
- Origins `home_keeper_todo_sync` and `home_keeper_shopping_list` in event payloads.
- Unique ids `home_keeper_tasks`, `home_keeper_calendar`; calendar event `uid`; to-do item order.
- Storage keys `todo_list_items`, `todo_lists` and `shopping_items` and their entry fields.
