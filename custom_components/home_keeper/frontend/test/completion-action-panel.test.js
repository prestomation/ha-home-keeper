/**
 * The completion action in the panel (#660): the picker in the form, the row, the
 * failure and the history on the task page, and what a user who is not an admin gets.
 */
import { afterEach, beforeAll, describe, expect, it } from 'vitest';
import { definePanelStubs, emitChange, makeHass, waitFor } from './panel-harness.js';

const HELPER = 'input_boolean.dirty';

beforeAll(() => definePanelStubs());
afterEach(() => document.querySelectorAll('home-keeper-panel').forEach((el) => el.remove()));

const task = (extra = {}) => ({
  id: 't1',
  name: 'Clean the filter',
  recurrence_type: 'sensor',
  sensor: { entity_id: HELPER, mode: 'state', state: 'on' },
  enabled: true,
  completions: [],
  completion_action: null,
  ...extra,
});

async function open(t, { admin = true, path = '/tasks/t1' } = {}) {
  const hass = makeHass({ tasks: [t] });
  const sent = [];
  const callWS = hass.callWS.bind(hass);
  hass.callWS = (msg) => {
    if (/_task$/.test(msg.type)) {
      sent.push(msg.task ?? msg.updates);
      return Promise.resolve({ task: { ...t, ...msg.task } });
    }
    return callWS(msg);
  };
  hass.user = { is_admin: admin };
  hass.states = { [HELPER]: { state: 'on', attributes: { friendly_name: 'Filter dirty' } } };
  const panel = document.createElement('home-keeper-panel');
  panel.route = { prefix: '/home-keeper', path };
  document.body.appendChild(panel);
  panel.hass = hass;
  const root = panel.shadowRoot;
  const find = (selector) => waitFor(() => root.querySelector(selector));
  return { panel, root, find, sent };
}

async function openForm(t, opts) {
  const page = await open(t, opts);
  (await page.find(opts?.button ?? '.d-edit')).click();
  await page.find('#hk-task-form');
  return page;
}

const completionForm = (root) => root.querySelector('#hk-task-form-completion');
const fieldNames = (root) => (completionForm(root)?.schema ?? []).map((f) => f.name);

describe('the form', () => {
  it('has a picker with the 5 domains, and a link to the script editor', async () => {
    const { root } = await openForm(task());
    const field = completionForm(root).schema.find((f) => f.name === 'completion_action');
    expect(field.selector.entity.filter.domain).toEqual([
      'button',
      'input_button',
      'input_boolean',
      'counter',
      'script',
    ]);
    const link = root.querySelector('.hk-action-script');
    expect(link.getAttribute('href')).toBe('/config/script/edit/new');
    expect(link.target).toBe('_blank');
  });

  it('offers the sensor of the task, and 1 tap takes it', async () => {
    const { root, sent, find } = await openForm(task());
    const offer = root.querySelector('#hk-action-suggest');
    expect(offer.textContent).toBe('Turn off Filter dirty');
    offer.click();
    await waitFor(() => !root.querySelector('#hk-action-suggest'));
    expect(completionForm(root).data.completion_action).toBe(HELPER);
    expect(root.querySelector('#hk-action-note').textContent).toContain(
      '10 seconds after Done: Turn off Filter dirty.',
    );
    (await find('#f-save')).click();
    await waitFor(() => sent.length);
    expect(sent[0].completion_action).toEqual({ entity_id: HELPER });
  });

  it('updates the text with no new form, and a cleared picker removes the action', async () => {
    const { root, sent, find } = await openForm(
      task({ completion_action: { entity_id: HELPER } }),
    );
    const form = completionForm(root);
    emitChange(form, { completion_action: 'script.party' });
    expect(completionForm(root)).toBe(form);
    expect(root.querySelector('#hk-action-note b').textContent).toBe(
      '10 seconds after Done: Run script.party.',
    );
    emitChange(form, { completion_action: undefined });
    expect(root.querySelector('#hk-action-note b')).toBeNull();
    (await find('#f-save')).click();
    await waitFor(() => sent.length);
    expect(sent[0].completion_action).toBeNull();
  });

  it('shows a name from Home Assistant as text', async () => {
    const { root } = await openForm(
      task({ completion_action: { entity_id: 'script.<img src=x>' } }),
    );
    expect(root.querySelector('#hk-action-note img')).toBeNull();
  });

  it('is text only for a user who is not an admin, and a save does not send it', async () => {
    const { root, sent, find } = await openForm(
      task({ completion_action: { entity_id: HELPER } }),
      { admin: false },
    );
    expect(fieldNames(root)).not.toContain('completion_action');
    const note = root.querySelector('#hk-action-note');
    expect(note.textContent).toContain('Only an admin can change this.');
    expect(note.querySelector('a, ha-button')).toBeNull();
    (await find('#f-save')).click();
    await waitFor(() => sent.length);
    expect('completion_action' in sent[0]).toBe(false);
  });

  it('shows nothing to that user for a task with no action', async () => {
    const { root } = await openForm(task(), { admin: false });
    expect(root.querySelector('#hk-action-note')).toBeNull();
  });

  it('copies the action for an admin only', async () => {
    const stored = task({ completion_action: { entity_id: HELPER } });
    const admin = await openForm(stored, { button: '.d-dup' });
    expect(completionForm(admin.root).data.completion_action).toBe(HELPER);
    admin.panel.remove();
    const other = await openForm(stored, { button: '.d-dup', admin: false });
    expect(other.root.querySelector('#hk-action-note')).toBeNull();
  });

  it('is not in the form of a task that nobody can complete or that locks it', async () => {
    for (const managed_by of [
      { display_name: 'X', completion_blocked: true },
      { display_name: 'X', locked_fields: ['completion_action'] },
    ]) {
      const { root, panel } = await openForm(task({ managed_by }));
      expect(fieldNames(root)).not.toContain('completion_action');
      panel.remove();
    }
  });
});

describe('the task page', () => {
  it('has a row that opens the entity', async () => {
    const { find, panel } = await open(task({ completion_action: { entity_id: HELPER } }));
    const row = await find('.d-action-entity');
    expect(row.textContent).toBe('Turn off Filter dirty');
    let opened = '';
    panel.addEventListener('hass-more-info', (ev) => (opened = ev.detail.entityId));
    row.click();
    expect(opened).toBe(HELPER);
  });

  it('has no row and no failure for a task with no action', async () => {
    const { find, root } = await open(task());
    await find('.d-edit');
    expect(root.querySelector('.d-action-entity, .hk-action-failed, .hk-action-chip')).toBeNull();
  });

  const failed = {
    ts: '2026-12-31T12:00:00Z',
    action_result: {
      entity_id: HELPER,
      state: 'failed',
      at: '2026-12-31T12:00:10Z',
      error: 'error',
      message: '<img src=x onerror=alert(1)>',
    },
  };

  it('shows a failure with its label, as text', async () => {
    const { find, root } = await open(
      task({ completion_action: { entity_id: HELPER }, completions: [failed] }),
    );
    const alert = await find('.hk-action-failed');
    expect(alert.getAttribute('title')).toBe('Completion action');
    expect(alert.textContent).toContain('Turn off Filter dirty. Failed on ');
    expect(alert.textContent).toContain('<img src=x onerror=alert(1)>');
    expect(root.querySelector('.hk-action-chip').getAttribute('label')).toBe('Reset failed');
    expect(root.querySelector('img')).toBeNull();
  });

  it('shows each result in the history', async () => {
    const done = {
      ts: '2026-12-01T12:00:00Z',
      action_result: { entity_id: HELPER, state: 'done', at: '2026-12-01T12:00:10Z' },
    };
    const { find, root } = await open(
      task({ completions: [done, failed, { ts: '2026-11-01T12:00:00Z' }] }),
      { path: '/tasks/t1/history' },
    );
    await find('.hk-hist-action');
    const lines = [...root.querySelectorAll('.hk-hist-action')];
    expect(lines.map((l) => [l.className, l.textContent.trim()])).toEqual([
      ['hk-hist-action failed', 'Failed: <img src=x onerror=alert(1)>'],
      ['hk-hist-action ok', 'Turned off Filter dirty'],
    ]);
    expect(root.querySelectorAll('.hk-hist-row')).toHaveLength(3);
  });
});
