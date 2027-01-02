/**
 * Dialog chrome shared by the panel and the dashboard card.
 *
 * Both surfaces now open the same Snooze and Skip dialogs, so the shell they are
 * built into has to live somewhere neither owns. Nothing here knows about tasks or
 * about either host: it builds an `ha-dialog` with a body and a footer and hands
 * them back for the caller to fill.
 *
 * `makeForm` takes `hass` and an optional `register` rather than reaching for a
 * component's own field, because the panel keeps every live form in a list it
 * re-hydrates on each `hass` update and the card does not.
 */

import type { FieldErrors, FormField, HaFormElement } from './forms';
import { ensureHaComponents, hasLegacyDialog } from './ha-components';
import { t } from './i18n';
import type { Hass } from './types';

/** The parts of a dialog a caller fills, plus the `mount` that attaches them. */
export interface DialogParts {
  dialog: HTMLElement;
  body: HTMLElement;
  footer: HTMLElement;
  mount: () => void;
}

/**
 * The layout while a Home Assistant component is not registered: the buttons of a dialog,
 * and the message of `createHaForm`. The panel and the card add it to their styles. A
 * registered element has its own layout.
 */
export const DIALOG_CSS = `
  ha-dialog-footer:not(:defined) {
    display: flex; align-items: center; justify-content: flex-end; gap: 12px; width: 100%;
  }
  ha-dialog-footer:not(:defined) > [slot='primaryAction'] { order: 1; }
  .hk-form-missing { margin: 8px 0; visibility: hidden; animation: hk-form-missing 0s forwards; }
  @keyframes hk-form-missing { to { visibility: visible; } }
`;

const FORM_NOTE_DELAY_MS = 3000;
/** The time of the first form that Home Assistant could not draw. */
let firstMissingForm: number | undefined;

/**
 * Make an `ha-form`. Until Home Assistant registers `ha-form`, the element holds a message
 * in place of the fields, so a form is never empty without a reason (#746). The message is
 * a plain child: the registered element has its own shadow root and does not draw it.
 * `DIALOG_CSS` shows it 3 s after the first form that had no fields, because most loads end
 * before that. A render makes the form again, and must not start the 3 s again.
 */
export function createHaForm(): HaFormElement {
  const form = document.createElement('ha-form') as HaFormElement;
  if (customElements.get('ha-form')) return form;
  void ensureHaComponents();
  const note = document.createElement('p');
  note.className = 'hk-form-missing';
  note.setAttribute('role', 'alert');
  note.textContent = t('error.formNotLoaded');
  firstMissingForm ??= performance.now();
  const left = FORM_NOTE_DELAY_MS - (performance.now() - firstMissingForm);
  note.style.animationDelay = `${Math.max(0, Math.round(left))}ms`;
  form.appendChild(note);
  return form;
}

/** True for a value that a required field refuses. */
export function isBlank(value: unknown): boolean {
  return value == null || String(value).trim() === '' || Number.isNaN(value);
}

/** The *errors* of required fields that are still empty in *value*, or not in it. */
export function stillMissing(
  errors: FieldErrors | undefined,
  value: Record<string, unknown>,
): FieldErrors | undefined {
  const left = Object.entries(errors ?? {}).filter(([name]) => isBlank(value[name]));
  return left.length ? Object.fromEntries(left) : undefined;
}

function dropFilledErrors(e: Event): void {
  const form = e.currentTarget as HaFormElement;
  const { value } = (e as CustomEvent<{ value: Record<string, unknown> }>).detail;
  form.error = stillMissing(form.error, value);
}

/** Show *errors* in *form*, each above its required field, until that field has a value. */
export function setFieldErrors(form: HaFormElement, errors: FieldErrors | undefined): void {
  form.error = errors;
  if (errors) form.addEventListener('value-changed', dropFilledErrors);
}

/**
 * Refuse a save because of the fields in *errors*: show each message above its field, give
 * the first field the keyboard and bring both into view. The form stays as it is, with no
 * render, because the fields of a new `ha-form` cannot take the keyboard yet.
 */
export async function showFieldError(form: HaFormElement | null, errors: FieldErrors): Promise<void> {
  if (!form) return;
  clearFormError(form);
  setFieldErrors(form, errors);
  await form.updateComplete;
  const { field, owner } = findField(form, errors) ?? { field: form, owner: form };
  if (owner !== form) {
    // A group draws its fields in a form of its own, which does not get the errors.
    setFieldErrors(owner, errors);
    await owner.updateComplete;
  }
  await focusDeep(field);
  reveal(owner.shadowRoot?.querySelector('ha-alert') ?? owner);
}

/** The first field of *form* in *errors*, also in a group, and the `ha-form` that draws it. */
function findField(
  form: HaFormElement,
  errors: FieldErrors,
  root: ShadowRoot | null = form.shadowRoot,
): { field: HTMLElement; owner: HaFormElement } | undefined {
  for (const el of root?.querySelectorAll<HTMLElement & { name?: string }>('*') ?? []) {
    if (el.localName === 'ha-selector' && el.name !== undefined && el.name in errors) {
      return { field: el, owner: form };
    }
    if (!el.localName.startsWith('ha-form')) continue;
    const owner = el.localName === 'ha-form' ? (el as HaFormElement) : form;
    const found = findField(owner, errors, el.shadowRoot);
    if (found) return found;
  }
  return undefined;
}

/** Draw *message* directly above *control*, which is not a field of a form, or remove it. */
export function setControlError(control: HTMLElement, message: string | undefined): void {
  const old = control.previousElementSibling;
  if (old?.classList.contains(CONTROL_ERROR_CLASS)) old.remove();
  if (message) control.before(errorAlert(message, CONTROL_ERROR_CLASS));
}

/** Refuse a save because of *control*, as {@link showFieldError} does for a field. */
export async function showControlError(control: HTMLElement, message: string): Promise<void> {
  clearFormError(control);
  setControlError(control, message);
  await focusDeep(control);
  reveal(control.previousElementSibling);
}

/** Remove the error of an earlier save near *el*. It is not the reason now. */
function clearFormError(el: HTMLElement): void {
  (el.getRootNode() as ParentNode).querySelector(`.${FORM_ERROR_CLASS}`)?.remove();
}

/**
 * Give *el* the keyboard. The `focus()` of some Home Assistant fields does nothing, such as
 * the device selector, so this goes down to the first element inside that takes it.
 */
async function focusDeep(el: HTMLElement): Promise<void> {
  let at: HTMLElement | undefined = el;
  while (at) {
    await (at as HaFormElement).updateComplete;
    at.focus();
    if ((at.getRootNode() as Document | ShadowRoot).activeElement === at) return;
    at = [...(at.shadowRoot?.querySelectorAll<HTMLElement>('*') ?? [])].find((child) =>
      child.localName.includes('-'),
    );
  }
}

/** The class of the error alert at the top of a form, for {@link revealFormError}. */
export const FORM_ERROR_CLASS = 'hk-form-error';
const CONTROL_ERROR_CLASS = 'hk-control-error';

function errorAlert(message: string, className: string): HTMLElement {
  const err = document.createElement('ha-alert');
  err.className = className;
  err.setAttribute('alert-type', 'error');
  err.textContent = message;
  return err;
}

/** Make *message* the first line of *body*, the top where a render starts a dialog. */
export function prependFormError(body: HTMLElement, message: string | undefined): void {
  if (!message) return;
  body.querySelector(`:scope > .${FORM_ERROR_CLASS}`)?.remove();
  body.prepend(errorAlert(message, FORM_ERROR_CLASS));
}

/** Bring the error alert that the last render of *root* drew into view. */
export function revealFormError(root: ShadowRoot | null, behavior?: ScrollBehavior): void {
  requestAnimationFrame(() => reveal(root?.querySelector(`.${FORM_ERROR_CLASS}`), behavior));
}

/** Scroll *el* to the middle, so that the fixed head of a drawer does not cover it. */
function reveal(el: Element | null | undefined, behavior?: ScrollBehavior): void {
  // jsdom has no scrollIntoView.
  if (typeof el?.scrollIntoView === 'function') el.scrollIntoView({ block: 'center', behavior });
}

/**
 * Build an open `ha-dialog` titled *title*, calling *onClosed* when it closes. The panel
 * and the card build each dialog here, so a change in Home Assistant needs 1 fix.
 *
 * The title is set **both** ways. The current `ha-dialog` shows the `headerTitle` slot and
 * ignores `heading` (#262). The one of Home Assistant 2026.1 shows `heading` and does not
 * draw a child whose slot it does not have. Neither shows the title twice.
 *
 * The buttons go in `<ha-dialog-footer slot="footer">`, because the current `ha-dialog`
 * does not draw a button that is slotted directly on it (#144). The footer does not have
 * to be registered: until then the browser draws its children as they are, and `DIALOG_CSS`
 * lays them out (#746). Only the 2026.1 `ha-dialog` takes the buttons directly.
 *
 * `onClosed` runs only for a dialog that is still on the page. `ha-dialog` also fires
 * `closed` when a render removes it, and each render of the panel or the card rebuilds the
 * dialog host. Without this check, a live update closed the dialog that the user had open.
 */
export function makeDialog(
  title: string,
  onClosed: () => void,
  tag: 'ha-dialog' | 'ha-adaptive-dialog' = 'ha-dialog',
): DialogParts {
  const dialog = document.createElement(tag);
  dialog.setAttribute('open', '');
  dialog.setAttribute('heading', title);
  const heading = document.createElement('span');
  heading.setAttribute('slot', 'headerTitle');
  heading.textContent = title;
  dialog.appendChild(heading);
  dialog.addEventListener('closed', () => {
    if (!dialog.isConnected) return;
    onClosed();
  });

  const body = document.createElement('div');
  body.className = 'hk-completion-body';

  // Tries again if the load at the start failed. It does nothing if all is there.
  void ensureHaComponents();
  const hasFooter = !hasLegacyDialog();
  const footer: HTMLElement = hasFooter ? document.createElement('ha-dialog-footer') : dialog;
  if (hasFooter) footer.setAttribute('slot', 'footer');

  // Deferred so the caller can fill body and footer in whatever order reads best,
  // while the dialog still reaches the DOM with its children already attached.
  const mount = (): void => {
    dialog.appendChild(body);
    if (hasFooter) dialog.appendChild(footer);
  };
  return { dialog, body, footer, mount };
}

/**
 * Build an `ha-form` for *schema* over *data*, reporting edits through *onChange*.
 *
 * Labels resolve from `field.<name>`, and helper text from `help.<name>` where a
 * string is authored — returning '' elsewhere so helpers appear only where we wrote
 * them. *register* receives the element for hosts that re-assign `hass` on update.
 */
export function makeForm(
  hass: Hass | undefined,
  schema: FormField[],
  data: Record<string, unknown>,
  onChange: (value: Record<string, unknown>) => void,
  register?: (form: HaFormElement) => void,
): HaFormElement {
  const form = createHaForm();
  form.hass = hass;
  form.schema = schema;
  form.data = data;
  form.computeLabel = (s: { name: string }): string => (s.name ? t('field.' + s.name) : '');
  form.computeHelper = (s: { name: string }): string => {
    if (!s.name) return '';
    const h = t('help.' + s.name);
    return h === 'help.' + s.name ? '' : h;
  };
  form.addEventListener('value-changed', (e: Event) => {
    const value = (e as CustomEvent<{ value: Record<string, unknown> }>).detail.value;
    onChange(value);
  });
  register?.(form);
  return form;
}
