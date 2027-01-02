import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';
import { HomeKeeperCard } from '../src/card.ts';
import { setLanguage } from '../src/i18n.ts';
import { LOAD_RETRY_MS } from '../src/refresh-machine.ts';
import { definePanelStubs, makeHass, mountPanel, waitFor } from './panel-harness.js';

/**
 * Each surface that says "Overdue" holds the same tasks (#553).
 *
 * The panel and the card say it in many places: the section, its count, the pill, the
 * filter, the status chip, the red rail and the board dot. This test draws every mix of
 * due date, on or off, and stock on all of them, and compares each surface with a small
 * model. The model is written here and not imported, so an error in `isLateWork` shows
 * too.
 */

beforeAll(() => {
  definePanelStubs();
  if (!customElements.get('home-keeper-card')) {
    customElements.define('home-keeper-card', HomeKeeperCard);
  }
});

afterEach(() => {
  document.body.innerHTML = '';
  localStorage.clear();
  vi.restoreAllMocks();
});

const DAY = 86_400_000;
const at = (days) => new Date(Date.now() + days * DAY).toISOString();

/** 1 appliance with 1 part for each stock that a reminder can meet. */
const STOCK = { empty: 0, low: 1, full: 9, uncounted: undefined };
const ASSETS = [
  {
    id: 'a1',
    name: 'Water heater',
    parts: Object.entries(STOCK).map(([id, stock]) => ({ id, name: id, stock, reorder_at: 2 })),
  },
];

const DUE = [-3, -0.1, 2, 40, null];
/** `null` is ordinary work, and `gone` is a part that the appliance no longer has. */
const PARTS = [null, ...Object.keys(STOCK), 'gone'];
const EVERY_MIX = [
  ...DUE.flatMap((days) =>
    PARTS.flatMap((part) => [true, false].map((enabled) => ({ days, part, enabled }))),
  ),
  // A reminder that the user completed stays while its part is low or empty.
  ...PARTS.slice(1).flatMap((part) =>
    [true, false].map((enabled) => ({ days: null, part, enabled, bought: true })),
  ),
];
/** The ids of the reminders that the user completed. */
const boughtIds = (specs) =>
  specs.flatMap(({ bought, enabled }, i) => (bought && enabled ? [`t${i}`] : [])).sort();

const build = (specs) =>
  specs.map(({ days, enabled, part, bought }, i) => ({
    id: `t${i}`,
    name: `Task ${i}`,
    recurrence_type: part ? 'one-off' : 'floating',
    interval: 1,
    unit: 'months',
    next_due: days === null ? null : at(days),
    enabled,
    last_completed: bought ? at(-1) : null,
    completions: bought ? [{ ts: at(-1) }] : [],
    source: part ? { buy: { asset_id: 'a1', part_id: part } } : null,
  }));

/** The ids that the model calls late work. */
const lateIds = (specs) =>
  specs
    .flatMap(({ days, enabled, part }, i) =>
      enabled && days !== null && days < 0 && (part === null || part === 'empty') ? [`t${i}`] : [],
    )
    .sort();

const idsOf = (root, selector, attr) =>
  [...(root?.querySelectorAll(selector) ?? [])].map((el) => el.getAttribute(attr)).sort();

describe('every surface that says Overdue', () => {
  it('holds the same tasks on the panel, in each layout', async () => {
    const { panel } = await mountPanel('/', makeHass());
    const root = panel.shadowRoot;
    const cards = { rows: 'ha-card.hk-card', tiles: 'ha-card.hk-tile', board: '.hk-bcard' };
    const late = lateIds(EVERY_MIX);
    expect(late).toHaveLength(4);
    panel._tasks = build(EVERY_MIX);
    panel._assets = ASSETS;
    for (const [layout, card] of Object.entries(cards)) {
      panel._taskLayout = layout;
      panel._filter = 'all';
      panel._render();
      const section = root.querySelector('[data-bucket="overdue"]');
      expect(idsOf(section, `${card}[data-id]`, 'data-id'), `${layout} section`).toEqual(late);
      expect(section?.querySelector('.hk-group-count').textContent ?? '0').toBe(
        String(late.length),
      );
      expect(idsOf(root, `${card}.overdue`, 'data-id'), `${layout} rail or dot`).toEqual(late);
      const pill = root.querySelector('[data-seg-val="overdue"] .hk-seg-count');
      expect(pill.textContent.trim(), 'pill').toBe(String(late.length));
      const done = root.querySelector('[data-bucket="completed"]');
      expect(idsOf(done, `${card}[data-id]`, 'data-id'), `${layout} completed`).toEqual(
        boughtIds(EVERY_MIX),
      );
      if (layout !== 'board') {
        const red = [...root.querySelectorAll(`${card}[data-id]`)]
          .filter((el) => el.querySelector('.hk-status .hk-overdue'))
          .map((el) => el.getAttribute('data-id'));
        expect(red.sort(), `${layout} chip`).toEqual(late);
      }
      panel._filter = 'overdue';
      panel._render();
      expect(idsOf(root, `${card}[data-id]`, 'data-id'), `${layout} filter`).toEqual(late);
    }
  });

  it('holds the same tasks on the card', async () => {
    const card = document.createElement('home-keeper-card');
    card.setConfig({ type: 'custom:home-keeper-card', group_by: 'status', show_disabled: true });
    document.body.appendChild(card);
    card.hass = makeHass();
    await waitFor(() => card._loaded);
    const draw = (config) => {
      card.setConfig({ type: 'custom:home-keeper-card', show_disabled: true, ...config });
      card._render();
      return card.shadowRoot;
    };
    const late = lateIds(EVERY_MIX);
    expect(late).toHaveLength(4);
    card._tasks = build(EVERY_MIX);
    card._assets = ASSETS;
    const grouped = draw({ group_by: 'status' });
    const section = grouped.querySelector('[data-group-key="status:overdue"]');
    expect(idsOf(section, '.hk-row', 'data-task-id'), 'section').toEqual(late);
    expect(idsOf(grouped, '.hk-row.overdue', 'data-task-id'), 'rail').toEqual(late);
    // The card has no Completed section, so a bought reminder has no date there.
    const dateless = grouped.querySelector('[data-group-key="status:none"]');
    expect(idsOf(dateless, '.hk-row', 'data-task-id'), 'no date').toEqual(
      expect.arrayContaining(boughtIds(EVERY_MIX)),
    );
    const red = [...grouped.querySelectorAll('.hk-row')]
      .filter((el) => el.querySelector('ha-assist-chip.hk-overdue'))
      .map((el) => el.getAttribute('data-task-id'));
    expect(red.sort(), 'chip').toEqual(late);
    expect(idsOf(draw({ filter: 'overdue' }), '.hk-row', 'data-task-id'), 'filter').toEqual(
      late,
    );
  });
});

describe('a reminder for an empty part', () => {
  const specs = [
    { days: -3, enabled: true, part: 'empty' },
    { days: -3, enabled: true, part: 'low' },
  ];

  it('says Out of stock on the board, and a low part says Low stock', async () => {
    const { panel } = await mountPanel('/', makeHass());
    panel._tasks = build(specs);
    panel._assets = ASSETS;
    panel._taskLayout = 'board';
    panel._render();
    const due = (id) =>
      panel.shadowRoot.querySelector(`.hk-bcard[data-id="${id}"] .hk-bdue`).textContent;
    expect(due('t0')).toBe('Out of stock');
    expect(due('t1')).toBe('Low stock');
  });

  it('stays in the Shopping pill and in the Shopping filter', async () => {
    localStorage.setItem('home-keeper.filter', 'shopping');
    const { panel } = await mountPanel('/', makeHass({ tasks: build(specs), assets: ASSETS }));
    await waitFor(() => panel.shadowRoot.querySelector('ha-card.hk-card[data-id]'));
    expect(idsOf(panel.shadowRoot, 'ha-card.hk-card[data-id]', 'data-id')).toEqual(['t0', 't1']);
    const pill = panel.shadowRoot.querySelector('[data-seg-val="shopping"] .hk-seg-count');
    expect(pill.textContent.trim()).toBe('2');
  });

  it('stays under Overdue on the card when a later stock read fails', async () => {
    let fail = false;
    const base = makeHass({ tasks: build(specs), assets: ASSETS });
    const hass = {
      ...base,
      callWS: (msg) =>
        fail && msg.type === 'home_keeper/get_assets'
          ? Promise.reject(new Error('boom'))
          : base.callWS(msg),
    };
    const card = document.createElement('home-keeper-card');
    card.setConfig({ type: 'custom:home-keeper-card', filter: 'overdue' });
    document.body.appendChild(card);
    card.hass = hass;
    await waitFor(() => card.shadowRoot?.querySelector('.hk-row'));
    expect(idsOf(card.shadowRoot, '.hk-row', 'data-task-id')).toEqual(['t0']);
    fail = true;
    await card._refresh();
    expect(idsOf(card.shadowRoot, '.hk-row', 'data-task-id')).toEqual(['t0']);
  });
});

describe('a card whose first stock read fails', () => {
  /** A card with 1 due reminder for an empty part, or with *tasks*. */
  async function setup(tasks) {
    let clock = Date.now();
    vi.spyOn(Date, 'now').mockImplementation(() => clock);
    const ctl = { fail: true, reads: 0 };
    const base = makeHass({ tasks, assets: ASSETS });
    const hass = {
      ...base,
      callWS: (msg) => {
        if (msg.type !== 'home_keeper/get_assets') return base.callWS(msg);
        ctl.reads++;
        return ctl.fail ? Promise.reject(new Error('boom')) : base.callWS(msg);
      },
    };
    const card = document.createElement('home-keeper-card');
    card.setConfig({ type: 'custom:home-keeper-card', filter: 'overdue' });
    document.body.appendChild(card);
    card.hass = hass;
    await waitFor(() => card._loaded);
    return {
      card,
      ctl,
      /** Time passes, and Home Assistant pushes a state that is not ours. */
      async push(ms) {
        clock += ms;
        card.hass = { ...hass };
        await new Promise((r) => setTimeout(r, 30));
      },
      rows: () => idsOf(card.shadowRoot, '.hk-row', 'data-task-id'),
    };
  }

  it('reads the stock again, and then shows the empty part under Overdue', async () => {
    const { ctl, push, rows } = await setup(build([{ days: -3, enabled: true, part: 'empty' }]));
    expect(rows()).toEqual([]);
    ctl.fail = false;
    await push(LOAD_RETRY_MS - 1);
    expect(ctl.reads, 'it waits before it tries again').toBe(1);
    await push(1);
    expect(ctl.reads).toBe(2);
    expect(rows()).toEqual(['t0']);
    await push(LOAD_RETRY_MS);
    expect(ctl.reads, 'a good read ends it').toBe(2);
  });

  it('does not repeat the load when no open reminder needs the stock', async () => {
    const tasks = build([
      { days: -3, enabled: true, part: null },
      { days: -3, enabled: false, part: 'empty' },
      { days: null, enabled: true, part: 'empty', bought: true },
    ]);
    const { ctl, push, rows } = await setup(tasks);
    expect(rows()).toEqual(['t0']);
    await push(LOAD_RETRY_MS);
    expect(ctl.reads).toBe(1);
  });
});

describe('the Out of stock label', () => {
  it('reads in the language of the user', async () => {
    const { panel } = await mountPanel('/', { ...makeHass(), language: 'de' });
    panel._tasks = build([{ days: -1, enabled: true, part: 'empty' }]);
    panel._assets = ASSETS;
    panel._render();
    expect(
      panel.shadowRoot.querySelector('.hk-status .hk-overdue').getAttribute('label'),
    ).toBe('Nicht vorrätig');
    setLanguage('en');
  });
});
