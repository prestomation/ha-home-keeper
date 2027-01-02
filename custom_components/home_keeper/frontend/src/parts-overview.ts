import { matchesQuery } from './card-filter';
import type { Asset, HassArea, HassDevice, Part, Task } from './types';
import {
  areaName,
  effectiveAreaId,
  formatQuantity,
  isBuyTask,
  isCompletedOneOff,
  isUseTask,
} from './utils';

/**
 * The pure logic of the Parts view: which parts it lists, how it filters, counts,
 * sorts and groups them, and which task belongs to a part. It reads no panel state and
 * no clock, so each rule has a direct test.
 */

/** A part and its appliance. */
export interface PartOn {
  asset: Asset;
  part: Part;
}

/** One line of the view: a part and the appliance that holds it. */
export interface PartRow extends PartOn {
  /** The part that holds the stock: the same part, or the one that it shares. */
  held: PartOn;
  /** The title that the appliance shows (`assetTitle`). */
  title: string;
  /** The position of the part on its appliance, from 0. */
  order: number;
  /** Where the part is kept, or null when nothing says so (`partPlace`). */
  place: PartPlace | null;
}

/** Where a part is kept. */
export interface PartPlace {
  /** The area name, the text of the user, or both. */
  text: string;
  /** The part names no place, and this is the area of its appliance. */
  inherited: boolean;
  /** Equal for 2 parts in the same place, and the heading of that place. */
  key: string;
  label: string;
  /** What the user wrote about a spot inside the area. Empty without an area. */
  spot: string;
}

/**
 * The place of a part: its own area and text, else the area of its appliance. An
 * appliance on a device of another integration can have no area of its own, and its
 * device then gives it.
 */
export function partPlace(
  part: Part,
  asset: Asset,
  devices?: Record<string, HassDevice>,
  areas?: Record<string, HassArea>,
): PartPlace | null {
  const spot = (part.where ?? '').trim();
  const own = part.area_id || null;
  if (!own && spot) {
    return { text: spot, inherited: false, key: `where:${spot.toLowerCase()}`, label: spot, spot: '' };
  }
  const areaId = own ?? effectiveAreaId(asset, devices);
  if (!areaId) return null;
  const label = areaName(areas, areaId);
  return {
    text: spot ? `${label} · ${spot}` : label,
    inherited: !own,
    key: `area:${areaId}`,
    label,
    spot,
  };
}

/** A copy of *list* with the item at *index* moved 1 place, up (-1) or down (1). A move
 *  past an end changes nothing. */
export function moveItem<T>(list: readonly T[], index: number, step: -1 | 1): T[] {
  const moved = [...list];
  const to = index + step;
  if (to < 0 || to >= list.length) return moved;
  [moved[index], moved[to]] = [moved[to], moved[index]];
  return moved;
}

// parity: stock_holder
/** The part that holds the stock of *part*: itself, or the part that it names. A link to
 *  a part that is gone reads as no link, as in the backend (`assets.stock_owner`). */
export function stockHolder(assets: readonly Asset[], asset: Asset, part: Part): PartOn {
  const source = part.stock_source;
  const owner = source ? assets.find((a) => a.id === source.asset_id) : undefined;
  const held = owner?.parts?.find((x) => x.id === source?.part_id);
  return owner && held ? { asset: owner, part: held } : { asset, part };
}

/** The unit of the stock that *part* takes its amount from (`assets.part_stock_unit`). */
export function stockUnitOf(assets: readonly Asset[], part: Part): string {
  return (stockHolder(assets, { id: '' } as Asset, part).part.stock_unit ?? '').trim();
}

// parity: same_unit
/** Whether 2 units are 1 unit with 2 spellings, such as `ml` and `mL`. */
export function sameUnit(one: string, other: string): boolean {
  const plain = (unit: string): string => unit.toLowerCase().replace(/\s+/g, '');
  return plain(one) === plain(other);
}

// parity: new_unit
/** Each part whose stock has another unit in *after*, as it was before, with its old unit.
 *  A part with a new link is not here: the form asks about it when you select the stock. */
export function partsWithNewUnit(
  before: readonly Asset[],
  after: readonly Asset[],
): (PartOn & { unit: string })[] {
  return after.flatMap((asset) => {
    const was = before.find((x) => x.id === asset.id);
    return (asset.parts ?? []).flatMap((part) => {
      const old = was?.parts?.find((x) => x.id === part.id);
      const link = part.stock_source;
      if (!was || !old) return [];
      const first = old.stock_source;
      if (link && (link.asset_id !== first?.asset_id || link.part_id !== first.part_id)) return [];
      const unit = stockUnitOf(before, old);
      return sameUnit(unit, stockUnitOf(after, part)) ? [] : [{ asset: was, part: old, unit }];
    });
  });
}

/** The amounts that a save of *after* removes, because they are in an old unit
 *  (`assets.drop_old_amounts`): what has the amount, and the amount with its unit. */
export function amountsInOldUnit(
  before: readonly Asset[],
  after: readonly Asset[],
  tasks: readonly Task[],
  label: (on: PartOn) => string,
): { name: string; amount: string; managed?: boolean }[] {
  return partsWithNewUnit(before, after).flatMap(({ asset, part, unit }) => {
    const n = part.consume_quantity;
    const now = after.find((x) => x.id === asset.id)?.parts?.find((x) => x.id === part.id);
    const lost: { name: string; amount: string; managed?: boolean }[] =
      n != null && now?.consume_quantity === n
        ? [{ name: label({ asset, part }), amount: formatQuantity(n, unit) }]
        : [];
    for (const task of tasks) {
      for (const link of task.source?.parts ?? []) {
        if (link.asset_id !== asset.id || link.part_id !== part.id) continue;
        if (link.quantity != null) {
          const amount = formatQuantity(link.quantity, unit);
          lost.push({ name: task.name, amount, managed: Boolean(task.managed_by) });
        }
      }
    }
    return lost;
  });
}

/** The parts that use the stock of the part *partId* of *assetId*. */
export function stockUsers(
  assets: readonly Asset[],
  assetId: string | undefined,
  partId: string | undefined,
): PartOn[] {
  if (!assetId || !partId) return [];
  return assets.flatMap((asset) =>
    (asset.parts ?? [])
      .filter(
        ({ stock_source: s }) => s?.asset_id === assetId && s.part_id === partId,
      )
      .map((part) => ({ asset, part })),
  );
}

/** The parts whose stock the part *own* can use: each one that has a count and that holds
 *  it itself. None when *own* holds the stock of other parts, because a link has 1 level. */
export function stockChoices(
  assets: readonly Asset[],
  assetId: string | undefined,
  own: Part,
): PartOn[] {
  if (stockUsers(assets, assetId, own.id).length) return [];
  return assets
    .filter((asset) => !asset.archived_at || asset.id === own.stock_source?.asset_id)
    .flatMap((asset) =>
      (asset.parts ?? [])
        .filter(
          (part) =>
            part.id &&
            !(asset.id === assetId && part.id === own.id) &&
            (part.stock != null ||
              (own.stock_source?.asset_id === asset.id && own.stock_source.part_id === part.id)),
        )
        .map((part) => ({ asset, part })),
    );
}

export const PARTS_FILTERS = ['all', 'low', 'wear', 'uncounted'] as const;
export type PartsFilter = (typeof PARTS_FILTERS)[number];

export const PARTS_GROUPS = ['appliance', 'type', 'location'] as const;
export type PartsGroup = (typeof PARTS_GROUPS)[number];

export const PARTS_SORTS = ['name', 'stock', 'replaced', 'manual'] as const;
export type PartsSort = (typeof PARTS_SORTS)[number];

/** The 2 modes of the Appliances tab. */
export const ASSET_MODES = ['appliances', 'parts'] as const;
export type AssetMode = (typeof ASSET_MODES)[number];

function oneOf<T extends string>(list: readonly T[], value: unknown, fallback: T): T {
  return (list as readonly unknown[]).includes(value) ? (value as T) : fallback;
}

/** A stored choice reads as the default when the value is not a known one. */
export function parsePartsFilter(value: unknown): PartsFilter {
  return oneOf(PARTS_FILTERS, value, 'all');
}
export function parsePartsGroup(value: unknown): PartsGroup {
  return oneOf(PARTS_GROUPS, value, 'appliance');
}
export function parsePartsSort(value: unknown): PartsSort {
  return oneOf(PARTS_SORTS, value, 'name');
}
export function parsePartsMode(value: unknown): AssetMode {
  return oneOf(ASSET_MODES, value, 'appliances');
}

// parity: part_low
/** Low stock: a count at or below the reorder point. Needs both numbers. */
export function isLowPart(part: Part): boolean {
  return part.stock != null && part.reorder_at != null && part.stock <= part.reorder_at;
}

// parity: part_tracks_stock
/** Not counted: the part tracks no stock. */
export function isUncountedPart(part: Part): boolean {
  return part.stock == null;
}

/**
 * The parts to list. Only the appliances of the chosen scope count: active ones, or
 * archived ones when the Archived scope is on. A part with no id is left out, because
 * nothing can change its stock.
 */
export function collectParts(
  assets: Asset[],
  archived: boolean,
  titleOf: (asset: Asset) => string,
  placeOf: (part: Part, asset: Asset) => PartPlace | null = () => null,
): PartRow[] {
  const rows: PartRow[] = [];
  for (const asset of assets) {
    if (Boolean(asset.archived_at) !== archived) continue;
    const title = titleOf(asset);
    // Stryker disable next-line ArrayDeclaration: equivalent — a fallback element has no
    // `id`, and the check below skips it, so no test can tell it from the empty array.
    (asset.parts ?? []).forEach((part, order) => {
      if (!part.id) return;
      // A shared stock is in 1 place, so the row shows where that is.
      const held = stockHolder(assets, asset, part);
      const place = placeOf(held.part, held.asset);
      rows.push({ asset, part, held, title, order, place });
    });
  }
  return rows;
}

/** The text filter: name, part number, vendor, place and the appliance title. */
export function partMatchesQuery(row: PartRow, query: string): boolean {
  return matchesQuery(
    [row.part.name, row.part.part_number, row.part.vendor, row.place?.text, row.title],
    query,
  );
}

/** The rows with low stock, 1 for each stock. A shared stock shows on the row of its
 *  holder, or on the first row that uses it when these rows do not have the holder. */
export function lowRows(rows: PartRow[]): PartRow[] {
  const listed = new Set(rows.map((r) => r.part));
  const seen = new Set<Part>();
  return rows.filter(({ part, held }) => {
    if (!isLowPart(held.part) || seen.has(held.part)) return false;
    if (held.part !== part && listed.has(held.part)) return false;
    seen.add(held.part);
    return true;
  });
}

export interface PartsCounts {
  all: number;
  low: number;
  wear: number;
  uncounted: number;
}

export function countParts(rows: PartRow[]): PartsCounts {
  return {
    all: rows.length,
    low: lowRows(rows).length,
    wear: rows.filter((r) => r.part.type === 'wear').length,
    uncounted: rows.filter((r) => isUncountedPart(r.held.part)).length,
  };
}

export function filterParts(rows: PartRow[], filter: PartsFilter): PartRow[] {
  switch (filter) {
    case 'low':
      return lowRows(rows);
    case 'wear':
      return rows.filter((r) => r.part.type === 'wear');
    case 'uncounted':
      return rows.filter((r) => isUncountedPart(r.held.part));
    default:
      return rows;
  }
}

const byText = (a: string, b: string): number => a.localeCompare(b, undefined, { sensitivity: 'base' });

/** A value that sorts last when it is missing. */
function lastWhenMissing<T>(a: T | null | undefined, b: T | null | undefined, cmp: (x: T, y: T) => number): number {
  if (a == null && b == null) return 0;
  if (a == null) return 1;
  if (b == null) return -1;
  return cmp(a, b);
}

/**
 * Sort a copy of the rows. Name is the tie-break for every order, then the appliance
 * title. Stock goes lowest first with the uncounted last. Last replaced goes oldest
 * first with the never replaced last. Manual keeps the order that the user gave the
 * parts of each appliance, and the appliances follow their title.
 */
export function sortParts(rows: PartRow[], sort: PartsSort): PartRow[] {
  const name = (a: PartRow, b: PartRow): number =>
    byText(a.part.name, b.part.name) || byText(a.title, b.title);
  const key = (a: PartRow, b: PartRow): number => {
    if (sort === 'manual') {
      return byText(a.title, b.title) || byText(a.asset.id, b.asset.id) || a.order - b.order;
    }
    if (sort === 'stock') {
      return lastWhenMissing(a.held.part.stock, b.held.part.stock, (x, y) => x - y);
    }
    if (sort === 'replaced') {
      return lastWhenMissing(a.part.last_replaced || null, b.part.last_replaced || null, byText);
    }
    return 0;
  };
  return [...rows].sort((a, b) => key(a, b) || name(a, b));
}

export interface PartsGroupRows {
  key: string;
  label: string;
  rows: PartRow[];
}

/**
 * Split the rows into groups, each with its rows sorted. By appliance the groups follow
 * the appliance title, and 2 appliances with the same title stay apart. By type the wear
 * group comes first, and an empty group is left out. By location the groups follow the
 * name of the place, and the parts with no place come last. `labels` holds the heading of
 * each type and of the parts with no place.
 */
export function groupParts(
  rows: PartRow[],
  group: PartsGroup,
  sort: PartsSort,
  labels: { wear: string; consumable: string; nowhere: string },
): PartsGroupRows[] {
  if (group === 'type') {
    return (['wear', 'consumable'] as const)
      .map((type) => ({
        key: type,
        label: labels[type],
        rows: sortParts(
          rows.filter((r) => r.part.type === type),
          sort,
        ),
      }))
      .filter((g) => g.rows.length > 0);
  }
  const byKey = new Map<string, PartsGroupRows>();
  for (const row of rows) {
    const { key, label } =
      group === 'location'
        ? (row.place ?? { key: '', label: labels.nowhere })
        : { key: row.asset.id, label: row.title };
    const found = byKey.get(key);
    if (found) found.rows.push(row);
    else byKey.set(key, { key, label, rows: [row] });
  }
  return [...byKey.values()]
    .map((g) => ({ ...g, rows: sortParts(g.rows, sort) }))
    .sort((a, b) => Number(!a.key) - Number(!b.key) || byText(a.label, b.label));
}

/** The Buy task of a part, unless it is already done. */
export function buyTaskForPart(tasks: Task[], assetId: string, partId: string): Task | undefined {
  return tasks.find(
    (task) =>
      isBuyTask(task) &&
      // Stryker disable next-line OptionalChaining: equivalent — `isBuyTask` above already
      // needs `source.buy` with both ids, so the chain can never meet a missing link.
      task.source?.buy?.asset_id === assetId &&
      // Stryker disable next-line OptionalChaining: equivalent, for the same reason.
      task.source?.buy?.part_id === partId &&
      !isCompletedOneOff(task),
  );
}

function partTask(tasks: Task[], assetId: string, partId: string): Task[] {
  return tasks.filter(
    (task) =>
      !task.source?.part?.manual &&
      task.source?.part?.asset_id === assetId &&
      // Stryker disable next-line OptionalChaining: equivalent — the line above is false
      // unless `source.part` exists, so the chain never meets a missing link here.
      task.source?.part?.part_id === partId,
  );
}

/** The task that replaces a wear part. A missing role reads as replace. */
export function replaceTaskForPart(tasks: Task[], assetId: string, partId: string): Task | undefined {
  return partTask(tasks, assetId, partId).find((task) => !isUseTask(task));
}

/** The task that counts the uses of a counted wear part. */
export function useTaskForPart(tasks: Task[], assetId: string, partId: string): Task | undefined {
  return partTask(tasks, assetId, partId).find((task) => isUseTask(task));
}
