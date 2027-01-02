/**
 * The meters of an appliance: which entities its usage tasks read, whether a user can
 * set one, and which values the dialog accepts.
 *
 * The panel sets a meter through Home Assistant's own `set_value` action, so Home
 * Assistant stays the authority on the permission and on the limits. The checks here
 * only tell the user first. They also refuse a value between 2 steps, which Home Assistant
 * checks for a `counter` only. What a value does to each task comes from the backend
 * (`home_keeper/preview_meter`), so no rule for that is here.
 *
 * Pure: no DOM and no text for the user.
 */

import type { HassEntity, MeterPreviewTask, MeterResult, Task } from './types';
import { readNumber, taskRecordsReading, toFinite } from './utils';

/** The domains whose `set_value` action takes `value`. */
export const SETTABLE_DOMAINS: readonly string[] = ['input_number', 'number', 'counter'];

/** One meter: an entity (or one attribute of it) and its usage and threshold tasks. */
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
  return readNumber(state, meter.attribute);
}

/** The limits and the step of a value, from the attributes of the entity. */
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
  const step = toFinite(a.step);
  if (domainOf(entityId) === 'counter') {
    // A counter holds whole numbers, and it accepts a multiple of its step only,
    // counted from 0 and not from its minimum.
    return {
      min: toFinite(a.minimum),
      max: toFinite(a.maximum),
      step: step && step > 0 ? step : 1,
      base: 0,
    };
  }
  const min = toFinite(a.min);
  return {
    min,
    max: toFinite(a.max),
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

/**
 * Whether the start of a count of *meter* can be new when the meter goes from *prev* to
 * *next*. The watcher saves a new start after 2 low reports, which changes no due date, so
 * Home Assistant tells the panel nothing, and the panel loads the tasks again. Home
 * Assistant does not tell it either when a report repeats the value. So a *prev* below the
 * start also counts: until the meter changes again, the count shows 0 with both starts.
 */
export function canMoveStart(
  meter: Meter,
  prev: number | undefined,
  next: number | undefined,
): boolean {
  if (next === undefined || next === prev) return false;
  return meter.tasks.some(({ enabled, sensor }) => {
    if (enabled === false || (sensor?.mode ?? 'usage') !== 'usage') return false;
    const start = sensor?.baseline;
    return start == null || next < start || (prev !== undefined && prev < start);
  });
}

export function decimals(n: number): number {
  for (let d = 0; d < 6; d++) if (Number(n.toFixed(d)) === n) return d;
  return 6;
}

/** The results that ask for a second tap before the value is sent. */
const RISKY: readonly MeterResult[] = ['due', 'hold', 'time', 'low', 'restart'];

export function isRisky(row: MeterPreviewTask): boolean {
  return RISKY.includes(row.result);
}
