/** Config for the standalone capture of the built-in profile. */
import { captureConfig } from './capture-config';
import { DESKTOP_PROJECT } from './playwright.config';

export default captureConfig('screenshots-built-in-profile.capture.ts', {
  projects: [{ name: DESKTOP_PROJECT.name, use: { ...DESKTOP_PROJECT.use, deviceScaleFactor: 2 } }],
});
