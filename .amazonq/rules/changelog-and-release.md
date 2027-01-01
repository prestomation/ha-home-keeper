---
title: CHANGELOG and release rules
summary: How to write a CHANGELOG bullet, when to cut a beta, and how a release notifies and closes issues.
---

# CHANGELOG and release rules

The release steps are in [RELEASE.md](../../RELEASE.md). This file gives the rules that a
feature PR must follow so that its work ships.

## CHANGELOG entries

The text rules are C-01 to C-11 in the shared
[changelog guide](https://github.com/prestomation/style-guides/blob/main/oss/changelog.md).
The base rules apply too ([writing-style.md](writing-style.md)). This section adds the
Home Keeper rules.

- **C-01 order.** After the bold lead, write what a user notices. Then a caveat or
  `(Fixes #N)` if one is needed. Never write a second paragraph.
- **C-02 lead.** Drop the articles and the prepositions. Write `**Seasonal tasks.**`
  for a task with seasons. If a lead still has "a", "the", "of", "on" or "for", try
  again.
- **C-04 reason.** `summarize()` in `ci/release-issues.py` quotes the whole bullet into the
  comment that an issue reporter gets, and the lead comes first.
- **C-05 detail.** Put the worked example, the list of surfaces and the inventory of new
  fields in `docs/guide/`, `docs/` or the PR body.

### Lead links

- **C-11 link form.** An `### Added` lead links its documentation, with the bold outside
  the link:
  `**[Import and export](https://prestomation.github.io/ha-home-keeper/docs/guide/import-export).**`.
  Use the absolute site URL. A guide page is `.../docs/guide/<slug>`, where the slug is the
  `USER_SECTIONS` entry in `website/scripts/doc-map.mjs`. Link the nearest page that says
  what the feature does, never the README.
- A `### Fixed` or `### Changed` lead can link the same way. It does not have to.
- Nothing validates these URLs, so copy the shape of a link that is already live. The
  live site changes only on a stable, so a lead link to a page that a beta adds gives a
  404 until the stable. Write the link in the feature PR anyway. The issue comment of a
  beta links the `next/` build ([the Docs trailer](#the-docs-trailer)).

### Issues and credits

- **`(Fixes #N)` in a version's section is what notifies and closes the issue.**
  `release.yml`'s `notify-issues` job comments on every issue that the shipped section
  names, and closes it on a stable. An issue left out is never told and never closes.
- Only the closing keyword counts. `(Related to #N)` and a bare `(#N)` are ignored,
  because `(#N)` is also the squash-merge PR number.
- Put `(Fixes #N)` in the bullet's **first** paragraph. `ci/release-issues.py` quotes the
  bullet where the reference first appears. Change the format there, not in the workflow.
- **C-09 credit.** Put `(Thanks @user!)` after `(Fixes #N)`. An outside contributor
  has no write access when the PR opens. If a maintainer and a contributor share the work,
  the contributor gets the credit. `summarize()` removes the credit from the issue comment.
- **Link an issue from a PR with `Fixes #N`.** Closing on merge is off for this
  repository, so the keyword fills the issue's Development panel and closes nothing. The
  release that ships the fix closes the issue.

### Issues that a companion fixes

The release job of a companion cannot write here. Thus `companion-issues.yml` runs
`ci/companion_issues.py` each day. It reads the published releases and the `CHANGELOG.md` of
each repository in `COMPANIONS`. A new companion of our own gets a row there.

- **The companion writes `(Fixes prestomation/ha-home-keeper#N)`** in the section of its
  version. Issue N gets the comment of `notify-issues`, with the name and the release of the
  companion. A stable also closes the issue.
- **It posts 1 time for each version.** The marker in the comment stops a repeat.
- **It never closes an issue that was opened again.** It says nothing about a version from
  before that moment. For a later version it comments only.
- **A closed issue** gets a comment only for a stable from the last 30 days.
- **1 run posts on 10 issues or fewer.** The next run does the others.
- **The quoted text is cleaned.** It has no mention and no HTML. Only links to `github.com`
  and `prestomation.github.io` stay.

### Outside companions

`companions_catalog.py` also suggests companions that other people own.

- **Read the source at the release before you list one**, and name its maker in the text.
- **Before a breaking change ships in a stable**, the maker has a release with the new form, or
  the catalog entry is removed.
- **`companion-catalog.yml` is red if a repository is gone, moved, archived or not installable**,
  or if an upstream drops the `device_manufacturer` that an entry matches. It is
  not a required check. Correct or remove the entry within a week.

### The Docs trailer

- **Each bullet with `Fixes #N` ends with 1 `Docs:` line.** It is an indented line of the
  bullet. It names the guide pages of the change, separated by commas, or `none`:

  ```markdown
  - **Store link.** A Buy task shows the store of its part. (Fixes #613)
    Docs: docs/guide/appliances/parts-overview.md, docs/guide/views/dashboard-card.md
  ```

- Write `Docs: none` if no guide page covers the change. A missing line is an error,
  and is never read as `none`. Do not mix `none` with a page.
- Each page is a path `docs/guide/<group>/<page>.md` that is in git. The path has no
  `..` part and no leading `/`.
- **A stable section repeats the bullets of its betas.** Each repeated bullet keeps its
  `Docs:` line.
- The issue comment links each page on the rendered site. A stable links the live site,
  and a beta links the prerelease build under `next/`. The quoted summary leaves the
  `Docs:` line out. The release body keeps it.
- `ci/release-issues.py --check-docs` checks the top section in `lint.yml`'s
  `changelog-release-gap` job. `docs-preview.yml` runs it again with `--site-dir`, so
  each page must also be a page of the built site. It runs for a fork PR too. A `Docs:`
  line in a code fence does not count, like a `Fixes #N` there.

## Breaking changes

- **A change is breaking** if an existing automation, script or integration can act
  differently or fail with no change on its side. This covers service fields, event
  payload keys and shapes, entity ids and attributes, websocket commands, and the shape
  of exported data.
- **The PR body says so.** Its **One-way doors** section has a **Breaking** line for each
  such surface: the old form, the new form, and who is affected. If nothing breaks, write
  "Breaking: none".
- **The Breaking line names each of our own repositories that uses the old form**, or says
  "none of our repositories". Search for the key, the service or the event, and read each
  hit. The search covers only the default branches:

  ```bash
  gh api -X GET search/code -f per_page=100 --jq '.items[]|.repository.name+" "+.path' \
    -f q='<old name> home_keeper user:prestomation -repo:prestomation/ha-home-keeper'
  ```

  Each of these repositories gets a PR that reads both forms before the change ships in a
  stable.
- **Search the outside repositories in `companions_catalog.py` too**
  ([rule](#outside-companions)), and name each one that uses the old form.
- **C-08 bullet.** The lead of a breaking bullet under `### Changed` is a normal noun
  phrase, with no "Breaking" marker. A stable section repeats these bullets, so an
  upgrader sees them. Example:
  `- **Consumable links in task data.** Task events and list_tasks now show the linked
  parts of a task in the source.parts list, so change an automation that reads
  source.part. The asset_id and part_id fields of home_keeper.set_task_consumable still
  work but log a warning.`
- **A breaking change ships in a minor version** (`X.Y.0`), never in a patch. There is
  no stable 1.0 yet.
- **An old input form stays accepted for 1 minor release.** It logs 1 warning for each
  run and names the new form. Mark it deprecated in `services.yaml`, the strings and the
  docs. Remove it no earlier than 2 months after the release that deprecates it. Do the
  removal in its own PR with its own breaking bullet. Record the planned removal in
  `IDEAS.md` or the backlog.
- **An old output form stays beside the new one for the same time.** This covers task and
  appliance fields, event payload keys, completion entries and list replies. The docs mark
  the old form as deprecated. For example, a task with 1 linked part keeps `source.part`
  beside `source.parts`.
- **The exception is an old form that cannot be true.** If the old form cannot hold the new
  value, such as 2 linked parts in `source.part`, leave it out of that record only. If the 2
  forms can never be true together, the PR body gives the reason in the Breaking line.
- **Stored data migrates on load, with no warning.** Keep the old reader until a one-time
  migration lets you drop it.

## Stable sections

- C-10 sets what a stable `## [X.Y.Z]` section describes. A feature that the betas
  introduced is **Added**, even if a later beta changed it.
- Include a `### Fixed` section with every issue that commits since the last stable fixed.
  Search the git log for `(Fixes #N)` and write each one as `(Fixes #N)`. `notify-issues`
  posts a CI warning for an issue that a commit named and the section forgot.

## Versions and betas

- `manifest.json` `version` is the source of truth. `const.py` `PANEL_VERSION` must match.
  A `bN`, `aN` or `rcN` suffix ships as a GitHub pre-release, which is the HACS beta channel.
- **Use the next release number for a beta.** After stable `X.Y.0` ships, bump `main` to
  `X.(Y+1).0b1` at once and rename `## [Unreleased]` to `## [X.(Y+1).0b1]`. Never cut
  `X.Y.0bN` after `X.Y.0`: PEP 440 sorts it below the stable, so HACS offers the stable
  to beta users as an upgrade.
- **A new feature cuts a beta.** The feature PR bumps `manifest.json` and `PANEL_VERSION`
  to the next `bN` and adds a matching `## [X.Y.0bN]` section. If the top section is an
  unreleased beta, fold the feature into it. If that beta is already tagged, open the next
  `bN`. A bug-fix or developer-only PR needs no new beta.
- `release.yml` skips a version that is already tagged and says nothing. So
  `lint.yml`'s `changelog-release-gap` job (`ci/check-changelog-release-gap.py`) fails a PR
  that edits the top section of a tagged version with no version bump.
- **Label a new-feature PR `preview-release`** as soon as it is open.
  `preview-release.yml` then publishes an installable `X.Y.Z.dev<pr>` pre-release from the
  PR head, so testers can try it in HACS before the merge. A bug-fix or developer-only PR
  does not need the label.
- The built `dist/home-keeper-panel.js` is gitignored. CI builds it.
