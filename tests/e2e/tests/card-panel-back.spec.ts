import { test, expect, Page } from '@playwright/test';
import {
  createTask,
  DASHBOARD,
  deleteTask,
  openCardDashboard,
  openPanel,
  PANEL_URL,
  trackPanelErrors,
} from './helpers';
import { ASSET, TASK } from '../fixture-ids';

/**
 * #701: a card or a device page opens a page in the panel, and Back in the panel
 * returns to that page. A direct link still goes to the list.
 */
const atPath = (path: string) => (url: URL) => url.pathname === path;
const back = (page: Page) => page.locator('home-keeper-panel #back-btn');
const APPLIANCE = `${PANEL_URL}/appliances/${ASSET.waterHeater}`;

async function expectDashboard(page: Page): Promise<void> {
  await page.waitForURL(atPath(DASHBOARD));
  await expect(page.locator('home-keeper-card .hk-row').first()).toBeVisible();
}

/** Open the page of the water heater from the device chip of a card row. */
async function openFromChip(page: Page): Promise<void> {
  const card = await openCardDashboard(page);
  await card.locator(`.hk-row[data-task-id="${TASK.anode}"] .hk-device-chip`).click();
  await page.waitForURL(atPath(APPLIANCE));
  await expect(back(page)).toBeVisible();
}

test.describe('Back in the panel after a link from another page (#701)', () => {
  let created: string | undefined;

  test.afterEach(async () => {
    await deleteTask(created);
    created = undefined;
  });

  test('the device chip: Back returns to the dashboard @responsive', async ({ page }) => {
    const errors = trackPanelErrors(page);
    await openFromChip(page);
    await back(page).click();
    await expectDashboard(page);

    // Forward opens the page again, and Back still returns to the dashboard.
    await page.goForward();
    await page.waitForURL(atPath(APPLIANCE));
    await back(page).click();
    await expectDashboard(page);
    expect(errors, errors.join('\n')).toHaveLength(0);
  });

  test('a task that needs details: Back returns to the dashboard', async ({ page }) => {
    created = await createTask({
      name: 'Card back details',
      interval: 1,
      unit: 'days',
      completion_detail: 'required',
    });
    const card = await openCardDashboard(page);
    await card.locator(`.hk-done[data-id="${created}"]`).click();
    await page.waitForURL(atPath(`${PANEL_URL}/tasks/${created}`));
    await back(page).click();
    await expectDashboard(page);
  });

  test('the Visit link of a device page: Back returns to the device page', async ({ page }) => {
    await openPanel(page);
    const deviceId = await page.evaluate((path) => {
      const ha = document.querySelector('home-assistant') as unknown as {
        hass: { devices: Record<string, { id: string; configuration_url?: string }> };
      };
      return Object.values(ha.hass.devices).find((d) => d.configuration_url?.endsWith(path))?.id;
    }, APPLIANCE);
    expect(deviceId, 'the device of the water heater').toBeTruthy();
    const devicePage = `/config/devices/device/${deviceId}`;
    await page.goto(devicePage);
    // Home Assistant follows this link and writes the history entry.
    await page.locator(`a[href="${APPLIANCE}"]`).first().click();
    await page.waitForURL(atPath(APPLIANCE));
    await back(page).click();
    await page.waitForURL(atPath(devicePage));
  });

  test('a move inside the panel goes back 1 page at a time', async ({ page }) => {
    await openFromChip(page);
    const panel = page.locator('home-keeper-panel');
    // A tab of the appliance replaces the entry, and a task of the appliance adds 1.
    await panel.locator('.hk-subtab[data-tab="tasks"]').click();
    await page.waitForURL(atPath(`${APPLIANCE}/tasks`));
    await panel.locator(`[data-detail-kind="task"][data-detail-id="${TASK.anode}"]`).first().click();
    await page.waitForURL(atPath(`${PANEL_URL}/tasks/${TASK.anode}`));
    await back(page).click();
    await page.waitForURL(atPath(`${APPLIANCE}/tasks`));
    await back(page).click();
    await expectDashboard(page);
  });

  test('a direct link goes to the list, also after a reload', async ({ page }) => {
    // The dashboard is below the direct link, as another site can be.
    await openCardDashboard(page);
    await page.goto(`${PANEL_URL}/tasks/${TASK.anode}`);
    await expect(back(page)).toBeVisible();
    await page.reload();
    await back(page).click();
    await page.waitForURL(atPath(`${PANEL_URL}/tasks`));
    await expect(page.locator('home-keeper-panel #add-btn')).toBeVisible();
  });
});
