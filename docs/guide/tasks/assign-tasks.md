# Assigned tasks

Tasks can be assigned to the people in your home. A **rotation** is a list of people who take
turns with a task. When one of them does the task, it is assigned to the next one.

The people come from Home Assistant, under **Settings → People**.

<img src="../../images/assign-panel-list.png" alt="A row of the task list with the name Ana before the schedule of the task" width="820">

## Assign a task

1. Open the task and select **Edit**.
2. In the **Person** section, set **Assigned to**.
3. Select **Save**.

<!-- vale ai-tells.VerbTricolon = NO -->

Any user who can edit a task can change the assigned person. The task list, task page, and
dashboard card all show the assigned user.

<!-- vale ai-tells.VerbTricolon = YES -->

## Take turns

1. Open the task and select **Edit**.
2. In the **Person** section, set **Rotation** to **Take turns** or **Fewest completions**.
3. In **People in rotation**, add the people. Drag a name to change the order.
4. Select **Save**.

<img src="../../images/assign-panel-form.png" alt="The Person section of the task form with Ana as the assigned person and Ana, Ben, and Cy in the People in rotation field" width="820">

### Take turns in order

With **Take turns**, Home Keeper follows the order of the list. If the list is Ana, Ben, and
Cy, Ben gets the task after Ana, and Cy gets it after Ben. Then it is Ana's turn again.

When someone else does the task, the rotation continues from the assigned person. If Cy takes
out the bins on Ana's turn, Ben is next.

### Fewest completions

Home Keeper gives the task to the person who has done it the fewest times. If two people
have done it the same number of times, it goes to whichever of them comes next in the list.

The number of times that a person has done the task is their completion count. When Cy takes
out the bins on Ana's turn, Cy's count goes up. When an automation marks the task as done, the
assigned person's count goes up.

When a new person is added to the rotation, all completion counts are reset. Otherwise, the
new person would get the task every time until they caught up.

### Skip, snooze and undo

If a task is skipped, the assigned person does not rotate. If Ana skips the bins this week,
Ana still has them next week. If a task is snoozed, it also stays with Ana.

When **Done** is undone, the task goes back to the person who had it before. If another person
was assigned by hand since then, the task stays with that person.

## Who did it

When a user selects **Done**, Home Keeper records the name of that user. If the task asks for
details, the name is already in **Who did it**. Pick another name there if someone else did
the task.

If two people share a Home Assistant account, check the name in **Who did it**.

To correct a name later, open the **History** tab of the task and edit the entry.

If your name is missing, link your user to a person in **Settings → People**.

<img src="../../images/assign-panel-dialog.png" alt="The dialog that logs a completed task, with the name of the signed-in user in the Who did it field" width="820">

## People who leave

When a person is deleted in Home Assistant, they leave the rotation the next time that the task
is done. The next person in the list then gets it.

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

To remove the assigned person or the rotation, send an empty value.

To read the assigned person of a task, use the `assignee` attribute of its **Next due** sensor.
Each task event has `assignee` too. When a task is done, the `home_keeper_task_completed` event
also has `previous_assignee`, the person who had the task until then.
