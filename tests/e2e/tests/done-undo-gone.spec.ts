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
      name: 'Shed lock probe',
      recurrence_type: 'floating',
      interval: 1,
      unit: 'months',
    });
    created.push(id);
    await openPanel(page);
    const panel = page.locator('home-keeper-panel').first();
    await panel.locator(`.done-btn[data-id="${id}"]`).click();
    const toast = page.locator('ha-toast');
    await expect(toast).toContainText('Shed lock probe is done.');

    // The task goes while the message is still on screen. The panel list is stale, so the
    // backend answers not_found. (A refreshed list is the unit test's other case.)
    await deleteTask(id);
    await toast.getByText('Undo', { exact: true }).click();

    // The Done message can still be on screen beside the new one, so name the new one.
    await expect(
      page.locator('ha-toast', { hasText: 'This task was deleted, so there is nothing to undo.' }),
    ).toBeVisible();
    await expect(page.getByText('Something went wrong')).toHaveCount(0);
    expect(errors, `panel errors:\n${errors.join('\n')}`).toHaveLength(0);
  });
});
