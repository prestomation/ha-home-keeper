/**
 * Capture the built-in profile "All tasks" and the switch "Include use tasks", at desktop
 * and phone width: Settings, the notification picker, the Tasks filter and the card editor.
 *
 * Run (Home Assistant up with the panel built):
 *   SHOT_DIR=../../docs/images npx playwright test \
 *     --config=screenshots-built-in-profile.config.ts
 */
import { test, expect, Locator, Page } from '@playwright/test';
import {
  callService,
  openCardDashboard,
  openListFilters,
  openPanel,
  openSettingsSection,
} from './tests/helpers';
import { docShot } from './shots';
import { DESKTOP, PHONE } from './viewports';

const MINE = {
  id: 'shot_mine',
  name: 'My chores',
  filter: { status: 'overdue', labels: [], areas: [], devices: [], include_use_tasks: true },
};
const NOTIFY = {
  id: 'shot_notify',
  name: 'Walk my chores',
  profile_id: 'home_keeper_all_tasks',
  targets: [],
  actions: ['complete'],
  style: 'walk',
  snooze_hours: 24,
  channel: '',
  urgency: 'normal',
  auto: { overdue: false, due_soon: false },
};

const openCard = async (row: Locator): Promise<void> => {
  const header = row.locator('> .hk-item-header');
  if ((await header.getAttribute('aria-expanded')) !== 'true') await header.click();
  await expect(row.locator('> .hk-item-body')).toBeVisible();
};

/** Mount the card editor with the built-in profile selected. */
async function mountEditor(page: Page): Promise<Locator> {
  await openCardDashboard(page);
  await page.evaluate(() => {
    const ha = document.querySelector('home-assistant') as any;
    const ed = document.createElement('home-keeper-card-editor') as any;
    ed.id = 'hk-shot-editor';
    ed.style.cssText =
      'position:fixed;left:0;top:0;width:100%;max-width:520px;height:100vh;overflow:auto;' +
      'z-index:99999;background:var(--card-background-color,#fff)';
    document.body.appendChild(ed);
    ed.setConfig({ type: 'custom:home-keeper-card', profile: 'home_keeper_all_tasks' });
    ed.hass = ha.hass;
  });
  const editor = page.locator('#hk-shot-editor');
  await expect(editor).toContainText('All tasks', { timeout: 15_000 });
  return editor;
}

test('capture the built-in profile', async ({ page }) => {
  test.setTimeout(240_000);
  await callService('home_keeper', 'set_options', {
    profiles: [MINE],
    notifications: [NOTIFY],
  });
  try {
    for (const phone of [false, true]) {
      // Tall, so that 1 shot holds the whole section.
      await page.setViewportSize({ ...(phone ? PHONE : DESKTOP), height: phone ? 2400 : 1900 });
      const panel = page.locator('home-keeper-panel').first();

      await openPanel(page);
      await openSettingsSection(panel, 'profiles');
      const profiles = panel.locator('#hk-profiles');
      await openCard(profiles.locator('.hk-item-card').first());
      await openCard(profiles.locator('.hk-item-card').filter({ hasText: 'My chores' }).first());
      await expect(profiles).toContainText('Include use tasks');
      await page.waitForTimeout(800);
      await docShot(page, phone ? 'built-in-profile-settings-mobile' : 'built-in-profile-settings', {
        element: profiles,
      });

      await openPanel(page);
      await openSettingsSection(panel, 'notifications');
      const notification = panel.locator('#hk-notifications .hk-item-card').first();
      await openCard(notification);
      await expect(notification).toContainText('All tasks');
      await page.waitForTimeout(800);
      await docShot(page, phone ? 'built-in-profile-notify-mobile' : 'built-in-profile-notify', {
        element: notification,
      });

      await page.setViewportSize(phone ? PHONE : DESKTOP);
      await openPanel(page);
      await openListFilters(panel);
      const picker = panel.locator('select[data-profile-filter]');
      await expect(picker).toBeVisible();
      await picker.selectOption('home_keeper_all_tasks');
      await expect(panel.locator('.hk-card-row').first()).toBeVisible();
      await page.waitForTimeout(800);
      await docShot(page, phone ? 'built-in-profile-filter-mobile' : 'built-in-profile-filter');

      const editor = await mountEditor(page);
      await page.waitForTimeout(800);
      await docShot(page, phone ? 'built-in-profile-card-mobile' : 'built-in-profile-card', {
        element: editor,
      });
    }
  } finally {
    await callService('home_keeper', 'set_options', { profiles: [], notifications: [] });
  }
});
