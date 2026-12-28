# Concepts

<!-- These 2 rules flag ordinary sentences, such as one that has an example. -->
<!-- vale ai-tells.VerbTricolon = NO -->
<!-- vale ai-tells.FormalTransitions = NO -->

A task is work that you need to do, such as changing a filter. It has a name, notes, a schedule, and
optionally a device that it belongs to.

There are 5 kinds of schedule. The names in the task form are in bold:

- **Repeats after each completion** (floating): the next due date counts from the day you
  last completed the task. For example, change the fridge filter 1 month after the last
  change. If you miss it, the task stays overdue until you do it.
- **Repeats on a fixed schedule** (fixed): the task is due on set dates, such as medicine
  every day at 8am. Completing it moves it to the next date, and the later dates keep their
  day and time, even when the clocks change. The calendar shows the next due date, so its
  event also moves if you snooze the task or complete it early. See
  [Fixed schedules](../tasks/fixed-schedules.md).
- **Just once** (one-off): the task happens 1 time. See
  [One-off tasks](../tasks/one-off-tasks.md).
- **Based on a sensor**: a sensor decides when the task is due, such as a generator
  service every 500 running hours. See [Sensor-based tasks](../tasks/sensor-tasks.md).
- **Triggered**: the task has no schedule. Another integration makes it due when something
  happens, such as a low battery. See [Triggered tasks](../tasks/triggered-tasks.md).

An appliance (also called an asset) is the thing that you maintain, such as a fridge,
furnace, or water heater. See [Appliances & virtual devices](../appliances/appliances.md).

Any user can open the panel. Users who are not admins can work with tasks and read about
appliances, but only an admin can change appliances, settings, profiles, and
notifications. Everyone can use the to-do list, calendar, device page buttons, and
dashboard card. See [Household users](household-users.md).

#### Active season

Some tasks only matter for part of the year. For these, set an **active season** on a task
that repeats after each completion or on a fixed schedule. If the next due date falls
outside the season, it moves to the start of the next season.

For example, you fertilize the yard every 2 months from April 1 to September 30. If you do
it on September 15, the task is next due on April 1 of the following year, not November 15.

To set a season, turn on **Active season** in the task form and pick the start and end
dates. For 2 seasons, such as spring and fall, select **Add another season**. A season can
run over the new year, such as November to March.

The `home_keeper.add_task` and `home_keeper.update_task` services take the same seasons as
a list of `{"start": "MM-DD", "end": "MM-DD"}` objects.

<img src="../../images/3b-panel-create-season.png" alt="The task form with Active season on, showing two windows with month and day pickers" width="820">

If the dates are different each year, such as for a pool, disable the task instead. See
[Disabled tasks](../tasks/disabled-tasks.md).

#### Put a task in a room

A task attached to a device is in the same area as the device. For a task with no device,
such as watering the plants in the living room, set the **Area** field in the task form.

You can also set an area on a task that has a device, and it replaces the area of the
device. Clear the field to go back to the area of the device.

You can group the Tasks tab by area, and filter a
[dashboard card](../views/dashboard-card.md) or a [Profile](../views/profiles.md) by area.
The `home_keeper.add_task` and `home_keeper.update_task` services can also set the area.

![The task form's Area field, holding the room a device-less task was placed in](../../images/42b-panel-task-area-form.png)

![The Tasks tab grouped by Area, with the task under its room instead of Unassigned](../../images/42c-panel-tasks-grouped-by-area.png)
