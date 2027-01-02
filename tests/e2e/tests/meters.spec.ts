import { expect, test, type Page } from '@playwright/test';
import { resolve } from 'node:path';
import {
  ENGINE_HOURS,
  FamilyCar,
  ODOMETER,
  ODOMETER_START,
  meterRow,
  openCarTasks,
  openMeterDialog,
  removeFamilyCar,
  seedFamilyCar,
  setOdometer,
} from '../family-car';
import { listStates, listTasks, trackPanelErrors } from './helpers';

/**
 * The Meters card and its dialog on the appliance page (#603). The calls go to the real
 * `input_number` of the container, except the refused one.
 */

type ServiceCall = { domain: string; service: string; service_data: unknown; target: unknown };

/** The `set_value` calls that the page sends over its websocket. */
function trackSetValue(page: Page): ServiceCall[] {
  const calls: ServiceCall[] = [];
  page.on('websocket', (ws) =>
    ws.on('framesent', ({ payload }) => {
      for (const msg of [JSON.parse(String(payload))].flat()) {
        if (msg.type === 'call_service' && msg.service === 'set_value') {
          const { domain, service, service_data, target } = msg;
          calls.push({ domain, service, service_data, target });
        }
      }
    }),
  );
  return calls;
}

async function odometer(): Promise<number> {
  return Number((await listStates()).find((s) => s.entity_id === ODOMETER)?.state);
}

async function isDue(car: FamilyCar, name: string): Promise<boolean> {
  return Boolean((await listTasks()).find((t) => t.id === car.taskIds[name])?.next_due);
}

test.describe('Home Keeper panel — meters of an appliance', { tag: '@responsive' }, () => {
  let car: FamilyCar;
  let errors: string[];
  let calls: ServiceCall[];

  test.beforeEach(async ({ page }) => {
    errors = trackPanelErrors(page);
    calls = trackSetValue(page);
    car = await seedFamilyCar();
  });

  test.afterEach(async () => {
    await removeFamilyCar(car);
    expect(errors, `panel errors:\n${errors.join('\n')}`).toHaveLength(0);
  });

  test('lists each meter once, and only the one that can be set has a button', async ({ page }) => {
    const panel = await openCarTasks(page, car);
    await expect(panel.locator('.hk-meter-row')).toHaveCount(2);

    const own = meterRow(panel, ODOMETER);
    await expect(own).toContainText('Car odometer');
    await expect(own.locator('.hk-meter-value')).toHaveText('48,210 km');
    await expect(own).toContainText('Oil change, Tire rotation, Brake check');
    await expect(own.locator('.hk-meter-edit')).toBeVisible();

    const sensor = meterRow(panel, ENGINE_HOURS);
    await expect(sensor.locator('.hk-meter-value')).toHaveText('1,204 h');
    await expect(sensor.locator('.hk-meter-edit')).toBeHidden();

    // The card and the related tasks follow the entity with no reload.
    const oil = panel.locator(`.hk-rel[data-detail-id="${car.taskIds['Oil change']}"]`);
    await expect(oil.locator('ha-assist-chip')).toHaveAttribute('label', 'in 6,790 km');
    await setOdometer(49000);
    await expect(own.locator('.hk-meter-value')).toHaveText('49,000 km');
    await expect(oil.locator('ha-assist-chip')).toHaveAttribute('label', 'in 6,000 km');
  });

  test('sets the real entity with 1 call', async ({ page }) => {
    const dialog = await openMeterDialog(page, car);
    const input = dialog.locator('ha-form input');
    const set = dialog.locator('.hk-meter-set');
    await expect(input).toHaveValue(String(ODOMETER_START));
    await expect(dialog.locator('.hk-meter-now')).toHaveText(
      'Current value: 48,210 km · Steps of 1 · Range 0 to 999,999',
    );
    await expect(set).toHaveAttribute('disabled', '');

    await input.fill('49500');
    const effects = dialog.locator('.hk-meter-effects');
    await expect(effects).toContainText('4,500 of 10,000 km used');
    await expect(effects).toContainText('5,500 of 8,000 km used');
    await expect(effects).toContainText('9,500 of 12,000 km used');
    await expect(dialog.locator('ha-alert')).toHaveCount(0);

    await set.click();
    await expect(dialog).toHaveCount(0);
    const panel = page.locator('home-keeper-panel').first();
    await expect(meterRow(panel, ODOMETER).locator('.hk-meter-value')).toHaveText('49,500 km');
    expect(calls).toEqual([
      {
        domain: 'input_number',
        service: 'set_value',
        service_data: { value: 49500 },
        target: { entity_id: ODOMETER },
      },
    ]);
    expect(await odometer()).toBe(49500);
  });

  test('says why a value cannot be set', async ({ page }) => {
    const dialog = await openMeterDialog(page, car);
    const input = dialog.locator('ha-form input');
    const problem = dialog.locator('.hk-meter-problem');
    const set = dialog.locator('.hk-meter-set');

    await input.fill('1000000');
    await expect(problem).toContainText('0 to 999,999');
    await expect(set).toHaveAttribute('disabled', '');
    await expect(dialog.locator('.hk-meter-effects')).toBeHidden();

    await input.fill('48210.5');
    await expect(problem).toContainText('48,211');
    await expect(set).toHaveAttribute('disabled', '');

    await input.fill('');
    await expect(problem).toBeVisible();
    await expect(set).toHaveAttribute('disabled', '');

    await input.fill('48211');
    await expect(problem).toBeHidden();
    await expect(set).not.toHaveAttribute('disabled', '');
    expect(calls).toEqual([]);
  });

  test('asks for a second tap before a task becomes due', async ({ page }) => {
    const dialog = await openMeterDialog(page, car);
    const input = dialog.locator('ha-form input');
    const set = dialog.locator('.hk-meter-set');
    await input.fill('53000');
    const warning = dialog.locator('.hk-meter-alerts ha-alert');
    await expect(warning).toContainText('Tire rotation');
    await expect(warning).toContainText('Brake check');
    await expect(warning).not.toContainText('Oil change');

    await set.click();
    await expect(set).toHaveText('Set value anyway');
    expect(calls).toEqual([]);

    // Another value asks again.
    await input.fill('55000');
    await expect(warning).toContainText('Oil change');
    await expect(set).toHaveText('Set value');
    await set.click();
    await expect(set).toHaveText('Set value anyway');
    expect(await isDue(car, 'Oil change')).toBe(false);
    await set.click();
    await expect(dialog).toHaveCount(0);
    expect(calls).toHaveLength(1);

    const panel = page.locator('home-keeper-panel').first();
    await expect(
      panel.locator(`.hk-rel[data-detail-id="${car.taskIds['Oil change']}"] ha-assist-chip`),
    ).toHaveClass(/hk-overdue/, { timeout: 20_000 });
    expect(await isDue(car, 'Oil change')).toBe(true);
  });

  test('says what a value below the start of a count does, and the watcher does that', async ({
    page,
  }) => {
    const dialog = await openMeterDialog(page, car);
    await dialog.locator('ha-form input').fill('44500');
    const warning = dialog.locator('.hk-meter-alerts ha-alert');
    await expect(warning).toHaveCount(1);
    await expect(warning).toContainText('Oil change (45,000 km)');
    await expect(warning).not.toContainText('Tire rotation');
    await dialog.locator('.hk-meter-set').click();
    await dialog.locator('.hk-meter-set').click();
    await expect(dialog).toHaveCount(0);
    expect(await odometer()).toBe(44500);
    const start = async () =>
      (await listTasks()).find((t) => t.id === car.taskIds['Oil change'])?.sensor.baseline;
    expect(await start()).toBe(45000);

    // The next value that is also lower starts the count again.
    const again = await openMeterDialog(page, car);
    await again.locator('ha-form input').fill('44600');
    await expect(again.locator('.hk-meter-alerts ha-alert')).toContainText('Oil change (45,000 km)');
    await again.locator('.hk-meter-set').click();
    await again.locator('.hk-meter-set').click();
    await expect.poll(start).toBe(44600);

    // The panel knows the new start too, so the next dialog counts from it.
    const panel = page.locator('home-keeper-panel').first();
    await expect(
      panel.locator(`.hk-rel[data-detail-id="${car.taskIds['Oil change']}"] ha-assist-chip`),
    ).toHaveAttribute('label', 'in 10,000 km');
    await meterRow(panel, ODOMETER).locator('.hk-meter-edit').click();
    await page.locator('home-keeper-panel ha-dialog ha-form input').fill('54600');
    await expect(
      page.locator('home-keeper-panel .hk-meter-alerts ha-alert').first(),
    ).toContainText('Oil change');
  });

  test('shows the message of a refused call and keeps the value', async ({ page }) => {
    await page.routeWebSocket(/\/api\/websocket/, (ws) => {
      const server = ws.connectToServer();
      ws.onMessage((raw) => {
        const msg = JSON.parse(String(raw));
        if (msg.type === 'call_service' && msg.service === 'set_value') {
          const error = { code: 'unauthorized', message: 'Unauthorized' };
          ws.send(JSON.stringify({ id: msg.id, type: 'result', success: false, error }));
        } else server.send(raw);
      });
    });
    const dialog = await openMeterDialog(page, car);
    const input = dialog.locator('ha-form input');
    await input.fill('49500');
    await expect(dialog.locator('.hk-meter-set')).not.toHaveAttribute('disabled', '');
    await dialog.locator('.hk-meter-set').click();
    await expect(dialog.locator('ha-alert[alert-type="error"]')).toContainText('Unauthorized');
    await expect(input).toHaveValue('49500');
    await expect(dialog.locator('.hk-meter-set')).not.toHaveAttribute('disabled', '');
    expect(await odometer()).toBe(ODOMETER_START);
  });
});

test.describe('Home Keeper panel — meters for a user who is not an admin', () => {
  test.use({ storageState: resolve(__dirname, '../.auth/viewer-state.json') });

  test('sets a meter too, because Home Assistant decides', async ({ page }) => {
    const car = await seedFamilyCar();
    try {
      const dialog = await openMeterDialog(page, car);
      await expect(page.locator('home-keeper-panel .hk-view-only').first()).toBeVisible();
      await dialog.locator('ha-form input').fill('49500');
      await expect(dialog.locator('.hk-meter-set')).not.toHaveAttribute('disabled', '');
      await dialog.locator('.hk-meter-set').click();
      await expect(dialog).toHaveCount(0);
      expect(await odometer()).toBe(49500);
    } finally {
      await removeFamilyCar(car);
    }
  });
});
