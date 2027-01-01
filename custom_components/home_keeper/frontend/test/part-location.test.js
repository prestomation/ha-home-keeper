/**
 * Where a part is kept, and the order of the parts (#593): the place on the appliance
 * page, in the Parts view and on a task page, and the move buttons in the editor.
 */
import { afterEach, beforeAll, beforeEach, describe, expect, it } from 'vitest';
import { definePanelStubs, emitChange, makeHass, waitFor } from './panel-harness.js';

beforeAll(definePanelStubs);
beforeEach(() => localStorage.clear());
afterEach(() => {
  document.querySelectorAll('home-keeper-panel').forEach((el) => el.remove());
});

const AREAS = {
  garage: { area_id: 'garage', name: 'Garage <1>' },
  kitchen: { area_id: 'kitchen', name: 'Kitchen' },
};
const BOILER = {
  id: 'a1',
  name: 'Boiler',
  kind: 'virtual',
  area_id: 'kitchen',
  parts: [
    { id: 'p1', name: 'Anode', type: 'consumable', stock: 2, area_id: 'garage', where: 'Shelf <2>' },
    { id: 'p2', name: 'Bolt', type: 'consumable', stock: 1, area_id: null, where: 'Blue box' },
    { id: 'p3', name: 'Clip', type: 'consumable', stock: 3, area_id: null, where: '' },
  ],
};
const LAMP = {
  id: 'a2',
  name: 'Lamp',
  kind: 'virtual',
  parts: [{ id: 'p4', name: 'Bulb', type: 'consumable' }],
};
const BATTERIES = {
  id: 'a3',
  name: 'Batteries',
  kind: 'virtual',
  managed_by: { integration: 'glue', display_name: 'Glue', locked_fields: ['name', 'parts'] },
  parts: [
    { id: 'p5', name: 'AA', type: 'consumable', stock: 4 },
    { id: 'p6', name: 'AAA', type: 'consumable', stock: 4 },
  ],
};
const task = (id, partId) => ({
  id,
  name: `Use ${partId}`,
  recurrence_type: 'floating',
  interval: 3,
  unit: 'months',
  enabled: true,
  completions: [],
  next_due: '2099-01-01T00:00:00+00:00',
  source: { part: { asset_id: 'a1', part_id: partId, manual: true } },
});

async function mount(path, selector, { assets = [BOILER, LAMP, BATTERIES], tasks = [], calls = [] } = {}) {
  const base = makeHass({ assets, tasks });
  const panel = document.createElement('home-keeper-panel');
  panel.route = { prefix: '/home-keeper', path };
  document.body.appendChild(panel);
  panel.hass = {
    ...base,
    areas: AREAS,
    user: { is_admin: true },
    callWS: (msg) => {
      calls.push(msg);
      return base.callWS(msg);
    },
  };
  expect(await waitFor(() => panel.shadowRoot?.querySelector(selector), 5000), selector).toBeTruthy();
  return panel;
}

const places = (root) =>
  [...root.querySelectorAll('.hk-part-place')].map((el) => [
    el.textContent,
    el.classList.contains('inherited'),
    el.title,
  ]);

describe('the place of a part', () => {
  it('is on each part of the appliance page', async () => {
    const panel = await mount('/appliances/a1/parts', '.hk-part-place');
    expect(places(panel.shadowRoot)).toEqual([
      ['Garage <1> · Shelf <2>', false, 'Location'],
      ['Blue box', false, 'Location'],
      ['Kitchen', true, 'Area of the appliance'],
    ]);
  });

  it('is under the name in the Parts view, and nothing stands in for no place', async () => {
    const panel = await mount('/appliances/parts', '.hk-parts-view');
    const at = (id) => places(panel.shadowRoot.querySelector(`[data-part-row="${id}"]`)).map((p) => p[0]);
    expect(at('p1')).toEqual(['Garage <1> · Shelf <2>']);
    expect(at('p3')).toEqual(['Kitchen']);
    expect(at('p4')).toEqual([]);
  });

  it('is a group, which leaves only the spot in the row', async () => {
    const panel = await mount('/appliances/parts', '.hk-parts-view');
    panel._setPartsGroup('location');
    await waitFor(() => panel.shadowRoot.querySelectorAll('.hk-pt-group-title').length === 4);
    expect(
      [...panel.shadowRoot.querySelectorAll('.hk-pt-group-title')].map((h) => h.textContent),
    ).toEqual(['Blue box', 'Garage <1>', 'Kitchen', 'No location']);
    expect(places(panel.shadowRoot)).toEqual([['Shelf <2>', false, 'Location']]);
  });

  it('is found by the search', async () => {
    const panel = await mount('/appliances/parts', '.hk-parts-view');
    panel._setQuery('garage shelf');
    await waitFor(() => panel.shadowRoot.querySelectorAll('.hk-pt-row').length === 1);
    expect(panel.shadowRoot.querySelector('.hk-pt-row').dataset.partRow).toBe('p1');
  });

  it('ends the part line on a task page, but the area of the appliance does not', async () => {
    const tasks = [task('t1', 'p1'), task('t3', 'p3')];
    const panel = await mount('/tasks/t1', 'a.hk-part-link', { tasks });
    const line = (p) => p.shadowRoot.querySelector('a.hk-part-link').parentElement.textContent;
    expect(line(panel)).toContain('· Garage <1> · Shelf <2>');
    panel.remove();
    const plain = await mount('/tasks/t3', 'a.hk-part-link', { tasks });
    expect(line(plain)).toContain('Clip');
    expect(line(plain)).not.toContain('Kitchen');
  });
});

describe('the order of the parts', () => {
  const rows = (panel) => [...panel.shadowRoot.querySelectorAll('#hk-asset-form details.hk-part')];
  const ids = (panel) => rows(panel).map((d) => d.dataset.partId);
  const button = (panel, way, i) => panel.shadowRoot.querySelector(`#hk-part-${way}-${i}`);
  const edit = async (options) => {
    const panel = await mount('/appliances/a1', '.d-edit', options);
    panel.shadowRoot.querySelector('.d-edit').click();
    await waitFor(() => rows(panel).length === 3);
    return panel;
  };

  it('has 2 named buttons on each part, off at the ends', async () => {
    const panel = await edit();
    expect(button(panel, 'up', 1).label).toBe('Move Bolt up');
    expect(button(panel, 'down', 1).getAttribute('label')).toBe('Move Bolt down');
    expect([0, 1, 2].map((i) => button(panel, 'up', i).disabled)).toEqual([true, false, false]);
    expect([0, 1, 2].map((i) => button(panel, 'down', i).disabled)).toEqual([false, false, true]);
    expect(button(panel, 'up', 0).closest('summary')).toBeNull();
  });

  it('names the buttons of a part after its new name', async () => {
    const panel = await edit();
    emitChange(rows(panel)[1].querySelector('ha-form'), { part_name: 'Washer' });
    expect(button(panel, 'up', 1).label).toBe('Move Washer up');
    expect(button(panel, 'down', 1).getAttribute('label')).toBe('Move Washer down');
  });

  it('moves a part, keeps the open part open, and keeps the focus on the part', async () => {
    const panel = await edit();
    panel._assetEdit.openPart = 1;
    const focused = [];
    const focus = panel._focus;
    panel._focus = (el) => {
      focused.push(el?.id);
      focus.call(panel, el);
    };
    button(panel, 'down', 0).click();
    expect(ids(panel)).toEqual(['p2', 'p1', 'p3']);
    expect(panel._assetEdit.openPart).toBe(0);
    button(panel, 'down', 1).click();
    expect(ids(panel)).toEqual(['p2', 'p3', 'p1']);
    button(panel, 'up', 2).click();
    button(panel, 'up', 1).click();
    expect(ids(panel)).toEqual(['p1', 'p2', 'p3']);
    // Bolt was open all the time, so its row is the second one again.
    expect(panel._assetEdit.openPart).toBe(1);
    // At an end the pressed button is off, so the other one takes the focus.
    expect(focused.filter(Boolean)).toEqual(['hk-part-down-1', 'hk-part-up-2', 'hk-part-up-1', 'hk-part-down-0']);
  });

  it('carries the open part with it', async () => {
    const panel = await edit();
    panel._assetEdit.openPart = 2;
    button(panel, 'up', 2).click();
    expect(panel._assetEdit.openPart).toBe(1);
    button(panel, 'up', 1).click();
    expect(panel._assetEdit.openPart).toBe(0);
  });

  it('does nothing at an end', async () => {
    const panel = await edit();
    button(panel, 'up', 0).click();
    button(panel, 'down', 2).click();
    expect(ids(panel)).toEqual(['p1', 'p2', 'p3']);
  });

  it('saves the order and the place with the form', async () => {
    const calls = [];
    const panel = await edit({ calls });
    button(panel, 'down', 0).click();
    rows(panel)[0].open = true;
    const form = await waitFor(() => rows(panel)[0].querySelector('ha-form'));
    emitChange(form, { part_area_id: 'garage', where: 'Shelf 9' });
    panel.shadowRoot.querySelector('#a-save').click();
    const saved = await waitFor(() => calls.find((c) => c.type === 'home_keeper/update_asset'));
    const parts = (saved.updates ?? saved).parts;
    expect(parts.map((p) => p.id)).toEqual(['p2', 'p1', 'p3']);
    expect(parts[0]).toMatchObject({ area_id: 'garage', where: 'Shelf 9' });
  });

  it('has no buttons on a lone part, or on a list that an integration owns', async () => {
    const lamp = await mount('/appliances/a2', '.d-edit');
    lamp.shadowRoot.querySelector('.d-edit').click();
    await waitFor(() => rows(lamp).length === 1);
    expect(lamp.shadowRoot.querySelector('.hk-part-move')).toBeNull();
    lamp.remove();
    const owned = await mount('/appliances/a3/parts', '#part-edit-1');
    owned.shadowRoot.querySelector('#part-edit-1').click();
    await waitFor(() => rows(owned).length === 2);
    expect(owned.shadowRoot.querySelector('.hk-part-move')).toBeNull();
  });
});
