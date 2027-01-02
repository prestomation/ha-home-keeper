import type { Page } from '@playwright/test';
import { openDashboard } from './helpers';

/** A dashboard that lives for 1 test or capture, and a view that shows the gap of a card. */

type Config = Record<string, unknown>;

/**
 * Wait until the Home Assistant frontend has a live connection. The `home-assistant`
 * element is in the DOM long before its `hass` object exists, and the page can still
 * navigate while it starts. `waitForFunction` runs again in each new page context, so
 * it survives a navigation that a bare `evaluate` does not.
 */
async function hassReady(page: Page): Promise<void> {
  await page.waitForLoadState('load');
  await page.waitForFunction(
    () => {
      const hass = (document.querySelector('home-assistant') as any)?.hass;
      return Boolean(hass?.connection && typeof hass.callWS === 'function');
    },
    undefined,
    { timeout: 45_000 },
  );
}

/** Call a websocket command through the page, as the logged-in test user. */
async function ws(page: Page, msg: Config): Promise<any> {
  await hassReady(page);
  return page.evaluate(
    (m) => (document.querySelector('home-assistant') as any).hass.callWS(m),
    msg,
  );
}

/** A view with *card* between 2 Markdown cards, "Above" and "Below". */
export function gapView(kind: 'sections' | 'masonry', card: Config): Config {
  const cards = [
    { type: 'markdown', content: 'Above' },
    card,
    { type: 'markdown', content: 'Below' },
  ];
  return kind === 'masonry'
    ? { type: 'masonry', title: 'Gap', cards }
    : { type: 'sections', title: 'Gap', max_columns: 1, sections: [{ type: 'grid', cards }] };
}

/**
 * Make the storage dashboard *urlPath* with *views*, run *body*, and delete the dashboard.
 * *body* gets a function that saves other views.
 */
export async function withDashboard(
  page: Page,
  urlPath: string,
  views: Config[],
  body: (save: (views: Config[]) => Promise<void>) => Promise<void>,
): Promise<void> {
  const save = (next: Config[]): Promise<void> =>
    ws(page, { type: 'lovelace/config/save', url_path: urlPath, config: { views: next } });
  await openDashboard(page);
  const list: Array<{ url_path: string; id: string }> = await ws(page, {
    type: 'lovelace/dashboards/list',
  });
  const dash =
    list.find((d) => d.url_path === urlPath) ??
    (await ws(page, {
      type: 'lovelace/dashboards/create',
      url_path: urlPath,
      mode: 'storage',
      title: 'Temporary',
      require_admin: false,
      show_in_sidebar: false,
    }));
  try {
    await save(views);
    await body(save);
  } finally {
    await ws(page, { type: 'lovelace/dashboards/delete', dashboard_id: dash.id });
  }
}
