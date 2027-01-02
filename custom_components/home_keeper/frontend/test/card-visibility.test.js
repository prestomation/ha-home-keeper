import * as fc from 'fast-check';
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';
import { HomeKeeperCard } from '../src/card.ts';
import {
  hidesCard,
  msToNextCheck,
  VISIBILITY_EVENT,
  visibilityStep,
} from '../src/card-visibility.ts';
import { definePanelStubs, waitFor } from './panel-harness.js';

const HOUR = 3_600_000;
const DAY = 24 * HOUR;

/**
 * **Hide card when empty** (#780): the rule, its event, and the wrapper of Home Assistant that
 * must follow the card.
 */

const EMPTY = {
  hideWhenEmpty: true,
  loaded: true,
  problem: false,
  preview: false,
  busy: false,
  rows: 0,
};

describe('hidesCard', () => {
  it('hides only a loaded, empty card with the option on', () => {
    expect(hidesCard(EMPTY)).toBe(true);
    for (const change of [
      { hideWhenEmpty: false },
      { loaded: false },
      { problem: true },
      { preview: true },
      { busy: true },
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

describe('msToNextCheck', () => {
  it('ends after the last millisecond of the day, and never waits less than 1 second', () => {
    for (const hidden of [false, true]) {
      expect(msToNextCheck(hidden, 1_000, 4_999)).toBe(4_000);
      expect(msToNextCheck(hidden, 4_000, 4_999)).toBe(1_000);
      expect(msToNextCheck(hidden, 4_001, 4_999)).toBe(1_000);
      expect(msToNextCheck(hidden, 6_000, 4_999)).toBe(1_000);
    }
  });

  it('waits at most 5 minutes while the card is hidden', () => {
    expect(msToNextCheck(true, 0, DAY - 1)).toBe(300_000);
    expect(msToNextCheck(true, 0, 299_999)).toBe(300_000);
    expect(msToNextCheck(true, 0, 299_998)).toBe(299_999);
    expect(msToNextCheck(false, 0, DAY - 1)).toBe(DAY);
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

const VISIBLE = { ...CONFIG, hide_when_empty: false };

/** Home Assistant sets `hass` before it puts the card on the page. An upgrade of the element
 *  on the page gives the other order. */
async function mount(server, opts = {}) {
  const { hassFirst = true, zone = 'America/New_York', config = CONFIG, parent = document.body } = opts;
  const card = document.createElement('home-keeper-card');
  const wrapper = new FakeWrapper();
  wrapper.attach(card);
  card.setConfig(config);
  const hass = {
    language: 'en',
    config: { time_zone: zone },
    states: {},
    callWS: async (msg) => {
      if (msg.type === 'home_keeper/get_profiles') return { profiles: [] };
      if (msg.type !== 'home_keeper/get_tasks') return {};
      if (server.fails) throw new Error('boom');
      return { tasks: server.tasks };
    },
  };
  if (hassFirst) card.hass = hass;
  parent.appendChild(card);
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
    const mounted = mount(server, { hassFirst });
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
    const mounted = mount({ tasks: [] }, { zone: 'America/Santiago', config: VISIBLE });
    await vi.advanceTimersByTimeAsync(5_000);
    const { card } = await mounted;
    const draws = vi.spyOn(card, '_renderAfterRefresh');
    await vi.advanceTimersByTimeAsync(49 * 60_000);
    expect(draws).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(2 * 60_000);
    expect(draws).toHaveBeenCalledTimes(1);
  });

  it('comes back when a task enters the window of the filter, with no draw before', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'Date'] });
    const now = Date.UTC(2027, 0, 5, 15);
    vi.setSystemTime(now);
    // Due in 7 days and 2 hours. The filter `soon` shows the next 7 days.
    const server = { tasks: [task('a', now)] };
    const mounted = mount(server, { config: { ...CONFIG, filter: 'soon' } });
    await vi.advanceTimersByTimeAsync(5_000);
    const { card, wrapper } = await mounted;
    // The card waits for midnight until it hides. Then it must look more often.
    server.tasks = [task('a', now + 7 * DAY + 2 * HOUR)];
    await card._refresh();
    expect(wrapper.hidden).toBe(true);
    const draws = vi.spyOn(card, '_render');
    await vi.advanceTimersByTimeAsync(2 * HOUR - 10_000);
    expect(wrapper.hidden).toBe(true);
    expect(draws).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(5 * 60_000 + 10_000);
    expect(wrapper.hidden).toBe(false);
    expect(draws).toHaveBeenCalledTimes(1);
    expect(card.shadowRoot.querySelector('.hk-row')).not.toBeNull();
  });

  it('closes the note of a task that is gone, and hides', async () => {
    const server = { tasks: [{ ...task('a', Date.now()), notes: 'Use the small key.' }] };
    const { card, wrapper } = await mount(server);
    card._openNote(server.tasks[0]);
    await card._refresh();
    expect(wrapper.hidden).toBe(false);
    server.tasks = [];
    await card._refresh();
    expect(wrapper.hidden).toBe(true);
    expect(card.shadowRoot.querySelector('ha-dialog')).toBeNull();
  });

  it('hides after the page closed a question of the card', async () => {
    const server = { tasks: [task('a', Date.now())] };
    const { card, wrapper } = await mount(server);
    const done = card.shadowRoot.querySelector('.hk-row [data-id]');
    done.tabIndex = 0;
    done.focus();
    expect(card.shadowRoot.activeElement).toBe(done);
    card._askComplete({ title: 'Done?', body: '', confirmLabel: 'Done' }, () => {});
    card.remove();
    document.body.appendChild(card);
    await card._refresh();
    // The keyboard does not jump back to the control that opened the question.
    expect(card.shadowRoot.activeElement).toBeNull();
    server.tasks = [];
    await card._refresh();
    expect(wrapper.hidden).toBe(true);
  });

  it('stays visible in the card picker, which never sets preview', async () => {
    const picker = document.createElement('hui-card-picker');
    picker.attachShadow({ mode: 'open' });
    document.body.appendChild(picker);
    const { card, wrapper } = await mount({ tasks: [] }, { parent: picker.shadowRoot });
    expect(card.hidden).toBe(false);
    expect(wrapper.events).toBe(0);
  });
});

/*
 * Model test. The model is the facts that the user, Home Assistant and the clock control. The
 * same commands run on the pure step and on the real card in the fake wrapper.
 *
 * The filter shows a task from 1 day before its due date. Each due date is at 10 minutes before
 * a full hour, and the clock moves by full hours, so a check each 5 minutes is always in time.
 */
const MODEL_CONFIG = { ...CONFIG, filter: 'all', horizon_days: 1 };
const rows = (m) => m.dues.filter((due) => due <= m.now + DAY).length;
const wanted = (m) => {
  const empty = !m.gone && rows(m) === 0;
  return empty && m.option && !m.preview && !m.fails && !m.form;
};

const set = (key, value, check = () => true) => ({
  check,
  async run(m, real) {
    const before = wanted(m);
    if (key === 'hours') m.now += value * HOUR;
    else if (key === 'dues') m.dues = value.map((h) => m.now + h * HOUR - 10 * 60_000);
    else m[key] = value;
    if (wanted(m) !== before) m.events += 1;
    await real.set(key, value, m);
    real.expect(m);
  },
  toString: () => `${key}=${value}`,
});

const commands = [
  fc.array(fc.constantFrom(0, 12, 26, 30, 50), { maxLength: 3 }).map((dues) => set('dues', dues)),
  ...['option', 'preview', 'fails', 'gone', 'attached'].map((key) =>
    fc.boolean().map((on) => set(key, on)),
  ),
  // A card that is not on the page has no timer. It loads when it comes back.
  fc.constantFrom(1, 5, 24).map((h) => set('hours', h, (m) => m.attached)),
  fc.constant(set('form', true, (m) => !m.form && !wanted(m))),
  fc.constant(set('form', false, (m) => m.form)),
  // An update of `hass` that changes nothing.
  fc.constant(set('hass', 0)),
];

const NOON = Date.UTC(2027, 0, 5, 17);
const start = (now) => ({
  now,
  dues: [],
  option: true,
  preview: false,
  fails: false,
  gone: false,
  form: false,
  attached: true,
  events: 1,
});

describe('each order of changes', () => {
  beforeAll(defineCard);

  afterEach(() => {
    vi.useRealTimers();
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
              problem: m.fails || m.gone,
              preview: m.preview,
              busy: m.form,
              rows: rows(m),
            });
            this.hidden = step.hidden;
            if (step.notify) this.events += 1;
          },
          expect(m) {
            expect(this.hidden).toBe(wanted(m));
            expect(this.events).toBe(m.events);
          },
        };
        await fc.asyncModelRun(() => ({ model: start(NOON), real: pure }), cmds);
      }),
    );
  });

  it('keeps the wrapper the same as the card', async () => {
    const runs = Math.max(20, Math.floor(fc.readConfigureGlobal().numRuns / 5));
    vi.spyOn(console, 'error').mockImplementation(() => {});
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'Date'] });
    await fc.assert(
      fc.asyncProperty(fc.commands(commands, { maxCommands: 12 }), async (cmds) => {
        vi.setSystemTime(NOON);
        const server = { tasks: [], fails: false };
        const mounted = mount(server, { config: MODEL_CONFIG });
        await vi.advanceTimersByTimeAsync(5_000);
        const { card, wrapper, hass } = await mounted;
        const configure = (m) =>
          card.setConfig({
            ...MODEL_CONFIG,
            hide_when_empty: m.option,
            ...(m.gone ? { profile: 'gone' } : {}),
          });
        const real = {
          async set(key, value, m) {
            if (key === 'option' || key === 'gone') configure(m);
            else if (key === 'preview') card.preview = value;
            else if (key === 'hass') card.hass = { ...hass };
            else if (key === 'hours') await vi.advanceTimersByTimeAsync(value * HOUR);
            else if (key === 'form' && value) card.shadowRoot.querySelector('#hk-add').click();
            else if (key === 'form') card._closeForm();
            else if (key === 'attached') {
              if (value) document.body.appendChild(card);
              else card.remove();
            } else {
              if (key === 'fails') server.fails = value;
              else server.tasks = m.dues.map((due, i) => task(`t${i}`, due));
              await card._refresh();
            }
          },
          expect(m) {
            expect(wrapper.hidden).toBe(wanted(m));
            expect(card.style.display).toBe(wanted(m) ? 'none' : '');
            expect(card.getCardSize() === 0).toBe(wanted(m));
            expect(wrapper.events).toBe(m.events);
            expect(!!card.shadowRoot.querySelector('.hk-form')).toBe(m.form);
          },
        };
        await fc.asyncModelRun(() => ({ model: start(Date.now()), real }), cmds);
        card.remove();
      }),
      { numRuns: runs },
    );
  }, 120_000);
});
