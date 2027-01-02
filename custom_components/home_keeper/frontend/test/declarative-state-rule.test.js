import { afterEach, beforeAll, describe, expect, it } from 'vitest';
import { definePanelStubs, emitChange, waitFor } from './panel-harness.js';

/**
 * The state box of the companion dialog. "Is not on" is true for each state of a
 * printer, so the default `on` leaves the box when the user selects "Is not". The box
 * offers the states of the matched entities, and a typed name becomes the raw state.
 */
beforeAll(() => {
  definePanelStubs();
});

afterEach(() => {
  document.querySelectorAll('home-keeper-panel').forEach((el) => el.remove());
});

const STORED = {
  id: 'spec-1',
  name: 'Printers',
  description: '',
  enabled: true,
  selection: { domain: 'sensor' },
  trigger: { mode: 'state', state: 'Ready' },
  task_template: { name_template: 'Check {{ friendly_name }}', notes_template: '' },
  per_entity_overrides: {},
};

async function openDialog(button, companion = STORED) {
  const previews = [];
  const panel = document.createElement('home-keeper-panel');
  panel.route = { prefix: '/home-keeper', path: '/settings' };
  document.body.appendChild(panel);
  panel.hass = {
    language: 'en',
    states: {
      'sensor.printer': { state: 'ready', attributes: { mode: 'Eco' } },
      'sensor.copier': { state: 'sleeping', attributes: {} },
    },
    devices: {},
    callWS(msg) {
      switch (msg.type) {
        case 'home_keeper/get_tasks':
          return Promise.resolve({ tasks: [] });
        case 'home_keeper/get_assets':
          return Promise.resolve({ assets: [] });
        case 'home_keeper/get_options':
          return Promise.resolve({ options: {} });
        case 'home_keeper/list_declarative_companions':
          return Promise.resolve({ companions: [companion] });
        case 'home_keeper/preview_declarative_companion':
          previews.push(JSON.parse(JSON.stringify(msg.companion)));
          return Promise.resolve({
            count: 2,
            over_cap: false,
            warnings: [],
            matched: ['sensor.printer', 'sensor.copier'].map((entity_id) => ({
              entity_id,
              rendered_name: entity_id,
            })),
          });
        case 'frontend/get_user_data':
          return Promise.resolve({ value: msg.key === 'home_keeper_intro_dismissed' });
        default:
          return Promise.resolve({});
      }
    },
  };
  const open = await waitFor(() => panel.shadowRoot?.querySelector(button), 5000);
  open.click();
  const section = (key) => panel.shadowRoot?.querySelector(`[data-decl-section="${key}"]`);
  await waitFor(() => section('trigger'));
  const form = section('trigger');
  const options = () => form.schema.find((f) => f.name === 'state').selector.select.options;
  return { panel, form, section, previews, options, trigger: () => panel._declDialog.draft.trigger };
}

const IS = { state_comparison: '==' };
const IS_NOT = { state_comparison: '!=' };

describe('the default state of a new companion', () => {
  it('leaves the box for "is not", and comes back for "is"', async () => {
    const { form, trigger } = await openDialog('.hk-decl-add');
    expect(form.data.state).toBe('on');
    emitChange(form, IS_NOT);
    expect(form.data.state).toBe('');
    expect(trigger()).toMatchObject({ not_state: '' });
    emitChange(form, { for_seconds: 60 });
    expect(form.data).toMatchObject({ state: '', for_seconds: 60 });
    emitChange(form, IS);
    expect(form.data.state).toBe('on');
    expect(trigger()).toMatchObject({ state: 'on' });
    expect(trigger()).not.toHaveProperty('not_state');
  });

  it('stays for a binary sensor, and follows a change of the domain', async () => {
    const { form, section } = await openDialog('.hk-decl-add');
    emitChange(section('selection'), { domain: 'binary_sensor' });
    emitChange(form, IS_NOT);
    expect(form.data.state).toBe('on');
    emitChange(section('selection'), { domain: 'sensor' });
    expect(form.data.state).toBe('');
    emitChange(section('selection'), { domain: 'binary_sensor' });
    expect(form.data.state).toBe('on');
  });

  it('never replaces a state that the user gave', async () => {
    const { form, trigger } = await openDialog('.hk-decl-add');
    emitChange(form, { state: 'sleeping' });
    emitChange(form, { state: 'on' });
    emitChange(form, IS_NOT);
    expect(form.data.state).toBe('on');
    emitChange(form, { state: undefined });
    emitChange(form, IS);
    expect(trigger()).toMatchObject({ state: '' });
  });
});

describe('a change of the trigger mode and back', () => {
  for (const button of ['.hk-decl-add', '.hk-decl-edit']) {
    it(`starts from the default state again (${button})`, async () => {
      const { panel, form, section } = await openDialog(button);
      emitChange(form, { state: 'ready' });
      emitChange(form, { mode: 'threshold' });
      const other = await waitFor(() => section('trigger') !== form && section('trigger'));
      emitChange(other, { mode: 'state' });
      const again = await waitFor(() => section('trigger') !== other && section('trigger'));
      expect(again.data.state).toBe('on');
      emitChange(again, IS_NOT);
      expect(again.data.state).toBe('');
      expect(panel._declDialog.draft.trigger).toMatchObject({ not_state: '' });
    });
  }
});

describe('the states of the matched entities', () => {
  it('are in the list, and a typed name becomes the raw state', async () => {
    const { form, options, trigger } = await openDialog('.hk-decl-add');
    await waitFor(() => options().length === 2, 3000);
    expect(options().map((o) => o.value)).toEqual(['ready', 'sleeping']);
    emitChange(form, { ...IS_NOT, state: 'Ready' });
    expect(form.data.state).toBe('ready');
    expect(trigger()).toMatchObject({ mode: 'state', not_state: 'ready' });
    emitChange(form, { attribute: 'mode' });
    expect(options().map((o) => o.value)).toEqual(['Eco']);
  });

  it('correct a name that the user typed before the preview came', async () => {
    const { form, options } = await openDialog('.hk-decl-add');
    emitChange(form, { ...IS_NOT, state: 'Ready' });
    expect(form.data.state).toBe('Ready');
    await waitFor(() => options().length === 2, 3000);
    expect(form.data.state).toBe('ready');
  });

  it('come from the newest preview, also when an older answer comes later', async () => {
    const { panel, form, options, previews } = await openDialog('.hk-decl-add');
    await waitFor(() => options().length === 2, 3000);
    const answers = [];
    const call = panel._hass.callWS;
    panel._hass.callWS = (msg) =>
      msg.type === 'home_keeper/preview_declarative_companion'
        ? new Promise((resolve) => {
            answers.push((ids) =>
              resolve({
                count: 1,
                over_cap: false,
                warnings: [],
                matched: ids.map((entity_id) => ({ entity_id, rendered_name: entity_id })),
              }),
            );
          })
        : call(msg);
    emitChange(form, { for_seconds: 1 });
    await waitFor(() => answers.length === 1, 3000);
    emitChange(form, { for_seconds: 2 });
    await waitFor(() => answers.length === 2, 3000);
    answers[1](['sensor.copier']);
    await waitFor(() => options().length === 1);
    answers[0](['sensor.printer']);
    await new Promise((r) => setTimeout(r, 20));
    expect(options().map((o) => o.value)).toEqual(['sleeping']);
    expect(previews.length).toBeGreaterThan(0);
  });

  it('do not change a stored state until the user edits the rule', async () => {
    const { form, options, trigger } = await openDialog('.hk-decl-edit');
    await waitFor(() => options().length === 2, 3000);
    emitChange(form, { for_seconds: 60 });
    expect(trigger()).toMatchObject({ state: 'Ready' });
    emitChange(form, IS_NOT);
    expect(trigger()).toMatchObject({ not_state: 'ready' });
  });

  it('keep the stored "on" of a companion when it becomes "is not"', async () => {
    const stored = { ...STORED, trigger: { mode: 'state', state: 'on' } };
    const { form, trigger } = await openDialog('.hk-decl-edit', stored);
    emitChange(form, IS_NOT);
    expect(trigger()).toMatchObject({ not_state: 'on' });
  });
});
