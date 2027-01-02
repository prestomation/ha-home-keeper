/**
 * The Meters card on the Tasks tab of an appliance, and the dialog that sets a meter.
 *
 * The value goes through the native `set_value` action of the entity, on the user's own
 * connection, so Home Assistant checks the permission. Home Keeper stores nothing. The
 * rules for the entity and the value are in `meters.ts`. What the value does to each task
 * comes from the backend, which runs the rules of a real evaluation.
 *
 * Both the card and the dialog show live states. A state push does not render the panel,
 * so `patchMeters` writes the new texts in place. It changes no task and no entity.
 */

import * as api from './api';
import { makeDialog } from './dialogs';
import { t } from './i18n';
import {
  canMoveStart,
  canSetMeter,
  checkMeterValue,
  decimals,
  isRisky,
  meterDecimals,
  meterLimits,
  meterReading,
  metersFor,
  type Meter,
  type MeterLimits,
  type MeterProblem,
} from './meters';
import type { PanelHost } from './panel-host';
import type { MeterDialogState } from './panel-types';
import type { Asset, Hass, HassEntity, MeterPreviewTask, Task } from './types';
import {
  btnAttrs,
  countedProgress,
  escapeHTML,
  formatDate,
  formatReading,
  guardWrite,
  hkStateSignal,
  intervalText,
  readingUnit,
  roundUsed,
  setBtnWeight,
  statusChipHtml,
  statusText,
  tasksForAsset,
  toast,
  withTimeout,
} from './utils';

/** How long the dialog waits for the answer of Home Assistant. */
export const METER_CALL_TIMEOUT_MS = 15_000;
/** How long the dialog waits for the preview. The user can set the value without it. */
export const METER_PREVIEW_TIMEOUT_MS = 5_000;
/** How long the field must be still before the dialog asks for the preview. */
export const METER_PREVIEW_DELAY_MS = 250;

function stateOf(p: PanelHost, meter: Meter): HassEntity | undefined {
  return p._hass?.states?.[meter.entityId];
}

function meterName(p: PanelHost, meter: Meter): string {
  return String(stateOf(p, meter)?.attributes?.friendly_name || meter.entityId);
}

/** The unit of the entity, or else the unit that a task of the meter sets. */
function meterUnit(p: PanelHost, meter: Meter): string {
  const own = meter.attribute ? '' : stateOf(p, meter)?.attributes?.unit_of_measurement;
  return String(own || meter.tasks.map((task) => readingUnit(task, p._hass)).find(Boolean) || '');
}

function limitsOf(p: PanelHost, meter: Meter): MeterLimits {
  return meterLimits(meter.entityId, stateOf(p, meter));
}

/** *value* in the language of the user, with the decimals of the meter's step. */
function show(
  p: PanelHost,
  value: number,
  limits: MeterLimits,
  unit = '',
  digits = meterDecimals(limits),
): string {
  return formatReading(value, unit, p._lang(), digits);
}

function liveText(p: PanelHost, meter: Meter): string {
  const reading = meterReading(meter, stateOf(p, meter));
  if (reading === undefined) return t('meter.noValue');
  const limits = limitsOf(p, meter);
  // A value between 2 steps shows as it is. With no step, a sensor can have float noise.
  const digits = Math.max(meterDecimals(limits), limits.step ? decimals(reading) : 0);
  return show(p, reading, limits, meterUnit(p, meter), digits);
}

function assetMeters(p: PanelHost, asset: Asset): Meter[] {
  return metersFor(tasksForAsset(asset, p._tasks), p._tasks);
}

// ── the card ────────────────────────────────────────────────────────────────

/** The Meters card, or '' for an appliance with no usage task. */
export function metersSection(p: PanelHost, asset: Asset): string {
  const rows = assetMeters(p, asset).map((meter) => {
    const key = escapeHTML(meter.key);
    const entity = meter.attribute ? `${meter.entityId} (${meter.attribute})` : meter.entityId;
    // The button is always in the row and hidden while the entity cannot be set, so a
    // state push shows it with no render.
    const edit = `<ha-button ${btnAttrs('secondary')} class="hk-meter-edit" data-id="${key}"${
      canSetMeter(meter, stateOf(p, meter)) ? '' : ' hidden'
    }>${escapeHTML(t('meter.edit'))}</ha-button>`;
    return `
          <div class="hk-meter-row" data-meter="${key}">
            <div class="grow"><div class="hk-name">${escapeHTML(meterName(p, meter))}</div>
              <div class="hk-meta hk-meter-entity">${escapeHTML(entity)}</div>
              <div class="hk-meta">${escapeHTML(
                t('meter.usedBy', { tasks: taskNames(meter.tasks) }),
              )}</div></div>
            <div class="hk-meter-side"><span class="hk-meter-value">${escapeHTML(
              liveText(p, meter),
            )}</span>${edit}</div>
          </div>`;
  });
  if (!rows.length) return '';
  return `
      <div class="hk-section">${escapeHTML(t('meter.heading'))}</div>
      <ha-card class="hk-detail-card"><div class="hk-detail-inner hk-meters">${rows.join(
        '',
      )}</div></ha-card>`;
}

function taskNames(tasks: { name: string }[]): string {
  return tasks.map((task) => task.name).join(', ');
}

/** The status chip of a related task, which counts down with its meter. */
export function relatedTaskChip(p: PanelHost, task: Task): string {
  return statusChipHtml(task, p._hass, { counted: countedProgress(task, p._assets, p._tasks) });
}

export function wireMeters(p: PanelHost, root: ParentNode, asset: Asset): void {
  root.querySelectorAll<HTMLElement>('.hk-meter-edit').forEach((btn) =>
    btn.addEventListener('click', () => {
      const meter = assetMeters(p, asset).find((m) => m.key === btn.dataset.id);
      if (meter) openMeterDialog(p, meter, btn);
    }),
  );
}

/**
 * Load the tasks when the start of a count can be new (`canMoveStart`). It runs on each
 * page, because a low value can come and go while the user is on another one. *before* is
 * the state that the panel had before this push.
 */
export function watchStarts(p: PanelHost, before: Hass | undefined): void {
  const changed = p._tasks.filter(({ sensor }) => {
    const id = sensor?.entity_id;
    return id && before?.states?.[id] !== p._hass?.states?.[id];
  });
  let moved = false;
  for (const meter of metersFor(changed, changed)) {
    const prev =
      p._lastReadings.get(meter.key) ?? meterReading(meter, before?.states?.[meter.entityId]);
    const reading = meterReading(meter, stateOf(p, meter));
    // A gap keeps the last number, because a low report before it still counts.
    if (reading !== undefined) p._lastReadings.set(meter.key, reading);
    moved ||= canMoveStart(meter, prev, reading);
  }
  // It waits while a form or a dialog is open.
  if (moved) p._dataChanged();
}

/** Write the live values into the card, the related tasks below it and the dialog. */
export function patchMeters(p: PanelHost): void {
  const card = p.shadowRoot?.querySelector('.hk-meters');
  const asset = card && p._assets.find((a) => a.id === p._detail?.id);
  if (!card || !asset) return;
  const meters = assetMeters(p, asset);
  card.querySelectorAll<HTMLElement>('.hk-meter-row').forEach((row) => {
    const meter = meters.find((m) => m.key === row.dataset.meter);
    if (!meter) return;
    setText(row.querySelector('.hk-meter-value'), liveText(p, meter));
    row
      .querySelector('.hk-meter-edit')
      ?.toggleAttribute('hidden', !canSetMeter(meter, stateOf(p, meter)));
  });
  p.shadowRoot?.querySelectorAll<HTMLElement>('.hk-rel[data-detail-kind="task"]').forEach((row) => {
    const task = p._tasks.find((x) => x.id === row.dataset.detailId);
    const chips = row.querySelector<HTMLElement>('.hk-chips');
    if (!task || !chips || task.recurrence_type !== 'sensor') return;
    const label = statusText(task, p._hass);
    if (chips.firstElementChild?.getAttribute('label') !== label) {
      chips.innerHTML = relatedTaskChip(p, task);
    }
  });
  if (p._isOpen('meter')) {
    // A load now would replace the field that the user types in.
    // A change of the meter or of a task can change what the value does. A question that
    // is on its way goes on: a fast meter would else never get an answer.
    const m = p._meterDialog;
    if (!m.asking && m.seen !== seenNow(p)) askPreview(p);
    paintDialog(p);
  }
}

function setText(el: Element | null | undefined, text: string): void {
  if (el && el.textContent !== text) el.textContent = text;
}

// ── the dialog ──────────────────────────────────────────────────────────────

export function emptyMeterDialog(): MeterDialogState {
  return { meter: null };
}

function openMeterDialog(p: PanelHost, meter: Meter, opener: HTMLElement): void {
  p._meterDialog = { meter, value: meterReading(meter, stateOf(p, meter)) };
  p._openOverlay('meter', opener);
  askPreview(p);
  p._render();
}

/** Forget the dialog. An answer that is still on its way finds no dialog to write to. */
function dropMeterDialog(p: PanelHost, keyboard?: boolean): void {
  window.clearTimeout(p._meterDialog.timer);
  p._meterDialog = emptyMeterDialog();
  p._closeOverlay('meter', keyboard);
}

function closeMeterDialog(p: PanelHost): void {
  dropMeterDialog(p);
  p._render();
}

/** Close the dialog because the user goes to another page, which renders itself. */
export function leaveMeterDialog(p: PanelHost): void {
  if (p._isOpen('meter')) dropMeterDialog(p, false);
}

/** The live state and limits of the meter, and the fingerprint of the tasks. */
function seenNow(p: PanelHost): string {
  const { meter } = p._meterDialog;
  if (!meter) return '';
  const live = [stateOf(p, meter)?.state, limitsOf(p, meter)];
  return `${JSON.stringify(live)}|${hkStateSignal(p._hass?.states)}`;
}

/**
 * Ask the backend what the value in the field does, after the field is still. The answer
 * to an older value is dropped. Until the answer comes, the last rows stay on the
 * page: dimmed after a change of the field, and as they are after a live change.
 */
function askPreview(p: PanelHost): void {
  const m = p._meterDialog;
  const meter = m.meter;
  if (!meter) return;
  window.clearTimeout(m.timer);
  const asked = (m.asked ?? 0) + 1;
  m.asked = asked;
  m.seen = seenNow(p);
  const value = m.value;
  if (value === undefined || checkDialog(p, m, meter).problem) {
    m.preview = undefined;
    m.previewError = undefined;
    m.waiting = false;
    m.asking = false;
    return;
  }
  m.asking = true;
  if (!m.preview && !m.previewError) m.waiting = true;
  m.timer = window.setTimeout(async () => {
    let preview: MeterDialogState['preview'];
    let error: string | undefined;
    try {
      m.seen = seenNow(p);
      preview = await withTimeout(
        api.previewMeter(p._hass as Hass, meter.entityId, meter.attribute, value),
        METER_PREVIEW_TIMEOUT_MS,
        () => new Error(t('meter.previewTimeout')),
      );
    } catch (err) {
      error = String((err as { message?: string })?.message || err);
    }
    if (p._meterDialog !== m || m.asked !== asked) return;
    m.preview = preview;
    m.previewError = error;
    m.waiting = false;
    m.asking = false;
    paintDialog(p);
    // The meter or a task changed while the question was on its way.
    if (m.seen !== seenNow(p)) askPreview(p);
  }, METER_PREVIEW_DELAY_MS);
}

/** What the dialog says about the value in its field. */
interface MeterCheck {
  /** Why the value cannot be set, or ''. */
  readonly problem: string;
  /** False also for the value that the meter has already. */
  readonly canSet: boolean;
}

function checkDialog(p: PanelHost, m: MeterDialogState, meter: Meter): MeterCheck {
  const state = stateOf(p, meter);
  if (!canSetMeter(meter, state)) {
    return { problem: t('meter.errUnavailable'), canSet: false };
  }
  const limits = limitsOf(p, meter);
  const problem = checkMeterValue(m.value, limits);
  if (problem) return { problem: problemText(p, problem, limits), canSet: false };
  return { problem: '', canSet: m.value !== meterReading(meter, state) };
}

/** Whether the value needs a second tap. Without an answer, nobody knows, so it does. */
function needsSecondTap(m: MeterDialogState): boolean {
  return !m.preview || m.preview.tasks.some(isRisky);
}

function problemText(p: PanelHost, problem: MeterProblem, limits: MeterLimits): string {
  if (problem.kind === 'number') return t('meter.errNumber');
  if (problem.kind === 'step') {
    return t('meter.errStep', {
      step: show(p, limits.step as number, limits),
      near: show(p, problem.near, limits),
    });
  }
  if (limits.max === undefined) return t('meter.errMin', { min: show(p, limits.min as number, limits) });
  if (limits.min === undefined) return t('meter.errMax', { max: show(p, limits.max, limits) });
  return t('meter.errRange', { min: show(p, limits.min, limits), max: show(p, limits.max, limits) });
}

function effectText(p: PanelHost, row: MeterPreviewTask, limits: MeterLimits): string {
  const { task, result } = row;
  if (result === 'due') return t('meter.dueNow');
  if (result === 'hold') return t('due.in_units', { value: `${row.hold_seconds} s` });
  if (result === 'complete') return t('due.completed');
  const dormant = result !== 'none' || (!task.next_due && task.enabled !== false);
  if (dormant && row.used !== null && row.target !== null) {
    return t('meter.used', {
      used: show(p, roundUsed(row.used, meterDecimals(limits)), limits),
      target: show(p, row.target, { base: 0 }, readingUnit(task, p._hass)),
    });
  }
  return statusText((dormant ? { ...task, next_due: undefined } : task) as Task, p._hass);
}

/** The warnings above the buttons. Each one names its tasks. */
function warnings(p: PanelHost, rows: MeterPreviewTask[], limits: MeterLimits): string[] {
  const lines: string[] = [];
  const named = (results: MeterPreviewTask['result'][]) =>
    rows.filter((row) => results.includes(row.result)).map((row) => row.task);
  const due = named(['due']);
  const clears = due.filter((task) => task.sensor?.clear_on_recover);
  const stays = due.filter((task) => !task.sensor?.clear_on_recover);
  if (stays.length) lines.push(t('meter.warnDue', { tasks: taskNames(stays) }));
  if (clears.length) lines.push(t('meter.warnDueClears', { tasks: taskNames(clears) }));
  const hold = named(['hold']);
  if (hold.length) lines.push(t('meter.warnHold', { tasks: taskNames(hold) }));
  for (const { task, result, time_due } of rows) {
    if (result !== 'time' || !task.sensor?.also_every || !time_due) continue;
    const { interval, unit } = task.sensor.also_every;
    const every = intervalText(interval, unit);
    const date = formatDate(new Date(time_due), p._lang());
    lines.push(`${task.name}: ${t('sensor.backstopAll', { every })} (${date})`);
  }
  for (const [result, key] of [
    ['low', 'meter.warnBelow'],
    ['restart', 'meter.warnRestart'],
  ] as const) {
    const tasks = named([result])
      .map((task) => {
        const start = show(p, Number(task.sensor?.baseline), limits, readingUnit(task, p._hass));
        return `${task.name} (${start})`;
      })
      .join(', ');
    if (tasks) lines.push(t(key, { tasks }));
  }
  return lines;
}

export function renderMeterDialog(p: PanelHost, host: HTMLElement): void {
  const m = p._meterDialog;
  const meter = m.meter;
  if (!meter) return;
  const { dialog, body, footer, mount } = makeDialog(
    t('meter.title', { name: meterName(p, meter) }),
    () => {
      if (p._isOpen('meter')) closeMeterDialog(p);
    },
  );
  const form = p._makeForm(
    [
      {
        name: 'meter_value',
        // No step and no limits here: the check below says what is wrong with a value.
        selector: {
          number: { mode: 'box', step: 'any', unit_of_measurement: meterUnit(p, meter) },
        },
      },
    ],
    { meter_value: m.value },
    (value) => {
      const raw = value.meter_value;
      m.value = raw == null || raw === '' ? undefined : Number(raw);
      m.confirmed = false;
      m.error = undefined;
      m.waiting = true;
      askPreview(p);
      paintDialog(p);
    },
  );
  const info = document.createElement('div');
  info.className = 'hk-meter-info';
  info.innerHTML = `
      <div class="hk-meter-now"></div>
      <div class="hk-meter-problem" role="alert"></div>
      <div class="hk-meter-effects"></div>
      <div class="hk-meter-alerts" role="status"></div>`;
  body.append(form, info);

  const primary = document.createElement('ha-button');
  primary.setAttribute('slot', 'primaryAction');
  primary.className = 'hk-meter-set';
  setBtnWeight(primary, 'primary');
  primary.addEventListener('click', (e) => {
    // The second click of a double-click is not a second decision.
    if ((e as MouseEvent).detail > 1) return;
    void submitMeter(p, m, meter);
  });
  footer.appendChild(primary);

  const cancel = document.createElement('ha-button');
  cancel.setAttribute('slot', 'secondaryAction');
  setBtnWeight(cancel, 'tertiary');
  cancel.textContent = t('btn.cancel');
  cancel.addEventListener('click', () => closeMeterDialog(p));
  footer.appendChild(cancel);

  mount();
  host.appendChild(dialog);
  paintDialog(p);
}

/** Write the check of the value into the open dialog. The field keeps the keyboard. */
function paintDialog(p: PanelHost): void {
  const m = p._meterDialog;
  const root = p.shadowRoot?.getElementById('hk-dialog-host');
  if (!m.meter || !root) return;
  const meter = m.meter;
  const limits = limitsOf(p, meter);
  const check = checkDialog(p, m, meter);

  const facts = [t('meter.now', { value: liveText(p, meter) })];
  if (limits.step !== undefined) facts.push(t('meter.step', { step: show(p, limits.step, limits) }));
  if (limits.min !== undefined && limits.max !== undefined) {
    facts.push(
      t('meter.range', { min: show(p, limits.min, limits), max: show(p, limits.max, limits) }),
    );
  }
  setText(root.querySelector('.hk-meter-now'), facts.join(' · '));
  setText(root.querySelector('.hk-meter-problem'), check.problem);

  const rows = m.preview?.tasks ?? [];
  const html = rows.length
    ? `<div class="hk-section">${escapeHTML(t('meter.effects'))}</div>` +
      rows
        .map(
          (row) =>
            `<div class="hk-detail-row"><span class="grow">${escapeHTML(row.task.name)}</span>` +
            `<span class="hk-meter-result${isRisky(row) ? ' risky' : ''}">${escapeHTML(
              effectText(p, row, limits),
            )}</span></div>`,
        )
        .join('')
    : '';
  const effects = root.querySelector('.hk-meter-effects');
  setHtml(effects, html);
  effects?.setAttribute('aria-busy', String(Boolean(m.waiting)));

  const risky = check.canSet && needsSecondTap(m);
  const alert = (type: string, text: string) =>
    `<ha-alert alert-type="${type}">${escapeHTML(text)}</ha-alert>`;
  const others = m.preview?.others ?? [];
  const alerts =
    (risky ? warnings(p, rows, limits) : []).map((line) => alert('warning', line)).join('') +
    (m.previewError ? alert('warning', t('meter.previewFailed', { message: m.previewError })) : '') +
    (others.length ? alert('info', t('meter.alsoUsedBy', { tasks: taskNames(others) })) : '') +
    (m.error ? alert('error', m.error) : '');
  // A live change can bring a new warning. It asks for a new second tap.
  if (setHtml(root.querySelector('.hk-meter-alerts'), alerts)) m.confirmed = false;

  const button = root.querySelector('.hk-meter-set');
  button?.toggleAttribute('disabled', !check.canSet || Boolean(m.busy) || Boolean(m.waiting));
  setText(button, t(risky && m.confirmed ? 'meter.setAnyway' : 'meter.set'));
}

/** Set the content of *el* if *html* differs from the last one. True if it did. */
function setHtml(el: (Element & { hkHtml?: string }) | null, html: string): boolean {
  if (!el || (el.hkHtml ?? '') === html) return false;
  el.hkHtml = html;
  el.innerHTML = html;
  return true;
}

async function submitMeter(p: PanelHost, m: MeterDialogState, meter: Meter): Promise<void> {
  const hass = p._hass;
  const check = checkDialog(p, m, meter);
  if (!hass || !check.canSet || m.waiting || m.value === undefined) return;
  if (!m.confirmed && needsSecondTap(m)) {
    m.confirmed = true;
    paintDialog(p);
    return;
  }
  const value = m.value;
  const name = meterName(p, meter);
  const shown = show(p, value, limitsOf(p, meter), meterUnit(p, meter));
  await guardWrite(m, async () => {
    m.error = undefined;
    paintDialog(p);
    try {
      await withTimeout(
        api.setMeterValue(hass, meter.entityId, value),
        METER_CALL_TIMEOUT_MS,
        () => new Error(t('meter.timeout')),
      );
      // The entity of a device can answer later, so this says that the value was sent.
      // The row shows the state that the entity has.
      toast(p, t('meter.sent', { name, value: shown }));
      if (p._meterDialog === m) closeMeterDialog(p);
    } catch (err) {
      const message = t('meter.refused', {
        message: String((err as { message?: string })?.message || err),
      });
      toast(p, message);
      m.error = message;
    }
  });
  if (p._meterDialog === m) paintDialog(p);
}
