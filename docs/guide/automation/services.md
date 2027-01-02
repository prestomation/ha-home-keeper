# Services

Everything that changes your data in Home Keeper is also a Home Assistant service, so you can
use it in automations, scripts, and voice control. The
[API reference](https://prestomation.github.io/ha-home-keeper/developer/api#actions) lists
all services and their fields.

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
