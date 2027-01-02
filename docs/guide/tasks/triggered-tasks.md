# Condition-driven (triggered) tasks

An integration makes a **triggered task** due when something happens, such as a low battery
or a wet water sensor, and clears it when the problem is solved. These tasks have no
schedule. For
batteries, the
[Battery Notes glue integration](https://github.com/prestomation/ha-home-keeper-battery-notes)
does this.

When a triggered task is due, it shows in the panel and on the to-do list, and it turns on
the overdue sensor of its device. A **Managed by** chip names the integration that owns it.

When you complete the task, in Home Keeper or in that integration, the completion is saved.
The task then leaves the to-do list and waits in the **Monitored** section until it is due
again. Its history builds up over time. Triggered tasks are left off the calendar.

![Battery task detail: monitored, managed by Battery Notes, with replacement history](../../images/14-panel-battery-detail.png)

#### Integration-provided metadata chips (`task_chips`)

An integration can add chips to its tasks, to show facts such as the battery type, a part
number, or a link to order more. The chips show in the task list and on the dashboard card,
and only the integration can change them.

The integration sets the `task_chips` field of `home_keeper.add_task` or
`home_keeper.update_task`. Each chip is `{label, icon?, url?}`. The icon must be an `mdi:`
name, and the URL must start with `http://` or `https://`. A chip needs a label to show.

![Panel task list row showing a battery task with a "2× AAA" chip alongside the "Overdue" status and "Managed by Battery Notes" chips](../../images/37-panel-battery-chip-row.png)

![Panel task detail page showing the same battery task with a "2× AAA" chip and completion history](../../images/37b-panel-battery-chip-detail.png)

#### Sync `problem` binary sensors as tasks

You can turn every `binary_sensor` with the `problem` device class into a task, such as a
leak detector, an appliance fault, or a printer error, without writing an automation. To
turn this on, use **Problem sensor sync** on the **Settings** tab of the panel, or
**Sync problem sensors** under
**Settings → Devices & services → Home Keeper → Configure**. It is off by default.

Each task is due while its sensor reports a problem, and clears when the sensor reports OK.
It takes the device and area of the sensor. Because only the sensor can clear the task, fix
the problem at its source.

A due task shows as overdue in the task list, on the card, in a
[Profile](../views/profiles.md), and in notifications, where it offers **Snooze** instead of
**Mark done**.

To leave sensors out, exclude entities, devices, areas, or labels in the same settings. If
you exclude a device, all of its problem sensors are excluded.

To record how you fixed a problem, open the task and select **Add a note**. The note stays
with the sensor, even if the task is removed and created again, so you see it the next
time the problem happens. The [steps](task-steps.md) of the task also stay with the sensor.

![Synced problem-sensor task detail: armed and due-now, with a disabled Done button and the prompt explaining it clears when the source resolves it](../../images/16-panel-problem-sensor-detail.png)

![Tapping the disabled Done pops up a toast: the problem clears automatically when the originating integration resolves it](../../images/16b-panel-problem-sensor-blocked-toast.png)

![Editing the note on a synced problem-sensor task, showing a textarea seeded with the previous note and Save/Cancel buttons](../../images/18-panel-problem-sensor-note.png)
