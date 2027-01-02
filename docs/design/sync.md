---
title: To-do, calendar and list sync
summary: Shows tasks as a to-do list and a calendar, and syncs them to external to-do lists.
implements:
  - custom_components/home_keeper/todo.py
  - custom_components/home_keeper/todo_items.py
  - custom_components/home_keeper/todo_gone.py
  - custom_components/home_keeper/todo_questions.py
  - custom_components/home_keeper/todo_list.py
  - custom_components/home_keeper/todo_list_sync.py
  - custom_components/home_keeper/todo_sync_driver.py
  - custom_components/home_keeper/repairs.py
  - custom_components/home_keeper/calendar.py
  - custom_components/home_keeper/shopping.py
  - custom_components/home_keeper/shopping_sync.py
  - custom_components/home_keeper/frontend/src/shopping-preview.ts
related: [profiles-notifications, appliances, coordinator-entities, store, recurrence]
source_hash: db7552a244ff
---

# To-do, calendar and list sync

Home Keeper shows its tasks as 1 native to-do list and 1 calendar. 2 syncs write tasks and buy
reminders to external lists, and read changes back.

## Goals

- **G1. Native surfaces.** Every live task is a to-do item and a calendar event. The built-in
  profile "All tasks" has this to-do list as its list. A tick on the item completes the task
  through the recurrence engine.
- **G2. Profile sync.** A profile puts the tasks it selects on 1 external list, with the buy
  tasks if the profile says so. A tick, a vanish or a date change on that list comes back into
  Home Keeper.
- **G3. Hold, never duplicate.** An add that the list cannot show yet is held, not sent
  again. A duplicate item is permanent, so a late item is the better failure.
- **G4. Buy lines.** An open buy task is 1 line on each list that wants it, also if 2 profiles
  use that list. A tick on the line means "bought" and restocks the part.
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
id. A tick calls `store.complete_task`, then `coordinator.async_settle_buy_tasks`. A new summary or
description goes to `name` and `notes`. A tick on a completed one-off is ignored.

The read-only `calendar.HomeKeeperCalendarEntity` makes 1-hour events, `uid` `{task_id}_{start}`,
for each task but a `triggered` or `sensor` one. `calendar._fixed_events` expands a `fixed` task
with its moves, inside its `active_season`. The dates from now to `next_due` are left out
(`calendar._due_ahead`); a snooze or a due today is its own event. Range queries use an executor.

### Pure planners and HA drivers

`todo_list.py` and `shopping.py` plan, with the shared item rules of `todo_items.py`.
`todo_list_sync.py` and `shopping_sync.py` read the lists and apply the plan. A plan holds ops plus
the bookkeeping after every op succeeds; `_apply` restores the entry of a failed op. A failed add
keeps its `replaces` (`not_added`). The base class `todo_sync_driver.TodoSyncDriver` holds the
re-entrancy guard, the 4-pass budget (`_run_passes`) and the calls to the lists. A list that does
not answer is not in the snapshot, and its entries stay. No driver writes to our own list.

### Item matching and the hold

`todo_items.resolve_tracked` finds the item of an entry by `uid` first, then by summary, an open
item before a ticked one. Text compares by `todo_items.same_text`, which ignores case and white
space, and an exact text wins. A `claimed` set spans the whole plan, so 2 entries never share 1
item. A planner adopts an open item with the same text (`todo_items.find_open`) before it adds one,
and marks the entry `adopted: True`. Home Keeper changes only items it added: a tick on an adopted
item counts, but the sync never changes the item, and its date is never a move. Due date and
description are written and compared only when the list supports them (`CAP_DUE_DATE`,
`CAP_DESCRIPTION`).

The `add_item` service returns no uid, so a new entry has `uid: None` and `added_at`. The CalDAV
entity shows a new item late, so a pass that cannot find the item keeps the entry verbatim. The item
is added again after `UNCONFIRMED_GRACE` (20 minutes, above the 15-minute CalDAV poll), or after
`EMPTY_LIST_GRACE` (1 day) on an empty list. `added_stamp` replaces a bad or future stamp. During a
hold, a ticked item with the same summary is not a tick, and never if its uid is in `older`.

### Profile sync

A sync is a profile: its `sync` block is `{entity_id, two_way, vanish_as_completed,
include_buy_tasks, line_style}` (`profiles.normalize_sync`). The first 2 toggles default on;
`entity_id: ""` is off. The built-in profile is not stored, so no sync runs for it. A use task has
`due: ""`, and a date that someone puts on its item is cleared. `todo_list.desired_by_sync` gives
the wanted tasks (name, local due date, notes, `last_completed`, `blocked`), minus the buy ones.
The store key `todo_list_items` maps `todo_list.sync_key` (profile id, task id) to `{entity_id, uid,
summary, due, last_completed, added_at}`, plus `user_named`, `adopted`, `older`. When
`completed_since` finds a newer `last_completed`, Home Keeper completed the task, so the item is
ticked off. When the task is due again, it gets a new item. Adds use `order_key`.

- **Tick.** With `two_way` on, the driver calls `store.complete_task` with `ORIGIN_TODO_SYNC`. Else
  the entry freezes. A task that is blocked or refuses the completion gets a new open item.
- **Vanish.** `todo_items.hold_absent` holds an absent item until no read shows it for
  `ABSENT_GRACE` (5 minutes). An unreadable list or a restart starts the time again. Before the last
  read, `_refresh` gets a new answer: 4 `update_entity` calls, as CalDAV skips 3. If `_means_done`
  then allows it, the task completes, at the time of the first read. Else the item is added again,
  and the old one goes if it comes back (`replaces`). An absent item never completes a task on a
  list that shows completed items (`completed_shown`).
- **All gone.** If 2 or more items of both syncs are absent and no item of the last read with them
  is left, they get `gone_at`. While absent, only an answer to the 1 repair issue of the list
  (`todo_questions.py`) completes them (`todo_gone.GoneLines`), if they did not get a new list.
- **Rename.** An item with a `uid` whose summary is not ours gets `user_named: True`, and the sync
  never renames it again.
- **Date move.** With `two_way` on, a date that is neither `due` in the entry nor the wanted date
  gives a `RescheduleOp`, which snoozes the task to the same local time of day. A completion in the
  same pass wins. If the snooze fails, the next pass writes the task date back.
- **Profile removed.** A deleted or switched-off profile removes its open items from the list.

### Buy lines

`shopping.buy_lists` gives the lists: the `shopping_list_entity` option, then each profile that
`profiles.syncs_buy_tasks`. `shopping.wanted_lines` gives 1 line for each part and list; the first
owner of a shared list sets its text, `two_way` and vanish rule. In `shopping_items`, the first list
of a part has its `part_key` and each other list has `<part key>@<list>`. `shopping.line_for` puts
the amount in the description or the title. A tick completes the reminder with
`ORIGIN_SHOPPING_LIST`, and a second pass ticks off its other lists before
`coordinator.async_settle_buy_tasks`. Absent lines follow the vanish rules above, but a line that
cannot mean "done" stays deleted (`dismissed`). A tick or an absence counts only for the reminder in
`task_id`, never for a later one of the same part.

### When a pass runs

The first pass waits for Home Assistant to start. After a task event or a settle, a pass reads the
lists only if `needs_pass` finds drift. A list state change and the 5-minute sweep force a read;
only the sweep sees a task fall due or a hold end. If a burst uses the budget, 1 more run follows.

## Trade-offs

- **A sync inside a profile** over **a sync record**: a sync never points at a missing filter.
- **A question** over **a longer grace**: an outage can last for longer than each grace.
- **Vanish means done, with a uid only** over **vanish means deleted**: Todoist needs it.
- **Retry** over **compensating writes**: a failed call keeps its entry, so no item is orphaned.

## One-way doors

- Each `sync` key of a profile (`profiles.normalize_sync`).
- Options `shopping_list_entity` and `shopping_line_style` (`with_verb`, `product_only`).
- Origins `home_keeper_todo_sync` and `home_keeper_shopping_list` in event payloads.
- Unique ids `home_keeper_tasks`, `home_keeper_calendar`; calendar event `uid`; to-do item order.
- Storage keys `todo_list_items`, `todo_lists` and `shopping_items` and their entry fields.
