import { describe, expect, it, vi } from 'vitest';
import { submitMove, submitSkip, submitSnooze } from '../src/defer-dialogs.ts';

/**
 * F10-3: a write that fails after the user closed its dialog must still show the
 * error. The dialog has nowhere to show it, so the host shows it as a message. Skip and
 * Snooze did this. Move set the error on a dialog that was gone, and said nothing.
 */

function host({ open, error }) {
  const hass = { callWS: vi.fn().mockRejectedValue({ code: 'not_allowed', message: error }) };
  return {
    hass: () => hass,
    lang: () => 'en',
    makeForm: vi.fn(),
    rerender: vi.fn(),
    refresh: vi.fn(),
    notify: vi.fn(),
    shown: () => open,
  };
}

const picked = { start: '2026-12-08T07:00:00+00:00' };
const move = () => ({
  task: { id: 't1' },
  picked,
  moveTo: '2026-12-09 07:00:00',
  data: {},
  preset: '1d',
});

describe('F10-3: a late failure of a dialog write', () => {
  for (const [name, submit] of [
    ['move', submitMove],
    ['skip', submitSkip],
    ['snooze', submitSnooze],
  ]) {
    it(`${name}: shows a message when the dialog is closed`, async () => {
      const h = host({ open: false, error: 'Refused on purpose' });
      await submit(h, move(), vi.fn());
      expect(h.notify).toHaveBeenCalledWith('Refused on purpose');
    });

    it(`${name}: shows the error in the dialog when it is open`, async () => {
      const h = host({ open: true, error: 'Refused on purpose' });
      const s = move();
      await submit(h, s, vi.fn());
      expect(s.error).toBe('Refused on purpose');
      expect(h.rerender).toHaveBeenCalled();
      expect(h.notify).not.toHaveBeenCalled();
    });
  }
});
