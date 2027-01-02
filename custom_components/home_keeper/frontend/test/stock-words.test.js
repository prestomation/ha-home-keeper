import { afterEach, beforeAll, describe, expect, it } from 'vitest';
import { partSummaryLine } from '../src/forms.ts';
import { definePanelStubs, makeHass, waitFor } from './panel-harness.js';

/**
 * Each place that names the stock of a part uses the same word (#553): the Parts view,
 * the appliance page, the task page, the collapsed row of the form, and the row chip for
 * several parts. The words are written here and not imported, so an error in
 * `shortStockWord` shows too.
 */

beforeAll(definePanelStubs);

afterEach(() => {
  document.body.innerHTML = '';
  localStorage.clear();
});

/** What each part must say, alone and with its amount. */
const CASES = [
  { stock: 0, reorder_at: 2, word: 'Out of stock', amount: 'Out of stock', short: true },
  { stock: 0, reorder_at: null, word: 'Out of stock', amount: 'Out of stock', short: true },
  { stock: 0, reorder_at: 0, word: 'Out of stock', amount: 'Out of stock', short: true },
  { stock: 2, reorder_at: 2, word: 'Low stock', amount: 'Low stock: 2', short: true },
  { stock: 3, reorder_at: 2, word: 'In stock', amount: 'In stock: 3', short: false },
  { stock: 3, reorder_at: null, word: 'In stock', amount: 'In stock: 3', short: false },
];

const assetWith = (...parts) => ({
  id: 'a1',
  name: 'Water heater',
  kind: 'virtual',
  metadata: [],
  parts: parts.map(({ stock, reorder_at }, i) => ({
    id: `p${i}`,
    name: `Part ${i}`,
    type: 'consumable',
    stock,
    reorder_at,
  })),
});

const TASK = {
  id: 't1',
  name: 'Flush',
  recurrence_type: 'floating',
  interval: 1,
  unit: 'years',
  enabled: true,
  completions: [],
  next_due: '2099-01-01T00:00:00+00:00',
};
const taskFor = (count) => ({
  ...TASK,
  source: {
    parts: Array.from({ length: count }, (_, i) => ({ asset_id: 'a1', part_id: `p${i}` })),
  },
});

async function open(path, selector, { asset, tasks = [], admin = true }) {
  const panel = document.createElement('home-keeper-panel');
  panel.route = { prefix: '/home-keeper', path };
  document.body.appendChild(panel);
  panel.hass = { ...makeHass({ tasks, assets: [asset] }), user: { is_admin: admin } };
  const el = await waitFor(() => panel.shadowRoot?.querySelector(selector));
  expect(el, `${selector} on ${path}`).toBeTruthy();
  return el;
}

describe.each(CASES)('a part with stock $stock and reorder at $reorder_at', (c) => {
  const asset = assetWith(c);

  it('says it in the Parts view', async () => {
    const row = await open('/appliances/parts', '[data-part-row="p0"]', { asset });
    const chip = row.querySelector('.hk-pt-status ha-assist-chip');
    expect(chip.getAttribute('label')).toBe(c.word);
    expect(chip.classList.contains('hk-overdue')).toBe(c.short);
    expect(row.classList.contains('low')).toBe(c.short);
  });

  it('says it in the Parts view of a user who is not an admin', async () => {
    const row = await open('/appliances/parts', '[data-part-row="p0"]', { asset, admin: false });
    const chip = row.querySelector('.hk-pt-stock ha-assist-chip');
    expect(chip.getAttribute('label')).toBe(c.amount);
    expect(chip.classList.contains('hk-overdue')).toBe(c.short);
  });

  it.each(['/appliances/parts', '/appliances/a1/parts'])(
    'says it to a screen reader on %s',
    async (path) => {
      const row = await open(path, '[data-part-row="p0"]', { asset });
      const named = [...row.querySelectorAll('.hk-stock-input, .hk-meter')];
      // The meter shows only for a part with a reorder-at number.
      expect(named).toHaveLength(c.reorder_at ? 2 : 1);
      for (const el of named) expect(el.getAttribute('aria-label')).toBe(c.amount);
    },
  );

  it('says it beside the stepper on the appliance page', async () => {
    const row = await open('/appliances/a1/parts', '[data-part-row="p0"]', { asset });
    expect(row.querySelector('.hk-stock-low')?.textContent ?? 'In stock').toBe(c.word);
    expect(row.querySelector('.hk-stock').classList.contains('low')).toBe(c.short);
  });

  it('says it on the appliance page of a user who is not an admin', async () => {
    const row = await open('/appliances/a1/parts', '[data-part-row="p0"]', { asset, admin: false });
    const chip = row.querySelector('.hk-part-spares ha-assist-chip');
    expect(chip.getAttribute('label')).toBe(c.amount);
    expect(chip.classList.contains('hk-overdue')).toBe(c.short);
  });

  it('says it on the page of a task that uses the part', async () => {
    const link = await open('/tasks/t1', 'a.hk-part-link[data-part-id="p0"]', {
      asset,
      tasks: [taskFor(1)],
    });
    expect(link.parentElement.textContent).toContain(` · ${c.amount}`);
  });

  it('says it on the collapsed row of the form', () => {
    expect(partSummaryLine(asset.parts[0]).split(' · ')[0]).toBe(c.amount);
  });
});

describe('a row chip for several parts', () => {
  const label = async (...parts) => {
    const chip = await open('/tasks', 'ha-card.hk-card .hk-part-chip', {
      asset: assetWith(...parts),
      tasks: [taskFor(parts.length)],
    });
    return chip.getAttribute('label');
  };
  const [empty, , , low, ok] = CASES;

  it('uses the word of the worst part', async () => {
    expect(await label(low, empty)).toBe('2 parts · Out of stock');
  });
  it('says Low stock when no part is empty', async () => {
    expect(await label(ok, low)).toBe('2 parts · Low stock');
  });
  it('gives no word when there is enough of each part', async () => {
    expect(await label(ok, ok)).toBe('2 parts');
  });
});
