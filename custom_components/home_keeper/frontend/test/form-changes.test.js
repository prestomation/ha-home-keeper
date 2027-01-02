// A save sends only what the user changed, put on the newest record (form-changes.ts).
import * as fc from 'fast-check';
import { describe, expect, it, vi } from 'vitest';
import { changedFields, changesToSend, replay, sameValue } from '../src/form-changes.ts';
import { buildAssetPayload, buildTaskPayload, lockedTaskFields, pickFormData, taskFormData, taskSchema } from '../src/forms.ts';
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
  it('keeps the order of the user, and puts new items of others at the end', () => {
    expect(replay(['a', 'b'], ['b', 'a', 'mine'], ['a', 'b', 'other'])).toEqual([
      'b',
      'a',
      'mine',
      'other',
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
