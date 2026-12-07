/**
 * One-off screenshot capture for the rewritten help texts. Not part of the e2e suite
 * (the filename is not *.spec.ts). Run from tests/e2e:
 *   SHOT_DIR=../../docs/images npx playwright test \
 *     --config=screenshots-help-text.config.ts
 *
 * Desktop and phone: the task form for a sensor task, and the Problem sensors and
 * General sections of Settings.
 */
import { expect, test, type Locator, type Page } from "@playwright/test";
import { docShot, drawerFrame } from "./shots";
import { openPanel, openSettingsSection } from "./tests/helpers";
import { PHONE } from "./viewports";

async function chooseHaSelect(select: Locator, label: RegExp): Promise<void> {
  await select.click();
  await select.page().getByRole("menuitem", { name: label }).first().click();
}

async function sensorForm(
  page: Page,
  panel: Locator,
  phone: boolean,
): Promise<void> {
  await openPanel(page);
  await panel.locator("#add-btn").click();
  await expect(panel.locator("#hk-form")).toBeVisible();
  const form = panel.locator("#hk-task-form");
  await form
    .locator("ha-selector-text")
    .first()
    .locator("input, textarea")
    .fill("Fill the water tank");
  await chooseHaSelect(form.locator("ha-select").first(), /Based on a sensor/);
  await expect(form.locator("ha-selector-entity").first()).toBeVisible();
  await page.waitForTimeout(600);
  const name = phone ? "help-text-mobile-sensor-form" : "help-text-sensor-form";
  await docShot(
    page,
    name,
    phone ? { fullPage: true } : await drawerFrame(page),
  );
}

async function settingsShots(
  page: Page,
  panel: Locator,
  phone: boolean,
): Promise<void> {
  const pre = phone ? "help-text-mobile-" : "help-text-";
  for (const section of ["problem", "general"] as const) {
    await openPanel(page);
    await openSettingsSection(panel, section);
    await expect(panel.locator(".hk-settings-layout")).toBeVisible();
    await page.waitForTimeout(600);
    await docShot(page, `${pre}settings-${section}`, { fullPage: true });
  }
}

test("capture the rewritten help texts", async ({ page }) => {
  test.setTimeout(240_000);
  await openPanel(page);
  const panel = page.locator("home-keeper-panel").first();
  await sensorForm(page, panel, false);
  await settingsShots(page, panel, false);
  await page.setViewportSize(PHONE);
  await sensorForm(page, panel, true);
  await settingsShots(page, panel, true);
});
