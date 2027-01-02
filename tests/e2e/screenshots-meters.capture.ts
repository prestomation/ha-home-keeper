/**
 * One-off screenshot capture for the meters of an appliance (#603). Not part of the e2e
 * suite (the file name is not *.spec.ts). Run:
 *   SHOT_DIR=../../docs/images npx playwright test screenshots-meters.capture.ts \
 *     --config=screenshots-meters.config.ts
 *
 * Shots, each at desktop and phone width (the phone name has a -mobile- segment):
 *  603-meters        The Tasks tab of a car: an odometer that 3 tasks share, and an hour
 *                    meter that is a sensor.
 *  603-meter-dialog  A value that makes no task due.
 *  603-meter-risky   A value that makes 2 tasks due, after the first tap.
 * appliance-meters and appliance-meter-dialog are the 2 images of the guide.
 */
import { expect, test, type Page } from '@playwright/test';
import {
  type FamilyCar,
  openCarTasks,
  openMeterDialog,
  removeFamilyCar,
  seedFamilyCar,
} from './family-car';
import { docShot } from './shots';
import { DESKTOP, PHONE } from './viewports';

/** Let the page settle before a shot. */
async function settle(page: Page): Promise<void> {
  await page.waitForTimeout(500);
}

async function shots(page: Page, car: FamilyCar, phone: boolean): Promise<void> {
  await openCarTasks(page, car);
  await settle(page);
  await docShot(page, phone ? '603-mobile-meters' : '603-meters');
  if (!phone) await docShot(page, 'appliance-meters');

  const dialog = await openMeterDialog(page, car);
  const field = dialog.locator('ha-form input');
  await field.fill('49500');
  await expect(dialog.locator('.hk-meter-result')).toHaveCount(3);
  await settle(page);
  await docShot(page, phone ? '603-mobile-meter-dialog' : '603-meter-dialog');
  if (!phone) await docShot(page, 'appliance-meter-dialog');

  await field.fill('52400');
  await expect(dialog.locator('.hk-meter-alerts ha-alert')).toBeVisible();
  await dialog.locator('.hk-meter-set').click();
  await expect(dialog.locator('.hk-meter-set')).toHaveText('Set value anyway');
  await settle(page);
  await docShot(page, phone ? '603-mobile-meter-risky' : '603-meter-risky');
}

test('capture the meters of an appliance', async ({ page }) => {
  test.setTimeout(180_000);
  const car = await seedFamilyCar();
  try {
    await page.setViewportSize(DESKTOP);
    await shots(page, car, false);
    await page.setViewportSize(PHONE);
    await shots(page, car, true);
  } finally {
    await removeFamilyCar(car);
  }
});
