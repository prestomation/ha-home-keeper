import { test, expect, type Page } from '@playwright/test';
import { callService, deleteTask, listTasks, trackPanelErrors } from './helpers';
import { importBinTask } from '../bin-task';

/**
 * Skip if late (#280) through the real panel: the switch, the time and the line with
 * the real dates on the task form, the "If late" row and the reason in the history.
 * `tests/component/test_skip_if_late.py` covers the skip itself, because only that tier
 * can move the clock.
 */

async function openTask(page: Page, id: string, tab = '') {
  await page.goto(`/home-keeper/tasks/${id}${tab}`, { waitUntil: 'domcontentloaded' });
  const panel = page.locator('home-keeper-panel').first();
  await panel.waitFor({ state: 'attached', timeout: 45_000 });
  return panel;
}

const skipIfLate = async (id: string) => (await listTasks()).find((t) => t.id === id)?.skip_if_late;

test.describe('Home Keeper panel — Skip if late', { tag: '@responsive' }, () => {
  let taskId: string | undefined;

  test.beforeEach(async () => {
    taskId = await importBinTask(`Take the bin out ${Date.now()}`);
  });

  test.afterEach(async () => {
    await deleteTask(taskId);
    taskId = undefined;
  });

  test('the switch shows the time and the real dates, and saves', async ({ page }) => {
    const errors = trackPanelErrors(page);
    const id = taskId!;
    const panel = await openTask(page, id);
    await panel.locator('.d-edit').click();
    const toggle = panel.locator('#hk-task-form-skip-late ha-switch');
    await expect(toggle).toBeVisible();
    await expect(panel.locator('#hk-task-form-skip-late-at')).toHaveCount(0);

    await toggle.click();
    await expect(panel.locator('#hk-task-form-skip-late-at ha-selector-time')).toBeVisible();
    const line = panel.locator('#hk-skip-late-next');
    await expect(line).toHaveText(
      /^The first 9:00\sAM after the due time\. Next: due Wed, .*7:00\sPM, skipped Thu, .*9:00\sAM\.$/,
      { timeout: 10_000 },
    );
    await panel.locator('#f-save').click();
    await expect(panel.locator('#hk-form')).toHaveCount(0, { timeout: 10_000 });
    expect(await skipIfLate(id)).toEqual({ at: '09:00' });
    await expect(panel.locator('#hk-if-late .v')).toHaveText(/^Skipped .*9:00\sAM$/);

    // Off again: the time, the line and the row go away.
    await panel.locator('.d-edit').click();
    await toggle.click();
    await expect(line).toHaveCount(0);
    await panel.locator('#f-save').click();
    await expect(panel.locator('#hk-form')).toHaveCount(0, { timeout: 10_000 });
    expect(await skipIfLate(id)).toBeUndefined();
    await expect(panel.locator('#hk-if-late')).toHaveCount(0);
    expect(errors, `panel errors:\n${errors.join('\n')}`).toHaveLength(0);
  });

  test('the switch shows only for a fixed schedule', async ({ page }) => {
    await callService('home_keeper', 'update_task', {
      task_id: taskId,
      recurrence_type: 'floating',
      interval: 1,
      unit: 'weeks',
    });
    const panel = await openTask(page, taskId!);
    await panel.locator('.d-edit').click();
    await expect(panel.locator('#hk-task-form-season')).toBeVisible();
    await expect(panel.locator('#hk-task-form-skip-late')).toHaveCount(0);
  });

  test('the history says why a date was skipped', async ({ page }) => {
    const panel = await openTask(page, taskId!, '/history');
    const skip = panel.locator('.hk-hist-is-skip');
    await expect(skip).toHaveCount(1);
    await expect(skip).toContainText(/Not done by 9:00\sAM/);
  });
});
