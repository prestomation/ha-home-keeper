import { test, expect, Locator } from '@playwright/test';
import { deleteTask, listTasks, openCardDashboard, trackPanelErrors } from './helpers';
import { ASSET, DOC, TASK } from '../fixture-ids';

/** Fill the nth `ha-selector-text` inside a scope (the card's inline form). */
async function fillText(scope: Locator, nth: number, value: string): Promise<void> {
  const field = scope.locator('ha-selector-text').nth(nth).locator('input, textarea');
  await field.click();
  await field.fill(value);
}

test.describe('Home Keeper card — dashboard', () => {
  // Tasks this spec creates, torn down after each test. The e2e container's task
  // store IS the committed seed fixture, so anything left behind is a permanent
  // addition to it (see tests/unit/test_integration_fixture_clean.py).
  let created: string[] = [];

  test.afterEach(async () => {
    await Promise.all(created.map(deleteTask));
    created = [];
  });

  test('renders seeded tasks with one-tap Done, no card errors', async ({ page }) => {
    const errors = trackPanelErrors(page);
    const card = await openCardDashboard(page);

    // The card header and seeded task rows render (built from HA components).
    await expect(card.locator('.hk-title').first()).toContainText('Home maintenance');
    await expect(card.locator('.hk-name')).toContainText(['Replace fridge filter']);
    await expect(card.locator('.hk-row').first()).toBeVisible();
    // Active tasks carry a trailing Done action.
    await expect(card.locator('.hk-done').first()).toBeVisible();

    expect(errors, `card errors:\n${errors.join('\n')}`).toHaveLength(0);
  });

  test('overdue task shows an overdue chip; dormant triggered task has no Done', async ({
    page,
  }) => {
    const card = await openCardDashboard(page);
    // The seeded water filter is overdue -> red ha-assist-chip + left accent.
    await expect(card.locator('ha-assist-chip.hk-overdue').first()).toBeVisible();
    await expect(card.locator('.hk-row.overdue').first()).toBeVisible();
    // A dormant (monitored) battery task has nothing to complete — its owner
    // arms it — so it renders without a Done button.
    await expect(
      card.locator('.hk-row', { hasText: 'Replace battery: Hallway smoke alarm' }),
    ).toHaveCount(1);
    await expect(card.locator(`.hk-done[data-id="${TASK.smokeBattery}"]`)).toHaveCount(0);
  });

  test('the grouped card buckets tasks into collapsible status sections', async ({ page }) => {
    await openCardDashboard(page);
    // The second card instance is configured group_by: status.
    const grouped = page.locator('home-keeper-card').nth(1);
    await grouped.waitFor({ state: 'attached', timeout: 30_000 });
    await expect(grouped.locator('details.hk-group').first()).toBeVisible({ timeout: 30_000 });
    // An "Overdue" section header is present (the water filter is overdue).
    await expect(
      grouped.locator('details.hk-group .hk-group-title', { hasText: 'Overdue' }).first(),
    ).toBeVisible();
  });

  test('collapsed and collapse_above start the groups closed (#435)', async ({ page }) => {
    await openCardDashboard(page);
    const grouped = page.locator('home-keeper-card').nth(1);
    await expect(grouped.locator('details.hk-group').first()).toBeVisible({ timeout: 30_000 });
    type ConfigurableCard = { setConfig: (c: Record<string, unknown>) => void };
    const setConfig = (c: Record<string, unknown>) =>
      grouped.evaluate((el: ConfigurableCard, cfg) => el.setConfig(cfg), c);
    const groups = grouped.locator('details.hk-group');
    const base = { type: 'custom:home-keeper-card', group_by: 'status' };

    // By default every group is open.
    await setConfig(base);
    await expect(groups.first()).toHaveJSProperty('open', true);

    // `collapsed` closes all of them. The header and its count stay visible.
    await setConfig({ ...base, collapsed: true });
    const total = await groups.count();
    for (let i = 0; i < total; i++) await expect(groups.nth(i)).toHaveJSProperty('open', false);
    await expect(groups.first().locator('.hk-group-count')).toBeVisible();

    // A tap opens one group, and it stays open.
    await groups.first().locator('summary').click();
    await expect(groups.first()).toHaveJSProperty('open', true);

    // `collapsed_groups` closes only the named group.
    await setConfig({ ...base, collapsed_groups: ['overdue'] });
    const overdue = grouped.locator('details[data-group-key="status:overdue"]');
    await expect(overdue).toHaveJSProperty('open', false);
    await expect(overdue.locator('.hk-row').first()).toBeHidden();

    // `collapse_above: 0` is off, so every group is open again.
    await setConfig({ ...base, collapse_above: 0 });
    await expect(overdue).toHaveJSProperty('open', true);
  });

  test('the label-filtered card shows only labelled tasks, with named label chips', async ({
    page,
  }) => {
    await openCardDashboard(page);
    // The third card instance is configured labels: [dog], show_labels: true.
    const dog = page.locator('home-keeper-card').nth(2);
    await dog.waitFor({ state: 'attached', timeout: 30_000 });
    await expect(dog.locator('.hk-name', { hasText: 'Buddy: Medicine' })).toBeVisible({
      timeout: 30_000,
    });
    // Both seeded dog tasks pass the filter; non-dog tasks (e.g. the water filter) don't.
    await expect(dog.locator('.hk-name', { hasText: 'Rex: Vet checkup' })).toBeVisible();
    await expect(dog.locator('.hk-name', { hasText: 'Replace water filter' })).toHaveCount(0);
    // The label chip resolves the id to its registry name ("Dog", not "dog").
    await expect(dog.locator('ha-assist-chip.hk-label').first()).toHaveAttribute('label', 'Dog');
  });

  test('show_schedule and show_history_count remove the line under the name (#432)', async ({
    page,
  }) => {
    const card = await openCardDashboard(page);
    const row = card.locator('.hk-row', { hasText: 'Replace fridge filter' });
    await expect(row.locator('.hk-meta')).toHaveCount(1, { timeout: 30_000 });
    type ConfigurableCard = { setConfig: (c: Record<string, unknown>) => void };
    await card.evaluate((el: ConfigurableCard) =>
      el.setConfig({
        type: 'custom:home-keeper-card',
        show_schedule: false,
        show_history_count: false,
      }),
    );
    await expect(row.locator('.hk-name')).toBeVisible();
    await expect(card.locator('.hk-meta')).toHaveCount(0);
    // The status chip with the due date stays.
    await expect(row.locator('.hk-chips ha-assist-chip').first()).toBeVisible();
  });

  test('a task surfaces its chosen appliance links as openable chips', async ({ page }) => {
    const card = await openCardDashboard(page);
    // The seeded water-filter task pins three of its appliance's documents: an
    // external link ("Owner's manual"), a metadata link ("Reorder filter"), and an
    // uploaded file ("Installation guide (PDF)") — plus its linked part's own product
    // page ("Sediment pre-filter"), since the task is a manual consumable link to
    // the water heater's sediment-filter part, which has a `url`.
    const row = card.locator('.hk-row', { hasText: 'Replace water filter' });
    await expect(row).toHaveCount(1, { timeout: 30_000 });
    // Every document link — external link, metadata link, uploaded file, and part
    // link — renders as a link-chip: an ha-assist-chip wrapped in an anchor that
    // opens in a new tab (a native tap; the iOS app's WKWebView blocks an async
    // window.open, so a file's signed URL is pre-minted into the href). They sit
    // inline in the same `.hk-chips` row as the status/area/label chips.
    const links = row.locator('a.hk-link-chip');
    await expect(links).toHaveCount(4);
    // Link-chips live inside the chip row, not a separate docs row.
    await expect(row.locator('.hk-chips a.hk-link-chip')).toHaveCount(4);

    const chipLink = (label: string) =>
      links.filter({ has: page.locator(`ha-assist-chip[label="${label}"]`) });

    const manual = chipLink("Owner's manual");
    await expect(manual).toHaveAttribute('href', 'https://example.com/water-heater-manual');
    await expect(manual).toHaveAttribute('target', '_blank');
    await expect(manual).toHaveAttribute('rel', /noopener/);
    // The metadata link resolves to its label + value.
    await expect(chipLink('Reorder filter')).toHaveAttribute(
      'href',
      'https://example.com/reorder-water-filter',
    );
    // The uploaded file resolves to a pre-signed document URL (relative, token-signed).
    await expect(chipLink('Installation guide (PDF)')).toHaveAttribute(
      'href',
      new RegExp(`/api/home_keeper/document/${ASSET.waterHeater}/${DOC.manualPdf}\\?authSig=`),
    );
    // The linked part's product-page URL surfaces as its own chip.
    await expect(chipLink('Sediment pre-filter')).toHaveAttribute(
      'href',
      'https://www.amazon.com/dp/B0EXAMPLE1',
    );
  });

  test('add and complete a task from the card; a tap on its row opens its page', async ({
    page,
  }) => {
    const errors = trackPanelErrors(page);
    const card = await openCardDashboard(page);

    // A stable name, not `Date.now()`: a unique name per run made every leaked
    // task look like a new record instead of the same test failing to clean up,
    // which is how eight of them accumulated in the committed fixture.
    const NAME = 'E2E card task probe';

    // ── Add (header button — still available; the add form has no Delete) ───
    await card.locator('#hk-add').click();
    const form = card.locator('.hk-form');
    await expect(form).toBeVisible();
    // ha-form renders nested ha-form elements for grid sub-schemas; the top-level
    // one (with the name field) is first.
    await expect(form.locator('ha-form').first()).toBeVisible();
    await fillText(form, 0, NAME); // first text selector is the name
    await form.locator('ha-button', { hasText: 'Create' }).click();

    // The new floating task (never completed) lands due-now -> overdue row.
    const row = card.locator('.hk-row', { hasText: NAME });
    await expect(row).toHaveCount(1, { timeout: 15_000 });
    // Register for teardown as soon as it exists, so a later failure still cleans up.
    const task = (await listTasks()).find((t) => t.name === NAME);
    expect(task, 'the created task should be in the store').toBeTruthy();
    created.push(task!.id);
    await expect(card.locator('.hk-row.overdue', { hasText: NAME })).toHaveCount(1);

    // ── A tap on the row opens the task page, not an edit form in the card ──
    await row.locator('.grow').click();
    await expect(page).toHaveURL(new RegExp(`/home-keeper/tasks/${task!.id}$`));
    await expect(page.locator('home-keeper-panel .hk-detail-title')).toContainText(NAME);
    await page.locator('home-keeper-panel #back-btn').click();
    await expect(row).toBeVisible();
    await expect(card.locator('.hk-form')).toHaveCount(0);

    // ── Complete (trailing Done still works) ───────────────────────────────
    await row.locator('.hk-done').click();
    // Completing a floating task advances next_due ~1 month -> no longer overdue.
    await expect(card.locator('.hk-row.overdue', { hasText: NAME })).toHaveCount(0, {
      timeout: 15_000,
    });
    await expect(card.locator('.hk-row', { hasText: NAME })).toHaveCount(1);

    expect(errors, `card errors:\n${errors.join('\n')}`).toHaveLength(0);
  });
});
