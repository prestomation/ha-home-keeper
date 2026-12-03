# Bombadil exploration

[Bombadil](https://github.com/antithesishq/bombadil) is a property-based test tool for web
UIs from Antithesis. It clicks, types, scrolls and goes back at random, and it checks a set of
properties on each state. This folder runs it on the Home Keeper panel and card in the e2e Home
Assistant.

This tier gates nothing. `.github/workflows/bombadil.yml` runs it nightly and on demand.

## Run it locally

1. Install Docker and the e2e dependencies (`ci/setup-ci-deps.sh` does both).
2. Build the panel: `bash ci/build-panel.sh`.
3. Run the 4 runs (panel and card, desktop and phone), 5 minutes each:

   ```bash
   bash tests/bombadil/harness/run.sh --minutes 5
   ```

4. Read `tests/bombadil/out/summary.md`. It has 1 row for each distinct finding.

Options:

- `--targets panel` or `--widths phone` selects runs. The names are in `targets.json`.
- `--out DIR` sets the folder for the traces, the logs and the summary.
- `CHROME=/path/to/chrome` sets the browser. The default is the Chromium in `/opt/pw-browsers`.

`run.sh` starts Home Assistant on a temporary copy of `tests/integration/ha_config` for each run.
The committed fixture does not change. Stop a container that is already on port 8123 first.

Bombadil offers no action on `about:blank` (tested with v0.8.0), and stops
with `Error: no actions available`. `run.sh` then starts that run again on a fresh Home Assistant
for the time that is left, up to 5 times. A page of the product always has the Wait action, so
this error is never a finding about the product.

## Read and replay a finding

```bash
cd tests/bombadil
npx bombadil trace out/<run>.bin --state 100..120     # the actions before state 120
npx bombadil trace out/<run>.bin --state 119..120 --screenshots shots/
npx bombadil browser inspect out/<run>.bin             # a web view of the trace
```

To replay a trace, give the same target and width as the run that made it:

```bash
bash tests/bombadil/harness/run.sh --targets panel --widths desktop --reproduce tests/bombadil/out/<run>.bin
```

A replay can diverge. Bombadil then stops with `reproduction and original test diverged`. A
replay that diverges still tells you that the steps depend on timing. To confirm a finding, write
the minimal steps as a short Playwright script, and add a spec to `tests/e2e/tests` with the fix.

## Files

| File | Kind | What it does |
|---|---|---|
| `home-keeper.spec.ts` | product | The Home Keeper properties, routes and options of the harness |
| `targets.json` | product | The start URLs, the allowed URLs and the widths |
| `harness/ha.ts` | generic | Properties and actions for any Home Assistant panel or card |
| `harness/reported.ts` | generic | The pure test of `failedCommandIsReported`; a unit test loads it |
| `harness/run.sh` | generic | Fresh Home Assistant, login, the runs and the summary |
| `harness/summary.mjs` | generic | Groups the violations of the traces into distinct findings |
| `harness/tokens.mjs` | generic | Copies the login of the e2e global setup for the specification |
| `harness/auth.config.ts` | generic | Runs only the e2e global setup |

A port copies `harness/`, `package.json`, `package-lock.json` and `tsconfig.json`
unchanged. It writes its own `home-keeper.spec.ts` and `targets.json`.

## Properties

The generic properties in `harness/ha.ts`:

- `noUncaughtExceptions` and `noConsoleErrors`. These read every error, also an error with an
  HA stack. The e2e helper `trackPanelErrors` keeps only text that names Home Keeper.
- `noFailedHttpRequest` reads the status of each request, also `fetch`.
- `harnessSeesWebsocket`. 10 s after a page load, the websocket wrapper must be on. Without it,
  the websocket properties below pass for no reason.
- `destructiveCommandIsConfirmed`. A `delete_*`, `remove_*` or real `import_data` command must
  follow a click on a confirmation button within 10 s. 2 s after the first such command, a
  new one needs a new confirmation. The Undo of the Done toast is the
  exception. The page wraps `hass.connection` to see each command.
- `failedCommandIsReported`. A failed write command shows a toast or an error `ha-alert` in an
  open dialog within 5 s. The backend sends `not_allowed` for a task validation error too, so
  the code alone does not decide. A read has its own
  retry and load error, and an `invalid_*` answer shows in its form.
- `userTextNeverRendersAsHtml`. The typing action enters `<i data-bmb-probe="1">…</i>`. No such
  element can exist outside `ha-markdown`.
- `noHorizontalOverflow`, `noStuckSpinner` (15 s) and `focusSurvivesOverlayClose` (1 s).

The Home Keeper properties in `home-keeper.spec.ts`:

- `urlIsSourceOfTruth`. The panel shows the view that the URL names, within 3 s.
- `viewChangesOnlyByUrl`. The view changes only within 3 s after the URL changed.
- `listRowsMatchData`. Each list row is a record that the panel holds, within 3 s.

## Limits

- Bombadil has no seed option. Each run takes a new random seed.
- The stock `inputs` action reads `document.activeElement`, which is the `home-assistant` host
  in Home Assistant. The harness has its own typing action for this reason.
- Bombadil sees only the response of a page load. The harness reads the other requests and
  the websocket commands in the page.
- Bombadil cannot load a Playwright storage state. The `login` custom action writes the token.
