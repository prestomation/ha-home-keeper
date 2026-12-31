import { test, expect } from '@playwright/test';
import {
  BINS,
  openProfile,
  PERSON_PROFILES,
  pickRotation,
  seedProfiles,
  seedRotationTask,
} from '../household';
import {
  callService,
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

  test.describe('a profile for a person', () => {
    let restore: () => Promise<void>;
    test.beforeEach(async () => {
      restore = await seedProfiles(PERSON_PROFILES);
    });
    test.afterEach(async () => {
      await restore();
    });

    test('the list follows the task to the next person', async ({ page }) => {
      id = await seedRotationTask();
      await openPanel(page);
      const panel = page.locator('home-keeper-panel').first();
      await openListFilters(panel);
      const select = panel.locator('select[data-profile-filter]');
      const row = panel.locator(`ha-card.hk-card[data-id="${id}"]`);
      await select.selectOption('person-ben');
      await expect(row).toHaveCount(0);
      await select.selectOption('person-ana');
      await expect(row).toHaveCount(1);

      await panel.locator(`.done-btn[data-id="${id}"]`).click();
      await expect(row).toHaveCount(0);
      await select.selectOption('person-ben');
      await expect(row).toHaveCount(1);
      await select.selectOption('person-nobody');
      await expect(row).toHaveCount(0);
    });

    test('the form shows the persons and saves a pick', async ({ page }) => {
      const card = await openProfile(page, 'For Ana');
      const [include, exclude] = [0, 1].map((n) =>
        card.locator('ha-selector-entity').nth(n),
      );
      await expect(card).toContainText('Assigned person');
      await expect(card).toContainText('Exclude assigned person');
      await expect(include).toContainText('Ana');
      await exclude.getByRole('button').last().click();
      await page.locator('ha-combo-box-item').filter({ hasText: 'Cy' }).first().click();
      await expect(exclude).toContainText('Cy');
      await expect(async () => {
        const reply = await callService('home_keeper', 'list_profiles', {}, true);
        const saved = reply.profiles.find((p: { id: string }) => p.id === 'person-ana');
        expect(saved.filter.assignees).toEqual(['person.ana']);
        expect(saved.filter.exclude_assignees).toEqual(['person.cy']);
      }).toPass({ timeout: 15_000 });
    });
  });

  test('the card row shows the person', async ({ page }) => {
    id = await seedRotationTask();
    await openCardDashboard(page);
    const row = page.locator(`home-keeper-card .hk-row[data-task-id="${id}"]`).first();
    await expect(row.locator('ha-assist-chip.hk-assignee')).toHaveAttribute('label', 'Ana');
  });
});
