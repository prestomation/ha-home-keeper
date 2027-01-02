import { test, expect, Locator, Page } from '@playwright/test';
import {
  addSharedStock,
  assetNamed,
  HOLDER_NAME,
  removeSharedStock,
  setStockUnit,
  USER_NAME,
} from '../shared-stock';
import { callService, openPanel, openPart } from './helpers';

/** 1 stock that the parts of 2 appliances use (#589). */
const panelOf = (page: Page): Locator => page.locator('home-keeper-panel').first();

test.describe('Home Keeper: the stock that parts share', { tag: '@responsive' }, () => {
  let made: Awaited<ReturnType<typeof addSharedStock>> | undefined;

  test.beforeEach(async ({ page }) => {
    await openPanel(page);
    made = await addSharedStock(page);
  });
  test.afterEach(async () => {
    await removeSharedStock(made);
    made = undefined;
  });

  const openParts = async (page: Page, id: string): Promise<Locator> => {
    await page.goto(`/home-keeper/appliances/${id}/parts`, { waitUntil: 'domcontentloaded' });
    const panel = panelOf(page);
    await expect(panel.locator('.hk-part-share').first()).toBeVisible({ timeout: 45_000 });
    return panel;
  };

  test('shows the same count on each page, and a change moves both', async ({ page }) => {
    const panel = await openParts(page, made!.user.id);
    const row = panel.locator(`[data-part-row="${made!.user.parts[0].id}"]`);
    await expect(row.locator('.hk-part-share')).toContainText(`Water filter (${HOLDER_NAME})`);
    await expect(row.locator('.hk-stock-input')).toHaveValue('4');
    await row.locator('.hk-stock-inc').click();
    await expect.poll(async () => (await assetNamed(HOLDER_NAME)).parts[0].stock).toBe(5);
    await expect(row.locator('.hk-stock-input')).toHaveValue('5');

    await row.locator('.hk-part-share a').click();
    await expect(panel.locator('.hk-part-share')).toContainText(`Tap cartridge (${USER_NAME})`);
    await expect(panel.locator('.hk-stock-input')).toHaveValue('5');
  });

  test('a completion takes the amount of the part from the shared stock', async () => {
    const { tasks } = await callService('home_keeper', 'list_tasks', {}, true);
    const task = tasks.find(
      (t: { source?: { part?: { part_id?: string } } }) =>
        t.source?.part?.part_id === made!.user.parts[0].id,
    );
    await callService('home_keeper', 'complete_task', { task_id: task.id });
    expect((await assetNamed(HOLDER_NAME)).parts[0].stock).toBe(2);
    expect((await assetNamed(USER_NAME)).parts[0].stock).toBeNull();
  });

  test('the form gives the part its own stock again', async ({ page }) => {
    const panel = await openParts(page, made!.user.id);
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
    await expect(part.getByText('Stock source', { exact: false }).first()).toBeVisible();
    await expect(part.getByText('Reorder at', { exact: false })).toHaveCount(0);
    // Through the form's own event: the select of Home Assistant changes with its version.
    await part.locator('ha-form').first().evaluate((el: HTMLElement & { data: object }) =>
      el.dispatchEvent(
        new CustomEvent('value-changed', { detail: { value: { ...el.data, stock_from: 'own' } } }),
      ),
    );
    await expect(part.getByText('Reorder at', { exact: false }).first()).toBeVisible();
    await panel.locator('#a-save').click();
    await expect(panel.locator('#hk-asset-form')).toHaveCount(0);
    expect((await assetNamed(USER_NAME)).parts[0].stock_source).toBeNull();
  });

  test('the choice asks first, and Cancel shows the old choice', async ({ page }) => {
    const panel = await openParts(page, made!.user.id);
    await panel.locator('.d-edit').click();
    const section = panel
      .locator('#hk-asset-form details.hk-collapsible')
      .filter({ hasText: 'Parts & wear items' })
      .first();
    if ((await section.getAttribute('open')) === null) {
      await section.locator('summary').first().click();
    }
    const part = section.locator('.hk-part').nth(1);
    await openPart(part);
    const choice = part.locator('ha-selector-select').filter({ hasText: 'This part' }).first();
    const pick = async (): Promise<void> => {
      await choice.scrollIntoViewIfNeeded();
      await choice.click();
      await page.getByText(`Water filter (${HOLDER_NAME})`).last().click();
      await expect(page.locator('#hk-confirm-body')).toContainText('The stock is now 1');
    };
    await pick();
    await page.locator('.hk-confirm-actions > *').first().click();
    await expect(choice).toContainText('This part');
    await expect(part.getByText('Reorder at', { exact: false }).first()).toBeVisible();
    await pick();
    await page.locator('.hk-confirm-actions > *').last().click();
    await expect(part.getByText('Reorder at', { exact: false })).toHaveCount(0);
    await panel.locator('#a-save').click();
    await expect(panel.locator('#hk-asset-form')).toHaveCount(0);
    expect((await assetNamed(USER_NAME)).parts[1].stock_source.asset_id).toBe(made!.holder.id);
  });

  test('a new unit asks first, and removes the amount of the other appliance', async ({ page }) => {
    const panel = await openParts(page, made!.holder.id);
    await setStockUnit(page, 'packs');
    await panel.locator('#a-save').click();
    await expect(page.locator('#hk-confirm-body')).toContainText(`Tap cartridge (${USER_NAME}): 2`);
    await page.locator('.hk-confirm-actions > *').first().click();
    await expect(page.locator('#hk-confirm-body')).toHaveCount(0);
    expect((await assetNamed(USER_NAME)).parts[0].consume_quantity).toBe(2);
    await panel.locator('#a-save').click();
    await page.locator('.hk-confirm-actions > *').last().click();
    await expect(panel.locator('#hk-asset-form')).toHaveCount(0);
    expect((await assetNamed(HOLDER_NAME)).parts[0].stock_unit).toBe('packs');
    expect((await assetNamed(USER_NAME)).parts[0].consume_quantity).toBeNull();
  });

  test('a stock in use cannot be deleted, and the dialog names the user', async ({ page }) => {
    const panel = await openParts(page, made!.holder.id);
    await panel.locator('.d-del').click();
    await expect(page.locator('#hk-confirm-body')).toContainText(`Tap cartridge (${USER_NAME})`);
    await expect(page.locator('.hk-confirm-actions > *')).toHaveCount(1);
    await page.keyboard.press('Escape');
    expect(await assetNamed(HOLDER_NAME)).toBeTruthy();
  });
});
