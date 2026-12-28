# One-off (do-once) tasks

You can add a task for something that you do 1 time, such as renewing a passport.

On the task form, select **Just once** and pick a due date, which is today unless you change
it.

Until you complete it, a one-off task works like any other task. It shows on the to-do list
and the calendar, and it has overdue and next-due sensors. When you complete it, you can add
a note, a cost, who did it, and a photo.

A completed one-off task moves to the **Completed** section of the panel, with its completion
record. If you undo the completion, the task gets its due date back.

![Creating a one-off task (no cadence, just a due date)](../../images/20-panel-create-one-off.png)

![Completed one-off tasks collect in their own collapsed section](../../images/19-panel-completed-section.png)

To delete completed one-off tasks automatically, set **One-off retention (days)** in the
**Settings** tab or with `home_keeper.set_options`. Each one is then deleted that many days
after you completed it. The default, `0`, keeps them forever, and the largest value is
`3650` (10 years). If you lower the value, Home Keeper applies it within about 5 minutes.
