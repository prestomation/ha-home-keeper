import { getLanguage, t, tOpt, tlist, tn } from './i18n';
import {
  anchorDay,
  buildSimple,
  dayList,
  parseSimple,
  shownDays,
  splitMonthBy,
  weekdayName,
  type SimpleFreq,
} from './rrule';
import type { Asset, Completion, Hass, HassArea, HassLabel, Part, PartLink, Task } from './types';

/** Home Keeper's own integration domain (`const.DOMAIN`). A task Home Keeper syncs
 *  or materializes itself carries it in `managed_by.integration`, which is how the
 *  panel tells "another integration owns this" from "we do". */
export const HK_DOMAIN = 'home_keeper';

/** Profile `companions` values that name one of Home Keeper's own sources, which all
 *  share {@link HK_DOMAIN} (`const.COMPANION_KEY_*`). `card-filter.companionKeys`
 *  derives them from a task's `source`; nothing new is stored on the task. */
export const COMPANION_KEY_DECLARATIVE_PREFIX = `${HK_DOMAIN}:declarative:`;
export const COMPANION_KEY_PROBLEM_SENSORS = `${HK_DOMAIN}:problem_sensors`;

/** Escape user-provided text before injecting into innerHTML. */
export function escapeHTML(value: unknown): string {
  return String(value ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

/**
 * The characters at each end that Python's `str.strip` removes. JavaScript's `trim`
 * removes a different set: it keeps U+001C to U+001F and U+0085, and it removes U+FEFF.
 */
const PY_SPACE =
  '[\\t\\n\\v\\f\\r\\x1c-\\x20\\x85\\xa0\\u1680\\u2000-\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000]';
const PY_STRIP = new RegExp(`^${PY_SPACE}+|${PY_SPACE}+$`, 'g');

// parity: icon
/**
 * Clamp a value to a stored `mdi:<name>` icon, or to `''`. Mirrors
 * `notifications.normalize_icon` in the backend, which is the authority — this copy
 * keeps the panel from writing a value the store would only throw away, and keeps a
 * name with a quote or an angle bracket out of an `ha-icon` attribute.
 *
 * A value that is not text is never an icon, as in Python: `String(['mdi:home'])` would
 * make one. The ends are stripped as Python strips them (`PY_STRIP`).
 */
export function normalizeIcon(value: unknown): string {
  if (typeof value !== 'string') return '';
  const icon = value.replace(PY_STRIP, '').toLowerCase();
  return /^mdi:[a-z0-9-]+$/.test(icon) ? icon : '';
}

/**
 * The glyph color for a fill of *hex* (`#rrggbb`): black or white, whichever has the
 * higher WCAG contrast against it. The picker is a free color wheel, so a fixed white
 * glyph is invisible on a white or yellow fill (X11-6).
 */
export function inkFor(hex: string): '#000' | '#fff' {
  const channel = (i: number): number => {
    const c = parseInt(hex.slice(i, i + 2), 16) / 255;
    // Stryker disable next-line ConditionalExpression,EqualityOperator: equivalent. Below
    // 0.04 the 2 sRGB segments differ by under 0.001, far from the 0.179 crossover.
    return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  };
  const lum = 0.2126 * channel(1) + 0.7152 * channel(3) + 0.0722 * channel(5);
  // Contrast with black is (L + 0.05) / 0.05, with white 1.05 / (L + 0.05). They are
  // equal at L = 0.179, so a fill lighter than that takes the black glyph.
  // Stryker disable next-line EqualityOperator: equivalent. No 8-bit color has a
  // luminance of exactly 0.179.
  return lum > 0.179 ? '#000' : '#fff';
}

/**
 * The Settings row badge for a notification: the accent as the fill, the glyph in
 * black or white, whichever reads on that fill. Returns `''` without an icon, so a
 * row that has none stays as it was.
 *
 * Filled rather than a bare tinted glyph because the fill is the only treatment that
 * survives every color the picker offers — a pale glyph on the panel's white card is
 * invisible, while a dark glyph on a pale fill is not. It is also what an iPhone
 * draws, so the chip and the phone agree.
 *
 * With no color, the badge takes the theme's own surface and text colors, which
 * contrast in a light and in a dark theme. A white glyph on the secondary text color
 * was about 2.8:1 in Home Assistant's dark theme (X11-6).
 */
export function notifyRowChip(icon: unknown, color: unknown): string {
  const name = normalizeIcon(icon);
  if (!name) return '';
  const hex = String(color ?? '')
    .trim()
    .toLowerCase();
  // The color reaches a `style` attribute, so accept only the one shape the backend
  // stores rather than escaping an arbitrary string into CSS.
  const style = /^#[0-9a-f]{6}$/.test(hex)
    ? `background:${hex};color:${inkFor(hex)}`
    : 'background:var(--secondary-background-color);color:var(--primary-text-color)';
  return (
    `<span class="hk-notify-chip" style="${style}">` +
    `<ha-icon icon="${escapeHTML(name)}"></ha-icon></span>`
  );
}

/**
 * True when *url* is a plain http(s) URL — the only schemes safe to place in an
 * `href`. `escapeHTML` cannot neutralise a `javascript:`/`data:` URI in an href
 * context (it only encodes markup characters), so any link built from stored or
 * user-supplied data must pass through this guard first.
 */
export function isHttpUrl(url: unknown): boolean {
  return typeof url === 'string' && /^https?:\/\//i.test(url);
}

/**
 * Escaped, scheme-checked value for an `href` attribute. Returns the escaped URL when
 * it is http(s), otherwise an empty string so the anchor is inert (defence-in-depth:
 * the backend also rejects non-http(s), but the frontend must not depend on that).
 */
export function safeHref(url: unknown): string {
  return isHttpUrl(url) ? escapeHTML(url) : '';
}

/**
 * True when *url* is safe to place in an image `src`/`href`: either a plain http(s)
 * URL or a **site-relative** path (single leading `/`, e.g. HA's
 * `/api/image/serve/<id>/original` from `ha-picture-upload`). Rejects
 * `javascript:`/`data:`/`vbscript:` and protocol-relative `//host` URLs. The
 * completion `photo` field is caller-supplied via `home_keeper.complete_task`, so it
 * must be validated before it reaches an href/src.
 */
export function isSafeImageUrl(url: unknown): url is string {
  return typeof url === 'string' && (isHttpUrl(url) || /^\/[^/]/.test(url));
}

/**
 * Escaped, scheme-checked value for an `href` that may hold **either** an external
 * link **or** a server-minted signed file URL. Signed URLs are site-relative
 * (`/api/home_keeper/document/…?authSig=…`), which `safeHref` rejects, so document
 * and part-file anchors need this variant rather than escaping the value raw:
 * `escapeHTML` alone leaves a `javascript:` URI intact in href position, and these
 * values reach the DOM from stored data and from other integrations' `task_chips`.
 */
export function safeFileHref(url: unknown): string {
  return isSafeImageUrl(url) ? escapeHTML(url) : '';
}

// ── Button weights ──────────────────────────────────────────────────────────
/**
 * The panel's four button weights, expressed in Home Assistant's own vocabulary.
 *
 * `ha-button` extends Web Awesome's `Button`, whose reactive attributes are
 * `appearance` (`accent`/`filled`/`outlined`/`plain`) and `variant`
 * (`brand`/`neutral`/`success`/`warning`/`danger`). **`raised` and `destructive` are
 * not among them** — they are Material leftovers the element never reads, so a button
 * carrying either renders at the default accent fill, exactly as a bare one does.
 * That is why Done, Edit, Cancel and Delete all arrived at the same weight (#262):
 * three quarters of the panel was asking for a weight in a language the button had
 * stopped speaking. Ask in this one instead, and never re-introduce those two.
 *
 * Measured against the rendered pixels in the e2e container, on the default light
 * theme's white card:
 *
 * | weight           | attributes                              | label vs its fill |
 * | ---------------- | --------------------------------------- | ----------------- |
 * | `primary`        | *(none — HA's default)*                 | 3.26:1 †          |
 * | `secondary`      | `appearance=filled`                     | 6.02:1 ‡          |
 * | `tertiary`       | `appearance=plain variant=neutral`      | 6.49:1            |
 * | `danger`         | `appearance=plain variant=danger`       | 7.04:1            |
 * | `danger-primary` | `variant=danger`                        | 4.59:1            |
 *
 * † Home Assistant's own filled-button pairing, used unchanged across HA itself.
 * ‡ Only with the `[data-hk-weight="secondary"]::part(base)` ink override in `STYLES`
 *   — HA's tonal label on its own tonal fill measures 2.85:1, which is what the
 *   `.done-btn` rule was already working around one button at a time.
 *
 * `tertiary` is deliberately `neutral` rather than brand: `appearance="plain"` alone
 * paints the label in the accent color, which is 3.26:1 on a card and makes Cancel
 * compete with the action beside it.
 */
export type BtnWeight = 'primary' | 'secondary' | 'tertiary' | 'danger' | 'danger-primary';

/** Attribute set per weight. `primary` is the element's own default, so it adds none. */
const BTN_ATTRS: Record<BtnWeight, Record<string, string>> = {
  primary: {},
  secondary: { appearance: 'filled' },
  tertiary: { appearance: 'plain', variant: 'neutral' },
  danger: { appearance: 'plain', variant: 'danger' },
  'danger-primary': { variant: 'danger' },
};

/**
 * Every attribute any weight can set, so re-weighting clears the previous one.
 *
 * Derived from the table rather than restated beside it: a hand-written list silently
 * stops clearing an attribute the moment a weight adds one the list does not name, and
 * the symptom is a button that keeps a color from the weight it used to have.
 */
const BTN_ATTR_NAMES: readonly string[] = [
  ...new Set(Object.values(BTN_ATTRS).flatMap((attrs) => Object.keys(attrs))),
];

/**
 * The attributes for *weight*, as markup — `btnAttrs('tertiary')` →
 * `appearance="plain" variant="neutral" data-hk-weight="tertiary"`.
 *
 * `data-hk-weight` is not decoration. It is what the tonal ink rule and the
 * `button-weights` e2e guard select on, and it is the difference between "this button
 * was given the primary weight" and "nobody thought about this button" — which, with
 * `primary` spelled as the absence of attributes, are otherwise the same markup.
 */
export function btnAttrs(weight: BtnWeight): string {
  const attrs = Object.entries(BTN_ATTRS[weight]).map(([k, v]) => `${k}="${v}"`);
  attrs.push(`data-hk-weight="${weight}"`);
  return attrs.join(' ');
}

/**
 * Apply *weight* to an already-created `ha-button`, for the call sites that build
 * their buttons with `createElement` rather than a template string. Idempotent:
 * clears the attributes the new weight does not set, so a button can be re-weighted.
 */
export function setBtnWeight(el: Element, weight: BtnWeight): void {
  const attrs = BTN_ATTRS[weight];
  for (const name of BTN_ATTR_NAMES) {
    if (name in attrs) el.setAttribute(name, attrs[name]);
    else el.removeAttribute(name);
  }
  el.setAttribute('data-hk-weight', weight);
}

/** State that one write marks while it runs. See {@link guardWrite}. */
export interface WriteGuard {
  busy?: boolean;
}

/**
 * Run *write* only when no write is running on *state* (X12-3). A second press of
 * Done, Skip, Snooze or Save while the first call runs does nothing, so it cannot log
 * two completions or create two tasks. The pressed *button* is disabled for the same
 * time, so the user sees that the press was taken. A re-render during the call draws
 * a new, enabled button; the `busy` flag still ignores it.
 *
 * Returns false when the press was ignored.
 */
/**
 * *work*, or a rejection with *error()* when *work* has not ended after *ms*. The
 * work itself goes on: the time limit only ends the wait, so a hung call can not keep
 * a dialog busy for ever.
 */
export function withTimeout<T>(work: Promise<T>, ms: number, error: () => Error): Promise<T> {
  return new Promise<T>((resolve, reject) => {
    const timer = setTimeout(() => reject(error()), ms);
    work.then(
      (value) => {
        clearTimeout(timer);
        resolve(value);
      },
      (err: unknown) => {
        clearTimeout(timer);
        reject(err);
      },
    );
  });
}

export async function guardWrite(
  state: WriteGuard,
  write: () => Promise<void>,
  button?: Element | null,
): Promise<boolean> {
  if (state.busy) return false;
  state.busy = true;
  button?.setAttribute('disabled', '');
  try {
    await write();
  } finally {
    state.busy = false;
    button?.removeAttribute('disabled');
  }
  return true;
}

/**
 * A random UUID-v4 string for client-minted ids (document ids, working-copy entries).
 *
 * `crypto.randomUUID()` only exists in a **secure context** — HTTPS or `localhost`. Over
 * a plain-HTTP LAN address (e.g. `http://192.168.1.x:8123`) it is `undefined`, so calling
 * it directly throws and silently breaks file uploads / link-adds for users on their LAN.
 * Prefer it when present, otherwise build a v4 from `crypto.getRandomValues` (always
 * available), falling back to `Math.random` only if even that is missing.
 */
export function randomId(): string {
  const c: Crypto | undefined = globalThis.crypto;
  if (c?.randomUUID) return c.randomUUID();
  const bytes = new Uint8Array(16);
  if (c?.getRandomValues) c.getRandomValues(bytes);
  else for (let i = 0; i < 16; i += 1) bytes[i] = Math.floor(Math.random() * 256);
  bytes[6] = (bytes[6] & 0x0f) | 0x40; // version 4
  bytes[8] = (bytes[8] & 0x3f) | 0x80; // RFC 4122 variant
  const hex = Array.from(bytes, (b) => b.toString(16).padStart(2, '0'));
  return `${hex.slice(0, 4).join('')}-${hex.slice(4, 6).join('')}-${hex
    .slice(6, 8)
    .join('')}-${hex.slice(8, 10).join('')}-${hex.slice(10, 16).join('')}`;
}

/**
 * Put *value* on the clipboard, resolving to whether it actually landed.
 *
 * `navigator.clipboard` is a **secure-context** API — the same trap as
 * `crypto.randomUUID` above. Over a plain-HTTP LAN address, which is how plenty of
 * people reach Home Assistant, it is simply absent, so the copy button beside an id
 * would do nothing at all. Fall back to an off-screen textarea and the legacy
 * `execCommand`, and report `false` when neither path works so the caller can say so
 * rather than claiming a copy that never happened.
 */
export async function copyText(value: string): Promise<boolean> {
  try {
    // No `?.` guard: a missing `navigator.clipboard` throws here and lands in the
    // same catch as a denied write, and one mechanism is better than two.
    await navigator.clipboard.writeText(value);
    return true;
  } catch {
    // Absent (the plain-HTTP case), denied, or the document is not focused.
  }
  const area = document.createElement('textarea');
  area.value = value;
  // Off-screen rather than `display:none`: a hidden element cannot be selected.
  area.setAttribute('readonly', '');
  area.style.position = 'fixed';
  area.style.top = '-9999px';
  document.body.appendChild(area);
  try {
    area.select();
    return document.execCommand('copy');
  } catch {
    return false;
  } finally {
    area.remove();
  }
}

/**
 * The completion that a Done added, for its Undo.
 *
 * *before* holds the `ts` of each completion the task had when Done was pressed.
 * Another person can complete the same task in that time, so more than one entry
 * can be new. The one that Done made is the newest: the task's `last_completed`
 * when it is new, else the latest new `ts`. Undefined when nothing is new.
 */
export function addedCompletion(
  before: ReadonlySet<string>,
  done: Pick<Task, 'completions' | 'last_completed'> | null | undefined,
): Completion | undefined {
  const fresh = (done?.completions ?? []).filter((c) => !before.has(c.ts));
  const last = done?.last_completed;
  const named = last ? fresh.find((c) => c.ts === last) : undefined;
  if (named) return named;
  return fresh.reduce<Completion | undefined>(
    (best, c) => (!best || Date.parse(c.ts) > Date.parse(best.ts) ? c : best),
    undefined,
  );
}

/**
 * Surface a transient message through Home Assistant's own toast.
 *
 * `composed` so the event escapes the shadow root it is fired in, `bubbles` so HA's
 * listener further up the tree receives it. The panel and the card both need this and
 * had a byte-identical copy each.
 */
export function toast(
  el: EventTarget,
  message: string,
  action?: { text: string; action: () => void },
): void {
  el.dispatchEvent(
    new CustomEvent('hass-notification', {
      // Home Assistant draws `action` as a button on the toast, e.g. Undo.
      detail: action ? { message, action } : { message },
      bubbles: true,
      composed: true,
    }),
  );
}

/**
 * How many times a command waits out an unloaded integration, and how long it waits
 * between tries. A config-entry reload is a second or two, so five tries a second
 * apart cover a slow one with room to spare, and a failure that is not a reload
 * gives up on the first try (see the panel's `_reload` and `writeQueue`).
 */
export const RELOAD_RETRIES = 5;
export const RELOAD_RETRY_MS = 1000;

/** Send one write and get its answer. */
export type QueuedWrite = <T>(write: () => Promise<T>) => Promise<T>;

/**
 * A queue that sends writes one at a time, in the order they arrive.
 *
 * Each options write reloads the config entry, and every Home Keeper command fails
 * while the entry is unloaded. So a second write sent during the reload of the
 * first one fails, and the edit it carries is lost. The queue holds each write until
 * the one before it has answered. A write that still fails with an error that
 * *isRetryable* accepts waits *waitMs* and tries again, at most *retries* times. A
 * failed write does not stop the writes after it.
 */
export function writeQueue(
  isRetryable: (err: unknown) => boolean,
  retries = RELOAD_RETRIES,
  waitMs = RELOAD_RETRY_MS,
): QueuedWrite {
  let tail: Promise<unknown> = Promise.resolve();
  const attempt = async <T>(write: () => Promise<T>, left: number): Promise<T> => {
    try {
      return await write();
    } catch (err) {
      if (left > 0 && isRetryable(err)) {
        await new Promise((r) => setTimeout(r, waitMs));
        return attempt(write, left - 1);
      }
      throw err;
    }
  };
  return <T>(write: () => Promise<T>): Promise<T> => {
    const run = tail.then(() => attempt(write, retries));
    tail = run.catch(() => undefined);
    return run;
  };
}

/**
 * Send Home Assistant's SPA router to *path* — a device page, an integration page, the
 * Home Keeper panel — without a full page load.
 *
 * Always a push (Back returns to where the user pressed) and always fired on `window`,
 * because these are the navigations that *leave* the element behind: it may be
 * unmounted by the time HA re-renders. The panel's own in-panel `_navigate` is a
 * different thing — it fires from the panel element and can replace instead of push —
 * so it stays there.
 *
 * The state has `from`, the same as an entry that Home Assistant's own `navigate` pushes.
 * It says that a page of the app is below, and a Back button there or in the panel then
 * returns to that page (#701).
 */
export function navigateTo(path: string): void {
  history.pushState({ from: location.pathname }, '', path);
  window.dispatchEvent(
    new CustomEvent('location-changed', {
      detail: { replace: false },
      bubbles: true,
      composed: true,
    }),
  );
}

/** The parts of a card row that have their own action. The note chip is a bare chip. */
const ROW_CONTROLS = 'a, button, input, summary, [role="link"], [role="button"], .hk-note-chip';

/** A pointer that moves more than this between press and release selects text. */
const TAP_SLOP_PX = 8;

/**
 * Whether *click* on the left part of a card row opens the task page (#702).
 *
 * *down* is the last press of the pointer on that part. The task name is a link that opens
 * the page too, but a click with a modifier key stays with the browser, for a new tab.
 *
 * `target` is an element of the card, so a chip with no action counts as the row, although
 * the chip has a button in its own shadow root. A rendered note keeps its links in the
 * shadow root of `ha-markdown`, so there the full path counts.
 */
export function opensTaskPage(click: MouseEvent, down: { x: number; y: number } | null): boolean {
  if (click.button !== 0 || click.metaKey || click.ctrlKey || click.shiftKey || click.altKey) {
    return false;
  }
  // A click from the keyboard has `detail` 0 and no position.
  if (
    click.detail > 0 &&
    down &&
    Math.hypot(click.clientX - down.x, click.clientY - down.y) > TAP_SLOP_PX
  ) {
    return false;
  }
  const target = click.target as Element;
  if (target.closest('.hk-name-link')) return true;
  if (target.closest(ROW_CONTROLS)) return false;
  if (!target.closest('.hk-notes')) return true;
  return !click.composedPath().some((el) => el instanceof Element && el.matches(ROW_CONTROLS));
}

/** True when a triggered task is currently armed (due-now) vs dormant. */
export function isArmedTriggered(task: Task): boolean {
  return task.recurrence_type === 'triggered' && !!task.next_due;
}

// parity: edge_sensor_modes
/** The sensor modes that watch a *condition* rather than count a meter — the panel's
 *  twin of `sensor_tasks.holds_edge_state`. Listed rather than derived by excluding
 *  `usage`, so a mode added later does not silently join them.
 *
 *  Listing it is only half the job, though: a mode left **out** of the list is read as
 *  a meter, which is how `template` shipped with a live Done button on a dormant task.
 *  Keep this in step with `_EDGE_MODES` in `sensor_tasks.py`. */
const EDGE_SENSOR_MODES: readonly string[] = [
  'state',
  'threshold',
  'availability',
  'template',
];

/**
 * True when a task is watching a condition that has **not** fired — the state every
 * surface labels "Monitored".
 *
 * Two shapes reach it. A dormant `triggered` task, which its owning integration arms.
 * And a dormant `sensor` task in an edge mode (state / threshold / availability /
 * template), which the watcher arms on the next crossing. Neither has work waiting, so
 * neither offers Done: pressing it wrote a completion and changed nothing else, because
 * `next_due_after_completion` leaves a sensor task dormant. That is #231 — a Device
 * Pulse task sat under the Monitored heading with a live Done button. `template` put
 * the same button back, because it reached `EDGE_SENSOR_MODES` a mode late.
 *
 * Two shapes are deliberately **not** monitored-dormant, for one shared reason: each
 * is counting up to a target, and completing it early is real work rather than a
 * no-op.
 *
 * A dormant **usage** meter. The panel shows its countdown ("in 7000 miles"), and Done
 * re-anchors the meter (`store._reset_usage_baseline`) — so the oil change done at
 * 4,500 miles keeps its button.
 *
 * A counted wear item's dormant **replacement** half. Done stamps the part's
 * `last_replaced`, consumes a spare and moves `last_completed`, which is the instant
 * `reconcile.cycle_start` measures the next count from — so renewing the coating at 10
 * of 25 wears restarts the count instead of letting it climb to 31 of 25.
 * Early completion is allowed (`docs/design/appliances.md`).
 */
export function isMonitoredDormant(task: Task): boolean {
  if (task.next_due) return false;
  if (task.recurrence_type === 'triggered') {
    // A **non-manual** `part` source on a *triggered* task identifies the counted
    // replacement half exactly. `reconcile_part_tasks` is the only writer of one
    // (`store.add_task` rejects the reserved namespaces, `models.merge_update` never
    // merges `source`, and the importer refuses them), and it writes `triggered` only
    // when the part counts uses — a time-measured part gets `floating` instead. The
    // `manual` half is load-bearing: a consumable link stored before the `parts` list
    // has that same shape on any task the user owns, including a dormant triggered
    // one, and that task really is waiting on its owner.
    const part = task.source?.part;
    return !(part && !part.manual);
  }
  // The recurrence type decides, not the presence of a binding: a task edited away
  // from `sensor` can keep a stale `sensor` block, and it is no longer condition-driven.
  if (task.recurrence_type !== 'sensor') return false;
  // An absent mode reads as `usage` everywhere else (`models.normalize_sensor`), so
  // it reads as a meter here too.
  // Stryker disable next-line StringLiteral: the fallback only has to be a mode that
  // is not an edge mode, so every string this literal could become answers the same.
  return EDGE_SENSOR_MODES.includes(task.sensor?.mode ?? 'usage');
}

/** Round to at most one decimal, dropping a trailing ".0".
 *
 * Meter readings are floats (`661.4166666`); shown raw they swamp the figure that
 * matters. One decimal is enough resolution for a maintenance interval. */
export function round1(value: number): number {
  return Math.round(value * 10) / 10;
}

const decimalMarks = new Map<string, string>();

// parity: decimal_mark
/**
 * The decimal mark *lang* writes numbers with: "." in English, "," in German.
 *
 * Read from `Intl`, which knows CLDR as Babel does on the Python side
 * (`assets.decimal_mark`). A language `Intl` cannot place reads as English, never as
 * whatever the browser happens to default to, so the panel and the shopping list agree.
 */
export function decimalMark(lang?: string): string {
  const key = lang || 'en';
  const cached = decimalMarks.get(key);
  if (cached !== undefined) return cached;
  let mark = '.';
  try {
    if (Intl.NumberFormat.supportedLocalesOf([key]).length) {
      // Latin digits, as Babel's default on the backend: Persian's native mark
      // is "٫", but the shopping list gets "." from Babel.
      const part = new Intl.NumberFormat(key, { numberingSystem: 'latn' })
        .formatToParts(1.5)
        .find((p) => p.type === 'decimal');
      if (part) mark = part.value;
    }
  } catch {
    // An invalid language tag throws a RangeError: read it as English.
  }
  decimalMarks.set(key, mark);
  return mark;
}

// parity: quantity_format
/**
 * A spare quantity as text, with the part's unit appended when it has one.
 *
 * Stock is decimal (a part can be measured in millilitres or in thirds of a bottle),
 * but the ordinary count-the-filters case must still read "3", not "3.000" — so
 * trailing zeros go, and the unit only appears when the part actually set one.
 *
 * The decimal mark follows *lang* (the panel's language when it is left out): "1,5 kg"
 * in German. The Python twin, `assets.format_quantity`, does the same for the line on
 * the shopping list, and `tests/fixtures/quantity_format_cases.json` holds them to it.
 */
export function formatQuantity(value: number, unit?: string | null, lang?: string): string {
  // parseFloat on the fixed form drops trailing zeros without exposing float noise
  // (0.1 + 0.2 would otherwise render as 0.30000000000000004).
  const text = String(parseFloat(value.toFixed(3))).replace('.', decimalMark(lang ?? getLanguage()));
  const label = (unit || '').trim();
  return label ? `${text} ${label}` : text;
}

/**
 * A meter reading as text, in the viewer's language, with the meter's unit appended.
 *
 * An odometer is the case that matters: `163900` is hard to read and `163,900 km` is
 * not, and the grouping separator is a comma in English and a point in German, so the
 * language has to reach the formatter. One decimal at most, the same resolution
 * `round1` keeps, because a maintenance interval does not need more.
 */
export function formatReading(value: number, unit?: string | null, lang?: string): string {
  const text = new Intl.NumberFormat(lang || undefined, {
    maximumFractionDigits: 1,
  }).format(value);
  const label = (unit || '').trim();
  return label ? `${text} ${label}` : text;
}

/**
 * What a delete confirmation shows about a history entry besides its date: the meter
 * reading and the first line of the note, so the user can tell which entry goes away.
 * Empty when the entry has neither.
 */
export function historyEntryDetail(
  entry: { reading?: number | null; note?: string | null },
  unit?: string | null,
  lang?: string,
): string {
  const bits: string[] = [];
  if (entry.reading != null)
    bits.push(t('completion.reading', { reading: formatReading(entry.reading, unit, lang) }));
  const line = (entry.note ?? '').trim().split('\n', 1)[0].trim();
  if (line) bits.push(`"${line.length > 60 ? `${line.slice(0, 60).trimEnd()}…` : line}"`);
  return bits.join(' · ');
}

/**
 * The words of the delete confirmation for a history entry: the title names the entry
 * by its date and time, the body names the task, the reading, the note and the person,
 * and the button says "Delete entry" (or "Delete skip").
 */
export function historyDeleteText(
  kind: 'completion' | 'skip',
  entry: { ts: string; task?: string; detail?: string; who?: string },
  lang?: string,
): { title: string; body: string; confirmLabel: string } {
  const skip = kind === 'skip';
  const who = entry.who ? t('completion.by', { who: entry.who }) : '';
  const lines = [
    entry.task ?? '',
    [entry.detail ?? '', who].filter(Boolean).join(' · '),
    t('confirm.cannotUndo'),
  ].filter(Boolean);
  return {
    title: t(skip ? 'confirm.deleteSkip' : 'confirm.deleteEntry', {
      date: formatDateTime(entry.ts, lang),
    }),
    body: lines.join('\n'),
    confirmLabel: t(skip ? 'confirm.btn.deleteSkip' : 'confirm.btn.deleteEntry'),
  };
}

/**
 * What deleting a task does to its history, or `undefined` when it has none (then
 * the plain "cannot be undone" line is all that is true). A task that an appliance
 * owns leaves its entries on that appliance; any other task takes them along.
 * `homeName` is the name of the appliance that would keep them
 * (`assetForTask`, the same ranking the backend uses to archive).
 */
export function taskDeleteBody(
  task: { completions?: unknown[] },
  homeName?: string,
): string | undefined {
  const n = task.completions?.length ?? 0;
  if (!n) return undefined;
  const line = homeName
    ? t('confirm.deleteTaskKept', { n, asset: homeName })
    : t('confirm.deleteTaskHistory', { n });
  return `${line}\n${t('confirm.cannotUndo')}`;
}

/** The name of the appliance that keeps a task's history when the task is deleted. */
export function taskHomeName(
  task: Task,
  assets: Asset[],
  devices: Parameters<typeof assetTitle>[1],
): string | undefined {
  const home = assetForTask(task, assets);
  return home ? assetTitle(home, devices) : undefined;
}

/**
 * What deleting an appliance deletes, counted the way `store.delete_asset` decides.
 * A task made from one of its wear parts, and an auto-buy task, are deleted with their
 * completions. A task that links one of its consumables stays and only loses the link.
 * The counts are a snapshot of the data that the panel holds when the dialog opens.
 */
export function assetDeleteImpact(
  asset: Pick<Asset, 'id' | 'task_history'>,
  tasks: Task[],
): { dropped: number; kept: number; history: number } {
  let dropped = 0;
  let kept = 0;
  // The history that goes: what the appliance archived from tasks that were removed
  // before, and the completions of each task that goes with it now.
  let history = (asset.task_history ?? []).reduce(
    (sum, entry) => sum + (entry.completions?.length ?? 0),
    0,
  );
  for (const task of tasks) {
    if (task.source?.buy?.asset_id === asset.id) {
      dropped += 1;
      history += task.completions?.length ?? 0;
    } else if (consumableLinks(task).some((link) => link.asset_id === asset.id)) {
      kept += 1;
    } else if (task.source?.part?.asset_id === asset.id && !task.source.part.manual) {
      dropped += 1;
      history += task.completions?.length ?? 0;
    }
  }
  return { dropped, kept, history };
}

/** The body of the delete confirmation of an appliance: its own contents, and what
 *  happens to its tasks and to the history of the tasks it kept. */
export function assetDeleteBody(asset: Asset, tasks: Task[]): string {
  const { dropped, kept, history } = assetDeleteImpact(asset, tasks);
  const lines = [t('confirm.deleteAssetOwn')];
  if (dropped) lines.push(t('confirm.deleteAssetDropped', { n: dropped }));
  if (kept) lines.push(t('confirm.deleteAssetKept', { n: kept }));
  if (history) lines.push(t('confirm.deleteAssetHistory', { n: history }));
  lines.push(t('confirm.cannotUndo'));
  return lines.join('\n');
}

/**
 * The step a part's stock moves in: a whole spare, or a fine step once the part
 * deals in fractions — it has a unit, or any of its quantities is fractional. The
 * same rule as the device page's `number` entity (`number.py` `native_step`), so
 * the two controls accept the same values.
 */
export function partStockStep(part: Part): number {
  if ((part.stock_unit || '').trim()) return 0.001;
  const quantities = [part.stock, part.reorder_at, part.consume_quantity, part.restock_quantity];
  return quantities.some((q) => q != null && !Number.isInteger(q)) ? 0.001 : 1;
}

/**
 * How far one tap of the stepper's − or + moves the stock: one spare for a part
 * counted in spares, and one completion's worth for a measured part (a thousandth
 * of a millilitre is a step nobody wants to tap through).
 */
export function partStockButtonStep(part: Part): number {
  return partStockStep(part) === 1 ? 1 : (part.consume_quantity ?? 1);
}

/**
 * The fields an integration owns on this appliance, as a set the forms and the
 * detail page both read. Empty for an appliance nobody manages, which is every
 * appliance a user made — so a caller never has to ask whether the appliance is
 * managed before it asks what is locked.
 */
export function assetLockedFields(asset?: Partial<Asset> | null): Set<string> {
  return new Set(asset?.managed_by?.locked_fields ?? []);
}

/**
 * Whether the owner writes this appliance's part list. `parts` is the one
 * structural lock: the list itself, and every owner key on a part, belong to the
 * integration, while the counts — stock, reorder point, pack size — stay the
 * user's. The panel withholds Add part and Remove part on such an appliance and
 * keeps the stock controls.
 */
export function assetPartsLocked(asset?: Partial<Asset> | null): boolean {
  return assetLockedFields(asset).has('parts');
}

/** A typed stock value snapped to *step* and floored at zero, at the stored
 *  three-decimal precision. */
export function snapStock(value: number, step: number): number {
  if (!Number.isFinite(value)) return 0;
  return Math.max(0, Math.round(Math.round(value / step) * step * 1000) / 1000);
}

/**
 * The number typed in a stock box, or null when the box holds no number (F07-3).
 *
 * An empty box reads as `''`, and `Number('')` is 0: a user who deleted the old count
 * to type a new one, and then tapped away, set the stock to 0. That can fire the
 * out-of-stock event and make a buy task. A number box with text that is not a number
 * also reads as `''`, with `validity.badInput` set.
 */
export function typedStock(input: {
  value: string;
  validity?: { badInput?: boolean };
}): number | null {
  if (input.validity?.badInput) return null;
  const text = input.value.trim();
  if (!text) return null;
  const value = Number(text);
  return Number.isFinite(value) ? value : null;
}

/** Where the caret is in a text box, or null for another element. A number box gives none. */
export function caretOf(
  el: Element | null,
): { id: string; value: string; start: number; end: number } | null {
  if (!(el instanceof HTMLInputElement) || el.selectionStart === null) return null;
  const { id, value, selectionStart: start, selectionEnd } = el;
  return { id, value, start, end: selectionEnd ?? start };
}

/** Put the caret back in the new box of a render. A new box starts with it before the text,
 *  so the next key would go there. */
export function restoreCaret(el: Element | null, caret: ReturnType<typeof caretOf>): void {
  if (!caret || !(el instanceof HTMLInputElement)) return;
  if (el.id === caret.id && el.value === caret.value) el.setSelectionRange(caret.start, caret.end);
}

/** True for the stock box of a part whose text is not entered yet. `value` is '' for text
 *  that is not a number, so that counts too. */
export function isHalfTyped(el: Element | null | undefined): boolean {
  return (
    el instanceof HTMLInputElement &&
    el.classList.contains('hk-stock-input') &&
    el.value !== el.defaultValue
  );
}

/**
 * Whether completing `task` records the bound sensor's reading.
 *
 * True for a sensor task in a *numeric* mode — `usage` or `threshold`. A `state`
 * binding compares a string (`on`, `docked`), so there is no number to log. Mirrors
 * `models.task_records_reading` on the backend; both exist so the panel can decide
 * whether to offer the field without a round trip, and both are the single place the
 * scope is written down, so widening it later is one line on each side.
 */
export function taskRecordsReading(task: Partial<Task> | null | undefined): boolean {
  if (!task || task.recurrence_type !== 'sensor') return false;
  // An absent binding has nothing to read, so check for it before applying
  // `normalize_sensor`'s default of `usage` to a binding that merely omits `mode`.
  if (!task.sensor) return false;
  const mode = task.sensor.mode ?? 'usage';
  return mode === 'usage' || mode === 'threshold';
}

/**
 * Whether `task`'s history reports the usage between its completions.
 *
 * A usage meter only, and narrower than `taskRecordsReading` on purpose: a `threshold`
 * task logs a reading too, but that reading is a measurement (airflow at 58%) and not a
 * meter that only climbs, so the difference between two of them is not usage. Lives
 * here beside the other mode predicates rather than in the renderer, so the panel and
 * its tests ask the same question.
 */
export function showsUsageIntervals(task: Partial<Task> | null | undefined): boolean {
  return task?.recurrence_type === 'sensor' && task.sensor?.mode === 'usage';
}

/**
 * The unit label to show beside a meter reading for `task`.
 *
 * A usage binding carries its own `unit` (the label the user typed, e.g. "h"), which
 * wins. A threshold binding has no `unit` field at all — it is usage-only in the
 * backend model — so fall back to the bound entity's `unit_of_measurement`. An
 * `attribute` binding reads an arbitrary attribute whose unit the entity does not
 * describe, so that falls through to no label rather than borrowing a wrong one.
 */
export function readingUnit(
  task: Partial<Task> | null | undefined,
  hass?: Hass,
): string {
  const s = task?.sensor;
  if (!s) return '';
  if (s.unit) return s.unit;
  if (s.attribute) return '';
  const state = s.entity_id ? hass?.states?.[s.entity_id] : undefined;
  return (state?.attributes?.unit_of_measurement as string | undefined) || '';
}

// ── Home Assistant's time zone ───────────────────────────────────────────────
// A time that the user types in the panel is a time in Home Assistant's zone, the
// same as the same text sent to a `home_keeper` service. The browser can be in a
// different zone (a remote admin, travel), so the panel must not use the browser
// zone to read or write a time (X04-7). `set hass` keeps this value current.
let haTimeZone: string | undefined;

/** Set the zone the panel uses for dates and times (`hass.config.time_zone`). */
export function setTimeZone(tz?: string | null): void {
  haTimeZone = undefined;
  // Stryker disable next-line ConditionalExpression: equivalent. Without the guard,
  // `Intl` reads an absent zone as the browser zone and throws on an empty name, and
  // both leave `haTimeZone` undefined, as the guard does.
  if (!tz) return;
  try {
    // An unknown zone name makes every `Intl` call throw, so use the browser zone.
    new Intl.DateTimeFormat('en-US', { timeZone: tz });
    haTimeZone = tz;
  } catch {
    /* an unknown zone name — keep the browser zone */
  }
}

/** The zone the panel uses, or undefined for the browser zone. */
export function getTimeZone(): string | undefined {
  return haTimeZone;
}

/**
 * The wall-clock parts of the instant *ms* in *tz*. Month is 1-based. An undefined
 * *tz* is the browser zone.
 */
export function zonedParts(ms: number, tz: string | undefined): number[] {
  const parts = new Intl.DateTimeFormat('en-US', {
    timeZone: tz,
    hourCycle: 'h23',
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
  }).formatToParts(new Date(ms));
  // Stryker disable next-line OptionalChaining: equivalent. `formatToParts` gives
  // every part that the options ask for, so `find` always finds one.
  const get = (type: string): number => Number(parts.find((p) => p.type === type)?.value);
  return [get('year'), get('month'), get('day'), get('hour'), get('minute'), get('second')];
}

/**
 * The instant at which the wall clock in *tz* shows the given parts. Month is 1-based.
 *
 * The first guess reads the parts as UTC and corrects by the zone offset at that
 * guess. A second pass corrects again when the guess and the answer are on the 2
 * sides of a daylight-saving change.
 */
export function zonedTimeToMs(parts: number[], tz: string | undefined): number {
  const [y, mo, d, h, mi, s] = parts;
  const asUtc = Date.UTC(y, mo - 1, d, h, mi, s);
  const offsetAt = (ms: number): number => {
    const [py, pmo, pd, ph, pmi, ps] = zonedParts(ms, tz);
    return Date.UTC(py, pmo - 1, pd, ph, pmi, ps) - ms;
  };
  const first = asUtc - offsetAt(asUtc);
  return asUtc - offsetAt(first);
}

/**
 * The calendar day of the instant *ms* in Home Assistant's zone, as a count of days.
 * Without a zone set, the browser zone is used.
 *
 * Only the difference between 2 values has a meaning. "Today" and "tomorrow" are days
 * in Home Assistant's zone, the same days that the to-do list and the calendar use
 * (X04-7).
 */
export function zonedDayNumber(ms: number): number {
  // `Intl` throws on an invalid instant. An invalid instant is on no day.
  if (Number.isNaN(ms)) return Number.NaN;
  const [y, mo, d] = zonedParts(ms, haTimeZone);
  return Date.UTC(y, mo - 1, d) / 86_400_000;
}

/** The instant at which the date *y*-*mo*-*d* starts in Home Assistant's zone. */
export function zonedMidnight(y: number, mo: number, d: number): Date {
  return new Date(zonedTimeToMs([y, mo, d, 0, 0, 0], haTimeZone));
}

/** The last millisecond of the day that holds the instant *ms*, in Home Assistant's zone. */
export function endOfZonedDay(ms: number): number {
  const [y, mo, d] = zonedParts(ms, haTimeZone);
  return zonedMidnight(y, mo, d + 1).getTime() - 1;
}

// ── Dates and times, as a person would write them ───────────────────────────
/**
 * A date, in the viewer's language — "1 Jul 2026", not "7/1/2026".
 *
 * Absolute dates used to be formatted at each call site with a bare
 * `toLocaleDateString()`/`toLocaleString()`, which gave the panel three different
 * shapes on three surfaces, and none of them passed the language Home Assistant
 * already knows, so a German user reading a German panel got US formatting.
 */
export function formatDate(value: string | Date | null | undefined, lang?: string): string {
  const d = value instanceof Date ? value : value ? new Date(value) : null;
  if (!d || Number.isNaN(d.getTime())) return '';
  return d.toLocaleDateString(lang || undefined, {
    year: 'numeric',
    month: 'short',
    day: 'numeric',
    timeZone: haTimeZone,
  });
}

/**
 * A date and time, to the minute — "1 Jul 2026, 13:00".
 *
 * Deliberately no seconds. `toLocaleString()` renders "7/1/2026, 1:00:00 PM", and a
 * completion is a thing a person did on an afternoon, not an event log line: the
 * ":00" at the end is precision the panel does not have and nobody asked for.
 */
export function formatDateTime(value: string | Date | null | undefined, lang?: string): string {
  const d = value instanceof Date ? value : value ? new Date(value) : null;
  if (!d || Number.isNaN(d.getTime())) return '';
  return d.toLocaleString(lang || undefined, {
    year: 'numeric',
    month: 'short',
    day: 'numeric',
    hour: 'numeric',
    minute: '2-digit',
    timeZone: haTimeZone,
  });
}

// ── The set due time of floating tasks (#438) ───────────────────────────────
const HH_MM = /^(\d{1,2}):(\d{2})(?::\d{2})?$/;

/**
 * The set due time of *options* as `"HH:MM"`, or `null` in the `completion` mode.
 *
 * Mirrors the backend's `options.due_time_of`: a value that is not a time reads as
 * 08:00, the default.
 */
export function setDueTime(
  options: { due_time_mode?: unknown; due_time?: unknown } | null | undefined,
): string | null {
  if (options?.due_time_mode !== 'set_time') return null;
  const m = HH_MM.exec(String(options.due_time ?? ''));
  if (!m || Number(m[1]) > 23 || Number(m[2]) > 59) return '08:00';
  return `${m[1].padStart(2, '0')}:${m[2]}`;
}

/**
 * *at* moved to *dueTime* on its date in Home Assistant's zone. With *roundUp*, the
 * first set time at or after *at* — the rule a snooze follows, so the panel shows
 * the date the backend writes (`recurrence.snap_to_due_time`).
 */
export function snapToDueTime(at: Date, dueTime: string | null, roundUp = false): Date {
  if (!dueTime) return at;
  const [hh, mm] = dueTime.split(':').map(Number);
  const [y, mo, d] = zonedParts(at.getTime(), haTimeZone);
  let snapped = zonedTimeToMs([y, mo, d, hh, mm, 0], haTimeZone);
  if (roundUp && snapped < at.getTime()) {
    snapped = zonedTimeToMs([y, mo, d + 1, hh, mm, 0], haTimeZone);
  }
  return new Date(snapped);
}

/**
 * A due date, without its time of day when that time is the set due time.
 *
 * With a set due time every floating task is due at that time, so the time says
 * nothing and only the date is shown. Any other time (a task that is due now, or a
 * fixed schedule) keeps it.
 */
export function formatDue(
  value: string | null | undefined,
  dueTime: string | null,
  lang?: string,
): string {
  const d = value ? new Date(value) : null;
  if (!d || Number.isNaN(d.getTime())) return '';
  return dueTime && snapToDueTime(d, dueTime).getTime() === d.getTime()
    ? formatDate(d, lang)
    : formatDateTime(d, lang);
}

/**
 * "today" / "yesterday" / "N days ago" for a past date, counted in calendar days.
 *
 * Count calendar days in Home Assistant's zone, as `dueLabel` does, not rolling 24h
 * windows. The history row shows this text beside the date, so the 2 must agree: a
 * completion at 23:30 yesterday reads "yesterday" at 08:00 today (F04-2).
 */
export function relativeDay(d: Date, now: Date = new Date()): string {
  const days = zonedDayNumber(now.getTime()) - zonedDayNumber(d.getTime());
  if (days <= 0) return t('due.today');
  if (days === 1) return t('due.yesterday');
  return tn('due.days_ago', days);
}

/**
 * Format a cost in the instance's configured currency, falling back to the bare
 * number when Home Assistant has no currency set — or names one `Intl` refuses.
 */
export function formatCost(hass: Hass | undefined, amount: number): string {
  const currency = hass?.config?.currency;
  const lang = hass?.language;
  // Stryker disable next-line ConditionalExpression: equivalent — with no currency
  // configured, `Intl.NumberFormat` with `style: 'currency'` throws, and the catch
  // below returns the very bare number this guard skips ahead to.
  if (currency) {
    try {
      return new Intl.NumberFormat(lang, { style: 'currency', currency }).format(amount);
    } catch {
      /* an unknown currency code — fall through to a bare number */
    }
  }
  return String(amount);
}

/**
 * Sentence-case *text*, leaving everything after the first character alone.
 *
 * Scripts without letter case (Chinese) are unaffected: `toUpperCase` is a no-op on
 * a character that has no upper-case mapping.
 */
function sentenceCase(text: string): string {
  return text ? text.charAt(0).toUpperCase() + text.slice(1) : text;
}

/**
 * Human-readable summary of a task's recurrence rule, in sentence case.
 *
 * The strings underneath it are inconsistent by history rather than by design: the
 * clock ones were written as embeddable fragments ("every 12 months after
 * completion") and the sensor and status ones as standalone labels ("Every 300 h of
 * use", "Monitored"). Every caller renders the result as the first words of a line —
 * a task row's meta, the detail page's Recurrence row, the form's live preview — so
 * the case is fixed here rather than in sixteen locale files, where it would have to
 * be re-decided per language and could not be enforced.
 */
export function recurrenceSummary(task: Task): string {
  return sentenceCase(recurrenceText(task));
}

function recurrenceText(task: Task): string {
  // A triggered task has no schedule — it is "monitored" and only due when its
  // owning integration arms it (e.g. Battery Notes when a battery goes low).
  if (task.recurrence_type === 'triggered') return t('recurrence.triggered');
  // A one-off (do-once) task has no cadence — just a single due date.
  if (task.recurrence_type === 'one-off') return t('recurrence.oneOff');
  // A use task has no cadence either, and never will. It is the surface a household
  // taps to record using the thing; the replacement task beside it carries the
  // interval, so describing this one as a schedule would name the wrong task.
  if (task.recurrence_type === 'use') return t('recurrence.use');
  // A sensor task is described by its bound condition, not a clock.
  if (task.recurrence_type === 'sensor') {
    const s = task.sensor;
    if (!s) return t('recurrence.sensor');
    if (s.mode === 'state') {
      return t('recurrence.sensorState', { state: s.state ?? '' });
    }
    if (s.mode === 'threshold') {
      return t('recurrence.sensorThreshold', {
        comparison: s.comparison ?? '',
        value: s.value ?? '',
      });
    }
    // Availability has no reading to describe — the condition *is* the entity being
    // gone. Without its own case it fell through to the meter below and read "Every
    // of use", because a mode with no `target` renders the usage string empty.
    if (s.mode === 'availability') return t('recurrence.sensorAvailability');
    // Template has no reading either, and it went the same way: a template task read
    // "Every of use" in the list and on its detail page. The template itself is too
    // long to put in a one-line summary, so name the rule rather than quote it — the
    // detail page's sensor row shows the source.
    if (s.mode === 'template') return t('recurrence.sensorTemplate');
    const target = s.unit ? `${s.target ?? ''} ${s.unit}` : (s.target ?? '');
    const summary = t('recurrence.sensorUsage', { target });
    if (!s.also_every) return summary;
    const every = intervalText(s.also_every.interval, s.also_every.unit);
    return s.combinator === 'all'
      ? t('recurrence.sensorUsageAll', { summary, every })
      : t('recurrence.sensorUsageAny', { summary, every });
  }
  const n = task.interval || 1;
  let summary: string;
  if (task.recurrence_type === 'floating') {
    const base = (task.unit || 'days').replace(/s$/, ''); // day / week / month
    const unit = tn(`recurrence.unit.${base}`, n);
    // A language can give 1 its own text: "через 1 день після виконання".
    summary =
      (n === 1 ? tOpt(`recurrence.floating.${base}.1`) : undefined) ??
      tn('recurrence.floating', n, { unit });
  } else {
    summary = fixedRuleText(task);
  }
  if (task.active_season) {
    const windows = Array.isArray(task.active_season)
      ? task.active_season
      : [task.active_season];
    // Each language orders and inflects "month day" in its own way ("15. April",
    // "15 kwietnia"), so `Intl` formats each boundary and `tlist` joins the windows
    // (F04-4). The year 2000 is a leap year, so "02-29" is a real date.
    const fmt = new Intl.DateTimeFormat(getLanguage(), {
      month: 'long',
      day: 'numeric',
      timeZone: 'UTC',
    });
    const boundary = (md: string): string => {
      const [m, d] = md.split('-').map((x) => parseInt(x, 10));
      return fmt.format(new Date(Date.UTC(2000, m - 1, d)));
    };
    const range = tlist(windows.map((w) => `${boundary(w.start)}–${boundary(w.end)}`));
    summary = t('recurrence.season', { summary, range });
  }
  return summary;
}

/** A schedule date as a short label: "Tue, Oct 6". The year is left out. */
export function formatOccurrence(value: string | Date, lang?: string): string {
  const d = value instanceof Date ? value : new Date(value);
  if (Number.isNaN(d.getTime())) return '';
  return d.toLocaleDateString(lang || undefined, {
    weekday: 'short',
    day: 'numeric',
    month: 'short',
    timeZone: haTimeZone,
  });
}

/**
 * A schedule date with its weekday and time: "Tue, Oct 6, 7:00 AM". The weekday is
 * the point for a weekly chore, so every list of schedule dates uses this.
 */
export function formatOccurrenceTime(value: string | Date, lang?: string): string {
  const d = value instanceof Date ? value : new Date(value);
  if (Number.isNaN(d.getTime())) return '';
  return d.toLocaleString(lang || undefined, {
    weekday: 'short',
    day: 'numeric',
    month: 'short',
    hour: 'numeric',
    minute: '2-digit',
    timeZone: haTimeZone,
  });
}

/**
 * Which day of the month a monthly rule uses, in words: "day 13" for `''` (the start
 * date's day), or "the second Tuesday" for `2TU`. *anchor* is from `anchorDay`.
 */
export function monthByText(token: string, anchor: Date | null, lang?: string): string {
  const parts = splitMonthBy(token);
  if (!parts) return t('rule.monthDay', { day: anchor ? anchor.getUTCDate() : '' });
  return t(`rule.nth.${parts[0]}`, { weekday: weekdayName(parts[1], lang, 'long') });
}

/**
 * A fixed schedule in words: "every 2 weeks on Tuesday and Friday", "every month on
 * the first Tuesday", or "custom schedule" for a rule the simple controls cannot say.
 *
 * A task without `rrule` is described from its legacy `freq`/`interval`, which is what
 * an old export or a form state built before this field existed carries.
 */
function fixedRuleText(task: Task): string {
  const rule = task.rrule || buildSimple({
    freq: (task.freq as SimpleFreq) || 'DAILY',
    interval: task.interval || 1,
    byday: [],
  });
  const simple = parseSimple(rule);
  if (!simple) return t('recurrence.custom');
  // Yearly is a whole phrase of its own: the shared "every {unit}" template cannot
  // agree with the noun for "year" in every language (Danish needs "hvert år").
  // A language can give an interval of 1 its own word: "щодня", "щороку".
  const once = (base: string): string | undefined =>
    simple.interval === 1 ? tOpt(`recurrence.fixed.${base}.1`) : undefined;
  if (simple.freq === 'YEARLY') {
    return once('year') ?? tn('recurrence.yearly', simple.interval);
  }
  const freqBase: Record<Exclude<SimpleFreq, 'YEARLY'>, string> = {
    DAILY: 'day',
    WEEKLY: 'week',
    MONTHLY: 'month',
  };
  const unit = tn(`recurrence.unit.${freqBase[simple.freq]}`, simple.interval);
  const summary =
    once(freqBase[simple.freq]) ?? tn('recurrence.fixed', simple.interval, { unit });
  if (simple.freq === 'MONTHLY' && simple.monthBy) {
    const day = monthByText(simple.monthBy, anchorDay(task.anchor), getLanguage());
    return t('recurrence.fixedMonthly', { summary, day });
  }
  if (simple.freq !== 'WEEKLY') return summary;
  const days = shownDays(rule, anchorDay(task.anchor));
  if (!days.length) return summary;
  return t('recurrence.fixedDays', { summary, days: dayList(days, getLanguage()) });
}

/**
 * "1 month", "5 months": a time interval with the plural-aware unit, as the main
 * summary uses. The plural-only `opt.unit.*` label gave "every 1 months" (F04-5).
 * *unit* is a time unit (days, weeks or months), as a usage backstop stores it.
 */
export function intervalText(n: number, unit: string): string {
  // Stryker disable next-line Regex: equivalent. Each time unit has 1 "s", at its end.
  return `${n} ${tn(`recurrence.unit.${unit.replace(/s$/, '')}`, n)}`;
}

/**
 * Cheap fingerprint of the Home Keeper entities, which drives live updates.
 *
 * The integration's 2 singleton `CoordinatorEntity`s, `todo.home_keeper_tasks` and
 * `calendar.home_keeper_upcoming_tasks`, write their state again (and bump
 * `last_updated`) on each coordinator refresh, which follows each task change from
 * any surface. The count and the newest stamp of every entity with `home_keeper` in
 * its id therefore change when the task set does. The card and the panel both use it.
 */
export function hkStateSignal(
  states: Record<string, { last_updated?: string }> | undefined,
): string {
  if (!states) return '';
  let n = 0;
  let max = 0;
  for (const id in states) {
    if (!id.includes('home_keeper')) continue;
    n++;
    const ts = Date.parse(String(states[id].last_updated));
    // Stryker disable next-line EqualityOperator: equivalent. An equal stamp sets the
    // same value again.
    if (ts > max) max = ts;
  }
  return `${n}:${max}`;
}

/** True when the task's next due date is at or before now. */
export function isOverdue(task: Task, now: Date = new Date()): boolean {
  if (!task.next_due) return false;
  return new Date(task.next_due).getTime() <= now.getTime();
}

// parity: buy_task
/**
 * Whether *task* is one of Home Keeper's auto-created "Buy {part}" reminders.
 *
 * Both ids are required, mirroring the backend's `reconcile.buy_source`: the pair is
 * what identifies the part being bought, and half of it identifies nothing. The two
 * have to agree, because a Profile carrying `exclude_shopping` is matched in the
 * browser for the panel and the card, and in Python for a notification — and
 * `tests/fixtures/profile_filter_cases.json` holds them to it.
 *
 * As in `buy_source`, the 2 keys must be present in a `buy` mapping, and their values
 * are not checked. `tests/fixtures/buy_task_cases.json` holds the 2 sides to it.
 *
 * Lives here beside `isOverdue` because the two are read together: a buy reminder is
 * *also* overdue, and every surface that draws a status has to know which of the two
 * to say. `statusChipHtml` is that answer, and `card-filter.ts` re-exports this for
 * the pure list-shaping code.
 */
export function isBuyTask(task: Task): boolean {
  const buy: unknown = task.source?.buy;
  // A list is an object too, but it has no `asset_id` key, so `in` answers false for it.
  if (!buy || typeof buy !== 'object') return false;
  return 'asset_id' in buy && 'part_id' in buy;
}

// parity: part_low
/** Low stock: a count at or below the reorder point. Needs both numbers. */
export function isLowPart(part: Pick<Part, 'stock' | 'reorder_at'>): boolean {
  return part.stock != null && part.reorder_at != null && part.stock <= part.reorder_at;
}

// parity: part_out
/** Out of stock: a counted part with nothing left. The reorder point plays no part. */
export function isEmptyPart(part: Pick<Part, 'stock'>): boolean {
  return part.stock != null && part.stock <= 0;
}

/** Whether a part needs a red word: it is low or out of stock. */
export function isShortPart(part: Pick<Part, 'stock' | 'reorder_at'>): boolean {
  return isEmptyPart(part) || isLowPart(part);
}

/**
 * The word for a part that is short, the same on a part, a task and a chip. A buy
 * reminder whose part is not loaded says that the stock is low, which is why it exists.
 */
export function shortStockWord(part: Pick<Part, 'stock'> | undefined): string {
  return t(part && isEmptyPart(part) ? 'chip.outOfStock' : 'chip.lowStock');
}

/** The stock of a counted part with its amount: "In stock: 5", "Low stock: 1" or
 *  "Out of stock". */
export function stockText(part: Pick<Part, 'stock' | 'reorder_at' | 'stock_unit'>): string {
  if (isEmptyPart(part)) return shortStockWord(part);
  return t(isLowPart(part) ? 'part.lowStock' : 'part.inStock', {
    n: formatQuantity(part.stock as number, part.stock_unit),
  });
}

/** The part that a buy reminder asks for, if its appliance still has it. */
function boughtPart(task: Task, assets: Asset[]): Part | undefined {
  const buy = task.source?.buy;
  return assets
    .find((asset) => asset.id === buy?.asset_id)
    ?.parts?.find((candidate) => candidate.id === buy?.part_id);
}

/**
 * Whether *task* is late work: the 1 rule behind the word "Overdue" in the panel and on
 * the card. The Overdue section, pill and filter, the status chip, the red rail and the
 * board dot all read it, so no surface can say something else than another one.
 *
 * It is stricter than `isOverdue`, which only reads the clock:
 *
 * - A switched-off task is never late. Its date is frozen.
 * - A buy reminder has no due date of its own, so it is due from the moment that a part
 *   goes low. It is late work only when the part is empty (#553). Until then it belongs
 *   to Shopping. A snoozed one waits there too, because its date is in the future.
 *
 * Profiles, sensors and events read the clock, so a buy reminder is overdue to them from
 * low stock on. `assets` has no default on purpose: a caller that forgets the stock does
 * not compile.
 */
export function isLateWork(task: Task, assets: Asset[], now: Date = new Date()): boolean {
  if (task.enabled === false || !isOverdue(task, now)) return false;
  if (!isBuyTask(task)) return true;
  const part = boughtPart(task, assets);
  return part !== undefined && isEmptyPart(part);
}

/**
 * True when a task is the **use** half of a counted wear item.
 *
 * Mirrors `reconcile.is_use_task` on the backend, and reads the same two things it
 * does: the recurrence type *and* the role on the part source. Both, because either
 * alone is a worse test — a malformed source would otherwise turn an ordinary
 * replacement task into a counting one, and an absent role legitimately means
 * `replace` on every part-derived task written before counted wear items existed.
 *
 * Read by `statusBucket` (the Counted section), by the task row (which draws the
 * count instead of a due date) and by the detail page (which withholds every
 * schedule control, since a use task has no schedule to edit).
 */
export function isUseTask(task: Task): boolean {
  if (task.recurrence_type !== 'use') return false;
  const part = task.source?.part;
  return Boolean(part && part.role === 'use');
}

/**
 * Whether *task* is a wear task that its part exists for but does not need now: the
 * part has no interval, or it no longer counts uses. The twin of
 * `reconcile.is_paused_part_task`. The backend keeps such a task switched off and
 * refuses to enable it, so the panel says which field turns it on.
 */
export function isPausedPartTask(task: Task, assets: Asset[]): boolean {
  const link = task.source?.part;
  if (!link || link.manual) return false;
  const part = assets
    .find((asset) => asset.id === link.asset_id)
    ?.parts?.find((candidate) => candidate.id === link.part_id);
  if (!part) return false;
  if (part.type !== 'wear' || !part.replace_interval) return true;
  return link.role === 'use' && part.replace_unit !== 'uses';
}

/**
 * `"17 of 25 wears"` — a counted wear item's progress, ready to render.
 *
 * The noun is the part's own (`use_noun`), used **verbatim and in the plural**,
 * because a household counts wears, hikes, cycles or brews and no closed list covers
 * that. Verbatim is not laziness: pluralising arbitrary user text is not something a
 * panel shipping 16 languages can do, and appending an "s" would be wrong in most of
 * them and in plenty of English nouns too. So the form asks for the plural and this
 * renders what it was given.
 *
 * A part that names no noun gets the localized plural for "use", chosen by the target
 * — which is why this is the panel's job rather than the backend's: only the browser
 * knows the viewer's language.
 *
 * `count` is not clamped to `target`. A household that keeps wearing the jacket past
 * 25 should read "31 of 25 wears", not a number frozen at the target — the reminder
 * is already sitting in Overdue and pretending otherwise hides how far past it is.
 */
export function useCountLabel(count: number, target: number, noun: string): string {
  const word = noun.trim() || tn('counted.use', target);
  return t('counted.progress', { count, target, noun: word });
}

/**
 * How far through its target a counted wear item is, as a 0..1 fraction.
 *
 * Clamped at 1 for the **bar** even though the label above is not clamped: a meter
 * that overflows its track is a rendering bug, while a number past its target is
 * information. Returns 0 for a target of 0, which is not a counted part at all.
 */
export function useProgress(count: number, target: number): number {
  if (!(target > 0)) return 0;
  return Math.min(1, Math.max(0, count / target));
}

/**
 * When a counted wear item's current count cycle started, as a timestamp.
 *
 * The panel's mirror of `reconcile.cycle_start`: the later of the replacement task's
 * `last_completed` and its most recent skip. A skip counts because it means "not this
 * cycle", so it restarts the next one — the backend reads it the same way, and a
 * panel that ignored it would show a count the reminder does not act on.
 *
 * `NaN` when the cycle has never started, or when no entry can be parsed.
 */
function cycleStart(replaceTask?: Task): number {
  // Stryker disable next-line ArrayDeclaration: the fallback only feeds `.map`, so a
  // seeded array yields an entry with no `ts` and is dropped by the filter anyway.
  const skips = replaceTask?.skips ?? [];
  const stamps = [replaceTask?.last_completed, ...skips.map((entry) => entry.ts)]
    // `?? ''` rather than a falsy guard, so a missing value and an unreadable one take
    // the same road out: `new Date('')` is an Invalid Date, and so is `new Date` of
    // any string that is not a timestamp.
    .map((value) => utcInstant(value))
    .filter((at) => !Number.isNaN(at));
  return stamps.length ? Math.max(...stamps) : Number.NaN;
}

/**
 * A stored stamp as an instant, or `NaN` when it does not parse. A stamp with no UTC
 * offset reads as UTC, as `reconcile._sortable` reads it: `new Date` alone would read
 * it in the viewer's own zone, and the count would change with the viewer.
 */
function utcInstant(value: string | null | undefined): number {
  // Stryker disable next-line StringLiteral: equivalent — any fallback text without a
  // date in it parses to NaN, the same as the empty string.
  const text = value ?? '';
  return new Date(TS_HAS_OFFSET.test(text) ? text : `${text}Z`).getTime();
}

// parity: use_count
/**
 * How many uses a counted wear item has recorded since its cycle started.
 *
 * The panel's mirror of `reconcile.uses_since_replacement`, and the same rule: the
 * count *is* the use task's completion log, filtered to the entries later than
 * `cycleStart`. Compared as instants rather than as strings, because a history that
 * has seen a timezone change holds mixed offsets.
 */
export function usesSinceReplacement(useTask: Task, replaceTask?: Task): number {
  const completions = useTask.completions ?? [];
  const marker = cycleStart(replaceTask);
  if (Number.isNaN(marker)) return completions.length;
  return completions.filter((entry) => {
    const at = utcInstant(entry.ts);
    // An unparseable entry does **not** count once the cycle has a marker, matching
    // the backend: `reconcile._sortable` sorts such a row oldest, so it is never
    // later than the marker and is the first thing the trim drops. It counts only
    // while there is no marker at all, which is the branch above.
    return !Number.isNaN(at) && at > marker;
  }).length;
}

/**
 * Units left before a dormant usage/meter task next comes due, or `null` when there
 * is no live countdown to show.
 *
 * `target - max(0, currentReading - baseline)`, clamped at 0 — the same arithmetic
 * the detail page's meter bar uses (`panel._sensorProgressBar`). Returns `null` for
 * anything that isn't a `usage` sensor task with a numeric `target`/`baseline` and a
 * readable numeric value on the bound entity (a threshold/state task, an un-anchored
 * meter, or an unavailable sensor), so a caller falls back to "Monitored".
 */
export function meterRemaining(
  task: Partial<Task> | null | undefined,
  hass?: Hass,
): number | null {
  const s = task?.sensor;
  if (!s || task?.recurrence_type !== 'sensor' || s.mode !== 'usage') return null;
  if (typeof s.target !== 'number' || typeof s.baseline !== 'number') return null;
  const state = s.entity_id ? hass?.states?.[s.entity_id] : undefined;
  const raw = state
    ? s.attribute
      ? (state.attributes?.[s.attribute] as unknown)
      : state.state
    : undefined;
  if (raw == null || raw === '') return null;
  const reading = Number(raw);
  if (Number.isNaN(reading)) return null;
  const consumed = Math.max(0, reading - s.baseline);
  return Math.max(0, s.target - consumed);
}

/**
 * The figure every counted surface shows: the log since the cycle started, plus any
 * count an import carried in on the part.
 *
 * The panel's mirror of `reconcile.counted_uses`. The carry applies only while the
 * cycle has never started, which is the state a replacement task the reconciler has
 * just minted is in — so an imported wear item reads its real count, and the first
 * completion or skip of the replacement half retires the carry with no write.
 */
export function countedUses(useTask: Task, replaceTask: Task | undefined, part: Part): number {
  const counted = usesSinceReplacement(useTask, replaceTask);
  if (!Number.isNaN(cycleStart(replaceTask))) return counted;
  return counted + Math.max(0, Math.trunc(Number(part.carried_uses) || 0));
}

/**
 * A counted wear item's live progress, or `null` when *task* is not a use task.
 *
 * The one lookup every surface that draws a count shares: it walks from the use task
 * to its part (for the target and the noun) and to its sibling replacement task (for
 * the instant the count restarts at). Returns `null` rather than a zeroed shape when
 * any of those is missing, so a caller falls back to the plain label instead of
 * rendering "0 of 0".
 *
 * `assets` and `tasks` are what the caller already holds — the panel's `_assets` /
 * `_tasks`, the card's own copies — so this adds no fetch.
 */
export function countedProgress(
  task: Task,
  assets: Asset[] | undefined,
  tasks: Task[] | undefined,
): { count: number; target: number; noun: string } | null {
  if (!isUseTask(task)) return null;
  const src = task.source?.part;
  if (!src) return null;
  const asset = assets?.find((a) => a.id === src.asset_id);
  const part = asset?.parts?.find((candidate) => candidate.id === src.part_id);
  const target = part?.replace_interval;
  // A part that went back to a time interval keeps its use task, switched off. Its
  // interval is then a number of months, not a number of uses.
  if (part?.replace_unit !== 'uses' || typeof target !== 'number' || target <= 0) return null;
  // The replacement half: same part, and a role that is absent or `replace` — absent
  // being what every part-derived task written before counted wear items carries.
  // A **manual** link is excluded, exactly as `reconcile.counted_part_pairs` and
  // `reconcile.reconcile_part_tasks` exclude it. An old manual link can point any
  // task at any part, so without this guard `find` can return a user-owned task and
  // measure the count from its completion instead — a chip that disagrees with the
  // figure the reminder arms on.
  const replaceTask = tasks?.find((candidate) => {
    const other = candidate.source?.part;
    return (
      other?.asset_id === src.asset_id &&
      other?.part_id === src.part_id &&
      other?.role !== 'use' &&
      !other?.manual &&
      candidate.id !== task.id
    );
  });
  return {
    count: countedUses(task, replaceTask, part),
    target,
    noun: (part.use_noun ?? '').trim(),
  };
}

/**
 * The consumable links a user set on a task, in order (#493) — the twin of
 * `reconcile.consumable_links`. An entry with no ids is skipped. The backend moves an
 * old manual `source.part` link into this list when it loads, so the panel never
 * sees that shape.
 */
export function consumableLinks(task: Pick<Task, 'source'>): PartLink[] {
  const parts = task.source?.parts;
  if (!Array.isArray(parts)) return [];
  return parts.filter(
    (x): x is PartLink => !!x && Boolean(x.asset_id) && Boolean(x.part_id),
  );
}

/**
 * The part links whose stock a completion draws — the twin of
 * `reconcile.stock_links`: a wear part's task draws its own part, any other task
 * draws each consumable link.
 */
export function stockLinks(task: Pick<Task, 'source'>): PartLink[] {
  const own = task.source?.part;
  return own ? [own] : consumableLinks(task);
}

/**
 * The parts whose product links a task shows: what a completion draws
 * (`stockLinks`), or, for a buy reminder, the part it asks you to buy. A buy
 * reminder draws no stock, but its part holds the store link.
 */
export function partLinksToShow(task: Pick<Task, 'source'>): PartLink[] {
  const buy = task.source?.buy;
  if (isBuyTask(task as Task) && buy) return [{ asset_id: buy.asset_id, part_id: buy.part_id }];
  return stockLinks(task);
}

/**
 * The host of a web address, without a leading "www.", or '' when there is none.
 * A store link shows it, so a reader sees where the link goes.
 */
export function urlHost(url: string): string {
  try {
    return new URL(url).hostname.replace(/^www\./, '');
  } catch {
    return '';
  }
}

/** Compact relative description of a due date, e.g. "in 3 days" / "2 days ago". */
export function dueLabel(task: Task, now: Date = new Date(), hass?: Hass): string {
  // A dormant triggered/sensor task is armed-but-not-due: show "Monitored", not "no
  // date" — Home Keeper is watching the condition / sensor and will arm it.
  if (
    (task.recurrence_type === 'triggered' || task.recurrence_type === 'sensor') &&
    !task.next_due
  ) {
    // A dormant usage/meter task can read as a live countdown ("in 7000 miles") — the
    // meter analogue of a time task's "in 3 days" — when its bound sensor gives one.
    // Every other dormant sensor/triggered task (threshold, state, integration-armed,
    // or a meter with no reading yet) has no number, so it stays "Monitored".
    const remaining = meterRemaining(task, hass);
    if (remaining !== null) {
      const unit = readingUnit(task, hass);
      const value = unit ? `${round1(remaining)} ${unit}` : `${round1(remaining)}`;
      return t('due.in_units', { value });
    }
    return t('due.monitored');
  }
  // A use task has no due date and never will. "No due date" is technically true and
  // completely wrong to read: it suggests something unscheduled that ought to be
  // scheduled. It is counting, and that is its whole job.
  if (task.recurrence_type === 'use') return t('due.counting');
  // A completed one-off (do-once, now dormant) reads as "Completed".
  if (isCompletedOneOff(task)) {
    return t('due.completed');
  }
  if (!task.next_due) return t('due.none');
  const due = new Date(task.next_due);
  // Compare calendar days in Home Assistant's zone, not rolling 24h windows: at 20:00
  // a task due 08:00 tomorrow should read "tomorrow", not "today".
  const days = zonedDayNumber(due.getTime()) - zonedDayNumber(now.getTime());
  if (days === 0) return t('due.today');
  if (days > 0) return days === 1 ? t('due.tomorrow') : tn('due.in_days', days);
  const ago = Math.abs(days);
  return ago === 1 ? t('due.yesterday') : tn('due.days_ago', ago);
}

/**
 * The right-hand status pill for *task*, as it reads on every surface that draws one:
 * the panel's list row and its detail page, an appliance's related-tasks list, and the
 * dashboard card's row.
 *
 * One function on purpose, because a copy per surface is free to disagree. A buy
 * reminder is technically overdue from the moment a part goes low, so its chip says what
 * the part needs in place of "Overdue": "Low stock", or a red "Out of stock" when the
 * part is empty. `isLateWork` makes that choice, as it does for the sections.
 *
 * *elapsed* appends how overdue the task is ("3 days overdue") instead of a bare
 * "Overdue". The panel's list row asks for it, where urgency has to read at a glance
 * down a long list; the detail page and the card do not, having the date in view
 * already. Whole elapsed days only, and only past a full day — a task overdue by hours
 * reading "1 day overdue" would overstate it.
 */
export function statusChipHtml(
  task: Task,
  hass: Hass | undefined,
  opts: StatusChipOptions,
): string {
  const { label, cls } = statusInfo(task, hass, opts);
  return `<ha-assist-chip${cls ? ` class="${cls}"` : ''} label="${escapeHTML(label)}"></ha-assist-chip>`;
}

/**
 * The plain text of `statusChipHtml`'s label, with no markup.
 *
 * For an `aria-label`, and anywhere else a chip's colour cannot stand in for its
 * meaning — a task tile and a board card both name their status inside the label
 * that announces the card, because the card itself is one press target.
 */
export function statusText(
  task: Task,
  hass: Hass | undefined,
  opts: StatusChipOptions,
): string {
  return statusInfo(task, hass, opts).label;
}

/** What `statusChipHtml` and `statusText` both ask for. */
interface StatusChipOptions {
  /** The appliances, which hold the stock of the part that a buy reminder asks for. */
  assets: Asset[];
  elapsed?: boolean;
  now?: Date;
  /** A counted wear item's progress, from `countedProgress`. Supplied by the
   *  surfaces that hold the appliances; without it a use task falls back to the
   *  plain "Counting" label rather than rendering a made-up figure. */
  counted?: { count: number; target: number; noun: string } | null;
}

/**
 * The label and the chip class the two share, so a chip and the text that
 * announces it can never disagree about what a task's status says.
 */
function statusInfo(
  task: Task,
  hass: Hass | undefined,
  opts: StatusChipOptions,
): { label: string; cls: string } {
  const now = opts.now ?? new Date();
  // First of all, because a switched-off task is off whatever else it is. Its stored
  // due date is frozen where it was, so every branch below would read that date and
  // report urgency that nothing will ever announce — a task switched off in October
  // would sit in the list all winter saying "165 days overdue". The state replaces the
  // date rather than sitting beside it.
  if (task.enabled === false) return { label: t('chip.disabled'), cls: 'hk-disabled' };
  // Ahead of every other branch. A use task is never overdue and never completed in
  // the terminal sense, so nothing below would draw the one number that matters.
  if (opts.counted) {
    const { count, target, noun } = opts.counted;
    // At or past the target the replacement task is armed and sitting in Overdue, so
    // this chip says the count has been reached rather than repeating the urgency.
    const cls = count >= target ? 'hk-counted hk-counted-full' : 'hk-counted';
    return { label: useCountLabel(count, target, noun), cls };
  }
  // The stock answers an *open* reminder. A reminder that was bought while the part
  // stayed under its reorder point keeps its row — the reconciler only retires it once
  // the stock is back up — and that row belongs to the Completed section, which is
  // where `statusBucket` puts it by running its `completed` check ahead of its buy
  // check. The pill runs them in the same order for the same reason: a row filed under
  // Completed must not carry a chip arguing it is still outstanding.
  const boughtAlready = isCompletedOneOff(task);
  if (isBuyTask(task) && !boughtAlready) {
    // The stock gives the word, and the date gives the colour: a snoozed reminder for an
    // empty part waits under Shopping, but its part is still out of stock.
    return {
      label: shortStockWord(boughtPart(task, opts.assets)),
      cls: isLateWork(task, opts.assets, now) ? 'hk-overdue' : 'hk-shopping',
    };
  }
  if (!isOverdue(task, now)) return { label: dueLabel(task, now, hass), cls: '' };
  const days = task.next_due
    ? Math.floor((now.getTime() - new Date(task.next_due).getTime()) / 86_400_000)
    : 0;
  const label = opts.elapsed && days >= 1 ? tn('due.overdue_by', days) : t('chip.overdue');
  return { label, cls: 'hk-overdue' };
}

/**
 * Resolve a device id to its display name using `hass.devices`, or `''` when there is
 * no name to show.
 *
 * It used to fall back to the id itself, which meant a task pointing at a device that
 * had left the registry — a removed integration, a deleted device — rendered
 * `5ff1f1bb41a19a763aa4ab750cd37c97` as its chip, cut mid-string by the chip's own
 * border. The id is not a name in any language, and it made things worse than a blank:
 * the four callers that read `asset.name || deviceName(…) || t('appliance.fallbackName')`
 * could never reach the friendly fallback, because a raw id is truthy.
 *
 * Returning `''` puts the decision where the context is. Every caller either already
 * guards on an empty string or now does.
 */
export function deviceName(
  devices: Record<string, { name?: string; name_by_user?: string | null }> | undefined,
  deviceId: string | null | undefined,
): string {
  // Stryker disable next-line ConditionalExpression: equivalent — a falsy id looks up
  // `undefined` in the map, which the `!dev` guard below turns into the same ''. The
  // early return is for readers, not for behaviour.
  if (!deviceId) return '';
  const dev = devices?.[deviceId];
  if (!dev) return '';
  return dev.name_by_user || dev.name || '';
}

/**
 * The title an appliance shows: its name, else its device's name, else the generic
 * fallback. An appliance on an existing device can have no name of its own, so every
 * surface that shows or sorts by the title must use this, not `asset.name`
 * (F07-6, F07-11).
 */
export function assetTitle(
  asset: { name?: string; device_id?: string | null },
  devices: Record<string, { name?: string; name_by_user?: string | null }> | undefined,
): string {
  return asset.name || deviceName(devices, asset.device_id) || t('appliance.fallbackName');
}

/**
 * The device id to group *task* under, or `undefined` for the "No device" bucket.
 *
 * The test is whether the device can be **named**, not whether it is in the registry:
 * a bucket is headed by its label, and a device that is present but nameless resolves
 * to `''`, which would head a section with nothing at all.
 */
export function groupableDeviceId(
  devices: Record<string, { name?: string; name_by_user?: string | null }> | undefined,
  deviceId: string | null | undefined,
): string | undefined {
  return deviceId && deviceName(devices, deviceId) ? deviceId : undefined;
}

/** Resolve a device to its integration domain via the config-entry → domain map. */
export function deviceDomain(
  device: { primary_config_entry?: string | null; config_entries?: string[] } | undefined,
  entryDomains: Record<string, string> | undefined,
): string | undefined {
  if (!device || !entryDomains) return undefined;
  const entryId = device.primary_config_entry || device.config_entries?.[0];
  return entryId ? entryDomains[entryId] : undefined;
}

/**
 * Brand logo URL for an integration domain. The `_/` fallback path serves a
 * generic logo when the integration ships no brand image of its own.
 */
export function brandLogoUrl(domain: string, fallback = false): string {
  return `https://brands.home-assistant.io/${fallback ? '_/' : ''}${domain}/icon.png`;
}

/** Resolve an area id to its name using hass.areas. */
export function areaName(
  areas: Record<string, HassArea> | undefined,
  areaId: string | null | undefined,
): string {
  if (!areaId) return '';
  return areas?.[areaId]?.name || areaId;
}

/** Resolve a label id to its display name using hass.labels (falls back to the id). */
export function labelName(
  labels: Record<string, HassLabel> | undefined,
  labelId: string | null | undefined,
): string {
  if (!labelId) return '';
  return labels?.[labelId]?.name || labelId;
}

/**
 * Resolve a tag id to the name HA's tag registry gives it, falling back to the raw
 * id — an unnamed tag has nothing else to call it by, and showing the id beats
 * showing nothing.
 */
export function tagName(
  tags: { value: string; label: string }[] | undefined,
  tagId: string | null | undefined,
): string {
  if (!tagId) return '';
  return tags?.find((tag) => tag.value === tagId)?.label || tagId;
}

/**
 * Resolve a `person` entity id to its friendly name, falling back to the id itself.
 * Unlike `deviceName`, the fallback is deliberate: a completion's "who" is a name the
 * history line is built around, so `person.sam` still says more there than a blank.
 */
export function personName(hass: Hass | undefined, entityId: string): string {
  const friendly = hass?.states?.[entityId]?.attributes?.friendly_name;
  return typeof friendly === 'string' && friendly ? friendly : entityId;
}

/**
 * Whether *task* can only be completed by scanning its tag. Both halves are
 * required: the flag without a bound tag would describe a task nothing could ever
 * complete, so it reads as "not locked" rather than "locked forever".
 */
export function scanRequired(task: Partial<Task>): boolean {
  return !!task.tag_id && !!task.require_tag_scan;
}

/**
 * Whether *task* is a one-off that is done: no next due date, and a completion.
 * This is the task the Completed group holds.
 */
export function isCompletedOneOff(
  task: Pick<Task, 'recurrence_type' | 'next_due' | 'last_completed'>,
): boolean {
  return task.recurrence_type === 'one-off' && !task.next_due && !!task.last_completed;
}

// ── panel routing ────────────────────────────────────────────────────────────

/** The navigable view: the panel's own tabs, or a companion tab (`tab`). */
export type PanelView = 'tasks' | 'appliances' | 'settings' | 'tab';

/**
 * The first URL segments that a companion tab id can never be: the 3 that the panel
 * routes itself, then the segments that Home Keeper keeps for pages it can add later,
 * such as a launcher that holds many tabs. The backend keeps the same list in
 * `panel_tabs.RESERVED_TAB_IDS`, and `panel-tab-ids-parity.test.js` compares the 2.
 */
export const RESERVED_TAB_IDS = [
  'tasks',
  'appliances',
  'settings',
  'apps',
  'calendar',
  'companions',
  'dashboard',
  'help',
  'history',
  'more',
  'notifications',
  'overview',
  'profiles',
  'search',
] as const;

/** The segment after `/appliances` that names the Parts mode. */
export const PARTS_SEGMENT = 'parts';

/** A companion tab id, the same pattern as `panel_tabs.TAB_ID_PATTERN`. */
export const PANEL_TAB_ID_RE = /^[a-z][a-z0-9-]{1,30}$/;

/**
 * The version of the host object that the panel gives to a companion tab. A tab
 * that needs a higher version shows a message to update Home Keeper.
 */
export const PANEL_HOST_API = 1;

/**
 * Normalize the path inside a companion tab: `/a/b`, or `''` for the tab root.
 *
 * The result can never leave the tab. A `.` or `..` segment is removed, a backslash
 * counts as a slash, empty segments are removed, and a query or a fragment is cut
 * off, because the panel route has only a path.
 */
export function normalizeTabPath(path: unknown): string {
  const raw = String(path ?? '')
    .split(/[?#]/)[0]
    .replace(/\\/g, '/');
  const segments = raw.split('/').filter((s) => s && s !== '.' && s !== '..');
  return segments.length ? `/${segments.join('/')}` : '';
}

/**
 * The panel route of a link, or null if the link goes to another place.
 *
 * *href* is resolved against *origin*. The result is the part after *prefix*
 * (`/tasks/t1`, or `''` for the panel root). Another origin, or a path outside the
 * prefix, gives null, so the browser opens it as usual.
 */
export function panelSubPath(href: string, origin: string, prefix: string): string | null {
  let url: URL;
  try {
    url = new URL(href, origin);
  } catch {
    return null;
  }
  if (url.origin !== origin) return null;
  if (url.pathname === prefix) return '';
  return url.pathname.startsWith(`${prefix}/`) ? url.pathname.slice(prefix.length) : null;
}

/**
 * The companion tabs that the tab bar shows: every tab that is not hidden, sorted by
 * `order`, then by title, then by id. The backend sends them in this order too, and
 * the sort here keeps the order also if that changes.
 */
export function visiblePanelTabs<T extends { id: string; title: string; order: number }>(
  tabs: readonly T[],
  hidden: readonly string[] | null | undefined,
): T[] {
  const off = new Set(hidden ?? []);
  return tabs
    .filter((tab) => !off.has(tab.id))
    .sort(
      (a, b) =>
        a.order - b.order ||
        a.title.toLowerCase().localeCompare(b.title.toLowerCase()) ||
        a.id.localeCompare(b.id),
    );
}

/**
 * The sub-tabs an appliance's detail page is divided into. Each is a URL of its own,
 * so Back leaves a sub-tab the same way it leaves any other destination.
 *
 * `parts` is the default: it is the reason most appliances exist in Home Keeper.
 */
export const ASSET_TABS = [
  'parts',
  'tasks',
  'documents',
  'details',
  'related',
  'history',
] as const;
export type AssetTab = (typeof ASSET_TABS)[number];
export const DEFAULT_ASSET_TAB: AssetTab = 'parts';

/**
 * The sub-tabs a task's detail page is divided into, mirroring the appliance page so
 * the two read the same way. `schedule` is the default: what a task is and when it
 * is next due is the page's first question. Its steps, its notes and its history come
 * after it.
 */
export const TASK_TABS = ['schedule', 'steps', 'notes', 'history'] as const;
export type TaskTab = (typeof TASK_TABS)[number];
export const DEFAULT_TASK_TAB: TaskTab = 'schedule';

/**
 * The Settings tab's sections, in the order they are shown. Each is a URL of its own
 * so a phone, which has no room for six sections at once, can show an index and open
 * one section at a time with Back working normally.
 *
 * Unlike an appliance sub-tab there is no default: `/settings` with no section is the
 * index itself, which is a real destination rather than a redirect.
 */
export const SETTINGS_SECTIONS = [
  'general',
  'duetime',
  'cost',
  'shopping',
  'problem',
  'skipsnooze',
  'profiles',
  'notifications',
  'companions',
  'transfer',
] as const;
export type SettingsSection = (typeof SETTINGS_SECTIONS)[number];

/**
 * A fully-resolved panel location: which tab is shown and, optionally, the
 * detail page open on top of it. This is the panel's entire navigation state —
 * it round-trips losslessly with the URL via {@link parseRoute} / {@link buildPath}
 * so the URL can be the single source of truth (high-fidelity deep linking).
 *
 * An appliance detail also carries which of its sub-tabs is open, and the Settings
 * tab carries which of its sections is open (none meaning the section index).
 */
export interface PanelLocation {
  view: PanelView;
  detail: { kind: 'task' | 'asset'; id: string; tab?: AssetTab | TaskTab; part?: string } | null;
  section?: SettingsSection;
  /** The companion tab id, when `view` is `tab`. */
  tab?: string;
  /** The path inside the companion tab (`/a/b`, or `''` for its root). */
  path?: string;
  /** The Parts mode of the Appliances tab (`/appliances/parts`), when `view` is
   *  `appliances` and no detail is open. */
  parts?: boolean;
}

/**
 * Decode one path segment. A malformed escape, such as `%E0` or `50%off`, gives the
 * raw segment, because `decodeURIComponent` throws on it and the route setter must
 * not throw (F04-3).
 */
function safeDecode(segment: string): string {
  try {
    return decodeURIComponent(segment);
  } catch {
    return segment;
  }
}

/**
 * The mark that starts the URL form of a dot segment. {@link encodeRouteSegment}
 * writes every other `~` as `%7E`, so the mark is never part of a value.
 */
const DOT_MARK = '~';

/**
 * The URL form of 1 path segment: an id, a part id or a segment of a tab path.
 *
 * `encodeURIComponent` keeps `.` and `~`. A browser removes a `.` or `..` segment from
 * a URL, also as `%2E%2E`, so the ids `.` and `..` get the {@link DOT_MARK} in front.
 */
export function encodeRouteSegment(value: string): string {
  if (value === '.' || value === '..') return DOT_MARK + value;
  return encodeURIComponent(value).replace(/~/g, '%7E');
}

/** The value of 1 path segment: the inverse of {@link encodeRouteSegment}. */
export function decodeRouteSegment(segment: string): string {
  const dots = segment.slice(DOT_MARK.length);
  if (segment.startsWith(DOT_MARK) && (dots === '.' || dots === '..')) return dots;
  return safeDecode(segment);
}

/** The segments of a tab path with no empty, `.` or `..` segment. A backslash counts
 *  as a slash. */
function tabSegments(path: string): string[] {
  return path
    .replace(/\\/g, '/')
    .split('/')
    .filter((s) => s && s !== '.' && s !== '..');
}

/**
 * The value of a companion tab path from the URL: {@link normalizeTabPath}, then each
 * segment decoded. A segment that decodes to a slash or to a dot segment is cleaned
 * again, so the result can never leave the tab.
 */
function decodeTabPath(raw: string): string {
  const decoded = tabSegments(normalizeTabPath(raw)).map(decodeRouteSegment).join('/');
  const segments = tabSegments(decoded);
  return segments.length ? `/${segments.join('/')}` : '';
}

/** The URL form of a companion tab path: each segment encoded. */
function encodeTabPath(path: string | undefined): string {
  return tabSegments(String(path ?? ''))
    .map((s) => `/${encodeRouteSegment(s)}`)
    .join('');
}

/**
 * Parse the panel's route path (the part after the `/home-keeper` prefix that HA
 * hands the panel) into a {@link PanelLocation}. Unknown/empty paths fall back to
 * the tasks list. The asset detail lives under the `appliances` segment but keeps
 * the internal `asset` kind.
 *
 * A third segment names an appliance sub-tab (`/appliances/<id>/documents`) or a
 * task sub-tab (`/tasks/<id>/history`). Under the parts tab a fourth segment names
 * one part (`/appliances/<id>/parts/<part_id>`), which the page scrolls to and
 * marks. A task's part chip links there. An unrecognised one falls back to the
 * default rather than 404-ing, and a bare `/appliances/<id>` — every link minted
 * before sub-tabs existed, including the `configuration_url` on already-registered
 * devices — keeps resolving. A bare `/tasks/<id>` likewise.
 *
 * Under `settings` the second segment names a section (`/settings/notifications`).
 * An unrecognised one falls back to the section index, not to a default section: a
 * bare `/settings` is the index, and a typo should land there rather than somewhere
 * arbitrary.
 */
export function parseRoute(path: string | undefined | null): PanelLocation {
  // Stryker disable next-line StringLiteral: equivalent — a null path with any other
  // slash-free default parses to the same location, so no test can tell them apart.
  const parts = String(path ?? '')
    .split('/')
    .map((p) => p.trim())
    .filter(Boolean);
  // An unknown first segment that has the shape of a companion tab id is kept, so it
  // can resolve when the tab list loads. The panel goes to the task list if no tab
  // has the id.
  const first = parts[0];
  if (
    first &&
    PANEL_TAB_ID_RE.test(first) &&
    !(RESERVED_TAB_IDS as readonly string[]).includes(first)
  ) {
    // Only spaces and slashes come before the first segment, so its first match is it.
    const raw = String(path);
    const rest = raw.slice(raw.indexOf(first) + first.length);
    return { view: 'tab', detail: null, tab: first, path: decodeTabPath(rest) };
  }
  const view: PanelView =
    parts[0] === 'appliances' ? 'appliances' : parts[0] === 'settings' ? 'settings' : 'tasks';
  if (view === 'settings') {
    // Short-circuit rather than falling back to '': an empty-string default is
    // indistinguishable from any other non-section string here, so it would only
    // add a mutant no test could ever kill.
    const raw = parts[1] && decodeRouteSegment(parts[1]);
    return raw && (SETTINGS_SECTIONS as readonly string[]).includes(raw)
      ? { view, detail: null, section: raw as SettingsSection }
      : { view, detail: null };
  }
  // `/appliances/parts` is the parts overview, also with a stray segment after it. An
  // appliance with the id `parts` has a sub-tab after it, because `buildPath` always
  // writes its sub-tab.
  if (
    view === 'appliances' &&
    parts[1] === PARTS_SEGMENT &&
    // Stryker disable next-line StringLiteral: equivalent. Any text that is not a sub-tab
    // gives the same result as no segment.
    !(ASSET_TABS as readonly string[]).includes(decodeRouteSegment(parts[2] ?? ''))
  ) {
    return { view, detail: null, parts: true };
  }
  // Only the tasks/appliances lists drill into a detail page.
  if (parts[1]) {
    const kind = view === 'appliances' ? 'asset' : 'task';
    if (kind === 'asset') {
      // Short-circuit rather than defaulting to '', for the same reason the settings
      // branch does: an empty-string default is indistinguishable from any other
      // non-tab string, so it only adds a mutant no test could ever kill.
      const raw = parts[2] && decodeRouteSegment(parts[2]);
      const tab =
        raw && (ASSET_TABS as readonly string[]).includes(raw)
          ? (raw as AssetTab)
          : DEFAULT_ASSET_TAB;
      const id = decodeRouteSegment(parts[1]);
      // A part segment counts only under an explicit parts tab, the one tab that
      // lists parts. A bogus tab falls back to parts, but its segment is no part.
      const part = raw === 'parts' && parts[3] ? decodeRouteSegment(parts[3]) : '';
      return part
        ? { view, detail: { kind, id, tab, part } }
        : { view, detail: { kind, id, tab } };
    }
    // A task page has sub-tabs of its own, resolved the same way.
    // Stryker disable next-line LogicalOperator: equivalent. With no segment, `||`
    // decodes "undefined", which is no tab, so the default tab is kept.
    const raw = parts[2] && decodeRouteSegment(parts[2]);
    const tab =
      raw && (TASK_TABS as readonly string[]).includes(raw) ? (raw as TaskTab) : DEFAULT_TASK_TAB;
    return { view, detail: { kind, id: decodeRouteSegment(parts[1]), tab } };
  }
  return { view, detail: null };
}

/**
 * Build the route path (under the panel prefix) for a {@link PanelLocation} —
 * the inverse of {@link parseRoute}. The detail page's URL segment derives from
 * the view, so a task detail is `/tasks/<id>` and an asset detail is
 * `/appliances/<id>`, plus its sub-tab where one is open.
 *
 * The default sub-tab is left off the URL: `/appliances/<id>` and
 * `/appliances/<id>/parts` are the same page, and the shorter one is what a link
 * to an appliance should look like.
 *
 * A Settings section appends itself the same way, and no section means the index.
 */
export function buildPath(loc: PanelLocation): string {
  if (loc.view === 'tab') return `/${loc.tab ?? ''}${encodeTabPath(loc.path)}`;
  if (loc.view === 'settings') {
    return loc.section ? `/settings/${loc.section}` : '/settings';
  }
  if (!loc.detail) {
    return loc.view === 'appliances' && loc.parts ? `/appliances/${PARTS_SEGMENT}` : `/${loc.view}`;
  }
  const base = `/${loc.view}/${encodeRouteSegment(loc.detail.id)}`;
  const tab = loc.detail.tab;
  // A part is always written under an explicit parts tab, even though parts is the
  // default tab: `/appliances/<id>/<part_id>` would read as a sub-tab.
  if (loc.detail.kind === 'asset' && loc.detail.part && (tab ?? DEFAULT_ASSET_TAB) === 'parts') {
    return `${base}/parts/${encodeRouteSegment(loc.detail.part)}`;
  }
  const dflt = loc.detail.kind === 'asset' ? DEFAULT_ASSET_TAB : DEFAULT_TASK_TAB;
  // `/appliances/parts` is the parts overview, so that appliance keeps its sub-tab.
  const keepTab = loc.detail.kind === 'asset' && loc.detail.id === PARTS_SEGMENT;
  return keepTab || (tab && tab !== dflt) ? `${base}/${tab ?? dflt}` : base;
}

// ── completion history ───────────────────────────────────────────────────────

/** Parsed, valid completion timestamps sorted newest-first. */
export function sortedCompletions(completions?: { ts: string }[]): Date[] {
  return (completions || [])
    .map((c) => new Date(c.ts))
    .filter((d) => !Number.isNaN(d.getTime()))
    .sort((a, b) => b.getTime() - a.getTime());
}

/**
 * The durations the snooze dialog offers, in order, plus the custom escape hatch.
 *
 * One home for the list so the dialog, its labels and any future "editable presets"
 * option all read the same definition. `custom` carries no offset — it reveals a
 * date-time field instead.
 */
export const SNOOZE_PRESETS = [
  { id: '1h', hours: 1 },
  { id: '4h', hours: 4 },
  { id: '1d', days: 1 },
  { id: '1w', days: 7 },
  { id: '1mo', months: 1 },
  { id: 'custom' },
] as const;

export type SnoozePresetId = (typeof SNOOZE_PRESETS)[number]['id'];

/** The preset the dialog opens on. A week is the middle of the range and the one a
 *  "not this time" deferral most often means. */
export const DEFAULT_SNOOZE_PRESET: SnoozePresetId = '1w';

/**
 * The length of a snooze preset in whole hours, or `null` for `custom`.
 *
 * A month counts as 30 days (720 hours). That is the value a task stores as its own
 * snooze length, because the backend and a notification measure a snooze in hours.
 */
export function snoozePresetHours(id: SnoozePresetId): number | null {
  const preset = SNOOZE_PRESETS.find((p) => p.id === id) as
    | { hours?: number; days?: number; months?: number }
    | undefined;
  if (!preset) return null;
  if (preset.hours) return preset.hours;
  if (preset.days) return preset.days * 24;
  if (preset.months) return preset.months * 720;
  return null;
}

/** The preset whose length is exactly *hours*, or `null` when no preset matches. */
export function snoozePresetForHours(hours: number): SnoozePresetId | null {
  return SNOOZE_PRESETS.find((p) => snoozePresetHours(p.id) === hours)?.id ?? null;
}

// parity: snooze_hours
/**
 * A task's own snooze length in whole hours, or `null` when it has none.
 *
 * The backend stores an integer of 1 or more, or null. Anything else (a task from an
 * older version has no key at all) means "use the usual length".
 */
export function taskSnoozeHours(task: { snooze_hours?: unknown } | null | undefined): number | null {
  const hours = task?.snooze_hours;
  return typeof hours === 'number' && Number.isInteger(hours) && hours >= 1 ? hours : null;
}

/**
 * Resolve a snooze preset to a real instant, measured from *from*.
 *
 * Month arithmetic clamps a day the target month does not have (Jan 31 + 1 month is
 * Feb 28), matching what the backend's `recurrence.add_months` does — so the date the
 * dialog previews is the date the task ends up with. Returns `null` for `custom`,
 * which has no offset of its own.
 */
export function resolveSnoozePreset(id: SnoozePresetId, from: Date): Date | null {
  const preset = SNOOZE_PRESETS.find((p) => p.id === id);
  if (!preset || id === 'custom') return null;
  const out = new Date(from.getTime());
  const spec = preset as { hours?: number; days?: number; months?: number };
  if (spec.hours) out.setHours(out.getHours() + spec.hours);
  if (spec.days) out.setDate(out.getDate() + spec.days);
  if (spec.months) {
    const day = out.getDate();
    // Set the day to 1 before shifting the month: `setMonth` on the 31st of a month
    // whose target is shorter rolls *forward* into the next month (Jan 31 -> Mar 3),
    // which is the opposite of clamping.
    out.setDate(1);
    out.setMonth(out.getMonth() + spec.months);
    const lastDay = new Date(out.getFullYear(), out.getMonth() + 1, 0).getDate();
    out.setDate(Math.min(day, lastDay));
  }
  return out;
}

export interface CompletionStats {
  count: number;
  last?: Date;
  /** Mean days between completions (only when there are at least two). */
  avgIntervalDays?: number;
}

/** Count, most-recent completion, and average cadence for a completion list. */
export function completionStats(completions?: { ts: string }[]): CompletionStats {
  const dates = sortedCompletions(completions);
  const stats: CompletionStats = { count: dates.length };
  if (dates.length) stats.last = dates[0];
  if (dates.length >= 2) {
    const spanMs = dates[0].getTime() - dates[dates.length - 1].getTime();
    stats.avgIntervalDays = Math.round(spanMs / (dates.length - 1) / 86_400_000);
  }
  return stats;
}

/**
 * How much a meter advanced between completions, per row and in summary.
 *
 * `byTs` holds each completion's own interval, keyed by that completion's `ts`, so a
 * row renderer looks up its own figure without re-deriving the list. The oldest
 * completion has no predecessor and so no entry. The four summary figures are absent
 * until there are two readings to subtract.
 */
export interface UsageIntervalStats {
  byTs: Map<string, number>;
  /** How many intervals the summary is computed over. */
  count: number;
  /** The most recent interval. */
  last?: number;
  average?: number;
  shortest?: number;
  longest?: number;
}

/** A `Z` or a `±HH:MM` / `±HHMM` tail — the shapes Home Assistant writes. */
// Stryker disable next-line Regex: equivalent — dropping the anchor only admits text
// carrying an offset somewhere other than the end, and `new Date` answers NaN for all
// of it, so the parse filter below rejects it either way.
const TS_HAS_OFFSET = /(?:Z|[+-]\d{2}:?\d{2})$/i;

// parity: usage_intervals
/**
 * The usage between consecutive completions — "the last oil change ran 15,400 km".
 *
 * Mirrors `sensor_tasks.usage_intervals` / `usage_interval_stats` on the backend, which
 * publishes the same four figures as attributes; both exist so the panel can render the
 * history without a round trip, and both are the one place the rule is written down.
 *
 * Entries are ordered by parsed timestamp, not by position: `completions` keeps
 * insertion order, so a back-dated completion sits at the end of the list. A negative
 * difference is dropped, because the meter was reset or replaced between the two
 * completions and there is no usage figure to report; a zero difference is kept, since
 * two completions at the same reading really are 0 units apart.
 *
 * Skips are not passed in. A skip resets the meter too, but it records work that was
 * *not* done, so an interval spanning one is still a single service interval — the same
 * rule that keeps a skip out of the completion tally and the cadence.
 */
export function usageIntervalStats(
  completions?: { ts: string; reading?: number }[],
): UsageIntervalStats {
  // Stryker disable next-line ArrayDeclaration: equivalent — the stand-in entry the
  // mutator puts in the empty fallback has no numeric `reading`, so the filter below
  // drops it and the result is the same empty list either way.
  const dated = (completions || [])
    // `Number.isFinite` does not coerce, so that one call is the whole reading guard: a
    // string reading, a boolean, `undefined`, `NaN` and `Infinity` all answer false.
    // (The backend needs an explicit `isinstance` beside it, because `float()` there
    // *would* coerce the string and `True` really is an `int`.)
    //
    // The stamp has to carry a UTC offset. `new Date` reads an offset-free stamp as the
    // viewer's own zone, so the same history would order differently in Berlin and in
    // Seattle, and the backend refuses to compare it against an offset-bearing one at
    // all. Neither is an answer, so both sides drop it.
    .filter((c) => Number.isFinite(c.reading) && TS_HAS_OFFSET.test(c.ts))
    .map((c) => ({ ts: c.ts, at: new Date(c.ts).getTime(), reading: c.reading as number }))
    // The offset test above reads the tail, not the whole stamp, so text that merely
    // ends in one still has to be parsed before it can be ordered.
    .filter((c) => !Number.isNaN(c.at))
    .sort((a, b) => a.at - b.at);
  const byTs = new Map<string, number>();
  const gaps: number[] = [];
  for (let i = 1; i < dated.length; i += 1) {
    const gap = dated[i].reading - dated[i - 1].reading;
    if (gap < 0) continue;
    byTs.set(dated[i].ts, gap);
    gaps.push(gap);
  }
  const stats: UsageIntervalStats = { byTs, count: gaps.length };
  if (gaps.length) {
    stats.last = gaps[gaps.length - 1];
    stats.average = gaps.reduce((sum, gap) => sum + gap, 0) / gaps.length;
    stats.shortest = Math.min(...gaps);
    stats.longest = Math.max(...gaps);
  }
  return stats;
}

/**
 * The only two fields that decide which appliance a task belongs to. Narrower than
 * `Task` on purpose, so the task form can ask the same question of a half-filled
 * draft rather than keeping a second copy of the rule.
 */
export type TaskAssociation = Pick<Task, 'device_id' | 'source'>;

/**
 * How strongly a task is associated with an appliance: 1 is the strongest link
 * and 0 means none. `taskRelatesToAsset` is this predicate's boolean face and
 * `assetsForTask` is its ordering, so the two can never disagree about what
 * counts as related.
 */
function assetRank(task: TaskAssociation, asset: Asset): number {
  // The task exists *because* of this appliance's part, or takes its parts.
  // Nothing beats that.
  if (stockLinks(task).some((link) => link.asset_id === asset.id)) return 1;
  const dev = task.device_id;
  if (!dev) return 0;
  if (asset.device_id && dev === asset.device_id) return 2;
  // A related device is a many-to-one link, so it is the weakest claim.
  // Stryker disable next-line ArrayDeclaration: equivalent — the stand-in the mutator
  // puts in the empty fallback is not a device id, so `includes` answers false either
  // way. Only a task whose device_id were that literal string could tell them apart.
  if ((asset.related_device_ids || []).includes(dev)) return 3;
  return 0;
}

/**
 * True when a task is associated with an appliance — mirrors the backend's
 * `assets.task_relates_to_asset` so the panel can group history client-side.
 */
export function taskRelatesToAsset(task: Task, asset: Asset): boolean {
  return assetRank(task, asset) > 0;
}

/** Every loaded task associated with an appliance. */
export function tasksForAsset(asset: Asset, tasks: Task[]): Task[] {
  return tasks.filter((task) => taskRelatesToAsset(task, asset));
}

/**
 * Every appliance a task is associated with, strongest association first — the
 * inverse of `tasksForAsset`. A device can be claimed by more than one appliance
 * (a related device is a many-to-one link), so the order is what decides which
 * one a single-destination surface picks.
 *
 * Ranked, strongest first:
 *   1. an appliance whose part the task is or takes (`stockLinks`: a wear part's
 *      `source.part`, or each consumable link in `source.parts`) — the task exists
 *      because of that appliance, so nothing beats it;
 *   2. the appliance the device belongs to (`asset.device_id`);
 *   3. an appliance that merely lists the device as related.
 * An archived appliance always ranks below a live one at the same strength: it is
 * still the right answer when it is the only one, and never the right answer when
 * a live appliance claims the same device.
 */
export function assetsForTask(task: TaskAssociation, assets: Asset[]): Asset[] {
  // No index tiebreak: `Array.prototype.sort` is stable, so appliances with an equal
  // claim keep the order they were given.
  return assets
    .map((asset) => ({ asset, rank: assetRank(task, asset) }))
    .filter((x) => x.rank > 0)
    .sort(
      (a, b) =>
        Number(Boolean(a.asset.archived_at)) - Number(Boolean(b.asset.archived_at)) ||
        a.rank - b.rank,
    )
    .map((x) => x.asset);
}

/**
 * The one appliance a task is about, or `undefined` when none claims it. What a
 * task's device chip opens, and what the task form scopes its consumable picker
 * to — one ranking, so the two cannot disagree about which appliance a task
 * belongs to.
 */
export function assetForTask(task: TaskAssociation, assets: Asset[]): Asset | undefined {
  return assetsForTask(task, assets)[0];
}

/** Compact one-line summary of an asset's notable metadata for the card. */
export function assetSummary(
  asset: Asset,
  areas?: Record<string, HassArea>,
): string {
  const bits: string[] = [];
  const makeModel = [asset.manufacturer, asset.model].filter(Boolean).join(' ');
  if (makeModel) bits.push(makeModel);
  const area = areaName(areas, asset.area_id);
  if (area) bits.push(area);
  const partCount = asset.parts?.length ?? 0;
  if (partCount) bits.push(tn('asset.parts', partCount));
  return bits.length ? bits.join(' · ') : t('asset.noDetails');
}

export interface AssetTreeEntry<T> {
  item: T;
  depth: number;
}

/**
 * Flatten a list of assets into depth-first render order, respecting the
 * parent_asset_id hierarchy. Assets whose parent is absent from the input
 * are promoted to roots (handles cross-filter cases). Siblings at each
 * level are sorted using the caller's comparator.
 */
export function buildAssetTree<
  T extends { id: string; parent_asset_id?: string | null },
>(assets: T[], compare: (a: T, b: T) => number): AssetTreeEntry<T>[] {
  const ids = new Set(assets.map((a) => a.id));
  const children = new Map<string, T[]>();
  const roots: T[] = [];

  for (const a of assets) {
    const pid = a.parent_asset_id;
    if (pid && ids.has(pid)) {
      const arr = children.get(pid);
      if (arr) arr.push(a);
      else children.set(pid, [a]);
    } else {
      roots.push(a);
    }
  }

  roots.sort(compare);
  for (const arr of children.values()) arr.sort(compare);

  const result: AssetTreeEntry<T>[] = [];
  const visited = new Set<string>();

  const walk = (nodes: T[], depth: number): void => {
    for (const node of nodes) {
      if (visited.has(node.id)) continue;
      visited.add(node.id);
      result.push({ item: node, depth });
      const kids = children.get(node.id);
      if (kids) walk(kids, depth + 1);
    }
  };

  walk(roots, 0);

  // Assets trapped in a pure cycle (A→B→A) have no root — promote any
  // un-visited ones so they still appear in the output.
  if (visited.size < assets.length) {
    const remaining = assets.filter((a) => !visited.has(a.id));
    remaining.sort(compare);
    walk(remaining, 0);
  }

  return result;
}
