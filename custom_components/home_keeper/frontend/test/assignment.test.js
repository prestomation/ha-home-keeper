import { afterEach, beforeAll, describe, expect, it } from 'vitest';
import * as api from '../src/api.ts';
import { HomeKeeperCard } from '../src/card.ts';
import {
  buildTaskPayload,
  duplicateTaskSeed,
  taskFormData,
  taskFormSchemaKey,
  taskSchema,
} from '../src/forms.ts';
import { assigneeName, personOfUser, rotationText } from '../src/utils.ts';
import { definePanelStubs, waitFor } from './panel-harness.js';

/**
 * The person of a task and the rotation (#561): the form, the names on each surface,
 * and "Who did it" in the completion dialog.
 */

const STATES = {
  'person.ana': {
    entity_id: 'person.ana',
    attributes: { friendly_name: 'Ana', user_id: 'u-ana' },
  },
  'person.ben': { entity_id: 'person.ben', attributes: { friendly_name: 'Ben' } },
  'sensor.x': { entity_id: 'sensor.x', attributes: { user_id: 'u-sensor' } },
};
const ROTATION = {
  mode: 'fewest',
  members: ['person.ana', 'person.ben'],
  since: '2026-06-01T00:00:00+00:00',
};
const TASK = {
  id: 't1',
  name: 'Bins',
  recurrence_type: 'floating',
  interval: 1,
  unit: 'weeks',
  assignee: 'person.ana',
  rotation: ROTATION,
  completions: [],
  next_due: '2030-01-01T00:00:00+00:00',
};

const field = (task, name) => taskSchema(task).find((f) => f.name === name);

describe('the form fields', () => {
  it('offers persons only, and a list that keeps its order', () => {
    expect(field(TASK, 'assigned_to').selector.entity.filter).toEqual({ domain: 'person' });
    expect(field(TASK, 'rotation_members').selector).toEqual({
      entity: { filter: { domain: 'person' }, multiple: true, reorder: true },
    });
    expect(field(TASK, 'rotation_mode').selector.select.options).toEqual([
      { value: 'none', label: 'No rotation' },
      { value: 'round_robin', label: 'Take turns' },
      { value: 'fewest', label: 'Fewest completions' },
    ]);
  });

  it('shows the list of persons only with a rotation', () => {
    expect(field({ recurrence_type: 'floating' }, 'rotation_members')).toBeUndefined();
    const picked = { ...TASK, rotation_mode: 'none' };
    expect(field(picked, 'rotation_members')).toBeUndefined();
    expect(taskFormSchemaKey(picked)).not.toBe(taskFormSchemaKey(TASK));
    // A change between the 2 modes shows the same fields, so the form is not redrawn.
    expect(taskFormSchemaKey({ ...TASK, rotation_mode: 'round_robin' })).toBe(
      taskFormSchemaKey(TASK),
    );
  });

  it('offers no rotation for a one-off', () => {
    const names = taskSchema({ ...TASK, recurrence_type: 'one-off' }).map((f) => f.name);
    expect(names).toContain('assigned_to');
    expect(names).not.toContain('rotation_mode');
    expect(names).not.toContain('rotation_members');
  });

  it('starts from the stored values', () => {
    expect(taskFormData(TASK)).toMatchObject({
      assigned_to: 'person.ana',
      rotation_mode: 'fewest',
      rotation_members: ['person.ana', 'person.ben'],
    });
    const empty = taskFormData({ recurrence_type: 'floating' });
    expect(empty.assigned_to).toBeUndefined();
    expect(empty.rotation_mode).toBe('none');
    expect(empty.rotation_members).toEqual([]);
  });
});

describe('the payload', () => {
  const send = (edit) => {
    const { assignee, rotation } = buildTaskPayload({ ...TASK, ...edit });
    return { assignee, rotation };
  };
  const NOTHING = { assignee: undefined, rotation: undefined };

  it('sends nothing for an edit of another field', () => {
    expect(send({ name: 'Trash' })).toEqual(NOTHING);
    // The form writes its own seeds back onto the edit state.
    expect(send(taskFormData(TASK))).toEqual(NOTHING);
    const payload = buildTaskPayload({ name: 'x', recurrence_type: 'floating' });
    expect(payload).not.toHaveProperty('assignee');
    expect(payload).not.toHaveProperty('rotation');
  });

  it('sends a picked person, and null for a cleared one', () => {
    expect(send({ assigned_to: 'person.ben' }).assignee).toBe('person.ben');
    expect(send({ assigned_to: undefined }).assignee).toBeNull();
    expect(send({ assigned_to: '' }).assignee).toBeNull();
  });

  it('sends the whole rotation when a part of it changes', () => {
    const members = ['person.ana', 'person.ben'];
    expect(send({ rotation_mode: 'round_robin' }).rotation).toEqual({
      mode: 'round_robin',
      members,
    });
    expect(send({ rotation_members: ['person.ben', 'person.ana'] }).rotation).toEqual({
      mode: 'fewest',
      members: ['person.ben', 'person.ana'],
    });
  });

  it('ends the rotation with no mode or no persons', () => {
    expect(send({ rotation_mode: 'none' }).rotation).toBeNull();
    // The x of the select sends no value.
    expect(send({ rotation_mode: undefined }).rotation).toBeNull();
    expect(send({ rotation_members: undefined }).rotation).toBeNull();
    expect(send({ rotation_members: [] }).rotation).toBeNull();
    expect(send({ rotation_members: [''] }).rotation).toBeNull();
    // A mode with no persons on a task with no rotation is no change.
    expect(send({ rotation: null, rotation_mode: 'fewest' }).rotation).toBeUndefined();
  });

  it('copies the person and the turns to a duplicate, without the start time', () => {
    const payload = buildTaskPayload(duplicateTaskSeed(TASK));
    expect(payload.assignee).toBe('person.ana');
    expect(payload.rotation).toEqual({ mode: 'fewest', members: ROTATION.members });
  });
});

describe('the names', () => {
  const hass = { states: STATES };

  it('names the person of the task', () => {
    expect(assigneeName(hass, TASK)).toBe('Ana');
    expect(assigneeName(hass, { assignee: 'person.gone' })).toBe('person.gone');
    expect(assigneeName(hass, {})).toBe('');
  });

  it('names the rotation', () => {
    expect(rotationText(hass, TASK)).toBe('Fewest completions: Ana, Ben');
    expect(rotationText(hass, {})).toBe('');
  });

  it('finds the person of the signed-in user', () => {
    expect(personOfUser({ ...hass, user: { id: 'u-ana' } })).toBe('person.ana');
    expect(personOfUser({ ...hass, user: { id: 'u-sensor' } })).toBeUndefined();
    expect(personOfUser({ ...hass, user: {} })).toBeUndefined();
    expect(personOfUser({ user: { id: 'u-ana' } })).toBeUndefined();
    expect(personOfUser(undefined)).toBeUndefined();
  });
});

describe('who did it', () => {
  it('sends an empty person on, so the backend fills in nobody', async () => {
    const calls = [];
    const hass = { callWS: async (msg) => (calls.push(msg), { task: {} }) };
    await api.completeTask(hass, 't1', { who: '' });
    await api.completeTask(hass, 't1', {});
    expect(calls[0].who).toBe('');
    expect(calls[1]).not.toHaveProperty('who');
  });
});

describe('the panel and the card', () => {
  beforeAll(() => {
    definePanelStubs();
    if (!customElements.get('home-keeper-card')) {
      customElements.define('home-keeper-card', HomeKeeperCard);
    }
  });
  afterEach(() => {
    document.body.innerHTML = '';
    history.replaceState(null, '', '/');
  });

  const makeHass = (task) => ({
    language: 'en',
    states: STATES,
    devices: {},
    user: { id: 'u-ana', is_admin: true },
    callWS: async (msg) =>
      ({
        'home_keeper/get_tasks': { tasks: [task] },
        'home_keeper/get_assets': { assets: [] },
        'home_keeper/get_options': { options: {} },
        'frontend/get_user_data': { value: true },
      })[msg.type] ?? {},
  });

  async function panelAt(path, task = TASK) {
    const panel = document.createElement('home-keeper-panel');
    panel.route = { prefix: '/home-keeper', path };
    document.body.appendChild(panel);
    panel.hass = makeHass(task);
    return panel;
  }

  it('puts the name first on the line of the list row', async () => {
    const panel = await panelAt('/tasks');
    const meta = await waitFor(() => panel.shadowRoot?.querySelector('.hk-row-task .hk-meta'));
    expect(meta.textContent.startsWith('Ana · ')).toBe(true);
  });

  it('shows the person and the turns on the task page', async () => {
    const panel = await panelAt('/tasks/t1');
    const chip = await waitFor(() => panel.shadowRoot?.querySelector('.hk-assignee'));
    expect(chip.getAttribute('label')).toBe('Ana');
    expect(chip.getAttribute('title')).toBe('Assigned to Ana');
    expect(panel.shadowRoot.querySelector('.hk-detail-inner .hk-detail-row')).toBeTruthy();
    const text = panel.shadowRoot.querySelector('.hk-subtab-body').textContent;
    expect(text).toContain('Fewest completions: Ana, Ben');
  });

  it('adds the list of persons in place, so the form is not drawn again', async () => {
    const panel = await panelAt('/tasks/t1', { ...TASK, rotation: null });
    const edit = await waitFor(() => panel.shadowRoot?.querySelector('.d-edit'));
    edit.click();
    const form = () => panel.shadowRoot.querySelector('#hk-task-form-assignment');
    const before = await waitFor(form);
    before.dispatchEvent(
      new CustomEvent('value-changed', {
        detail: { value: { assigned_to: 'person.ana', rotation_mode: 'round_robin' } },
      }),
    );
    expect(form()).toBe(before);
    expect(before.schema.map((f) => f.name)).toContain('rotation_members');
  });

  it('opens the completion dialog with the person of the user', async () => {
    const task = { ...TASK, completion_detail: 'optional' };
    const panel = await panelAt('/tasks/t1', task);
    const done = await waitFor(() => panel.shadowRoot?.querySelector('.d-done'));
    done.click();
    expect(panel._completion.data.who).toBe('person.ana');
  });

  it('shows the person as a chip on the card, and no chip for nobody', async () => {
    for (const [task, labels] of [
      [TASK, ['Ana']],
      [{ ...TASK, assignee: null, rotation: null }, []],
    ]) {
      const card = document.createElement('home-keeper-card');
      card.setConfig({ type: 'custom:home-keeper-card' });
      document.body.appendChild(card);
      card.hass = makeHass(task);
      await waitFor(() => card.shadowRoot?.querySelector('.hk-row'));
      const chips = [...card.shadowRoot.querySelectorAll('.hk-assignee')];
      expect(chips.map((c) => c.getAttribute('label'))).toEqual(labels);
    }
  });
});
