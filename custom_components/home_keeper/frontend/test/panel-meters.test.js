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

  it('says what a later correction does to each kind of due task', async () => {
    const limit = (id, name, extra) =>
      usage(id, name, ODO, { mode: 'threshold', comparison: '>=', value: 1100, ...extra });
    const { root, open, type } = await setup({
      tasks: [
        usage('t1', 'Oil change', ODO),
        limit('t2', 'Salt', { clear_on_recover: true }),
        limit('t3', 'Belt', {}),
      ],
    });
    open();
    type(1100);
    const alerts = [...root.querySelectorAll('.hk-meter-alerts ha-alert')].map(
      (el) => el.textContent,
    );
    expect(alerts).toEqual([
      'Due after this change: Oil change, Belt. A task stays due even if you correct the value later.',
      'Due after this change: Salt. If you correct the value later, Home Keeper completes the task.',
    ]);
  });

  it('shows that a task waits when the first value after an edit is below its new limit', async () => {
    const due = '2026-01-01T00:00:00+00:00';
    const { open, type, button, text } = await setup({
      value: 'unknown',
      tasks: [
        usage('t1', 'Oil change', ODO),
        {
          ...usage('t2', 'Salt', ODO, { mode: 'threshold', comparison: '>=', value: 1100 }),
          next_due: due,
          due_cause: { kind: 'limit', next_due: due, check: 'condition' },
        },
      ],
    });
    open();
    type(1050);
    expect(text('.hk-meter-effects')).toContain('Salt');
    expect(text('.hk-meter-effects')).not.toMatch(/Due now|Completed|overdue/i);
    button().click();
    expect(button().textContent).not.toBe('Set value anyway');
  });

  it('shows that a due task stays due below the start of its count', async () => {
    const due = { ...usage('t1', 'Oil change', ODO), next_due: '2026-01-01T00:00:00Z' };
    const { root, calls, open, type, button, text } = await setup({ value: 1200, tasks: [due] });
    open();
    type(990);
    expect(text('.hk-meter-effects')).not.toContain('0 of');
    expect(root.querySelector('.hk-meter-alerts ha-alert')).toBeNull();
    button().click();
    expect(calls).toHaveLength(1);
  });

  it('is not sure about a threshold task when the meter has no value', async () => {
    const limit = { mode: 'threshold', comparison: '>=', value: 1100 };
    const { calls, open, type, button, text } = await setup({
      value: 'unknown',
      tasks: [usage('t1', 'Oil change', ODO, { target: 500 }), usage('t2', 'Salt', ODO, limit)],
    });
    open();
    type(1100);
    expect(text('.hk-meter-alerts')).toBe(
      'The meter has no value now, so this change can make these tasks due: Salt.',
    );
    expect(text('.hk-meter-effects')).not.toContain('Due now');
    button().click();
    expect(calls).toHaveLength(0);
  });

  it('closes when the user goes back to another page', async () => {
    const { panel, root, open } = await setup();
    open();
    expect(root.querySelector('#hk-dialog-host .hk-meter-set')).not.toBeNull();
    panel.route = { prefix: '/home-keeper', path: '/tasks' };
    await waitFor(() => !root.querySelector('#hk-dialog-host .hk-meter-set'));
    expect(root.querySelector('#hk-dialog-host .hk-meter-set')).toBeNull();
  });

  it('loads the new start of a count, but not under an open dialog', async () => {
    const { panel, root, push, open } = await setup({ value: 995 });
    const load = vi.spyOn(panel, '_refresh');
    push(996);
    expect(load).toHaveBeenCalledTimes(1);
    open();
    push(997);
    expect(load).toHaveBeenCalledTimes(1);
    [...root.querySelectorAll('#hk-dialog-host ha-button')].at(-1).click();
    expect(load).toHaveBeenCalledTimes(2);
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
