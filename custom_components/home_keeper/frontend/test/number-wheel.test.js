import { afterEach, beforeAll, describe, expect, it } from 'vitest';
import { definePanelStubs, makeHass, mountPanel } from './panel-harness.js';
import { HomeKeeperCard, HomeKeeperCardEditor } from '../src/card.ts';
import { keepNumbersOnWheel } from '../src/utils.ts';

/**
 * The mouse wheel must not change a number field. A browser steps a number field that has
 * the keyboard, but not one that is read-only, and it steps it after the listeners ran.
 * jsdom does not step, so these tests read `readOnly` at that moment. `form-errors.spec.ts`
 * turns a real wheel.
 */

beforeAll(() => {
  definePanelStubs();
  for (const [tag, cls] of [
    ['home-keeper-card', HomeKeeperCard],
    ['home-keeper-card-editor', HomeKeeperCardEditor],
  ]) {
    if (!customElements.get(tag)) customElements.define(tag, cls);
  }
});

afterEach(() => {
  document.body.innerHTML = '';
});

const nextTask = () => new Promise((r) => setTimeout(r));

/** A field in its own shadow root below *parent*, as Home Assistant draws one. */
function addField(parent, type = 'number') {
  const box = parent.appendChild(document.createElement('div'));
  const field = document.createElement('input');
  field.type = type;
  box.attachShadow({ mode: 'open' }).appendChild(field);
  return field;
}

/** Turn the wheel over *el*. True when the browser would leave its value as it is. */
function wheelHolds(el) {
  const event = new WheelEvent('wheel', { bubbles: true, composed: true, cancelable: true });
  el.dispatchEvent(event);
  expect(event.defaultPrevented, 'the page must scroll').toBe(false);
  return el.readOnly === true;
}

describe('keepNumbersOnWheel', () => {
  function host() {
    const el = document.body.appendChild(document.createElement('div'));
    keepNumbersOnWheel(el);
    return el;
  }

  it('holds the focused number field, and gives it back with the keyboard', async () => {
    const field = addField(host());
    field.focus();
    expect(wheelHolds(field)).toBe(true);
    // A fast wheel sends more events before the field is editable again.
    expect(wheelHolds(field)).toBe(true);
    await nextTask();
    expect(field.readOnly).toBe(false);
    expect(field.getRootNode().activeElement).toBe(field);
  });

  it('leaves a field with no focus and a text field alone', () => {
    const parent = host();
    expect(wheelHolds(addField(parent))).toBe(false);
    const text = addField(parent, 'text');
    text.focus();
    expect(wheelHolds(text)).toBe(false);
    expect(wheelHolds(parent)).toBe(false);
  });

  it('does not make a read-only field editable', async () => {
    const field = addField(host());
    field.readOnly = true;
    field.focus();
    wheelHolds(field);
    await nextTask();
    expect(field.readOnly).toBe(true);
  });

  it('covers the panel, the card and the editor of the card', async () => {
    const { panel } = await mountPanel('/tasks', makeHass());
    const card = document.createElement('home-keeper-card');
    const editor = document.createElement('home-keeper-card-editor');
    card.setConfig({ type: 'custom:home-keeper-card' });
    editor.setConfig({ type: 'custom:home-keeper-card' });
    document.body.append(card, editor);
    for (const el of [panel, card, editor]) {
      const field = addField(el.shadowRoot);
      field.focus();
      expect(wheelHolds(field), el.localName).toBe(true);
    }
  });
});
