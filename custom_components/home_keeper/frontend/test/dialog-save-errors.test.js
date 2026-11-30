import { afterEach, beforeAll, describe, expect, it } from 'vitest';
import { definePanelStubs, makeHass, mountPanel, waitFor } from './panel-harness.js';
import { openCompletionDialog, openMoveCompletion } from '../src/panel-dialogs.ts';
import { openDeclarativeForm } from '../src/panel-declarative.ts';

/**
 * A failed save in a dialog shows inline next to the button AND in a toast
 * (`frontend.md`, Forms). The toast is what a screen reader hears and what stays
 * after the dialog closes. Each dialog gets its own case.
 */

beforeAll(definePanelStubs);

afterEach(() => {
  document.body.innerHTML = '';
});

const TS = '2026-09-01T10:00:00+00:00';
const task = {
  id: 'A',
  name: 'Change filter',
  recurrence_type: 'floating',
  interval: 3,
  unit: 'months',
  enabled: true,
  completions: [{ ts: TS }],
};

const settle = () => new Promise((r) => setTimeout(r, 40));

/** A panel whose write for each type in *failing* is refused with *message*. */
async function mountFailing(failing, message = 'Save refused: no such task') {
  const hass = makeHass({ tasks: [task] });
  const base = hass.callWS;
  hass.callWS = (msg) =>
    failing.includes(msg.type) ? Promise.reject({ message }) : base(msg);
  const { panel } = await mountPanel('/tasks', hass);
  const toasts = [];
  panel.addEventListener('hass-notification', (e) => toasts.push(e.detail.message));
  return { panel, toasts, message };
}

const dialogAlert = (panel) => panel.shadowRoot.querySelector('#hk-dialog-host ha-alert');

// First in the file: the loader caches its promise for the module, so a later dialog
// would not mount a probe again.
describe('the picture-upload probe', () => {
  it('sits on the panel element and survives a render while it loads', async () => {
    const { panel } = await mountFailing([]);
    openCompletionDialog(panel, task);
    const probe = await waitFor(() => panel.querySelector(':scope > ha-selector'));
    expect(probe, 'the probe is a child of the panel element').toBeTruthy();
    // `_render` replaces the shadow tree. The probe must not be inside it.
    panel._render();
    expect(panel.querySelector(':scope > ha-selector')).toBe(probe);
    expect(panel.shadowRoot.querySelector('ha-selector[hidden]')).toBeNull();
  });
});

describe('a failed save in a dialog shows inline and in a toast', () => {
  it('completion dialog: log a new completion', async () => {
    const { panel, toasts, message } = await mountFailing(['home_keeper/complete_task']);
    openCompletionDialog(panel, task);
    const save = await waitFor(() =>
      panel.shadowRoot.querySelector('#hk-dialog-host [slot="primaryAction"]'),
    );
    save.click();
    await waitFor(() => dialogAlert(panel));
    expect(dialogAlert(panel).textContent).toBe(message);
    expect(toasts).toEqual([message]);
  });

  it('completion dialog: edit a recorded completion', async () => {
    const { panel, toasts, message } = await mountFailing(['home_keeper/update_completion']);
    const { openCompletionEdit } = await import('../src/panel-dialogs.ts');
    openCompletionEdit(panel, task, task.completions[0]);
    const save = await waitFor(() =>
      panel.shadowRoot.querySelector('#hk-dialog-host [slot="primaryAction"]'),
    );
    save.click();
    await waitFor(() => dialogAlert(panel));
    expect(dialogAlert(panel).textContent).toBe(message);
    expect(toasts).toEqual([message]);
  });

  it('move-date dialog', async () => {
    const { panel, toasts, message } = await mountFailing(['home_keeper/move_completion']);
    openMoveCompletion(panel, task, TS);
    panel._moveCompletion.newTs = '2026-09-02T10:00:00+00:00';
    const save = await waitFor(() =>
      panel.shadowRoot.querySelector('#hk-dialog-host [slot="primaryAction"]'),
    );
    save.click();
    await waitFor(() => dialogAlert(panel));
    expect(dialogAlert(panel).textContent).toBe(message);
    expect(toasts).toEqual([message]);
  });

  it('companion dialog', async () => {
    const { panel, toasts, message } = await mountFailing([
      'home_keeper/add_declarative_companion',
    ]);
    await openDeclarativeForm(panel, null);
    const save = await waitFor(() => panel.shadowRoot.querySelector('#hk-dialog-host .hk-decl-save'));
    save.click();
    await waitFor(() => dialogAlert(panel));
    expect(dialogAlert(panel).textContent).toBe(message);
    expect(toasts).toEqual([message]);
  });

  it('shows no toast and no alert after a save that works', async () => {
    const { panel, toasts } = await mountFailing([]);
    openCompletionDialog(panel, task);
    const save = await waitFor(() =>
      panel.shadowRoot.querySelector('#hk-dialog-host [slot="primaryAction"]'),
    );
    save.click();
    await settle();
    expect(toasts).toEqual([]);
    expect(dialogAlert(panel)).toBeNull();
  });
});
