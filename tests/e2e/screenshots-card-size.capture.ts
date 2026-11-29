import { test, expect, Locator, Page } from '@playwright/test';
import { openCardDashboard } from './tests/helpers';
import { PHONE } from './viewports';

/**
 * Capture the row limit with its Show more button, and the card in a Sections view, at
 * desktop and phone width. Run via:
 *   SHOT_DIR=../../docs/images npx playwright test \
 *     screenshots-card-size.capture.ts --config=screenshots-card-size.config.ts
 */
const OUT = process.env.SHOT_DIR || '/tmp/home-keeper-shots';
const SECTIONS_DASH = 'hk-sections-shot';

type ConfigurableCard = HTMLElement & { setConfig(config: Record<string, unknown>): void };

const LIMITED = { type: 'custom:home-keeper-card', title: 'Home maintenance', max_items: 2 };

/** Photograph the card at its own size, from its top. */
async function shotCard(page: Page, card: Locator, path: string): Promise<void> {
  await page.evaluate(() => window.scrollTo(0, 0));
  await card.scrollIntoViewIfNeeded();
  const box = await card.locator('ha-card').first().boundingBox();
  if (!box) throw new Error(`no bounding box for ${path}`);
  await page.screenshot({ path, clip: box });
}

/**
 * Photograph the top of a card: its header and the first *rows* rows, cut at a row
 * boundary. A card with every task is far taller than the screen.
 */
async function shotCardTop(page: Page, card: Locator, path: string, rows: number): Promise<void> {
  // No scrollIntoView: it puts the card under the sticky header of Home Assistant.
  await page.evaluate(() => window.scrollTo(0, 0));
  const frame = await card.locator('ha-card').first().boundingBox();
  const last = await card.locator('.hk-row').nth(rows - 1).boundingBox();
  if (!frame || !last) throw new Error(`no bounding box for ${path}`);
  const bottom = Math.min(last.y + last.height + 4, frame.y + frame.height);
  await page.screenshot({ path, clip: { ...frame, height: bottom - frame.y } });
}

async function setConfig(card: Locator, config: Record<string, unknown>): Promise<void> {
  await card.evaluate((el: ConfigurableCard, c) => el.setConfig(c), config);
}

async function ws(page: Page, msg: Record<string, unknown>): Promise<any> {
  return page.evaluate(
    (m) => (document.querySelector('home-assistant') as any).hass.callWS(m),
    msg,
  );
}

/** Make a Sections dashboard with one card in a small grid cell, open it, and shoot it. */
async function shootSections(page: Page, file: string): Promise<void> {
  const list: Array<{ url_path: string; id: string }> = await ws(page, {
    type: 'lovelace/dashboards/list',
  });
  let dash = list.find((d) => d.url_path === SECTIONS_DASH);
  if (!dash) {
    dash = await ws(page, {
      type: 'lovelace/dashboards/create',
      url_path: SECTIONS_DASH,
      mode: 'storage',
      title: 'Sections',
      require_admin: true,
      show_in_sidebar: false,
    });
  }
  try {
    await ws(page, {
      type: 'lovelace/config/save',
      url_path: SECTIONS_DASH,
      config: {
        views: [
          {
            type: 'sections',
            title: 'Sections',
            max_columns: 1,
            sections: [
              {
                type: 'grid',
                cards: [
                  {
                    type: 'custom:home-keeper-card',
                    title: 'Home maintenance',
                    grid_options: { columns: 12, rows: 5 },
                  },
                ],
              },
            ],
          },
        ],
      },
    });
    await page.goto(`/${SECTIONS_DASH}/0`, { waitUntil: 'domcontentloaded' });
    const card = page.locator('home-keeper-card').first();
    await expect(card.locator('.hk-row').first()).toBeVisible({ timeout: 45_000 });
    await expect(page.locator('hui-sections-view')).toHaveCount(1);
    // Scroll the list inside the card, so the shot shows that the list moves and the header stays.
    await card.locator('.hk-body').evaluate((el) => el.scrollTo({ top: 260 }));
    await page.waitForTimeout(400);
    await shotCard(page, card, file);
  } finally {
    if (dash) await ws(page, { type: 'lovelace/dashboards/delete', dashboard_id: dash.id });
  }
}

test('row limit, Show more and a Sections view at desktop and phone width', async ({ page }) => {
  test.setTimeout(180_000);
  const card = await openCardDashboard(page);

  // 1. A limited card: 2 rows and a Show more button.
  await setConfig(card, LIMITED);
  await expect(card.locator('.hk-row')).toHaveCount(2);
  await expect(card.locator('button.hk-more-btn')).toBeVisible();
  await shotCard(page, card, `${OUT}/card-size-more.png`);

  // 2. After Show more: the next rows are in place and the first new row has focus.
  await card.locator('button.hk-more-btn').click();
  await expect(card.locator('.hk-row').nth(2)).toBeFocused();
  await shotCardTop(page, card, `${OUT}/card-size-after-more.png`, 3);
  await setConfig(card, LIMITED);

  // 3. The card in a small cell of a Sections view: the list scrolls inside the card.
  await shootSections(page, `${OUT}/card-size-sections.png`);

  // 4. The same on a phone. Last in the file, since it changes the viewport.
  await page.setViewportSize(PHONE);
  const mobile = await openCardDashboard(page);
  await setConfig(mobile, LIMITED);
  await expect(mobile.locator('button.hk-more-btn')).toBeVisible();
  const box = await mobile.locator('button.hk-more-btn').boundingBox();
  expect(box!.height).toBeGreaterThanOrEqual(44);
  await shotCard(page, mobile, `${OUT}/card-size-more-mobile.png`);
  await mobile.locator('button.hk-more-btn').click();
  await expect(mobile.locator('.hk-row').nth(2)).toBeFocused();
  await shotCardTop(page, mobile, `${OUT}/card-size-after-more-mobile.png`, 3);
  await setConfig(mobile, LIMITED);
  await shootSections(page, `${OUT}/card-size-sections-mobile.png`);
});
