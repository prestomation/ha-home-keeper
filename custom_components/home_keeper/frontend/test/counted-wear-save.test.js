// The backend refuses the whole save of an appliance with a count of uses above 250, so
// the save of the form must send the limit (`partsToSave` in forms.ts).
import { afterEach, beforeAll, expect, it } from 'vitest';
import { definePanelStubs, makeHass, mountPanel, waitFor } from './panel-harness.js';

beforeAll(() => definePanelStubs());
afterEach(() => {
  document.body.innerHTML = '';
});

const wear = (id, replace_interval, replace_unit) => ({
  id,
  name: id,
  type: 'wear',
  replace_interval,
  replace_unit,
});

it.each(['update_asset', 'add_asset'])('%s holds a count of uses to the limit', async (command) => {
  const asset = { id: 'a1', kind: 'virtual', name: 'Jacket', parts: [], metadata: [], documents: [] };
  const sent = [];
  const base = makeHass();
  const hass = {
    ...base,
    user: { is_admin: true },
    callWS(msg) {
      if (msg.type === 'home_keeper/get_assets') return Promise.resolve({ assets: [asset] });
      if (msg.type === `home_keeper/${command}`) {
        sent.push(msg.updates ?? msg.asset);
        return Promise.resolve({ asset });
      }
      return base.callWS(msg);
    },
  };
  const { panel } = await mountPanel('/appliances', hass);
  panel._openEditAsset(asset);
  await waitFor(() => panel.shadowRoot.querySelector('#a-save'));
  if (command === 'add_asset') delete panel._assetEdit.asset.id;
  const parts = [wear('coat', 730, 'uses'), wear('zip', 730, 'days'), { ...wear('x'), name: ' ' }];
  panel._assetEdit.asset.parts = parts;
  panel.shadowRoot.querySelector('#a-save').click();
  await waitFor(() => sent.length);
  expect(sent[0].parts.map((x) => [x.name, x.replace_interval])).toEqual([
    ['coat', 250],
    ['zip', 730],
  ]);
});
