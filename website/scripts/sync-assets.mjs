// Copies the guide images into the Docusaurus static tree, so the docs can show them
// as /img/screenshots/<file>.
//
// docs/image-manifest.json names each image and its kind (see ci/check_images.py):
// - guide: the docs build makes it with a capture. The docs workflows run
//   ci/capture-docs.sh and set DOCS_SHOT_DIR to its output directory. With no
//   DOCS_SHOT_DIR, a local build takes the guide images that it finds in docs/images
//   and warns about each one that is missing: run ci/capture-docs.sh to make them.
// - asset: a committed image that a person makes by hand. It comes from docs/images.
// - evidence: a PR screenshot. The site never shows it, so it is not copied.
// A tree with no manifest (a release before the manifest) copies all of docs/images.
import {cp, mkdir, readFile, rm} from 'node:fs/promises';
import {existsSync} from 'node:fs';
import {dirname, join, resolve} from 'node:path';
import {fileURLToPath} from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
const root = resolve(here, '..', '..');
const images = join(root, 'docs', 'images');
const manifestPath = join(root, 'docs', 'image-manifest.json');
const dest = resolve(here, '..', 'static', 'img', 'screenshots');
const shotDir = process.env.DOCS_SHOT_DIR ? resolve(process.env.DOCS_SHOT_DIR) : null;

await rm(dest, {recursive: true, force: true});
await mkdir(dest, {recursive: true});

if (!existsSync(manifestPath)) {
  if (existsSync(images)) await cp(images, dest, {recursive: true});
  console.log(`[sync-assets] no manifest: copied docs/images -> ${dest}`);
  process.exit(0);
}

const manifest = JSON.parse(await readFile(manifestPath, 'utf8'));
let copied = 0;
const missing = [];
for (const [name, entry] of Object.entries(manifest.images ?? {})) {
  if (entry.kind === 'evidence') continue;
  const from = entry.kind === 'guide' && shotDir ? join(shotDir, name) : join(images, name);
  if (!existsSync(from)) {
    missing.push(name);
    continue;
  }
  await mkdir(dirname(join(dest, name)), {recursive: true});
  await cp(from, join(dest, name));
  copied += 1;
}
console.log(`[sync-assets] copied ${copied} images -> ${dest}`);
if (missing.length > 0) {
  // The docs workflows check the capture output with ci/check_images.py --produced
  // before the build, so a missing image here is a local build without captures.
  console.warn(
    `[sync-assets] ${missing.length} images are missing. Run ci/capture-docs.sh and set ` +
      `DOCS_SHOT_DIR to make them: ${missing.slice(0, 5).join(', ')}` +
      (missing.length > 5 ? ', ...' : ''),
  );
}
