/**
 * The meters of an appliance: which entities its usage tasks read, whether a user can
 * set one, which values the dialog accepts, and what a new value does to each task.
 *
 * The panel sets a meter through Home Assistant's own `set_value` action, so Home
 * Assistant stays the authority on the permission and on the limits. The checks here
 * only tell the user first. They also refuse a value between 2 steps, which Home Assistant
 * checks for a `counter` only. The result of a value follows `sensor_tasks.evaluate_usage`
 * and `sensor_tasks.evaluate_threshold`, which decide it for real.
 *
 * Pure: no DOM and no text for the user. The caller gives the time.
 */

import type { HassEntity, Task } from './types';
import { taskRecordsReading } from './utils';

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
  return toNumber(meter.attribute ? state?.attributes?.[meter.attribute] : state?.state);
}

function toNumber(raw: unknown): number | undefined {
  if (raw == null || raw === '') return undefined;
  const n = Number(raw);
  return Number.isFinite(n) ? n : undefined;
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

/** Whether the watcher gives a task of *meter* a new start on a report of *next* after
 *  *prev*. That changes no due date, so Home Assistant tells the panel nothing. */
export function startsCountAgain(
  meter: Meter,
  prev: number | undefined,
  next: number | undefined,
): boolean {
  if (next === undefined || next === prev) return false;
  return meter.tasks.some(({ enabled, sensor }) => {
    if (enabled === false || (sensor?.mode ?? 'usage') !== 'usage') return false;
    const start = sensor?.baseline;
    return start == null || (next < start && prev !== undefined && prev < start);
  });
}

export function decimals(n: number): number {
  for (let d = 0; d < 6; d++) if (Number(n.toFixed(d)) === n) return d;
  return 6;
}

/** What 1 task shows after the meter gets the new value. */
export type MeterEffect =
  /** The task keeps its state: it is due already, is switched off, or waits as before. */
  | { readonly kind: 'same' }
  /** The task becomes due, at once or after its hold of `hold` seconds. `unsure` is set
   *  when the meter has no value now: the watcher can know an older one, or none. */
  | { readonly kind: 'due'; readonly hold: number; readonly unsure?: true }
  /** The task completes itself, because its condition ended. */
  | { readonly kind: 'cleared' }
  /** The task waits again with no completion, because an edit changed its limit and this
   *  is the first value after the edit. */
  | { readonly kind: 'released' }
  /** A usage task counts on. `timed` is true when only its time limit still waits. */
  | { readonly kind: 'used'; readonly used: number; readonly target: number; readonly timed: boolean }
  /** The value is below `start`, the reading where the count of the task started.
   *  `restarts` is true when the count starts again from the new value. A task that is
   *  due already (`armed`) stays due, and its next completion sets a new start. */
  | {
      readonly kind: 'below';
      readonly start: number;
      readonly target: number;
      readonly restarts: boolean;
      readonly armed: boolean;
    };

/** The reason of the present due date, or undefined if it is not known. */
function dueCause(task: Task): Task['due_cause'] | undefined {
  const cause = task.due_cause;
  return cause && cause.next_due === task.next_due ? cause : undefined;
}

/** Whether the time limit of a usage task has passed at *at*, in ms. It counts from the
 *  last completion or skip, or else from the day the task was made. */
function timePassed(task: Task, at: number): boolean {
  const every = task.sensor?.also_every;
  if (!every) return false;
  const stamps = [task.last_completed, ...(task.skips ?? []).map((skip) => skip.ts)]
    .map((raw) => Date.parse(raw ?? ''))
    .filter((ms) => !Number.isNaN(ms));
  const from = stamps.length ? Math.max(...stamps) : Date.parse(task.created ?? '');
  if (Number.isNaN(from)) return false;
  const end = new Date(from);
  if (every.unit === 'months') {
    // 31 January and 1 month is the last day of February.
    const day = end.getDate();
    end.setMonth(end.getMonth() + every.interval);
    if (end.getDate() !== day) end.setDate(0);
  } else {
    end.setDate(end.getDate() + every.interval * (every.unit === 'weeks' ? 7 : 1));
  }
  return at >= end.getTime();
}

// parity: meter_effect
/** What the change from *now* to *next* does to *task*. *at* is the time in ms. */
export function meterEffect(
  task: Task,
  now: number | undefined,
  next: number,
  at: number,
): MeterEffect {
  const s = task.sensor;
  if (!s || task.enabled === false) return { kind: 'same' };
  const armed = Boolean(task.next_due);
  const cause = dueCause(task);
  // An edit of the limit with no reading leaves the decision to the next value.
  const unchecked = armed && cause?.kind === 'limit' && Boolean(cause.check);
  if (s.mode === 'threshold') {
    const met = compare(next, s.comparison, Number(s.value));
    if (armed) {
      if (met) return { kind: 'same' };
      if (unchecked) return { kind: 'released' };
      // A task that a person triggered is due without the condition, so only a
      // condition that was true can end.
      const wasTrue = now !== undefined && compare(now, s.comparison, Number(s.value));
      const ends = s.clear_on_recover && (wasTrue || cause?.kind !== 'request');
      return { kind: ends ? 'cleared' : 'same' };
    }
    // Only a change from "not met" to "met" makes the task due. Without a value now, the
    // watcher compares with the last one that it saw, which the panel does not know.
    if (!met) return { kind: 'same' };
    const hold = s.for_seconds ?? 0;
    if (now === undefined) return { kind: 'due', hold, unsure: true };
    return compare(now, s.comparison, Number(s.value)) ? { kind: 'same' } : { kind: 'due', hold };
  }
  const target = Number(s.target) || 0;
  // A task with no start yet takes the first value as its start.
  const start = s.baseline ?? next;
  if (next < start) {
    // The watcher waits for a second report below the start before it starts the count
    // again, because 1 low report can be a fault. A meter that is below it now has
    // given the first one.
    return { kind: 'below', start, target, restarts: now !== undefined && now < start, armed };
  }
  const used = next - start;
  const passed = timePassed(task, at);
  const timed = used >= target && Boolean(s.also_every) && s.combinator === 'all' && !passed;
  const reached = (used >= target && !timed) || (passed && s.combinator !== 'all');
  if (armed && (reached || !unchecked)) return { kind: 'same' };
  if (!reached) return { kind: 'used', used, target, timed };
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
    effect.kind === 'due' ||
    (effect.kind === 'below' && !effect.armed) ||
    (effect.kind === 'used' && effect.timed)
  );
}
