/**
 * 2 appliances that use the stock of 1 part (#589), for the spec and for the captures.
 * The seed stays as it is, so the other specs and shots do not change.
 */
import { Page } from '@playwright/test';
import { areaId } from './part-places';
import { callService, openPart } from './tests/helpers';

export const HOLDER_NAME = 'Garage fridge';
export const USER_NAME = 'Kitchen tap';

// eslint-disable-next-line @typescript-eslint/no-explicit-any
type Asset = Record<string, any>;

export async function assetNamed(name: string): Promise<Asset> {
  const { assets } = await callService('home_keeper', 'list_assets', {}, true);
  return assets.find((a: { name: string }) => a.name === name);
}

/** Add the appliance that holds the stock and the one that uses it. The page must be open. */
export async function addSharedStock(page: Page): Promise<{ holder: Asset; user: Asset }> {
  const garage = await areaId(page, 'Garage');
  await callService('home_keeper', 'add_asset', {
    name: HOLDER_NAME,
    area_id: garage,
    parts: [
      {
        name: 'Water filter',
        type: 'wear',
        replace_interval: 6,
        replace_unit: 'months',
        stock: 4,
        reorder_at: 2,
        area_id: garage,
        where: 'Shelf 2',
      },
    ],
  });
  await callService('home_keeper', 'add_asset', {
    name: USER_NAME,
    parts: [
      {
        name: 'Tap cartridge',
        type: 'wear',
        replace_interval: 3,
        replace_unit: 'months',
        consume_quantity: 2,
        stock_source: { asset_id: HOLDER_NAME, part_id: 'Water filter' },
      },
      { name: 'Seal kit', type: 'consumable', stock: 1 },
    ],
  });
  return { holder: await assetNamed(HOLDER_NAME), user: await assetNamed(USER_NAME) };
}

/** Open the form of the appliance on the page, and type a new unit for its first part. */
export async function setStockUnit(page: Page, unit: string): Promise<void> {
  const panel = page.locator('home-keeper-panel').first();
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
  // Through the form's own event: the fields of Home Assistant change with its version.
  await part.locator('ha-form').first().evaluate(
    (el: HTMLElement & { data: object }, value: string) =>
      el.dispatchEvent(
        new CustomEvent('value-changed', {
          detail: { value: { ...el.data, stock_unit: value } },
        }),
      ),
    unit,
  );
}

/** Delete both. The user goes first, because a stock in use cannot be deleted. */
export async function removeSharedStock(made?: { holder: Asset; user: Asset }): Promise<void> {
  if (!made) return;
  await callService('home_keeper', 'delete_asset', { asset_id: made.user.id });
  await callService('home_keeper', 'delete_asset', { asset_id: made.holder.id });
}
