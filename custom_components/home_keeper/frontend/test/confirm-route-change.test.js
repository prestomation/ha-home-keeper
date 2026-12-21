import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";
import {
  definePanelStubs,
  makeHass,
  mountPanel,
  waitFor,
} from "./panel-harness.js";
import { confirmDestructive } from "../src/panel-dialogs.ts";

/**
 * A move to a different page closes the confirmation of the page before it.
 *
 * Found by the nightly Bombadil run (`focusSurvivesOverlayClose`, phone width): Back
 * while "Remove photo" asked kept the scrim over the next task. The keyboard then went
 * to the body when the scrim closed, and the button acted on the task that was gone.
 */

beforeAll(() => {
  // Home Assistant's button and active tab take focus; the bare stubs do not. The
  // bottom bar is hidden at the width of jsdom, so it cannot take the keyboard here.
  customElements.define(
    "ha-button",
    class extends HTMLElement {
      connectedCallback() {
        this.tabIndex = 0;
      }
    },
  );
  customElements.define(
    "ha-tab-group-tab",
    class extends HTMLElement {
      connectedCallback() {
        this.tabIndex = this.hasAttribute("active") ? 0 : -1;
      }
    },
  );
  definePanelStubs();
});

afterEach(() => {
  document.body.innerHTML = "";
  localStorage.clear();
  vi.restoreAllMocks();
});

const tasks = [
  {
    id: "A",
    name: "Change filter",
    recurrence_type: "floating",
    interval: 3,
    unit: "months",
    enabled: true,
  },
  {
    id: "B",
    name: "Clean drain",
    recurrence_type: "floating",
    interval: 1,
    unit: "months",
    enabled: true,
  },
];

/** Mount on the list, then open task *id*, as a deep link does. */
async function onTask(id) {
  const { panel } = await mountPanel("/tasks", makeHass({ tasks }));
  panel.route = { prefix: "/home-keeper", path: `/tasks/${id}` };
  return panel;
}

const scrim = () => document.querySelector(".hk-confirm-scrim");

describe("a route change closes the open confirmation", () => {
  it("removes the scrim, does not confirm, and gives the keyboard to Back", async () => {
    const panel = await onTask("A");
    const onConfirm = vi.fn();
    confirmDestructive(panel, { title: "Remove photo?", onConfirm });
    expect(scrim(), "the confirmation should open").toBeTruthy();
    expect(panel._isOpen("confirm")).toBe(true);

    // Back, as Home Assistant sends it: a new route on the panel element.
    panel.route = { prefix: "/home-keeper", path: "/tasks/B" };

    expect(scrim(), "the scrim of task A must not stay over task B").toBeNull();
    expect(panel._isOpen("confirm")).toBe(false);
    expect(panel._confirmHandle).toBeNull();
    expect(onConfirm).not.toHaveBeenCalled();
    const back = await waitFor(
      () => panel.shadowRoot.activeElement?.id === "back-btn",
    );
    expect(back, "the keyboard should land on the Back button of task B").toBe(
      true,
    );
  });

  it("gives the keyboard to the tab of the view on a page with no Back button", async () => {
    const panel = await onTask("A");
    confirmDestructive(panel, { title: "Remove photo?", onConfirm: () => {} });
    panel.route = { prefix: "/home-keeper", path: "/appliances" };
    expect(scrim()).toBeNull();
    const tab = await waitFor(
      () => panel.shadowRoot.activeElement?.id === "tab-appliances",
    );
    expect(tab, "the keyboard should land on the Appliances tab").toBe(true);
  });

  it("keeps the confirmation when the route does not change", async () => {
    const panel = await onTask("A");
    confirmDestructive(panel, { title: "Remove photo?", onConfirm: () => {} });
    panel.route = { prefix: "/home-keeper", path: "/tasks/A" };
    expect(scrim()).toBeTruthy();
    expect(panel._isOpen("confirm")).toBe(true);
  });
});
