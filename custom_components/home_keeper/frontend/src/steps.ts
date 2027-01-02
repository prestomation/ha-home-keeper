/**
 * The checklist of steps in a task (#658): the count, the checks that are on their way
 * to the backend, and the draft of the step editor.
 *
 * Pure: no Home Assistant code and no DOM. `panel-steps.ts` draws the Steps tab, and the
 * card reads the count from here.
 */

import { t, tn } from './i18n';
import { MAX_STEP_TEXT_LEN, MAX_TASK_STEPS } from './limits';
import type { Task, TaskStep } from './types';

/** How many steps of a task count, and how many of them are done. */
export interface StepCounts {
  done: number;
  total: number;
}

/** The indented steps directly below `steps[index]`. A sub-step has none. */
function subSteps(steps: TaskStep[], index: number): TaskStep[] {
  if (stepIndent(steps[index]) === 1) return [];
  const end = steps.findIndex((s, i) => i > index && stepIndent(s) === 0);
  return steps.slice(index + 1, end < 0 ? undefined : end);
}

/**
 * *steps* with the check of each group step calculated: it is done when each of its
 * sub-steps is done. The backend calculates the same value (`steps.settled`). This one
 * shows a tap before the backend answers.
 */
// parity: step_checks
export function settled(steps: TaskStep[]): TaskStep[] {
  return steps.map((step, i) => {
    const subs = subSteps(steps, i);
    return subs.length ? { ...step, done: subs.every((s) => s.done === true) } : step;
  });
}

/** The steps of *task*. A task from an older backend has none. */
export function taskSteps(task: Pick<Task, 'steps'>): TaskStep[] {
  return Array.isArray(task.steps) ? settled(task.steps) : [];
}

/** The ids that a check of *stepId* sets: its sub-steps, or the step itself. Empty for a
 *  step that is not there. */
// parity: step_targets
export function stepTargets(steps: TaskStep[], stepId: string): string[] {
  const index = steps.findIndex((s) => s.id === stepId);
  if (index < 0) return [];
  const subs = subSteps(steps, index);
  return (subs.length ? subs : [steps[index]]).map((s) => s.id);
}

/** The ids of the group steps with some sub-steps done, but not all. */
export function partlyDoneSteps(task: Pick<Task, 'steps'>): Set<string> {
  const steps = taskSteps(task);
  const partly = steps.filter(
    (step, i) => !step.done && subSteps(steps, i).some((s) => s.done === true),
  );
  return new Set(partly.map((s) => s.id));
}

/** A group step does not count, because it sums up its sub-steps. */
// parity: step_counts
export function stepCounts(task: Pick<Task, 'steps'>): StepCounts {
  const all = taskSteps(task);
  const steps = all.filter((_step, i) => !subSteps(all, i).length);
  return { done: steps.filter((s) => s.done === true).length, total: steps.length };
}

/** The indent of *step*, 0 or 1. An indented step is a sub-step of the step above it. */
export function stepIndent(step: Pick<TaskStep, 'indent'>): 0 | 1 {
  return step.indent === 1 ? 1 : 0;
}

/** How many steps of *task* are not done. Done asks first when it is more than 0. */
export function openSteps(task: Pick<Task, 'steps'>): number {
  const { done, total } = stepCounts(task);
  return total - done;
}

/** The count as the chips say it: "7 of 20 steps". */
export function stepCountText({ done, total }: StepCounts): string {
  return tn('steps.count', total, { done });
}

/** What Done asks when *task* has open steps, or null when Done does not ask. The panel
 *  and the card show the same question. */
export function openStepsQuestion(
  task: Pick<Task, 'name' | 'steps'>,
): { title: string; body: string; confirmLabel: string } | null {
  const open = openSteps(task);
  if (!open) return null;
  const { done, total } = stepCounts(task);
  return {
    title: tn('steps.askTitle', open, { name: task.name }),
    body: t('steps.askBody', { done, n: total }),
    confirmLabel: t('steps.askConfirm'),
  };
}

// ── checks on their way to the backend ───────────────────────────────────────

/** 1 tap that the backend did not answer yet. `ids` are the steps that it sets. */
export interface OpenCheck {
  readonly taskId: string;
  readonly stepId: string;
  readonly ids: readonly string[];
  readonly done: boolean;
}

/** The stored tasks, and the taps with no answer, in order. The page shows
 *  {@link withOpenChecks}, so a later tap wins over an earlier one. */
export interface ChecksState {
  readonly tasks: Task[];
  readonly open: readonly OpenCheck[];
}

export type ChecksEvent =
  /** The user tapped a box. */
  | { readonly type: 'tap'; readonly check: OpenCheck }
  /** The backend answered *check*. A check that failed (`ok` is false) goes back. */
  | { readonly type: 'answer'; readonly check: OpenCheck; readonly ok: boolean }
  /** A load brought the stored tasks. The taps with no answer stay. */
  | { readonly type: 'load'; readonly tasks: Task[] };

/** The tap that sets the step *stepId* of *task* to *done*. */
export function openCheck(task: Task, stepId: string, done: boolean): OpenCheck {
  return { taskId: task.id, stepId, ids: stepTargets(taskSteps(task), stepId), done };
}

export function checksStep(s: ChecksState, e: ChecksEvent): ChecksState {
  switch (e.type) {
    case 'tap':
      return { ...s, open: [...s.open, e.check] };
    case 'answer':
      return {
        tasks: e.ok ? s.tasks.map((task) => withOpenChecks(task, [e.check])) : s.tasks,
        open: s.open.filter((check) => check !== e.check),
      };
    case 'load':
      return { ...s, tasks: e.tasks };
  }
}

/** *task* with the taps of *open* on it. */
export function withOpenChecks(task: Task, open: readonly OpenCheck[]): Task {
  const mine = open.filter((check) => check.taskId === task.id);
  if (!mine.length) return task;
  const steps = mine.reduce(
    (list, { ids, done }) => list.map((s) => (ids.includes(s.id) ? { ...s, done } : s)),
    taskSteps(task),
  );
  return { ...task, steps: settled(steps) };
}

// ── the draft of the editor ──────────────────────────────────────────────────

/** 1 row of the step editor. `key` names the row while the editor is open. A row with no
 *  `id` is a new step. A group is a row with indent 0 and the indented rows below it. */
export interface StepRow {
  key: string;
  id?: string;
  text: string;
  indent: 0 | 1;
}

/** Why the editor cannot add or save. */
export type StepProblem = 'tooMany' | 'tooLong' | 'empty';

/** The rows of the editor for the stored *steps*. */
export function stepRows(steps: TaskStep[]): StepRow[] {
  return steps.map((s) => ({
    key: s.id,
    id: s.id,
    text: s.text,
    indent: stepIndent(s),
  }));
}

const BULLET = /^\s*([•*+-])[ \t]+(?:\[[ xX]\](?:[ \t]+|$))?/;
const NUMBER = /^\s*(\d{1,9})[.)][ \t]+/;

/**
 * *lines* of a pasted list with no list marker. *lines* has no blank line.
 *
 * The marker goes only if each line has one, and there are 2 lines or more: the same
 * bullet on each line, or numbers that go up by 1. So `-5 °C` and `2 screws` stay. A
 * checkbox after the bullet goes too, and never checks a step.
 */
export function withoutMarkers(lines: string[]): string[] {
  if (lines.length < 2) return lines;
  const bullets = lines.map((line) => BULLET.exec(line)?.[1]);
  if (bullets[0] && bullets.every((mark) => mark === bullets[0])) {
    return lines.map((line) => line.replace(BULLET, ''));
  }
  const first = Number(NUMBER.exec(lines[0])?.[1]);
  const inOrder = lines.every((line, i) => Number(NUMBER.exec(line)?.[1]) === first + i);
  return inOrder ? lines.map((line) => line.replace(NUMBER, '')) : lines;
}

/** How far *line* is from the left. A tab goes to the next multiple of 4. */
function indentWidth(line: string): number {
  let width = 0;
  for (const char of line.slice(0, line.length - line.trimStart().length)) {
    width += char === '\t' ? 4 - (width % 4) : 1;
  }
  return width;
}

/**
 * 1 step for each line of *text* that is not empty, with no list marker.
 *
 * The least indented line gives the first level, so a list that is indented as a whole
 * stays flat. Each deeper line has an indent of 1. The lines above the first line of the
 * first level have no step to go below, so their indent is 0.
 */
export function stepLines(text: string): Array<Pick<StepRow, 'text' | 'indent'>> {
  const lines = text.split(/[\r\n]/).filter((line) => line.trim());
  const found = withoutMarkers(lines)
    .map((line, i) => ({ text: line.replace(/\s+/g, ' ').trim(), width: indentWidth(lines[i]) }))
    .filter((line) => line.text);
  const base = Math.min(...found.map((line) => line.width));
  const top = found.findIndex((line) => line.width === base);
  return found.map((line, i) => ({
    text: line.text,
    indent: i > top && line.width > base ? 1 : 0,
  }));
}

/**
 * *rows* with 1 new row for each line of *text*. If the result is more than the limits
 * allow, the rows stay as they are, so a pasted list is added whole or not at all.
 */
export function addStepRows(
  rows: StepRow[],
  text: string,
  newKey: () => string,
): { rows: StepRow[]; problem?: StepProblem } {
  const lines = stepLines(text);
  if (rows.length + lines.length > MAX_TASK_STEPS) return { rows, problem: 'tooMany' };
  if (lines.some((line) => line.text.length > MAX_STEP_TEXT_LEN)) return { rows, problem: 'tooLong' };
  return { rows: [...rows, ...lines.map((line) => ({ key: newKey(), ...line }))] };
}

/** The index after the last row of the group that starts at *at*. */
function groupEnd(rows: StepRow[], at: number): number {
  let end = at + 1;
  while (rows[end]?.indent === 1) end += 1;
  return end;
}

/** *rows* with no indent on the first row, because no row is above it. */
function firstAtTop(rows: StepRow[]): StepRow[] {
  return rows.map((r, i) => (i === 0 ? { ...r, indent: 0 as const } : r));
}

/**
 * *rows* with the row *key* moved 1 place. A move past an end does nothing.
 *
 * An indented row moves past 1 row, so it can go into another group. A row with indent 0
 * takes the indented rows below it with it, past the full group above or below.
 */
export function moveStepRow(rows: StepRow[], key: string, delta: -1 | 1): StepRow[] {
  const at = rows.findIndex((r) => r.key === key);
  if (at < 0) return rows;
  const single = rows[at].indent === 1;
  // The 2 blocks that change places are rows[start..middle] and rows[middle..end].
  let start = at;
  let middle = single ? at + 1 : groupEnd(rows, at);
  let end = middle;
  if (delta < 0) {
    middle = at;
    start = at - 1;
    while (!single && start > 0 && rows[start].indent === 1) start -= 1;
  } else {
    end = single ? middle + 1 : groupEnd(rows, middle);
  }
  if (start < 0 || middle >= rows.length) return rows;
  return firstAtTop([
    ...rows.slice(0, start),
    ...rows.slice(middle, end),
    ...rows.slice(start, middle),
    ...rows.slice(end),
  ]);
}

/**
 * *rows* with the indent of the row *key* set to *indent*, or the same *rows* when that
 * cannot be. The first row has no row above it. A row with indented rows below it stays at
 * the first level, because there is only 1 level of indent.
 */
export function indentStepRow(rows: StepRow[], key: string, indent: 0 | 1): StepRow[] {
  const at = rows.findIndex((r) => r.key === key);
  if (at < 0 || rows[at].indent === indent) return rows;
  if (indent === 1 && (at === 0 || rows[at + 1]?.indent === 1)) return rows;
  return rows.map((r, i) => (i === at ? { ...r, indent } : r));
}

/** *rows* without the row *key*, and the key of the row that takes the keyboard. The
 *  indented rows of a removed row stay, and go to the first level. */
export function dropStepRow(
  rows: StepRow[],
  key: string,
): { rows: StepRow[]; focus: string | null } {
  const at = rows.findIndex((r) => r.key === key);
  const end = rows[at]?.indent === 0 ? groupEnd(rows, at) : at;
  const out = rows
    .map((r, i) => (i > at && i < end ? { ...r, indent: 0 as const } : r))
    .filter((r) => r.key !== key);
  return { rows: out, focus: (out[at] ?? out[at - 1])?.key ?? null };
}

/** Why *rows* cannot be saved, or undefined when they can. */
export function stepRowsProblem(rows: StepRow[]): StepProblem | undefined {
  return rows.some((r) => !r.text.trim()) ? 'empty' : undefined;
}

/** What Save sends: the ids, the texts and the indents, never a check. */
export function stepsPayload(
  rows: StepRow[],
): Array<{ id?: string; text: string; indent: 0 | 1 }> {
  return rows.map(({ id, text, indent }) => ({ ...(id && { id }), text: text.trim(), indent }));
}

/** A row of a save while 2 users edit: it names its group, and not its place below it. */
export type StepItem = Omit<StepRow, 'indent'> & { parent?: string };

/** *rows* with the key of the group in place of the indent. */
export function stepItems(rows: StepRow[]): StepItem[] {
  let group: string | undefined;
  return rows.map(({ key, id, text, indent }) => {
    if (indent === 0) group = key;
    return { key, ...(id && { id }), text: text.trim(), ...(indent === 1 && group && { parent: group }) };
  });
}

/**
 * The rows of *items*: each sub-step directly below its group. A sub-step of a group that is
 * gone goes to the first level, and so does a group that became a sub-step of another one.
 */
export function stepItemRows(items: StepItem[]): StepRow[] {
  const keys = new Set(items.map((item) => item.key));
  const groups = new Set(items.map((item) => item.parent));
  const isTop = ({ key, parent }: StepItem): boolean =>
    !parent || !keys.has(parent) || groups.has(key);
  const row = ({ key, id, text }: StepItem, indent: 0 | 1): StepRow => ({
    key,
    ...(id && { id }),
    text,
    indent,
  });
  return items
    .filter(isTop)
    .flatMap((top) => [
      row(top, 0),
      ...items.filter((x) => !isTop(x) && x.parent === top.key).map((x) => row(x, 1)),
    ]);
}

/** The stored steps that Save would remove. */
export function removedSteps(steps: TaskStep[], rows: StepRow[]): TaskStep[] {
  const kept = new Set(rows.map((r) => r.id));
  return steps.filter((s) => !kept.has(s.id));
}
