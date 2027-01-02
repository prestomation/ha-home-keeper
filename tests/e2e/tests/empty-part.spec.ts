import { test, expect, type Locator } from '@playwright/test';
import {
  callService,
  listTasks,
  openCardDashboard,
  openPanel,
  setTaskLayout,
} from './helpers';

/**
 * A buy reminder for an empty part is late work (#553).
 *
 * The unit tests hold every surface to 1 rule. This spec proves the part that needs a
 * real Home Assistant: the stock changes through a service while the page is open, and
 * the reminder moves between Shopping and Overdue with no reload of the page.
 */

const APPLIANCE = 'E2E empty part appliance';
const REMINDER = 'Buy E2E pump seal';

type Ids = { asset_id: string; part_id: string };
let ids: Ids | null = null;

const adjust = (delta: number) =>
  callService('home_keeper', 'adjust_part_stock', { ...ids, delta });

const listAssetIds = async (): Promise<string[]> => {
  const { assets } = await callService('home_keeper', 'list_assets', {}, true);
  return assets.map((a: { id: string }) => a.id);
};

test.beforeEach(async () => {
  await callService('home_keeper', 'add_asset', {
    name: APPLIANCE,
    parts: [
      { name: 'E2E pump seal', type: 'consumable', stock: 1, reorder_at: 2, create_buy_task: true },
    ],
  });
  const { assets } = await callService('home_keeper', 'list_assets', {}, true);
  const asset = assets.find((a: { name: string }) => a.name === APPLIANCE);
  ids = { asset_id: asset.id, part_id: asset.parts[0].id };
  await expect
    .poll(async () => (await listTasks()).some((t) => t.name === REMINDER), { timeout: 20_000 })
    .toBe(true);
});

test.afterEach(async () => {
  if (ids) await callService('home_keeper', 'delete_asset', { asset_id: ids.asset_id });
  ids = null;
});

/** The reminder inside 1 status section of the list, a board column or a card group. */
const inSection = (root: Locator, section: string, row: string) =>
  root.locator(section).locator(row).filter({ hasText: REMINDER });

test.describe('A buy reminder for an empty part (#553)', () => {
  test('moves to Overdue in an open list and back @responsive', async ({ page }) => {
    await openPanel(page);
    const panel = page.locator('home-keeper-panel').first();
    const row = (bucket: string) =>
      inSection(panel, `details.hk-group[data-bucket="${bucket}"]`, 'ha-card.hk-card');
    await expect(row('shopping').locator('ha-assist-chip.hk-shopping')).toHaveAttribute(
      'label',
      'Low stock',
    );
    await expect(row('overdue')).toHaveCount(0);

    await adjust(-1);
    await expect(row('overdue').locator('ha-assist-chip.hk-overdue')).toHaveAttribute(
      'label',
      'Out of stock',
      { timeout: 20_000 },
    );
    await expect(row('shopping')).toHaveCount(0);
    const count = panel.locator('details.hk-group[data-bucket="overdue"] .hk-group-count');
    const pill = panel.locator('[data-seg-val="overdue"] .hk-seg-count');
    expect((await pill.textContent())?.trim()).toBe(await count.textContent());

    await adjust(1);
    await expect(row('shopping')).toHaveCount(1, { timeout: 20_000 });
    await expect(row('overdue')).toHaveCount(0);
  });

  // Home Keeper makes no stock entity for an appliance on a device of another
  // integration, and a part that goes from empty to low fires no event. So no entity
  // state shows this change, only the push of the store.
  test('moves back to Shopping in an open list, for an appliance on a device', async ({ page }) => {
    await openPanel(page);
    const deviceId = await page.evaluate(() => {
      const ha = document.querySelector('home-assistant') as unknown as {
        hass: { entities: Record<string, { device_id?: string }> };
      };
      return ha.hass.entities['sensor.e2e_battery_device_battery']?.device_id ?? '';
    });
    expect(deviceId, 'the battery stub sensor must have a device').toBeTruthy();
    const before = await listAssetIds();
    await callService('home_keeper', 'add_asset', {
      kind: 'existing',
      device_id: deviceId,
      parts: [
        { name: 'E2E door seal', type: 'consumable', stock: 0, reorder_at: 2, create_buy_task: true },
      ],
    });
    const { assets } = await callService('home_keeper', 'list_assets', {}, true);
    const asset = assets.find((a: { id: string }) => !before.includes(a.id));
    try {
      const panel = page.locator('home-keeper-panel').first();
      const row = (bucket: string) =>
        panel
          .locator(`details.hk-group[data-bucket="${bucket}"] ha-card.hk-card`)
          .filter({ hasText: 'Buy E2E door seal' });
      await expect(row('overdue')).toHaveCount(1, { timeout: 20_000 });
      // The load of the new task must end, so only the stock can move the row.
      await page.waitForTimeout(3000);
      await callService('home_keeper', 'adjust_part_stock', {
        asset_id: asset.id,
        part_id: asset.parts[0].id,
        delta: 1,
      });
      await expect(row('shopping')).toHaveCount(1, { timeout: 10_000 });
      await expect(row('overdue')).toHaveCount(0);
    } finally {
      await callService('home_keeper', 'delete_asset', { asset_id: asset.id });
    }
  });

  test('moves to the Overdue column of an open board', async ({ page }) => {
    await openPanel(page);
    await setTaskLayout(page, 'board');
    try {
      // The panel reads the layout when it loads.
      await openPanel(page);
      const panel = page.locator('home-keeper-panel').first();
      const card = (bucket: string) =>
        inSection(panel, `.hk-board-col[data-bucket="${bucket}"]`, '.hk-bcard');
      await expect(card('shopping').locator('.hk-bdue')).toHaveText('Low stock');
      await adjust(-1);
      await expect(card('overdue').locator('.hk-bdue')).toHaveText('Out of stock', {
        timeout: 20_000,
      });
      await expect(card('overdue')).toHaveClass(/overdue/);
    } finally {
      await setTaskLayout(page, 'rows');
    }
  });

  test('moves to the Overdue group of an open dashboard card', async ({ page }) => {
    await openCardDashboard(page);
    const card = page.locator('home-keeper-card').filter({ hasText: 'By status' });
    const row = (key: string) =>
      inSection(card, `details.hk-group[data-group-key="status:${key}"]`, '.hk-row');
    await expect(row('shopping')).toHaveCount(1, { timeout: 20_000 });
    await adjust(-1);
    await expect(row('overdue').locator('ha-assist-chip.hk-overdue')).toHaveAttribute(
      'label',
      'Out of stock',
      { timeout: 20_000 },
    );
    await expect(row('shopping')).toHaveCount(0);
  });
});
