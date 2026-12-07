import { expect, test } from '@playwright/test';
import { createTask, deleteTask, failCommand, openCardDashboard } from './helpers';

/**
 * A command of the dashboard card that the backend refuses must show an error.
 *
 * A dialog shows it in the dialog. When the dialog is already closed, the card shows a
 * message instead (F10-3). Move was the one write that showed nothing in that case.
 * The refusal is injected on the websocket, so no task has to be in a bad state.
 */

test.describe('Home Keeper card — a refused command is reported', () => {
  test('Skip shows the error in its dialog @responsive', async ({ page }) => {
    const card = await openCardDashboard(page);
    await failCommand(page, 'home_keeper/skip_task');
    await card.locator('.hk-defer-skip').first().click();
    const dialog = page.locator('ha-dialog[open]').first();
    await dialog.locator('ha-button[slot="primaryAction"]').click();
    await expect(dialog.locator('ha-alert[alert-type="error"]')).toContainText('Refused on purpose');
  });

  test('Done shows a message @responsive', async ({ page }) => {
    const card = await openCardDashboard(page);
    await failCommand(page, 'home_keeper/complete_task');
    await card.locator('.hk-done').first().click();
    const confirm = page.locator('.hk-confirm-scrim button, .hk-confirm-scrim ha-button');
    if (await confirm.count()) await confirm.last().click();
    await expect(page.getByText('Something went wrong. Please try again.').first()).toBeVisible();
  });

  test.describe('Move', () => {
    let taskId: string | undefined;
    const name = `Move error ${Date.now()}`;

    test.beforeEach(async () => {
      taskId = await createTask({
        name,
        rrule: 'FREQ=WEEKLY;BYDAY=TU,FR',
        anchor: new Date(Date.now() + 2 * 86_400_000).toISOString(),
      });
    });
    test.afterEach(async () => {
      await deleteTask(taskId);
    });

    test('a refusal after the dialog closed shows a message @responsive', async ({ page }) => {
      const card = await openCardDashboard(page);
      const row = card.locator('.hk-row', { hasText: name }).first();
      await expect(row).toBeVisible();
      await failCommand(page, 'home_keeper/move_occurrence', true);
      await row.locator('.hk-defer-snooze').click();
      const dialog = page.locator('ha-dialog[open]').first();
      await dialog.locator('.hk-later-row').nth(1).click();
      await dialog.locator('ha-button[slot="primaryAction"]').click();
      // Close the dialog while the move is in flight, then let the refusal come.
      await dialog.locator('ha-button[slot="secondaryAction"]').click();
      await expect(page.locator('ha-dialog[open]')).toHaveCount(0);
      await page.evaluate(() => (window as any).__release());
      await expect(page.getByText('Refused on purpose').first()).toBeVisible();
    });
  });
});
