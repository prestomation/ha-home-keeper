---
title: Task steps
summary: Keeps a checklist of steps in a task, clears it on Done and Skip, and puts it back on an undo.
implements:
  - custom_components/home_keeper/steps.py
  - custom_components/home_keeper/frontend/src/steps.ts
  - custom_components/home_keeper/frontend/src/panel-steps.ts
related: [completions, store, recurrence, transfer, events-api, sensor-tasks, frontend]
source_hash: 954b0be0600b
---

# Task steps

A task can hold an ordered list of steps. A user checks off each step on the Steps tab of the
task page while they work. Done and Skip clear the checks for the next time.

## Goals

- **G1. A check is never lost.** An undo puts the checks back, an edit of the list keeps them,
  and 2 people can check steps at the same time.
- **G2. Each way to complete clears.** The panel, the card, the to-do list, the device button,
  a tag scan, a notification, a list sync, a sensor and the service do the same.
- **G3. The user completes the task.** The last step leaves the task open.
- **G4. Open to the household.** Any signed-in user can check, add, change and remove steps.

## Non-goals

- Steps in the native to-do list and calendar. Their text is the name and the notes, because an
  edit of the item writes that text back to the notes.
- Boxes on the dashboard card. The card shows the count and links to the task page.

## Design

### Stored shape

`steps` on a task is a list of `{id, text, done, indent}`. An absent key is an empty list.
`const.MAX_TASK_STEPS` (100), `MAX_STEP_TEXT_LEN` (255) and `MAX_STEP_ID_LEN` bound it, and
`limits.ts` mirrors the first 2. `models.normalize_steps` is the 1 validator. It makes the text
1 line, gives an id to a step that has none, and refuses 2 steps with 1 id.

`indent` is 0 or 1, and absent means 0. `normalize_steps` sets it to 0 on the first step, which has
no step above it.

`add_task` and `update_task` take the whole list as `{id, text, indent}`.
`models.refuse_step_checks` refuses `done` there, so an old copy of the list cannot change a check.
`normalize_steps` takes each check, and an indent that is not sent, from the stored step with the
same id. Only an import sends `done`.

### Groups

The indented steps directly below a step are its sub-steps. A step with sub-steps is a group step.
Its `done` is calculated: true when each sub-step is done. `steps.settled` is the 1 function that
calculates it, and each read and write in `steps.py` and `normalize_steps` goes through it.
`store.load` settles the stored lists (`settle_stored`). So a reply, an export and the storage file
show the same value, and the calculation replaces a `done` that an import sends for a group step.

- `steps.check` on a group step sets each sub-step, in 1 save with 1 event.
- A step that loses its last sub-step keeps the check that it showed, because that is the stored
  value. A step that gets its first sub-step follows the sub-step.
- `steps.step_targets` gives the steps that a check sets.
- `partlyDoneSteps` in `steps.ts` gives the group steps with some sub-steps done. `paintBoxes` sets
  the `indeterminate` property of their boxes, and a browser tells a screen reader "mixed".

### Check a step

`store.check_step` sets 1 step to an absolute value through `steps.check`, and fires
`home_keeper_task_step_checked`. A call that changes nothing saves nothing and fires nothing.
The service `home_keeper.check_step` and the websocket command `home_keeper/check_step` both
call it. `resolve.resolve_step_id` finds the step by id, then by text.

### Clear and undo

`steps.clear_for_next_time` is the 1 function that clears. It writes `steps_checked` (ids) and
`steps_total` on the log entry, for the steps with no sub-steps. `steps_groups_checked` holds the
ids of the group steps that were done. Then it clears each step. These paths call it:

- `store.complete_task`, which each surface, sync and listener uses.
- `store.skip_task`.
- `problem_tasks.py`, which completes a mirrored task when its problem ends.
- `testing.py`, the fake for other integrations.

Only the latest Done or Skip clears (`sensor_tasks.is_latest_decision`). An older one fills in the
log, so the checks of the open job stay. A Done at the instant of an older one keeps its record.
`store.delete_completion` and `store.delete_skip` call `steps.restore` for the latest entry. It
checks the recorded steps again, and leaves a check that came after the Done. If the list changed
in between, a group step follows its sub-steps of now, and a former group step gets its check from
`steps_groups_checked`.

`recurrence.apply_completion` never clears, because `transfer.apply_history` replays an old
history through it. The scan `test_each_completion_path_clears_the_steps` in
`tests/unit/test_architecture.py` fails on a new path that skips the clear. An import gives a new
task the checks of the file. A task that is already here keeps its own (`steps.for_import`).

### Count

Only a step with no sub-steps counts. The event, the tab, the chips and the question of Done read
the count. `tests/fixtures/parity.json` has 3 rules, `step_counts`, `step_checks` and
`step_targets`, so that `steps.ts` and `steps.py` give the same result.

### Steps tab and editor

`panel-steps.ts` draws the tab at `/home-keeper/tasks/<id>/steps`. A tap shows at once and changes
the page in place (`patchChecklist`). `_openChecks` holds the taps with no answer, in order.
`checksStep` in `steps.ts` is the reducer for a tap, an answer and a load. `withOpenChecks` puts the
taps over the stored task, so the last tap wins and a tap that fails goes back. The last answer
loads the data again. The store sends `SIGNAL_DATA_CHANGED` after each save, and the websocket
command `home_keeper/subscribe` gives it to each open page. A load that changes only checks keeps
the boxes (`checklistPage`), so no key or tap is lost.

The editor is a draft in `_stepEdit`. The rules of its rows are pure functions in `steps.ts`. A
pasted list adds 1 step for each line, whole or not at all. `stepLines` removes the list markers
and gives each line that is deeper than the least indented one an indent of 1.

A group is a step with indent 0 and the indented steps below it. `moveStepRow` moves a group past
the full group above or below, and an indented step past 1 row. `dropStepRow` puts the steps of a
removed group head at the first level. `indentStepRow` refuses the first step and a step with
indented steps below it. A button calls it, and so does Tab when the cursor is at the start of the
text. Tab into a text selects all of it, so a keyboard user can go past each row.

Save sends ids, texts and indents. If it removes stored steps, it asks 1 time through
`confirmDestructive`. A task whose `managed_by.locked_fields` has `steps` offers the boxes and no
editor.

### Done with open steps

`openStepsQuestion` gives the question, or null. `confirmOpenSteps` in `panel-dialogs.ts` asks it
before a one-tap Done and before the completion dialog. The card asks it in `card.ts`, in 1
dialog with the prompt of a managing integration. The other surfaces have no dialog, so they
complete at once.

## Trade-offs

- **A whole-list edit plus a service for 1 check** over a service for each edit: the editor saves 1
  time, and a check never races with the text. The editor puts its changes on the newest list
  (`form-changes.ts`). Cost: for 2 edits of the same step at the same time, the last Save wins.
- **Ids on the log entry** over a copy of the steps: the history stays small. Cost: an undo cannot
  bring back a step that a user removed.
- **A flat list with an indent** over nested steps: 1 list holds the order, and a step keeps its id
  when it moves. Cost: the group of a step comes from its position.
- **The stored list holds the calculated `done` of a group step** over a value added to each reply:
  each reader of a task gets it. Cost: a new writer of `steps` must call `settled`.

## One-way doors

- The task field `steps` and its keys `id`, `text`, `done`, `indent`, in storage, services and
  exports.
- The log keys `steps_checked`, `steps_total` and `steps_groups_checked` on a completion and a skip.
- The service `check_step`, the websocket command `home_keeper/check_step`, and the event
  `home_keeper_task_step_checked` with its payload.
- The value `steps` in `changed_fields`, and the panel address `/home-keeper/tasks/<id>/steps`.
