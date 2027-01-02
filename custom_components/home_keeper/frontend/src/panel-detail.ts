/**
 * The detail page region: the full page a task or an appliance opens on, the sections
 * an appliance's sub-tabs switch between (parts, related tasks, documents, about,
 * sub-devices, history), the small row/link/id primitives they are built from, and
 * the wiring that makes a detail page live.
 *
 * `wireDetail` owns the whole detail branch of `_hydrate`, early return included: it
 * answers *whether the panel's hydration stops here*. A task page is a page of its
 * own and stops; an appliance page is rendered beside the appliance list and carries
 * on into the list wiring — which is why the shared handlers (`.detail-open`, the
 * device chips) must not be wired from both places for one render.
 *
 * `link`, `row`, `idRow` and `wirePartIcons` take no `PanelHost`: they are pure
 * functions of their arguments (or of the DOM they are handed).
 */

import * as api from './api';
import { openDocument, openPartFile, documentIcon, documentLabel, signedFileKey } from './documents';
import { t, tn } from './i18n';
import { markdownBlock } from './markdown';
import {
  isLowPart,
  partPlace,
  stockHolder,
  stockUsers,
  type PartOn,
  type PartPlace,
} from './parts-overview';
import {
  areaChip,
  assetManagedChip,
  consumableChip,
  deviceChip,
  isManagedAssetOrphan,
  isManagedOrphan,
  managedChip,
  onActivate,
  sourceOwnedTask,
  stepsChip,
  tagChip,
  taskChipsHtml,
  virtualDeviceChip,
  wireDeviceChips,
  wirePartChips,
} from './panel-chips';
import { declarativeCompanionFor, openDeclarativeForm } from './panel-declarative';
import { confirmDestructive, openBlockedDialog } from './panel-dialogs';
import { completionGroupsFor, historyBody, setIcon, wireHistory } from './panel-history';
import { deferMenu, wireSkipHistoryRows } from './panel-defer';
import type { PanelHost } from './panel-host';
import { openLabelDialog } from './panel-labels';
import {
  MDI_CONSUMABLE,
  MDI_EDIT,
  MDI_MINUS,
  MDI_OPEN_IN_NEW_ICON,
  MDI_PLUS,
  MDI_WEAR,
} from './panel-icons';
import { assetAncestry } from './panel-lists';
import { taskHeadPhotosHtml } from './panel-photo-markup';
import { stepsSection, stepsTabCount, wireSteps } from './panel-steps';
import { photosSection, wireTaskPhotos } from './panel-task-photos';
import {
  consumableLinkLabel,
  consumableOptions,
  documentOptions,
  storeLinkLabel,
} from './panel-task-form';
import { partBackstopLabel, partCountsUses, taskFormIsEmpty } from './forms';
import type { Asset, Part, Task } from './types';
import {
  STOCK_SETTLE_MS,
  initialStock,
  stockDelta,
  stockPending,
  stockStep,
  type StockState,
} from './stock-stepper';
import {
  ASSET_TABS,
  HK_DOMAIN,
  areaName,
  assetForTask,
  assetLockedFields,
  assetPartsLocked,
  assetSummary,
  effectiveAreaId,
  btnAttrs,
  copyText,
  assetTitle,
  dueLabel,
  escapeHTML,
  formatDate,
  formatDateTime,
  formatDue,
  formatQuantity,
  intervalText,
  isBuyTask,
  isCompletedOneOff,
  isMonitoredDormant,
  navigateTo,
  partStockButtonStep,
  partStockStep,
  recurrenceSummary,
  round1,
  safeFileHref,
  safeHref,
  scanRequired,
  setDueTime,
  typedStock,
  countedProgress,
  isPausedPartTask,
  isUseTask,
  statusChipHtml,
  useCountLabel,
  useProgress,
  assetDeleteBody,
  taskDeleteBody,
  taskHomeName,
  tasksForAsset,
  toast,
  type AssetTab,
  TASK_TABS,
  type TaskTab,
} from './utils';

export function detailView(p: PanelHost): string {
  const d = p._detail;
  if (!d) return '';
  if (d.kind === 'task') {
    const task = p._tasks.find((x) => x.id === d.id);
    if (!task) return missingDetail(p, `task:${d.id}`);
    return taskDetail(p, task);
  }
  const asset = p._assets.find((x) => x.id === d.id);
  if (!asset) return missingDetail(p, `asset:${d.id}`);
  return assetDetail(p, asset);
}

/** A spinner while the panel loads again to look for the item, then the gone alert. */
function missingDetail(p: PanelHost, key: string): string {
  if (p._detailLookup === key) {
    return `<div class="hk-loading"><ha-spinner size="large"></ha-spinner></div>`;
  }
  return `<ha-alert alert-type="warning">${escapeHTML(t('detail.gone'))}</ha-alert>`;
}

/** Render a URL as a clickable anchor that opens in the browser (new tab). A
 *  non-http(s) value is shown as inert text (no href) — defence-in-depth against a
 *  `javascript:` URI that escapeHTML can't neutralise in an href. */
function link(url: string): string {
  const safe = escapeHTML(url);
  const href = safeHref(url);
  return href
    ? `<a href="${href}" target="_blank" rel="noopener">${safe}</a>`
    : `<span>${safe}</span>`;
}

/** One label/value row, omitted entirely when the value is empty. */
function row(label: string, value?: string | null, isHtml = false): string {
  if (value == null || value === '') return '';
  return `<div class="hk-detail-row"><span class="k">${escapeHTML(label)}</span><span class="v">${
    isHtml ? value : escapeHTML(value)
  }</span></div>`;
}

/**
 * A detail row carrying an object's id, with a button that copies it.
 *
 * Every `home_keeper.*` service identifies its target by this id, and until now it
 * appeared nowhere in the UI — so anyone automating against the services had to dig
 * a uuid out of a `list_tasks` response first. The services take the object's *name*
 * too, which covers most cases; the id is what settles the rest, where two things
 * share a name and only the id says which one you mean.
 */
function idRow(id: string | null | undefined, compact = false): string {
  if (!id) return '';
  const copy = `<ha-icon-button class="hk-copy" data-copy="${escapeHTML(
    id,
  )}" label="${escapeHTML(t('btn.copyId'))}" title="${escapeHTML(
    t('btn.copyId'),
  )}"><ha-icon icon="mdi:content-copy"></ha-icon></ha-icon-button>`;
  // Parts and documents are already dense rows, and an id is a footnote on them:
  // the compact form drops the label and the divider and tucks the id under the
  // name, so the list keeps its shape. A task or appliance page has a details card
  // with room for a labelled row like any other field.
  if (compact) {
    return `<div class="hk-id-inline"><code>${escapeHTML(id)}</code>${copy}</div>`;
  }
  return `<div class="hk-detail-row hk-id-row"><span class="k">${escapeHTML(
    t('detail.id'),
  )}</span><span class="v"><code>${escapeHTML(id)}</code>${copy}</span></div>`;
}

/** A human-readable line for a sensor task's binding, with live progress when the
 *  bound entity's current value is known: usage shows "consumed / target (entity)";
 *  threshold shows "entity: current (cmp value)"; state shows "entity: current
 *  (= wanted)"; template shows "entity: current (the Jinja source)". Falls back to the
 *  binding alone when the reading is unavailable. */
function sensorProgress(p: PanelHost, task: Task): string {
  const s = task.sensor;
  if (!s) return '';
  const state = p._hass?.states?.[s.entity_id];
  const raw = state
    ? s.attribute
      ? (state.attributes?.[s.attribute] as unknown)
      : state.state
    : undefined;
  const entity = s.entity_id;
  // State mode compares strings, so it must read `raw` before the numeric coercion
  // below turns a perfectly good `on` into NaN.
  if (s.mode === 'state') {
    const cond = `= ${s.state ?? ''}`;
    return raw == null || raw === ''
      ? `${entity} (${cond})`
      : `${entity}: ${String(raw)} (${cond})`;
  }
  // Availability reads the *absence* of a value, so it also has to come before the
  // numeric coercion. Three-way, mirroring `sensor_watcher.read_availability_status`:
  // an entity that is not in the state machine at all is "not found", which is
  // neither the arm signal nor a healthy reading.
  if (s.mode === 'availability') {
    if (!state) return t('sensor.availabilityMissing', { entity });
    const gone = raw == null || raw === '' || raw === 'unavailable' || raw === 'unknown';
    return t(gone ? 'sensor.availabilityUnavailable' : 'sensor.availabilityAvailable', { entity });
  }
  // Template comes before the numeric coercion for the same reason the two above do:
  // the condition is the Jinja source, not a number, and without a case of its own it
  // fell through to the meter and read "Target 0 (sensor.x)" — a task described as a
  // meter it is not. The source is shown because it *is* the whole condition; nothing
  // else on this page says what the task is watching for.
  if (s.mode === 'template') {
    // Built inline rather than from a locale key, the same way `state` and `threshold`
    // above are: the line is the entity, its reading and the condition in brackets,
    // and there is no word in it to translate.
    const cond = String(s.template ?? '');
    return raw == null || raw === ''
      ? `${entity} (${cond})`
      : `${entity}: ${String(raw)} (${cond})`;
  }
  const reading = raw == null || raw === '' ? NaN : Number(raw);
  if (s.mode === 'threshold') {
    const cond = `${s.comparison ?? ''} ${s.value ?? ''}`.trim();
    return Number.isNaN(reading)
      ? `${entity} (${cond})`
      : `${entity}: ${reading} (${cond})`;
  }
  // usage / meter
  const target = s.target ?? 0;
  const unit = s.unit ? ` ${s.unit}` : '';
  if (!Number.isNaN(reading) && s.baseline != null) {
    const consumed = Math.max(0, reading - s.baseline);
    return t('sensor.usageProgress', {
      consumed: `${round1(consumed)}${unit}`,
      target: `${target}${unit}`,
      entity,
    });
  }
  return t('sensor.usageTarget', { target: `${target}${unit}`, entity });
}

/** The meter's fill as an accessible bar, plus the time-backstop line when the
 *  task carries one. Rendered as HTML under the sensor row on the detail page:
 *  "how far through the interval am I" is the whole state of a usage task, and a
 *  bar reads it at a glance in a way "120 of 300 used" does not. Empty for a
 *  threshold or state task (neither has an interval to be partway through) or when
 *  the bound entity has no numeric reading. */
function sensorProgressBar(p: PanelHost, task: Task): string {
  const s = task.sensor;
  // Allowlist usage rather than excluding threshold: a mode added later must not
  // silently inherit the meter bar and render "0 of 0".
  if (!s || s.mode !== 'usage') return '';
  const parts: string[] = [];
  const state = p._hass?.states?.[s.entity_id];
  const raw = state ? (s.attribute ? state.attributes?.[s.attribute] : state.state) : undefined;
  const reading = raw == null || raw === '' ? NaN : Number(raw);
  const target = Number(s.target) || 0;
  if (!Number.isNaN(reading) && s.baseline != null && target > 0) {
    const consumed = Math.max(0, reading - s.baseline);
    const pct = Math.max(0, Math.min(100, (consumed / target) * 100));
    const label = t('sensor.usageRemaining', {
      // Clamped like the bar. A due task keeps counting past its target until it is
      // done, and "-50 h to go" reads as nonsense (F07-9).
      remaining: `${round1(Math.max(0, target - consumed))}${s.unit ? ` ${s.unit}` : ''}`,
    });
    parts.push(
      `<div class="hk-meter" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${Math.round(
        pct,
      )}" aria-label="${escapeHTML(label)}"><span style="width:${pct.toFixed(1)}%"></span></div>` +
        `<div class="hk-meter-note">${escapeHTML(label)}</div>`,
    );
  }
  if (s.also_every) {
    const every = intervalText(s.also_every.interval, s.also_every.unit);
    parts.push(
      `<div class="hk-meter-note">${escapeHTML(
        s.combinator === 'all'
          ? t('sensor.backstopAll', { every })
          : t('sensor.backstopAny', { every }),
      )}</div>`,
    );
  }
  return parts.join('');
}

function historySection(p: PanelHost, kind: 'task' | 'asset', id: string): string {
  const groups = completionGroupsFor(p, kind, id);
  return `
      <div class="hk-section">${escapeHTML(t('btn.history'))}</div>
      <ha-card class="hk-detail-card"><div class="hk-detail-inner hk-hist-body">${historyBody(p, groups)}</div></ha-card>`;
}

function taskDetail(p: PanelHost, task: Task): string {
  const statusChip = statusChipHtml(task, p._hass, {
    counted: countedProgress(task, p._assets, p._tasks),
  });
  // From a task the chip means "the appliance this work is about", so it opens the
  // appliance page. It falls back to the device page when no appliance claims the
  // device, and says so with a trailing mark.
  const dev = task.device_id
    ? deviceChip(p, task.device_id, assetForTask(task, p._assets)?.id)
    : '';
  // The task's *effective* area — its own, else its device's — so the page explains
  // which "Group by → Area" section the task lands in. When it's inherited, the
  // device chip sits right beside it and shows where it came from.
  const area = areaChip(p, task);
  const tag = tagChip(p, task);
  // What completing this takes off the shelf, and what is left. It rides with the
  // descriptive chips because that is what it is: a fact about the work, read at
  // the moment the Done button above it would spend those spares.
  const consumable = consumableChip(p, task);
  const managed = managedChip(p, task);
  const taskChips = taskChipsHtml(task);
  const mb = task.managed_by;

  // Source-owned tasks (reconciler-derived wear parts, synced problem sensors) are
  // managed by their source; the panel offers no edit/delete for them. A *manual*
  // consumable link (part.manual) is user-owned, so it stays editable/deletable.
  const sourceOwned = sourceOwnedTask(task);
  const orphaned = isManagedOrphan(p, task);
  // Duplicate opens the *create* form prefilled with a copy of this task — the answer
  // to a row of near-identical tasks that differ by a sensor and a name (#279). A task
  // Home Keeper doesn't own can't be copied, but it keeps a greyed button that says so
  // when pressed rather than silently missing one, the same treatment a
  // completion-blocked Done gets.
  //
  // Secondary, the same weight as Edit: the two are peer actions on this task, both
  // non-destructive and both opening the same drawer, so drawing one quieter would
  // rank them. It also keeps the live button plainly distinct from the greyed one —
  // at tertiary weight, "Duplicate" as bare text and "Duplicate" disabled differ only
  // by the shade of the label, which is not a difference anyone should have to squint
  // for. The row still reads at three weights (#262): Done fills, Edit and Duplicate
  // are tonal, Delete recedes to red text.
  //
  // `d-dup` must keep its `d-` prefix: `_openerKeyFor` reads it to hand the keyboard
  // back to this button when the drawer closes.
  //
  // A non-admin cannot save a task with a template sensor: the form sends the
  // template binding back, and the backend refuses it for a non-admin. So that user
  // gets no Edit and no Duplicate on such a task.
  const templateLocked = p._readOnly() && task.sensor?.mode === 'template';
  const dupBtn = templateLocked
    ? ''
    : p._canDuplicate(task)
      ? `<ha-button ${btnAttrs('secondary')} class="d-dup">${escapeHTML(t('btn.duplicate'))}</ha-button>`
      : p._blockedDuplicate(task);
  // A declarative-companion task is made by a declarative companion Home Keeper
  // holds itself, so its `managed_by` names the companion ("Device Pulse") over Home
  // Keeper's own config entry. The captions below read that as a foreign
  // integration and sent the user nowhere: "Edit in Device Pulse" opened the Home
  // Keeper integration page, and "Delete from Device Pulse instead" named a place
  // that does not exist (#231). The declarative companion's own editor is the
  // honest destination for everything the task's Edit form leaves out.
  // A view-only user does not get it: the declarative companion editor is admin-only.
  const companion = declarativeCompanionFor(p, task);
  const companionBtn =
    companion && !p._readOnly()
    ? `<ha-button ${btnAttrs('secondary')} class="d-edit-companion" data-spec-id="${escapeHTML(
        companion.id,
      )}">${escapeHTML(t('btn.editCompanion'))}</ha-button>`
    : '';
  // Say why Edit and Delete are missing rather than just omitting them. Withholding
  // both silently left a wear-part task's page reading "<task name> / Done" and
  // nothing else, which looks like a surface that forgot to render — the managed
  // path a few lines below has always explained itself.
  //
  // Only when nothing else on the page already does. A synced problem sensor carries
  // its owner's own `completion_prompt` ("Synced from binary_sensor.x — it clears
  // when the originating integration resolves it"), which says the same thing with
  // the specifics; adding a generic line above it would just be saying it twice.
  let manage =
    sourceOwned && !mb?.completion_prompt
      ? `<span class="hk-managed-info">${escapeHTML(t('managed.sourceOwned'))}</span>`
      : '';
  // A source-owned task offers no Edit and no Delete, but it still gets the greyed
  // Duplicate: "you can't copy this either, and here is why" is information the
  // sourceOwned caption above doesn't carry.
  // A label only links to this page, so every task gets one, a managed task too. It is
  // benign, so it sits before Delete, as Duplicate does.
  const labelBtn = qrLabelButton();
  manage = `${dupBtn}${sourceOwned ? labelBtn : ''}${manage}`;
  if (!sourceOwned) {
    // A companion declares what it owns through `managed_by.locked_fields`, and the
    // form drops every one of them. Claim the lot and the drawer opens with no rows in
    // it, which is a button that does nothing — so withhold Edit and say who owns the
    // task instead. Only for a managed task: without a `managed_by` there is nobody to
    // name, and an empty form would be a bug elsewhere rather than an owner's choice.
    //
    // Still withheld when the owner is orphaned. `locked_fields` is stored on the task,
    // so the form stays empty whether or not the integration is still loaded; Delete
    // comes back on its own below, which is the cleanup path an orphan needs.
    const fullyLocked =
      !!mb && taskFormIsEmpty(task, consumableOptions(p, task), documentOptions(p, task), p._tags);
    const editBtn = fullyLocked
      ? `<span class="hk-managed-info">${escapeHTML(
          t('managed.allLocked', { name: mb.display_name }),
        )}</span>`
      : templateLocked
        ? ''
        : `<ha-button ${btnAttrs('secondary')} class="d-edit">${escapeHTML(t('btn.edit'))}</ha-button>`;
    // Deletion protection only holds while the owner is present. Once orphaned
    // (owner uninstalled/disabled), the Delete button returns so the user can
    // clean the task up — otherwise "delete it from X instead" points nowhere.
    //
    // An auto-created buy reminder is editable but never deletable: the backend
    // refuses every delete, because the reconciler makes it again while the part is
    // low. Say how it ends instead of a Delete that fails after it leaves the page
    // (F07-2).
    const deleteBtn = isBuyTask(task)
      ? `<span class="hk-managed-info">${escapeHTML(t('managed.buyReminder'))}</span>`
      : mb?.deletion_protected && !orphaned
        ? `<span class="hk-managed-info">${escapeHTML(
            companion
              ? t('managed.deleteFromCompanion', { name: companion.name })
              : t('managed.deleteBlocked', { name: mb.display_name }),
          )}</span>`
        : `<ha-button ${btnAttrs('danger')} class="d-del">${escapeHTML(t('btn.delete'))}</ha-button>`;
    // "Edit in X" deep link when config_entry_id resolves to a loaded domain. Home
    // Keeper's own domain is never that link: the panel the button sits in *is* that
    // integration's UI, so a task it owns offers Edit companion above instead.
    const domain = mb?.config_entry_id ? p._entryDomains[mb.config_entry_id] : null;
    // The integration page is for admins only, so a view-only user does not get it.
    const openInBtn =
      domain && domain !== HK_DOMAIN && !orphaned && !p._readOnly()
        ? `<ha-button ${btnAttrs('tertiary')} class="d-open-in" data-domain="${escapeHTML(domain)}">${escapeHTML(t('btn.openInIntegration', { name: mb!.display_name }))}</ha-button>`
        : '';
    // Duplicate sits between Edit and Delete: it is a non-destructive sibling of Edit,
    // and putting a benign action past a destructive one reads badly.
    manage = `${editBtn}${dupBtn}${companionBtn}${labelBtn}${deleteBtn}${openInBtn}`;
  }

  // When orphaned, explain why deletion is now allowed; otherwise show the
  // managing integration's optional completion hint.
  const completionHint =
    orphaned && mb
      ? `<div class="hk-managed-prompt">${escapeHTML(t('managed.orphanCleanup', { name: mb.display_name }))}</div>`
      : mb?.completion_prompt
        ? `<div class="hk-managed-prompt">${escapeHTML(mb.completion_prompt)}</div>`
        : '';

  const monitored = isMonitoredDormant(task);
  const completedOneOff = isCompletedOneOff(task);
  const due = monitored
    ? t('due.monitored')
    : completedOneOff
      ? t('form.task.completedOn', { date: formatDateTime(task.last_completed, p._lang()) })
      : task.next_due
        ? // With a set due time (#438), a date at that time shows without it.
          formatDue(task.next_due, setDueTime(p._options), p._lang())
        : // A use task has no due date and never will, so "-" reads as a date that is
          // missing. `dueLabel` answers "Counting" for exactly this case, which is what
          // every list row already shows — the detail page said something else.
          dueLabel(task, undefined, p._hass);
  // Nothing to mark done while the task is monitored — its owner or the sensor
  // watcher arms it when the condition fires (a battery goes low, a device stops
  // answering) — or once a one-off is already completed. A completion-blocked task
  // (a synced problem sensor) keeps a *disabled* Done that, on click, explains its
  // source clears it (the managed completion prompt also shows below).
  // A scan-locked task lands on the same disabled-Done treatment: the tap explains
  // that the tag is the way in.
  const doneBtn = monitored || completedOneOff
    ? ''
    : mb?.completion_blocked || scanRequired(task)
      ? p._blockedDone('d-done-blocked-wrap', task, 'primary')
      : `<ha-button ${btnAttrs('primary')} class="d-done">${escapeHTML(t('btn.done'))}</ha-button>`;
  // Snooze and Skip hang off a caret beside Done rather than sitting as buttons of
  // their own: they are the exceptions to the one action a task page is really for,
  // and three peers would read as three equal choices. Done keeps its own hit
  // target, so it never costs an extra tap or changes meaning.
  const doneSplit = deferMenu(p, task, doneBtn);
  // Notes get an inline editor right on the detail page: they're long-form prose
  // that renders as Markdown, so authoring deserves a full-width box with a live
  // preview rather than one cramped row among the schedule fields. (For a
  // problem-sensor task it's the *only* way in — its full edit dialog is
  // suppressed — and the note persists across the mirror being cleared, re-armed,
  // even deleted and recreated, so it's there next time the problem fires.) A note
  // its owning integration has locked stays read-only.
  const notesEditable = !(mb?.locked_fields ?? []).includes('notes');
  const notes = p._notesCardBody(
    { kind: 'task', id: task.id },
    task.notes || '',
    notesEditable,
    task.source?.problem_sensor ? t('note.placeholder') : t('note.placeholderMd'),
  );
  // The same sub-tabs the appliance page has, for the same reason: three stacked
  // cards made the history a screen away on a phone, and a page that reads like
  // the appliance page is one less layout to learn. Schedule first — what the task
  // is and when it is next due — with the notes and the history one tap off.
  const bodies: Record<TaskTab, string> = {
    // Photos first: the one thing on this tab that shows what the work is and where.
    schedule: `
      ${photosSection(p, task)}
      <div class="hk-section">${escapeHTML(t('detail.schedule'))}</div>
      <ha-card class="hk-detail-card"><div class="hk-detail-inner">
        ${row(t('field.recurrence_type'), recurrenceSummary(task))}
        ${task.recurrence_type === 'sensor' ? row(t('field.sensor_entity_id'), sensorProgress(p, task)) : ''}
        ${task.recurrence_type === 'sensor' ? sensorProgressBar(p, task) : ''}
        ${row(t('detail.nextDue'), due)}
        ${row(t('field.consumable_links'), consumableLinkLabel(p, task), true)}
        ${row(t('field.store'), storeLinkLabel(p, task), true)}
        ${idRow(task.id)}
      </div></ha-card>`,
    steps: stepsSection(p, task),
    notes: `
      <div class="hk-section">${escapeHTML(t('field.notes'))}</div>
      <ha-card class="hk-detail-card"><div class="hk-detail-inner">${notes}</div></ha-card>`,
    history: historySection(p, 'task', task.id),
  };
  const tab = p._taskTab();
  // The cover sits beside the name: the photo is what tells a person which gap in
  // which ceiling this task means. The photo of the last completion sits beside it,
  // so the page shows the result too (#399).
  const cover = taskHeadPhotosHtml(p, task);
  // Above everything, and only on a task that is off. A switched-off task is absent
  // from the to-do list, the calendar, its own entities, every profile and every
  // announcement, so the page that still shows a schedule has to say why none of it
  // is happening. Enable is the panel's only half of the switch: turning a task off
  // is a service call, usually from an automation, and this is the way back from one
  // aimed at the wrong task.
  // The wear task of a part with no interval is off until the part needs it again. The
  // backend refuses Enable on it, so its banner names the field to set, with no button.
  const disabledBanner = isPausedPartTask(task, p._assets)
    ? `<ha-alert alert-type="info" class="hk-disabled-banner hk-paused-part">
        ${escapeHTML(t('tasks.pausedPartBanner', { field: t('field.replace_interval') }))}
      </ha-alert>`
    : task.enabled === false
      ? `<ha-alert alert-type="warning" class="hk-disabled-banner">
          ${escapeHTML(t('tasks.disabledBanner'))}
          <ha-button slot="action" ${btnAttrs('primary')} class="d-enable">${escapeHTML(
            t('btn.enable'),
          )}</ha-button>
        </ha-alert>`
      : '';
  return `
      ${disabledBanner}
      <ha-card class="hk-detail-card hk-asset-head"><div class="hk-detail-inner${cover ? ' hk-head-with-cover' : ''}">
        ${cover}
        <div class="hk-head-main">
        <div class="hk-detail-title">${escapeHTML(task.name)}</div>
        <div class="hk-chips">${statusChip}${stepsChip(p, task)}${dev}${area}${tag}${consumable}${taskChips}${managed}</div>
        <div class="hk-detail-actions">
          ${doneSplit}
          ${manage}
        </div>
        ${completionHint}
        </div>
      </div>
      <nav class="hk-subtabs" aria-label="${escapeHTML(task.name)}">${taskSubtabs(p, task, tab)}</nav>
      </ha-card>
      <div class="hk-subtab-body">${bodies[tab]}</div>`;
}

/** The task detail's sub-tab strip: Schedule, Steps with how many are done, Notes, and
 *  History with how many entries it holds. */
function taskSubtabs(p: PanelHost, task: Task, current: TaskTab): string {
  const counts: Record<TaskTab, number | string | null> = {
    schedule: null,
    steps: stepsTabCount(p, task),
    notes: null,
    history: (task.completions?.length ?? 0) + (task.skips?.length ?? 0),
  };
  const labels: Record<TaskTab, string> = {
    schedule: t('detail.schedule'),
    steps: t('steps.title'),
    notes: t('field.notes'),
    history: t('btn.history'),
  };
  return TASK_TABS.map((tab) => {
    const n = counts[tab];
    const count = n ? `<span class="hk-subtab-count">${escapeHTML(String(n))}</span>` : '';
    return `<button class="hk-subtab${tab === current ? ' active' : ''}" data-tab="${tab}"
        ${tab === current ? 'aria-current="page"' : ''}>${escapeHTML(labels[tab])}${count}</button>`;
  }).join('');
}

function assetDetail(p: PanelHost, asset: Asset): string {
  const kindChip =
    asset.kind === 'virtual'
      ? virtualDeviceChip(p, asset)
      : asset.device_id
        ? deviceChip(p, asset.device_id)
        : '';
  const parentChip = asset.parent_asset_id
    ? `<ha-assist-chip label="${escapeHTML(
        '↳ ' + assetAncestry(p, asset.parent_asset_id),
      )}"></ha-assist-chip>`
    : '';
  const title = assetTitle(asset, p._hass?.devices);
  const cost = asset.cost != null ? String(asset.cost) : '';
  // Structured (HA-wired) fields first, then the free-form metadata entries.
  const meta = (asset.metadata || [])
    .map((m) =>
      m.value ? row(m.label, m.type === 'link' ? link(m.value) : m.value, m.type === 'link') : '',
    )
    .join('');
  const details = [
    row(t('field.manufacturer'), asset.manufacturer),
    row(t('field.model'), asset.model),
    row(t('field.serial_number'), asset.serial_number),
    row(t('field.area_id'), areaName(p._hass?.areas, effectiveAreaId(asset, p._hass?.devices))),
    row(t('field.cost'), cost),
    meta,
    idRow(asset.id),
  ].join('');
  const detailsCard = details
    ? `<div class="hk-section">${escapeHTML(t('detail.about'))}</div>
         <ha-card class="hk-detail-card"><div class="hk-detail-inner">${details}</div></ha-card>`
    : '';
  // An integration may own an appliance the way it owns a task: it writes the
  // fields it names and keeps them in step. The chip says who, and the line under
  // the actions says what is theirs and what is still the user's — a battery pool
  // whose name and part list come from Battery Notes still has every count set here.
  const owner = asset.managed_by;
  const managedChipHtml = assetManagedChip(p, asset);
  const locked = assetLockedFields(asset);
  // The owner writes the name, so Edit would open a drawer over a field the next
  // reconcile rewrites, and Delete would remove an appliance the owner recreates.
  // Archive is untouched: hiding an appliance is the user's call whoever owns it.
  const ownsIdentity = Boolean(owner) && locked.has('name');
  // Deletion protection holds only while the owner is present. Once the owner is
  // gone (uninstalled, disabled), the backend lets the user delete the appliance,
  // so Delete comes back, as it does for a task.
  const orphaned = isManagedAssetOrphan(p, asset);
  const managedInfo =
    owner && ownsIdentity
      ? `<span class="hk-managed-info">${escapeHTML(
          t('managed.assetOwned', { name: owner.display_name }),
        )}</span>`
      : '';
  // Every appliance write is admin-only. A view-only user gets the page with no Edit,
  // Archive, Restore or Delete, and a chip that says why. A label stays: it only prints.
  const readOnly = p._readOnly();
  const editBtn = ownsIdentity || readOnly
    ? ''
    : `<ha-button ${btnAttrs('primary')} class="d-edit">${escapeHTML(t('btn.edit'))}</ha-button>`;
  const deleteBtn = (ownsIdentity && !orphaned) || readOnly
    ? ''
    : `<ha-button ${btnAttrs('danger')} class="d-del">${escapeHTML(t('btn.delete'))}</ha-button>`;
  const archived = Boolean(asset.archived_at);
  const labelBtn = qrLabelButton();
  const archiveOrRestoreBtn = readOnly
    ? ''
    : archived
      ? `<ha-button ${btnAttrs('secondary')} class="d-restore">${escapeHTML(t('btn.restore'))}</ha-button>`
      : `<ha-button ${btnAttrs('secondary')} class="d-archive">${escapeHTML(t('btn.archive'))}</ha-button>`;
  const viewOnlyChip = readOnly
    ? `<ha-assist-chip class="hk-archived hk-view-only" label="${escapeHTML(
        t('chip.viewOnly'),
      )}"><ha-icon slot="icon" icon="mdi:lock" class="hk-chip-ic"></ha-icon></ha-assist-chip>`
    : '';
  const archivedNote = archived
    ? `<div class="hk-managed-prompt">${escapeHTML(
        t('detail.archivedOn', { date: formatDate(asset.archived_at, p._lang()) }),
      )}</div>`
    : '';
  // Seven stacked sections made an appliance a page you scrolled rather than read,
  // and the section you wanted was rarely the first one. They become sub-tabs, each
  // a URL of its own so Back leaves a sub-tab like any other destination. The
  // section builders are unchanged — only one of them renders at a time.
  const bodies: Record<AssetTab, string> = {
    parts: partsSection(p, asset),
    tasks: relatedTasksSection(p, asset),
    documents: documentsSection(p, asset),
    details: `${detailsCard}${p._assetNotesSection(asset)}`,
    related: `${subdevicesSection(p, asset)}${relatedDevicesSection(p, asset)}`,
    history: historySection(p, 'asset', asset.id),
  };
  const tab = p._assetTab();
  // An empty section still gets its tab: a tab that came and went with its contents
  // would move every other tab under the cursor as an appliance gains a document.
  const body =
    bodies[tab] ||
    `<ha-alert alert-type="info">${escapeHTML(t('appliance.tabEmpty'))}</ha-alert>`;
  return `
      <ha-card class="hk-detail-card hk-asset-head"><div class="hk-detail-inner">
        <div class="hk-detail-title">${escapeHTML(title)}</div>
        <div class="hk-chips">${kindChip}${parentChip}${managedChipHtml}${viewOnlyChip}</div>
        ${archivedNote}
        <div class="hk-detail-actions">
          ${editBtn}
          ${archiveOrRestoreBtn}
          ${labelBtn}
          ${deleteBtn}
          ${managedInfo}
        </div>
      </div>
      <nav class="hk-subtabs" aria-label="${escapeHTML(asset.name)}">${assetSubtabs(p, asset, tab)}</nav>
      </ha-card>
      <div class="hk-subtab-body">${body}</div>`;
}

/** The appliance detail's sub-tab strip, each tab carrying how much it holds. */
function assetSubtabs(p: PanelHost, asset: Asset, current: AssetTab): string {
  const counts: Record<AssetTab, number | null> = {
    parts: asset.parts?.length ?? 0,
    tasks: tasksForAsset(asset, p._tasks).length,
    documents: asset.documents?.length ?? 0,
    details: null,
    // The same 2 lists the tab body shows, so the count never names rows that the
    // body leaves out (F07-4).
    related: p._assets.filter((a) => a.parent_asset_id === asset.id).length +
      relatedDeviceChips(p, asset).length,
    // Entries, as the task page counts them, not one per related task: a task with
    // no history adds 0, and a task with 40 completions adds 40 (F07-8).
    history: completionGroupsFor(p, 'asset', asset.id).reduce(
      (n, g) => n + (g.completions?.length ?? 0) + (g.skips?.length ?? 0),
      0,
    ),
  };
  // Short labels: six tabs and their counts have to fit a strip that is already
  // sharing the row with the appliance list. The sections themselves keep their
  // fuller headings ("Parts & wear items"), which is where the room for them is.
  const labels: Record<AssetTab, string> = {
    parts: t('tab.parts'),
    tasks: t('tab.tasks'),
    documents: t('tab.documents'),
    details: t('detail.about'),
    related: t('tab.related'),
    history: t('btn.history'),
  };
  return ASSET_TABS.map((tab) => {
    const n = counts[tab];
    const count = n ? `<span class="hk-subtab-count">${escapeHTML(String(n))}</span>` : '';
    return `<button class="hk-subtab${tab === current ? ' active' : ''}" data-tab="${tab}"
        ${tab === current ? 'aria-current="page"' : ''}>${escapeHTML(labels[tab])}${count}</button>`;
  }).join('');
}

/** The appliance's documents (manuals/warranties/receipts). Both kinds render as a
 *  real anchor that opens in a new tab: an external link uses its own URL, an
 *  uploaded file a **pre-signed** one (`_signFiles` mints it and fills the `href` in;
 *  the `data-sign` key says which file the anchor points at). Never a JS-only handler
 *  — see the `documents.ts` header for why (issue #164). */
function documentsSection(p: PanelHost, asset: Asset): string {
  const docs = asset.documents || [];
  if (!docs.length) return '';
  const rows = docs
    .map((d) => {
      const name = escapeHTML(documentLabel(d));
      // Decorative: the anchor's text already names the document, and `pointer-events:
      // none` keeps the glyph from being anything a tap could land on *instead* of the
      // link.
      const open = `<ha-icon class="hk-doc-ext" icon="${MDI_OPEN_IN_NEW_ICON}" aria-hidden="true"></ha-icon>`;
      let inner: string;
      if (d.kind === 'file') {
        // The signed href may not be minted yet on a first paint; until it lands the
        // anchor keeps `tabindex` + the JS fallback wired in `wireDetailActions`.
        const key = signedFileKey({ kind: 'document', assetId: asset.id, id: d.id || '' });
        const href = p._signedFiles.getByKey(key);
        inner = `<a class="hk-doc-file" tabindex="0" data-sign="${escapeHTML(key)}" data-doc="${escapeHTML(
          d.id || '',
        )}"${href ? ` href="${safeFileHref(href)}"` : ''} target="_blank" rel="noopener noreferrer" title="${name}">${name}${open}</a>`;
      } else {
        // A link with no usable URL renders as plain text rather than an anchor to
        // nowhere: now that these *look* clickable, an empty href would reload the
        // panel on tap, which is worse than obviously-inert text.
        const href = safeHref(d.url);
        inner = href
          ? `<a class="hk-doc-file" href="${href}" target="_blank" rel="noopener noreferrer" title="${name}">${name}${open}</a>`
          : name;
      }
      return `<div class="hk-detail-row hk-doc-row"><span class="k"><ha-icon
          icon="${documentIcon(d)}"></ha-icon></span><span class="v">${inner}${idRow(
            d.id,
            true,
          )}</span></div>`;
    })
    .join('');
  return `<div class="hk-section">${escapeHTML(t('section.documents'))}</div>
      <ha-card class="hk-detail-card"><div class="hk-detail-inner">${rows}</div></ha-card>`;
}

/**
 * The line that says where a part is kept, or nothing. `spot` draws only the text about a
 * spot inside the area. The area of the appliance reads quieter than a place of its own.
 */
export function placeLine(place: PartPlace | null, show: 'text' | 'spot' = 'text'): string {
  const text = place?.[show];
  if (!text) return '';
  const title = t(place.inherited ? 'part.applianceArea' : 'parts.group.location');
  return `<div class="hk-part-place${place.inherited ? ' inherited' : ''}" title="${escapeHTML(
    title,
  )}"><ha-icon icon="mdi:map-marker-outline" aria-hidden="true"></ha-icon><span>${escapeHTML(
    text,
  )}</span></div>`;
}

/** A part and its appliance as text: "Filter (Fridge)". */
export function partOnLabel(p: PanelHost, { asset, part }: PartOn): string {
  return t('part.onAppliance', {
    part: part.name,
    appliance: assetTitle(asset, p._hass?.devices),
  });
}

/** The line that says which part holds the stock of *part*, or which parts use its stock.
 *  Each name opens that part. Empty for a part that shares nothing. */
export function stockShareLine(p: PanelHost, asset: Asset, part: Part): string {
  const held = stockHolder(p._assets, asset, part);
  const shares = held.part !== part;
  const others = shares ? [held] : stockUsers(p._assets, asset.id, part.id);
  if (!others.length) return '';
  const links = others.map((on) => {
    const href = p._hrefFor({
      view: 'appliances',
      detail: { kind: 'asset', id: on.asset.id, tab: 'parts', part: on.part.id },
    });
    return `<a class="hk-part-link" href="${safeHref(href)}" data-asset-id="${escapeHTML(
      on.asset.id,
    )}" data-part-id="${escapeHTML(on.part.id ?? '')}">${escapeHTML(partOnLabel(p, on))}</a>`;
  });
  return `<div class="hk-part-share"><ha-icon icon="mdi:link-variant" aria-hidden="true"></ha-icon><span>${escapeHTML(
    t(shares ? 'part.stockOf' : 'part.stockFor'),
  )} ${links.join(', ')}</span></div>`;
}

/** Say which parts use the stock of *parts*, and that they stop the delete. True when
 *  there is one. Home Keeper refuses such a delete, so the panel does not offer it. */
export function blockedByStockUsers(
  p: PanelHost,
  label: string,
  assets: readonly Asset[],
  held: readonly PartOn[],
): boolean {
  for (const on of held) {
    const users = stockUsers(assets, on.asset.id, on.part.id);
    if (!users.length) continue;
    openBlockedDialog(
      p,
      label,
      t('confirm.stockUsed', {
        part: on.part.name,
        users: users.map((user) => partOnLabel(p, user)).join(', '),
      }),
    );
    return true;
  }
  return false;
}

function partsSection(p: PanelHost, asset: Asset): string {
  const parts = asset.parts || [];
  // The owner writes the part list itself: which parts exist and what each one is.
  // The counts stay the user's, so every stock control below is untouched — only
  // Add part and the "what this part is for" line change.
  const partsLocked = assetPartsLocked(asset);
  // A view-only user reads the parts: every part write and `adjust_part_stock` are
  // admin-only, so the stock shows as a chip and the row has no Edit.
  const readOnly = p._readOnly();
  const chip = (label: string, cls = ''): string =>
    `<ha-assist-chip class="${cls}" label="${escapeHTML(label)}"></ha-assist-chip>`;
  const rows = parts
    .map((part, i) => {
      const isWear = part.type === 'wear';
      // Subtitle: the descriptive, identity bits (part number, vendor, cost).
      const sub: string[] = [];
      if (part.part_number) sub.push(part.part_number);
      if (part.vendor) sub.push(part.vendor);
      if (part.cost != null) sub.push(String(part.cost));
      const subLine = sub.length
        ? `<div class="hk-part-sub">${escapeHTML(sub.join(' · '))}</div>`
        : '';
      // The status a part is read for — how often it is replaced, when it last was,
      // and how many spares are left — is the same three questions for every part,
      // so each gets a fixed cell. On a wide screen the cells line up into columns
      // and the list becomes a table that can be scanned down; narrow, they fall
      // back to the wrapped chip row they have always been. A part that can't answer
      // one of the three still emits its cell, or the columns would not align.
      const cadence =
        isWear && part.replace_interval && part.replace_unit
          ? chip(
              t('part.every', {
                n: part.replace_interval,
                unit: t(`opt.unit.${part.replace_unit}`),
              }),
            )
          : '';
      // "or every 12 months", beside the count rather than folded into it. A counted
      // wear item repeats on whichever limit comes first, and a row that named only
      // the count left a part whose backstop had already fired reading "0 of 10 runs"
      // against an empty meter while its task sat in Overdue. Its own chip, not a
      // longer label: an assist chip's text does not wrap, so one combined pill would
      // run past a phone row that 2 short chips wrap cleanly inside.
      const backstopLabel = isWear ? partBackstopLabel(part) : '';
      const backstop = backstopLabel ? chip(backstopLabel) : '';
      const replaced = isWear
        ? chip(
            part.last_replaced
              ? t('part.replacedOn', { date: part.last_replaced })
              : t('part.neverReplaced'),
          )
        : '';
      // A counted wear item's live progress, read from its own 2 tasks rather than
      // from a stored number. "17 of 25 wears" plus the bar is the whole answer to
      // "how close is this to needing attention", which a cadence chip alone cannot
      // give: "every 25 uses" says nothing about where the count stands today.
      let counted = '';
      const countedUse = partCountsUses(part)
        ? p._tasks.find(
            (task) =>
              isUseTask(task) &&
              task.source?.part?.asset_id === asset.id &&
              task.source?.part?.part_id === part.id,
          )
        : undefined;
      if (countedUse) {
        const progress = countedProgress(countedUse, p._assets, p._tasks);
        if (progress) {
          const pct = useProgress(progress.count, progress.target) * 100;
          const label = useCountLabel(progress.count, progress.target, progress.noun);
          const full = progress.count >= progress.target;
          counted =
            chip(label, full ? 'hk-counted hk-counted-full' : 'hk-counted') +
            `<div class="hk-use-meter${full ? ' full' : ''}" role="progressbar"` +
            ` aria-valuemin="0" aria-valuemax="${escapeHTML(String(progress.target))}"` +
            ` aria-valuenow="${escapeHTML(String(progress.count))}"` +
            ` aria-label="${escapeHTML(label)}">` +
            `<span style="width:${pct.toFixed(1)}%"></span></div>`;
        }
      }
      const holder = stockHolder(p._assets, asset, part);
      const held = holder.part;
      const low = isLowPart(held);
      let spares = '';
      // A part the owner has just added tracks nothing yet: it starts untracked so
      // an invented count never opens a Buy task the user did not ask for. The
      // button is how they take it over — it opens this part in the editor, where
      // the first number they type starts the count.
      if (held === part && held.stock == null && partsLocked && !readOnly) {
        spares = `<ha-button ${btnAttrs('tertiary')} class="hk-start-counting" data-part-idx="${i}">${escapeHTML(
          t('btn.startCounting'),
        )}</ha-button>`;
      }
      if (held.stock != null) {
        // "In stock: 250 ml" — the unit rides with the number wherever stock is
        // shown, so a measured part never reads as a bare count of somethings.
        const onHand = formatQuantity(held.stock, held.stock_unit);
        // A saved part's stock is edited right here, as a stepper: changing a
        // quantity is a stock event, not an edit of the appliance, and the backend
        // already treats it as one (`adjust_part_stock`, the same path the device
        // page's number entity takes). A part without an id (never saved) keeps the
        // read-only chip — there is nothing to adjust yet.
        spares = held.id && !readOnly
          ? stockStepper(held, low, onHand, { assetId: holder.asset.id, rowId: part.id ?? '' })
          : low
            ? chip(t('part.lowStock', { n: onHand }), 'hk-overdue')
            : chip(t('part.inStock', { n: onHand }));
        // What one completion takes off, when it isn't the plain single spare.
        if (part.consume_quantity != null) {
          spares += chip(t('part.perUse', { n: formatQuantity(part.consume_quantity, held.stock_unit) }));
        }
        // A bar for how much of the reorder point is left: "1 of 2" is a number to
        // work out, a half-empty amber bar is a glance. Only where a reorder point
        // says what "enough" means.
        if (held.reorder_at != null && held.reorder_at > 0) {
          const pct = Math.max(0, Math.min(100, (held.stock / (held.reorder_at * 2)) * 100));
          spares +=
            `<div class="hk-meter hk-part-meter${low ? ' low' : ''}" role="progressbar"` +
            ` aria-valuemin="0" aria-valuemax="100" aria-valuenow="${Math.round(pct)}"` +
            ` aria-label="${escapeHTML(t('part.inStock', { n: onHand }))}">` +
            `<span style="width:${pct.toFixed(1)}%"></span></div>`;
        }
      }
      const chipRow =
        cadence || replaced || spares || counted
          ? `<div class="hk-part-chips">
                 <div class="hk-part-cell hk-part-cadence">${cadence}${backstop}${counted}</div>
                 <div class="hk-part-cell hk-part-replaced">${replaced}</div>
                 <div class="hk-part-cell hk-part-spares">${spares}</div>
               </div>`
          : '';
      const badge = `<span class="hk-part-badge">${escapeHTML(t(`opt.part.${part.type}`))}</span>`;
      const name = part.url
        ? `<a href="${safeHref(part.url)}" target="_blank" rel="noopener noreferrer">${escapeHTML(part.name)}</a>`
        : escapeHTML(part.name);
      // An attached file (receipt/spec sheet/photo) opens via a **pre-signed** URL
      // filled in by `_signFiles`, the same native-anchor pattern asset documents use.
      const fileKey = signedFileKey({ kind: 'part', assetId: asset.id, id: part.id || '' });
      const fileHref = p._signedFiles.getByKey(fileKey);
      const fileLink = part.file_name
        ? `<a class="hk-part-file" tabindex="0" data-sign="${escapeHTML(
            fileKey,
          )}" data-part="${escapeHTML(part.id || '')}"${
            fileHref ? ` href="${safeFileHref(fileHref)}"` : ''
          } target="_blank" rel="noopener noreferrer" title="${escapeHTML(
            part.file_name,
          )}"><ha-icon icon="mdi:paperclip" aria-hidden="true"></ha-icon></a>`
        : '';
      // A part's notes render as Markdown like every other note, but read-only:
      // parts are edited as a whole in the appliance's parts editor, so letting one
      // field be edited inline while its siblings aren't would be inconsistent.
      //
      // On a managed appliance that line is the owner's usage note ("Used by 4
      // devices · 7 installed — Front door sensor (2), …"), which is a caption
      // rather than prose the user wrote, so it reads a shade quieter.
      const partNotes = part.notes
        ? `<div class="hk-part-notes${partsLocked ? ' hk-part-usage' : ''}">${markdownBlock(
            part.notes,
            'hk-md-compact',
          )}</div>`
        : '';
      // Edit opens the appliance drawer on *this* part, expanded and scrolled to.
      // The id is what hands the keyboard back here when the drawer closes
      // (`_openerKeyFor`).
      const edit = readOnly
        ? ''
        : `<ha-icon-button id="part-edit-${i}" class="hk-part-edit" data-part-idx="${i}" label="${escapeHTML(
            t('btn.editPart'),
          )}"></ha-icon-button>`;
      return `
          <div class="hk-part-row ${isWear ? 'wear' : 'consumable'}" data-part-row="${escapeHTML(
            part.id || '',
          )}">
            <div class="hk-part-ic">
              <ha-svg-icon data-mdi="${isWear ? 'wear' : 'consumable'}"></ha-svg-icon>
            </div>
            <div class="grow">
              <div class="hk-part-name">${name}${badge}${fileLink}</div>
              ${subLine}
              ${placeLine(partPlace(held, holder.asset, p._hass?.devices, p._hass?.areas))}
              ${stockShareLine(p, asset, part)}
              ${chipRow}
              ${partNotes}
              ${idRow(part.id, true)}
            </div>
            <div class="hk-part-actions">${edit}</div>
          </div>`;
    })
    .join('');
  // The section keeps its heading and its Add part even with nothing in it: an
  // appliance's parts are added from here as readily as from the drawer.
  const body = rows
    ? `<ha-card class="hk-detail-card"><div class="hk-detail-inner hk-parts">${rows}</div></ha-card>`
    : `<ha-alert alert-type="info">${escapeHTML(t('appliance.tabEmpty'))}</ha-alert>`;
  // Add part on an owned list would make a row the next reconcile deletes, so the
  // heading says who writes the list instead of offering a button that undoes
  // itself.
  const addPart = partsLocked
    ? `<span class="hk-managed-info">${escapeHTML(
        t('part.managedFields', { name: asset.managed_by?.display_name ?? '' }),
      )}</span>`
    : readOnly
      ? ''
      : `<ha-button ${btnAttrs('secondary')} class="d-add-part">${escapeHTML(t('btn.addPart'))}</ha-button>`;
  return `
      <div class="hk-section hk-section-row">
        <span>${escapeHTML(t('section.parts'))}</span>
        ${addPart}
      </div>
      ${body}`;
}

/**
 * The stock cell as a control: − / the amount / its unit / +. Each tap or typed
 * value becomes one `adjust_part_stock` call (see `wireStockSteppers`). The low
 * state keeps its colour *and* a word, so it never says it by colour alone.
 */
export function stockStepper(
  part: Part,
  low: boolean,
  onHand: string,
  /** `rowId` is the part of the row, which is not the part with a shared stock. */
  opts: { assetId: string; rowId: string; lowWord?: boolean },
): string {
  const id = part.id || '';
  const stock = part.stock ?? 0;
  const unit = (part.stock_unit || '').trim();
  return (
    `<div class="hk-stock${low ? ' low' : ''}" role="group" data-part="${escapeHTML(id)}"` +
    ` data-asset="${escapeHTML(opts.assetId)}"` +
    ` aria-label="${escapeHTML(t('field.stock'))}">` +
    `<ha-icon-button class="hk-stock-dec" label="${escapeHTML(t('btn.stockDec'))}"${
      stock <= 0 ? ' disabled' : ''
    }></ha-icon-button>` +
    `<input id="hk-stock-${escapeHTML(opts.rowId)}" class="hk-stock-input" type="number" inputmode="decimal"` +
    ` min="0" step="${partStockStep(part)}" value="${escapeHTML(String(stock))}"` +
    ` aria-label="${escapeHTML(t('part.inStock', { n: onHand }))}">` +
    (unit ? `<span class="hk-stock-unit">${escapeHTML(unit)}</span>` : '') +
    `<ha-icon-button class="hk-stock-inc" label="${escapeHTML(t('btn.stockInc'))}"></ha-icon-button>` +
    `</div>` +
    (low && opts.lowWord !== false
      ? `<span class="hk-stock-low">${escapeHTML(t('part.low'))}</span>`
      : '')
  );
}

/**
 * Make each stock stepper live. A tap moves the stock by one spare (one use, for a
 * measured part); a typed value commits on Enter or blur, snapped to the part's
 * step. Every change is one `adjust_part_stock` call — the service path, so the
 * low-stock transitions and the auto-buy task fire as they do from the device page
 * — followed by a refresh; the input's id lets the panel's focus restore put the
 * caret back after that render.
 */
/** The state of each stepper, by panel and by `<asset id>/<part id>`. It outlives a
 *  render, so a tap that comes while a save runs is kept on the new stepper. */
const stockEntries = new WeakMap<
  PanelHost,
  Map<string, { state: StockState; timer: ReturnType<typeof setTimeout> | null }>
>();

/** The stepper state of *key*. A stepper with no save to do starts again from *stored*,
 *  the count that the data on screen has. */
function stockEntry(
  p: PanelHost,
  key: string,
  stored: number,
): { state: StockState; timer: ReturnType<typeof setTimeout> | null } {
  let map = stockEntries.get(p);
  if (!map) {
    map = new Map();
    stockEntries.set(p, map);
  }
  let entry = map.get(key);
  if (!entry || !stockPending(entry.state)) {
    entry = { state: initialStock(stored), timer: null };
    map.set(key, entry);
  }
  return entry;
}

export function wireStockSteppers(
  p: PanelHost,
  root: ParentNode,
  selector = '.hk-stock[data-part]',
): void {
  root.querySelectorAll<HTMLElement>(selector).forEach((box) => {
    // The appliance of the part that holds the stock, which can be another one (#589).
    const asset = p._assets.find((a) => a.id === box.dataset.asset);
    if (!asset) return;
    const partId = box.dataset.part;
    const part = asset.parts?.find((x) => x.id === partId);
    const input = box.querySelector<HTMLInputElement>('.hk-stock-input');
    const dec = box.querySelector<HTMLElement>('.hk-stock-dec');
    const inc = box.querySelector<HTMLElement>('.hk-stock-inc');
    if (!part || !partId || part.stock == null || !input || !dec || !inc) return;
    setIcon(dec, MDI_MINUS);
    setIcon(inc, MDI_PLUS);
    const step = partStockStep(part);
    const tap = partStockButtonStep(part);
    const entry = stockEntry(p, `${asset.id}/${partId}`, part.stock);
    // Show the count that the user asked for on every stepper of this part on screen.
    // A render while a save runs draws a new stepper, and this finds it.
    const paint = (): void => {
      const boxes = p.shadowRoot?.querySelectorAll<HTMLElement>(
        `.hk-stock[data-part="${CSS.escape(partId)}"]`,
      );
      for (const b of boxes ?? []) {
        if (b.dataset.asset !== asset.id) continue;
        const field = b.querySelector<HTMLInputElement>('.hk-stock-input');
        if (field) field.value = String(entry.state.target);
        b.toggleAttribute('data-busy', stockPending(entry.state));
      }
    };
    const send = async (): Promise<void> => {
      entry.timer = null;
      const delta = stockDelta(entry.state);
      if (delta === null || !p._hass) return;
      entry.state = stockStep(entry.state, { type: 'send' });
      paint();
      let ok = true;
      try {
        const updated = await api.adjustPartStock(p._hass, asset.id, partId, delta);
        const stored = updated.parts?.find((x) => x.id === partId)?.stock;
        entry.state = stockStep(entry.state, { type: 'done', ok, stored: stored ?? undefined });
      } catch (err) {
        ok = false;
        entry.state = stockStep(entry.state, { type: 'done', ok });
        toast(p, String((err as { message?: string })?.message || err));
      }
      paint();
      // The taps that came while this save ran go in 1 more save, at once.
      if (stockDelta(entry.state) !== null) {
        void send();
        return;
      }
      if (!ok) return;
      toast(p, t('toast.stockSet', { n: formatQuantity(entry.state.stored, part.stock_unit) }));
      await p._refresh();
    };
    // Quick taps wait for each other, so they make 1 save. A save that runs sends the
    // taps that came during it when it ends.
    const later = (ms: number): void => {
      if (entry.timer) clearTimeout(entry.timer);
      entry.timer = entry.state.sending === null ? setTimeout(() => void send(), ms) : null;
    };
    paint();
    dec.addEventListener('click', () => {
      entry.state = stockStep(entry.state, { type: 'tap', by: -tap, step });
      paint();
      later(STOCK_SETTLE_MS);
    });
    inc.addEventListener('click', () => {
      entry.state = stockStep(entry.state, { type: 'tap', by: tap, step });
      paint();
      later(STOCK_SETTLE_MS);
    });
    input.addEventListener('change', () => {
      // An empty box is not a count of zero: put the count back (F07-3).
      const typed = typedStock(input);
      if (typed != null) entry.state = stockStep(entry.state, { type: 'set', value: typed, step });
      paint();
      later(0);
    });
    input.addEventListener('keydown', (e) => {
      if ((e as KeyboardEvent).key === 'Enter') input.blur();
    });
  });
}

/** Set the mdi `path` on each part-row icon (ha-svg-icon takes a property). */
function wirePartIcons(root: ShadowRoot): void {
  root.querySelectorAll<HTMLElement>('.hk-part-ic ha-svg-icon').forEach((el) => {
    (el as HTMLElement & { path?: string }).path =
      el.dataset.mdi === 'wear' ? MDI_WEAR : MDI_CONSUMABLE;
  });
  root.querySelectorAll<HTMLElement>('.hk-part-edit').forEach((el) => setIcon(el, MDI_EDIT));
}

function relatedTasksSection(p: PanelHost, asset: Asset): string {
  const tasks = tasksForAsset(asset, p._tasks);
  if (!tasks.length) return '';
  const rows = tasks
    .map((task) => {
      const chip = statusChipHtml(task, p._hass, {
        counted: countedProgress(task, p._assets, p._tasks),
      });
      return `
          <div class="hk-rel detail-open" data-detail-kind="task" data-detail-id="${escapeHTML(
            task.id,
          )}" role="button" tabindex="0">
            <div class="grow"><div class="hk-name">${escapeHTML(task.name)}</div>
              <div class="hk-meta">${escapeHTML(recurrenceSummary(task))}</div></div>
            <div class="hk-chips">${chip}</div>
          </div>`;
    })
    .join('');
  return `
      <div class="hk-section">${escapeHTML(t('detail.relatedTasks'))}</div>
      <ha-card class="hk-detail-card"><div class="hk-detail-inner">${rows}</div></ha-card>`;
}

/**
 * A chip for each related device that is still in the device registry. The tab
 * counted these but showed none of them (F07-4). A chip opens the Home Assistant
 * device page, as a device chip on an appliance does.
 */
function relatedDeviceChips(p: PanelHost, asset: Asset): string[] {
  return (asset.related_device_ids ?? []).map((id) => deviceChip(p, id)).filter(Boolean);
}

function relatedDevicesSection(p: PanelHost, asset: Asset): string {
  const chips = relatedDeviceChips(p, asset);
  if (!chips.length) return '';
  return `
      <div class="hk-section">${escapeHTML(t('section.related'))}</div>
      <ha-card class="hk-detail-card"><div class="hk-detail-inner"><div class="hk-chips">${chips.join(
        '',
      )}</div></div></ha-card>`;
}

function subdevicesSection(p: PanelHost, asset: Asset): string {
  const subs = p._assets.filter((a) => a.parent_asset_id === asset.id);
  if (!subs.length) return '';
  const rows = subs
    .map((sub) => {
      const title = assetTitle(sub, p._hass?.devices);
      return `
          <div class="hk-rel detail-open" data-detail-kind="asset" data-detail-id="${escapeHTML(
            sub.id,
          )}" role="button" tabindex="0">
            <div class="grow"><div class="hk-name">${escapeHTML(title)}</div>
              <div class="hk-meta">${escapeHTML(assetSummary(sub, p._hass?.devices, p._hass?.areas))}</div></div>
          </div>`;
    })
    .join('');
  return `
      <div class="hk-section">${escapeHTML(tn('asset.subdevices', subs.length))}</div>
      <ha-card class="hk-detail-card"><div class="hk-detail-inner">${rows}</div></ha-card>`;
}

// ── hydration ───────────────────────────────────────────────────────────────

/**
 * Wire a detail page, and answer whether the panel's hydration is finished.
 *
 * A task detail is a page of its own and stops here, so the wiring it shares with the
 * list views happens now rather than after — hence the `true`.
 *
 * An appliance detail keeps going: it is rendered beside the appliance list, so it
 * needs the top tabs, the list controls and the list rows too. Crucially it must NOT
 * wire the shared handlers twice — a second `.detail-open` listener pushed two history
 * entries per click, so Back out of a task opened from an appliance landed back on the
 * same task.
 */
export function wireDetail(p: PanelHost, root: ShadowRoot): boolean {
  if (p._detail) {
    root.getElementById('back-btn')?.addEventListener('click', () => p._closeDetail());
    wireDetailActions(p, root);
    wirePartIcons(root);
    wireHistory(p, root);
    // The appliance History tab lists the skips of its tasks too, so wire the skip
    // rows for both kinds, not only on the task page (F07-1).
    wireSkipHistoryRows(p, root);
    const kind = p._detail.kind;
    root.querySelectorAll<HTMLElement>('.hk-subtab').forEach((b) =>
      b.addEventListener('click', () => {
        const tab = b.dataset.tab;
        if (!tab) return;
        if (kind === 'asset' && (ASSET_TABS as readonly string[]).includes(tab)) {
          p._setAssetTab(tab as AssetTab);
        } else if (kind === 'task' && (TASK_TABS as readonly string[]).includes(tab)) {
          p._setTaskTab(tab as TaskTab);
        }
      }),
    );
    // Both kinds of detail page carry an id row with a copy button.
    wireCopyButtons(p, root);
    if (p._detail.kind !== 'asset') {
      wireDetailOpeners(p, root);
      wireDeviceChips(p, root);
      wirePartChips(p, root);
      return true;
    }
    focusPart(p, root);
  }
  return false;
}

/**
 * Bring the part the URL names on screen and mark it, once. The mark stays until
 * the next render; the scroll does not repeat, because `_focusPart` is cleared
 * here. A part id that is not on the page (gone, or not loaded yet) leaves the
 * request in place, so the render that has the part can still honour it.
 */
function focusPart(p: PanelHost, root: ShadowRoot): void {
  const id = p._focusPart;
  if (!id || p._assetTab() !== 'parts') return;
  const row = [...root.querySelectorAll<HTMLElement>('.hk-part-row')].find(
    (el) => el.dataset.partRow === id,
  );
  if (!row) return;
  p._focusPart = null;
  row.classList.add('hk-part-focus');
  // Guarded: jsdom does not implement scrollIntoView.
  if (typeof row.scrollIntoView === 'function') {
    row.scrollIntoView({ block: 'center', behavior: p._scrollBehavior() });
  }
}

/** Wire every id row's copy button. One pass covers the task and appliance
 *  pages plus the part and document rows, which all render the same row. */
function wireCopyButtons(p: PanelHost, root: ShadowRoot): void {
  root.querySelectorAll<HTMLElement>('.hk-copy[data-copy]').forEach((el) => {
    el.addEventListener('click', () => {
      const id = el.dataset.copy;
      if (!id) return;
      // Report what actually happened: over plain HTTP the clipboard API is absent
      // and the fallback can still fail, and claiming a copy that never landed
      // leaves the user pasting whatever was there before.
      void copyText(id).then((ok) => {
        toast(p, ok ? t('toast.idCopied') : t('toast.copyFailed'));
      });
    });
  });
}

/** Wire every `.detail-open` row to open its object's detail page.
 *
 *  Takes a `ParentNode` rather than the shadow root, because `_applyQuery` rebuilds
 *  only `#hk-list` and passes that: on an appliance's page the same class is on the
 *  detail pane beside the list, which that pass did not rebuild and must not bind
 *  a second time. */
export function wireDetailOpeners(p: PanelHost, root: ParentNode): void {
  root.querySelectorAll<HTMLElement>('.detail-open').forEach((el) => {
    const go = (): void => {
      const kind = el.dataset.detailKind;
      const id = el.dataset.detailId;
      if ((kind === 'task' || kind === 'asset') && id) p._openDetail(kind, id);
    };
    el.addEventListener('click', go);
    el.addEventListener('keydown', (e) => {
      const key = (e as KeyboardEvent).key;
      if (key === 'Enter' || key === ' ') {
        e.preventDefault();
        go();
      }
    });
  });
}

/** Wire the detail page's Done / Edit / Delete / Open-in buttons. */
/** The QR label button of a detail page. It opens the label dialog for this object. */
function qrLabelButton(): string {
  return `<ha-button ${btnAttrs('tertiary')} class="d-label">${escapeHTML(t('labels.button'))}</ha-button>`;
}

function wireDetailActions(p: PanelHost, root: ShadowRoot): void {
  const d = p._detail;
  if (!d) return;
  // The `.d-del` variant used to be forced here, because `destructive` never
  // reflected into a colour. `variant` is a real reactive attribute on ha-button,
  // so `btnAttrs('danger')` in the markup does it — and does it for *every* match,
  // which this querySelector (singular) never did.
  if (d.kind === 'task') {
    const task = p._tasks.find((x) => x.id === d.id);
    if (!task) return;
    const done = root.querySelector('.d-done');
    done?.addEventListener('click', () => void p._complete(task, done));
    root.querySelector('.d-label')?.addEventListener('click', () => openLabelDialog(p, 'task', task.id));
    const doneBlocked = root.querySelector<HTMLElement>('.d-done-blocked-wrap');
    if (doneBlocked) onActivate(doneBlocked, () => p._notifyBlocked(task));
    p._wireDeferMenus(root);
    root
      .querySelector('.d-enable')
      ?.addEventListener('click', () => void p._enableTask(task));
    root.querySelector('.d-edit')?.addEventListener('click', () => p._openEdit(task));
    root.querySelector('.d-dup')?.addEventListener('click', () => p._openDuplicate(task));
    // A greyed Duplicate is a span carrying the tap (a disabled button swallows
    // clicks), so keyboard activation has to be wired by hand — a `role="button"`
    // that only answers the mouse is worse than no button at all.
    const dupBlocked = root.querySelector<HTMLElement>('.d-dup-blocked');
    if (dupBlocked) {
      const explain = (): void => p._notifyNoDuplicate(task);
      dupBlocked.addEventListener('click', explain);
      dupBlocked.addEventListener('keydown', (e) => {
        const key = (e as KeyboardEvent).key;
        if (key === 'Enter' || key === ' ') {
          e.preventDefault();
          explain();
        }
      });
    }
    p._wireNoteEditor(root, { kind: 'task', id: task.id });
    wireTaskPhotos(p, root, task);
    wireSteps(p, root, task);
    root.querySelector('.d-del')?.addEventListener('click', () => {
      confirmDestructive(p, {
        title: t('confirm.deleteTask', { name: task.name }),
        confirmLabel: t('confirm.btn.deleteTask'),
        body: taskDeleteBody(task, taskHomeName(task, p._assets, p._hass?.devices)),
        onConfirm: () => {
          // The detail is about to vanish: replace it with its list so Forward
          // can't return to a deleted task.
          p._navigate({ view: 'tasks', detail: null }, true);
          void p._delete(task);
        },
      });
    });
    // "Edit in X" deep link: navigate to the managing integration's config page
    // (same helper the Companions "Configure" button uses).
    root.querySelectorAll<HTMLElement>('.d-open-in').forEach((btn) => {
      btn.addEventListener('click', () => {
        const domain = btn.dataset.domain;
        if (domain) navigateTo(`/config/integrations/integration/${domain}`);
      });
    });
    // "Edit companion": open the declarative companion that made this task, in the
    // same dialog Settings → Companions uses. It overlays whatever view is on screen,
    // so the user edits the companion without losing the task they were reading.
    root.querySelectorAll<HTMLElement>('.d-edit-companion').forEach((btn) => {
      btn.addEventListener('click', () => {
        const spec = p._declarativeCompanions.find((s) => s.id === btn.dataset.specId);
        if (spec) void openDeclarativeForm(p, spec);
      });
    });
    return;
  }
  const asset = p._assets.find((x) => x.id === d.id);
  if (!asset) return;
  root.querySelector('.d-edit')?.addEventListener('click', () => p._openEditAsset(asset));
  // The Parts tab's own ways into the drawer: Edit on a row opens it on that part,
  // Add part opens it on a blank one.
  // Edit on a row and Start counting on an untracked one open the same drawer on
  // the same part — one is an icon on the row, the other the invitation to take a
  // part the owner just added and give it a count.
  root
    .querySelectorAll<HTMLElement>('.hk-part-edit, .hk-start-counting')
    .forEach((btn) => {
      btn.addEventListener('click', () =>
        p._openEditAsset(asset, { part: Number(btn.dataset.partIdx) }),
      );
    });
  root
    .querySelector('.d-add-part')
    ?.addEventListener('click', () => p._openEditAsset(asset, { part: 'new' }));
  wireStockSteppers(p, root);
  p._wireNoteEditor(root, { kind: 'asset', id: asset.id });
  root.querySelector('.d-archive')?.addEventListener('click', () => void p._archiveAsset(asset));
  root.querySelector('.d-label')?.addEventListener('click', () => openLabelDialog(p, 'asset', asset.id));
  root.querySelector('.d-restore')?.addEventListener('click', () => void p._restoreAsset(asset));
  root.querySelector('.d-del')?.addEventListener('click', () => {
    const name = assetTitle(asset, p._hass?.devices);
    const others = p._assets.filter((a) => a.id !== asset.id);
    const own = (asset.parts ?? []).map((part) => ({ asset, part }));
    const title = t('confirm.deleteAsset', { name });
    if (blockedByStockUsers(p, title, others, own)) return;
    confirmDestructive(p, {
      title,
      confirmLabel: t('confirm.btn.deleteAsset'),
      body: assetDeleteBody(asset, p._tasks),
      onConfirm: () => {
        // The detail is about to vanish: replace it with its list so Forward
        // can't return to a deleted appliance.
        p._navigate({ view: 'appliances', detail: null }, true);
        void p._deleteAsset(asset);
      },
    });
  });
  // Uploaded files (asset documents and part attachments) open via a short-lived
  // signed URL carried on the anchor's `href` — `_signFiles` mints it right after
  // this render. These handlers are the **fallback** for the window before that
  // lands (and for a sign that failed outright); once the anchor has an href the
  // browser's native navigation owns the click, so they stand down.
  const fallback = (el: HTMLElement, open: () => void): void => {
    const run = (e: Event): void => {
      if (el.getAttribute('href')) return; // native tap — don't double-open
      e.preventDefault();
      open();
    };
    el.addEventListener('click', run);
    el.addEventListener('keydown', (e) => {
      if ((e as KeyboardEvent).key === 'Enter' || (e as KeyboardEvent).key === ' ') run(e);
    });
  };
  root.querySelectorAll<HTMLElement>('a.hk-doc-file[data-doc]').forEach((el) => {
    fallback(el, () => {
      const doc = asset.documents?.find((x) => x.id === el.dataset.doc);
      if (doc && p._hass) void openDocument(p._hass, asset.id, doc);
    });
  });
  root.querySelectorAll<HTMLElement>('a.hk-part-file[data-part]').forEach((el) => {
    fallback(el, () => {
      const part = asset.parts?.find((x) => x.id === el.dataset.part);
      if (part && p._hass) void openPartFile(p._hass, asset.id, part);
    });
  });
}
