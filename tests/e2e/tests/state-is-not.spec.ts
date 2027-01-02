import { test, expect } from '@playwright/test';
import { deleteTask, listTasks, trackPanelErrors } from './helpers';
import { PRINTER, openIsNotForm, removePrinter, setPrinter } from '../printer';

/**
 * The "is not" rule of a state task, through the real panel and the real watcher.
 *
 * The user knows only the state that the entity has now. So they pick "Is not", the
 * form fills that state in, and the task is due when the entity leaves it. A state that
 * the user types with a capital letter, as Home Assistant can show it, is the same state.
 */

test.describe('Home Keeper panel: a state that the entity must leave', { tag: '@responsive' }, () => {
  const name = `E2E printer ${Date.now()}`;

  test.beforeEach(() => setPrinter('ready'));

  test.afterEach(async () => {
    for (const task of await listTasks()) if (task.name === name) await deleteTask(task.id);
    await removePrinter();
  });

  test('"Is not" fills the present state, and the task is due when it changes', async ({ page }) => {
    const errors = trackPanelErrors(page);
    const panel = await openIsNotForm(page, name);
    await expect(panel.locator('#hk-sensor-hint')).toHaveText(
      'The task becomes due when the sensor is no longer ready.',
    );
    const state = panel.locator('#hk-task-form ha-selector-select ha-generic-picker').first();
    await state.locator('ha-picker-field').click();
    await page.locator('input[placeholder*="custom"]:visible').first().fill('Ready');
    await page.locator('ha-combo-box-item:visible').filter({ hasText: '"Ready"' }).click();
    await expect(state.locator('ha-picker-field')).toContainText('ready');
    await expect(panel.locator('#hk-form-summary-value')).toHaveText('When it is not ready');
    await panel.locator('#f-save').click();
    await expect(panel.locator('#hk-form')).toHaveCount(0, { timeout: 10_000 });

    const stored = async () => (await listTasks()).find((t) => t.name === name)!;
    expect((await stored()).sensor).toEqual({
      entity_id: PRINTER,
      mode: 'state',
      not_state: 'ready',
    });
    await setPrinter('unavailable');
    await setPrinter('ready');
    expect((await stored()).next_due).toBeNull();
    await setPrinter('paper jam');
    await expect.poll(async () => (await stored()).next_due, { timeout: 15_000 }).not.toBeNull();
    expect(errors, `panel errors:\n${errors.join('\n')}`).toHaveLength(0);
  });
});
