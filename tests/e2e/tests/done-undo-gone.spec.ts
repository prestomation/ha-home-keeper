import { test, expect } from '@playwright/test';
import { createTask, deleteTask, openPanel, trackPanelErrors } from './helpers';

/**
 * Undo on the Done message after the task was deleted says that the task is gone.
 * Before, it showed "Something went wrong. Please try again.", which looked like a
 * fault that a retry could clear.
 */
test.describe('Home Keeper panel — Undo after the task was deleted', { tag: '@responsive' }, () => {
  let created: string[] = [];

  test.afterEach(async () => {
    await Promise.all(created.map(deleteTask));
    created = [];
  });

  test('Done, delete the task, Undo: the message says the task is gone', async ({ page }) => {
    const errors = trackPanelErrors(page);
    const id = await createTask({
      name: 'Undo after delete probe',
      recurrence_type: 'floating',
      interval: 1,
      unit: 'months',
    });
    created.push(id);
    await openPanel(page);
    const panel = page.locator('home-keeper-panel').first();
    await panel.locator(`.done-btn[data-id="${id}"]`).click();
    const toast = page.locator('ha-toast');
    await expect(toast).toContainText('Undo after delete probe is done.');

    // The task goes while the message is still on screen.
    await deleteTask(id);
    await expect(panel.locator(`.detail-open[data-detail-id="${id}"]`)).toHaveCount(0, {
      timeout: 20_000,
    });
    await toast.getByText('Undo').click();

    await expect(toast).toContainText('This task was deleted, so there is nothing to undo.');
    await expect(toast).not.toContainText('Something went wrong');
    expect(errors, `panel errors:\n${errors.join('\n')}`).toHaveLength(0);
  });
});
