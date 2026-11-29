import { describe, expect, it } from 'vitest';
import { consumableLinkLabel, storeLinkLabel } from '../src/panel-task-form.ts';

/** A buy reminder shows the store link of its part (#613). */

const PART = { id: 'P1', name: 'Filter', url: 'https://shop.example/filter', stock: 0, reorder_at: 1 };
const ASSET = { id: 'X', name: 'Fridge', parts: [PART] };
const host = (assets) => ({
  _assets: assets,
  _hass: { devices: {} },
  _hrefFor: () => '/home-keeper/appliances/X/parts/P1',
});

describe('consumableLinkLabel for a buy reminder', () => {
  const buy = { id: 'T', source: { buy: { asset_id: 'X', part_id: 'P1' } } };

  it('gives the store row a link to the store page and the host in grey', () => {
    const html = storeLinkLabel(host([ASSET]), buy);
    expect(html).toContain('href="https://shop.example/filter"');
    expect(html).toContain('>Filter</a>');
    expect(html).toContain('<span class="hk-store-host">shop.example</span>');
  });

  it('keeps the appliance row free of the store link', () => {
    const html = consumableLinkLabel(host([ASSET]), buy);
    expect(html).not.toContain('shop.example');
    expect(html).toContain('Filter');
  });

  it('shows no store row when the part is gone or has no link', () => {
    expect(storeLinkLabel(host([{ ...ASSET, parts: [] }]), buy)).toBe('');
    expect(storeLinkLabel(host([{ ...ASSET, parts: [{ ...PART, url: undefined }] }]), buy)).toBe('');
  });

  it('shows no store row on a task that is not a buy reminder', () => {
    const wear = { id: 'T', source: { part: { asset_id: 'X', part_id: 'P1' } } };
    expect(storeLinkLabel(host([ASSET]), wear)).toBe('');
    expect(consumableLinkLabel(host([ASSET]), wear)).toContain('href="https://shop.example/filter"');
  });

  it('escapes the part name and the host', () => {
    const evil = { ...PART, name: '<b>x</b>', url: 'https://a.example/?q="1"' };
    const html = storeLinkLabel(host([{ ...ASSET, parts: [evil] }]), buy);
    expect(html).not.toContain('<b>');
    expect(html).toContain('&lt;b&gt;');
  });
});
