/**
 * Marks for the pictures of an options page.
 *
 * `markNew` draws the 1 fixed marker on the live page: a dashed magenta outline with a
 * white edge, and a numbered badge. It also fades the parts that exist today. `shoot`
 * writes a picture of a part of the page at double size. The functions use only the
 * Playwright `page` and `Locator` objects that the caller gives, so they work in a plain
 * Node script and in a Playwright test. They do not import Playwright.
 *
 *   await markNew(page, [panel.locator('[data-tab="steps"]'), panel.locator('.steps')]);
 *   await shoot(page, 'img/a-task-desktop-new.png', clip);
 *   await clearMarks(page);
 */

/** The marker color. `template.html` uses the same value and uses it for no other thing. */
export const MARK = '#d1007a';

const ID = 'options-page-marks';

/** The box around all *targets* with *pad* px on each side, inside the viewport. */
export async function boxOf(page, targets, pad = 16) {
  const boxes = [];
  for (const target of [targets].flat()) {
    const box = await target.boundingBox();
    if (!box) throw new Error(`boxOf: no box for ${target}`);
    boxes.push(box);
  }
  const view = page.viewportSize();
  if (!view) throw new Error('boxOf: open the browser context with a viewport');
  const x = Math.max(0, Math.min(...boxes.map((b) => b.x)) - pad);
  const y = Math.max(0, Math.min(...boxes.map((b) => b.y)) - pad);
  const right = Math.min(view.width, Math.max(...boxes.map((b) => b.x + b.width)) + pad);
  const bottom = Math.min(view.height, Math.max(...boxes.map((b) => b.y + b.height)) + pad);
  if (right <= x || bottom <= y) throw new Error('boxOf: the targets are outside the viewport');
  return { x, y, width: right - x, height: bottom - y };
}

/**
 * Mark each new part. The badge numbers follow the order of *targets*, from 1.
 *
 * A target is a locator, a list of locators that share 1 outline, or
 * `{ target, badge, gap }`. `badge` is the corner of the number: `tr` (default), `tl`,
 * `br` or `bl`. `gap` is the space between the part and its outline.
 * `dim` is the strength of the fade on all other parts, from 0 (none) to 1.
 */
export async function markNew(page, targets, { dim = 0.35 } = {}) {
  await clearMarks(page);
  const marks = [];
  for (const entry of targets) {
    const { target, badge = 'tr', gap = 4 } = entry.target ? entry : { target: entry };
    marks.push({ ...(await boxOf(page, target, gap)), badge });
  }
  await page.evaluate(
    ({ marks, dim, id, color }) => {
      const ns = 'http://www.w3.org/2000/svg';
      const add = (parent, tag, attrs) => {
        const node = document.createElementNS(ns, tag);
        for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, value);
        parent.append(node);
        return node;
      };
      // A modal dialog is in the top layer, above each z-index. A popover shown later is
      // above the dialog, so the marks also work on a dialog. Only an HTML element can be a
      // popover, so a div holds the SVG.
      const host = document.createElement('div');
      host.id = id;
      host.setAttribute('popover', 'manual');
      host.style.cssText =
        'position:fixed;inset:0;width:100vw;height:100vh;margin:0;padding:0;border:0;' +
        'background:none;overflow:hidden;pointer-events:none';
      const svg = add(host, 'svg', { width: '100%', height: '100%' });
      const mask = add(add(svg, 'defs', {}), 'mask', { id: `${id}-mask` });
      add(mask, 'rect', { width: '100%', height: '100%', fill: '#fff' });
      const size = (m) => ({ x: m.x, y: m.y, width: m.width, height: m.height, rx: 8 });
      for (const m of marks) add(mask, 'rect', { ...size(m), fill: '#000' });
      const dark = matchMedia('(prefers-color-scheme: dark)').matches;
      add(svg, 'rect', {
        width: '100%',
        height: '100%',
        fill: dark ? '#111' : '#fff',
        opacity: dim,
        mask: `url(#${id}-mask)`,
      });
      for (const m of marks) {
        // The white edge keeps the outline visible on a dark theme and on a colored part.
        add(svg, 'rect', { ...size(m), fill: 'none', stroke: '#fff', 'stroke-width': 5 });
        add(svg, 'rect', {
          ...size(m),
          fill: 'none',
          stroke: color,
          'stroke-width': 2.5,
          'stroke-dasharray': '7 4',
        });
      }
      marks.forEach((m, i) => {
        const r = 11;
        const clamp = (value, max) => Math.min(Math.max(value, r + 2), max - r - 2);
        const cx = clamp(m.badge.endsWith('r') ? m.x + m.width : m.x, innerWidth);
        const cy = clamp(m.badge.startsWith('b') ? m.y + m.height : m.y, innerHeight);
        add(svg, 'circle', { cx, cy, r, fill: color, stroke: '#fff', 'stroke-width': 2 });
        add(svg, 'text', {
          x: cx,
          y: cy + 4.5,
          fill: '#fff',
          'text-anchor': 'middle',
          'font-family': 'system-ui, sans-serif',
          'font-size': 13,
          'font-weight': 700,
        }).textContent = String(i + 1);
      });
      document.body.append(host);
      host.showPopover();
    },
    { marks, dim, id: ID, color: MARK },
  );
}

/** Remove the marks. */
export async function clearMarks(page) {
  await page.evaluate((id) => document.getElementById(id)?.remove(), ID);
}

/**
 * Write the part *clip* of the page to *file*. Use the same *clip* for a Today and New
 * pair. Open the browser context with `deviceScaleFactor: 2`, so that the text is sharp.
 */
export async function shoot(page, file, clip) {
  await page.screenshot({ path: file, clip, animations: 'disabled' });
}
