/** Config for the standalone declarative-companion screenshot capture. */
import { captureConfig } from './capture-config';

export default captureConfig('screenshots-declarative.capture.ts', {
  timeout: 120_000,
  // A stuck step fails in seconds and names itself, before the test limit.
  use: { actionTimeout: 15_000, navigationTimeout: 30_000 },
});
