import { test, expect } from '@playwright/test';
import { openPanel, trackPanelErrors, listTasks } from './helpers';
import { ASSET, TASK } from '../fixture-ids';

/**
 * What the task list says about itself (#262).
 *
 * `docs/images/44-panel-shopping-filter.png` had been documenting the dead end in this
 * first test for months — an empty scope with no way out of it but the pill you came
 * from — and nothing failed, because a capture photographs a surface without asserting
 * on it. These are the assertions.
 */
test.describe('Home Keeper panel — the list tells the truth about what it shows', () => {
  test('an empty scope is dimmed on the way in and escapable on the way out', async ({ page }) => {
    const errors = trackPanelErrors(page);
    await openPanel(page);
    const panel = page.locator('home-keeper-panel').first();

    const seg = panel.locator('.hk-seg[data-seg="filter"]');
    const shopping = seg.locator('.hk-seg-btn[data-seg-val="shopping"]');
    const all = seg.locator('.hk-seg-btn[data-seg-val="all"]');

    // The seeded store has no shopping tasks, so that pill reads 0 and recedes.
    await expect(shopping).toHaveClass(/hk-seg-empty/);
    await expect(all, 'a scope with tasks in it is not dimmed').not.toHaveClass(/hk-seg-empty/);
    const dimmed = await shopping.evaluate((el) => Number(getComputedStyle(el).opacity));
    expect(dimmed, 'an empty scope should be visibly dimmer').toBeLessThan(1);

    // Still pressable — "is it really empty?" is a fair question.
    await shopping.click();
    await expect(panel.locator('ha-alert')).toContainText('No tasks match this filter');

    // ...and the answer now comes with a way back, rather than leaving the pill you
    // came from as the only exit.
    const showAll = panel.locator('#hk-show-all');
    await expect(showAll).toBeVisible();
    await showAll.click();
    await expect(all).toHaveAttribute('aria-pressed', 'true');
    await expect(panel.locator('.hk-card').first()).toBeVisible();

    // The selected pill is never dimmed, even at zero: it must stay a live control.
    await shopping.click();
    await expect(shopping).not.toHaveClass(/hk-seg-empty/);
    await panel.locator('#hk-show-all').click();

    expect(errors, `panel errors:\n${errors.join('\n')}`).toHaveLength(0);
  });

  test('a completed one-off reads as done under every grouping, not just Status', async ({
    page,
  }) => {
    const errors = trackPanelErrors(page);
    await openPanel(page);
    const panel = page.locator('home-keeper-panel').first();

    // "Renew car registration" is seeded complete: a one-off with a last_completed and
    // no next_due. Group by Status tucks it into a collapsed Completed section; every
    // other grouping used to leave it mid-list with nothing but a small pill to say so,
    // which made changing the grouping change what looked like your active list.
    const done = panel.locator(`.hk-card[data-id="${TASK.carRegistration}"]`);

    for (const grouping of ['area', 'device', 'none', 'status']) {
      await panel.locator('select[data-seg-select="group"]').selectOption(grouping);
      // Status keeps it in a collapsed section, so open every section first.
      for (const details of await panel.locator('details.hk-group').all()) {
        if (!(await details.getAttribute('open'))) await details.locator('summary').click();
      }
      await expect(done, `grouping: ${grouping}`).toHaveClass(/hk-task-done/);
      const struck = await done
        .locator('.hk-name')
        .evaluate((el) => getComputedStyle(el).textDecorationLine);
      expect(struck, `grouping: ${grouping}`).toContain('line-through');
    }

    await panel.locator('select[data-seg-select="group"]').selectOption('status');
    expect(errors, `panel errors:\n${errors.join('\n')}`).toHaveLength(0);
  });

  test('a task pointing at a device the registry lost shows no chip, not its id', async ({
    page,
  }) => {
    const errors = trackPanelErrors(page);
    await openPanel(page);
    const panel = page.locator('home-keeper-panel').first();

    // "Replace water filter" is seeded against a device id that is not in the registry.
    // It used to render that id as a chip label, cut mid-string by the chip's border.
    const row = panel.locator(`.hk-card[data-id="${TASK.waterFilter}"]`);
    await expect(row).toBeVisible();
    await expect(row.locator('ha-assist-chip.hk-device-chip')).toHaveCount(0);

    // Nothing anywhere on the list may render a bare 32-hex device id — not a chip,
    // not a section heading under Group by Device, not an appliance title.
    const listText = await panel.evaluate(
      (el: HTMLElement) => (el.shadowRoot?.textContent || '').replace(/\s+/g, ' '),
    );
    expect(listText, 'a raw device id leaked into the list').not.toMatch(/[0-9a-f]{32}/);

    await panel.locator('select[data-seg-select="group"]').selectOption('device');
    const groupedText = await panel.evaluate(
      (el: HTMLElement) => (el.shadowRoot?.textContent || '').replace(/\s+/g, ' '),
    );
    expect(groupedText, 'a raw device id headed a Group by Device section').not.toMatch(
      /[0-9a-f]{32}/,
    );
    await panel.locator('select[data-seg-select="group"]').selectOption('status');

    expect(errors, `panel errors:\n${errors.join('\n')}`).toHaveLength(0);
  });

  test('a task owned by its source says so, rather than just withholding the buttons', async ({
    page,
  }) => {
    // Its source keeps a synced problem sensor in step, so the page has no Edit and no
    // Delete. With nothing said, the action row read "<name> / Done" and looked like a
    // surface that had failed to render half of itself.
    const errors = trackPanelErrors(page);
    const synced = (await listTasks()).find((task) => task.source?.problem_sensor);
    expect(synced, 'the seed has a synced problem sensor').toBeTruthy();
    await page.goto(`/home-keeper/tasks/${synced!.id}`, { waitUntil: 'domcontentloaded' });
    const panel = page.locator('home-keeper-panel').first();
    await panel.waitFor({ state: 'attached', timeout: 45_000 });
    await expect(panel.locator('.d-label')).toBeVisible();
    await expect(panel.locator('.d-edit')).toHaveCount(0);
    await expect(panel.locator('.d-del')).toHaveCount(0);
    await expect(panel.locator('.hk-managed-prompt')).not.toBeEmpty();

    // A part's task has 2 buttons in place of words: Edit for what the part does not
    // set, and Edit part for the rest (#561). Only its part can remove it.
    await page.goto(`/home-keeper/tasks/${TASK.anode}`, { waitUntil: 'domcontentloaded' });
    await expect(panel.locator('.d-done')).toBeVisible();
    await expect(panel.locator('.d-edit')).toBeVisible();
    await expect(panel.locator('.d-edit-part')).toBeVisible();
    await expect(panel.locator('.d-del')).toHaveCount(0);
    await expect(panel.locator('.hk-detail-actions .hk-managed-info')).toHaveCount(0);

    expect(errors, `panel errors:\n${errors.join('\n')}`).toHaveLength(0);
  });

  test('a task whose companion locks every field says so where Edit was', async ({ page }) => {
    // `managed_by.locked_fields` strips each named field from the edit form. A
    // companion that claims the lot leaves the form with no rows at all, and Edit
    // became a button that opened an empty drawer. The page withholds it and names the
    // owner — the same courtesy the source-owned case above gets.
    //
    // Delete stays withheld on its own account (deletion_protected).
    //
    // No `.d-open-in` assertion here: the seeded glue tasks record Home Keeper's own
    // `home_keeper_test_entry`, and the deep link is suppressed for Home Keeper's
    // domain by design. `test/managed-fully-locked.test.js` covers the link with a
    // config entry that really belongs to the glue.
    const errors = trackPanelErrors(page);
    await page.goto(`/home-keeper/tasks/${TASK.thermostatBattery}`, {
      waitUntil: 'domcontentloaded',
    });
    const panel = page.locator('home-keeper-panel').first();
    await panel.waitFor({ state: 'attached', timeout: 45_000 });

    await expect(panel.locator('.d-edit')).toHaveCount(0);
    await expect(panel.locator('.hk-detail-actions .hk-managed-info').first()).toBeVisible();
    await expect(panel.locator('.hk-detail-actions')).toContainText('sets every field');
    await expect(panel.locator('.d-dup-blocked')).toBeVisible();

    expect(errors, `panel errors:\n${errors.join('\n')}`).toHaveLength(0);
  });

  test('both lists put a chip on the same rail, and an appliance row still says what it holds', async ({
    page,
  }) => {
    // `docs/images/5-panel-appliances-list.png` documented the old three-line appliance
    // block for as long as it existed and never asserted a thing about it. A row is a
    // grid now: name, chips, then what the appliance holds. These are the assertions
    // that the restyle did not quietly drop a chip on the way.
    const errors = trackPanelErrors(page);
    await openPanel(page);
    const panel = page.locator('home-keeper-panel').first();

    // Every task row's chip cluster starts at the same x — that is the whole point of
    // the fixed track, and the thing a screenshot cannot check. The rails are gated at
    // 1151px, so this asserts at a width that has them. Only rows that are actually
    // laid out: the Status grouping keeps Monitored and Completed in closed <details>,
    // whose rows measure zero and would agree with nothing.
    await page.setViewportSize({ width: 1400, height: 900 });
    const lefts = (sel: string) =>
      panel.evaluate(
        (el: HTMLElement, s: string) =>
          [...(el.shadowRoot?.querySelectorAll(s) || [])]
            .filter((c) => c.firstElementChild && c.getBoundingClientRect().width > 0)
            .map((c) => Math.round(c.getBoundingClientRect().left)),
        sel,
      );

    const starts = await lefts('.hk-row-task .hk-chips-inline');
    expect(starts.length, 'the seeded list should carry chips to align').toBeGreaterThan(1);
    expect(new Set(starts).size, `chip clusters start at ${starts.join(', ')}`).toBe(1);

    // The status pills line up too — they used to agree only on where they ended.
    const pills = await lefts('.hk-row-task .hk-status');
    expect(pills.length).toBeGreaterThan(1);
    expect(new Set(pills).size, `status pills start at ${pills.join(', ')}`).toBe(1);

    await panel.locator('#tab-appliances').click();
    const row = panel.locator(`.hk-card[data-id="${ASSET.shades}"]`);
    await expect(row).toBeVisible();
    // Its device chip qualifies the name; its sub-device count is what it holds, and
    // that moved to the status rail rather than being dropped.
    await expect(row.locator('.hk-chips .hk-device-chip')).toHaveCount(1);
    await expect(row.locator('.hk-status ha-assist-chip')).not.toHaveCount(0);
    await expect(row.locator('.hk-status')).toContainText('subdevice');

    // The whole row still opens the appliance, not only the text at its left end.
    // Splitting the row into tracks nearly left the opener holding one of them.
    await row.click({ position: { x: 10, y: 10 } });
    await expect(page).toHaveURL(new RegExp(`/home-keeper/appliances/${ASSET.shades}`));
    await page.goBack();
    await expect(row).toBeVisible();
    const box = (await row.boundingBox())!;
    await row.click({ position: { x: box.width - 10, y: box.height / 2 } });
    await expect(page, 'the right-hand end of an appliance row opens it too').toHaveURL(
      new RegExp(`/home-keeper/appliances/${ASSET.shades}`),
    );

    expect(errors, `panel errors:\n${errors.join('\n')}`).toHaveLength(0);
  });

  test('the text filter narrows the list, and the pill counts follow it', async ({ page }) => {
    // The same contract as the scope pills above, for the box beside them: what a
    // pill promises has to be what the list under it delivers (#297).
    const errors = trackPanelErrors(page);
    await openPanel(page);
    const panel = page.locator('home-keeper-panel').first();

    const box = panel.locator('.hk-search-input');
    const all = panel.locator('.hk-seg[data-seg="filter"] .hk-seg-btn[data-seg-val="all"]');
    const cards = panel.locator('#hk-list ha-card.hk-card');
    const before = await cards.count();
    expect(before, 'the seeded list should hold several tasks').toBeGreaterThan(1);

    await box.fill('water filter');
    await expect(panel.locator(`.hk-card[data-id="${TASK.waterFilter}"]`)).toBeVisible();
    await expect(cards).toHaveCount(1);
    await expect(all.locator('.hk-seg-count')).toHaveText('1');

    // The caret sits after what was typed, because the box was never rebuilt.
    expect(await box.evaluate((el: HTMLInputElement) => el.selectionStart)).toBe(
      'water filter'.length,
    );

    // A query nothing matches is escapable, the way an empty scope is.
    await box.fill('zzzznothing');
    await expect(cards).toHaveCount(0);
    const showAll = panel.locator('#hk-show-all');
    await expect(showAll).toBeVisible();
    await showAll.click();
    await expect(box).toHaveValue('');
    await expect(cards).toHaveCount(before);

    // ...and so is the clear button.
    await box.fill('water filter');
    await expect(cards).toHaveCount(1);
    await panel.locator('.hk-search-clear').click();
    await expect(box).toHaveValue('');
    await expect(cards).toHaveCount(before);

    expect(errors, `panel errors:\n${errors.join('\n')}`).toHaveLength(0);
  });

  test('the text filter narrows the appliance list too', async ({ page }) => {
    const errors = trackPanelErrors(page);
    await page.goto('/home-keeper/appliances', { waitUntil: 'domcontentloaded' });
    const panel = page.locator('home-keeper-panel').first();
    await panel.waitFor({ state: 'attached', timeout: 45_000 });

    const cards = panel.locator('#hk-list ha-card.hk-card');
    const before = await cards.count();
    expect(before, 'the seeded store should hold several appliances').toBeGreaterThan(1);

    await panel.locator('.hk-search-input').fill('water heater');
    await expect(panel.locator(`.hk-card[data-id="${ASSET.waterHeater}"]`)).toBeVisible();
    await expect(cards).toHaveCount(1);

    await panel.locator('.hk-search-clear').click();
    await expect(cards).toHaveCount(before);

    expect(errors, `panel errors:\n${errors.join('\n')}`).toHaveLength(0);
  });
});
