// Group the violations of Bombadil traces into distinct findings.
//
// Bombadil reports a violation of `always(...)` again on each later state, so
// 1 fault gives hundreds of rows. This script keys a finding on the property
// name and the values that the property read, and prints 1 row per key with
// the first state, the count and the trace file.
//
// Usage: node harness/summary.mjs <trace.bin>... [--markdown out.md]
// Exit status: 0 if no violation, 3 if a violation, 1 on an error.
import { execFileSync } from 'node:child_process';
import { writeFileSync } from 'node:fs';
import { basename } from 'node:path';

const args = process.argv.slice(2);
const mdAt = args.indexOf('--markdown');
const mdPath = mdAt >= 0 ? args[mdAt + 1] : null;
const traces = args.filter((_, i) => mdAt < 0 || (i !== mdAt && i !== mdAt + 1));

/** The values that the failing thunk read, with the noise keys left out. */
function evidence(v) {
  const found = [];
  const walk = (node) => {
    if (!node || typeof node !== 'object') return;
    if (Array.isArray(node.snapshots)) {
      for (const s of node.snapshots) found.push(s.value);
    }
    for (const value of Object.values(node)) walk(value);
  };
  walk(v);
  const strip = (x) => {
    if (Array.isArray(x)) return x.map(strip);
    if (x && typeof x === 'object') {
      return Object.fromEntries(
        Object.entries(x)
          .filter(([k, val]) => k !== 'msSinceUrl' && !(Array.isArray(val) && val.length === 0))
          .map(([k, val]) => [k, strip(val)]),
      );
    }
    return x;
  };
  // A token in a URL changes on each run, so it must not split a finding.
  return JSON.stringify(strip(found)).replace(/token=[0-9a-f]+/g, 'token=…');
}

const findings = new Map();
let states = 0;
for (const trace of traces) {
  const out = execFileSync('npx', ['bombadil', 'trace', trace, '--json'], {
    encoding: 'utf8',
    maxBuffer: 1 << 30,
  });
  for (const line of out.split('\n')) {
    if (!line.trim()) continue;
    const row = JSON.parse(line);
    states += 1;
    for (const v of row.metadata.violations ?? []) {
      const key = `${v.name} ${evidence(v.violation)}`;
      const f = findings.get(key);
      if (f) f.count += 1;
      else {
        findings.set(key, {
          property: v.name,
          evidence: evidence(v.violation).slice(0, 400),
          trace: basename(trace),
          state: row.index,
          action: JSON.stringify(row.metadata.action ?? 'start').slice(0, 160),
          count: 1,
        });
      }
    }
  }
}

const rows = [...findings.values()];
const lines = [
  `Bombadil: ${traces.length} trace(s), ${states} states, ${rows.length} distinct finding(s).`,
  '',
];
if (rows.length) {
  lines.push('| Property | First state | Count | Trace | Action | Evidence |', '|---|---|---|---|---|---|');
  for (const r of rows) {
    const ev = r.evidence.replace(/\|/g, '\\|').replace(/\n/g, ' ');
    const act = r.action.replace(/\|/g, '\\|');
    lines.push(`| ${r.property} | ${r.state} | ${r.count} | ${r.trace} | \`${act}\` | \`${ev}\` |`);
  }
}
const text = lines.join('\n');
console.log(text);
if (mdPath) writeFileSync(mdPath, `${text}\n`, 'utf8');
process.exit(rows.length ? 3 : 0);
