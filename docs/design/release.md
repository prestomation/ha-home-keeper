---
title: Release and issue notices
summary: How a merge to main tags and publishes a release, and how the release tells each fixed issue, with links to the rendered docs.
implements:
  - ci/release-issues.py
  - ci/companion_issues.py
  - .github/workflows/release.yml
  - .github/workflows/companion-issues.yml
  - .github/workflows/docs-deploy.yml
  - .github/workflows/pages-publish.yml
  - ci/publish-gh-pages.sh
related: [architecture]
source_hash: be416b87a00d
---

# Release and issue notices

`release.yml` publishes a release when a merge to `main` changes the version in
`manifest.json`. Its `notify-issues` job then comments on each issue that the CHANGELOG
section of that version fixes. The steps for a maintainer are in
[RELEASE.md](../../RELEASE.md). The rules for a CHANGELOG bullet are in
[changelog-and-release.md](../../.amazonq/rules/changelog-and-release.md).

## Goals

- **G1. An issue closes when a release has its fix.** A merge closes no issue. A beta comments
  and leaves the issue open. A stable comments and closes it.
- **G2. The reporter reads the change and its docs.** The comment quotes the bullet and
  links each guide page of the change on the rendered site, at the version that the
  comment names.
- **G3. A wrong CHANGELOG fails the PR, never the release.** The checks run at PR time.
  At release time a bad entry gives a warning and a shorter comment.
- **G4. A second run posts nothing twice.** A marker in each comment stops a repeat.
- **G5. Only 1 job can write the repository.** The build runs with a read-only token.

## Non-goals

- A notice for an issue that the CHANGELOG does not name with a closing keyword. The job
  shows a warning for each one, and a maintainer closes it.
- A check of the text of a guide page. The check proves only that the page exists.

## Design

### Jobs

| Job | Token | What it does |
|---|---|---|
| `release` | read | Reads the version, checks the CHANGELOG and `PANEL_VERSION`, builds the zip, uploads the zip and the notes |
| `publish` | `contents: write` | Pushes the tag and creates the GitHub Release from the uploaded files. It runs no build step |
| `deploy-docs` | `contents: write` | Calls `docs-deploy.yml` with `target: live` for a stable |
| `deploy-docs-next` | `contents: write` | Calls `docs-deploy.yml` with `target: next` for each release from `main`, after `deploy-docs` |
| `notify-issues` | `issues: write` | Comments, and closes on a stable |

The `publish` step of `release` decides if the run publishes: only a push to `main` or a
patch branch `release/X.Y`, or a dispatch there that is not a dry run. Every later job reads it.

2 merges at almost the same time can start 2 runs for 1 version. The first push of the tag
wins, because git refuses a second one. The other run sees the tag on another commit of the
same version, ends green and sets `published` to `false`, so no later job of it runs. Each run
shows a notice with the released commit. Every other failed push is an error.

### Parsing

`ci/release-issues.py` reads the CHANGELOG. `parse_bullets` splits a section into
bullets, each with its first line and its `Docs:` lines. A nested bullet is its own
entry, and the parser drops each fenced code block. Only `Fixes`, `Closes` or `Resolves #N` counts.
A bare `(#N)` is also the squash-merge PR number, so it never counts.

### The Docs trailer and the route map

Each bullet that fixes an issue has 1 indented line
`Docs: docs/guide/<group>/<page>.md`, with more pages separated by commas, or
`Docs: none`. `guide_route` maps a page to `/docs/guide/<page>`.

- `website/scripts/doc-map.mjs` serves each page at `/docs/guide/<slug>`. The group
  directory sets only the sidebar category.
- `sync-docs.mjs` drops the front matter of a source page, so a page cannot set its own
  slug. An `index.md` page is served at `/docs/guide/index`.
- The 2 functions are in different languages. `--check-docs --site-dir` proves each
  route against the built Docusaurus site in `docs-preview.yml`, so a drift fails CI.

`--check-docs` reads only the top section. It fails a bullet with no `Docs:` line, with
2 lines, with `none` and a page together, or with a page that is not a guide page, not
in git, or not in the built site. Each problem is 1 line with the file, the line, the
bullet and the fix.

### The comment

`render_comment` writes each comment. `--comments` writes `[{number, body}]` as JSON to
a file of the job, and the `Comment and close` step reads the file and posts each body.
A file has no size limit, as a step output has.

1. The marker `<!-- home-keeper-release vX.Y.Z -->`.
2. The version, as a beta or as a stable.
3. The quoted bullet, with no `Docs:` line and no `(Thanks @user!)` credit.
4. **Docs for this change**, 1 link for each page, with the first heading of the page as
   its text. The section is left out when the bullet has no page.
5. The beta steps on a beta, or the closing text on a stable.
6. The link to the release notes.

A stable links the live site root. A beta links the prerelease build under `next/`, because the
live site shows only the last stable. `docs-deploy.yml` builds `next/` with its own base URL, a
`noindex` tag and a bar with a link to the live site. A live deploy keeps `next/` and the PR
previews, and a next deploy cleans only `next/`. `ci/publish-gh-pages.sh` makes each publish,
because a deploy action can report an HTTP 500 as a success. It never forces a push, so a PR
preview that lands at the same time stays. A shared concurrency group can lose that preview. After
a push that lost or failed, it reads the branch and tries again for up to 15 minutes. It succeeds
only when the branch contains its commit or needs no change. Then it starts `pages-publish.yml`,
which puts the branch online without the folders of closed PRs and never cancels a running publish.
Each target has its own queue, and a deploy is never cancelled. It builds from the tag's guide
captures ([dev-docs](../../.amazonq/rules/dev-docs.md#guide-images)).
The marker counts only in a comment from `github-actions[bot]`. A real run takes `prerelease` from
the `release` job. Only a dry run for another version derives it from that version.

### Issues that a companion fixes

`companion-issues.yml` runs `ci/companion_issues.py` each day, with the parser and
`render_comment` of `ci/release-issues.py`. The rules for each issue are in
[changelog-and-release.md](../../.amazonq/rules/changelog-and-release.md).
It stores no state: the marker, the issue events and the publish date decide. `safe_text`
cleans the bullet, because the text comes from another repository. Only the `notify` job on
`main` has `issues: write`.

### Dry run

A dispatch with `notify_dry_run` builds every comment and writes each full body to the
log and to the run summary. It posts no comment. It never tags or publishes.

## Trade-offs

- The comment text is built in Python, not in the workflow script. This gives 1 place
  that unit tests pin, at the cost of a JSON file between 2 steps.
- The route map is a formula in Python. The unit tier needs no Node, and the build
  check catches a drift from `doc-map.mjs`.
- The tag push decides between 2 runs, not a concurrency group. A group cancels a waiting run,
  which can hold the bump of a newer version.
- A bad `Docs:` page at release time is dropped from the comment. A failed release
  would be worse than a missing link.

## One-way doors

- **The `Docs:` trailer** in `CHANGELOG.md`: 1 indented line, `Docs: ` and then paths
  separated by commas, or `none`. CHANGELOG authors and `ci/release-issues.py` depend
  on it.
- **The `--json` shape** `[{number, summary, docs: [{path, url}]}]`.
- **The markers** `<!-- home-keeper-release vX.Y.Z -->` and
  `<!-- home-keeper-companion-release <repository> vX.Y.Z -->`. Old comments have them.
- **The site URLs** `https://prestomation.github.io/ha-home-keeper/docs/guide/<page>` and
  the same under `next/`. Old comments link them.
