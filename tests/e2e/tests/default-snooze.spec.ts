import { test, expect, type Locator, type Page } from '@playwright/test';
import {
  callService,
  chooseMenuItem,
  createTask,
  deleteTask,
  openCardDashboard,
  trackPanelErrors,
} from './helpers';

const selectValue = (select: Locator): Promise<string> =>
  select.evaluate((el) => String((el as HTMLInputElement).value ?? ''));

/** Open the list of a select. The help text is a part of `ha-select`, so a click on the
 *  centre can hit the text and not the field on a phone. */
const openSelect = (select: Locator): Promise<void> => select.click({ position: { x: 40, y: 28 } });

/** Open the Snooze section of Settings, and return its card. */
async function gotoCard(page: Page): Promise<Locator> {
  await page.goto('/home-keeper/settings/skipsnooze', { waitUntil: 'domcontentloaded' });
  const card = page.locator('home-keeper-panel').first().locator('#hk-settings-skipsnooze');
  await expect(card.locator('ha-select')).toBeVisible({ timeout: 45_000 });
  return card;
}

/** The length select of the open snooze dialog. */
const dialogSelect = (scope: Page | Locator): Locator =>
  scope.locator('ha-dialog[open] ha-selector-select').first().locator('ha-select');

/**
 * The default snooze length (#664).
 *
 * `defer.test.js` pins which length wins. This proves that a choice in Settings gets to
 * the real dialog of the panel and of the card.
 */
test.describe('Home Keeper — default snooze length', { tag: '@responsive' }, () => {
  let taskId: string | undefined;

  test.afterEach(async () => {
    // Put the default back, so no other spec sees a length.
    await callService('home_keeper', 'set_options', { default_snooze_hours: null });
    await deleteTask(taskId);
    taskId = undefined;
  });

  test('a choice in Settings opens the panel dialog on that length', async ({ page }) => {
    const errors = trackPanelErrors(page);
    taskId = await createTask({ name: 'E2E default snooze', interval: 1, unit: 'days' });

    const card = await gotoCard(page);
    const select = card.locator('ha-select');
    await expect.poll(() => selectValue(select)).toBe('default');
    await openSelect(select);
    await page.getByRole('menuitem', { name: '4 hours', exact: true }).first().click();
    await expect(card.locator('.hk-save-status.saved')).toBeVisible({ timeout: 30_000 });

    // A new load of the page reads the stored value.
    const again = await gotoCard(page);
    await expect.poll(() => selectValue(again.locator('ha-select'))).toBe('4');

    await page.goto(`/home-keeper/tasks/${taskId}`, { waitUntil: 'domcontentloaded' });
    const panel = page.locator('home-keeper-panel').first();
    const caret = panel.locator('.hk-detail-actions .hk-split-caret');
    await expect(caret).toBeVisible({ timeout: 45_000 });
    await caret.click();
    await panel.locator('.hk-detail-actions .hk-defer-snooze').click();
    await expect(panel.locator('ha-dialog[open] .hk-snooze-hint')).toBeVisible();
    await expect.poll(() => selectValue(dialogSelect(panel))).toBe('4h');

    expect(errors, `panel errors:\n${errors.join('\n')}`).toHaveLength(0);
  });

  test('the card dialog opens on the default length', async ({ page }) => {
    await callService('home_keeper', 'set_options', { default_snooze_hours: 24 });
    taskId = await createTask({ name: 'E2E default snooze card', interval: 1, unit: 'days' });

    const card = await openCardDashboard(page);
    const snooze = card.locator(`.hk-defer-snooze[data-id="${taskId}"]`);
    await expect(snooze).toBeVisible({ timeout: 40_000 });
    await snooze.click();
    await expect(page.locator('ha-dialog[open] .hk-snooze-hint').first()).toBeVisible();
    await expect.poll(() => selectValue(dialogSelect(page))).toBe('1d');
  });

  test('a notification with a length of its own can go back to the default', async ({ page }) => {
    await callService('home_keeper', 'set_options', {
      notifications: [
        { id: 'e2e-snooze', name: 'E2E snooze', profile_id: null, targets: [], snooze_hours: 24 },
      ],
    });
    const openField = async (): Promise<Locator> => {
      await page.goto('/home-keeper/settings/notifications', { waitUntil: 'domcontentloaded' });
      const section = page.locator('home-keeper-panel').first().locator('#hk-notifications');
      const row = section.locator('.hk-item-card').filter({ hasText: 'E2E snooze' });
      await expect(row).toBeVisible({ timeout: 45_000 });
      await row.locator('> .hk-item-header').click();
      return row.locator('ha-selector-select').filter({ hasText: 'Snooze length' });
    };
    try {
      const select = (await openField()).locator('ha-select');
      await expect.poll(() => selectValue(select)).toBe('24');
      await openSelect(select);
      await chooseMenuItem(page, 'Default length');
      await expect(
        page.locator('home-keeper-panel .hk-save-status.saved').first(),
      ).toBeVisible({ timeout: 30_000 });

      const again = (await openField()).locator('ha-select');
      await expect.poll(() => selectValue(again)).toBe('default');
    } finally {
      await callService('home_keeper', 'set_options', { notifications: [] });
    }
  });

  test('a cleared select shows the standard lengths, and the field needs Allow snooze', async ({
    page,
  }) => {
    await callService('home_keeper', 'set_options', { default_snooze_hours: 72 });
    try {
      const card = await gotoCard(page);
      const select = card.locator('ha-select');
      await expect.poll(() => selectValue(select)).toBe('72');

      // Off hides the field and keeps the length. On shows it again.
      const allow = card.locator('ha-selector-boolean').first().locator('ha-switch');
      await allow.click();
      await expect(select).toHaveCount(0);
      await allow.click();
      await expect.poll(() => selectValue(select)).toBe('72');

      await card.locator('ha-selector-select ha-icon-button, ha-selector-select [slot="end"]').first().click();
      await expect.poll(() => selectValue(select)).toBe('default');
      await expect(select).toContainText('Standard lengths');
      const again = await gotoCard(page);
      await expect.poll(() => selectValue(again.locator('ha-select'))).toBe('default');
    } finally {
      await callService('home_keeper', 'set_options', { allow_snooze: true });
    }
  });

  test('a length that is not in the list stays selected', async ({ page }) => {
    await callService('home_keeper', 'set_options', { default_snooze_hours: 72 });
    const card = await gotoCard(page);
    await expect.poll(() => selectValue(card.locator('ha-select'))).toBe('72');
  });
});
