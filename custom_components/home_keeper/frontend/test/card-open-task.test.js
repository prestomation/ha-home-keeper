import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import { HomeKeeperCard } from '../src/card.ts';
import { opensTaskPage } from '../src/utils.ts';

// #702: a tap on the left part of a card row opens the page of the task. The name is
// the link for the keyboard. A control in the row keeps its own action.
beforeAll(() => {
  for (const tag of ['ha-card', 'ha-icon-button', 'ha-alert', 'ha-spinner', 'ha-icon', 'ha-dialog']) {
    if (!customElements.get(tag)) customElements.define(tag, class extends HTMLElement {});
  }
  // Home Assistant's chip draws a button in its shadow root, with an action or not.
  customElements.define(
    'ha-assist-chip',
    class extends HTMLElement {
      constructor() {
        super();
        this.attachShadow({ mode: 'open' }).innerHTML = '<button></button>';
      }
    },
  );
  // Home Assistant's Markdown element draws the note in its shadow root.
  customElements.define(
    'ha-markdown',
    class extends HTMLElement {
      constructor() {
        super();
        this.attachShadow({ mode: 'open' }).innerHTML = '<p>Read <a href="#x">this</a></p>';
      }
    },
  );
  if (!customElements.get('home-keeper-card')) {
    customElements.define('home-keeper-card', HomeKeeperCard);
  }
});

beforeEach(() => history.replaceState(null, '', '/lovelace/home'));

afterEach(() => {
  document.body.innerHTML = '';
  vi.restoreAllMocks();
});

const task = {
  id: 't 1',
  name: 'Clean <filter>',
  recurrence_type: 'floating',
  interval: 1,
  unit: 'months',
  next_due: new Date(Date.now() + 86_400_000).toISOString(),
  completions: [],
  device_id: 'dev1',
  notes: 'Read this',
  labels: ['dog'],
  tag_id: 'tag1',
  managed_by: { display_name: 'Battery Notes', integration: 'battery_notes' },
  task_chips: [{ label: 'AAA' }, { label: 'Shop', url: 'https://example.com/' }],
};
const PAGE = '/home-keeper/tasks/t%201';

async function mount({ admin = true, row = {}, others = [] } = {}) {
  const card = document.createElement('home-keeper-card');
  card.setConfig({ type: 'custom:home-keeper-card', show_notes: true, show_labels: true });
  document.body.appendChild(card);
  const calls = [];
  card.hass = {
    language: 'en',
    user: { is_admin: admin },
    devices: { dev1: { id: 'dev1', name: 'Dishwasher' } },
    areas: {},
    labels: { dog: { name: 'Dog' } },
    callWS: async (msg) => {
      calls.push(msg.type);
      if (msg.type === 'home_keeper/get_assets') {
        return { assets: [{ id: 'a1', name: 'Dishwasher', device_id: 'dev1' }] };
      }
      return { tasks: [{ ...task, ...row }, ...others] };
    },
  };
  await vi.waitFor(() => expect(card.shadowRoot.querySelector('.hk-row')).toBeTruthy());
  const q = (sel) => {
    const el = card.shadowRoot.querySelector(sel);
    expect(el, sel).toBeTruthy();
    return el;
  };
  return { q, calls };
}

const click = (el, init = {}) =>
  el.dispatchEvent(
    new MouseEvent('click', { bubbles: true, composed: true, cancelable: true, ...init }),
  );
const chip = (label) => `ha-assist-chip[label="${label}"]`;

describe('a tap on a card row (#702)', () => {
  it.each([true, false])('the name is a link to the task page (admin: %s)', async (admin) => {
    const { q } = await mount({ admin });
    const link = q('a.hk-name-link');
    expect(link.getAttribute('href')).toBe(PAGE);
    expect(link.textContent).toBe('Clean <filter>');
    // A keyboard press on a link is a click with no position. The page does not load.
    expect(click(link)).toBe(false);
    expect(location.pathname).toBe(PAGE);
    expect(history.state).toEqual({ from: '/lovelace/home' });
  });

  it.each([
    ['the empty space', () => '.hk-row > .grow'],
    ['the schedule', () => '.hk-meta'],
    ['the label chip', () => chip('Dog')],
    ['the NFC chip', () => '.hk-tag'],
    ['a chip with no link', () => chip('AAA')],
    ['the managed-by badge', () => '.hk-managed'],
  ])('%s opens the task page', async (_name, sel) => {
    const { q } = await mount({ admin: false });
    click(q(sel()));
    expect(location.pathname).toBe(PAGE);
  });

  it('a press on the button inside the status chip opens the task page', async () => {
    const { q } = await mount();
    click(q('.hk-chips > ha-assist-chip').shadowRoot.querySelector('button'));
    expect(location.pathname).toBe(PAGE);
  });

  it('the text of a note opens the task page, and a link in it does not', async () => {
    const { q } = await mount();
    const note = q('.hk-notes ha-markdown').shadowRoot;
    click(note.querySelector('a'));
    expect(location.pathname).toBe('/lovelace/home');
    click(note.querySelector('p'));
    expect(location.pathname).toBe(PAGE);
  });

  it('the device chip opens the appliance', async () => {
    const { q } = await mount();
    click(q('.hk-device-chip'));
    expect(location.pathname).toBe('/home-keeper/appliances/a1');
  });

  it('the note chip opens the note', async () => {
    const { q } = await mount();
    click(q('.hk-note-chip'));
    expect(location.pathname).toBe('/lovelace/home');
    q('.hk-note-body');
  });

  it('a chip with a link does not open the task page', async () => {
    const { q } = await mount();
    const link = q('a.hk-task-chip-link');
    link.addEventListener('click', (e) => e.preventDefault());
    click(link.querySelector('ha-assist-chip'));
    expect(location.pathname).toBe('/lovelace/home');
  });

  it.each(['.hk-acts', '.hk-defer-snooze', '.hk-defer-skip', '.hk-defer-due-today', '.hk-done'])(
    'a tap on %s does not open the task page',
    async (sel) => {
      const { q, calls } = await mount();
      click(q(sel));
      expect(location.pathname).toBe('/lovelace/home');
      expect(calls.includes('home_keeper/complete_task')).toBe(sel === '.hk-done');
    },
  );

  describe('a press on a button of the row', () => {
    const SNOOZE = '.hk-defer-snooze';
    const pointer = (type, pointerId = 1) =>
      Object.assign(new MouseEvent(type, { bubbles: true, composed: true }), { pointerId });
    /** Press the Snooze button, with a refresh that replaces it unless *refresh* is off. */
    async function press({ refresh = true, others = [] } = {}) {
      const { q } = await mount({ others });
      const card = document.querySelector('home-keeper-card');
      const hints = vi.fn();
      card.addEventListener('hass-notification', hints);
      vi.useFakeTimers();
      const button = q(SNOOZE);
      button.dispatchEvent(pointer('pointerdown'));
      if (refresh) {
        card._render();
        expect(button.isConnected, 'the render must replace the button').toBe(false);
      }
      return { q, card, hints, button };
    }
    afterEach(() => vi.useRealTimers());

    it.each(['pointerup', 'pointercancel'])('%s after a refresh stops the hint', async (end) => {
      const { hints } = await press();
      window.dispatchEvent(pointer(end));
      vi.advanceTimersByTime(600);
      expect(hints).not.toHaveBeenCalled();
    });

    it.each([true, false])('a hold shows the hint and does nothing (refresh: %s)', async (refresh) => {
      const { q, card, hints } = await press({ refresh });
      // A second finger somewhere else does not end the hold.
      window.dispatchEvent(pointer('pointerup', 2));
      q(SNOOZE).dispatchEvent(pointer('pointerleave', 2));
      vi.advanceTimersByTime(600);
      window.dispatchEvent(pointer('pointerup'));
      // A touch sends this between the release and the click.
      q(SNOOZE).dispatchEvent(pointer('pointerleave'));
      expect(hints).toHaveBeenCalledTimes(1);
      click(q(SNOOZE));
      expect(card._isOpen('snooze')).toBe(false);
      // The next tap is a new press.
      click(q(SNOOZE));
      expect(card._isOpen('snooze')).toBe(true);
    });

    it('a hold stops only the click of its own button', async () => {
      const { q, card } = await press({ refresh: false, others: [{ ...task, id: 't2' }] });
      vi.advanceTimersByTime(600);
      // A second finger taps Skip while the first one holds Snooze.
      q('.hk-defer-skip').dispatchEvent(pointer('pointerdown', 2));
      click(q('.hk-defer-skip'));
      expect(card._isOpen('skip')).toBe(true);
      window.dispatchEvent(pointer('pointerup'));
      click(q(`${SNOOZE}[data-id="t 1"]`));
      expect(card._isOpen('snooze')).toBe(false);
    });

    it('a hold does not stop the same button of another task', async () => {
      const { q, card } = await press({ refresh: false, others: [{ ...task, id: 't2' }] });
      vi.advanceTimersByTime(600);
      window.dispatchEvent(pointer('pointerup'));
      click(q(`${SNOOZE}[data-id="t2"]`));
      expect(card._isOpen('snooze')).toBe(true);
    });

    it('a hold does not stop another button of the same task', async () => {
      const { q, card } = await press({ refresh: false });
      vi.advanceTimersByTime(600);
      window.dispatchEvent(pointer('pointerup'));
      click(q('.hk-defer-skip'));
      expect(card._isOpen('skip')).toBe(true);
    });

    it.each([
      ['a click with no press acts after a short wait', 'pointerup', 400],
      ['a click acts at once after a cancel, which gives no click', 'pointercancel', 0],
    ])('%s', async (_name, end, wait) => {
      // A mouse that holds a button through a refresh gives no click. Voice control and
      // a screen reader send a click with no pointer and no key.
      const { q, card } = await press();
      vi.advanceTimersByTime(600);
      window.dispatchEvent(pointer(end));
      vi.advanceTimersByTime(wait);
      click(q(SNOOZE));
      expect(card._isOpen('snooze')).toBe(true);
    });

    it('forgets the press when the card goes away', async () => {
      const off = vi.spyOn(window, 'removeEventListener');
      const { card, hints } = await press();
      off.mockClear();
      card.remove();
      expect(off.mock.calls.map(([type]) => type)).toContain('pointerup');
      vi.advanceTimersByTime(600);
      expect(hints).not.toHaveBeenCalled();
    });

    it('a pointer that leaves the button stops the hint', async () => {
      const { hints, button } = await press({ refresh: false });
      button.dispatchEvent(pointer('pointerleave'));
      vi.advanceTimersByTime(600);
      expect(hints).not.toHaveBeenCalled();
    });

    it.each(['pointerdown', 'keydown'])('%s after a hold with no click acts again', async (next) => {
      const { q, card } = await press();
      vi.advanceTimersByTime(600);
      window.dispatchEvent(pointer('pointerup'));
      // A touch screen gives each touch a new id.
      q(SNOOZE).dispatchEvent(pointer(next, 2));
      click(q(SNOOZE));
      expect(card._isOpen('snooze')).toBe(true);
    });

    it('listens on the window only during the press', async () => {
      const on = vi.spyOn(window, 'addEventListener');
      const off = vi.spyOn(window, 'removeEventListener');
      const { button } = await press({ refresh: false });
      const pointers = (spy) =>
        spy.mock.calls.filter(([type]) => type.startsWith('pointer')).map(([type, fn]) => [type, fn]);
      expect(pointers(on)).toHaveLength(2);
      off.mockClear();
      window.dispatchEvent(pointer('pointerup'));
      expect(pointers(off)).toEqual(pointers(on));
      // A second press with no release between starts 1 timer, not 2.
      button.dispatchEvent(pointer('pointerdown'));
      button.dispatchEvent(pointer('pointerdown'));
      expect(vi.getTimerCount()).toBe(1);
    });
  });

  it('a drag over the text selects it and does not open the task page', async () => {
    const { q } = await mount();
    const meta = q('.hk-meta');
    const down = new MouseEvent('pointerdown', { bubbles: true, clientX: 10, clientY: 10 });
    meta.dispatchEvent(down);
    click(meta, { detail: 1, clientX: 80, clientY: 10 });
    expect(location.pathname).toBe('/lovelace/home');
    meta.dispatchEvent(down);
    click(meta, { detail: 1, clientX: 12, clientY: 10 });
    expect(location.pathname).toBe(PAGE);
  });
});

describe('opensTaskPage', () => {
  /** The answer for a click on *sel* in a row, with the last press at 0, 0. */
  function ask(sel, init = {}, down = { x: 0, y: 0 }) {
    document.body.innerHTML = `<div class="grow"><a class="hk-name-link" href="#n">N</a>
      <p>text</p><a class="cover" href="#c"><img></a><button>b</button><input>
      <span role="link">l</span><span role="button">b</span><b class="hk-note-chip">n</b>
      <details><summary>s</summary></details>
      <div class="hk-notes"><i>note</i><a class="plain" href="#p">p</a></div></div>`;
    let answer;
    document.querySelector('.grow').addEventListener('click', (e) => {
      answer = opensTaskPage(e, down);
      e.preventDefault();
    });
    click(document.querySelector(sel), init);
    return answer;
  }

  it.each(['.hk-name-link', 'p', '.grow', '.hk-notes', 'i'])('is true on %s', (sel) => {
    expect(ask(sel)).toBe(true);
  });

  it.each([
    '.cover img',
    'button',
    'input',
    '[role="link"]',
    '[role="button"]',
    '.hk-note-chip',
    'summary',
    '.plain',
  ])('is false on %s', (sel) => {
    expect(ask(sel)).toBe(false);
  });

  it.each([{ button: 1 }, { metaKey: true }, { ctrlKey: true }, { shiftKey: true }, { altKey: true }])(
    'leaves a click with %o to the browser',
    (init) => {
      expect(ask('.hk-name-link', init)).toBe(false);
    },
  );

  it('allows a small move of the finger', () => {
    const at = (clientX, clientY, detail = 1, down) => ask('p', { clientX, clientY, detail }, down);
    expect(at(8, 0)).toBe(true);
    expect(at(0, 9)).toBe(false);
    expect(at(6, 6)).toBe(false);
    expect(at(14, 14, 1, { x: 10, y: 10 })).toBe(true);
    // With no press on this part, or from the keyboard, the position says nothing.
    expect(at(50, 50, 1, null)).toBe(true);
    expect(at(50, 50, 0)).toBe(true);
  });
});
