import * as fs from 'fs';
import * as path from 'path';
import { test, expect, Locator, Page } from '@playwright/test';
import { callService, openCardDashboard } from './tests/helpers';
import { TASK } from './fixture-ids';
import { docShot, type DocShotOptions } from './shots';
import { PHONE } from './viewports';

/**
 * One-off capture of the Home Keeper dashboard card for the README / PR. Run via:
 *   SHOT_DIR=../../docs/images npx playwright test \
 *     screenshots-card.capture.ts --config=screenshots-card.config.ts
 * Kept out of the *.spec.ts suite so it doesn't run as a normal test.
 */
// A Profile that selects every task, so only the card's own labels narrow the list (#492).
const ALL_PROFILE = {
  id: 'shot_all',
  name: 'Everything',
  filter: { status: 'all', labels: [], areas: [], devices: [] },
};
const PROFILE_LABELS = {
  type: 'custom:home-keeper-card',
  title: 'Dog tasks',
  profile: 'shot_all',
  labels: ['dog'],
};

/** Pick the seeded filter housing photo in a card's New task form (#399), and wait
 *  for its preview. */
async function pickFormPhoto(form: Locator): Promise<void> {
  const dir = path.resolve(__dirname, '../integration/ha_config/home_keeper/task_photos', TASK.fridgeFilter);
  const file = fs.readdirSync(dir).find((f) => f.endsWith('__filter-housing.jpg'));
  if (!file) throw new Error('no seeded filter housing photo');
  await form.locator('.hk-form-photos input[type="file"]').setInputFiles({
    name: 'filter-housing.jpg',
    mimeType: 'image/jpeg',
    buffer: fs.readFileSync(path.join(dir, file)),
  });
  const preview = form.locator('.hk-form-photos .hk-staged img');
  await expect(preview).toHaveCount(1);
  await expect
    .poll(() => preview.evaluate((el: HTMLImageElement) => el.complete && el.naturalWidth > 0))
    .toBe(true);
}

/** Move the keyboard focus to the task name of the second row, so its ring shows. */
async function focusSecondName(page: Page, card: Locator): Promise<void> {
  const link = card.locator('.hk-name-link').nth(1);
  await link.focus();
  await page.keyboard.press('Shift+Tab');
  await page.keyboard.press('Tab');
  await expect(link).toBeFocused();
  await expect(link).toHaveCSS('outline-style', 'solid');
}

async function fillText(scope: Locator, nth: number, value: string): Promise<void> {
  await scope.locator('ha-selector-text').nth(nth).locator('input, textarea').fill(value);
}

/**
 * The frame for a tight shot of a card's inner `ha-card`. We clip by bounding box at
 * scroll-0 (rather than element.screenshot, which auto-scrolls and lets HA's
 * sticky view header overlay the card's own header) with a tall viewport so the
 * whole card fits above the fold.
 */
async function cardFrame(page: Page, card: Locator): Promise<DocShotOptions> {
  const box = await card.locator('ha-card').first().boundingBox();
  if (!box) throw new Error('no bounding box for the card');
  await page.evaluate(() => window.scrollTo(0, 0));
  return { clip: box };
}

/**
 * The frame for the top of a card: its header and the first *rows* rows, cut at a row
 * boundary rather than at an arbitrary pixel.
 *
 * The whole card is the right shot when the subject is the list. It is the wrong one
 * when the subject is a chip on a row: the seeded card runs to ~2700px, so a full-card
 * shot of it is a strip 8 times taller than it is wide, and the thing it is meant to
 * show is a detail somewhere down it.
 */
async function cardTopFrame(page: Page, card: Locator, rows: number): Promise<DocShotOptions> {
  // Scroll first, then measure. A bounding box is viewport-relative, so measuring
  // before the scroll and clipping after it puts the clip somewhere else entirely —
  // and Playwright rejects a clip that lands outside the image rather than guessing.
  await page.evaluate(() => window.scrollTo(0, 0));
  const box = await card.locator('ha-card').first().boundingBox();
  if (!box) throw new Error('no bounding box for the card');
  const last = await card.locator('.hk-row').nth(rows - 1).boundingBox();
  if (!last) throw new Error(`card has fewer than ${rows} rows`);
  // `page.screenshot` photographs the viewport, so the clip has to stay inside it.
  // At phone width the rows are taller and 3 of them can run past the fold.
  const view = page.viewportSize();
  const wanted = last.y + last.height - box.y;
  const room = (view?.height ?? wanted + box.y) - box.y;
  return { clip: { ...box, height: Math.min(wanted, room) } };
}

/**
 * The frame for a dialog, clipped to the dialog rather than the page. A full-page shot
 * leaves a ~400px dialog adrift in a 1280x3400 image, which documents nothing.
 *
 * `ha-dialog` has no box of its own and its surface lives in its shadow root, so
 * `closest()` from the slotted body cannot reach it. Measure what we do own instead:
 * the union of the dialog's own slotted children — the heading, the body and the
 * footer — which is the surface, less its padding. `PAD` puts that padding and a
 * little of the scrim back.
 */
async function dialogFrame(page: Page, dialog: Locator): Promise<DocShotOptions> {
  const PAD = 22;
  const box = await dialog.evaluate((el) => {
    let x0 = Infinity;
    let y0 = Infinity;
    let x1 = -Infinity;
    let y1 = -Infinity;
    for (const child of Array.from(el.children)) {
      const r = child.getBoundingClientRect();
      if (!r.width || !r.height) continue;
      x0 = Math.min(x0, r.x);
      y0 = Math.min(y0, r.y);
      x1 = Math.max(x1, r.x + r.width);
      y1 = Math.max(y1, r.y + r.height);
    }
    return { x: x0, y: y0, width: x1 - x0, height: y1 - y0 };
  });
  if (!Number.isFinite(box.width) || !Number.isFinite(box.height)) {
    throw new Error('no measurable dialog content');
  }
  const view = page.viewportSize() ?? { width: box.width, height: box.height };
  const x = Math.max(0, box.x - PAD);
  const y = Math.max(0, box.y - PAD);
  return {
    clip: {
      x,
      y,
      width: Math.min(view.width - x, box.width + PAD * 2),
      height: Math.min(view.height - y, box.height + PAD * 2),
    },
  };
}

/**
 * Put 2 of the top rows in a room, or take them out again (`room` false). The anode
 * rod has a device, so its row still shows only the device chip. The door battery has
 * no device, so its row shows the area chip. The card shows 1 chip for the place.
 * An area change leaves the to-do item as it was, so the card gets no update. Open the
 * dashboard again to read the tasks again.
 */
async function placeTopRows(page: Page, room: boolean): Promise<void> {
  await page.evaluate(
    async ({ IDS, room }) => {
      // eslint-disable-next-line @typescript-eslint/no-explicit-any
      const hass = (document.querySelector('home-assistant') as any)?.hass;
      if (!hass) return;
      let areaId = '';
      if (room) {
        // HA's onboarding seeds a handful of areas; reuse one (see step 42 of
        // screenshots.capture.ts).
        // eslint-disable-next-line @typescript-eslint/no-explicit-any
        const areas: any[] = await hass.callWS({ type: 'config/area_registry/list' });
        const area =
          areas.find((a) => a.area_id === 'living_room') ??
          areas[0] ??
          (await hass.callWS({ type: 'config/area_registry/create', name: 'Living Room' }));
        areaId = area.area_id;
      }
      for (const id of [IDS.TASK.anode, IDS.TASK.doorBattery]) {
        await hass.callService('home_keeper', 'update_task', { task_id: id, area_id: areaId });
      }
    },
    { IDS: { TASK }, room },
  );
  await openCardDashboard(page);
}

test.afterEach(async () => {
  // The seeded container has no profiles, so this is what it started with.
  await callService('home_keeper', 'set_options', { profiles: [] });
});

test('capture Home Keeper card screenshots', async ({ page }) => {
  // Tall viewport so even the second (grouped) card sits above the fold and its
  // clip stays inside the rendered image. The default card carries the water-filter
  // task whose appliance link-chips wrap over several rows, so give it ample room.
  // Due today added a fourth per-row action. At this dashboard's column width the
  // row wraps its actions onto their own line rather than squeezing the name (see
  // the container query in card.ts), which costs a line per row where the verb is
  // offered — so keep the headroom rather than trimming back to the old 2600.
  await page.setViewportSize({ width: 1280, height: 3400 });
  const card = await openCardDashboard(page);
  await expect(card.locator('.hk-name').first()).toBeVisible();

  // The seeded water-filter task points at a placeholder device_id; re-attach it to
  // its real (runtime-provisioned) appliance device so the row's device chip resolves
  // to "Garage water heater" rather than a raw id — and its pinned links still resolve
  // (they reference the appliance by id, independent of the device).
  await page.evaluate(async (IDS) => {
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const hass = (document.querySelector('home-assistant') as any)?.hass;
    if (!hass) return;
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const { assets } = await hass.callWS({ type: 'home_keeper/get_assets' });
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const wh = assets.find((a: any) => a.name === 'Garage water heater');
    if (wh?.device_id) {
      await hass.callService('home_keeper', 'update_task', {
        task_id: IDS.TASK.waterFilter,
        device_id: wh.device_id,
      });
    }
  }, { TASK });
  await page.waitForTimeout(1500); // attaching a device reloads the entry; let it settle
  await expect(card.locator('a.hk-link-chip').first()).toBeVisible();
  await page.waitForTimeout(500); // let layout / chips settle

  // 1. The whole dashboard view (default card + grouped card + native cards).
  await docShot(page, 'card-dashboard', { fullPage: true });

  // 2. The default card on its own. The seeded water-filter task pins some of its
  // appliance's documents, so this clip also shows the per-task document chips.
  await docShot(page, 'card-default', await cardFrame(page, card));

  // 2b. Same card, named for the per-task "documents to show on card" feature — the
  // water-filter row carries "Owner's manual", "Reorder filter" and a file chip.
  await expect(card.locator('a.hk-link-chip').first()).toBeVisible();
  await docShot(page, 'card-task-links', await cardFrame(page, card));

  // 2c. Snooze, skip and pull forward, on the row (#268, then pull forward
  // alongside them). All 3 sit ahead of Done as their own buttons, so the default
  // card clip already shows them — this shot names the feature, and the dialogs
  // snooze/skip open get their own below (pull forward acts immediately, no dialog).
  await expect(card.locator('.hk-defer-snooze').first()).toBeVisible();
  await expect(card.locator('.hk-defer-due-today').first()).toBeVisible();
  await docShot(page, 'card-skip-snooze-row', await cardFrame(page, card));

  // 3. The grouped-by-status card.
  const grouped = page.locator('home-keeper-card').nth(1);
  await expect(grouped.locator('details.hk-group').first()).toBeVisible();
  await docShot(page, 'card-grouped', await cardFrame(page, grouped));

  // 3a. The same grouped card with the groups started closed (#435). Compare with
  // card-grouped.png: the headers and the counts stay, the rows wait behind a tap.
  type ConfigurableCard = { setConfig: (c: Record<string, unknown>) => void };
  const groupedConfig = {
    type: 'custom:home-keeper-card',
    title: 'By status',
    group_by: 'status',
    show_notes: true,
  };
  await grouped.evaluate(
    (el: ConfigurableCard, c) => el.setConfig({ ...c, collapsed: true }),
    groupedConfig,
  );
  await expect(grouped.locator('details.hk-group[open]')).toHaveCount(0);
  await docShot(page, 'card-groups-collapsed', await cardFrame(page, grouped));
  await grouped.evaluate((el: ConfigurableCard, c) => el.setConfig(c), groupedConfig);

  // 3b. The label-filtered "Dog" card — only tasks carrying the `dog` label, with
  // each row's label chips shown (exercises labels filter + show_labels).
  const labelCard = page.locator('home-keeper-card').nth(2);
  await expect(labelCard.locator('.hk-name').first()).toBeVisible();
  await expect(labelCard.locator('ha-assist-chip.hk-label').first()).toBeVisible();
  await docShot(page, 'card-label-filter', await cardFrame(page, labelCard));

  // 4. The inline add/edit form opened from the card header.
  await card.locator('#hk-add').click();
  const form = card.locator('.hk-form');
  await expect(form.locator('ha-form').first()).toBeVisible();
  await fillText(form, 0, 'Replace dishwasher filter');
  await page.waitForTimeout(400);
  await docShot(page, 'card-add-form', await cardFrame(page, card));

  // 4b. Photos in the card's New task form (#399), and the cover on a task row. The
  // shot takes no Create, so the store does not change.
  await pickFormPhoto(form);
  const coverImg = card.locator(`.hk-row a.hk-cover img`).first();
  await expect(coverImg).toHaveAttribute('src', /authSig=/, { timeout: 15_000 });
  await expect
    .poll(() => coverImg.evaluate((el: HTMLImageElement) => el.complete && el.naturalWidth > 0))
    .toBe(true);
  await page.waitForTimeout(400);
  await docShot(page, 'card-add-form-photos', await cardFrame(page, card));
  await form.locator('ha-button', { hasText: 'Cancel' }).click();
  await expect(card.locator('.hk-form')).toHaveCount(0);
  await card.locator('#hk-add').click();
  await expect(form.locator('ha-form').first()).toBeVisible();

  // 5. The card's default title fallback (#150 follow-up: was hardcoded English,
  // S.defaultTitle, now t('tab.tasks')) plus the no-tasks-match-filter message.
  // Reconfigure the label-filtered card in place (setConfig, no dashboard YAML
  // change) to a label no seeded task carries, and clear its title. (The *other*
  // empty-state string this PR fixed, t('card.empty') for zero tasks total rather
  // than zero filter matches, needs every seeded task gone — not reachable here
  // without destructively wiping the shared e2e fixture data.)
  await labelCard.evaluate((el: ConfigurableCard) =>
    el.setConfig({ type: 'custom:home-keeper-card', labels: ['no-such-label-xyz'] }),
  );
  await expect(labelCard.locator('.hk-empty')).toBeVisible();
  await docShot(page, 'card-title-fallback', await cardFrame(page, labelCard));

  // 5b. Same non-matching filter, but with hide_when_empty: true — the card
  // collapses out of the dashboard layout entirely instead of showing the "No
  // tasks match" alert. Capture the whole view to show it's gone (compare against
  // card-dashboard.png, which shows all three cards present).
  await labelCard.evaluate((el: ConfigurableCard) =>
    el.setConfig({
      type: 'custom:home-keeper-card',
      labels: ['no-such-label-xyz'],
      hide_when_empty: true,
    }),
  );
  await expect(labelCard).toBeHidden();
  await docShot(page, 'card-hide-empty', { fullPage: true });

  // 5c. A card whose profile was deleted shows a warning, not an empty list, and
  // hide_when_empty does not hide it (F05-4).
  await labelCard.evaluate((el: ConfigurableCard) =>
    el.setConfig({
      type: 'custom:home-keeper-card',
      profile: 'deleted-profile',
      hide_when_empty: true,
    }),
  );
  await expect(labelCard.locator('ha-alert[alert-type="warning"]')).toBeVisible();
  await docShot(page, 'card-profile-missing', await cardFrame(page, labelCard));

  // 5d. A Profile and Limit to labels together: the labels still narrow the Profile (#492).
  await callService('home_keeper', 'set_options', { profiles: [ALL_PROFILE] });
  await labelCard.evaluate((el: ConfigurableCard, c) => el.setConfig(c), PROFILE_LABELS);
  await expect(labelCard.locator('.hk-name').first()).toBeVisible();
  await expect(labelCard.locator('.hk-name', { hasText: 'Buddy: Medicine' })).toBeVisible();
  await expect(labelCard.locator('.hk-name', { hasText: 'Replace fridge filter' })).toHaveCount(0);
  await docShot(page, 'card-profile-labels', await cardFrame(page, labelCard));

  // 6. Truncated list: a real card ends in a Show more button.
  // Close the add form from step 4, then reconfigure the default card to a small
  // max_items so the seeded task set (well over a dozen) overflows.
  await card.locator('.hk-form ha-button', { hasText: 'Cancel' }).click();
  await expect(card.locator('.hk-form')).toBeHidden();
  await card.evaluate((el: ConfigurableCard) =>
    el.setConfig({ type: 'custom:home-keeper-card', title: 'Home maintenance', max_items: 3 }),
  );
  await expect(card.locator('.hk-more-btn')).toBeVisible();
  await docShot(page, 'card-more-hidden', await cardFrame(page, card));

  // 7. Note quick-view (#340): a task with a note shows a Note chip on its row, and
  // the chip opens the full note in a read-only dialog, rendered as Markdown.
  // Reset the card back to its plain default first (the step above left it capped
  // at max_items: 3, which would crop most rows out of the list).
  //
  // The fridge-filter task, by id and not `.first()`: its note is the long Markdown
  // one — a lead line, a numbered procedure and a block quote — which is the note
  // this feature exists for. The water-filter row sorts first and carries a 1-line
  // note ("Under-sink RO filter") that documents nothing about Markdown.
  await card.evaluate((el: ConfigurableCard) =>
    el.setConfig({ type: 'custom:home-keeper-card', title: 'Home maintenance' }),
  );
  const noteChip = card.locator(`.hk-note-chip[data-id="${TASK.fridgeFilter}"]`);
  await expect(noteChip).toBeVisible();
  // 3 rows: the anode rod with no note, then the water filter, whose Note chip sits
  // beside its document chips and shows what the styling is borrowed from.
  await docShot(page, 'card-note-chip', await cardTopFrame(page, card, 3));

  // The task name with the keyboard focus, then with the pointer on it (#702).
  await focusSecondName(page, card);
  await docShot(page, 'card-task-link', await cardTopFrame(page, card, 3));
  await card.locator('.hk-name-link').nth(1).hover();
  await card.locator('.hk-name-link').nth(1).evaluate((el) => (el as HTMLElement).blur());
  await docShot(page, 'card-task-link-hover', await cardTopFrame(page, card, 3));
  await page.mouse.move(0, 0);
  await noteChip.click();
  // Assert on content inside the dialog, not on `ha-dialog` itself — the host
  // element has no box of its own (see card-defer.spec.ts / card-note.spec.ts).
  const noteDialog = page.locator('ha-dialog[open]').first();
  await expect(noteDialog.locator('.hk-note-body')).toBeVisible();
  await page.waitForTimeout(300);
  // Clip to the dialog's own surface. A full-page shot puts a ~400px dialog in the
  // middle of a 1280x3400 page, where it documents nothing.
  await docShot(page, 'card-note-dialog', await dialogFrame(page, noteDialog));
  // `ha-button`, not getByRole: `ha-dialog`'s own header close icon also has an
  // accessible name of "Close" and would otherwise match too (see card-note.spec.ts).
  await noteDialog.locator('ha-button', { hasText: 'Close' }).click();
  await expect(page.locator('ha-dialog[open]')).toHaveCount(0);

  // 6b. The device chip on a row is a link (#446). The water-filter row's chip names
  // its appliance device and opens the appliance page, the same as the panel's chip.
  // A row shows 1 chip for the place: the anode rod is in a room and has a device, so
  // it shows only the device chip. The door battery has no device and shows its area.
  await placeTopRows(page, true);
  const roomChip = card.locator('.hk-row ha-assist-chip[label="Living Room"]');
  await expect(roomChip).toHaveCount(1);
  await expect(card.locator('.hk-device-chip').first()).toBeVisible();
  await docShot(page, 'card-device-chip', await cardTopFrame(page, card, 3));
  await placeTopRows(page, false);
  await expect(roomChip).toHaveCount(0);

  // 7a. Rows with the schedule and the completion count turned off (#432). Compare
  // with card-note-chip.png, which shows the same 3 rows with the defaults.
  const compact = {
    type: 'custom:home-keeper-card',
    title: 'Home maintenance',
    show_schedule: false,
    show_history_count: false,
  };
  await card.evaluate((el: ConfigurableCard, c) => el.setConfig(c), compact);
  await expect(card.locator('.hk-meta')).toHaveCount(0);
  await docShot(page, 'card-row-compact', await cardTopFrame(page, card, 3));
  await card.evaluate((el: ConfigurableCard) =>
    el.setConfig({ type: 'custom:home-keeper-card', title: 'Home maintenance' }),
  );

  // 7b. The phone layout is a different arrangement, not a narrower one — the row
  // wraps its chips and actions — so the note chip and its dialog get their own
  // shot at phone width too. Last in the file, since it changes the viewport.
  await page.setViewportSize(PHONE);
  const mobileCard = await openCardDashboard(page);
  const mobileNoteChip = mobileCard.locator(`.hk-note-chip[data-id="${TASK.fridgeFilter}"]`);
  await expect(mobileNoteChip).toBeVisible();
  await docShot(page, 'card-note-chip-mobile', await cardTopFrame(page, mobileCard, 3));
  await focusSecondName(page, mobileCard);
  await docShot(page, 'card-task-link-mobile', await cardTopFrame(page, mobileCard, 3));
  await mobileCard.locator('.hk-name-link').nth(1).evaluate((el) => (el as HTMLElement).blur());
  await mobileNoteChip.click();
  const mobileNoteDialog = page.locator('ha-dialog[open]').first();
  await expect(mobileNoteDialog.locator('.hk-note-body')).toBeVisible();
  await page.waitForTimeout(300);
  await docShot(page, 'card-note-dialog-mobile', await dialogFrame(page, mobileNoteDialog));
  await mobileNoteDialog.locator('ha-button', { hasText: 'Close' }).click();
  await expect(page.locator('ha-dialog[open]')).toHaveCount(0);

  // 7b1. The device chip link and the area chip from step 6b at phone width (#446).
  await placeTopRows(page, true);
  const mobileRoomChip = mobileCard.locator('.hk-row ha-assist-chip[label="Living Room"]');
  await expect(mobileRoomChip).toHaveCount(1);
  await expect(mobileCard.locator('.hk-device-chip').first()).toBeVisible();
  await docShot(page, 'card-device-chip-mobile', await cardTopFrame(page, mobileCard, 3));
  await placeTopRows(page, false);
  await expect(mobileRoomChip).toHaveCount(0);

  // 7b2. The compact rows from step 7a at phone width (#432).
  await mobileCard.evaluate((el: ConfigurableCard, c) => el.setConfig(c), compact);
  await expect(mobileCard.locator('.hk-meta')).toHaveCount(0);
  await docShot(page, 'card-row-compact-mobile', await cardTopFrame(page, mobileCard, 3));
  await mobileCard.evaluate((el: ConfigurableCard) =>
    el.setConfig({ type: 'custom:home-keeper-card', title: 'Home maintenance' }),
  );

  // 7b3. The groups started closed (#435), at phone width: the same options as step 3a.
  const mobileGrouped = {
    type: 'custom:home-keeper-card',
    title: 'By status',
    group_by: 'status',
    collapsed: true,
  };
  await mobileCard.evaluate((el: ConfigurableCard, c) => el.setConfig(c), mobileGrouped);
  await expect(mobileCard.locator('details.hk-group').first()).toBeVisible();
  await expect(mobileCard.locator('details.hk-group[open]')).toHaveCount(0);
  await docShot(page, 'card-groups-collapsed-mobile', await cardFrame(page, mobileCard));
  await mobileCard.evaluate((el: ConfigurableCard) =>
    el.setConfig({ type: 'custom:home-keeper-card', title: 'Home maintenance' }),
  );

  // 7c. The create form at phone width. Create is disabled while an add runs, so a
  // second tap cannot make a duplicate task (F05-3); the form itself looks the same.
  await mobileCard.locator('#hk-add').click();
  const mobileForm = mobileCard.locator('.hk-form');
  await expect(mobileForm.locator('ha-form').first()).toBeVisible();
  await fillText(mobileForm, 0, 'Replace dishwasher filter');
  await page.waitForTimeout(400);
  // The form is taller than a phone screen, so shoot the form element itself: the
  // element shot scrolls and stitches, and it ends at Create and Cancel.
  await docShot(page, 'card-mobile-add-form', { element: mobileForm });
  // 7d. The same form with a photo picked (#399).
  await pickFormPhoto(mobileForm);
  await page.waitForTimeout(400);
  await docShot(page, 'card-mobile-add-form-photos', { element: mobileForm });

  // 7e. Profile plus Limit to labels on a phone (#492).
  await mobileForm.locator('ha-button', { hasText: 'Cancel' }).click();
  await mobileCard.evaluate((el: ConfigurableCard, c) => el.setConfig(c), PROFILE_LABELS);
  await expect(mobileCard.locator('.hk-name', { hasText: 'Buddy: Medicine' })).toBeVisible();
  await expect(mobileCard.locator('.hk-name', { hasText: 'Replace fridge filter' })).toHaveCount(0);
  await docShot(page, 'card-mobile-profile-labels', {
    element: mobileCard.locator('ha-card').first(),
  });

  // The deleted-profile warning on a phone (F05-4).
  await mobileCard.evaluate((el: { setConfig: (c: Record<string, unknown>) => void }) =>
    el.setConfig({ type: 'custom:home-keeper-card', profile: 'deleted-profile' }),
  );
  await expect(mobileCard.locator('ha-alert[alert-type="warning"]')).toBeVisible();
  await docShot(page, 'card-mobile-profile-missing', {
    element: mobileCard.locator('ha-card').first(),
  });
});
