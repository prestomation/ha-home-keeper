import { test, expect, type Locator, type Page } from '@playwright/test';
import { callService } from './tests/helpers';
import { ASSET, TASK } from './fixture-ids';
import { docShot } from './shots';
import { DESKTOP, PHONE } from './viewports';

/**
 * Capture the edit drawer: the title bar at the end of a long form, the read-only fields of
 * a managed task, and the tag scan switch without and with a tag. Set SHOT_TAG to name a
 * run, for example `before`. Run via:
 *   SHOT_DIR=../../docs/images npx playwright test --config=screenshots-form-edit.config.ts
 */
async function openTask(page: Page, id: string): Promise<Locator> {
  await page.goto(`/home-keeper/tasks/${id}`, { waitUntil: 'domcontentloaded' });
  const panel = page.locator('home-keeper-panel').first();
  await panel.locator('.d-edit').click();
  await expect(panel.locator('#hk-task-form ha-selector').first()).toBeVisible();
  return panel;
}

async function openAssetForm(page: Page): Promise<void> {
  await page.goto(`/home-keeper/appliances/${ASSET.waterHeater}`, { waitUntil: 'domcontentloaded' });
  const panel = page.locator('home-keeper-panel').first();
  await panel.locator('.d-edit').first().click();
  await expect(panel.locator('#hk-asset-form ha-selector').first()).toBeVisible();
  await page.waitForTimeout(800);
  await panel.locator('.hk-drawer-sticky').evaluate((el) => {
    el.scrollTop = el.scrollHeight;
  });
  await page.waitForTimeout(400);
}

async function showTag(page: Page): Promise<void> {
  const panel = await openTask(page, TASK.passport);
  await panel.locator('#hk-task-form-placement').evaluate((el) => el.scrollIntoView({ block: 'center' }));
  await page.waitForTimeout(600);
}

async function showLocked(page: Page): Promise<void> {
  const panel = await openTask(page, TASK.doorBattery);
  await panel
    .locator('#hk-task-form-locked')
    .evaluate((el) => el.scrollIntoView({ block: 'center' }))
    .catch(() => undefined);
  await page.waitForTimeout(600);
}

test('the edit drawer', async ({ page }) => {
  await page.setViewportSize(DESKTOP);
  await openAssetForm(page);
  await docShot(page, 'form-edit-title-bar');
  await showLocked(page);
  await docShot(page, 'form-edit-locked');
  await showTag(page);
  await docShot(page, 'form-edit-no-tag');
  try {
    await callService('home_keeper', 'update_task', { task_id: TASK.passport, tag_id: 'passport-tag' });
    await showTag(page);
    await docShot(page, 'form-edit-tag');
    await page.setViewportSize(PHONE);
    await showTag(page);
    await docShot(page, 'form-edit-mobile-tag');
  } finally {
    await callService('home_keeper', 'update_task', { task_id: TASK.passport, tag_id: null });
  }
  await showTag(page);
  await docShot(page, 'form-edit-mobile-no-tag');
  await openAssetForm(page);
  await docShot(page, 'form-edit-mobile-title-bar');
  await showLocked(page);
  await docShot(page, 'form-edit-mobile-locked');
});
