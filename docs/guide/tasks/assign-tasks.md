# Assigned tasks

Home Keeper supports a person on each task. With a rotation, the task moves to the next
person after each completion. Each person is a Home Assistant `person` entity, the same as
in the completion history.

Notifications do not use the person yet. A notification goes to the same devices as
before, whoever has the task.

<img src="../../images/assign-panel-list.png" alt="A row of the task list with the name Ana before the schedule of the task" width="820">

## Assign a task

1. Open the task and select **Edit**.
2. In the **Person** section, set **Assigned to**.
3. Select **Save**.

Any user who can edit a task can change its person. The task list, the task page and the
dashboard card show the name.

## Take turns

Set **Rotation** to move the task to another person after each completion. Then add the
persons in **People who take turns**. Drag a person to change the order.

<img src="../../images/assign-panel-form.png" alt="The Person section of the task form with Ana as the assigned person and Ana, Ben and Cy in the list of people who take turns" width="820">

| Rotation | The next person |
| --- | --- |
| **No rotation** | The task stays with the same person. |
| **Take turns** | The next person in the list. After the last person, the first person is next. |
| **Fewest completions** | The person who did the task the fewest times. If 2 persons have the same number, the list order decides. |

- Only a completion moves the task. After a skip or a snooze, the task stays with the same
  person.
- If another person does the task, **Take turns** still continues after the assigned person.
  If Cy does the task for Ana, Ben is next.
- If you undo the most recent completion, the person before it has the task again. A person
  that you selected after the completion stays.
- A one-off task has a person but no rotation.

## How completions are counted

**Fewest completions** counts the completions of this task only.

- The count starts when you make the list. It starts again for all persons when you add one,
  because a new person with a count of 0 otherwise gets the task each time.
- A completion counts for the person in **Who did it**. If this field is empty, it counts
  for the person who had the task.
- A correction of **Who did it** in the history changes the count for the next completion.
  It does not change the person who has the task now.
- Home Keeper stores the last 500 completions of a task and counts only these.

## Who did it

Home Keeper records the person of the user who completes the task. The dialog with the
completion details shows that person, and you can change or clear the field. You can also
edit the entry later in the history.

<img src="../../images/assign-panel-dialog.png" alt="The dialog that logs a completion, with the person of the signed-in user in the Who did it field" width="820">

The field stays empty in these cases:

- An automation completes the task.
- A sensor or a to-do list sync completes the task.
- The user has no person in Home Assistant. Connect them in **Settings → People**.

If 2 persons share 1 user account, Home Keeper records the person of that account.

## Removed and renamed persons

If you delete a person in Home Assistant, that person leaves the task at the next
completion. The task then moves to the next person in the list. A person that you disable
stays in the list.

If you change the entity ID of a person, Home Keeper updates the tasks and their history.

## Automations

`home_keeper.add_task` and `home_keeper.update_task` set the person and the rotation:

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

Send an empty value to clear `assignee` or `rotation`. The `assignee` attribute of the
**Next due** sensor and the `assignee` key of each task event name the person who has the
task. The `home_keeper_task_completed` event also has `previous_assignee`, the person who
had the task before the completion.
