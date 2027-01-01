import { mountConfirm, type ConfirmHandle } from './confirm-dialog';
import * as api from './api';
import {
  filterTasks,
  groupTasks,
  matchesCardLabels,
  nextShowLimit,
  normalizeCardConfig,
  showMoreStep,
  profileMatches,
  sortTasks,
  startsCollapsed,
  type CardFilter,
  type CardGroupBy,
  type CardSort,
  type Group,
  type HomeKeeperCardConfig,
} from './card-filter';
import {
  buildTaskPayload,
  seasonFieldLabelKey,
  selArea,
  selBool,
  selDevice,
  selLabel,
  selNumber,
  selSelect,
  selText,
  taskFormData,
  reconcileRuleEdit,
  taskFormSchemaKey,
  taskSchema,
  type FormField,
  type HaFormElement,
} from './forms';
import type { SkipState, SnoozeState } from './defer';
import type { DeferDialogHost } from './defer-dialogs';
import {
  deferRowActions,
  deferVerbs,
  emptySkipState,
  emptySnoozeState,
  snoozeStateFor,
} from './defer';
import { LATER_DATES_STYLES, renderSkipDialog, renderSnoozeDialog } from './defer-dialogs';
import { createHaForm, DIALOG_CSS, makeDialog, makeForm } from './dialogs';
import type { SignedFileRef } from './documents';
import { SignedUrlCache, documentLabel, isDisplayableDocument } from './documents';
import { setLanguage, t, tn } from './i18n';
import { ensureHaComponents } from './ha-components';
import { ensureMarkdown, markdownBlock, markdownReady, wireMarkdown } from './markdown';
import { taskChipsList } from './panel-chips';
import { MDI_OPEN_IN_NEW_ICON } from './panel-icons';
import {
  STAGED_PHOTO_ACCEPT,
  type StagedPhoto,
  rejectionMessage,
  releaseStaged,
  stageFiles,
  stagedTilesHtml,
  unstage,
  uploadStaged,
} from './photo-staging';
import { INITIAL_DRAFT, draftStep, type DraftState } from './draft-step';
import { INITIAL_REFRESH, refreshStep, shouldLoad, type RefreshState } from './refresh-machine';
import {
  NO_OVERLAY,
  isBusy,
  isOpen,
  overlayStep,
  type OverlayKind,
  type OverlayState,
} from './overlay-state';
import { openStepsQuestion, stepCountText, stepCounts } from './steps';
import { TaskPhotoUrlCache, coverOf, taskPhotoKey } from './task-photos';
import { MAX_TASK_PHOTOS } from './limits';
import type { Asset, Hass, HassLabel, Profile, RecurrenceType, Task } from './types';
import {
  areaName,
  assetForTask,
  buildPath,
  deviceName,
  dueLabel,
  escapeHTML,
  isBuyTask,
  isCompletedOneOff,
  isHttpUrl,
  isMonitoredDormant,
  isOverdue,
  labelName,
  navigateTo,
  opensTaskPage,
  recurrenceSummary,
  safeFileHref,
  scanRequired,
  countedProgress,
  setBtnWeight,
  setDueTime,
  statusChipHtml,
  toast,
  guardWrite,
  setTimeZone,
  hkStateSignal,
  partLinksToShow,
  urlHost,
} from './utils';

// mdi:check-circle-outline — the trailing "mark done" action on each row.
const MDI_CHECK =
  'M12,2A10,10 0 0,0 2,12A10,10 0 0,0 12,22A10,10 0 0,0 22,12A10,10 0 0,0 12,2M12,' +
  '20C7.59,20 4,16.41 4,12C4,7.59 7.59,4 12,4C16.41,4 20,7.59 20,12C20,16.41 16.41,' +
  '20 12,20M16.59,7.58L10,14.17L7.41,11.59L6,13L10,17L18,9L16.59,7.58Z';
// mdi:clock-outline and mdi:skip-next-outline — the row's snooze and skip actions,
// sitting ahead of Done rather than behind a menu (see defer.deferRowActions).
const MDI_CLOCK =
  'M12,20A8,8 0 0,0 20,12A8,8 0 0,0 12,4A8,8 0 0,0 4,12A8,8 0 0,0 12,20M12,2A10,10 0 0,' +
  '1 22,12A10,10 0 0,1 12,22C6.47,22 2,17.5 2,12A10,10 0 0,1 12,2M12.5,7V12.25L17,' +
  '14.92L16.25,16.15L11,13V7H12.5Z';
const MDI_SKIP =
  'M5,5V19L16,12M18,5V19H20V5H18Z';
// mdi:calendar-arrow-left — the row's Due today action, moving a task's due
// date back to today.
const MDI_DUE_TODAY =
  'M19 3h-1V1h-2v2H8V1H6v2H5c-1.11 0-2 .89-2 2v14a2 2 0 002 2h14c1.1 0 2-.9 2-2V5a2 2' +
  ' 0 00-2-2m0 16H5V8h14v11m-7-9v2h4v3h-4v2l-4-3.5 4-3.5Z';
/** How long a press has to be held before the row action explains itself. */
const LONG_PRESS_MS = 500;
// mdi:plus — the header "add task" action.
const MDI_PLUS = 'M19,13H13V19H11V13H5V11H11V5H13V11H19V13Z';
// `ha-icon` name for the per-task document chip pointing at an uploaded file. The
// external-link glyph beside it is `MDI_OPEN_IN_NEW_ICON`, shared with the panel. These
// are icon attributes, not SVG paths like the buttons above.
const MDI_FILE = 'mdi:file-document-outline';
// `ha-icon` name for the note quick-view chip, an icon attribute like `MDI_FILE` above.
const MDI_NOTE = 'mdi:note-text-outline';

// HA registers many of its components lazily. On a cold dashboard load they may
// not be defined yet, so we wait (best-effort) before the first paint — exactly
// as the panel does — to avoid flashing un-upgraded custom elements.
const REQUIRED_COMPONENTS = [
  'ha-card',
  'ha-form',
  'ha-button',
  'ha-icon-button',
  'ha-assist-chip',
  'ha-alert',
  'ha-spinner',
  'ha-icon',
];

/**
 * English-only strings for the card's *editor* and the "add card" picker. The
 * card's runtime list reuses the panel's translated keys via `t()`; the config
 * UI (admin-facing) stays in English so we don't ship machine translations into
 * the shared, parity-checked locale tables.
 */
const S: Record<string, string> = {
  name: 'Home Keeper Tasks',
  description: 'A resizable list of Home Keeper maintenance tasks with one-tap completion.',
  // editor field labels (keyed by config field name for computeLabel)
  title: 'Title',
  profile: 'Filter by profile (saved filter)',
  profileNone: 'None',
  filter: 'Filter',
  sort: 'Sort by',
  group_by: 'Group by',
  collapsed: 'Start groups closed',
  collapsed_groups: 'Start these groups closed',
  collapse_above: 'Start a group closed above (tasks, 0 = off)',
  areas: 'Limit to areas',
  devices: 'Limit to devices',
  labels: 'Limit to labels',
  label_match: 'Label match',
  recurrence_types: 'Limit to recurrence types',
  horizon_days: 'Show tasks due within (days, 0 = no limit)',
  max_items: 'Max tasks shown (0 = unlimited)',
  show_add: 'Show add button',
  show_notes: 'Show notes',
  show_area: 'Show area / device',
  show_labels: 'Show labels',
  show_schedule: 'Show schedule',
  show_history_count: 'Show completion count',
  hide_managed: 'Hide integration-managed tasks',
  show_disabled: 'Include disabled tasks',
  confirm_complete: 'Confirm before completing',
  hide_when_empty: 'Hide card when empty',
};

export const FILTER_OPTS: { value: CardFilter; label: string }[] = [
  { value: 'all', label: 'All' },
  { value: 'overdue', label: 'Overdue' },
  { value: 'today', label: 'Due by today (incl. overdue)' },
  { value: 'soon', label: 'Due soon' },
  { value: 'no_due', label: 'No due date' },
  { value: 'shopping', label: 'Shopping (buy reminders)' },
  { value: 'counted', label: 'Counted wear (use tasks)' },
];
const SORT_OPTS: { value: CardSort; label: string }[] = [
  { value: 'due', label: 'Next due' },
  { value: 'name', label: 'Name' },
  { value: 'recent', label: 'Recently completed' },
  { value: 'area', label: 'Area' },
];
// The status names for `collapsed_groups`. An area or a device is typed by its id.
const COLLAPSE_STATUS_OPTS: { value: string; label: string }[] = [
  { value: 'overdue', label: 'Overdue' },
  { value: 'shopping', label: 'Shopping' },
  { value: 'counted', label: 'Counted' },
  { value: 'today', label: 'Today' },
  { value: 'soon', label: 'Soon' },
  { value: 'later', label: 'Later' },
  { value: 'monitored', label: 'Monitored' },
  { value: 'none', label: 'No schedule, area or device' },
  { value: 'disabled', label: 'Disabled' },
];
/** One string for the 3 collapse options, to tell when a new config changes them. A group
 *  key has its own prefix per grouping mode, so `group_by` is not part of it. */
function collapseSignature(c: HomeKeeperCardConfig): string {
  return JSON.stringify([c.collapsed, c.collapsed_groups, c.collapse_above]);
}
const GROUP_OPTS: { value: CardGroupBy; label: string }[] = [
  { value: 'none', label: 'None' },
  { value: 'status', label: 'Status' },
  { value: 'area', label: 'Area' },
  { value: 'device', label: 'Device' },
];
export const RECURRENCE_OPTS: { value: RecurrenceType; label: string }[] = [
  { value: 'floating', label: 'Floating' },
  { value: 'fixed', label: 'Fixed' },
  { value: 'triggered', label: 'Triggered (monitored)' },
  { value: 'one-off', label: 'One-off' },
  { value: 'sensor', label: 'Sensor (usage / threshold)' },
  { value: 'use', label: 'Use (counted wear)' },
];
const LABEL_MATCH_OPTS = [
  { value: 'any', label: 'Any selected label' },
  { value: 'all', label: 'All selected labels' },
];

const STYLES = `
  /* The card takes the height its host gives it: a grid cell in a Sections view, or the
     natural height of the list in a masonry view. The list then scrolls inside the card. */
  :host { display: block; height: 100%; min-height: 0; }
  ha-card {
    height: 100%; min-height: 0; display: flex; flex-direction: column; overflow: hidden;
  }
  .hk-head {
    display: flex; align-items: center; gap: 8px;
    padding: 12px 16px 8px; flex: none;
  }
  .hk-title { font-size: 1.25rem; font-weight: 400; flex: 1; min-width: 0; }
  /* An open form or dialog shrinks to the card and scrolls inside it. Without this it
     keeps its full height, and the card clips the rest with no way to scroll. */
  #hk-form-host { flex: 0 1 auto; min-height: 0; overflow-y: auto; overscroll-behavior: contain; }
  .hk-body { flex: 1; min-height: 0; overflow: auto; padding: 0 8px 8px; }
  .hk-row:focus { outline: none; }
  .hk-row:focus-visible { outline: 2px solid var(--primary-color); outline-offset: -2px; }
  .hk-sr {
    position: absolute; width: 1px; height: 1px; overflow: hidden;
    clip: rect(0 0 0 0); white-space: nowrap;
  }
  .hk-row {
    display: flex; align-items: center; gap: 8px; padding: 8px 8px;
    border-bottom: 1px solid var(--divider-color);
  }
  .hk-row:last-child { border-bottom: none; }
  .hk-row .grow { flex: 1; min-width: 0; display: flow-root; }
  .hk-row.overdue { box-shadow: inset 3px 0 0 0 var(--error-color); }
  .hk-name {
    font-weight: 500; display: flex; align-items: center; gap: 8px; flex-wrap: wrap;
  }
  /* The left part of a row opens the task page (#702). The name is the link for the
     keyboard and a screen reader. */
  .hk-row .grow { cursor: pointer; }
  .hk-name-link { color: inherit; text-decoration: none; min-width: 0; overflow-wrap: anywhere; }
  .hk-name-link:hover { text-decoration: underline; }
  .hk-name-link:focus-visible {
    outline: 2px solid var(--primary-color); outline-offset: 2px; border-radius: 4px;
  }
  .hk-meta {
    color: var(--secondary-text-color); font-size: 0.85rem; margin-top: 2px;
    overflow: hidden; text-overflow: ellipsis;
  }
  .hk-notes { color: var(--secondary-text-color); font-size: 0.85rem; margin-top: 2px; }
  /* Notes render as Markdown via HA's ha-markdown (see markdown.ts); .hk-md-plain
     is the escaped-text fallback. Inside a compact card row the block margins and
     heading sizes have to be reined in so a note still reads as a subtitle. */
  .hk-notes .hk-md { min-width: 0; word-break: break-word; }
  .hk-notes .hk-md-plain { white-space: pre-wrap; }
  .hk-notes p, .hk-notes ul, .hk-notes ol { margin: 2px 0; }
  .hk-notes ul, .hk-notes ol { padding-inline-start: 20px; }
  .hk-notes h1, .hk-notes h2, .hk-notes h3,
  .hk-notes h4, .hk-notes h5, .hk-notes h6 { font-size: 0.9rem; margin: 4px 0 2px; }
  .hk-notes ha-markdown-element > :first-child { margin-top: 0; }
  .hk-notes ha-markdown-element > :last-child { margin-bottom: 0; }
  .hk-chips { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; margin-top: 4px; }
  .hk-chip-ic { width: 16px; height: 16px; --mdc-icon-size: 16px; color: inherit; }
  /* A chip that wraps an <a>: the anchor is invisible (display:contents) so the chip
     itself is the tappable element, opening the linked URL in a new tab. */
  .hk-task-chip-link { display: contents; }
  /* Link-chips read as primary-tinted, outlined pills, so they sit in the same chip row
     yet still signal "tap me". The document / metadata / part-URL chips wrap an <a> and
     open a URL; the note chip is the chip itself and opens a dialog. Both shapes need
     the rule, hence the selector list. Long document names ellipsize instead of blowing
     out the row. */
  a.hk-link-chip ha-assist-chip,
  ha-assist-chip.hk-link-chip {
    --ha-assist-chip-label-text-color: var(--primary-color);
    --md-assist-chip-label-text-color: var(--primary-color);
    --ha-assist-chip-outline-color: var(--primary-color);
    --md-assist-chip-outline-color: var(--primary-color);
    --ha-assist-chip-icon-color: var(--primary-color);
    max-width: 220px;
  }
  /* Label chips read as a distinct, primary-tinted tag so they stand apart from
     the neutral status / area chips. */
  ha-assist-chip.hk-label {
    --ha-assist-chip-container-color: var(--primary-color);
    --md-assist-chip-label-text-color: var(--text-primary-color, #fff);
    --ha-assist-chip-label-text-color: var(--text-primary-color, #fff);
    --md-assist-chip-outline-color: transparent;
  }
  ha-assist-chip.hk-overdue {
    --ha-assist-chip-container-color: var(--error-color);
    --md-assist-chip-label-text-color: var(--text-primary-color, #fff);
    --ha-assist-chip-label-text-color: var(--text-primary-color, #fff);
    --md-assist-chip-outline-color: transparent;
  }
  /* A buy reminder is a nudge, not a fault, so it reads in the warning colour
     rather than the overdue red — telling the two apart at a glance is the point.
     Dark text on amber, because white on this hue is unreadable. */
  ha-assist-chip.hk-shopping {
    --ha-assist-chip-container-color: var(--warning-color, #ffa600);
    --md-assist-chip-label-text-color: #1b2429;
    --ha-assist-chip-label-text-color: #1b2429;
    --md-assist-chip-outline-color: transparent;
  }
  /* Managed-by: a compact circular icon badge (the integration's own icon),
     centered, with the full "Managed by X" as a tooltip. */
  .hk-managed {
    display: inline-flex; align-items: center; justify-content: center;
    width: 32px; height: 32px; border-radius: 50%; flex: none;
    background: var(--info-color, #039BE5); color: #fff;
    --mdc-icon-size: 18px;
  }
  ha-icon-button.hk-done { color: var(--primary-color); flex: none; }
  /* A completion-blocked task's mark-done looks inert but stays tappable to explain. */
  ha-icon-button.hk-done.blocked { color: var(--disabled-text-color); }

  /* Snooze and skip sit on the row as their own buttons rather than behind a caret.
     A chevron beside a same-sized icon button had nothing to lean on and read as
     decoration; these say what they are. They are muted against Done's accent so the
     row still has one obvious action, and they come *before* it, so the rightmost
     target — the one a thumb reaches first — stays the one people mean. */
  .hk-acts { display: flex; align-items: center; flex: none; }
  ha-icon-button.hk-row-action {
    --mdc-icon-button-size: 36px;
    --mdc-icon-size: 20px;
    color: var(--secondary-text-color);
  }

  /* A third deferral verb puts four 36px buttons on the row, which is 144px of a
     card sitting in a ~330px dashboard column — enough that the name wrapped to
     four lines and the appliance chips clipped. Below 420px the actions take a
     line of their own instead, right-aligned so Done stays the rightmost target.

     A *container* query, not a media query: a card's width comes from its
     dashboard column, so a viewport query gets a multi-column dashboard wrong. */
  .hk-body { container-type: inline-size; container-name: hk-card; }
  @container hk-card (max-width: 400px) {
    .hk-row { flex-wrap: wrap; row-gap: 4px; }
    .hk-row .grow { flex: 1 0 100%; }
    .hk-acts { margin-inline-start: auto; }
  }
  /* A dormant monitored task offers no verb and no Done. Without this the empty
     box still takes a wrapped line and pays the row gap. */
  .hk-acts:empty { display: none; }
  ha-icon-button.hk-row-action:hover { color: var(--primary-text-color); }
  .hk-snooze-hint { color: var(--secondary-text-color); font-size: 0.9em; margin: 8px 0 0; }
  ${LATER_DATES_STYLES}
  ${DIALOG_CSS}
  .hk-loading { display: flex; justify-content: center; padding: 32px 0; }
  .hk-empty { padding: 16px; }
  .hk-more {
    text-align: center; color: var(--secondary-text-color);
    font-size: 0.85rem; padding: 8px;
  }
  .hk-more-btn {
    display: block; box-sizing: border-box; width: 100%; min-height: 44px; margin: 8px 0 0;
    padding: 8px 16px; font: inherit; font-weight: 500; cursor: pointer;
    color: var(--primary-color); background: transparent;
    border: 1px solid var(--primary-color); border-radius: 8px;
  }
  .hk-more-btn:hover { background: var(--secondary-background-color); }
  .hk-more-btn:focus-visible { outline: 2px solid var(--primary-color); outline-offset: 2px; }
  details.hk-group { margin: 4px 0; }
  details.hk-group > summary {
    list-style: none; cursor: pointer; display: flex; align-items: center;
    gap: 8px; padding: 8px; user-select: none;
  }
  details.hk-group > summary::-webkit-details-marker { display: none; }
  details.hk-group > summary::before {
    content: ''; width: 0; height: 0; flex: none;
    border-left: 5px solid var(--secondary-text-color);
    border-top: 4px solid transparent; border-bottom: 4px solid transparent;
    transition: transform 0.15s ease;
  }
  details.hk-group[open] > summary::before { transform: rotate(90deg); }
  .hk-group-title { font-weight: 600; font-size: 0.95rem; flex: 1; }
  .hk-group-count {
    font-size: 0.8rem; color: var(--secondary-text-color);
    background: var(--secondary-background-color);
    border-radius: 999px; padding: 1px 8px;
  }
  /* The note chip opens a dialog. The other bare chips of the row (area, labels, NFC) open
     the task with the rest of the row. A document chip has an <a> around it. */
  ha-assist-chip.hk-note-chip { cursor: pointer; }
  .hk-note-body { min-width: 260px; max-width: 480px; }
  .hk-note-body .hk-md { word-break: break-word; }
  /* markdownBlock falls back to a plain <div> when ha-markdown is not registered. The
     row's own copy of this rule is scoped to .hk-notes, so the dialog needs its own, or
     the fallback drops the author's line breaks. */
  .hk-note-body .hk-md-plain { white-space: pre-wrap; }
  .hk-form { padding: 8px 16px 16px; border-bottom: 1px solid var(--divider-color); }
  .hk-form-title { font-size: 1.05rem; font-weight: 500; margin-bottom: 8px; }
  .hk-form-actions { display: flex; gap: 8px; margin-top: 16px; flex-wrap: wrap; }
  .hk-form-photos { display: flex; flex-direction: column; align-items: flex-start; gap: 8px; margin-top: 12px; }
  .hk-photo-strip { display: flex; gap: 8px; flex-wrap: wrap; }
  .hk-photo { position: relative; width: 64px; }
  .hk-photo-link {
    display: block; width: 64px; height: 64px; border-radius: 6px; overflow: hidden;
    border: 1px solid var(--divider-color);
  }
  .hk-photo-img { display: block; width: 100%; height: 100%; object-fit: cover; }
  .hk-photo-badge {
    position: absolute; left: 3px; top: 3px; padding: 0 4px; border-radius: 3px;
    font-size: 0.65rem; color: #fff; background: rgba(0, 0, 0, 0.6); pointer-events: none;
  }
  .hk-photo-actions { position: absolute; right: -6px; top: -6px; }
  .hk-photo-actions ha-icon-button {
    --mdc-icon-button-size: 28px; --ha-icon-button-size: 28px; --mdc-icon-size: 16px;
    border-radius: 50%; color: #fff; background: rgba(0, 0, 0, 0.6);
  }
  /* Floats in the name block, so the phone layout, which gives the block a full
     line, keeps the cover beside the name. */
  .hk-cover {
    float: inline-start; display: block; width: 40px; height: 40px; margin-inline-end: 8px;
    border-radius: 6px; overflow: hidden; border: 1px solid var(--divider-color);
  }
  .hk-cover img { display: block; width: 100%; height: 100%; object-fit: cover; }
  .hk-form-actions .spacer { flex: 1; }
`;

interface EditState {
  task: Partial<Task> | null;
  error?: string;
  /** Photos picked in the form. They upload after Create (#399). */
  photos?: StagedPhoto[];
  /** The last refusal of a picked photo, so a clean pick clears only that error. */
  photoError?: string;
  /** Set while Create runs, so a second press is ignored (X12-4). */
  busy?: boolean;
}

/** A resolved "show on card" document chip — always a plain anchor. `url` is the
 *  stored link for a link/metadata document, or a pre-signed URL for an uploaded file
 *  (so the tap is native; see `_signDocuments`). `icon` is its `ha-icon` name. */
interface DocumentChip {
  name: string;
  url: string;
  icon: string;
}

/**
 * The entity id of the Home Keeper to-do list. The registry entry gives the id
 * also after the user renamed it; the default id is the fallback.
 */
export function todoEntityId(hass: Hass | undefined): string {
  for (const entry of Object.values(hass?.entities ?? {})) {
    if (entry.platform === 'home_keeper' && entry.entity_id.startsWith('todo.')) {
      return entry.entity_id;
    }
  }
  return 'todo.home_keeper_tasks';
}

/** Most rows the card draws in a Home Assistant preview (the card picker). */
export const PREVIEW_MAX_ITEMS = 3;

/**
 * Whether *el* is drawn inside the card picker of the dashboard editor. The picker
 * makes its cards without a `hui-card` wrapper, so it never sets `preview`: the only
 * sign is the shadow root that holds the card. The preview caps its rows at
 * `PREVIEW_MAX_ITEMS`. The stub config of the picked card is a separate thing: Home
 * Assistant saves it, so `getStubConfig` sets `max_items` on purpose.
 */
function isInCardPicker(el: HTMLElement): boolean {
  const root = el.getRootNode();
  return root instanceof ShadowRoot && root.host.localName === 'hui-card-picker';
}

/**
 * A selector that finds *el* again after the card renders: its id, or its first
 * `hk-` class with the `data-id` of its task. Null when neither fits.
 */
function cardKeyFor(el: HTMLElement | null): string | null {
  if (!el) return null;
  if (el.id) return `#${CSS.escape(el.id)}`;
  const cls = Array.from(el.classList).find((c) => c.startsWith('hk-'));
  const id = el.getAttribute('data-id');
  return cls && id !== null ? `.${CSS.escape(cls)}[data-id="${CSS.escape(id)}"]` : null;
}

/** The page of a task in the panel. The Open button of a notification uses the same URL. */
function taskPageHref(id: string): string {
  return `/home-keeper${buildPath({ view: 'tasks', detail: { kind: 'task', id } })}`;
}

export class HomeKeeperCard extends HTMLElement {
  /** Home Assistant sets this on a card that it draws as a preview, for example in
   *  the card picker. A preview shows only a few rows, so a home with many tasks
   *  opens the picker fast. A card on a dashboard never has it set. */
  get preview(): boolean {
    return this._preview;
  }
  set preview(value: boolean) {
    const next = !!value;
    if (next === this._preview) return;
    this._preview = next;
    // Home Assistant can set the flag after the first paint.
    if (this._loaded) this._render();
  }
  private _preview = false;
  // The card sits in the card picker of the dashboard editor (see `isInCardPicker`).
  private _inPicker = false;
  private _hass?: Hass;
  /** The integration's options, for the skip/snooze switches. Both default on, so
   *  an empty object until the first load reads as "offer both" rather than
   *  flickering the caret in once the fetch lands. */
  private _options: {
    allow_snooze?: unknown;
    allow_skip?: unknown;
    due_time_mode?: unknown;
    due_time?: unknown;
  } = {};
  private _snooze: SnoozeState = emptySnoozeState();
  private _skip: SkipState = emptySkipState();

  /** What the shared Snooze/Skip dialogs need from this host. The card keeps no
   *  live-form registry, so `makeForm` is passed straight through. */
  private readonly _deferHost: DeferDialogHost = {
    hass: () => this._hass,
    lang: () => this._hass?.language,
    makeForm: (schema, data, onChange) =>
      makeForm(this._hass, schema, data, onChange, (form) => this._liveHassEls.push(form)),
    rerender: () => this._render(),
    refresh: () => this._refresh(),
    notify: (message) => toast(this, message),
    shown: (s) =>
      (s === this._snooze && this._isOpen('snooze')) || (s === this._skip && this._isOpen('skip')),
  };

  /** The open form and dialogs, and where the keyboard goes when one closes
   *  (`overlay-state.ts`, the same rules as the panel). */
  private _overlay: OverlayState = NO_OVERLAY;

  private _isOpen(kind: OverlayKind): boolean {
    return isOpen(this._overlay, kind);
  }

  /** The 1 busy rule: the create form or a dialog is open. */
  private _busy(): boolean {
    return isBusy(this._overlay);
  }

  /** Mark *kind* open. The control that has the keyboard now is its opener. */
  private _openOverlay(kind: OverlayKind): void {
    const el = (this.shadowRoot?.activeElement as HTMLElement | null) ?? null;
    this._overlay = overlayStep(this._overlay, { type: 'open', kind, opener: cardKeyFor(el) });
  }

  /** Mark *kind* closed. The next render gives the keyboard back to its opener. */
  private _closeOverlay(kind: OverlayKind): void {
    this._overlay = overlayStep(this._overlay, { type: 'close', kind });
  }

  private _config: HomeKeeperCardConfig = { type: '' };
  private _tasks: Task[] = [];
  private _profiles: Profile[] = [];
  // Appliance data, loaded only when a task references "show on card" links, so the
  // card can resolve those references to live document/metadata names + URLs.
  private _assets: Asset[] = [];
  // Short-lived signed URLs for pinned *file* documents, minted at refresh so a file
  // chip can be a plain <a href> (a native tap — the iOS app's WKWebView blocks an
  // async window.open). The caching/expiry rules are shared with the panel; see
  // `SignedUrlCache` in documents.ts.
  private _signedDocs = new SignedUrlCache();
  // Signed URLs of the task covers (#399): the thumbnail on the row, and the original
  // that a tap opens.
  private _photoUrls = new TaskPhotoUrlCache();
  // HA label registry (id -> entry), fetched once so label chips can show real
  // names rather than raw ids. Empty until loaded; lookups fall back to the id.
  private _labels: Record<string, HassLabel> = {};
  private _loaded = false;
  // Set when the last load failed (e.g. integration not set up); rendered as an
  // error instead of an endless spinner. Cleared on the next successful load.
  private _error = false;
  // What the shown tasks cover, and whether a load must follow (`refresh-machine.ts`).
  private _live: RefreshState = INITIAL_REFRESH;
  // Task ids with a completion request in flight, so a double-tap of Done can't
  // record two completions.
  private _completing = new Set<string>();
  private _edit: EditState = { task: null };
  // Which draft a save answer belongs to (see `draft-step.ts`).
  private _draft: DraftState = INITIAL_DRAFT;
  // The note quick-view dialog: read-only, so it carries only which task it is
  // showing, unlike `_edit` (which also carries the form's draft).
  private _noteView: { task: Task | null } = { task: null };
  // The keys of the closed groups. `_seeded` holds the keys already decided from the
  // collapse options (#435): each group is decided once, so a refresh never closes a
  // group the user is reading and a toggle by the user always wins.
  private _collapsed = new Set<string>();
  private _seeded = new Set<string>();
  private _liveHassEls: Array<{ hass?: Hass }> = [];
  private _unsub?: () => void;
  private _subscribing = false;
  private _refreshing: Promise<void> | null = null;
  // The next load for the callers that came while `_refreshing` ran. See `_refresh`.
  private _refreshAfter: Promise<void> | null = null;
  private _booted = false;
  // Rows that Show more has added beyond `max_items`. In memory only, never saved.
  private _extraRows = 0;
  // The first task that Show more added, and the text for the live region.
  private _moreFocusIds: string[] = [];
  private _moreAnnounce = '';
  // Set in disconnectedCallback, reset in connectedCallback: guards the gap in
  // `_subscribe` where an in-flight subscribeEvents resolves after we've detached.
  private _disconnected = false;
  // The open "mark done?" dialog, held so that the card can take it down when it detaches.
  private _confirmHandle: ConfirmHandle | null = null;
  // The websocket connection our event subscription is bound to, so we can
  // re-subscribe if HA hands us a fresh connection after a reconnect.
  private _subConn?: Hass['connection'];
  // The connection that refused our subscription (F09-1). We do not try again on
  // that connection: each refusal is one more ERROR line in the Home Assistant log.
  private _refusedConn?: Hass['connection'];
  // The `todo/item/subscribe` subscription (F09-3). Home Assistant sends the to-do
  // items each time the Home Keeper data changes, for every user, so this is the
  // refresh signal for a rename, a note edit or a snooze too.
  private _itemsUnsub?: () => void;
  private _itemsConn?: Hass['connection'];
  private _itemsSubscribing = false;
  private _itemsRefusedConn?: Hass['connection'];

  // ── Lovelace lifecycle ──────────────────────────────────────────────────────
  static async getConfigElement(): Promise<HTMLElement> {
    await ensureHaComponents();
    return document.createElement('home-keeper-card-editor');
  }

  static getStubConfig(): HomeKeeperCardConfig {
    // A new card starts bounded: a home with thousands of tasks must not draw them all.
    // An existing card never gets this key, because an absent key means off.
    return {
      type: 'custom:home-keeper-card',
      filter: 'all',
      sort: 'due',
      group_by: 'none',
      max_items: 10,
    };
  }

  setConfig(config: HomeKeeperCardConfig): void {
    if (!config || typeof config !== 'object') {
      throw new Error('Invalid Home Keeper card configuration');
    }
    const profileBefore = this._config.profile;
    const collapseBefore = collapseSignature(this._config);
    const maxItemsBefore = this._config.max_items;
    this._config = normalizeCardConfig(config);
    // A new row limit starts the Show more count over. The count is in memory only.
    if (this._config.max_items !== maxItemsBefore) this._extraRows = 0;
    // A change to a collapse option starts the groups over from the new options.
    if (collapseSignature(this._config) !== collapseBefore) {
      this._collapsed.clear();
      this._seeded.clear();
    }
    // A newly chosen profile needs the profile list, or the card cannot apply it
    // until the next refresh (F05-4).
    if (this._loaded && this._config.profile && this._config.profile !== profileBefore) {
      void this._loadProfiles().then(() => this._render());
    }
    if (this._loaded) this._render();
  }

  /** Estimated height in masonry/legacy views (≈ one unit per visible row). */
  getCardSize(): number {
    if (!this._loaded) return 3;
    const n = this._visibleCount();
    if (this._isHiddenEmpty(n)) return 0;
    return Math.max(3, Math.min(n + 1, 12));
  }

  /** Make the card freely resizable in sections view (content scrolls). */
  getGridOptions(): Record<string, unknown> {
    return { columns: 12, rows: 4, min_columns: 6, min_rows: 2 };
  }

  set hass(hass: Hass) {
    const first = !this._hass;
    setLanguage(hass.language);
    setTimeZone(hass.config?.time_zone);
    this._hass = hass;
    for (const el of this._liveHassEls) el.hass = hass;
    // (Re)subscribe — picks up a fresh connection after a websocket reconnect.
    void this._subscribe();
    if (first) {
      if (this._booted) void this._refresh();
      else void this._boot();
      return;
    }
    // Refresh when any Home Keeper entity changes (completion, add/edit/delete
    // from any surface) — cheap signal over the relevant states.
    this._live = refreshStep(this._live, {
      type: 'signal',
      sig: this._stateSignal(hass),
      busy: !this._loaded,
      now: Date.now(),
    });
    this._loadIfPending();
  }

  /** A pushed event says that the tasks changed. A load that runs now does not cover it. */
  private _noteChange(): void {
    this._live = refreshStep(this._live, { type: 'change' });
    this._loadIfPending();
  }

  private _loadIfPending(): void {
    if (shouldLoad(this._live, !this._loaded, Date.now())) void this._refresh();
  }
  get hass(): Hass | undefined {
    return this._hass;
  }

  connectedCallback(): void {
    if (!this.shadowRoot) this.attachShadow({ mode: 'open' });
    this._disconnected = false;
    this._inPicker = isInCardPicker(this);
    void this._subscribe();
    void this._boot();
  }

  disconnectedCallback(): void {
    this._disconnected = true;
    this._confirmHandle?.close();
    this._confirmHandle = null;
    if (this._unsub) {
      this._unsub();
      this._unsub = undefined;
      this._subConn = undefined;
    }
    if (this._itemsUnsub) {
      this._itemsUnsub();
      this._itemsUnsub = undefined;
      this._itemsConn = undefined;
    }
  }

  /** One-time first paint: wait for lazy HA components, then render + load. */
  private async _boot(): Promise<void> {
    if (this._booted) return;
    this._booted = true;
    if (!this.shadowRoot) this.attachShadow({ mode: 'open' });
    // An element that is not there after 2 s upgrades in place when it comes.
    await Promise.all(
      [ensureHaComponents(), ...REQUIRED_COMPONENTS.map((n) => customElements.whenDefined(n))].map(
        (ready) => Promise.race([ready, new Promise((r) => setTimeout(r, 2000))]),
      ),
    );
    await this._loadLabels();
    this._render();
    if (this._hass && !this._loaded && !this._refreshing) await this._refresh();
  }

  /** Fetch the HA label registry once (best-effort) so chips can show names. */
  private async _loadLabels(): Promise<void> {
    if (!this._hass || Object.keys(this._labels).length) return;
    try {
      this._labels = await api.getLabels(this._hass);
    } catch {
      // Registry unavailable — chips fall back to the raw label id.
    }
  }

  /**
   * Cheap fingerprint of the Home Keeper entities, shared with the panel (see
   * `hkStateSignal`). It is a fallback signal only. Home Assistant changes
   * `last_updated` only when a state or an attribute changes, so a rename, a note
   * edit or a snooze often leaves it the same (F09-3). The to-do item subscription
   * (`_subscribeItems`) is the main signal.
   */
  private _stateSignal(hass: Hass): string {
    return hkStateSignal(hass.states);
  }

  /**
   * Subscribe to the task-completed event for instant cross-surface updates.
   *
   * Only an admin can subscribe. Home Assistant lets a non-admin subscribe only to
   * the core events in its allowlist, and it logs an ERROR for each refusal. The
   * card calls this on each `hass` update, so an attempt for a non-admin would
   * write one error for each state push. A non-admin card refreshes through the
   * state signal only. If a subscription fails on a connection, we do not try it
   * again on that connection.
   */
  private async _subscribe(): Promise<void> {
    void this._subscribeItems();
    const conn = this._hass?.connection;
    if (!conn) return;
    if (this._hass?.user?.is_admin === false) return;
    if (this._refusedConn === conn) return;
    // Drop a stale subscription if HA reconnected with a new connection object.
    if (this._unsub && this._subConn && this._subConn !== conn) {
      this._unsub();
      this._unsub = undefined;
    }
    if (this._unsub || this._subscribing) return;
    this._subscribing = true;
    try {
      const unsub = await conn.subscribeEvents(
        () => this._noteChange(),
        'home_keeper_task_completed',
      );
      // If we detached during the await, the subscription would leak on a dead
      // element — drop it immediately rather than storing it.
      if (this._disconnected) {
        unsub();
        return;
      }
      this._unsub = unsub;
      this._subConn = conn;
    } catch {
      // Subscription unavailable — the state-signal path still keeps us current.
      // Remember the refusal, so the next `hass` update does not send it again.
      this._refusedConn = conn;
    } finally {
      this._subscribing = false;
    }
  }

  /**
   * Subscribe to the items of the Home Keeper to-do list (F09-3).
   *
   * The to-do entity is a coordinator entity, so Home Assistant pushes its items to
   * this subscription on each coordinator update, which follows each change to the
   * task data. Any user can send `todo/item/subscribe`. The first message is the
   * current list, which the card has already loaded, so the card ignores it.
   */
  private async _subscribeItems(): Promise<void> {
    const conn = this._hass?.connection;
    if (!conn?.subscribeMessage) return;
    if (this._itemsRefusedConn === conn) return;
    if (this._itemsUnsub && this._itemsConn !== conn) {
      this._itemsUnsub();
      this._itemsUnsub = undefined;
    }
    if (this._itemsUnsub || this._itemsSubscribing) return;
    this._itemsSubscribing = true;
    let first = true;
    try {
      const unsub = await conn.subscribeMessage(
        () => {
          if (first) {
            first = false;
            return;
          }
          this._noteChange();
        },
        { type: 'todo/item/subscribe', entity_id: todoEntityId(this._hass) },
      );
      if (this._disconnected) {
        unsub();
        return;
      }
      this._itemsUnsub = unsub;
      this._itemsConn = conn;
    } catch {
      // No to-do entity (for example, it is disabled). The state signal stays.
      this._itemsRefusedConn = conn;
    } finally {
      this._itemsSubscribing = false;
    }
  }

  /**
   * Load the tasks. At most 1 load runs. A caller usually refreshes after its own
   * write, and a load that runs now can have read the data before that write. So the
   * caller waits for the next load, which all callers during this load share.
   */
  private _refresh(): Promise<void> {
    if (!this._hass) return Promise.resolve();
    if (this._refreshing) {
      this._refreshAfter ??= this._refreshing
        .catch(() => undefined)
        .then(() => {
          this._refreshAfter = null;
          return this._refreshing ?? this._refresh();
        });
      return this._refreshAfter;
    }
    this._refreshing = this._load();
    return this._refreshing;
  }

  /** The load itself. `_refresh` calls it only when `_hass` is set. */
  private async _load(): Promise<void> {
    this._live = refreshStep(this._live, { type: 'start', sig: this._stateSignal(this._hass!) });
    let ok = false;
    try {
      this._tasks = await api.getTasks(this._hass!);
      // The skip/snooze switches. Best-effort and non-fatal: the card is not
      // admin-only, and if this ever fails both verbs stay at their default (on)
      // rather than the caret silently vanishing from every row.
      this._options = (await api.getOptions(this._hass!).catch(() => null))?.options ?? this._options;
      // Profiles are only needed when the card filters by one; fetch best-effort.
      if (this._config.profile) await this._loadProfiles();
      // Appliance data is only needed to resolve per-task "show on card" links (either
      // explicit card_links or a linked part's product URL); fetch best-effort and
      // only when a task actually references one. A device chip also needs it, to
      // point at its appliance page.
      this._assets = this._tasks.some(
        (tk) => tk.card_links?.length || partLinksToShow(tk).length || tk.device_id,
      )
        ? await api.getAssets(this._hass!).catch(() => [] as Asset[])
        : [];
      // Pre-sign any pinned file documents so their chips render as plain anchors.
      await this._signDocuments();
      await this._signCovers();
      this._error = false;
      ok = true;
    } catch (err) {
      // Surface an error rather than spinning forever. We still mark the card
      // "loaded" so the live-refresh path keeps retrying on the next state
      // change (e.g. once the integration finishes setting up).
      this._error = true;
      // eslint-disable-next-line no-console
      console.error('home-keeper-card: failed to load tasks', err);
    } finally {
      this._loaded = true;
      this._refreshing = null;
      this._live = refreshStep(this._live, { type: 'done', ok, now: Date.now(), echoMs: 0 });
    }
    this._renderAfterRefresh();
    this._loadIfPending();
  }

  /**
   * Fetch the saved profiles. A failed fetch keeps the last list (F05-4): an empty
   * list would make the configured profile look deleted.
   */
  private async _loadProfiles(): Promise<void> {
    if (!this._hass) return;
    const profiles = await api.getProfiles(this._hass).catch(() => null);
    if (profiles) this._profiles = profiles;
  }

  /** The configured profile, or undefined when the card has none or it is gone. */
  private _profile(): Profile | undefined {
    const wanted = this._config.profile;
    if (!wanted) return undefined;
    return this._profiles.find((p) => p.id === wanted || p.name === wanted);
  }

  /** Whether the card names a profile that does not exist (F05-4). */
  private _profileMissing(): boolean {
    return !!this._config.profile && !this._profile();
  }


  /**
   * Show the result of a refresh (X11-3).
   *
   * A refresh can come from any Home Keeper change, also while the user types in
   * the create form or uses a dialog. A full render replaces the whole shadow tree,
   * so the focused field goes away and focus falls to the page body. The next keys
   * then go to the global hotkeys of Home Assistant. While an overlay is open, we
   * replace only the list. The form and the dialogs stay in the DOM.
   *
   * An open note is for a task that can be gone now. Then the full render closes
   * the note (see `_renderNoteDialog`).
   */
  private _renderAfterRefresh(): void {
    const noteGone =
      this._isOpen('note') && !this._tasks.some((x) => x.id === this._noteView.task?.id);
    if (this._busy() && !noteGone && this._patchBody()) return;
    this._render();
  }

  /** Replace only the list body. Returns false when there is no body to patch. */
  private _patchBody(): boolean {
    const body = this.shadowRoot?.querySelector<HTMLElement>('.hk-body');
    if (!body) return false;
    this._applyHiddenEmpty();
    this._ensureMarkdown();
    body.innerHTML = this._bodyHtml();
    this._hydrateList(body);
    return true;
  }

  // ── data shaping ──────────────────────────────────────────────────────────
  /** The filtered+sorted task list (pre-grouping, pre-truncation). */
  private _shaped(now = Date.now()): Task[] {
    const devices = this._hass?.devices;
    const areas = this._hass?.areas;
    // A configured profile defines the task set; otherwise use the card's own filters.
    // The card's Limit to labels still narrows a profile result (#492).
    // A profile that is gone shows no rows, not every task (F05-4).
    if (this._profileMissing()) return [];
    const profile = this._profile();
    const filtered = profile
      ? this._tasks.filter(
          (t) =>
            profileMatches(t, profile.filter, devices, areas, now) &&
            matchesCardLabels(t, this._config, devices, areas),
        )
      : filterTasks(this._tasks, this._config, devices, now, areas);
    return sortTasks(filtered, this._config.sort ?? 'due', areas, devices);
  }

  /** The row limit: `max_items` (0 = none), and never above the preview cap in a preview. */
  private _maxItems(): number {
    const max = Math.max(0, Number(this._config.max_items) || 0);
    if (!this._preview && !this._inPicker) return max;
    return max > 0 ? Math.min(max, PREVIEW_MAX_ITEMS) : PREVIEW_MAX_ITEMS;
  }

  /** The rows shown now: `max_items` plus the rows that Show more has added. */
  private _rowLimit(): number {
    const max = this._maxItems();
    return max > 0 ? max + this._extraRows : 0;
  }

  private _visibleCount(): number {
    const shaped = this._shaped();
    const max = this._rowLimit();
    return max > 0 ? Math.min(shaped.length, max) : shaped.length;
  }

  /** Whether `hide_when_empty` should collapse the card given `n` visible rows —
   *  only once loaded without error, and only when nothing matches the
   *  configured filter (loading/error states always stay visible). Takes `n`
   *  rather than calling `_visibleCount()` itself so callers that already
   *  computed it (getCardSize, _render) don't re-run `_shaped()`. */
  private _isHiddenEmpty(n: number): boolean {
    return (
      !!this._config.hide_when_empty &&
      this._loaded &&
      !this._error &&
      !this._profileMissing() &&
      n === 0
    );
  }

  // ── completion / CRUD ───────────────────────────────────────────────────────
  /** A completion-blocked task (e.g. a synced problem sensor) can't be marked done
   *  here — its owning integration clears it. Explain why instead of completing. */
  private _notifyBlocked(task: Task): void {
    toast(this, task.managed_by?.completion_prompt || t('done.blocked'));
  }

  private async _complete(task: Task): Promise<void> {
    // Ignore a re-entrant tap while this task's completion is already in flight,
    // so a double-click doesn't record two completions.
    if (!this._hass || this._completing.has(task.id)) return;
    // A task that *requires* completion detail can't be finished from the card's
    // quick mark-done (there's no dialog here) — send the user to the panel, where
    // the capture dialog lives. (Optional capture still quick-completes; details
    // can be added later by editing the completion in the panel.)
    // A scan-locked task is completed by scanning its tag and nowhere else — not
    // even in the panel — so this explains and stops, rather than sending the user
    // somewhere that would refuse them just the same.
    if (scanRequired(task)) {
      toast(this, t('done.needsScan'));
      return;
    }
    if (task.completion_detail === 'required') {
      toast(this, t('done.needsDetails'));
      navigateTo(taskPageHref(task.id));
      return;
    }
    const prompt = task.managed_by?.completion_prompt;
    // Open steps ask first, also when the card does not confirm a Done. 1 dialog says it
    // all, so a prompt of the managing integration goes above the text about the steps.
    const question = openStepsQuestion(task);
    if (question) {
      const body = [prompt, question.body].filter(Boolean).join('\n\n');
      this._askComplete({ ...question, body }, () => void this._record(task));
      return;
    }
    if (this._config.confirm_complete || prompt) {
      // The same dialog the panel uses. Nothing is lost by saying yes, so the button
      // is the plain primary one and says what it does.
      this._askComplete(
        {
          title: prompt || t('confirm.completeTask', { name: task.name }),
          body: '',
          confirmLabel: t('btn.done'),
        },
        () => void this._record(task),
      );
      return;
    }
    await this._record(task);
  }

  /** Ask "mark done?" in the shared dialog; *onYes* runs only on the confirm button. */
  private _askComplete(
    question: { title: string; body: string; confirmLabel: string },
    onYes: () => void,
  ): void {
    this._confirmHandle?.close();
    this._openOverlay('confirm');
    const close = (): void => {
      this._confirmHandle?.close();
      this._confirmHandle = null;
      this._closeOverlay('confirm');
      this._render();
    };
    this._confirmHandle = mountConfirm(
      { ...question, tone: 'primary' },
      {
        onCancel: close,
        onConfirm: () => {
          close();
          onYes();
        },
      },
    );
  }

  private async _record(task: Task): Promise<void> {
    if (!this._hass || this._completing.has(task.id)) return;
    this._completing.add(task.id);
    try {
      await api.completeTask(this._hass, task.id);
    } catch (err) {
      console.error('home-keeper-card: complete failed', err);
      // Tell the user that the completion was not recorded (F05-5).
      toast(this, t('error.actionFailed'));
    } finally {
      this._completing.delete(task.id);
    }
    await this._refresh();
  }

  /**
   * Pull a task's due date to today, independent of its periodic schedule.
   *
   * No dialog — a single tap does it, mirroring how Snooze/Skip need a dialog for
   * their extra input but this needs none. Not a completion: last_completed and
   * the recurrence are untouched.
   */
  private async _setDueToday(task: Task): Promise<void> {
    if (!this._hass) return;
    try {
      await api.setDueToday(this._hass, task.id);
    } catch (err) {
      console.error('home-keeper-card: set due today failed', err);
      toast(this, t('error.actionFailed'));
      return;
    }
    await this._refresh();
  }

  private _openCreate(): void {
    this._edit = {
      task: { recurrence_type: 'floating', interval: 1, unit: 'months' },
    };
    this._draft = draftStep(this._draft, { type: 'replace' });
    this._openOverlay('taskForm');
    this._render();
  }
  private _closeForm(): void {
    releaseStaged(this._edit.photos, (url) => URL.revokeObjectURL(url));
    this._edit = { task: null };
    this._draft = draftStep(this._draft, { type: 'replace' });
    this._closeOverlay('taskForm');
    this._render();
  }

  /**
   * Open the read-only note quick-view for *task*, so its full note is reachable
   * without leaving the dashboard or showing it in every row. Editing a note stays
   * panel-only, so this dialog offers no form, only Close.
   */
  private _openNote(task: Task): void {
    this._noteView = { task };
    this._openOverlay('note');
    this._render();
  }
  private _closeNote(): void {
    this._noteView = { task: null };
    this._closeOverlay('note');
    this._render();
  }

  private async _submitForm(button?: Element | null): Promise<void> {
    const hass = this._hass;
    const edit = this._edit;
    const task = edit.task;
    if (!hass || !task) return;
    if (!task.name || !String(task.name).trim()) {
      edit.error = t('error.nameRequired');
      this._render();
      return;
    }
    // The card only *creates* tasks (the header "+" button). Editing and deleting
    // live in the sidebar panel, so there's no update/delete path here. A second
    // press while the add runs (a device-linked add waits for a reload) must not
    // create a second task (X12-4).
    // The form can close, and a new one can open, before the server answers. An answer
    // for a draft that is no longer open changes nothing on the form that is open now.
    const draftId = this._draft.current;
    const isOpenDraft = (): boolean => {
      this._draft = draftStep(this._draft, { type: 'answer', draftId });
      return this._draft.verdict === 'fresh';
    };
    await guardWrite(
      edit,
      async () => {
        try {
          const created = await api.addTask(hass, buildTaskPayload(task));
          // The photos upload now that the task has an id. A failed photo does not
          // undo the task, and the form closes, so a second Create cannot make a
          // second task. A toast says how many photos failed.
          const staged = edit.photos ?? [];
          const { failed } = staged.length
            ? await uploadStaged(staged, (photoId, file) =>
                api.uploadTaskPhoto(hass, created.id, photoId, file),
              )
            : { failed: [] };
          if (isOpenDraft()) this._closeForm();
          if (failed.length) toast(this, tn('photos.uploadPartial', failed.length));
          await this._refresh();
        } catch (err) {
          const message = String((err as { message?: string })?.message || err);
          if (!isOpenDraft()) {
            toast(this, message);
            return;
          }
          edit.error = message;
          this._render();
        }
      },
      button,
    );
  }

  // ── rendering ───────────────────────────────────────────────────────────────
  /** See the panel's `_ensureMarkdown` — register HA's lazy `ha-markdown`, then
   *  re-render so notes upgrade from the escaped-text fallback. Inside a dashboard
   *  `window.loadCardHelpers` is always present, so this normally settles on the
   *  first paint. */
  private _ensureMarkdown(): void {
    if (markdownReady()) return;
    void ensureMarkdown(2000).then((ok) => {
      // Never while the form or a dialog is open: the render would take the field
      // that has the keyboard away. The next render upgrades the notes.
      if (ok && !this._busy()) this._render();
    });
  }

  private _render(): void {
    if (!this.shadowRoot) return;
    // Collapse the whole card out of masonry/grid layouts when configured to
    // hide on an empty result (see getCardSize) — re-evaluated on every render
    // so the card reappears as soon as a task matches again.
    this._applyHiddenEmpty();
    this._ensureMarkdown();
    this._liveHassEls = [];
    // The control that has the keyboard is about to be replaced. Note it, so the new
    // one gets the keyboard back (the panel does the same in `_render`).
    const kept = cardKeyFor((this.shadowRoot.activeElement as HTMLElement | null) ?? null);
    const title = this._config.title ?? t('tab.tasks');
    const showAdd = this._config.show_add !== false;
    const body = this._bodyHtml();

    const header =
      title || showAdd
        ? `<div class="hk-head">
             <div class="hk-title">${escapeHTML(title)}</div>
             ${showAdd ? `<ha-icon-button id="hk-add" label="${escapeHTML(t('btn.addTask'))}"></ha-icon-button>` : ''}
           </div>`
        : '';

    this.shadowRoot.innerHTML = `
      <style>${STYLES}</style>
      <ha-card>
        ${header}
        <div id="hk-form-host"></div>
        <div class="hk-body">${body}</div>
        <div class="hk-sr hk-live" role="status" aria-live="polite"></div>
      </ha-card>`;
    this._hydrate();
    // An overlay that closed gives the keyboard back to the control that opened it.
    // Without one, the control that had it keeps it.
    const back = this._overlay.focus;
    if (back !== null) this._overlay = overlayStep(this._overlay, { type: 'focused' });
    const target = back ?? kept;
    if (target !== null) this._focus(target);
  }

  /**
   * Give the keyboard to the control that *key* names, and try again on the next frame
   * if it did not take it.
   *
   * A Home Assistant element takes the keyboard only once its own inner button has
   * rendered, and an element that this render has just made is always still
   * upgrading. The first call then does nothing, or throws. The retry finds the
   * control by its key again, because another render can have replaced it in between.
   * It runs only while the keyboard is on nothing or on that control, so it never
   * takes it from a control that the user has moved to (the panel's `_focus` has the
   * same rule).
   */
  private _focus(key: string): void {
    const root = this.shadowRoot;
    if (!root) return;
    const attempt = (): HTMLElement | null => {
      const el = root.querySelector<HTMLElement>(key);
      try {
        el?.focus({ preventScroll: true });
      } catch {
        // Not ready to take focus yet. The retry below is the one that lands.
      }
      return el;
    };
    const el = attempt();
    if (!el || root.activeElement === el || typeof requestAnimationFrame !== 'function') return;
    requestAnimationFrame(() => {
      const active = root.activeElement;
      const now = root.querySelector<HTMLElement>(key);
      if (now && (!active || active === now)) attempt();
    });
  }

  /** Collapse the card when `hide_when_empty` applies (see getCardSize). */
  private _applyHiddenEmpty(): void {
    this.style.display = this._loaded && this._isHiddenEmpty(this._visibleCount()) ? 'none' : '';
  }

  /** The markup inside `.hk-body`: the spinner, the load error, or the list. */
  private _bodyHtml(): string {
    if (!this._loaded) {
      return `<div class="hk-loading"><ha-spinner size="large"></ha-spinner></div>`;
    }
    if (this._error) {
      return `<div class="hk-empty"><ha-alert alert-type="error">${escapeHTML(t('card.loadError'))}</ha-alert></div>`;
    }
    return this._listHtml();
  }

  private _listHtml(): string {
    const now = Date.now();
    if (this._profileMissing()) {
      const msg = t('card.profileMissing', { name: this._config.profile ?? '' });
      return `<div class="hk-empty"><ha-alert alert-type="warning">${escapeHTML(msg)}</ha-alert></div>`;
    }
    const shaped = this._shaped(now);
    if (!shaped.length) {
      const empty = this._tasks.length ? t('tasks.noMatch') : t('card.empty');
      return `<div class="hk-empty"><ha-alert alert-type="info">${escapeHTML(empty)}</ha-alert></div>`;
    }
    const max = this._rowLimit();
    const visible = max > 0 ? shaped.slice(0, max) : shaped;
    const hidden = shaped.length - visible.length;

    const groups = groupTasks(
      visible,
      this._config.group_by ?? 'none',
      this._hass?.areas,
      this._hass?.devices,
      now,
    );
    const list = this._renderGroups(groups);
    return `${list}${this._moreHtml(hidden)}`;
  }

  /** The end of a cut list. A real card gets a Show more button. A preview gets the old
   *  text line, because it has no room to grow. */
  private _moreHtml(hidden: number): string {
    if (hidden <= 0) return '';
    if (this._preview || this._inPicker) {
      return `<div class="hk-more">${escapeHTML(tn('card.moreHidden', hidden, { n: hidden }))}</div>`;
    }
    const n = Math.min(showMoreStep(this._maxItems()), hidden);
    const label = t('card.showMore', { n, left: hidden });
    return `<button type="button" class="hk-more-btn">${escapeHTML(label)}</button>`;
  }

  /** Show the next rows in place. Focus goes to the first new row, and the live region
   *  says how many rows came. */
  private _showMore(): void {
    const shaped = this._shaped();
    const max = this._maxItems();
    const before = this._rowLimit();
    if (max <= 0 || before >= shaped.length) return;
    const after = nextShowLimit(before, max, shaped.length);
    this._extraRows += after - before;
    this._moreFocusIds = shaped.slice(before, after).map((x) => x.id);
    this._moreAnnounce = t('card.moreShown', { n: after - before });
    this._renderAfterRefresh();
    this._finishShowMore();
  }

  /** Move focus to the first new row that the user can see, and fill the live region. */
  private _finishShowMore(): void {
    const root = this.shadowRoot;
    if (!root) return;
    const ids = new Set(this._moreFocusIds);
    this._moreFocusIds = [];
    const row = Array.from(root.querySelectorAll<HTMLElement>('.hk-row[data-task-id]')).find(
      (el) => ids.has(el.dataset.taskId ?? '') && !el.closest('details:not([open])'),
    );
    if (row) {
      row.setAttribute('tabindex', '-1');
      row.focus();
      // A browser can drop a focus call that runs inside the click that removed the
      // pressed button. Ask again on the next frame if the row did not take the focus.
      requestAnimationFrame(() => {
        if (row.isConnected && root.activeElement !== row) row.focus();
      });
    }
    const live = root.querySelector<HTMLElement>('.hk-live');
    if (live) live.textContent = this._moreAnnounce;
    this._moreAnnounce = '';
  }

  private _renderGroups(groups: Group[]): string {
    if (groups.length === 1 && !groups[0].label) {
      return groups[0].items.map((task) => this._row(task)).join('');
    }
    return groups
      .map((g) => {
        if (!this._seeded.has(g.key)) {
          this._seeded.add(g.key);
          if (startsCollapsed(g, this._config)) this._collapsed.add(g.key);
        }
        const open = this._collapsed.has(g.key) ? '' : 'open';
        return `
          <details class="hk-group" data-group-key="${escapeHTML(g.key)}" ${open}>
            <summary>
              <span class="hk-group-title">${escapeHTML(g.label)}</span>
              <span class="hk-group-count">${g.items.length}</span>
            </summary>
            <div>${g.items.map((task) => this._row(task)).join('')}</div>
          </details>`;
      })
      .join('');
  }

  /**
   * Pre-mint signed URLs for every pinned **file** document so its chip can be a plain
   * `<a href>` opened by a native tap. This sidesteps the iOS app's WKWebView, which
   * blocks a `window.open` issued after the async signing round-trip (links open fine
   * because they're native anchors with no async gap). The caching, expiry and eviction
   * rules live in `SignedUrlCache`; this just says *which* files the card shows.
   * Best-effort — a failed sign just leaves that chip out until the next refresh.
   */
  private async _signDocuments(): Promise<void> {
    if (!this._hass) return;
    const needed: SignedFileRef[] = [];
    for (const task of this._tasks) {
      for (const ref of task.card_links ?? []) {
        const doc = this._assets
          .find((a) => a.id === ref.asset_id)
          ?.documents?.find((d) => d.id === ref.entry_id);
        if (doc?.kind === 'file' && doc.filename) {
          needed.push({ kind: 'document', assetId: ref.asset_id, id: ref.entry_id });
        }
      }
    }
    await this._signedDocs.ensure(this._hass, needed);
  }

  /**
   * Pre-mint the URLs of each task's cover, in 1 batch: the thumbnail for the row and
   * the original for the link around it. Best-effort, like `_signDocuments`: a row
   * shows no cover until its URLs are signed.
   */
  private async _signCovers(): Promise<void> {
    if (!this._hass) return;
    const refs = this._tasks.flatMap((task) => {
      const cover = coverOf(task);
      return cover
        ? [
            { taskId: task.id, photoId: cover.id, thumb: true },
            { taskId: task.id, photoId: cover.id, thumb: false },
          ]
        : [];
    });
    await this._photoUrls.ensure(this._hass, refs).catch(() => false);
  }

  /** The cover of *task* as a link to the original, or '' until both URLs are signed. */
  private _coverHtml(task: Task): string {
    const cover = coverOf(task);
    if (!cover) return '';
    const thumb = this._photoUrls.getByKey(taskPhotoKey({ taskId: task.id, photoId: cover.id, thumb: true }));
    const full = this._photoUrls.getByKey(taskPhotoKey({ taskId: task.id, photoId: cover.id, thumb: false }));
    if (!thumb || !full) return '';
    return `<a class="hk-cover" href="${safeFileHref(full)}" target="_blank" rel="noopener" aria-label="${escapeHTML(
      t('photos.open', { name: cover.name }),
    )}"><img src="${safeFileHref(thumb)}" alt="${escapeHTML(
      t('photos.coverAlt', { task: task.name }),
    )}" loading="lazy" decoding="async" /></a>`;
  }

  /**
   * Resolve a task's `card_links` references against the loaded appliance data into
   * renderable document chips, each a plain anchor. A **link** document / metadata link
   * uses its stored URL; an **uploaded file** uses the signed URL pre-minted by
   * `_signDocuments` (skipped until it's signed). References to deleted entries — or
   * link URLs that aren't plain http(s) — are silently dropped (defence-in-depth even
   * though the backend only stores http(s)).
   */
  private _resolveDocuments(task: Task): DocumentChip[] {
    const refs = task.card_links;
    if (!refs?.length || !this._assets.length) return [];
    const isHttp = isHttpUrl;
    const out: DocumentChip[] = [];
    for (const ref of refs) {
      const asset = this._assets.find((a) => a.id === ref.asset_id);
      if (!asset) continue;
      // Document ids and metadata ids never collide (both server-minted, distinctly
      // namespaced), so a document match is authoritative — resolve it and move on.
      const doc = asset.documents?.find((d) => d.id === ref.entry_id);
      if (doc) {
        if (!isDisplayableDocument(doc)) continue;
        if (doc.kind === 'file') {
          // Use the signed URL pre-minted at refresh; skip until it's available.
          const signed = this._signedDocs.get({
            kind: 'document',
            assetId: ref.asset_id,
            id: ref.entry_id,
          });
          if (signed) out.push({ name: documentLabel(doc), url: signed, icon: MDI_FILE });
        } else if (doc.url && isHttp(doc.url)) {
          out.push({ name: documentLabel(doc), url: doc.url, icon: MDI_OPEN_IN_NEW_ICON });
        }
        continue;
      }
      const meta = asset.metadata?.find(
        (m) => m.id === ref.entry_id && m.type === 'link' && m.value,
      );
      if (meta?.value && isHttp(meta.value)) {
        out.push({ name: meta.label, url: meta.value, icon: MDI_OPEN_IN_NEW_ICON });
      }
    }
    return out;
  }

  /**
   * Resolve each of a task's linked parts (an auto-generated wear-item task's own
   * part, or each consumable the user linked) to a document chip pointing at the
   * part's product URL, when it has one. Unlike `_resolveDocuments`, this has no
   * fallback "show the name anyway" — a part without a `url` contributes no chip.
   */
  private _resolvePartLinks(task: Task): DocumentChip[] {
    const out: DocumentChip[] = [];
    for (const link of partLinksToShow(task)) {
      const asset = this._assets.find((a) => a.id === link.asset_id);
      const part = asset?.parts?.find((p) => p.id === link.part_id);
      if (!part?.url) continue;
      // A buy reminder says what the link is: the store, by its host name.
      const host = isBuyTask(task) ? urlHost(part.url) : '';
      const name = host ? t('chip.store', { host }) : part.name;
      out.push({ name, url: part.url, icon: MDI_OPEN_IN_NEW_ICON });
    }
    return out;
  }

  /** One document link rendered as a primary-tinted chip, wrapped in an anchor opened by
   *  a native tap (works in the iOS app's WKWebView; file URLs are pre-signed in
   *  `_signDocuments`). Shares the `.hk-task-chip-link` wrapper with URL-bearing
   *  `task_chips` so it sits inline in the same chip row. */
  private _documentChip(chip: DocumentChip): string {
    const name = escapeHTML(chip.name);
    const iconSlot = `<ha-icon slot="icon" icon="${escapeHTML(chip.icon)}" class="hk-chip-ic"></ha-icon>`;
    // `safeFileHref`, not `safeHref`: an uploaded file's chip carries a server-minted
    // *site-relative* signed URL, which the http(s)-only guard would blank. Guarding
    // here as well as at resolution time is deliberate — `escapeHTML` alone does not
    // neutralise a `javascript:` URI in href position, and a chip can originate in
    // another integration's `add_task` call.
    return `<a class="hk-task-chip-link hk-link-chip" href="${safeFileHref(chip.url)}" target="_blank" rel="noopener noreferrer" title="${name}"><ha-assist-chip label="${name}">${iconSlot}</ha-assist-chip></a>`;
  }

  private _row(task: Task): string {
    // The danger rail follows the status pill: a buy reminder reads "Low stock" rather
    // than "Overdue" (see `statusChipHtml`), so it must not also carry the red edge
    // that says this work is late.
    // A switched-off task gets no overdue rail, the same as the panel row (F05-7).
    const overdue = task.enabled !== false && isOverdue(task) && !isBuyTask(task);
    const statusChip = statusChipHtml(task, this._hass, {
      counted: countedProgress(task, this._assets, this._tasks),
    });
    // How far the checklist is (#658). The boxes are on the task page.
    const steps = stepCounts(task);
    const stepsChip = steps.total
      ? `<ha-assist-chip class="hk-steps-chip" label="${escapeHTML(stepCountText(steps))}"></ha-assist-chip>`
      : '';
    // Managed-by reads as a compact icon-only chip (the integration's own icon,
    // else a generic one) with the full "Managed by X" as a hover/long-press
    // tooltip — keeps the row tight instead of a full-width pill.
    const mb = task.managed_by;
    let managedChip = '';
    if (mb) {
      const tip = escapeHTML(t('chip.managed', { name: mb.display_name }));
      const icon = escapeHTML(mb.icon || 'mdi:puzzle');
      managedChip = `<span class="hk-managed" title="${tip}" role="img" aria-label="${tip}"><ha-icon icon="${icon}"></ha-icon></span>`;
    }
    // 1 chip for the place: the device chip if the device name resolves, else the
    // area chip.
    let areaChip = '';
    if (this._config.show_area !== false) {
      const dev = task.device_id ? deviceName(this._hass?.devices, task.device_id) : '';
      const area = dev ? '' : areaName(this._hass?.areas, task.area_id);
      if (dev) areaChip = this._deviceChip(task, dev);
      else if (area) areaChip = `<ha-assist-chip label="${escapeHTML(area)}"></ha-assist-chip>`;
    }
    // The NFC/RFID binding. The card never fetches HA's tag registry (it stays as
    // light as it can), so the chip is a generic marker rather than the tag's name —
    // the panel's task page is where the actual tag is named.
    let tagChip = '';
    if (task.tag_id) {
      const locked = scanRequired(task);
      const tip = escapeHTML(locked ? t('chip.scanLock.tip') : t('chip.nfc.tip'));
      const icon = locked ? 'mdi:lock' : 'mdi:nfc-variant';
      tagChip = `<ha-assist-chip class="hk-tag" label="${escapeHTML(t('chip.nfc'))}" title="${tip}"><ha-icon slot="icon" icon="${icon}" class="hk-chip-ic"></ha-icon></ha-assist-chip>`;
    }
    // A task with a note gets a one-tap quick-view, independent of the card's "Show
    // notes" row setting — the point is a compact row that still reaches the note.
    // Editing stays panel-only, so this affordance only ever opens a read-only dialog.
    let noteChip = '';
    if (task.notes && task.notes.trim()) {
      noteChip = `<ha-assist-chip class="hk-note-chip hk-link-chip" data-id="${escapeHTML(task.id)}" label="${escapeHTML(t('chip.note'))}"><ha-icon slot="icon" icon="${MDI_NOTE}" class="hk-chip-ic"></ha-icon></ha-assist-chip>`;
    }
    let labelChips = '';
    if (this._config.show_labels && task.labels?.length) {
      const labels = Object.keys(this._labels).length ? this._labels : this._hass?.labels;
      labelChips = task.labels
        .map(
          (id) =>
            `<ha-assist-chip class="hk-label" label="${escapeHTML(labelName(labels, id))}"></ha-assist-chip>`,
        )
        .join('');
    }
    // The line under the name: the schedule and the completion count. Each part has
    // its own row setting (#432). If both are off, the line is not rendered.
    const n = task.completions?.length ?? 0;
    const metaParts: string[] = [];
    if (this._config.show_schedule !== false) metaParts.push(escapeHTML(recurrenceSummary(task)));
    if (n && this._config.show_history_count !== false) {
      metaParts.push(escapeHTML(tn('history.count', n)));
    }
    const meta = metaParts.length ? `<div class="hk-meta">${metaParts.join(' · ')}</div>` : '';
    const notes =
      this._config.show_notes && task.notes
        ? `<div class="hk-notes">${markdownBlock(task.notes)}</div>`
        : '';
    // Integration-provided metadata chips (e.g. battery type from Battery Notes).
    // Chips with a URL become links; icon slot is populated when present. The panel
    // renders the same chips from the same builder, so the two surfaces cannot drift.
    const taskChipsHtml = taskChipsList(task).join('');
    // Per-task "show on card" documents — links/metadata open in a new tab; uploaded
    // files open via a signed URL minted on click (see `_hydrate`). Each linked
    // part's product URL (if any) rides along as one more chip. These render as link-chips
    // inline in the same `.hk-chips` row as the rest.
    const docs = [...this._resolvePartLinks(task), ...this._resolveDocuments(task)];
    const docsHtml = docs.map((d) => this._documentChip(d)).join('');
    // A monitored task has nothing to complete — its owner or the sensor watcher arms
    // it; hide the action. A completion-blocked task (a synced problem sensor) keeps a
    // *disabled* mark-done that, on tap, explains its source clears it.
    const dormant = isMonitoredDormant(task);
    // A completed one-off (do-once, now dormant) is also nothing to complete — hide Done.
    const completedOneOff = isCompletedOneOff(task);
    // A scan-locked task greys its mark-done the same way a source-cleared one does:
    // tapping it explains that the tag is the only way in.
    const blocked = Boolean(task.managed_by?.completion_blocked) || scanRequired(task);
    const done =
      dormant || completedOneOff
        ? ''
        : `<ha-icon-button class="hk-done${blocked ? ' blocked' : ''}" data-id="${escapeHTML(task.id)}" label="${escapeHTML(t('btn.done'))}"></ha-icon-button>`;
    return `
      <div class="hk-row${overdue ? ' overdue' : ''}" data-task-id="${escapeHTML(task.id)}">
        <div class="grow">
          ${this._coverHtml(task)}
          <div class="hk-name"><a class="hk-name-link" data-id="${escapeHTML(task.id)}" href="${escapeHTML(taskPageHref(task.id))}">${escapeHTML(task.name)}</a></div>
          ${meta}
          ${notes}
          <div class="hk-chips">${statusChip}${stepsChip}${areaChip}${tagChip}${noteChip}${labelChips}${taskChipsHtml}${docsHtml}${managedChip}</div>
        </div>
        <div class="hk-acts">${this._deferActions(task)}${done}</div>
      </div>`;
  }

  /**
   * The chip for the task's device. It is a link, the same as the panel's device
   * chip: it opens the appliance page when an appliance has the device (#446). The
   * panel shows that page to every user (#444). Else an admin gets the Home Assistant
   * device page. That page is admin-only, so for other users the chip then only
   * shows the name.
   */
  private _deviceChip(task: Task, name: string): string {
    const label = escapeHTML(name);
    const asset = task.device_id ? assetForTask(task, this._assets) : undefined;
    if (!task.device_id || (!asset && !this._hass?.user?.is_admin)) {
      return `<ha-assist-chip label="${label}"></ha-assist-chip>`;
    }
    const href = asset
      ? `/home-keeper${buildPath({ view: 'appliances', detail: { kind: 'asset', id: asset.id } })}`
      : `/config/devices/device/${encodeURIComponent(task.device_id)}`;
    const tip = escapeHTML(asset ? t('chip.device.appliance.tip') : t('chip.device.tip'));
    return `<ha-assist-chip class="hk-device-chip hk-link-chip" role="link" tabindex="0" data-href="${escapeHTML(
      href,
    )}" label="${label}" title="${tip}"></ha-assist-chip>`;
  }

  /** Snooze and Skip for this row, ahead of Done. Empty when neither is on offer. */
  private _deferActions(task: Task): string {
    return deferRowActions(task, deferVerbs(task, this._options));
  }

  // ── hydration ─────────────────────────────────────────────────────────────
  private _hydrate(): void {
    const root = this.shadowRoot;
    if (!root) return;

    const add = root.getElementById('hk-add');
    if (add) {
      (add as HTMLElement & { path?: string }).path = MDI_PLUS;
      add.addEventListener('click', () => this._openCreate());
    }

    const host = root.getElementById('hk-form-host');
    if (host && this._isOpen('taskForm')) this._renderForm(host);

    const body = root.querySelector<HTMLElement>('.hk-body');
    if (body) this._hydrateList(body);

    if (host && this._isOpen('snooze')) {
      renderSnoozeDialog(this._deferHost, this._snooze, host, () => {
        this._snooze = emptySnoozeState();
        this._closeOverlay('snooze');
        this._render();
      });
    }
    if (host && this._isOpen('skip')) {
      renderSkipDialog(this._deferHost, this._skip, host, () => {
        this._skip = emptySkipState();
        this._closeOverlay('skip');
        this._render();
      });
    }
    if (host && this._isOpen('note')) this._renderNoteDialog(host);
  }

  /**
   * Wire the rows in *root* (the `.hk-body`). A refresh while an overlay is open
   * replaces only the body, so this part must run without the header and the form.
   */
  private _hydrateList(root: HTMLElement): void {
    // `markdownBlock` carries its text in `data-md`; `content` is a property, so it
    // has to be assigned after the markup lands in the DOM.
    wireMarkdown(root);

    root.querySelector<HTMLElement>('.hk-more-btn')?.addEventListener('click', () => {
      this._showMore();
    });

    root.querySelectorAll<HTMLElement>('.hk-row > .grow').forEach((left) => {
      const link = left.querySelector<HTMLAnchorElement>('.hk-name-link');
      if (!link) return;
      let down: { x: number; y: number } | null = null;
      left.addEventListener('pointerdown', (e) => {
        down = { x: e.clientX, y: e.clientY };
      });
      left.addEventListener('click', (e) => {
        if (!opensTaskPage(e, down)) return;
        // The browser must not load the page of the link, and Home Assistant must not
        // follow it a second time.
        e.preventDefault();
        navigateTo(link.getAttribute('href')!);
      });
    });

    root.querySelectorAll<HTMLElement>('.hk-done').forEach((b) => {
      (b as HTMLElement & { path?: string }).path = MDI_CHECK;
      b.addEventListener('click', (e) => {
        e.stopPropagation();
        const task = this._tasks.find((x) => x.id === b.dataset.id);
        if (!task) return;
        if (task.managed_by?.completion_blocked) this._notifyBlocked(task);
        else void this._complete(task);
      });
    });

    /**
     * Wire one row action: tap to open its dialog, press and hold to be told what it
     * does.
     *
     * Two icons on a row are quick to reach and say nothing about themselves, so the
     * only way to learn them would be to try one and watch the schedule move. Hold
     * reads out the same line the panel's menu shows under each verb, and the hold
     * deliberately does *not* then act — someone holding to ask a question has not
     * agreed to have it answered by doing the thing.
     *
     * `title` covers a pointer hovering; this covers touch, where there is no hover.
     *
     * *pressKey*, when given, is the whole held message. A verb whose label and hint
     * restate each other — "Due today", "Move the due date to today" — reads as an
     * echo once they are joined, so it says the sentence instead.
     */
    const wireAction = (
      cls: string,
      icon: string,
      labelKey: string,
      hintKey: string,
      open: (task: Task) => void,
      pressKey?: string,
    ): void => {
      root.querySelectorAll<HTMLElement>(cls).forEach((b) => {
        (b as HTMLElement & { path?: string }).path = icon;
        let timer: number | undefined;
        let explained = false;
        // No pointermove here: a finger never holds perfectly still, so cancelling on
        // movement would make the hold near-impossible on the surface it exists for.
        // A scroll sends pointercancel, which is the signal that actually means it.
        const cancel = (): void => {
          if (timer !== undefined) window.clearTimeout(timer);
          timer = undefined;
        };
        b.addEventListener('pointerdown', () => {
          explained = false;
          timer = window.setTimeout(() => {
            explained = true;
            toast(this, pressKey ? t(pressKey) : `${t(labelKey)} — ${t(hintKey)}`);
          }, LONG_PRESS_MS);
        });
        for (const evt of ['pointerup', 'pointerleave', 'pointercancel']) {
          b.addEventListener(evt, cancel);
        }
        b.addEventListener('click', (e) => {
          e.stopPropagation();
          if (explained) {
            explained = false;
            return;
          }
          const task = this._tasks.find((x) => x.id === b.dataset.id);
          if (task) open(task);
        });
      });
    };
    wireAction('.hk-defer-snooze', MDI_CLOCK, 'btn.snooze', 'defer.snoozeHint', (task) => {
      this._snooze = snoozeStateFor(task, undefined, setDueTime(this._options));
      this._openOverlay('snooze');
      this._render();
    });
    wireAction('.hk-defer-skip', MDI_SKIP, 'btn.skip', 'defer.skipHint', (task) => {
      this._skip = { ...emptySkipState(), task };
      this._openOverlay('skip');
      this._render();
    });
    wireAction(
      '.hk-defer-due-today',
      MDI_DUE_TODAY,
      'btn.dueToday',
      'defer.dueTodayHint',
      (task) => void this._setDueToday(task),
      'defer.dueTodayPress',
    );

    root.querySelectorAll<HTMLElement>('.hk-device-chip').forEach((chip) => {
      const href = chip.dataset.href;
      if (!href) return;
      const go = (e: Event): void => {
        e.stopPropagation();
        navigateTo(href);
      };
      chip.addEventListener('click', go);
      chip.addEventListener('keydown', (e) => {
        const key = (e as KeyboardEvent).key;
        if (key === 'Enter' || key === ' ') {
          e.preventDefault();
          go(e);
        }
      });
    });

    root.querySelectorAll<HTMLElement>('.hk-note-chip').forEach((chip) => {
      chip.addEventListener('click', (e) => {
        // The chip opens the note, so the row must not open the task page.
        e.stopPropagation();
        const task = this._tasks.find((x) => x.id === chip.dataset.id);
        if (task) this._openNote(task);
      });
    });

    root.querySelectorAll<HTMLDetailsElement>('details.hk-group').forEach((d) =>
      d.addEventListener('toggle', () => {
        const key = d.dataset.groupKey || '';
        if (d.open) this._collapsed.delete(key);
        else this._collapsed.add(key);
      }),
    );
  }

  /**
   * Render the note quick-view dialog into *host*: the full note, as Markdown, and
   * a single Close button. Read-only — editing a note stays panel-only, matching
   * how the card already creates but never edits a task.
   */
  private _renderNoteDialog(host: HTMLElement): void {
    // Re-resolve by id rather than trusting the captured object: a live entity push
    // re-renders the card while the dialog is open, and `_noteView.task` is then the
    // task as it was at open time, not as the store has it now. A task deleted from
    // another surface is gone from `_tasks`, and a note for a task that no longer
    // exists is worse than no note, so close instead of showing the captured copy.
    const open = this._noteView.task;
    if (!open) return;
    const task = this._tasks.find((x) => x.id === open.id);
    if (!task) {
      // Clear the state rather than call `_closeNote`: this runs inside `_hydrate`,
      // and that would re-render the card part way through hydrating it. This pass
      // already draws no dialog, so there is nothing to undo.
      this._noteView = { task: null };
      this._overlay = overlayStep(this._overlay, { type: 'close', kind: 'note' });
      this._overlay = overlayStep(this._overlay, { type: 'focused' });
      return;
    }
    const { dialog, body, footer, mount } = makeDialog(t('note.viewTitle', { name: task.name }), () => {
      if (this._isOpen('note')) this._closeNote();
    });
    body.classList.add('hk-note-body');
    body.innerHTML = markdownBlock(task.notes);

    const close = document.createElement('ha-button');
    close.setAttribute('slot', 'secondaryAction');
    setBtnWeight(close, 'tertiary');
    close.textContent = t('btn.close');
    close.addEventListener('click', () => this._closeNote());
    footer.appendChild(close);

    mount();
    host.appendChild(dialog);
    wireMarkdown(body);
  }

  /**
   * The photos of the new task: the picked photos with Remove, and Add photo. The
   * first photo is the cover. The card has no Make cover; the panel has it.
   */
  private _formPhotos(): HTMLElement {
    const list = this._edit.photos ?? [];
    const box = document.createElement('div');
    box.className = 'hk-form-photos';
    const add =
      list.length < MAX_TASK_PHOTOS
        ? `<ha-button class="hk-photo-add" appearance="plain"><ha-icon slot="start" icon="mdi:camera-plus-outline"></ha-icon>${escapeHTML(
            t('photos.add'),
          )}</ha-button>`
        : '';
    box.innerHTML = `${list.length ? `<div class="hk-photo-strip">${stagedTilesHtml(list, false)}</div>` : ''}${add}`;
    box.querySelectorAll<HTMLElement>('.hk-staged-remove').forEach((btn) => {
      btn.innerHTML = '<ha-icon icon="mdi:close"></ha-icon>';
      btn.addEventListener('click', () => {
        this._edit.photos = unstage(this._edit.photos ?? [], btn.dataset.stagedKey ?? '', (u) =>
          URL.revokeObjectURL(u),
        );
        this._render();
      });
    });
    const addBtn = box.querySelector<HTMLElement>('.hk-photo-add');
    if (addBtn) {
      const picker = document.createElement('input');
      picker.type = 'file';
      picker.accept = STAGED_PHOTO_ACCEPT;
      picker.multiple = true;
      picker.style.display = 'none';
      picker.addEventListener('change', () => {
        const res = stageFiles(this._edit.photos ?? [], Array.from(picker.files ?? []), (f) =>
          URL.createObjectURL(f),
        );
        picker.value = '';
        this._edit.photos = res.list;
        // A refused file shows on the form's error line. A clean pick clears only a
        // refusal from an earlier pick, never another error such as "Name required".
        const first = res.rejected[0];
        if (first) {
          this._edit.error = rejectionMessage(first.file, first.reason);
          this._edit.photoError = this._edit.error;
        } else if (this._edit.error && this._edit.error === this._edit.photoError) {
          this._edit.error = undefined;
        }
        this._render();
      });
      addBtn.addEventListener('click', () => picker.click());
      box.appendChild(picker);
    }
    return box;
  }

  /** Render the card's *create* form (the header "+"). Editing/deleting lives in
   *  the sidebar panel, so this is always a new-task form. */
  private _renderForm(host: HTMLElement): void {
    const task = this._edit.task || {};
    const wrap = document.createElement('div');
    wrap.className = 'hk-form';
    wrap.innerHTML = `<div class="hk-form-title">${escapeHTML(t('form.task.new'))}</div>`;

    const form = createHaForm();
    form.hass = this._hass;
    form.schema = taskSchema(task) as unknown[];
    form.data = taskFormData(task);
    // Season windows repeat one control, so every window reads one set of labels.
    form.computeLabel = (s: { name: string }): string =>
      s.name ? t('field.' + seasonFieldLabelKey(s.name)) : '';
    form.addEventListener('value-changed', (e: Event) => {
      const value = (e as CustomEvent<{ value: Record<string, unknown> }>).detail.value;
      // Which fields the form shows, before this edit. The recurrence type is not the
      // only answer that reveals fields — the time backstop and the active-season
      // switch do too — so the whole visible-schema key decides whether to re-render,
      // the same way the panel's form does it.
      const prevSchemaKey = taskFormSchemaKey(this._edit.task ?? {});
      const prev = this._edit.task ?? {};
      // A fixed task's rule and its Repeats/Every arrive together; whichever the
      // user changed decides the other (see reconcileRuleEdit).
      this._edit.task = reconcileRuleEdit(prev, {
        ...prev,
        ...value,
        interval: Number(value.interval) || 1,
      } as Partial<Task>);
      this._edit.error = undefined;
      if (taskFormSchemaKey(this._edit.task) !== prevSchemaKey) this._render();
    });
    this._liveHassEls.push(form);
    wrap.appendChild(form);
    wrap.appendChild(this._formPhotos());

    if (this._edit.error) {
      const err = document.createElement('ha-alert');
      err.setAttribute('alert-type', 'error');
      err.textContent = this._edit.error;
      wrap.appendChild(err);
    }

    const actions = document.createElement('div');
    actions.className = 'hk-form-actions';
    const save = document.createElement('ha-button');
    save.id = 'hk-create';
    // The 1 primary action of the form. Cancel is tertiary (frontend rules).
    setBtnWeight(save, 'primary');
    save.textContent = t('btn.create');
    save.addEventListener('click', () => void this._submitForm(save));
    const cancel = document.createElement('ha-button');
    setBtnWeight(cancel, 'tertiary');
    cancel.textContent = t('btn.cancel');
    cancel.addEventListener('click', () => this._closeForm());
    actions.append(save, cancel);
    wrap.appendChild(actions);
    host.appendChild(wrap);
  }
}

/** GUI editor for the card configuration. Built from a single `ha-form`. */
export class HomeKeeperCardEditor extends HTMLElement {
  private _hass?: Hass;
  private _config: HomeKeeperCardConfig = { type: '' };
  private _form?: HaFormElement;
  private _profiles: Profile[] = [];
  // Whether the profile fetch has resolved (even to an empty list). Tracked separately
  // from `_profiles.length` so a legitimately empty result doesn't re-hit the API on
  // every `set hass`.
  private _profilesLoaded = false;

  setConfig(config: HomeKeeperCardConfig): void {
    this._config = { ...config };
    this._update();
  }

  set hass(hass: Hass) {
    this._hass = hass;
    if (this._form) this._form.hass = hass;
    void this._maybeLoadProfiles();
  }

  private async _maybeLoadProfiles(): Promise<void> {
    if (!this._hass || this._profilesLoaded) return;
    this._profilesLoaded = true;
    this._profiles = await api.getProfiles(this._hass).catch(() => [] as Profile[]);
    if (this._profiles.length && this._form) this._form.schema = this._schema() as unknown[];
  }

  connectedCallback(): void {
    if (!this.shadowRoot) this.attachShadow({ mode: 'open' });
    this._render();
  }

  private _schema(): FormField[] {
    return [
      { name: 'title', selector: selText() },
      {
        name: 'profile',
        selector: selSelect([
          { value: '', label: S.profileNone },
          ...this._profiles.map((p) => ({ value: p.id, label: p.name })),
        ]),
      },
      {
        name: '',
        type: 'grid',
        schema: [
          { name: 'filter', selector: selSelect(FILTER_OPTS) },
          { name: 'sort', selector: selSelect(SORT_OPTS) },
          { name: 'group_by', selector: selSelect(GROUP_OPTS) },
        ],
      },
      {
        name: '',
        type: 'grid',
        schema: [
          { name: 'collapsed', selector: selBool() },
          { name: 'collapse_above', selector: selNumber(0) },
        ],
      },
      {
        name: 'collapsed_groups',
        selector: {
          select: {
            mode: 'dropdown',
            options: COLLAPSE_STATUS_OPTS,
            multiple: true,
            custom_value: true,
            sort: false,
          },
        },
      },
      { name: 'areas', selector: selArea(true) },
      { name: 'devices', selector: selDevice(true) },
      { name: 'labels', selector: selLabel(true) },
      { name: 'label_match', selector: selSelect(LABEL_MATCH_OPTS) },
      { name: 'recurrence_types', selector: selSelect(RECURRENCE_OPTS, true) },
      {
        name: '',
        type: 'grid',
        schema: [
          { name: 'horizon_days', selector: selNumber(0) },
          { name: 'max_items', selector: selNumber(0) },
        ],
      },
      {
        name: '',
        type: 'grid',
        schema: [
          { name: 'show_add', selector: selBool() },
          { name: 'show_notes', selector: selBool() },
          { name: 'show_area', selector: selBool() },
          { name: 'show_labels', selector: selBool() },
          { name: 'show_schedule', selector: selBool() },
          { name: 'show_history_count', selector: selBool() },
          { name: 'hide_managed', selector: selBool() },
          { name: 'show_disabled', selector: selBool() },
          { name: 'confirm_complete', selector: selBool() },
          { name: 'hide_when_empty', selector: selBool() },
        ],
      },
    ];
  }

  private _render(): void {
    if (!this.shadowRoot) return;
    const form = createHaForm();
    form.hass = this._hass;
    form.schema = this._schema() as unknown[];
    form.data = this._config as unknown as Record<string, unknown>;
    form.computeLabel = (s: { name: string }): string => S[s.name] ?? s.name;
    form.addEventListener('value-changed', (e: Event) => {
      const value = (e as CustomEvent<{ value: Record<string, unknown> }>).detail.value;
      this._config = { ...this._config, ...value } as HomeKeeperCardConfig;
      this.dispatchEvent(
        new CustomEvent('config-changed', {
          detail: { config: this._config },
          bubbles: true,
          composed: true,
        }),
      );
    });
    this._form = form;
    this.shadowRoot.innerHTML = '';
    this.shadowRoot.appendChild(form);
  }

  private _update(): void {
    if (this._form) this._form.data = this._config as unknown as Record<string, unknown>;
  }
}

/** Card metadata for the dashboard "Add card" picker. */
export const CARD_NAME = S.name;
export const CARD_DESCRIPTION = S.description;
