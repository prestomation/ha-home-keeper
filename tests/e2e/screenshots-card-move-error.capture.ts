/**
 * One-off screenshot capture for the card's Move error. Not part of the e2e suite (the
 * filename is not *.spec.ts). Run with:
 *   SHOT_DIR=../../docs/images npx playwright test \
 *     --config=screenshots-card-move-error.config.ts
 *
 * The backend refuses a move after the user closed the dialog. The card shows the
 * refusal as a message.
 */
import { expect, test } from '@playwright/test';
import { createTask, deleteTask, failCommand, openCardDashboard } from './tests/helpers';
import { docShot } from './shots';
import { PHONE } from './viewports';

test('capture the card Move error', async ({ page }) => {
  const name = 'Take bins out';
  const id = await createTask({
    name,
    rrule: 'FREQ=WEEKLY;BYDAY=TU,FR',
    anchor: new Date(Date.now() + 2 * 86_400_000).toISOString(),
  });
  try {
    const shot = async (mobile: boolean) => {
      const card = await openCardDashboard(page);
      const row = card.locator('.hk-row', { hasText: name }).first();
      await expect(row).toBeVisible();
      await failCommand(page, 'home_keeper/move_occurrence', true);
      await row.locator('.hk-defer-snooze').click();
      const dialog = page.locator('ha-dialog[open]').first();
      await dialog.locator('.hk-later-row').nth(1).click();
      await dialog.locator('ha-button[slot="primaryAction"]').click();
      await dialog.locator('ha-button[slot="secondaryAction"]').click();
      await expect(page.locator('ha-dialog[open]')).toHaveCount(0);
      await page.evaluate(() => (window as any).__release());
      await expect(page.getByText('Refused on purpose').first()).toBeVisible();
      await page.waitForTimeout(400);
      await docShot(page, mobile ? 'card-move-error-mobile-toast' : 'card-move-error-toast');
    };
    await shot(false);
    await page.setViewportSize(PHONE);
    await shot(true);
  } finally {
    await deleteTask(id);
  }
});
