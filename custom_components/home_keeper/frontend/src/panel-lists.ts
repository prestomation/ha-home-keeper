/**
 * The two lists the panel opens on — tasks and appliances — and the cards they are
 * made of: the first-run intro banner, the preset suggestions card
 * (`panel-preset-nudge.ts`), the orphaned-integration banner and its
 * cleanup, the flat/tree appliance layout, and the one wiring pass that makes a row's
 * quick actions live.
 *
 * The cards render the chip vocabulary from `panel-chips.ts` and are arranged by the
 * grouping glue in `panel-controls.ts`; what is here is the row itself — what a task
 * or an appliance says about itself in a list, and which of its actions ride along.
 *
 * Everything is a free function over a `PanelHost` (see `panel-host.ts`).
 */

import * as api from './api';
import { assetMatchesQuery, bucketByKey } from './card-filter';
import { makeDialog } from './dialogs';
import { t, tn } from './i18n';
import {
  consumableRowChip,
  deviceChip,
  isManagedOrphan,
  managedChip,
  onActivate,
  stepsChip,
  tagChip,
  taskChipsList,
  virtualDeviceChip,
} from './panel-chips';
import { topOverlay } from './overlay-state';
import {
  activeProfile,
  effectiveGroup,
  groupAssets,
  groupTasks,
  listedTasks,
  renderBoard,
  renderGroups,
} from './panel-controls';
import { deferMenu, openSkip, openSnooze, setDueToday, verbsFor } from './panel-defer';
import { confirmDestructive, openCompletionDialog } from './panel-dialogs';
import type { PanelHost } from './panel-host';
import { listCoverHtml } from './panel-photo-markup';
import { presetNudgeCard, wirePresetNudge } from './panel-preset-nudge';
import { spendStrip, wireSpend } from './panel-spend';
import { TASK_CARD_INLINE_CHIPS } from './panel-styles';
import { partsBody, wirePartsView } from './panel-parts';
import { LS_TREE_COLLAPSED } from './panel-types';
import {
  blocksMenu,
  isPressed,
  opensPage,
  pressStep,
  type PressEvent,
  type PressState,
} from './press-machine';
import {
  sheetActions,
  sheetFlags,
  shortDueLabel,
  urgencyClass,
  type SheetAction,
} from './task-layout';
import type { Asset, Task } from './types';
import {
  areaName,
  assetForTask,
  assetSummary,
  btnAttrs,
  buildAssetTree,
  assetTitle,
  escapeHTML,
  formatDate,
  isBuyTask,
  isCompletedOneOff,
  isMonitoredDormant,
  isOverdue,
  recurrenceSummary,
  scanRequired,
  countedProgress,
  setBtnWeight,
  statusChipHtml,
  statusText,
  toast,
  type AssetTreeEntry,
} from './utils';

/** A press held at least this long opens the task's page rather than its action
 *  sheet — the same threshold the dashboard card uses for its own press and hold
 *  (see `card.ts`). */
const HOLD_MS = 500;

/** One-time orientation banner that explains the kinds of tasks a newcomer will see
 *  mixed in the list. Dismissed permanently, server-side per-user (see
 *  `_introDismissed`). Empty once dismissed. */
function introCard(p: PanelHost): string {
  if (p._introDismissed) return '';
  return `
      <div class="hk-intro">
        <div class="hk-intro-head">
          <div class="hk-form-title">${escapeHTML(t('tasks.intro.title'))}</div>
          <ha-icon-button class="hk-intro-dismiss" label="${escapeHTML(
            t('tasks.intro.dismiss'),
          )}"><ha-icon icon="mdi:close"></ha-icon></ha-icon-button>
        </div>
        <div class="hk-intro-body">${escapeHTML(t('tasks.intro.body'))}</div>
        <ul>
          <li>${t('tasks.intro.recurring')}</li>
          <li>${t('tasks.intro.monitored')}</li>
          <li>${t('tasks.intro.companion')}</li>
        </ul>
        <ha-button ${btnAttrs('tertiary')} class="hk-intro-dismiss">${escapeHTML(t('tasks.intro.dismiss'))}</ha-button>
      </div>`;
}

/** What sits above the rows: the intro card, the preset nudge, the spend strip and the orphan banner. */
function listHead(p: PanelHost): string {
  // The compact spend strip. A phone hides it and shows the spend button instead.
  return `${introCard(p)}${presetNudgeCard(p)}${spendStrip(p, 'compact')}${orphanBanner(p)}`;
}

/** The tasks the list shows, by due date. The scope, the Profile and the search choose them. */
function sortedListed(p: PanelHost, now: number): Task[] {
  const tasks = listedTasks(p, now);
  tasks.sort((a, b) => {
    const ad = a.next_due ? new Date(a.next_due).getTime() : Infinity;
    const bd = b.next_due ? new Date(b.next_due).getTime() : Infinity;
    return ad - bd;
  });
  return tasks;
}

export function tasksList(p: PanelHost): string {
  const intro = introCard(p) + presetNudgeCard(p) + spendStrip(p, 'compact');
  if (!p._tasks.length) {
    const addTask = `<b>${escapeHTML(t('btn.addTask'))}</b>`;
    return `${intro}<ha-alert alert-type="info">${t('tasks.empty', { addTask })}</ha-alert>`;
  }
  const now = Date.now();
  const tasks = sortedListed(p, now);
  const profile = activeProfile(p);
  if (!tasks.length) {
    // Closing the loop the other way: an empty result carries the way back to the
    // full list, so the dead end is escapable even when it was a Profile rather
    // than a scope pill that emptied it.
    const showAll =
      p._filter === 'all' && !profile && !p._query
        ? ''
        : `<ha-button slot="action" ${btnAttrs('secondary')} id="hk-show-all">${escapeHTML(
            t('tasks.showAll'),
          )}</ha-button>`;
    return `${intro}<ha-alert alert-type="info">${escapeHTML(t('tasks.noMatch'))}${showAll}</ha-alert>`;
  }
  const groups = groupTasks(p, tasks, now);
  const head = `${intro}${orphanBanner(p)}`;
  if (p._taskLayout === 'tiles') {
    return `${head}${renderGroups(p, groups, (task) => taskTile(p, task), 'hk-tiles')}`;
  }
  if (p._taskLayout === 'board') {
    return `${head}${renderBoard(groups, (task) => boardCard(p, task))}`;
  }
  return `${head}${renderGroups(p, groups, (task) => taskCard(p, task))}`;
}

/** One list row: the task id and the markup of its card. */
export interface ListRow {
  id: string;
  html: string;
}

/** One group of rows. A list with no group heading is 1 group with an empty label. */
export interface ListGroup {
  key: string;
  label: string;
  rows: ListRow[];
}

/** The task list as data, so that `panel-list-patch.ts` can keep the rows that did not change. */
export interface TaskListModel {
  head: string;
  groups: ListGroup[];
}

/**
 * The task list as `tasksList` draws it, split into the head and the rows.
 *
 * Returns null where the list is not a list of rows: the empty states, and the tiles
 * and the board, which are drawn as 1 string.
 */
export function taskListModel(p: PanelHost): TaskListModel | null {
  if (p._taskLayout !== 'rows' || !p._tasks.length) return null;
  const now = Date.now();
  const tasks = sortedListed(p, now);
  if (!tasks.length) return null;
  return {
    head: listHead(p),
    groups: groupTasks(p, tasks, now).map((g) => ({
      key: g.key,
      label: g.label,
      rows: g.items.map((task) => ({ id: task.id, html: taskCard(p, task) })),
    })),
  };
}

/**
 * A dismissable-style warning shown above the task list when one or more managed
 * tasks have been orphaned (their integration was uninstalled/disabled). Offers a
 * "Remove orphaned tasks" cleanup (it asks first) so the user is not stuck with tasks no
 * integration owns any more.
 */
function orphanBanner(p: PanelHost): string {
  // The cleanup is admin-only, so a view-only user does not get the banner.
  if (p._readOnly()) return '';
  const n = p._tasks.filter((task) => isManagedOrphan(p, task)).length;
  if (!n) return '';
  return `
      <ha-alert alert-type="warning" class="hk-orphan-banner">
        ${escapeHTML(tn('managed.orphanBanner', n))}
        <ha-button slot="action" ${btnAttrs('danger')} id="cleanup-orphans-btn">${escapeHTML(
          t('btn.removeOrphaned'),
        )}</ha-button>
      </ha-alert>`;
}

/**
 * Delete every orphaned managed task (the bulk cleanup action), after a confirmation
 * that names the count (F07-5). One backend call deletes them all, with one save and
 * at most one reload (X08-1); a loop of single deletes reloaded once per task.
 */
function cleanupOrphans(p: PanelHost): void {
  const n = p._tasks.filter((task) => isManagedOrphan(p, task)).length;
  if (!n) return;
  confirmDestructive(p, {
    title: tn('confirm.deleteOrphans', n),
    confirmLabel: t('confirm.btn.deleteOrphans'),
    body: `${tn('managed.orphanBanner', n)} ${t('confirm.cannotUndo')}`,
    onConfirm: () => void removeOrphans(p),
  });
}

async function removeOrphans(p: PanelHost): Promise<void> {
  if (!p._hass) return;
  try {
    await api.deleteOrphanedTasks(p._hass);
  } catch (err) {
    toast(p, String((err as { message?: string })?.message || err));
  }
  await p._refresh();
}

/**
 * The appliance list. A view-only user gets a banner above it that says why the page
 * has no way to add or change an appliance.
 */
export function assetsList(p: PanelHost): string {
  return `${viewOnlyBanner(p)}${p._partsView ? partsBody(p) : assetsListBody(p)}`;
}

/**
 * The banner above the appliance list for a user who is not an admin, or ''. Both
 * texts are in the markup, and the phone rules show the short one.
 */
function viewOnlyBanner(p: PanelHost): string {
  if (!p._readOnly()) return '';
  return `
      <ha-alert alert-type="info" class="hk-view-only-banner">
        <b>${escapeHTML(t('appliances.viewOnly.title'))}</b>
        <span class="hk-view-only-long">${escapeHTML(t('appliances.viewOnly.body'))}</span>
        <span class="hk-view-only-short">${escapeHTML(t('appliances.viewOnly.short'))}</span>
      </ha-alert>`;
}

function assetsListBody(p: PanelHost): string {
  if (!p._assets.length) {
    return `<ha-alert alert-type="info">${escapeHTML(t('appliances.empty'))}</ha-alert>`;
  }
  const archived = p._assetFilter === 'archived';
  let filtered = p._assets.filter((a) => Boolean(a.archived_at) === archived);
  if (p._query) {
    filtered = filtered.filter((a) =>
      assetMatchesQuery(a, p._query, p._hass?.devices, p._hass?.areas),
    );
  }
  if (!filtered.length) {
    // An empty Archived scope is a fact about the data. A scope emptied by something
    // the reader typed is a dead end, and gets the same way out the task list has had
    // since #262 — clearing the text only, because someone standing on Archived chose
    // to be there.
    const emptyKey = archived && !p._query ? 'appliances.archivedEmpty' : 'appliances.noMatch';
    const showAll = p._query
      ? `<ha-button slot="action" ${btnAttrs('secondary')} id="hk-show-all">${escapeHTML(
          t('appliances.showAll'),
        )}</ha-button>`
      : '';
    return `<ha-alert alert-type="info">${escapeHTML(t(emptyKey))}${showAll}</ha-alert>`;
  }
  // Sort on the title the row shows. An appliance on an existing device can have no
  // name of its own and shows its device's name, so sorting on `name` put every such
  // appliance first (F07-6).
  const devices = p._hass?.devices;
  const cmp = (a: Asset, b: Asset) =>
    assetTitle(a, devices).localeCompare(assetTitle(b, devices));
  if (p._assetView === 'tree') {
    const tree = buildAssetTree(filtered, cmp);
    const renderEntries = (entries: AssetTreeEntry<Asset>[]): string => {
      const sub = (start: number, parentDepth: number): [string, number] => {
        let html = '';
        let i = start;
        while (i < entries.length && entries[i].depth > parentDepth) {
          const entry = entries[i];
          const depth = entry.depth;
          const hasChildren = i + 1 < entries.length && entries[i + 1].depth > depth;
          if (hasChildren) {
            const [childrenHtml, nextI] = sub(i + 1, depth);
            // A search opens every group, as it opens the grouped sections: a match
            // under a collapsed parent must not stay hidden (F07-10).
            const isOpen = !!p._query || !p._treeCollapsed.has(entry.item.id);
            html += `<div class="hk-tree-group${isOpen ? ' hk-tree-open' : ''}">
                ${assetCard(p, entry.item, depth, false, entry.item.id)}
                <div class="hk-tree-children">${childrenHtml}</div>
              </div>`;
            i = nextI;
          } else {
            i++;
            html += assetCard(p, entry.item, depth);
          }
        }
        return [html, i];
      };
      const [html] = sub(0, -1);
      return html;
    };
    if (effectiveGroup(p) === 'area') {
      const chunks: Array<{ root: Asset; entries: AssetTreeEntry<Asset>[] }> = [];
      for (let i = 0; i < tree.length; ) {
        const rootEntry = tree[i];
        let j = i + 1;
        while (j < tree.length && tree[j].depth > rootEntry.depth) j++;
        chunks.push({ root: rootEntry.item, entries: tree.slice(i, j) });
        i = j;
      }
      const areaGroups = bucketByKey(
        chunks,
        (c) => c.root.area_id ?? undefined,
        (id) => areaName(p._hass?.areas, id),
        t('section.unassigned'),
        'area',
      );
      return renderGroups(p, areaGroups, (c) => renderEntries(c.entries));
    }
    return renderEntries(tree);
  }
  const assets = [...filtered].sort(cmp);
  return renderGroups(p, groupAssets(p, assets), (asset) => assetCard(p, asset));
}

/**
 * A task's meta line: how it recurs, when it is due, and how often it was done.
 *
 * The list row and the action sheet both show it, so a tile or a board card
 * opens onto the same facts the row carries.
 */
function taskMetaHtml(p: PanelHost, task: Task): string {
  const completedOneOff = isCompletedOneOff(task);
  // A switched-off task shows no due date. The stored one is frozen at whatever it was
  // when the task went off, so printing it states a deadline Home Keeper will not keep:
  // nothing announces it, no to-do item carries it, and the row's own status chip says
  // Disabled. The chip is the whole answer, so the meta line says nothing.
  const dueText =
    task.enabled === false
      ? ''
      : task.next_due
        ? ` · ${escapeHTML(t('form.task.due', { date: formatDate(task.next_due, p._lang()) }))}`
        : completedOneOff
          ? ` · ${escapeHTML(t('form.task.completedOn', { date: formatDate(task.last_completed, p._lang()) }))}`
          : '';
  const n = task.completions?.length ?? 0;
  return `${escapeHTML(recurrenceSummary(task))}${dueText}${n ? ` · ${escapeHTML(tn('history.count', n))}` : ''}`;
}

/** How many chips a row's chip strip shows before its "+n": 1 on a row with a stock chip. */
function inlineChipCount(strip: Element | null): number {
  return strip?.classList.contains('hk-chips-lead') ? 1 : TASK_CARD_INLINE_CHIPS;
}

function taskCard(p: PanelHost, task: Task): string {
  // The danger rail follows the status pill: a buy reminder reads "Low stock" rather
  // than "Overdue" (see `statusChipHtml`), so it must not also carry the red edge that
  // says this work is late.
  // A switched-off task is never late work, whatever its frozen date says, so it
  // never takes the red rail. The row would otherwise argue with its own status chip.
  const overdue = task.enabled !== false && isOverdue(task) && !isBuyTask(task);
  // The chip opens the appliance the task is about, not the Home Assistant device
  // page behind it — see `deviceChip`. The appliance page's own chip is the one hop
  // on to the device.
  const dev = task.device_id
    ? deviceChip(p, task.device_id, assetForTask(task, p._assets)?.id)
    : '';
  const tag = tagChip(p, task);
  const managed = managedChip(p, task);
  // A completed one-off (do-once, now dormant) shows when it was done instead of a
  // due date.
  const completedOneOff = isCompletedOneOff(task);
  // How overdue it is rides the right-hand status pill rather than the meta line, so
  // urgency reads at the end of the row instead of buried mid-sentence. `elapsed` is
  // the list row's alone: down a long list the count is what separates a week late
  // from an hour late, where a detail page already shows the date.
  const statusChip = statusChipHtml(task, p._hass, {
    elapsed: true,
    counted: countedProgress(task, p._assets, p._tasks),
  });
  // A monitored task (dormant, not due) has nothing to mark done — its owning
  // integration or the sensor watcher arms it when the condition fires; hide the
  // action. A completed one-off is already done, so it too hides Done. A
  // completion-blocked task (e.g. a synced problem sensor) keeps a *disabled* Done
  // that explains why on click, rather than silently offering no action.
  const monitored = isMonitoredDormant(task);
  // A scan-locked task keeps a *disabled* Done rather than the auto-clear caption:
  // it is still completable, just not from here, so a greyed button that explains
  // itself on tap is the honest affordance.
  const doneAction = monitored || completedOneOff
    ? ''
    : task.managed_by?.completion_blocked
      ? p._blockedDoneInline(task)
      : scanRequired(task)
        ? p._blockedDone('', task)
        : // Tonal, not solid: every row carries a Done, and a page of solid accent
          // buttons leaves the surface with no single primary action.
          `<ha-button ${btnAttrs('secondary')} class="done-btn" data-id="${escapeHTML(task.id)}">${escapeHTML(t('btn.done'))}</ha-button>`;
  // Descriptive chips (device, tag, integration) belong beside the name — they say
  // *what* this task is about, which is part of reading the title. Only the first two
  // are shown, with a "+n" for the rest; every chip stays in the DOM and the overflow
  // is hidden in CSS, so the row's contents remain inspectable and testable.
  //
  // "+n" is a button, not a caption. Most of these chips do something when clicked —
  // a device chip opens the device page, an integration-supplied chip opens its URL —
  // so folding them behind a caption would put an action one navigation away that
  // used to be one click. It unfolds the row in place instead.
  //
  // The stock chip sits with them: "AAA · 2 left" is what this task is about as
  // much as the device it is on, and it is read right where the Done button that
  // spends those spares is. A task that takes several parts shows 1 short chip.
  // The stock chip goes first (#493): the column clips what does not fit at its
  // end, and a stock chip placed after the device chip was cut off mid-word. The
  // tag chip comes next, because a scan lock explains a greyed Done.
  //
  // A stock chip and a second chip do not fit the column together: the second chip
  // and the "+n" were cut off out of view. So a row with a stock chip shows 1 chip
  // only, and "+n" counts the rest. A scan lock comes before the stock chip, because
  // it is the reason that Done is greyed.
  //
  // The step count goes before all of them (#658). It is short, and it says how far the
  // work is, so it is always in view.
  const stock = consumableRowChip(p, task);
  const lead = !stock ? [dev, tag] : scanRequired(task) ? [tag, stock, dev] : [stock, tag, dev];
  const inlineChips = [stepsChip(p, task, true), ...lead, ...taskChipsList(task), managed].filter(Boolean);
  const inlineCount = stock ? 1 : TASK_CARD_INLINE_CHIPS;
  const hiddenChips = Math.max(0, inlineChips.length - inlineCount);
  const chipsOpen = !!task.id && p._chipsExpanded.has(task.id);
  const more = hiddenChips
    ? `<button class="hk-chip-more" data-chips-more="${escapeHTML(task.id)}" aria-expanded="${
        chipsOpen ? 'true' : 'false'
      }" title="${escapeHTML(t('chip.showAll'))}">${chipsOpen ? '−' : `+${hiddenChips}`}</button>`
    : '';
  // While the drawer is editing this task, the row stays lit and undimmed so the
  // thing being edited is visible next to the form editing it.
  const editing = p._isOpen('taskForm') && !!task.id && p._edit.task?.id === task.id;
  // The cover thumbnail rides inside the clickable name block, so the row's grid
  // layouts (wide and phone) keep the same tracks (#399).
  const cover = listCoverHtml(p, task);
  // The row opens the task's detail page; "Done" stays as a quick action.
  return `
      <ha-card class="hk-card${overdue ? ' overdue' : ''}${editing ? ' hk-editing' : ''}${
        completedOneOff ? ' hk-task-done' : ''
      }" data-id="${escapeHTML(task.id)}">
        <div class="hk-card-row hk-row-task">
          <div class="grow clickable detail-open${cover ? ' hk-grow-with-cover' : ''}" data-detail-kind="task" data-detail-id="${escapeHTML(task.id)}" role="button" tabindex="0">
            ${cover}<div class="hk-grow-text">
            <div class="hk-name"><span class="hk-name-text">${escapeHTML(task.name)}</span></div>
            <div class="hk-meta">${taskMetaHtml(p, task)}</div>
            </div>
          </div>
          <div class="hk-chips hk-chips-inline${stock ? ' hk-chips-lead' : ''}${chipsOpen ? ' hk-chips-open' : ''}">${inlineChips.join('')}${more}</div>
          <span class="hk-row-spacer"></span>
          <div class="hk-status">${statusChip}</div>
          <div class="hk-card-actions">
            ${deferMenu(p, task, doneAction, 'secondary')}
          </div>
        </div>
      </ha-card>`;
}

/**
 * A task as a tile: the name over its status pill, and nothing else.
 *
 * Three to a row on a desktop and two on a phone, so a household sees a whole
 * week of work without scrolling. Everything the list row carries inline — the
 * chips, the meta line, Done and its caret — moves into the action sheet a press
 * opens (see `renderActionSheet`), because none of it fits and a tile that offered
 * half of it would be a smaller row rather than a different layout.
 *
 * The tile is one press target, so it announces itself as a button whose label
 * names the task and its status. The left rail colours it the way the row's does.
 */
function taskTile(p: PanelHost, task: Task): string {
  const hint = escapeHTML(t('layout.holdHint'));
  const opts = { elapsed: true, counted: countedProgress(task, p._assets, p._tasks) };
  const urgency = urgencyClass(task);
  const aria = escapeHTML(
    t('layout.cardAria', { name: task.name, status: statusText(task, p._hass, opts) }),
  );
  return `
      <ha-card class="hk-card hk-tile hk-press${urgency ? ` ${urgency}` : ''}" data-id="${escapeHTML(
        task.id,
      )}" role="button" tabindex="0" aria-label="${aria}" title="${hint}">
        <div class="hk-name"><span class="hk-name-text">${escapeHTML(task.name)}</span></div>
        <div class="hk-status">${statusChipHtml(task, p._hass, opts)}</div>
      </ha-card>`;
}

/**
 * A task as a board card: a dot, the name, and the due text in a few characters.
 *
 * A column is 220px wide, so this is the densest the panel draws a task. The
 * status pill does not fit beside a name, so urgency moves to the dot and the
 * date to `shortDueLabel`. The full status still reaches a screen reader through
 * the card's own label, which is the same label a tile carries.
 */
function boardCard(p: PanelHost, task: Task): string {
  const hint = escapeHTML(t('layout.holdHint'));
  const opts = { elapsed: true, counted: countedProgress(task, p._assets, p._tasks) };
  const status = statusText(task, p._hass, opts);
  const aria = escapeHTML(t('layout.cardAria', { name: task.name, status }));
  const urgency = urgencyClass(task);
  // The pill's own words wherever the short form has none, so a state reads the
  // same on the board as in the list. A counted item always takes the pill: its
  // count is the figure that matters, not a date.
  const due = (opts.counted ? '' : shortDueLabel(task)) || status;
  return `
      <button type="button" class="hk-bcard hk-press${urgency ? ` ${urgency}` : ''}" data-id="${escapeHTML(
        task.id,
      )}" role="button" tabindex="0" aria-label="${aria}" title="${hint}">
        <span class="hk-bdot" aria-hidden="true"></span>
        <span class="hk-bname">${escapeHTML(task.name)}</span>
        <span class="hk-bdue">${escapeHTML(due)}</span>
      </button>`;
}

/** Open the action sheet for *task*. *opener* is the tile or the card that was
 *  pressed. A click does not focus a button in every browser, so it is given. */
export function openActionSheet(p: PanelHost, task: Task, opener?: HTMLElement): void {
  p._actionSheet = { task };
  p._openOverlay('actionSheet', opener);
  p._render();
}

/**
 * Close the action sheet. `_render` draws the list again, so the card that opened
 * the sheet is a new element. The overlay state finds it again by its selector and
 * gives it the keyboard, so a keyboard user continues from the same task. A sheet
 * row that opens a dialog hands the card over to that dialog.
 */
export function closeActionSheet(p: PanelHost): void {
  p._actionSheet = { task: null };
  p._closeOverlay('actionSheet');
  p._render();
}

/** The icon and the label each sheet row carries. */
const SHEET_ROWS: Record<SheetAction['id'], { icon: string; key: string }> = {
  done: { icon: 'mdi:check-circle-outline', key: 'btn.done' },
  details: { icon: 'mdi:camera-outline', key: 'defer.details' },
  snooze: { icon: 'mdi:clock-outline', key: 'btn.snooze' },
  skip: { icon: 'mdi:skip-next-outline', key: 'btn.skip' },
  dueToday: { icon: 'mdi:calendar-today', key: 'btn.dueToday' },
  open: { icon: 'mdi:open-in-new', key: 'btn.openTask' },
};

/**
 * Build the action sheet for the pressed tile or board card into *host*.
 *
 * The rows are whatever `sheetActions` allows, which is the same set of guards
 * the list row's Done and its deferral caret apply — so a compact layout never
 * offers an action the row withholds. A blocked Done stays on the sheet and
 * explains itself, because "this task cannot be completed here" is what the
 * person pressing it needs to be told.
 */
export function renderActionSheet(p: PanelHost, host: HTMLElement): void {
  const task = p._actionSheet.task;
  if (!task) return;
  // Home Assistant's adaptive dialog is a dialog on a desktop and a bottom sheet on
  // a phone, so the actions sit in reach of the thumb. An older Home Assistant
  // does not have it, and gets the plain dialog.
  const tag = customElements.get('ha-adaptive-dialog') ? 'ha-adaptive-dialog' : 'ha-dialog';
  const { dialog, body, footer, mount } = makeDialog(
    task.name,
    () => {
      if (p._isOpen('actionSheet')) closeActionSheet(p);
    },
    tag,
  );
  body.classList.add('hk-sheet');

  // What the tile or the card had no room for: the status pill, the chips that
  // qualify the task (who manages it, whether its integration is offline, its
  // tag), and the meta line. The actions below act on these facts, so the sheet
  // shows them first. The device chip stays on the task page, one row below.
  const counted = countedProgress(task, p._assets, p._tasks);
  const chips = [
    statusChipHtml(task, p._hass, { elapsed: true, counted }),
    stepsChip(p, task),
    managedChip(p, task),
    tagChip(p, task),
    ...taskChipsList(task),
  ].filter(Boolean);
  const summary = document.createElement('div');
  summary.className = 'hk-sheet-summary';
  summary.innerHTML = `<div class="hk-chips">${chips.join('')}</div><div class="hk-meta">${taskMetaHtml(p, task)}</div>`;
  body.appendChild(summary);

  const run = (action: SheetAction): void => {
    if (action.id === 'done') {
      if (action.blocked) p._notifyBlocked(task);
      else void p._complete(task);
      return;
    }
    if (action.id === 'details') return openCompletionDialog(p, task);
    if (action.id === 'snooze') return openSnooze(p, task);
    if (action.id === 'skip') return openSkip(p, task);
    if (action.id === 'dueToday') return void setDueToday(p, task);
    p._openDetail('task', task.id);
  };

  for (const action of sheetActions(verbsFor(p, task), sheetFlags(task))) {
    const { icon, key } = SHEET_ROWS[action.id];
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = `hk-sheet-row${action.blocked ? ' hk-sheet-blocked' : ''}`;
    btn.dataset.action = action.id;
    // Blocked, not disabled: a disabled button is skipped by a screen reader and
    // says nothing on a tap, and the explanation is the whole point of the row.
    if (action.blocked) btn.setAttribute('aria-disabled', 'true');
    btn.innerHTML = `<ha-icon icon="${escapeHTML(icon)}"></ha-icon><span>${escapeHTML(t(key))}</span>`;
    btn.addEventListener('click', () => {
      closeActionSheet(p);
      run(action);
    });
    body.appendChild(btn);
  }

  const cancel = document.createElement('ha-button');
  cancel.setAttribute('slot', 'secondaryAction');
  setBtnWeight(cancel, 'tertiary');
  cancel.textContent = t('btn.cancel');
  cancel.addEventListener('click', () => closeActionSheet(p));
  footer.appendChild(cancel);

  mount();
  host.appendChild(dialog);
}

/** The last press in each panel, and the function that sends it an event. It outlives the
 *  card that it started on. `press-machine.ts` holds the rules. */
interface Press {
  state: PressState | null;
  send: (e: PressEvent) => void;
}
const PRESSES = new WeakMap<PanelHost, Press>();

/** The card that the list shows for task *id* now. A card in a closed group is not shown. */
function pressCard(p: PanelHost, id: string): HTMLElement | undefined {
  if (!p.isConnected) return undefined;
  const cards = p.shadowRoot?.querySelectorAll<HTMLElement>('.hk-press') ?? [];
  return [...cards].find((c) => c.dataset.id === id && !c.closest('details:not([open])'));
}

/** Start the hold timer for task *id*. *onHeld* runs when the hold opens the page. */
function startPress(p: PanelHost, id: string, down: PointerEvent, onHeld: () => void): void {
  // 1 press at a time: a new one ends the press before it.
  PRESSES.get(p)?.send({ type: 'held' });
  const touch = down.pointerType === 'touch';
  const topAtStart = topOverlay(p._overlay);
  const press: Press = {
    state: pressStep(null, { type: 'down', id, pointer: down.pointerId, touch }),
    send: (e) => {
      press.state = pressStep(press.state, e);
      if (isPressed(press.state, id)) return;
      window.clearTimeout(timer);
      // On the window, because the release can land on a card that a refresh drew, or
      // beside the list.
      window.removeEventListener('pointerup', release);
      window.removeEventListener('pointercancel', release);
      window.removeEventListener('pointermove', move);
      pressCard(p, id)?.classList.remove('hk-pressing');
    },
  };
  const release = (e: PointerEvent): void => press.send({ type: 'up', pointer: e.pointerId });
  // A refresh can move the card away from the mouse, and then no `pointerleave` comes. A
  // touch sends each move to the element it started on, so its moves say nothing.
  const move = (e: PointerEvent): void => {
    const card = pressCard(p, id);
    if (touch || (card && e.composedPath().includes(card))) return;
    press.send({ type: 'leave', id, pointer: e.pointerId });
  };
  const timer = window.setTimeout(() => {
    const shown = p._tasks.some((x) => x.id === id) && pressCard(p, id) !== undefined;
    const top = topOverlay(p._overlay);
    const opens = opensPage(press.state, shown, top !== null && top !== topAtStart);
    press.send({ type: 'held' });
    if (!opens) return;
    onHeld();
    p._openDetail('task', id);
  }, HOLD_MS);
  PRESSES.set(p, press);
  window.addEventListener('pointerup', release);
  window.addEventListener('pointercancel', release);
  window.addEventListener('pointermove', move);
  pressCard(p, id)?.classList.add('hk-pressing');
}

/**
 * Wire the tiles and the board cards: a press opens the action sheet, a press
 * held past `HOLD_MS` opens the task's page instead.
 *
 * Same timing and the same cancelling pointer events as the dashboard card's own
 * press and hold (`card.ts`). There is no `pointermove` cancel: a finger never
 * holds perfectly still, and a real scroll sends `pointercancel` anyway.
 *
 * A refresh can replace every card while the user holds one. The press belongs to
 * the task, so it continues on the card that takes the place of the pressed one. When
 * the hold ends, the page opens only if the list still shows a card for that task and no
 * dialog opened during the hold.
 */
export function wirePressCards(p: PanelHost, root: ParentNode): void {
  root.querySelectorAll<HTMLElement>('.hk-press').forEach((card) => {
    let held = false;
    const taskOf = (): Task | undefined => p._tasks.find((x) => x.id === card.dataset.id);
    const id = card.dataset.id ?? '';
    const pressed = (): PressState | null => PRESSES.get(p)?.state ?? null;
    if (isPressed(pressed(), id)) card.classList.add('hk-pressing');
    card.addEventListener('pointerdown', (e) => {
      // Only the primary button starts a hold. A right-click opens the browser's
      // menu, and the card does not always get the pointerup after it, so the
      // timer would open the task page behind the menu.
      if ((e as PointerEvent).button > 0) return;
      held = false;
      startPress(p, id, e as PointerEvent, () => {
        held = true;
      });
    });
    for (const evt of ['pointerup', 'pointerleave', 'pointercancel']) {
      card.addEventListener(evt, (e) => {
        // A card that a refresh took out says nothing about the pointer.
        if (!card.isConnected) return;
        PRESSES.get(p)?.send({ type: 'leave', id, pointer: (e as PointerEvent).pointerId });
      });
    }
    // A long touch on a phone fires `contextmenu` near the same 500 ms. Stop the
    // browser's menu there so the hold can finish. Any other context menu (a
    // right-click, the menu key) cancels the hold.
    card.addEventListener('contextmenu', (e) => {
      if (blocksMenu(pressed(), id)) e.preventDefault();
      else PRESSES.get(p)?.send({ type: 'menu', id });
    });
    const activate = (): void => {
      // The click that ends a hold must not also open the sheet on top of the
      // page the hold just opened.
      if (held) {
        held = false;
        return;
      }
      const task = taskOf();
      if (task) openActionSheet(p, task, card);
    };
    card.addEventListener('click', activate);
    card.addEventListener('keydown', (e) => {
      const key = (e as KeyboardEvent).key;
      if (key === 'Enter' || key === ' ') {
        e.preventDefault();
        activate();
      }
    });
  });
}

/**
 * Fade the right edge of a board that has more columns to the right.
 *
 * A column cut at the edge of the screen looks like the last one, so the fade
 * says that the board scrolls. It goes away at the end of the scroll, and a board
 * that fits has none.
 */
export function wireBoardEdges(root: ParentNode): void {
  root.querySelectorAll<HTMLElement>('.hk-board').forEach((board) => {
    const update = (): void => {
      const more = board.scrollLeft + board.clientWidth < board.scrollWidth - 1;
      board.classList.toggle('hk-more-end', more);
    };
    board.addEventListener('scroll', update, { passive: true });
    // After layout, because a board that was just added has no width yet.
    requestAnimationFrame(update);
  });
}

function assetCard(p: PanelHost, x: Asset, depth = 0, isLast = false, toggleId = ''): string {
  const kindChip =
    x.kind === 'virtual'
      ? virtualDeviceChip(p, x)
      // The no-device branch reached `deviceName(devices, undefined)`, which is
      // always '' — so an appliance with no device carried a nameless empty chip.
      // Matches the detail page, which has always rendered nothing here.
      : x.device_id
        ? deviceChip(p, x.device_id)
        : '';
  const title = assetTitle(x, p._hass?.devices);
  // Split the way a task row splits. What the appliance *is* — its device, where it
  // hangs, whether it is retired — reads beside the name; what it *holds* reads in the
  // status rail, the same column a task's due pill lands in. One grammar for both
  // lists, so a chip sits at the same x whichever tab you are on.
  const qualifiers = [
    kindChip,
    x.parent_asset_id
      ? `<ha-assist-chip label="${escapeHTML(
          '↳ ' + assetAncestry(p, x.parent_asset_id),
        )}"></ha-assist-chip>`
      : '',
    x.archived_at
      ? `<ha-assist-chip class="hk-archived" label="${escapeHTML(t('chip.archived'))}"></ha-assist-chip>`
      : '',
  ].join('');
  const subCount = p._assets.filter((a) => a.parent_asset_id === x.id).length;
  const relCount = x.related_device_ids?.length ?? 0;
  const counts = [
    subCount
      ? `<ha-assist-chip label="${escapeHTML(tn('asset.subdevices', subCount))}"></ha-assist-chip>`
      : '',
    relCount
      ? `<ha-assist-chip label="${escapeHTML(tn('asset.related', relCount))}"></ha-assist-chip>`
      : '',
  ].join('');
  const depthClass = depth > 0 ? ' hk-tree-child' : '';
  const depthStyle = depth > 0 ? ` style="--hk-tree-depth: ${depth}"` : '';
  // A real button, so a keyboard and a screen reader can reach it and read its state
  // (X11-4). Its open state is the group's, which `renderEntries` sets above.
  const treeOpen = !!p._query || !p._treeCollapsed.has(x.id);
  const chevron = toggleId
    ? `<button type="button" class="hk-chevron" data-tree-toggle="${escapeHTML(
        toggleId,
      )}" aria-expanded="${treeOpen}" aria-label="${escapeHTML(
        t(treeOpen ? 'tree.collapse' : 'tree.expand', { name: title }),
      )}"></button>`
    : '';
  // In the master pane the list doubles as a picker, so the appliance on screen
  // beside it is marked.
  const selected =
    p._detail?.kind === 'asset' && p._detail.id === x.id ? ' hk-selected' : '';
  return `
      <ha-card class="hk-card${depthClass}${selected}" data-id="${escapeHTML(x.id)}"${depthStyle}>
        ${chevron}
        <div class="hk-card-row hk-row-asset">
          <div class="grow clickable detail-open" data-detail-kind="asset" data-detail-id="${escapeHTML(x.id)}" role="button" tabindex="0">
            <div class="hk-name">${escapeHTML(title)}</div>
            <div class="hk-meta">${escapeHTML(assetSummary(x, p._hass?.areas))}</div>
          </div>
          <div class="hk-chips">${qualifiers}</div>
          <div class="hk-status">${counts}</div>
        </div>
      </ha-card>`;
}

export function assetName(p: PanelHost, assetId: string): string {
  return p._assets.find((a) => a.id === assetId)?.name || assetId;
}

export function assetAncestry(p: PanelHost, assetId: string): string {
  const path: string[] = [];
  const seen = new Set<string>();
  let cur: string | null = assetId;
  while (cur && !seen.has(cur)) {
    seen.add(cur);
    const a = p._assets.find((x) => x.id === cur);
    if (!a) break;
    path.unshift(a.name || cur);
    cur = a.parent_asset_id ?? null;
  }
  return path.join(' › ');
}

/**
 * Wire the list surfaces: the orphan cleanup, the empty state's way back out, the
 * tree's expand/collapse, a row's quick Done (and the caption that stands in for one
 * a source owns), the intro banner's dismiss, and the "+n" chip unfold.
 */
export function wireLists(p: PanelHost, root: ParentNode): void {
  wirePartsView(p, root);
  root
    .querySelector<HTMLElement>('#cleanup-orphans-btn')
    ?.addEventListener('click', () => cleanupOrphans(p));

  // The way out of a filter that matches nothing: clears the text, the scope *and*
  // any active Profile, since any of the three can be what emptied the list.
  root.querySelector<HTMLElement>('#hk-show-all')?.addEventListener('click', () => {
    // Text first. On its own that is a patch, so the common case renders once; a
    // scope or Profile change after it then renders with the text already gone,
    // rather than painting the old query's list on the way through.
    p._setQuery('');
    // The scope pills and the Profile picker belong to the task list. The appliance
    // list reaches this button too, and its own scope is a deliberate choice.
    if (p._view !== 'tasks') return;
    if (activeProfile(p)) p._setProfile('');
    p._setFilter('all');
  });

  // Remember which group sections the user collapsed (no re-render needed). These
  // `<details>` come from `renderGroups`, which only ever runs inside the list — so
  // they are rebuilt whenever the list is, and belong to this pass rather than to
  // `wireControls` beside it.
  root.querySelectorAll<HTMLDetailsElement>('details.hk-group').forEach((d) =>
    d.addEventListener('toggle', () => {
      // A search forces every section open (see `renderGroups`), so while one is
      // running the open state is not a choice anybody made and must not overwrite
      // the choice they made before it.
      if (p._query) return;
      const key = d.dataset.groupKey || '';
      if (d.open) p._collapsed.delete(key);
      else p._collapsed.add(key);
    }),
  );

  // Tree view: expand/collapse parent groups.
  root.querySelectorAll<HTMLElement>('.hk-chevron[data-tree-toggle]').forEach((ch) =>
    ch.addEventListener('click', (e) => {
      e.stopPropagation();
      const group = ch.closest('.hk-tree-group');
      if (group) {
        const open = group.classList.toggle('hk-tree-open');
        ch.setAttribute('aria-expanded', String(open));
        const name = ch.closest('.hk-card')?.querySelector('.hk-name')?.textContent ?? '';
        ch.setAttribute('aria-label', t(open ? 'tree.collapse' : 'tree.expand', { name }));
      }
      const id = ch.dataset.treeToggle;
      if (id) {
        if (p._treeCollapsed.has(id)) p._treeCollapsed.delete(id);
        else p._treeCollapsed.add(id);
        try { localStorage.setItem(LS_TREE_COLLAPSED, JSON.stringify([...p._treeCollapsed])); } catch { /* quota */ }
      }
    }),
  );

  if (p._view === 'tasks') {
    root.querySelectorAll<HTMLElement>('.done-btn').forEach((b) =>
      b.addEventListener('click', () => {
        const task = p._tasks.find((x) => x.id === b.dataset.id);
        if (task) void p._complete(task, b);
      }),
    );
    // One caret per row, each resolving its own task.
    p._wireDeferMenus(root);
    // Tiles and board cards carry their actions in a sheet instead of on the card.
    if (p._taskLayout !== 'rows') wirePressCards(p, root);
    if (p._taskLayout === 'board') wireBoardEdges(root);
    wirePresetNudge(p, root);
    wireSpend(p, root);
    root.querySelectorAll<HTMLElement>('.hk-intro-dismiss').forEach((b) =>
      b.addEventListener('click', () => {
        p._introDismissed = true;
        p._render();
        if (p._hass) {
          void api.setIntroDismissed(p._hass).catch(() => {
            // best-effort — if this fails the banner simply reappears next load.
          });
        }
      }),
    );
  }
  // A completion-blocked Done (card row or detail) explains why on click rather
  // than completing — its source clears it.
  root.querySelectorAll<HTMLElement>('.done-blocked-wrap').forEach((b) =>
    onActivate(b, () => {
      const task = p._tasks.find((x) => x.id === b.dataset.id);
      if (task) p._notifyBlocked(task);
    }),
  );
  // "+n" unfolds a row's hidden chips in place. Toggling a class on the row rather
  // than re-rendering keeps the list's scroll position and every other row's state.
  root.querySelectorAll<HTMLElement>('.hk-chip-more').forEach((btn) =>
    btn.addEventListener('click', (e) => {
      e.stopPropagation();
      const id = btn.dataset.chipsMore;
      if (!id) return;
      const chips = btn.closest('.hk-chips-inline');
      const open = !p._chipsExpanded.has(id);
      if (open) p._chipsExpanded.add(id);
      else p._chipsExpanded.delete(id);
      chips?.classList.toggle('hk-chips-open', open);
      btn.setAttribute('aria-expanded', String(open));
      btn.textContent = open
        ? '−'
        : `+${Math.max(0, (chips?.children.length ?? 1) - 1 - inlineChipCount(chips))}`;
    }),
  );
}

/**
 * Put the appliance pane back where the reader left it, after a render built it new. If
 * the open appliance is then outside the visible part of the pane, scroll it in by the
 * least distance. Only the pane moves, never the page.
 *
 * This waits for the next frame. A read of the pane at the end of the render forces a
 * layout while the rows have no height, and the browser then clamps the scroll position
 * of the page. The position is set again on the frames after that, until the height of
 * the content stops changing. It stops at once if anything else moves the pane, so the
 * reader's own scroll is never undone.
 */
export function restoreMasterScroll(root: ShadowRoot, top: number): void {
  const pane = root.querySelector<HTMLElement>('.hk-master');
  if (!pane) return;
  let height = -1;
  let still = 0;
  let frames = 0;
  let lastTop: number | null = null;
  const place = (): void => {
    if (!pane.isConnected || (lastTop !== null && pane.scrollTop !== lastTop)) return;
    if (top) pane.scrollTop = top;
    const open = pane.querySelector<HTMLElement>('.hk-selected');
    if (open) {
      const view = pane.getBoundingClientRect();
      const row = open.getBoundingClientRect();
      if (row.top < view.top) pane.scrollTop += row.top - view.top;
      else if (row.bottom > view.bottom) pane.scrollTop += row.bottom - view.bottom;
    }
    lastTop = pane.scrollTop;
    still = pane.scrollHeight === height ? still + 1 : 0;
    height = pane.scrollHeight;
    if (still < 2 && ++frames < 30) requestAnimationFrame(place);
  };
  requestAnimationFrame(place);
}
