# Getting around the panel

The panel has the **Tasks**, **Appliances**, and **Settings** tabs. Any user can open it. See
[Household users](household-users.md) for what users who are not admins can do.

![The Tasks tab: scope pills with counts, a task row per line with its status at the end](../../images/1-panel-task-list.png)

On the **Tasks** tab, you can:

- filter by status with the scope pills
- search with the **Search** box
- pick a saved Profile under **Profile**, or group the list with **Group by**
- create a task with **Add task**
- change a task with **Edit**, which opens a form with the groups Basics, Schedule,
  Placement, and Completion. Select **Save** at the top or **Delete** at the bottom.

Select the device chip of a task to open its appliance. In the appliance list and on an
appliance page, the chip opens the device in Home Assistant, and a mark on the chip shows
this.

The **Search** box matches the task name, notes, device, area, and the companion that made
the task. A task must contain every word that you type, in any order, and accents do not
matter, so `cistic` finds `Čistič`. The counts on the scope pills follow your search.

![The Tasks tab with the word filter typed in the Search box, the list narrowed to the tasks that match and the scope pill counts down to match](../../images/57-panel-task-search.png)

#### Presets for your home

Home Keeper has [presets](../views/settings.md#declarative-companions-config-driven-no-separate-integration)
that watch common things, such as firmware updates, and
[integration presets](../views/settings.md#integration-presets) that watch parts and
supplies, such as a robot vacuum filter. When a preset matches entities in your home, the
**Tasks** tab tells you about it.

The first time, a dialog lists each matching preset with its number of entities. Pick the
presets that you want and select **Add**. They are saved with their default settings, which
you can change later under **Settings → Companions**. A preset that matches more than 50
entities waits on a card above the task list instead, where **Set up** lets you narrow it
before you save.

![The Presets you can use dialog with 2 checked rows, Firmware update available (2 entities match) and a Pawsistant preset](../../images/76-panel-preset-dialog.png)

If you select **Not now**, the presets stay on a card above the task list. On the card:

- **Set up** opens the Add dialog for that preset, where you check it and save.
- **Not now** hides the card.
- **See all presets** opens **Settings → Companions**.

![The Presets for your home card above the task list, with a Set up button for Firmware update available](../../images/77-panel-preset-card.png)

The dialog opens once for each preset, and a preset that you hide stays hidden. If a
preset starts to match later, for example after you install an integration, the dialog
opens again with that preset. A preset that matches more than 50 entities appears on the
card. These choices are saved for your user, so they are the same on every browser and
phone.

![The Presets you can use dialog on a phone](../../images/76c-panel-mobile-preset-dialog.png)

![The Presets for your home card on a phone, above the task list](../../images/77c-panel-mobile-preset-card.png)

![A task's page with its edit form open in a drawer beside it, the schedule and completion history still readable](../../images/54-panel-task-detail-edit.png)

### Task list bar

The **Search** box, **Filters** button, and **Add task** button are in a bar that stays at
the top of the screen as you scroll.

On a phone, select **Filters** to show the scope pills, **Profile**, **Group by**,
**Layout**, and **Print labels**, and select it again to hide them. This choice is kept in
your browser.

Each active filter shows as a chip under the bar. Select the **x** on a chip to clear that
filter, or **Clear all** to clear them all. The **Filters** button shows how many filters are
on. If you select it after you scroll, the list jumps back to the filters.

The spend button shows the total for the first spend period. Select it to see all the
[spend totals](../views/costs.md). On a computer, the totals are on 1 line above the list.

On a browser without `IntersectionObserver`, the bar works but does not show that it is
pinned.

![On a phone, the task list bar with Search, Filters and the spend button, and the list under it](../../images/81c-panel-mobile-task-bar.png)

![On a phone, 2 filters on, each with a chip under the bar, and Clear all](../../images/81e-panel-mobile-task-bar-chips.png)

![On a desktop, the task list bar pinned to the top after a scroll, with Filters and the Overdue chip](../../images/81b-panel-task-bar-pinned.png)

### Task list layouts

The **Layout** menu on the **Tasks** tab has 3 choices:

- **Rows** is the default list.
- **Tiles** shows each task as a card with its name and status.
- **Board** shows a column for each group in **Group by**.

Tap a tile or a board card to see the status and schedule, with **Done**, **Snooze**,
**Skip**, **Due today**, and **Open task** below them. Press and hold to open the task page.
The layout is saved for your user, so it is the same on every device.

![The Tasks tab in the Tiles layout, with each task as a card that shows the name and the status](../../images/71-panel-task-tiles.png)

![The Tasks tab in the Board layout, with one column for each group and a card for each task](../../images/71b-panel-task-board.png)

The task and appliance lists are compact, so more rows fit. On a phone, each task row keeps
its **Done** button.

A task page has the tabs **Schedule**, [**Steps**](../tasks/task-steps.md), **Notes**, and
**History**, and it opens on **Schedule**. Each tab has its own address, such as `/home-keeper/tasks/<id>/notes`.

![A task's page open on its Schedule tab, showing the recurrence and next due date](../../images/7-panel-task-detail.png)

![A task's page open on its History tab, listing past completions](../../images/7c-panel-task-history-tab.png)

On the **Appliances** tab, select an appliance to open it. It has the tabs **Parts**,
**Tasks**, **Documents**, **Details**, **Related**, and **History**, each with its own
address, such as `/home-keeper/appliances/<id>/documents`. Select **Edit** to change the
appliance.

The **Search** box on this tab also matches the model and serial number.

![The Appliances tab with the word water typed in the Search box and the list narrowed to the appliances that match](../../images/57b-panel-appliance-search.png)

![An appliance detail beside the appliance list, showing its Parts sub-tab](../../images/8-panel-appliance-detail.png)

#### Duplicate a task

To make a task like one that you have, select **Duplicate** on its page. A form opens with
the same values. Change what you need and select **Create**. The task is saved when you
select **Create**.

The copy starts without:

- the completion history
- the checks of its [steps](../tasks/task-steps.md)
- the starting reading of a meter task
- the NFC tag and the require-scan setting
- the required completion fields
- the chips and source that an integration added

Some tasks cannot be duplicated, because something else manages them. These are wear item
tasks, problem sensor tasks, triggered tasks, and tasks of integrations. For these,
**Duplicate** is disabled and tells you who manages the task.

![A task's page with Duplicate beside Edit, and the create form open in the drawer prefilled with a copy](../../images/56-panel-task-duplicate-drawer.png)
