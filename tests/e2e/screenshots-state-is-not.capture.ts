/**
 * Screenshot capture for the "is not" rule of a state task and of a companion.
 * Not part of the e2e suite (the filename is not *.spec.ts). Run from tests/e2e:
 *   SHOT_DIR=../../docs/images npx playwright test --config=screenshots-state-is-not.config.ts
 *
 * At desktop and phone width it photographs:
 *  43b. The task form on "Is not", with the present state of a printer filled in.
 *  43f. The same form at the sentence that says the rule in words.
 *  43d. The trigger of the companion dialog on "Is not".
 *
 * Nothing is saved, so the fixture stays as it is.
 */
import { test, expect, type Page } from '@playwright/test';
import { openIsNotForm, removePrinter, setPrinter } from './printer';
import { centre, docShot, drawerFrame } from './shots';
import { chooseMenuItem, openPanel, openSettingsSection } from './tests/helpers';
import { DESKTOP, PHONE } from './viewports';

async function formShot(page: Page, phone: boolean): Promise<void> {
  const panel = await openIsNotForm(page, 'Look at the printer');
  await centre(panel.locator('#hk-task-form ha-select').nth(2));
  // Off the form, so no control shows its hover color.
  await page.mouse.move(0, 0);
  await page.waitForTimeout(500);
  await docShot(
    page,
    phone ? '43c-panel-mobile-sensor-state-not' : '43b-panel-sensor-state-not',
    await drawerFrame(page),
  );
  await centre(panel.locator('.hk-form-summary'));
  await page.waitForTimeout(300);
  await docShot(
    page,
    phone ? '43g-panel-mobile-state-not-rule' : '43f-panel-state-not-rule',
  );
}

async function companionShot(page: Page, phone: boolean): Promise<void> {
  await openPanel(page);
  const panel = page.locator('home-keeper-panel').first();
  await openSettingsSection(panel, 'companions');
  await panel.locator('.hk-decl-add').click();
  const trigger = panel.locator('ha-dialog.hk-decl-dialog [data-decl-section="trigger"]');
  await trigger.locator('ha-select').nth(1).click();
  await chooseMenuItem(page, /^Is not$/);
  await centre(trigger);
  await page.mouse.move(0, 0);
  await page.waitForTimeout(500);
  await docShot(
    page,
    phone ? '43e-panel-mobile-companion-state-not' : '43d-panel-companion-state-not',
  );
}

for (const phone of [false, true]) {
  test(`capture "is not" on ${phone ? 'a phone' : 'a desktop'}`, async ({ page }) => {
    await page.setViewportSize(phone ? PHONE : DESKTOP);
    await setPrinter('ready');
    try {
      await formShot(page, phone);
      await companionShot(page, phone);
    } finally {
      await removePrinter();
    }
  });
}
