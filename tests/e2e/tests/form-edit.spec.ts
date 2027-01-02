import { test, expect } from '@playwright/test';
import { callService, createTask, deleteTask, listTasks, openPanel, trackPanelErrors } from './helpers';
import { ASSET, TASK } from '../fixture-ids';

/**
 * The edit drawer: Save stays in view, a field that the user cannot change says why, and
 * a save keeps what changed while the form was open.
 */
test.describe('the edit drawer', { tag: '@responsive' }, () => {
  test('keeps the title and Save in view at the end of a long form', async ({ page }) => {
    const errors = trackPanelErrors(page);
    await openPanel(page);
    const panel = page.locator('home-keeper-panel').first();
    for (const [path, edit, save] of [
      [`/home-keeper/appliances/${ASSET.waterHeater}`, '.d-edit', '#a-save'],
      [`/home-keeper/tasks/${TASK.fridgeFilter}`, '.d-edit', '#f-save'],
    ]) {
      await page.goto(path, { waitUntil: 'domcontentloaded' });
      await panel.locator(edit).first().click();
      const scroller = panel.locator('.hk-drawer-sticky');
      await expect(panel.locator(save)).toBeVisible();
      await expect
        .poll(() =>
          scroller.evaluate((el) => {
            el.scrollTop = el.scrollHeight;
            return el.scrollTop;
          }),
        )
        .toBeGreaterThan(100);
      const head = (await panel.locator('.hk-drawer-head').boundingBox())!;
      const box = (await scroller.boundingBox())!;
      expect(Math.abs(head.y - box.y)).toBeLessThan(2);
      await expect(panel.locator(save)).toBeInViewport();
    }
    expect(errors, `panel errors:\n${errors.join('\n')}`).toHaveLength(0);
  });

  test('keeps the note that a service changed while the form was open', async ({ page }) => {
    const id = await createTask({
      name: 'Form edit probe',
      recurrence_type: 'floating',
      interval: 1,
      unit: 'months',
      notes: 'old',
    });
    try {
      await page.goto(`/home-keeper/tasks/${id}`, { waitUntil: 'domcontentloaded' });
      const panel = page.locator('home-keeper-panel').first();
      await panel.locator('.d-edit').click();
      const name = panel.locator('#hk-task-form-basics ha-selector-text input').first();
      await expect(name).toHaveValue('Form edit probe');
      await callService('home_keeper', 'update_task', { task_id: id, notes: 'new' });
      await name.fill('Form edit probe 2');
      await panel.locator('#f-save').click();
      await expect(panel.locator('#hk-form')).toHaveCount(0);
      const task = (await listTasks()).find((t) => t.id === id)!;
      expect([task.name, task.notes]).toEqual(['Form edit probe 2', 'new']);
    } finally {
      await deleteTask(id);
    }
  });

  test('shows the fields of the owner read-only, under the name of the owner', async ({ page }) => {
    await page.goto(`/home-keeper/tasks/${TASK.doorBattery}`, { waitUntil: 'domcontentloaded' });
    const panel = page.locator('home-keeper-panel').first();
    await panel.locator('.d-edit').click();
    const locked = panel.locator('#hk-task-form-locked');
    await expect(locked).toBeVisible();
    await expect(panel.locator('#hk-task-form')).toContainText('Set by Battery Notes');
    await expect(locked.locator('input').first()).toBeDisabled();
  });
});
