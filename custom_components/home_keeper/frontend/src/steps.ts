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

/** How many steps a task has, and how many are done. */
export interface StepCounts {
  done: number;
  total: number;
}

/** The steps of *task*. A task from an older backend has none. */
export function taskSteps(task: Pick<Task, 'steps'>): TaskStep[] {
  return Array.isArray(task.steps) ? task.steps : [];
}

// parity: step_counts
export function stepCounts(task: Pick<Task, 'steps'>): StepCounts {
  const steps = taskSteps(task);
  return { done: steps.filter((s) => s.done === true).length, total: steps.length };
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

/** The checks that the user made and the backend did not confirm yet, by
 *  {@link pendingKey}. */
export type PendingChecks = ReadonlyMap<string, boolean>;

export function pendingKey(taskId: string, stepId: string): string {
  return `${taskId}/${stepId}`;
}

/** *task* with the pending checks on it, so a live load that comes between a tap and
 *  its answer does not turn a box back. */
export function withPendingChecks(task: Task, pending: PendingChecks): Task {
  if (!pending.size) return task;
  const steps = taskSteps(task).map((s) => {
    const done = pending.get(pendingKey(task.id, s.id));
    return done === undefined ? s : { ...s, done };
  });
  return { ...task, steps };
}

/** *tasks* with 1 step of 1 task set to *done*. */
export function withStepDone(tasks: Task[], taskId: string, stepId: string, done: boolean): Task[] {
  return tasks.map((task) =>
    task.id === taskId ? withPendingChecks(task, new Map([[pendingKey(taskId, stepId), done]])) : task,
  );
}

// ── the draft of the editor ──────────────────────────────────────────────────

/** 1 row of the step editor. `key` names the row while the editor is open. A row with no
 *  `id` is a new step. */
export interface StepRow {
  key: string;
  id?: string;
  text: string;
}

/** Why the editor cannot add or save. */
export type StepProblem = 'tooMany' | 'tooLong' | 'empty';

/** The rows of the editor for the stored *steps*. */
export function stepRows(steps: TaskStep[]): StepRow[] {
  return steps.map((s) => ({ key: s.id, id: s.id, text: s.text }));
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

/** 1 step text for each line of *text* that is not empty, with no list marker. */
export function stepLines(text: string): string[] {
  return withoutMarkers(text.split(/[\r\n]/).filter((line) => line.trim()))
    .map((line) => line.replace(/\s+/g, ' ').trim())
    .filter(Boolean);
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
  if (lines.some((line) => line.length > MAX_STEP_TEXT_LEN)) return { rows, problem: 'tooLong' };
  return { rows: [...rows, ...lines.map((line) => ({ key: newKey(), text: line }))] };
}

/** *rows* with the row *key* moved by *delta* places. A move past an end does nothing. */
export function moveStepRow(rows: StepRow[], key: string, delta: -1 | 1): StepRow[] {
  const from = rows.findIndex((r) => r.key === key);
  const to = from + delta;
  if (from < 0 || to < 0 || to >= rows.length) return rows;
  const out = [...rows];
  [out[from], out[to]] = [out[to], out[from]];
  return out;
}

/** *rows* without the row *key*, and the key of the row that takes the keyboard. */
export function dropStepRow(
  rows: StepRow[],
  key: string,
): { rows: StepRow[]; focus: string | null } {
  const at = rows.findIndex((r) => r.key === key);
  const out = rows.filter((r) => r.key !== key);
  return { rows: out, focus: (out[at] ?? out[at - 1])?.key ?? null };
}

/** Why *rows* cannot be saved, or undefined when they can. */
export function stepRowsProblem(rows: StepRow[]): StepProblem | undefined {
  return rows.some((r) => !r.text.trim()) ? 'empty' : undefined;
}

/** What Save sends: the ids and the texts, never a check. */
export function stepsPayload(rows: StepRow[]): Array<{ id?: string; text: string }> {
  return rows.map((r) => (r.id ? { id: r.id, text: r.text.trim() } : { text: r.text.trim() }));
}

/** The stored steps that Save would remove. */
export function removedSteps(steps: TaskStep[], rows: StepRow[]): TaskStep[] {
  const kept = new Set(rows.map((r) => r.id));
  return steps.filter((s) => !kept.has(s.id));
}
