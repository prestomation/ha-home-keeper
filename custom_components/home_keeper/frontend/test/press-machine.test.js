import * as fc from 'fast-check';
import { describe, expect, it } from 'vitest';
import { blocksMenu, isPressed, opensPage, pressStep } from '../src/press-machine.ts';

const down = (id = 'a', pointer = 1, touch = false) => ({ type: 'down', id, pointer, touch });
const press = (touch = false) => pressStep(null, down('a', 1, touch));

describe('pressStep', () => {
  it('starts an active press of the task', () => {
    expect(press(true)).toEqual({ id: 'a', pointer: 1, touch: true, active: true });
  });

  it.each([
    ['its own release', { type: 'up', pointer: 1 }, false],
    ['the release of another finger', { type: 'up', pointer: 2 }, true],
    ['its pointer leaving its card', { type: 'leave', id: 'a', pointer: 1 }, false],
    ['its pointer leaving another card', { type: 'leave', id: 'b', pointer: 1 }, true],
    ['another pointer leaving its card', { type: 'leave', id: 'a', pointer: 2 }, true],
    ['a menu on its card', { type: 'menu', id: 'a' }, false],
    ['a menu on another card', { type: 'menu', id: 'b' }, true],
    ['the end of the hold', { type: 'held' }, false],
  ])('after %s', (_name, event, active) => {
    expect(pressStep(press(), event)).toEqual({ ...press(), active });
  });

  it('keeps a touch when the phone opens its menu', () => {
    expect(pressStep(press(true), { type: 'menu', id: 'a' })).toEqual(press(true));
  });

  it('changes nothing with no press', () => {
    expect(pressStep(null, { type: 'held' })).toBeNull();
  });
});

describe('the questions of the caller', () => {
  const ended = (touch) => pressStep(press(touch), { type: 'held' });

  it('shows the press on its card only, and only while it is active', () => {
    expect(isPressed(press(), 'a')).toBe(true);
    expect(isPressed(press(), 'b')).toBe(false);
    expect(isPressed(ended(), 'a')).toBe(false);
    expect(isPressed(null, 'a')).toBe(false);
  });

  it('blocks the menu of a touch, also just after its hold', () => {
    expect(blocksMenu(press(true), 'a')).toBe(true);
    expect(blocksMenu(ended(true), 'a')).toBe(true);
    expect(blocksMenu(press(true), 'b')).toBe(false);
    expect(blocksMenu(press(false), 'a')).toBe(false);
    expect(blocksMenu(null, 'a')).toBe(false);
  });

  it('opens the page only for an active press of a shown card that no dialog covers', () => {
    expect(opensPage(press(), true, false)).toBe(true);
    expect(opensPage(press(), false, false)).toBe(false);
    expect(opensPage(press(), true, true)).toBe(false);
    expect(opensPage(ended(), true, false)).toBe(false);
    expect(opensPage(null, true, false)).toBe(false);
  });
});

/*
 * Model test. The world holds the pointers that are down and where each one is, as a
 * browser knows them. It gives the truth: the last press still counts if its pointer has
 * been down on its card without a break. The model never reads the fields of the machine.
 */
const IDS = ['a', 'b'];
const POINTERS = [1, 2];

const step = (name, check, run) => (...args) => ({
  check: (w) => check(w, ...args),
  run: (w, real) => {
    run(w, real, ...args);
    for (const id of IDS) expect(isPressed(real.s, id)).toBe(w.held?.id === id);
    expect(opensPage(real.s, true, false)).toBe(w.held !== null);
  },
  toString: () => `${name}(${args})`,
});

const Down = step(
  'Down',
  (w, pointer) => !(pointer in w.on),
  (w, real, pointer, id, touch) => {
    w.on[pointer] = id;
    w.held = { pointer, id, touch };
    real.s = pressStep(real.s, { type: 'down', id, pointer, touch });
  },
);
const Up = step(
  'Up',
  (w, pointer) => pointer in w.on,
  (w, real, pointer) => {
    delete w.on[pointer];
    if (w.held?.pointer === pointer) w.held = null;
    real.s = pressStep(real.s, { type: 'up', pointer });
  },
);
const Move = step(
  'Move',
  (w, pointer, id) => pointer in w.on && w.on[pointer] !== id,
  (w, real, pointer, id) => {
    const from = w.on[pointer];
    w.on[pointer] = id;
    if (w.held?.pointer === pointer) w.held = null;
    real.s = pressStep(real.s, { type: 'leave', id: from, pointer });
  },
);
const Menu = step(
  'Menu',
  () => true,
  (w, real, id) => {
    if (w.held?.id === id && !w.held.touch) w.held = null;
    real.s = pressStep(real.s, { type: 'menu', id });
  },
);
const Held = step(
  'Held',
  (w) => w.held !== null,
  (w, real) => {
    w.held = null;
    real.s = pressStep(real.s, { type: 'held' });
  },
);

describe('model', () => {
  it('agrees with the pointers on the screen', () => {
    const id = fc.constantFrom(...IDS);
    const pointer = fc.constantFrom(...POINTERS);
    fc.assert(
      fc.property(
        fc.commands([
          fc.tuple(pointer, id, fc.boolean()).map((a) => Down(...a)),
          pointer.map((a) => Up(a)),
          fc.tuple(pointer, id).map((a) => Move(...a)),
          id.map((a) => Menu(a)),
          fc.constant(Held()),
        ]),
        (commands) => {
          fc.modelRun(() => ({ model: { on: {}, held: null }, real: { s: null } }), commands);
        },
      ),
    );
  });
});
