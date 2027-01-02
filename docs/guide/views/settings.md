# Settings

You can change the Home Keeper options on the **Settings** tab in the panel. Each change
is saved as soon as you make it.

You can also change the options under
**Settings → Devices & services → Home Keeper → Configure**, or with the
`home_keeper.set_options` service.

The `shopping_list_entity` and `shopping_line_style` fields of that service are deprecated.
Use the `sync` block of a profile in the `profiles` field.
If you send `profiles` without the profile Shopping, Home Keeper keeps that profile. To delete it,
send `shopping_list_entity: ""` in the same call.

The tab has these sections:

- **General**: choose how long completed one-off tasks are kept, and turn the
  [task entities on device pages](../tasks/device-entities.md) on or off. To save the
  number of days, press **Enter** or select something else.
- **Due time**: choose what time of day repeating tasks are due. See
  [Due time](#due-time).
- **Cost tracking**: choose the periods for [cost totals](./costs.md), and whether the
  panel shows them.
- **Profiles**: save filters that you can use again. See [Profiles](./profiles.md).
- **Notifications**: set up [notifications](./notifications.md).
- **Problem sensor sync**: turn problem sensors into tasks. You can exclude entities,
  devices, areas, and labels.
- **Snooze, skip and due today**: turn each of these actions on or off. See
  [Snooze, skip and due today](../tasks/snooze-and-skip.md).
- **Companions**: see the integrations that work with Home Keeper.
- **Import and export**: save your data to a file, or load it from one. You can also
  export the [appliance report](../automation/import-export.md#appliance-report) here.
  See [Import and export](../automation/import-export.md).

![The Home Keeper Settings tab, showing the General and problem-sensor sync cards](../../images/17-panel-settings.png)

#### Due time

A task that repeats after each completion is due 1 interval after you last completed it,
at the time of day of that completion. If you change a filter with a 3 month interval at
22:42, the next change is due 3 months later at 22:42.

If only the day matters to you, select **At a set time** and enter a time, such as 08:00.
The interval still counts from your last completion, and the task is due at the set time on
that date:

- A morning summary from an automation includes all tasks that are due that day, if it
  calls `home_keeper.notify` with the `overdue` status.
- Tasks become overdue at that time of day, and the overdue triggers and events fire
  within 5 minutes of it.
- A snooze also ends at that time. If you snooze a task for 1 hour at 22:00, it comes
  back at 08:00 the next day. A custom snooze asks only for a date.
- The task page shows only the date.

This setting affects only tasks that repeat after each completion. Fixed schedules keep
the time of their start date, and one-off tasks keep their own due time.

When you save a set time, the tasks that are not yet due move to that time on the same
day. A snooze that you made before stays as it is, so it does not end early. A task that
was due later today can become overdue right away. Tasks that are already due stay as they
are. This includes new tasks that have never been done and tasks that you moved with
**Due today**.

If you go back to **At the time of completion**, the tasks that are not yet due get the
time of their last completion or skip back at once, on the same day. A snoozed task keeps
its date and time. If a task is due later today, it can become overdue right away. Tasks
that are already due stay as they are.

You can also change this setting with a service:

```yaml
action: home_keeper.set_options
data:
  due_time_mode: set_time
  due_time: "08:00"
```

![The Due time settings card, with At a set time selected and the time 08:00](../../images/45f-panel-settings-duetime.png)

![The Due time settings section on a phone](../../images/45g-panel-mobile-settings-duetime.png)

#### Companions

A **companion** is an integration that works with Home Keeper, such as a pet care tracker
that creates recurring tasks. One kind of companion is a **glue integration**, a small
integration that connects another integration to Home Keeper.

The **Companions** section has 2 lists:

- **Connected** shows the companions that are set up, such as
  [Pawsistant](https://github.com/prestomation/pawsistant) and the
  [Battery Notes glue integration](https://github.com/prestomation/ha-home-keeper-battery-notes).
  Select **Configure** to open the page of a companion.
- **Suggested** shows integrations that you have, such as **Battery Notes**, for which you
  can add a glue integration. Select **Install** to add it, or **Dismiss** to hide the
  suggestion.

To suggest a companion or a [glue integration](../../GLUE_INTEGRATIONS.md) for this list,
[open a GitHub issue](https://github.com/prestomation/ha-home-keeper/issues/new?title=Companion%20suggestion:%20).

![The Companions section on the Settings tab: connected integrations with Configure buttons](../../images/21-panel-companions.png)

##### Panel tabs

A companion can add its own tab to the panel. For example, Home Keeper Library adds a tab
for your books. The tab appears between **Appliances** and **Settings**, and only admins
see it.

![The panel with a companion tab named Library open, between Appliances and Settings](../../images/79-panel-companion-tab.png)

The row of such a companion has a **Panel tab** chip. To hide the tab:

1. Open **Settings → Companions** in the panel.
2. Find the row of the companion.
3. Turn off its **Show** switch.

The companion keeps working and keeps its data. To show the tab again, turn the switch
on. In `home_keeper.set_options`, the hidden tabs are in the `hidden_panel_tabs` field.

![A companion row with the Connected and Panel tab chips and the Show Library tab switch](../../images/79b-panel-companion-tab-settings.png)

On a phone, the tab is in the bottom tab bar.

![The companion tab on a phone, with Library in the bottom tab bar](../../images/79c-panel-mobile-companion-tab.png)

A tab can show one of these messages instead of its content:

- A request to update Home Keeper, if the tab needs a newer version.
- An error with a **Retry** button, if the tab does not load.

##### Declarative companions (config-driven, no separate integration)

A **declarative companion** is a rule that you set up in the panel, and it creates tasks
for you. You choose which entities it watches and when a task is due.
For example, it can create a task for each device that has a firmware update.

Home Keeper makes 1 task for each entity that matches. A task has no due date until its
condition is true. Until then, it shows as **Monitored** and is not on the to-do list or
the calendar. When the condition becomes true, the task is due
immediately, and then overdue. How long it has been overdue shows how long the condition
has been true.

In a declarative companion, you set:

- **Which entities**: an integration, or a filter on the entity ID.
- **When a task is due**: usage, threshold, state, availability, or
  [template](#template-triggers).
- **What the task says**: its name, notes, and labels. The name and notes are
  [Jinja templates](#template-triggers), so they can include details such as the device
  name.

A task made this way has an **Edit companion** button on its page, which opens its
declarative companion.

Some declarative companions complete their tasks when the condition goes away, and all
the built-in presets do this. Home Keeper completes these tasks for you, so they have no
**Done** or **Mark done** button, and it returns an error if an automation tries to
complete or skip one.

A task for a device also adds entities to the page of that device. Their names are
the name of the declarative companion followed by **Next due**, **Overdue**, or **Mark
done**. Home Assistant sets the entity ID when it first creates an entity. To get a
shorter entity ID for an older one, rename it in Home Assistant.

**Add from preset** offers these 3 general presets, and the
[integration presets](#integration-presets):

- **Device Pulse** watches the ping status of your devices and needs the
  [Device Pulse integration](https://github.com/studiobts/home-assistant-device-pulse).
  When a device is offline for 1 hour, Home Keeper creates a task, and completes it when
  the device replies again.
- **Firmware update available** matches every `update.*` entity that is `on`, such as
  updates for UniFi, ESPHome, HACS, Reolink, and Bambu Lab devices.
- **Device stopped reporting** matches every `sensor.*_last_seen` sensor. It creates a
  task for a device that has not reported for 48 hours, such as a Zigbee or Z-Wave device
  that has dropped off your network.

If you added Device Pulse before version 0.28.0b14, its tasks never complete. Delete that
declarative companion and add the preset again.

If a preset matches entities in your home, the Tasks tab suggests it. See
[Presets for your home](../start/panel.md#presets-for-your-home).

A preset writes the task name and notes in your Home Assistant language, and updates them
if you change the language. If you write your own name or notes, Home Keeper keeps them.

For low batteries, use the
[Battery Notes glue integration](../../GLUE_INTEGRATIONS.md), which creates a task for
each battery with its type and the number of batteries. You can also make your
own declarative companion for a low battery `binary_sensor`.

The **Add companion** dialog shows which entities match before you save. If more than 50
match, the dialog warns you, and 500 is the most that a declarative companion can match.
For the service reference, see [INTEGRATING.md](../../INTEGRATING.md).

Under **Which entities?**, choose the integration and the entity domain. For more filters,
such as device class, entity ID, device, area, or label, select **More filters**. The area
of an entity is its own area, or the area of its device. When the filters are closed, the
row shows how many filters and exclusions are set.

To leave something out, add entities, devices, areas, or labels under **Exclusions**. You
can also select **Exclude** on a row of the preview. The entity then moves below the
matches, where **Include** adds it back. The preview shows up to 10 matches, so to exclude
any other entity, pick it under **Exclusions**.

![The declarative companion dialog with More filters open and one excluded entity in the Exclusions block](../../images/21j-panel-declarative-filters.png)

![The same dialog on a phone, with an Exclude button on each preview row](../../images/21k-panel-mobile-declarative-filters.png)

![The two-card preset picker modal (Device Pulse disabled because the upstream integration isn't installed)](../../images/21c-panel-declarative-preset-picker.png)

![The Add dialog seeded from the Firmware update available preset, with the preset box at the top and the live preview at the bottom](../../images/21d-panel-declarative-add-dialog.png)

![The page of a task a declarative companion made, with Edit and Edit companion buttons and no Done button while the task is monitored](../../images/21e-panel-declarative-task-detail.png)

![The same task page on a phone](../../images/21e-mobile-companion-task.png)

If you turn off a declarative companion, its tasks and their history are kept, and the
tasks stop until you turn it on again. If you delete it, its tasks are removed.

If you disable an entity, or its device or integration, Home Keeper stops the task for
that entity:

- If the task has history, Home Keeper keeps it. When you enable the entity again, the
  task starts again.
- If the task has no history, Home Keeper removes it. When you enable the entity again,
  Home Keeper creates a new task.

A task has history if it has a completion, a skip, a photo, or a note that you wrote.

Each declarative companion has a row under **Settings → Companions**, where you can edit
or delete it. The row shows:

- **Logo**: the logo of the watched integration. If Home Assistant has no logo for it,
  you see a generic logo or the icon of the preset.
- **Badge**: a small icon on the logo for what the companion looks for, such as low
  supplies or worn parts. Point to it to see its name.
- **Line under the name**: the integration, entity platform, limit, and number of tasks.
  The limit is shown if you kept the trigger of the preset.
- **Custom** chip: you made this companion yourself, without a preset.

![Declarative companion rows in Settings, Companions. Each row has the integration logo with a badge, the name and its chips, and a line with the integration, platform, limit and task count. Edit and Delete are at the right](../../images/21h-panel-declarative-row-actions.png)

![The same row on a phone, with Edit and Delete on a line under the name](../../images/21i-panel-mobile-declarative-row.png)

##### Entity keys and task names

Integrations give each of their entities an **entity key**, such as `filter_time_left`
for the filter sensor of a Roborock. If you rename the entity or change the Home Assistant
language, the key stays the same, so a match by key keeps working when a match by entity ID
can break. To match by key, use **Entity keys** under **More filters**.

When you pick an integration, Home Keeper lists the keys of its entities. Each key shows an example entity and how many entities have it. Select a
key to add it, and select it again to remove it. To enter a key that is not listed, select
**Add key**. Each device with the key gets its own task, and each row of the preview shows
the key of its entity.

You can give each key a task name, such as *Replace filter*, and use it in the task name
as `{{ task_name }}`. For example, `{{ task_name }}: {{ device_name }}` gives each part
its own task. A key with no task name uses the name of the entity. You can also use
`{{ translation_key }}`, which is the key itself.

![The declarative companion dialog with two entity keys, one of them with the task name Replace the battery](../../images/21u-panel-declarative-entity-keys.png)

![The entity keys on a phone, with each key above its task name](../../images/21u-panel-mobile-declarative-entity-keys.png)

##### What a preset does

When you add a preset, a box at the top of the dialog explains what it does and which
tasks it creates. For an integration preset, it also shows the limit. A time limit of 2
days or more is shown in days, and a limit on a reading, such as water pressure, is in
the unit of the sensor.

If you change a section, the box names it. The text in the box still describes the
original preset. To undo your changes, select **Reset to preset**. Your name, description,
and exclusions stay as they are.

Each row of the preview shows the current reading of the entity. If the preset creates a
task above a limit, a bar shows how close the reading is.

![The preset box at the top of the Add dialog, with what the Tuya Local preset does and its task](../../images/78-panel-preset-summary.png)

![The preset box after a change to the trigger, with the Changed chip and Reset to preset](../../images/78b-panel-preset-summary-changed.png)

![The preview row with the reading of the entity now](../../images/78a-panel-preset-reading.png)

![The preset box on a phone, after a change to the trigger](../../images/78c-panel-mobile-preset-summary.png)

![The preview row on a phone, with the reading of the entity now](../../images/78d-panel-mobile-preset-reading.png)

##### Integration presets

Many devices report how worn their parts are, such as the hours left on a robot vacuum
filter or the toner level of a printer. An **integration preset** turns these readings
into tasks for one integration. It finds the entities by their
[entity keys](#entity-keys-and-task-names) and names each task, such as *Replace the main
brush*.

The list of presets starts with the ones that match entities in your home, and shows how
many each one matches. A preset is in this group only if you have the parts it watches, so
the Tuya preset for vacuum parts appears there only if you have a Tuya device with a filter
or brush. The general presets come next. To see the rest, select **Show more presets**, or search for a brand or
a part. Each preset lists the tasks that it creates.

An integration can have up to 6 presets, one for each type of reading:

- **Parts and supplies running low**: a percentage falls below 10%.
- **Parts near the end of their life**: the time left on a part falls below a limit, in
  any unit from seconds to weeks. If a sensor has no unit, its task never becomes due.
- **Wear counters**: a counter that the device resets goes past a service limit.
- **Readings too low** and **readings too high**: a reading, such as the water pressure
  of a boiler, goes past its service level.
- **Service alerts**: the device says that it needs service.

Home Keeper completes each task when the reading returns to normal. To complete a task,
reset the part on the device or refill the salt, for example.

Companions can add their own presets. These show the name of the companion, such as *From
Car Keeper*. A declarative companion that you make from one stays if you remove the
companion.

![The preset picker with a search for filter, showing the integration presets and the tasks each one makes](../../images/21v-panel-declarative-preset-search.png)

![The same search on a phone](../../images/21v-panel-mobile-preset-search.png)

These integrations have presets:

| Type of device | Integrations |
|---|---|
| Air and ventilation | Actron Air, CoolMasterNet, Compit, Dantherm ventilation, Dreo, Duco ventilation, Duux, Dyson, Flexit (Modbus), Fjäråskupan, Flexit Nordic, Genvex Connect / Nilan gateway, Govee (purifiers), Helty Flow, homee, IKEA Trådfri (STARKVIND), IntelliClima, Matter, Nest (legacy API), Nilan (CTS602 Modbus), Philips AirPurifier (CoAP), Pluggit ventilation, Pura fragrance diffusers, Renson Endura Delta, Samsung (Local Things), Sensibo, SwitchBot, Tuya Local, Venstar thermostat, VeSync (Levoit), Winix, Zehnder ComfoConnect PRO, Zehnder ComfoConnect Pro (Modbus), Zigbee (ZHA) |
| Cars | Bosch eBike (Smart System & eBike System 2), FordConnect Query, Porsche Connect, Smart #1 / #3 (Hello Smart), Stellantis (Peugeot/Citroën/DS/Opel/Fiat…), Škoda (MySkoda) |
| Garden and pool | Hot Spring spas, Husqvarna Automower, Mammotion (Luba), Ondilo ICO, Pentair ScreenLogic, Robonect (Husqvarna/Gardena/Flymo), Sunseeker mowers, Worx Landroid, Worx Landroid Vision |
| Heating and water | AquaCell softener, BWT AQA Perla (BLE), BWT Perla, DROP (water treatment), Fumis (pellet stoves), iQua softener, OpenTherm Gateway, Plugwise (Anna/Adam), Rehlko / Kohler generators, Salt Sentry, Stiebel Eltron ISG (LWZ), SYR Connect (softeners), Unique Waterontharder, Victron GX (generator), Viessmann ViCare |
| Kitchen and laundry | Blanco Unit (BLE), Candy Simply-Fi, ConnectLife (Hisense / Gorenje / ASKO), Electrolux, Electrolux Custom (OCP API), Haier hOn (Haier/Candy/Hoover), Home Connect, Home Connect Local, HomeWhiz (Beko / Grundig / Arçelik), LG ThinQ, Midea (core), Miele, Whirlpool |
| Personal care | Philips shaver, Philips Sonicare (BLE) |
| Pets | EHEIM Digital (aquarium), Litter-Robot, PetKit, PETLIBRO |
| Printers | Brother printer, Home Print, HP printer, Samsung SyncThru printer |
| Robot vacuums | Ecovacs, iRobot Roomba, Maytronics Dolphin, Roborock, Roomba+ (local MQTT), SmartThings, TP-Link Tapo vacuum, Tuya, Xiaomi Miio, Xiaomi Vacuum (cloud) |
| Storage (NAS) | MOS NAS, QNAP NAS, Synology NAS, UniFi UNAS (REST), Unraid, Unraid API, Unraid Management Agent |

For an integration that is not in the list, make your own declarative companion with the
keys of its entities. You can find the keys in the translation file of the integration.

##### Task labels and notes

You can give the tasks of a declarative companion their own labels, under **Task
template** in the dialog. A [Profile](./profiles.md) can then filter on them. For
example, add a *Leak* label to the tasks for your leak sensors, and make a Profile for
overdue tasks with that label. It then shows only the leaks to fix now.

If you change these labels, Home Keeper also adds or removes them on the existing tasks.
Other labels on a task stay.

To change only one task, select **Edit** on its page. You can change its labels, NFC tag,
completion detail, and notes. A label that you add here stays on the task, unless you
later add a label with the same name to the declarative companion and then remove it.

If the declarative companion has a notes template, Home Keeper writes the notes of its
tasks. If it has none, you can write your own notes on each task, and Home Keeper keeps
them.

![The Task template section with two task labels](../../images/21s-panel-declarative-task-labels.png)

![The same section on a phone](../../images/21s-mobile-task-labels.png)

![The Edit form of a declarative companion task. It shows only the labels, the tag, the completion detail and the notes](../../images/21t-panel-declarative-task-edit.png)

![The same form on a phone](../../images/21t-mobile-companion-task-edit.png)

##### Template triggers

If a task depends on more than the other 4 trigger modes can check, such as math with a
date, use the **template** mode. The task is then due while a Jinja template is
true.

This template creates a task for a sensor that has not reported for a day:

```jinja
{{ (now() - as_datetime(state)) >= timedelta(hours=24) }}
```

The template can use `state`, `attributes.<key>`, `friendly_name`, `entity_id`,
`device_name`, `area_name`, `integration`, and `translation_key`, plus the Home Assistant
template functions. The task name and notes can also use `task_name`.

A template must give **true** or **false**, or a word with the same meaning, such as `on`,
`off`, `yes`, or `no`. A number is an error, even `1` or `0`, because many sensors report
these numbers as readings. To test a number, write a comparison such as
`{{ state | float(0) >= 500 }}`.

A missing attribute or a misspelled name is also an error. If an attribute can be
missing, write `{{ attributes.get('battery') }}` or
`{{ attributes.battery | default(0) }}`.

If a template has an error, its tasks stay as they are, and Home Keeper writes the error to
the log once. When a sensor is `unavailable` or `unknown`, the example above has an error,
so an open task stays open. Do not add a check such as
`state not in ['unavailable']`. It makes the template false, and with **Auto-clear** that
completes the task.

Home Keeper checks the template when the entity changes, and every 5 minutes. A template
that uses the current time can therefore take up to 5 minutes to create its task.

While you write a template, the dialog tests it on your own entities. Each row of the
preview shows **Due now** or **Monitored**, and a line above says how many are due. The
matching entities are listed even before you write the template.

![The declarative companion dialog on Template mode. The preview shows a Due now chip and a Monitored chip](../../images/21j-panel-template-trigger.png)

If the template has an error, the dialog shows it, so you can fix it before you save.

![The same dialog with a broken template. A red alert shows the Jinja error, and each row shows an Error chip](../../images/21k-panel-template-trigger-error.png)

If you leave the template box empty, the dialog lists the matching entities and asks you
for a template.

![The declarative companion dialog on Template mode with an empty box. A blue note asks for a template, and the match list is below it](../../images/21n-panel-template-empty.png)

![The same empty state on a phone](../../images/21o-panel-mobile-template-empty.png)

![The trigger section on a phone, with the Template mode and the Jinja box](../../images/21m-panel-mobile-template-field.png)

![The preview on a phone, with a Due now chip and a Monitored chip](../../images/21l-panel-mobile-template-trigger.png)

You can also use a template on a single sensor task. Select **Add task**, set the
schedule to **Based on a sensor**, and choose **Template** as the trigger mode. Only
admins can set a template on a task, because a template can read data that other users
cannot see.

The task page shows the template and the current value of the entity. Until the template is
true, the task shows as **Monitored** and has no **Done** button.

![The page of a template task. The sensor row shows the entity, its value and the template](../../images/21p-panel-template-task-detail.png)

![The same task page on a phone](../../images/21q-panel-mobile-template-task-detail.png)
