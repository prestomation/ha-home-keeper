# Services

Everything that changes your data in Home Keeper is also a Home Assistant service, so you can
use it in automations, scripts, and voice control. The
[API reference](https://prestomation.github.io/ha-home-keeper/developer/api#actions) lists
all services and their fields.

## Tasks

- `home_keeper.add_task`, `update_task`, `delete_task`, and `list_tasks` create, change,
  delete, and list tasks. `list_tasks` returns a response.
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
- `adjust_part_stock` changes the stock of a part.
- `add_asset_document`, `update_asset_document`, and `remove_asset_document` manage links to
  manuals, warranties, and receipts.
- `sign_document_upload_url` returns a link that uploads 1 document. See
  [Upload a document](#upload-a-document-from-a-script-or-an-ai-agent). You can also upload in
  the panel.
- `export_appliance_report` returns the appliance report.

`list_assets` and `export_appliance_report` return a response.

## Upload a document from a script or an AI agent

A script or an AI agent can add a PDF or an image to an appliance or to a part. It needs HTTP
access to Home Assistant and a
[long-lived access token](https://developers.home-assistant.io/docs/auth_api/)
of an admin. An automation can also call the service.

1. Call `home_keeper.sign_document_upload_url`. Set `asset_id` to the name or id of the
   appliance. Set `filename` to the name of the file.

   ```bash
   curl -X POST \
     -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
     -d '{"asset_id": "Dishwasher", "filename": "Dishwasher manual.pdf"}' \
     "$HA_URL/api/services/home_keeper/sign_document_upload_url?return_response"
   ```

   The reply holds the link in `service_response`:

   ```json
   {"service_response": {"url": "...", "expires_in": 600, "method": "PUT",
                         "max_bytes": 104857600}}
   ```

2. Send the document as the body of a `PUT` request to `url`, with no token and no form. Put
   quotation marks around the URL.

   ```bash
   curl -T "manual.pdf" "$url"
   ```

3. Read the reply. Status 200 shows that Home Keeper stored the document:

   ```json
   {"document_id": "...", "content_type": "application/pdf", "size": 482113}
   ```

To give the file to a part, add `part_id` with the name or id of the part in step 1. The reply
then has `part_id` in place of `document_id`.

The link works 1 time, for 10 minutes, for 1 document. Keep it secret like a password, because
any person who has it can upload 1 document. A maximum of 10 links can be open at one time. A
restart of Home Assistant closes all open links.

You can upload PDF, PNG, JPEG, WebP, and GIF documents of 100 MB or less. Each appliance holds
a maximum of 50 documents.

To make sure that the link accepts only 1 specific file, add its checksum as `sha256` in step 1.
`sha256sum "manual.pdf"` prints the 64 characters.

If the upload fails, the reply has a `message`. A failed upload also uses the link, so make a new
link before you try again.

| Status | Cause | What to do |
| --- | --- | --- |
| 400 | Wrong type, wrong checksum, or full appliance | Correct the cause in `message`. |
| 400 | Damaged or compressed upload | Send the file with no `Content-Encoding` header. |
| 404 | Link used, expired, or wrong, or appliance or part deleted | Make a new link. |
| 409 | The part has a file | Remove it with `home_keeper.remove_part_file`. |
| 413 | Document too large | Send a smaller document. |
| 500 | Home Assistant cannot write the file | Make sure that the disk has free space. |

If the part has a file when you call the service, you get an error. Remove that file first.

[`sign_document_url`](https://prestomation.github.io/ha-home-keeper/developer/api#actions) gives
the matching download link for a document. Use `sign_part_file_url` for the file of a part.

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
