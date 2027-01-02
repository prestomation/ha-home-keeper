import { test, expect, type Locator, type Page } from '@playwright/test';
import {
  callService,
  createTask,
  deleteTask,
  listTasks,
  openPanel,
  openTaskTab,
  trackPanelErrors,
} from './helpers';

/**
 * A meter reading on any completion and skip (#598).
 *
 * The pure rules are in the unit tier. This file checks what only a browser shows: the
 * link and the box in the real dialogs, the focus, and the text in the history.
 */
const NAME = 'Reading probe';

async function openTask(page: Page, id: string): Promise<Locator> {
  await page.goto(`/home-keeper/tasks/${id}`, { waitUntil: 'domcontentloaded' });
  const panel = page.locator('home-keeper-panel').first();
  await expect(panel.locator('.hk-detail-actions .hk-split-caret')).toBeVisible();
  return panel;
}

async function openMenuItem(panel: Locator, item: string): Promise<Locator> {
  await panel.locator('.hk-detail-actions .hk-split-caret').click();
  await panel.locator(`.hk-detail-actions ${item}`).click();
  const dialog = panel.locator('ha-dialog[open]');
  await expect(dialog.getByRole('button', { name: 'Cancel' })).toBeVisible({ timeout: 15_000 });
  return dialog;
}

const stored = async (id: string) => (await listTasks()).find((t) => t.id === id);

test.describe('Meter reading on a completion', { tag: '@responsive' }, () => {
  let id: string;

  test.beforeEach(async () => {
    id = await createTask({
      name: NAME,
      recurrence_type: 'floating',
      interval: 12,
      unit: 'months',
    });
  });
  test.afterEach(async () => {
    await deleteTask(id);
  });

  test('a link opens the box, and the history shows the reading', async ({ page }) => {
    const errors = trackPanelErrors(page);
    await openPanel(page);
    const panel = await openTask(page, id);
    const dialog = await openMenuItem(panel, '.hk-defer-details');
    const box = dialog.locator('.hk-reading-form input');
    await expect(box).toHaveCount(0);
    await dialog.getByRole('button', { name: 'Meter reading' }).click();
    await expect(box).toBeVisible();
    await expect(dialog.locator('.hk-add-reading')).toHaveCount(0);
    // The link is gone, so the keyboard must be in the box.
    await expect(box).toBeFocused();
    await page.keyboard.type('71271');
    await dialog.getByRole('button', { name: 'Mark done' }).click();
    await expect(dialog).toHaveCount(0, { timeout: 10_000 });

    await openTaskTab(panel, 'history');
    const row = panel.locator('.hk-hist-list li').first();
    await expect(row.locator('.hk-hist-chips')).toContainText('at 71,271');

    // The history editor shows the box at once now, with the stored number in it.
    await row.locator('.hk-hist-edit').click();
    await expect(box).toHaveValue('71271');
    await box.fill('71300');
    await dialog.getByRole('button', { name: 'Save' }).click();
    await expect(dialog).toHaveCount(0, { timeout: 10_000 });
    await expect(row.locator('.hk-hist-chips')).toContainText('at 71,300');
    expect(errors, `panel errors:\n${errors.join('\n')}`).toHaveLength(0);
  });

  test('the unit from the task form is beside the box and in the history', async ({ page }) => {
    await callService('home_keeper', 'complete_task', { task_id: id, reading: 500 });
    const panel = await openTask(page, id);
    await panel.locator('.d-edit').click();
    const unit = panel
      .locator('#hk-task-form ha-selector-text')
      .filter({ hasText: 'Reading unit' })
      .locator('input');
    await unit.scrollIntoViewIfNeeded();
    // A cleared box stays on the screen while the user types another unit.
    await unit.fill('mi');
    await unit.fill('');
    await expect(unit).toBeVisible();
    await unit.fill('km');
    await panel.locator('#f-save').click();
    await expect(panel.locator('#hk-form')).toHaveCount(0, { timeout: 10_000 });
    expect((await stored(id))?.reading_unit).toBe('km');

    await openTaskTab(panel, 'history');
    await expect(panel.locator('.hk-hist-list li').first()).toContainText('at 500 km');
    const dialog = await openMenuItem(panel, '.hk-defer-details');
    await expect(dialog.locator('.hk-reading-form')).toContainText('km');
  });

  test('a skip takes a reading', async ({ page }) => {
    const panel = await openTask(page, id);
    const dialog = await openMenuItem(panel, '.hk-defer-skip');
    // A new skip has no link, and the editor of a skip has it.
    await expect(dialog.locator('.hk-add-reading, .hk-reading-form')).toHaveCount(0);
    await dialog.getByRole('button', { name: 'Skip' }).click();
    await expect(dialog).toHaveCount(0, { timeout: 10_000 });
    await openTaskTab(panel, 'history');
    await panel.locator('.hk-hist-list li .hk-hist-skip-edit').first().click();
    await dialog.getByRole('button', { name: 'Meter reading' }).click();
    await dialog.locator('.hk-reading-form input').fill('0');
    await dialog.getByRole('button', { name: 'Save' }).click();
    await expect(dialog).toHaveCount(0, { timeout: 10_000 });
    expect((await stored(id))?.skips.at(-1).reading).toBe(0);
    await expect(panel.locator('.hk-hist-list')).toContainText('at 0');
    // The next skip shows the box at once.
    await openMenuItem(panel, '.hk-defer-skip');
    await expect(dialog.locator('.hk-reading-form input')).toBeVisible();
  });
});
