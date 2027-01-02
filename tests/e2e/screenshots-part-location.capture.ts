/**
 * One-off screenshot capture for the location and the order of parts (#593). Not part of
 * the e2e suite (the file name is not *.spec.ts). Run:
 *   SHOT_DIR=../../docs/images npx playwright test screenshots-part-location.capture.ts \
 *     --config=screenshots-part-location.config.ts
 *
 * Shots, desktop then phone (the phone name has a -mobile- segment):
 *  593a. The parts of an appliance, each with its place. The last one shows the area of
 *        the appliance.
 *  593b. The Parts view, grouped by location.
 *  593c. The area and the place of a part in the appliance form.
 *  593d. The folded parts in the form, with the 2 move buttons of each part.
 *  593e. The appliance list, with an appliance that shows the area of its device.
 */
import { expect, test, Locator, Page } from '@playwright/test';
import { addOnPlacedDevice, addPlacedParts } from './part-places';
import { callService, openPanel, openPart } from './tests/helpers';
import { docShot, drawerFrame } from './shots';
import { DESKTOP, PHONE } from './viewports';

const panelOf = (page: Page): Locator => page.locator('home-keeper-panel').first();

async function shots(page: Page, id: string, cooler: string, phone: boolean): Promise<void> {
  const panel = panelOf(page);
  await page.goto(`/home-keeper/appliances/${id}/parts`, { waitUntil: 'domcontentloaded' });
  await expect(panel.locator('.hk-part-place')).toHaveCount(3, { timeout: 45_000 });
  await page.waitForTimeout(500);
  await docShot(page, phone ? '593a-panel-mobile-part-place' : '593a-panel-part-place');

  await page.goto('/home-keeper/appliances/parts', { waitUntil: 'domcontentloaded' });
  await expect(panel.locator('.hk-parts-view')).toBeVisible({ timeout: 45_000 });
  const group = panel.locator('select[data-seg-select="partsGroup"]');
  await group.selectOption('location');
  await expect(panel.locator('.hk-pt-group-title').last()).toHaveText('No location');
  await page.waitForTimeout(500);
  await docShot(
    page,
    phone ? '593b-panel-mobile-parts-by-location' : '593b-panel-parts-by-location',
  );
  await group.selectOption('appliance');

  await page.goto(`/home-keeper/appliances/${id}`, { waitUntil: 'domcontentloaded' });
  await panel.locator('.d-edit').click({ timeout: 45_000 });
  const section = panel
    .locator('#hk-asset-form details.hk-collapsible')
    .filter({ hasText: 'Parts & wear items' })
    .first();
  if ((await section.getAttribute('open')) === null) {
    await section.locator('summary').first().click();
  }
  await expect(section.locator('#hk-part-down-1')).toBeVisible();
  await section.locator('#hk-part-down-1').evaluate((el) => el.scrollIntoView({ block: 'center' }));
  await page.waitForTimeout(500);
  await docShot(
    page,
    phone ? '593d-panel-mobile-part-order' : '593d-panel-part-order',
    await drawerFrame(page),
  );
  const part = section.locator('.hk-part').nth(1);
  await openPart(part);
  await expect(part.locator('ha-selector-area')).toBeVisible();
  await part.locator('ha-selector-area').evaluate((el) => el.scrollIntoView({ block: 'center' }));
  await page.waitForTimeout(700);
  await docShot(
    page,
    phone ? '593c-panel-mobile-part-place-form' : '593c-panel-part-place-form',
    await drawerFrame(page),
  );
  await panel.locator('#a-cancel').click();

  await page.goto('/home-keeper/appliances', { waitUntil: 'domcontentloaded' });
  const row = panel.locator(`.hk-card[data-id="${cooler}"]`);
  await expect(row).toContainText('Kitchen', { timeout: 45_000 });
  await row.evaluate((el) => el.scrollIntoView({ block: 'center' }));
  await page.waitForTimeout(500);
  await docShot(page, phone ? '593e-panel-mobile-device-area' : '593e-pr-device-area');
}

test('capture the location of parts', async ({ page }) => {
  test.setTimeout(180_000);
  await page.setViewportSize(DESKTOP);
  await openPanel(page);
  const pump = await addPlacedParts(page);
  const cooler = await addOnPlacedDevice(page);
  try {
    await shots(page, pump.id, cooler.id, false);
    await page.setViewportSize(PHONE);
    await shots(page, pump.id, cooler.id, true);
  } finally {
    await callService('home_keeper', 'delete_asset', { asset_id: pump.id });
    await callService('home_keeper', 'delete_asset', { asset_id: cooler.id });
  }
});
