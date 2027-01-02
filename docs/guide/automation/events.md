# Events & automations

Home Keeper fires a Home Assistant event for every change, so you can build automations on
them:

| Object | Events |
| --- | --- |
| Task | created, updated, completed, uncompleted, completion edited, deleted, armed, snoozed, due today set, skipped, step checked, overdue, no longer overdue, due soon, action after Done ended |
| Part | low stock, out of stock, restocked |
| Appliance | created, updated, deleted, archived, restored |
| Companion | connected, suggested |

You can trigger on an event in 3 ways:

- Pick a Home Keeper trigger, such as **Task became overdue** or **Spare part out of
  stock**, in the automation editor. See [Triggers](#triggers).
- Use the **Event received** trigger on the Home Keeper **Events** entity. See
  [Events entity](#events-entity).
- Use a `platform: event` trigger with the event name.

## Triggers

There is a trigger for each event, on Home Assistant 2026.1 and later. In **Add trigger**,
you can find them in 3 places:

- **By target**: pick a device, area, or label, and look under **Home Keeper**.
- **By type**: pick **Home Keeper** under **Integrations**.
- **Search**: type a word from the trigger name, such as `overdue`.

![Add trigger, By target, with the Home Keeper triggers of an appliance](../../images/79-automation-trigger-by-target.png)

![Add trigger, By type, with Home Keeper selected](../../images/79b-automation-trigger-by-type.png)

![A search for overdue finds the Task became overdue trigger](../../images/79c-automation-trigger-search.png)

### Target

A task, part, or appliance trigger needs a target, which sets which of them can fire it:

| Target | The trigger fires for |
| --- | --- |
| Entity | The task, part or appliance of the Home Keeper entity |
| Device | The tasks, parts and appliances on the device |
| Area | The tasks and devices in the area, and each task with that area |
| Floor | The areas on the floor |
| Label | The tasks with the label, and the entities, devices and areas with it |
| Home Keeper device | All tasks, parts and appliances |

A task without a device has no entities, so target it by its area or label, or pick the Home
Keeper device or to-do list. The triggers for companions, declarative companions, and data
export and import work without a target.

![The Task became overdue trigger with a device target](../../images/79d-automation-trigger-added.png)

The target is checked each time the event fires, so a task that moves to another device
takes its trigger with it, and a removed task or device stops firing. The count next to the
target can show 0 even though the trigger works.

The event is in `trigger.event`, as with a `platform: event` trigger:

```yaml
automation:
  - alias: "Garage task overdue"
    triggers:
      - trigger: home_keeper.task_overdue
        target:
          area_id: garage
    actions:
      - action: notify.notify
        data:
          message: "Overdue: {{ trigger.event.data.name }}"
```

The trigger name is the event name without `home_keeper_`, such as
`home_keeper.task_completed` or `home_keeper.part_low_stock`.

### Device triggers

The older device triggers on appliances and task devices still work, but use the Home Keeper
triggers for new automations. In Home Assistant 2026.7 and later, device triggers are under
**By type → Device** in **Add trigger**. Home Assistant offers them only for the integration
that a device belongs to.

## Events entity

The `event.home_keeper_events` entity, on the Home Keeper device, gets every event,
including events of tasks without a device. Its history shows each event, and each one also
shows in the logbook, next to the rows of the to-do list.

![The Home Keeper device with the Events entity](../../images/79e-device-service-events.png)

With the **Event received** trigger, you can react to more than 1 kind of event at once.
This trigger needs Home Assistant 2026.7 or later, or the Labs preview in 2026.6.

```yaml
automation:
  - alias: "Any task done"
    triggers:
      - trigger: event.received
        target:
          entity_id: event.home_keeper_events
        options:
          event_type: [task_completed, task_skipped]
    actions:
      - action: notify.notify
        data:
          message: "{{ trigger.to_state.attributes.name }}"
```

The event type is the event name without `home_keeper_`. The attributes are the event data,
except the large fields `source`, `managed_by`, `task_chips`, `active_season`, `note`,
`photo`, and `sections`. To react to 1 task, add a condition on the `task_id` attribute.

The Events entity can miss an event that fires while Home Keeper reloads, which can happen
after you change its options. The Home Keeper triggers get every event.

This automation adds a part to the shopping list when it goes out of stock. Use it for
parts that have [Auto-create buy
task](../appliances/appliances.md#auto-create-a-buy-task-when-a-part-runs-low) turned off:

```yaml
automation:
  - alias: "Spare out of stock → shopping list"
    trigger:
      - platform: event
        event_type: home_keeper_part_out_of_stock
    action:
      - service: todo.add_item
        target: { entity_id: todo.shopping_list }
        data:
          item: "{{ trigger.event.data.part_name }} ({{ trigger.event.data.vendor }})"
```

For parts with Auto-create buy task, the
[shopping list sync](../appliances/appliances.md#send-buy-reminders-to-your-shopping-list)
does this for you, and removes the line when you restock.

Each event fires once, when something changes. After a restart, tasks that were already
overdue do not fire again. The full list of events and their data is in
[docs/EVENTS.md](../../EVENTS.md).

## Task history in the logbook

The logbook gets a row for each of these task events:

| Event | Row |
| --- | --- |
| Completed | was completed by Ann |
| Completed on an earlier day | was completed by Ann on 2026-10-20 |
| Completed by a sensor | was completed by its sensor |
| Action after Done ended | turned off input_boolean.filter_dirty after Done |
| Completion removed | had a completion removed |
| Completion of an earlier day removed | had its completion on 2026-10-20 removed |
| Skipped | was skipped |
| Snoozed | was snoozed until 2026-10-20 |
| Due soon | is due in 48 hours |
| Overdue | became overdue |
| No longer overdue | is no longer overdue |
| Armed | became due |
| Due today set | was set to due today |
| Occurrence moved | has its occurrence on 2026-11-01 moved to 2026-11-03 |

A completion row shows the date of the completion if it differs from the date of the row, in
your Home Assistant time zone. If you change the time of a completion, you get 2 rows, one
for the removed completion and one for the new one.

Each row starts with the task name. You find the rows in:

- **Activity** in the sidebar, filtered to the Home Keeper to-do list
- the logbook of the Home Keeper to-do list
- the Activity card on the device page of a task with a device

The logbook text is in English. Creating, updating, and deleting a task add no row to the
to-do list.

Each row also shows who made the change:

| Change made by | The row shows |
| --- | --- |
| A user in the panel or on the to-do list | That user |
| The **Complete** button or a tag scan | The user who pressed or scanned |
| A tick on a synced to-do list or the shopping list | The user who ticked, if Home Assistant knows it |
| An action that a user calls | That user |
| An automation or a script | That automation or script |
| Home Keeper on its own, such as **became overdue** | No user |

The **is no longer overdue** row names whoever ended the overdue period, for example by
completing the task.

The event has the same information, so an automation can read the user from
`trigger.event.context.user_id`. For a tag scan, this is the user who scanned, and the
parent of the context is the scan. Changes that Home Keeper makes on its own, such as
becoming overdue, have no user.

![The Activity page filtered to the Home Keeper to-do list, with a row for each task event](../../images/logbook-after-panel.png)

![The Activity card on the device page of a water heater, with the completion of its task](../../images/logbook-after-device.png)

### Show the history on a dashboard

A card that reads the logbook, such as
[Chronicle Card](https://github.com/KadenThomp36/chronicle-card), can show these rows. All
tasks share the Home Keeper to-do list, so 1 source covers all of them:

```yaml
type: custom:chronicle-card
title: Task history
days_back: 30
sources:
  - type: logbook
    entities:
      - todo.home_keeper_tasks
```

The logbook filters only by entity. To show 1 kind of row, filter on its text with the
`search` option.

A task gets a **became overdue** row when it becomes overdue, and an **is no longer overdue**
row when that ends, which happens when you:

- complete it
- skip it
- snooze it
- move its date to the future
- disable it

A sensor can also end it by clearing the task. Both rows contain "overdue", so this card
shows when each task became overdue and when it stopped:

```yaml
type: custom:chronicle-card
title: Overdue tasks
days_back: 30
sources:
  - type: logbook
    entities:
      - todo.home_keeper_tasks
filters:
  search: overdue
```

For completions, use `search: was completed`. `search` takes 1 text, so use 1 card for each
kind of row.

The logbook keeps rows as long as the recorder keeps data, which is 10 days by default. To
keep them longer, set `purge_keep_days`:

```yaml
recorder:
  purge_keep_days: 90
```

The rows need the recorder to keep the Home Keeper to-do list. If your recorder `exclude`
has the `todo` domain or the to-do list, the logbook stays empty.
