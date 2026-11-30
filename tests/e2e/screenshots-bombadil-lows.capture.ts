/**
 * One-off screenshot capture for the 4 low-severity fixes that a Bombadil run found.
 * Not part of the e2e suite (the filename is not *.spec.ts). Run with:
 *   SHOT_DIR=../../docs/images npx playwright test \
 *     --config=screenshots-bombadil-lows.config.ts
 *
 * 1. The Edit completion dialog opens with its photo field and no script error.
 * 2. The card gives the keyboard back to Done after its confirmation closes.
 * 3. Undo after the task was deleted says that the task is gone.
 * 4. A failed save in the completion dialog shows inline and in a toast.
 */
import { expect, test, type Locator } from '@playwright/test';
import {
  BLOCKED_SERVICE_WORKER_ERROR,
  callService,
  createTask,
  deleteTask,
  openCardDashboard,
  openPanel,
  openTaskTab,
  trackPanelErrors,
} from './tests/helpers';
import { TASK } from './fixture-ids';
import { PHONE } from './viewports';

const OUT = process.env.SHOT_DIR || '/tmp/hk-shots';

/** A red box round *target* for the picture only. It is not part of the product. */
async function highlight(target: Locator): Promise<void> {
  await target.evaluate((el) => {
    const e = el as HTMLElement;
    e.style.outline = '3px solid #e53935';
    e.style.outlineOffset = '3px';
  });
}

test('capture the Bombadil low fixes', async ({ page }) => {
  const errors = trackPanelErrors(page, [BLOCKED_SERVICE_WORKER_ERROR]);
  const made: string[] = [];
  try {
    // 1. Edit completion dialog, with the photo field.
    const shotEdit = async (path: string) => {
      await openPanel(page);
      const panel = page.locator('home-keeper-panel').first();
      await panel.locator(`.detail-open[data-detail-id="${TASK.fridgeFilter}"]`).click();
      await openTaskTab(panel, 'history');
      await panel.locator('.hk-hist-list li').first().locator('.hk-hist-edit').click();
      const dialog = panel.locator('ha-dialog[open]');
      const upload = dialog.locator('ha-picture-upload');
      await expect(upload).toBeVisible({ timeout: 15_000 });
      await upload.scrollIntoViewIfNeeded();
      await highlight(upload);
      await page.waitForTimeout(600);
      await page.screenshot({ path });
      await dialog.getByRole('button', { name: 'Cancel' }).click();
      await expect(panel.locator('ha-dialog[open]')).toHaveCount(0);
    };

    // 2. Card: the confirmation closed with Escape, and the keyboard is on Done.
    const shotCardFocus = async (path: string) => {
      const card = await openCardDashboard(page);
      const done = card.locator(`.hk-done[data-id="${TASK.doorBattery}"]`);
      await expect(done).toBeVisible();
      await done.focus();
      await done.click();
      await expect(page.locator('.hk-confirm-scrim')).toBeVisible();
      await page.keyboard.press('Escape');
      await expect(page.locator('.hk-confirm-scrim')).toHaveCount(0);
      await expect
        .poll(() =>
          card.evaluate((el) => (el.shadowRoot?.activeElement as HTMLElement | null)?.dataset.id),
        )
        .toBe(TASK.doorBattery);
      await done.scrollIntoViewIfNeeded();
      await page.waitForTimeout(400);
      await card.locator('.hk-row', { hasText: 'Front door sensor' }).first().screenshot({ path });
    };

    // 3. Undo after delete.
    const shotUndoGone = async (path: string) => {
      const id = await createTask({
        name: 'Replace shed lock',
        recurrence_type: 'floating',
        interval: 1,
        unit: 'months',
      });
      made.push(id);
      await openPanel(page);
      const panel = page.locator('home-keeper-panel').first();
      await panel.locator(`.done-btn[data-id="${id}"]`).click();
      const toast = page.locator('ha-toast');
      await expect(toast).toContainText('Replace shed lock is done.');
      await deleteTask(id);
      await toast.getByText('Undo', { exact: true }).click();
      await expect(
        page.locator('ha-toast', { hasText: 'This task was deleted, so there is nothing to undo.' }),
      ).toBeVisible();
      await page.waitForTimeout(500);
      await page.screenshot({ path });
    };

    // 4. Failed save in the completion dialog.
    const shotFailedSave = async (path: string) => {
      const id = await createTask({
        name: 'Clean the grill',
        recurrence_type: 'floating',
        interval: 1,
        unit: 'months',
      });
      made.push(id);
      await callService('home_keeper', 'complete_task', { task_id: id });
      await openPanel(page);
      const panel = page.locator('home-keeper-panel').first();
      await panel.locator(`.detail-open[data-detail-id='${id}']`).click();
      await openTaskTab(panel, 'history');
      await panel.locator('.hk-hist-list li').first().locator('.hk-hist-edit').click();
      const dialog = panel.locator('ha-dialog[open]');
      await expect(dialog.locator('ha-selector-text').first()).toBeVisible({ timeout: 15_000 });
      await deleteTask(id);
      await dialog.getByRole('button', { name: 'Save' }).click();
      await expect(dialog.locator('ha-alert[alert-type="error"]')).toBeVisible();
      await expect(page.locator('ha-toast')).toBeVisible();
      await dialog.locator('ha-alert[alert-type="error"]').scrollIntoViewIfNeeded();
      await page.waitForTimeout(500);
      await page.screenshot({ path });
    };

    await shotEdit(`${OUT}/bl-1-completion-edit-photo.png`);
    await shotCardFocus(`${OUT}/bl-2-card-focus-done.png`);
    await shotUndoGone(`${OUT}/bl-3-undo-task-gone.png`);
    await shotFailedSave(`${OUT}/bl-4-failed-save-toast.png`);

    await page.setViewportSize(PHONE);
    await shotEdit(`${OUT}/bl-1b-mobile-completion-edit-photo.png`);
    await shotCardFocus(`${OUT}/bl-2b-mobile-card-focus-done.png`);
    await shotUndoGone(`${OUT}/bl-3b-mobile-undo-task-gone.png`);
    await shotFailedSave(`${OUT}/bl-4b-mobile-failed-save-toast.png`);
  } finally {
    await Promise.all(made.map(deleteTask));
  }
  expect(errors, `page errors:\n${errors.join('\n')}`).toHaveLength(0);
});
