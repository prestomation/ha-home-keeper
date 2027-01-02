/**
 * Capture of the tasks of an appliance with no name of its own, which take the name of
 * its device. Not part of the e2e suite (the filename is not *.spec.ts). Run:
 *   SHOT_DIR=../../docs/images npx playwright test --config=screenshots-device-name.config.ts
 *
 * The preview in the part editor and the task list must show the same names, and the
 * device page must not repeat the device, desktop and phone.
 */
import { expect, test, type Page } from '@playwright/test';
import { centre, docShot } from './shots';
import { callService, listTasks, openAppliance, openPanel } from './tests/helpers';
import { PHONE } from './viewports';

const DEVICE = 'E2E Battery Device';
const NAMES = [`Use ${DEVICE}`, `Replace Descaler (${DEVICE})`];

/** The id that Home Assistant gave the device named *name*. */
async function deviceId(page: Page, name: string): Promise<string> {
  await page.goto('/home-keeper', { waitUntil: 'domcontentloaded' });
  await page.locator('home-keeper-panel').first().waitFor({ state: 'attached', timeout: 45_000 });
  return page.evaluate((wanted) => {
    const ha = document.querySelector('home-assistant') as unknown as {
      hass: { devices: Record<string, { id: string; name: string }> };
    };
    return Object.values(ha.hass.devices).find((d) => d.name === wanted)!.id;
  }, name);
}

test('capture the task names of an appliance that its device names', async ({ page }) => {
  const device = await deviceId(page, DEVICE);
  await callService('home_keeper', 'add_asset', {
    kind: 'existing',
    device_id: device,
    parts: [{ name: 'Descaler', type: 'wear', replace_interval: 200, replace_unit: 'uses' }],
  });
  const task = (await listTasks()).find((t) => t.name === NAMES[1])!;
  const assetId = task.source.part.asset_id as string;

  const preview = async () => {
    await openPanel(page);
    const panel = await openAppliance(page, assetId, 'parts');
    await panel.locator('#part-edit-0').click();
    const box = panel.locator('#hk-asset-form .hk-part-preview');
    await expect(box.locator('.hk-form-summary-task')).toHaveText(NAMES);
    // The fields load late and grow the form, so scroll only when it has its full height.
    await page.waitForTimeout(1500);
    await centre(box);
    await page.mouse.move(0, 0);
    await page.waitForTimeout(500);
    await expect(box).toBeInViewport({ ratio: 1 });
  };
  const taskPage = async () => {
    await page.goto(`/home-keeper/tasks/${task.id}`, { waitUntil: 'domcontentloaded' });
    const title = page.locator('home-keeper-panel .hk-detail-title').first();
    await expect(title).toContainText(NAMES[1]);
    await page.waitForTimeout(500);
  };

  const devicePage = async () => {
    await page.goto(`/config/devices/device/${device}`, { waitUntil: 'domcontentloaded' });
    const row = page.getByText('Replace Descaler: Mark done').first();
    await expect(row).toBeVisible();
    await expect(page.getByText(`(${DEVICE})`)).toHaveCount(0);
    await centre(row);
    await page.waitForTimeout(500);
  };

  await preview();
  await docShot(page, 'device-name-part-preview');
  await taskPage();
  await docShot(page, 'device-name-task');
  await devicePage();
  await docShot(page, 'device-name-device-page');

  await page.setViewportSize(PHONE);
  await preview();
  await docShot(page, 'device-name-mobile-part-preview');
  await taskPage();
  await docShot(page, 'device-name-mobile-task');
  await devicePage();
  await docShot(page, 'device-name-mobile-device-page');
});
