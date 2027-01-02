import { afterEach, beforeAll, describe, expect, it } from 'vitest';
import { definePanelStubs, makeHass, mountPanel, waitFor } from './panel-harness.js';

/**
 * The preview of a part names the tasks as the backend does
 * (`reconcile.appliance_name`): the appliance, else its device, else the fallback.
 */

beforeAll(definePanelStubs);

afterEach(() => {
  document.body.innerHTML = '';
});

async function preview(asset) {
  const part = {
    id: 'p1',
    name: 'Descaler',
    type: 'wear',
    replace_interval: 200,
    replace_unit: 'uses',
  };
  const hass = makeHass({ assets: [{ id: 'a1', kind: 'existing', parts: [part], ...asset }] });
  hass.devices = { d1: { name: 'Linea Mini', name_by_user: 'Espresso' }, d2: {} };
  const { panel } = await mountPanel('/appliances/a1/parts', hass);
  const edit = await waitFor(() => panel.shadowRoot.querySelector('#part-edit-0'));
  edit.click();
  const box = await waitFor(() => panel.shadowRoot.querySelector('.hk-part-preview'));
  return box.textContent;
}

describe('the part preview of an appliance with no name of its own', () => {
  it('uses the name of the device', async () => {
    const text = await preview({ name: '', device_id: 'd1' });
    expect(text).toContain('Replace Descaler (Espresso)');
    expect(text).toContain('Use Espresso');
  });

  it('uses the name of the appliance first', async () => {
    const text = await preview({ name: 'Coffee machine', device_id: 'd1' });
    expect(text).toContain('Replace Descaler (Coffee machine)');
  });

  it('uses the last name of a missing device', async () => {
    const text = await preview({ name: '', device_id: 'gone', device_name: 'Linea Micra' });
    expect(text).toContain('Replace Descaler (Linea Micra)');
  });

  it('uses the fallback for a device with no name, not its last name', async () => {
    const text = await preview({ name: '', device_id: 'd2', device_name: 'Linea Micra' });
    expect(text).toContain('Replace Descaler (Appliance)');
  });

  it('uses the fallback when the device is missing', async () => {
    const text = await preview({ name: '', device_id: 'gone' });
    expect(text).toContain('Replace Descaler (Appliance)');
  });
});
