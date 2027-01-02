import { afterEach, beforeAll, describe, expect, it } from 'vitest';
import { groupAssets } from '../src/panel-controls.ts';
import { openLabelDialog, renderLabelDialog } from '../src/panel-labels.ts';
import { LS_ASSET_VIEW, LS_GROUP, LS_LABELS } from '../src/panel-types.ts';
import { overlayMembers } from './overlay-host.js';
import { definePanelStubs, makeHass, waitFor } from './panel-harness.js';

/** An appliance with no area of its own has the area of its device on each surface. */

beforeAll(definePanelStubs);
afterEach(() => {
  document.body.innerHTML = '';
  localStorage.clear();
});

const areas = {
  kitchen: { area_id: 'kitchen', name: 'Kitchen' },
  attic: { area_id: 'attic', name: 'Attic' },
};
const devices = {
  d1: { id: 'd1', name: 'Cooler', area_id: 'kitchen' },
  d2: { id: 'd2', name: 'Plug', area_id: 'attic' },
};
const cooler = { id: 'X', name: 'Cooler', device_id: 'd1', parts: [], documents: [] };
const task = (fields) => ({
  id: 'T',
  name: 'Clean',
  recurrence_type: 'floating',
  interval: 1,
  unit: 'months',
  enabled: true,
  completions: [],
  ...fields,
});

async function boot(path, selector) {
  const hass = makeHass({ tasks: [], assets: [cooler] });
  Object.assign(hass, { devices, areas, states: {} });
  const panel = document.createElement('home-keeper-panel');
  panel.route = { prefix: '/home-keeper', path };
  document.body.appendChild(panel);
  panel.hass = hass;
  await waitFor(() => panel._loaded && panel.shadowRoot?.querySelector(selector));
  return panel.shadowRoot;
}

describe('the area of an appliance with only a device area', () => {
  it('is its group in the list', () => {
    const host = { _view: 'appliances', _groupBy: 'area', _hass: { devices, areas } };
    const own = { ...cooler, id: 'Y', area_id: 'attic' };
    expect(groupAssets(host, [cooler, own]).map((g) => [g.label, g.items[0].id])).toEqual(
      expect.arrayContaining([
        ['Kitchen', 'X'],
        ['Attic', 'Y'],
      ]),
    );
  });

  it('is its group in the tree', async () => {
    localStorage.setItem(LS_GROUP, 'area');
    localStorage.setItem(LS_ASSET_VIEW, 'tree');
    const root = await boot('/appliances', '.hk-group-title');
    const titles = [...root.querySelectorAll('.hk-group-title')].map((x) => x.textContent);
    expect(titles).toEqual(['Kitchen']);
  });

  it('shows in the details on its page', async () => {
    const root = await boot('/appliances/X/details', '.hk-detail-inner');
    const cards = [...root.querySelectorAll('.hk-detail-inner')].map((x) => x.textContent);
    expect(cards.filter((text) => text.includes('Kitchen'))).toHaveLength(1);
  });
});

describe('the area on a printed label', () => {
  const printed = (kind, { tasks = [], assets = [cooler] }) => {
    localStorage.setItem(LS_LABELS, JSON.stringify({ lines: ['name', 'area'] }));
    const p = {
      ...overlayMembers(),
      _view: 'appliances',
      _tasks: tasks,
      _assets: assets,
      _hass: { devices, areas, config: {} },
      _hrefFor: () => '/home-keeper/x',
      _render() {},
    };
    openLabelDialog(p, kind, kind === 'task' ? 'T' : 'X');
    const root = document.createElement('div');
    renderLabelDialog(p, root);
    return root.textContent;
  };

  it('of an appliance is the one of its device', () => {
    expect(printed('asset', {})).toContain('Kitchen');
  });

  it('of a task is its own, then the one of its device, then the one of its appliance', () => {
    const own = task({ area_id: 'attic', device_id: 'd1' });
    expect(printed('task', { tasks: [own] })).toContain('Attic');
    const onDevice = task({ device_id: 'd2' });
    expect(printed('task', { tasks: [onDevice], assets: [] })).toContain('Attic');
    const ofPart = task({ source: { part: { asset_id: 'X', part_id: 'p' } } });
    expect(printed('task', { tasks: [ofPart] })).toContain('Kitchen');
  });
});
