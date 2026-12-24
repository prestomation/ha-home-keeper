import { test, expect, type Page } from "@playwright/test";
import {
  callService,
  createTask,
  deleteTask,
  trackPanelErrors,
} from "./helpers";

/**
 * A move to another page closes the open delete question (Bombadil
 * `focusSurvivesOverlayClose`, phone width). Back while the question was open left the
 * scrim over the next page: its button acted on a record of the page before, and the
 * keyboard went to the body when it closed. Now the move closes it, deletes nothing,
 * and the keyboard goes to the start of the new page.
 */
test.describe(
  "Home Keeper panel — a route change closes the delete question",
  { tag: "@responsive" },
  () => {
    const ids: string[] = [];

    test.afterEach(async () => {
      for (const id of ids.splice(0)) await deleteTask(id);
    });

    /** An in-panel move with no page load, as a link or Back does. */
    async function moveTo(page: Page, path: string): Promise<void> {
      await page.evaluate((p) => {
        window.history.pushState(null, "", p);
        window.dispatchEvent(
          new CustomEvent("location-changed", { detail: { replace: false } }),
        );
      }, path);
    }

    /** The tag of the element that has the keyboard, through the shadow roots. */
    async function keyboardAt(page: Page): Promise<string> {
      return page.evaluate(() => {
        let at: Element | null = document.activeElement;
        while (at?.shadowRoot?.activeElement) at = at.shadowRoot.activeElement;
        return at ? at.tagName : "NONE";
      });
    }

    test("Back with the question open keeps the entry and the keyboard", async ({
      page,
    }) => {
      const errors = trackPanelErrors(page);
      const first = await createTask({
        name: "E2E route oil",
        interval: 90,
        unit: "days",
      });
      const second = await createTask({
        name: "E2E route tires",
        interval: 90,
        unit: "days",
      });
      ids.push(first, second);
      await callService("home_keeper", "complete_task", {
        task_id: first,
        note: "Route note",
      });

      await page.goto(`/home-keeper/tasks/${second}`, {
        waitUntil: "domcontentloaded",
      });
      const panel = page.locator("home-keeper-panel").first();
      await expect(panel.locator("#back-btn")).toBeVisible({ timeout: 45_000 });
      await moveTo(page, `/home-keeper/tasks/${first}/history`);
      await expect(panel.locator(".hk-hist-list li")).toHaveCount(1, {
        timeout: 15_000,
      });

      await panel.locator(".hk-hist-del").click();
      const scrim = page.locator(".hk-confirm-scrim");
      await expect(scrim).toBeVisible();

      await page.goBack();
      await expect(page).toHaveURL(new RegExp(`/home-keeper/tasks/${second}$`));
      await expect(scrim).toHaveCount(0);
      await expect
        .poll(() => keyboardAt(page), { timeout: 1_000 })
        .not.toMatch(/^(BODY|HTML|HOME-ASSISTANT|NONE)$/);

      // Nothing was deleted: the entry of the first task is still there.
      await moveTo(page, `/home-keeper/tasks/${first}/history`);
      await expect(panel.locator(".hk-hist-list li")).toHaveCount(1, {
        timeout: 15_000,
      });
      expect(errors, `panel errors:\n${errors.join("\n")}`).toHaveLength(0);
    });
  },
);
