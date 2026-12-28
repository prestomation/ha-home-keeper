# Assigned tasks

You can assign a task to a person in your home. You can also make a list of people who
take turns. When one of them does the task, Home Keeper assigns it to the next one.

The people come from Home Assistant, under **Settings → People**.

Notifications do not use the assigned person yet. They go to the same phones as before.

<img src="../../images/assign-panel-list.png" alt="A row of the task list with the name Ana before the schedule of the task" width="820">

## Assign a task

1. Open the task and select **Edit**.
2. In the **Person** section, set **Assigned to**.
3. Select **Save**.

The task list, the task page and the dashboard card show the name. Any user who can edit
the task can change the person.

## Take turns

1. Open the task and select **Edit**.
2. In the **Person** section, set **Rotation** to **Take turns** or **Fewest completions**.
3. In **People who take turns**, add the people. Drag a name to change the order.
4. Select **Save**.

<img src="../../images/assign-panel-form.png" alt="The Person section of the task form with Ana as the assigned person and Ana, Ben and Cy in the list of people who take turns" width="820">

A task that you do only once has an assigned person, but it has no turns.

### Take turns in order

With **Take turns**, Home Keeper follows the order of the list. If the list is Ana, Ben and
Cy, Ben gets the task after Ana, and Cy gets it after Ben. Then it is Ana's turn again.

If someone else does the task, the order stays the same. If Cy takes out the bins on Ana's
turn, Ben is still next.

### Fewest completions

Home Keeper gives the task to the person who has done it the fewest times. If two people
have done it the same number of times, it goes to whichever of them comes next in the list.

<!-- vale ai-tells.VerbTricolon = NO -->
If you add someone to the list, everyone starts again from zero. Otherwise, the new person
would get the task every time until they caught up.
<!-- vale ai-tells.VerbTricolon = YES -->

Home Keeper looks at who really did the task. If Cy takes out the bins on Ana's turn, it
counts for Cy. When the history shows no name, it counts for Ana.

### Skip, snooze and undo

If a task is skipped, the assigned person does not rotate. If Ana skips the bins this week,
Ana still has them next week. A snoozed task also stays with Ana.

Select **Undo** after **Done** to give the task back to the person who had it before. If you
have chosen another person since then, the task stays with that person.

## Who did it

Home Keeper records your name when you select **Done**. If the task asks for details, your
name is already in **Who did it**. Pick another name there if someone else did the task.

To correct a name later, open the **History** tab of the task and edit the entry.

<img src="../../images/assign-panel-dialog.png" alt="The dialog that logs a completed task, with the name of the signed-in user in the Who did it field" width="820">

Home Keeper records no name in these cases:

- An automation or a sensor marked the task as done.
- Someone checked the task off on another to-do list that Home Keeper syncs with.
- Your Home Assistant user is not linked to a person. To link it, go to
  **Settings → People**.

If two people use the same Home Assistant account, Home Keeper always records the person who
is linked to that account.

## People who leave

If you delete a person in Home Assistant, they leave the list the next time someone does the
task. The next person on the list then gets it.

## Automations

Use `home_keeper.add_task` or `home_keeper.update_task` to assign a task from an automation:

```yaml
action: home_keeper.update_task
data:
  task_id: Take out the bins
  assignee: person.ana
  rotation:
    mode: round_robin # or fewest
    members:
      - person.ana
      - person.ben
```

To remove the person or the list, send an empty value.

To read who has a task, use the `assignee` attribute of its **Next due** sensor. Each task
event has `assignee` too. When a task is done, the `home_keeper_task_completed` event also
has `previous_assignee`, the person who had the task until then.
