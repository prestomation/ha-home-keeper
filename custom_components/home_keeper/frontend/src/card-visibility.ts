/**
 * When the dashboard card hides itself (`hide_when_empty`), and when it tells Home Assistant.
 *
 * Home Assistant puts each card in a `hui-card` wrapper, and a Sections view puts that in a
 * grid cell. The wrapper reads the `hidden` property of the card when `hass`, its visibility
 * conditions or edit mode change, and when the card sends `card-visibility-changed`. A card
 * that hides itself after a load must thus send the event, or its space stays as a gap (#780).
 *
 * Pure: no Home Assistant code, no DOM and no clock.
 */

/** The event that tells the wrapper of Home Assistant to read `hidden` again. */
export const VISIBILITY_EVENT = 'card-visibility-changed';

export interface CardFacts {
  /** The option **Hide card when empty**. */
  readonly hideWhenEmpty: boolean;
  /** True after the first load. A card that loads shows its spinner. */
  readonly loaded: boolean;
  /** The card shows an error or a warning that the user must see. */
  readonly problem: boolean;
  /** Edit mode, the card editor and the card picker. The user must be able to select the card. */
  readonly preview: boolean;
  /** A form or a dialog of the card is open. The user must not lose it. */
  readonly busy: boolean;
  /** The number of tasks that the card shows. */
  readonly rows: number;
}

/** Whether the card hides itself. */
export function hidesCard(f: CardFacts): boolean {
  return f.hideWhenEmpty && f.loaded && !f.problem && !f.preview && !f.busy && f.rows === 0;
}

/** The new state of a card that is *hidden* now. `notify` is true only for a change, so the
 *  answer of Home Assistant to the event cannot cause the next event. */
export function visibilityStep(
  hidden: boolean,
  facts: CardFacts,
): { readonly hidden: boolean; readonly notify: boolean } {
  const next = hidesCard(facts);
  return { hidden: next, notify: next !== hidden };
}

/** The shortest wait. A wrong day end must not make a timer that never rests. */
const MIN_WAIT_MS = 1_000;
/** The longest wait of a hidden card, the same as the update interval of the integration. */
const HIDDEN_WAIT_MS = 5 * 60_000;

/**
 * The time until the card looks at its tasks again with no change of the data.
 *
 * The first instant after *dayEnd*, the last millisecond of a day, changes the tasks that are
 * due today. A filter with a moving window, such as `soon`, can match a task at any time. So a
 * *hidden* card looks more often, or it comes back too late.
 */
export function msToNextCheck(hidden: boolean, now: number, dayEnd: number): number {
  const nextDay = Math.max(MIN_WAIT_MS, dayEnd - now + 1);
  return hidden ? Math.min(HIDDEN_WAIT_MS, nextDay) : nextDay;
}
