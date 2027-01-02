import * as fc from 'fast-check';
import { describe, expect, it } from 'vitest';
import {
  backstopEnabled,
  buildTaskPayload,
  formRecurrenceSummary,
  applyStateEdit,
  knownStates,
  presentStateFill,
  rawState,
  sensorHintText,
  taskFormData,
  taskSchema,
} from '../src/forms.ts';
import { recurrenceSummary } from '../src/utils.ts';
// The locale is the source of truth for a label, so the assertions below compare
// against it rather than restating English that a translation pass could change.
import { t } from '../src/i18n.ts';

describe('task form — sensor-based tasks', () => {
  it('offers sensor as a recurrence type', () => {
    const rec = taskSchema({ recurrence_type: 'floating' }).find(
      (f) => f.name === 'recurrence_type',
    );
    const values = rec.selector.select.options.map((o) => o.value);
    expect(values).toContain('sensor');
  });

  it('shows usage fields (entity, mode, target) and hides cadence', () => {
    const names = taskSchema({ recurrence_type: 'sensor' }).map((f) => f.name);
    expect(names).toContain('sensor_entity_id');
    expect(names).toContain('sensor_mode');
    expect(names).toContain('sensor_target');
    // No clock cadence grid for a sensor task.
    expect(names).not.toContain('interval');
    expect(names).not.toContain('anchor');
  });

  it('shows threshold fields when the live mode is threshold', () => {
    const names = taskSchema({
      recurrence_type: 'sensor',
      sensor_mode: 'threshold',
    }).map((f) => f.name);
    expect(names).toContain('sensor_comparison');
    expect(names).toContain('sensor_value');
    expect(names).toContain('sensor_for');
    expect(names).not.toContain('sensor_target');
  });

  it('flattens an existing usage binding into form fields', () => {
    const data = taskFormData({
      recurrence_type: 'sensor',
      sensor: { entity_id: 'sensor.odo', mode: 'usage', target: 15000, baseline: 100 },
    });
    expect(data.sensor_entity_id).toBe('sensor.odo');
    expect(data.sensor_mode).toBe('usage');
    expect(data.sensor_target).toBe(15000);
  });

  it('reflects the live flat sensor_mode (not just a loaded binding)', () => {
    // Regression: while editing, the form state holds flat sensor_* fields; the mode
    // dropdown must show the live value so the matching fields render.
    const data = taskFormData({ recurrence_type: 'sensor', sensor_mode: 'threshold' });
    expect(data.sensor_mode).toBe('threshold');
  });

  it('assembles a usage payload from flat fields', () => {
    const payload = buildTaskPayload({
      name: 'Oil change',
      recurrence_type: 'sensor',
      sensor_entity_id: 'sensor.odo',
      sensor_mode: 'usage',
      sensor_target: '15000',
    });
    expect(payload.recurrence_type).toBe('sensor');
    expect(payload.sensor).toEqual({
      entity_id: 'sensor.odo',
      mode: 'usage',
      target: 15000,
    });
    // No clock cadence leaks into a sensor payload.
    expect(payload.interval).toBeUndefined();
  });

  it('assembles a threshold payload with an optional hold', () => {
    const payload = buildTaskPayload({
      name: 'Filter',
      recurrence_type: 'sensor',
      sensor_entity_id: 'sensor.airflow',
      sensor_mode: 'threshold',
      sensor_comparison: '<',
      sensor_value: '60',
      sensor_for: '120',
      sensor_attribute: '',
    });
    expect(payload.sensor).toEqual({
      entity_id: 'sensor.airflow',
      mode: 'threshold',
      comparison: '<',
      value: 60,
      for_seconds: 120,
    });
  });

  it('omits a zero hold and a blank attribute from a threshold payload', () => {
    const payload = buildTaskPayload({
      name: 'Filter',
      recurrence_type: 'sensor',
      sensor_entity_id: 'sensor.airflow',
      sensor_mode: 'threshold',
      sensor_comparison: '>=',
      sensor_value: '90',
      sensor_for: '0',
    });
    expect(payload.sensor.for_seconds).toBeUndefined();
    expect(payload.sensor.attribute).toBeUndefined();
  });

  it('summarises sensor tasks for the list/detail views', () => {
    expect(
      recurrenceSummary({
        recurrence_type: 'sensor',
        sensor: { entity_id: 'sensor.odo', mode: 'usage', target: 15000 },
      }),
    ).toContain('15000');
    const thr = recurrenceSummary({
      recurrence_type: 'sensor',
      sensor: { entity_id: 'sensor.h', mode: 'threshold', comparison: '>', value: 90 },
    });
    expect(thr).toContain('>');
    expect(thr).toContain('90');
  });
});

describe('sensorHintText — live "when is it due" primer', () => {
  it('spells out the next due point from the current reading (baseline anchor)', () => {
    const hint = sensorHintText(
      { recurrence_type: 'sensor', sensor_mode: 'usage', sensor_target: 100 },
      { reading: 660, unit: 'h' },
    );
    // reads 660 -> due at 660 + 100 = 760, then every 100.
    expect(hint).toContain('660 h');
    expect(hint).toContain('760 h');
    expect(hint).toContain('100 h');
  });

  it('handles a missing unit gracefully', () => {
    const hint = sensorHintText(
      { recurrence_type: 'sensor', sensor_mode: 'usage', sensor_target: 100 },
      { reading: 660 },
    );
    expect(hint).toContain('660');
    expect(hint).toContain('760');
    expect(hint).not.toContain('undefined');
  });

  it('falls back to a static explanation when the reading is unavailable', () => {
    const hint = sensorHintText(
      { recurrence_type: 'sensor', sensor_mode: 'usage', sensor_target: 100 },
      {},
    );
    expect(hint).toContain('100');
    expect(hint).not.toContain('undefined');
    // No concrete "reads N now" claim without a live value.
    expect(hint).not.toMatch(/reads\s+\d/);
  });

  it('reads a loaded binding when no flat edit state is present', () => {
    const hint = sensorHintText(
      { recurrence_type: 'sensor', sensor: { mode: 'usage', target: 500, entity_id: 'sensor.x' } },
      { reading: 20, unit: 'h' },
    );
    expect(hint).toContain('520 h');
  });

  it('describes the threshold comparison in plain symbols', () => {
    const hint = sensorHintText(
      {
        recurrence_type: 'sensor',
        sensor_mode: 'threshold',
        sensor_comparison: '>=',
        sensor_value: 90,
      },
      { unit: '%' },
    );
    expect(hint).toContain('≥');
    expect(hint).toContain('90 %');
  });

  it('mentions the hold time when a threshold sets one', () => {
    const hint = sensorHintText({
      recurrence_type: 'sensor',
      sensor_mode: 'threshold',
      sensor_comparison: '<',
      sensor_value: 10,
      sensor_for: 300,
    });
    expect(hint).toContain('300');
  });

  it('returns empty until enough is entered to be useful', () => {
    expect(sensorHintText({ recurrence_type: 'sensor', sensor_mode: 'usage' }, { reading: 5 })).toBe(
      '',
    );
    expect(
      sensorHintText({ recurrence_type: 'sensor', sensor_mode: 'threshold' }, {}),
    ).toBe('');
  });
});

describe('usage tasks with a time backstop', () => {
  const backstopTask = {
    recurrence_type: 'sensor',
    sensor_mode: 'usage',
    sensor_entity_id: 'sensor.printer_hours',
    sensor_target: 300,
    sensor_unit: 'h',
    sensor_backstop_on: true,
    sensor_also_every: 6,
    sensor_also_unit: 'months',
    sensor_combinator: 'any',
  };

  it('offers the unit label and backstop fields in usage mode only', () => {
    const usage = taskSchema({ recurrence_type: 'sensor' }).map((f) => f.name);
    expect(usage).toContain('sensor_unit');
    // The switch is always offered; its three fields only once it's on.
    expect(usage).toContain('sensor_backstop_on');
    expect(usage).not.toContain('sensor_also_every');
    const withBackstop = taskSchema(backstopTask).map((f) => f.name);
    expect(withBackstop).toContain('sensor_also_every');
    expect(withBackstop).toContain('sensor_also_unit');
    expect(withBackstop).toContain('sensor_combinator');
    const threshold = taskSchema({
      recurrence_type: 'sensor',
      sensor_mode: 'threshold',
    }).map((f) => f.name);
    expect(threshold).not.toContain('sensor_backstop_on');
    expect(threshold).not.toContain('sensor_also_every');
    expect(threshold).not.toContain('sensor_unit');
  });

  it('assembles the backstop into the payload', () => {
    const { sensor } = buildTaskPayload(backstopTask);
    expect(sensor).toEqual({
      entity_id: 'sensor.printer_hours',
      mode: 'usage',
      target: 300,
      unit: 'h',
      also_every: { interval: 6, unit: 'months' },
      combinator: 'any',
    });
  });

  it('treats a zero interval as "no backstop"', () => {
    const { sensor } = buildTaskPayload({ ...backstopTask, sensor_also_every: 0 });
    expect(sensor.also_every).toBeUndefined();
    expect(sensor.combinator).toBeUndefined();
  });

  it('drops the backstop when its switch is off, whatever the interval says', () => {
    // The stale interval survives in the edit state after the switch is flipped off
    // (the field is only hidden, not cleared), so the switch has to be authoritative
    // or turning it off would save a backstop anyway.
    const { sensor } = buildTaskPayload({ ...backstopTask, sensor_backstop_on: false });
    expect(sensor.also_every).toBeUndefined();
    expect(sensor.combinator).toBeUndefined();
    expect(sensor.target).toBe(300);
  });

  it('infers the switch from a loaded task that already has a backstop', () => {
    const loaded = {
      recurrence_type: 'sensor',
      sensor: {
        entity_id: 'sensor.printer_hours',
        mode: 'usage',
        target: 300,
        also_every: { interval: 6, unit: 'months' },
        combinator: 'any',
      },
    };
    expect(backstopEnabled(loaded)).toBe(true);
    expect(taskFormData(loaded).sensor_backstop_on).toBe(true);
    expect(taskSchema(loaded).map((f) => f.name)).toContain('sensor_also_every');
    // ...and a pure meter opens with the switch off and the fields hidden.
    const meter = { recurrence_type: 'sensor', sensor: { entity_id: 'x', mode: 'usage', target: 300 } };
    expect(backstopEnabled(meter)).toBe(false);
    expect(taskFormData(meter).sensor_backstop_on).toBe(false);
    expect(taskSchema(meter).map((f) => f.name)).not.toContain('sensor_also_every');
  });

  // The migration risk in one test: a task stored before the switch existed must open
  // and re-save byte-identically if nobody touches it. Load -> form -> payload is the
  // exact path an "open the edit form, change the name, save" edit takes, and it is
  // where a wrong default silently rewrites someone's schedule.
  it.each([
    [
      'a task with a backstop',
      {
        entity_id: 'sensor.printer_hours',
        mode: 'usage',
        target: 300,
        unit: 'h',
        also_every: { interval: 6, unit: 'months' },
        combinator: 'all',
      },
    ],
    [
      'a pure meter with no backstop',
      { entity_id: 'sensor.printer_hours', mode: 'usage', target: 300, unit: 'h' },
    ],
  ])('round-trips %s through the form untouched', (_label, sensor) => {
    const stored = { id: 't1', name: 'Service', recurrence_type: 'sensor', sensor };
    // taskFormData is what the form is seeded with; buildTaskPayload is what Save sends.
    const reopened = { ...stored, ...taskFormData(stored) };
    expect(buildTaskPayload(reopened).sensor).toEqual(sensor);
  });

  it('stops saving the backstop once the switch is turned off', () => {
    // Turning the switch off only hides the interval, so the stale value is still in
    // the edit state. Reading it instead of the switch would re-save the backstop the
    // user just removed — the whole reason the switch is authoritative.
    const stored = {
      id: 't1',
      recurrence_type: 'sensor',
      sensor: {
        entity_id: 'sensor.printer_hours',
        mode: 'usage',
        target: 300,
        also_every: { interval: 6, unit: 'months' },
        combinator: 'any',
      },
    };
    const edited = { ...stored, ...taskFormData(stored), sensor_backstop_on: false };
    expect(edited.sensor_also_every).toBe(6); // the stale interval really is still there
    const { sensor } = buildTaskPayload(edited);
    expect(sensor.also_every).toBeUndefined();
    expect(sensor.combinator).toBeUndefined();
    expect(sensor.target).toBe(300);
  });

  it('seeds a usable interval rather than zero for a fresh form', () => {
    // Switching the backstop on must not reveal three fields that describe nothing.
    expect(taskFormData({ recurrence_type: 'sensor' }).sensor_also_every).toBeGreaterThan(0);
  });

  it('flattens a loaded backstop binding back into form fields', () => {
    const data = taskFormData({
      recurrence_type: 'sensor',
      sensor: {
        entity_id: 'sensor.printer_hours',
        mode: 'usage',
        target: 300,
        unit: 'h',
        also_every: { interval: 6, unit: 'months' },
        combinator: 'all',
      },
    });
    expect(data.sensor_unit).toBe('h');
    expect(data.sensor_also_every).toBe(6);
    expect(data.sensor_also_unit).toBe('months');
    expect(data.sensor_combinator).toBe('all');
  });

  it('summarises "every N units of use, or every M months"', () => {
    const summary = recurrenceSummary({
      recurrence_type: 'sensor',
      sensor: {
        entity_id: 'sensor.printer_hours',
        mode: 'usage',
        target: 300,
        unit: 'h',
        also_every: { interval: 6, unit: 'months' },
        combinator: 'any',
      },
    });
    expect(summary).toContain('300 h');
    expect(summary).toContain('6 months');
    expect(summary).toContain('or');
  });

  it('summarises the "both must be met" variant differently', () => {
    const summary = recurrenceSummary({
      recurrence_type: 'sensor',
      sensor: {
        entity_id: 'sensor.engine_hours',
        mode: 'usage',
        target: 100,
        also_every: { interval: 1, unit: 'months' },
        combinator: 'all',
      },
    });
    expect(summary).toContain('and every 1 month');
  });

  it('extends the live hint with the backstop clause', () => {
    const hint = sensorHintText(backstopTask, { reading: 660, unit: 'h' });
    expect(hint).toContain('960');
    expect(hint).toContain('6 months');
    expect(hint).toContain('whichever comes first');
  });

  it('leaves the hint alone when there is no backstop', () => {
    const hint = sensorHintText(
      { ...backstopTask, sensor_also_every: 0 },
      { reading: 660, unit: 'h' },
    );
    expect(hint).not.toContain('whichever comes first');
  });
});

describe('formRecurrenceSummary — the rule shown above the submit button', () => {
  it('reads the same as the saved task will, for a metered rule with a backstop', () => {
    const form = {
      recurrence_type: 'sensor',
      sensor_mode: 'usage',
      sensor_entity_id: 'sensor.printer_hours',
      sensor_target: 100,
      sensor_unit: 'h',
      sensor_backstop_on: true,
      sensor_also_every: 1,
      sensor_also_unit: 'months',
      sensor_combinator: 'any',
    };
    // The whole point of building the preview from buildTaskPayload: what the form
    // promises and what the card later says are the same sentence, not two
    // formatters that agree today and drift tomorrow.
    expect(formRecurrenceSummary(form)).toBe(recurrenceSummary(buildTaskPayload(form)));
    expect(formRecurrenceSummary(form)).toBe('Every 100 h of use, or every 1 month');
  });

  it('says "and" for the both-must-be-met combinator', () => {
    const summary = formRecurrenceSummary({
      recurrence_type: 'sensor',
      sensor_mode: 'usage',
      sensor_entity_id: 'sensor.generator_hours',
      sensor_target: 200,
      sensor_unit: 'h',
      sensor_backstop_on: true,
      sensor_also_every: 6,
      sensor_also_unit: 'months',
      sensor_combinator: 'all',
    });
    expect(summary).toBe('Every 200 h of use, and every 6 months');
  });

  it('drops the backstop clause when the interval is blank or zero', () => {
    const summary = formRecurrenceSummary({
      recurrence_type: 'sensor',
      sensor_mode: 'usage',
      sensor_entity_id: 'sensor.printer_hours',
      sensor_target: 100,
      sensor_unit: 'h',
      sensor_backstop_on: true,
      sensor_also_every: 0,
    });
    expect(summary).toBe('Every 100 h of use');
  });

  // #262: these read "every 3 months…" while the sensor case two tests up read
  // "Every 100 h of use" — the same drift the issue reported, sitting in one describe
  // block. Both are the first words of the same line on screen, so both are sentence
  // case now.
  it('covers the clock-based kinds too, not just sensor tasks', () => {
    expect(formRecurrenceSummary({ recurrence_type: 'floating', interval: 3, unit: 'months' })).toBe(
      'Every 3 months after completion',
    );
    // A new fixed task anchors at now, so the test fixes the anchor: Tuesday.
    expect(
      formRecurrenceSummary({
        recurrence_type: 'fixed',
        interval: 2,
        freq: 'WEEKLY',
        anchor: '2026-10-06T07:00:00',
      }),
    ).toBe('Every 2 weeks on Tuesday');
    // A triggered task is the trap here: buildTaskPayload drops recurrence_type for
    // that kind, so a naive preview reads "every day" instead of "Monitored".
    expect(formRecurrenceSummary({ recurrence_type: 'triggered' })).toBe('Monitored');
  });

  it('says nothing until a recurrence type is chosen', () => {
    expect(formRecurrenceSummary({})).toBe('');
    expect(formRecurrenceSummary({ name: 'Half-typed' })).toBe('');
  });

  it('stays quiet rather than throwing on half-entered input', () => {
    // A user mid-type has blank numbers everywhere; the strip hides, it never errors.
    expect(() =>
      formRecurrenceSummary({
        recurrence_type: 'sensor',
        sensor_mode: 'usage',
        sensor_target: '',
        sensor_also_every: '',
      }),
    ).not.toThrow();
  });
});

describe('state mode — binary sensors', () => {
  it('offers state alongside usage, threshold, availability and template', () => {
    const mode = taskSchema({ recurrence_type: 'sensor' }).find((f) => f.name === 'sensor_mode');
    // Order matters, not just membership: `template` goes last so a user who wants
    // one of the four plain modes does not have to read past Jinja to find it.
    expect(mode.selector.select.options.map((o) => o.value)).toEqual([
      'usage',
      'threshold',
      'state',
      'availability',
      'template',
    ]);
  });

  it('shows the state fields and hides both other modes', () => {
    const names = taskSchema({ recurrence_type: 'sensor', sensor_mode: 'state' }).map(
      (f) => f.name,
    );
    expect(names).toContain('sensor_state');
    expect(names).toContain('sensor_for');
    expect(names).toContain('sensor_clear_on_recover');
    // Neither the meter's target nor the threshold's comparison belongs here.
    expect(names).not.toContain('sensor_target');
    expect(names).not.toContain('sensor_comparison');
    expect(names).not.toContain('sensor_value');
  });

  it('offers on/off as a picker for a binary sensor', () => {
    const field = taskSchema({
      recurrence_type: 'sensor',
      sensor_mode: 'state',
      sensor_entity_id: 'binary_sensor.rosie_water_tank_low',
    }).find((f) => f.name === 'sensor_state');
    expect(field.selector.select.options.map((o) => o.value)).toEqual(['on', 'off']);
  });

  it('accepts a typed state for a non-binary entity', () => {
    // `vacuum.x === 'docked'` has to stay reachable, so the picker can't be forced.
    const field = taskSchema({
      recurrence_type: 'sensor',
      sensor_mode: 'state',
      sensor_entity_id: 'vacuum.rosie',
    }).find((f) => f.name === 'sensor_state');
    expect(field.selector.select).toMatchObject({ custom_value: true, options: [] });
  });

  it('accepts a typed value for an attribute of a binary sensor', () => {
    // The attribute's value is what gets compared, and that is arbitrary even on a
    // binary sensor — so on/off would be the wrong pair to offer.
    const field = taskSchema({
      recurrence_type: 'sensor',
      sensor_mode: 'state',
      sensor_entity_id: 'binary_sensor.rosie_water_tank_low',
      sensor_attribute: 'level',
    }).find((f) => f.name === 'sensor_state');
    expect(field.selector.select).toMatchObject({ custom_value: true, options: [] });
  });

  it('treats a whitespace-only attribute as no attribute at all', () => {
    // Otherwise a stray space in the field would silently demote the on/off picker
    // to free text, for a binding that still reads the entity's own state.
    const field = taskSchema({
      recurrence_type: 'sensor',
      sensor_mode: 'state',
      sensor_entity_id: 'binary_sensor.rosie_water_tank_low',
      sensor_attribute: '   ',
    }).find((f) => f.name === 'sensor_state');
    expect(field.selector.select).toBeDefined();
  });

  it('picks the control from a loaded binding, not just live edit state', () => {
    const field = taskSchema({
      recurrence_type: 'sensor',
      sensor: { entity_id: 'binary_sensor.x', mode: 'state', state: 'on' },
    }).find((f) => f.name === 'sensor_state');
    expect(field.selector.select.options.map((o) => o.value)).toEqual(['on', 'off']);
  });

  it('assembles a state payload', () => {
    const payload = buildTaskPayload({
      name: 'Fill the water tank',
      recurrence_type: 'sensor',
      sensor_entity_id: 'binary_sensor.rosie_water_tank_low',
      sensor_mode: 'state',
      sensor_state: 'on',
      sensor_for: '60',
    });
    expect(payload.sensor).toEqual({
      entity_id: 'binary_sensor.rosie_water_tank_low',
      mode: 'state',
      state: 'on',
      for_seconds: 60,
    });
  });

  it('never sends the other modes’ fields, even if they linger in edit state', () => {
    // Switching usage -> state leaves `sensor_target` in the live form state; sending
    // it would be rejected by the backend as a usage-only field.
    const payload = buildTaskPayload({
      name: 'T',
      recurrence_type: 'sensor',
      sensor_entity_id: 'binary_sensor.x',
      sensor_mode: 'state',
      sensor_state: 'on',
      sensor_target: '300',
      sensor_unit: 'h',
      sensor_comparison: '>=',
      sensor_value: '90',
    });
    expect(payload.sensor).toEqual({
      entity_id: 'binary_sensor.x',
      mode: 'state',
      state: 'on',
    });
  });

  it('trims the state and omits a zero hold', () => {
    const payload = buildTaskPayload({
      name: 'T',
      recurrence_type: 'sensor',
      sensor_entity_id: 'vacuum.rosie',
      sensor_mode: 'state',
      sensor_state: '  docked  ',
      sensor_for: '0',
    });
    expect(payload.sensor.state).toBe('docked');
    expect(payload.sensor.for_seconds).toBeUndefined();
  });

  it('carries clear_on_recover only when switched on', () => {
    const base = {
      name: 'T',
      recurrence_type: 'sensor',
      sensor_entity_id: 'binary_sensor.x',
      sensor_mode: 'state',
      sensor_state: 'on',
    };
    expect(buildTaskPayload(base).sensor.clear_on_recover).toBeUndefined();
    expect(buildTaskPayload({ ...base, sensor_clear_on_recover: false }).sensor.clear_on_recover)
      .toBeUndefined();
    expect(buildTaskPayload({ ...base, sensor_clear_on_recover: true }).sensor.clear_on_recover)
      .toBe(true);
  });

  it('offers clear_on_recover on threshold tasks too', () => {
    const names = taskSchema({ recurrence_type: 'sensor', sensor_mode: 'threshold' }).map(
      (f) => f.name,
    );
    expect(names).toContain('sensor_clear_on_recover');
    const payload = buildTaskPayload({
      name: 'T',
      recurrence_type: 'sensor',
      sensor_entity_id: 'sensor.airflow',
      sensor_mode: 'threshold',
      sensor_comparison: '<',
      sensor_value: '60',
      sensor_clear_on_recover: true,
    });
    expect(payload.sensor.clear_on_recover).toBe(true);
  });

  it('flattens a loaded state binding back into form fields', () => {
    const data = taskFormData({
      recurrence_type: 'sensor',
      sensor: {
        entity_id: 'binary_sensor.x',
        mode: 'state',
        state: 'off',
        for_seconds: 30,
        clear_on_recover: true,
      },
    });
    expect(data.sensor_mode).toBe('state');
    expect(data.sensor_state).toBe('off');
    expect(data.sensor_for).toBe(30);
    expect(data.sensor_clear_on_recover).toBe(true);
  });

  it('seeds a fresh form with "on", the state that means "something needs doing"', () => {
    expect(taskFormData({ recurrence_type: 'sensor' }).sensor_state).toBe('on');
    // ...and with self-clearing OFF: a task you have to go and do must wait for you
    // unless you ask otherwise.
    expect(taskFormData({ recurrence_type: 'sensor' }).sensor_clear_on_recover).toBe(false);
  });

  it('summarises a state task by the state it waits for', () => {
    expect(
      recurrenceSummary({
        recurrence_type: 'sensor',
        sensor: { entity_id: 'binary_sensor.x', mode: 'state', state: 'on' },
      }),
    ).toContain('on');
  });

  it('describes the rule in the live hint', () => {
    const hint = sensorHintText({
      recurrence_type: 'sensor',
      sensor_mode: 'state',
      sensor_state: 'on',
    });
    expect(hint).toContain('on');
    expect(hint).not.toBe('');
  });

  it('mentions the hold time when the state sets one', () => {
    const base = { recurrence_type: 'sensor', sensor_mode: 'state', sensor_state: 'on' };
    expect(sensorHintText({ ...base, sensor_for: 600 })).toContain('600');
    // A zero hold is "no hold", not "for 0 seconds" — the two wordings are different
    // strings and a reader would notice the difference.
    const noHold = sensorHintText({ ...base, sensor_for: 0 });
    expect(noHold).not.toContain('0');
    expect(noHold).not.toBe(sensorHintText({ ...base, sensor_for: 600 }));
  });

  it('says the plain threshold wording when the hold is zero', () => {
    const base = {
      recurrence_type: 'sensor',
      sensor_mode: 'threshold',
      sensor_comparison: '>',
      sensor_value: 90,
    };
    const noHold = sensorHintText({ ...base, sensor_for: 0 });
    const held = sensorHintText({ ...base, sensor_for: 300 });
    expect(held).toContain('300');
    expect(noHold).not.toBe(held);
  });

  it('adds the self-clearing clause when clear_on_recover is on', () => {
    const plain = sensorHintText({
      recurrence_type: 'sensor',
      sensor_mode: 'state',
      sensor_state: 'on',
    });
    const clearing = sensorHintText({
      recurrence_type: 'sensor',
      sensor_mode: 'state',
      sensor_state: 'on',
      sensor_clear_on_recover: true,
    });
    expect(clearing.startsWith(plain)).toBe(true);
    expect(clearing.length).toBeGreaterThan(plain.length);
  });

  it('adds the same clause to a threshold hint', () => {
    const clearing = sensorHintText({
      recurrence_type: 'sensor',
      sensor_mode: 'threshold',
      sensor_comparison: '>',
      sensor_value: 90,
      sensor_clear_on_recover: true,
    });
    const plain = sensorHintText({
      recurrence_type: 'sensor',
      sensor_mode: 'threshold',
      sensor_comparison: '>',
      sensor_value: 90,
    });
    expect(clearing.startsWith(plain)).toBe(true);
  });

  it('offers "is" and "is not" before the state, with "is" as the default', () => {
    const schema = taskSchema({ recurrence_type: 'sensor', sensor_mode: 'state' });
    const names = schema.map((f) => f.name);
    const at = names.indexOf('sensor_state_comparison');
    expect(names[at + 1]).toBe('sensor_state');
    expect(schema[at].selector.select.options).toEqual([
      { value: '==', label: t('opt.sensor_state_comparison.is') },
      { value: '!=', label: t('opt.sensor_state_comparison.is_not') },
    ]);
    expect(taskFormData({ recurrence_type: 'sensor' }).sensor_state_comparison).toBe('==');
    for (const mode of ['usage', 'threshold', 'availability', 'template']) {
      const other = taskSchema({ recurrence_type: 'sensor', sensor_mode: mode });
      expect(other.map((f) => f.name)).not.toContain('sensor_state_comparison');
    }
  });

  it('stores "is not" in its own key, and never beside the other one', () => {
    const live = {
      name: 'T',
      recurrence_type: 'sensor',
      sensor_entity_id: 'sensor.printer',
      sensor_mode: 'state',
      sensor_state_comparison: '!=',
      sensor_state: ' ready ',
    };
    const binding = { entity_id: 'sensor.printer', mode: 'state' };
    expect(buildTaskPayload(live).sensor).toEqual({ ...binding, not_state: 'ready' });
    const stored = { name: 'T', recurrence_type: 'sensor', sensor: { ...binding, not_state: 'ready' } };
    expect(buildTaskPayload(stored).sensor).toEqual({ ...binding, not_state: 'ready' });
    expect(buildTaskPayload({ ...stored, sensor_state_comparison: '==' }).sensor).toEqual({
      ...binding,
      state: 'ready',
    });
    const data = taskFormData(stored);
    expect([data.sensor_state_comparison, data.sensor_state]).toEqual(['!=', 'ready']);
  });

  it('says an "is not" rule in words, above the button and in the list', () => {
    const live = {
      recurrence_type: 'sensor',
      sensor_mode: 'state',
      sensor_state_comparison: '!=',
      sensor_state: 'ready',
    };
    expect(sensorHintText(live)).toBe(t('hint.sensor.stateNot', { state: 'ready' }));
    expect(sensorHintText({ ...live, sensor_for: 600 })).toBe(
      t('hint.sensor.stateNotFor', { state: 'ready', seconds: 600 }),
    );
    expect(sensorHintText({ ...live, sensor_state: ' ' })).toBe('');
    expect(sensorHintText({ ...live, sensor_state_comparison: '==' })).toBe(
      t('hint.sensor.state', { state: 'ready' }),
    );
    expect(
      recurrenceSummary({
        recurrence_type: 'sensor',
        sensor: { entity_id: 'sensor.printer', mode: 'state', not_state: 'ready' },
      }),
    ).toBe(t('recurrence.sensorStateNot', { state: 'ready' }));
  });

  it('stays quiet until a state is entered', () => {
    expect(
      sensorHintText({ recurrence_type: 'sensor', sensor_mode: 'state', sensor_state: '  ' }),
    ).toBe('');
  });
});

// ── the present state of an "is not" rule ────────────────────────────────────

describe('presentStateFill', () => {
  const hass = {
    states: {
      'sensor.printer': { state: 'ready', attributes: { mode: 'eco', lid: true, temp: 21 } },
      'sensor.washer': { state: 'idle', attributes: {} },
      'sensor.off': { state: 'unavailable', attributes: { mode: 'eco' } },
      'sensor.no_mode': { state: 'ready', attributes: { mode: 'unknown' } },
    },
  };
  const is = (over = {}) => ({ sensor_entity_id: 'sensor.printer', sensor_state: 'on', ...over });
  const isNot = (over = {}) => is({ sensor_state_comparison: '!=', ...over });
  const fill = (before, after) => presentStateFill(before, after, hass).sensor_state;

  it('fills the present state when the user selects "is not"', () => {
    expect(fill(is(), isNot())).toBe('ready');
    expect(fill(is({ sensor_state: '' }), isNot({ sensor_state: '' }))).toBe('ready');
    // No state was typed yet, so the box shows the default.
    expect(fill({ sensor_entity_id: 'sensor.printer' }, isNot({ sensor_state: undefined }))).toBe('ready');
  });

  it('reads the attribute, and only a value that the panel can write as text', () => {
    const at = (name) => fill(is({ sensor_attribute: name }), isNot({ sensor_attribute: name }));
    expect(at('mode')).toBe('eco');
    expect(at('lid')).toBe('True');
    expect(at('temp')).toBe('');
    expect(at('missing')).toBe('');
  });

  it('leaves an empty box when there is no present state', () => {
    const gone = { sensor_entity_id: 'sensor.gone' };
    const off = { sensor_entity_id: 'sensor.off' };
    const noMode = { sensor_entity_id: 'sensor.no_mode', sensor_attribute: 'mode' };
    for (const source of [gone, off, { ...off, sensor_attribute: 'mode' }, noMode]) {
      expect(fill(is(source), isNot(source))).toBe('');
    }
    expect(presentStateFill(is(), isNot(), undefined).sensor_state).toBe('');
  });

  /** The edit state after each event of *events*, as the panel keeps it. */
  const edit = (task, ...events) =>
    events.reduce((before, event) => {
      const after = { ...before, ...event };
      return { ...after, ...presentStateFill(before, after, hass) };
    }, task);
  const IS = { sensor_state_comparison: '==' };
  const IS_NOT = { sensor_state_comparison: '!=' };
  const at = (name) => ({ sensor_entity_id: `sensor.${name}` });
  const typed = (sensor_state) => ({ sensor_state });

  it('keeps a text that the user typed', () => {
    const blank = at('printer');
    expect(edit(blank, typed('error'), IS_NOT, at('washer')).sensor_state).toBe('error');
    // The same text as the default, and as the present state.
    expect(edit(blank, typed('o'), typed('on'), IS_NOT).sensor_state).toBe('on');
    expect(edit(blank, IS_NOT, typed('read'), typed('ready'), at('washer')).sensor_state).toBe('ready');
  });

  it('keeps a saved text, also when it is the present state or the default', () => {
    const sensor = { entity_id: 'sensor.printer', mode: 'state' };
    for (const rule of [{ not_state: 'ready' }, { not_state: 'on' }, { state: 'on' }]) {
      const task = { sensor: { ...sensor, ...rule } };
      const text = Object.values(rule)[0];
      for (const event of [at('washer'), at('off'), { sensor_attribute: 'm' }]) {
        const after = edit(task, IS, IS_NOT, event);
        expect(after.sensor_state ?? text).toBe(text);
      }
    }
  });

  it('follows the entity while the box holds the state that the form wrote', () => {
    const filled = edit(at('printer'), IS_NOT);
    expect(filled.sensor_state).toBe('ready');
    expect(edit(filled, at('washer')).sensor_state).toBe('idle');
    expect(edit(filled, { sensor_attribute: 'mode' }).sensor_state).toBe('eco');
    expect(edit(filled, at('off')).sensor_state).toBe('');
    expect(edit(filled, at('off'), at('washer')).sensor_state).toBe('idle');
    expect(edit(filled, typed(''), at('washer')).sensor_state).toBe('idle');
  });

  it('never replaces a typed or saved text, in any order of edits', () => {
    const event = fc.oneof(
      fc.constantFrom(IS, IS_NOT, at('printer'), at('washer'), at('off'), at('gone')),
      fc.constantFrom({ sensor_attribute: 'mode' }, { sensor_attribute: '' }),
      fc.constantFrom('on', 'ready', 'idle', 'x', '').map(typed),
    );
    const start = fc.constantFrom(
      at('printer'),
      { sensor: { entity_id: 'sensor.printer', mode: 'state', not_state: 'ready' } },
      { sensor: { entity_id: 'sensor.printer', mode: 'state', state: 'on' } },
    );
    fc.assert(
      fc.property(start, fc.array(event, { maxLength: 12 }), (task, events) => {
        const shown = (x) => x.sensor_state ?? x.sensor?.not_state ?? x.sensor?.state ?? 'on';
        let own = task.sensor ? shown(task) : '';
        let now = task;
        for (const e of events) {
          if ('sensor_state' in e && e.sensor_state !== shown(now)) own = e.sensor_state;
          now = edit(now, e);
          if (own) expect(shown(now)).toBe(own);
          // What the form writes is never a text that is no state.
          else expect(['on', 'ready', 'idle', 'eco', '']).toContain(shown(now));
        }
      }),
      { numRuns: 500, seed: 291 },
    );
  });

  it('does nothing for "is", and nothing while the user types', () => {
    expect(fill(isNot(), is())).toBeUndefined();
    expect(fill(isNot({ sensor_state: 'r' }), isNot({ sensor_state: '' }))).toBeUndefined();
  });
});

// ── the raw state for a typed name ───────────────────────────────────────────

describe('the known states of the state box', () => {
  const hass = {
    states: {
      'sensor.printer': {
        state: 'ready',
        attributes: { options: ['ready', 'paper_jam', 'unknown', 7], mode: 'eco', lid: true },
      },
      'sensor.washer': { state: 'Idle', attributes: {} },
      'sensor.off': { state: 'unavailable', attributes: {} },
    },
    formatEntityState: (_entity, state) =>
      ({ ready: 'Ready', paper_jam: 'Papierstau' })[state] ?? state,
    formatEntityAttributeValue: (_entity, _name, value) => ({ true: 'Yes', false: 'No' })[value] ?? 'Eco mode',
  };
  const of = (entityId, attribute = '') => ({ entityId, attribute });

  it('lists the options of the entity and its present state, by the name shown', () => {
    expect(knownStates(hass, [of('sensor.printer'), of('sensor.washer'), of('sensor.off')])).toEqual([
      { value: 'ready', label: 'Ready', names: ['Ready'] },
      { value: 'paper_jam', label: 'Papierstau', names: ['Papierstau'] },
      { value: 'Idle', label: 'Idle', names: ['Idle'] },
    ]);
    expect(knownStates({ states: hass.states }, [of('sensor.printer')])[0].label).toBe('ready');
    expect(knownStates(undefined, [of('sensor.printer')])).toEqual([]);
    expect(knownStates(hass, [of('sensor.gone')])).toEqual([]);
  });

  it('lists the present value of an attribute', () => {
    expect(knownStates(hass, [of('sensor.printer', 'mode')])).toEqual([
      { value: 'eco', label: 'Eco mode', names: ['Eco mode'] },
    ]);
    // A boolean has 2 values, and the text that Python writes for them.
    const lid = knownStates(hass, [of('sensor.printer', 'lid')]);
    expect(lid).toMatchObject([
      { value: 'True', label: 'Yes' },
      { value: 'False', label: 'No' },
    ]);
    expect(rawState('true', lid)).toBe('True');
    expect(rawState('false', lid)).toBe('False');
    expect(knownStates(hass, [of('sensor.printer', 'gone')])).toEqual([]);
  });

  it('lists both states of a binary sensor, and each name of a state counts', () => {
    const names = { 'binary_sensor.battery': ['Low', 'Normal'], 'binary_sensor.door': ['Open', 'Closed'] };
    const home = {
      states: Object.fromEntries(
        Object.keys(names).map((entity_id) => [entity_id, { entity_id, state: 'off', attributes: {} }]),
      ),
      formatEntityState: (entity, state) => names[entity.entity_id][state === 'on' ? 0 : 1],
    };
    const door = of('binary_sensor.door');
    expect(knownStates(home, [door])).toEqual([
      { value: 'on', label: 'Open', names: ['Open'] },
      { value: 'off', label: 'Closed', names: ['Closed'] },
    ]);
    expect(knownStates(home, [{ ...door, attribute: 'mode' }])).toEqual([]);
    const both = knownStates(home, [of('binary_sensor.battery'), door]);
    expect(both.map((k) => k.label)).toEqual(['on', 'off']);
    for (const text of ['low', 'Open']) expect(rawState(text, both)).toBe('on');
  });

  it('tells 2 states with the same name apart', () => {
    const states = {
      'sensor.printer': { state: 'idle', attributes: { options: ['idle', 'standby', 'busy'] } },
    };
    const labels = (names) =>
      knownStates({ states, formatEntityState: (_entity, state) => names[state] }, [
        of('sensor.printer'),
      ]).map((k) => k.label);
    expect(labels({ idle: 'Ready', standby: 'Ready', busy: 'Busy' })).toEqual([
      'Ready (idle)',
      'Ready (standby)',
      'Busy',
    ]);
    // The name of one state is the raw text of the other one.
    expect(labels({ idle: 'idle', standby: 'Idle', busy: 'Busy' })).toEqual([
      'idle',
      'Idle (standby)',
      'Busy',
    ]);
  });

  it('reads a typed name as the raw state', () => {
    const known = knownStates(hass, [of('sensor.printer')]);
    for (const text of ['Ready', 'READY', ' Ready ', 'ready']) expect(rawState(text, known)).toBe('ready');
    expect(rawState('papierstau', known)).toBe('paper_jam');
    for (const text of ['', 'Rea', 'error']) expect(rawState(text, known)).toBe(text);
  });

  it('leaves a text that is a known state, or that names 2 of them', () => {
    const known = [
      { value: 'ready', names: ['ready'] },
      { value: 'Ready', names: ['Ready'] },
    ];
    expect(rawState('Ready', known)).toBe('Ready');
    expect(rawState('READY', known)).toBe('READY');
  });

  const edit = (task, value) => {
    const after = { ...task, ...value };
    const refresh = applyStateEdit(task, after, value, hass);
    return { refresh, state: after.sensor_state, after };
  };
  const rule = (sensor_state, comparison = '==', entity = 'sensor.printer') => ({
    sensor_entity_id: entity,
    sensor_state_comparison: comparison,
    sensor_state,
  });

  it('stores the raw state for "is" and for "is not"', () => {
    for (const comparison of ['==', '!=']) {
      const before = rule('ready', comparison);
      expect(edit(before, { ...before, sensor_state: 'Ready' })).toMatchObject({ refresh: true, state: 'ready' });
      expect(edit(before, { ...before, sensor_state: 'error' })).toMatchObject({ refresh: false, state: 'error' });
    }
  });

  it('reads the text again when the entity or the comparison changes', () => {
    const before = { ...rule('ready', '!=', 'sensor.washer'), sensor_state_auto: false };
    expect(edit({ ...before, sensor_state: 'READY' }, rule('READY', '!=')).state).toBe('ready');
    const stored = { sensor: { entity_id: 'sensor.printer', mode: 'state', state: 'Ready' } };
    expect(edit(stored, rule('Ready', '!=')).state).toBe('ready');
  });

  it('keeps a stored state when the user edits another field', () => {
    const stored = { sensor: { entity_id: 'sensor.printer', mode: 'state', state: 'Ready' } };
    expect(edit(stored, { ...rule('Ready'), sensor_for: 60 })).toMatchObject({ refresh: false, state: 'Ready' });
    expect(edit(stored, { name: 'x' })).toMatchObject({ refresh: false, state: undefined });
  });

  it('asks for a new list when the entity or the attribute changes', () => {
    const typed = { ...rule('error'), sensor_state_auto: false };
    expect(edit(typed, rule('error', '==', 'sensor.washer')).refresh).toBe(true);
    expect(edit(typed, { ...rule('error'), sensor_attribute: 'mode' }).refresh).toBe(true);
  });

  it('keeps a cleared box empty', () => {
    const stored = { sensor: { entity_id: 'sensor.printer', mode: 'state', state: 'ready' } };
    expect(edit(stored, { ...rule(undefined) }).state).toBe('');
  });
});

// ── an explicit starting reading (issue #235) ────────────────────────────────

describe('task form — the meter starting reading', () => {
  const usage = (over = {}) => ({ recurrence_type: 'sensor', sensor_target: 100, ...over });

  it('offers a starting-reading box in usage mode only', () => {
    expect(taskSchema(usage()).map((f) => f.name)).toContain('sensor_baseline');
    for (const mode of ['threshold', 'state']) {
      const names = taskSchema({ recurrence_type: 'sensor', sensor_mode: mode }).map(
        (f) => f.name,
      );
      expect(names, `${mode} mode`).not.toContain('sensor_baseline');
    }
  });

  it('does not pin the box at min 0 — a meter can read negative', () => {
    // `selNumber()` hardcodes min: 0, which is stricter than the backend
    // (`_finite_float`, no range gate). A net-energy sensor reads below zero, and a
    // stored float like 660.5 has to stay re-savable.
    const field = taskSchema(usage()).find((f) => f.name === 'sensor_baseline');
    expect(field.selector.number.min).toBeUndefined();
    expect(field.selector.number.step).toBe('any');
  });

  it('flattens a stored baseline into the form', () => {
    const data = taskFormData({
      recurrence_type: 'sensor',
      sensor: { entity_id: 'sensor.odo', mode: 'usage', target: 10000, baseline: 45000 },
    });
    expect(data.sensor_baseline).toBe(45000);
  });

  it('leaves the box undefined (not "") when nothing is stored', () => {
    // `ha-selector-number` in box mode wants undefined, not an empty string — every
    // other number field in this form seeds the same way.
    expect(taskFormData({ recurrence_type: 'sensor' }).sensor_baseline).toBeUndefined();
  });

  it('sends the baseline when the box holds a number', () => {
    const payload = buildTaskPayload(usage({ sensor_entity_id: 'sensor.odo', sensor_baseline: 45000 }));
    expect(payload.sensor.baseline).toBe(45000);
  });

  it('sends a baseline of 0 rather than dropping it', () => {
    // 0 is a valid anchor (a brand-new hour meter) and falsy, so the `|| 0` idiom
    // used for `target` would be wrong here in both directions.
    const payload = buildTaskPayload(usage({ sensor_entity_id: 'sensor.odo', sensor_baseline: 0 }));
    expect(payload.sensor.baseline).toBe(0);
  });

  it('omits the baseline entirely when the box is blank', () => {
    // Blank on create means "anchor at the live reading"; blank on edit is preserved
    // by merge_update. Either way the key must not be sent.
    for (const blank of ['', null, undefined]) {
      const payload = buildTaskPayload(
        usage({ sensor_entity_id: 'sensor.odo', sensor_baseline: blank }),
      );
      expect(payload.sensor, `blank=${String(blank)}`).not.toHaveProperty('baseline');
    }
  });

  describe('B08-5: a binding moved to another meter', () => {
    const stored = (over = {}) => ({
      recurrence_type: 'sensor',
      sensor_mode: 'usage',
      sensor_target: 100,
      sensor: {
        entity_id: 'vacuum.robo',
        attribute: 'cleaning_time',
        mode: 'usage',
        target: 100,
        baseline: 1200,
      },
      sensor_entity_id: 'vacuum.robo',
      sensor_attribute: 'cleaning_time',
      sensor_baseline: 1200,
      ...over,
    });

    it('keeps the stored baseline for the same entity and attribute', () => {
      expect(buildTaskPayload(stored()).sensor.baseline).toBe(1200);
    });

    it('drops the stored baseline when the attribute changes', () => {
      const payload = buildTaskPayload(stored({ sensor_attribute: 'total_cleaned_area' }));
      expect(payload.sensor.attribute).toBe('total_cleaned_area');
      expect(payload.sensor).not.toHaveProperty('baseline');
    });

    it('drops the stored baseline when the attribute is cleared', () => {
      const payload = buildTaskPayload(stored({ sensor_attribute: '' }));
      expect(payload.sensor).not.toHaveProperty('baseline');
    });

    it('drops the stored baseline when the entity changes', () => {
      const payload = buildTaskPayload(stored({ sensor_entity_id: 'vacuum.other' }));
      expect(payload.sensor).not.toHaveProperty('baseline');
    });

    it('drops it when the box was never seeded', () => {
      const payload = buildTaskPayload(
        stored({ sensor_entity_id: 'vacuum.other', sensor_baseline: undefined }),
      );
      expect(payload.sensor).not.toHaveProperty('baseline');
    });

    it('keeps a number the user typed for the new meter', () => {
      const payload = buildTaskPayload(
        stored({ sensor_entity_id: 'vacuum.other', sensor_baseline: 40 }),
      );
      expect(payload.sensor.baseline).toBe(40);
    });

    it('keeps a stored 0 baseline on the same meter', () => {
      const task = stored({ sensor_baseline: 0 });
      task.sensor.baseline = 0;
      expect(buildTaskPayload(task).sensor.baseline).toBe(0);
    });

    it('drops a stored 0 baseline on another meter', () => {
      const task = stored({ sensor_baseline: 0, sensor_entity_id: 'vacuum.other' });
      task.sensor.baseline = 0;
      expect(buildTaskPayload(task).sensor).not.toHaveProperty('baseline');
    });

    it('a stored binding with no attribute matches a blank attribute box', () => {
      const task = stored({ sensor_attribute: '  ' });
      delete task.sensor.attribute;
      expect(buildTaskPayload(task).sensor.baseline).toBe(1200);
    });

    it('the hint counts from the live reading on another meter', () => {
      const hint = sensorHintText(stored({ sensor_attribute: 'total_cleaned_area' }), {
        reading: 48000,
      });
      expect(hint).toBe(
        t('hint.sensor.usage', { reading: '48000', due: '48100', target: '100' }),
      );
    });
  });

  it('never sends a baseline in threshold mode, even with one in edit state', () => {
    // The flat sensor_* state survives a mode switch, and the backend *rejects*
    // sensor.baseline on a threshold binding — so a user who types a baseline and
    // then picks Threshold would otherwise save a payload that fails validation.
    const payload = buildTaskPayload({
      recurrence_type: 'sensor',
      sensor_entity_id: 'sensor.odo',
      sensor_mode: 'threshold',
      sensor_value: 90,
      sensor_baseline: 45000,
    });
    expect(payload.sensor).not.toHaveProperty('baseline');
  });

  it('respects a managed integration locking last_completed', () => {
    const locked = {
      ...usage(),
      managed_by: { integration: 'x', display_name: 'X', locked_fields: ['last_completed'] },
    };
    expect(taskSchema(locked).map((f) => f.name)).not.toContain('last_completed');
  });

  it('offers "last completed" on a new sensor task', () => {
    // It anchors the time backstop (`sensor.also_every`), so "every 10,000 mi or 12
    // months" can start its calendar half where the meter half starts.
    expect(taskSchema(usage()).map((f) => f.name)).toContain('last_completed');
    // Still hidden when editing an existing task, like every other recurrence type.
    expect(taskSchema(usage({ id: 't1' })).map((f) => f.name)).not.toContain(
      'last_completed',
    );
  });
});

describe('sensorHintText — the starting-reading arithmetic', () => {
  const usage = (over = {}) => ({ recurrence_type: 'sensor', sensor_target: 10000, ...over });

  it('reads forward from the live value when no baseline is set', () => {
    const hint = sensorHintText(usage(), { reading: 48000 });
    expect(hint).toContain('48000');
    expect(hint).toContain('58000');
  });

  it('reads from the baseline, naming what is already used and where it lands', () => {
    const hint = sensorHintText(usage({ sensor_baseline: 45000 }), { reading: 48000 });
    expect(hint).toContain('45000'); // counting from
    expect(hint).toContain('3000'); // already used
    expect(hint).toContain('55000'); // due at — NOT 58000
    expect(hint).not.toContain('58000');
  });

  it('states the due point from the baseline when the sensor has no reading yet', () => {
    const hint = sensorHintText(usage({ sensor_baseline: 45000 }), {});
    expect(hint).toContain('45000');
    expect(hint).toContain('55000');
    // With no live value there is nothing to say about what's already used — the
    // with-reading wording would be a claim the panel can't back up.
    expect(hint).toMatch(/which is 10000 of use/i);
    expect(hint).not.toMatch(/already used/i);
  });

  it('treats a blank or missing baseline as "no baseline", not as zero', () => {
    // Number('') and Number(null) are both 0, which is finite — so dropping either
    // guard would silently anchor the task at zero and quote a due point of 10000.
    for (const blank of ['', null, undefined]) {
      const hint = sensorHintText(usage({ sensor_baseline: blank }), { reading: 48000 });
      // The forward-looking wording, anchored at the live value...
      expect(hint, `blank=${String(blank)}`).toMatch(/sensor reads 48000 now/i);
      expect(hint, `blank=${String(blank)}`).toContain('58000');
      // ...and never the anchored wording, which at a phantom baseline of 0 would
      // read "counting from 0, the sensor is already 48000 past it".
      expect(hint, `blank=${String(blank)}`).not.toMatch(/count starts from/i);
    }
  });

  it('counts consumed exactly equal to the target as already due', () => {
    // The boundary: `>=`, not `>`. 45,000 + 3,000 used against a 3,000 target is due.
    const hint = sensorHintText(usage({ sensor_target: 3000, sensor_baseline: 45000 }), {
      reading: 48000,
    });
    expect(hint).toMatch(/becomes due when you save it/i);
  });

  it('distinguishes the already-used wording from the plain due-point wording', () => {
    const hint = sensorHintText(usage({ sensor_baseline: 45000 }), { reading: 48000 });
    expect(hint).toMatch(/already used/i);
    expect(hint).not.toMatch(/becomes due when you save it/i);
  });

  it('warns when the starting reading is above the live one', () => {
    // The watcher treats reading < baseline as a meter reset and re-anchors, so a
    // typo silently loses the number. Say so before it is saved.
    const hint = sensorHintText(usage({ sensor_baseline: 50000 }), { reading: 48000 });
    expect(hint).toMatch(/which is lower/i);
    expect(hint).toContain('50000');
    expect(hint).toContain('48000');
  });

  it('says so when the baseline already puts the task past its target', () => {
    // usage_met is true on creation, so the watcher arms it seconds after Create.
    const hint = sensorHintText(usage({ sensor_target: 1000, sensor_baseline: 45000 }), {
      reading: 48000,
    });
    expect(hint).toMatch(/becomes due when you save it/i);
    expect(hint).toContain('3000');
  });

  it('treats a baseline equal to the reading as zero used, not as a reset', () => {
    const hint = sensorHintText(usage({ sensor_baseline: 48000 }), { reading: 48000 });
    expect(hint).not.toMatch(/which is lower/i);
    expect(hint).toContain('58000');
  });

  it('keeps the unit on every figure', () => {
    const hint = sensorHintText(usage({ sensor_target: 300, sensor_baseline: 660 }), {
      reading: 780,
      unit: 'h',
    });
    expect(hint).toContain('660 h');
    expect(hint).toContain('120 h');
    expect(hint).toContain('960 h');
  });

  it('rounds the consumed figure instead of showing float noise', () => {
    const hint = sensorHintText(usage({ sensor_target: 300, sensor_baseline: 660.1 }), {
      reading: 780.3,
    });
    expect(hint).toContain('120.2');
    expect(hint).not.toMatch(/120\.19999/);
  });

  it('still appends the backstop clause when a baseline is set', () => {
    const hint = sensorHintText(
      usage({
        sensor_baseline: 45000,
        sensor_backstop_on: true,
        sensor_also_every: 12,
        sensor_also_unit: 'months',
      }),
      { reading: 48000 },
    );
    expect(hint).toContain('55000');
    expect(hint).toMatch(/12 months/);
  });

  it('falls back to the stored binding when the form has no live baseline', () => {
    const hint = sensorHintText(
      {
        recurrence_type: 'sensor',
        sensor: { entity_id: 'sensor.odo', mode: 'usage', target: 10000, baseline: 45000 },
      },
      { reading: 48000 },
    );
    expect(hint).toContain('55000');
  });

  it('ignores a non-numeric baseline rather than rendering NaN', () => {
    const hint = sensorHintText(usage({ sensor_baseline: 'abc' }), { reading: 48000 });
    expect(hint).not.toContain('NaN');
    expect(hint).toContain('58000');
  });
});

/**
 * Availability mode — "tell me when this device goes away".
 *
 * The mode the declarative companions PR adds to the backend. The task form had no
 * option for it, so an availability task opened for editing fell through to the
 * *threshold* leg: Save stamped `comparison` and `value` onto the binding and the
 * backend rejected it as "not valid for an availability-mode sensor task" — the same
 * class of bug #230 reported against the companion dialog.
 */
describe('availability mode — the entity going away is the condition', () => {
  it('shows only the hold and the auto-clear, no condition fields', () => {
    const names = taskSchema({ recurrence_type: 'sensor', sensor_mode: 'availability' }).map(
      (f) => f.name,
    );
    expect(names).toContain('sensor_entity_id');
    expect(names).toContain('sensor_for');
    expect(names).toContain('sensor_clear_on_recover');
    // Nothing to compare against: no meter target, no operator, no state string.
    expect(names).not.toContain('sensor_target');
    expect(names).not.toContain('sensor_comparison');
    expect(names).not.toContain('sensor_value');
    expect(names).not.toContain('sensor_state');
  });

  it('labels its option the way the other modes are labelled', () => {
    // The dropdown is the only place this mode is named, so a wrong label is a mode
    // nobody can find. Asserted against the locale rather than a literal, so a
    // translation change is not a test failure.
    const mode = taskSchema({ recurrence_type: 'sensor' }).find((f) => f.name === 'sensor_mode');
    const option = mode.selector.select.options.find((o) => o.value === 'availability');
    expect(option.label).toBe(t('opt.sensor_mode.availability'));
    expect(option.label).not.toBe('');
    // And it is not accidentally sharing another mode's label.
    const labels = mode.selector.select.options.map((o) => o.label);
    expect(new Set(labels).size).toBe(labels.length);
  });

  it('picks the mode up from a loaded binding, not just live edit state', () => {
    const names = taskSchema({
      recurrence_type: 'sensor',
      sensor: { entity_id: 'sensor.hallway_lux', mode: 'availability' },
    }).map((f) => f.name);
    expect(names).toContain('sensor_clear_on_recover');
    expect(names).not.toContain('sensor_value');
  });

  it('assembles a payload with no condition key', () => {
    const payload = buildTaskPayload({
      name: 'Check on the hallway sensor',
      recurrence_type: 'sensor',
      sensor_entity_id: 'sensor.hallway_lux',
      sensor_mode: 'availability',
      sensor_for: '900',
    });
    expect(payload.sensor).toEqual({
      entity_id: 'sensor.hallway_lux',
      mode: 'availability',
      for_seconds: 900,
      clear_on_recover: true,
    });
  });

  it('never sends another mode’s fields left behind in edit state', () => {
    // Switching threshold -> availability leaves `sensor_comparison` / `sensor_value`
    // in the live form state. Sending either is what the backend rejects.
    const payload = buildTaskPayload({
      name: 'T',
      recurrence_type: 'sensor',
      sensor_entity_id: 'sensor.x',
      sensor_mode: 'availability',
      sensor_comparison: '>=',
      sensor_value: '4',
      sensor_state: 'on',
      sensor_target: '300',
      sensor_unit: 'h',
    });
    expect(payload.sensor).toEqual({
      entity_id: 'sensor.x',
      mode: 'availability',
      clear_on_recover: true,
    });
  });

  it('sends auto-clear as a real boolean so it can be turned off', () => {
    // `normalize_sensor` defaults this mode's flag to True and only an explicit
    // `false` disables it, so an omitted key would silently turn the switch back on.
    const payload = buildTaskPayload({
      name: 'T',
      recurrence_type: 'sensor',
      sensor_entity_id: 'sensor.x',
      sensor_mode: 'availability',
      sensor_clear_on_recover: false,
    });
    expect(payload.sensor.clear_on_recover).toBe(false);
  });

  it('seeds the auto-clear box on for a new availability task', () => {
    // It is off for every other mode; matching the backend default here keeps the
    // box honest about what a save would store.
    expect(
      taskFormData({ recurrence_type: 'sensor', sensor_mode: 'availability' })
        .sensor_clear_on_recover,
    ).toBe(true);
    expect(
      taskFormData({ recurrence_type: 'sensor', sensor_mode: 'state' }).sensor_clear_on_recover,
    ).toBe(false);
  });

  it('keeps a stored auto-clear of false when the form reopens', () => {
    expect(
      taskFormData({
        recurrence_type: 'sensor',
        sensor: { entity_id: 'sensor.x', mode: 'availability', clear_on_recover: false },
      }).sensor_clear_on_recover,
    ).toBe(false);
  });

  it('round-trips an availability binding through the form unchanged', () => {
    const sensor = {
      entity_id: 'sensor.hallway_lux',
      mode: 'availability',
      for_seconds: 300,
      clear_on_recover: true,
    };
    const reopened = taskFormData({ name: 'T', recurrence_type: 'sensor', sensor });
    expect(buildTaskPayload(reopened).sensor).toEqual(sensor);
  });

  it('explains itself with no condition entered', () => {
    // Every other mode returns '' until its condition is filled in; this one has no
    // condition to fill in, so an empty hint would just look broken.
    const hint = sensorHintText({ recurrence_type: 'sensor', sensor_mode: 'availability' });
    expect(hint).not.toBe('');
    expect(hint).toContain('unavailable');
    expect(hint).not.toContain('{');
    // With no hold there is no wait to describe, so the sentence must not offer one —
    // a zero hold rendered as "for 0s" reads like a setting the user chose.
    expect(hint).not.toMatch(/\d/);
    expect(hint).toBe(t('hint.sensor.availability'));
  });

  it('says "for 0s" only when a hold is actually set', () => {
    // The boundary itself: 0 is "no hold", 1 is a hold.
    const none = sensorHintText({
      recurrence_type: 'sensor',
      sensor_mode: 'availability',
      sensor_for: 0,
    });
    const one = sensorHintText({
      recurrence_type: 'sensor',
      sensor_mode: 'availability',
      sensor_for: 1,
    });
    expect(none).toBe(t('hint.sensor.availability'));
    expect(one).toBe(t('hint.sensor.availabilityFor', { seconds: 1 }));
    expect(one).not.toBe(none);
  });

  it('names the hold in the hint when one is set', () => {
    const hint = sensorHintText({
      recurrence_type: 'sensor',
      sensor_mode: 'availability',
      sensor_for: 600,
    });
    expect(hint).toContain('600');
  });

  it('adds the auto-clear sentence when the switch is on', () => {
    const withClear = sensorHintText({
      recurrence_type: 'sensor',
      sensor_mode: 'availability',
      sensor_clear_on_recover: true,
    });
    const without = sensorHintText({
      recurrence_type: 'sensor',
      sensor_mode: 'availability',
      sensor_clear_on_recover: false,
    });
    expect(withClear.length).toBeGreaterThan(without.length);
    expect(withClear.startsWith(without)).toBe(true);
  });

  it('summarises an availability task in its own words, not the meter’s', () => {
    // It used to fall through to the usage string and read "Every of use".
    const summary = formRecurrenceSummary({
      name: 'T',
      recurrence_type: 'sensor',
      sensor_entity_id: 'sensor.x',
      sensor_mode: 'availability',
    });
    expect(summary).not.toContain('of use');
    expect(summary).toContain('unavailable');
  });
});

/**
 * `template` mode — the escape hatch for a condition the other four cannot say.
 *
 * State compares one string and threshold compares one number, so neither can do
 * arithmetic on a timestamp — "this entity has not reported for 24 hours" (#346) has
 * no other home. The mode is a plain edge mode otherwise: the same hold and the same
 * auto-clear, with a Jinja string where the condition field would be.
 *
 * It takes **no** attribute. `normalize_sensor` rejects one, because a template reads
 * `attributes.<key>` itself and a second, invisible hop would change what
 * `{{ state }}` means inside it. The form has to agree, or Save is rejected by the
 * backend the way #230 was.
 */
describe('template mode — a Jinja condition', () => {
  const TEMPLATE = "{{ (now() - as_datetime(state)) >= timedelta(hours=24) }}";

  it('shows the template box, the hold and the auto-clear, and nothing else', () => {
    const names = taskSchema({ recurrence_type: 'sensor', sensor_mode: 'template' }).map(
      (f) => f.name,
    );
    expect(names).toContain('sensor_entity_id');
    expect(names).toContain('sensor_template');
    expect(names).toContain('sensor_for');
    expect(names).toContain('sensor_clear_on_recover');
    // Every other mode's condition field, and the attribute the backend rejects here.
    expect(names).not.toContain('sensor_target');
    expect(names).not.toContain('sensor_comparison');
    expect(names).not.toContain('sensor_value');
    expect(names).not.toContain('sensor_state');
    expect(names).not.toContain('sensor_attribute');
    // Every field is a real one. The attribute box is spliced in through a
    // conditional spread, and a spread that yields the wrong thing adds a nameless
    // field that every `not.toContain` above happily ignores.
    expect(names).not.toContain(undefined);
  });

  it('still offers the attribute box in every other mode', () => {
    // The other half of the same spread. Dropping the box everywhere would satisfy
    // the test above and quietly take a working field off four modes.
    for (const mode of ['usage', 'threshold', 'state']) {
      const names = taskSchema({ recurrence_type: 'sensor', sensor_mode: mode }).map(
        (f) => f.name,
      );
      expect(names, `${mode} lost its attribute box`).toContain('sensor_attribute');
    }
  });

  it('drops an attribute left in edit state by another mode', () => {
    // Switching state -> template leaves `sensor_attribute` in the live form. The
    // backend rejects the key rather than ignoring it, so sending it fails the save
    // with "sensor.attribute is not valid for a template-mode sensor task" — the #230
    // bug in a new place.
    const payload = buildTaskPayload({
      name: 'T',
      recurrence_type: 'sensor',
      sensor_entity_id: 'sensor.x',
      sensor_mode: 'template',
      sensor_template: TEMPLATE,
      sensor_attribute: 'battery_level',
    });
    expect(payload.sensor).not.toHaveProperty('attribute');
  });

  it('drops an attribute carried on the stored binding too', () => {
    // A task saved in another mode keeps its attribute in `task.sensor`, which the
    // payload reads when the form state has none.
    const payload = buildTaskPayload({
      name: 'T',
      recurrence_type: 'sensor',
      sensor_mode: 'template',
      sensor_template: TEMPLATE,
      sensor: { entity_id: 'sensor.x', mode: 'state', attribute: 'battery_level' },
    });
    expect(payload.sensor).not.toHaveProperty('attribute');
  });

  it('keeps the attribute in the modes that accept one', () => {
    const payload = buildTaskPayload({
      name: 'T',
      recurrence_type: 'sensor',
      sensor_entity_id: 'sensor.x',
      sensor_mode: 'threshold',
      sensor_comparison: '>=',
      sensor_value: '20',
      sensor_attribute: '  battery_level  ',
    });
    expect(payload.sensor.attribute).toBe('battery_level');
  });

  it('sends an empty template rather than undefined when there is nothing to send', () => {
    // The backend decides whether a blank template is allowed; the panel must not
    // decide it by omitting the key.
    const payload = buildTaskPayload({
      name: 'T',
      recurrence_type: 'sensor',
      sensor_entity_id: 'sensor.x',
      sensor_mode: 'template',
    });
    expect(payload.sensor.template).toBe('');
  });

  it('reads a stored template for the hint when the form state has none', () => {
    // The task page renders the hint from a loaded task before anything is typed.
    const hint = sensorHintText({
      recurrence_type: 'sensor',
      sensor_mode: 'template',
      sensor: { entity_id: 'sensor.x', mode: 'template', template: TEMPLATE },
    });
    expect(hint).toBe(t('hint.sensor.template'));
  });

  it('says nothing when neither the form nor the binding has a template', () => {
    expect(
      sensorHintText({ recurrence_type: 'sensor', sensor_mode: 'template' }),
    ).toBe('');
  });

  it('gives the template a multiline box', () => {
    // A trigger template is one expression, but it runs long: a single-line box hides
    // its own tail, which is how an unbalanced brace goes unnoticed.
    const field = taskSchema({ recurrence_type: 'sensor', sensor_mode: 'template' }).find(
      (f) => f.name === 'sensor_template',
    );
    expect(field.required).toBe(true);
    expect(field.selector.text.multiline).toBe(true);
  });

  it('labels its option the way the other modes are labelled', () => {
    const mode = taskSchema({ recurrence_type: 'sensor' }).find((f) => f.name === 'sensor_mode');
    const option = mode.selector.select.options.find((o) => o.value === 'template');
    expect(option.label).toBe(t('opt.sensor_mode.template'));
    expect(option.label).not.toBe('');
    const labels = mode.selector.select.options.map((o) => o.label);
    expect(new Set(labels).size).toBe(labels.length);
  });

  it('picks the mode up from a loaded binding, not just live edit state', () => {
    const names = taskSchema({
      recurrence_type: 'sensor',
      sensor: { entity_id: 'sensor.hub_last_seen', mode: 'template', template: TEMPLATE },
    }).map((f) => f.name);
    expect(names).toContain('sensor_template');
    expect(names).not.toContain('sensor_value');
  });

  it('assembles a payload carrying the template and nothing else', () => {
    const payload = buildTaskPayload({
      name: 'Re-pair the hub',
      recurrence_type: 'sensor',
      sensor_entity_id: 'sensor.hub_last_seen',
      sensor_mode: 'template',
      sensor_template: `  ${TEMPLATE}  `,
      sensor_for: '600',
      sensor_clear_on_recover: true,
    });
    expect(payload.sensor).toEqual({
      entity_id: 'sensor.hub_last_seen',
      mode: 'template',
      // Trimmed: a trailing newline from a textarea is not a condition change, and
      // `condition_fingerprint` would otherwise retire the carried edge state over one.
      template: TEMPLATE,
      for_seconds: 600,
      clear_on_recover: true,
    });
  });

  it('falls back to the stored template when the form state has none', () => {
    // Opening a saved task for editing seeds the form from `task.sensor`; a field the
    // user does not touch is only in the binding, so the payload has to read it there.
    const payload = buildTaskPayload({
      name: 'T',
      recurrence_type: 'sensor',
      sensor_entity_id: 'sensor.hub_last_seen',
      sensor_mode: 'template',
      sensor: { entity_id: 'sensor.hub_last_seen', mode: 'template', template: TEMPLATE },
    });
    expect(payload.sensor.template).toBe(TEMPLATE);
  });

  it('drops an attribute carried in from another mode', () => {
    // The backend rejects `attribute` in this mode rather than ignoring it, so an
    // attribute typed under threshold and left in edit state would fail the save.
    const payload = buildTaskPayload({
      name: 'T',
      recurrence_type: 'sensor',
      sensor_entity_id: 'sensor.x',
      sensor_mode: 'template',
      sensor_template: TEMPLATE,
      sensor_attribute: 'battery_level',
      sensor: { entity_id: 'sensor.x', mode: 'threshold', attribute: 'battery_level' },
    });
    expect(payload.sensor).not.toHaveProperty('attribute');
  });

  it('never sends another mode’s fields left behind in edit state', () => {
    // Switching threshold -> template leaves `sensor_comparison` / `sensor_value` in
    // the live form state. Sending either is what the backend rejects.
    const payload = buildTaskPayload({
      name: 'T',
      recurrence_type: 'sensor',
      sensor_entity_id: 'sensor.x',
      sensor_mode: 'template',
      sensor_template: TEMPLATE,
      sensor_comparison: '>=',
      sensor_value: '20',
      sensor_state: 'on',
      sensor_target: '300',
    });
    expect(payload.sensor).not.toHaveProperty('comparison');
    expect(payload.sensor).not.toHaveProperty('value');
    expect(payload.sensor).not.toHaveProperty('state');
    expect(payload.sensor).not.toHaveProperty('target');
  });

  it('says nothing until a template is typed', () => {
    // An empty box is "not enough entered yet", the same as an empty threshold value.
    expect(
      sensorHintText({
        recurrence_type: 'sensor',
        sensor_entity_id: 'sensor.x',
        sensor_mode: 'template',
        sensor_template: '   ',
      }),
    ).toBe('');
  });

  it('describes a typed template without repeating it back', () => {
    // The hint says what a true render does, not what the template says: the box is
    // right above it, and quoting Jinja into a sentence reads as noise.
    const hint = sensorHintText({
      recurrence_type: 'sensor',
      sensor_entity_id: 'sensor.x',
      sensor_mode: 'template',
      sensor_template: TEMPLATE,
    });
    expect(hint).toBe(t('hint.sensor.template'));
    expect(hint).not.toContain('now()');
  });

  it('names the hold in the hint when one is set', () => {
    const hint = sensorHintText({
      recurrence_type: 'sensor',
      sensor_entity_id: 'sensor.x',
      sensor_mode: 'template',
      sensor_template: TEMPLATE,
      sensor_for: 600,
    });
    expect(hint).toContain('600');
    expect(hint).not.toBe(t('hint.sensor.template'));
  });

  it('adds the auto-clear sentence when the box is ticked', () => {
    const hint = sensorHintText({
      recurrence_type: 'sensor',
      sensor_entity_id: 'sensor.x',
      sensor_mode: 'template',
      sensor_template: TEMPLATE,
      sensor_clear_on_recover: true,
    });
    expect(hint).toContain(t('hint.sensor.clearOnRecover'));
  });
});
