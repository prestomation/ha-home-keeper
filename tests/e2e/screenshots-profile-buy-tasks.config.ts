/** Config for the standalone capture of buy tasks in a profile. */
import { captureConfig } from './capture-config';
import { DESKTOP_PROJECT } from './playwright.config';

export default captureConfig('screenshots-profile-buy-tasks.capture.ts', {
  projects: [{ name: DESKTOP_PROJECT.name, use: { ...DESKTOP_PROJECT.use, deviceScaleFactor: 2 } }],
});
