// The New task form of the card follows the same state rule as the form of the panel:
// "is not" starts from the present state, and a typed name becomes the raw state.
import { beforeAll, expect, it } from 'vitest';
import { HomeKeeperCard } from '../src/card.ts';
import { waitFor } from './panel-harness.js';

beforeAll(() => {
  for (const tag of ['ha-card', 'ha-form', 'ha-button', 'ha-icon-button', 'ha-icon']) {
    if (!customElements.get(tag)) customElements.define(tag, class extends HTMLElement {});
  }
  if (!customElements.get('home-keeper-card')) {
    customElements.define('home-keeper-card', HomeKeeperCard);
  }
});

it('fills the present state, lists it, and reads a typed name as the raw state', async () => {
  const card = document.createElement('home-keeper-card');
  card.setConfig({ type: 'custom:home-keeper-card' });
  document.body.appendChild(card);
  card.hass = {
    language: 'en',
    states: { 'sensor.printer': { state: 'ready', attributes: {} } },
    callWS: async (msg) => (msg.type === 'home_keeper/get_tasks' ? { tasks: [] } : {}),
  };
  (await waitFor(() => card.shadowRoot?.querySelector('#hk-add'))).click();
  const form = () => card.shadowRoot.querySelector('.hk-form ha-form');
  await waitFor(form);
  const change = (value) =>
    form().dispatchEvent(
      new CustomEvent('value-changed', { detail: { value: { ...form().data, ...value } } }),
    );
  change({ recurrence_type: 'sensor' });
  change({ sensor_mode: 'state' });
  change({ sensor_entity_id: 'sensor.printer' });
  const field = form().schema.find((f) => f.name === 'sensor_state');
  expect(field.selector.select.options).toMatchObject([{ value: 'ready', label: 'ready' }]);
  change({ sensor_state_comparison: '!=' });
  expect(form().data.sensor_state).toBe('ready');
  change({ sensor_state: 'Ready' });
  expect(form().data.sensor_state).toBe('ready');
  card.remove();
});
