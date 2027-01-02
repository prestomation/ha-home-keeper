import { test, expect, Locator } from '@playwright/test';
import {
  chooseMenuItem,
  calendarCard,
  expectTabActive,
  gotoTab,
  openDashboard,
  openListFilters,
  openPanel,
  openTodoCard,
  tabBar,
  trackPanelErrors,
  openTaskTab,
} from './helpers';
import { ASSET, TASK } from '../fixture-ids';
import { deleteTask, listTasks } from './helpers';

/**
 * Pick an option from an HA `ha-select` dropdown by visible label. HA's current
 * `ha-select` is built on `ha-dropdown` (Web Awesome): clicking the field opens
 * a menu whose items are `ha-dropdown-item` with role="menuitem". The option
 * label is expected to be unique on the page so the match is unambiguous.
 */
async function chooseHaSelect(
  selectLocator: Locator,
  optionLabel: string | RegExp,
): Promise<void> {
  await selectLocator.click();
  await chooseMenuItem(selectLocator.page(), optionLabel);
}

test.describe('Home Keeper panel — smoke', { tag: '@responsive' }, () => {
  test('panel renders with seeded tasks and no panel errors', async ({ page }) => {
    const errors = trackPanelErrors(page);
    await openPanel(page);

    const panel = page.locator('home-keeper-panel').first();
    await expect(panel.locator('.hk-toolbar-title').first()).toContainText('Home Keeper');
    // Built from HA components: tabs, an add button, and ha-card rows.
    await expect(tabBar(panel, 'tasks')).toBeVisible();
    await expect(panel.locator('#add-btn')).toBeVisible();
    await expect(panel.locator('.hk-name')).toContainText(['Replace fridge filter']);
    await expect(panel.locator('ha-card.hk-card').first()).toBeVisible();

    expect(errors, `panel errors:\n${errors.join('\n')}`).toHaveLength(0);
  });

  test('overdue task shows an overdue chip', async ({ page }) => {
    await openPanel(page);
    const panel = page.locator('home-keeper-panel').first();
    // The seeded water filter is overdue -> red ha-assist-chip.
    await expect(panel.locator('ha-assist-chip.hk-overdue').first()).toBeVisible();
  });

  test('Add task opens an ha-form with recurrence + device picker', async ({ page }) => {
    await openPanel(page);
    const panel = page.locator('home-keeper-panel').first();
    await panel.locator('#add-btn').click();
    await expect(panel.locator('#hk-form')).toBeVisible();
    const form = panel.locator('#hk-task-form');
    await expect(form).toBeVisible();
    // ha-form lazily renders its selector widgets: a text field (name), a select
    // (recurrence) and the searchable device picker.
    await expect(form.locator('ha-selector-text').first()).toBeVisible();
    await expect(form.locator('ha-select').first()).toBeVisible();
    await expect(form.locator('ha-selector-device')).toBeVisible();
  });

  test('switching to a fixed schedule reveals the datetime anchor field', async ({ page }) => {
    await openPanel(page);
    const panel = page.locator('home-keeper-panel').first();
    await panel.locator('#add-btn').click();
    const form = panel.locator('#hk-task-form');
    await expect(form).toBeVisible();
    // The recurrence select is the first ha-select in the task form.
    await chooseHaSelect(form.locator('ha-select').first(), /fixed schedule/i);
    // Fixed schedule reveals the anchor datetime field; last_completed also adds
    // a second datetime selector, so use .first() to avoid strict-mode violation.
    await expect(panel.locator('#hk-task-form ha-selector-datetime').first()).toBeVisible();
  });

  test('Appliances tab lists the seeded virtual device and opens its form', async ({ page }) => {
    await openPanel(page);
    const panel = page.locator('home-keeper-panel').first();
    await gotoTab(panel, 'appliances');
    // The seeded "Garage water heater" virtual appliance appears with its chip.
    await expect(panel.locator('.hk-name')).toContainText(['Garage water heater']);
    await expect(panel.getByText('Virtual device').first()).toBeVisible();
    // Add-appliance form: name (text) field is present; dates are opt-in via the
    // metadata editor, so quick-adding the "Warranty expiry" seed reveals a date field.
    await panel.locator('#add-btn').click();
    const form = panel.locator('#hk-asset-form');
    await expect(form).toBeVisible();
    await expect(form.locator('ha-selector-text').first()).toBeVisible();
    // The "Custom fields" section collapses by default on a new appliance — expand it.
    await form.locator('details.hk-collapsible > summary').filter({ hasText: 'Custom fields' }).click();
    await form.locator('ha-button', { hasText: 'Warranty expiry' }).click();
    await expect(form.locator('ha-selector-date').first()).toBeVisible();
    // Switching to "existing device" adds the identity device picker alongside
    // the always-present "Related devices" picker (2 device selectors total).
    await chooseHaSelect(form.locator('ha-select').first(), /Existing device/);
    await expect(panel.locator('#hk-asset-form ha-selector-device')).toHaveCount(2);
    // An existing-device appliance gets the same manufacturer/model/serial/icon
    // fields a virtual one does (issue #145) — only its parent-appliance picker is
    // gone (normalize_fields forces parent_asset_id to None for this kind).
    await expect(panel.locator('#hk-asset-form ha-selector-icon')).toHaveCount(1);
  });

  test('appliance form parts editor adds a part and reveals wear fields', async ({ page }) => {
    await openPanel(page);
    const panel = page.locator('home-keeper-panel').first();
    await gotoTab(panel, 'appliances');
    await panel.locator('#add-btn').click();
    await expect(panel.locator('#hk-asset-form')).toBeVisible();
    // Related-device multi-picker and icon picker exist for a virtual asset.
    await expect(panel.locator('#hk-asset-form ha-selector-icon').first()).toBeVisible();
    await expect(panel.locator('#hk-asset-form ha-selector-device').first()).toBeVisible();
    // The "Parts & wear items" section collapses by default on a new appliance — expand it.
    await panel
      .locator('#hk-asset-form details.hk-collapsible > summary')
      .filter({ hasText: 'Parts & wear items' })
      .click();
    // Add a part; switching its type to "wear item" reveals the replacement
    // interval and the action. Four ha-selects then: the part type, the part that holds
    // the stock, the replace unit, and what the generated maintenance task is called.
    await panel.locator('#a-add-part').click();
    await expect(panel.locator('.hk-part')).toHaveCount(1);
    const part = panel.locator('.hk-part').first();
    // A new part opens itself (issue #296): it is the one thing the click asked for.
    await expect(part).toHaveAttribute('open', '');
    await chooseHaSelect(part.locator('ha-select').first(), 'wear item');
    await expect(panel.locator('.hk-part').first().locator('ha-select')).toHaveCount(4);
    // Named, not just counted: a bare count says nothing about which control grew.
    // "Action" is not asserted by text — an `ha-select` keeps its label in a hidden
    // `slot="overline"` span, so there is no visible copy of it to find.
    await expect(part.getByText('Replace every', { exact: false }).first()).toBeVisible();
  });

  test('a wear item counted in uses reveals its counting fields', async ({ page }) => {
    await openPanel(page);
    const panel = page.locator('home-keeper-panel').first();
    await gotoTab(panel, 'appliances');
    await panel.locator('#add-btn').click();
    await expect(panel.locator('#hk-asset-form')).toBeVisible();
    await panel
      .locator('#hk-asset-form details.hk-collapsible > summary')
      .filter({ hasText: 'Parts & wear items' })
      .click();
    await panel.locator('#a-add-part').click();
    const part = panel.locator('.hk-part').first();
    await chooseHaSelect(part.locator('ha-select').first(), 'wear item');
    // Counting is off while the interval measures time.
    await expect(part.getByText('Count uses as', { exact: true })).toHaveCount(0);
    // The replace unit is the third select; picking "uses" makes it counted.
    await chooseHaSelect(part.locator('ha-select').nth(2), 'uses');
    await expect(part.getByText('Count uses as', { exact: true }).first()).toBeVisible();
    await expect(part.getByText('Use task name', { exact: true }).first()).toBeVisible();
    await expect(part.getByText('Time limit', { exact: true }).first()).toBeVisible();
  });

  test('task detail page lists completions and a trash button removes one', async ({
    page,
  }) => {
    const errors = trackPanelErrors(page);
    await openPanel(page);
    const panel = page.locator('home-keeper-panel').first();
    // Clicking a task's row opens its detail page; the history is its third tab.
    await panel.locator(`.detail-open[data-detail-id="${TASK.fridgeFilter}"]`).click();
    await openTaskTab(panel, 'history');
    const rows = panel.locator('.hk-hist-list li');
    await expect(rows.first()).toBeVisible();
    const before = await rows.count();
    expect(before).toBeGreaterThan(1);
    // Each row carries a trash (ha-icon-button) — delete the first completion.
    await panel.locator('.hk-hist-del').first().click();
    // The panel asks first; nothing is removed until Delete.
    await expect(page.locator('.hk-confirm-scrim')).toBeVisible();
    await expect(rows).toHaveCount(before);
    await page.locator('.hk-confirm-scrim ha-button[data-hk-weight="danger-primary"]').click();
    await expect(rows).toHaveCount(before - 1);
    // Still on the detail page after the in-place refresh.
    await expect(panel.locator('#back-btn')).toBeVisible();
    expect(errors, `panel errors:\n${errors.join('\n')}`).toHaveLength(0);
  });

  test('appliance detail shows retained history of a removed task', async ({ page }) => {
    await openPanel(page);
    const panel = page.locator('home-keeper-panel').first();
    await gotoTab(panel, 'appliances');
    await panel.locator(`.detail-open[data-detail-id="${ASSET.waterHeater}"]`).click();
    await panel.locator('.hk-subtab[data-tab="history"]').click();
    // The water heater's history includes a task that was deleted while still
    // assigned to it — surfaced as an archived "removed task" group.
    await expect(panel.locator('.hk-hist-group').first()).toBeVisible();
    await expect(panel).toContainText('Flush water heater tank');
    await expect(panel.locator('.hk-hist-archived').first()).toBeVisible();
  });

  test('filter + group-by controls re-bucket the task list', async ({ page }) => {
    const errors = trackPanelErrors(page);
    await openPanel(page);
    const panel = page.locator('home-keeper-panel').first();
    // Default grouping is by status — collapsible group sections are present.
    await expect(panel.locator('details.hk-group').first()).toBeVisible();
    await openListFilters(panel);
    // The "Overdue" quick filter narrows the list to the overdue chip(s).
    await panel.locator('.hk-seg[data-seg="filter"] .hk-seg-btn', { hasText: 'Overdue' }).click();
    await expect(panel.locator('ha-assist-chip.hk-overdue').first()).toBeVisible();
    // Switching group-by to "None" renders a flat list (no group sections).
    await panel.locator('.hk-seg[data-seg="filter"] .hk-seg-btn', { hasText: 'All' }).click();
    await panel.locator('select[data-seg-select="group"]').selectOption('none');
    await expect(panel.locator('details.hk-group')).toHaveCount(0);
    await expect(panel.locator('ha-card.hk-card').first()).toBeVisible();
    expect(errors, `panel errors:\n${errors.join('\n')}`).toHaveLength(0);
  });

});

test.describe('Home Keeper panel — deep linking & Back', { tag: '@responsive' }, () => {
  test('opening a detail page reflects in the URL', async ({ page }) => {
    await openPanel(page);
    const panel = page.locator('home-keeper-panel').first();
    await panel.locator(`.detail-open[data-detail-id="${TASK.fridgeFilter}"]`).click();
    await expect(panel.locator('#back-btn')).toBeVisible();
    await expect(page).toHaveURL(new RegExp(`/home-keeper/tasks/${TASK.fridgeFilter}$`));
  });

  test('a task detail URL deep-links straight to the detail page', async ({ page }) => {
    const errors = trackPanelErrors(page);
    await page.goto(`/home-keeper/tasks/${TASK.fridgeFilter}`, { waitUntil: 'domcontentloaded' });
    const panel = page.locator('home-keeper-panel').first();
    await panel.waitFor({ state: 'attached', timeout: 45_000 });
    // Lands on the detail page (Back button present), not the list.
    await expect(panel.locator('#back-btn')).toBeVisible();
    await openTaskTab(panel, 'history');
    await expect(panel.locator('.hk-hist-list li').first()).toBeVisible();
    expect(errors, `panel errors:\n${errors.join('\n')}`).toHaveLength(0);
  });

  test('the appliances tab is deep-linkable', async ({ page }) => {
    await page.goto('/home-keeper/appliances', { waitUntil: 'domcontentloaded' });
    const panel = page.locator('home-keeper-panel').first();
    await panel.waitFor({ state: 'attached', timeout: 45_000 });
    await expect(panel.locator('.hk-name')).toContainText(['Garage water heater']);
  });

  test('browser Back returns to the list, not out of the panel', async ({ page }) => {
    await openPanel(page);
    const panel = page.locator('home-keeper-panel').first();
    await panel.locator(`.detail-open[data-detail-id="${TASK.fridgeFilter}"]`).click();
    await expect(panel.locator('#back-btn')).toBeVisible();
    // The browser Back button steps back to the list inside the panel.
    await page.goBack();
    await expect(page).toHaveURL(/\/home-keeper(\/tasks)?$/);
    await expectTabActive(panel, 'tasks');
    await expect(panel.locator('#back-btn')).toHaveCount(0);
  });

  test('the in-panel Back button returns to the list', async ({ page }) => {
    await openPanel(page);
    const panel = page.locator('home-keeper-panel').first();
    await panel.locator(`.detail-open[data-detail-id="${TASK.fridgeFilter}"]`).click();
    await panel.locator('#back-btn').click();
    await expectTabActive(panel, 'tasks');
    await expect(panel.locator('#back-btn')).toHaveCount(0);
  });

  test('the in-panel Back button from an appliance detail returns to the appliances list', async ({
    page,
  }) => {
    const errors = trackPanelErrors(page);
    await openPanel(page);
    const panel = page.locator('home-keeper-panel').first();

    // Navigate to the Appliances tab and open the water heater detail.
    await gotoTab(panel, 'appliances');
    await panel.locator(`.detail-open[data-detail-id="${ASSET.waterHeater}"]`).click();
    await expect(panel.locator('#back-btn')).toBeVisible();
    await expect(page).toHaveURL(new RegExp(`/home-keeper/appliances/${ASSET.waterHeater}$`));

    // In-panel Back must return to the appliances list, not leave the panel.
    await panel.locator('#back-btn').click();
    await expect(page).toHaveURL(/\/home-keeper(\/appliances)?$/);
    await expectTabActive(panel, 'appliances');
    await expect(panel.locator('#back-btn')).toHaveCount(0);
    expect(errors, `panel errors:\n${errors.join('\n')}`).toHaveLength(0);
  });

  test('a sub-tab is a lateral step, so Back leaves the appliance rather than retracing it', async ({
    page,
  }) => {
    // `_setAssetTab` navigates with `replace`, deliberately: Back should leave the
    // appliance, not walk back through every sub-tab you glanced at on the way
    // through it — the same rule the top-level tabs follow. Nothing pinned that, so a
    // change to push would have been silent, and it is exactly the kind of thing a
    // redesign moves by accident.
    const errors = trackPanelErrors(page);
    await openPanel(page);
    const panel = page.locator('home-keeper-panel').first();

    await gotoTab(panel, 'appliances');
    await panel.locator(`.detail-open[data-detail-id="${ASSET.waterHeater}"]`).click();
    await expect(page).toHaveURL(new RegExp(`/home-keeper/appliances/${ASSET.waterHeater}$`));

    // Two sub-tab moves, each replacing the last.
    await panel.locator('.hk-subtab[data-tab="documents"]').click();
    await expect(page).toHaveURL(
      new RegExp(`/home-keeper/appliances/${ASSET.waterHeater}/documents$`),
    );
    await panel.locator('.hk-subtab[data-tab="history"]').click();
    await expect(page).toHaveURL(
      new RegExp(`/home-keeper/appliances/${ASSET.waterHeater}/history$`),
    );

    // One Back returns to the list the appliance was opened from — not to Documents,
    // and not out of the panel.
    await page.goBack();
    await expect(page).toHaveURL(/\/home-keeper(\/appliances)?$/);
    await expectTabActive(panel, 'appliances');
    expect(errors, `panel errors:\n${errors.join('\n')}`).toHaveLength(0);
  });

  test('an appliance detail URL deep-links straight to the appliance detail page', async ({
    page,
  }) => {
    const errors = trackPanelErrors(page);
    await page.goto(`/home-keeper/appliances/${ASSET.waterHeater}`, {
      waitUntil: 'domcontentloaded',
    });
    const panel = page.locator('home-keeper-panel').first();
    await panel.waitFor({ state: 'attached', timeout: 45_000 });
    // Lands on the detail page (Back button present), not the list.
    await expect(panel.locator('#back-btn')).toBeVisible();
    // The appliance's name must appear in the detail heading.
    await expect(panel).toContainText('Garage water heater');
    // Back must return to the appliances list (fallback path — no prior history).
    await panel.locator('#back-btn').click();
    await expect(page).toHaveURL(/\/home-keeper(\/appliances)?$/);
    await expect(panel.locator('#back-btn')).toHaveCount(0);
    expect(errors, `panel errors:\n${errors.join('\n')}`).toHaveLength(0);
  });

  test('Back from a task opened inside an appliance detail returns to the appliance detail', async ({
    page,
  }) => {
    const errors = trackPanelErrors(page);
    await openPanel(page);
    const panel = page.locator('home-keeper-panel').first();

    // Navigate to the Appliances tab and open the water heater (has active related tasks).
    await gotoTab(panel, 'appliances');
    await panel.locator(`.detail-open[data-detail-id="${ASSET.waterHeater}"]`).click();
    await expect(page).toHaveURL(new RegExp(`/home-keeper/appliances/${ASSET.waterHeater}$`));

    // Open the first related task from inside the appliance detail. Its tasks are a
    // sub-tab, and switching to one replaces rather than pushes — so the sub-tab is
    // part of where you were, not a step Back has to retrace.
    await panel.locator('.hk-subtab[data-tab="tasks"]').click();
    await expect(page).toHaveURL(
      new RegExp(`/home-keeper/appliances/${ASSET.waterHeater}/tasks$`),
    );
    const relatedTask = panel.locator('.hk-rel.detail-open[data-detail-kind="task"]').first();
    await expect(relatedTask).toBeVisible();
    const relatedTaskId = await relatedTask.getAttribute('data-detail-id');
    await relatedTask.click();
    await expect(page).toHaveURL(new RegExp(`/home-keeper/tasks/${relatedTaskId}$`));

    // In-panel Back must return to the appliance detail — and to the sub-tab it was
    // showing, not the appliance's default one — rather than to the task list.
    await panel.locator('#back-btn').click();
    await expect(page).toHaveURL(
      new RegExp(`/home-keeper/appliances/${ASSET.waterHeater}/tasks$`),
    );
    // Back button is still visible because we're still inside a detail page.
    await expect(panel.locator('#back-btn')).toBeVisible();
    expect(errors, `panel errors:\n${errors.join('\n')}`).toHaveLength(0);
  });
});

test.describe('Home Keeper panel — dashboard', () => {
  test('native to-do + calendar cards still render on the dashboard', async ({ page }) => {
    await openDashboard(page);
    await expect(page.locator('hui-todo-list-card, todo-list-card').first()).toBeVisible({
      timeout: 30_000,
    });
    await expect(page.locator('ha-calendar, hui-calendar-card').first()).toBeVisible({
      timeout: 30_000,
    });
  });

  test('the native cards show the right tasks, not just some tasks', async ({ page }) => {
    // "It renders" was the whole of this suite's coverage for the usage surfaces,
    // which is how #221 shipped: the to-do card rendered perfectly while listing a
    // task that had been completed months earlier. Assert contents, not presence.
    const todo = await openTodoCard(page);
    await expect(todo).toContainText('Replace water filter');
    await expect(todo).not.toContainText('Renew car registration');

    const calendar = calendarCard(page);
    await expect(calendar).toBeVisible({ timeout: 30_000 });
    await expect(calendar).not.toContainText('Renew car registration');
  });
});


/**
 * One task, all the way through the panel: created, edited, completed, deleted.
 *
 * Every one of these steps was already covered — but each on its own, from a seeded
 * fixture. Nothing walked a task a user actually made through the whole life it has,
 * so a break in the seams between them (a save that does not reach the list, a
 * completion that does not reach the page, a delete that leaves the row behind) had
 * nowhere to fail. It creates and removes its own task, so the seeded store is
 * unchanged either way.
 */
test.describe('Home Keeper panel — one task, end to end', () => {
  const NAME = `Round trip ${Date.now()}`;
  let createdId: string | undefined;

  test.afterAll(async () => {
    // Belt and braces: the test deletes through the UI, but a failure part-way must
    // not leave a task behind in the committed fixture.
    if (createdId) await deleteTask(createdId);
    for (const t of await listTasks()) {
      if (String(t.name || '').startsWith('Round trip ')) await deleteTask(t.id);
    }
  });

  test('create it, edit it, complete it, delete it', async ({ page }) => {
    const errors = trackPanelErrors(page);
    await openPanel(page);
    const panel = page.locator('home-keeper-panel').first();

    // Create.
    await panel.locator('#add-btn').click();
    await expect(panel.locator('#hk-form')).toBeVisible();
    await panel.locator('#hk-form ha-selector-text input').first().fill(NAME);
    await panel.locator('#f-save').click();
    await expect(panel.locator('#hk-form')).toHaveCount(0);
    const row = panel.locator('.hk-card', { hasText: NAME });
    await expect(row).toBeVisible();
    createdId = (await listTasks()).find((t) => t.name === NAME)?.id;
    expect(createdId, 'the created task should exist in the store').toBeTruthy();

    // Edit, from its own page — and the page updates in place rather than needing a
    // reload to show what was just saved.
    await row.locator('.detail-open').click();
    await expect(panel.locator('.hk-detail-title')).toContainText(NAME);
    await panel.locator('.d-edit').click();
    await expect(panel.locator('#hk-form')).toBeVisible();
    await panel.locator('#hk-form ha-selector-text input').first().fill(`${NAME} edited`);
    await panel.locator('#f-save').click();
    await expect(panel.locator('#hk-form')).toHaveCount(0);
    await expect(panel.locator('.hk-detail-title')).toContainText(`${NAME} edited`);

    // Complete, and the completion reaches the history on the page it was done from.
    await panel.locator('.d-done').click();
    await openTaskTab(panel, 'history');
    await expect(panel.locator('.hk-hist-list li')).toHaveCount(1);

    // Delete, and the row is gone from the list it came from.
    await panel.locator('.d-del').click();
    const scrim = page.locator('.hk-confirm-scrim');
    await expect(scrim).toBeVisible();
    await scrim.locator('ha-button').filter({ hasText: /Delete/i }).click();
    await expect(scrim).toHaveCount(0);
    await expect(panel.locator('.hk-card', { hasText: NAME })).toHaveCount(0);
    createdId = undefined;

    expect(errors, `panel errors:\n${errors.join('\n')}`).toHaveLength(0);
  });
});
