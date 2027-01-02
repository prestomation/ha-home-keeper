# Complete tasks with NFC/RFID tags

You can put a [Home Assistant tag](https://www.home-assistant.io/integrations/tag/) on a
thing and link it to a task. When someone scans the tag, the task is completed, without
opening a dashboard or writing an automation.

To set it up:

1. Add the tag in Home Assistant under **Settings → Tags**, or scan it with the companion app
   to register it.
2. On the task form, select the tag in **NFC/RFID tag**, or type the tag ID.

The **Done** button keeps working. If the same tag is scanned twice within 10 seconds, the
task is completed once.

If a task must be completed only by a scan, turn on
**Require a tag scan to complete**, which shows after you select a tag. This
blocks **Done** in the panel, on the card, on the to-do list, and in notifications, and the
device page has no **Mark done** button for the task.

![The task form's NFC/RFID tag picker and the require-scan toggle](../../images/44-panel-task-tag-form.png)

For the task of a wear item, select the tag on the wear item itself, in the part editor of
the appliance. See
[Scan a tag to complete a wear item's task](../appliances/appliances.md#scan-a-tag-to-complete-a-wear-items-task).

![A task row wearing the NFC chip, and a scan-required task with its Done button blocked](../../images/44b-panel-task-nfc-chip.png)

A scan fires the `home_keeper_task_completed` event with `origin: home_keeper_tag_scan`. In
an automation, you can pass the same origin to `home_keeper.complete_task` to complete a task that
requires a scan. See [docs/EVENTS.md](../../EVENTS.md).
