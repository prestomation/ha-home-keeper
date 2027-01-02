import { test, expect } from '@playwright/test';
import { callService, gotoTab, listStates, openPanel, openPart } from './helpers';
import { ASSET, PART } from '../fixture-ids';

/**
 * Stock measured rather than counted (issue #220), from the household's side.
 *
 * The unit tests prove the arithmetic. What only a browser shows is that the unit
 * actually reaches the surfaces people read — the part's chips on the appliance
 * page, the fields in its editor, and the stock control on the device page — and
 * that a fractional draw-down survives the whole round trip through storage rather
 * than being rounded back to whole spares somewhere in the stack. The README
 * screenshots capture these same surfaces, and a captured surface with nothing
 * asserting on it is how #221 hid in plain sight for months.
 */

const SEEDED_STOCK = 750;

/** The seeded measured part, read back over the public service API. */
async function readPart(): Promise<Record<string, any>> {
  const { assets } = await callService('home_keeper', 'list_assets', {}, true);
  const asset = assets.find((a: any) => a.id === ASSET.waterHeater);
  return asset.parts.find((p: any) => p.id === PART.descaler);
}

// Tagged per test rather than on the describe: only the two that take a `page`
// have anything a viewport can change. The other two read the service and entity
// APIs, where a second and third width would repeat identical work — and one of
// them waits on a coordinator refresh to do it.
test.describe('a part measured in units, not whole spares', () => {
  test.afterEach(async () => {
    // The e2e container's store is the committed seed fixture, so put the stock
    // back however the test left it.
    const part = await readPart();
    const drift = SEEDED_STOCK - Number(part.stock);
    if (drift) {
      await callService('home_keeper', 'adjust_part_stock', {
        asset_id: ASSET.waterHeater,
        part_id: PART.descaler,
        delta: drift,
      });
    }
  });

  test('shows its unit on the appliance page, on both amounts', { tag: '@responsive' }, async ({
    page,
  }) => {
    await openPanel(page);
    const panel = page.locator('home-keeper-panel').first();
    await gotoTab(panel, 'appliances');
    await panel.locator(`.detail-open[data-detail-id="${ASSET.waterHeater}"]`).click();

    const row = panel.locator('.hk-part-row').filter({ hasText: 'Descaling solution' });
    await expect(row).toBeVisible();
    // Not "In stock: 750" — a bare count of somethings is exactly the problem. The
    // amount is a stepper now: its name carries the unit, and the unit sits beside it.
    await expect(row.getByRole('spinbutton', { name: 'In stock: 750 ml' })).toHaveValue('750');
    await expect(row.locator('.hk-stock-unit')).toHaveText('ml');
    await expect(row.getByText('Uses 250 ml per completion')).toBeVisible();
  });

  test('offers the unit and per-completion fields in its editor', { tag: '@responsive' }, async ({
    page,
  }) => {
    await openPanel(page);
    const panel = page.locator('home-keeper-panel').first();
    await gotoTab(panel, 'appliances');
    await panel.locator(`.detail-open[data-detail-id="${ASSET.waterHeater}"]`).click();
    await panel.locator('.d-edit').click();

    const form = panel.locator('#hk-asset-form');
    await expect(form).toBeVisible();
    const parts = form.locator('details').filter({ hasText: 'Parts & wear items' });
    if ((await parts.count()) > 0) {
      const open = await parts.first().evaluate((d: HTMLDetailsElement) => d.open);
      if (!open) await parts.first().locator('summary').click();
    }
    // Third part in the seed: the only one with a unit. Folded until opened.
    const measured = parts.locator('.hk-part').nth(2);
    await openPart(measured);
    await measured.scrollIntoViewIfNeeded();
    await expect(measured.getByText('Stock unit', { exact: false })).toBeVisible();
    await expect(measured.getByText('Amount per completion', { exact: false })).toBeVisible();
  });

  test('a fractional adjustment survives the round trip', async () => {
    await callService('home_keeper', 'adjust_part_stock', {
      asset_id: ASSET.waterHeater,
      part_id: PART.descaler,
      delta: -0.5,
    });
    // Truncating to an int here is the bug this guards: 749.5, not 749 or 750.
    await expect.poll(async () => (await readPart()).stock).toBe(749.5);
  });

  test("the device page's stock control carries the part's unit", async () => {
    const readStock = async () =>
      (await listStates()).find(
        (s: any) =>
          s.entity_id.startsWith('number.') &&
          String(s.attributes.friendly_name || '').includes('Descaling solution'),
      );

    // Polled, not read once. The previous test spends half a millilitre and the
    // `afterEach` puts it back, but that write lands in the *store* — the number
    // entity's state is only rewritten when the coordinator next refreshes, so a
    // bare read here races it and sees 749.5. Same lesson as `todoSummaries`.
    await expect
      .poll(async () => Number((await readStock())?.state), { timeout: 20_000 })
      .toBe(SEEDED_STOCK);

    const stock = await readStock();
    expect(stock, 'the measured part should have a stock number entity').toBeTruthy();
    expect(stock.attributes.unit_of_measurement).toBe('ml');
    // A measured part steps finely; a part counted in whole spares still steps by 1.
    expect(stock.attributes.step).toBeLessThan(1);
  });
});
