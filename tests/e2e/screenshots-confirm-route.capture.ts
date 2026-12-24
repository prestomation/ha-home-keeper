/**
 * One-off screenshot capture for Back with the delete question open. Not part of the
 * e2e suite (the filename is not *.spec.ts). Run with:
 *   SHOT_DIR=../../docs/images npx playwright test \
 *     --config=screenshots-confirm-route.config.ts
 *
 * The first shot is the question on a task's history. The second is the task before it,
 * after Back: the question is gone and the Back button has the keyboard.
 */
import { expect, test, type Page } from '@playwright/test';
import { callService, createTask, deleteTask } from './tests/helpers';
import { docShot } from './shots';
import { PHONE } from './viewports';

async function moveTo(page: Page, path: string): Promise<void> {
  await page.evaluate((p) => {
    window.history.pushState(null, '', p);
    window.dispatchEvent(new CustomEvent('location-changed', { detail: { replace: false } }));
  }, path);
}

test('capture Back with the delete question open', async ({ page }) => {
  const first = await createTask({ name: 'Change car oil', interval: 90, unit: 'days' });
  const second = await createTask({ name: 'Rotate tires', interval: 180, unit: 'days' });
  try {
    await callService('home_keeper', 'complete_task', { task_id: first, note: 'Synthetic oil' });
    const shot = async (mobile: boolean) => {
      await page.goto(`/home-keeper/tasks/${second}`, { waitUntil: 'domcontentloaded' });
      const panel = page.locator('home-keeper-panel').first();
      await expect(panel.locator('#back-btn')).toBeVisible({ timeout: 45_000 });
      await moveTo(page, `/home-keeper/tasks/${first}/history`);
      await expect(panel.locator('.hk-hist-list li')).toHaveCount(1, { timeout: 15_000 });
      await panel.locator('.hk-hist-del').click();
      await expect(page.locator('.hk-confirm-scrim')).toBeVisible();
      await page.waitForTimeout(300);
      await docShot(page, mobile ? 'confirm-route-mobile-open' : 'confirm-route-open');
      await page.goBack();
      await expect(page.locator('.hk-confirm-scrim')).toHaveCount(0);
      await page.waitForTimeout(300);
      await docShot(page, mobile ? 'confirm-route-mobile-back' : 'confirm-route-back');
    };
    await shot(false);
    await page.setViewportSize(PHONE);
    await shot(true);
  } finally {
    await deleteTask(first);
    await deleteTask(second);
  }
});
