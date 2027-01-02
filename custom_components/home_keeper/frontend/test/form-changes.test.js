// A save sends only what the user changed, put on the newest record (form-changes.ts).
import * as fc from 'fast-check';
import { describe, expect, it, vi } from 'vitest';
import {
  FIELD_GROUPS,
  afterFailedSaves,
  changedFields,
  changesToSend,
  replay,
  sameValue,
  withChange,
} from '../src/form-changes.ts';
import { buildAssetPayload, buildTaskPayload, lockedTaskFields, pickFormData, taskFormData, taskSchema } from '../src/forms.ts';
import { stepItemRows, stepItems } from '../src/steps.ts';
import { setTimeZone } from '../src/utils.ts';

const IDS = ['a', 'b', 'c', 'd'];
const scalar = fc.constantFrom('', 'x', 'y', 0, 1, null);
const part = fc.record({ name: scalar, stock: scalar });
const record = fc.record({
  name: scalar,
  notes: scalar,
  labels: fc.uniqueArray(fc.constantFrom(...IDS)),
  parts: fc.uniqueArray(fc.constantFrom(...IDS)).chain((ids) =>
    fc.tuple(...ids.map((id) => part.map((fields) => ({ id, ...fields })))),
  ),
});
// A block, such as the meter of a task: each of its fields can be absent.
const block = fc.option(fc.record({ target: scalar, unit: scalar, base: scalar }, { requiredKeys: [] }));
const empty = (v) => v === '' || v == null;
const same = (a, b) => a === b || (empty(a) && empty(b));
const find = (r, id) => r.parts.find((p) => p.id === id);

describe('a save while another user changes the record', () => {
  it('keeps each change of the 2 users, and the user of the form wins (model)', () => {
    fc.assert(
      fc.property(record, record, record, (opened, edited, newest) => {
        // The store keeps each field that the update leaves out.
        const stored = { ...newest, ...changedFields(opened, edited, newest) };
        for (const key of ['name', 'notes']) {
          expect(stored[key]).toBe(same(opened[key], edited[key]) ? newest[key] : edited[key]);
        }
        for (const id of IDS) {
          const [was, mine, now] = [opened, edited, newest].map((r) => r.labels.includes(id));
          expect(stored.labels.includes(id)).toBe(was === mine ? now : mine);
        }
        for (const id of IDS) {
          const [was, mine, now] = [opened, edited, newest].map((r) => find(r, id));
          const touched = was && mine && !(same(was.name, mine.name) && same(was.stock, mine.stock));
          const result = find(stored, id);
          if (was && !mine) expect(result).toBeUndefined();
          else if (!was && !mine) expect(result).toEqual(now);
          else if (!was) expect(result).toEqual(mine);
          else if (!now) expect(result).toEqual(touched ? mine : undefined);
          else {
            for (const key of ['name', 'stock']) {
              expect(result[key]).toBe(same(was[key], mine[key]) ? now[key] : mine[key]);
            }
          }
        }
        // No part is there 2 times.
        expect(new Set(stored.parts.map((p) => p.id)).size).toBe(stored.parts.length);
      }),
    );
  });

  it('sends nothing when the user changed nothing (model)', () => {
    fc.assert(
      fc.property(record, record, (opened, newest) => {
        expect(changedFields(opened, structuredClone(opened), newest)).toEqual({});
      }),
    );
  });
});

describe('a block that 2 users change', () => {
  it('keeps the change of each user, field by field (model)', () => {
    fc.assert(
      fc.property(block, block, block, (opened, edited, newest) => {
        const { rule = newest } = changedFields({ rule: opened }, { rule: edited }, { rule: newest });
        if (sameValue(opened, edited)) expect(rule).toEqual(newest);
        else if (!opened || !edited || !newest) expect(rule).toEqual(edited);
        else {
          for (const key of ['target', 'unit', 'base']) {
            const mine = !same(opened[key], edited[key]);
            expect(rule[key]).toBe(mine ? edited[key] : newest[key]);
          }
        }
      }),
    );
  });
});

describe('sameValue', () => {
  it('reads each kind of empty value as the same', () => {
    for (const a of [undefined, null, '', []]) {
      for (const b of [undefined, null, '', []]) expect(sameValue(a, b)).toBe(true);
      for (const b of [0, false, 'x', ['x'], {}]) expect(sameValue(a, b)).toBe(false);
    }
    expect(sameValue({ a: 1, b: null }, { a: 1 })).toBe(true);
    expect(sameValue({ a: 1 }, { a: 1, b: 2 })).toBe(false);
    expect(sameValue([1, 2], [1])).toBe(false);
    expect(sameValue([1, 2], [1, 3])).toBe(false);
  });

  it('reads the same second in 2 zones as the same, and no other text', () => {
    const at = '2026-06-01T09:00:00.000Z';
    expect(sameValue(at, '2026-06-01T11:00:00.750+02:00')).toBe(true);
    expect(sameValue(at, '2026-06-01T09:00:01.000Z')).toBe(false);
    expect(sameValue('Model 1', 'Model 2')).toBe(false);
    expect(sameValue(`on ${at}`, `On ${at}`)).toBe(false);
    expect(sameValue(at, 5)).toBe(false);
  });
});

describe('replay', () => {
  it('puts an item that 1 side added after the item before it there', () => {
    // The user moved an item, so the order of the user stays.
    expect(replay(['a', 'b'], ['b', 'a', 'mine'], ['a', 'b', 'other'])).toEqual([
      'b',
      'other',
      'a',
      'mine',
    ]);
    // The user moved nothing, so the newest order stays.
    expect(replay(['a', 'b', 'c'], ['mine', 'a', 'x', 'y', 'c'], ['c', 'b', 'a'])).toEqual([
      'mine',
      'c',
      'a',
      'x',
      'y',
    ]);
  });

  it('keeps a new item with no id', () => {
    const saved = { id: '1', stock: 2 };
    expect(replay([{ id: '1', stock: 5 }], [{ id: '1', stock: 5 }, { stock: 9 }], [saved])).toEqual([
      saved,
      { stock: 9 },
    ]);
  });

  it('knows a link by its 2 ids', () => {
    const link = (part_id, quantity) => ({ asset_id: 'a', part_id, quantity });
    expect(replay([link('1', 1)], [link('1', 1), link('2', 1)], [link('1', 7)])).toEqual([
      link('1', 7),
      link('2', 1),
    ]);
    const entry = (entry_id) => ({ asset_id: 'a', entry_id });
    expect(replay([entry('1')], [], [entry('1'), entry('2')])).toEqual([entry('2')]);
  });

  it('takes the whole list of the user when an item has no key', () => {
    const season = (start) => ({ start, end: '09-30' });
    const edited = [season('05-01')];
    expect(replay([season('04-01')], edited, [season('03-01')])).toBe(edited);
    expect(replay([], [season('05-01')], [season('03-01')])).toEqual(edited);
  });

  it('changes 1 field of a block, and removes one that the user removed', () => {
    const opened = { mode: 'usage', target: 300, unit: 'h' };
    const edited = { mode: 'usage', target: 500 };
    expect(replay(opened, edited, { mode: 'usage', target: 300, unit: 'km', baseline: 4 })).toEqual({
      mode: 'usage',
      target: 500,
      baseline: 4,
    });
    expect(replay(null, edited, opened)).toBe(edited);
    expect(replay(opened, null, opened)).toBeNull();
  });
});

describe('the order of a list that 2 users change', () => {
  const ids = ['a', 'b', 'c', 'd', 'e'];
  const list = (names) =>
    fc.shuffledSubarray(names).chain((kept) =>
      fc.tuple(...kept.map((id) => fc.constantFrom('x', 'y').map((text) => ({ id, text })))),
    );
  const names = (items) => items.map((x) => x.id);
  const only = (items, keep) => items.filter((id) => keep.includes(id));

  it('is the order of the user if the user moved an item, and else the newest (model)', () => {
    fc.assert(
      fc.property(list(ids), list([...ids, 'm1', 'm2']), list([...ids, 't1', 't2']), (opened, edited, newest) => {
        // An id that 2 users made is never the same, so a new item is in 1 list only.
        const [was, mine, now] = [opened, edited, newest].map(names);
        fc.pre(ids.every((id) => was.includes(id) || !(mine.includes(id) && now.includes(id))));
        if (sameValue(opened, edited)) return;
        const result = names(replay(opened, edited, newest));
        expect(new Set(result).size).toBe(result.length);
        const moved = only(was, mine).join() !== only(mine, was).join();
        const base = moved ? mine : now;
        expect(only(result, base)).toEqual(only(base, result));
        // Each item that only the other side has is directly after the item before it.
        const other = only(moved ? now : mine, result);
        other.forEach((id, i) => {
          if (!base.includes(id)) expect(result[result.indexOf(id) - 1]).toBe(other[i - 1]);
        });
      }),
    );
  });
});

describe('the steps of a task that 2 users change', () => {
  const step = (id, indent = 0, text = id) => ({ key: id, id, text, indent });
  it('sees no edit in a space at the end of a text', () => {
    expect(stepItems([step('a', 0, 'x ')])).toEqual(stepItems([step('a', 0, 'x')]));
  });

  const save = (...lists) => stepItemRows(replay(...lists.map(stepItems)));
  const show = (rows) => rows.map((r) => (r.indent ? '-' : '') + r.key).join(' ');
  /** The group of each sub-step. */
  const groups = (rows) => new Map(stepItems(rows).map((x) => [x.key, x.parent]));

  it('puts a new sub-step of another user under its own step', () => {
    const was = [step('a'), step('b'), step('c')];
    const now = [step('a'), step('a1', 1), step('b'), step('c')];
    expect(show(save(was, [step('a', 0, 'A'), step('b'), step('c')], now))).toBe('a -a1 b c');
    expect(show(save(was, [step('c'), step('a'), step('b')], now))).toBe('c a -a1 b');
    expect(show(save(was, [step('a'), step('new'), step('b'), step('c')], now))).toBe('a -a1 new b c');
    // Its step is gone, so it is a step of the first level.
    expect(show(save(was, [step('b'), step('c')], now))).toBe('a1 b c');
    // Its step is now a sub-step, and a sub-step has no steps below it.
    expect(show(save(was, [step('a'), step('b', 1), step('c')], [...was, step('c1', 1)]))).toBe(
      'a -b c -c1',
    );
    const under = [step('a'), step('b'), step('b1', 1), step('c')];
    expect(show(save(was, [step('a'), step('b', 1), step('c')], under))).toBe('a b -b1 c');
  });

  const rows = (names) =>
    fc
      .shuffledSubarray(names)
      .chain((ids) =>
        fc.tuple(
          ...ids.map((id, i) => fc.nat({ max: i ? 1 : 0 }).map((indent) => step(id, indent))),
        ),
      );

  it('reads the rows back as they are (model)', () => {
    fc.assert(
      fc.property(rows(['a', 'b', 'c', 'd']), (list) => {
        expect(stepItemRows(stepItems(list))).toEqual(list);
      }),
    );
  });

  it('keeps each step 1 time, and each new sub-step under its step (model)', () => {
    const old = ['a', 'b', 'c', 'd'];
    fc.assert(
      fc.property(rows(old), rows([...old, 'm']), rows([...old, 't']), (was, mine, now) => {
        const has = (list, id) => list.some((r) => r.key === id);
        fc.pre(old.every((id) => has(was, id) || !(has(mine, id) && has(now, id))));
        const result = save(was, mine, now);
        const items = replay(stepItems(was), stepItems(mine), stepItems(now));
        expect(result.map((r) => r.key).sort()).toEqual(items.map((x) => x.key).sort());
        expect(result[0]?.indent ?? 0).toBe(0);
        const after = groups(result);
        for (const [id, source] of [
          ['m', mine],
          ['t', now],
        ]) {
          const parent = groups(source).get(id);
          if (!has(source, id) || !parent) continue;
          expect(after.get(id)).toBe(has(result, parent) ? parent : undefined);
        }
      }),
    );
  });
});

describe('fields that have a meaning only together', () => {
  const two = (group) => fc.record(Object.fromEntries(group.map((key) => [key, fc.nat(2)])));

  it('all come from the form if the user changed 1 of them, and else none (model)', () => {
    for (const group of FIELD_GROUPS) {
      fc.assert(
        fc.property(two(group), two(group), two(group), fc.nat(), (opened, edited, newest, name) => {
          const mine = !sameValue(opened, edited);
          const now = { ...newest, name };
          const sent = changedFields(opened, edited, now);
          for (const key of group) {
            // `type` and `value` are in 2 groups, so look only at the fields of this one.
            expect(sent[key]).toBe(mine ? edited[key] : undefined);
          }
          // The same rule in an item of a list, such as a part.
          const item = (x, text) => [{ ...x, id: 'i', name: text }];
          expect(replay(item(opened, 0), item(edited, 0), item(newest, name))).toEqual(
            mine ? item(edited, name) : item(newest, name),
          );
        }),
      );
    }
  });

  it('keeps the schedule of the user whole, and a note of another user', () => {
    const opened = { interval: 3, unit: 'weeks', recurrence_type: 'floating', notes: 'old' };
    const newest = { recurrence_type: 'fixed', rrule: 'FREQ=MONTHLY', notes: 'new' };
    expect(changedFields(opened, { ...opened, interval: 5 }, newest)).toEqual({
      recurrence_type: 'floating',
      interval: 5,
      unit: 'weeks',
    });
  });

  it('takes the meter of the form and not the mode of another user', () => {
    const usage = (target) => ({ sensor: { mode: 'usage', entity_id: 'sensor.a', target } });
    const state = { sensor: { mode: 'state', entity_id: 'sensor.a', state: 'on' } };
    expect(changedFields(usage(300), usage(500), state)).toEqual(usage(500));
  });

  it('clears the scan with the tag, also if the scan was off at first', () => {
    const opened = { tag_id: 't', require_tag_scan: false };
    const edited = { tag_id: null, require_tag_scan: false };
    expect(changedFields(opened, edited, { tag_id: 't', require_tag_scan: true })).toEqual(edited);
  });

  it('drops a field of the group that the form does not have', () => {
    const part = { id: 'p', name: 'Oil', replace_interval: 90, replace_unit: 'days' };
    const counted = { ...part, replace_unit: 'uses', replace_also_every: { interval: 1 }, stock: 4 };
    expect(replay([part], [{ ...part, replace_interval: 60 }], [counted])).toEqual([
      { ...part, replace_interval: 60, stock: 4 },
    ]);
  });
});

describe('withChange', () => {
  it('changes 1 row, and keeps what another user changed in it', () => {
    const row = { id: '1', name: 'a', channel: 'x' };
    const other = { id: '2', name: 'b', channel: 'x' };
    const newest = [{ ...row, channel: 'theirs' }, other];
    expect(withChange(newest, row, { ...row, name: 'mine' })).toEqual([
      { id: '1', name: 'mine', channel: 'theirs' },
      other,
    ]);
  });
});

describe('changesToSend', () => {
  it('reads the newest record only for a list or a block', async () => {
    const newest = vi.fn(async () => ({ labels: ['new'] }));
    const opened = { name: 'a', labels: [] };
    expect(await changesToSend(opened, { name: 'b', labels: [] }, newest)).toEqual({ name: 'b' });
    expect(await changesToSend(opened, { name: null, labels: [] }, newest)).toEqual({ name: null });
    expect(newest).not.toHaveBeenCalled();
    expect(await changesToSend(opened, { name: 'a', labels: ['x'] }, newest)).toEqual({
      labels: ['x', 'new'],
    });
  });

  it('sends the change of the user when the record is gone', async () => {
    const gone = async () => undefined;
    expect(await changesToSend({ labels: ['a'] }, { labels: ['a', 'b'] }, gone)).toEqual({
      labels: ['a', 'b'],
    });
  });
});

describe('a save after a failed one', () => {
  const list = fc.uniqueArray(fc.constantFrom(...IDS), { maxLength: 4 });
  const row = fc.record({ name: fc.constantFrom('x', 'y', 'z'), stock: fc.constantFrom(0, 1) });
  const rows = (ids) => list.chain((chosen) => fc.tuple(...chosen.map((id) => row.map((r) => ({ id, ...r })))).chain((old) =>
    fc.array(row, { maxLength: ids }).map((added) => [...old, ...added.map((r, i) => ({ ...r, name: `new${i}` }))])));
  const form = (added) => fc.record({ name: scalar, labels: list, tag_id: scalar, require_tag_scan: fc.boolean(), parts: rows(added) });

  /** The store: it gives an id to a new part, and keeps each field that is not sent. */
  const store = (record, changes) => {
    let n = 0;
    const next = { ...record, ...structuredClone(changes) };
    next.parts = next.parts.map((p) => (p.id ? p : { ...p, id: `s${(n += 1)}`, type: 'consumable' }));
    return next;
  };
  const plain = (r) => ({ ...r, name: r.name || null, tag_id: r.tag_id || null, parts: r.parts.map(({ name, stock }) => ({ name, stock })) });

  it('stores the last form, also if the reply was lost or the save was refused (model)', async () => {
    await fc.assert(
      fc.asyncProperty(
        form(0),
        fc.array(fc.tuple(form(2), fc.constantFrom('reply lost', 'refused')), { maxLength: 3 }),
        fc.nat(3),
        fc.string(),
        async (opened, tries, last, notes) => {
          // The last form can be a form that failed, or the record as it was at the opening.
          const final = [opened, ...tries.map(([f]) => f)][last % (tries.length + 1)];
          let stored = { ...structuredClone(opened), notes: 'old' };
          const attempts = [];
          const save = async (edited, result) => {
            const changes = await changesToSend(opened, edited, async () => stored, attempts);
            attempts.push({ form: edited, sent: changes });
            if (result !== 'refused') stored = store(stored, changes);
          };
          for (const [edited, result] of tries) await save(edited, result);
          stored.notes = notes; // Another user.
          await save(final, 'answered');
          expect(plain(stored)).toEqual({ ...plain(final), notes });
        },
      ),
      { numRuns: 500 },
    );
  });

  it('keeps the newer value of another user if the failed save was refused', async () => {
    const attempts = [{ form: { name: 'b' }, sent: { name: 'b' } }];
    const send = (edited, stored) =>
      changesToSend({ name: 'a' }, { name: edited }, async () => ({ name: stored }), attempts);
    expect(await send('a', 'c')).toEqual({});
    expect(await send('a', 'b')).toEqual({ name: 'a' });
    expect(await send('b', 'c')).toEqual({ name: 'b' });
  });

  const stepRow = (id, indent, text = id) => ({ key: id, id, text, indent });
  it('gives a new step and its sub-steps the ids of the store', () => {
    const form = [stepRow('a', 0), { key: 'n1', text: 'N', indent: 0 }, { key: 'n2', text: 'S', indent: 1 }];
    const stored = [stepRow('a', 0), stepRow('7', 0, 'N'), stepRow('8', 1, 'S')];
    const sent = { steps: stepItems(form) };
    const edited = { steps: [...sent.steps, { key: 'n3', text: 'T', parent: 'n1' }] };
    const from = afterFailedSaves({ steps: stepItems([stepRow('a', 0)]) }, edited, { steps: stepItems(stored) }, [
      { form: sent, sent },
    ]);
    expect(stepItemRows(from.edited.steps).map((x) => [x.id, x.text, x.indent])).toEqual([
      ['a', 'a', 0],
      ['7', 'N', 0],
      ['8', 'S', 1],
      [undefined, 'T', 1],
    ]);
    expect(changedFields(from.opened, sent, from.opened).steps).toBeDefined();
  });
});

describe('the task form with no edit', () => {
  const AT = '2026-06-01T09:00:00.123456+00:00';
  const kind = fc.constantFrom(
    { recurrence_type: 'floating', interval: 3, unit: 'weeks' },
    { recurrence_type: 'fixed', rrule: 'FREQ=MONTHLY;BYDAY=1TU', anchor: AT },
    { recurrence_type: 'fixed', rrule: 'FREQ=WEEKLY;INTERVAL=2', anchor: AT },
    { recurrence_type: 'one-off', due: AT },
    { recurrence_type: 'one-off' },
    { recurrence_type: 'triggered' },
    {
      recurrence_type: 'sensor',
      sensor: { mode: 'usage', entity_id: 'sensor.a', target: 300, baseline: 12 },
    },
    {
      recurrence_type: 'sensor',
      sensor: {
        mode: 'usage',
        entity_id: 'sensor.a',
        target: 300,
        unit: 'h',
        also_every: { interval: 6, unit: 'months' },
        combinator: 'all',
      },
    },
    { recurrence_type: 'sensor', sensor: { mode: 'state', entity_id: 'sensor.a', state: 'x' } },
    { recurrence_type: 'sensor', sensor: { mode: 'template', entity_id: 'sensor.a', template: '{{ 1 }}' } },
    {
      recurrence_type: 'sensor',
      sensor: { mode: 'threshold', entity_id: 'sensor.a', comparison: '<', value: 3, for_seconds: 60 },
    },
    {
      recurrence_type: 'sensor',
      sensor: { mode: 'availability', entity_id: 'sensor.a', clear_on_recover: false },
    },
  );
  const rest = fc.record(
    {
      notes: fc.constantFrom('', 'text'),
      device_id: fc.constantFrom(null, 'dev'),
      tag_id: fc.constantFrom(null, 'tag'),
      require_tag_scan: fc.boolean(),
      labels: fc.constantFrom([], ['l']),
      card_links: fc.constantFrom([], [{ asset_id: 'a', entry_id: 'e' }]),
      snooze_hours: fc.constantFrom(null, 24),
      completion_detail: fc.constantFrom('none', 'required'),
      completion_required_fields: fc.constantFrom([], ['cost']),
      active_season: fc.constantFrom(null, [{ start: '04-01', end: '09-30' }]),
    },
    { requiredKeys: [] },
  );

  it('sends each value that the form clears or changes (model)', () => {
    // More windows than the form shows: the payload leaves them out until the user
    // changes them, so a season that the user turns off is a field that was not there.
    const long = Array.from({ length: 8 }, (_, i) => ({ start: `0${i + 1}-01`, end: `0${i + 1}-20` }));
    const season = fc.constantFrom(null, [{ start: '04-01', end: '09-30' }], long);
    const task = fc
      .tuple(kind, rest, season)
      .map(([rule, fields, active_season]) => ({ id: 't', name: 'Task', ...rule, ...fields, active_season }));
    fc.assert(
      fc.property(task, task, (was, mine) => {
        const now = new Date();
        const [opened, edited] = [was, mine].map((x) => buildTaskPayload(x, now));
        const stored = { ...opened, ...changedFields(opened, edited, opened) };
        for (const key of Object.keys(edited)) {
          expect(sameValue(stored[key], edited[key]), key).toBe(true);
        }
        const off = !edited.active_season && 'active_season' in edited;
        if (off && !('active_season' in opened)) expect(stored.active_season).toBeNull();
      }),
    );
  });

  it('has no change after each section gave all its values back (model)', () => {
    setTimeZone('America/Los_Angeles');
    fc.assert(
      fc.property(kind, rest, (rule, fields) => {
        const task = { id: 't', name: 'Task', ...rule, ...fields };
        // A section gives back all of its values at the change of 1 of them.
        const shown = pickFormData(taskFormData(task), taskSchema(task, [], [{ value: 'a:e', label: 'x' }]));
        const now = new Date();
        const opened = buildTaskPayload(task, now);
        expect(changedFields(opened, buildTaskPayload({ ...task, ...shown }, now), opened)).toEqual({});
      }),
    );
    setTimeZone(undefined);
  });
});

describe('the payload of the appliance form', () => {
  const named = { id: 'p', name: 'Oil' };
  const link = { id: 'd', kind: 'link', name: 'Manual', url: 'https://example.com' };
  const asset = {
    name: 'Car',
    parts: [named, { name: ' ' }, {}],
    metadata: [{ label: 'VIN', value: '1' }, { label: '', value: '2' }],
    documents: [link, { ...link, url: '' }, { id: 'f', kind: 'file', name: 'Scan' }],
  };

  it('leaves out the rows with no name', () => {
    expect(buildAssetPayload(asset)).toEqual({
      name: 'Car',
      parts: [named],
      metadata: [{ label: 'VIN', value: '1' }],
      documents: [link],
    });
    expect(buildAssetPayload({ name: 'Car' })).toEqual({
      name: 'Car',
      parts: [],
      metadata: [],
      documents: [],
    });
  });

  it('sends no documents for a saved appliance, because they have their own calls', () => {
    expect(buildAssetPayload({ ...asset, id: 'a1' })).not.toHaveProperty('documents');
  });
});

describe('the fields that the owner of a task locks', () => {
  const task = { recurrence_type: 'floating', interval: 1, unit: 'months' };
  const by = (locked_fields) => ({ ...task, managed_by: { display_name: 'X', locked_fields } });
  const flat = (fields) => fields.flatMap((f) => (f.schema ? flat(f.schema) : [f]));
  const names = (fields) => flat(fields).map((f) => f.name);

  it('shows each field 1 time: open or read-only (model)', () => {
    const all = names(taskSchema(task));
    fc.assert(
      fc.property(fc.subarray(['name', 'notes', 'device_id', 'area_id', 'labels', 'interval']), (locked) => {
        const closed = flat(lockedTaskFields(by(locked)));
        expect([...names(closed), ...names(taskSchema(by(locked)))].sort()).toEqual([...all].sort());
        expect(closed.every((f) => f.disabled === true && f.required === false)).toBe(true);
        for (const name of locked) expect(names(closed)).toContain(name);
      }),
    );
  });

  it('is empty for a task with no owner, and for one that locks nothing', () => {
    expect(lockedTaskFields(task)).toEqual([]);
    expect(lockedTaskFields(by([]))).toEqual([]);
    expect(lockedTaskFields(by(undefined))).toEqual([]);
  });
});
