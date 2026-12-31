---
name: preview-comment
description: Draft the maintainer's short comment that tells an issue reporter a preview build of the fix is ready to try, with links to its preview docs, for the maintainer to post. Use when the maintainer asks for the preview comment, or for a note that tells a reporter a preview build is ready.
---

# Preview comment

This skill drafts 1 comment for 1 issue. It tells the reporter that a preview build is ready, how
to install it and where the preview docs are. The maintainer posts the comment. Never post a
comment on a GitHub issue.

## 1. Find the version and the docs

1. Find the open PR whose body has `Fixes #N` for the issue. If you find no PR or more than 1,
   ask the maintainer which PR.
2. Read the PR's comments. In the newest comment from `github-actions[bot]` with the marker
   `<!-- preview-release -->`, the first code span is the version, such as `0.29.0.dev422`.
3. If the PR has no such comment, tell the maintainer that the PR needs the `preview-release`
   label and a finished `publish` job. Do not guess a version.
4. In the newest comment with the marker `<!-- doc-preview-changed-pages -->`, take the
   `/docs/guide/` links. Skip "Release Notes". Choose the pages that matter for the reporter, 2
   at most.
5. If the PR's CHANGELOG bullet links to a section of a chosen page, add that `#anchor`.

## 2. Write the text

Use this template:

```text
Thanks for the suggestion. {Feature} is available in preview build **{version}** if you'd like to try it out. {Usage sentence}

In Home Assistant Marketplace, open Home Keeper → "Include pre-releases", then **Install another version**. Then install `{version}`. The docs for it are here: {guide links}. I'd appreciate feedback before merging this feature.
```

- For a bug, start with "Thanks for the report." and end with "before merging this fix."
- `{Usage sentence}` says where to find the feature and what to do there, such as "To use it,
  edit a task and pick a person in the new **Person** section." Leave it out if the user has
  no step to take.
- `{guide links}` are Markdown links with the page titles, separated by commas. If there is no
  guide link, leave out the docs sentence.
- Keep each paragraph on 1 line, because GitHub shows each line break in a comment.

The text is in the maintainer's voice (rule Y-03 of the shared style guides). It has no
greeting, sign-off, footer or pictures, and no praise of the request. It says only what the
build does.

## 3. Show the draft

Give the issue number and the PR. Then show the draft in a code block, so that the maintainer
can copy it.
