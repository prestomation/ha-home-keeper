/**
 * What an edit form sends: only what the user changed.
 *
 * A form holds a copy of a record from the time it opened. A completion, a service, an
 * integration or a second user can change the record while the form is open. So a save
 * compares the form with that first copy, and puts only the differences on the newest
 * record. The store keeps each field that the save leaves out.
 *
 * Each save of an edit form goes through this module. It is pure: it knows no field names.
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

/** The user's list, with the items that came, changed and went since the form opened. */
function replayList(opened: unknown, edited: unknown[], newest: unknown): unknown[] {
  const before = byKey(opened);
  const now = byKey(newest);
  if (!before || !now) return edited;
  const kept = new Set<string>();
  const result: unknown[] = [];
  for (const item of edited) {
    const key = itemKey(item);
    if (key !== undefined && before.has(key)) {
      kept.add(key);
      // Gone since the form opened. It stays gone, unless the user worked on it.
      if (!now.has(key) && sameValue(before.get(key), item)) continue;
      result.push(now.has(key) ? replay(before.get(key), item, now.get(key)) : item);
    } else {
      if (key !== undefined) kept.add(key);
      result.push(item);
    }
  }
  for (const [key, item] of now) {
    if (!kept.has(key) && !before.has(key)) result.push(item);
  }
  return result;
}

/** The *newest* value with the change from *opened* to *edited* on it. */
export function replay(opened: unknown, edited: unknown, newest: unknown): unknown {
  if (sameValue(opened, edited)) return newest;
  const lists = [opened, newest].every((value) => isEmpty(value) || Array.isArray(value));
  if (Array.isArray(edited) && lists) return replayList(opened, edited, newest);
  if (!isBlock(opened) || !isBlock(edited) || !isBlock(newest)) return edited;
  const result: Values = {};
  for (const key of new Set([...Object.keys(newest), ...Object.keys(edited)])) {
    const value = replay(opened[key], edited[key], newest[key]);
    if (value !== undefined) result[key] = value;
  }
  return result;
}

/** The fields of *edited* that the user changed, each put on its *newest* value. */
export function changedFields<T extends object>(opened: T, edited: T, newest: T): Partial<T> {
  const changes: Partial<T> = {};
  for (const key of Object.keys(edited) as (keyof T)[]) {
    if (!sameValue(opened[key], edited[key])) {
      changes[key] = replay(opened[key], edited[key], newest[key]) as T[keyof T];
    } else if (!(key in opened) && edited[key] !== undefined) {
      // The form left the field out at first, to keep what is stored. Now it clears it.
      changes[key] = edited[key];
    }
  }
  return changes;
}

/**
 * The update that a form sends. *readNewest* reads the record again, and runs only if the
 * user changed a list or a block, because a plain value needs no newer one.
 */
export async function changesToSend<T extends object>(
  opened: T,
  edited: T,
  readNewest: () => Promise<T | undefined>,
): Promise<Partial<T>> {
  const own = changedFields(opened, edited, opened);
  if (!Object.values(own).some((value) => typeof value === 'object' && value !== null)) return own;
  return changedFields(opened, edited, (await readNewest()) ?? opened);
}
