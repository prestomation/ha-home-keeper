import { test, expect } from '@playwright/test';
import { createTask, deleteTask, openCardDashboard, trackPanelErrors } from './helpers';
import { TASK } from '../fixture-ids';

/**
 * The card gives the keyboard back to its Done button (a11y).
 *
 * A Bombadil run found that after the confirmation of the card closed with Escape the
 * keyboard was on `body`, and that a plain Done dropped it too. The panel returns it,
 * so the card must as well.
 */
test.describe('Home Keeper card — keyboard focus after Done', { tag: '@responsive' }, () => {
  let created: string[] = [];

  test.afterEach(async () => {
    await Promise.all(created.map(deleteTask));
    created = [];
  });

  /** The data-id of the `.hk-done` that has the keyboard, or null. */
  const focusedDone = (card: import('@playwright/test').Locator) =>
    card.evaluate((el) => {
      const a = el.shadowRoot?.activeElement as HTMLElement | null;
      return a?.classList.contains('hk-done') ? (a.dataset.id ?? null) : null;
    });

  test('the confirmation closes with Escape and the keyboard is on Done again', async ({
    page,
  }) => {
    const errors = trackPanelErrors(page);
    const card = await openCardDashboard(page);
    const done = card.locator(`.hk-done[data-id="${TASK.doorBattery}"]`);
    await expect(done).toBeVisible();
    await done.focus();
    await done.click();
    // A battery task has its own question ("Replace battery?"), so the dialog opens.
    const scrim = page.locator('.hk-confirm-scrim');
    await expect(scrim).toBeVisible();
    await page.keyboard.press('Escape');
    await expect(scrim).toHaveCount(0);
    await expect.poll(() => focusedDone(card)).toBe(TASK.doorBattery);
    expect(errors, `card errors:\n${errors.join('\n')}`).toHaveLength(0);
  });

  test('a plain Done keeps the keyboard on the Done button of the row', async ({ page }) => {
    const errors = trackPanelErrors(page);
    // A task that is due again after Done, so its row and its button stay.
    const id = await createTask({
      name: 'Card focus probe',
      recurrence_type: 'floating',
      interval: 1,
      unit: 'days',
    });
    created.push(id);
    const card = await openCardDashboard(page);
    const done = card.locator(`.hk-done[data-id="${id}"]`);
    await expect(done).toBeVisible();
    await done.focus();
    await done.click();
    await expect.poll(() => focusedDone(card)).toBe(id);
    expect(errors, `card errors:\n${errors.join('\n')}`).toHaveLength(0);
  });
});
