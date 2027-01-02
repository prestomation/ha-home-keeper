/**
 * Screenshots of the completion action (#660), for docs/guide/tasks/completion-actions.md
 * and the PR. Not part of the e2e suite. Run from tests/e2e:
 *   SHOT_DIR=../../docs/images npx playwright test \
 *     --config=screenshots-completion-actions.config.ts
 *
 * Desktop and phone: the offer and the chosen action in the task form, the row on the
 * task page, the result in the history, a failure, and the repair notice. Each result
 * comes from a real Done, so the capture waits for the 10 seconds.
 */
import { expect, test, type Locator, type Page } from '@playwright/test';
import { centre, docShot, drawerFrame, settleToasts } from './shots';
import { callService, createTask, deleteTask, listTasks, openTaskTab } from './tests/helpers';
import { PHONE } from './viewports';

const FLAG = 'input_boolean.hk_action_flag';
const BROKEN = 'script.hk_action_broken_script';

/** The name of an entity, as a user sets it. Null puts the name of the fixture back. */
async function rename(page: Page, entityId: string, name: string | null): Promise<void> {
  await page.evaluate(
    async ([entity_id, value]) => {
      const root = document.querySelector('home-assistant') as unknown as {
        hass: { callWS: (msg: object) => Promise<unknown> };
      };
      await root.hass.callWS({ type: 'config/entity_registry/update', entity_id, name: value });
    },
    [entityId, name] as const,
  );
}

async function gotoTask(page: Page, taskId: string): Promise<Locator> {
  await page.goto(`/home-keeper/tasks/${taskId}`, { waitUntil: 'domcontentloaded' });
  const panel = page.locator('home-keeper-panel').first();
  await expect(panel.locator('.d-edit')).toBeVisible({ timeout: 45_000 });
  return panel;
}

async function doneAndWait(taskId: string, state: string): Promise<void> {
  await callService('home_keeper', 'complete_task', { task_id: taskId });
  await expect
    .poll(
      async () => {
        const task = (await listTasks()).find((t) => t.id === taskId);
        return task?.completions.at(-1)?.action_result?.state;
      },
      { timeout: 40_000 },
    )
    .toBe(state);
}

/** The form: first the offer of the helper that the task watches, then the choice. */
async function formShots(page: Page, taskId: string, phone: boolean): Promise<void> {
  const panel = await gotoTask(page, taskId);
  await panel.locator('.d-edit').click();
  const offer = panel.locator('#hk-action-suggest');
  await expect(offer).toBeVisible();
  await centre(offer);
  await page.waitForTimeout(600);
  await docShot(
    page,
    phone ? 'completion-action-mobile-offer' : 'completion-action-offer',
    phone ? {} : await drawerFrame(page),
  );
  await offer.click();
  await expect(panel.locator('#hk-action-note b')).toBeVisible();
  await centre(panel.locator('#hk-action-note'));
  await page.mouse.move(0, 0);
  await page.waitForTimeout(600);
  await docShot(
    page,
    phone ? 'completion-action-mobile-form' : 'completion-action-form',
    phone ? {} : await drawerFrame(page),
  );
  await panel.locator('#f-cancel').click();
}

async function resultShots(
  page: Page,
  taskId: string,
  failedId: string,
  phone: boolean,
): Promise<void> {
  let panel = await gotoTask(page, taskId);
  await expect(panel.locator('.d-action-entity')).toBeVisible();
  await page.waitForTimeout(600);
  await docShot(page, phone ? 'completion-action-mobile-task' : 'completion-action-task');
  await openTaskTab(panel, 'history');
  const line = panel.locator('.hk-hist-action').first();
  await expect(line).toBeVisible();
  await centre(line);
  await page.waitForTimeout(600);
  await docShot(page, phone ? 'completion-action-mobile-history' : 'completion-action-history');

  panel = await gotoTask(page, failedId);
  await expect(panel.locator('.hk-action-failed')).toBeVisible();
  await page.waitForTimeout(600);
  await docShot(page, phone ? 'completion-action-mobile-failed' : 'completion-action-failed');

  await page.goto('/config/repairs', { waitUntil: 'domcontentloaded' });
  await page
    .locator('ha-list-item-button')
    .filter({ hasText: 'unknown script action' })
    .first()
    .click();
  await expect(page.getByText('hk_gone.no_such_action').first()).toBeVisible();
  await page.waitForTimeout(800);
  await docShot(page, phone ? 'completion-action-mobile-repair' : 'completion-action-repair');
}

test('capture the completion action', async ({ page }) => {
  test.setTimeout(300_000);
  let taskId: string | undefined;
  let failedId: string | undefined;
  await page.goto('/home-keeper', { waitUntil: 'domcontentloaded' });
  await expect(page.locator('home-keeper-panel').first().locator('.hk-wrap')).toBeVisible();
  try {
    await rename(page, FLAG, 'Filter dirty');
    await rename(page, BROKEN, 'Reset the filter light');
    await callService('input_boolean', 'turn_on', { entity_id: FLAG });
    taskId = await createTask({
      name: 'Clean the air purifier filter',
      recurrence_type: 'sensor',
      sensor: { entity_id: FLAG, mode: 'state', state: 'on' },
    });
    // The helper is on, so the task becomes due at the next refresh.
    await expect
      .poll(async () => (await listTasks()).find((t) => t.id === taskId)?.next_due, {
        timeout: 30_000,
      })
      .toBeTruthy();
    await formShots(page, taskId, false);
    await page.setViewportSize(PHONE);
    await formShots(page, taskId, true);

    await callService('home_keeper', 'update_task', {
      task_id: taskId,
      completion_action: { entity_id: FLAG },
    });
    failedId = await createTask({
      name: 'Replace the range hood filter',
      interval: 3,
      unit: 'months',
      completion_action: { entity_id: BROKEN },
    });
    await Promise.all([doneAndWait(taskId, 'done'), doneAndWait(failedId, 'failed')]);
    await resultShots(page, taskId, failedId, true);
    await page.setViewportSize({ width: 1280, height: 720 });
    await resultShots(page, taskId, failedId, false);
    await settleToasts(page);
  } finally {
    await deleteTask(taskId);
    await deleteTask(failedId);
    await rename(page, FLAG, null);
    await rename(page, BROKEN, null);
  }
});
