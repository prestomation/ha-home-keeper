"""The rules of a completion action: what runs after Done, and what its result means.

A task can name 1 entity that Home Keeper presses, turns off, resets or runs after
the task is completed (#660). ``task["completion_action"]`` holds the choice, and
``completion["action_result"]`` holds what happened:

``{"entity_id", "state", "at", "context_id", "error"?, "message"?, "script_hash"?}``

``state`` goes from ``waiting`` to ``started`` to ``done`` or ``failed``. ``at`` is
the time of the run while the result waits, and the time of the last change after
that. ``context_id`` names the run, also in the logbook of Home Assistant.
``script_hash`` is the script that had an unknown action, to see when a user edits it.

Pure: no Home Assistant import, so the unit tests and the mutation gate run it.
``action_runner.py`` makes the calls and ``action_repairs.py`` the repair notices.
"""

from __future__ import annotations

import hashlib
import json
from collections import OrderedDict
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, NamedTuple

from .const import ORIGIN_PROBLEM_SENSOR_SYNC, ORIGIN_SENSOR_RECOVER

COMPLETION_ACTION = "completion_action"
ACTION_RESULT = "action_result"

WAITING = "waiting"
STARTED = "started"
DONE = "done"
FAILED = "failed"

NOTICE_MISSING = "completion_action_missing"
NOTICE_SCRIPT_INVALID = "completion_action_script_invalid"
NOTICE_UNKNOWN_ACTION = "completion_action_unknown_action"
NOTICE_ENTITY_ACTION = "completion_action_entity_action"
NOTICE_NO_SERVICE = "completion_action_no_service"

ERROR_MISSING = "missing"
ERROR_UNAVAILABLE = "unavailable"
ERROR_OWN_ENTITY = "own_entity"
ERROR_UNKNOWN_ACTION = "unknown_action"
ERROR_NOT_STARTED = "not_started"
ERROR_STOPPED = "stopped"
ERROR_NO_CHANGE = "no_change"
ERROR_TIMEOUT = "timeout"
ERROR_INTERRUPTED = "interrupted"
ERROR_OTHER = "error"
# parity: completion_action_errors
ERRORS = (
    ERROR_MISSING,
    ERROR_UNAVAILABLE,
    ERROR_OWN_ENTITY,
    ERROR_UNKNOWN_ACTION,
    ERROR_NOT_STARTED,
    ERROR_STOPPED,
    ERROR_NO_CHANGE,
    ERROR_TIMEOUT,
    ERROR_INTERRUPTED,
    ERROR_OTHER,
)

#: The errors of a run that show a broken choice, so its notice does not wait.
PROOFS = (ERROR_MISSING, ERROR_UNKNOWN_ACTION)
#: How long a choice must be broken before its notice, in seconds.
BROKEN_FOR_S = 60.0
#: The same for an entity that its integration can still add, such as from MQTT.
RESTORED_FOR_S = 600.0

#: How long Home Keeper waits after Done, so that Undo can stop the run.
DELAY = timedelta(seconds=10)
#: A run that waited through a restart still starts if it is at most this late.
RESUME_WITHIN = timedelta(minutes=5)
#: How many contexts the loop guard keeps.
MAX_CONTEXTS = 1000
#: The longest text that a result keeps from Home Assistant.
MAX_MESSAGE = 255

DOMAIN_SCRIPT = "script"
#: Each domain that a completion action can use, with its service. A script runs
#: through its own service, so it has no fixed name here.
# parity: completion_action_kinds
SERVICES: dict[str, str | None] = {
    "button": "press",
    "input_button": "press",
    "input_boolean": "turn_off",
    "counter": "reset",
    DOMAIN_SCRIPT: None,
}

#: The completions that no person and no automation made. An action after one of
#: these would answer the sensor and not a person.
_SENSOR_ORIGINS = frozenset({ORIGIN_SENSOR_RECOVER, ORIGIN_PROBLEM_SENSOR_SYNC})

#: The keys of a script step that hold data and no steps.
_DATA_KEYS = frozenset(
    {"data", "data_template", "metadata", "target", "variables", "event_data"}
)


def domain_of(entity_id: str) -> str:
    """The domain of *entity_id*."""
    return entity_id.partition(".")[0]


def normalize(value: Any) -> dict[str, str] | None:
    """Clean a ``completion_action``; raise ``ValueError`` for a bad one.

    The value is a map, so that a later version can add more keys. ``None`` and an
    empty map mean no action.
    """
    if value is None or value == {} or value == "":
        return None
    if not isinstance(value, Mapping):
        raise ValueError("completion_action must be a map with an entity_id")
    if unknown := sorted(str(key) for key in value if key != "entity_id"):
        raise ValueError(f"completion_action has unknown keys: {', '.join(unknown)}")
    entity_id = value.get("entity_id")
    if entity_id is None or entity_id == "":
        return None
    if not isinstance(entity_id, str):
        raise ValueError("completion_action.entity_id must be text")
    entity_id = entity_id.strip().lower()
    domain, dot, name = entity_id.partition(".")
    if not dot or not name or "." in name or domain not in SERVICES:
        raise ValueError(
            "completion_action.entity_id must be 1 entity of these domains: "
            + ", ".join(SERVICES)
        )
    return {"entity_id": entity_id}


def action_entity(task: Mapping[str, Any]) -> str | None:
    """The entity that the completion action of *task* uses, or None."""
    action = task.get(COMPLETION_ACTION)
    entity_id = action.get("entity_id") if isinstance(action, Mapping) else None
    return entity_id if isinstance(entity_id, str) and entity_id else None


def rename_entity(task: dict[str, Any], new_entity_id: str) -> None:
    """Point the action of *task*, and each result with the old id, at the new id.

    It is the same entity. So a run that waits goes on, and a failed run still tells
    why the choice cannot work (:func:`last_ended`).
    """
    old_entity_id = action_entity(task)
    task[COMPLETION_ACTION] = {**task[COMPLETION_ACTION], "entity_id": new_entity_id}
    for _entry, result in results(task):
        if result.get("entity_id") == old_entity_id:
            result["entity_id"] = new_entity_id


def changes_action(task: Mapping[str, Any] | None, fields: Mapping[str, Any]) -> bool:
    """Whether *fields* set, change or remove the completion action of *task*.

    *task* is None for a new task. Only an administrator can do this, because the
    action runs without the permissions of the person who completes the task. A value
    that is not correct counts as a change.
    """
    if COMPLETION_ACTION not in fields:
        return False
    try:
        wanted = normalize(fields[COMPLETION_ACTION])
    except ValueError:
        return True
    return wanted != ((task or {}).get(COMPLETION_ACTION) or None)


def starts_run(task: Mapping[str, Any], origin: str | None) -> bool:
    """Whether a completion with *origin* starts the completion action of *task*."""
    return action_entity(task) is not None and origin not in _SENSOR_ORIGINS


def new_result(entity_id: str, context_id: str, *, now: datetime) -> dict[str, Any]:
    """The result of a run that waits."""
    return {
        "entity_id": entity_id,
        "state": WAITING,
        "at": (now + DELAY).isoformat(),
        "context_id": context_id,
    }


def results(task: Mapping[str, Any]) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    """Each completion of *task* that has a result, with the result."""
    return [
        (entry, result)
        for entry in task.get("completions") or []
        if isinstance(result := entry.get(ACTION_RESULT), dict)
    ]


def waiting_run(
    task: Mapping[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]] | None:
    """The newest completion of *task* whose run waits, or None.

    A second Done before the first run starts replaces the first run, so only the
    newest one counts.
    """
    waiting = [pair for pair in results(task) if pair[1].get("state") == WAITING]
    return max(waiting, key=lambda pair: _moment(pair[1].get("at")), default=None)


def start_delay(result: Mapping[str, Any], *, now: datetime) -> float:
    """The seconds until the run with the waiting *result* starts.

    Never longer than :data:`DELAY`, also after a change of the clock.
    """
    left = _moment(result.get("at")) - now.timestamp()
    return min(max(left, 0.0), DELAY.total_seconds())


def with_result(
    task: Mapping[str, Any], context_id: str, changes: Mapping[str, Any] | None
) -> dict[str, Any] | None:
    """A copy of *task* with *changes* on the result of the run *context_id*.

    ``None`` as *changes* removes the result. Returns None if no completion has that
    run, such as after an undo.
    """
    found = False
    entries: list[dict[str, Any]] = []
    for entry in task.get("completions") or []:
        result = entry.get(ACTION_RESULT)
        if isinstance(result, dict) and result.get("context_id") == context_id:
            found = True
            entry = dict(entry)
            if changes is None:
                del entry[ACTION_RESULT]
            else:
                entry[ACTION_RESULT] = {**result, **changes}
        entries.append(entry)
    return {**task, "completions": entries} if found else None


def keep_result(
    before: Mapping[str, Any] | None, entry: dict[str, Any]
) -> dict[str, Any]:
    """*entry* with the result of *before*, the entry that it replaces."""
    if before is None or ACTION_RESULT not in before:
        return entry
    return {**entry, ACTION_RESULT: before[ACTION_RESULT]}


def keep_results(before: Mapping[str, Any], after: dict[str, Any]) -> None:
    """Give each completion of *after* the result that it had in *before*."""
    old = {entry["ts"]: result for entry, result in results(before)}
    for entry in after.get("completions") or []:
        if entry.get("ts") in old:
            entry[ACTION_RESULT] = old[entry["ts"]]


def start_run(
    task: Mapping[str, Any], context_id: str, *, now: datetime
) -> dict[str, Any]:
    """A copy of *task* whose run *context_id* started.

    Every other run that waits goes away: this run replaces it. If the entity of the
    run is not the entity of the task now, the choice changed after Done, and the run
    goes away too.
    """
    entity_id = action_entity(task)
    updated = dict(task)
    for _entry, result in results(task):
        if result.get("state") != WAITING:
            continue
        run = str(result.get("context_id"))
        starts = run == context_id and result.get("entity_id") == entity_id
        changes = {"state": STARTED, "at": now.isoformat()} if starts else None
        updated = with_result(updated, run, changes) or updated
    return updated


def finished(
    error: str | None,
    message: str | None = None,
    script_hash: str | None = None,
    *,
    now: datetime,
) -> dict[str, Any]:
    """The changes that give a run its last state."""
    out: dict[str, Any] = {
        "state": DONE if error is None else FAILED,
        "at": now.isoformat(),
    }
    if error is not None:
        out["error"] = error
    if message:
        out["message"] = message[:MAX_MESSAGE]
    if script_hash:
        out["script_hash"] = script_hash
    return out


def lost_runs(
    task: Mapping[str, Any], running: Iterable[str], *, now: datetime
) -> list[str]:
    """The runs of *task* that a stop of Home Assistant broke.

    A run that started is not started again: nobody knows how far it came. A run that
    waits is lost only if it is late by more than :data:`RESUME_WITHIN`. *running*
    has the runs that are still active, as after a reload of the entry.
    """
    active = set(running)
    return [
        str(result.get("context_id"))
        for _entry, result in results(task)
        if result.get("context_id") not in active
        and (
            result.get("state") == STARTED
            or (result.get("state") == WAITING and _is_late(result.get("at"), now))
        )
    ]


def _moment(at: Any) -> float:
    """The stored time *at* as a number. A time that is not correct is very old."""
    try:
        return datetime.fromisoformat(str(at)).timestamp()
    except (ValueError, OverflowError):
        return 0.0


def _is_late(at: Any, now: datetime) -> bool:
    return now.timestamp() - _moment(at) > RESUME_WITHIN.total_seconds()


def without_open_results(
    completions: Iterable[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Copies of *completions* with no result that waits or that started.

    The history of a deleted task keeps the last results. An open one can get no
    later state there.
    """
    return [
        {
            key: value
            for key, value in entry.items()
            if key != ACTION_RESULT
            or (isinstance(value, dict) and value.get("state") in (DONE, FAILED))
        }
        for entry in completions
    ]


@dataclass(slots=True)
class Chain:
    """The contexts of the runs and of what they caused, each with its parent id.

    A completion that a run caused starts no run, so 2 tasks cannot complete each
    other without end. Home Assistant gives a context 1 parent only. So the chain sees
    the run itself and the automation that answers it, but not the next automation.
    """

    parents: OrderedDict[str, str | None] = field(default_factory=OrderedDict)

    def add(self, context_id: str, parent_id: str | None) -> None:
        """Remember a context. The oldest one goes away when there are too many."""
        self.parents[context_id] = parent_id
        while len(self.parents) > MAX_CONTEXTS:
            self.parents.popitem(last=False)

    def joins(self, context_id: str, parent_id: str | None) -> bool:
        """Whether a run caused the completion with this context.

        The completion is then in the chain too, so what it causes starts no run.
        """
        if context_id not in self.parents and parent_id not in self.parents:
            return False
        self.add(context_id, parent_id)
        return True

    def parent(self, context_id: str) -> str | None:
        """The parent of a context, or None."""
        return self.parents.get(context_id)


def target_error(
    state: str | None, *, own: bool, restored: bool, may_come_back: bool
) -> str | None:
    """Why an entity cannot be used, or None. Its *state* is None if there is no entity.

    *own* is an entity of Home Keeper. Home Assistant keeps a *restored* state for an
    entity that nothing provides now. It is gone, unless its integration can still add
    it (*may_come_back*).
    """
    if state is None:
        return ERROR_MISSING
    if own:
        return ERROR_OWN_ENTITY
    if state != "unavailable":
        return None
    gone = restored and not may_come_back
    return ERROR_MISSING if gone else ERROR_UNAVAILABLE


@dataclass(frozen=True, slots=True)
class Reading:
    """The state and the attributes of an entity at 1 moment."""

    state: str
    attributes: Mapping[str, Any]


def verify(entity_id: str, before: Reading, after: Reading | None) -> str | None:
    """The error of a call that raised nothing, or None if the entity agrees.

    Home Assistant raises no error for an entity that it cannot reach, and a script
    that is already active gives no error either.
    """
    if after is None:
        return ERROR_NO_CHANGE
    domain = domain_of(entity_id)
    if domain == DOMAIN_SCRIPT:
        key = "last_triggered"
        ran = after.attributes.get(key) != before.attributes.get(key)
        return None if ran else ERROR_NOT_STARTED
    if domain == "input_boolean":
        agrees = after.state == "off"
    elif domain == "counter":
        agrees = after.state == str(_counter_start(after.attributes))
    else:
        # The state of a button is the time of its last press.
        agrees = after.state != before.state
    return None if agrees else ERROR_NO_CHANGE


def script_stop(trace: Mapping[str, Any]) -> tuple[str, str | None] | None:
    """The error and its text if the trace of a script says that it broke off, or None.

    Home Assistant raises no error for a ``stop`` step with ``error: true``, for a wait
    that ends the script, and for a stop by a user. A condition that is not true ends
    the script on purpose, so it is no error.
    """
    execution = trace.get("script_execution")
    if execution == "cancelled":
        return ERROR_STOPPED, None
    if execution != "aborted":
        return None
    steps = trace.get("trace")
    last = list(steps.values())[-1:] if isinstance(steps, Mapping) else []
    step = last[0][-1] if last and last[0] else {}
    result = step.get("result") if isinstance(step, Mapping) else None
    if not isinstance(result, Mapping):
        return ERROR_STOPPED, None
    if result.get("result") is False:
        return None
    return ERROR_STOPPED, str(result.get("stop") or "") or None


def _counter_start(attributes: Mapping[str, Any]) -> Any:
    """The value of a counter after a reset: its start value, inside its limits."""
    value = attributes.get("initial") or 0
    if (minimum := attributes.get("minimum")) is not None:
        value = max(value, minimum)
    if (maximum := attributes.get("maximum")) is not None:
        value = min(value, maximum)
    return value


@dataclass(frozen=True, slots=True)
class ScriptCalls:
    """The actions that the steps of a script name."""

    actions: frozenset[str]
    #: A step names its action with a template, so the list can be incomplete.
    has_template: bool


def script_calls(sequence: Any) -> ScriptCalls:
    """Read the actions of a script *sequence*, also those in nested steps.

    A step with ``enabled: false`` does not run, so its actions do not count.
    """
    actions: set[str] = set()
    has_template = False
    stack = [sequence]
    while stack:
        node = stack.pop()
        if isinstance(node, (list, tuple)):
            stack.extend(node)
        if not isinstance(node, Mapping) or node.get("enabled") is False:
            continue
        for key, value in node.items():
            if key in ("action", "service", "service_template"):
                name = value if isinstance(value, str) else None
                if name is not None and "{" not in name:
                    if name.count(".") == 1:
                        actions.add(name.strip().lower())
                    continue
                has_template = True
            elif key not in _DATA_KEYS:
                stack.append(value)
    return ScriptCalls(frozenset(actions), has_template)


def script_hash(configs: Mapping[str, Any]) -> str:
    """A short text that changes when a user edits 1 of the scripts in *configs*."""
    text = json.dumps(configs, sort_keys=True, default=str)
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def last_ended(task: Mapping[str, Any]) -> Mapping[str, Any]:
    """The last result of the entity that *task* uses now, or an empty map."""
    entity_id = action_entity(task)
    ended = [
        result
        for _entry, result in results(task)
        if result.get("state") in (DONE, FAILED)
        and result.get("entity_id") == entity_id
    ]
    return max(ended, key=lambda result: _moment(result.get("at")), default={})


def unknown_action(ended: Mapping[str, Any]) -> str | None:
    """The action that the run with the result *ended* did not find, or None."""
    if ended.get("error") != ERROR_UNKNOWN_ACTION:
        return None
    return ended.get("message") or None


def is_after(ended: Mapping[str, Any], moment: datetime) -> bool:
    """Whether the run with the result *ended* ended at *moment* or later."""
    return _moment(ended.get("at")) >= moment.timestamp()


class Fault(NamedTuple):
    """Why a choice cannot work."""

    notice: str
    action: str = ""
    wait: float = BROKEN_FOR_S


class ScriptSteps(NamedTuple):
    """What the steps of a script call, and the hash of the script."""

    calls: ScriptCalls
    hash: str


def find_fault(
    task: Mapping[str, Any],
    error: str | None,
    *,
    restored: bool,
    has_service: Callable[[str], bool],
    read_script: Callable[[], ScriptSteps | None],
) -> Fault | None:
    """Why the choice of *task* cannot work now, or None.

    *error* is from :func:`target_error` and *restored* is its input. *read_script*
    gives None if Home Assistant does not give the steps of the script.
    """
    entity_id = action_entity(task)
    if entity_id is None:
        return None
    service = SERVICES.get(domain_of(entity_id))
    ended = last_ended(task)
    missed = unknown_action(ended)
    if missed and has_service(missed):
        missed = None
    if error == ERROR_MISSING:
        # Nothing but a reload of the scripts adds a script, so it does not wait long.
        slow = restored and service is not None
        return Fault(NOTICE_MISSING, wait=RESTORED_FOR_S if slow else BROKEN_FOR_S)
    if service is not None:
        # Home Assistant removed the action that Home Keeper uses for this kind.
        action = f"{domain_of(entity_id)}.{service}"
        if not has_service(action):
            return Fault(NOTICE_NO_SERVICE, action)
        # The entity itself uses an action, such as a button from a template.
        return Fault(NOTICE_ENTITY_ACTION, missed) if missed else None
    if error == ERROR_UNAVAILABLE:
        return Fault(NOTICE_SCRIPT_INVALID)
    if error is not None:
        return None
    script = read_script()
    if script is None:
        return Fault(NOTICE_UNKNOWN_ACTION, missed) if missed else None
    # A check of the steps cannot see an action that a template names. So the last run
    # tells it, until a user edits the script.
    uses_it = script.calls.has_template or missed in script.calls.actions
    same = ended.get("script_hash") in (None, script.hash)
    if missed and uses_it and same:
        return Fault(NOTICE_UNKNOWN_ACTION, missed)
    for action in sorted(script.calls.actions):
        if not has_service(action):
            return Fault(NOTICE_UNKNOWN_ACTION, action)
    return None


class NoticeClock(NamedTuple):
    """How long the choice of 1 task is broken. The times are seconds of 1 clock."""

    #: The notice that the choice waits for, or None for a choice that works.
    notice: str | None = None
    since: float = 0.0
    #: The last run at a check that found no fault.
    settled: str | None = None


def notice_step(
    clock: NoticeClock,
    fault: Fault | None,
    ended: Mapping[str, Any],
    *,
    now: float,
    started: datetime,
    shown: bool,
) -> tuple[NoticeClock, float | None]:
    """The next clock after 1 check, and the seconds until the notice shows.

    None means no notice, and 0 means a notice now. *ended* is the last run of the
    choice, *started* is when this Home Keeper started, and *shown* tells that the
    notice of the task shows already.

    A short absence gives no notice. A run that ended after the start, with no good
    check after it, is a proof, so its notice does not wait.
    """
    if fault is None:
        return NoticeClock(settled=ended.get("context_id")), None
    if clock.notice != fault.notice:
        clock = clock._replace(notice=fault.notice, since=now)
    proof = (
        is_after(ended, started)
        and clock.settled != ended.get("context_id")
        and ended.get("error") in PROOFS
    )
    if proof or shown:
        return clock, 0.0
    return clock, max(clock.since + fault.wait - now, 0.0)
