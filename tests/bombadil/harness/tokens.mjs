// Copy the Home Assistant login of the e2e global setup into a file that a
// Bombadil specification can import. The e2e setup saves a Playwright storage
// state. Bombadil cannot load a storage state, so the specification writes the
// `hassTokens` value into localStorage with a custom action.
//
// Usage: node harness/tokens.mjs [state.json] [out.json]
//        node harness/tokens.mjs --placeholder
// `--placeholder` writes a token that is not valid, only if no file exists.
// The type check needs the file, and it runs before Home Assistant starts.
import { existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
if (process.argv[2] === '--placeholder') {
  const out = resolve(here, '../.auth/tokens.json');
  if (!existsSync(out)) {
    mkdirSync(dirname(out), { recursive: true });
    writeFileSync(out, JSON.stringify({ hassTokens: 'placeholder' }), 'utf8');
  }
  process.exit(0);
}
const statePath = resolve(process.argv[2] ?? resolve(here, '../../e2e/.auth/state.json'));
const outPath = resolve(process.argv[3] ?? resolve(here, '../.auth/tokens.json'));

const state = JSON.parse(readFileSync(statePath, 'utf8'));
const entry = state.origins
  ?.flatMap((origin) => origin.localStorage ?? [])
  .find((item) => item.name === 'hassTokens');
if (!entry) {
  console.error(`tokens.mjs: no hassTokens in ${statePath}`);
  process.exit(1);
}
mkdirSync(dirname(outPath), { recursive: true });
writeFileSync(outPath, JSON.stringify({ hassTokens: entry.value }), 'utf8');
console.log(`tokens.mjs: wrote ${outPath}`);
