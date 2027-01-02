import { ASSET, PART, TASK } from './fixture-ids';
import { callService, listTasks } from './tests/helpers';

/**
 * Clear and give back the replacement interval of the seeded anode rod, the way an
 * automation does. Shared by the spec and by the screenshot capture.
 */

/** The fields that `update_asset` takes on these parts. It refuses the `file_*` keys. */
const WRITABLE = [
  'id',
  'name',
  'part_number',
  'type',
  'vendor',
  'cost',
  'url',
  'notes',
  'replace_interval',
  'replace_unit',
  'last_replaced',
  'stock',
  'reorder_at',
  'stock_unit',
  'consume_quantity',
  'create_buy_task',
  'restock_quantity',
];

type Part = Record<string, unknown>;

/** The parts of the water heater, in the shape that `update_asset` takes. */
export async function readHeaterParts(): Promise<Part[]> {
  const { assets } = await callService('home_keeper', 'list_assets', {}, true);
  const asset = assets.find((a: { id: string }) => a.id === ASSET.waterHeater);
  return asset.parts.map((part: Part) =>
    Object.fromEntries(WRITABLE.filter((key) => part[key] != null).map((key) => [key, part[key]])),
  );
}

export async function writeHeaterParts(parts: Part[]): Promise<void> {
  await callService('home_keeper', 'update_asset', { asset_id: ASSET.waterHeater, parts });
}

/** *parts* with no interval on the anode rod. */
export function withoutInterval(parts: Part[]): Part[] {
  return parts.map((part) => {
    if (part.id !== PART.anode) return part;
    const { replace_interval: _every, replace_unit: _unit, ...rest } = part;
    return rest;
  });
}

export async function anodeTask(): Promise<Record<string, any> | undefined> {
  return (await listTasks()).find((task) => task.id === TASK.anode);
}
