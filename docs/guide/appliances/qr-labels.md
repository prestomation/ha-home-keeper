# QR code labels

You can print QR code labels for your appliances and tasks. Each code links to the page of
its appliance or task in the panel, so you can put a label on an appliance and scan it
with a phone camera to open its page. Print the labels on a label sheet or on a label
printer.

The link opens for any user, and users who are not admins see a read-only view of an
appliance. To complete a task with a scan, use a Home Assistant tag. See [NFC and RFID
tags](../tasks/nfc-tags.md).

## Print 1 label

1. Open the page of an appliance or a task.
2. Select **QR label**.
3. Optional: change the print settings. See [Label sizes](#label-sizes) and
   [Text on the label](#text-on-the-label).
4. Select **Print 1 label**. The print dialog of the browser opens.

![The QR label button on the page of an appliance](../../images/79j-panel-qr-label-detail-button.png)

![The QR label dialog of an appliance, with the code, the link and the print settings](../../images/79c-panel-qr-label-appliance.png)

The dialog also has these buttons:

- **Copy link** copies the link in the code.
- **Download PNG** saves the whole label, the code and its text, as an image at the
  label size. See [Label printers](#label-printers).

## Print many labels

1. On the **Appliances** tab or on the **Tasks** tab, select **Print labels**.
2. Select the appliances or the tasks to print. **Select all** selects all of the list.
3. Optional: for appliances, select **Also print a label for each task of these
   appliances**.
4. Select **Print**. The print dialog of the browser opens.

The dialog shows the same appliances or tasks as the list. To print fewer, type in the
**Search** box before you select **Print labels**.

![The Print labels dialog with 2 appliances selected and their tasks added](../../images/79b-panel-qr-labels-picker.png)

## Label sizes

Pick the size in **Label size**, for a label sheet or for the label roll of a label
printer.

### Label sheets

Home Keeper prints on 2 common label sheets:

| Sheet | Labels | Label size | Same layout as |
|---|---|---|---|
| US Letter | 30 | 2⅝ × 1 in | Avery 5160 |
| A4 | 21 | 63.5 × 38.1 mm | Avery L7160 |

The sheet that is selected first depends on the country in your Home Assistant settings.
Your choice of size and text is kept in this browser.

If you already used some labels of a sheet, set **Skip used labels** to that number, and
printing starts on the next free label.

So that the labels line up with the sheet, do this in the print dialog:

1. Set the margins to **None**.
2. Set the scale to **100%**.

To make a PDF file, select **Save as PDF** as the printer.

![A printed sheet with labels for 2 appliances and the tasks of 1 of them](../../images/79e-panel-qr-label-sheet.png)

### Label printers

A small label printer, such as a Niimbot B1, prints on a roll of labels from an app that
opens an image or a PDF file. Home Keeper can make both at the size of 1 label.

Select 1 of these sizes in **Label size**:

| Size | Width × height |
|---|---|
| Label roll | 50 × 30 mm |
| Label roll | 40 × 30 mm |
| Label roll | 50 × 20 mm |
| Label roll | 30 × 15 mm |
| Label roll, custom size | You type the width and the height, from 10 to 300 mm |

To make a PDF file:

1. Select the size of your labels.
2. Select **Print**. The print dialog of the browser opens.
3. Select **Save as PDF** as the printer. Set the margins to **None** and the scale to
   **100%**.
4. Open the PDF file in the app of your label printer. Each label is 1 page.

To make an image of 1 label:

1. Open the **QR label** dialog of the appliance or the task.
2. Select the size of your labels.
3. In **PNG resolution**, select the resolution of your printer. Most small thermal
   printers use 203 dpi (8 dots per mm). The PNG then has 1 pixel for each dot.
4. Select **Download PNG**. Open the file in the app of your label printer.

Select where the text goes in **Text position**:

| Text position | Layout |
|---|---|
| Automatic | Next to the code on a wide label. Below the code on a tall label. |
| Beside the code | Next to the code |
| Below the code | Below the code, for a square label such as 24 × 24 mm |

If a label is too small for the text in that position, only the code is printed. The text
position applies to the print, PDF, PNG, and preview.

![A 24 × 24 mm label roll with the text below the code](../../images/79t-panel-qr-label-square.png)

If the label comes out of the printer on its side, select **Rotate the label 90°**.

![The QR label dialog with a 50 × 30 mm label roll and the PNG resolution](../../images/79l-panel-qr-label-roll.png)

![A 50 × 30 mm label as the PDF holds it](../../images/79m-panel-qr-label-roll-page.png)

## Text on the label

Select the lines to print next to the code:

| Line | Appliance | Task |
|---|---|---|
| Name | Name | Name |
| Model or appliance | Manufacturer and model | Appliance of the task |
| Area | Area | Area of the task, or of its appliance |
| Schedule | None | How the task repeats |

## The link

The code holds the external URL of Home Assistant, then the path of the page. For
example: `https://ha.example.com/home-keeper/appliances/<id>`. If Home Assistant has no
external URL, Home Keeper uses the internal URL or the address of this browser:

1. If only 1 of the 2 uses HTTPS, the code holds that address. The address
   of Home Assistant Cloud uses HTTPS.
2. If not, the code holds the internal URL.
3. If Home Assistant has no internal URL, the code holds the address of this browser.

Under **Link in the code**, the dialog shows which address the code uses, and it warns you
if that address does not use HTTPS, because such a label can open only on the home
network.

Set the URLs in **Settings → System → Network** before you print. If the URL changes
later, print the labels again. If you delete an appliance or a task, its label opens a
page that says so.

## Home Assistant app

In the Home Assistant app on iPhone or Android, **Print** and **Download PNG** can fail. The
dialog shows a warning above these buttons. Do 1 of these steps:

- Select **Copy link**, and make the label in another app.
- Open Home Keeper in a browser, and print the labels from there.

![The warning in the QR label dialog in the Home Assistant app](../../images/79w-panel-qr-label-app.png)

## On a phone

![The Print labels button on the Appliances tab of a phone](../../images/79f-panel-mobile-qr-labels-button.png)

![The QR label dialog of an appliance on a phone](../../images/79h-panel-mobile-qr-label-appliance.png)
