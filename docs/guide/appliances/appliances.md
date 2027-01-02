# Appliances & virtual devices

You can add your **appliances** to Home Keeper, such as a fridge, furnace, or water
heater. Each appliance holds the maintenance tasks, warranty dates, parts, and manuals for
one thing in your home, even if that thing has no Home Assistant device.

You manage appliances on the **Appliances** tab in the panel. There are 2 ways to add
one:

<!-- vale ai-tells.ColonUsage = NO -->
- **New appliance**: Home Keeper creates a **virtual device** for it, which is a Home
  Assistant device that stands for the appliance. All of its tasks show on the page of
  that device, and other integrations can add to the page too.
<!-- vale ai-tells.ColonUsage = YES -->
- **Existing device**: pick a device from another integration and add the appliance
  details to it. The device still belongs to that integration. Home Keeper fills in the
  manufacturer, model, and serial number if the device has them.

An appliance stores the manufacturer, model, serial number, icon, and replacement cost.
The **Notes** field supports [Markdown](../tasks/markdown-notes.md).

An appliance with no area of its own uses the area of its Home Assistant device. That area
applies in the appliance list, in the search, when you group the list by area, on the appliance
page, in the appliance report and on printed labels.

You can also add **custom fields**. Each one has a label and a **text**, **link**, or
**date** value, and there are buttons for common ones such as warranty expiry. If you turn
on **track** for a date field, the device page gets a date **sensor** that you can use in
automations.

The appliance page shows its details, parts, tasks, subdevices, and maintenance history.
If you delete a task, its completions stay in the history of the appliance.

For an insurance claim, export the
[appliance report](../automation/import-export.md#appliance-report) from
**Settings → Import and export**. It is a CSV file that lists the make, model, and
replacement cost of each appliance. It also shows the custom fields, the value of the
spare parts in stock, and a total.

![Appliance detail page](../../images/8-panel-appliance-detail.png)

#### Archiving appliances

If you replace or remove an appliance but want to keep its history, **Archive** it. The
parts, documents, and maintenance history are all kept, and the device page continues to
work.

To see archived appliances, use the **Active / Archived** toggle on the Appliances tab.
You can **restore** or **delete** an archived appliance from its page.

![Archived appliance detail page](../../images/8c-panel-appliance-archived-detail.png)

The panel asks you to confirm before it deletes anything. When you delete an appliance or
a task, the question also says how many tasks and history entries are deleted with it.

![The question before an appliance is deleted, with what goes with it](../../images/99-panel-appliance-delete-confirm.png)

#### Tree view

An appliance can have **subdevices**, which are smaller appliances that are part of it.
To see each subdevice under its parent, use the **View** toggle on the Appliances tab.

![Tree view](../../images/5c-panel-appliances-tree-view.png)

#### Parts & wear items

Each appliance has a **parts** list. A part is either a **consumable**, such as a bag of
salt, or a **wear item**, such as a filter that you replace on a schedule. Each part can
have a name, part number, vendor, cost, and [Markdown](../tasks/markdown-notes.md) notes.

If you set a **replacement interval** on a wear item, Home Keeper creates a **task** to
replace it. The task shows on the to-do list and the calendar, and the appliance's device
page gets a **Mark done** button and a next-due sensor for it. When you complete the task,
the **last replaced** date of the part is updated. If you last replaced the part before
you added it, set that date yourself so that the schedule starts from it.

If you clear the interval, Home Keeper turns the task off. The task keeps its notes, photos,
snooze and history. It leaves your lists and reminders, and you can still find it on the
**Tasks** tab under **All**. To turn it on again, set the interval of the part. If you
remove the part, Home Keeper deletes its tasks and keeps their history on the appliance.

To see the parts of all your appliances in 1 list, use the
[Parts overview](parts-overview.md).

To add or change a part, open the **Parts** tab of the appliance page and select **Add
part** or the **Edit** icon of a part.

![The appliance edit drawer with its parts list folded into collapsible rows](../../images/35b-panel-parts-accordion.png)

A part can have a **product URL**. Its name on the appliance page then links to the
product page. Tasks that use the part show the same link, both on the task page and on
the dashboard card. A buy task shows it as a **Store** link with the name of the shop.

You can attach 1 **file** to each part, such as a receipt or a photo. Upload, open, and
remove it in the part editor.

##### Part location

You can record where you keep each part, so that you can find a spare when you need it. The
part form in the appliance drawer has 2 optional fields:

- **Area** is the Home Assistant area where you keep the part.
- **Place** is your own text for the spot, such as `Shelf 2, blue box`. It can have up to 80
  characters.

If you leave both fields empty, the part shows the area of its appliance in a quieter color. For
an appliance on a device of another integration, that can be the area of the device.

The location shows on the part row of the appliance page and under the part name in the
[Parts view](parts-overview.md#location-groups). On a task page, the line of a linked part
shows the location that you set on the part.

![The part form in the appliance drawer, with the Area field set to Kitchen and the Place field set to Drawer 4](../../images/593c-panel-part-place-form.png)

![The Parts tab of an appliance, with an area and a place under each part name](../../images/593a-panel-part-place.png)

##### Part order

You can put the parts of an appliance in the order that you want. In the appliance drawer,
select the up or down arrow on a part row, then select **Save**. The arrows show when the
appliance has 2 or more parts.

![The parts list in the appliance drawer, with an up arrow and a down arrow on each part row](../../images/593d-panel-part-order.png)

##### Spare parts in stock

To track the spares of a part, give it a **stock** count and a **reorder-at** number.
Completing a task that uses the part takes spares out of stock, 1 at a time unless you
set a different amount. When the stock reaches the reorder-at number, Home Keeper fires a
`home_keeper_part_low_stock` event that you can use in an automation. The event fires for each
way that the stock or the reorder-at number changes, also for an edit in this form. An import
fires no stock events.

A wear item's own task uses its spares. You can also
[link any other task to a consumable part](../tasks/sensor-tasks.md#link-a-task-to-a-consumable-auto-reorder).
The stock goes down however the task is completed, including a tag scan or a
[sensor that clears the task](../tasks/sensor-tasks.md).

You can correct the count on the **Parts** tab with the **−** and **+** buttons, or type a
new number and press **Enter**. If the part has a stock unit or an amount with decimals,
each press moves the stock by the amount that 1 completion uses. If not, each press moves
it by 1. A change that you make here can also fire the low-stock event or create a buy
task.

![The Parts tab stock chip as a stepper, with minus and plus buttons around an editable number and its unit](../../images/47c-panel-part-stepper.png)

##### Stock you measure rather than count

Some supplies are measured, not counted, such as a liquid in a bottle or the line on a
spool. 2 optional fields on the part set this up:

- **Stock unit** is the unit of the stock numbers, such as `ml` or `bottles`. It also
  shows in the `unit` field of the [stock events](../../EVENTS.md). Leave it empty to
  count spares.
- **Used per completion** is how much 1 completion uses. Leave it empty to use 1. With
  `0.33`, 1 bottle lasts for about 3 completions.

The stock fields and the `delta` field of `home_keeper.adjust_part_stock` accept
decimals.

If you change the unit, such as from `ml` to `bottles`, the amounts in the old unit are no
longer correct. **Save** asks first, and the dialog names each amount that it removes: those of
the part, of the parts that [share its stock](#shared-stock), and of their linked tasks. Then
enter new amounts. A linked task with no amount takes the amount of its part, and a part with no
amount takes 1. For a task from another integration, such as Car Keeper, change the amount in
that integration too, because it can send the old one again.

If you later delete a completion from before the change, the stock does not change, because its
number is in the old unit. The stock does come back after a change that only names the unit: a
new spelling such as `mL`, or a first unit. It also comes back if the part has no amounts and the
completion took 1, such as after a change from `filter` to `filters`.

![The part editor for a descaling solution measured in milliliters, with a stock unit and a used-per-completion amount](../../images/47-panel-part-measured-stock.png)

![The same part on the appliance page, its chips reading "In stock: 750 ml" and "Uses 250 ml per completion"](../../images/47b-panel-part-measured-chips.png)

##### Shared stock

A part can use the stock of another part, on the same appliance or on a different one. For
example, the water filter on your tap can take its cartridges from the stock of the filter
on your fridge.

1. Open the appliance, and select **Edit**.
2. In **Parts**, open the part that is to use the other stock.
3. In **Stock source**, select the part that holds the stock, such as **Filter (Fridge)**.
4. Set **Used per completion**, the amount that 1 completion of this part takes.
5. Select **Save**.

**Stock source** shows when there is another stock to select. A part that holds the stock of
other parts keeps its own stock. If the part has its own count or location, a dialog asks you
first. **Save** then removes the count and the location.

If the stock that you select has another unit, Home Keeper asks first and removes the old
amount. Then enter **Used per completion** in the new unit. A linked task can have its own amount
for the part. Clear that amount on the task first, because **Save** shows an error that names
the task.

To stop sharing, select **This part** and enter a count. The part keeps its **Used per completion**
and the unit of that amount.

![The part form in the appliance drawer, with another part selected in Stock source](../../images/589a-panel-shared-stock-form.png)

The part that holds the stock keeps the count, reorder-at number, unit, buy settings and
location. It also has the 1 stock number entity, low-stock sensor, Buy task and low-stock
event for all the parts that share it. Each appliance keeps its own replacement schedule and
its own **last replaced** date.

The page of each part shows the shared count. A line under the part starts with
**Stock source** or **Shared with**. It then names the other parts, such as
**Filter (Fridge)**. Select a name to open that part.

![The appliance page Parts tab, with the shared count and the line that names the part that holds the stock](../../images/589b-panel-shared-stock.png)

Before you remove a part that holds the stock of other parts, or delete its appliance, open
each of those parts. In **Stock source**, select another stock or **This part**, and save. A
dialog names the parts that use the stock.

You can also share stock with the parts of an appliance that
[an integration keeps](#stock-an-integration-keeps-for-you), such as the **Batteries**
appliance.

##### Count uses instead of months

Some things wear out as you use them. A rain jacket needs a new water repellent coating
after a number of wears, boots need wax after a number of hikes, and a blade needs to be
sharpened after a number of cuts.

To count uses, set the unit of a wear item to **uses** and enter a target, such as 25.
Home Keeper then creates **2 tasks**:

- A **use task**, which you complete each time you use the thing. It has no due date, so
  it is never overdue.
- A **replacement task**, which becomes due when the count reaches the target.

When you complete the replacement task, the count starts again at zero.

You can raise the target, or delete a use that you added by mistake. If the count is then below
the target, the replacement task is not due any more. Nothing goes in its history.

If you change the unit to months, Home Keeper turns the use task off and keeps its count.
When you change the unit back to uses, the count continues.

Anything that can complete a task can record a use:

- the **Done** button in the panel
- the item on your to-do list
- an NFC tag scan
- the button for the task on the appliance's device page
- a notification button
- the `home_keeper.complete_task` service in an automation or script

For example, an automation can complete the use task each time your washing machine
finishes a cycle.

The **Tasks** tab has a **Counted** filter for use tasks, and each one shows its count,
such as **17 of 25 wears**. To add use tasks to a [Profile](../views/profiles.md#use-tasks),
turn on **Include use tasks**.

These fields are optional:

- **Count uses as** is the plural word for what you count, such as `wears`, `hikes`, or
  `cycles`.
- **Use task name** is the name of the use task, such as "Wear rain jacket".
- **Time limit** makes the replacement task due after a set time, even if the target is
  not reached. For example, a coating can be due after 25 wears or 12 months, whichever
  comes first. Completing the replacement task restarts both.
- **Action** names the replacement task. You can pick *Replace*, *Clean*, *Service*,
  *Renew*, *Sharpen*, *Rotate*, or *Inspect*.

Before you save, the **What this creates** box at the bottom of the part shows the tasks,
their schedules, and how much stock each completion uses.

![The part editor for a counted wear item, with the What this creates box at the foot naming both tasks](../../images/62d-panel-wear-preview.png)

The highest target is 250 uses.

![The Tasks tab with a Counted section, its use task reading 17 of 25 wears](../../images/61-panel-counted-tasks.png)

![The part editor for a counted wear item, with the unit set to uses and the counting fields below it](../../images/62-panel-counted-part-editor.png)

![The appliance page Parts tab, the coating showing 17 of 25 wears above a progress meter](../../images/63-panel-counted-part-row.png)

##### Scan a tag to complete a wear item's task

You can complete the task of a wear item by scanning an
[NFC or RFID tag](../tasks/nfc-tags.md). Edit the part and select the tag in the
**NFC/RFID tag** field, or type the tag ID.

- If the wear item has an interval in months, a scan completes the replacement task and
  marks the part replaced.
- If the wear item counts uses, a scan records 1 use. Put the tag on the thing that you
  use.

If you want the task to be completed only by a scan, turn on **Require a tag scan to
complete**, which stops the **Done** button from completing it.

The task of a wear item has no **Edit** button, and `home_keeper.update_task` cannot
change its tag. Set the tag on the part.

![The part editor for a wear item, with the NFC/RFID tag picker and the require-scan toggle above the What this creates box](../../images/70-panel-part-tag-field.png)

##### Auto-create a buy task when a part runs low

If a part has a reorder-at number, you can turn on **Auto-create buy task**. When the
stock reaches that number, Home Keeper creates a one-off **"Buy {part}"** task on the
appliance. The task also shows on the to-do list and in the panel. There is only 1 buy task
for a part at a time.

When you complete the buy task, Home Keeper adds the **Restock quantity** to the stock.
The default is 1. If the stock is still at or below the reorder-at number after that, the buy
task stays completed. A new one comes when the stock goes down again or when you raise the
reorder-at number. To prevent this, set a restock quantity that puts the stock above that number.

Buy tasks have their own **Shopping** section on the Tasks tab and the
[dashboard card](../views/dashboard-card.md), and their status is **Low stock**.

A buy task has no due date, so it is due immediately. The **Overdue** filter of the panel
and the card leaves buy tasks out, but the overdue sensor of a buy task is on, and a saved
Profile counts it as overdue.

![A part editor with Auto-create buy task enabled and a Restock quantity field](../../images/39-panel-part-auto-buy.png)

##### Send buy reminders to your shopping list

Home Keeper can add buy tasks to a to-do list, such as the Home Assistant shopping list, a
Local To-do list, or Bring!. Select the list in **Settings → Shopping list**. To turn this
off, clear the setting.

**Line text on the list** sets how each item is named:

- **With verb** (the default) uses the name of the buy task, such as "Buy fabric
  softener".
- **Product only** uses the name of the part, such as "Fabric softener". This suits a list
  that only holds products, such as Bring!.

This setting only changes the list. The panel, calendar, and notifications use the name of
the task. A preview under the setting shows how your buy tasks look on the list.

The item also shows how much to buy, such as "500 ml" for a part that is
[measured in a unit](#stock-you-measure-rather-than-count), or "×2" for a restock quantity
of 2. No amount is shown if you restock 1 spare at a time. The amount is in the item
description if the list has one, and after the name if not: "Fabric softener (500 ml)".
It uses the decimal mark of your Home Assistant language, such as "1,5 kg" in German.

Home Keeper and the list update each other:

- If you check off the item on the list, Home Keeper completes the buy task and restocks
  the part.
- If you complete the buy task in Home Keeper, the item is checked off.
- If you restock the part another way, or turn off **Auto-create buy task**, the item is
  removed.

If the list already has an open item with the same name, Home Keeper uses that item
instead of adding a second one. Checking it off marks the part as bought, but Home Keeper
never renames or removes an item that you added. Items that are already checked off stay as
they are.

If you rename a buy task, Home Keeper keeps your name. It also keeps the name that you
give an item on the list, if the list gives each item an ID, as the Home Assistant shopping
list does. Names that you have not changed follow the name of the part and the Home
Assistant language.

![The Settings tab's Shopping list card, with a to-do list picked, Product only selected, and the preview](../../images/45-panel-settings-shopping.png)

![The Shopping list card on a phone](../../images/45e-panel-mobile-settings-shopping.png)

![A buy reminder on the household shopping list card](../../images/46-shopping-list-buy-reminder.png)

#### Stock an integration keeps for you

Another integration can create an appliance and keep its parts list up to date, while you
keep the stock counts. The appliance page shows a **Managed by** chip with the name of the
integration.

For example, the
[Battery Notes glue integration](https://github.com/prestomation/ha-home-keeper-battery-notes)
creates a **Batteries** appliance with 1 consumable part for each type of battery in your
home. The notes of each part list the devices that use that battery type.

![The Batteries appliance page, managed by Battery Notes, with a consumable part for each battery type](../../images/70-panel-managed-appliance.png)

The integration controls the name of the appliance and the list of parts, so you cannot
edit the appliance or add parts to it. You can change these fields on each part:

- **In stock** and **Reorder at**
- **Stock unit** and **Used per completion**
- **Restock quantity** and **Auto-create buy task**
- **Area** and **Place**
- **Stock source**

The integration also controls the order of the parts.

A new battery type has no stock number. To count its spares, select **Start counting** on
the part and enter the number that you have.

![A part row on the Batteries appliance with a Start counting button, because the part has no stock number yet](../../images/70b-panel-managed-part-row.png)

![The part editor for a managed part, with the stock fields and no name field](../../images/70c-panel-managed-part-editor.png)

The part then works like any other part with stock. If you set **Reorder at** and turn on
**Auto-create buy task**, you get a
["Buy {part}" task](#auto-create-a-buy-task-when-a-part-runs-low) when the count gets
low. It can also go to your [shopping list](#send-buy-reminders-to-your-shopping-list).

The integration can link tasks to the parts. Battery Notes links each **Replace battery**
task to the battery type of the device, and the task shows a chip such as **Takes 2 AAA ·
2 left**. When you complete the task, 2 batteries are taken out of stock. If you delete
that completion, they are added back. Before you enter a count, the chip says **Takes 2
AAA**.

Select the chip to go to the part on the appliance page. The name of the appliance in the
**Linked consumables** row of the task opens the same part.

Each part with a count also gets a spares entity, so any user in your home can put the
count on a dashboard.

![A Replace battery task with a chip that reads Takes 2 AAA, 2 left](../../images/70d-panel-battery-consumable-chip.png)

![The Batteries appliance with the AAA part marked, opened from the chip on a task](../../images/70h-panel-part-chip-focus.png)

**A managed appliance is not in the export file.** The
[export](../automation/import-export.md) leaves out the appliance and the stock counts of
its parts. Write down the counts that you want to keep. After you import, install the
integration again and enter the counts.

#### Offline manuals & documents

You can keep manuals, warranties, and receipts with each appliance. A document is either a
**link** or an **uploaded file** (PDF or image).

To add one, open **Manuals & documents** on the appliance and add a link or select
**Upload file**. You can add links while you create an appliance, but you must save the
appliance before you can upload files.

[Notice Facile](https://github.com/noticefacile/ha-notice-facile), a custom integration from a
different project, can add manual links automatically. Install it, select **Configure** on the
integration and turn on **Add the manual link in Home Keeper**.

Uploaded files are stored in your Home Assistant configuration folder. Each file opens
through a link that works for a short time. If you remove a document or delete the
appliance, the file is deleted too.

**Open** shows the document in a new tab. **Edit** renames it, and for a link it can also
change the URL.

To manage links from an automation, use `home_keeper.add_asset_document`,
`home_keeper.update_asset_document`, and `home_keeper.remove_asset_document`. You upload
files in the panel.

![The appliance Manuals & documents editor: existing documents as cards with Open / Edit / Remove actions, plus an add-a-document area with add-link and upload-file controls](../../images/32-panel-appliance-documents.png)

##### Upload progress and failures

While a file uploads, **Save** is disabled. To stop the upload, select **Cancel upload**.
If an upload fails, the reason shows under the **Upload file** button and in a Home
Assistant notification.

![An upload rejected for exceeding the 100 MB limit: the error appears directly under the Upload file button, and as a notification toast](../../images/32b-panel-appliance-upload-error.png)

![An upload in progress: a progress bar with percentage and byte count, and a Cancel upload button](../../images/32c-panel-appliance-upload-progress.png)

##### Large uploads (413)

The largest file that you can upload is **100 MB**.

If an upload fails with **HTTP 413** or stops before it finishes, a **reverse proxy in
front of Home Assistant** probably rejected it because the file was too big for the proxy.
For example, nginx accepts only 1 MB by default. Raise the limit of your proxy above the
size of your largest manual:

- **nginx manual config**: add `client_max_body_size 110M;` to the `server` or
  `location /` block, then run `nginx -t && nginx -s reload`.
<!-- vale ai-tells.ColonUsage = NO -->
- **Nginx Proxy Manager**: Proxy Host → **Advanced** → *Custom Nginx Configuration* →
  add `client_max_body_size 110M;` → Save.
<!-- vale ai-tells.ColonUsage = YES -->
- **"NGINX Home Assistant SSL proxy" add-on**: create `/share/nginx_proxy_default.conf`
  containing `client_max_body_size 110M;`, set `customize.active: true` in the add-on
  options, and restart the add-on.
- **Caddy**: `request_body { max_size 110MB }`.
- **Traefik**: a `buffering` middleware with `maxRequestBodyBytes`.
- **Nabu Casa / HA Cloud Remote UI** has its own limit. Upload from your local network
  instead.

To check if the proxy is the cause, upload the file at your local address,
`http://<ha-ip>:8123`.

#### Relationships: subdevices & related devices

To make an appliance part of another one, set **subdevice of** to the parent appliance. The
parent must be an appliance that you added as a new appliance. The subdevice then shows
under its parent on the device page.

An appliance can also list **related devices** from any integration. They show on the
appliance page.

> **Example.** Add the *Garage water heater* as a new appliance with its warranty expiry
> date and an *Anode rod* **wear item** that you replace every 12 months. The water heater
> gets a device page with a warranty expiry sensor and a *"Replace Anode rod"* task that
> is due 12 months after each time you complete it.
