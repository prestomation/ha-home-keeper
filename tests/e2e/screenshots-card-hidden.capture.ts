import { test, expect } from '@playwright/test';
import { docShot } from './shots';
import { gapView, withDashboard } from './tests/temp-dashboard';
import { DESKTOP, PHONE } from './viewports';

/**
 * Capture a Sections view with a card that **Hide card when empty** hides, between 2 other
 * cards (#780). Set SHOT_TAG to name a run, for example `before` or `after`. Run via:
 *   SHOT_DIR=../../docs/images \
 *     npx playwright test --config=screenshots-card-hidden.config.ts
 */
const HIDDEN = {
  type: 'custom:home-keeper-card',
  labels: ['no-such-label'],
  hide_when_empty: true,
};

test.use({ deviceScaleFactor: 2 });

test('the space of a hidden card', async ({ page }) => {
  await withDashboard(page, 'hk-hidden-shot', [gapView('sections', HIDDEN)], async () => {
    for (const phone of [false, true]) {
      await page.setViewportSize(phone ? PHONE : DESKTOP);
      await page.goto('/hk-hidden-shot/0', { waitUntil: 'domcontentloaded' });
      await expect(page.locator('hui-markdown-card', { hasText: 'Below' })).toBeVisible();
      await expect(page.locator('home-keeper-card .hk-empty')).toBeAttached();
      await expect(page.locator('home-keeper-card')).toBeHidden();
      await page.waitForTimeout(500);
      await docShot(page, phone ? '780b-card-hidden-mobile' : '780-card-hidden');
    }
  });
});
