import { beforeEach, describe, expect, it } from 'vitest';
import {
  MAX_SEASON_WINDOWS,
  assetIdentitySchema,
  companionOptions,
  dropLockedFields,
  profileSchema,
  buildTaskPayload,
  duplicateTaskSeed,
  snoozeHoursFromForm,
  snoozeHoursOptions,
  formRecurrenceSummary,
  hexToRgb,
  mergePartForm,
  metadataBaseSchema,
  metadataDependentSchema,
  metadataSchema,
  notifyFormData,
  notifyFormToNotification,
  notificationDeliverySchema,
  notificationProfileSchema,
  notificationSchema,
  notificationTriggerSchema,
  pickFormData,
  profileScopeKey,
  problemSyncExclusionsSchema,
  problemSyncSchema,
  partBaseSchema,
  partDependentKey,
  partDependentSchema,
  partFormData,
  partSchema,
  partBackstopLabel,
  partSummaryLine,
  problemSyncToggleSchema,
  profileSyncSchema,
  rgbToHex,
  schemaFieldNames,
  selUnit,
  sensorLive,
  shoppingSchema,
  structuredDetailsSchema,
  taskFormData,
  taskFormIsEmpty,
  taskSchema,
  taskSchemaSections,
  taskFormSchemaKey,
  toProfileSync,
} from '../src/forms.ts';
import { setLanguage } from '../src/i18n.ts';
import { LOCALES } from '../src/locales/index.ts';

// `taskSchema` decides which fields the edit form offers, and the notification
// round-trip decides what a delivery actually does. Both are pure structure
// builders, so their contract is the structure — a missing field is a control
// the user can't reach, and an extra one is a value a managing integration
// declared off-limits.

beforeEach(() => setLanguage('en'));

// `ha-form` groups the cadence fields inside an unnamed `grid` container, so a
// flat `map(f => f.name)` misses exactly the fields these tests care about.
const names = (fields) =>
  fields.flatMap((f) => (f.schema ? names(f.schema) : [f.name])).filter(Boolean);

// The drawer renders one `ha-form` per section so it can put a heading between two
// fields, but the payload builder, the saved task and every test below are written
// against the flat schema. These two views of the same form must never drift: a
// field that exists in one and not the other is either a control the user cannot
// reach or a value that never gets saved.
describe('taskSchemaSections is exactly taskSchema, grouped', () => {
  const cases = [
    ['floating', { recurrence_type: 'floating' }],
    ['fixed', { recurrence_type: 'fixed' }],
    ['one-off', { recurrence_type: 'one-off' }],
    ['triggered', { recurrence_type: 'triggered' }],
    ['sensor / usage', { recurrence_type: 'sensor', sensor_mode: 'usage' }],
    ['sensor / usage with a backstop', {
      recurrence_type: 'sensor',
      sensor_mode: 'usage',
      sensor_backstop_on: true,
    }],
    ['sensor / threshold', { recurrence_type: 'sensor', sensor_mode: 'threshold' }],
    ['sensor / state', { recurrence_type: 'sensor', sensor_mode: 'state' }],
    ['a saved task (no last_completed seed)', { id: 't1', recurrence_type: 'floating' }],
    ['floating with one season window', {
      recurrence_type: 'floating',
      active_season: [{ start: '04-01', end: '09-30' }],
    }],
    ['fixed with three season windows', {
      recurrence_type: 'fixed',
      active_season: [
        { start: '03-01', end: '05-31' },
        { start: '09-01', end: '10-31' },
        { start: '12-01', end: '12-24' },
      ],
    }],
    ['season switched off on a task that has windows', {
      recurrence_type: 'floating',
      season_on: false,
      active_season: [{ start: '04-01', end: '09-30' }],
    }],
    ['a managed task with locked fields', {
      recurrence_type: 'floating',
      managed_by: { domain: 'x', locked_fields: ['name', 'interval', 'device_id'] },
    }],
  ];
  const consumables = [{ value: 'a:p', label: 'Anode rod' }];
  const links = [{ value: 'doc:1', label: 'Manual' }];
  const tags = [{ value: 'tag_1', label: 'Kitchen sticker' }];

  for (const [label, task] of cases) {
    it(`flattens to the same fields, in the same order — ${label}`, () => {
      const sections = taskSchemaSections(task, consumables, links, tags);
      const flattened = sections.flatMap((s) => s.fields);
      expect(flattened).toEqual(taskSchema(task, consumables, links, tags));
      // Nothing is silently dropped on the way into a section.
      expect(names(flattened)).toEqual(names(taskSchema(task, consumables, links, tags)));
    });
  }

  it('puts the recurrence choice above the fields it reveals, and marks them dependent', () => {
    const sections = taskSchemaSections({ recurrence_type: 'floating' });
    const schedule = sections.findIndex((s) => s.key === 'schedule');
    const cadence = sections.findIndex((s) => s.key === 'cadence');
    expect(schedule).toBeGreaterThanOrEqual(0);
    expect(cadence).toBeGreaterThan(schedule);
    expect(names(sections[schedule].fields)).toEqual(['recurrence_type']);
    expect(names(sections[cadence].fields)).toEqual(['interval', 'unit', 'last_completed']);
    // The season switch is its own section, directly above the windows it reveals.
    const season = sections.findIndex((s) => s.key === 'season');
    expect(season).toBe(cadence + 1);
    expect(names(sections[season].fields)).toEqual(['season_on']);
    expect(sections[cadence].dependent).toBe(true);
    // Only the revealed run is dependent — the rest stand on their own.
    expect(sections.filter((s) => s.dependent).map((s) => s.key)).toEqual(['cadence']);
  });

  it('groups the descriptive fields apart from the placement ones', () => {
    const byKey = Object.fromEntries(
      taskSchemaSections({ recurrence_type: 'floating' }, [], [], tags).map((s) => [
        s.key,
        names(s.fields),
      ]),
    );
    expect(byKey.basics).toEqual(['name', 'notes']);
    expect(byKey.placement).toEqual([
      'device_id',
      'area_id',
      'tag_id',
      'require_tag_scan',
      'labels',
    ]);
    expect(byKey.completion).toEqual(['completion_detail', 'snooze_hours']);
  });

  it('keeps a triggered task to the two sections it can actually edit', () => {
    const sections = taskSchemaSections({ recurrence_type: 'triggered' });
    expect(sections.map((s) => s.key)).toEqual(['basics', 'placement']);
    // No schedule section at all: an integration owns when a triggered task is due.
    expect(sections.some((s) => s.key === 'cadence')).toBe(false);
  });
});

describe('pickFormData', () => {
  it('keeps only the keys the schema offers', () => {
    const data = { name: 'x', notes: 'y', interval: 3, unit: 'months' };
    expect(pickFormData(data, [{ name: 'name' }, { name: 'notes' }])).toEqual({
      name: 'x',
      notes: 'y',
    });
  });

  it('reaches into a grid group, where the cadence fields live', () => {
    const data = { interval: 3, unit: 'months', name: 'x' };
    const schema = [{ name: '', type: 'grid', schema: [{ name: 'interval' }, { name: 'unit' }] }];
    expect(pickFormData(data, schema)).toEqual({ interval: 3, unit: 'months' });
  });

  it('contributes nothing for an entry that is neither named nor a group', () => {
    // A grid container carries no name of its own, and neither does anything else a
    // schema might grow. Such an entry has to drop out rather than seed a key.
    expect(schemaFieldNames([{ name: 'a' }, { type: 'constant' }, { name: 'b' }])).toEqual([
      'a',
      'b',
    ]);
    expect(pickFormData({ a: 1, b: 2 }, [{ type: 'constant' }, { name: 'a' }])).toEqual({ a: 1 });
  });

  it('omits a key the data does not have rather than seeding it undefined', () => {
    // A seeded `undefined` would read as "this field was cleared" when the form
    // echoed it back, which is the difference between leaving a value alone and
    // wiping it.
    expect(pickFormData({ name: 'x' }, [{ name: 'name' }, { name: 'notes' }])).toEqual({
      name: 'x',
    });
    expect('notes' in pickFormData({ name: 'x' }, [{ name: 'notes' }])).toBe(false);
  });

  it('splits the task form into sections that between them hold every value', () => {
    const task = { recurrence_type: 'floating', name: 'Flush tank', interval: 3 };
    const data = taskFormData(task);
    const sections = taskSchemaSections(task);
    const merged = Object.assign({}, ...sections.map((s) => pickFormData(data, s.fields)));
    // Every field the form offers is seeded by exactly one section.
    for (const name of names(taskSchema(task))) {
      expect(merged[name], `${name} should be seeded by one of the sections`).toEqual(data[name]);
    }
  });
});

describe('selUnit', () => {
  // One list behind two forms: a floating task's cadence and, in the panel, a wear
  // part's replacement schedule. They used to carry a copy each.
  it('offers exactly days / weeks / months, labelled in the active language', () => {
    expect(selUnit()).toEqual({
      select: {
        mode: 'dropdown',
        sort: false,
        multiple: false,
        options: [
          { value: 'days', label: 'days' },
          { value: 'weeks', label: 'weeks' },
          { value: 'months', label: 'months' },
        ],
      },
    });
  });

  it('translates the labels while the stored values stay in English', () => {
    setLanguage('de');
    const { options } = selUnit().select;
    expect(options.map((o) => o.value)).toEqual(['days', 'weeks', 'months']);
    // A German panel must still save `unit: "months"` — the label moves, the value
    // is the recurrence field the backend reads.
    for (const o of options) expect(o.label).not.toBe(o.value);
    setLanguage('en');
  });

  it('is the selector the task form actually hands to ha-form', () => {
    const unit = taskSchema({ recurrence_type: 'floating' })
      .flatMap((f) => f.schema ?? [f])
      .find((f) => f.name === 'unit');
    expect(unit.selector).toEqual(selUnit());
  });
});

describe('taskSchema by recurrence type', () => {
  it('offers "every N units" for a floating task', () => {
    expect(names(taskSchema({ recurrence_type: 'floating' }))).toEqual([
      'name',
      'notes',
      'recurrence_type',
      'interval',
      'unit',
      'last_completed',
      'season_on',
      'device_id',
      'area_id',
      'tag_id',
      'require_tag_scan',
      'labels',
      'completion_detail',
      'snooze_hours',
    ]);
  });

  it('offers the calendar rule for a fixed task', () => {
    // `rrule` is the stored rule; Repeats and Every are views of it (rrule.ts).
    expect(names(taskSchema({ recurrence_type: 'fixed' }))).toEqual([
      'name',
      'notes',
      'recurrence_type',
      'interval',
      'freq',
      'anchor',
      'rrule',
      'last_completed',
      'season_on',
      'device_id',
      'area_id',
      'tag_id',
      'require_tag_scan',
      'labels',
      'completion_detail',
      'snooze_hours',
    ]);
  });

  it('offers a single due date for a one-off task', () => {
    // A do-once task has no cadence at all, and no "last done" seed — it has
    // never been done, and completing it retires it.
    expect(names(taskSchema({ recurrence_type: 'one-off' }))).toEqual([
      'name',
      'notes',
      'recurrence_type',
      'due',
      'device_id',
      'area_id',
      'tag_id',
      'require_tag_scan',
      'labels',
      'completion_detail',
      'snooze_hours',
    ]);
  });

  it('swaps the cadence unit for a calendar frequency between the two', () => {
    const floating = names(taskSchema({ recurrence_type: 'floating' }));
    const fixed = names(taskSchema({ recurrence_type: 'fixed' }));
    expect(floating).toContain('unit');
    expect(floating).not.toContain('freq');
    expect(fixed).toContain('freq');
    expect(fixed).not.toContain('unit');
  });

  it('offers a triggered task only its descriptive fields', () => {
    // Its state is owned by the integration watching the condition, so there is
    // no schedule to edit — offering one would let a user arm a dormant task.
    const got = names(taskSchema({ recurrence_type: 'triggered' }));
    expect(got).toEqual([
      'name',
      'notes',
      'device_id',
      'area_id',
      'tag_id',
      'require_tag_scan',
      'labels',
    ]);
    for (const scheduling of ['interval', 'unit', 'freq', 'anchor', 'due', 'recurrence_type']) {
      expect(got).not.toContain(scheduling);
    }
  });
});

// A task carries its own `area_id` in the store, the services and the websocket
// API, and the panel groups/filters on it — but the form offered no control for
// it, so a task with no device could never be placed in a room from the UI at all
// (issue #204). These assert the whole path the picker sits on: it's offered, it
// loads, it saves, and it clears.
describe('taskSchema area field (issue #204)', () => {
  const KITCHEN = 'kitchen_area_id';

  it('offers an area picker for every task kind, not just device-backed ones', () => {
    for (const recurrence_type of ['floating', 'fixed', 'one-off', 'sensor', 'triggered']) {
      const fields = taskSchema({ recurrence_type });
      expect(names(fields)).toContain('area_id');
      // The single-select area selector — a `multiple` picker would save an array
      // the backend rejects.
      const area = fields.find((f) => f.name === 'area_id');
      expect(area.selector).toEqual({ area: {} });
    }
  });

  it('sits next to the device picker, since both are attachment fields', () => {
    const got = names(taskSchema({ recurrence_type: 'floating' }));
    expect(got.indexOf('area_id')).toBe(got.indexOf('device_id') + 1);
  });

  it('omits the picker when the managing integration locks the area', () => {
    // A synced problem-sensor task takes its area from the source sensor's device
    // (`problem_tasks._LOCKED_FIELDS`), so the form must not offer to change it.
    const unlocked = taskSchema({ recurrence_type: 'floating' });
    const fields = taskSchema({
      recurrence_type: 'floating',
      managed_by: { integration: 'x', display_name: 'X', locked_fields: ['area_id'] },
    });
    expect(names(fields)).not.toContain('area_id');
    // Locking the area alone leaves the neighbouring attachment fields reachable.
    expect(names(fields)).toContain('device_id');
    expect(names(fields)).toContain('labels');
    // Count the raw entries, not the names: a nameless entry would be dropped by
    // `names()`, so only this catches the locked branch contributing anything at all
    // to the schema instead of nothing.
    expect(fields.length).toBe(unlocked.length - 1);
  });

  it('omits the picker on a locked *triggered* task too', () => {
    // The triggered branch builds its own short field list, so it needs its own
    // locking assertion — the floating path's does not exercise it.
    const unlocked = taskSchema({ recurrence_type: 'triggered' });
    const fields = taskSchema({
      recurrence_type: 'triggered',
      managed_by: { integration: 'x', display_name: 'X', locked_fields: ['area_id'] },
    });
    expect(names(fields)).toEqual([
      'name',
      'notes',
      'device_id',
      'tag_id',
      'require_tag_scan',
      'labels',
    ]);
    expect(fields.length).toBe(unlocked.length - 1);
  });

  it('loads a task’s saved area into the form', () => {
    expect(taskFormData({ area_id: KITCHEN }).area_id).toBe(KITCHEN);
  });

  it('leaves the picker empty for a task with no area of its own', () => {
    // `undefined`, not null or '' — ha-form treats an empty registry picker as
    // unset, and a null would render as a selected "null" option.
    expect(taskFormData({}).area_id).toBeUndefined();
    expect(taskFormData({ area_id: null }).area_id).toBeUndefined();
  });

  it('saves the chosen area on every task kind', () => {
    for (const recurrence_type of ['floating', 'fixed', 'one-off', 'sensor', 'triggered']) {
      const payload = buildTaskPayload({ name: 'T', recurrence_type, area_id: KITCHEN });
      expect(payload.area_id).toBe(KITCHEN);
    }
  });

  it('sends an explicit null when the area is cleared, so the old one is dropped', () => {
    // `merge_update` only overwrites keys the payload carries — omitting a cleared
    // area would silently keep the task in its old room.
    expect(buildTaskPayload({ name: 'T', recurrence_type: 'floating' }).area_id).toBeNull();
    expect(
      buildTaskPayload({ name: 'T', recurrence_type: 'floating', area_id: '' }).area_id,
    ).toBeNull();
    expect(
      buildTaskPayload({ name: 'T', recurrence_type: 'triggered', area_id: null }).area_id,
    ).toBeNull();
  });

  it('round-trips an area through the form unchanged', () => {
    const task = { id: 't1', name: 'T', recurrence_type: 'floating', interval: 3, unit: 'months', area_id: KITCHEN };
    expect(buildTaskPayload({ ...task, ...taskFormData(task) }).area_id).toBe(KITCHEN);
  });
});

describe('taskSchema respects locked fields', () => {
  const locked = (fields) => ({
    recurrence_type: 'floating',
    managed_by: { integration: 'x', display_name: 'X', locked_fields: fields },
  });

  it('omits a locked field entirely rather than showing it disabled', () => {
    const unlocked = names(taskSchema({ recurrence_type: 'floating' }));
    const withLock = names(taskSchema(locked(['name'])));
    expect(unlocked).toContain('name');
    expect(withLock).not.toContain('name');
    // Everything else survives — locking one field must not blank the form.
    expect(withLock.length).toBe(unlocked.length - 1);
  });

  it('omits several locked fields at once', () => {
    const got = names(taskSchema(locked(['name', 'notes', 'device_id'])));
    for (const field of ['name', 'notes', 'device_id']) expect(got).not.toContain(field);
    // The unlocked remainder is untouched.
    expect(got).toContain('labels');
    expect(got).toContain('completion_detail');
  });

  it('drops the unit dropdown alone when the cadence unit is locked', () => {
    // The cadence pair lives in an unnamed grid, so a lock in there has to leave the
    // grid holding exactly the other field — not an empty slot beside it.
    const grid = taskSchema(locked(['unit'])).find((f) => f.type === 'grid');
    expect(grid.schema.map((f) => f.name)).toEqual(['interval']);
    expect(names(taskSchema(locked(['unit'])))).not.toContain('unit');
  });

  it('treats an absent or empty locked_fields as nothing locked', () => {
    const base = names(taskSchema({ recurrence_type: 'floating' }));
    expect(names(taskSchema(locked([])))).toEqual(base);
    expect(
      names(taskSchema({ recurrence_type: 'floating', managed_by: { integration: 'x' } })),
    ).toEqual(base);
  });

  it('applies locking to a triggered task too', () => {
    const got = names(
      taskSchema({
        recurrence_type: 'triggered',
        managed_by: { integration: 'x', locked_fields: ['name', 'notes'] },
      }),
    );
    expect(got).toEqual(['device_id', 'area_id', 'tag_id', 'require_tag_scan', 'labels']);
  });

  it('honours a lock on every field a triggered task offers', () => {
    // A triggered task takes its own branch of the builder, so each key it can hide
    // has to be exercised there — locking `name` proves nothing about `device_id`.
    for (const field of ['name', 'notes', 'device_id', 'area_id', 'tag_id', 'labels']) {
      const got = names(
        taskSchema({
          recurrence_type: 'triggered',
          managed_by: { integration: 'x', locked_fields: [field] },
        }),
      );
      expect(got).not.toContain(field);
      // Locking one field hides one field.
      expect(got).toHaveLength(names(taskSchema({ recurrence_type: 'triggered' })).length - 1);
    }
  });

  it('never emits an entry that is neither a named field nor a group', () => {
    // `names()` drops falsy entries so a `grid` container does not read as a field,
    // which means a schema that grew a *nameless* entry would slip past every
    // assertion written in terms of names. Assert the shape itself.
    const lockSets = [
      [],
      ['name'],
      ['notes'],
      ['device_id'],
      ['area_id'],
      ['labels'],
      ['name', 'notes', 'device_id', 'area_id', 'labels'],
    ];
    for (const kind of ['floating', 'fixed', 'one-off', 'sensor', 'triggered']) {
      for (const locked_fields of lockSets) {
        const schema = taskSchema(
          { recurrence_type: kind, managed_by: { integration: 'x', locked_fields } },
          [],
          [{ value: 'a1:e1', label: 'Manual' }],
        );
        for (const field of schema) expect(field.name || field.schema).toBeTruthy();
      }
    }
  });
});

describe('taskSchema card links', () => {
  const links = [{ value: 'a1:e1', label: 'Manual' }];

  it('offers the picker only when the appliance has links to show', () => {
    expect(names(taskSchema({ recurrence_type: 'floating' }, [], links))).toContain(
      'card_links',
    );
    // No links means no picker — an empty dropdown is worse than no control.
    expect(names(taskSchema({ recurrence_type: 'floating' }, [], []))).not.toContain(
      'card_links',
    );
    expect(names(taskSchema({ recurrence_type: 'floating' }))).not.toContain('card_links');
  });

  it('offers it for every task kind, including triggered', () => {
    for (const kind of ['floating', 'fixed', 'one-off', 'triggered']) {
      expect(names(taskSchema({ recurrence_type: kind }, [], links))).toContain('card_links');
    }
  });

  it('omits it when locked', () => {
    const task = {
      recurrence_type: 'floating',
      managed_by: { integration: 'x', locked_fields: ['card_links'] },
    };
    expect(names(taskSchema(task, [], links))).not.toContain('card_links');
  });
});

describe('formRecurrenceSummary', () => {
  it('is empty without a recurrence type', () => {
    expect(formRecurrenceSummary({})).toBe('');
    expect(formRecurrenceSummary({ recurrence_type: '' })).toBe('');
  });

  it('describes a floating cadence', () => {
    const summary = formRecurrenceSummary({
      recurrence_type: 'floating',
      interval: 3,
      unit: 'months',
    });
    expect(summary).toBeTruthy();
    expect(summary).toMatch(/3/);
  });

  it('does not describe a triggered task as a clock schedule', () => {
    // `buildTaskPayload` drops `recurrence_type` for a triggered task, so without
    // it being re-attached the summary falls through to the cadence branch and
    // reads "every day" — confident and wrong.
    const summary = formRecurrenceSummary({ recurrence_type: 'triggered', name: 'Filter' });
    expect(summary).not.toMatch(/every day/i);
  });

  it('never throws on a half-typed form', () => {
    // The summary renders under a form the user is still filling in, so every
    // intermediate state has to produce a string rather than an exception.
    for (const partial of [
      { recurrence_type: 'floating' },
      { recurrence_type: 'floating', interval: 'abc' },
      { recurrence_type: 'fixed' },
      { recurrence_type: 'fixed', freq: 'nonsense' },
      { recurrence_type: 'one-off' },
      { recurrence_type: 'not-a-kind' },
    ]) {
      expect(() => formRecurrenceSummary(partial)).not.toThrow();
      expect(formRecurrenceSummary(partial)).toBeTypeOf('string');
    }
  });
});

describe('notification form round-trip', () => {
  const notification = {
    id: 'n1',
    name: 'Evening walk',
    profile_id: 'p1',
    targets: ['mobile_app_phone'],
    actions: ['complete', 'snooze'],
    style: 'walk',
    channel: 'Chores',
    urgency: 'high',
    icon: 'mdi:broom',
    color: '#43a047',
    snooze_hours: 12,
    auto: { overdue: true, due_soon: false },
  };

  it('flattens the nested auto block for ha-form', () => {
    expect(notifyFormData(notification)).toEqual({
      name: 'Evening walk',
      profile_id: 'p1',
      targets: ['mobile_app_phone'],
      actions: ['complete', 'snooze'],
      style: 'walk',
      channel: 'Chores',
      urgency: 'high',
      icon: 'mdi:broom',
      // The picker speaks RGB; the store speaks hex. #43a047 is [67, 160, 71].
      color: [67, 160, 71],
      snooze_hours: 12,
      auto_overdue: true,
      auto_due_soon: false,
    });
  });

  it('renders a null profile as an empty string for the select', () => {
    // ha-form's select has no concept of null; it would render "null" as a value.
    expect(notifyFormData({ ...notification, profile_id: null }).profile_id).toBe('');
  });

  it('rebuilds the notification, keeping the id', () => {
    expect(notifyFormToNotification('n1', notifyFormData(notification))).toEqual(notification);
  });

  it('turns an empty profile selection back into null, not ""', () => {
    const rebuilt = notifyFormToNotification('n1', { name: 'x', profile_id: '' });
    expect(rebuilt.profile_id).toBeNull();
  });

  it('falls back to a name rather than saving a blank one', () => {
    for (const blank of ['', '   ', undefined, null]) {
      const rebuilt = notifyFormToNotification('n1', { name: blank });
      expect(rebuilt.name).toBeTruthy();
      expect(rebuilt.name.trim()).toBe(rebuilt.name);
    }
    expect(notifyFormToNotification('n1', { name: '  Padded  ' }).name).toBe('Padded');
  });

  it('defaults style and snooze, rejecting unusable values', () => {
    const rebuilt = notifyFormToNotification('n1', { name: 'x' });
    expect(rebuilt.style).toBe('walk');
    expect(rebuilt.snooze_hours).toBe(24);
    // 0 and NaN would mean "snooze forever" / "snooze never"; both fall back.
    expect(notifyFormToNotification('n1', { name: 'x', snooze_hours: 0 }).snooze_hours).toBe(24);
    expect(notifyFormToNotification('n1', { name: 'x', snooze_hours: 'abc' }).snooze_hours).toBe(
      24,
    );
    expect(notifyFormToNotification('n1', { name: 'x', snooze_hours: 6 }).snooze_hours).toBe(6);
  });

  it('coerces the auto switches to real booleans', () => {
    const rebuilt = notifyFormToNotification('n1', {
      name: 'x',
      auto_overdue: 'yes',
      auto_due_soon: undefined,
    });
    expect(rebuilt.auto).toEqual({ overdue: true, due_soon: false });
  });

  it('coerces list fields to arrays of strings', () => {
    const rebuilt = notifyFormToNotification('n1', { name: 'x', targets: 'nope', actions: [1] });
    expect(rebuilt.targets).toEqual([]);
    expect(rebuilt.actions).toEqual(['1']);
  });

  it('leaves a new notification on no channel at normal urgency', () => {
    // The pair of defaults that make an unconfigured notification send the payload it
    // sent before these fields existed. A blank channel must be '' and not undefined:
    // the backend echoes what it stores, and `undefined` drops out of the saved JSON.
    const rebuilt = notifyFormToNotification('n1', { name: 'x' });
    expect(rebuilt.channel).toBe('');
    expect(rebuilt.urgency).toBe('normal');
  });

  it('trims the channel name', () => {
    // Android creates one channel per distinct string, so "Meds " and "Meds" would
    // otherwise become two channels the user has to configure separately.
    expect(notifyFormToNotification('n1', { name: 'x', channel: '  Meds  ' }).channel).toBe('Meds');
    expect(notifyFormToNotification('n1', { name: 'x', channel: null }).channel).toBe('');
  });

  it('keeps every urgency the ladder offers', () => {
    for (const urgency of ['quiet', 'normal', 'high', 'critical']) {
      expect(notifyFormToNotification('n1', { name: 'x', urgency }).urgency).toBe(urgency);
    }
  });

  it('leaves a new notification on no icon and no color', () => {
    // Same reasoning as the channel pair above: both must be '' and not undefined, or
    // they drop out of the saved JSON and the backend never sees the field at all.
    const rebuilt = notifyFormToNotification('n1', { name: 'x' });
    expect(rebuilt.icon).toBe('');
    expect(rebuilt.color).toBe('');
  });

  it('clamps an icon the companion app could not resolve', () => {
    // A name the app cannot resolve draws nothing at all in the status bar, silently.
    // Storing '' instead keeps the Home Assistant icon the user already had.
    expect(notifyFormToNotification('n1', { name: 'x', icon: '  MDI:Pill ' }).icon).toBe('mdi:pill');
    for (const bad of ['pill', 'mdi:', 'mdi:a b', 'hass:pill', null, 7]) {
      expect(notifyFormToNotification('n1', { name: 'x', icon: bad }).icon).toBe('');
    }
  });

  it('stores the picker color as hex', () => {
    expect(notifyFormToNotification('n1', { name: 'x', color: [3, 169, 244] }).color).toBe(
      '#03a9f4',
    );
    // Padded, so a dark channel never comes back as a 4-digit string.
    expect(notifyFormToNotification('n1', { name: 'x', color: [0, 0, 15] }).color).toBe('#00000f');
    for (const bad of [null, '#03a9f4', [1, 2], [1, 2, 3, 4], [1, 2, 300], [1, 2, -1], ['a', 1, 2]]) {
      expect(notifyFormToNotification('n1', { name: 'x', color: bad }).color).toBe('');
    }
  });
});

describe('color round-trip', () => {
  it('survives hex → rgb → hex', () => {
    for (const hex of ['#000000', '#ffffff', '#03a9f4', '#f9a825', '#43a047']) {
      expect(rgbToHex(hexToRgb(hex))).toBe(hex);
    }
  });

  it('lower-cases and trims on the way in', () => {
    expect(hexToRgb('  #F9A825 ')).toEqual([249, 168, 37]);
  });

  it('gives the picker undefined rather than a bad triple', () => {
    // `color_rgb` renders whatever it is handed. An empty field must clear the swatch,
    // not paint it black, or a notification with no color looks like one set to #000.
    for (const bad of ['', null, undefined, '#fff', 'red', '#gggggg', 42]) {
      expect(hexToRgb(bad)).toBeUndefined();
    }
  });
});

describe('notificationSchema', () => {
  const profiles = [{ id: 'p1', name: 'Overdue' }];

  it('describes every notification field', () => {
    expect(names(notificationSchema(['mobile_app_phone'], profiles))).toEqual([
      'name',
      'profile_id',
      'targets',
      'actions',
      'style',
      'channel',
      'urgency',
      'icon',
      'color',
      'snooze_hours',
      'auto_overdue',
      'auto_due_soon',
    ]);
  });

  it('requires a name and a profile', () => {
    const fields = notificationSchema([], []);
    const required = fields.filter((f) => f.required).map((f) => f.name);
    // A delivery with no profile has nothing to send; a nameless one is unpickable.
    expect(required).toEqual(['name', 'profile_id']);
  });

  it('populates the profile dropdown from the live profiles', () => {
    const field = notificationSchema([], profiles).find((f) => f.name === 'profile_id');
    expect(field.selector.select.options).toEqual([{ value: 'p1', label: 'Overdue' }]);
  });

  it('populates targets from the live mobile_app list, multi-select', () => {
    const field = notificationSchema(['mobile_app_a', 'mobile_app_b'], []).find(
      (f) => f.name === 'targets',
    );
    expect(field.selector.select.options).toEqual([
      { value: 'mobile_app_a', label: 'mobile_app_a' },
      { value: 'mobile_app_b', label: 'mobile_app_b' },
    ]);
    expect(field.selector.select.multiple).toBe(true);
  });

  it('keeps snooze hours at a minimum of one', () => {
    const field = notificationSchema([], []).find((f) => f.name === 'snooze_hours');
    expect(field.selector.number.min).toBe(1);
  });

  it('offers the urgency ladder quietest first, single-select', () => {
    // The order is the whole point: a shuffled list reads as unrelated choices rather
    // than a ladder, and a multi-select would let someone pick two at once.
    const field = notificationSchema([], []).find((f) => f.name === 'urgency');
    expect(field.selector.select.options).toEqual([
      { value: 'quiet', label: 'Quiet' },
      { value: 'normal', label: 'Normal' },
      { value: 'high', label: 'High' },
      { value: 'critical', label: 'Critical' },
    ]);
    expect(field.selector.select.multiple).toBe(false);
    expect(field.selector.select.sort).toBe(false);
  });

  it('takes any channel name as free text', () => {
    // Android creates a channel on first use, so the names worth offering are the
    // ones the household invents. A dropdown would have nothing to list.
    const field = notificationSchema([], []).find((f) => f.name === 'channel');
    expect(field.selector).toEqual({ text: {} });
    expect(field.required).toBeUndefined();
  });
});

// The notification editor renders three forms rather than one, so it can put text
// between them: what the chosen profile selects goes under the profile picker, and the
// two triggers get a heading saying that a trigger decides *when* rather than *what*
// (#313). The panel merges the three back together on every save, so a field that
// slipped out of all three halves would stop saving without anything else failing.
describe('notificationSchema is its three parts, in order', () => {
  const profiles = [{ id: 'p1', name: 'Overdue' }];

  it('concatenates the profile, delivery and trigger halves', () => {
    expect(notificationSchema(['mobile_app_a'], profiles)).toEqual([
      ...notificationProfileSchema(profiles),
      ...notificationDeliverySchema(['mobile_app_a']),
      ...notificationTriggerSchema(),
    ]);
  });

  it('splits the fields so each half owns a distinct, complete set', () => {
    expect(names(notificationProfileSchema(profiles))).toEqual(['name', 'profile_id']);
    expect(names(notificationDeliverySchema(['mobile_app_a']))).toEqual([
      'targets',
      'actions',
      'style',
      'channel',
      'urgency',
      'icon',
      'color',
      'snooze_hours',
    ]);
    expect(names(notificationTriggerSchema())).toEqual(['auto_overdue', 'auto_due_soon']);
  });

  it('puts both required fields in the half the panel renders first', () => {
    // A row whose name or profile were split off would open on optional fields and
    // bury the two the user has to answer.
    expect(notificationProfileSchema(profiles).filter((f) => f.required).map((f) => f.name)).toEqual(
      ['name', 'profile_id'],
    );
    expect(notificationDeliverySchema([]).some((f) => f.required)).toBe(false);
    expect(notificationTriggerSchema().some((f) => f.required)).toBe(false);
  });

  it('makes both triggers switches', () => {
    for (const field of notificationTriggerSchema()) {
      expect(field.selector).toEqual({ boolean: {} });
    }
  });
});

// The sentence under the profile picker naming what that profile selects. It is the
// answer to #313: the reporter read the delivery's own "when overdue" trigger as this,
// and got a digest of tasks due months out.
describe('profileScopeKey', () => {
  it('names each stored status', () => {
    expect(profileScopeKey({ status: 'overdue' })).toBe('notify.scope.overdue');
    expect(profileScopeKey({ status: 'due_soon' })).toBe('notify.scope.due_soon');
    expect(profileScopeKey({ status: 'all' })).toBe('notify.scope.all');
  });

  it('falls back to overdue for a missing, empty or unknown status', () => {
    // The same default `profileFormToProfile` and the backend's `normalize_filter`
    // apply, so the line never claims a wider scope than the profile actually has.
    expect(profileScopeKey(undefined)).toBe('notify.scope.overdue');
    expect(profileScopeKey({})).toBe('notify.scope.overdue');
    expect(profileScopeKey({ status: '' })).toBe('notify.scope.overdue');
    expect(profileScopeKey({ status: 'none' })).toBe('notify.scope.overdue');
    expect(profileScopeKey({ status: 'everything' })).toBe('notify.scope.overdue');
  });

  it('names a key the English table actually has', () => {
    // The key is built from a template literal, so the parity suite's "every literal
    // t() key exists" scan cannot see it. Assert it here instead, or a typo in the
    // prefix would render the raw key at the user.
    for (const status of ['overdue', 'due_soon', 'all']) {
      expect(LOCALES.en[profileScopeKey({ status })]).toBeTypeOf('string');
    }
  });
});

// The Settings tab's Shopping list card. The picker's shape is the whole
// control: the wrong domain offers lists Home Keeper can't write to, and a
// missing exclusion offers Home Keeper's own list — which would be a list
// synced onto itself.
// The Settings card renders the switch and the exclusions as two forms so the
// exclusions can be indented behind the condition that makes them matter. The
// options endpoint merges partial updates, so each form saving only its own fields
// is safe — but only while the two halves still add up to the whole schema.
describe('problemSyncSchema is its two halves, in order', () => {
  it('concatenates the toggle and the exclusions', () => {
    expect(problemSyncSchema()).toEqual([
      ...problemSyncToggleSchema(),
      ...problemSyncExclusionsSchema(),
    ]);
  });

  it('puts the switch on its own and every exclusion in the dependent half', () => {
    expect(problemSyncToggleSchema().map((f) => f.name)).toEqual(['sync_problem_sensors']);
    expect(problemSyncExclusionsSchema().map((f) => f.name)).toEqual([
      'problem_sensor_exclude_entities',
      'problem_sensor_exclude_devices',
      'problem_sensor_exclude_areas',
      'problem_sensor_exclude_labels',
    ]);
  });
});

describe('shoppingSchema', () => {
  it('offers a single to-do entity picker', () => {
    expect(shoppingSchema()).toEqual([
      {
        name: 'shopping_list_entity',
        selector: { entity: { filter: { domain: 'todo' }, multiple: false } },
      },
    ]);
  });

  it("keeps Home Keeper's own to-do lists out of the picker", () => {
    const [field] = shoppingSchema(['todo.home_keeper_tasks']);
    expect(field.selector.entity.exclude_entities).toEqual(['todo.home_keeper_tasks']);
  });

  it('emits no exclusion key when there is nothing to exclude', () => {
    const [field] = shoppingSchema([]);
    expect('exclude_entities' in field.selector.entity).toBe(false);
  });

  it('offers the line style as a radio list once a list is picked', () => {
    const fields = shoppingSchema([], 'todo.shopping_list');
    expect(fields.map((f) => f.name)).toEqual(['shopping_list_entity', 'shopping_line_style']);
    expect(fields[1].selector).toEqual({
      select: {
        mode: 'list',
        options: [
          { value: 'with_verb', label: 'With verb' },
          { value: 'product_only', label: 'Product only' },
        ],
        sort: false,
        multiple: false,
      },
    });
  });
});

// A profile's "Sync to a to-do list" group. Configuring it is a standing instruction
// to write Home Keeper's tasks onto somebody else's list and to accept completions
// back, so every part of its shape is load-bearing: the wrong domain offers lists
// that can't hold tasks, a missing exclusion offers Home Keeper's own list (a loop),
// and a boolean that defaults the wrong way silently changes what ticking an item
// off does. There is no delete button in the group, so the picker's ability to go
// back to empty is the only off switch there is.
describe('profileSyncSchema', () => {
  it('describes the list and the two switches, in that order', () => {
    expect(names(profileSyncSchema())).toEqual(['entity_id', 'two_way', 'vanish_as_completed']);
  });

  it('offers no profile picker — a profile syncs to at most one list', () => {
    // The old standalone card paired a list with a profile; the group is *inside* a
    // profile, so a second reference to one would be a way to contradict the parent.
    expect(names(profileSyncSchema())).not.toContain('profile_id');
  });

  it('offers a single to-do entity picker', () => {
    const field = profileSyncSchema().find((f) => f.name === 'entity_id');
    // A `multiple` picker would save an array the backend reads as unusable, and
    // any other domain offers entities that can't hold a to-do item at all.
    expect(field.selector).toEqual({ entity: { filter: { domain: 'todo' }, multiple: false } });
  });

  it("keeps Home Keeper's own to-do lists out of the picker", () => {
    // Syncing our own list onto itself is a loop, and ours accepts no new items.
    const field = profileSyncSchema(['todo.home_keeper_tasks']).find(
      (f) => f.name === 'entity_id',
    );
    expect(field.selector.entity.exclude_entities).toEqual(['todo.home_keeper_tasks']);
  });

  it('emits no exclusion key when there is nothing to exclude', () => {
    const field = profileSyncSchema().find((f) => f.name === 'entity_id');
    expect('exclude_entities' in field.selector.entity).toBe(false);
  });

  it('renders both sync switches as booleans', () => {
    const fields = profileSyncSchema();
    expect(fields.find((f) => f.name === 'two_way').selector).toEqual({ boolean: {} });
    expect(fields.find((f) => f.name === 'vanish_as_completed').selector).toEqual({ boolean: {} });
  });
});

describe('toProfileSync', () => {
  const sync = { entity_id: 'todo.shopping', two_way: false, vanish_as_completed: false };

  it('passes a fully configured sync through unchanged', () => {
    expect(toProfileSync(sync)).toEqual(sync);
  });

  it('reads a missing sync block as off, with both switches on', () => {
    // The backend normalizer fills both in as `True`; reading a missing key as
    // `false` here would show two-way sync switched off on a profile that has it on.
    for (const absent of [undefined, null, {}]) {
      expect(toProfileSync(absent)).toEqual({
        entity_id: '',
        two_way: true,
        vanish_as_completed: true,
      });
    }
  });

  it('turns a cleared entity picker into the empty string', () => {
    // The picker emits `undefined` when cleared, and JSON drops an undefined on the
    // way to the backend — so the key would never reach the saved profile and
    // "switch the sync off" silently wouldn't stick. Clearing it is the only off
    // switch the group has, so this is the whole control.
    expect(toProfileSync({ two_way: true }).entity_id).toBe('');
    expect(toProfileSync({ entity_id: undefined }).entity_id).toBe('');
    expect(toProfileSync({ entity_id: null }).entity_id).toBe('');
    expect(toProfileSync({ entity_id: 'todo.x' }).entity_id).toBe('todo.x');
  });

  it('keeps a switch the user turned off, and coerces to a real boolean', () => {
    const off = toProfileSync({ entity_id: 'todo.x', two_way: false, vanish_as_completed: false });
    expect(off.two_way).toBe(false);
    expect(off.vanish_as_completed).toBe(false);
    const coerced = toProfileSync({
      entity_id: 'todo.x',
      two_way: 'yes',
      vanish_as_completed: 0,
    });
    expect(coerced.two_way).toBe(true);
    expect(coerced.vanish_as_completed).toBe(false);
  });

  it('defaults each switch independently of the other', () => {
    // One switch present must not decide the other: a snapshot that predates only
    // `vanish_as_completed` still has to come back with it on.
    expect(toProfileSync({ entity_id: 'todo.x', two_way: false })).toEqual({
      entity_id: 'todo.x',
      two_way: false,
      vanish_as_completed: true,
    });
    expect(toProfileSync({ entity_id: 'todo.x', vanish_as_completed: false })).toEqual({
      entity_id: 'todo.x',
      two_way: true,
      vanish_as_completed: false,
    });
  });

  it('stringifies an entity id that arrives as a non-string', () => {
    expect(toProfileSync({ entity_id: 7 }).entity_id).toBe('7');
  });
});

// An active season restricts a repeating task to part of the year. The panel edits
// the windows as a list — add one, remove one — so what these tests guard is the
// round trip: what the form shows for a stored task, and what saving it writes back.
// Issue #242's reporter hit exactly the failure of that round trip: a second window
// that came back switched on with no pickers under it, and a save that dropped it.
describe('active season', () => {
  const floating = { recurrence_type: 'floating', interval: 2, unit: 'months' };
  const windowNames = (i) => [
    `season_${i}_start_month`,
    `season_${i}_start_day`,
    `season_${i}_end_month`,
    `season_${i}_end_day`,
  ];
  const sectionsOf = (task) => taskSchemaSections(task);
  const seasonSections = (task) => sectionsOf(task).filter((s) => s.key.startsWith('season-'));

  it('offers the season switch to the two kinds that compute a date from a calendar', () => {
    expect(names(taskSchema({ recurrence_type: 'floating' }))).toContain('season_on');
    expect(names(taskSchema({ recurrence_type: 'fixed' }))).toContain('season_on');
    for (const kind of ['one-off', 'sensor', 'triggered']) {
      expect(names(taskSchema({ recurrence_type: kind }))).not.toContain('season_on');
    }
  });

  it('withholds the season switch from a task whose managing integration locks it', () => {
    const managed = {
      recurrence_type: 'floating',
      managed_by: { domain: 'x', locked_fields: ['active_season'] },
      active_season: [{ start: '04-01', end: '09-30' }],
    };
    expect(names(taskSchema(managed))).not.toContain('season_on');
    expect(seasonSections(managed)).toEqual([]);
  });

  it('shows no window until the season is switched on', () => {
    expect(seasonSections(floating)).toEqual([]);
    expect(seasonSections({ ...floating, season_on: false })).toEqual([]);
  });

  it('gives every stored window a section of its own, with the same fields', () => {
    const task = {
      ...floating,
      active_season: [
        { start: '03-01', end: '05-31' },
        { start: '09-01', end: '10-31' },
        { start: '12-01', end: '12-24' },
      ],
    };
    const sections = seasonSections(task);
    expect(sections.map((s) => s.key)).toEqual(['season-1', 'season-2', 'season-3']);
    sections.forEach((section, i) => expect(names(section.fields)).toEqual(windowNames(i + 1)));
  });

  it('reads a window switched on with no stored season as April through September', () => {
    const data = taskFormData({ ...floating, season_on: true });
    expect(data.season_count).toBe(1);
    expect(data.season_1_start_month).toBe('4');
    expect(data.season_1_start_day).toBe(1);
    expect(data.season_1_end_month).toBe('9');
    expect(data.season_1_end_day).toBe(30);
  });

  it('reads every stored window into the form, days included', () => {
    const data = taskFormData({
      ...floating,
      active_season: [
        { start: '11-15', end: '03-20' },
        { start: '06-02', end: '06-28' },
      ],
    });
    expect(data.season_on).toBe(true);
    expect(data.season_count).toBe(2);
    expect(data.season_1_start_month).toBe('11');
    expect(data.season_1_start_day).toBe(15);
    expect(data.season_1_end_month).toBe('3');
    expect(data.season_1_end_day).toBe(20);
    expect(data.season_2_start_month).toBe('6');
    expect(data.season_2_start_day).toBe(2);
    expect(data.season_2_end_month).toBe('6');
    expect(data.season_2_end_day).toBe(28);
  });

  it('accepts the single-object shape a service call may still send', () => {
    const data = taskFormData({ ...floating, active_season: { start: '04-01', end: '09-30' } });
    expect(data.season_count).toBe(1);
    expect(data.season_1_start_month).toBe('4');
  });

  it('round-trips three windows through the form without changing them', () => {
    const active_season = [
      { start: '03-01', end: '05-31' },
      { start: '09-01', end: '10-31' },
      { start: '12-01', end: '12-24' },
    ];
    const task = { ...floating, name: 'Fertilize', active_season };
    const payload = buildTaskPayload({ ...task, ...taskFormData(task) });
    expect(payload.active_season).toEqual(active_season);
  });

  it('saves every window the form is showing, not just the first', () => {
    const payload = buildTaskPayload({
      ...floating,
      name: 'Fertilize',
      season_on: true,
      season_count: 2,
      season_1_start_month: '4',
      season_1_start_day: 1,
      season_1_end_month: '5',
      season_1_end_day: 31,
      season_2_start_month: '9',
      season_2_start_day: 1,
      season_2_end_month: '10',
      season_2_end_day: 31,
    });
    expect(payload.active_season).toEqual([
      { start: '04-01', end: '05-31' },
      { start: '09-01', end: '10-31' },
    ]);
  });

  it('drops a removed window: the live count wins over what is stored', () => {
    // What the panel leaves behind after Remove on window 1 of 2 — the survivor
    // shifted down into slot 1, the count down to one, the stored list untouched.
    const payload = buildTaskPayload({
      ...floating,
      name: 'Fertilize',
      active_season: [
        { start: '04-01', end: '05-31' },
        { start: '09-01', end: '10-31' },
      ],
      season_on: true,
      season_count: 1,
      season_1_start_month: '9',
      season_1_start_day: 1,
      season_1_end_month: '10',
      season_1_end_day: 31,
    });
    expect(payload.active_season).toEqual([{ start: '09-01', end: '10-31' }]);
  });

  it('clears the season when the switch is off, rather than leaving the stored one', () => {
    const payload = buildTaskPayload({
      ...floating,
      name: 'Fertilize',
      active_season: [{ start: '04-01', end: '09-30' }],
      season_on: false,
    });
    expect(payload.active_season).toBeNull();
  });

  it('ignores a season on a one-off task, which has no recurring date to restrict', () => {
    const payload = buildTaskPayload({
      name: 'Paint',
      recurrence_type: 'one-off',
      due: '2026-06-15T10:00:00',
      season_on: true,
      season_count: 1,
      season_1_start_month: '4',
      season_1_end_month: '9',
    });
    expect(payload.active_season).toBeNull();
  });

  it('offers each day picker only the days its month has', () => {
    const task = {
      ...floating,
      season_on: true,
      season_1_start_month: '2',
      season_1_end_month: '4',
    };
    const fields = seasonSections(task)[0].fields;
    const dayField = (name) =>
      fields.flatMap((f) => f.schema ?? [f]).find((f) => f.name === name);
    expect(dayField('season_1_start_day').selector.number).toEqual({
      min: 1,
      max: 29,
      mode: 'box',
    });
    expect(dayField('season_1_end_day').selector.number.max).toBe(30);
  });

  it('clamps a day the month cannot have, so February never saves the 31st', () => {
    const payload = buildTaskPayload({
      ...floating,
      name: 'Fertilize',
      season_on: true,
      season_count: 1,
      season_1_start_month: '2',
      season_1_start_day: 31,
      season_1_end_month: '4',
      season_1_end_day: 31,
    });
    expect(payload.active_season).toEqual([{ start: '02-29', end: '04-30' }]);
  });

  it('stops offering another window at the panel cap', () => {
    const many = Array.from({ length: MAX_SEASON_WINDOWS + 2 }, () => ({
      start: '04-01',
      end: '09-30',
    }));
    expect(seasonSections({ ...floating, active_season: many })).toHaveLength(
      MAX_SEASON_WINDOWS,
    );
  });
});
// ── appliance form schemas ──────────────────────────────────────────────────
// The appliance drawer's field sets. Same contract as the task form's above: a
// missing field is a control the user cannot reach, and a selector with the wrong
// `min` or `step` is a value the field silently refuses. Both are invisible to a
// test that only counts fields, so these spell the selectors out.

/** Every field, grid containers flattened away, as objects (not just names). */
const flat = (fields) => fields.flatMap((f) => (f.schema ? flat(f.schema) : [f]));
const field = (fields, name) => flat(fields).find((f) => f.name === name);
const selectorOf = (fields, name) => field(fields, name)?.selector;

const TEXT = { text: {} };
const MULTILINE = { text: { multiline: true } };
const dropdown = (options) => ({ select: { mode: 'dropdown', options, sort: false, multiple: false } });

describe('partSchema', () => {
  const consumable = { name: 'Anode rod', type: 'consumable' };

  it('offers the fixed fields, in order, whatever the part is', () => {
    expect(names(partSchema(consumable))).toEqual([
      'part_name',
      'part_number',
      'type',
      'vendor',
      'cost',
      'part_url',
      'notes',
      'stock',
      'reorder_at',
      'stock_unit',
      'part_area_id',
      'where',
    ]);
  });

  it('spells out the selector every fixed field carries', () => {
    const sel = (n) => selectorOf(partSchema(consumable), n);
    expect(sel('part_name')).toEqual(TEXT);
    expect(sel('part_number')).toEqual(TEXT);
    expect(sel('vendor')).toEqual(TEXT);
    expect(sel('part_url')).toEqual(TEXT);
    expect(sel('stock_unit')).toEqual(TEXT);
    // A part note is prose, so it gets the tall box.
    expect(sel('notes')).toEqual(MULTILINE);
    // Money takes cents (3.99), and so do the quantities — a part measured in
    // millilitres is as valid as one counted in whole filters.
    expect(sel('cost')).toEqual({ number: { min: 0, mode: 'box', step: 'any' } });
    expect(sel('stock')).toEqual({ number: { min: 0, mode: 'box', step: 'any' } });
    expect(sel('reorder_at')).toEqual({ number: { min: 0, mode: 'box', step: 'any' } });
    expect(sel('type')).toEqual(
      dropdown([
        { value: 'consumable', label: 'consumable' },
        { value: 'wear', label: 'wear item' },
      ]),
    );
  });

  it('reveals the per-completion amount only once the part tracks stock', () => {
    // Nothing to draw from, so the field would promise nothing.
    expect(names(partSchema(consumable))).not.toContain('consume_quantity');
    expect(names(partSchema({ ...consumable, stock: null }))).not.toContain('consume_quantity');
    // "Out of stock" is still tracking stock — zero is a count, not an absence.
    expect(names(partSchema({ ...consumable, stock: 0 }))).toContain('consume_quantity');
    expect(names(partSchema({ ...consumable, stock: 2 }))).toContain('consume_quantity');
  });

  it('floors the per-completion amount just above zero', () => {
    // A number selector has no exclusive minimum, and a zero here is a field that
    // quietly does nothing — so the floor is one step of the stored precision.
    expect(selectorOf(partSchema({ ...consumable, stock: 2 }), 'consume_quantity')).toEqual({
      number: { min: 0.001, mode: 'box', step: 'any' },
    });
  });

  it('reveals auto-buy only once a reorder threshold defines "low"', () => {
    expect(names(partSchema(consumable))).not.toContain('create_buy_task');
    expect(names(partSchema({ ...consumable, reorder_at: null }))).not.toContain('create_buy_task');
    // Reordering at zero is a threshold like any other.
    expect(names(partSchema({ ...consumable, reorder_at: 0 }))).toContain('create_buy_task');
    expect(selectorOf(partSchema({ ...consumable, reorder_at: 1 }), 'create_buy_task')).toEqual({
      boolean: {},
    });
  });

  it('reveals the restock amount only once auto-buy is switched on', () => {
    const off = { ...consumable, reorder_at: 1 };
    expect(names(partSchema(off))).not.toContain('restock_quantity');
    expect(names(partSchema({ ...off, create_buy_task: false }))).not.toContain('restock_quantity');
    const on = partSchema({ ...off, create_buy_task: true });
    expect(names(on)).toContain('restock_quantity');
    expect(selectorOf(on, 'restock_quantity')).toEqual({
      number: { min: 0.001, mode: 'box', step: 'any' },
    });
    // And it stays hidden while there is no threshold to be low against.
    expect(names(partSchema({ ...consumable, create_buy_task: true }))).not.toContain(
      'restock_quantity',
    );
  });

  it('adds the replacement schedule for a wear item only', () => {
    expect(names(partSchema(consumable))).not.toContain('replace_interval');
    const wear = partSchema({ name: 'Filter', type: 'wear' });
    expect(names(wear).slice(-6)).toEqual([
      'replace_interval',
      'replace_unit',
      'action',
      'last_replaced',
      'part_tag_id',
      'part_require_tag_scan',
    ]);
    // The interval and its unit share a line, in an unnamed grid like the others.
    const wearGrid = wear.filter((f) => f.type === 'grid').at(-1);
    expect(names(wearGrid.schema)).toEqual(['replace_interval', 'replace_unit']);
    expect(wearGrid.name).toBe('');
    // Replacing "every 0 months" is not a schedule. No max while the unit measures
    // time: only a counted target carries a ceiling.
    expect(selectorOf(wear, 'replace_interval')).toEqual({ number: { min: 1, mode: 'box' } });
    expect(selectorOf(wear, 'replace_unit')).toEqual(
      dropdown([
        { value: 'days', label: 'days' },
        { value: 'weeks', label: 'weeks' },
        { value: 'months', label: 'months' },
        { value: 'uses', label: 'uses' },
      ]),
    );
    // Every wear item picks what its task is called, counted or not: a filter that
    // is *cleaned* every 6 months is as real as one replaced every 25 uses.
    expect(selectorOf(wear, 'action')).toEqual(
      dropdown([
        { value: 'replace', label: 'Replace' },
        { value: 'clean', label: 'Clean' },
        { value: 'service', label: 'Service' },
        { value: 'renew', label: 'Renew' },
        { value: 'sharpen', label: 'Sharpen' },
        { value: 'rotate', label: 'Rotate' },
        { value: 'inspect', label: 'Inspect' },
      ]),
    );
    // The date the clock starts from, so a derived task doesn't start at "now".
    expect(selectorOf(wear, 'last_replaced')).toEqual({ date: {} });
  });

  it('reveals the counting fields only once the unit is uses', () => {
    const timed = partSchema({ name: 'Filter', type: 'wear', replace_unit: 'months' });
    for (const field of ['use_noun', 'use_task_name', 'also_every_on']) {
      expect(names(timed)).not.toContain(field);
    }
    const counted = partSchema({ name: 'DWR', type: 'wear', replace_unit: 'uses' });
    expect(names(counted)).toContain('use_noun');
    expect(names(counted)).toContain('use_task_name');
    expect(names(counted)).toContain('also_every_on');
    // The target carries the backend's ceiling into the control, so the limit is met
    // while typing rather than as a save error.
    expect(selectorOf(counted, 'replace_interval')).toEqual({
      number: { min: 1, mode: 'box', max: 250 },
    });
  });

  it('reveals the backstop interval only once the backstop is on', () => {
    const off = partSchema({ name: 'DWR', type: 'wear', replace_unit: 'uses' });
    expect(names(off)).not.toContain('also_every_interval');
    const on = partSchema({
      name: 'DWR',
      type: 'wear',
      replace_unit: 'uses',
      replace_also_every: { interval: 12, unit: 'months' },
    });
    expect(names(on)).toContain('also_every_interval');
    expect(names(on)).toContain('also_every_unit');
    // The backstop measures time, so its unit list is the task one — no `uses`.
    expect(selectorOf(on, 'also_every_unit')).toEqual(
      dropdown([
        { value: 'days', label: 'days' },
        { value: 'weeks', label: 'weeks' },
        { value: 'months', label: 'months' },
      ]),
    );
  });

  it('lays the fixed fields out in 4 grids', () => {
    // The grids are what put name/number/type on one line; flattening hides that,
    // so the shape is asserted here rather than only the field names.
    const grids = partSchema(consumable).filter((f) => f.type === 'grid');
    expect(grids.map((g) => names(g.schema))).toEqual([
      ['part_name', 'part_number', 'type'],
      ['vendor', 'cost'],
      ['stock', 'reorder_at', 'stock_unit'],
      ['part_area_id', 'where'],
    ]);
    // A grid is an *unnamed* container: `ha-form` emits the fields inside it, so a
    // name on the container itself would be a value nobody ever set.
    expect(grids.every((g) => g.name === '')).toBe(true);
  });
});

/**
 * A part on a list an integration owns.
 *
 * The owner writes what the part *is* — its name, its type, where it is bought, the
 * note saying which devices use it — and rewrites all of it on every reconcile. The
 * counts were never the owner's: a battery pool Battery Notes keeps is still counted
 * by hand, still reordered at a threshold the user picks, still bought in the pack
 * size they buy. So the form is the stock fields and nothing else.
 */
describe('partSchema on an owned part list', () => {
  const battery = { id: 'p-aaa', name: 'AAA', type: 'consumable' };

  it('offers the counts and the place, and only those', () => {
    expect(names(partSchema(battery, [], true))).toEqual([
      'stock',
      'reorder_at',
      'stock_unit',
      'part_area_id',
      'where',
    ]);
  });

  it('keeps the counts on one unnamed grid and the place on another, with the selectors they always had', () => {
    const schema = partSchema(battery, [], true);
    expect(schema.map((g) => [g.type, g.name])).toEqual([
      ['grid', ''],
      ['grid', ''],
    ]);
    expect(names(schema[0].schema)).toEqual(['stock', 'reorder_at', 'stock_unit']);
    expect(selectorOf(schema, 'part_area_id')).toEqual({ area: {} });
    expect(selectorOf(schema, 'where')).toEqual(TEXT);
    expect(selectorOf(schema, 'stock')).toEqual({ number: { min: 0, mode: 'box', step: 'any' } });
    expect(selectorOf(schema, 'reorder_at')).toEqual({
      number: { min: 0, mode: 'box', step: 'any' },
    });
    expect(selectorOf(schema, 'stock_unit')).toEqual(TEXT);
  });

  it('withholds every field the owner writes', () => {
    const offered = names(partSchema(battery, [], true));
    for (const field of ['part_name', 'part_number', 'type', 'vendor', 'cost', 'part_url', 'notes']) {
      expect(offered).not.toContain(field);
    }
  });

  it('still reveals the per-completion amount once the part is counted', () => {
    // How much one replacement takes off the shelf is the user's: two cells in this
    // device, four in the next.
    expect(names(partSchema(battery, [], true))).not.toContain('consume_quantity');
    expect(names(partSchema({ ...battery, stock: 0 }, [], true))).toContain('consume_quantity');
    expect(selectorOf(partSchema({ ...battery, stock: 4 }, [], true), 'consume_quantity')).toEqual({
      number: { min: 0.001, mode: 'box', step: 'any' },
    });
  });

  it('still offers auto-buy and the pack size, which is what the counts are for', () => {
    const low = { ...battery, stock: 2, reorder_at: 4 };
    expect(names(partSchema(low, [], true))).toContain('create_buy_task');
    expect(names(partSchema({ ...low, create_buy_task: true }, [], true))).toContain(
      'restock_quantity',
    );
  });

  it('withholds the replacement schedule, which describes the part', () => {
    const wear = { id: 'p1', name: 'Filter', type: 'wear', replace_unit: 'uses', stock: 2 };
    const offered = names(partSchema(wear, [], true));
    for (const field of [
      'replace_interval',
      'replace_unit',
      'action',
      'use_noun',
      'use_task_name',
      'also_every_on',
      'last_replaced',
    ]) {
      expect(offered).not.toContain(field);
    }
    // The counts survive the wear item, exactly as they do on a consumable.
    expect(offered).toEqual([
      'stock',
      'reorder_at',
      'stock_unit',
      'part_area_id',
      'where',
      'consume_quantity',
    ]);
    // And an unowned wear item is untouched by any of this.
    expect(names(partSchema(wear))).toContain('replace_interval');
  });

  it('is the unlocked form when no owner claims the list', () => {
    expect(names(partSchema(battery, false))).toEqual(names(partSchema(battery)));
    expect(names(partSchema(battery))).toContain('part_name');
  });
});

describe('metadataSchema', () => {
  it('always offers type, label and value — the type and label side by side', () => {
    const schema = metadataSchema({ type: 'text', label: 'Serial', value: 'abc' });
    expect(names(schema)).toEqual(['type', 'label', 'value']);
    expect(schema[0].type).toBe('grid');
    expect(schema[0].name).toBe('');
    expect(names(schema[0].schema)).toEqual(['type', 'label']);
    expect(selectorOf(schema, 'type')).toEqual(
      dropdown([
        { value: 'text', label: 'Text' },
        { value: 'link', label: 'Link' },
        { value: 'date', label: 'Date' },
      ]),
    );
    expect(selectorOf(schema, 'label')).toEqual(TEXT);
  });

  it('swaps the value control to a date picker for a date entry', () => {
    expect(selectorOf(metadataSchema({ type: 'text' }), 'value')).toEqual(TEXT);
    expect(selectorOf(metadataSchema({ type: 'link' }), 'value')).toEqual(TEXT);
    expect(selectorOf(metadataSchema({}), 'value')).toEqual(TEXT);
    expect(selectorOf(metadataSchema({ type: 'date' }), 'value')).toEqual({ date: {} });
  });

  it('offers "track as sensor" for a date entry only', () => {
    // Tracking is what turns a warranty expiry into something that can fire; the
    // other two types have no date to count down to.
    expect(names(metadataSchema({ type: 'text' }))).not.toContain('track');
    expect(names(metadataSchema({ type: 'link' }))).not.toContain('track');
    const dated = metadataSchema({ type: 'date' });
    expect(names(dated)).toEqual(['type', 'label', 'value', 'track']);
    expect(selectorOf(dated, 'track')).toEqual({ boolean: {} });
  });
});

describe('assetIdentitySchema', () => {
  const parents = [{ value: 'a1', label: 'Kitchen' }];

  it('asks what kind of appliance this is only while creating one', () => {
    // `kind` is immutable after creation and ha-form has no per-field disable, so
    // the only way editing cannot put it in an inconsistent state is not to offer it.
    const creating = assetIdentitySchema({}, false, parents);
    expect(creating[0].name).toBe('kind');
    expect(creating[0].selector).toEqual(
      dropdown([
        { value: 'virtual', label: 'New appliance (Home Keeper creates a device)' },
        { value: 'existing', label: 'Existing device (add details to it)' },
      ]),
    );
    expect(names(assetIdentitySchema({}, true, parents))).not.toContain('kind');
  });

  it('lays a virtual appliance out with a parent picker and no device', () => {
    const schema = assetIdentitySchema({ kind: 'virtual' }, true, parents);
    expect(names(schema)).toEqual([
      'name',
      'manufacturer',
      'model',
      'serial_number',
      'icon',
      'parent_asset_id',
      'area_id',
    ]);
    // A virtual appliance owns no other name source, so the name is required.
    expect(field(schema, 'name').required).toBe(true);
    expect(selectorOf(schema, 'parent_asset_id')).toEqual(dropdown(parents));
    expect(selectorOf(schema, 'icon')).toEqual({ icon: {} });
    expect(selectorOf(schema, 'area_id')).toEqual({ area: {} });
  });

  it('swaps the parent picker for a device picker on an existing device', () => {
    const schema = assetIdentitySchema({ kind: 'existing' }, true, parents);
    expect(names(schema)).toEqual([
      'device_id',
      'name',
      'manufacturer',
      'model',
      'serial_number',
      'icon',
      'area_id',
    ]);
    // The device is the whole point, so it is required — and it supplies its own
    // name, so the name is not.
    expect(field(schema, 'device_id').required).toBe(true);
    expect(field(schema, 'name').required).toBe(false);
    expect(selectorOf(schema, 'device_id')).toEqual({ device: {} });
    // A device nests natively through the registry, so no parent picker is offered.
    expect(names(schema)).not.toContain('parent_asset_id');
  });

  it('keeps make and model on one line, and serial with them', () => {
    const grids = assetIdentitySchema({ kind: 'virtual' }, true, parents).filter(
      (f) => f.type === 'grid',
    );
    expect(grids.map((g) => names(g.schema))).toEqual([
      ['manufacturer', 'model'],
      ['icon', 'parent_asset_id'],
    ]);
    expect(grids.every((g) => g.name === '')).toBe(true);
    // serial_number is first-class (it syncs into the device page), so it sits
    // outside the free-form custom fields, next to make and model.
    expect(selectorOf(assetIdentitySchema({}, true, parents), 'serial_number')).toEqual(TEXT);
  });

  it('offers whatever parent list it is handed, and nothing else', () => {
    // The panel resolves the tree (no cycles, virtual only); this only lays it out.
    expect(selectorOf(assetIdentitySchema({}, true, []), 'parent_asset_id')).toEqual(dropdown([]));
  });

  it('withholds the fields an owning integration writes', () => {
    // Battery Notes names the appliance and keeps it named; a box over that value is
    // a Save its next pass undoes.
    const schema = assetIdentitySchema(
      { kind: 'virtual' },
      true,
      parents,
      new Set(['name', 'parts']),
    );
    expect(names(schema)).toEqual([
      'manufacturer',
      'model',
      'serial_number',
      'icon',
      'parent_asset_id',
      'area_id',
    ]);
  });

  it('drops the make/model row when the owner writes both, and keeps it when it writes one', () => {
    const both = assetIdentitySchema({ kind: 'virtual' }, true, parents, new Set(['manufacturer', 'model']));
    expect(both.filter((f) => f.type === 'grid').map((g) => names(g.schema))).toEqual([
      ['icon', 'parent_asset_id'],
    ]);
    const one = assetIdentitySchema({ kind: 'virtual' }, true, parents, new Set(['manufacturer']));
    expect(one.filter((f) => f.type === 'grid').map((g) => names(g.schema))).toEqual([
      ['model'],
      ['icon', 'parent_asset_id'],
    ]);
  });

  it('locks nothing when no owner is named', () => {
    expect(names(assetIdentitySchema({ kind: 'virtual' }, true, parents))).toContain('name');
  });
});

describe('structuredDetailsSchema', () => {
  it('is the appliance value, as a decimal number', () => {
    expect(structuredDetailsSchema()).toEqual([
      { name: 'cost', selector: { number: { min: 0, mode: 'box', step: 'any' } } },
    ]);
  });

  it('goes away when the appliance owner sets the value', () => {
    expect(structuredDetailsSchema(new Set(['cost']))).toEqual([]);
    // Another field being the owner's says nothing about this one.
    expect(names(structuredDetailsSchema(new Set(['name'])))).toEqual(['cost']);
  });
});

describe('dropLockedFields', () => {
  const grid = (...inner) => ({ name: '', type: 'grid', schema: inner });
  const text = (name) => ({ name, selector: TEXT });

  it('keeps every field when nothing is locked', () => {
    const fields = [text('a'), grid(text('b'), text('c'))];
    expect(dropLockedFields(fields, new Set())).toEqual(fields);
  });

  it('drops a named field and leaves its neighbours', () => {
    expect(names(dropLockedFields([text('a'), text('b')], new Set(['a'])))).toEqual(['b']);
  });

  it('reaches inside a grid', () => {
    const out = dropLockedFields([grid(text('a'), text('b'))], new Set(['b']));
    expect(out).toEqual([grid(text('a'))]);
  });

  it('drops a grid whose every field is locked, rather than painting an empty row', () => {
    expect(dropLockedFields([grid(text('a'), text('b'))], new Set(['a', 'b']))).toEqual([]);
  });

  it('leaves the fields it was handed untouched', () => {
    const fields = [grid(text('a'), text('b'))];
    dropLockedFields(fields, new Set(['a']));
    expect(names(fields)).toEqual(['a', 'b']);
  });
});

describe('sensorLive', () => {
  const hass = (states) => ({ states });

  it('reads the entity being picked right now, before the task is saved', () => {
    const h = hass({ 'sensor.hours': { state: '660', attributes: { unit_of_measurement: 'h' } } });
    expect(sensorLive(h, { sensor_entity_id: 'sensor.hours' })).toEqual({ reading: 660, unit: 'h' });
  });

  it('falls back to a saved task binding when the form has no flat value', () => {
    const h = hass({ 'sensor.km': { state: '48000', attributes: { unit_of_measurement: 'km' } } });
    expect(sensorLive(h, { sensor: { entity_id: 'sensor.km' } })).toEqual({
      reading: 48000,
      unit: 'km',
    });
    // The flat edit state wins while both are present — it is what is on screen.
    expect(
      sensorLive(hass({ 'sensor.a': { state: '1' }, 'sensor.b': { state: '2' } }), {
        sensor_entity_id: 'sensor.a',
        sensor: { entity_id: 'sensor.b' },
      }),
    ).toEqual({ reading: 1, unit: undefined });
  });

  it('reads an attribute when one is named, not the state', () => {
    const h = hass({
      'sensor.car': { state: '12', attributes: { odometer: 48000, unit_of_measurement: 'km' } },
    });
    expect(sensorLive(h, { sensor_entity_id: 'sensor.car', sensor_attribute: 'odometer' })).toEqual({
      reading: 48000,
      unit: 'km',
    });
    // A saved task's attribute counts the same way.
    expect(
      sensorLive(h, { sensor: { entity_id: 'sensor.car', attribute: 'odometer' } }),
    ).toEqual({ reading: 48000, unit: 'km' });
  });

  it('says nothing at all when there is no entity to read', () => {
    expect(sensorLive(hass({}), {})).toEqual({});
    expect(sensorLive(hass({}), { sensor_entity_id: '' })).toEqual({});
    // Named but unknown to Home Assistant — an entity that has not loaded yet.
    expect(sensorLive(hass({}), { sensor_entity_id: 'sensor.gone' })).toEqual({});
    expect(sensorLive(undefined, { sensor_entity_id: 'sensor.hours' })).toEqual({});
    // A hass that has not loaded its states yet is not a crash.
    expect(sensorLive({}, { sensor_entity_id: 'sensor.hours' })).toEqual({});
  });

  it('drops a reading it cannot make a number of, but keeps the unit', () => {
    const h = hass({
      'sensor.hours': { state: 'unavailable', attributes: { unit_of_measurement: 'h' } },
    });
    expect(sensorLive(h, { sensor_entity_id: 'sensor.hours' })).toEqual({
      reading: undefined,
      unit: 'h',
    });
    // An empty state is not zero.
    expect(sensorLive(hass({ 'sensor.x': { state: '' } }), { sensor_entity_id: 'sensor.x' })).toEqual(
      { reading: undefined, unit: undefined },
    );
    expect(
      sensorLive(hass({ 'sensor.x': { state: null } }), { sensor_entity_id: 'sensor.x' }),
    ).toEqual({ reading: undefined, unit: undefined });
    // Zero is a real reading.
    expect(sensorLive(hass({ 'sensor.x': { state: '0' } }), { sensor_entity_id: 'sensor.x' })).toEqual(
      { reading: 0, unit: undefined },
    );
  });
});

// A duplicate is the original's payload minus exactly three things — the record of
// what happened, the meter's anchor, and the tag binding. Every assertion below is a
// whole-object comparison rather than a key spot-check, because the interesting
// failure is "which field did the seed forget", and a spot-check only catches the
// fields somebody thought to name.
describe('duplicateTaskSeed — a copy of the rule, not of the record (#279)', () => {
  beforeEach(() => setLanguage('en'));

  const floating = {
    id: 't1',
    name: 'Water flowers',
    notes: 'Deep soak, not a sprinkle.',
    recurrence_type: 'floating',
    interval: 3,
    unit: 'days',
    device_id: 'dev1',
    area_id: 'area1',
    labels: ['lbl1', 'lbl2'],
    card_links: [{ asset_id: 'a1', entry_id: 'e1' }],
    completion_detail: 'required',
    enabled: true,
    created: '2026-01-01T00:00:00+00:00',
    last_completed: '2026-08-01T10:00:00+00:00',
    next_due: '2026-08-04T10:00:00+00:00',
    completions: [{ date: '2026-08-01T10:00:00+00:00' }],
    tag_id: 'tag-abc',
    require_tag_scan: true,
    task_chips: [{ label: 'Pawsistant' }],
  };

  const usageSensor = {
    id: 't2',
    name: 'Replace printer nozzle',
    recurrence_type: 'sensor',
    device_id: 'dev2',
    completion_detail: 'none',
    last_completed: '2026-06-01T00:00:00+00:00',
    sensor: {
      entity_id: 'sensor.printer_hours',
      mode: 'usage',
      target: 300,
      unit: 'h',
      baseline: 660,
      also_every: { interval: 6, unit: 'months' },
      combinator: 'any',
    },
  };

  it('drops the id, which is the whole mechanism', () => {
    // `_submitForm` routes an id-less task to `addTask`. Keep the id and Duplicate
    // silently becomes Save-over-the-original.
    expect(duplicateTaskSeed(floating).id).toBeUndefined();
  });

  it('names the copy after the original', () => {
    expect(duplicateTaskSeed(floating).name).toBe('Water flowers (copy)');
  });

  it('never carries the original last-completed date into the new task', () => {
    // The trap: `buildTaskPayload` emits `last_completed` *only* when `!task.id`,
    // which is never true on the edit path and always true here. Carried over, every
    // copy is born back-dated and the recurrence engine derives next_due from it.
    const seed = duplicateTaskSeed(floating);
    expect(seed.last_completed).toBeUndefined();
    expect(buildTaskPayload(seed)).not.toHaveProperty('last_completed');
    // And the field the form now reveals (it only renders for an id-less task)
    // starts blank rather than pre-filled with the original's date.
    expect(taskFormData(seed).last_completed).toBe('');
  });

  it('keeps the whole sensor binding except the meter baseline', () => {
    // The second trap. Inherit `baseline: 660` and the copy is instantly ~80% used
    // against a machine it has never metered; leaving it unset is what makes the
    // backend stamp the copy's own live reading.
    const seed = duplicateTaskSeed(usageSensor);
    expect(seed.sensor).toEqual({
      entity_id: 'sensor.printer_hours',
      mode: 'usage',
      target: 300,
      unit: 'h',
      also_every: { interval: 6, unit: 'months' },
      combinator: 'any',
    });
    expect(buildTaskPayload(seed).sensor).not.toHaveProperty('baseline');
    expect(taskFormData(seed).sensor_baseline).toBeUndefined();
  });

  it('omits the sensor key entirely for a task that has no binding', () => {
    // Not `sensor: undefined`. The seed is an allowlist, and a key that exists
    // holding nothing is how a "cleared this field" reading gets in later.
    expect('sensor' in duplicateTaskSeed(floating)).toBe(false);
    expect('sensor' in duplicateTaskSeed(usageSensor)).toBe(true);
  });

  it('does not reach through and strip the source task it copied', () => {
    // The binding is shallow-copied. Sharing the reference and deleting the key
    // would clear the baseline of the task still sitting in the panel's list.
    duplicateTaskSeed(usageSensor);
    expect(usageSensor.sensor.baseline).toBe(660);
  });

  it('leaves the tag behind — one sticker completes one task', () => {
    const payload = buildTaskPayload(duplicateTaskSeed(floating));
    expect(payload.tag_id).toBeNull();
    expect(payload.require_tag_scan).toBe(false);
  });

  it('drops identity, history and ownership', () => {
    const seed = duplicateTaskSeed({
      ...floating,
      source: { part: { asset_id: 'a1', part_id: 'p1', manual: true } },
      managed_by: { display_name: 'Pawsistant', config_entry_id: 'ce1' },
    });
    for (const key of [
      'id',
      'created',
      'completions',
      'next_due',
      'last_completed',
      'source',
      'managed_by',
      'task_chips',
      'tag_id',
      'require_tag_scan',
      'enabled',
    ]) {
      expect(seed, `a copy must not carry ${key}`).not.toHaveProperty(key);
    }
  });

  it('carries the consumable links as flat tokens, not as a source', () => {
    // `taskFormData` renders the picker from `source`, but `_submitForm` reads only
    // the flat keys. Seeding `source` would show links the save never applies.
    const linked = {
      ...floating,
      source: {
        parts: [
          { asset_id: 'a1', part_id: 'p1' },
          { asset_id: 'a1', part_id: 'p2', quantity: 2 },
        ],
      },
    };
    const seed = duplicateTaskSeed(linked);
    expect(seed.consumable_links).toEqual(['a1:p1', 'a1:p2']);
    expect(seed['consumable_qty:a1:p2']).toBe(2);
    expect(seed['consumable_qty:a1:p1']).toBeUndefined();
    expect(duplicateTaskSeed(floating).consumable_links).toEqual([]);
  });

  it('copies the label and card-link collections rather than sharing them', () => {
    const seed = duplicateTaskSeed(floating);
    expect(seed.labels).toEqual(['lbl1', 'lbl2']);
    expect(seed.card_links).toEqual(['a1:e1']);
    seed.labels.push('lbl3');
    expect(floating.labels).toEqual(['lbl1', 'lbl2']);
  });

  it.each([
    ['floating', floating],
    [
      'fixed',
      {
        id: 't3',
        name: 'Bins out',
        recurrence_type: 'fixed',
        interval: 1,
        freq: 'WEEKLY',
        anchor: '2026-03-02T18:00:00+00:00',
        last_completed: '2026-08-24T18:00:00+00:00',
      },
    ],
    [
      'one-off',
      {
        id: 't4',
        name: 'Register the warranty',
        recurrence_type: 'one-off',
        interval: 1,
        due: '2026-09-30T09:00:00+00:00',
        last_completed: '2026-09-30T09:05:00+00:00',
      },
    ],
    ['sensor', usageSensor],
  ])('a %s copy is the original payload minus exactly the dropped fields', (_kind, task) => {
    // The strongest assertion in the file: it says what a duplicate *is*, rather
    // than listing the keys somebody remembered to check.
    const sensor = task.sensor ? { ...task.sensor } : undefined;
    if (sensor) delete sensor.baseline;
    const expected = buildTaskPayload({
      ...task,
      id: undefined,
      name: `${task.name} (copy)`,
      last_completed: undefined,
      tag_id: null,
      require_tag_scan: false,
      ...(sensor ? { sensor } : {}),
    });
    expect(buildTaskPayload(duplicateTaskSeed(task))).toEqual(expected);
  });

  it("keeps a one-off's due date — a deadline is the rule, not the record", () => {
    const oneOff = {
      id: 't4',
      name: 'Register the warranty',
      recurrence_type: 'one-off',
      interval: 1,
      due: '2026-09-30T09:00:00+00:00',
    };
    // Without this, `taskFormData` would default an id-less task to *now* and
    // quietly move the deadline the user was duplicating.
    expect(buildTaskPayload(duplicateTaskSeed(oneOff)).due).toBe('2026-09-30T09:00:00.000Z');
  });

  it('defaults the capture mode rather than emitting undefined', () => {
    const bare = { id: 't5', name: 'Dust', recurrence_type: 'floating', interval: 1, unit: 'months' };
    expect(duplicateTaskSeed(bare).completion_detail).toBe('none');
    expect(duplicateTaskSeed(bare).notes).toBe('');
    expect(duplicateTaskSeed(bare).device_id).toBeNull();
    expect(duplicateTaskSeed(bare).area_id).toBeNull();
    expect(duplicateTaskSeed(bare).labels).toEqual([]);
    expect(duplicateTaskSeed(bare).card_links).toEqual([]);
  });
});

describe('companionOptions', () => {
  const connected = { domain: 'battery_notes', name: 'Battery Notes', status: 'connected' };
  const suggested = { domain: 'dog_glue', name: 'Dog Glue', status: 'suggested' };
  const owned = (integration, display_name) => ({
    id: integration,
    managed_by: { integration, display_name },
  });

  it('lists connected companions', () => {
    expect(companionOptions([connected], [])).toEqual([
      { value: 'battery_notes', label: 'Battery Notes' },
    ]);
  });

  it('leaves out a suggested companion, which owns no tasks', () => {
    // Offering one would be a filter that can only ever select nothing.
    expect(companionOptions([suggested], [])).toEqual([]);
  });

  it('includes an integration that owns tasks without registering', () => {
    // managed_by is the ownership contract; registering is only how a companion shows
    // up under Settings. Its tasks are filterable either way, so it must be pickable.
    expect(companionOptions([], [owned('printer_glue', 'Printer Glue')])).toEqual([
      { value: 'printer_glue', label: 'Printer Glue' },
    ]);
  });

  it('keeps a companion whose tasks are orphaned', () => {
    // Uninstalling a glue orphans its tasks rather than deleting them, so a saved
    // profile naming it must still render its name instead of a bare domain.
    expect(companionOptions([connected], [])).toHaveLength(1);
  });

  it('does not duplicate an integration that is both connected and owns tasks', () => {
    const out = companionOptions([connected], [owned('battery_notes', 'Batteries')]);
    expect(out).toHaveLength(1);
    // The registered name wins: it is the one shown under Settings → Companions,
    // while display_name is free text an owner sets per task.
    expect(out[0].label).toBe('Battery Notes');
  });

  it('falls back to the domain when a task carries no display name', () => {
    expect(companionOptions([], [owned('printer_glue', '')])).toEqual([
      { value: 'printer_glue', label: 'printer_glue' },
    ]);
  });

  it('ignores tasks nobody owns', () => {
    expect(companionOptions([], [{ id: 'x' }, { id: 'y', managed_by: null }])).toEqual([]);
  });

  it('sorts by label so the picker is stable', () => {
    const out = companionOptions(
      [
        { domain: 'zebra', name: 'Zebra', status: 'connected' },
        { domain: 'apple', name: 'Apple', status: 'connected' },
      ],
      [],
    );
    expect(out.map((o) => o.label)).toEqual(['Apple', 'Zebra']);
  });
});

describe('profileSchema companions fields', () => {
  const options = [{ value: 'battery_notes', label: 'Battery Notes' }];

  it('omits both fields when nothing can be filtered by', () => {
    // An install with no companions would otherwise show two empty pickers.
    const names = profileSchema([]).map((f) => f.name);
    expect(names).not.toContain('companions');
    expect(names).not.toContain('exclude_companions');
  });

  it('places each field beside its own kind', () => {
    const names = profileSchema(options).map((f) => f.name);
    expect(names.indexOf('companions')).toBe(names.indexOf('devices') + 1);
    expect(names.indexOf('exclude_companions')).toBe(names.indexOf('exclude_devices') + 1);
  });

  it('offers the given companions as a multi-select on both fields', () => {
    // Both have to be multi-select. A single-value exclude field would silently cap a
    // profile at excluding one integration.
    for (const name of ['companions', 'exclude_companions']) {
      const field = profileSchema(options).find((f) => f.name === name);
      expect(field.selector.select.multiple).toBe(true);
      expect(field.selector.select.options).toEqual(options);
    }
  });
});

// ── the part editor's two forms (issue #296) ─────────────────────────────────
// Typing into Stock used to rebuild the whole drawer the moment the part started
// tracking stock. The editor is now a fixed form plus a dependent one, so these pin
// what each holds, what decides the dependent one's shape, and how their events
// fold back into one part.

describe('partBaseSchema / partDependentSchema', () => {
  const consumable = { name: 'Anode rod', type: 'consumable' };

  it('keeps every gate — type, stock, reorder — in the base form, which never changes shape', () => {
    expect(names(partBaseSchema())).toEqual([
      'part_name',
      'part_number',
      'type',
      'vendor',
      'cost',
      'part_url',
      'notes',
      'stock',
      'reorder_at',
      'stock_unit',
      'part_area_id',
      'where',
    ]);
    // Whatever the part, the base form is the same list.
    expect(partBaseSchema()).toEqual(partBaseSchema());
  });

  it('puts only the revealed fields in the dependent form', () => {
    expect(names(partDependentSchema(consumable))).toEqual([]);
    expect(names(partDependentSchema({ ...consumable, stock: 2 }))).toEqual(['consume_quantity']);
    expect(names(partDependentSchema({ ...consumable, reorder_at: 1 }))).toEqual(['create_buy_task']);
    expect(names(partDependentSchema({ ...consumable, reorder_at: 1, create_buy_task: true }))).toEqual([
      'create_buy_task',
      'restock_quantity',
    ]);
    expect(names(partDependentSchema({ ...consumable, type: 'wear' }))).toEqual([
      'replace_interval',
      'replace_unit',
      'action',
      'last_replaced',
      'part_tag_id',
      'part_require_tag_scan',
    ]);
  });

  it('is what partSchema is the concatenation of', () => {
    const part = { ...consumable, type: 'wear', stock: 2, reorder_at: 1, create_buy_task: true };
    expect(partSchema(part)).toEqual([...partBaseSchema(), ...partDependentSchema(part)]);
  });
});

describe('partDependentKey', () => {
  const part = { name: 'Anode rod', type: 'consumable' };
  it('changes only when the dependent form would', () => {
    const key = partDependentKey(part);
    // Another digit in a tracked stock is not a change of shape.
    expect(partDependentKey({ ...part, stock: 2 })).toBe(partDependentKey({ ...part, stock: 25 }));
    expect(partDependentKey({ ...part, stock: 0 })).not.toBe(key);
    expect(partDependentKey({ ...part, reorder_at: 0 })).not.toBe(key);
    expect(partDependentKey({ ...part, type: 'wear' })).not.toBe(key);
    expect(partDependentKey({ ...part, reorder_at: 1, create_buy_task: true })).not.toBe(
      partDependentKey({ ...part, reorder_at: 1, create_buy_task: false }),
    );
    // Fields the dependent form does not gate on leave the key alone.
    expect(partDependentKey({ ...part, name: 'Other', vendor: 'x', notes: 'y' })).toBe(key);
  });
});

describe('partFormData', () => {
  it('seeds every field, defaulting the unit and the buy toggle', () => {
    expect(partFormData({ name: 'Anode rod', type: 'wear', stock: 2 })).toEqual({
      part_name: 'Anode rod',
      part_number: '',
      type: 'wear',
      vendor: '',
      cost: undefined,
      part_url: '',
      notes: '',
      stock_from: 'own',
      stock: 2,
      reorder_at: undefined,
      stock_unit: '',
      part_area_id: undefined,
      where: '',
      consume_quantity: undefined,
      create_buy_task: false,
      restock_quantity: undefined,
      replace_interval: undefined,
      replace_unit: 'months',
      action: 'replace',
      use_noun: '',
      use_task_name: '',
      // The backstop is 2 controls behind a switch: the switch reads whether the
      // stored object is there, the 2 fields read inside it.
      also_every_on: false,
      also_every_interval: 1,
      also_every_unit: 'months',
      last_replaced: undefined,
      part_tag_id: undefined,
      part_require_tag_scan: false,
    });
  });

  it('seeds a counted part from its own values', () => {
    expect(
      partFormData({
        name: 'DWR',
        type: 'wear',
        replace_interval: 25,
        replace_unit: 'uses',
        action: 'renew',
        use_noun: 'wear',
        use_task_name: 'Wear rain jacket',
        replace_also_every: { interval: 12, unit: 'months' },
      }),
    ).toMatchObject({
      replace_interval: 25,
      replace_unit: 'uses',
      action: 'renew',
      use_noun: 'wear',
      use_task_name: 'Wear rain jacket',
      also_every_on: true,
      also_every_interval: 12,
      also_every_unit: 'months',
    });
  });
});

describe('mergePartForm', () => {
  const prev = {
    id: 'p1',
    name: 'Descaler',
    type: 'consumable',
    stock: 750,
    reorder_at: 500,
    stock_unit: 'ml',
    consume_quantity: 250,
    file_name: 'receipt.pdf',
    file_content_type: 'application/pdf',
    file_size: 591,
  };

  it('only touches the fields the event carries', () => {
    // The base form's event says nothing about the dependent form's fields.
    const next = mergePartForm(prev, { part_name: 'Descaling solution', stock: 750, reorder_at: 500, stock_unit: 'ml' });
    expect(next.name).toBe('Descaling solution');
    expect(next.consume_quantity).toBe(250);
    expect(next.file_name).toBe('receipt.pdf');
    expect(next.id).toBe('p1');
  });

  it('reads an emptied box as unset', () => {
    const next = mergePartForm(prev, { stock: '' });
    expect(next.stock).toBeNull();
    // ...and drops what depended on it.
    expect(next.consume_quantity).toBeNull();
  });

  it('writes the area and the place, and clears them', () => {
    const placed = mergePartForm(prev, { part_area_id: 'garage', where: 'Shelf 2' });
    expect(placed).toMatchObject({ area_id: 'garage', where: 'Shelf 2' });
    expect(partFormData(placed)).toMatchObject({ part_area_id: 'garage', where: 'Shelf 2' });
    // An event that says nothing about the place keeps it.
    expect(mergePartForm(placed, { stock: 3 })).toMatchObject({
      area_id: 'garage',
      where: 'Shelf 2',
    });
    // ha-form sends undefined for an area that the user cleared.
    expect(mergePartForm(placed, { part_area_id: undefined, where: '' })).toMatchObject({
      area_id: null,
      where: '',
    });
  });

  it('drops a value whose gate has closed', () => {
    const buying = { ...prev, create_buy_task: true, restock_quantity: 4 };
    expect(mergePartForm(buying, { reorder_at: '' })).toMatchObject({
      reorder_at: null,
      create_buy_task: false,
      restock_quantity: null,
    });
    expect(mergePartForm(buying, { create_buy_task: false })).toMatchObject({
      create_buy_task: false,
      restock_quantity: null,
    });
  });

  it('keeps the replacement schedule only on a wear item', () => {
    const wear = { name: 'Anode', type: 'wear', replace_interval: 12, replace_unit: 'months', last_replaced: '2025-05-01' };
    expect(mergePartForm(wear, { type: 'consumable' })).toMatchObject({
      replace_interval: null,
      replace_unit: null,
      // A consumable keeps the date: the field is hidden, so nothing changed it.
      last_replaced: '2025-05-01',
    });
    // Clearing the interval clears the interval, and **keeps** the unit. It used to
    // clear both, which was invisible while every unit measured time (the field
    // re-seeds to "months") and became a dead control once `uses` existed: picking it
    // before typing a target discarded the choice, so the counting fields the unit
    // reveals never appeared. Storage is unaffected either way —
    // `assets._normalize_part` writes `replace_unit` only when an interval is set.
    expect(mergePartForm(wear, { replace_interval: '', replace_unit: 'months' })).toMatchObject({
      replace_interval: null,
      replace_unit: 'months',
    });
    expect(mergePartForm(wear, { last_replaced: '' }).last_replaced).toBeNull();
  });

  it('coerces the numbers and trims the text the old one-form handler did', () => {
    const next = mergePartForm(prev, {
      cost: '12.5',
      part_url: ' https://x.example ',
      stock_unit: ' ml ',
      restock_quantity: '3',
    });
    expect(next.cost).toBe(12.5);
    // Cents survive the string-to-number step with no rounding.
    expect(mergePartForm(prev, { cost: '3.99' }).cost).toBe(3.99);
    expect(next.url).toBe('https://x.example');
    expect(next.stock_unit).toBe('ml');
    // Not auto-buying, so the restock quantity has nothing to attach to.
    expect(next.restock_quantity).toBeNull();
  });
});

describe('partSummaryLine', () => {
  it('says the stock with its unit, flags it when low, and names the reorder point', () => {
    expect(partSummaryLine({ name: 'Descaler', type: 'consumable', stock: 750, reorder_at: 500, stock_unit: 'ml' })).toBe(
      'In stock: 750 ml · Reorder at 500 ml',
    );
    expect(partSummaryLine({ name: 'Anode', type: 'wear', stock: 2, reorder_at: 2 })).toBe(
      'Low stock: 2 · Reorder at 2',
    );
  });
  it('adds a wear item\'s interval, and says nothing for a part that tracks nothing', () => {
    expect(
      partSummaryLine({ name: 'Anode', type: 'wear', stock: 2, replace_interval: 12, replace_unit: 'months' }),
    ).toBe('In stock: 2 · Every 12 months');
    expect(partSummaryLine({ name: 'Valve', type: 'wear', replace_interval: 36, replace_unit: 'months' })).toBe(
      'Every 36 months',
    );
    expect(partSummaryLine({ name: 'Valve', type: 'consumable' })).toBe('');
    // An interval without a unit is not a schedule.
    expect(partSummaryLine({ name: 'Valve', type: 'wear', replace_interval: 36 })).toBe('');
  });
});

describe('partSummaryLine — the backstop clause', () => {
  it('reads the 2 limits as 2 clauses, because 1 alone is a different promise', () => {
    expect(
      partSummaryLine({
        name: 'DWR',
        type: 'wear',
        replace_interval: 25,
        replace_unit: 'uses',
        replace_also_every: { interval: 12, unit: 'months' },
      }),
    ).toBe('Every 25 uses · or every 12 months');
  });

  it('says only the interval for a time-measured part', () => {
    expect(
      partSummaryLine({
        name: 'Anode',
        type: 'wear',
        replace_interval: 12,
        replace_unit: 'months',
        replace_also_every: { interval: 6, unit: 'months' },
      }),
    ).toBe('Every 12 months');
  });
});

describe('partBackstopLabel', () => {
  const counted = (over = {}) => ({
    name: 'DWR',
    type: 'wear',
    replace_interval: 25,
    replace_unit: 'uses',
    ...over,
  });

  it('names the time backstop as its own clause', () => {
    expect(
      partBackstopLabel(counted({ replace_also_every: { interval: 12, unit: 'months' } })),
    ).toBe('or every 12 months');
  });

  it('says nothing for a counted part with no backstop', () => {
    expect(partBackstopLabel(counted())).toBe('');
    expect(partBackstopLabel(counted({ replace_also_every: null }))).toBe('');
  });

  // Switching a part back to months leaves the stored object behind, and the backend
  // clears it on the next write — so the row must stop saying it immediately, rather
  // than promising a limit that no longer applies.
  it('says nothing for a time-measured part carrying a stale backstop', () => {
    expect(
      partBackstopLabel(
        counted({
          replace_unit: 'months',
          replace_interval: 12,
          replace_also_every: { interval: 6, unit: 'months' },
        }),
      ),
    ).toBe('');
  });

  it('says nothing for a consumable', () => {
    expect(
      partBackstopLabel({
        name: 'Filter',
        type: 'consumable',
        replace_also_every: { interval: 6, unit: 'months' },
      }),
    ).toBe('');
  });
});

describe('metadataBaseSchema / metadataDependentSchema', () => {
  it('splits the type and label from the value control the type decides', () => {
    expect(names(metadataBaseSchema())).toEqual(['type', 'label']);
    expect(names(metadataDependentSchema({ type: 'text', label: '', value: '' }))).toEqual(['value']);
    expect(names(metadataDependentSchema({ type: 'date', label: '', value: '' }))).toEqual(['value', 'track']);
    const m = { type: 'date', label: 'Warranty', value: '' };
    expect(metadataSchema(m)).toEqual([...metadataBaseSchema(), ...metadataDependentSchema(m)]);
  });
});

// Absolute shapes, not only relative ones: a mutant that flips every comparison in
// `partDependentKey` keeps two parts *different* while lying about both.
describe('partDependentKey — the exact shape', () => {
  it('spells out each gate in order', () => {
    expect(partDependentKey({ name: 'x', type: 'consumable' })).toBe(
      'false,false,false,false,false,false,false',
    );
    expect(
      partDependentKey({
        name: 'x',
        type: 'wear',
        stock: 0,
        reorder_at: 0,
        create_buy_task: true,
        replace_unit: 'uses',
        replace_also_every: { interval: 12, unit: 'months' },
      }),
    ).toBe('true,true,false,true,true,true,true');
    expect(partDependentKey({ name: 'x', type: 'consumable', stock: 2 })).toBe(
      'false,true,false,false,false,false,false',
    );
    // Switching a wear item's unit to uses is what reveals the counting fields, so
    // the key has to move with it. Without the 6th gate the form kept the shape it
    // was built with and the new controls never appeared.
    expect(partDependentKey({ name: 'x', type: 'wear', replace_unit: 'months' })).toBe(
      'true,false,false,false,false,false,false',
    );
    expect(partDependentKey({ name: 'x', type: 'wear', replace_unit: 'uses' })).toBe(
      'true,false,false,false,false,true,false',
    );
  });
  it('offers nothing dependent for a part that tracks nothing', () => {
    expect(partDependentSchema({ name: 'x', type: 'consumable' })).toEqual([]);
  });
});

describe('partFormData — zeros and blanks survive the seeding', () => {
  it('keeps a zero quantity as zero, not as empty', () => {
    const data = partFormData({
      name: '',
      type: 'consumable',
      cost: 0,
      stock: 0,
      reorder_at: 0,
      consume_quantity: 0,
      restock_quantity: 0,
      replace_interval: 0,
    });
    expect(data).toMatchObject({
      part_name: '',
      cost: 0,
      stock: 0,
      reorder_at: 0,
      consume_quantity: 0,
      restock_quantity: 0,
      replace_interval: 0,
    });
  });
  it('defaults a part with nothing set', () => {
    expect(partFormData({})).toEqual({
      part_name: '',
      part_number: '',
      type: 'consumable',
      vendor: '',
      cost: undefined,
      part_url: '',
      notes: '',
      stock_from: 'own',
      stock: undefined,
      reorder_at: undefined,
      stock_unit: '',
      part_area_id: undefined,
      where: '',
      consume_quantity: undefined,
      create_buy_task: false,
      restock_quantity: undefined,
      replace_interval: undefined,
      replace_unit: 'months',
      action: 'replace',
      use_noun: '',
      use_task_name: '',
      also_every_on: false,
      also_every_interval: 1,
      also_every_unit: 'months',
      last_replaced: undefined,
      part_tag_id: undefined,
      part_require_tag_scan: false,
    });
  });
});

describe('mergePartForm — every field is guarded by its own key', () => {
  const full = {
    id: 'p1',
    name: 'Anode rod',
    part_number: 'AR-1',
    type: 'wear',
    vendor: 'Home Depot',
    cost: 35,
    url: 'https://x.example',
    notes: 'Torque to 40 Nm',
    stock: 2,
    reorder_at: 1,
    stock_unit: 'pcs',
    consume_quantity: 1,
    create_buy_task: true,
    restock_quantity: 2,
    replace_interval: 12,
    replace_unit: 'months',
    last_replaced: '2025-05-01',
    tag_id: 'anode-tag',
    require_tag_scan: true,
    file_name: 'r.pdf',
  };

  it('changes nothing when the event carries nothing', () => {
    expect(mergePartForm(full, {})).toEqual(full);
  });

  it('reads a present-but-null text field as empty, and a null number as unset', () => {
    const next = mergePartForm(full, {
      part_name: null,
      part_number: null,
      vendor: null,
      part_url: null,
      notes: null,
      stock_unit: null,
      cost: null,
      type: null,
      replace_unit: undefined,
      last_replaced: '2026-01-02',
    });
    expect(next).toMatchObject({
      name: '',
      part_number: '',
      vendor: '',
      url: '',
      notes: '',
      stock_unit: '',
      cost: null,
      type: 'consumable',
      last_replaced: '2026-01-02',
    });
    // A consumable has no schedule, whatever the unit event said.
    expect(next.replace_interval).toBeNull();
    expect(next.replace_unit).toBeNull();
  });

  it('carries each field it is given, one at a time', () => {
    const cases = [
      ['part_name', 'Rod', 'name', 'Rod'],
      ['part_number', 'AR-2', 'part_number', 'AR-2'],
      ['vendor', 'Amazon', 'vendor', 'Amazon'],
      ['cost', '40', 'cost', 40],
      ['part_url', ' https://y.example ', 'url', 'https://y.example'],
      ['notes', 'n', 'notes', 'n'],
      ['stock', '3', 'stock', 3],
      ['reorder_at', '2', 'reorder_at', 2],
      ['stock_unit', ' ml ', 'stock_unit', 'ml'],
      ['consume_quantity', '0.5', 'consume_quantity', 0.5],
      ['restock_quantity', '4', 'restock_quantity', 4],
      ['replace_interval', '6', 'replace_interval', 6],
      ['replace_unit', 'weeks', 'replace_unit', 'weeks'],
      ['last_replaced', '2026-02-03', 'last_replaced', '2026-02-03'],
      ['part_tag_id', ' anode-tag-2 ', 'tag_id', 'anode-tag-2'],
      ['part_require_tag_scan', false, 'require_tag_scan', false],
    ];
    for (const [key, given, field, expected] of cases) {
      const next = mergePartForm(full, { [key]: given });
      expect(next[field], key).toEqual(expected);
      // …and only that field moved.
      const rest = { ...next };
      delete rest[field];
      const before = { ...full };
      delete before[field];
      expect(rest, `${key} must touch nothing else`).toEqual(before);
    }
    expect(mergePartForm(full, { create_buy_task: false })).toMatchObject({
      create_buy_task: false,
      restock_quantity: null,
    });
  });
});

// The guard the task page asks before it draws Edit. A companion declares what it owns
// through `managed_by.locked_fields`, and every section above drops those fields — so a
// companion that claims the whole task leaves a form with nothing in it.
describe('taskFormIsEmpty', () => {
  const TRIGGERED_FIELDS = [
    'name',
    'notes',
    'device_id',
    'area_id',
    'tag_id',
    'require_tag_scan',
    'labels',
    'card_links',
  ];

  const managed = (lockedFields) => ({
    id: 't1',
    name: 'Replace battery: Thermostat',
    recurrence_type: 'triggered',
    managed_by: { integration: 'x', display_name: 'X', locked_fields: lockedFields },
  });

  it('is true only when the companion claims every field the kind offers', () => {
    expect(taskFormIsEmpty(managed(TRIGGERED_FIELDS), [], [], [])).toBe(true);
  });

  it('is false while one field is left unclaimed', () => {
    // Drop each field in turn: any single survivor is a form worth opening, so the
    // guard must not fire. This is what stops the predicate degrading into "is this
    // task managed at all".
    //
    // `card_links` is excluded because it is conditional — with no documents on offer
    // the form omits it whether it is locked or not, so unlocking it here changes
    // nothing. The picker case below covers it with a document present.
    const unconditional = TRIGGERED_FIELDS.filter((f) => f !== 'card_links');
    for (const kept of unconditional) {
      const locked = TRIGGERED_FIELDS.filter((f) => f !== kept);
      expect(taskFormIsEmpty(managed(locked), [], [], []), `${kept} left editable`).toBe(false);
    }
  });

  it('is false for the shape a glue actually ships', () => {
    // Battery Notes and Pawsistant claim what they write, not everything, so their
    // tasks keep an edit form and the guard never fires for them.
    expect(
      taskFormIsEmpty(managed(['name', 'notes', 'device_id', 'recurrence_type']), [], [], []),
    ).toBe(false);
  });

  it('is false for a task nobody manages', () => {
    expect(taskFormIsEmpty({ id: 't1', recurrence_type: 'triggered' }, [], [], [])).toBe(false);
    expect(
      taskFormIsEmpty({ id: 't1', recurrence_type: 'floating', interval: 3 }, [], [], []),
    ).toBe(false);
  });

  it('is false when only some sections are empty', () => {
    // A triggered task has 2 sections. Empty just the first: `every` must see the
    // second still has fields. `some` in its place would call this empty.
    const sections = taskSchemaSections(managed(['name', 'notes']));
    expect(sections.filter((s) => !s.fields.length).length).toBeGreaterThan(0);
    expect(sections.filter((s) => s.fields.length).length).toBeGreaterThan(0);
    expect(taskFormIsEmpty(managed(['name', 'notes']), [], [], [])).toBe(false);
  });

  it('counts the pickers that only appear when there is something to pick', () => {
    // `card_links` is offered only when the appliance has documents. A task that locks
    // everything else still has a form when one is on offer, so the guard has to be
    // asked with the same lists the form is built from.
    const locked = TRIGGERED_FIELDS.filter((f) => f !== 'card_links');
    const links = [{ value: 'a1:d1', label: 'Manual' }];
    expect(taskFormIsEmpty(managed(locked), [], links, [])).toBe(false);
    expect(taskFormIsEmpty(managed(locked), [], [], [])).toBe(true);
  });
});

describe('a locked sensor binding', () => {
  const sensorTask = (locked) => ({
    id: 't1',
    recurrence_type: 'sensor',
    sensor: { entity_id: 'binary_sensor.leak', mode: 'state', state: 'on' },
    managed_by: { integration: 'home_keeper', locked_fields: locked },
  });

  it('offers none of the binding when `sensor` is locked', () => {
    const got = names(taskSchema(sensorTask(['sensor'])));
    expect(got.filter((n) => n.startsWith('sensor_'))).toEqual([]);
    expect(got).toContain('labels');
  });

  it('still offers the binding when it is not locked', () => {
    expect(names(taskSchema(sensorTask([])))).toContain('sensor_entity_id');
  });

  it('leaves only what a declarative companion task can change', () => {
    const got = names(
      taskSchema(sensorTask(['name', 'recurrence_type', 'device_id', 'area_id', 'sensor'])),
    );
    expect(got).toEqual([
      'notes',
      'tag_id',
      'require_tag_scan',
      'labels',
      'completion_detail',
      'snooze_hours',
    ]);
  });
});

describe('buildTaskPayload and locked fields', () => {
  const edit = (locked) => ({
    id: 't1',
    name: 'Kitchen leak',
    notes: 'Valve is under the sink',
    recurrence_type: 'sensor',
    sensor_entity_id: 'binary_sensor.leak',
    sensor_mode: 'template',
    sensor_template: '{{ true }}',
    device_id: 'd1',
    area_id: 'kitchen',
    labels: ['leak'],
    managed_by: { integration: 'home_keeper', locked_fields: locked },
  });

  it('leaves out every locked field', () => {
    const payload = buildTaskPayload(
      edit(['name', 'recurrence_type', 'device_id', 'area_id', 'sensor', 'notes']),
    );
    for (const field of ['name', 'recurrence_type', 'device_id', 'area_id', 'sensor', 'notes']) {
      expect(payload, `${field} is locked`).not.toHaveProperty(field);
    }
    expect(payload.labels).toEqual(['leak']);
  });

  it('keeps a field that is not locked', () => {
    const payload = buildTaskPayload(edit(['sensor']));
    expect(payload.notes).toBe('Valve is under the sink');
    expect(payload.area_id).toBe('kitchen');
    expect(payload).not.toHaveProperty('sensor');
  });

  it('sends everything for a task nobody manages', () => {
    const payload = buildTaskPayload({ ...edit([]), managed_by: undefined });
    expect(payload.sensor.entity_id).toBe('binary_sensor.leak');
    expect(payload.name).toBe('Kitchen leak');
  });
});

describe('companionOptions for Home Keeper sources', () => {
  const declarative = (specId, name = 'Leak sensors') => ({
    id: `d-${specId}`,
    managed_by: { integration: 'home_keeper', display_name: name },
    source: { declarative_companion: { spec_id: specId } },
  });
  const problem = {
    id: 'p1',
    managed_by: { integration: 'home_keeper', display_name: 'Home Keeper' },
    source: { problem_sensor: { entity_id: 'binary_sensor.nas_problem' } },
  };
  const spec = (id, name) => ({ id, name });

  it('gives the Home Keeper domain a fixed label, not the first task name', () => {
    expect(companionOptions([], [declarative('leak', 'Device Pulse')])).toContainEqual({
      value: 'home_keeper',
      label: 'All Home Keeper tasks',
    });
  });

  it('lists each declarative companion by name, before it has made a task', () => {
    const got = companionOptions([], [], [spec('leak', 'Leak sensors'), spec('pulse', 'Pulse')]);
    expect(got).toEqual([
      { value: 'home_keeper:declarative:leak', label: 'Leak sensors (declarative companion)' },
      { value: 'home_keeper:declarative:pulse', label: 'Pulse (declarative companion)' },
    ]);
  });

  it('lists the problem sensors once a synced one exists', () => {
    expect(companionOptions([], [problem])).toEqual([
      { value: 'home_keeper', label: 'All Home Keeper tasks' },
      { value: 'home_keeper:problem_sensors', label: 'Problem sensors' },
    ]);
    expect(companionOptions([], [declarative('leak')]).map((o) => o.value)).not.toContain(
      'home_keeper:problem_sensors',
    );
  });

  it('names a declarative companion deleted since the profile was saved', () => {
    const got = companionOptions([], [], [], ['home_keeper:declarative:gone']);
    expect(got).toEqual([
      { value: 'home_keeper:declarative:gone', label: 'Deleted declarative companion' },
    ]);
  });

  it('shows another saved value no source covers as itself', () => {
    expect(companionOptions([], [], [], ['old_glue'])).toEqual([
      { value: 'old_glue', label: 'old_glue' },
    ]);
  });

  it('adds nothing for a saved value an entry already covers', () => {
    const got = companionOptions([], [], [spec('leak', 'Leak sensors')], [
      'home_keeper:declarative:leak',
    ]);
    expect(got).toEqual([
      { value: 'home_keeper:declarative:leak', label: 'Leak sensors (declarative companion)' },
    ]);
  });

  it('sorts every entry by label', () => {
    const connected = { domain: 'battery_notes', name: 'Battery Notes', status: 'connected' };
    const got = companionOptions([connected], [problem], [spec('leak', 'Leak sensors')]);
    expect(got.map((o) => o.label)).toEqual([
      'All Home Keeper tasks',
      'Battery Notes',
      'Leak sensors (declarative companion)',
      'Problem sensors',
    ]);
  });
});

describe('task snooze length', () => {
  beforeEach(() => setLanguage('en'));

  it('offers the usual length, then each fixed preset valued in hours', () => {
    expect(snoozeHoursOptions()).toEqual([
      { value: '', label: 'Usual length' },
      { value: '1', label: '1 hour' },
      { value: '4', label: '4 hours' },
      { value: '24', label: '1 day' },
      { value: '168', label: '1 week' },
      { value: '720', label: '1 month' },
    ]);
  });

  it('adds a choice for a stored length no preset has, so a save keeps it', () => {
    const options = snoozeHoursOptions(3);
    expect(options).toHaveLength(7);
    expect(options[6]).toEqual({ value: '3', label: '3 hours' });
    expect(snoozeHoursOptions('1')).toHaveLength(6);
    expect(snoozeHoursOptions(24)).toHaveLength(6);
  });

  it('reads a form value as whole hours or null', () => {
    expect(snoozeHoursFromForm('4')).toBe(4);
    expect(snoozeHoursFromForm(' 720 ')).toBe(720);
    expect(snoozeHoursFromForm(24)).toBe(24);
    for (const v of ['', '0', '-3', '1.5', 'soon', 0, 1.5, null, undefined]) {
      expect(snoozeHoursFromForm(v)).toBeNull();
    }
  });

  it('seeds the select from the stored length', () => {
    expect(taskFormData({ name: 'T', recurrence_type: 'floating', snooze_hours: 1 }).snooze_hours).toBe('1');
    expect(taskFormData({ name: 'T', recurrence_type: 'floating' }).snooze_hours).toBe('');
  });

  it('sends the chosen length, and null to clear it', () => {
    const base = { name: 'T', recurrence_type: 'floating' };
    expect(buildTaskPayload({ ...base, snooze_hours: '4' }).snooze_hours).toBe(4);
    expect(buildTaskPayload({ ...base, snooze_hours: 720 }).snooze_hours).toBe(720);
    expect(buildTaskPayload({ ...base, snooze_hours: '' }).snooze_hours).toBeNull();
    expect(buildTaskPayload(base).snooze_hours).toBeNull();
    // A triggered task shows no field, and a save sends its stored length back.
    expect(
      buildTaskPayload({ name: 'T', recurrence_type: 'triggered', snooze_hours: 3 }).snooze_hours,
    ).toBe(3);
  });

  it('is left out of the form when the managing integration locks it', () => {
    const locked = { name: 'T', recurrence_type: 'floating', managed_by: { locked_fields: ['snooze_hours'] } };
    expect(names(taskSchema(locked))).not.toContain('snooze_hours');
  });

  it('carries the length into a duplicate', () => {
    const seed = duplicateTaskSeed({ id: 'a', name: 'T', recurrence_type: 'floating', snooze_hours: 1 });
    expect(seed.snooze_hours).toBe(1);
    expect(duplicateTaskSeed({ id: 'a', name: 'T', recurrence_type: 'floating' }).snooze_hours).toBeNull();
  });
});

describe('task form payload: low findings', () => {
  const field = (task, name) => taskSchema(task).find((f) => f.name === name);

  it('F02-1: a new one-off never sends a hidden last-completed value', () => {
    const task = {
      name: 'Register the warranty',
      recurrence_type: 'one-off',
      due: '2026-10-07 09:00:00',
      last_completed: '2026-09-23 09:00:00',
    };
    expect(names(taskSchema(task))).not.toContain('last_completed');
    expect(buildTaskPayload(task)).not.toHaveProperty('last_completed');
    // The types that show the field still send it.
    const floating = { ...task, recurrence_type: 'floating', interval: 1, unit: 'weeks' };
    expect(buildTaskPayload(floating).last_completed).toMatch(/^2026-09-23T/);
  });

  const usage = {
    id: 't1',
    name: 'Clean the plug',
    recurrence_type: 'sensor',
    sensor: { entity_id: 'sensor.plug_1_energy', mode: 'usage', target: 50, baseline: 12.3 },
  };
  const edit = (patch) => {
    const t = { ...usage, ...patch };
    return { ...t, ...taskFormData(t), ...patch };
  };

  it('F02-3: an edit omits the stored baseline, so a new entity re-baselines', () => {
    const swapped = edit({ sensor_entity_id: 'sensor.plug_2_energy' });
    expect(swapped.sensor_baseline).toBe(12.3);
    expect(buildTaskPayload(swapped).sensor).toEqual({
      entity_id: 'sensor.plug_2_energy',
      mode: 'usage',
      target: 50,
    });
    // An unchanged box is omitted too, so a completion that re-stamped the baseline
    // while the form was open is not reverted.
    expect(buildTaskPayload(edit({}))).not.toHaveProperty('sensor.baseline');
  });

  it('F02-3: a baseline the user changed, or a new task, still sends it', () => {
    expect(buildTaskPayload(edit({ sensor_baseline: 0 })).sensor.baseline).toBe(0);
    expect(buildTaskPayload(edit({ sensor_baseline: 99.5 })).sensor.baseline).toBe(99.5);
    const created = { ...usage, id: undefined, sensor_baseline: 12.3 };
    expect(buildTaskPayload(created).sensor.baseline).toBe(12.3);
    // A blank or cleared box sends no baseline, on create and on edit.
    const bare = { ...usage, id: undefined, sensor: { ...usage.sensor, baseline: undefined } };
    expect(buildTaskPayload({ ...bare, sensor_baseline: null }).sensor).not.toHaveProperty(
      'baseline',
    );
    expect(buildTaskPayload({ ...bare, sensor_baseline: '' }).sensor).not.toHaveProperty(
      'baseline',
    );
    // A task changed to sensor on edit has no stored binding yet.
    const converted = {
      id: 't9',
      name: 'Converted',
      recurrence_type: 'sensor',
      sensor_entity_id: 'sensor.plug_1_energy',
      sensor_mode: 'usage',
      sensor_target: 5,
      sensor_baseline: 3,
    };
    expect(buildTaskPayload(converted).sensor.baseline).toBe(3);
  });

  it('F02-4: a copy of a seasonal task keeps its season', () => {
    const windows = [
      { start: '04-01', end: '10-31' },
      { start: '12-01', end: '12-24' },
    ];
    const task = {
      id: 't2',
      name: 'Mow lawn',
      recurrence_type: 'floating',
      interval: 1,
      unit: 'weeks',
      active_season: windows,
    };
    const seed = duplicateTaskSeed(task);
    expect(seed.active_season).toEqual(windows);
    expect(seed.active_season[0]).not.toBe(windows[0]);
    expect(buildTaskPayload(seed).active_season).toEqual(windows);
    // A task with no season gives a copy with no season.
    const plain = duplicateTaskSeed({ ...task, active_season: null });
    expect(plain.active_season).toEqual([]);
    expect(buildTaskPayload(plain).active_season).toBeNull();
  });

  const many = (n) =>
    Array.from({ length: n }, (_, i) => ({
      start: `${String(i + 1).padStart(2, '0')}-01`,
      end: `${String(i + 1).padStart(2, '0')}-10`,
    }));
  const vent = {
    id: 't3',
    name: 'Vent',
    recurrence_type: 'floating',
    interval: 1,
    unit: 'days',
    active_season: many(MAX_SEASON_WINDOWS + 2),
  };

  it('F02-5: a save that does not touch the season keeps windows past the cap', () => {
    const state = { ...vent, ...taskFormData(vent), name: 'Vent the room' };
    expect(state.season_count).toBe(MAX_SEASON_WINDOWS);
    expect(buildTaskPayload(state)).not.toHaveProperty('active_season');
  });

  it('F02-5: an edit to a window, or a list at the cap, still sends the list', () => {
    const changed = { ...vent, ...taskFormData(vent), season_1_end_day: 20 };
    const sent = buildTaskPayload(changed).active_season;
    expect(sent).toHaveLength(MAX_SEASON_WINDOWS);
    expect(sent[0]).toEqual({ start: '01-01', end: '01-20' });
    const lastChanged = { ...vent, ...taskFormData(vent), season_6_end_day: 20 };
    expect(buildTaskPayload(lastChanged).active_season[5]).toEqual({
      start: '06-01',
      end: '06-20',
    });
    const atCap = { ...vent, active_season: many(MAX_SEASON_WINDOWS) };
    expect(buildTaskPayload({ ...atCap, ...taskFormData(atCap) }).active_season).toEqual(
      many(MAX_SEASON_WINDOWS),
    );
  });

  it('F02-7: threshold value and usage target accept a decimal', () => {
    const threshold = { recurrence_type: 'sensor', sensor_mode: 'threshold' };
    expect(field(threshold, 'sensor_value')).toEqual({
      name: 'sensor_value',
      required: true,
      selector: { number: { mode: 'box', step: 'any' } },
    });
    const target = field({ recurrence_type: 'sensor', sensor_mode: 'usage' }, 'sensor_target');
    expect(target.selector.number.step).toBe('any');
    expect(target.selector.number.min).toBe(0);
  });

  it('F02-8: a new fixed task defaults its first occurrence, and a blank one sends now', () => {
    const before = Date.now();
    expect(taskFormData({ recurrence_type: 'fixed' }).anchor).not.toBe('');
    expect(taskFormData({ id: 't', recurrence_type: 'fixed' }).anchor).toBe('');
    const payload = buildTaskPayload({
      name: 'Bins out',
      recurrence_type: 'fixed',
      interval: 1,
      freq: 'WEEKLY',
      anchor: '',
    });
    expect(Date.parse(payload.anchor)).toBeGreaterThanOrEqual(before - 1000);
    expect(Date.parse(payload.anchor)).toBeLessThanOrEqual(Date.now() + 1000);
    // A filled box is sent as it is.
    expect(
      buildTaskPayload({ recurrence_type: 'fixed', anchor: '2026-03-02 18:00:00' }).anchor,
    ).toMatch(/^2026-03-02T/);
  });
});

describe('the consumable list on the task form (#493)', () => {
  const consumables = [
    { value: 'a:p1', label: 'Sediment filter' },
    { value: 'a:p2', label: 'Carbon filter' },
  ];
  const base = { recurrence_type: 'floating', interval: 6, unit: 'months' };
  const list = (task, opts = consumables) => taskSchema(task, opts);

  it('offers a multi-select of the consumables and no amount field before a pick', () => {
    const fields = list(base);
    const picker = fields.find((f) => f.name === 'consumable_links');
    expect(picker.selector.select.multiple).toBe(true);
    expect(picker.selector.select.options).toEqual(consumables);
    expect(names(fields).some((n) => n.startsWith('consumable_qty:'))).toBe(false);
  });

  it('adds 1 amount field for each chosen part, in the picked order, with its name', () => {
    const fields = list({ ...base, consumable_links: ['a:p2', 'a:p1'] });
    const amounts = fields.filter((f) => f.name.startsWith('consumable_qty:'));
    expect(amounts.map((f) => f.name)).toEqual(['consumable_qty:a:p2', 'consumable_qty:a:p1']);
    expect(amounts.map((f) => f.label)).toEqual([
      'Carbon filter: takes per completion',
      'Sediment filter: takes per completion',
    ]);
    expect(amounts[0].selector.number.min).toBeGreaterThan(0);
    // The amount fields follow the picker directly.
    const at = names(fields).indexOf('consumable_links');
    expect(names(fields).slice(at + 1, at + 3)).toEqual(amounts.map((f) => f.name));
  });

  it('gives no amount field to a link the picker does not list', () => {
    const fields = list({ ...base, consumable_links: ['other:p9', 'a:p1'] });
    expect(names(fields).filter((n) => n.startsWith('consumable_qty:'))).toEqual([
      'consumable_qty:a:p1',
    ]);
  });

  it('hides the whole list with no consumables, or when an owner locks it', () => {
    expect(names(list(base, []))).not.toContain('consumable_links');
    const managed = {
      ...base,
      consumable_links: ['a:p1'],
      managed_by: { integration: 'x', locked_fields: ['consumable_link'] },
    };
    expect(names(list(managed)).some((n) => n.startsWith('consumable'))).toBe(false);
  });

  // The backend refuses a link on a buy reminder: completing one restocks its part,
  // so a draw on the same completion would undo the restock.
  it('offers no list on a buy reminder', () => {
    const buy = { ...base, source: { buy: { asset_id: 'a', part_id: 'p1' } } };
    expect(names(list(buy)).some((n) => n.startsWith('consumable'))).toBe(false);
  });

  it('seeds the form data from the stored links', () => {
    const data = taskFormData({
      ...base,
      source: { parts: [{ asset_id: 'a', part_id: 'p2', quantity: 2 }] },
    });
    expect(data.consumable_links).toEqual(['a:p2']);
    expect(data['consumable_qty:a:p2']).toBe(2);
  });

  it('changes the schema key when the chosen parts change', () => {
    expect(taskFormSchemaKey({ ...base, consumable_links: ['a:p1'] })).not.toBe(
      taskFormSchemaKey({ ...base, consumable_links: ['a:p1', 'a:p2'] }),
    );
    // An amount is a value, not a field: it does not re-render the form.
    expect(taskFormSchemaKey({ ...base, consumable_links: ['a:p1'], 'consumable_qty:a:p1': 2 })).toBe(
      taskFormSchemaKey({ ...base, consumable_links: ['a:p1'] }),
    );
  });
});
