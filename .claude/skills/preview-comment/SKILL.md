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

Write as the maintainer talks, not as a release note. It must not read as perfect text.

- 1 to 3 short sentences. At most about 40 words.
- Start with a quick thanks, or "Sorry about that" if something broke.
- Use plain words and contractions. Talk as "I" to "you".
- No list, heading or bold text. Add install steps only if the reporter needs them, and at
  most 1 docs link.
- End with a simple question, or just stop.
- Do not add errors on purpose, and do not praise the request.

Examples:

```text
Thanks for the idea! It's ready to try in preview build {version}. Let me know what you think.

Sorry about that one! It's fixed in {version}. Thanks for the report.

You can do this today with a Home Assistant automation, there's an example here: {docs link}. Does that work for you?
```

The text is in the maintainer's voice (rule Y-03 of the shared style guides), so ASD-STE100 does
not apply to it. These rules are for each comment that the maintainer posts, not only for a
preview build.

## 3. Show the draft

Give the issue number and the PR. Then show the draft in a code block, so that the maintainer
can copy it.
