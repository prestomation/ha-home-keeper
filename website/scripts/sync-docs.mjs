// Generates Docusaurus pages from the canonical Markdown sources so docs are
// authored once and never duplicated:
//
//   docs/guide/**/*.md   -> website/docs/guide/**/*.md (User Guide, one file per page)
//   CHANGELOG.md         -> website/docs/release-notes.md
//   docs/INTEGRATING.md  -> website/developer/integrating.md
//   docs/GLUE_INTEGRATIONS.md -> website/developer/glue-integrations.md
//   docs/EVENTS.md       -> website/developer/events.md
//   docs/design/architecture.md -> website/developer/architecture.md
//   docs/SECURITY.md     -> website/developer/security.md
//
// The generated trees (website/docs/guide, website/developer) are gitignored; the
// canonical files stay the single source of truth. Run via `npm run sync` (wired
// into prestart/prebuild). Re-run whenever the source docs change.
//
// One Developer Guide page has no canonical source: `ci/generate_api_docs.py`
// renders the API reference into website/developer/api.md from the integration
// itself. `npm run sync` runs it after this script, because buildDeveloperGuide()
// clears that directory first.
import {readFile, writeFile, mkdir, rm} from 'node:fs/promises';
import {dirname, resolve} from 'node:path';
import {posix} from 'node:path';
import {fileURLToPath} from 'node:url';
import {
  DOC_ROUTES,
  GUIDE_ROUTES,
  USER_SECTIONS,
  GUIDE_GROUPS,
  guideFile,
  guideFileDrift,
  guideFilesOnDisk,
  DEV_DOCS,
  stripSourceHead,
} from './doc-map.mjs';

const here = dirname(fileURLToPath(import.meta.url));
const website = resolve(here, '..');
const repo = resolve(website, '..');
const REPO_URL = 'https://github.com/prestomation/ha-home-keeper';

// ---------------------------------------------------------------------------
// Link / image rewriting
// ---------------------------------------------------------------------------

// The API reference is generated straight into website/developer/ by
// ci/generate_api_docs.py and has no file in the repo, so a canonical doc can't
// link to it relatively — on GitHub that path would point at nothing. Those links
// use the published URL, which reads correctly on GitHub; here they're pulled back
// to a site-relative route so a PR preview links within itself rather than sending
// the reader to production.
const SITE_URL = 'https://prestomation.github.io/ha-home-keeper';

// The site's base URL. Docusaurus adds it to a Markdown image, but not to the `src`
// of a raw HTML <img>, so rewriteImgTags adds it.
const BASE_URL = process.env.DOCS_BASE_URL ?? '/ha-home-keeper/';

// Rewrite the `src` of each HTML <img> that points into docs/images to the mirrored
// static tree (see sync-assets.mjs), with the base URL in front.
function rewriteImgTags(md, sourceDir) {
  return md.replace(/(<img\b[^>]*?\bsrc=")([^"]+)(")/g, (whole, head, url, tail) => {
    if (/^(https?:|\/)/.test(url)) return whole;
    const rel = posix.normalize(posix.join(sourceDir, url)).replace(/^\.\//, '');
    const img = rel.match(/(?:^|\/)images\/(.+)$/);
    if (!img) return whole;
    return `${head}${BASE_URL}img/screenshots/${img[1]}${tail}`;
  });
}

// Rewrite every Markdown link/image target. `sourceDir` is the canonical file's
// directory relative to the repo root, so relative links resolve correctly.
function rewriteLinks(md, sourceDir) {
  md = rewriteImgTags(md, sourceDir);
  return md.replace(/\]\(([^)]+)\)/g, (whole, url) => {
    const hashIndex = url.indexOf('#');
    const path = hashIndex === -1 ? url : url.slice(0, hashIndex);
    const hash = hashIndex === -1 ? '' : url.slice(hashIndex);

    // A link to this site's own published URL becomes a site-relative route, so
    // it follows the reader into a PR preview.
    if (url.startsWith(SITE_URL)) {
      return `](${url.slice(SITE_URL.length) || '/'})`;
    }

    // Leave external and already-site-absolute links alone.
    if (/^(https?:|mailto:|\/img\/|\/docs\/|\/developer\/)/.test(url)) {
      return whole;
    }

    // A same-page anchor stays as it is: a guide page is one authored file, so
    // its own headings are on its own page.
    if (path === '') {
      return whole;
    }

    // Resolve the relative target to a repo-root-relative path.
    const rel = posix.normalize(posix.join(sourceDir, path)).replace(/^\.\//, '');

    // Screenshots -> the mirrored static tree (see sync-assets.mjs).
    const img = rel.match(/(?:^|\/)images\/(.+)$/);
    if (img) {
      return `](/img/screenshots/${img[1]})`;
    }

    // Another User Guide page, or a canonical doc with a site route.
    const route = GUIDE_ROUTES[rel] ?? DOC_ROUTES[rel];
    if (route) {
      return `](${route}${hash})`;
    }

    // Anything else in the repo -> an absolute GitHub link.
    return `](${REPO_URL}/blob/main/${rel}${hash})`;
  });
}

function frontmatter({title, label, position, slug}) {
  const lines = ['---', `title: ${JSON.stringify(title)}`];
  if (label) lines.push(`sidebar_label: ${JSON.stringify(label)}`);
  lines.push(`sidebar_position: ${position}`);
  // Pages sit in a group directory but keep the flat /docs/guide/<slug> URL.
  if (slug) lines.push(`slug: ${JSON.stringify(slug)}`);
  // Parse as CommonMark, not MDX, so literal { } and < > in the prose/tables
  // (e.g. "Managed by {name}") aren't treated as JSX.
  lines.push('format: md', '---', '');
  return lines.join('\n');
}

// ---------------------------------------------------------------------------
// User Guide — one authored file per page under docs/guide/
// ---------------------------------------------------------------------------

async function buildUserGuide() {
  const {unlisted, missing} = guideFileDrift(guideFilesOnDisk(repo));
  if (unlisted.length) {
    throw new Error(
      `[sync-docs] guide files missing from USER_SECTIONS in doc-map.mjs: ` +
        `${unlisted.map((f) => JSON.stringify(f)).join(', ')}`,
    );
  }
  if (missing.length) {
    throw new Error(
      `[sync-docs] USER_SECTIONS names guide files that do not exist: ` +
        `${missing.map((f) => JSON.stringify(f)).join(', ')}`,
    );
  }
  const outDir = resolve(website, 'docs', 'guide');
  await rm(outDir, {recursive: true, force: true});
  await mkdir(outDir, {recursive: true});

  const groupDirs = new Map(GUIDE_GROUPS.map((g) => [g.dir, g]));
  let groupPos = 0;
  for (const group of GUIDE_GROUPS) {
    groupPos += 1;
    await mkdir(resolve(outDir, group.dir), {recursive: true});
    await writeFile(
      resolve(outDir, group.dir, '_category_.json'),
      JSON.stringify({label: group.label, position: groupPos, collapsed: false}, null, 2) + '\n',
    );
  }
  let position = 0;
  for (const spec of USER_SECTIONS) {
    if (!groupDirs.has(spec.group)) {
      throw new Error(`[sync-docs] unknown group "${spec.group}" for "${spec.slug}"`);
    }
    position += 1;
    const file = guideFile(spec);
    const raw = await readFile(resolve(repo, file), 'utf8');
    // Drop the source front matter and the leading H1 — the generated
    // frontmatter title renders it.
    const withoutH1 = stripSourceHead(raw);
    const body = rewriteLinks(withoutH1, posix.dirname(file)).trim();
    const page =
      frontmatter({title: spec.title, label: spec.label, position, slug: `/guide/${spec.slug}`}) +
      body +
      '\n';
    await writeFile(resolve(outDir, spec.group, `${spec.slug}.md`), page);
  }
  // Category metadata so the autogenerated sidebar groups these under "Guide".
  await writeFile(
    resolve(outDir, '_category_.json'),
    JSON.stringify({label: 'Guide', collapsed: false}, null, 2) + '\n',
  );
  console.log(`[sync-docs] wrote ${position} User Guide pages`);
}

// ---------------------------------------------------------------------------
// Developer Guide — standalone docs copied 1:1
// ---------------------------------------------------------------------------

async function buildDeveloperGuide() {
  const outDir = resolve(website, 'developer');
  await rm(outDir, {recursive: true, force: true});
  await mkdir(outDir, {recursive: true});

  for (const spec of DEV_DOCS) {
    const raw = await readFile(resolve(repo, spec.file), 'utf8');
    // Drop the source front matter and the leading H1 — the generated
    // frontmatter title renders it.
    const withoutH1 = stripSourceHead(raw);
    const body = rewriteLinks(withoutH1, posix.dirname(spec.file)).trim();
    const page =
      frontmatter({title: spec.title, label: spec.label, position: spec.pos}) +
      body +
      '\n';
    await writeFile(resolve(outDir, spec.out), page);
  }
  console.log(`[sync-docs] wrote ${DEV_DOCS.length} Developer Guide pages`);
}

// ---------------------------------------------------------------------------
// Release Notes — CHANGELOG.md copied as a single page
// ---------------------------------------------------------------------------

async function buildReleaseNotes() {
  const raw = await readFile(resolve(repo, 'CHANGELOG.md'), 'utf8');
  // Drop the leading H1 — frontmatter title renders it.
  const withoutH1 = stripSourceHead(raw);
  const body = rewriteLinks(withoutH1, '').trim();
  const page =
    frontmatter({title: 'Release Notes', label: 'Release Notes', position: 99}) +
    body +
    '\n';
  await writeFile(resolve(website, 'docs', 'release-notes.md'), page);
  console.log('[sync-docs] wrote Release Notes page');
}

await buildUserGuide();
await buildDeveloperGuide();
await buildReleaseNotes();
