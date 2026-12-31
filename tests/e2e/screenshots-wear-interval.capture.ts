/**
 * One-off screenshot capture of a wear part with a cleared interval — not part of the
 * e2e suite (the filename is not *.spec.ts). Run with:
 *   SHOT_DIR=../../docs/images npx playwright test \
 *     --config=screenshots-wear-interval.config.ts
 *
 * The task page shows the banner that names the field to set, and the Parts overview
 * shows no due date for the part. Desktop and phone.
 */
import { expect, test } from '@playwright/test';
import { PART, TASK } from './fixture-ids';
import { docShot, type DocShotOptions } from './shots';
import { callService, openPanel } from './tests/helpers';
import { PHONE } from './viewports';
import { readHeaterParts, withoutInterval, writeHeaterParts } from './wear-interval';

let saved: Record<string, unknown>[] = [];

test.beforeAll(async () => {
  saved = await readHeaterParts();
  await callService('home_keeper', 'update_task', {
    task_id: TASK.anode,
    notes: 'Turn off the gas first.\n\n- [ ] 27 mm socket\n- [ ] Thread tape',
  });
  await writeHeaterParts(withoutInterval(saved));
});

test.afterAll(async () => {
  if (saved.length) await writeHeaterParts(saved);
});

test('capture a cleared interval', async ({ page }) => {
  await openPanel(page);
  const panel = page.locator('home-keeper-panel').first();

  const taskFrame = async (): Promise<DocShotOptions> => {
    await page.goto(`/home-keeper/tasks/${TASK.anode}`, { waitUntil: 'domcontentloaded' });
    await expect(panel.locator('.hk-paused-part')).toBeVisible({ timeout: 30_000 });
    await page.waitForTimeout(600);
    return { fullPage: true };
  };
  const partsFrame = async (): Promise<DocShotOptions> => {
    await page.goto('/home-keeper/appliances/parts', { waitUntil: 'domcontentloaded' });
    const row = panel.locator(`[data-part-row="${PART.anode}"]`);
    await expect(row).toBeVisible({ timeout: 30_000 });
    await row.evaluate((el) => el.scrollIntoView({ block: 'center' }));
    await page.waitForTimeout(600);
    return {};
  };

  await docShot(page, 'wear-1-interval-cleared', await taskFrame());
  await docShot(page, 'wear-2-parts-no-date', await partsFrame());
  await page.setViewportSize(PHONE);
  await docShot(page, 'wear-1b-mobile-interval-cleared', await taskFrame());
  await docShot(page, 'wear-2b-mobile-parts-no-date', await partsFrame());
});
