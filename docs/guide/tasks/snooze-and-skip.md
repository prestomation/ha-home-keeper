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

## Due today

Due today works right away, without a dialog, and leaves the completion history as it is.
The button shows for tasks that are not yet due.

On a fixed schedule, if you complete or skip a task after a snooze or due today, it moves
past the date that it showed before. For example, you select **Due today** on Wednesday for a
task that is due each Saturday, and complete it. The task is next due on the Saturday after
this coming one.

<img src="../../images/51-panel-skip-snooze-menu.png" alt="A task's Done button with its caret open, showing Snooze, Skip and Due today with a line each explaining what they do" width="820">

<img src="../../images/52-panel-snooze-dialog.png" alt="The snooze dialog: a duration dropdown and a line stating the date the due date moves to" width="820">

## Default snooze length

You can set 1 snooze length for all tasks. Open
**Settings → Snooze, skip and due today** and set **Default snooze length** to 1 hour,
4 hours, 1 day, 1 week, or 1 month. The setting is on **Standard lengths** at the start: 1 week
in the panel and on the card, and 1 day on notifications. The field shows when **Allow snooze**
is on. When it is off, the length still applies to services and to the **Snooze** button of a
notification with no other button that moves to the next task, as for a problem sensor task.

A task or a notification can have its own length. The snooze dialog in the panel and on the
card opens on the first of these lengths:

1. The snooze length of the task.
2. The default snooze length.
3. 1 week.

The **Snooze** button on a notification uses the first of these lengths:

1. The snooze length of the task.
2. The **Snooze length** of the [notification](../views/notifications.md#configuration).
3. The default snooze length.
4. 1 day.

A call to `home_keeper.snooze_task` without `hours` or `until` moves the task 24 hours until you
set a default snooze length. After that, it uses the first of these lengths:

1. The snooze length of the task.
2. The default snooze length.

A default of 1 month is a calendar month in the dialog, and 30 days on a notification button
and in `home_keeper.snooze_task`.

To set any length from 1 to 8760 hours, call `home_keeper.set_options`. Only admins can use
this service. An empty value clears the default.

```yaml
action: home_keeper.set_options
data:
  default_snooze_hours: 72
```

<img src="../../images/80-panel-settings-default-snooze.png" alt="The Snooze, skip and due today settings card with the Default snooze length field under Allow snooze" width="820">

<img src="../../images/80b-panel-mobile-settings-default-snooze.png" alt="The Default snooze length setting on a phone" width="330">

## Change the schedule

A snooze, a due today or a missed date stays when you change the schedule, unless a new season does
not have the date. A new interval counts from your last completion or skip, and a task that you
never did stays due. A date that you did or skipped early does not come back.

## Snooze length for each task

Some tasks need a short snooze and others a long one, such as 1 hour for medicine and 1 week
for a filter change. To set the length for a task, edit it and set **Snooze length** under
**Completion** to 1 hour, 4 hours, 1 day, 1 week, or 1 month.

On a notification button, a month is 30 days. To remove the length of the task, clear
**Snooze length** (**Default length**).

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

- `home_keeper.snooze_task` takes `hours`, or an exact date and time in `until`. Both are
  optional. See [Default snooze length](#default-snooze-length).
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
