# Parts overview

You can see the parts of all your appliances in 1 list, so you can find low parts and wear
items without opening each appliance.

## Open the Parts view

1. Open the **Appliances** tab.
2. Select **Parts** in the **Appliances** | **Parts** switch.

To go back to your appliances, select **Appliances**. Your choice is kept in this
browser. The address of the view is `/home-keeper/appliances/parts`.

<img src="../../images/547-panel-parts.png" alt="The Parts view, with every part of 3 appliances grouped by appliance" width="820">

<img src="../../images/547e-panel-mobile-parts.png" alt="The Parts view on a phone, with a card for each part" width="390">

## Read a row

| Column | Content |
|---|---|
| Part | The name, part number, vendor, and cost. Select the name to open the appliance page. |
| Type | **consumable** or **wear item**. |
| Stock | The stock, with the same buttons as on the appliance page. |
| Reorder at | The stock level at which the part is low. |
| Status | **Out of stock**, **Low stock**, **In stock**, or **Not counted** (no stock number). |
| Next due | When a wear item is next due for replacement, or its use count. |

A part is low when its stock is at or below its reorder-at number. Parts marked **Not
counted** are never low.

In this view and on the appliance page, a part with a stock of 0 says **Out of stock**, with
or without a reorder-at number. A part above 0 and at or below its reorder-at number says
**Low stock**.

If a low part has a Buy task, select **Buy** in the **Status** column to open it.

Select **−** or **+** to change the stock, the same as on the appliance page. A change can
create a Buy task or end one.

## Find parts

Use the chips above the list to filter the parts. Each chip shows a count.

- **All** shows every part.
- **Low stock** shows each part at or below its reorder-at number. This includes the empty
  parts that have such a number.
- **Wear items** shows the wear items.
- **Not counted** shows the parts with no stock number.

The counts change with your search and with the **Active** or **Archived** choice.

<img src="../../images/547b-panel-parts-low.png" alt="The Parts view with the Low stock chip on, showing the 2 low parts" width="820">

You can also arrange the list:

- **Search** matches the part name, part number, vendor, and appliance name.
- **Group by** groups the parts by **Appliance** (the default) or **Type**.
- **Sort by** sorts by **Name**, **Stock**, or **Last replaced**.

When you sort by **Stock**, the lowest stock comes first and parts that are not counted
come last. When you sort by **Last replaced**, the oldest date comes first and parts that
were never replaced come last. These choices are also kept in this browser.

## Archived appliances

The parts of archived appliances are hidden. To see them, select **Archived**, and select
**Active** to go back.

<img src="../../images/547d-panel-parts-archived.png" alt="The Parts view with the Archived scope on" width="820">

## Appliances that an integration owns

The parts of appliances that an integration manages, such as the battery appliance of
Battery Notes, are also in the list. Admins can change their stock, and the integration
controls the name of the appliance.

## Users who are not admins

Users who are not admins see the same list with the stock as plain text, because only an
admin can change stock.

<img src="../../images/547c-panel-parts-viewer.png" alt="The Parts view for a user who is not an admin, with the stock as text" width="820">

## Add a part

A part belongs to an appliance, so you add it there. Open the appliance, open its **Parts**
tab, and select **Add part**. See [Parts and wear items](appliances.md#parts--wear-items).
