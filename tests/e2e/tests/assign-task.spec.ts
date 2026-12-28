import { test, expect } from '@playwright/test';
import { BINS, pickRotation, seedRotationTask } from '../household';
import {
  createTask,
  deleteTask,
  listStates,
  listTasks,
  openCardDashboard,
  openListFilters,
  openPanel,
  trackPanelErrors,
} from './helpers';

/**
 * The person and the rotation of a task (#561), in the browser. The unit tier proves
 * the rules. This spec proves that each surface shows the person, that Done passes the
 * task on, and that the form writes what it shows.
 */
test.describe('Home Keeper — the person of a task', { tag: '@responsive' }, () => {
  let id = '';
  const stored = async () => (await listTasks()).find((task) => task.id === id)!;

  test.afterEach(async () => {
    await deleteTask(id);
    id = '';
  });

  test('Done passes the task to the next person, and Undo gives it back', async ({ page }) => {
    const errors = trackPanelErrors(page);
    id = await seedRotationTask();
    await openPanel(page);
    const panel = page.locator('home-keeper-panel').first();
    await openListFilters(panel);
    await panel.locator('.hk-search-input').fill(BINS);
    const meta = panel.locator(`ha-card.hk-card[data-id="${id}"] .hk-meta`);
    await expect(meta).toContainText('Ana · Every week');

    await panel.locator(`.done-btn[data-id="${id}"]`).click();
    await expect(meta).toContainText('Ben · ');
    // The person of the signed-in user did it, and Ana had it.
    const [entry] = (await stored()).completions;
    const who = (await listStates()).find((s) => s.entity_id === entry.who);
    expect(who?.attributes.user_id).toBeTruthy();
    expect(entry.assignee).toBe('person.ana');

    await page.getByRole('button', { name: 'Undo' }).click();
    await expect(meta).toContainText('Ana · ');
    expect(errors, `panel errors:\n${errors.join('\n')}`).toHaveLength(0);
  });

  test('the task page names the person and the turns', async ({ page }) => {
    id = await seedRotationTask();
    await page.goto(`/home-keeper/tasks/${id}`, { waitUntil: 'domcontentloaded' });
    const panel = page.locator('home-keeper-panel').first();
    await expect(panel.locator('ha-assist-chip.hk-assignee')).toHaveAttribute('label', 'Ana');
    await expect(panel.locator('.hk-subtab-body')).toContainText('Take turns: Ana, Ben, Cy');
  });

  test('the form shows the list of persons with a rotation, and saves a pick', async ({
    page,
  }) => {
    id = await createTask({ name: BINS, interval: 1, unit: 'weeks', assignee: 'person.ben' });
    await page.goto(`/home-keeper/tasks/${id}`, { waitUntil: 'domcontentloaded' });
    const panel = page.locator('home-keeper-panel').first();
    await panel.locator('.d-edit').click();
    const section = panel.locator('#hk-task-form-assignment');
    await expect(section.locator('ha-selector-entity')).toHaveCount(1);
    await expect(section.locator('ha-selector-entity')).toContainText('Ben');

    await pickRotation(page, panel, 'Fewest completions');

    const members = section.locator('ha-selector-entity').nth(1);
    // A click on the row, not keys: a key that comes before the search box has the focus
    // starts a Home Assistant shortcut.
    await members.getByRole('button').last().click();
    await page.locator('ha-combo-box-item').filter({ hasText: 'Cy' }).first().click();
    await expect(members).toContainText('Cy');

    await panel.locator('#f-save').click();
    await expect(panel.locator('#hk-form')).toHaveCount(0, { timeout: 10_000 });
    const task = await stored();
    expect(task.assignee).toBe('person.ben');
    expect(task.rotation).toMatchObject({ mode: 'fewest', members: ['person.cy'] });
  });

  test('the card row shows the person', async ({ page }) => {
    id = await seedRotationTask();
    await openCardDashboard(page);
    const row = page.locator(`home-keeper-card .hk-row[data-task-id="${id}"]`).first();
    await expect(row.locator('ha-assist-chip.hk-assignee')).toHaveAttribute('label', 'Ana');
  });
});
