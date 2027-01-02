/**
 * The 2 kinds of press and hold: on a tile or a board card of the panel
 * ({@link pressStep}), and on an action button of the dashboard card ({@link holdStep}).
 *
 * A press belongs to the task or to the button's key and not to the element, because a
 * refresh can replace each element while the user holds one. The caller sends each pointer
 * event to the step function and runs the timers.
 *
 * Pure: no DOM, no clock and no Home Assistant code.
 */

/** How long a press must last to be a hold, in milliseconds. */
export const HOLD_MS = 500;
/** How long after the release of a hold its click can come. A mouse that holds a button
 *  through a refresh gives no click, so the wait must end. */
export const CLICK_WAIT_MS = 300;

/** A press on a tile or a board card. When the hold timer ends, {@link opensPage} says if
 *  the page opens. */
export interface PressState {
  /** The task of the card that the user pressed. */
  readonly id: string;
  /** The `pointerId` of the finger or the mouse. */
  readonly pointer: number;
  readonly touch: boolean;
  /** False after the release, a cancel or the end of the hold. */
  readonly active: boolean;
}

export type PressEvent =
  | {
      readonly type: 'down';
      readonly id: string;
      readonly pointer: number;
      readonly touch: boolean;
    }
  /** The pointer was released, or the browser took it for a scroll. */
  | { readonly type: 'up'; readonly pointer: number }
  /** The pointer left the card of task `id`. */
  | { readonly type: 'leave'; readonly id: string; readonly pointer: number }
  /** A context menu opened on the card of task `id`. */
  | { readonly type: 'menu'; readonly id: string }
  /** The hold timer ended. */
  | { readonly type: 'held' };

export function pressStep(s: PressState | null, e: PressEvent): PressState | null {
  if (e.type === 'down') return { id: e.id, pointer: e.pointer, touch: e.touch, active: true };
  if (!s?.active || !ends(s, e)) return s;
  return { ...s, active: false };
}

function ends(s: PressState, e: Exclude<PressEvent, { type: 'down' }>): boolean {
  switch (e.type) {
    case 'up':
      return e.pointer === s.pointer;
    case 'leave':
      return e.id === s.id && e.pointer === s.pointer;
    case 'menu':
      return e.id === s.id && !s.touch;
    case 'held':
      return true;
  }
}

/** True while the card of task *id* must show that it is pressed. */
export function isPressed(s: PressState | null, id: string): boolean {
  return s?.active === true && s.id === id;
}

/** True when the menu of a long touch must not open. The touch can have ended by then. */
export function blocksMenu(s: PressState | null, id: string): boolean {
  return s?.touch === true && s.id === id;
}

/** True when the end of the hold timer opens the page. *shown* is true when the list still
 *  shows a card for the task, and *covered* when a dialog or a form opened during the hold.
 *  One that was open before the press does not count: a form can be beside the list. */
export function opensPage(s: PressState | null, shown: boolean, covered: boolean): boolean {
  return s?.active === true && shown && !covered;
}

/** A press on an action button of the dashboard card. A pointer has 1 press at most. */
export interface Hold {
  /** The action and the task of the button. */
  readonly key: string;
  readonly pointer: number;
  /** `pressed`: the hold timer runs. `held`: the hint shows and the pointer is still down.
   *  `released`: the pointer is up, and the click of this press can still come. */
  readonly phase: 'pressed' | 'held' | 'released';
}

export type HoldEvent =
  | { readonly type: 'down'; readonly key: string; readonly pointer: number }
  | { readonly type: 'up'; readonly pointer: number }
  /** The browser took the pointer, for a scroll or a menu. No click follows. */
  | { readonly type: 'cancel'; readonly pointer: number }
  /** The pointer left the button. It can come back, so a hold with its hint stays. */
  | { readonly type: 'leave'; readonly key: string; readonly pointer: number }
  /** The timer of the pointer ended: the hold timer, or the wait for the click. */
  | { readonly type: 'timer'; readonly pointer: number }
  /** A key was pressed on the button. */
  | { readonly type: 'key'; readonly key: string }
  | { readonly type: 'click'; readonly key: string };

export function holdStep(s: readonly Hold[], e: HoldEvent): readonly Hold[] {
  const without = (gone: (h: Hold) => boolean): readonly Hold[] => s.filter((h) => !gone(h));
  const waits = (h: Hold, key: string): boolean => h.key === key && h.phase === 'released';
  switch (e.type) {
    case 'down':
      // A click that comes after this press is not the click of an old hold.
      return [
        ...without((h) => h.pointer === e.pointer || waits(h, e.key)),
        { key: e.key, pointer: e.pointer, phase: 'pressed' },
      ];
    case 'up':
      return without((h) => h.pointer === e.pointer && h.phase === 'pressed').map((h) =>
        h.pointer === e.pointer ? { ...h, phase: 'released' } : h,
      );
    case 'cancel':
      return without((h) => h.pointer === e.pointer);
    case 'leave':
      return without((h) => h.pointer === e.pointer && h.key === e.key && h.phase === 'pressed');
    case 'timer':
      return without((h) => h.pointer === e.pointer && h.phase === 'released').map((h) =>
        h.pointer === e.pointer ? { ...h, phase: 'held' } : h,
      );
    case 'key':
      return without((h) => waits(h, e.key));
    case 'click': {
      const own = s.find((h) => waits(h, e.key));
      return without((h) => h === own);
    }
  }
}

/** The press of *pointer*, or undefined when it has none. */
export function holdOf(s: readonly Hold[], pointer: number): Hold | undefined {
  return s.find((h) => h.pointer === pointer);
}

/** False when a click on the button *key* now is the end of a hold that showed its hint.
 *  A click during the hold is from a key, a tool or another finger, so it acts. */
export function clickActs(s: readonly Hold[], key: string): boolean {
  return !s.some((h) => h.key === key && h.phase === 'released');
}
