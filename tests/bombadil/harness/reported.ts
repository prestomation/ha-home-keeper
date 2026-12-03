/**
 * The pure part of `failedCommandIsReported`. It imports nothing, so a unit test
 * (`tests/frontend/bombadil-reported.test.js`) can load it without Bombadil.
 */

/** A failed write command. */
export interface Failure {
  /** Time of the failure, in ms. */
  t: number;
  name: string;
  code: string;
}

/** The time that a user has to see the error, in ms. */
export const REPORT_WITHIN_MS = 5000;

/** Like `querySelectorAll`, but also in shadow roots and slotted elements. */
export function queryAll(root: Element, selector: string): Element[] {
  const queue: Element[] = [root];
  const found: Element[] = [];
  while (queue.length > 0) {
    const el = queue.pop()!;
    if (el.matches(selector)) found.push(el);
    if (el.shadowRoot) queue.push(...Array.from(el.shadowRoot.children));
    else if (el instanceof HTMLSlotElement) queue.push(...el.assignedElements({ flatten: true }));
    else queue.push(...Array.from(el.children));
  }
  return found;
}

/**
 * How many visible error alerts are in an open dialog. The dialog of the card and
 * the dialog of the panel show the error of a failed command in place, with no toast.
 * *dialogs* are the selectors of an open dialog, for example `ha-dialog[open]`.
 */
export function dialogErrorCount(
  doc: Document,
  dialogs: string[],
  visible: (el: Element) => boolean,
): number {
  if (!doc.body) return 0;
  let count = 0;
  for (const dialog of queryAll(doc.body, dialogs.join(','))) {
    if (!visible(dialog)) continue;
    count += queryAll(dialog, 'ha-alert[alert-type="error"]').filter(visible).length;
  }
  return count;
}

/**
 * A failure is reported if the user could see it within the time limit:
 * - a validation answer (`invalid_*`) shows in the form that sent it;
 * - a toast (*notes*) showed up within the limit;
 * - an error alert in an open dialog (*alerts*) was visible within the limit.
 * *notes* and *alerts* are times in ms.
 */
export function isReported(f: Failure, notes: number[], alerts: number[]): boolean {
  if (f.code.startsWith('invalid_')) return true;
  const seen = (n: number) => n >= f.t && n <= f.t + REPORT_WITHIN_MS;
  return notes.some(seen) || alerts.some(seen);
}

/** The failures that are older than the limit and that the user could not see. */
export function unreported(
  failed: Failure[],
  now: number,
  notes: number[],
  alerts: number[],
): Failure[] {
  return failed
    .filter((f) => now - f.t > REPORT_WITHIN_MS)
    .filter((f) => !isReported(f, notes, alerts));
}
