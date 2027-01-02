/**
 * Screenshot capture for Automatic skip (#280). Not part of the e2e suite (the filename is
 * not *.spec.ts). Run from tests/e2e:
 *   SHOT_DIR=../../docs/images npx playwright test --config=screenshots-automatic-skip.config.ts
 *
 * It imports a bin task with a history and photographs, at desktop and phone width:
 *  51d/51e. The task form: the switch on, the time, and the line with the real dates.
 *  51f/51g. The task page with the "Automatic skip" row.
 *  51h/51i. The history with a date that the clock skipped.
 *
 * The task is deleted at the end, so the fixture is untouched for any later capture.
 */
import { test, expect, type Page } from '@playwright/test';
import { importBinTask } from './bin-task';
import { centre, docShot, drawerFrame } from './shots';
import { deleteTask, openPanel } from './tests/helpers';
import { DESKTOP, PHONE } from './viewports';

async function shots(page: Page, id: string, phone: boolean): Promise<void> {
  const panel = page.locator('home-keeper-panel').first();
  await page.goto(`/home-keeper/tasks/${id}`, { waitUntil: 'domcontentloaded' });
  await expect(panel.locator('#hk-automatic-skip .v')).toContainText('2027', { timeout: 45_000 });
  await page.mouse.move(0, 0);
  await page.waitForTimeout(600);
  await docShot(page, phone ? '51g-panel-mobile-automatic-skip-task' : '51f-panel-automatic-skip-task');

  await panel.locator('.d-edit').click();
  await expect(panel.locator('#hk-automatic-skip-next')).toBeVisible({ timeout: 15_000 });
  await centre(panel.locator('#hk-task-form-automatic-skip-at'));
  await page.waitForTimeout(500);
  await docShot(
    page,
    phone ? '51e-panel-mobile-automatic-skip' : '51d-panel-automatic-skip',
    await drawerFrame(page),
  );
  await panel.locator('#f-cancel').click();

  await page.goto(`/home-keeper/tasks/${id}/history`, { waitUntil: 'domcontentloaded' });
  await expect(panel.locator('.hk-hist-is-skip')).toContainText('Not done by', { timeout: 45_000 });
  await page.waitForTimeout(600);
  await docShot(
    page,
    phone ? '51i-panel-mobile-automatic-skip-history' : '51h-panel-automatic-skip-history',
  );
}

test('capture Automatic skip', async ({ page }) => {
  test.setTimeout(240_000);
  await openPanel(page);
  const id = await importBinTask('Take the bin out', '09:00');
  try {
    await page.setViewportSize(DESKTOP);
    await shots(page, id, false);
    await page.setViewportSize(PHONE);
    await shots(page, id, true);
  } finally {
    await page.setViewportSize(DESKTOP);
    await deleteTask(id);
  }
});
