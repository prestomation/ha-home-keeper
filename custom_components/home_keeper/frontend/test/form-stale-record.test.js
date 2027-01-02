// A record changes while its edit form is open: a completion, a service or a second user.
// A save must send only the change of the user of the form, and keep the rest.
import { afterEach, beforeAll, beforeEach, describe, expect, it } from 'vitest';
import { openSkip } from '../src/panel-defer.ts';
import { openCompletionEdit } from '../src/panel-dialogs.ts';
import { definePanelStubs, emitChange, makeHass, mountPanel, waitFor } from './panel-harness.js';

beforeAll(() => definePanelStubs());
beforeEach(() => localStorage.clear());
afterEach(() => {
  document.body.innerHTML = '';
});

const TASK = {
  id: 't1',
  name: 'Oil change',
  notes: 'old note',
  recurrence_type: 'sensor',
  sensor: { mode: 'usage', entity_id: 'sensor.km', target: 300, baseline: 10 },
  device_id: 'dev1',
  labels: ['garage'],
  completions: [],
  enabled: true,
  next_due: null,
  source: { parts: [{ asset_id: 'a1', part_id: 'oil' }] },
};
const part = (id, stock, over = {}) => ({ id, name: id, type: 'consumable', stock, ...over });
const ASSET = {
  id: 'a1',
  kind: 'virtual',
  name: 'Car',
  notes: 'old note',
  device_id: 'dev1',
  parts: [part('oil', 5), part('filter', 3)],
  metadata: [{ id: 'm1', type: 'text', label: 'VIN', value: '1' }],
  documents: [],
  related_device_ids: [],
};

/** A hass over a store that keeps each field that an update leaves out. */
function storeHass() {
  // `linkError` fails the next write of the part links.
  const store = { task: structuredClone(TASK), asset: structuredClone(ASSET), linkError: false, lost: '' };
  const sent = [];
  const base = makeHass();
  const hass = {
    ...base,
    user: { is_admin: true },
    callWS(msg) {
      const { task, asset } = store;
      if (msg.type === 'home_keeper/get_tasks') return Promise.resolve({ tasks: [structuredClone(task)] });
      if (msg.type === 'home_keeper/get_assets') {
        return Promise.resolve({ assets: [structuredClone(asset)] });
      }
      if (/update_(task|asset|completion|skip)$|set_task_consumable/.test(msg.type)) sent.push(msg);
      // `lost` names a command that the store runs, but whose answer does not come back.
      const answer = (value) => {
        if (store.lost !== msg.type) return Promise.resolve(value);
        store.lost = '';
        return Promise.reject(new Error('Connection lost'));
      };
      if (msg.type === 'home_keeper/update_task') {
        Object.assign(task, structuredClone(msg.updates));
        return answer({ task: structuredClone(task) });
      }
      if (msg.type === 'home_keeper/update_asset') {
        Object.assign(asset, structuredClone(msg.updates));
        asset.parts = asset.parts.map((p, i) => (p.id ? p : { ...p, id: `new${i}` }));
        return answer({ asset: structuredClone(asset) });
      }
      if (msg.type.endsWith('set_task_consumable')) {
        if (store.linkError) {
          store.linkError = false;
          return Promise.reject(new Error('the part is gone'));
        }
        task.source = { parts: structuredClone(msg.parts) };
        return answer({ task });
      }
      return base.callWS(msg);
    },
  };
  return { hass, store, sent };
}

async function openForm(path, openId, formId) {
  const made = storeHass();
  const { panel } = await mountPanel(path, made.hass);
  const list = openId === 't1' ? panel._tasks : panel._assets;
  const record = list.find((x) => x.id === openId);
  if (openId === 't1') panel._openEdit(record);
  else panel._openEditAsset(record);
  const q = (selector) => panel.shadowRoot.querySelector(selector);
  await waitFor(() => q(formId));
  const save = async (button) => {
    const before = made.sent.length;
    q(button).click();
    await waitFor(() => made.sent.length > before);
    await waitFor(() => !q(formId));
  };
  return { ...made, panel, q, save };
}

describe('the task form', () => {
  const open = () => openForm('/tasks', 't1', '#hk-task-form-basics');

  it('sends the name only, and keeps the note and the label that came meanwhile', async () => {
    const { store, sent, q, save } = await open();
    Object.assign(store.task, { notes: 'new note', labels: ['garage', 'car'], snooze_hours: 4 });
    emitChange(q('#hk-task-form-basics'), { name: 'Oil and filter' });
    await save('#f-save');
    expect(sent.map((m) => m.updates)).toEqual([{ name: 'Oil and filter' }]);
    expect(store.task).toMatchObject({
      name: 'Oil and filter',
      notes: 'new note',
      labels: ['garage', 'car'],
      snooze_hours: 4,
    });
  });

  it('adds a label to the labels as they are now', async () => {
    const { store, q, save } = await open();
    store.task.labels = ['car'];
    emitChange(q('#hk-task-form-placement'), { labels: ['garage', 'mine'] });
    await save('#f-save');
    expect(store.task.labels).toEqual(['mine', 'car']);
  });

  it('adds a part to the part links as they are now', async () => {
    const { store, sent, q, save } = await open();
    const link = (part_id, quantity) => ({ asset_id: 'a1', part_id, ...(quantity && { quantity }) });
    store.task.source = { parts: [link('oil', 2)] };
    emitChange(q('#hk-task-form-placement'), { consumable_links: ['a1:oil', 'a1:filter'] });
    await save('#f-save');
    await waitFor(() => sent.length > 1);
    expect(sent[1].parts).toEqual([link('oil', 2), link('filter')]);
  });
});

describe('a second Save after the part links failed', () => {
  it('sends the value that the user put back, and the links again', async () => {
    const { store, sent, panel, q, save } = await openForm('/tasks', 't1', '#hk-task-form-basics');
    store.linkError = true;
    emitChange(q('#hk-task-form-basics'), { name: 'Wrong name' });
    emitChange(q('#hk-task-form-placement'), { consumable_links: ['a1:oil', 'a1:filter'] });
    q('#f-save').click();
    await waitFor(() => panel._edit.error);
    expect(store.task.name).toBe('Wrong name');
    store.task.notes = 'new note';
    emitChange(q('#hk-task-form-basics'), { name: 'Oil change' });
    await save('#f-save');
    expect(store.task).toMatchObject({ name: 'Oil change', notes: 'new note' });
    const links = sent.filter((m) => m.parts).map((m) => m.parts.map((x) => x.part_id));
    expect(links).toEqual([
      ['oil', 'filter'],
      ['oil', 'filter'],
    ]);
  });
});

describe('a second Save with the start of a meter', () => {
  it('sends the start that the user put back', async () => {
    const { store, panel, q, save } = await openForm('/tasks', 't1', '#hk-task-form-basics');
    store.linkError = true;
    const change = (sensor_baseline) => Object.assign(panel._edit.task, { sensor_baseline });
    change(80);
    emitChange(q('#hk-task-form-placement'), { consumable_links: ['a1:oil', 'a1:filter'] });
    q('#f-save').click();
    await waitFor(() => panel._edit.error);
    expect(store.task.sensor.baseline).toBe(80);
    change(10);
    await save('#f-save');
    expect(store.task.sensor.baseline).toBe(10);
  });
});

describe('a second Save after the answer of the first one was lost', () => {
  it('sends the name and the meter start that the user put back (task)', async () => {
    const { store, panel, q, save } = await openForm('/tasks', 't1', '#hk-task-form-basics');
    store.lost = 'home_keeper/update_task';
    panel._edit.task = { ...panel._edit.task, name: 'Wrong', sensor_baseline: 80 };
    q('#f-save').click();
    await waitFor(() => panel._edit.error);
    expect(store.task).toMatchObject({ name: 'Wrong', sensor: { baseline: 80 } });
    panel._edit.task = { ...panel._edit.task, name: 'Oil change', sensor_baseline: 10 };
    await save('#f-save');
    expect(store.task).toMatchObject({ name: 'Oil change', sensor: { baseline: 10 } });
  });

  it('removes the part link that the user removed again', async () => {
    const { store, panel, q, save } = await openForm('/tasks', 't1', '#hk-task-form-basics');
    store.lost = 'home_keeper/set_task_consumable';
    const links = (tokens) => emitChange(q('#hk-task-form-placement'), { consumable_links: tokens });
    links(['a1:oil', 'a1:filter']);
    q('#f-save').click();
    await waitFor(() => panel._edit.error);
    expect(store.task.source.parts).toHaveLength(2);
    links(['a1:oil']);
    await save('#f-save');
    await waitFor(() => store.task.source.parts.length === 1);
    expect(store.task.source.parts).toEqual([{ asset_id: 'a1', part_id: 'oil' }]);
  });

  it('sends the name that the user put back, and adds a new part 1 time (appliance)', async () => {
    const { store, panel, q, save } = await openForm('/appliances', 'a1', '#hk-asset-form');
    store.lost = 'home_keeper/update_asset';
    const { asset } = panel._assetEdit;
    asset.name = 'Van';
    asset.parts = [...asset.parts, { name: 'belt', type: 'consumable' }];
    q('#a-save').click();
    await waitFor(() => panel._assetEdit.error);
    expect(store.asset.name).toBe('Van');
    panel._assetEdit.asset.name = 'Car';
    await save('#a-save');
    expect(store.asset.name).toBe('Car');
    expect(store.asset.parts.map((p) => p.name)).toEqual(['oil', 'filter', 'belt']);
  });
});

describe.each([
  ['task', '/tasks', 't1', 'notes'],
  ['asset', '/appliances', 'a1', 'details'],
])('the note editor of a detail page (%s)', (kind, path, id, tab) => {
  const open = async () => {
    const made = storeHass();
    const { panel } = await mountPanel(path, made.hass);
    const q = (selector) => panel.shadowRoot.querySelector(selector);
    panel._view = path.slice(1);
    panel._detail = { kind, id, tab };
    panel._render();
    await waitFor(() => q('.d-note-edit'));
    q('.d-note-edit').click();
    await waitFor(() => q('.d-note-input'));
    return { ...made, q, press: () => q('.d-note-save').click() };
  };

  it('sends nothing if the user changed nothing, and shows the newer note', async () => {
    const { store, sent, q, press } = await open();
    store[kind].notes = 'new note';
    press();
    expect(await waitFor(() => !q('.d-note-input') && q('.d-note-edit'))).toBeTruthy();
    expect(sent).toEqual([]);
    expect(store[kind].notes).toBe('new note');
  });

  it('sends the text that the user put back after the answer was lost', async () => {
    const { store, sent, q, press } = await open();
    store.lost = `home_keeper/update_${kind}`;
    q('.d-note-input').value = 'wrong';
    press();
    await waitFor(() => store.lost === '');
    await new Promise((r) => setTimeout(r, 20));
    expect(store[kind].notes).toBe('wrong');
    q('.d-note-input').value = 'old note';
    press();
    await waitFor(() => !q('.d-note-input'));
    expect(sent.map((m) => m.updates)).toEqual([{ notes: 'wrong' }, { notes: 'old note' }]);
  });
});

describe('the dialog of a past skip', () => {
  it('keeps the name that a service wrote while the dialog was open', async () => {
    const { store, sent, panel, q } = await openForm('/tasks', 't1', '#hk-task-form-basics');
    const ts = '2026-09-01T10:00:00+00:00';
    openSkip(panel, { ...store.task, skips: [{ ts, note: 'old', who: 'Ann' }] }, ts);
    store.task.skips = [{ ts, note: 'old', who: 'Ben' }];
    await waitFor(() => q('#hk-dialog-host [slot="primaryAction"]'));
    panel._skip.data = { ...panel._skip.data, note: 'new' };
    q('#hk-dialog-host [slot="primaryAction"]').click();
    await waitFor(() => sent.length);
    expect(sent[0]).toMatchObject({ ts, metadata: { note: 'new', who: 'Ben' } });
  });
});

describe('the dialog of a past completion', () => {
  it('keeps the cost that a service wrote while the dialog was open', async () => {
    const { store, sent, panel, q } = await openForm('/tasks', 't1', '#hk-task-form-basics');
    const ts = '2026-09-01T10:00:00+00:00';
    store.task.completions = [{ ts, note: 'old', cost: 20, who: 'Ann' }];
    openCompletionEdit(panel, store.task, { ts, note: 'old', cost: 10, who: 'Ann' });
    await waitFor(() => q('#hk-dialog-host [slot="primaryAction"]'));
    panel._completion.data = { ...panel._completion.data, note: 'new', who: undefined };
    q('#hk-dialog-host [slot="primaryAction"]').click();
    await waitFor(() => sent.length);
    expect(sent[0]).toEqual({
      type: 'home_keeper/update_completion',
      task_id: 't1',
      ts,
      note: 'new',
      cost: 20,
    });
  });
});

describe('the appliance form', () => {
  const open = () => openForm('/appliances', 'a1', '#hk-asset-form');
  const editPart = (panel, i, over) => {
    const { parts } = panel._assetEdit.asset;
    panel._assetEdit.asset.parts = parts.map((p, j) => (i === j ? { ...p, ...over } : p));
  };

  it('keeps the stock that a completion lowered, and the part that a service added', async () => {
    const { store, sent, panel, save } = await open();
    store.asset.notes = 'new note';
    store.asset.parts = [part('oil', 4), part('filter', 2), part('belt', 1)];
    editPart(panel, 1, { vendor: 'Bosch' });
    await save('#a-save');
    expect(Object.keys(sent[0].updates)).toEqual(['parts']);
    expect(store.asset.notes).toBe('new note');
    expect(store.asset.parts).toEqual([
      part('oil', 4),
      part('filter', 2, { vendor: 'Bosch' }),
      part('belt', 1),
    ]);
  });

  it('does not bring back a part that was removed, and removes the one of the user', async () => {
    const { store, panel, save } = await open();
    store.asset.parts = [part('filter', 3), part('belt', 1)];
    panel._assetEdit.asset.parts = panel._assetEdit.asset.parts.filter((p) => p.id !== 'filter');
    await save('#a-save');
    expect(store.asset.parts).toEqual([part('belt', 1)]);
  });

  it('sends no parts for a new name', async () => {
    const { store, sent, panel, save } = await open();
    store.asset.parts[0].stock = 1;
    panel._assetEdit.asset.name = 'Van';
    await save('#a-save');
    expect(sent[0].updates).toEqual({ name: 'Van' });
    expect(store.asset.parts[0].stock).toBe(1);
  });
});
