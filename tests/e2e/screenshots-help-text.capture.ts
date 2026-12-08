/**
 * One-off screenshot capture for the rewritten help texts. Not part of the e2e suite
 * (the filename is not *.spec.ts). Run from tests/e2e:
 *   SHOT_DIR=../../docs/images npx playwright test \
 *     --config=screenshots-help-text.config.ts
 *
 * Desktop and phone: the task form for a sensor task, and the Problem sensors and
 * General sections of Settings.
 */
import { expect, test, type Locator, type Page } from '@playwright/test';
import { docShot, drawerFrame } from './shots';
import { openPanel, openSettingsSection } from './tests/helpers';
import { PHONE } from './viewports';

async function chooseHaSelect(select: Locator, label: RegExp): Promise<void> {
  await select.click();
  await select.page().getByRole('menuitem', { name: label }).first().click();
}

async function sensorForm(
  page: Page,
  panel: Locator,
  phone: boolean,
): Promise<void> {
  await openPanel(page);
  await panel.locator('#add-btn').click();
  await expect(panel.locator('#hk-form')).toBeVisible();
  const form = panel.locator('#hk-task-form');
  await form
    .locator('ha-selector-text')
    .first()
    .locator('input, textarea')
    .fill('Fill the water tank');
  await chooseHaSelect(form.locator('ha-select').first(), /Based on a sensor/);
  await expect(form.locator('ha-selector-entity').first()).toBeVisible();
  await page.waitForTimeout(600);
  await docShot(
    page,
    phone ? 'help-text-mobile-sensor-form' : 'help-text-sensor-form',
    phone ? { fullPage: true } : await drawerFrame(page),
  );
}

async function settingsShot(
  page: Page,
  panel: Locator,
  problem: boolean,
  phone: boolean,
): Promise<void> {
  await openPanel(page);
  await openSettingsSection(panel, problem ? 'problem' : 'general');
  await expect(panel.locator('.hk-settings-layout')).toBeVisible();
  await page.waitForTimeout(600);
  if (problem) {
    await docShot(
      page,
      phone ? 'help-text-mobile-settings-problem' : 'help-text-settings-problem',
      { fullPage: true },
    );
  } else {
    await docShot(
      page,
      phone ? 'help-text-mobile-settings-general' : 'help-text-settings-general',
      { fullPage: true },
    );
  }
}

test('capture the rewritten help texts', async ({ page }) => {
  test.setTimeout(240_000);
  await openPanel(page);
  const panel = page.locator('home-keeper-panel').first();
  await sensorForm(page, panel, false);
  await settingsShot(page, panel, true, false);
  await settingsShot(page, panel, false, false);
  await page.setViewportSize(PHONE);
  await sensorForm(page, panel, true);
  await settingsShot(page, panel, true, true);
  await settingsShot(page, panel, false, true);
});
