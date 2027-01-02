/**
 * Keeps a redraw away from a press.
 *
 * The browser makes a click only if the element under the finger is still on the page at
 * the release. A redraw during the press replaces that element, and the tap does nothing.
 * So a redraw waits until no pointer is down and the click had time to come.
 *
 * {@link pressStep} is pure. {@link PressHold} connects it to the page.
 */

/** How long after a release the click can come. A touch click is a separate event. */
export const CLICK_WAIT_MS = 300;

export interface PressState {
  /** The ids of the pointers that are down. */
  readonly down: readonly number[];
  /** True after a release, until the time for its click is over. */
  readonly clickWaits: boolean;
  /** True when a redraw was asked for and did not run yet. */
  readonly drawWaits: boolean;
}

export type PressEvent =
  | { readonly type: 'down'; readonly id: number }
  /** A release or a cancel. With no `id`, all pointers are up. */
  | { readonly type: 'up'; readonly id?: number }
  /** The time for the click is over. */
  | { readonly type: 'settled' }
  /** The data changed, so the page needs a redraw. */
  | { readonly type: 'ask' }
  /** The redraw runs now. */
  | { readonly type: 'drawn' };

export const NO_PRESS: PressState = { down: [], clickWaits: false, drawWaits: false };

export function pressStep(s: PressState, e: PressEvent): PressState {
  switch (e.type) {
    case 'down':
      return { ...s, down: [...s.down.filter((id) => id !== e.id), e.id] };
    case 'up': {
      const down = e.id === undefined ? [] : s.down.filter((id) => id !== e.id);
      // The release of a press that started outside the element changes nothing.
      return down.length === s.down.length ? s : { ...s, down, clickWaits: true };
    }
    case 'settled':
      return { ...s, clickWaits: false };
    case 'ask':
      return { ...s, drawWaits: true };
    case 'drawn':
      return { ...s, drawWaits: false };
  }
}

/** True when the caller must redraw now. */
export function drawDue(s: PressState): boolean {
  return s.drawWaits && s.down.length === 0 && !s.clickWaits;
}

/** The events that end a press. They come on the window, because the release can land
 *  beside the element. Some browsers send no release after a context menu. */
const ENDS = ['pointerup', 'pointercancel', 'contextmenu'];

/** The window lost the focus, so the release of a press can be lost too. Each focus event
 *  of an element is in the capture phase of the window, so this one listens without it. */
const WINDOW_LEFT = 'blur';

export class PressHold {
  private _state = NO_PRESS;
  private _timer?: number;

  constructor(
    private readonly _el: HTMLElement,
    private readonly _draw: () => void,
  ) {}

  /** Watch the presses on the element. Call it each time the element is on the page. */
  start(): void {
    // In the capture phase, because a control can stop the event.
    this._el.addEventListener('pointerdown', this._onDown, true);
    for (const type of ENDS) window.addEventListener(type, this._onEnd, true);
    window.addEventListener(WINDOW_LEFT, this._onEnd);
  }

  /** The element leaves the page, so no click can come. */
  stop(): void {
    this._el.removeEventListener('pointerdown', this._onDown, true);
    for (const type of ENDS) window.removeEventListener(type, this._onEnd, true);
    window.removeEventListener(WINDOW_LEFT, this._onEnd);
    window.clearTimeout(this._timer);
    this._step({ type: 'up' });
    this._step({ type: 'settled' });
  }

  /** Redraw now, or after the press. More than 1 call during a press gives 1 redraw. */
  ask(): void {
    this._step({ type: 'ask' });
  }

  private _onDown = (e: PointerEvent): void => {
    // Only the primary button makes a click, and another one does not always send a release.
    if (e.button > 0) return;
    // A primary pointer is the first one down. So an older press that is still here lost its
    // release, and it must not hold the redraw for ever.
    if (e.isPrimary) this._step({ type: 'up' });
    this._step({ type: 'down', id: e.pointerId });
  };

  private _onEnd = (e: Event): void => {
    // A context menu and a lost focus name no pointer that is down: they end all presses.
    const all = e.type === 'contextmenu' || e.type === WINDOW_LEFT;
    const id = all ? undefined : (e as PointerEvent).pointerId;
    const before = this._state;
    this._step({ type: 'up', id });
    if (this._state === before) return;
    window.clearTimeout(this._timer);
    this._timer = window.setTimeout(() => this._step({ type: 'settled' }), CLICK_WAIT_MS);
  };

  private _step(e: PressEvent): void {
    this._state = pressStep(this._state, e);
    if (!drawDue(this._state)) return;
    this._state = pressStep(this._state, { type: 'drawn' });
    this._draw();
  }
}
