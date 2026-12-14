/** Throwaway capture for the #664 options page. Not committed to main. */
import { test, expect, type Page } from '@playwright/test';
import { centre, docShot, drawerFrame } from './shots';
import { callService, createTask, deleteTask, openCardDashboard, openPanel, openSettingsSection } from './tests/helpers';
import { DESKTOP, PHONE } from './viewports';

let idB = '';
async function seed(): Promise<string> {
  await callService('home_keeper', 'set_options', {
    profiles: [],
    notifications: [
      {
        id: 'n664', name: 'Walk my chores', profile_id: null, targets: [],
        actions: ['complete', 'snooze', 'open'], snooze_hours: 72, style: 'walk',
        channel: '', urgency: 'normal', icon: 'mdi:broom', color: '#43a047',
        auto: { overdue: true, due_soon: false },
      },
    ],
  });
  idB = await createTask({ name: 'Clean dryer vent', rrule: 'FREQ=MONTHLY;BYMONTHDAY=1', anchor: new Date(Date.now() - 86_400_000).toISOString() });
  return createTask({ name: 'Replace water filter', rrule: 'FREQ=MONTHLY;BYMONTHDAY=1', anchor: new Date(Date.now() - 86_400_000).toISOString(), snooze_hours: 168 });
}

async function shots(page: Page, id: string, phone: boolean): Promise<void> {
  const sfx = phone ? '-mobile' : '';
  // 1 snooze dialog on the card: opens on the fixed one-week choice.
  const card = await openCardDashboard(page);
  const sn = card.locator(`.hk-defer-snooze[data-id="${idB}"]`);
  await sn.scrollIntoViewIfNeeded();
  await sn.click();
  const dlg = page.locator('ha-dialog[open]').first();
  await expect(dlg.locator('.hk-snooze-hint, .hk-moved-badge').first()).toBeVisible({ timeout: 15_000 });
  await page.waitForTimeout(600);
  await docShot(page, `664${sfx}-card-snooze-dialog`);
  await page.keyboard.press('Escape');
  // 2 settings general (throwaway field)
  await openPanel(page);
  const panel = page.locator('home-keeper-panel').first();
  await openSettingsSection(panel, 'skipsnooze' as any);
  const f = panel.getByText('Default snooze length').locator('visible=true').first();
  await expect(f).toBeVisible({ timeout: 15_000 });
  await centre(f);
  await page.waitForTimeout(500);
  await docShot(page, `664${sfx}-settings-default`);
  // 3 notification editor
  await openSettingsSection(panel, 'notifications');
  for (const h of await panel.locator('#hk-notifications .hk-item-header').all()) await h.click();
  const nf = panel.locator('#hk-notifications').getByText('Snooze buttons').locator('visible=true').first();
  await expect(nf).toBeVisible({ timeout: 15_000 });
  await centre(nf);
  await page.waitForTimeout(600);
  await docShot(page, `664${sfx}-notification-form`);
  // 4 task form
  await page.goto(`/home-keeper/tasks/${id}`, { waitUntil: 'domcontentloaded' });
  await expect(panel.locator('.d-edit')).toBeVisible({ timeout: 45_000 });
  await panel.locator('.d-edit').click();
  const tf = panel.getByText('Snooze length').locator('visible=true').first();
  await expect(tf).toBeVisible({ timeout: 15_000 });
  await centre(tf);
  await page.waitForTimeout(500);
  await docShot(page, `664${sfx}-task-form`, await drawerFrame(page));
}

test('664 shots', async ({ page }) => {
  test.setTimeout(300_000);
  const id = await seed();
  try {
    await page.setViewportSize(DESKTOP);
    await shots(page, id, false);
    await page.setViewportSize(PHONE);
    await shots(page, id, true);
  } finally {
    await deleteTask(id);
    await deleteTask(idB);
  }
});
