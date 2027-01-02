# Task steps

A task can have a checklist of steps, in the order that you set. Use it for work with many
parts, such as the 20 steps of a winter prep. You check off each step while you work.

![The Steps tab of a task page, with the count of steps done, a progress bar and a box for each step](../../images/task-steps.png)

## Add steps

1. Open the task and select the **Steps** tab.
2. Select **Add steps**. If the task has steps, select **Edit steps**.
3. Type a step in the **Add a step** box and press Enter. To add many steps at once, paste
   a list. Each line becomes 1 step. If each line starts with the same bullet, such as `-` or
   `•`, Home Keeper removes the bullet. It also removes list numbers (1., 2., 3.) and a
   checkbox such as `[ ]` after a bullet.
4. Change the text of a step in its box, and use the arrows to move it up or down.
5. To make a [group of steps](#make-groups-of-steps), indent the steps that go below
   another step.
6. Select **Save**.

To remove a step, select its red remove button, then **Save**. If the step was stored,
Home Keeper asks you to confirm. A task can have up to 100 steps, each with up to 255
characters.

![The step editor, with the Add a step box and a row for each step with move and remove buttons](../../images/task-steps-edit.png)

### Make groups of steps

Indent a step to make it a sub-step of the step above it. For example, put "Turn off the
power" below "Drain the tank". A sub-step is an indented step, and there is 1 level.

- **Button**: select the indent button of the step. Select it again to remove the indent.
- **Keyboard**: put the cursor at the start of the text and press Tab. Shift+Tab removes
  the indent.
- **Paste**: the lines of a nested list keep their indent. Deeper levels become the same
  1 level.

When you move a step that has indented steps below it, they move with it. When you remove
it, they stay and lose their indent. An indented step moves 1 line at a time, so it can go
into another group.

A step with sub-steps sums them up:

- Its box is checked when all its sub-steps are checked. It shows a dash when only some are.
- Select the box to check all its sub-steps. If all are checked, this clears them.
- Each count includes only the steps with no sub-steps. A step with 3 sub-steps, 2 of them
  checked, shows 2 of 3.

When a step loses its last sub-step, it is a normal step again and keeps the check that it
showed. A checked step that gets its first sub-step takes its check from that sub-step.

If you [duplicate a task](../start/panel.md#duplicate-a-task), the copy has the same steps,
with all boxes clear.

## Check off steps

Select a box or its text on the **Steps** tab. Home Keeper saves each check at once, so 2
people can work on 1 task together. Any user can check off steps and edit
the list. For some tasks of an integration, the integration sets the list, and you check
off the steps.

The count of steps done shows on the task page, in the task list, on the
[dashboard card](../views/dashboard-card.md) and in the history of each **Done** and **Skip**.

## Complete the task

When you check the last step, the task stays open until you select **Done**. If steps are
open, **Done** in the panel and on the card asks you first. Select **Complete task** to
continue.

![The question before a task with open steps is completed, with the Cancel and Complete task buttons](../../images/task-steps-done.png)

These complete the task at once:

- the to-do list and a tag scan
- the button on the device page and a notification button
- the `home_keeper.complete_task` service
- an [AI agent](../automation/ai-agents.md#complete-a-task), which then names the open steps

**Done** and **Skip** clear all boxes for the next time. The history entry keeps which steps
were checked. If you undo or delete the latest entry, those checks come back, and later
checks stay. A **Done** with an earlier date than the latest entry only adds to the history.

## Automations

The `home_keeper.check_step` service checks off a step, or clears its check with
`done: false`. In `step_id`, give the text of the step or its id. For a step with sub-steps,
the service sets all its sub-steps and fires 1 event. This automation checks off a step when
a valve closes:

```yaml
automation:
  - alias: "Outdoor tap closed"
    triggers:
      - trigger: state
        entity_id: valve.outdoor_tap
        to: closed
    actions:
      - action: home_keeper.check_step
        data:
          task_id: Winter prep
          step_id: Close the outdoor tap
          done: true
```

To create a task with steps, give `home_keeper.add_task` a `steps` list:

```yaml
action: home_keeper.add_task
data:
  name: Winter prep
  interval: 12
  unit: months
  steps:
    - text: Close the outdoor tap
    - text: Drain the hose
      indent: 1
```

`indent: 1` puts a step below the step above it. If you leave it out, a new step has no
indent.

In `home_keeper.update_task`, `steps` replaces the list. Send the `id` of each step that you
keep, and its check and its indent stay. To change the indent, send `indent: 1` or
`indent: 0`. A step with no `id` is new.

A change to 1 check fires `home_keeper_task_step_checked`. To automate on it, use the
**Task step checked** [trigger](../automation/events.md#triggers). An
[export](../automation/import-export.md) keeps the steps, their checks and their indents.
