import { afterEach, describe, expect, it } from 'vitest';
import { loadPictureUpload } from '../src/panel-dialogs.ts';

/**
 * Home Assistant 2026.11 gives `ha-picture-upload` its text through a context
 * (`_i18n`) that the `home-assistant` element provides. The hidden probe that makes
 * HA load the element must sit inside the panel, below that provider. A probe on
 * `document.body` is above it, so its render read `undefined.localize` and threw.
 */

afterEach(() => {
  document.body.innerHTML = '';
});

describe('loadPictureUpload probe', () => {
  it('mounts the probe in the given panel root, never on document.body', () => {
    const panelRoot = document.createElement('div');
    document.body.appendChild(panelRoot);
    void loadPictureUpload({}, panelRoot);
    const probe = panelRoot.querySelector('ha-selector');
    expect(probe).not.toBeNull();
    expect(probe.hidden).toBe(true);
    expect(probe.selector).toEqual({ media: { image_upload: true } });
    expect(document.body.querySelector(':scope > ha-selector')).toBeNull();
  });
});
