import { test, expect, type Locator, type Page } from '@playwright/test';
import { createTask, deleteTask, listTasks, openPanel, settledMenuItem, trackPanelErrors } from './helpers';

/**
 * A load of the panel that ends after the user opened a form. The render at the end of
 * that load replaced the form: the menu that was open in it closed, and a choice that the
 * user made at that moment was lost. The task was then saved with the old schedule.
 */

const NAME = 'E2E late load probe';
const TRIGGER = 'E2E late load trigger';

/**
 * Hold the answer to the next load of the tasks. `asked` waits until the panel sent that
 * load, and `release` lets its answer through.
 */
async function holdNextLoad(page: Page) {
  await page.evaluate(() => {
    const w = window as any;
    const conn = (document.querySelector('home-assistant') as any).hass.connection;
    const orig = conn.sendMessagePromise.bind(conn);
    const gate = new Promise<void>((resolve) => (w.__release = resolve));
    conn.sendMessagePromise = (msg: any) => {
      const answer = orig(msg);
      if (msg?.type !== 'home_keeper/get_tasks') return answer;
      w.__asked = true;
      return gate.then(() => answer);
    };
  });
  return {
    asked: () => page.waitForFunction(() => (window as any).__asked),
    release: () => page.evaluate(() => (window as any).__release()),
  };
}

test.describe('Home Keeper panel — a load that ends under an open form', () => {
  test.afterEach(async () => {
    const mine = (await listTasks()).filter((t) => t.name === NAME || t.name === TRIGGER);
    await Promise.all(mine.map((t) => deleteTask(t.id)));
  });

  /** Open the create form and its schedule menu while a load of the panel runs. */
  async function openMenuDuringLoad(page: Page) {
    await openPanel(page);
    const panel = page.locator('home-keeper-panel').first();

    // The first load is over when the Add button is there. For 2 s after it, the panel takes
    // a change as the echo of its own work and does not load again (`refresh-machine.ts`).
    await expect(panel.locator('#add-btn')).toBeVisible();
    await expect
      .poll(() => panel.evaluate((p) => Date.now() >= (p as any)._live.echoUntil))
      .toBe(true);

    // Another surface adds a task, so the panel loads again.
    const load = await holdNextLoad(page);
    await createTask({
      name: TRIGGER,
      recurrence_type: 'floating',
      interval: 1,
      unit: 'months',
    });
    await load.asked();

    await panel.locator('#add-btn').click();
    const form = panel.locator('#hk-task-form');
    await form.locator('ha-selector-text').first().locator('input').fill(NAME);
    await form.locator('ha-select').first().click();
    const choice = await settledMenuItem(page, /Just once/);

    /** Let the load end, and wait until the panel has its data. */
    const endLoad = async () => {
      await load.release();
      await expect
        .poll(() =>
          panel.evaluate((p, n) => (p as any)._tasks.some((x: any) => x.name === n), TRIGGER),
        )
        .toBe(true);
    };
    return { panel, choice, endLoad };
  }

  /** Save, and look for a one-off task and for the task that the load brought. */
  async function saveAndExpectOneOff(panel: Locator) {
    await panel.locator('#f-save').click();
    await expect(panel.locator('ha-card.hk-card', { hasText: NAME })).toContainText('One-off');
    await expect(panel.locator('ha-card.hk-card', { hasText: TRIGGER })).toHaveCount(1);
  }

  test('keeps the open menu', async ({ page }) => {
    const errors = trackPanelErrors(page);
    const { panel, choice, endLoad } = await openMenuDuringLoad(page);
    const menu = await choice.elementHandle();
    await endLoad();
    expect(await menu!.evaluate((el) => el.isConnected), 'the open menu must stay').toBe(true);
    await choice.click();
    await saveAndExpectOneOff(panel);
    expect(errors, `panel errors:\n${errors.join('\n')}`).toHaveLength(0);
  });

  test('keeps a choice that the user makes as the load ends', async ({ page }) => {
    const { panel, choice, endLoad } = await openMenuDuringLoad(page);
    await choice.hover();
    await page.mouse.down();
    await endLoad();
    await page.mouse.up();
    await saveAndExpectOneOff(panel);
  });
});
