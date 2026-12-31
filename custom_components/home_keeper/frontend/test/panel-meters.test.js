import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';
import { definePanelStubs, emitChange, makeHass, waitFor } from './panel-harness.js';

/**
 * The Meters card on the Tasks tab of an appliance, and its dialog (#603). The rules are
 * in `meters.test.js`. These tests cover the action that goes to Home Assistant, the live
 * values, and what the second tap waits for.
 */

beforeAll(definePanelStubs);

afterEach(() => {
  vi.useRealTimers();
  document.body.innerHTML = '';
  localStorage.clear();
});

const usage = (id, name, entity_id, extra = {}) => ({
  id,
  name,
  recurrence_type: 'sensor',
  enabled: true,
  asset_id: 'car',
  device_id: 'dev-car',
  sensor: { mode: 'usage', entity_id, target: 100, baseline: 1000, unit: 'km', ...extra },
});

const state = (entity_id, value, attributes = {}, stamp = '2026-10-01T10:00:00Z') => ({
  entity_id,
  state: String(value),
  attributes,
  last_updated: stamp,
});

const ODO = 'input_number.odo';

/** Mount the car page with 1 usage task on *entityId*, and record each action call. */
async function setup({ entityId = ODO, value = 1010, attributes = {}, tasks, answer } = {}) {
  const hass = makeHass({
    tasks: tasks ?? [usage('t1', 'Oil change', entityId)],
    assets: [{ id: 'car', name: 'Car', device_id: 'dev-car', parts: [] }],
  });
  hass.states = { [entityId]: state(entityId, value, attributes) };
  const calls = [];
  const base = hass.callWS;
  hass.callWS = (msg) => {
    if (msg.type !== 'call_service') return base(msg);
    calls.push(msg);
    return answer ? answer() : Promise.resolve({});
  };
  const panel = document.createElement('home-keeper-panel');
  panel.route = { prefix: '/home-keeper', path: '/appliances/car/tasks' };
  document.body.appendChild(panel);
  panel.hass = hass;
  const root = panel.shadowRoot;
  await waitFor(() => root.querySelector('.hk-meter-row'));
  const push = (next, attrs = attributes) => {
    panel.hass = { ...hass, states: { [entityId]: state(entityId, next, attrs) } };
  };
  const open = () => root.querySelector('.hk-meter-edit').click();
  const type = (next) =>
    emitChange(root.querySelector('#hk-dialog-host ha-form'), { meter_value: next });
  const button = () => root.querySelector('.hk-meter-set');
  const text = (sel) => root.querySelector(sel)?.textContent ?? '';
  return { panel, root, calls, push, open, type, button, text };
}

describe('Meters card', () => {
  it('shows a live value with no render, and keeps the row', async () => {
    const { root, push, text } = await setup({ attributes: { unit_of_measurement: 'km' } });
    const row = root.querySelector('.hk-meter-row');
    expect(text('.hk-meter-value')).toBe('1,010 km');
    push(1020, { unit_of_measurement: 'km' });
    expect(text('.hk-meter-value')).toBe('1,020 km');
    expect(root.querySelector('.hk-meter-row')).toBe(row);
  });

  it('hides the button while the entity is unavailable', async () => {
    const { root, push } = await setup();
    const edit = () => root.querySelector('.hk-meter-edit').hasAttribute('hidden');
    expect(edit()).toBe(false);
    push('unavailable');
    expect(edit()).toBe(true);
    push(1030);
    expect(edit()).toBe(false);
  });

  it('gives a sensor no button', async () => {
    const { root } = await setup({ entityId: 'sensor.odo' });
    expect(root.querySelector('.hk-meter-edit').hasAttribute('hidden')).toBe(true);
  });

  it('shows a name with HTML as text', async () => {
    const { root, text } = await setup({
      attributes: { friendly_name: '<img src=x>' },
      tasks: [usage('t1', '<b>Oil</b>', ODO)],
    });
    expect(root.querySelector('.hk-meters img')).toBeNull();
    expect(root.querySelector('.hk-meters b')).toBeNull();
    expect(text('.hk-meter-row .hk-name')).toBe('<img src=x>');
  });
});

describe('meter dialog', () => {
  it.each([
    [ODO, { min: 0, max: 9999, step: 1 }],
    ['number.odo', { min: 0, max: 9999, step: 0.5 }],
    ['counter.odo', { minimum: 0, maximum: 9999, step: 1 }],
  ])('sends the native action of %s', async (entityId, attributes) => {
    const { root, calls, open, type, button } = await setup({ entityId, attributes });
    open();
    type(1050);
    button().click();
    await waitFor(() => !root.querySelector('#hk-dialog-host .hk-meter-set'));
    expect(calls).toHaveLength(1);
    expect(calls[0]).toMatchObject({
      domain: entityId.split('.')[0],
      service: 'set_value',
      service_data: { value: 1050 },
      target: { entity_id: entityId },
    });
    expect(root.querySelector('.hk-meter-set')).toBeNull();
  });

  it('sends nothing for a value outside the limits', async () => {
    const { calls, open, type, button, text } = await setup({ attributes: { min: 0, max: 2000 } });
    open();
    type(2001);
    expect(button().hasAttribute('disabled')).toBe(true);
    expect(text('.hk-meter-problem')).toContain('2,000');
    button().click();
    expect(calls).toHaveLength(0);
  });

  it('asks again when the value changes after the first tap', async () => {
    const { calls, open, type, button } = await setup();
    open();
    type(1100);
    button().click();
    expect(button().textContent).toBe('Set value anyway');
    type(1101);
    expect(button().textContent).toBe('Set value');
    button().click();
    expect(calls).toHaveLength(0);
    button().click();
    expect(calls).toHaveLength(1);
  });

  it('asks again when a live state changes the warning', async () => {
    const { calls, push, open, type, button } = await setup();
    open();
    type(990);
    button().click();
    expect(button().textContent).toBe('Set value anyway');
    // The meter itself goes below the start: this value now starts the count again.
    push(995);
    expect(button().textContent).toBe('Set value');
    expect(calls).toHaveLength(0);
  });

  it('takes a double-click as 1 decision', async () => {
    const { calls, open, type, button } = await setup();
    open();
    type(1100);
    button().dispatchEvent(new MouseEvent('click', { detail: 1 }));
    button().dispatchEvent(new MouseEvent('click', { detail: 2 }));
    expect(calls).toHaveLength(0);
    expect(button().textContent).toBe('Set value anyway');
  });

  it('shows the message of a refused call and stays open', async () => {
    const { open, type, button, text } = await setup({
      answer: () => Promise.reject({ code: 'unauthorized', message: 'Unauthorized' }),
    });
    open();
    type(1050);
    button().click();
    await waitFor(() => text('.hk-meter-alerts'));
    expect(text('.hk-meter-alerts')).toContain('Unauthorized');
    expect(button().hasAttribute('disabled')).toBe(false);
  });

  it('sends 1 call while the first one waits, and stops the wait after 15 seconds', async () => {
    const { calls, open, type, button, text } = await setup({ answer: () => new Promise(() => {}) });
    open();
    type(1050);
    vi.useFakeTimers();
    button().click();
    expect(button().hasAttribute('disabled')).toBe(true);
    button().click();
    expect(calls).toHaveLength(1);
    await vi.advanceTimersByTimeAsync(15_000);
    expect(text('.hk-meter-alerts')).toContain('No answer in 15 seconds');
    expect(button().hasAttribute('disabled')).toBe(false);
  });
});
