---
title: Project intent
summary: What Home Keeper is for, and the tenets that decide which features we build and in which shape.
---

# Project intent

Home Keeper helps a household look after its home with Home Assistant. It knows what needs
care, when it is due, who did it and what it cost.

Read this file before you recommend an option for a feature request. The tenets come from the
decisions of the maintainer. When 2 tenets disagree, the one that is higher in the list wins.
If a request fits none of them, say so, and propose a new tenet.

## Tenets

1. **An upgrade never surprises a user.** Automations, dashboards, lists and companions work
   after an upgrade as before it. If a shape must change, Home Keeper moves the data itself,
   and the old form stays until the known integrations have left it. An older
   Home Assistant counts too ([Home Assistant versions](#home-assistant-versions)).
2. **The core is for every household.** A feature goes in the core only if most homes can use
   it. Never add code for 1 product or 1 integration. Build the general form that also
   covers it.
3. **A big topic is a companion.** Cars, books and films each have their own data and screens.
   They become a separate integration with its own tab, so a user adds only what they want.
   If the core lacks something that a companion needs, add that part in a general form.
4. **Home Assistant comes first.** Before you build something, look for the Home Assistant
   feature that does it: automations, scripts, to-do lists, tags, persons, areas, labels,
   themes, AI and MCP, its editors and pickers. Use it or connect to it. Do not build a second one.
5. **Give the building block, not each variation.** If users want endless variations (when to
   notify, who is at home, which hours), offer 1 good service or event and a guide example.
   Build it in only when almost every user of the feature needs the same thing.
6. **Solve the problem, not the proposed solution.** Find out what the user wants to do. Often
   a present feature does it, and then the fix is a clearer screen or guide. Often a different
   shape helps more people than the one in the request.
7. **Extend what exists.** 1 system for each job. A new need for notifications, filters or
   lists becomes a part of profiles, not a system beside them.
8. **A good default is better than a setting.** If nobody wants the old behavior, change it
   and add no option. Add an option when households really differ, and put it where
   they differ, for example on a profile and not on the full system. Each new control makes the
   screens harder, so hide it until it is useful.
9. **Everything works without the panel.** Each action is a service and each change is an
   event, so that automations, voice and AI agents can do what a person can do.
10. **Everyone in the home uses it, and admins set it up.** Daily use is open to every user.
    People at home are trusted: protect them from mistakes, not from each other. Ask before
    data is lost, and make Undo a true undo.
11. **The home stays in charge of its data.** Home Keeper works without a cloud account. An
    outside service is a choice of the user, and it is best in a companion.
12. **Hidden upkeep is the real cost.** The size of the code is not a reason against a
    feature. A part that can break later with no failed test and no clear message is.
13. **Design bugs out.** Calculate a value instead of storing it twice. Prefer a design that
    makes a class of bugs impossible to a test that finds 1 of them.

## Home Assistant versions

- **Support about 1 year of Home Assistant.** `ci/oldest-ha.env` names the oldest version. Never
  raise it only because a new feature wants a newer version.
- **Use a new Home Assistant feature when it is there, and work without it when it is not.** Ask for
  the feature itself (a function, a service, an entity feature), not for a version number. Example:
  the scanner of the media and book companions reads a cover with an AI task, and with the text
  reader of the phone on a version that has no AI tasks.
- **Show what the user has now.** If a part needs a newer version, the screen offers the way that
  works, and the guide names the version for the better way.
- **Test both sides.** The tests run on the oldest version, the stable version and the beta. A
  feature with 2 ways has a test for each.
- **Raise the minimum only for a reason.** Good reasons are a security fix, or upkeep of the old way
  that hides errors. Say it in the release notes, in a minor version.

## Where a request goes

Take the first answer that fits.

1. Home Keeper does it today: make the screen or the guide clearer.
2. Home Assistant does it with a present service or event: add a guide example.
3. A small general block is missing: add that service, event or field, and a guide example.
4. A device or an integration must give the tasks: a preset first, then a declarative
   companion, then a glue integration. An integration that its owner wants to connect
   does it in its own code.
5. Most homes can use it: build it in the core, as a part of a feature that exists.
6. It is a topic with its own data and screens: a companion.
7. None of these: say no, give the reason, and show what the user can do today.

## Decisions that show the tenets

| Request | Decision | Tenets |
|---|---|---|
| Notify only when a person is at home (#416) | No. An automation decides when to call `home_keeper.notify`. | 4, 5 |
| Repeat a notification on a schedule (#150, #255) | An automation and guide examples. | 4, 5 |
| Send an overdue recurring task again at its interval | Built in, because each user of recurring tasks needs it. | 5 |
| Turn tasks on and off with a toggle (#344) | An `enabled` field on a task, and an example automation. No new season option. | 5, 8 |
| An MCP server (#161) | Yes to MCP, through the MCP server of Home Assistant. Home Keeper gives its AI tools to Home Assistant, and that server and the voice assistants offer them. We do not build a server of our own. | 4, 9 |
| A label on Battery Notes tasks | Profiles filter by companion, so all companions get it. | 2, 6, 7 |
| A filter for assigned persons in notifications (#561) | A part of profiles. No second notification system. | 7 |
| A global to-do list that syncs | A built-in profile, with an automatic move of the old setting. | 1, 7 |
| A tap on a to-do item | Opens the task for everyone. No option. | 8 |
| Days for "due soon" (#615) | A percentage and a minimum on each profile, because homes differ. | 8 |
| Snooze length (#367, #664) | A task and a notification can each have a length, because they differ. Settings has 1 default for the others, and the field shows only when Snooze is on. | 7, 8 |
| Vehicle maintenance (#599) | The Car Keeper companion. | 3 |
| An outside integration adds manuals (#644) | Yes, in its own code, through general document fields. | 2 |
| A mass entry of old completions (#308) | Import and export, not more clicks in the panel. | 6 |
| Complete a task with an NFC tag (#211) | Yes, with Home Assistant tags. No protection against people at home. | 4, 10 |
| A reset or an action after Done (#660) | 1 entity or script. Home Assistant edits and checks the script. | 4, 12 |
| Cover scanner | AI when the home has it, else the phone. The setting never blocks a scan. | 1, 4 |
| AI agents (#721) | Tools for daily use are a part of the device control of Home Assistant, so each connected agent gets them, also through MCP. Setup actions stay separate. | 4, 9 |

## How a request becomes a feature

1. Make the options page with the `options-page` skill. Name the tenets in the recommendation.
2. Build the recommended option at once, as a complete PR with a preview build. Do not wait
   for an answer.
3. Draft a short comment with the preview build. The maintainer posts it on the original issue.
4. Wait at least 3 days from that comment before you ask about the merge. The person who asked
   for the feature gets this time to try it. Their feedback goes into the same PR. A bug fix
   does not wait.
5. If the person says that it works, tell the maintainer at once: the 3 days end. If nobody
   answers, the maintainer merges the feature or tests it first. An agent never merges a feature.
6. When the maintainer picks something else, find out which tenet was wrong or missing, and
   correct this file in the same PR.

Ask first only if the work cannot be undone before a release, for example a new repository, a
public message, or a change to the data of users.
