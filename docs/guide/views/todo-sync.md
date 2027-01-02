# Send tasks to your to-do lists

You can copy your tasks to any to-do list in Home Assistant, such as a Google Tasks,
Todoist, or CalDAV list. You can then see and check off your tasks in the to-do app that
you already use.

#### Configuration

A [Profile](./profiles.md) sets which tasks go to the list.

1. Open **Settings → Profiles** and expand the profile.
2. Under **Sync to a to-do list**, pick a list in **To-do list**.

To stop the sync, clear the picker. Home Keeper then removes the open tasks of the profile
from the list.

The **Include** setting of the profile sets when a task is added to the list:

- **Overdue only**: when the task becomes due.
- **Overdue and due soon**: 3 days before the task is due.
- **Every scheduled task**: as soon as the task has a due date.

If [**Include use tasks**](./profiles.md#use-tasks) is on, the list also gets the use
tasks, with no due date. If you check off a use task, Home Keeper counts 1 use.

Each profile syncs to 1 list. To give each child their own list, for example, create a
profile for each one.

#### Buy tasks

You can put [buy tasks](../appliances/appliances.md#auto-create-a-buy-task-when-a-part-runs-low)
on the list of a Profile. The **Buy tasks** setting of the [filter](./profiles.md#buy-tasks)
sets what the list gets:

- **Include**: to add buy tasks, turn on **Add buy tasks to this list**. The switch is off by
  default.
- **Only buy tasks**: the list always gets the buy tasks.
- **Leave out**: the list gets no buy tasks.

The other filters of the Profile apply to buy tasks too.

**Text for buy tasks** sets how a line reads, such as "Buy fabric softener" or "Fabric
softener". The line also shows the amount to buy, such as "500 ml" or "×4". The amount is in
the item description if the list has one, and in brackets after the name if not.

With **Two-way sync** on, if you check off a buy task, Home Keeper completes it and restocks
the part. **Treat removed items as completed** applies to buy tasks too. If that
option is off or has no effect, a buy task that you remove stays off the list.

A buy task shows once on a list, also if the
[shopping list](../appliances/appliances.md#send-buy-reminders-to-your-shopping-list) or a
second Profile uses that list. If a buy task is on 2 lists and you check it off on one,
Home Keeper restocks the part once and checks off the other line.

#### Two-way sync

Home Keeper and the list update each other:

- If you check off an item on the list, Home Keeper completes the task and records it in
  the task history. When a recurring task is due again, a new item is added. The old item
  stays checked off.
- If you complete a task in Home Keeper and it still matches the profile, the item is
  checked off on the list. If the completion takes the task out of the profile, the item is
  removed. This happens, for example, when the profile includes only overdue tasks.
- If you change the due date of an item on the list, the task moves to that date. This
  works like a snooze, so the task keeps its time of day and its schedule. If you clear
  the date, Home Keeper puts it back.
- If a task stops matching the profile for another reason, such as when you disable it,
  Home Keeper removes its item.
- If 2 profiles sync the same task and you check it off on both lists, the task is
  completed once.

Each item has the due date and the notes of the task, if the list supports them. Dates use
the time zone of Home Assistant.

If you add your own item to the list, it stays there and does not become a task.

If the list already has an open item with the same name as a task, Home Keeper uses that
item instead of adding a second one. Checking it off completes the task, but Home Keeper
never changes or removes an item that you added.

To rename an item or change its due date on the list, you need a to-do list that gives
each item an ID, as Local To-do does. If you rename an item that Home Keeper added, Home
Keeper keeps your name.

Some tasks cannot be completed from a to-do list. If you check off one of these, it comes
back at the next sync. On a list that hides completed items, it comes back after 5 to 10
minutes. These are the tasks:

- A task that requires an [NFC tag](../tasks/nfc-tags.md) scan.
- A [synced problem sensor](../tasks/triggered-tasks.md#sync-problem-binary-sensors-as-tasks),
  or a task from a
  [declarative companion](./settings.md#declarative-companions-config-driven-no-separate-integration)
  that completes itself. The task goes away when the sensor returns to normal.

#### Options

Both sync options under the list picker are on by default.

- **Two-way sync**: turn this off to use the list only to view your tasks. Home Keeper
  then ignores check-offs and date changes on the list.
- **Treat removed items as completed**: some services, such as Todoist, hide completed
  items from Home Assistant. With this on, an item that stays off such a list for 5 minutes
  counts as completed, so a check-off there completes the task after 5 to 10 minutes. The
  completion gets the time when the item was first missing. An item that you delete, or
  move to another project, also counts as completed.

  This option has no effect on a list that shows completed items, as a Local To-do list
  does. This applies after a completed item was on the list for 5 minutes.

If the option is off or has no effect, a removed item is added again after 5 to 10 minutes.
A removed buy task stays off the list.

#### When 2 or more tasks are gone from a list

If 2 or more tasks are gone from a list, and none of the items that it showed before are
left, Home Keeper does not complete them. Buy tasks count too. After 5 to 10 minutes, an
admin gets the question **Tasks are gone** in **Settings → System → Repairs**. Select 1 of
these answers:

- **Complete them**: you checked off all of them.
- **Put them back**: the list lost them. Home Keeper adds them again.

The question does not include a buy task if its removal does not mean "completed". Such a buy
task stays off the list.

If you are not an admin, complete the tasks in Home Keeper, or add the items to the list
again. The question goes away when each task is completed or back on the list, or when you
select another list for the profile.

You also get this question if 2 or more tasks go from the list while Home Assistant restarts.
Other check-offs on this list also wait until you answer the question. If you ignore the question in
Repairs, it comes back when another task goes from the list or when Home Assistant restarts.

#### CalDAV and Nextcloud

CalDAV lists work, including Nextcloud, Baikal, and Radicale. Home Assistant checks a
CalDAV server every 15 minutes, so a change on the server can take that long to reach Home
Keeper.

In Nextcloud, pick a task list. The default **Personal** calendar holds only events, so it
does not show up as a to-do list.

![A Profile's Sync to a to-do list group, with the list it syncs onto picked](../../images/47-panel-profile-sync.png)

![A synced task with its due date on a to-do list card](../../images/48-todo-sync-synced-task.png)
