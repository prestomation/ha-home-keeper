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

  it('finds a field in a group, and shows its error there', async () => {
    const form = makeForm();
    form.schema = [{ name: 'kind' }];
    const group = drawFields(form).appendChild(document.createElement('ha-form-expandable'));
    const inner = document.createElement('ha-form');
    group.attachShadow({ mode: 'open' }).appendChild(inner);
    inner.schema = [{ name: 'other' }, { name: 'name' }];
    drawFields(inner);
    // The next update of a real form adds the error and keeps the fields.
    Object.defineProperty(inner, 'updateComplete', {
      get: async () => void inner.shadowRoot.prepend(document.createElement('ha-alert')),
    });
    await showFieldError(form, { name: 'Name is required' });
    expect(inner.error).toEqual({ name: 'Name is required' });
    expect(inner.shadowRoot.activeElement?.name).toBe('name');
    expect(scrolled.map((s) => s.el)).toEqual([inner.shadowRoot.querySelector('ha-alert')]);
  });

  it('does nothing with no form', async () => {
    await expect(showFieldError(null, { name: 'x' })).resolves.toBeUndefined();
  });

  it('keeps an error until its own field has a value', () => {
    const form = makeForm();
    setFieldErrors(form, { name: 'x', area_id: 'y' });
    emitChange(form, { kind: 'a', name: ' ', area_id: undefined });
    expect(form.error).toEqual({ name: 'x', area_id: 'y' });
    emitChange(form, { kind: 'a', name: 'Boiler', area_id: undefined });
    expect(form.error).toEqual({ area_id: 'y' });
    emitChange(form, { kind: 'a', name: 'Boiler', area_id: 'kitchen' });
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

/** The texts of the errors that are not at a field. */
const formErrors = (root) => [...root.querySelectorAll('.hk-form-error')].map((e) => e.textContent);
const tick = () => new Promise((r) => setTimeout(r));
/** *hass* with *command* refused. */
function refusing(hass, command) {
  const base = hass.callWS;
  hass.callWS = (msg) =>
    msg.type === `home_keeper/${command}` ? Promise.reject({ message: 'Refused' }) : base(msg);
  return hass;
}

describe('an empty field after a refusal of the server replaces that error for good', () => {
  async function check(panel, press, change, error) {
    change('Descale');
    press();
    await waitFor(() => formErrors(panel.shadowRoot).length);
    expect(formErrors(panel.shadowRoot)).toEqual(['Refused']);
    await tick();
    change('');
    press();
    await tick();
    expect(error()).toBeTruthy();
    expect(formErrors(panel.shadowRoot)).toEqual([]);
    panel._render();
    expect(error()).toBeTruthy();
    expect(formErrors(panel.shadowRoot)).toEqual([]);
  }

  it('task', async () => {
    const { panel, addBtn } = await mountPanel('/tasks', refusing(makeHass(), 'add_task'));
    addBtn.click();
    await waitFor(() => basics(panel));
    // `emitChange` also clears the error state of the form, so set the draft itself.
    const change = (name) => (panel._edit.task.name = name);
    await check(panel, () => save(panel, '#f-save'), change, () => basics(panel).error?.name);
  });

  it('appliance', async () => {
    const { panel, addBtn } = await mountPanel('/appliances', refusing(makeHass(), 'add_asset'));
    addBtn.click();
    const form = () => panel.shadowRoot.querySelector('#hk-asset-form ha-form');
    await waitFor(form);
    const change = (name) => (panel._assetEdit.asset.name = name);
    await check(panel, () => save(panel, '#a-save'), change, () => form().error?.name);
  });

  it('completion', async () => {
    const { panel } = await mountPanel('/tasks', refusing(makeHass(), 'complete_task'));
    const task = { id: 'A', name: 'Descale', recurrence_type: 'floating', interval: 3, unit: 'months' };
    openCompletionDialog(panel, {
      ...task,
      completion_detail: 'required',
      completion_required_fields: ['note'],
    });
    const form = () => panel.shadowRoot.querySelector('#hk-dialog-host ha-form');
    await waitFor(form);
    const change = (note) => (panel._completion.data = { note });
    const press = () => save(panel, '#hk-dialog-host [slot="primaryAction"]');
    await check(panel, press, change, () => form().error?.note);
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
    const { card, form, create } = await open(() => Promise.reject({ message: 'Refused' }));
    emitChange(form, { name: 'Descale' });
    create();
    await waitFor(() => scrolled.length);
    expect(scrolled.map((s) => s.el.textContent)).toEqual(['Refused']);
    const alert = card.shadowRoot.querySelector('.hk-form ha-alert');
    expect(alert.nextElementSibling?.localName, 'above the fields').toBe('ha-form');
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
    const message = t('completion.required');
    expect(form.error).toEqual({ photo: message, note: message, cost: message });
    panel._render();
    const again = panel.shadowRoot.querySelector('#hk-dialog-host ha-form');
    expect(again.error?.cost, 'a render keeps it').toBe(message);
    emitChange(again, { note: 'x' });
    panel._render();
    const left = panel.shadowRoot.querySelector('#hk-dialog-host ha-form').error;
    expect(left, 'the other details are still missing').toEqual({ photo: message, cost: message });
  });

  it('completion: a required photo with no picker shows its error first', async () => {
    const { panel, press, first } = await mount();
    openCompletionDialog(panel, needs(['photo']));
    await press('[slot="primaryAction"]');
    expect(await first()).toBe(t('completion.required'));
  });

  it('completion: with no picker, a missing photo also shows beside a missing field', async () => {
    const { panel, press, first } = await mount();
    openCompletionDialog(panel, needs(['photo', 'note']));
    await press('[slot="primaryAction"]');
    await press('[slot="primaryAction"]');
    expect(await first()).toBe(t('completion.required'));
    await tick();
    expect(formErrors(panel.shadowRoot)).toHaveLength(1);
  });

  it('completion: the photo error moves to the picker when it loads', async () => {
    const { panel, press, first } = await mount();
    openCompletionDialog(panel, needs(['photo']));
    await press('[slot="primaryAction"]');
    await first();
    customElements.define('ha-picture-upload', class extends HTMLElement {});
    panel._render();
    expect(formErrors(panel.shadowRoot)).toEqual([]);
    const upload = panel.shadowRoot.querySelector('#hk-dialog-host ha-picture-upload');
    expect(upload.previousElementSibling.textContent).toBe(t('completion.required'));
  });

  describe('with the picker', () => {
    beforeAll(() => {
      if (!customElements.get('ha-picture-upload')) {
        customElements.define('ha-picture-upload', class extends HTMLElement {});
      }
    });
    const q = (panel, s) => panel.shadowRoot.querySelector(`#hk-dialog-host ${s}`);
    const above = (panel) => q(panel, 'ha-picture-upload').previousElementSibling;

    it('completion: a required photo has a mark, and its error until a photo is picked', async () => {
      const { panel, press } = await mount();
      openCompletionDialog(panel, needs(['photo']));
      await press('[slot="primaryAction"]');
      await waitFor(() => scrolled.length);
      expect(q(panel, '.hk-completion-photo-label').textContent).toBe('Photo*');
      expect(scrolled[0].el).toBe(above(panel));
      expect(above(panel).textContent).toBe(t('completion.required'));
      expect(formErrors(panel.shadowRoot)).toEqual([]);
      panel._render();
      expect(above(panel).localName, 'a render keeps it').toBe('ha-alert');

      const upload = q(panel, 'ha-picture-upload');
      upload.value = '/api/image/1';
      upload.dispatchEvent(new CustomEvent('change'));
      expect(above(panel).localName).toBe('div');
      panel._render();
      expect(above(panel).localName).toBe('div');
    });

    it('completion: a missing photo, or a new one, replaces an error of the server', async () => {
      const { panel, press } = await mount('home_keeper/complete_task');
      openCompletionDialog(panel, needs(['photo']));
      const refused = async () => {
        panel._completion.data = { photo: '/api/image/1' };
        await press('[slot="primaryAction"]');
        await waitFor(() => formErrors(panel.shadowRoot).length);
        await tick();
      };
      await refused();
      panel._completion.data = {};
      await press('[slot="primaryAction"]');
      await tick();
      expect(formErrors(panel.shadowRoot)).toEqual([]);

      await refused();
      q(panel, 'ha-picture-upload').dispatchEvent(new CustomEvent('change'));
      panel._render();
      expect(formErrors(panel.shadowRoot)).toEqual([]);
    });

    it('completion: an optional photo has no mark', async () => {
      const { panel } = await mount();
      openCompletionDialog(panel, needs(['note']));
      await waitFor(() => q(panel, 'ha-picture-upload'));
      expect(q(panel, '.hk-completion-photo-label').textContent).toBe('Photo');
    });

    it('completion: a missing field and photo both show, and the field comes first', async () => {
      const { panel, press } = await mount();
      openCompletionDialog(panel, needs(['photo', 'note']));
      await press('[slot="primaryAction"]');
      await waitFor(() => scrolled.length);
      expect(above(panel).localName).toBe('ha-alert');
      expect(scrolled.map((s) => s.el)).toEqual([q(panel, 'ha-form')]);
      emitChange(q(panel, 'ha-form'), { note: 'x' });
      panel._render();
      expect(above(panel).localName, 'the photo is still missing').toBe('ha-alert');
    });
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
