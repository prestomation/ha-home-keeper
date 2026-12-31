/**
 * Capture the choice "Buy tasks" and the buy task fields of the Sync group of a profile,
 * and the profile "Shopping", at desktop and phone width.
 *
 * Run (Home Assistant up with the panel built):
 *   SHOT_DIR=../../docs/images npx playwright test \
 *     --config=screenshots-profile-buy-tasks.config.ts
 */
import { test } from '@playwright/test';
import { callService, openBuyProfile } from './tests/helpers';
import { docShot } from './shots';
import { DESKTOP, PHONE } from './viewports';

const profile = (id: string, name: string, buy_tasks: string) => ({
  id,
  name,
  filter: { status: 'all', labels: [], areas: [], devices: [], buy_tasks },
  sync: { entity_id: 'todo.family_chores', include_buy_tasks: true },
});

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
      const included = await openBuyProfile(page, panel, 'Family chores');
      await page.waitForTimeout(800);
      await docShot(page, phone ? 'profile-buy-tasks-include-mobile' : 'profile-buy-tasks-include', {
        element: included,
      });
      const only = await openBuyProfile(page, panel, 'Things to buy');
      await page.waitForTimeout(800);
      await docShot(page, phone ? 'profile-buy-tasks-only-mobile' : 'profile-buy-tasks-only', {
        element: only,
      });
      const shopping = await openBuyProfile(page, panel, 'Shopping');
      await page.waitForTimeout(800);
      await docShot(page, phone ? 'shopping-profile-mobile' : 'shopping-profile', {
        element: shopping,
      });
    }
  } finally {
    await callService('home_keeper', 'set_options', { profiles: [], shopping_list_entity: '' });
  }
});
