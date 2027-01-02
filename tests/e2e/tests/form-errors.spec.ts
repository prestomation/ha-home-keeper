import { test, expect, type Locator } from '@playwright/test';
import { ASSET } from '../fixture-ids';
import {
  chooseHaSelect,
  createTask,
  deleteTask,
  failCommand,
  gotoTab,
  holdsFocus,
  openCardDashboard,
  openPanel,
} from './helpers';

/**
 * A form that refuses a save must show the reason where the user looks, and the wheel
 * must not change a number that the user does not edit. Only a browser can prove both:
 * jsdom has no layout, no real `ha-form` and no wheel action on a number field.
 */
test.describe('A refused save shows its error in view', { tag: '@responsive' }, () => {
  /** The name field of *form*, and the error that Home Assistant draws above it. */
  const parts = (form: Locator) => ({
    name: form.locator('ha-selector-text input').first(),
    error: form.locator('ha-alert[alert-type="error"]'),
  });

  test('a task with no name', async ({ page }) => {
    await openPanel(page);
    const panel = page.locator('home-keeper-panel').first();
    await panel.locator('#add-btn').click();
    const { name, error } = parts(panel.locator('#hk-task-form'));
    await expect(name).toBeVisible();

    await panel.locator('#f-save').click();
    await expect(error).toHaveText('Name is required');
    await expect(error).toBeInViewport({ ratio: 1 });
    await expect(name).toBeFocused();
    await expect(name).toBeInViewport({ ratio: 1 });

    await page.keyboard.type('Descale', { delay: 20 });
    await expect(name).toHaveValue('Descale');
    await expect(error, 'the error goes away when the user types').toHaveCount(0);
  });

  test('a task with no name, from the foot of the form', async ({ page }) => {
    await openPanel(page);
    const panel = page.locator('home-keeper-panel').first();
    await panel.locator('#add-btn').click();
    const { name, error } = parts(panel.locator('#hk-task-form'));
    await expect(name).toBeVisible();
    const scroller = panel.locator('.hk-drawer-sticky');
    await scroller.evaluate((el) => el.scrollTo({ top: el.scrollHeight }));

    await panel.locator('#f-save').click();
    await expect(error).toBeInViewport({ ratio: 1 });
    await expect(name).toBeFocused();
    // The head of the drawer stays at the top and must not cover the error.
    const head = await panel.locator('.hk-drawer-head').boundingBox();
    await expect
      .poll(async () => (await error.boundingBox())!.y - (head!.y + head!.height))
      .toBeGreaterThanOrEqual(0);
  });

  test('an appliance with no name, and one with no device', async ({ page }) => {
    await openPanel(page);
    const panel = page.locator('home-keeper-panel').first();
    await gotoTab(panel, 'appliances');
    await panel.locator('#add-btn').click();
    const form = panel.locator('#hk-asset-form');
    const { name, error } = parts(form);
    await expect(name).toBeVisible();

    await panel.locator('#a-save').click();
    await expect(error).toHaveText('Name is required for a new appliance');
    await expect(error).toBeInViewport({ ratio: 1 });
    await expect(name).toBeFocused();

    await chooseHaSelect(form.locator('ha-select').first(), /Existing device/);
    // The form also has "Related devices" lower down.
    const device = form.locator('ha-selector-device').first();
    await expect(device).toBeVisible();
    await panel.locator('#a-save').click();
    await expect(error).toHaveText('Pick a device');
    await expect(error).toBeInViewport({ ratio: 1 });
    await expect.poll(() => holdsFocus(device)).toBe(true);
  });

  test('an appliance that the server refuses', async ({ page }) => {
    await openPanel(page);
    const panel = page.locator('home-keeper-panel').first();
    await gotoTab(panel, 'appliances');
    await panel.locator(`.detail-open[data-detail-id="${ASSET.waterHeater}"]`).click();
    await panel.locator('.d-edit').first().click();
    const form = panel.locator('#hk-asset-form');
    await expect(form).toBeVisible();
    await failCommand(page, 'home_keeper/update_asset');
    await panel
      .locator('.hk-drawer-sticky')
      .evaluate((el) => el.scrollTo({ top: el.scrollHeight, behavior: 'instant' }));
    await panel.locator('#a-save').click();
    await expect(form.locator('ha-alert[alert-type="error"]')).toBeInViewport({ ratio: 1 });
  });

  test('a completion with no required details', async ({ page }) => {
    const id = await createTask({
      name: 'Needs a note',
      completion_detail: 'required',
      completion_required_fields: ['photo', 'cost', 'note'],
    });
    try {
      await openPanel(page);
      const panel = page.locator('home-keeper-panel').first();
      await panel.locator(`.done-btn[data-id="${id}"]`).click();
      const dialog = panel.locator('ha-dialog[open]');
      const note = dialog.locator('ha-selector-text textarea').first();
      await expect(note).toBeVisible();
      const upload = dialog.locator('ha-picture-upload');
      await expect(upload).toBeVisible();
      const done = dialog.getByRole('button', { name: 'Mark done' });
      await done.click();
      const errors = dialog.locator('ha-alert[alert-type="error"]');
      await expect(errors).toHaveText(Array(3).fill('Fill in the required fields to continue.'));
      await expect(dialog.locator('ha-form ha-alert').first()).toBeInViewport({ ratio: 1 });
      await expect(note).toBeFocused();

      // With only the photo missing, the picker at the foot of the dialog comes into view.
      await note.fill('Done');
      await dialog.locator('ha-selector-number input').first().fill('5');
      await done.click();
      await expect(errors).toHaveCount(1);
      await expect(errors).toBeInViewport({ ratio: 1 });
      expect(await holdsFocus(upload)).toBe(true);
      const [alert, picker] = [(await errors.boundingBox())!, (await upload.boundingBox())!];
      expect(picker.y - (alert.y + alert.height)).toBeLessThan(24);
    } finally {
      await deleteTask(id);
    }
  });

  test('a new task of the card with no name', async ({ page }) => {
    const card = await openCardDashboard(page);
    await card.locator('#hk-add').click();
    const { name, error } = parts(card.locator('.hk-form'));
    await expect(name).toBeVisible();
    await card.locator('#hk-create').click();
    await expect(error).toHaveText('Name is required');
    await expect(error).toBeInViewport({ ratio: 1 });
    await expect(name).toBeFocused();
  });
});

test.describe('The mouse wheel on a number field', { tag: '@responsive' }, () => {
  /** Turn the wheel over the focused *input*. Its value and the keyboard stay. */
  async function wheelOver(input: Locator): Promise<void> {
    await input.fill('7');
    await expect(input).toBeFocused();
    await input.hover();
    for (let i = 0; i < 3; i++) await input.page().mouse.wheel(0, 40);
    // The browser changes the value in the frame of the wheel event.
    await input.page().waitForTimeout(300);
    await expect(input).toHaveValue('7');
    expect(await holdsFocus(input)).toBe(true);
    await expect(input).toBeEditable();
  }

  test('scrolls the task form and keeps the interval', async ({ page }) => {
    await openPanel(page);
    const panel = page.locator('home-keeper-panel').first();
    await panel.locator('#add-btn').click();
    const interval = panel.locator('#hk-task-form ha-selector-number input').first();
    await expect(interval).toBeVisible();
    const scroller = panel.locator('.hk-drawer-sticky');
    await interval.scrollIntoViewIfNeeded();
    const before = await scroller.evaluate((el) => el.scrollTop);
    await wheelOver(interval);
    await expect
      .poll(() => scroller.evaluate((el) => el.scrollTop), { message: 'the form must scroll' })
      .toBeGreaterThan(before);
  });

  test('keeps the interval in the form of the card', async ({ page }) => {
    const card = await openCardDashboard(page);
    await card.locator('#hk-add').click();
    const interval = card.locator('.hk-form ha-selector-number input').first();
    await interval.scrollIntoViewIfNeeded();
    await wheelOver(interval);
  });
});
