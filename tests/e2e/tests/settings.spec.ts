import { test, expect } from '@playwright/test';
import {
  BLOCKED_SERVICE_WORKER_ERROR,
  callService,
  createTask,
  deleteTask,
  openPanel,
  openSendTo,
  openSettingsSection,
  trackPanelErrors,
} from './helpers';
import { settleToasts } from '../shots';

/**
 * Block service workers. A fresh browser context loads Home Assistant, installs its
 * service worker, and the page then reloads by itself about 8 seconds after the first
 * load (seen on /home-keeper, /lovelace/0 and /profile/general, with no test action).
 * A slow runner moves a test step across that moment: an `evaluate` dies with
 * "Execution context was destroyed", a new document has no `hass` yet, and an open
 * row or dialog is gone. With the worker blocked, no reload happens.
 */
test.use({ serviceWorkers: 'block' });

test.describe('Home Keeper panel — Settings tab', { tag: '@responsive' }, () => {
  test('Settings tab renders the options form and deep-links', async ({ page }) => {
    const errors = trackPanelErrors(page, [BLOCKED_SERVICE_WORKER_ERROR]);
    await openPanel(page);
    const panel = page.locator('home-keeper-panel').first();

    // Each section is asked for by name rather than assumed to be on the page: a
    // narrow screen renders the index and opens one section at a time, so "they are
    // all visible at once" is a desktop-only claim. Reaching for them one at a time
    // asserts the thing that is true at every width — each is reachable and renders.
    await openSettingsSection(panel, 'problem');
    // The ha-form mirror of the options flow is rendered. The problem-sensor card
    // renders as two forms — the sync switch, then the exclusions indented behind
    // it — so both halves have to be on screen for the card to be usable.
    await expect(panel.locator('#hk-settings ha-form')).toHaveCount(2);
    await expect(panel.locator('#hk-settings ha-form').first()).toBeVisible();
    await expect(panel.locator('#hk-settings ha-form').last()).toBeVisible();
    // …and so is the Shopping list card, which is where the buy-reminder sync
    // is turned on.
    await openSettingsSection(panel, 'shopping');
    await expect(panel.locator('#hk-settings-shopping ha-form')).toBeVisible();
    // …and the Profiles card, which is where a saved filter is edited — and, inside
    // each one, the to-do list it syncs its tasks onto.
    await openSettingsSection(panel, 'profiles');
    await expect(panel.locator('#hk-profiles')).toBeVisible();
    await expect(panel.locator('#hk-profile-add')).toBeVisible();
    // The built-in profile is always first, with its list and no Delete button.
    const builtIn = panel.locator('#hk-profiles .hk-item-card').first();
    await expect(builtIn.locator('.hk-item-name')).toHaveText('All tasks');
    await expect(builtIn.locator('.hk-sync-chip')).toContainText('Home Keeper Tasks');
    await builtIn.locator('> .hk-item-header').click();
    await expect(builtIn.locator('.hk-item-body')).toContainText('use task and buy task');
    await expect(builtIn.locator('.hk-notify-delete')).toHaveCount(0);
    // Deep-linked: the panel URL reflects the settings view (so Back/Forward work).
    await expect.poll(() => page.url()).toContain('/home-keeper/settings');

    expect(errors, `panel errors:\n${errors.join('\n')}`).toHaveLength(0);
  });


  test('a notification exposes its channel and urgency, and says what they do', async ({
    page,
  }) => {
    // The Notifications card had no assertion of its own, only a screenshot — and a
    // screenshot cannot tell a rendered control from a missing one. These two fields
    // are also the ones whose *labels* carry the feature: "Notification channel" is
    // Android's word and means nothing on iPhone, so the helper text below each is
    // the whole answer to "does this do anything on my phone?".
    await callService('home_keeper', 'set_options', {
      profiles: [
        {
          id: 'e2e_notify_profile',
          name: 'Everything',
          filter: { status: 'all', labels: [], areas: [], devices: [] },
        },
      ],
      notifications: [
        {
          id: 'e2e_notify',
          name: 'Medication',
          profile_id: 'e2e_notify_profile',
          targets: [],
          actions: ['complete', 'snooze'],
          style: 'walk',
          snooze_hours: 24,
          channel: 'Medication',
          urgency: 'critical',
          icon: 'mdi:pill',
          color: '#e53935',
          auto: { overdue: false, due_soon: false },
        },
      ],
    });
    try {
      const errors = trackPanelErrors(page, [BLOCKED_SERVICE_WORKER_ERROR]);
      await openPanel(page);
      const panel = page.locator('home-keeper-panel').first();
      // Home Assistant raises its own "Home Assistant has started!" toast on a cold
      // boot, into the same slot this test reads at the end. Clear it here, before
      // the row is open: settling later gives Home Assistant time to replace the
      // custom-panel element, and a fresh panel folds every row again.
      await settleToasts(page);
      await openSettingsSection(panel, 'notifications');
      const card = panel.locator('#hk-notifications');
      await expect(card).toBeVisible();
      // Rows collapse by default, so open the seeded one to reach its editor.
      // Guarded rather than a bare click, for that same panel swap.
      const row = card.locator('.hk-item-card').first();
      const openRow = async (): Promise<void> => {
        const header = row.locator('> .hk-item-header');
        if ((await header.getAttribute('aria-expanded')) !== 'true') await header.click();
        await expect(row.locator('.hk-item-body ha-form').first()).toBeVisible();
      };
      await openRow();
      // A notification row is 3 forms, not 1: the profile picker, the delivery fields,
      // and the 2 triggers inside their own indented group. Only the direct children
      // of the body are the first 2, in that order, so the delivery half is `nth(1)`.
      const form = row.locator('.hk-item-body > ha-form').nth(1);
      await expect(form).toBeVisible();

      // "Recipients" is not limited to phones (#521): its label says so, and the help under
      // it says what `persistent_notification` does that a phone does not.
      await expect(form).toContainText('Recipients');
      await expect(form).not.toContainText('mobile apps');
      await expect(form).toContainText('no buttons');
      // The list offers it next to the phone service of the fixture.
      await openSendTo(form);
      await expect(page.getByText('persistent_notification', { exact: true }).first()).toBeVisible();
      await page.keyboard.press('Escape');

      // Both controls are drawn, under the labels the locale file gives them.
      await expect(form).toContainText('Notification channel');
      await expect(form).toContainText('Urgency');
      // …and each explains itself, including the two things a user cannot guess: that
      // iPhone has no channels, and that Critical needs a permission there.
      await expect(form).toContainText(/iPhone has no channels/i);
      await expect(form).toContainText(/Critical Alerts allowed for Home Assistant/i);
      // The saved channel round-tripped into the field rather than rendering blank.
      await expect
        .poll(() =>
          form.locator('input').evaluateAll((els) => els.map((e) => (e as HTMLInputElement).value)),
        )
        .toContain('Medication');

      // The look pair renders too, from the same locale file.
      await expect(form).toContainText('Notification icon');
      // The label carries the scope, because the field is inert on Android.
      await expect(form).toContainText('Accent color (iPhone)');
      // …and each says what the phone does with it. These 2 are the fields a
      // maintainer tested on Android and read as broken: Android draws the icon in the
      // status bar only, and ignores the color outright from 12 on.
      await expect(form).toContainText(/icon in the status bar/i);
      await expect(form).toContainText(/Android 12 and later ignore it/i);
      // The icon picker and the color swatch are Home Assistant's own selectors, so
      // what this pins is that the schema reaches them — a mistyped selector name
      // renders nothing at all and `ha-form` says nothing about it.
      await expect(form.locator('ha-selector-icon')).toHaveCount(1);
      // Underscore, not a dash: Home Assistant names the element after the raw
      // selector key, so `color_rgb` renders as `ha-selector-color_rgb` while `icon`
      // renders as `ha-selector-icon`.
      await expect(form.locator('ha-selector-color_rgb')).toHaveCount(1);

      // The row header carries the icon as a chip, filled with the saved color. This
      // is what makes the collapsed list a legend, so it is asserted on rather than
      // left to the screenshot: a capture cannot tell a chip from a missing one.
      const chip = row.locator('> .hk-item-header .hk-notify-chip');
      await expect(chip).toBeVisible();
      await expect(chip.locator('ha-icon')).toHaveAttribute('icon', 'mdi:pill');
      await expect
        .poll(() => chip.evaluate((el) => getComputedStyle(el).backgroundColor))
        .toBe('rgb(229, 57, 53)');

      // Test sits beside Delete, so the delivery just configured can be checked on the
      // phone rather than waited for. Its pair sits between them and offers whichever
      // card the live state is not about to send.
      const actions = card.locator('.hk-item-actions').first();
      await expect(actions.locator('.hk-notify-test')).toHaveText('Test');
      await expect(actions.locator('.hk-notify-test-alt')).toBeVisible();
      await expect(actions.locator('.hk-notify-delete')).toBeVisible();

      // This notification has no target, so Test sends nothing and says what to do,
      // in the panel language. The service's own refusal came back through
      // `call_service` in English with advice about a service field (X09-2). That
      // message is the reason Test stays enabled with no target configured: it says
      // what to do about it, which a disabled button cannot.
      await openRow();
      await actions.locator('.hk-notify-test').click();
      const toast = page.locator('.message');
      await expect(toast).toContainText('Choose a device in "Recipients" first.');

      // The panel stays up and does not log an error of its own.
      await expect(panel.locator('#hk-notifications')).toBeVisible();
      expect(errors, `panel errors:\n${errors.join('\n')}`).toHaveLength(0);
    } finally {
      await callService('home_keeper', 'set_options', { notifications: [], profiles: [] });
    }
  });

  test('Test reports a delivery, and a typed channel reaches storage (#255)', async ({ page }) => {
    // Two halves of one report on #255. The seeded-value test above proves the field
    // *renders*; nothing proved a channel typed into it is stored, and nothing drove
    // Test against a notification that actually has something to send. Both are what
    // the reporter hit.
    // Overdue, so the profile's queue is not empty and the send is a real one.
    const taskId = await createTask({
      name: 'Take the bins out',
      recurrence_type: 'one-off',
      due: '2026-01-02T09:00:00-04:00',
    });
    await callService('home_keeper', 'set_options', {
      profiles: [
        {
          id: 'e2e_send_profile',
          name: 'Everything',
          filter: { status: 'all', labels: [], areas: [], devices: [] },
        },
      ],
      notifications: [
        {
          id: 'e2e_send',
          name: 'Bins',
          profile_id: 'e2e_send_profile',
          // The one target that never leaves the instance, so the send is real
          // without a phone in the loop.
          targets: ['persistent_notification'],
          actions: ['complete'],
          style: 'walk',
          snooze_hours: 24,
          channel: '',
          urgency: 'normal',
          auto: { overdue: false, due_soon: false },
        },
      ],
    });
    try {
      const errors = trackPanelErrors(page, [BLOCKED_SERVICE_WORKER_ERROR]);
      await openPanel(page);
      const panel = page.locator('home-keeper-panel').first();
      await settleToasts(page);
      await openSettingsSection(panel, 'notifications');
      const card = panel.locator('#hk-notifications');
      const row = card.locator('.hk-item-card').first();
      const openRow = async (): Promise<void> => {
        const header = row.locator('> .hk-item-header');
        if ((await header.getAttribute('aria-expanded')) !== 'true') await header.click();
        await expect(row.locator('.hk-item-body ha-form').first()).toBeVisible();
      };
      await openRow();
      // The delivery half of the row's 3 forms — see the note in the test above.
      const form = row.locator('.hk-item-body > ha-form').nth(1);

      // Type a channel and let the per-keystroke debounce settle. The assertion is on
      // *stored* options, not on the field: a value that only lives in the form is
      // exactly the failure the reporter saw on the phone.
      // Channel is the delivery half's only text field. Asserted by its label rather
      // than taken on trust, so a reordered schema fails here instead of quietly
      // typing into another field.
      const channelField = form.locator('ha-selector-text').first();
      await expect(channelField).toContainText('Notification channel');
      await channelField.locator('input').fill('Trash');
      await expect
        .poll(
          () =>
            page.evaluate(async () => {
              const hass = (document.querySelector('home-assistant') as any).hass;
              const res = await hass.callWS({ type: 'home_keeper/get_options' });
              return res.options.notifications.find((n: any) => n.id === 'e2e_send')?.channel;
            }),
          { timeout: 15_000 },
        )
        .toBe('Trash');

      // A due task, a real target: Test delivered, so it must say so. It reported
      // "no task is due" because `notify` answers `sent` with the *task id* it walked
      // to, and the panel read that string as a count.
      await settleToasts(page);
      await openRow();
      await card.locator('.hk-notify-test').first().click();
      const toast = page.locator('.message');
      await expect(toast).toContainText('Notification sent.');
      await expect(toast).not.toContainText('sent nothing');

      // The other half of the pair. This profile has a task, so the offer beside Test
      // is the all-clear — and pressing it delivers that card instead. Together the
      // two buttons cover both outcomes without editing the data to reach either.
      await settleToasts(page);
      await openRow();
      const alt = card.locator('.hk-notify-test-alt').first();
      await expect(alt).toHaveText('Test all clear');
      await alt.click();
      await expect(toast).toContainText('All-clear notification sent.');

      expect(errors, `panel errors:\n${errors.join('\n')}`).toHaveLength(0);
    } finally {
      await deleteTask(taskId);
      await callService('home_keeper', 'set_options', { notifications: [], profiles: [] });
    }
  });

  test('a target picked in Recipients is stored and its Test reaches Home Assistant (#521)', async ({
    page,
  }) => {
    // The picker used to list phones only, so `persistent_notification` could not be
    // chosen. Listing it is half of the fix. This test does the whole walk a user with
    // no phone does: pick it in the form, check that it is stored, press Test, and read
    // the delivered notification back from Home Assistant itself. Every other test of
    // this target seeds it through `set_options` and never touches the picker.
    const label = 'hk_e2e_pick_521';
    const taskId = await createTask({
      name: 'Rinse the compost bin',
      recurrence_type: 'floating',
      interval: 7,
      unit: 'days',
      labels: [label],
    });
    await callService('home_keeper', 'set_options', {
      profiles: [
        {
          id: 'e2e_pick_profile',
          name: 'Compost',
          filter: { status: 'all', labels: [label], areas: [], devices: [] },
        },
      ],
      notifications: [
        {
          id: 'e2e_pick',
          name: 'Compost walk',
          profile_id: 'e2e_pick_profile',
          targets: [],
          actions: ['complete'],
          style: 'walk',
          snooze_hours: 24,
          channel: '',
          urgency: 'normal',
          auto: { overdue: false, due_soon: false },
        },
      ],
    });
    await callService('persistent_notification', 'dismiss_all', {});
    try {
      const errors = trackPanelErrors(page, [BLOCKED_SERVICE_WORKER_ERROR]);
      await openPanel(page);
      const panel = page.locator('home-keeper-panel').first();
      await settleToasts(page);
      await openSettingsSection(panel, 'notifications');
      const card = panel.locator('#hk-notifications');
      const row = card.locator('.hk-item-card').first();
      const header = row.locator('> .hk-item-header');
      if ((await header.getAttribute('aria-expanded')) !== 'true') await header.click();
      const form = row.locator('.hk-item-body > ha-form').nth(1);
      await expect(form).toBeVisible();

      // Pick it from the list, the way a user does.
      await openSendTo(form);
      await page.getByText('persistent_notification', { exact: true }).first().click();
      await page.keyboard.press('Escape');
      await expect
        .poll(
          () =>
            page.evaluate(async () => {
              const hass = (document.querySelector('home-assistant') as any).hass;
              const res = await hass.callWS({ type: 'home_keeper/get_options' });
              return res.options.notifications.find((n: any) => n.id === 'e2e_pick')?.targets;
            }),
          { timeout: 15_000 },
        )
        .toEqual(['persistent_notification']);

      await settleToasts(page);
      if ((await header.getAttribute('aria-expanded')) !== 'true') await header.click();
      await row.locator('.hk-notify-test').click();
      await expect(page.locator('.message')).toContainText('Notification sent.');

      // What Home Assistant now holds: the walk's first task as title, the due phrase
      // as message. Read through the same websocket the notifications drawer uses.
      await expect
        .poll(
          () =>
            page.evaluate(async () => {
              const hass = (document.querySelector('home-assistant') as any).hass;
              const all = await hass.callWS({ type: 'persistent_notification/get' });
              return all.map((n: any) => ({ title: n.title, message: n.message }));
            }),
          { timeout: 15_000 },
        )
        .toEqual([{ title: 'Rinse the compost bin', message: 'Due now.' }]);
      expect(errors, `panel errors:\n${errors.join('\n')}`).toHaveLength(0);
    } finally {
      await callService('persistent_notification', 'dismiss_all', {});
      await deleteTask(taskId);
      await callService('home_keeper', 'set_options', { notifications: [], profiles: [] });
    }
  });

  test('two notifications configured back to back both keep their channel (#255)', async ({
    page,
  }) => {
    // The reporter's second finding: the panel said "Saved" and the channel was gone on
    // the next load. Configuring one notification and starting on the next is the
    // ordinary way to use this card, and the autosave debounce dropped the first row's
    // write. The unit suite pins the mechanism; this proves it through a real `ha-form`
    // and a real config-entry round trip, which is where it was actually seen.
    await callService('home_keeper', 'set_options', {
      profiles: [
        {
          id: 'e2e_two_profile',
          name: 'Everything',
          filter: { status: 'all', labels: [], areas: [], devices: [] },
        },
      ],
      notifications: ['Bins', 'Medication'].map((name, i) => ({
        id: `e2e_two_${i}`,
        name,
        profile_id: 'e2e_two_profile',
        targets: [],
        actions: ['complete'],
        style: 'walk',
        snooze_hours: 24,
        channel: '',
        urgency: 'normal',
        auto: { overdue: false, due_soon: false },
      })),
    });
    try {
      const errors = trackPanelErrors(page, [BLOCKED_SERVICE_WORKER_ERROR]);
      await openPanel(page);
      const panel = page.locator('home-keeper-panel').first();
      await settleToasts(page);
      await openSettingsSection(panel, 'notifications');
      const card = panel.locator('#hk-notifications');
      for (const h of await card.locator('.hk-item-card > .hk-item-header').all()) {
        if ((await h.getAttribute('aria-expanded')) !== 'true') await h.click();
      }
      await expect(card.locator('.hk-item-body ha-form').first()).toBeVisible();
      const channelOf = (row: number) =>
        card.locator('.hk-item-card').nth(row).locator('ha-selector-text').nth(1).locator('input');

      // Type into the first row, then move to the second without pausing — the debounce
      // window is 600ms and a person crosses it easily.
      await channelOf(0).click();
      await page.keyboard.type('Trash', { delay: 30 });
      await channelOf(1).click();
      await page.keyboard.type('Medication', { delay: 30 });

      await expect
        .poll(
          () =>
            page.evaluate(async () => {
              const hass = (document.querySelector('home-assistant') as any).hass;
              const res = await hass.callWS({ type: 'home_keeper/get_options' });
              return res.options.notifications.map((n: any) => n.channel);
            }),
          { timeout: 15_000 },
        )
        .toEqual(['Trash', 'Medication']);

      expect(errors, `panel errors:\n${errors.join('\n')}`).toHaveLength(0);
    } finally {
      await callService('home_keeper', 'set_options', { notifications: [], profiles: [] });
    }
  });

  test('a profile a notification uses cannot be deleted, and the panel names it', async ({
    page,
  }) => {
    // Deleting the profile used to succeed and take the notification down with it: the
    // notification kept the id, found no profile behind it and sent nothing, with
    // nothing on screen to say so. Now the backend refuses the save, and the panel says
    // which notification is in the way rather than offering a button that can only
    // produce an error.
    await callService('home_keeper', 'set_options', {
      profiles: [
        {
          id: 'e2e_guard_used',
          name: 'Held profile',
          filter: { status: 'all', labels: [], areas: [], devices: [] },
        },
        {
          id: 'e2e_guard_free',
          name: 'Free profile',
          filter: { status: 'all', labels: [], areas: [], devices: [] },
        },
      ],
      notifications: [
        {
          id: 'e2e_guard_notify',
          name: 'Bin day',
          profile_id: 'e2e_guard_used',
          targets: [],
          actions: ['complete'],
          style: 'walk',
          snooze_hours: 24,
          channel: '',
          urgency: 'normal',
          auto: { overdue: false, due_soon: false },
        },
      ],
    });
    try {
      const errors = trackPanelErrors(page, [BLOCKED_SERVICE_WORKER_ERROR]);
      await openPanel(page);
      const panel = page.locator('home-keeper-panel').first();
      await settleToasts(page);
      await openSettingsSection(panel, 'profiles');
      const card = panel.locator('#hk-profiles');
      await expect(card).toBeVisible();

      const rowFor = (name: string) =>
        card.locator('.hk-item-card').filter({ hasText: name }).first();
      const openRow = async (name: string) => {
        // A profile row contains a *second* `.hk-item-card` — the sync group — so
        // take this row's own header rather than both.
        const header = rowFor(name).locator('> .hk-item-header');
        if ((await header.getAttribute('aria-expanded')) !== 'true') await header.click();
      };

      // The held profile: blocked, and the notification is named.
      await openRow('Held profile');
      await rowFor('Held profile').locator('> .hk-item-body .hk-notify-delete').click();
      const scrim = page.locator('.hk-confirm-scrim');
      await expect(scrim).toBeVisible();
      await expect(scrim).toContainText('Bin day');
      await expect(scrim.locator('ha-button')).toHaveCount(1);
      await scrim.locator('ha-button').click();
      await expect(scrim).toBeHidden();

      // Nothing was sent, so the profile is still there.
      expect(
        await page.evaluate(async () => {
          const hass = (document.querySelector('home-assistant') as any).hass;
          const res = await hass.callWS({ type: 'home_keeper/get_options' });
          return res.options.profiles.map((p: any) => p.id);
        }),
      ).toContain('e2e_guard_used');

      // The free profile: asked for first, then deleted.
      await openRow('Free profile');
      await rowFor('Free profile').locator('> .hk-item-body .hk-notify-delete').click();
      await expect(scrim).toBeVisible();
      await scrim.locator('ha-button', { hasText: 'Delete' }).click();
      await expect
        .poll(
          () =>
            page.evaluate(async () => {
              const hass = (document.querySelector('home-assistant') as any).hass;
              const res = await hass.callWS({ type: 'home_keeper/get_options' });
              return res.options.profiles.map((p: any) => p.id);
            }),
          { timeout: 15_000 },
        )
        .toEqual(['home_keeper_all_tasks', 'e2e_guard_used']);

      expect(errors, `panel errors:\n${errors.join('\n')}`).toHaveLength(0);
    } finally {
      await callService('home_keeper', 'set_options', { notifications: [], profiles: [] });
    }
  });

  test('the problem-sensor toggle explains what clears a synced task', async ({ page }) => {
    // The consequences of the toggle aren't guessable from its label: such a task
    // closes only when its source integration clears the problem, so its reminders
    // offer Snooze rather than Mark done. The helper says so in place.
    await openPanel(page);
    const panel = page.locator('home-keeper-panel').first();
    await openSettingsSection(panel, 'problem');
    const card = panel.locator('#hk-settings');
    await expect(card.locator('ha-form').first()).toBeVisible();
    await expect(card).toContainText(/closes only when the source integration/i);
    await expect(card).toContainText(/offers Snooze in place of Mark done/i);
  });

  test('a notification says what its profile sends, and heads its switches Triggers', async ({
    page,
  }) => {
    // #313. The reporter turned on "Auto-send when overdue" and received a digest of
    // tasks that were not due for months. The switch only starts the notification; the
    // tasks come from the profile's Include field, in the card above. Both halves of
    // the answer are asserted here, against the real panel, because a screenshot
    // cannot tell a rendered sentence from a missing one.
    await callService('home_keeper', 'set_options', {
      profiles: [
        {
          id: 'e2e_scope_profile',
          name: 'Everything',
          filter: { status: 'all', labels: [], areas: [], devices: [] },
        },
      ],
      notifications: [
        {
          id: 'e2e_scope',
          name: 'Walk my chores',
          profile_id: 'e2e_scope_profile',
          targets: [],
          actions: ['complete'],
          style: 'digest',
          snooze_hours: 24,
          channel: 'Chores',
          urgency: 'normal',
          auto: { overdue: true, due_soon: false },
        },
      ],
    });
    try {
      const errors = trackPanelErrors(page, [BLOCKED_SERVICE_WORKER_ERROR]);
      await openPanel(page);
      const panel = page.locator('home-keeper-panel').first();
      await settleToasts(page);
      await openSettingsSection(panel, 'notifications');
      const row = panel.locator('#hk-notifications .hk-item-card').first();
      const header = row.locator('> .hk-item-header');
      if ((await header.getAttribute('aria-expanded')) !== 'true') await header.click();
      await expect(row.locator('.hk-item-body ha-form').first()).toBeVisible();

      // The profile is set to every scheduled task, so the line under the picker says
      // so in words. This is the sentence that answers the report.
      const scope = row.locator('.hk-notify-scope');
      await expect(scope).toContainText('Everything includes every scheduled task.');
      await expect(scope.locator('button')).toHaveText('Edit this profile');

      // The 2 switches sit under a heading that says which half they are.
      const triggers = row.locator('.hk-indent').first();
      await expect(triggers.locator('.hk-eyebrow')).toHaveText('Triggers');
      await expect(triggers).toContainText(/Profiles determine which tasks/i);
      await expect(triggers).toContainText(/Triggers determine when/i);
      await expect(triggers).toContainText('Overdue message');
      await expect(triggers).toContainText('Due soon message');
      // …and the way out to a trigger the 2 switches cannot express.
      await expect(triggers.locator('a')).toHaveAttribute(
        'href',
        /\/docs\/guide\/notifications#automation-examples$/,
      );

      // The link opens the profile it names, expanded, in the card above.
      await scope.locator('button').click();
      await expect.poll(() => page.url()).toContain('/home-keeper/settings/profiles');
      await expect(
        panel
          .locator('#hk-profiles .hk-item-card')
          .filter({ hasText: 'Everything' })
          .first()
          .locator('.hk-item-body ha-form')
          .first(),
      ).toBeVisible();

      expect(errors, `panel errors:\n${errors.join('\n')}`).toHaveLength(0);
    } finally {
      await callService('home_keeper', 'set_options', { notifications: [], profiles: [] });
    }
  });
});

/**
 * `/home-keeper/settings` with no section names the whole page, which only the wide
 * layout draws — a narrow screen answers the same URL with the section index, and
 * `settings-narrow.spec.ts` owns that half. Untagged so it runs once, at desktop.
 */
test.describe('Home Keeper panel — the bare Settings URL', () => {
  test('a settings detail URL deep-links straight to the Settings tab', async ({ page }) => {
    await page.goto('/home-keeper/settings');
    const panel = page.locator('home-keeper-panel').first();
    await expect(panel.locator('#hk-settings ha-form').first()).toBeVisible();
  });
});

/**
 * The rail is the wide layout's table of contents, so it only exists here — untagged,
 * desktop only.
 */
test.describe('Home Keeper panel — the Settings rail', () => {
  test('a rail click re-marks the page in place and scrolls from where you are', async ({
    page,
  }) => {
    // Clicking a rail entry used to rebuild the whole page to move one mark, which is
    // what made the scroll jump: the replacement is briefly a fraction of its height
    // (the `ha-form`s in it render after the swap), the browser clamps the scroll to
    // that shorter page, and the smooth scroll the rail asked for then crawls back
    // down from the top. Node identity is what pins the fix — a full render replaces
    // `shadowRoot.innerHTML`, so nothing marked beforehand would survive it.
    await page.goto('/home-keeper/settings');
    const panel = page.locator('home-keeper-panel').first();
    await expect(panel.locator('.hk-settings-rail')).toBeVisible();
    await expect(panel.locator('#hk-companions')).toBeVisible();

    const moved = await panel.evaluate(async (el: HTMLElement) => {
      const root = el.shadowRoot as ShadowRoot;
      const page_ = document.scrollingElement as HTMLElement;
      (root.getElementById('hk-settings-general') as HTMLElement).dataset.e2eKept = 'yes';
      // Start halfway down, so a jump to the top is a fall the samples below can see.
      page_.scrollTop = Math.round(page_.scrollHeight * 0.45);
      await new Promise((done) => setTimeout(done, 200));
      const start = page_.scrollTop;

      // Sample every frame across the click and the scroll it starts.
      const seen: number[] = [];
      const until = Date.now() + 1200;
      const tick = (): void => {
        seen.push(Math.round(page_.scrollTop));
        if (Date.now() < until) requestAnimationFrame(tick);
      };
      tick();
      (root.querySelector('.hk-rail-link[data-section="companions"]') as HTMLElement).click();
      await new Promise((done) => setTimeout(done, 1400));
      return {
        kept: (root.getElementById('hk-settings-general') as HTMLElement)?.dataset.e2eKept,
        start,
        low: Math.min(...seen),
        end: seen[seen.length - 1],
      };
    });

    // The page it scrolled is the page that was already there.
    expect(moved.kept, 'the rendered Settings page should survive a rail click').toBe('yes');
    // Companions is the last section, so the scroll runs down the page — and never
    // starts by falling to the top of it.
    expect(moved.low).toBeGreaterThanOrEqual(moved.start - 4);
    expect(moved.end).toBeGreaterThan(moved.start);

    // …and the rail says where the reader now is, in the URL and on the entry.
    await expect.poll(() => page.url()).toContain('/home-keeper/settings/companions');
    await expect(panel.locator('.hk-rail-link[data-section="companions"]')).toHaveAttribute(
      'aria-current',
      'page',
    );
  });
});
