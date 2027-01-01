/**
 * The action after Done (#660), as text: what it will do, what it did, and why it
 * failed. Pure: each function takes the task and `hass` and returns text, so the form,
 * the task page and the history say the same thing.
 *
 * The backend twin is `completion_actions.py`. It owns the rules. This module must
 * know only the domains and the error codes.
 */

import { t } from './i18n';
import type { ActionResult, Hass, Task } from './types';
import { formatDate } from './utils';

/** The domains that the picker offers, each with its text keys. */
const KINDS: Record<string, { will: string; did: string }> = {
  button: { will: 'afterDone.press', did: 'afterDone.didPress' },
  input_button: { will: 'afterDone.press', did: 'afterDone.didPress' },
  input_boolean: { will: 'afterDone.turnOff', did: 'afterDone.didTurnOff' },
  counter: { will: 'afterDone.reset', did: 'afterDone.didReset' },
  script: { will: 'afterDone.run', did: 'afterDone.didRun' },
};

export const ACTION_DOMAINS = Object.keys(KINDS);

/** The sensors that an action can set back, so the form offers them first. */
const RESET_DOMAINS = ['input_boolean', 'counter'];

const ERRORS = [
  'missing',
  'unavailable',
  'own_entity',
  'unknown_action',
  'not_started',
  'stopped',
  'no_change',
  'timeout',
];

const domainOf = (entityId: string): string => entityId.split('.')[0];

/**
 * The entity of the action, or ''. The stored value is a map, and the form keeps the
 * entity id alone, so this reads both.
 */
export function actionEntity(task: Partial<Task>): string {
  const value: unknown = task.completion_action;
  if (typeof value === 'string') return value;
  return (value as { entity_id?: string } | null | undefined)?.entity_id ?? '';
}

/** What the payload of a save has for the action. */
export function actionPayload(task: Partial<Task>): { entity_id: string } | null {
  const entity_id = actionEntity(task);
  return entity_id ? { entity_id } : null;
}

/** The name that Home Assistant shows for an entity, or its id. */
function entityName(entityId: string, hass?: Hass): string {
  return String(hass?.states?.[entityId]?.attributes?.friendly_name || entityId);
}

/** "Turn off Filter dirty". An entity of another domain gives its name alone. */
export function actionText(entityId: string, hass?: Hass): string {
  const name = entityName(entityId, hass);
  const kind = KINDS[domainOf(entityId)];
  return kind ? t(kind.will, { name }) : name;
}

/**
 * The entity that the form offers with 1 tap: the sensor of the task, if an action can
 * set it back. '' if there is none, or if it is the choice already.
 */
export function suggestedAction(task: Partial<Task>): string {
  if (task.recurrence_type !== 'sensor') return '';
  const flat = (task as Record<string, unknown>).sensor_entity_id;
  const sensor = String(flat ?? task.sensor?.entity_id ?? '');
  return RESET_DOMAINS.includes(domainOf(sensor)) && sensor !== actionEntity(task) ? sensor : '';
}

/** Why a run failed, in words. */
function reason(result: ActionResult, hass?: Hass): string {
  const error = result.error ?? '';
  if (ERRORS.includes(error)) {
    const text = t(`afterDone.error.${error}`, {
      name: entityName(result.entity_id, hass),
      action: result.message ?? '',
    });
    // The text of the step that stopped the script, which its author wrote.
    return error === 'stopped' && result.message ? `${text} (${result.message})` : text;
  }
  return result.message || t('afterDone.errorOther');
}

/** The line that the history shows for a run. */
export function resultLine(
  result: ActionResult,
  hass?: Hass,
): { text: string; cls: string; icon: string } {
  const action = actionText(result.entity_id, hass);
  switch (result.state) {
    case 'waiting':
      return { text: t('afterDone.waiting', { action }), cls: '', icon: 'mdi:timer-sand' };
    case 'started':
      return { text: t('afterDone.started', { action }), cls: '', icon: 'mdi:progress-clock' };
    case 'done': {
      const name = entityName(result.entity_id, hass);
      const kind = KINDS[domainOf(result.entity_id)];
      return {
        text: kind ? t(kind.did, { name }) : name,
        cls: 'ok',
        icon: 'mdi:check-circle-outline',
      };
    }
    default:
      return result.error === 'interrupted'
        ? { text: t('afterDone.unknown'), cls: '', icon: 'mdi:help-circle-outline' }
        : {
            text: t('afterDone.failed', { reason: reason(result, hass) }),
            cls: 'failed',
            icon: 'mdi:alert-circle-outline',
          };
  }
}

/**
 * The failure that the task page must show, or null: the last run of the present
 * choice failed, and the entity does not show that somebody did the step by hand.
 */
export function openFailure(task: Task, hass?: Hass): ActionResult | null {
  const entityId = actionEntity(task);
  const ended = (task.completions ?? [])
    .map((c) => c.action_result)
    .filter((r): r is ActionResult => !!r && (r.state === 'done' || r.state === 'failed'))
    .filter((r) => r.entity_id === entityId)
    .sort((a, b) => Date.parse(a.at) - Date.parse(b.at));
  const last = ended[ended.length - 1];
  if (!last || last.state !== 'failed') return null;
  const isOff =
    domainOf(entityId) === 'input_boolean' && hass?.states?.[entityId]?.state === 'off';
  return isOff ? null : last;
}

/** The label, the title and the text that the task page shows for a failure. */
export function failureText(
  task: Task,
  result: ActionResult,
  hass?: Hass,
  lang?: string,
): { chip: string; title: string; body: string } {
  const isScript = domainOf(result.entity_id) === 'script';
  const cause =
    result.error === 'interrupted'
      ? `${t('afterDone.unknown')}.`
      : t('afterDone.failedOn', {
          date: formatDate(new Date(result.at), lang),
          reason: reason(result, hass),
        });
  const isSensor = result.entity_id === task.sensor?.entity_id;
  return {
    chip: t(isScript ? 'afterDone.scriptFailed' : 'afterDone.resetFailed'),
    title: actionText(result.entity_id, hass),
    body: `${cause} ${t(isSensor ? 'afterDone.adviceDue' : 'afterDone.advice')}`,
  };
}
