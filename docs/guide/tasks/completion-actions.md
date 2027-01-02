# Completion actions

Home Keeper can use 1 entity of your home after you complete a task. For example, it can
press the filter reset button of an air purifier, or turn off the helper that made the task
due.

## Choose the entity

1. Open the task and select **Edit**.
2. In the **Completion** section, pick an entity in **Reset or run when
   done**.
3. Select **Save**.

| Entity | What happens after Done |
| --- | --- |
| Button (`button`, `input_button`) | Home Keeper presses it |
| Toggle helper (`input_boolean`) | Home Keeper turns it off |
| Counter helper (`counter`) | Home Keeper resets it |
| Script (`script`) | Home Keeper runs it |

If the task watches a toggle helper or a counter, the form shows a button for that helper.
Select it to fill in the field.

<img src="../../images/completion-action-form.png" alt="The Completion section of the task form with a toggle helper in the field Reset or run when done, and a line that says what happens 10 seconds after Done" width="820">

Only an admin can set or change this field. Each user who completes the task starts the
action.

## What happens after Done

The action starts 10 seconds after **Done**. If you select **Undo** in that time, it does not
start. A later undo does not reverse it.

It starts for each new completion: from the panel, the card, the to-do list, a notification,
a tag scan or a service. These do not start it:

- A skip, a snooze or **Due today**.
- A completion with an earlier date than the last one.
- A sensor that clears the task by itself.
- A completion that the action of another task caused ([loops](#loops)).

If you complete the task again in the 10 seconds, the action runs 1 time.

The task page shows the choice as **When done**. The **History** tab shows the result of each
action.

<img src="../../images/completion-action-task.png" alt="A task page with the row When done, which names the helper that Home Keeper turns off" width="820">

<img src="../../images/completion-action-history.png" alt="The history of a task with a completion, and a line that says that Home Keeper turned off the helper" width="820">

## Do more than 1 thing

Use a script. It can have as many steps as you need, also with waits. The link **Create a
script for more than 1 action** in the form opens the script editor of Home Assistant.

Home Keeper gives these variables to the script:

| Variable | Value |
| --- | --- |
| `task_id` | The id of the task |
| `task_name` | The name of the task |
| `completed_at` | The date and time of the completion |

A script with a long wait shows **In progress** until it ends. If Home Assistant restarts in
that time, Home Keeper does not run the script again, and the history shows that the result is
not known. An action that waits for its 10 seconds still starts after a restart, if Home
Assistant is ready in 5 minutes.

For a script, **Ran** means that Home Assistant reported no error. Home Keeper cannot know if
a step had the result that you want. To report a failure from a script, use the step **Stop
script** and turn on its error switch. The task page then shows the text of that step:

```yaml
- stop: The pump did not answer
  error: true
```

A condition that is not true also ends a script, but it is not a failure. If you set
`stored_traces: 0` for the script, Home Assistant does not tell Home Keeper that a step
stopped it.

## Loops

Home Keeper stops the usual loops between tasks. An action starts no second action if its
script completes a task, if the script ticks the line of a task on a synced list with
`todo.update_item`, or if an automation that answers the action completes a task.

Home Keeper cannot see a tick by `shopping_list.complete_item`, or a longer chain. For example,
the action turns off a helper, which makes automation 1 press a button. Automation 2 answers
that button and completes the same task, so the action starts again. Make sure that your
automations end, because Home Assistant does not stop such a loop.

## When an action fails

The completion stays, and the task moves to its next due date. The task page shows what
failed, and you can do that step yourself. The message goes away after the next action that
works, or when you choose another entity. For a toggle
helper, it also goes away when you turn the helper off.

<img src="../../images/completion-action-failed.png" alt="A task page with a red message that the script failed, because Home Assistant does not have one of its actions" width="820">

Home Keeper also makes a notice in **Settings > System > Repairs** if the action cannot work:

- The entity is gone.
- Home Assistant cannot load the script.
- The script has an action that Home Assistant does not have. This can occur after you remove
  an integration, or after an update of Home Assistant.
- The entity itself uses such an action, for example a template button.

For an entity or a script that is gone, the notice comes before the next **Done**, usually in
1 minute. Each notice names the task and has a link to it. It goes away when the problem is
repaired.

<img src="../../images/completion-action-repair.png" alt="The repair notice for a script with an unknown action, with links to the task and to the script editor" width="820">

## Use it in automations

The `completion_action` field of `home_keeper.add_task` and `home_keeper.update_task` sets the
entity. Use `null` to remove it:

```yaml
action: home_keeper.update_task
data:
  task_id: 1f0c6a52-3b1d-4a86-9a0e-6b9c8d1f2e34
  completion_action:
    entity_id: button.air_purifier_reset_filter
```

Home Keeper fires `home_keeper_task_action_finished` when an action ends. Its `result` is
`done` or `failed`. In the automation editor, the trigger is **Action after Done ended**.
See [Events](../automation/events.md).

The form does not show this field for a [triggered task](triggered-tasks.md), so use the
service there.
