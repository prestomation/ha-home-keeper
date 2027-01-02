---
title: Writing style (ASD-STE100)
summary: How Home Keeper uses the shared style guides, its overrides, its extra text rules and the glossary.
---

# Home Keeper — writing style (ASD-STE100)

All English text in Home Keeper follows ASD-STE100 Simplified Technical English (STE).
The shared style guides hold the generic rules. This file is the Home Keeper project layer.

```text
Style: prestomation/style-guides
```

## The shared guides

Read the files on the `main` branch of <https://github.com/prestomation/style-guides>.
Do not copy or pin them.

| Layer | File | Covers |
| --- | --- | --- |
| L0 | [base/base.md](https://github.com/prestomation/style-guides/blob/main/base/base.md) | W-, S-, P-, V- and T- rules for all text |
| L1 | [oss/docs.md](https://github.com/prestomation/style-guides/blob/main/oss/docs.md) | D- rules for user docs and strings |
| L1 | [oss/changelog.md](https://github.com/prestomation/style-guides/blob/main/oss/changelog.md) | C- rules for `CHANGELOG.md` |
| L1 | [oss/ui-text.md](https://github.com/prestomation/style-guides/blob/main/oss/ui-text.md) | U- rules for labels, chips, headings and hints |
| L1 | [oss/pull-requests.md](https://github.com/prestomation/style-guides/blob/main/oss/pull-requests.md) | R- rules for PR text and review comments |
| L1 | [oss/issues.md](https://github.com/prestomation/style-guides/blob/main/oss/issues.md) | I- rules for issue text |
| L1 | [oss/replies.md](https://github.com/prestomation/style-guides/blob/main/oss/replies.md) | Y- rules for replies to outside people |

A rule ID is stable. If the shared repo removes a rule, its `removed.md` gives the ID.
The Home Keeper changelog rules are in [changelog-and-release.md](changelog-and-release.md).
The PR body layout and the issue rules are in [pr-workflow.md](pr-workflow.md).

## Overrides

- None. Home Keeper adds the rules below and changes no shared rule.

## Scope

STE applies to user docs (`README.md`, `CHANGELOG.md`, `docs/`, `website/docs/intro.md`),
user-facing strings (`strings.json`, `services.yaml`, `locales/en.json`, logs and
exceptions), code comments, PR text, review replies and chat replies.

- Other locales are translations (D-10). The key checks are in
  [testing.md](testing.md#translations).
- D-08 applies to the labels in `locales/en.json` and `strings.json`.
- U-07 and U-08 apply to each name in `locales/en.json`, `strings.json`, `services.yaml` and
  `card-editor-text.json`. A name is a noun phrase of 1 to 3 words.
  `tests/unit/test_ui_label_names.py` enforces U-07 and lists the keys that are names. It has no
  exceptions: if it finds a label, write a better label.
- If you rename a field, add the old name to `OLD_NAMES` in that test. Then the user docs cannot use
  the old name.
- The fields of 1 form have different names in each language. That test and
  `frontend/test/form-field-names.test.js` enforce it.
- D-09 applies to each description in `services.yaml`.

## Extra rules

- **W-10 names.** Home Assistant, HACS, Home Keeper, iPhone and Android take no article.
- **T-04 to T-10 are strict** for `CHANGELOG.md` and all user documentation.
- **V-01 and D-02 opener.** Start a feature section with what the user can do, such as "You
  can assign a task to a person in your home". Do not open with a scene from a household.
- **V-03 verbs.** Home Keeper does not carry, learn or refuse. It supports, stores, reads,
  writes, adds, removes and marks.
- **W-02 words.** Write "show", not "expose".

## Vale

- `.vale.ini` uses 3 styles: the pinned `ai-tells` package, the shared `STE` package and
  the local `HomeKeeper` style. `vale sync` gets `STE.zip` from the `latest` release of the
  shared repo.
- `styles/HomeKeeper/` holds only the Home Keeper words for V-01 and V-03. Put a generic
  token in the shared `STE` style. Put a Home Keeper noun here.
- If STE and `ai-tells` disagree, STE wins. Disable the Vale rule for that line with an
  inline comment.
- `.vale.ini` turns off `ai-tells.VerbTricolon` and `ai-tells.FormalTransitions` for
  `docs/guide/`, because they flag ordinary sentences.
- Vale reads a whole list as one block, and its regexes cross sentence ends. Keep
  commas out of list items. Do not start 2 sentences in a row with the same word, or
  `StackedAnaphora` fires.
- Do not start a list item with a bold noun phrase and a colon, such as
  "**The dashboard card**: ...". `LabelAndExplain` fires on "The X:" and "A X:".
  A bold UI name with no article, such as "**Two-way sync**: turn this off", is acceptable.
- Run `vale <file>` on each documentation file that you change. How the `vale` CI job runs
  is in [ci-and-ha-versions.md](ci-and-ha-versions.md#vale).

## Glossary of approved names

W-01 applies these names. Use these names and no others for these things.

| Use this | Not this | Note |
| --- | --- | --- |
| task | chore, item, reminder, job | |
| appliance | asset, thing, device record | The service identifiers keep `asset`. |
| part | spare, spare part | A part has a type. "consumable" is one of the types, so "consumable part" is correct. |
| document | file, attachment | A manual is a document type. |
| panel | sidebar panel, admin UI, management UI | The panel is in the Home Assistant sidebar. Say that as a sentence, not as a name. |
| card | dashboard card, Lovelace card, task card | |
| profile | household member, person | |
| notification | alert, reminder, push | |
| completion action | reset or run when done, after-done action | What Home Keeper does after a person completes a task. |
| Completion detail | on completion | The setting for the details that a completion asks for. |
| Automatic completion | auto-clear, clear when back to normal | Home Keeper completes the task when the sensor is back to normal. |
| Automatic buy task | auto-create buy task | The switch on a part that makes its buy task. |
| buy task | shopping task | A task to buy a part that is low. |
| shopping list | | The to-do list that gets the buy tasks. |
| To-do list sync | sync to a to-do list | |
| Reorder level | reorder at, reorder threshold, reorder point | The stock at which a part is low. Code comments can say "reorder point". |
| Time limit | also come due on a schedule | The time after which a task is due if its count is not reached. |
| Due condition | combine with, combination rule | If the count, the time limit or both make a task due. |
| Recipients | targets, send to | The devices that get a notification. |
| Due time | when tasks are due | The time of day at which repeating tasks are due. |
| complete (a task) | tick off, mark done, finish, check off, close | "Home Keeper completes the task" when a sensor recovers, not "the task closes". |
| snooze (a task) | postpone, defer, push back | |
| skip (a task) | dismiss, cancel | |
| due today (a task) | pull forward, bring forward, advance, move up | Moves the due date to today. Records no completion. |
| due, overdue | late, past due | A task is "due" on its due date. A task past its due date is "overdue". |
| admin | administrator, owner | |
| user | member, household member | "non-admin user" is permitted. |
| Home Assistant | HA | `HA` is permitted in code comments and PR text. |
| service | action | Home Assistant renamed services to actions. This project keeps "service". |
| websocket command | ws command, socket call | |
| config entry | integration entry, entry | |
| device | | A device is a Home Assistant device. Do not call an appliance a device. |
| wear item | wear part, consumable | "wear" is a part type, so "wear item" is the name for that type. |
| counted wear item | usage counter, use counter | A wear item that measures its interval in uses. It makes a use task and a replacement task. |
| use task | counter task, counting task | The task a household completes to record 1 use. |
| companion | | An integration that Home Keeper lists under Settings, Companions. |
| declarative companion | recipe | A companion that Home Keeper runs itself from a spec the user writes. "The companion" is a correct short form. |
| glue integration | glue, bridge, connector | A small integration that connects another integration to Home Keeper. It is one kind of companion. |
| AI agent | assistant, AI assistant, chatbot, LLM, model | Any tool a user asks to write or read Home Keeper data for them. |

Service and code names keep their identifiers. `add_asset` stays `add_asset` in code and
in a code span. The prose around it says "appliance". Add a row when a new name appears.
A name in this table is a technical name, so it can be a noun or a verb as listed, and it
can appear in a heading.
