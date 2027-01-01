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
| Part | The name, part number, vendor, cost and location. Select the name to open the appliance page. |
| Type | **consumable** or **wear item**. |
| Stock | The stock, with the same buttons as on the appliance page. |
| Reorder at | The stock level at which the part is low. |
| Status | **Low stock**, **In stock**, or **Not counted** for a part with no stock number. |
| Next due | When a wear item is next due for replacement, or its use count. |

A part is low when its stock is at or below its reorder-at number. Parts marked **Not
counted** are never low.

Parts that [share 1 stock](appliances.md#share-1-stock) show the same count. **Low stock**
counts that stock 1 time, on the part that holds it.

If a low part has a Buy task, select **Buy** in the **Status** column to open it.

Select **−** or **+** to change the stock, the same as on the appliance page. A change can
create a Buy task or end one.

## Find parts

Use the chips above the list to filter the parts. Each chip shows a count.

- **All** shows every part.
- **Low stock** shows the low parts.
- **Wear items** shows the wear items.
- **Not counted** shows the parts with no stock number.

The counts change with your search and with the **Active** or **Archived** choice.

<img src="../../images/547b-panel-parts-low.png" alt="The Parts view with the Low stock chip on, showing the 2 low parts" width="820">

You can also arrange the list:

- **Search** matches the part name and number, the vendor, the location and the appliance name.
- **Group by** groups the parts by **Appliance** (the default), **Type** or **Location**.
- **Sort by** sorts by **Name**, **Stock**, **Last replaced** or **Your order**.

When you sort by **Stock**, the lowest stock comes first and parts that are not counted
come last. When you sort by **Last replaced**, the oldest date comes first and parts that
were never replaced come last. **Your order** is the order of the parts in each appliance, and
the appliances come in the order of their names. These choices are also kept in this browser.
To set your order, see [Change the order of the parts](appliances.md#change-the-order-of-the-parts).

## Group by location

You can list your parts by where you keep them, such as to count the stock in 1 room. Set
**Group by** to **Location**. You get 1 group for each area, and 1 for each place text that has
no area. A part with no area and no place goes in the group for the area of its appliance. If
that area is also empty, the part is in the **No location** group at the end of the list. Under
an area heading, a row shows only the **Place** text.

To set the location of a part, see [Where you keep a part](appliances.md#where-you-keep-a-part).

<img src="../../images/593b-panel-parts-by-location.png" alt="The Parts view grouped by location, with Garage, Kitchen and No location groups" width="820">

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
