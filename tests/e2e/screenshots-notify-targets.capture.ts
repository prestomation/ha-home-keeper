/**
 * One-off screenshot capture for the notification "Recipients" picker (#521) — not part of
 * the e2e suite (the filename is not *.spec.ts). Run with:
 *   SHOT_DIR=../../docs/images npx playwright test \
 *     --config=screenshots-notify-targets.config.ts
 *
 * The picker lists `persistent_notification` next to the phones, so a user without a
 * phone can choose it. The fixture's `mobile_app_test` service is the phone in the shot.
 */
import { expect, test } from '@playwright/test';
import { callService, openPanel } from './tests/helpers';
import { docShot } from './shots';
import { PHONE } from './viewports';

let savedProfiles: unknown[] = [];

test.beforeAll(async () => {
  savedProfiles = (await callService('home_keeper', 'list_profiles', {}, true)).profiles ?? [];
  await callService('home_keeper', 'set_options', {
    profiles: [
      {
        id: 'shot-targets-profile',
        name: 'My chores',
        filter: { status: 'all' },
      },
    ],
    notifications: [
      {
        id: 'shot-targets-notify',
        name: 'Walk my chores',
        profile_id: 'shot-targets-profile',
        targets: [],
        actions: ['complete', 'snooze', 'open'],
        snooze_hours: 24,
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
  // The seed fixture holds no notification, so an empty list is the original state.
  await callService('home_keeper', 'set_options', { profiles: savedProfiles, notifications: [] });
});

test('capture the Recipients picker', async ({ page }) => {
  const open = async () => {
    await openPanel(page);
    await page.goto('/home-keeper/settings/notifications', { waitUntil: 'domcontentloaded' });
    const panel = page.locator('home-keeper-panel').first();
    const card = panel.locator('#hk-notifications');
    await expect(card).toBeVisible({ timeout: 30_000 });
    await card.locator('.hk-item-header').first().click();
    const form = card.locator('.hk-item-body > ha-form').nth(1);
    await expect(form).toBeVisible({ timeout: 20_000 });
    await expect(form).toContainText('Recipients');
    return { card, form };
  };

  const { card, form } = await open();
  await form.getByText('Recipients', { exact: true }).first().click();
  await expect(page.getByText('persistent_notification').first()).toBeVisible({ timeout: 10_000 });
  await page.waitForTimeout(800);
  await docShot(page, '22d-panel-notify-targets');
  await page.keyboard.press('Escape');
  void card;

  await page.setViewportSize(PHONE);
  const phone = await open();
  await phone.form.getByText('Recipients', { exact: true }).first().click();
  await expect(page.getByText('persistent_notification').first()).toBeVisible({ timeout: 10_000 });
  await page.waitForTimeout(800);
  await docShot(page, '22d-panel-mobile-notify-targets');
});
