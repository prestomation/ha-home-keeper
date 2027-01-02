/**
 * Load the Home Assistant components that the panel and the card need.
 *
 * Home Assistant registers most of its components only when a page that uses them
 * loads. Which ones a panel or a dashboard finds is thus an accident of the imports of
 * other pages. Until 2026.12 the more-info dialog, which Home Assistant loads on each
 * page, brought in the form and the dialog footer. In 2027.1 it does not, so each form
 * was empty and each dialog had no buttons (#746).
 *
 * This module does not wait for such an accident. It asks for the components through the
 * card helpers, the entry point that Home Assistant gives to custom cards. From 2027.1
 * `window.loadCardHelpers` is there on each page. Before that it is there on a dashboard
 * only, and Home Assistant loads the components itself.
 */

interface ShowDialogDetail {
  dialogImport?: () => Promise<unknown>;
}

interface CardHelpers {
  createCardElement?: (config: { type: string; [key: string]: unknown }) => HTMLElement;
  showAlertDialog?: (element: HTMLElement, params: Record<string, unknown>) => unknown;
}

/** The current attempt, so that callers at the same time share it. Cleared at its end. */
let pending: Promise<void> | undefined;

const missing = (tag: string): boolean => !customElements.get(tag);

/**
 * True for the `ha-dialog` of Home Assistant 2026.1, which has no `footer` slot. It takes
 * its buttons and its `heading` directly. The later `ha-dialog` has no `heading` property.
 */
export function hasLegacyDialog(): boolean {
  const dialog = customElements.get('ha-dialog');
  return Boolean(dialog && 'heading' in dialog.prototype);
}

const formMissing = (): boolean => missing('ha-form') || missing('ha-selector');
const dialogMissing = (): boolean =>
  !hasLegacyDialog() && (missing('ha-dialog') || missing('ha-dialog-footer'));

/** Built-in cards whose editor is an `ha-form`. The next one is for when 1 changes. */
const FORM_CARDS = ['button', 'tile', 'entities'];

/** To ask a built-in card for its editor loads the form that the editor is made of. */
async function loadForm(helpers: CardHelpers): Promise<void> {
  for (const type of FORM_CARDS) {
    try {
      const card = helpers.createCardElement?.({ type, entity: 'sun.sun', entities: [] });
      const maker = card?.constructor as { getConfigElement?: () => Promise<unknown> } | undefined;
      await maker?.getConfigElement?.();
    } catch {
      // The next card can still have the form.
    }
    if (!formMissing()) return;
  }
}

/**
 * The alert dialog is an `ha-dialog` with a footer. `showAlertDialog` sends an event that
 * holds the import of that dialog. The event goes to an element that is not on the page,
 * so no dialog opens.
 */
async function loadDialog(helpers: CardHelpers): Promise<void> {
  const target = document.createElement('div');
  let load: Promise<unknown> | undefined;
  target.addEventListener('show-dialog', (e) => {
    load = (e as CustomEvent<ShowDialogDetail>).detail.dialogImport?.();
  });
  void helpers.showAlertDialog?.(target, {});
  await load;
}

/**
 * Make Home Assistant register the form and the dialog parts that are not there yet.
 *
 * It never rejects. An element that registers later upgrades in place, so a caller does
 * not have to wait. A failed attempt is not kept, and the next call tries again.
 */
export function ensureHaComponents(): Promise<void> {
  if (!formMissing() && !dialogMissing()) return Promise.resolve();
  if (pending) return pending;
  const { loadCardHelpers } = window as { loadCardHelpers?: () => Promise<CardHelpers> };
  if (!loadCardHelpers) return Promise.resolve();
  pending = loadCardHelpers()
    .then((helpers) =>
      Promise.allSettled([
        formMissing() ? loadForm(helpers) : undefined,
        dialogMissing() ? loadDialog(helpers) : undefined,
      ]),
    )
    .then(
      () => undefined,
      () => undefined,
    )
    .finally(() => {
      pending = undefined;
    });
  return pending;
}
