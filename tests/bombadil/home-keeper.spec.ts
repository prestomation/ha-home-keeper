/**
 * Bombadil specification for the Home Keeper panel and card.
 *
 * The generic Home Assistant properties and actions come from `harness/ha.ts`.
 * This file holds only what knows Home Keeper: the element names, the command
 * prefix, the routes and the panel state that the routing properties read.
 * Run it with `bash tests/bombadil/run.sh` (see README.md).
 */
import { always, eventually, next, now } from '@antithesishq/bombadil';
import { actions, extract, weighted } from '@antithesishq/bombadil/browser';
import { deepAll, haHarness } from './harness/ha.ts';

const PANEL = '/home-keeper';

const hk = haHarness({
  roots: ['home-keeper-panel', 'home-keeper-card'],
  overlays: ['ha-toast'],
  confirmScrim: '.hk-confirm-scrim',
  cancelWeight: 'tertiary',
  wsPrefix: 'home_keeper/',
  domain: 'home_keeper',
  // The commands that `destructive-scan-parity.test.js` guards, as names on the wire.
  destructive: '^home_keeper[/.](delete_|remove_|import_data|import_upload)',
  reads: '^home_keeper/(get_|list_|sign_|upcoming_|installed_|preview_|export_)',
  openOverlays: ['.hk-confirm-scrim', 'ha-dialog[open]', 'ha-adaptive-dialog[open]'],
  spinners: ['ha-spinner', 'ha-circular-progress'],
  // The console echo of a failed request. `noFailedHttpRequest` checks the URL.
  consoleAllow: [
    '^Failed to load resource',
    // A handled failure that the panel or the card logs on purpose. It shows a
    // toast too, and `failedCommandIsReported` checks that toast.
    '^home-keeper(-card)?: [a-z ]+ failed',
  ],
  httpAllow: [
    // HA fetches brand icons from the internet, and the test container is offline.
    '/api/brands/integration/',
    // Source files that a source map of the HA frontend names. Chrome asks for
    // them while Bombadil instruments the scripts.
    '/unknown/node_modules/',
  ],
});

// ── panel state ──────────────────────────────────────────────────────────────

interface PanelEl {
  _loaded?: boolean;
  _view?: string;
  _detail?: { kind?: string; id?: string } | null;
  _tasks?: { id: string }[];
  _assets?: { id: string }[];
}

/**
 * The view that the URL names, by the rules of `parseRoute` in `utils.ts` for the
 * 3 built-in views. A companion tab and an unknown segment give `null`, and the
 * properties then skip the state.
 */
function expected(pathname: string): { view: string; detail: string | null } | null {
  if (pathname !== PANEL && !pathname.startsWith(`${PANEL}/`)) return null;
  const parts = pathname.slice(PANEL.length).split('/').filter(Boolean).map(decodeURIComponent);
  const [first, second] = parts;
  if (!first || first === 'tasks') return { view: 'tasks', detail: second ?? null };
  if (first === 'appliances') {
    return { view: 'appliances', detail: second && second !== 'parts' ? second : null };
  }
  if (first === 'settings') return { view: 'settings', detail: null };
  return null;
}

const panel = extract((state) => {
  const el = deepAll(state.document, 'home-keeper-panel')[0] as unknown as PanelEl | undefined;
  if (!el || !el._loaded) return null;
  const want = expected(state.window.location.pathname);
  const key = `${el._view}|${el._detail?.kind ?? ''}|${el._detail?.id ?? ''}`;
  const mismatch =
    want !== null &&
    (want.view !== el._view || (want.detail ?? null) !== (el._detail?.id ?? null))
      ? `url ${state.window.location.pathname} shows ${key}`
      : null;
  // A row whose id is in no loaded record. The task list and the appliance list
  // both mark a row with `data-detail-id`.
  const ids = new Set([...(el._tasks ?? []), ...(el._assets ?? [])].map((x) => x.id));
  const root = (el as unknown as Element).shadowRoot;
  const ghosts = root
    ? Array.from(root.querySelectorAll('#hk-list [data-detail-id]'))
        .map((r) => r.getAttribute('data-detail-id') ?? '')
        .filter((id) => !ids.has(id))
    : [];
  return {
    key,
    mismatch,
    ghosts,
    tasks: (el._tasks ?? []).slice(0, 6).map((x) => x.id),
    assets: (el._assets ?? []).slice(0, 4).map((x) => x.id),
  };
});

// ── properties ───────────────────────────────────────────────────────────────

export const {
  noUncaughtExceptions,
  noConsoleErrors,
  harnessSeesWebsocket,
  noFailedHttpRequest,
  destructiveCommandIsConfirmed,
  failedCommandIsReported,
  userTextNeverRendersAsHtml,
  noHorizontalOverflow,
  noStuckSpinner,
  focusSurvivesOverlayClose,
} = hk.properties;

/** The panel shows the view that the URL names, within 3 s of a change. */
export const urlIsSourceOfTruth = always(
  now(() => !!panel.current?.mismatch).implies(
    eventually(() => !panel.current?.mismatch).within(3, 'seconds'),
  ),
);

/** The panel changes its view only after the URL changed. */
export const viewChangesOnlyByUrl = always(() => {
  const before = panel.current?.key ?? null;
  return next(() => {
    const after = panel.current?.key ?? null;
    return before === null || after === null || before === after || hk.probe.current.msSinceUrl < 3000;
  });
});

/** Every row in the list is a record that the panel holds, within 3 s. */
export const listRowsMatchData = always(
  now(() => (panel.current?.ghosts.length ?? 0) > 0).implies(
    eventually(() => (panel.current?.ghosts.length ?? 0) === 0).within(3, 'seconds'),
  ),
);

// ── actions ──────────────────────────────────────────────────────────────────

const SECTIONS = [
  'general', 'duetime', 'cost', 'shopping', 'problem', 'skipsnooze',
  'profiles', 'notifications', 'companions', 'transfer',
];

/** Deep links into the panel, as a user opens them from a bookmark. */
const deepLinks = actions(() => {
  // Only from a loaded panel: a jump while Home Assistant starts tests its boot.
  const p = panel.current;
  if (!hk.loggedIn() || !p) return [];
  const paths = [
    '',
    '/appliances',
    '/appliances/parts',
    '/settings',
    ...SECTIONS.map((s) => `/settings/${s}`),
    '/tasks/no-such-task',
    ...(p?.tasks ?? []).flatMap((id) => [`/tasks/${id}`, `/tasks/${id}/history`]),
    ...(p?.assets ?? []).map((id) => `/appliances/${id}`),
  ];
  return paths.map((path) => hk.goto(`${PANEL}${path}`));
});

const g = hk.generators;
export const explore = weighted([
  [60, g.clicks],
  [30, g.typing],
  [6, deepLinks],
  [6, g.scroll],
  [4, g.back],
  [1, g.reload],
  [3, g.wait],
]);
export const login = g.loginAction;
