import { test, expect, Locator, Page } from '@playwright/test';
import { callService, createTask, daysFromNow, deleteTask } from './helpers';
import { gapView, withDashboard } from './temp-dashboard';
import { PHONE } from '../viewports';

/**
 * A card with **Hide card when empty** gives its space back (#780).
 *
 * Home Assistant puts each card in a `hui-card`, and a Sections view puts that in a grid
 * cell. Only a real dashboard shows if they go away too, so each test measures them.
 */
const DASH = 'hk-hidden-e2e';
const LABEL = 'e2e-hidden-card';
const HK = {
  type: 'custom:home-keeper-card',
  title: 'Hidden card',
  filter: 'today',
  labels: [LABEL],
  hide_when_empty: true,
};
const ids: string[] = [];

/** A daily task that is due at *due*: its last completion is 1 day before. */
async function addTask(due = Date.now()): Promise<string> {
  const id = await createTask({
    name: 'Hidden card task',
    recurrence_type: 'floating',
    interval: 1,
    unit: 'days',
    labels: [LABEL],
    last_completed: new Date(due - 86_400_000).toISOString(),
  });
  ids.push(id);
  return id;
}

test.afterEach(async () => {
  while (ids.length) await deleteTask(ids.pop());
});

const marker = (page: Page, text: string): Locator =>
  page.locator('hui-markdown-card', { hasText: text });

/** The empty space between the card above and the card below. */
async function gap(page: Page): Promise<number> {
  const above = await marker(page, 'Above').boundingBox();
  const below = await marker(page, 'Below').boundingBox();
  if (!above || !below) throw new Error('a marker card is not on the page');
  return below.y - (above.y + above.height);
}

/** The heights of the wrapper of the card, and of its grid cell if it has one. */
async function wrapperHeights(page: Page): Promise<number[]> {
  return page.locator('home-keeper-card').evaluate((el) => {
    const wrapper = el.closest('hui-card')!;
    const cell = wrapper.closest('.card');
    return [wrapper, cell].filter((x) => x).map((x) => x!.getBoundingClientRect().height);
  });
}

async function expectGone(page: Page): Promise<void> {
  await expect(page.locator('home-keeper-card')).toBeHidden({ timeout: 45_000 });
  await expect.poll(async () => Math.max(...(await wrapperHeights(page)))).toBe(0);
  // 1 gap between 2 cards is 8 to 16 px. A kept cell or a kept margin is more.
  await expect.poll(() => gap(page)).toBeLessThanOrEqual(16);
}

async function expectBack(page: Page): Promise<void> {
  await expect(page.locator('home-keeper-card .hk-row')).toHaveCount(1, { timeout: 15_000 });
  await expect(page.locator('home-keeper-card .hk-row')).toBeVisible();
  expect(Math.min(...(await wrapperHeights(page)))).toBeGreaterThan(50);
  expect(await gap(page)).toBeGreaterThan(50);
}

for (const kind of ['sections', 'masonry'] as const) {
  test(`gives its space back in a ${kind} view, and comes back with a task`, async ({ page }) => {
    // A phone has 1 column, so the 3 cards are always above each other.
    await page.setViewportSize(PHONE);
    await withDashboard(page, DASH, [gapView(kind, HK)], async () => {
      await page.goto(`/${DASH}/0`, { waitUntil: 'domcontentloaded' });
      await expect(marker(page, 'Below')).toBeVisible({ timeout: 45_000 });
      await expectGone(page);
      const id = await addTask();
      await expectBack(page);
      // The task is due each day. Done moves it to tomorrow, so the card goes away.
      await page.locator(`home-keeper-card .hk-done[data-id="${id}"]`).click();
      await expectGone(page);
    });
  });
}

for (const stack of ['vertical-stack', 'horizontal-stack', 'grid']) {
  test(`gives its space back in a ${stack}`, async ({ page }) => {
    const md = (content: string) => ({ type: 'markdown', content });
    const inner = { type: stack, cards: [md('Left'), HK, md('Right')] };
    await withDashboard(page, DASH, [gapView('sections', inner)], async () => {
      await page.goto(`/${DASH}/0`, { waitUntil: 'domcontentloaded' });
      await expect(marker(page, 'Right')).toBeVisible({ timeout: 45_000 });
      await expect(page.locator('home-keeper-card')).toBeHidden({ timeout: 45_000 });
      await expect.poll(async () => Math.max(...(await wrapperHeights(page)).slice(0, 1))).toBe(0);
      const left = (await marker(page, 'Left').boundingBox())!;
      const right = (await marker(page, 'Right').boundingBox())!;
      const space =
        stack === 'vertical-stack'
          ? right.y - (left.y + left.height)
          : right.x - (left.x + left.width);
      expect(space).toBeGreaterThanOrEqual(0);
      expect(space).toBeLessThanOrEqual(16);
      await addTask();
      await expect(page.locator('home-keeper-card .hk-row')).toBeVisible({ timeout: 15_000 });
    });
  });
}

test('comes back after another view was open, and sends no event without a change', async ({
  page,
}) => {
  const other = { title: 'Other', cards: [{ type: 'markdown', content: 'Other view' }] };
  await page.setViewportSize(PHONE);
  await withDashboard(page, DASH, [gapView('sections', HK), other], async () => {
    const go = (view: number) =>
      page.evaluate((path) => {
        history.pushState(null, '', path);
        window.dispatchEvent(new CustomEvent('location-changed', { detail: { replace: false } }));
      }, `/${DASH}/${view}`);
    await page.goto(`/${DASH}/0`, { waitUntil: 'domcontentloaded' });
    await expect(marker(page, 'Below')).toBeVisible({ timeout: 45_000 });
    await expectGone(page);

    // 50 state updates and 5 loads with no change send nothing.
    const sent = await page.locator('home-keeper-card').evaluate(async (el) => {
      const card = el as HTMLElement & { _refresh(): Promise<void> };
      let n = 0;
      el.addEventListener('card-visibility-changed', () => (n += 1));
      const wrapper = el.closest('hui-card') as HTMLElement & { hass: object };
      for (let i = 0; i < 50; i += 1) {
        wrapper.hass = { ...wrapper.hass };
        await new Promise((r) => requestAnimationFrame(r));
      }
      for (let i = 0; i < 5; i += 1) await card._refresh();
      return n;
    });
    expect(sent).toBe(0);

    await go(1);
    await expect(marker(page, 'Other view')).toBeVisible();
    await expect(page.locator('home-keeper-card')).toHaveCount(0);
    await addTask();
    await go(0);
    await expectBack(page);
  });
});

test('stays on the page in edit mode and in the preview of the card editor', async ({ page }) => {
  const stack = { type: 'vertical-stack', cards: [{ type: 'markdown', content: 'Top' }, HK] };
  const views = [gapView('sections', HK), gapView('masonry', HK), gapView('sections', stack)];
  const card = page.locator('hui-view home-keeper-card');
  await withDashboard(page, DASH, views, async () => {
    for (const view of views.keys()) {
      await page.goto(`/${DASH}/${view}?edit=1`, { waitUntil: 'domcontentloaded' });
      await expect(card.locator('.hk-empty')).toBeVisible({ timeout: 45_000 });
    }

    // The end of edit mode hides the card, and the start shows it again.
    await page.goto(`/${DASH}/0?edit=1`, { waitUntil: 'domcontentloaded' });
    await expect(card.locator('.hk-empty')).toBeVisible({ timeout: 45_000 });
    await page.getByRole('button', { name: 'Done', exact: true }).click();
    await expectGone(page);

    await page.goto(`/${DASH}/0?edit=1`, { waitUntil: 'domcontentloaded' });
    await expect(card.locator('.hk-empty')).toBeVisible({ timeout: 45_000 });
    // The edit button shows only under the mouse pointer.
    await page
      .locator('hui-card-edit-mode', { has: page.locator('home-keeper-card') })
      .locator('.control')
      .dispatchEvent('click');
    const preview = page.locator('hui-dialog-edit-card home-keeper-card');
    await expect(preview.locator('.hk-empty')).toBeVisible({ timeout: 15_000 });
  });
});

test('shows a task of tomorrow after midnight without a reload', async ({ page }) => {
  const now = new Date(daysFromNow(0));
  // 23:59:30 today in the time zone of the test Home Assistant.
  const wall = now.toLocaleTimeString('en-GB', { timeZone: 'America/New_York' });
  const [h, m, s] = wall.split(':').map(Number);
  const midnight = now.getTime() + (86_400 - (h * 3600 + m * 60 + s)) * 1000;
  await page.setViewportSize(PHONE);
  await withDashboard(page, DASH, [gapView('sections', HK)], async () => {
    await addTask(midnight + 12 * 3_600_000);
    await page.clock.install({ time: midnight - 30_000 });
    await page.goto(`/${DASH}/0`, { waitUntil: 'domcontentloaded' });
    await expect(marker(page, 'Below')).toBeVisible({ timeout: 45_000 });
    await expectGone(page);
    await page.clock.fastForward(60_000);
    await expectBack(page);
  });
});

// The `attribute` key of a visibility condition needs Home Assistant 2026.5.
test('follows a numeric_state visibility condition of Home Assistant', async ({ page }) => {
  await callService('homeassistant', 'update_entity', { entity_id: 'sensor.home_keeper_tasks' });
  const { hide_when_empty: _off, ...plain } = HK;
  await page.setViewportSize(PHONE);
  await withDashboard(page, DASH, [], async (save) => {
    const count = () =>
      page.evaluate(
        () =>
          (document.querySelector('home-assistant') as any).hass.states['sensor.home_keeper_tasks']
            .attributes.due_today as number,
      );
    const visibility = [
      {
        condition: 'numeric_state',
        entity: 'sensor.home_keeper_tasks',
        attribute: 'due_today',
        above: await count(),
      },
    ];
    await save([gapView('sections', { ...plain, visibility })]);
    await page.goto(`/${DASH}/0`, { waitUntil: 'domcontentloaded' });
    await expect(marker(page, 'Below')).toBeVisible({ timeout: 45_000 });
    await expect(page.locator('home-keeper-card')).toHaveCount(0);
    await expect.poll(() => gap(page)).toBeLessThanOrEqual(16);
    const id = await addTask();
    await expectBack(page);
    await deleteTask(id);
    await expect(page.locator('home-keeper-card')).toHaveCount(0, { timeout: 15_000 });
    await expect.poll(() => gap(page)).toBeLessThanOrEqual(16);
  });
});
