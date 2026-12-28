# Assigned tasks

You can assign a task to a person in your home, or let several people take turns with it.

A **rotation** is the list of people who take turns. Each time the task is done, Home Keeper
picks who has it next.

The people come from Home Assistant, under **Settings → People**.

<img src="../../images/assign-panel-list.png" alt="A row of the task list with the name Ana before the schedule of the task" width="820">

## Assign a task

1. Open the task and select **Edit**.
2. In the **Person** section, set **Assigned to**.
3. Select **Save**.

Any user who can edit a task can change the assigned person.

The task list, task page, and dashboard card all show the assigned user.

You can assign the task of a [wear item](../appliances/appliances.md#parts--wear-items) in the
same way.

## Take turns

1. Open the task and select **Edit**.
2. In the **Person** section, set **Rotation** to **Take turns** or **Fewest completions**.
3. In **People in rotation**, which appears when a rotation is set, add the people. Drag a name
   to change the order.
4. Select **Save**.

A task with a rotation always has an assigned person. If **Assigned to** is empty, the task
starts with the first person in the list.

<img src="../../images/assign-panel-form.png" alt="The Person section of the task form with Ana as the assigned person and Ana, Ben, and Cy in the rotation" width="820">

A rotation is for a task that repeats. If a task is done only once, it can still have an
assigned person.

A wear item that [counts uses](../appliances/appliances.md#count-uses-instead-of-months) makes 2
tasks. If your household shares a coffee maker, each use passes the use task to the next person
in its rotation, and the replacement task has its own assigned person.

### Take turns in order

With **Take turns**, the task follows the order of the list. If the list is Ana, Ben, and Cy,
Ben gets the task after Ana, and Cy gets it after Ben. Then it is Ana's turn again.

If someone else does the task, the order still continues after the assigned person. When Cy
takes out the bins on Ana's turn, Ben is still next.

### Fewest completions

With **Fewest completions**, Home Keeper gives the task to the person who has done it the
fewest times. If 2 people have done the task the same number of times, it goes to whichever of
them comes next in the list after the assigned person.

The number of times that a person has done a task is their **completion count**. Each task has
its own counts. A completion counts for the person in [Who did it](#who-did-it), so if Cy takes
out the bins on Ana's turn, Cy's count goes up. If a completion has no name, it counts for the
assigned person.

When a new person is added to the rotation, all completion counts are reset.

### Skip, snooze, and undo

If a task is skipped, the assigned person does not rotate. When Ana skips the bins this week,
Ana still has them next week. A snoozed task also stays with the assigned person.

If you add a completion that is older than the latest one, the assigned person does not rotate.

If the latest completion is undone, the task goes back to the person who had it before. If
another person was assigned by hand since then, the task stays with that person.

## Who did it

When you select **Done**, Home Keeper records the person that is linked to your Home Assistant
user. A notification button and a tag scan record the person of the phone's user.

If the task asks for details, **Who did it** already has your name. If someone else did the
task, pick their name there.

To correct a name later, open the **History** tab of the task and edit the entry. The assigned
person stays the same.

<img src="../../images/assign-panel-dialog.png" alt="The dialog that logs a completed task, with the name of the signed-in user in the Who did it field" width="820">

A completion has no name in these cases:

- A sensor completes the task, or an automation completes it without a `who` value.
- Someone completes the task on another to-do list that Home Keeper syncs with.
- You clear **Who did it** in the dialog.
- Your Home Assistant user is not linked to a person. To link it, go to
  **Settings → People**.

If 2 people share a Home Assistant account, Home Keeper records the person who is linked to
that account.

## Send each person their own tasks

Each person can get their own notifications. A [profile](../views/profiles.md) is a saved filter,
and a [notification](../views/notifications.md) sends the tasks of a profile to a phone. To send
Ana her tasks, first [assign a task](#assign-a-task) to Ana. Then do these steps:

1. In Home Keeper, open **Settings → Profiles** and select **Add profile**.
2. In **Assigned person**, add Ana.
3. Open **Settings → Notifications** and select **Add notification**.
4. Set **Profile** to the profile for Ana, and set **Send to** to Ana's phone.
5. Turn on **Send when overdue**.

To get the tasks that nobody has, make a profile with every person in **Exclude assigned person**.
The dashboard card and a synced to-do list can use the profile for Ana too, and a task leaves it
when it passes to Ben.

## Deleted and renamed people

If a person is deleted in Home Assistant, they are removed from a task the next time that it is
completed. A task with a rotation then moves to the next person. A task with no rotation no
longer has an assigned person.

If you change the entity ID of a person, Home Keeper updates your tasks and their history.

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

To remove the assigned person, send an empty `assignee`. To end a rotation, send an empty
`rotation`.

The `assignee` attribute of the **Next due** sensor of a task shows who has it. Each task event
also has `assignee`. The `home_keeper_task_completed` event has `previous_assignee` too, which
is the person who had the task until then.
