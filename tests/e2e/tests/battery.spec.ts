import { test, expect } from '@playwright/test';
import { openPanel, openTaskTab, trackPanelErrors } from './helpers';
import { ASSET, PART, TASK } from '../fixture-ids';

/**
 * E2E coverage for condition-driven (triggered) tasks — the model behind the
 * Battery Notes glue. The seed data has one *active* battery task
 * (`${TASK.doorBattery}`, due-now) and two *dormant* ones (`${TASK.smokeBattery}`,
 * `${TASK.thermostatBattery}`, monitored/not-due), all managed by "Battery Notes".
 */
test.describe('Home Keeper panel — triggered / battery tasks', { tag: '@responsive' }, () => {
  test('an active battery task shows overdue + Managed by Battery Notes', async ({ page }) => {
    const errors = trackPanelErrors(page);
    await openPanel(page);
    const panel = page.locator('home-keeper-panel').first();
    const card = panel.locator('ha-card.hk-card', { hasText: 'Front door sensor' }).first();
    await expect(card).toBeVisible();
    // Due-now -> overdue chip; managed -> "Managed by Battery Notes" chip.
    await expect(card.locator('ha-assist-chip.hk-overdue')).toBeVisible();
    await expect(card.locator('ha-assist-chip.hk-managed')).toContainText('Battery Notes');
    // It carries a quick "Done" (mark replaced) action while armed.
    await expect(card.locator('.done-btn')).toBeVisible();
    expect(errors, `panel errors:\n${errors.join('\n')}`).toHaveLength(0);
  });

  test('dormant battery tasks live in a collapsed Monitored section', async ({ page }) => {
    await openPanel(page);
    const panel = page.locator('home-keeper-panel').first();
    const monitored = panel.locator('details.hk-group[data-group-key="status:monitored"]');
    await expect(monitored).toBeVisible();
    // Collapsed by default (out of the way), so its cards aren't visible yet.
    await expect(monitored).not.toHaveAttribute('open', /.*/);
    // Expanding reveals the dormant tasks; a dormant one shows "Monitored" and has
    // no quick "Done" action (nothing to mark done until its battery goes low).
    await monitored.locator('summary').click();
    // The badge counts what's actually in the section. Asserted against the rendered
    // cards rather than a hard-coded number, so seeding an unrelated dormant task
    // (e.g. a usage-meter task) doesn't fail this battery test.
    const cardCount = await monitored.locator('ha-card.hk-card').count();
    expect(cardCount).toBeGreaterThanOrEqual(2);
    await expect(monitored.locator('.hk-group-count')).toHaveText(String(cardCount));
    const smoke = monitored.locator('ha-card.hk-card', { hasText: 'smoke alarm' }).first();
    await expect(smoke).toBeVisible();
    await expect(smoke).toContainText('Monitored');
    await expect(smoke.locator('.done-btn')).toHaveCount(0);
  });

  test('an active battery task detail shows monitored schedule + replacement history', async ({
    page,
  }) => {
    const errors = trackPanelErrors(page);
    await openPanel(page);
    const panel = page.locator('home-keeper-panel').first();
    await panel.locator(`.detail-open[data-detail-id="${TASK.doorBattery}"]`).click();
    await expect(panel.locator('#back-btn')).toBeVisible();
    // Schedule row reads "Monitored", not a recurrence rule.
    await expect(panel).toContainText('Monitored');
    // The replacement history (cadence) is listed, on its own tab.
    await openTaskTab(panel, 'history');
    await expect(panel.locator('.hk-hist-list li').first()).toBeVisible();
    // Editing a managed triggered task offers no recurrence/cadence editor.
    await panel.locator('.d-edit').click();
    await expect(panel.locator('#hk-task-form')).toBeVisible();
    // The recurrence section is absent (no schedule to choose) for a triggered task. The
    // person section stays: any user can assign a managed task (#561).
    await expect(panel.locator('#hk-task-form-assignment')).toBeVisible();
    await expect(panel.locator('#hk-task-form-schedule')).toHaveCount(0);
    await expect(panel.locator('#hk-task-form-cadence')).toHaveCount(0);
    expect(errors, `panel errors:\n${errors.join('\n')}`).toHaveLength(0);
  });

  test('the part chip opens the linked part on its appliance page', async ({ page }) => {
    const errors = trackPanelErrors(page);
    await openPanel(page);
    const panel = page.locator('home-keeper-panel').first();
    const card = panel.locator(`ha-card.hk-card[data-id="${TASK.doorBattery}"]`);
    const chip = card.locator('ha-assist-chip.hk-part-chip');
    // The row has room for a short chip; the full line is its tooltip.
    await expect(chip).toContainText('AAA · 2 left');
    await expect(chip).toHaveAttribute('title', 'Takes 2 AAA · 2 left');
    await chip.click();
    // The chip opens the part, not the task its row belongs to.
    await expect(page).toHaveURL(
      new RegExp(`/home-keeper/appliances/${ASSET.batteries}/parts/${PART.aaa}$`),
    );
    const row = panel.locator(`.hk-part-row[data-part-row="${PART.aaa}"]`);
    await expect(row).toHaveClass(/hk-part-focus/);
    await expect(row).toBeInViewport();
    await expect(panel.locator('.hk-part-focus')).toHaveCount(1);
    // A drill-in: Back returns to the task list.
    await page.goBack();
    await expect(card).toBeVisible();
    expect(errors, `panel errors:\n${errors.join('\n')}`).toHaveLength(0);
  });

  test('a dormant battery task detail offers no Done action', async ({ page }) => {
    // The dormant task lives in the collapsed Monitored section, so deep-link
    // straight to its detail page rather than clicking a hidden row.
    await page.goto(`/home-keeper/tasks/${TASK.smokeBattery}`, { waitUntil: 'domcontentloaded' });
    const panel = page.locator('home-keeper-panel').first();
    await panel.waitFor({ state: 'attached', timeout: 45_000 });
    await expect(panel.locator('#back-btn')).toBeVisible();
    await expect(panel).toContainText('Monitored');
    // Dormant -> no "Done" button on the detail page (only when armed).
    await expect(panel.locator('.d-done')).toHaveCount(0);
  });
});
