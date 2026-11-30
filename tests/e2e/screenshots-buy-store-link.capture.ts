/**
 * One-off screenshot capture for the store link on a buy reminder (issue #613) — not
 * part of the e2e suite (the filename is not *.spec.ts). Run with:
 *   SHOT_DIR=../../docs/images npx playwright test \
 *     --config=screenshots-buy-store-link.config.ts
 *
 * A part keeps its store link in `url`. The reminder that asks you to buy the part
 * now shows that link on its task page and on the dashboard card, desktop and phone.
 */
import { expect, test } from '@playwright/test';
import { callService, openCardDashboard, openPanel } from './tests/helpers';
import { docShot, type DocShotOptions } from './shots';
import { PHONE } from './viewports';

/**
 * Draw a red box round *target* for the picture only. The box is not part of the
 * product: it is added to the page just before the shot so a reader sees the link at once.
 */
async function highlight(target: import('@playwright/test').Locator): Promise<void> {
  await target.evaluate((el) => {
    const e = el as HTMLElement;
    e.style.outline = '3px solid #e53935';
    e.style.outlineOffset = '3px';
    e.style.borderRadius = '6px';
  });
}

const ASSET = 'Garage water heater';
/** The part that gets a store link and runs low. */
const WHOLE = 'Anode rod';
const STORE_URL = 'https://shop.example.com/anode-rod';

/**
 * The fields `update_asset` accepts on a part. A part's attached file is upload-only,
 * so echoing a read part back verbatim is rejected for its `file_*` keys — the same
 * whitelist `screenshots.capture.ts` keeps for the same reason.
 */
const WRITABLE = [
  'id',
  'name',
  'part_number',
  'type',
  'vendor',
  'cost',
  'url',
  'notes',
  'replace_interval',
  'replace_unit',
  'last_replaced',
  'stock',
  'reorder_at',
  'stock_unit',
  'consume_quantity',
  'create_buy_task',
  'restock_quantity',
];

/** *part* reduced to what the service will take back. */
function writable(part: Record<string, any>): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  for (const key of WRITABLE) if (part[key] !== undefined && part[key] !== null) out[key] = part[key];
  return out;
}

/** The parts as the committed seed fixture holds them, put back afterwards. */
let assetId = '';
let savedParts: Record<string, unknown>[] = [];

test.beforeAll(async () => {
  const { assets } = await callService('home_keeper', 'list_assets', {}, true);
  const asset = assets.find((a: Record<string, any>) => a.name === ASSET);
  assetId = asset.id;
  savedParts = asset.parts.map(writable);
  const parts = asset.parts.map((p: Record<string, any>) => {
    const out = writable(p);
    if (p.name === WHOLE) {
      Object.assign(out, { create_buy_task: true, reorder_at: 3, stock: 1, url: STORE_URL });
    }
    return out;
  });
  await callService('home_keeper', 'update_asset', { asset_id: assetId, parts });
  await expect
    .poll(
      async () => {
        try {
          const { tasks } = await callService('home_keeper', 'list_tasks', {}, true);
          return tasks.filter((t: Record<string, any>) => t.source?.buy).length;
        } catch {
          return 0;
        }
      },
      { timeout: 60_000, intervals: [1000] },
    )
    .toBeGreaterThanOrEqual(1);
});

test.afterAll(async () => {
  if (assetId) await callService('home_keeper', 'update_asset', { asset_id: assetId, parts: savedParts });
});

test('capture the store link on a buy reminder', async ({ page }) => {
  await openPanel(page);
  const panel = page.locator('home-keeper-panel').first();
  const { tasks } = await callService('home_keeper', 'list_tasks', {}, true);
  const reminder = tasks.find((t: Record<string, any>) => t.source?.buy && t.name.includes(WHOLE));

  // 1. The reminder's own page: the linked part row names the part as a store link.
  const detailFrame = async (): Promise<DocShotOptions> => {
    await page.goto(`/home-keeper/tasks/${reminder.id}`, { waitUntil: 'domcontentloaded' });
    await expect(panel.locator('.hk-detail-actions').first()).toBeVisible({ timeout: 30_000 });
    // The Store row: label, link and host. The red box is added for the picture.
    const storeRow = panel.locator('.hk-detail-row', { hasText: 'Store' });
    await expect(storeRow.locator(`a[href="${STORE_URL}"]`)).toBeVisible();
    await expect(storeRow.locator('.hk-store-host')).toHaveText('shop.example.com');
    await highlight(storeRow);
    await page.waitForTimeout(500);
    return { fullPage: true };
  };
  await docShot(page, '613-panel-buy-store-link', await detailFrame());

  // 2. The dashboard card: a link chip beside the Low stock chip.
  const cardFrame = async (): Promise<DocShotOptions> => {
    await openCardDashboard(page);
    // The "By status" card groups the reminder under Shopping; the first card cuts its list short.
    const row = page.locator('home-keeper-card').nth(1).locator('.hk-row', { hasText: `Buy ${WHOLE}` });
    await row.first().waitFor({ state: 'attached', timeout: 30_000 });
    await row.first().evaluate((el) => el.closest('details')?.setAttribute('open', ''));
    await expect(row.locator(`a[href="${STORE_URL}"]`)).toBeVisible({ timeout: 30_000 });
    const chip = row.locator(`a[href="${STORE_URL}"]`);
    await expect(chip).toContainText('Store: shop.example.com');
    await row.scrollIntoViewIfNeeded();
    await page.waitForTimeout(500);
    // The chip is an inline anchor around the chip element, so box the chip element.
    await highlight(chip.locator('ha-assist-chip'));
    return { element: row };
  };
  await docShot(page, '613b-card-buy-store-link', await cardFrame());

  // Phone width.
  await page.setViewportSize(PHONE);
  await docShot(page, '613c-panel-mobile-buy-store-link', await detailFrame());
  await docShot(page, '613d-card-mobile-buy-store-link', await cardFrame());
});
