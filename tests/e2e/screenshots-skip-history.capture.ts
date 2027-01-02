/**
 * One-off screenshot capture of skipped rows in a task's history, at both widths. Not
 * part of the e2e suite (the filename is not *.spec.ts). Run with:
 *   SHOT_TAG=after SHOT_DIR=../../docs/images npx playwright test \
 *     --config=screenshots-skip-history.config.ts
 */
import { expect, test } from '@playwright/test';
import { callService, createTask, daysFromNow, deleteTask } from './tests/helpers';
import { docShot } from './shots';
import { PHONE } from './viewports';

test('capture skipped rows in the history', async ({ page }) => {
  const id = await createTask({ name: 'Water the plants', interval: 7, unit: 'days' });
  const entry = { task_id: id };
  try {
    await callService('home_keeper', 'complete_task', { ...entry, completed_at: daysFromNow(-24) });
    await callService('home_keeper', 'skip_task', { ...entry, note: 'Rain all week' });
    await page.goto(`/home-keeper/tasks/${id}/history`, { waitUntil: 'domcontentloaded' });
    const panel = page.locator('home-keeper-panel').first();
    const rows = panel.locator('.hk-hist-list li');
    await expect(rows).toHaveCount(2, { timeout: 45_000 });
    const ts = await panel.locator('.hk-hist-skip-del').getAttribute('data-ts');
    await callService('home_keeper', 'move_skip', { ...entry, old_ts: ts, new_ts: daysFromNow(-17) });
    await callService('home_keeper', 'complete_task', { ...entry, completed_at: daysFromNow(-10) });
    await callService('home_keeper', 'skip_task', entry);
    await expect(rows).toHaveCount(4, { timeout: 15_000 });
    await expect(panel.locator('.hk-hist-is-skip')).toHaveCount(2);
    await page.waitForTimeout(400);
    await docShot(page, 'skip-history');
    await page.setViewportSize(PHONE);
    await page.waitForTimeout(400);
    await docShot(page, 'skip-history-mobile');
  } finally {
    await deleteTask(id);
  }
});
