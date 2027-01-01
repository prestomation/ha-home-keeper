"""Repair notices for a completion action that cannot work (#660).

A user must learn about a broken choice before the next Done, not after it. So this
module checks each choice when Home Assistant has started, when the entity comes or
goes, when a service comes or goes, and when the task changes. The notice is in
Settings > Repairs, and it goes away when the cause goes away.

Loop guard: a check writes only the issue registry, and no check listens to that.

An entity that is away for a short time gives no notice. A run that failed because
the entity or an action does not exist gives its notice at once, until a check finds
the choice good again.
"""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Callable, Mapping
from functools import partial
from typing import TYPE_CHECKING, Any, NamedTuple

from homeassistant.const import (
    ATTR_RESTORED,
    EVENT_SERVICE_REGISTERED,
    EVENT_SERVICE_REMOVED,
    STATE_UNAVAILABLE,
)
from homeassistant.core import (
    CALLBACK_TYPE,
    Event,
    EventStateChangedData,
    HomeAssistant,
    callback,
)
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.event import async_call_later, async_track_state_change_event
from homeassistant.util import dt as dt_util

from . import completion_actions
from .completion_actions import ScriptCalls
from .const import DOMAIN

if TYPE_CHECKING:
    from .store import HomeKeeperStore

_LOGGER = logging.getLogger(__name__)

ISSUE_PREFIX = "completion_action_"
NOTICE_MISSING = "completion_action_missing"
NOTICE_SCRIPT_INVALID = "completion_action_script_invalid"
NOTICE_UNKNOWN_ACTION = "completion_action_unknown_action"
NOTICE_ENTITY_ACTION = "completion_action_entity_action"
NOTICE_NO_SERVICE = "completion_action_no_service"

#: The errors of a run that show a broken choice, so its notice does not wait.
_PROOFS = (completion_actions.ERROR_MISSING, completion_actions.ERROR_UNKNOWN_ACTION)

#: How long a choice must be broken before its notice.
BROKEN_FOR_S = 60.0
#: The same for an entity that its integration can still add, such as from MQTT.
RESTORED_FOR_S = 600.0
#: Many services come and go together, so 1 check is enough for all of them.
SERVICES_SETTLE_S = 2.0

#: With ``:``, ``.`` and ``@``, because Markdown makes a link of a plain address.
_MARKDOWN = re.compile(r"([\\`*_{}\[\]()<>#|~:.@])")


class Fault(NamedTuple):
    """Why a choice cannot work."""

    notice: str
    action: str = ""
    wait: float = BROKEN_FOR_S


def _escape(text: str) -> str:
    """*text* with no Markdown effect, because a repair notice is Markdown."""
    return _MARKDOWN.sub(r"\\\1", " ".join(text.split()))


@callback
def async_delete_notices(hass: HomeAssistant) -> None:
    """Delete every notice, when the config entry goes away."""
    for domain, issue_id in list(ir.async_get(hass).issues):
        if domain == DOMAIN and issue_id.startswith(ISSUE_PREFIX):
            ir.async_delete_issue(hass, DOMAIN, issue_id)


class ActionRepairs:
    """Keeps 1 notice for each task whose completion action cannot work."""

    def __init__(self, hass: HomeAssistant, store: HomeKeeperStore) -> None:
        self._hass = hass
        self._store = store
        # When each task was first found broken, with the notice that it waits for.
        self._since: dict[str, tuple[str, float]] = {}
        # The entity of each task that has a choice.
        self._choices: dict[str, str] = {}
        # The last run of each task at a check that found no fault.
        self._settled: dict[str, str | None] = {}
        self._started = dt_util.now()
        self._rechecks: dict[str, CALLBACK_TYPE] = {}
        self._unsubscribe: list[Callable[[], None]] = []
        self._unsubscribe_states: CALLBACK_TYPE | None = None
        self._tracked: frozenset[str] = frozenset()
        self._services_timer: CALLBACK_TYPE | None = None
        self._active = False

    @callback
    def async_start(self) -> None:
        """Check every choice, and start to follow the changes."""
        self._active = True
        for event_type in (EVENT_SERVICE_REGISTERED, EVENT_SERVICE_REMOVED):
            self._unsubscribe.append(
                self._hass.bus.async_listen(event_type, self._handle_service)
            )
        self._async_check_all()

    @callback
    def async_stop(self) -> None:
        """Stop to follow the changes. The notices stay for the next setup."""
        self._active = False
        while self._unsubscribe:
            self._unsubscribe.pop()()
        for cancel in (self._unsubscribe_states, self._services_timer):
            if cancel is not None:
                cancel()
        self._unsubscribe_states = self._services_timer = None
        for cancel in self._rechecks.values():
            cancel()
        self._rechecks.clear()

    # ── what starts a check ────────────────────────────────────────────────────
    @callback
    def _handle_service(self, _event: Event[Any]) -> None:
        if self._services_timer is None and self._tracked:
            self._services_timer = async_call_later(
                self._hass, SERVICES_SETTLE_S, self._handle_services_settled
            )

    @callback
    def _handle_services_settled(self, _now: Any) -> None:
        self._services_timer = None
        self._async_check_all()

    @callback
    def _handle_state(self, event: Event[EventStateChangedData]) -> None:
        """Check the tasks of an entity that came, went or became available.

        Each other change of state says nothing about the choice.
        """
        old, new = event.data["old_state"], event.data["new_state"]
        if (
            old is not None
            and new is not None
            and STATE_UNAVAILABLE not in (old.state, new.state)
        ):
            return
        for task_id, entity_id in list(self._choices.items()):
            if entity_id == event.data["entity_id"]:
                self._async_check(task_id)

    @callback
    def _async_check_all(self) -> None:
        notices = {
            issue_id.removeprefix(ISSUE_PREFIX)
            for domain, issue_id in ir.async_get(self._hass).issues
            if domain == DOMAIN and issue_id.startswith(ISSUE_PREFIX)
        }
        before = set(self._choices)
        self._choices = {
            task_id: entity_id
            for task_id, task in self._store.get_tasks().items()
            if (entity_id := completion_actions.action_entity(task))
        }
        self._follow_entities()
        for task_id in before | set(self._choices) | notices:
            self._async_check(task_id)

    # ── the check ──────────────────────────────────────────────────────────────
    @callback
    def async_check(self, task_id: str) -> None:
        """Check 1 task after a change of it."""
        if not self._active:
            return
        before = self._choices.get(task_id)
        now = completion_actions.action_entity(self._store.get_task(task_id) or {})
        if before is None and now is None:
            return
        if before != now:
            if now is None:
                del self._choices[task_id]
            else:
                self._choices[task_id] = now
            self._follow_entities()
        self._async_check(task_id)

    @callback
    def _async_check(self, task_id: str) -> None:
        """Make, keep or delete the notice of 1 task."""
        if cancel := self._rechecks.pop(task_id, None):
            cancel()
        task = self._store.get_task(task_id) or {}
        ended = completion_actions.last_ended(task)
        fault = self._fault(task, ended)
        issue_id = ISSUE_PREFIX + task_id
        issue = ir.async_get(self._hass).async_get_issue(DOMAIN, issue_id)
        if fault is None:
            self._since.pop(task_id, None)
            if ended:
                self._settled[task_id] = ended.get("context_id")
            else:
                self._settled.pop(task_id, None)
            if issue is not None:
                ir.async_delete_issue(self._hass, DOMAIN, issue_id)
            return
        now = time.monotonic()
        notice, since = self._since.get(task_id, ("", now))
        if notice != fault.notice:
            since = now
        self._since[task_id] = (fault.notice, since)
        # A run that ended after the start, with no good check after it, is a proof.
        fresh = (
            completion_actions.is_after(ended, self._started)
            and self._settled.get(task_id) != ended.get("context_id")
            and ended.get("error") in _PROOFS
        )
        left = 0.0 if fresh else fault.wait - (now - since)
        # A notice from before a restart is still there, but it is not active.
        if left > 0 and not (issue is not None and issue.active):
            self._rechecks[task_id] = async_call_later(
                self._hass, left, partial(self._handle_recheck, task_id, fault.notice)
            )
            return
        self._raise(task, fault)

    @callback
    def _handle_recheck(self, task_id: str, notice: str, _now: Any) -> None:
        self._rechecks.pop(task_id, None)
        # The wait is over, whatever the clock says to the millisecond.
        self._since[task_id] = (notice, float("-inf"))
        self._async_check(task_id)

    @callback
    def _raise(self, task: dict[str, Any], fault: Fault) -> None:
        from .action_runner import script_service  # lazy: it imports this module

        entity_id = completion_actions.action_entity(task) or ""
        placeholders = {
            # The title is plain text. The name tells 2 notices apart in the list.
            "task_name": str(task.get("name") or ""),
            "task": _escape(str(task.get("name") or "")),
            "entity": entity_id,
            "task_url": f"/home-keeper/tasks/{task['id']}",
        }
        if fault.notice in (NOTICE_SCRIPT_INVALID, NOTICE_UNKNOWN_ACTION):
            script = script_service(self._hass, entity_id)
            placeholders["script_url"] = f"/config/script/edit/{script}"
        if fault.action:
            placeholders["action"] = fault.action
        ir.async_create_issue(
            self._hass,
            DOMAIN,
            ISSUE_PREFIX + task["id"],
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key=fault.notice,
            translation_placeholders=placeholders,
        )

    def _fault(self, task: dict[str, Any], ended: Mapping[str, Any]) -> Fault | None:
        """Why the choice of *task* cannot work now, or None.

        *ended* is the result of its last run.
        """
        from .action_runner import read_target, script_service

        entity_id = completion_actions.action_entity(task)
        if entity_id is None:
            return None
        domain = completion_actions.domain_of(entity_id)
        service = completion_actions.SERVICES.get(domain)
        missed = completion_actions.unknown_action(ended)
        if missed and self._has_service(missed):
            missed = None
        reading, error = read_target(self._hass, entity_id)
        if error == completion_actions.ERROR_MISSING:
            restored = service and reading.attributes.get(ATTR_RESTORED)
            return Fault(
                NOTICE_MISSING, wait=RESTORED_FOR_S if restored else BROKEN_FOR_S
            )
        if service:
            # Home Assistant removed the action that Home Keeper uses for this kind.
            action = f"{domain}.{service}"
            if not self._has_service(action):
                return Fault(NOTICE_NO_SERVICE, action)
            # The entity itself uses an action, such as a button from a template.
            return Fault(NOTICE_ENTITY_ACTION, missed) if missed else None
        if error == completion_actions.ERROR_UNAVAILABLE:
            return Fault(NOTICE_SCRIPT_INVALID)
        if error is not None:
            return None
        script = self._read_script(script_service(self._hass, entity_id))
        calls = script[0] if script else None
        # A check of the steps cannot see an action that a template names. So the last
        # run tells it, until a user edits the script.
        uses_it = calls is None or calls.has_template or missed in calls.actions
        same = script is None or ended.get("script_hash") in (None, script[1])
        if missed and uses_it and same:
            return Fault(NOTICE_UNKNOWN_ACTION, missed)
        for action in sorted(calls.actions if calls else ()):
            if not self._has_service(action):
                return Fault(NOTICE_UNKNOWN_ACTION, action)
        return None

    def _has_service(self, action: str) -> bool:
        domain, _, service = action.partition(".")
        return self._hass.services.has_service(domain, service)

    @callback
    def script_hash(self, entity_id: str) -> str | None:
        """A text that changes when a user edits the script, or None if not known."""
        from .action_runner import script_service

        script = self._read_script(script_service(self._hass, entity_id))
        return script[1] if script else None

    def _read_script(self, key: str) -> tuple[ScriptCalls, str] | None:
        """The actions and the hash of the script *key* and of each script it calls.

        None if Home Assistant does not give the steps. Its script component is not a
        public interface. The choice then works as before, and a run still gives the
        name of an action that does not exist.
        """
        actions: set[str] = set()
        has_template = False
        configs: dict[str, Any] = {}
        try:
            entities = {e.unique_id: e for e in self._hass.data["script"].entities}
            entities[key]  # the script itself must be there
            names = [key]
            while names:
                name = names.pop()
                if name in configs or (entity := entities.get(name)) is None:
                    continue
                configs[name] = entity.raw_config
                calls = completion_actions.script_calls(entity.script.sequence)
                actions |= calls.actions
                has_template = has_template or calls.has_template
                names += [
                    action.partition(".")[2]
                    for action in calls.actions
                    if completion_actions.domain_of(action) == "script"
                ]
        except (AttributeError, KeyError, TypeError):
            _LOGGER.debug("Home Assistant gives no steps for the script %s", key)
            return None
        return (
            ScriptCalls(frozenset(actions), has_template),
            completion_actions.script_hash(configs),
        )

    @callback
    def _follow_entities(self) -> None:
        """Listen to the entities that the tasks use now."""
        entities = frozenset(self._choices.values())
        if entities == self._tracked and self._unsubscribe_states is not None:
            return
        if self._unsubscribe_states is not None:
            self._unsubscribe_states()
            self._unsubscribe_states = None
        self._tracked = entities
        if entities:
            self._unsubscribe_states = async_track_state_change_event(
                self._hass, sorted(entities), self._handle_state
            )
