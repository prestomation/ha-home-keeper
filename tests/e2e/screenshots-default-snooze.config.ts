/** Config for the default snooze length capture (see the .capture.ts beside). */
import { captureConfig } from './capture-config';

export default captureConfig('screenshots-default-snooze.capture.ts', {
  timeout: 120_000,
});
