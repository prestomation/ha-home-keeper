# Use Home Keeper through services

You can set up and run Home Keeper with Home Assistant services only. This page is for people and
for AI agents that do that.

## Main ideas

- A **task** is work that you need to do, such as a filter change. See
  [Concepts](../start/concepts.md).
- An **appliance** is the thing that you maintain, such as a fridge. See
  [Appliances](../appliances/appliances.md).
- A **part** is a consumable or a wear item of an appliance. See
  [Parts and wear items](../appliances/appliances.md#parts--wear-items).
- A **profile** is a saved filter of tasks. See [Profiles](../views/profiles.md).

## Choose the kind of task

| What you want | What to create |
|---|---|
| Work a fixed time after the last completion | A `floating` task |
| Work on set dates | A `fixed` task. See [Fixed schedules](../tasks/fixed-schedules.md). |
| Work that you do 1 time | A `one-off` task. See [One-off tasks](../tasks/one-off-tasks.md). |
| A sensor or a meter decides | A `sensor` task. See [Sensor tasks](../tasks/sensor-tasks.md). |
| A different automation decides | A `triggered` task. It is due when you create it. |
| Work after a number of uses that you count | A wear item with `replace_unit: uses` |
| A part that you replace on a time interval | A wear item with `replace_unit` as a time unit |

The first 5 rows are values of `recurrence_type` in `home_keeper.add_task`. For a triggered task,
`home_keeper.trigger_task` makes it due again after a completion. See
[Triggered tasks](../tasks/triggered-tasks.md).

For the last 2 rows, add a part with `type: wear` and a `replace_interval` to an appliance. Home
Keeper then creates the tasks. A time unit is `days`, `weeks` or `months`. See
[Count uses instead of months](../appliances/appliances.md#count-uses-instead-of-months).

## Examples

Do the examples in this order. Each one is 1 action.

### Add an appliance with a counted wear item

This adds a coffee machine with a descaler that is due after 200 uses or 6 months. Home Keeper
creates the tasks "Use Coffee machine" and "Replace Descaler (Coffee machine)".

```yaml
action: home_keeper.add_asset
data:
  name: Coffee machine
  parts:
    - name: Descaler
      type: wear
      replace_interval: 200
      replace_unit: uses
      replace_also_every:
        interval: 6
        unit: months
      stock: 2
      reorder_at: 1
      create_buy_task: true
```

### Record 1 use

A completion of the use task counts 1 use.

```yaml
action: home_keeper.complete_task
data:
  task_id: Use Coffee machine
```

### Read the count

The response lists all tasks. Both tasks of the wear item have a `usage` object with the count,
the limit and the time limit. See
[Used amount and limit](./services.md#used-amount-and-limit).

```yaml
action: home_keeper.list_tasks
response_variable: tasks
```

### Change the limit

This sets the limit to 150 uses. The count stays as it was.

```yaml
action: home_keeper.update_part
data:
  asset_id: Coffee machine
  part_id: Descaler
  replace_interval: 150
```

### Add a task that reads a meter

This task is due after the meter goes up by 500 L, or after 6 months.

```yaml
action: home_keeper.add_task
data:
  name: Change the water filter of the fridge
  recurrence_type: sensor
  sensor:
    entity_id: sensor.fridge_water_used
    mode: usage
    target: 500
    unit: L
    also_every:
      interval: 6
      unit: months
```

### Send a notification

This shows the overdue tasks as a notification in Home Assistant. The service returns
`{matched, sent}`. See [Notifications](../views/notifications.md).

```yaml
action: home_keeper.notify
data:
  target: persistent_notification
  status: overdue
```

## Good to know

- You can give a name in place of an id in a `task_id`, `asset_id` or `part_id` field. An id is
  safer, because a rename changes the name. See
  [Use a name instead of an id](./services.md#use-a-name-instead-of-an-id).
- If 2 things have the same name, the call fails and the error lists their ids.
- Only an admin can call the services that change appliances or settings. A call from an
  automation that no user started is permitted. See
  [Household users](../start/household-users.md).
- You cannot undo a delete.
- The `parts` field of `home_keeper.update_asset` replaces the whole list of parts, so a part
  that you leave out is deleted. To change 1 part, use `home_keeper.update_part`.
- The `profiles` field of `home_keeper.set_options` replaces the whole list of profiles. First
  read the list with `home_keeper.list_profiles`, then send back each profile that you keep, with
  its `id`.
