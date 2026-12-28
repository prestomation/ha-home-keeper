# Task entities on device pages

A task that you attach to a device adds entities to the page of that device:

| Entity | What it shows or does |
|---|---|
| **Mark done** button | A press completes the task. |
| **Next due** sensor | The date and time when the task is due. |
| **Overdue** binary sensor | On when the task is overdue. Its attributes give `due_soon` and `next_due`. |

Use them on a dashboard, or as the trigger or condition of an automation. A task that only
a tag scan or its sensor can complete gets the 2 sensors without the **Mark done** button.

<img src="../../images/96a-device-entities-on.png" alt="A device page with a Mark done button and next-due and overdue sensors for each task" width="820">

## Turn the entities off

If you use the panel, [notifications](../views/notifications.md), or the to-do list for
your tasks, you can turn these entities off to keep your device pages short.

To turn them off, open **Settings** in the panel, go to the **General** card, and turn off
**Enable task entities on device pages**. Only admins can do this.

<img src="../../images/96b-panel-settings-entities-off.png" alt="The General card of Settings with the switch Enable task entities on device pages turned off" width="820">

When the switch is off:

- Home Keeper disables each task entity in the Home Assistant entity registry. The device
  page shows them under **+N disabled entities**.
- A new task on a device gets disabled entities.
- The entity ids stay. When you turn the switch on again, your dashboards and automations
  find the same entities.
- [Events](../automation/events.md), the logbook rows on the device page, the task count
  sensors and the notifications keep working, because they work without these entities.

<img src="../../images/96c-device-entities-off.png" alt="The same device page with the task entities folded into disabled entities links" width="820">

<img src="../../images/96d-device-mobile-entities-off.png" alt="The device page on a phone with the task entities disabled" width="390">

## Keep only some entities

Turn the switch off, then enable the entities that you use. On the device page, click
**+N disabled entities**, open the entity, and turn on **Enabled** in its settings. After
about 30 seconds Home Assistant adds the entity again. It stays enabled until you turn
the switch on and then off again. That disables it again.

## Turn the entities on again

Turn the switch on. Home Keeper enables each entity that it disabled. An entity that you
disabled yourself stays disabled. Home Assistant adds the entities after about 30
seconds.

The switch is also a field of the `home_keeper.set_options` service:

```yaml
action: home_keeper.set_options
data:
  task_device_entities: false
```
