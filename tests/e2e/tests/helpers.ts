import { Locator, Page, expect } from '@playwright/test';
import { readFileSync } from 'fs';
import { resolve } from 'path';
import type { Viewport } from '../viewports';

/** Route for the Home Keeper sidebar panel. */
export const PANEL_URL = '/home-keeper';
/** YAML e2e dashboard rendering the native to-do + calendar cards. */
export const DASHBOARD = '/home-keeper-e2e/card';
/** The single native to-do list entity backed by the task store. */
export const TODO_ENTITY = 'todo.home_keeper_tasks';

const HA_URL = process.env.HA_URL || 'http://localhost:8123';

let cachedToken: string | null = null;

/** The access token global-setup persisted, for REST seeding/teardown. */
function token(): string {
  if (cachedToken === null) {
    const path = resolve(__dirname, '..', '.auth', 'token.json');
    cachedToken = JSON.parse(readFileSync(path, 'utf8')).access_token as string;
  }
  return cachedToken;
}

/** The same token, for a spec that talks to the websocket (see `user-data.ts`). */
export function authToken(): string {
  return token();
}

async function api(path: string, init: RequestInit = {}): Promise<unknown> {
  const r = await fetch(`${HA_URL}${path}`, {
    ...init,
    headers: {
      Authorization: `Bearer ${token()}`,
      'Content-Type': 'application/json',
      ...(init.headers || {}),
    },
  });
  if (!r.ok) throw new Error(`${init.method || 'GET'} ${path} -> ${r.status} ${await r.text()}`);
  return r.json();
}

/** Call a HA service. `returnResponse` opts into the ?return_response variant. */
export async function callService(
  domain: string,
  service: string,
  data: Record<string, unknown> = {},
  returnResponse = false,
): Promise<any> {
  const suffix = returnResponse ? '?return_response' : '';
  const body = await api(`/api/services/${domain}/${service}${suffix}`, {
    method: 'POST',
    body: JSON.stringify(data),
  });
  // HA wraps a response-returning service's payload under "service_response".
  return (body as any)?.service_response ?? body;
}

/**
 * Create a task over the service API and return its id.
 *
 * Specs that call this MUST hand the id to `deleteTask` in an `afterEach` — the
 * e2e container's task store is the committed seed fixture, so anything left
 * behind is a permanent addition to it.
 */
export async function createTask(fields: Record<string, unknown>): Promise<string> {
  const resp = await callService('home_keeper', 'add_task', fields, true);
  return resp.task_id as string;
}

/**
 * An ISO timestamp *days* days from now. A spec that needs a task that is due later
 * makes one with this, so it never depends on a due date that is fixed in the committed
 * fixture. That date passes, and the task is then overdue.
 */
export function daysFromNow(days: number): string {
  return new Date(Date.now() + days * 86_400_000).toISOString();
}

/** Delete a task by id. Safe to call for an id that's already gone. */
export async function deleteTask(taskId: string | undefined): Promise<void> {
  if (!taskId) return;
  try {
    await callService('home_keeper', 'delete_task', { task_id: taskId });
  } catch {
    /* already deleted, or the test that created it failed before it existed */
  }
}

/** Every task currently in the store. */
export async function listTasks(): Promise<Array<Record<string, any>>> {
  return (await callService('home_keeper', 'list_tasks', {}, true)).tasks;
}

/**
 * Every entity state, straight from the REST API.
 *
 * The service API answers questions about Home Keeper's own records; this is how
 * a spec checks what the *entities* built from them look like to Home Assistant
 * (a number's unit and step, a sensor's attributes).
 */
export async function listStates(): Promise<Array<Record<string, any>>> {
  return (await api('/api/states')) as Array<Record<string, any>>;
}

/**
 * The summaries the to-do entity is currently offering (all needs_action).
 *
 * This — not the entity's *state* — is the authoritative, promptly-updated view
 * of the list. `todo_items` is computed on demand, so it reflects a completion
 * immediately; the state string (the needs_action count) is only rewritten when
 * the coordinator refreshes, which is a 5-minute interval plus debounced explicit
 * refreshes. Asserting on the count is therefore racy under load — it cost this
 * suite a CI-only failure. Count `todoSummaries().length` instead.
 */
export async function todoSummaries(): Promise<string[]> {
  const resp = await callService('todo', 'get_items', { entity_id: TODO_ENTITY }, true);
  return resp[TODO_ENTITY].items.map((i: { summary: string }) => i.summary);
}

/**
 * Write the task list layout straight into Home Assistant's per-user frontend
 * data store — the same key the Layout menu writes (`home_keeper_task_layout`).
 *
 * Arriving in a layout rather than pressing into it is what a phone assertion and
 * a screenshot step want: the control row is not what they are about, and a
 * reload then proves the panel reads the stored value on its own.
 *
 * The value is a string (`rows`, `tiles`, `board`), never a boolean, so the key
 * can grow another layout without a migration. An unknown value is the panel's
 * problem, not this helper's: `parseTaskLayout` falls back to rows.
 *
 * Goes through the live `hass` object, which lives on the `<home-assistant>`
 * element — a brand-new blank page has not mounted it yet. Throws rather than
 * silently doing nothing, since a swallowed failure here means the layout was
 * never written and every assertion after it fails somewhere confusing instead.
 */
export async function setTaskLayout(page: Page, value: string): Promise<void> {
  await page.evaluate(async (v) => {
    const hass = (
      document.querySelector('home-assistant') as unknown as {
        hass?: { callWS: (m: unknown) => Promise<unknown> };
      }
    )?.hass;
    if (!hass) throw new Error('setTaskLayout: no `hass` yet — open an HA page first');
    await hass.callWS({ type: 'frontend/set_user_data', key: 'home_keeper_task_layout', value: v });
  }, value);
}

/**
 * Navigate to the Home Keeper panel and wait for the custom element to upgrade.
 * The element renders into its shadow root, so we wait for it to be attached.
 */
export async function openPanel(page: Page): Promise<void> {
  await page.goto(PANEL_URL, { waitUntil: 'domcontentloaded' });
  await page.locator('home-keeper-panel').first().waitFor({ state: 'attached', timeout: 45_000 });
  // Wait for the panel to finish its first render (title appears in shadow DOM).
  await expect(page.locator('home-keeper-panel').first()).toBeVisible();
}

export async function openDashboard(page: Page): Promise<void> {
  await page.goto(DASHBOARD, { waitUntil: 'domcontentloaded' });
  await page.locator('hui-view, home-assistant').first().waitFor({ state: 'attached', timeout: 45_000 });
}

/**
 * Open the e2e dashboard and wait for the (first) custom Home Keeper card to
 * upgrade and render its first row. Returns the card locator. The card lives in
 * the dashboard's nested shadow DOM, which Playwright locators pierce.
 */
export async function openCardDashboard(page: Page) {
  // The card JS is an auto-registered extra module. card-index.ts fires
  // ll-custom-cards-update so the picker refreshes when the module loads late,
  // but on a cold frontend the element may not yet be upgraded when we first
  // arrive. Retry a couple of times so the first test isn't flaky.
  let lastErr: unknown;
  for (let attempt = 0; attempt < 3; attempt++) {
    if (attempt === 0) await openDashboard(page);
    else await page.reload({ waitUntil: 'domcontentloaded' });
    const card = page.locator('home-keeper-card').first();
    try {
      await card.waitFor({ state: 'attached', timeout: 20_000 });
      await expect(card.locator('.hk-row, .hk-empty').first()).toBeVisible({ timeout: 20_000 });
      return card;
    } catch (err) {
      lastErr = err;
    }
  }
  throw lastErr;
}

/**
 * The native to-do card backed by Home Keeper. Assumes the dashboard is open.
 *
 * Scoped by title, not position: the dashboard carries a second to-do card for
 * the household shopping list (the buy-reminder mirror's target), and masonry
 * reflows the column order, so `.first()` would silently pick whichever landed
 * on top.
 */
export const todoCard = (page: Page) =>
  page
    .locator('hui-todo-list-card, todo-list-card')
    .filter({ hasText: 'Home Keeper tasks' })
    .first();

/** Open the row of the profile *name* on a fresh Settings page, and wait for its text
 *  choice. Home Assistant can replace the panel, which folds each row again. */
export async function openBuyProfile(page: Page, panel: Locator, name: string): Promise<Locator> {
  await openPanel(page);
  await openSettingsSection(panel, 'profiles');
  const header = panel
    .locator('#hk-profiles .hk-item-card > .hk-item-header')
    .filter({ has: page.locator('.hk-item-name', { hasText: name }) });
  const row = header.locator('..');
  await expect(async () => {
    if ((await header.getAttribute('aria-expanded')) !== 'true') await header.click();
    await expect(row.getByText('Fabric softener', { exact: true })).toBeVisible({ timeout: 2_000 });
  }).toPass({ timeout: 30_000 });
  return row;
}

/** The household shopping list card — what the buy-reminder mirror writes onto. */
export const shoppingListCard = (page: Page) =>
  page
    .locator('hui-todo-list-card, todo-list-card')
    .filter({ hasText: 'Shopping list' })
    .first();

/**
 * The household's own to-do list card — a seeded `local_todo` list standing in for
 * the Todoist project or kitchen-tablet list a *to-do list sync* writes onto.
 *
 * Scoped by title for the same reason as the two above: three to-do cards share the
 * dashboard and masonry decides the column order.
 */
export const familyChoresCard = (page: Page) =>
  page
    .locator('hui-todo-list-card, todo-list-card')
    .filter({ hasText: 'Family chores' })
    .first();

/** The native calendar card. Assumes the dashboard is already open. */
export const calendarCard = (page: Page) => page.locator('ha-calendar, hui-calendar-card').first();

/** Open the dashboard and return the native to-do card, rendered. */
export async function openTodoCard(page: Page) {
  await openDashboard(page);
  const card = todoCard(page);
  await card.waitFor({ state: 'attached', timeout: 45_000 });
  await expect(card).toBeVisible({ timeout: 30_000 });
  return card;
}

/**
 * Assert a task has left **every** active surface: the native to-do list, the
 * calendar, and the panel's active list (it may still sit in the panel's
 * collapsed Completed/Monitored section, which is deliberately not "active").
 *
 * The suite had no vocabulary for absence before #221, which is how a task that
 * was "Completed" in the panel and still `needs_action` on the to-do entity
 * passed every test the project had. Presence is easy to assert by accident;
 * disappearance has to be asked for.
 */
export async function expectAbsentFromActiveSurfaces(page: Page, name: string): Promise<void> {
  // The entity itself: Home Keeper never emits a COMPLETED item, so absence from
  // the entity's item list *is* absence from needs_action.
  await expect
    .poll(async () => await todoSummaries(), { timeout: 20_000 })
    .not.toContain(name);

  // Both native cards live on the same dashboard, so one navigation covers them.
  const todo = await openTodoCard(page);
  await expect(todo).not.toContainText(name);

  const calendar = calendarCard(page);
  await expect(calendar).toBeVisible({ timeout: 30_000 });
  await expect(calendar).not.toContainText(name);

  await openPanel(page);
  const panel = page.locator('home-keeper-panel').first();
  // Cards inside a collapsed <details> are not visible, so scope to visible ones:
  // a completed one-off legitimately still exists in the Completed section.
  await expect(panel.locator('ha-card.hk-card:visible', { hasText: name })).toHaveCount(0);
}

/** Assert a task is present on the to-do list — the before half of a transition. */
export async function expectOnTodoList(page: Page, name: string): Promise<void> {
  await expect.poll(async () => await todoSummaries(), { timeout: 20_000 }).toContain(name);
  const todo = await openTodoCard(page);
  await expect(todo).toContainText(name);
}

/**
 * Uncaught page errors that a test run may ignore. Each entry has a reason.
 * An uncaught error of any other text fails the test that tracks errors.
 */
export type AllowedPageError = { match: RegExp; reason: string };
export const ALLOWED_PAGE_ERRORS: ReadonlyArray<AllowedPageError> = [];

/**
 * For a spec that runs with `test.use({ serviceWorkers: 'block' })` only. Home
 * Assistant's own update code (`app.*.js`) then calls `addEventListener` on the
 * service worker registration that the block made undefined. The error is in HA code
 * and no Home Keeper code runs in its stack. A spec that allows service workers does
 * not pass this entry, so the same error there still fails.
 */
export const BLOCKED_SERVICE_WORKER_ERROR: AllowedPageError = {
  match: /reading 'addEventListener'[\s\S]*frontend_latest\/app\./,
  reason: 'HA service worker update code with serviceWorkers: block',
};

/**
 * Collect panel-relevant console errors and ALL uncaught page errors. Attach
 * BEFORE navigating. A page error is never filtered by its text: an error from
 * Home Assistant code that Home Keeper causes (a missing `hass`) has no
 * "home keeper" in its stack. Only `ALLOWED_PAGE_ERRORS` is skipped.
 */
export function trackPanelErrors(
  page: Page,
  allowed: ReadonlyArray<AllowedPageError> = [],
): string[] {
  const errors: string[] = [];
  const isRelated = (s: string) => /home.?keeper/i.test(s);
  page.on('pageerror', (e) => {
    const text = `${e.message}\n${e.stack || ''}`;
    if ([...ALLOWED_PAGE_ERRORS, ...allowed].some((a) => a.match.test(text))) return;
    errors.push(`pageerror: ${text}`);
  });
  page.on('console', (msg) => {
    if (msg.type() === 'error' && isRelated(msg.text())) {
      errors.push(`console.error: ${msg.text()}`);
    }
  });
  return errors;
}

/**
 * Open an appliance's detail page on a given sub-tab.
 *
 * The appliance detail is divided into sub-tabs (Parts, Tasks, Documents, Details,
 * Related, History), each with a URL of its own and only the open one rendered — so
 * a test has to say which section it is about. Passing through the list rather than
 * deep-linking keeps the master pane's selection in the picture.
 */
export async function openAppliance(page: Page, assetId: string, tab?: string): Promise<Locator> {
  const panel = page.locator('home-keeper-panel').first();
  // Through the tab rather than the master pane: the appliances *list* is a
  // top-level `#hk-list` at every width, while the 268px master pane only exists
  // once a detail is open and is `display: none` below 1000px anyway.
  await gotoTab(panel, 'appliances');
  await panel.locator(`.detail-open[data-detail-id="${assetId}"]`).click();
  // Below 1000px `.hk-subtabs` is a nowrap horizontal scroller, so Related and
  // History sit off the right edge; Playwright scrolls them into view itself.
  if (tab) await panel.locator(`.hk-subtab[data-tab="${tab}"]`).click();
  return panel;
}

/**
 * Open one of a task page's sub-tabs (Schedule, Notes, History). The page opens on
 * Schedule, so a test about the notes or the history says which it wants.
 */
export async function openTaskTab(
  panel: Locator,
  tab: 'schedule' | 'notes' | 'history',
): Promise<void> {
  await panel.locator(`.hk-subtab[data-tab="${tab}"]`).click();
  await expect(panel.locator(`.hk-subtab[data-tab="${tab}"].active`)).toBeVisible();
}

/**
 * Expand one part row in the appliance editor. A part is a folded `details` until it
 * is the one being edited (issue #296), so a test that fills a part's fields opens it
 * first; opening one closes the others.
 */
export async function openPart(part: Locator): Promise<void> {
  const open = await part.evaluate((d: HTMLDetailsElement) => d.open);
  if (!open) await part.locator('summary').click();
  await expect(part).toHaveAttribute('open', '');
}

/** The three top-level destinations, whichever bar is drawing them. */
export type PanelTab = 'tasks' | 'appliances' | 'settings';

/**
 * Whichever of the panel's two tab bars this width draws.
 *
 * `_tabs()` and `_bottomTabs()` both render at every width — the ids differ
 * (`#tab-*` vs `#mtab-*`) only because two elements cannot share one — and a media
 * query decides which shows. Resolving `:visible` is how a spec asks for "the tab
 * bar" without reading the viewport, which is the same invariant `_render()` keeps.
 */
export function tabBar(panel: Locator, tab: PanelTab): Locator {
  return panel.locator(`#tab-${tab}:visible, #mtab-${tab}:visible`).first();
}

/** Switch view through whichever tab bar is on screen. */
export async function gotoTab(panel: Locator, tab: PanelTab): Promise<void> {
  const bar = tabBar(panel, tab);
  await expect(bar, `neither #tab-${tab} nor #mtab-${tab} is visible`).toBeVisible();
  await bar.click();
}

/**
 * Assert the panel is *showing* `tab`.
 *
 * Not the same as its tab bar being visible, which is what the deep-linking specs
 * used to check: the phone bar is on screen on every view, so `toBeVisible()` there
 * passes whatever the panel is showing. The two bars mark the current destination
 * differently (`ha-tab-group-tab[active]` against `aria-current="page"`), so this
 * asks for whichever mark this width draws.
 */
export async function expectTabActive(panel: Locator, tab: PanelTab): Promise<void> {
  await expect(
    panel.locator(`#tab-${tab}[active]:visible, #mtab-${tab}[aria-current="page"]:visible`).first(),
  ).toBeVisible();
}

/**
 * Open a Settings section, whether it is already on the page or has to be reached
 * through the index.
 *
 * Below 1000px the rail is gone and the index is the screen: one section opens at a
 * time and the URL names it. Above it every section is already rendered and there is
 * nothing to open — which is why this asks what is on screen rather than the width.
 */
export async function openSettingsSection(
  panel: Locator,
  section:
    | 'general'
    | 'duetime'
    | 'cost'
    | 'problem'
    | 'profiles'
    | 'notifications'
    | 'companions'
    | 'transfer',
): Promise<void> {
  await gotoTab(panel, 'settings');
  // Settle on the layout that holds all three parts, so the branch below is decided
  // on a drawn page. Not `index.or(rail)`: `or()` matches on presence and both are
  // always in the DOM, so it resolves to two elements and trips strict mode.
  await expect(panel.locator('.hk-settings-layout')).toBeVisible();
  const row = panel.locator(`.hk-index-row[data-section="${section}"]`);
  if (await row.isVisible()) await row.click();
}

/**
 * Resize, then open the panel — for the specs that *prove* the split is CSS by
 * crossing a breakpoint themselves. Resizing before the first render means the
 * panel's first paint already sees the width under test.
 */
export async function openPanelAt(page: Page, size: Viewport): Promise<Locator> {
  await page.setViewportSize(size);
  await openPanel(page);
  return page.locator('home-keeper-panel').first();
}

/**
 * Make the task list's filter controls visible (#488). A phone folds them behind the
 * Filters button, and the fold is kept per browser, so a spec that clicks a scope pill
 * or a Group by menu calls this first. On a wider screen the controls always show and
 * this does nothing.
 */
export async function openListFilters(panel: Locator): Promise<void> {
  const controls = panel.locator('#hk-list-controls');
  await controls.waitFor({ state: 'attached' });
  if (await controls.isVisible()) return;
  await panel.locator('#hk-filters-btn').click();
  await expect(controls).toBeVisible();
}

/**
 * Open the "Send to" list of a notification row (#521). The control is Home Assistant's
 * own multi-select, and its markup moves between releases: on 2026.10 the label is the
 * opener, and on 2026.11 the label is a plain `span` and only the Add button opens the
 * list. The Add button is the one part that is a button in both, so click that. Never
 * click the label text: it matches 2 elements on the beta, and the first one is inert.
 */
export async function openSendTo(form: Locator): Promise<void> {
  const field = form.locator('ha-selector').filter({ hasText: 'Send to' });
  await expect(field).toHaveCount(1);
  await field.locator('ha-button').first().click();
}

/**
 * Whether *el* holds the keyboard. `ha-button` delegates focus to a button inside its
 * own shadow root, so Playwright's `toBeFocused` (which compares the innermost element)
 * reads the host as inactive. Walk the chain of shadow-root active elements instead.
 */
export async function holdsFocus(el: Locator): Promise<boolean> {
  return el.evaluate((node: Element) => {
    let at: Element | null = document.activeElement;
    while (at) {
      if (at === node) return true;
      at = at.shadowRoot?.activeElement ?? null;
    }
    return false;
  });
}

/**
 * Choose the item *name* in the menu that just opened. Home Assistant can move a new menu
 * one more time after it opens. A click during that move hits the item beside it, so this
 * waits until the item stands still.
 */
export async function chooseMenuItem(page: Page, name: string | RegExp): Promise<void> {
  await (await settledMenuItem(page, name)).click();
}

/** The menu item *name*, when the menu has stopped to move. */
export async function settledMenuItem(page: Page, name: string | RegExp): Promise<Locator> {
  const item = page.getByRole('menuitem', { name }).first();
  await expect(item).toBeVisible();
  let last = -1;
  await expect
    .poll(
      async () => {
        const y = (await item.boundingBox())?.y ?? -1;
        const still = y === last;
        last = y;
        return still;
      },
      { intervals: [150] },
    )
    .toBe(true);
  return item;
}

/**
 * Fail every command of 1 type with the code that the backend uses for a refusal. When
 * *gate* is true the failure waits for `window.__release()`, so a test can close the
 * dialog while the command is in flight.
 */
export async function failCommand(page: Page, type: string, gate = false): Promise<void> {
  await page.evaluate(
    ({ wanted, hold }) => {
      // eslint-disable-next-line @typescript-eslint/no-explicit-any
      const w = window as any;
      const conn = (document.querySelector('home-assistant') as any).hass.connection;
      const orig = conn.sendMessagePromise.bind(conn);
      const open = new Promise<void>((resolve) => (w.__release = resolve));
      conn.sendMessagePromise = (msg: any) =>
        msg?.type === wanted
          ? (hold ? open : Promise.resolve()).then(() =>
              Promise.reject({ code: 'not_allowed', message: 'Refused on purpose' }),
            )
          : orig(msg);
    },
    { wanted: type, hold: gate },
  );
}
