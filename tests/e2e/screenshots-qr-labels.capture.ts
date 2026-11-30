/**
 * Screenshot capture for QR code labels (#428). Not part of the e2e suite (the file
 * name is not *.spec.ts). Run:
 *   SHOT_DIR=../../docs/images npx playwright test screenshots-qr-labels.capture.ts \
 *     --config=screenshots-qr-labels.config.ts
 *
 * Shots, desktop then phone:
 *  79.  The appliance list with Print labels beside Add.
 *  79b. The Print labels checklist: 2 appliances checked, with their tasks.
 *  79c. The label dialog on an appliance page.
 *  79d. The label dialog on a task page.
 *  79e. The printed sheet, drawn from the document the panel hands the browser.
 *  79f-79i. The phone versions of 79 to 79d.
 *  79j/79k. The QR label button on the appliance page, desktop and phone.
 *  79l/79n. The label dialog with a 50 × 30 mm label roll, desktop and phone.
 *  79m. 1 page of the roll print, as Save as PDF makes it.
 *  79o/79p. The task picker with the Overdue filter on, desktop and phone.
 *  79q/79r. The preview of an appliance with a long unbroken make, desktop and phone.
 *  79s. 2 pages of the 30 × 15 mm roll print: the rows that fit, and "…".
 *  79t/79u. A 24 × 24 mm roll with Below the code, the base address note and its HTTPS
 *       warning, desktop and phone.
 *  79v. That 24 × 24 mm label as the print holds it.
 *  79w/79x. The warning in a Home Assistant app, desktop and phone.
 *
 * The desktop dialog shots use a taller window, so the whole checklist is in frame.
 *
 * The text-line choice is kept per browser, and each shot starts from the default.
 */
import { test, expect, Locator, Page } from '@playwright/test';
import { callService, gotoTab, openAppliance, openListFilters, openPanel } from './tests/helpers';
import { ASSET, TASK } from './fixture-ids';
import { docShot } from './shots';
import { DESKTOP, PHONE } from './viewports';

function labelDialog(panel: Locator): Locator {
  return panel.locator('ha-dialog.hk-label-dialog');
}

/** Wait for the dialog's open animation, so a shot is not half faded. */
async function settled(page: Page, dialog: Locator): Promise<void> {
  await expect(dialog.locator('[data-label-print]')).toBeVisible({ timeout: 5_000 });
  await page.waitForTimeout(700);
}

async function closeDialog(page: Page): Promise<void> {
  await labelDialog(page.locator('home-keeper-panel').first())
    .locator('[data-label-close]')
    .click();
  await expect(labelDialog(page.locator('home-keeper-panel').first())).toHaveCount(0);
}

async function listShots(page: Page, phone: boolean): Promise<string> {
  await openPanel(page);
  const panel = page.locator('home-keeper-panel').first();
  await gotoTab(panel, 'appliances');
  await expect(panel.locator('#labels-btn')).toBeVisible();
  await page.waitForTimeout(400);
  await docShot(page, phone ? '79f-panel-mobile-qr-labels-button' : '79-panel-qr-labels-button');

  await page.evaluate(() => {
    const w = window as unknown as { __hkPrints: string[] };
    w.__hkPrints = [];
    new MutationObserver((records) => {
      for (const r of records) {
        r.addedNodes.forEach((node) => {
          if (node instanceof HTMLIFrameElement && node.id === 'hk-label-print') {
            w.__hkPrints.push(node.srcdoc);
          }
        });
      }
    }).observe(document.body, { childList: true });
  });
  await panel.locator('#labels-btn').click();
  const dialog = labelDialog(panel);
  await dialog.locator(`[data-label-pick="${ASSET.waterHeater}"]`).check();
  await dialog.locator(`[data-label-pick="${ASSET.shades}"]`).check();
  await dialog.locator('[data-label-with-tasks]').check();
  // Checking a row scrolls the dialog to it. Start the shot at the top of the list.
  await dialog.locator('.hk-label-list-head').scrollIntoViewIfNeeded();
  await settled(page, dialog);
  await docShot(page, phone ? '79g-panel-mobile-qr-labels-picker' : '79b-panel-qr-labels-picker');
  await dialog.locator('[data-label-print]').click();
  await expect
    .poll(() => page.evaluate(() => (window as unknown as { __hkPrints: string[] }).__hkPrints.length))
    .toBe(1);
  const html = await page.evaluate(() => (window as unknown as { __hkPrints: string[] }).__hkPrints[0]);
  await closeDialog(page);
  return html;
}

async function applianceShot(page: Page, phone: boolean): Promise<void> {
  await openPanel(page);
  const panel = page.locator('home-keeper-panel').first();
  const dialog = labelDialog(panel);
  // The page before this one can still finish a navigation, which reloads the panel
  // and closes the dialog. So open the page and the dialog again until the shot holds.
  await expect(async () => {
    if (!(await panel.locator('.d-label').isVisible())) {
      await openAppliance(page, ASSET.waterHeater);
    }
    await expect(panel.locator('.d-label')).toBeVisible({ timeout: 5_000 });
    await page.mouse.move(0, 0);
    await page.waitForTimeout(400);
    await docShot(
      page,
      phone ? '79k-panel-mobile-qr-label-detail-button' : '79j-panel-qr-label-detail-button',
      { element: panel.locator('.hk-asset-head').first() },
    );
    await panel.locator('.d-label').click({ timeout: 5_000 });
    await expect(dialog.locator('.hk-label-qr svg')).toBeVisible({ timeout: 5_000 });
    await settled(page, dialog);
    await docShot(
      page,
      phone ? '79h-panel-mobile-qr-label-appliance' : '79c-panel-qr-label-appliance',
    );
    await expect(dialog.locator('[data-label-close]')).toBeVisible({ timeout: 1_000 });
  }).toPass({ timeout: 45_000 });
  await closeDialog(page);
}

async function taskShot(page: Page, phone: boolean): Promise<void> {
  await openPanel(page);
  const panel = page.locator('home-keeper-panel').first();
  const dialog = labelDialog(panel);
  await expect(async () => {
    if (!(await panel.locator('.d-label').isVisible())) {
      await panel
        .locator(`.detail-open[data-detail-id="${TASK.waterFilter}"]`)
        .click({ timeout: 5_000 });
    }
    await panel.locator('.d-label').click({ timeout: 5_000 });
    await expect(dialog.locator('.hk-label-qr svg')).toBeVisible({ timeout: 5_000 });
    await settled(page, dialog);
    await docShot(page, phone ? '79i-panel-mobile-qr-label-task' : '79d-panel-qr-label-task');
    await expect(dialog.locator('[data-label-close]')).toBeVisible({ timeout: 1_000 });
  }).toPass({ timeout: 45_000 });
  await closeDialog(page);
}

/** The appliance label dialog with a label roll picked. Returns the print document. */
async function rollShot(page: Page, phone: boolean): Promise<string> {
  await openPanel(page);
  const panel = page.locator('home-keeper-panel').first();
  const dialog = labelDialog(panel);
  await page.evaluate(() => {
    const w = window as unknown as { __hkPrints: string[] };
    w.__hkPrints = [];
    new MutationObserver((records) => {
      for (const r of records) {
        r.addedNodes.forEach((node) => {
          if (node instanceof HTMLIFrameElement && node.id === 'hk-label-print') {
            w.__hkPrints.push(node.srcdoc);
          }
        });
      }
    }).observe(document.body, { childList: true });
  });
  await expect(async () => {
    if (!(await panel.locator('.d-label').isVisible())) {
      await openAppliance(page, ASSET.waterHeater);
    }
    await panel.locator('.d-label').click({ timeout: 5_000 });
    await dialog.locator('[data-label-paper]').selectOption('roll_50x30', { timeout: 5_000 });
    await expect(dialog.locator('[data-label-rotate-field]')).toBeVisible({ timeout: 5_000 });
    await settled(page, dialog);
    await docShot(page, phone ? '79n-panel-mobile-qr-label-roll' : '79l-panel-qr-label-roll');
    await expect(dialog.locator('[data-label-close]')).toBeVisible({ timeout: 1_000 });
  }).toPass({ timeout: 45_000 });
  await dialog.locator('[data-label-print]').click();
  await expect
    .poll(() => page.evaluate(() => (window as unknown as { __hkPrints: string[] }).__hkPrints.length))
    .toBe(1);
  const html = await page.evaluate(() => (window as unknown as { __hkPrints: string[] }).__hkPrints[0]);
  await closeDialog(page);
  await page.evaluate(() => localStorage.removeItem('home-keeper.labels'));
  return html;
}

/** The task picker with the Overdue filter of the task list on. */
async function taskPickerShot(page: Page, phone: boolean): Promise<void> {
  await openPanel(page);
  const panel = page.locator('home-keeper-panel').first();
  await gotoTab(panel, 'tasks');
  // A phone folds the filter controls and Print labels behind Filters (#488).
  await openListFilters(panel);
  const overdue = panel.locator('.hk-seg[data-seg="filter"] .hk-seg-btn[data-seg-val="overdue"]');
  if (await overdue.isVisible()) await overdue.click();
  else await panel.locator('select[data-seg-select="filter"]').selectOption('overdue');
  await expect(panel.locator('#labels-btn')).toBeVisible();
  await panel.locator('#labels-btn').click();
  const dialog = labelDialog(panel);
  await expect(dialog.locator('[data-label-pick]').first()).toBeVisible();
  await settled(page, dialog);
  await docShot(
    page,
    phone ? '79p-panel-mobile-qr-labels-task-picker' : '79o-panel-qr-labels-task-picker',
  );
  await closeDialog(page);
  if (await overdue.isVisible()) {
    await panel.locator('.hk-seg[data-seg="filter"] .hk-seg-btn[data-seg-val="all"]').click();
  } else {
    await panel.locator('select[data-seg-select="filter"]').selectOption('all');
  }
}

/** The label dialog of an appliance whose make is 1 long word. */
async function longWordShot(page: Page, assetId: string, phone: boolean): Promise<void> {
  await openPanel(page);
  const panel = page.locator('home-keeper-panel').first();
  const dialog = labelDialog(panel);
  await expect(async () => {
    if (!(await panel.locator('.d-label').isVisible())) await openAppliance(page, assetId);
    await panel.locator('.d-label').click({ timeout: 5_000 });
    await expect(dialog.locator('.hk-label-qr svg')).toBeVisible({ timeout: 5_000 });
    await settled(page, dialog);
    await docShot(
      page,
      phone ? '79r-panel-mobile-qr-label-long-word' : '79q-panel-qr-label-long-word',
    );
  }).toPass({ timeout: 45_000 });
  await closeDialog(page);
}

test('capture QR code labels', async ({ page, context }) => {
  await page.setViewportSize({ width: DESKTOP.width, height: 900 });
  await page.evaluate(() => localStorage.removeItem('home-keeper.labels')).catch(() => {});
  const sheet = await listShots(page, false);
  await applianceShot(page, false);
  await taskShot(page, false);

  // 79e. The sheet, as the browser prints it: page 1 of the document, at 96 dpi.
  const sheetPage = await context.newPage();
  await sheetPage.setViewportSize({ width: 820, height: 1130 });
  await sheetPage.setContent(sheet);
  await expect(sheetPage.locator('.label').first()).toBeVisible();
  await docShot(sheetPage, '79e-panel-qr-label-sheet', {
    element: sheetPage.locator('.page').first(),
  });
  await sheetPage.close();

  const roll = await rollShot(page, false);
  // 79m. 1 roll label at 4 times its print size, so the shot is readable.
  const rollPage = await context.newPage();
  await rollPage.setViewportSize({ width: 800, height: 520 });
  await rollPage.setContent(roll);
  await rollPage.addStyleTag({ content: 'body{zoom:4;background:#ddd}.page{background:#fff}' });
  await expect(rollPage.locator('.label').first()).toBeVisible();
  await docShot(rollPage, '79m-panel-qr-label-roll-page', {
    element: rollPage.locator('.page').first(),
  });
  await rollPage.close();

  await taskPickerShot(page, false);
  await callService('home_keeper', 'add_asset', {
    name: 'QR capture heat pump',
    manufacturer: 'WärmepumpenherstellerHeizungstechnikGmbH',
    model: 'WPL-25-ACS-classic-2026',
  });
  const assets = (await callService('home_keeper', 'list_assets', {}, true)).assets as Array<{
    id: string;
    name: string;
  }>;
  const longId = assets.find((a) => a.name === 'QR capture heat pump')!.id;
  try {
    await longWordShot(page, longId, false);

    // 79s. 2 pages of the 30 × 15 mm roll: each page shows only the rows that fit.
    await openPanel(page);
    const panel = page.locator('home-keeper-panel').first();
    await gotoTab(panel, 'appliances');
    await page.evaluate(() => {
      const w = window as unknown as { __hkPrints: string[] };
      w.__hkPrints = [];
      new MutationObserver((records) => {
        for (const r of records) {
          r.addedNodes.forEach((node) => {
            if (node instanceof HTMLIFrameElement && node.id === 'hk-label-print') {
              w.__hkPrints.push(node.srcdoc);
            }
          });
        }
      }).observe(document.body, { childList: true });
    });
    await panel.locator('#labels-btn').click();
    const dialog = labelDialog(panel);
    await dialog.locator(`[data-label-pick="${ASSET.waterHeater}"]`).check();
    await dialog.locator(`[data-label-pick="${longId}"]`).check();
    await dialog.locator('[data-label-paper]').selectOption('roll_30x15');
    await dialog.locator('[data-label-print]').click();
    await expect
      .poll(() => page.evaluate(() => (window as unknown as { __hkPrints: string[] }).__hkPrints.length))
      .toBe(1);
    const small = await page.evaluate(
      () => (window as unknown as { __hkPrints: string[] }).__hkPrints[0],
    );
    await closeDialog(page);
    await page.evaluate(() => localStorage.removeItem('home-keeper.labels'));
    const smallPage = await context.newPage();
    await smallPage.setViewportSize({ width: 820, height: 740 });
    await smallPage.setContent(small);
    await smallPage.addStyleTag({
      content: 'body{zoom:6;background:#ddd;padding:2px}.page{background:#fff;margin:2px}',
    });
    await expect(smallPage.locator('.row').first()).toBeVisible();
    await docShot(smallPage, '79s-panel-qr-label-roll-30x15');
    await smallPage.close();

    await page.setViewportSize(PHONE);
    await taskPickerShot(page, true);
    await longWordShot(page, longId, true);
    await page.setViewportSize({ width: DESKTOP.width, height: 900 });
  } finally {
    await callService('home_keeper', 'delete_asset', { asset_id: longId });
  }

  await page.setViewportSize(PHONE);
  await listShots(page, true);
  await applianceShot(page, true);
  await taskShot(page, true);
  await rollShot(page, true);
  await page.setViewportSize(DESKTOP);
});

/** The appliance dialog with a 24 × 24 mm roll and the text below the code. */
async function squareShot(page: Page, phone: boolean): Promise<string> {
  await openPanel(page);
  const panel = page.locator('home-keeper-panel').first();
  const dialog = labelDialog(panel);
  await page.evaluate(() => {
    localStorage.setItem(
      'home-keeper.labels',
      JSON.stringify({ paper: 'roll_custom', customW: 24, customH: 24, textPos: 'below' }),
    );
    const w = window as unknown as { __hkPrints: string[] };
    w.__hkPrints = [];
    new MutationObserver((records) => {
      for (const r of records) {
        r.addedNodes.forEach((node) => {
          if (node instanceof HTMLIFrameElement && node.id === 'hk-label-print') {
            w.__hkPrints.push(node.srcdoc);
          }
        });
      }
    }).observe(document.body, { childList: true });
  });
  await expect(async () => {
    if (!(await panel.locator('.d-label').isVisible())) {
      await openAppliance(page, ASSET.waterHeater);
    }
    await panel.locator('.d-label').click({ timeout: 5_000 });
    await expect(dialog.locator('[data-label-preview]')).toHaveAttribute('data-fit', 'below', {
      timeout: 5_000,
    });
    await settled(page, dialog);
    await dialog.locator('[data-label-text-pos]').scrollIntoViewIfNeeded();
    await docShot(page, phone ? '79u-panel-mobile-qr-label-square' : '79t-panel-qr-label-square');
  }).toPass({ timeout: 45_000 });
  await dialog.locator('[data-label-print]').click();
  await expect
    .poll(() => page.evaluate(() => (window as unknown as { __hkPrints: string[] }).__hkPrints.length))
    .toBe(1);
  const html = await page.evaluate(() => (window as unknown as { __hkPrints: string[] }).__hkPrints[0]);
  await closeDialog(page);
  await page.evaluate(() => localStorage.removeItem('home-keeper.labels'));
  return html;
}

test('capture the label text position and the base address', async ({ page, context }) => {
  await page.setViewportSize({ width: DESKTOP.width, height: 900 });
  const square = await squareShot(page, false);
  // 79v. The 24 × 24 mm label at 8 times its print size.
  const squarePage = await context.newPage();
  await squarePage.setViewportSize({ width: 760, height: 760 });
  await squarePage.setContent(square);
  await squarePage.addStyleTag({ content: 'body{zoom:8;background:#ddd;padding:1px}.page{background:#fff}' });
  await expect(squarePage.locator('.text.below')).toBeVisible();
  await docShot(squarePage, '79v-panel-qr-label-square-page', {
    element: squarePage.locator('.page').first(),
  });
  await squarePage.close();
  await page.setViewportSize(PHONE);
  await squareShot(page, true);
  await page.setViewportSize(DESKTOP);
});

test.describe('in a Home Assistant app', () => {
  test.use({ userAgent: 'Mozilla/5.0 (Linux; Android 14) Chrome/130.0 Home Assistant/2025.4.1' });

  test('capture the app warning', async ({ page }) => {
    for (const phone of [false, true]) {
      await page.setViewportSize(phone ? PHONE : { width: DESKTOP.width, height: 900 });
      await openPanel(page);
      const panel = page.locator('home-keeper-panel').first();
      const dialog = labelDialog(panel);
      await expect(async () => {
        if (!(await panel.locator('.d-label').isVisible())) {
          await openAppliance(page, ASSET.waterHeater);
        }
        await panel.locator('.d-label').click({ timeout: 5_000 });
        await expect(dialog.locator('[data-label-app-warning]')).toBeVisible({ timeout: 5_000 });
        await settled(page, dialog);
        await dialog.locator('[data-label-app-warning]').scrollIntoViewIfNeeded();
        await docShot(page, phone ? '79x-panel-mobile-qr-label-app' : '79w-panel-qr-label-app');
      }).toPass({ timeout: 45_000 });
      await closeDialog(page);
    }
  });
});
