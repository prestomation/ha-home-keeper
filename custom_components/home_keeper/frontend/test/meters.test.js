import { describe, expect, it } from 'vitest';
import {
  canSetMeter,
  checkMeterValue,
  isRisky,
  meterDecimals,
  meterEffect,
  meterLimits,
  meterReading,
  metersFor,
  startsCountAgain,
} from '../src/meters.ts';

/** The rules of the Meters card. The watcher's side of `meterEffect` is in the shared
 *  cases (`meter_effect_cases.json`). */

const usage = (id, entity_id, sensor = {}, task = {}) => ({
  id,
  name: id,
  recurrence_type: 'sensor',
  next_due: null,
  sensor: { mode: 'usage', entity_id, target: 100, baseline: 0, ...sensor },
  ...task,
});
const threshold = (id, entity_id, sensor = {}) =>
  usage(id, entity_id, { mode: 'threshold', comparison: '>', value: 5, ...sensor });
const state = (value, attributes = {}) => ({ entity_id: 'x', state: value, attributes });
const meter = (entityId, attribute = '') => ({ key: entityId, entityId, attribute, tasks: [] });
const names = (meters) => meters.map((m) => [m.key, m.tasks.map((x) => x.id)]);

describe('metersFor', () => {
  it('lists each entity once, with every task that reads it', () => {
    const oil = usage('oil', 'input_number.km');
    const tires = usage('tires', 'input_number.km');
    const hours = usage('hours', 'sensor.hours');
    const other = usage('other appliance', 'input_number.km');
    const limit = threshold('limit', 'input_number.km');
    const own = [oil, hours, tires];
    expect(names(metersFor(own, [...own, other, limit]))).toEqual([
      ['input_number.km', ['oil', 'tires', 'other appliance', 'limit']],
      ['sensor.hours', ['hours']],
    ]);
  });

  it('reads a binding with no mode as a usage meter', () => {
    const task = usage('a', 'counter.runs', { mode: undefined });
    expect(names(metersFor([task], [task]))).toEqual([['counter.runs', ['a']]]);
  });

  it('makes no meter of a task that reads no usage', () => {
    const tasks = [
      threshold('t', 'input_number.salt'),
      usage('s', 'binary_sensor.x', { mode: 'state' }),
      usage('d', 'sensor.d', {}, { recurrence_type: 'floating' }),
      usage('e', ''),
      { id: 'n', recurrence_type: 'sensor' },
    ];
    expect(metersFor(tasks, tasks)).toEqual([]);
  });

  it('keeps an attribute apart from the state of the same entity', () => {
    const tasks = [usage('a', 'number.x'), usage('b', 'number.x', { attribute: 'total' })];
    const meters = metersFor(tasks, tasks);
    expect(names(meters)).toEqual([
      ['number.x', ['a']],
      ['number.x#total', ['b']],
    ]);
    expect(meters.map((m) => [m.entityId, m.attribute])).toEqual([
      ['number.x', ''],
      ['number.x', 'total'],
    ]);
  });
});

describe('canSetMeter', () => {
  it.each(['input_number.a', 'number.a', 'counter.a'])('sets %s', (id) => {
    expect(canSetMeter(meter(id), state('5'))).toBe(true);
  });
  it.each(['sensor.a', 'input_text.a', 'xcounter.a'])('does not set %s', (id) => {
    expect(canSetMeter(meter(id), state('5'))).toBe(false);
  });
  it('sets an entity with no value yet', () => {
    expect(canSetMeter(meter('number.a'), state('unknown'))).toBe(true);
  });
  it('does not set an unavailable or missing entity, or an attribute', () => {
    expect(canSetMeter(meter('number.a'), state('unavailable'))).toBe(false);
    expect(canSetMeter(meter('number.a'), undefined)).toBe(false);
    expect(canSetMeter(meter('number.a', 'total'), state('5'))).toBe(false);
  });
});

describe('meterReading', () => {
  it('reads the state, or the attribute that the task reads', () => {
    const s = state('5.5', { total: 7 });
    expect(meterReading(meter('number.a'), s)).toBe(5.5);
    expect(meterReading(meter('number.a', 'total'), s)).toBe(7);
  });
  it.each(['unavailable', 'unknown', '', 'Infinity'])('has no number for %j', (raw) => {
    expect(meterReading(meter('number.a'), state(raw))).toBeUndefined();
  });
  it('has no number for a missing entity or attribute', () => {
    expect(meterReading(meter('number.a'), undefined)).toBeUndefined();
    expect(meterReading(meter('number.a', 'total'), state('5'))).toBeUndefined();
    expect(meterReading(meter('number.a', 'total'), { state: '5' })).toBeUndefined();
  });
  it('reads 0 as a number', () => {
    expect(meterReading(meter('counter.a'), state('0'))).toBe(0);
  });
});

describe('meterLimits', () => {
  it('reads min, max and step, and counts the steps from min', () => {
    expect(meterLimits('input_number.a', state('5', { min: 1, max: 9, step: 2 }))).toEqual({
      min: 1,
      max: 9,
      step: 2,
      base: 1,
    });
  });
  it('reads the counter attributes, and counts its steps from 0', () => {
    expect(meterLimits('counter.a', state('5', { minimum: 1, maximum: 9, step: 2 }))).toEqual({
      min: 1,
      max: 9,
      step: 2,
      base: 0,
    });
  });
  it('gives a counter whole numbers and other domains free values with no step', () => {
    for (const step of [undefined, 0, -1]) {
      expect(meterLimits('counter.a', state('5', { step })).step).toBe(1);
      expect(meterLimits('number.a', state('5', { step })).step).toBeUndefined();
    }
  });
  it('has no limits without attributes', () => {
    const none = { min: undefined, max: undefined, step: undefined, base: 0 };
    expect(meterLimits('number.a', undefined)).toEqual(none);
    expect(meterLimits('number.a', { state: '1' })).toEqual(none);
  });
});

describe('checkMeterValue', () => {
  const limits = { min: 0, max: 100, step: 5, base: 0 };
  it.each([0, 5, 100])('accepts %d', (v) => expect(checkMeterValue(v, limits)).toBeNull());
  it.each([undefined, NaN, Infinity])('asks for a number for %s', (v) => {
    expect(checkMeterValue(v, limits)).toEqual({ kind: 'number' });
  });
  it.each([-5, 105])('refuses %d, which is out of the range', (v) => {
    expect(checkMeterValue(v, limits)).toEqual({ kind: 'range' });
  });
  it('checks 1 limit when the entity has only 1', () => {
    expect(checkMeterValue(-5, { min: 0, base: 0 })).toEqual({ kind: 'range' });
    expect(checkMeterValue(5000, { min: 0, base: 0 })).toBeNull();
    expect(checkMeterValue(5000, { max: 10, base: 0 })).toEqual({ kind: 'range' });
    expect(checkMeterValue(-5000, { max: 10, base: 0 })).toBeNull();
  });
  it('gives the nearest value for a wrong step', () => {
    expect(checkMeterValue(12, limits)).toEqual({ kind: 'step', near: 10 });
    expect(checkMeterValue(13, limits)).toEqual({ kind: 'step', near: 15 });
  });
  it('counts the steps from the base', () => {
    const odd = { min: 1, max: 100, step: 2, base: 1 };
    expect(checkMeterValue(5, odd)).toBeNull();
    expect(checkMeterValue(6.1, odd)).toEqual({ kind: 'step', near: 7 });
  });
  it('gives a nearest value inside the limits', () => {
    expect(checkMeterValue(11.9, { min: 0, max: 12, step: 5, base: 0 })).toEqual({
      kind: 'step',
      near: 10,
    });
    expect(checkMeterValue(13.5, { min: 0, max: 14, step: 5, base: 0 })).toEqual({
      kind: 'step',
      near: 10,
    });
    expect(checkMeterValue(14.5, { min: 0, max: 15, step: 5, base: 0 }).near).toBe(15);
    // A counter counts from 0, so its minimum can be between 2 steps.
    expect(checkMeterValue(11, { min: 11, max: 100, step: 5, base: 0 }).near).toBe(15);
    expect(checkMeterValue(11, { min: 10, max: 100, step: 5, base: 0 }).near).toBe(10);
  });
  it('leaves the value to Home Assistant when no step is inside the limits', () => {
    expect(checkMeterValue(3, { min: 1, max: 5, step: 10, base: 0 })).toBeNull();
    // The nearest value can be the maximum itself.
    expect(checkMeterValue(3, { min: 1, max: 10, step: 10, base: 0 })).toEqual({
      kind: 'step',
      near: 10,
    });
  });
  it('accepts a decimal step that has no exact binary form', () => {
    const tenth = { min: 0, max: 10, step: 0.1, base: 0 };
    expect(checkMeterValue(0.3, tenth)).toBeNull();
    expect(checkMeterValue(0.7, tenth)).toBeNull();
    expect(checkMeterValue(0.32, tenth)).toEqual({ kind: 'step', near: 0.3 });
  });
  it('accepts each value with no step', () => {
    expect(checkMeterValue(1.2345, { base: 0 })).toBeNull();
  });
});

describe('meterDecimals', () => {
  it.each([
    [{ step: 1, base: 0 }, 0],
    [{ step: 0.5, base: 0 }, 1],
    [{ step: 0.25, base: 0 }, 2],
    [{ step: 1, base: 0.125 }, 3],
    [{ step: 0.00001, base: 0 }, 5],
    [{ step: 0.0000001, base: 0 }, 6],
    [{ base: 0.125 }, 1],
  ])('reads %j as %d', (limits, want) => expect(meterDecimals(limits)).toBe(want));
});

describe('meterEffect', () => {
  const NOW = Date.parse('2026-06-01T12:00:00Z');
  const effectOf = (task, now, next) => meterEffect(task, now, next, NOW);
  it('gives the use of the interval', () => {
    const task = usage('a', 'x', { baseline: 40 });
    expect(effectOf(task, 50, 70)).toEqual({ kind: 'used', used: 30, target: 100, timed: false });
  });
  it('starts a task that has no start yet at the new value', () => {
    const task = usage('a', 'x', { baseline: null });
    expect(effectOf(task, undefined, 70)).toEqual({
      kind: 'used',
      used: 0,
      target: 100,
      timed: false,
    });
  });
  it('says when only the time limit still waits', () => {
    const also_every = { interval: 12, unit: 'months' };
    const both = usage('a', 'x', { also_every, combinator: 'all' });
    expect(effectOf(both, 50, 120)).toEqual({ kind: 'used', used: 120, target: 100, timed: true });
    expect(effectOf(both, 50, 99).timed).toBe(false);
    // With no readable date, the time limit has not passed.
    expect(effectOf({ ...both, created: 'x' }, 50, 120).timed).toBe(true);
    expect(effectOf({ ...both, created: '2025-05-31T12:00:00Z' }, 50, 120).kind).toBe('due');
    const any = usage('a', 'x', { also_every, combinator: 'any' });
    expect(effectOf(any, 50, 120)).toEqual({ kind: 'due', hold: 0 });
    // The combinator says nothing without a time limit.
    expect(effectOf(usage('a', 'x', { combinator: 'all' }), 50, 120).kind).toBe('due');
  });
  it('gives the start that the value is below, and when the count starts again', () => {
    const task = usage('a', 'x', { baseline: 40 });
    const below = { kind: 'below', start: 40, target: 100, armed: false };
    expect(effectOf(task, 50, 30)).toEqual({ ...below, restarts: false });
    expect(effectOf(task, 40, 30)).toEqual({ ...below, restarts: false });
    expect(effectOf(task, undefined, 30)).toEqual({ ...below, restarts: false });
    expect(effectOf(task, 39, 30)).toEqual({ ...below, restarts: true });
    const due = { ...task, next_due: '2026-01-01T00:00:00Z' };
    expect(effectOf(due, 150, 30)).toEqual({ ...below, restarts: false, armed: true });
  });
  it('does not change a task that is switched off or has no binding', () => {
    expect(effectOf(usage('a', 'x', {}, { enabled: false }), 5, 500)).toEqual({ kind: 'same' });
    expect(effectOf({ id: 'a' }, 5, 500)).toEqual({ kind: 'same' });
  });
  it('gives the hold of a threshold task', () => {
    expect(effectOf(threshold('a', 'x', { for_seconds: 60 }), 1, 9)).toEqual({
      kind: 'due',
      hold: 60,
    });
    expect(effectOf(threshold('a', 'x'), 1, 9)).toEqual({ kind: 'due', hold: 0 });
  });
  it('counts a time limit in months to the last day of a shorter month', () => {
    const every = { interval: 1, unit: 'months' };
    const task = {
      ...usage('a', 'x', { also_every: every, combinator: 'all' }),
      created: new Date(2026, 0, 31, 12).toISOString(),
    };
    const at = (day, hour) => new Date(2026, 1, day, hour).getTime();
    expect(meterEffect(task, 50, 120, at(28, 11)).kind).toBe('used');
    expect(meterEffect(task, 50, 120, at(28, 12)).kind).toBe('due');
  });
  it('is not sure about a threshold task when the meter has no value now', () => {
    expect(effectOf(threshold('a', 'x'), undefined, 9)).toEqual({
      kind: 'due',
      hold: 0,
      unsure: true,
    });
    expect(effectOf(threshold('a', 'x'), undefined, 1)).toEqual({ kind: 'same' });
  });
  it('makes no task due for a comparison that it cannot read', () => {
    expect(effectOf(threshold('a', 'x', { comparison: undefined }), 1, 9)).toEqual({
      kind: 'same',
    });
  });
});

describe('isRisky', () => {
  it('asks again for a task that becomes due and for a value below the start', () => {
    expect(isRisky({ kind: 'due', hold: 0 })).toBe(true);
    expect(isRisky({ kind: 'below', start: 1, target: 1, restarts: false, armed: false })).toBe(true);
    expect(isRisky({ kind: 'below', start: 1, target: 1, restarts: false, armed: true })).toBe(false);
    expect(isRisky({ kind: 'used', used: 9, target: 5, timed: true })).toBe(true);
    expect(isRisky({ kind: 'used', used: 1, target: 5, timed: false })).toBe(false);
    expect(isRisky({ kind: 'same' })).toBe(false);
    expect(isRisky({ kind: 'cleared' })).toBe(false);
  });
});

describe('startsCountAgain', () => {
  const again = (prev, next, sensor = {}, extra = {}) =>
    startsCountAgain({ tasks: [usage('a', 'x', { baseline: 40, ...sensor }, extra)] }, prev, next);
  it('is true for the second value below the start', () => {
    expect(again(39, 30)).toBe(true);
    expect(again(30, 39)).toBe(true);
    expect(again(40, 30)).toBe(false);
    expect(again(39, 40)).toBe(false);
    expect(again(undefined, 30)).toBe(false);
  });
  it('is true for the first value of a task with no start', () => {
    expect(again(undefined, 30, { baseline: null })).toBe(true);
    expect(again(undefined, 30, { baseline: null, mode: undefined })).toBe(true);
  });
  it('is false with no new value, and for a task that the watcher does not read', () => {
    expect(again(39, 39)).toBe(false);
    expect(again(39, undefined)).toBe(false);
    expect(again(39, 30, {}, { enabled: false })).toBe(false);
    expect(again(39, 30, { mode: 'threshold' })).toBe(false);
  });
});
