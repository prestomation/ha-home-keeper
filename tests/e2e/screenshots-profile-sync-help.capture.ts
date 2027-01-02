/**
 * The help text under "Treat removed items as completed" in the Sync to a to-do list
 * group of a profile, at desktop and phone width.
 *
 * Run from tests/e2e:
 *   SHOT_DIR=../../docs/images \
 *     npx playwright test --config=screenshots-profile-sync-help.config.ts
 */
import { expect, test } from '@playwright/test';
import { docShot } from './shots';
import { callService, openPanel, openSettingsSection } from './tests/helpers';
import { PHONE } from './viewports';

const PROFILE = {
  id: 'shot_sync',
  name: 'My chores',
  filter: { status: 'overdue', labels: [], areas: [], devices: [] },
  sync: { entity_id: 'todo.family_chores', two_way: true, vanish_as_completed: true },
};

test('capture the help text of the sync options', async ({ page }) => {
  await callService('home_keeper', 'set_options', { profiles: [PROFILE] });
  try {
    const panel = page.locator('home-keeper-panel').first();
    const row = panel.locator('#hk-profiles .hk-item-card').filter({ hasText: 'My chores' }).first();
    const openGroup = async () => {
      await openPanel(page);
      await openSettingsSection(panel, 'profiles');
      const header = row.locator('> .hk-item-header');
      if ((await header.getAttribute('aria-expanded')) !== 'true') await header.click();
      const group = row.locator('.hk-sync-group');
      await expect(group).toContainText('For a list that hides completed items.');
      await page.waitForTimeout(700);
      return group;
    };
    await docShot(page, '47e-panel-profile-sync-help', { element: await openGroup() });
    await page.setViewportSize(PHONE);
    await docShot(page, '47f-panel-mobile-profile-sync-help', { element: await openGroup() });
  } finally {
    await callService('home_keeper', 'set_options', { profiles: [] });
  }
});
