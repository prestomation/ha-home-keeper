"""Runs the action after Done: press, turn off, reset or run 1 entity (#660).

``store.complete_task`` records on the completion that a run waits. This module
starts it 10 seconds later, checks the entity after the call, and saves the result
with ``store.async_finish_action``. The rules are in ``completion_actions.py``.

A script runs through its own service, ``script.<its unique id>``, and this module
waits for its end. That is the only way to get its error: Home Assistant makes a
repair notice for an unknown action in an automation, but not in a script.

Loop guard: saving a result fires an event of the task, and the store then asks for a
new plan. A run that started never waits again, so that plan has no timer. A completion
that a run caused starts no run (``async_new_run``).

A run can be longer than the config entry, because a reload can come at any time. So
the active runs and the results that no store took yet are in ``hass.data``.
"""

from __future__ import annotations

import asyncio
import contextvars
import logging
from collections import OrderedDict
from dataclasses import dataclass, field
from functools import partial
from typing import TYPE_CHECKING, Any

from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.const import ATTR_ENTITY_ID, ATTR_RESTORED, STATE_UNAVAILABLE
from homeassistant.core import CALLBACK_TYPE, Context, HomeAssistant, callback
from homeassistant.exceptions import ServiceNotFound
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.start import async_at_started
from homeassistant.util import dt as dt_util
from homeassistant.util.hass_dict import HassKey

from . import caller, completion_actions
from .action_repairs import ActionRepairs
from .completion_actions import Reading
from .const import DOMAIN
from .models import StoreClosedError

if TYPE_CHECKING:
    from .coordinator import HomeKeeperCoordinator
    from .store import HomeKeeperStore

_LOGGER = logging.getLogger(__name__)

#: How long a call can take. A script has no limit, because it can wait on purpose.
CALL_TIMEOUT_S = 30.0
#: How many contexts the loop guard keeps.
_MAX_CONTEXTS = 1000


@dataclass(slots=True)
class _Runs:
    """The state of the runs that an entry reload must not lose."""

    #: The runs that are active now.
    active: set[str] = field(default_factory=set)
    #: The results that no store took yet: (task id, run) to (error, message, script).
    results: dict[tuple[str, str], tuple[str | None, str | None, str | None]] = field(
        default_factory=dict
    )
    #: The coordinator of the loaded entry. It takes the results.
    coordinator: HomeKeeperCoordinator | None = None
    #: The contexts of the runs and of what they caused, each with its parent id.
    contexts: OrderedDict[str, str | None] = field(default_factory=OrderedDict)


_RUNS: HassKey[_Runs] = HassKey(f"{DOMAIN}_action_runs")


def _runs(hass: HomeAssistant) -> _Runs:
    return hass.data.setdefault(_RUNS, _Runs())


def _remember(runs: _Runs, context_id: str, parent_id: str | None) -> None:
    runs.contexts[context_id] = parent_id
    while len(runs.contexts) > _MAX_CONTEXTS:
        runs.contexts.popitem(last=False)


@callback
def async_new_run(hass: HomeAssistant, cause: Context | None) -> str | None:
    """The context id for a new run, or None if a run caused this completion.

    *cause* is the context of the completion. A script of a run completes a task with
    the context of that run. An automation that answers a run has it as its parent.
    The completion joins the chain, so a longer chain stops too.
    """
    runs = _runs(hass)
    if cause is not None and (
        cause.id in runs.contexts or cause.parent_id in runs.contexts
    ):
        _remember(runs, cause.id, cause.parent_id)
        _LOGGER.debug("A completion action caused this completion, so none starts")
        return None
    run = Context(parent_id=cause.id if cause else None)
    _remember(runs, run.id, run.parent_id)
    return run.id


@callback
def is_own_entity(hass: HomeAssistant, entity_id: str) -> bool:
    """Whether *entity_id* belongs to Home Keeper."""
    entry = er.async_get(hass).async_get(entity_id)
    return entry is not None and entry.platform == DOMAIN


@callback
def script_service(hass: HomeAssistant, entity_id: str) -> str:
    """The name of the service of a script.

    Home Assistant names it after the key of the script, which is its unique id. That
    key stays when a user changes the entity id.
    """
    entry = er.async_get(hass).async_get(entity_id)
    return entry.unique_id if entry is not None else entity_id.partition(".")[2]


@callback
def read_target(hass: HomeAssistant, entity_id: str) -> tuple[Reading, str | None]:
    """The reading of the entity, and the reason why it cannot be used, or None."""
    state = hass.states.get(entity_id)
    if state is None:
        return Reading("", {}), completion_actions.ERROR_MISSING
    reading = Reading(state.state, state.attributes)
    if is_own_entity(hass, entity_id):
        return reading, completion_actions.ERROR_OWN_ENTITY
    if state.state == STATE_UNAVAILABLE:
        if state.attributes.get(ATTR_RESTORED) and not _may_come_back(hass, entity_id):
            return reading, completion_actions.ERROR_MISSING
        return reading, completion_actions.ERROR_UNAVAILABLE
    return reading, None


def _may_come_back(hass: HomeAssistant, entity_id: str) -> bool:
    """Whether the integration of an entity that it does not provide is not ready.

    Home Assistant keeps a state for each registered entity, also when nothing
    provides the entity any more.
    """
    entry = er.async_get(hass).async_get(entity_id)
    if entry is None or entry.config_entry_id is None:
        return False
    config_entry = hass.config_entries.async_get_entry(entry.config_entry_id)
    return config_entry is not None and config_entry.state != ConfigEntryState.LOADED


@callback
def _script_stop(
    hass: HomeAssistant, key: str, context_id: str
) -> tuple[str, str | None] | None:
    """The error of a script run that broke off with no exception, from its trace.

    The trace is the only place where Home Assistant says this, and it is not a public
    interface. Without it, such a run counts as done. The component tests fail if Home
    Assistant changes it.
    """
    try:
        bucket = hass.data["trace"][f"script.{key}"]
        # Home Assistant 2026.1 has a plain map here, and later versions a class.
        all_traces = getattr(bucket, "all_traces", None)
        for trace in all_traces() if all_traces else bucket.values():
            if trace.context.id == context_id:
                return completion_actions.script_stop(trace.as_extended_dict())
    except (AttributeError, KeyError, TypeError):
        pass
    _LOGGER.debug("Home Assistant gives no trace for this run of the script %s", key)
    return None


class CompletionActionRunner:
    """Starts the runs that wait, and keeps the repair notices of the choices."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        coordinator: HomeKeeperCoordinator,
    ) -> None:
        self._hass = hass
        self._entry = entry
        self._coordinator = coordinator
        self._runs = _runs(hass)
        # The timer of the run that waits, for each task.
        self._timers: dict[str, CALLBACK_TYPE] = {}
        # False until Home Assistant has started: the entity of a run that waited
        # through a restart may not exist before that.
        self._live = False
        self._stopped = False
        self.repairs = ActionRepairs(hass, self._store)

    @property
    def _store(self) -> HomeKeeperStore:
        return self._coordinator.store

    @callback
    def async_start(self) -> None:
        """Attach to the store, and resume when Home Assistant has started."""
        self._runs.coordinator = self._coordinator
        self._store.task_listener = self._handle_task_change
        self._entry.async_on_unload(self._stop)
        self._entry.async_on_unload(async_at_started(self._hass, self._async_resume))

    @callback
    def _stop(self) -> None:
        self._stopped = True
        self._live = False
        if self._runs.coordinator is self._coordinator:
            self._runs.coordinator = None
        self._store.task_listener = None
        for cancel in self._timers.values():
            cancel()
        self._timers.clear()
        self.repairs.async_stop()

    async def _async_resume(self, _hass: HomeAssistant) -> None:
        """Close the runs that a stop broke, and start the ones that still wait."""
        try:
            await async_save_results(self._hass)
            await self._async_close_lost_runs()
        except StoreClosedError:
            return
        if self._stopped:
            return
        self._live = True
        for task_id in list(self._store.get_tasks()):
            self._plan(task_id)
        self.repairs.async_start()

    async def _async_close_lost_runs(self) -> None:
        now = dt_util.now()
        for task_id, task in list(self._store.get_tasks().items()):
            for run in completion_actions.lost_runs(task, self._runs.active, now=now):
                await self._store.async_finish_action(
                    task_id, run, completion_actions.ERROR_INTERRUPTED
                )

    @callback
    def _handle_task_change(self, task_id: str) -> None:
        self._plan(task_id)
        if self._live:
            self.repairs.async_check(task_id)

    @callback
    def _plan(self, task_id: str) -> None:
        """Keep exactly 1 timer for the run of the task that waits, or none."""
        if cancel := self._timers.pop(task_id, None):
            cancel()
        if not self._live:
            return
        pair = completion_actions.waiting_run(self._store.get_task(task_id) or {})
        if pair is None:
            return
        at = dt_util.parse_datetime(str(pair[1].get("at")))
        delay = (at - dt_util.now()).total_seconds() if at else 0.0
        limit = completion_actions.DELAY.total_seconds()
        self._timers[task_id] = async_call_later(
            self._hass, min(max(delay, 0.0), limit), partial(self._handle_due, task_id)
        )

    @callback
    def _handle_due(self, task_id: str, _now: Any) -> None:
        self._timers.pop(task_id, None)
        # A new, empty context: the timer has a copy of the variables of the service
        # call that completed the task. Home Assistant keeps the stack of active
        # scripts there, and it would refuse a script that is in it.
        contextvars.Context().run(
            self._hass.async_create_background_task,
            self._async_run(task_id),
            f"{DOMAIN} completion action {task_id}",
        )

    async def _async_run(self, task_id: str) -> None:
        """Make 1 run: save the start, make the call, save the result."""
        task = self._store.get_task(task_id)
        pair = completion_actions.waiting_run(task or {})
        if task is None or pair is None:
            return
        entry, result = pair
        run, entity_id = str(result["context_id"]), str(result["entity_id"])
        # Before the save: a reload during the save must see that the run is active.
        self._runs.active.add(run)
        try:
            try:
                if not await self._store.async_start_action(task_id, run):
                    return
            except StoreClosedError:
                # The entry unloaded. The file still has the run as waiting.
                return
            error, message = await self._async_call(
                entity_id,
                Context(id=run, parent_id=self._runs.contexts.get(run)),
                {
                    "task_id": task_id,
                    "task_name": task.get("name"),
                    "completed_at": entry["ts"],
                },
            )
            if self._hass.is_stopping:
                # A script that the stop ended reports no error. The next start
                # records that the result is not known.
                return
            script = None
            if error == completion_actions.ERROR_UNKNOWN_ACTION:
                script = self.repairs.script_hash(entity_id)
            self._runs.results[(task_id, run)] = (error, message, script)
        finally:
            self._runs.active.discard(run)
        await async_save_results(self._hass)

    async def _async_call(
        self, entity_id: str, context: Context, variables: dict[str, Any]
    ) -> tuple[str | None, str | None]:
        """Use the entity; return the error and its text, or ``(None, None)``."""
        before, error = read_target(self._hass, entity_id)
        if error is not None:
            return error, None
        domain = completion_actions.domain_of(entity_id)
        service = completion_actions.SERVICES.get(domain)
        data: dict[str, Any] = {ATTR_ENTITY_ID: entity_id}
        limit: float | None = CALL_TIMEOUT_S
        if service is None:
            service, data, limit = (
                script_service(self._hass, entity_id),
                variables,
                None,
            )
        timer = asyncio.timeout(limit)
        try:
            async with timer:
                await self._hass.services.async_call(
                    domain, service, data, blocking=True, context=context
                )
        except ServiceNotFound as err:
            name = f"{err.domain}.{err.service}"
            return completion_actions.ERROR_UNKNOWN_ACTION, name
        except TimeoutError as err:
            if timer.expired():
                return completion_actions.ERROR_TIMEOUT, None
            return completion_actions.ERROR_OTHER, str(err) or type(err).__name__
        except asyncio.CancelledError:
            # Home Assistant raises this also if a user stops a script that waits for
            # its turn. Only a request to stop this task is not a result.
            if (task := asyncio.current_task()) is None or task.cancelling():
                raise
            return completion_actions.ERROR_STOPPED, None
        except Exception as err:
            return completion_actions.ERROR_OTHER, str(err) or type(err).__name__
        if domain == completion_actions.DOMAIN_SCRIPT and (
            stop := _script_stop(self._hass, service, context.id)
        ):
            return stop
        state = self._hass.states.get(entity_id)
        after = Reading(state.state, state.attributes) if state else None
        return completion_actions.verify(entity_id, before, after), None


async def async_save_results(hass: HomeAssistant) -> None:
    """Give each result to the store of the loaded entry.

    With no loaded entry, the results stay, and the next setup calls this again.
    """
    runs = _runs(hass)
    for key in list(runs.results):
        if (coordinator := runs.coordinator) is None:
            return
        if (outcome := runs.results.pop(key, None)) is None:
            continue
        task_id, run = key
        context = Context(id=run, parent_id=runs.contexts.get(run))
        try:
            with caller.caller(context):
                saved = await coordinator.store.async_finish_action(
                    task_id, run, *outcome
                )
        except StoreClosedError:
            runs.results[key] = outcome
            return
        if saved:
            await coordinator.async_request_refresh()
