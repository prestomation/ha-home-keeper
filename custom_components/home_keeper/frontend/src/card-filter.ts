import { t } from './i18n';
import type { Asset, HassArea, HassDevice, RecurrenceType, Task } from './types';
import {
  COMPANION_KEY_DECLARATIVE_PREFIX,
  COMPANION_KEY_PROBLEM_SENSORS,
  HK_DOMAIN,
  areaName,
  deviceName,
  endOfZonedDay,
  groupableDeviceId,
  isBuyTask,
  isUseTask,
} from './utils';

/**
 * Pure (DOM-free) filtering / sorting / grouping for the dashboard card, and the
 * parts of it the panel shares — `statusBucket`, `bucketByKey`, `profileMatches`,
 * and the text filter both lists search with. Kept separate from the custom
 * elements so the list-shaping logic — the part with the interesting edge cases —
 * is unit-testable in node without a DOM.
 */

export type CardFilter =
  | 'all'
  | 'overdue'
  | 'soon'
  | 'today'
  | 'no_due'
  | 'shopping'
  | 'counted';
export type CardSort = 'due' | 'name' | 'recent' | 'area';
export type CardGroupBy = 'none' | 'status' | 'area' | 'device';
export type StatusBucket =
  | 'overdue'
  | 'shopping'
  | 'counted'
  | 'soon'
  | 'today'
  | 'later'
  | 'monitored'
  | 'completed'
  | 'disabled'
  | 'none';

/** Lovelace config for `custom:home-keeper-card`. */
export interface HomeKeeperCardConfig {
  type: string;
  /** Card header; omit or set to '' to hide the header entirely. */
  title?: string;
  /** Which tasks to show by due status. Default 'all'. */
  filter?: CardFilter;
  /** Row order. Default 'due'. */
  sort?: CardSort;
  /** Collapsible section grouping. Default 'none'. */
  group_by?: CardGroupBy;
  /** Start every group closed. A group the user opens or closes keeps that state. */
  collapsed?: boolean;
  /** Start these groups closed. A status group by its name (`overdue`, `today`), an area
   *  or a device group by its id. The full key (`status:overdue`) also works. */
  collapsed_groups?: string[];
  /** Start a group closed when it shows more than this many tasks (0 = off). The count
   *  is after `max_items`, so it is the number of rows the group would show. */
  collapse_above?: number;
  /** Restrict to these areas (a task's own area, else its device's area). */
  areas?: string[];
  /** Restrict to tasks attached to these devices. */
  devices?: string[];
  /** Show only tasks matching this saved **profile** (id or name). When set, the
   *  profile's filter (status + labels/areas/devices) decides which tasks show; the
   *  card's own areas/devices/filter fields are ignored. The card's own `labels` (with
   *  `label_match`) still narrow the result. See profileMatches. */
  profile?: string;
  /** Restrict to tasks carrying these HA labels — on the task itself, its device,
   *  or its effective area. The backbone of per-subject cards (one per dog/car/kid). */
  labels?: string[];
  /** When several labels are configured: match a task carrying ANY of them
   *  (default) or only one carrying ALL of them. */
  label_match?: 'any' | 'all';
  /** Restrict to these recurrence types. */
  recurrence_types?: RecurrenceType[];
  /** Only show dated tasks due within this many days (0 = no limit). */
  horizon_days?: number;
  /** Cap the number of rows shown (0 = unlimited). A Show more button adds more rows. */
  max_items?: number;
  /** Hide tasks owned by another integration (managed_by). */
  hide_managed?: boolean;
  /** Include tasks that are disabled (enabled === false). Default false. */
  show_disabled?: boolean;
  /** Show the "+ Add task" affordance in the header. Default true. */
  show_add?: boolean;
  /** Show each task's notes under its name. Default false. */
  show_notes?: boolean;
  /** Show the task's area/device chip. Default true. */
  show_area?: boolean;
  /** Show the task's own label chips. Default false. */
  show_labels?: boolean;
  /** Show the schedule summary under the task name. Default true. */
  show_schedule?: boolean;
  /** Show the completion count under the task name. Default true. */
  show_history_count?: boolean;
  /** Ask for confirmation before completing a task. Default false. */
  confirm_complete?: boolean;
  /** Hide the entire card (header included) instead of showing "No tasks match
   *  this filter." when nothing matches. Default false. Handy for a dashboard
   *  built from several per-subject cards where only the ones with something due
   *  should show. */
  hide_when_empty?: boolean;
}

const CARD_FILTERS: readonly CardFilter[] = [
  'all',
  'overdue',
  'soon',
  'today',
  'no_due',
  'shopping',
  'counted',
];
const CARD_SORTS: readonly CardSort[] = ['due', 'name', 'recent', 'area'];
const CARD_GROUPS: readonly CardGroupBy[] = ['none', 'status', 'area', 'device'];
const CARD_LIST_KEYS = [
  'areas',
  'devices',
  'labels',
  'recurrence_types',
  'collapsed_groups',
] as const;

/**
 * Check a card config and return a copy with each list option as a list (F05-8).
 *
 * In YAML, `areas: kitchen` gives a string, and `new Set('kitchen')` is a set of its
 * letters, so no task matched and the card was empty with no error. A string becomes
 * a list of one. Any other value that is not a list, and an unknown filter, sort or
 * group_by value, is an error, so Home Assistant shows it as a config error.
 */
export function normalizeCardConfig(config: HomeKeeperCardConfig): HomeKeeperCardConfig {
  const out: Record<string, unknown> = { ...config };
  for (const key of CARD_LIST_KEYS) {
    const value = out[key];
    if (value === undefined || value === null) continue;
    if (typeof value === 'string') out[key] = [value];
    else if (!Array.isArray(value)) throw new Error(`Home Keeper card: ${key} must be a list`);
  }
  const enums: [string, readonly string[]][] = [
    ['filter', CARD_FILTERS],
    ['sort', CARD_SORTS],
    ['group_by', CARD_GROUPS],
  ];
  for (const [key, allowed] of enums) {
    const value = out[key];
    if (value === undefined || value === null) continue;
    if (!allowed.includes(value as string)) {
      throw new Error(
        `Home Keeper card: ${key} must be one of ${allowed.join(', ')}, not ${String(value)}`,
      );
    }
  }
  const collapsed = out.collapsed;
  if (collapsed !== undefined && collapsed !== null && typeof collapsed !== 'boolean') {
    throw new Error('Home Keeper card: collapsed must be true or false');
  }
  for (const key of ['collapse_above', 'max_items']) {
    const value = out[key];
    if (value === undefined || value === null) continue;
    if (typeof value !== 'number' || !Number.isFinite(value) || value < 0) {
      throw new Error(`Home Keeper card: ${key} must be a number of 0 or more`);
    }
  }
  return out as unknown as HomeKeeperCardConfig;
}

/** The fewest rows that 1 press of Show more adds. */
export const SHOW_MORE_MIN_STEP = 10;

/** Rows that 1 press of Show more adds: `max_items`, and never fewer than 10. */
export function showMoreStep(maxItems: number): number {
  return Math.max(SHOW_MORE_MIN_STEP, maxItems);
}

/** The row limit after 1 press of Show more. It stops at the number of tasks. */
export function nextShowLimit(limit: number, maxItems: number, total: number): number {
  return Math.min(total, limit + showMoreStep(maxItems));
}

/**
 * Whether a group starts closed under the card's own settings (#435). It reads only
 * the 3 collapse options, so a group the user has opened or closed is not its concern:
 * the card seeds its state from this once per group and then keeps the user's choice.
 */
export function startsCollapsed<T>(group: Group<T>, config: HomeKeeperCardConfig): boolean {
  if (!group.key) return false;
  if (config.collapsed === true) return true;
  const above = Number(config.collapse_above) || 0;
  if (above > 0 && group.items.length > above) return true;
  // A key reads `prefix:name`. A name in the list matches the part after the first colon,
  // so an id that has a colon of its own still matches. YAML can give an id as a number.
  const name = group.key.slice(group.key.indexOf(':') + 1);
  return (config.collapsed_groups ?? []).some((e) => String(e) === group.key || String(e) === name);
}

/**
 * Whether *task* is one of Home Keeper's auto-created "Buy {part}" reminders.
 *
 * Defined in `utils.ts`, beside `isOverdue` and the `statusChipHtml` that reads both,
 * and re-exported here so the pure list-shaping code keeps importing it from one
 * place. See that definition for why both ids are required.
 */
// Re-exported so the panel's list code imports its list predicates from one place,
// the way it already does for `isBuyTask`.
export { isBuyTask, isUseTask };

/** Tasks due within this many days (and not overdue) count as "due soon". */
export const SOON_DAYS = 7;

/**
 * A saved Profile's `due_soon` window, in days. This deliberately differs from the
 * card's 7-day `soon` status bucket: it mirrors the backend `transitions.DUE_SOON_WINDOW`
 * (3 days) so a Profile with `status: due_soon` selects the SAME tasks here as a
 * notification using that Profile does server-side. Keep the two in lockstep.
 */
export const DUE_SOON_DAYS = 3;

/** One day in milliseconds — the unit every "due in N days" window is counted in. */
export const DAY_MS = 86_400_000;

/** End of the calendar day containing `now` (23:59:59.999), in Home Assistant's zone. */
function endOfToday(now: number): number {
  return endOfZonedDay(now);
}

/**
 * The two sections the card and the panel disagree about. Everything else —
 * overdue / soon / later / monitored / none, and the NaN guard for a malformed due
 * date — is common to both surfaces; these two are the per-surface product decision,
 * and the defaults are the card's.
 */
export interface StatusBucketOptions {
  /** Give a task due before midnight its own `today` section, between overdue and
   *  soon. The card does; the panel folds it into `soon`. Default true. */
  today?: boolean;
  /** Give a completed one-off (do-once, now dormant) its own `completed` section
   *  rather than the generic `none`. The panel does; the card doesn't. Default false. */
  completed?: boolean;
}

/** Which status section a task belongs to. See `StatusBucketOptions` for the two
 *  sections that are a per-surface choice. */
export function statusBucket(
  task: Task,
  now = Date.now(),
  opts: StatusBucketOptions = {},
): StatusBucket {
  const { today = true, completed = false } = opts;
  // Ahead of everything, because a switched-off task's date is frozen at whatever it
  // was when the task went off and keeps ageing against work nothing will announce.
  // Bucketed by that date it heads the Overdue section — a pool task switched off for
  // the winter sitting above genuinely late maintenance — and "no schedule" is not it
  // either, since the schedule is intact and only switched off. It gets a section of
  // its own, which both group tables place last.
  if (task.enabled === false) return 'disabled';
  // A dormant triggered/sensor task is "monitored" — armed-but-not-due. An armed one
  // (next_due set) flows through the normal overdue/soon/later logic below.
  if (
    (task.recurrence_type === 'triggered' || task.recurrence_type === 'sensor') &&
    !task.next_due
  )
    return 'monitored';
  // A counted wear item's use task gets its own section, like a buy reminder does —
  // but the check has to sit up **here**, beside `monitored`, not down beside the
  // `shopping` line it is modelled on. A use task is dateless for its whole life, so
  // the `if (!task.next_due) return 'none'` below would swallow it first and the
  // section would never render. It is above the `completed` check too: a use task is
  // completed constantly and that is the normal state, not an end state.
  if (isUseTask(task)) return 'counted';
  if (completed && task.recurrence_type === 'one-off' && !task.next_due && task.last_completed)
    return 'completed';
  if (!task.next_due) return 'none';
  const due = new Date(task.next_due).getTime();
  if (Number.isNaN(due)) return 'none';
  // An auto-created buy reminder gets its own section rather than joining the
  // overdue pile. It is minted as a one-off with no due date, and a dateless
  // one-off is due *now*, so it reads as overdue from the moment a part goes low
  // — sitting beside genuinely late maintenance while nothing is actually late.
  // Only the sections move: it still counts as overdue for the filter pills, the
  // per-task binary sensors and any Profile, so no surface contradicts another.
  // Below the `completed` check so a reminder that was bought still lands there.
  if (isBuyTask(task)) return 'shopping';
  if (due <= now) return 'overdue';
  if (today && due <= endOfToday(now)) return 'today';
  if (due - now <= SOON_DAYS * DAY_MS) return 'soon';
  return 'later';
}

/** A task's effective area: its own, else its attached device's. */
export function taskAreaId(
  task: Task,
  devices?: Record<string, HassDevice>,
): string | undefined {
  if (task.area_id) return task.area_id;
  const dev = task.device_id ? devices?.[task.device_id] : undefined;
  return dev?.area_id ?? undefined;
}

/**
 * Every HA label that scopes a task: its own labels, plus those on its attached
 * device and its effective area. This union is what makes a "label = dog" card
 * pick up both a task tagged `dog` directly and a task on a device labelled `dog`
 * (a Home Keeper virtual-asset device can be labelled in Settings → Devices like
 * any other), so a subject doesn't have to map onto an HA area or device.
 */
export function taskLabelIds(
  task: Task,
  devices?: Record<string, HassDevice>,
  areas?: Record<string, HassArea>,
): Set<string> {
  const ids = new Set<string>(task.labels ?? []);
  const dev = task.device_id ? devices?.[task.device_id] : undefined;
  for (const id of dev?.labels ?? []) ids.add(id);
  const areaId = taskAreaId(task, devices);
  const area = areaId ? areas?.[areaId] : undefined;
  for (const id of area?.labels ?? []) ids.add(id);
  return ids;
}

/** A saved profile's filter (mirrors the backend `profiles.py` shape). */
export interface ProfileFilter {
  status: 'all' | 'overdue' | 'due_soon';
  labels: string[];
  areas: string[];
  devices: string[];
  /** The sources a task must come from, as {@link companionKeys} names them: an
   *  integration domain from `managed_by.integration`, or a narrower Home Keeper key.
   *  Scopes a profile to one source ("just the battery tasks") without every companion
   *  having to learn to apply a label. */
  companions?: string[];
  /** Ids that disqualify a task even when it cleared every include list above.
   *  Empty (or absent, on a profile saved before these existed) excludes nothing. */
  exclude_labels?: string[];
  exclude_areas?: string[];
  exclude_devices?: string[];
  exclude_companions?: string[];
  /** What to do with the auto-created "Buy {part}" reminders. They go by *kind*, not
   *  by id: a buy reminder has no label or area of its own to name. Read it through
   *  {@link buyFilter}. */
  buy_tasks?: string;
  /** Deprecated: `buy_tasks: 'exclude'` as an older version stored it. */
  exclude_shopping?: boolean;
  /** Add the use tasks, which have no due date, under each status. Absent means off. */
  include_use_tasks?: boolean;
}

/** The values of a filter's `buy_tasks`, in the order the form shows them. */
export const BUY_FILTERS = ['include', 'exclude', 'only'] as const;
export type BuyFilter = (typeof BUY_FILTERS)[number];

// parity: buy_filter
/**
 * What *filter* does with buy tasks. `buy_tasks` wins. A filter without it, or with an
 * unknown value, is from before the key existed and has only `exclude_shopping`.
 */
export function buyFilter(filter: Pick<ProfileFilter, 'buy_tasks' | 'exclude_shopping'>): BuyFilter {
  const choice = BUY_FILTERS.find((value) => value === filter.buy_tasks);
  return choice ?? (filter.exclude_shopping ? 'exclude' : 'include');
}

/** The profile that is always there (`profiles.BUILT_IN_ALL_TASKS_ID`). */
export const BUILT_IN_ALL_TASKS_ID = 'home_keeper_all_tasks';

/** The profile that replaced the shopping list setting (`profiles.SHOPPING_PROFILE_ID`). */
export const SHOPPING_PROFILE_ID = 'home_keeper_shopping';

interface NamedProfile {
  id: string;
  name: string;
}

/**
 * The text that a list or a picker shows for *profile*. The built-in profile has a
 * translated name. When a profile of the user in *all* has that name too, the text says
 * which one is built in.
 */
export function profileLabel(profile: NamedProfile, all: NamedProfile[]): string {
  if (profile.id !== BUILT_IN_ALL_TASKS_ID) return profile.name;
  const name = t('profile.all_tasks');
  const taken = all.some((p) => p.id !== BUILT_IN_ALL_TASKS_ID && p.name === name);
  return taken ? t('profile.built_in_named', { name }) : name;
}

/**
 * The profile that *wanted* names, by id, then by name. The twin of
 * `profiles.resolve_profile`: a profile of the user wins a name of the built-in one.
 */
export function findProfile<P extends NamedProfile>(profiles: P[], wanted: string): P | undefined {
  const named = profiles.filter((p) => p.name === wanted);
  return (
    profiles.find((p) => p.id === wanted) ??
    named.find((p) => p.id !== BUILT_IN_ALL_TASKS_ID) ??
    named[0]
  );
}

// parity: companion_keys
/**
 * The Profile `companions` values that name the source of *task* — the twin of
 * `profiles.companion_keys`, pinned to it by `profile_filter_cases.json`.
 *
 * The first is the integration in `managed_by`, the ownership contract a companion
 * sets on `add_task`; an outside integration's `source` stays opaque. Home Keeper's
 * own sources all share its domain, so each adds a narrower key a Profile can name: a
 * declarative-companion task adds `home_keeper:declarative:<spec_id>`, and a synced
 * problem sensor adds `home_keeper:problem_sensors`.
 */
export function companionKeys(task: Task): string[] {
  const keys: string[] = [];
  const integration = task.managed_by?.integration;
  if (integration) keys.push(integration);
  // Only a task Home Keeper owns reads its `source`: another integration's is its own
  // namespace, and a key there that shares a name proves nothing.
  if (integration !== HK_DOMAIN) return keys;
  const source = task.source as Record<string, unknown> | null | undefined;
  const specId = (source?.declarative_companion as { spec_id?: string } | null | undefined)
    ?.spec_id;
  if (specId) keys.push(`${COMPANION_KEY_DECLARATIVE_PREFIX}${specId}`);
  // A mapping, as on the Python side, which reads nothing else as a synced problem: a
  // list is an object in JavaScript, but it is not a mapping.
  const problem = source?.problem_sensor;
  if (problem && typeof problem === 'object' && !Array.isArray(problem)) {
    keys.push(COMPANION_KEY_PROBLEM_SENSORS);
  }
  return keys;
}

/**
 * Whether a configured id list names `id`. A task with no area or no device has no id
 * to name, so it matches no list — which is what keeps a non-empty exclude list from
 * sweeping up every unattached task. An absent list names nothing.
 */
function listHas(list: string[] | undefined, id: string | null | undefined): boolean {
  // Stryker disable next-line ConditionalExpression: equivalent — this guard narrows
  // `id` to a string for `includes`; a list of real ids can never contain null,
  // undefined or '', so falling through would return false for those anyway.
  if (!id) return false;
  return list?.includes(id) ?? false;
}

// parity: profile_filter
/**
 * Whether *task* matches a saved profile's *filter*. Mirrors the backend
 * `profiles.matches_filter` so a Profile selects the same tasks here (card / admin
 * list) as a notification using it does server-side: the same 3-day `due_soon` window
 * (`DUE_SOON_DAYS` ↔ `transitions.DUE_SOON_WINDOW`) and the same **effective**
 * label/area resolution — own ids plus those inherited via the task's device and area.
 * The backend reaches parity by enriching tasks with their effective ids before
 * matching (`notifier.effective_filter_tasks`); here we resolve them inline via
 * `taskLabelIds`/`taskAreaId`.
 *
 * The `exclude_*` lists subtract after the include lists and win over them, so
 * "everything except the jobs that need a tradesperson" is one profile rather than a
 * label on every task that isn't one. They read the same effective ids, so excluding a
 * label also drops a task that only inherits it from its device or area.
 * `buy_tasks` works by *kind*, read through {@link buyFilter}: it leaves out the
 * auto-created buy reminders, which carry no id of their own, or every other task.
 *
 * `companions` scopes by the source that owns a task, read through
 * {@link companionKeys}: a task matches a list when any of its keys is in it. That is
 * how "a card of just the battery tasks" stays one saved profile instead of a setting
 * each companion has to grow.
 *
 * A `problem`-sensor-synced task is an ordinary member of the set. It carries a
 * `next_due` of the moment its sensor went bad while the problem stands, so it reads as
 * overdue, and drops back to `next_due: null` (excluded below) once the sensor clears.
 * Dropping the armed ones outright hid every synced problem from every Profile, under
 * every status (#248). Walk notifications keep them too, and
 * `notifications.actions_for` gives them a Snooze button.
 */
export function profileMatches(
  task: Task,
  filter: ProfileFilter,
  devices?: Record<string, HassDevice>,
  areas?: Record<string, HassArea>,
  now = Date.now(),
): boolean {
  if (task.enabled === false) return false;
  if (!task.next_due) {
    // A use task has no date. The switch adds it under each status.
    if (!filter.include_use_tasks || task.recurrence_type !== 'use') return false;
  } else {
    // Status windows match the backend exactly: overdue = due at/before now; due_soon =
    // overdue or due within DUE_SOON_DAYS; all = any dated, enabled task.
    const due = new Date(task.next_due).getTime();
    const status = filter.status || 'overdue';
    if (status === 'overdue' && due > now) return false;
    if (status === 'due_soon' && due > now + DUE_SOON_DAYS * DAY_MS) return false;
  }
  const taskLabels = taskLabelIds(task, devices, areas);
  const areaId = taskAreaId(task, devices);
  const labels = filter.labels ?? [];
  if (labels.length && !labels.some((id) => taskLabels.has(id))) return false;
  const wantAreas = filter.areas ?? [];
  if (wantAreas.length && !listHas(wantAreas, areaId)) return false;
  const wantDevices = filter.devices ?? [];
  if (wantDevices.length && !listHas(wantDevices, task.device_id)) return false;
  // Every companion key of the task. A task nobody claims has none, so it fails a
  // non-empty include list and is spared by every exclude list.
  const companions = companionKeys(task);
  const wantCompanions = filter.companions ?? [];
  if (wantCompanions.length && !companions.some((key) => wantCompanions.includes(key))) {
    return false;
  }
  // Exclusions subtract, and win over the include lists above.
  if (filter.exclude_labels?.some((id) => taskLabels.has(id))) return false;
  if (listHas(filter.exclude_areas, areaId)) return false;
  if (listHas(filter.exclude_devices, task.device_id)) return false;
  // By kind rather than by id — a buy reminder has none of its own to name.
  const buy = buyFilter(filter);
  if (buy !== 'include' && (buy === 'only') !== isBuyTask(task)) return false;
  const excluded = filter.exclude_companions ?? [];
  return !companions.some((key) => excluded.includes(key));
}

/**
 * Whether *filter* selects at least one of *tasks* right now, **ignoring its status**.
 *
 * A different question from `profileMatches`, and deliberately so. The Settings →
 * Notifications footer asks "is there anything here to send a real card about?", which
 * a profile set to Overdue answers `true` on a quiet day: it still owns tasks, none of
 * them is late yet. That is why the Test button sends `status: 'all'` — the status the
 * profile *saves* decides what it delivers on a schedule, not what a test can reach.
 * A notification sends dated tasks only (`profiles.due_queue`), so a use task is not one.
 *
 * Answered from the panel's own task list rather than by asking the backend, so the
 * button can repaint on every profile change in the form without a round trip.
 */
export function profileHasAnyTask(
  tasks: Task[],
  filter: ProfileFilter,
  devices?: Record<string, HassDevice>,
  areas?: Record<string, HassArea>,
  now = Date.now(),
): boolean {
  return tasks.some(
    (task) =>
      !!task.next_due && profileMatches(task, { ...filter, status: 'all' }, devices, areas, now),
  );
}

/**
 * Fold a string to the form the panel's text filter compares on: no diacritics,
 * lower case, single spaces, and no space at either end.
 *
 * `toLowerCase` and not `toLocaleLowerCase`. The locale-sensitive form maps a
 * Turkish capital "I" to a dotless "ı", so two people reading the same list would
 * fold it two ways. The diacritic strip is what lets someone type "cistic" and find
 * "Čistič"; it changes nothing for Cyrillic or Han, where the marks are not
 * separable.
 */
export function normalizeSearch(value: string | null | undefined): string {
  return String(value ?? '')
    .normalize('NFD')
    .replace(/\p{Diacritic}/gu, '')
    .toLowerCase()
    .replace(/\s+/g, ' ')
    .trim();
}

/**
 * Whether every word of *query* is somewhere in *fields*.
 *
 * Word by word rather than one substring, so "water filter" finds the task
 * "Replace filter" on the appliance "Water heater". Which order the words come out
 * in is not something the reader must guess.
 *
 * A query with no words matches everything, which is what makes an empty box show
 * the whole list. That case is carried by `every` on an empty array rather than by
 * an early return: an early return here is true whichever way it is written, so it
 * would be a mutant no test could kill.
 */
export function matchesQuery(fields: (string | null | undefined)[], query: string): boolean {
  // Stryker disable next-line MethodExpression: equivalent — `normalizeSearch` has
  // already trimmed and collapsed, so the split can only yield an empty segment for
  // an empty query, and `includes('')` is true anyway. The filter states the intent.
  const terms = normalizeSearch(query).split(' ').filter(Boolean);
  // Joined with a space so a word can never match across two fields' contents.
  // Stryker disable next-line MethodExpression: equivalent — dropping the filter only
  // doubles a separator, and a term never holds a space, so nothing can match across
  // one. The filter keeps the haystack readable when it is inspected.
  const haystack = fields.map(normalizeSearch).filter(Boolean).join(' ');
  return terms.every((term) => haystack.includes(term));
}

/**
 * Whether *task* matches the panel's text filter.
 *
 * The fields are what identifies a task to the person looking for it: what it is
 * called, what they wrote on it, where it is, and which integration supplied it.
 * The integration name is the one that answers the reason this filter exists — a
 * household running several companions gets many generated tasks, and their owner
 * is what separates them (#297).
 */
export function taskMatchesQuery(
  task: Task,
  query: string,
  devices?: Record<string, HassDevice>,
  areas?: Record<string, HassArea>,
): boolean {
  return matchesQuery(
    [
      task.name,
      task.notes,
      deviceName(devices, task.device_id),
      // The effective area: a task with none of its own is placed by its device.
      areaName(areas, taskAreaId(task, devices)),
      task.managed_by?.display_name,
      // Stryker disable next-line ArrayDeclaration: equivalent — any element the
      // fallback could hold instead carries no `label`, which normalizes to '' and is
      // dropped from the haystack, so the empty array cannot be told from a full one.
      ...(task.task_chips ?? []).map((chip) => chip.label),
    ],
    query,
  );
}

/**
 * Whether *asset* matches the panel's text filter.
 *
 * The device name is not optional here: an appliance with no name of its own is
 * titled from its device in the list, so leaving it out would fail to match a row
 * on the very word that row shows.
 */
export function assetMatchesQuery(
  asset: Asset,
  query: string,
  devices?: Record<string, HassDevice>,
  areas?: Record<string, HassArea>,
): boolean {
  return matchesQuery(
    [
      asset.name,
      asset.notes,
      asset.manufacturer,
      asset.model,
      asset.serial_number,
      deviceName(devices, asset.device_id),
      areaName(areas, asset.area_id),
    ],
    query,
  );
}

function matchesLabels(
  taskLabels: Set<string>,
  wanted: Set<string>,
  mode: 'any' | 'all',
): boolean {
  if (mode === 'all') {
    for (const id of wanted) if (!taskLabels.has(id)) return false;
    return true;
  }
  for (const id of wanted) if (taskLabels.has(id)) return true;
  return false;
}

function matchesFilter(task: Task, filter: CardFilter, now: number): boolean {
  const due = task.next_due ? new Date(task.next_due).getTime() : NaN;
  const dated = !Number.isNaN(due);
  switch (filter) {
    case 'overdue':
      // Late work only. A buy reminder is overdue by the clock — dateless one-off,
      // therefore due now — but `filter: shopping` is how a card asks for those, and a
      // card set to `overdue` with `group_by: status` otherwise drew a Shopping section
      // under an Overdue filter. Matches the panel's own Overdue pill: the two describe
      // one idea and must not disagree about which tasks it holds. A switched-off
      // task is not late work either, also when `show_disabled` lets it into the
      // card (F05-7): the panel pill leaves it out too.
      return task.enabled !== false && dated && due <= now && !isBuyTask(task);
    case 'soon':
      // No Today bucket here, the same as the panel's Due soon pill (PANEL_BUCKETS).
      // With the card default a task due later today is 'today', so a Due soon card
      // dropped it on its due day (F05-1).
      return statusBucket(task, now, { today: false }) === 'soon';
    case 'today':
      // Everything actionable today: overdue plus anything due before midnight. A
      // switched-off task is not actionable (F05-7).
      return task.enabled !== false && dated && due <= endOfToday(now);
    case 'no_due':
      return !dated;
    case 'shopping':
      return isBuyTask(task);
    case 'counted':
      return isUseTask(task);
    case 'all':
    default:
      return true;
  }
}

/**
 * Whether *task* passes the card's own **Limit to labels** setting. No labels set
 * passes every task. `filterTasks` and a profile card both use it, so the setting
 * narrows a profile result the same way it narrows a plain card.
 */
export function matchesCardLabels(
  task: Task,
  config: HomeKeeperCardConfig,
  devices?: Record<string, HassDevice>,
  areas?: Record<string, HassArea>,
): boolean {
  if (!config.labels?.length) return true;
  return matchesLabels(
    taskLabelIds(task, devices, areas),
    new Set(config.labels),
    config.label_match === 'all' ? 'all' : 'any',
  );
}

/**
 * Apply every configured filter, returning the surviving tasks (unsorted).
 *
 * `areas` is the HA area registry (passed last to stay backward-compatible with
 * existing positional callers); it's only needed so a label filter can match a
 * task via the labels on its effective area.
 */
export function filterTasks(
  tasks: Task[],
  config: HomeKeeperCardConfig,
  devices?: Record<string, HassDevice>,
  now = Date.now(),
  areas?: Record<string, HassArea>,
): Task[] {
  const areaSet = config.areas?.length ? new Set(config.areas) : null;
  const devSet = config.devices?.length ? new Set(config.devices) : null;
  const recTypes = config.recurrence_types?.length ? new Set(config.recurrence_types) : null;
  const filter = config.filter ?? 'all';
  const horizon = Math.max(0, Number(config.horizon_days) || 0);
  // The horizon is an "upcoming dated window"; it's meaningless for the filters that
  // select undated tasks, so skip it there (else the list is always empty — an
  // undated task has no date to fall within the window). `counted` is one of them: a
  // use task carries no due date for its whole life.
  const undatedFilters: CardFilter[] = ['no_due', 'shopping', 'counted'];
  const horizonCutoff =
    horizon > 0 && !undatedFilters.includes(filter) ? now + horizon * DAY_MS : 0;

  return tasks.filter((task) => {
    if (!config.show_disabled && task.enabled === false) return false;
    if (config.hide_managed && task.managed_by) return false;
    if (areaSet && !areaSet.has(taskAreaId(task, devices) ?? '')) return false;
    if (devSet && !devSet.has(task.device_id ?? '')) return false;
    if (!matchesCardLabels(task, config, devices, areas)) return false;
    if (recTypes && !recTypes.has(task.recurrence_type)) return false;
    if (!matchesFilter(task, filter, now)) return false;
    if (horizonCutoff) {
      // Window view: keep overdue + anything due within the horizon; drop undated.
      const due = task.next_due ? new Date(task.next_due).getTime() : NaN;
      if (Number.isNaN(due) || due > horizonCutoff) return false;
    }
    return true;
  });
}

/** Sort a copy of `tasks` by the configured order. */
export function sortTasks(
  tasks: Task[],
  sort: CardSort = 'due',
  areas?: Record<string, HassArea>,
  devices?: Record<string, HassDevice>,
): Task[] {
  const copy = [...tasks];
  const dueOf = (task: Task): number =>
    task.next_due ? new Date(task.next_due).getTime() || Infinity : Infinity;
  const lastOf = (task: Task): number =>
    task.last_completed ? new Date(task.last_completed).getTime() || 0 : 0;
  switch (sort) {
    case 'name':
      copy.sort((a, b) => (a.name || '').localeCompare(b.name || ''));
      break;
    case 'recent':
      // Most recently completed first; never-completed sink to the bottom.
      copy.sort((a, b) => lastOf(b) - lastOf(a) || dueOf(a) - dueOf(b));
      break;
    case 'area':
      copy.sort((a, b) => {
        const an = areaName(areas, taskAreaId(a, devices));
        const bn = areaName(areas, taskAreaId(b, devices));
        return an.localeCompare(bn) || dueOf(a) - dueOf(b);
      });
      break;
    case 'due':
    default:
      copy.sort((a, b) => dueOf(a) - dueOf(b));
  }
  return copy;
}

/** One bucket of rows rendered under a collapsible section header. Defaults to a
 *  group of tasks — the panel groups appliances with the same primitive. */
export interface Group<T = Task> {
  /** Stable key for remembering collapse state, e.g. "status:overdue". */
  key: string;
  /** Section header text; empty string renders the rows ungrouped. */
  label: string;
  items: T[];
}

const STATUS_ORDER: { bucket: StatusBucket; labelKey: string }[] = [
  { bucket: 'overdue', labelKey: 'chip.overdue' },
  { bucket: 'shopping', labelKey: 'filter.shopping' },
  // A counted wear item's use task buckets as `counted`, so the card needs the row:
  // `groupTasks` builds its sections from this table alone, and a bucket with no row
  // here matches nothing and drops the task. Placed where the panel's own table
  // places it (`panel-controls.ts`), among the sections you act on.
  { bucket: 'counted', labelKey: 'filter.counted' },
  { bucket: 'today', labelKey: 'due.today' },
  { bucket: 'soon', labelKey: 'filter.soon' },
  { bucket: 'later', labelKey: 'section.later' },
  { bucket: 'monitored', labelKey: 'section.monitored' },
  { bucket: 'none', labelKey: 'section.noSchedule' },
  // Last. A card is only ever shown these when its own `show_disabled` is on, and
  // they are the rows there is nothing to do about.
  { bucket: 'disabled', labelKey: 'section.disabled' },
];

/**
 * Bucket the (already sorted) tasks into labelled sections. `none` returns a
 * single unlabelled group so the caller can render rows flat.
 */
export function groupTasks(
  tasks: Task[],
  groupBy: CardGroupBy = 'none',
  areas?: Record<string, HassArea>,
  devices?: Record<string, HassDevice>,
  now = Date.now(),
): Group[] {
  if (groupBy === 'status') {
    return STATUS_ORDER.map(({ bucket, labelKey }) => ({
      key: `status:${bucket}`,
      label: bucket === 'today' ? capitalize(t(labelKey)) : t(labelKey),
      items: tasks.filter((task) => statusBucket(task, now) === bucket),
    })).filter((g) => g.items.length);
  }
  if (groupBy === 'area') {
    return bucketByKey(
      tasks,
      (task) => taskAreaId(task, devices),
      (id) => areaName(areas, id),
      t('section.unassigned'),
      'area',
    );
  }
  if (groupBy === 'device') {
    return bucketByKey(
      tasks,
      // A device with no name to head a section with — gone from the registry, or
      // present but nameless — sends its tasks to "No device" rather than under a bare
      // id or an empty heading.
      (task) => groupableDeviceId(devices, task.device_id),
      (id) => deviceName(devices, id),
      t('section.noDevice'),
      'device',
    );
  }
  return [{ key: '', label: '', items: tasks }];
}

function capitalize(s: string): string {
  return s ? s.charAt(0).toUpperCase() + s.slice(1) : s;
}

/**
 * Bucket items by a key, label each section, sort sections alphabetically and sink
 * the "no key" fallback bucket to the bottom. Keys are namespaced by *prefix* so
 * collapse state never collides between grouping modes. Generic over the item type:
 * the card groups tasks, the panel also groups appliances.
 */
export function bucketByKey<T>(
  items: T[],
  keyOf: (item: T) => string | undefined,
  labelOf: (key: string) => string,
  fallbackLabel: string,
  prefix: string,
): Group<T>[] {
  const buckets = new Map<string, T[]>();
  for (const item of items) {
    const k = keyOf(item) || '';
    const arr = buckets.get(k);
    if (arr) arr.push(item);
    else buckets.set(k, [item]);
  }
  const fallbackKey = `${prefix}:none`;
  const groups: Group<T>[] = [];
  for (const [k, arr] of buckets) {
    groups.push({
      key: k ? `${prefix}:${k}` : fallbackKey,
      label: k ? labelOf(k) : fallbackLabel,
      items: arr,
    });
  }
  // Alphabetical sections, with the "no key" fallback sunk to the bottom.
  groups.sort((a, b) => {
    const af = a.key === fallbackKey;
    const bf = b.key === fallbackKey;
    if (af !== bf) return af ? 1 : -1;
    return a.label.localeCompare(b.label);
  });
  return groups;
}
