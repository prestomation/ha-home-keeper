/**
 * One-off screenshot capture of the Home Assistant logbook views for task events
 * (#467). Not part of the e2e suite (the filename does not match *.spec.ts). Run with:
 *   SHOT_DIR=../../docs/images npx playwright test \
 *     --config=screenshots-logbook.config.ts
 *
 * The names hold "after", for a run on the code with logbook.py. For a run on the code
 * without it, set SHOT_TAG=before. The capture completes, skips and snoozes
 * tasks, and adds a task that is overdue. Then it photographs 4 views at desktop and
 * phone width:
 *  - the Logbook panel, filtered to the Home Keeper to-do list
 *  - the more-info dialog of the to-do list
 *  - the device page of the water heater, which has the anode task
 *  - the more-info dialog of the next-due sensor of the anode task
 *
 * Run it against a fresh container (`docker compose down -v`, then
 * `git checkout -- tests/integration/ha_config/`). The capture changes the task store.
 */
import { test, expect, Page } from '@playwright/test';
import { callService, createTask, deleteTask, TODO_ENTITY } from './tests/helpers';
import { TASK } from './fixture-ids';
import { docShot } from './shots';
import { DESKTOP, PHONE } from './viewports';

let overdueTask: string | undefined;

test.afterAll(async () => {
  await deleteTask(overdueTask);
});

async function ws<T>(page: Page, msg: Record<string, unknown>): Promise<T> {
  return page.evaluate(async (m) => {
    const ha = document.querySelector('home-assistant') as unknown as {
      hass: { callWS: <R>(x: Record<string, unknown>) => Promise<R> };
    };
    return ha.hass.callWS(m);
  }, msg) as Promise<T>;
}

async function openMoreInfo(page: Page, entityId: string): Promise<void> {
  await page.evaluate((id) => {
    const ha = document.querySelector('home-assistant');
    ha?.dispatchEvent(
      new CustomEvent('hass-more-info', {
        detail: { entityId: id },
        bubbles: true,
        composed: true,
      }),
    );
  }, entityId);
}

/**
 * Set the viewport, open the view and let it settle. Each view is shot at desktop, then
 * at phone width. A dialog view takes a viewport shot, because a full-page shot of the
 * panel behind it is mostly the task list.
 */
async function show(
  page: Page,
  size: { width: number; height: number },
  open: () => Promise<void>,
): Promise<void> {
  await page.setViewportSize(size);
  await open();
  await page.waitForTimeout(4000);
}

test('capture the logbook views of task events', async ({ page }) => {
  test.setTimeout(240000);
  await page.setViewportSize(DESKTOP);
  await page.goto('/home-keeper', { waitUntil: 'domcontentloaded' });
  await page.waitForFunction(() => {
    const ha = document.querySelector('home-assistant') as unknown as {
      hass?: { services?: Record<string, Record<string, unknown>> };
    };
    return Boolean(ha?.hass?.services?.home_keeper?.complete_task);
  }, undefined, { timeout: 60000 });

  // The activity that the logbook shows.
  await callService('home_keeper', 'complete_task', {
    task_id: TASK.anode,
    who: 'Ann',
    cost: 12,
    note: 'Replaced the anode rod',
  });
  await callService('home_keeper', 'skip_task', { task_id: TASK.furnaceFilter });
  await callService('home_keeper', 'snooze_task', { task_id: TASK.rexVet, hours: 48 });
  await callService('home_keeper', 'complete_task', { task_id: TASK.furnaceFilter, who: 'Ben' });
  // A new task that is already overdue. The next refresh fires the overdue event.
  overdueTask = await createTask({
    name: 'Clean the gutters',
    recurrence_type: 'floating',
    interval: 90,
    unit: 'days',
    // 100 days ago on a 90-day interval: always 10 days overdue, on any run date.
    last_completed: new Date(Date.now() - 100 * 24 * 3600 * 1000).toISOString(),
  });
  await page.waitForTimeout(5000);

  const registry = await ws<{ entity_id: string; unique_id: string; device_id: string | null }[]>(
    page,
    { type: 'config/entity_registry/list' },
  );
  const nextDue = registry.find((e) => e.unique_id === `home_keeper_${TASK.anode}_next_due`);
  expect(nextDue, 'the anode task must have a next-due sensor').toBeTruthy();
  const deviceId = nextDue!.device_id;
  expect(deviceId, 'the anode task must be on a device').toBeTruthy();

  const logbook = async () => {
    await page.goto(`/logbook?entity_id=${TODO_ENTITY}`, { waitUntil: 'domcontentloaded' });
  };
  await show(page, DESKTOP, logbook);
  await docShot(page, 'logbook-after-panel', { fullPage: true });
  await show(page, PHONE, logbook);
  await docShot(page, 'logbook-after-mobile-panel', { fullPage: true });

  const todoMoreInfo = async () => {
    await page.goto('/home-keeper', { waitUntil: 'domcontentloaded' });
    await page.waitForTimeout(3000);
    await openMoreInfo(page, TODO_ENTITY);
  };
  await show(page, DESKTOP, todoMoreInfo);
  await docShot(page, 'logbook-after-todo-more-info', { fullPage: false });
  await show(page, PHONE, todoMoreInfo);
  await docShot(page, 'logbook-after-mobile-todo-more-info', { fullPage: false });

  const device = async () => {
    await page.goto(`/config/devices/device/${deviceId}`, { waitUntil: 'domcontentloaded' });
    // On a phone the page scrolls in an inner element, so a full-page shot stops
    // before the activity card. Scroll the card into view.
    const card = page.locator('ha-card').filter({ hasText: /^\s*Activity/ }).first();
    await card.waitFor({ timeout: 30000 });
    await page.waitForTimeout(2000);
    await card.scrollIntoViewIfNeeded();
  };
  await show(page, DESKTOP, device);
  await docShot(page, 'logbook-after-device', { fullPage: true });
  await show(page, PHONE, device);
  await docShot(page, 'logbook-after-mobile-device', { fullPage: true });

  const sensorMoreInfo = async () => {
    await page.goto('/home-keeper', { waitUntil: 'domcontentloaded' });
    await page.waitForTimeout(3000);
    await openMoreInfo(page, nextDue!.entity_id);
  };
  await show(page, DESKTOP, sensorMoreInfo);
  await docShot(page, 'logbook-after-sensor-more-info', { fullPage: false });
  await show(page, PHONE, sensorMoreInfo);
  await docShot(page, 'logbook-after-mobile-sensor-more-info', { fullPage: false });
});
