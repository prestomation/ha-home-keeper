/**
 * A real bundle import in which 1 file does not arrive, at desktop and phone width. The
 * bundle holds a manual that is not a PDF.
 *
 * Run from tests/e2e:
 *   SHOT_DIR=../../docs/images \
 *     npx playwright test --config=screenshots-import-incomplete.config.ts
 */
import { execFileSync } from 'node:child_process';
import * as fs from 'node:fs';
import * as path from 'node:path';
import { expect, test } from '@playwright/test';
import { docShot } from './shots';
import { callService, openPanel, openSettingsSection } from './tests/helpers';
import { PHONE } from './viewports';

const APPLIANCE = '0b0e3b1a-0000-4000-8000-0000000007e1';
const DOCUMENT = `
home_keeper: {format: 1}
appliances:
  - {id: ${APPLIANCE}, name: Pool pump, kind: virtual}
files:
  - path: files/home_keeper/manual.pdf
    kind: document
    appliance: ${APPLIANCE}
    id: 0b0e3b1a-0000-4000-8000-0000000007e2
    name: Pump manual
`;

test('capture an import that did not store all the files', async ({ page }) => {
  const dir = fs.mkdtempSync('/tmp/hk-incomplete-');
  const files = path.join(dir, 'files', 'home_keeper');
  fs.mkdirSync(files, { recursive: true });
  fs.writeFileSync(path.join(dir, 'home_keeper.yaml'), DOCUMENT);
  fs.writeFileSync(path.join(files, 'manual.pdf'), 'This is not a PDF.');
  const zip = path.join(dir, 'pool.zip');
  execFileSync('python3', ['-m', 'zipfile', '-c', zip, 'home_keeper.yaml', 'files'], { cwd: dir });
  const panel = page.locator('home-keeper-panel').first();
  const importIt = async () => {
    await openPanel(page);
    await openSettingsSection(panel, 'transfer');
    const [chooser] = await Promise.all([
      page.waitForEvent('filechooser'),
      panel.locator('#transfer-pick').click(),
    ]);
    await chooser.setFiles(zip);
    await panel.locator('#transfer-preview').click();
    await panel.locator('#transfer-import').click();
    await page.locator('.hk-confirm-scrim ha-button[data-hk-weight="danger-primary"]').click();
    const alert = panel.locator('.hk-transfer-report ha-alert[alert-type="warning"]');
    await expect(alert).toContainText('The import is not complete.');
    // The panel loads its lists again after an import, and that draws the report again.
    await page.waitForTimeout(2000);
    const row = panel.locator('tr[data-part="files"]');
    await row.evaluate((el) => el.scrollIntoView({ block: 'center' }));
    await page.mouse.move(0, 0);
    await page.waitForTimeout(700);
  };
  try {
    await importIt();
    await docShot(page, '60l-panel-transfer-incomplete', { element: panel.locator('#hk-transfer') });
    await page.setViewportSize(PHONE);
    await importIt();
    await docShot(page, '60m-panel-mobile-transfer-incomplete');
  } finally {
    fs.rmSync(dir, { recursive: true });
    // No appliance is there if the capture failed before the import.
    await callService('home_keeper', 'delete_asset', { asset_id: APPLIANCE }).catch(() => {});
  }
});
