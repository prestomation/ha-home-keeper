/**
 * Parts that use the stock of 1 part (#589): the rules of the link, the count on each
 * page, and the choice in the appliance form.
 */
import { afterEach, beforeAll, beforeEach, describe, expect, it } from 'vitest';
import {
  mergePartForm,
  partDependentSchema,
  partFormData,
  partPreview,
  partSummaryLine,
  stockSourceFrom,
  stockSourceKey,
} from '../src/forms';
import {
  collectParts,
  countParts,
  filterParts,
  sortParts,
  stockChoices,
  stockHolder,
  stockUsers,
} from '../src/parts-overview';
import { definePanelStubs, emitChange, makeHass, waitFor } from './panel-harness.js';

beforeAll(definePanelStubs);
beforeEach(() => localStorage.clear());
afterEach(() => {
  document.querySelectorAll('home-keeper-panel').forEach((el) => el.remove());
});

const LINK = { asset_id: 'a1', part_id: 'p1' };
const FILTER = {
  id: 'p1',
  name: 'Filter <1>',
  type: 'consumable',
  stock: 1,
  reorder_at: 2,
  stock_unit: '',
  where: 'Shelf 2',
};
const CARTRIDGE = {
  id: 'p2',
  name: 'Cartridge',
  type: 'consumable',
  stock: null,
  reorder_at: null,
  consume_quantity: 2,
  stock_source: LINK,
};
const SEAL = { id: 'p3', name: 'Seal', type: 'consumable', stock: 5 };
const LAMP = { id: 'p4', name: 'Lamp', type: 'consumable' };
const FRIDGE = { id: 'a1', name: 'Fridge', kind: 'virtual', parts: [FILTER] };
const TAP = { id: 'a2', name: 'Tap', kind: 'virtual', parts: [CARTRIDGE, SEAL, LAMP] };
const ASSETS = [FRIDGE, TAP];
const clone = (x) => JSON.parse(JSON.stringify(x));
const names = (on) => on.map(({ part }) => part.name);

describe('the link', () => {
  it('finds the part that holds the stock, and itself without a link that works', () => {
    expect(stockHolder(ASSETS, TAP, CARTRIDGE)).toEqual({ asset: FRIDGE, part: FILTER });
    expect(stockHolder(ASSETS, TAP, SEAL)).toEqual({ asset: TAP, part: SEAL });
    for (const link of [{ ...LINK, asset_id: 'x' }, { ...LINK, part_id: 'x' }]) {
      const part = { ...CARTRIDGE, stock_source: link };
      expect(stockHolder(ASSETS, TAP, part)).toEqual({ asset: TAP, part });
    }
    expect(stockHolder([{ id: 'a1' }], TAP, CARTRIDGE).part).toBe(CARTRIDGE);
  });

  it('finds the parts that use a stock', () => {
    expect(stockUsers(ASSETS, 'a1', 'p1')).toEqual([{ asset: TAP, part: CARTRIDGE }]);
    expect(stockUsers(ASSETS, 'a1', 'p3')).toEqual([]);
    expect(stockUsers(ASSETS, 'a2', 'p1')).toEqual([]);
    expect(stockUsers([{ id: 'a3' }, ...ASSETS], undefined, 'p1')).toEqual([]);
    expect(stockUsers([{ id: 'a3', parts: [LAMP] }], 'a1', undefined)).toEqual([]);
  });

  it('offers each other part with a count, and none to a part that others use', () => {
    expect(names(stockChoices(ASSETS, 'a2', LAMP))).toEqual(['Filter <1>', 'Seal']);
    expect(names(stockChoices(ASSETS, 'a2', SEAL))).toEqual(['Filter <1>']);
    expect(stockChoices(ASSETS, 'a1', FILTER)).toEqual([]);
    const unsaved = { id: 'a4', parts: [{ name: 'New', stock: 3 }] };
    expect(names(stockChoices([unsaved, { id: 'a5' }], 'a2', LAMP))).toEqual([]);
    // A new appliance has no id yet, and neither has its part.
    expect(names(stockChoices(ASSETS, undefined, { name: '' }))).toEqual(['Filter <1>', 'Seal']);
  });

  it('offers an archived appliance and a part with no count only when it is the choice now', () => {
    const old = { ...FRIDGE, archived_at: '2026-01-01', parts: [{ ...FILTER, stock: null }] };
    expect(names(stockChoices([old, TAP], 'a2', LAMP))).toEqual(['Seal']);
    expect(names(stockChoices([old, TAP], 'a2', CARTRIDGE))).toEqual(['Filter <1>', 'Seal']);
  });
});

describe('the Parts view rules', () => {
  const places = (part) => (part.where ? { key: part.where, label: part.where, text: part.where } : null);
  const rows = collectParts(ASSETS, false, (a) => a.name, places);
  const of = (list) => list.map((r) => r.part.name);

  it('counts a low shared stock 1 time, and never as not counted', () => {
    expect(countParts(rows)).toEqual({ all: 4, low: 1, wear: 0, uncounted: 1 });
    expect(of(filterParts(rows, 'low'))).toEqual(['Filter <1>']);
    expect(of(filterParts(rows, 'uncounted'))).toEqual(['Lamp']);
  });

  it('counts a low stock on the first row that uses it when the holder is archived', () => {
    const more = { ...TAP, id: 'a3', parts: [{ ...CARTRIDGE, id: 'p5', name: 'Spare' }] };
    const assets = [{ ...FRIDGE, archived_at: '2026-01-01' }, TAP, more];
    const now = collectParts(assets, false, (a) => a.name);
    expect(of(filterParts(now, 'low'))).toEqual(['Cartridge']);
    expect(of(filterParts(collectParts(assets, true, (a) => a.name), 'low'))).toEqual(['Filter <1>']);
  });

  it('counts a low stock on a row that a search shows when the holder is hidden', () => {
    const found = rows.filter((r) => r.part === CARTRIDGE);
    expect(countParts(found).low).toBe(1);
    expect(of(filterParts(found, 'low'))).toEqual(['Cartridge']);
  });

  it('counts a low stock on the holder when a part that uses it comes first', () => {
    const turned = [...rows].reverse();
    expect(of(turned).indexOf('Cartridge')).toBeLessThan(of(turned).indexOf('Filter <1>'));
    expect(of(filterParts(turned, 'low'))).toEqual(['Filter <1>']);
    expect(countParts(turned).low).toBe(1);
  });

  it('sorts by the shared count and gives the place of the stock', () => {
    expect(of(sortParts(rows, 'stock'))).toEqual(['Cartridge', 'Filter <1>', 'Seal', 'Lamp']);
    expect(rows.map((r) => r.place?.label)).toEqual(['Shelf 2', 'Shelf 2', undefined, undefined]);
  });
});

describe('the form rules', () => {
  it('writes the link as 1 value and reads it back', () => {
    expect(stockSourceKey(LINK)).toBe('a1/p1');
    expect(stockSourceFrom('a1/p/1')).toEqual({ asset_id: 'a1', part_id: 'p/1' });
    for (const none of [stockSourceKey(null), '', undefined, '/p1']) {
      expect(stockSourceFrom(none)).toBeNull();
    }
    expect(partFormData(CARTRIDGE).stock_from).toBe('a1/p1');
    expect(partFormData(SEAL).stock_from).toBe('own');
  });

  it('clears the own stock and the own place, and keeps the amount of a completion', () => {
    const own = { ...FILTER, area_id: 'x', create_buy_task: true, restock_quantity: 2, consume_quantity: 3 };
    expect(mergePartForm(own, { stock_from: 'a2/p3' })).toMatchObject({
      stock_source: { asset_id: 'a2', part_id: 'p3' },
      stock: null,
      reorder_at: null,
      stock_unit: '',
      create_buy_task: false,
      restock_quantity: null,
      area_id: null,
      where: '',
      consume_quantity: 3,
    });
    const back = mergePartForm(CARTRIDGE, { stock_from: 'own' });
    expect([back.stock_source, back.consume_quantity]).toEqual([null, 2]);
    const counted = mergePartForm(back, { stock: 5 });
    expect([counted.stock, counted.consume_quantity]).toEqual([5, 2]);
    expect(mergePartForm(counted, { stock: '' }).consume_quantity).toBeNull();
  });

  it('asks for the amount, and says that the stock is shared', () => {
    expect(partDependentSchema(CARTRIDGE).map((f) => f.name)).toEqual(['consume_quantity']);
    expect(partSummaryLine(CARTRIDGE)).toBe('Shared stock');
    const wear = { ...CARTRIDGE, type: 'wear', replace_interval: 3, replace_unit: 'months' };
    expect(partPreview(wear, 'Tap', 'ml').detail).toEqual(['Takes 2 ml from stock.']);
    expect(partPreview(wear, 'Tap').detail).toEqual(['Takes 2 from stock.']);
  });
});

async function mount(path, selector, { assets = ASSETS, tasks = [], calls = [] } = {}) {
  const base = makeHass({ assets: clone(assets), tasks });
  const panel = document.createElement('home-keeper-panel');
  panel.route = { prefix: '/home-keeper', path };
  panel.hass = {
    ...base,
    callWS: async (msg) => {
      calls.push(msg);
      if (msg.type === 'home_keeper/adjust_part_stock') return { asset: clone(FRIDGE) };
      if (msg.type === 'home_keeper/update_asset') return { asset: clone(TAP) };
      return base.callWS(msg);
    },
  };
  document.body.appendChild(panel);
  await waitFor(() => panel.shadowRoot?.querySelector(selector));
  return panel;
}

const dialog = () => document.querySelector('.hk-confirm-body')?.textContent ?? '';
const buttons = () => [...document.querySelectorAll('.hk-confirm-actions > *')];
const shares = (root) =>
  [...root.querySelectorAll('.hk-part-share')].map((el) => el.textContent.replace(/\s+/g, ' ').trim());

describe('the pages', () => {
  it('shows the shared count on the appliance page, and who holds it', async () => {
    const calls = [];
    const panel = await mount('/appliances/a2', '.hk-part-share', { calls });
    const row = panel.shadowRoot.querySelector('[data-part-row="p2"]');
    expect(shares(row)).toEqual(['Stock source: Filter <1> (Fridge)']);
    expect(row.querySelector('.hk-part-share a').dataset.partId).toBe('p1');
    expect(row.querySelector('.hk-part-place').textContent).toContain('Shelf 2');
    const stock = row.querySelector('.hk-stock');
    expect([stock.dataset.asset, stock.dataset.part]).toEqual(['a1', 'p1']);
    expect(row.querySelector('.hk-stock-input').value).toBe('1');
    row.querySelector('.hk-stock-inc').click();
    await waitFor(() => calls.some((c) => c.type === 'home_keeper/adjust_part_stock'));
    expect(calls.find((c) => c.type === 'home_keeper/adjust_part_stock')).toMatchObject({
      asset_id: 'a1',
      part_id: 'p1',
      delta: 1,
    });
  });

  it('shows who uses the stock, and does not offer a delete that will fail', async () => {
    const panel = await mount('/appliances/a1', '.hk-part-share');
    expect(shares(panel.shadowRoot)).toEqual(['Shared with: Cartridge (Tap)']);
    panel.shadowRoot.querySelector('.d-del').click();
    expect(dialog()).toContain('Filter <1> holds the stock of: Cartridge (Tap).');
    expect(buttons()).toHaveLength(1);
  });

  it('shows the same count in both rows of the Parts view, and marks both as low', async () => {
    const panel = await mount('/appliances/parts', '.hk-parts-view');
    const inputs = ['p1', 'p2'].map((id) => panel.shadowRoot.querySelector(`#hk-stock-${id}`));
    expect(inputs.map((i) => i.value)).toEqual(['1', '1']);
    const low = [...panel.shadowRoot.querySelectorAll('.hk-pt-row.low')];
    expect(low.map((r) => r.dataset.partRow).sort()).toEqual(['p1', 'p2']);
  });

  it('shows what is left of the shared stock on a task', async () => {
    const task = {
      id: 't1',
      name: 'Clean',
      recurrence_type: 'floating',
      interval: 3,
      unit: 'months',
      enabled: true,
      completions: [],
      next_due: '2099-01-01T00:00:00+00:00',
      source: { parts: [{ asset_id: 'a2', part_id: 'p2' }] },
    };
    const panel = await mount('/tasks/t1', 'a.hk-part-link', { tasks: [task] });
    const line = panel.shadowRoot.querySelector('a.hk-part-link').parentElement.textContent;
    expect(line).toContain('Cartridge · Low stock: 1 · Shelf 2');
    const chip = panel.shadowRoot.querySelector('.hk-part-chip');
    expect(chip.getAttribute('label')).toBe('Takes 2 Cartridge · 1 left');
  });
});

describe('the appliance form', () => {
  const rowAt = (panel, i) => panel.shadowRoot.querySelectorAll('#hk-asset-form details.hk-part')[i];
  const form = (panel, i) => rowAt(panel, i).querySelector('ha-form');
  const fields = (panel, i) => JSON.stringify(form(panel, i).schema);
  const edit = async (path, options) => {
    const panel = await mount(path, '.d-edit', options);
    panel.shadowRoot.querySelector('.d-edit').click();
    await waitFor(() => rowAt(panel, 0));
    return panel;
  };
  const draft = (panel, i) => panel._assetEdit.asset.parts[i];

  it('offers the other stocks and hides the own count of a part that shares', async () => {
    const panel = await edit('/appliances/a2');
    expect(fields(panel, 0)).toContain('Filter <1> (Fridge)');
    expect(fields(panel, 0)).not.toContain('"stock"');
    expect(fields(panel, 1)).toContain('"stock"');
    emitChange(form(panel, 0), { stock_from: 'own' });
    expect(draft(panel, 0).stock_source).toBeNull();
    expect(fields(panel, 0)).toContain('"stock"');
    emitChange(form(panel, 0), { stock_from: 'a2/p3' });
    expect(draft(panel, 0).stock_source).toEqual({ asset_id: 'a2', part_id: 'p3' });
    expect(fields(panel, 0)).not.toContain('"where"');
  });

  it('shows no choice when there is no other stock', async () => {
    const panel = await edit('/appliances/a1', { assets: [FRIDGE] });
    expect(fields(panel, 0)).not.toContain('stock_from');
  });

  it('asks before the part loses its own count', async () => {
    const panel = await edit('/appliances/a2');
    emitChange(form(panel, 1), { stock_from: 'a1/p1' });
    expect(draft(panel, 1).stock).toBe(5);
    await waitFor(() => form(panel, 1).data.stock_from === 'own');
    expect(dialog()).toContain('The stock is now 5');
    buttons().at(-1).click();
    expect(draft(panel, 1)).toMatchObject({ stock: null, stock_source: LINK });
    expect(fields(panel, 1)).not.toContain('"stock"');
  });

  it('asks before the part loses only its place, and not for a part with neither', async () => {
    const placed = { ...TAP, parts: [{ ...LAMP, where: 'Shelf 9' }, { ...LAMP, id: 'p9' }] };
    const panel = await edit('/appliances/a2', { assets: [FRIDGE, placed] });
    emitChange(form(panel, 0), { stock_from: 'a1/p1' });
    expect(dialog()).toBe('Save removes the location of this part: Shelf 9.');
    buttons()[0].click();
    expect(draft(panel, 0).where).toBe('Shelf 9');
    emitChange(form(panel, 1), { stock_from: 'a1/p1' });
    expect(document.querySelector('.hk-confirm-body')).toBeNull();
    expect(draft(panel, 1).stock_source).toEqual(LINK);
  });

  const OIL = { id: 'p7', name: 'Oil', type: 'consumable', stock: 9, stock_unit: ' bottles ' };
  const FUEL = { id: 'p8', name: 'Fuel', type: 'consumable', stock: 900, stock_unit: 'ml', consume_quantity: 250 };
  const shed = (parts) => [{ ...FRIDGE, parts: [OIL, FILTER] }, { ...TAP, parts }];
  const saved = async (panel, calls) => {
    await panel._submitAssetForm();
    return calls.find((c) => c.type === 'home_keeper/update_asset').updates.parts;
  };

  it('clears an amount in another unit, says so, and sends the unit of the new one', async () => {
    const calls = [];
    const panel = await edit('/appliances/a2', { assets: shed([FUEL]), calls });
    emitChange(form(panel, 0), { stock_from: 'a1/p7' });
    expect(dialog()).toContain('The stock is now 900 ml. Used per completion is now 250 ml, and this stock has another unit.');
    buttons().at(-1).click();
    expect(draft(panel, 0)).toMatchObject({ consume_quantity: null, stock_source: { part_id: 'p7' } });
    draft(panel, 0).consume_quantity = 250;
    expect(await saved(panel, calls)).toMatchObject([{ consume_quantity: 250, stock_unit: 'bottles' }]);
  });

  it('sends the unit that the draft gives a stock on the same appliance', async () => {
    for (const unit of ['cans', '']) {
      const calls = [];
      const own = { ...CARTRIDGE, stock_source: null, stock: 4, stock_unit: 'l', consume_quantity: null };
      const panel = await edit('/appliances/a2', { assets: shed([FUEL, own]), calls });
      emitChange(form(panel, 0), { stock_from: 'a2/p2' });
      buttons().at(-1).click();
      emitChange(form(panel, 1), { stock_unit: unit });
      draft(panel, 0).consume_quantity = 2;
      const [first] = await saved(panel, calls);
      expect(first).toMatchObject({ consume_quantity: 2, stock_unit: unit || null });
    }
  });

  it('asks when only the amount changes its unit, and not when the unit is the same', async () => {
    const linked = { ...CARTRIDGE, stock_source: { asset_id: 'a1', part_id: 'p7' } };
    const calls = [];
    const panel = await edit('/appliances/a2', { assets: shed([linked, CARTRIDGE]), calls });
    emitChange(form(panel, 1), { stock_from: 'a1/p7' });
    expect(dialog()).toBe(
      'Used per completion is now 2, and this stock has another unit. ' +
        'Save removes the amount, so enter a new one.',
    );
    buttons()[0].click();
    expect(draft(panel, 1)).toMatchObject({ consume_quantity: 2, stock_source: LINK });
    const [first] = await saved(panel, calls);
    expect(first.stock_unit).toBeUndefined();
  });

  it('keeps the amount and its unit when a part stops to share', async () => {
    const calls = [];
    const linked = { ...FUEL, stock: null, stock_unit: '', stock_source: { asset_id: 'a1', part_id: 'p7' } };
    const panel = await edit('/appliances/a2', { assets: shed([linked]), calls });
    emitChange(form(panel, 0), { stock_from: 'own' });
    expect(form(panel, 0).data).toMatchObject({ stock_unit: 'bottles' });
    emitChange(form(panel, 0), { stock: 900 });
    expect(await saved(panel, calls)).toMatchObject([
      { stock_source: null, stock: 900, stock_unit: 'bottles', consume_quantity: 250 },
    ]);
  });

  it('keeps the amount of a task when its part stops to share', async () => {
    const calls = [];
    const linked = { ...FUEL, stock: null, stock_unit: '', consume_quantity: null };
    linked.stock_source = { asset_id: 'a1', part_id: 'p7' };
    const panel = await edit('/appliances/a2', { assets: shed([linked]), calls });
    const parts = [{ asset_id: 'a2', part_id: 'p8', quantity: 4 }];
    panel._tasks = [{ id: 't1', name: 'Refuel', source: { parts } }];
    emitChange(form(panel, 0), { stock_from: 'own' });
    // No question: the save goes out.
    expect(await saved(panel, calls)).toMatchObject([{ stock_source: null, stock_unit: 'bottles' }]);
  });

  it('asks before a save that changes the unit of a stock, and names each old amount', async () => {
    const calls = [];
    const shared = { ...FUEL, name: 'Diesel', stock: null, stock_unit: '', consume_quantity: 2 };
    shared.stock_source = { asset_id: 'a1', part_id: 'p7' };
    const assets = [{ ...FRIDGE, parts: [{ ...OIL, consume_quantity: 3 }] }, { ...TAP, parts: [shared] }];
    const panel = await edit('/appliances/a1', { assets, calls });
    const link = (quantity) => ({ parts: [{ asset_id: 'a2', part_id: 'p8', quantity }] });
    panel._tasks = [{ id: 't1', name: 'Refuel', source: link(4) }, { id: 't2', name: 'Check', source: link() }];
    const sent = () => calls.filter((c) => c.type === 'home_keeper/update_asset');
    emitChange(form(panel, 0), { stock_unit: 'ml' });
    await panel._submitAssetForm();
    expect(dialog()).toBe(
      'Save removes each amount in the old unit: Oil (Fridge): 3 bottles, Diesel (Tap): 2 bottles, ' +
        'Refuel: 4 bottles. Enter new amounts in Used per completion. If a part has no amount, a completion takes 1.',
    );
    buttons()[0].click();
    expect(sent()).toHaveLength(0);
    // The integration of a managed task can send its own amount again.
    panel._tasks[0].managed_by = { integration: 'car_keeper' };
    await panel._submitAssetForm();
    expect(dialog()).toMatch(
      /a completion takes 1\. For a task from another integration, change the amount in that integration too\.$/,
    );
    buttons()[0].click();
    // A new amount for the part itself is not in the old unit.
    draft(panel, 0).consume_quantity = 250;
    await panel._submitAssetForm();
    expect(dialog()).not.toContain('Oil');
    buttons().at(-1).click();
    await waitFor(() => sent().length);
    expect(sent()[0].updates.parts).toMatchObject([{ stock_unit: 'ml', consume_quantity: 250 }]);
  });

  it('does not ask when only the spelling of the unit changes', async () => {
    const calls = [];
    const panel = await edit('/appliances/a2', { assets: shed([FUEL]), calls });
    emitChange(form(panel, 0), { stock_unit: ' mL' });
    expect(await saved(panel, calls)).toMatchObject([{ stock_unit: 'mL', consume_quantity: 250 }]);
  });

  it('keeps the amount for a stock in the same unit', async () => {
    const bottles = { ...FUEL, stock_unit: 'Bottles', stock: null, where: 'Shelf 9' };
    const panel = await edit('/appliances/a2', { assets: shed([bottles]) });
    emitChange(form(panel, 0), { stock_from: 'a1/p7' });
    expect(dialog()).toBe('Save removes the location of this part: Shelf 9.');
    buttons().at(-1).click();
    expect(draft(panel, 0).consume_quantity).toBe(250);
  });

  it('does not remove a part whose stock another part uses', async () => {
    const panel = await edit('/appliances/a1');
    rowAt(panel, 0).querySelector('.part-del').click();
    expect(dialog()).toContain('Cartridge (Tap)');
    expect(buttons()).toHaveLength(1);
    expect(panel._assetEdit.asset.parts).toHaveLength(1);
  });
});
