/**
 * One-off screenshot capture for the default snooze length (#664), not part of the e2e
 * suite (the filename is not *.spec.ts). Run with:
 *   SHOT_DIR=../../docs/images npx playwright test \
 *     --config=screenshots-default-snooze.config.ts
 *
 * Three shots for each width: the select in Settings, the snooze dialog that opens on
 * the chosen length, and the form of a notification that uses the default.
 */
import { expect, test, type Page } from '@playwright/test';
import { callService, createTask, deleteTask } from './tests/helpers';
import { docShot } from './shots';
import { PHONE } from './viewports';

let taskId = '';

test.beforeAll(async () => {
  taskId = await createTask({ name: 'Water the herbs', interval: 3, unit: 'days' });
  await callService('home_keeper', 'set_options', {
    default_snooze_hours: 24,
    notifications: [
      {
        id: 'shot-default-snooze',
        name: 'Evening walk',
        profile_id: null,
        targets: [],
        actions: ['complete', 'snooze'],
        snooze_hours: null,
        style: 'walk',
        channel: '',
        urgency: 'normal',
        icon: '',
        color: '',
        auto: { overdue: false, due_soon: false },
      },
    ],
  });
});

test.afterAll(async () => {
  await deleteTask(taskId);
  // The seed fixture holds no notification, so an empty list is the original state.
  await callService('home_keeper', 'set_options', {
    default_snooze_hours: null,
    notifications: [],
  });
});

async function shoot(page: Page, phone: boolean): Promise<void> {
  const panel = page.locator('home-keeper-panel').first();

  await page.goto('/home-keeper/settings/skipsnooze', { waitUntil: 'domcontentloaded' });
  const settings = panel.locator('#hk-settings-skipsnooze');
  await expect(settings.locator('ha-select')).toBeVisible({ timeout: 45_000 });
  await page.waitForTimeout(800);
  await docShot(page, phone ? '664-panel-mobile-default-snooze' : '664-panel-default-snooze', {
    element: settings,
  });

  await page.goto(`/home-keeper/tasks/${taskId}`, { waitUntil: 'domcontentloaded' });
  const caret = panel.locator('.hk-detail-actions .hk-split-caret');
  await expect(caret).toBeVisible({ timeout: 45_000 });
  await caret.click();
  await panel.locator('.hk-detail-actions .hk-defer-snooze').click();
  await expect(panel.locator('ha-dialog[open] .hk-snooze-hint')).toBeVisible();
  await page.waitForTimeout(800);
  await docShot(page, phone ? '664b-panel-mobile-snooze-dialog' : '664b-panel-snooze-dialog');

  await page.goto('/home-keeper/settings/notifications', { waitUntil: 'domcontentloaded' });
  const row = panel.locator('#hk-notifications .hk-item-card').first();
  await expect(row).toBeVisible({ timeout: 45_000 });
  await row.locator('> .hk-item-header').click();
  const field = row.locator('ha-selector-select').filter({ hasText: 'Snooze length' });
  await expect(field).toBeVisible({ timeout: 20_000 });
  await field.evaluate((el) => el.scrollIntoView({ block: 'center' }));
  await page.waitForTimeout(800);
  await docShot(
    page,
    phone ? '664c-panel-mobile-notification-snooze' : '664c-panel-notification-snooze',
  );
}

test('capture the default snooze length', async ({ page }) => {
  await shoot(page, false);
});

test('capture the default snooze length on a phone', async ({ page }) => {
  await page.setViewportSize(PHONE);
  await shoot(page, true);
});
