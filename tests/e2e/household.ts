/**
 * A task that 3 persons take in turn (#561). Shared by the spec, the screenshot capture
 * and the walkthrough, so the 3 show the same records. The persons Ana, Ben and Cy are
 * in tests/integration/ha_config/configuration.yaml.
 *
 * Each caller deletes the task that this makes, because the container's store is the
 * committed seed fixture.
 */
import { expect, Locator, Page } from '@playwright/test';
import { callService, createTask } from './tests/helpers';

export const BINS = 'Take out the bins';

export function seedRotationTask(extra: Record<string, unknown> = {}): Promise<string> {
  return createTask({
    name: BINS,
    recurrence_type: 'floating',
    interval: 1,
    unit: 'weeks',
    rotation: { mode: 'round_robin', members: ['person.ana', 'person.ben', 'person.cy'] },
    ...extra,
  });
}

/** Clear what a test set on a part task. The task itself stays: its part makes it. */
export async function clearPartTask(id: string): Promise<void> {
  const empty = { assignee: null, rotation: null, labels: [], notes: '' };
  await callService('home_keeper', 'update_task', { task_id: id, ...empty });
}

/** A profile for each of 2 persons, and 1 for the tasks that nobody has. */
export const PERSON_PROFILES = [
  { id: 'person-ana', name: 'For Ana', filter: { status: 'all', assignees: ['person.ana'] } },
  { id: 'person-ben', name: 'For Ben', filter: { status: 'all', assignees: ['person.ben'] } },
  {
    id: 'person-nobody',
    name: 'For anyone',
    filter: { status: 'all', exclude_assignees: ['person.ana', 'person.ben'] },
  },
];

/** Add *profiles* to the saved ones. Returns the function that puts the old list back. */
export async function seedProfiles(profiles: unknown[]): Promise<() => Promise<void>> {
  const reply = await callService('home_keeper', 'list_profiles', {}, true);
  const saved = reply.profiles ?? [];
  await callService('home_keeper', 'set_options', { profiles: [...saved, ...profiles] });
  return async () => {
    await callService('home_keeper', 'set_options', { profiles: saved });
  };
}

/** Open the row of the profile *name* in Settings → Profiles. Returns its card. */
export async function openProfile(page: Page, name: string): Promise<Locator> {
  await page.goto('/home-keeper/settings/profiles', { waitUntil: 'domcontentloaded' });
  const card = page.locator('home-keeper-panel #hk-profiles .hk-item-card').filter({
    hasText: name,
  });
  await expect(async () => {
    const header = card.locator('> .hk-item-header');
    if ((await header.getAttribute('aria-expanded')) !== 'true') await header.click();
    await expect(card.locator('ha-selector-entity').first()).toBeVisible({ timeout: 3_000 });
  }).toPass({ timeout: 30_000 });
  return card;
}

/**
 * Pick *option* in the Rotation select of the open task form. The check is on the
 * effect: the form then shows the list of persons, so it has 2 person fields.
 */
export async function pickRotation(page: Page, panel: Locator, option: string): Promise<void> {
  const section = panel.locator('#hk-task-form-assignment');
  await expect(async () => {
    const item = page.getByRole('menuitem', { name: option }).first();
    if (!(await item.isVisible().catch(() => false))) {
      await section.locator('ha-select').click();
    }
    await item.click({ timeout: 3_000 });
    await expect(section.locator('ha-selector-entity')).toHaveCount(2, { timeout: 3_000 });
  }).toPass({ intervals: [500, 1_000, 2_000], timeout: 30_000 });
}
