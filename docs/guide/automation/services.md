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
- `adjust_part_stock` changes the stock of a part.
- `add_asset_document`, `update_asset_document`, and `remove_asset_document` manage links to
  manuals, warranties, and receipts. `add_asset_document` also adds a file. See
  [Upload a document](#upload-a-document-from-a-script-or-an-ai-agent).
- `export_appliance_report` returns the appliance report.

`list_assets` and `export_appliance_report` return a response.

## Upload a document from a script or an AI agent

You can add a PDF or an image to an appliance from a script or an AI agent. There are 3 ways.
For a tool that calls services, such as an agent over MCP, use a file in Home Assistant media or
a web address. An upload with an access token is for a script that sends HTTP requests.

Each file can be a PDF, PNG, JPEG, WebP, or GIF of 100 MB or less. Each appliance can have 50
documents or fewer. If you get an error, its message gives the cause.

### A file in Home Assistant media

1. Put the file into a media folder of Home Assistant. On Home Assistant OS and in a container
   install, the folder is `/media`. In other installs, it is the folder `media` in the
   configuration folder. To copy a PDF, use a file share such as the Samba app, or use the
   Terminal app. The upload button of the Media page takes images, video, and audio.
2. Wait until the copy to the media folder is complete. Home Keeper takes the file as it is at the
   time of the call, so a partial copy gives a document that is cut off. As an admin, call
   `home_keeper.add_asset_document`. Give the name or id of the appliance in
   `asset_id`, and give the document a `name`:

   ```yaml
   action: home_keeper.add_asset_document
   data:
     asset_id: Boiler
     document:
       name: Boiler manual
     media_content_id: media-source://media_source/local/manuals/boiler.pdf
   ```

In `media_content_id`, `local` is the name of the default media folder, and `manuals/boiler.pdf`
is the path in it. For a folder that you set with `media_dirs` in `configuration.yaml`, use its
name in place of `local`. The file itself must be inside a media folder. A symlink to a file
outside the media folders gives an error.

Home Keeper copies the file and keeps the original. Open the document in Home Keeper before you
delete the original.

### A file from a web address

The [Downloader](https://www.home-assistant.io/integrations/downloader/) integration of Home
Assistant gets the file, and then Home Keeper adds it. Thus a tool that only calls services can
add a manual that is on the web.

1. Make a folder in the media folder, such as `/media/downloads`.
2. Add the Downloader integration in **Settings > Devices & services**, and give it that folder.
3. Make a script with this code, and put your values in `url`, `file`, `asset_id` and `name`. An
   admin must run it, because both services are for admins only.

```yaml
sequence:
  - variables:
      url: https://example.com/boiler.pdf
      file: boiler.pdf
  - parallel:
      - sequence:
          - wait_for_trigger:
              - trigger: event
                event_type: downloader_download_completed
                event_data:
                  url: "{{ url }}"
              - trigger: event
                event_type: downloader_download_failed
                event_data:
                  url: "{{ url }}"
            timeout: "00:05:00"
          - if: >-
              {{ wait.trigger is none
                 or wait.trigger.event.event_type == 'downloader_download_failed' }}
            then:
              - variables:
                  result:
                    error: The download failed.
              - stop: The download failed.
                response_variable: result
          - action: home_keeper.add_asset_document
            data:
              asset_id: Boiler
              document:
                name: Boiler manual
              media_content_id: "media-source://media_source/local/downloads/{{ file }}"
      - action: downloader.download_file
        data:
          url: "{{ url }}"
          filename: "{{ file }}"
          overwrite: true
```

- If the download fails or takes more than 5 minutes, the script adds nothing and gives the response
  `error: The download failed.` A caller must ask for the response of the script to see it. Home
  Assistant does this for an AI agent that runs the script as a tool. For a slow download, the
  response can come only when the download ends.
- Keep the wait and the download in `parallel`, because some versions of Home Assistant send the
  event before `download_file` returns.
- Keep `overwrite: true`. If it is off and the name is there already, Downloader saves the file
  with another name. The event gives the name from the call, so the script adds the old file.

### An upload with an access token

1. Get a
   [long-lived access token](https://developers.home-assistant.io/docs/auth_api/)
   of an admin. You make it on your profile page, on the **Security** tab.

   The token gives full admin access to Home Assistant. Keep it secret, and do not put it in a
   shared script or a chat. Delete the token on the same tab when you no longer use it.

   If you do not trust the network, set `HA_URL` to an `https` address, because an `http` address
   sends the token as readable text.

2. Set the address of Home Assistant and the token:

   ```bash
   HA_URL="http://homeassistant.local:8123"
   TOKEN="your-long-lived-access-token"
   ```

3. Get the id of the appliance:

   ```bash
   curl -X POST -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
     -d '{}' "$HA_URL/api/services/home_keeper/list_assets?return_response"
   ```

   The reply has `service_response.assets`, and each appliance there has an `id` and a `name`.
4. Upload the file:

   ```bash
   ASSET_ID="the-id-of-the-appliance"
   curl -H "Authorization: Bearer $TOKEN" \
     -F "name=Boiler manual" -F "file=@boiler.pdf" \
     "$HA_URL/api/home_keeper/document/$ASSET_ID/new"
   ```

   Keep `new` at the end of the address, and Home Keeper gives the document an id. The reply
   has `asset` and `document`, and `document.id` is that id.

A part can have 1 file. To upload it, take the id of the part from `parts` in the list from
step 3. An upload replaces the file that the part has:

```bash
PART_ID="the-id-of-the-part"
curl -H "Authorization: Bearer $TOKEN" -F "file=@filter.pdf" \
  "$HA_URL/api/home_keeper/part_document/$ASSET_ID/$PART_ID"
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
