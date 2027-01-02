# Services

Everything that changes your data in Home Keeper is also a Home Assistant service, so you can
use it in automations, scripts, and voice control. The
[API reference](https://prestomation.github.io/ha-home-keeper/developer/api#actions) lists
all services and their fields.

To set up Home Keeper with services only, start with
[Use Home Keeper through services](./use-services.md).

## Tasks

- `home_keeper.add_task`, `update_task`, `delete_task`, and `list_tasks` create, change,
  delete, and list tasks. `list_tasks` returns a response. `add_task` and `update_task`
  take a `steps` list.
- `check_step` checks off 1 [task step](../tasks/task-steps.md), or clears its check.
- `complete_task` completes a task. To record it for an earlier time, set `completed_at`. You
  can also give `note`, `cost`, `photo`, and `who`.
- `update_completion` changes the details of the completion that you name in `ts`.
- `move_completion` changes the time of the completion that you name in `old_ts`.
- `snooze_task` moves the due date by `hours`, `skip_task` moves on to the next occurrence,
  and `set_due_today` moves the due date to today. None of these counts as a completion.
- `move_occurrence` moves 1 date of a fixed schedule. See
  [Fixed schedules](../tasks/fixed-schedules.md#move-one-date).
- `trigger_task` makes a triggered task due.
- `set_task_consumable` links a task to the parts in its `parts` list, and completing the
  task takes them out of stock. An empty list removes the links. The `asset_id`, `part_id`,
  and `quantity` fields are deprecated and will be removed in a later release.
- `delete_orphaned_tasks` deletes the tasks whose integration is not loaded. Only admins can
  use it.

## Notifications

`home_keeper.notify` sends a notification about due tasks, from a saved notification or
Profile, and returns `{matched, sent}`. See [Notifications](../views/notifications.md).

## Appliances

- `add_asset`, `update_asset`, `delete_asset`, and `list_assets` manage appliances.
- `update_part` changes some fields of 1 part.
- `adjust_part_stock` changes the stock of a part.
- `add_asset_document`, `update_asset_document`, and `remove_asset_document` manage links to
  manuals, warranties, and receipts. To upload a file, use the panel.
- `export_appliance_report` returns the appliance report.

`list_assets` and `export_appliance_report` return a response.

With `update_part`, the fields that you do not send keep their values. An empty value clears a
field. If the part cannot use a value, such as a unit with no interval, you get an
error and nothing changes.

If you clear `last_replaced`, the part has no date. A task with a time interval keeps its last
done and due dates. If a part counts uses and also has a time limit, the limit starts on the last
done date or the last skip of the replacement task. If that task has no such date, the limit
starts on the day that Home Keeper created the task.

Only admins can use this service. If an integration manages the appliance, you can change only
the stock fields. A change of a different field gives an error. This example changes the interval
of the part "Descaler" to 70:

```yaml
action: home_keeper.update_part
data:
  asset_id: Coffee machine
  part_id: Descaler
  replace_interval: 70
```

## Used amount and limit

The `list_tasks` reply has a `usage` object on each usage meter task and on both tasks of a
counted wear item. In the `list_assets` reply, the counted part has the object. Other tasks and
parts have no `usage` key.

| Field | Value |
|---|---|
| `consumed` | Amount used. For a counted wear item, the uses since the last replacement. |
| `target` | The limit. |
| `remaining` | `target` minus `consumed`. It is below 0 after you pass the limit. |
| `percent` | Part of the limit that is used, with 1 decimal. The maximum is 100. |
| `unit` | Unit of the meter, or `uses` for a counted wear item. It can be `null`. |
| `backstop_due` | Date and time of the time limit, or `null` if there is no time limit. |

If you skip the replacement task of a counted wear item, the count also starts again. If the
meter has no reading, `consumed`, `remaining` and `percent` are `null`. This is the object of a
counted wear item with 63 of 200 uses:

```yaml
usage:
  consumed: 63
  target: 200
  remaining: 137
  percent: 31.5
  unit: uses
  backstop_due: "2027-06-01T09:00:00+00:00"
```

For a usage meter task, the next-due sensor shows the same values. Its attribute names start
with `usage_`, such as `usage_consumed`. The name `backstop_due` is the same in both places.

You can send the parts from `list_assets` back to `add_asset` or `update_asset` as they are. Home
Keeper ignores the read-only fields: the `usage` object and the fields that start with `file_`.

## Import and export

`home_keeper.export_data` returns all your tasks and appliances as 1 document, and
`home_keeper.import_data` reads one back. Both return a response. See
[Import and export](./import-export.md).

## Use a name instead of an id

In every `task_id`, `asset_id`, `part_id`, and `document_id` field, you can give the name in
place of the id:

```yaml
action: home_keeper.complete_task
data:
  task_id: Replace furnace filter
```

If 2 things have the same name, you get an error that lists their ids. Copy the id from the
page of the task or appliance, or from beside the part or document.

You can also complete a task through the to-do list, with `todo.update_item` and the name of
the task:

```yaml
action: todo.update_item
target:
  entity_id: todo.home_keeper_tasks
data:
  item: Replace furnace filter
  status: completed
```
