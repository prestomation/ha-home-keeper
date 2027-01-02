import { describe, expect, it } from 'vitest';
import { exclusionsSchema, moreFiltersSchema } from '../src/declarative-filters.ts';
import * as forms from '../src/forms.ts';
import { LOCALES } from '../src/locales/index.ts';

// Two fields of 1 form with the same name look like 1 field shown 2 times. English can
// have 2 words where another language has 1: "Appliance" and "Device" are both "Gerät".

const option = [{ value: 'a:p', label: 'Filter' }];
const task = (fields) =>
  forms.taskSchema({ consumable_links: ['a:p'], ...fields }, option, option, option);
const sensor = (mode) =>
  task({ recurrence_type: 'sensor', sensor_mode: mode, sensor_backstop_on: true });
const WEAR = {
  type: 'wear',
  stock: 1,
  reorder_at: 1,
  create_buy_task: true,
  replace_interval: 3,
};
/** A form whose schema is not exported: the names of its fields, in order. */
const fields = (...names) => names.map((name) => ({ name }));
const SETTINGS = 'settings.';
const NOTIFY = 'notify.';
const COMPANION = 'declarative.companions.field_';
/** The keys that the panel reads for a name that has no key in the group of its form. */
const OWN_KEY = {
  'notify.name': 'field.name',
  'notify.labels': 'field.labels',
  'notify.profile_id': 'notify.profile',
};

// Each form with all its fields open, and the prefix of the keys of its names.
const FORMS = {
  'floating task': ['field.', task({ recurrence_type: 'floating', season_on: true })],
  'fixed task': [
    'field.',
    task({
      recurrence_type: 'fixed',
      anchor: '2026-01-05T09:00:00',
      rrule: 'FREQ=MONTHLY',
    }),
  ],
  'one-off task': ['field.', task({ recurrence_type: 'one-off' })],
  'triggered task': ['field.', task({ recurrence_type: 'triggered' })],
  'usage task': ['field.', sensor('usage')],
  'threshold task': ['field.', sensor('threshold')],
  'state task': ['field.', sensor('state')],
  'availability task': ['field.', sensor('availability')],
  'template task': ['field.', sensor('template')],
  'new appliance': ['field.', forms.assetIdentitySchema({ kind: 'virtual' }, false, [])],
  'existing device': ['field.', forms.assetIdentitySchema({ kind: 'existing' }, false, [])],
  'appliance detail': ['field.', forms.metadataSchema({ type: 'date' })],
  'wear part': ['field.', forms.partSchema({ ...WEAR, replace_unit: 'months' }, option)],
  'counted part': [
    'field.',
    forms.partSchema({ ...WEAR, replace_unit: 'uses', replace_also_every: '6 months' }, option),
  ],
  'problem sensors': [SETTINGS, forms.problemSyncSchema()],
  'due date buttons': [SETTINGS, forms.skipSnoozeSchema()],
  general: [SETTINGS, [...forms.generalSchema(), ...forms.deviceEntitiesSchema()]],
  cost: [SETTINGS, forms.costSchema()],
  'due time': [SETTINGS, forms.dueTimeSchema('set_time')],
  'shopping list': [SETTINGS, forms.shoppingSchema([], 'todo.shop')],
  profile: [NOTIFY, forms.profileSchema([{ value: 'x', label: 'X' }])],
  'to-do list sync': ['todo_sync.', forms.profileSyncSchema()],
  notification: [NOTIFY, forms.notificationSchema([], [])],
  'document link': ['field.', fields('doc_name', 'doc_url')],
  completion: ['field.', fields('completedAt', 'note', 'cost', 'who', 'reading')],
  snooze: ['field.', fields('snoozePreset', 'snoozeAt')],
  skip: ['field.', fields('skipNote', 'skipWho', 'skipReading')],
  'companion source': [COMPANION, fields('name', 'description', 'enabled', 'integration', 'domain')],
  'companion trigger': [
    COMPANION,
    fields(
      'mode',
      'state',
      'comparison',
      'value',
      'target',
      'template',
      'for_seconds',
      'clear_on_recover',
      'attribute',
    ),
  ],
  'companion task': [COMPANION, fields('name_template', 'notes_template', 'labels')],
  'companion filters': [COMPANION, [...moreFiltersSchema(), ...exclusionsSchema()]],
};

/** The key of each name that *schema* shows. A name with a part in it is its own. */
function nameKeys(prefix, schema) {
  return forms
    .schemaFieldNames(schema)
    .filter((name) => !forms.isConsumableQtyField(name))
    .map((name) => {
      const key = prefix + name.replace(/^season_\d+_/, 'season_');
      return OWN_KEY[key] ?? key;
    });
}

describe.each(Object.keys(LOCALES))('the field names in %s', (locale) => {
  const words = { ...LOCALES.en, ...LOCALES[locale] };

  it.each(Object.entries(FORMS))('are different in the form: %s', (_form, [prefix, schema]) => {
    const keys = nameKeys(prefix, schema);
    expect(keys.length).toBeGreaterThan(0);
    expect(keys.filter((key) => !words[key])).toEqual([]);
    const byName = Map.groupBy(keys, (key) => words[key].toLowerCase());
    const same = [...byName].filter(([, group]) => group.length > 1);
    expect(same).toEqual([]);
  });
});
