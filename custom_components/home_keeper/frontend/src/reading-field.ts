/**
 * The meter reading of the completion dialog and of the skip dialog.
 *
 * 1 module for both dialogs, so the rules for the box are in 1 place: the box is there
 * at once for a task that uses readings, and a link opens it on each other task.
 */

import type { FormField, HaFormElement } from './forms';
import { t } from './i18n';
import type { Hass, Task } from './types';
import { readingUnit, setBtnWeight, showsReadingBox, taskRecordsReading } from './utils';

export interface ReadingFieldSpec {
  /** The form name of the field, which also gives its label. */
  name: 'reading' | 'skipReading';
  task: Task;
  hass?: Hass;
  value?: number;
  /** The reading is of a different meter than the one of now (`old_meter`). */
  otherMeter?: boolean;
  /** With no link, a task that does not use readings has no box. */
  noLink?: boolean;
  /** The user opened the box before this render. */
  open?: boolean;
  onOpen(): void;
  onChange(value: number | undefined): void;
  makeForm(
    schema: FormField[],
    data: Record<string, unknown>,
    onChange: (value: Record<string, unknown>) => void,
  ): HaFormElement;
}

/** A typed reading as a number, or undefined for an empty box. 0 is a reading. */
export function typedReading(value: unknown): number | undefined {
  if (value == null || value === '') return undefined;
  const reading = Number(value);
  return Number.isNaN(reading) ? undefined : reading;
}

/**
 * The form with the reading box. It is a form of its own, so that the link can put it in
 * place with no render, and a change here reports the reading only. A reading can be 0 or
 * negative, so the box has no minimum.
 */
function readingForm(spec: ReadingFieldSpec): HaFormElement {
  // As in the history: nothing says which unit a reading of a different meter has.
  const unit = spec.otherMeter ? '' : readingUnit(spec.task, spec.hass);
  const form = spec.makeForm(
    [
      {
        name: spec.name,
        selector: {
          number: { mode: 'box', step: 'any', ...(unit ? { unit_of_measurement: unit } : {}) },
        },
      },
    ],
    { [spec.name]: spec.value },
    (value) => spec.onChange(typedReading(value[spec.name])),
  );
  form.classList.add('hk-reading-form');
  // The usual helper says that Home Keeper reads the sensor. Here the user types.
  if (spec.otherMeter || !taskRecordsReading(spec.task)) form.computeHelper = () => t('help.readingTyped');
  return form;
}

/** The first input below *root*, also inside the shadow roots of Home Assistant. */
function inputIn(root: ParentNode): HTMLElement | null {
  for (const el of root.querySelectorAll<HTMLElement>('*')) {
    const input = el.tagName === 'INPUT' ? el : el.shadowRoot && inputIn(el.shadowRoot);
    if (input) return input;
  }
  return null;
}

/**
 * Move the focus into *form*, which took the place of the link that had the focus. The
 * `focus()` of `ha-form` does not reach a number box, and Home Assistant draws the box
 * some frames later. So look for the input on each frame, for about 1 second.
 */
function focusWhenDrawn(form: HaFormElement, tries = 60): void {
  requestAnimationFrame(() => {
    const input = inputIn(form.shadowRoot ?? form);
    if (input) input.focus();
    else if (tries > 1 && form.isConnected) focusWhenDrawn(form, tries - 1);
  });
}

/** Add the reading box to *body*, or the link that opens it. */
export function appendReadingField(body: HTMLElement, spec: ReadingFieldSpec): void {
  if (spec.open || showsReadingBox(spec.task)) {
    body.appendChild(readingForm(spec));
    return;
  }
  if (spec.noLink) return;
  const link = document.createElement('ha-button');
  link.className = 'hk-add-reading';
  setBtnWeight(link, 'tertiary');
  // The dialog body stretches each child. The link is as wide as its text.
  link.style.alignSelf = 'flex-start';
  link.textContent = t('field.reading');
  link.addEventListener('click', () => {
    spec.onOpen();
    const form = readingForm(spec);
    link.replaceWith(form);
    focusWhenDrawn(form);
  });
  body.appendChild(link);
}
