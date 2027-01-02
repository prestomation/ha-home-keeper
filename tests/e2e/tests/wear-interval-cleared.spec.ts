import { expect, test } from '@playwright/test';
import { PART, TASK } from '../fixture-ids';
import { anodeTask, readHeaterParts, withoutInterval, writeHeaterParts } from '../wear-interval';
import { callService, openPanel } from './helpers';

/**
 * A wear part whose interval is cleared keeps its task, switched off. The task page says
 * which field turns it on again, because Home Keeper refuses Enable on such a task.
 */
const NOTES = 'Turn off the gas first';

test.describe('Home Keeper panel — a cleared replacement interval', () => {
  let saved: Record<string, unknown>[] = [];
  let notes = '';

  test.beforeEach(async () => {
    saved = await readHeaterParts();
    notes = (await anodeTask())?.notes ?? '';
    await callService('home_keeper', 'update_task', { task_id: TASK.anode, notes: NOTES });
  });

  test.afterEach(async () => {
    await writeHeaterParts(saved);
    await callService('home_keeper', 'update_task', { task_id: TASK.anode, notes });
  });

  test('keeps the task and its notes, and says how to turn it on @responsive', async ({ page }) => {
    await writeHeaterParts(withoutInterval(saved));
    await openPanel(page);
    await page.goto(`/home-keeper/tasks/${TASK.anode}`, { waitUntil: 'domcontentloaded' });
    const panel = page.locator('home-keeper-panel').first();
    await expect(panel.locator('.hk-paused-part')).toContainText('Replacement interval', {
      timeout: 30_000,
    });
    await expect(panel.locator('.d-enable')).toHaveCount(0);

    await page.goto('/home-keeper/appliances/parts', { waitUntil: 'domcontentloaded' });
    const next = panel.locator(`[data-part-row="${PART.anode}"] .hk-pt-next`);
    await expect(next).toContainText('–', { timeout: 30_000 });

    await writeHeaterParts(saved);
    const task = await anodeTask();
    expect(task?.enabled).toBe(true);
    expect(task?.notes).toBe(NOTES);
    await page.goto(`/home-keeper/tasks/${TASK.anode}`, { waitUntil: 'domcontentloaded' });
    await expect(panel.locator('.hk-detail-title')).toBeVisible({ timeout: 30_000 });
    await expect(panel.locator('.hk-paused-part')).toHaveCount(0);
  });
});
