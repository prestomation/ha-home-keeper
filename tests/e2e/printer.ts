/**
 * A printer sensor for the "is not" spec and capture. Its state is a free text, which
 * no entity of the fixture has. It is a state with no entity, and a restart removes it.
 */
import { expect, type Locator, type Page } from '@playwright/test';
import { authToken, chooseMenuItem, openPanel } from './tests/helpers';

export const PRINTER = 'sensor.office_printer';
const NAME = 'Office printer';

const STATE_URL = `${process.env.HA_URL || 'http://localhost:8123'}/api/states/${PRINTER}`;

async function request(method: string, body?: Record<string, unknown>): Promise<void> {
  const res = await fetch(STATE_URL, {
    method,
    headers: { Authorization: `Bearer ${authToken()}`, 'Content-Type': 'application/json' },
    body: body && JSON.stringify(body),
  });
  if (!res.ok && res.status !== 404) throw new Error(`${method} ${PRINTER}: HTTP ${res.status}`);
}

export const setPrinter = (state: string): Promise<void> =>
  request('POST', { state, attributes: { friendly_name: NAME } });

export const removePrinter = (): Promise<void> => request('DELETE');

/**
 * Open a select and choose *name*. On a phone the help text makes the select tall, and its
 * middle is on that text, so this selects the field at the top.
 */
async function choose(page: Page, select: Locator, name: RegExp): Promise<void> {
  await expect(async () => {
    const item = page.getByRole('menuitem', { name }).first();
    if (!(await item.isVisible())) {
      await select.click({ position: { x: 40, y: 28 }, timeout: 3_000 });
    }
    await chooseMenuItem(page, name, 3_000);
  }).toPass({ timeout: 20_000 });
}

/** Open a new task that is due when the printer is not in the state it has now. */
export async function openIsNotForm(page: Page, taskName: string): Promise<Locator> {
  await openPanel(page);
  const panel = page.locator('home-keeper-panel').first();
  await panel.locator('#add-btn').click();
  const form = panel.locator('#hk-task-form');
  const summary = panel.locator('#hk-form-summary-value');
  await form.locator('ha-selector-text input').first().fill(taskName);
  await choose(page, form.locator('ha-select').first(), /based on a sensor/i);
  await form.locator('ha-selector-entity').first().locator('ha-picker-field').click();
  await page.locator('input[placeholder="Search"]:visible').first().fill(PRINTER);
  await page.locator('ha-combo-box-item:visible').filter({ hasText: NAME }).first().click();
  await choose(page, form.locator('ha-select').nth(1), /^State$/);
  await expect(summary).toHaveText('When it changes to on');
  await choose(page, form.locator('ha-select').nth(2), /^Is not$/);
  await expect(summary).toHaveText('When it is not ready');
  return panel;
}
