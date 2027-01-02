import type {
  ApplianceReport,
  Asset,
  AssetDocument,
  Companion,
  DeclarativeCompanion,
  DeclarativeCompanionPreset,
  DeclarativeCompanionPreviewResult,
  EntityKeyList,
  Hass,
  HassLabel,
  HomeKeeperOptions,
  ImportReport,
  MeterPreview,
  NotifyRun,
  NotifyRunOptions,
  PanelTabInfo,
  Part,
  PartLink,
  PortableDocument,
  Profile,
  SpendSummary,
  Task,
  UpcomingOccurrence,
} from './types';
import { parseNudgeState, type PresetNudgeState } from './preset-nudge';
import { parseTaskLayout, type TaskLayout } from './task-layout';

/** Thin wrappers around the Home Keeper websocket commands. */

/**
 * True for the websocket error every Home Keeper command sends while the config
 * entry is not loaded (`_not_loaded` in `websocket_api.py`).
 *
 * The entry is unloaded for a moment on **every** reload, and Home Keeper reloads
 * itself: adding a declarative companion that matches an entity materializes tasks
 * and the reconciler reloads the entry to baseline the sensor watcher. A panel
 * refresh that lands in that window gets this error from every command, so the
 * caller has to wait and ask again rather than treat it as an answer. It is always
 * temporary — the reload is already running when the error is sent.
 */
export function isNotLoaded(err: unknown): boolean {
  return (err as { code?: string })?.code === 'not_loaded';
}

/**
 * True for the websocket error that a command sends for an id that does not exist
 * (`_with_coordinator(not_found=...)` in `websocket_api.py`): the task or appliance
 * was deleted. A retry cannot work, so a caller says that the object is gone.
 */
export function isNotFound(err: unknown): boolean {
  return (err as { code?: string })?.code === 'not_found';
}

/** Read the companion integrations for the Settings → Companions section. */
export async function getCompanions(hass: Hass): Promise<Companion[]> {
  const res = await hass.callWS<{ companions: Companion[] }>({
    type: 'home_keeper/get_companions',
  });
  return res?.companions ?? [];
}

/**
 * Read the companion panel tabs, with each title in the language of the panel.
 * Admin-only, like the panel.
 */
export async function getPanelTabs(hass: Hass): Promise<PanelTabInfo[]> {
  const res = await hass.callWS<{ tabs: PanelTabInfo[] }>({
    type: 'home_keeper/get_panel_tabs',
    ...(hass.language ? { language: hass.language } : {}),
  });
  return res?.tabs ?? [];
}

export async function getTasks(hass: Hass): Promise<Task[]> {
  const res = await hass.callWS<{ tasks: Task[] }>({ type: 'home_keeper/get_tasks' });
  return res.tasks;
}

/**
 * The HA label registry, keyed by `label_id`. Home Assistant doesn't eagerly
 * populate `hass.labels` on every surface (unlike areas/devices), so the card
 * fetches it directly to resolve label ids to display names/colors for its chips.
 */
export async function getLabels(hass: Hass): Promise<Record<string, HassLabel>> {
  const list = await hass.callWS<HassLabel[]>({ type: 'config/label_registry/list' });
  const map: Record<string, HassLabel> = {};
  for (const label of list) map[label.label_id] = label;
  return map;
}

/**
 * The HA tag registry (NFC/RFID tags), as picker options. A tag carries an
 * optional friendly `name`; an unnamed one is only ever identified by its id, so
 * that is what the option shows.
 */
export async function getTags(hass: Hass): Promise<{ value: string; label: string }[]> {
  const list = await hass.callWS<{ id: string; name?: string | null }[]>({ type: 'tag/list' });
  return (Array.isArray(list) ? list : []).map((tag) => ({
    value: tag.id,
    label: tag.name || tag.id,
  }));
}

/** Read the spend totals and their records (#460). Open to all users. */
export async function getSpend(hass: Hass): Promise<SpendSummary> {
  const res = await hass.callWS<Partial<SpendSummary> | null>({ type: 'home_keeper/get_spend' });
  // Each part has a default, so an older backend or a short answer shows no strip
  // rather than breaking the task list.
  return {
    windows: Array.isArray(res?.windows) ? res.windows : [],
    all_time: res?.all_time ?? { total: 0, count: 0, first: null },
    purchases: res?.purchases ?? { total: 0, count: 0 },
    records: Array.isArray(res?.records) ? res.records : [],
  };
}

/** Read the integration options (for the Settings tab). */
export async function getOptions(
  hass: Hass,
): Promise<{
  options: HomeKeeperOptions;
  notifyTargets: string[];
  ownTodoEntities: string[];
}> {
  const res = await hass.callWS<{
    options: HomeKeeperOptions;
    notify_targets?: string[];
    own_todo_entities?: string[];
  }>({
    type: 'home_keeper/get_options',
  });
  return {
    options: res.options,
    notifyTargets: res.notify_targets ?? [],
    ownTodoEntities: res.own_todo_entities ?? [],
  };
}

/** Saved profiles (filters) — used by the dashboard card's profile picker. */
export async function getProfiles(hass: Hass): Promise<Profile[]> {
  const res = await hass.callWS<{ profiles: Profile[] }>({
    type: 'home_keeper/get_profiles',
  });
  return res.profiles ?? [];
}

/** Persist a partial options change (the backend reloads + re-syncs). */
export async function setOptions(
  hass: Hass,
  options: Partial<HomeKeeperOptions>,
): Promise<HomeKeeperOptions> {
  const res = await hass.callWS<{ options: HomeKeeperOptions }>({
    type: 'home_keeper/set_options',
    options,
  });
  return res.options;
}

/**
 * Send a saved notification now, through the `home_keeper.notify` service.
 *
 * This is the one panel action that goes through a service rather than a Home Keeper
 * websocket command. `notify` already declares this operation for automations, and a
 * websocket twin would be a second delivery path to keep in step with it for no gain:
 * the panel wants exactly what an automation gets. `return_response` carries back
 * `{matched, sent}` so the caller can tell which card went out — read `matched` for
 * that, since `sent` is a task id (see `NotifyRun`).
 *
 * *run* carries the per-call overrides. The Test button sends `status: 'all'` with
 * `when_empty: 'all_clear'`, which is what makes it deliver in every profile state;
 * the button beside it sends `status: 'none'` for the "All caught up" card.
 */
export async function runNotification(
  hass: Hass,
  notificationId: string,
  run: NotifyRunOptions = {},
): Promise<NotifyRun> {
  const res = await hass.callWS<{ response?: NotifyRun }>({
    type: 'call_service',
    domain: 'home_keeper',
    service: 'notify',
    service_data: { notification: notificationId, ...run },
    return_response: true,
  });
  return { matched: res?.response?.matched ?? 0, sent: res?.response?.sent ?? null };
}

/**
 * Set a meter entity to *value* through the native `set_value` action of its domain.
 *
 * The call goes over the user's own connection, so Home Assistant checks the permission
 * and the limits, and its message comes back in the error. The value is in another
 * integration, so no Home Keeper service changes it.
 */
export async function setMeterValue(hass: Hass, entityId: string, value: number): Promise<void> {
  await hass.callWS({
    type: 'call_service',
    domain: entityId.split('.', 1)[0],
    service: 'set_value',
    service_data: { value },
    target: { entity_id: entityId },
  });
}

/** Ask the backend what *value* does to each task that reads the meter. Writes nothing. */
export async function previewMeter(
  hass: Hass,
  entityId: string,
  attribute: string,
  value: number,
): Promise<MeterPreview> {
  return hass.callWS<MeterPreview>({
    type: 'home_keeper/preview_meter',
    entity_id: entityId,
    attribute: attribute || null,
    value,
  });
}

const INTRO_DISMISSED_KEY = 'home_keeper_intro_dismissed';

/** Whether the current user has dismissed the first-run intro banner — stored
 *  server-side per-user via HA's own frontend user-data store, so it follows the
 *  user across browsers/devices instead of being pinned to one localStorage. */
export async function getIntroDismissed(hass: Hass): Promise<boolean> {
  const res = await hass.callWS<{ value: boolean | null }>({
    type: 'frontend/get_user_data',
    key: INTRO_DISMISSED_KEY,
  });
  return res.value === true;
}

export async function setIntroDismissed(hass: Hass): Promise<void> {
  await hass.callWS({
    type: 'frontend/set_user_data',
    key: INTRO_DISMISSED_KEY,
    value: true,
  });
}

const PRESET_NUDGE_KEY = 'home_keeper_preset_nudge';

/** Which preset suggestions this user has seen and hidden — per-user, like the intro. */
export async function getPresetNudge(hass: Hass): Promise<PresetNudgeState> {
  const res = await hass.callWS<{ value: unknown }>({
    type: 'frontend/get_user_data',
    key: PRESET_NUDGE_KEY,
  });
  return parseNudgeState(res?.value);
}

export async function setPresetNudge(hass: Hass, state: PresetNudgeState): Promise<void> {
  await hass.callWS({
    type: 'frontend/set_user_data',
    key: PRESET_NUDGE_KEY,
    value: state,
  });
}

const TASK_LAYOUT_KEY = 'home_keeper_task_layout';

/** Which layout the current user reads the task list in — rows, tiles or board.
 *  Stored the same way as the intro banner's dismissal, so the choice follows the
 *  user across browsers and devices instead of being pinned to one of them.
 *  A value this panel does not know reads as `rows` (see `parseTaskLayout`). */
export async function getTaskLayout(hass: Hass): Promise<TaskLayout> {
  const res = await hass.callWS<{ value: unknown }>({
    type: 'frontend/get_user_data',
    key: TASK_LAYOUT_KEY,
  });
  return parseTaskLayout(res.value);
}

export async function setTaskLayout(hass: Hass, value: TaskLayout): Promise<void> {
  await hass.callWS({
    type: 'frontend/set_user_data',
    key: TASK_LAYOUT_KEY,
    value,
  });
}

export async function addTask(hass: Hass, task: Partial<Task>): Promise<Task> {
  const res = await hass.callWS<{ task: Task }>({
    type: 'home_keeper/add_task',
    task,
  });
  return res.task;
}

export async function updateTask(
  hass: Hass,
  taskId: string,
  updates: Partial<Task>,
): Promise<Task> {
  const res = await hass.callWS<{ task: Task }>({
    type: 'home_keeper/update_task',
    task_id: taskId,
    updates,
  });
  return res.task;
}

export async function deleteTask(hass: Hass, taskId: string): Promise<void> {
  await hass.callWS({ type: 'home_keeper/delete_task', task_id: taskId });
}

/** Delete every orphaned managed task in one call; returns the deleted ids. */
export async function deleteOrphanedTasks(hass: Hass): Promise<string[]> {
  const res = await hass.callWS<{ deleted: string[] }>({
    type: 'home_keeper/delete_orphaned_tasks',
  });
  return res?.deleted ?? [];
}

/**
 * Set the whole list of consumable parts a task takes (#493). Each completion
 * draws each part's amount off its stock. An empty list clears every link. A link
 * with no `quantity` takes the part's own `consume_quantity`.
 */
export async function setTaskConsumables(
  hass: Hass,
  taskId: string,
  parts: PartLink[],
): Promise<Task> {
  const res = await hass.callWS<{ task: Task }>({
    type: 'home_keeper/set_task_consumable',
    task_id: taskId,
    parts,
  });
  return res.task;
}

/** Optional per-completion metadata sent with a completion or an edit. */
export interface CompletionMetadata {
  note?: string;
  cost?: number;
  photo?: string;
  who?: string;
  /** A sensor task's meter reading for this completion. Numeric like `cost`, so it
   *  needs the same `!= null` treatment — a genuine reading of 0 (a fresh hour
   *  meter) is falsy and a truthiness check would silently drop it. */
  reading?: number;
}

/**
 * Optional per-skip metadata. A narrower set than a completion's: a skip answers
 * "why did this one go by?", so it takes the note, the person and the meter reading,
 * but has no cost or photo.
 */
export type SkipMetadata = Pick<CompletionMetadata, 'note' | 'who' | 'reading'>;

/** Drop empty metadata keys so we never send blank `note: ""` etc. */
function metadataMsg(metadata?: CompletionMetadata): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  if (!metadata) return out;
  if (metadata.note) out.note = metadata.note;
  if (metadata.cost != null && !Number.isNaN(metadata.cost)) out.cost = metadata.cost;
  if (metadata.photo) out.photo = metadata.photo;
  if (metadata.who) out.who = metadata.who;
  if (metadata.reading != null && !Number.isNaN(metadata.reading))
    out.reading = metadata.reading;
  return out;
}

export async function completeTask(
  hass: Hass,
  taskId: string,
  metadata?: CompletionMetadata,
  completedAt?: string,
): Promise<Task> {
  const res = await hass.callWS<{ task: Task }>({
    type: 'home_keeper/complete_task',
    task_id: taskId,
    ...(completedAt ? { completed_at: completedAt } : {}),
    ...metadataMsg(metadata),
  });
  return res.task;
}

/**
 * Amend a recorded completion's metadata (identified by its `ts`). Every metadata
 * key is always sent (blanks omitted) so clearing a field on the backend works:
 * an omitted key clears it server-side.
 */
export async function updateCompletion(
  hass: Hass,
  taskId: string,
  ts: string,
  metadata: CompletionMetadata,
): Promise<Task> {
  const res = await hass.callWS<{ task: Task }>({
    type: 'home_keeper/update_completion',
    task_id: taskId,
    ts,
    ...metadataMsg(metadata),
  });
  return res.task;
}

/**
 * Re-timestamp a recorded completion (back-date or correct it), identified by its
 * current `ts`. Distinct from `updateCompletion`, which edits metadata but never
 * moves the timestamp.
 */
export async function moveCompletion(
  hass: Hass,
  taskId: string,
  oldTs: string,
  newTs: string,
): Promise<Task> {
  const res = await hass.callWS<{ task: Task }>({
    type: 'home_keeper/move_completion',
    task_id: taskId,
    old_ts: oldTs,
    new_ts: newTs,
  });
  return res.task;
}

/**
 * Defer a task's due date to `until` without recording a completion.
 *
 * The wire carries a resolved instant rather than the service's `hours`: the panel
 * turns the chosen preset into a real date before sending, so a month means the same
 * thing here as it does on the button the user pressed.
 */
export async function snoozeTask(hass: Hass, taskId: string, until: string): Promise<Task> {
  const res = await hass.callWS<{ task: Task }>({
    type: 'home_keeper/snooze_task',
    task_id: taskId,
    until,
  });
  return res.task;
}

/**
 * Move one date of a fixed task's schedule to *to*. *occurrence* is the date on the
 * rule (or where a moved date is now); moving it to its own time undoes the move.
 */
export async function moveOccurrence(
  hass: Hass,
  taskId: string,
  occurrence: string,
  to: string,
): Promise<Task> {
  const res = await hass.callWS<{ task: Task }>({
    type: 'home_keeper/move_occurrence',
    task_id: taskId,
    occurrence,
    to,
  });
  return res.task;
}

/**
 * The next dates of a fixed schedule: a stored task's (moves included), or a draft
 * rule's, computed by the same engine that will schedule it. A bad draft rule
 * rejects with the backend's message, which the form shows as is.
 */
export async function upcomingOccurrences(
  hass: Hass,
  source:
    | { taskId: string }
    | { rrule: string; anchor: string; activeSeason?: unknown },
  count = 4,
): Promise<UpcomingOccurrence[]> {
  const res = await hass.callWS<{ occurrences: UpcomingOccurrence[] }>({
    type: 'home_keeper/upcoming_occurrences',
    count,
    ...('taskId' in source
      ? { task_id: source.taskId }
      : {
          rrule: source.rrule,
          anchor: source.anchor,
          ...(source.activeSeason ? { active_season: source.activeSeason } : {}),
        }),
  });
  return res?.occurrences ?? [];
}

/**
 * Advance a task to its next occurrence, logging the skip.
 *
 * A skip is *not* a completion: it never touches `completions`, `last_completed` or
 * any count derived from them. It carries note/who/reading only — no cost or photo,
 * since nothing was bought and there is nothing to show.
 */
export async function skipTask(hass: Hass, taskId: string, metadata?: SkipMetadata): Promise<Task> {
  const msg: Record<string, unknown> = { type: 'home_keeper/skip_task', task_id: taskId };
  const clean = metadataMsg(metadata);
  if (Object.keys(clean).length) msg.metadata = clean;
  const res = await hass.callWS<{ task: Task }>(msg);
  return res.task;
}

/**
 * Set 1 step of a task's checklist to *done* or not done (#658).
 *
 * *done* is the new value, never "the opposite", so 2 people who check the same step
 * get the same result.
 */
export async function checkStep(
  hass: Hass,
  taskId: string,
  stepId: string,
  done: boolean,
): Promise<Task> {
  const res = await hass.callWS<{ task: Task }>({
    type: 'home_keeper/check_step',
    task_id: taskId,
    step_id: stepId,
    done,
  });
  return res.task;
}

/** Save the list of steps of a task. The backend keeps the check of each id it knows. */
export async function saveSteps(
  hass: Hass,
  taskId: string,
  steps: Array<{ id?: string; text: string; indent: 0 | 1 }>,
): Promise<Task> {
  const res = await hass.callWS<{ task: Task }>({
    type: 'home_keeper/update_task',
    task_id: taskId,
    updates: { steps },
  });
  return res.task;
}

/**
 * Move a task's due date to now, independent of its periodic schedule.
 *
 * The mirror of `snoozeTask`: no dialog, no metadata — a single tap says "today,
 * not on its usual date." Like a snooze, this is never a completion.
 */
export async function setDueToday(hass: Hass, taskId: string): Promise<Task> {
  const res = await hass.callWS<{ task: Task }>({
    type: 'home_keeper/set_due_today',
    task_id: taskId,
  });
  return res.task;
}

/** Amend a recorded skip's detail (identified by its `ts`). */
export async function updateSkip(
  hass: Hass,
  taskId: string,
  ts: string,
  metadata: SkipMetadata,
): Promise<Task> {
  const res = await hass.callWS<{ task: Task }>({
    type: 'home_keeper/update_skip',
    task_id: taskId,
    ts,
    metadata: metadataMsg(metadata),
  });
  return res.task;
}

/** Re-date a recorded skip, identified by its current `ts`. */
export async function moveSkip(
  hass: Hass,
  taskId: string,
  oldTs: string,
  newTs: string,
): Promise<Task> {
  const res = await hass.callWS<{ task: Task }>({
    type: 'home_keeper/move_skip',
    task_id: taskId,
    old_ts: oldTs,
    new_ts: newTs,
  });
  return res.task;
}

/** Remove a recorded skip (undo an accidental or regretted skip). */
export async function deleteSkip(hass: Hass, taskId: string, ts: string): Promise<Task> {
  const res = await hass.callWS<{ task: Task }>({
    type: 'home_keeper/delete_skip',
    task_id: taskId,
    ts,
  });
  return res.task;
}

/** Remove a single completion from a task (undo an accidental "done"). */
export async function deleteCompletion(
  hass: Hass,
  taskId: string,
  ts: string,
): Promise<Task> {
  const res = await hass.callWS<{ task: Task }>({
    type: 'home_keeper/delete_completion',
    task_id: taskId,
    ts,
  });
  return res.task;
}

/** Remove a single completion from an appliance's archived task history. */
export async function deleteArchivedCompletion(
  hass: Hass,
  assetId: string,
  taskId: string,
  ts: string,
): Promise<Asset> {
  const res = await hass.callWS<{ asset: Asset }>({
    type: 'home_keeper/delete_archived_completion',
    asset_id: assetId,
    task_id: taskId,
    ts,
  });
  return res.asset;
}

export async function getAssets(hass: Hass): Promise<Asset[]> {
  const res = await hass.callWS<{ assets: Asset[] }>({ type: 'home_keeper/get_assets' });
  // `?? []` because a resolved-but-empty payload is not a rejection, so the caller's
  // `.catch(() => [])` never sees it. The card then held `undefined` behind an
  // `Asset[]` type and `_resolvePartLink` threw on the first task carrying a part
  // source — which is every half of every wear item — blanking the whole card.
  return res?.assets ?? [];
}

export async function addAsset(hass: Hass, asset: Partial<Asset>): Promise<Asset> {
  const res = await hass.callWS<{ asset: Asset }>({
    type: 'home_keeper/add_asset',
    asset,
  });
  return res.asset;
}

export async function updateAsset(
  hass: Hass,
  assetId: string,
  updates: Partial<Asset>,
): Promise<Asset> {
  const res = await hass.callWS<{ asset: Asset }>({
    type: 'home_keeper/update_asset',
    asset_id: assetId,
    updates,
  });
  return res.asset;
}

export async function deleteAsset(hass: Hass, assetId: string): Promise<void> {
  await hass.callWS({ type: 'home_keeper/delete_asset', asset_id: assetId });
}

export async function archiveAsset(hass: Hass, assetId: string): Promise<Asset> {
  const res = await hass.callWS<{ asset: Asset }>({
    type: 'home_keeper/archive_asset',
    asset_id: assetId,
  });
  return res.asset;
}

export async function restoreAsset(hass: Hass, assetId: string): Promise<Asset> {
  const res = await hass.callWS<{ asset: Asset }>({
    type: 'home_keeper/restore_asset',
    asset_id: assetId,
  });
  return res.asset;
}

/** Adjust a part's on-hand spare count by `delta` (clamped at zero server-side). */
export async function adjustPartStock(
  hass: Hass,
  assetId: string,
  partId: string,
  delta: number,
): Promise<Asset> {
  const res = await hass.callWS<{ asset: Asset }>({
    type: 'home_keeper/adjust_part_stock',
    asset_id: assetId,
    part_id: partId,
    delta,
  });
  return res.asset;
}

/** Attach an external link document (manual/warranty/receipt) to an appliance. */
export async function addAssetDocument(
  hass: Hass,
  assetId: string,
  document: Partial<AssetDocument>,
): Promise<Asset> {
  const res = await hass.callWS<{ asset: Asset }>({
    type: 'home_keeper/add_asset_document',
    asset_id: assetId,
    document: { ...document, kind: 'link' },
  });
  return res.asset;
}

/** Detach a document (link or file) from an appliance; the file blob is deleted. */
export async function removeAssetDocument(
  hass: Hass,
  assetId: string,
  documentId: string,
): Promise<Asset> {
  const res = await hass.callWS<{ asset: Asset }>({
    type: 'home_keeper/remove_asset_document',
    asset_id: assetId,
    document_id: documentId,
  });
  return res.asset;
}

/** Edit an existing document: rename it, or (for a link) change its URL. A file's
 *  blob is immutable here, so only its display name is editable. */
export async function updateAssetDocument(
  hass: Hass,
  assetId: string,
  documentId: string,
  changes: { name?: string; url?: string },
): Promise<Asset> {
  const res = await hass.callWS<{ asset: Asset }>({
    type: 'home_keeper/update_asset_document',
    asset_id: assetId,
    document_id: documentId,
    changes,
  });
  return res.asset;
}

/** Mint a short-lived signed URL the browser can open for a file document. */
export async function signDocumentUrl(
  hass: Hass,
  assetId: string,
  documentId: string,
): Promise<string> {
  const res = await hass.callWS<{ url: string }>({
    type: 'home_keeper/sign_document_url',
    asset_id: assetId,
    document_id: documentId,
  });
  return res.url;
}

/** Progress of an in-flight upload, reported to `UploadOptions.onProgress`. */
export interface UploadProgress {
  /** Bytes of the request body sent so far. */
  loaded: number;
  /** Total bytes to send; 0 when the browser can't compute it. */
  total: number;
  /** No byte counts available (yet) — show an indeterminate bar. */
  indeterminate: boolean;
  /** The body is fully sent and we're now waiting on the server to store it. */
  sent: boolean;
}

/** Per-request upload options: progress reporting and cancellation. */
export interface UploadOptions {
  onProgress?: (progress: UploadProgress) => void;
  signal?: AbortSignal;
}

/** An upload failure, tagged with the HTTP status and whether Home Keeper (vs a proxy
 *  in front of HA) produced the message. `aborted` marks a user cancellation (nothing
 *  to report); `bytesSent` is how far the body got, which distinguishes a connection
 *  dropped *mid-body* (a proxy's size limit) from one that never opened. */
export interface UploadError extends Error {
  status?: number;
  serverMessage?: boolean;
  aborted?: boolean;
  bytesSent?: number;
}

/**
 * POST a multipart body to a Home Keeper upload view, reporting byte progress.
 *
 * Deliberately `XMLHttpRequest` and not `fetch`: the Fetch spec exposes progress only
 * for the *response* body, so a `fetch` upload is a black box until it finishes. (The
 * `ReadableStream` + `duplex: 'half'` workaround is Chromium-only and needs HTTP/2 or
 * HTTPS — no good for a panel plenty of people open over plain http on the LAN.)
 * `xhr.upload.onprogress` is still the only portable way to drive a progress bar.
 *
 * No `xhr.timeout` is set (0 = none) on purpose: a 20 MB upload over a slow WAN link
 * must not be killed by a client-side timer. Cancellation is explicit, via `signal`.
 */
function postUpload<T>(
  url: string,
  token: string | undefined,
  body: FormData,
  opts?: UploadOptions,
): Promise<T> {
  return new Promise<T>((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    let bytesSent = 0;

    const fail = (message: string, extra: Partial<UploadError> = {}): void => {
      const error = new Error(message) as UploadError;
      error.bytesSent = bytesSent;
      Object.assign(error, extra);
      reject(error);
    };

    xhr.open('POST', url, true);
    // Unlike fetch's options object, headers can only be set after open().
    if (token) xhr.setRequestHeader('Authorization', `Bearer ${token}`);
    // Leave responseType as text: the proxy detection below relies on JSON.parse
    // *throwing* for a non-JSON error body. Setting 'json' would silently null it out.

    // Always tracked, even with no onProgress callback: `bytesSent` is what tells a
    // failed upload apart from one cut off mid-body (a proxy's size limit).
    xhr.upload.addEventListener('progress', (e) => {
      bytesSent = e.loaded;
      opts?.onProgress?.({
        loaded: e.loaded,
        total: e.lengthComputable ? e.total : 0,
        indeterminate: !e.lengthComputable,
        sent: false,
      });
    });
    // The last byte is on the wire, but the server still has to validate the bytes,
    // write the blob and save the store — a real pause for a large file. Flag it so
    // the UI can say "saving" instead of sitting at 100% looking hung.
    xhr.upload.addEventListener('load', () => {
      opts?.onProgress?.({ loaded: bytesSent, total: bytesSent, indeterminate: true, sent: true });
    });

    xhr.addEventListener('load', () => {
      if (xhr.status >= 200 && xhr.status < 300) {
        try {
          resolve(JSON.parse(xhr.responseText) as T);
        } catch {
          fail(`Upload failed (${xhr.status})`, { status: xhr.status, serverMessage: false });
        }
        return;
      }
      // Only a JSON {message} is a real Home Keeper error. A non-JSON body (e.g. an
      // nginx HTML "413 Request Entity Too Large") means something *in front of* HA
      // rejected the upload — surface that distinctly so the panel can guide the user.
      let detail = '';
      try {
        detail = (JSON.parse(xhr.responseText) as { message?: string }).message ?? '';
      } catch {
        /* non-JSON body (a proxy's error page) — leave detail empty */
      }
      fail(detail || `Upload failed (${xhr.status})`, {
        status: xhr.status,
        serverMessage: !!detail,
      });
    });

    // A transport-level failure has no status. Whether the body was still in flight
    // tells the panel whether to suspect a proxy body limit that cut the connection.
    xhr.addEventListener('error', () => {
      fail(`Upload failed (${xhr.status || 0})`, { status: xhr.status || 0, serverMessage: false });
    });
    xhr.addEventListener('abort', () => {
      fail('Upload canceled', { aborted: true });
    });

    if (opts?.signal) {
      if (opts.signal.aborted) {
        fail('Upload canceled', { aborted: true });
        return;
      }
      opts.signal.addEventListener('abort', () => xhr.abort(), { once: true });
    }

    xhr.send(body);
  });
}

/**
 * Read the bearer token for an upload, refreshing it first when it has expired.
 *
 * `hass.auth.data.access_token` is the cached token. Home Assistant expires an access
 * token after about 30 minutes, and the websocket refreshes it only when it
 * reconnects — so a panel open longer than that holds a live socket beside a dead
 * token. Every other panel operation rides the websocket and keeps working; only the
 * upload, which is the one plain HTTP call, fails with a 401 (issue #352). Read the
 * `accessToken` getter after a refresh instead of the cached field.
 *
 * A failed refresh is not fatal here: send whatever token there is and let the server
 * decide, so a transient refresh failure reports the real HTTP status.
 */
function currentToken(hass: Hass): string | undefined {
  return hass.auth?.accessToken ?? hass.auth?.data?.access_token;
}

async function refreshedToken(hass: Hass): Promise<string | undefined> {
  try {
    await hass.auth?.refreshAccessToken?.();
  } catch {
    /* fall through with the token we have */
  }
  return currentToken(hass);
}

/**
 * POST an upload with a fresh token, retrying once on a 401.
 *
 * The `expired` check above closes the common case, but the token can also expire
 * between that check and the request, or after a clock change. One retry with a
 * forced refresh covers that. The retry re-sends the body from the start, so progress
 * restarts at 0% — a rare event, and better than a failed upload.
 *
 * The request is opened synchronously when the token is good, so a caller can still
 * see the `XMLHttpRequest` in the same tick. Only a refresh puts a turn in front.
 */
function postUploadAuthed<T>(
  hass: Hass,
  url: string,
  body: FormData,
  opts?: UploadOptions,
): Promise<T> {
  const send = (token: string | undefined): Promise<T> => postUpload<T>(url, token, body, opts);
  const first =
    hass.auth?.expired && hass.auth.refreshAccessToken
      ? refreshedToken(hass).then(send)
      : send(currentToken(hass));

  return first.catch((err: unknown) => {
    const failure = err as UploadError;
    // Only an expired token is worth a second attempt. An abort is the user's
    // choice, and any other status is a real answer from the server.
    if (failure.status !== 401 || failure.aborted || !hass.auth?.refreshAccessToken) throw err;
    if (opts?.signal?.aborted) throw err;
    return refreshedToken(hass).then(send);
  });
}

/** Build the multipart body shared by both upload views. */
function uploadBody(file: File, name?: string): FormData {
  const body = new FormData();
  body.append('file', file, file.name);
  if (name) body.append('name', name);
  return body;
}

/**
 * Upload a file document to an appliance via the Home Keeper HTTP view. The binary
 * can't ride the websocket, so this POSTs multipart with the auth token. `documentId`
 * is a client-minted uuid that becomes the document's id. Returns the updated asset.
 */
export async function uploadAssetDocument(
  hass: Hass,
  assetId: string,
  documentId: string,
  file: File,
  name?: string,
  opts?: UploadOptions,
): Promise<Asset> {
  const res = await postUploadAuthed<{ asset: Asset }>(
    hass,
    `/api/home_keeper/document/${assetId}/${documentId}`,
    uploadBody(file, name),
    opts,
  );
  return res.asset;
}

/**
 * Upload (or replace) a part's single attached file via the Home Keeper HTTP view.
 * The binary can't ride the websocket, so this POSTs multipart with the auth token —
 * same shape as `uploadAssetDocument`, keyed by the part's own id instead of a
 * client-minted document id (a part has exactly one file slot).
 *
 * Returns just the updated **part** (not the whole asset): the caller has an
 * in-progress edit draft covering every part in the form, and syncing the whole
 * `parts` array from the server would stomp any unsaved edits to sibling parts. The
 * caller grafts only this part's `file_*` fields into its draft by id.
 */
export async function uploadPartFile(
  hass: Hass,
  assetId: string,
  partId: string,
  file: File,
  name?: string,
  opts?: UploadOptions,
): Promise<Part> {
  const res = await postUploadAuthed<{ part: Part }>(
    hass,
    `/api/home_keeper/part_document/${assetId}/${partId}`,
    uploadBody(file, name),
    opts,
  );
  return res.part;
}

/** Detach a part's attached file; its on-disk blob is deleted. */
export async function removePartFile(
  hass: Hass,
  assetId: string,
  partId: string,
): Promise<Asset> {
  const res = await hass.callWS<{ asset: Asset }>({
    type: 'home_keeper/remove_part_file',
    asset_id: assetId,
    part_id: partId,
  });
  return res.asset;
}

/** Mint a short-lived signed URL the browser can open for a part's attached file. */
export async function signPartFileUrl(
  hass: Hass,
  assetId: string,
  partId: string,
): Promise<string> {
  const res = await hass.callWS<{ url: string }>({
    type: 'home_keeper/sign_part_file_url',
    asset_id: assetId,
    part_id: partId,
  });
  return res.url;
}

/**
 * Upload a photo to a task (#399) via the Home Keeper HTTP view. *photoId* is a
 * client-minted uuid that becomes the photo's id. Returns the updated task.
 */
export async function uploadTaskPhoto(
  hass: Hass,
  taskId: string,
  photoId: string,
  file: File,
  opts?: UploadOptions,
): Promise<Task> {
  const res = await postUploadAuthed<{ task: Task }>(
    hass,
    `/api/home_keeper/task_photo/${taskId}/${photoId}`,
    uploadBody(file),
    opts,
  );
  return res.task;
}

/** Remove a photo from a task; its files are deleted. Returns the updated task. */
export async function removeTaskPhoto(
  hass: Hass,
  taskId: string,
  photoId: string,
): Promise<Task> {
  const res = await hass.callWS<{ task: Task }>({
    type: 'home_keeper/remove_task_photo',
    task_id: taskId,
    photo_id: photoId,
  });
  return res.task;
}

/** Make a photo the cover (the first photo) of its task. Returns the updated task. */
export async function setTaskPhotoCover(
  hass: Hass,
  taskId: string,
  photoId: string,
): Promise<Task> {
  const res = await hass.callWS<{ task: Task }>({
    type: 'home_keeper/set_task_photo_cover',
    task_id: taskId,
    photo_id: photoId,
  });
  return res.task;
}

/** One photo to sign: the original, or with `thumb` the small copy. */
export interface TaskPhotoRef {
  task_id: string;
  photo_id: string;
  thumb: boolean;
}

/** Sign many task photo URLs in one round trip. A gone photo gets `url: null`. */
export async function signTaskPhotoUrls(
  hass: Hass,
  photos: TaskPhotoRef[],
): Promise<Array<TaskPhotoRef & { url: string | null }>> {
  const res = await hass.callWS<{ urls: Array<TaskPhotoRef & { url: string | null }> }>({
    type: 'home_keeper/sign_task_photo_urls',
    photos,
  });
  return res.urls;
}

/** Fetch the portable document plus a ready-to-save YAML file. */
export async function exportData(
  hass: Hass,
  // Home Keeper sections and companion domains. Leave it out for every section: the
  // backend reads an empty list the same way.
  include?: string[],
): Promise<{ document: PortableDocument; yaml: string }> {
  return hass.callWS<{ document: PortableDocument; yaml: string }>({
    type: 'home_keeper/export_data',
    ...(include ? { include } : {}),
  });
}

/** An HTTP reply that is not a success, with the message of the backend if it sent one. */
export class TransferHttpError extends Error {
  status: number;
  /** True when *message* is the text of the backend, in the user's language. */
  serverMessage: boolean;
  constructor(message: string, status: number, serverMessage = false) {
    super(message);
    this.status = status;
    this.serverMessage = serverMessage;
  }
}

async function failure(res: Response): Promise<TransferHttpError> {
  let detail = '';
  try {
    detail = ((await res.json()) as { message?: string }).message ?? '';
  } catch {
    /* not JSON: a proxy's error page */
  }
  return new TransferHttpError(detail || `HTTP ${res.status}`, res.status, !!detail);
}

/**
 * Download a bundle (a zip file) from the bundle export view.
 *
 * A bundle is binary and can be larger than a websocket message, so it comes over
 * HTTP with the bearer token, like an upload. A 401 gets 1 retry with a fresh token.
 * The file name comes from the `Content-Disposition` header, else *fallback*.
 */
export async function exportBundle(
  hass: Hass,
  include: string[],
  fallback: string,
): Promise<{ blob: Blob; filename: string }> {
  const url = `/api/home_keeper/export_bundle?include=${encodeURIComponent(include.join(','))}`;
  const send = (token: string | undefined): Promise<Response> =>
    fetch(url, { headers: token ? { Authorization: `Bearer ${token}` } : {} });
  let res = await send(
    hass.auth?.expired && hass.auth.refreshAccessToken
      ? await refreshedToken(hass)
      : currentToken(hass),
  );
  if (res.status === 401 && hass.auth?.refreshAccessToken) {
    res = await send(await refreshedToken(hass));
  }
  if (!res.ok) throw await failure(res);
  const disposition = res.headers.get('Content-Disposition') ?? '';
  const match = /filename\*?=(?:UTF-8'')?"?([^";]+)"?/i.exec(disposition);
  const filename = match ? decodeURIComponent(match[1]) : fallback;
  return { blob: await res.blob(), filename };
}

/**
 * Send a chosen file to the import upload view: a bundle, or a YAML file too large
 * for a websocket message. The reply is the same report as `importData` returns.
 */
export async function importUpload(
  hass: Hass,
  file: File,
  opts: { dryRun?: boolean; match?: 'auto' | 'none'; includeSettings?: boolean } = {},
): Promise<ImportReport> {
  const body = new FormData();
  body.append('dry_run', opts.dryRun ? 'true' : 'false');
  body.append('match', opts.match ?? 'auto');
  body.append('include_settings', opts.includeSettings ? 'true' : 'false');
  body.append('file', file, file.name);
  return postUploadAuthed<ImportReport>(hass, '/api/home_keeper/import_upload', body);
}

/**
 * Plan an import and, unless `dryRun`, apply it.
 *
 * The preview and the real import are the same call with one flag flipped, so what
 * the preview shows is what the import does. A second code path for the preview
 * could only ever be a second thing to keep in step with this one.
 */
export async function importData(
  hass: Hass,
  // A parsed document, or the whole file as text. The panel sends text and lets the
  // backend read it, so the browser carries no YAML parser of its own.
  document: PortableDocument | string,
  opts: { dryRun?: boolean; match?: 'auto' | 'none'; includeSettings?: boolean } = {},
): Promise<ImportReport> {
  return hass.callWS<ImportReport>({
    type: 'home_keeper/import_data',
    document,
    dry_run: !!opts.dryRun,
    match: opts.match ?? 'auto',
    include_settings: !!opts.includeSettings,
  });
}

/** Fetch the appliance report plus a ready-to-save CSV. */
export async function exportApplianceReport(
  hass: Hass,
): Promise<{ report: ApplianceReport; csv: string }> {
  return hass.callWS<{ report: ApplianceReport; csv: string }>({
    type: 'home_keeper/export_appliance_report',
  });
}

/**
 * Map every config entry id to its integration domain. Used to resolve a
 * device's brand logo (`brands.home-assistant.io`) for the device chip.
 */
export async function getEntryDomains(hass: Hass): Promise<Record<string, string>> {
  const entries = await hass.callWS<{ entry_id: string; domain: string }[]>({
    type: 'config_entries/get',
  });
  const map: Record<string, string> = {};
  for (const e of entries) map[e.entry_id] = e.domain;
  return map;
}

/**
 * Set of config entry ids that are currently *loaded*. Used to detect orphaned
 * managed tasks: a managed task whose owning `config_entry_id` is not in this set
 * (uninstalled, disabled, or failing to set up) is no longer protected and can be
 * cleaned up by the user.
 */
export async function getLoadedEntryIds(hass: Hass): Promise<Set<string>> {
  const entries = await hass.callWS<{ entry_id: string; state: string }[]>({
    type: 'config_entries/get',
  });
  const ids = new Set<string>();
  for (const e of entries) if (e.state === 'loaded') ids.add(e.entry_id);
  return ids;
}

// ── declarative companions ───────────────────────────────────────────────────

/** All stored declarative-companion specs for the Settings → Companions section. */
export async function listDeclarativeCompanions(
  hass: Hass,
): Promise<DeclarativeCompanion[]> {
  const res = await hass.callWS<{ companions: DeclarativeCompanion[] }>({
    type: 'home_keeper/list_declarative_companions',
  });
  return res?.companions ?? [];
}

/** Create a new declarative-companion spec. Server validates + assigns the id. */
export async function addDeclarativeCompanion(
  hass: Hass,
  companion: Partial<DeclarativeCompanion>,
): Promise<DeclarativeCompanion> {
  const res = await hass.callWS<{ companion: DeclarativeCompanion }>({
    type: 'home_keeper/add_declarative_companion',
    companion,
  });
  return res.companion;
}

/**
 * Update fields of a stored spec by id. Any subset of the spec's fields may be sent.
 *
 * The spec id rides as `companion_id`, never as `id`: the websocket client stamps
 * the connection's own message id over an `id` key, so a spec id sent under that
 * name is silently replaced by an integer before it leaves the browser.
 */
export async function updateDeclarativeCompanion(
  hass: Hass,
  id: string,
  updates: Partial<DeclarativeCompanion>,
): Promise<DeclarativeCompanion> {
  const res = await hass.callWS<{ companion: DeclarativeCompanion }>({
    type: 'home_keeper/update_declarative_companion',
    companion_id: id,
    updates,
  });
  return res.companion;
}

/** Remove a spec and every managed task it materialized. `companion_id` for the
 *  reason `updateDeclarativeCompanion` gives. */
export async function deleteDeclarativeCompanion(
  hass: Hass,
  id: string,
): Promise<void> {
  await hass.callWS({
    type: 'home_keeper/delete_declarative_companion',
    companion_id: id,
  });
}

/** The shipped presets the panel offers under "Add from preset". */
export async function listDeclarativePresets(
  hass: Hass,
): Promise<DeclarativeCompanionPreset[]> {
  const res = await hass.callWS<{ presets: DeclarativeCompanionPreset[] }>({
    type: 'home_keeper/list_declarative_presets',
  });
  return res?.presets ?? [];
}

/**
 * Live-preview a spec against the current entity registry. Returns matched
 * entities (up to 10) plus a total count, and surfaces the 500-match hard cap
 * via `over_cap`. Never writes.
 */
export async function previewDeclarativeCompanion(
  hass: Hass,
  companion: Partial<DeclarativeCompanion>,
): Promise<DeclarativeCompanionPreviewResult> {
  return hass.callWS<DeclarativeCompanionPreviewResult>({
    type: 'home_keeper/preview_declarative_companion',
    companion,
  });
}

/**
 * The entity keys of one integration, with a count and an example entity for each.
 * Home Assistant shows no `translation_key` on any screen, so the companion dialog
 * lists these for the user to pick from.
 */
export async function listEntityKeys(
  hass: Hass,
  integration: string,
  domain?: string,
): Promise<EntityKeyList> {
  const res = await hass.callWS<EntityKeyList>({
    type: 'home_keeper/list_entity_keys',
    integration,
    domain: domain || null,
  });
  return { keys: res?.keys ?? [], without_key: res?.without_key ?? 0 };
}

/**
 * The distinct `platform` values in the entity registry, sorted. Feeds the
 * Add-declarative-companion dialog's integration-picker autocomplete.
 */
export async function listInstalledIntegrations(hass: Hass): Promise<string[]> {
  const res = await hass.callWS<{ integrations: string[] }>({
    type: 'home_keeper/installed_integrations',
  });
  return res?.integrations ?? [];
}
