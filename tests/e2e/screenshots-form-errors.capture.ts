/**
 * One-off screenshot capture for the small corrections of the forms. It is not part of the
 * e2e suite (the filename is not *.spec.ts). Run with:
 *   SHOT_DIR=../../docs/images npx playwright test \
 *     --config=screenshots-form-errors.config.ts
 *
 * 6 shots for each width: a task with no name, an appliance with no name, an empty sensor
 * form, a completion with no required note, one with no required photo, and the message of
 * Test while automatic sending is off.
 */
import { expect, test, type Page } from '@playwright/test';
import {
  callService,
  chooseHaSelect,
  createTask,
  deleteTask,
  gotoTab,
  openPanel,
} from './tests/helpers';
import { docShot } from './shots';
import { DESKTOP, PHONE } from './viewports';

test.afterAll(async () => {
  await callService('persistent_notification', 'dismiss_all', {});
  // The seed fixture holds no notification, so an empty list is the original state.
  await callService('home_keeper', 'set_options', { notifications: [] });
});

async function capture(page: Page, mobile: boolean): Promise<void> {
  await openPanel(page);
  const panel = page.locator('home-keeper-panel').first();
  const settle = () => page.waitForTimeout(600);

  await panel.locator('#add-btn').click();
  await panel.locator('#f-save').click();
  await expect(panel.locator('#hk-task-form ha-alert')).toBeInViewport();
  await settle();
  await docShot(page, mobile ? 'form-errors-mobile-task' : 'form-errors-task');

  const recurrence = panel.locator('#hk-task-form ha-select').first();
  await chooseHaSelect(recurrence, /sensor/i);
  const target = panel.locator('#hk-task-form ha-selector-number').first();
  await expect(target).toBeVisible();
  // The sentence of the rule is at the foot of the form. The fields load late, so wait first.
  await settle();
  await panel.locator('#hk-task-form').evaluate((el) => el.scrollIntoView({ block: 'end' }));
  await settle();
  await docShot(page, mobile ? 'form-errors-mobile-sensor' : 'form-errors-sensor');
  await panel.locator('#f-cancel').click();

  await gotoTab(panel, 'appliances');
  await panel.locator('#add-btn').click();
  await panel.locator('#a-save').click();
  await expect(panel.locator('#hk-asset-form ha-alert')).toBeInViewport();
  await settle();
  await docShot(page, mobile ? 'form-errors-mobile-appliance' : 'form-errors-appliance');
  await panel.locator('#a-cancel').click();

  const id = await createTask({
    name: 'Service the boiler',
    completion_detail: 'required',
    completion_required_fields: ['note', 'photo'],
  });
  try {
    await gotoTab(panel, 'tasks');
    await panel.locator(`.done-btn[data-id="${id}"]`).click();
    const dialog = panel.locator('ha-dialog[open]');
    await dialog.locator('ha-picture-upload').waitFor();
    await dialog.getByRole('button', { name: 'Mark done' }).click();
    await expect(dialog.locator('ha-form ha-alert')).toBeInViewport();
    await settle();
    await docShot(page, mobile ? 'form-errors-mobile-completion' : 'form-errors-completion');
    await dialog.locator('ha-selector-text textarea').first().fill('Cleaned the burner');
    await dialog.getByRole('button', { name: 'Mark done' }).click();
    await expect(dialog.locator('ha-alert[alert-type="error"]')).toHaveCount(1);
    await settle();
    await docShot(page, mobile ? 'form-errors-mobile-photo' : 'form-errors-photo');
  } finally {
    await deleteTask(id);
  }

  await callService('home_keeper', 'set_options', {
    notifications: [
      {
        id: 'shot-form-errors',
        name: 'Overdue tasks',
        profile_id: 'home_keeper_all_tasks',
        targets: ['persistent_notification'],
        auto: { overdue: false, due_soon: false },
      },
    ],
  });
  await page.goto('/home-keeper/settings/notifications', { waitUntil: 'domcontentloaded' });
  const row = panel.locator('#hk-notifications .hk-item-card').first();
  await row.locator('> .hk-item-header').click();
  await row.locator('.hk-notify-test').click();
  await expect(page.locator('.message')).toContainText('Automatic sending is off.');
  await settle();
  await docShot(page, mobile ? 'form-errors-mobile-test' : 'form-errors-test');
}

test('capture the forms', async ({ page }) => {
  await page.setViewportSize(DESKTOP);
  await capture(page, false);
});

test('capture the forms on a phone', async ({ page }) => {
  await page.setViewportSize(PHONE);
  await capture(page, true);
});
