import { describe, expect, it } from 'vitest';
import {
  ACTION_DOMAINS,
  actionEntity,
  actionPayload,
  actionText,
  failureText,
  openFailure,
  resultLine,
  suggestedAction,
} from '../src/completion-action.ts';

const HELPER = 'input_boolean.dirty';

const hass = {
  states: {
    [HELPER]: { state: 'on', attributes: { friendly_name: 'Filter dirty' } },
    'counter.runs': { state: '5', attributes: {} },
  },
};

const result = (extra = {}) => ({
  entity_id: HELPER,
  state: 'done',
  at: '2026-12-31T12:00:00Z',
  ...extra,
});

describe('the value of the action', () => {
  it('reads the stored map and the value of the form', () => {
    expect(actionEntity({ completion_action: { entity_id: HELPER } })).toBe(HELPER);
    expect(actionEntity({ completion_action: HELPER })).toBe(HELPER);
    for (const value of [null, undefined, {}, '']) {
      expect(actionEntity({ completion_action: value })).toBe('');
    }
  });

  it('sends a map, or null for no action', () => {
    expect(actionPayload({ completion_action: HELPER })).toEqual({ entity_id: HELPER });
    expect(actionPayload({})).toBeNull();
  });
});

describe('the text of the action', () => {
  it('has words for each domain', () => {
    const texts = ACTION_DOMAINS.map((d) => [
      d,
      actionText(`${d}.x`),
      resultLine(result({ entity_id: `${d}.x` })).text,
    ]);
    expect(texts).toEqual([
      ['button', 'Press button.x', 'Pressed button.x'],
      ['input_button', 'Press input_button.x', 'Pressed input_button.x'],
      ['input_boolean', 'Turn off input_boolean.x', 'Turned off input_boolean.x'],
      ['counter', 'Reset counter.x', 'Reset counter.x'],
      ['script', 'Run script.x', 'Ran script.x'],
    ]);
  });

  it('uses the name from Home Assistant', () => {
    expect(actionText(HELPER, hass)).toBe('Turn off Filter dirty');
    expect(actionText('counter.runs', hass)).toBe('Reset counter.runs');
  });

  it('gives the name alone for a domain that it does not know', () => {
    expect(actionText('light.hall')).toBe('light.hall');
    expect(resultLine(result({ entity_id: 'light.hall' })).text).toBe('light.hall');
  });
});

describe('the offer of the sensor of the task', () => {
  const sensor = (entity_id, extra = {}) => ({
    recurrence_type: 'sensor',
    sensor: { entity_id },
    ...extra,
  });

  it('offers a helper or a counter that the task watches', () => {
    expect(suggestedAction(sensor(HELPER))).toBe(HELPER);
    expect(suggestedAction(sensor('counter.runs'))).toBe('counter.runs');
  });

  it('reads the unsaved sensor of the form first', () => {
    expect(suggestedAction(sensor('sensor.x', { sensor_entity_id: HELPER }))).toBe(HELPER);
    expect(suggestedAction(sensor(HELPER, { sensor_entity_id: 'sensor.x' }))).toBe('');
  });

  it('offers nothing else', () => {
    expect(suggestedAction(sensor('sensor.dust'))).toBe('');
    expect(suggestedAction(sensor(HELPER, { completion_action: HELPER }))).toBe('');
    expect(suggestedAction({ recurrence_type: 'floating', sensor: { entity_id: HELPER } })).toBe('');
    expect(suggestedAction({ recurrence_type: 'sensor' })).toBe('');
  });
});

describe('the line in the history', () => {
  it.each([
    ['waiting', 'Starts 10 seconds after Done: Turn off Filter dirty', '', 'mdi:timer-sand'],
    ['started', 'In progress: Turn off Filter dirty', '', 'mdi:progress-clock'],
    ['done', 'Turned off Filter dirty', 'ok', 'mdi:check-circle-outline'],
  ])('%s', (state, text, cls, icon) => {
    expect(resultLine(result({ state }), hass)).toEqual({ text, cls, icon });
  });

  it.each([
    ['missing', 'Filter dirty does not exist'],
    ['unavailable', 'Filter dirty was not available'],
    ['own_entity', 'Filter dirty belongs to Home Keeper'],
    ['not_started', 'Filter dirty did not start, because it was already active'],
    ['stopped', 'Filter dirty stopped before its last step'],
    ['no_change', 'Filter dirty did not change'],
    ['timeout', 'Filter dirty did not answer'],
  ])('failed: %s', (error, why) => {
    expect(resultLine(result({ state: 'failed', error }), hass)).toEqual({
      text: `Failed: ${why}`,
      cls: 'failed',
      icon: 'mdi:alert-circle-outline',
    });
  });

  it('gives the text of the step that stopped a script', () => {
    const failed = result({ state: 'failed', error: 'stopped', message: 'Pump is off' });
    expect(resultLine(failed, hass).text).toBe(
      'Failed: Filter dirty stopped before its last step (Pump is off)',
    );
    expect(resultLine({ ...failed, error: 'timeout' }, hass).text).toBe(
      'Failed: Filter dirty did not answer',
    );
  });

  it('names the action that does not exist', () => {
    const failed = result({ state: 'failed', error: 'unknown_action', message: 'light.gone' });
    expect(resultLine(failed).text).toBe(
      'Failed: Home Assistant does not have the action light.gone',
    );
    expect(resultLine({ ...failed, message: undefined }).text).toBe(
      'Failed: Home Assistant does not have the action ',
    );
  });

  it('shows the error of Home Assistant, or says that there is one', () => {
    const failed = result({ state: 'failed', error: 'error', message: 'No such light' });
    expect(resultLine(failed).text).toBe('Failed: No such light');
    expect(resultLine(result({ state: 'failed', error: 'a_later_code' })).text).toBe(
      'Failed: Home Assistant reported an error',
    );
    expect(resultLine(result({ state: 'failed' })).text).toBe(
      'Failed: Home Assistant reported an error',
    );
  });

  it('does not call a stop of Home Assistant a failure', () => {
    expect(resultLine(result({ state: 'failed', error: 'interrupted' }))).toEqual({
      text: 'Result not known, because Home Assistant stopped',
      cls: '',
      icon: 'mdi:help-circle-outline',
    });
  });
});

describe('the failure on the task page', () => {
  const failed = (extra = {}) => result({ state: 'failed', error: 'timeout', ...extra });
  const task = (results, extra = {}) => ({
    completion_action: { entity_id: HELPER },
    completions: results.map((r, i) => (r ? { ts: `${i}`, action_result: r } : { ts: `${i}` })),
    ...extra,
  });

  it('is the newest ended run of the present choice', () => {
    const last = failed({ at: '2026-12-31T13:00:00Z' });
    expect(openFailure(task([last, null, result()]), hass)).toBe(last);
    expect(openFailure(task([failed(), result({ at: '2026-12-31T13:00:00Z' })]), hass)).toBeNull();
    const waits = result({ state: 'waiting', at: '2026-12-31T14:00:00Z' });
    const runs = result({ state: 'started', at: '2026-12-31T14:00:00Z' });
    expect(openFailure(task([last, waits, runs]), hass)).toBe(last);
  });

  it('goes away with the choice', () => {
    expect(openFailure(task([failed({ entity_id: 'counter.x' })]), hass)).toBeNull();
    expect(openFailure(task([]), hass)).toBeNull();
    expect(openFailure({}, hass)).toBeNull();
  });

  it('goes away when somebody turned the helper off', () => {
    const off = { states: { [HELPER]: { state: 'off', attributes: {} } } };
    expect(openFailure(task([failed()]), off)).toBeNull();
    expect(openFailure(task([failed()]))).not.toBeNull();
    const script = task([failed({ entity_id: 'script.x' })], {
      completion_action: { entity_id: 'script.x' },
    });
    const states = { 'script.x': { state: 'off', attributes: {} } };
    expect(openFailure(script, { states })).not.toBeNull();
  });

  it('says what failed and what to do', () => {
    const r = failed({ error: 'unavailable' });
    expect(failureText(task([r], { sensor: { entity_id: HELPER } }), r, hass, 'en')).toEqual({
      chip: 'Reset failed',
      title: 'Completion action',
      body:
        'Turn off Filter dirty. Failed on Dec 31, 2026: Filter dirty was not available. ' +
        'Do this step yourself, or this task cannot become due again.',
    });
  });

  it('has other words for a script and for a stop', () => {
    const r = failed({ entity_id: 'script.x', error: 'interrupted' });
    expect(failureText(task([r]), r, hass, 'en')).toEqual({
      chip: 'Script failed',
      title: 'Completion action',
      body:
        'Run script.x. Result not known, because Home Assistant stopped. ' +
        'Do this step yourself.',
    });
  });
});
