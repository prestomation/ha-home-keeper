import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

/**
 * Home Assistant 2027.1 stopped registering the form and the dialog footer on each page
 * (#746). A registry stands in for `customElements`, so that a test picks what is there.
 */
let registry;
let mod;
let dialogs;

const define = (tag, cls = class {}) => registry.set(tag, cls);
class ModernDialog {}
class LegacyDialog {
  get heading() {
    return '';
  }
}

/** Card helpers that register what the real ones do. */
function helpers({ form = true, dialog = true } = {}) {
  const calls = { cards: [], alerts: [], connected: [] };
  class ButtonCard {
    static getConfigElement = vi.fn(async () => {
      if (!form) throw new Error('chunk');
      define('ha-form');
      define('ha-selector');
    });
  }
  return {
    calls,
    ButtonCard,
    createCardElement: (config) => {
      calls.cards.push(config);
      return new ButtonCard();
    },
    showAlertDialog: (el, params) => {
      calls.alerts.push(params);
      calls.connected.push(el.isConnected);
      el.dispatchEvent(
        new CustomEvent('show-dialog', {
          bubbles: true,
          composed: true,
          detail: {
            dialogImport: async () => {
              if (!dialog) throw new Error('chunk');
              define('ha-dialog', ModernDialog);
              define('ha-dialog-footer');
            },
          },
        }),
      );
      return new Promise(() => {});
    },
  };
}

beforeEach(async () => {
  registry = new Map();
  vi.resetModules();
  vi.spyOn(customElements, 'get').mockImplementation((tag) => registry.get(tag));
  mod = await import('../src/ha-components.ts');
  dialogs = await import('../src/dialogs.ts');
});

afterEach(() => {
  delete window.loadCardHelpers;
  vi.restoreAllMocks();
});

describe('ensureHaComponents', () => {
  it('loads the form and the dialog footer when Home Assistant has neither', async () => {
    const h = helpers();
    window.loadCardHelpers = vi.fn(async () => h);
    await mod.ensureHaComponents();
    for (const tag of ['ha-form', 'ha-selector', 'ha-dialog', 'ha-dialog-footer']) {
      expect(registry.has(tag), tag).toBe(true);
    }
    expect(h.calls.cards.map((c) => c.type)).toEqual(['button']);
    // The event goes to an element off the page, so Home Assistant opens no dialog.
    expect(h.calls.connected).toEqual([false]);
  });

  it('asks for nothing when all is there', async () => {
    for (const tag of ['ha-form', 'ha-selector', 'ha-dialog-footer']) define(tag);
    define('ha-dialog', ModernDialog);
    window.loadCardHelpers = vi.fn();
    await mod.ensureHaComponents();
    expect(window.loadCardHelpers).not.toHaveBeenCalled();
  });

  it.each([
    ['ha-form', 1, 0],
    ['ha-selector', 1, 0],
    ['ha-dialog', 0, 1],
    ['ha-dialog-footer', 0, 1],
  ])('loads only the group of a missing %s', async (absent, cards, alerts) => {
    for (const tag of ['ha-form', 'ha-selector', 'ha-dialog-footer']) define(tag);
    define('ha-dialog', ModernDialog);
    registry.delete(absent);
    const h = helpers();
    window.loadCardHelpers = async () => h;
    await mod.ensureHaComponents();
    expect(h.calls.cards).toHaveLength(cards);
    expect(h.calls.alerts).toHaveLength(alerts);
  });

  it('does not ask for a footer that the dialog of 2026.1 cannot use', async () => {
    define('ha-form');
    define('ha-selector');
    define('ha-dialog', LegacyDialog);
    window.loadCardHelpers = vi.fn();
    await mod.ensureHaComponents();
    expect(window.loadCardHelpers).not.toHaveBeenCalled();
  });

  it('resolves when there are no card helpers', async () => {
    await expect(mod.ensureHaComponents()).resolves.toBeUndefined();
  });

  it('shares 1 load between callers, and loads the footer when the form fails', async () => {
    const h = helpers({ form: false });
    window.loadCardHelpers = vi.fn(async () => h);
    await Promise.all([mod.ensureHaComponents(), mod.ensureHaComponents()]);
    expect(window.loadCardHelpers).toHaveBeenCalledTimes(1);
    expect(registry.has('ha-dialog-footer')).toBe(true);
    expect(registry.has('ha-form')).toBe(false);
  });

  it('asks the next card when the editor of the first card has no form', async () => {
    const h = helpers();
    const make = h.createCardElement;
    class OldCard {
      static getConfigElement = async () => {};
    }
    h.createCardElement = (config) => (config.type === 'button' ? new OldCard() : make(config));
    window.loadCardHelpers = async () => h;
    await mod.ensureHaComponents();
    expect(h.calls.cards.map((c) => c.type)).toEqual(['tile']);
    expect(registry.has('ha-form')).toBe(true);
  });

  it('tries again after a load that failed', async () => {
    const h = helpers();
    window.loadCardHelpers = vi
      .fn()
      .mockRejectedValueOnce(new Error('offline'))
      .mockResolvedValue(h);
    await mod.ensureHaComponents();
    expect(registry.has('ha-form')).toBe(false);
    await mod.ensureHaComponents();
    expect(registry.has('ha-form')).toBe(true);
  });
});

describe('createHaForm', () => {
  it('holds a message until Home Assistant registers the form', () => {
    const note = dialogs.createHaForm().querySelector('[role="alert"]');
    expect(note.textContent).toBe('Home Assistant did not load the form. Load the page again.');
  });

  it('counts the delay of the message from the first form, not from each render', () => {
    const now = vi.spyOn(performance, 'now').mockReturnValue(1000);
    const delay = () => dialogs.createHaForm().querySelector('p').style.animationDelay;
    expect(delay()).toBe('3000ms');
    now.mockReturnValue(3000);
    expect(delay()).toBe('1000ms');
    now.mockReturnValue(9000);
    expect(delay()).toBe('0ms');
  });

  it('holds nothing when the form is registered', () => {
    define('ha-form');
    expect(dialogs.createHaForm().childNodes).toHaveLength(0);
  });

  it('asks for the components', async () => {
    const h = helpers();
    window.loadCardHelpers = async () => h;
    dialogs.createHaForm();
    await mod.ensureHaComponents();
    expect(registry.has('ha-form')).toBe(true);
  });
});

describe('makeDialog', () => {
  const build = () => {
    const parts = dialogs.makeDialog('Title', () => {});
    const button = document.createElement('button');
    button.setAttribute('slot', 'primaryAction');
    parts.footer.appendChild(button);
    parts.mount();
    return { ...parts, button };
  };

  it('puts the buttons in the footer slot when the footer is not registered yet', () => {
    define('ha-dialog', ModernDialog);
    const { dialog, button } = build();
    expect(button.parentElement.localName).toBe('ha-dialog-footer');
    expect(button.parentElement.getAttribute('slot')).toBe('footer');
    expect(button.parentElement.parentElement).toBe(dialog);
  });

  it('puts the buttons on the dialog of 2026.1, also when the footer is registered', () => {
    define('ha-dialog', LegacyDialog);
    define('ha-dialog-footer');
    const { dialog, button } = build();
    expect(button.parentElement).toBe(dialog);
    expect(dialog.querySelector('ha-dialog-footer')).toBeNull();
  });

  it('asks for the components again when a dialog opens', async () => {
    const h = helpers();
    window.loadCardHelpers = vi.fn(async () => h);
    build();
    await mod.ensureHaComponents();
    expect(registry.has('ha-dialog-footer')).toBe(true);
  });
});
