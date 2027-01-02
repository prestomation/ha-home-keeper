import { test, expect, type Locator, type Page } from '@playwright/test';
import {
  callService,
  createTask,
  deleteTask,
  listStates,
  openTaskTab,
  trackPanelErrors,
} from './helpers';

const FLAG = 'input_boolean.hk_action_flag';
const BROKEN = 'script.hk_action_broken_script';

/** 10 seconds after Done, and time for the call and the refresh of the panel. */
const RUN = { timeout: 40_000 };

async function gotoTask(page: Page, taskId: string): Promise<Locator> {
  await page.goto(`/home-keeper/tasks/${taskId}`, { waitUntil: 'domcontentloaded' });
  const panel = page.locator('home-keeper-panel').first();
  await expect(panel.locator('.d-edit')).toBeVisible({ timeout: 45_000 });
  return panel;
}

const flagState = async (): Promise<string> =>
  (await listStates()).find((s) => s.entity_id === FLAG)?.state;

/**
 * The completion action (#660), from the form to the history, with a real helper.
 *
 * jsdom has no entity picker and no backend, so only this proves that the choice of the
 * form is the one that the integration uses 10 seconds after a tap on Done.
 */
test.describe('Home Keeper panel: the completion action', () => {
  test.describe.configure({ timeout: 120_000 });
  let taskId: string | undefined;

  test.beforeEach(async () => {
    await callService('input_boolean', 'turn_on', { entity_id: FLAG });
  });

  test.afterEach(async () => {
    await deleteTask(taskId);
    taskId = undefined;
  });

  test('1 tap takes the helper of the task, and Done turns it off', async ({ page }) => {
    const errors = trackPanelErrors(page);
    taskId = await createTask({
      name: 'E2E action',
      recurrence_type: 'sensor',
      sensor: { entity_id: FLAG, mode: 'state', state: 'on' },
    });
    const panel = await gotoTask(page, taskId);
    await panel.locator('.d-edit').click();
    await panel.locator('#hk-action-suggest').click();
    await expect(panel.locator('#hk-action-note')).toContainText('Turn off HK action flag');
    await panel.locator('#f-save').click();
    await expect(panel.locator('#hk-form')).toHaveCount(0);
    await expect(panel.locator('.d-action-entity')).toHaveText('Turn off HK action flag');

    await panel.locator('.hk-detail-actions .d-done').first().click();
    await openTaskTab(panel, 'history');
    await expect(panel.locator('.hk-hist-action')).toContainText('Starts 10 seconds after Done');
    expect(await flagState()).toBe('on');
    await expect.poll(flagState, RUN).toBe('off');
    await expect(panel.locator('.hk-hist-action.ok')).toHaveText(/Turned off HK action flag/, RUN);

    expect(errors, `panel errors:\n${errors.join('\n')}`).toHaveLength(0);
  });

  test('Undo stops it', async ({ page }) => {
    taskId = await createTask({
      name: 'E2E action undo',
      interval: 30,
      unit: 'days',
      completion_action: { entity_id: FLAG },
    });
    const panel = await gotoTask(page, taskId);
    await panel.locator('.hk-detail-actions .d-done').first().click();
    await page.getByRole('button', { name: 'Undo' }).click();
    await page.waitForTimeout(15_000);
    expect(await flagState()).toBe('on');
  });

  test('a failure shows on the task page and in Repairs', async ({ page }) => {
    taskId = await createTask({
      name: 'E2E action failed',
      interval: 30,
      unit: 'days',
      completion_action: { entity_id: BROKEN },
    });
    const panel = await gotoTask(page, taskId);
    await panel.locator('.hk-detail-actions .d-done').first().click();
    await expect(panel.locator('.hk-action-failed')).toContainText(
      'Home Assistant does not have the action hk_gone.no_such_action',
      RUN,
    );
    await page.goto('/config/repairs', { waitUntil: 'domcontentloaded' });
    await page
    .locator('ha-list-item-button')
    .filter({ hasText: 'unknown script action' })
    .first()
    .click();
    await expect(page.getByText('E2E action failed').first()).toBeVisible();
    await expect(page.getByText('hk_gone.no_such_action').first()).toBeVisible();
  });
});
