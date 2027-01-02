import { afterEach, beforeAll, describe, expect, it } from 'vitest';
import {
  definePanelStubs,
  emitChange,
  focusField,
  makeHass,
  mountPanel,
  stubLazyMarkdown,
  waitFor,
} from './panel-harness.js';
import { schemaFieldNames } from '../src/forms.ts';

/**
 * Typing in a form field must never rebuild the form.
 *
 * `_render()` replaces the panel's whole shadow tree, so a re-render triggered mid-edit
 * destroys the field being typed in and focus falls back to `<body>`. Home Assistant
 * then owns those keystrokes: its global shortcuts are registered on `window`
 * (tinykeys) and only stand down when the keydown target is a text input, so the rest
 * of the word gets eaten as hotkeys — `d` opens the device quick bar, `e` entities,
 * `c` commands, `a` Assist, `m` a my-link.
 *
 * The reported symptom (typing a task name popped up the device search, once Assist)
 * came from the *first* keystroke: the form seeds defaults the edit state doesn't carry
 * (an unset `sensor_mode` shows as 'usage'), so the "did the visible schema change?"
 * check compared 'usage' against `undefined` and re-rendered on the first unrelated
 * character. These tests pin the invariant from both directions — an unrelated edit
 * keeps the form node (and its focus), a real schema change still rebuilds it.
 */

beforeAll(definePanelStubs);

afterEach(() => {
  document.body.innerHTML = '';
});

/**
 * The `ha-form` inside `#hk-task-form` that offers *name*.
 *
 * The task form is rendered as one `ha-form` per section (Basics, Schedule, the
 * fields the schedule reveals, Placement, Completion) so a heading can sit between
 * two runs of fields. `#hk-task-form` is therefore the wrapper around them, not a
 * form: a `value-changed` dispatched at the wrapper reaches no listener, so these
 * tests must address the section that actually owns the field they are editing —
 * otherwise they pass without exercising anything.
 *
 * Cadence fields sit inside an unnamed `grid` container, so look one level down too.
 */
const sectionWith = (panel, name) =>
  [...(panel.shadowRoot?.querySelectorAll('#hk-task-form ha-form') ?? [])].find((f) =>
    (f.schema ?? []).some(
      (s) => s.name === name || (s.schema ?? []).some((child) => child.name === name),
    ),
  ) ?? null;

/** Wait until a section form offering *name* is on screen. */
const waitForSection = (panel, name) => waitFor(() => sectionWith(panel, name));

describe('typing in the task form must not rebuild it (HA hotkeys eat the keystrokes)', () => {
  it('keeps the form and its focused field alive through the first character of a new task name', async () => {
    const { panel, addBtn } = await mountPanel('/tasks', makeHass());
    addBtn.click();

    const form = await waitForSection(panel, 'name');
    expect(form, 'the new-task form should render').toBeTruthy();
    const input = focusField(form);

    // The very first character typed into the name field.
    emitChange(form, { name: 'D' });

    expect(
      sectionWith(panel, 'name'),
      'typing a name must not rebuild the form',
    ).toBe(form);
    expect(
      panel.shadowRoot.activeElement,
      'the field being typed in must keep focus — once it is gone, HA claims the keys',
    ).toBe(input);

    // And it stays put for the rest of the word ("Dishwasher" spells out `d`, `a`, `e`
    // — device quick bar, Assist, entity quick bar).
    for (const name of ['Di', 'Dis', 'Dish', 'Dishw', 'Dishwa', 'Dishwas']) {
      emitChange(form, { name });
    }
    expect(sectionWith(panel, 'name')).toBe(form);
    expect(panel.shadowRoot.activeElement).toBe(input);
    expect(form.data.name).toBe('Dishwas');
  });

  it('keeps the form alive while editing an existing task', async () => {
    const task = {
      id: 't1',
      name: 'Change filter',
      recurrence_type: 'floating',
      interval: 3,
      unit: 'months',
      enabled: true,
    };
    const { panel } = await mountPanel('/tasks', makeHass({ tasks: [task] }));

    // The same entry point the list/detail "Edit" button uses.
    panel._openEdit(task);

    const form = await waitForSection(panel, 'name');
    expect(form, 'the edit form should render').toBeTruthy();
    const input = focusField(form);

    emitChange(form, { name: 'Change filters' });

    expect(
      sectionWith(panel, 'name'),
      'renaming an existing task must not rebuild the form',
    ).toBe(form);
    expect(panel.shadowRoot.activeElement).toBe(input);
  });

  // Splitting the form into sections means an event carries only the section that
  // changed, so any handler that reads a field unconditionally sees `undefined` for
  // the fields in every *other* section. The cadence interval is the one that bites:
  // it is coerced with `Number(...) || 1`, so an unguarded read would silently reset
  // "every 3 months" to "every 1 month" on the first character typed into the name.
  it('leaves fields in other sections alone when one section changes', async () => {
    const task = {
      id: 't1',
      name: 'Change filter',
      recurrence_type: 'floating',
      interval: 3,
      unit: 'months',
      enabled: true,
    };
    const { panel } = await mountPanel('/tasks', makeHass({ tasks: [task] }));
    panel._openEdit(task);

    const basics = await waitForSection(panel, 'name');
    const cadence = sectionWith(panel, 'interval');
    expect(cadence, 'the cadence fields should be on screen').toBeTruthy();
    expect(cadence.data.interval).toBe(3);

    emitChange(basics, { name: 'Change filters' });

    expect(panel._edit.task.interval, 'typing a name must not reset the cadence').toBe(3);
    expect(panel._edit.task.unit).toBe('months');
    expect(panel._edit.task.name).toBe('Change filters');
  });

  // The bug this guards against: `ha-form` emits its whole `data` object on every
  // change, so seeding every section with the whole form had each one re-asserting a
  // snapshot of the others taken when it was built. Typing a name and then changing
  // the recurrence put the name back to empty, and the save created nothing.
  it('keeps what one section holds when another section changes', async () => {
    const { panel, addBtn } = await mountPanel('/tasks', makeHass());
    addBtn.click();

    const basics = await waitForSection(panel, 'name');
    // Each section is seeded with only its own fields, which is what makes an event
    // from one of them say nothing about the others.
    expect(Object.keys(basics.data).sort()).toEqual(['name', 'notes']);

    emitChange(basics, { name: 'Renew passport' });
    const kind = sectionWith(panel, 'recurrence_type');
    emitChange(kind, { recurrence_type: 'one-off' });

    expect(panel._edit.task.name, 'the typed name must survive the schema change').toBe(
      'Renew passport',
    );
    expect(panel._edit.task.recurrence_type).toBe('one-off');
    // …and the rebuilt form shows it, rather than an empty box over a set value.
    const rebuilt = await waitForSection(panel, 'name');
    expect(rebuilt.data.name).toBe('Renew passport');
  });

  it('still rebuilds the form when the recurrence type changes the visible fields', async () => {
    const { panel, addBtn } = await mountPanel('/tasks', makeHass());
    addBtn.click();

    const form = await waitForSection(panel, 'recurrence_type');
    expect(form.schema.map((f) => f.name)).toContain('recurrence_type');

    emitChange(form, { recurrence_type: 'sensor' });

    const rebuilt = await waitFor(() => {
      const f = sectionWith(panel, 'recurrence_type');
      return f && f !== form ? f : null;
    });
    expect(
      rebuilt,
      'switching recurrence type must rebuild the form (its fields change)',
    ).toBeTruthy();
    // The sensor binding is revealed *by* that choice, so it lands in the dependent
    // section below it rather than alongside the recurrence picker.
    expect(sectionWith(panel, 'sensor_entity_id')).toBeTruthy();
  });

  it('still rebuilds the form when the sensor mode changes the visible fields', async () => {
    const { panel, addBtn } = await mountPanel('/tasks', makeHass());
    addBtn.click();

    const kind = await waitForSection(panel, 'recurrence_type');
    emitChange(kind, { recurrence_type: 'sensor' });
    const form = await waitForSection(panel, 'sensor_mode');
    expect(form, 'sensor fields should be on screen').toBeTruthy();

    emitChange(form, { sensor_mode: 'threshold' });

    const rebuilt = await waitFor(() => {
      const f = sectionWith(panel, 'sensor_mode');
      return f && f !== form ? f : null;
    });
    expect(rebuilt, 'switching sensor mode must rebuild the form').toBeTruthy();
    expect(rebuilt.schema.map((f) => f.name)).toContain('sensor_value');
  });

  it('still rebuilds the form when a state binding swaps to a binary sensor', async () => {
    const { panel, addBtn } = await mountPanel('/tasks', makeHass());
    addBtn.click();

    const kind = await waitForSection(panel, 'recurrence_type');
    emitChange(kind, { recurrence_type: 'sensor' });
    let form = await waitForSection(panel, 'sensor_mode');
    emitChange(form, { sensor_mode: 'state' });
    form = await waitForSection(panel, 'sensor_state');
    expect(form, 'the state-mode fields should be on screen').toBeTruthy();
    // A list that accepts typed text, until the bound entity is a binary sensor.
    const stateField = (f) => f.schema.find((s) => s.name === 'sensor_state');
    expect(stateField(form).selector.select).toMatchObject({ custom_value: true, options: [] });

    // Picking a binary sensor swaps that control for an on/off picker, which is a
    // schema change like any other and must still rebuild the form.
    emitChange(form, { sensor_entity_id: 'binary_sensor.leak' });

    const rebuilt = await waitFor(() => {
      const f = sectionWith(panel, 'sensor_state');
      return f && f !== form ? f : null;
    });
    expect(rebuilt, 'binding a binary sensor must rebuild the form').toBeTruthy();
    expect(stateField(rebuilt).selector.select.options.map((o) => o.value)).toEqual(['on', 'off']);
  });
});

describe('"is not" starts from the present state', () => {
  it('fills the box in place, so the picker keeps the focus', async () => {
    const hass = makeHass();
    hass.states = { ...hass.states, 'sensor.printer': { state: 'ready', attributes: {} } };
    const { panel, addBtn } = await mountPanel('/tasks', hass);
    addBtn.click();
    emitChange(await waitForSection(panel, 'recurrence_type'), { recurrence_type: 'sensor' });
    emitChange(await waitForSection(panel, 'sensor_mode'), {
      sensor_entity_id: 'sensor.printer',
      sensor_mode: 'state',
    });
    const form = await waitForSection(panel, 'sensor_state_comparison');
    const input = focusField(form);

    emitChange(form, { sensor_state_comparison: '!=' });

    expect(sectionWith(panel, 'sensor_state')).toBe(form);
    expect(panel.shadowRoot.activeElement).toBe(input);
    expect(form.data.sensor_state).toBe('ready');
    expect(panel._edit.task.sensor_state).toBe('ready');
    expect(panel.shadowRoot.textContent).toContain('no longer ready');

    // The list has the present state, and a typed name becomes the raw state.
    const field = () => form.schema.find((f) => f.name === 'sensor_state');
    expect(field().selector.select.options).toMatchObject([{ value: 'ready', label: 'ready' }]);
    emitChange(form, { sensor_state: 'Ready' });
    expect(form.data.sensor_state).toBe('ready');
    expect(panel._edit.task.sensor_state).toBe('ready');
    expect(panel.shadowRoot.activeElement).toBe(input);
  });

  it('follows an entity that the user picks in another mode', async () => {
    const hass = makeHass();
    hass.states = {
      ...hass.states,
      'sensor.printer': { state: 'ready', attributes: {} },
      'sensor.washer': { state: 'idle', attributes: {} },
    };
    const { panel, addBtn } = await mountPanel('/tasks', hass);
    addBtn.click();
    emitChange(await waitForSection(panel, 'recurrence_type'), { recurrence_type: 'sensor' });
    emitChange(await waitForSection(panel, 'sensor_mode'), {
      sensor_entity_id: 'sensor.printer',
      sensor_mode: 'state',
    });
    emitChange(await waitForSection(panel, 'sensor_state_comparison'), {
      sensor_state_comparison: '!=',
    });
    emitChange(sectionWith(panel, 'sensor_mode'), { sensor_mode: 'usage' });
    emitChange(await waitForSection(panel, 'sensor_target'), { sensor_entity_id: 'sensor.washer' });
    emitChange(sectionWith(panel, 'sensor_mode'), { sensor_mode: 'state' });
    const form = await waitForSection(panel, 'sensor_state');
    expect(form.data.sensor_state_comparison).toBe('!=');
    expect(form.data.sensor_state).toBe('idle');
  });
});

describe('typing in the appliance form must not rebuild it', () => {
  it('keeps the identity form and its focused field alive through the first character', async () => {
    const { panel, addBtn } = await mountPanel('/appliances', makeHass());
    addBtn.click();

    const form = await waitFor(() => panel.shadowRoot?.querySelector('#hk-asset-form ha-form'));
    expect(form, 'the new-appliance form should render').toBeTruthy();
    const input = focusField(form);

    emitChange(form, { name: 'D' });

    expect(
      panel.shadowRoot.querySelector('#hk-asset-form ha-form'),
      'typing a name must not rebuild the appliance form',
    ).toBe(form);
    expect(panel.shadowRoot.activeElement).toBe(input);
  });
});

describe('a late ha-markdown upgrade must not rebuild an open form', () => {
  /**
   * `ha-markdown` is one of HA's lazily-registered elements: the panel asks for it on
   * every render until it arrives, then re-renders so notes upgrade from the escaped
   * text fallback to real Markdown. That resolution is asynchronous, so it can land
   * while a form is open — the intermittent version of the same bug (a couple of
   * characters into a task name, the panel rebuilds and the next letter opens Assist).
   *
   * The positive control — that the upgrade *does* repaint when nothing is being edited
   * — lives in `markdown-upgrade.test.js`: a custom element cannot be un-registered, so
   * it needs a file whose registry has never seen `ha-markdown`.
   */
  it('holds the upgrade while a task form is open', async () => {
    const registerMarkdown = stubLazyMarkdown();
    const { panel, addBtn } = await mountPanel('/tasks', makeHass());
    addBtn.click();

    const form = await waitForSection(panel, 'name');
    const input = focusField(form);
    emitChange(form, { name: 'Da' });

    // HA's Lovelace chunk lands now, mid-word.
    registerMarkdown();
    await waitFor(() => customElements.get('ha-markdown'));
    // Give the pending ensureMarkdown() callbacks a turn.
    await new Promise((r) => setTimeout(r, 50));

    expect(
      sectionWith(panel, 'name'),
      'a background Markdown upgrade must not rebuild the form being typed in',
    ).toBe(form);
    expect(panel.shadowRoot.activeElement).toBe(input);
  });
});

describe('typing into a part must not rebuild the appliance form (issue #296)', () => {
  /**
   * The reported bug: the first digit into an empty Stock box flipped "this part
   * tracks stock", which rebuilt the whole drawer — the box being typed in was
   * destroyed, the sheet scrolled back to the top, and on iOS the keyboard closed.
   * Each part is now two forms: the base one never changes shape, and only the
   * dependent one (the fields a value reveals) has its schema swapped, in place.
   */
  const heater = {
    id: 'a1',
    kind: 'virtual',
    name: 'Water heater',
    parts: [
      { id: 'p1', name: 'T&P relief valve', type: 'wear', replace_interval: 36, replace_unit: 'months' },
      { id: 'p2', name: 'Sediment pre-filter', type: 'consumable', stock: 4, reorder_at: 1 },
    ],
  };
  const partForms = (panel, idx) => [
    ...(panel.shadowRoot?.querySelectorAll(`#hk-asset-form .hk-part[data-idx="${idx}"] ha-form`) ?? []),
  ];
  const baseOf = (panel, idx) =>
    partForms(panel, idx).find((f) => schemaFieldNames(f.schema).includes('stock')) ?? null;
  const depOf = (panel, idx) => partForms(panel, idx).find((f) => f !== baseOf(panel, idx)) ?? null;
  const names = (form) => schemaFieldNames(form.schema);

  async function openHeater() {
    const { panel } = await mountPanel('/appliances/a1', makeHass({ assets: [heater] }));
    // The Parts tab's Edit on the valve: the drawer opens with that part expanded.
    const edit = await waitFor(() => panel.shadowRoot?.querySelector('#part-edit-0'));
    edit.click();
    const base = await waitFor(() => baseOf(panel, 0));
    expect(base, 'the parts editor should render').toBeTruthy();
    return { panel, base };
  }

  it('keeps the base form and its focused field alive through the first digit into an empty Stock', async () => {
    const { panel, base } = await openHeater();
    const dep = depOf(panel, 0);
    expect(names(dep)).not.toContain('consume_quantity');
    const input = focusField(base);

    emitChange(base, { stock: 3 });

    expect(baseOf(panel, 0), 'starting to track stock must not rebuild the form').toBe(base);
    expect(panel.shadowRoot.activeElement).toBe(input);
    // The per-completion amount appears in the dependent form, in place.
    expect(depOf(panel, 0), 'the dependent form is swapped, not rebuilt').toBe(dep);
    expect(names(dep)).toContain('consume_quantity');
    expect(panel._assetEdit.asset.parts[0].stock).toBe(3);

    // Clearing it again is the same gate in the other direction.
    emitChange(base, { stock: '' });
    expect(baseOf(panel, 0)).toBe(base);
    expect(panel.shadowRoot.activeElement).toBe(input);
    expect(names(dep)).not.toContain('consume_quantity');
    expect(panel._assetEdit.asset.parts[0].stock).toBeNull();
  });

  it('reveals auto-buy, then the restock quantity, without leaving the dependent form', async () => {
    const { panel, base } = await openHeater();
    const dep = depOf(panel, 0);
    const input = focusField(base);

    emitChange(base, { reorder_at: 1 });
    expect(baseOf(panel, 0)).toBe(base);
    expect(panel.shadowRoot.activeElement).toBe(input);
    expect(names(dep)).toContain('create_buy_task');
    expect(names(dep)).not.toContain('restock_quantity');

    emitChange(dep, { create_buy_task: true });
    expect(depOf(panel, 0), 'toggling auto-buy swaps the dependent schema in place').toBe(dep);
    expect(names(dep)).toContain('restock_quantity');
    expect(panel._assetEdit.asset.parts[0].create_buy_task).toBe(true);
    expect(baseOf(panel, 0)).toBe(base);
  });

  it('turns the scan switch off on screen when the tag is cleared', async () => {
    // Found in review: the part saved the flag off, but the switch still showed on.
    heater.parts[0] = { ...heater.parts[0], tag_id: 'kitchen', require_tag_scan: true };
    try {
      const { panel } = await openHeater();
      const dep = depOf(panel, 0);
      expect(dep.data.part_require_tag_scan).toBe(true);
      // Fire the event as ha-form does: it does not set its own `data`.
      dep.dispatchEvent(
        new CustomEvent('value-changed', { detail: { value: { ...dep.data, part_tag_id: '' } } }),
      );
      expect(panel._assetEdit.asset.parts[0].require_tag_scan).toBe(false);
      expect(dep.data.part_require_tag_scan).toBe(false);
      expect(dep.data.part_tag_id).toBeUndefined();
    } finally {
      delete heater.parts[0].tag_id;
      delete heater.parts[0].require_tag_scan;
    }
  });

  it('swaps the wear fields when the type changes, base form untouched', async () => {
    const { panel, base } = await openHeater();
    const dep = depOf(panel, 0);
    expect(names(dep)).toContain('replace_interval');
    const input = focusField(base);

    emitChange(base, { type: 'consumable' });

    expect(baseOf(panel, 0)).toBe(base);
    expect(panel.shadowRoot.activeElement).toBe(input);
    expect(names(dep)).not.toContain('replace_interval');
    expect(panel._assetEdit.asset.parts[0].replace_interval).toBeNull();
  });

  it('leaves the other form\'s fields alone when one form changes', async () => {
    const { panel } = await openHeater();
    // Open the filter (second part) and type its name; its stock must survive.
    const second = panel.shadowRoot.querySelector('#hk-asset-form .hk-part[data-idx="1"]');
    second.open = true;
    const base = baseOf(panel, 1);
    emitChange(base, { part_name: 'Sediment filter' });
    expect(panel._assetEdit.asset.parts[1]).toMatchObject({
      name: 'Sediment filter',
      stock: 4,
      reorder_at: 1,
    });
    // ...and the collapsed row's summary followed the typing.
    expect(second.querySelector('.hk-part-acc-name').textContent).toBe('Sediment filter');
  });

  it('keeps a custom field\'s label alive when its type changes', async () => {
    const asset = { id: 'a2', kind: 'virtual', name: 'Fridge', metadata: [{ type: 'text', label: 'Serial', value: '' }] };
    const { panel } = await mountPanel('/appliances/a2', makeHass({ assets: [asset] }));
    (await waitFor(() => panel.shadowRoot?.querySelector('.d-edit'))).click();
    const forms = await waitFor(() => {
      const all = [...(panel.shadowRoot?.querySelectorAll('#hk-asset-form .hk-entry ha-form') ?? [])];
      return all.length ? all : null;
    });
    const base = forms.find((f) => schemaFieldNames(f.schema).includes('label'));
    const dep = forms.find((f) => schemaFieldNames(f.schema).includes('value'));
    const input = focusField(base);

    emitChange(base, { type: 'date', label: 'Serial' });

    expect(panel.shadowRoot.contains(base)).toBe(true);
    expect(panel.shadowRoot.activeElement).toBe(input);
    expect(schemaFieldNames(dep.schema)).toEqual(['value', 'track']);
    expect(panel._assetEdit.asset.metadata[0].type).toBe('date');
  });
});
