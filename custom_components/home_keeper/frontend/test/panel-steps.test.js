/** The Steps tab of the task page (#658), its editor, and the question of Done. */
import * as fc from 'fast-check';
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';
import { HomeKeeperPanel } from '../src/panel.ts';

beforeAll(() => {
  for (const tag of [
    'ha-card', 'ha-form', 'ha-button', 'ha-icon-button', 'ha-tab-group', 'ha-tab-group-tab',
    'ha-alert', 'ha-assist-chip', 'ha-menu-button', 'ha-svg-icon', 'ha-spinner', 'ha-icon',
  ]) {
    if (customElements.get(tag)) continue;
    // An icon button takes the keyboard, as the one of Home Assistant does.
    customElements.define(tag, class extends HTMLElement {
      connectedCallback() {
        if (tag === 'ha-icon-button') this.tabIndex = 0;
      }
    });
  }
  if (!customElements.get('home-keeper-panel')) {
    customElements.define('home-keeper-panel', HomeKeeperPanel);
  }
});

afterEach(() => {
  vi.useRealTimers();
  document.body.innerHTML = '';
});

// Long limits: they only end a test that hangs, so a busy computer does not fail a test.
vi.setConfig({ testTimeout: 60_000 });

async function waitFor(fn, timeout = 30_000) {
  const end = Date.now() + timeout;
  while (Date.now() < end) {
    const v = fn();
    if (v) return v;
    await new Promise((r) => setTimeout(r, 10));
  }
  throw new Error(`timeout: ${fn}`);
}

const TASK = {
  id: 't1',
  name: 'Winter prep',
  recurrence_type: 'floating',
  interval: 1,
  unit: 'years',
  next_due: '2030-01-01T00:00:00+00:00',
  completions: [],
  steps: [
    { id: 'a', text: 'Drain <b>hose</b>', done: true },
    { id: 'b', text: 'Cover the pump', done: false },
    { id: 'c', text: 'Close the tap', done: false },
  ],
};

/** What the store does with a check. In these tests, `p` is the group of `a`, `b` and `c`. */
function checked(steps, id, done) {
  const group = steps.some((s) => s.id === 'p');
  const out = steps.map((s) =>
    s.id === id || (id === 'p' && 'abc'.includes(s.id)) ? { ...s, done } : s,
  );
  if (!group) return out;
  const all = out.filter((s) => 'abc'.includes(s.id)).every((s) => s.done);
  return out.map((s) => (s.id === 'p' ? { ...s, done: all } : s));
}

/** A panel over a small backend that keeps the steps as the store does. */
async function mount(over = {}, { path = '/tasks/t1/steps', answer } = {}) {
  let task = structuredClone({ ...TASK, ...over });
  const sent = [];
  const pushes = [];
  let loads = 0;
  const hass = {
    // A message comes at once, and then after each change.
    connection: {
      subscribeMessage: async (cb) => {
        pushes.push(cb);
        cb({});
        return () => {};
      },
    },
    language: 'en',
    states: {},
    devices: {},
    user: { is_admin: true },
    async callWS(msg) {
      if (/check_step|update_task|complete_task/.test(msg.type)) sent.push(msg);
      const held = answer?.(msg);
      if (held) await held;
      switch (msg.type) {
        case 'home_keeper/get_tasks':
          loads++;
          return { tasks: [structuredClone(task)] };
        case 'home_keeper/check_step':
          task.steps = checked(task.steps, msg.step_id, msg.done);
          return { task: structuredClone(task) };
        case 'home_keeper/update_task':
          task = { ...task, ...msg.updates };
          return { task: structuredClone(task) };
        case 'home_keeper/complete_task':
          return { task: { ...task, completions: [{ ts: '2026-09-24T07:00:00+00:00' }] } };
        case 'home_keeper/get_assets':
          return { assets: [] };
        case 'home_keeper/get_options':
          return { options: {}, own_todo_entities: [] };
        case 'config_entries/get':
        case 'config/label_registry/list':
          return [];
        case 'frontend/get_user_data':
          return { value: null };
        default:
          return {};
      }
    },
  };
  const panel = document.createElement('home-keeper-panel');
  panel.route = { prefix: '/home-keeper', path };
  document.body.appendChild(panel);
  panel.hass = hass;
  const q = (sel) => panel.shadowRoot.querySelector(sel);
  const all = (sel) => [...panel.shadowRoot.querySelectorAll(sel)];
  await waitFor(() => all('.hk-subtab').length || all('#hk-list ha-card').length);
  /** Another person checks a step: no entity state changes. */
  const elsewhere = (id, done, more = {}) => {
    Object.assign(task, more);
    task.steps = checked(task.steps, id, done);
    for (const cb of pushes) cb({});
  };
  return { panel, sent, q, all, elsewhere, loads: () => loads };
}

const scrim = () => document.querySelector('.hk-confirm-scrim');
const press = (label) =>
  [...scrim().querySelectorAll('ha-button')].find((b) => b.textContent.trim() === label).click();
const type = (input, value) => {
  input.value = value;
  input.dispatchEvent(new Event('input'));
};
const texts = (all) => all('.hk-step-row input').map((i) => i.value);
/** What Save sent, with the shape that the store reads. */
const saved = (sent) => sent.filter((m) => m.type === 'home_keeper/update_task');

describe('the Steps tab', () => {
  it('shows the progress, the boxes and the count', async () => {
    const { q, all } = await mount();
    expect(all('[data-step-check]').map((b) => [b.dataset.stepCheck, b.checked])).toEqual([
      ['a', true],
      ['b', false],
      ['c', false],
    ]);
    expect(q('.hk-step span').textContent).toBe('Drain <b>hose</b>');
    expect(q('.hk-steps-count').textContent).toBe('Steps completed: 1 of 3');
    const bar = q('.hk-steps-progress [role="progressbar"]');
    expect(bar.getAttribute('aria-valuenow')).toBe('1');
    expect(bar.getAttribute('aria-valuemax')).toBe('3');
    expect(q('.hk-subtab[data-tab="steps"] .hk-subtab-count').textContent).toBe('1/3');
    expect(q('.hk-asset-head .hk-steps-chip').getAttribute('label')).toBe('1 of 3 steps');
  });

  it('shows an indented step below the one above it, with its own box', async () => {
    const [a, b, c] = TASK.steps;
    const { q, all } = await mount({ steps: [a, { ...b, indent: 1 }, c] });
    const items = all('.hk-steps-list > li');
    expect(items.map((li) => li.classList.contains('hk-step-indented'))).toEqual([false, true, false]);
    expect(items.map((li) => li.getAttribute('aria-level'))).toEqual([null, '2', null]);
    expect(all('[data-step-check]')).toHaveLength(3);
    expect(q('.hk-steps-count').textContent).toBe('Steps completed: 0 of 2');
  });

  /** Winter prep with a group: 1 of its 3 sub-steps is done. */
  const GROUP = {
    steps: [
      { id: 'p', text: 'Water', done: false, indent: 0 },
      { id: 'a', text: 'Tap', done: true, indent: 1 },
      { id: 'b', text: 'Hose', done: false, indent: 1 },
      { id: 'c', text: 'Pump', done: false, indent: 1 },
      { id: 'r', text: 'Salt', done: false, indent: 0 },
    ],
  };
  const boxes = (all) =>
    all('[data-step-check]')
      .map((b) => (b.indeterminate ? '-' : b.checked ? 'x' : 'o'))
      .join('');

  it('shows a group with some sub-steps done as partly checked', async () => {
    const { q, all } = await mount(GROUP);
    expect(boxes(all)).toBe('-xooo');
    expect(q('.hk-steps-count').textContent).toBe('Steps completed: 1 of 4');
  });

  it('a tap on a group sets all its sub-steps with 1 call', async () => {
    const { sent, q, all } = await mount(GROUP);
    const box = q('[data-step-check="p"]');
    box.click();
    expect(boxes(all)).toBe('xxxxo');
    expect(box.closest('.hk-step').classList.contains('hk-step-done')).toBe(true);
    expect(q('.hk-steps-count').textContent).toBe('Steps completed: 3 of 4');
    box.click();
    expect(boxes(all)).toBe('ooooo');
    const calls = sent.filter((m) => m.type === 'home_keeper/check_step');
    expect(calls.map((m) => [m.step_id, m.done])).toEqual([['p', true], ['p', false]]);
  });

  it('a tap on a sub-step changes its group', async () => {
    const { q, all } = await mount(GROUP);
    for (const id of ['b', 'c']) q(`[data-step-check="${id}"]`).click();
    expect(boxes(all)).toBe('xxxxo');
    q('[data-step-check="a"]').click();
    expect(boxes(all)).toBe('-oxxo');
  });

  it('puts a group back when its check fails', async () => {
    const { q, all } = await mount(GROUP, {
      answer: (m) => (/check_step/.test(m.type) ? Promise.reject(new Error('no')) : null),
    });
    q('[data-step-check="p"]').click();
    expect(boxes(all)).toBe('xxxxo');
    await waitFor(() => boxes(all) === '-xooo');
  });

  /** A panel whose checks wait. `answer(n, ok)` ends call n. */
  async function held() {
    const calls = [];
    const m = await mount(GROUP, {
      answer: (msg) =>
        /check_step/.test(msg.type)
          ? new Promise((ok, no) => calls.push((good) => (good ? ok() : no(new Error('no')))))
          : null,
    });
    const answer = async (n, good = true) => {
      calls[n](good);
      await new Promise((r) => setTimeout(r, 5));
      return boxes(m.all);
    };
    const tap = (id) => m.q(`[data-step-check="${id}"]`).click();
    return { ...m, answer, tap };
  }

  it('keeps the newest tap on screen until its own answer', async () => {
    const { all, answer, tap, panel } = await held();
    for (const id of ['p', 'b', 'p']) tap(id);
    expect(boxes(all)).toBe('xxxxo');
    for (const n of [0, 1]) {
      expect(await answer(n)).toBe('xxxxo');
      expect(panel._openChecks.length).toBeGreaterThan(0);
    }
    expect(await answer(2)).toBe('xxxxo');
    expect(panel._openChecks.length).toBe(0);
  });

  it('a live load keeps a group tap that waits', async () => {
    const { all, answer, tap, panel } = await held();
    tap('p');
    await panel._refresh();
    expect(boxes(all)).toBe('xxxxo');
    expect(await answer(0)).toBe('xxxxo');
  });

  it('shows the check that another person made', async () => {
    const { all, elsewhere } = await mount(GROUP);
    elsewhere('r', true);
    await waitFor(() => boxes(all) === '-xoox');
  });

  it('keeps its boxes when a load changes only checks', async () => {
    const { panel, all, q, elsewhere, loads } = await mount(GROUP);
    const box = q('[data-step-check="r"]');
    box.focus();
    elsewhere('r', true);
    await waitFor(() => boxes(all) === '-xoox');
    expect(q('[data-step-check="r"]')).toBe(box);
    const before = loads();
    q('[data-step-check="c"]').click();
    await waitFor(() => loads() === before + 1 && boxes(all) === '-xoxx');
    await new Promise((r) => setTimeout(r, 20));
    expect(q('[data-step-check="r"]')).toBe(box);
    expect(panel.shadowRoot.activeElement).toBe(box);
    // An action of the page itself always draws it again.
    await panel._refresh();
    expect(q('[data-step-check="r"]')).not.toBe(box);
  });

  it('draws the page again when an entity state changed, for a text that follows the clock', async () => {
    const { panel, q, all } = await mount(GROUP);
    panel._live = { ...panel._live, echoUntil: 0 };
    const box = q('[data-step-check="r"]');
    const entity = { entity_id: 'todo.home_keeper_tasks', state: '1', last_updated: 'x', attributes: {} };
    panel.hass = { ...panel.hass, states: { 'todo.home_keeper_tasks': entity } };
    await waitFor(() => q('[data-step-check="r"]') !== box);
    expect(boxes(all)).toBe('-xooo');
  });

  it('keeps its boxes after the echo of its own load', async () => {
    const { panel, q, all, elsewhere } = await mount(GROUP);
    await panel._refresh();
    const box = q('[data-step-check="r"]');
    // In the echo window, so no load starts.
    const entity = { entity_id: 'todo.home_keeper_tasks', state: '1', last_updated: 'x', attributes: {} };
    panel.hass = { ...panel.hass, states: { 'todo.home_keeper_tasks': entity } };
    elsewhere('r', true);
    await waitFor(() => boxes(all) === '-xoox');
    expect(q('[data-step-check="r"]')).toBe(box);
  });

  it('shows the new text of a step that another person changed', async () => {
    const { q, elsewhere } = await mount(GROUP);
    const steps = GROUP.steps.map((s) => (s.id === 'r' ? { ...s, text: 'Sand' } : s));
    elsewhere('r', true, { steps });
    await waitFor(() => q('.hk-step:has([data-step-check="r"]) span').textContent === 'Sand');
  });

  it('draws the page again when a load changes more than checks', async () => {
    const { q, elsewhere, all } = await mount(GROUP);
    const box = q('[data-step-check="r"]');
    elsewhere('r', true, { name: 'Another name' });
    await waitFor(() => boxes(all) === '-xoox' && q('[data-step-check="r"]') !== box);
    expect(q('.hk-asset-head').textContent).toContain('Another name');
  });

  it('shows a check that came while the panel was off the page', async () => {
    const { panel, all, elsewhere } = await mount(GROUP);
    panel.remove();
    elsewhere('r', true);
    document.body.appendChild(panel);
    await waitFor(() => boxes(all) === '-xoox');
  });

  it('starts a new wait when it comes back to the page during a wait', async () => {
    const { panel, all, elsewhere, loads } = await mount(GROUP);
    vi.useFakeTimers();
    const before = loads();
    elsewhere('r', true);
    await vi.advanceTimersByTimeAsync(200);
    panel.remove();
    document.body.appendChild(panel);
    await vi.advanceTimersByTimeAsync(200);
    expect(loads()).toBe(before);
    await vi.advanceTimersByTimeAsync(100);
    expect(boxes(all)).toBe('-xoox');
    expect(loads()).toBe(before + 1);
  });

  it('ends the wait when a load starts, so the next push waits the full time', async () => {
    const { panel, elsewhere, loads } = await mount(GROUP);
    vi.useFakeTimers();
    const before = loads();
    elsewhere('r', true);
    await panel._refresh();
    expect(loads()).toBe(before + 1);
    await vi.advanceTimersByTimeAsync(200);
    elsewhere('r', false);
    await vi.advanceTimersByTimeAsync(200);
    expect(loads()).toBe(before + 1);
    await vi.advanceTimersByTimeAsync(100);
    expect(loads()).toBe(before + 2);
  });

  it('loads 1 time for its own save, whose push comes before the answer', async () => {
    const { panel, elsewhere, loads } = await mount(GROUP);
    vi.useFakeTimers();
    const before = loads();
    elsewhere('r', true);
    await vi.advanceTimersByTimeAsync(50);
    await panel._refresh();
    await vi.advanceTimersByTimeAsync(400);
    expect(loads()).toBe(before + 1);
  });

  it('a push during a tap waits for the answer, and then there is 1 load', async () => {
    const { all, answer, tap, elsewhere, loads } = await held();
    const before = loads();
    tap('b');
    elsewhere('r', true);
    // Longer than the wait of a push.
    await new Promise((r) => setTimeout(r, 400));
    expect(loads()).toBe(before);
    await answer(0);
    await waitFor(() => boxes(all) === '-xxox');
    await new Promise((r) => setTimeout(r, 400));
    expect(loads()).toBe(before + 1);
  });

  it('loads the data again after the last answer, also after a failure', async () => {
    for (const good of [true, false]) {
      const { answer, tap, loads } = await held();
      const before = loads();
      tap('b');
      tap('c');
      await answer(0, good);
      expect(loads()).toBe(before);
      await answer(1, good);
      await waitFor(() => loads() === before + 1);
    }
  });

  it('shows the same count on each surface', async () => {
    const item = fc.record({ done: fc.boolean(), indent: fc.constantFrom(0, 1) });
    const lists = fc.array(item, { minLength: 1, maxLength: 8 });
    const property = fc.asyncProperty(lists, async (list) => {
      const steps = list.map((s, i) => ({ id: `s${i}`, text: `S${i}`, ...s, indent: i && s.indent }));
      // By hand: a step counts when the next one is not its sub-step.
      const leaves = steps.filter((s, i) => s.indent || !steps[i + 1]?.indent);
      const done = leaves.filter((s) => s.done).length;
      const n = leaves.length;
      const { panel, q } = await mount({ steps });
      const word = n === 1 ? 'step' : 'steps';
      expect(q('.hk-steps-count').textContent).toBe(`Steps completed: ${done} of ${n}`);
      expect(q('.hk-subtab[data-tab="steps"] .hk-subtab-count').textContent).toBe(`${done}/${n}`);
      expect(q('.hk-asset-head .hk-steps-chip').getAttribute('label')).toBe(`${done} of ${n} ${word}`);
      const meter = q('.hk-steps-progress .hk-meter');
      expect(meter.getAttribute('aria-valuenow')).toBe(String(done));
      expect(meter.getAttribute('aria-valuemax')).toBe(String(n));
      if (done < n) {
        await panel._complete(panel._tasks[0]);
        expect(scrim().textContent).toContain(`Steps completed: ${done} of ${n}`);
        press('Cancel');
      }
      panel.route = { prefix: '/home-keeper', path: '/tasks' };
      await waitFor(() => q('#hk-list .hk-steps-chip'));
      expect(q('#hk-list .hk-steps-chip').getAttribute('label')).toBe(`${done}/${n} ${word}`);
      panel.remove();
    });
    await fc.assert(property, { numRuns: 15 });
    // Each case mounts a panel, so a busy computer needs more than the usual 5 s.
  }, 120_000);

  it('shows what is stored after 1 of 2 taps failed', async () => {
    const { answer, tap } = await held();
    tap('b');
    tap('p');
    expect(await answer(0, true)).toBe('xxxxo');
    expect(await answer(1, false)).toBe('-xxoo');
  });

  it('offers Add steps on a task with no steps', async () => {
    const { q, all } = await mount({ steps: [] });
    expect(q('#hk-steps-edit').textContent).toBe('Add steps');
    expect(all('[data-step-check], .hk-steps-progress, .hk-steps-chip')).toEqual([]);
    expect(q('.hk-subtab[data-tab="steps"] .hk-subtab-count')).toBeNull();
  });

  it('has no editor when the integration owns the list', async () => {
    const managed = { integration: 'glue', display_name: 'Glue', locked_fields: ['steps'] };
    const { q, all } = await mount({ managed_by: managed });
    expect(q('#hk-steps-edit')).toBeNull();
    expect(all('[data-step-check]')).toHaveLength(3);
  });

  it('saves 1 check, and shows it before the answer in the same box', async () => {
    let release;
    const { panel, sent, q } = await mount({}, {
      answer: (m) =>
        m.type.endsWith('check_step') ? new Promise((resolve) => (release = resolve)) : null,
    });
    const box = q('[data-step-check="b"]');
    box.click();
    expect(sent).toEqual([
      { type: 'home_keeper/check_step', task_id: 't1', step_id: 'b', done: true },
    ]);
    expect(q('.hk-steps-count').textContent).toBe('Steps completed: 2 of 3');
    expect(q('.hk-steps-progress span').style.width).toBe('66.7%');
    // A live load that comes before the answer keeps the check.
    await panel._refresh();
    expect(q('[data-step-check="b"]').checked).toBe(true);
    release();
    await waitFor(() => !panel._openChecks.length);
    expect(q('[data-step-check="b"]').checked).toBe(true);
    expect(q('.hk-subtab[data-tab="steps"] .hk-subtab-count').textContent).toBe('2/3');
  });

  it('puts the box back when the check fails', async () => {
    const { panel, q } = await mount({}, {
      answer: (m) => (m.type.endsWith('check_step') ? Promise.reject(new Error('no')) : null),
    });
    const toasts = [];
    panel.addEventListener('hass-notification', (e) => toasts.push(e.detail.message));
    q('[data-step-check="b"]').click();
    await waitFor(() => toasts.length);
    await waitFor(() => !q('[data-step-check="b"]').checked);
    expect(q('.hk-steps-count').textContent).toBe('Steps completed: 1 of 3');
  });
});

describe('the step editor', () => {
  async function edit(over) {
    const m = await mount(over);
    m.q('#hk-steps-edit').click();
    await waitFor(() => m.q('.hk-step-add input'));
    return m;
  }

  it('adds, changes and moves steps, and sends no check', async () => {
    const { sent, q, all, panel } = await edit();
    type(q('.hk-step-add input'), 'Check the roof');
    q('.hk-step-add input').dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter' }));
    expect(texts(all)).toEqual([...TASK.steps.map((s) => s.text), 'Check the roof']);
    type(q('[data-step-row="b"] input'), 'Cover the pool pump');
    q('[data-step-row="b"] .hk-step-up').click();
    // The step is at the top now, so its Down button has the keyboard.
    expect(panel.shadowRoot.activeElement.closest('[data-step-row]').dataset.stepRow).toBe('b');
    expect(panel.shadowRoot.activeElement.className).toBe('hk-step-down');
    q('.hk-steps-save').click();
    await waitFor(() => saved(sent).length);
    expect(scrim()).toBeNull();
    expect(JSON.stringify(saved(sent)[0])).not.toContain('"done"');
    expect(saved(sent)[0]).toMatchObject({ task_id: 't1' });
    const list = saved(sent)[0].steps ?? saved(sent)[0].updates.steps;
    expect(list).toEqual([
      { id: 'b', text: 'Cover the pool pump', indent: 0 },
      { id: 'a', text: 'Drain <b>hose</b>', indent: 0 },
      { id: 'c', text: 'Close the tap', indent: 0 },
      { text: 'Check the roof', indent: 0 },
    ]);
    await waitFor(() => !q('.hk-steps-editor'));
  });

  it('turns a pasted list into 1 step for each line', async () => {
    const { q, all } = await edit({ steps: [] });
    const paste = new Event('paste', { cancelable: true });
    paste.clipboardData = { getData: () => 'One\nTwo\n\nThree\n' };
    q('.hk-step-add input').dispatchEvent(paste);
    expect(paste.defaultPrevented).toBe(true);
    expect(texts(all)).toEqual(['One', 'Two', 'Three']);
  });

  it('leaves a pasted line to the text box', async () => {
    const { q, all } = await edit({ steps: [] });
    const paste = new Event('paste', { cancelable: true });
    paste.clipboardData = { getData: () => 'One\n' };
    q('.hk-step-add input').dispatchEvent(paste);
    expect(paste.defaultPrevented).toBe(false);
    expect(texts(all)).toEqual([]);
  });

  /** The rows of the editor, with `>` before an indented one. */
  const levels = (all) =>
    all('.hk-step-row').map(
      (li) => (li.classList.contains('hk-step-indented') ? '>' : '') + li.dataset.stepRow,
    );
  /** Press Tab in the text of a row with the cursor at *from* to *to*. */
  function tab(q, key, { from = 0, to = from, ...init } = {}) {
    const input = q(`[data-step-row="${key}"] input`);
    input.setSelectionRange(from, to);
    const e = new KeyboardEvent('keydown', { key: 'Tab', cancelable: true, ...init });
    input.dispatchEvent(e);
    return e.defaultPrevented;
  }

  it('indents a step with its button, and sends the indent', async () => {
    const { sent, q, all, panel } = await edit();
    const button = () => q('[data-step-row="b"] .hk-step-indent');
    expect(q('[data-step-row="a"] .hk-step-indent').hasAttribute('disabled')).toBe(true);
    expect(button().hasAttribute('disabled')).toBe(false);
    expect(button().getAttribute('label')).toBe('Indent "Cover the pump"');
    button().click();
    expect(levels(all)).toEqual(['a', '>b', 'c']);
    expect(button().getAttribute('label')).toBe('Remove the indent of "Cover the pump"');
    expect(panel.shadowRoot.activeElement).toBe(button());
    q('.hk-steps-save').click();
    await waitFor(() => saved(sent).length);
    const list = saved(sent)[0].steps ?? saved(sent)[0].updates.steps;
    expect(list.map((s) => s.indent)).toEqual([0, 1, 0]);
  });

  it('turns off the indent of a step that has an indented step below it', async () => {
    const { q, all } = await edit();
    q('[data-step-row="c"] .hk-step-indent').click();
    expect(q('[data-step-row="b"] .hk-step-indent').hasAttribute('disabled')).toBe(true);
    // The last group cannot go down, also when its first row is not the last row.
    expect(q('[data-step-row="b"] .hk-step-down').hasAttribute('disabled')).toBe(true);
    q('[data-step-row="c"] .hk-step-indent').click();
    expect(levels(all)).toEqual(['a', 'b', 'c']);
  });

  it('indents with Tab at the start of the text, and goes back with Shift+Tab', async () => {
    const { q, all, panel } = await edit();
    expect(tab(q, 'b')).toBe(true);
    expect(levels(all)).toEqual(['a', '>b', 'c']);
    const input = q('[data-step-row="b"] input');
    expect(panel.shadowRoot.activeElement).toBe(input);
    expect([input.selectionStart, input.selectionEnd]).toEqual([0, 0]);
    expect(tab(q, 'b'), 'an indented step lets Tab go on').toBe(false);
    expect(tab(q, 'b', { shiftKey: true })).toBe(true);
    expect(levels(all)).toEqual(['a', 'b', 'c']);
    expect(tab(q, 'b', { shiftKey: true })).toBe(false);
  });

  it.each([
    ['the cursor in the text', 'b', { from: 3 }],
    ['the full text selected', 'b', { from: 0, to: 14 }],
    ['the first step', 'a', {}],
    ['Ctrl', 'b', { ctrlKey: true }],
    ['Alt', 'b', { altKey: true }],
    ['the Windows or Command key', 'b', { metaKey: true }],
    ['another key', 'b', { key: 'ArrowRight' }],
  ])('leaves Tab to the browser with %s', async (_name, key, init) => {
    const { q, all } = await edit();
    expect(tab(q, key, init)).toBe(false);
    expect(levels(all)).toEqual(['a', 'b', 'c']);
  });

  it('leaves Tab to the browser in an empty text', async () => {
    const { q, all } = await edit();
    type(q('[data-step-row="b"] input'), '');
    expect(tab(q, 'b')).toBe(false);
    expect(levels(all)).toEqual(['a', 'b', 'c']);
  });

  it('labels each button with its step, and turns off a move past an end', async () => {
    const { q } = await edit();
    expect(q('[data-step-row="b"] .hk-step-up').getAttribute('label')).toBe(
      'Move "Cover the pump" up',
    );
    expect(q('[data-step-row="b"] .hk-step-remove').getAttribute('label')).toBe(
      'Remove "Cover the pump"',
    );
    expect(q('[data-step-row="a"] .hk-step-up').hasAttribute('disabled')).toBe(true);
    expect(q('[data-step-row="a"] .hk-step-down').hasAttribute('disabled')).toBe(false);
    expect(q('[data-step-row="c"] .hk-step-down').hasAttribute('disabled')).toBe(true);
  });

  it('asks 1 time before a save that removes stored steps', async () => {
    const { sent, q } = await edit();
    q('[data-step-row="a"] .hk-step-remove').click();
    q('.hk-steps-save').click();
    expect(scrim().querySelector('#hk-confirm-title').textContent).toContain('Drain <b>hose</b>');
    press('Cancel');
    expect(sent).toEqual([]);
    expect(q('.hk-steps-editor'), 'the draft stays').toBeTruthy();

    q('[data-step-row="b"] .hk-step-remove').click();
    q('.hk-steps-save').click();
    expect(scrim().querySelector('#hk-confirm-title').textContent).toBe('Remove 2 steps?');
    press('Remove steps');
    await waitFor(() => saved(sent).length);
    await waitFor(() => !q('.hk-steps-editor'));
  });

  it('removes a new row with no question', async () => {
    const { sent, q, all } = await edit();
    type(q('.hk-step-add input'), 'New');
    q('.hk-step-add-btn').click();
    all('.hk-step-row').at(-1).querySelector('.hk-step-remove').click();
    q('.hk-steps-save').click();
    expect(scrim()).toBeNull();
    await waitFor(() => saved(sent).length);
  });

  it('saves the text that is still in the add box', async () => {
    const { sent, q } = await edit({ steps: [] });
    type(q('.hk-step-add input'), 'Last one');
    q('.hk-steps-save').click();
    await waitFor(() => saved(sent).length);
    expect(JSON.stringify(saved(sent)[0])).toContain('"steps":[{"text":"Last one","indent":0}]');
  });

  it('says why it cannot save', async () => {
    const { sent, q } = await edit();
    type(q('[data-step-row="b"] input'), ' ');
    q('.hk-steps-save').click();
    expect(q('.hk-steps-error[role="alert"]').textContent).toBe(
      'Enter text for each step, or remove the empty step.',
    );
    expect(sent).toEqual([]);
  });

  it('closes with its page, and the next page loads a change that waited', async () => {
    const { panel, q, elsewhere, loads } = await edit();
    type(q('[data-step-row="b"] input'), 'Changed');
    const before = loads();
    elsewhere('b', true);
    await new Promise((r) => setTimeout(r, 20));
    // The draft stays while the editor is open.
    expect(loads()).toBe(before);
    expect(q('[data-step-row="b"] input').value).toBe('Changed');
    panel.route = { prefix: '/home-keeper', path: '/tasks/t1/schedule' };
    expect(panel._stepEdit).toBeNull();
    expect(panel._isOpen('steps')).toBe(false);
    await waitFor(() => loads() > before);
    panel.route = { prefix: '/home-keeper', path: '/tasks/t1/steps' };
    await waitFor(() => q('[data-step-check="b"]')?.checked);
    expect(q('.hk-steps-editor')).toBeNull();
    expect(q('.hk-step:has([data-step-check="b"]) span').textContent).toBe('Cover the pump');
  });

  it('drops the draft on Cancel', async () => {
    const { sent, q, all } = await edit();
    type(q('[data-step-row="b"] input'), 'Changed');
    q('.hk-steps-cancel').click();
    await waitFor(() => all('[data-step-check]').length === 3);
    expect(all('.hk-step span')[1].textContent).toBe('Cover the pump');
    expect(sent).toEqual([]);
  });
});

describe('Done with open steps', () => {
  it('asks first, and completes on Complete task', async () => {
    const { panel, sent } = await mount();
    await panel._complete(panel._tasks[0]);
    expect(scrim().querySelector('#hk-confirm-title').textContent).toBe(
      'Complete "Winter prep" with 2 open steps?',
    );
    press('Cancel');
    expect(sent).toEqual([]);
    await panel._complete(panel._tasks[0]);
    press('Complete task');
    await waitFor(() => sent.length);
    expect(sent[0]).toMatchObject({ type: 'home_keeper/complete_task', task_id: 't1' });
  });

  it('reads the task as it is now, and not as the action sheet got it', async () => {
    const { panel, sent, elsewhere, loads } = await mount();
    const old = structuredClone(panel._tasks[0]);
    const before = loads();
    elsewhere('b', true);
    elsewhere('c', true);
    await waitFor(() => loads() > before && panel._tasks[0].steps.every((s) => s.done));
    await panel._complete(old);
    expect(scrim()).toBeNull();
    expect(sent.map((m) => m.type)).toEqual(['home_keeper/complete_task']);
  });

  it('counts the taps that wait for an answer', async () => {
    const { panel, q } = await mount({}, {
      answer: (m) => (/check_step/.test(m.type) ? new Promise(() => {}) : null),
    });
    q('[data-step-check="b"]').click();
    await panel._complete(panel._tasks[0]);
    expect(scrim().textContent).toContain('Steps completed: 2 of 3');
  });

  it('completes at once when each step is done', async () => {
    const { panel, sent } = await mount({ steps: [{ id: 'a', text: 'A', done: true }] });
    await panel._complete(panel._tasks[0]);
    expect(scrim()).toBeNull();
    expect(sent.map((m) => m.type)).toEqual(['home_keeper/complete_task']);
  });

  it('asks before the dialog for the details', async () => {
    const { panel, sent } = await mount({ completion_detail: 'required' });
    await panel._complete(panel._tasks[0]);
    expect(scrim()).toBeTruthy();
    expect(panel._isOpen('completion')).toBe(false);
    press('Complete task');
    await waitFor(() => panel._isOpen('completion'));
    expect(sent).toEqual([]);
  });

  it('shows the count in the task list', async () => {
    const { all } = await mount({}, { path: '/tasks' });
    expect(all('.hk-steps-chip').map((c) => c.getAttribute('label'))).toEqual(['1/3 steps']);
  });

  it('shows the count of a past Done in the history', async () => {
    const entry = { ts: '2026-09-24T07:00:00+00:00', steps_checked: ['a', 'b'], steps_total: 3 };
    const { q } = await mount({ completions: [entry] }, { path: '/tasks/t1/history' });
    await waitFor(() => q('.hk-hist-list'));
    expect(q('.hk-hist-list').textContent).toContain('2 of 3 steps');
  });
});
