/**
 * One-off screenshot capture for the stock that parts share (#589). Not part of the e2e
 * suite (the file name is not *.spec.ts). Run:
 *   SHOT_DIR=../../docs/images npx playwright test screenshots-shared-stock.capture.ts \
 *     --config=screenshots-shared-stock.config.ts
 *
 * Shots, desktop then phone (the phone name has a -mobile- segment):
 *  589a. The choice of the stock in the part form.
 *  589b. The part on its appliance page, with the shared count.
 *  589c. The dialog that names the parts that use a stock.
 *  589d. The question before a new unit removes the amounts in the old unit.
 */
import { expect, test, Locator, Page } from '@playwright/test';
import { addSharedStock, removeSharedStock, setStockUnit } from './shared-stock';
import { openPanel, openPart } from './tests/helpers';
import { docShot, drawerFrame } from './shots';
import { DESKTOP, PHONE } from './viewports';

const panelOf = (page: Page): Locator => page.locator('home-keeper-panel').first();

async function shots(
  page: Page,
  made: Awaited<ReturnType<typeof addSharedStock>>,
  phone: boolean,
): Promise<void> {
  const panel = panelOf(page);
  await page.goto(`/home-keeper/appliances/${made.user.id}/parts`, {
    waitUntil: 'domcontentloaded',
  });
  await expect(panel.locator('.hk-part-share')).toHaveCount(1, { timeout: 45_000 });
  await page.waitForTimeout(500);
  await docShot(page, phone ? '589b-panel-mobile-shared-stock' : '589b-panel-shared-stock');

  await panel.locator('.d-edit').click();
  const section = panel
    .locator('#hk-asset-form details.hk-collapsible')
    .filter({ hasText: 'Parts & wear items' })
    .first();
  if ((await section.getAttribute('open')) === null) {
    await section.locator('summary').first().click();
  }
  const part = section.locator('.hk-part').first();
  await openPart(part);
  const choice = part.locator('ha-selector-select').filter({ hasText: 'Stock source' }).last();
  await expect(choice).toBeVisible();
  await choice.evaluate((el) => el.scrollIntoView({ block: 'center' }));
  await page.waitForTimeout(700);
  await docShot(
    page,
    phone ? '589a-panel-mobile-shared-stock-form' : '589a-panel-shared-stock-form',
    await drawerFrame(page),
  );
  await panel.locator('#a-cancel').click();

  await page.goto(`/home-keeper/appliances/${made.holder.id}/parts`, {
    waitUntil: 'domcontentloaded',
  });
  await expect(panel.locator('.hk-part-share')).toBeVisible({ timeout: 45_000 });
  await panel.locator('.d-del').click();
  await expect(page.locator('#hk-confirm-body')).toContainText('Tap cartridge (Kitchen tap)');
  await page.waitForTimeout(500);
  await docShot(
    page,
    phone ? '589c-panel-mobile-shared-stock-used' : '589c-pr-shared-stock-used',
  );
  await page.keyboard.press('Escape');

  await setStockUnit(page, 'packs');
  await panel.locator('#a-save').click();
  await expect(page.locator('#hk-confirm-body')).toContainText('Tap cartridge (Kitchen tap): 2');
  await page.waitForTimeout(500);
  await docShot(page, phone ? '589d-panel-mobile-stock-unit' : '589d-pr-stock-unit');
  await page.locator('.hk-confirm-actions > *').first().click();
  await panel.locator('#a-cancel').click();
}

test('capture the shared stock of parts', async ({ page }) => {
  test.setTimeout(180_000);
  await page.setViewportSize(DESKTOP);
  await openPanel(page);
  const made = await addSharedStock(page);
  try {
    await shots(page, made, false);
    await page.setViewportSize(PHONE);
    await shots(page, made, true);
  } finally {
    await removeSharedStock(made);
  }
});
