/** The pure part of the checklist in a task (#658): `steps.ts`, and the copy and payload
 *  rules in `forms.ts`. */
import * as fc from 'fast-check';
import { describe, expect, it } from 'vitest';
import { buildTaskPayload, duplicateTaskSeed } from '../src/forms.ts';
import { MAX_STEP_TEXT_LEN, MAX_TASK_STEPS } from '../src/limits.ts';
import {
  addStepRows,
  dropStepRow,
  moveStepRow,
  openSteps,
  openStepsQuestion,
  pendingKey,
  removedSteps,
  stepCountText,
  stepLines,
  stepRows,
  stepRowsProblem,
  stepsPayload,
  taskSteps,
  withPendingChecks,
  withStepDone,
} from '../src/steps.ts';

const steps = (...done) => done.map((d, i) => ({ id: `s${i}`, text: `Step ${i}`, done: d }));
const rows = (...keys) => keys.map((key) => ({ key, text: `Text ${key}` }));
const keys = (list) => list.map((r) => r.key);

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

describe('pending checks', () => {
  const task = { id: 't1', name: 'Prep', steps: steps(false, true) };

  it('puts the pending checks of this task on it, and leaves the stored task', () => {
    const pending = new Map([
      [pendingKey('t1', 's0'), true],
      [pendingKey('t1', 's1'), false],
      [pendingKey('t2', 's0'), false],
    ]);
    expect(withPendingChecks(task, pending)).toEqual({ ...task, steps: steps(true, false) });
    expect(task.steps).toEqual(steps(false, true));
  });

  it('gives the same task back when nothing is pending', () => {
    expect(withPendingChecks(task, new Map())).toBe(task);
  });

  it('sets 1 step of 1 task', () => {
    const other = { ...task, id: 't2' };
    const out = withStepDone([task, other], 't1', 's0', true);
    expect(out[0].steps).toEqual(steps(true, true));
    expect(out[1]).toBe(other);
  });
});

describe('the draft of the editor', () => {
  it('starts from the stored steps, without the checks', () => {
    expect(stepRows(steps(true, false))).toEqual([
      { key: 's0', id: 's0', text: 'Step 0' },
      { key: 's1', id: 's1', text: 'Step 1' },
    ]);
  });

  it('reads 1 step for each line of a pasted list', () => {
    expect(stepLines('  Drain\tthe   hose \r\n\r\n   \nCover the pump\n')).toEqual([
      'Drain the hose',
      'Cover the pump',
    ]);
    expect(stepLines(' ')).toEqual([]);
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
    expect(stepLines(text)).toEqual(out);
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
    expect(stepLines(text)).toEqual(text.split('\n'));
  });

  it('gives back the texts of each marked list, and changes no other list', () => {
    const word = fc.stringMatching(/^[A-Za-z0-9°-]{1,8}( [A-Za-z0-9.)*+-]{1,6}){0,3}$/);
    const list = fc.array(word, { minLength: 2, maxLength: 12 });
    const indent = fc.constantFrom('', ' ', '    ', '\t');
    fc.assert(
      fc.property(
        list,
        fc.constantFrom('•', '-', '*', '+'),
        fc.constantFrom(' ', '\t', '  '),
        indent,
        fc.constantFrom('', '[ ] ', '[x] '),
        fc.nat(50),
        (texts, bullet, space, before, box, first) => {
          const marked = texts.map((s) => `${before}${bullet}${space}${box}${s}`);
          expect(stepLines(marked.join('\n'))).toEqual(texts);
          const numbered = texts.map((s, i) => `${before}${first + i}.${space}${s}`);
          expect(stepLines(numbered.join('\n'))).toEqual(texts);
          // 1 line with no marker keeps the marker of each other line.
          const mixed = [...marked, 'Plain'].map((s) => s.trim().replace(/\s+/g, ' '));
          expect(stepLines([...marked, 'Plain'].join('\n'))).toEqual(mixed);
        },
      ),
    );
  });

  it('adds the lines after the rows, each with its own key', () => {
    let n = 0;
    const out = addStepRows(rows('a'), 'One\nTwo', () => `k${n++}`);
    expect(out).toEqual({
      rows: [...rows('a'), { key: 'k0', text: 'One' }, { key: 'k1', text: 'Two' }],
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

  it('moves a row 1 place, and stops at the ends', () => {
    const list = rows('a', 'b', 'c');
    expect(keys(moveStepRow(list, 'b', -1))).toEqual(['b', 'a', 'c']);
    expect(keys(moveStepRow(list, 'b', 1))).toEqual(['a', 'c', 'b']);
    expect(keys(moveStepRow(list, 'a', 1))).toEqual(['b', 'a', 'c']);
    expect(keys(list)).toEqual(['a', 'b', 'c']);
    expect(moveStepRow(list, 'a', -1)).toBe(list);
    expect(moveStepRow(list, 'c', 1)).toBe(list);
    expect(moveStepRow(list, 'gone', 1)).toBe(list);
  });

  it('removes a row and gives the keyboard to the row that takes its place', () => {
    const list = rows('a', 'b', 'c');
    expect(dropStepRow(list, 'b')).toEqual({ rows: rows('a', 'c'), focus: 'c' });
    expect(dropStepRow(list, 'c')).toEqual({ rows: rows('a', 'b'), focus: 'b' });
    expect(dropStepRow(rows('a'), 'a')).toEqual({ rows: [], focus: null });
  });

  it('cannot save a row with no text', () => {
    expect(stepRowsProblem(rows('a', 'b'))).toBeUndefined();
    expect(stepRowsProblem([...rows('a'), { key: 'b', text: '  ' }])).toBe('empty');
  });

  it('sends the ids and the texts only', () => {
    const draft = [{ key: 's0', id: 's0', text: ' Drain ' }, { key: 'k', text: 'New ' }];
    expect(stepsPayload(draft)).toEqual([{ id: 's0', text: 'Drain' }, { text: 'New' }]);
  });

  it('names the stored steps that a save removes', () => {
    const stored = steps(true, false, true);
    expect(removedSteps(stored, [stepRows(stored)[1], { key: 'k', text: 'New' }])).toEqual([
      stored[0],
      stored[2],
    ]);
    expect(removedSteps(stored, stepRows(stored))).toEqual([]);
  });

  it('keeps each row through any moves', () => {
    fc.assert(
      fc.property(
        fc.array(fc.tuple(fc.integer({ min: 0, max: 4 }), fc.constantFrom(-1, 1))),
        (moves) => {
          let list = rows('a', 'b', 'c', 'd', 'e');
          for (const [i, delta] of moves) list = moveStepRow(list, 'abcde'[i], delta);
          expect(keys(list).sort()).toEqual(['a', 'b', 'c', 'd', 'e']);
        },
      ),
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
    steps: steps(true, false),
  };

  it('copies the texts into a duplicate, and sends them for the new task', () => {
    const seed = duplicateTaskSeed(stored);
    expect(seed.steps).toEqual([{ text: 'Step 0' }, { text: 'Step 1' }]);
    expect(buildTaskPayload(seed).steps).toEqual([{ text: 'Step 0' }, { text: 'Step 1' }]);
  });

  it('leaves the steps out when the form saves a stored task', () => {
    expect(buildTaskPayload(stored)).not.toHaveProperty('steps');
  });
});
