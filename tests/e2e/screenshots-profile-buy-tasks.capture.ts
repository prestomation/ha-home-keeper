/**
 * Capture the choice "Buy tasks" and the buy task fields of the Sync group of a profile,
 * and the text choices of the Shopping list setting, at desktop and phone width.
 *
 * Run (Home Assistant up with the panel built):
 *   SHOT_DIR=../../docs/images npx playwright test \
 *     --config=screenshots-profile-buy-tasks.config.ts
 */
import { test, expect, Locator, Page } from '@playwright/test';
import { callService, openPanel, openSettingsSection } from './tests/helpers';
import { docShot } from './shots';
import { DESKTOP, PHONE } from './viewports';

const profile = (id: string, name: string, buy_tasks: string) => ({
  id,
  name,
  filter: { status: 'all', labels: [], areas: [], devices: [], buy_tasks },
  sync: { entity_id: 'todo.family_chores', include_buy_tasks: true },
});

/** Open the row of the profile *name* on a fresh Settings page. */
async function openRow(page: Page, panel: Locator, name: string): Promise<Locator> {
  await openPanel(page);
  await openSettingsSection(panel, 'profiles');
  const header = panel
    .locator('#hk-profiles .hk-item-card > .hk-item-header')
    .filter({ has: page.locator('.hk-item-name', { hasText: name }) });
  const row = header.locator('..');
  await expect(async () => {
    if ((await header.getAttribute('aria-expanded')) !== 'true') await header.click();
    await expect(row.getByText('Text for buy tasks')).toBeVisible({ timeout: 2_000 });
  }).toPass({ timeout: 30_000 });
  await page.waitForTimeout(800);
  return row;
}

test('capture buy tasks in a profile', async ({ page }) => {
  test.setTimeout(240_000);
  await callService('home_keeper', 'set_options', {
    profiles: [
      profile('shot_include', 'Family chores', 'include'),
      profile('shot_only', 'Things to buy', 'only'),
    ],
    shopping_list_entity: 'todo.shopping_list',
  });
  try {
    for (const phone of [false, true]) {
      // Tall, so that 1 shot holds the whole profile.
      await page.setViewportSize({ ...(phone ? PHONE : DESKTOP), height: phone ? 2600 : 1900 });
      const panel = page.locator('home-keeper-panel').first();
      const included = await openRow(page, panel, 'Family chores');
      await docShot(page, phone ? 'profile-buy-tasks-include-mobile' : 'profile-buy-tasks-include', {
        element: included,
      });
      const only = await openRow(page, panel, 'Things to buy');
      await docShot(page, phone ? 'profile-buy-tasks-only-mobile' : 'profile-buy-tasks-only', {
        element: only,
      });
      await openPanel(page);
      await openSettingsSection(panel, 'shopping');
      const shopping = panel.locator('#hk-settings-shopping');
      await expect(shopping.getByText('Fabric softener', { exact: true })).toBeVisible();
      await page.waitForTimeout(800);
      await docShot(page, phone ? 'profile-buy-tasks-setting-mobile' : 'profile-buy-tasks-setting', {
        element: shopping,
      });
    }
  } finally {
    await callService('home_keeper', 'set_options', { profiles: [], shopping_list_entity: '' });
  }
});
