/**
 * What an edit form sends: only what the user changed.
 *
 * A form holds a copy of a record from the time it opened. A completion, a service, an
 * integration or a second user can change the record while the form is open. So a save
 * compares the form with that first copy, and puts only the differences on the newest
 * record. The store keeps each field that the save leaves out.
 *
 * Each save of an edit form goes through this module. It is pure. The only field names that
 * it knows are in `FIELD_GROUPS`.
 */

type Values = Record<string, unknown>;

function isBlock(value: unknown): value is Values {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

/** An absent value, a null, an empty text and an empty list all say "nothing". */
function isEmpty(value: unknown): boolean {
  return value == null || value === '' || (Array.isArray(value) && value.length === 0);
}

const DATE_TIME = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}/;

/** The second of a date with a time, or null for another value. A date picker gives back
 *  the same moment with no milliseconds and in another zone. */
function second(value: unknown): number | null {
  if (typeof value !== 'string' || !DATE_TIME.test(value)) return null;
  return Math.floor(Date.parse(value) / 1000);
}

/** Whether 2 values say the same to the user. */
export function sameValue(a: unknown, b: unknown): boolean {
  if (a === b || (isEmpty(a) && isEmpty(b))) return true;
  if (Array.isArray(a) && Array.isArray(b)) {
    return a.length === b.length && a.every((item, i) => sameValue(item, b[i]));
  }
  if (isBlock(a) && isBlock(b)) {
    return [...Object.keys(a), ...Object.keys(b)].every((key) => sameValue(a[key], b[key]));
  }
  const at = second(a);
  return at !== null && at === second(b);
}

/** What makes an item of a list the same item later: its id, the 2 ids of a link, or the
 *  value itself. Undefined for an item that has none, such as a new part or a season. */
function itemKey(item: unknown): string | undefined {
  if (!isBlock(item)) return JSON.stringify(item);
  if (item.id) return String(item.id);
  const target = item.part_id ?? item.entry_id;
  return item.asset_id && target ? `${item.asset_id}:${target}` : undefined;
}

/** The items by key, or null for a list with an item that has no key. */
function byKey(list: unknown): Map<string, unknown> | null {
  const items = new Map<string, unknown>();
  for (const item of (list ?? []) as unknown[]) {
    const key = itemKey(item);
    if (key === undefined) return null;
    items.set(key, item);
  }
  return items;
}

/** 1 item of a merged list, with its key. An item with no key is a new one of the user. */
interface Entry {
  key?: string;
  item: unknown;
}

const sameEntry = (a: Entry, b: Entry): boolean =>
  a === b || (a.key !== undefined && a.key === b.key);

/**
 * The list that a save stores: the newest order, or the order of the user if the user moved
 * an item. An item that only 1 side added goes directly after the item before it there.
 */
function replayList(opened: unknown, edited: unknown[], newest: unknown): unknown[] {
  const before = byKey(opened);
  const now = byKey(newest);
  if (!before || !now) return edited;
  const mine: Entry[] = [];
  const keys = new Set<string>();
  for (const item of edited) {
    const key = itemKey(item);
    if (key !== undefined) keys.add(key);
    if (key !== undefined && now.has(key)) {
      mine.push({ key, item: replay(before.get(key), item, now.get(key)) });
    } else if (key === undefined || !before.has(key) || !sameValue(before.get(key), item)) {
      // New, or gone since the form opened while the user worked on it. Else it stays gone.
      mine.push({ key, item });
    }
  }
  const merged = new Map(mine.map((entry) => [entry.key, entry]));
  const theirs: Entry[] = [...now]
    .filter(([key]) => keys.has(key) || !before.has(key))
    .map(([key, item]) => merged.get(key) ?? { key, item });

  const old = [...keys].filter((key) => before.has(key));
  const moved = !sameValue(old, [...before.keys()].filter((key) => keys.has(key)));
  const [base, extra] = moved ? [mine, theirs] : [theirs, mine];
  const result = [...base];
  extra.forEach((entry, i) => {
    if (result.some((x) => sameEntry(x, entry))) return;
    const previous = extra[i - 1];
    const at = previous ? result.findIndex((x) => sameEntry(x, previous)) + 1 : 0;
    result.splice(at, 0, entry);
  });
  return result.map((entry) => entry.item);
}

/**
 * The fields that have a meaning only together, in each record and block. If the user
 * changed 1 of them, the save sends all of them from the form. Else the interval of the
 * user can land on the unit of another user, and the backend refuses it or reads it wrong.
 */
export const FIELD_GROUPS: readonly (readonly string[])[] = [
  // The schedule of a task, and the trigger of a companion.
  ['recurrence_type', 'interval', 'unit', 'rrule', 'anchor', 'due', 'sensor'],
  ['trigger'],
  // The schedule of a part.
  ['type', 'replace_interval', 'replace_unit', 'replace_also_every'],
  // A detail of an appliance.
  ['type', 'value', 'track'],
  ['tag_id', 'require_tag_scan'],
  ['due_time_mode', 'due_time'],
];

/** The fields that the user changed, and each field that goes with one of them. */
function touched(opened: Values, edited: Values): { own: Set<string>; grouped: Set<string> } {
  const all = new Set([...Object.keys(opened), ...Object.keys(edited)]);
  const own = new Set([...all].filter((key) => !sameValue(opened[key], edited[key])));
  const groups = FIELD_GROUPS.filter((group) => group.some((key) => own.has(key)));
  return { own, grouped: new Set(groups.flat()) };
}

/** The *newest* value with the change from *opened* to *edited* on it. */
export function replay(opened: unknown, edited: unknown, newest: unknown): unknown {
  if (sameValue(opened, edited)) return newest;
  const lists = [opened, newest].every((value) => isEmpty(value) || Array.isArray(value));
  if (Array.isArray(edited) && lists) return replayList(opened, edited, newest);
  if (!isBlock(opened) || !isBlock(edited) || !isBlock(newest)) return edited;
  const { grouped } = touched(opened, edited);
  const result: Values = {};
  for (const key of new Set([...Object.keys(newest), ...Object.keys(edited)])) {
    const value = grouped.has(key) ? edited[key] : replay(opened[key], edited[key], newest[key]);
    if (value !== undefined) result[key] = value;
  }
  return result;
}

/** *list* with the change of 1 row from *shown* to *edited* on the value that is there. */
export function withChange<T extends { id: string }>(list: T[], shown: T, edited: T): T[] {
  return list.map((x) => (x.id === edited.id ? (replay(shown, edited, x) as T) : x));
}

/** The fields of *edited* that the user changed, each put on its *newest* value. */
export function changedFields<T extends object>(opened: T, edited: T, newest: T): Partial<T> {
  const [was, mine, now] = [opened, edited, newest] as Values[];
  const { own, grouped } = touched(was, mine);
  const changes: Values = {};
  for (const key of Object.keys(mine)) {
    if (grouped.has(key)) changes[key] = mine[key];
    else if (own.has(key)) changes[key] = replay(was[key], mine[key], now[key]);
    // The form left the field out at first, to keep what is stored. Now it clears it.
    else if (!(key in was) && mine[key] !== undefined) changes[key] = mine[key];
  }
  return changes as Partial<T>;
}

/** A save that got no good answer: what the form held, and the fields that it sent. */
export interface Attempt<T = object> {
  form: T;
  sent: Partial<T>;
}

/** Whether the store has the *sent* value. The store adds an id to a new item, and can add
 *  more fields. `key` and `parent` name a step that had no id yet, so they can differ. */
function holds(stored: unknown, sent: unknown): boolean {
  if (Array.isArray(sent) && Array.isArray(stored)) {
    return sent.length === stored.length && sent.every((item, i) => holds(stored[i], item));
  }
  if (!isBlock(sent) || !isBlock(stored)) return sameValue(stored, sent);
  const isNew = !sent.id;
  return Object.keys(sent).every(
    (key) => (isNew && (key === 'key' || key === 'parent')) || sameValue(stored[key], sent[key]),
  );
}

/** *list* with the ids that the store gave to the new items of *sent*. */
function withStoredIds(list: unknown, sent: unknown, stored: unknown): unknown {
  if (!Array.isArray(list) || !Array.isArray(sent) || !Array.isArray(stored)) return list;
  const used = new Set<number>();
  const keys = new Map<unknown, unknown>();
  const items = list.map((item) => {
    if (!isBlock(item) || item.id) return item;
    const at = sent.findIndex((x, i) => !used.has(i) && sameValue(x, item));
    const now = stored[at];
    if (!isBlock(now) || !now.id) return item;
    used.add(at);
    if (item.key) keys.set(item.key, now.key);
    return { ...item, id: now.id, ...(item.key ? { key: now.key } : {}) };
  });
  return items.map((item) =>
    isBlock(item) && keys.has(item.parent) ? { ...item, parent: keys.get(item.parent) } : item,
  );
}

/**
 * The 2 sides of a save after a failed one. The failed save can be in the store, because only
 * its answer was lost. For each field that the store has as it was sent, the user starts from
 * that value. So a value that the user puts back is a change, and a new item is there 1 time.
 */
export function afterFailedSaves<T extends object>(
  opened: T,
  edited: T,
  newest: T,
  attempts: readonly Attempt<T>[],
): { opened: T; edited: T } {
  const from = { ...opened } as Values;
  const to = { ...edited } as Values;
  const now = newest as Values;
  for (const { form, sent } of attempts as readonly Attempt<Values>[]) {
    for (const [key, value] of Object.entries(sent)) {
      if (!holds(now[key], value)) continue;
      from[key] = withStoredIds(form[key], value, now[key]);
      if (key in to) to[key] = withStoredIds(to[key], value, now[key]);
    }
  }
  return { opened: from as T, edited: to as T };
}

/**
 * The update that a form sends. *readNewest* reads the record again, and runs only if the
 * user changed a list or a block, or if a save failed before. A plain value needs no newer one.
 */
export async function changesToSend<T extends object>(
  opened: T,
  edited: T,
  readNewest: () => Promise<T | undefined>,
  attempts: readonly Attempt<T>[] = [],
): Promise<Partial<T>> {
  const own = changedFields(opened, edited, opened);
  const plain = !Object.values(own).some((value) => typeof value === 'object' && value !== null);
  if (plain && !attempts.length) return own;
  const newest = await readNewest();
  if (!newest) return own;
  const sides = afterFailedSaves(opened, edited, newest, attempts);
  return changedFields(sides.opened, sides.edited, newest);
}
