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

const row = (task, result = 'none', extra = {}) => ({
  task,
  result,
  hold_seconds: null,
  used: null,
  target: null,
  time_due: null,
  ...extra,
});

/** An answer of the backend for the plain usage task: due at 1100, low below 1000. */
const oil = (value, task = usage('t1', 'Oil change', ODO)) => {
  const used = Math.max(0, value - 1000);
  const result = value < 1000 ? 'low' : used >= 100 ? 'due' : 'none';
  return { tasks: [row(task, result, { used, target: 100 })], others: [] };
};

/** Mount the car page with 1 usage task on *entityId*, and record each action call. */
async function setup({ entityId = ODO, value = 1010, attributes = {}, tasks, answer, preview = oil } = {}) {
  const hass = makeHass({
    tasks: tasks ?? [usage('t1', 'Oil change', entityId)],
    assets: [{ id: 'car', name: 'Car', device_id: 'dev-car', parts: [] }],
  });
  hass.states = { [entityId]: state(entityId, value, attributes) };
  // The store sends a message at once, and then after each save.
  let changed;
  hass.connection = {
    ...hass.connection,
    subscribeMessage: async (cb) => {
      changed = cb;
      cb({});
      return () => {};
    },
  };
  const calls = [];
  const asked = [];
  const base = hass.callWS;
  hass.callWS = async (msg) => {
    if (msg.type === 'home_keeper/preview_meter') {
      asked.push(msg);
      return preview(msg.value);
    }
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
  /** Type a value and wait for what the backend says about it. */
  const typed = async (next) => {
    type(next);
    await waitFor(() => !button().hasAttribute('disabled'));
  };
  const text = (sel) => root.querySelector(sel)?.textContent ?? '';
  return { panel, hass, root, changed: () => changed({}), calls, asked, push, open, type, typed, button, text };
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
    const { root, calls, open, typed, button } = await setup({ entityId, attributes });
    open();
    await typed(1050);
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
    const { calls, open, typed, button } = await setup();
    open();
    await typed(1100);
    button().click();
    expect(button().textContent).toBe('Set value anyway');
    await typed(1101);
    expect(button().textContent).toBe('Set value');
    button().click();
    expect(calls).toHaveLength(0);
    button().click();
    expect(calls).toHaveLength(1);
  });

  it('asks the backend with the meter and the value', async () => {
    const { asked, open, typed } = await setup();
    open();
    await typed(1050);
    expect(asked.at(-1)).toEqual({
      type: 'home_keeper/preview_meter',
      entity_id: ODO,
      attribute: null,
      value: 1050,
    });
  });

  it('asks for the last of 3 quick values only, and waits for the answer', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'], shouldAdvanceTime: true });
    const { asked, calls, open, type, button } = await setup();
    open();
    await vi.advanceTimersByTimeAsync(1000);
    asked.length = 0;
    [1, 10, 1050].forEach(type);
    expect(button().hasAttribute('disabled')).toBe(true);
    button().click();
    expect(calls).toHaveLength(0);
    await vi.advanceTimersByTimeAsync(1000);
    expect(asked.map((msg) => msg.value)).toEqual([1050]);
    expect(button().hasAttribute('disabled')).toBe(false);
  });

  it('drops the answer to an older value', async () => {
    const answers = {};
    const preview = (value) => new Promise((resolve) => (answers[value] = () => resolve(oil(value))));
    const { open, type, button, text } = await setup({ preview });
    open();
    type(1100);
    await waitFor(() => answers[1100]);
    type(1050);
    await waitFor(() => answers[1050]);
    answers[1050]();
    await waitFor(() => !button().hasAttribute('disabled'));
    expect(text('.hk-meter-effects')).toContain('50 of 100 km used');
    answers[1100]();
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(text('.hk-meter-effects')).toContain('50 of 100 km used');
  });

  it('asks again when the meter changes, and then for a new second tap', async () => {
    let low = 'low';
    const preview = () => ({ tasks: [row(usage('t1', 'Oil change', ODO), low)], others: [] });
    const { calls, push, open, typed, button } = await setup({ preview });
    open();
    await typed(990);
    button().click();
    expect(button().textContent).toBe('Set value anyway');
    // The meter itself goes below the start: this value now starts the count again.
    low = 'restart';
    push(995);
    await waitFor(() => button().textContent === 'Set value');
    expect(calls).toHaveLength(0);
  });

  it('asks again when a task changes', async () => {
    let task = usage('t1', 'Oil change', ODO);
    const { panel, hass, open, typed, text } = await setup({ preview: (v) => oil(v, task) });
    open();
    await typed(1050);
    expect(text('.hk-meter-effects')).toContain('50 of 100 km used');
    task = { ...task, next_due: '2026-01-01T00:00:00Z' };
    const todo = state('todo.home_keeper_tasks', 1, {}, '2026-10-01T11:00:00Z');
    panel.hass = { ...hass, states: { ...hass.states, [todo.entity_id]: todo } };
    await waitFor(() => !text('.hk-meter-effects').includes('of 100'));
    expect(text('.hk-meter-effects')).not.toContain('of 100');
  });

  it('asks again when the store changes and no entity does', async () => {
    let result = 'low';
    const preview = () => ({ tasks: [row(usage('t1', 'Oil change', ODO), result)], others: [] });
    const { changed, open, typed, button, text } = await setup({ preview });
    open();
    await typed(990);
    expect(text('.hk-meter-alerts')).toContain('The new value is below');
    button().click();
    expect(button().textContent).toBe('Set value anyway');
    // The watcher saved a new start after an equal low report.
    result = 'none';
    changed();
    await waitFor(() => !text('.hk-meter-alerts'));
    expect(text('.hk-meter-alerts')).toBe('');
    expect(button().textContent).toBe('Set value');
  });

  it('asks 1 more time for a push, also for 2 pushes while a question is on its way', async () => {
    const answers = [];
    let hold = false;
    const preview = (v) => (hold ? new Promise((done) => answers.push(() => done(oil(v)))) : oil(v));
    const { changed, asked, open, typed } = await setup({ preview });
    const still = () => new Promise((done) => setTimeout(done, 600));
    open();
    await typed(1050);
    const before = asked.length;
    changed();
    await still();
    expect(asked).toHaveLength(before + 1);
    hold = true;
    changed();
    await waitFor(() => answers.length === 1);
    changed();
    changed();
    await still();
    expect(asked).toHaveLength(before + 2);
    hold = false;
    answers[0]();
    await still();
    expect(asked).toHaveLength(before + 3);
  });

  it('can set the value with a second tap when the preview fails', async () => {
    const preview = () => Promise.reject({ message: 'Unknown <b>command</b>' });
    const { root, calls, open, typed, button, text } = await setup({ preview });
    open();
    await typed(1050);
    expect(text('.hk-meter-alerts')).toBe(
      'Home Keeper cannot show what this value does to the tasks: Unknown <b>command</b>. ' +
        'You can still set the value.',
    );
    expect(root.querySelector('.hk-meter-alerts b')).toBeNull();
    button().click();
    expect(calls).toHaveLength(0);
    expect(button().textContent).toBe('Set value anyway');
    button().click();
    expect(calls).toHaveLength(1);
  });

  it('stops the wait for the preview after 5 seconds', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'], shouldAdvanceTime: true });
    const { open, type, button, text } = await setup({ preview: () => new Promise(() => {}) });
    open();
    type(1050);
    await vi.advanceTimersByTimeAsync(4000);
    expect(button().hasAttribute('disabled')).toBe(true);
    await vi.advanceTimersByTimeAsync(2000);
    expect(text('.hk-meter-alerts')).toContain('No answer in 5 seconds');
    expect(button().hasAttribute('disabled')).toBe(false);
  });

  it('does not send the value that the meter has already', async () => {
    const { calls, asked, push, open, typed, button } = await setup();
    open();
    await waitFor(() => asked.length);
    expect(button().hasAttribute('disabled')).toBe(true);
    button().click();
    await typed(1050);
    push(1050);
    expect(button().hasAttribute('disabled')).toBe(true);
    button().click();
    expect(calls).toHaveLength(0);
    push(1051);
    expect(button().hasAttribute('disabled')).toBe(false);
    button().click();
    expect(calls).toHaveLength(1);
  });

  it('asks for the preview when a new limit makes the typed value correct', async () => {
    const { calls, asked, push, open, typed, type, button } = await setup({
      attributes: { min: 0, max: 1050 },
    });
    open();
    await typed(1020);
    type(1100);
    asked.length = 0;
    push(1010, { min: 0, max: 5000 });
    button().click();
    expect(calls).toHaveLength(0);
    await waitFor(() => !button().hasAttribute('disabled'));
    expect(asked.map((msg) => msg.value)).toEqual([1100]);
    button().click();
    expect(calls).toHaveLength(0);
    expect(button().textContent).toBe('Set value anyway');
  });

  it('gives an answer also while the meter changes all the time', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'], shouldAdvanceTime: true });
    const preview = (v) => new Promise((resolve) => setTimeout(() => resolve(oil(v)), 300));
    const { push, open, type, button } = await setup({ preview });
    open();
    type(1050);
    for (let i = 0; i < 6 && button().hasAttribute('disabled'); i++) {
      push(1011 + i);
      await vi.advanceTimersByTimeAsync(200);
    }
    expect(button().hasAttribute('disabled')).toBe(false);
  });

  it('names the tasks that can also change, and asks for no second tap', async () => {
    const preview = (v) => ({ ...oil(v), others: [{ id: 's', name: '<i>Wash</i>' }] });
    const { root, calls, open, typed, button, text } = await setup({ preview });
    open();
    await typed(1050);
    expect(text('.hk-meter-alerts')).toBe(
      'These tasks also use this meter and can change: <i>Wash</i>.',
    );
    expect(root.querySelector('.hk-meter-alerts i')).toBeNull();
    button().click();
    expect(calls).toHaveLength(1);
  });

  it('shows each result, and a warning for each that needs a second tap', async () => {
    const due = { next_due: '2026-01-01T00:00:00Z' };
    const limit = (name, extra, task) => ({
      ...usage(name, name, ODO, { mode: 'threshold', comparison: '>=', value: 1100, ...extra }),
      ...task,
    });
    const use = (used) => ({ used, target: 100 });
    const both = { also_every: { interval: 6, unit: 'months' }, combinator: 'all' };
    const preview = () => ({
      others: [],
      tasks: [
        row(usage('a', 'Counts', ODO), 'none', use(99.6)),
        row({ ...usage('b', 'Stays', ODO), ...due }, 'none', use(99)),
        row(usage('c', 'Oil', ODO), 'due', use(100)),
        row(limit('Pump', { clear_on_recover: true }), 'due'),
        row(limit('Salt', { clear_on_recover: true }), 'hold', { hold_seconds: 40 }),
        row(limit('Filter', {}, due), 'complete'),
        row(limit('Belt', {}, due), 'wait'),
        row(usage('d', 'Service', ODO, both), 'time', {
          ...use(120),
          time_due: '2027-07-01T12:00:00Z',
        }),
        row(usage('e', 'Tires', ODO), 'low', use(0)),
        row(usage('f', 'Brakes', ODO), 'restart', use(0)),
        row(limit('Chain', {}), 'none'),
      ],
    });
    const { root, open, typed } = await setup({ preview, attributes: { step: 1 } });
    open();
    await typed(1050);
    const rows = [...root.querySelectorAll('.hk-meter-effects .hk-detail-row')].map((el) => [
      ...[...el.children].map((c) => c.textContent),
      el.querySelector('.risky') !== null,
    ]);
    expect(rows).toEqual([
      ['Counts', '99 of 100 km used', false],
      ['Stays', expect.stringMatching(/ago|overdue/i), false],
      ['Oil', 'Due now', true],
      ['Pump', 'Due now', true],
      ['Salt', 'in 40 s', true],
      ['Filter', 'Completed', false],
      ['Belt', 'Monitored', false],
      ['Service', '120 of 100 km used', true],
      ['Tires', '0 of 100 km used', true],
      ['Brakes', '0 of 100 km used', true],
      ['Chain', 'Monitored', false],
    ]);
    const alerts = [...root.querySelectorAll('.hk-meter-alerts ha-alert')].map(
      (el) => el.textContent,
    );
    expect(alerts).toEqual([
      'Due after this change: Oil. A task stays due even if you correct the value later.',
      'Due after this change: Pump. If you correct the value later, Home Keeper completes the task.',
      'Due later if the value does not change: Salt.',
      expect.stringMatching(/^Service: Due only once 6 months have also passed \(Jul 1, 2027\)$/),
      expect.stringMatching(/^The new value is below .*: Tires \(1,000 km\)\./),
      expect.stringMatching(/^The meter is already below .*: Brakes \(1,000 km\)\./),
    ]);
  });

  it('closes when the user goes back to another page', async () => {
    const { panel, root, open } = await setup();
    open();
    expect(root.querySelector('#hk-dialog-host .hk-meter-set')).not.toBeNull();
    panel.route = { prefix: '/home-keeper', path: '/tasks' };
    await waitFor(() => !root.querySelector('#hk-dialog-host .hk-meter-set'));
    expect(root.querySelector('#hk-dialog-host .hk-meter-set')).toBeNull();
  });

  it('shows the new start after an equal low report, but waits for an open dialog', async () => {
    const { panel, hass, push, changed, open, root } = await setup({ value: 1010 });
    const chip = () =>
      root.querySelector('.hk-rel[data-detail-kind="task"] ha-assist-chip').getAttribute('label');
    push(990);
    // The watcher sees 990 again and saves a new start. No entity changes.
    const base = hass.callWS;
    const moved = [usage('t1', 'Oil change', ODO, { baseline: 990 })];
    hass.callWS = async (msg) =>
      msg.type === 'home_keeper/get_tasks' ? { tasks: moved } : base(msg);
    push(1010);
    open();
    const load = vi.spyOn(panel, '_refresh');
    changed();
    await new Promise((done) => setTimeout(done, 400));
    expect(load).not.toHaveBeenCalled();
    expect(chip()).toBe('in 90 km');
    [...root.querySelectorAll('#hk-dialog-host ha-button')].at(-1).click();
    await waitFor(() => chip() === 'in 80 km');
    expect(chip()).toBe('in 80 km');
  });

  it('takes a double-click as 1 decision', async () => {
    const { calls, open, typed, button } = await setup();
    open();
    await typed(1100);
    button().dispatchEvent(new MouseEvent('click', { detail: 1 }));
    button().dispatchEvent(new MouseEvent('click', { detail: 2 }));
    expect(calls).toHaveLength(0);
    expect(button().textContent).toBe('Set value anyway');
  });

  it('shows the message of a refused call and stays open', async () => {
    const { open, typed, button, text } = await setup({
      answer: () => Promise.reject({ code: 'unauthorized', message: 'Unauthorized' }),
    });
    open();
    await typed(1050);
    button().click();
    await waitFor(() => text('.hk-meter-alerts'));
    expect(text('.hk-meter-alerts')).toContain('Unauthorized');
    expect(button().hasAttribute('disabled')).toBe(false);
  });

  it('sends 1 call while the first one waits, and stops the wait after 15 seconds', async () => {
    const { calls, open, typed, button, text } = await setup({
      answer: () => new Promise(() => {}),
    });
    open();
    await typed(1050);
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
