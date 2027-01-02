/**
 * The Steps tab of the task page (#658): the progress, the boxes, and the editor.
 *
 * A box saves on each tap and changes 1 step (`api.checkStep`). The editor holds a draft
 * and saves the whole list, with the ids, the texts and the indents. The rules of the draft are
 * in `steps.ts`.
 */

import * as api from './api';
import { changesToSend } from './form-changes';
import { t, tn } from './i18n';
import { MAX_STEP_TEXT_LEN, MAX_TASK_STEPS } from './limits';
import { confirmDestructive } from './panel-dialogs';
import { setIcon } from './panel-history';
import type { PanelHost } from './panel-host';
import { MDI_DELETE, MDI_PLUS } from './panel-icons';
import type { StepEditState } from './panel-types';
import {
  addStepRows,
  checksStep,
  dropStepRow,
  indentStepRow,
  moveStepRow,
  openCheck,
  partlyDoneSteps,
  removedSteps,
  stepCountText,
  stepCounts,
  stepIndent,
  stepItemRows,
  stepItems,
  stepRows,
  stepRowsProblem,
  stepsPayload,
  taskSteps,
  withOpenChecks,
  type ChecksEvent,
  type StepCounts,
  type StepProblem,
  type StepRow,
} from './steps';
import type { Task } from './types';
import { btnAttrs, escapeHTML, guardWrite, randomId, toast } from './utils';

/** mdi:arrow-up and mdi:arrow-down, the move buttons of the editor. */
const MDI_ARROW_UP =
  'M13,20H11V8L5.5,13.5L4.08,12.08L12,4.16L19.92,12.08L18.5,13.5L13,8V20Z';
const MDI_ARROW_DOWN =
  'M11,4H13V16L18.5,10.5L19.92,11.92L12,19.84L4.08,11.92L5.5,10.5L11,16V4Z';

/** mdi:format-indent-increase and mdi:format-indent-decrease. */
const MDI_INDENT =
  'M11,13H21V11H11M11,9H21V7H11M3,3V5H21V3M3,21H21V19H3M3,8V16L7,12M11,17H21V15H11V17Z';
const MDI_OUTDENT =
  'M11,13H21V11H11M11,9H21V7H11M3,3V5H21V3M11,17H21V15H11M3,12L7,16V8M3,21H21V19H3V21Z';

// ── the tab ──────────────────────────────────────────────────────────────────

/** The count on the Steps tab, or null for a task with no steps. */
export function stepsTabCount(p: PanelHost, task: Task): string | null {
  const { done, total } = stepCounts(withOpenChecks(task, p._openChecks));
  return total ? `${done}/${total}` : null;
}

/** The body of the Steps tab: the boxes, or the editor while it is open. */
export function stepsSection(p: PanelHost, task: Task): string {
  const body = p._stepEdit?.taskId === task.id ? editorHtml() : checklistHtml(p, task);
  return `
      <div class="hk-section">${escapeHTML(t('steps.title'))}</div>
      <ha-card class="hk-detail-card hk-steps-card"><div class="hk-detail-inner">${body}</div></ha-card>`;
}

function checklistHtml(p: PanelHost, stored: Task): string {
  const task = withOpenChecks(stored, p._openChecks);
  const steps = taskSteps(task);
  const counts = stepCounts(task);
  // The integration that manages the task can own the list. The boxes still work.
  const editable = !(task.managed_by?.locked_fields ?? []).includes('steps');
  const edit = editable
    ? `<ha-button ${btnAttrs('secondary')} id="hk-steps-edit">${escapeHTML(
        t(steps.length ? 'steps.edit' : 'steps.add'),
      )}</ha-button>`
    : '';
  if (!steps.length) {
    return `<p class="hk-steps-empty">${escapeHTML(t('steps.empty'))}</p>
        <div class="hk-detail-actions">${edit}</div>`;
  }
  const rows = steps
    .map(
      (s) => `<li${indentAttrs(stepIndent(s))}><label class="hk-step${s.done ? ' hk-step-done' : ''}">
            <input type="checkbox" data-step-check="${escapeHTML(s.id)}"${s.done ? ' checked' : ''}>
            <span>${escapeHTML(s.text)}</span>
          </label></li>`,
    )
    .join('');
  return `
        <div class="hk-steps-head">
          <div class="hk-steps-progress">
            <div class="hk-steps-count">${escapeHTML(doneText(counts))}</div>
            <div class="hk-meter" role="progressbar" aria-valuemin="0" aria-valuemax="${counts.total}"
              aria-valuenow="${counts.done}" aria-label="${escapeHTML(t('steps.title'))}"><span
              style="width:${percent(counts)}%"></span></div>
          </div>
          ${edit}
        </div>
        <ul class="hk-steps-list">${rows}</ul>`;
}

/** The look of an indented step, and its level for a screen reader. */
function indentAttrs(indent: 0 | 1, cls = ''): string {
  const classes = [cls, indent ? 'hk-step-indented' : ''].filter(Boolean).join(' ');
  return `${classes ? ` class="${classes}"` : ''}${indent ? ' aria-level="2"' : ''}`;
}

function doneText({ done, total }: StepCounts): string {
  return t('steps.countDone', { done, n: total });
}

function percent({ done, total }: StepCounts): string {
  return ((done / total) * 100).toFixed(1);
}

/** Wire the Steps tab of the open task page. */
export function wireSteps(p: PanelHost, root: ParentNode, task: Task): void {
  root
    .querySelector('#hk-steps-edit')
    ?.addEventListener('click', () => openStepEditor(p, task));
  root.querySelectorAll<HTMLInputElement>('[data-step-check]').forEach((box) => {
    box.addEventListener('change', () => {
      void checkStep(p, task, box.dataset.stepCheck ?? '', box.checked);
    });
  });
  paintBoxes(root, withOpenChecks(task, p._openChecks));
  const host = root.querySelector<HTMLElement>('.hk-steps-editor');
  if (host && p._stepEdit) drawEditor(p, host, p._stepEdit);
}

/**
 * Save 1 check. The page shows it at once, and the tree stays, so a person can tap down
 * the list with no wait. A tap on a group step is 1 call. `steps.checksStep` has the rules
 * for the taps that wait. The last answer loads the data again.
 */
async function checkStep(
  p: PanelHost,
  task: Task,
  stepId: string,
  done: boolean,
): Promise<void> {
  if (!p._hass) return;
  // The list as it is now, because a live load can have changed it.
  const check = openCheck(p._tasks.find((x) => x.id === task.id) ?? task, stepId, done);
  const send = (e: ChecksEvent): void => {
    const next = checksStep({ tasks: p._tasks, open: p._openChecks }, e);
    p._tasks = next.tasks;
    p._openChecks = next.open;
    patchChecklist(p, task.id);
  };
  send({ type: 'tap', check });
  let ok = true;
  try {
    await api.checkStep(p._hass, task.id, stepId, done);
  } catch (err) {
    ok = false;
    console.error('home-keeper: check step failed', err);
    toast(p, t('error.actionFailed'));
  }
  send({ type: 'answer', check, ok });
  if (!p._openChecks.length) await p._refresh(true);
}

/**
 * The data on the page when the Steps tab shows its boxes, with no checks of that task. Else
 * null. When a load changes only the checks, this text stays the same, and
 * `patchChecklist` is enough. A render would make new boxes, and lose a key or a tap that
 * is down at that moment.
 */
export function checklistPage(p: PanelHost): string | null {
  const detail = p._detail;
  if (detail?.kind !== 'task' || !p.shadowRoot?.querySelector('.hk-steps-list')) return null;
  const tasks = p._tasks.map((task) =>
    task.id === detail.id
      ? { ...task, steps: taskSteps(task).map((s) => ({ ...s, done: false })) }
      : task,
  );
  return JSON.stringify([
    detail.id,
    tasks,
    p._assets,
    p._options,
    p._entryDomains,
    p._loadedEntryIds && [...p._loadedEntryIds],
    p._companions,
    p._declarativeCompanions,
    p._panelTabs,
    p._tags,
  ]);
}

/** Put the checks of *task* on its boxes. A group step with some sub-steps done shows the
 *  partly checked state, which only a property can set. A screen reader says "mixed". */
function paintBoxes(root: ParentNode, task: Task): void {
  const partly = partlyDoneSteps(task);
  for (const step of taskSteps(task)) {
    const box = root.querySelector<HTMLInputElement>(`[data-step-check="${CSS.escape(step.id)}"]`);
    if (!box) continue;
    box.checked = step.done;
    box.indeterminate = partly.has(step.id);
    box.closest('.hk-step')?.classList.toggle('hk-step-done', step.done);
  }
}

/** Put the state of the steps on the page that is on screen, with no render. */
export function patchChecklist(p: PanelHost, taskId: string): void {
  const root = p.shadowRoot;
  const stored = p._tasks.find((x) => x.id === taskId);
  if (!root || !stored || p._detail?.id !== taskId) return;
  const task = withOpenChecks(stored, p._openChecks);
  const counts = stepCounts(task);
  paintBoxes(root, task);
  const count = root.querySelector('.hk-steps-count');
  if (count) count.textContent = doneText(counts);
  const meter = root.querySelector<HTMLElement>('.hk-steps-progress .hk-meter');
  meter?.setAttribute('aria-valuenow', String(counts.done));
  const bar = meter?.querySelector<HTMLElement>('span');
  if (bar) bar.style.width = `${percent(counts)}%`;
  const tab = root.querySelector('.hk-subtab[data-tab="steps"] .hk-subtab-count');
  if (tab) tab.textContent = `${counts.done}/${counts.total}`;
  const chip = root.querySelector('.hk-asset-head .hk-steps-chip');
  chip?.setAttribute('label', stepCountText(counts));
  chip?.setAttribute('title', stepCountText(counts));
}

// ── the editor ───────────────────────────────────────────────────────────────

function openStepEditor(p: PanelHost, task: Task): void {
  const steps = taskSteps(task);
  p._setStepEdit({ taskId: task.id, rows: stepRows(steps), opened: stepRows(steps), add: '' });
  p._render();
  p._focus(p.shadowRoot?.querySelector<HTMLElement>('.hk-step-add input') ?? null);
}

function closeStepEditor(p: PanelHost): void {
  p._setStepEdit(null);
  p._render();
}

function editorHtml(): string {
  return '<div class="hk-steps-editor"></div>';
}

function problemText(problem: StepProblem): string {
  if (problem === 'tooMany') return t('steps.tooMany', { max: String(MAX_TASK_STEPS) });
  if (problem === 'tooLong') return t('steps.tooLong', { max: String(MAX_STEP_TEXT_LEN) });
  return t('steps.needsText');
}

/** Draw the editor from its draft. It draws again in place, so a move keeps the page and
 *  its scroll position. */
function drawEditor(p: PanelHost, host: HTMLElement, edit: StepEditState): void {
  host.innerHTML = `
        <div class="hk-steps-editor-actions">
          <ha-button ${btnAttrs('tertiary')} class="hk-steps-cancel">${escapeHTML(t('btn.cancel'))}</ha-button>
          <ha-button ${btnAttrs('primary')} class="hk-steps-save">${escapeHTML(t('btn.save'))}</ha-button>
        </div>
        <div class="hk-step-add">
          <input class="hk-step-input" type="text" autocomplete="off" enterkeyhint="done"
            value="${escapeHTML(edit.add)}" placeholder="${escapeHTML(t('steps.addOne'))}"
            aria-label="${escapeHTML(t('steps.addOne'))}" aria-describedby="hk-steps-hint">
          <ha-icon-button class="hk-step-add-btn" label="${escapeHTML(t('steps.addOne'))}"></ha-icon-button>
        </div>
        <p class="hk-steps-hint" id="hk-steps-hint">${escapeHTML(t('steps.pasteHint'))}</p>
        <div class="hk-steps-error" role="alert">${escapeHTML(edit.error ?? '')}</div>
        <ul class="hk-steps-rows">${edit.rows.map((r, i) => rowHtml(r, i, edit.rows)).join('')}</ul>`;
  wireEditor(p, host, edit);
}

function rowHtml(row: StepRow, index: number, rows: StepRow[]): string {
  const label = t('steps.stepN', { n: String(index + 1) });
  const name = row.text.trim() || label;
  const button = (cls: string, text: string, off = false): string =>
    `<ha-icon-button class="${cls}" label="${escapeHTML(text)}"${off ? ' disabled' : ''}></ha-icon-button>`;
  const { key, indent } = row;
  // A button that cannot change the list is off.
  const same = (next: StepRow[]): boolean => next === rows;
  return `<li${indentAttrs(indent, 'hk-step-row')} data-step-row="${escapeHTML(key)}">
            <input class="hk-step-input" type="text" autocomplete="off" maxlength="${MAX_STEP_TEXT_LEN}"
              value="${escapeHTML(row.text)}" aria-label="${escapeHTML(label)}">
            ${button(
              'hk-step-indent',
              t(indent ? 'steps.outdent' : 'steps.indent', { name }),
              same(indentStepRow(rows, key, indent ? 0 : 1)),
            )}
            ${button('hk-step-up', t('steps.moveUp', { name }), same(moveStepRow(rows, key, -1)))}
            ${button('hk-step-down', t('steps.moveDown', { name }), same(moveStepRow(rows, key, 1)))}
            ${button('hk-step-remove', t('steps.removeOne', { name }))}
          </li>`;
}

function wireEditor(p: PanelHost, host: HTMLElement, edit: StepEditState): void {
  const redraw = (focus?: string): void => {
    drawEditor(p, host, edit);
    if (focus) p._focus(host.querySelector<HTMLElement>(focus));
  };
  const rowSel = (key: string | null, cls: string): string =>
    key === null ? '.hk-step-add input' : `[data-step-row="${CSS.escape(key)}"] ${cls}`;

  const add = host.querySelector<HTMLInputElement>('.hk-step-add input')!;
  const addAll = (text: string): boolean => {
    const { rows, problem } = addStepRows(edit.rows, text, randomId);
    edit.rows = rows;
    edit.error = problem && problemText(problem);
    if (!problem) edit.add = '';
    return !problem;
  };
  const addNow = (): void => {
    addAll(edit.add);
    redraw('.hk-step-add input');
  };
  add.addEventListener('input', () => {
    edit.add = add.value;
  });
  add.addEventListener('keydown', (e) => {
    // Enter also ends the composition of a word, for example in Chinese or Japanese.
    if (e.key !== 'Enter' || e.isComposing) return;
    e.preventDefault();
    addNow();
  });
  // A text box drops the line breaks of a pasted list, so read the list here.
  add.addEventListener('paste', (e) => {
    const text = e.clipboardData?.getData('text') ?? '';
    if (!/[\r\n]/.test(text.trim())) return;
    e.preventDefault();
    addAll(text);
    redraw('.hk-step-add input');
  });
  const addBtn = host.querySelector<HTMLElement>('.hk-step-add-btn')!;
  setIcon(addBtn, MDI_PLUS);
  addBtn.addEventListener('click', addNow);

  host.querySelectorAll<HTMLElement>('.hk-step-row').forEach((el) => {
    const key = el.dataset.stepRow!;
    const input = el.querySelector<HTMLInputElement>('input')!;
    input.addEventListener('input', () => {
      edit.rows = edit.rows.map((r) => (r.key === key ? { ...r, text: input.value } : r));
    });
    // Tab at the start of the text changes the indent. In each other place it goes to the
    // next control. Tab into a text selects all of it, so a person who goes through the
    // page with Tab never changes the list. An empty text has no such selection.
    input.addEventListener('keydown', (e) => {
      if (e.key !== 'Tab' || e.ctrlKey || e.altKey || e.metaKey || e.isComposing) return;
      if (!input.value || input.selectionStart !== 0 || input.selectionEnd !== 0) return;
      const next = indentStepRow(edit.rows, key, e.shiftKey ? 0 : 1);
      if (next === edit.rows) return;
      e.preventDefault();
      edit.rows = next;
      redraw(rowSel(key, 'input'));
      host.querySelector<HTMLInputElement>(rowSel(key, 'input'))?.setSelectionRange(0, 0);
    });
    const wireButton = (cls: string, icon: string, run: () => void): void => {
      const btn = el.querySelector<HTMLElement>(cls)!;
      setIcon(btn, icon);
      btn.addEventListener('click', run);
    };
    const move = (delta: -1 | 1): void => {
      edit.rows = moveStepRow(edit.rows, key, delta);
      // The keyboard stays on the moved step. At an end, its button is off, so the other
      // move button gets it.
      const can = (to: -1 | 1): boolean => moveStepRow(edit.rows, key, to) !== edit.rows;
      const up = can(-1) && (delta < 0 || !can(1));
      redraw(rowSel(key, up ? '.hk-step-up' : '.hk-step-down'));
    };
    const { indent } = edit.rows.find((r) => r.key === key)!;
    wireButton('.hk-step-indent', indent ? MDI_OUTDENT : MDI_INDENT, () => {
      edit.rows = indentStepRow(edit.rows, key, indent ? 0 : 1);
      redraw(rowSel(key, '.hk-step-indent'));
    });
    wireButton('.hk-step-up', MDI_ARROW_UP, () => move(-1));
    wireButton('.hk-step-down', MDI_ARROW_DOWN, () => move(1));
    wireButton('.hk-step-remove', MDI_DELETE, () => {
      const { rows, focus } = dropStepRow(edit.rows, key);
      edit.rows = rows;
      redraw(rowSel(focus, '.hk-step-remove'));
    });
  });

  host.querySelector('.hk-steps-cancel')!.addEventListener('click', () => closeStepEditor(p));
  const save = host.querySelector('.hk-steps-save')!;
  save.addEventListener('click', () => {
    // A text that is still in the add box is a step too.
    const ok = addAll(edit.add);
    const problem = ok ? stepRowsProblem(edit.rows) : undefined;
    if (problem) edit.error = problemText(problem);
    if (!ok || problem) {
      redraw();
      return;
    }
    const stored = p._tasks.find((x) => x.id === edit.taskId);
    const gone = stored ? removedSteps(taskSteps(stored), edit.rows) : [];
    if (!gone.length) {
      void saveSteps(p, edit, save);
      return;
    }
    confirmDestructive(p, {
      title:
        gone.length === 1
          ? t('confirm.removeNamed', { name: gone[0].text })
          : tn('steps.removeMany', gone.length),
      confirmLabel: tn('steps.removeConfirm', gone.length),
      onConfirm: () => void saveSteps(p, edit),
    });
  });
}

async function saveSteps(p: PanelHost, edit: StepEditState, button?: Element): Promise<void> {
  await guardWrite(
    edit,
    async () => {
      if (!p._hass) return;
      try {
        const hass = p._hass;
        const form = { steps: stepItems(edit.rows) };
        const attempts = (edit.attempts ??= []);
        const { steps } = await changesToSend(
          { steps: stepItems(edit.opened) },
          form,
          async () => {
            const task = (await api.getTasks(hass)).find((x) => x.id === edit.taskId);
            return task && { steps: stepItems(stepRows(taskSteps(task))) };
          },
          attempts,
        );
        if (steps) attempts.push({ form, sent: { steps } });
        if (steps) await api.saveSteps(hass, edit.taskId, stepsPayload(stepItemRows(steps)));
        // Another page can be open when the answer comes.
        if (p._stepEdit === edit) closeStepEditor(p);
        await p._refresh();
      } catch (err) {
        const message = String((err as { message?: string })?.message || err);
        toast(p, message);
        if (p._stepEdit !== edit) return;
        edit.error = message;
        p._render();
      }
    },
    button,
  );
}
