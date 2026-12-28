# Upgrading to Home Assistant 2026.8

Home Assistant 2026.8 changed how devices work: each device now belongs to 1 integration,
where before integrations could share it. Home Keeper used sharing to put the button and
sensors of a task on the page of the device that the task is about, such as a dishwasher
or a printer.

Home Keeper 0.13.0 adapts to this and repairs installations that already upgraded, so you
only need to update Home Keeper.

#### If you already upgraded Home Assistant

If you upgraded Home Assistant before you had this fix, it split your devices. You can
see this as:

- a second device for an existing item, sometimes labeled with a long
  identifier instead of a name
- tasks that shared a device page split across 2 entries when grouped by device
- for a companion integration such as Battery Notes or Bambu Lab, a duplicate
  task next to the original

When you update to 0.13.0, the next restart repairs all of this. Tasks return to the real
device, the leftover devices are removed, and duplicate companion tasks become 1 task
again. An item with a recorded completion is always kept, along with its history, notes,
and schedule.

#### If you have not upgraded Home Assistant yet

Update Home Keeper first. Version 0.13.0 removes itself from devices that other
integrations own before Home Assistant splits them, so there is nothing to repair. If you
upgrade in the other order, Home Keeper repairs it, and you get the same result.

#### Device triggers on devices of other integrations

The device page of another integration's device no longer lists Home Keeper triggers under
**Add automation**, because Home Assistant shows only the triggers of the integration that
the device belongs to.

If you have an automation that uses such a trigger, rebuild it with the task's entities,
`binary_sensor.<task>_overdue` and `sensor.<task>_next_due`, with the matching
`home_keeper_*` event, or with a [Home Keeper trigger](../automation/events.md#triggers).
They fire on the same changes. Home Keeper appliances keep their device triggers.
