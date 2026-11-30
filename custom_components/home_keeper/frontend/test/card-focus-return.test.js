import { afterEach, beforeAll, describe, expect, it } from 'vitest';
import { HomeKeeperCard } from '../src/card.ts';

/**
 * The keyboard stays on the Done button of a card row (a11y).
 *
 * After the confirmation closes with Escape, and after a plain Done, the card draws
 * its rows again. The Done button that had the keyboard is a new element then. The
 * panel gives the keyboard back to it. So must the card. A Home Assistant icon button
 * takes the keyboard only once its inner button has rendered, so `ready` below models
 * that delay: a `focus()` call in the same task as the render does nothing.
 */

beforeAll(() => {
  for (const tag of ['ha-card', 'ha-form', 'ha-button', 'ha-assist-chip', 'ha-alert', 'ha-spinner', 'ha-icon', 'ha-dialog']) {
    if (!customElements.get(tag)) customElements.define(tag, class extends HTMLElement {});
  }
  customElements.define(
    'ha-icon-button',
    class extends HTMLElement {
      ready = false;
      connectedCallback() {
        this.tabIndex = -1;
        void Promise.resolve().then(() => (this.ready = true));
      }
      focus(opts) {
        if (this.ready) super.focus(opts);
      }
    },
  );
  if (!customElements.get('home-keeper-card')) customElements.define('home-keeper-card', HomeKeeperCard);
});

afterEach(() => {
  document.body.innerHTML = '';
});

const TASK = {
  id: 't1',
  name: 'Replace battery: Front door sensor',
  recurrence_type: 'floating',
  interval: 1,
  unit: 'months',
  next_due: new Date(Date.now() + 86_400_000).toISOString(),
  completions: [],
  managed_by: { completion_prompt: 'Has the battery changed?' },
};

const wait = (ms) => new Promise((r) => setTimeout(r, ms));
async function until(fn, timeout = 2000) {
  const end = Date.now() + timeout;
  while (Date.now() < end) {
    const v = fn();
    if (v) return v;
    await wait(10);
  }
  return null;
}

async function mount() {
  const card = document.createElement('home-keeper-card');
  card.setConfig({ type: 'custom:home-keeper-card' });
  document.body.appendChild(card);
  card.hass = {
    language: 'en',
    callWS: async (msg) => {
      if (msg.type === 'home_keeper/get_tasks') return { tasks: [TASK] };
      if (msg.type === 'home_keeper/complete_task') return { task: TASK };
      return {};
    },
  };
  const done = await until(() => card.shadowRoot?.querySelector('.hk-done[data-id="t1"]'));
  await until(() => done.ready);
  return card;
}

const doneButton = (card) => card.shadowRoot.querySelector('.hk-done[data-id="t1"]');
const onDone = (card) => card.shadowRoot.activeElement?.matches('.hk-done[data-id="t1"]');

describe('the card returns the keyboard to the Done button', () => {
  it('after the confirmation closes with Escape', async () => {
    const card = await mount();
    const first = doneButton(card);
    first.focus();
    first.click();
    expect(document.querySelector('.hk-confirm-scrim')).toBeTruthy();
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
    expect(document.querySelector('.hk-confirm-scrim')).toBeNull();
    expect(doneButton(card)).not.toBe(first);
    expect(await until(() => onDone(card)), 'focus is on the new Done button').toBeTruthy();
  });

  it('after the confirmation closes with Cancel', async () => {
    const card = await mount();
    doneButton(card).focus();
    doneButton(card).click();
    [...document.querySelectorAll('.hk-confirm-scrim ha-button')].find((b) => b.textContent === 'Cancel').click();
    expect(await until(() => onDone(card))).toBeTruthy();
  });

  it('after a plain Done that draws the rows again', async () => {
    const card = await mount();
    doneButton(card).focus();
    doneButton(card).click();
    [...document.querySelectorAll('.hk-confirm-scrim ha-button')].find((b) => b.textContent === 'Done').click();
    await wait(60);
    expect(await until(() => onDone(card))).toBeTruthy();
  });
});
