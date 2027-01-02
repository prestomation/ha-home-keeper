---
title: CI, mutation testing and Home Assistant versions
summary: What each CI workflow gates, the mutation and typing gates, vale, and how to test the right Home Assistant.
---

# CI, mutation testing and Home Assistant versions

## Workflows

| Workflow | What it does |
|---|---|
| `lint.yml` | ruff, mypy (HA installed), vale, `docs-audit` (also `python3 ci/parity.py check`), `changelog-release-gap` (also `python3 ci/release-issues.py --check-docs`) |
| `test.yml` | vitest, pytest unit, HACS validation, hassfest; `component` runs `tests/component` ([testing.md](testing.md#blocking-calls-and-the-log-gate)) on a current Home Assistant and fails on a skip |
| `mutation.yml` | mutmut and Stryker on the changed code, 80% gate |
| `integration.yml` | Docker integration tests, the noise budget ([testing.md](testing.md#noise-budget)), and the upgrade suite against `stable`. The integration and noise jobs end with the log gate ([testing.md](testing.md#blocking-calls-and-the-log-gate)) |
| `companions.yml` | the Home Keeper tests of our companions against the PR ([Companion contract tests](#companion-contract-tests)) |
| `e2e.yml` | Docker and Playwright; uploads the report on a failure. 4 parts, each with its own Home Assistant; the required check `e2e` is green only if each part passes. Add a part when 1 takes more than 10 min, and never raise the 15 min limit |
| `walkthrough-preview.yml` | records the walkthrough, and publishes it for a panel change ([pr-workflow.md](pr-workflow.md#walkthrough-video)) |
| `ha-beta.yml` | nightly against HA `beta`: the integration, component, e2e, upgrade and typing tiers; gates nothing; opens and closes `ha-beta-regression`. `E2E components` names each frontend component that is gone. Its random model search has the `stateful-search-failure` issue, which a person closes after the fix |
| `bombadil.yml` | nightly and on demand; Bombadil explores the panel and the card; gates nothing ([Bombadil exploration](#bombadil-exploration)) |
| `pytest_coverage.yml` | the coverage comment on a PR (`post_coverage_to_pr.yml` for a fork) |
| `release.yml` | tags and publishes on merge ([changelog-and-release.md](changelog-and-release.md)) |
| `companion-issues.yml` | daily; comments on and closes each issue that a companion release fixed ([changelog-and-release.md](changelog-and-release.md#issues-that-a-companion-fixes)). A PR gets a dry run |
| `docs-deploy.yml` | pushes the live docs site after a stable, and the `next/` build after each release |
| `pages-publish.yml` | puts `gh-pages` online; each job that pushes to the branch starts it |

- `lint.yml` also fails when the top CHANGELOG section names an unreleased version that
  `manifest.json` does not carry, or when `manifest.json` and `PANEL_VERSION` differ.
- **Pin each third-party action to a full commit SHA**, with the tag as a trailing comment
  (`uses: owner/action@<sha> # v3.0.4`). Keep `actions/*` on version tags. Dependabot
  (`github-actions` in `.github/dependabot.yml`) opens the update PRs.
- **Dependabot PRs merge only after a human review.** No workflow merges them.
- **The workflow token is read-only by default.** Each workflow sets
  `permissions: contents: read` (or `{}`). A write scope goes on the 1 job that
  publishes, and that job runs no PR code: it gets the build output as an artifact.
- **Only `ci/publish-gh-pages.sh` pushes to `gh-pages`** ([reasons](../../docs/design/release.md)).
  Do not force a push, share a concurrency group or use a deploy action. A PR job takes the
  script from the default branch.
- **`fetch-depth: 0` always has `filter: blob:none`.** Without it, a checkout gets about
  50 GB of `gh-pages` files. If a check hides a failed file read, get the files in an earlier
  step (`lint.yml`). A preview job uses `fetch-depth: 2`: `git diff HEAD^1 HEAD` is the PR.
- **Each job has `timeout-minutes`.**
- **A PR check has a `concurrency` group that cancels only PR runs.** Copy the block of
  `e2e.yml` with a new group name. `tests/unit/test_ci_workflow_limits.py` checks it.
- **A sticky comment counts only if `github-actions[bot]` wrote it.** Match the marker
  and the author, so another user cannot hide or take over a bot comment.
- **Text from a fork artifact is untrusted.** A `workflow_run` job never checks out or
  runs it. It checks the size and the characters, and stops @-mentions before it posts.
- **A pipe hides a failure.** `pytest … | tee log` takes the exit status of `tee`. Put
  `set -o pipefail` at the top of each `run:` block that pipes a test runner, and write an
  output guard that names what must not appear, not only what must.
- **A diagnostic step must never fail the suite after it.** Version reports in
  `ha-beta.yml` carry `continue-on-error: true`.
- **A check that no PR runs shares its inputs with one that does.** `ha-beta.yml` runs
  only on a schedule, so its inputs come from files that a PR lane also reads.
- `ruff` selects `ASYNC` (not `ASYNC109`). It is weak: it misses a `Path` built with `/`.
- `ci/setup-ci-deps.sh` installs every CI dependency (Python into `.venv`, npm, vale,
  ffmpeg, Docker, Chromium). It is idempotent and safe to run again; `FORCE=1` reinstalls
  and `SKIP_*` leaves a part alone. The SessionStart log is `/tmp/setup-ci-deps.log`.

## Companion contract tests

`companions.yml` runs `ci/companion_contract.py` once for each companion in its `COMPANIONS`
table, at the `main` of the companion. The docstring says what it runs and gives the options.

- **A red job blocks the merge, also when the failure is on `main` too.** The job summary
  marks each failure as new or as also on `main`. Never add `continue-on-error`.
- **For a new failure, keep the old form** ([rule](changelog-and-release.md#breaking-changes)).
  If that is not possible, first merge a companion change that reads both forms.
- **For a failure also on `main`, correct the companion in its own PR**, then run the job again.
- **The Library has no row, and Car Keeper has only its preset check.** Their component tiers
  use a Home Keeper fake of their own, so a change here cannot make them fail. Add a tier
  when it uses `home_keeper.testing`.
- The upgrade suite is a different check. It uses companions at fixed commits.

## Bombadil exploration

`tests/bombadil` runs [Bombadil](../../tests/bombadil/README.md). It clicks, types and goes back
at random in the panel and the card, and checks properties on each state.

- **It is not a PR check.** A violation fails the job. Read its summary and the trace artifact.
- **Triage a red nightly within a week.** A product bug gets an issue from the coordinator. A
  fault of Home Assistant or of the test container gets a narrow allowlist entry.
- **Confirm a finding outside Bombadil.** Write the minimal steps as a Playwright script. Fix a
  real bug in its own PR, with a spec in `tests/e2e/tests` that fails before the fix.
- **Never weaken a property to get green.** Add a narrow pattern with a reason comment to an
  allowlist in `tests/bombadil/home-keeper.spec.ts`, only for a fault outside Home Keeper.
- **Keep the harness generic.** `tests/bombadil/harness/` names no Home Keeper element. The
  product properties, routes and targets live in `home-keeper.spec.ts` and `targets.json`.
- **Allow each URL that the product links to.** Bombadil offers no action on a page that it
  does not allow or on `about:blank`, and stops with `no actions available`. The card links to
  the panel, so the card target allows `/home-keeper`. `run.sh` starts such a run again.
- Pin the npm package to an exact version. Each release can change the trace format.

## Mutation testing

`mutation.yml` gates every PR at an 80% mutation score on the code that the PR changed.

```bash
bash ci/test-mutation-python.sh            # mutmut, changed functions only
bash ci/test-mutation-frontend.sh          # Stryker, changed line ranges only
# add --all to score the whole configured surface
```

- `ci/mutation_scope.py` maps the diff to mutmut name filters (changed line to enclosing
  function) and Stryker `--mutate` ranges. Scoring whole files would fail a PR for old debt.
- **The mutable surface is an allowlist** in 1 place per language: `only_mutate` in
  `[tool.mutmut]` (`pyproject.toml`) and `mutate` in `stryker.conf.json`. It holds the
  pure Python core (including `options.py` and `device_compat.py`, whose HA imports are
  `TYPE_CHECKING`-only) and the focused frontend modules. Widen it when you add unit tests
  that make the score mean something.
- It excludes modules that import HA at run time, data modules (`const.py`, the catalogs,
  `declarative_preset_text.py`), `backend_i18n.py`, `testing.py`, and `panel.ts`, the
  `panel-*.ts` modules, `card.ts` and `api.ts`, which are covered only through the element.
- The threshold is `[tool.mutation-gate] break`, mirrored in `thresholds.break`. Both
  runners fail on a mismatch. **Never lower it to get green.**
- **Kill a surviving mutant with a real assertion.** For a genuinely equivalent mutant,
  annotate the source (`# pragma: no mutate`, `// Stryker disable next-line <mutator>`)
  with a 1-line reason. Never disable a whole file.
- A test that reads `src/*.ts` off disk goes in a `*-parity.test.js` file.
  `vitest.stryker.config.js` excludes that suffix, because under Stryker it reads mutated
  source and kills mutants it never ran.
- **Keep the root `vitest` on version 4.** The Stryker vitest runner 10.0.0 runs no test
  per mutant under vitest 5, so every mutant survives. Dependabot holds the major back.
  Before a move, `bash ci/test-mutation-frontend.sh --all` must print
  `Ran N tests per mutant on average.` with N above 0.
- A PR that changes the npm manifests, the Stryker or vitest config, or the mutation
  scripts, and no TypeScript, is scored on `limits.ts`. `ci/mutation_report.py` fails a
  run in which no test ran against a scored mutant.
- **A unit test that reads a repo file needs that file in `also_copy`** (`[tool.mutmut]`).
  mutmut runs the tests in a copy without the other files. On a PR with no mutable Python,
  the job runs `ci/mutation_copy_check.py`: the unit tier in the same copy, with no mutants.
- Label a PR `skip-mutation` to bypass both jobs.

## Typing and quality scale

- The integration is fully typed, ships `py.typed`, and targets the **Platinum** quality
  scale. Keep the ledger in `custom_components/home_keeper/quality_scale.yaml` current
  when a change touches a rule.
- Run mypy before you push:
  `pip install -r requirements-typing.txt && mypy custom_components/home_keeper`.
- **`requirements-typing.txt` is the only place that names a mypy dependency.** `lint.yml`,
  `ha-beta.yml` and `ci/setup-ci-deps.sh` install from it. Add a new stub package there.
- `typings/voluptuous/*.pyi` makes mypy read `voluptuous` as probatio, the way HA 2026.9
  and later alias it. Delete the stubs when the code imports probatio directly.
- User-facing exceptions are localized ([architecture.md](architecture.md#localized-text)).

## Home Assistant versions

- **PRs test `stable`.** `HA_TAG` in `tests/integration/docker-compose.yml` defaults to
  it. Override locally with `HA_TAG=beta bash ci/e2e-up.sh`. The nightly tests `beta`, about
  4 weeks before a release.
- **The oldest supported HA is named in `ci/oldest-ha.env`, and nowhere else.** The
  Docker integration tier (`integration.yml`) runs on it for each PR, as well as on
  `stable`. `hacs.json` and the README badge must match it; `tests/unit/test_oldest_ha.py`
  fails if they do not. A failure on the oldest lane is a choice: fix the code, or drop
  that version (change those 3 places and add a CHANGELOG entry). Never skip the lane.
- **mypy runs on the newest HA only.** The stubs in `typings/voluptuous/` match HA 2026.9
  and later, so mypy on an older HA reports hundreds of false errors.
- **A job that installs HA runs on a Python at or above HA's floor, and checks what pip
  resolved.** On an older Python, pip goes back to an old HA and the job checks an API
  that nobody runs. Run `python ci/check-ha-version.py` (`--pre` for a pre-release) (#199).
- `[tool.mypy] python_version` follows HA's floor. HA's own source uses syntax from its
  minimum Python, and an older target cannot parse it.
- Read the version from `homeassistant.const.__version__`, not `homeassistant.__version__`.

## Vale

- The `vale` job runs the pinned `ai-tells` style, the shared `STE` style and the local
  `HomeKeeper` style ([writing-style.md](writing-style.md#vale)) over the
  files that `.vale.ini` names: `README.md`, `CHANGELOG.md`, `docs/guide/**/*.md`, the
  canonical `docs/*.md`, `docs/design/architecture.md`, `website/docs/intro.md`,
  `strings.json`, `services.yaml` and `locales/en.json`.
- The job is diff-scoped (`filter_mode: added`), but a rule applies to a whole block. An
  edit to 1 line of a paragraph puts the whole paragraph in scope. Compare the set of hits
  in each edited file with `origin/main`, not only the lines you touched.
- **`lint.yml` holds the only vale version.** `ci/setup-ci-deps.sh` reads it, so a local run
  uses the vale of CI. An old vale misses errors: compare `vale --version` with the pin.
  Keep at most 1 comma in a bullet after a modal or a pronoun, or `VerbTricolon` can fire.
- Run `vale sync && vale <paths>` locally. Disable an accepted false positive in
  `.vale.ini` (`ai-tells.RuleName = NO`) or inline with `<!-- vale ai-tells.RuleName = NO -->`.
  Use the same form for the other styles, such as `STE.Personification = NO`.
- No bot bumps `ai-tells.zip` in `.vale.ini` or the vale version. Bump them now and then.
- `STE.zip` is not pinned. `.vale.ini` reads the `latest` release of
  `prestomation/style-guides`, so a change to a shared rule reaches this repository at once.

## Preset upkeep

- Each integration preset pins the upstream commit last read (`verified.ref` in
  `declarative_presets_catalog.py`). Never edit a `verified` block by hand.
- `ci/check_preset_keys.py --report` lists the keys gone and added since each pin, and
  `--pin` moves the pins. `ci/find_preset_candidates.py` lists the integrations with
  duty-like keys that no preset covers, and `--mark` records a reviewed candidate in
  `ci/preset_candidates.json`.
- The scripts only find. The weekly `preset-upkeep` skill decides, edits the catalog and
  opens 1 draft PR. Neither script is a PR gate.
- The `open-work` skill only reports open work, sorted by who must act next.
- The `preview-comment` skill drafts a note to a reporter ([rule](pr-workflow.md)).
- The `coordinator` skill holds the standing rules of the coordinator session: the backlog,
  the 8-hour tick, workers and merges. Change a coordinator rule there, in the same PR.
