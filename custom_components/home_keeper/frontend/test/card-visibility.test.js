import * as fc from 'fast-check';
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';
import { HomeKeeperCard } from '../src/card.ts';
import {
  hidesCard,
  msToNextDay,
  VISIBILITY_EVENT,
  visibilityStep,
} from '../src/card-visibility.ts';
import { definePanelStubs, waitFor } from './panel-harness.js';

/**
 * **Hide card when empty** (#780): the rule, its event, and the wrapper of Home Assistant that
 * must follow the card.
 */

const EMPTY = { hideWhenEmpty: true, loaded: true, problem: false, preview: false, rows: 0 };

describe('hidesCard', () => {
  it('hides only a loaded, empty card with the option on', () => {
    expect(hidesCard(EMPTY)).toBe(true);
    for (const change of [
      { hideWhenEmpty: false },
      { loaded: false },
      { problem: true },
      { preview: true },
      { rows: 1 },
    ]) {
      expect(hidesCard({ ...EMPTY, ...change }), JSON.stringify(change)).toBe(false);
    }
  });
});

describe('visibilityStep', () => {
  it('sends the event for a change only', () => {
    const full = { ...EMPTY, rows: 2 };
    expect(visibilityStep(false, EMPTY)).toEqual({ hidden: true, notify: true });
    expect(visibilityStep(true, EMPTY)).toEqual({ hidden: true, notify: false });
    expect(visibilityStep(true, full)).toEqual({ hidden: false, notify: true });
    expect(visibilityStep(false, full)).toEqual({ hidden: false, notify: false });
  });

  it('uses the event name of Home Assistant', () => {
    expect(VISIBILITY_EVENT).toBe('card-visibility-changed');
  });
});

describe('msToNextDay', () => {
  it('ends after the last millisecond of the day, and never waits less than 1 second', () => {
    expect(msToNextDay(1_000, 4_999)).toBe(4_000);
    expect(msToNextDay(4_000, 4_999)).toBe(1_000);
    expect(msToNextDay(4_001, 4_999)).toBe(1_000);
    expect(msToNextDay(6_000, 4_999)).toBe(1_000);
  });
});

/** The part of `hui-card` that hides the wrapper. It reads the card only on its event. */
class FakeWrapper {
  hidden = false;
  events = 0;

  attach(card) {
    this.card = card;
    card.addEventListener(VISIBILITY_EVENT, (ev) => {
      this.events += 1;
      this.detail = ev.detail;
      this.read();
    });
  }

  read() {
    this.hidden = this.card.hidden;
  }
}

const DAY = 86_400_000;
const task = (id, due) => ({
  id,
  name: `Task ${id}`,
  recurrence_type: 'floating',
  interval: 1,
  unit: 'days',
  next_due: new Date(due).toISOString(),
  completions: [],
});

const CONFIG = { type: 'custom:home-keeper-card', filter: 'today', hide_when_empty: true };

/** Home Assistant sets `hass` before it puts the card on the page. An upgrade of the element
 *  on the page gives the other order. */
async function mount(server, hassFirst = true, zone = 'America/New_York') {
  const card = document.createElement('home-keeper-card');
  const wrapper = new FakeWrapper();
  wrapper.attach(card);
  card.setConfig(CONFIG);
  const hass = {
    language: 'en',
    config: { time_zone: zone },
    states: {},
    callWS: async (msg) => {
      if (msg.type !== 'home_keeper/get_tasks') return {};
      if (server.fails) throw new Error('boom');
      return { tasks: server.tasks };
    },
  };
  if (hassFirst) card.hass = hass;
  document.body.appendChild(card);
  card.hass = hass;
  await waitFor(() => card._loaded);
  return { card, wrapper, hass };
}

function defineCard() {
  definePanelStubs();
  if (!customElements.get('home-keeper-card')) {
    customElements.define('home-keeper-card', HomeKeeperCard);
  }
}

describe('the card and the wrapper of Home Assistant', () => {
  beforeAll(defineCard);

  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
    document.body.innerHTML = '';
  });

  it('asks Home Assistant to keep it on the page only with the option on', async () => {
    const { card } = await mount({ tasks: [] });
    expect(card.connectedWhileHidden).toBe(true);
    card.setConfig({ ...CONFIG, hide_when_empty: false });
    expect(card.connectedWhileHidden).toBe(false);
  });

  it('sends no event for updates of hass that change nothing', async () => {
    const { card, wrapper, hass } = await mount({ tasks: [] });
    expect(wrapper).toMatchObject({ hidden: true, events: 1, detail: { value: false } });
    for (let i = 0; i < 20; i += 1) card.hass = { ...hass };
    await card._refresh();
    expect(wrapper.events).toBe(1);
  });

  it('comes back after Home Assistant took it from the page', async () => {
    const server = { tasks: [] };
    const { card, wrapper } = await mount(server);
    card.remove();
    server.tasks = [task('a', Date.now())];
    await card._refresh();
    expect(wrapper).toMatchObject({ hidden: false, detail: { value: true } });
    document.body.appendChild(card);
    expect(card.style.display).toBe('');
  });

  it.each([
    ['before', true],
    ['after', false],
  ])('shows a task of tomorrow at midnight, with hass set %s the attach', async (_, hassFirst) => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'Date'] });
    // 23:59 in New York is 04:59 UTC of the next day.
    const now = Date.UTC(2027, 0, 5, 4, 59);
    vi.setSystemTime(now);
    const server = { tasks: [task('a', now + DAY / 2)] };
    const mounted = mount(server, hassFirst);
    await vi.advanceTimersByTimeAsync(5_000);
    const { card, wrapper } = await mounted;
    expect(wrapper.hidden).toBe(true);
    await vi.advanceTimersByTimeAsync(54_000);
    expect(wrapper.hidden).toBe(true);
    await vi.advanceTimersByTimeAsync(2_000);
    expect(wrapper).toMatchObject({ hidden: false, events: 2 });
    expect(card.shadowRoot.querySelector('.hk-row')).not.toBeNull();

    // The next day has its own timer, and a card that left the page has none.
    server.tasks = [task('a', now + 1.5 * DAY)];
    await card._refresh();
    expect(wrapper.hidden).toBe(true);
    await vi.advanceTimersByTimeAsync(DAY);
    expect(wrapper.hidden).toBe(false);
    card.remove();
    expect(vi.getTimerCount()).toBe(0);
  });

  it('does not draw again and again in the last hour before a skipped midnight', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'Date'] });
    // 23:10 on Sep 5 in Chile, where the clock goes from 24:00 to 01:00.
    vi.setSystemTime(Date.UTC(2026, 8, 6, 3, 10));
    const mounted = mount({ tasks: [] }, true, 'America/Santiago');
    await vi.advanceTimersByTimeAsync(5_000);
    const { card } = await mounted;
    const draws = vi.spyOn(card, '_renderAfterRefresh');
    await vi.advanceTimersByTimeAsync(49 * 60_000);
    expect(draws).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(2 * 60_000);
    expect(draws).toHaveBeenCalledTimes(1);
  });
});

/*
 * Model test. The model is the facts that the user and Home Assistant control. The same
 * commands run on the pure step and on the real card in the fake wrapper.
 */
const wanted = (m) => m.rows === 0 && m.option && !m.preview && !m.fails;

const set = (key, value) => ({
  check: () => true,
  async run(m, real) {
    const before = wanted(m);
    m[key] = value;
    if (wanted(m) !== before) m.events += 1;
    await real.set(key, value, m);
    real.expect(m);
  },
  toString: () => `${key}=${value}`,
});

const commands = [
  fc.constantFrom(0, 1, 3).map((n) => set('rows', n)),
  ...['option', 'preview', 'fails', 'attached'].map((key) =>
    fc.boolean().map((on) => set(key, on)),
  ),
  // A load or an update of `hass` that changes nothing.
  fc.constant(set('hass', 0)),
];

const start = () => ({
  rows: 0,
  option: true,
  preview: false,
  fails: false,
  attached: true,
  events: 1,
});

describe('each order of changes', () => {
  beforeAll(defineCard);

  afterEach(() => {
    vi.restoreAllMocks();
    document.body.innerHTML = '';
  });

  it('keeps the pure step right, with 1 event for 1 change', async () => {
    await fc.assert(
      fc.asyncProperty(fc.commands(commands, { maxCommands: 30 }), async (cmds) => {
        const pure = {
          hidden: true,
          events: 1,
          set(_key, _value, m) {
            const step = visibilityStep(this.hidden, {
              hideWhenEmpty: m.option,
              loaded: true,
              problem: m.fails,
              preview: m.preview,
              rows: m.rows,
            });
            this.hidden = step.hidden;
            if (step.notify) this.events += 1;
          },
          expect(m) {
            expect(this.hidden).toBe(wanted(m));
            expect(this.events).toBe(m.events);
          },
        };
        await fc.asyncModelRun(() => ({ model: start(), real: pure }), cmds);
      }),
    );
  });

  it('keeps the wrapper the same as the card', async () => {
    const runs = Math.max(20, Math.floor(fc.readConfigureGlobal().numRuns / 5));
    vi.spyOn(console, 'error').mockImplementation(() => {});
    await fc.assert(
      fc.asyncProperty(fc.commands(commands, { maxCommands: 12 }), async (cmds) => {
        const server = { tasks: [], fails: false };
        const { card, wrapper, hass } = await mount(server);
        const real = {
          async set(key, value) {
            if (key === 'option') card.setConfig({ ...CONFIG, hide_when_empty: value });
            else if (key === 'preview') card.preview = value;
            else if (key === 'hass') card.hass = { ...hass };
            else if (key === 'attached') {
              if (value) document.body.appendChild(card);
              else card.remove();
            } else {
              if (key === 'fails') server.fails = value;
              else server.tasks = Array.from({ length: value }, (_, i) => task(`t${i}`, Date.now()));
              await card._refresh();
            }
          },
          expect(m) {
            expect(wrapper.hidden).toBe(wanted(m));
            expect(card.style.display).toBe(wanted(m) ? 'none' : '');
            expect(card.getCardSize() === 0).toBe(wanted(m));
            expect(wrapper.events).toBe(m.events);
          },
        };
        await fc.asyncModelRun(() => ({ model: start(), real }), cmds);
        card.remove();
      }),
      { numRuns: runs },
    );
  }, 120_000);
});
