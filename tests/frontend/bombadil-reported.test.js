import {describe, it, expect} from 'vitest';
import {
  REPORT_WITHIN_MS,
  dialogErrorCount,
  isReported,
  unreported,
} from '../bombadil/harness/reported.ts';

/**
 * The pure part of the Bombadil property `failedCommandIsReported`. The backend
 * answers `not_allowed` for each task validation error, so a code alone does not
 * say if the user saw the error. The dialog of the card shows it in an error alert.
 */
const DIALOGS = ['ha-dialog[open]', 'ha-adaptive-dialog[open]'];
const shown = () => true;
const fail = {t: 1000, name: 'home_keeper.skip_task', code: 'not_allowed'};
const NOW = fail.t + REPORT_WITHIN_MS + 1;

function page(html) {
  document.body.innerHTML = html;
  return document;
}

describe('failedCommandIsReported', () => {
  it('is not a finding when an error alert shows in an open dialog', () => {
    const doc = page(
      '<ha-dialog open><ha-alert alert-type="error">Not allowed</ha-alert></ha-dialog>',
    );
    expect(dialogErrorCount(doc, DIALOGS, shown)).toBe(1);
    expect(unreported([fail], NOW, [], [fail.t + 100])).toEqual([]);
  });

  it('is a finding when no error shows anywhere', () => {
    const doc = page('<ha-dialog open><p>Skip this task?</p></ha-dialog>');
    expect(dialogErrorCount(doc, DIALOGS, shown)).toBe(0);
    expect(unreported([fail], NOW, [], [])).toEqual([fail]);
  });

  it('finds an alert in a shadow root of the dialog', () => {
    const doc = page('<ha-dialog open><div id="host"></div></ha-dialog>');
    const root = doc.getElementById('host').attachShadow({mode: 'open'});
    root.innerHTML = '<ha-alert alert-type="error">Not allowed</ha-alert>';
    expect(dialogErrorCount(doc, DIALOGS, shown)).toBe(1);
  });

  it('does not count an alert outside a dialog, a closed dialog or a warning', () => {
    const doc = page(
      '<ha-alert alert-type="error">Load error</ha-alert>' +
        '<ha-dialog><ha-alert alert-type="error">Closed</ha-alert></ha-dialog>' +
        '<ha-dialog open><ha-alert alert-type="warning">Gone</ha-alert></ha-dialog>',
    );
    expect(dialogErrorCount(doc, DIALOGS, shown)).toBe(0);
  });

  it('does not count a hidden alert', () => {
    const doc = page(
      '<ha-dialog open><ha-alert alert-type="error" hidden>No</ha-alert></ha-dialog>',
    );
    expect(dialogErrorCount(doc, DIALOGS, (el) => !el.hasAttribute('hidden'))).toBe(0);
  });

  it('keeps the toast and the validation exemptions', () => {
    expect(isReported(fail, [fail.t + 10], [])).toBe(true);
    expect(isReported({...fail, code: 'invalid_format'}, [], [])).toBe(true);
  });

  it('needs the toast or the alert within the time limit', () => {
    expect(isReported(fail, [fail.t - 1], [])).toBe(false);
    expect(isReported(fail, [], [fail.t + REPORT_WITHIN_MS + 1])).toBe(false);
    expect(isReported(fail, [], [fail.t + REPORT_WITHIN_MS])).toBe(true);
  });

  it('waits for the time limit before it reports a failure', () => {
    expect(unreported([fail], fail.t + REPORT_WITHIN_MS, [], [])).toEqual([]);
  });
});
