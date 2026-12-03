/**
 * Opens Home Assistant's "Add trigger" dialog in a new automation, and shows the
 * Home Keeper triggers in it. The trigger spec, the screenshot capture and the
 * walkthrough use these steps.
 *
 * A trigger row is a button whose name is the trigger name plus its target, so a
 * step finds it by a name that starts with the trigger name.
 */
import { expect, type Locator, type Page } from '@playwright/test';

/** Open a new automation and its Add trigger dialog. Return the dialog. */
export async function openAddTrigger(page: Page): Promise<Locator> {
  await page.goto('/config/automation/edit/new', { waitUntil: 'domcontentloaded' });
  await page.getByText('Add trigger').first().click();
  const dialog = page.locator('add-automation-element-dialog');
  await expect(dialog.getByText('By target', { exact: true })).toBeVisible({
    timeout: 30000,
  });
  return dialog;
}

/** The row of 1 trigger in the dialog. */
export function triggerRow(dialog: Locator, name: string): Locator {
  return dialog.getByRole('button', { name: new RegExp(`^${name}`) }).first();
}

/**
 * Click a list item (phone) or tree item (desktop) by its label. Click the item, not its text. In Home Assistant
 * 2026.12 the text sits inside the item, and another item's hit area catches a click
 * on the text (most often at phone width). Fail in 15 s with the label in the message.
 */
async function clickItem(dialog: Locator, label: string): Promise<void> {
  const item = dialog
    .locator('[role="listitem"], [role="treeitem"]')
    .filter({ hasText: new RegExp(`^\\s*${label}\\s*$`) })
    .first();
  await item.click({ timeout: 15000 });
}

/** By target: open the device, so the dialog lists its triggers. */
export async function showDeviceTriggers(dialog: Locator, device: string): Promise<void> {
  await clickItem(dialog, 'Devices');
  await clickItem(dialog, device);
  await expect(triggerRow(dialog, 'Task became overdue')).toBeAttached({ timeout: 15000 });
}

/** By type: select the Home Keeper integration. */
export async function showHomeKeeperByType(dialog: Locator): Promise<void> {
  await dialog.getByText('By type', { exact: true }).click();
  // Click the list item, not its text. In Home Assistant 2026.12 the text sits inside
  // the item, and a click on the text is caught by another item's hit area.
  await dialog
    .getByRole('listitem')
    .filter({ hasText: /^\s*Home Keeper\s*$/ })
    .click();
  await expect(dialog.getByText('Triggers when an appliance is added.')).toBeVisible({
    timeout: 15000,
  });
}

/** Type in the dialog search. */
export async function searchTriggers(dialog: Locator, text: string): Promise<void> {
  await dialog.getByPlaceholder('Search').fill(text);
  await expect(dialog.getByText('Triggers when a task becomes overdue.')).toBeVisible({
    timeout: 15000,
  });
}
