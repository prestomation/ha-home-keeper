/**
 * The Settings tab: the rail and phone index that name every section, the autosaving
 * option cards, the Profiles and Notifications editors, and the Companions list.
 *
 * Three scaffolds carry the whole tab, and each exists once here rather than per
 * caller:
 *
 * - `settingsListSection` — the collapsible `ha-card` that Profiles and Notifications
 *   are both rendered into (header, count, remembered collapse, intro, body).
 * - `itemCard` — the collapsible row a single profile, a single notification, and a
 *   profile's sync group are all built from (header, chevron, remembered expansion,
 *   optional Delete).
 * - `persistOptionList` — the save both option lists run through (optimistic local
 *   write, `setOptions`, expand-the-new-one, toast, error toast), with the options key
 *   and the debounce key threaded through as one value.
 *
 * Every `ha-form` here is built by the panel's own `_makeForm`, which is what keeps
 * each one registered in `_liveHassEls` (see `panel-host.ts`). The four forms this
 * region needs label their fields from four different key spaces, so they pass their
 * own `computeLabel` — that is the whole reason `_makeForm` takes one.
 */

import { PANEL_VERSION } from 'panel-version';
import * as api from './api';
import { BUILT_IN_ALL_TASKS_ID, profileHasAnyTask, profileLabel } from './card-filter';
import { type Attempt, changesToSend, withChange } from './form-changes';
import {
  coerceCost,
  companionOptions,
  costSchema,
  costWindows,
  dueTimeSchema,
  deviceEntitiesSchema,
  generalSchema,
  notificationDeliverySchema,
  notificationProfileSchema,
  notificationTriggerSchema,
  notifyFormData,
  notifyFormToNotification,
  pickFormData,
  problemSyncExclusionsSchema,
  problemSyncToggleSchema,
  profileFormData,
  profileFormToProfile,
  profileSchema,
  profileScopeKey,
  profileSyncSchema,
  shoppingSchema,
  skipSnoozeFlags,
  skipSnoozeSchema,
  toProfileSync,
  type FormField,
  type HaFormElement,
} from './forms';
import { t, tlist, tn } from './i18n';
import {
  type ExportSource,
  type ReportRow,
  decodeText,
  exportInclude,
  exportSources,
  fileLimitMb,
  fileRoute,
  isPicked,
  otherProblems,
  importTotals,
  reportRows,
  reportVerdict,
} from './transfer-view';
import { declarativeSection, wireDeclarativeSection } from './panel-declarative';
import { confirmDestructive, openBlockedDialog } from './panel-dialogs';
import { indentGroup } from './panel-indent';
import type { PanelHost } from './panel-host';
import { normalizeLineStyle, previewLines, supportsDescription } from './shopping-preview';
import {
  COMPANIONS_DOCS_URL,
  DOCS_URL,
  NOTIFY_AUTOMATION_DOCS_URL,
  TRANSFER_DOCS_URL,
} from './panel-icons';
import type {
  Companion,
  HomeKeeperOptions,
  ImportProblem,
  ImportReport,
  Notification,
  NotifyRunOptions,
  PanelTabInfo,
  Profile,
  ProfileSync,
} from './types';
import {
  btnAttrs,
  escapeHTML,
  navigateTo,
  notifyRowChip,
  setBtnWeight,
  setDueTime,
  toast,
  writeQueue,
  type QueuedWrite,
  type SettingsSection,
} from './utils';

export function switchView(p: PanelHost, view: 'tasks' | 'appliances' | 'settings'): void {
  // Tapping the tab you are already on returns to its list when a detail page is
  // open — the standard "tab bar pops to root" gesture, and the only way back out of
  // a detail from the phone tab bar, whose Appliances tab is *already* the current
  // view while an appliance detail is showing. An open Settings section is the same
  // gesture: the tab pops back to the section index.
  if (p._view === view && !p._detail && !p._settingsSection) return;
  // Switching tabs is a lateral move, not a drill-in: replace so Back doesn't
  // retrace every tab toggle.
  // The Appliances tab opens in the mode that the user left it in.
  const parts = view === 'appliances' && p._assetMode === 'parts';
  p._navigate(parts ? { view, detail: null, parts } : { view, detail: null }, true);
}

/**
 * Every Settings section in display order, with the heading, the mark saying what
 * state it is in, and the line saying what it is set to.
 *
 * The anchor rail and the phone index are two renderings of this one list, so they
 * cannot come to disagree about what exists or what it says. Every label reuses the
 * heading its section already carries, so neither surface adds translated prose to
 * keep in sync with the cards it points at.
 */
export function settingsSectionList(p: PanelHost): {
  key: SettingsSection;
  card: string;
  label: string;
  mark: string;
  summary: string;
}[] {
  const opts = p._options;
  // The dot was the rail's only indicator and it said everything in hue: green for
  // on, amber for "configured but with nothing to deliver to". A screen reader got
  // an empty span, and so did anyone who cannot separate the two colors.
  const dot = (state: 'on' | 'warn' | 'off'): string =>
    state === 'off'
      ? ''
      : `<span class="hk-rail-dot ${state}" role="img" aria-label="${escapeHTML(
          t(state === 'warn' ? 'settings.state_warn' : 'settings.state_on'),
        )}" title="${escapeHTML(
          t(state === 'warn' ? 'settings.state_warn' : 'settings.state_on'),
        )}"></span>`;
  const count = (n: number): string =>
    n ? `<span class="hk-rail-count">${escapeHTML(String(n))}</span>` : '';
  // A declarative companion counts as a companion of its own: it is doing the job a
  // glue integration would, and the card lists it beside them.
  const companionsOn =
    p._companions.filter((c) => c.status === 'connected').length +
    p._declarativeCompanions.length;
  const sections: { key: SettingsSection; card: string; label: string; mark: string }[] = [
    { key: 'general', card: 'hk-settings-general', label: t('settings.general_heading'), mark: '' },
    {
      key: 'duetime',
      card: 'hk-settings-duetime',
      label: t('settings.duetime_heading'),
      mark: dot(setDueTime(opts) ? 'on' : 'off'),
    },
    {
      key: 'cost',
      card: 'hk-settings-cost',
      label: t('settings.cost_heading'),
      mark: dot(opts?.cost_summary_panel === false ? 'off' : 'on'),
    },
    {
      key: 'shopping',
      card: 'hk-settings-shopping',
      label: t('settings.shopping_heading'),
      mark: dot(opts?.shopping_list_entity ? 'on' : 'off'),
    },
    {
      key: 'problem',
      card: 'hk-settings',
      label: t('settings.heading'),
      mark: dot(opts?.sync_problem_sensors ? 'on' : 'off'),
    },
    {
      key: 'skipsnooze',
      card: 'hk-settings-skipsnooze',
      // Every switch defaults on, so the dot is green unless one has been turned
      // off — the state worth spotting from the rail is a *withdrawn* verb. All
      // three count, or the rail would report green on a card that is not.
      label: t('settings.skipsnooze_heading'),
      mark: dot(offeredVerbs(opts ?? {}).length === DEFER_VERBS.length ? 'on' : 'off'),
    },
    {
      key: 'profiles',
      card: 'hk-profiles',
      label: t('notify.profiles_heading'),
      mark: count(opts?.profiles?.length ?? 0),
    },
    {
      key: 'notifications',
      card: 'hk-notifications',
      label: t('notify.heading'),
      // Amber rather than green when notifications are configured but there is no
      // target to deliver them to — the one state that looks fine on the card and
      // silently does nothing. `persistent_notification` counts as a target.
      mark: p._notifyTargets.length ? count(opts?.notifications?.length ?? 0) : dot('warn'),
    },
    { key: 'companions', card: 'hk-companions', label: t('companions.heading'), mark: count(companionsOn) },
    { key: 'transfer', card: 'hk-transfer', label: t('transfer.heading'), mark: '' },
  ];
  // Every section says what it holds, not just how much. A bare "2" beside Profiles
  // is not enough to decide whether to open it, and those three sections are exactly
  // the ones whose state is least guessable from the heading. Naming what is inside
  // costs no new translated prose — the names are the user's own.
  const forSummary = (opts ?? {}) as HomeKeeperOptions;
  const names = (list: { name?: string }[] | undefined): string =>
    (list ?? [])
      .map((x) => x.name)
      .filter((n): n is string => !!n)
      .join(', ');
  const listed: Partial<Record<SettingsSection, string>> = {
    profiles: names(
      opts?.profiles?.map((x) => ({ name: profileLabel(x, opts?.profiles ?? []) })),
    ),
    notifications: names(opts?.notifications),
    companions: names([
      ...p._companions.filter((c) => c.status === 'connected'),
      ...p._declarativeCompanions,
    ]),
  };
  return sections.map((s) => ({
    ...s,
    summary: listed[s.key] || settingsSummary(p, s.card, forSummary),
  }));
}

/**
 * The Settings tab's anchor rail: every section, in order, with a dot or a count
 * saying what state it is in.
 *
 * Settings is one long page of cards, and the thing people actually want from it is
 * "is the mirror on, do I have notifications set up" — questions the rail answers
 * without scrolling. Clicking an entry opens that section's URL, which on a wide
 * screen scrolls its card into view.
 */
export function settingsRail(p: PanelHost): string {
  const entry = (s: { key: SettingsSection; card: string; label: string; mark: string }): string =>
    `<button class="hk-rail-link" data-rail="${escapeHTML(s.card)}" data-section="${escapeHTML(
      s.key,
    )}"${s.key === p._settingsSection ? ' aria-current="page"' : ''}>
         <span class="hk-rail-label">${escapeHTML(s.label)}</span>${s.mark}
       </button>`;
  return `
      <nav class="hk-settings-rail" aria-label="${escapeHTML(t('tab.settings'))}">
        ${settingsSectionList(p).map(entry).join('')}
        ${settingsFoot()}
      </nav>`;
}

/** The version and documentation link that close the Settings tab, on whichever of
 *  the rail or the phone index is the one showing. */
function settingsFoot(): string {
  return `
      <div class="hk-rail-foot">
        <span class="hk-rail-ver">v${escapeHTML(PANEL_VERSION)}</span>
        <a href="${DOCS_URL}" target="_blank" rel="noopener noreferrer">${escapeHTML(
          t('help.docsLink'),
        )}</a>
      </div>`;
}

/**
 * The Settings tab's section index — the phone's way in.
 *
 * A phone has no room for a rail beside six expanded sections, and no room for the
 * six sections either. So it gets the list first: every section as a row naming it,
 * what it is set to, and its mark, opening that section's own URL. It is rendered
 * at every width and hidden by CSS on a wide screen, so nothing here has to know
 * how big the viewport is.
 */
export function settingsIndex(p: PanelHost): string {
  const row = (s: {
    key: SettingsSection;
    label: string;
    mark: string;
    summary: string;
  }): string => `
      <button class="hk-index-row" data-section="${escapeHTML(s.key)}">
        <span class="hk-index-text">
          <span class="hk-index-name">${escapeHTML(s.label)}</span>
          ${s.summary ? `<span class="hk-index-sum">${escapeHTML(s.summary)}</span>` : ''}
        </span>
        ${s.mark}
        <span class="hk-index-chev" aria-hidden="true"></span>
      </button>`;
  return `
      <div class="hk-settings-index">
        <ha-card class="hk-index-card">${settingsSectionList(p).map(row).join('')}</ha-card>
        ${settingsFoot()}
      </div>`;
}

/** The phone's header for one open Settings section: the way back to the index, and
 *  the section's own name. Hidden by CSS where the whole page fits. */
export function settingsBackbar(p: PanelHost): string {
  const current = settingsSectionList(p).find((s) => s.key === p._settingsSection);
  if (!current) return '';
  return `
      <div class="hk-settings-backbar">
        <ha-button id="settings-back" ${btnAttrs('tertiary')}>‹ ${escapeHTML(t('btn.back'))}</ha-button>
        <span class="hk-settings-backtitle">${escapeHTML(current.label)}</span>
      </div>`;
}

/** Render the Settings tab — `ha-form` mirrors of the options flow that autosave
 *  each change (the backend reloads + re-runs the problem sync). The cards: a
 *  **General** card for settings (like one-off retention) that aren't tied to any
 *  single feature, the **Due time** of floating tasks, the **Shopping list** mirror,
 *  problem-sensor sync, and the deferral switches. The two
 *  feature cards each carry a paragraph, because both do something to the user's
 *  data they should read about before switching it on. */
function renderSettingsForm(p: PanelHost, host: HTMLElement): void {
  const opts: HomeKeeperOptions = p._options ?? {
    sync_problem_sensors: false,
    problem_sensor_exclude_entities: [],
    problem_sensor_exclude_devices: [],
    problem_sensor_exclude_areas: [],
    problem_sensor_exclude_labels: [],
    one_off_retention_days: 0,
    task_device_entities: true,
    shopping_list_entity: '',
    shopping_line_style: 'with_verb',
    profiles: [],
    notifications: [],
    // All three verbs predate the switch, so "not configured" means on. This
    // fallback is only reached before the first load answers; `skipSnoozeFlags` is
    // what reads them once options are in hand.
    allow_snooze: true,
    allow_skip: true,
    allow_due_today: true,
  };
  // General — settings independent of any single feature (e.g. one-off retention).
  host.appendChild(
    settingsCard(
      p,
      'hk-settings-general',
      'settings.general_heading',
      'settings.general_help',
      generalSchema(),
      opts,
      // A number box sends a value on each keystroke, and each save reloads the entry
      // and can delete completed one-offs. Typing "30" must not first save "3". The
      // switch below it saves on each change.
      { commitOnLeave: true, instant: deviceEntitiesSchema() },
    ),
  );
  // Due time — when a floating task is due (#438).
  host.appendChild(dueTimeCard(p, opts));
  // Cost tracking — the spend windows and the totals above the task list (#460).
  host.appendChild(
    settingsCard(
      p,
      'hk-settings-cost',
      'settings.cost_heading',
      'settings.cost_help',
      costSchema(),
      // The select holds strings; the option holds numbers.
      { ...opts, cost_windows: costWindows(opts).map(String) } as unknown as HomeKeeperOptions,
      { coerce: coerceCost },
    ),
  );
  // Shopping list — where auto-buy reminders are mirrored, and how they read there.
  host.appendChild(shoppingCard(p, opts));
  // Problem-sensor sync. Keeps id `hk-settings` (deep-link/e2e/test anchor). The
  // exclusions are split out so they can be indented behind the switch that decides
  // whether they apply at all.
  host.appendChild(
    settingsCard(
      p,
      'hk-settings',
      'settings.heading',
      'settings.help',
      problemSyncToggleSchema(),
      opts,
      {
        dependent: {
          schema: problemSyncExclusionsSchema(),
          labelKey: 'settings.exclusions',
          noteKey: 'settings.exclusions_note',
        },
      },
    ),
  );
  // Skip, snooze & pull forward — whether the three deferral verbs are offered at
  // all.
  host.appendChild(
    settingsCard(
      p,
      'hk-settings-skipsnooze',
      'settings.skipsnooze_heading',
      'settings.skipsnooze_help',
      skipSnoozeSchema(),
      opts,
    ),
  );
}

/** How one Settings card saves, beyond its schema. */
interface SettingsCardExtra {
  /** Cleans the emitted value before it is saved, and returns only the card's own
   *  keys. Without it, the card saves the fields of the form that changed. */
  coerce?: (value: Record<string, unknown>) => Record<string, unknown>;
  /** A second form, indented under the first, for fields that apply only while the
   *  first one is on. */
  dependent?: { schema: FormField[]; labelKey: string; noteKey: string };
  /** Hold each change until focus leaves the form or the user presses Enter, for a
   *  field whose partial values must not be saved (a number box). */
  commitOnLeave?: boolean;
  /** Fields in a 2nd form under the first one that save on each change, also in a
   *  `commitOnLeave` card. */
  instant?: FormField[];
}

/** Build one autosaving Settings card: a titled `ha-card` wrapping an `ha-form`
 *  for *schema*, seeded with the fields of *opts* that the form shows, and saving
 *  on change. */
function settingsCard(
  p: PanelHost,
  id: string,
  headingKey: string,
  helpKey: string,
  schema: FormField[],
  opts: HomeKeeperOptions,
  extra: SettingsCardExtra = {},
): HTMLElement {
  const { coerce, dependent, commitOnLeave, instant } = extra;
  const card = document.createElement('ha-card');
  card.className = 'hk-form-card hk-settings-card';
  card.id = id;
  const inner = document.createElement('div');
  inner.className = 'hk-form-inner';
  // The card states its current value under its name, so the Settings page can be
  // read for what it is set to without opening anything.
  const summary = settingsSummary(p, id, opts);
  inner.innerHTML = `
      <div class="hk-form-title">${escapeHTML(t(headingKey))}</div>
      ${summary ? `<div class="hk-settings-value">${escapeHTML(summary)}</div>` : ''}
      <div class="hk-settings-intro">${escapeHTML(t(helpKey))}</div>`;
  // This card autosaves, so it says so beside its own name rather than through a toast.
  inner.querySelector('.hk-form-title')?.appendChild(saveStatusSlot(p, id));

  const build = (fields: FormField[], hold = Boolean(commitOnLeave)): HTMLElement => {
    // Changed but not saved yet: only a `commitOnLeave` form holds a value here.
    let pending: Partial<HomeKeeperOptions> | null = null;
    const seed = pickFormData(opts as unknown as Record<string, unknown>, fields);
    let shown = seed as Partial<HomeKeeperOptions>;
    const send = (value: Partial<HomeKeeperOptions>): void => {
      void saveOptions(p, id, value, shown);
      shown = value;
    };
    const commit = (): void => {
      if (!pending) return;
      const value = pending;
      pending = null;
      send(value);
    };
    const form = p._makeForm(
      fields,
      // `ha-form` sends back its whole `data` on each change. Seeded with every
      // option, each card sent a copy of the other cards, the profiles and the
      // notifications as they were when the page was drawn, and that copy replaced
      // what was saved since (F03-1). Seeded with its own fields only, a form sends
      // only those, and the options endpoint merges them onto the rest.
      seed,
      (raw) => {
        const own = coerce ? coerce(raw) : pickFormData(raw, fields);
        const value = own as Partial<HomeKeeperOptions>;
        if (hold) {
          pending = value;
          return;
        }
        send(value);
      },
      {
        computeLabel: (s) => (s.name ? t('settings.' + s.name) : ''),
        // Optional per-field note, for a setting whose consequences aren't obvious from
        // its label (the problem-sensor toggle: what clears such a task, and where it
        // shows up). `t()` echoes an unknown key back, which is how a field with no note
        // renders none.
        computeHelper: (s) => {
          if (!s.name) return '';
          const key = `settings.${s.name}_help`;
          const text = t(key);
          return text === key ? '' : text;
        },
      },
    );
    if (hold) {
      // `focusout` and `keydown` are composed, so they reach the form from the input
      // inside its shadow roots. A native `change` event does not.
      form.addEventListener('focusout', commit);
      form.addEventListener('keydown', (e: Event) => {
        if ((e as KeyboardEvent).key === 'Enter') commit();
      });
    }
    return form;
  };

  inner.appendChild(build(schema));
  if (instant) inner.appendChild(build(instant, false));
  if (dependent) {
    // Fields that only bite while the setting above them is on, indented behind a
    // rule and captioned with that condition — the same treatment the task form
    // gives the fields a recurrence choice reveals.
    inner.appendChild(
      indentGroup(t(dependent.labelKey), t(dependent.noteKey), build(dependent.schema)),
    );
  }
  card.appendChild(inner);
  return card;
}

/**
 * One line stating what a Settings card is currently set to, shown under its name.
 *
 * Derived from the live options rather than stored, so it can never disagree with
 * the controls below it. Returns '' where a card has nothing worth restating.
 */
/**
 * The deferral verbs, in the order their switches sit on the card.
 *
 * One row here, one row in `skipSnoozeSchema` and one `btn.*` label is what a
 * fourth verb costs. The names are the buttons' own, so they are already
 * translated everywhere and cannot drift from what the task page shows.
 */
const DEFER_VERBS: readonly (readonly [keyof DeferFlags, string])[] = [
  ['allowSnooze', 'btn.snooze'],
  ['allowSkip', 'btn.skip'],
  ['allowDueToday', 'btn.dueToday'],
] as const;

type DeferFlags = ReturnType<typeof skipSnoozeFlags>;

/** The names of the verbs a task is offered, in switch order. */
function offeredVerbs(opts: HomeKeeperOptions | Record<string, unknown>): string[] {
  const flags = skipSnoozeFlags(opts);
  return DEFER_VERBS.filter(([f]) => flags[f]).map(([, key]) => t(key));
}

/**
 * The Snooze/Skip/Due today card's one-line summary.
 *
 * Composed rather than enumerated: two switches needed four fixed strings, and
 * three would need eight. The frame makes the *task* the subject, so there is no
 * is/are agreement to resolve — a plural base key would oblige every locale to
 * carry every CLDR category it uses (four of them in Russian, Polish and Czech)
 * to choose between two words.
 */
function deferVerbSummary(opts: HomeKeeperOptions | Record<string, unknown>): string {
  const verbs = offeredVerbs(opts);
  if (verbs.length === 0) return t('settings.skipsnooze_none', { done: t('btn.done') });
  return t('settings.skipsnooze_available', { verbs: tlist(verbs) });
}

function settingsSummary(p: PanelHost, id: string, opts: HomeKeeperOptions): string {
  if (id === 'hk-settings-skipsnooze') {
    // Composed from the verbs that are on, rather than one string per outcome:
    // two switches needed four, three would need eight. The verb names are their
    // own lowercase keys because they land mid-sentence, where `btn.*` title case
    // would read wrong.
    return deferVerbSummary(opts);
  }
  if (id === 'hk-settings-general') {
    const days = Number(opts.one_off_retention_days) || 0;
    return days > 0 ? tn('settings.retention_summary', days) : t('settings.retention_forever');
  }
  if (id === 'hk-settings-duetime') {
    const due = setDueTime(opts);
    return due ? t('settings.duetime_on', { time: due }) : t('settings.duetime_off');
  }
  if (id === 'hk-settings-cost') {
    return t('settings.cost_summary', { days: costWindows(opts).join(', ') });
  }
  if (id === 'hk-settings-shopping') {
    const entity = String(opts.shopping_list_entity ?? '');
    if (!entity) return t('settings.shopping_off');
    const list = listName(p, entity);
    return normalizeLineStyle(opts.shopping_line_style) === 'product_only'
      ? t('settings.shopping_on_product', { list })
      : t('settings.shopping_on', { list });
  }
  if (id === 'hk-settings') {
    if (!opts.sync_problem_sensors) return t('settings.sync_off');
    const excluded =
      (opts.problem_sensor_exclude_entities?.length ?? 0) +
      (opts.problem_sensor_exclude_devices?.length ?? 0) +
      (opts.problem_sensor_exclude_areas?.length ?? 0) +
      (opts.problem_sensor_exclude_labels?.length ?? 0);
    return excluded ? tn('settings.sync_on_excluding', excluded) : t('settings.sync_on');
  }
  // The three sections whose summary is the names of what they hold. When they hold
  // nothing the join is '', and the row fell through to the empty string below —
  // saying nothing at all, in exactly the state a new install is in. The index
  // promises to name every section *and what it is set to*, so "set to nothing" is
  // an answer it owes the reader too.
  if (id === 'hk-notifications') return t('settings.notifications_none');
  if (id === 'hk-companions') return t('settings.companions_none');
  // This one holds no setting at all — it is three actions. The index still owes the
  // reader a line saying what is behind the row, which on a phone is the only thing
  // that says so before you open it.
  if (id === 'hk-transfer') return t('settings.transfer_summary');
  return '';
}

/** A to-do entity's name as Home Assistant shows it, or its id. */
function listName(p: PanelHost, entity: string): string {
  return String(p._hass?.states?.[entity]?.attributes?.friendly_name || entity);
}

/**
 * The Due time card: the mode, and the time of day once the mode is a set time.
 *
 * Like the Shopping list card, a change cannot re-render the card, so the change
 * handler shows or hides the time field and updates the summary in place. The card
 * saves only its 2 keys. A time selector sends "HH:MM:SS", and the backend keeps
 * "HH:MM".
 */
function dueTimeCard(p: PanelHost, opts: HomeKeeperOptions): HTMLElement {
  let form: HaFormElement | null = null;
  let card: HTMLElement | null = null;
  const own = (value: Partial<HomeKeeperOptions>): Partial<HomeKeeperOptions> => ({
    due_time_mode: value.due_time_mode === 'set_time' ? 'set_time' : 'completion',
    due_time: String(value.due_time || '08:00').slice(0, 5),
  });
  const refresh = (value: Partial<HomeKeeperOptions>): void => {
    if (form) {
      form.schema = dueTimeSchema(value.due_time_mode);
      form.data = own(value);
    }
    const summary = card?.querySelector('.hk-settings-value');
    if (summary) {
      summary.textContent = settingsSummary(p, 'hk-settings-duetime', value as HomeKeeperOptions);
    }
  };
  card = settingsCard(
    p,
    'hk-settings-duetime',
    'settings.duetime_heading',
    'settings.duetime_help',
    dueTimeSchema(opts.due_time_mode),
    opts,
    {
      coerce: (raw) => {
        const value = own(raw as Partial<HomeKeeperOptions>);
        refresh(value);
        return value;
      },
    },
  );
  form = card.querySelector('ha-form') as HaFormElement | null;
  if (form) form.data = own(opts);
  return card;
}

/**
 * The Shopping list card: the list picker, how a line reads on that list, and a
 * preview of the lines as the list will show them.
 *
 * The card cannot be re-rendered on a change (that would tear down the picker the user
 * is working in), so the one change handler keeps the rest in step: the style choice
 * appears once a list is picked, and the summary and the preview follow each edit.
 */
function shoppingCard(p: PanelHost, opts: HomeKeeperOptions): HTMLElement {
  let form: HaFormElement | null = null;
  let preview: HTMLElement | null = null;
  let card: HTMLElement | null = null;
  // The two keys this card owns, and no other key (F03-1). The style stays in the
  // data while the schema hides it, so picking a list keeps a saved style.
  // Clearing an entity picker emits `undefined`, which JSON drops on the way to the
  // backend, so the key never reaches the partial-update merge and "turn the mirror
  // off" does not stick. Send the empty string the backend reads as off.
  const own = (value: Partial<HomeKeeperOptions>): Partial<HomeKeeperOptions> => ({
    shopping_list_entity: String(value.shopping_list_entity ?? ''),
    shopping_line_style: normalizeLineStyle(value.shopping_line_style),
  });
  const refresh = (value: Partial<HomeKeeperOptions>): void => {
    const entity = String(value.shopping_list_entity ?? '');
    if (form) {
      form.schema = shoppingSchema(p._ownTodoEntities, entity);
      form.data = own(value);
    }
    const summary = card?.querySelector('.hk-settings-value');
    if (summary) summary.textContent = settingsSummary(p, 'hk-settings-shopping', value as HomeKeeperOptions);
    if (preview) renderShoppingPreview(p, preview, value);
  };
  card = settingsCard(
    p,
    'hk-settings-shopping',
    'settings.shopping_heading',
    'settings.shopping_help',
    shoppingSchema(p._ownTodoEntities, opts.shopping_list_entity),
    opts,
    {
      coerce: (raw) => {
        const value = own(raw as Partial<HomeKeeperOptions>);
        refresh(value);
        return value;
      },
    },
  );
  form = card.querySelector('ha-form') as HaFormElement | null;
  if (form) form.data = own(opts);
  preview = document.createElement('div');
  preview.className = 'hk-shopping-preview';
  card.querySelector('.hk-form-inner')?.appendChild(preview);
  renderShoppingPreview(p, preview, opts);
  return card;
}

/** Fill *host* with the preview of the lines on the selected list, or clear it. */
function renderShoppingPreview(
  p: PanelHost,
  host: HTMLElement,
  value: Partial<HomeKeeperOptions>,
): void {
  const entity = String(value.shopping_list_entity ?? '');
  if (!entity) {
    host.hidden = true;
    host.innerHTML = '';
    return;
  }
  const lines = previewLines(
    p._tasks,
    p._assets,
    normalizeLineStyle(value.shopping_line_style),
    supportsDescription(p._hass?.states?.[entity]?.attributes?.supported_features),
    // The sync formats the amount in the server language, not the viewer's, so the
    // preview does too: an English UI on a German server still reads "1,5 kg".
    p._hass?.config?.language || p._lang(),
  );
  host.hidden = false;
  host.innerHTML =
    `<div class="hk-shopping-preview-head">${escapeHTML(
      t('settings.shopping_preview_heading', { list: listName(p, entity) }),
    )}</div>` +
    lines
      .map(
        (line) =>
          `<div class="hk-shopping-preview-row"><span class="hk-shopping-preview-box" aria-hidden="true"></span>` +
          `<div><div class="hk-shopping-preview-title">${escapeHTML(line.title)}</div>` +
          (line.description
            ? `<div class="hk-shopping-preview-desc">${escapeHTML(line.description)}</div>`
            : '') +
          `</div></div>`,
      )
      .join('');
}

// ── autosave status ─────────────────────────────────────────────────────────
//
// Every Settings card saves itself; none has a Save button. That used to be reported
// with Home Assistant's toast, which is wrong for this job in two ways. A toast is
// what the rest of the panel raises for an *error* or for something the user pressed
// (copy an id, upload a document, send a Test notification) — saving a task or an
// appliance, the most deliberate writes here, raise nothing at all. And one toast per
// save meant configuring three rows queued three of them across the bottom of a phone,
// over the form still being edited.
//
// So a card says its own state, beside its own name: nothing until it is first saved,
// then Saving…, Saved, or Not saved. It covers nothing, it scales to any number of
// rows, and it can say the one thing a toast never could — that a save *failed* and
// the card in front of you is not what is stored. A failure still toasts as well,
// because only the toast carries the backend's own message.

type SaveState = 'saving' | 'saved' | 'failed';

/** Per card: how many writes are in flight, and the state to show. Weakly held per
 *  host for the same reasons as `saveSeq`. */
const saveStatus = new WeakMap<PanelHost, Map<string, { pending: number; state: SaveState }>>();

function statusMap(p: PanelHost): Map<string, { pending: number; state: SaveState }> {
  let byCard = saveStatus.get(p);
  if (!byCard) {
    byCard = new Map();
    saveStatus.set(p, byCard);
  }
  return byCard;
}

function markSaving(p: PanelHost, cardId: string): void {
  const entry = statusMap(p).get(cardId);
  statusMap(p).set(cardId, { pending: (entry?.pending ?? 0) + 1, state: 'saving' });
  paintSaveStatus(p, cardId);
}

/**
 * One write finished. The card only leaves *Saving…* once the **last** in-flight write
 * for it has answered — two rows saving at once are one operation to the person
 * watching, and flicking to Saved while the second is still going would be a lie.
 * A failure sticks even if a later write succeeds: it is the state the user has to act
 * on, and it is cleared by the next save they start.
 */
function markSettled(p: PanelHost, cardId: string, ok: boolean): void {
  const byCard = statusMap(p);
  const entry = byCard.get(cardId);
  const pending = Math.max(0, (entry?.pending ?? 1) - 1);
  const failed = !ok || entry?.state === 'failed';
  byCard.set(cardId, {
    pending,
    state: failed ? 'failed' : pending > 0 ? 'saving' : 'saved',
  });
  paintSaveStatus(p, cardId);
}

const STATUS_KEY: Record<SaveState, string> = {
  saving: 'settings.status_saving',
  saved: 'settings.status_saved',
  failed: 'settings.status_failed',
};

/** Write the card's current state into its status element, in place. */
function applyStatus(p: PanelHost, cardId: string, el: HTMLElement): void {
  const entry = statusMap(p).get(cardId);
  el.className = entry ? `hk-save-status on ${entry.state}` : 'hk-save-status';
  el.textContent = entry ? t(STATUS_KEY[entry.state]) : '';
}

/**
 * The status element a card header keeps for itself.
 *
 * Built once per render and then updated **in place** — never replaced. It is an
 * `aria-live` region, and a live region only announces a change if it was already in
 * the document when the change happened; swapping the element out on every state
 * change would announce nothing. Being announced is the point: the toast this replaces
 * was read out by Home Assistant, and a status a screen reader cannot hear would be a
 * step backwards. It carries the card's state across a re-render because the state
 * lives on the host, not in the DOM.
 */
function saveStatusSlot(p: PanelHost, cardId: string): HTMLElement {
  const el = document.createElement('span');
  el.dataset.statusFor = cardId;
  el.setAttribute('role', 'status');
  el.setAttribute('aria-live', 'polite');
  applyStatus(p, cardId, el);
  return el;
}

/** Update the live status beside *cardId*'s name, if that card is on screen. */
function paintSaveStatus(p: PanelHost, cardId: string): void {
  const el = p.shadowRoot
    ?.getElementById(cardId)
    ?.querySelector<HTMLElement>(`[data-status-for="${cardId}"]`);
  if (el) applyStatus(p, cardId, el);
}

/** Per host: the queue every options write goes through. Weakly held for the same
 *  reasons as `saveSeq`. */
const optionWrites = new WeakMap<PanelHost, QueuedWrite>();

/** Per host: the value that each option had before a write that failed. */
const failedFrom = new WeakMap<
  PanelHost,
  { unsaved: Partial<HomeKeeperOptions>; attempts: Attempt<Partial<HomeKeeperOptions>>[] }
>();

/**
 * Send an options write through the host's queue (X12-2).
 *
 * Each write that changes an option reloads the config entry, and the backend
 * answers `not_loaded` to a write that arrives during that reload. Without the
 * queue, a second change made within a second of the first failed, and the card
 * then disagreed with what was stored. The queue sends each write after the one
 * before it has answered, and tries a `not_loaded` write again.
 *
 * *shown* is what the form held before this change. Only the differences go out, put on
 * the options as they are now, so a save keeps what a second user saved (see
 * `form-changes.ts`). A change that failed stays a difference for the next write.
 */
function queuedSetOptions(
  p: PanelHost,
  hass: NonNullable<PanelHost['_hass']>,
  value: Partial<HomeKeeperOptions>,
  shown: Partial<HomeKeeperOptions>,
): Promise<HomeKeeperOptions> {
  let queue = optionWrites.get(p);
  if (!queue) {
    queue = writeQueue(api.isNotLoaded);
    optionWrites.set(p, queue);
  }
  let failed = failedFrom.get(p);
  if (!failed) {
    failed = { unsaved: {}, attempts: [] };
    failedFrom.set(p, failed);
  }
  const { unsaved, attempts } = failed;
  return queue(async () => {
    const before = { ...shown, ...unsaved };
    const changes = await changesToSend(
      before,
      value,
      async () => (await api.getOptions(hass)).options,
      attempts,
    );
    const keys = Object.keys(changes) as (keyof HomeKeeperOptions)[];
    for (const key of keys) Object.assign(unsaved, { [key]: before[key] });
    attempts.push({ form: value, sent: { ...changes } });
    const merged = await api.setOptions(hass, changes);
    for (const key of keys) {
      delete unsaved[key];
      for (const { sent } of attempts) delete sent[key];
    }
    return merged;
  });
}

async function saveOptions(
  p: PanelHost,
  cardId: string,
  value: Partial<HomeKeeperOptions>,
  shown: Partial<HomeKeeperOptions>,
): Promise<void> {
  if (!p._hass) return;
  // Keep local state in sync optimistically so the form doesn't flicker; the
  // backend persists, reloads the entry and re-runs the problem-sensor sync.
  p._options = { ...(p._options as HomeKeeperOptions), ...value };
  markSaving(p, cardId);
  try {
    await queuedSetOptions(p, p._hass, value, shown);
    // setOptions resolves only once the backend has reloaded and reconciled the
    // synced problem-sensor tasks for the new exclusions. Refresh our cached
    // tasks (without re-rendering — that would tear down the form the user is
    // still editing) so the change is reflected the moment they return to the
    // Tasks tab, rather than lingering until the next refresh.
    await p._reload();
    markSettled(p, cardId, true);
  } catch (err) {
    markSettled(p, cardId, false);
    toast(p, String((err as { message?: string })?.message || err));
  }
}

// ── the two shared scaffolds ────────────────────────────────────────────────

/**
 * A collapsible Settings card holding a list of editable items — the shape Profiles
 * and Notifications are both rendered into. The header names the section and counts
 * what it holds, the collapse choice is remembered on `_settingsSectionCollapsed`
 * under *key*, and *fill* adds the section's own empty-state alerts, item editors
 * and Add button under the intro line.
 */
function settingsListSection(
  p: PanelHost,
  host: HTMLElement,
  o: { id: string; key: string; headingKey: string; helpKey: string; count: number },
  fill: (body: HTMLElement) => void,
): void {
  const isCollapsed = p._settingsSectionCollapsed.has(o.key);

  const card = document.createElement('ha-card');
  card.className = 'hk-form-card';
  card.id = o.id;
  const inner = document.createElement('div');
  inner.className = 'hk-form-inner';

  // Clickable header (always visible)
  const header = document.createElement('button');
  header.className = 'hk-section-header';
  header.setAttribute('aria-expanded', isCollapsed ? 'false' : 'true');
  header.innerHTML = `
      <span class="hk-form-title hk-section-title">${escapeHTML(t(o.headingKey))}</span>
      ${o.count ? `<span class="hk-section-count">${o.count}</span>` : ''}
      <ha-icon icon="mdi:chevron-down" class="hk-section-chevron${isCollapsed ? '' : ' open'}"></ha-icon>`;
  // The rows inside autosave, so the section says so beside its own name. Before the
  // chevron, which stays the rightmost thing in every header.
  header.insertBefore(
    saveStatusSlot(p, o.id),
    header.querySelector('.hk-section-chevron'),
  );
  inner.appendChild(header);

  // Collapsible body
  const body = document.createElement('div');
  if (isCollapsed) body.style.display = 'none';
  const intro = document.createElement('div');
  intro.className = 'hk-settings-intro';
  intro.textContent = t(o.helpKey);
  body.appendChild(intro);
  fill(body);
  inner.appendChild(body);
  card.appendChild(inner);

  header.addEventListener('click', () => {
    const collapsed = p._settingsSectionCollapsed.has(o.key);
    const chevron = header.querySelector<HTMLElement>('.hk-section-chevron');
    if (collapsed) {
      p._settingsSectionCollapsed.delete(o.key);
      body.style.display = '';
      header.setAttribute('aria-expanded', 'true');
      chevron?.classList.add('open');
    } else {
      p._settingsSectionCollapsed.add(o.key);
      body.style.display = 'none';
      header.setAttribute('aria-expanded', 'false');
      chevron?.classList.remove('open');
    }
  });

  host.appendChild(card);
}

/**
 * One collapsible row inside a Settings section: a profile, a notification, or a
 * profile's sync group. The header carries the row's name (returned to *fill*, so a
 * rename can retitle the collapsed row live), an optional extra element beside it,
 * and the chevron. *isOpen* and *setOpen* say where the expansion state is kept, so
 * the three callers can each use their own; *onDelete*, when given, adds the Delete
 * button under the body.
 */
function itemCard(o: {
  className: string;
  name: string;
  headerExtra?: HTMLElement;
  /** Leading badge markup for the header, re-read on every repaint like
   *  `secondary.state()`. Carried as a builder rather than an element so a row whose
   *  badge depends on a field the form owns stays correct without a re-render. */
  badge?: () => string;
  isOpen: () => boolean;
  setOpen: (open: boolean) => void;
  /** *repaint* re-reads `secondary.state()`. A form edit never re-renders the row
   *  (`persistOptionList` is called with `render: false`), so a row whose secondary
   *  action depends on a field the form owns must call this when that field changes. */
  fill: (body: HTMLElement, nameSpan: HTMLElement, repaint: () => void) => void;
  /** Returns its promise so the button can hold itself down for the round trip. */
  onTest?: () => Promise<void>;
  /**
   * A second action beside *onTest* whose label and availability follow live state.
   * `state()` is re-read on every repaint — see the `repaint` argument handed to
   * *fill* — so a row can keep it correct without a re-render.
   */
  secondary?: {
    /** Carried here rather than on `itemCard` itself so the two callers that have no
     *  secondary action keep their current signature. It is only needed to explain an
     *  unavailable press. */
    host: PanelHost;
    state: () => { label: string; disabled: boolean; hint: string };
    run: () => Promise<void>;
  };
  onDelete?: () => void;
}): HTMLElement {
  const isExpanded = o.isOpen();

  const card = document.createElement('div');
  card.className = o.className;

  // Clickable header showing the row's name
  const header = document.createElement('button');
  header.className = 'hk-item-header';
  header.setAttribute('aria-expanded', isExpanded ? 'true' : 'false');
  const badgeSpan = document.createElement('span');
  let repaintBadge = (): void => {};
  if (o.badge) {
    const badge = o.badge;
    badgeSpan.className = 'hk-item-badge';
    repaintBadge = (): void => {
      // Built by `notifyRowChip`, which escapes the icon name and accepts only an
      // `#rrggbb` color, so nothing stored reaches an attribute unchecked.
      badgeSpan.innerHTML = badge();
    };
    repaintBadge();
    header.appendChild(badgeSpan);
  }
  const nameSpan = document.createElement('span');
  nameSpan.className = 'hk-item-name';
  nameSpan.textContent = o.name;
  header.appendChild(nameSpan);
  if (o.headerExtra) header.appendChild(o.headerExtra);
  const chevron = document.createElement('ha-icon');
  (chevron as unknown as Record<string, string>).icon = 'mdi:chevron-down';
  chevron.className = 'hk-section-chevron' + (isExpanded ? ' open' : '');
  header.appendChild(chevron);
  card.appendChild(header);

  // Collapsible body
  const body = document.createElement('div');
  body.className = 'hk-item-body';
  if (!isExpanded) body.style.display = 'none';

  // The footer is built before `fill` so `fill` can be handed a repaint for it, but it
  // is still appended *after* the body content — the DOM order the row has always had.
  let repaintActions = (): void => {};

  // One right-aligned footer row, so a row that has both actions keeps Delete where it
  // has always been and puts the safe action to its left.
  const actions = document.createElement('div');
  if (o.onTest || o.secondary || o.onDelete) {
    actions.className = 'hk-item-actions';
    if (o.onTest) {
      const test = document.createElement('ha-button');
      test.className = 'hk-notify-test';
      setBtnWeight(test, 'secondary');
      test.textContent = t('notify.test');
      // Held down for the round trip. A save plus a send is slow enough to look
      // unresponsive, and every press delivers a real notification to a real phone,
      // so an impatient double-press would send twice.
      //
      // The flag lives on this button element rather than on the host, which is safe
      // because `set hass` only refreshes on its *first* call — a later hass update
      // (including the config-entry reload this handler's own save triggers) pushes
      // into `_liveHassEls` without re-rendering, so the button survives the send it
      // started. The one case that does defeat it is Home Assistant replacing the
      // whole panel element mid-flight, which remounts every row enabled. That is the
      // same swap `walkthrough.capture.ts` guards its row-opens against, it needs the
      // swap to land inside a ~1s round trip, and it costs one duplicate test
      // notification, so it is not worth hoisting this state onto the host to cover.
      const onTest = o.onTest;
      test.addEventListener('click', () => {
        if (test.hasAttribute('disabled')) return;
        test.setAttribute('disabled', '');
        void onTest().finally(() => test.removeAttribute('disabled'));
      });
      actions.appendChild(test);
    }
    if (o.secondary) {
      // One element for both states, so the footer keeps a single stable shape. The
      // wrapper span is what carries the click either way: when the action is
      // unavailable it takes the `hk-blocked-wrap` treatment, whose `pointer-events:
      // none` on the inner button is exactly how every other greyed action in the
      // panel keeps a reason attached to a dead button (`panel.ts` `_blockedButton`).
      const secondary = o.secondary;
      const wrap = document.createElement('span');
      wrap.className = 'hk-notify-test-alt';
      wrap.setAttribute('role', 'button');
      wrap.setAttribute('tabindex', '0');
      const btn = document.createElement('ha-button');
      setBtnWeight(btn, 'secondary');
      wrap.appendChild(btn);
      repaintActions = (): void => {
        const { label, disabled, hint } = secondary.state();
        btn.textContent = label;
        wrap.classList.toggle('hk-blocked-wrap', disabled);
        wrap.setAttribute('title', hint);
        if (disabled) btn.setAttribute('disabled', '');
        else btn.removeAttribute('disabled');
      };
      repaintActions();
      // Held down for the round trip for the same reason Test is: the press delivers a
      // real notification to a real phone. Unavailable is not the same as in-flight,
      // though — an unavailable press explains itself and sends nothing.
      let busy = false;
      wrap.addEventListener('click', () => {
        const { disabled, hint } = secondary.state();
        if (disabled) {
          toast(secondary.host, hint);
          return;
        }
        if (busy) return;
        busy = true;
        btn.setAttribute('disabled', '');
        void secondary.run().finally(() => {
          busy = false;
          repaintActions();
        });
      });
      actions.appendChild(wrap);
    }
    if (o.onDelete) {
      const del = document.createElement('ha-button');
      del.className = 'hk-notify-delete';
      setBtnWeight(del, 'danger');
      del.textContent = t('notify.delete');
      del.addEventListener('click', o.onDelete);
      actions.appendChild(del);
    }
  }
  o.fill(body, nameSpan, () => {
    repaintBadge();
    repaintActions();
  });
  if (actions.className) body.appendChild(actions);
  card.appendChild(body);

  header.addEventListener('click', () => {
    const open = !o.isOpen();
    o.setOpen(open);
    const chev = header.querySelector<HTMLElement>('.hk-section-chevron');
    body.style.display = open ? '' : 'none';
    header.setAttribute('aria-expanded', open ? 'true' : 'false');
    chev?.classList.toggle('open', open);
  });

  return card;
}

// ── persistence ─────────────────────────────────────────────────────────────

/** Notify services of the companion app. Only these deliver buttons. */
const MOBILE_TARGET_PREFIX = 'mobile_app_';

/** The two option lists the Settings tab edits. The options key is also the debounce
 *  key, which is what lets one helper serve both. */
type OptionListKey = 'profiles' | 'notifications';

/** The card each option list is rendered into, so a row's save can report itself
 *  against the section the user is looking at. */
const LIST_CARD_ID: Record<OptionListKey, string> = {
  profiles: 'hk-profiles',
  notifications: 'hk-notifications',
};

/**
 * How many saves of each list this panel has issued, so a save can tell whether it is
 * still the newest by the time its answer arrives.
 *
 * Per host and weakly held: two panels must not share a counter, and a panel Home
 * Assistant has thrown away must not be kept alive by one. A replacement panel
 * therefore starts its own count, which is right rather than a gap — an in-flight save
 * from the panel it replaced resolves against *that* host's counter and writes to
 * *that* host's `_options`, so a discarded element cannot reach across to this one.
 */
const saveSeq = new WeakMap<PanelHost, Map<OptionListKey, number>>();

/** Claim the next sequence number for *key*, and a check for still being the newest. */
function claimSave(p: PanelHost, key: OptionListKey): () => boolean {
  let byKey = saveSeq.get(p);
  if (!byKey) {
    byKey = new Map();
    saveSeq.set(p, byKey);
  }
  const seq = (byKey.get(key) ?? 0) + 1;
  byKey.set(key, seq);
  return () => saveSeq.get(p)?.get(key) === seq;
}

/**
 * Save one of the option lists: write it locally first so the form doesn't flicker,
 * then persist, optionally expand whatever the backend appended (an id is only known
 * after the round-trip), re-render if asked, and say so. A failure toasts the
 * backend's own message and leaves the reload to restore the truth.
 *
 * An answer **only replaces `p._options` when this save is still the newest** for its
 * list. Two rows can have writes in flight at once, and the answers are not guaranteed
 * to arrive in the order they were sent: an earlier one landing last would put
 * `p._options` back to the state before the later row was saved, and the next row to
 * build a list from it would then write that staleness to disk — losing a value the
 * user was told was saved. Nothing is lost by ignoring the out-of-date copy, because
 * the newest write already carries every earlier row's value: each list is built from
 * `p._options` after the earlier save updated it (see `persistDebounced`).
 *
 * Only that assignment is skipped. Being superseded is not a failure, so the save still
 * expands, re-renders and settles the card's status — a person who pressed *Add
 * notification* has to get their row whether or not another row's autosave happened to
 * land in between.
 */
async function persistOptionList(
  p: PanelHost,
  key: OptionListKey,
  list: Profile[] | Notification[],
  render: boolean,
  opts: { expandLast?: boolean; rollbackOnFailure?: boolean } = {},
): Promise<void> {
  if (!p._hass) return;
  const cardId = LIST_CARD_ID[key];
  const isNewest = claimSave(p, key);
  markSaving(p, cardId);
  const previous = (p._options as HomeKeeperOptions | null)?.[key];
  p._options = { ...(p._options as HomeKeeperOptions), [key]: list };
  try {
    const merged = await queuedSetOptions(
      p,
      p._hass,
      { [key]: list } as Partial<HomeKeeperOptions>,
      { [key]: previous } as Partial<HomeKeeperOptions>,
    );
    // Stale answer: a newer save has already put its own value in `p._options`.
    if (isNewest()) p._options = merged;
    if (opts.expandLast) {
      // Read the row out of **this** save's own answer rather than `p._options`. They
      // are the same list in the ordinary case, but two adds in quick succession are
      // not: the second answer holds both new rows, so the first add would expand the
      // second one's row. The `id` guard drops the blank an add sends before the
      // backend has named it, which would otherwise sit in the set forever.
      const saved: { id: string }[] = merged[key] ?? [];
      const last = saved[saved.length - 1];
      if (last?.id) p._itemExpanded.add(last.id);
    }
    if (render) p._render();
    markSettled(p, cardId, true);
  } catch (err) {
    markSettled(p, cardId, false);
    // A rejected *delete* is the one failure the rule below gets wrong. There is no
    // typed text to keep, and the optimistic write already took the row off screen, so
    // leaving it in place makes the panel say a row is gone that the backend still
    // holds — until something else reloads. Put it back. The isNewest() guard is there
    // for the same reason the success path has one: a newer save has already written
    // its own list, and restoring this snapshot over it would bring back a row that
    // save removed. Without the render the restored row stays off screen.
    if (opts.rollbackOnFailure && isNewest() && previous) {
      p._options = { ...(p._options as HomeKeeperOptions), [key]: previous };
      if (render) p._render();
    }
    // Otherwise the optimistic write stands. The user keeps what they typed and sees
    // the backend's own message, and the next save of this list carries the value
    // again — a retry rather than a silent revert. Rolling back there would take the
    // text out of the field under them, which is worse for the common case (a
    // transient failure) than re-sending it.
    toast(p, String((err as { message?: string })?.message || err));
  }
}

/**
 * The per-keystroke form saves, debounced so a text edit doesn't fire a config-entry
 * reload on every character.
 *
 * Two details here are load-bearing, and getting either wrong silently drops an edit
 * the user was told was saved (#255).
 *
 * The timer is keyed **per row**, not per list. One timer for the whole list means
 * touching a second row inside the 600ms window cancels the first row's pending save,
 * and the first row's edit is never written.
 *
 * *buildList* is called when the timer **fires**, not when it is armed. A list built
 * at keystroke time is a snapshot of `p._options` from before any save that lands in
 * between, so writing it would put every other row back to where it was. Building late
 * composes instead: `persistOptionList` updates `p._options` synchronously before it
 * awaits, so a row saving second already sees the row that saved first.
 */
function persistDebounced(
  p: PanelHost,
  key: OptionListKey,
  itemId: string,
  buildList: () => Profile[] | Notification[],
): void {
  p._debounce(`${key}:${itemId}`, () => void persistOptionList(p, key, buildList(), false));
}

// ── profiles ────────────────────────────────────────────────────────────────

/** Render the Settings → Profiles card: reusable saved filters (status +
 *  labels/areas/devices), each an autosaving `ha-form`. Profiles are consumed by
 *  notifications, the admin task list, and the dashboard card. */
function renderProfiles(p: PanelHost, host: HTMLElement): void {
  const profiles = p._options?.profiles ?? [];
  settingsListSection(
    p,
    host,
    {
      id: 'hk-profiles',
      key: 'profiles',
      headingKey: 'notify.profiles_heading',
      helpKey: 'notify.profiles_help',
      count: profiles.length,
    },
    (body) => {
      // The combination rule governs every filter in every profile below, so it sits
      // with the section intro rather than under one field.
      const filters = document.createElement('div');
      filters.className = 'hk-settings-intro';
      filters.textContent = t('notify.filters_help');
      body.appendChild(filters);
      for (const profile of profiles) {
        body.appendChild(
          profile.id === BUILT_IN_ALL_TASKS_ID
            ? builtInProfileRow(p, profile, profiles)
            : profileEditor(p, profile),
        );
      }
      const add = document.createElement('ha-button');
      add.id = 'hk-profile-add';
      add.className = 'hk-notify-add';
      setBtnWeight(add, 'secondary');
      add.textContent = t('notify.add_profile');
      add.addEventListener('click', () => void addProfile(p));
      body.appendChild(add);
    },
  );
}

/** The row of the built-in profile: what it selects and its list. It has nothing to
 *  edit and no Delete button, because the backend never stores it. */
function builtInProfileRow(p: PanelHost, profile: Profile, all: Profile[]): HTMLElement {
  const list = profile.sync.entity_id;
  const chip = document.createElement('span');
  paintSyncChip(p, chip, list);
  return itemCard({
    className: 'hk-item-card hk-built-in',
    name: profileLabel(profile, all),
    headerExtra: chip,
    isOpen: () => p._itemExpanded.has(profile.id),
    setOpen: (open) => {
      if (open) p._itemExpanded.add(profile.id);
      else p._itemExpanded.delete(profile.id);
    },
    fill: (body) => {
      const line = (text: string): void => {
        const el = document.createElement('div');
        el.className = 'hk-settings-intro';
        el.textContent = text;
        body.appendChild(el);
      };
      line(t('profile.all_tasks_help'));
      if (list) line(t('profile.all_tasks_list', { name: syncListName(p, list) }));
    },
  });
}

function profileEditor(p: PanelHost, profile: Profile): HTMLElement {
  // The row says where it syncs without being opened; the group below is the
  // only place that can change it, so the chip is display-only.
  const syncChip = document.createElement('span');
  paintSyncChip(p, syncChip, profile.sync?.entity_id ?? '');

  return itemCard({
    className: 'hk-item-card',
    name: profile.name,
    headerExtra: syncChip,
    isOpen: () => p._itemExpanded.has(profile.id),
    setOpen: (open) => {
      if (open) p._itemExpanded.add(profile.id);
      else p._itemExpanded.delete(profile.id);
    },
    onDelete: () => confirmDeleteProfile(p, profile),
    fill: (body, nameSpan) => {
      // The filter form and the sync group are two `ha-form`s editing one profile, and
      // both save through the same debounce key. Each keeps the other half in a closure
      // so whichever fires last still writes both — and so a rename can't wipe a
      // configured list, which is what saving the filter form alone would do.
      let filter = profileFormData(profile);
      let sync: ProfileSync = toProfileSync(profile.sync);
      let shown = profileFormToProfile(profile.id, filter, sync);
      const saveProfile = (): void => {
        persistDebounced(p, 'profiles', profile.id, () => {
          const edited = profileFormToProfile(profile.id, filter, sync);
          const list = withChange(p._options?.profiles ?? [], shown, edited);
          shown = edited;
          return list;
        });
      };

      body.appendChild(
        p._makeForm(
          profileSchema(
            companionOptions(p._companions ?? [], p._tasks ?? [], p._declarativeCompanions, [
              ...(profile.filter?.companions ?? []),
              ...(profile.filter?.exclude_companions ?? []),
            ]),
          ),
          filter,
          (value) => {
            filter = value;
            if (typeof filter.name === 'string') nameSpan.textContent = filter.name;
            saveProfile();
          },
          {
            computeLabel: (s) => {
              if (s.name === 'name') return t('field.name');
              if (s.name === 'labels') return t('field.labels');
              return t('notify.' + s.name);
            },
            // The three status values are nested tiers, not independent buckets —
            // "Overdue and due soon" already covers everything overdue. Nothing in a
            // single-select says so, which read as a missing multi-select (#248), so
            // the helper spells it out.
            computeHelper: (s) => {
              if (s.name === 'status') return t('notify.status_help');
              // A task the user made has no owning integration, so a companion
              // filter silently leaves it out. Say so where the choice is made.
              if (s.name === 'companions') return t('notify.companions_help');
              if (s.name === 'include_use_tasks') return t('notify.include_use_tasks_help');
              return '';
            },
          },
        ),
      );

      body.appendChild(
        profileSyncGroup(p, profile, sync, (next) => {
          sync = next;
          paintSyncChip(p, syncChip, next.entity_id);
          saveProfile();
        }),
      );
    },
  });
}

/** The expand/collapse key for a profile's sync group. Namespaced so it can share
 *  the panel's two expansion sets with the profile row itself. */
function syncKey(profileId: string): string {
  return `sync:${profileId}`;
}

/** Whether a profile's sync group starts open. A configured list is worth seeing
 *  at a glance, so it defaults open and an unconfigured one stays folded — but an
 *  explicit expand (`_itemExpanded`) or collapse (`_settingsSectionCollapsed`)
 *  outranks the default, so re-rendering never undoes what the user just did. */
function syncGroupExpanded(p: PanelHost, profile: Profile): boolean {
  const key = syncKey(profile.id);
  if (p._itemExpanded.has(key)) return true;
  if (p._settingsSectionCollapsed.has(key)) return false;
  return Boolean(profile.sync?.entity_id);
}

function setSyncGroupExpanded(p: PanelHost, profileId: string, expanded: boolean): void {
  const key = syncKey(profileId);
  if (expanded) {
    p._itemExpanded.add(key);
    p._settingsSectionCollapsed.delete(key);
  } else {
    p._settingsSectionCollapsed.add(key);
    p._itemExpanded.delete(key);
  }
}

/** The synced list's friendly name, falling back to the raw entity id for a list
 *  with no state yet (a freshly picked one, or one whose integration is offline). */
function syncListName(p: PanelHost, entityId: string): string {
  const friendly = p._hass?.states?.[entityId]?.attributes?.friendly_name;
  return typeof friendly === 'string' && friendly ? friendly : entityId;
}

/** Paint (or clear) the chip on a collapsed profile row that names the to-do list
 *  the profile syncs to. An unsynced profile shows nothing rather than an empty
 *  pill, so the chip's presence is itself the signal. */
function paintSyncChip(p: PanelHost, chip: HTMLElement, entityId: string): void {
  if (!entityId) {
    chip.className = '';
    chip.removeAttribute('title');
    chip.removeAttribute('aria-label');
    chip.innerHTML = '';
    return;
  }
  const name = syncListName(p, entityId);
  const label = t('todo_sync.chip', { name });
  chip.className = 'hk-sync-chip';
  chip.setAttribute('title', label);
  chip.setAttribute('aria-label', label);
  // A plain span, not an `ha-assist-chip`: the row header is a <button>, and HA's
  // chip renders a button of its own, which would nest one inside the other.
  chip.innerHTML = `<ha-icon icon="mdi:swap-horizontal" class="hk-chip-ic"></ha-icon>${escapeHTML(name)}`;
}

/** A profile's collapsible **Sync to a to-do list** group: the list to sync the
 *  profile's tasks onto, plus what a change over there means here. There is no
 *  delete button — clearing the picker is the off switch, which is why the schema
 *  round-trips a cleared value to `''` rather than dropping the key. */
function profileSyncGroup(
  p: PanelHost,
  profile: Profile,
  initial: ProfileSync,
  onChange: (sync: ProfileSync) => void,
): HTMLElement {
  return itemCard({
    className: 'hk-sync-group',
    name: t('todo_sync.group'),
    isOpen: () => syncGroupExpanded(p, profile),
    setOpen: (open) => setSyncGroupExpanded(p, profile.id, open),
    fill: (body) => {
      const intro = document.createElement('div');
      intro.className = 'hk-settings-intro';
      intro.textContent = t('todo_sync.group_help');
      body.appendChild(intro);

      body.appendChild(
        p._makeForm(
          profileSyncSchema(p._ownTodoEntities),
          { ...initial },
          // Clearing the picker emits `undefined`, which JSON drops on the way to the
          // backend; normalizing to '' is what makes "switch the sync off" stick.
          (value) => onChange(toProfileSync(value)),
          {
            computeLabel: (s) => (s.name ? t('todo_sync.' + s.name) : ''),
            computeHelper: (s) =>
              s.name === 'vanish_as_completed' ? t('todo_sync.vanish_help') : '',
          },
        ),
      );
    },
  });
}

function addProfile(p: PanelHost): Promise<void> {
  const blank: Profile = {
    id: '',
    name: t('notify.new_profile'),
    filter: {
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
    },
    // No list picked: the sync does nothing until one is, and both switches
    // carry the defaults the backend normalizer would fill in.
    sync: { entity_id: '', two_way: true, vanish_as_completed: true },
  };
  // A failed add puts the list back. Kept, the blank row is off screen but rides on
  // every later save of the list, and a second Add sends 2 blanks (F03-2).
  return persistOptionList(p, 'profiles', [...(p._options?.profiles ?? []), blank], true, {
    expandLast: true,
    rollbackOnFailure: true,
  });
}

/** The notifications that would be left with no profile if *profileId* went.
 *
 *  This repeats `options.profile_removals_in_use` in the backend, which is the gate
 *  that actually refuses the save. Kept here so the panel does not offer a Delete
 *  whose only outcome is an error — the same reason `card-filter.ts` repeats
 *  `profiles.matches_filter`. That one needs a shared fixture to stay in step; this
 *  one is a single id comparison, so a fixture would cost more than it protects. */
function notificationsUsingProfile(p: PanelHost, profileId: string): Notification[] {
  return (p._options?.notifications ?? []).filter((n) => n.profile_id === profileId);
}

/** Ask before deleting a profile, or say why it cannot be deleted. */
function confirmDeleteProfile(p: PanelHost, profile: Profile): void {
  const blockers = notificationsUsingProfile(p, profile.id);
  if (blockers.length) {
    openBlockedDialog(
      p,
      t('confirm.profileInUseTitle', { name: profile.name }),
      t('confirm.profileInUseBody', {
        notifications: blockers.map((n) => n.name).join(', '),
      }),
    );
    return;
  }
  confirmDestructive(p, {
    title: t('confirm.deleteProfile', { name: profile.name }),
    confirmLabel: t('confirm.btn.deleteProfile'),
    onConfirm: () => void deleteProfile(p, profile.id),
  });
}

function deleteProfile(p: PanelHost, id: string): Promise<void> {
  p._itemExpanded.delete(id);
  p._itemExpanded.delete(syncKey(id));
  p._settingsSectionCollapsed.delete(syncKey(id));
  const next = (p._options?.profiles ?? []).filter((x) => x.id !== id);
  // A refused save has to put the row back: the pre-check above can be out of date
  // when a second admin binds a notification to this profile in the meantime.
  return persistOptionList(p, 'profiles', next, true, { rollbackOnFailure: true });
}

// ── notifications ───────────────────────────────────────────────────────────

/** Render the Settings → Notifications card: delivery bindings that each reference
 *  a profile and add targets/buttons/style — see the backend `notifier.py`. */
function renderNotifications(p: PanelHost, host: HTMLElement): void {
  const profiles = p._options?.profiles ?? [];
  const notifications = p._options?.notifications ?? [];
  settingsListSection(
    p,
    host,
    {
      id: 'hk-notifications',
      key: 'notifications',
      headingKey: 'notify.heading',
      helpKey: 'notify.help',
      count: notifications.length,
    },
    (body) => {
      // Only a phone gets the buttons, so the hint stays until one is available.
      if (!p._notifyTargets.some((tg) => tg.startsWith(MOBILE_TARGET_PREFIX))) {
        const alert = document.createElement('ha-alert');
        alert.setAttribute('alert-type', 'info');
        alert.textContent = t('notify.no_targets');
        body.appendChild(alert);
      }
      if (!notifications.length) {
        const alert = document.createElement('ha-alert');
        alert.setAttribute('alert-type', 'info');
        alert.textContent = t('notify.empty');
        body.appendChild(alert);
      }
      for (const notification of notifications) {
        body.appendChild(notificationEditor(p, notification, profiles));
      }
      const add = document.createElement('ha-button');
      add.id = 'hk-notify-add';
      add.className = 'hk-notify-add';
      setBtnWeight(add, 'secondary');
      add.textContent = t('notify.add');
      add.addEventListener('click', () => void addNotification(p));
      body.appendChild(add);
    },
  );
}

function notificationEditor(
  p: PanelHost,
  notification: Notification,
  profiles: Profile[],
): HTMLElement {
  // The row's live value. Test must send what the form shows, so it saves this rather
  // than trusting whatever the last debounced write happened to catch.
  let current: Notification = notification;
  let shown: Notification = notification;
  const listWith = (n: Notification): Notification[] => {
    const list = withChange(p._options?.notifications ?? [], shown, n);
    shown = n;
    return list;
  };

  return itemCard({
    className: 'hk-item-card',
    name: notification.name,
    // Reads `current`, not the argument, so the chip follows the icon picker while the
    // row is open. Collapsed, it is what makes the list a legend of the whole house.
    badge: () => notifyRowChip(current.icon, current.color),
    isOpen: () => p._itemExpanded.has(notification.id),
    setOpen: (open) => {
      if (open) p._itemExpanded.add(notification.id);
      else p._itemExpanded.delete(notification.id);
    },
    onTest: () =>
      testNotification(p, () => current, listWith, {
        // Widened to every task the profile owns, and floored with the all-clear, so
        // one press delivers in every profile state. A notification is set up before
        // anything is overdue, which is exactly when the old Test sent nothing.
        status: 'all',
        when_empty: 'all_clear',
      }),
    secondary: {
      host: p,
      state: () => secondaryState(p, current),
      run: () =>
        // Matches nothing on purpose, so the all-clear is what lands. This is the
        // half of the pair the live state is *not* showing.
        testNotification(p, () => current, listWith, {
          status: 'none',
          when_empty: 'all_clear',
        }),
    },
    onDelete: () =>
      confirmDestructive(p, {
        title: t('confirm.deleteNotification', { name: notification.name }),
        confirmLabel: t('confirm.btn.deleteNotification'),
        onConfirm: () => void deleteNotification(p, notification.id),
      }),
    fill: (body, nameSpan, repaint) => {
      // Three forms editing one notification, so the panel can put text between them:
      // what the chosen profile selects belongs under the profile picker, and the two
      // triggers belong under a heading that says what a trigger does (#313). Each
      // form keeps the other two halves in a closure, so whichever fires last still
      // writes the whole notification — the same arrangement `profileEditor` uses.
      const profileSchema = notificationProfileSchema(profiles);
      const deliverySchema = notificationDeliverySchema(p._notifyTargets);
      const triggerSchema = notificationTriggerSchema();
      const seed = notifyFormData(notification);
      let profileData = pickFormData(seed, profileSchema);
      let deliveryData = pickFormData(seed, deliverySchema);
      let triggerData = pickFormData(seed, triggerSchema);
      // Each form is authoritative for its own fields and no others, so the order the
      // three merge in cannot matter. Picking by schema rather than trusting the event
      // keeps a stray key out of the rebuild — the same reason the seeds are narrowed.
      const save = (): void => {
        current = notifyFormToNotification(notification.id, {
          ...pickFormData(profileData, profileSchema),
          ...pickFormData(deliveryData, deliverySchema),
          ...pickFormData(triggerData, triggerSchema),
        });
        persistDebounced(p, 'notifications', notification.id, () => listWith(current));
      };

      const labelling = {
        computeLabel: (s: { name: string }): string => {
          if (s.name === 'name') return t('field.name');
          if (s.name === 'profile_id') return t('notify.profile');
          return t('notify.' + s.name);
        },
        // Both fields do something the field name cannot say. A channel is
        // Android's word and means nothing on an iPhone. Its sound and Do Not
        // Disturb settings belong to the phone once the channel exists, so a later
        // urgency change does not move a channel that already exists. Critical
        // needs a permission on iOS.
        computeHelper: (s: { name: string }): string => {
          // The look pair is not self-evident and the chip cannot say it: Android
          // draws the icon only in the status bar, and ignores the color outright
          // from 12 on. Both facts are about the phone, not about this form.
          if (s.name === 'targets') return t('notify.targets_help');
          if (s.name === 'icon') return t('notify.icon_help');
          if (s.name === 'color') return t('notify.color_help');
          if (s.name === 'channel') return t('notify.channel_help');
          if (s.name === 'urgency') return t('notify.urgency_help');
          return '';
        },
      };

      const scope = notifyScopeLine(p, () => String(profileData.profile_id ?? ''));
      body.appendChild(
        p._makeForm(
          profileSchema,
          profileData,
          (value) => {
            profileData = value;
            if (typeof value.name === 'string') nameSpan.textContent = value.name;
            // `save` first: the footer reads `current`, so repainting before the
            // rebuild would state the profile this row had a moment ago.
            save();
            // Picking a different profile changes what this notification sends, and
            // which of the two test cards is the live one. Nothing else repaints the
            // row — the save above runs with `render: false`, and a later `set hass`
            // only pushes into `_liveHassEls` — so both are refreshed here.
            scope.repaint();
            repaint();
          },
          labelling,
        ),
      );
      body.appendChild(scope.el);
      body.appendChild(
        p._makeForm(deliverySchema, deliveryData, (value) => {
          deliveryData = value;
          save();
        }, labelling),
      );
      body.appendChild(
        notifyTriggerGroup(p, triggerSchema, triggerData, (value) => {
          triggerData = value;
          save();
        }, labelling),
      );
    },
  });
}

/**
 * The line under the profile picker naming what that profile selects, and the way to
 * go and change it.
 *
 * The profile is read out of `p._options` on every repaint rather than from the list
 * captured when the row rendered, so a filter edited in the Profiles card above is
 * picked up without a reload. A notification whose profile was deleted has nothing to
 * describe, and the line renders empty rather than guessing.
 */
function notifyScopeLine(
  p: PanelHost,
  profileId: () => string,
): { el: HTMLElement; repaint: () => void } {
  const el = document.createElement('div');
  el.className = 'hk-notify-scope';
  const repaint = (): void => {
    const profile = (p._options?.profiles ?? []).find((x) => x.id === profileId());
    if (!profile) {
      el.textContent = '';
      return;
    }
    const text = t('notify.profile_scope', {
      profile: profileLabel(profile, p._options?.profiles ?? []),
      scope: t(profileScopeKey(profile.filter)),
    });
    el.innerHTML = `<span>${escapeHTML(text)}</span>`;
    if (profile.id === BUILT_IN_ALL_TASKS_ID) return;
    el.innerHTML +=
      ` <button type="button" class="hk-linkish">${escapeHTML(t('notify.profile_edit'))}</button>`;
    el.querySelector('button')?.addEventListener('click', () => openProfile(p, profile.id));
  };
  repaint();
  return { el, repaint };
}

/**
 * Open the Profiles card at *profileId*, expanded, from the notification that uses it.
 *
 * The Profiles card is re-rendered before the navigation, not after: moving between
 * two Settings sections takes the `_patchSettingsSection` path, which deliberately
 * leaves the cards standing, so the newly expanded row would otherwise stay folded
 * until something else repainted it.
 *
 * The navigation *replaces*, the way the rail's own entries do. Both cards are on one
 * page and this is a lateral step along it, not a drill-in. Pushing costs the page:
 * Home Assistant treats the new history entry as a fresh panel navigation and builds
 * a new element, which folds every row again — including the one just opened.
 */
function openProfile(p: PanelHost, profileId: string): void {
  // Both the section and the row can be folded, and the link has to reveal the
  // profile either way. Folding the section again is the reader's own choice to make
  // afterwards, so it is cleared rather than restored.
  p._settingsSectionCollapsed.delete('profiles');
  p._itemExpanded.add(profileId);
  // Emptied first. `renderProfiles` appends its card, which costs nothing on a full
  // render because the host is new each time — but this call is out of band, and
  // appending a second card would leave the folded original in front of it, under the
  // same id.
  const host = p.shadowRoot?.getElementById('hk-profiles-host');
  if (host) {
    host.replaceChildren();
    renderProfiles(p, host);
  }
  p._navigate({ view: 'settings', detail: null, section: 'profiles' }, true);
  const card = p.shadowRoot?.getElementById('hk-profiles');
  if (card && typeof card.scrollIntoView === 'function') {
    card.scrollIntoView({ block: 'start', behavior: p._scrollBehavior() });
  }
}

/**
 * The two automatic triggers, under a heading saying what a trigger decides.
 *
 * Indented behind a rule with an eyebrow, the treatment the panel already gives a
 * dependent group. The caption is the whole point of the group: a user read
 * "Auto-send when overdue" as the filter that chooses the tasks, and got a digest of
 * tasks due months out (#313). The profile chooses the tasks; these choose the moment.
 */
function notifyTriggerGroup(
  p: PanelHost,
  schema: FormField[],
  data: Record<string, unknown>,
  onChange: (value: Record<string, unknown>) => void,
  labelling: {
    computeLabel: (s: { name: string }) => string;
    computeHelper?: (s: { name: string }) => string;
  },
): HTMLElement {
  const indent = document.createElement('div');
  indent.className = 'hk-indent';
  const body = document.createElement('div');
  body.className = 'hk-indent-body';
  const head = document.createElement('div');
  head.className = 'hk-indent-head';
  head.innerHTML =
    `<span class="hk-eyebrow accent">${escapeHTML(t('notify.triggers_heading'))}</span>` +
    `<span class="hk-indent-note">${escapeHTML(t('notify.triggers_help'))}</span>`;
  const docs = document.createElement('div');
  docs.className = 'hk-notify-trigger-docs';
  docs.innerHTML = t('notify.triggers_docs', { url: NOTIFY_AUTOMATION_DOCS_URL });
  body.append(head, p._makeForm(schema, data, onChange, labelling), docs);
  indent.appendChild(body);
  return indent;
}

/**
 * The label and availability of the test button beside Test, which offers whichever
 * of the two cards the live state is *not* about to send.
 *
 * With a task in the profile, Test delivers a real task card and the offer is the
 * all-clear. With none, Test can only deliver the all-clear, so the offer would be a
 * task card — and there is no task to build one from, which is what the button says
 * instead of pretending otherwise.
 *
 * The profile is read out of `p._options` rather than the list captured when the card
 * rendered, so a filter edited in the Profiles card above is picked up on the next
 * repaint. A notification whose profile was deleted has nothing to match against and
 * reads as empty; the service rejects that call with its own message anyway.
 */
function secondaryState(
  p: PanelHost,
  notification: Notification,
): { label: string; disabled: boolean; hint: string } {
  const profile = (p._options?.profiles ?? []).find((x) => x.id === notification.profile_id);
  const hasTask =
    !!profile &&
    profileHasAnyTask(p._tasks ?? [], profile.filter, p._hass?.devices, p._hass?.areas);
  return hasTask
    ? { label: t('notify.test_all_clear'), disabled: false, hint: '' }
    : { label: t('notify.test_a_task'), disabled: true, hint: t('notify.test_a_task_blocked') };
}

/**
 * Send this notification now, so the delivery just configured can be checked on the
 * phone without waiting for a task to come due.
 *
 * Pending edits are saved first: `home_keeper.notify` resolves the notification out of
 * stored options, so an unsaved channel or urgency would test the previous delivery
 * and quietly report success.
 *
 * `matched` is what says *which* card went out, not whether one did. Every caller here
 * passes `when_empty: 'all_clear'`, so something is always delivered: `matched > 0` is
 * a real task card, and `matched: 0` is the "All caught up" card. `sent` is no help
 * for this — it is the *task id* a walk surfaced, and a digest that delivered answers
 * `null` for it, which is how reading it as a count made every real delivery report
 * "no task is due" (#255).
 */
async function testNotification(
  p: PanelHost,
  current: () => Notification,
  listWith: (n: Notification) => Notification[],
  run: NotifyRunOptions,
): Promise<void> {
  const hass = p._hass;
  if (!hass) return;
  // A notification with no device has no place to send to, and the service refuses
  // it. Its error comes back through `call_service` in English, with advice about a
  // service field the panel does not show. Say it here in the panel language, and
  // send nothing (X09-2).
  if (!current().targets?.length) {
    toast(p, t('notify.test_no_target', { field: t('notify.targets') }));
    return;
  }
  // Test saves the row itself, so the armed autosave of the row has no work left.
  // Left armed, it fired during the reload that this save starts, and reported Not
  // saved for a value that was saved (X12-2).
  p._cancelDebounce(`notifications:${current().id}`);
  try {
    const before = { notifications: p._options?.notifications };
    const value = { notifications: listWith(current()) };
    // As in `persistOptionList`: a change that fails stays, so the next save sends it.
    p._options = { ...(p._options as HomeKeeperOptions), ...value };
    p._options = await queuedSetOptions(p, hass, value, before);
    const { matched } = await api.runNotification(hass, current().id, run);
    toast(p, matched > 0 ? t('notify.test_sent') : t('notify.test_all_clear_sent'));
  } catch (err) {
    toast(p, String((err as { message?: string })?.message || err));
  }
}

function addNotification(p: PanelHost): Promise<void> {
  const profiles = p._options?.profiles ?? [];
  // A profile of the user is the better first choice. The built-in one covers all.
  const first = profiles.find((x) => x.id !== BUILT_IN_ALL_TASKS_ID);
  const blank: Notification = {
    id: '',
    name: t('notify.new_name'),
    profile_id: first?.id ?? BUILT_IN_ALL_TASKS_ID,
    targets: p._notifyTargets.length ? [p._notifyTargets[0]] : [],
    actions: ['complete', 'snooze', 'open'],
    snooze_hours: 24,
    style: 'walk',
    channel: '',
    urgency: 'normal',
    icon: '',
    color: '',
    auto: { overdue: false, due_soon: false },
  };
  return persistOptionList(
    p,
    'notifications',
    [...(p._options?.notifications ?? []), blank],
    true,
    // Rolled back on failure, as a profile add is (F03-2).
    { expandLast: true, rollbackOnFailure: true },
  );
}

function deleteNotification(p: PanelHost, id: string): Promise<void> {
  p._itemExpanded.delete(id);
  const next = (p._options?.notifications ?? []).filter((n) => n.id !== id);
  return persistOptionList(p, 'notifications', next, true, { rollbackOnFailure: true });
}

// ── companions ──────────────────────────────────────────────────────────────

/** Render the Settings → Companions section: integrations that work with
 *  Home Keeper. *Connected* rows (self-registered, or a detected glue) deep-link
 *  to the companion's own options page; *Suggested* rows (a popular upstream is
 *  installed but its glue isn't) offer an install link and can be dismissed. */
function renderCompanions(p: PanelHost, host: HTMLElement): void {
  const all = p._companions ?? [];
  const tabs = p._panelTabs ?? [];
  const connected = [
    ...all.filter((c) => c.status === 'connected'),
    ...tabOwnersWithoutRow(all, tabs),
  ];
  const suggested = all.filter((c) => c.status === 'suggested');

  const card = document.createElement('ha-card');
  card.className = 'hk-form-card';
  card.id = 'hk-companions';
  const inner = document.createElement('div');
  inner.className = 'hk-form-inner';

  const sections: string[] = [
    `<div class="hk-form-title">${escapeHTML(t('companions.heading'))}</div>`,
    `<div class="hk-settings-intro">${escapeHTML(t('companions.help'))}</div>`,
    // Static link to the docs catalog of known companions/glue. Only the
    // template's `<a>` is trusted here — the URL is a constant, no user content.
    `<div class="hk-settings-intro">${t('companions.discover', { url: COMPANIONS_DOCS_URL })}</div>`,
  ];
  if (!connected.length && !suggested.length) {
    sections.push(`<ha-alert alert-type="info">${escapeHTML(t('companions.empty'))}</ha-alert>`);
  }
  if (connected.length) {
    sections.push(
      `<div class="hk-companion-group">${escapeHTML(t('companions.connected'))}</div>`,
      ...connected.map((c) => companionRow(c, tabsOf(tabs, c.domain))),
    );
  }
  if (suggested.length) {
    sections.push(
      `<div class="hk-companion-group">${escapeHTML(t('companions.suggested'))}</div>`,
      ...suggested.map((c) => companionRow(c, tabsOf(tabs, c.domain))),
    );
  }
  // Declarative companions close the card: Home Keeper runs them itself, so they
  // belong beside the integrations they stand in for. Always rendered, empty or not,
  // so a first-time reader learns they exist.
  sections.push(declarativeSection(p));
  inner.innerHTML = sections.join('');
  card.appendChild(inner);
  host.appendChild(card);
  wireCompanions(p, inner);
  wireTabSwitches(p, inner, tabs);
  wireDeclarativeSection(p, inner);
}

/** The panel tabs that the companion *domain* owns. */
function tabsOf(tabs: PanelTabInfo[], domain: string): PanelTabInfo[] {
  return tabs.filter((tab) => tab.companion === domain);
}

/**
 * A connected row for each companion that owns a tab but did not call
 * `register_companion`, so each tab has a row with its switch.
 */
function tabOwnersWithoutRow(all: Companion[], tabs: PanelTabInfo[]): Companion[] {
  const known = new Set(all.map((c) => c.domain));
  const rows: Companion[] = [];
  for (const tab of tabs) {
    if (known.has(tab.companion)) continue;
    known.add(tab.companion);
    rows.push({ domain: tab.companion, name: tab.companion, icon: tab.icon, status: 'connected' });
  }
  return rows;
}

/**
 * Build the "Show <title> tab" switch of each panel tab into its row. A switch is an
 * `ha-form` with 1 boolean field, named by the tab id.
 */
function wireTabSwitches(p: PanelHost, root: HTMLElement, tabs: PanelTabInfo[]): void {
  root.querySelectorAll<HTMLElement>('.hk-comp-tab-switch').forEach((slot) => {
    const tab = tabs.find((x) => x.id === slot.dataset.panelTabId);
    if (!tab) return;
    const hidden = p._options?.hidden_panel_tabs ?? [];
    const form = p._makeForm(
      [{ name: tab.id, selector: { boolean: {} } }],
      { [tab.id]: !hidden.includes(tab.id) },
      (value) => {
        if (tab.id in value) void setTabShown(p, tab.id, Boolean(value[tab.id]));
      },
      { computeLabel: () => t('companions.showTab', { title: tab.title }) },
    );
    slot.appendChild(form);
  });
}

/** Show or hide a panel tab: write the `hidden_panel_tabs` option, then draw again. */
async function setTabShown(p: PanelHost, id: string, shown: boolean): Promise<void> {
  if (!p._hass) return;
  const current = p._options?.hidden_panel_tabs ?? [];
  const hidden_panel_tabs = shown
    ? current.filter((x) => x !== id)
    : [...current.filter((x) => x !== id), id];
  try {
    await queuedSetOptions(p, p._hass, { hidden_panel_tabs }, { hidden_panel_tabs: current });
    await p._refresh();
  } catch (err) {
    toast(p, String((err as { message?: string })?.message || err));
    await p._refresh();
  }
}

/** One companion row's HTML (icon, name + status chip, description, actions, and a
 *  switch for each panel tab it owns). Takes no `PanelHost`: a row is a pure function
 *  of the companion it describes. */
function companionRow(c: Companion, tabs: PanelTabInfo[] = []): string {
  const icon = escapeHTML(c.icon || 'mdi:puzzle');
  const chipLabel = c.status === 'connected' ? t('companions.chip.connected') : t('companions.chip.suggested');
  const chipClass = c.status === 'connected' ? 'hk-comp-connected' : 'hk-comp-suggested';
  // The main button (Configure or Install) is always last, so it sits at the right
  // edge of every row and the main buttons line up down the list.
  const actions: string[] = [];
  if (c.status !== 'connected') {
    actions.push(
      `<ha-button ${btnAttrs('tertiary')} class="hk-comp-dismiss" data-domain="${escapeHTML(c.domain)}">${escapeHTML(t('companions.dismiss'))}</ha-button>`,
    );
  }
  if (c.docs_url) {
    actions.push(
      `<ha-button ${btnAttrs('tertiary')} class="hk-comp-docs" data-url="${escapeHTML(c.docs_url)}">${escapeHTML(t('companions.docs'))}</ha-button>`,
    );
  }
  actions.push(
    c.status === 'connected'
      ? `<ha-button ${btnAttrs('secondary')} class="hk-comp-configure" data-domain="${escapeHTML(c.configure_domain || c.domain)}">${escapeHTML(t('companions.configure'))}</ha-button>`
      : `<ha-button ${btnAttrs('secondary')} class="hk-comp-install" data-url="${escapeHTML(c.install_url || '')}">${escapeHTML(t('companions.install'))}</ha-button>`,
  );
  const desc = c.description
    ? `<div class="hk-companion-desc">${escapeHTML(c.description)}</div>`
    : '';
  return `
      <div class="hk-companion">
        <ha-icon class="hk-companion-ic" icon="${icon}"></ha-icon>
        <div class="hk-companion-body">
          <div class="hk-companion-name">
            ${escapeHTML(c.name)}
            <ha-assist-chip class="${chipClass}" label="${escapeHTML(chipLabel)}"></ha-assist-chip>
            ${
              tabs.length
                ? `<ha-assist-chip class="hk-comp-tab" label="${escapeHTML(t('companions.chip.panelTab'))}"></ha-assist-chip>`
                : ''
            }
          </div>
          ${desc}
          ${tabs
            .map(
              (tab) =>
                `<div class="hk-comp-tab-switch" data-panel-tab-id="${escapeHTML(tab.id)}"></div>`,
            )
            .join('')}
        </div>
        <div class="hk-companion-actions">${actions.join('')}</div>
      </div>`;
}

/** Wire a companion section's Configure / Install / Docs / Dismiss buttons. */
function wireCompanions(p: PanelHost, root: HTMLElement): void {
  root.querySelectorAll<HTMLElement>('.hk-comp-configure').forEach((b) =>
    b.addEventListener('click', () => {
      const domain = b.dataset.domain;
      if (domain) navigateTo(`/config/integrations/integration/${domain}`);
    }),
  );
  root.querySelectorAll<HTMLElement>('.hk-comp-install, .hk-comp-docs').forEach((b) =>
    b.addEventListener('click', () => {
      const url = b.dataset.url;
      // Defense in depth: the backend already restricts docs_url to http(s), but
      // only open externally-supplied links with a safe scheme regardless.
      if (url && /^https?:\/\//i.test(url)) window.open(url, '_blank', 'noopener');
    }),
  );
  root.querySelectorAll<HTMLElement>('.hk-comp-dismiss').forEach((b) =>
    b.addEventListener('click', () => {
      const domain = b.dataset.domain;
      if (domain) void dismissCompanion(p, domain);
    }),
  );
}

/** The label of an export row: a Home Keeper name, or the companion name. */
function sourceLabel(source: ExportSource): string {
  if (source.kind === 'companion') return source.name;
  if (source.kind === 'home_keeper') return t('transfer.source.hk');
  return t(`transfer.source.${source.kind}`);
}

/** The line after an export: the rows the file holds, and the companions it lacks. */
export function exportedLine(held: ExportSource[], missing: ExportSource[]): string {
  const line = t('transfer.exported', { parts: tlist(held.map(sourceLabel)) });
  if (!missing.length) return line;
  return `${line} ${t('transfer.exportMissing', { parts: tlist(missing.map(sourceLabel)) })}`;
}

/** The "Bundle only" tag. A phone shows the short text: only CSS picks it. */
function bundleTag(): string {
  return [
    `<span class="hk-transfer-tag">`,
    `<span class="hk-wide-text">${escapeHTML(t('transfer.bundleOnly'))}</span>`,
    `<span class="hk-narrow-text">${escapeHTML(t('transfer.bundleShort'))}</span>`,
    `</span>`,
  ].join('');
}

/** A button label with a long text and a short one for a phone. */
function twoWidthLabel(wide: string, narrow: string): string {
  return (
    `<span class="hk-wide-text">${escapeHTML(t(wide))}</span>` +
    `<span class="hk-narrow-text">${escapeHTML(t(narrow))}</span>`
  );
}

/** 1 checkbox row of the export list. */
function sourceRow(source: ExportSource, picked: Record<string, boolean>, busy: boolean): string {
  const help =
    source.kind === 'companion'
      ? t('transfer.source.companionHelp')
      : source.kind === 'home_keeper'
        ? t('transfer.source.hkHelp')
        : t(`transfer.source.${source.kind}Help`);
  const on = isPicked(source, picked);
  return [
    `<label class="hk-transfer-check">`,
    `<input type="checkbox" data-transfer-source="${escapeHTML(source.key)}"`,
    `${on ? ' checked' : ''}${source.fixed || busy ? ' disabled' : ''}>`,
    `<span class="hk-transfer-check-text">`,
    `<span class="hk-transfer-check-name">${escapeHTML(sourceLabel(source))}`,
    source.bundleOnly ? bundleTag() : '',
    `</span>`,
    `<span class="hk-transfer-check-sub">${escapeHTML(help)}</span>`,
    `</span></label>`,
  ].join('');
}

/**
 * Settings -> Import and export: save the checked sources to a file, read a file
 * back, and export the appliance report.
 *
 * The export lists Home Keeper, each companion that joins the export, the files and
 * the settings. "Export data" saves a YAML file of the checked data rows. "Export
 * bundle" saves a zip file with the files too, and the settings if that row is on.
 *
 * The import half is deliberately two steps. An import writes tasks and appliances
 * wholesale, and the file is often one somebody generated rather than typed, so the
 * panel will not apply a document it has not first shown the consequences of:
 * Preview runs the same call with `dry_run` set, and Import stays disabled until a
 * preview of *exactly this input* came back clean.
 */
function renderTransfer(p: PanelHost, host: HTMLElement): void {
  const card = document.createElement('ha-card');
  card.className = 'hk-form-card';
  card.id = 'hk-transfer';
  const inner = document.createElement('div');
  inner.className = 'hk-form-inner';

  const state = p._transfer;
  const busy = state.busy;
  const hasInput = !!state.file || !!state.text.trim();
  // A *preview* of this exact input is what licenses Import, so the report has to be
  // a dry run as well as clean. A finished import leaves a clean report behind too,
  // and treating that as permission left Import live afterwards: a second press
  // silently ran the whole document again. That is harmless for a document keyed by
  // id or external_id, which upserts — but a document carrying two records of the
  // same name creates both on the first press and then cannot tell them apart on the
  // second, so the reward for pressing a lit button twice was an ambiguity error
  // about records the first press had just made.
  const ready = !!state.report?.ok && !!state.report?.dry_run && hasInput;

  const sources = exportSources(p._companions ?? []);
  const exporting = state.exporting;
  const yamlInclude = exportInclude(sources, state.picked, 'yaml');
  const bundleInclude = exportInclude(sources, state.picked, 'bundle');

  inner.innerHTML = [
    `<div class="hk-form-title">${escapeHTML(t('transfer.heading'))}</div>`,
    // The whole help line is the link, so the markup lives here and the locale holds
    // plain text. That is one fewer unescaped interpolation on this card, not only a
    // shorter sentence.
    `<div class="hk-settings-intro"><a href="${TRANSFER_DOCS_URL}" target="_blank" rel="noopener noreferrer">${escapeHTML(t('transfer.help'))}</a></div>`,

    `<div class="hk-transfer-group">${escapeHTML(t('transfer.exportHeading'))}</div>`,
    `<div class="hk-settings-intro">${escapeHTML(t('transfer.exportHelp'))}</div>`,
    `<div class="hk-transfer-checks">`,
    ...sources.map((source) => sourceRow(source, state.picked, exporting)),
    `</div>`,
    `<div class="hk-transfer-actions">`,
    `<ha-button id="transfer-export" ${btnAttrs('secondary')}`,
    `${exporting || !yamlInclude ? ' disabled' : ''}>`,
    `${twoWidthLabel('btn.exportYaml', 'btn.exportYamlShort')}</ha-button>`,
    `<ha-button id="transfer-export-bundle" ${btnAttrs('secondary')}`,
    `${exporting || !bundleInclude ? ' disabled' : ''}>`,
    `${twoWidthLabel('btn.exportBundle', 'btn.exportBundleShort')}</ha-button>`,
    `</div>`,
    exporting
      ? `<div class="hk-transfer-exported">${escapeHTML(t('transfer.working'))}</div>`
      : state.exported
        ? `<div class="hk-transfer-exported" role="status">${escapeHTML(state.exported)}</div>`
        : '',

    `<div class="hk-transfer-group">${escapeHTML(t('transfer.importHeading'))}</div>`,
    `<div class="hk-settings-intro">${escapeHTML(t('transfer.importHelp'))}</div>`,
    `<div class="hk-transfer-actions">`,
    `<ha-button id="transfer-pick" ${btnAttrs('secondary')}${busy ? ' disabled' : ''}>`,
    `${escapeHTML(t('btn.chooseFile'))}</ha-button>`,
    state.filename
      ? `<span class="hk-transfer-file">${escapeHTML(state.filename)}</span>`
      : '',
    state.file
      ? `<ha-button id="transfer-clear" ${btnAttrs('tertiary')}${busy ? ' disabled' : ''}>` +
        `${escapeHTML(t('btn.clearFile'))}</ha-button>`
      : '',
    `</div>`,
    // A chosen bundle or a large file goes to the backend as it is, so there is no
    // text to show. The box comes back when the file is cleared. The box is a native
    // textarea: HA loads `ha-textarea` lazily and nothing on this panel loads it, so on
    // a fresh load an `ha-textarea` did not show until another HA page loaded it.
    state.file
      ? ''
      : [
          `<label class="hk-transfer-label" for="transfer-text">`,
          `${escapeHTML(t('transfer.documentLabel'))}</label>`,
          `<textarea id="transfer-text" class="hk-note-input" rows="6"`,
          ` aria-describedby="transfer-text-help"${busy ? ' disabled' : ''}></textarea>`,
          `<div class="hk-transfer-helper" id="transfer-text-help">`,
          `${escapeHTML(t('transfer.documentHelp'))}</div>`,
        ].join(''),
    state.error
      ? `<ha-alert class="hk-transfer-error" alert-type="error">${escapeHTML(
          state.error,
        )}</ha-alert>`
      : '',
    reportBlock(state.report, p._companions ?? []),
    state.hasSettings
      ? [
          `<label class="hk-transfer-optin">`,
          `<input type="checkbox" id="transfer-settings"`,
          `${state.includeSettings ? ' checked' : ''}${busy ? ' disabled' : ''}>`,
          `<span>${escapeHTML(t('transfer.includeSettings'))}</span></label>`,
        ].join('')
      : '',
    `<div class="hk-transfer-actions">`,
    `<ha-button id="transfer-preview" ${btnAttrs('secondary')}`,
    `${busy || !hasInput ? ' disabled' : ''}>`,
    `${escapeHTML(t(busy ? 'transfer.working' : 'btn.preview'))}</ha-button>`,
    `<ha-button id="transfer-import" ${btnAttrs('primary')}`,
    `${busy || !ready ? ' disabled' : ''}>`,
    `${escapeHTML(t('btn.importData'))}</ha-button>`,
    `</div>`,

    // The third export on this card, and the one that is not a backup. It sits
    // here rather than on the Appliances tab because the question it answers
    // ("give me a file of my data") is the question this whole card answers, and
    // because the difference between it and the export above only reads when the
    // two are side by side. Its blurb is doing that work, so it gets a group of
    // its own rather than a third button on somebody else's row.
    `<div class="hk-transfer-group">${escapeHTML(t('transfer.reportHeading'))}</div>`,
    `<div class="hk-settings-intro">${escapeHTML(t('transfer.reportHelp'))}</div>`,
    `<div class="hk-transfer-actions">`,
    `<ha-button id="transfer-report" ${btnAttrs('secondary')}>`,
    `${escapeHTML(t('btn.exportApplianceReport'))}</ha-button></div>`,
  ].join('');

  card.appendChild(inner);
  host.appendChild(card);
  wireTransfer(p, inner);
}

/** The label of a row of the preview table. */
function reportRowLabel(row: ReportRow): string {
  if (row.kind === 'companion') return row.name;
  if (row.kind === 'section') return t(`transfer.part.${row.key}`);
  return t(`transfer.source.${row.kind}`);
}

/** 1 problem as a list item: its path, then its message. */
function problemItem(problem: ImportProblem): string {
  return (
    `<li class="${problem.severity}"><code>${escapeHTML(problem.path)}</code> ` +
    `${escapeHTML(problem.message)}</li>`
  );
}

/** The notes of a row: the counts that do not fit a column, then its problems. */
function rowNotes(row: ReportRow): string {
  const facts: string[] = [];
  if (row.history) facts.push(t('transfer.count_history', { n: row.history }));
  if (row.unchanged) facts.push(t('transfer.unchanged', { n: row.unchanged }));
  return [
    ...facts.map((fact) => `<div class="hk-transfer-fact">${escapeHTML(fact)}</div>`),
    row.problems.length
      ? `<ul class="hk-transfer-problems">${row.problems.map(problemItem).join('')}</ul>`
      : '',
  ].join('');
}

/**
 * The preview's verdict: 1 table row per part of the document, with what would
 * change and the problems of that part. A problem that no part holds is listed
 * below the table.
 *
 * Below 700px the Notes cell of each row moves below its counts. Only CSS does it.
 */
function reportBlock(report: ImportReport | null, companions: Companion[]): string {
  if (!report) return '';
  const rows = reportRows(report, companions);
  const other = otherProblems(report, rows);
  const verdict = reportVerdict(report);
  const body = rows
    .map(
      (row) =>
        `<tr data-part="${escapeHTML(row.key)}">` +
        `<th scope="row">${escapeHTML(reportRowLabel(row))}</th>` +
        `<td class="hk-num">${row.created}</td>` +
        `<td class="hk-num">${row.kind === 'files' ? '' : row.updated}</td>` +
        `<td class="hk-transfer-notes">${rowNotes(row)}</td></tr>`,
    )
    .join('');
  return [
    `<div class="hk-transfer-report">`,
    `<ha-alert alert-type="${verdict.type}">`,
    escapeHTML(t(verdict.key)),
    `</ha-alert>`,
    `<div class="hk-transfer-table"><table class="hk-transfer-counts">`,
    `<thead><tr><th scope="col">${escapeHTML(t('transfer.col.part'))}</th>`,
    `<th scope="col" class="hk-num">${escapeHTML(t('transfer.col.new'))}</th>`,
    `<th scope="col" class="hk-num">${twoWidthLabel('transfer.col.updated', 'transfer.col.updatedShort')}</th>`,
    `<th scope="col" class="hk-transfer-notes">${escapeHTML(t('transfer.col.notes'))}</th>`,
    `</tr></thead><tbody>${body}</tbody></table></div>`,
    other.length
      ? `<ul class="hk-transfer-problems hk-transfer-other">${other.map(problemItem).join('')}</ul>`
      : '',
    `</div>`,
  ].join('');
}

/** Drop the preview: it described an input that is gone. */
function dropReport(p: PanelHost): void {
  p._transfer.report = null;
  p._transfer.error = '';
}

function wireTransfer(p: PanelHost, root: HTMLElement): void {
  root.querySelector('#transfer-export')?.addEventListener('click', () => {
    void p._exportData();
  });
  root.querySelector('#transfer-export-bundle')?.addEventListener('click', () => {
    void p._exportBundle();
  });
  root.querySelector('#transfer-report')?.addEventListener('click', () => {
    void p._exportApplianceReport();
  });
  root.querySelector('#transfer-preview')?.addEventListener('click', () => {
    void p._previewImport();
  });
  root.querySelector('#transfer-import')?.addEventListener('click', () => {
    // An import changes the records that match, and the only way back is the export
    // taken before. So say what it will write, and that the export is the backup.
    const report = p._transfer.report;
    const totals = importTotals(report ? reportRows(report, p._companions) : []);
    confirmDestructive(p, {
      title: t('confirm.importTitle'),
      confirmLabel: t('btn.importData'),
      body: `${t('confirm.importCounts', totals)}\n${t('confirm.importWarn')}`,
      onConfirm: () => void p._runImport(),
    });
  });
  root.querySelectorAll<HTMLInputElement>('input[data-transfer-source]').forEach((box) => {
    box.addEventListener('change', () => {
      p._transfer.picked = { ...p._transfer.picked, [box.dataset.transferSource ?? '']: box.checked };
      p._transfer.exported = '';
      p._render();
    });
  });
  root.querySelector<HTMLInputElement>('#transfer-settings')?.addEventListener('change', (e) => {
    // The preview was of an import with the other setting, so it stops being an
    // answer. The offer stays: it belongs to the file, not to the report.
    p._transfer.includeSettings = (e.target as HTMLInputElement).checked;
    dropReport(p);
    p._render();
  });
  root.querySelector('#transfer-clear')?.addEventListener('click', () => {
    p._transfer.file = null;
    p._transfer.filename = '';
    p._transfer.hasSettings = false;
    p._transfer.includeSettings = false;
    dropReport(p);
    p._render();
  });

  const text = root.querySelector<HTMLTextAreaElement>('#transfer-text');
  if (text) {
    text.value = p._transfer.text;
    text.addEventListener('input', () => {
      p._transfer.text = text.value;
      // The report described the *previous* text, so it stops being an answer the
      // moment a character changes. Dropping it here is what stops Import applying a
      // document on the strength of a preview of something else.
      dropReport(p);
      p._transfer.filename = '';
      // Toggle the buttons in place rather than re-rendering: a render would rebuild
      // the textarea and take the caret with it, mid-paste.
      const preview = root.querySelector('#transfer-preview');
      const run = root.querySelector('#transfer-import');
      if (preview) preview.toggleAttribute('disabled', !text.value.trim());
      if (run) run.setAttribute('disabled', '');
      root.querySelector('.hk-transfer-report')?.remove();
      // The error alert is a sibling of the report, not part of it, so it needs
      // taking down by name. Leaving it up outlived its text: a refusal for a
      // document too large stayed on screen while the reader pasted a smaller one,
      // still saying the file was too big.
      root.querySelector('.hk-transfer-error')?.remove();
      root.querySelector('.hk-transfer-file')?.remove();
    });
  }

  // A small text file is read in the browser and put into the same box the user
  // could have typed into. A bundle, or a text file over the websocket limit, goes to
  // the upload view as it is (`transfer-view.fileRoute`).
  const picker = document.createElement('input');
  picker.type = 'file';
  // Extensions carry the weight: plenty of systems report a .yaml file as
  // application/octet-stream. .json stays because YAML is a superset of JSON, so
  // an export written before the format was YAML still reads.
  picker.accept = '.yaml,.yml,.json,.zip,application/yaml,application/json,application/zip';
  picker.style.display = 'none';
  picker.addEventListener('change', () => {
    const file = picker.files?.[0];
    picker.value = '';
    if (!file) return;
    const state = p._transfer;
    dropReport(p);
    state.hasSettings = false;
    state.includeSettings = false;
    // Check the size before the read. A file over the limit can never be sent, and
    // reading a large one into the text box can stop the tab (F03-4).
    const route = fileRoute(file);
    if (route === 'too_large') {
      state.error = t('transfer.fileTooLarge', { mb: fileLimitMb(file) });
      p._render();
      return;
    }
    if (route === 'upload') {
      state.file = file;
      state.filename = file.name;
      state.text = '';
      p._render();
      return;
    }
    file.arrayBuffer().then(
      (buffer) => {
        const contents = decodeText(new Uint8Array(buffer));
        if (contents === null) {
          // A binary file that is not a bundle. Its bytes do not go into the box.
          state.error = t('transfer.notText');
          p._render();
          return;
        }
        state.file = null;
        state.text = contents;
        state.filename = file.name;
        state.error = '';
        p._render();
      },
      // A read can fail (the file moved, or the browser refused it). Say so, rather
      // than leave the card as it was with no message (F03-4).
      (err: unknown) => {
        state.error = t('transfer.readFailed', {
          error: String((err as { message?: string })?.message || err),
        });
        p._render();
      },
    );
  });
  root.appendChild(picker);
  root.querySelector('#transfer-pick')?.addEventListener('click', () => picker.click());
}

/** Hide a suggested companion by persisting its domain to dismissed_companions. */
async function dismissCompanion(p: PanelHost, domain: string): Promise<void> {
  if (!p._hass) return;
  const current = p._options?.dismissed_companions ?? [];
  if (current.includes(domain)) return;
  const dismissed_companions = [...current, domain];
  try {
    const shown = { dismissed_companions: current };
    await queuedSetOptions(p, p._hass, { dismissed_companions }, shown);
    await p._refresh();
  } catch (err) {
    toast(p, String((err as { message?: string })?.message || err));
  }
}

// ── hydration ───────────────────────────────────────────────────────────────

/**
 * Build the Settings tab's live components into their four hosts, mark the card the
 * URL names, and wire the two ways into a section plus the phone's way back out.
 */
export function wireSettings(p: PanelHost, root: ShadowRoot): void {
  // Forms.
  const settingsHost = root.getElementById('hk-settings-host');
  if (settingsHost) renderSettingsForm(p, settingsHost);
  const profilesHost = root.getElementById('hk-profiles-host');
  if (profilesHost) renderProfiles(p, profilesHost);
  const notificationsHost = root.getElementById('hk-notifications-host');
  if (notificationsHost) renderNotifications(p, notificationsHost);
  const companionsHost = root.getElementById('hk-companions-host');
  if (companionsHost) renderCompanions(p, companionsHost);
  const transferHost = root.getElementById('hk-transfer-host');
  if (transferHost) renderTransfer(p, transferHost);

  // Mark the card the URL names, so the phone rules can show that one and hide its
  // five siblings without CSS having to compare two attribute values. This is a
  // fact about the route, not about the viewport, so it is set at every width.
  if (p._view === 'settings') {
    const current = settingsSectionList(p).find((s) => s.key === p._settingsSection);
    root.querySelectorAll('.hk-settings-col ha-card').forEach((card) => {
      card.classList.toggle('hk-sec-current', !!current && card.id === current.card);
    });
  }

  // Both ways into a section navigate, so the URL always says which one is open.
  // The rail is a lateral move along one page, so it replaces; an index row is a
  // drill-in from a list, so it pushes and Back returns to the list. On a wide
  // screen the whole page is showing, so a rail click also scrolls its card into
  // view — guarded because jsdom does not implement `scrollIntoView`.
  root.querySelectorAll<HTMLElement>('.hk-rail-link').forEach((link) =>
    link.addEventListener('click', () => {
      const section = link.dataset.section as SettingsSection | undefined;
      if (section) p._navigate({ view: 'settings', detail: null, section }, true);
      const card = link.dataset.rail ? root.getElementById(link.dataset.rail) : null;
      if (card && typeof card.scrollIntoView === 'function') {
        card.scrollIntoView({ block: 'start', behavior: p._scrollBehavior() });
      }
    }),
  );
  root.querySelectorAll<HTMLElement>('.hk-index-row').forEach((row) =>
    row.addEventListener('click', () => {
      const section = row.dataset.section as SettingsSection | undefined;
      if (section) p._navigate({ view: 'settings', detail: null, section });
      // A drill-in opens a screen, so it opens at the top of one. Worth saying out
      // loud now that the page is patched rather than rebuilt: nothing else moves
      // the scroll, so an index read halfway down would open a section halfway down.
      const top = root.querySelector<HTMLElement>('.hk-toolbar');
      if (top && typeof top.scrollIntoView === 'function') {
        top.scrollIntoView({ block: 'start' });
      }
    }),
  );
  root.getElementById('settings-back')?.addEventListener('click', () => p._closeSettingsSection());
}
