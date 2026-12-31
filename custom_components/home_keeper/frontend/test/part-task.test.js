import { afterEach, beforeAll, describe, expect, it } from 'vitest';
import { buildTaskPayload, formRecurrenceSummary, taskSchemaSections } from '../src/forms.ts';
import { partOwnedFields } from '../src/utils.ts';
import { definePanelStubs, waitFor } from './panel-harness.js';

/**
 * The page and the form of a task that Home Keeper makes from an appliance part (#561).
 * The part sets the name and the schedule. A person sets who does it, the labels and the
 * notes, and an admin gets a button that opens the part.
 */
const LINK = { asset_id: 'a1', part_id: 'p2' };
const REPLACE = {
  id: 't1',
  name: 'Replace Anode rod (Heater)',
  recurrence_type: 'floating',
  interval: 12,
  unit: 'months',
  device_id: 'd1',
  area_id: 'garage',
  tag_id: 'tag',
  require_tag_scan: false,
  assignee: null,
  rotation: null,
  labels: ['plumbing'],
  notes: 'Shut off the water.',
  completion_detail: 'none',
  completions: [],
  enabled: true,
  next_due: '2030-01-01T00:00:00+00:00',
  source: { part: LINK },
};
const USE = {
  ...REPLACE,
  name: 'Wear jacket',
  recurrence_type: 'use',
  next_due: null,
  source: { part: { ...LINK, role: 'use' } },
};
const COUNTED = { ...REPLACE, recurrence_type: 'triggered', next_due: null };
const MANUAL = { ...REPLACE, source: { part: { ...LINK, manual: true } } };
const KINDS = [
  ['replacement', REPLACE],
  ['counted replacement', COUNTED],
  ['use', USE],
];
const HEATER = {
  id: 'a1',
  kind: 'virtual',
  name: 'Heater',
  device_id: 'd1',
  parts: [
    { id: 'p1', name: 'Valve', type: 'wear' },
    { id: 'p2', name: 'Anode rod', type: 'wear', replace_interval: 12, replace_unit: 'months' },
  ],
};

const sections = (task, ...rest) =>
  taskSchemaSections(task, ...rest).map((s) => [s.key, s.fields.map((f) => f.name)]);

describe('the form of a part task', () => {
  it.each(KINDS)('offers only what the part does not set: %s', (_name, task) => {
    const option = [{ value: 'x', label: 'X' }];
    expect(sections(task, option, option, option)).toEqual([
      ['assignment', ['assigned_to', 'rotation_mode']],
      ['basics', ['labels', 'notes']],
    ]);
    const turns = { ...task, rotation: { mode: 'fewest', members: ['person.ana'], since: 'x' } };
    expect(sections(turns)[0][1]).toEqual(['assigned_to', 'rotation_mode', 'rotation_members']);
  });

  it.each(KINDS)('sends only those fields: %s', (_name, task) => {
    expect(buildTaskPayload(task)).toEqual({ labels: ['plumbing'], notes: 'Shut off the water.' });
    const edited = {
      ...task,
      name: 'Mine',
      interval: 3,
      snooze_hours: 5,
      assigned_to: 'person.ana',
      rotation_mode: 'round_robin',
      rotation_members: ['person.ana', 'person.ben'],
      labels: [],
      notes: '',
    };
    const payload = buildTaskPayload(edited);
    expect(payload).toEqual({
      labels: [],
      notes: '',
      assignee: 'person.ana',
      rotation: { mode: 'round_robin', members: ['person.ana', 'person.ben'] },
    });
    expect(Object.keys(payload).filter((k) => partOwnedFields(task).includes(k))).toEqual([]);
  });

  it('takes several labels, and notes of several lines', () => {
    const [labels, notes] = taskSchemaSections(REPLACE)[1].fields;
    expect(labels.selector).toEqual({ label: { multiple: true } });
    expect(notes.selector).toEqual({ text: { multiline: true } });
  });

  it('leaves out a field that an owner locks too', () => {
    const task = { ...REPLACE, managed_by: { locked_fields: ['notes', 'rotation'] } };
    expect(sections(task)).toEqual([
      ['assignment', ['assigned_to']],
      ['basics', ['labels']],
    ]);
    expect(buildTaskPayload(task)).toEqual({ labels: ['plumbing'] });
  });

  it('shows no rule, because the form does not set it', () => {
    expect(formRecurrenceSummary(REPLACE)).toBe('');
    expect(formRecurrenceSummary(MANUAL)).not.toBe('');
  });

  it('keeps the whole form for a manual consumable link', () => {
    expect(sections(MANUAL).map(([key]) => key)).toContain('cadence');
    expect(buildTaskPayload(MANUAL)).toMatchObject({ name: MANUAL.name, interval: 12 });
  });
});

describe('the page of a part task', () => {
  beforeAll(() => definePanelStubs());
  afterEach(() => {
    document.body.innerHTML = '';
  });

  async function open(task, { admin = true, assets = [HEATER] } = {}) {
    const sent = [];
    const panel = document.createElement('home-keeper-panel');
    panel.route = { prefix: '/home-keeper', path: `/tasks/${task.id}` };
    panel.addEventListener('location-changed', () => {
      const path = location.pathname.slice('/home-keeper'.length);
      panel.route = { prefix: '/home-keeper', path };
    });
    document.body.appendChild(panel);
    panel.hass = {
      language: 'en',
      user: { is_admin: admin },
      states: {},
      devices: {},
      callWS: async (msg) => {
        if (msg.type === 'home_keeper/update_task') {
          sent.push(msg);
          return { task: { ...task, ...msg } };
        }
        return (
          {
            'home_keeper/get_tasks': { tasks: [task] },
            'home_keeper/get_assets': { assets },
            'home_keeper/get_options': { options: {} },
            'frontend/get_user_data': { value: true },
          }[msg.type] ?? {}
        );
      },
    };
    await waitFor(() => panel.shadowRoot?.querySelector('.hk-detail-actions .d-label'));
    const q = (sel) => panel.shadowRoot.querySelector(sel);
    return { panel, q, sent };
  }

  it.each(KINDS)('has Edit and Edit part, and no Delete: %s', async (_name, task) => {
    const { panel, q } = await open(task);
    const actions = q('.hk-detail-actions');
    const order = [...actions.querySelectorAll('.d-edit, .d-edit-part, .d-dup-blocked, .d-label')];
    expect(order.map((el) => el.className.match(/d-[a-z-]+/)[0])).toEqual([
      'd-edit',
      'd-edit-part',
      'd-dup-blocked',
      'd-label',
    ]);
    expect(q('.d-edit-part').textContent).toBe('Edit part');
    expect(q('.d-del')).toBeNull();
    expect(q('.d-dup')).toBeNull();
    expect(actions.querySelector('.hk-managed-info')).toBeNull();
    expect(panel._canDuplicate(task)).toBe(false);
  });

  it('has no Edit part for a user who is not an admin, and saves the form', async () => {
    const { q, sent } = await open(REPLACE, { admin: false });
    expect(q('.d-edit-part')).toBeNull();
    q('.d-edit').click();
    const form = await waitFor(() => q('#hk-task-form-assignment'));
    form.dispatchEvent(
      new CustomEvent('value-changed', { detail: { value: { assigned_to: 'person.ana' } } }),
    );
    q('#f-save').click();
    await waitFor(() => sent.length);
    expect(sent[0]).toEqual({
      type: 'home_keeper/update_task',
      task_id: 't1',
      updates: { assignee: 'person.ana', labels: ['plumbing'], notes: 'Shut off the water.' },
    });
  });

  it('has no Edit part when the part is gone', async () => {
    const bare = { ...HEATER, parts: [HEATER.parts[0]] };
    expect((await open(REPLACE, { assets: [bare] })).q('.d-edit-part')).toBeNull();
    document.body.innerHTML = '';
    expect((await open(REPLACE, { assets: [] })).q('.d-edit-part')).toBeNull();
  });

  it('shows no Delete, no photos and no rule in the form', async () => {
    const { q } = await open(REPLACE);
    q('.d-edit').click();
    await waitFor(() => q('#hk-task-form-basics'));
    expect(q('.hk-drawer-foot')).toBeNull();
    expect(q('.hk-form-photos')).toBeNull();
    expect(q('.hk-form-summary').style.display).toBe('none');
  });

  it('opens the part editor on the part, over the page of the appliance', async () => {
    const { panel, q } = await open(REPLACE);
    q('.d-edit-part').click();
    await waitFor(() => panel._assetEdit.open);
    expect(panel._assetEdit.asset.id).toBe('a1');
    expect(panel._assetEdit.openPart).toBe(1);
    expect(panel._view).toBe('appliances');
    expect(panel._detail).toMatchObject({ kind: 'asset', id: 'a1', tab: 'parts' });
  });

  it('keeps the caption and no Edit on a synced problem sensor', async () => {
    const task = { ...COUNTED, source: { problem_sensor: { entity_id: 'binary_sensor.a' } } };
    const { q } = await open(task);
    expect(q('.d-edit')).toBeNull();
    expect(q('.d-edit-part')).toBeNull();
    expect(q('.hk-detail-actions .hk-managed-info').textContent).toContain('Kept in step');
  });

  it('keeps Edit and Delete on a manual consumable link', async () => {
    const { q } = await open(MANUAL);
    expect(q('.d-edit')).toBeTruthy();
    expect(q('.d-del')).toBeTruthy();
    expect(q('.d-edit-part')).toBeNull();
  });
});
