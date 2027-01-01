/**
 * Screenshot capture for the setting that lets an AI agent read documents (#161). Not
 * part of the e2e suite (the filename does not match *.spec.ts). Run with:
 *   SHOT_DIR=../../docs/images npx playwright test --config=screenshots-ai-agents.config.ts
 *
 * It turns the switch on in the General card of Settings, photographs the card at
 * desktop and phone width, and turns the switch off at the end.
 */
import { test, expect } from '@playwright/test';
import { callService, openPanel, openSettingsSection } from './tests/helpers';
import { DESKTOP, PHONE } from './viewports';
import { docShot } from './shots';

const LABEL = 'AI agents can read documents';

test('capture the AI agent setting', async ({ page }) => {
  test.setTimeout(120_000);
  try {
    await page.setViewportSize(DESKTOP);
    await openPanel(page);
    const panel = page.locator('home-keeper-panel').first();
    await openSettingsSection(panel, 'general');
    const card = panel.locator('#hk-settings-general');
    await expect(card).toContainText(LABEL);
    await card.locator('ha-switch').nth(1).click();
    await expect(card.locator('.hk-save-status.saved')).toBeVisible({ timeout: 30_000 });
    await page.mouse.move(0, 0);
    await page.waitForTimeout(800);
    await docShot(page, 'ai-agent-settings', { element: card });

    await page.setViewportSize(PHONE);
    await openPanel(page);
    await openSettingsSection(panel, 'general');
    await expect(card).toContainText(LABEL);
    await page.waitForTimeout(1000);
    await docShot(page, 'ai-agent-mobile-settings', { element: card });
  } finally {
    await callService('home_keeper', 'set_options', { ai_read_documents: false });
  }
});
