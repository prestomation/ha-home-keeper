---
title: Task assignment
summary: Gives a task a person, passes it to the next person on completion, and records who did it.
implements:
  - custom_components/home_keeper/assignment.py
  - custom_components/home_keeper/persons.py
related: [recurrence, completions, store, events-api, transfer, profiles-notifications]
source_hash: aca882aff231
---

# Task assignment

A task can hold 1 person, its assignee. A rotation is a list of persons and a mode, and it
picks the next assignee on each completion. `assignment.py` holds the rules and imports no
Home Assistant code. `persons.py` reads the Home Assistant persons.

## Goals

- **G1. Only a completion passes a task on.** A skip, a snooze and a backfilled completion
  keep the person. Any user can pick another person by hand.
- **G2. Fair turns.** A new person in the list does not get each task, and a completion with
  no known person does not leave the task with 1 person for good.
- **G3. No person lost by a race.** A slow start, a disabled person or a new entity id never
  removes a person from a task.
- **G4. Known author.** A completion records the person of the user who made it, and a stated
  person wins.

## Non-goals

- A second notification path. A [profile](profiles-notifications.md) selects by person, and
  each consumer of a profile then follows the person.
- A person that is only text, or a Home Assistant user with no person.
- A count across tasks. Each task counts its own completions.

## Design

### Stored shape

`assignee` is a `person` entity id or `None`. `rotation` is `None` or
`{mode, members, since}`. `mode` is in `const.ROTATION_MODES`, and `members` has at most
`MAX_ROTATION_MEMBERS` (50) persons in turn order. `models.build_task` writes both keys, and
`models.merge_update` changes one only if the update sends it. A task with a rotation always
has an assignee: with none given, the rotation picks its first person. A completion entry
has `assignee`, the person who had the task (`const.COMPLETION_ASSIGNEE`). It is not in
`COMPLETION_ENTRY_FIELDS`, because no user edits it. All of it travels in an export.

### The next person

`store.complete_task` calls `assignment.advance` after `recurrence.apply_completion`.
`assignment.next_assignee` puts the members in order: the ones after the assignee first, and
the assignee last. An assignee outside the list gives the list as it is.

- `round_robin` takes the first person in that order, whoever did the task.
- `fewest` takes the lowest count, and the order decides a tie. With equal counts it is the
  same as `round_robin`.

The count reads the log from `since`. An entry counts for its `who`, and an entry with no
`who` for its `assignee`. `assignment.normalize_rotation` sets `since` to now when the list
gets a new person, so all persons start equal. Else `since` stays. The log has a cap
([completions](completions.md)), so the count never reads more than 500 entries.

A one-off task keeps its person, because it is done for good. An edit of `who` changes the
count and not the present assignee. `assignment.undo` runs on `store.delete_completion`. It
gives the task back if the removed entry was the latest one and the present assignee is the
one that the rotation picked for it. A pick by hand since then stays.

### Persons of Home Assistant

`persons.gone` says that a person is gone if the entity registry has no entry and there is no
state. Home Assistant loads the registry before it sets up an integration. It deletes the
entry of a person only when a user deletes the person. `assignment.advance` then drops the
person from the task. A person removed from a YAML file keeps its registry entry until a user
deletes the entity. Nothing runs at the deletion itself, so an import can name a person that
the home makes later. `store.add_task` and `store.update_task` refuse a new id that no person
has, so a typing error gives an error message.

`persons.async_follow_renames` listens for a new entity id and calls
`options.async_rename_person`. That moves the id in the profile filters, and
`store.async_rename_person` moves it in the tasks and in the history that the count reads. No
`await` comes between the 2 changes, so a to-do list sync keeps each item. The id of a deleted
person stays in a profile: an empty `assignees` list means any person, so a removal would
widen the profile to every task.

### Who did it

`store.complete_task` reads the user of `caller.current()` and gets the person with
`persons.person_of_user`. It does so only if the call has no `who` key. An empty `who` means
nobody: the user cleared the field in the dialog. A completion that Home Keeper makes itself
(`const.SYSTEM_COMPLETION_ORIGINS`) gets no person, because the user of the pass that found
it did not do the task. The Done button of a notification and a tag scan bring the user of
the phone in their event.

### Surfaces

The task form sends the person or the rotation only if the user changed it. A completion can move
the task while the form is open, and a save of the name must not move it back. The list row starts
its second line with the name, because the row cuts the end of that line. The task page and the
card show a chip. The form of a part task holds only the person, the rotation, the labels and the
notes ([appliances](appliances.md)). Each use passes a use task on, and the replacement task of the
same part has its own person. The to-do entity shows no person: a to-do item has no field for it.

## Trade-offs

- **A start time for the count** over **a credit for a new person**: it stores 1 value, and it
  stays correct when the log drops old entries. Cost: old differences are forgotten.
- **Unknown completions count for the assignee** over **for nobody**: a wall button otherwise
  leaves the task with the same person.
- **Removal at the next completion** over **on the registry event**: the task shows the old
  person until then, and no event starts a write.
- **`previous_assignee` in the completed event** over **`assignee` as the old person**: the
  event spine has the state after the change, as `next_due` does.

## One-way doors

- Task keys `assignee` and `rotation` (`mode`, `members`, `since`), and the 2 mode values.
- Completion entry key `assignee` in storage and in the export.
- `assignee` in each task event, `previous_assignee` in `home_keeper_task_completed`, and the
  `assignee` attribute of the next-due sensor.
