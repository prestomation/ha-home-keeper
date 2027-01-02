import * as fc from 'fast-check';
import { describe, expect, it } from 'vitest';
import {
  blocksMenu,
  clickActs,
  holdOf,
  holdStep,
  isPressed,
  opensPage,
  pressStep,
} from '../src/press-machine.ts';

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
  it('agrees with the pointers on the screen', async () => {
    const id = fc.constantFrom(...IDS);
    const pointer = fc.constantFrom(...POINTERS);
    await fc.assert(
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

describe('holdStep', () => {
  const run = (...events) => events.reduce(holdStep, []);
  const press1 = { type: 'down', key: 'a', pointer: 1 };
  const timer = { type: 'timer', pointer: 1 };
  const up = { type: 'up', pointer: 1 };
  const hold = (phase, key = 'a', pointer = 1) => ({ key, pointer, phase });

  it.each([
    ['a press', [press1], [hold('pressed')]],
    ['a tap', [press1, up], []],
    ['a hold', [press1, timer], [hold('held')]],
    ['the release of a hold', [press1, timer, up], [hold('released')]],
    ['the click of a hold', [press1, timer, up, { type: 'click', key: 'a' }], []],
    ['the end of the wait', [press1, timer, up, timer], []],
    ['a cancel of a hold', [press1, timer, { type: 'cancel', pointer: 1 }], []],
    ['a press that leaves', [press1, { type: 'leave', key: 'a', pointer: 1 }], []],
    ['a leave of another button', [press1, { type: 'leave', key: 'b', pointer: 1 }], [hold('pressed')]],
    ['a hold that leaves', [press1, timer, { type: 'leave', key: 'a', pointer: 1 }], [hold('held')]],
    ['a key during a hold', [press1, timer, { type: 'key', key: 'a' }], [hold('held')]],
    ['a key after a hold', [press1, timer, up, { type: 'key', key: 'a' }], []],
    ['a second press with no release', [press1, timer, { ...press1, key: 'b' }], [hold('pressed', 'b')]],
  ])('after %s', (_name, events, state) => {
    expect(run(...events)).toEqual(state);
  });

  // Finger 2 presses button b first. The events of finger 1 on button a do not touch it.
  const press2 = { type: 'down', key: 'b', pointer: 2 };
  const timer2 = { type: 'timer', pointer: 2 };
  const up2 = { type: 'up', pointer: 2 };
  it.each([
    ['a press and a hold', [press2], [press1, timer], 'pressed', [hold('held')]],
    ['a cancel', [press2], [press1, { type: 'cancel', pointer: 1 }], 'pressed', []],
    ['a new press', [press2, timer2, up2], [press1], 'released', [hold('pressed')]],
    ['the end of the wait', [press2, timer2, up2], [press1, timer, up, timer], 'released', []],
    ['a key', [press2, timer2, up2], [{ type: 'key', key: 'a' }], 'released', []],
  ])('keeps the press of another finger after %s', (_name, before, events, phase, own) => {
    expect(run(...before, ...events)).toEqual([hold(phase, 'b', 2), ...own]);
  });

  it('forgets each release of a button at a key on it', () => {
    // Both fingers hold the button before the first release.
    const both = run(press1, { ...press1, pointer: 2 }, timer, timer2, up, up2);
    expect(both).toEqual([hold('released'), hold('released', 'a', 2)]);
    expect(holdStep(both, { type: 'key', key: 'a' })).toEqual([]);
  });

  it('finds the press of a pointer', () => {
    const s = run(press1, { type: 'down', key: 'a', pointer: 2 });
    expect(holdOf(s, 2)).toEqual(hold('pressed', 'a', 2));
    expect(holdOf(s, 3)).toBeUndefined();
  });
});

/*
 * Model test of the buttons. The world knows the source of each click, and the machine
 * does not. The rule: only the click that ends a hold does nothing. The world keeps, for
 * each pointer, the button it is down on, and if its hint showed. A release after a hint
 * owes 1 click, which comes now, or never (`lost`). The wait ends before a click comes
 * from a tool.
 */
const act = (name, check, run) => (...args) => ({
  check: (w) => check(w, ...args),
  run: (w, real) => {
    run(w, (e) => (real.s = holdStep(real.s, e)), real, ...args);
    // The machine keeps a press only for a pointer that can still give a hint or a click.
    for (const p of POINTERS) {
      const on = w.on[p];
      const live = on ? !on.out || on.hint : w.owed[p] !== null;
      expect(holdOf(real.s, p) !== undefined, `pointer ${p}`).toBe(live);
    }
  },
  toString: () => `${name}(${args})`,
});
const clickOn = (real, send, key, acts) => {
  expect(clickActs(real.s, key)).toBe(acts);
  send({ type: 'click', key });
};
/** No click of button *key* is owed. With 1 owed, nothing can tell it from another click. */
const idle = (w, key) => !Object.values(w.owed).includes(key);

const Press = act(
  'Press',
  (w, pointer) => !w.on[pointer],
  (w, send, _real, pointer, key) => {
    // A browser sends an owed click before the next press, so it does not come now.
    for (const p of POINTERS) if (p === pointer || w.owed[p] === key) w.owed[p] = null;
    w.on[pointer] = { key, hint: false, out: false };
    send({ type: 'down', key, pointer });
  },
);
const Hint = act(
  'Hint',
  (w, pointer) => w.on[pointer] && !w.on[pointer].hint && !w.on[pointer].out,
  (w, send, _real, pointer) => {
    w.on[pointer].hint = true;
    send({ type: 'timer', pointer });
  },
);
const Leave = act(
  'Leave',
  (w, pointer) => w.on[pointer] && !w.on[pointer].out,
  (w, send, _real, pointer) => {
    w.on[pointer].out = true;
    send({ type: 'leave', key: w.on[pointer].key, pointer });
  },
);
/** The browser sends the click of a release directly after it. *touch* sends a leave first. */
const Release = act(
  'Release',
  (w, pointer) => w.on[pointer] && idle(w, w.on[pointer].key),
  (w, send, real, pointer, lost, touch) => {
    const { key, hint, out } = w.on[pointer];
    w.on[pointer] = null;
    send({ type: 'up', pointer });
    if (touch) send({ type: 'leave', key, pointer });
    if (!out && !lost) clickOn(real, send, key, !hint);
    else if (hint) w.owed[pointer] = key;
  },
);
const Cancel = act(
  'Cancel',
  (w, pointer) => w.on[pointer],
  (w, send, _real, pointer) => {
    w.on[pointer] = null;
    send({ type: 'cancel', pointer });
  },
);
const WaitEnds = act(
  'WaitEnds',
  (w, pointer) => w.owed[pointer] !== null,
  (w, send, _real, pointer) => {
    w.owed[pointer] = null;
    send({ type: 'timer', pointer });
  },
);
const KeyClick = act(
  'KeyClick',
  () => true,
  (w, send, real, key) => {
    for (const p of POINTERS) if (w.owed[p] === key) w.owed[p] = null;
    send({ type: 'key', key });
    clickOn(real, send, key, true);
  },
);
const ToolClick = act(
  'ToolClick',
  (w, key) => idle(w, key),
  (w, send, real, key) => clickOn(real, send, key, true),
);

describe('model of the card buttons', () => {
  it('stops only the click that ends a hold', async () => {
    const pointer = fc.constantFrom(...POINTERS);
    const key = fc.constantFrom(...IDS);
    const bool = fc.boolean();
    await fc.assert(
      fc.property(
        // Short lists find few breaks, because a break needs 2 presses.
        fc.commands(
          [
            fc.tuple(pointer, key).map((a) => Press(...a)),
            pointer.map((a) => Hint(a)),
            pointer.map((a) => Leave(a)),
            fc.tuple(pointer, bool, bool).map((a) => Release(...a)),
            pointer.map((a) => Cancel(a)),
            pointer.map((a) => WaitEnds(a)),
            key.map((a) => KeyClick(a)),
            key.map((a) => ToolClick(a)),
          ],
          { size: '+1' },
        ),
        (commands) => {
          const model = () => ({ on: {}, owed: { 1: null, 2: null } });
          fc.modelRun(() => ({ model: model(), real: { s: [] } }), commands);
        },
      ),
    );
  });
});
