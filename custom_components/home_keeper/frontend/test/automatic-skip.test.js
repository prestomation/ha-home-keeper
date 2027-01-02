import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';
import {
  buildTaskPayload,
  duplicateTaskSeed,
  schemaFieldNames,
  automaticSkipEnabled,
  taskFormData,
  taskFormSchemaKey,
  taskSchemaSections,
} from '../src/forms.ts';
import { refreshPreview } from '../src/panel-rule.ts';
import { formatClock, formatTime, setTimeZone } from '../src/utils.ts';
import { definePanelStubs, emitChange, makeHass, waitFor } from './panel-harness.js';

/**
 * Automatic skip (#280): the switch and the time on the task form, the "Automatic skip" row of
 * the task page and the reason in the history.
 */

const bin = (overrides = {}) => ({
  id: 't1',
  name: 'Take the bin out',
  recurrence_type: 'fixed',
  rrule: 'FREQ=WEEKLY',
  anchor: '2027-01-06T19:00:00-05:00',
  next_due: '2027-01-06T19:00:00-05:00',
  enabled: true,
  automatic_skip: { at: '09:30' },
  completions: [],
  skips: [],
  ...overrides,
});
const off = (overrides = {}) => bin({ automatic_skip: undefined, ...overrides });
const keys = (task) => taskSchemaSections(task).map((s) => s.key);
// A space before AM can be a narrow no-break space, which depends on the ICU data.
const plain = (text) => (text ?? '').replace(/\s+/g, ' ').trim();

describe('the Automatic skip fields', () => {
  it('shows the switch only, until it is on', () => {
    expect(keys(off())).toContain('automatic-skip');
    expect(keys(off())).not.toContain('automatic-skip-at');
    const sections = taskSchemaSections(bin());
    const at = sections.findIndex((s) => s.key === 'automatic-skip');
    expect(sections[at].fields.map((f) => f.name)).toEqual(['automatic_skip_on']);
    expect(sections[at + 1]).toEqual({
      key: 'automatic-skip-at',
      fields: [{ name: 'automatic_skip_at', required: true, selector: { time: { no_second: true } } }],
    });
    expect(sections[at + 2].key).toBe('placement');
  });

  it.each([
    ['a task that repeats after completion', bin({ recurrence_type: 'floating' })],
    ['a one-off', bin({ recurrence_type: 'one-off' })],
    ['a sensor task', bin({ recurrence_type: 'sensor' })],
    ['a triggered task', bin({ recurrence_type: 'triggered' })],
    ['a locked field', bin({ managed_by: { locked_fields: ['automatic_skip'] } })],
    ['a task that its integration completes', bin({ managed_by: { completion_blocked: true } })],
  ])('leaves the switch out for %s', (_what, task) => {
    const names = taskSchemaSections(task).flatMap((s) => schemaFieldNames(s.fields));
    expect(names.filter((n) => n.startsWith('automatic_skip'))).toEqual([]);
  });

  it('reads the switch from the edit, then from the task', () => {
    expect(automaticSkipEnabled(bin())).toBe(true);
    expect(automaticSkipEnabled(off())).toBe(false);
    expect(automaticSkipEnabled(bin({ automatic_skip_on: false }))).toBe(false);
    expect(automaticSkipEnabled(off({ automatic_skip_on: true }))).toBe(true);
    expect(automaticSkipEnabled({ automatic_skip: null })).toBe(false);
  });

  it('starts with the stored time, or 09:00', () => {
    expect(taskFormData(bin())).toMatchObject({ automatic_skip_on: true, automatic_skip_at: '09:30' });
    expect(taskFormData(off())).toMatchObject({ automatic_skip_on: false, automatic_skip_at: '09:00' });
    expect(taskFormData(bin({ automatic_skip_at: '10:15:00' })).automatic_skip_at).toBe('10:15');
  });

  it('draws the form again when the switch changes, not when the time changes', () => {
    const key = taskFormSchemaKey(bin());
    expect(taskFormSchemaKey(bin({ automatic_skip_at: '10:00' }))).toBe(key);
    expect(taskFormSchemaKey(bin({ automatic_skip_on: false }))).not.toBe(key);
  });
});

describe('the payload of Automatic skip', () => {
  it('sends the time, or null', () => {
    expect(buildTaskPayload(bin()).automatic_skip).toEqual({ at: '09:30' });
    expect(buildTaskPayload(bin({ automatic_skip_at: '10:15:00' })).automatic_skip).toEqual({
      at: '10:15',
    });
    expect(buildTaskPayload(off()).automatic_skip).toBeNull();
    expect(buildTaskPayload(bin({ automatic_skip_on: false })).automatic_skip).toBeNull();
  });

  it('sends the field for a fixed schedule only', () => {
    const floating = buildTaskPayload(bin({ recurrence_type: 'floating', interval: 1 }));
    expect(floating).not.toHaveProperty('automatic_skip');
  });

  it('goes with a copy of the task', () => {
    const task = bin();
    const copy = duplicateTaskSeed(task);
    expect(copy.automatic_skip).toEqual({ at: '09:30' });
    expect(copy.automatic_skip).not.toBe(task.automatic_skip);
    expect(duplicateTaskSeed(off()).automatic_skip).toBeNull();
  });
});

describe('a time of day as text', () => {
  afterEach(() => setTimeZone(undefined));

  it('shows a moment in the zone of Home Assistant', () => {
    setTimeZone('America/New_York');
    expect(plain(formatTime('2027-01-07T14:05:00Z', 'en-US'))).toBe('9:05 AM');
    expect(formatTime('2027-01-07T14:05:00Z', 'de')).toBe('9:05');
    expect(formatTime('soon', 'en')).toBe('');
    expect(formatTime(undefined, 'en')).toBe('');
  });

  it('shows a stored time of day as it is, in each zone', () => {
    setTimeZone('Asia/Tokyo');
    expect(plain(formatClock('09:05', 'en-US'))).toBe('9:05 AM');
    expect(plain(formatClock('21:30', 'en-US'))).toBe('9:30 PM');
    expect(formatClock('21:30', 'de')).toBe('21:30');
  });
});

describe('Automatic skip in the panel', () => {
  beforeAll(definePanelStubs);

  afterEach(() => {
    document.body.innerHTML = '';
    setTimeZone(undefined);
  });

  async function open(path, task, answer) {
    const hass = makeHass({ tasks: [task] });
    hass.language = 'en-US';
    hass.config = { time_zone: 'America/New_York' };
    const asked = [];
    const callWS = hass.callWS;
    hass.callWS = (msg) => {
      if (msg.type !== 'home_keeper/upcoming_occurrences') return callWS(msg);
      asked.push(msg);
      return answer instanceof Error ? Promise.reject(answer) : Promise.resolve(answer);
    };
    const panel = document.createElement('home-keeper-panel');
    panel.route = { prefix: '/home-keeper', path };
    document.body.appendChild(panel);
    panel.hass = hass;
    const root = panel.shadowRoot;
    return { panel, root, asked };
  }

  const edit = async (root) => (await waitFor(() => root.querySelector('.d-edit'))).click();

  const dates = {
    occurrences: [{ start: '2027-01-06T19:00:00-05:00', moved_from: null }],
    skip_at: '2027-01-07T09:30:00-05:00',
  };

  it('says on the form when the first date is skipped', async () => {
    const { root, asked } = await open('/tasks/t1', off(), dates);
    await edit(root);
    const form = await waitFor(() => root.querySelector('#hk-task-form-automatic-skip'));
    expect(root.querySelector('#hk-task-form-automatic-skip-at')).toBeNull();
    expect(root.querySelector('#hk-automatic-skip-next')).toBeNull();
    emitChange(form, { automatic_skip_on: true });
    const line = await waitFor(() => {
      const el = root.querySelector('#hk-automatic-skip-next');
      return el && !el.hidden ? el : null;
    });
    expect(asked.at(-1).automatic_skip).toEqual({ at: '09:00' });
    expect(plain(line.textContent)).toMatch(
      /^The first 9:00 AM after the due time\. Next: due Wed, Jan 6,? (at )?7:00 PM, skipped Thu, Jan 7,? (at )?9:30 AM\.$/,
    );
  });

  it('says on the form that a save skips the date that is late already', async () => {
    const late = { ...dates, skip_at: '2026-01-01T09:00:00-05:00' };
    const { panel, root, asked } = await open('/tasks/t1', off(), late);
    await edit(root);
    const form = await waitFor(() => root.querySelector('#hk-task-form-automatic-skip'));
    emitChange(form, { automatic_skip_on: true });
    const text = () => root.querySelector('#hk-automatic-skip-next')?.textContent ?? '';
    await waitFor(() => text().startsWith('The skip time of the present due date has passed.'));
    expect(text()).toContain('The first 9:00 AM after the due time.');
    expect(asked).toContainEqual(
      expect.objectContaining({ task_id: 't1', automatic_skip: { at: '09:00' } }),
    );
    // A limit that is still to come needs no such sentence.
    late.skip_at = '2099-01-07T09:30:00-05:00';
    await refreshPreview(panel);
    expect(text()).toMatch(/^The first/);
  });

  it('hides the line when the schedule is not valid', async () => {
    // The row of the task page asks too, and logs the error.
    const log = vi.spyOn(console, 'error').mockImplementation(() => {});
    const { root } = await open('/tasks/t1', bin(), new Error('no dates'));
    await edit(root);
    await waitFor(() => root.querySelector('.hk-form-summary-error'));
    expect(root.querySelector('#hk-automatic-skip-next').hidden).toBe(true);
    log.mockRestore();
  });

  it('shows on the task page when the date is skipped', async () => {
    const { root, asked } = await open('/tasks/t1', bin(), dates);
    const value = await waitFor(() => {
      const el = root.querySelector('#hk-automatic-skip .v');
      return el?.textContent ? el : null;
    });
    expect(plain(value.textContent)).toMatch(/^Jan 7, 2027,? (at )?9:30 AM$/);
    expect(asked).toHaveLength(1);
    expect(asked[0].task_id).toBe('t1');
    expect(root.querySelector('#hk-automatic-skip').previousElementSibling.textContent).toContain(
      'Next due',
    );
  });

  it('asks again when an edit moves the limit of a snoozed date', async () => {
    const snoozed = bin({ deferred_from: '2027-01-06T08:00:00-05:00' });
    const { panel, root, asked } = await open('/tasks/t1', snoozed, dates);
    await waitFor(() => root.querySelector('#hk-automatic-skip .v')?.textContent);
    panel._render();
    expect(asked).toHaveLength(1);
    panel._tasks = [{ ...snoozed, deferred_from: '2027-01-06T10:00:00-05:00' }];
    panel._render();
    await waitFor(() => asked.length === 2);
  });

  it.each([
    ['the switch is off', off()],
    ['the task is off', bin({ enabled: false })],
    ['the task has no due date', bin({ next_due: null })],
  ])('has no such row when %s', async (_why, task) => {
    const { root, asked } = await open('/tasks/t1', task, dates);
    await waitFor(() => root.querySelector('.hk-detail-row'));
    expect(root.querySelector('#hk-automatic-skip')).toBeNull();
    expect(asked).toEqual([]);
  });

  it('says in the history why the clock skipped a date', async () => {
    const skips = [
      { ts: '2027-01-07T14:33:00Z', not_done_by: '2027-01-07T14:30:00Z' },
      { ts: '2026-12-31T14:33:00Z', note: 'Away' },
    ];
    const { root } = await open('/tasks/t1/history', bin({ skips }), dates);
    await waitFor(() => root.querySelector('.hk-hist-is-skip'));
    const rows = [...root.querySelectorAll('.hk-hist-is-skip')].map((li) => plain(li.textContent));
    expect(rows[0]).toContain('Not done by 9:30 AM');
    expect(rows[1]).not.toContain('Not done by');
  });
});
