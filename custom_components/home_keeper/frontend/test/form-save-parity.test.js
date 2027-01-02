import { readdirSync, readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';
import { blank, functionsOf, matching } from './destructive-scan-lib.js';

// A save of an edit form sends only what the user changed (`form-changes.ts`). This scan
// fails for a call of an update of `api.ts` with a value that is not from that module.
//
// It reads `src/*.ts` as text, so it is a `*-parity` test and the mutation run skips it.

/** An update that sends no form. The key is `file::function::call`, with the reason. */
const ALLOW = {
  'panel.ts::_saveNote::updateTask': 'The note editor has 1 field, and sends only that field.',
  'panel.ts::_saveNote::updateAsset': 'The note editor has 1 field, and sends only that field.',
  'panel.ts::_enableTask::updateTask': 'A button that turns the task on. It has no form.',
};

const SRC = resolve(__dirname, '../src');
const read = (name) => readFileSync(resolve(SRC, name), 'utf8');

/** The functions of `api.ts` whose command changes a stored record. */
function updates(source) {
  const parts = source.split(/^export (?:async )?function /m).slice(1);
  const command = /type: 'home_keeper\/(update_\w+|set_options|set_task_consumable)'/;
  return parts.filter((part) => command.test(part)).map((part) => /^\w+/.exec(part)[0]);
}

function scan(files, names) {
  const found = [];
  const helper = '\\b(?:changesToSend|changedFields|replay|withChange)\\b\\s*[<(]';
  for (const { name: file, source } of files) {
    const code = blank(source);
    const fns = functionsOf(code);
    for (const m of code.matchAll(new RegExp(`\\bapi\\s*\\.\\s*(${names.join('|')})\\b`, 'g'))) {
      const around = fns
        .filter((f) => m.index > f.start && m.index < f.end)
        .sort((a, b) => b.start - a.start);
      // An argument is a call of the module, or a variable that holds its answer.
      const open = code.indexOf('(', m.index);
      const args = code.slice(open, matching(code, open));
      const body = around.length ? code.slice(around.at(-1).start, m.index) : '';
      const fromModule = (name) =>
        new RegExp(`\\b(?:const|let)\\s+(?:\\{[^}]*\\b${name}\\b[^}]*\\}|${name}\\b)[^=;]*=[^;]*${helper}`);
      if (new RegExp(helper).test(args)) continue;
      if ((args.match(/\b[a-z]\w*/g) ?? []).some((name) => fromModule(name).test(body))) continue;
      found.push(`${file}::${around[0]?.name ?? '(top level)'}::${m[1]}`);
    }
  }
  return found;
}

describe('the save of an edit form', () => {
  const names = updates(read('api.ts'));
  const files = readdirSync(SRC)
    .filter((f) => f.endsWith('.ts') && f !== 'api.ts')
    .map((name) => ({ name, source: read(name) }));

  it('knows the update calls', () => {
    for (const name of ['updateTask', 'updateAsset', 'updateSkip', 'saveSteps', 'setOptions']) {
      expect(names).toContain(name);
    }
  });

  it('goes through form-changes, or has a reason in ALLOW', () => {
    expect([...new Set(scan(files, names))].sort()).toEqual(Object.keys(ALLOW).sort());
  });

  it('finds a new form that sends its whole record', () => {
    const bad = 'async function save(p) { await api.updateTask(p._hass, id, draft); }';
    const good = 'async function save(p) { await api.updateTask(h, id, changedFields(a, b, c)); }';
    const at = (source) => scan([{ name: 'new.ts', source }], names);
    expect(at(bad)).toEqual(['new.ts::save::updateTask']);
    expect(at(good)).toEqual([]);
    // The answer of the module is in the function, but the call does not send it.
    const mixed = 'async function save() { const x = replay(a, b, c); await api.updateTask(h, id, draft); }';
    expect(at(mixed)).toEqual(['new.ts::save::updateTask']);
  });
});
