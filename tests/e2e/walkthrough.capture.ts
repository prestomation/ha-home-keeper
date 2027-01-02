/**
 * One-off **video** walkthrough capture for PR / README documentation — not part
 * of the e2e suite (filename does not match *.spec.ts). It records narrated tours
 * of the Home Keeper panel as WebMs, which ci/capture-video.sh then transcodes to
 * mp4 (+ a GIF fallback) under docs/videos/.
 *
 * Run it through the wrapper (recommended — it does the ffmpeg transcode too):
 *   bash ci/capture-video.sh
 *
 * Or directly (raw WebM only), from tests/e2e/:
 *   VIDEO_DIR=../../docs/videos npx playwright test \
 *     --config=walkthrough.config.ts
 *
 * ## Two tours, one harness
 *
 * The phone layout is different enough that the desktop tour documents none of it:
 * the tabs are along the bottom, Add floats, the edit drawer is a modal sheet, and
 * Settings opens on an index. So there are two tours, each recorded in its own
 * context.
 *
 * A context, not a resize. `recordVideo.size` is fixed when the context is created,
 * so resizing mid-recording leaves a 390px viewport sitting in a third of a 1280x800
 * frame beside a grey void — which is why an earlier attempt at this concluded the
 * phone layout could not be recorded at all. A second context at 390x844 records it
 * correctly framed.
 *
 * Two `test()` blocks rather than one, so each gets its own timeout and a flaky
 * phone tour cannot take the desktop recording down with it — this is a soft gate,
 * and half a walkthrough beats none.
 *
 * Video needs the recording wired at the browser *context* level and the file is
 * only flushed when the context closes, so each tour builds its own authenticated
 * context (reusing the auth state global-setup wrote) rather than the default
 * `page` fixture, then saves the video to a stable name we can transcode.
 */
import * as fs from 'fs';
import { test, expect, Browser, Locator, Page } from '@playwright/test';
import { resolve } from 'path';
import {
  authToken,
  callService,
  createTask,
  daysFromNow,
  deleteTask,
  gotoTab,
  openListFilters,
  openPanel,
  openDashboard,
  openPart,
  openSettingsSection,
  openTaskTab,
} from './tests/helpers';
import { openAddTrigger, searchTriggers, showDeviceTriggers } from './automation-triggers';
import { ASSET, PART, TASK } from './fixture-ids';
import { FIRMWARE_PRESET, markAllPresetsSeen, suggestOnly } from './user-data';
import { DESKTOP, PHONE, Viewport } from './viewports';

const OUT = process.env.VIDEO_DIR || '/tmp/home-keeper-video';
const STATE_PATH = resolve(__dirname, '.auth/state.json');
const VIEWER_STATE_PATH = resolve(__dirname, '.auth/viewer-state.json');

/** A readable pause so motion in the recording is easy to follow. */
const BEAT = 900;

/** Scroll the task list until its bar is pinned to the top (#488). */
async function pinListBar(page: Page, panel: Locator): Promise<void> {
  await expect(async () => {
    const card = await panel.locator('#hk-list ha-card.hk-card').first().boundingBox();
    await page.mouse.move((card?.x ?? 100) + 20, (card?.y ?? 300) + 10);
    await page.mouse.wheel(0, 500);
    await expect(panel.locator('.hk-listbar[data-stuck]')).toHaveCount(1, { timeout: 1000 });
  }).toPass({ timeout: 15_000 });
}

/**
 * Pick *option* in an `ha-select` and wait until *effect* reads *text*, trying again
 * until it does.
 *
 * The check is on the effect, never on the select: `ha-select` holds every option as a
 * child, so its text contains each label whether or not the pick took. One open and
 * one click is also not enough in a drawer that is still re-rendering from the last
 * field: the click can land on an element the re-render then replaces. Each try opens
 * the menu unless a missed try left it open, and picks again. No Escape: the drawer
 * closes on Escape too.
 */
async function pickUntil(
  page: Page,
  select: Locator,
  option: RegExp,
  effect: Locator,
  text: string,
): Promise<void> {
  await expect(async () => {
    const item = page.getByRole('menuitem', { name: option }).first();
    if (!(await item.isVisible().catch(() => false))) {
      await select.scrollIntoViewIfNeeded();
      await select.click();
    }
    await item.click({ timeout: 3_000 });
    await expect(effect).toHaveText(text, { timeout: 3_000 });
  }).toPass({ intervals: [500, 1_000, 2_000], timeout: 20_000 });
}

type Tour = {
  /** Names the test, and the variant ci/capture-video.sh transcodes. */
  name: string;
  size: Viewport;
  /** Basename under VIDEO_DIR. Kept in step with ci/capture-video.sh's VARIANTS. */
  file: string;
  run: (page: Page, panel: Locator) => Promise<void>;
};

/**
 * Turn on auto-buy for the water heater's anode rod, so the tour has a buy
 * reminder to walk through. The seeded store has none.
 *
 * Mirrors `screenshots.capture.ts`: a part's attached file is upload-only, so the
 * `update_asset` payload has to echo back only the fields the schema accepts. And
 * enabling auto-buy on a part *already* at its reorder point crosses no threshold,
 * so the stock is nudged up and back to make the crossing actually happen — the
 * part ends on its seeded quantity either way.
 *
 * Driven from Node over REST rather than through `page.evaluate`, and that is not a
 * style choice. `update_asset` with `create_buy_task` materializes a buy task, a buy
 * task owns per-task entities, and a change to the entity set reloads the config entry
 * — which re-registers the sidebar panel and makes Home Assistant's frontend navigate.
 * Run inside the browser, the seed therefore raced a navigation it had itself caused,
 * and the two `adjust_part_stock` calls after it lived in an execution context that
 * could be destroyed underneath them:
 *
 *     Error: page.evaluate: Execution context was destroyed,
 *     most likely because of a navigation.
 *
 * The tour then walked on with no buy reminder and died at the Shopping section three
 * beats later, which is where it read as a failure. Nothing here needs the browser —
 * these are plain service calls — so taking them out of the page removes the race
 * rather than waiting it out.
 */
async function seedBuyReminder(): Promise<void> {
  const { assets } = await callService('home_keeper', 'list_assets', {}, true);
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  const heater = assets.find((a: any) => a.id === ASSET.waterHeater);
  if (!heater) throw new Error('the seeded water heater is missing from the store');
  const WRITABLE = [
    'id', 'name', 'part_number', 'type', 'vendor', 'cost', 'url', 'notes',
    'replace_interval', 'replace_unit', 'last_replaced', 'stock', 'reorder_at',
    'stock_unit', 'consume_quantity', 'create_buy_task', 'restock_quantity',
  ];
  await callService('home_keeper', 'update_asset', {
    asset_id: heater.id,
    parts: heater.parts.map((p: Record<string, unknown>) => {
      const out: Record<string, unknown> = {};
      for (const key of WRITABLE) if (p[key] !== undefined && p[key] !== null) out[key] = p[key];
      if (p.id === PART.anode) {
        out.create_buy_task = true;
        out.restock_quantity = 4;
      }
      return out;
    }),
  });
  for (const delta of [1, -1]) {
    await callService('home_keeper', 'adjust_part_stock', {
      asset_id: heater.id,
      part_id: PART.anode,
      delta,
    });
    await new Promise((r) => setTimeout(r, 1000));
  }
}

/**
 * Record one tour into a context of its own, and save it under a stable name.
 *
 * The whole of the per-tour mechanism, so the two scripts below are nothing but
 * beats. The recording is flushed to disk only on `context.close()`, after which
 * `page.video().saveAs()` can name it.
 */
async function recordTour(browser: Browser, tour: Tour): Promise<void> {
  const context = await browser.newContext({
    storageState: STATE_PATH,
    viewport: tour.size,
    recordVideo: { dir: OUT, size: tour.size },
  });
  const page = await context.newPage();
  try {
    await tour.run(page, page.locator('home-keeper-panel').first());
  } finally {
    await context.close();
    const video = page.video();
    if (video) await video.saveAs(resolve(OUT, tour.file));
  }
}

/** The wide tour: the panel as a desktop browser draws it. */
async function desktopTour(page: Page, panel: Locator): Promise<void> {
  // 1. Land on the admin panel — the task list with overdue / due-soon tasks and
  //    the first-run orientation banner.
  await openPanel(page);
  // Show the banner and dismiss it *if it is there*, rather than requiring it.
  //
  // Dismissal persists in HA's per-user frontend store, so the first attempt spends
  // it for the whole container — and a `toBeVisible()` here meant every Playwright
  // retry died on step 1 before reaching whatever had actually gone wrong. One flaky
  // beat later in the tour therefore read as three identical failures and burned the
  // retries that exist to absorb it. The run that matters (a fresh container, which
  // is what CI gives it) still lands on the banner and still lingers on it.
  const intro = panel.locator('.hk-intro');
  if (await intro.isVisible().catch(() => false)) {
    await page.waitForTimeout(BEAT * 2);
    await panel.locator('ha-button.hk-intro-dismiss').click();
    await expect(intro).toHaveCount(0);
  }
  // Let the list re-render/settle after the banner collapses before clicking into it.
  await expect(panel.locator('#add-btn')).toBeVisible();
  await page.waitForTimeout(BEAT);

  // 1a. Preset suggestions. The container's 2 update entities match the Firmware
  //     update available preset, so after the intro the panel offers it once in a
  //     dialog. Not now leaves a card above the list, and the card's Not now hides
  //     it. global-setup marks every preset seen, so clear that first, and put it back
  //     after, so no later beat meets either surface.
  await suggestOnly(authToken(), FIRMWARE_PRESET);
  try {
    await openPanel(page);
    const presetDialog = panel.locator('ha-dialog.hk-preset-dialog');
    await expect(presetDialog.locator('label.hk-preset-pick')).toBeVisible({ timeout: 20_000 });
    await page.waitForTimeout(BEAT * 2);
    await presetDialog.locator('ha-button.hk-preset-dialog-later').click();
    const presetCard = panel.locator('.hk-preset-nudge');
    await expect(presetCard).toBeVisible();
    await page.waitForTimeout(BEAT * 2);
    await presetCard.locator('ha-button.hk-preset-nudge-hide').click();
    await expect(presetCard).toHaveCount(0);
    await page.waitForTimeout(BEAT);
  } finally {
    await markAllPresetsSeen(authToken());
  }

  // 1b. Put a part below its reorder point so there is a buy reminder to show. The
  //     seed has none, and a Shopping pill filtering to "No tasks match this filter"
  //     is a beat that shows nothing.
  await seedBuyReminder();
  // The water filter task takes 2 parts (#493): its pre-filter and 250 ml of
  // descaler. Its row shows 1 "2 parts" chip, and step 2 shows a chip for each. No
  // beat of its own: the link rides the beats that 1c to 2 already have, and 2a
  // puts the seeded link back.
  const waterLinks = (parts: Record<string, unknown>[]) =>
    callService('home_keeper', 'set_task_consumable', { task_id: TASK.waterFilter, parts });
  const sediment = { asset_id: ASSET.waterHeater, part_id: PART.sedimentFilter };
  await waterLinks([
    sediment,
    { asset_id: ASSET.waterHeater, part_id: PART.descaler, quantity: 250 },
  ]);
  // The seed reloads the config entry (a buy task owns entities), which re-registers
  // the panel and bounces the frontend. Land on the panel again afterwards rather than
  // filming whatever the bounce chose.
  await openPanel(page);
  await gotoTab(page, 'tasks');

  // 1c. The Shopping section — a buy reminder has no due date of its own, so it
  //     reads as due immediately. Rather than joining the overdue pile it gets its
  //     own section, and a "Low stock" pill in place of the overdue one.
  const shoppingSection = panel.locator('details.hk-group[data-bucket="shopping"]');
  await expect(shoppingSection).toBeVisible();
  await shoppingSection.scrollIntoViewIfNeeded();
  await page.waitForTimeout(BEAT * 2);

  // 1d. Shopping filter — the same reminders on their own, for a shopping trip.
  const shoppingBtn = panel.locator('.hk-seg[data-seg="filter"] .hk-seg-btn[data-seg-val="shopping"]');
  await shoppingBtn.scrollIntoViewIfNeeded();
  await shoppingBtn.click();
  await expect(panel.locator('ha-card.hk-card')).not.toHaveCount(0);
  await page.waitForTimeout(BEAT * 2);
  const allBtn = panel.locator('.hk-seg[data-seg="filter"] .hk-seg-btn[data-seg-val="all"]');
  await allBtn.click();
  await page.waitForTimeout(BEAT);

  // 1d-0. The spend totals above the list (#460). All time opens the completions
  //       with a cost, and a second press closes them.
  const spendAll = panel.locator('.hk-spend [data-spend="all"]');
  await spendAll.scrollIntoViewIfNeeded();
  await spendAll.click();
  await expect(panel.locator('.hk-spend-row').first()).toBeVisible();
  await page.waitForTimeout(BEAT * 2);
  await spendAll.click();
  await expect(panel.locator('.hk-spend-row')).toHaveCount(0);
  await page.waitForTimeout(BEAT);

  // 1d-1. A battery task's part chip is a link. One click opens the Batteries
  //       appliance on the part the task takes, scrolled to and marked; Back
  //       returns to the list.
  const partChip = panel
    .locator(`ha-card.hk-card[data-id="${TASK.doorBattery}"] ha-assist-chip.hk-part-chip`);
  await partChip.scrollIntoViewIfNeeded();
  await page.waitForTimeout(BEAT);
  await partChip.click();
  await expect(panel.locator(`.hk-part-row.hk-part-focus[data-part-row="${PART.aaa}"]`)).toBeVisible();
  await page.waitForTimeout(BEAT * 2);
  await page.goBack();
  await expect(panel.locator('#add-btn')).toBeVisible();

  // 1d-2. Counted wear items. The Counted pill, then the row itself: a use task has
  //       no due date at all, so the count chip is the only thing on the row that
  //       says anything — which is exactly why the section exists. Then one tap of
  //       Done, which counts a wear and moves the chip up by 1.
  const countedBtn = panel.locator(
    '.hk-seg[data-seg="filter"] .hk-seg-btn[data-seg-val="counted"]',
  );
  await countedBtn.scrollIntoViewIfNeeded();
  await countedBtn.click();
  const countedRow = panel.locator(`ha-card.hk-card[data-id="${TASK.wearJacket}"]`);
  await expect(countedRow).toBeVisible();
  // Read the count rather than naming it. The seed says 17, but a retry re-uses the
  // same container, and this step *completes* the use task — so attempt 2 opens on
  // 18 and a literal 17 fails on a tour that is working correctly. That is the same
  // trap the e2e specs had; the tour kept it a commit longer.
  //
  // Read off the chip's `label` attribute, not the row's text. The chip paints its
  // label inside its own shadow root, so `innerText` on the row comes back without
  // the number — Playwright's own text matching pierces the shadow root and finds
  // it, which is why the assertion above passes while the read below does not. A
  // `?? '0'` fallback turned that into "expected 1 of 25 wears" against a row that
  // was correctly reading 18, so the read has to fail loudly instead: the regex
  // form of `toHaveAttribute` waits for a parsable label and no fallback is needed.
  const countChip = countedRow.locator('ha-assist-chip.hk-counted').first();
  await expect(countChip).toHaveAttribute('label', /^\d+ of 25 wears$/);
  const wears = Number(((await countChip.getAttribute('label')) ?? '').split(' ')[0]);
  await page.waitForTimeout(BEAT * 3);
  // Done on the row counts one use. The chip is the feedback, so linger on the new
  // number rather than cutting away the moment the click lands.
  await countedRow.locator('.done-btn').first().click();
  await expect(countChip).toHaveAttribute('label', `${wears + 1} of 25 wears`, {
    timeout: 15_000,
  });
  await page.waitForTimeout(BEAT * 3);
  await allBtn.click();
  await page.waitForTimeout(BEAT);

  // 1e. The text filter beside the pills (#297). Typed a character at a time, because
  //     the point of the beat is that the list narrows *as* the word arrives and the
  //     pills' counts come down with it — a `fill()` would jump straight to the answer
  //     and show none of that.
  const searchBox = panel.locator('.hk-search-input');
  await searchBox.scrollIntoViewIfNeeded();
  await searchBox.click();
  await searchBox.pressSequentially('filter', { delay: 110 });
  await expect(panel.locator('#hk-list ha-card.hk-card')).not.toHaveCount(0);
  await page.waitForTimeout(BEAT * 3);
  await panel.locator('.hk-search-clear').click();
  await expect(searchBox).toHaveValue('');
  await page.waitForTimeout(BEAT);

  // 1f. The Layout menu, beside Group by. Rows is the list this tour has walked so
  //     far; Tiles redraws every task as a card, three to a row, and Board turns the
  //     Group by sections into columns read across. The actions a row carries inline
  //     have nowhere to go on a card that small, so a press opens them as a sheet —
  //     which is the beat between the two layouts here. Back to Rows at the end,
  //     because the choice is stored per user and every later beat is a list.
  const layoutMenu = panel.locator('select[data-seg-select="layout"]');
  await layoutMenu.selectOption('tiles');
  const firstTile = panel.locator('.hk-tile:visible').first();
  await expect(firstTile).toBeVisible();
  await page.waitForTimeout(BEAT * 2);
  await firstTile.click();
  await expect(panel.locator(':is(ha-dialog, ha-adaptive-dialog)[open] .hk-sheet-row[data-action="open"]')).toBeVisible();
  await page.waitForTimeout(BEAT * 2);
  await page.keyboard.press('Escape');
  await expect(panel.locator(':is(ha-dialog, ha-adaptive-dialog)[open]')).toHaveCount(0);
  await layoutMenu.selectOption('board');
  await expect(panel.locator('.hk-board-col .hk-bcard').first()).toBeVisible();
  await page.waitForTimeout(BEAT * 2);
  await layoutMenu.selectOption('rows');
  await expect(panel.locator('#hk-list ha-card.hk-card .hk-card-row').first()).toBeVisible();
  await page.waitForTimeout(BEAT);

  // 1g. Task photos (#399). The fridge filter row carries its cover thumbnail, and
  //     its page shows the cover beside the name and the strip first in the
  //     Schedule tab. Back to the list after.
  await panel.locator(`.detail-open[data-detail-id="${TASK.fridgeFilter}"]`).click();
  await expect(panel.locator('.hk-photo')).not.toHaveCount(0);
  await expect(panel.locator('.hk-task-cover-img')).toHaveAttribute('src', /authSig=/, {
    timeout: 15_000,
  });
  await page.waitForTimeout(BEAT * 2);
  await page.goBack();
  await expect(panel.locator('#hk-list')).toBeVisible();

  // 1g2. Photos in the New task form (#399). Pick 2 photos under the notes, show
  //      them as the cover and the strip, then Cancel: nothing is stored.
  await panel.locator('#add-btn').click();
  const formPhotos = panel.locator('#hk-task-form .hk-form-photos');
  await expect(formPhotos).toBeVisible();
  await panel
    .locator('#hk-task-form ha-selector-text')
    .first()
    .locator('input, textarea')
    .fill('Replace the under-sink filter');
  await formPhotos.locator('.hk-staged-add + input[type="file"]').setInputFiles(
    ['filter-housing', 'cartridge-label'].map((stem) => {
      const dir = resolve(
        __dirname,
        '../integration/ha_config/home_keeper/task_photos',
        TASK.fridgeFilter,
      );
      const file = fs.readdirSync(dir).find((f) => f.endsWith(`__${stem}.jpg`));
      if (!file) throw new Error(`no seeded photo ${stem}`);
      return { name: `${stem}.jpg`, mimeType: 'image/jpeg', buffer: fs.readFileSync(resolve(dir, file)) };
    }),
  );
  await expect(formPhotos.locator('.hk-staged')).toHaveCount(2);
  await formPhotos.scrollIntoViewIfNeeded();
  await page.waitForTimeout(BEAT * 2);
  await panel.locator('#f-cancel').click();
  await expect(panel.locator('#hk-task-form')).toHaveCount(0, { timeout: 10_000 });

  // 1h. After photos (#399). The caret beside Done on a one-tap task offers "Done
  //     with photo or note…", and a done one-off shows its after photo beside the
  //     cover. Nothing is logged: the menu closes with Escape.
  const furnaceSplit = panel.locator(`.hk-split[data-id="${TASK.furnaceFilter}"]`).first();
  await furnaceSplit.scrollIntoViewIfNeeded();
  await furnaceSplit.locator('.hk-split-caret').click();
  await expect(furnaceSplit.locator('.hk-defer-details')).toBeVisible();
  await page.waitForTimeout(BEAT);
  await page.keyboard.press('Escape');
  await page.goto(`/home-keeper/tasks/${TASK.carRegistration}`, { waitUntil: 'domcontentloaded' });
  await expect(panel.locator('.hk-head-photos .hk-head-photo')).toHaveCount(2, { timeout: 15_000 });
  await page.waitForTimeout(BEAT * 2);
  await page.goBack();
  await expect(panel.locator('#hk-list')).toBeVisible();

  // 1h2. The completion action (#660). The task watches a toggle helper, so the form
  //      offers to turn that helper off. 1 tap takes the offer, and the task page
  //      shows it in the row Completion action.
  const actionTask = await createTask({
    name: 'Clean the air purifier filter',
    recurrence_type: 'sensor',
    sensor: { entity_id: 'input_boolean.hk_action_flag', mode: 'state', state: 'on' },
  });
  try {
    await page.goto(`/home-keeper/tasks/${actionTask}`, { waitUntil: 'domcontentloaded' });
    await panel.locator('.d-edit').click();
    const offer = panel.locator('#hk-action-suggest');
    await expect(offer).toBeVisible();
    await offer.scrollIntoViewIfNeeded();
    await page.waitForTimeout(BEAT * 2);
    await offer.click();
    await expect(panel.locator('#hk-action-note b')).toBeVisible();
    await panel.locator('#hk-action-note').scrollIntoViewIfNeeded();
    await page.waitForTimeout(BEAT * 2);
    await panel.locator('#f-save').click();
    await expect(panel.locator('.d-action-entity')).toBeVisible();
    await page.waitForTimeout(BEAT * 2);
  } finally {
    await deleteTask(actionTask);
  }
  await page.goto('/home-keeper', { waitUntil: 'domcontentloaded' });
  await expect(panel.locator('#hk-list')).toBeVisible();

  // 2. Open a task's detail page — full schedule, notes, completion history, and
  //    (since this task is linked to parts with a product URL) a clickable
  //    "Linked consumables" row that jumps straight to buying the replacement.
  //    The task takes 2 parts here (#493, linked in 1b), so the page shows a stock
  //    chip for each.
  const taskRow = panel.locator(`.detail-open[data-detail-id="${TASK.waterFilter}"]`);
  await expect(taskRow).toBeVisible();
  await taskRow.click();
  // The page opens on Schedule; Notes and History are sub-tabs, like an appliance.
  await expect(panel.locator('.hk-subtab[data-tab="schedule"].active')).toBeVisible();
  await page.waitForTimeout(BEAT * 2);
  await openTaskTab(panel, 'history');
  await expect(panel.locator('.hk-hist-list li').first()).toBeVisible();
  await page.waitForTimeout(BEAT * 2);

  // 2a. "Move date" on a history row — back-dates/corrects a completion's
  //     timestamp without touching its note/cost/photo/who. Escape without saving
  //     so the walkthrough leaves the seeded data untouched.
  await panel.locator('.hk-hist-move').first().click();
  await expect(panel.locator('ha-dialog[open] ha-selector-datetime').first()).toBeVisible();
  await page.waitForTimeout(BEAT * 2);
  await page.keyboard.press('Escape');
  await expect(panel.locator('ha-dialog[open]')).toHaveCount(0);
  await waterLinks([sediment]);
  await page.waitForTimeout(BEAT);

  // 2a1. Snooze and skip, the answers to a due task that are not "done". They hang
  //      off a caret beside Done rather than sitting next to it, so the tour opens
  //      the menu, lingers on the line each entry carries, then shows the snooze
  //      dialog resolving its preset to a real date. Escape out of both so the
  //      seeded schedule is left where the later beats expect it.
  //      This task is overdue, so the menu holds 2 entries and not 3: due today is
  //      withheld on a task that is already due, because there is no due date to
  //      bring nearer. The dashboard card at step 8a carries the verb on this tour,
  //      on the rows of the tasks due in the future, and the phone tour opens the
  //      same menu on one of those tasks at its step 4. Neither costs this tour a
  //      navigation: the desktop walk is the long one, and its budget is thin.
  //      Every locator here is scoped to the detail actions: the list beside the
  //      detail renders its own split buttons, so an unscoped `.hk-defer-snooze`
  //      finds one of their closed menus instead of the open one.
  const detailActions = panel.locator('.hk-detail-actions');
  await detailActions.locator('.hk-split-caret').click();
  await expect(detailActions.locator('.hk-defer-menu .hk-defer-skip')).toBeVisible();
  await expect(detailActions.locator('.hk-defer-menu .hk-defer-due-today')).toHaveCount(0);
  await page.waitForTimeout(BEAT * 2);
  await detailActions.locator('.hk-defer-snooze').click();
  await expect(panel.locator('ha-dialog[open] .hk-snooze-hint')).toBeVisible();
  await page.waitForTimeout(BEAT * 2);
  await page.keyboard.press('Escape');
  await expect(panel.locator('ha-dialog[open]')).toHaveCount(0);
  await page.waitForTimeout(BEAT);

  // 2a2. Notes are Markdown. The seeded note already renders as headings, a
  //      numbered list, a quote and a link; open the inline editor to show it
  //      being authored, with the live preview updating as the text is typed.
  await openTaskTab(panel, 'notes');
  await page.waitForTimeout(BEAT);
  await panel.locator('.d-note-edit').click();
  const walkNote = panel.locator('.d-note-input');
  await expect(walkNote).toBeVisible();
  await page.waitForTimeout(BEAT);
  // Type rather than fill so the preview visibly catches up — that's the point.
  await walkNote.fill('');
  await walkNote.pressSequentially('## Next time\n\n- Order **two** cartridges\n', {
    delay: 28,
  });
  await expect(panel.locator('.hk-md-preview ha-markdown h2')).toBeVisible();
  await page.waitForTimeout(BEAT * 2);
  // Cancel — the tour must leave the seeded note as it found it.
  await panel.locator('.d-note-cancel').click();
  await expect(panel.locator('.d-note-edit')).toBeVisible();
  await page.waitForTimeout(BEAT);
  await openTaskTab(panel, 'schedule');

  // 2a3. Edit opens beside the page rather than replacing it: the form slides in as a
  //      column and the schedule, notes and history stay where they were. Cancel, so
  //      the tour changes nothing here either.
  await panel.locator('.d-edit').click();
  await expect(panel.locator('#hk-task-form')).toBeVisible();
  await page.waitForTimeout(BEAT * 3);
  await panel.locator('#f-cancel').click();
  await expect(panel.locator('#hk-form')).toHaveCount(0);
  await page.waitForTimeout(BEAT);

  await panel.locator('#back-btn').click();
  await expect(panel.locator('#add-btn')).toBeVisible();
  await page.waitForTimeout(BEAT);

  // 2a4. Duplicate. Ten near-identical tasks — one per moisture sensor — used to mean
  //      ten full trips through the form. Press Duplicate on a sensor task and the
  //      create form opens already filled in, everything but the history, the tag and
  //      the meter's starting reading, so the copy is a field or two from done. The
  //      pause after the click is the point: the form fills itself in. Cancel, so the
  //      tour leaves the seeded data as every later frame expects it.
  //
  //      A dormant usage task has no due date to sort by, so it lives in the collapsed
  //      Monitored group. Open that first — the row exists either way, which is why a
  //      plain click times out rather than failing on a missing locator.
  const monitored = panel.locator('details.hk-group[data-group-key="status:monitored"]');
  if (!(await monitored.evaluate((el: HTMLDetailsElement) => el.open))) {
    await monitored.locator('summary').click();
    await page.waitForTimeout(BEAT);
  }
  await panel.locator(`.detail-open[data-detail-id="${TASK.nozzleUsage}"]`).click();
  await expect(panel.locator('.d-dup')).toBeVisible();
  await page.waitForTimeout(BEAT);
  await panel.locator('.d-dup').click();
  await expect(panel.locator('#hk-task-form')).toBeVisible();
  await page.waitForTimeout(BEAT * 3);
  await panel
    .locator('#hk-task-form ha-selector-text input')
    .first()
    .fill('Water the ferns');
  await page.waitForTimeout(BEAT * 2);
  await panel.locator('#f-cancel').click();
  await expect(panel.locator('#hk-form')).toHaveCount(0);
  await page.waitForTimeout(BEAT);

  await panel.locator('#back-btn').click();
  await expect(panel.locator('#add-btn')).toBeVisible();
  await page.waitForTimeout(BEAT);

  // 2b. A synced problem-sensor task. It mirrors a device_class: problem binary
  //     sensor, so it can't be completed here — but it has no device to model, so
  //     its detail page offers an inline note for next time the problem fires (the
  //     fix, a part number, where the shut-off is). The note persists across the
  //     mirror clearing/re-arming and even being deleted and recreated.
  const problemRow = panel
    .locator('.hk-card', { hasText: 'Sump pump problem' })
    .locator('.detail-open')
    .first();
  await expect(problemRow).toBeVisible();
  await problemRow.click();
  await expect(panel.locator('.hk-managed-prompt')).toBeVisible();
  await page.waitForTimeout(BEAT);
  await openTaskTab(panel, 'notes');
  await panel.locator('.d-note-edit').click();
  const noteBox = panel.locator('.d-note-input');
  await expect(noteBox).toBeVisible();
  await page.waitForTimeout(BEAT);
  await noteBox.fill(
    'Reset the pump breaker in the garage panel, then prime it. Spare float switch: part #SFS-200 in the utility drawer.',
  );
  await page.waitForTimeout(BEAT);
  await panel.locator('.d-note-save').click();
  await expect(panel.locator('.d-note-edit')).toBeVisible();
  await page.waitForTimeout(BEAT * 2);
  await panel.locator('#back-btn').click();
  await expect(panel.locator('#add-btn')).toBeVisible();
  await page.waitForTimeout(BEAT);

  // 2c. NFC/RFID tags. Bind a tag to the fridge-filter task (quick-log) and
  //     scan-lock the furnace filter, show the chips and the blocked Done with its
  //     explanatory toast, then unbind both so the seeded data is untouched.
  await page.evaluate(async (IDS) => {
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const hass = (document.querySelector('home-assistant') as any)?.hass;
    if (!hass) return;
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const tags: any[] = await hass.callWS({ type: 'tag/list' });
    if (!tags.some((t) => t.id === 'fridge-filter-tag')) {
      await hass.callWS({ type: 'tag/create', tag_id: 'fridge-filter-tag', name: 'Fridge filter' });
    }
    await hass.callService('home_keeper', 'update_task', {
      task_id: IDS.TASK.fridgeFilter,
      tag_id: 'fridge-filter-tag',
    });
    await hass.callService('home_keeper', 'update_task', {
      task_id: IDS.TASK.furnaceFilter,
      tag_id: 'fridge-filter-tag',
      require_tag_scan: true,
    });
  }, { TASK });
  await page.goto('/home-keeper', { waitUntil: 'domcontentloaded' });
  await expect(panel.locator('#add-btn')).toBeVisible();
  const nfcChip = panel.locator(`.hk-card[data-id="${TASK.fridgeFilter}"] .hk-tag`);
  await expect(nfcChip).toBeVisible({ timeout: 10_000 });
  await nfcChip.scrollIntoViewIfNeeded();
  await page.waitForTimeout(BEAT * 2);
  // Tap the scan-locked task's greyed Done — the toast explains a scan is needed.
  const lockedDone = panel.locator(`.hk-card[data-id="${TASK.furnaceFilter}"] .done-blocked-wrap`);
  await expect(lockedDone).toBeVisible();
  await lockedDone.click();
  await page.waitForTimeout(BEAT * 3); // linger so the toast reads on video
  await page.evaluate(async (IDS) => {
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const hass = (document.querySelector('home-assistant') as any)?.hass;
    if (!hass) return;
    await hass.callService('home_keeper', 'update_task', {
      task_id: IDS.TASK.furnaceFilter,
      tag_id: null,
      require_tag_scan: false,
    });
    await hass.callService('home_keeper', 'update_task', {
      task_id: IDS.TASK.fridgeFilter,
      tag_id: null,
    });
  }, { TASK });
  await page.goto('/home-keeper', { waitUntil: 'domcontentloaded' });
  await expect(panel.locator('#add-btn')).toBeVisible();
  await page.waitForTimeout(BEAT);

  // 3. Create a task — the drawer opens beside the list rather than over it, so
  //    the list keeps its place while the form is filled in. Linger on that first,
  //    then show the recurrence picker switching modes.
  await panel.locator('#add-btn').click();
  await expect(panel.locator('#hk-form')).toBeVisible();
  await expect(panel.locator('.hk-shell-drawer')).toBeVisible();
  await page.waitForTimeout(BEAT * 2);
  await panel
    .locator('#hk-task-form ha-selector-text')
    .first()
    .locator('input, textarea')
    .fill('Replace dishwasher filter');
  await page.waitForTimeout(BEAT);
  const recurrence = panel.locator('#hk-task-form ha-select').first();
  await recurrence.click();
  await page.getByRole('menuitem', { name: /fixed schedule/i }).first().click();
  await expect(panel.locator('#hk-task-form ha-selector-datetime').first()).toBeVisible();
  await page.waitForTimeout(BEAT);
  // A weekly schedule on more than one day (#390): pick weekly, then press Tuesday
  // and Friday. The rule summary and the next dates rewrite under the form.
  await panel.locator('#hk-task-form-cadence ha-select').first().click();
  await page.getByRole('menuitem', { name: /^weekly$/i }).first().click();
  const dayRow = panel.locator('#hk-rule-days');
  await expect(dayRow).toBeVisible();
  // A new task starts on today, so today's day is already pressed. Press Tuesday and
  // Friday first, then release any other day, so the step works on every day.
  const days = ['MO', 'TU', 'WE', 'TH', 'FR', 'SA', 'SU'];
  for (const pass of ['press', 'release']) {
    for (const day of days) {
      const btn = dayRow.locator(`.hk-day-btn[data-day="${day}"]`);
      const want = day === 'TU' || day === 'FR';
      const pressed = (await btn.getAttribute('aria-pressed')) === 'true';
      if (pass === 'press' ? want && !pressed : !want && pressed) await btn.click();
    }
  }
  await expect(dayRow.locator('.hk-day-btn[aria-pressed="true"]')).toHaveCount(2);
  await page.waitForTimeout(BEAT);
  // A weekday of the month (#391): pick monthly, then "Monthly on" the weekday that
  // the start date falls on, such as "the second Tuesday". The day row goes away.
  await panel.locator('#hk-task-form-cadence ha-select').first().click();
  await page.getByRole('menuitem', { name: /^monthly$/i }).first().click();
  const monthBy = panel.locator('#hk-task-form-cadence ha-select').nth(1);
  await expect(monthBy).toBeVisible();
  await monthBy.click();
  await page.getByRole('menuitem', { name: /^the (first|second|third|fourth|last) /i }).first().click();
  await expect(panel.locator('#hk-form-summary-value')).toContainText(/on the /i);
  await page.waitForTimeout(BEAT);

  // 3b. The **active season**: hold a repeating task to the part of the year it
  //     belongs in. Switch back to a floating cadence, turn the season on, then add a
  //     second window — the reveal, and the list growing under it, is the motion a
  //     still cannot carry. The summary strip above the button rewrites itself each
  //     time, so linger on it.
  await recurrence.click();
  await page.getByRole('menuitem', { name: /after each completion/i }).first().click();
  await page.waitForTimeout(BEAT);
  const seasonSwitch = panel
    .locator('#hk-task-form-season ha-switch')
    .first();
  await seasonSwitch.click();
  await expect(panel.locator('#hk-task-form-season-1')).toBeVisible();
  await page.waitForTimeout(BEAT);
  // The windows open below the fold of a drawer that scrolls its own content, so
  // follow them down — the reveal is the point of this beat. Scroll to the control
  // itself rather than by a fixed distance, which lands differently in every
  // viewport (CI's gif showed the switch and the first window, and stopped there).
  const addSeason = panel.locator('#hk-season-add');
  await addSeason.scrollIntoViewIfNeeded();
  await page.waitForTimeout(BEAT * 2);
  await addSeason.click();
  await expect(panel.locator('#hk-task-form-season-2')).toBeVisible();
  await panel.locator('#hk-task-form-season-2').scrollIntoViewIfNeeded();
  await page.mouse.move(0, 0);
  await page.waitForTimeout(BEAT * 3);
  // Put the form back the way the next beat expects it.
  await seasonSwitch.click();
  await expect(panel.locator('#hk-task-form-season-1')).toHaveCount(0);
  await page.waitForTimeout(BEAT);

  // 3a. Switch the same form to a **sensor** task and build the shape a real service
  //     interval has: a meter target plus a time backstop. Typing the target, then
  //     the "Or every" months, makes the live hint *and* the rule summary above the
  //     submit button rewrite themselves — watching "Every 300 of use" become
  //     "Every 300 of use, or every 6 months" as you type is the whole argument for
  //     that strip, and a still screenshot can't show it. Give each field a beat.
  await recurrence.click();
  await page.getByRole('menuitem', { name: /based on a sensor/i }).first().click();
  await expect(panel.locator('#hk-task-form ha-selector-entity').first()).toBeVisible();
  await page.waitForTimeout(BEAT);
  const numberAt = (nth: number) =>
    panel.locator('#hk-task-form ha-selector-number').nth(nth).locator('input');
  await numberAt(0).fill('300'); // Target (units of use)
  await expect(panel.locator('#hk-sensor-hint')).toBeVisible();
  await page.waitForTimeout(BEAT * 2);
  // Type a **starting reading** and watch the hint rewrite itself from a forward
  // guess ("reads 780 now, due at 1080") into a statement about where this machine
  // actually is ("counting from 700, 80 of 300 already used, due at 1000"). That
  // rewrite is the argument for the field, and only motion shows it.
  await numberAt(1).fill('700'); // Starting reading
  await expect(panel.locator('#hk-sensor-hint')).toContainText('The count starts from 700');
  await page.waitForTimeout(BEAT * 3);
  // Flip "Also come due on a schedule" — the three backstop fields appear, already
  // seeded, and the summary gains its second half. That reveal is the beat.
  await panel.locator('#hk-task-form ha-selector-boolean ha-switch').first().click();
  await expect(panel.locator('#hk-task-form ha-selector-number')).toHaveCount(3);
  await page.waitForTimeout(BEAT);
  await numberAt(2).fill('6'); // Or every … (the time backstop)
  await expect(panel.locator('#hk-form-summary-value')).toHaveText(
    'Every 300 of use, or every 6 months',
  );
  await page.mouse.move(0, 0);
  await page.waitForTimeout(BEAT * 3); // linger on the summary + "whichever comes first"

  // 3a2. **State** mode — the binary-sensor case, and the one that only reads as a
  //      motion: bind a binary_sensor and the value control *changes shape*, from a
  //      free-text box into an On/Off picker, because a binary sensor has only those
  //      two states. A still can show the end state but not the swap, so pick the
  //      entity first, beat, then switch the mode and let the form re-render.
  await panel
    .locator('#hk-task-form ha-selector-entity')
    .first()
    .locator('ha-picker-field')
    .click();
  await page.locator('input[placeholder="Search"]:visible').first().fill('hk_demo_water_tank');
  await page
    .locator('ha-combo-box-item:visible')
    .filter({ hasText: /HK demo water tank low/ })
    .first()
    .click();
  await page.waitForTimeout(BEAT * 2);
  // Scroll the mode control into view before opening it. The drawer scrolls its own
  // content, so the select can sit below the fold by this point, and the menu then
  // opens against an edge rather than under the control — the click lands on the
  // surface instead of the item and the mode never changes. It grew a fifth option
  // (Template), which is what made an already-tight menu tip over.
  const modeSelect = panel.locator('#hk-task-form ha-select').nth(1);
  await modeSelect.scrollIntoViewIfNeeded();
  await page.waitForTimeout(BEAT);
  // The summary rewrites itself again, now describing a transition rather than a
  // meter — the same strip, tracking a completely different kind of rule. It is also
  // the proof the pick took, so `pickUntil` picks again until it reads so.
  await pickUntil(
    page,
    modeSelect,
    /^State$/,
    panel.locator('#hk-form-summary-value'),
    'When it changes to on',
  );
  await page.mouse.move(0, 0);
  await page.waitForTimeout(BEAT * 3);

  // Reset by re-opening the panel fresh — closing the create form does a full
  // route change back to /home-keeper that can race a click (the screenshots
  // harness resets the create form the same way).
  await openPanel(page);
  await expect(panel.locator('#add-btn')).toBeVisible();
  await page.waitForTimeout(BEAT);

  // 3b. A usage task in flight: the seeded nozzle task meters printer hours against
  //     a 300 h target with a 6-month backstop, so its detail page shows the progress
  //     bar filling and the "180 h to go" line. It's dormant, so it lives in the
  //     collapsed Monitored group.
  const monitoredGroup = panel.locator(
    'details.hk-group[data-group-key="status:monitored"]',
  );
  if (!(await monitoredGroup.evaluate((el: HTMLDetailsElement) => el.open))) {
    await monitoredGroup.locator('summary').click();
    await page.waitForTimeout(BEAT);
  }
  await panel.locator(`.detail-open[data-detail-id="${TASK.nozzleUsage}"]`).click();
  await expect(panel.locator('.hk-meter').first()).toBeVisible();
  await page.waitForTimeout(BEAT * 3);
  await panel.locator('#back-btn').click();
  await expect(panel.locator('#add-btn')).toBeVisible();
  await page.waitForTimeout(BEAT);

  // 3c. Task steps (#658). A task with a checklist: 2 checks move the count, and Done
  //     asks because a step is open. Cancel, so nothing is logged.
  const prepId = await createTask({
    name: 'Winter prep',
    interval: 12,
    unit: 'months',
    steps: ['Close the outdoor tap', 'Drain the hose', 'Cover the pump'].map((text) => ({ text })),
  });
  try {
    await panel.locator('.detail-open').filter({ hasText: 'Winter prep' }).click();
    await openTaskTab(panel, 'steps');
    await panel.locator('.hk-step').nth(0).click();
    await panel.locator('.hk-step').nth(1).click();
    await expect(panel.locator('.hk-steps-count')).toHaveText('Steps completed: 2 of 3');
    await page.waitForTimeout(BEAT);
    // Make a group: its first step sums up the 2 indented steps, and 1 of them is open.
    await panel.locator('#hk-steps-edit').click();
    await panel.locator('.hk-step-indent').nth(1).click();
    await panel.locator('.hk-step-indent').nth(2).click();
    await expect(panel.locator('.hk-step-indented')).toHaveCount(2);
    await page.waitForTimeout(BEAT);
    await panel.locator('.hk-steps-save').click();
    await expect(panel.locator('.hk-steps-count')).toHaveText('Steps completed: 1 of 2');
    await expect(panel.locator('.hk-step input').first()).toBeChecked({ indeterminate: true });
    await page.waitForTimeout(BEAT);
    await panel.locator('.hk-detail-actions .d-done').click();
    await expect(page.locator('.hk-confirm-scrim #hk-confirm-title')).toBeVisible();
    await page.waitForTimeout(BEAT);
    await page.keyboard.press('Escape');
    await panel.locator('#back-btn').click();
    await expect(panel.locator('#add-btn')).toBeVisible();
  } finally {
    await deleteTask(prepId);
  }

  // 4. Appliances — the asset list, then an appliance's detail page (parts,
  //    metadata, related tasks and maintenance history).
  await gotoTab(panel, 'appliances');
  await expect(panel.locator('.hk-name').first()).toBeVisible();
  await page.waitForTimeout(BEAT);

  // 4-tree. Tree view — toggle from the flat list to the tree so the
  //         parent/child nesting is visible, then switch back.
  await panel.locator('.hk-seg[data-seg="assetView"] .hk-seg-btn[data-seg-val="tree"]').click();
  await expect(panel.locator('.hk-tree-child').first()).toBeVisible();
  await page.waitForTimeout(BEAT);
  await panel.locator('.hk-seg[data-seg="assetView"] .hk-seg-btn[data-seg-val="flat"]').click();
  await expect(panel.locator('.hk-name').first()).toBeVisible();
  await page.waitForTimeout(BEAT);

  // 4-parts. Parts view (#547) — the Appliances | Parts switch lists every part of every
  //          appliance in 1 place. The Low stock chip keeps the 2 low parts, and the
  //          switch goes back to the list.
  await panel.locator('.hk-mode .hk-seg-btn[data-seg-val="parts"]').click();
  await expect(panel.locator('.hk-parts-view')).toBeVisible();
  await expect(panel.locator('.hk-pt-row.low').first()).toBeVisible();
  await page.waitForTimeout(BEAT * 2);
  await panel.locator('.hk-pt-filters [data-seg-val="low"]').click();
  await expect(panel.locator('.hk-pt-row')).toHaveCount(2);
  await page.waitForTimeout(BEAT * 2);
  await panel.locator('.hk-pt-filters [data-seg-val="all"]').click();
  await panel.locator('.hk-mode .hk-seg-btn[data-seg-val="appliances"]').click();
  await expect(panel.locator('.hk-name').first()).toBeVisible();
  await page.waitForTimeout(BEAT);

  const applianceRow = panel.locator(`.detail-open[data-detail-id="${ASSET.waterHeater}"]`);
  await expect(applianceRow).toBeVisible();
  await applianceRow.click();
  // The list it came from stays beside it, with this appliance marked in it.
  await expect(panel.locator('ha-card.hk-card.hk-selected')).toBeVisible();
  await expect(panel.locator('.hk-part-row').first()).toBeVisible();
  await page.waitForTimeout(BEAT * 2);

  // 4-tabs. The appliance's sections are sub-tabs, each with a URL of its own, so
  //         Back leaves a sub-tab and one can be linked to directly. Walk them.
  for (const tab of ['tasks', 'documents', 'related'] as const) {
    await panel.locator(`.hk-subtab[data-tab="${tab}"]`).click();
    await expect(panel.locator(`.hk-subtab[data-tab="${tab}"].active`)).toBeVisible();
    await page.waitForTimeout(BEAT);
  }
  await panel.locator('.hk-subtab[data-tab="history"]').click();
  await expect(panel.locator('.hk-hist-group').first()).toBeVisible();
  await page.waitForTimeout(BEAT * 2);

  // 4b. An appliance an integration manages. Battery Notes owns the Batteries
  //     appliance and its part list, one part per battery type; the counts are the
  //     user's. A type nobody has counted offers "Start counting".
  await panel.locator(`.detail-open[data-detail-id="${ASSET.batteries}"]`).click();
  await expect(panel.locator('.hk-asset-head ha-assist-chip.hk-managed')).toBeVisible();
  await expect(panel.locator('.hk-part-row')).toHaveCount(3);
  await page.waitForTimeout(BEAT * 2);
  // Back to the water heater, which the rest of this section walks.
  await panel.locator(`.detail-open[data-detail-id="${ASSET.waterHeater}"]`).click();
  await expect(panel.locator('.hk-part-row').first()).toBeVisible();
  await page.waitForTimeout(BEAT);

  // 4a. Appliances carry Markdown notes of their own — the shut-off location, a
  //     spec table, the yearly drain — plus per-part notes down in Parts. They
  //     live under Details, with the identity fields.
  await panel.locator('.hk-subtab[data-tab="details"]').click();
  await expect(panel.locator('ha-markdown table').first()).toBeVisible();
  await panel.locator('ha-markdown table').first().scrollIntoViewIfNeeded();
  await page.waitForTimeout(BEAT * 2);

  // 4a2. Delete now confirms before doing anything, and is styled as a destructive
  //      action — cancel it to show it's a safe, reversible click.
  await panel.locator('.d-del').scrollIntoViewIfNeeded();
  await panel.locator('.d-del').click();
  await expect(page.locator('.hk-confirm-scrim ha-button[variant="danger"]')).toBeAttached();
  await page.waitForTimeout(BEAT * 2);
  await page.locator('.hk-confirm-scrim ha-button').filter({ hasText: 'Cancel' }).click();
  await expect(page.locator('.hk-confirm-scrim')).toHaveCount(0);
  await page.waitForTimeout(BEAT);

  // 4a-qr. QR label (#428): a code of this page's link, to print and stick on the
  //        appliance. Print labels on the list does the same for many at once.
  await panel.locator('.d-label').click();
  await expect(panel.locator('ha-dialog.hk-label-dialog .hk-label-qr svg')).toBeVisible();
  await page.waitForTimeout(BEAT * 2);
  // A label printer: a square custom roll, with the text below the code. The dialog
  // offers Rotate and the text position, and the preview follows.
  const labelDialog = panel.locator('ha-dialog.hk-label-dialog');
  await labelDialog.locator('[data-label-paper]').selectOption('roll_custom');
  await expect(labelDialog.locator('[data-label-rotate-field]')).toBeVisible();
  for (const sel of ['[data-label-custom-w]', '[data-label-custom-h]']) {
    await labelDialog.locator(sel).fill('24');
    await labelDialog.locator(sel).press('Tab');
  }
  await labelDialog.locator('[data-label-text-pos]').selectOption('below');
  await expect(labelDialog.locator('[data-label-preview]')).toHaveAttribute('data-fit', 'below');
  await labelDialog.locator('[data-label-preview]').scrollIntoViewIfNeeded();
  await page.waitForTimeout(BEAT * 2);
  await panel.locator('ha-dialog.hk-label-dialog [data-label-close]').click();
  await expect(panel.locator('ha-dialog.hk-label-dialog')).toHaveCount(0);
  await page.evaluate(() => localStorage.removeItem('home-keeper.labels'));
  await panel.locator('#labels-btn').click();
  const labelPicks = panel.locator('ha-dialog.hk-label-dialog [data-label-pick]');
  await labelPicks.nth(1).check();
  await labelPicks.nth(2).check();
  await page.waitForTimeout(BEAT * 2);
  await panel.locator('ha-dialog.hk-label-dialog [data-label-close]').click();
  await expect(panel.locator('ha-dialog.hk-label-dialog')).toHaveCount(0);

  // 4a3. Archive — an appliance that was replaced can be tucked out of the default
  //      list without losing its documents/parts/history, and brought back any time.
  await panel.locator('.d-archive').click();
  await expect(panel.locator('.d-restore')).toBeVisible();
  await expect(panel.locator('.hk-managed-prompt')).toContainText('Archived');
  await page.waitForTimeout(BEAT * 2);
  await panel.locator('#back-btn').click();
  await expect(panel.locator('.hk-seg[data-seg="assetFilter"]')).toBeVisible();
  await panel
    .locator('.hk-seg[data-seg="assetFilter"] button', { hasText: 'Archived' })
    .click();
  await expect(panel.locator('ha-assist-chip.hk-archived').first()).toBeVisible();
  await page.waitForTimeout(BEAT);
  await panel.locator(`.detail-open[data-detail-id="${ASSET.waterHeater}"]`).click();
  await expect(panel.locator('.d-restore')).toBeVisible();
  // Restore it so the rest of the tour finds it back on the active list. No beats
  // here: the archive beats above tell the story, and step 3c uses the time (#658).
  await panel.locator('.d-restore').click();
  await expect(panel.locator('.d-archive')).toBeVisible();
  await panel.locator('#back-btn').click();
  await panel
    .locator('.hk-seg[data-seg="assetFilter"] button', { hasText: 'Active' })
    .click();
  await panel.locator(`.detail-open[data-detail-id="${ASSET.waterHeater}"]`).click();
  await expect(panel.locator('.d-archive')).toBeVisible();
  await page.waitForTimeout(BEAT);

  // 4a4. Stock that is measured, not counted — the descaling solution keeps its
  //      stock in millilitres and uses 250 of them per completion, so its chips
  //      read in real units instead of a bare count of somethings.
  await panel.locator('.hk-subtab[data-tab="parts"]').click();
  const measuredRow = panel
    .locator('.hk-part-row')
    .filter({ hasText: 'Descaling solution' });
  await measuredRow.scrollIntoViewIfNeeded();
  await expect(measuredRow.getByRole('spinbutton', { name: 'In stock: 750 ml' })).toHaveValue('750');
  await page.waitForTimeout(BEAT * 2);

  // 4a5. The amount is a stepper: one tap of − is one completion's worth, through
  //      the same service path the device page uses. Then + puts it back.
  await measuredRow.locator('.hk-stock-dec').click();
  await expect(measuredRow.locator('.hk-stock-input')).toHaveValue('500', { timeout: 10_000 });
  await page.waitForTimeout(BEAT * 2);
  await measuredRow.locator('.hk-stock-inc').click();
  await expect(measuredRow.locator('.hk-stock-input')).toHaveValue('750', { timeout: 10_000 });
  await page.waitForTimeout(BEAT);

  // 4a6. Edit on a part row opens the drawer on that part alone, folded rows above
  //      and below it — then cancel, and open the editor the usual way for 4b.
  await measuredRow.locator('.hk-part-edit').click();
  await expect(panel.locator('#hk-asset-form details.hk-part[data-idx="2"]')).toHaveAttribute('open', '');
  await page.waitForTimeout(BEAT * 3);
  await panel.locator('#a-cancel').click();
  await expect(panel.locator('#hk-asset-form')).toHaveCount(0);
  await page.waitForTimeout(BEAT);

  // 4b. Auto-buy — open the editor, reveal the Parts section, and flip on
  //     "Auto-create buy task" for a stocked consumable so its Restock quantity
  //     appears: the low → buy → restocked loop, configured in a single toggle.
  await panel.locator('.d-edit').click();
  const assetForm = panel.locator('#hk-asset-form');
  await expect(assetForm).toBeVisible();
  const partsSection = assetForm
    .locator('details')
    .filter({ hasText: 'Parts & wear items' });
  if ((await partsSection.count()) > 0) {
    const open = await partsSection.first().evaluate((d: HTMLDetailsElement) => d.open);
    if (!open) await partsSection.first().locator('summary').click();
  }
  // The measured part's own editor first: a Stock unit and a Used-per-completion
  // amount sit beside the ordinary Stock and Reorder at.
  // Parts are folded rows; opening one closes the others (issue #296).
  const measuredPart = partsSection.locator('.hk-part').nth(2);
  await openPart(measuredPart);
  await measuredPart.scrollIntoViewIfNeeded();
  await expect(measuredPart.getByText('Stock unit', { exact: false })).toBeVisible();
  await page.waitForTimeout(BEAT * 2);
  const buyPart = partsSection.locator('.hk-part').last();
  await openPart(buyPart);
  await buyPart.scrollIntoViewIfNeeded();
  await page.waitForTimeout(BEAT);
  await buyPart.locator('ha-switch').first().click();
  await expect(buyPart.getByText('Restock quantity', { exact: false })).toBeVisible();
  await page.waitForTimeout(BEAT * 2);

  // 4b2. What a wear item will create. The 2 parts above are consumables, which
  //      create nothing and so draw no box at all — the surface only exists on a wear
  //      item. The anode rod is the water heater's first part, and its box names the
  //      task the part will generate and when it comes due, before anything is saved.
  //      (A counted wear item's box names 2 tasks; that case is in the screenshots,
  //      because reaching it from here means leaving the editor 4c goes on to use.)
  const wearPart = partsSection.locator('.hk-part').first();
  await openPart(wearPart);
  await wearPart.scrollIntoViewIfNeeded();
  const wearPreview = wearPart.locator('.hk-part-preview');
  await expect(wearPreview.locator('.hk-form-summary-task')).toHaveText([
    'Replace Anode rod (Garage water heater)',
  ]);
  await wearPreview.scrollIntoViewIfNeeded();
  await page.waitForTimeout(BEAT * 3);

  // 4c. Uploading a manual — the documents editor. Picking a file over the 100 MB
  //     ceiling is refused instantly, with the reason right under the button that
  //     was pressed (rather than in a banner far below the fold), then a real
  //     upload runs with a progress bar, percentage and byte counter.
  const docAdd = assetForm.locator('.hk-doc-add');
  await docAdd.scrollIntoViewIfNeeded();
  await page.waitForTimeout(BEAT);
  await docAdd.locator('input[type="file"]').evaluate((picker: HTMLInputElement) => {
    const file = new File([new Uint8Array(8)], 'water-heater-manual.pdf', {
      type: 'application/pdf',
    });
    Object.defineProperty(file, 'size', { value: 101 * 1024 * 1024 });
    const dt = new DataTransfer();
    dt.items.add(file);
    Object.defineProperty(picker, 'files', { value: dt.files, configurable: true });
    picker.dispatchEvent(new Event('change'));
  });
  await expect(docAdd.locator('ha-alert[alert-type="error"]')).toBeVisible();
  await page.waitForTimeout(BEAT * 2);

  // Throttle the upload so the bar's motion is actually visible in the recording.
  const cdp = await page.context().newCDPSession(page);
  await cdp.send('Network.enable');
  await cdp.send('Network.emulateNetworkConditions', {
    offline: false,
    latency: 0,
    downloadThroughput: -1,
    uploadThroughput: 512 * 1024,
  });
  const chooser = page.waitForEvent('filechooser');
  await docAdd.locator('ha-button', { hasText: 'Upload file' }).click();
  await (await chooser).setFiles({
    name: 'water-heater-manual.pdf',
    mimeType: 'application/pdf',
    buffer: Buffer.concat([
      Buffer.from('%PDF-1.7\n'),
      Buffer.alloc(2 * 1024 * 1024, 0x30),
      Buffer.from('\n%%EOF\n'),
    ]),
  });
  await expect(assetForm.locator('.hk-upload-label')).toContainText('%', {
    timeout: 20_000,
  });
  await page.waitForTimeout(BEAT * 3);
  await cdp.send('Network.emulateNetworkConditions', {
    offline: false,
    latency: 0,
    downloadThroughput: -1,
    uploadThroughput: -1,
  });
  await expect(assetForm.locator('#hk-upload')).toHaveCount(0, { timeout: 30_000 });
  await page.waitForTimeout(BEAT);

  // Discard the unsaved toggle and return to the appliances list — a stable
  // top-level surface — for the next scene (``_closeAssetForm`` only re-renders,
  // so re-selecting the tab is the reliable way back to the list).
  await panel.locator('#a-cancel').click();
  await page.waitForTimeout(BEAT);
  await gotoTab(panel, 'appliances');
  await expect(panel.locator('#add-btn')).toBeVisible();
  await page.waitForTimeout(BEAT);

  // 5. Settings → Due time — when a task that repeats after each completion is due:
  //    at the time it was done, or at 1 set time on its date (#438). Shown, not
  //    changed: a save reloads the entry and moves the stored dates.
  await gotoTab(panel, 'settings');
  //    Settings → General holds the switch for the task entities on device pages
  //    (#496). Shown, not changed: the other beats show the device page entities.
  await expect(panel.locator('#hk-settings-general')).toContainText(
    'Enable task entities on device pages',
  );
  await page.waitForTimeout(BEAT * 2);
  await expect(panel.locator('#hk-settings-duetime ha-form')).toBeVisible();
  await panel.locator('#hk-settings-duetime').scrollIntoViewIfNeeded();
  await page.mouse.move(0, 0);
  await page.waitForTimeout(BEAT * 2);

  //    Settings → Shopping list — where auto-buy reminders get mirrored onto an
  //    existing to-do list, so "go buy more" reaches a voice assistant.
  await expect(panel.locator('#hk-settings-shopping ha-form')).toBeVisible();
  await page.waitForTimeout(BEAT);
  await panel.locator('#hk-settings-shopping').scrollIntoViewIfNeeded();
  await page.mouse.move(0, 0);
  await page.waitForTimeout(BEAT * 2);

  // 6. Settings → Companions — integrations that work with Home Keeper. The card
  //    sits below the General / Shopping / Problem-sensor cards, so scroll it into
  //    view so the recording actually lands on it.
  await expect(panel.locator('#hk-companions')).toBeVisible();
  await page.waitForTimeout(BEAT);
  await panel.locator('#hk-companions').scrollIntoViewIfNeeded();
  await expect(panel.locator('.hk-comp-configure').first()).toBeVisible();
  await page.mouse.move(0, 0);
  await page.waitForTimeout(BEAT * 2);

  // 6b. A companion panel tab. The demo companion owns a Library tab, which the
  //     seeded options hide. Its row has the Panel tab chip and a Show switch: turn it
  //     on, open the tab, let the tab move to a sub-page through the host, then come
  //     back and turn the switch off again, so the seed stays as it was.
  const tabRow = panel.locator('#hk-companions .hk-companion').filter({ hasText: 'Demo library' });
  await tabRow.scrollIntoViewIfNeeded();
  await page.mouse.move(0, 0);
  await page.waitForTimeout(BEAT);
  await tabRow.locator('.hk-comp-tab-switch ha-switch').first().click();
  const libraryTab = panel.locator('#tab-x-demo-tab');
  await expect(libraryTab).toBeVisible({ timeout: 30_000 });
  await page.waitForTimeout(BEAT);
  await libraryTab.click();
  const demoTab = panel.locator('home-keeper-demo-tab');
  await expect(demoTab.locator('#demo-path')).toHaveText('/', { timeout: 30_000 });
  await page.mouse.move(0, 0);
  await page.waitForTimeout(BEAT * 2);
  await demoTab.locator('#demo-go').click();
  await expect(demoTab.locator('#demo-path')).toHaveText('/sub');
  await page.waitForTimeout(BEAT);
  await gotoTab(panel, 'settings');
  await tabRow.scrollIntoViewIfNeeded();
  await tabRow.locator('.hk-comp-tab-switch ha-switch').first().click();
  await expect(libraryTab).toHaveCount(0, { timeout: 30_000 });
  await page.mouse.move(0, 0);
  await page.waitForTimeout(BEAT);

  // 6a. Declarative companions — the same card's last section: specs Home Keeper
  //     runs itself, one managed task per matching entity, no glue integration.
  //     "Add from preset" opens the bundled presets; picking Firmware update
  //     available seeds the form, and the preview under it counts the entities the
  //     companion would turn into tasks. Cancelled rather than saved, so the tour leaves
  //     the seeded data untouched.
  await panel.locator('.hk-companion-group-decl').scrollIntoViewIfNeeded();
  await page.mouse.move(0, 0);
  await page.waitForTimeout(BEAT);
  await panel.locator('.hk-decl-preset').click();
  const presetPicker = panel.locator('ha-dialog.hk-decl-picker');
  await expect(
    presetPicker.locator('.hk-decl-preset-list[data-group="general"] .hk-decl-preset-card'),
  ).toHaveCount(3);
  await page.waitForTimeout(BEAT * 2);
  // The integration presets: a search finds the ones for a brand or a part, each
  // card with the tasks it makes. Cleared again to pick a general preset.
  await presetPicker.locator('#hk-decl-preset-q').fill('filter');
  await expect(presetPicker.locator('.hk-decl-preset-list[data-group="other"]')).toBeVisible();
  await page.mouse.move(0, 0);
  await page.waitForTimeout(BEAT * 2);
  await presetPicker.locator('#hk-decl-preset-q').fill('');
  await presetPicker
    .locator('.hk-decl-preset-card', { hasText: 'Firmware update available' })
    .click();
  const declForm = panel.locator('ha-dialog.hk-decl-dialog');
  await expect(declForm.locator('.hk-decl-preview-header')).toBeVisible();
  // The box at the top says what the preset does, in plain words.
  await expect(declForm.locator('.hk-preset-summary-desc')).toBeVisible();
  await page.waitForTimeout(BEAT * 3);

  // 6b. The template trigger, in the dialog already open. The other four modes each
  //     ask one plain question — one string, one number — and none can do arithmetic
  //     on a timestamp. Switching the mode swaps the condition box for a Jinja one,
  //     and the preview then says what the template renders for each matched entity:
  //     a chip per row, because a template is the one condition a user cannot check
  //     by reading it. The selection is still the seeded firmware entity, so the
  //     count stays the 1 the tour has just shown.
  const declTrigger = declForm.locator('[data-decl-section="trigger"]');
  await declTrigger.scrollIntoViewIfNeeded();
  await page.waitForTimeout(BEAT);
  await declTrigger.locator('ha-select').first().click();
  await page.getByRole('menuitem', { name: 'Template' }).first().click();
  await page.mouse.move(0, 0);
  await page.waitForTimeout(BEAT * 2);
  const declTemplate = declForm.locator('[data-decl-section="trigger"] textarea').first();
  await declTemplate.fill("{{ state == 'on' }}");
  await declTemplate.blur();
  await expect(declForm.locator('.hk-decl-chip.due')).toHaveCount(1, { timeout: 20_000 });
  await declForm.locator('.hk-decl-preview').scrollIntoViewIfNeeded();
  await page.mouse.move(0, 0);
  await page.waitForTimeout(BEAT * 3);
  // Back at the top, the preset box now says the trigger is not the preset's, and
  // offers Reset to preset.
  await declForm.locator('.hk-preset-summary').scrollIntoViewIfNeeded();
  await expect(declForm.locator('.hk-preset-summary-chip')).toHaveText('Changed: Trigger');
  await page.waitForTimeout(BEAT * 2);

  // More filters opens the other filters and the Exclusions block (#373), and
  // Exclude on a preview row leaves that entity out of the companion.
  await declForm.locator('.hk-decl-more').click();
  await declForm.locator('[data-decl-section="exclusions"]').scrollIntoViewIfNeeded();
  await page.waitForTimeout(BEAT * 2);
  await declForm.locator('.hk-decl-preview').scrollIntoViewIfNeeded();
  await declForm.locator('.hk-decl-exclude').first().click();
  await expect(declForm.locator('.hk-decl-excluded-head')).toBeVisible();
  await page.mouse.move(0, 0);
  await page.waitForTimeout(BEAT * 2);
  // Entity keys, in the same More filters block: match the key the integration gives
  // each entity, and give that key its own task name for `{{ task_name }}`.
  const declKeys = declForm.locator('.hk-decl-keys');
  await declKeys.scrollIntoViewIfNeeded();
  await declKeys.locator('.hk-decl-key-add').click();
  await declKeys.locator('.hk-decl-key').first().fill('filter_time_left');
  await declKeys.locator('.hk-decl-key-name').first().fill('Replace filter');
  await page.mouse.move(0, 0);
  await page.waitForTimeout(BEAT * 2);
  // Task labels at the foot of the Task template section: every task the companion
  // makes gets them, so a Profile can select that companion's tasks (#378).
  const declTemplateSection = declForm.locator('[data-decl-section="template"]');
  await declTemplateSection.scrollIntoViewIfNeeded();
  await expect(declTemplateSection).toContainText('Task labels');
  await page.waitForTimeout(BEAT * 2);
  await declForm.locator('.hk-decl-cancel').click();
  await expect(panel.locator('ha-dialog[open]')).toHaveCount(0);
  await page.waitForTimeout(BEAT);

  // 6c. Settings → Profiles — a saved filter, and inside it the to-do list the
  //     household already checks. A sync *is* a profile: the same filter that
  //     chooses the chores also says where they go, so the tour opens the profile
  //     and then its **Sync to a to-do list** group.
  //
  //     The profile is seeded over the public service rather than added on camera:
  //     saving options reloads the config entry, which unregisters and re-registers
  //     the sidebar panel, and Home Assistant's frontend answers that by bouncing
  //     to the default dashboard. Seeding first keeps the tour on the panel; the
  //     *scene* is the row opening to show what the sync holds.
  await page.evaluate(async () => {
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const hass = (document.querySelector('home-assistant') as any)?.hass;
    if (!hass) return;
    await hass.callService('home_keeper', 'set_options', {
      profiles: [
        {
          id: 'walkthrough_family_chores',
          // Named for the people, not the list: the row's own chip names the list
          // ("Family chores"), so reusing that here would read as one thing twice.
          name: 'Household chores',
          filter: { status: 'overdue', labels: [], areas: [], devices: [] },
          sync: {
            entity_id: 'todo.family_chores',
            two_way: true,
            vanish_as_completed: true,
          },
        },
      ],
      // Seeded alongside the profile so step 7 has a notification to open. It
      // carries a channel and a raised urgency, because an empty box beside a
      // default choice shows the controls without showing what they are for. Two of
      // them, with different icons, because 1 chip cannot show a list reading as a
      // legend — which is the whole point of the icon.
      notifications: [
        {
          id: 'walkthrough_chores_notify',
          name: 'Walk my chores',
          profile_id: 'walkthrough_family_chores',
          targets: [],
          actions: ['complete', 'snooze', 'open'],
          style: 'walk',
          channel: 'Chores',
          urgency: 'high',
          icon: 'mdi:broom',
          color: '#43a047',
          snooze_hours: 24,
          auto: { overdue: true, due_soon: false },
        },
        {
          id: 'walkthrough_meds_notify',
          name: 'Medication',
          profile_id: 'walkthrough_family_chores',
          targets: [],
          actions: ['complete', 'open'],
          style: 'digest',
          channel: 'Medication',
          urgency: 'critical',
          icon: 'mdi:pill',
          color: '#e53935',
          snooze_hours: 24,
          auto: { overdue: false, due_soon: false },
        },
      ],
    });
  });
  await openPanel(page);
  await gotoTab(panel, 'settings');
  const profilesCard = panel.locator('#hk-profiles');
  await expect(profilesCard).toBeVisible();
  await profilesCard.scrollIntoViewIfNeeded();
  await page.mouse.move(0, 0);
  await page.waitForTimeout(BEAT * 2);
  // Rows start collapsed, so opening one is the beat: the filter that chooses the
  // chores, and below it the Sync group — already open, because a list is set —
  // naming the list and the two switches that cover the awkward providers.
  //
  //     Opening is guarded rather than a bare click: Home Assistant replaces the
  //     custom-panel element a few seconds after a page settles, and a fresh panel
  //     starts with every row folded, so an unguarded tour can record the group
  //     quietly closing itself.
  //
  // The built-in "All tasks" is the first row. It opens to say what it selects and
  // which list it has.
  const builtInProfile = profilesCard.locator('.hk-item-card').first();
  await expect(builtInProfile.locator('.hk-item-name')).toHaveText('All tasks');
  await builtInProfile.locator('> .hk-item-header').click();
  await page.waitForTimeout(BEAT * 2);
  const syncedProfile = profilesCard
    .locator('.hk-item-card')
    .filter({ hasText: 'Household chores' })
    .first();
  const openSyncedProfile = async (): Promise<void> => {
    const header = syncedProfile.locator('> .hk-item-header');
    if ((await header.getAttribute('aria-expanded')) !== 'true') await header.click();
    await expect(syncedProfile.locator('.hk-sync-group .hk-item-body ha-form')).toBeVisible();
  };
  await openSyncedProfile();
  await syncedProfile.scrollIntoViewIfNeeded();
  await page.waitForTimeout(BEAT * 2);
  // Then glide down to the group itself. The filter form above it is long enough
  // that framing the *row* leaves the sync below the fold, which is how an earlier
  // cut of this tour managed to visit the feature without ever showing it.
  await openSyncedProfile();
  await syncedProfile.locator('.hk-sync-group').scrollIntoViewIfNeeded();
  await page.waitForTimeout(BEAT * 3);

  // 7. Settings sections are addresses now. Walking the rail moves the URL and
  //    marks the section it lands on — the same route the phone tour opens as a
  //    page of its own.
  await openPanel(page);
  await gotoTab(panel, 'settings');
  await expect(panel.locator('.hk-settings-rail')).toBeVisible();
  await page.waitForTimeout(BEAT);
  for (const section of ['profiles', 'notifications', 'companions']) {
    await panel.locator(`.hk-rail-link[data-section="${section}"]`).click();
    await page.waitForTimeout(BEAT * 2);
  }

  // 7a. Import and export — the last stop on the rail. The export lists Home Keeper,
  //     each companion that joins the export (the stub Pawsistant), the files and
  //     the settings, and the Settings row adds them to a bundle. Then a document
  //     goes into the box and Preview answers before anything is written: what it
  //     would add, how much history rides along, and anything wrong with the file.
  await panel.locator('.hk-rail-link[data-section="transfer"]').click();
  await expect(panel.locator('#hk-transfer')).toBeVisible();
  await panel.locator('#hk-transfer').scrollIntoViewIfNeeded();
  await page.mouse.move(0, 0);
  await expect(panel.locator('input[data-transfer-source="pawsistant"]')).toBeChecked();
  await page.waitForTimeout(BEAT);
  await panel.locator('input[data-transfer-source="settings"]').check();
  await page.waitForTimeout(BEAT);
  await panel.locator('#transfer-text').evaluate((el: HTMLElement, value: string) => {
    (el as HTMLTextAreaElement & { value: string }).value = value;
    el.dispatchEvent(new Event('input', { bubbles: true }));
  }, `home_keeper:\n  format: 1\ntasks:\n  - external_id: dishwasher-filter\n    name: Clean the dishwasher filter\n    interval: 1\n    unit: months\n    history:\n      - completed_at: 2026-05-02\n`);
  await page.waitForTimeout(BEAT * 2);
  await panel.locator('#transfer-preview').click();
  await expect(panel.locator('.hk-transfer-counts')).toBeVisible();
  await page.waitForTimeout(BEAT * 3);

  // 7b. Notifications, opened rather than passed. How a notification lands on the
  //     phone is set here — the channel it arrives on and how loudly — and Test
  //     sends it now, so the answer comes back on the phone instead of at the next
  //     due date. Guarded the same way as the profile row above: Home Assistant can
  //     replace the panel element under the tour, and a fresh one folds every row.
  await panel.locator('.hk-rail-link[data-section="notifications"]').click();
  const notifyCard = panel.locator('#hk-notifications');
  await expect(notifyCard).toBeVisible();
  const notifyRow = notifyCard.locator('.hk-item-card').first();
  const openNotifyRow = async (): Promise<void> => {
    const header = notifyRow.locator('> .hk-item-header');
    if ((await header.getAttribute('aria-expanded')) !== 'true') await header.click();
    // Three forms live in this body now — identity, delivery, and the triggers
    // group that `notifyTriggerGroup` indents below them — so the bare descendant
    // locator is ambiguous. This is a readiness gate ("the row opened and is
    // rendering"), so the first one is the right one to wait on.
    await expect(notifyRow.locator('> .hk-item-body ha-form').first()).toBeVisible();
  };
  await openNotifyRow();
  await page.waitForTimeout(BEAT * 2);
  // The two delivery fields are below the fold of a long form, so frame them the way
  // the sync group is framed rather than trusting the row's own top.
  await openNotifyRow();
  await notifyRow.locator('.hk-item-actions').scrollIntoViewIfNeeded();
  await page.waitForTimeout(BEAT * 2);

  // 7c. Fold the row again. Each reminder keeps its own icon and color on the header,
  //     so the closed list says what each one is about without opening anything — the
  //     one view an expanded editor cannot show, because only 1 row fits.
  await notifyCard.locator('.hk-item-card > .hk-item-header').first().click();
  // The row folded, so assert on the body itself rather than on a form inside it —
  // there are three, and picking one of them to call hidden says less than this does.
  await expect(notifyRow.locator('> .hk-item-body')).toBeHidden();
  await notifyCard.scrollIntoViewIfNeeded();
  await page.waitForTimeout(BEAT * 2);

  // 7d. Home Keeper triggers (#415). Home Assistant's own Add trigger dialog lists
  //     the Home Keeper triggers by name. Hold on the search for "overdue", then on
  //     the triggers of the water heater device under By target.
  let addTrigger = await openAddTrigger(page);
  await searchTriggers(addTrigger, 'overdue');
  await page.waitForTimeout(BEAT * 2);
  addTrigger = await openAddTrigger(page);
  await showDeviceTriggers(addTrigger, 'Garage water heater');
  await page.waitForTimeout(BEAT * 2);
  await page.keyboard.press('Escape');

  // 8. The usage surfaces — the native to-do list and calendar, and beside them the
  //    family's own list, now carrying the synced chores with their due dates.
  await openDashboard(page);
  await page.waitForTimeout(BEAT * 2);

  // 8a. Snooze, skip and due today reach the dashboard too, and here they are
  //     simply on the row: a caret beside a same-sized icon button had nothing to
  //     lean on. Open the snooze dialog so the tour shows the preset resolving to a
  //     real date, then Escape out so the closing shot frames the cards.
  //     Due today is on the rows of the tasks due in the future, so the card shows
  //     the verb the detail menu withholds on an overdue task.
  //     A task of the tour's own supplies the future due date. A seeded task would not
  //     do: its due date is fixed in the committed fixture, so it turns overdue on the
  //     day that date passes, and an overdue task has no Due today.
  const hkCard = page.locator('home-keeper-card').first();
  const futureId = await createTask({
    name: 'Walkthrough due-today probe',
    recurrence_type: 'one-off',
    due: daysFromNow(400),
  });
  try {
    await expect(hkCard.locator('.hk-defer-snooze').first()).toBeVisible({ timeout: 40_000 });
    await expect(hkCard.locator('.hk-defer-due-today').first()).toBeVisible();
  } finally {
    await deleteTask(futureId);
  }
  await page.waitForTimeout(BEAT);
  // The medicine task is on a fixed schedule, so its dialog also lists the later
  // dates (#390): pick one, to show one date moving alone.
  await hkCard.locator(`.hk-defer-snooze[data-id="${TASK.medicine}"]`).click();
  await expect(page.locator('ha-dialog[open] .hk-snooze-hint').first()).toBeVisible();
  await page.waitForTimeout(BEAT);
  const snoozeDialog = page.locator('ha-dialog[open]').first();
  await expect(snoozeDialog.locator('.hk-later-row').nth(1)).toBeVisible({ timeout: 15_000 });
  await snoozeDialog.locator('.hk-later-row').nth(1).click();
  await expect(snoozeDialog.locator('.hk-move-hint')).toBeVisible();
  await page.waitForTimeout(BEAT);
  await page.keyboard.press('Escape');
  await expect(page.locator('ha-dialog[open] .hk-snooze-hint')).toHaveCount(0);
  await page.waitForTimeout(BEAT);

  // 8a2. A tap on the task name opens its page in the panel, and Back returns (#702).
  await hkCard.locator(`.hk-name-link[data-id="${TASK.fridgeFilter}"]`).click();
  const cardBack = page.locator('home-keeper-panel #back-btn');
  await expect(cardBack).toBeVisible();
  await page.waitForTimeout(BEAT * 2);
  await cardBack.click();
  await expect(hkCard.locator('.hk-row').first()).toBeVisible();
  await page.waitForTimeout(BEAT);

  // 8b. The note chip (#340). A long note used to make a row too tall for a dashboard,
  //     so the note now sits behind a tinted chip that reads like the document links
  //     beside it. Hold on the open dialog long enough to read the note, then Escape
  //     out, so the closing shot still frames the cards.
  //     The fridge-filter task by id, not `.first()`: its note is the long Markdown one
  //     this feature exists for. The water-filter row sorts first and carries a 1-line
  //     note, which shows the dialog but argues nothing for it.
  const noteChip = hkCard.locator(`.hk-note-chip[data-id="${TASK.fridgeFilter}"]`);
  await expect(noteChip).toBeVisible();
  await page.waitForTimeout(BEAT);
  await noteChip.click();
  await expect(page.locator('ha-dialog[open] .hk-note-body').first()).toBeVisible();
  await page.waitForTimeout(BEAT * 3);
  await page.keyboard.press('Escape');
  await expect(page.locator('ha-dialog[open] .hk-note-body')).toHaveCount(0);
  await page.waitForTimeout(BEAT);

  // 8c. Card size limits. A card that has a lot of tasks stops at a height and shows the
  //     first rows. Show more adds the next rows in place and moves focus to the first one.
  //     The card gets its old config back after, so the closing shot frames the same cards.
  const cardConfig = await hkCard.evaluate((el: any) => ({ ...el._config }));
  await hkCard.evaluate((el: any, c) => el.setConfig({ ...c, max_items: 3 }), cardConfig);
  const showMore = hkCard.locator('button.hk-more-btn');
  await expect(showMore).toBeVisible();
  await showMore.scrollIntoViewIfNeeded();
  await page.waitForTimeout(BEAT * 2);
  await showMore.click();
  await expect(hkCard.locator('.hk-row').nth(3)).toBeFocused();
  await page.waitForTimeout(BEAT * 3);
  await hkCard.evaluate((el: any, c) => el.setConfig(c), cardConfig);
  await expect(hkCard.locator('button.hk-more-btn')).toHaveCount(0);
  await page.waitForTimeout(BEAT);

  const familyCard = page
    .locator('hui-todo-list-card, todo-list-card')
    .filter({ hasText: 'Family chores' })
    .first();
  await expect(
    familyCard.locator('ha-list-item-option, ha-check-list-item, ha-md-list-item').first(),
  ).toBeVisible({ timeout: 40_000 });
  await expect(familyCard).toContainText('Family chores');
  // Framed on purpose rather than left to the masonry layout: the column order
  // reflows with the cards' heights, and the synced chores change those, so which
  // cards the closing shot happens to hold is otherwise luck. `scroll-margin-top`
  // does the framing, because a plain scroll-to-top tucks the card's own "Family
  // chores" heading under Home Assistant's sticky bar — and that heading is what
  // tells the viewer this is the household's list, not ours.
  await familyCard.evaluate((el) => {
    (el as HTMLElement).style.scrollMarginTop = '96px';
    el.scrollIntoView({ block: 'start', behavior: 'smooth' });
  });
  await page.waitForTimeout(BEAT * 4);
}

/**
 * The phone tour: deliberately different beats, not the desktop script at 390px.
 *
 * Every step here is something the wide tour structurally cannot show — the bottom
 * tab bar, the floating Add, the drawer arriving as a modal sheet, and Settings as
 * an index you drill into. Shorter than the desktop tour on purpose: it is a second
 * gif in the same PR comment, not a second full walkthrough.
 */
async function phoneTour(page: Page, panel: Locator): Promise<void> {
  // 0. Point the buy-reminder mirror at the household shopping list, so step 6 can show
  //    the line style and its preview. Set before the tour proper, and the panel is
  //    opened again so it reads the new options.
  await openPanel(page);
  await page.evaluate(async () => {
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const hass = (document.querySelector('home-assistant') as any)?.hass;
    await hass?.callService('home_keeper', 'set_options', {
      shopping_list_entity: 'todo.shopping_list',
    });
  });

  // 1. Land on the task list. The tabs are along the bottom of the screen and Add
  //    floats above them.
  await openPanel(page);
  await expect(panel.locator('#hk-list')).toBeVisible();
  await expect(panel.locator('.hk-bottombar')).toBeVisible();
  await page.waitForTimeout(BEAT * 2);

  // 2. The list bar (#488). The filter controls are folded behind Filters. Overdue
  //    turns into a chip with a count on the button, the bar stays at the top as the
  //    list scrolls, and the spend button opens the totals in a sheet.
  await panel.locator('#hk-filters-btn').click();
  const overdue = panel.locator('.hk-seg[data-seg="filter"] .hk-seg-btn[data-seg-val="overdue"]');
  await expect(overdue).toBeVisible();
  await page.waitForTimeout(BEAT);
  await overdue.click();
  await panel.locator('#hk-filters-btn').click();
  await expect(panel.locator('.hk-filter-chip')).toHaveCount(1);
  await page.waitForTimeout(BEAT * 2);
  await pinListBar(page, panel);
  await page.waitForTimeout(BEAT * 2);
  await panel.locator('#hk-spend-btn').click();
  await expect(panel.locator('.hk-spend-sheet')).toBeVisible();
  await page.waitForTimeout(BEAT * 2);
  await page.keyboard.press('Escape');
  await expect(panel.locator('.hk-spend-sheet')).toHaveCount(0);
  await panel.locator('[data-clear-filter="scope"]').click();
  await expect(panel.locator('.hk-filter-chip')).toHaveCount(0);
  await page.waitForTimeout(BEAT);
  await openListFilters(panel);

  // 2b. The board on a phone, from the Layout menu. A column takes most of the
  //     width and the next one is a swipe away — the desktop board's columns do not
  //     fit side by side here, so this is the one beat the wide tour cannot carry.
  const phoneLayout = panel.locator('select[data-seg-select="layout"]');
  await phoneLayout.selectOption('board');
  await expect(panel.locator('.hk-board-col .hk-bcard').first()).toBeVisible();
  await page.waitForTimeout(BEAT * 2);
  await phoneLayout.selectOption('rows');
  await expect(panel.locator('#hk-list ha-card.hk-card').first()).toBeVisible();
  await page.waitForTimeout(BEAT);

  // 3. Add opens the drawer as a sheet rising from the bottom, over a list that goes
  //    inert beneath it. Escape closes it and hands focus back to the button.
  // Home Assistant can replace the panel element under the tour, and a click that
  // lands on the outgoing one opens nothing. Same guard as the Settings rows above:
  // look at the result and press again rather than trusting a single click.
  const openAddSheet = async (): Promise<void> => {
    const form = panel.locator('#hk-task-form');
    for (let attempt = 0; attempt < 3 && (await form.count()) === 0; attempt += 1) {
      await panel.locator('#add-btn').click();
      await form.waitFor({ state: 'visible', timeout: 5000 }).catch(() => {});
    }
    await expect(form).toBeVisible();
  };
  await openAddSheet();
  await page.waitForTimeout(BEAT * 3);
  await page.keyboard.press('Escape');
  await expect(panel.locator('#hk-task-form')).toHaveCount(0);
  await page.waitForTimeout(BEAT);

  // 4. A task detail is a page of its own — Schedule, Notes and History as tabs,
  //    so the history is one tap rather than a screen of scrolling — and Back
  //    returns to the list.
  //    A task of the tour's own is the walked task here, due in the future, which is
  //    the state that offers all 3 defer verbs: step 2a1 showed the menu on an
  //    overdue task, where due today is withheld, so this beat is where the third
  //    entry appears. A seeded task would not do: its due date is fixed in the
  //    committed fixture, so it turns overdue on the day that date passes. Due today
  //    has no dialog of its own — it moves the date on the tap — so the open menu is
  //    the only place the tour can show it.
  const phoneFutureId = await createTask({
    name: 'Walkthrough future task',
    recurrence_type: 'one-off',
    due: daysFromNow(400),
  });
  // By its name, not by `data-detail-id`: the fixture scan reads that attribute as a
  //   seeded record, and this task is made for the tour.
  await panel.locator('.detail-open', { hasText: 'Walkthrough future task' }).click();
  await expect(panel.locator('#back-btn')).toBeVisible();
  await page.waitForTimeout(BEAT * 2);
  const phoneFutureActions = panel.locator('.hk-detail-actions');
  await expect(phoneFutureActions.locator('.hk-split-caret')).toBeVisible();
  await phoneFutureActions.locator('.hk-split-caret').click();
  await expect(
    phoneFutureActions.locator('.hk-defer-menu .hk-defer-due-today'),
  ).toBeVisible();
  await page.waitForTimeout(BEAT * 3);
  await page.keyboard.press('Escape');
  await expect(
    phoneFutureActions.locator('.hk-defer-menu .hk-defer-due-today'),
  ).toBeHidden();
  await page.waitForTimeout(BEAT);
  await openTaskTab(panel, 'history');
  await page.waitForTimeout(BEAT * 2);
  await panel.locator('#back-btn').click();
  await expect(panel.locator('#hk-list')).toBeVisible();
  await deleteTask(phoneFutureId);
  await page.waitForTimeout(BEAT);

  // 5. Appliances. There is no room for the 268px list beside a detail, so the list
  //    steps aside and the sub-tabs scroll to reach History.
  await gotoTab(panel, 'appliances');
  await expect(panel.locator('#hk-list')).toBeVisible();
  await page.waitForTimeout(BEAT * 2);
  // 5-parts. Parts view (#547): a card for each part, the Low stock chip, and back.
  await panel.locator('.hk-mode .hk-seg-btn[data-seg-val="parts"]').click();
  await expect(panel.locator('.hk-parts-view')).toBeVisible();
  await page.waitForTimeout(BEAT * 2);
  await panel.locator('.hk-pt-filters [data-seg-val="low"]').click();
  await expect(panel.locator('.hk-pt-row.low').first()).toBeVisible();
  await page.waitForTimeout(BEAT * 2);
  await panel.locator('.hk-pt-filters [data-seg-val="all"]').click();
  await panel.locator('.hk-mode .hk-seg-btn[data-seg-val="appliances"]').click();
  await expect(panel.locator('#hk-list .hk-card[data-id]').first()).toBeVisible();
  await panel.locator(`.detail-open[data-detail-id="${ASSET.waterHeater}"]`).click();
  await expect(panel.locator('.hk-subtab').first()).toBeVisible();
  await page.waitForTimeout(BEAT * 2);
  await panel.locator('.hk-subtab[data-tab="history"]').click();
  await page.waitForTimeout(BEAT * 2);
  // 5a. The QR label dialog fills the phone screen.
  await panel.locator('.d-label').click();
  await expect(panel.locator('ha-dialog.hk-label-dialog .hk-label-qr svg')).toBeVisible();
  await page.waitForTimeout(BEAT * 2);
  await panel.locator('ha-dialog.hk-label-dialog [data-label-close]').click();
  await expect(panel.locator('ha-dialog.hk-label-dialog')).toHaveCount(0);
  await panel.locator('#back-btn').click();
  await page.waitForTimeout(BEAT);

  // 6. Settings opens on an index of its sections — each naming what it is set to —
  //    and tapping one opens it alone, with a back arrow to the index.
  await openSettingsSection(panel, 'problem');
  await expect(panel.locator('#hk-settings')).toBeVisible();
  await page.waitForTimeout(BEAT * 3);
  await panel.locator('#settings-back').click();
  await expect(panel.locator('.hk-index-row').first()).toBeVisible();
  await page.waitForTimeout(BEAT * 2);

  //    The General section: the switch for the task entities on device pages (#496).
  await panel.locator('.hk-index-row[data-section="general"]').click();
  await expect(panel.locator('#hk-settings-general')).toContainText(
    'Enable task entities on device pages',
  );
  await page.waitForTimeout(BEAT * 2);
  await panel.locator('#settings-back').click();
  await expect(panel.locator('.hk-index-row').first()).toBeVisible();
  await page.waitForTimeout(BEAT);

  //    The Shopping list section: "Product only" drops the verb from each line, and
  //    the preview under the choice shows the list as it will read (#369).
  await panel.locator('.hk-index-row[data-section="shopping"]').click();
  const shopping = panel.locator('#hk-settings-shopping');
  await expect(shopping.locator('.hk-shopping-preview')).toBeVisible();
  await page.waitForTimeout(BEAT);
  await shopping.getByText('Product only', { exact: true }).click();
  await expect(shopping.locator('.hk-shopping-preview-title').first()).not.toContainText(
    'Buy',
  );
  await page.waitForTimeout(BEAT * 3);
  await panel.locator('#settings-back').click();
  await expect(panel.locator('.hk-index-row').first()).toBeVisible();
  await page.waitForTimeout(BEAT);

  //    Then Import and export: a document pasted in, and the preview that says what
  //    importing it would change before anything is written.
  await panel.locator('.hk-index-row[data-section="transfer"]').click();
  await expect(panel.locator('#hk-transfer')).toBeVisible();
  await expect(panel.locator('input[data-transfer-source="pawsistant"]')).toBeChecked();
  await page.waitForTimeout(BEAT * 2);
  await panel.locator('#transfer-text').evaluate((el: HTMLElement, value: string) => {
    (el as HTMLTextAreaElement & { value: string }).value = value;
    el.dispatchEvent(new Event('input', { bubbles: true }));
  }, `home_keeper:\n  format: 1\ntasks:\n  - external_id: dishwasher-filter\n    name: Clean the dishwasher filter\n    interval: 1\n    unit: months\n    history:\n      - completed_at: 2026-05-02\n`);
  await page.waitForTimeout(BEAT * 2);
  await panel.locator('#transfer-preview').click();
  await expect(panel.locator('.hk-transfer-counts')).toBeVisible();
  await page.waitForTimeout(BEAT * 3);

  // 7. The same panel for a household member who is not an admin. Sign in as
  //    `viewer` (global-setup.ts) in this context: the appliances are a read view
  //    with a View only note, and Settings is for admins only.
  await signInAsViewer(page);
  await openPanel(page);
  await gotoTab(panel, 'appliances');
  await expect(panel.locator('.hk-view-only-banner')).toBeVisible();
  await page.waitForTimeout(BEAT * 2);
  await panel.locator(`.detail-open[data-detail-id="${ASSET.waterHeater}"]`).click();
  await panel.locator('.hk-subtab[data-tab="documents"]').click();
  await expect(panel.locator('ha-assist-chip.hk-view-only')).toBeVisible();
  await page.waitForTimeout(BEAT * 2);
  await gotoTab(panel, 'settings');
  await expect(panel.locator('.hk-admin-only')).toBeVisible();
  await page.waitForTimeout(BEAT * 2);
}

/**
 * Swap this page's Home Assistant session for the one of the `viewer` user. The
 * frontend keeps its tokens in localStorage, so the saved state of that user is
 * enough. The video stays in 1 context.
 */
async function signInAsViewer(page: Page): Promise<void> {
  const state = JSON.parse(fs.readFileSync(VIEWER_STATE_PATH, 'utf8'));
  const origin = state.origins.find((o: { origin: string }) => page.url().startsWith(o.origin));
  if (!origin) throw new Error('no saved viewer session for this origin');
  await page.evaluate((items: Array<{ name: string; value: string }>) => {
    for (const { name, value } of items) window.localStorage.setItem(name, value);
  }, origin.localStorage);
}

const TOURS: Tour[] = [
  // 800 rather than DESKTOP.height: the recording is the frame the gif is embedded
  // at, and a little more height reads better than the suite's 720.
  { name: 'desktop', size: { ...DESKTOP, height: 800 }, file: 'walkthrough.webm', run: desktopTour },
  { name: 'phone', size: PHONE, file: 'walkthrough-phone.webm', run: phoneTour },
];

for (const tour of TOURS) {
  test(`record Home Keeper panel walkthrough (${tour.name})`, async ({ browser }) => {
    await recordTour(browser, tour);
  });
}
