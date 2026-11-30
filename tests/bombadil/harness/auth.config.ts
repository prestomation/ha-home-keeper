/**
 * A Playwright config that runs only the e2e global setup. The setup completes the
 * Home Assistant onboarding, logs in in a real browser, and writes
 * `tests/e2e/.auth/state.json`. `tokens.mjs` reads the `hassTokens` value from it.
 * The config imports no package, so that it loads from outside `tests/e2e`.
 */
export default {
  globalSetup: '../../e2e/global-setup.ts',
  testDir: '.',
  testMatch: /^$/,
};
