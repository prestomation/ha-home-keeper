/** A redraw never takes the element away from under a finger: `press-hold.ts`. */
import * as fc from 'fast-check';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  CLICK_WAIT_MS,
  NO_PRESS,
  PressHold,
  drawDue,
  pressStep,
} from '../src/press-hold.ts';

const run = (...events) => events.reduce(pressStep, NO_PRESS);

describe('pressStep', () => {
  it('starts with no press and no redraw', () => {
    expect(NO_PRESS).toEqual({ down: [], clickWaits: false, drawWaits: false });
    expect(drawDue(NO_PRESS)).toBe(false);
  });

  it('redraws at once with no press', () => {
    const asked = run({ type: 'ask' });
    expect(drawDue(asked)).toBe(true);
    expect(pressStep(asked, { type: 'drawn' })).toEqual(NO_PRESS);
  });

  it('holds the redraw until the time for the click is over', () => {
    let s = run({ type: 'down', id: 1 }, { type: 'ask' });
    expect(drawDue(s)).toBe(false);
    s = pressStep(s, { type: 'up', id: 1 });
    expect(drawDue(s)).toBe(false);
    s = pressStep(s, { type: 'settled' });
    expect(drawDue(s)).toBe(true);
  });

  it('counts 1 pointer 1 time, also with no release between 2 presses', () => {
    const twice = run({ type: 'down', id: 1 }, { type: 'down', id: 1 });
    expect(twice.down).toEqual([1]);
  });

  it('ends only the pointer that is up, or all of them', () => {
    const two = run({ type: 'down', id: 1 }, { type: 'down', id: 2 });
    expect(pressStep(two, { type: 'up', id: 1 }).down).toEqual([2]);
    expect(pressStep(two, { type: 'up' })).toEqual({
      down: [],
      clickWaits: true,
      drawWaits: false,
    });
  });

  it('ignores the release of a press that started somewhere else', () => {
    const s = run({ type: 'down', id: 1 });
    expect(pressStep(s, { type: 'up', id: 9 })).toBe(s);
    expect(pressStep(NO_PRESS, { type: 'up' })).toBe(NO_PRESS);
  });
});

/*
 * Model test on the real class. The model plays the browser: a press is on the element
 * that is there at that moment, and the click comes some time after the release, if that
 * element is still there. The fake clock moves only between the commands.
 */
describe('PressHold model', () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  const event = (type, id, button = 0, isPrimary = false) =>
    Object.assign(new Event(type, { bubbles: true, composed: true }), {
      pointerId: id,
      button,
      isPrimary,
    });

  class Page {
    constructor() {
      this.drawing = 0;
      this.pressed = new Map();
      this.clicks = [];
      this.changed = false;
      this.el = document.body.appendChild(document.createElement('div'));
      this.hold = new PressHold(this.el, () => {
        this.drawing++;
        this.changed = false;
      });
      this.hold.start();
    }
    /** Move the clock, and make each click at its own time. */
    advance(ms) {
      vi.advanceTimersByTime(ms);
    }
    click(after, drawing) {
      setTimeout(() => this.clicks.push({ before: drawing, now: this.drawing }), after);
    }
  }

  const command = (name, check, body) => ({ check, run: body, toString: () => name });
  const always = () => true;
  const press = (id) =>
    command(
      `press(${id})`,
      (m) => !m.down.has(id),
      (m, page) => {
        // The browser calls the first finger primary, and no later one.
        page.pressed.set(id, page.drawing);
        page.el.dispatchEvent(event('pointerdown', id, 0, m.down.size === 0));
        m.down.add(id);
      },
    );
  const release = (id, clickAfter) =>
    command(
      `release(${id}, ${clickAfter})`,
      (m) => m.down.has(id),
      (m, page) => {
        m.down.delete(id);
        window.dispatchEvent(event('pointerup', id));
        page.click(clickAfter, page.pressed.get(id));
      },
    );
  const cancel = (id) =>
    command(
      `cancel(${id})`,
      (m) => m.down.has(id),
      (m) => {
        m.down.delete(id);
        window.dispatchEvent(event('pointercancel', id));
      },
    );
  const leave = () =>
    command('leave', always, (m) => {
      m.down.clear();
      window.dispatchEvent(new FocusEvent('blur'));
    });
  const change = () =>
    command('change', always, (m, page) => {
      page.changed = true;
      page.hold.ask();
    });
  const wait = (ms) => command(`wait(${ms})`, always, (m, page) => page.advance(ms));

  it('loses no click, and shows each change when the presses are over', async () => {
    const id = fc.integer({ min: 1, max: 2 });
    const commands = [
      id.map(press),
      fc.tuple(id, fc.integer({ min: 1, max: CLICK_WAIT_MS - 1 })).map((a) => release(...a)),
      id.map(cancel),
      fc.constant(change()),
      fc.constant(leave()),
      fc.integer({ min: 1, max: 2 * CLICK_WAIT_MS }).map(wait),
    ];
    await fc.assert(
      fc.property(fc.commands(commands, { maxCommands: 30 }), (cmds) => {
        const page = new Page();
        const model = { down: new Set() };
        fc.modelRun(() => ({ model, real: page }), cmds);
        for (const left of model.down) window.dispatchEvent(event('pointerup', left));
        page.advance(CLICK_WAIT_MS);
        for (const click of page.clicks) {
          expect(click.now, 'the pressed element is gone, so the tap is lost').toBe(click.before);
        }
        expect(page.changed, 'a change that no redraw shows').toBe(false);
        page.hold.stop();
        page.el.remove();
      }),
    );
  });

  it('holds nothing for a button that makes no click', () => {
    const page = new Page();
    page.el.dispatchEvent(event('pointerdown', 1, 2));
    page.hold.ask();
    expect(page.drawing).toBe(1);
    page.hold.stop();
  });

  it('ends the press at a context menu, which can come with no release', () => {
    const page = new Page();
    page.el.dispatchEvent(event('pointerdown', 1));
    page.hold.ask();
    window.dispatchEvent(event('contextmenu', 7));
    page.advance(CLICK_WAIT_MS - 1);
    expect(page.drawing).toBe(0);
    page.advance(1);
    expect(page.drawing).toBe(1);
    page.hold.stop();
  });

  it('ends the press when the window loses the focus, and not at a focus change in it', () => {
    const page = new Page();
    const input = page.el.appendChild(document.createElement('input'));
    page.el.dispatchEvent(event('pointerdown', 1));
    page.hold.ask();
    input.dispatchEvent(new FocusEvent('blur'));
    page.advance(CLICK_WAIT_MS);
    expect(page.drawing).toBe(0);
    window.dispatchEvent(new FocusEvent('blur'));
    page.advance(CLICK_WAIT_MS);
    expect(page.drawing).toBe(1);
    page.hold.stop();
  });

  it('holds the press of the first finger when a second one comes', () => {
    const page = new Page();
    page.el.dispatchEvent(event('pointerdown', 1, 0, true));
    page.el.dispatchEvent(event('pointerdown', 2));
    page.hold.ask();
    window.dispatchEvent(event('pointerup', 2));
    page.advance(CLICK_WAIT_MS);
    expect(page.drawing).toBe(0);
    page.hold.stop();
  });

  it('removes each listener when it stops', () => {
    const left = new Set();
    for (const target of [window, HTMLElement.prototype]) {
      const key = (type, fn, capture) => `${type} ${Boolean(capture)}`;
      vi.spyOn(target, 'addEventListener').mockImplementation((...a) => left.add(key(...a)));
      vi.spyOn(target, 'removeEventListener').mockImplementation((...a) => left.delete(key(...a)));
    }
    const hold = new PressHold(document.createElement('div'), () => {});
    hold.start();
    expect([...left].sort()).toEqual([
      'blur false',
      'contextmenu true',
      'pointercancel true',
      'pointerdown true',
      'pointerup true',
    ]);
    hold.stop();
    expect(left.size).toBe(0);
    vi.restoreAllMocks();
  });

  it('forgets a press that lost its release at the next first finger', () => {
    const page = new Page();
    page.el.dispatchEvent(event('pointerdown', 1));
    page.hold.ask();
    page.el.dispatchEvent(Object.assign(event('pointerdown', 2), { isPrimary: true }));
    expect(page.drawing).toBe(0);
    window.dispatchEvent(event('pointerup', 2));
    page.advance(CLICK_WAIT_MS);
    expect(page.drawing).toBe(1);
    page.hold.stop();
  });

  it('sees a press and a release that a control stops', () => {
    const page = new Page();
    const button = page.el.appendChild(document.createElement('button'));
    for (const type of ['pointerdown', 'pointerup']) {
      button.addEventListener(type, (e) => e.stopPropagation());
    }
    button.dispatchEvent(event('pointerdown', 1));
    page.hold.ask();
    expect(page.drawing).toBe(0);
    button.dispatchEvent(event('pointerup', 1));
    page.advance(CLICK_WAIT_MS);
    expect(page.drawing).toBe(1);
    page.hold.stop();
  });

  it('measures the wait from the last release', () => {
    const page = new Page();
    for (let i = 0; i < 2; i++) {
      page.el.dispatchEvent(event('pointerdown', 1));
      page.hold.ask();
      window.dispatchEvent(event('pointerup', 1));
      page.advance(CLICK_WAIT_MS - 1);
    }
    expect(page.drawing).toBe(0);
    page.advance(1);
    expect(page.drawing).toBe(1);
    page.hold.stop();
  });

  it('draws what waits when it stops, and then watches no press', () => {
    const page = new Page();
    page.el.dispatchEvent(event('pointerdown', 1));
    page.hold.ask();
    page.hold.stop();
    expect(page.drawing).toBe(1);
    page.el.dispatchEvent(event('pointerdown', 1));
    page.hold.ask();
    expect(page.drawing).toBe(2);
    // A new start watches again, and a second start adds nothing.
    page.hold.start();
    page.hold.start();
    page.el.dispatchEvent(event('pointerdown', 1));
    page.hold.ask();
    expect(page.drawing).toBe(2);
    page.hold.stop();
    expect(page.drawing).toBe(3);
    expect(vi.getTimerCount()).toBe(0);
  });
});
