# Sensor-based tasks (usage meters, thresholds & states)

You can let a Home Assistant entity decide when a task is due. This is useful for work that
is due after an amount of use, such as an oil change every 15000 km. It also suits a
reading that crosses a limit, such as airflow below 60%, or a binary sensor that reports a
condition, such as an empty water tank. Home Keeper watches the entity for you, without an
automation.

On the task form, select **Based on a sensor**, pick the sensor, and pick one of these
modes:

- **Usage or meter**: the task is due after the meter has gone up by a target amount.
  This suits odometers, runtime hours, and cycle counters.
- **Threshold**: the task is due when a reading crosses a value.
- **State**: the task is due when the entity changes to a state that you pick, or leaves it.
- **Availability**: the task is due when the entity becomes unavailable or unknown.

#### Usage or meter

You set a target, and Home Keeper saves the sensor reading when you create the task. The
task is due when the meter has gone up by the target from that reading. When you complete
the task, the count starts again from the current reading. If the reading drops because the
meter was reset, the count also starts again.

> **Starting reading.** If the equipment was serviced before you added the task, set
> **Starting reading** to the reading at that service. For example, your odometer reads
> 48000 and you last changed the oil at 45000. With a starting reading of 45000 and a
> target of 10000, the task is due at 55000. Leave the field empty to count from the
> current reading.
>
> If the task also has a schedule, **Last completed** sets the date that the schedule
> counts from. See [below](#hours-or-months-whichever-comes-first).

#### Threshold, state, and availability

For a **threshold**, pick a comparison (`≥ ≤ > < = ≠`) and a value. To read an attribute
in place of the state, such as `current_temperature` of a climate entity, enter the
attribute.

For a **state**, pick the state that makes the task due. A `binary_sensor` offers **On** and
**Off**, and for other entities you type the state, such as `docked` for `vacuum.rosie`.
If you know only the normal state, [use **Is not**](#when-you-know-only-the-normal-state).

With **availability**, an attribute that is missing also counts as unavailable. These tasks
complete themselves when the entity comes back, unless you turn that off.

All 3 modes can have a **hold**, which is a number of seconds that the condition must last
before the task is due. If the sensor of a threshold or state task becomes unavailable
during a hold, the hold is cancelled, and a new hold starts from zero when the sensor
reports the condition again. A reload of Home Keeper keeps a hold that has started. If you
complete or skip the task during a hold, the hold ends, and the condition must go away and
then return to start a new one.

A due task stays due until you complete it, even if the reading goes back to normal for a
while, unless the task clears itself. After you complete it, the task is due again when
the condition has gone away and then returns.

If you change the condition of a task, Home Keeper checks the entity against the new condition right
away. A due task that does not meet the new condition is no longer due, and nothing goes in its
history. If the entity has no reading, the task stays due and waits for the next reading. A task
that does not clear itself can have a reading that went back to normal before your change. That task
stays due until you complete it. A usage meter does not have this exception. A task that you
triggered yourself stays due. If you rename the entity ID of the sensor, the task follows it.

> **Remove a wrong entry.** In versions before 0.40.0b18, a new limit could complete a due task.
> To correct this, open the task and delete that completion in its history. If the task uses a
> part, the part gets its stock back.

#### What you see

A task that is due is on the to-do list, turns on the overdue sensor of its device, and
fires the `home_keeper_task_overdue` event. Sensor tasks are left off the calendar.

Before a usage task is due, the task list shows how much use is left, such as "in 7000
miles". You can already complete it, for example if you did the work early, and the count
then starts again. The other modes show as **Monitored** and get a **Done** button when
they are due.

To create a sensor task from an automation, give `home_keeper.add_task` a `sensor` mapping.

#### Hours or months, whichever comes first

A usage task can also have a time limit, such as these:

- 300 print hours or 6 months
- 8000 km or 12 months
- 500 run hours or 3 months

Turn on **Also come due on a schedule**, set the time under **Or every**, and pick one of
these under **Combine with**:

- **Whichever comes first** (the default): the task is due when the meter reaches the
  target or when the time is up.
- **Both must be met**: the task is due only when both have happened. An example is a
  generator that you service after 100 engine hours, but at most once a month.

The form shows the rule under **When due** as you fill in the fields.

![The task form with a metered rule and a time backstop, summarized as "Every 100 of use, or every 6 months" above the Create button](../../images/30b-panel-sensor-backstop.png)

The time counts from the last completion, or from the day you created the task if you have
never completed it. Completing the task restarts both the meter and the time. The time keeps
counting while the sensor is unavailable.

**Progress.** The task page shows how much use is left, such as "180 h to go". The unit
comes from the sensor, and you can change it. If the task is attached to a device, its next
due sensor also has these attributes: `usage_consumed`, `usage_remaining`, `usage_percent`,
`usage_target`, `usage_unit`, `usage_baseline`, `backstop_due`, and
`last_completion_reading`. After 2 completions with a reading, it also has
`usage_last_interval`, `usage_avg_interval`, `usage_min_interval`, and
`usage_max_interval`, which describe the use between completions.

**History.** Each completion saves the sensor reading along with the note, cost, and photo.
The history shows each reading and the use since the completion before it, such as
"+15,400 km". You can edit a reading. The meter counts from the reading of the latest
completion, so if you change that one, the due point moves with it.

Above the history, you see the last, average, shortest, and longest interval. With only 1
interval, you see just that one. If the meter was reset between 2 completions, that
interval is left out.

The completion dialog fills in the reading from the sensor. To record work that you did
earlier, set **Completed at** and type the reading from that date.

**Start the count again without a completion.** Use the `home_keeper.set_task_meter`
service, for example for work done before the task existed or after you replace a meter.
Leave out `baseline` to count from the current reading.

![Creating a usage/meter sensor task: pick the sensor and a target; no clock cadence](../../images/30-panel-create-sensor-task.png)

![The same form in threshold mode, with a comparison, a value, and an optional hold](../../images/31-panel-create-sensor-threshold.png)

#### When a device just tells you

Some devices report that they need attention, so there is nothing to measure. Examples are
a robot vacuum with an empty water tank, a battery sensor that reports
`battery_almost_empty`, a leak detector, or a filter replacement flag. For these, use
**State** mode and pick the entity and the state. The **State** box lists the known states of the
entity, and it accepts other text. If you type "Ready" and `ready` is in the list, the box changes
your text to `ready`. A state that is not in the list must be typed exactly, with its upper and
lower case letters.

The task is due when the entity changes to that state, and stays due while it remains
there. After you complete it, the task is due again once the entity goes back to normal and
then reaches the state again. If the sensor is already in that state when Home Assistant
or the sensor's integration starts, the task stays as it is.

To ignore short changes, add a hold, such as for a door that must stay open for 10 minutes.

**Automatic clearing.** If you turn on **Clear when back to normal**, Home Keeper
completes the task when the sensor returns to normal and records the completion. If the
task is [linked to a consumable](#link-a-task-to-a-consumable-auto-reorder), this also
takes the part out of stock, in the amount that you set on the task or else in the **Used
per completion** amount of the part. The option is off by default.

> **Difference from [problem sensor sync](./triggered-tasks.md#sync-problem-binary-sensors-as-tasks).**
> The sync makes a task for every `problem` sensor, and only the sensor can clear it.
> State mode makes 1 task for any entity, and you complete it yourself unless automatic
> clearing is on.

![Creating a state-mode sensor task bound to a binary sensor, with On selected and the rule summarized above the Create button](../../images/43-panel-create-sensor-state.png)

#### When you know only the normal state

A printer can be *ready* today, and you do not know the names of its other states. Set
**Comparison** to **Is not**. Home Keeper fills in the state that the entity has now, and the
task is due when the entity has any other state. The text above the **Create** button
says the rule in words, such as "When it is not ready".

![The task form of a printer task with Comparison set to Is not, and the state ready filled in](../../images/43b-panel-sensor-state-not.png)

- `unavailable`, `unknown` and a missing entity are no state. They never make the task due,
  and they stop a hold.
- After you complete the task, it is due again when the entity goes back to *ready* and then
  leaves it.
- With **Clear when back to normal**, the task completes itself when the entity is *ready*
  again.
- The rule can also read an attribute. The comparison uses text, such as `True` for a switch
  that is on. Type a number yourself, such as `21.0`, because the form cannot fill it in.

#### Link a task to a consumable (auto-reorder)

If a task uses a part that you keep in stock, such as a water filter, link the task to the
part. Completing the task then takes the part out of
[stock](../appliances/appliances.md#parts--wear-items), 1 at a time unless the part has
[its own amount](../appliances/appliances.md#stock-you-measure-rather-than-count). When the
stock reaches the reorder-at number, Home Keeper fires a `home_keeper_part_low_stock`
event.

You can also link a sensor task. For example, the filter
life sensor makes the task due, and completing it uses 1 filter. Linked tasks are separate
from the tasks that Home Keeper creates for wear items.

To link a part, pick it under **Linked consumables** on the task form. The list shows the
parts of the appliance that you chose in **Attach to device**, and the field appears when
there is a part to pick. The task page shows each linked part and its stock.

The `home_keeper.set_task_consumable` service sets the same links, and `parts: []` removes
them.

![The task form's Linked consumable picker: link a task to a stocked consumable](../../images/34-panel-create-linked-consumable.png)

![A task detail showing its linked consumable and current spare stock](../../images/33-panel-linked-consumable-detail.png)

##### Several consumables on 1 task

A task can use more than 1 part. Each part comes out of its own stock and has its own
low-stock event. If you delete a completion, the stock of each part is added back.

For example, you replace a sediment filter and a carbon filter in 1 job:

1. Add both filters as consumable parts of the water filter appliance.
2. Attach the task to the device of the appliance.
3. Select both filters in **Linked consumables**.
4. If 1 completion uses 2 filters of a type, type the amount in **takes per completion**.

If you leave the amount empty, the task uses the **Used per completion** amount of the part,
or 1 if the part has none.

![The task form with 2 filters in Linked consumables and an amount for each filter](../../images/34b-panel-multi-consumable-form.png)

![The task form with 2 linked filters on a phone](../../images/34c-panel-mobile-multi-consumable-form.png)

The task page shows 1 chip for each part. In the task list, the task has 1 short chip, such
as **2 parts · Low stock**, which you can select to open the task.

![A task page with 1 stock chip for each linked filter](../../images/34d-panel-multi-consumable-detail.png)

![The task list with a 2 parts chip on the water filter task](../../images/34e-panel-multi-consumable-list.png)

![The task page with 2 linked filters on a phone](../../images/34f-panel-mobile-multi-consumable-detail.png)

![The task list with a 2 parts chip on a phone](../../images/34g-panel-mobile-multi-consumable-list.png)

The list shortens a long part name so that you can always see how much is left. Point to the
chip to see the full name.

![A task row with a cut part name and the count of the salt that is left](../../images/34h-panel-multi-consumable-long-name.png)

![The same task row on a phone](../../images/34i-panel-mobile-multi-consumable-long-name.png)

**Linked consumables** shows every part that the task uses, including parts of another
appliance and parts on a task with no device. Such a part shows as **Part · Appliance**.

![The task form of a task with no device, with its linked part and its amount field](../../images/34l-panel-multi-consumable-no-device.png)

![The same task form on a phone](../../images/34m-panel-mobile-multi-consumable-no-device.png)

When you remove a part from an appliance, the confirmation names the tasks that use it.
When you save, the links are removed.

![The Remove part confirmation, which names the task that takes the part](../../images/34j-panel-multi-consumable-remove-part.png)

![The Remove part confirmation on a phone](../../images/34k-panel-mobile-multi-consumable-remove-part.png)

In an automation, use the `parts` field of `home_keeper.set_task_consumable`:

```yaml
action: home_keeper.set_task_consumable
data:
  task_id: Replace water filters
  parts:
    - asset_id: Water filter system
      part_id: Sediment filter
    - asset_id: Water filter system
      part_id: Carbon filter
      quantity: 2
```

The list replaces all the links of the task, and an empty `parts` list removes them.
