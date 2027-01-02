/**
 * Screenshot capture for the steps of a task (#658). Not part of the e2e suite (the
 * filename is not *.spec.ts). Run:
 *   SHOT_DIR=../../docs/images npx playwright test screenshots-task-steps.capture.ts \
 *     --config=screenshots-task-steps.config.ts
 *
 * The Steps tab, the editor and the question of Done make the guide images. The list,
 * the card and the phone widths are evidence for a PR.
 */
import { expect, test, type Locator, type Page } from '@playwright/test';
import { docShot } from './shots';
import { callService, createTask, deleteTask, openCardDashboard, openPanel } from './tests/helpers';
import { DESKTOP, PHONE } from './viewports';

const STEPS = [
  'Turn off the outdoor water',
  'Close the outdoor tap',
  'Drain the garden hose',
  'Prepare the roof',
  'Clean the gutters',
  'Check the roof tiles',
  'Put salt near the front door',
];
/** The steps that go below the step above them. */
const INDENTED = [1, 2, 4, 5];

let taskId: string | undefined;

test.afterEach(async () => {
  await deleteTask(taskId);
});

async function openTask(page: Page): Promise<Locator> {
  await page.goto(`/home-keeper/tasks/${taskId}/steps`, { waitUntil: 'domcontentloaded' });
  const panel = page.locator('home-keeper-panel').first();
  await expect(panel.locator('.hk-steps-list')).toBeVisible({ timeout: 45_000 });
  await page.waitForTimeout(500);
  return panel;
}

async function openEditor(page: Page, panel: Locator): Promise<void> {
  await panel.locator('#hk-steps-edit').click();
  await expect(panel.locator('.hk-steps-editor .hk-step-row').first()).toBeVisible();
  await page.waitForTimeout(500);
}

async function askDone(page: Page, panel: Locator): Promise<void> {
  await panel.locator('.hk-detail-actions .d-done').click();
  await expect(page.locator('.hk-confirm-scrim #hk-confirm-title')).toBeVisible();
  await page.waitForTimeout(500);
}

/** The list, scrolled to the task. */
async function showInList(page: Page): Promise<void> {
  await openPanel(page);
  const row = page.locator('home-keeper-panel').first().locator('#hk-list ha-card', {
    hasText: 'Winter prep',
  });
  await expect(row.locator('.hk-steps-chip')).toBeVisible();
  await row.evaluate((el) => el.scrollIntoView({ block: 'center' }));
  await page.waitForTimeout(500);
}

/** The card row of the task, scrolled to the middle. */
async function showOnCard(page: Page): Promise<void> {
  const card = await openCardDashboard(page);
  const row = card.locator('.hk-row', { hasText: 'Winter prep' });
  await expect(row.locator('.hk-steps-chip')).toBeVisible();
  await row.evaluate((el) => el.scrollIntoView({ block: 'center' }));
  await page.waitForTimeout(500);
}

test('capture the steps of a task', async ({ page }) => {
  test.setTimeout(240_000);
  taskId = await createTask({
    name: 'Winter prep',
    notes: 'Do this before the first frost.',
    interval: 12,
    unit: 'months',
    steps: STEPS.map((text, i) => ({ text, indent: INDENTED.includes(i) ? 1 : 0 })),
  });
  // All of the first group, and 1 sub-step of the second group.
  for (const step_id of [STEPS[0], STEPS[4]]) {
    await callService('home_keeper', 'check_step', { task_id: taskId, step_id, done: true });
  }

  await page.setViewportSize(DESKTOP);
  let panel = await openTask(page);
  await docShot(page, 'task-steps');
  await openEditor(page, panel);
  await docShot(page, 'task-steps-edit');
  panel = await openTask(page);
  await askDone(page, panel);
  await docShot(page, 'task-steps-done');
  await showInList(page);
  await docShot(page, 'task-steps-list');
  await showOnCard(page);
  await docShot(page, 'task-steps-card');

  await page.setViewportSize(PHONE);
  panel = await openTask(page);
  await docShot(page, 'task-steps-mobile-tab');
  await openEditor(page, panel);
  await docShot(page, 'task-steps-mobile-edit');
  panel = await openTask(page);
  await askDone(page, panel);
  await docShot(page, 'task-steps-mobile-done');
  await showInList(page);
  await docShot(page, 'task-steps-mobile-list');
  await showOnCard(page);
  await docShot(page, 'task-steps-mobile-card');
});
