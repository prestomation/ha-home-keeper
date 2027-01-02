import { afterEach, beforeAll, beforeEach, describe, expect, it } from 'vitest';
import {
  definePanelStubs,
  emitChange,
  makeHass,
  mountPanel,
  waitFor,
} from './panel-harness.js';
import { HomeKeeperCard } from '../src/card.ts';
import { setFieldErrors, showFieldError } from '../src/dialogs.ts';
import { t } from '../src/i18n.ts';
import { openDeclarativeForm } from '../src/panel-declarative.ts';
import { openCompletionDialog } from '../src/panel-dialogs.ts';

/**
 * A save that a form refuses shows its error in view. An error for 1 field goes above
 * that field, which gets the keyboard. Each other error is the first line of the form, and
 * the form scrolls to it. `form-errors.spec.ts` proves the pixels in a real browser.
 */

beforeAll(() => {
  definePanelStubs();
  if (!customElements.get('home-keeper-card')) {
    customElements.define('home-keeper-card', HomeKeeperCard);
  }
});

let scrolled = [];
beforeEach(() => {
  scrolled = [];
  // jsdom has no scrollIntoView.
  Element.prototype.scrollIntoView = function scroll(options) {
    scrolled.push({ el: this, block: options?.block });
  };
});
afterEach(() => {
  delete Element.prototype.scrollIntoView;
  document.body.innerHTML = '';
});

/** Draw the parts of a real `ha-form` that the code reads: its fields and its error. */
function drawFields(form) {
  const root = form.shadowRoot ?? form.attachShadow({ mode: 'open' });
  root.innerHTML = '';
  const add = (tag) => root.appendChild(document.createElement(tag));
  for (const { name } of form.schema) {
    if (form.error?.[name]) add('ha-alert');
    const field = add('ha-selector');
    field.name = name;
    field.tabIndex = 0;
  }
  return root;
}

describe('showFieldError', () => {
  function makeForm() {
    const form = document.createElement('ha-form');
    form.schema = [{ name: 'kind' }, { name: 'name' }, { name: 'area_id' }];
    document.body.appendChild(form);
    form.updateComplete = Promise.resolve();
    return form;
  }

  it('gives the keyboard to the field and scrolls to its error', async () => {
    const form = makeForm();
    drawFields(form);
    // The element draws the error in its next update, as the real one does.
    form.updateComplete = Promise.resolve().then(() => drawFields(form));
    await showFieldError(form, { name: 'Name is required' });
    expect(form.error).toEqual({ name: 'Name is required' });
    expect(form.shadowRoot.activeElement?.name).toBe('name');
    expect(scrolled).toEqual([{ el: form.shadowRoot.querySelector('ha-alert'), block: 'center' }]);
  });

  it('uses the form itself when the field is not drawn', async () => {
    const form = makeForm();
    form.tabIndex = 0;
    await showFieldError(form, { name: 'Name is required' });
    expect(document.activeElement).toBe(form);
    expect(scrolled.map((s) => s.el)).toEqual([form]);
  });

  it('goes into a field that cannot take the keyboard itself', async () => {
    const form = makeForm();
    const field = [...drawFields(form).querySelectorAll('ha-selector')][1];
    field.removeAttribute('tabindex');
    const selector = field.attachShadow({ mode: 'open' }).appendChild(document.createElement('ha-selector-device'));
    const inner = selector.attachShadow({ mode: 'open' });
    inner.innerHTML = '<div></div><ha-generic-picker tabindex="0"></ha-generic-picker>';
    await showFieldError(form, { name: 'Pick a device' });
    expect(inner.activeElement?.localName).toBe('ha-generic-picker');
  });

  it('removes the error of an earlier save', async () => {
    const form = makeForm();
    form.insertAdjacentHTML('beforebegin', '<ha-alert class="hk-form-error">Refused</ha-alert>');
    await showFieldError(form, { name: 'Name is required' });
    expect(document.querySelector('.hk-form-error')).toBeNull();
  });

  it('does nothing with no form', async () => {
    await expect(showFieldError(null, { name: 'x' })).resolves.toBeUndefined();
  });

  it('removes the error at the next change of the form', () => {
    const form = makeForm();
    setFieldErrors(form, { name: 'x' });
    form.dispatchEvent(new CustomEvent('value-changed'));
    expect(form.error).toBeUndefined();
  });
});

const basics = (panel) => panel.shadowRoot.querySelector('#hk-task-form-basics');
const save = (panel, id) => panel.shadowRoot.querySelector(id).click();

describe('the task form with no name', () => {
  async function refused() {
    const { panel, addBtn } = await mountPanel('/tasks', makeHass());
    addBtn.click();
    const form = await waitFor(() => basics(panel));
    save(panel, '#f-save');
    return { panel, form };
  }

  it('shows the error at the name, in the form that is open', async () => {
    const { panel, form } = await refused();
    expect(basics(panel), 'a new form could not take the keyboard').toBe(form);
    expect(form.error).toEqual({ name: 'Name is required' });
    expect(panel.shadowRoot.querySelector('#hk-form ha-alert')).toBeNull();
  });

  it('keeps the error through a render, until the name changes', async () => {
    const { panel } = await refused();
    panel._render();
    expect(basics(panel).error).toEqual({ name: 'Name is required' });
    // A change in another section says nothing about the name.
    emitChange(panel.shadowRoot.querySelector('#hk-task-form-completion'), {});
    panel._render();
    expect(basics(panel).error).toEqual({ name: 'Name is required' });
    emitChange(basics(panel), { name: 'D' });
    expect(basics(panel).error).toBeUndefined();
    panel._render();
    expect(basics(panel).error).toBeUndefined();
  });
});

describe('the appliance form', () => {
  const identity = (panel) => panel.shadowRoot.querySelector('#hk-asset-form ha-form');

  async function open(hass = makeHass()) {
    const { panel, addBtn } = await mountPanel('/appliances', hass);
    addBtn.click();
    await waitFor(() => identity(panel));
    return panel;
  }

  it('shows a missing name and a missing device at their fields', async () => {
    const panel = await open();
    save(panel, '#a-save');
    expect(identity(panel).error).toEqual({ name: 'Name is required for a new appliance' });
    panel._render();
    expect(identity(panel).error, 'a render keeps it').toBeTruthy();

    emitChange(identity(panel), { kind: 'existing' });
    expect(identity(panel).error).toBeUndefined();
    await new Promise((r) => setTimeout(r)); // the first press ends
    save(panel, '#a-save');
    expect(identity(panel).error).toEqual({ device_id: 'Pick a device' });
  });

  it('scrolls to an error of the server', async () => {
    const hass = makeHass();
    const base = hass.callWS;
    hass.callWS = (msg) =>
      msg.type === 'home_keeper/add_asset' ? Promise.reject({ message: 'Refused' }) : base(msg);
    const panel = await open(hass);
    emitChange(identity(panel), { name: 'Boiler' });
    save(panel, '#a-save');
    await waitFor(() => scrolled.length);
    expect(scrolled.map((s) => s.el.textContent)).toEqual(['Refused']);
  });

  it('has no help text of the task form', async () => {
    const panel = await open();
    emitChange(identity(panel), { kind: 'existing' });
    const form = identity(panel);
    const texts = Object.fromEntries(
      ['name', 'device_id', 'area_id', ''].map((name) => [name, form.computeHelper({ name })]),
    );
    expect(texts).toEqual({
      name: 'A short name for the appliance, e.g. "Water heater".',
      device_id: '',
      area_id: '',
      '': '',
    });
  });
});

describe('the New task form of the card', () => {
  async function open(addTask) {
    const card = document.createElement('home-keeper-card');
    card.setConfig({ type: 'custom:home-keeper-card' });
    document.body.appendChild(card);
    card.hass = {
      language: 'en',
      callWS: async (msg) => {
        if (msg.type === 'home_keeper/add_task') return addTask();
        return msg.type === 'home_keeper/get_tasks' ? { tasks: [] } : {};
      },
    };
    (await waitFor(() => card.shadowRoot?.querySelector('#hk-add'))).click();
    const form = await waitFor(() => card.shadowRoot.querySelector('.hk-form ha-form'));
    return { card, form, create: () => card.shadowRoot.querySelector('#hk-create').click() };
  }

  it('shows a missing name at the field, in the form that is open', async () => {
    const { card, form, create } = await open();
    create();
    expect(card.shadowRoot.querySelector('.hk-form ha-form')).toBe(form);
    expect(form.error).toEqual({ name: 'Name is required' });
    emitChange(form, { name: 'D' });
    card._render();
    expect(card.shadowRoot.querySelector('.hk-form ha-form').error).toBeUndefined();
  });

  it('scrolls to an error of the server', async () => {
    const { form, create } = await open(() => Promise.reject({ message: 'Refused' }));
    emitChange(form, { name: 'Descale' });
    create();
    await waitFor(() => scrolled.length);
    expect(scrolled.map((s) => s.el.textContent)).toEqual(['Refused']);
  });
});

describe('a dialog shows its error first, where a render starts it', () => {
  const task = { id: 'A', name: 'Change filter', recurrence_type: 'floating', interval: 3, unit: 'months' };

  async function mount(failing) {
    const hass = makeHass({ tasks: [task] });
    const base = hass.callWS;
    hass.callWS = (msg) =>
      msg.type === failing ? Promise.reject({ message: 'Refused' }) : base(msg);
    const { panel } = await mountPanel('/tasks', hass);
    const press = async (selector) =>
      (await waitFor(() => panel.shadowRoot.querySelector(`#hk-dialog-host ${selector}`))).click();
    const first = () =>
      waitFor(() => {
        const body = panel.shadowRoot.querySelector('#hk-dialog-host .hk-completion-body');
        return body?.firstElementChild?.localName === 'ha-alert' && body.firstElementChild.textContent;
      });
    return { panel, press, first };
  }

  const needs = (fields) => ({
    ...task,
    completion_detail: 'required',
    completion_required_fields: fields,
  });

  it('completion: a field that is required gets the error', async () => {
    const { panel, press } = await mount();
    openCompletionDialog(panel, needs(['photo', 'note', 'cost']));
    const form = await waitFor(() => panel.shadowRoot.querySelector('#hk-dialog-host ha-form'));
    await press('[slot="primaryAction"]');
    expect(panel.shadowRoot.querySelector('#hk-dialog-host ha-form')).toBe(form);
    expect(form.error).toEqual({ note: t('completion.required') });
  });

  it('completion: a photo that is required', async () => {
    const { panel, press, first } = await mount();
    openCompletionDialog(panel, needs(['photo']));
    await press('[slot="primaryAction"]');
    expect(await first()).toBe(t('completion.required'));
  });

  it('completion: an error of the server', async () => {
    const { panel, press, first } = await mount('home_keeper/complete_task');
    openCompletionDialog(panel, task);
    await press('[slot="primaryAction"]');
    expect(await first()).toBe('Refused');
  });

  it('companion: an error of the server', async () => {
    const { panel, press, first } = await mount('home_keeper/add_declarative_companion');
    await openDeclarativeForm(panel, null);
    await press('.hk-decl-save');
    expect(await first()).toBe('Refused');
  });
});
