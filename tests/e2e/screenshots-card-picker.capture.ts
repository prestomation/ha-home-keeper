import { test, expect, Page } from '@playwright/test';
import { callService, deleteTask, listTasks } from './tests/helpers';
import { withDashboard } from './tests/temp-dashboard';
import { docShot } from './shots';
import { PHONE } from './viewports';

/**
 * Capture the Home Assistant card picker with the Home Keeper Tasks card in it, in a
 * home with many tasks (#524). Run via:
 *   SHOT_DIR=../../docs/images SHOT_TAG=before npx playwright test \
 *     --config=screenshots-card-picker.config.ts
 */
const COUNT = Number(process.env.TASK_COUNT || 200);
const DASH = 'hk-picker';

/** Open the card picker on the edit dashboard, search for the card and shoot the dialog. */
async function shootPicker(page: Page, phone: boolean): Promise<void> {
  await page.goto(`/${DASH}/0`, { waitUntil: 'domcontentloaded' });
  if ((page.viewportSize()?.width ?? 1280) < 700) {
    // On a phone the Edit button sits in the overflow menu at the top right.
    await page.locator('hui-root').waitFor({ state: 'attached', timeout: 30_000 });
    await page.waitForTimeout(2000);
    const width = page.viewportSize()!.width;
    await page.mouse.click(width - 28, 28);
    await page.getByText(/edit dashboard/i).first().click({ timeout: 15_000 });
  } else {
    await page.locator('hui-root ha-icon-button').last().click({ timeout: 30_000 });
  }
  await page.getByText(/add card/i).first().click({ timeout: 15_000 });
  await page.getByText('By card', { exact: true }).first().click({ timeout: 15_000 });
  const started = Date.now();
  await page.getByPlaceholder(/search cards/i).first().fill('Home Keeper');
  const card = page.locator('hui-card-picker home-keeper-card').first();
  await expect(card.locator('.hk-row').first()).toBeVisible({ timeout: 120_000 });
  const ms = Date.now() - started;
  const rows = await card.locator('.hk-row').count();
  const height = await card.evaluate((el) => Math.round(el.getBoundingClientRect().height));
  // Scroll to the end of the card, so the shot shows where the preview stops.
  await card.locator('.hk-row, .hk-more').last().scrollIntoViewIfNeeded();
  await page.waitForTimeout(1500);
  const file = await docShot(
    page,
    phone ? '524b-card-picker-mobile' : '524-card-picker',
  );
  console.log(`PICKER ${file}: ${rows} rows, card ${height}px high, ready in ${ms} ms`);
}

test('card picker preview with many tasks', async ({ page }) => {
  test.setTimeout(600_000);
  const made: string[] = [];
  try {
    for (let i = 0; i < COUNT; i++) {
      const r = await callService(
        'home_keeper',
        'add_task',
        { name: `Picker task ${i + 1}`, recurrence_type: 'floating', interval: 1, unit: 'months' },
        true,
      );
      made.push(r.task_id);
    }
    const views = [{ title: 'Picker', cards: [{ type: 'markdown', content: 'Hello' }] }];
    await withDashboard(page, DASH, views, async () => {
      await shootPicker(page, false);
      await page.setViewportSize(PHONE);
      await shootPicker(page, true);
    });
  } finally {
    await Promise.all(made.map(deleteTask));
  }
  expect((await listTasks()).length).toBeGreaterThan(0);
});
