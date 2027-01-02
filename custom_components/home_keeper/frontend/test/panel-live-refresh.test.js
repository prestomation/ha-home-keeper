import * as fc from 'fast-check';
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';
import { definePanelStubs, makeHass, mountPanel, waitFor } from './panel-harness.js';

/**
 * A change on another surface that arrives while the panel loads, or before a load
 * that fails, must still reach the screen. The panel loads again after such a load.
 */

beforeAll(definePanelStubs);

afterEach(() => {
  document.body.innerHTML = '';
  localStorage.clear();
  vi.restoreAllMocks();
});

const task = (name) => ({
  id: 'A',
  name,
  recurrence_type: 'floating',
  interval: 3,
  unit: 'months',
  enabled: true,
});

/** Give *hass* the `home_keeper/subscribe` push. The list gets its callback. */
function withPushes(hass) {
  const pushes = [];
  hass.connection = {
    subscribeMessage: async (cb, msg) => {
      if (msg.type === 'home_keeper/subscribe') {
        pushes.push(cb);
        // The first message comes with the subscription, and it is no change.
        cb({});
      }
      return () => {};
    },
  };
  return pushes;
}

/**
 * A panel whose `get_tasks` answers only when the test says so. `server` is the task
 * name that the store holds now. A load reads it when the request arrives, as the
 * store does.
 */
async function setup() {
  const hass = makeHass({ tasks: [task('v0')] });
  const pushes = withPushes(hass);
  // `ended` counts the loads that answered. At most 1 load runs, so they end in order.
  const ctl = { server: 'v0', pending: [], loads: 0, ended: 0 };
  const base = hass.callWS;
  hass.callWS = (msg) => {
    if (msg.type !== 'home_keeper/get_tasks') return base(msg);
    ctl.loads++;
    const tasks = [task(ctl.server)];
    return new Promise((resolve, reject) => {
      ctl.pending.push({
        ok: () => {
          ctl.ended++;
          resolve({ tasks });
        },
        fail: () => {
          ctl.ended++;
          reject(new Error('boom'));
        },
        // The config entry reloads. The load asks again on its own, so it has not ended.
        notLoaded: () => reject(Object.assign(new Error('reload'), { code: 'not_loaded' })),
      });
    });
  };
  // The first load answers at once, so the panel mounts.
  const mounted = mountPanel('/tasks', hass);
  await waitFor(() => ctl.pending.length === 1);
  ctl.pending.shift().ok();
  const { panel } = await mounted;
  let stamp = 0;
  ctl.change = (name) => {
    ctl.server = name;
    stamp++;
    panel.hass = {
      ...hass,
      states: { 'todo.home_keeper_tasks': { last_updated: `2026-10-01T10:00:0${stamp}Z` } },
    };
    // The store sends its push for each save too.
    for (const cb of pushes) cb({});
  };
  ctl.shown = () => panel._tasks.map((t) => t.name).join();
  return { panel, ctl };
}

/** Let the answered load run its `finally` and any load that it starts. */
const settle = () => new Promise((r) => setTimeout(r, 30));

describe('live refresh: a change during a load', () => {
  it('a change does not clear a stock number that the user types', async () => {
    const asset = {
      id: 'a1',
      name: 'Fridge',
      parts: [{ id: 'p1', name: 'Filter', stock: 5, reorder_at: 2 }],
    };
    const hass = makeHass({ tasks: [], assets: [asset] });
    const { panel } = await mountPanel('/appliances/a1/parts', hass);
    const box = () => panel.shadowRoot.querySelector('.hk-stock-input');
    await waitFor(box);
    const change = (n) => {
      panel.hass = {
        ...hass,
        states: { 'todo.home_keeper_tasks': { last_updated: `2026-10-01T10:00:0${n}Z` } },
      };
    };
    const loads = vi.spyOn(panel, '_reload');
    box().focus();
    box().value = '12';
    change(1);
    await settle();
    expect(loads).not.toHaveBeenCalled();
    expect(box().value).toBe('12');
    // The keyboard leaves the box, so the change that waited loads.
    box().value = '5';
    box().blur();
    await waitFor(() => loads.mock.calls.length);
    expect(loads).toHaveBeenCalledTimes(1);
  });

  describe('a number that the user types while a load runs', () => {
    const PARTS = [
      { id: 'p1', name: 'Filter', stock: 5, reorder_at: 2 },
      { id: 'p2', name: 'Seal', stock: 8, reorder_at: 2 },
    ];

    /** The stock boxes of 2 parts. `answer` ends the load or the save that waits. */
    async function open() {
      const parts = structuredClone(PARTS);
      const asset = { id: 'a1', name: 'Fridge', metadata: [], parts };
      const hass = { ...makeHass({ assets: [asset] }), user: { is_admin: true } };
      const base = hass.callWS;
      const saves = [];
      const waits = [];
      const backend = { down: false };
      let hold = false;
      hass.callWS = async (msg) => {
        if (hold && /get_tasks|adjust_part_stock/.test(msg.type)) {
          await new Promise((r) => waits.push(r));
        }
        if (backend.down && /get_tasks/.test(msg.type)) throw new Error('down');
        // A copy, as from a real backend: the panel must not see a save before its load.
        if (msg.type !== 'home_keeper/adjust_part_stock') return structuredClone(await base(msg));
        saves.push([msg.part_id, msg.delta]);
        const part = parts.find((x) => x.id === msg.part_id);
        part.stock += msg.delta;
        return { asset: structuredClone(asset) };
      };
      const { panel } = await mountPanel('/appliances/a1/parts', hass);
      const box = (id) => panel.shadowRoot.querySelector(`#hk-stock-${id}`);
      await waitFor(() => box('p1'));
      hold = true;
      const answer = async () => {
        await waitFor(() => waits.length);
        waits.shift()();
        await settle();
      };
      const type = (id, text) => {
        box(id).focus();
        box(id).value = text;
        box(id).dispatchEvent(new Event('input'));
      };
      const enter = (id) => box(id).dispatchEvent(new Event('change'));
      return { panel, parts, saves, backend, box, answer, type, enter };
    }

    it('keeps the box, and draws the page when the keyboard leaves it', async () => {
      const { panel, parts, saves, box, answer, type } = await open();
      void panel._refresh(true);
      type('p1', '12');
      const typed = box('p1');
      parts[1].stock = 7;
      await answer();
      expect(box('p1'), 'a render would make a new box').toBe(typed);
      expect(typed.value).toBe('12');
      // The user puts the old number back and leaves, so nothing is saved.
      typed.value = '5';
      typed.blur();
      expect(await waitFor(() => box('p2').value === '7'), 'the load shows').toBeTruthy();
      expect(saves).toEqual([]);
    });

    it('keeps it through the save of another part', async () => {
      const { saves, box, answer, type, enter } = await open();
      type('p2', '9');
      enter('p2');
      type('p1', '12');
      const typed = box('p1');
      await answer(); // the save
      await answer(); // the load after it
      expect(saves).toEqual([['p2', 1]]);
      expect(box('p1')).toBe(typed);
      expect(typed.value).toBe('12');
    });

    it('leaves the page alone until the click that left the box is complete', async () => {
      const { panel, box, answer, type } = await open();
      void panel._refresh(true);
      type('p1', '12');
      await answer();
      const inc = panel.shadowRoot.querySelectorAll('.hk-stock-inc')[1];
      // The mouse goes down on a button, and the box loses the keyboard. A render before
      // the mouse goes up would remove the button, and the browser then sends no click.
      box('p1').value = '5';
      box('p1').blur();
      await new Promise((r) => setTimeout(r, 150));
      expect(inc.isConnected).toBe(true);
      expect(await waitFor(() => !inc.isConnected), 'the render comes later').toBeTruthy();
    });

    it('waits again if the user goes to another box and types there', async () => {
      const { panel, box, answer, type } = await open();
      void panel._refresh(true);
      type('p1', '12');
      await answer();
      box('p1').value = '5';
      box('p1').blur();
      type('p2', '9');
      const typed = box('p2');
      await new Promise((r) => setTimeout(r, 450));
      expect(box('p2')).toBe(typed);
      expect(typed.value).toBe('9');
    });

    it('waits before the first key too, and draws after the number is entered', async () => {
      const { panel, parts, box, answer, type, enter } = await open();
      void panel._refresh(true);
      box('p1').focus();
      const entered = box('p1');
      parts[1].stock = 7;
      await answer();
      expect(box('p1'), 'the selected text stays').toBe(entered);
      type('p1', '6');
      enter('p1');
      box('p1').blur();
      await answer(); // the save
      await answer(); // the load after it
      expect(await waitFor(() => box('p1') !== entered), 'a new box').toBeTruthy();
      expect([box('p1').value, box('p2').value]).toEqual(['6', '7']);
    });

    it('shows the stored count in the box after a save that the store limits', async () => {
      const { parts, box, answer, type, enter } = await open();
      type('p1', '6');
      enter('p1');
      await settle();
      parts[0].stock = 8; // another person adds 3 before the save arrives
      await answer();
      expect(box('p1').value).toBe('9');
    });

    it('draws the page after a saved step of the number, with the keyboard in the box', async () => {
      const { panel, box, answer, type, enter } = await open();
      const low = () => panel.shadowRoot.textContent.includes('Out of stock');
      type('p1', '0');
      enter('p1');
      const stepped = box('p1');
      await answer(); // the save
      await answer(); // the load after it
      expect(box('p1')).not.toBe(stepped);
      expect(low()).toBe(true);
    });

    it('waits again at the next key after a saved step', async () => {
      const { box, answer, type, enter } = await open();
      type('p1', '6');
      enter('p1');
      await answer(); // the save
      const stepped = box('p1');
      stepped.dispatchEvent(new KeyboardEvent('keydown', { key: '1' }));
      await answer(); // the load after it
      expect(box('p1')).toBe(stepped);
    });

    it('does not show the old number between the save and its load', async () => {
      const { panel, box, answer, type, enter } = await open();
      void panel._refresh(true);
      type('p1', '12');
      await answer();
      enter('p1');
      box('p1').blur();
      await answer(); // the save
      await new Promise((r) => setTimeout(r, 450));
      expect(box('p1').value).toBe('12');
      await answer(); // the load after it
      expect(box('p1').value).toBe('12');
    });

    it('draws after the user leaves, also if the next load fails with no message', async () => {
      const { panel, backend, box, answer, type } = await open();
      vi.spyOn(console, 'error').mockImplementation(() => {});
      type('p1', '12');
      const typed = box('p1');
      panel._renderLate();
      panel._loadError = true; // the load before this one failed too
      backend.down = true;
      void panel._refresh(true);
      typed.value = '5';
      typed.blur();
      await new Promise((r) => setTimeout(r, 450));
      expect(box('p1'), 'the load still runs').toBe(typed);
      await answer();
      expect(await waitFor(() => box('p1') !== typed), 'the render comes').toBeTruthy();
    });

    it('draws under a form that was open when the wait began', async () => {
      const { panel, box, type } = await open();
      panel._openEditAsset(panel._assets[0]);
      type('p1', '12');
      const typed = box('p1');
      panel._renderLate();
      typed.value = '5';
      typed.blur();
      expect(await waitFor(() => box('p1') !== typed), 'the render comes').toBeTruthy();
    });

    it('keeps it at the end of other work, such as an upload', async () => {
      const { panel, box, type } = await open();
      type('p1', '12');
      const typed = box('p1');
      panel._renderLate();
      expect(box('p1')).toBe(typed);
      typed.value = '5';
      typed.blur();
      expect(await waitFor(() => box('p1') !== typed), 'the render comes').toBeTruthy();
    });

    it('keeps the place of the caret in the search box', async () => {
      const { panel } = await open();
      await panel._navigate?.('/appliances');
      const root = panel.shadowRoot;
      const search = () => root.querySelector('.hk-search-input');
      expect(search()).toBeTruthy();
      panel._setQuery('Fri');
      await waitFor(() => search().value === 'Fri');
      search().focus();
      search().setSelectionRange(2, 2);
      const old = search();
      panel._render();
      expect(search()).not.toBe(old);
      expect([search().selectionStart, search().selectionEnd]).toEqual([2, 2]);
    });

    it('keeps it through a save of the same part', async () => {
      const { saves, box, answer, type, enter } = await open();
      type('p1', '6');
      enter('p1');
      await settle();
      type('p1', '12');
      await answer();
      await answer();
      expect(saves).toEqual([['p1', 1]]);
      expect(box('p1').value).toBe('12');
    });
  });

  it('a second change just after the load of the first one loads too', async () => {
    // 2 quick steps of the stock on a phone (#553). The state of the second one can look
    // like the echo of the first load, but its push does not.
    const { ctl } = await setup();
    for (const name of ['v1', 'v2']) {
      ctl.change(name);
      await waitFor(() => ctl.pending.length === 1);
      expect(ctl.pending, `a load for ${name}`).toHaveLength(1);
      ctl.pending.shift().ok();
      await settle();
      expect(ctl.shown()).toBe(name);
    }
  });

  it('a change just after the load that a closed form started loads too', async () => {
    const { panel, ctl } = await setup();
    panel._openCreate();
    ctl.change('v1');
    await settle();
    expect(ctl.pending, 'the change waits for the form').toHaveLength(0);
    panel._closeForm();
    await waitFor(() => ctl.pending.length === 1);
    ctl.pending.shift().ok();
    await settle();
    expect(ctl.shown()).toBe('v1');
    ctl.change('v2');
    await waitFor(() => ctl.pending.length === 1);
    expect(ctl.pending, 'a load for v2').toHaveLength(1);
    ctl.pending.shift().ok();
    await settle();
    expect(ctl.shown()).toBe('v2');
  });

  it('an action does not join a load that started before its write', async () => {
    const { panel, ctl } = await setup();
    // A load starts, and reads the store as it is now (v0).
    void panel._refresh();
    await waitFor(() => ctl.pending.length === 1);
    // An action writes, then waits for a refresh.
    ctl.server = 'v1';
    let done = false;
    const action = panel._refresh().then(() => (done = true));
    ctl.pending.shift().ok();
    await settle();
    expect(done, 'the action must wait for a load that started after its write').toBe(false);
    await waitFor(() => ctl.pending.length === 1);
    expect(ctl.pending.length, 'a second load should start').toBe(1);
    ctl.pending.shift().ok();
    await action;
    expect(ctl.shown()).toBe('v1');
  });

  it('starts 1 more load for many actions during the same load', async () => {
    const { panel, ctl } = await setup();
    void panel._refresh();
    await waitFor(() => ctl.pending.length === 1);
    const actions = [panel._refresh(), panel._refresh()];
    ctl.pending.shift().ok();
    await settle();
    expect(ctl.pending.length).toBe(1);
    ctl.pending.shift().ok();
    await Promise.all(actions);
    await settle();
    expect(ctl.pending.length).toBe(0);
  });

  it('loads again after a load that started before the change', async () => {
    const { panel, ctl } = await setup();
    // StartLoad: an action's refresh reads the store as it is now (v0).
    void panel._refresh();
    await waitFor(() => ctl.pending.length === 1);
    // Push: another device changes the task while that load runs.
    ctl.change('v1');
    ctl.pending.shift().ok();
    await settle();
    // The panel must load again, because the load read v0.
    await waitFor(() => ctl.pending.length === 1);
    expect(ctl.pending.length, 'a second load should start').toBe(1);
    ctl.pending.shift().ok();
    await settle();
    expect(ctl.shown()).toBe('v1');
  });

  it('loads again on a later push after a failed load', async () => {
    const { panel, ctl } = await setup();
    void panel._refresh();
    await waitFor(() => ctl.pending.length === 1);
    ctl.change('v1');
    ctl.pending.shift().fail();
    await settle();
    // No retry starts at once, so a broken backend does not get a loop of loads.
    expect(ctl.pending.length).toBe(0);
    // The next hass push after the retry wait loads the change.
    panel._live = { ...panel._live, retryAt: 0 };
    panel.hass = { ...panel.hass };
    await waitFor(() => ctl.pending.length === 1);
    expect(ctl.pending.length, 'a load should start on the next push').toBe(1);
    ctl.pending.shift().ok();
    await settle();
    expect(ctl.shown()).toBe('v1');
  });
});

describe('a backend that keeps failing', () => {
  it('tells the user 1 time, and tells again for an action or a new failure', async () => {
    vi.spyOn(console, 'error').mockImplementation(() => {});
    const { panel, ctl } = await setup();
    const toasts = [];
    panel.addEventListener('hass-notification', (e) => toasts.push(e.detail.message));
    const render = vi.spyOn(panel, '_render');
    const end = async (how) => {
      await waitFor(() => ctl.pending.length === 1);
      ctl.pending.shift()[how]();
      await settle();
    };
    /** The retry wait ends, and Home Assistant pushes a state that is not ours. */
    const retry = async (how) => {
      panel._live = { ...panel._live, retryAt: 0 };
      panel.hass = { ...panel.hass };
      await end(how);
    };
    void panel._refresh();
    await end('fail');
    expect(toasts).toHaveLength(1);
    render.mockClear();
    await retry('fail');
    await retry('fail');
    expect(toasts, 'no toast for a repeated failure').toHaveLength(1);
    await retry('notLoaded');
    await end('fail');
    expect(toasts, 'no toast when that load asked 2 times').toHaveLength(1);
    expect(render, 'no render for a repeated failure').not.toHaveBeenCalled();
    void panel._refresh();
    await end('fail');
    expect(toasts, 'an action of the user gets its own toast').toHaveLength(2);
    ctl.server = 'v1';
    render.mockClear();
    await retry('ok');
    expect(ctl.shown()).toBe('v1');
    expect(render, 'the good load draws').toHaveBeenCalled();
    ctl.change('v2');
    await end('fail');
    expect(toasts, 'a new failure after a good load').toHaveLength(3);
  });
});

describe('a load that ends after the user opened a form', () => {
  const list = (panel) => panel.shadowRoot.getElementById('hk-list').textContent;

  /** Start a load, open the create form, and answer the load with a new task name. */
  async function openDuringLoad() {
    const { panel, ctl } = await setup();
    void panel._refresh();
    await waitFor(() => ctl.pending.length === 1);
    panel._openCreate();
    const form = panel.shadowRoot.querySelector('#hk-task-form ha-form');
    expect(form, 'the create form should open').toBeTruthy();
    panel._tasks = [];
    ctl.pending.shift().ok();
    await settle();
    expect(ctl.shown(), 'the load should end').toBe('v0');
    return { panel, ctl, form };
  }

  it('leaves the form in place, and shows the data when the form closes', async () => {
    const { panel, form } = await openDuringLoad();
    expect(form.isConnected).toBe(true);
    panel._closeForm();
    await settle();
    expect(list(panel)).toContain('v0');
  });

  it('shows the data after an overlay that closes with no render', async () => {
    const { panel, ctl } = await setup();
    ctl.server = 'v1';
    void panel._refresh();
    await waitFor(() => ctl.pending.length === 1);
    panel._openOverlay('confirm');
    ctl.pending.shift().ok();
    await settle();
    expect(list(panel)).toContain('v0');
    panel._closeOverlay('confirm');
    await settle();
    expect(list(panel)).toContain('v1');
  });

  it('draws the open form again after an action of that form', async () => {
    const { panel, ctl } = await setup();
    panel._openCreate();
    const form = panel.shadowRoot.querySelector('#hk-task-form ha-form');
    const action = panel._refresh();
    await waitFor(() => ctl.pending.length === 1);
    ctl.pending.shift().ok();
    await action;
    expect(form.isConnected).toBe(false);
    expect(panel.shadowRoot.querySelector('#hk-task-form ha-form')).toBeTruthy();
  });
});

/*
 * Model test on the real panel. The model is the store's version; the screen is the
 * task name that the panel shows. The clock is fake, so the echo window and the retry
 * wait follow the commands. A change from another device comes after the echo window
 * when no load runs (see `refresh-machine.test.js`).
 */
describe('live refresh model on the real panel', () => {
  const ECHO_MS = 2000;
  const T0 = Date.UTC(2026, 9, 1, 10);
  /** Let the panel run its promises and timers. The clock does not move. */
  const ticks = async () => {
    for (let i = 0; i < 6; i++) await new Promise((r) => setTimeout(r, 0));
  };

  async function start() {
    const { panel, ctl } = await setup();
    let clock = Date.now();
    vi.spyOn(Date, 'now').mockImplementation(() => clock);
    let stamp = 0;
    const push = () => {
      panel.hass = {
        ...panel.hass,
        states: { 'todo.home_keeper_tasks': { last_updated: new Date(T0 + stamp).toISOString() } },
      };
    };
    return {
      panel,
      ctl,
      push,
      advance: (ms) => (clock += ms),
      bump: () => stamp++,
      version: 0,
      actions: [],
      stale: [],
    };
  }

  const cmd = (name, check, run) => ({
    check,
    async run(m) {
      await run(m);
      await ticks();
    },
    toString: () => name,
  });
  const idle = (m) => m.ctl.pending.length === 0;
  const commands = [
    fc.constant(cmd('Refresh', idle, (m) => void m.panel._refresh())),
    fc.constant(cmd('LoadOk', (m) => !idle(m), (m) => m.ctl.pending.shift().ok())),
    fc.constant(cmd('LoadFail', (m) => !idle(m), (m) => m.ctl.pending.shift().fail())),
    fc.constant(
      // The panel's own action: it writes, then waits for a refresh. The refresh must
      // not end before a load that started after the write has ended.
      cmd('Action', () => true, (m) => {
        m.ctl.server = `v${++m.version}`;
        const startedBefore = m.ctl.loads;
        m.actions.push(
          m.panel._refresh().then(() => {
            if (m.ctl.ended <= startedBefore) m.stale.push(m.ctl.server);
          }),
        );
      }),
    ),
    fc.constant(
      cmd('OtherDevice', () => true, (m) => {
        m.ctl.server = `v${++m.version}`;
        m.bump();
        m.advance(idle(m) ? ECHO_MS + 1 : 1);
        m.push();
      }),
    ),
    fc.constant(cmd('OpenForm', (m) => !m.panel._isOpen('taskForm'), (m) => m.panel._openEdit(task('x')))),
    fc.constant(cmd('CloseForm', (m) => m.panel._isOpen('taskForm'), (m) => m.panel._closeForm())),
    fc.integer({ min: 0, max: 15_000 }).map((ms) =>
      cmd(`Wait(${ms})`, () => true, (m) => {
        m.advance(ms);
        m.push();
      }),
    ),
  ];

  it('ends on the newest data after any sequence', async () => {
    vi.spyOn(console, 'error').mockImplementation(() => {});
    const runs = Math.max(5, Math.floor(fc.readConfigureGlobal().numRuns / 8));
    await fc.assert(
      fc.property(fc.commands(commands, { maxCommands: 12 }), async (cmds) => {
        document.body.innerHTML = '';
        const m = await start();
        try {
          await fc.asyncModelRun(() => ({ model: m, real: {} }), cmds);
          // The user goes idle, all waits end, and each load succeeds.
          if (m.panel._isOpen('taskForm')) m.panel._closeForm();
          m.advance(60_000);
          m.push();
          await ticks();
          for (let i = 0; i < 5 && !idle(m); i++) {
            m.ctl.pending.shift().ok();
            await ticks();
          }
          expect(idle(m), 'the loads should end').toBe(true);
          await Promise.all(m.actions);
          expect(m.stale, 'an action ended on a load from before its write').toEqual([]);
          expect(m.ctl.shown(), 'the screen should show the newest data').toBe(m.ctl.server);
        } finally {
          vi.mocked(Date.now).mockRestore();
        }
      }),
      { numRuns: runs },
    );
  }, 120_000);
});

describe('a stock change that no entity shows', () => {
  it('moves the buy task to Overdue at the push, for an appliance on a device', async () => {
    const buy = {
      ...task('Buy filter'),
      recurrence_type: 'triggered',
      next_due: '2026-01-01T00:00:00+00:00',
      source: { buy: { asset_id: 'a1', part_id: 'p1' } },
    };
    const part = { id: 'p1', name: 'Filter', type: 'consumable', stock: 1, reorder_at: 2 };
    const asset = { id: 'a1', name: 'Fridge', kind: 'existing', metadata: [], parts: [part] };
    const hass = makeHass({ tasks: [buy], assets: [asset] });
    const pushes = withPushes(hass);
    const { panel } = await mountPanel('/tasks', hass);
    const row = (bucket) =>
      panel.shadowRoot.querySelector(`.hk-group[data-bucket="${bucket}"] ha-card.hk-card`);
    expect(row('shopping')).toBeTruthy();
    expect(row('overdue')).toBeNull();
    expect(pushes).toHaveLength(1);
    asset.parts = [{ ...part, stock: 0 }];
    pushes[0]({});
    expect(await waitFor(() => row('overdue'))).toBeTruthy();
    expect(row('shopping')).toBeNull();
  });
});
