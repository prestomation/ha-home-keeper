import { afterEach, beforeAll, describe, expect, it } from 'vitest';
import {
  BUILT_IN_ALL_TASKS_ID,
  findProfile,
  profileHasAnyTask,
  profileLabel,
} from '../src/card-filter.ts';
import { HomeKeeperCard, HomeKeeperCardEditor } from '../src/card.ts';
import {
  notificationProfileSchema,
  profileFormData,
  profileFormToProfile,
  profileSchema,
  schemaFieldNames,
} from '../src/forms.ts';
import { definePanelStubs, waitFor } from './panel-harness.js';

beforeAll(() => {
  definePanelStubs();
  customElements.define('home-keeper-card', HomeKeeperCard);
  customElements.define('home-keeper-card-editor', HomeKeeperCardEditor);
});

afterEach(() => {
  document.body.innerHTML = '';
  localStorage.clear();
});

const FILTER = {
  status: 'overdue',
  labels: [],
  areas: [],
  devices: [],
  companions: [],
  exclude_labels: [],
  exclude_areas: [],
  exclude_devices: [],
  exclude_companions: [],
  exclude_shopping: false,
  include_use_tasks: false,
};
const SYNC = { entity_id: '', two_way: true, vanish_as_completed: true };
const BUILT_IN = {
  id: 'home_keeper_all_tasks',
  name: 'All tasks',
  filter: { ...FILTER, status: 'all', include_use_tasks: true },
  sync: { entity_id: 'todo.home_keeper_tasks', two_way: true, vanish_as_completed: false },
};
const MINE = { id: 'p1', name: 'My chores', filter: FILTER, sync: SYNC };
const TWIN = { ...MINE, id: 'p2', name: 'All tasks' };

const YEAR = 365 * 86_400_000;
const TASKS = [
  { id: 'late', name: 'Late filter', enabled: true, recurrence_type: 'floating', next_due: '2020-01-01T00:00:00Z' },
  { id: 'far', name: 'Far roof', enabled: true, recurrence_type: 'floating', next_due: new Date(Date.now() + YEAR).toISOString() },
  { id: 'use', name: 'Run washer', enabled: true, recurrence_type: 'use', next_due: null },
  { id: 'idle', name: 'Idle sensor', enabled: true, recurrence_type: 'triggered', next_due: null },
];

/** The options round-trip as the backend does it: it keeps the user profiles, and it
 *  adds the built-in one to each answer. */
function makeHass({ profiles = [], notifications = [], tasks = [], listed = true } = {}) {
  const sent = [];
  let mine = profiles;
  let notes = notifications;
  const builtIn = listed
    ? BUILT_IN
    : { ...BUILT_IN, sync: { ...BUILT_IN.sync, entity_id: '' } };
  const answer = () => ({ profiles: [builtIn, ...mine], notifications: notes });
  const hass = {
    language: 'en',
    states: { 'todo.home_keeper_tasks': { attributes: { friendly_name: 'Home Keeper Tasks' } } },
    devices: {},
    callWS(msg) {
      switch (msg.type) {
        case 'home_keeper/get_tasks':
          return Promise.resolve({ tasks });
        case 'home_keeper/get_assets':
          return Promise.resolve({ assets: [] });
        case 'home_keeper/get_options':
          return Promise.resolve({
            options: answer(),
            notify_targets: ['mobile_app_phone'],
            own_todo_entities: ['todo.home_keeper_tasks'],
          });
        case 'home_keeper/set_options':
          sent.push(msg.options);
          if (msg.options.profiles) {
            mine = msg.options.profiles.filter((p) => p.id !== BUILT_IN.id);
          }
          if (msg.options.notifications) {
            notes = msg.options.notifications.map((n, i) => ({ ...n, id: n.id || `n${i}` }));
          }
          return Promise.resolve({ options: answer() });
        case 'home_keeper/get_companions':
          return Promise.resolve({ companions: [] });
        case 'frontend/get_user_data':
          return Promise.resolve({ value: msg.key === 'home_keeper_intro_dismissed' });
        default:
          return Promise.resolve({});
      }
    },
  };
  return { hass, sent };
}

async function mount(hass, path = '/settings', ready = '#hk-profiles .hk-item-card') {
  const panel = document.createElement('home-keeper-panel');
  panel.route = { prefix: '/home-keeper', path };
  document.body.appendChild(panel);
  panel.hass = hass;
  await waitFor(() => panel.shadowRoot?.querySelector(ready));
  return panel;
}

const rows = (panel) => [
  ...panel.shadowRoot.querySelectorAll('#hk-profiles .hk-item-card:not(.hk-sync-group)'),
];
const nameOf = (row) => row.querySelector('.hk-item-name').textContent;

describe('the built-in profile in the lists', () => {
  it('has the id of the backend', () => {
    expect(BUILT_IN_ALL_TASKS_ID).toBe('home_keeper_all_tasks');
  });

  it('shows its own name, and says which one is built in when a user profile has that name', () => {
    expect(profileLabel(BUILT_IN, [BUILT_IN, MINE])).toBe('All tasks');
    expect(profileLabel(BUILT_IN, [BUILT_IN, TWIN])).toBe('All tasks (built-in)');
    expect(profileLabel(TWIN, [BUILT_IN, TWIN])).toBe('All tasks');
    expect(profileLabel(MINE, [BUILT_IN, MINE])).toBe('My chores');
  });

  it('is found by id, and by name only when no user profile has the name', () => {
    expect(findProfile([BUILT_IN, TWIN], BUILT_IN.id)).toBe(BUILT_IN);
    expect(findProfile([BUILT_IN, TWIN], 'All tasks')).toBe(TWIN);
    expect(findProfile([BUILT_IN, MINE], 'All tasks')).toBe(BUILT_IN);
    expect(findProfile([BUILT_IN, MINE], 'p1')).toBe(MINE);
    expect(findProfile([BUILT_IN, MINE], 'gone')).toBeUndefined();
    // An id wins over a name, as in the backend.
    const named = { ...MINE, id: 'x', name: 'p1' };
    expect(findProfile([named, MINE], 'p1')).toBe(MINE);
  });

  it('is a choice of the notification picker', () => {
    const field = notificationProfileSchema([BUILT_IN, TWIN]).find((f) => f.name === 'profile_id');
    expect(field.selector.select.options).toEqual([
      { value: BUILT_IN.id, label: 'All tasks (built-in)' },
      { value: 'p2', label: 'All tasks' },
    ]);
  });
});

describe('Use tasks', () => {
  it('is a switch of the profile form that a save keeps', () => {
    expect(profileSchema().at(-1)).toEqual({ name: 'include_use_tasks', selector: { boolean: {} } });
    const on = { ...MINE, filter: { ...FILTER, include_use_tasks: true } };
    expect(profileFormData(on).include_use_tasks).toBe(true);
    expect(profileFormToProfile('p1', profileFormData(on)).filter.include_use_tasks).toBe(true);
    const old = { ...MINE, filter: { ...FILTER } };
    delete old.filter.include_use_tasks;
    expect(profileFormData(old).include_use_tasks).toBe(false);
    expect(profileFormToProfile('p1', profileFormData(old)).filter.include_use_tasks).toBe(false);
  });

  it('gives a notification no task to test, because a notification sends dated tasks', () => {
    const use = TASKS.filter((x) => x.id === 'use');
    expect(profileHasAnyTask(use, BUILT_IN.filter)).toBe(false);
    expect(profileHasAnyTask(TASKS, BUILT_IN.filter)).toBe(true);
  });
});

describe('Settings with the built-in profile', () => {
  it('shows it first with its list, and with no form and no Delete button', async () => {
    const { hass } = makeHass({ profiles: [MINE] });
    const panel = await mount(hass);
    const [first, second] = rows(panel);
    expect(nameOf(first)).toBe('All tasks');
    expect(first.querySelector('.hk-sync-chip').textContent).toBe('Home Keeper Tasks');
    expect(first.querySelector('ha-form')).toBeNull();
    expect(first.querySelector('.hk-item-actions')).toBeNull();
    expect(first.querySelector('.hk-item-body').textContent).toContain('use task');
    expect(first.querySelector('.hk-item-body').textContent).toContain('Home Keeper Tasks');
    expect(nameOf(second)).toBe('My chores');
    expect(second.querySelector('ha-form')).not.toBeNull();
    expect(second.querySelector('.hk-item-actions')).not.toBeNull();
  });

  it('opens and closes', async () => {
    const { hass } = makeHass();
    const [first] = rows(await mount(hass));
    const body = first.querySelector('.hk-item-body');
    expect(body.style.display).toBe('none');
    first.querySelector('.hk-item-header').click();
    expect(body.style.display).toBe('');
    first.querySelector('.hk-item-header').click();
    expect(body.style.display).toBe('none');
  });

  it('shows no list while the to-do entity is off', async () => {
    const { hass } = makeHass({ listed: false });
    const [first] = rows(await mount(hass));
    expect(first.querySelector('.hk-sync-chip')).toBeNull();
    expect(first.querySelector('.hk-item-body').textContent).not.toContain('To-do list');
  });

  it('starts a new notification on the first profile of the user', async () => {
    for (const [profiles, wanted] of [[[MINE], 'p1'], [[], BUILT_IN.id]]) {
      const { hass, sent } = makeHass({ profiles });
      const panel = await mount(hass);
      const add = panel.shadowRoot.querySelector('#hk-notify-add');
      expect(add.hasAttribute('disabled')).toBe(false);
      add.click();
      await waitFor(() => sent.length);
      expect(sent[0].notifications[0].profile_id).toBe(wanted);
      panel.remove();
    }
  });

  it('links a notification to its profile only when the profile can be edited', async () => {
    const note = (id, profile_id) => ({
      id, name: id, profile_id, targets: [], actions: [], snooze_hours: 24, style: 'walk',
      channel: '', urgency: 'normal', icon: '', color: '', auto: { overdue: false, due_soon: false },
    });
    const { hass } = makeHass({
      profiles: [MINE],
      notifications: [note('a', BUILT_IN.id), note('b', 'p1')],
    });
    const panel = await mount(hass);
    const [a, b] = panel.shadowRoot.querySelectorAll('.hk-notify-scope');
    expect(a.textContent).toContain('All tasks includes every scheduled task');
    expect(a.querySelector('button')).toBeNull();
    expect(b.querySelector('button')).not.toBeNull();
  });
});

describe('the Tasks tab with the built-in profile', () => {
  it('lists the dated tasks and the use tasks', async () => {
    const { hass } = makeHass({ tasks: TASKS });
    const panel = await mount(hass, '/tasks', '.hk-profile-select');
    const select = panel.shadowRoot.querySelector('.hk-profile-select');
    expect([...select.options].map((o) => o.textContent)).toEqual(['None', 'All tasks']);
    select.value = BUILT_IN.id;
    select.dispatchEvent(new Event('change'));
    await waitFor(() => !panel.shadowRoot.innerHTML.includes('Idle sensor'));
    for (const name of ['Late filter', 'Far roof', 'Run washer']) {
      expect(panel.shadowRoot.innerHTML).toContain(name);
    }
  });
});

describe('the fields of the card editor', () => {
  it('have a name, and a help text if the name does not say all', () => {
    const editor = new HomeKeeperCardEditor();
    editor.setConfig({ type: 'custom:home-keeper-card' });
    document.body.appendChild(editor);
    const form = editor.shadowRoot.querySelector('ha-form');
    const names = schemaFieldNames(form.schema);
    expect(names.length).toBeGreaterThan(20);
    for (const name of names) expect(form.computeLabel({ name })).not.toBe(name);
    expect(names.filter((name) => !form.computeHelper({ name }))).toEqual([
      'title',
      'sort',
      'group_by',
    ]);
    expect(form.computeLabel({ name: 'sort' })).toBe('Sort order');
    expect(form.computeHelper({ name: 'max_items' })).toContain('0 means no limit');
  });
});

describe('the card with the built-in profile', () => {
  it('offers it in the editor', async () => {
    const editor = new HomeKeeperCardEditor();
    editor.setConfig({ type: 'custom:home-keeper-card' });
    document.body.appendChild(editor);
    editor.hass = { callWS: async () => ({ profiles: [BUILT_IN, TWIN] }), language: 'en' };
    const options = () =>
      editor.shadowRoot
        .querySelector('ha-form')
        .schema.find((f) => f.name === 'profile').selector.select.options;
    await waitFor(() => options().length > 1);
    expect(options().slice(1)).toEqual([
      { value: BUILT_IN.id, label: 'All tasks (built-in)' },
      { value: 'p2', label: 'All tasks' },
    ]);
  });

  it('shows the profile of the user for a name that both have', async () => {
    const only = { ...TWIN, filter: { ...FILTER, status: 'overdue' } };
    const card = new HomeKeeperCard();
    card.setConfig({ type: 'custom:home-keeper-card', profile: 'All tasks' });
    document.body.appendChild(card);
    card.hass = {
      language: 'en',
      callWS: async (msg) =>
        msg.type === 'home_keeper/get_profiles'
          ? { profiles: [BUILT_IN, only] }
          : { tasks: TASKS, assets: [] },
    };
    await waitFor(() => card.shadowRoot?.querySelector('.hk-row'));
    expect(card.shadowRoot.innerHTML).toContain('Late filter');
    expect(card.shadowRoot.innerHTML).not.toContain('Run washer');
  });
});
