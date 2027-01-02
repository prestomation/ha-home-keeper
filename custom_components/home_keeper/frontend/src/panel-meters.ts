/**
 * The Meters card on the Tasks tab of an appliance, and the dialog that sets a meter.
 *
 * The value goes through the native `set_value` action of the entity, on the user's own
 * connection, so Home Assistant checks the permission. Home Keeper stores nothing. The
 * rules (which entity, which value, what it does to each task) are in `meters.ts`.
 *
 * Both the card and the dialog show live states. A state push does not render the panel,
 * so `patchMeters` writes the new texts in place. It changes no task and no entity.
 */

import * as api from './api';
import { makeDialog } from './dialogs';
import { t } from './i18n';
import {
  canSetMeter,
  checkMeterValue,
  decimals,
  isRisky,
  meterDecimals,
  meterEffect,
  meterLimits,
  meterReading,
  metersFor,
  startsCountAgain,
  type Meter,
  type MeterEffect,
  type MeterLimits,
  type MeterProblem,
} from './meters';
import type { PanelHost } from './panel-host';
import type { MeterDialogState } from './panel-types';
import type { Asset, HassEntity, Task } from './types';
import {
  btnAttrs,
  countedProgress,
  escapeHTML,
  guardWrite,
  intervalText,
  readingUnit,
  setBtnWeight,
  statusChipHtml,
  statusText,
  tasksForAsset,
  toast,
  withTimeout,
} from './utils';

/** How long the dialog waits for the answer of Home Assistant. */
export const METER_CALL_TIMEOUT_MS = 15_000;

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
  const text = new Intl.NumberFormat(p._lang() || undefined, {
    maximumFractionDigits: digits,
  }).format(value);
  return unit ? `${text} ${unit}` : text;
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
          <div class="hk-meter-row" data-meter="${key}" data-reading="${
            meterReading(meter, stateOf(p, meter)) ?? ''
          }">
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

function taskNames(tasks: Task[]): string {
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

/** Write the live values into the card, the related tasks below it and the dialog. */
export function patchMeters(p: PanelHost): void {
  const card = p.shadowRoot?.querySelector('.hk-meters');
  const asset = card && p._assets.find((a) => a.id === p._detail?.id);
  if (!card || !asset) return;
  const meters = assetMeters(p, asset);
  let restarted = false;
  card.querySelectorAll<HTMLElement>('.hk-meter-row').forEach((row) => {
    const meter = meters.find((m) => m.key === row.dataset.meter);
    if (!meter) return;
    const reading = meterReading(meter, stateOf(p, meter));
    const prev = row.dataset.reading ? Number(row.dataset.reading) : undefined;
    row.dataset.reading = String(reading ?? '');
    restarted ||= startsCountAgain(meter, prev, reading);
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
    if (restarted) p._meterDialog.stale = true;
    paintDialog(p);
  } else if (restarted) void p._refresh();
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
  p._render();
}

function closeMeterDialog(p: PanelHost): void {
  const { stale } = p._meterDialog;
  p._meterDialog = emptyMeterDialog();
  p._closeOverlay('meter');
  p._render();
  if (stale) void p._refresh();
}

/** What the dialog says about the value in its field. */
interface MeterCheck {
  /** Why the value cannot be set, or ''. */
  readonly problem: string;
  /** False also for the value that the meter has already. */
  readonly canSet: boolean;
  readonly effects: { readonly task: Task; readonly effect: MeterEffect }[];
}

function checkDialog(p: PanelHost, m: MeterDialogState, meter: Meter): MeterCheck {
  const state = stateOf(p, meter);
  if (!canSetMeter(meter, state)) {
    return { problem: t('meter.errUnavailable'), canSet: false, effects: [] };
  }
  const limits = limitsOf(p, meter);
  const problem = checkMeterValue(m.value, limits);
  if (problem) return { problem: problemText(p, problem, limits), canSet: false, effects: [] };
  const next = m.value as number;
  const now = meterReading(meter, state);
  return {
    problem: '',
    canSet: next !== now,
    effects: meter.tasks.map((task) => ({ task, effect: meterEffect(task, now, next, Date.now()) })),
  };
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

function effectText(p: PanelHost, task: Task, effect: MeterEffect, limits: MeterLimits): string {
  const unit = readingUnit(task, p._hass);
  switch (effect.kind) {
    case 'due':
      if (effect.unsure) return statusText(task, p._hass);
      return effect.hold ? t('due.in_units', { value: `${effect.hold} s` }) : t('meter.dueNow');
    case 'released':
      return statusText({ ...task, next_due: undefined }, p._hass);
    case 'cleared':
      return t('due.completed');
    case 'used':
    case 'below':
      if (effect.kind === 'below' && effect.armed) return statusText(task, p._hass);
      return t('meter.used', {
        used: show(p, effect.kind === 'used' ? effect.used : 0, limits),
        target: show(p, effect.target, { base: 0 }, unit),
      });
    default:
      return statusText(task, p._hass);
  }
}

/** The warnings above the buttons. Each one names its tasks. */
function warnings(p: PanelHost, check: MeterCheck, limits: MeterLimits): string[] {
  const lines: string[] = [];
  const dueTasks = (unsure: boolean): Task[] =>
    check.effects
      .filter((e) => e.effect.kind === 'due' && Boolean(e.effect.unsure) === unsure)
      .map((e) => e.task);
  const due = dueTasks(false);
  const unsure = dueTasks(true);
  const clears = due.filter((task) => task.sensor?.clear_on_recover);
  const stays = due.filter((task) => !task.sensor?.clear_on_recover);
  if (stays.length) lines.push(t('meter.warnDue', { tasks: taskNames(stays) }));
  if (clears.length) lines.push(t('meter.warnDueClears', { tasks: taskNames(clears) }));
  if (unsure.length) lines.push(t('meter.warnUnsure', { tasks: taskNames(unsure) }));
  for (const { task, effect } of check.effects) {
    if (effect.kind === 'used' && effect.timed && task.sensor?.also_every) {
      const { interval, unit } = task.sensor.also_every;
      const every = intervalText(interval, unit);
      lines.push(`${task.name}: ${t('sensor.backstopAll', { every })}`);
    }
  }
  for (const restarts of [false, true]) {
    const below = check.effects.flatMap(({ task, effect }) =>
      effect.kind === 'below' && !effect.armed && effect.restarts === restarts
        ? [`${task.name} (${show(p, effect.start, limits, readingUnit(task, p._hass))})`]
        : [],
    );
    if (below.length) {
      lines.push(t(restarts ? 'meter.warnRestart' : 'meter.warnBelow', { tasks: below.join(', ') }));
    }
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

  const effects = check.effects.length
    ? `<div class="hk-section">${escapeHTML(t('meter.effects'))}</div>` +
      check.effects
        .map(
          ({ task, effect }) =>
            `<div class="hk-detail-row"><span class="grow">${escapeHTML(task.name)}</span>` +
            `<span class="hk-meter-result${isRisky(effect) ? ' risky' : ''}">${escapeHTML(
              effectText(p, task, effect, limits),
            )}</span></div>`,
        )
        .join('')
    : '';
  setHtml(root.querySelector('.hk-meter-effects'), effects);

  const risky = check.canSet && check.effects.some((e) => isRisky(e.effect));
  const alerts =
    (risky ? warnings(p, check, limits) : [])
      .map((line) => `<ha-alert alert-type="warning">${escapeHTML(line)}</ha-alert>`)
      .join('') +
    (m.error ? `<ha-alert alert-type="error">${escapeHTML(m.error)}</ha-alert>` : '');
  // A live change can bring a new warning. It asks for a new second tap.
  if (setHtml(root.querySelector('.hk-meter-alerts'), alerts)) m.confirmed = false;

  const button = root.querySelector('.hk-meter-set');
  button?.toggleAttribute('disabled', !check.canSet || Boolean(m.busy));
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
  if (!hass || !check.canSet || m.value === undefined) return;
  if (!m.confirmed && check.effects.some((e) => isRisky(e.effect))) {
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
