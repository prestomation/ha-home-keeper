/**
 * The reporter's case for issue #603: a car whose odometer is an `input_number` that 3
 * usage tasks share, and an hour meter that is a read-only sensor. Shared by the spec,
 * the outline audit, the screenshot capture and the walkthrough.
 *
 * Each caller calls `removeFamilyCar` when it is done, because the container's store is
 * the committed seed fixture. That also puts the odometer back.
 */
import { expect, type Locator, type Page } from '@playwright/test';
import { callService } from './tests/helpers';
import { callWhenReady } from './water-system';

export const ODOMETER = 'input_number.demo_car_odometer';
export const ENGINE_HOURS = 'sensor.engine_hours';
export const ODOMETER_START = 48210;

const NAME = 'Family car';
const TASKS = [
  { name: 'Oil change', entity_id: ODOMETER, target: 10000, baseline: 45000, unit: 'km' },
  { name: 'Tire rotation', entity_id: ODOMETER, target: 8000, baseline: 44000, unit: 'km' },
  { name: 'Brake check', entity_id: ODOMETER, target: 12000, baseline: 40000, unit: 'km' },
  { name: 'Replace coolant', entity_id: ENGINE_HOURS, target: 500, baseline: 1000, unit: 'h' },
];

export type FamilyCar = { assetId: string; taskIds: Record<string, string> };

export async function setOdometer(value: number): Promise<void> {
  await callService('input_number', 'set_value', { entity_id: ODOMETER, value });
}

export async function seedFamilyCar(): Promise<FamilyCar> {
  await removeFamilyCar(null);
  await callWhenReady('add_asset', { name: NAME, manufacturer: 'Honda', model: 'CR-V' });
  // The virtual device is provisioned after the save, and its id is written back.
  let asset: any;
  await expect
    .poll(
      async () => {
        const listed = await callWhenReady('list_assets', {}, true);
        asset = listed.assets.find((a: any) => a.name === NAME);
        return Boolean(asset?.device_id);
      },
      { timeout: 60_000 },
    )
    .toBe(true);
  const taskIds: Record<string, string> = {};
  for (const { name, ...sensor } of TASKS) {
    const added = await callWhenReady(
      'add_task',
      {
        name,
        recurrence_type: 'sensor',
        device_id: asset.device_id,
        sensor: { mode: 'usage', ...sensor },
      },
      true,
    );
    taskIds[name] = added.task_id;
  }
  return { assetId: asset.id, taskIds };
}

/** Delete the tasks and the appliance, and put the odometer back. Safe to call twice. */
export async function removeFamilyCar(car: FamilyCar | null): Promise<void> {
  // The names too: a run that died half way leaves records with no id here.
  const tasks = (await callWhenReady('list_tasks', {}, true)).tasks as any[];
  const ids = new Set(Object.values(car?.taskIds ?? {}));
  for (const task of tasks.filter((t) => ids.has(t.id) || TASKS.some((x) => x.name === t.name))) {
    await callWhenReady('delete_task', { task_id: task.id });
  }
  const assets = (await callWhenReady('list_assets', {}, true)).assets as any[];
  for (const asset of assets.filter((a) => a.name === NAME)) {
    await callWhenReady('delete_asset', { asset_id: asset.id });
  }
  await setOdometer(ODOMETER_START);
}

/** Open the Tasks tab of the car, and return the panel. */
export async function openCarTasks(page: Page, car: FamilyCar): Promise<Locator> {
  await page.goto(`/home-keeper/appliances/${car.assetId}/tasks`, {
    waitUntil: 'domcontentloaded',
  });
  const panel = page.locator('home-keeper-panel').first();
  await expect(meterRow(panel, ODOMETER)).toBeVisible({ timeout: 45_000 });
  return panel;
}

export const meterRow = (panel: Locator, entityId: string): Locator =>
  panel.locator(`.hk-meter-row[data-meter="${entityId}"]`);

/** Open the dialog of the odometer, and return it. */
export async function openMeterDialog(page: Page, car: FamilyCar): Promise<Locator> {
  const panel = await openCarTasks(page, car);
  await meterRow(panel, ODOMETER).locator('.hk-meter-edit').click();
  const dialog = panel.locator('#hk-dialog-host ha-dialog');
  await expect(dialog.locator('ha-form input')).toBeVisible();
  return dialog;
}
