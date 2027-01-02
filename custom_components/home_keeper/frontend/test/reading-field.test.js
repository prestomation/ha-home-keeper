import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';
import { HomeKeeperCard } from '../src/card.ts';
import { renderSkipDialog, submitSkip } from '../src/defer-dialogs.ts';
import {
  buildTaskPayload,
  duplicateTaskSeed,
  offersReadingUnit,
  taskFormData,
  taskSchema,
} from '../src/forms.ts';
import { t } from '../src/i18n.ts';
import { openCompletionDialog, openCompletionEdit } from '../src/panel-dialogs.ts';
import { appendReadingField, typedReading } from '../src/reading-field.ts';
import { definePanelStubs, emitChange, makeHass, mountPanel, waitFor } from './panel-harness.js';

/**
 * A meter reading on any completion and skip (#598): the box, the link that opens it,
 * the unit in the task form, and the unit in the history of a deleted task.
 */

beforeAll(definePanelStubs);

afterEach(() => {
  document.body.innerHTML = '';
});

const TS = '2026-09-01T10:00:00+00:00';
const PLAIN = {
  id: 'A',
  name: 'Oil change',
  recurrence_type: 'floating',
  interval: 3,
  unit: 'months',
  enabled: true,
  completions: [{ ts: TS }],
};
const METER = {
  ...PLAIN,
  recurrence_type: 'sensor',
  sensor: { entity_id: 'sensor.odo', mode: 'usage', unit: 'h', target: 100, baseline: 0 },
};

const makeForm = (schema, data, onChange) => {
  const form = document.createElement('ha-form');
  Object.assign(form, { schema, data, computeHelper: () => 'usual' });
  form.addEventListener('value-changed', (e) => onChange(e.detail.value));
  return form;
};

describe('typedReading', () => {
  it('keeps 0 and negative numbers, and gives nothing for an empty box', () => {
    expect(typedReading(0)).toBe(0);
    expect(typedReading('-4.5')).toBe(-4.5);
    for (const none of [undefined, null, '', 'abc']) expect(typedReading(none)).toBeUndefined();
  });
});

describe('appendReadingField', () => {
  const render = (over = {}) => {
    const body = document.createElement('div');
    document.body.appendChild(body);
    const spec = { name: 'reading', task: PLAIN, makeForm, onOpen: vi.fn(), onChange: vi.fn() };
    Object.assign(spec, over);
    appendReadingField(body, spec);
    return { body, spec, form: () => body.querySelector('ha-form.hk-reading-form') };
  };

  it('shows the box at once with the unit of the task', () => {
    const { form, body } = render({ task: { ...PLAIN, reading_unit: 'km' }, value: 7 });
    expect(form().schema).toEqual([
      {
        name: 'reading',
        selector: { number: { mode: 'box', step: 'any', unit_of_measurement: 'km' } },
      },
    ]);
    expect(form().data).toEqual({ reading: 7 });
    expect(form().computeHelper()).toBe(t('help.readingTyped'));
    expect(body.querySelector('.hk-add-reading')).toBeNull();
  });

  it('shows no unit when the task has none', () => {
    const { form } = render({ open: true });
    expect(form().schema[0].selector).toEqual({ number: { mode: 'box', step: 'any' } });
  });

  it('keeps the usual helper on a task that reads its meter', () => {
    expect(render({ task: METER }).form().computeHelper()).toBe('usual');
  });

  it('shows no unit for a reading of a different meter', () => {
    const { form } = render({ task: METER, otherMeter: true, value: 71000 });
    expect(form().schema[0].selector).toEqual({ number: { mode: 'box', step: 'any' } });
    expect(form().computeHelper()).toBe(t('help.readingTyped'));
  });

  it('opens the box in the place of the link and moves the focus to it', async () => {
    const { body, spec, form } = render();
    const link = body.querySelector('ha-button.hk-add-reading');
    expect(link.textContent).toBe(t('field.reading'));
    expect(link.getAttribute('appearance')).toBe('plain');
    expect(link.style.alignSelf).toBe('flex-start');
    expect(form()).toBeNull();
    link.click();
    expect(spec.onOpen).toHaveBeenCalledOnce();
    expect([...body.children]).toEqual([form()]);
    // Home Assistant draws the box later, below more than 1 shadow root.
    const selector = document.createElement('div');
    form().attachShadow({ mode: 'open' }).append(document.createElement('p'), selector);
    await new Promise((r) => setTimeout(r, 60));
    const input = document.createElement('input');
    selector.attachShadow({ mode: 'open' }).append(input);
    await waitFor(() => selector.shadowRoot.activeElement === input);
    expect(selector.shadowRoot.activeElement).toBe(input);
  });

  it('looks for the box on 60 frames, and stops when the dialog closes', () => {
    const frames = [];
    let count = 0;
    vi.stubGlobal('requestAnimationFrame', (fn) => frames.push(fn));
    const run = () => {
      count = 0;
      while (frames.length) {
        count += 1;
        frames.shift()();
      }
      return count;
    };
    try {
      render().body.querySelector('.hk-add-reading').click();
      expect(run()).toBe(60);
      const { body } = render();
      body.querySelector('.hk-add-reading').click();
      body.remove();
      expect(run()).toBe(1);
      const last = render();
      last.body.querySelector('.hk-add-reading').click();
      last.form().append(document.createElement('input'));
      expect(run()).toBe(1);
      expect(document.activeElement.tagName).toBe('INPUT');
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it('reports the typed number', () => {
    const { spec, form } = render({ open: true });
    emitChange(form(), { reading: '84210' });
    emitChange(form(), { reading: '' });
    expect(spec.onChange.mock.calls).toEqual([[84210], [undefined]]);
  });
});

describe('the Done dialog and the history editor', () => {
  async function open(task, entry) {
    const hass = makeHass({ tasks: [task] });
    hass.states['sensor.odo'] = { state: '62', attributes: {} };
    const sent = [];
    const base = hass.callWS;
    hass.callWS = (msg) => {
      if (/complet/.test(msg.type)) sent.push(msg);
      return base(msg);
    };
    const { panel } = await mountPanel('/tasks', hass);
    if (entry) openCompletionEdit(panel, task, entry);
    else openCompletionDialog(panel, task);
    const find = (sel) => panel.shadowRoot.querySelector(`#hk-dialog-host ${sel}`);
    await waitFor(() => find('[slot="primaryAction"]'));
    return { find, sent, save: () => find('[slot="primaryAction"]').click() };
  }

  it('sends a reading that the user typed after the link, with the note', async () => {
    const d = await open(PLAIN);
    d.find('.hk-add-reading').click();
    emitChange(d.find('ha-form.hk-reading-form'), { reading: 84210 });
    emitChange(d.find('ha-form:not(.hk-reading-form)'), { note: 'oil' });
    d.save();
    await waitFor(() => d.sent.length);
    expect(d.sent[0]).toMatchObject({ task_id: 'A', note: 'oil', reading: 84210 });
  });

  it('sends no reading when the user did not type one', async () => {
    const d = await open(PLAIN);
    d.save();
    await waitFor(() => d.sent.length);
    expect(d.sent[0]).not.toHaveProperty('reading');
  });

  it('fills in the live value only for a new completion of a meter task', async () => {
    const fresh = await open(METER);
    expect(fresh.find('ha-form.hk-reading-form').data).toEqual({ reading: 62 });
    document.body.innerHTML = '';
    const edit = await open(METER, METER.completions[0]);
    expect(edit.find('ha-form.hk-reading-form').data).toEqual({ reading: undefined });
  });

  it('sends the stored reading back when the user changes only the note', async () => {
    const entry = { ts: TS, reading: 0, note: 'old' };
    const d = await open({ ...PLAIN, completions: [entry] }, entry);
    expect(d.find('ha-form.hk-reading-form').data).toEqual({ reading: 0 });
    emitChange(d.find('ha-form:not(.hk-reading-form)'), { note: 'new' });
    d.save();
    await waitFor(() => d.sent.length);
    expect(d.sent[0]).toMatchObject({ ts: TS, note: 'new', reading: 0 });
  });

  it('has no unit in the editor of a reading of a different meter', async () => {
    const other = { ts: TS, reading: 71000, old_meter: '' };
    const now = { ts: '2026-09-02T10:00:00+00:00', reading: 5 };
    const task = { ...METER, completions: [other, now] };
    const unitOf = async (entry) => {
      document.body.innerHTML = '';
      const d = await open(task, entry);
      return d.find('ha-form.hk-reading-form').schema[0].selector.number.unit_of_measurement;
    };
    expect(await unitOf(other)).toBeUndefined();
    expect(await unitOf(now)).toBe('h');
    expect(await unitOf(undefined)).toBe('h');
  });
});

describe('the skip dialog', () => {
  const open = (state) => {
    const hass = { callWS: vi.fn().mockResolvedValue({}) };
    const host = { hass: () => hass, lang: () => 'en', makeForm, rerender() {}, refresh() {} };
    const mount = document.createElement('div');
    document.body.appendChild(mount);
    renderSkipDialog(host, state, mount, () => {});
    return { hass, host, mount };
  };

  it('has no link for a new skip, and the box only for a task with readings', () => {
    const plain = open({ task: PLAIN, data: {} }).mount;
    expect(plain.querySelector('.hk-add-reading, .hk-reading-form')).toBeNull();
    const unit = open({ task: { ...PLAIN, reading_unit: 'km' }, data: {} }).mount;
    expect(unit.querySelector('.hk-reading-form')).not.toBeNull();
  });

  it('has no unit in the editor of a reading of a different meter', () => {
    const skips = [
      { ts: TS, reading: 71000, old_meter: 'sensor.km' },
      { ts: 'b', reading: 5 },
    ];
    const unitOf = (ts) =>
      open({ task: { ...METER, skips }, ts, data: {} }).mount.querySelector('.hk-reading-form')
        .schema[0].selector.number.unit_of_measurement;
    expect(unitOf(TS)).toBeUndefined();
    expect(unitOf('b')).toBe('h');
  });

  it('takes a reading through the link of the editor and keeps the note', async () => {
    const state = { task: PLAIN, ts: TS, data: {} };
    const { hass, host, mount } = open(state);
    mount.querySelector('.hk-add-reading').click();
    expect(state.readingOpen).toBe(true);
    emitChange(mount.querySelector('ha-form.hk-reading-form'), { skipReading: 12 });
    emitChange(mount.querySelector('ha-form:not(.hk-reading-form)'), { skipNote: 'away' });
    expect(state.data).toEqual({ note: 'away', who: undefined, reading: 12 });
    await submitSkip(host, state, () => {});
    expect(hass.callWS).toHaveBeenCalledWith(
      expect.objectContaining({ task_id: 'A', ts: TS, metadata: expect.objectContaining({ note: 'away', reading: 12 }) }),
    );
  });
});

describe('the Reading unit field of the task form', () => {
  const sensorTask = (mode) => ({ recurrence_type: 'sensor', sensor: { mode } });

  it('is there when the task has a unit or a reading', () => {
    expect(offersReadingUnit({ reading_unit: 'km' })).toBe(true);
    expect(offersReadingUnit({ completions: [{ ts: TS, reading: 1 }] })).toBe(true);
    // The user cleared the box to type a new unit.
    expect(offersReadingUnit({ completion_detail: 'none', reading_unit: '' })).toBe(true);
  });

  it('is not there for each other task', () => {
    expect(offersReadingUnit({})).toBe(false);
    expect(offersReadingUnit({ completion_detail: 'required' })).toBe(false);
    expect(offersReadingUnit({ completion_detail: 'none', reading_unit: null })).toBe(false);
  });

  it('is not there when the sensor has the unit', () => {
    const asks = { completion_detail: 'optional', reading_unit: 'km' };
    expect(offersReadingUnit({ ...asks, ...sensorTask('usage') })).toBe(false);
    expect(offersReadingUnit({ ...asks, ...sensorTask('threshold') })).toBe(false);
    expect(offersReadingUnit({ ...asks, recurrence_type: 'sensor' })).toBe(false);
    expect(offersReadingUnit({ ...asks, ...sensorTask('state') })).toBe(true);
    // The mode that the user just picked wins over the stored one.
    expect(offersReadingUnit({ ...asks, ...sensorTask('usage'), sensor_mode: 'state' })).toBe(true);
  });

  it('is not there when the owner of the task locked it', () => {
    const managed_by = { locked_fields: ['reading_unit'] };
    expect(offersReadingUnit({ reading_unit: 'km', managed_by })).toBe(false);
    expect(
      offersReadingUnit({ reading_unit: 'km', managed_by: { locked_fields: [] } }),
    ).toBe(true);
  });

  it('is a text field in the form', () => {
    const field = (task) => taskSchema(task).find((f) => f.name === 'reading_unit');
    const task = { recurrence_type: 'floating', reading_unit: 'km' };
    expect(field(task)).toEqual({ name: 'reading_unit', selector: { text: {} } });
    expect(field({ recurrence_type: 'floating' })).toBeUndefined();
  });

  it('leaves the create form of the card in place while the user types', async () => {
    if (!customElements.get('home-keeper-card')) {
      customElements.define('home-keeper-card', HomeKeeperCard);
    }
    const card = document.createElement('home-keeper-card');
    card.setConfig({ type: 'custom:home-keeper-card', show_add: true });
    document.body.appendChild(card);
    card.hass = makeHass({ tasks: [PLAIN] });
    const add = await waitFor(() => card.shadowRoot.querySelector('#hk-add'));
    add.click();
    const form = await waitFor(() => card.shadowRoot.querySelector('.hk-form ha-form'));
    // `ha-form` sends the whole data object on each change.
    emitChange(form, { name: 'C' });
    emitChange(form, { name: 'Ch' });
    expect(form.isConnected).toBe(true);
    expect(form.schema.map((f) => f.name)).not.toContain('reading_unit');
  });

  it('round-trips the unit through the form, the payload and a copy', () => {
    expect(taskFormData({})).not.toHaveProperty('reading_unit');
    expect(taskFormData({ completions: [{ ts: TS, reading: 1 }] }).reading_unit).toBe('');
    expect(taskFormData({ reading_unit: 'km' }).reading_unit).toBe('km');
    const payload = (reading_unit, recurrence_type = 'floating') =>
      buildTaskPayload({ name: 'X', recurrence_type, reading_unit }).reading_unit;
    expect(payload(' km ')).toBe('km');
    expect(payload('  ')).toBeNull();
    expect(payload(undefined)).toBeNull();
    // The form of a triggered task has no such field, and a save keeps the unit.
    expect(payload('km', 'triggered')).toBe('km');
    expect(duplicateTaskSeed({ ...PLAIN, reading_unit: 'km' }).reading_unit).toBe('km');
    expect(duplicateTaskSeed(PLAIN).reading_unit).toBeNull();
  });
});

describe('the history of a deleted task', () => {
  it('shows the unit that was stored with it', async () => {
    const { completionGroupsFor } = await import('../src/panel-history.ts');
    const entry = { task_id: 'gone', task_name: 'Oil', completions: [{ ts: TS, reading: 5 }] };
    const groups = (extra) =>
      completionGroupsFor(
        { _tasks: [], _assets: [{ id: 'a1', task_history: [{ ...entry, ...extra }] }] },
        'asset',
        'a1',
      );
    expect(groups({ reading_unit: 'km' })[0].unit).toBe('km');
    // An entry from before this version has no unit.
    expect(groups({})[0].unit).toBeUndefined();
  });

  it('shows the unit beside each reading on the page of the appliance', async () => {
    const { historyBody } = await import('../src/panel-history.ts');
    const group = { name: 'Oil', archived: true, completions: [{ ts: TS, reading: 1.25 }] };
    const text = (unit) => {
      const root = document.createElement('div');
      root.innerHTML = historyBody({ _tasks: [], _assets: [], _lang: () => 'en' }, [
        { ...group, unit },
      ]);
      return root.querySelector('.hk-hist-chips').textContent.trim();
    };
    expect(text('mm')).toBe('at 1.25 mm');
    expect(text('<b>')).toBe('at 1.25 <b>');
    expect(text(undefined)).toBe('at 1.25');
  });
});
