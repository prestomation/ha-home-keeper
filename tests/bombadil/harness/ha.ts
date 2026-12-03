/**
 * Generic Bombadil harness for a Home Assistant custom panel and card.
 *
 * Nothing in this file names Home Keeper. A port (Car Keeper) copies the whole
 * `harness/` folder and writes its own product specification, which calls
 * `haHarness(...)` with its own element names and command prefix.
 *
 * Three facts about Home Assistant shape this file:
 *
 * 1. The UI is shadow DOM all the way down. `document.activeElement` is always the
 *    `home-assistant` host, so the stock Bombadil `inputs` generator never types.
 *    `deepActive` follows the shadow roots to the real input.
 * 2. Login is a token in `localStorage.hassTokens`. Bombadil cannot load a
 *    Playwright storage state, so the `login` custom action writes the token that
 *    `tokens.mjs` copied from the e2e global setup.
 * 3. Every data action goes over 1 websocket. Bombadil sees only the navigation
 *    response, so `install` wraps `hass.connection` in the page and keeps a log on
 *    `window.__bmb`. An extractor runs in the page's main world, and the log
 *    stays until the page reloads.
 */
import { always, eventually, next, now, type Formula } from '@antithesishq/bombadil';
import type { ActionGenerator } from '@antithesishq/bombadil/actions';
import {
  actions,
  extract,
  getFingerprint,
  registerCustomAction,
  weighted,
  type ActionTemplate,
  type State,
} from '@antithesishq/bombadil/browser';
import tokens from '../.auth/tokens.json';
import { REPORT_WITHIN_MS, dialogErrorCount, queryAll, unreported } from './reported.ts';

export { queryAll };

export interface HarnessOptions {
  /** Tag names of the product elements, for example `my-panel` and `my-card`. */
  roots: string[];
  /** Extra body-level or HA-level surfaces that the product opens. */
  overlays: string[];
  /** Selector of the product's confirmation scrim. */
  confirmScrim: string;
  /** `data-*` weight of the Cancel button in the scrim. Any other button confirms. */
  cancelWeight: string;
  /** Websocket command prefix of the product, for example `home_keeper/`. */
  wsPrefix: string;
  /** Service domain of the product, for example `home_keeper`. */
  domain: string;
  /** Regex source: a command or service name that loses data. */
  destructive: string;
  /**
   * Regex source: a read command. The product retries a read and shows a load
   * error in place, so a failed read needs no toast.
   */
  reads: string;
  /** Selectors of open overlays, for the focus property. */
  openOverlays: string[];
  /** Selectors of a loading indicator. */
  spinners: string[];
  /** Regex sources of console errors that are not a product fault. */
  consoleAllow: string[];
  /** Regex sources of failed URLs that are not a product fault. */
  httpAllow: string[];
}

/** The attribute that the typed HTML probe carries. */
export const PROBE_ATTR = 'data-bmb-probe';

interface SentEntry {
  t: number;
  type: string;
  name: string;
  unconfirmed?: boolean;
  dry?: boolean;
}
interface FailEntry {
  t: number;
  name: string;
  code: string;
}
interface Bmb {
  sent: SentEntry[];
  unconfirmed: SentEntry[];
  failed: FailEntry[];
  notes: number[];
  /** Times at which an error alert was visible in an open dialog. */
  alerts: number[];
  http: string[];
  log: string[];
  bornAt: number;
  wrapped: boolean;
  lastConfirmAt: number;
  lastToastAt: number;
  lastUrl: string;
  lastUrlAt: number;
  conn?: unknown;
}

const CAP = 40;
const push = <T>(list: T[], item: T) => {
  list.push(item);
  if (list.length > CAP) list.shift();
};

// ── DOM helpers ──────────────────────────────────────────────────────────────
// `@antithesishq/bombadil/browser/dom` has the same helpers, but the package does
// not export that module, so a release can move it. These are local copies.

function clickablePoint(el: Element): { x: number; y: number } | null {
  const r = el.getBoundingClientRect();
  return r.width > 0 && r.height > 0 ? { x: r.left + r.width / 2, y: r.top + r.height / 2 } : null;
}

function isVisible(w: Window, el: Element): boolean {
  const style = w.getComputedStyle(el);
  return style.display !== 'none' && style.visibility !== 'hidden' && parseFloat(style.opacity || '1') > 0;
}

function inViewport(w: Window, p: { x: number; y: number }): boolean {
  return p.x >= 0 && p.x <= w.innerWidth && p.y >= 0 && p.y <= w.innerHeight;
}

/** Walk the shadow roots down to the element that has the focus. */
export function deepActive(doc: Document): Element | null {
  let el: Element | null = doc.activeElement;
  while (el && el.shadowRoot && el.shadowRoot.activeElement) el = el.shadowRoot.activeElement;
  return el;
}

/** Every element that matches *selector*, in the light and shadow trees. */
export function deepAll(doc: Document, selector: string): Element[] {
  return doc.body ? queryAll(doc.body, selector) : [];
}

/** Name of the command or the service in a websocket message. */
function messageName(msg: Record<string, unknown>): string {
  if (msg.type === 'call_service') return `${String(msg.domain)}.${String(msg.service)}`;
  return String(msg.type ?? '');
}

/**
 * Put the probes in the page, once per document. The wrapper of the websocket and
 * the click listener stay until the page reloads. Each extractor calls this first,
 * because the extractor order is not documented.
 */
function install(state: State, o: HarnessOptions): Bmb {
  const w = state.window as unknown as { __bmb?: Bmb } & Window;
  const d = state.document;
  if (!w.__bmb) {
    const b: Bmb = {
      sent: [],
      unconfirmed: [],
      failed: [],
      notes: [],
      alerts: [],
      http: [],
      log: [],
      bornAt: Date.now(),
      wrapped: false,
      lastConfirmAt: 0,
      lastToastAt: 0,
      lastUrl: '',
      lastUrlAt: 0,
    };
    w.__bmb = b;
    // A click on a scrim button that is not Cancel is a confirmation. A click on
    // the HA toast is the Undo of a Done, which is its own confirmation.
    d.addEventListener(
      'click',
      (ev) => {
        const path = ev.composedPath() as Element[];
        const inScrim = path.some((el: Element) => el.matches?.(o.confirmScrim));
        const button = path.find((el) => el.tagName === 'HA-BUTTON');
        if (inScrim && button && button.getAttribute('data-hk-weight') !== o.cancelWeight) {
          b.lastConfirmAt = Date.now();
        }
        if (path.some((el) => el.tagName === 'HA-TOAST')) b.lastToastAt = Date.now();
      },
      true,
    );
    w.addEventListener('hass-notification', () => push(b.notes, Date.now()));
    const allow = o.httpAllow.map((s) => new RegExp(s));
    try {
      new PerformanceObserver((list) => {
        for (const e of list.getEntries() as PerformanceResourceTiming[]) {
          const status = (e as unknown as { responseStatus?: number }).responseStatus ?? 0;
          if (status >= 400 && !allow.some((re) => re.test(e.name))) {
            push(b.http, `${status} ${e.name}`);
          }
        }
      }).observe({ type: 'resource', buffered: true });
    } catch {
      /* an old browser has no responseStatus; the property then sees no entry */
    }
  }
  const b = w.__bmb;
  if (w.location.href !== b.lastUrl) {
    b.lastUrl = w.location.href;
    b.lastUrlAt = Date.now();
  }
  const ha = d.querySelector('home-assistant') as unknown as {
    hass?: { connection?: Record<string, unknown> };
  } | null;
  const conn = ha?.hass?.connection as
    | { sendMessagePromise: (m: Record<string, unknown>) => Promise<unknown>; __bmb?: boolean }
    | undefined;
  if (conn && !conn.__bmb) {
    conn.__bmb = true;
    b.wrapped = true;
    const destructive = new RegExp(o.destructive);
    const reads = new RegExp(o.reads);
    const original = conn.sendMessagePromise.bind(conn);
    conn.sendMessagePromise = (msg: Record<string, unknown>) => {
      const name = messageName(msg);
      const ours =
        name.startsWith(o.wsPrefix) ||
        (msg.type === 'call_service' && msg.domain === o.domain);
      const entry: SentEntry = { t: Date.now(), type: String(msg.type), name };
      if (ours) {
        const data = (msg.service_data ?? msg) as Record<string, unknown>;
        entry.dry = data.dry_run === true;
        const lost = destructive.test(name) && !entry.dry;
        const confirmed = Date.now() - b.lastConfirmAt < 10_000;
        const undo = Date.now() - b.lastToastAt < 10_000;
        if (lost && !confirmed && !undo) {
          entry.unconfirmed = true;
          push(b.unconfirmed, entry);
        } else if (lost) {
          // 1 confirmation covers the commands of 1 action, which go out together.
          // 2 s after the first, a new delete needs a new confirmation.
          // A start time of now - 8 s leaves 2 s of the 10 s window.
          const shortened = Date.now() - 8000;
          if (confirmed) b.lastConfirmAt = Math.min(b.lastConfirmAt, shortened);
          if (undo) b.lastToastAt = Math.min(b.lastToastAt, shortened);
        }
        push(b.sent, entry);
        b.log.push(name);
      }
      const p = original(msg);
      if (ours && !reads.test(name)) {
        p.catch((err: { code?: string; message?: string }) => {
          // No cap: each state drops the entries older than 5 s, so none is lost.
          b.failed.push({ t: Date.now(), name, code: String(err?.code ?? err?.message ?? err) });
        });
      }
      return p;
    };
  }
  return b;
}

/** Make every generic cell, property and action generator for 1 product. */
export function haHarness(o: HarnessOptions) {
  const rootSel = o.roots.join(',');

  // ── page state ─────────────────────────────────────────────────────────────
  const session = extract((state) => {
    let loggedIn = false;
    try {
      loggedIn = !!state.window.localStorage.getItem('hassTokens');
    } catch {
      // An error page or `about:blank` has no localStorage. 1 extractor that
      // throws stops the whole Bombadil run, so every read here is guarded.
    }
    return { loggedIn, url: state.window.location.href };
  });

  const probe = extract((state) => {
    const b = install(state, o);
    const t = Date.now();
    // A failed command that shows an error alert in an open dialog is reported. Note
    // the time of each state that has such an alert; `unreported` compares it.
    const alertShown =
      dialogErrorCount(state.document, o.openOverlays, (el) => {
        const r = el.getBoundingClientRect();
        return r.width > 0 && r.height > 0 && isVisible(state.window, el);
      }) > 0;
    if (alertShown) push(b.alerts, t);
    // Each entry is reported in 1 state only, so 1 fault is 1 violation.
    const due = b.failed.filter((f) => t - f.t > REPORT_WITHIN_MS);
    b.failed = b.failed.filter((f) => t - f.t <= REPORT_WITHIN_MS);
    return {
      unconfirmed: b.unconfirmed.splice(0).map((e) => e.name),
      // A failed product command that is older than 5 s and that the user did not see:
      // no toast, no error alert in an open dialog, and no validation answer.
      unreported: unreported(due, t, b.notes, b.alerts).map((f) => `${f.name}: ${f.code}`),
      http: b.http.splice(0),
      // The probes see the websocket. If HA renames or reshapes `hass.connection`,
      // the wrapper does not attach, and the websocket properties pass for no
      // reason. 10 s after a page load with a `hass`, the wrapper must be on.
      blind: !b.wrapped && t - b.bornAt > 10_000 && !!haHass(state.document),
      msSinceUrl: t - b.lastUrlAt,
    };
  });

  /**
   * How many times each product command went out since the page loaded. No
   * property reads it. It shows in the trace what the random walk reached.
   */
  const commands = extract((state) => {
    const b = install(state, o);
    const counts: Record<string, number> = {};
    for (const e of b.log) counts[e] = (counts[e] ?? 0) + 1;
    return counts;
  });

  const consoleErrors = extract((state) => {
    const allow = o.consoleAllow.map((s) => new RegExp(s));
    return state.console
      .filter((e) => e.level === 'error')
      .map((e) => e.args.map((a) => (typeof a === 'string' ? a : JSON.stringify(a))).join(' '))
      .map((m) => m.split('\n')[0]!.slice(0, 300))
      .filter((m) => !allow.some((re) => re.test(m)));
  });

  const uncaught = extract((state) =>
    state.errors.uncaughtExceptions.map((e) => {
      const head = `${e.text} ${(e.remote_object?.description ?? '').split('\n')[0]}`;
      // The top frames say whose code threw: the product bundle or HA.
      const frames = (e.stacktrace ?? [])
        .slice(0, 3)
        .map((f) => `${f.name || '?'}@${(f.url || '').split('/').pop()}:${f.line}`);
      return `${head.slice(0, 200)} [${frames.join(' < ')}]`;
    }),
  );

  const injected = extract((state) =>
    deepAll(state.document, `[${PROBE_ATTR}]`)
      .filter((el) => !el.closest('ha-markdown') && !hasHost(el, 'HA-MARKDOWN'))
      .map((el) => el.outerHTML.slice(0, 120)),
  );

  const overflow = extract((state) => {
    const d = state.document;
    const w = state.window;
    const out: string[] = [];
    const se = d.scrollingElement;
    if (se && se.scrollWidth > w.innerWidth + 1) out.push(`document ${se.scrollWidth}>${w.innerWidth}`);
    for (const root of deepAll(d, rootSel)) {
      const r = root.getBoundingClientRect();
      if (r.width > 0 && r.right > w.innerWidth + 1) out.push(`${root.tagName} right ${r.right}`);
      if (root.scrollWidth > root.clientWidth + 1 && root.clientWidth > 0) {
        out.push(`${root.tagName} ${root.scrollWidth}>${root.clientWidth}`);
      }
    }
    return out;
  });

  const spinning = extract((state) =>
    deepAll(state.document, rootSel).some((root) =>
      o.spinners.some((s) =>
        queryAll(root, s).some((el) => {
          const r = el.getBoundingClientRect();
          return r.width > 0 && isVisible(state.window, el);
        }),
      ),
    ),
  );

  const focus = extract((state) => {
    const b = install(state, o);
    const d = state.document;
    const open = o.openOverlays.some((s) =>
      deepAll(d, s).some((el) => el.getBoundingClientRect().width > 0),
    );
    const el = deepActive(d);
    // A page that loaded less than 2 s ago has the focus on its body by design.
    const young = Date.now() - b.bornAt < 2000;
    const lost =
      !young &&
      (!el || el === d.body || el === d.documentElement || el.tagName === 'HOME-ASSISTANT');
    return { open, lost };
  });

  // ── properties ────────────────────────────────────────────────────────────
  const properties = {
    noUncaughtExceptions: always(() => uncaught.current.length === 0),
    noConsoleErrors: always(() => consoleErrors.current.length === 0),
    noFailedHttpRequest: always(() => probe.current.http.length === 0),
    harnessSeesWebsocket: always(() => !probe.current.blind),
    destructiveCommandIsConfirmed: always(() => probe.current.unconfirmed.length === 0),
    // A failed write shows a toast or an error in an open dialog within 5 s.
    failedCommandIsReported: always(() => probe.current.unreported.length === 0),
    userTextNeverRendersAsHtml: always(() => injected.current.length === 0),
    noHorizontalOverflow: always(() => overflow.current.length === 0),
    // A spinner that shows goes away within 15 s.
    noStuckSpinner: always(
      now(() => spinning.current).implies(eventually(() => !spinning.current).within(15, 'seconds')),
    ),
    // When an overlay closes, the focus goes to an element within 1 s.
    focusSurvivesOverlayClose: always(
      now(() => focus.current.open).implies(
        next(
          now(() => focus.current.open).or(
            eventually(() => !focus.current.lost).within(1, 'seconds'),
          ),
        ),
      ),
    ),
  } satisfies Record<string, Formula>;

  // ── actions ─────────────────────────────────────────────────────────────────
  const login = registerCustomAction('login', async (_document, window) => {
    window.localStorage.setItem('hassTokens', tokens.hassTokens);
    // On the login page, go to the page that the login was for.
    const here = new URL(window.location.href);
    const back = here.searchParams.get('redirect_uri');
    window.location.href = back ? new URL(back).pathname : here.pathname;
  });

  /** Points that a click on a product surface can hit. HA chrome is left out. */
  const targets = extract((state) => {
    const d = state.document;
    const w = state.window;
    const roots = deepAll(d, [rootSel, o.confirmScrim, ...o.overlays].join(','));
    const sel =
      'a,button:not(:disabled),input:not(:disabled),textarea:not(:disabled),label[for],' +
      'summary,[role=button],[role=link],[role=checkbox],[role=radio],[role=switch],' +
      '[role=tab],[role=menuitem],[role=option],[role=treeitem]';
    const seen = new Set<Element>();
    const out: { fingerprint: ReturnType<typeof getFingerprint>; point: { x: number; y: number } }[] = [];
    for (const root of roots) {
      for (const el of queryAll(root, sel)) {
        if (seen.has(el)) continue;
        seen.add(el);
        if (el instanceof HTMLInputElement && el.type === 'file') continue;
        if (el instanceof HTMLAnchorElement && el.target === '_blank') continue;
        if (!(el instanceof HTMLInputElement) && !isVisible(w, el)) continue;
        const point = clickablePoint(el);
        if (!point || !inViewport(w, point)) continue;
        out.push({ fingerprint: getFingerprint(el), point });
      }
    }
    return out;
  });

  /** The type of the input that has the focus, through the shadow roots. */
  const focused = extract((state) => {
    const el = deepActive(state.document);
    if (el instanceof HTMLTextAreaElement) return 'textarea';
    if (el instanceof HTMLInputElement) return el.type || 'text';
    if (el instanceof HTMLElement && el.isContentEditable) return 'textarea';
    return null;
  });

  const loggedIn = () => session.current.loggedIn;

  const loginAction = actions(() => (loggedIn() ? [] : [login()]));

  const clicks = actions(() =>
    loggedIn() ? targets.current.map((t) => ({ Click: t }) as ActionTemplate) : [],
  );

  const keys: ActionTemplate[] = [
    { PressKey: { code: 8 } },
    { PressKey: { code: 9 } },
    { PressKey: { code: 13 } },
    { PressKey: { code: 27 } },
  ];
  const probeText: ActionTemplate = {
    TypeText: { text: { Regexp: `<i ${PROBE_ATTR}="1">[a-z]{1,6}</i>` } },
  };
  const typing = actions(() => {
    const type = focused.current;
    if (!loggedIn() || !type || type === 'file') return [];
    if (type === 'number') {
      return [...keys, { TypeText: { text: { Regexp: '-?[0-9]{1,4}(\\.[0-9]{1,2})?' } } }];
    }
    if (['text', 'search', 'textarea', 'url', 'email', 'tel'].includes(type)) {
      return weighted([
        [1, actions(() => keys)],
        [3, { TypeText: { text: { Text: [1, 30] } } }],
        [2, probeText],
      ]).generate();
    }
    return keys;
  });

  /** Scroll the inner scroller under the middle of the viewport. */
  const viewport = extract((state) => ({ w: state.window.innerWidth, h: state.window.innerHeight }));
  const scroll = actions(() => {
    if (!loggedIn()) return [];
    const origin = { x: viewport.current.w / 2, y: viewport.current.h / 2 };
    return [
      { ScrollDown: { origin, distance: viewport.current.h / 2 } },
      { ScrollUp: { origin, distance: viewport.current.h / 2 } },
    ];
  });

  // Back only to a page of the product. Back to the login page or to the blank
  // page before the first load tests the browser, not the product. Bombadil offers no
  // action on `about:blank` and stops with "no actions available". Home Assistant
  // The nightly run of 3 Dec 2026 went back to `about:blank` although the entry
  // before was a page of the product. So keep a margin: go back only when the 3
  // entries behind are pages of the product. `run.sh` also handles the error.
  const history = extract((state) => {
    const behind = state.navigationHistory.back.slice(-3);
    const origin = state.window.location.origin;
    return (
      behind.length === 3 &&
      behind.every((e) => e.url.startsWith(origin) && !e.url.includes('/auth/'))
    );
  });
  const back = actions(() => (loggedIn() && history.current ? ['Back'] : []));
  const reload = actions(() => (loggedIn() ? ['Reload'] : []));
  const wait = actions(() => ['Wait']);

  /** Navigate inside Home Assistant the way its own links do. */
  const goto = registerCustomAction('goto', async (_document, window, path: string) => {
    window.history.pushState(null, '', path);
    window.dispatchEvent(new CustomEvent('location-changed', { detail: { replace: false } }));
  });

  return {
    session,
    probe,
    commands,
    properties,
    loggedIn,
    goto,
    generators: { loginAction, clicks, typing, scroll, back, reload, wait },
  };
}

function haHass(d: Document): boolean {
  return !!(d.querySelector('home-assistant') as unknown as { hass?: unknown } | null)?.hass;
}

function hasHost(el: Element, tag: string): boolean {
  let node: Node | null = el;
  while (node) {
    const root = node.getRootNode() as ShadowRoot | Document;
    if (!(root instanceof ShadowRoot)) return false;
    if (root.host.tagName === tag) return true;
    node = root.host;
  }
  return false;
}
