import { readFileSync, readdirSync } from 'fs';
import { resolve } from 'path';
import { expect, test, type Page } from '@playwright/test';
import { TASK } from '../fixture-ids';
import { DASHBOARD, openPanel, PANEL_URL } from './helpers';

/** The tab of the stub companion, which draws in the panel as each companion tab does. */
const TAB_URL = `${PANEL_URL}/demo-tab`;

/**
 * The contract with the Home Assistant frontend: each `ha-*` component that our source
 * uses is registered on a page that opens cold.
 *
 * Home Assistant registers most components only when a page of its own needs them, and
 * 2027.1 stopped the load of the form and the dialog footer (#746). The nightly beta run
 * starts this file on its own first, so that a lost component is named in minutes.
 */
const SRC = resolve(__dirname, '../../../custom_components/home_keeper/frontend/src');

/** Components that load only when they are needed, each with its own fallback. */
const ON_DEMAND = new Set([
  'ha-picture-upload', // `loadPictureUpload`, when the photo field opens
  'ha-adaptive-dialog', // the action sheet uses `ha-dialog` when it is absent
  'ha-markdown', // `ensureMarkdown`, with plain text until then
]);

/** Each `ha-*` tag that the source names, in a string or in a template. */
function usedTags(): string[] {
  const tags = new Set<string>();
  for (const file of readdirSync(SRC).filter((f) => f.endsWith('.ts'))) {
    const code = readFileSync(resolve(SRC, file), 'utf8').replace(/^\s*(\*|\/\/|\/\*).*$/gm, '');
    for (const m of code.matchAll(/'(ha-[a-z-]+)'|<(ha-[a-z-]+)[\s>]/g)) {
      tags.add(m[1] ?? m[2]);
    }
  }
  return [...tags].filter((tag) => !ON_DEMAND.has(tag)).sort();
}

async function expectRegistered(page: Page): Promise<void> {
  const tags = usedTags();
  // The scan finds the components that this file is about, so an empty scan fails.
  expect(tags).toEqual(
    expect.arrayContaining(['ha-button', 'ha-dialog', 'ha-dialog-footer', 'ha-form']),
  );
  await expect
    .poll(
      () =>
        page.evaluate((all) => {
          // The dialog of 2026.1 has a `heading` property and takes no footer.
          const dialog = customElements.get('ha-dialog');
          const legacy = Boolean(dialog && 'heading' in dialog.prototype);
          return all.filter(
            (tag) => !customElements.get(tag) && !(legacy && tag === 'ha-dialog-footer'),
          );
        }, tags),
      { message: 'components that Home Assistant did not register' },
    )
    .toEqual([]);
}

test.describe('Home Assistant components', () => {
  // The first visit of a browser installs the service worker of Home Assistant, which can
  // load the page again in the middle of a test.
  test.use({ serviceWorkers: 'block' });

  test('are registered on a cold load of the panel', async ({ page }) => {
    await page.goto(PANEL_URL, { waitUntil: 'domcontentloaded' });
    await expectRegistered(page);
  });

  test('are registered on a cold load of a companion tab', async ({ page }) => {
    await page.goto(TAB_URL, { waitUntil: 'domcontentloaded' });
    await expectRegistered(page);
  });

  test('are registered on a cold load of a dashboard with the card', async ({ page }) => {
    await page.goto(DASHBOARD, { waitUntil: 'domcontentloaded' });
    await expectRegistered(page);
  });

  test('draw a dialog with its title, a field and its buttons', async ({ page }) => {
    await openPanel(page);
    const panel = page.locator('home-keeper-panel').first();
    await panel.locator(`.done-btn[data-id="${TASK.fridgeFilter}"]`).click();
    const dialog = panel.locator('ha-dialog[open]');
    const title = dialog.getByText('Log: Replace fridge filter').filter({ visible: true });
    await expect(title).toHaveCount(1);
    await expect(dialog.locator('ha-form').first()).toBeVisible();
    await expect(dialog.getByRole('button', { name: 'Mark done' })).toBeVisible();
    await expect(dialog.getByRole('button', { name: 'Cancel' })).toBeVisible();
  });
});
