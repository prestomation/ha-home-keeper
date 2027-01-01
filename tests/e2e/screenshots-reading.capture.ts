/**
 * Screenshot capture of a meter reading on a completion (#598) — not part of the e2e
 * suite (the filename is not *.spec.ts). Run with:
 *   SHOT_DIR=../../docs/images npx playwright test --config=screenshots-reading.config.ts
 *
 * The link in the Done dialog, the box with the unit, the unit in the task form, and the
 * history. Desktop and phone. The task is made here and deleted after.
 */
import { expect, test, type Locator, type Page } from '@playwright/test';
import { centre, docShot, drawerFrame } from './shots';
import { callService, createTask, daysFromNow, deleteTask, openPanel } from './tests/helpers';
import { PHONE } from './viewports';

async function captureReadings(page: Page, panel: Locator, phone: boolean): Promise<void> {
  const id = await createTask({
    name: 'Car service inspection',
    recurrence_type: 'floating',
    interval: 12,
    unit: 'months',
  });
  try {
    await page.goto(`/home-keeper/tasks/${id}`, { waitUntil: 'domcontentloaded' });
    const caret = panel.locator('.hk-detail-actions .hk-split-caret');
    const dialog = panel.locator('ha-dialog[open]');
    await caret.click();
    await panel.locator('.hk-detail-actions .hk-defer-details').click();
    await expect(dialog.locator('ha-picture-upload')).toBeVisible({ timeout: 15_000 });
    await expect(dialog.locator('.hk-add-reading')).toBeVisible();
    await page.waitForTimeout(600);
    await docShot(page, phone ? '110h-panel-mobile-reading-link' : '110g-panel-reading-link');
    await page.keyboard.press('Escape');
    await expect(dialog).toHaveCount(0, { timeout: 10_000 });

    await callService('home_keeper', 'update_task', {
      task_id: id,
      completion_detail: 'optional',
      reading_unit: 'km',
    });
    for (const [days, reading, note] of [
      [760, 41880, 'Oil and oil filter'],
      [390, 56410, 'Oil, oil filter and cabin filter'],
      [25, 71271, 'Oil, oil filter and brake fluid'],
    ] as const) {
      await callService('home_keeper', 'complete_task', {
        task_id: id,
        completed_at: daysFromNow(-days),
        reading,
        note,
      });
    }
    await page.goto(`/home-keeper/tasks/${id}/history`, { waitUntil: 'domcontentloaded' });
    await expect(panel.locator('.hk-hist-list li').first()).toContainText('71,271 km');
    await page.mouse.move(0, 0);
    await page.waitForTimeout(600);
    await docShot(
      page,
      phone ? '110f-panel-mobile-reading-history' : '110c-panel-reading-history',
    );

    // The task asks for details now, so Done opens the dialog.
    await panel.locator('.hk-detail-actions').getByRole('button', { name: 'Done' }).click();
    await expect(dialog.locator('ha-picture-upload')).toBeVisible({ timeout: 15_000 });
    const box = dialog.locator('.hk-reading-form input');
    await box.fill('85640');
    await centre(box);
    await page.waitForTimeout(600);
    await docShot(page, phone ? '110d-panel-mobile-reading-dialog' : '110-panel-reading-dialog');
    await page.keyboard.press('Escape');
    await expect(dialog).toHaveCount(0, { timeout: 10_000 });

    await panel.locator('.d-edit').click();
    const unit = panel
      .locator('#hk-task-form ha-selector-text')
      .filter({ hasText: 'Reading unit' });
    await expect(unit.locator('input')).toHaveValue('km');
    await centre(unit);
    await page.waitForTimeout(600);
    await docShot(
      page,
      phone ? '110e-panel-mobile-reading-unit' : '110b-panel-reading-unit',
      await drawerFrame(page),
    );
    await panel.locator('#f-cancel').click();
    await expect(panel.locator('#hk-form')).toHaveCount(0, { timeout: 10_000 });
  } finally {
    await deleteTask(id);
  }
}

test('capture the meter readings', async ({ page }) => {
  await openPanel(page);
  const panel = page.locator('home-keeper-panel').first();
  await captureReadings(page, panel, false);
  await page.setViewportSize(PHONE);
  await captureReadings(page, panel, true);
});
