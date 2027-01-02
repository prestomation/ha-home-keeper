/**
 * A water heater copy with places on its parts (#593), for the spec and for the captures.
 * The seed stays as it is, so the other specs and shots do not change.
 */
import { Page } from '@playwright/test';
import { callService } from './tests/helpers';

export const PLACES_NAME = 'Pool pump';

/** The id of the area *name*. Home Assistant makes it when it does not have it. */
export async function areaId(page: Page, name: string): Promise<string> {
  return page.evaluate(async (wanted) => {
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const hass = (document.querySelector('home-assistant') as any).hass;
    const areas = await hass.callWS({ type: 'config/area_registry/list' });
    const found = areas.find((a: { name: string }) => a.name === wanted);
    return (found ?? (await hass.callWS({ type: 'config/area_registry/create', name: wanted })))
      .area_id;
  }, name);
}

export const COOLER_NAME = 'Wine cooler';

/** Add an appliance with no area, on a device that is in the kitchen. */
// eslint-disable-next-line @typescript-eslint/no-explicit-any
export async function addOnPlacedDevice(page: Page): Promise<Record<string, any>> {
  const kitchen = await areaId(page, 'Kitchen');
  await callService('home_keeper', 'add_asset', { name: COOLER_NAME, manufacturer: 'Vinotek' });
  const { assets } = await callService('home_keeper', 'list_assets', {}, true);
  const cooler = assets.find((a: { name: string }) => a.name === COOLER_NAME);
  await page.evaluate(
    async ([device_id, area_id]) => {
      // eslint-disable-next-line @typescript-eslint/no-explicit-any
      const hass = (document.querySelector('home-assistant') as any).hass;
      await hass.callWS({ type: 'config/device_registry/update', device_id, area_id });
    },
    [cooler.device_id, kitchen],
  );
  return cooler;
}

/** Add the appliance, and give it back as Home Keeper stored it. The page must be open. */
// eslint-disable-next-line @typescript-eslint/no-explicit-any
export async function addPlacedParts(page: Page): Promise<Record<string, any>> {
  const garage = await areaId(page, 'Garage');
  const kitchen = await areaId(page, 'Kitchen');
  await callService('home_keeper', 'add_asset', {
    name: PLACES_NAME,
    area_id: garage,
    parts: [
      { name: 'Filter cartridge', type: 'consumable', stock: 3, reorder_at: 1, area_id: garage, where: 'Shelf 2, blue box' },
      { name: 'O-ring set', type: 'consumable', stock: 2, reorder_at: 1, area_id: kitchen, where: 'Drawer 4' },
      { name: 'Lid clamp', type: 'consumable', stock: 1 },
    ],
  });
  const { assets } = await callService('home_keeper', 'list_assets', {}, true);
  return assets.find((a: { name: string }) => a.name === PLACES_NAME);
}
