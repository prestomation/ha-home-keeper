import type { ConfirmHandle } from './confirm-dialog';
import {
  emptyLabelDialog,
  renderLabelDialog,
  wireLabelButton,
  type LabelDialogState,
} from './panel-labels';
import { PANEL_VERSION } from 'panel-version';
import * as api from './api';
import { SIGNED_URL_REFRESH_MS, SignedUrlCache, assetFileRefs } from './documents';
import { TaskPhotoUrlCache, coverOriginalRefs, coverRefs, detailRefs } from './task-photos';
import {
  buildTaskPayload,
  consumableFormSeed,
  consumableLinksFromForm,
  partLinksKey,
  duplicateTaskSeed,
  seasonFieldLabelKey,
  type FormField,
  type HaFormElement,
} from './forms';
import { setLanguage, t, tn } from './i18n';
import { CONTROLS_FOLDED, CONTROLS_OPEN, parseControlsOpen } from './list-bar';
import { MAX_IMPORT_BYTES, MAX_IMPORT_WS_BYTES, importFitsWebsocket } from './limits';
import {
  exportInclude,
  exportSources,
  exportedSources,
  isBundleFile,
  missingCompanions,
  reportHasSettings,
} from './transfer-view';
import {
  createPreview,
  ensureMarkdown,
  markdownBlock,
  markdownReady,
  upgradeMarkdown,
  wireMarkdown,
  type MarkdownPreview,
} from './markdown';
import { renderAssetForm } from './panel-asset-form';
import { sourceOwnedTask, wireDeviceChips, wirePartChips } from './panel-chips';
import { emptySkipState, emptySnoozeState, type SkipState, type SnoozeState } from './defer';
import { DeferMenus } from './defer-dialogs';
import {
  controls,
  patchFilterCounts,
  patchListBar,
  shellMarkup,
  wireControls,
} from './panel-controls';
import { renderDeclarativeDialog } from './panel-declarative';
import { openSkip, openSnooze, setDueToday, renderSkip, renderSnooze } from './panel-defer';
import { detailView, wireDetail, wireDetailOpeners } from './panel-detail';
import {
  confirmOpenSteps,
  openCompletionDialog,
  renderCompletionDialog,
  renderMoveCompletionDialog,
  teardownOverlay,
} from './panel-dialogs';
import type { PanelHost } from './panel-host';
import { createHaForm } from './dialogs';
import { ensureHaComponents } from './ha-components';
import { REQUIRED_COMPONENTS } from './panel-icons';
import {
  adoptPatchedList,
  isPatchedList,
  patchTasksList,
  suspendPatchedList,
} from './panel-list-patch';
import {
  parsePartsFilter,
  parsePartsGroup,
  parsePartsMode,
  parsePartsSort,
  type AssetMode,
  type PartsFilter,
  type PartsGroup,
  type PartsSort,
} from './parts-overview';
import {
  assetsList,
  renderActionSheet,
  restoreMasterScroll,
  taskListModel,
  tasksList,
  wireLists,
} from './panel-lists';
import {
  exportedLine,
  settingsBackbar,
  settingsIndex,
  settingsRail,
  settingsSectionList,
  switchView,
  wireSettings,
} from './panel-settings';
import { spendSheet } from './panel-spend';
import { STYLES } from './panel-styles';
import { renderTaskForm } from './panel-task-form';
import {
  bottomTabs as companionBottomTabs,
  currentTab,
  feedTabsHass,
  feedTabsNarrow,
  mountTab,
  newTabRuntime,
  routeOpenTab,
  tabArea,
  topTabs as companionTopTabs,
  wireTabBars,
  type PanelTabRuntime,
} from './panel-tabs';
import { releaseStaged, uploadStaged } from './photo-staging';
import { INITIAL_DRAFT, draftStep, type DraftState } from './draft-step';
import { DataSubscription, PUSH_WAIT_MS } from './data-subscription';
import {
  changeWaits,
  INITIAL_REFRESH,
  keepsPage,
  refreshStep,
  shouldLoad,
  type RefreshState,
} from './refresh-machine';
import { checklistPage, patchChecklist } from './panel-steps';
import { checksStep, type OpenCheck } from './steps';
import {
  NO_OVERLAY,
  isBusy,
  isOpen,
  overlayStep,
  topOverlay,
  type OverlayKind,
  type OverlayState,
} from './overlay-state';
import {
  LS_ASSET_FILTER,
  LS_ASSET_MODE,
  LS_ASSET_VIEW,
  LS_CONTROLS,
  LS_FILTER,
  LS_GROUP,
  LS_PARTS_FILTER,
  LS_PARTS_GROUP,
  LS_PARTS_SORT,
  LS_PROFILE,
  LS_TREE_COLLAPSED,
  TASK_FILTERS,
  type AssetEditState,
  type AssetFilter,
  type AssetView,
  type CompletionDialogState,
  type DeclarativeDialogState,
  type EditState,
  type GroupBy,
  type ActionSheetState,
  type MoveCompletionDialogState,
  type NoteTarget,
  type PresetDialogState,
  type StepEditState,
  type TaskFilter,
  type TransferState,
} from './panel-types';
import { maybeOpenPresetDialog, renderPresetDialog } from './panel-preset-nudge';
import { mergeNudgeState, type PresetNudgeState } from './preset-nudge';
import { setAssetError } from './panel-upload';
import type { TaskLayout } from './task-layout';
import type {
  Asset,
  AssetKind,
  Companion,
  DeclarativeCompanion,
  DeclarativeCompanionPreset,
  Hass,
  HomeKeeperOptions,
  ManagedBy,
  PanelInfo,
  PanelTabInfo,
  PortableDocument,
  Profile,
  SpendSummary,
  Task,
} from './types';
import {
  toast,
  addedCompletion,
  guardWrite,
  type WriteGuard,
  btnAttrs,
  type BtnWeight,
  buildPath,
  consumableLinks,
  escapeHTML,
  isBuyTask,
  parseRoute,
  scanRequired,
  type PanelLocation,
  type PanelView,
  ASSET_TABS,
  type AssetTab,
  DEFAULT_ASSET_TAB,
  DEFAULT_TASK_TAB,
  TASK_TABS,
  type TaskTab,
  type SettingsSection,
  RELOAD_RETRIES,
  RELOAD_RETRY_MS,
  setTimeZone,
  hkStateSignal,
  caretOf,
  restoreCaret,
  visiblePanelTabs,
} from './utils';


/**
 * How long after the panel's own load a change of the entity fingerprint counts as
 * the echo of that load's action, not as a change on another surface (X12-7). The
 * coordinator refresh that bumps the entities follows the backend write by well
 * under a second.
 */
const LIVE_REFRESH_QUIET_MS = 2000;
/** How long a waiting render gives the click that took the keyboard out of a box. */
const TYPING_WAIT_MS = 300;

/** The controls at the start of a page, in the order they take the keyboard after a
 *  route change closed an overlay: the Back button of a detail or a settings section,
 *  then the tab of the view at phone width, then at a wider width. */
const PAGE_START = [
  '#back-btn',
  '#settings-back',
  '.hk-bottomtab.active',
  'ha-tab-group-tab[active]',
];

/**
 * The URL that each history entry of this page load shows now, by the entry's
 * `hkKey`. A replace changes the URL of an entry, and an entry above it keeps the
 * old URL in `hkBelow`. This map has the URL after the replace. It is empty after a
 * page load, and then `hkBelow` is the only record.
 */
const ENTRY_URLS = new Map<string, string>();
let entrySeq = 0;
const ENTRY_PAGE = Math.random().toString(36).slice(2, 8);

/**
 * The Home Keeper panel is built entirely from Home Assistant's own web
 * components (the HA design language): `ha-form` for every form (which also
 * lazy-loads its selector widgets — text, number, select, date/time, and the
 * searchable device/area/icon pickers), `ha-card` for list rows, `ha-tab-group`
 * for navigation, `ha-button`/`ha-icon-button` for actions, `ha-assist-chip`
 * for status, and `ha-alert` for empty/error states. The header reuses
 * `ha-menu-button` so the sidebar toggle works on mobile.
 *
 * Because HA components take object/array properties (`.hass`, `.schema`,
 * `.data`) that can't be expressed as HTML attributes, we render the static
 * chrome with innerHTML and then "hydrate" the live components in a follow-up
 * pass (`_hydrate`), wiring `value-changed`/`click` there.
 */
export class HomeKeeperPanel extends HTMLElement implements PanelHost {
  _hass?: Hass;
  public panel?: PanelInfo;
  private _narrow = false;
  /**
   * Home Assistant sets `narrow` when the window crosses its sidebar threshold. The
   * menu button shows only when it is narrow, so pass a change to the mounted button
   * at once: a rotate into portrait must show it without a full render (F01-7).
   */
  set narrow(value: boolean) {
    this._narrow = value;
    const mb = this.shadowRoot?.querySelector('ha-menu-button') as
      | (HTMLElement & { narrow?: boolean })
      | null
      | undefined;
    if (mb) mb.narrow = value;
    feedTabsNarrow(this, value);
  }
  get narrow(): boolean {
    return this._narrow;
  }
  _tasks: Task[] = [];
  _assets: Asset[] = [];
  _completion: CompletionDialogState = {
    task: null,
    data: {},
    required: [],
  };
  _moveCompletion: MoveCompletionDialogState = {
    task: null,
    ts: '',
  };
  _snooze: SnoozeState = emptySnoozeState();
  _skip: SkipState = emptySkipState();
  _actionSheet: ActionSheetState = { task: null };
  // The open deferral menu and the document handlers dismissing it. One at a time:
  // opening a second closes the first, so this never holds a stale pair.
  private readonly _deferMenus = new DeferMenus({
    taskById: (id) => this._tasks.find((x) => x.id === id),
    onSnooze: (task) => openSnooze(this, task),
    onSkip: (task) => openSkip(this, task),
    onDueToday: (task) => void setDueToday(this, task),
    onDetails: (task) => openCompletionDialog(this, task),
    onOpen: (caret) => this._openOverlay('deferMenu', caret),
    onClose: (keyboard) => this._closeOverlay('deferMenu', keyboard),
  });
  // The open delete confirmation (body-level scrim and keydown listener).
  _confirmHandle: ConfirmHandle | null = null;
  // config entry id -> integration domain, for resolving device brand logos.
  _entryDomains: Record<string, string> = {};
  // config entry ids that are currently loaded, for managed-task orphan detection.
  // Null until known, or when the lookup failed: then no task reads as orphaned.
  _loadedEntryIds: Set<string> | null = null;
  _edit: EditState = { task: null };
  // One in-flight guard per task id for the quick Done button (X12-3).
  _completing: Record<string, WriteGuard> = {};
  // On `PanelHost`, so `panel-history.collapsibleSection` can remember which advanced
  // sections the user left open. Hazard for anything else that reaches it: `.asset` is
  // mutated **in place** by the appliance editors (each field handler merges into the
  // same object) and read back by `_submitAssetForm` — so a region must not replace the
  // object or hold a copy of it, or the save writes stale values.
  _assetEdit: AssetEditState = { asset: null };
  // Which draft a save answer belongs to (see `draft-step.ts`). One per form.
  private _taskDraft: DraftState = INITIAL_DRAFT;
  private _assetDraft: DraftState = INITIAL_DRAFT;
  // Cancels the in-flight upload (see `_runUpload`); undefined when none is running.
  _uploadAbort?: AbortController;
  _uploadShowTimer?: ReturnType<typeof setTimeout>;
  // One-shot: the upload-error key to scroll to on the next render.
  _scrollToError?: string;
  _view: PanelView = 'tasks';
  // Every companion tab that a companion registered (loaded with the rest), the tab
  // that the URL names with the path inside it (null on the panel's own views), and
  // the elements and load states of the tabs, kept while the panel lives.
  _panelTabs: PanelTabInfo[] = [];
  _panelTab: { id: string; path: string } | null = null;
  _tabRuntime: PanelTabRuntime = newTabRuntime();
  // Integration options for the Settings tab (loaded lazily with the rest).
  _options: HomeKeeperOptions | null = null;
  // Available notify services (for the Notifications profile editor).
  _notifyTargets: string[] = [];
  // Home Keeper's own todo entities, kept out of the shopping-list picker.
  _ownTodoEntities: string[] = [];
  // Companion integrations shown on the Settings tab (loaded with the rest).
  _companions: Companion[] = [];
  // Declarative companions and the bundled presets with their match counts (both
  // loaded with the rest), the installed-integration list the dialogs need (fetched
  // on first open), and the dialogs' own state.
  _declarativeCompanions: DeclarativeCompanion[] = [];
  _declarativePresets: DeclarativeCompanionPreset[] | null = null;
  // Which preset suggestions this user has seen and hidden (per-user data; null until
  // it loads, and then nothing is suggested), the one-time dialog, and the queue that
  // keeps the writes in order.
  _presetNudge: PresetNudgeState | null = null;
  _presetDialog: PresetDialogState = { ids: [], selected: [], busy: false };
  _labelDialog: LabelDialogState = emptyLabelDialog();
  _presetNudgeSaving: Promise<void> = Promise.resolve();
  _installedIntegrations: string[] | null = null;
  _declDialog: DeclarativeDialogState = { kind: 'picker', draft: null };
  _transfer: TransferState = {
    text: '',
    report: null,
    busy: false,
    error: '',
    filename: '',
    file: null,
    hasSettings: false,
    includeSettings: false,
    picked: {},
    exporting: false,
    exported: '',
  };
  // HA tag-registry entries as picker options, for the task form's tag field and
  // the tag chip. Best-effort: an empty list still leaves a typable combo box.
  _tags: { value: string; label: string }[] = [];
  // List controls (persisted in localStorage).
  _groupBy: GroupBy = 'status';
  _filter: TaskFilter = 'all';
  _assetFilter: AssetFilter = 'active';
  _assetView: AssetView = 'flat';
  // The Appliances tab's Parts mode. `_partsView` follows the URL (`/appliances/parts`);
  // `_assetMode` is the last mode the user was in, kept in this browser, so the tab
  // opens where they left it. The 3 choices below are per browser as well.
  _partsView = false;
  _assetMode: AssetMode = 'appliances';
  _partsFilter: PartsFilter = 'all';
  _partsGroup: PartsGroup = 'appliance';
  _partsSort: PartsSort = 'name';
  _treeCollapsed = new Set<string>();
  // Selected saved Profile id to filter the task list by ('' = no profile).
  _profile = '';
  // Free text both lists filter on ('' = no text filter). The one list control that
  // is *not* persisted: a scope pill states its own name and count, so a remembered
  // one explains itself, while a remembered substring is a short list with no visible
  // reason for being short.
  _query = '';
  // Group sections collapsed by the user, keyed by "<group>:<bucket>".
  // Group sections the user collapsed this session (open is the default). The
  // "monitored" status bucket — dormant condition-driven tasks like healthy
  // batteries — starts collapsed so it stays out of the way but one click to browse.
  _collapsed = new Set<string>(['status:monitored', 'status:completed']);
  // Settings sections (profiles, notifications) the user has collapsed this session.
  _settingsSectionCollapsed = new Set<string>();
  // Individual profile/notification items the user has expanded (default: collapsed).
  _itemExpanded = new Set<string>();
  // Task rows whose chip overflow the user unfolded, so the chips past the second are
  // reachable in the list rather than only on the detail page.
  _chipsExpanded = new Set<string>();
  // The object whose full detail page is open, or null for the list view.
  _detail: PanelLocation['detail'] = null;
  // Which Settings section the URL names, or null for the section index. Both are
  // rendered at every width and CSS decides which one shows: a desktop has room for
  // all six sections beside the rail, a phone shows the index or one section.
  _settingsSection: SettingsSection | null = null;
  // Short-lived signed URLs for the uploaded files on screen, minted ahead of the click
  // so every file is opened by a native anchor tap rather than a JS `window.open` the
  // iOS app's WKWebView would swallow (issue #164). Filled by `_signFiles`.
  _signedFiles = new SignedUrlCache();
  _signedPhotos = new TaskPhotoUrlCache();
  // Pending re-sign of the on-screen files' URLs before they expire; see `_armResign`.
  private _resignTimer: ReturnType<typeof setTimeout> | null = null;
  // The panel's URL prefix (e.g. `/home-keeper`), supplied by HA via `route`.
  // Navigation builds absolute paths from it; falls back until the first route.
  private _routePrefix = '/home-keeper';
  private _loaded = false;
  private _loadError = false;
  // Whether the current user has dismissed the first-run intro banner — loaded from
  // HA's per-user frontend data store in `_reload` (see `_introCard`).
  _introDismissed = false;
  // The spend totals and the total whose records are open (see `panel-spend.ts`).
  _spend: SpendSummary | null = null;
  _spendOpen = '';
  // The document-level Escape handler of the spend sheet (#488) while it is open
  // (see `_syncSpendSheet`). The `spendSheet` overlay says if it is open.
  private _spendOnKey: ((e: KeyboardEvent) => void) | null = null;
  // The task list bar (#488). The fold of the filter controls is per browser
  // (`LS_CONTROLS`). Whether the bar is pinned comes from an observer on the sentinel
  // above it, and the stylesheet reads it as `data-stuck`.
  _controlsOpen = false;
  _barStuck = false;
  private _barObserver: IntersectionObserver | null = null;
  // Which layout this user reads the task list in — same per-user store as
  // `_introDismissed`, but read and written rather than write-once (see
  // `_setTaskLayout`).
  _taskLayout: TaskLayout = 'rows';
  /** Set when this user picks a layout here. After that, a reload keeps the local
   *  value. A reload that started before the pick reads the old value, and a failed
   *  save leaves the old value on the server, so either would put the old layout
   *  back under the user. */
  _taskLayoutPicked = false;
  // In-flight refresh, shared by overlapping callers. Both `set hass` (first update)
  // and `_init` gate on `!this._loaded`, and `_loaded` only flips true after the awaited
  // reload — so without coalescing they can pass the check and run two concurrent full
  // loads. Callers await the same promise, so none no-ops and all see a completed render.
  private _refreshing: Promise<void> | null = null;
  // The next load for the callers that came while `_refreshing` ran. See `_refresh`.
  private _refreshAfter: Promise<void> | null = null;
  _detailLookup: string | null = null;
  // Debounce timers for per-keystroke option saves (profiles / notifications), so a
  // text edit doesn't fire a config-entry reload on every character (and a slow
  // earlier response can't clobber a later one — only the trailing save runs).
  // Each pending save keeps its function, so `_flushDebounced` can run it at once when
  // the user leaves the page (see `_onPageHide`).
  private _persistTimers: Record<string, { timer: ReturnType<typeof setTimeout>; run: () => void }> =
    {};
  // Runs the pending saves when the browser hides or unloads the page.
  private readonly _onPageHide = (e: Event): void => {
    if (e.type === 'visibilitychange' && document.visibilityState !== 'hidden') return;
    this._flushDebounced();
  };
  // A form to open once the pending navigation settles in `_applyLocation` (opening
  // an edit form from a detail page changes the URL, which would otherwise clear it).
  private _pendingEdit: Partial<Task> | null = null;
  /** A route change closed an overlay: the next render gives the keyboard to the
   *  start of the new page. */
  private _focusStartNext = false;
  private _pendingAssetEdit: AssetEditState | null = null;
  // What is being note-edited inline on a detail page, or null. Notes are long-form
  // prose that renders as Markdown, so both tasks and appliances get a dedicated
  // full-width editor on their detail page rather than a cramped row in the edit form
  // (parts keep theirs in the appliance's parts editor, alongside their other fields).
  // The textarea is uncontrolled: its value is read on Save, so typing doesn't trigger
  // a re-render (which would drop focus) — only the live preview updates, in place.
  private _noteEdit: NoteTarget | null = null;
  _stepEdit: StepEditState | null = null;
  _openChecks: readonly OpenCheck[] = [];
  // Every live Markdown preview on screen — the inline note editors and the notes
  // fields in the edit forms/dialogs. All are built by `_attachNotePreview` (the only
  // constructor) and torn down together: they're rebuilt each render pass, and each
  // holds a debounce timer that must not outlive its DOM. `_attachNotePreview` stays in
  // this file for that reason: a region module that built its own preview would create
  // one `_disposeAllPreviews` never sees, leaking a timer onto detached DOM.
  private _previews: MarkdownPreview[] = [];
  // The task form's notes preview, so that form's value-changed handler can feed it.
  // Owned by `_previews` for disposal — this is only a reference.
  _taskNotePreview: MarkdownPreview | null = null;
  // Live HA components that need `.hass` refreshed when hass updates. Push-only for
  // anything that registers one: the list is emptied in `_render`, at the point the
  // shadow tree those elements live in is replaced. A region module that reset it would
  // drop the elements an earlier pass registered and stop feeding them `hass`.
  _liveHassEls: Array<{ hass?: Hass }> = [];

  set hass(hass: Hass) {
    const first = !this._hass;
    // Keep the i18n module pointed at the user's HA language before any render.
    setLanguage(hass.language);
    setTimeZone(hass.config?.time_zone);
    this._hass = hass;
    // Keep selectors/pickers current without a disruptive full re-render.
    for (const el of this._liveHassEls) el.hass = hass;
    feedTabsHass(this, hass);
    if (this.isConnected) void this._push.update(hass);
    if (first && !this._loaded && !this._refreshing) void this._refresh();
    else this._liveRefresh(hass);
  }

  // What the data on screen covers, and whether a load must follow. See `_liveRefresh`.
  private _live: RefreshState = INITIAL_REFRESH;

  /**
   * Load the data again when a task changed on another surface (X12-7).
   *
   * Before this, the panel loaded only on open and after its own actions. A task
   * completed from the card, the to-do list or a tag scan stayed due here, and a
   * second Done recorded a second completion. The trigger is the fingerprint the card
   * uses (`hkStateSignal`), so it also covers a restart and a reconnect.
   *
   * `refresh-machine.ts` decides. It waits while the user is busy: a form, a dialog or
   * a deferral menu is open, or a box holds a half-typed number. The change stays
   * pending then, so a later `hass` push tries again. A change that arrives
   * while a load runs causes 1 more load after it.
   * A change within `LIVE_REFRESH_QUIET_MS` of the panel's own load is the echo of
   * that load's own action, so it does not cause a second load.
   */
  private _liveRefresh(hass: Hass): void {
    const busy = this._liveBusy();
    const now = Date.now();
    const sig = this._live.sig;
    this._live = refreshStep(this._live, {
      type: 'signal',
      sig: hkStateSignal(hass.states),
      busy,
      now,
    });
    // A new entity state can change a text that follows the clock, such as "Overdue" in the
    // header. So the page is drawn again, also when the stored data is the same. An echo
    // starts no load, so it asks for nothing.
    if (this._live.sig !== sig && changeWaits(this._live)) this._drawAfterLoad = true;
    if (shouldLoad(this._live, busy, now)) void this._refresh(true);
  }

  /** The push for a change that no entity state shows, such as the check of a step by
   *  another person (#658). The card uses the same one. */
  private _push = new DataSubscription(() => {
    this._live = refreshStep(this._live, { type: 'change' });
    window.setTimeout(() => this._loadIfDue(), PUSH_WAIT_MS);
  });

  /** True when a live refresh must wait: the panel is not up, or the user is busy. A tap
   *  on a step that waits for its answer loads the data itself. */
  private _liveBusy(): boolean {
    return (
      !this._loaded ||
      !this.isConnected ||
      this._busy() ||
      this._typing() ||
      this._openChecks.length > 0
    );
  }

  /**
   * True while the keyboard is in a box that saves when it loses the keyboard: the stock of a
   * part, or a form with `data-unsaved`. A render removes the box, and the browser then sends
   * `change` or `focusout`. So a render in this moment would save the half-typed number. A
   * stock box counts before the first key too: the text that the user selected must stay. It
   * does not count after its number is saved (`data-entered`), until the next key or click.
   */
  private _typing(): boolean {
    const el = this.shadowRoot?.activeElement;
    return Boolean(el?.closest('.hk-stock-input:not([data-entered]), [data-unsaved]'));
  }

  /** The keyboard left a box. Do what waited for it, after the click that took the keyboard
   *  away: a render between mouse down and mouse up would lose that click. */
  private _onFocusOut = (): void => {
    window.setTimeout(() => this._typingDone(), TYPING_WAIT_MS);
  };

  /** Do what waited for the end of the typing. A load that runs draws the page itself. A
   *  render before it ends would show the old data again. */
  private _typingDone(): void {
    this._loadIfDue();
    if (!this._refreshing) this._renderIfWaiting();
  }

  // ── overlays ────────────────────────────────────────────────────────────────
  /** The open dialogs, forms, sheets and menus, and where the keyboard goes when one
   *  closes. `overlay-state.ts` holds the rules. */
  _overlay: OverlayState = NO_OVERLAY;
  /** Counts the overlays that opened, so a load can see that 1 opened while it ran. */
  private _overlayOpens = 0;
  /** True when a caller of the next load needs a full render, for example to close a form.
   *  A live load needs none when it changes only the checks of the steps on screen. */
  private _drawAfterLoad = false;
  /** True when a render waits for the close of an overlay or for the end of the typing. */
  private _renderWaits = false;
  /** `_overlayOpens` when the render began to wait. Only an overlay that opened later holds
   *  it: one that was open then can show the result, such as the error of an upload. */
  private _waitOpens = 0;

  /** Whether the overlay *kind* is open. */
  _isOpen(kind: OverlayKind): boolean {
    return isOpen(this._overlay, kind);
  }

  /** Whether *kind* is the overlay on top, which takes Escape and the keyboard. */
  _onTop(kind: OverlayKind): boolean {
    return topOverlay(this._overlay) === kind;
  }

  /**
   * The 1 busy rule: an overlay is open. A render then would destroy what the user is
   * working on, so a live load, a late Markdown upgrade and the preset suggestion wait.
   */
  _busy(): boolean {
    return isBusy(this._overlay);
  }

  /** Mark *kind* open. *opener*, or else the control that has the keyboard now, is
   *  its opener. */
  _openOverlay(kind: OverlayKind, opener?: HTMLElement): void {
    this._overlayOpens++;
    const active = opener ?? (this.shadowRoot?.activeElement as HTMLElement | null) ?? null;
    this._overlay = overlayStep(this._overlay, {
      type: 'open',
      kind,
      opener: this._openerKeyFor(active),
    });
  }

  /**
   * Mark *kind* closed. The next render gives the keyboard back to its opener. A
   * close with no render calls `_flushOverlayFocus`. With *keyboard* false, the
   * keyboard stays where it is: the user moved it, for example with a click outside.
   * When the last overlay closes, a change that waited loads now, and a render that
   * waited runs. Most closes render at once, and then no render waits any more.
   */
  _closeOverlay(kind: OverlayKind, keyboard = true): void {
    if (!this._isOpen(kind)) return;
    this._overlay = overlayStep(this._overlay, { type: 'close', kind });
    if (!keyboard) this._overlay = overlayStep(this._overlay, { type: 'focused' });
    if (this._busy()) return;
    this._loadIfDue();
    if (this._renderWaits) queueMicrotask(() => this._renderIfWaiting());
  }

  /** Run the render that waited, if nothing is in the way now. It also waits while the user
   *  is in the next form or text area, which it would replace. */
  private _renderIfWaiting(): void {
    if (!this._renderWaits || this._typing() || this._coveredSince(this._waitOpens)) return;
    if (this.shadowRoot?.activeElement?.matches('.hk-wrap ha-form, textarea')) return;
    this._render();
  }

  /** True if an overlay is open that opened after *opens* of them. */
  private _coveredSince(opens: number): boolean {
    return this._busy() && this._overlayOpens !== opens;
  }

  private _waitToRender(opens: number): void {
    this._renderWaits = true;
    this._waitOpens = opens;
  }

  /**
   * Render after a load that started when `_overlayOpens` was *opens*. If the user opened
   * an overlay since then, the render waits until it closes: it would replace the form,
   * with the menu that is open in it and the choice that the user just made. An overlay
   * that was open at the start asked for the load, so it gets the render. The render also
   * waits while the user types a number that is not saved yet (`_typing`).
   */
  private _renderAfterLoad(opens: number): void {
    if (this._coveredSince(opens)) this._waitToRender(opens);
    else this._renderLate();
  }

  /** Render at the end of work that took time, such as an upload. The user can type in a
   *  box by then, so the render waits for that. */
  _renderLate(): void {
    if (this._typing()) this._waitToRender(this._overlayOpens);
    else this._render();
  }

  /** The selector that the last close asks the keyboard to go to, taken once. */
  private _takeOverlayFocus(): string | null {
    const key = this._overlay.focus;
    if (key !== null) this._overlay = overlayStep(this._overlay, { type: 'focused' });
    return key;
  }

  /** Give the keyboard to the opener of the overlay that closed, with no render. */
  _flushOverlayFocus(): void {
    this._restoreFocus(this._takeOverlayFocus());
  }

  /** Start a live load if a change waits and nothing is in the way. */
  private _loadIfDue(): void {
    if (shouldLoad(this._live, this._liveBusy(), Date.now())) void this._refresh(true);
  }
  get hass(): Hass | undefined {
    return this._hass;
  }

  /** True if the user is not an admin. The panel is then view only (#444). An
   *  unknown user counts as admin, so the admin view does not change. The backend
   *  stays the authority: every write is admin-only there. */
  _readOnly(): boolean {
    return this._hass?.user?.is_admin === false;
  }

  /**
   * HA sets `route = { prefix, path }` on the panel element for every in-panel
   * URL change, including browser Back/Forward. We treat it as the single source
   * of truth: derive the view/detail from the path and render. This is what makes
   * deep links resolve and Back move within the panel instead of ejecting from it.
   */
  set route(route: { prefix?: string; path?: string } | undefined) {
    if (route?.prefix) this._routePrefix = route.prefix;
    this._applyLocation(parseRoute(route?.path));
  }

  /** Adopt a parsed location into view/detail state, rendering only on change. */
  private _applyLocation(loc: PanelLocation): void {
    const section = loc.section ?? null;
    const tabLoc = loc.view === 'tab' && loc.tab ? { id: loc.tab, path: loc.path ?? '' } : null;
    // A move inside the open companion tab gives its element the new path. The panel
    // around it stays as it is, so the tab keeps its own state.
    if (tabLoc && this._view === 'tab' && this._panelTab?.id === tabLoc.id) {
      if (this._panelTab.path !== tabLoc.path) {
        this._panelTab = tabLoc;
        routeOpenTab(this);
      }
      return;
    }
    // After the load, a tab id that no shown tab has goes to the task list.
    if (tabLoc && this._loaded && !this._tabShown(tabLoc.id)) {
      this._navigate({ view: 'tasks', detail: null }, true);
      this._applyLocation({ view: 'tasks', detail: null });
      return;
    }
    const changed =
      tabLoc?.id !== this._panelTab?.id ||
      loc.view !== this._view ||
      Boolean(loc.parts) !== this._partsView ||
      loc.detail?.kind !== this._detail?.kind ||
      loc.detail?.id !== this._detail?.id ||
      loc.detail?.tab !== this._detail?.tab ||
      loc.detail?.part !== this._detail?.part ||
      section !== this._settingsSection;
    if (!changed) return;
    // A part in the URL asks the parts tab to bring that part on screen, once.
    this._focusPart = loc.detail?.part ?? null;
    // A move between Settings sections is a lateral step along one page: which section
    // is marked changes, what is on the page does not. Decided before the state below
    // is adopted, because it is a statement about the move, not about where it lands.
    const sectionOnly =
      loc.view === 'settings' &&
      this._view === 'settings' &&
      !loc.detail &&
      !this._detail &&
      !this._isOpen('taskForm') &&
      !this._isOpen('assetForm') &&
      !this._noteEdit &&
      !this._stepEdit &&
      !this._pendingEdit &&
      !this._pendingAssetEdit;
    this._view = loc.view;
    this._partsView = loc.view === 'appliances' && Boolean(loc.parts);
    // The tab reopens in the mode the user left it in.
    if (loc.view === 'appliances' && !loc.detail) {
      this._assetMode = this._partsView ? 'parts' : 'appliances';
      this._savePref(LS_ASSET_MODE, this._assetMode);
    }
    this._detail = loc.detail;
    this._settingsSection = section;
    this._panelTab = tabLoc;
    if (sectionOnly && this._patchSettingsSection()) return;
    // Leaving a list/detail closes any open form (forms are ephemeral overlays)...
    this._setEdit({ open: false, task: null });
    // An upload belongs to the draft it started in. Closing the draft cancels it, so
    // its result cannot land in a different draft (X12-8).
    this._abortUpload();
    this._setAssetEdit({ open: false, asset: null });
    this._setNoteEdit(null);
    this._setStepEdit(null);
    // The spend sheet belongs to the task list.
    this._closeOverlay('spendSheet', false);
    // A confirmation asks about the page that opened it. Its button would act on a
    // record of the page before, so it closes too. Its opener is not on the new page,
    // so the keyboard goes to the start of the new page, not to the body.
    if (this._isOpen('confirm')) {
      this._closeOverlay('confirm', false);
      teardownOverlay(this);
      this._focusStartNext = true;
    }
    // ...unless this navigation was initiated to open a form (edit from a detail
    // page): re-open it now that the location has settled.
    if (this._pendingEdit) {
      this._setEdit({ open: true, task: this._pendingEdit });
      this._pendingEdit = null;
    }
    if (this._pendingAssetEdit) {
      // A view-only user gets the page under the form, not the form.
      if (!this._readOnly()) this._setAssetEdit({ ...this._pendingAssetEdit, open: true });
      this._pendingAssetEdit = null;
    }
    // Arriving at the task list is the other moment the suggestion dialog may open.
    if (loc.view === 'tasks' && !loc.detail) this._offerPresets();
    this._lookUpDetail(loc.detail);
    this._render();
  }

  /**
   * Load once more when the URL names a task or an appliance that the loaded lists do
   * not have. Another surface can have added it after the last load, for example a
   * companion tab that opens the task it just made. The page shows a spinner during
   * the load, and the gone alert only if the item is still missing after it.
   */
  private _lookUpDetail(detail: PanelLocation['detail']): void {
    if (!detail || !this._loaded) return;
    const list: { id: string }[] = detail.kind === 'task' ? this._tasks : this._assets;
    if (list.some((x) => x.id === detail.id)) return;
    const key = `${detail.kind}:${detail.id}`;
    if (this._detailLookup === key) return;
    this._detailLookup = key;
    const opens = this._overlayOpens;
    void this._refresh().finally(() => {
      if (this._detailLookup !== key) return;
      this._detailLookup = null;
      this._renderAfterLoad(opens);
    });
  }

  /** Whether the tab bar shows the companion tab *id*. */
  private _tabShown(id: string): boolean {
    return visiblePanelTabs(this._panelTabs, this._options?.hidden_panel_tabs).some(
      (tab) => tab.id === id,
    );
  }

  /** Open the preset suggestion dialog when the page and the state allow it. */
  private _offerPresets(): void {
    // The preset add is admin-only, so a view-only user does not get the dialog.
    if (this._readOnly()) return;
    if (!this._loaded || this._loadError) return;
    if (this._busy()) return;
    maybeOpenPresetDialog(this);
  }

  /**
   * Move the open Settings page to another section without rebuilding it.
   *
   * A section change touches four things: the rail entry that is current, the card the
   * URL names (`.hk-sec-current`), the layout's `data-section` (all the narrow rules
   * key off it), and the narrow back bar. A full render for that is the difference
   * between a smooth scroll and a jump to the top of the page: `_render` replaces the
   * whole shadow tree — including the card the scroll was aimed at — and every
   * `ha-form` in the replacement renders after the swap, so the scroll runs against a
   * page whose height is still settling and can be clamped to the top on the way.
   * Patching leaves the page standing, so the card being scrolled to is the one that
   * was already there and the scroll starts from where the reader was.
   *
   * Returns false when there is no rendered Settings page to patch — first paint, or a
   * deep link straight into a section — leaving the caller to render normally.
   */
  private _patchSettingsSection(): boolean {
    const root = this.shadowRoot;
    const layout = root?.querySelector<HTMLElement>('.hk-settings-layout');
    const col = root?.querySelector<HTMLElement>('.hk-settings-col');
    if (!root || !layout || !col) return false;
    const section = this._settingsSection;
    if (section) layout.dataset.section = section;
    else delete layout.dataset.section;
    const current = settingsSectionList(this).find((s) => s.key === section);
    root.querySelectorAll<HTMLElement>('.hk-rail-link').forEach((link) => {
      if (section && link.dataset.section === section) link.setAttribute('aria-current', 'page');
      else link.removeAttribute('aria-current');
    });
    root.querySelectorAll('.hk-settings-col ha-card').forEach((card) => {
      card.classList.toggle('hk-sec-current', !!current && card.id === current.card);
    });
    // The index states what each section is set to, and a section just edited has
    // autosaved since the index was drawn, so its summary is read again here.
    const sections = settingsSectionList(this);
    root.querySelectorAll<HTMLElement>('.hk-index-row').forEach((row) => {
      const sum = row.querySelector('.hk-index-sum');
      const summary = sections.find((s) => s.key === row.dataset.section)?.summary;
      if (sum && summary) sum.textContent = summary;
    });
    // The back bar belongs to the section that is open, so it is rebuilt rather than
    // retitled — and rewired, since the button it carries is a new element.
    col.querySelector('.hk-settings-backbar')?.remove();
    if (current) {
      col.insertAdjacentHTML('afterbegin', settingsBackbar(this));
      root
        .getElementById('settings-back')
        ?.addEventListener('click', () => this._closeSettingsSection());
    }
    return true;
  }

  /**
   * Narrow the list in place for the text in the search box.
   *
   * The same move as `_patchSettingsSection`, for a different cost. `_render` replaces
   * the whole shadow tree, so it replaces the box being typed in — and the caret, the
   * selection and the keyboard go with it. Only the list and the scope pills' counts
   * depend on the query, so those two are patched and the control row is left standing.
   *
   * Nothing else a render does applies here: a task row and an appliance row hold no
   * Markdown, no live preview and no signed file link, and `_liveHassEls` must *not* be
   * reset, because the menu button and any open form registered there and this pass did
   * not rebuild them.
   *
   * `_render` also calls it, with the list it has just built, when only the tasks
   * changed (see there). It then replays what the query patch keeps current: the list,
   * the pill counts, the chips and the box.
   *
   * Returns false when there is no rendered list to patch — a task's own page, or the
   * Settings tab — leaving the caller to render normally.
   */
  private _applyQuery(known?: NonNullable<ReturnType<typeof taskListModel>>): boolean {
    const root = this.shadowRoot;
    const list = root?.getElementById('hk-list');
    if (!root || !list) return false;
    // The open deferral menu points at a row this is about to replace, and holds
    // document-level dismiss handlers.
    this._closeDeferMenu();
    // A list of rows keeps the rows that the new query still shows (`panel-list-patch`).
    // Anything else, and a list the patch cannot read, is drawn from a string.
    const model = this._view === 'tasks' ? (known ?? taskListModel(this)) : null;
    if (!(model && patchTasksList(this, list, model))) {
      suspendPatchedList(list);
      list.innerHTML = this._view === 'tasks' ? tasksList(this) : assetsList(this);
      // Scoped to the list, not the shadow root: `wireDetailOpeners` also matches the
      // appliance detail pane beside it, which this pass did not rebuild and must not
      // bind a second time.
      wireLists(this, list);
      wireDetailOpeners(this, list);
      wireDeviceChips(this, list);
      wirePartChips(this, list);
    }
    patchFilterCounts(this, root);
    patchListBar(this, root);
    // A query the panel set itself — the empty state's way out, Escape, the clear
    // button — has to reach the box too. Guarded, because assigning the same string
    // still moves the caret to the end.
    const input = root.querySelector<HTMLInputElement>('.hk-search-input');
    if (input && input.value !== this._query) input.value = this._query;
    root.querySelector('.hk-search-clear')?.toggleAttribute('hidden', !this._query);
    return true;
  }

  /**
   * Mount whichever form the drawer is holding.
   *
   * The pairing is by view, not by page: the task form mounts wherever the tasks view
   * is showing — its list or one task's page — and the appliance form likewise. Which
   * of those the reader is on is `_openEdit`'s business, not this one's.
   */
  private _mountDrawerForm(root: ShadowRoot): void {
    const host = root.getElementById('hk-form-host');
    if (!host) return;
    if (this._view === 'tasks' && this._isOpen('taskForm')) renderTaskForm(this, host);
    else if (this._view === 'appliances' && this._isOpen('assetForm')) renderAssetForm(this, host);
    // Bring the row being edited on screen. Editing beside the list rather than on
    // top of it only buys anything if the row is visible — open the twentieth task
    // and the highlighted row is below the fold, which is a modal with a hole in it.
    // (On a detail page there is no such row: the page itself is the subject.)
    // Guarded because jsdom does not implement scrollIntoView.
    const edited = root.querySelector<HTMLElement>('ha-card.hk-editing');
    if (edited && typeof edited.scrollIntoView === 'function') {
      edited.scrollIntoView({ block: 'center' });
    }
  }

  /**
   * How a scroll this panel starts itself should move: smoothly, unless the reader has
   * asked their system for less motion.
   *
   * The stylesheet's reduced-motion block cannot speak for these: a `behavior` passed
   * to `scrollIntoView` overrides the CSS `scroll-behavior` it sets, so the choice has
   * to be made here too.
   */
  _scrollBehavior(): ScrollBehavior {
    return window.matchMedia?.('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth';
  }

  /**
   * Navigate the panel by changing the URL — never by mutating view/detail
   * directly. HA's `location-changed` listener re-sets our `route`, which flows
   * back through `set route` so there is exactly one path into a state change.
   * Drill-in steps push (Back-able); lateral moves (tab switch) replace.
   */
  /**
   * How many entries of the app are known to be below the current history entry.
   *
   * `_navigate` writes it into `history.state` (`hkDepth`): a push adds 1, a replace
   * keeps it. An entry with no `hkDepth` is an arrival. If it has the `from` that Home
   * Assistant and `utils.navigateTo` write on a push, 1 page of the app is below it, such
   * as a dashboard or a device page (#701). A direct link has no `from`.
   *
   * `_closeDetail` uses `history.back()` only when it is above 0, so Back on a deep-linked
   * entry never leaves the panel, also after a drill-in and a pop back to that entry
   * (F01-3). Read with care: Home Assistant's dialog manager can write its own state onto
   * the entry, and then the value is 0 and Back navigates.
   */
  private _hkDepth(): number {
    const st = history.state as { hkDepth?: unknown; from?: unknown } | null;
    if (typeof st?.hkDepth === 'number') return st.hkDepth;
    return typeof st?.from === 'string' ? 1 : 0;
  }

  /**
   * The URL of the entry below the current one, if the panel pushed the current one.
   * A replace on the entry below, after a Back, changes it. Then the URL from that
   * replace counts, not the URL that the push wrote.
   */
  private _hkBelow(): string | undefined {
    const st = history.state as { hkBelow?: unknown; hkBelowKey?: unknown } | null;
    if (this._hkDepth() === 0) return undefined;
    const now = typeof st?.hkBelowKey === 'string' ? ENTRY_URLS.get(st.hkBelowKey) : undefined;
    if (now !== undefined) return now;
    return typeof st?.hkBelow === 'string' ? st.hkBelow : undefined;
  }

  /** The `hkKey` of the current entry. An entry that has none gets one now. */
  private _entryKey(): string {
    const st = (history.state ?? {}) as Record<string, unknown>;
    if (typeof st.hkKey === 'string') return st.hkKey;
    const key = `${ENTRY_PAGE}-${++entrySeq}`;
    history.replaceState({ ...st, hkKey: key }, '');
    ENTRY_URLS.set(key, location.pathname);
    return key;
  }

  /** The full panel URL for a location, for a link a reader can open in a new tab. */
  _hrefFor(loc: PanelLocation): string {
    return this._routePrefix + buildPath(loc);
  }

  _navigate(loc: PanelLocation, replace = false): void {
    const url = this._routePrefix + buildPath(loc);
    const here = this._entryKey();
    const st = history.state as { hkBelowKey?: unknown } | null;
    const state = replace
      ? {
          hkDepth: this._hkDepth(),
          hkBelow: this._hkBelow(),
          hkKey: here,
          hkBelowKey: st?.hkBelowKey,
        }
      : {
          hkDepth: this._hkDepth() + 1,
          hkBelow: location.pathname,
          hkKey: `${ENTRY_PAGE}-${++entrySeq}`,
          hkBelowKey: here,
        };
    history[replace ? 'replaceState' : 'pushState'](state, '', url);
    ENTRY_URLS.set(state.hkKey, url);
    this.dispatchEvent(
      new CustomEvent('location-changed', {
        detail: { replace },
        bubbles: true,
        composed: true,
      }),
    );
  }

  connectedCallback(): void {
    if (!this.shadowRoot) {
      this.attachShadow({ mode: 'open' }).addEventListener('focusout', this._onFocusOut);
    }
    window.addEventListener('pagehide', this._onPageHide);
    document.addEventListener('visibilitychange', this._onPageHide);
    this._loadPrefs();
    void this._push.update(this._hass);
    void this._init();
  }

  disconnectedCallback(): void {
    // Tear down anything appended outside our shadow DOM so it can't leak on unmount:
    // the body-level confirm scrim and its document keydown listener (both live past
    // the element otherwise), plus any pending per-keystroke persist timers.
    teardownOverlay(this);
    this._closeDeferMenu();
    this._push.stop();
    // Unmount took listeners and observers off the page, so the next render builds it again.
    this._renderedShell = '';
    // The sheet-threshold media query outlives the element, so its listener has to
    // come off too — it closes over `this` and would otherwise keep the whole
    // detached shadow tree reachable, and re-render it on every crossing.
    // Both fields are cleared, not just the handler: `_syncDrawerModality` only binds
    // a listener when `_sheetQuery` is unset, so leaving the query behind would make a
    // re-attached panel skip the rebind and stop noticing the threshold entirely.
    if (this._sheetQuery && this._sheetOnChange) {
      this._sheetQuery.removeEventListener?.('change', this._sheetOnChange);
    }
    this._sheetOnChange = null;
    this._sheetQuery = null;
    if (this._spendOnKey) document.removeEventListener('keydown', this._spendOnKey);
    this._spendOnKey = null;
    this._barObserver?.disconnect();
    this._barObserver = null;
    // A setting typed just before the user left the page is saved now, not dropped.
    this._flushDebounced();
    window.removeEventListener('pagehide', this._onPageHide);
    document.removeEventListener('visibilitychange', this._onPageHide);
    // Markdown previews hold a debounce timer that would otherwise fire against a
    // detached subtree after unmount.
    this._disposeAllPreviews();
    this._armResign(false);
    // An upload in flight would write its result into a detached panel, and its
    // progress timer would render it (F01-6, X12-8).
    this._abortUpload();
  }

  /** Cancel the upload in flight, if any, and its progress-bar timer. */
  _abortUpload(): void {
    this._uploadAbort?.abort();
    if (this._uploadShowTimer) clearTimeout(this._uploadShowTimer);
    this._uploadShowTimer = undefined;
  }

  /**
   * Tear down every live Markdown preview and drop the references to them.
   *
   * `_attachNotePreview` is the only constructor and registers each preview in
   * `_previews`, so this covers all of them — including `_taskNotePreview`, which is
   * only ever a second reference to one of them. Called from both the render reset and
   * `disconnectedCallback`; keep it the single teardown path so a future third caller
   * can't half-clean and leave a reference dangling.
   */
  private _disposeAllPreviews(): void {
    this._previews.forEach((p) => p.dispose());
    this._previews = [];
    this._taskNotePreview = null;
  }

  /** Restore the persisted group-by / filter choices (best-effort). */
  private _loadPrefs(): void {
    try {
      const g = localStorage.getItem(LS_GROUP);
      if (g === 'none' || g === 'status' || g === 'area' || g === 'device' || g === 'integration')
        this._groupBy = g;
      const f = localStorage.getItem(LS_FILTER);
      if ((TASK_FILTERS as readonly string[]).includes(f ?? '')) this._filter = f as TaskFilter;
      const af = localStorage.getItem(LS_ASSET_FILTER);
      if (af === 'active' || af === 'archived') this._assetFilter = af;
      const av = localStorage.getItem(LS_ASSET_VIEW);
      if (av === 'flat' || av === 'tree') this._assetView = av;
      // A key that the browser does not have leaves the choice of this visit as it is.
      // A browser that refuses writes has no key, and a return to the panel must not
      // put the defaults back over the choices of this visit.
      const read = <T>(key: string, parse: (raw: string) => T, keep: T): T => {
        const raw = localStorage.getItem(key);
        return raw === null ? keep : parse(raw);
      };
      this._assetMode = read(LS_ASSET_MODE, parsePartsMode, this._assetMode);
      this._partsFilter = read(LS_PARTS_FILTER, parsePartsFilter, this._partsFilter);
      this._partsGroup = read(LS_PARTS_GROUP, parsePartsGroup, this._partsGroup);
      this._partsSort = read(LS_PARTS_SORT, parsePartsSort, this._partsSort);
      const tc = localStorage.getItem(LS_TREE_COLLAPSED);
      if (tc) {
        try {
          const arr = JSON.parse(tc);
          if (Array.isArray(arr)) this._treeCollapsed = new Set(arr.filter((x: unknown) => typeof x === 'string'));
        } catch { /* ignore malformed */ }
      }
      this._profile = read(LS_PROFILE, (raw) => raw, this._profile);
      this._controlsOpen = read(LS_CONTROLS, parseControlsOpen, this._controlsOpen);
    } catch {
      // localStorage unavailable (e.g. private mode): the choices stay as they are.
    }
  }

  _setGroupBy(value: GroupBy): void {
    if (this._groupBy === value) return;
    this._groupBy = value;
    try {
      localStorage.setItem(LS_GROUP, value);
    } catch {
      /* ignore */
    }
    this._render();
  }

  /** Pick the layout the task list is drawn in.
   *
   *  Optimistic: it renders first and saves after, so the list changes under the
   *  press rather than after a round trip. A failed save keeps the choice for this
   *  visit, because `_taskLayoutPicked` stops a reload from reading the old value
   *  back, and a toast says it will not be kept. It goes through `_render`
   *  rather than `_applyQuery`, because the control row changes as well as the
   *  list. */
  _setTaskLayout(value: TaskLayout): void {
    if (this._taskLayout === value) return;
    this._taskLayout = value;
    this._taskLayoutPicked = true;
    this._render();
    if (this._hass) {
      void api.setTaskLayout(this._hass, value).catch(() => {
        // The layout stays for this visit. Tell the user it will not be kept.
        toast(this, t('layout.saveFailed'));
      });
    }
  }

  _setFilter(value: TaskFilter): void {
    if (this._filter === value) return;
    this._filter = value;
    try {
      localStorage.setItem(LS_FILTER, value);
    } catch {
      /* ignore */
    }
    this._render();
  }

  _setAssetFilter(value: AssetFilter): void {
    if (this._assetFilter === value) return;
    this._assetFilter = value;
    try {
      localStorage.setItem(LS_ASSET_FILTER, value);
    } catch {
      /* ignore */
    }
    this._render();
  }

  /** Move between the appliance list and the Parts mode. A lateral move, so it
   *  replaces. The URL is the source of truth: `_applyLocation` adopts the mode. */
  _setAssetMode(mode: AssetMode): void {
    if ((mode === 'parts') === this._partsView) return;
    this._navigate({ view: 'appliances', detail: null, parts: mode === 'parts' }, true);
  }

  private _savePref(key: string, value: string): void {
    try {
      localStorage.setItem(key, value);
    } catch {
      /* ignore */
    }
  }

  _setPartsFilter(value: PartsFilter): void {
    if (this._partsFilter === value) return;
    this._partsFilter = value;
    this._savePref(LS_PARTS_FILTER, value);
    this._render();
  }

  _setPartsGroup(value: PartsGroup): void {
    if (this._partsGroup === value) return;
    this._partsGroup = value;
    this._savePref(LS_PARTS_GROUP, value);
    this._render();
  }

  _setPartsSort(value: PartsSort): void {
    if (this._partsSort === value) return;
    this._partsSort = value;
    this._savePref(LS_PARTS_SORT, value);
    this._render();
  }

  _setAssetView(value: AssetView): void {
    if (this._assetView === value) return;
    this._assetView = value;
    try {
      localStorage.setItem(LS_ASSET_VIEW, value);
    } catch {
      /* ignore */
    }
    this._render();
  }

  /** Filter both lists by free text ('' clears it). */
  _setQuery(value: string): void {
    if (this._query === value) return;
    this._query = value;
    // Not `_render()`: see `_applyQuery`. It falls back to a full render when there is
    // no list on screen to patch.
    if (!this._applyQuery()) this._render();
  }

  /** Pick a saved Profile to drive the task-list filter (''/none clears it). */
  _setProfile(value: string): void {
    if (this._profile === value) return;
    this._profile = value;
    try {
      localStorage.setItem(LS_PROFILE, value);
    } catch {
      /* ignore */
    }
    this._render();
  }

  /**
   * The Filters button of the task list bar.
   *
   * At the top of the list it folds or opens the filter controls, and the choice is
   * kept for this browser. While the bar is pinned, the controls are off screen, so
   * the button opens them and scrolls back to them, and the keyboard moves into them.
   */
  _toggleControls(): void {
    if (!this._barStuck) {
      this._setControlsOpen(!this._controlsOpen);
      // Explicit, because Safari does not focus a button that a tap or click pressed.
      this._focus(this.shadowRoot?.querySelector<HTMLElement>('#hk-filters-btn') ?? null);
      return;
    }
    this._setControlsOpen(true);
    const root = this.shadowRoot;
    const sentinel = root?.querySelector<HTMLElement>('.hk-listbar-sentinel');
    if (sentinel && typeof sentinel.scrollIntoView === 'function') {
      sentinel.scrollIntoView({ block: 'start', behavior: this._scrollBehavior() });
    }
    this._focus(
      root?.querySelector<HTMLElement>('#hk-list-controls button, #hk-list-controls select') ?? null,
    );
  }

  private _setControlsOpen(open: boolean): void {
    this._controlsOpen = open;
    try {
      localStorage.setItem(LS_CONTROLS, open ? CONTROLS_OPEN : CONTROLS_FOLDED);
    } catch {
      /* ignore */
    }
    this._render();
  }

  /**
   * Clear 1 active filter of the task list, or all of them, from its chip. The keyboard
   * goes to the Filters button, because the chip it was on is gone.
   */
  _clearListFilter(key: 'scope' | 'profile' | 'query' | 'all'): void {
    if (key === 'scope' || key === 'all') {
      this._filter = 'all';
      try {
        localStorage.setItem(LS_FILTER, 'all');
      } catch {
        /* ignore */
      }
    }
    if (key === 'profile' || key === 'all') {
      this._profile = '';
      try {
        localStorage.setItem(LS_PROFILE, '');
      } catch {
        /* ignore */
      }
    }
    if (key === 'query' || key === 'all') this._query = '';
    this._render();
    this._focus(this.shadowRoot?.querySelector<HTMLElement>('#hk-filters-btn') ?? null);
  }

  /** Open the spend sheet over the task list. `_syncSpendSheet` moves focus into it. */
  _openSpendSheet(): void {
    // A click does not focus a button in every browser, so the opener is named.
    const button = this.shadowRoot?.querySelector<HTMLElement>('#hk-spend-btn');
    this._openOverlay('spendSheet', button ?? undefined);
    this._render();
  }

  /** Close the spend sheet. The render gives the keyboard back to the spend button. */
  _closeSpendSheet(): void {
    if (!this._isOpen('spendSheet')) return;
    this._closeOverlay('spendSheet');
    this._render();
  }

  // ── detail page lifecycle ───────────────────────────────────────────────────
  _openDetail(kind: 'task' | 'asset', id: string): void {
    // Drilling in is a Back-able step: push. An appliance opens on its default
    // sub-tab; `buildPath` leaves that one out of the URL.
    const detail =
      kind === 'asset' ? { kind, id, tab: DEFAULT_ASSET_TAB } : { kind, id, tab: DEFAULT_TASK_TAB };
    this._navigate({ view: kind === 'asset' ? 'appliances' : 'tasks', detail });
  }

  // Set from the URL in `_applyLocation`, cleared by the parts tab once it has
  // scrolled to the part. A later render (a state push) must not scroll again.
  _focusPart: string | null = null;

  /** Open one part on its appliance page: a drill-in, so it pushes. */
  _openPart(assetId: string, partId: string): void {
    this._navigate({
      view: 'appliances',
      detail: { kind: 'asset', id: assetId, tab: 'parts', part: partId },
    });
  }

  /** Which sub-tab the open appliance detail is showing. */
  _assetTab(): AssetTab {
    const tab = this._detail?.tab;
    return tab && (ASSET_TABS as readonly string[]).includes(tab) ? (tab as AssetTab) : DEFAULT_ASSET_TAB;
  }

  /** Which sub-tab the open task detail is showing. */
  _taskTab(): TaskTab {
    const tab = this._detail?.tab;
    return tab && (TASK_TABS as readonly string[]).includes(tab) ? (tab as TaskTab) : DEFAULT_TASK_TAB;
  }

  /**
   * Switch the open appliance's sub-tab. A lateral move within one appliance, so it
   * *replaces* rather than pushes: Back should leave the appliance, not retrace every
   * tab you looked at on the way through it — the same rule the top-level tabs follow.
   */
  _setAssetTab(tab: AssetTab): void {
    const detail = this._detail;
    if (!detail || detail.kind !== 'asset' || this._assetTab() === tab) return;
    this._navigate({ view: 'appliances', detail: { ...detail, tab } }, true);
  }

  /** Switch the open task's sub-tab — the same lateral, replacing move. */
  _setTaskTab(tab: TaskTab): void {
    const detail = this._detail;
    if (!detail || detail.kind !== 'task' || this._taskTab() === tab) return;
    this._navigate({ view: 'tasks', detail: { ...detail, tab } }, true);
  }
  /**
   * Leave an open Settings section for the section index — the phone's back arrow.
   *
   * Same two cases as `_closeDetail`: pop the pushed index entry when there is one,
   * and otherwise (a deep link straight to `/settings/notifications`) navigate to the
   * index outright, since there is nothing behind us to pop. The entry below must be
   * the index: a section reached by a replace can sit on top of a different page.
   */
  _closeSettingsSection(): void {
    const index = this._hrefFor({ view: 'settings', detail: null });
    if (this._hkBelow() === index) history.back();
    else this._navigate({ view: 'settings', detail: null }, true);
  }

  _closeDetail(): void {
    if (this._hkDepth() > 0) {
      // A page of the app is below the current entry: history.back() correctly
      // pops to whatever was before the current detail — even when the detail was
      // opened cross-view (e.g. a task opened from inside an appliance detail) or
      // from a dashboard.
      history.back();
    } else {
      // No page of the app is known to be below (user deep-linked directly to
      // this detail URL). Fall back to an explicit navigate to the owning list.
      this._navigate({ view: this._view, detail: null }, true);
    }
  }

  private async _init(): Promise<void> {
    // Best-effort: let HA's lazy components register before first paint.
    // A companion tab loads after the first render, so it finds them too.
    await Promise.all(
      [ensureHaComponents(), ...REQUIRED_COMPONENTS.map((n) => customElements.whenDefined(n))].map(
        (ready) => Promise.race([ready, new Promise((r) => setTimeout(r, 4000))]),
      ),
    );
    // The data can be on the page before the components are. They upgrade in place, and
    // a second render would remove what the user did since the first one.
    if (!this._renderedShell) this._render();
    if (this._hass && !this._loaded && !this._refreshing) void this._refresh();
  }

  /**
   * A best-effort fetch: fall back to *fallback* when it fails, **except** while the
   * integration is unloaded.
   *
   * These fallbacks exist so one soft command can't stop the panel from loading. A
   * `not_loaded` error is not that: the entry is mid-reload and every command is
   * failing, so falling back would render "no companions, no options, no declarative
   * companions" — a confident answer that is wrong. Rethrowing puts the whole batch on
   * the retry path in `_reload`, which waits for the reload to finish and asks again.
   */
  private _soft<T, F>(p: Promise<T>, fallback: F): Promise<T | F> {
    return p.catch((err) => {
      if (api.isNotLoaded(err)) throw err;
      return fallback;
    });
  }

  /**
   * Fetch tasks/assets/domains into state (no render).
   *
   * *retriesLeft* is spent only on a `not_loaded` failure — see the catch below.
   */
  async _reload(retriesLeft = RELOAD_RETRIES, quiet = false): Promise<void> {
    if (!this._hass) return;
    try {
      const [
        tasks,
        assets,
        entryDomains,
        loadedEntryIds,
        options,
        companions,
        declarativeCompanions,
        introDismissed,
        taskLayout,
        tags,
        presets,
        presetNudge,
        panelTabs,
        spend,
      ] = await Promise.all([
        api.getTasks(this._hass),
        api.getAssets(this._hass),
        this._soft(api.getEntryDomains(this._hass), {}),
        // Null, not an empty set, when the call fails: an empty set read every
        // managed task as orphaned and offered to delete them all (F07-5).
        this._soft(api.getLoadedEntryIds(this._hass), null),
        this._soft(api.getOptions(this._hass), null),
        this._soft(api.getCompanions(this._hass), [] as Companion[]),
        this._soft(
          api.listDeclarativeCompanions(this._hass),
          [] as DeclarativeCompanion[],
        ),
        this._soft(api.getIntroDismissed(this._hass), false),
        this._soft(api.getTaskLayout(this._hass), this._taskLayout),
        // Best-effort: the tag registry is a convenience for the picker and the
        // chip label, never a precondition for the panel loading.
        this._soft(api.getTags(this._hass), [] as { value: string; label: string }[]),
        // Both feed the preset suggestions only. A failed read keeps what the panel
        // held, and an unknown nudge state suggests nothing rather than pop up again.
        // The preset list is large (every integration preset with its default spec)
        // and its counts change only with the entity registry, so it is read once per
        // panel load, not on the refresh after every action.
        this._loaded && this._declarativePresets !== null
          ? Promise.resolve(null)
          : this._soft(api.listDeclarativePresets(this._hass), null),
        this._soft(api.getPresetNudge(this._hass), null),
        // The companion tabs. A failed read shows the panel with no companion tab.
        // The command is admin-only, so a non-admin does not ask: Home Assistant
        // logs each refused call as an error.
        this._readOnly()
          ? Promise.resolve([] as PanelTabInfo[])
          : this._soft(api.getPanelTabs(this._hass), [] as PanelTabInfo[]),
        // The spend totals. A failed read hides the strip.
        this._soft(api.getSpend(this._hass), null),
      ]);
      const state = { tasks: this._tasks, open: this._openChecks };
      this._tasks = checksStep(state, { type: 'load', tasks }).tasks;
      this._assets = assets;
      this._entryDomains = entryDomains;
      this._loadedEntryIds = loadedEntryIds;
      this._options = options?.options ?? null;
      this._notifyTargets = options?.notifyTargets ?? [];
      this._ownTodoEntities = options?.ownTodoEntities ?? [];
      this._companions = companions ?? [];
      this._panelTabs = panelTabs ?? [];
      this._declarativeCompanions = declarativeCompanions ?? [];
      this._introDismissed = introDismissed;
      this._spend = spend;
      if (!this._taskLayoutPicked) this._taskLayout = taskLayout;
      this._tags = tags;
      if (presets) this._declarativePresets = presets;
      // A union, so a dismissal written a moment ago survives a read that missed it.
      if (presetNudge) this._presetNudge = mergeNudgeState(this._presetNudge, presetNudge);
      // Drop a remembered Profile filter that no longer exists (deleted since), so the
      // Tasks-tab dropdown and the stored id can't disagree.
      if (this._profile && !(this._options?.profiles ?? []).some((p) => p.id === this._profile)) {
        this._profile = '';
        try {
          localStorage.removeItem(LS_PROFILE);
        } catch {
          /* ignore */
        }
      }
      this._loaded = true;
      this._loadError = false;
    } catch (err) {
      // The integration is mid-reload. Wait for it and read again rather than keep
      // what is on screen: every field above is left untouched by this catch, so a
      // load that gives up here leaves the *whole* panel — task list, appliances,
      // options, companions, declarative companions — showing what it held before until
      // a later push loads again. Home Keeper reloads itself (adding a
      // declarative companion that matches an entity materializes tasks, and the
      // reconciler reloads the entry to baseline the sensor watcher), so the refresh
      // that follows such a save is the most likely one to land in the window.
      if (api.isNotLoaded(err) && retriesLeft > 0) {
        await new Promise((r) => setTimeout(r, RELOAD_RETRY_MS));
        return this._reload(retriesLeft - 1, quiet);
      }
      // eslint-disable-next-line no-console
      console.error('home-keeper: failed to load data', err);
      // Surface a retry instead of spinning forever (the only auto-retry was on the
      // first `set hass`, so a transient WS failure at startup bricked the panel).
      this._loadError = true;
      // A panel that is already up shows no retry button — the load error only
      // reaches the screen in place of the first-load spinner — so say it here. The
      // alternative is a panel that quietly lies about what is stored.
      if (this._loaded && !quiet) toast(this, t('error.loadFailed'));
    }
  }

  /**
   * Load the data and render it. *live* marks a load for a change on another surface. It
   * keeps the page when only the checks of the steps on screen changed, and it tells the
   * user about a failure only if the load before it did not fail.
   */
  _refresh(live = false): Promise<void> {
    if (!live) this._drawAfterLoad = true;
    // At most 1 load runs. A caller usually refreshes after its own write, and a load
    // that runs now can have read the data before that write. So the caller waits for
    // the next load, which all callers during this load share. If a load starts when
    // this one ends (`shouldLoad`), it started after the call, so they join it.
    if (this._refreshing) {
      this._refreshAfter ??= this._refreshing
        .catch(() => undefined)
        .then(() => {
          this._refreshAfter = null;
          return this._refreshing ?? this._refresh();
        });
      return this._refreshAfter;
    }
    this._live = refreshStep(this._live, {
      type: 'start',
      sig: hkStateSignal(this._hass?.states),
    });
    this._refreshing = (async () => {
      try {
        const wasLoaded = this._loaded;
        const opens = this._overlayOpens;
        const page = this._renderWaits ? null : checklistPage(this);
        // A live load follows each failed load, every `LOAD_RETRY_MS` at most. When it
        // fails too, the user knows already, and the screen has nothing new to show.
        const again = wasLoaded && live && this._loadError;
        await this._reload(RELOAD_RETRIES, again);
        if (again && this._loadError) return;
        // The suggestion dialog opens on the first load only, never after an action's
        // refresh: a modal must not land in the middle of what the user is doing.
        if (!wasLoaded && this._loaded) this._offerPresets();
        // The URL can name a companion tab that is not registered, or that the load
        // left out. Then the panel goes to the task list.
        if (this._loaded && this._panelTab && !this._tabShown(this._panelTab.id)) {
          this._navigate({ view: 'tasks', detail: null }, true);
          this._applyLocation({ view: 'tasks', detail: null });
        }
        // The first load replaces the spinner, so its render never waits.
        const keep = keepsPage(this._drawAfterLoad, page, checklistPage(this));
        this._drawAfterLoad = false;
        if (keep) patchChecklist(this, this._detail!.id);
        else if (wasLoaded) this._renderAfterLoad(opens);
        else this._render();
      } finally {
        this._refreshing = null;
        // A change that came while this load ran, or before a load that failed, is
        // still pending. `shouldLoad` starts the next load, or a later push does.
        const now = Date.now();
        this._live = refreshStep(this._live, {
          type: 'done',
          ok: !this._loadError,
          now,
          echoMs: LIVE_REFRESH_QUIET_MS,
        });
        if (shouldLoad(this._live, this._liveBusy(), now)) void this._refresh(true);
        // The user left a box while this load ran, and the load drew nothing.
        else if (this._renderWaits) this._renderIfWaiting();
      }
    })();
    return this._refreshing;
  }

  // ── task form lifecycle ─────────────────────────────────────────────────────
  _openCreate(): void {
    this._rememberDrawerOpener();
    this._setEdit({
      open: true,
      task: {
        recurrence_type: 'floating',
        interval: 1,
        unit: 'months',
        consumable_links: [],
      } as Partial<Task>,
    });
    this._render();
  }
  _openEdit(task: Task): void {
    this._rememberDrawerOpener();
    // Seed the flat consumable links so the picker reflects the current links and a
    // plain save (no edit) round-trips them unchanged.
    const seeded = { ...task, ...consumableFormSeed(task) } as Partial<Task>;
    // The form opens beside whatever you were reading, and the location does not move:
    // on the list that is the list, and on the task's own page it is that page — the
    // history, the notes and the schedule that explain the values being edited. Edit
    // used to leave the page it was pressed on, which threw all of that away to show a
    // list nobody asked for.
    //
    // A *cross-view* edit is still a navigation (editing a task from an appliance's
    // page, say): the task form only mounts on the tasks view. That one goes through
    // the URL rather than mutating view/detail directly, and stashes the target as a
    // pending edit, because `_applyLocation` clears ephemeral forms on the way — see
    // `_pendingEdit`, which re-opens it once the location has settled.
    if (this._view === 'tasks' && this._editsThisPage('task', task.id)) {
      this._setEdit({ open: true, task: seeded });
      this._render();
    } else {
      this._pendingEdit = seeded;
      this._navigate({ view: 'tasks', detail: null });
    }
  }

  /**
   * Open the **create** drawer on a copy of *task* (#279).
   *
   * Deliberately not a save: this is the create form, prefilled, and nothing exists
   * until Create is pressed — `_submitForm` routes an id-less task to `addTask`,
   * which is the entire mechanism. So a duplicate that is abandoned costs nothing.
   *
   * No cross-view dance, unlike `_openEdit`: the only Duplicate button lives on a
   * task's own detail page, which is by construction the `tasks` view, so the form
   * already mounts where we are.
   */
  _openDuplicate(task: Task): void {
    this._rememberDrawerOpener();
    this._setEdit({ open: true, task: duplicateTaskSeed(task) });
    this._render();
  }

  /**
   * Whether the form for the object named by *kind* and *id* belongs on the page that
   * is open right now.
   *
   * True on the matching list (no detail), and on that object's own detail page. False
   * on anyone else's page — editing a task listed on an appliance's page still has to
   * go to the tasks view, because that is where the task form mounts.
   */
  private _editsThisPage(kind: 'task' | 'asset', id: string | undefined): boolean {
    if (!this._detail) return true;
    return this._detail.kind === kind && !!id && this._detail.id === id;
  }
  _closeForm(): void {
    this._setEdit({ open: false, task: null });
    this._render();
  }

  /**
   * Replace the task form's draft. Every path that drops a draft comes here, so the
   * preview URLs of its picked photos are always released, also when a navigation
   * or a new form replaces it instead of Cancel.
   */
  private _setEdit({ open, ...next }: EditState & { open: boolean }): void {
    releaseStaged(this._edit.photos, (url) => URL.revokeObjectURL(url));
    this._edit = next;
    this._taskDraft = draftStep(this._taskDraft, { type: 'replace' });
    if (open) this._openOverlay('taskForm');
    else this._closeOverlay('taskForm');
  }

  /** Replace the appliance form's draft. An answer for the old draft is then stale. */
  private _setAssetEdit({ open, ...next }: AssetEditState & { open: boolean }): void {
    this._assetEdit = next;
    this._assetDraft = draftStep(this._assetDraft, { type: 'replace' });
    if (open) this._openOverlay('assetForm');
    else this._closeOverlay('assetForm');
  }

  /** Open the inline note editor on *target*, or close it with null. */
  private _setNoteEdit(target: NoteTarget | null): void {
    this._noteEdit = target;
    if (target) this._openOverlay('note');
    else this._closeOverlay('note');
  }

  _setStepEdit(edit: StepEditState | null): void {
    this._stepEdit = edit;
    if (edit) this._openOverlay('steps');
    else this._closeOverlay('steps');
  }

  async _submitForm(button?: Element | null): Promise<void> {
    if (!this._hass || !this._edit.task) return;
    // A second press while the first save runs must not create a second task (X12-4).
    await guardWrite(this._edit, () => this._saveTaskForm(), button);
  }

  private async _saveTaskForm(): Promise<void> {
    if (!this._hass || !this._edit.task) return;
    const task = this._edit.task;
    if (!task.name || !String(task.name).trim()) {
      this._edit.error = t('error.nameRequired');
      this._render();
      return;
    }
    const payload = buildTaskPayload(task);
    // The form can close, and a new one can open, before the server answers. Each
    // answer below counts only while this draft is the open one. A stale answer still
    // finishes the save it belongs to, but it never touches the draft that is open now.
    const draft = this._edit;
    const draftId = this._taskDraft.current;
    const isOpenDraft = (): boolean => {
      this._taskDraft = draftStep(this._taskDraft, { type: 'answer', draftId });
      return this._taskDraft.verdict === 'fresh';
    };
    try {
      const saved = task.id
        ? await api.updateTask(this._hass, task.id, payload)
        : await api.addTask(this._hass, payload);
      // Record the id immediately: if the link step below throws, the form stays open
      // and a retry must *update* this task, not create a second one.
      if (isOpenDraft()) this._edit.task = { ...this._edit.task, id: saved.id };
      // The consumable links ride their own service (they set the task's source,
      // which update_task doesn't touch). Only call when they actually changed: the
      // desired list vs. the saved task's current links. A wear part's own task
      // takes no list, so its form offers none and sends none.
      const desired = consumableLinksFromForm(task);
      if (partLinksKey(desired) !== partLinksKey(consumableLinks(saved))) {
        await api.setTaskConsumables(this._hass, saved.id, desired);
      }
      // Photos picked in the New task form upload now that the task has an id. A
      // failed photo does not undo the task: the form closes, and the task page opens
      // so the user can add the photo again there.
      const staged = draft.photos ?? [];
      if (staged.length) {
        const hass = this._hass;
        const { failed } = await uploadStaged(staged, (photoId, file) =>
          api.uploadTaskPhoto(hass, saved.id, photoId, file),
        );
        // A navigation during the upload replaced the draft. Leave the form that is
        // open now alone, and release this draft's previews here.
        if (!isOpenDraft()) {
          releaseStaged(staged, (url) => URL.revokeObjectURL(url));
          if (failed.length) toast(this, tn('photos.uploadPartial', failed.length));
          await this._refresh();
          return;
        }
        if (failed.length) {
          this._closeForm();
          toast(this, tn('photos.uploadPartial', failed.length));
          await this._refresh();
          this._openDetail('task', saved.id);
          return;
        }
      }
      if (!isOpenDraft()) {
        await this._refresh();
        return;
      }
      this._closeForm();
      await this._refresh();
    } catch (err) {
      const message = String((err as { message?: string })?.message || err);
      if (!isOpenDraft()) {
        toast(this, message);
        return;
      }
      this._edit.error = message;
      this._edit.revealError = true;
      this._render();
    }
  }

  /** True when the inline notes editor is open on *target*. */
  private _editingNote(target: NoteTarget): boolean {
    return this._noteEdit?.kind === target.kind && this._noteEdit.id === target.id;
  }

  /** Open the inline notes editor on *target* (closing any other one). */
  private _openNoteEditor(target: NoteTarget): void {
    this._setNoteEdit(target);
    this._render();
  }

  /** Close the inline notes editor, discarding whatever was typed. */
  private _closeNoteEditor(): void {
    this._setNoteEdit(null);
    this._render();
  }

  /**
   * Persist an inline-edited note.
   *
   * Both kinds reuse the ordinary partial-update path — `update_task` for a task
   * (the store also mirrors a problem-sensor task's note into the durable,
   * entity-keyed side-store so it outlives the mirror) and `update_asset` for an
   * appliance (`merge_update` carries every unmentioned field through). On failure
   * the editor stays open with the typed text so the user can retry.
   */
  private async _saveNote(target: NoteTarget, notes: string): Promise<void> {
    if (!this._hass) return;
    try {
      if (target.kind === 'task') {
        await api.updateTask(this._hass, target.id, { notes });
      } else {
        await api.updateAsset(this._hass, target.id, { notes });
      }
      this._setNoteEdit(null);
      await this._refresh();
    } catch (err) {
      // eslint-disable-next-line no-console
      console.error('Home Keeper: failed to save note', err);
      toast(this, t('error.actionFailed'));
    }
  }

  /**
   * The body of a detail page's Notes card: rendered Markdown plus an Edit button,
   * or — when this target is the one being edited — a textarea with a live preview.
   *
   * *editable* is false for a note the panel doesn't own (a source-managed task whose
   * `notes` field is locked by its integration), which keeps the read-only rendering.
   * *placeholder* lets a problem-sensor task keep its more pointed prompt.
   */
  _notesCardBody(
    target: NoteTarget,
    text: string,
    editable: boolean,
    placeholder: string = t('note.placeholderMd'),
  ): string {
    const rendered = text
      ? markdownBlock(text)
      : `<span class="hk-muted">${escapeHTML(t('detail.noNotes'))}</span>`;
    if (!editable) return rendered;
    if (this._editingNote(target)) {
      // The preview is appended into `.d-note-preview` by `_wireNoteEditor` — it is a
      // live element driven by `input`, so it can't be part of this HTML string.
      return `
        <textarea class="hk-note-input d-note-input" rows="5"
          placeholder="${escapeHTML(placeholder)}">${escapeHTML(text)}</textarea>
        <div class="d-note-preview"></div>
        <div class="hk-detail-actions">
          <ha-button ${btnAttrs('primary')} class="d-note-save">${escapeHTML(t('btn.save'))}</ha-button>
          <ha-button ${btnAttrs('tertiary')} class="d-note-cancel">${escapeHTML(t('btn.cancel'))}</ha-button>
        </div>`;
    }
    const label = text ? t('note.edit') : t('note.add');
    return `${rendered}
      <div class="hk-detail-actions">
        <ha-button ${btnAttrs('secondary')} class="d-note-edit">${escapeHTML(label)}</ha-button>
      </div>`;
  }

  /** A whole Notes section (heading + card) for a detail page. */
  private _notesSection(target: NoteTarget, text: string, editable: boolean): string {
    return `<div class="hk-section">${escapeHTML(t('field.notes'))}</div>
      <ha-card class="hk-detail-card"><div class="hk-detail-inner">${this._notesCardBody(
        target,
        text,
        editable,
      )}</div></ha-card>`;
  }

  /**
   * Append a live Markdown preview for a notes field to *host*, seeded with *initial*.
   *
   * The caller feeds it from its form's existing `value-changed` handler — updating the
   * preview in place rather than re-rendering, so the field keeps focus while typing
   * (the same technique `_updateFormHints` uses for the sensor primer).
   *
   * **This is the only way to build a preview.** Every one is registered in
   * `_previews`, which `_render` and `disconnectedCallback` dispose wholesale, so a
   * preview can never outlive its DOM with a debounce timer still armed. Constructing
   * one directly with `createPreview` would leak — don't.
   */
  _attachNotePreview(host: HTMLElement, initial: string): MarkdownPreview {
    const preview = createPreview(t('note.preview'));
    this._previews.push(preview);
    host.appendChild(preview.el);
    preview.update(initial);
    return preview;
  }

  /** Wire the inline notes editor's buttons and its live preview. */
  _wireNoteEditor(root: ShadowRoot, target: NoteTarget): void {
    root
      .querySelector('.d-note-edit')
      ?.addEventListener('click', () => this._openNoteEditor(target));
    root
      .querySelector('.d-note-cancel')
      ?.addEventListener('click', () => this._closeNoteEditor());
    const input = root.querySelector<HTMLTextAreaElement>('.d-note-input');
    root.querySelector('.d-note-save')?.addEventListener('click', () => {
      void this._saveNote(target, input?.value ?? '');
    });
    const host = root.querySelector<HTMLElement>('.d-note-preview');
    if (!input || !host) return;
    // A fresh preview per render pass — `_render` disposed the previous one and its
    // DOM is already gone. This runs from `_hydrate`, i.e. after that reset.
    const preview = this._attachNotePreview(host, input.value);
    input.addEventListener('input', () => preview.update(input.value));
  }

  async _complete(task: Task, button?: Element | null): Promise<void> {
    if (!this._hass) return;
    // A scan-locked task is completed by its tag, not by this button. The backend
    // rejects the call outright, so say why here rather than surfacing its error.
    if (scanRequired(task)) {
      toast(this, t('done.needsScan'));
      return;
    }
    // Tasks set to capture detail open a dialog first; the default one-taps.
    const mode = task.completion_detail || 'none';
    if (mode === 'optional' || mode === 'required') {
      openCompletionDialog(this, task);
      return;
    }
    await confirmOpenSteps(this, task, () => this._recordDone(task, button));
  }

  /** Record a Done, after any question about open steps. */
  private async _recordDone(task: Task, button?: Element | null): Promise<void> {
    // One completion at a time per task: a double click must not log two (X12-3).
    const guard = (this._completing[task.id] ??= {});
    await guardWrite(
      guard,
      async () => {
        const hass = this._hass;
        if (!hass) return;
        // The action sheet keeps the task it opened with, so read the log of the
        // task as the panel has it now.
        const current = this._tasks.find((x) => x.id === task.id) ?? task;
        const before = new Set((current.completions ?? []).map((c) => c.ts));
        try {
          const done = await api.completeTask(hass, task.id);
          // Say which task is done, and offer Undo. In Tiles and Board the task moves to
          // another section, so without this the only sign of the tap is a reflow.
          const added = addedCompletion(before, done);
          if (added) {
            toast(this, t('done.toast', { name: task.name }), {
              text: t('btn.undo'),
              action: () => void this._undoComplete(task.id, added.ts),
            });
          }
        } catch (err) {
          console.error('home-keeper: complete failed', err);
          toast(this, t('error.actionFailed'));
        }
        await this._refresh();
      },
      button,
    );
  }

  /** Remove the completion that Done just added, from the toast's Undo. */
  async _undoComplete(taskId: string, ts: string): Promise<void> {
    if (!this._hass) return;
    // The toast outlives the task: a delete in the panel, or on another device, can come
    // first. A task that is gone has nothing to undo, which is not a fault. The toast is
    // Home Assistant's and keeps its button until it times out, so this says what
    // happened. The list is checked first, and the backend answer covers a stale list.
    if (!this._tasks.some((x) => x.id === taskId)) {
      toast(this, t('undo.taskGone'));
      return;
    }
    try {
      await api.deleteCompletion(this._hass, taskId, ts);
    } catch (err) {
      if (api.isNotFound(err)) {
        toast(this, t('undo.taskGone'));
      } else {
        console.error('home-keeper: undo failed', err);
        toast(this, t('error.actionFailed'));
      }
    }
    await this._refresh();
  }

  /**
   * Wire every split button under *root*, resolving each row's task from its id.
   *
   * The list renders one per row and the detail page exactly one, so both surfaces
   * call this after their own markup lands. One controller holds the single open
   * menu, so opening a second closes the first.
   */
  _wireDeferMenus(root: ParentNode): void {
    this._deferMenus.wire(root);
  }

  /** Close whatever deferral menu is open — before replacing markup, or on unmount. */
  private _closeDeferMenu(): void {
    this._deferMenus.close();
  }

  /** A completion-blocked task (e.g. a synced problem sensor) can't be marked done
   *  here — its owning integration clears it. Explain why instead of completing.
   *  A scan-locked task is blocked for a different reason, so it says so instead. */
  _notifyBlocked(task: Task): void {
    toast(this, this._blockedReason(task));
  }

  /** Why *task*'s Done action is unavailable, in the words the user needs: a
   *  scan-locked task wants its tag scanned, a source-owned one clears itself. */
  private _blockedReason(task: Task): string {
    if (scanRequired(task)) return t('done.needsScan');
    return task.managed_by?.completion_prompt || t('done.blocked');
  }

  /** A *disabled* `ha-button` wrapped in a clickable span. The native `disabled`
   *  greys the button correctly across HA button versions but swallows clicks, so the
   *  span carries the tap → explanation and the hover tooltip. Every action the panel
   *  greys out rather than hides renders through here, so a dead button always has a
   *  reason attached to it. */
  private _blockedButton(
    classes: string,
    id: string,
    label: string,
    reason: string,
    weight: BtnWeight,
  ): string {
    const cls = [classes, 'hk-blocked-wrap'].filter(Boolean).join(' ');
    return `<span class="${cls}" data-id="${escapeHTML(id)}" role="button" tabindex="0" title="${escapeHTML(reason)}"><ha-button ${btnAttrs(weight)} disabled>${escapeHTML(label)}</ha-button></span>`;
  }

  /** Render a *disabled* Done for a completion-blocked task. *weight* matches
   *  whichever live Done it stands in for: the detail page's primary, or the list
   *  row's tonal one.
   *
   *  Keeps its own `done-blocked-wrap` class: `panel-lists.ts` wires every element
   *  carrying it to `_notifyBlocked`, which is the *Done* reason specifically. A
   *  blocked action of another kind must not borrow it. */
  _blockedDone(wrapClass: string, task: Task, weight: BtnWeight = 'secondary'): string {
    const cls = [wrapClass, 'done-blocked-wrap'].filter(Boolean).join(' ');
    return this._blockedButton(cls, task.id, t('btn.done'), this._blockedReason(task), weight);
  }

  /** Whether *task*'s configuration can be copied into a new task (#279).
   *
   *  A source-owned task (a reconciler wear part, a synced problem sensor) and an
   *  integration-managed one are both authored elsewhere: a copy would be an unowned
   *  lookalike of a row its owner still reconciles.
   *
   *  An auto-created **buy reminder** is the same case, and the copy is worse than a
   *  lookalike. `reconcile_buy_tasks` owns the real one and retires it the moment the
   *  part is restocked; the copy carries no `source.buy`, so nothing ever retires it,
   *  the shopping-list mirror never sees it, and a Profile set to exclude shopping
   *  cannot drop it. It would sit in Overdue as "Buy X (copy)" forever.
   *
   *  A *triggered* task is blocked for a harder reason than ownership. Its payload
   *  carries only descriptive fields — sending a cadence would re-arm a dormant task
   *  — so a copy would reach the backend with no schedule at all and be inferred as a
   *  one-off due today. Guarding on the recurrence type rather than on `managed_by`
   *  keeps that true even for a triggered task an integration pushed without
   *  declaring ownership. */
  _canDuplicate(task: Task): boolean {
    if (task.recurrence_type === 'triggered') return false;
    if (task.managed_by) return false;
    if (isBuyTask(task)) return false;
    return !sourceOwnedTask(task);
  }

  /** Why *task* can't be duplicated, naming the owning integration when there is one
   *  so the answer points somewhere rather than just refusing. */
  private _duplicateBlockedReason(task: Task): string {
    const name = task.managed_by?.display_name;
    return name ? t('duplicate.blockedManaged', { name }) : t('duplicate.blockedSource');
  }

  /** The greyed Duplicate a task Home Keeper doesn't own keeps, instead of silently
   *  missing one. Secondary, matching the live button it stands in for: greying a
   *  *tonal* button reads as "this button is off", where greying bare text just reads
   *  as text. */
  _blockedDuplicate(task: Task): string {
    return this._blockedButton(
      'd-dup-blocked',
      task.id,
      t('btn.duplicate'),
      this._duplicateBlockedReason(task),
      'secondary',
    );
  }

  /** Explain why *task* offers no Duplicate, rather than a button that does nothing. */
  _notifyNoDuplicate(task: Task): void {
    toast(this, this._duplicateBlockedReason(task));
  }
  /** A muted "Clears automatically" caption for a completion-blocked task in the list
   *  card — self-explanatory inline (no hover needed), unlike a dead greyed button. It's
   *  a *status*, not an action, so it carries no button role: the visible label conveys
   *  the gist, `aria-label` gives assistive tech the full reason, `title` shows it on
   *  hover, and a pointer tap still surfaces it as a toast (via `.done-blocked-wrap`). */
  _blockedDoneInline(task: Task): string {
    const reason = task.managed_by?.completion_prompt || t('done.blocked');
    const label = t('done.autoClears');
    return `<span class="hk-auto-clear done-blocked-wrap" data-id="${escapeHTML(task.id)}" title="${escapeHTML(reason)}" aria-label="${escapeHTML(`${label}: ${reason}`)}"><ha-icon icon="mdi:autorenew" class="hk-chip-ic"></ha-icon>${escapeHTML(label)}</span>`;
  }
  /** Switch a task back on.
   *
   *  The only half of the switch the panel offers. A service call is what turns a
   *  task off — `home_keeper.update_task` with `enabled: false`, usually from an
   *  automation that follows a helper — and the panel deliberately has no control
   *  for that direction: a task that disappears from every list on one mis-tap is
   *  worse than one that takes a service call to hide. The way back has to be here,
   *  though, or a wrong service call strands a task with no way to find it again.
   *
   *  The due date is left where it is. A task switched off in October comes back as
   *  late as its stored date says, which is what `home_keeper.set_due_today` is for.
   */
  async _enableTask(task: Task): Promise<void> {
    if (!this._hass) return;
    try {
      await api.updateTask(this._hass, task.id, { enabled: true });
      await this._refresh();
    } catch (err) {
      const msg = String((err as { message?: string })?.message || err);
      toast(this, msg);
      await this._refresh();
    }
  }
  async _delete(task: Task): Promise<void> {
    if (!this._hass) return;
    try {
      await api.deleteTask(this._hass, task.id);
      await this._refresh();
    } catch (err) {
      const msg = String((err as { message?: string })?.message || err);
      toast(this, msg);
      await this._refresh();
    }
  }

  // ── asset form lifecycle ────────────────────────────────────────────────────
  // Every appliance write is admin-only on the backend. The guards below keep a
  // view-only user out of a form or a call that can only fail.
  _openCreateAsset(): void {
    if (this._readOnly()) return;
    this._rememberDrawerOpener();
    this._abortUpload();
    this._setAssetEdit({ open: true, asset: { kind: 'virtual', parts: [] } });
    this._render();
  }
  _openEditAsset(asset: Asset, reveal?: { part: number | 'new' }): void {
    if (this._readOnly()) return;
    this._rememberDrawerOpener();
    // Opens beside the page it was pressed on — the appliance's own page keeps its
    // parts, documents and history in view while the form is up. See `_openEdit` for
    // the cross-view case and the pending-edit dance that survives `_applyLocation`
    // clearing ephemeral forms on a route change.
    const parts = [...(asset.parts || [])];
    // The Parts tab's Edit and Add part land on one part rather than the top of the
    // form: the row is expanded, the Parts section it lives in is forced open, and
    // the next render scrolls to it (a new part also takes the keyboard).
    let openPart: number | undefined;
    if (reveal?.part === 'new') {
      parts.push({ name: '', type: 'consumable' });
      openPart = parts.length - 1;
    } else if (typeof reveal?.part === 'number') {
      openPart = reveal.part;
    }
    const seeded: Partial<Asset> = {
      ...asset,
      parts,
      metadata: (asset.metadata || []).map((m) => ({ ...m })),
    };
    const state: AssetEditState = reveal
      ? {
          asset: seeded,
          openPart,
          revealPart: reveal.part === 'new' ? 'focus' : 'scroll',
          openSections: { parts: true },
        }
      : { asset: seeded };
    if (this._view === 'appliances' && this._editsThisPage('asset', asset.id)) {
      this._abortUpload();
      this._setAssetEdit({ ...state, open: true });
      this._render();
    } else {
      this._pendingAssetEdit = state;
      this._navigate({ view: 'appliances', detail: null });
    }
  }
  _closeAssetForm(): void {
    this._abortUpload();
    this._setAssetEdit({ open: false, asset: null });
    this._render();
  }

  async _submitAssetForm(button?: Element | null): Promise<void> {
    if (!this._hass || !this._assetEdit.asset || this._readOnly()) return;
    // A second press while the first save runs must not create a second appliance.
    await guardWrite(this._assetEdit, () => this._saveAssetForm(), button);
  }

  private async _saveAssetForm(): Promise<void> {
    if (!this._hass || !this._assetEdit.asset) return;
    const a = this._assetEdit.asset;
    if (a.kind === 'virtual' && !String(a.name || '').trim()) {
      setAssetError(this, t('error.nameRequiredAppliance'));
      this._render();
      return;
    }
    if (a.kind === 'existing' && !a.device_id) {
      setAssetError(this, t('error.pickDevice'));
      this._render();
      return;
    }
    const parts = (a.parts || []).filter((p) => p.name && p.name.trim());
    // Drop half-finished metadata rows (no label) so they don't fail validation.
    const metadata = (a.metadata || []).filter((m) => m.label && m.label.trim());
    // For a saved appliance, documents are managed live (their own backend calls), so
    // they're excluded from the batch save — omitting them preserves the server's list
    // (merge_update). A brand-new appliance has no live id yet, so its collected link
    // documents ride along in the create payload (the backend seeds links on create).
    const { documents, ...rest } = a;
    const payload: Partial<Asset> = { ...rest, parts, metadata };
    if (!a.id) payload.documents = (documents || []).filter((d) => d.kind === 'link' && d.url);
    // As in `_saveTaskForm`: an answer for a draft that is no longer open changes nothing.
    const draftId = this._assetDraft.current;
    const isOpenDraft = (): boolean => {
      this._assetDraft = draftStep(this._assetDraft, { type: 'answer', draftId });
      return this._assetDraft.verdict === 'fresh';
    };
    try {
      if (a.id) await api.updateAsset(this._hass, a.id, payload);
      else await api.addAsset(this._hass, payload);
      if (isOpenDraft()) this._closeAssetForm();
      await this._refresh();
    } catch (err) {
      const message = String((err as { message?: string })?.message || err);
      if (!isOpenDraft()) {
        toast(this, message);
        return;
      }
      setAssetError(this, message);
      this._render();
    }
  }

  async _deleteAsset(asset: Asset): Promise<void> {
    if (!this._hass || this._readOnly()) return;
    try {
      await api.deleteAsset(this._hass, asset.id);
    } catch (err) {
      console.error('home-keeper: delete appliance failed', err);
      toast(this, t('error.actionFailed'));
    }
    await this._refresh();
  }

  /** Hide an appliance from the default list without deleting its data;
   *  reversible via {@link _restoreAsset}. */
  async _archiveAsset(asset: Asset): Promise<void> {
    if (!this._hass || this._readOnly()) return;
    try {
      await api.archiveAsset(this._hass, asset.id);
      await this._refresh();
    } catch (err) {
      console.error('home-keeper: archive appliance failed', err);
      toast(this, t('error.actionFailed'));
    }
  }

  async _restoreAsset(asset: Asset): Promise<void> {
    if (!this._hass || this._readOnly()) return;
    try {
      await api.restoreAsset(this._hass, asset.id);
      await this._refresh();
    } catch (err) {
      console.error('home-keeper: restore appliance failed', err);
      toast(this, t('error.actionFailed'));
    }
  }

  /**
   * Build the appliance report server-side and save it as a CSV.
   *
   * The *report*, not the backup: `_exportData` below already writes every field
   * this reads. What the CSV adds is the arithmetic (each appliance's spares
   * value, and the totals) and a shape a spreadsheet opens — which is what an
   * insurance claim asks for.
   */
  async _exportApplianceReport(): Promise<void> {
    if (!this._hass) return;
    try {
      const { csv } = await api.exportApplianceReport(this._hass);
      const stamp = new Date().toISOString().slice(0, 10);
      this._downloadFile(
        `home-keeper-appliance-report-${stamp}.csv`,
        csv,
        'text/csv',
      );
    } catch (err) {
      console.error('home-keeper: appliance report export failed', err);
      toast(this, t('error.exportFailed'));
    }
  }

  /**
   * Save the checked sources as one YAML file.
   *
   * The same document `_runImport` reads, so this file is also the worked example of
   * the format — which is what makes "show an assistant your export and ask for
   * twelve more like it" a complete instruction. Its first line names the published
   * JSON Schema, so an editor checks it as you edit it.
   */
  async _exportData(): Promise<void> {
    if (!this._hass || this._transfer.exporting) return;
    const sources = exportSources(this._companions);
    const include = exportInclude(sources, this._transfer.picked, 'yaml');
    if (!include) return;
    this._transfer.exporting = true;
    this._transfer.exported = '';
    this._render();
    try {
      const result = await api.exportData(this._hass, include);
      const stamp = new Date().toISOString().slice(0, 10);
      this._downloadFile(`home-keeper-${stamp}.yaml`, result.yaml, 'application/yaml');
      const doc = (result.document ?? {}) as unknown as Record<string, unknown>;
      this._transfer.exported = exportedLine(
        exportedSources(sources, include, doc),
        missingCompanions(sources, include, doc),
      );
    } catch (err) {
      console.error('home-keeper: data export failed', err);
      toast(this, t('error.exportFailed'));
    } finally {
      this._transfer.exporting = false;
      this._renderLate();
    }
  }

  /**
   * Save the checked sources as a bundle: the data, the uploaded files, and the
   * settings if that row is checked. The bundle comes over HTTP, because it is
   * binary and can be larger than a websocket message.
   */
  async _exportBundle(): Promise<void> {
    if (!this._hass || this._transfer.exporting) return;
    const sources = exportSources(this._companions);
    const include = exportInclude(sources, this._transfer.picked, 'bundle');
    if (!include) return;
    this._transfer.exporting = true;
    this._transfer.exported = '';
    this._render();
    try {
      const stamp = new Date().toISOString().slice(0, 10);
      const { blob, filename } = await api.exportBundle(
        this._hass,
        include,
        `home-keeper-${stamp}.zip`,
      );
      this._downloadBlob(filename, blob);
      this._transfer.exported = exportedLine(exportedSources(sources, include, null), []);
    } catch (err) {
      console.error('home-keeper: bundle export failed', err);
      // The export view answers a refusal with a message in the user's language.
      // Show it, as the import does. Any other failure gets the generic text.
      const failure = err as { serverMessage?: boolean; message?: string } | null;
      toast(this, failure?.serverMessage ? String(failure.message) : t('error.exportFailed'));
    } finally {
      this._transfer.exporting = false;
      this._renderLate();
    }
  }

  /** Check the document and show what an import would do, writing nothing. */
  async _previewImport(): Promise<void> {
    await this._transferCall(true);
  }

  /** Apply the document the preview approved. */
  async _runImport(): Promise<void> {
    await this._transferCall(false);
    const report = this._transfer.report;
    // A partial import also wrote data, so it also needs the new lists.
    if (report && !report.dry_run && (report.ok || report.partial === true)) {
      // An import rewrites tasks and appliances wholesale, so re-read rather than
      // patching: the panel's copy of both lists is now the stale one. `_reload` is
      // the right door because the import triggers a config-entry reload on its way
      // out, and `_reload` already knows to wait that out rather than treating the
      // `not_loaded` error as an answer.
      await this._reload();
      this._renderLate();
    }
  }

  /**
   * Preview and import are one call with `dryRun` flipped, so the preview cannot
   * describe anything but what the import will actually do.
   *
   * A chosen bundle, or a YAML file over the websocket limit, goes to the upload view
   * (`_transfer.file`). The text box goes over the websocket.
   */
  private async _transferCall(dryRun: boolean): Promise<void> {
    if (!this._hass || this._transfer.busy) return;
    const state = this._transfer;
    state.error = '';
    // Refuse an oversized document here rather than sending it. Home Assistant does
    // not raise on a frame past aiohttp's 4 MiB default — it closes the connection
    // ("Decompressed message exceeds size limit"), so the panel loses its link to
    // Home Assistant and the only thing left to show is a generic failure. Pressing
    // the button again drops the connection again. A larger file goes in through the
    // file picker, which sends it to the upload view.
    if (!state.file && !importFitsWebsocket(state.text)) {
      state.report = null;
      state.error = t('transfer.tooLarge', {
        mb: MAX_IMPORT_WS_BYTES / (1024 * 1024),
        // The upload's ceiling, which is the larger one the message points at.
        max: MAX_IMPORT_BYTES / (1024 * 1024),
      });
      this._render();
      return;
    }
    state.busy = true;
    this._render();
    const opts = { dryRun, includeSettings: state.hasSettings && state.includeSettings };
    try {
      // The pasted text goes over as text. The backend reads it, so there is one
      // parser rather than a second one here that could accept a slightly different
      // dialect — and a syntax error comes back as an ordinary problem row naming the
      // line and column, which a parse in the browser could not have told us.
      state.report = state.file
        ? await api.importUpload(this._hass, state.file, opts)
        : await api.importData(this._hass, state.text, opts);
      // Only a bundle offers its settings. Once a preview shows settings, the offer
      // stays for this file, also while the box is off and the report has no counts.
      if (state.file && isBundleFile(state.file) && reportHasSettings(state.report)) {
        state.hasSettings = true;
      }
    } catch (err) {
      console.error('home-keeper: import failed', err);
      state.report = null;
      // The upload view answers a refusal (too large, not a bundle) with a message in
      // the user's language. Show it. Any other failure gets the generic text.
      const failure = err as { serverMessage?: boolean; message?: string } | null;
      state.error = failure?.serverMessage ? String(failure.message) : t('error.actionFailed');
    } finally {
      state.busy = false;
      this._renderLate();
    }
  }

  /** Coalesce rapid calls under *key*, running only the trailing one after *ms*. */
  _debounce(key: string, fn: () => void, ms = 600): void {
    this._cancelDebounce(key);
    const run = (): void => {
      this._cancelDebounce(key);
      fn();
    };
    this._persistTimers[key] = { timer: setTimeout(run, ms), run };
  }

  /** Drop the pending call under *key*, if one is armed. */
  _cancelDebounce(key: string): void {
    const prev = this._persistTimers[key];
    if (prev) clearTimeout(prev.timer);
    delete this._persistTimers[key];
  }

  /** Run every pending call now: the user leaves the page, so a timer can not wait. */
  private _flushDebounced(): void {
    for (const pending of Object.values(this._persistTimers)) pending.run();
  }

  /** Trigger a client-side file download (no server round-trip for the blob). */
  private _downloadFile(filename: string, contents: string, mime: string): void {
    this._downloadBlob(filename, new Blob([contents], { type: `${mime};charset=utf-8` }));
  }

  /** Save *blob* as *filename* through a temporary object URL. */
  private _downloadBlob(filename: string, blob: Blob): void {
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = filename;
    a.style.display = 'none';
    document.body.appendChild(a);
    a.click();
    a.remove();
    // Defer revoke a tick so the download isn't cancelled in browsers that read the
    // blob URL asynchronously after click().
    setTimeout(() => URL.revokeObjectURL(url), 0);
  }

  /**
   * Keep trying to register HA's lazy `<ha-markdown>` until it sticks. Then change the
   * notes on the page from the escaped-text fallback to real Markdown, in place.
   *
   * Home Assistant 2027.1 has `window.loadCardHelpers` on each page. Before that, a cold
   * deep-link to `/home-keeper` has it only after the user visited a dashboard, so each
   * full render tries again. That is a cheap no-op while the helper is missing.
   */
  private _ensureMarkdown(): void {
    if (markdownReady()) return;
    // A render here would remove what the user did while the chunk loaded: a form, the
    // focus, an import preview. So only the notes on the page change. A live preview
    // checks `markdownReady()` each time it paints.
    void ensureMarkdown().then(() => upgradeMarkdown(this.shadowRoot));
  }

  /** Whether the side drawer holds a form right now. Narrower than `_busy`:
   *  the note editor and the completion dialogs are their own surfaces, and neither
   *  belongs in — or should dim the list behind — the drawer. Mirrors the condition
   *  `_hydrate` uses to decide which form to mount into the drawer host. */
  private _drawerOpen(): boolean {
    return (
      (this._view === 'tasks' && this._isOpen('taskForm')) ||
      (this._view === 'appliances' && this._isOpen('assetForm'))
    );
  }

  /** The open drawer's *session*, as one comparable key — or null when closed.
   *  Keyed by the edit-state object itself: every open builds a new one, and nothing
   *  replaces it while the form is up (the form's handlers write into it, or swap
   *  the draft *inside* it — `mergeAsset` replaces `_assetEdit.asset` on every
   *  keystroke, which is why the draft is not the key). */
  private get _drawerSubject(): object | null {
    if (this._view === 'tasks' && this._isOpen('taskForm')) return this._edit;
    if (this._view === 'appliances' && this._isOpen('assetForm')) return this._assetEdit;
    return null;
  }
  // The session the last render drew the drawer for, so the next one can tell "the
  // same form, rebuilt" from "a different form" when deciding to keep the scroll.
  private _renderedDrawerSubject: object | null = null;
  /** The markup around the list at the last full render, and whether an overlay stood over it. */
  private _renderedShell = '';
  private _renderedOverlay = false;

  // ── rendering ───────────────────────────────────────────────────────────────
  _render(): void {
    // A detached panel does not render. An async path that ends after unmount (a
    // refresh, an upload, `_init`) would otherwise rebuild the detached tree and bind
    // again the listeners and the re-sign timer that unmount took off (F01-6).
    // `connectedCallback` renders again when the panel is attached again.
    if (!this.shadowRoot || !this.isConnected) return;
    this._renderWaits = false;
    // The open deferral menu points at markup this render may replace, and holds
    // document-level dismiss handlers, so it comes down before the rebuild.
    this._closeDeferMenu();
    const drawerSubject = this._drawerSubject;
    const onTasks = this._view === 'tasks';
    // The plain task list keeps its rows through a render (`panel-list-patch`).
    const listModel = this._loaded && onTasks && !this._detail ? taskListModel(this) : null;
    const existing = this.shadowRoot.getElementById('hk-list');
    const keptList = listModel && existing && isPatchedList(existing) ? existing : null;

    let inner: string;
    if (!this._loaded && this._loadError) {
      // A transient WS failure at startup used to leave the panel spinning forever
      // (only the very first `set hass` retried). Show a retry instead.
      inner = `<div class="hk-loading"><ha-alert alert-type="error">${escapeHTML(
        t('error.loadFailed'),
      )}</ha-alert><ha-button id="hk-retry" ${btnAttrs('primary')}>${escapeHTML(
        t('btn.retry'),
      )}</ha-button></div>`;
    } else if (!this._loaded) {
      inner = `<div class="hk-loading"><ha-spinner size="large"></ha-spinner></div>`;
    } else if (this._detail?.kind === 'asset') {
      // An appliance is read next to the list it came from: the master pane stays,
      // the detail fills the rest, and the top tabs stay reachable. Below the
      // breakpoint the pane steps aside and the back button carries the return trip.
      // Back lives above both columns, not inside the master pane: the pane is hidden
      // on a narrow screen, and that is exactly where Back is the only way out.
      // The controls row filters the master pane, so it is marked as belonging to it:
      // where the pane steps aside, a row of controls for a list nobody can see is
      // just chrome in front of the appliance you asked for.
      inner = `
        ${this._tabs()}
        <div class="hk-detailbar">
          <ha-button id="back-btn" ${btnAttrs('tertiary')}>‹ ${escapeHTML(t('btn.back'))}</ha-button>
        </div>
        <div class="hk-master-controls">${controls(this)}</div>
        <div class="hk-master-detail">
          <div class="hk-master">
            <div id="hk-list">${assetsList(this)}</div>
          </div>
          <div class="hk-detail-pane">${detailView(this)}</div>
        </div>`;
    } else if (this._detail) {
      inner = `
        <div class="hk-detailbar">
          <ha-button id="back-btn" ${btnAttrs('tertiary')}>‹ ${escapeHTML(t('btn.back'))}</ha-button>
        </div>
        ${detailView(this)}`;
    } else if (this._view === 'tab' && currentTab(this)) {
      // A companion tab: the tab bar, and the area that `mountTab` fills in `_hydrate`.
      inner = `
        ${this._tabs()}
        ${tabArea()}`;
    } else if (this._view === 'tab') {
      // The tab list has not loaded, or the redirect to the task list is on its way.
      inner = `<div class="hk-loading"><ha-spinner size="large"></ha-spinner></div>`;
    } else if (this._view === 'settings' && this._readOnly()) {
      // Every setting is admin-only, so a view-only user gets 1 card that says so in
      // place of the sections. `wireSettings` builds nothing without the hosts.
      inner = `
        ${this._tabs()}
        <ha-card class="hk-form-card hk-admin-only"><div class="hk-form-inner">
          <div class="hk-form-title"><ha-icon icon="mdi:lock" class="hk-admin-only-ic"></ha-icon>${escapeHTML(
            t('settings.adminOnly.title'),
          )}</div>
          <div class="hk-settings-intro">${escapeHTML(t('settings.adminOnly.body'))}</div>
          <div class="hk-settings-intro">${escapeHTML(t('settings.adminOnly.ask'))}</div>
        </div></ha-card>`;
    } else if (this._view === 'settings') {
      // Three things, all rendered at every width, with CSS choosing between them: an
      // anchor rail naming every section and what it is set to, a section index for a
      // screen with no room for the rail, and the sections themselves. Which section
      // the URL names is on the layout as `data-section`, so the phone rules can show
      // the index or one section without any JS knowing the viewport size. The four
      // host ids are unchanged — only where they sit on the page moved.
      inner = `
        ${this._tabs()}
        <div class="hk-settings-layout"${
          this._settingsSection
            ? ` data-section="${escapeHTML(this._settingsSection)}"`
            : ''
        }>
          ${settingsRail(this)}
          ${settingsIndex(this)}
          <div class="hk-settings-col">
            ${settingsBackbar(this)}
            <div id="hk-settings-host"></div>
            <div id="hk-profiles-host"></div>
            <div id="hk-notifications-host"></div>
            <div id="hk-companions-host"></div>
            <div id="hk-transfer-host"></div>
          </div>
        </div>`;
    } else {
      // Add / Export now live at the end of the controls row (one primary action per
      // surface), so the old full-width action bar above the list is gone.
      inner = `
        ${this._tabs()}
        ${controls(this)}
        <div id="hk-list">${listModel ? '' : onTasks ? tasksList(this) : assetsList(this)}</div>`;
    }

    // Editing happens in a side drawer beside the list rather than in a card above
    // it: the list keeps its place, and the row being edited stays on screen. The
    // drawer is a sibling of the content column, so it is laid out by the shell's
    // flex row instead of overlaying the page.
    const drawerOpen = this._drawerOpen();
    // The spend sheet sits outside `.hk-wrap`, so the page under it can go inert.
    const sheet = this._loaded && onTasks && !this._detail ? spendSheet(this) : '';
    // A sheet with no spend to show is not on screen, so it does not keep the panel busy.
    if (!sheet) this._closeOverlay('spendSheet', false);
    const html = `
      <style>${STYLES}</style>
      <div class="hk-toolbar">
        <span id="menu-host"></span>
        <div class="hk-toolbar-title">${escapeHTML(t('app.title'))}</div>
      </div>
      <div class="hk-shell${drawerOpen ? ' hk-shell-drawer' : ''}">
        <div class="hk-wrap" data-view="${escapeHTML(this._view)}"${
          this._detail ? ` data-detail="${escapeHTML(this._detail.kind)}"` : ''
        }>
          ${inner}
          <div class="ver">v${escapeHTML(PANEL_VERSION)}</div>
        </div>
        <aside class="hk-drawer"${
          drawerOpen
            ? ` data-open role="dialog" aria-modal="true" tabindex="-1" aria-label="${escapeHTML(t('btn.edit'))}"`
            : ''
        }>
          <div id="hk-form-host" class="hk-drawer-sticky"></div>
        </aside>
      </div>
      ${this._loaded ? this._bottomTabs() : ''}
      ${sheet}
      <div id="hk-dialog-host"></div>
    `;
    // Nothing but the tasks changed: the markup around the list is the same, no form or
    // dialog stands over it, and none did at the last render. Then only the list and the
    // counts on the scope pills need to change, and the rest of the page stays as it is.
    // That page holds the list, and a list that moves to a new page is laid out again.
    const overlay = this._busy();
    const shellKey = shellMarkup(html);
    if (
      listModel &&
      keptList?.isConnected &&
      !overlay &&
      !this._renderedOverlay &&
      shellKey === this._renderedShell &&
      this._applyQuery(listModel)
    ) {
      void this._signFiles();
      this._flushOverlayFocus();
      return;
    }
    this._renderedShell = shellKey;
    this._renderedOverlay = overlay;

    // Whatever had focus is about to be destroyed; note it so `_restoreFocus` can put
    // the keyboard back on the same control in the rebuilt tree.
    const focused = this._focusKey();
    const caret = caretOf(this.shadowRoot.activeElement);
    this._ensureMarkdown();
    this._liveHassEls = [];
    // Everything below is rebuilt from scratch, so every preview on screen is about to
    // be detached — cancel its pending debounce rather than leaking a timer.
    this._disposeAllPreviews();
    // The drawer's scroller is rebuilt with everything else, at scrollTop 0. A render
    // the drawer asked for itself — Add part, Remove part, an upload landing — used to
    // throw the reader to the top of a form they were halfway down; the position is
    // put back below, before anything paints.
    // `_drawerSubject` is read *after* the state that opened this render has been
    // set, so a drawer that swaps to another object (Edit on a second row while one
    // is open) starts that form at its top rather than wherever the last one was.
    const drawerScroll =
      this.shadowRoot.querySelector<HTMLElement>('.hk-drawer-sticky')?.scrollTop ?? 0;
    // The board is a string, so a new tree has a new board at scrollLeft 0. Opening the
    // action sheet from a card in a far column used to throw the reader back to the
    // first column. The position is put back below, before anything paints.
    const boardScroll = this.shadowRoot.querySelector<HTMLElement>('.hk-board')?.scrollLeft ?? 0;
    // The appliance pane is a string too. A press on a row navigates, and the new pane
    // started at the top, so the reader had to scroll down again after each press.
    const masterScroll = this.shadowRoot.querySelector<HTMLElement>('.hk-master')?.scrollTop ?? 0;
    // The old list leaves the tree first, so that replacing the tree does not free its
    // rows. It goes back in when the new tree stands.
    keptList?.remove();
    this.shadowRoot.innerHTML = html;
    this._hydrate();
    if (listModel) this._mountTaskList(listModel, keptList);
    if (drawerScroll && drawerSubject && drawerSubject === this._renderedDrawerSubject) {
      const scroller = this.shadowRoot.querySelector<HTMLElement>('.hk-drawer-sticky');
      if (scroller) scroller.scrollTop = drawerScroll;
    }
    if (boardScroll) {
      const board = this.shadowRoot.querySelector<HTMLElement>('.hk-board');
      if (board) board.scrollLeft = boardScroll;
    }
    restoreMasterScroll(this.shadowRoot, masterScroll);
    this._renderedDrawerSubject = drawerSubject;
    // An overlay that closed gives the keyboard back to its opener. Else the keyboard
    // goes back to the control that had it before the render.
    this._restoreFocus(this._takeOverlayFocus() ?? focused);
    restoreCaret(this.shadowRoot.activeElement, caret);
    this._syncDrawerModality();
    this._syncSpendSheet();
    // After the modality sync: an element that is still inert cannot take focus.
    if (this._focusStartNext) {
      this._focusStartNext = false;
      this._focusPageStart();
    }
    this._observeBar();
  }

  /**
   * Fill the empty `#hk-list` of a new tree. It takes the old list back when there is
   * one, and patches it. The patch wires the rows that are new, so `_hydrate` has left
   * this list alone. Without an old list, or if the patch declines, the list is drawn
   * from a string and wired like the rest.
   */
  private _mountTaskList(
    model: NonNullable<ReturnType<typeof taskListModel>>,
    kept: HTMLElement | null,
  ): void {
    const root = this.shadowRoot;
    let list = root?.getElementById('hk-list');
    if (!root || !list) return;
    if (kept && adoptPatchedList(kept, list)) list = kept;
    if (patchTasksList(this, list, model)) return;
    suspendPatchedList(list);
    list.innerHTML = tasksList(this);
    wireLists(this, list);
    wireDetailOpeners(this, list);
    wireDeviceChips(this, list);
    wirePartChips(this, list);
  }

  /**
   * Keep the spend sheet modal while it is open: the page under it is inert, Escape
   * closes it, and the keyboard lands in it on the way in.
   *
   * Runs after `_syncDrawerModality`, which takes `inert` off when no drawer is open.
   * This pass only adds it, so the 2 cannot undo each other.
   */
  private _syncSpendSheet(): void {
    const root = this.shadowRoot;
    if (!root) return;
    const sheet = root.querySelector<HTMLElement>('.hk-spend-sheet');
    if (!sheet) {
      if (this._spendOnKey) document.removeEventListener('keydown', this._spendOnKey);
      this._spendOnKey = null;
      return;
    }
    for (const el of root.querySelectorAll('.hk-wrap, .hk-bottombar')) el.setAttribute('inert', '');
    if (!this._spendOnKey) {
      this._spendOnKey = (e: KeyboardEvent): void => {
        // Only the overlay on top takes Escape, so 1 press closes 1 overlay.
        if (e.key !== 'Escape' || !this._onTop('spendSheet')) return;
        e.stopPropagation();
        e.stopImmediatePropagation();
        this._closeSpendSheet();
      };
      document.addEventListener('keydown', this._spendOnKey);
    }
    if (!sheet.contains(root.activeElement)) this._focus(sheet);
  }

  /**
   * Watch the sentinel above the task list bar. When it leaves the top of the screen,
   * the bar is pinned: `data-stuck` goes on the bar for the stylesheet, and the
   * Filters button scrolls back to the controls instead of folding them.
   *
   * Set on the element in place, with no render, so a scroll never rebuilds the list.
   * The observer is made again after each render, because the sentinel is new.
   */
  private _observeBar(): void {
    this._barObserver?.disconnect();
    this._barObserver = null;
    const root = this.shadowRoot;
    const sentinel = root?.querySelector<HTMLElement>('.hk-listbar-sentinel');
    if (!root || !sentinel || typeof IntersectionObserver !== 'function') {
      this._barStuck = false;
      return;
    }
    this._barObserver = new IntersectionObserver((entries) => {
      const entry = entries[entries.length - 1];
      if (!entry) return;
      // Out of view above the top edge. Below the bottom edge is not pinned.
      const top = entry.rootBounds?.top ?? 0;
      const stuck = !entry.isIntersecting && entry.boundingClientRect.top < top;
      if (stuck === this._barStuck) return;
      this._barStuck = stuck;
      root.querySelector('.hk-listbar')?.toggleAttribute('data-stuck', stuck);
    });
    this._barObserver.observe(sentinel);
  }

  /**
   * Identify the focused control well enough to find its replacement after a render.
   *
   * `_render()` replaces the whole shadow tree, so the element the user was on stops
   * existing and focus falls to `<body>`. For a mouse that is invisible; for a keyboard
   * it means every filter click, every sub-tab and every rail entry throws you back to
   * the top of the document. These controls all already carry a stable data attribute,
   * which is enough to find the same control in the new tree.
   */
  private _focusKey(): string | null {
    return this._keyOf(this.shadowRoot?.activeElement as HTMLElement | null);
  }

  /** The `_focusKey` selector of *el*. */
  private _keyOf(el: HTMLElement | null): string | null {
    if (!el) return null;
    // A spend total is drawn twice, in the strip above the list and in the sheet, so
    // the key names which of the 2 the keyboard was on.
    const spend = el.getAttribute('data-spend');
    if (spend !== null) {
      const where = el.closest('.hk-spend-sheet') ? '.hk-spend-sheet' : '#hk-list';
      return `${where} [data-spend="${CSS.escape(spend)}"]`;
    }
    const step = el.getAttribute('data-step-check');
    if (step !== null) return `[data-step-check="${CSS.escape(step)}"]`;
    for (const attr of ['data-seg-val', 'data-seg-select', 'data-section', 'data-rail', 'data-tab']) {
      const v = el.getAttribute(attr);
      // Two segments can share a value ("active" appears in more than one), so the
      // key carries the group as well as the option.
      if (v !== null) {
        const group = el.closest('[data-seg]')?.getAttribute('data-seg') ?? '';
        return `[${attr}="${CSS.escape(v)}"]${group ? `:is([data-seg="${CSS.escape(group)}"] *)` : ''}`;
      }
    }
    return el.id ? `#${CSS.escape(el.id)}` : null;
  }

  /**
   * Give the keyboard to the start of the new page: its Back button, else the tab of
   * the open view. The bottom bar shows on a phone, the top tabs on a wider screen, and
   * a hidden control cannot take focus. So the first control that takes it wins. If
   * none does yet, the first one gets it on the next frame, when it has upgraded.
   */
  private _focusPageStart(): void {
    const root = this.shadowRoot;
    if (!root) return;
    const tabs = PAGE_START.map((sel) => root.querySelector<HTMLElement>(sel)).filter(
      (el): el is HTMLElement => el !== null,
    );
    for (const el of tabs) {
      try {
        el.focus({ preventScroll: true });
      } catch {
        continue;
      }
      if (root.activeElement === el) return;
    }
    this._focus(tabs[0] ?? null);
  }

  private _restoreFocus(key: string | null): void {
    if (!key) return;
    this._focus(this.shadowRoot?.querySelector<HTMLElement>(key) ?? null);
  }

  /**
   * Focus an element without letting it take the render down with it.
   *
   * A Home Assistant custom element is focused through its own `focus()`, which
   * dereferences its shadow root — and immediately after an `innerHTML` assignment
   * that root may not exist yet, so it throws. Unguarded, that propagated out of
   * `_render()` and every step after the focus call was skipped.
   *
   * Swallowing it is not enough on its own, though: an `ha-button` mounted by the
   * render we are standing in is *always* still upgrading, so the throw was the
   * normal path and the keyboard was dropped on `<body>` every time. Try again on
   * the next frame, by which time the element has its shadow root — and only while
   * nothing else has claimed focus in the meantime, so a deferred restore can never
   * steal the caret from wherever the reader has since moved.
   */
  _focus(el: HTMLElement | null): void {
    if (!el || typeof el.focus !== 'function') return;
    try {
      el.focus({ preventScroll: true });
      if (this.shadowRoot?.activeElement !== el) this._focusNextFrame(el);
    } catch {
      // Not ready to take focus yet; the retry below is the one that lands, and
      // leaving focus where it is beats aborting the render.
      this._focusNextFrame(el);
    }
  }

  /**
   * The second attempt at a focus the render was too early for.
   *
   * Bails when the element has left the tree (another render replaced it) or when
   * focus is no longer sitting on `<body>` — by then the reader, or a component
   * finishing its own upgrade, has put the caret somewhere deliberate and moving it
   * would be the more surprising of the two failures.
   */
  private _focusNextFrame(el: HTMLElement): void {
    const raf = typeof requestAnimationFrame === 'function' ? requestAnimationFrame : null;
    if (!raf) return;
    raf(() => {
      if (!el.isConnected) return;
      const active = this.shadowRoot?.activeElement;
      if (active && active !== el) return;
      try {
        el.focus({ preventScroll: true });
      } catch {
        // Still not ready. Two frames is where this stops being worth chasing.
      }
    });
  }

  // Escape closes the sheet; held at document level because the sheet is fixed and a
  // keydown inside it would not otherwise reach us once focus is on a form field.
  _drawerOnKey: ((e: KeyboardEvent) => void) | null = null;
  private _sheetQuery: MediaQueryList | null = null;
  // The `change` handler bound to `_sheetQuery`, held so unmounting can remove it.
  private _sheetOnChange: (() => void) | null = null;

  /**
   * Keep the drawer's *modality* — not its layout — in step with what it currently is.
   *
   * Beside the list it is a panel: the list stays live in every modality, exactly as it
   * was when the form rendered inline above it. Covering the list it is a sheet, and a
   * sheet that leaves 30 tabbable controls underneath an opaque overlay is a trap: the
   * keyboard walks a list nobody can see and Enter discards the open form.
   *
   * `inert` is an attribute, not a style, so this is the one place that reads the
   * viewport — and it reads it for modality, not for layout. `_render()` stays
   * viewport-agnostic; the media query below simply says which thing the drawer is.
   */
  _syncDrawerModality(): void {
    const root = this.shadowRoot;
    if (!root) return;
    const drawer = root.querySelector<HTMLElement>('.hk-drawer[data-open]');
    const wrap = root.querySelector<HTMLElement>('.hk-wrap');
    if (!this._sheetQuery && typeof window.matchMedia === 'function') {
      this._sheetQuery = window.matchMedia('(max-width: 1150px)');
      // Held as a field so `disconnectedCallback` can take it off again: the listener
      // closes over `this`, so leaving it attached to a live MediaQueryList keeps a
      // detached panel (and its whole shadow tree) reachable for as long as the tab
      // lives, and re-renders it on every resize across the threshold.
      this._sheetOnChange = (): void => this._syncDrawerModality();
      this._sheetQuery.addEventListener?.('change', this._sheetOnChange);
    }
    const isSheet = !!this._sheetQuery?.matches;
    // The bottom tab bar is a sibling of `.hk-wrap`, not a child, so making the wrap
    // inert left it live under an `aria-modal="true"` sheet — the one thing still
    // tappable behind the overlay, and a tap on it silently discarded the open form.
    // A modal that leaves a navigation control reachable is not one.
    const bar = root.querySelector<HTMLElement>('.hk-bottombar');
    for (const el of [wrap, bar]) {
      if (!el) continue;
      if (drawer && isSheet) el.setAttribute('inert', '');
      else el.removeAttribute('inert');
    }
    if (drawer) {
      if (!this._drawerOnKey) {
        this._drawerOnKey = (e: KeyboardEvent): void => {
          const form = this._onTop('taskForm') || this._onTop('assetForm');
          if (e.key === 'Escape' && form && this.shadowRoot?.querySelector('.hk-drawer[data-open]')) {
            e.stopPropagation();
            e.stopImmediatePropagation();
            // Close only the one that is open. Closing both ran two renders back to
            // back, and the second replaced the tree the first had just handed the
            // keyboard back to — so Escape, alone among the three ways out, left
            // focus on `<body>`.
            if (this._isOpen('taskForm')) this._closeForm();
            else if (this._isOpen('assetForm')) this._closeAssetForm();
          }
        };
        document.addEventListener('keydown', this._drawerOnKey);
      }
      // Land inside the drawer rather than leaving focus on a control the render just
      // destroyed — but only on the way in, so a re-render mid-edit does not yank the
      // caret out of the field being typed into.
      if (!drawer.contains(root.activeElement)) {
        // The dialog itself, not its first control: a Home Assistant custom element
        // may not be upgraded yet (and its focus() throws when it is not), while
        // focusing the container is what makes a screen reader read the dialog's
        // label before its contents.
        this._focus(drawer);
      }
    } else if (this._drawerOnKey) {
      // The keyboard goes back to the opener through the overlay state.
      document.removeEventListener('keydown', this._drawerOnKey);
      this._drawerOnKey = null;
    }
  }

  /**
   * A selector that finds *this* control again in the tree that a later render builds.
   *
   * A selector, not the element: a render replaces the whole shadow tree, so the
   * element that opened an overlay is gone when the overlay closes. In order: an id
   * (`#add-btn`), a detail page action (`.d-edit`), a control with the `data-id` of its
   * task (`.hk-press[data-id="A"]`), a control inside the element with that `data-id`
   * (the caret of a split button), the keys of `_focusKey`, and last a mark that this
   * puts on the control. Null with no control.
   */
  private _openerKeyFor(el: HTMLElement | null): string | null {
    if (!el || el === (this as HTMLElement)) return null;
    if (el.id) return `#${CSS.escape(el.id)}`;
    const classes = Array.from(el.classList);
    const action = classes.find((c) => c.startsWith('d-'));
    if (action) return `.${CSS.escape(action)}`;
    const cls = classes.find((c) => c.startsWith('hk-'));
    const own = el.getAttribute('data-id');
    if (cls && own !== null) return `.${CSS.escape(cls)}[data-id="${CSS.escape(own)}"]`;
    const holder = el.parentElement?.closest<HTMLElement>('[data-id]');
    const id = holder?.getAttribute('data-id');
    if (cls && holder && id != null) {
      const at = Array.from(holder.classList).find((c) => c.startsWith('hk-'));
      const scope = at ? `.${CSS.escape(at)}` : '';
      return `${scope}[data-id="${CSS.escape(id)}"] .${CSS.escape(cls)}`;
    }
    const key = this._keyOf(el);
    if (key || !this.shadowRoot?.contains(el)) return key;
    // A control with no stable key gets a mark. The mark finds it while no render
    // replaced it, for example in a form under a confirmation.
    el.setAttribute('data-hk-opener', String(++this._openerSeq));
    return `[data-hk-opener="${this._openerSeq}"]`;
  }
  private _openerSeq = 0;

  /**
   * Make sure that the next drawer form that opens takes the control that has the
   * keyboard now as its opener. An Edit on a second row, while a form is open,
   * replaces the form, and the keyboard goes back to that second row when it closes.
   */
  private _rememberDrawerOpener(): void {
    for (const kind of ['taskForm', 'assetForm'] as const) {
      if (!this._isOpen(kind)) continue;
      this._overlay = overlayStep(this._overlay, { type: 'close', kind });
      this._overlay = overlayStep(this._overlay, { type: 'focused' });
    }
  }

  /** The top tab bar (Tasks / Appliances / Settings), with the active tab marked. */
  private _tabs(): string {
    const v = this._view;
    return `
      <ha-tab-group>
        <ha-tab-group-tab id="tab-tasks" panel="tasks" ${v === 'tasks' ? 'active' : ''}>${escapeHTML(t('tab.tasks'))}</ha-tab-group-tab>
        <ha-tab-group-tab id="tab-appliances" panel="appliances" ${v === 'appliances' ? 'active' : ''}>${escapeHTML(t('tab.appliances'))}</ha-tab-group-tab>
        ${companionTopTabs(this)}
        <ha-tab-group-tab id="tab-settings" panel="settings" ${v === 'settings' ? 'active' : ''}>${escapeHTML(t('tab.settings'))}</ha-tab-group-tab>
      </ha-tab-group>`;
  }

  /**
   * The phone-width tab bar, pinned to the bottom of the viewport where a thumb can
   * reach it. Rendered alongside `ha-tab-group` rather than replacing it: that
   * component is Shoelace-based, so turning it into a bottom bar would mean styling
   * a shadow root we don't own. Exactly one of the two is visible at any width (see
   * the tab-bar rules in STYLES), and both drive the same `switchView`.
   *
   * Its ids are `mtab-*`, not `tab-*`: two elements cannot share an id, and the
   * desktop tabs' ids are what deep links and the test suite navigate by.
   */
  private _bottomTabs(): string {
    const v = this._view;
    const tab = (view: PanelView, id: string, label: string): string =>
      `<button class="hk-bottomtab${v === view ? ' active' : ''}" id="${id}" data-view="${view}"
         ${v === view ? 'aria-current="page"' : ''}><span class="hk-bottomtab-mark"></span>${escapeHTML(label)}</button>`;
    return `
      <nav class="hk-bottombar" aria-label="${escapeHTML(t('app.title'))}">
        ${tab('tasks', 'mtab-tasks', t('tab.tasks'))}
        ${tab('appliances', 'mtab-appliances', t('tab.appliances'))}
        ${companionBottomTabs(this)}
        ${tab('settings', 'mtab-settings', t('tab.settings'))}
      </nav>`;
  }

  /** Appliance notes — always present (even when empty) so the Edit affordance is
   *  discoverable, matching the task detail page. */
  _assetNotesSection(asset: Asset): string {
    // An appliance note is an appliance write, which is admin-only.
    return this._notesSection({ kind: 'asset', id: asset.id }, asset.notes || '', !this._readOnly());
  }

  // ── hydration: build/configure live HA components ───────────────────────────
  private _hydrate(): void {
    const root = this.shadowRoot;
    if (!root) return;

    // `markdownBlock` carries its text in `data-md`; `content` is a property, so it
    // has to be assigned after the markup lands in the DOM.
    wireMarkdown(root);

    // Mint/refresh the signed URLs for any uploaded file this render put on screen and
    // fill them into their anchors. Async, but it lands within a round-trip — long
    // before a user can reach for a link — and the anchors carry a JS fallback until
    // it does.
    void this._signFiles();

    // The completion-details dialog overlays any view, so build it first.
    const dialogHost = root.getElementById('hk-dialog-host');
    const dialogs: [OverlayKind, (p: PanelHost, host: HTMLElement) => void][] = [
      ['completion', renderCompletionDialog],
      ['moveCompletion', renderMoveCompletionDialog],
      ['snooze', renderSnooze],
      ['skip', renderSkip],
      ['actionSheet', renderActionSheet],
      ['declarative', renderDeclarativeDialog],
      ['preset', renderPresetDialog],
      ['label', renderLabelDialog],
    ];
    for (const [kind, draw] of dialogs) if (dialogHost && this._isOpen(kind)) draw(this, dialogHost);
    // renderConfirmDeleteDialog appends directly to document.body (not shadow root).

    // The drawer is a sibling of the whole content column, so it belongs to every
    // page that can open it — including a task's own page, which returns out of this
    // method further down. Mounted here, before that return, or Edit on a task page
    // would open an empty drawer.
    this._mountDrawerForm(root);

    // Header sidebar toggle.
    const menuHost = root.getElementById('menu-host');
    if (menuHost) {
      const mb = document.createElement('ha-menu-button') as HTMLElement & {
        hass?: Hass;
        narrow?: boolean;
      };
      mb.hass = this._hass;
      mb.narrow = this.narrow;
      this._liveHassEls.push(mb);
      menuHost.appendChild(mb);
    }

    // Load-error retry (shown instead of the infinite spinner on a startup failure).
    root.getElementById('hk-retry')?.addEventListener('click', () => {
      this._loadError = false;
      this._render();
      void this._refresh();
    });

    // The phone-width tab bar is rendered on every route, detail pages included, so
    // it is wired before the detail-page early return below.
    root.querySelectorAll<HTMLElement>('.hk-bottomtab').forEach((b) =>
      b.addEventListener('click', () => {
        const view = b.dataset.view;
        if (view === 'tasks' || view === 'appliances' || view === 'settings') {
          switchView(this, view);
        }
      }),
    );
    // The companion tabs in both tab bars, and the open companion tab's element.
    wireTabBars(this, root);
    mountTab(this, root);

    // A detail page's own controls: back, its action buttons, device chips and
    // completion-delete buttons. A task detail is a page of its own and stops here
    // (`wireDetail` says so), because the wiring it shares with the list views has
    // already happened inside it; an appliance detail is rendered beside the
    // appliance list and carries on into the list wiring below.
    if (wireDetail(this, root)) return;

    // Tab navigation. Listen on each tab (click) and on the group's shoelace
    // `sl-tab-show` event (whichever fires) — both funnel through switchView,
    // which is a no-op when the view is unchanged.
    root.getElementById('tab-tasks')?.addEventListener('click', () => switchView(this, 'tasks'));
    root
      .getElementById('tab-appliances')
      ?.addEventListener('click', () => switchView(this, 'appliances'));
    root
      .getElementById('tab-settings')
      ?.addEventListener('click', () => switchView(this, 'settings'));
    root.querySelector('ha-tab-group')?.addEventListener('sl-tab-show', (e: Event) => {
      const name = (e as CustomEvent<{ name?: string }>).detail?.name;
      if (name === 'tasks' || name === 'appliances' || name === 'settings') switchView(this, name);
    });

    // The control row (Add/Export, the scope pills and their dropdown twins, the
    // saved-Profile picker, the group-collapse memory) and the list surfaces (orphan
    // cleanup, the empty state's way out, the tree toggles, a row's quick Done, the
    // intro dismiss and the "+n" chip unfold). Both wire disjoint selectors, none of
    // which the settings forms below emit, so the two passes sit together here.
    wireControls(this, root);
    wireLabelButton(this, root);
    wireLists(this, root);

    // The Settings tab: its four hosts built into, the card the URL names marked,
    // and the rail / index / back-bar wired.
    wireSettings(this, root);

    // Card actions: the row opens the detail page; tasks keep a quick "Done".
    wireDetailOpeners(this, root);
    wireDeviceChips(this, root);
    wirePartChips(this, root);
  }

  /**
   * Mint the signed URLs for every uploaded file the current screen shows and fill them
   * into the anchors that are waiting for one (`data-sign` carries the cache key).
   *
   * The single signing chokepoint for the panel, run after every render: a file must be
   * openable by a *native* anchor tap, because a `window.open` issued after the async
   * sign is swallowed by the iOS app's WKWebView (issue #164). Because `ensure` also
   * evicts what isn't passed, this collects the whole set the panel currently renders —
   * the appliance detail page or the appliance edit form, which are never both up.
   */
  private async _signFiles(): Promise<void> {
    const hass = this._hass;
    if (!hass) return;
    const detailAsset =
      this._detail?.kind === 'asset'
        ? this._assets.find((a) => a.id === this._detail?.id)
        : undefined;
    const refs = [
      ...assetFileRefs(detailAsset ?? {}),
      ...assetFileRefs(this._assetEdit.asset ?? {}),
    ];
    // Task photos (#399): every cover thumbnail, for the list rows and the completion
    // dialog, plus every photo of the open task. The completion dialog also links its
    // cover to the original, and it can open from a list, where no task page signs it.
    const detailTask =
      this._detail?.kind === 'task'
        ? this._tasks.find((task) => task.id === this._detail?.id)
        : undefined;
    const logging = this._isOpen('completion') && this._completion.ts == null;
    const photoRefs = [
      ...coverRefs(this._tasks),
      ...(detailTask ? detailRefs(detailTask) : []),
      ...(logging ? coverOriginalRefs(this._completion.task) : []),
    ];
    // A screen with no uploaded files still calls through, so the cache drops the URLs
    // of whatever was on the previous one.
    await Promise.all([
      this._signedFiles.ensure(hass, refs),
      this._signedPhotos.ensure(hass, photoRefs),
    ]);
    this._applySignedHrefs();
    // A sign in flight at unmount must not arm the timer again (F01-6).
    this._armResign(this.isConnected && refs.length + photoRefs.length > 0);
  }

  /**
   * Keep a long-lived screen's hrefs valid. Unlike the dashboard card — which re-signs
   * on every data refresh — the panel only renders on navigation and data changes, so
   * an appliance page left open (a wall tablet, a forgotten tab) would sail past the
   * backend's 1h URL TTL and every document link would 403 on click. A single timer
   * re-runs the signing pass on the same clock the cache re-mints on, updating the live
   * anchors in place. Disarmed as soon as the screen has no files, and on unmount.
   */
  private _armResign(needed: boolean): void {
    if (this._resignTimer) {
      clearTimeout(this._resignTimer);
      this._resignTimer = null;
    }
    if (!needed) return;
    this._resignTimer = setTimeout(() => {
      this._resignTimer = null;
      void this._signFiles();
    }, SIGNED_URL_REFRESH_MS);
  }

  /** Point every `data-sign` anchor at its freshly-minted URL. Anchors are matched by
   *  cache key, so this is safe to run against whatever the DOM currently holds (a
   *  re-render mid-sign just means the new nodes get the hrefs). */
  private _applySignedHrefs(): void {
    const root = this.shadowRoot;
    if (!root) return;
    root.querySelectorAll<HTMLAnchorElement>('a[data-sign]').forEach((el) => {
      const url = this._signedUrl(el.dataset.sign || '');
      if (url && el.getAttribute('href') !== url) el.setAttribute('href', url);
    });
    // A task photo's <img> waits for its URL the same way an anchor does.
    root.querySelectorAll<HTMLImageElement>('img[data-sign]').forEach((el) => {
      const url = this._signedUrl(el.dataset.sign || '');
      if (url && el.getAttribute('src') !== url) el.setAttribute('src', url);
    });
  }

  /** The signed URL for a `data-sign` key, from whichever cache owns that kind. */
  _signedUrl(key: string): string | undefined {
    return key.startsWith('task-photo:')
      ? this._signedPhotos.getByKey(key)
      : this._signedFiles.getByKey(key);
  }

  /**
   * Build one live `ha-form` and register it for `hass` updates.
   *
   * The only constructor for an `ha-form` in the panel: being registered in
   * `_liveHassEls` is what keeps a form's pickers current, and one built by hand
   * elsewhere would quietly go stale.
   *
   * *labelling* is for the forms that don't name their fields from `field.<name>` —
   * a Settings card reads `settings.<name>`, a profile `notify.<name>`, a sync group
   * `todo_sync.<name>`. Omit it for the `field.`/`help.` default; supply it and the
   * form gets exactly what is given. A *labelling* with no `computeHelper` leaves the
   * form without one rather than falling back to the `help.<name>` lookup: a stray
   * helper is a line of prose appearing under a field that never had one.
   */
  _makeForm(
    schema: FormField[],
    data: Record<string, unknown>,
    onChange: (value: Record<string, unknown>) => void,
    labelling?: {
      computeLabel: (s: { name: string }) => string;
      computeHelper?: (s: { name: string }) => string;
    },
  ): HaFormElement {
    const form = createHaForm();
    form.hass = this._hass;
    form.schema = schema;
    form.data = data;
    if (labelling) {
      form.computeLabel = labelling.computeLabel;
      if (labelling.computeHelper) form.computeHelper = labelling.computeHelper;
    } else {
      // Every season window is the same control repeated, so `season_2_start_month`
      // reads the label authored once for `season_start_month` — windows that named
      // themselves individually is the inconsistency reported on #242.
      form.computeLabel = (s: { name: string; label?: string }): string =>
        s.label ?? (s.name ? t('field.' + seasonFieldLabelKey(s.name)) : '');
      // Muted per-field helper text under each field (keyed `help.<field>`); returns ''
      // where no string is authored, so helpers appear only where we wrote them.
      form.computeHelper = (s: { name: string }): string => {
        if (!s.name) return '';
        const name = seasonFieldLabelKey(s.name);
        const h = t('help.' + name);
        return h === 'help.' + name ? '' : h;
      };
    }
    form.addEventListener('value-changed', (e: Event) => {
      const value = (e as CustomEvent<{ value: Record<string, unknown> }>).detail.value;
      onChange(value);
    });
    this._liveHassEls.push(form);
    return form;
  }

  /** The language to format dates, times and numbers in — Home Assistant's, not the
   *  browser's, so the panel's dates read the same way as the rest of HA. */
  _lang(): string | undefined {
    return this._hass?.language;
  }
}
