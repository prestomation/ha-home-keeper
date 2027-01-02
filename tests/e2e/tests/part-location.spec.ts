import { test, expect, Locator, Page } from '@playwright/test';
import { addOnPlacedDevice, addPlacedParts, COOLER_NAME } from '../part-places';
import { callService, openPanel, openPart } from './helpers';

/** Where a part is kept, and the order of the parts (#593). */
const panelOf = (page: Page): Locator => page.locator('home-keeper-panel').first();

async function storedParts(id: string): Promise<Array<Record<string, any>>> {
  const { assets } = await callService('home_keeper', 'list_assets', {}, true);
  return assets.find((a: any) => a.id === id).parts;
}

test.describe('Home Keeper: the location of a part', { tag: '@responsive' }, () => {
  let pump: Record<string, any>;

  test.beforeEach(async ({ page }) => {
    await openPanel(page);
    pump = await addPlacedParts(page);
  });
  test.afterEach(async () => {
    if (pump) await callService('home_keeper', 'delete_asset', { asset_id: pump.id });
  });

  test('shows on the appliance page and groups the Parts view', async ({ page }) => {
    await page.goto(`/home-keeper/appliances/${pump.id}/parts`, { waitUntil: 'domcontentloaded' });
    const panel = panelOf(page);
    const places = panel.locator('.hk-part-place');
    await expect(places).toHaveText(
      ['Garage · Shelf 2, blue box', 'Kitchen · Drawer 4', 'Garage'],
      { timeout: 45_000 },
    );
    await expect(places.nth(2)).toHaveClass(/inherited/);

    await page.goto('/home-keeper/appliances/parts', { waitUntil: 'domcontentloaded' });
    await expect(panel.locator('.hk-parts-view')).toBeVisible({ timeout: 45_000 });
    await panel.locator('select[data-seg-select="partsGroup"]').selectOption('location');
    const garage = panel.locator('.hk-pt-group', {
      has: page.locator('.hk-pt-group-title', { hasText: 'Garage' }),
    });
    await expect(garage.locator('.hk-pt-name')).toHaveText(['Filter cartridge', 'Lid clamp']);
    await expect(garage.locator('.hk-part-place')).toHaveText(['Shelf 2, blue box']);
    await expect(panel.locator('.hk-pt-group-title').last()).toHaveText('No location');
  });

  test('of an appliance with no area is the area of its device', async ({ page }) => {
    const cooler = await addOnPlacedDevice(page);
    try {
      await page.goto('/home-keeper/appliances', { waitUntil: 'domcontentloaded' });
      const panel = panelOf(page);
      const row = panel.locator(`.hk-card[data-id="${cooler.id}"]`);
      await expect(row.locator('.hk-name')).toHaveText(COOLER_NAME, { timeout: 45_000 });
      await expect(row.locator('.hk-meta').first()).toHaveText('Vinotek · Kitchen');
    } finally {
      await callService('home_keeper', 'delete_asset', { asset_id: cooler.id });
    }
  });

  test('is set in the part form, with the order of the parts', async ({ page }) => {
    await page.goto(`/home-keeper/appliances/${pump.id}`, { waitUntil: 'domcontentloaded' });
    const panel = panelOf(page);
    await expect(panel.locator('.d-edit')).toBeVisible({ timeout: 45_000 });
    await panel.locator('.d-edit').click();
    const section = panel
      .locator('#hk-asset-form details.hk-collapsible')
      .filter({ hasText: 'Parts & wear items' })
      .first();
    if ((await section.getAttribute('open')) === null) {
      await section.locator('summary').first().click();
    }
    const names = section.locator('.hk-part-acc-name');
    await expect(names).toHaveText(['Filter cartridge', 'O-ring set', 'Lid clamp']);
    // A tap on the button must not fold or open the row below it.
    await section.locator('#hk-part-up-2').click();
    await expect(names).toHaveText(['Filter cartridge', 'Lid clamp', 'O-ring set']);
    await expect(section.locator('.hk-part[open]')).toHaveCount(0);
    await expect(section.locator('#hk-part-up-0')).toHaveAttribute('disabled', '');

    const clamp = section.locator('.hk-part').nth(1);
    await openPart(clamp);
    const where = clamp.locator('ha-selector-text input').last();
    await where.fill('Hook 3');
    await panel.locator('#a-save').click();
    await expect(panel.locator('#hk-asset-form')).toHaveCount(0);
    const parts = await storedParts(pump.id);
    expect(parts.map((p) => [p.name, p.where])).toEqual([
      ['Filter cartridge', 'Shelf 2, blue box'],
      ['Lid clamp', 'Hook 3'],
      ['O-ring set', 'Drawer 4'],
    ]);
  });
});
