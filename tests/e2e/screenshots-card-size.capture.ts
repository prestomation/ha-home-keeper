import { test, expect, Locator, Page } from '@playwright/test';
import { openCardDashboard } from './tests/helpers';
import { PHONE } from './viewports';

/**
 * Capture the card size limits: the height limit, the Show more button, and the 2 new
 * fields of the card editor, at desktop and phone width. Run via:
 *   SHOT_DIR=../../docs/images npx playwright test \
 *     screenshots-card-size.capture.ts --config=screenshots-card-size.config.ts
 */
const OUT = process.env.SHOT_DIR || '/tmp/home-keeper-shots';

type ConfigurableCard = HTMLElement & { setConfig(config: Record<string, unknown>): void };

const LIMITED = {
  type: 'custom:home-keeper-card',
  title: 'Home maintenance',
  max_items: 2,
  max_height: 640,
};

/** Photograph the card at its own size, from its top. */
async function shotCard(page: Page, card: Locator, path: string): Promise<void> {
  await page.evaluate(() => window.scrollTo(0, 0));
  await card.scrollIntoViewIfNeeded();
  const box = await card.locator('ha-card').first().boundingBox();
  if (!box) throw new Error(`no bounding box for ${path}`);
  await page.screenshot({ path, clip: box });
}

async function setConfig(card: Locator, config: Record<string, unknown>): Promise<void> {
  await card.evaluate((el: ConfigurableCard, c) => el.setConfig(c), config);
}

/** Photograph the 3 size fields of the editor: Max tasks shown, Max height, Min height. */
async function shotEditorFields(page: Page, path: string): Promise<void> {
  const fields = page.locator('#hk-shot-editor ha-selector-number');
  await fields.nth(2).scrollIntoViewIfNeeded();
  const first = await fields.nth(2).boundingBox();
  const last = await fields.nth(4).boundingBox();
  const frame = await page.locator('#hk-shot-editor').boundingBox();
  if (!first || !last || !frame) throw new Error(`no editor boxes for ${path}`);
  const top = Math.max(frame.y, first.y - 16);
  await page.screenshot({
    path,
    clip: { x: frame.x, y: top, width: frame.width, height: last.y + last.height + 16 - top },
  });
}

/** Open the card editor in a frame over the page, and wait for its form. */
async function openEditor(page: Page): Promise<Locator> {
  await page.evaluate((config) => {
    const hass = (document.querySelector('home-assistant') as unknown as { hass: unknown }).hass;
    const ed = document.createElement('home-keeper-card-editor') as HTMLElement & {
      setConfig: (c: unknown) => void;
      hass: unknown;
    };
    ed.id = 'hk-shot-editor';
    ed.style.cssText =
      'position:fixed;left:0;top:0;width:100%;max-width:520px;height:100vh;overflow:auto;z-index:99999;background:var(--card-background-color,#fff)';
    document.body.appendChild(ed);
    ed.setConfig(config);
    ed.hass = hass;
  }, LIMITED);
  const form = page.locator('#hk-shot-editor ha-form').first();
  await expect(form).toBeVisible();
  // The number fields are, in order: collapse_above, horizon_days, max_items, max_height,
  // min_height. The label is a property of the field, not a text node.
  const field = page.locator('#hk-shot-editor ha-selector-number').nth(3);
  await expect(field).toBeAttached();
  expect(await field.evaluate((el: any) => el.label)).toBe('Max height (px, 0 = no limit)');
  await field.scrollIntoViewIfNeeded();
  await expect(field).toBeVisible();
  return page.locator('#hk-shot-editor');
}

test('card size limits at desktop and phone width', async ({ page }) => {
  test.setTimeout(150_000);
  const card = await openCardDashboard(page);

  // 1. A limited card: 2 rows and a Show more button, in a card that stops at 640 px.
  await setConfig(card, LIMITED);
  await expect(card.locator('.hk-row')).toHaveCount(2);
  await expect(card.locator('button.hk-more-btn')).toBeVisible();
  await shotCard(page, card, `${OUT}/card-size-limit.png`);

  // 2. After Show more: the next rows are in place and the first new row has focus.
  await card.locator('button.hk-more-btn').click();
  await expect(card.locator('.hk-row').nth(2)).toBeFocused();
  await card.locator('.hk-row').nth(2).scrollIntoViewIfNeeded();
  await shotCard(page, card, `${OUT}/card-size-show-more.png`);
  await setConfig(card, LIMITED);

  // 3. The 2 new editor fields.
  await openEditor(page);
  await shotEditorFields(page, `${OUT}/card-size-editor.png`);
  await page.evaluate(() => document.getElementById('hk-shot-editor')?.remove());

  // 4. The same on a phone. Last in the file, since it changes the viewport.
  await page.setViewportSize(PHONE);
  const mobile = await openCardDashboard(page);
  await setConfig(mobile, LIMITED);
  await expect(mobile.locator('button.hk-more-btn')).toBeVisible();
  const box = await mobile.locator('button.hk-more-btn').boundingBox();
  expect(box!.height).toBeGreaterThanOrEqual(44);
  await shotCard(page, mobile, `${OUT}/card-size-limit-mobile.png`);
  await mobile.locator('button.hk-more-btn').click();
  await expect(mobile.locator('.hk-row').nth(2)).toBeFocused();
  await shotCard(page, mobile, `${OUT}/card-size-show-more-mobile.png`);
  await setConfig(mobile, LIMITED);
  await openEditor(page);
  await shotEditorFields(page, `${OUT}/card-size-editor-mobile.png`);
});
