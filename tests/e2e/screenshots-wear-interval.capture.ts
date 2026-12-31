/**
 * One-off screenshot capture of a wear part with a cleared interval — not part of the
 * e2e suite (the filename is not *.spec.ts). Run with:
 *   SHOT_DIR=../../docs/images npx playwright test \
 *     --config=screenshots-wear-interval.config.ts
 *
 * The task page shows the banner that names the field to set, and the Parts overview
 * shows no due date for the part. The task list holds the task in its Disabled section,
 * and the appliance page lists it as disabled. Desktop and phone.
 */
import { expect, test } from '@playwright/test';
import { ASSET, PART, TASK } from './fixture-ids';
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

  const listFrame = async (): Promise<DocShotOptions> => {
    await page.goto('/home-keeper/tasks', { waitUntil: 'domcontentloaded' });
    await expect(panel.locator('.detail-open').first()).toBeVisible({ timeout: 30_000 });
    // The browser remembers the filter. On a phone the pills are behind Filters, so
    // the desktop shot, which comes first, selects All for both.
    const all = panel.locator('.hk-seg[data-seg="filter"] .hk-seg-btn[data-seg-val="all"]');
    if (await all.isVisible()) await all.click();
    const group = panel.locator('details.hk-group[data-group-key="status:disabled"]');
    await expect(group).toBeVisible({ timeout: 30_000 });
    if (!(await group.evaluate((el) => (el as HTMLDetailsElement).open))) {
      await group.locator('summary').click();
    }
    const row = group.locator(`.detail-open[data-detail-id="${TASK.anode}"]`).first();
    await row.evaluate((el) => el.scrollIntoView({ block: 'center' }));
    await page.waitForTimeout(600);
    return {};
  };
  const applianceFrame = async (): Promise<DocShotOptions> => {
    await page.goto(`/home-keeper/appliances/${ASSET.waterHeater}`, {
      waitUntil: 'domcontentloaded',
    });
    await expect(panel.getByText('Anode rod').first()).toBeVisible({ timeout: 30_000 });
    await page.waitForTimeout(600);
    return { fullPage: true };
  };

  await docShot(page, 'wear-1-interval-cleared', await taskFrame());
  await docShot(page, 'wear-2-parts-no-date', await partsFrame());
  await docShot(page, 'wear-3-list-disabled', await listFrame());
  await docShot(page, 'wear-4-appliance', await applianceFrame());
  await page.setViewportSize(PHONE);
  await docShot(page, 'wear-1b-mobile-interval-cleared', await taskFrame());
  await docShot(page, 'wear-2b-mobile-parts-no-date', await partsFrame());
  await docShot(page, 'wear-3b-mobile-list-disabled', await listFrame());
  await docShot(page, 'wear-4b-mobile-appliance', await applianceFrame());
});
