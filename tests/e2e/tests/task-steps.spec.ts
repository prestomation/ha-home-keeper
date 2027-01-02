import { expect, test, type Locator, type Page } from '@playwright/test';
import {
  callService,
  createTask,
  deleteTask,
  listTasks,
  openCardDashboard,
  openPanel,
  openTaskTab,
  trackPanelErrors,
} from './helpers';

/**
 * The checklist of steps in a task (#658): the boxes, the editor, the count on each
 * surface, and the question of Done. Every test makes its own task and deletes it.
 */
const NAME = 'Winter prep e2e';
const STEPS = ['Close the outdoor tap', 'Drain the hose', 'Cover the pump'];

const step = (panel: Locator, text: string) =>
  panel.locator('.hk-steps-list').getByRole('checkbox', { name: text, exact: true });
const rowTexts = (panel: Locator) =>
  panel
    .locator('.hk-step-row .hk-step-input')
    .evaluateAll((els) => els.map((el) => (el as HTMLInputElement).value));
/** The indent of each row of the editor. */
const levels = (panel: Locator) =>
  panel
    .locator('.hk-step-row')
    .evaluateAll((els) => els.map((el) => (el.classList.contains('hk-step-indented') ? 1 : 0)));
const scrim = (page: Page) => page.locator('.hk-confirm-scrim');

test.describe('Task steps (#658)', { tag: '@responsive' }, () => {
  let taskId: string | undefined;

  test.beforeEach(async () => {
    taskId = await createTask({
      name: NAME,
      interval: 12,
      unit: 'months',
      steps: STEPS.map((text) => ({ text })),
    });
  });
  test.afterEach(async () => {
    await deleteTask(taskId);
  });

  const stored = async () => (await listTasks()).find((t) => t.id === taskId)!;
  const openSteps = async (page: Page): Promise<Locator> => {
    await page.goto(`/home-keeper/tasks/${taskId}/steps`, { waitUntil: 'domcontentloaded' });
    const panel = page.locator('home-keeper-panel').first();
    await expect(panel.locator('.hk-subtab[data-tab="steps"].active')).toBeVisible({
      timeout: 45_000,
    });
    return panel;
  };

  test('a check saves at once and moves the count on each surface', async ({ page }) => {
    const errors = trackPanelErrors(page);
    const panel = await openSteps(page);
    const header = panel.locator('.hk-asset-head .hk-steps-chip');
    await expect(header).toHaveAttribute('label', '0 of 3 steps');

    // The keyboard checks a box, and the focus stays on it for the next one.
    await step(panel, 'Close the outdoor tap').focus();
    await page.keyboard.press('Space');
    await panel.locator('.hk-step', { hasText: 'Cover the pump' }).click();
    await expect(panel.locator('.hk-steps-count')).toHaveText('Steps completed: 2 of 3');
    await expect(header).toHaveAttribute('label', '2 of 3 steps');
    await expect(panel.getByRole('progressbar', { name: 'Steps' })).toHaveAttribute(
      'aria-valuenow',
      '2',
    );
    await expect
      .poll(async () => (await stored()).steps.map((s: any) => s.done))
      .toEqual([true, false, true]);

    await page.reload({ waitUntil: 'domcontentloaded' });
    await expect(step(panel, 'Cover the pump')).toBeChecked({ timeout: 45_000 });
    await expect(step(panel, 'Drain the hose')).not.toBeChecked();

    await openPanel(page);
    const row = panel.locator('#hk-list ha-card', { hasText: NAME });
    await expect(row.locator('.hk-steps-chip')).toHaveAttribute('label', '2/3 steps');
    expect(errors).toEqual([]);
  });

  test('a check from another person shows on the open page', async ({ page }) => {
    const errors = trackPanelErrors(page);
    const panel = await openSteps(page);
    for (const done of [true, false]) {
      await callService('home_keeper', 'check_step', { task_id: taskId, step_id: STEPS[1], done });
      await expect(step(panel, STEPS[1])).toBeChecked({ checked: done });
    }
    expect(errors).toEqual([]);
  });

  test('the editor adds a pasted list, moves a step, and asks before a removal', async ({
    page,
  }) => {
    const errors = trackPanelErrors(page);
    const panel = await openSteps(page);
    await panel.locator('.hk-step', { hasText: 'Close the outdoor tap' }).click();
    await expect(panel.locator('.hk-steps-count')).toHaveText('Steps completed: 1 of 3');
    await panel.getByRole('button', { name: 'Edit steps' }).click();
    const add = panel.getByRole('textbox', { name: 'Add a step' });
    await expect(add).toBeFocused();

    await add.evaluate((el) => {
      const data = new DataTransfer();
      data.setData('text', '- Check the roof\n  - [x] Clean the gutters\n');
      el.dispatchEvent(
        new ClipboardEvent('paste', { clipboardData: data, bubbles: true, cancelable: true }),
      );
    });
    await expect.poll(() => rowTexts(panel)).toEqual([...STEPS, 'Check the roof', 'Clean the gutters']);

    // The nested line of the list is an indented step, so it goes into another group.
    await expect.poll(() => levels(panel)).toEqual([0, 0, 0, 0, 1]);

    // The keyboard stays on the moved step, so 2 presses move it 2 places.
    const up = panel.getByRole('button', { name: 'Move "Clean the gutters" up' });
    await up.focus();
    await page.keyboard.press('Enter');
    await expect(up).toBeFocused();
    await page.keyboard.press('Enter');
    await expect
      .poll(() => rowTexts(panel))
      .toEqual([STEPS[0], STEPS[1], 'Clean the gutters', STEPS[2], 'Check the roof']);

    await panel.getByRole('button', { name: 'Remove "Cover the pump"' }).click();
    await panel.getByRole('button', { name: 'Save' }).click();
    await expect(scrim(page).locator('#hk-confirm-title')).toContainText('Cover the pump');
    await scrim(page).getByRole('button', { name: 'Remove step' }).click();
    await expect(panel.locator('.hk-steps-count')).toHaveText('Steps completed: 1 of 3');
    await expect(step(panel, 'Close the outdoor tap')).toBeChecked();
    expect((await stored()).steps.map((s: any) => s.text)).toEqual([
      STEPS[0],
      STEPS[1],
      'Clean the gutters',
      'Check the roof',
    ]);
    expect((await stored()).steps.map((s: any) => s.indent)).toEqual([0, 0, 1, 0]);
    expect(errors).toEqual([]);
  });

  test('an indent from the button and from the keyboard, and a group that moves', async ({
    page,
  }) => {
    const errors = trackPanelErrors(page);
    const panel = await openSteps(page);
    await panel.getByRole('button', { name: 'Edit steps' }).click();
    const text = (n: number) => panel.locator('.hk-step-row .hk-step-input').nth(n);
    await expect(panel.getByRole('button', { name: `Indent "${STEPS[0]}"` })).toBeDisabled();

    // Tab through the page goes past each row, because it selects the text.
    await text(0).focus();
    for (let i = 0; i < 8; i += 1) await page.keyboard.press('Tab');
    await expect.poll(() => levels(panel)).toEqual([0, 0, 0]);

    await panel.getByRole('button', { name: `Indent "${STEPS[1]}"` }).click();
    await expect.poll(() => levels(panel)).toEqual([0, 1, 0]);
    await expect(
      panel.getByRole('button', { name: `Remove the indent of "${STEPS[1]}"` }),
    ).toBeFocused();

    await text(2).focus();
    await page.keyboard.press('Home');
    await page.keyboard.press('Tab');
    await expect.poll(() => levels(panel)).toEqual([0, 1, 1]);
    await expect(text(2)).toBeFocused();
    await page.keyboard.press('Shift+Tab');
    await expect.poll(() => levels(panel)).toEqual([0, 1, 0]);
    await expect(text(2)).toBeFocused();

    // The indented step has less room on its left side, and its text stays readable.
    const box = async (n: number) => (await text(n).boundingBox())!;
    expect((await box(1)).x).toBeGreaterThan((await box(0)).x);
    expect((await box(1)).width).toBeGreaterThan(200);

    await panel.getByRole('button', { name: `Move "${STEPS[2]}" up` }).click();
    await expect.poll(() => rowTexts(panel)).toEqual([STEPS[2], STEPS[0], STEPS[1]]);
    await panel.getByRole('button', { name: 'Save' }).click();
    const items = panel.locator('.hk-steps-list > li');
    await expect(items.nth(2)).toHaveAttribute('aria-level', '2');
    await expect(panel.locator('.hk-steps-count')).toHaveText('Steps completed: 0 of 2');
    expect((await stored()).steps.map((s: any) => s.indent)).toEqual([0, 0, 1]);
    expect(errors).toEqual([]);
  });

  test('a group shows and sets the checks of its sub-steps', async ({ page }) => {
    const errors = trackPanelErrors(page);
    await callService('home_keeper', 'update_task', {
      task_id: taskId,
      steps: ['Roof', 'Gutters', 'Tiles', 'Salt'].map((text, i) => ({
        text,
        indent: i === 1 || i === 2 ? 1 : 0,
      })),
    });
    const panel = await openSteps(page);
    const count = panel.locator('.hk-steps-count');
    const done = async () => (await stored()).steps.map((s: any) => s.done);

    await step(panel, 'Gutters').check();
    await expect(step(panel, 'Roof')).toBeChecked({ indeterminate: true });
    await expect(panel.locator('.hk-steps-list')).toMatchAriaSnapshot(
      '- checkbox "Roof" [checked=mixed]',
    );
    await expect(count).toHaveText('Steps completed: 1 of 3');

    // A tap on the partly checked step checks the rest.
    await panel.locator('.hk-step', { hasText: 'Roof' }).click();
    for (const name of ['Roof', 'Gutters', 'Tiles']) await expect(step(panel, name)).toBeChecked();
    await expect(count).toHaveText('Steps completed: 2 of 3');
    await expect.poll(done).toEqual([true, true, true, false]);
    await step(panel, 'Tiles').uncheck();
    await expect.poll(done).toEqual([false, true, false, false]);

    await page.reload({ waitUntil: 'domcontentloaded' });
    await expect(step(panel, 'Roof')).toBeChecked({ indeterminate: true, timeout: 45_000 });
    await step(panel, 'Roof').focus();
    await page.keyboard.press('Space');
    await expect.poll(done).toEqual([true, true, true, false]);
    await page.keyboard.press('Space');
    await expect.poll(done).toEqual([false, false, false, false]);
    await expect(count).toHaveText('Steps completed: 0 of 3');
    expect(errors).toEqual([]);
  });

  test('Done asks while a step is open, clears the steps, and Undo puts them back', async ({
    page,
  }) => {
    const errors = trackPanelErrors(page);
    const panel = await openSteps(page);
    await panel.locator('.hk-step', { hasText: 'Drain the hose' }).click();
    await expect(panel.locator('.hk-steps-count')).toHaveText('Steps completed: 1 of 3');

    const done = panel.locator('.hk-detail-actions .d-done');
    await done.click();
    await expect(scrim(page).locator('#hk-confirm-title')).toHaveText(
      `Complete "${NAME}" with 2 open steps?`,
    );
    await scrim(page).getByRole('button', { name: 'Cancel' }).click();
    expect((await stored()).completions).toEqual([]);

    await done.click();
    await scrim(page).getByRole('button', { name: 'Complete task' }).click();
    await expect(panel.locator('.hk-steps-count')).toHaveText('Steps completed: 0 of 3');
    const toast = page.locator('ha-toast');
    await toast.getByText('Undo', { exact: true }).click();
    await expect(panel.locator('.hk-steps-count')).toHaveText('Steps completed: 1 of 3');
    await expect(step(panel, 'Drain the hose')).toBeChecked();

    // Each step is done now, so Done asks nothing.
    await panel.locator('.hk-step', { hasText: STEPS[0] }).click();
    await panel.locator('.hk-step', { hasText: STEPS[2] }).click();
    await expect(panel.locator('.hk-steps-count')).toHaveText('Steps completed: 3 of 3');
    await expect.poll(async () => (await stored()).completions.length).toBe(0);
    await done.click();
    await expect(panel.locator('.hk-steps-count')).toHaveText('Steps completed: 0 of 3');
    await expect(scrim(page)).toHaveCount(0);
    await openTaskTab(panel, 'history');
    await expect(panel.locator('.hk-hist-list')).toContainText('3 of 3 steps');
    expect(errors).toEqual([]);
  });

  test('the card shows the count, and its Done asks first', async ({ page }) => {
    const card = await openCardDashboard(page);
    const row = card.locator('.hk-row', { hasText: NAME });
    await expect(row.locator('.hk-steps-chip')).toHaveAttribute('label', '0 of 3 steps');
    await expect(row.getByRole('checkbox')).toHaveCount(0);
    await row.locator('.hk-done').click();
    await expect(scrim(page)).toContainText('Steps completed: 0 of 3.');
    await scrim(page).getByRole('button', { name: 'Complete task' }).click();
    await expect.poll(async () => (await stored()).completions.length).toBe(1);
  });
});
