---
title: Completion actions
summary: Presses, turns off, resets or runs 1 entity after Done, records the result and reports a broken choice.
implements:
  - custom_components/home_keeper/completion_actions.py
  - custom_components/home_keeper/action_runner.py
  - custom_components/home_keeper/action_repairs.py
  - custom_components/home_keeper/frontend/src/completion-action.ts
related: [completions, store, events-api, sensor-tasks, transfer, frontend]
source_hash: d1e78ad41eb7
---

# Completion actions

A task can name 1 entity in `completion_action`. Home Keeper uses it 10 seconds after a completion.
It saves the result on that completion, and it makes a repair notice when the choice cannot work.
The user guide is [Completion actions](../guide/tasks/completion-actions.md).

## Goals

- **G1. At most 1 call for each completion.** An undo, a reload or a restart never adds a call.
- **G2. An honest result.** `done` needs a call with no error and, for an entity with a state to
  check, a state that agrees.
- **G3. A broken choice is never silent.** The user learns what is wrong, in plain words, before
  the next Done if Home Assistant can know it.
- **G4. Done stays fast.** A completion never waits for the action.
- **G5. An admin decides what runs.** Each user can start the action with a completion.

## Non-goals

- A list of actions or an action editor. A script does that. The stored value is a map, so a later
  release can add a key.
- A second try after a failure. The user can do the step.
- A check of what each step of a script did.

## Design

### Modules

`completion_actions.py` is pure and holds every rule: which completion starts a run, the states of
a run, the check of the result, the loop guard (`Chain`), why a choice is broken (`find_fault`) and
when its notice shows (`notice_step`). `action_runner.py` makes the call, and `action_repairs.py`
reads Home Assistant and writes the notices. `completion-action.ts` holds the panel texts. The
parity registry holds its domains and error codes to the Python ones.

### A run

`store.complete_task` calls `_stamp_action`, the only place that makes a run. It writes
`action_result` on the completion entry, in the same save as the completion:

| Key | Value |
|---|---|
| `entity_id` | the entity, with its new id after a rename |
| `state` | `waiting`, `started`, `done` or `failed` |
| `at` | the start time while it waits, then the time of the last change |
| `context_id` | the id of the run, also the context of its call |
| `error`, `message` | why it failed, from `completion_actions.ERRORS` |
| `script_hash` | the script that had an unknown action, to see an edit of it |

`completion_actions.starts_run` refuses a sensor origin. `_stamp_action` also needs the completion
to be the latest one, so an older date starts nothing. A completion with the date of an earlier
one replaces it and keeps its result, so a service call that comes 2 times gives 1 run.

The store calls its `task_listener` after each event of a task. The runner then keeps exactly 1
timer for the newest run that waits, or none. So an undo, a delete, a new choice and a disabled
entry need no code of their own. When the timer ends, `store.async_start_action` checks the run
again and saves `started` before the call. A stop after that save can lose a call, but it cannot
repeat one.

The call runs in a background task with an empty `contextvars` context. The context of a service
call has the stack of active scripts, and Home Assistant refuses a script that is in that stack.

### The result

`completion_actions.verify` compares the state before and after: a toggle helper must be `off`, a
counter at its start value, and a button or a script must have a new time. A call has 30 seconds.

A script runs through its own service, `script.<unique id>`, and the runner waits for its end with
no limit. Home Assistant makes a repair notice for an unknown action only in an automation. The
blocking call is the only way to get `ServiceNotFound` from a script. A script that is already
active in `single` mode returns no error, so an unchanged time gives `not_started`.

A `stop` step with `error: true`, a wait that ends the script and a stop by a user raise no error
either. `_script_stop` reads them from the trace of the run and gives `stopped`. A condition that is
not true is no error. The trace is not a public interface: with no trace the run counts as done, and
the component tests fail if its form changes.

### Reload, restart and loops

- **Reload.** The active runs and the unsaved results are in `hass.data`, so the next store takes
  them.
- **Restart.** Nothing starts before `async_at_started`. A run that waits starts if it is at
  most 5 minutes late. Any other open run becomes `failed` with `interrupted`.
- **Loops.** `Chain` remembers the context of each run. A completion with that context, or with a
  parent in the chain, starts no run and joins the chain. A context has 1 parent, so the guard sees
  the run and an automation that answers it. It does not see a second automation that answers the
  first one. A rate limit for that would also stop a user who completes a task often.
- **Lists.** A tick on a synced list has the context of the change of that list
  (`TodoSyncDriver._cause`), so the guard also sees a script that ticks a line
  with a `todo` action. Home Assistant gives no context for `shopping_list.complete_item`.

### Repair notices

`action_repairs.ActionRepairs` checks each choice at the start, when the entity comes or goes, when
a service comes or goes, and when the task changes. There is 1 notice for each task:

| Notice | Cause |
|---|---|
| `completion_action_missing` | no entity, or an entity that nothing provides |
| `completion_action_script_invalid` | Home Assistant cannot load the script |
| `completion_action_unknown_action` | a step of the script, or of a script that it runs, is unknown |
| `completion_action_entity_action` | the last run of an entity that is no script found no action |
| `completion_action_no_service` | the domain has no such service |

A choice must be broken for 60 seconds, or for 10 minutes if its integration did not load. A
failed run that found the cause makes the notice at once, until a check finds no fault or Home
Assistant restarts. An unavailable entity makes none. An action name from a template is unknown
until the script runs, and the notice then stays until a run works or a user edits the script.

### Who can set it

The add and update commands and services ask for an admin if the payload changes the choice
([SECURITY.md](../SECURITY.md#completion-actions)). The run has no user. An import is admin-only,
and its dry run warns about each choice that it adds or changes. It refuses an
entity of Home Keeper. An export leaves out the results.

## Trade-offs

- **A delay in the store** over a delay in the panel: Undo works the same on every surface.
- **A saved `started`** over a retry: a button that is pressed 2 times can do harm.
- **A timer that the state of the task drives** over a cancel in each path: a new path cannot
  forget it.
- **Real states and services** over a list of known integrations: the nightly run tests the beta of
  Home Assistant with the same tests (`tests/component/`, `tests/integration/`).

## One-way doors

- The task field `completion_action` with `entity_id`, and the 5 entity domains.
- The completion key `action_result`, its states and its error codes.
- The event `home_keeper_task_action_finished` and its keys `action_entity_id`, `completed_at`,
  `result`, `error` and `message`.
- The script variables `task_id`, `task_name` and `completed_at`.
