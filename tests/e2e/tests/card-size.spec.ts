import { test, expect, Locator, Page } from '@playwright/test';
import { openCardDashboard } from './helpers';

type ConfigurableCard = HTMLElement & { setConfig(config: Record<string, unknown>): void };

/** Give the card a new config. A `setConfig` call redraws it, as Home Assistant does. */
async function setConfig(card: Locator, config: Record<string, unknown>): Promise<void> {
  await card.evaluate(
    (el: ConfigurableCard, c) => el.setConfig({ type: 'custom:home-keeper-card', ...c }),
    config,
  );
}

/** Call a websocket command through the page, as the logged-in test user. */
async function ws(page: Page, msg: Record<string, unknown>): Promise<any> {
  return page.evaluate(
    (m) => (document.querySelector('home-assistant') as any).hass.callWS(m),
    msg,
  );
}

const SECTIONS_DASH = 'hk-sections-e2e';

test.describe('Home Keeper card — row limit and Show more @responsive', () => {
  test('Show more reveals the next rows in place and moves focus to the first new row', async ({
    page,
  }) => {
    const card = await openCardDashboard(page);
    await setConfig(card, { title: 'Home maintenance', max_items: 3 });
    const rows = card.locator('.hk-row');
    await expect(rows).toHaveCount(3);
    const button = card.locator('button.hk-more-btn');
    await expect(button).toBeVisible();
    await expect(button).toHaveText(/^Show \d+ more \(\d+ left\)$/);
    const box = await button.boundingBox();
    expect(box!.height).toBeGreaterThanOrEqual(44);
    const before = await page.url();
    await button.click();
    expect(page.url()).toBe(before);
    await expect(rows).toHaveCount(13);
    await expect(card.locator('.hk-row').nth(3)).toBeFocused();
    await expect(card.locator('[aria-live="polite"]')).toHaveText('Tasks added: 10');
  });

  test('a keyboard press on Show more works', async ({ page }) => {
    const card = await openCardDashboard(page);
    await setConfig(card, { title: 'Home maintenance', max_items: 3 });
    const button = card.locator('button.hk-more-btn');
    await button.focus();
    await page.keyboard.press('Enter');
    await expect(card.locator('.hk-row')).toHaveCount(13);
  });

  test('a card without max_items shows every task and no button', async ({ page }) => {
    const card = await openCardDashboard(page);
    await setConfig(card, { title: 'Home maintenance' });
    await expect(card.locator('button.hk-more-btn')).toHaveCount(0);
    expect(await card.locator('.hk-row').count()).toBeGreaterThan(13);
  });
});

test.describe('Home Keeper card — the height that the host gives @responsive', () => {
  test('in a masonry view the card keeps its natural height', async ({ page }) => {
    const card = await openCardDashboard(page);
    await setConfig(card, { title: 'Home maintenance', max_items: 8 });
    const height = await card.locator('ha-card').evaluate((el) => el.getBoundingClientRect().height);
    // 8 rows are well over 300 px, and nothing inside the card caps the height.
    expect(height).toBeGreaterThan(300);
    const body = card.locator('.hk-body');
    const sizes = await body.evaluate((el) => ({ client: el.clientHeight, scroll: el.scrollHeight }));
    expect(sizes.scroll).toBeLessThanOrEqual(sizes.client + 1);
  });

  test('a host with a fixed height makes the list scroll inside the card', async ({ page }) => {
    const card = await openCardDashboard(page);
    await setConfig(card, { title: 'Home maintenance' });
    await card.evaluate((el) => {
      (el as HTMLElement).style.height = '320px';
    });
    const cardHeight = await card.locator('ha-card').evaluate((el) => el.getBoundingClientRect().height);
    expect(cardHeight).toBeLessThanOrEqual(321);
    const body = card.locator('.hk-body');
    const sizes = await body.evaluate((el) => ({
      client: el.clientHeight,
      scroll: el.scrollHeight,
      top: (el.getBoundingClientRect().top),
    }));
    expect(sizes.client).toBeGreaterThan(0);
    expect(sizes.scroll).toBeGreaterThan(sizes.client);
    // The list scrolls, and the header stays.
    await body.evaluate((el) => el.scrollTo({ top: 400 }));
    await expect.poll(() => body.evaluate((el) => el.scrollTop)).toBeGreaterThan(0);
    await expect(card.locator('.hk-head')).toBeVisible();
    const headBox = await card.locator('.hk-head').boundingBox();
    expect(headBox!.height).toBeGreaterThan(0);
  });

  test('in a Sections view the card fills its grid cell and the list scrolls inside it', async ({
    page,
  }) => {
    await openCardDashboard(page);
    const dashboards: Array<{ url_path: string; id: string }> = await ws(page, {
      type: 'lovelace/dashboards/list',
    });
    let created = dashboards.find((d) => d.url_path === SECTIONS_DASH);
    if (!created) {
      created = await ws(page, {
        type: 'lovelace/dashboards/create',
        url_path: SECTIONS_DASH,
        mode: 'storage',
        title: 'Sections e2e',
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
                      grid_options: { columns: 12, rows: 4 },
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
      // This is a real Sections view, not a masonry view.
      await expect(page.locator('hui-sections-view')).toHaveCount(1);
      const cardHeight = await card.locator('ha-card').evaluate((el) => el.getBoundingClientRect().height);
      // 4 grid rows are about 4 x 56 px and 3 gaps of 8 px. The seeded list is far taller.
      expect(cardHeight).toBeGreaterThan(100);
      expect(cardHeight).toBeLessThan(400);
      const body = card.locator('.hk-body');
      const sizes = await body.evaluate((el) => ({ client: el.clientHeight, scroll: el.scrollHeight }));
      expect(sizes.client).toBeGreaterThan(0);
      expect(sizes.scroll).toBeGreaterThan(sizes.client);
      await body.evaluate((el) => el.scrollTo({ top: 300 }));
      await expect.poll(() => body.evaluate((el) => el.scrollTop)).toBeGreaterThan(0);
      // The add form still opens in the small card and its host scrolls.
      await card.locator('#hk-add').click();
      await expect(card.locator('.hk-form')).toBeVisible();
      const formHost = await card.locator('#hk-form-host').evaluate((el) => ({
        overflowY: getComputedStyle(el).overflowY,
        client: el.clientHeight,
        scroll: el.scrollHeight,
      }));
      expect(formHost.overflowY).toBe('auto');
      expect(formHost.scroll).toBeGreaterThanOrEqual(formHost.client);
      const cardAfter = await card.locator('ha-card').evaluate((el) => el.getBoundingClientRect().height);
      expect(cardAfter).toBeLessThan(400);
    } finally {
      if (created) await ws(page, { type: 'lovelace/dashboards/delete', dashboard_id: created.id });
    }
  });
});
