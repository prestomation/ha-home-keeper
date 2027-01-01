---
name: options-page
description: Make an options page, the Artifact that the maintainer reads to choose how a feature request or a UI change is built. Gives the HTML template, the fixed order of the sections, the marker for new parts in each mockup, and the helper that draws it. Use when a feature request or a subjective UI choice needs options, or when an options page is made again.
---

# Options page

An options page is 1 Artifact with the options for 1 feature request. The maintainer reads it
on a phone and picks an option. Each page has the same look and the same order.

- [template.html](template.html) has the styles, the order and the script. Copy it and fill it.
- [annotate.mjs](annotate.mjs) draws the marks on the live panel before a screenshot.

Do not change the styles of 1 page. If the look must change, change the template.

## The order

1. The title, and directly below it the link "Issue #N, opened by user".
2. **What the user asked for.** The exact words of the issue in a quote block, with the name
   and the date. Do not correct the spelling. Do not put a summary in place of the quote.
   - In a long issue, quote the parts with the problem and the request. Mark each cut
     with `[...]`.
   - Quote each later comment that changes the request.
   - After the quote, write at most 2 sentences, and only if the reader needs them.
3. **Recommendation.** The option and the reason, in 2 or 3 sentences. Name the tenets of
   [INTENT.md](../../../docs/INTENT.md) that decide it.
4. **Proposed CHANGELOG entry.** The exact bullet of the recommended option, with its heading
   (Added, Changed or Fixed), formatted as a user sees it. It follows the
   [CHANGELOG rules](../../../.amazonq/rules/changelog-and-release.md).
5. **Compatibility.** 2 questions with a large Yes or No ([rules](#compatibility)).
6. **The options.** 1 block for each option, the recommended option first. Each block has
   desktop and phone pictures. The block of each other option ends with its own CHANGELOG
   bullet, its 2 compatibility answers and a short list of its one-way doors.
7. **Comparison.** A short table in the words of a user. 2 of its rows are "Breaks something"
   and "Migration".
8. **One-way doors.** An open section with a table ([rules](#one-way-doors)).
9. **How we prevent bugs.** An open section with a table ([rules](#how-we-prevent-bugs)).
10. **Questions for you.** Numbered, with choices A, B and C. Mark the recommended choice, and
    say what each choice means for a user.
11. **Technical details.** A closed section with what is left: permissions, hidden upkeep and
    tests. The size of the code is not an argument. Do not put a one-way door or a break only here.

## Compatibility

Each answer has an icon and a word. Never show it with a color only.

- **Breaks something that exists today?** For a Yes, say what breaks, for whom (automations,
  dashboards, companions, saved settings, backups), what they must do, and when.
- **Includes a migration?** For a Yes, say what changes by itself on upgrade and what a user
  sees after it. For a Yes and for a No, say what a downgrade and an old backup do.
- Read the load and the save code before you answer. For example, an old version keeps an
  unknown key of a task, but it deletes an unknown section of the store.

## One-way doors

- 1 sentence explains the term. The template has it.
- 1 row for each surface that is new, changed or removed: service and fields, event and data,
  entity attribute, stored data and backup format, option key, address, or text on a list.
- Give the exact name, "New", "Changed" or "Removed", and why it is hard to change later.
- Show an example of the call or the event data if it helps. If there are no doors, write
  "None".

## How we prevent bugs

The section answers 1 question: how does the design stop bugs, and which tests find the rest?

- **Prefer a design that removes a class of bugs to a test that finds it.**
- Write 5 to 8 rows, the worst bug first. "What can go wrong" is a concrete story of a user.
  "Design that stops it" is a rule that makes the bug impossible or very hard. "Test that
  proves it" names the kind of test and the present suite.
- Never write a generic item, such as "unit tests" or "code review".
- Trace each row in the code. Find every caller of the function that the design changes, also
  the import, the syncs and the undo.
- End with 1 or 2 sentences on the risk that stays.

## Mockups

A reader must see at once what is new and what exists today.

- Start from the real panel in the e2e container, and add the new parts to the live page.
  Mockup code is throwaway. Keep it out of the repository.
- Mark each new part with `markNew`. Never draw a mark by hand. The marker color is for new
  parts only, and the number and the dashes show the mark without the color.
- Explain each number in 1 line in the list above the pictures, such as "New tab: Steps".
- If a screen exists today, show "Today" and "New" as a pair with the same `clip`.
- Keep the legend before the first mockup.
- Crop each picture to the part that matters. For desktop, a viewport of 880 to 1024 px keeps
  the desktop layout and makes the text larger.
- If a part looks the same on desktop and on a phone, such as the dashboard card, show it 1
  time and say so.
- The caption says "Real screen" or "Mockup". A screen with an added part is a mockup.
- Do not reuse a picture that has no marks for its new parts.

```js
const { clearMarks, markNew, shoot } = await import('<repo>/.claude/skills/options-page/annotate.mjs');

const context = await browser.newContext({ viewport, deviceScaleFactor: 2, storageState });
// Open the task page, then:
const clip = { x: 260, y: 112, width: 620, height: 640 };
await shoot(page, 'img/today-task-desktop.png', clip);
// Add the new parts to the live page, then:
await markNew(page, [panel.locator('.new-chip'), { target: panel.locator('.new-tab'), gap: 0 }]);
await shoot(page, 'img/a-task-desktop.png', clip);
await clearMarks(page);
```

A run of 1 browser spec writes the sign-in state to the `.auth` folder of `tests/e2e/`.
Bring the container down and restore `tests/integration/ha_config/` after the captures.

## Text

- Write plain, direct English in short sentences
  ([writing style](../../../.amazonq/rules/writing-style.md)).
- Explain each term. Use no in-house word (session, worker, coordinator, tick) before the
  technical details. "One-way door" is permitted, with its explanation.
- Check each fact against the code of today, also when you make an old page again.

## Before you publish

1. Look at the page at 360 px and at desktop width, in light and in dark mode.
2. Make sure that the page has no horizontal scroll at 360 px.
3. Tap a picture. The full picture opens, and Close returns to the page.
4. Publish `index.html` and `img/` with the Artifact tool. To make a page again, read its
   current version and publish to the same address.

Then build the recommended option at once. Do not wait for an answer. The PR body links the page.
If the maintainer picks another option later, change the PR.
