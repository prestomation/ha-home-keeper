import { afterEach, beforeAll, describe, expect, it } from 'vitest';
import {
  definePanelStubs,
  makeHass,
  stubLazyMarkdown,
  waitFor,
} from './panel-harness.js';
import { upgradeMarkdown } from '../src/markdown.ts';

/**
 * A late `ha-markdown` must not repaint the page (`form-focus.test.js`), but the notes
 * must still change from the escaped text to the formatted one.
 *
 * Own file because a custom element cannot be un-registered — this needs a registry
 * that has never seen `ha-markdown`, and each vitest file gets a fresh one.
 */

beforeAll(definePanelStubs);

afterEach(() => {
  document.body.innerHTML = '';
});

const NOTE = 'Use a **9V** battery & <b>test</b> it';
const task = {
  id: 'A',
  name: 'Change battery',
  notes: NOTE,
  recurrence_type: 'floating',
  interval: 3,
  unit: 'months',
  enabled: true,
};

describe('a late ha-markdown upgrade', () => {
  it('keeps the plain note while ha-markdown is not there', () => {
    document.body.innerHTML = '<div class="hk-md hk-md-plain">a</div>';
    upgradeMarkdown(document.body);
    expect(document.querySelector('.hk-md-plain')?.textContent).toBe('a');
    expect(document.querySelector('ha-markdown')).toBeNull();
  });

  it('formats the notes in place and leaves the rest of the page as it is', async () => {
    const registerMarkdown = stubLazyMarkdown();
    const panel = document.createElement('home-keeper-panel');
    panel.route = { prefix: '/home-keeper', path: '/tasks/A/notes' };
    document.body.appendChild(panel);
    panel.hass = makeHass({ tasks: [task] });
    const root = panel.shadowRoot;
    const plain = await waitFor(() => root.querySelector('.hk-md-plain'));
    expect(plain?.textContent).toBe(NOTE);
    const { className } = plain;
    const page = root.querySelector('.hk-wrap');

    registerMarkdown();

    const note = await waitFor(() => root.querySelector('ha-markdown'));
    expect(note, 'the note is formatted').toBeTruthy();
    expect(note.content).toBe(NOTE);
    expect(note.hasAttribute('breaks')).toBe(true);
    expect(note.className).toBe(className.replace(' hk-md-plain', ''));
    expect(root.querySelector('.hk-md-plain')).toBeNull();
    // The same page element: a new one would lose the focus and the work of the user.
    expect(root.querySelector('.hk-wrap')).toBe(page);
  });

  it('does nothing without a root', () => {
    // The panel has no shadow root before it is on the page.
    expect(customElements.get('ha-markdown')).toBeTruthy();
    expect(() => upgradeMarkdown(null)).not.toThrow();
  });
});
