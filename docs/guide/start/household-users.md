# Household users

Home Assistant has 2 kinds of user: admins and users who are not admins. Home Keeper uses
the same split. Any user can open the Home Keeper panel. Only an admin can change the
appliances and the settings.

If you give a household member a user account that is not an admin, they can do their
tasks and read the appliance manuals in the panel, while the settings of Home Assistant
stay with the admins.

## What a user who is not an admin can do

On the **Tasks** tab, the user can do all the task actions that an admin can do:

- Add, edit and delete tasks.
- Complete, snooze and skip tasks, and edit the completion history.
- Add and remove task photos.
- Check off [task steps](../tasks/task-steps.md) and edit the list.

On the **Appliances** tab, the user can read all appliance data:

- The list of appliances, active and archived.
- Each appliance with its parts, stock, documents, manuals, links, details and history.
- Open a manual or a document.
- Print QR code labels.

A note at the top of the list tells the user that the tab is view only.

![The Appliances tab for a user who is not an admin, with the View only note and no Add appliance button](../../images/80-panel-viewer-appliances.png)

An appliance page shows a **View only** chip. The **Edit**, **Archive**, and **Delete**
buttons are there for admins only.

![An appliance page for a user who is not an admin, with the View only chip and the documents](../../images/80b-panel-viewer-appliance-detail.png)

The user can also ask an [AI agent](../automation/ai-agents.md) about the home, if you have one.
It can read, complete and add tasks for them.

## What only an admin can do

- Add, edit, archive and delete appliances, parts and documents.
- Change the stock count of a part in the panel.
- Change the settings, the profiles and the notifications.
- Add and edit companions, and use the tabs of a companion integration.
- Export and import data, and export the appliance report.

The **Settings** tab stays in the panel. For a user who is not an admin, it shows only a
note that the settings are for admins.

![The Settings tab for a user who is not an admin, with the note that settings are for admins only](../../images/80c-panel-viewer-settings.png)

On a phone, the panel shows the same notes.

![The Appliances tab on a phone for a user who is not an admin](../../images/80e-panel-mobile-viewer-appliances.png)

## Privacy

Any signed-in user can read all appliance data. This includes purchase costs, serial
numbers and warranty dates.

Some accounts, such as a guest account, must not see this data. Do not give those
accounts access to Home Assistant. See
[the security model](../../SECURITY.md) for the details.
