import { test, expect } from '@playwright/test';
import { withDashboard } from './temp-dashboard';

/**
 * Block service workers. A fresh browser context loads Home Assistant, installs its
 * service worker, and the page then reloads by itself about 8 seconds after the first
 * load (seen on /home-keeper, /lovelace/0 and /profile/general, with no test action).
 * A slow runner moves a test step across that moment: an `evaluate` dies with
 * "Execution context was destroyed", a new document has no `hass` yet, and an open
 * row or dialog is gone. With the worker blocked, no reload happens.
 */
test.use({ serviceWorkers: 'block' });

/**
 * #524: the card picker of the dashboard editor draws the card as a preview, so the
 * card must show only a few rows there. The seeded home has more than 3 tasks.
 */
const DASH = 'hk-picker-spec';

test.describe('Home Keeper card — card picker preview', () => {
  test('the picker preview shows at most 3 tasks', async ({ page }) => {
    const views = [{ title: 'Picker', cards: [{ type: 'markdown', content: 'Hello' }] }];
    await withDashboard(page, DASH, views, async () => {
      await page.goto(`/${DASH}/0`, { waitUntil: 'domcontentloaded' });
      await page.locator('hui-root ha-icon-button').last().click({ timeout: 30_000 });
      await page.getByText(/add card/i).first().click({ timeout: 15_000 });
      await page.getByText('By card', { exact: true }).first().click({ timeout: 15_000 });
      await page.getByPlaceholder(/search cards/i).first().fill('Home Keeper');

      const card = page.locator('hui-card-picker home-keeper-card').first();
      await expect(card.locator('.hk-row').first()).toBeVisible({ timeout: 60_000 });
      await expect(card.locator('.hk-row')).toHaveCount(3);
      await expect(card.locator('.hk-more')).toBeVisible();
    });
  });
});
