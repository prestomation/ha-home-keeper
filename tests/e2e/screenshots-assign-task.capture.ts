/**
 * Screenshot capture for the person and the rotation of a task (#561), not part of the
 * e2e suite. Run from tests/e2e/:
 *   SHOT_DIR=../../docs/images npx playwright test --config=screenshots-assign-task.config.ts
 *
 * It covers each changed surface at desktop and phone width: the Person section of the
 * task form, the list row, the task page, the completion dialog, the card and the
 * person pickers of a profile. It also covers the page and the form of a part task.
 */
import { expect, Locator, Page, test } from '@playwright/test';
import {
  clearPartTask,
  openProfile,
  PERSON_PROFILES,
  seedProfiles,
  seedRotationTask,
} from './household';
import { centre, docShot, drawerFrame, type DocShotOptions } from './shots';
import { TASK } from './fixture-ids';
import { callService, deleteTask, openCardDashboard, openListFilters, openPanel } from './tests/helpers';
import { PHONE } from './viewports';

const panelOf = (page: Page): Locator => page.locator('home-keeper-panel').first();

async function settle(page: Page): Promise<void> {
  await page.mouse.move(0, 0);
  await page.waitForTimeout(500);
}

async function detailFrame(page: Page, id: string): Promise<DocShotOptions> {
  await page.goto(`/home-keeper/tasks/${id}`, { waitUntil: 'domcontentloaded' });
  await expect(panelOf(page).locator('ha-assist-chip.hk-assignee')).toBeVisible();
  await settle(page);
  return {};
}

/** The Person section of the edit form. Starts on the task page. */
async function formFrame(page: Page): Promise<DocShotOptions> {
  const panel = panelOf(page);
  await panel.locator('.d-edit').click();
  const members = panel.locator('#hk-task-form-assignment ha-selector-entity').nth(1);
  await expect(members).toContainText('Cy');
  await centre(panel.locator('#hk-task-form-assignment'));
  await settle(page);
  return drawerFrame(page);
}

async function closeForm(page: Page): Promise<void> {
  await panelOf(page).locator('#f-cancel').click();
  await expect(panelOf(page).locator('#hk-form')).toHaveCount(0, { timeout: 10_000 });
}

/** The completion dialog with the person of the user in it. Starts on the task page. */
async function dialogFrame(page: Page): Promise<DocShotOptions> {
  const panel = panelOf(page);
  await panel.locator('.d-done').click();
  const dialog = panel.locator('ha-dialog[open]');
  await expect(dialog.locator('ha-selector-entity')).toContainText('Test');
  await expect(dialog.locator('ha-picture-upload')).toBeVisible({ timeout: 15_000 });
  await settle(page);
  return {};
}

async function closeDialog(page: Page): Promise<void> {
  const dialog = panelOf(page).locator('ha-dialog[open]');
  await dialog.getByRole('button', { name: 'Cancel' }).click();
  await expect(panelOf(page).locator('ha-dialog[open]')).toHaveCount(0);
}

async function listFrame(page: Page, id: string): Promise<DocShotOptions> {
  await openPanel(page);
  const panel = panelOf(page);
  const intro = panel.locator('ha-button.hk-intro-dismiss');
  if ((await intro.count()) > 0) await intro.click();
  await openListFilters(panel);
  await panel.locator('.hk-search-input').fill('bins');
  const row = panel.locator(`ha-card.hk-card[data-id="${id}"]`);
  await expect(row.locator('.hk-meta')).toContainText('Ana · ');
  await settle(page);
  return {};
}

async function cardFrame(page: Page, id: string): Promise<DocShotOptions> {
  await openCardDashboard(page);
  const row = page.locator(`home-keeper-card .hk-row[data-task-id="${id}"]`).first();
  await expect(row.locator('ha-assist-chip.hk-assignee')).toBeVisible();
  await centre(row);
  await settle(page);
  return { element: row };
}

async function profileFrame(page: Page): Promise<DocShotOptions> {
  const card = await openProfile(page, 'For Ana');
  await expect(card).toContainText('Ana');
  // This field is halfway between the include and the exclude person picker.
  await centre(card.locator('ha-selector-area').nth(1));
  await settle(page);
  return {};
}

/** The page of the anode rod task, which its appliance part makes. */
async function partDetailFrame(page: Page): Promise<DocShotOptions> {
  await page.goto(`/home-keeper/tasks/${TASK.anode}`, { waitUntil: 'domcontentloaded' });
  await expect(panelOf(page).locator('.d-edit-part')).toBeVisible();
  await expect(panelOf(page).locator('ha-assist-chip.hk-assignee')).toBeVisible();
  await settle(page);
  return {};
}

/** Its form, with the 3 things that a person sets. Starts on the task page. */
async function partFormFrame(page: Page): Promise<DocShotOptions> {
  await panelOf(page).locator('.d-edit').click();
  const members = panelOf(page).locator('#hk-task-form-assignment ha-selector-entity').nth(1);
  await expect(members).toContainText('Cy');
  await settle(page);
  return {};
}

test('capture the person and the rotation of a task', async ({ page }) => {
  test.setTimeout(240_000);
  let id = '';
  const restore = await seedProfiles(PERSON_PROFILES);
  try {
    id = await seedRotationTask({ completion_detail: 'optional' });

    await docShot(page, 'assign-panel-detail', await detailFrame(page, id));
    await docShot(page, 'assign-panel-form', await formFrame(page));
    await closeForm(page);
    await docShot(page, 'assign-panel-dialog', await dialogFrame(page));
    await closeDialog(page);
    await docShot(page, 'assign-panel-list', await listFrame(page, id));
    await docShot(page, 'assign-card-row', await cardFrame(page, id));
    await docShot(page, 'assign-panel-profile', await profileFrame(page));
    await callService('home_keeper', 'update_task', {
      task_id: TASK.anode,
      rotation: { mode: 'round_robin', members: ['person.ana', 'person.ben', 'person.cy'] },
      notes: 'Shut off the water first.',
    });
    await docShot(page, 'assign-part-detail', await partDetailFrame(page));
    // Tall enough for the whole form.
    await page.setViewportSize({ width: 1280, height: 900 });
    await docShot(page, 'assign-part-form', await partFormFrame(page));
    await closeForm(page);

    await page.setViewportSize(PHONE);
    await docShot(page, 'assign-panel-mobile-detail', await detailFrame(page, id));
    await docShot(page, 'assign-panel-mobile-form', await formFrame(page));
    await closeForm(page);
    await docShot(page, 'assign-panel-mobile-dialog', await dialogFrame(page));
    await closeDialog(page);
    await docShot(page, 'assign-panel-mobile-list', await listFrame(page, id));
    await docShot(page, 'assign-card-mobile-row', await cardFrame(page, id));
    await docShot(page, 'assign-panel-mobile-profile', await profileFrame(page));
    await docShot(page, 'assign-part-mobile-detail', await partDetailFrame(page));
    await docShot(page, 'assign-part-mobile-form', await partFormFrame(page));
    await closeForm(page);
  } finally {
    await deleteTask(id);
    await clearPartTask(TASK.anode);
    await restore();
  }
});
