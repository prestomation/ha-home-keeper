/**
 * A press and hold on a tile or a board card.
 *
 * The press belongs to the task and not to the card, because a refresh can replace each
 * card while the user holds one. The caller sends each pointer event to {@link pressStep}
 * and runs the hold timer. When the timer ends, {@link opensPage} says if the page opens.
 *
 * Pure: no DOM, no clock and no Home Assistant code.
 */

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
