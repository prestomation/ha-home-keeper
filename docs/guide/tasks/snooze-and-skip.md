# Snooze, skip and due today

You can move a task when you cannot do it on time, or when you want to do it sooner:

- **Snooze** moves the due date later.
- **Skip** passes over this time and moves the task to its next occurrence.
- **Due today** moves the due date to today.

Open a task and select **Snooze**, **Skip**, or **Due today** next to **Done**.

## Snooze

Pick 1 of 5 lengths, or set a date. A length counts from the due date, or from now if the
task is already due. A date must be later than that. The dialog shows the new due date
before you apply it.

The schedule stays the same, so if you snooze a monthly task from the 29th to the 6th, it is
due on the 29th again the next month.

For a task with a fixed schedule, the dialog also lists the later dates, and you can move 1
of them. See [Move one date](fixed-schedules.md#move-one-date).

## Skip

A task that repeats after each completion starts a new interval from today, and a task with
a fixed schedule moves to its next date. For a task measured in miles or hours, the next
interval starts from the current reading of the meter.

## Automatic skip

Some tasks are pointless when they are late, such as taking the bin out after the truck came.
Home Keeper can skip such a date for you and wait for the next one:

1. Edit a task that [repeats on a fixed schedule](fixed-schedules.md).
2. Turn on **Automatic skip**.
3. Set **Skip time** to a time of day, such as 9:00 AM.

If nobody does the task by the first 9:00 AM after its due time, Home Keeper skips that date
in the next few minutes. A bin that is due on Wednesday at 7:00 PM is skipped on Thursday at
9:00 AM, and is next due on the Wednesday after that. The line below the time shows the real
dates.

<img src="../../images/51d-panel-automatic-skip.png" alt="The task form with Automatic skip on, the time set to 9:00 AM and a line that gives the next due date and the date of its skip" width="820">

A snooze does not move this limit, so Home Keeper also skips a date that you snoozed to a later
time. For a [moved date](fixed-schedules.md#move-one-date), the limit counts from the new date.
The history shows the skip with the text "Not done by 9:00 AM". If you select **Done** after
the skip, that completion counts for the next date. To correct it, delete the completion from
the history.

In an automation, set the `automatic_skip` field of `home_keeper.add_task` or
`home_keeper.update_task`, or send an empty value to turn it off:

```yaml
action: home_keeper.update_task
data:
  task_id: Take the bin out
  automatic_skip:
    at: "09:00"
```

### Linked task

When a date is skipped, a second task can lose its purpose too. For example, "Take the bin
out" is due each Wednesday at 7:00 PM, and "Bring the bin in" is due each Thursday at 8:00 PM.
If the bin did not go out, this automation also skips the task to bring it in:

```yaml
triggers:
  - trigger: home_keeper.task_skipped
    target:
      entity_id: todo.home_keeper_tasks
conditions:
  - condition: template
    value_template: >-
      {{ trigger.event.data.name == 'Take the bin out' }}
actions:
  - action: home_keeper.skip_task
    data:
      task_id: Bring the bin in
```

It runs for each skip of the first task, also for a skip that you make yourself.

## Due today

Due today works right away, without a dialog, and leaves the completion history as it is.
The button shows for tasks that are not yet due.

On a fixed schedule, if you complete or skip a task after a snooze or due today, it moves
past the date that it showed before. For example, you select **Due today** on Wednesday for a
task that is due each Saturday, and complete it. The task is next due on the Saturday after
this coming one.

<img src="../../images/51-panel-skip-snooze-menu.png" alt="A task's Done button with its caret open, showing Snooze, Skip and Due today with a line each explaining what they do" width="820">

<img src="../../images/52-panel-snooze-dialog.png" alt="The snooze dialog: a duration dropdown and a line stating the date the due date moves to" width="820">

## Change the schedule

A snooze, a due today or a missed date stays when you change the schedule, unless a new season does
not have the date. A new interval counts from your last completion or skip, and a task that you
never did stays due. A date that you did or skipped early does not come back.

## Snooze length for each task

Some tasks need a short snooze and others a long one, such as 1 hour for medicine and 1 week
for a filter change. To set the length for a task, edit it and set **Snooze length** under
**Completion** to 1 hour, 4 hours, 1 day, 1 week, or 1 month.

The snooze dialog then opens on that length, and the **Snooze** button on a notification uses
it in place of the length of the notification. On a notification button, a month is 30 days.
To go back to the usual lengths, select **Usual length**.

<img src="../../images/71-panel-task-snooze-length.png" alt="The Completion section of the task form, with the Snooze length field open on its list of lengths" width="820">

In an automation, set the `snooze_hours` field of `home_keeper.add_task` or
`home_keeper.update_task` to the length in hours, or send an empty value to clear it.

If you set a time under **Settings → Due time**, a snooze of a task that repeats after
each completion lasts until the next set time after the snooze length. For example, with a
set time of 08:00, a 1 day snooze of an overdue task at 15:00 on Monday ends at 08:00 on
Wednesday. A change of this setting does not move a snooze that you made before. See
[Due time](../views/settings.md#due-time).

## Skips in the history

Skips appear in the task history, listed apart from completions, so they do not add to the
completion count or the average interval. Each one can have a note and the person who
decided to skip.

<img src="../../images/53-panel-skip-in-history.png" alt="A task's history with a skipped occurrence marked as skipped, sitting between two completions" width="820">

## Automations

You can also use these services:

- `home_keeper.snooze_task` takes `hours`, or an exact date and time in `until`.
- `home_keeper.skip_task` records a skip.
- `home_keeper.set_due_today` moves the due date to today. An overdue task keeps its due
  date, so you get no second overdue notification.

To change recorded skips:

- `home_keeper.update_skip` changes the note or the person.
- `home_keeper.move_skip` changes the date.
- `home_keeper.delete_skip` removes the entry. The due date stays where it is. If it was the
  skip that last reset a usage meter, the meter goes back. If it was the only skip of a
  one-off task that was never completed, the task is due again.

## On the dashboard card

Each row of the dashboard card has all 3 actions, with the same dialogs as the panel.

<img src="../../images/card-skip-snooze-row.png" alt="A dashboard card whose rows show snooze, skip and due today buttons ahead of the accent Done button" width="330">

## Turn actions off

To turn snooze, skip, or due today off, open **Settings → Snooze, skip and due today**.
All 3 start on. An action that is off is hidden in the panel and on the card. Snooze and
Skip are also removed from notifications. The services keep working, so your automations
are not affected. A task from a problem sensor always offers **Snooze**, because you
cannot complete or skip it yourself.

<img src="../../images/45c-panel-settings-skipsnooze.png" alt="The Snooze, skip and due today settings card, with a switch for each" width="500">
