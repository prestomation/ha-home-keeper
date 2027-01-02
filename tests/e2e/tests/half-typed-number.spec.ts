import { expect, test, type Page } from '@playwright/test';
import { callService } from './helpers';

/**
 * A number that the user still types is not saved when a load ends (#553).
 *
 * A load draws the page again, and that removes the box. Chromium then sends `change` or
 * `focusout` for the box, as if the user had left it. Only a real browser does this.
 */

const APPLIANCE = 'E2E half-typed appliance';
let assetId = '';

const asset = async () => {
  const { assets } = await callService('home_keeper', 'list_assets', {}, true);
  return assets.find((a: { name: string }) => a.name === APPLIANCE);
};
const stock = async (): Promise<number[]> =>
  (await asset()).parts.map((p: { stock: number }) => p.stock);

/** Start a load that waits for `endLoad`, so the test decides what the user does before. */
const startLoad = (page: Page) =>
  page.locator('home-keeper-panel').first().evaluate((el) => {
    const panel = el as unknown as {
      _reload: (...args: unknown[]) => Promise<void>;
      _refresh: () => Promise<void>;
    };
    const load = panel._reload.bind(panel);
    const gate = new Promise<void>((resolve) => {
      (window as unknown as { e2eGo: () => void }).e2eGo = resolve;
    });
    panel._reload = async (...args) => {
      await gate;
      await load(...args);
    };
    (window as unknown as { e2eLoad: Promise<void> }).e2eLoad = panel._refresh();
  });
const endLoad = (page: Page) =>
  page.evaluate(async () => {
    const w = window as unknown as { e2eGo: () => void; e2eLoad: Promise<void> };
    w.e2eGo();
    await w.e2eLoad;
  });

test.describe('A half-typed number (#553)', () => {
  test.beforeEach(async () => {
    await callService('home_keeper', 'add_asset', {
      name: APPLIANCE,
      parts: [
        { name: 'E2E seal', type: 'consumable', stock: 5 },
        { name: 'E2E filter', type: 'consumable', stock: 8 },
      ],
    });
    assetId = (await asset()).id;
  });
  test.afterEach(async () => {
    await callService('home_keeper', 'delete_asset', { asset_id: assetId });
  });

  test('the stock of a part is saved only when the user is done', async ({ page }) => {
    await page.goto(`/home-keeper/appliances/${assetId}/parts`, { waitUntil: 'domcontentloaded' });
    const panel = page.locator('home-keeper-panel').first();
    const boxes = panel.locator('.hk-stock-input');
    await expect(boxes).toHaveCount(2, { timeout: 45_000 });
    await startLoad(page);
    await boxes.nth(0).click();
    await page.keyboard.press('ControlOrMeta+a');
    await page.keyboard.press('1');
    await endLoad(page);
    await page.waitForTimeout(700); // longer than the wait of the panel for a click
    await expect(boxes.nth(0)).toBeFocused();
    expect(await stock()).toEqual([5, 8]);
    await page.keyboard.press('2');
    await page.keyboard.press('Enter');
    await expect.poll(stock).toEqual([12, 8]);
  });

  test('the text that the user selected is replaced, also if a load ends first', async ({ page }) => {
    await page.goto(`/home-keeper/appliances/${assetId}/parts`, { waitUntil: 'domcontentloaded' });
    const box = page.locator('home-keeper-panel').first().locator('.hk-stock-input').first();
    await expect(box).toBeVisible({ timeout: 45_000 });
    await startLoad(page);
    await box.click();
    await page.keyboard.press('ControlOrMeta+a');
    await endLoad(page);
    await page.keyboard.type('12');
    await page.keyboard.press('Enter');
    await expect.poll(stock).toEqual([12, 8]);
  });

  test('an arrow key saves, and the page shows the result at once', async ({ page }) => {
    await page.goto(`/home-keeper/appliances/${assetId}/parts`, { waitUntil: 'domcontentloaded' });
    const panel = page.locator('home-keeper-panel').first();
    const box = panel.locator('.hk-stock-input').first();
    await expect(box).toBeVisible({ timeout: 45_000 });
    await box.click();
    await page.keyboard.press('ControlOrMeta+a');
    await page.keyboard.type('1');
    await page.keyboard.press('Enter');
    await expect.poll(stock).toEqual([1, 8]);
    await box.click();
    await page.keyboard.press('ArrowDown');
    await expect(panel.getByText('Out of stock').first()).toBeVisible();
    await expect(box).toBeFocused();
    expect(await stock()).toEqual([0, 8]);
  });

  test('the click that leaves the box works, also if a load waits to show', async ({ page }) => {
    await page.goto(`/home-keeper/appliances/${assetId}/parts`, { waitUntil: 'domcontentloaded' });
    const panel = page.locator('home-keeper-panel').first();
    const box = panel.locator('.hk-stock-input').first();
    await expect(box).toBeVisible({ timeout: 45_000 });
    await startLoad(page);
    await box.click();
    await endLoad(page);
    await expect(box).toBeFocused();
    // A person holds the button for some time between mouse down and mouse up.
    await panel.locator('.hk-stock-inc').nth(1).click({ delay: 60 });
    await expect.poll(stock).toEqual([5, 9]);
  });

  test('the days of the one-off setting are saved only when the user is done', async ({ page }) => {
    const days = async () =>
      (
        await page.evaluate(() =>
          (
            document.querySelector('home-assistant') as unknown as {
              hass: { callWS: (m: object) => Promise<{ options: Record<string, number> }> };
            }
          ).hass.callWS({ type: 'home_keeper/get_options' }),
        )
      ).options.one_off_retention_days;
    await page.goto('/home-keeper/settings/general', { waitUntil: 'domcontentloaded' });
    const panel = page.locator('home-keeper-panel').first();
    const box = panel.locator('#hk-settings-general').getByRole('spinbutton').first();
    await expect(box).toBeVisible({ timeout: 45_000 });
    const before = await days();
    try {
      await startLoad(page);
      await box.click();
      await page.keyboard.press('ControlOrMeta+a');
      await page.keyboard.press('9');
      await endLoad(page);
      await page.waitForTimeout(700);
      await expect(box).toBeFocused();
      expect(await days()).toBe(before);
      await page.keyboard.press('9');
      await page.keyboard.press('Enter');
      await expect.poll(days).toBe(99);
    } finally {
      await box.fill(String(before));
      await box.press('Enter');
      await expect.poll(days).toBe(before);
    }
  });
});
