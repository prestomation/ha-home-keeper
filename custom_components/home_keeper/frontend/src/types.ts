// `triggered` is a condition-driven task with no schedule: its `next_due` is its
// state (absent/null = dormant, a timestamp = armed/due-now). Owned by another
// integration; rendered read-only in the panel. See docs/INTEGRATING.md.
// `one-off` is a user-scheduled do-once task: it carries a `due` date and goes
// dormant (next_due null) once completed, landing in the panel's Completed section.
// `sensor` is a sensor-based task: Home Keeper derives its armed/dormant state from
// a bound entity (see `SensorBinding`). Like `triggered`, its `next_due` is
// its state; the user creates it and the backend watcher arms it.
export type RecurrenceType =
  | 'floating'
  | 'fixed'
  | 'triggered'
  | 'one-off'
  | 'sensor'
  // A counted wear item's use task. Never due, never armed: each completion counts
  // one use, and the replacement task beside it is what comes due.
  | 'use';
export type Unit = 'days' | 'weeks' | 'months';
/** A wear part's replacement unit. `uses` counts completions of a generated use task
 *  instead of measuring time, and is deliberately not a `Unit` — a task can never
 *  have a cadence measured in uses. */
export type PartReplaceUnit = Unit | 'uses';
/** What a wear part's generated maintenance task is called. A wear item is not always
 *  replaced: a jacket is renewed, a chain is cleaned, a blade is sharpened. */
export type PartAction =
  | 'replace'
  | 'clean'
  | 'service'
  | 'renew'
  | 'sharpen'
  | 'rotate'
  | 'inspect';
export type Freq = 'DAILY' | 'WEEKLY' | 'MONTHLY' | 'YEARLY';
/** One moved date of a fixed schedule (`moved_occurrences`). */
export interface MovedOccurrence {
  from: string;
  to: string;
}
/** One row of `home_keeper/upcoming_occurrences`: a date, and where it moved from. */
export interface UpcomingOccurrence {
  start: string;
  moved_from: string | null;
}
/** `state` compares the entity's state *string* rather than a number, which is what
 *  makes a binary sensor usable (`on`/`off` has no numeric reading). Not binary-only:
 *  any state-y entity works, e.g. `vacuum.x === 'docked'`. `availability` reads no
 *  value at all — the entity reporting `unavailable`/`unknown`, or leaving the state
 *  machine, is itself the condition. `template` renders a Jinja template against the
 *  bound entity and holds while it is true — the mode for a condition the other four
 *  cannot say, such as "this entity has not reported for 24 hours". */
export type SensorMode = 'usage' | 'threshold' | 'state' | 'availability' | 'template';
export type SensorComparison = '>=' | '<=' | '>' | '<' | '==' | '!=';

/** How a usage task's meter target combines with its time backstop: `any` (the
 *  default) = whichever comes first, `all` = both must be met. */
export type SensorCombinator = 'any' | 'all';

/** The entity binding of a sensor-based task. Only the keys relevant to
 *  `mode` are present: `target` for usage; `comparison`/`value` for threshold;
 *  `state` for state. `baseline` (usage) is the reading at creation / last completion,
 *  stamped by the backend watcher. `attribute` reads an entity attribute instead
 *  of the state. `also_every` is the usage task's optional **time backstop** — the
 *  "or every 6 months" half of a real service interval, measured from the last
 *  completion — and `unit` labels the meter ("300 h" rather than a bare "300").
 *  `for_seconds` makes the condition hold before the task arms, and `clear_on_recover`
 *  clears an armed task when the condition goes away instead of waiting for it to be
 *  completed by hand; both belong to the edge-driven modes (threshold, state,
 *  availability and template) and neither applies to a usage meter. An `availability`
 *  binding carries no condition key of its own — `entity_id` (with an optional
 *  `attribute`) is the whole binding. A `template` binding holds its whole condition
 *  in `template` and takes no `attribute`: it reads `attributes.<key>` itself. */
export interface SensorBinding {
  entity_id: string;
  mode: SensorMode;
  attribute?: string;
  target?: number;
  baseline?: number;
  unit?: string;
  also_every?: { interval: number; unit: Unit };
  combinator?: SensorCombinator;
  comparison?: SensorComparison;
  value?: number;
  state?: string;
  template?: string;
  for_seconds?: number;
  clear_on_recover?: boolean;
}

/** How a task captures per-completion detail when marked done:
 *  `none` = one-tap; `optional` = a details dialog, all fields optional;
 *  `required` = the dialog with `completion_required_fields` mandatory. */
export type CompletionDetail = 'none' | 'optional' | 'required';

/** One recorded completion. `ts` is the identity (ISO timestamp); the rest is the
 *  optional per-completion metadata (note / cost / photo id / who — a person id). */
export interface Completion {
  ts: string;
  note?: string;
  cost?: number;
  photo?: string;
  who?: string;
  /** The bound sensor's value when a sensor task was completed — "the odometer read
   *  45,000". Captured by the backend rather than typed, and correctable from the
   *  history row; on a usage task, editing it on the latest completion re-anchors
   *  the meter. Absent on non-sensor tasks and on history predating the feature. */
  reading?: number;
  /** The ids of the steps that were checked, and how many steps counted. A step with
   *  sub-steps does not count. Absent on an entry of a task that had no steps. */
  steps_checked?: string[];
  steps_total?: number;
  /** The ids of the steps with sub-steps that were checked. */
  steps_groups_checked?: string[];
}

/**
 * One logged skip — an occurrence deliberately passed over.
 *
 * Shaped like a `Completion` and shown beside them in history, but kept in its own
 * list because it is the record of *not* doing the thing: it never counts toward the
 * completion tally or the cadence average, and never becomes "last done". Carries no
 * `cost` or `photo` — nothing was bought and there is nothing to show.
 */
export interface Skip {
  ts: string;
  note?: string;
  who?: string;
  /** The bound sensor's value when a usage task was skipped. Skipping resets the
   *  meter just as completing does, so this is the reading the next interval counts
   *  from. */
  reading?: number;
  /** The ids of the steps that were checked, and how many steps counted. A step with
   *  sub-steps does not count. Absent on an entry of a task that had no steps. */
  steps_checked?: string[];
  steps_total?: number;
  /** The ids of the steps with sub-steps that were checked. */
  steps_groups_checked?: string[];
}

/** The ownership fields a managed task and a managed appliance share. Split out
 *  because an appliance is never completed, so the two `completion_*` fields below
 *  belong to the task shape alone — an appliance that carried them would be
 *  describing an action it has not got. */
export interface ManagedByBase {
  integration: string;
  display_name: string;
  /** Which fields the owner writes. The panel drops each one from its forms. On an
   *  appliance `parts` is structural: the part list and every owner key on a part
   *  are read-only, while the stock counts stay the user's. */
  locked_fields?: string[];
  icon?: string;
  config_entry_id?: string;
  deletion_protected?: boolean;
}

/** Ownership block set by an integration at task-creation time. Home Keeper
 *  inspects this (unlike the opaque `source`) to enforce UI behavior. */
export interface ManagedBy extends ManagedByBase {
  completion_prompt?: string;
  // The task can't be completed from Home Keeper (it's cleared by its source). The
  // panel hides the "Done" action and shows `completion_prompt` to explain. Used by
  // problem-sensor-synced tasks, which clear when the originating integration
  // resolves the underlying problem.
  completion_blocked?: boolean;
}

export interface Task {
  id: string;
  name: string;
  notes?: string;
  recurrence_type: RecurrenceType;
  // Absent on triggered tasks (no schedule). Present for floating/fixed.
  interval?: number;
  unit?: Unit;
  /** Legacy fixed-schedule fields. The store converts them to `rrule` on load, so a
   *  stored task no longer carries them; the form still derives them from the rule
   *  to drive its Repeats and Every controls. */
  freq?: Freq;
  /** A fixed task's schedule: an RFC 5545 RRULE body, e.g. `FREQ=WEEKLY;BYDAY=TU,FR`.
   *  The day buttons and the Repeats/Every controls read and write it; see rrule.ts. */
  rrule?: string;
  /** Single dates of a fixed schedule moved off the rule. `from` is the date on the
   *  rule, `to` where it is now. */
  moved_occurrences?: MovedOccurrence[];
  anchor?: string;
  // The chosen due date for a one-off task (absent on other kinds).
  due?: string;
  // The numeric-sensor binding for a sensor-based task (absent on other kinds).
  sensor?: SensorBinding | null;
  device_id?: string | null;
  area_id?: string | null;
  enabled?: boolean;
  last_completed?: string | null;
  next_due?: string;
  completions?: Completion[];
  skips?: Skip[];
  // Per-task completion-capture mode (default `none` = one-tap done).
  completion_detail?: CompletionDetail;
  // An HA tag (NFC/RFID) bound to this task: scanning it records a completion.
  // Null/absent = no tag.
  tag_id?: string | null;
  // When true (and a tag is bound), the task can *only* be completed by scanning
  // that tag — the UI's Done action is blocked and explains why.
  require_tag_scan?: boolean;
  // How long Snooze moves this task, in whole hours. The snooze dialog opens on it
  // and a notification's Snooze button uses it. Null/absent = the usual lengths.
  snooze_hours?: number | null;
  active_season?: Array<{ start: string; end: string }> | { start: string; end: string } | null;
  // Which metadata fields a `required` task makes mandatory. The panel gates a
  // required completion by reading this list (not a hard-coded field), so a future
  // per-field editor only needs to populate it.
  completion_required_fields?: string[];
  // HA label-registry ids attached directly to this task. The dashboard card can
  // filter by label, matching a task via its own labels or those on its device/area.
  labels?: string[];
  // References to appliance links the dashboard card surfaces on this task's row:
  // each pair points at an appliance document of kind `link` or a metadata entry of
  // type `link`. The card resolves them to a live name/URL and silently drops any
  // that no longer exist. Empty / absent = show none (the default).
  card_links?: { asset_id: string; entry_id: string }[];
  // Integration-provided metadata chips rendered in both the panel task list and the
  // dashboard card. Each chip has a label (required), an optional mdi: icon, and an
  // optional http(s) URL (clickable if present). Set by integrations via add_task /
  // update_task; not user-editable in the panel.
  task_chips?: { label: string; icon?: string; url?: string }[];
  // Provenance for tasks derived/owned by another source (e.g. an appliance wear
  // part, or a synced `device_class: problem` binary sensor). Such tasks are managed
  // by their source, so the panel hides edit/delete — EXCEPT a consumable link
  // (`parts`, or an old `part.manual`), which the user owns: completing it consumes
  // spares, but it stays fully editable/deletable like any user task.
  source?: {
    // `role` tells the two halves of a counted wear item apart. An **absent** role
    // reads as `replace`, which is what every part-derived task written before
    // counted wear items existed carries.
    part?: {
      asset_id: string;
      part_id: string;
      manual?: boolean;
      role?: 'use' | 'replace';
      // How much of the part one completion takes off the count. Absent means the
      // part's own `consume_quantity` decides, which is the link every task written
      // before a per-task quantity existed carries.
      quantity?: number;
    };
    // The consumable parts a user linked to this task (#493). A completion draws
    // each one off its own stock. `utils.consumableLinks` is the 1 reader: it also
    // reads a task stored before the list, which keeps its 1 link in a manual `part`.
    parts?: PartLink[];
    problem_sensor?: { entity_id: string };
    // The declarative companion that materialized this task. `spec_id` is
    // the dedupe key the reconciler owns; the panel reads it to find the companion and
    // offer its editor in place of the task's own (see `panel-declarative.ts`).
    declarative_companion?: {
      spec_id: string;
      entity_registry_id?: string;
      entity_id?: string;
    };
    buy?: { asset_id: string; part_id: string };
  } | null;
  // Well-known ownership block that Home Keeper inspects. See docs/INTEGRATING.md §6.
  managed_by?: ManagedBy | null;
  // Uploaded photos (#399), at most 6. The first is the cover. Upload-only: the
  // task form never sends this field, and the backend ignores it if it does.
  photos?: TaskPhoto[];
  // The checklist (#658), in order. `api.checkStep` changes 1 check. An update sends
  // only the ids, the texts and the indents.
  steps?: TaskStep[];
}

/** 1 step of a task's checklist. Done and Skip clear `done` for the next time. */
export interface TaskStep {
  id: string;
  text: string;
  done: boolean;
  /** 1 makes the step a sub-step of the step above it. Absent is 0. */
  indent?: 0 | 1;
}

/** A photo on a task. The bytes are served through a short-lived signed URL (see
 *  `api.signTaskPhotoUrls`), the original or a small JPEG thumbnail. */
export interface TaskPhoto {
  id: string;
  name: string;
  filename: string;
  content_type: string;
  size: number;
  created?: string;
}

export interface HassDevice {
  id: string;
  name?: string;
  name_by_user?: string | null;
  manufacturer?: string | null;
  model?: string | null;
  serial_number?: string | null;
  area_id?: string | null;
  primary_config_entry?: string | null;
  config_entries?: string[];
  // HA label-registry ids applied to this device (Settings → Devices). A task
  // attached to a labelled device inherits the device's labels for card filtering.
  labels?: string[];
}

export interface HassArea {
  area_id: string;
  name: string;
  // HA label-registry ids applied to this area; inherited by a task's effective area.
  labels?: string[];
}

/** Minimal shape of a Home Assistant label-registry entry (only what the card reads). */
export interface HassLabel {
  label_id: string;
  name: string;
  color?: string | null;
  icon?: string | null;
}

/** Minimal shape of a Home Assistant entity state (only what the card reads). */
export interface HassEntity {
  entity_id: string;
  state: string;
  last_updated: string;
  attributes: Record<string, unknown>;
}

export interface Hass {
  callWS<T = unknown>(msg: Record<string, unknown>): Promise<T>;
  devices?: Record<string, HassDevice>;
  areas?: Record<string, HassArea>;
  labels?: Record<string, HassLabel>;
  states?: Record<string, HassEntity>;
  language?: string;
  // Home Assistant's own translations. The panel reads only an integration's title
  // with it (`component.<domain>.title`), and gets `''` for a key it has not loaded.
  localize?: (key: string) => string;
  // The instance's configured currency, used to format a completion's cost, and its
  // language, which the backend formats the shopping-list lines in.
  // `time_zone` is the zone the panel reads and writes times in (see `setTimeZone`).
  config?: {
    currency?: string;
    language?: string;
    time_zone?: string;
    // The addresses HA is set to be reached at, and its country. A QR label prints
    // the external URL first, and the country picks the first label sheet.
    external_url?: string | null;
    internal_url?: string | null;
    country?: string | null;
  };
  // Auth token, used to POST a document upload to the Home Keeper HTTP view with an
  // Authorization header (the real `hass` object exposes this; we under-declare it).
  //
  // `data.access_token` is the *cached* token and it goes stale: Home Assistant mints
  // an access token that lives about 30 minutes, and the websocket refreshes it only
  // when it reconnects. A panel left open longer than that keeps a live socket beside
  // an expired cached token, so websocket work keeps going while an HTTP upload gets
  // a 401. Read `accessToken` after `refreshAccessToken()` instead — see `api.ts`.
  auth?: {
    data?: { access_token?: string };
    accessToken?: string;
    expired?: boolean;
    refreshAccessToken?: () => Promise<void>;
    // The bridge to a Home Assistant companion app. Home Assistant sets it only in
    // the iOS and the Android app (`qr-labels.isCompanionApp`).
    external?: unknown;
  };
  // The signed-in user. The panel reads `is_admin` for its view-only mode. The card
  // reads it because Home Assistant refuses a non-admin subscription to a custom
  // event and logs an error for each refusal.
  user?: { is_admin?: boolean };
  // The live websocket connection; used by the card to subscribe to the
  // `home_keeper_task_completed` event so it refreshes when a task is completed
  // from another surface (the panel, a device button, or an automation).
  connection?: {
    subscribeEvents<T = unknown>(
      callback: (event: T) => void,
      eventType: string,
    ): Promise<() => void>;
    // A websocket subscription command. `data-subscription.ts` uses it.
    subscribeMessage?<T = unknown>(
      callback: (message: T) => void,
      msg: Record<string, unknown>,
      options?: { resubscribe?: boolean },
    ): Promise<() => void>;
    // `ready` comes after each reconnect.
    addEventListener?(type: 'ready', callback: () => void): void;
    removeEventListener?(type: 'ready', callback: () => void): void;
  };
  // The entity registry entries that the frontend has. The card finds the Home
  // Keeper to-do list here, also when the user renamed its entity id.
  entities?: Record<string, { entity_id: string; platform?: string }>;
}

export type AssetKind = 'virtual' | 'existing';
export type PartType = 'consumable' | 'wear';

/** 1 consumable link on a task: the part, and what 1 completion takes of it. Absent
 *  `quantity` means the part's own `consume_quantity` decides. */
export interface PartLink {
  asset_id: string;
  part_id: string;
  quantity?: number;
}
export type MetadataType = 'text' | 'link' | 'date';
export type DocumentKind = 'link' | 'file';

/** A document attached to an appliance: an external `link` (a URL) or an uploaded
 *  `file` (PDF/image) stored locally and served back through the document HTTP view.
 *  For a `file`, `filename`/`content_type`/`size` are backend-managed and the bytes
 *  are opened via a short-lived signed URL (see api.signDocumentUrl). */
interface AssetDocumentBase {
  id?: string;
  name: string;
  created?: string;
}
/** An external link document — points at a URL the browser opens directly. */
export interface AssetLinkDocument extends AssetDocumentBase {
  kind: 'link';
  url?: string;
}
/** An uploaded file document — a stored blob opened via a short-lived signed URL. */
export interface AssetFileDocument extends AssetDocumentBase {
  kind: 'file';
  filename?: string;
  content_type?: string;
  size?: number;
}
/**
 * An appliance document. A **discriminated union** on `kind` so the compiler forces
 * every consumer to branch before touching a kind-specific field (`url` vs
 * `filename`/`size`/`content_type`) — a missed kind is a build error, not a runtime
 * gap. See `documents.ts` for the shared display/open helpers.
 */
export type AssetDocument = AssetLinkDocument | AssetFileDocument;

/** A free-form metadata entry on an appliance: a typed label/value pair. A `date`
 *  entry with `track` set also becomes a date sensor on the device (opt-in). */
export interface MetadataEntry {
  id?: string;
  type: MetadataType;
  label: string;
  value: string;
  // Only meaningful for `date`: surface this date as a tracked sensor for automations.
  track?: boolean;
}

/** A structured part / wear item belonging to an appliance. */
export interface Part {
  id?: string;
  name: string;
  part_number?: string;
  type: PartType;
  vendor?: string;
  cost?: number | null;
  url?: string;
  // The part's single attached file (receipt / spec sheet / photo) — upload-only,
  // never settable through the generic edit form; see `uploadPartFile`/`removePartFile`.
  file_name?: string | null;
  file_content_type?: string | null;
  file_size?: number | null;
  notes?: string;
  replace_interval?: number | null;
  // `uses` makes this a **counted** wear item: the interval is a number of uses
  // rather than a span of time, and the part generates two tasks instead of one.
  replace_unit?: PartReplaceUnit | null;
  // The optional time backstop beside a counted target: "every 25 wears, or every
  // 12 months, whichever comes first". Only meaningful with a `uses` unit.
  replace_also_every?: { interval: number; unit: Unit } | null;
  // What the generated maintenance task is called (default `replace`).
  action?: PartAction | null;
  // Naming for the use task. `use_noun` is the plural word for its uses ("wears",
  // "hikes"), rendered verbatim beside the count; `use_task_name` overrides the whole
  // generated name. Both empty means the localized "Use {asset}" and "uses".
  use_noun?: string | null;
  use_task_name?: string | null;
  // Uses counted before this part record arrived here — an import's doing, because the
  // use task holding the real log is not portable. Added to the log only while the
  // replacement task has never been completed or skipped, so it retires itself. Not a
  // form field: the panel reads it and never writes it.
  carried_uses?: number | null;
  // The NFC/RFID tag bound to the task this wear item creates: the use task of a
  // counted wear item, else the maintenance task. The reconciler copies both onto
  // that task, so this is where the binding is edited. `require_tag_scan` blocks
  // Done on it until the tag is scanned; the backend refuses it without a tag.
  tag_id?: string | null;
  require_tag_scan?: boolean;
  last_replaced?: string | null;
  // Spare-inventory tracking. `stock` is how much is on hand (drawn down when a
  // wear-part replacement or a linked task is completed); `reorder_at` is the
  // low-stock threshold at/below which a low-stock event fires. Both optional /
  // untracked, and both decimal — stock can be counted in millilitres or metres as
  // easily as in whole spares. `stock_unit` is the label shown beside those numbers
  // ("" for plain spares); `consume_quantity` is how much one completion uses up
  // (unset means one whole spare).
  stock?: number | null;
  reorder_at?: number | null;
  stock_unit?: string | null;
  consume_quantity?: number | null;
  // Auto-buy: when true, a one-off "Buy {part}" task is auto-created while the part is
  // low and removed once restocked. `restock_quantity` is how many spares completing
  // that reminder adds back to `stock` (defaults to 1). Only meaningful with a
  // `reorder_at` threshold set.
  create_buy_task?: boolean;
  restock_quantity?: number | null;
}

/** One appliance row in the appliance report. */
export interface ApplianceReportRow {
  id: string;
  name: string;
  kind: AssetKind;
  area?: string | null;
  manufacturer: string;
  model: string;
  serial_number: string;
  cost?: number | null;
  spares_value: number;
  part_count: number;
  // Free-form metadata flattened to "label: value; …" for the report.
  details: string;
}

export interface ApplianceReport {
  assets: ApplianceReportRow[];
  totals: {
    asset_count: number;
    total_cost: number;
    spares_value: number;
    grand_total: number;
  };
}

/**
 * A deleted task's completion history, preserved on the appliance it belonged to.
 * Written by the backend when a task assigned to an appliance is removed, so the
 * appliance's maintenance history survives the task (reference-counting retention).
 */
export interface TaskHistoryEntry {
  task_id: string;
  task_name: string;
  part_id?: string | null;
  completions: { ts: string }[];
  archived_at?: string;
}

/** An appliance/asset: a virtual device we own, or metadata on an existing one.
 *  Only the fields that wire into Home Assistant stay structured (manufacturer /
 *  model -> device card, cost -> report value); all other descriptive/temporal
 *  facts live in the free-form `metadata` list, and manuals/warranties/receipts in
 *  the `documents` list. */
export interface Asset {
  id: string;
  kind: AssetKind;
  name: string;
  device_id?: string | null;
  area_id?: string | null;
  icon?: string;
  manufacturer?: string;
  model?: string;
  serial_number?: string;
  // Free-form prose about the appliance, rendered as Markdown in the panel. Unlike
  // manufacturer/model/serial_number it is never synced into the device registry.
  notes?: string;
  cost?: number | null;
  documents?: AssetDocument[];
  metadata?: MetadataEntry[];
  parts?: Part[];
  parent_asset_id?: string | null;
  related_device_ids?: string[];
  task_history?: TaskHistoryEntry[];
  // Backend-managed: set only via the archive_asset/restore_asset service+ws
  // commands, never through add_asset/update_asset. Hides the appliance from the
  // panel's default list without touching its device, entities, or tasks.
  archived_at?: string | null;
  // An integration owns this appliance: it wrote the fields it names in
  // `locked_fields` and keeps them in step. The panel withholds those fields and
  // leaves the rest — on a battery pool, the owner sets the name and the part list
  // and the user sets every count.
  managed_by?: ManagedByBase | null;
  // Opaque provenance, keyed by the writing integration's domain. Home Keeper never
  // reads inside it; it answers "who owns this appliance" for the owner itself.
  source?: Record<string, unknown> | null;
}

export interface PanelInfo {
  config?: Record<string, unknown>;
}

export type NotifyStatus = 'all' | 'overdue' | 'due_soon';
/** The status vocabulary a single `home_keeper.notify` call may ask for. Wider than
 *  `NotifyStatus` by `'none'`, which matches nothing on purpose and is how the panel
 *  asks for the "All caught up" card on demand. It is service-only: `normalize_filter`
 *  on the backend coerces a stored `'none'` back to `'overdue'`, so it must never
 *  reach a saved profile — keep `NOTIFY_STATUSES` in `forms.ts` three-valued. */
export type NotifyRunStatus = NotifyStatus | 'none';
/** What a single `home_keeper.notify` call does when its filter matched no task. */
export type NotifyWhenEmpty = 'skip' | 'all_clear';
/** The per-call overrides `home_keeper.notify` accepts alongside a notification id. */
export interface NotifyRunOptions {
  status?: NotifyRunStatus;
  when_empty?: NotifyWhenEmpty;
}
export type NotifyAction = 'complete' | 'snooze' | 'skip' | 'open';
export type NotifyStyle = 'walk' | 'digest';
/** How loudly a notification lands. Platform-neutral on purpose: the backend
 *  (`notifications.payload_data`) expands it into Android's channel `importance` and
 *  iOS's `push.interruption-level`, so the panel never asks which phone you carry. */
export type NotifyUrgency = 'quiet' | 'normal' | 'high' | 'critical';

/** What `home_keeper.notify` reports back. */
export interface NotifyRun {
  /** How many tasks the filter matched. The service rejects a run with no target
   *  before it gets this far, so a non-zero count means a notification went out.
   *  `matched: 0` is a success — the filter found nothing due — not a failure.
   *
   *  Under `when_empty: 'all_clear'` it says *which* card went out rather than
   *  whether one did: `matched > 0` is a task card, `matched: 0` is the "All caught
   *  up" card. Something is delivered either way. */
  matched: number;
  /** The **task id** a walk surfaced, or `null` for a digest and for an empty queue.
   *  Not a count: reading it as one made every real delivery report "no task is due"
   *  (#255). Whether anything went out is `matched`. */
  sent: string | null;
}

/** Which tasks a profile surfaces (a saved filter). */
export interface NotifyFilter {
  labels: string[];
  areas: string[];
  devices: string[];
  /** Integration domains from a task's `managed_by.integration` — the companion that
   *  owns it. A task no integration claims has none, so it is never selected here and
   *  never dropped by `exclude_companions`. */
  companions: string[];
  /** Ids that disqualify a task even when it cleared the include lists above. */
  exclude_labels: string[];
  exclude_areas: string[];
  exclude_devices: string[];
  exclude_companions: string[];
  /** Drop the auto-created "Buy {part}" reminders — by kind, since they carry no
   *  id of their own to exclude. */
  exclude_shopping: boolean;
  /** Add the use tasks, which have no due date, under each status. */
  include_use_tasks: boolean;
  status: NotifyStatus;
}

/** Where a profile's tasks are synced: one external `todo.*` list kept in step
 *  with what the profile selects (see the backend `todo_list.py`). An empty
 *  `entity_id` is what "off" is spelled as — there is no separate enable switch,
 *  so clearing the picker is what stops the sync. */
export interface ProfileSync {
  entity_id: string;
  /** Ticking an item off the external list completes the Home Keeper task. */
  two_way: boolean;
  /** A tracked item that vanished counts as completed (Todoist drops its
   *  completed items rather than reporting them). */
  vanish_as_completed: boolean;
}

/** A named, reusable saved filter — consumed by notifications, the admin list, and
 *  the dashboard card (see backend profiles.py). Each profile also carries the
 *  to-do list its tasks sync to, edited inside the profile's own editor. */
export interface Profile {
  id: string;
  name: string;
  filter: NotifyFilter;
  sync: ProfileSync;
}

/** A delivery binding that references a Profile and adds how to deliver it (see
 *  backend notifications.py). */
export interface Notification {
  id: string;
  name: string;
  profile_id: string | null;
  targets: string[];
  actions: NotifyAction[];
  snooze_hours: number;
  style: NotifyStyle;
  /** The Android notification channel to deliver on (and the iOS thread to group
   *  under). Empty means the companion app's own General channel. */
  channel: string;
  urgency: NotifyUrgency;
  /** An `mdi:<name>` icon for the notification: Android's status bar icon, and the
   *  sender icon on an iPhone. Empty means the companion app's own icon — which is
   *  what an unresolvable name gets you too, except silently, so the backend clamps
   *  anything it cannot parse back to empty. */
  icon: string;
  /** An `#rrggbb` accent. Android tints the glyph with it; an iPhone fills the circle
   *  behind the glyph instead. Empty means the app's own accent. */
  color: string;
  auto: { overdue: boolean; due_soon: boolean };
}

/** Integration-wide options, edited from the panel's Settings tab (and mirrored by
 *  the options flow + the `home_keeper.set_options` service). */
export interface HomeKeeperOptions {
  sync_problem_sensors: boolean;
  // Whether the panel offers Snooze / Skip / Pull forward on a task, and whether a
  // notification's button set may include them. All three default true; the
  // `home_keeper.*` services stay callable either way, so an existing automation is
  // never broken by the switch.
  allow_snooze: boolean;
  allow_skip: boolean;
  allow_due_today: boolean;
  // When a floating task is due: at the clock time of its completion, or at
  // `due_time` (local "HH:MM") on its due date (#438). Absent reads as 'completion'.
  due_time_mode?: 'completion' | 'set_time';
  due_time?: string;
  problem_sensor_exclude_entities: string[];
  problem_sensor_exclude_devices: string[];
  problem_sensor_exclude_areas: string[];
  problem_sensor_exclude_labels: string[];
  // Auto-delete a completed one-off this many days after completion; 0 = keep forever.
  one_off_retention_days: number;
  // Whether the per-task entities on device pages are enabled (#496). Absent reads
  // as true: each install had them before the switch.
  task_device_entities?: boolean;
  // The to-do list auto-buy reminders are mirrored onto; '' = mirror off.
  shopping_list_entity: string;
  // How a mirrored reminder's line reads on that list: the reminder's own name, or the
  // part name alone. Absent reads as 'with_verb'.
  shopping_line_style?: 'with_verb' | 'product_only';
  // Catalog glue domains dismissed from the Companions "Suggested" list.
  dismissed_companions?: string[];
  // The ids of the companion panel tabs that the tab bar leaves out.
  hidden_panel_tabs?: string[];
  // Saved filters (each carrying its own to-do list sync) and the notifications
  // that consume them.
  profiles: Profile[];
  notifications: Notification[];
  // Cost tracking (#460): the spend windows in days, and whether the task list shows
  // the totals. Absent reads as [30, 60] and true.
  cost_windows?: number[];
  cost_summary_panel?: boolean;
}

/** 1 completion with a cost, as `home_keeper/get_spend` sends it. */
export interface SpendRecord {
  ts: string;
  cost: number;
  who?: string | null;
  task_id: string;
  task_name: string;
  /** The appliance that keeps the history of a deleted task, else null. */
  asset_id: string | null;
  archived: boolean;
}

/** The spend totals for the panel (#460). See the backend `cost_summary.py`. */
export interface SpendSummary {
  windows: { days: number; total: number; count: number; since: string }[];
  all_time: { total: number; count: number; first: string | null };
  purchases: { total: number; count: number };
  records: SpendRecord[];
}

/**
 * A tab that a companion integration adds to the panel, as `home_keeper/get_panel_tabs`
 * sends it. The title is in the language of the panel. See the backend `panel_tabs.py`.
 */
export interface PanelTabInfo {
  id: string;
  companion: string;
  title: string;
  icon: string;
  module_url: string;
  element: string;
  host_api: number;
  order: number;
}

/**
 * A companion integration shown in Settings → Companions. Either *connected*
 * (self-registered, or a known glue that's installed) or *suggested* (a popular
 * upstream is installed but its glue isn't). See the backend `companions.py`.
 */
export interface Companion {
  domain: string;
  name: string;
  icon?: string;
  description?: string;
  status: 'connected' | 'suggested';
  // Connected rows: the integration domain whose options page "Configure" opens.
  configure_domain?: string;
  config_entry_id?: string | null;
  docs_url?: string | null;
  capabilities?: string[];
  // Suggested rows: where to install the glue, and which upstream triggered it.
  install_url?: string;
  upstream_domain?: string;
}

/**
 * A declarative-companion spec, owned by Home Keeper, that materializes one
 * managed sensor task per matching entity. Persisted in `.storage/home_keeper`
 * under `declarative_companions`, keyed by `id`. See backend
 * `declarative_companions.py`.
 */
export interface DeclarativeCompanionSelection {
  target_integration?: string;
  domain?: string;
  device_class?: string;
  entity_regex?: string;
  // The keys the integration gives its entities (`translation_key` in the entity
  // registry). A rename or the Home Assistant language does not change them.
  translation_keys?: string[];
  // Only the entities of these devices. Empty or missing: every device.
  device_ids?: string[];
  area_ids: string[];
  label_ids: string[];
  exclude_entity_ids: string[];
  exclude_device_ids: string[];
  exclude_area_ids: string[];
  exclude_label_ids: string[];
}

export interface DeclarativeCompanionTaskTemplate {
  name_template: string;
  notes_template: string;
  category?: string;
  priority?: number;
  labels: string[];
  // Entity key -> plain-text task name, read by the templates as `{{ task_name }}`.
  task_names?: Record<string, string>;
}

/**
 * The trigger block on a spec is identical in shape to a sensor task's
 * `sensor` binding — same modes (`usage` / `threshold` / `state`) plus the new
 * `availability` mode. The reconciler stamps `entity_id` per match, so the
 * spec omits it.
 */
export type DeclarativeCompanionTrigger = Omit<SensorBinding, 'entity_id'>;

export interface DeclarativeCompanion {
  id: string;
  name: string;
  description: string;
  enabled: boolean;
  // Non-null when instantiated from a shipped preset (see
  // `declarative_presets.py`). Lets the panel badge the row "from Device Pulse".
  preset_id: string | null;
  selection: DeclarativeCompanionSelection;
  trigger: DeclarativeCompanionTrigger;
  task_template: DeclarativeCompanionTaskTemplate;
  // Reserved slot for per-entity overrides; v1 UI deferred, always an empty
  // dict on the wire.
  per_entity_overrides: Record<string, unknown>;
  created?: string;
  updated?: string;
}

/**
 * One shipped declarative-companion preset the panel offers under
 * "Add from preset". `requires_integration` is the HA integration domain the
 * panel checks for in the entity registry before enabling the preset card.
 */
export interface DeclarativeCompanionPreset {
  id: string;
  name: string;
  description: string;
  icon: string;
  requires_integration: string | null;
  // `general` for the presets that work across integrations, `integration` for the
  // presets made for one integration's devices. Older backends send neither.
  group?: 'general' | 'integration';
  // How many entities the preset would match now. The picker sorts the integration
  // presets by it, and the Tasks tab suggests any preset that matches at least one.
  // Older backends omit it (or send `null` for a general preset); neither suggests.
  matches?: number | null;
  // The one limit an integration preset's trigger compares with, or `null`. The
  // preview draws each reading against it. Older backends omit it.
  limit?: PresetLimit | null;
  // An integration preset's brand name (`Roborock`), its shape (`life_low`, a key of
  // SHAPES in `declarative_presets.py`) and its limit as a short localized phrase
  // (`less than 24 hours left`). A companion row shows them. A general preset sends
  // `null`, and older backends omit them.
  brand?: string | null;
  shape?: string | null;
  limit_text?: string | null;
  // `builtin` for a preset that ships with Home Keeper, `companion` for one that a
  // companion registered with `home_keeper.register_presets`. `provided_by` names that
  // companion, or is `null` for a shipped preset. Older backends omit both.
  source?: 'builtin' | 'companion';
  provided_by?: { domain: string; name: string } | null;
  default_spec: Omit<DeclarativeCompanion, 'id' | 'created' | 'updated'>;
}

/** What a new meter value does to 1 task (`sensor_step.py`). */
export type MeterResult =
  | 'none'
  | 'due'
  | 'hold'
  | 'time'
  | 'complete'
  | 'wait'
  | 'low'
  | 'restart';

/** 1 task in the reply of `home_keeper/preview_meter`. */
export interface MeterPreviewTask {
  /** The task as the backend has it now. The tasks on the page can be older. */
  task: Pick<Task, 'id' | 'name' | 'enabled' | 'recurrence_type' | 'next_due' | 'sensor'>;
  result: MeterResult;
  /** The seconds until the task is due, if the value stays. */
  hold_seconds: number | null;
  /** The use after the change, and the target. Set for a usage task. */
  used: number | null;
  target: number | null;
  /** When the time limit of a usage task ends. */
  time_due: string | null;
}

export interface MeterPreview {
  tasks: MeterPreviewTask[];
  /** The tasks that also use the entity, with a result that only the change shows. */
  others: { id: string; name: string }[];
}

/** The limit of an integration preset: a percentage, a time in hours, or a number in
 *  the entity's own unit. `above` says a task opens when the reading rises past it. */
export interface PresetLimit {
  kind: 'percent' | 'hours' | 'number';
  value: number;
  above: boolean;
}

/**
 * One row rendered by the Add/Edit dialog's live-preview panel. `count` is the
 * total number of matches even when the sample is truncated to 10.
 */
export interface DeclarativeCompanionPreviewMatch {
  entity_id: string;
  entity_registry_id: string;
  /** The key the integration gives the entity, or `null`. Older backends omit it. */
  translation_key?: string | null;
  rendered_name: string;
  rendered_notes: string;
  device_name: string | null;
  area_name: string | null;
  /**
   * What a `template` trigger renders for this entity right now: `true` opens the
   * task, `false` leaves it monitored, `null` says nothing. Every other trigger mode
   * sends `null` for every row, because they say what they do on their face.
   */
  trigger_now: boolean | null;
  /** The Jinja error, when the template did not render. `null` otherwise. */
  trigger_error: string | null;
  /** The entity's state now, and its unit. Older backends omit both. */
  state?: string | null;
  unit?: string | null;
}

export interface DeclarativeCompanionPreviewResult {
  matched: DeclarativeCompanionPreviewMatch[];
  count: number | null;
  warnings: string[];
  over_cap: boolean;
}

/**
 * The portable import/export document. Deliberately opaque here: its records are the
 * service payloads, and the backend (`transfer.py`) is the one authority on what
 * those hold. Typing them a second time in the panel would be a second thing to keep
 * in step, and the panel does nothing with a record but hand it back.
 */
export interface PortableDocument {
  home_keeper: {
    format: number;
    version?: string;
    exported_at?: string;
    skipped?: { file_documents?: number };
  };
  [section: string]: unknown;
}

/** One reason a document, or one record in it, cannot be applied as written. */
export interface ImportProblem {
  section: string;
  index: number | null;
  path: string;
  message: string;
  /** `error` blocks the whole import; `warning` is reported and applied anyway. */
  severity: 'error' | 'warning';
}

/** What one record will become, and why it matched an existing one. */
export interface ImportRecord {
  section: string;
  index: number;
  id: string;
  external_id: string;
  name: string;
  action: 'create' | 'update';
  matched_by: 'id' | 'external_id' | 'name' | null;
}

/** What an import did, or — with `dry_run` — what it would do. */
export interface ImportReport {
  ok: boolean;
  dry_run: boolean;
  /** True when a real import failed after it wrote data. The data stays. */
  partial?: boolean;
  counts: {
    completions: number;
    skips: number;
    // A section's `{created, updated}`, the files' `{created, unchanged}`, or the
    // settings, which hold 1 count object per settings section.
    [section: string]: number | { created: number; updated: number } | Record<string, unknown>;
  };
  records: ImportRecord[];
  problems: ImportProblem[];
  /** The report of each companion section, keyed by its domain, as the companion
   *  returned it. Each companion owns the shape of its `counts`. */
  sections?: Record<string, { counts?: unknown; [key: string]: unknown }>;
}

/** One key in the companion dialog's key list: see `home_keeper/list_entity_keys`. */
export interface EntityKeySummary {
  key: string;
  count: number;
  example_entity_id: string;
  example_name: string;
}

export interface EntityKeyList {
  keys: EntityKeySummary[];
  /** How many of the integration's entities have no key at all. */
  without_key: number;
}
