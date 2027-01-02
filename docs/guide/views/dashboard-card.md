# Dashboard task card

You can put your tasks on a dashboard with the **Home Keeper Tasks** card
(`custom:home-keeper-card`), and complete them with a **Done** button. This works well for a
wall tablet.

To add the card, select **Home Keeper Tasks** in the dashboard **Add card** picker. Home
Keeper registers the card for you. The preview in the picker shows up to 3 tasks, so it
opens fast even if you have many. A card that you add from the picker shows up to 10 tasks,
and a card that you already have keeps showing all of them until you set a limit. See
[Limit the number of tasks](#limit-the-number-of-tasks).

On the card, you can:

- complete a task with **Done**. With **Confirm before completing**, the card asks you first
- see the count of [task steps](../tasks/task-steps.md). If steps are open, **Done** asks you first
- add a task, with [photos](../tasks/task-photos.md), using the **+** button in the header
- open the page of a task. See [Open a task from the card](#open-a-task-from-the-card)
- open the cover photo of a task
- open the documents linked to a task
- read the note of a task with its **Note** chip

To edit or delete a task, open its page in the panel.

In the card editor, you can:

- filter by status, area, device, label, recurrence type, a "due within N days" window, or a
  saved [Profile](./profiles.md)
- sort and group the tasks, and limit the number of rows
- choose what each row shows
- turn on **Hide card when empty**, which removes the card from the dashboard when no task
  matches. Without it, the card says "No tasks match this filter."

If the card uses a Profile, the Profile sets the status, areas, devices, and labels. To
narrow the list further, use **Limit to labels**.

The **Due soon** filter shows the tasks that are due in the next 7 days, including tasks due
later today, the same as in the panel.

A [buy task](../appliances/appliances.md#auto-create-a-buy-task-when-a-part-runs-low) for an
empty part shows under **Overdue** with a red **Out of stock** label, and `filter: overdue`
includes it. A buy task for a part that is low but not empty shows under **Shopping** with
**Low stock**. A snoozed buy task stays under **Shopping** until the snooze ends. If its part
is empty, it says **Out of stock**.
`filter: shopping` keeps all buy tasks, which includes those for empty parts. To remove buy
tasks from a card, use a Profile with **Exclude shopping**.

If you complete a task somewhere else, such as in the panel, the card updates right away for
admins. For other users, it updates when a Home Keeper entity changes, because Home
Assistant sends the instant update only to admins.

![Home Keeper task card grouped into status sections](../../images/card-grouped.png)

![Home Keeper card grouped by status, with Buy Anode rod under Overdue as Out of stock and Buy Descaling solution under Shopping as Low stock](../../images/553-card-empty-part-overdue.png)

#### Show the card only when a task is due

On the Home Keeper Tasks card, set **Filter** to **Due by today (incl. overdue)**, and turn on
**Hide card when empty**. In YAML:

```yaml
type: custom:home-keeper-card
filter: today
hide_when_empty: true
```

On any other card, such as the Home Assistant To-do list card, add a visibility condition
that reads the [count sensor](./profiles.md#attributes). The `due_today` attribute counts the
tasks with today as the due date. The `overdue` attribute is a separate count of the tasks at
or past their due date. This example shows the card if 1 of the 2 counts is more than 0. The
`attribute` key in a visibility condition needs Home Assistant 2026.5 or later.

```yaml
type: todo-list
entity: todo.home_keeper_tasks
visibility:
  - condition: or
    conditions:
      - condition: numeric_state
        entity: sensor.home_keeper_tasks
        attribute: due_today
        above: 0
      - condition: numeric_state
        entity: sensor.home_keeper_tasks
        attribute: overdue
        above: 0
```

#### Open a task from the card

To see the history of a task or edit it, select its name on the card. You can also select the
schedule, the status chip, or the empty space beside them. The page of the task opens in the
panel, and **Back** returns you to the dashboard.

The buttons, the cover photo, and the chips for the device, note, and documents keep their
own actions. If you use **Show notes**, the links in a note do too.

To open a task in a new tab, middle-click its name or press and hold it.

![Home Keeper task card with the name of a task selected with the keyboard](../../images/card-task-link.png)

#### Choose what each row shows

Each row shows the task name, and below it the schedule and the number of completions. These
options in the card editor change that:

| Option | Default | Shows |
| --- | --- | --- |
| **Show schedule** | On | The schedule, such as "Every month after completion" |
| **Show completion count** | On | The number of completions, such as "2 completions" |
| **Show notes** | Off | The task note |
| **Show area / device** | On | The device chip, or else the area chip |
| **Show labels** | Off | The label chips |

A task with a device shows the device chip, and other tasks show the area chip. Select a
device chip to open the appliance page in Home Keeper, if the device belongs to an
appliance, or else the device page in Home Assistant. Only admins can open the Home Assistant
device page. **Back** on the appliance page returns you to the dashboard.

![Home Keeper card rows with device chips and 1 area chip](../../images/card-device-chip.png)

In YAML, the keys are `show_schedule`, `show_history_count`, `show_notes`, `show_area`, and
`show_labels`. If you turn off both the schedule and the completion count, the chips move up
below the name. The status chip still shows the due date.

![Home Keeper task card with the schedule and completion count turned off](../../images/card-row-compact.png)

#### Start groups closed

A card that groups its tasks starts with every group open. On an overview dashboard, you can
start them closed, so that you see only the group names and counts. Select a group name to
open it.

| Option | Default | Effect |
| --- | --- | --- |
| **Start groups closed** (`collapsed`) | Off | Every group starts closed. |
| **Start these groups closed** (`collapsed_groups`) | None | The groups in the list start closed. |
| **Start a group closed above** (`collapse_above`) | 0 (off) | A group with more tasks than this number starts closed. |

If more than 1 option applies to a group, the group starts closed. `collapse_above` counts
the tasks that are left after **Max tasks shown**.

In `collapsed_groups`, name a status group `overdue`, `shopping`, `counted`, `today`, `soon`,
`later`, `monitored`, `none`, or `disabled`. For area and device groups, use the area ID or
device ID, and use `none` for the group with no area or device.

```yaml
type: custom:home-keeper-card
group_by: status
collapsed_groups:
  - overdue
  - today
```

A group that you open or close stays that way until you reload the page or change a card
option. These options work only on a card with `group_by`.

![Home Keeper task card with every status group closed](../../images/card-groups-collapsed.png)

![Home Keeper task card with every status group closed, at phone width](../../images/card-groups-collapsed-mobile.png)

#### Task photos on the card

A task with [photos](../tasks/task-photos.md) shows its cover at the start of its row.
Select the cover to see the full image. Any user can add photos, with **Add photo** on the
**New task** form.

#### Read a task's note from the card

A task with a note has a **Note** chip.

![Home Keeper task card row with a tinted Note chip beside the area and document chips](../../images/card-note-chip.png)

Select the chip to read the note, with its [Markdown](../tasks/markdown-notes.md)
formatting. The chip is there even if the row hides notes, so the row stays short and the
note is 1 tap away. To edit the note, use the panel.

![The note dialog open over the card, with the full note rendered as Markdown and a Close button](../../images/card-note-dialog.png)

#### Show a task's appliance documents on the card

If a task is attached to an [appliance](../appliances/appliances.md), the card can show the
appliance's documents on the task, including links, uploaded files, and metadata links.

1. Open the task in the panel editor.
2. Pick the documents under **Links to show on card**. This field appears if the appliance
   has documents.

Each document shows as a chip on the row and opens in a new tab. If you rename or remove the
document on the appliance, the chip changes too. In an automation, set the `card_links`
field of `home_keeper.add_task` or `home_keeper.update_task`.

![Home Keeper task card showing a row with "Owner's manual", "Reorder filter" and an "Installation guide (PDF)" file chip](../../images/card-task-links.png)

#### Filter by label: one card per subject

You can make a card for each subject, such as one for the car and one for the dog, with
Home Assistant labels. A task matches a label if the task, its device, or its area has it.

1. Open the task and pick labels in the **Labels** field. The `home_keeper.add_task` and
   `home_keeper.update_task` services also set labels.
2. Optional: give the same label to a device or appliance in **Settings → Devices** to
   include all of its tasks.
3. In the card editor, set **Limit to labels**. With more than 1 label, set **Any/All**.
4. Optional: turn on **Show labels** to see the labels on each row.

![Home Keeper card filtered to the "dog" label, showing label chips on each row](../../images/card-label-filter.png)

#### Limit the number of tasks

To keep a long list short and quick to draw, set **Max tasks shown** (`max_items`). If you
leave it empty or set 0, the card shows every task. A new card from the picker starts with
10.

![Home Keeper card with 2 tasks and a Show more button](../../images/card-size-more.png)

![The same card on a phone](../../images/card-size-more-mobile.png)

##### Show more

When the limit cuts the list, a **Show more** button at the end says how many tasks it
adds and how many are left, such as **Show 10 more (15 left)**. It adds as many tasks as
the **Max tasks shown** number, and at least 10. The focus moves to the first new task,
and a screen reader says how many tasks were added. After you reload the page, the card
shows **Max tasks shown** again.

![The card after Show more, with the first new task third in the list](../../images/card-size-after-more.png)

![The same card on a phone](../../images/card-size-after-more-mobile.png)

##### Height of the card

In a masonry view, the card is as tall as its list.

In a Sections view, the card fills its grid cell, and the list scrolls below the header. To
change the height, change the rows of the card in the dashboard editor.

![The card in a small cell of a Sections view, with the list scrolled](../../images/card-size-sections.png)

![The same card on a phone](../../images/card-size-sections-mobile.png)

##### Known limit

**Max tasks shown** limits the rows that the card draws. Each card still loads all your
tasks from Home Assistant, so with thousands of tasks it loads more slowly, even with a
limit.

```yaml
type: custom:home-keeper-card
max_items: 10
```
