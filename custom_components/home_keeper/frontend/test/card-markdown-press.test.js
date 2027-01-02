// The notes upgrade when Home Assistant loads its Markdown element. That redraw waits for
// the release of a press too (press-hold.ts).
import { beforeAll, expect, it, vi } from 'vitest';
import { HomeKeeperCard } from '../src/card.ts';

beforeAll(() => {
  for (const tag of ['ha-card', 'ha-icon-button', 'ha-alert', 'ha-spinner', 'ha-icon', 'ha-dialog']) {
    if (!customElements.get(tag)) customElements.define(tag, class extends HTMLElement {});
  }
  customElements.define('home-keeper-card', HomeKeeperCard);
});

it('a tap on a row is kept while the Markdown element loads', async () => {
  let loaded;
  window.loadCardHelpers = () => new Promise((resolve) => (loaded = resolve));
  const card = document.createElement('home-keeper-card');
  card.setConfig({ type: 'custom:home-keeper-card', show_notes: true });
  document.body.appendChild(card);
  const task = {
    id: 't1',
    name: 'Clean',
    notes: 'Read **this**',
    recurrence_type: 'floating',
    interval: 1,
    unit: 'months',
    next_due: new Date(Date.now() + 86_400_000).toISOString(),
    completions: [],
  };
  card.hass = {
    language: 'en',
    user: { is_admin: true },
    devices: {},
    areas: {},
    labels: {},
    callWS: async (msg) => (msg.type === 'home_keeper/get_assets' ? { assets: [] } : { tasks: [task] }),
  };
  const notes = () => card.shadowRoot.querySelector('.hk-notes ha-markdown');
  const row = await vi.waitFor(() => {
    const el = card.shadowRoot.querySelector('.hk-row');
    expect(el).toBeTruthy();
    expect(loaded).toBeTruthy();
    return el;
  });
  expect(notes()).toBeNull();

  row.dispatchEvent(new MouseEvent('pointerdown', { bubbles: true, composed: true }));
  customElements.define('ha-markdown', class extends HTMLElement {});
  loaded({});
  await new Promise((r) => setTimeout(r, 30));
  expect(row.isConnected).toBe(true);

  window.dispatchEvent(new MouseEvent('pointerup'));
  await vi.waitFor(() => expect(notes()).toBeTruthy());
  card.remove();
});
