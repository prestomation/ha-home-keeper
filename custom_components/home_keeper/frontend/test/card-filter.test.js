import { afterEach, describe, expect, it } from 'vitest';
import { setLanguage } from '../src/i18n.ts';
import { endOfZonedDay } from '../src/utils.ts';
import {
  showMoreStep,
  nextShowLimit,
  DAY_MS,
  SOON_DAYS,
  assetMatchesQuery,
  bucketByKey,
  filterTasks,
  groupTasks,
  matchesCardLabels,
  matchesQuery,
  normalizeCardConfig,
  normalizeSearch,
  profileMatches,
  sortTasks,
  startsCollapsed,
  statusBucket,
  taskMatchesQuery,
} from '../src/card-filter.ts';

afterEach(() => setLanguage('en'));

// A fixed "now" so relative date math is deterministic.
const NOW = new Date('2026-06-16T12:00:00Z').getTime();
const DAY = 86_400_000;

/** Build a task with sensible defaults. */
function task(over = {}) {
  return {
    id: over.id ?? Math.random().toString(36).slice(2),
    name: over.name ?? 'Task',
    recurrence_type: over.recurrence_type ?? 'floating',
    ...over,
  };
}

const overdue = task({ id: 'o', name: 'Overdue', next_due: new Date(NOW - 3 * DAY).toISOString() });
const today = task({ id: 't', name: 'Today', next_due: new Date(NOW + 2 * 3600_000).toISOString() });
const soon = task({ id: 's', name: 'Soon', next_due: new Date(NOW + 3 * DAY).toISOString() });
const later = task({ id: 'l', name: 'Later', next_due: new Date(NOW + 30 * DAY).toISOString() });
const monitored = task({ id: 'm', name: 'Battery', recurrence_type: 'triggered' });
const undated = task({ id: 'n', name: 'No schedule' });

/** The appliance whose part `p1` the buy reminders below ask for, with *stock* left. */
const stocked = (stock) => [{ id: 'a1', name: 'Fridge', parts: [{ id: 'p1', stock, reorder_at: 2 }] }];

describe('statusBucket', () => {
  it('classifies by due date relative to now', () => {
    expect(statusBucket(overdue, NOW)).toBe('overdue');
    expect(statusBucket(today, NOW)).toBe('today');
    expect(statusBucket(soon, NOW)).toBe('soon');
    expect(statusBucket(later, NOW)).toBe('later');
  });

  it('treats a dormant triggered task as monitored, an undated one as none', () => {
    expect(statusBucket(monitored, NOW)).toBe('monitored');
    expect(statusBucket(undated, NOW)).toBe('none');
  });

  it('treats a dormant sensor task as monitored', () => {
    const sensorDormant = task({ id: 'sd', name: 'Sensor', recurrence_type: 'sensor' });
    expect(statusBucket(sensorDormant, NOW)).toBe('monitored');
  });

  it('buckets a malformed next_due as none rather than falling through to later', () => {
    const bad = task({ id: 'b', name: 'Bad date', next_due: 'not-a-date' });
    expect(statusBucket(bad, NOW)).toBe('none');
  });
});

// A buy reminder is minted as a dateless one-off, which is due *now*, so it is
// overdue from birth. Without its own bucket it lands beside genuinely late
// maintenance for as long as the part stays low.
describe('statusBucket: auto-buy reminders', () => {
  const buy = (extra = {}) =>
    task({
      id: 'buy',
      name: 'Buy filter',
      recurrence_type: 'one-off',
      next_due: new Date(NOW - 3 * DAY).toISOString(),
      source: { buy: { asset_id: 'a1', part_id: 'p1' } },
      ...extra,
    });

  it('buckets an open buy reminder as shopping, not overdue', () => {
    expect(statusBucket(buy(), NOW, {}, stocked(1))).toBe('shopping');
    expect(statusBucket(buy(), NOW, { today: false, completed: true }, stocked(1))).toBe('shopping');
  });

  it('buckets a reminder for an empty part as overdue on both surfaces', () => {
    expect(statusBucket(buy(), NOW, {}, stocked(0))).toBe('overdue');
    expect(statusBucket(buy(), NOW, { today: false, completed: true }, stocked(0))).toBe('overdue');
  });

  it('keeps a snoozed or disabled reminder for an empty part out of overdue', () => {
    const later = buy({ next_due: new Date(NOW + DAY).toISOString() });
    expect(statusBucket(later, NOW, {}, stocked(0))).toBe('shopping');
    expect(statusBucket(buy({ enabled: false }), NOW, {}, stocked(0))).toBe('disabled');
  });

  it('leaves an ordinary overdue task alone', () => {
    expect(statusBucket(overdue, NOW)).toBe('overdue');
  });

  it('does not claim a task whose source is something else', () => {
    expect(statusBucket(buy({ source: { part: { asset_id: 'a1' } } }), NOW)).toBe('overdue');
    expect(statusBucket(buy({ source: {} }), NOW)).toBe('overdue');
  });

  it('lets a bought reminder reach the completed section on the panel', () => {
    // Ordering matters: the completed check runs first, so a one-off that has been
    // bought reads as done rather than sitting in Shopping forever.
    const bought = buy({ next_due: null, last_completed: new Date(NOW - DAY).toISOString() });
    const panel = { today: false, completed: true };
    expect(statusBucket(bought, NOW, panel, stocked(0))).toBe('completed');
    // …and on the card, which has no completed section, it is simply undated.
    expect(statusBucket(bought, NOW)).toBe('none');
  });

  it('sends a dateless buy reminder to none rather than shopping', () => {
    expect(statusBucket(buy({ next_due: null }), NOW)).toBe('none');
  });
});

// The card and the panel share this bucketing but differ on two sections; the
// defaults are the card's, and { today: false, completed: true } is the panel's.
describe('statusBucket per-surface options', () => {
  // A do-once task that has been done: no next_due left, a completion behind it.
  const doneOneOff = task({
    id: 'do',
    name: 'Done once',
    recurrence_type: 'one-off',
    last_completed: new Date(NOW - DAY).toISOString(),
  });
  const openOneOff = task({ id: 'oo', name: 'Never done', recurrence_type: 'one-off' });

  it('defaults reproduce the card: a today section, and no completed section', () => {
    expect(statusBucket(today, NOW)).toBe('today');
    expect(statusBucket(today, NOW, {})).toBe('today');
    expect(statusBucket(doneOneOff, NOW)).toBe('none');
    expect(statusBucket(doneOneOff, NOW, {})).toBe('none');
  });

  it('today:false folds a task due later today into soon (the panel)', () => {
    expect(statusBucket(today, NOW, { today: false })).toBe('soon');
    expect(statusBucket(today, NOW, { today: false, completed: true })).toBe('soon');
    // The sections either side of it are untouched by the option.
    expect(statusBucket(overdue, NOW, { today: false })).toBe('overdue');
    expect(statusBucket(later, NOW, { today: false })).toBe('later');
    expect(statusBucket(undated, NOW, { today: false })).toBe('none');
  });

  it('completed:true gives a finished one-off its own bucket, and only it', () => {
    expect(statusBucket(doneOneOff, NOW, { completed: true })).toBe('completed');
    // Never completed: nothing has been done, so the generic no-schedule bucket.
    expect(statusBucket(openOneOff, NOW, { completed: true })).toBe('none');
    // Still armed: it buckets on its due date like any other dated task.
    const armed = task({
      id: 'ao',
      recurrence_type: 'one-off',
      next_due: new Date(NOW - DAY).toISOString(),
      last_completed: new Date(NOW - 30 * DAY).toISOString(),
    });
    expect(statusBucket(armed, NOW, { completed: true })).toBe('overdue');
    // A recurring task with completions behind it is not "completed" — it recurs.
    const recurring = task({
      id: 'rc',
      recurrence_type: 'floating',
      last_completed: new Date(NOW - DAY).toISOString(),
    });
    expect(statusBucket(recurring, NOW, { completed: true })).toBe('none');
    // A dormant triggered task stays monitored, whichever sections are on.
    expect(statusBucket(monitored, NOW, { completed: true })).toBe('monitored');
  });

  it('brackets the day and the soon window at their exact edges', () => {
    const endOfDay = new Date(NOW);
    endOfDay.setHours(23, 59, 59, 999);
    const atMidnight = task({ id: 'eod', next_due: endOfDay.toISOString() });
    const justAfter = task({
      id: 'eod2',
      next_due: new Date(endOfDay.getTime() + 1).toISOString(),
    });
    expect(statusBucket(atMidnight, NOW)).toBe('today');
    expect(statusBucket(justAfter, NOW)).toBe('soon');
    // Due at exactly "now" is already overdue, not today.
    expect(statusBucket(task({ id: 'nw', next_due: new Date(NOW).toISOString() }), NOW)).toBe(
      'overdue',
    );
    // SOON_DAYS away to the millisecond is still soon; a millisecond past it is later.
    const soonEdge = task({ id: 'se', next_due: new Date(NOW + SOON_DAYS * DAY).toISOString() });
    const pastEdge = task({
      id: 'pe',
      next_due: new Date(NOW + SOON_DAYS * DAY + 1).toISOString(),
    });
    expect(statusBucket(soonEdge, NOW)).toBe('soon');
    expect(statusBucket(pastEdge, NOW)).toBe('later');
  });

  it('counts a day in milliseconds', () => {
    expect(DAY_MS).toBe(86_400_000);
    expect(SOON_DAYS).toBe(7);
  });
});

describe('filterTasks', () => {
  const all = [overdue, today, soon, later, monitored, undated];

  it('returns everything for the default/all filter', () => {
    expect(filterTasks(all, { type: '' }, {}, NOW)).toHaveLength(all.length);
  });

  it('overdue keeps only past-due tasks', () => {
    expect(filterTasks(all, { type: '', filter: 'overdue' }, {}, NOW).map((t) => t.id)).toEqual(['o']);
  });

  // F05-1: the card default puts a task due later today in a Today bucket, so a Due
  // soon card dropped it on its due day. The panel's Due soon pill keeps it.
  it('F05-1: soon keeps a task due later today, the same as the panel pill', () => {
    expect(statusBucket(today, NOW)).toBe('today');
    expect(filterTasks(all, { type: '', filter: 'soon' }, {}, NOW).map((t) => t.id)).toEqual([
      't',
      's',
    ]);
  });

  it('overdue means late work, so a buy reminder is one only for an empty part', () => {
    // A buy reminder is past due by the clock — dateless one-off, therefore due now —
    // but `filter: shopping` is how a card asks for those. A card set to `overdue`
    // with `group_by: status` otherwise drew a Shopping section under an Overdue
    // filter, and disagreed with the panel's own Overdue pill about the same idea.
    const buyReminder = task({
      id: 'buy',
      name: 'Buy filter',
      recurrence_type: 'one-off',
      next_due: new Date(NOW - 3 * DAY).toISOString(),
      source: { buy: { asset_id: 'a1', part_id: 'p1' } },
    });
    const withBuy = [...all, buyReminder];
    const ids = (filter, stock) =>
      filterTasks(withBuy, { type: '', filter }, {}, NOW, undefined, stocked(stock)).map((t) => t.id);
    expect(ids('overdue', 1)).toEqual(['o']);
    // An empty part makes it late work (#553).
    expect(ids('overdue', 0)).toEqual(['o', 'buy']);
    // It is still reachable, by the filter that names it.
    expect(ids('shopping', 1)).toEqual(['buy']);
    // A card that serves as a shopping list keeps the part that is needed most.
    expect(ids('shopping', 0)).toEqual(['buy']);
    // And `all` still means all.
    expect(filterTasks(withBuy, { type: '' }, {}, NOW)).toHaveLength(withBuy.length);
  });

  it('counts a task due at this exact moment as overdue', () => {
    // The boundary is inclusive, matching `isOverdue`. A task whose due date is the
    // current instant is due *now*, so it belongs in Overdue rather than falling
    // through to Later for the one tick it sits on the line.
    const exactly = task({ id: 'x', next_due: new Date(NOW).toISOString() });
    expect(filterTasks([exactly], { type: '', filter: 'overdue' }, {}, NOW).map((t) => t.id)).toEqual(
      ['x'],
    );
  });

  it('today includes overdue plus anything due before midnight', () => {
    const ids = filterTasks(all, { type: '', filter: 'today' }, {}, NOW).map((t) => t.id);
    expect(ids).toEqual(['o', 't']);
  });

  it('no_due keeps undated and dormant triggered tasks', () => {
    const ids = filterTasks(all, { type: '', filter: 'no_due' }, {}, NOW)
      .map((t) => t.id)
      .sort();
    expect(ids).toEqual(['m', 'n']);
  });

  it('hides disabled tasks unless show_disabled is set', () => {
    const disabled = task({ id: 'd', enabled: false, next_due: new Date(NOW + DAY).toISOString() });
    const list = [...all, disabled];
    expect(filterTasks(list, { type: '' }, {}, NOW).find((t) => t.id === 'd')).toBeUndefined();
    expect(filterTasks(list, { type: '', show_disabled: true }, {}, NOW).find((t) => t.id === 'd')).toBeTruthy();
  });

  // F05-7: with show_disabled, a switched-off task with an old due date passed the
  // Overdue and Today filters. The panel's Overdue pill leaves it out.
  it('F05-7: overdue and today leave out a disabled task, also with show_disabled', () => {
    const off = task({ id: 'off', enabled: false, next_due: new Date(NOW - 5 * DAY).toISOString() });
    const on = task({ id: 'on', enabled: true, next_due: new Date(NOW - DAY).toISOString() });
    const list = [off, on, today];
    const ids = (filter) =>
      filterTasks(list, { type: '', filter, show_disabled: true }, {}, NOW).map((t) => t.id);
    expect(ids('overdue')).toEqual(['on']);
    expect(ids('today')).toEqual(['on', 't']);
    expect(ids('all')).toEqual(['off', 'on', 't']);
  });

  it('F05-7: today keeps a task due at the last instant of the day', () => {
    const last = task({ id: 'last', next_due: new Date(endOfZonedDay(NOW)).toISOString() });
    const ids = filterTasks([last], { type: '', filter: 'today' }, {}, NOW).map((t) => t.id);
    expect(ids).toEqual(['last']);
  });

  it('hides managed tasks when hide_managed is set', () => {
    const managed = task({ id: 'g', managed_by: { integration: 'x', display_name: 'X' }, next_due: new Date(NOW + DAY).toISOString() });
    const list = [...all, managed];
    expect(filterTasks(list, { type: '', hide_managed: true }, {}, NOW).find((t) => t.id === 'g')).toBeUndefined();
  });

  it('horizon_days keeps overdue + within-window dated tasks, drops undated', () => {
    const ids = filterTasks(all, { type: '', horizon_days: 7 }, {}, NOW)
      .map((t) => t.id)
      .sort();
    // overdue, today, soon are within 7 days; later/monitored/undated dropped.
    expect(ids).toEqual(['o', 's', 't']);
  });

  it('ignores horizon_days for the no_due filter (keeps undated tasks)', () => {
    const ids = filterTasks(all, { type: '', filter: 'no_due', horizon_days: 7 }, {}, NOW)
      .map((t) => t.id)
      .sort();
    expect(ids).toEqual(['m', 'n']);
  });

  it('shopping keeps only tasks with source.buy', () => {
    const buyTask = task({ id: 'b', name: 'Buy filter', recurrence_type: 'one-off', source: { buy: { asset_id: 'a1', part_id: 'p1' } } });
    const list = [...all, buyTask];
    const ids = filterTasks(list, { type: '', filter: 'shopping' }, {}, NOW).map((t) => t.id);
    expect(ids).toEqual(['b']);
  });

  it('ignores horizon_days for the shopping filter', () => {
    const datedBuy = task({ id: 'db', name: 'Buy dated', next_due: new Date(NOW + DAY).toISOString(), source: { buy: { asset_id: 'a1', part_id: 'p1' } } });
    const undatedBuy = task({ id: 'ub', name: 'Buy undated', source: { buy: { asset_id: 'a1', part_id: 'p1' } } });
    const ids = filterTasks([...all, datedBuy, undatedBuy], { type: '', filter: 'shopping', horizon_days: 1 }, {}, NOW)
      .map((t) => t.id)
      .sort();
    expect(ids).toEqual(['db', 'ub']);
  });

  it('filters by area, resolving a task to its device area', () => {
    const devices = { dev1: { id: 'dev1', area_id: 'kitchen' } };
    const inKitchenDirect = task({ id: 'k1', area_id: 'kitchen', next_due: new Date(NOW + DAY).toISOString() });
    const inKitchenViaDevice = task({ id: 'k2', device_id: 'dev1', next_due: new Date(NOW + DAY).toISOString() });
    const elsewhere = task({ id: 'k3', area_id: 'garage', next_due: new Date(NOW + DAY).toISOString() });
    const ids = filterTasks(
      [inKitchenDirect, inKitchenViaDevice, elsewhere],
      { type: '', areas: ['kitchen'] },
      devices,
      NOW,
    )
      .map((t) => t.id)
      .sort();
    expect(ids).toEqual(['k1', 'k2']);
  });

  it('filters by recurrence type', () => {
    const ids = filterTasks(all, { type: '', recurrence_types: ['triggered'] }, {}, NOW).map((t) => t.id);
    expect(ids).toEqual(['m']);
  });

  describe('label filter', () => {
    const due = (over) => task({ next_due: new Date(NOW + DAY).toISOString(), ...over });
    const tagged = due({ id: 'tg', labels: ['dog'] });
    const viaDevice = due({ id: 'vd', device_id: 'dev1' });
    const viaArea = due({ id: 'va', area_id: 'yard' });
    const untagged = due({ id: 'ut' });
    const devices = { dev1: { id: 'dev1', labels: ['dog'] } };
    const areas = { yard: { area_id: 'yard', name: 'Yard', labels: ['dog'] } };
    const list = [tagged, viaDevice, viaArea, untagged];

    it("matches a task's own label, plus labels via its device and effective area", () => {
      const ids = filterTasks(list, { type: '', labels: ['dog'] }, devices, NOW, areas)
        .map((t) => t.id)
        .sort();
      expect(ids).toEqual(['tg', 'va', 'vd']);
    });

    it('defaults to ANY: a task with one of several configured labels survives', () => {
      const ids = filterTasks(
        [due({ id: 'a', labels: ['dog'] }), due({ id: 'b', labels: ['car'] }), untagged],
        { type: '', labels: ['dog', 'car'] },
        {},
        NOW,
        {},
      )
        .map((t) => t.id)
        .sort();
      expect(ids).toEqual(['a', 'b']);
    });

    it('label_match=all requires every configured label', () => {
      const both = due({ id: 'both', labels: ['dog', 'vet'] });
      const one = due({ id: 'one', labels: ['dog'] });
      const ids = filterTasks(
        [both, one],
        { type: '', labels: ['dog', 'vet'], label_match: 'all' },
        {},
        NOW,
        {},
      ).map((t) => t.id);
      expect(ids).toEqual(['both']);
    });
  });
});

// F05-8: a YAML scalar for a list option became a set of its letters, so the card
// showed no tasks and no config error.
describe('normalizeCardConfig (F05-8)', () => {
  it('F05-8: makes a string list option a list of one', () => {
    const cfg = normalizeCardConfig({
      type: 'x',
      areas: 'kitchen',
      devices: 'dev1',
      labels: 'dog',
      recurrence_types: 'fixed',
    });
    expect(cfg).toEqual({
      type: 'x',
      areas: ['kitchen'],
      devices: ['dev1'],
      labels: ['dog'],
      recurrence_types: ['fixed'],
    });
    const kitchen = task({ id: 'k', area_id: 'kitchen' });
    expect(filterTasks([kitchen], { type: '', areas: cfg.areas }, {}, NOW)).toEqual([kitchen]);
  });

  it('F05-8: keeps lists, absent and null values as they are, and does not change the input', () => {
    const input = { type: 'x', areas: ['a', 'b'], labels: null, filter: 'today', sort: 'name', group_by: 'area' };
    const cfg = normalizeCardConfig(input);
    expect(cfg).toEqual(input);
    expect(cfg).not.toBe(input);
    expect(normalizeCardConfig({ type: 'x', filter: null })).toEqual({ type: 'x', filter: null });
  });

  it.each([['areas'], ['devices'], ['labels'], ['recurrence_types']])(
    'F05-8: refuses a %s value that is not a list or a string',
    (key) => {
      expect(() => normalizeCardConfig({ type: 'x', [key]: 5 })).toThrow(
        `Home Keeper card: ${key} must be a list`,
      );
      expect(() => normalizeCardConfig({ type: 'x', [key]: { a: 1 } })).toThrow(key);
    },
  );

  it.each([
    ['filter', ['all', 'overdue', 'soon', 'today', 'no_due', 'shopping', 'counted']],
    ['sort', ['due', 'name', 'recent', 'area']],
    ['group_by', ['none', 'status', 'area', 'device']],
  ])('F05-8: accepts each known %s value and refuses an unknown one', (key, values) => {
    for (const v of values) expect(normalizeCardConfig({ type: 'x', [key]: v })[key]).toBe(v);
    expect(() => normalizeCardConfig({ type: 'x', [key]: 'bogus' })).toThrow(
      `Home Keeper card: ${key} must be one of ${values.join(', ')}, not bogus`,
    );
  });
});

// Issue #435: options that start the card groups closed.
describe('collapse options (issue #435)', () => {
  it('makes a string collapsed_groups value a list of one', () => {
    expect(normalizeCardConfig({ type: 'x', collapsed_groups: 'overdue' }).collapsed_groups).toEqual([
      'overdue',
    ]);
    expect(() => normalizeCardConfig({ type: 'x', collapsed_groups: 5 })).toThrow(
      'Home Keeper card: collapsed_groups must be a list',
    );
  });

  it('accepts true, false and absent for collapsed, and refuses other values', () => {
    expect(normalizeCardConfig({ type: 'x', collapsed: true }).collapsed).toBe(true);
    expect(normalizeCardConfig({ type: 'x', collapsed: false }).collapsed).toBe(false);
    expect(() => normalizeCardConfig({ type: 'x', collapsed: 'yes' })).toThrow(
      'Home Keeper card: collapsed must be true or false',
    );
  });

  it('accepts 0 or more for collapse_above, and refuses other values', () => {
    expect(normalizeCardConfig({ type: 'x', collapse_above: 0 }).collapse_above).toBe(0);
    expect(normalizeCardConfig({ type: 'x', collapse_above: 3 }).collapse_above).toBe(3);
    for (const bad of [-1, '3', NaN, Infinity]) {
      expect(() => normalizeCardConfig({ type: 'x', collapse_above: bad })).toThrow(
        'Home Keeper card: collapse_above must be a number of 0 or more',
      );
    }
  });

  it('accepts 0 or more for max_items, and refuses other values', () => {
    expect(normalizeCardConfig({ type: 'x', max_items: 0 }).max_items).toBe(0);
    expect(normalizeCardConfig({ type: 'x', max_items: 520 }).max_items).toBe(520);
    expect(normalizeCardConfig({ type: 'x', max_items: null }).max_items).toBeNull();
    expect(normalizeCardConfig({ type: 'x' }).max_items).toBeUndefined();
    for (const bad of [-1, '3', NaN, Infinity, -Infinity, true, [], {}]) {
      expect(() => normalizeCardConfig({ type: 'x', max_items: bad })).toThrow(
        'Home Keeper card: max_items must be a number of 0 or more',
      );
    }
  });

  it('does not check keys that the card no longer has', () => {
    expect(() => normalizeCardConfig({ type: 'x', max_height: 'tall', min_height: -1 })).not.toThrow();
  });

  it('uses a step of max_items, and never less than 10', () => {
    expect(showMoreStep(0)).toBe(10);
    expect(showMoreStep(3)).toBe(10);
    expect(showMoreStep(10)).toBe(10);
    expect(showMoreStep(25)).toBe(25);
  });

  it('raises the shown limit by 1 step and stops at the total', () => {
    expect(nextShowLimit(10, 10, 25)).toBe(20);
    expect(nextShowLimit(20, 10, 25)).toBe(25);
    expect(nextShowLimit(25, 10, 25)).toBe(25);
    expect(nextShowLimit(3, 3, 100)).toBe(13);
    expect(nextShowLimit(30, 30, 100)).toBe(60);
  });

  const group = (key, n) => ({ key, label: key, items: new Array(n).fill(overdue) });

  it('starts every group open by default', () => {
    expect(startsCollapsed(group('status:overdue', 5), { type: 'x' })).toBe(false);
  });

  it('closes every group when collapsed is true', () => {
    expect(startsCollapsed(group('status:today', 1), { type: 'x', collapsed: true })).toBe(true);
    expect(startsCollapsed(group('status:today', 1), { type: 'x', collapsed: false })).toBe(false);
  });

  it('closes a group named in collapsed_groups, by name or by full key', () => {
    const cfg = { type: 'x', collapsed_groups: ['overdue', 'area:kitchen'] };
    expect(startsCollapsed(group('status:overdue', 1), cfg)).toBe(true);
    expect(startsCollapsed(group('area:kitchen', 1), cfg)).toBe(true);
    expect(startsCollapsed(group('status:today', 1), cfg)).toBe(false);
    expect(startsCollapsed(group('device:overdue', 1), { type: 'x', collapsed_groups: ['status:overdue'] })).toBe(false);
  });

  it('matches an id that has a colon, and an id that YAML gives as a number', () => {
    expect(startsCollapsed(group('area:living:room', 1), { type: 'x', collapsed_groups: ['living:room'] })).toBe(true);
    expect(startsCollapsed(group('device:123', 1), { type: 'x', collapsed_groups: [123] })).toBe(true);
    expect(startsCollapsed(group('device:124', 1), { type: 'x', collapsed_groups: [123] })).toBe(false);
  });

  it('matches the fallback group by none', () => {
    expect(startsCollapsed(group('area:none', 1), { type: 'x', collapsed_groups: ['none'] })).toBe(true);
  });

  it('closes a group only when it holds more tasks than collapse_above', () => {
    const cfg = { type: 'x', collapse_above: 3 };
    expect(startsCollapsed(group('status:overdue', 3), cfg)).toBe(false);
    expect(startsCollapsed(group('status:overdue', 4), cfg)).toBe(true);
    expect(startsCollapsed(group('status:overdue', 99), { type: 'x', collapse_above: 0 })).toBe(false);
  });

  it('never closes the unlabelled group of an ungrouped card', () => {
    expect(startsCollapsed(group('', 5), { type: 'x', collapsed: true })).toBe(false);
  });
});

describe('sortTasks', () => {
  it('sorts by due date ascending by default, undated last', () => {
    const ids = sortTasks([later, undated, overdue, soon], 'due').map((t) => t.id);
    expect(ids).toEqual(['o', 's', 'l', 'n']);
  });

  it('sorts by name', () => {
    const ids = sortTasks([soon, overdue, later], 'name').map((t) => t.name);
    expect(ids).toEqual(['Later', 'Overdue', 'Soon']);
  });

  it('sorts by most recently completed first', () => {
    const a = task({ id: 'a', last_completed: new Date(NOW - 10 * DAY).toISOString() });
    const b = task({ id: 'b', last_completed: new Date(NOW - 1 * DAY).toISOString() });
    const c = task({ id: 'c' }); // never completed -> last
    expect(sortTasks([a, b, c], 'recent').map((t) => t.id)).toEqual(['b', 'a', 'c']);
  });
});

describe('groupTasks', () => {
  it('returns a single unlabelled group when grouping is none', () => {
    const groups = groupTasks([overdue, soon], 'none', {}, {}, NOW);
    expect(groups).toHaveLength(1);
    expect(groups[0].label).toBe('');
    expect(groups[0].items).toHaveLength(2);
  });

  it('buckets by status in a stable order, dropping empty buckets', () => {
    setLanguage('en');
    const groups = groupTasks([later, overdue, today, soon, monitored], 'status', {}, {}, NOW);
    expect(groups.map((g) => g.key)).toEqual([
      'status:overdue',
      'status:today',
      'status:soon',
      'status:later',
      'status:monitored',
    ]);
  });

  it('gives buy reminders a Shopping section, right under Overdue', () => {
    setLanguage('en');
    const buy = task({
      id: 'buy',
      name: 'Buy filter',
      recurrence_type: 'one-off',
      next_due: new Date(NOW - 3 * DAY).toISOString(),
      source: { buy: { asset_id: 'a1', part_id: 'p1' } },
    });
    const groups = groupTasks([later, overdue, buy, soon], 'status', {}, {}, NOW, stocked(1));
    expect(groups.map((g) => g.key)).toEqual([
      'status:overdue',
      'status:shopping',
      'status:soon',
      'status:later',
    ]);
    expect(groups.find((g) => g.key === 'status:shopping').label).toBe('Shopping');
    // The point of the change: it is no longer sitting in Overdue.
    expect(groups.find((g) => g.key === 'status:overdue').items.map((t) => t.id)).toEqual([
      overdue.id,
    ]);
    expect(groups.find((g) => g.key === 'status:shopping').items.map((t) => t.id)).toEqual([
      'buy',
    ]);

    const empty = groupTasks([later, overdue, buy, soon], 'status', {}, {}, NOW, stocked(0));
    expect(empty.map((g) => g.key)).toEqual(['status:overdue', 'status:soon', 'status:later']);
    expect(empty[0].items.map((t) => t.id)).toEqual([overdue.id, 'buy']);
  });

  it('groups by device, and sinks a device the registry lost into "No device" (#262)', () => {
    setLanguage('en');
    const devices = { d1: { id: 'd1', name: 'Water heater' } };
    const known = { ...overdue, id: 'k', device_id: 'd1' };
    // The card renders a task whose device has left the registry — a removed
    // integration, a deleted device. It used to head a section with the raw id.
    const lost = { ...soon, id: 'l', device_id: 'ffffffffffffffffffffffffffffffff' };
    const none = { ...later, id: 'n', device_id: null };
    // Present in the registry but with no name at all — an empty label would head a
    // section with nothing in it, so this belongs in the fallback too.
    const nameless = { ...later, id: 'm', device_id: 'd2' };
    devices.d2 = { id: 'd2' };

    const groups = groupTasks([known, lost, none, nameless], 'device', {}, devices, NOW);
    const byKey = Object.fromEntries(groups.map((g) => [g.key, g]));

    expect(byKey['device:d1'].label).toBe('Water heater');
    expect(byKey['device:d1'].items.map((t) => t.id)).toEqual(['k']);
    // The unknown device, the nameless one and the no-device task share the fallback,
    // and no section is headed by an id or by nothing.
    expect(byKey['device:none'].items.map((t) => t.id).sort()).toEqual(['l', 'm', 'n']);
    for (const g of groups) expect(g.label).not.toBe('');
    expect(groups.map((g) => g.label)).not.toContain('ffffffffffffffffffffffffffffffff');
    for (const g of groups) expect(g.label).not.toMatch(/[0-9a-f]{32}/);
  });

  it('groups by area with a fallback bucket sunk to the bottom', () => {
    const areas = { kitchen: { area_id: 'kitchen', name: 'Kitchen' } };
    const k = task({ id: 'k', area_id: 'kitchen', next_due: new Date(NOW + DAY).toISOString() });
    const groups = groupTasks([k, undated], 'area', areas, {}, NOW);
    expect(groups[0].label).toBe('Kitchen');
    expect(groups[groups.length - 1].key).toBe('area:none');
  });
});

// The generic bucketing primitive under groupTasks — and under the panel's own
// grouping, which buckets appliances (not tasks) with it.
describe('bucketByKey', () => {
  const rows = [
    { id: 'a', room: 'kitchen' },
    { id: 'b', room: 'attic' },
    { id: 'c' }, // no key at all
    { id: 'd', room: '' }, // an empty key is the same "no key" case
    { id: 'e', room: 'kitchen' },
  ];

  it('namespaces keys, labels each section and keeps arrival order within a bucket', () => {
    const groups = bucketByKey(rows, (r) => r.room, (k) => `Room ${k}`, 'No room', 'room');
    expect(groups.map((g) => g.key)).toEqual(['room:attic', 'room:kitchen', 'room:none']);
    expect(groups.map((g) => g.label)).toEqual(['Room attic', 'Room kitchen', 'No room']);
    // Both the undefined key and the empty one land in the fallback bucket.
    expect(groups.map((g) => g.items.map((r) => r.id))).toEqual([['b'], ['a', 'e'], ['c', 'd']]);
  });

  it('sorts sections alphabetically with the fallback last, whatever order they arrive in', () => {
    const groups = bucketByKey(
      [{ k: 'zebra' }, { k: undefined }, { k: 'apple' }],
      (r) => r.k,
      (k) => k,
      'None',
      'x',
    );
    expect(groups.map((g) => g.key)).toEqual(['x:apple', 'x:zebra', 'x:none']);
    expect(groups.map((g) => g.label)).toEqual(['apple', 'zebra', 'None']);
  });

  it('returns no sections for no items', () => {
    expect(bucketByKey([], () => undefined, (k) => k, 'None', 'x')).toEqual([]);
  });
});

describe('groupTasks (area fallback)', () => {
  it('groups by area with a fallback bucket sunk to the bottom', () => {
    const areas = { kitchen: { area_id: 'kitchen', name: 'Kitchen' } };
    const k = task({ id: 'k', area_id: 'kitchen', next_due: new Date(NOW + DAY).toISOString() });
    const groups = groupTasks([k, undated], 'area', areas, {}, NOW);
    expect(groups[0].label).toBe('Kitchen');
    expect(groups[groups.length - 1].key).toBe('area:none');
  });
});

describe('profileMatches (saved-filter predicate)', () => {
  const F = (over = {}) => ({ status: 'overdue', labels: [], areas: [], devices: [], ...over });

  it('honors status: overdue / due_soon / all', () => {
    expect(profileMatches(overdue, F({ status: 'overdue' }), {}, {}, NOW)).toBe(true);
    expect(profileMatches(soon, F({ status: 'overdue' }), {}, {}, NOW)).toBe(false);
    expect(profileMatches(soon, F({ status: 'due_soon' }), {}, {}, NOW)).toBe(true);
    expect(profileMatches(overdue, F({ status: 'due_soon' }), {}, {}, NOW)).toBe(true);
    expect(profileMatches(later, F({ status: 'due_soon' }), {}, {}, NOW)).toBe(false);
    expect(profileMatches(later, F({ status: 'all' }), {}, {}, NOW)).toBe(true);
  });

  it('excludes disabled and dormant tasks, but not an armed problem sensor (#248)', () => {
    expect(profileMatches(task({ next_due: new Date(NOW - DAY).toISOString(), enabled: false }), F({ status: 'all' }), {}, {}, NOW)).toBe(false);
    expect(profileMatches(task({ next_due: null }), F({ status: 'all' }), {}, {}, NOW)).toBe(false);
    expect(profileMatches(task({ next_due: new Date(NOW - DAY).toISOString(), source: { problem_sensor: { entity_id: 'x' } } }), F({ status: 'all' }), {}, {}, NOW)).toBe(true);
    // Dormant (sensor back to OK) is undated, so the rule above still drops it.
    expect(profileMatches(task({ next_due: null, source: { problem_sensor: { entity_id: 'x' } } }), F({ status: 'all' }), {}, {}, NOW)).toBe(false);
  });

  it('matches own labels and inherited (device/area) labels', () => {
    const own = task({ next_due: new Date(NOW - DAY).toISOString(), labels: ['dog'] });
    expect(profileMatches(own, F({ status: 'all', labels: ['dog'] }), {}, {}, NOW)).toBe(true);
    expect(profileMatches(own, F({ status: 'all', labels: ['cat'] }), {}, {}, NOW)).toBe(false);
    // Inherited from the task's device label.
    const viaDevice = task({ next_due: new Date(NOW - DAY).toISOString(), device_id: 'd1' });
    const devices = { d1: { area_id: 'kitchen', labels: ['dog'] } };
    expect(profileMatches(viaDevice, F({ status: 'all', labels: ['dog'] }), devices, {}, NOW)).toBe(true);
    expect(profileMatches(viaDevice, F({ status: 'all', areas: ['kitchen'] }), devices, {}, NOW)).toBe(true);
  });
});

// ── the panel's text filter (#297) ──────────────────────────────────────────
// These pin the folding rules one at a time, because each step of
// `normalizeSearch` is a separate mutant: drop the trim, drop either
// `toLowerCase`, widen `\s+` to `\s`, or skip the diacritic strip, and the filter
// still works for the easy queries. Each case below fails for exactly one of them.
describe('normalizeSearch', () => {
  it('folds case, diacritics and runs of whitespace, and trims the ends', () => {
    expect(normalizeSearch('  Čistič   Vzduchu  ')).toBe('cistic vzduchu');
    expect(normalizeSearch('Über\tdas\nJahr')).toBe('uber das jahr');
  });

  it('answers an empty string for nothing at all', () => {
    expect(normalizeSearch('')).toBe('');
    expect(normalizeSearch('   ')).toBe('');
    expect(normalizeSearch(null)).toBe('');
    expect(normalizeSearch(undefined)).toBe('');
  });

  it('leaves a script with no separable marks alone', () => {
    expect(normalizeSearch('Кухня')).toBe('кухня');
    expect(normalizeSearch('冰箱')).toBe('冰箱');
  });
});

describe('matchesQuery', () => {
  const fields = ['Replace filter', 'Water heater', 'Kitchen'];

  it('matches everything when the query holds no words', () => {
    expect(matchesQuery(fields, '')).toBe(true);
    expect(matchesQuery(fields, '   ')).toBe(true);
    // ...and an empty field list is still matched by an empty query, but by nothing else.
    expect(matchesQuery([], '')).toBe(true);
    expect(matchesQuery([], 'filter')).toBe(false);
  });

  it('is case-insensitive on both sides', () => {
    expect(matchesQuery(fields, 'FILTER')).toBe(true);
    expect(matchesQuery(['Replace FILTER'], 'filter')).toBe(true);
  });

  it('matches inside a word, not only at its start', () => {
    expect(matchesQuery(fields, 'ilte')).toBe(true);
    expect(matchesQuery(fields, 'eater')).toBe(true);
  });

  it('needs every word, and takes them in any order and from any field', () => {
    expect(matchesQuery(fields, 'water filter')).toBe(true);
    expect(matchesQuery(fields, 'filter water')).toBe(true);
    expect(matchesQuery(fields, 'water   filter')).toBe(true);
    expect(matchesQuery(fields, '  filter  ')).toBe(true);
    // One word missing is no match, even though the other one is there.
    expect(matchesQuery(fields, 'water furnace')).toBe(false);
    expect(matchesQuery(fields, 'zzz')).toBe(false);
  });

  it('never lets a word match across two fields', () => {
    // "Replace filter" then "Water heater": without the joining space, "filterwater"
    // would be a hit.
    expect(matchesQuery(fields, 'filterwater')).toBe(false);
  });

  it('folds diacritics on both sides', () => {
    expect(matchesQuery(['Čistič vzduchu'], 'cistic')).toBe(true);
    expect(matchesQuery(['Cistic vzduchu'], 'čistič')).toBe(true);
    // The fold is not a free pass: an unrelated query still misses.
    expect(matchesQuery(['Čistič vzduchu'], 'zzz')).toBe(false);
  });

  it('skips fields that hold nothing', () => {
    expect(matchesQuery([null, undefined, '', 'Fridge'], 'fridge')).toBe(true);
    expect(matchesQuery([null, undefined, ''], 'fridge')).toBe(false);
  });
});

describe('taskMatchesQuery', () => {
  const devices = { d1: { name: 'Fridge', name_by_user: null, area_id: 'kitchen' } };
  const areas = { kitchen: { area_id: 'kitchen', name: 'Kitchen' } };
  const t = task({ name: 'Replace water filter', device_id: 'd1' });

  it('matches the task name', () => {
    expect(taskMatchesQuery(t, 'water', devices, areas)).toBe(true);
    expect(taskMatchesQuery(t, 'furnace', devices, areas)).toBe(false);
  });

  it('matches the notes written on the task', () => {
    const noted = task({ name: 'Service', notes: 'Model GX-40, cartridge is under the sink' });
    expect(taskMatchesQuery(noted, 'gx-40')).toBe(true);
    expect(taskMatchesQuery(noted, 'cartridge')).toBe(true);
  });

  it('matches the name of the device the task is on', () => {
    expect(taskMatchesQuery(t, 'fridge', devices, areas)).toBe(true);
    // The name the user gave the device wins, the way the row shows it.
    const renamed = { d1: { name: 'Fridge', name_by_user: 'Garage freezer' } };
    expect(taskMatchesQuery(t, 'garage', renamed, areas)).toBe(true);
  });

  it('matches the effective area, which a task with none of its own takes from its device', () => {
    expect(taskMatchesQuery(t, 'kitchen', devices, areas)).toBe(true);
    // Its own area wins over the device's.
    const placed = task({ name: 'Replace filter', device_id: 'd1', area_id: 'garage' });
    const both = { ...areas, garage: { area_id: 'garage', name: 'Garage' } };
    expect(taskMatchesQuery(placed, 'garage', devices, both)).toBe(true);
  });

  it('matches the integration that supplied the task', () => {
    // The reason #297 was opened: a household running several companions cannot tell
    // one generated task from another by name alone.
    const managed = task({ name: 'Change battery', managed_by: { display_name: 'Zigbee2MQTT' } });
    expect(taskMatchesQuery(managed, 'zigbee')).toBe(true);
    expect(taskMatchesQuery(managed, 'zwave')).toBe(false);
  });

  it('matches a chip the integration put on the row', () => {
    const chipped = task({ name: 'Refill', task_chips: [{ label: 'Salt' }, { label: 'Rinse aid' }] });
    expect(taskMatchesQuery(chipped, 'rinse')).toBe(true);
  });

  it('survives a device or an area that is not in the registry', () => {
    const orphan = task({ name: 'Replace filter', device_id: 'gone' });
    expect(taskMatchesQuery(orphan, 'filter', {}, {})).toBe(true);
    expect(taskMatchesQuery(orphan, 'fridge', {}, {})).toBe(false);
    // No registries at all is the panel's own first-paint state.
    expect(taskMatchesQuery(orphan, 'filter')).toBe(true);
  });
});

describe('assetMatchesQuery', () => {
  const devices = { d9: { name: 'Kitchen fridge', name_by_user: null } };
  const areas = { kitchen: { area_id: 'kitchen', name: 'Kitchen' } };
  const asset = {
    id: 'a1',
    kind: 'device',
    name: 'Fridge',
    manufacturer: 'Bosch',
    model: 'KGN39',
    serial_number: 'SN-77321',
    area_id: 'kitchen',
  };

  it('matches the name, the nameplate and the area', () => {
    expect(assetMatchesQuery(asset, 'fridge', {}, areas)).toBe(true);
    expect(assetMatchesQuery(asset, 'bosch', {}, areas)).toBe(true);
    expect(assetMatchesQuery(asset, 'kgn39', {}, areas)).toBe(true);
    expect(assetMatchesQuery(asset, 'sn-77321', {}, areas)).toBe(true);
    expect(assetMatchesQuery(asset, 'kitchen', {}, areas)).toBe(true);
    expect(assetMatchesQuery(asset, 'siemens', {}, areas)).toBe(false);
  });

  it('matches a make and model that only read as one phrase together', () => {
    expect(assetMatchesQuery(asset, 'bosch kgn39', {}, areas)).toBe(true);
  });

  it('matches the device name, which titles an appliance that has no name', () => {
    const nameless = { id: 'a2', kind: 'device', name: '', device_id: 'd9' };
    expect(assetMatchesQuery(nameless, 'fridge', devices, {})).toBe(true);
  });

  it('matches the notes written on the appliance', () => {
    const noted = { id: 'a3', kind: 'device', name: 'Boiler', notes: 'Serviced by Acme every March' };
    expect(assetMatchesQuery(noted, 'acme')).toBe(true);
  });
});

describe('matchesCardLabels (#492)', () => {
  const a = task({ labels: ['tasks', 'p1'] });

  it('passes every task when the card sets no labels', () => {
    expect(matchesCardLabels(a, {})).toBe(true);
    expect(matchesCardLabels(a, { labels: [] })).toBe(true);
  });

  it('matches any label by default', () => {
    expect(matchesCardLabels(a, { labels: ['p1', 'p2'] })).toBe(true);
    expect(matchesCardLabels(a, { labels: ['p2'] })).toBe(false);
  });

  it('needs every label with label_match all', () => {
    expect(matchesCardLabels(a, { labels: ['tasks', 'p1'], label_match: 'all' })).toBe(true);
    expect(matchesCardLabels(a, { labels: ['tasks', 'p2'], label_match: 'all' })).toBe(false);
  });

  it('agrees with filterTasks', () => {
    const b = task({ labels: ['tasks', 'p2'] });
    const config = { labels: ['p2'] };
    expect(filterTasks([a, b], config, {}, NOW, {})).toEqual([b]);
  });
});
