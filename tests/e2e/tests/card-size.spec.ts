import { test, expect, Locator } from '@playwright/test';
import { openCardDashboard } from './helpers';

type ConfigurableCard = HTMLElement & { setConfig(config: Record<string, unknown>): void };

/** Give the card a new config. A `setConfig` call redraws it, as Home Assistant does. */
async function setConfig(card: Locator, config: Record<string, unknown>): Promise<void> {
  await card.evaluate(
    (el: ConfigurableCard, c) => el.setConfig({ type: 'custom:home-keeper-card', ...c }),
    config,
  );
}

test.describe('Home Keeper card — size limits @responsive', () => {
  test('max_height stops the card, and the list scrolls inside it', async ({ page }) => {
    const card = await openCardDashboard(page);
    await setConfig(card, { title: 'Home maintenance', max_height: 300 });
    const body = card.locator('.hk-body');
    await expect(body).toHaveAttribute('tabindex', '0');
    await expect(body).toHaveAttribute('role', 'region');
    const cardHeight = await card
      .locator('ha-card')
      .evaluate((el) => el.getBoundingClientRect().height);
    expect(cardHeight).toBeLessThanOrEqual(300);
    const inner = await body.evaluate((el) => ({
      client: el.clientHeight,
      scroll: el.scrollHeight,
      overscroll: getComputedStyle(el).overscrollBehaviorY,
    }));
    expect(inner.scroll).toBeGreaterThan(inner.client);
    // The page takes over at the end of the list.
    expect(inner.overscroll).toBe('auto');
    // The keyboard reaches the scroller.
    await body.focus();
    await page.keyboard.press('PageDown');
    await expect.poll(() => body.evaluate((el) => el.scrollTop)).toBeGreaterThan(0);
  });

  test('without the keys the card has no height limit', async ({ page }) => {
    const card = await openCardDashboard(page);
    await setConfig(card, { title: 'Home maintenance' });
    await expect(card.locator('.hk-body')).not.toHaveAttribute('tabindex', /.*/);
    const style = await card.locator('ha-card').getAttribute('style');
    expect(style ?? '').not.toContain('height');
    await expect(card.locator('.hk-more-btn')).toHaveCount(0);
  });

  test('min_height keeps an empty card tall, and hide_when_empty still hides it', async ({
    page,
  }) => {
    const card = await openCardDashboard(page);
    await setConfig(card, { labels: ['no-such-label'], min_height: 240 });
    await expect(card.locator('.hk-empty')).toBeVisible();
    const h = await card.locator('ha-card').evaluate((el) => el.getBoundingClientRect().height);
    expect(h).toBeGreaterThanOrEqual(240);
    await setConfig(card, { labels: ['no-such-label'], min_height: 240, hide_when_empty: true });
    await expect(card).toBeHidden();
  });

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
});
