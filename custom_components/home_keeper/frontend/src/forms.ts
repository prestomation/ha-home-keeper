import { companionKeys, profileLabel } from './card-filter';
import { getLanguage, t, tn } from './i18n';
import { MAX_ONE_OFF_RETENTION_DAYS } from './limits';
import {
  SIMPLE_FREQS,
  anchorDay,
  buildSimple,
  monthlyChoices,
  parseSimple,
  resetToSimple,
  withSimpleChange,
  type SimpleFreq,
} from './rrule';
import { stepIndent, taskSteps } from './steps';
import {
  COMPANION_KEY_DECLARATIVE_PREFIX,
  COMPANION_KEY_PROBLEM_SENSORS,
  HK_DOMAIN,
  formatDate,
  formatQuantity,
  getTimeZone,
  intervalText,
  monthByText,
  normalizeIcon,
  recurrenceSummary,
  round1,
  SNOOZE_PRESETS,
  snoozePresetHours,
  taskSnoozeHours,
  zonedParts,
  zonedMidnight,
  zonedTimeToMs,
  consumableLinks,
  isBuyTask,
} from './utils';
import type {
  Asset,
  Companion,
  DeclarativeCompanion,
  Hass,
  MetadataEntry,
  Notification,
  NotifyAction,
  NotifyFilter,
  NotifyStatus,
  NotifyStyle,
  NotifyUrgency,
  Part,
  PartLink,
  Profile,
  ProfileSync,
  SensorBinding,
  SensorCombinator,
  SensorComparison,
  SensorMode,
  Task,
  Unit,
} from './types';

/**
 * Shared `ha-form` primitives and the task form's schema/data/payload helpers.
 *
 * Both the sidebar panel and the dashboard card build their task editor from
 * the same Home Assistant `ha-form` selectors, so the field set, the
 * ISO↔selector datetime mapping, and the add/update payload all live here as a
 * single source of truth. Keeping these pure (no DOM, no element refs) also
 * makes the task-form behavior unit-testable.
 */

// Minimal shape of an `ha-form` element (only what we set/read).
export interface HaFormElement extends HTMLElement {
  hass?: Hass;
  schema?: unknown[];
  data?: Record<string, unknown>;
  computeLabel?: (schema: { name: string }) => string;
  computeHelper?: (schema: { name: string }) => string;
}

export type Selector = Record<string, unknown>;
export interface FormField {
  name: string;
  /** A label the panel builds at run time; wins over the `field.<name>` string. */
  label?: string;
  required?: boolean;
  selector?: Selector;
  type?: string;
  schema?: FormField[];
  /** Shown but not editable (`ha-form` greys it out). */
  disabled?: boolean;
  /** An `expandable` group's heading, and whether it starts open. */
  title?: string;
  expanded?: boolean;
  /** An `expandable` group whose fields sit at the top level of the form's data. */
  flatten?: boolean;
}

export const selText = (multiline = false): Selector => ({
  text: multiline ? { multiline: true } : {},
});
/**
 * A number box. `step` is omitted by default, which leaves Home Assistant on its
 * whole-number step — a task interval is 3 weeks, never 3.5. Pass `'any'` for a
 * quantity that is genuinely decimal (spare stock measured in millilitres), or the
 * field silently refuses the value the user typed.
 */
export const selNumber = (min = 0, step?: number | 'any', max?: number): Selector => ({
  number: {
    min,
    mode: 'box',
    ...(step === undefined ? {} : { step }),
    // A counted target carries the backend's ceiling into the control itself, so the
    // limit is met while typing rather than as a save error.
    ...(max === undefined ? {} : { max }),
  },
});
/** A money box. It takes cents (3.99); the whole-number step of `selNumber(0)` would
 *  refuse them. */
export const selMoney = (): Selector => selNumber(0, 'any');
export const selBool = (): Selector => ({ boolean: {} });
export const selDate = (): Selector => ({ date: {} });
export const selDateTime = (): Selector => ({ datetime: {} });
export const selTime = (): Selector => ({ time: { no_second: true } });
export const selDevice = (multiple = false): Selector => ({
  device: multiple ? { multiple: true } : {},
});
export const selArea = (multiple = false): Selector => ({ area: multiple ? { multiple: true } : {} });
export const selLabel = (multiple = false): Selector => ({
  label: multiple ? { multiple: true } : {},
});
/**
 * An entity picker. `exclude` drops specific entity ids from the list offered —
 * used to keep Home Keeper's own to-do list out of the shopping-list picker,
 * where choosing it would mean mirroring a list onto itself. Omitted entirely
 * when there is nothing to exclude, so the emitted selector config stays as
 * small as it was.
 */
export const selEntity = (
  filter: { domain?: string; device_class?: string },
  multiple = false,
  exclude: string[] = [],
): Selector => ({
  entity: { filter, multiple, ...(exclude.length ? { exclude_entities: exclude } : {}) },
});
export const selIcon = (): Selector => ({ icon: {} });
export const selColorRgb = (): Selector => ({ color_rgb: {} });
export const selSelect = (
  options: { value: string; label: string }[],
  multiple = false,
  mode: 'dropdown' | 'list' = 'dropdown',
): Selector => ({
  select: { mode, options, sort: false, multiple },
});
/**
 * A dropdown that also accepts a value the user types. Used for the NFC/RFID tag
 * picker: HA's tag registry only lists tags it already knows about, and a tag id
 * printed on a sticker is a perfectly good binding before the tag has ever been
 * scanned — so the list is a convenience, not the limit.
 */
export const selSelectCustom = (options: { value: string; label: string }[]): Selector => ({
  select: { mode: 'dropdown', options, custom_value: true },
});
/**
 * The interval-unit dropdown. One list, because two forms ask the same question: a
 * floating task's cadence ("every 3 months") and a wear part's replacement schedule
 * in the panel, which carried its own copy of these three options.
 *
 * Built per call rather than hoisted to a constant: the labels are translated at build
 * time, and the panel rebuilds its schemas when the language changes.
 */
export const selUnit = (): Selector =>
  selSelect([
    { value: 'days', label: t('opt.unit.days') },
    { value: 'weeks', label: t('opt.unit.weeks') },
    { value: 'months', label: t('opt.unit.months') },
  ]);

/**
 * A wear part's replacement unit: the 3 time units plus `uses`.
 *
 * Deliberately not `selUnit` with a 4th entry. That selector also drives a *task's*
 * cadence, and a task can never repeat every 25 uses — the recurrence engine has no
 * branch that could compute such a due date. The 2 lists are separate on the backend
 * for the same reason (`PART_REPLACE_UNITS` beside `UNITS`).
 */
/**
 * The largest target a wear part counted in `uses` may carry.
 *
 * Mirrors `const.MAX_USE_TARGET`. It is not `MAX_INTERVAL`: `recurrence._record_entry`
 * trims every completion list to 500 blindly, so a larger target would lose the very
 * entries its count is derived from and read low forever.
 */
export const MAX_USE_TARGET = 250;

/** True when a part measures its interval in uses rather than in time. Mirrors
 *  `assets.part_counts_uses`. */
export function partCountsUses(part: Part): boolean {
  return part.type === 'wear' && part.replace_unit === 'uses';
}

export const selPartReplaceUnit = (): Selector =>
  selSelect([
    { value: 'days', label: t('opt.unit.days') },
    { value: 'weeks', label: t('opt.unit.weeks') },
    { value: 'months', label: t('opt.unit.months') },
    { value: 'uses', label: t('opt.unit.uses') },
  ]);

/** What a wear part's generated maintenance task is called. */
export const selPartAction = (): Selector =>
  selSelect([
    { value: 'replace', label: t('opt.action.replace') },
    { value: 'clean', label: t('opt.action.clean') },
    { value: 'service', label: t('opt.action.service') },
    { value: 'renew', label: t('opt.action.renew') },
    { value: 'sharpen', label: t('opt.action.sharpen') },
    { value: 'rotate', label: t('opt.action.rotate') },
    { value: 'inspect', label: t('opt.action.inspect') },
  ]);

function monthOptions(): { value: string; label: string }[] {
  return Array.from({ length: 12 }, (_, i) => ({
    value: String(i + 1),
    label: t(`opt.month.${i + 1}`),
  }));
}

// ── datetime <-> HA selector string helpers ────────────────────────────────
// HA's datetime selector uses a zone-less "YYYY-MM-DD HH:mm:ss"; we persist ISO.
// The zone-less text is a time in Home Assistant's zone (`setTimeZone`), not in the
// browser zone (X04-7). Without a zone set, the browser zone is used.
const pad2 = (n: number): string => String(n).padStart(2, '0');

export function isoToHaDateTime(iso?: string | null, tz = getTimeZone()): string | undefined {
  if (!iso) return undefined;
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return undefined;
  const [y, mo, day, h, mi, s] = tz
    ? zonedParts(d.getTime(), tz)
    : [d.getFullYear(), d.getMonth() + 1, d.getDate(), d.getHours(), d.getMinutes(), d.getSeconds()];
  return `${y}-${pad2(mo)}-${pad2(day)} ${pad2(h)}:${pad2(mi)}:${pad2(s)}`;
}

const HA_DATETIME = /^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2})(?::(\d{2}))?$/;

export function haDateTimeToIso(value?: string | null, tz = getTimeZone()): string | undefined {
  if (!value) return undefined;
  const m = tz ? HA_DATETIME.exec(value) : null;
  if (m) {
    // `m` is set only when `tz` is set. An absent seconds part reads as 0.
    const parts = m.slice(1).map((part) => Number(part ?? 0));
    return new Date(zonedTimeToMs(parts, tz as string)).toISOString();
  }
  const d = new Date(value.replace(' ', 'T'));
  if (Number.isNaN(d.getTime())) return undefined;
  return d.toISOString();
}

// ── task form schema / data / payload ───────────────────────────────────────

/**
 * The `ha-form` schema for a task. Fields a managing integration declared as
 * locked are omitted so users can't overwrite integration-owned values, and a
 * triggered (condition-driven) task offers only its descriptive fields (it has
 * no schedule to edit).
 */
/** The interval seeded when the time backstop is first switched on. */
export const DEFAULT_BACKSTOP_INTERVAL = 6;

/**
 * Whether a usage task's **time backstop** is in play, from either representation.
 *
 * The form holds it as a flat `sensor_backstop_on` switch; a task loaded for editing
 * holds it as the presence of `sensor.also_every`. One predicate over both keeps the
 * schema, the payload and the hint from ever disagreeing about whether the backstop
 * fields count — the sort of split that shows a switched-off backstop still applying.
 */
export function backstopEnabled(task: Partial<Task>): boolean {
  const flag = (task as Record<string, unknown>).sensor_backstop_on;
  if (flag !== undefined && flag !== null) return Boolean(flag);
  return Boolean(task.sensor?.also_every);
}

/**
 * How many season windows the *panel* will edit on one task.
 *
 * The stored list is uncapped — a service-API caller can write more — but a form
 * has to stop somewhere, and a task needing more than six windows a year is really
 * describing a different schedule. Raising this later breaks nothing.
 */
export const MAX_SEASON_WINDOWS = 6;

/** The window a freshly-added season starts as: April 1 through September 30. */
const DEFAULT_SEASON = { startMonth: '4', startDay: 1, endMonth: '9', endDay: 30 };

/** Last day of *month* (1-12), leap year, so February is 29 and never 28. */
export function daysInMonth(month: number): number {
  return new Date(2000, month, 0).getDate();
}

/**
 * A task's stored season windows, from either representation.
 *
 * The stored shape is a list; a single `{start, end}` object is accepted on input
 * (services and older tasks), so both are normalized here rather than at each reader.
 */
export function seasonWindows(task: Partial<Task>): Array<{ start: string; end: string }> {
  const s = task.active_season;
  if (!s) return [];
  if (Array.isArray(s)) return s;
  if (typeof s === 'object' && 'start' in s) return [s];
  return [];
}

/**
 * Whether the task is restricted to a season, from either representation — the flat
 * `season_on` switch the form holds, or the presence of stored windows. Same shape of
 * predicate as {@link backstopEnabled}, for the same reason: schema, payload and hint
 * must never disagree about whether the season fields count.
 */
export function seasonEnabled(task: Partial<Task>): boolean {
  const flag = (task as Record<string, unknown>).season_on;
  if (flag !== undefined && flag !== null) return Boolean(flag);
  return seasonWindows(task).length > 0;
}

/**
 * How many windows the form is editing: the live `season_count` (the user added or
 * removed one) wins over the stored list's length, so a removal isn't undone by the
 * task it was removed from. Always at least one — the season switch being on means
 * there is a window to fill in.
 */
export function seasonCount(task: Partial<Task>): number {
  const flat = (task as Record<string, unknown>).season_count;
  const n = Number(flat ?? seasonWindows(task).length) || 1;
  return Math.min(MAX_SEASON_WINDOWS, Math.max(1, Math.floor(n)));
}

/**
 * `season_2_start_month` → `season_start_month`.
 *
 * Every window is the same control repeated, so every window reads from one set of
 * translations. Windows that each named themselves ("Active season", "Second window")
 * is exactly the inconsistency reported on #242.
 */
export function seasonFieldLabelKey(name: string): string {
  return name.replace(/^season_\d+_/, 'season_');
}

/** The four flat form values for window *i*, read from live edit state then storage. */
function seasonWindowData(task: Partial<Task>, i: number): Record<string, unknown> {
  const sd = task as Record<string, unknown>;
  const w = seasonWindows(task)[i - 1];
  const month = (mmdd: string | undefined, fallback: string): string =>
    mmdd ? String(parseInt(mmdd, 10)) : fallback;
  const day = (mmdd: string | undefined, fallback: number): number =>
    mmdd ? parseInt(mmdd.split('-')[1], 10) : fallback;
  return {
    [`season_${i}_start_month`]:
      sd[`season_${i}_start_month`] ?? month(w?.start, DEFAULT_SEASON.startMonth),
    [`season_${i}_start_day`]: sd[`season_${i}_start_day`] ?? day(w?.start, DEFAULT_SEASON.startDay),
    [`season_${i}_end_month`]: sd[`season_${i}_end_month`] ?? month(w?.end, DEFAULT_SEASON.endMonth),
    [`season_${i}_end_day`]: sd[`season_${i}_end_day`] ?? day(w?.end, DEFAULT_SEASON.endDay),
  };
}

/**
 * An optional flat `sensor_*` value from the edit state, else the loaded binding's.
 *
 * A key the edit state holds wins even when its value is `undefined`. Home Assistant's
 * text and number selectors emit `undefined` for a box the user emptied, so a `??`
 * fallback put the stored attribute, hold or unit back on save (F02-2).
 */
function flatSensor(sd: Record<string, unknown>, key: string, stored: unknown): unknown {
  return key in sd ? sd[key] : stored;
}

/**
 * The starting reading of a usage binding, as the form uses it (B08-5).
 *
 * The edit form shows the stored baseline in its box. That number belongs to the
 * entity and attribute that the stored binding reads. When the user points the
 * binding at another entity or attribute, it is a different meter, so an unchanged
 * stored number is not sent and the new meter starts from its live reading. A number
 * the user typed is kept.
 */
function formBaseline(task: Partial<Task>): unknown {
  const sd = task as Record<string, unknown>;
  const raw = sd.sensor_baseline ?? task.sensor?.baseline;
  const stored = task.sensor;
  if (stored?.baseline == null) return raw;
  // The backend stores a trimmed attribute, and no attribute reads as "".
  const attribute = String(flatSensor(sd, 'sensor_attribute', stored.attribute) ?? '').trim();
  const rebound =
    (sd.sensor_entity_id ?? stored.entity_id) !== stored.entity_id ||
    attribute !== (stored.attribute ?? '');
  // A blank box is omitted whatever this returns, so only a number matters here.
  return rebound && Number(raw) === Number(stored.baseline) ? undefined : raw;
}

/** The state that a new state rule starts with. `on` is the state that means "something
 *  needs doing" for a binary sensor (water tank low, battery almost empty, leak). */
const DEFAULT_TRIGGER_STATE = 'on';

/** The choice before the state: "is" and "is not", written as the threshold's `==`, `!=`. */
export const STATE_IS = '==';
export const STATE_IS_NOT = '!=';

/** The options of that choice, for the task form and the companion dialog. */
export function stateComparisonSelector(): Record<string, unknown> {
  return selSelect([
    { value: STATE_IS, label: t('opt.sensor_state_comparison.is') },
    { value: STATE_IS_NOT, label: t('opt.sensor_state_comparison.is_not') },
  ]);
}

/** The choice and the state that a binding holds, as the 2 form values. */
export function stateRuleValues(
  binding: Partial<Pick<SensorBinding, 'state' | 'not_state'>> | null | undefined,
): { comparison: string; state: string | undefined } {
  return binding?.not_state != null
    ? { comparison: STATE_IS_NOT, state: binding.not_state }
    : { comparison: STATE_IS, state: binding?.state };
}

/** The 2 form values as the 1 key that the binding stores. */
export function stateRuleKeys(
  comparison: unknown,
  state: string,
): Pick<SensorBinding, 'state' | 'not_state'> {
  return comparison === STATE_IS_NOT ? { not_state: state } : { state };
}

/** The state rule of a task: the live form values, else the stored binding. */
function taskStateRule(task: Partial<Task>): { comparison: string; state: string | undefined } {
  const sd = task as Record<string, unknown>;
  const stored = stateRuleValues(task.sensor);
  return {
    comparison: String(sd.sensor_state_comparison ?? stored.comparison),
    state: (sd.sensor_state as string | undefined) ?? stored.state,
  };
}

/**
 * A raw state or attribute value as the text that the backend compares
 * (`sensor_tasks.state_text`), or undefined if the panel cannot know that text. Python
 * writes `True` for a boolean. It writes `21.0` for a float that arrives here as `21`, so
 * a number, a list and a mapping are left for the user to type.
 */
// parity: state_text
export function stateText(raw: unknown): string | undefined {
  if (typeof raw === 'string') return raw;
  if (typeof raw === 'boolean') return raw ? 'True' : 'False';
  return undefined;
}

/** Whether *text* is no state for an "is not" rule. */
// parity: no_state
export function isNoState(text: string): boolean {
  return ['', 'unavailable', 'unknown'].includes(text);
}

/** What a state rule of *task* reads now, or undefined when it reads no state. */
function presentState(hass: Hass | undefined, task: Partial<Task>): string | undefined {
  const { entityId, attribute } = sensorSource(task);
  const live = hass?.states?.[entityId];
  if (!live || isNoState(live.state)) return undefined;
  const text = stateText(attribute ? live.attributes?.[attribute] : live.state)?.trim();
  return text && !isNoState(text) ? text : undefined;
}

/** What a state rule reads: an entity, and an attribute of it or `''` for its state. */
export interface StateSource {
  entityId: string;
  attribute: string;
}

/** An option of the state box: the raw text, and each name that Home Assistant shows. */
export interface KnownState {
  value: string;
  label: string;
  names: string[];
}

/**
 * The states that *sources* are known to have, as the options of the state box: both
 * states of a binary sensor or of a boolean attribute, the list that an enum entity
 * gives, and the present one. The label is the name that Home Assistant shows, or the
 * raw text if 2 entities have different names for it, as "Low" and "Open" for `on`. If 2
 * states have the same name, the raw text comes after it, as "Ready (idle)".
 */
export function knownStates(
  hass: Hass | undefined,
  sources: readonly StateSource[],
): KnownState[] {
  const known = new Map<string, KnownState>();
  for (const { entityId, attribute } of sources) {
    const live = hass?.states?.[entityId];
    if (!live) continue;
    const given = entityId.startsWith('binary_sensor.') ? ['on', 'off'] : live.attributes?.options;
    const present = attribute ? live.attributes?.[attribute] : live.state;
    const listed: unknown[] = attribute
      ? typeof present === 'boolean' ? [true, false] : []
      : Array.isArray(given) ? given : [];
    for (const raw of [...listed, present]) {
      const value = stateText(raw)?.trim();
      if (!value || isNoState(value)) continue;
      const name =
        (attribute
          ? hass?.formatEntityAttributeValue?.(live, attribute, raw)
          : hass?.formatEntityState?.(live, value)) || value;
      const names = [...new Set([...(known.get(value)?.names ?? []), name])];
      known.set(value, { value, label: names.length > 1 ? value : name, names });
    }
  }
  const all = [...known.values()];
  const shown = (label: string): number =>
    all.filter((k) => k.label.toLowerCase() === label.toLowerCase()).length;
  return all.map((k) => ({
    ...k,
    label: shown(k.label) > 1 && k.label !== k.value ? `${k.label} (${k.value})` : k.label,
  }));
}

/**
 * *text* as the raw state that it names. Home Assistant can show "Ready" for the state
 * `ready`, and the backend compares the exact text. So a text that differs from 1 known
 * state only in letter case, or that is its name, becomes that state.
 */
export function rawState(text: string, known: readonly KnownState[]): string {
  const typed = text.trim();
  if (!typed || known.some((k) => k.value === typed)) return text;
  const named = known.filter((k) =>
    [k.value, ...k.names].some((name) => name.toLowerCase() === typed.toLowerCase()),
  );
  return named.length === 1 ? named[0].value : text;
}

/** The entity and the attribute that the form reads now. */
export function sensorSource(task: Partial<Task>): StateSource {
  const sd = task as Record<string, unknown>;
  return {
    entityId: String(sd.sensor_entity_id ?? task.sensor?.entity_id ?? ''),
    attribute: String(
      flatSensor(sd, 'sensor_attribute', task.sensor?.attribute) ?? '',
    ).trim(),
  };
}

/**
 * What an edit does to the state box, as a patch for the edit state of the form.
 *
 * A user of "is not" often knows only the present state, so the box gets it when they
 * select "is not", and again when they then pick another entity or attribute. It is
 * empty when there is no present state. A text that the user typed or saved stays.
 * `sensor_state_auto` records that: it is true while the form wrote the text in the box.
 */
export function presentStateFill(
  before: Partial<Task>,
  after: Partial<Task>,
  hass: Hass | undefined,
): { sensor_state_auto: boolean; sensor_state?: string } {
  const was = taskStateRule(before);
  const rule = taskStateRule(after);
  const text = rule.state ?? DEFAULT_TRIGGER_STATE;
  const typed = text !== (was.state ?? DEFAULT_TRIGGER_STATE);
  const saved = stateRuleValues(after.sensor).state !== undefined;
  const auto = !typed && ((before as Record<string, unknown>).sensor_state_auto ?? !saved) === true;
  const from = sensorSource(before);
  const to = sensorSource(after);
  const asked =
    was.comparison !== STATE_IS_NOT ||
    from.entityId !== to.entityId ||
    from.attribute !== to.attribute;
  if (rule.comparison !== STATE_IS_NOT || !asked || (text.trim() && !auto)) {
    return { sensor_state_auto: auto };
  }
  return { sensor_state_auto: true, sensor_state: presentState(hass, after) ?? '' };
}

/**
 * Keep the state rule of a form in step with an edit, for the panel and the card. It
 * writes to *task*, the edit state after the edit: the present state for "is not", and
 * the raw state for a text that names a known one. An edit of another field changes no
 * state that the user saved. *value* is the data of the form event.
 *
 * Returns true when the state box has a new value or a new list of states to show.
 */
export function applyStateEdit(
  before: Partial<Task>,
  task: Partial<Task>,
  value: Record<string, unknown>,
  hass: Hass | undefined,
): boolean {
  if (!('sensor_state_comparison' in value) && !('sensor_entity_id' in value)) return false;
  const edit = task as Record<string, unknown>;
  // A cleared box sends no value, which the form would read as the stored state.
  if ('sensor_state' in value && value.sensor_state == null) edit.sensor_state = '';
  const [from, to] = [sensorSource(before), sensorSource(task)];
  const moved = from.entityId !== to.entityId || from.attribute !== to.attribute;
  const fill = presentStateFill(before, task, hass);
  Object.assign(edit, fill);
  if (fill.sensor_state !== undefined) return true;
  const [was, rule] = [taskStateRule(before), taskStateRule(task)];
  if (!moved && was.comparison === rule.comparison && was.state === rule.state) return false;
  const text = rule.state ?? DEFAULT_TRIGGER_STATE;
  const raw = rawState(text, knownStates(hass, [to]));
  if (raw === text) return moved;
  edit.sensor_state = raw;
  return true;
}

/**
 * Whether a state-mode binding points at a `binary_sensor`, from either representation.
 *
 * Binary sensors are the reason this mode exists and they only ever report `on`/`off`,
 * so they get a two-option picker; every other entity keeps free text because its
 * states are open-ended (`docked`, `finished`, …). Reads the live edit state's flat
 * `sensor_entity_id` first so the control swaps as soon as the entity is picked, not
 * only after a save.
 *
 * A binding that reads an `attribute` is deliberately *not* treated as binary: the
 * attribute's value is what gets compared, and that's arbitrary even on a binary sensor.
 */
export function isBinarySensorBinding(task: Partial<Task>): boolean {
  const { entityId, attribute } = sensorSource(task);
  return !attribute && entityId.startsWith('binary_sensor.');
}

/**
 * One labelled run of the task form. The panel renders each as its own `ha-form`
 * under a section heading, which is the only way to get a heading *between* two
 * fields: `ha-form` owns its rows and exposes no slot to interleave one.
 *
 * `key` names the section for the panel (heading text, and whether the section is
 * the conditional one that gets indented behind a rule). `dependent` marks a run
 * that only exists because of a choice made in the section above it.
 */
export interface TaskSchemaSection {
  /**
   * `basics` | `schedule` | `cadence` | `placement` | `completion`, or `season-<n>`
   * for the nth active-season window — one section per window, because a window
   * needs a heading and a Remove button of its own.
   */
  key: string;
  fields: FormField[];
  dependent?: boolean;
}

/** The month/day pair fields for season window *i*, as two `ha-form` grid rows. */
function seasonWindowFields(task: Partial<Task>, i: number): FormField[] {
  const data = seasonWindowData(task, i);
  // The day picker's ceiling follows the month beside it, so February can't offer a
  // 31st that the payload would silently clamp back to the 29th.
  const dayField = (name: string, month: unknown): FormField => ({
    name,
    selector: { number: { min: 1, max: daysInMonth(Number(month)), mode: 'box' } },
  });
  return [
    {
      name: '',
      type: 'grid',
      schema: [
        { name: `season_${i}_start_month`, selector: selSelect(monthOptions()) },
        dayField(`season_${i}_start_day`, data[`season_${i}_start_month`]),
      ],
    },
    {
      name: '',
      type: 'grid',
      schema: [
        { name: `season_${i}_end_month`, selector: selSelect(monthOptions()) },
        dayField(`season_${i}_end_day`, data[`season_${i}_end_month`]),
      ],
    },
  ];
}

/**
 * The choices for a task's own snooze length.
 *
 * The first choice is empty: no length of its own, so the dialog opens on its usual
 * preset and a notification uses its own length. Then one choice per fixed preset,
 * valued in hours. A length that no preset has (set through the service) gets a
 * choice of its own, so the form shows it and a save does not drop it.
 */
export function snoozeHoursOptions(current?: unknown): { value: string; label: string }[] {
  const options = [{ value: '', label: t('opt.snooze_hours.default') }];
  for (const p of SNOOZE_PRESETS) {
    const hours = snoozePresetHours(p.id);
    if (hours != null) options.push({ value: String(hours), label: t('defer.preset.' + p.id) });
  }
  const own = snoozeHoursFromForm(current);
  if (own != null && !options.some((o) => o.value === String(own))) {
    options.push({ value: String(own), label: tn('opt.snooze_hours.hours', own, { n: own }) });
  }
  return options;
}

/**
 * The snooze length a form value stands for: whole hours of 1 or more, or `null`.
 *
 * The select holds a string, and a task loaded from the backend holds a number, so
 * this takes both.
 */
export function snoozeHoursFromForm(value: unknown): number | null {
  if (typeof value === 'string' && /^\d+$/.test(value.trim())) {
    return taskSnoozeHours({ snooze_hours: Number(value.trim()) });
  }
  return taskSnoozeHours({ snooze_hours: value });
}

/**
 * The task form's fields, grouped into sections.
 *
 * {@link taskSchema} is the flattened form of exactly this, and a unit test asserts
 * the two stay identical — so the grouping can never silently add, drop or reorder
 * a field relative to the schema the payload builder and the tests are written
 * against.
 */
/** The form field that holds what 1 completion takes of the part *token*. */
export function consumableQtyField(token: string): string {
  return CONSUMABLE_QTY_PREFIX + token;
}

/** True for a per-part amount field of the consumable list. */
export function isConsumableQtyField(name: string): boolean {
  return name.startsWith(CONSUMABLE_QTY_PREFIX);
}

const CONSUMABLE_QTY_PREFIX = 'consumable_qty:';

/** The `asset_id:part_id` token of 1 consumable link. */
export function partLinkToken(link: PartLink): string {
  return `${link.asset_id}:${link.part_id}`;
}

/**
 * The `asset_id:part_id` tokens the consumable picker holds, in order: the flat
 * edit-state list once the user changed it, else the task's stored links.
 */
export function consumableLinkTokens(task: Partial<Task>): string[] {
  const flat = (task as Record<string, unknown>).consumable_links;
  if (Array.isArray(flat)) return flat.map(String);
  return consumableLinks(task).map(partLinkToken);
}

/** The flat amount field of each chosen part: the edit state's value, else the
 *  stored link's quantity. */
function consumableQtyData(task: Partial<Task>): Record<string, unknown> {
  const sd = task as Record<string, unknown>;
  const stored = new Map(consumableLinks(task).map((l) => [partLinkToken(l), l.quantity]));
  const out: Record<string, unknown> = {};
  for (const token of consumableLinkTokens(task)) {
    const field = consumableQtyField(token);
    out[field] = field in sd ? sd[field] : stored.get(token);
  }
  return out;
}

/** The flat form values of a task's consumable links: the tokens and each amount.
 *  Seeds the edit state, so a save with no edit round-trips the links unchanged. */
export function consumableFormSeed(task: Partial<Task>): Record<string, unknown> {
  return { consumable_links: consumableLinkTokens(task), ...consumableQtyData(task) };
}

/**
 * The consumable links a form state asks for, in the picker's order, ready for
 * `api.setTaskConsumables`. A blank, zero or bad amount is left out, so the part's
 * own amount decides.
 */
export function consumableLinksFromForm(task: Partial<Task>): PartLink[] {
  const amounts = consumableQtyData(task);
  const links: PartLink[] = [];
  for (const token of consumableLinkTokens(task)) {
    const cut = token.indexOf(':');
    if (cut < 1 || cut === token.length - 1) continue;
    const link: PartLink = { asset_id: token.slice(0, cut), part_id: token.slice(cut + 1) };
    // A blank or cleared field reads as 0 or NaN, and only a positive amount is kept.
    const quantity = Number(amounts[consumableQtyField(token)]);
    if (quantity > 0) link.quantity = quantity;
    links.push(link);
  }
  return links;
}

/**
 * `asset_id:part_id` options for the consumable picker (#493). It lists the
 * consumables of the device's appliances by part name, with the appliance first when
 * the device has more than 1. It also lists each linked part that those do not
 * offer, as "Part · Appliance": a link to another appliance, or a wear item, that the
 * service set. Then the picker shows that chip by name and gives it an amount field.
 * A link to a part or appliance that is gone is not listed.
 */
export function consumableOptionsFor(
  deviceAssets: Asset[],
  allAssets: Asset[],
  links: PartLink[],
): { value: string; label: string }[] {
  const multi = deviceAssets.length > 1;
  const options = new Map<string, string>();
  for (const asset of deviceAssets) {
    for (const part of asset.parts ?? []) {
      if (part.type !== 'consumable' || !part.id) continue;
      options.set(`${asset.id}:${part.id}`, multi ? `${asset.name} · ${part.name}` : part.name);
    }
  }
  for (const link of links) {
    const token = partLinkToken(link);
    if (options.has(token)) continue;
    const asset = allAssets.find((a) => a.id === link.asset_id);
    const part = asset?.parts?.find((pt) => pt.id === link.part_id);
    if (asset && part) options.set(token, `${part.name} · ${asset.name}`);
  }
  return [...options]
    .map(([value, label]) => ({ value, label }))
    .sort((a, b) => a.label.localeCompare(b.label));
}

/** A comparable key for a list of consumable links. */
export function partLinksKey(links: PartLink[]): string {
  return JSON.stringify(links.map((l) => [l.asset_id, l.part_id, l.quantity ?? null]));
}

/**
 * The consumable picker and 1 amount field for each chosen part (#493). The picker
 * lists the consumables of the task's appliance. The amount fields follow the
 * picker's order and name their part.
 */
function consumableFields(
  task: Partial<Task>,
  consumables: { value: string; label: string }[],
): FormField[] {
  const labels = new Map(consumables.map((c) => [c.value, c.label]));
  return [
    { name: 'consumable_links', selector: selSelect(consumables, true) } as FormField,
    ...consumableLinkTokens(task)
      .filter((token) => labels.has(token))
      .map(
        (token) =>
          ({
            name: consumableQtyField(token),
            label: t('field.consumable_quantity', { part: labels.get(token) as string }),
            selector: selNumber(MIN_POSITIVE_QUANTITY, 'any'),
          }) as FormField,
      ),
  ];
}

export function taskSchemaSections(
  task: Partial<Task>,
  consumables: { value: string; label: string }[] = [],
  links: { value: string; label: string }[] = [],
  tags: { value: string; label: string }[] = [],
  opts: { readOnly?: boolean; states?: KnownState[] } = {},
): TaskSchemaSection[] {
  const locked = new Set<string>((task as Task).managed_by?.locked_fields ?? []);

  // The NFC/RFID binding — offered for every task kind (a triggered task can carry a
  // tag too), and offered even when the registry is empty: `custom_value` lets the
  // user type an id straight off the sticker.
  const tagFields: FormField[] = [
    ...(!locked.has('tag_id')
      ? [{ name: 'tag_id', selector: selSelectCustom(tags) } as FormField]
      : []),
    ...(!locked.has('require_tag_scan')
      ? [{ name: 'require_tag_scan', selector: selBool() } as FormField]
      : []),
  ];

  // The "show on card" picker (appliance document/metadata links) — offered for
  // every task kind, but only when the task's appliance actually has links to show.
  const cardLinksField: FormField[] =
    links.length && !locked.has('card_links')
      ? [{ name: 'card_links', selector: selSelect(links, true) } as FormField]
      : [];

  // A triggered (condition-driven) task has no schedule to edit — its state is
  // owned by the integration that monitors the condition. Offer only the
  // unlocked descriptive fields (notes), never a recurrence/cadence editor.
  if (task.recurrence_type === 'triggered') {
    return [
      {
        key: 'basics',
        fields: [
          ...(!locked.has('name')
            ? [{ name: 'name', required: true, selector: selText() } as FormField]
            : []),
          ...(!locked.has('notes')
            ? [{ name: 'notes', selector: selText(true) } as FormField]
            : []),
        ],
      },
      {
        key: 'placement',
        fields: [
          ...(!locked.has('device_id')
            ? [{ name: 'device_id', selector: selDevice() } as FormField]
            : []),
          ...(!locked.has('area_id')
            ? [{ name: 'area_id', selector: selArea() } as FormField]
            : []),
          ...tagFields,
          ...(!locked.has('labels')
            ? [{ name: 'labels', selector: selLabel(true) } as FormField]
            : []),
          ...cardLinksField,
        ],
      },
    ];
  }

  const isFloating = task.recurrence_type === 'floating';
  const isFixed = task.recurrence_type === 'fixed';
  // A one-off (do-once) task has no cadence at all — just a single due date.
  const isOneOff = task.recurrence_type === 'one-off';
  // A sensor-based task has no clock cadence — its due-state comes from a bound
  // numeric sensor. Show the binding fields instead of interval/unit/freq.
  const isSensor = task.recurrence_type === 'sensor';
  // A season restricts a repeating date to part of the year, so only the two kinds
  // that compute one from a calendar offer it.
  const seasonOffered = (isFloating || isFixed) && !locked.has('active_season');

  // A fixed task's rule, and whether the plain controls can show it. When they
  // cannot ("the first Tuesday of each month"), Repeats and Every are greyed out and
  // the rule text is the only way to change it; see rrule.ts.
  const fixedRule = isFixed ? taskRule(task) : '';
  const fixedSimple = isFixed ? parseSimple(fixedRule) : null;
  const ruleIsSimple = !isFixed || fixedSimple !== null;
  // "Monthly on": the start date's day, or its weekday in the month, as a calendar
  // app offers it. It needs a start date to name the choices.
  const anchorDate = isFixed ? anchorDay(task.anchor) : null;
  const monthByField: FormField[] =
    fixedSimple?.freq === 'MONTHLY' && anchorDate
      ? [
          {
            name: 'month_by',
            selector: selSelect(
              monthlyChoices(anchorDate, fixedSimple.monthBy).map((value) => ({
                value: value || MONTH_BY_DAY,
                label: monthByText(value, anchorDate, getLanguage()),
              })),
            ),
          },
        ]
      : [];
  const cadenceSubFields: FormField[] = isOneOff || isSensor
    ? []
    : isFixed
    ? [
        ...(!locked.has('rrule')
          ? [
              { name: 'interval', selector: selNumber(1), disabled: !ruleIsSimple },
              {
                name: 'freq',
                disabled: !ruleIsSimple,
                selector: selSelect([
                  { value: 'DAILY', label: t('opt.freq.daily') },
                  { value: 'WEEKLY', label: t('opt.freq.weekly') },
                  { value: 'MONTHLY', label: t('opt.freq.monthly') },
                  { value: 'YEARLY', label: t('opt.freq.yearly') },
                ]),
              },
              ...monthByField,
            ]
          : []),
      ]
    : [
        ...(!locked.has('interval') ? [{ name: 'interval', selector: selNumber(1) }] : []),
        ...(!locked.has('unit') ? [{ name: 'unit', selector: selUnit() }] : []),
      ];
  const cadence: FormField | null =
    cadenceSubFields.length > 0 ? { name: '', type: 'grid', schema: cadenceSubFields } : null;

  // Sensor-based task: an entity picker, a mode toggle, and the mode's fields. The
  // current mode comes from the live edit state (flat `sensor_mode`) or the loaded
  // task's binding, defaulting to usage. Comparison labels are language-neutral
  // symbols, so they need no translation.
  const sd = task as Record<string, unknown>;
  const sensorMode =
    (sd.sensor_mode as string | undefined) ?? task.sensor?.mode ?? 'usage';
  // Whether the time backstop's fields are showing. The live switch wins; a task
  // loaded for editing infers it from whether it actually carries a backstop, so an
  // existing "every 300 h or 6 months" task opens with the switch already on.
  const backstopOn = backstopEnabled(task);
  // A locked binding is its owner's: a declarative companion rewrites it from its own
  // trigger on every pass, so the form offers none of its parts.
  const sensorFields: FormField[] = isSensor && !locked.has('sensor')
    ? [
        { name: 'sensor_entity_id', required: true, selector: selEntity({}) },
        {
          name: 'sensor_mode',
          selector: selSelect([
            { value: 'usage', label: t('opt.sensor_mode.usage') },
            { value: 'threshold', label: t('opt.sensor_mode.threshold') },
            { value: 'state', label: t('opt.sensor_mode.state') },
            { value: 'availability', label: t('opt.sensor_mode.availability') },
            // Last, like the declarative companion dialog's own list: the four above
            // each answer one plain question, and a user who wants one of those must
            // not have to read past Jinja to find it. A template binding is
            // admin-only, so a view-only user gets it only on a task that has one.
            ...(opts.readOnly && sensorMode !== 'template'
              ? []
              : [{ value: 'template', label: t('opt.sensor_mode.template') }]),
          ]),
        },
        // Availability watches for the entity to go away, so it has no condition of
        // its own — only the hold and the auto-clear the edge modes share. Listed
        // before `state` because an availability task opened for editing must not
        // fall through to another mode's fields: the save would stamp that mode's
        // keys onto the binding and the backend rejects them.
        ...(sensorMode === 'availability'
          ? [
              { name: 'sensor_for', selector: selNumber(0) } as FormField,
              { name: 'sensor_clear_on_recover', selector: selBool() } as FormField,
            ]
          : sensorMode === 'template'
          ? [
              // Multiline: a trigger template is one expression, but it runs long and
              // a single-line box hides its own tail. No attribute box — the backend
              // rejects one in this mode, because a template reads
              // `attributes.<key>` itself.
              {
                name: 'sensor_template',
                required: true,
                selector: selText(true),
              } as FormField,
              { name: 'sensor_for', selector: selNumber(0) } as FormField,
              { name: 'sensor_clear_on_recover', selector: selBool() } as FormField,
            ]
          : sensorMode === 'state'
          ? [
              {
                name: 'sensor_state_comparison',
                required: true,
                selector: stateComparisonSelector(),
              } as FormField,
              // A binary sensor only ever reports on/off, so offer those directly
              // rather than making the user type a magic word. Any other entity gets
              // the states that it is known to have, and accepts a typed one, so
              // `docked` / `finished` stay reachable.
              {
                name: 'sensor_state',
                required: true,
                selector: isBinarySensorBinding(task)
                  ? selSelect([
                      { value: 'on', label: t('opt.sensor_state.on') },
                      { value: 'off', label: t('opt.sensor_state.off') },
                    ])
                  : selSelectCustom(opts.states ?? []),
              } as FormField,
              { name: 'sensor_for', selector: selNumber(0) } as FormField,
              { name: 'sensor_clear_on_recover', selector: selBool() } as FormField,
            ]
          : sensorMode === 'threshold'
          ? [
              {
                name: 'sensor_comparison',
                selector: selSelect([
                  { value: '>=', label: '≥' },
                  { value: '<=', label: '≤' },
                  { value: '>', label: '>' },
                  { value: '<', label: '<' },
                  { value: '==', label: '=' },
                  { value: '!=', label: '≠' },
                ]),
              } as FormField,
              // Step 'any', as in the declarative dialog: a threshold such as 25.5 is
              // valid, and step 1 flags it as invalid (F02-7).
              {
                name: 'sensor_value',
                required: true,
                selector: { number: { mode: 'box', step: 'any' } },
              },
              { name: 'sensor_for', selector: selNumber(0) },
              { name: 'sensor_clear_on_recover', selector: selBool() } as FormField,
            ]
          : [
              // Step 'any' gives a decimal target (2.5 m3) and a keypad with a
              // decimal key on iPhone (F02-7).
              { name: 'sensor_target', required: true, selector: selNumber(0, 'any') } as FormField,
              { name: 'sensor_unit', selector: selText() } as FormField,
              // Where the meter counts from. Left blank, Home Keeper anchors at the
              // sensor's reading when you save — the original behaviour, and still the
              // common case. Filled in, it says "the last service happened at this
              // reading", so a task created for a car serviced 3,000 miles ago starts
              // 3,000 miles in instead of a whole interval late. Bare number selector
              // rather than `selNumber(0)`: that helper pins `min: 0`, and neither the
              // backend (`_finite_float`, no range gate) nor a real meter agrees — a
              // net-energy or temperature sensor reads below zero, and a stored float
              // like 660.5 must stay re-savable.
              {
                name: 'sensor_baseline',
                selector: { number: { mode: 'box', step: 'any' } },
              } as FormField,
              // The time backstop, behind its own switch. A real service interval is
              // usually "every N hours *or* every M months", and without the second
              // half a machine that sits idle never comes due — but a pure meter is
              // just as legitimate, so the three fields only appear once you ask for
              // them. (They used to be always-visible with the interval doubling as
              // its own off switch at 0, which read as three mandatory fields you had
              // to know to neutralise.)
              { name: 'sensor_backstop_on', selector: selBool() } as FormField,
              ...(backstopOn
                ? [
                    { name: 'sensor_also_every', selector: selNumber(1) } as FormField,
                    {
                      name: 'sensor_also_unit',
                      selector: selSelect([
                        { value: 'days', label: t('opt.unit.days') },
                        { value: 'weeks', label: t('opt.unit.weeks') },
                        { value: 'months', label: t('opt.unit.months') },
                      ]),
                    } as FormField,
                    {
                      name: 'sensor_combinator',
                      selector: selSelect([
                        { value: 'any', label: t('opt.sensor_combinator.any') },
                        { value: 'all', label: t('opt.sensor_combinator.all') },
                      ]),
                    } as FormField,
                  ]
                : []),
            ]),
        // Every mode but `template` reads an optional attribute in place of the
        // state. `normalize_sensor` *rejects* one in template mode, because a
        // template reads `attributes.<key>` itself and a second, invisible hop would
        // change what `{{ state }}` means inside it. Offering the box there is the
        // #230 bug in a new place: the save comes back "sensor.attribute is not valid
        // for a template-mode sensor task".
        ...(sensorMode === 'template'
          ? []
          : [{ name: 'sensor_attribute', selector: selText() } as FormField]),
      ]
    : [];

  const basics: FormField[] = [
    ...(!locked.has('name')
      ? [{ name: 'name', required: true, selector: selText() } as FormField]
      : []),
    ...(!locked.has('notes') ? [{ name: 'notes', selector: selText(true) } as FormField] : []),
  ];

  // "How does this repeat?" — the one choice every field below it depends on.
  const schedule: FormField[] = [
    ...(!locked.has('recurrence_type')
      ? [
          {
            name: 'recurrence_type',
            selector: selSelect([
              { value: 'floating', label: t('opt.recurrence.floating') },
              { value: 'fixed', label: t('opt.recurrence.fixed') },
              { value: 'one-off', label: t('opt.recurrence.one-off') },
              { value: 'sensor', label: t('opt.recurrence.sensor') },
            ]),
          } as FormField,
        ]
      : []),
  ];

  // A fixed task's start, its rule text and "Last completed". A section of its own
  // so the panel can put the day buttons between Repeats/Every and these; `ha-form`
  // offers no slot between its own rows.
  const ruleSection: FormField[] = [
    ...(isFixed && !locked.has('anchor')
      ? [{ name: 'anchor', selector: selDateTime() } as FormField]
      : []),
    // The rule text, behind a disclosure: most people never open it, and it is open
    // from the start when the rule is one only the text can show.
    ...(isFixed && !locked.has('rrule')
      ? [
          {
            name: 'rule_advanced',
            type: 'expandable',
            flatten: true,
            title: t('rule.advanced'),
            expanded: !ruleIsSimple,
            schema: [{ name: 'rrule', selector: selText() }],
          } as FormField,
        ]
      : []),
  ];

  // "Last completed" seeds the first history entry. For a scheduled task that
  // places the first due date; for a *sensor* task it anchors the time backstop
  // (`sensor.also_every`), so "every 10,000 mi or 12 months" starts its calendar
  // half where the meter half starts rather than restarting today. `build_task`
  // has always handled the sensor case (recording history without arming) — only
  // this predicate hid the field.
  const lastCompleted: FormField[] =
    !task.id && !isOneOff && !locked.has('last_completed')
      ? [{ name: 'last_completed', selector: selDateTime() } as FormField]
      : [];

  // Everything the recurrence choice reveals. Rendered indented behind a rule, so
  // "these exist because of the answer above" is visible rather than inferred.
  const cadenceSection: FormField[] = [
    ...(cadence ? [cadence] : []),
    ...sensorFields,
    ...(isOneOff && !locked.has('due')
      ? [{ name: 'due', selector: selDateTime() } as FormField]
      : []),
    ...(isFixed ? [] : lastCompleted),
  ];

  // Where the task hangs off the house: a device, a room, a sticker, a consumable.
  const placement: FormField[] = [
    ...(!locked.has('device_id') ? [{ name: 'device_id', selector: selDevice() } as FormField] : []),
    // A task's *own* area, independent of any device. A task with an attached device
    // already inherits that device's area for grouping and filtering (see
    // `taskAreaId`), but a device-less task had no way to be placed in a room at all —
    // the panel grouped it under "Unassigned" with no control to fix it, even though
    // `area_id` has always been a first-class field on the service API. Setting it
    // here overrides the inherited value; clearing it falls back to the device's area.
    ...(!locked.has('area_id') ? [{ name: 'area_id', selector: selArea() } as FormField] : []),
    // Bind an NFC/RFID tag, and optionally make scanning it the *only* way to
    // complete the task. Sits with the other attachment fields — a tag is one more
    // physical thing the task hangs off, like a device or a room.
    ...tagFields,
    // Link the task to appliance consumables so completing it draws down each
    // part's stock (and fires the low-stock reorder event). Only offered when the
    // appliance has at least 1 consumable. Each chosen part gets its own amount
    // (#493); an empty amount keeps the part's own "Used per completion". A buy
    // reminder takes no link: its completion restocks the part.
    ...(consumables.length && !locked.has('consumable_link') && !isBuyTask(task as Task)
      ? consumableFields(task, consumables)
      : []),
    ...(!locked.has('labels') ? [{ name: 'labels', selector: selLabel(true) } as FormField] : []),
    ...cardLinksField,
  ];

  // What happens when someone taps Done.
  const completion: FormField[] = [
    ...(!locked.has('completion_detail')
      ? [
          {
            name: 'completion_detail',
            selector: selSelect([
              { value: 'none', label: t('opt.completion_detail.none') },
              { value: 'optional', label: t('opt.completion_detail.optional') },
              { value: 'required', label: t('opt.completion_detail.required') },
            ]),
          } as FormField,
        ]
      : []),
    ...(!locked.has('snooze_hours')
      ? [
          {
            name: 'snooze_hours',
            selector: selSelect(snoozeHoursOptions(task.snooze_hours)),
          } as FormField,
        ]
      : []),
  ];

  // One section per active-season window, each holding the same two rows. A window
  // is a section rather than a run of fields so the panel can head it ("Season 1")
  // and offer Remove beside it — `ha-form` has no slot between its own rows.
  // The switch and the windows it reveals are one run, so the switch is its own
  // section directly above them rather than a field lost at the end of the cadence:
  // with `anchor` and "Last completed" in between, the control and what it controls
  // sat on opposite sides of the form.
  const seasons: TaskSchemaSection[] = seasonOffered
    ? [
        { key: 'season', fields: [{ name: 'season_on', selector: selBool() }] },
        ...(seasonEnabled(task)
          ? Array.from({ length: seasonCount(task) }, (_, i) => ({
              key: `season-${i + 1}`,
              fields: seasonWindowFields(task, i + 1),
            }))
          : []),
      ]
    : [];

  return [
    { key: 'basics', fields: basics },
    { key: 'schedule', fields: schedule },
    { key: 'cadence', fields: cadenceSection, dependent: true },
    ...(isFixed
      ? [{ key: 'rule', fields: [...ruleSection, ...lastCompleted], dependent: true }]
      : []),
    ...seasons,
    { key: 'placement', fields: placement },
    { key: 'completion', fields: completion },
  ];
}

/**
 * Every field name a schema offers, including those nested inside a `grid` group.
 */
export function schemaFieldNames(schema: FormField[]): string[] {
  return schema.flatMap((f) =>
    f.schema ? schemaFieldNames(f.schema) : f.name ? [f.name] : [],
  );
}

/**
 * The slice of *data* belonging to *schema* — the seed for one section's `ha-form`.
 *
 * `ha-form` emits its entire `data` object on every change, so a section seeded with
 * the whole form would re-assert a stale snapshot of every other section each time
 * it changed. Narrowing the seed makes each section's event carry only that
 * section's fields, which is also what lets the panel's change handler tell "this
 * field was set to nothing" apart from "this field is not in this section".
 */
export function pickFormData(
  data: Record<string, unknown>,
  schema: FormField[],
): Record<string, unknown> {
  const picked: Record<string, unknown> = {};
  for (const name of schemaFieldNames(schema)) {
    if (name in data) picked[name] = data[name];
  }
  return picked;
}

/**
 * The task form's fields as one flat schema — the order the payload builder, the
 * saved task and the tests are all written against. Kept as the flattening of
 * {@link taskSchemaSections} so the two can never disagree.
 */
export function taskSchema(
  task: Partial<Task>,
  consumables: { value: string; label: string }[] = [],
  links: { value: string; label: string }[] = [],
  tags: { value: string; label: string }[] = [],
  states: KnownState[] = [],
): FormField[] {
  return taskSchemaSections(task, consumables, links, tags, { states }).flatMap((s) => s.fields);
}

/**
 * Whether the task form would open with no fields in it at all.
 *
 * A `managed_by` block strips its `locked_fields` from every section above, so a
 * companion that claims the whole task leaves a form with nothing to edit — and an
 * Edit button that opens an empty drawer. The task page asks this before it draws one.
 *
 * Built on {@link taskSchemaSections} rather than on a second reading of
 * `locked_fields`: which fields a task kind offers is this module's answer to give, and
 * a guard that worked it out separately would be free to disagree with the form it
 * guards.
 *
 * Every list is required, unlike on {@link taskSchema}. Two of them decide whether a
 * field exists at all — the consumable picker and the card-links picker appear only
 * when there is something to pick — so a caller that let one default to empty would be
 * asking about a shorter form than the one the drawer is about to build, and could
 * withhold Edit from a task that still had a picker to offer.
 */
export function taskFormIsEmpty(
  task: Partial<Task>,
  consumables: { value: string; label: string }[],
  links: { value: string; label: string }[],
  tags: { value: string; label: string }[],
): boolean {
  return taskSchemaSections(task, consumables, links, tags).every((s) => !s.fields.length);
}

/**
 * A fixed task's rule. A task loaded from the store has `rrule`; a form state or an
 * old record may carry only the legacy `freq`/`interval`, which mean the plain rule.
 */
export function taskRule(task: Partial<Task>): string {
  if (task.rrule) return task.rrule;
  return buildSimple({
    freq: (SIMPLE_FREQS as readonly string[]).includes(task.freq ?? '')
      ? (task.freq as SimpleFreq)
      : 'DAILY',
    interval: Math.max(1, Number(task.interval) || 1),
    byday: [],
  });
}

/**
 * The rule a form state describes. The panel keeps `rrule` in step with Repeats and
 * Every as they change (see panel-rule.ts), but the card's single `ha-form` has no
 * such hook: there a changed Repeats or Every only updates `freq`/`interval`. So a
 * simple rule takes them from the form; a custom rule is the text as typed.
 */
export function formRule(task: Partial<Task>): string {
  const rule = taskRule(task);
  const simple = parseSimple(rule);
  if (!simple) return rule;
  const freq = (SIMPLE_FREQS as readonly string[]).includes(task.freq ?? '')
    ? task.freq
    : simple.freq;
  const interval = Math.max(1, Number(task.interval) || simple.interval);
  const monthBy = monthByOf(task) ?? simple.monthBy ?? '';
  if (freq === simple.freq && interval === simple.interval && monthBy === (simple.monthBy ?? '')) {
    return rule;
  }
  return withSimpleChange(rule, { freq, interval, monthBy });
}

/** The form's "Monthly on" value for the day of the month, which `ha-select` needs. */
export const MONTH_BY_DAY = 'DAY';

/** The form's "Monthly on" choice as a rule `BYDAY` (`''` for the day), or `undefined`. */
export function monthByOf(task: Partial<Task>): string | undefined {
  const value = (task as Record<string, unknown>).month_by;
  if (value == null) return undefined;
  return value === MONTH_BY_DAY ? '' : String(value);
}

/** The form fields a fixed rule sets: Repeats, Every and "Monthly on". */
export function ruleFormFields(rule: string): Record<string, unknown> {
  const simple = parseSimple(rule);
  return simple
    ? { freq: simple.freq, interval: simple.interval, month_by: simple.monthBy || MONTH_BY_DAY }
    : {};
}

/**
 * Keep a fixed task's rule and its Repeats/Every in step after one form change, for
 * a form that reports all its fields at once (the card's single `ha-form`).
 *
 * Whichever side the user touched wins: a changed rule text sets Repeats and Every
 * from it, and a changed Repeats or Every rewrites a simple rule. The panel does the
 * same through `panel-rule.ts`, one section at a time.
 */
export function reconcileRuleEdit(
  prev: Partial<Task>,
  next: Partial<Task>,
): Partial<Task> {
  if (next.recurrence_type !== 'fixed') return next;
  const prevRule = taskRule(prev);
  if (next.rrule != null && next.rrule !== '' && next.rrule !== prevRule) {
    return { ...next, ...ruleFormFields(next.rrule) } as Partial<Task>;
  }
  const rule = withSimpleChange(prevRule, {
    freq: next.freq,
    interval: next.interval,
    monthBy: monthByOf(next),
  });
  return { ...next, rrule: rule, ...ruleFormFields(rule) } as Partial<Task>;
}

/**
 * `interval`, `freq` and `rrule` for the form.
 *
 * For a fixed task the Repeats and Every controls are *read from the rule*, so a
 * rule typed into the text box shows up in them. A custom rule leaves them at what
 * it would reset to, greyed out. Other kinds keep their own `interval`.
 */
function fixedFormFields(task: Partial<Task>): Record<string, unknown> {
  if (task.recurrence_type !== 'fixed') {
    return {
      interval: task.interval ?? 1,
      freq: task.freq ?? 'DAILY',
      rrule: task.rrule ?? '',
    };
  }
  const rule = taskRule(task);
  const simple = parseSimple(rule) ?? parseSimple(resetToSimple(rule));
  return {
    interval: simple?.interval ?? 1,
    freq: simple?.freq ?? 'WEEKLY',
    month_by: simple?.monthBy || MONTH_BY_DAY,
    rrule: rule,
  };
}

/** Map a task onto the `ha-form` data object (selector-shaped values). */
export function taskFormData(task: Partial<Task>): Record<string, unknown> {
  // The edit state spreads flat `sensor_*` fields onto the task as the user edits;
  // read them back here so the form reflects the live mode/values, not just a loaded
  // task's nested binding.
  const sd = task as Record<string, unknown>;
  return {
    name: task.name ?? '',
    notes: task.notes ?? '',
    recurrence_type: task.recurrence_type ?? 'floating',
    ...fixedFormFields(task),
    unit: task.unit ?? 'months',
    anchor: isoToHaDateTime(task.anchor) ?? (task.id ? '' : isoToHaDateTime(new Date().toISOString())),
    // A new one-off defaults its due date to now; an existing one shows its stored due.
    due: isoToHaDateTime(task.due) ?? (task.id ? '' : isoToHaDateTime(new Date().toISOString())),
    last_completed: isoToHaDateTime(task.last_completed) ?? '',
    // Sensor binding flattened to form fields; assembled back in buildTaskPayload.
    // The live edit state already holds flat `sensor_*` values (the form mutates
    // them), so prefer those and fall back to a loaded task's nested binding.
    sensor_entity_id: sd.sensor_entity_id ?? task.sensor?.entity_id ?? '',
    sensor_mode: sd.sensor_mode ?? task.sensor?.mode ?? 'usage',
    sensor_target: sd.sensor_target ?? task.sensor?.target ?? undefined,
    sensor_value: sd.sensor_value ?? task.sensor?.value ?? undefined,
    sensor_comparison: sd.sensor_comparison ?? task.sensor?.comparison ?? '>=',
    sensor_state_comparison: taskStateRule(task).comparison,
    sensor_state: taskStateRule(task).state ?? DEFAULT_TRIGGER_STATE,
    // Off by default, except in availability mode: `normalize_sensor` defaults *that*
    // mode's flag to True (a device coming back is the recovery signal), so a box
    // seeded unchecked would misreport what the backend would store, and — since the
    // payload sends this mode's flag as a real boolean — saving would turn it off.
    sensor_clear_on_recover:
      sd.sensor_clear_on_recover ??
      task.sensor?.clear_on_recover ??
      (sd.sensor_mode ?? task.sensor?.mode) === 'availability',
    sensor_for: flatSensor(sd, 'sensor_for', task.sensor?.for_seconds) ?? 0,
    sensor_attribute: flatSensor(sd, 'sensor_attribute', task.sensor?.attribute) ?? '',
    sensor_unit: flatSensor(sd, 'sensor_unit', task.sensor?.unit) ?? '',
    sensor_baseline: sd.sensor_baseline ?? task.sensor?.baseline ?? undefined,
    sensor_backstop_on: backstopEnabled(task),
    // Seeded rather than left at 0 so switching the backstop on gives a working rule
    // straight away instead of three fields that quietly do nothing until you notice
    // the interval is zero.
    sensor_also_every:
      sd.sensor_also_every ?? task.sensor?.also_every?.interval ?? DEFAULT_BACKSTOP_INTERVAL,
    sensor_also_unit: sd.sensor_also_unit ?? task.sensor?.also_every?.unit ?? 'months',
    sensor_combinator: sd.sensor_combinator ?? task.sensor?.combinator ?? 'any',
    device_id: task.device_id ?? undefined,
    area_id: task.area_id ?? undefined,
    // `undefined`, not '' — an unbound tag must leave the combo box empty rather
    // than pre-selecting a blank option.
    tag_id: task.tag_id ?? undefined,
    require_tag_scan: task.require_tag_scan ?? false,
    // The select holds strings; '' is "no length of its own".
    snooze_hours: String(snoozeHoursFromForm(task.snooze_hours) ?? ''),
    season_on: seasonEnabled(task),
    // How many windows the form shows. Every window's four values are flattened
    // alongside it (`season_1_start_month`, …) and assembled back in buildTaskPayload.
    season_count: seasonCount(task),
    ...Object.assign(
      {},
      ...Array.from({ length: seasonCount(task) }, (_, i) => seasonWindowData(task, i + 1)),
    ),
    // Consumable links as `asset_id:part_id` tokens, plus 1 flat amount field for
    // each. The live edit state holds the flat values once the user changes them;
    // else they come from the task's stored links.
    ...consumableFormSeed(task),
    labels: task.labels ?? [],
    // The card-link picker holds `asset_id:entry_id` tokens. `cardLinkTokens`
    // accepts either the stored `{asset_id, entry_id}` objects (a freshly loaded
    // task) or the flat token strings the form mutates onto the edit state.
    card_links: cardLinkTokens(task),
    completion_detail: task.completion_detail ?? 'none',
  };
}

/**
 * The values that decide **which fields the task form shows**: the recurrence kind, the
 * sensor mode, whether the time backstop is on, whether a state binding points at a
 * binary sensor (which swaps its value control), and the attached device (which scopes
 * the consumable and card-link pickers). Serialized into one comparable key.
 *
 * The form's `value-changed` handler re-renders only when this key moves, and it must
 * compare like with like: both sides run through `taskFormData`, so a default the
 * *form* seeded (an unset `sensor_mode` shows as 'usage') can never read as a change
 * against an edit state that simply doesn't carry the field. Comparing the raw edit
 * state against form values did exactly that, and re-rendered on the first unrelated
 * character typed into a task's name — which replaced the field mid-word, dropped
 * focus to `<body>`, and handed the rest of the keystrokes to Home Assistant's global
 * one-letter shortcuts (`d` device search, `a` Assist, `e`/`c`/`m`).
 *
 * Accepts either shape the two sides come in — a task (nested `sensor` binding) or the
 * flat `sensor_*` form values — because `taskFormData` reads both.
 */
export function taskFormSchemaKey(task: Partial<Task> | Record<string, unknown>): string {
  const d = taskFormData(task as Partial<Task>);
  return JSON.stringify([
    d.recurrence_type,
    d.sensor_mode,
    d.sensor_backstop_on,
    d.season_on,
    // How many season windows are shown, and each one's two months — the months
    // because a day picker's ceiling follows the month beside it (February offers 29
    // days, not 31), so changing a month has to rebuild that row.
    d.season_on
      ? Array.from({ length: Number(d.season_count) }, (_, i) => [
          d[`season_${i + 1}_start_month`],
          d[`season_${i + 1}_end_month`],
        ])
      : null,
    // State mode's value control follows the bound entity: an on/off picker for a
    // binary sensor, free text for anything else. This predicate reads the flat and the
    // nested binding itself, so it needs no normalizing pass of its own.
    isBinarySensorBinding(task as Partial<Task>),
    // No device, a cleared picker and a blank string all mean "unattached", so they all
    // have to land on the same value here.
    d.device_id || null,
    // Each chosen consumable shows its own amount field.
    d.consumable_links,
    // A fixed task shows "Monthly on" only for a monthly rule, and names its choices
    // from the start date, so both change the fields.
    d.recurrence_type === 'fixed' ? d.freq : null,
    d.recurrence_type === 'fixed' && d.freq === 'MONTHLY'
      ? anchorDay((task as Partial<Task>).anchor)?.toISOString() ?? null
      : null,
  ]);
}

/**
 * A copy of *task*, seeded into the **create** drawer.
 *
 * Duplication answers "ten near-identical tasks" (#279): the copy keeps the *rule* —
 * recurrence, cadence, sensor binding, placement, labels, card links, capture mode and
 * the fields that mode makes mandatory — and drops this task's identity, its record of
 * what happened, and any binding to one physical object.
 *
 * Built as an **allowlist**, the same discipline `buildTaskPayload` follows, so a
 * field added to `Task` later cannot leak into a copy by simply existing.
 *
 * Three of the omissions are load-bearing rather than tidiness, because the copy has
 * no `id` and the marshalling below treats an id-less task as a creation:
 *
 * - `last_completed` — `buildTaskPayload` emits it *only* when `!task.id`, which is
 *   never true on the edit path and always true here. Carried over, every copy would
 *   be born back-dated to the original's last completion, and the recurrence engine
 *   would derive `next_due` from it.
 * - `sensor.baseline` — the meter anchor. Carried over, the copy counts from the
 *   original machine's reading instead of stamping the live one; leaving it unset is
 *   the documented "anchor at the current reading" behaviour a new task gets.
 * - `tag_id` / `require_tag_scan` — one sticker completes one task. A second task
 *   claiming the same tag is not a copied setting, it is a collision.
 *
 * `source` is likewise omitted, and that is why `consumable_links` and the amounts
 * are passed as flat form values: `taskFormData` renders the picker from `source`
 * but `_submitForm` reads only the flat keys, so seeding `source` would show links
 * the save never applies.
 */
export function duplicateTaskSeed(task: Task): Partial<Task> {
  // Shallow-copy the binding minus its anchor. Sharing the reference and deleting the
  // key would reach through and mutate the source task still held in `_tasks`.
  const sensor = task.sensor
    ? (({ baseline: _baseline, ...rest }) => rest)(task.sensor)
    : undefined;
  const seed: Record<string, unknown> = {
    name: t('duplicate.copyName', { name: task.name }),
    notes: task.notes ?? '',
    recurrence_type: task.recurrence_type,
    interval: task.interval,
    unit: task.unit,
    freq: task.freq,
    // The rule is the schedule. Moved dates are this task's own history of the city
    // moving a pickup, so the copy starts without them.
    rrule: task.rrule,
    anchor: task.anchor,
    // A one-off's `due` *is* its rule, so it rides along. `taskFormData` would
    // otherwise default an id-less task to now and quietly move the deadline.
    due: task.due,
    device_id: task.device_id ?? null,
    area_id: task.area_id ?? null,
    labels: [...(task.labels ?? [])],
    card_links: cardLinkTokens(task),
    completion_detail: task.completion_detail ?? 'none',
    // Capture mode is two fields, not one: `completion_detail` says whether anything
    // is mandatory, this says which. Carrying only the first made a copy of a task
    // requiring a note and a photo come out requiring the default note alone — a copy
    // that behaves differently from its original, which is the one thing duplication
    // must not do. The form renders no control for it, so it rides along untouched.
    completion_required_fields: [...(task.completion_required_fields ?? [])],
    ...consumableFormSeed(task),
    snooze_hours: taskSnoozeHours(task),
    // The season is part of the rule. Without it, a copy of a seasonal task is due
    // all year (F02-4). Copy each window, so the copy shares no object with the
    // source task.
    active_season: seasonWindows(task).map((w) => ({ ...w })),
    // The copy starts with the same steps, none of them done. The form has no control
    // for them.
    steps: taskSteps(task).map((s) => ({ text: s.text, indent: stepIndent(s) })),
  };
  if (sensor) seed.sensor = sensor;
  return seed as Partial<Task>;
}

/**
 * The `asset_id:entry_id` tokens for a task's chosen card links. Tolerates both
 * shapes the field passes through: the persisted `{asset_id, entry_id}` objects and
 * the flat token strings the `ha-form` select emits as the user edits.
 */
export function cardLinkTokens(task: Partial<Task>): string[] {
  const raw = (task as Record<string, unknown>).card_links;
  if (!Array.isArray(raw)) return [];
  return raw
    .map((entry) => {
      if (typeof entry === 'string') return entry;
      const e = entry as { asset_id?: string; entry_id?: string };
      return e.asset_id && e.entry_id ? `${e.asset_id}:${e.entry_id}` : '';
    })
    .filter(Boolean);
}

/**
 * Parse `asset_id:entry_id` card-link tokens back into stored reference objects.
 * Splits on the first `:` — safe because asset/document/metadata ids are UUIDs
 * (server- or `crypto.randomUUID`-generated) and never contain a colon. The bounds
 * check drops a malformed token rather than emitting an empty id half.
 */
export function cardLinksFromTokens(tokens: string[]): { asset_id: string; entry_id: string }[] {
  const out: { asset_id: string; entry_id: string }[] = [];
  for (const tok of tokens) {
    const i = tok.indexOf(':');
    if (i <= 0 || i >= tok.length - 1) continue;
    out.push({ asset_id: tok.slice(0, i), entry_id: tok.slice(i + 1) });
  }
  return out;
}

/**
 * Build the add/update payload from the edit state. A triggered task sends only
 * descriptive fields (sending recurrence/interval would make the backend
 * recompute next_due and re-arm a dormant task); `last_completed` seeds the
 * first due date only on creation.
 */
export function buildTaskPayload(task: Partial<Task>): Partial<Task> {
  let payload: Partial<Task>;
  if (task.recurrence_type === 'triggered') {
    payload = {
      name: task.name,
      notes: task.notes || '',
      device_id: task.device_id || null,
    };
  } else if (task.recurrence_type === 'sensor') {
    // A sensor task carries a `sensor` binding instead of a clock cadence; the form
    // holds its parts as flat `sensor_*` fields, assembled here.
    const sd = task as Record<string, unknown>;
    const mode = ((sd.sensor_mode as SensorMode) || task.sensor?.mode || 'usage') as SensorMode;
    const sensor: SensorBinding = {
      entity_id: String(sd.sensor_entity_id ?? task.sensor?.entity_id ?? ''),
      mode,
    };
    // Not in template mode: the form offers no box there, and the backend rejects
    // the key rather than ignoring it, so an attribute left in edit state from
    // another mode would fail the save.
    const attribute =
      mode === 'template'
        ? ''
        : String(flatSensor(sd, 'sensor_attribute', task.sensor?.attribute) ?? '').trim();
    if (attribute) sensor.attribute = attribute;
    if (mode === 'usage') {
      sensor.target = Number(sd.sensor_target ?? task.sensor?.target) || 0;
      const unit = String(flatSensor(sd, 'sensor_unit', task.sensor?.unit) ?? '').trim();
      if (unit) sensor.unit = unit;
      // The meter's starting point. Only sent when the box actually holds a number:
      // blank on create means "anchor at the live reading" (the backend leaves
      // `baseline` unset for the watcher to stamp), and blank on edit is preserved
      // by `merge_update`. Note the deliberate absence of the `|| 0` fallback used
      // for `target` above — 0 is a *valid* baseline (a brand-new hour meter) and
      // that idiom would turn a cleared box into a real anchor at zero.
      //
      // On edit, the box is seeded with the stored baseline. Sent back unchanged, it
      // reads as an explicit choice, so `merge_update` cannot re-baseline when the
      // entity changes, and it reverts a completion that re-stamped the baseline
      // while the form was open. So send it only when the user changed it (F02-3).
      const rawBaseline = formBaseline(task);
      if (
        rawBaseline != null &&
        rawBaseline !== '' &&
        Number.isFinite(Number(rawBaseline)) &&
        !(task.id && Number(rawBaseline) === task.sensor?.baseline)
      )
        sensor.baseline = Number(rawBaseline);
      // The backstop applies only when its switch is on; a blank or zero interval
      // still drops it, so a half-filled form can't save a meaningless "every 0".
      const alsoEvery = Number(sd.sensor_also_every ?? task.sensor?.also_every?.interval) || 0;
      if (backstopEnabled(task) && alsoEvery > 0) {
        sensor.also_every = {
          interval: alsoEvery,
          unit: (String(sd.sensor_also_unit ?? task.sensor?.also_every?.unit ?? 'months') ||
            'months') as Unit,
        };
        sensor.combinator = (String(
          sd.sensor_combinator ?? task.sensor?.combinator ?? 'any',
        ) || 'any') as SensorCombinator;
      }
    } else {
      // The edge-driven modes (threshold / state / availability / template) share the
      // hold and the clear-on-recover flag; only the condition itself differs.
      // Availability has no condition at all — the entity going away *is* the
      // condition — so it adds nothing here. Each must be matched explicitly: falling
      // through to the threshold leg stamped `comparison` and `value` onto the
      // binding, which the backend rejects as "not valid for an availability-mode
      // sensor task".
      if (mode === 'state') {
        const rule = taskStateRule(task);
        Object.assign(sensor, stateRuleKeys(rule.comparison, String(rule.state ?? '').trim()));
      } else if (mode === 'template') {
        sensor.template = String(sd.sensor_template ?? task.sensor?.template ?? '').trim();
      } else if (mode !== 'availability') {
        sensor.comparison = (sd.sensor_comparison as SensorComparison) ||
          task.sensor?.comparison ||
          '>=';
        sensor.value = Number(sd.sensor_value ?? task.sensor?.value) || 0;
      }
      const forSeconds = Number(flatSensor(sd, 'sensor_for', task.sensor?.for_seconds)) || 0;
      if (forSeconds > 0) sensor.for_seconds = forSeconds;
      const clearOnRecover = sd.sensor_clear_on_recover ?? task.sensor?.clear_on_recover;
      if (mode === 'availability') {
        // Sent as a real boolean, unlike the two modes above. `normalize_sensor`
        // defaults this mode's flag to **True** and only an explicit `False` turns
        // auto-clear off, so omitting a cleared checkbox would silently turn it back
        // on and the switch would do nothing.
        sensor.clear_on_recover = clearOnRecover !== false;
      } else if (clearOnRecover) {
        sensor.clear_on_recover = true;
      }
    }
    payload = {
      name: task.name,
      notes: task.notes || '',
      recurrence_type: 'sensor',
      device_id: task.device_id || null,
      sensor,
      completion_detail: task.completion_detail || 'none',
    };
  } else {
    payload = {
      name: task.name,
      notes: task.notes || '',
      recurrence_type: task.recurrence_type,
      interval: Math.max(1, Number(task.interval) || 1),
      device_id: task.device_id || null,
    };
    if (task.recurrence_type === 'floating') {
      payload.unit = task.unit || 'months';
    } else if (task.recurrence_type === 'one-off') {
      // A one-off has no cadence — just a due date. Always send a due (falling back
      // to now if the picker is blank, e.g. when converting an existing task to a
      // one-off) so the backend never rejects the update for a missing due.
      payload.due = haDateTimeToIso(task.due) || new Date().toISOString();
    } else {
      // A fixed task sends its rule, which already holds the interval; the legacy
      // pair would only be a second, possibly stale, copy of it.
      delete payload.interval;
      payload.rrule = formRule(task);
      // The backend requires an anchor. A blank box falls back to now, as a blank
      // one-off due date does above (F02-8).
      payload.anchor = haDateTimeToIso(task.anchor) ?? (task.anchor || new Date().toISOString());
    }
    payload.completion_detail = task.completion_detail || 'none';
    // Every window the form is showing, assembled from its flat fields — the whole
    // list, so removing a window actually removes it. Season off sends an explicit
    // null, which clears the season rather than leaving the stored one in place.
    if (seasonEnabled(task) && task.recurrence_type !== 'one-off') {
      const mmdd = (month: number, day: number): string =>
        `${String(month).padStart(2, '0')}-${String(Math.min(day, daysInMonth(month))).padStart(2, '0')}`;
      const windows = Array.from({ length: seasonCount(task) }, (_, i) => {
        const w = seasonWindowData(task, i + 1);
        const sm = Number(w[`season_${i + 1}_start_month`]);
        const em = Number(w[`season_${i + 1}_end_month`]);
        return {
          start: mmdd(sm, Number(w[`season_${i + 1}_start_day`])),
          end: mmdd(em, Number(w[`season_${i + 1}_end_day`])),
        };
      });
      // A service call or an import can store more windows than the form edits. If
      // the form shows the first windows unchanged, omit the list: `merge_update`
      // then keeps the stored list, and the windows after the cap stay (F02-5).
      const stored = seasonWindows(task);
      const keepStored =
        stored.length > MAX_SEASON_WINDOWS &&
        windows.every((w, i) => w.start === stored[i].start && w.end === stored[i].end);
      if (!keepStored) payload.active_season = windows;
    } else {
      payload.active_season = null;
    }
  }
  // Area applies to every task kind (including triggered) and always round-trips, so
  // clearing the picker sends an explicit null and drops the task's own area rather
  // than silently keeping the previous one. `merge_update` strips it again when the
  // managing integration locks the field.
  payload.area_id = task.area_id || null;
  // The tag binding applies to every task kind and always round-trips, so clearing
  // the picker sends an explicit null and unbinds the tag. Clearing it also force-
  // clears `require_tag_scan`: a task that demands a scan but has no tag to scan
  // could never be completed at all, from any surface.
  payload.tag_id = task.tag_id || null;
  payload.require_tag_scan = task.tag_id ? !!task.require_tag_scan : false;
  // The snooze length applies to every task kind and always round-trips, so an
  // empty choice sends null and clears it. A task kind whose form has no such field
  // (a triggered task) sends back the stored value, so a save does not clear it.
  payload.snooze_hours = snoozeHoursFromForm(task.snooze_hours);
  // Labels apply to every task kind (including triggered) and always round-trip,
  // so an empty array correctly clears a task's labels on update.
  payload.labels = Array.isArray(task.labels) ? task.labels : [];
  // Card links likewise apply to every kind and always round-trip — an empty array
  // clears the selection on update. Convert the form's tokens back to references.
  payload.card_links = cardLinksFromTokens(cardLinkTokens(task));
  // Only a copy of a task sends steps from this form. An edit leaves them out, so the
  // backend keeps the stored list with its checks.
  if (!task.id && task.steps?.length) payload.steps = task.steps;
  // Which fields a `required` task makes mandatory. The form has a capture-*mode*
  // picker and no control for this list, so it is carried rather than edited — but it
  // still has to be *sent*, because a creation has no stored task to fall back on.
  // `merge_update` keeps the existing list when an update omits it, which is why the
  // edit path never needed this; a duplicate goes through `add_task` instead, and
  // silently came out demanding only the default note.
  //
  // Skipping an empty array loses nothing: `normalize_completion_required_fields`
  // ends `return result or ["note"]`, so an empty list is not a state a `required`
  // task can be in, and a `none`/`optional` task is forced empty there regardless of
  // what we send. The guard is therefore about keeping an ordinary edit's payload
  // byte-identical, not about suppressing a meaningful value.
  const requiredFields = task.completion_required_fields;
  if (Array.isArray(requiredFields) && requiredFields.length) {
    payload.completion_required_fields = [...requiredFields];
  }
  // Only when the form shows the field: the schema hides it for a one-off. A value
  // typed before the type changed to one-off stays in the edit state, and sent, it
  // creates the one-off already completed (F02-1). A locked field is deleted below.
  if (!task.id && task.recurrence_type !== 'one-off') {
    const lastCompleted = haDateTimeToIso(task.last_completed as string | undefined);
    if (lastCompleted) payload.last_completed = lastCompleted;
  }
  // The fields the managing integration locks are left out. The form never showed
  // them and `merge_update` drops them anyway, but sending them still put values the
  // person never touched through the update's own checks: a declarative companion's
  // template binding is admin-gated, and it failed that check on a save that only
  // changed a label.
  for (const field of task.managed_by?.locked_fields ?? []) {
    delete (payload as Record<string, unknown>)[field];
  }
  return payload;
}

/**
 * The rule the form currently describes, in the *same words the saved task will use*.
 *
 * The recurrence fields are individually clear and collectively opaque: a target, a
 * unit, a backstop interval and a combinator are four boxes that add up to "every 100 h
 * of use, or every month, whichever lands first", and nothing on screen said that
 * sentence until the task existed. So the form renders it live, right above the submit
 * button, and you read the rule before you commit to it.
 *
 * Deliberately built by running the edit state through `buildTaskPayload` and handing
 * the result to `recurrenceSummary` — the very functions that produce the payload and
 * the card's caption. A separate "preview formatter" would be free to drift from what
 * the task actually becomes, which is the one thing a preview must never do.
 *
 * Returns `''` when the type isn't chosen yet, so the caller can hide the strip.
 */
export function formRecurrenceSummary(task: Partial<Task>): string {
  if (!task.recurrence_type) return '';
  try {
    // `recurrence_type` is re-attached because the triggered branch of
    // buildTaskPayload deliberately omits it (the managing integration owns the
    // kind, so the update need not carry it). Without this a triggered task would
    // fall through to the clock branch and the preview would read "every day" —
    // the exact class of confident-but-wrong copy this strip exists to prevent.
    const payload = { ...buildTaskPayload(task), recurrence_type: task.recurrence_type };
    return recurrenceSummary(payload as Task);
  } catch {
    // A half-typed form is not an error state; say nothing until it parses.
    return '';
  }
}

/** Stored sensor comparisons rendered as their human symbol for help/hint copy. */
const COMPARISON_SYMBOLS: Record<string, string> = {
  '>=': '≥',
  '<=': '≤',
  '>': '>',
  '<': '<',
  '==': '=',
  '!=': '≠',
};

/**
 * The meter half of `sensorHintText`: where counting starts, and where that lands.
 *
 * Split out because a usage task now has two anchors rather than one. Without an
 * explicit starting reading the meter anchors at whatever the sensor says when you
 * save, which is the original behaviour and reads forward ("reads 660, due at 760").
 * With one, the anchor is a fact about the past ("the oil was changed at 45,000"),
 * so the sentence has to say how much of the interval that already spends — the
 * whole point of the field is that you're partway through before you begin.
 *
 * Two cases the arithmetic has to call out rather than leave the reader to spot:
 * a starting reading *above* the live one (a typo, or a meter about to be reset —
 * either way the watcher will re-anchor, so say so), and one far enough back that
 * the target is already met, which arms the task moments after you save.
 */
function usageHint(
  task: Partial<Task>,
  ctx: { reading?: number; unit?: string },
  target: number,
  targetStr: string,
  unit: string,
): string {
  const rawBaseline = formBaseline(task);
  const baseline = Number(rawBaseline);
  const hasBaseline =
    rawBaseline != null && rawBaseline !== '' && Number.isFinite(baseline);
  const hasReading = ctx.reading != null && !Number.isNaN(ctx.reading);

  if (!hasBaseline) {
    return hasReading
      ? t('hint.sensor.usage', {
          reading: `${ctx.reading}${unit}`,
          due: `${round1((ctx.reading as number) + target)}${unit}`,
          target: targetStr,
        })
      : t('hint.sensor.usageNoReading', { target: targetStr });
  }

  const due = `${round1(baseline + target)}${unit}`;
  if (!hasReading) {
    return t('hint.sensor.usageFromBaselineNoReading', {
      baseline: `${baseline}${unit}`,
      due,
      target: targetStr,
    });
  }
  const reading = ctx.reading as number;
  if (reading < baseline) {
    return t('hint.sensor.usageBaselineAhead', {
      baseline: `${baseline}${unit}`,
      reading: `${reading}${unit}`,
    });
  }
  const consumed = round1(reading - baseline);
  if (consumed >= target) {
    return t('hint.sensor.usageAlreadyDue', {
      baseline: `${baseline}${unit}`,
      consumed: `${consumed}${unit}`,
      target: targetStr,
    });
  }
  return t('hint.sensor.usageFromBaseline', {
    baseline: `${baseline}${unit}`,
    consumed: `${consumed}${unit}`,
    due,
    target: targetStr,
  });
}

/**
 * A plain-language sentence explaining when a sensor-based task will next become
 * due, given the sensor's live reading. Pure (no DOM) so the panel can render it
 * under the sensor fields and unit tests can assert the wording and arithmetic.
 *
 * Usage mode anchors a *baseline* at the sensor's reading when the task is created
 * (or last completed) and arms once the reading climbs `target` above it — so the
 * first due point is `reading + target`, and it repeats `target` after each
 * completion. Threshold mode arms on a comparison instead. Reads the live edit
 * state's flat `sensor_*` fields, falling back to a loaded task's nested binding.
 * Returns `''` when there isn't enough entered yet to say anything useful.
 */
export function sensorHintText(
  task: Partial<Task>,
  ctx: { reading?: number; unit?: string } = {},
): string {
  const sd = task as Record<string, unknown>;
  const mode = ((sd.sensor_mode as SensorMode) ?? task.sensor?.mode ?? 'usage') as SensorMode;
  const unit = ctx.unit ? ` ${ctx.unit}` : '';

  // The edge-driven modes share the hold wording and the clear-on-recover suffix.
  const forSeconds = Number(flatSensor(sd, 'sensor_for', task.sensor?.for_seconds)) || 0;
  const withRecovery = (base: string): string =>
    (sd.sensor_clear_on_recover ?? task.sensor?.clear_on_recover)
      ? `${base} ${t('hint.sensor.clearOnRecover')}`
      : base;

  if (mode === 'state') {
    const rule = taskStateRule(task);
    const state = String(rule.state ?? '').trim();
    if (!state) return '';
    const held = { state, seconds: forSeconds };
    if (rule.comparison === STATE_IS_NOT) {
      return withRecovery(
        forSeconds > 0 ? t('hint.sensor.stateNotFor', held) : t('hint.sensor.stateNot', { state }),
      );
    }
    return withRecovery(
      forSeconds > 0 ? t('hint.sensor.stateFor', held) : t('hint.sensor.state', { state }),
    );
  }

  // Availability needs nothing entered to be describable — the entity picker above
  // is the whole binding — so it never returns the empty string the other modes use
  // for "not enough entered yet".
  if (mode === 'availability') {
    return withRecovery(
      forSeconds > 0
        ? t('hint.sensor.availabilityFor', { seconds: forSeconds })
        : t('hint.sensor.availability'),
    );
  }

  // A template says its own condition, so the hint says nothing about what is in the
  // box — only what a true render does, and the hold that gates it.
  if (mode === 'template') {
    if (!String(sd.sensor_template ?? task.sensor?.template ?? '').trim()) return '';
    return withRecovery(
      forSeconds > 0
        ? t('hint.sensor.templateFor', { seconds: forSeconds })
        : t('hint.sensor.template'),
    );
  }

  if (mode === 'threshold') {
    const rawValue = sd.sensor_value ?? task.sensor?.value;
    if (rawValue == null || rawValue === '' || Number.isNaN(Number(rawValue))) return '';
    const comparison = String(sd.sensor_comparison ?? task.sensor?.comparison ?? '>=');
    const symbol = COMPARISON_SYMBOLS[comparison] ?? comparison;
    const value = `${Number(rawValue)}${unit}`;
    return withRecovery(
      forSeconds > 0
        ? t('hint.sensor.thresholdFor', { comparison: symbol, value, seconds: forSeconds })
        : t('hint.sensor.threshold', { comparison: symbol, value }),
    );
  }

  // usage / meter
  const rawTarget = sd.sensor_target ?? task.sensor?.target;
  const target = Number(rawTarget);
  if (rawTarget == null || rawTarget === '' || Number.isNaN(target) || target <= 0) return '';
  const targetStr = `${target}${unit}`;
  const base = usageHint(task, ctx, target, targetStr, unit);
  const alsoEvery = Number(sd.sensor_also_every ?? task.sensor?.also_every?.interval) || 0;
  if (!backstopEnabled(task) || alsoEvery <= 0) return base;
  const alsoUnit = String(sd.sensor_also_unit ?? task.sensor?.also_every?.unit ?? 'months');
  const every = intervalText(alsoEvery, alsoUnit);
  const combinator = String(sd.sensor_combinator ?? task.sensor?.combinator ?? 'any');
  return `${base} ${
    combinator === 'all'
      ? t('hint.sensor.backstopAll', { every })
      : t('hint.sensor.backstopAny', { every })
  }`;
}

/**
 * The bound sensor's live reading and unit, for the form hint above and for the
 * completion dialog's pre-filled reading.
 *
 * Reads the flat `sensor_*` edit state (the entity/attribute being picked right now),
 * falling back to a loaded task's nested binding — the same precedence
 * `sensorHintText` uses, which is why the two live together. `reading` is undefined
 * when the entity is unset, unknown to Home Assistant, or non-numeric.
 */
export function sensorLive(
  hass: Hass | undefined,
  task: Partial<Task>,
): { reading?: number; unit?: string } {
  const sd = task as Record<string, unknown>;
  // Stryker disable next-line StringLiteral: equivalent — with no binding, any
  // fallback string is a key `states` does not hold, so the lookup below misses and
  // the result is {} either way.
  const entityId = String(sd.sensor_entity_id ?? task.sensor?.entity_id ?? '');
  // Stryker disable next-line ConditionalExpression: equivalent for the same reason —
  // skipping this early return still ends in {}. The guard is here to say so without
  // reaching for `hass`.
  if (!entityId) return {};
  const state = hass?.states?.[entityId];
  if (!state) return {};
  const attribute = String(flatSensor(sd, 'sensor_attribute', task.sensor?.attribute) ?? '');
  const raw = attribute ? (state.attributes?.[attribute] as unknown) : state.state;
  const num = raw == null || raw === '' ? NaN : Number(raw);
  const unit = state.attributes?.unit_of_measurement as string | undefined;
  return { reading: Number.isNaN(num) ? undefined : num, unit };
}

/**
 * The `ha-form` schema for the Settings tab's **Problem sensor sync** card — the
 * sync toggle plus entity / device / area / label exclusions (a subset of the
 * options flow). The entity picker is filtered to `device_class: problem` binary
 * sensors.
 */
export function problemSyncSchema(): FormField[] {
  return [...problemSyncToggleSchema(), ...problemSyncExclusionsSchema()];
}

/** The switch that decides whether problem sensors are mirrored at all. */
export function problemSyncToggleSchema(): FormField[] {
  return [{ name: 'sync_problem_sensors', selector: selBool() }];
}

/**
 * The three switches deciding whether Home Keeper offers Snooze, Skip and Pull
 * forward on a task.
 *
 * Snooze and Skip govern what this panel shows *and* what a notification's button
 * set may carry. Pull forward only governs the panel and the dashboard card — it
 * is deliberately never a notification action, since a notified task is already
 * overdue or due soon, which makes "move the due date to today" nearly a no-op
 * there. The `home_keeper.snooze_task` / `skip_task` / `set_due_today`
 * services stay callable either way, so turning one off never breaks an
 * automation someone already wrote.
 */
export function skipSnoozeSchema(): FormField[] {
  return [
    { name: 'allow_snooze', selector: selBool() },
    { name: 'allow_skip', selector: selBool() },
    { name: 'allow_due_today', selector: selBool() },
  ];
}

/**
 * Read the three switches off an options object, defaulting **on**.
 *
 * `!!v` would read a missing key as off, which would withdraw all three verbs from
 * every install whose stored options predate the switches — which is all of them.
 */
export function skipSnoozeFlags(options: {
  allow_snooze?: unknown;
  allow_skip?: unknown;
  allow_due_today?: unknown;
}): { allowSnooze: boolean; allowSkip: boolean; allowDueToday: boolean } {
  return {
    allowSnooze: boolOr(options?.allow_snooze, true),
    allowSkip: boolOr(options?.allow_skip, true),
    allowDueToday: boolOr(options?.allow_due_today, true),
  };
}

/**
 * The four exclusion pickers, which only mean anything while the sync above them is
 * on. Split from the toggle so the panel can indent them behind a rule and caption
 * them — `ha-form` has no slot between two of its own rows. `problemSyncSchema` is
 * the concatenation of the two, and a test holds them to that.
 */
export function problemSyncExclusionsSchema(): FormField[] {
  return [
    {
      name: 'problem_sensor_exclude_entities',
      selector: selEntity({ domain: 'binary_sensor', device_class: 'problem' }, true),
    },
    { name: 'problem_sensor_exclude_devices', selector: selDevice(true) },
    { name: 'problem_sensor_exclude_areas', selector: selArea(true) },
    { name: 'problem_sensor_exclude_labels', selector: selLabel(true) },
  ];
}

/**
 * The `ha-form` schema for the Settings tab's **General** card — settings that
 * apply across Home Keeper, independent of any single feature. Currently just the
 * completed one-off retention (auto-delete after N days; 0 keeps them forever).
 */
export function generalSchema(): FormField[] {
  return [
    {
      name: 'one_off_retention_days',
      selector: selNumber(0, undefined, MAX_ONE_OFF_RETENTION_DAYS),
    },
  ];
}

/** The switch for the per-task entities on device pages (#496), in the General card.
 *  Off disables them in the entity registry and keeps their ids. It saves on each
 *  change, so it is not in `generalSchema`, whose number box saves on leave. */
export function deviceEntitiesSchema(): FormField[] {
  return [{ name: 'task_device_entities', selector: selBool() }];
}

/** The spend windows a new install has, in days (the backend `DEFAULT_WINDOWS`). */
export const DEFAULT_COST_WINDOWS = [30, 60];
/** How many windows a user can set, and the longest one (the backend limits). */
export const MAX_COST_WINDOWS = 4;
export const MAX_COST_WINDOW_DAYS = 3650;
/** The windows the picker offers. The user can type any other number of days. */
const COST_WINDOW_CHOICES = [7, 14, 30, 60, 90, 180, 365];

/**
 * Clean a list of spend windows the same way the backend does: whole days in
 * `1..MAX_COST_WINDOW_DAYS`, no duplicates, sorted, at most `MAX_COST_WINDOWS`. A list
 * with no good item gives the defaults.
 */
export function normalizeCostWindows(value: unknown): number[] {
  if (!Array.isArray(value)) return [...DEFAULT_COST_WINDOWS];
  const days = new Set<number>();
  for (const item of value) {
    const n = Math.trunc(Number(item));
    if (Number.isFinite(n) && n >= 1 && n <= MAX_COST_WINDOW_DAYS) days.add(n);
  }
  const sorted = [...days].sort((a, b) => a - b).slice(0, MAX_COST_WINDOWS);
  return sorted.length ? sorted : [...DEFAULT_COST_WINDOWS];
}

/** The spend windows of an options object. */
export function costWindows(options: { cost_windows?: unknown } | null | undefined): number[] {
  return normalizeCostWindows(options?.cost_windows);
}

/**
 * The `ha-form` schema for the Settings tab's **Cost tracking** card (#460): the
 * spend windows, and whether the task list shows the totals. The windows picker holds
 * strings and accepts a typed number of days.
 */
export function costSchema(): FormField[] {
  return [
    {
      name: 'cost_windows',
      selector: {
        select: {
          mode: 'dropdown',
          multiple: true,
          custom_value: true,
          sort: false,
          options: COST_WINDOW_CHOICES.map((d) => ({ value: String(d), label: String(d) })),
        },
      },
    },
    { name: 'cost_summary_panel', selector: selBool() },
  ];
}

/** The Cost tracking card's form data, cleaned to the stored shape before a save. */
export function coerceCost(raw: Record<string, unknown>): Record<string, unknown> {
  return {
    cost_windows: normalizeCostWindows(raw.cost_windows),
    cost_summary_panel: boolOr(raw.cost_summary_panel, true),
  };
}

/**
 * The `ha-form` schema for the Settings tab's **Due time** card (#438): when a
 * floating task is due, and the time of day, which shows only for a set time.
 */
export function dueTimeSchema(mode?: string): FormField[] {
  const fields: FormField[] = [
    {
      name: 'due_time_mode',
      selector: selSelect(
        [
          { value: 'completion', label: t('settings.due_time_mode_completion') },
          { value: 'set_time', label: t('settings.due_time_mode_set_time') },
        ],
        false,
        'list',
      ),
    },
  ];
  // Required, so the field has no clear button: an empty time has no meaning here.
  if (mode === 'set_time') fields.push({ name: 'due_time', required: true, selector: selTime() });
  return fields;
}

/**
 * The `ha-form` schema for the Settings tab's **Shopping list** card — the one
 * to-do list auto-buy reminders are mirrored onto (empty turns the mirror off), and,
 * once *target* names one, how a reminder's line reads on it.
 * Home Keeper's own to-do lists are excluded from the picker: mirroring a list
 * onto itself is a loop, and ours accepts no new items anyway.
 */
export function shoppingSchema(exclude: string[] = [], target = ''): FormField[] {
  const fields: FormField[] = [
    { name: 'shopping_list_entity', selector: selEntity({ domain: 'todo' }, false, exclude) },
  ];
  // How a line reads on the list only matters once there is a list to read it on.
  if (target) {
    fields.push({
      name: 'shopping_line_style',
      selector: selSelect(
        [
          { value: 'with_verb', label: t('settings.shopping_line_style_with_verb') },
          { value: 'product_only', label: t('settings.shopping_line_style_product_only') },
        ],
        false,
        'list',
      ),
    });
  }
  return fields;
}

// ── appliance form schemas ──────────────────────────────────────────────────
// The appliance editor's field sets. Panel-only (the dashboard card has no
// appliance editor), but they live here with the task form's for the same reason:
// they are pure structure, and structure is what a test can hold them to.

// The smallest a part quantity that must be *positive* can be. Stock itself may be
// zero (you're out), but "how much a completion uses" and "how much a restock adds"
// can't be — a zero there is a field that quietly does nothing. A number selector
// has no exclusive minimum, so the floor is one step of the stored precision.
const MIN_POSITIVE_QUANTITY = 0.001;

/**
 * Drop every field an owner claims, grids included. A grid left with nothing in it
 * goes too, or the form would paint an empty row where three controls were.
 *
 * The same contract a managed *task* form has (`taskSchemaSections`): the panel
 * offers what is still the user's and says who owns the rest, rather than showing a
 * control whose Save the owner's next pass undoes.
 */
export function dropLockedFields(fields: FormField[], locked: Set<string>): FormField[] {
  const kept: FormField[] = [];
  for (const f of fields) {
    if (f.schema) {
      const inner = dropLockedFields(f.schema, locked);
      if (inner.length) kept.push({ ...f, schema: inner });
    } else if (!locked.has(f.name)) {
      kept.push(f);
    }
  }
  return kept;
}

/**
 * Identity schema (kind + virtual/existing fields + area). The `kind` field is
 * omitted once the asset exists (it's immutable after creation, and ha-form
 * has no per-field disable), so editing can't put it in an inconsistent state.
 *
 * *parents* is the appliances this one may be nested under, resolved by the caller —
 * the panel knows the tree, this only lays the field out.
 *
 * *locked* is what the owning integration writes on a managed appliance; every one
 * of those fields leaves the form.
 */
export function assetIdentitySchema(
  x: Partial<Asset>,
  editing: boolean,
  parents: { value: string; label: string }[],
  locked: Set<string> = new Set(),
): FormField[] {
  const fields: FormField[] = [];
  if (!editing) {
    fields.push({
      name: 'kind',
      selector: selSelect([
        { value: 'virtual', label: t('opt.kind.virtual') },
        { value: 'existing', label: t('opt.kind.existing') },
      ]),
    });
  }
  const existing = x.kind === 'existing';
  if (existing) fields.push({ name: 'device_id', required: true, selector: selDevice() });
  // The device supplies its own name for an existing-device asset (normalize_fields
  // falls back to it), so it's optional there; a virtual asset owns no other name
  // source, so it's required.
  fields.push({ name: 'name', required: !existing, selector: selText() });
  fields.push({
    name: '',
    type: 'grid',
    schema: [
      { name: 'manufacturer', selector: selText() },
      { name: 'model', selector: selText() },
    ],
  });
  // serial_number is first-class (it syncs into the device page's info block), so
  // it sits with make/model rather than in the free-form custom fields.
  fields.push({ name: 'serial_number', selector: selText() });
  if (existing) {
    // Only a device we own can be a native subdevice of another via via_device
    // (normalize_fields forces an existing-device asset's parent_asset_id to None),
    // so there's no parent picker here — just the icon.
    fields.push({ name: 'icon', selector: selIcon() });
  } else {
    fields.push({
      name: '',
      type: 'grid',
      schema: [
        { name: 'icon', selector: selIcon() },
        { name: 'parent_asset_id', selector: selSelect(parents) },
      ],
    });
  }
  fields.push({ name: 'area_id', selector: selArea() });
  return dropLockedFields(fields, locked);
}

/** Structured field that wires into HA: the asset's value (for the inventory).
 *  Gone when the appliance's owner sets it. */
export function structuredDetailsSchema(locked: Set<string> = new Set()): FormField[] {
  return dropLockedFields([{ name: 'cost', selector: selMoney() }], locked);
}

/**
 * A metadata entry's editor is two forms, so a change in one never rebuilds the
 * other: the *base* form holds the type and label and never changes shape; the
 * *dependent* form holds the value control, which swaps by type, plus a "track as
 * sensor" toggle for a date. See `renderMetadataEditor` for why.
 */
export function metadataBaseSchema(): FormField[] {
  return [
    {
      name: '',
      type: 'grid',
      schema: [
        {
          name: 'type',
          selector: selSelect([
            { value: 'text', label: t('opt.meta.text') },
            { value: 'link', label: t('opt.meta.link') },
            { value: 'date', label: t('opt.meta.date') },
          ]),
        },
        { name: 'label', selector: selText() },
      ],
    },
  ];
}

/** The value control (by type) and, for a date, the opt-in "track as sensor" toggle. */
export function metadataDependentSchema(m: MetadataEntry): FormField[] {
  const fields: FormField[] = [
    { name: 'value', selector: m.type === 'date' ? selDate() : selText() },
  ];
  if (m.type === 'date') fields.push({ name: 'track', selector: selBool() });
  return fields;
}

/** Schema for one free-form metadata entry, as one flat list: the base fields and
 *  the ones the type reveals. Kept as the concatenation of the two builders above so
 *  the editor's split and this view of it can never disagree. */
export function metadataSchema(m: MetadataEntry): FormField[] {
  return [...metadataBaseSchema(), ...metadataDependentSchema(m)];
}

/**
 * The fields every part carries, whatever it is. This schema never changes once the
 * form is built — which is what keeps the box being typed in alive: the fields that
 * depend on these values live in a second form (`partDependentSchema`), so revealing
 * one of them never rebuilds this one (issue #296).
 */
export function partBaseSchema(locked = false): FormField[] {
  // Spare quantities are decimal (`'any'`): a part measured in millilitres or
  // topped up a third of a bottle at a time is as valid as one counted in whole
  // filters. `stock_unit` is the label those numbers are shown with.
  const stock: FormField = {
    name: '',
    type: 'grid',
    schema: [
      { name: 'stock', selector: selNumber(0, 'any') },
      { name: 'reorder_at', selector: selNumber(0, 'any') },
      { name: 'stock_unit', selector: selText() },
    ],
  };
  // On a part list an integration owns, what the part *is* — its name, its type,
  // where it is bought, the note saying what uses it — is the owner's and is
  // rewritten on every reconcile. The counts never were, so the stock grid is the
  // whole form: a battery pool the glue keeps is still counted by hand.
  if (locked) return [stock];
  return [
    {
      name: '',
      type: 'grid',
      schema: [
        { name: 'part_name', selector: selText() },
        { name: 'part_number', selector: selText() },
        {
          name: 'type',
          selector: selSelect([
            { value: 'consumable', label: t('opt.part.consumable') },
            { value: 'wear', label: t('opt.part.wear') },
          ]),
        },
      ],
    },
    {
      name: '',
      type: 'grid',
      schema: [
        { name: 'vendor', selector: selText() },
        { name: 'cost', selector: selMoney() },
      ],
    },
    { name: 'part_url', selector: selText() },
    // Free-form notes about this part (rendered as Markdown on the appliance's
    // detail page).
    { name: 'notes', selector: selText(true) },
    stock,
  ];
}

/**
 * The fields a part's own values reveal: the per-completion amount once stock is
 * tracked, auto-buy once a reorder threshold defines "low" (and the restock quantity
 * once auto-buy is on), and the replacement schedule for a wear item. Empty for a
 * consumable that tracks nothing.
 */
export function partDependentSchema(
  part: Part,
  tags: { value: string; label: string }[] = [],
  locked = false,
): FormField[] {
  const fields: FormField[] = [];
  // How much one completion draws down. Only meaningful once the part is tracking
  // stock at all — with nothing to draw from, the field would promise nothing.
  if (part.stock != null) {
    fields.push({ name: 'consume_quantity', selector: selNumber(MIN_POSITIVE_QUANTITY, 'any') });
  }
  // Auto-buy: only meaningful once a reorder threshold is set (that's what defines
  // "low"). When enabled, offer the restock quantity added on completing the reminder.
  if (part.reorder_at != null) {
    fields.push({ name: 'create_buy_task', selector: selBool() });
    if (part.create_buy_task) {
      fields.push({
        name: 'restock_quantity',
        selector: selNumber(MIN_POSITIVE_QUANTITY, 'any'),
      });
    }
  }
  // The replacement schedule describes the part, so it goes with the rest of the
  // owner's fields. The three above stay: they are the counts, and every one of
  // them answers "how much do I have and when do I buy more".
  if (part.type === 'wear' && !locked) {
    fields.push({
      name: '',
      type: 'grid',
      schema: [
        {
          name: 'replace_interval',
          selector: selNumber(1, undefined, partCountsUses(part) ? MAX_USE_TARGET : undefined),
        },
        { name: 'replace_unit', selector: selPartReplaceUnit() },
      ],
    });
    // What the generated task is called. Offered for every wear item, not only a
    // counted one: a filter that is *cleaned* every 6 months is as real as one that
    // is replaced every 25 uses.
    fields.push({ name: 'action', selector: selPartAction() });
    if (partCountsUses(part)) {
      // Counting revealed these 3, in the order a user meets them: what one use is
      // called (it captions the count everywhere), what the task recording a use is
      // called, and the optional "or every N months" backstop.
      fields.push({
        name: '',
        type: 'grid',
        schema: [
          { name: 'use_noun', selector: selText() },
          { name: 'use_task_name', selector: selText() },
        ],
      });
      fields.push({ name: 'also_every_on', selector: selBool() });
      if (part.replace_also_every) {
        fields.push({
          name: '',
          type: 'grid',
          schema: [
            { name: 'also_every_interval', selector: selNumber(1) },
            { name: 'also_every_unit', selector: selUnit() },
          ],
        });
      }
    }
    // Let the user record when the part was last replaced so the derived
    // maintenance task's clock starts from the real date instead of "now".
    fields.push({ name: 'last_replaced', selector: selDate() });
    // The NFC/RFID binding of the task this part creates. The task form offers the
    // same pair, but a derived task has no Edit — its part is its editor — so the
    // sticker is bound here. Offered with an empty registry too: `custom_value` lets
    // the id be typed straight off the sticker. Named apart from the task form's
    // fields because the helper text has to say which task a scan reaches.
    fields.push({ name: 'part_tag_id', selector: selSelectCustom(tags) });
    fields.push({ name: 'part_require_tag_scan', selector: selBool() });
  }
  return fields;
}

/**
 * What decides the dependent schema's shape, as one comparable string. The editor
 * rebuilds the dependent form only when this changes — so typing a second digit into
 * Stock (still tracked) does nothing to it, and the first digit (untracked → tracked)
 * reveals the per-completion field in place.
 */
export function partDependentKey(part: Part): string {
  return [
    part.type === 'wear',
    part.stock != null,
    part.reorder_at != null,
    Boolean(part.create_buy_task),
    // Switching the unit to `uses` reveals the counting fields, and turning the time
    // backstop on reveals its interval. Without both here the form keeps the shape it
    // was built with and the new controls never appear until something else redraws.
    partCountsUses(part),
    Boolean(part.replace_also_every),
  ].join(',');
}

/** Schema for one part, as one flat list: the fixed fields, then the ones its own
 *  values reveal. The concatenation of the two builders the editor uses. */
export function partSchema(
  part: Part,
  tags: { value: string; label: string }[] = [],
  locked = false,
): FormField[] {
  return [...partBaseSchema(locked), ...partDependentSchema(part, tags, locked)];
}

/** A part's fields as the flat form data both of its forms are seeded from (each
 *  takes its own slice through `pickFormData`). */
export function partFormData(part: Part): Record<string, unknown> {
  return {
    part_name: part.name ?? '',
    part_number: part.part_number ?? '',
    type: part.type ?? 'consumable',
    vendor: part.vendor ?? '',
    cost: part.cost ?? undefined,
    part_url: part.url ?? '',
    notes: part.notes ?? '',
    stock: part.stock ?? undefined,
    reorder_at: part.reorder_at ?? undefined,
    stock_unit: part.stock_unit ?? '',
    consume_quantity: part.consume_quantity ?? undefined,
    create_buy_task: part.create_buy_task ?? false,
    restock_quantity: part.restock_quantity ?? undefined,
    replace_interval: part.replace_interval ?? undefined,
    replace_unit: part.replace_unit ?? 'months',
    action: part.action ?? 'replace',
    use_noun: part.use_noun ?? '',
    use_task_name: part.use_task_name ?? '',
    // The backstop is 2 controls behind a switch, so the switch reads the presence of
    // the stored object and the 2 fields read inside it.
    also_every_on: part.replace_also_every != null,
    also_every_interval: part.replace_also_every?.interval ?? 1,
    also_every_unit: part.replace_also_every?.unit ?? 'months',
    last_replaced: part.last_replaced ?? undefined,
    part_tag_id: part.tag_id ?? undefined,
    part_require_tag_scan: part.require_tag_scan ?? false,
  };
}

/**
 * Fold one form's emitted values into *prev*. Each of a part's two forms emits only
 * its own fields, so a key that is absent means "not this form's field", never "set
 * to nothing" — hence the `in` guards. The normalisation at the end is what the old
 * one-form editor got for free from hidden fields reading as `undefined`: a value
 * whose gate has closed is dropped, so the store never carries a per-completion
 * amount for a part that tracks no stock, or a restock quantity for a part that
 * never auto-buys.
 */
export function mergePartForm(prev: Part, value: Record<string, unknown>): Part {
  const has = (k: string): boolean => k in value;
  const num = (v: unknown): number | null => (v != null && v !== '' ? Number(v) : null);
  const str = (v: unknown): string => String(v ?? '');
  const next: Part = { ...prev };
  if (has('part_name')) next.name = str(value.part_name);
  if (has('part_number')) next.part_number = str(value.part_number);
  if (has('type')) next.type = (value.type as Part['type']) ?? 'consumable';
  if (has('vendor')) next.vendor = str(value.vendor);
  if (has('cost')) next.cost = num(value.cost);
  if (has('part_url')) next.url = str(value.part_url).trim();
  if (has('notes')) next.notes = str(value.notes);
  if (has('stock')) next.stock = num(value.stock);
  if (has('reorder_at')) next.reorder_at = num(value.reorder_at);
  if (has('stock_unit')) next.stock_unit = str(value.stock_unit).trim();
  if (has('consume_quantity')) next.consume_quantity = num(value.consume_quantity);
  if (has('create_buy_task')) next.create_buy_task = Boolean(value.create_buy_task);
  if (has('restock_quantity')) next.restock_quantity = num(value.restock_quantity);
  if (has('replace_interval')) next.replace_interval = num(value.replace_interval);
  if (has('replace_unit')) {
    next.replace_unit = (value.replace_unit as Part['replace_unit']) ?? null;
  }
  // `||`, not `??`: an emptied picker sends `''`, which is not null and would survive
  // a `??`. The backend's `_normalize_part_action` reads `''` as `replace`, so keeping
  // it here would send a value the store immediately rewrites — a needless disagreement
  // between the 2 halves about what an empty action means.
  if (has('action')) next.action = (value.action as Part['action']) || 'replace';
  if (has('use_noun')) next.use_noun = str(value.use_noun).trim();
  if (has('use_task_name')) next.use_task_name = str(value.use_task_name).trim();
  if (has('also_every_on') || has('also_every_interval') || has('also_every_unit')) {
    const on = has('also_every_on')
      ? Boolean(value.also_every_on)
      : next.replace_also_every != null;
    // Each candidate is taken only when it is a whole number of 1 or more. `??` is
    // not enough on its own: an emptied box sends `''` and `Number('')` is 0, and a
    // typed 0 survives `??` as itself — either way the backend refuses the value
    // (`assets._normalize_replace_also_every`) and the **whole appliance save** fails
    // over one field the user can reach by clearing a box. The task form guards its
    // own backstop the same way.
    // One test covers every way the box can be wrong: `Number` reads null, `''` and
    // `[]` as 0, undefined and any non-numeric string as NaN, and each of those fails
    // this. So does a typed 0, a negative, and a fraction.
    const backstopInterval = (raw: unknown): number | null => {
      const n = Number(raw);
      return Number.isInteger(n) && n >= 1 ? n : null;
    };
    next.replace_also_every = on
      ? {
          interval:
            backstopInterval(value.also_every_interval) ??
            backstopInterval(next.replace_also_every?.interval) ??
            1,
          unit: (value.also_every_unit as Unit) ?? next.replace_also_every?.unit ?? 'months',
        }
      : null;
  }
  // The last-replaced date is only editable for a wear item; a consumable keeps
  // whatever it had (the field is not shown, so nothing can have changed it).
  if (has('last_replaced')) next.last_replaced = value.last_replaced ? str(value.last_replaced) : null;
  if (has('part_tag_id')) next.tag_id = str(value.part_tag_id).trim() || null;
  if (has('part_require_tag_scan')) next.require_tag_scan = Boolean(value.part_require_tag_scan);
  // A scan requirement with no tag to scan is a task nothing can complete, and the
  // backend refuses the pair — so clearing the tag clears the flag, as the task form does.
  if (!next.tag_id) next.require_tag_scan = false;
  if (next.stock == null) next.consume_quantity = null;
  if (next.reorder_at == null) next.create_buy_task = false;
  if (!next.create_buy_task) next.restock_quantity = null;
  if (next.type !== 'wear') {
    next.replace_interval = null;
    next.replace_unit = null;
    if (next.action) next.action = 'replace';
    // A consumable makes no task for a tag to complete, and its form hides the tag
    // fields. Clear them with the schedule, so the part stores no binding the user
    // cannot see.
    next.tag_id = null;
    next.require_tag_scan = false;
  }
  // A wear item with no interval yet **keeps** its chosen unit. It used to be
  // cleared here, which was invisible while every unit measured time — the field
  // re-seeds to "months" — and became a dead control the moment `uses` existed:
  // picking it before typing a target discarded the choice, so the counting fields
  // below it never appeared and the form looked broken. Nothing is leaked to storage
  // by keeping it, because `assets._normalize_part` writes `replace_unit` only when
  // `replace_interval` is set, whatever the payload says.
  // The backstop is one half of a counted interval, so it goes when the unit goes back
  // to a time unit, as in the backend. The words of the user (`use_noun` and
  // `use_task_name`) stay: nothing shows them until the part counts uses again.
  //
  // Guarded on the key already being there. A merge whose contract is "one form, its
  // own fields" must not grow a part it was not asked to touch — the store would then
  // read a changed record for an edit that changed nothing.
  if (!partCountsUses(next)) {
    if (next.replace_also_every) next.replace_also_every = null;
  } else if (next.replace_interval != null) {
    next.replace_interval = Math.min(next.replace_interval, MAX_USE_TARGET);
  }
  return next;
}

/**
 * The one line a collapsed part row says about itself: the stock (flagged when it
 * is at or below the reorder point), the reorder point, and a wear item's interval.
 * Empty for a part that tracks nothing and repeats on no schedule.
 */
export function partSummaryLine(part: Part): string {
  const bits: string[] = [];
  if (part.stock != null) {
    const onHand = formatQuantity(part.stock, part.stock_unit);
    const low = part.reorder_at != null && part.stock <= part.reorder_at;
    bits.push(t(low ? 'part.lowStock' : 'part.inStock', { n: onHand }));
    if (part.reorder_at != null) {
      bits.push(t('part.reorderAt', { n: formatQuantity(part.reorder_at, part.stock_unit) }));
    }
  }
  if (part.type === 'wear' && part.replace_interval && part.replace_unit) {
    bits.push(
      t('part.every', { n: part.replace_interval, unit: t(`opt.unit.${part.replace_unit}`) }),
    );
    // The backstop reads as a second clause on the same line, because "every 25 uses"
    // alone is a different promise from "every 25 uses or every 12 months".
    const backstop = partBackstopLabel(part);
    if (backstop) bits.push(backstop);
  }
  return bits.join(' · ');
}

/** One line of the part preview. A `task` line is a generated task's name; a `fact`
 *  line says something about the line above it, or about the part as a whole. */
export interface PartPreviewLine {
  text: string;
  kind: 'task' | 'fact';
}

/** What a wear item will create, as lines. `detail` is the quieter stock block. */
export interface PartPreview {
  lines: PartPreviewLine[];
  detail: string[];
}

/**
 * The task name the backend will generate for a wear part's maintenance task.
 *
 * The templates live in `const.ACTION_TASK_NAME_TEMPLATES` on the backend and as
 * `part.taskName.*` here, because only the browser knows the viewer's language.
 * Two copies of a user-visible name drift, so `tests/unit/test_part_preview_parity.py`
 * fails when the English pair stops matching.
 *
 * The part's name is used exactly as stored, with no fallback. `reconcile.py` does the
 * same, so an unnamed part really does generate "Replace  (Fridge)" — showing a
 * tidied-up version here would preview a name the task will not have.
 */
export function partTaskName(part: Part, assetName: string): string {
  const asset = assetName.trim() || t('appliance.fallbackName');
  return t(`part.taskName.${part.action || 'replace'}`, {
    part: part.name ?? '',
    asset,
  });
}

/** The name of the use task a counted wear item generates. The part is not named:
 *  the household taps this to record using the appliance, not the component. */
export function partUseTaskName(part: Part, assetName: string): string {
  const own = (part.use_task_name ?? '').trim();
  if (own) return own;
  return t('part.taskName.use', { asset: assetName.trim() || t('appliance.fallbackName') });
}

/**
 * When a time-measured wear item first comes due, given the date it was last done.
 *
 * Month arithmetic clamps a day the target month does not have (Jan 31 plus 1 month is
 * Feb 28), which is what the backend's `recurrence.add_months` does — so the date
 * previewed here is the date the task gets. `resolveSnoozePreset` in `utils.ts` shifts
 * a date the same way and for the same reason.
 *
 * Returns `null` for a counted part, which has no such date: its replacement task is
 * `triggered`, and the count arms it rather than the calendar.
 */
export function partFirstDue(part: Part): Date | null {
  const interval = part.replace_interval;
  const unit = part.replace_unit;
  // Stryker disable next-line StringLiteral: equivalent. Any replacement for the ''
  // fallback is a string Date cannot parse, so the guard below returns null either
  // way, exactly as it does for the absent date this line is written for.
  const from = (part.last_replaced ?? '').trim();
  if (!interval || !unit || !from || partCountsUses(part)) return null;
  // Calendar arithmetic on a UTC date, so no zone and no daylight-saving change can
  // move the day. The result is that date's midnight in Home Assistant's zone, the
  // zone `formatDate` shows it in (X04-7).
  const out = new Date(`${from}T00:00:00Z`);
  if (Number.isNaN(out.getTime())) return null;
  if (unit === 'days') out.setUTCDate(out.getUTCDate() + interval);
  else if (unit === 'weeks') out.setUTCDate(out.getUTCDate() + interval * 7);
  else {
    const day = out.getUTCDate();
    // Day 1 first: `setMonth` on the 31st of a month whose target is shorter rolls
    // *forward* into the month after (Jan 31 -> Mar 3), the opposite of clamping.
    out.setUTCDate(1);
    out.setUTCMonth(out.getUTCMonth() + interval);
    const lastDay = new Date(Date.UTC(out.getUTCFullYear(), out.getUTCMonth() + 1, 0)).getUTCDate();
    out.setUTCDate(Math.min(day, lastDay));
  }
  return zonedMidnight(out.getUTCFullYear(), out.getUTCMonth() + 1, out.getUTCDate());
}

/**
 * The preview's tag facts, under whichever task the part's tag reaches: what a scan
 * does (*scanKey*), then, when the part demands one, that Done waits for it.
 */
function pushTagLines(lines: PartPreviewLine[], part: Part, scanKey: string): void {
  if (!part.tag_id) return;
  lines.push({ text: t(scanKey), kind: 'fact' });
  if (part.require_tag_scan) lines.push({ text: t('part.preview.tagRequired'), kind: 'fact' });
}

/**
 * What a wear item will create, in plain language, for the box at the foot of the part
 * editor.
 *
 * Three fields decide this and none of them says it: Action picks the maintenance
 * task's name from a table of 7, Use task name names a second task, and Count uses as
 * captions the count. A counted wear item generates **2** tasks, which the form never
 * said before this box.
 *
 * Pure, and takes *assetName* rather than reading the panel's edit state, so the
 * builder is unit-testable and scored by the mutation gate.
 *
 * A consumable gets nothing. The box belongs to the wear half of the editor, and a
 * consumable creates no task at all.
 */
export function partPreview(part: Part, assetName: string): PartPreview {
  const lines: PartPreviewLine[] = [];
  const detail: string[] = [];
  if (part.type !== 'wear') return { lines, detail };

  const target = part.replace_interval;
  if (!target || !part.replace_unit) {
    lines.push({ text: t('part.preview.setInterval'), kind: 'fact' });
    return { lines, detail };
  }

  const counted = partCountsUses(part);
  const noun = (part.use_noun ?? '').trim();
  if (counted) {
    // The use task comes first: it is the one the household touches, and the
    // maintenance task below is what its count adds up to.
    lines.push({ text: partUseTaskName(part, assetName), kind: 'task' });
    // Phrased against the count rather than against one use, because `use_noun` is
    // stored in the plural and no panel shipping 16 languages can singularise
    // arbitrary user text. See `useCountLabel`.
    lines.push({ text: t('part.preview.countsOne'), kind: 'fact' });
    // The tag goes to the use task (`assets.part_tag_role`), so it is said here,
    // under that task, and not under the maintenance task below.
    pushTagLines(lines, part, 'part.preview.tagCountsUse');
  }

  lines.push({ text: partTaskName(part, assetName), kind: 'task' });
  if (counted) {
    const word = noun || tn('counted.use', target);
    const backstop = part.replace_also_every;
    if (backstop) {
      lines.push({
        text: t('part.preview.dueAfterUsesOr', {
          n: target,
          noun: word,
          // The backstop's own number and unit, rather than a second key holding
          // "{n} {unit}": that key would read the same in all 16 languages and the
          // untranslated-leak gate in `i18n-parity.test.js` would reject it.
          n2: backstop.interval,
          unit2: t(`opt.unit.${backstop.unit}`),
        }),
        kind: 'fact',
      });
      lines.push({ text: t('part.preview.earlierWins'), kind: 'fact' });
    } else {
      lines.push({
        text: t('part.preview.dueAfterUses', { n: target, noun: word }),
        kind: 'fact',
      });
    }
    // No "the count reads 0 of 25" line. The box previews what the part creates, and
    // a part that is already counting reads 17 of 25 — so a hardcoded 0 states a
    // falsehood, and threading the live count in would make the builder depend on the
    // task list. The noun is already shown by the due line above, which is the only
    // thing that line added. The real count is on the part row and on the task.
  } else {
    lines.push({
      text: t('part.preview.dueEvery', {
        n: target,
        unit: t(`opt.unit.${part.replace_unit}`),
      }),
      kind: 'fact',
    });
    const first = partFirstDue(part);
    if (first) {
      lines.push({ text: t('part.preview.firstDue', { date: formatDate(first) }), kind: 'fact' });
    }
    pushTagLines(lines, part, 'part.preview.tagCompletes');
  }

  // Stock is a second, quieter block: true of the part, but not about either task's
  // name or schedule. Only a completion of the maintenance task draws stock down — a
  // use never does (see `store._stamp_part_replacement`).
  if (part.stock != null) {
    detail.push(
      t('part.preview.stockDraw', {
        n: formatQuantity(part.consume_quantity ?? 1, part.stock_unit),
      }),
    );
    if (part.create_buy_task && part.reorder_at != null) {
      detail.push(
        t('part.preview.buyAt', { n: formatQuantity(part.reorder_at, part.stock_unit) }),
      );
    }
  }
  return { lines, detail };
}

/**
 * A counted wear item's time backstop as its own clause ("or every 12 months"), or
 * `''` when the part has none.
 *
 * Shared by the part editor's collapsed summary and the appliance page's part row, so
 * the 2 surfaces say the same thing in the same words — the row used to name only the
 * count, which left a part whose backstop had already fired reading "0 of 10 runs"
 * against an empty meter while its task sat in Overdue, with nothing to explain why.
 *
 * Reads `partCountsUses` rather than the raw field on purpose. Only a counted part can
 * carry a backstop, and switching one back to months leaves the stored object behind
 * until the backend's next write clears it — so the clause has to stop being said
 * immediately, rather than promising a limit that no longer applies.
 */
export function partBackstopLabel(part: Part): string {
  const also = part.replace_also_every;
  if (!partCountsUses(part) || !also) return '';
  return t('part.orEvery', { n: also.interval, unit: t(`opt.unit.${also.unit}`) });
}

// ── profiles (saved filters) & notifications (delivery) ─────────────────────

const NOTIFY_STATUSES: NotifyStatus[] = ['all', 'overdue', 'due_soon'];
const NOTIFY_ACTIONS: NotifyAction[] = ['complete', 'snooze', 'skip', 'open'];
const NOTIFY_STYLES: NotifyStyle[] = ['walk', 'digest'];
// Quietest first, so the dropdown reads as a ladder rather than an unordered set.
const NOTIFY_URGENCIES: NotifyUrgency[] = ['quiet', 'normal', 'high', 'critical'];

/** Localized `{value,label}` options for a notify enum (status/action/style). */
const notifyOptions = (values: string[]): { value: string; label: string }[] =>
  values.map((v) => ({ value: v, label: t('notify.opt.' + v) }));

const strList = (v: unknown): string[] => (Array.isArray(v) ? v.map(String) : []);

/**
 * A switch whose stored default is **on**. `!!v` would read a missing key as off,
 * which silently turns two-way sync (or vanish-as-completed) off for any profile
 * snapshot that predates the field — the opposite of what the backend normalizer
 * fills in.
 */
const boolOr = (value: unknown, fallback: boolean): boolean =>
  value == null ? fallback : Boolean(value);

/** A stored, form-emitted or entirely absent sync block, before normalization. */
type SyncLike = { [K in keyof ProfileSync]?: unknown } | null | undefined;

/**
 * Normalize a sync block — read off a stored profile, or emitted by the sync form —
 * into a full `ProfileSync`.
 *
 * Clearing the entity picker emits `undefined`, and JSON drops an undefined on the
 * way to the backend, so the key would never reach the saved profile and "switch the
 * sync off" silently wouldn't stick; `''` is what the backend reads as off. Both
 * switches default **on**, matching the backend normalizer — a profile saved before
 * these fields existed must not come back with two-way sync quietly disabled.
 */
export function toProfileSync(raw: SyncLike): ProfileSync {
  return {
    entity_id: String(raw?.entity_id ?? ''),
    two_way: boolOr(raw?.two_way, true),
    vanish_as_completed: boolOr(raw?.vanish_as_completed, true),
  };
}

/**
 * The `ha-form` schema for a profile's **Sync to a to-do list** group: the list
 * itself, then the two switches that decide what a change on that list means here.
 *
 * There is no separate on/off control — an empty picker *is* off — so the picker is
 * single-valued (a `multiple` one saves an array the backend reads as unusable).
 * *exclude* drops Home Keeper's own to-do lists, exactly as `shoppingSchema` does:
 * mirroring a list onto itself is a loop, and ours accepts no new items anyway.
 */
export function profileSyncSchema(exclude: string[] = []): FormField[] {
  return [
    { name: 'entity_id', selector: selEntity({ domain: 'todo' }, false, exclude) },
    { name: 'two_way', selector: selBool() },
    { name: 'vanish_as_completed', selector: selBool() },
  ];
}

/**
 * The `ha-form` schema for one **profile** (a named, reusable task filter).
 *
 * The include lists come first, then the `exclude_*` lists that subtract from them —
 * so a profile can say "everything overdue except the jobs that need a tradesperson".
 */
/** One entry in the profile form's companion picker: an integration domain + its label. */
export interface CompanionOption {
  value: string;
  label: string;
}

/**
 * The sources a profile can filter by: every **connected** companion, plus every
 * source that already owns a task, plus every declarative companion.
 *
 * The union matters in both directions. A companion can own tasks without ever
 * registering — `managed_by` is the ownership contract, registering is only how a
 * companion appears under Settings, so the registry alone would leave real, filterable
 * tasks unpickable. And a task's owner can go away — uninstall the glue and its tasks
 * are orphaned, not deleted — so the tasks alone would drop a companion out of the
 * picker while a saved profile still names it. A domain a task claims but no companion
 * registers has no display name to borrow, so it labels itself.
 *
 * Home Keeper's own sources all share its domain, so a task's `managed_by` names only
 * one of them ("Device Pulse"). The domain entry takes a fixed label instead, and each
 * source gets its own entry under the narrower key `card-filter.companionKeys` reads:
 * one per declarative companion, listed even before it has made a task, and one for
 * the synced problem sensors once one exists.
 *
 * *selected* is what the profile being edited already names. A value no entry covers
 * still gets one, so a declarative companion deleted since the profile was saved reads
 * as deleted rather than as a raw key, and can be removed from the list.
 *
 * Suggested-but-not-installed companions are deliberately absent: they own no tasks, so
 * filtering by one selects nothing.
 */
export function companionOptions(
  companions: Companion[],
  tasks: Task[],
  declaratives: DeclarativeCompanion[] = [],
  selected: string[] = [],
): CompanionOption[] {
  const names = new Map<string, string>();
  for (const c of companions) {
    if (c.status === 'connected') names.set(c.domain, c.name);
  }
  for (const spec of declaratives) {
    names.set(
      `${COMPANION_KEY_DECLARATIVE_PREFIX}${spec.id}`,
      t('companions.option.declarative', { name: spec.name }),
    );
  }
  for (const task of tasks) {
    const owner = task.managed_by;
    const domain = owner?.integration;
    if (!domain) continue;
    if (domain === HK_DOMAIN) {
      names.set(HK_DOMAIN, t('companions.option.home_keeper'));
      if (companionKeys(task).includes(COMPANION_KEY_PROBLEM_SENSORS)) {
        names.set(COMPANION_KEY_PROBLEM_SENSORS, t('companions.option.problem_sensors'));
      }
      continue;
    }
    // A registered companion's own name wins: it is the one the user sees under
    // Settings → Companions, and `display_name` is free text the owner sets per task.
    if (!names.has(domain)) names.set(domain, owner.display_name || domain);
  }
  for (const value of selected) {
    if (names.has(value)) continue;
    names.set(
      value,
      value.startsWith(COMPANION_KEY_DECLARATIVE_PREFIX)
        ? t('companions.option.declarative_deleted')
        : value,
    );
  }
  return [...names.entries()]
    .map(([value, label]) => ({ value, label }))
    .sort((a, b) => a.label.localeCompare(b.label));
}

export function profileSchema(companions: CompanionOption[] = []): FormField[] {
  // Home Assistant has no companion selector, so the include/exclude pair is a
  // multi-select over *companionOptions* — the integrations this install can actually
  // filter by. Both fields drop out when there are none, rather than showing a picker
  // with nothing in it on an install that runs no companions.
  const companionFields: FormField[] = companions.length
    ? [
        { name: 'companions', selector: selSelect(companions, true) },
        { name: 'exclude_companions', selector: selSelect(companions, true) },
      ]
    : [];
  return [
    { name: 'name', required: true, selector: selText() },
    { name: 'status', selector: selSelect(notifyOptions(NOTIFY_STATUSES)) },
    { name: 'labels', selector: selLabel(true) },
    { name: 'areas', selector: selArea(true) },
    { name: 'devices', selector: selDevice(true) },
    ...(companionFields.length ? [companionFields[0]] : []),
    { name: 'exclude_labels', selector: selLabel(true) },
    { name: 'exclude_areas', selector: selArea(true) },
    { name: 'exclude_devices', selector: selDevice(true) },
    ...(companionFields.length ? [companionFields[1]] : []),
    // Excludes by kind rather than by id, so it is a switch and not a picker: an
    // auto-created buy reminder has no label or area of its own to name.
    { name: 'exclude_shopping', selector: selBool() },
    { name: 'include_use_tasks', selector: selBool() },
  ];
}

/** Flatten a profile to the (flat) `ha-form` data the schema expects. */
export function profileFormData(p: Profile): Record<string, unknown> {
  return {
    name: p.name,
    status: p.filter.status,
    labels: p.filter.labels,
    areas: p.filter.areas,
    devices: p.filter.devices,
    companions: p.filter.companions,
    exclude_labels: p.filter.exclude_labels,
    exclude_areas: p.filter.exclude_areas,
    exclude_devices: p.filter.exclude_devices,
    exclude_companions: p.filter.exclude_companions,
    exclude_shopping: p.filter.exclude_shopping ?? false,
    include_use_tasks: p.filter.include_use_tasks ?? false,
  };
}

/**
 * Rebuild a profile (nested filter) from the flat form data, keeping *id*.
 *
 * The profile form doesn't render the sync fields — they live in their own group —
 * so *sync* carries the profile's existing block through. Omitting it would wipe a
 * configured to-do list the moment somebody renamed the profile.
 */
export function profileFormToProfile(
  id: string,
  data: Record<string, unknown>,
  sync?: SyncLike,
): Profile {
  return {
    id,
    name: String(data.name ?? '').trim() || t('profile.defaultName'),
    sync: toProfileSync(sync),
    filter: {
      status: (data.status as NotifyStatus) ?? 'overdue',
      labels: strList(data.labels),
      areas: strList(data.areas),
      devices: strList(data.devices),
      companions: strList(data.companions),
      exclude_labels: strList(data.exclude_labels),
      exclude_areas: strList(data.exclude_areas),
      exclude_devices: strList(data.exclude_devices),
      exclude_companions: strList(data.exclude_companions),
      exclude_shopping: Boolean(data.exclude_shopping),
      include_use_tasks: Boolean(data.include_use_tasks),
    },
  };
}

/**
 * `#rrggbb` → the `[r, g, b]` triple `color_rgb` renders, or `undefined` for an empty
 * field. The backend stores hex because that is what the companion app puts on the
 * wire; the picker speaks RGB, so the two meet here.
 */
export function hexToRgb(hex: unknown): [number, number, number] | undefined {
  const value = String(hex ?? '')
    .trim()
    .toLowerCase();
  if (!/^#[0-9a-f]{6}$/.test(value)) return undefined;
  return [
    parseInt(value.slice(1, 3), 16),
    parseInt(value.slice(3, 5), 16),
    parseInt(value.slice(5, 7), 16),
  ];
}

/** The `[r, g, b]` triple `color_rgb` gives back → `#rrggbb`. Anything else → `''`. */
export function rgbToHex(value: unknown): string {
  if (!Array.isArray(value) || value.length !== 3) return '';
  const parts = value.map((c) => Number(c));
  if (parts.some((c) => !Number.isInteger(c) || c < 0 || c > 255)) return '';
  return `#${parts.map((c) => c.toString(16).padStart(2, '0')).join('')}`;
}

/**
 * What the profile *filt* selects, as the `notify.scope.*` key naming it.
 *
 * The notification editor states this under its profile picker, because the field
 * that decides a notification's contents is the profile's `status` and lives in
 * another card entirely. A user read the delivery's own "Auto-send when overdue" as
 * that field and got a digest of tasks due months out (#313).
 *
 * Defaults to `overdue` for a missing or unrecognized value, matching
 * `profileFormToProfile` above and `profiles.normalize_filter` on the backend.
 */
export function profileScopeKey(filter: NotifyFilter | undefined): string {
  const status = filter?.status;
  return `notify.scope.${NOTIFY_STATUSES.includes(status as NotifyStatus) ? status : 'overdue'}`;
}

/**
 * The `ha-form` schema for one **notification** (delivery), in the order the panel
 * renders it. *targets* is the live list of allowed notify services; *profiles*
 * populates the profile dropdown (what tasks to send).
 *
 * The panel builds this as three forms rather than one, so it can put text between
 * them: what the chosen profile selects goes under the profile picker, and the two
 * automatic triggers get their own heading at the end. This composed schema stays the
 * single statement of the whole field set.
 */
export function notificationSchema(targets: string[], profiles: Profile[]): FormField[] {
  return [
    ...notificationProfileSchema(profiles),
    ...notificationDeliverySchema(targets),
    ...notificationTriggerSchema(),
  ];
}

/** What this notification is called, and which profile chooses the tasks it sends. */
export function notificationProfileSchema(profiles: Profile[]): FormField[] {
  return [
    { name: 'name', required: true, selector: selText() },
    {
      name: 'profile_id',
      required: true,
      selector: selSelect(profiles.map((p) => ({ value: p.id, label: profileLabel(p, profiles) }))),
    },
  ];
}

/** Where the notification goes and how it lands on the phone. */
export function notificationDeliverySchema(targets: string[]): FormField[] {
  return [
    {
      name: 'targets',
      selector: selSelect(
        targets.map((tg) => ({ value: tg, label: tg })),
        true,
      ),
    },
    { name: 'actions', selector: selSelect(notifyOptions(NOTIFY_ACTIONS), true) },
    { name: 'style', selector: selSelect(notifyOptions(NOTIFY_STYLES)) },
    // How it lands on the phone, kept together and after the delivery basics.
    { name: 'channel', selector: selText() },
    { name: 'urgency', selector: selSelect(notifyOptions(NOTIFY_URGENCIES)) },
    // How it *looks*. After the loudness pair, because a channel is fixed on Android
    // once it exists and these two are not — they are the cheap thing to change.
    { name: 'icon', selector: selIcon() },
    { name: 'color', selector: selColorRgb() },
    { name: 'snooze_hours', selector: selNumber(1) },
  ];
}

/**
 * The two switches that send this notification without an automation, split out of
 * `notificationSchema` so the panel can head them "Triggers" and say what a trigger
 * does. Each one fires on a *crossing*: `async_send_auto` sends when a task in the
 * profile becomes overdue or due soon, and never decides which tasks go in. The
 * overdue one sends again each time the interval of an overdue recurring task passes.
 */
export function notificationTriggerSchema(): FormField[] {
  return [
    { name: 'auto_overdue', selector: selBool() },
    { name: 'auto_due_soon', selector: selBool() },
  ];
}

/** Flatten a notification to the flat `ha-form` data the schema expects. */
export function notifyFormData(n: Notification): Record<string, unknown> {
  return {
    name: n.name,
    profile_id: n.profile_id ?? '',
    targets: n.targets,
    actions: n.actions,
    style: n.style,
    channel: n.channel,
    urgency: n.urgency,
    icon: n.icon,
    color: hexToRgb(n.color),
    snooze_hours: n.snooze_hours,
    auto_overdue: n.auto.overdue,
    auto_due_soon: n.auto.due_soon,
  };
}

/** Rebuild a notification (nested auto) from the flat form data, keeping *id*. */
export function notifyFormToNotification(
  id: string,
  data: Record<string, unknown>,
): Notification {
  return {
    id,
    name: String(data.name ?? '').trim() || t('notify.defaultName'),
    profile_id: data.profile_id ? String(data.profile_id) : null,
    targets: strList(data.targets),
    actions: strList(data.actions) as NotifyAction[],
    style: (data.style as NotifyStyle) ?? 'walk',
    channel: String(data.channel ?? '').trim(),
    urgency: (data.urgency as NotifyUrgency) ?? 'normal',
    icon: normalizeIcon(data.icon),
    color: rgbToHex(data.color),
    snooze_hours: Number(data.snooze_hours ?? 24) || 24,
    auto: { overdue: !!data.auto_overdue, due_soon: !!data.auto_due_soon },
  };
}
