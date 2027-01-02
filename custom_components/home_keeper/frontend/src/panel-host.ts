/**
 * The slice of `HomeKeeperPanel` that the extracted region modules (`panel-*.ts`) are
 * allowed to touch.
 *
 * `panel.ts` is one class rendering every surface, and the regions being lifted out of
 * it are functions over that class rather than objects of their own. Rather than pass
 * the whole panel as `any`, each region takes a `PanelHost` — so what a region reads
 * and calls is declared, checked, and reviewable.
 *
 * Rules for this file:
 *
 * - Every member listed here is public-with-underscore on `HomeKeeperPanel`. The
 *   underscore still means "internal to the panel"; the `public` is what lets a region
 *   module reach it.
 * - Nothing outside `src/panel-*.ts` may use this interface. It is the panel's own
 *   seam, not a general API.
 * - **This list is the coupling surface.** Adding a member widens what every region can
 *   reach, so it is a deliberate act: prefer passing the value the region needs as an
 *   argument, and only add a member when the region genuinely needs the panel itself
 *   (its live state, or a method that re-enters the render).
 * - Keep it sorted, and only as wide as the extracted regions need — it grows one
 *   commit at a time, alongside the region that needs it.
 */

import type { OpenCheck } from './steps';
import type { ConfirmHandle } from './confirm-dialog';
import type { LabelDialogState } from './panel-labels';
import type { SkipState, SnoozeState } from './defer';
import type { SignedUrlCache } from './documents';
import type { TaskPhotoUrlCache } from './task-photos';
import type { FormField, HaFormElement } from './forms';
import type { MarkdownPreview } from './markdown';
import type {
  ActionSheetState,
  AssetEditState,
  AssetFilter,
  AssetView,
  CompletionDialogState,
  DeclarativeDialogState,
  EditState,
  GroupBy,
  MeterDialogState,
  MoveCompletionDialogState,
  NoteTarget,
  PresetDialogState,
  StepEditState,
  TaskFilter,
  TransferState,
} from './panel-types';
import type { PresetNudgeState } from './preset-nudge';
import type {
  Asset,
  Companion,
  DeclarativeCompanion,
  DeclarativeCompanionPreset,
  Hass,
  HomeKeeperOptions,
  PanelTabInfo,
  SpendSummary,
  Task,
} from './types';
import type { TaskLayout } from './task-layout';
import type { PanelTabRuntime } from './panel-tabs';
import type { AssetMode, PartsFilter, PartsGroup, PartsSort } from './parts-overview';
import type {
  AssetTab,
  BtnWeight,
  PanelLocation,
  PanelView,
  SettingsSection,
  TaskTab,
} from './utils';
import type { OverlayKind, OverlayState } from './overlay-state';

export interface PanelHost extends HTMLElement {
  /** Archive an appliance (the detail page's Archive button). */
  /** The action sheet a task tile or a board card opens on a press. */
  _actionSheet: ActionSheetState;
  _archiveAsset(asset: Asset): Promise<void>;
  /** The appliance edit drawer's state. `collapsibleSection` remembers a section's
   *  open/closed choice on `openSections`; see also the in-place mutation hazard
   *  documented on `_submitAssetForm`. */
  _assetEdit: AssetEditState;
  /** Which appliances the list shows: active or archived. */
  _assetFilter: AssetFilter;
  /** The appliance detail's Notes section. Stays on the panel because it delegates to
   *  `_notesSection`, which the drawer forms share. */
  _assetNotesSection(asset: Asset): string;
  _assets: Asset[];
  /** Which sub-tab the open appliance detail is showing. */
  _assetTab(): AssetTab;
  /** Flat list or parent/child tree, for the appliance list. */
  _assetView: AssetView;
  /** True while the Appliances tab shows the Parts mode (`/appliances/parts`). */
  _partsView: boolean;
  /** The mode the Appliances tab opens in: the one the user left it in. */
  _assetMode: AssetMode;
  /** The Parts mode's filter chip, grouping and sort. Per browser. */
  _partsFilter: PartsFilter;
  _partsGroup: PartsGroup;
  _partsSort: PartsSort;
  /** Switch the Appliances tab between its list and the Parts mode. */
  _setAssetMode(mode: AssetMode): void;
  _setPartsFilter(value: PartsFilter): void;
  _setPartsGroup(value: PartsGroup): void;
  _setPartsSort(value: PartsSort): void;
  /** Build a live Markdown preview under *host*, seeded with *initial*. The panel's
   *  only preview constructor: it registers each one for disposal (see the field
   *  comment on `_previews`), so a region must never build one itself. */
  _attachNotePreview(host: HTMLElement, initial: string): MarkdownPreview;
  /** A *disabled* Done wrapped in a clickable span that explains why, for a task whose
   *  source clears it (or which wants its tag scanned). */
  _blockedDone(wrapClass: string, task: Task, weight?: BtnWeight): string;
  /** The list card's muted "Clears automatically" caption — the inline form of the
   *  above, for a completion-blocked task in a row. */
  _blockedDoneInline(task: Task): string;
  /** A *disabled* Duplicate wrapped in a clickable span that explains why, for a task
   *  Home Keeper doesn't own. */
  _blockedDuplicate(task: Task): string;
  /** Whether *task*'s configuration can be copied into a new task. */
  _canDuplicate(task: Task): boolean;
  /** Task rows whose chip overflow the user unfolded. */
  _chipsExpanded: Set<string>;
  /** Leave the open detail page for the list it came from. */
  _closeDetail(): void;
  /** Discard the open appliance drawer. */
  _closeAssetForm(): void;
  /** Leave the open detail page for the list it came from. */
  _closeForm(): void;
  /** Leave an open Settings section for the section index (the phone's back arrow). */
  _closeSettingsSection(): void;
  /** Group sections the user collapsed this session, keyed by "<group>:<bucket>". */
  _collapsed: Set<string>;
  /** The completion-details dialog's state (logging one, or editing a recorded one). */
  _completion: CompletionDialogState;
  /** The companion integrations the Settings tab lists. */
  _companions: Companion[];
  /** The open confirmation, held so an unmount mid-dialog can take it down. */
  _confirmHandle: ConfirmHandle | null;
  /** Record a completion for *task* (opening the details dialog when one is wanted). */
  _complete(task: Task, button?: Element | null): Promise<void>;
  /** Run *fn* once the key has been quiet for *ms*, so a per-keystroke save doesn't
   *  fire a config-entry reload on every character. */
  _debounce(key: string, fn: () => void, ms?: number): void;
  /** Drop the pending call under *key* (a save that another write already made). */
  _cancelDebounce(key: string): void;
  /** The declarative-companion dialogs' state: the preset picker, or the add/edit
   *  form with the companion it is editing. */
  _declDialog: DeclarativeDialogState;
  /** Declarative companions stored on the config entry, listed under
   *  Settings → Companions. */
  _declarativeCompanions: DeclarativeCompanion[];
  /** The bundled presets, with how many entities each matches now. Loaded with the
   *  rest (the Tasks tab suggests the ones that match); null until the first load. */
  _declarativePresets: DeclarativeCompanionPreset[] | null;
  /** Which preset suggestions this user has seen and hidden; null until it loads. */
  _presetNudge: PresetNudgeState | null;
  /** The one-time "Presets you can use" dialog. */
  _presetDialog: PresetDialogState;
  /** The QR label dialog (`panel-labels.ts`). */
  _labelDialog: LabelDialogState;
  /** The last queued write of `_presetNudge`, so the writes land in order. */
  _presetNudgeSaving: Promise<void>;
  /** Delete a task outright (already confirmed). */
  /** Switch a task back on. The panel offers no way to switch one off — that is a
   *  service call — so this is the way back from one aimed at the wrong task. */
  _enableTask(task: Task): Promise<void>;
  _delete(task: Task): Promise<void>;
  /** Delete an appliance outright (already confirmed). */
  _deleteAsset(asset: Asset): Promise<void>;
  /** The drawer's own Escape handler, taken away while a confirmation is up so one
   *  press cannot close both overlays. */
  _drawerOnKey: ((e: KeyboardEvent) => void) | null;
  /** The object whose full detail page is open, or null for the list view. */
  _detail: PanelLocation['detail'];
  /** The task edit drawer's state — a list row marks itself while it is being edited. */
  _edit: EditState;
  /** config entry id -> integration domain, for resolving device brand logos. */
  _entryDomains: Record<string, string>;
  /** Download the appliance report (Settings -> Import and export). */
  _exportApplianceReport(): Promise<void>;
  /** Save the checked sources as one YAML file (Settings -> Import and export). */
  _exportData(): Promise<void>;
  /** Save the checked sources, the files and the settings as a zip file. */
  _exportBundle(): Promise<void>;
  /** The import card's state: the pasted or picked document text, the last preview,
   *  and whether a call is in flight. */
  _transfer: TransferState;
  /** Check the pasted document and show what an import would do, writing nothing. */
  _previewImport(): Promise<void>;
  /** Apply the document the preview approved. */
  _runImport(): Promise<void>;
  /** Which scope pill the task list is filtered to. */
  _filter: TaskFilter;
  /** Focus *el* without letting a not-yet-upgraded HA element abort the render;
   *  retries on the next frame when the element is still upgrading. */
  _focus(el: HTMLElement | null): void;
  /** How the lists are grouped, as chosen (see `effectiveGroup` for the resolved one). */
  _groupBy: GroupBy;
  _hass?: Hass;
  /** Integration domains that have a config entry, for the declarative-companion
   *  form's integration picker and the preset picker's "requires" gate. Fetched on
   *  the first dialog open; null until then. */
  _installedIntegrations: string[] | null;
  /** Whether this user has dismissed the first-run intro banner. */
  _introDismissed: boolean;
  /** The spend totals above the task list (#460). Null until read, or when the read
   *  failed, which hides the strip. */
  _spend: SpendSummary | null;
  /** The total whose records are open under the strip, or '' (see `panel-spend.ts`). */
  _spendOpen: string;
  /** The open step editor of a task page, or null. */
  _stepEdit: StepEditState | null;
  /** Open the step editor with this draft, or close it with null. */
  _setStepEdit(edit: StepEditState | null): void;
  /** The step checks that the backend did not confirm yet, by `steps.pendingKey`. */
  _openChecks: readonly OpenCheck[];
  /** Open the spend sheet and move focus into it. */
  _openSpendSheet(): void;
  /** Close the spend sheet and give focus back to the spend button. */
  _closeSpendSheet(): void;
  /** Whether the task list's filter controls are open where a phone folds them. */
  _controlsOpen: boolean;
  /** Whether the task list bar is pinned to the top because the list scrolled. */
  _barStuck: boolean;
  /** The Filters button: fold or open the controls. While the bar is pinned, open them
   *  and scroll back to them. */
  _toggleControls(): void;
  /** Clear 1 active filter of the task list, or all of them. */
  _clearListFilter(key: 'scope' | 'profile' | 'query' | 'all'): void;
  /** Profile / notification rows (and a profile's sync group) the user has expanded. */
  _itemExpanded: Set<string>;
  /** The language dates, times and numbers are formatted in (Home Assistant's). */
  _lang(): string | undefined;
  /** Live HA components that need `.hass` refreshed when hass updates. **Push-only**:
   *  the panel empties it in `_render`, at the point the shadow tree those elements
   *  live in is replaced — a region that reset it would stop feeding `hass` to
   *  everything an earlier pass registered. */
  _liveHassEls: Array<{ hass?: Hass }>;
  /** config entry ids currently loaded, for managed-task orphan detection. Null when
   *  the lookup failed, so that no task reads as orphaned (F07-5). */
  _loadedEntryIds: Set<string> | null;
  /** Build one live `ha-form`, registered for `hass` updates. The panel's only
   *  `ha-form` constructor; *labelling* is for a form whose fields are not named from
   *  `field.<name>` (see the panel's own doc comment). */
  _makeForm(
    schema: FormField[],
    data: Record<string, unknown>,
    onChange: (value: Record<string, unknown>) => void,
    labelling?: {
      computeLabel: (s: { name: string }) => string;
      computeHelper?: (s: { name: string }) => string;
    },
  ): HaFormElement;
  /** Navigate within the panel; `replace` for a lateral move that Back should skip. */
  _navigate(loc: PanelLocation, replace?: boolean): void;
  /** Whether Home Assistant shows the panel in its narrow layout. A companion tab
   *  gets the value. */
  readonly narrow: boolean;
  /** The full panel URL for a location (prefix included). */
  _hrefFor(loc: PanelLocation): string;
  /** A detail page's Notes card contents — rendered Markdown, or the inline editor. */
  _notesCardBody(
    target: NoteTarget,
    text: string,
    editable: boolean,
    placeholder?: string,
  ): string;
  /** The state of the dialog that sets a meter (`panel-meters.ts`). */
  _meterDialog: MeterDialogState;
  /** How many times the store said that the data changed. */
  _dataPushes: number;
  /** The "move completion date" dialog's state. Its `kind` says whether the entry
   *  being re-dated is a completion or a skip — the interaction is the same. */
  _moveCompletion: MoveCompletionDialogState;
  /** Toast why *task*'s Done action is unavailable. */
  _notifyBlocked(task: Task): void;
  /** Toast why *task* can't be duplicated. */
  _notifyNoDuplicate(task: Task): void;
  /** The notify services a notification can be delivered to. */
  _notifyTargets: string[];
  /** Open the drawer on a new task. */
  _openCreate(): void;
  /** Open the drawer on a new appliance. */
  _openCreateAsset(): void;
  /** Open an object's detail page (a Back-able step). */
  _openDetail(kind: 'task' | 'asset', id: string): void;
  /** Open one part on its appliance's parts tab, scrolled to and marked. */
  _openPart(assetId: string, partId: string): void;
  /** A part the next render of the parts tab scrolls to, then clears. */
  _focusPart: string | null;
  /** Open the drawer on a new task prefilled with a copy of *task*. */
  _openDuplicate(task: Task): void;
  /** Open the drawer editing *task*. */
  _openEdit(task: Task): void;
  /** Open the drawer editing *asset*. With *reveal*, the drawer opens on one part:
   *  an index expands and scrolls to that part, `'new'` appends one and focuses it. */
  _openEditAsset(asset: Asset, reveal?: { part: number | 'new' }): void;
  /** Integration options — the saved Profiles the list filter offers live here. */
  _options: HomeKeeperOptions | null;
  /** The companion tab that the URL names, with the path inside it; null elsewhere. */
  _panelTab: { id: string; path: string } | null;
  /** The `kind:id` of a detail page that the loaded lists did not have, while the
   *  panel loads again to look for it. `detailView` shows a spinner then. */
  _detailLookup: string | null;
  /** Every registered companion tab, hidden ones included (Settings lists them all). */
  _panelTabs: PanelTabInfo[];
  /** The companion tab elements and their load states, kept while the panel lives. */
  _tabRuntime: PanelTabRuntime;
  /** Home Keeper's own todo entities, kept out of the shopping-list picker. */
  _ownTodoEntities: string[];
  /** The saved Profile id the task list is filtered by ('' = none). */
  _profile: string;
  /** The text both lists filter on ('' = no text filter). Session-only: it is not
   *  persisted, so every panel load starts with the whole list. */
  _query: string;
  /** True if the user is not a Home Assistant admin. The panel is then view only:
   *  every write is admin-only on the backend, so the panel hides those controls. */
  _readOnly(): boolean;
  /** Reload every collection from the backend and re-render. */
  _refresh(keepPage?: boolean): Promise<void>;
  /** Reload every collection from the backend *without* re-rendering — for a save that
   *  must not tear down the form the user is still editing. */
  _reload(): Promise<void>;
  /** Rebuild the shadow tree from the current state. */
  _render(): void;
  /** Un-archive an appliance (the detail page's Restore button). */
  _restoreAsset(asset: Asset): Promise<void>;
  /** How a scroll the panel starts itself should move (honours reduced-motion). */
  _scrollBehavior(): ScrollBehavior;
  /** One-shot: the upload-error key the next render should scroll into view. */
  _scrollToError?: string;
  _setAssetFilter(value: AssetFilter): void;
  /** Switch the open appliance's sub-tab (replaces, so Back leaves the appliance). */
  _setAssetTab(tab: AssetTab): void;
  /** Switch the open task's sub-tab (replaces, so Back leaves the task). */
  _setTaskTab(tab: TaskTab): void;
  _setAssetView(value: AssetView): void;
  _setFilter(value: TaskFilter): void;
  _setGroupBy(value: GroupBy): void;
  _setProfile(value: string): void;
  /** Set the text filter. Patches the list in place instead of re-rendering, because
   *  a rebuilt shadow tree replaces the box the reader is typing in. */
  _setQuery(value: string): void;
  /** Pick the layout the task list is drawn in, and remember it for this user. */
  _setTaskLayout(value: TaskLayout): void;
  /** Which Settings section the URL names, or null for the section index. */
  _settingsSection: SettingsSection | null;
  /** Settings sections (and profile sync groups) the user has collapsed this session. */
  _settingsSectionCollapsed: Set<string>;
  /** Wire every deferral split button under *root*, resolving each row's task from
   *  its id. One controller holds the single open menu for the whole panel. */
  _wireDeferMenus(root: ParentNode): void;
  /** The skip dialog's state, for a new skip or an amendment to a logged one. */
  _skip: SkipState;
  /** The snooze dialog's state. */
  _snooze: SnoozeState;
  /** Save the open appliance drawer (validates, then creates or updates). */
  _submitAssetForm(button?: Element | null): Promise<void>;
  /** Save the open task drawer (validates, then creates or updates). */
  _submitForm(button?: Element | null): Promise<void>;
  /** Short-lived signed URLs for the uploaded files on screen; a detail page reads the
   *  href out of it as it renders and `_signFiles` fills in what wasn't minted yet. */
  _signedFiles: SignedUrlCache;
  _signedPhotos: TaskPhotoUrlCache;
  /** The signed URL for a `data-sign` key, from whichever cache owns that kind. */
  _signedUrl(key: string): string | undefined;
  /** HA tag-registry entries as picker options, for the tag chip. */
  _tags: { value: string; label: string }[];
  /** Which layout the task list is drawn in: rows, tiles or board. */
  _taskLayout: TaskLayout;
  /** Which sub-tab the open task detail is showing. */
  _taskTab(): TaskTab;
  _tasks: Task[];
  /** The task form's notes preview, so its value-changed handler can feed it in place.
   *  Owned by the panel's `_previews` for disposal — this is only a reference. */
  _taskNotePreview: MarkdownPreview | null;
  /** Re-arm the drawer's modality (its Escape handler and sheet/side layout) after a
   *  confirmation that took it away has closed. */
  _syncDrawerModality(): void;
  /** Appliance ids whose tree children are folded away. */
  _treeCollapsed: Set<string>;
  /** Cancels the in-flight upload; undefined when none is running. */
  _uploadAbort?: AbortController;
  /** Pending "the upload has run long enough to show a bar" timer. */
  _uploadShowTimer?: ReturnType<typeof setTimeout>;
  /** Which top-level tab is showing. */
  _view: PanelView;
  /** Wire a detail page's inline notes editor (buttons + live preview). Stays on the
   *  panel: the preview it builds must be registered in `_previews` for disposal. */
  _wireNoteEditor(root: ShadowRoot, target: NoteTarget): void;
  /** The open overlays and where the keyboard goes when one closes
   *  (`overlay-state.ts`). Change it only through the 2 methods below. */
  _overlay: OverlayState;
  /** Whether the overlay *kind* is open. */
  _isOpen(kind: OverlayKind): boolean;
  /** The 1 busy rule: true while any overlay is open. */
  _busy(): boolean;
  /** Mark *kind* open. *opener*, or else the control that has the keyboard now, is
   *  its opener. */
  _openOverlay(kind: OverlayKind, opener?: HTMLElement): void;
  /** Mark *kind* closed. The next render gives the keyboard back to its opener. With
   *  *keyboard* false, the keyboard stays where the user put it. */
  _closeOverlay(kind: OverlayKind, keyboard?: boolean): void;
  /** Give the keyboard back to the opener of a closed overlay, with no render. */
  _flushOverlayFocus(): void;
}
