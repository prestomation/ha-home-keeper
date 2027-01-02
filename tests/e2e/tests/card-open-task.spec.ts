import { resolve } from 'path';
import { test, expect, type Locator, type Page } from '@playwright/test';
import {
  callService,
  createTask,
  DASHBOARD,
  daysFromNow,
  deleteTask,
  listTasks,
  openCardDashboard,
  PANEL_URL,
  trackPanelErrors,
} from './helpers';
import { TASK } from '../fixture-ids';

/** #702: a tap on the left part of a card row opens the page of the task. */
const VIEWER_STATE = resolve(__dirname, '../.auth/viewer-state.json');
const atPath = (path: string) => (url: URL) => url.pathname === path;
const pageOf = (id: string) => `${PANEL_URL}/tasks/${id}`;
const rowOf = (card: Locator, id: string) => card.locator(`.hk-row[data-task-id="${id}"]`);

/**
 * Scroll to *part* of the row of a task, and return the box of the row and of the part.
 * This is 1 step in the page and starts from the card, which stays. With more steps, the
 * card can draw its rows again between them, for example after a change of a task, and
 * then the element is gone.
 */
const scrollAndMeasure = (card: Locator, id: string, part: string) =>
  card.evaluate(
    (c, [rowSel, partSel]) => {
      const row = c.shadowRoot!.querySelector(rowSel)!;
      const el = row.querySelector(partSel)!;
      el.scrollIntoView({ block: 'nearest' });
      const boxOf = (e: Element) => e.getBoundingClientRect().toJSON() as DOMRect;
      return { rowBox: boxOf(row), partBox: boxOf(el) };
    },
    [`.hk-row[data-task-id="${id}"]`, part],
  );

async function expectTaskPage(page: Page, id: string, name: string): Promise<void> {
  await page.waitForURL(atPath(pageOf(id)));
  await expect(page.locator('home-keeper-panel .hk-detail-title')).toContainText(name);
}

async function backToDashboard(page: Page): Promise<void> {
  await page.locator('home-keeper-panel #back-btn').click();
  await page.waitForURL(atPath(DASHBOARD));
  await expect(page.locator('home-keeper-card .hk-row').first()).toBeVisible();
}

test.describe('A tap on a card row (#702)', () => {
  let created: string[] = [];
  let assetId: string | undefined;

  test.afterEach(async () => {
    if (assetId) await callService('home_keeper', 'delete_asset', { asset_id: assetId });
    assetId = undefined;
    await Promise.all(created.map(deleteTask));
    created = [];
  });

  test('the name, schedule and status chip open the task, and Back returns @responsive', async ({
    page,
  }) => {
    const errors = trackPanelErrors(page);
    const card = await openCardDashboard(page);
    const row = rowOf(card, TASK.fridgeFilter);
    for (const part of ['.hk-name-link', '.hk-meta', '.hk-chips > ha-assist-chip']) {
      await row.locator(part).first().click();
      await expectTaskPage(page, TASK.fridgeFilter, 'Replace fridge filter');
      await backToDashboard(page);
    }
    expect(errors, errors.join('\n')).toHaveLength(0);
  });

  test('a tap during a load opens the task @responsive', async ({ page }) => {
    const errors = trackPanelErrors(page);
    const card = await openCardDashboard(page);
    await rowOf(card, TASK.fridgeFilter).locator('.hk-name-link').hover();
    await page.mouse.down();
    // The load gives the card new data while the button is down.
    await card.evaluate((c) => (c as unknown as { _refresh(): Promise<void> })._refresh());
    await page.mouse.up();
    await expectTaskPage(page, TASK.fridgeFilter, 'Replace fridge filter');
    expect(errors, errors.join('\n')).toHaveLength(0);
  });

  test('the space around Done does not open or complete the task @responsive', async ({ page }) => {
    const card = await openCardDashboard(page);
    const { rowBox: box, partBox: done } = await scrollAndMeasure(
      card,
      TASK.fridgeFilter,
      '.hk-done',
    );
    const before = (await listTasks()).find((t) => t.id === TASK.fridgeFilter)!;
    // Below Done, and in the gap between Done and the edge of the row.
    await page.mouse.click(done.x + done.width / 2, box.y + box.height - 2);
    await page.mouse.click(box.x + box.width - 2, done.y + done.height / 2);
    await page.waitForTimeout(500);
    expect(new URL(page.url()).pathname).toBe(DASHBOARD);
    const after = (await listTasks()).find((t) => t.id === TASK.fridgeFilter)!;
    expect(after.completions).toEqual(before.completions);
  });

  test('the keyboard opens the task from its name, with a focus ring', async ({ page }) => {
    const card = await openCardDashboard(page);
    const link = rowOf(card, TASK.fridgeFilter).locator('.hk-name-link');
    await link.focus();
    await page.keyboard.press('Shift+Tab');
    await page.keyboard.press('Tab');
    await expect(link).toBeFocused();
    await expect(link).toHaveCSS('outline-style', 'solid');
    await page.keyboard.press('Enter');
    await expectTaskPage(page, TASK.fridgeFilter, 'Replace fridge filter');
    await backToDashboard(page);
  });

  test('a middle click on the name opens a new tab', async ({ page, context }) => {
    const card = await openCardDashboard(page);
    const tab = context.waitForEvent('page');
    await rowOf(card, TASK.fridgeFilter).locator('.hk-name-link').click({ button: 'middle' });
    await expectTaskPage(await tab, TASK.fridgeFilter, 'Replace fridge filter');
    expect(new URL(page.url()).pathname).toBe(DASHBOARD);
  });

  test('a text selection stays on the dashboard', async ({ page }) => {
    const card = await openCardDashboard(page);
    const { partBox: box } = await scrollAndMeasure(card, TASK.fridgeFilter, '.hk-meta');
    await page.mouse.move(box.x + 2, box.y + box.height / 2);
    await page.mouse.down();
    await page.mouse.move(box.x + 100, box.y + box.height / 2, { steps: 5 });
    await page.mouse.up();
    await page.waitForTimeout(500);
    expect(new URL(page.url()).pathname).toBe(DASHBOARD);
  });

  test('a link in a rendered note keeps its own action', async ({ page, context }) => {
    const id = await createTask({
      name: 'Card note link',
      interval: 1,
      unit: 'days',
      notes: 'Read [the manual](https://example.com/manual) first',
    });
    created.push(id);
    await context.route('https://example.com/**', (route) => route.fulfill({ body: 'manual' }));
    await openCardDashboard(page);
    // The second card shows the notes.
    const row = rowOf(page.locator('home-keeper-card').nth(1), id);
    const tab = context.waitForEvent('page');
    await row.locator('.hk-notes a').click();
    await (await tab).waitForURL('https://example.com/manual');
    expect(new URL(page.url()).pathname).toBe(DASHBOARD);
    await row.locator('.hk-notes').getByText('first').click({ position: { x: 5, y: 5 } });
    await expectTaskPage(page, id, 'Card note link');
  });

  test('each kind of row opens its page', async ({ page }) => {
    test.setTimeout(180_000);
    const off = await createTask({ name: 'Card row off', interval: 1, unit: 'days', enabled: false });
    const later = await createTask({
      name: 'Card row one-off',
      recurrence_type: 'one-off',
      due: daysFromNow(3),
    });
    const done = await createTask({
      name: 'Card row completed',
      recurrence_type: 'one-off',
      due: daysFromNow(1),
    });
    created.push(off, later, done);
    await callService('home_keeper', 'complete_task', { task_id: done });
    await callService('home_keeper', 'add_asset', {
      name: 'Card row appliance',
      parts: [{ name: 'Cartridge', type: 'consumable', stock: 0, reorder_at: 1, create_buy_task: true }],
    });
    const { assets } = await callService('home_keeper', 'list_assets', {}, true);
    assetId = assets.find((a: { name: string }) => a.name === 'Card row appliance').id;
    const isBuy = (t: Record<string, any>) => t.source?.buy?.asset_id === assetId;
    await expect.poll(async () => (await listTasks()).some(isBuy)).toBe(true);
    const buy = (await listTasks()).find(isBuy)!.id;
    const card = await openCardDashboard(page);
    const names = Object.fromEntries((await listTasks()).map((t) => [t.id, t.name]));
    const showAll = () =>
      page.locator('home-keeper-card').first().evaluate((el: any) =>
        el.setConfig({ ...el._config, filter: 'all', show_disabled: true, max_items: 0 }),
      );
    // A monitored battery, a use task, its replacement task, 2 managed tasks, a task that
    // is off, a one-off that is open, 1 that is completed and a buy task.
    for (const id of [
      TASK.smokeBattery,
      TASK.wearJacket,
      TASK.renewDwr,
      TASK.doorBattery,
      TASK.buddyMedicine,
      off,
      later,
      done,
      buy,
    ]) {
      await showAll();
      await rowOf(card, id).locator('.hk-name-link').click();
      await expectTaskPage(page, id, names[id]);
      await backToDashboard(page);
    }
  });
});

test.describe('A tap on a card row as a user who is not an admin (#702)', () => {
  test.use({ storageState: VIEWER_STATE });

  test('opens the task, and Back returns to the dashboard', async ({ page }) => {
    const card = await openCardDashboard(page);
    await rowOf(card, TASK.fridgeFilter).locator('.hk-meta').click();
    await expectTaskPage(page, TASK.fridgeFilter, 'Replace fridge filter');
    await backToDashboard(page);
  });
});
