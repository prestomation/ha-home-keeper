import { test, expect, Page } from '@playwright/test';
import {
  callService,
  createTask,
  deleteTask,
  listStates,
  openPanel,
  openSettingsSection,
  trackPanelErrors,
} from './helpers';
import { DESKTOP, PHONE, TABLET } from '../viewports';

/**
 * Turn the task entities on, and wait until Home Assistant has reloaded the entry.
 *
 * Home Assistant reloads an entry 30 seconds after one of its entities is enabled. A
 * reload that no spec waits for occurs in the middle of a later spec, and a service call
 * there fails with "Home Keeper isn't loaded right now". The entity states do not show
 * the reload: they come back before it.
 */
async function enableTaskEntities(page: Page): Promise<void> {
  await page.evaluate(async () => {
    type Update = { type: string | null; entry: { domain: string; state: string } };
    const { hass } = document.querySelector('home-assistant') as unknown as {
      hass: {
        callWS: (m: Record<string, unknown>) => Promise<{ options: Record<string, unknown> }>;
        callService: (d: string, s: string, data: Record<string, unknown>) => Promise<unknown>;
        connection: {
          subscribeMessage: (
            cb: (updates: Update[]) => void,
            m: Record<string, unknown>,
          ) => Promise<() => void>;
        };
      };
    };
    const { options } = await hass.callWS({ type: 'home_keeper/get_options' });
    // No entity is enabled when the option is on already, so no reload comes.
    if (options.task_device_entities === true) return;
    let reloaded = (): void => {};
    const reload = new Promise<void>((resolve) => {
      reloaded = resolve;
    });
    let unloaded = false;
    const unsubscribe = await hass.connection.subscribeMessage(
      (updates) => {
        for (const { entry } of updates) {
          if (entry.domain !== 'home_keeper') continue;
          if (entry.state !== 'loaded') unloaded = true;
          else if (unloaded) reloaded();
        }
      },
      { type: 'config_entries/subscribe' },
    );
    await hass.callService('home_keeper', 'set_options', { task_device_entities: true });
    await reload;
    unsubscribe();
  });
}

/**
 * The switch for the task entities on device pages (#496). Off disables the
 * per-task entities in the entity registry, so Home Assistant removes their states.
 *
 * 1 test covers the 3 widths, with no `@responsive` tag. Each new enable starts the 30
 * seconds again, so the 3 widths cause 1 reload and 1 wait.
 */
test.describe('Home Keeper panel — task entities on device pages', () => {
  const created: string[] = [];

  test.afterEach(async ({ page }, testInfo) => {
    // The reload comes after 30 seconds, on top of the time of the test.
    testInfo.setTimeout(testInfo.timeout + 60_000);
    // Put the default back, so no other spec sees disabled entities.
    await enableTaskEntities(page);
    while (created.length) await deleteTask(created.pop());
  });

  test('the General card switch disables the task entities', async ({ page }) => {
    const errors = trackPanelErrors(page);
    await openPanel(page);
    const deviceId = await page.evaluate(() => {
      const ha = document.querySelector('home-assistant') as unknown as {
        hass: { entities: Record<string, { device_id?: string }> };
      };
      return ha.hass.entities['sensor.e2e_battery_device_battery']?.device_id ?? '';
    });
    expect(deviceId, 'the battery stub sensor must have a device').toBeTruthy();
    const name = 'E2E device entities switch';
    created.push(
      await createTask({ name, interval: 30, unit: 'days', device_id: deviceId }),
    );
    const taskStates = async () =>
      (await listStates()).filter((s) =>
        String(s.attributes?.friendly_name ?? '').includes(name),
      ).length;
    const readOption = () =>
      page.evaluate(async () => {
        const ha = document.querySelector('home-assistant') as unknown as {
          hass: { callWS: <T>(m: Record<string, unknown>) => Promise<T> };
        };
        const res = await ha.hass.callWS<Record<string, unknown>>({
          type: 'home_keeper/get_options',
        });
        const opts = (res.options ?? res) as Record<string, unknown>;
        return opts.task_device_entities;
      });

    for (const size of [DESKTOP, TABLET, PHONE]) {
      // On again after the last width. The states come back at once.
      await callService('home_keeper', 'set_options', { task_device_entities: true });
      await expect.poll(taskStates, { timeout: 30_000 }).toBeGreaterThan(0);

      await page.setViewportSize(size);
      await openPanel(page);
      const panel = page.locator('home-keeper-panel').first();
      await openSettingsSection(panel, 'general');
      const card = panel.locator('#hk-settings-general');
      await expect(card).toContainText('Enable task entities on device pages');
      expect(await readOption()).toBe(true);

      // The card draws again when the options load, which can drop a click on the old
      // switch. Click again only while the stored value is still on, and give each save
      // time to land, so a retry cannot turn the switch back on.
      await expect(async () => {
        if ((await readOption()) === true) await card.locator('ha-switch').first().click();
        expect(await readOption()).toBe(false);
      }).toPass({ intervals: [3_000], timeout: 30_000 });
      // The entities are disabled in the registry, so their states go.
      await expect.poll(taskStates, { timeout: 30_000 }).toBe(0);
      expect(await readOption()).toBe(false);
    }
    // The panel retries a fetch that lands while the entry is busy.
    const unexpected = errors.filter((e) => !e.includes('not_loaded'));
    expect(unexpected, `panel errors:\n${unexpected.join('\n')}`).toHaveLength(0);
  });
});
