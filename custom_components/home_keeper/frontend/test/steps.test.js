/** The pure part of the checklist in a task (#658): `steps.ts`, and the copy and payload
 *  rules in `forms.ts`. */
import * as fc from 'fast-check';
import { describe, expect, it } from 'vitest';
import { buildTaskPayload, duplicateTaskSeed } from '../src/forms.ts';
import { MAX_STEP_TEXT_LEN, MAX_TASK_STEPS } from '../src/limits.ts';
import {
  addStepRows,
  checksStep,
  dropStepRow,
  indentStepRow,
  moveStepRow,
  openCheck,
  partlyDoneSteps,
  openSteps,
  openStepsQuestion,
  removedSteps,
  stepCountText,
  stepIndent,
  stepLines,
  stepRows,
  stepRowsProblem,
  stepsPayload,
  taskSteps,
  withOpenChecks,
} from '../src/steps.ts';

const steps = (...done) => done.map((d, i) => ({ id: `s${i}`, text: `Step ${i}`, done: d }));
/** Steps from `p >a* >b`: `>` is a sub-step, and `*` is a check. */
const tree = (text) =>
  text.split(' ').map((word) => ({
    id: word.replace(/[>*]/g, ''),
    text: word,
    done: word.endsWith('*'),
    indent: word.startsWith('>') ? 1 : 0,
  }));
/** The reverse of `tree`. */
const treeText = (list) =>
  list.map((s) => (s.indent ? '>' : '') + s.id + (s.done ? '*' : '')).join(' ');
/** 1 row for each name. A name that starts with `>` is an indented row. */
const rows = (...names) =>
  names.map((name) => {
    const key = name.replace('>', '');
    return { key, text: `Text ${key}`, indent: name === key ? 0 : 1 };
  });
/** The reverse of `rows`. */
const names = (list) => list.map((r) => (r.indent ? '>' : '') + r.key);
const lineTexts = (text) => stepLines(text).map((line) => line.text);
/** The lines of a pasted list, with `>` before an indented one. */
const lineNames = (text) => stepLines(text).map((l) => (l.indent ? '>' : '') + l.text);

describe('the count and the question', () => {
  it('reads no steps from a task of an older backend', () => {
    expect(taskSteps({})).toEqual([]);
    expect(taskSteps({ steps: 'x' })).toEqual([]);
    expect(openSteps({})).toBe(0);
    expect(openStepsQuestion({ name: 'A' })).toBeNull();
  });

  it('counts the open steps and says the count', () => {
    expect(openSteps({ steps: steps(true, false, false) })).toBe(2);
    expect(stepCountText({ done: 7, total: 20 })).toBe('7 of 20 steps');
    expect(stepCountText({ done: 0, total: 1 })).toBe('0 of 1 step');
  });

  it('asks only while a step is open', () => {
    expect(openStepsQuestion({ name: 'Prep', steps: steps(true, true) })).toBeNull();
    expect(openStepsQuestion({ name: 'Prep', steps: steps(true, false, false) })).toEqual({
      title: 'Complete "Prep" with 2 open steps?',
      body:
        'Steps completed: 1 of 3. If you complete the task, Home Keeper clears all checks ' +
        'for the next time.',
      confirmLabel: 'Complete task',
    });
    expect(openStepsQuestion({ name: 'Prep', steps: steps(false) }).title).toBe(
      'Complete "Prep" with 1 open step?',
    );
  });
});

describe('the taps with no answer', () => {
  const task = { id: 't1', name: 'Prep', steps: steps(true, false) };
  const other = { ...task, id: 't2' };
  const done = (t) => t.steps.map((s) => s.done);

  it('shows the last tap on each step of this task, and leaves the stored task', () => {
    const open = [
      openCheck(task, 's0', false),
      openCheck(task, 's1', false),
      openCheck(task, 's1', true),
      openCheck(other, 's0', true),
    ];
    expect(done(withOpenChecks(task, open))).toEqual([false, true]);
    expect(done(task)).toEqual([true, false]);
    expect(withOpenChecks(task, open.slice(3))).toBe(task);
  });

  it('a good answer changes 1 task, and a failed one changes none', () => {
    const check = openCheck(task, 's1', true);
    const start = { tasks: [task, other], open: [] };
    const waits = checksStep(start, { type: 'tap', check });
    expect(waits).toEqual({ tasks: [task, other], open: [check] });
    const ok = checksStep(waits, { type: 'answer', check, ok: true });
    expect(done(ok.tasks[0])).toEqual([true, true]);
    expect(ok.tasks[1]).toBe(other);
    expect(ok.open).toEqual([]);
    expect(checksStep(waits, { type: 'answer', check, ok: false })).toEqual(start);
  });

  it('a tap on a step that is gone waits for its answer and shows nothing', () => {
    const check = openCheck(task, 'gone', true);
    expect(check.ids).toEqual([]);
    expect(done(withOpenChecks(task, [check]))).toEqual([true, false]);
  });

  // The page against a small server that answers in order. The model is the server and
  // the list of the taps that wait.
  const IDS = ['p', 'a', 'b', 'r'];
  const CHILDREN = { p: ['a', 'b'] };
  const setOn = (server, id, value) => {
    for (const x of CHILDREN[id] ?? [id]) server[x] = value;
  };
  const view = (r) => {
    const shown = withOpenChecks(r.state.tasks[0], r.state.open);
    return Object.fromEntries(shown.steps.map((s) => [s.id, s.done]));
  };
  const full = (leaves) => ({ ...leaves, p: leaves.a && leaves.b });
  const load = (m, r) => {
    const now = full(m.server);
    const list = tree('p >a >b r').map((s) => ({ ...s, done: now[s.id] }));
    r.state = checksStep(r.state, { type: 'load', tasks: [{ id: 't1', steps: list }] });
    if (!m.waits.length) m.other = false;
  };
  const verify = (m, r) => {
    const want = { ...m.server };
    for (const { id, value } of m.waits) setOn(want, id, value);
    const shown = view(r);
    expect(r.state.open).toHaveLength(m.waits.length);
    expect(shown.p).toBe(shown.a && shown.b);
    // After a change by another person, only a load after the last answer is sure.
    const sure = m.other ? m.waits.flatMap(({ id }) => CHILDREN[id] ?? [id]) : ['a', 'b', 'r'];
    for (const id of sure) expect([id, shown[id]]).toEqual([id, want[id]]);
  };
  const command = (name, check, run) => ({
    check,
    run(m, r) {
      run(m, r);
      verify(m, r);
    },
    toString: () => name,
  });
  const always = () => true;
  const tap = (id, value) =>
    command(`tap ${id} ${value}`, always, (m, r) => {
      const check = openCheck(r.state.tasks[0], id, value);
      r.state = checksStep(r.state, { type: 'tap', check });
      m.waits.push({ id, value, check });
    });
  const answer = (ok) =>
    command(`answer ${ok}`, (m) => m.waits.length > 0, (m, r) => {
      const { id, value, check } = m.waits.shift();
      if (ok) setOn(m.server, id, value);
      r.state = checksStep(r.state, { type: 'answer', check, ok });
    });
  const another = (id, value) =>
    command(`another person ${id} ${value}`, always, (m) => {
      setOn(m.server, id, value);
      m.other = true;
    });

  it('shows the last tap, and the server when no tap waits', async () => {
    const id = fc.constantFrom(...IDS);
    const commands = [
      fc.tuple(id, fc.boolean()).map(([i, v]) => tap(i, v)),
      fc.boolean().map(answer),
      fc.constant(command('load', always, load)),
      fc.tuple(id, fc.boolean()).map(([i, v]) => another(i, v)),
    ];
    await fc.assert(
      fc.property(fc.commands(commands, { maxCommands: 30, size: 'max' }), (cmds) => {
        const setup = () => {
          const model = { server: { a: false, b: false, r: false }, waits: [], other: false };
          const real = { state: { tasks: [{ id: 't1', steps: tree('p >a >b r') }], open: [] } };
          return { model, real };
        };
        fc.modelRun(setup, cmds);
      }),
      { numRuns: 500 },
    );
  });
});

describe('a group of steps', () => {
  it('sums up its sub-steps, whatever the backend sends', () => {
    expect(treeText(taskSteps({ steps: tree('p* >a >b* q >c*') }))).toBe('p >a >b* q* >c*');
  });

  it('is partly done with some sub-steps done', () => {
    const partly = (text) => [...partlyDoneSteps({ steps: tree(text) })].join();
    expect(partly('p >a* >b q >c r >d* s* t >e >f*')).toBe('p,t');
    expect(partly('p* >a* >b*')).toBe('');
  });

  it('shows the taps that wait, and the group that they complete', () => {
    const task = { id: 't1', steps: tree('p >a* >b r') };
    const wait = (id, done) => treeText(withOpenChecks(task, [openCheck(task, id, done)]).steps);
    expect(wait('b', true)).toBe('p* >a* >b* r');
    expect(wait('a', false)).toBe('p >a >b r');
    expect(wait('p', true)).toBe('p* >a* >b* r');
  });

  it('leaves the group out of the question of Done', () => {
    expect(openSteps({ steps: tree('p >a* >b*') })).toBe(0);
    expect(openStepsQuestion({ name: 'N', steps: tree('p >a* >b* >c') }).body).toContain('2 of 3');
  });
});

describe('the draft of the editor', () => {
  it('starts from the stored steps, without the checks', () => {
    const [first, second] = steps(true, false);
    expect(stepRows([first, { ...second, indent: 1 }])).toEqual([
      { key: 's0', id: 's0', text: 'Step 0', indent: 0 },
      { key: 's1', id: 's1', text: 'Step 1', indent: 1 },
    ]);
  });

  it('reads an absent indent, or one that it does not know, as 0', () => {
    expect([{}, { indent: 0 }, { indent: 1 }, { indent: 2 }].map(stepIndent)).toEqual([0, 0, 1, 0]);
  });

  it('reads 1 step for each line of a pasted list', () => {
    expect(lineTexts('  Drain\tthe   hose \r\n\r\n   \nCover the pump\n')).toEqual([
      'Drain the hose',
      'Cover the pump',
    ]);
    expect(lineTexts(' ')).toEqual([]);
  });

  it.each([
    ['the same bullet', '- Drain\n- Refill', ['Drain', 'Refill']],
    ['a round bullet and a tab', '•\tDrain\n•\tRefill', ['Drain', 'Refill']],
    ['stars', '* Drain\n* Refill', ['Drain', 'Refill']],
    ['plus signs', '+ Drain\n+ Refill', ['Drain', 'Refill']],
    ['a nested list', '- step 1\n  - step a\n\n\t- step b', ['step 1', 'step a', 'step b']],
    ['a checkbox', '- [ ] Drain\n- [x] Refill\n- [X] Test', ['Drain', 'Refill', 'Test']],
    ['a checkbox on some lines', '- [ ] Drain\n- Refill', ['Drain', 'Refill']],
    ['a bullet with no text', '- Drain\n- [ ]\n- Refill\n- ', ['Drain', 'Refill']],
    ['only the first marker', '- - Drain\n- - Refill', ['- Drain', '- Refill']],
    ['numbers', '1. Drain\n2. Refill', ['Drain', 'Refill']],
    ['numbers with a bracket', ' 9) Drain\n\n10) Refill', ['Drain', 'Refill']],
    ['numbers from 0', '0. Drain\n1. Refill', ['Drain', 'Refill']],
  ])('removes %s', (_name, text, out) => {
    expect(lineTexts(text)).toEqual(out);
  });

  it.each([
    ['1 line', '- Drain'],
    ['1 line with a number', '1. Drain'],
    ['different bullets', '- Drain\n* Refill'],
    ['a line with no bullet', '- Drain\nRefill'],
    ['a first line with no bullet', 'Drain\n- Refill'],
    ['a minus sign', '-5 °C\n-10 °C'],
    ['an amount', '2 screws\n3 washers'],
    ['a decimal number', '1.5 l\n2.5 l'],
    ['a checkbox with no bullet', '[ ] Drain\n[ ] Refill'],
    ['equal numbers', '1. Drain\n1. Refill'],
    ['numbers that skip 1', '1. Drain\n3. Refill'],
    ['numbers that go down', '2. Drain\n1. Refill'],
    ['a line with no number', '1. Drain\nRefill\n3. Test'],
    ['a number in the text', 'Step 1. Drain\nStep 2. Refill'],
    ['a dash in the text', 'Drain - slowly\nRefill - slowly'],
  ])('keeps %s', (_name, text) => {
    expect(lineTexts(text)).toEqual(text.split('\n'));
  });

  it('gives back the texts of each marked list, and changes no other list', async () => {
    const word = fc.stringMatching(/^[A-Za-z0-9°-]{1,8}( [A-Za-z0-9.)*+-]{1,6}){0,3}$/);
    const list = fc.array(word, { minLength: 2, maxLength: 12 });
    const indent = fc.constantFrom('', ' ', '    ', '\t');
    await fc.assert(
      fc.property(
        list,
        fc.constantFrom('•', '-', '*', '+'),
        fc.constantFrom(' ', '\t', '  '),
        indent,
        fc.constantFrom('', '[ ] ', '[x] '),
        fc.nat(50),
        (texts, bullet, space, before, box, first) => {
          const marked = texts.map((s) => `${before}${bullet}${space}${box}${s}`);
          expect(lineTexts(marked.join('\n'))).toEqual(texts);
          const numbered = texts.map((s, i) => `${before}${first + i}.${space}${s}`);
          expect(lineTexts(numbered.join('\n'))).toEqual(texts);
          // 1 line with no marker keeps the marker of each other line.
          const mixed = [...marked, 'Plain'].map((s) => s.trim().replace(/\s+/g, ' '));
          expect(lineTexts([...marked, 'Plain'].join('\n'))).toEqual(mixed);
        },
      ),
    );
  });

  it.each([
    // The sample of the user who asked for this.
    ['a nested list', '- step 1\n  - step a\n- Step 2\n  - step a', 'step 1,>step a,Step 2,>step a'],
    [
      '3 levels, with tabs and spaces',
      '* Drain\n\t* Power off\n\t\t* Check it\n* Refill\n    * Open\n        * Slowly',
      'Drain,>Power off,>Check it,Refill,>Open,>Slowly',
    ],
    ['a list with no bullets', 'Drain\n  Power off\nRefill', 'Drain,>Power off,Refill'],
    ['a list that is indented as a whole', '  - Drain\n  - Refill', 'Drain,Refill'],
    ['a nested list that is indented as a whole', '\tDrain\n\t\tOpen\n\tFill', 'Drain,>Open,Fill'],
    ['a list that starts at a deeper level', '    Open\n  Close\nDrain\n  Open', 'Open,Close,Drain,>Open'],
    ['a tab that is as wide as 4 spaces', '\tDrain\n    Refill', 'Drain,Refill'],
    ['a tab after a space', 'Drain\n \tOpen\n    Close', 'Drain,>Open,>Close'],
    ['a tab stop, and not 4 more spaces', '    Drain\n \tRefill', 'Drain,Refill'],
    ['an empty line', '- Drain\n\n  \n  - Open', 'Drain,>Open'],
    ['a bullet with no text at the first level', '- \n  - Drain\n  - Refill', 'Drain,Refill'],
    ['1 indented line', '   Drain', 'Drain'],
    ['spaces after the bullet', '-   Drain\n- Refill', 'Drain,Refill'],
  ])('reads the indent of %s', (_name, text, out) => {
    expect(lineNames(text).join()).toBe(out);
  });

  it('reads the same levels from a list, however far it is indented', async () => {
    const level = fc.nat(3);
    await fc.assert(
      fc.property(
        fc.array(level, { minLength: 1, maxLength: 12 }),
        fc.constantFrom('  ', '    ', '\t'),
        fc.constantFrom('', ' ', '\t', '   '),
        fc.constantFrom('', '- ', '• '),
        (levels, unit, before, bullet) => {
          // With 1 level below the first line, each list starts at the first level.
          const all = [0, ...levels];
          const text = all.map((n, i) => `${before}${unit.repeat(n)}${bullet}Step ${i}`).join('\n');
          expect(stepLines(text)).toEqual(
            all.map((n, i) => ({ text: `Step ${i}`, indent: n ? 1 : 0 })),
          );
        },
      ),
    );
  });

  it('adds the lines after the rows, each with its own key', () => {
    let n = 0;
    const out = addStepRows(rows('a'), 'One\n  Two', () => `k${n++}`);
    expect(out).toEqual({
      rows: [
        ...rows('a'),
        { key: 'k0', text: 'One', indent: 0 },
        { key: 'k1', text: 'Two', indent: 1 },
      ],
    });
  });

  it('adds a list whole or not at all at the limits', () => {
    const full = rows(...Array.from({ length: MAX_TASK_STEPS - 1 }, (_, i) => `r${i}`));
    expect(addStepRows(full, 'One', () => 'k').rows).toHaveLength(MAX_TASK_STEPS);
    expect(addStepRows(full, 'One\nTwo', () => 'k')).toEqual({ rows: full, problem: 'tooMany' });
    const long = 'x'.repeat(MAX_STEP_TEXT_LEN);
    expect(addStepRows([], long, () => 'k').rows).toHaveLength(1);
    expect(addStepRows([], `ok\n${long}x`, () => 'k')).toEqual({ rows: [], problem: 'tooLong' });
  });

  it.each([
    ['a row up', 'a b c', 'b', -1, 'b a c'],
    ['a row down', 'a b c', 'b', 1, 'a c b'],
    ['the first row down', 'a b c', 'a', 1, 'b a c'],
    ['a group up, past the full group above', 'a >b >c d >e f', 'd', -1, 'd >e a >b >c f'],
    ['a group down, past the full group below', 'a >b c >d >e f', 'a', 1, 'c >d >e a >b f'],
    ['a group past the last group', 'a >b c >d', 'a', 1, 'c >d a >b'],
    ['a row past a group', 'a >b c', 'c', -1, 'c a >b'],
    ['an indented row in its group', 'a >b >c', 'c', -1, 'a >c >b'],
    ['an indented row down in its group', 'a >b >c', 'b', 1, 'a >c >b'],
    ['an indented row into the group above', 'a >b c >d', 'd', -1, 'a >b >d c'],
    ['an indented row into the group below', 'a >b c >d', 'b', 1, 'a c >b >d'],
    ['an indented row to the top, where it has no indent', 'a >b >c', 'b', -1, 'b a >c'],
  ])('moves %s', (_name, before, key, delta, after) => {
    const list = rows(...before.split(' '));
    expect(names(moveStepRow(list, key, delta)).join(' ')).toBe(after);
    expect(names(list).join(' ')).toBe(before);
  });

  it.each([
    ['the first row up', 'a b', 'a', -1],
    ['the last row down', 'a b', 'b', 1],
    ['the last group down', 'a b >c', 'b', 1],
    ['the last indented row down', 'a >b', 'b', 1],
    ['a row that is gone', 'a b', 'gone', 1],
  ])('does not move %s', (_name, before, key, delta) => {
    const list = rows(...before.split(' '));
    expect(moveStepRow(list, key, delta)).toBe(list);
  });

  it.each([
    ['indents a row', 'a b c', 'b', 1, 'a >b c'],
    ['indents the last row', 'a >b c', 'c', 1, 'a >b >c'],
    ['removes an indent', 'a >b >c', 'b', 0, 'a b >c'],
    ['leaves the first row', 'a b', 'a', 1, null],
    ['leaves a row with an indented row below it', 'a b >c', 'b', 1, null],
    ['leaves a row that is indented already', 'a >b', 'b', 1, null],
    ['leaves a row with no indent to remove', 'a b', 'b', 0, null],
    ['leaves a list without the row', 'a b', 'gone', 1, null],
  ])('%s', (_name, before, key, indent, after) => {
    const list = rows(...before.split(' '));
    const out = indentStepRow(list, key, indent);
    if (after === null) expect(out).toBe(list);
    else expect(names(out).join(' ')).toBe(after);
    expect(names(list).join(' ')).toBe(before);
  });

  it.each([
    ['a row', 'a b c', 'b', 'a c', 'c'],
    ['the last row', 'a b c', 'c', 'a b', 'b'],
    ['the only row', 'a', 'a', '', null],
    ['the first row of a group', 'a >b c >d >e f >g', 'c', 'a >b d e f >g', 'd'],
    ['an indented row', 'a >b >c', 'b', 'a >c', 'c'],
    ['a row that is gone', 'a >b', 'gone', 'a >b', null],
  ])('removes %s, and keeps the other rows', (_name, before, key, after, focus) => {
    const out = dropStepRow(rows(...before.split(' ')), key);
    expect(names(out.rows).join(' ')).toBe(after);
    expect(out.focus).toBe(focus);
  });

  it('cannot save a row with no text', () => {
    expect(stepRowsProblem(rows('a', 'b'))).toBeUndefined();
    expect(stepRowsProblem([...rows('a'), { key: 'b', text: '  ', indent: 0 }])).toBe('empty');
  });

  it('sends the ids, the texts and the indents only', () => {
    const draft = [
      { key: 's0', id: 's0', text: ' Drain ', indent: 0 },
      { key: 'k', text: 'New ', indent: 1 },
    ];
    expect(stepsPayload(draft)).toEqual([
      { id: 's0', text: 'Drain', indent: 0 },
      { text: 'New', indent: 1 },
    ]);
  });

  it('names the stored steps that a save removes', () => {
    const stored = steps(true, false, true);
    expect(removedSteps(stored, [stepRows(stored)[1], { key: 'k', text: 'New' }])).toEqual([
      stored[0],
      stored[2],
    ]);
    expect(removedSteps(stored, stepRows(stored))).toEqual([]);
  });

  it('keeps each row through any moves and indents, with the first at the first level', async () => {
    const op = fc.tuple(fc.nat(4), fc.constantFrom('up', 'down', 'in', 'out'));
    await fc.assert(
      fc.property(fc.array(op, { maxLength: 30 }), (ops) => {
        let list = rows('a', 'b', '>c', 'd', '>e');
        for (const [i, what] of ops) {
          const key = 'abcde'[i];
          const before = list;
          if (what === 'up' || what === 'down') list = moveStepRow(list, key, what === 'up' ? -1 : 1);
          else list = indentStepRow(list, key, what === 'in' ? 1 : 0);
          expect(list.map((r) => r.key).sort()).toEqual(['a', 'b', 'c', 'd', 'e']);
          expect(list[0].indent).toBe(0);
          // A move of a group and back gives the same list.
          const moved = what === 'up' || what === 'down';
          if (moved && list !== before && before.find((r) => r.key === key).indent === 0) {
            expect(names(moveStepRow(list, key, what === 'up' ? 1 : -1))).toEqual(names(before));
          }
        }
      }),
    );
  });
});

describe('the steps in the task form', () => {
  const stored = {
    id: 't1',
    name: 'Prep',
    recurrence_type: 'floating',
    interval: 1,
    unit: 'years',
    steps: [steps(true)[0], { id: 's1', text: 'Step 1', done: false, indent: 1 }],
  };

  it('copies the texts into a duplicate, and sends them for the new task', () => {
    const seed = duplicateTaskSeed(stored);
    const copied = [
      { text: 'Step 0', indent: 0 },
      { text: 'Step 1', indent: 1 },
    ];
    expect(seed.steps).toEqual(copied);
    expect(buildTaskPayload(seed).steps).toEqual(copied);
  });

  it('leaves the steps out when the form saves a stored task', () => {
    expect(buildTaskPayload(stored)).not.toHaveProperty('steps');
  });
});
