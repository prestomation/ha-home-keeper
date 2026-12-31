import { resolve } from 'node:path';
import { expect, test, type Locator, type Page } from '@playwright/test';
import { ASSET, PART, TASK } from '../fixture-ids';
import { clearPartTask, pickRotation } from '../household';
import { listTasks, trackPanelErrors } from './helpers';

/**
 * The task that a wear item makes (#561): a person can assign it, label it and write a
 * note on it. The part sets the rest, and an admin opens the part from the task.
 */
const VIEWER_STATE = resolve(__dirname, '../.auth/viewer-state.json');

const stored = async (id: string) => (await listTasks()).find((task) => task.id === id)!;

async function openTask(page: Page, id: string): Promise<Locator> {
  await page.goto(`/home-keeper/tasks/${id}`, { waitUntil: 'domcontentloaded' });
  const panel = page.locator('home-keeper-panel').first();
  await expect(panel.locator('.hk-detail-actions .d-edit')).toBeVisible({ timeout: 45_000 });
  return panel;
}

/** Open the form, pick Ben and save. Checks that nothing but the person changed. */
async function assignToBen(page: Page, panel: Locator, id: string): Promise<void> {
  const before = await stored(id);
  await panel.locator('.d-edit').click();
  const person = panel.locator('#hk-task-form-assignment ha-selector-entity').first();
  await expect(person).toBeVisible();
  await expect(panel.locator('#hk-task-form ha-form')).toHaveCount(2);
  await person.getByRole('button').last().click();
  await page.locator('ha-combo-box-item').filter({ hasText: 'Ben' }).first().click();
  await expect(person).toContainText('Ben');
  await panel.locator('#f-save').click();
  await expect(panel.locator('#hk-form')).toHaveCount(0, { timeout: 10_000 });
  await expect(panel.locator('ha-assist-chip.hk-assignee')).toHaveAttribute('label', 'Ben');
  expect(await stored(id)).toEqual({ ...before, assignee: 'person.ben' });
}

test.describe('Home Keeper — the task of a part', { tag: '@responsive' }, () => {
  test.afterEach(async () => {
    await clearPartTask(TASK.anode);
    await clearPartTask(TASK.wearJacket);
  });

  test('the buttons stay inside the page', async ({ page }) => {
    for (const id of [TASK.anode, TASK.wearJacket, TASK.renewDwr]) {
      const panel = await openTask(page, id);
      const actions = panel.locator('.hk-detail-actions');
      await expect(actions.locator('.d-edit-part')).toBeVisible();
      await expect(actions.locator('.d-dup-blocked')).toBeVisible();
      await expect(actions.locator('.d-del')).toHaveCount(0);
      await expect(actions.locator('.hk-managed-info')).toHaveCount(0);
      const width = page.viewportSize()!.width;
      for (const button of await actions.locator('> *').all()) {
        const box = await button.boundingBox();
        if (box) expect(box.x + box.width).toBeLessThanOrEqual(width);
      }
    }
  });

  test('a person can be assigned, for a replacement and for a use task', async ({ page }) => {
    const errors = trackPanelErrors(page);
    for (const id of [TASK.anode, TASK.wearJacket]) {
      await assignToBen(page, await openTask(page, id), id);
    }
    expect(errors, `panel errors:\n${errors.join('\n')}`).toHaveLength(0);
  });

  test('Edit part opens the part on the page of its appliance', async ({ page }) => {
    const panel = await openTask(page, TASK.anode);
    await panel.locator('.d-edit-part').click();
    const part = panel.locator('#hk-asset-form details.hk-part[open]');
    await expect(part).toHaveCount(1, { timeout: 15_000 });
    await expect(part.locator('summary')).toContainText('Anode rod');
    await expect(part).toBeInViewport();
    // Close the drawer: the page of the appliance is under it.
    await panel.locator('#a-cancel').click();
    await expect(panel.locator(`.hk-part-row[data-part-row="${PART.anode}"]`)).toBeVisible();
    expect(page.url()).toContain(`/home-keeper/appliances/${ASSET.waterHeater}`);
  });

  test('the form keeps the rotation in place', async ({ page }) => {
    const panel = await openTask(page, TASK.anode);
    await panel.locator('.d-edit').click();
    await pickRotation(page, panel, 'Take turns');
    await expect(panel.locator('#hk-form .hk-drawer-delete')).toHaveCount(0);
  });
});

test.describe('Home Keeper — the task of a part, not an admin', { tag: '@responsive' }, () => {
  test.use({ storageState: VIEWER_STATE });
  test.afterEach(async () => {
    await clearPartTask(TASK.anode);
  });

  test('a user who is not an admin can save the form', async ({ page }) => {
    const panel = await openTask(page, TASK.anode);
    await expect(panel.locator('.d-edit-part')).toHaveCount(0);
    await assignToBen(page, panel, TASK.anode);
  });
});
