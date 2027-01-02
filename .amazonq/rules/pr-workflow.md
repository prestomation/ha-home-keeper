---
title: PR workflow
summary: The branch, review, screenshot, walkthrough and documentation gates that every Home Keeper PR passes.
---

# PR workflow

The text rules for PR titles, PR bodies, commit messages and review comments are R-01 to
R-11 in the shared
[PR guide](https://github.com/prestomation/style-guides/blob/main/oss/pull-requests.md).
This file sets the Home Keeper PR body layout (R-03) and the process.

## Branches, checks and merges

- Never push to `main`. Work on a feature branch, open a PR, and squash merge it.
- **Every check is green, and the PR has approval, before a merge.** A failure that the
  change did not cause is still the change's to clear: fix it, or land the fix first and
  merge it in. Never merge on a red run or on a run that is still going.
- **A green check is not proof.** A step with `continue-on-error` is green whatever
  happens. Read what it produced: the walkthrough comment, the coverage comment, the
  preview links. When a soft gate can hide a real failure, make it a hard gate.
- Run the tests locally before you push. CI is not the test runner ([testing.md](testing.md)).
- **A plan lives in the PR body**, never in a plan file. It starts with the CHANGELOG
  bullet that it will ship ([changelog-and-release.md](changelog-and-release.md)). A
  bullet that does not come out cleanly in 3 sentences tells you the scope is wrong.
- **One-way doors.** A one-way door is a choice that is hard to reverse after users
  depend on it: the name, shape or format of a service field, an event payload, storage,
  an entity attribute, a user-data key, or another external contract. The plan names
  each one before work starts. The PR body has a **One-way doors** section that lists
  each committed surface: the field, its format, where it appears, and what automations
  will rely on. Frontend form data and private helpers are not one-way doors.
  Add a **Breaking** line for each breaking surface
  ([changelog-and-release.md](changelog-and-release.md#breaking-changes)).
- **Security.** The plan writes this section before work starts, and the PR body keeps
  it next to **One-way doors**. It is a table with 1 row for each service, websocket
  command, HTTP method (`POST /api/...`) and event that the change adds or changes. The
  columns are: the surface, admin-only or open (before and after), the rule from
  [How to decide](architecture.md#how-to-decide) that applies, and what a user who is
  not an admin can now read or write. Below the table, name each new limit (file size,
  count, disk use) and each change to `admin_only` or `admin_methods` in
  `api_surface.py`, to `docs/SECURITY.md` and to `tests/integration/test_admin_gates.py`.
  If no surface changes, write "No surface changed".
- **Review the diff before each push.** A separate subagent reads it with a skeptical eye, most
  serious finding first. Topics: correctness (edge cases, time zones, error paths),
  maintainability, performance, security, and Home Assistant practice. Fix the valid findings.
- **Review the PR before the merge.** Sonnet subagents review each PR for correctness, for
  business rules that model tests can check, and for code that must stay the same as other
  code. The `pre-merge-review` skill (`.claude/skills/pre-merge-review/SKILL.md`) has the
  steps. Each finding is corrected in the same PR before the merge. The exceptions are in
  that skill.
- **Never post on a PR or an issue.** This includes comments, reviews and replies to review
  threads. Put a finding, a decision or an answer to a review bot in the PR body. Repo
  automation that posts from a fixed template is allowed. The PR links the issue with
  `Fixes #N` and the release closes it.
  Only the maintainer posts on an issue. The `preview-comment` skill
  (`.claude/skills/preview-comment/SKILL.md`) drafts the text.
- Vale does not check commit messages, PR bodies or code comments. The base rules still
  apply to them.

## Screenshots: desktop and phone

Every PR that touches `custom_components/home_keeper/frontend/src/` must embed current
screenshots of each changed surface in the PR body: **a desktop shot and a phone shot**.
Below 700px the panel is a different layout. The tabs move to the bottom, Add floats,
the filter becomes wrapping chips, and rows stack. A desktop-only shot leaves that half
unreviewed.

1. Start Home Assistant and leave it running: `KEEP_UP=1 bash ci/e2e-up.sh`.
2. Capture from `tests/e2e/`. Pass `screenshots.config.ts` to `--config`, not the test:

   ```bash
   cd tests/e2e
   CHROMIUM_EXEC=$(ls /opt/pw-browsers/chromium-*/chrome-linux/chrome 2>/dev/null | head -1) \
     SHOT_DIR=../../docs/images npx playwright test --config=screenshots.config.ts
   ```

   In the Claude Code remote environment `npx playwright install chromium` fails, so
   `CHROMIUM_EXEC` points at the Chromium in `/opt/pw-browsers/`.
3. When a change adds a surface, add a step for it to `tests/e2e/screenshots.capture.ts`.
   That file is a serial group of tests that share 1 page. Put the step in the test for
   its part, and keep each test below its time limit.
   Add the phone step to the `page.setViewportSize(PHONE)` block in the last test,
   and name it with a `-mobile-` segment so the pair sorts together:
   `57-panel-task-search.png` and `57c-panel-mobile-task-search.png`.
   Shoot with `docShot(page, '<name>')`, never `page.screenshot`
   ([dev-docs.md](dev-docs.md#guide-images)).
4. **Open every PNG with the Read tool before you commit it.** Make sure that the changed
   surface shows: dialogs have their heading and buttons, lists are full, and no content
   is blank or clipped. Fix the cause of a bad shot.
5. Commit the PR evidence PNGs under `docs/images/` and add each one to
   `docs/image-manifest.json` as `evidence`. Do not commit a guide image: add it as `guide`
   with its capture, and the docs build makes it. A screenshot documents a surface. It
   does not test it, so make sure that a spec in `tests/e2e/tests/` asserts on each new
   surface.

Embed each image with an HTML tag, `<img src="…" alt="…" width="820">`, not Markdown
`![](…)`. The `src` is a `raw.githubusercontent.com/<owner>/<repo>/<sha>/docs/images/<file>.png`
URL pinned to the commit that added the file. The PR update path can wrap an image in a
code span:

- Write attribute text with no character-entity reference. Reword around an apostrophe.
- Keep each image URL under 150 characters. The update path wraps a longer `src` in a
  code span. Pin the URL with the first 13 characters of the SHA, which
  `raw.githubusercontent.com` accepts, and keep the PNG name short.
- After each body edit, read the body again and check that each URL returns HTTP 200.

## Walkthrough video

A PR that adds a **new user-facing UI feature** keeps the walkthrough current. CI makes
the video. You never commit one: `docs/videos/` is gitignored.

- `walkthrough-preview.yml` runs `tests/e2e/walkthrough.capture.ts` on every PR. If the
  PR changes a file that can change the panel, it publishes a gif and an mp4 to the
  `gh-pages` `pr-preview-media/pr-<n>/` folder and posts a sticky PR comment. The gif is
  sped up and links to the mp4, which has the full tour at normal speed.
- **Published media has a size limit**: 5 MB for a gif and 8 MB for an mp4. Git keeps each
  published file for good. `ci/transcode-video.sh` fails the capture above a limit.
  Shorten the tour, do not raise the limit.
- **The gate is editing the tour.** When a feature adds a surface, extend
  `walkthrough.capture.ts` with `BEAT` pauses in the same PR. Then confirm that the new
  comment shows the surface. A bug-fix, styling or copy PR does not touch the tour.
- **Capture is a hard gate.** A failed capture fails the check. Debug locally, never
  push again and hope:

  ```bash
  KEEP_UP=1 bash ci/e2e-up.sh
  CHROMIUM_EXEC=$(ls /opt/pw-browsers/chromium-*/chrome-linux/chrome 2>/dev/null | head -1) \
    bash ci/capture-video.sh   # writes docs/videos/walkthrough.gif
  ```

  Open the gif with the Read tool and check that the tour shows the new flow.
- **A new beat means a new budget measurement.** The desktop walk is a fixed list of
  pauses, so its time only grows. Measure with
  `npx playwright test --config=walkthrough.config.ts --timeout=600000 --reporter=list`,
  read the reported duration, and set `timeout` in `walkthrough.config.ts` to that plus
  about 40%. The cap is 360s, and that is the last free raise: the job's own 30-minute
  cap is next. A tour that outgrows it gets a shorter walk.
- Set `actionTimeout` and `navigationTimeout` in a capture config, so that a stuck step
  fails in seconds and names itself.
- The walkthrough records 1 browser context per width (`TOURS` in the capture file),
  because `recordVideo.size` is fixed per context. A phone tour has its own beats.

## User documentation

- **Document a new major feature in `docs/guide/` in the same change.** Write the use
  cases and how to use it, with screenshots embedded by a relative `../../images/…` path.
- A new guide page needs a `USER_SECTIONS` entry in `website/scripts/doc-map.mjs`, or the
  site build fails.
- `README.md` is the repository front page. Keep it short (D-06).
- Edit the canonical sources (`docs/guide/**/*.md`, `docs/*.md`). Never edit the
  generated `website/docs/guide/` or `website/developer/`.
- **A UI change with a subjective visual choice starts with an artifact.** Mock up the
  options in the panel's own tokens, with real markup, at desktop and phone width. Agree
  on one before you write the plan. A change with one obvious rendering does not need it.
  The `options-page` skill (`.claude/skills/options-page/SKILL.md`) has the template, the
  order of the page and the helper that marks the new parts.
