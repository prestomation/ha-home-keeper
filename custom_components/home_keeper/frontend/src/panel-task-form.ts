/**
 * The task edit drawer: the form itself, the option lists its pickers are scoped to
 * (an appliance's consumables, the documents a card may link), and the live hint strip
 * that answers "what did I just build?" without a re-render.
 *
 * `drawerHead` — the fixed top bar with Close, the title, Cancel and the commit — is
 * exported because the appliance drawer wears the same one; the two forms differ
 * below it, not above it.
 *
 * The form's *lifecycle* (open, close, submit) stays on the panel: it is entangled
 * with navigation, the pending-edit dance across a route change, and the drawer's
 * modality. This module renders and reads; `p._submitForm` / `p._closeForm` decide.
 *
 * Free functions over a `PanelHost` (see `panel-host.ts`), except `drawerHead`, which
 * is a pure builder of its arguments.
 */

import {
  DEFAULT_BACKSTOP_INTERVAL,
  MAX_SEASON_WINDOWS,
  cardLinkTokens,
  consumableLinkTokens,
  consumableOptionsFor,
  consumableQtyField,
  daysInMonth,
  formRecurrenceSummary,
  isConsumableQtyField,
  pickFormData,
  seasonCount,
  sensorHintText,
  sensorLive,
  taskFormData,
  taskFormSchemaKey,
  taskSchemaSections,
} from './forms';
import { actionEntity, actionText, suggestedAction } from './completion-action';
import { t } from './i18n';
import { isManagedOrphan } from './panel-chips';
import { confirmDestructive } from './panel-dialogs';
import { setIcon } from './panel-history';
import { applyRuleChange, previewLine, ruleControls, schedulePreview } from './panel-rule';
import type { PanelHost } from './panel-host';
import { formPhotosSection } from './panel-task-photos';
import { MDI_CLOSE, SENSOR_DOCS_URL } from './panel-icons';
import { isDisplayableDocument, documentLabel } from './documents';
import type { HaFormElement } from './forms';
import type { Asset, PartLink, Task } from './types';
import {
  assetTitle,
  assetsForTask,
  consumableLinks,
  escapeHTML,
  formatQuantity,
  safeHref,
  setBtnWeight,
  partLinksToShow,
  urlHost,
  isBuyTask,
  taskDeleteBody,
  taskHomeName,
} from './utils';

/**
 * One active-season window: a numbered heading, Remove when there is more than one
 * window, the window's own `ha-form`, and — under the last one — Add another season.
 *
 * The windows are a list the user grows and shrinks, and `ha-form` owns its rows and
 * offers no slot between them, so the chrome that edits the list lives out here.
 */
function seasonWindow(
  p: PanelHost,
  index: number,
  count: number,
  form: HTMLElement,
): HTMLElement {
  const wrap = document.createElement('div');
  wrap.className = 'hk-season-window';
  const head = document.createElement('div');
  head.className = 'hk-eyebrow hk-form-section hk-season-head';
  const label = document.createElement('span');
  label.textContent = t('season.window', { n: String(index) });
  head.appendChild(label);
  if (count > 1) {
    const remove = document.createElement('ha-button');
    remove.setAttribute('appearance', 'plain');
    remove.className = 'hk-season-remove';
    remove.id = `hk-season-remove-${index}`;
    remove.textContent = t('season.remove');
    // "Remove" alone is ambiguous once there are several windows, so the accessible
    // name names the window it removes.
    remove.setAttribute(
      'aria-label',
      `${t('season.remove')} — ${t('season.window', { n: String(index) })}`,
    );
    remove.addEventListener('click', () => removeSeasonWindow(p, index));
    head.appendChild(remove);
  }
  wrap.append(head, form);
  if (index === count && count < MAX_SEASON_WINDOWS) {
    const add = document.createElement('ha-button');
    add.setAttribute('appearance', 'plain');
    add.className = 'hk-season-add';
    add.id = 'hk-season-add';
    add.textContent = t('season.add');
    add.addEventListener('click', () => addSeasonWindow(p));
    wrap.appendChild(add);
  }
  return wrap;
}

/** Add a window (April through September until edited) and show it. */
function addSeasonWindow(p: PanelHost): void {
  const count = seasonCount(p._edit.task ?? {});
  if (count >= MAX_SEASON_WINDOWS) return;
  (p._edit.task as Record<string, unknown>).season_count = count + 1;
  p._render();
}

/**
 * Drop window *index*, shifting the ones after it down so the form's flat fields
 * stay a dense 1..n run. Renumbering rather than leaving a hole is what keeps a
 * removed middle window from reappearing as the last one on the next render.
 */
function removeSeasonWindow(p: PanelHost, index: number): void {
  const count = seasonCount(p._edit.task ?? {});
  if (count <= 1) return;
  const task = p._edit.task as Record<string, unknown>;
  const parts = ['start_month', 'start_day', 'end_month', 'end_day'];
  for (let i = index; i < count; i++) {
    for (const part of parts) task[`season_${i}_${part}`] = task[`season_${i + 1}_${part}`];
  }
  for (const part of parts) delete task[`season_${count}_${part}`];
  task.season_count = count - 1;
  p._render();
}

/**
 * A season end sitting on the last day of its month follows the month when the
 * month changes: "through September" picked as December means the 31st, not the
 * 30th it would keep if the day were left where it was. A day the user chose
 * mid-month is theirs and is left alone.
 */
function seasonMonthEndFollow(
  p: PanelHost,
  value: Record<string, unknown>,
): Record<string, number> {
  const prev = (p._edit.task ?? {}) as Record<string, unknown>;
  const follow: Record<string, number> = {};
  for (const key of Object.keys(value)) {
    const match = /^season_(\d+)_end_month$/.exec(key);
    if (!match) continue;
    const dayKey = `season_${match[1]}_end_day`;
    const prevMonth = Number(prev[key]);
    // Every event carries the whole section, so the month is in here even when the
    // day is what changed — only an actual move of the month follows.
    if (!prevMonth || Number(value[key]) === prevMonth) continue;
    if (Number(prev[dayKey]) !== daysInMonth(prevMonth)) continue;
    follow[dayKey] = daysInMonth(Number(value[key]));
  }
  return follow;
}

/** Appliances associated with a task's attached device (its own or related),
 *  strongest claim first — `assetsForTask` without the consumable link. */
function assetsForDevice(p: PanelHost, deviceId?: string | null): Asset[] {
  return assetsForTask({ device_id: deviceId }, p._assets);
}

/**
 * `asset_id:part_id` options for the task form's consumable picker: the consumables
 * of the appliance the task is attached to (its device), plus every part the task
 * links now. So a link to another appliance shows by name, and a task with links but
 * no device still shows the picker. Empty when there is neither (the picker hides).
 */
export function consumableOptions(p: PanelHost, task: Partial<Task>): { value: string; label: string }[] {
  return consumableOptionsFor(assetsForDevice(p, task.device_id), p._assets, consumableLinks(task));
}


/**
 * What the completion action will do, below its picker, with a 1-tap offer of the
 * task's own sensor and a link to the script editor. A user who is not an admin gets
 * the text only, because the picker is not in that form.
 */
function actionNote(p: PanelHost): HTMLElement {
  const note = document.createElement('div');
  note.className = 'hk-action-note';
  note.id = 'hk-action-note';
  fillActionNote(p, note);
  return note;
}

/** Write the note for the present choice. An edit calls it with no new render. */
function fillActionNote(p: PanelHost, box?: HTMLElement): void {
  const note = box ?? p.shadowRoot?.getElementById('hk-action-note');
  if (!note) return;
  const task = p._edit.task ?? {};
  const entity = actionEntity(task);
  const readOnly = p._readOnly();
  const suggested = readOnly ? '' : suggestedAction(task);
  const what = entity
    ? `<div><b>${escapeHTML(t('afterDone.when', { action: actionText(entity, p._hass) }))}</b></div>
       <div class="who">${escapeHTML(t(readOnly ? 'afterDone.adminOnly' : 'afterDone.who'))}</div>`
    : '';
  const offer = suggested
    ? `<ha-button class="hk-action-suggest" id="hk-action-suggest">${escapeHTML(
        actionText(suggested, p._hass),
      )}</ha-button>`
    : '';
  const script = readOnly
    ? ''
    : `<a class="hk-action-script" href="/config/script/edit/new" target="_blank" rel="noopener">${escapeHTML(
        t('afterDone.script'),
      )}</a>`;
  note.innerHTML = `${what}${offer || script ? `<div class="links">${offer}${script}</div>` : ''}`;
  const button = note.querySelector('#hk-action-suggest');
  if (button) {
    setBtnWeight(button as HTMLElement, 'secondary');
    button.addEventListener('click', () => {
      (p._edit.task as Record<string, unknown>).completion_action = suggested;
      p._render();
    });
  }
}

/** The form's schema key with the consumable picks left out. */
function schemaKeyBesideLinks(task: Partial<Task>): string {
  return taskFormSchemaKey({ ...task, consumable_links: [] });
}

/**
 * Set the new amount fields on the form that holds the consumable picker, in place.
 * `ha-form` keeps the element of each row that stays, so the picker keeps the focus.
 * False when there is no such form, and the caller renders the whole drawer.
 */
function refreshConsumableFields(p: PanelHost): boolean {
  const task = p._edit.task ?? {};
  const section = taskSchemaSections(
    task,
    consumableOptions(p, task),
    documentOptions(p, task),
    p._tags,
    { readOnly: p._readOnly() },
  ).find((s) => s.fields.some((f) => f.name === 'consumable_links'));
  const form = section
    ? (p.shadowRoot?.getElementById(`hk-task-form-${section.key}`) as HaFormElement | null)
    : null;
  if (!section || !form) return false;
  form.schema = section.fields;
  form.data = pickFormData(taskFormData(task), section.fields);
  return true;
}

/**
 * `asset_id:entry_id` options for the task form's "Links to show on card" picker:
 * every appliance document — an external **link** (kind `link`) or an **uploaded
 * file** (kind `file`, e.g. a PDF manual) — plus every metadata link (type `link`)
 * on the appliance(s) the task is associated with. The card resolves the chosen
 * pairs live (a file opens via a signed URL minted on click). Empty (the picker
 * then hides) when the task touches no appliance or none of them carry a document.
 */
export function documentOptions(p: PanelHost, task: Partial<Task>): { value: string; label: string }[] {
  const assets = assetsForTask(task, p._assets);
  const multi = assets.length > 1; // disambiguate by appliance only when needed
  const options: { value: string; label: string }[] = [];
  for (const asset of assets) {
    for (const doc of asset.documents ?? []) {
      if (!doc.id || !isDisplayableDocument(doc)) continue;
      const label = documentLabel(doc);
      options.push({
        value: `${asset.id}:${doc.id}`,
        label: multi ? `${asset.name} · ${label}` : label,
      });
    }
    for (const meta of asset.metadata ?? []) {
      if (meta.type !== 'link' || !meta.value || !meta.id) continue;
      options.push({
        value: `${asset.id}:${meta.id}`,
        label: multi ? `${asset.name} · ${meta.label}` : meta.label,
      });
    }
  }
  return options.sort((a, b) => a.label.localeCompare(b.label));
}

/** Resolve each of a task's part links to a "Appliance · Part · In stock: N" detail
 *  line, 1 line per part (#493). HTML — the part name is a clickable link to its
 *  product page when it has a `url`, same anchor pattern as the appliance's
 *  parts-list read view. The appliance name opens the part on its appliance page,
 *  as the part chip does. Empty when no linked part still exists. */
export function consumableLinkLabel(p: PanelHost, task: Task): string {
  return partLinksToShow(task)
    // A buy reminder gives its store link on the Store row, so the name is plain here.
    .map((link) => partLinkLine(p, link, !isBuyTask(task)))
    .filter(Boolean)
    .join('<br>');
}

/** The "Store" row of a buy reminder: the part name as a link to its store page, and
 *  the host name beside it in grey. HTML. Empty when no linked part has a link. */
export function storeLinkLabel(p: PanelHost, task: Task): string {
  if (!isBuyTask(task)) return '';
  return partLinksToShow(task)
    .map((link) => {
      const part = p._assets.find((a) => a.id === link.asset_id)?.parts?.find((x) => x.id === link.part_id);
      if (!part?.url) return '';
      const host = urlHost(part.url);
      return `<a href="${safeHref(part.url)}" target="_blank" rel="noopener noreferrer">${escapeHTML(
        part.name,
      )}</a>${host ? ` <span class="hk-store-host">${escapeHTML(host)}</span>` : ''}`;
    })
    .filter(Boolean)
    .join('<br>');
}

function partLinkLine(p: PanelHost, part: PartLink, linkPart = true): string {
  const asset = p._assets.find((a) => a.id === part.asset_id);
  const linked = asset?.parts?.find((x) => x.id === part.part_id);
  if (!asset || !linked) return '';
  const stock =
    linked.stock != null
      ? ` · ${escapeHTML(
          t(
            linked.reorder_at != null && linked.stock <= linked.reorder_at
              ? 'part.lowStock'
              : 'part.inStock',
            { n: formatQuantity(linked.stock, linked.stock_unit) },
          ),
        )}`
      : '';
  const name = linked.url && linkPart
    ? `<a href="${safeHref(linked.url)}" target="_blank" rel="noopener noreferrer">${escapeHTML(linked.name)}</a>`
    : escapeHTML(linked.name);
  const href = p._hrefFor({
    view: 'appliances',
    detail: { kind: 'asset', id: asset.id, tab: 'parts', part: linked.id },
  });
  // The title the appliance shows everywhere else. An appliance on an existing device
  // can have no name, and the link then had no text to tap (F07-11).
  const title = assetTitle(asset, p._hass?.devices);
  const owner = linked.id
    ? `<a class="hk-part-link" href="${escapeHTML(href)}" data-asset-id="${escapeHTML(
        asset.id,
      )}" data-part-id="${escapeHTML(linked.id)}">${escapeHTML(title)}</a>`
    : escapeHTML(title);
  return `${owner} · ${name}${stock}`;
}

/**
 * Refresh the task form's live copy in place (no re-render → keeps input focus).
 *
 * Two pieces: the sensor primer (only on sensor tasks, explains the baseline model)
 * and the rule summary above the submit button (every task kind). Both are pure
 * text derived from the current edit state, so this runs on any field change.
 */
function updateFormHints(p: PanelHost, box?: HTMLElement): void {
  // `box` is passed while the form is still being assembled (before it's in the
  // shadow root); afterwards we look it up. Same code either way, so the first
  // paint and every keystroke can't disagree about what the strip says.
  const root: ParentNode | null | undefined =
    box ?? p.shadowRoot?.querySelector('.hk-form-summary');
  if (!root) return;
  const task = p._edit.task || {};

  const value = root.querySelector('#hk-form-summary-value') as HTMLElement | null;
  const ruleText = formRecurrenceSummary(task);
  if (value) value.textContent = ruleText;

  const detail = root.querySelector('#hk-sensor-hint') as HTMLElement | null;
  const detailText =
    task.recurrence_type === 'sensor' ? sensorHintText(task, sensorLive(p._hass, task)) : '';
  if (detail) {
    detail.textContent = detailText;
    detail.style.display = detailText ? '' : 'none';
  }

  // Hide the whole strip only when it has nothing at all to say — a form with a
  // recurrence type but no sensor detail still shows its rule.
  (root as HTMLElement).style.display = ruleText || detailText ? '' : 'none';
}

/**
 * The drawer's fixed top bar: close, the form's title and what it is editing, then
 * Cancel and the primary commit. Both forms use it, so Save sits in the same place
 * whichever one is open, and neither has to scroll to reach it.
 *
 * The commit and dismiss buttons keep the ids they have always carried
 * (`f-save`/`f-cancel` for a task, `a-save`/`a-cancel` for an appliance) — they
 * moved from the bottom of the form to the top of the drawer, but they are the
 * same controls.
 */
export function drawerHead(
  title: string,
  subtitle: string,
  saveLabel: string,
  onSave: (button: Element) => void,
  onCancel: () => void,
  ids: { save: string; cancel: string },
  helpUrl?: string,
): HTMLElement {
  const head = document.createElement('div');
  head.className = 'hk-drawer-head';
  const close = document.createElement('ha-icon-button');
  close.className = 'hk-drawer-close';
  close.id = 'hk-drawer-close';
  close.setAttribute('label', t('btn.close'));
  close.addEventListener('click', onCancel);
  setIcon(close, MDI_CLOSE);
  const titles = document.createElement('div');
  titles.className = 'hk-drawer-titles';
  const help = helpUrl
    ? `<a class="hk-form-help" href="${helpUrl}" target="_blank" rel="noopener noreferrer" title="${escapeHTML(
        t('help.docsLink'),
      )}" aria-label="${escapeHTML(t('help.docsLink'))}"><ha-icon icon="mdi:help-circle-outline"></ha-icon></a>`
    : '';
  titles.innerHTML =
    `<div class="hk-drawer-title">${escapeHTML(title)}${help}</div>` +
    (subtitle ? `<div class="hk-drawer-sub">${escapeHTML(subtitle)}</div>` : '');
  const cancel = document.createElement('ha-button');
  cancel.id = ids.cancel;
  setBtnWeight(cancel, 'tertiary');
  cancel.textContent = t('btn.cancel');
  cancel.addEventListener('click', onCancel);
  const save = document.createElement('ha-button');
  setBtnWeight(save, 'primary');
  save.id = ids.save;
  save.textContent = saveLabel;
  save.addEventListener('click', () => onSave(save));
  head.append(close, titles, cancel, save);
  return head;
}

export function renderTaskForm(p: PanelHost, host: HTMLElement): void {
  const task = p._edit.task || {};
  const card = document.createElement('ha-card');
  card.className = 'hk-form-card';
  card.id = 'hk-form';
  card.appendChild(
    drawerHead(
      task.id ? t('form.task.edit') : t('form.task.new'),
      String(task.name ?? ''),
      task.id ? t('btn.save') : t('btn.create'),
      (b) => void p._submitForm(b),
      () => p._closeForm(),
      { save: 'f-save', cancel: 'f-cancel' },
      SENSOR_DOCS_URL,
    ),
  );
  const inner = document.createElement('div');
  inner.className = 'hk-form-inner';

  // Sensor-based tasks have no clock cadence — a short primer (with a docs link)
  // explains the baseline/reset model the fields below can't convey on their own.
  if (task.recurrence_type === 'sensor') {
    const intro = document.createElement('div');
    intro.className = 'hk-settings-intro';
    intro.innerHTML = t('help.sensor.section', { url: SENSOR_DOCS_URL });
    inner.appendChild(intro);
  }

  const onChange = (value: Record<string, unknown>): void => {
      // Which fields the form shows, before this edit — normalized through
      // `taskFormData` so a default the form seeded can't read as a change (see
      // `taskFormSchemaKey`). Anything else, a typed character included, leaves it
      // untouched and must never reach `_render()`.
      const prevSchemaKey = taskFormSchemaKey(p._edit.task ?? {});
      const prevOtherKey = schemaKeyBesideLinks(p._edit.task ?? {});
      const prevDevice = p._edit.task?.device_id ?? '';
      // The form is rendered as one `ha-form` per section, so an event carries only
      // the section that changed. Every rule below therefore has to ask whether the
      // field it cares about is even in this snapshot: an unconditional read would
      // see `undefined` for a field in another section and "correct" it. Typing in
      // the name box would have reset the cadence interval to 1 that way.
      const has = (key: string): boolean => key in value;
      p._edit.task = {
        ...p._edit.task,
        ...value,
        ...(has('interval') ? { interval: Number(value.interval) || 1 } : {}),
        ...seasonMonthEndFollow(p, value),
      } as Partial<Task>;
      p._edit.error = undefined;
      // A part taken off the consumable list forgets its amount, so it does not come
      // back if the part is added again. Null, not absent: absent reads the stored one.
      if (has('consumable_links')) {
        const picked = new Set(consumableLinkTokens(p._edit.task).map(consumableQtyField));
        for (const key of Object.keys(p._edit.task)) {
          if (isConsumableQtyField(key) && !picked.has(key)) {
            (p._edit.task as Record<string, unknown>)[key] = null;
          }
        }
      }
      // A fixed task's Repeats, Every, day buttons and rule text are views of one
      // stored rule; this keeps them in step without a re-render (see panel-rule.ts).
      applyRuleChange(p, value);
      // Refresh the notes preview in place — a re-render here would drop focus from
      // the textarea mid-word.
      if (has('notes')) p._taskNotePreview?.update(String(value.notes ?? ''));
      if (has('completion_action') || has('sensor_entity_id')) fillActionNote(p);
      // Changing the attached device re-scopes the consumable picker; drop an unsaved
      // pick of a part of the old appliance that the new one does not offer. A saved
      // link stays, because the picker always offers it. Both sides are normalized to '' so a cleared picker (null
      // vs. undefined vs. absent) doesn't look like a change on an unrelated edit.
      if (has('device_id') && (value.device_id ?? '') !== prevDevice) {
        const offered = (task: Partial<Task>): Set<string> =>
          new Set(consumableOptions(p, task).map((o) => o.value));
        const now = offered(p._edit.task);
        const before = offered({ ...p._edit.task, device_id: prevDevice || null });
        (p._edit.task as Record<string, unknown>).consumable_links = consumableLinkTokens(
          p._edit.task,
        ).filter((tok) => now.has(tok) || !before.has(tok));
        // The card-link picker is likewise device-scoped — drop chosen links that
        // no longer resolve to the newly-attached appliance.
        const docOpts = documentOptions(p, p._edit.task);
        (p._edit.task as Record<string, unknown>).card_links = cardLinkTokens(
          p._edit.task,
        ).filter((tok) => docOpts.some((o) => o.value === tok));
      }
      // Picking a meter entity prefills the unit label from the entity itself, so
      // "300" reads as "300 h" without anyone typing it. Only when still blank —
      // a label the user (or a managing integration) chose is never overwritten.
      if (
        has('sensor_unit') &&
        p._edit.task?.recurrence_type === 'sensor' &&
        !String(value.sensor_unit ?? '').trim()
      ) {
        const live = sensorLive(p._hass, p._edit.task);
        if (live.unit) {
          (p._edit.task as Record<string, unknown>).sensor_unit = live.unit;
        }
      }
      // Switching the time backstop on with a blank or zeroed interval seeds a
      // working default, so the three fields it reveals describe a real rule
      // immediately instead of sitting at "every 0" and being silently dropped.
      if (
        has('sensor_backstop_on') &&
        Boolean(value.sensor_backstop_on) &&
        !(Number((p._edit.task as Record<string, unknown>).sensor_also_every) > 0)
      ) {
        (p._edit.task as Record<string, unknown>).sensor_also_every =
          DEFAULT_BACKSTOP_INTERVAL;
      }
      // The recurrence type (cadence/sensor fields), the sensor mode (usage vs.
      // threshold vs. state), the time-backstop switch (which reveals or hides its
      // three fields), the bound entity's binary-ness (which swaps the state
      // control), and the attached device (which scopes the consumable picker) each
      // toggle the visible schema -> re-render. Read off the merged state, so it and
      // the "before" key above are the same shape through the same normalizer.
      //
      // A consumable pick changes only the amount fields under the picker. Those are
      // set in place on the picker's own form, so the keyboard stays in the picker.
      if (taskFormSchemaKey(p._edit.task ?? {}) !== prevSchemaKey) {
        const onlyLinks = schemaKeyBesideLinks(p._edit.task ?? {}) === prevOtherKey;
        if (!onlyLinks || !refreshConsumableFields(p)) p._render();
        else updateFormHints(p);
      } else {
        // The edit didn't change the visible schema, so refresh the live copy in
        // place — a full re-render would drop focus from the box being typed in, and
        // Home Assistant's global one-letter shortcuts would then swallow the rest of
        // the word (`d` device search, `a` Assist, `e`/`c` quick bar, `m` my-link).
        // Every task kind, not just sensor: the rule summary above the submit
        // button has to track an interval or a unit change too.
        updateFormHints(p);
      }
  };

  // One `ha-form` per section, under its own heading. `ha-form` renders its rows
  // into its own shadow root and offers no slot between them, so a heading between
  // two fields is only reachable by splitting the schema — which is why
  // `taskSchemaSections` exists. `hk-task-form` stays on a wrapper around them all,
  // so every `#hk-task-form <selector>` that looked inside the form still resolves.
  const formData = taskFormData(task);
  const sections = taskSchemaSections(
    task,
    consumableOptions(p, task),
    documentOptions(p, task),
    p._tags,
    { readOnly: p._readOnly() },
  );
  // The form seeds defaults the edit state does not carry — a fresh sensor task
  // shows "on" as the state it waits for, without that ever having been typed.
  // While the form was a single `ha-form` those seeds reached the edit state on the
  // next change of any field, because the event carried the whole form. Now that
  // each section emits only its own fields, a seed would arrive only if the user
  // happened to touch the section holding it — so the rule summary described a
  // sensor task "changing to " nothing, and a save would have written that.
  // Adopting them here keeps the promise that what the form shows is what saving
  // writes. Keys already in the edit state win, so a value cleared on purpose is
  // not seeded back.
  const offered = pickFormData(
    formData,
    sections.flatMap((s) => s.fields),
  );
  p._edit.task = { ...offered, ...(p._edit.task ?? {}) } as Partial<Task>;

  const formWrap = document.createElement('div');
  formWrap.id = 'hk-task-form';
  let dependentBody: HTMLElement | null = null;
  for (const section of sections) {
    if (!section.fields.length) continue;
    if (!section.dependent) dependentBody = null;
    // Each section is seeded with *only* its own fields. `ha-form` emits its whole
    // `data` object on every change, so seeding each section with the full form
    // would have every section re-asserting a snapshot of the others taken when it
    // was built — typing a name and then changing the recurrence would put the name
    // back to what it was before the first keystroke.
    const form = p._makeForm(section.fields, pickFormData(formData, section.fields), onChange);
    form.id = `hk-task-form-${section.key}`;
    // Muted per-field helper text under each field (keyed `help.<field>`); returns
    // '' where no string is authored, so helpers appear only where we wrote them.
    // Every on a fixed schedule counts between schedule dates, not completions.
    const fixed = formData.recurrence_type === 'fixed';
    form.computeHelper = (s: { name: string }): string => {
      if (!s.name) return '';
      // Every part's amount field shares 1 helper.
      const name = isConsumableQtyField(s.name) ? 'consumable_quantity' : s.name;
      const key = fixed && name === 'interval' ? 'help.intervalFixed' : 'help.' + name;
      const h = t(key);
      return h === key ? '' : h;
    };
    // An active-season window: its own heading, numbered, with Remove beside it and
    // Add another season under the last one. The windows are a list the user grows
    // and shrinks, so the chrome that edits the list can't live inside `ha-form`.
    const seasonIndex = section.key.startsWith('season-')
      ? Number(section.key.slice('season-'.length))
      : 0;
    if (seasonIndex) {
      formWrap.appendChild(seasonWindow(p, seasonIndex, seasonCount(task), form));
    } else if (section.key === 'season') {
      // The switch that reveals the windows, sitting directly on top of them with no
      // heading of its own — the field names itself.
      form.classList.add('hk-season-switch');
      formWrap.appendChild(form);
    } else if (section.dependent) {
      // A run that only exists because of the answer above it, indented behind a
      // rule and captioned with what revealed it. A fixed task's rule section
      // continues the same run, so it joins the indent the cadence opened.
      if (!dependentBody) {
        const indent = document.createElement('div');
        indent.className = 'hk-indent';
        dependentBody = document.createElement('div');
        dependentBody.className = 'hk-indent-body';
        const head = document.createElement('div');
        head.className = 'hk-eyebrow accent hk-indent-head';
        head.textContent = t('form.section.dependent');
        dependentBody.appendChild(head);
        indent.appendChild(dependentBody);
        formWrap.appendChild(indent);
      }
      dependentBody.appendChild(form);
      // The day buttons sit between Repeats/Every and the start date.
      if (section.key === 'cadence' && task.recurrence_type === 'fixed') {
        dependentBody.appendChild(ruleControls(p));
      }
      continue;
    } else {
      const heading = document.createElement('div');
      heading.className = 'hk-eyebrow hk-form-section';
      heading.textContent = t(`form.section.${section.key}`);
      formWrap.append(heading, form);
      // The photos are part of what a task is, so they sit with the name and notes.
      if (section.key === 'basics') {
        const photos = formPhotosSection(p, task);
        if (photos) formWrap.appendChild(photos);
      }
      const hasPicker = section.fields.some((f) => f.name === 'completion_action');
      if (hasPicker || (section.key === 'completion' && p._readOnly() && actionEntity(task))) {
        formWrap.appendChild(actionNote(p));
      }
    }
  }
  inner.appendChild(formWrap);

  // Live Markdown preview of the notes field. It sits after the whole form rather
  // than directly under the field: the task schema is one `ha-form` (name, notes,
  // recurrence, sensor…), and splitting it just to interleave a preview would fork a
  // pure, well-tested schema builder. The preview only shows once there's something
  // to preview, so it stays out of the way for the common no-notes task.
  p._taskNotePreview = p._attachNotePreview(inner, String(task.notes ?? ''));

  // One box, directly above the submit button, answering "what did I just build?"
  // in two registers: the rule as a headline, and — for a sensor task — the live
  // arithmetic underneath ("reads 660 h, so first due at 760 h"). These used to be
  // two separate panels stacked on each other, which meant two places to look for
  // one answer; the headline is the same sentence the saved task's card will show,
  // because it comes from the same formatter.
  const summary = document.createElement('div');
  summary.className = 'hk-form-summary';
  summary.innerHTML =
    `<span class="hk-form-summary-label">${escapeHTML(t('form.summary.label'))}</span>` +
    `<span class="hk-form-summary-value" id="hk-form-summary-value"></span>` +
    `<span class="hk-form-summary-detail" id="hk-sensor-hint"></span>`;
  // A fixed task's next few dates, from the same engine that will schedule them.
  summary.appendChild(previewLine());
  inner.appendChild(summary);
  updateFormHints(p, summary);
  if (task.recurrence_type === 'fixed') schedulePreview(p);

  if (p._edit.error) {
    const err = document.createElement('ha-alert');
    err.setAttribute('alert-type', 'error');
    err.textContent = p._edit.error;
    inner.appendChild(err);
    // A refused save puts its alert at the foot of a long form: bring it into view,
    // once. Guarded: jsdom has no scrollIntoView.
    if (p._edit.revealError) {
      p._edit.revealError = false;
      requestAnimationFrame(() => {
        if (typeof err.scrollIntoView === 'function') {
          err.scrollIntoView({ block: 'center', behavior: p._scrollBehavior() });
        }
      });
    }
  }

  card.appendChild(inner);

  // The destructive and the "go somewhere else" actions live in a footer bar,
  // deliberately far from Save at the other end of the drawer. Both existed
  // already — Delete on the task's detail page, History as that page itself —
  // and are surfaced here so an edit session does not have to be abandoned to
  // reach them. Only for a saved task: neither means anything for a draft.
  if (task.id) {
    const foot = document.createElement('div');
    foot.className = 'hk-drawer-foot';
    const del = document.createElement('ha-button');
    del.className = 'hk-drawer-delete';
    setBtnWeight(del, 'danger');
    del.textContent = t('btn.delete');
    const onThisTasksPage = p._detail?.kind === 'task' && p._detail.id === task.id;
    del.addEventListener('click', () =>
      confirmDestructive(p, {
        title: t('confirm.deleteTask', { name: String(task.name ?? '') }),
        confirmLabel: t('confirm.btn.deleteTask'),
        body: taskDeleteBody(task, taskHomeName(task as Task, p._assets, p._hass?.devices)),
        onConfirm: () => {
          p._closeForm();
          // Deleting from the task's own page empties that page: replace it with the
          // list first, the same way the page's own Delete does, so neither the render
          // that follows nor Forward lands on a task that is gone.
          if (onThisTasksPage) p._navigate({ view: 'tasks', detail: null }, true);
          void p._delete(task as Task);
        },
      }),
    );
    const spacer = document.createElement('span');
    spacer.className = 'hk-drawer-foot-spacer';
    // A deletion-protected task keeps its owner's rule here too: the page offers no
    // Delete for it while the owner is present, and a declarative-companion task now
    // reaches this drawer through Edit.
    const deleteBlocked =
      !!task.managed_by?.deletion_protected && !isManagedOrphan(p, task as Task);
    if (deleteBlocked) foot.append(spacer);
    else foot.append(del, spacer);
    // History is a way to the task's own page, so it is only offered from somewhere
    // else. Editing on that page already has the history under the form.
    if (!onThisTasksPage) {
      const history = document.createElement('ha-button');
      history.className = 'hk-drawer-history';
      setBtnWeight(history, 'tertiary');
      history.textContent = t('btn.history');
      history.addEventListener('click', () => {
        p._closeForm();
        p._openDetail('task', String(task.id));
      });
      foot.append(history);
    }
    card.appendChild(foot);
  }
  host.appendChild(card);
}
