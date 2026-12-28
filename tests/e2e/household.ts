/**
 * A task that 3 persons take in turn (#561). Shared by the spec, the screenshot capture
 * and the walkthrough, so the 3 show the same records. The persons Ana, Ben and Cy are
 * in tests/integration/ha_config/configuration.yaml.
 *
 * Each caller deletes the task that this makes, because the container's store is the
 * committed seed fixture.
 */
import { expect, Locator, Page } from '@playwright/test';
import { createTask } from './tests/helpers';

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
