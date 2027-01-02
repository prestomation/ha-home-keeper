"""What the two to-do list drivers do the same way, in one place.

``shopping_sync.py`` (auto-buy reminders mirrored onto a shopping list) and
``todo_list_sync.py`` (profile-filtered chores kept in step with household
lists) are two different state machines driving one API: somebody else's
``todo.*`` entity, read over ``todo.get_items`` and written with
``todo.add_item`` / ``update_item`` / ``remove_item``. Snapshotting lists
defensively, refusing to call a service the entity does not support, holding the
re-entrancy guard and the pass budget around a plan-and-apply loop, saying a
thing once rather than on every event — none of that is specific to either sync,
so it lives here, and each driver supplies only what genuinely differs: how it
resolves its targets, what it plans, how it applies that plan, and what an
inbound tick means.

The three properties both drivers owe their callers are properties of this base:

* **It never breaks its caller.** A pass runs off the back of a completion, a
  stock adjustment or a task event; a list that is unavailable, unloaded, or
  refuses new items must cost nothing more than a log line. Every outbound call
  is best-effort (the ``notifier`` precedent) and :meth:`async_sync` swallows
  whatever reaches it.
* **A failed call is retried, never compensated.** The planners hand back the
  bookkeeping as it will read once every operation has succeeded; anything that
  raised puts its entry back, so the next pass tries again. That restoration is
  each subclass's ``_apply``, because the ops it walks differ.
* **It reads a to-do list only when there is a reason to.** Each planner's
  ``needs_pass`` answers "has Home Keeper drifted from what it last wrote" from
  memory alone; only the surfaces watching the *other* side of the loop — a
  list's own state changes, the periodic sweep — force a read.

Everything the log says is a class-level knob rather than a shared string: a
household reading its log should see "shopping list" or "synced to-do list",
whichever actually happened, and each driver keeps logging under its own module
name.

``problem_sync.py`` is deliberately not a subclass. It mirrors ``binary_sensor``
entities into tasks off the entity registry and a state listener, and never
reads or writes a to-do list at all — what it shares with these two is the pure
planner/HA-driver split, not a mechanism.
"""

from __future__ import annotations

import asyncio
import logging
from abc import ABC, abstractmethod
from collections.abc import Callable, Collection
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any, ClassVar

from homeassistant.components.todo import TodoListEntityFeature
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import (
    CALLBACK_TYPE,
    Event,
    EventStateChangedData,
    HomeAssistant,
    callback,
)
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import async_call_later

from .shopping import normalize_items
from .todo_gone import GONE_AT, lines_gone
from .todo_items import (
    CAP_DESCRIPTION,
    CAP_DUE_DATE,
    STATUS_COMPLETED,
    STATUS_NEEDS_ACTION,
    completed_shown,
    lists_to_refresh,
)

if TYPE_CHECKING:
    from .coordinator import HomeKeeperCoordinator

_TODO_SERVICE_DOMAIN = "todo"

# How long to wait, in seconds, before the 1 follow-up run after a run that used all
# its passes. It is long enough for a burst of changes to end. It is short because a
# line that Home Keeper just added has no uid until the next pass, and a tick on such a
# line does not count.
FOLLOW_UP_DELAY = 1.0

# How many times to refresh a list for 1 answer that is new for sure. An entity can skip
# the full read while its server reports no change: the CalDAV entity does that 3 times
# at most. With no such skip, the calls after the first cost nearly nothing.
REFRESHES = 4

# How long to wait, in seconds, for 1 refresh.
REFRESH_TIMEOUT = 30.0


@dataclass(frozen=True)
class Reading:
    """What a pass read, for the plan.

    *lists* gives what the store must remember of each list when it is called, because
    the other sync can learn of a list while this one writes. *others* are the lines of
    the other sync that are gone (``todo_gone.lines_gone``).
    """

    items_by_entity: dict[str, list[dict[str, Any]]]
    lists: Callable[[], dict[str, dict[str, Any]]]
    keeps_completed: list[str]
    answers: dict[str, bool]
    others: dict[str, list[dict[str, Any]]]


class TodoSyncDriver(ABC):
    """The Home-Assistant-facing half of a to-do list sync.

    A subclass owns its own targets, planner and plan application; it implements
    :meth:`_sync_once` and sets the class-level strings below, which are the
    only things the shared paths say out loud.
    """

    # Where the shared paths log, so a message still reads as coming from the
    # driver that produced it rather than from this base.
    _logger: ClassVar[logging.Logger]
    # Burning the whole pass budget twice in a row (``async_sync``), with the count.
    _unsettled_warning: ClassVar[str]
    # A pass that raised (``async_sync``), logged with the traceback.
    _failed_pass_message: ClassVar[str]
    # A configured target that does not exist (``_read_lists``), by entity id.
    _missing_list_warning: ClassVar[str]
    # A list that exists but is not readable yet (``_read_lists``), by entity id.
    _unavailable_list_debug: ClassVar[str]
    # An entity missing the feature a call needs (``_call``): entity id, service.
    _unsupported_feature_warning: ClassVar[str]

    # One pass can beget another: an inbound tick completes a task, which the
    # lists then have to be told about. Two passes cover that; the extra headroom
    # absorbs our own writes echoing back through each list's state. The cap is
    # what guarantees the loop ends whatever the lists do.
    _MAX_PASSES: ClassVar[int] = 4

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        coordinator: HomeKeeperCoordinator,
    ) -> None:
        self._hass = hass
        self._entry = entry
        self._coordinator = coordinator
        self._running = False
        self._pending = False
        self._stopped = False
        # Cancels the follow-up run that waits, if there is 1 (``_follow_up_later``).
        self._cancel_follow_up: CALLBACK_TYPE | None = None
        # Set by the first pass after Home Assistant has started. A pass before then
        # reads lists that other integrations have not set up yet (B10-8).
        self._started = False
        # The lines that the last pass held, and since when, on the clock of
        # ``time.monotonic`` (``todo_items.hold_absent``). Not stored on purpose: a
        # restart starts the time again.
        self._absent: dict[str, float] = {}
        # What the next plan needs of the last one (``todo_gone.GoneLines``), and since
        # when each completed line shows (``todo_items.completed_shown``).
        self._shown: dict[str, set[str]] = {}
        self._read: dict[str, set[str]] = {}
        self._completed: dict[tuple[str, str], float] = {}
        # The bookkeeping keys that the user has a question about, and the answer for
        # each key until the next pass.
        self._ask: set[str] = set()
        self._answers: dict[str, bool] = {}
        # Reasons already logged at warning level, so a permanently misconfigured
        # target says its piece once instead of on every event that pokes a pass.
        self._warned: set[str] = set()
        # The lists whose state changes this driver watches, and the callback that
        # stops the watch. An options change moves the watch with no reload (#467).
        self._watched: tuple[str, ...] = ()
        self._unwatch: CALLBACK_TYPE | None = None

    # ── lifecycle ────────────────────────────────────────────────────────────
    async def async_initial_sync(self) -> None:
        """Bring the lists in step once Home Assistant has finished starting.

        Deferred to the started event rather than run during setup: the lists we
        write to belong to other integrations, which may not have set up yet, and
        a target that reads as missing would have us do nothing.
        """
        self._started = True
        await self.async_sync(force=True)

    @callback
    def _async_stop(self) -> None:
        self._stopped = True
        if self._cancel_follow_up is not None:
            self._cancel_follow_up()
            self._cancel_follow_up = None

    @abstractmethod
    def _watched_lists(self) -> list[str]:
        """The entity ids of the lists to watch, from the current options."""

    @callback
    def _watch_lists(self, track: Callable[..., CALLBACK_TYPE]) -> None:
        """Watch the state of the lists that the options name now.

        *track* is ``async_track_state_change_event``, passed in by each driver so
        that its tests can replace it. The entry unload stops the watch through
        ``_unwatch_lists``, which each driver registers once.
        """
        targets = tuple(sorted(set(self._watched_lists())))
        if targets == self._watched:
            return
        self._unwatch_lists()
        self._watched = targets
        if targets:
            self._unwatch = track(self._hass, list(targets), self._handle_state_change)

    @callback
    def _unwatch_lists(self) -> None:
        if self._unwatch is not None:
            self._unwatch()
            self._unwatch = None
        self._watched = ()

    @abstractmethod
    def _rewatch_lists(self) -> None:
        """Call ``_watch_lists`` with the driver's own tracker."""

    async def async_apply_options(self) -> None:
        """Follow an options change with no reload: watch the new lists, then sync.

        Before Home Assistant has started, the initial pass is still to come, so
        only the watch moves.
        """
        self._rewatch_lists()
        if self._started:
            await self.async_sync(force=True)

    @callback
    def _handle_state_change(self, event: Event[EventStateChangedData]) -> None:
        # A to-do entity's state is its outstanding-item count, so a tick-off
        # always lands here — and it is invisible to ``needs_pass``, which can
        # only see Home Keeper's own side. Hence the forced pass. Our own writes
        # echo back too; a settled pass emits nothing, and the re-entrancy guard
        # folds the burst into one run.
        self._hass.async_create_task(self.async_sync(force=True))

    # ── the pass ─────────────────────────────────────────────────────────────
    async def async_sync(self, *, force: bool = False) -> None:
        """Bring the lists in step. Never raises.

        *force* reads the lists even when Home Keeper's own state looks settled,
        which is the only way to notice the other side of the loop — an item
        ticked off on somebody's phone.
        """
        await self._run_passes(force=force, follow_up=False)

    async def _run_passes(self, *, force: bool, follow_up: bool) -> None:
        """Run passes until 1 settles, or until the budget is used.

        A run that uses its budget can still have a change to read: a tick that came
        in during the last pass, or the line that the last pass added. That change is
        not lost. 1 follow-up run reads it when the burst is over. A follow-up that
        uses its budget too means that something fails and retries, so it warns and
        starts no other run.
        """
        if self._running:
            # Poked mid-pass — our own writes echoing back, or the completion
            # this pass just made. Fold it into the run already in flight instead
            # of nesting.
            self._pending = True
            return
        self._running = True
        self._pending = False
        try:
            for attempt in range(self._MAX_PASSES):
                again = await self._sync_once(force=force or attempt > 0)
                if not (again or self._pending):
                    break
                self._pending = False
            else:
                # The budget exists so the loop always ends, not because ending
                # this way is fine. A quick burst of changes can use it once.
                # Using it again after the burst means something is failing and
                # retrying — say so, rather than exiting quietly and leaving the
                # lists stale with no trace of why.
                if follow_up:
                    self._logger.warning(self._unsettled_warning, self._MAX_PASSES)
                else:
                    self._follow_up_later()
        except Exception:  # a broken list must never break what triggered us
            self._logger.exception(self._failed_pass_message)
        finally:
            self._running = False
            self._pending = False

    @callback
    def _follow_up_later(self) -> None:
        """Start the follow-up run after ``FOLLOW_UP_DELAY``. 1 waits at a time.

        A run that settles in the meantime does not cancel it: a run with no *force*
        can settle without a read of the lists.
        """
        if self._stopped or self._cancel_follow_up is not None:
            return

        async def _follow_up(_now: datetime) -> None:
            self._cancel_follow_up = None
            await self._run_passes(force=True, follow_up=True)

        self._cancel_follow_up = async_call_later(
            self._hass, FOLLOW_UP_DELAY, _follow_up
        )

    @abstractmethod
    async def _sync_once(self, *, force: bool) -> bool:
        """One plan-and-apply pass. Returns True when another pass is warranted."""

    # ── the lines that are gone ──────────────────────────────────────────────
    @abstractmethod
    def _other_tracked(self) -> dict[str, dict[str, Any]]:
        """The bookkeeping of the other sync, which can have lines on the same list."""

    async def _read_for_plan(
        self,
        tracked: dict[str, dict[str, Any]],
        to_read: list[str],
        *,
        targets: set[str],
        uptime: float,
    ) -> Reading:
        """Snapshot the lists, with what the plan needs to judge a missing line.

        *uptime* is from before the reads: the plan must not end a hold that this asked
        no list about.
        """
        # A list that the user has a question about is not asked again and again.
        unasked = {key: entry for key, entry in tracked.items() if key not in self._ask}
        # Before it does what the user said, it looks 1 last time. An answer that comes
        # during the reads waits for the next pass, which does that.
        answers = dict(self._answers)
        items_by_entity = await self._read_lists(
            to_read,
            targets=targets,
            refresh=lists_to_refresh(unasked, absent=self._absent, uptime=uptime)
            | {tracked[key]["entity_id"] for key in answers if key in tracked},
        )
        self._completed, keeps = completed_shown(
            items_by_entity, since=self._completed, uptime=uptime
        )

        def lists() -> dict[str, dict[str, Any]]:
            held = {
                str(e.get("entity_id") or "") for e in self._other_tracked().values()
            }
            known = self._coordinator.store.get_todo_lists()
            used = {key: known[key] for key in known if key in held or key in to_read}
            return used | {key: {"shows_completed": True} for key in sorted(keeps)}

        # An answer about a list that cannot be read waits for it.
        for key, entry in tracked.items():
            if entry["entity_id"] not in items_by_entity:
                answers.pop(key, None)
        if not self._stopped:
            for key in answers:
                del self._answers[key]
        return Reading(
            items_by_entity=items_by_entity,
            lists=lists,
            keeps_completed=[k for k, v in lists().items() if v.get("shows_completed")],
            answers=answers,
            others=lines_gone(self._other_tracked(), items_by_entity),
        )

    @callback
    def _ask_user(
        self,
        tracked: dict[str, dict[str, Any]],
        ask: Collection[str] = (),
        left: Collection[str] = (),
    ) -> None:
        """Ask about the lines in *ask*, and go on to ask about the marked ones.

        Not about those in *left*: their sync does not use the list any more, so an
        answer can do nothing.
        """
        self._ask = {
            key
            for key, entry in tracked.items()
            if GONE_AT in entry and key not in left and (key in ask or key in self._ask)
        }
        gone: dict[str, dict[str, str]] = {}
        for key in self._ask - self._answers.keys():
            names = gone.setdefault(tracked[key]["entity_id"], {})
            names[key] = str(tracked[key]["summary"])
        self._coordinator.gone_questions.async_ask(
            self._hass, type(self).__name__, gone
        )

    @callback
    def async_asked(self, entity_id: str) -> frozenset[str]:
        """The tasks in the question about a list now, for ``async_answer``."""
        return self._coordinator.gone_questions.asked(type(self).__name__, entity_id)

    async def async_answer(self, keys: Collection[str], *, completed: bool) -> None:
        """Do what the user said about the tasks that the question showed them.

        Only for the lines that are still gone in a new answer of the list. A task that
        went while the question was on the screen gets its own question.
        """
        if keys:
            self._answers |= dict.fromkeys(keys, completed)
            await self.async_sync(force=True)

    @callback
    def _take_back_questions(self) -> None:
        self._ask_user({})

    # ── reading ──────────────────────────────────────────────────────────────
    async def _read_lists(
        self,
        entity_ids: list[str],
        *,
        targets: set[str],
        refresh: Collection[str] = (),
    ) -> dict[str, list[dict[str, Any]]]:
        """Snapshot each list we care about, skipping any we cannot see.

        A list left out of the result is *unknown* to the planner, which then
        plans nothing for it and carries its bookkeeping forward. That is what
        stops an unavailable list from reading as "somebody emptied it".

        *targets* is what is configured right now, as opposed to the lists we
        merely still hold items on: only a configured one that has gone missing
        is worth telling the user about.

        *refresh* names the lists that must give a new answer, not the one they have in
        memory (``todo_items.lists_to_refresh``). One that cannot is left out.
        """
        snapshots: dict[str, list[dict[str, Any]]] = {}
        for entity_id in entity_ids:
            state = self._hass.states.get(entity_id)
            # The two ways a list can be unreadable are not the same, and are
            # deliberately logged differently. A configured target that does not
            # exist is a misconfiguration the user has to fix, so it says so
            # once, by name. A target that merely reads unavailable belongs to an
            # integration that is temporarily down: Home Assistant already logs
            # that, the next pass picks it up by itself, and warning here would
            # fire on every restart where a cloud-backed list comes up after we
            # do.
            if state is None:
                if entity_id in targets:
                    self._warn_once(
                        f"missing:{entity_id}",
                        self._missing_list_warning,
                        entity_id,
                    )
                continue
            if state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
                self._logger.debug(self._unavailable_list_debug, entity_id)
                continue
            if entity_id in refresh and not await self._refresh(entity_id):
                self._logger.debug("To-do list %s gave no new answer", entity_id)
                continue
            try:
                response = await self._hass.services.async_call(
                    _TODO_SERVICE_DOMAIN,
                    "get_items",
                    {
                        "entity_id": entity_id,
                        "status": [STATUS_NEEDS_ACTION, STATUS_COMPLETED],
                    },
                    blocking=True,
                    return_response=True,
                )
            except Exception as err:  # someone else's integration, someone else's bugs
                self._logger.debug("Could not read to-do list %s: %s", entity_id, err)
                continue
            items = normalize_items(response, entity_id)
            if items is None:
                self._logger.debug("To-do list %s returned nothing readable", entity_id)
                continue
            snapshots[entity_id] = items
        return snapshots

    async def _refresh(self, entity_id: str) -> bool:
        """Make a list ask its server again. Returns whether it did.

        The action gives no error when the update of an entity fails: then the entity is
        unavailable, or it does not report its state again.
        """
        for _ in range(REFRESHES):
            before = self._hass.states.get(entity_id)
            # Home Assistant changes this on the same state object.
            reported = before.last_reported if before is not None else None
            try:
                async with asyncio.timeout(REFRESH_TIMEOUT):
                    await self._hass.services.async_call(
                        "homeassistant",
                        "update_entity",
                        {"entity_id": entity_id},
                        blocking=True,
                    )
            except Exception as err:  # someone else's integration, someone else's bugs
                self._logger.debug("Could not refresh %s: %s", entity_id, err)
                return False
            state = self._hass.states.get(entity_id)
            if state is None or state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
                return False
            if state.last_reported == reported:
                return False
        return True

    def _gone_lists(self, entity_ids: list[str]) -> frozenset[str]:
        """The lists in *entity_ids* that do not exist at all any more.

        No state *and* no entity registry entry: the entity was renamed, or the
        integration behind it was removed. A list that is only down, or not
        loaded yet at startup, still has its registry entry, so it is not gone.
        """
        registered = er.async_get(self._hass).entities
        return frozenset(
            entity_id
            for entity_id in entity_ids
            if self._hass.states.get(entity_id) is None and entity_id not in registered
        )

    # ── writing ──────────────────────────────────────────────────────────────
    async def _call(
        self,
        entity_id: str,
        feature: TodoListEntityFeature,
        service: str,
        data: dict[str, Any],
    ) -> bool:
        """Make one ``todo`` service call. Returns whether it landed."""
        if self._hass.states.get(entity_id) is None:
            self._logger.debug(
                "todo.%s: %s went away during the pass", service, entity_id
            )
            return False
        if self._lacks(entity_id, feature):
            self._warn_once(
                f"feature:{entity_id}:{service}",
                self._unsupported_feature_warning,
                entity_id,
                service,
            )
            return False
        try:
            await self._hass.services.async_call(
                _TODO_SERVICE_DOMAIN, service, data, blocking=True
            )
        except Exception as err:  # never break the mutation that triggered us
            self._logger.debug("todo.%s on %s failed: %s", service, entity_id, err)
            return False
        return True

    def _capabilities(self, entity_id: str) -> frozenset[str]:
        """Which optional item fields *entity_id* can actually hold.

        The planner neither writes nor diffs a field outside this set, so a list
        without due dates is never told one — otherwise every pass would "fix" the
        same item forever, because the value it wrote was dropped on arrival.
        """
        caps: set[str] = set()
        if self._supports(entity_id, TodoListEntityFeature.SET_DUE_DATE_ON_ITEM):
            caps.add(CAP_DUE_DATE)
        if self._supports(entity_id, TodoListEntityFeature.SET_DESCRIPTION_ON_ITEM):
            caps.add(CAP_DESCRIPTION)
        return frozenset(caps)

    def _supports(self, entity_id: str, feature: TodoListEntityFeature) -> bool:
        state = self._hass.states.get(entity_id)
        if state is None:
            return False
        return bool(int(state.attributes.get("supported_features") or 0) & feature)

    def _lacks(self, entity_id: str, feature: TodoListEntityFeature) -> bool:
        """Whether the list says that it has no *feature*.

        A list that went away during the pass says nothing, so this is not the
        opposite of :meth:`_supports`.
        """
        return self._hass.states.get(entity_id) is not None and not self._supports(
            entity_id, feature
        )

    def _warn_once(self, reason: str, message: str, *args: Any) -> None:
        if reason in self._warned:
            return
        self._warned.add(reason)
        self._logger.warning(message, *args)
