/**
 * The panel's own state vocabulary: the shapes its fields hold (edit drawers, dialog
 * state, upload progress) and the small constants that name things — the localStorage
 * keys its list controls persist under, and the upload-state keys.
 *
 * Data shapes that cross the websocket live in `types.ts`; these never leave the
 * panel, so they stay here rather than widening the shared surface.
 */

import type { Attempt } from './form-changes';
import type { StagedPhoto } from './photo-staging';
import type { StepItem, StepRow } from './steps';
import type {
  PartLink,
  Asset,
  Completion,
  DeclarativeCompanion,
  ImportReport,
  Skip,
  Task,
} from './types';

/**
 * The declarative-companion dialogs' state: the preset picker, or the add/edit form.
 * `draft` is the companion the form edits **in place** (each section's form writes into
 * the same object), so a mode change can rebuild the dialog without losing what was
 * typed; it is null while the picker is up.
 */
export interface DeclarativeDialogState {
  kind: 'picker' | 'form';
  draft: DeclarativeCompanion | null;
  /** The stored companion as it was at the opening (`form-changes.ts`). */
  opened?: DeclarativeCompanion;
  /** The saves that failed since the opening (`form-changes.ts`). */
  attempts?: Attempt<DeclarativeCompanion>[];
  error?: string;
  /** Whether **More filters** is open. Unset until the user toggles it, so the
   *  default (open when a filter in it is set) applies on the first render. */
  moreOpen?: boolean;
  /** The preset picker's search text, kept across a re-render of the picker. */
  presetQuery?: string;
  /** Whether the preset picker shows the integrations that are not installed. */
  presetShowAll?: boolean;
}

/** What the inline notes editor on a detail page is currently editing. */
export type NoteTarget = { kind: 'task' | 'asset'; id: string };

/** The step editor of a task page (#658). It holds the draft until Save. */
export interface StepEditState {
  taskId: string;
  rows: StepRow[];
  /** The rows as the editor opened on them. Save sends the differences from them. */
  opened: StepRow[];
  attempts?: Attempt<{ steps: StepItem[] }>[];
  /** The text in the "Add a step" box. */
  add: string;
  /** Why the last add or Save did not work. */
  error?: string;
  /** Set while Save runs, so a second press is ignored. */
  busy?: boolean;
}

/** The action sheet a task tile or a board card opens on a press. A press held
 *  instead opens the task's detail page, so the sheet is the short way to the
 *  actions the list row carries inline (see `panel-lists.ts`). */
export interface ActionSheetState {
  task: Task | null;
}

export interface EditState {
  /** Set while Create/Save runs, so a second press is ignored (X12-4). */
  busy?: boolean;
  task: Partial<Task> | null;
  /** The saved task as the form opened on it. A save sends the differences from it. */
  opened?: Task;
  /** The saves that failed since then: of the task, and of its part links. */
  attempts?: Attempt<Partial<Task>>[];
  linkAttempts?: Attempt<{ links: PartLink[] }>[];
  error?: string;
  /** Set when a save fails, so the next render scrolls the error into view once. */
  revealError?: boolean;
  /** Photos picked in the New task form. They upload after Create (#399). */
  photos?: StagedPhoto[];
}
export interface AssetEditState {
  /** Set while Create/Save runs, so a second press is ignored (X12-4). */
  busy?: boolean;
  asset: Partial<Asset> | null;
  /** The saved appliance as the form opened on it. A save sends the differences from it. */
  opened?: Asset;
  attempts?: Attempt<Partial<Asset>>[];
  error?: string;
  // Optional "Learn more" link shown beside the error (e.g. the docs for a proxy 413).
  errorLink?: string;
  // Id of the document currently being edited inline (its card shows a name/url form).
  editingDocId?: string;
  // Per-section expand state for the collapsible advanced editors (keyed "metadata"/
  // "parts"), preserved across re-renders so an expanded section doesn't snap shut
  // when an unrelated edit re-renders the form. Unset → defaults to "open if non-empty".
  openSections?: Record<string, boolean>;
  // Which part row is expanded in the parts editor (one at a time). Unset → a lone
  // part opens, a longer list stays folded; null → the user closed them all.
  openPart?: number | null;
  // One-shot: the next render brings the open part into view ('scroll'), or also
  // hands it the keyboard ('focus', a part just added). Consumed by
  // `renderPartsEditor`, so a later unrelated render never scrolls the drawer.
  revealPart?: 'scroll' | 'focus';
  // The single in-flight upload, if any (one at a time — every upload button is
  // disabled while this is set). Lives in state, not just the DOM, so a re-render
  // mid-upload rebuilds the progress bar instead of dropping it.
  upload?: UploadState;
  // An upload failure rendered *inline*, next to the control that caused it. The
  // form-level `error` above is hundreds of pixels away from the upload buttons, which
  // is what made these failures look silent (issue #159).
  uploadError?: { key: string; message: string; link?: string };
  // The link typed in the "add a document" form, kept across a re-render so a failed
  // Add link, or any other render, does not clear it (F08-1). Cleared when it is added.
  docDraft?: { name: string; url: string };
  // The same for the inline editor of document `id`. Cleared on Save and on Cancel.
  docEditDraft?: {
    id: string;
    name: string;
    url: string;
    attempts?: Attempt<{ name: string; url?: string }>[];
  };
}

/** Progress of the in-flight upload. `key` scopes it to the control that started it:
 *  "document" for the appliance's documents section, `part:<id>` for a part's file. */
export interface UploadState {
  key: string;
  filename: string;
  loaded: number;
  total: number;
  indeterminate: boolean;
  sent: boolean;
  /** Set once the upload has run long enough to be worth showing a bar for. */
  visible: boolean;
}

/** Upload state key for the appliance-documents upload control. */
export const UPLOAD_KEY_DOCUMENT = 'document';
/** Upload state key for a given part's file control. */
export const uploadKeyPart = (partId: string): string => `part:${partId}`;
/** How long an upload must run before the progress bar appears, so a small file that
 *  finishes almost immediately doesn't flash a bar on screen. */
export const UPLOAD_BAR_DELAY_MS = 150;

/**
 * The completion-details dialog state. Open either to *log* a new completion
 * (`ts` absent) or to *edit* a recorded one (`ts` set). `data` holds the in-progress
 * metadata; `required` is the set of fields that must be filled before saving.
 */
export interface CompletionDialogState {
  /** Set while the save runs, so a second press is ignored (X12-3). */
  busy?: boolean;
  task: Task | null;
  ts?: string;
  data: {
    completedAt?: string;
    note?: string;
    cost?: number;
    photo?: string;
    who?: string;
    reading?: number;
  };
  /** The data of a past completion as it was at the opening (`form-changes.ts`). */
  opened?: CompletionDialogState['data'];
  attempts?: Attempt<CompletionDialogState['data']>[];
  required: string[];
  error?: string;
}
/**
 * The "move completion date" dialog state — re-timestamps an already-recorded
 * completion (identified by `ts`), distinct from `CompletionDialogState`'s
 * edit-metadata mode, which never touches the timestamp.
 */
export interface MoveCompletionDialogState {
  /** Set while the save runs, so a second press is ignored (X12-3). */
  busy?: boolean;
  task: Task | null;
  ts: string;
  newTs?: string;
  error?: string;
  /** Which log the entry lives in. Re-dating is the same interaction either way —
   *  one date field on one entry — so the two share a dialog and differ only in
   *  which service the save calls. */
  kind?: 'completion' | 'skip';
}
/** One task's completion list within a history dialog (live or archived). */
export interface HistoryGroup {
  name: string;
  completions: Completion[];
  /** Logged skips, shown interleaved with the completions above but never counted
   *  among them. Absent on an archived group — a deleted task's skips are not carried
   *  onto the appliance, since the cadence they belong to is gone. */
  skips?: Skip[];
  archived?: boolean;
  // Deletion context for the per-completion trash button: a live task carries
  // `taskId`; an archived (removed-task) group carries `assetId` + `archivedTaskId`.
  taskId?: string;
  assetId?: string;
  archivedTaskId?: string;
}
/** How the list view buckets rows; `status`/`device`/`integration` apply to tasks only. */
export type GroupBy = 'none' | 'status' | 'area' | 'device' | 'integration';
/**
 * Every task-list quick filter. The type and the localStorage restore both read this
 * list, so a new filter cannot be saved and then dropped on reload (F01-8).
 */
export const TASK_FILTERS = ['all', 'overdue', 'soon', 'shopping', 'counted'] as const;
/** Task-list quick filter. */
export type TaskFilter = (typeof TASK_FILTERS)[number];
/** Appliance-list quick filter. */
export type AssetFilter = 'active' | 'archived';
export type AssetView = 'flat' | 'tree';
/**
 * The panel's status vocabulary, as `card-filter.statusBucket` options: no separate
 * "today" section (anything due within the week reads as "Due soon"), and a completed
 * one-off gets its own collapsed section instead of the generic no-schedule bucket.
 * The card's defaults are the other way round.
 */
export const PANEL_BUCKETS = { today: false, completed: true } as const;
export const LS_GROUP = 'home-keeper.groupBy';
export const LS_FILTER = 'home-keeper.filter';
export const LS_ASSET_FILTER = 'home-keeper.assetFilter';
export const LS_PROFILE = 'home-keeper.profile';
export const LS_ASSET_VIEW = 'home-keeper.assetView';
export const LS_TREE_COLLAPSED = 'home-keeper.treeCollapsed';
/** The Appliances tab's last mode, `appliances` or `parts` (`parts-overview.ts`). */
export const LS_ASSET_MODE = 'home-keeper.assetMode';
/** The Parts view's filter chip, group and sort. Per browser, like the keys above. */
export const LS_PARTS_FILTER = 'home-keeper.partsFilter';
export const LS_PARTS_GROUP = 'home-keeper.partsGroup';
export const LS_PARTS_SORT = 'home-keeper.partsSort';
export const LS_LABELS = 'home-keeper.labels';
/** Whether the task list's filter controls are open on a phone: `open` or `folded`
 *  (see `list-bar.ts`). */
export const LS_CONTROLS = 'home-keeper.controls';

/**
 * The Import and export card's state.
 *
 * `report` is the last preview, and it is what gates the Import button: the panel
 * will not apply a document it has not shown the user the consequences of. It is
 * cleared the moment `text` changes, so an edited document can never be applied on
 * the strength of the previous one's preview.
 */
export interface TransferState {
  /** The document as typed, pasted, or read from a picked file. */
  text: string;
  /** The last dry-run report for exactly this text, or null when there is none. */
  report: ImportReport | null;
  /** A call is in flight; both buttons are disabled while it is. */
  busy: boolean;
  /** What went wrong with the last call, if anything (parse errors included). */
  error: string;
  /** The name of the picked file, shown so the user can tell which one is loaded. */
  filename: string;
  /** A chosen file that goes to the upload view as it is: a bundle, or a YAML file
   *  over the websocket limit. Null when the input is the text box. */
  file: File | null;
  /** The previewed bundle has settings, so the card offers to import them. */
  hasSettings: boolean;
  /** Import the settings of the bundle too (`include_settings`). */
  includeSettings: boolean;
  /** The export rows the user changed, by row key. A row not here has its default. */
  picked: Record<string, boolean>;
  /** An export is in flight. */
  exporting: boolean;
  /** The line after an export: what the file holds. */
  exported: string;
}

/** The one-time "Presets you can use" dialog: the presets it lists, the ones still
 *  checked, and whether an add is running. */
export interface PresetDialogState {
  ids: string[];
  selected: string[];
  busy: boolean;
}
