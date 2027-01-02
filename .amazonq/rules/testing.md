---
title: Testing rules
summary: Which test tier covers what, how to write a test that can fail, and the e2e and translation gates.
---

# Testing rules

## Tiers and how to run them

| Tier | Where | Run |
|---|---|---|
| Unit (pure core) | `tests/unit` | `pytest tests/unit` |
| Frontend | `tests/frontend`, `frontend/test` | `bash ci/test-frontend.sh` |
| Integration | `tests/integration` (Docker HA) | `bash ci/test-python-integration.sh` |
| Browser | `tests/e2e` (Playwright) | `bash ci/e2e-up.sh` |
| Upgrade | `tests/upgrade` | stage fixtures with `bash ci/fetch-glues.sh` first |
| Companion contract | the repos of our companions | `python3 ci/companion_contract.py <name>` ([rules](ci-and-ha-versions.md#companion-contract-tests)) |
| Noise budget | `tests/noise` (Docker HA) | `bash ci/test-noise.sh` |
| Exploration | `tests/bombadil` (Bombadil, Docker HA) | `bash tests/bombadil/harness/run.sh` ([rules](ci-and-ha-versions.md#bombadil-exploration)) |
| Component | `tests/component` (real integration, HA test harness) | `bash ci/test-python-component.sh` |

- The pure unit lane needs only
  `pip install pytest PyYAML Babel hypothesis jsonschema python-dateutil Jinja2`.
  The full unit suite and the component tier add `requirements-ha-test.txt` (Python 3.14).
  `ci/setup-ci-deps.sh` puts all in `.venv`, and a hook puts that on `PATH` at the start.
- `tests/conftest.py` runs each pure module under its real dotted name
  (`custom_components.home_keeper.<mod>`) with stub parent packages, and registers
  `hk.<mod>` and `hk_<mod>` as aliases. Keep the real name: mutmut matches a mutant key to
  `__module__`. Keep `hk` a distinct package, not an alias of the real one, or
  `from . import x` in a module loaded as `hk.<mod>` pulls in the real HA siblings.
- After a local Docker run, restore `tests/integration/ha_config/.storage/home_keeper` and
  `core.config_entries`. Never commit state that a run changed.

## Dependencies

- **A missing test dependency fails the run. It never skips.** Import every package in
  `requirements-test.txt` plainly, so a broken environment does not look like a choice.
  Use `pytest.importorskip` only for `homeassistant` and `voluptuous`.
- **A dependency that changes what other tests skip stays out of `requirements-test.txt`.**
  `voluptuous-openapi` pulls in `voluptuous`, which decides whether `test_config_flow.py` runs.
  `ci/install-schema-deps.sh` installs it and `jsonschema` in the one job that needs them, under
  Home Assistant's constraints.
- **The published-schema gate runs only where `HK_SCHEMA_GATE` is set**: the mypy job in
  `lint.yml`, on a current Home Assistant. It greps the output to prove that the tests ran.
  Locally: `pip install homeassistant voluptuous-openapi jsonschema`, then
  `HK_SCHEMA_GATE=1 pytest tests/unit/test_generate_schema.py`.
- Give an opt-in gate a sibling in the lane every PR runs (`test_no_exported_value_is_null`).
- Never subtract the `EXCLUDED_*` keys from the published schema. They name what export
  omits, and import still accepts some of them. Keep `additionalProperties` open.

## Property-based tests

- Write a property test when the claim is about a whole domain ("the fast path always
  agrees with the slow one"). Write an ordinary test for a single case.
- They live in `tests/unit/test_*_properties.py`, share
  `tests/unit/property_strategies.py`, and carry the `property` marker.
- Build inputs with `models.build_task` or `assets.build_asset`. Never hand-roll a dict.
- A property holds for every input it can draw. If not, scope its generator. Pin a real defect with
  `xfail(strict=True)` and an `@example` reproducer. Never widen an assertion to swallow a failure.
- `HK_HYPOTHESIS_PROFILE` picks `dev` (default), `ci` (derandomized) or `mutmut` (no shrink). The
  runner scripts export it. Never cache `.hypothesis/` in CI. A `test_*_stateful.py` machine is
  fixed on a PR; `HK_STATEFUL_SEARCH=1` and `HK_STATEFUL_EXAMPLES` make `ha-beta.yml` search it.
- The mutation gate scores property tests. Each one names the mutant it kills; prove it by mutating
  the line and watching the test go red.
- **A frontend state machine is a pure step module with a `fast-check` model test** (`fc.commands`),
  and 1 test on the real element (`fc.asyncModelRun`). The model reads the truth from its fakes,
  never from the machine's fields. `HK_FC_PROFILE` picks `ci` (default, fixed seed), `long` (random
  seeds, by hand) or `stryker` (few runs): `tests/frontend/fc-profile.js`. `await` each `fc.assert`.
- **A link from one surface to another needs a test that goes there and back.** The surfaces are
  the card, a device page, a notification, a companion tab and the panel.

## Writing a test that can fail

- **Test the shipped function, never a copy.** To unit-test a module that imports HA,
  stub the HA symbols, register fakes for its HA siblings, load the real file as
  `hk.<mod>`, and patch its bindings. `test_calendar.py` and `test_device_heal.py` show it.
- **Check that a new test can fail.** Mutate the line and watch it go red. A fake that can
  only produce the passing case reports coverage that the code does not have.
- A known-broken contract gets `xfail(strict=True)`, never a weaker assertion.
- **A rule in Python and in TypeScript needs an entry in the
  [parity registry](../../tests/fixtures/parity.json) and a shared case file.** Python is the
  authority: on a disagreement, write the failing case, then fix the wrong side. Mark each side
  `# parity: <id>` or `// parity: <id>`. After a `corpus` rule changes, run `ci/parity-corpus.sh`.
- **A framework contract needs an integration test.** Device registry, entity registry
  and device automation behavior is invisible to a unit test that mocks the framework.
- **Cross-version behavior needs an upgrade test.** `tests/upgrade` boots a frozen
  pre-split HA, seeds it, then boots the current HA on the same config dir. Never bump
  the frozen pin: it defines what users upgrade from. A PR that changes the split repair
  (`devices.py`, `store.py`) runs the upgrade suite before it merges.
- **A panel assertion does not cover a native entity.** The panel and the `todo` and `calendar`
  entities are separate views of the store. Assert on the surface that must change.
- **Assert disappearance too.** Test a transition from both ends: present before, gone
  after (`expectAbsentFromActiveSurfaces`, `expectOnTodoList` in `tests/e2e/tests/helpers.ts`).
- **A second delivery path needs a test that removes the first one.**
  `tests/e2e/tests/card-registration.spec.ts` strips the card import from the shell and
  asserts that the card still renders. It blocks service workers and asserts that the
  unstripped shell had the import, so it cannot pass for the wrong reason.
- Never commit a real `.storage` dump. Build fixtures from synthetic data, and use each one.

## Browser tests

- Auth and onboarding are in `tests/e2e/global-setup.ts`. It also writes `PRESET_NUDGE_SEEN` to
  `home_keeper_preset_nudge` and dismisses the first-run intro, so no spec meets either. A step
  that shows one clears its key and writes it back after (`tests/e2e/user-data.ts`).
- **`trackPanelErrors` fails on any uncaught page error.** Allow one only in `ALLOWED_PAGE_ERRORS`
  (`helpers.ts`), with a reason. Broken HA code has no Home Keeper name in its stack.
- **A spec owns what it creates.** The container's task store is the committed seed fixture. Delete
  created ids in `afterEach` (`createTask`, `deleteTask` in `helpers.ts`) and give fixtures stable
  names, never a `Date.now()` suffix.
- **Seeded ids are real `uuid4`s**, reached through `tests/e2e/fixture-ids.ts`. Never paste a bare
  uuid into a spec. Renaming a fixture id also moves its blobs under
  `ha_config/home_keeper/documents/` and the `.gitignore` entry that names them.
- **Assert an `ha-select` pick by its effect**, and wrap the open, the click and the check
  in 1 `expect(...).toPass()` (`pickUntil` in `walkthrough.capture.ts`).
- **Verify a spec that touches browser plumbing with the CI browser.** CI runs Playwright's headless
  shell, and `CHROMIUM_EXEC` is an older full Chromium. Run it again with `CHROMIUM_EXEC` unset: `cd
  tests/e2e && CI=true npx playwright test <spec>`.
- A spec that rewrites a document with `route.fulfill` passes
  `--disable-features=LocalNetworkAccessChecks` in its own `test.use({ launchOptions })`, never in
  `playwright.config.ts`. `launchOptions` replaces the config's copy, so the spec sets
  `CHROMIUM_EXEC` itself.
- **Bring the container down before you clean the fixture.** Reset with `git clean -fdX
  tests/integration/ha_config/` before each capture, and check `git status tests/integration/`
  after. The clean deletes the bind mountpoint, and a running container then serves a 404 for the
  panel bundle.

### Three widths

- The suite has 3 Playwright projects: `desktop` (1280x720), `tablet` (820x1180) and
  `phone` (390x844). `tests/e2e/viewports.ts` is the only place that writes a width.
- A spec opts in with a tag that starts with `@`: `@responsive` (all 3), `@narrow` (phone and
  tablet), `@phone` or `@tablet`. Untagged runs on desktop only. The `@` matters, because Playwright
  also matches `grep` against the project name.
- A test that crosses a breakpoint stays untagged and resizes itself.
- Never name a tab bar in a spec. Use `gotoTab()`, `expectTabActive()` and
  `openSettingsSection()`, because CSS picks which bar shows.
- A viewport project sets the viewport only, never a device descriptor.
- Add each new surface with bordered controls to `VIEWS` in `outline-audit.spec.ts` (#554).
- A phone folds the task list's filter controls. A spec or a capture that uses a scope pill,
  Profile, Group by, Layout or Print labels on the Tasks tab calls `openListFilters(panel)` first.
- A capture config pins the desktop project with `captureConfig()` from
  `tests/e2e/capture-config.ts`. `--list` must show 1 project.
- Measure layout by relations, never by coordinates. Assert that a list is not empty first.

## Noise budget

`tests/noise` counts what each action writes: logbook rows, flips to and from `unavailable`,
`home_keeper_*` events, store writes and entry reloads, against `tests/noise/baseline.json`.

- `ci/test-noise.sh` runs it on its own Home Assistant, on a temporary copy of the fixture with the
  test-only `hk_noise_probe` integration added. The scenarios share state and run in file order. The
  `Noise budget` job in `integration.yml` runs it on each PR.
- **A budget is a maximum.** Some counters are `pinned` at 0 (a restart, an idle tick, a
  no-op call). A pinned counter changes only by hand, with a reason in the PR.
- **Change a budget on purpose.** `HK_NOISE_UPDATE=1 bash ci/test-noise.sh` writes the measured
  numbers, except pinned counters and known bugs. Commit the diff and say why in the PR body.
- **A known bug is a `known` entry** with the bug id, a `target` and a `now` per counter.
  It is a strict xfail for each counter, and `now` is exact: only a count equal to `now`
  is an expected failure. Above `now` fails. At or below `target` fails, so the PR that
  fixes the bug deletes the entry and sets the budget.
- **A part fix lowers `now` in the same PR.** A count between `target` and `now` fails
  too. If `now` stays high, a later regression up to the old value is not seen.
- **A new reload trigger, sync or listener gets a scenario** in
  `tests/noise/test_noise_budget.py` in the same PR.
- **State the loop guard.** Code that listens to a state, a registry or a bus event and
  writes the store, an entity or another integration says in a comment what stops its
  own write from coming back as an input (compare before write, an origin marker, a
  debounce, a fixed point). Name the guard in the PR body too.

## Blocking calls and the log gate

Home Assistant logs `Detected blocking call` for a file read on the event loop (#247).
- **`blockbuster` in the unit tests.** An autouse fixture (`tests/unit/conftest.py`) raises
  `BlockingError` on a blocking call. A fake `async_add_executor_job` uses `run_in_executor`.
- **The component tier** fails a test on a loop step over `LOOP_STEP_BUDGET` or a Home Keeper
  WARNING (`tests/component/conftest.py`). An opt-out needs a reason and a `test_opt_outs.py` row.
- **Python dev mode in the Docker lanes.** Only the integration and noise lanes set `HK_DEVMODE`.
  The seed turns Marketplace off; `test_integration_fixture_clean.py` says why.
- **The log gate.** Those 2 lanes save `ha.log` and run `python ci/check_ha_log.py --domain
  home_keeper --lane <lane> ha.log` last, also after a failed test. It fails on a warning or
  error from the integration's logger, on a blocking call that names it, and on a bad pattern
  (unawaited coroutine, unclosed resource, deprecation, a slow callback of 0.5 s or more, set
  by `--slow-callback-min`: shorter ones are chance on a shared runner, so never allowlist a
  timing line). `test_surfaces.py` in `tests/integration` calls diagnostics, options and services.
- **Allowlist an expected warning** in `ci/ha_log_allowlist.txt`: a reason comment, then a
  narrow regex (logger name and full message), for a warning that a test provokes on
  purpose. Fix a real finding. An entry that hid nothing in a run of its lane (default
  `integration`; `# lane: noise` sets another) is stale and fails the gate.

## Translations

The sources are `strings.json` and `locales/en.json`. For each locale, `test_translations_parity.py`
and `frontend/test/i18n.test.js` enforce:

- the same keys and `{token}` placeholders as English, with optional `{n}` for frontend plurals;
- no value identical to English, except the global `INTENTIONALLY_IDENTICAL` list and a
  per-locale `COGNATE_IDENTICAL` list of reviewed cognates;
- for the frontend, that every `t()` and `tn()` key exists, and each plural base has its CLDR forms.

`unused-keys-baseline.json` can only shrink. A Sonnet subagent reviews each new translation.
