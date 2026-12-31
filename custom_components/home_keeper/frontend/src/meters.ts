/**
 * The meters of an appliance: which entities its usage tasks read, whether a user can
 * set one, which values Home Assistant accepts, and what a new value does to each task.
 *
 * The panel sets a meter through Home Assistant's own `set_value` action, so Home
 * Assistant stays the authority on the permission and on the limits. The checks here
 * only tell the user first. The result of a value follows `sensor_tasks.evaluate_usage`
 * and `sensor_tasks.evaluate_threshold`, which decide it for real.
 *
 * Pure: no DOM, no clock and no text for the user.
 */

import type { HassEntity, Task } from './types';
import { taskRecordsReading } from './utils';

/** The domains whose `set_value` action takes `value`. */
export const SETTABLE_DOMAINS: readonly string[] = ['input_number', 'number', 'counter'];

/** One meter: an entity (or one attribute of it) and every task that reads it. */
export interface Meter {
  readonly key: string;
  readonly entityId: string;
  readonly attribute: string;
  readonly tasks: Task[];
}

/** The key of the meter that *task* reads, or '' if it reads no number. */
function meterKey(task: Task): string {
  const s = taskRecordsReading(task) ? task.sensor : undefined;
  if (!s?.entity_id) return '';
  return s.attribute ? `${s.entity_id}#${s.attribute}` : s.entity_id;
}

/**
 * The meters that the usage tasks in *own* read, in the order of those tasks. The
 * tasks of a meter come from *all*, because a new value also reaches a task of another
 * appliance, and a threshold task that watches the same number.
 */
export function metersFor(own: Task[], all: Task[]): Meter[] {
  const meters = new Map<string, Meter>();
  for (const task of own) {
    const key = meterKey(task);
    if (!key || (task.sensor?.mode ?? 'usage') !== 'usage') continue;
    if (meters.has(key)) continue;
    meters.set(key, {
      key,
      entityId: task.sensor?.entity_id as string,
      attribute: task.sensor?.attribute ?? '',
      tasks: all.filter((other) => meterKey(other) === key),
    });
  }
  return [...meters.values()];
}

/** Whether the native action can set *meter* now. An attribute has no such action. */
export function canSetMeter(meter: Meter, state: HassEntity | undefined): boolean {
  if (meter.attribute || !state || state.state === 'unavailable') return false;
  return SETTABLE_DOMAINS.includes(domainOf(meter.entityId));
}

export function domainOf(entityId: string): string {
  return entityId.split('.', 1)[0];
}

/** The number that *meter* shows now, or undefined when it has none. */
export function meterReading(meter: Meter, state: HassEntity | undefined): number | undefined {
  return toNumber(meter.attribute ? state?.attributes?.[meter.attribute] : state?.state);
}

function toNumber(raw: unknown): number | undefined {
  if (raw == null || raw === '') return undefined;
  const n = Number(raw);
  return Number.isFinite(n) ? n : undefined;
}

/** The values that Home Assistant accepts, from the attributes of the entity. */
export interface MeterLimits {
  readonly min?: number;
  readonly max?: number;
  /** The distance between 2 values, or undefined for a free value. */
  readonly step?: number;
  /** The value that the steps count from. */
  readonly base: number;
}

export function meterLimits(entityId: string, state: HassEntity | undefined): MeterLimits {
  const a = state?.attributes ?? {};
  const step = toNumber(a.step);
  if (domainOf(entityId) === 'counter') {
    // A counter holds whole numbers, and it accepts a multiple of its step only,
    // counted from 0 and not from its minimum.
    return {
      min: toNumber(a.minimum),
      max: toNumber(a.maximum),
      step: step && step > 0 ? step : 1,
      base: 0,
    };
  }
  const min = toNumber(a.min);
  return {
    min,
    max: toNumber(a.max),
    step: step && step > 0 ? step : undefined,
    base: min ?? 0,
  };
}

/** Why a value cannot be set. `near` is the nearest value that has the right step. */
export type MeterProblem =
  | { readonly kind: 'number' }
  | { readonly kind: 'range' }
  | { readonly kind: 'step'; readonly near: number };

export function checkMeterValue(value: number | undefined, limits: MeterLimits): MeterProblem | null {
  if (value === undefined || !Number.isFinite(value)) return { kind: 'number' };
  const { min, max, step, base } = limits;
  if ((min !== undefined && value < min) || (max !== undefined && value > max)) {
    return { kind: 'range' };
  }
  if (step === undefined) return null;
  const steps = (value - base) / step;
  const whole = Math.round(steps);
  // A step such as 0.1 has no exact binary form, so 0.3 is 2.9999999999999996 steps.
  if (Math.abs(steps - whole) < 1e-6) return null;
  let near = base + whole * step;
  if (max !== undefined && near > max) near -= step;
  if (min !== undefined && near < min) near += step;
  // A step wider than the range leaves no value to suggest. Home Assistant decides.
  if (max !== undefined && near > max) return null;
  return { kind: 'step', near: Number(near.toFixed(meterDecimals(limits))) };
}

/** How many decimals a value of this meter shows: those of its step, and 1 without one. */
export function meterDecimals(limits: MeterLimits): number {
  if (limits.step === undefined) return 1;
  return Math.max(decimals(limits.step), decimals(limits.base));
}

function decimals(n: number): number {
  for (let d = 0; d < 6; d++) if (Number(n.toFixed(d)) === n) return d;
  return 6;
}

/** What 1 task shows after the meter gets the new value. */
export type MeterEffect =
  /** The task keeps its state: it is due already, is switched off, or waits as before. */
  | { readonly kind: 'same' }
  /** The task becomes due, at once or after its hold of `hold` seconds. */
  | { readonly kind: 'due'; readonly hold: number }
  /** The task completes itself, because its condition ended. */
  | { readonly kind: 'cleared' }
  /** A usage task counts on. `timed` is true when only its time limit still waits. */
  | { readonly kind: 'used'; readonly used: number; readonly target: number; readonly timed: boolean }
  /** The value is below `start`, the reading where the count of the task started.
   *  `restarts` is true when the count starts again from the new value. */
  | {
      readonly kind: 'below';
      readonly start: number;
      readonly target: number;
      readonly restarts: boolean;
    };

// parity: meter_effect
/** What the change from *now* to *next* does to *task*. */
export function meterEffect(task: Task, now: number | undefined, next: number): MeterEffect {
  const s = task.sensor;
  if (!s || task.enabled === false) return { kind: 'same' };
  const armed = Boolean(task.next_due);
  if (s.mode === 'threshold') {
    const met = compare(next, s.comparison, Number(s.value));
    if (armed) return !met && s.clear_on_recover ? { kind: 'cleared' } : { kind: 'same' };
    // Only a change from "not met" to "met" makes the task due. Without a value now,
    // the first value is the one that the watcher compares the next ones with.
    const wasMet = now === undefined || compare(now, s.comparison, Number(s.value));
    return met && !wasMet ? { kind: 'due', hold: s.for_seconds ?? 0 } : { kind: 'same' };
  }
  const target = Number(s.target) || 0;
  // A task with no start yet takes the first value as its start.
  const start = s.baseline ?? next;
  if (next < start) {
    // The watcher waits for a second report below the start before it starts the count
    // again, because 1 low report can be a fault. A meter that is below it now has
    // given the first one.
    return { kind: 'below', start, target, restarts: now !== undefined && now < start };
  }
  if (armed) return { kind: 'same' };
  const used = next - start;
  if (used < target) return { kind: 'used', used, target, timed: false };
  if (s.also_every && s.combinator === 'all') return { kind: 'used', used, target, timed: true };
  return { kind: 'due', hold: 0 };
}

function compare(reading: number, comparison: string | undefined, value: number): boolean {
  switch (comparison) {
    case '>':
      return reading > value;
    case '>=':
      return reading >= value;
    case '<':
      return reading < value;
    case '<=':
      return reading <= value;
    case '==':
      return reading === value;
    case '!=':
      return reading !== value;
    default:
      return false;
  }
}

/** Whether the effect asks for a second tap before the value is sent. */
export function isRisky(effect: MeterEffect): boolean {
  return (
    effect.kind === 'due' || effect.kind === 'below' || (effect.kind === 'used' && effect.timed)
  );
}
