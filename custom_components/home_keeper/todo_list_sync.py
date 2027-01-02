"""Home-Assistant-aware half of the to-do list sync.

Reads every configured to-do list over ``todo.get_items``, asks the pure planner in
``todo_list.py`` what each sync wants done about it, applies the answer with
``todo.add_item`` / ``todo.update_item`` / ``todo.remove_item``, and feeds the
household's side of the loop — a chore ticked off on somebody's phone — back into
the store as a completion. Same split as ``shopping.py`` / ``shopping_sync.py``,
and the same HA-facing driver base: ``TodoSyncDriver``
(``todo_sync_driver.py``) carries the re-entrancy guard and pass budget, the
defensive list snapshotting, the capability-checked ``todo`` calls and the
warn-once ledger, along with the three properties both syncs owe their callers.
What stays here is what is particular to syncing profile-filtered chores: many
targets rather than one, task events feeding the pass, due dates and
descriptions on the items, an inbound tick meaning a task is done, and an inbound
date change moving the task (#398).

Where the two syncs diverge is what a *vanished* item means: the shopping-list sync
leaves a deleted line deleted, while a to-do list sync may read it as "done" so that
providers which drop completed items (Todoist) can still tick a chore off. That
divergence lives entirely in the planner — see ``todo_list.py`` — and this
driver only supplies the inputs it needs.
"""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Iterable
from datetime import datetime
from typing import TYPE_CHECKING, Any, ClassVar

from homeassistant.components.todo import TodoListEntityFeature
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.util import dt as dt_util

from . import notifier, profiles, todo_list
from .const import (
    DOMAIN,
    EVENT_TASK_COMPLETED,
    EVENT_TASK_CREATED,
    EVENT_TASK_DELETED,
    EVENT_TASK_SKIPPED,
    EVENT_TASK_SNOOZED,
    EVENT_TASK_TRIGGERED,
    EVENT_TASK_UNCOMPLETED,
    EVENT_TASK_UPDATED,
    OPTION_PROFILES,
    ORIGIN_TODO_SYNC,
)
from .models import TaskValidationError
from .options import current_options
from .shopping_sync import own_todo_entity_ids
from .todo_items import REPLACES, completed_shown, lines_gone, lists_to_refresh
from .todo_sync_driver import TodoSyncDriver

if TYPE_CHECKING:
    from .coordinator import HomeKeeperCoordinator

_LOGGER = logging.getLogger(__name__)

# The translation key of the repair issue about a list whose lines are all gone.
ISSUE_TASKS_GONE = "todo_list_tasks_gone"


def gone_issue_id(entity_id: str) -> str:
    """The id of the repair issue about 1 list."""
    return f"{ISSUE_TASKS_GONE}_{entity_id}"


def _plain(text: str) -> str:
    """*text* as 1 line of Markdown that shows as it is."""
    return re.sub(r"([\\`*_\[\]<>~#|])", r"\\\1", " ".join(text.split()))


# Every store mutation that can change which tasks a profile surfaces, or what a
# synced item should say. A pass off one of these is *not* forced — ``needs_pass``
# decides whether any list is worth reading — so the churn from tasks no sync
# wants costs nothing, and our own inbound completion echoing back through here
# settles for free.
_TASK_EVENTS = (
    EVENT_TASK_CREATED,
    EVENT_TASK_UPDATED,
    EVENT_TASK_DELETED,
    EVENT_TASK_COMPLETED,
    EVENT_TASK_UNCOMPLETED,
    EVENT_TASK_SNOOZED,
    EVENT_TASK_SKIPPED,
    EVENT_TASK_TRIGGERED,
)


class TodoListSync(TodoSyncDriver):
    """Keeps external to-do lists in step with the tasks each profile surfaces."""

    _logger: ClassVar[logging.Logger] = _LOGGER
    _unsettled_warning: ClassVar[str] = (
        "Home Keeper's to-do list sync did not settle in %d passes; the synced "
        "lists may be out of step until the next change"
    )
    _failed_pass_message: ClassVar[str] = (
        "Home Keeper to-do list sync failed; it will retry on the next change"
    )
    _missing_list_warning: ClassVar[str] = (
        "Home Keeper's synced to-do list %s does not exist; its tasks are not "
        "being kept in step"
    )
    _unavailable_list_debug: ClassVar[str] = "To-do list %s is not available yet"
    _unsupported_feature_warning: ClassVar[str] = (
        "To-do list %s does not support %s, so Home Keeper cannot keep it fully "
        "in step with the tasks synced onto it"
    )

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        coordinator: HomeKeeperCoordinator,
    ) -> None:
        super().__init__(hass, entry, coordinator)
        # What the next plan needs of the last one (``todo_list.TodoListPlan``), and
        # since when each completed line shows (``todo_items.completed_shown``).
        self._shown: dict[str, set[str]] = {}
        self._read: dict[str, set[str]] = {}
        self._completed: dict[tuple[str, str], float] = {}
        # The bookkeeping keys that the user has a question about, the keys in the open
        # issue of each list, and the answer for each key until the next pass.
        self._ask: set[str] = set()
        self._issues: dict[str, set[str]] = {}
        self._answers: dict[str, bool] = {}

    # ── lifecycle ────────────────────────────────────────────────────────────
    @callback
    def async_start_listeners(self) -> None:
        """Watch the synced lists, and the task changes that feed them.

        Subscriptions go through ``entry.async_on_unload``, so unload/reload tears
        them down. An options save that changes which lists are synced moves the
        watch through ``async_apply_options``, with no reload (#467).
        """
        self._entry.async_on_unload(self._async_stop)
        self._entry.async_on_unload(self._unwatch_lists)
        self._entry.async_on_unload(self._take_back_questions)
        self._rewatch_lists()
        for event_name in _TASK_EVENTS:
            self._entry.async_on_unload(
                self._hass.bus.async_listen(event_name, self._handle_task_event)
            )

    def _watched_lists(self) -> list[str]:
        return [
            str(profile["sync"]["entity_id"])
            for profile in profiles.synced_profiles(self._configured_syncs())
        ]

    @callback
    def _rewatch_lists(self) -> None:
        self._watch_lists(async_track_state_change_event)

    @callback
    def _handle_task_event(self, event: Event[Any]) -> None:
        # Unforced: ``needs_pass`` gates the read, so a completion on a task no
        # sync wants costs nothing. Our own inbound completions echo back through
        # here as well, and settle for free.
        if not self._has_work():
            return
        self._hass.async_create_task(self.async_sync())

    def _has_work(self) -> bool:
        """Whether a pass can do work now.

        Before Home Assistant has started, the initial pass is still to come, and
        a list of another integration can read as missing (B10-8). With no sync
        configured and no item tracked, a pass has nothing to do, so a burst of
        task events costs no pass each (X08-3).
        """
        if self._stopped or not self._started:
            return False
        configured = profiles.synced_profiles(self._configured_syncs())
        return bool(configured or self._coordinator.store.get_todo_list_items())

    @callback
    def async_schedule_sweep(self) -> None:
        """Ask for a full pass off the coordinator's periodic tick.

        Two things only this notices. A list whose outstanding count happens to
        land back where it started — one item ticked off while another was added —
        produces no state change at all, so the listener alone can miss a tick-off.
        And a task *falling due* is not a store mutation, so no task event fires
        for it: the periodic pass is what puts a newly-overdue chore on the list.
        Costs nothing until something is configured or synced.

        A third thing rests on this now, and on it being **unconditional**: an add
        we could not confirm is held rather than repeated
        (``todo_list.UNCONFIRMED_GRACE``), and nothing about that grace expiring
        is a store mutation or a list state change either. This pass is the only
        thing that comes back to look, so gating it on ``needs_pass`` — which
        answers False for a held entry, correctly, since a pending write is not
        drift — would turn every such hold into a permanent one. The early-out
        below is deliberately about having *nothing tracked at all*, which a held
        entry is not.
        """
        if not self._has_work():
            return
        self._hass.async_create_task(self.async_sync(force=True))

    # ── the pass ─────────────────────────────────────────────────────────────
    async def _sync_once(self, *, force: bool) -> bool:
        """One plan-and-apply pass. Returns True when another pass is warranted."""
        if self._stopped:
            return False
        store = self._coordinator.store
        tracked = store.get_todo_list_items()
        synced = self._resolve_syncs()
        # Tasks are enriched with their **effective** labels/area — the ones they
        # inherit from a device or an area — by the same helper the notifier uses,
        # so a profile picks the same tasks for a synced list as it does for a
        # notification, the admin list and the card.
        enriched = notifier.effective_filter_tasks(
            self._hass, list(store.get_tasks().values())
        )
        # One instant for the whole pass: what a profile surfaces and how long an
        # unconfirmed add has been waiting are two readings of the same "now", and
        # taking the clock twice would let them disagree across the reads between.
        now = dt_util.now()
        desired = todo_list.desired_by_sync(synced, enriched, now=now)
        if not force and not todo_list.needs_pass(
            tracked=tracked, desired=desired, synced=synced
        ):
            return False

        targets = {
            str(profile["sync"]["entity_id"])
            for profile in profiles.synced_profiles(synced)
        }
        to_read = todo_list.lists_to_read(tracked, synced)
        # A list that the user has a question about is not asked again and again.
        unasked = {key: entry for key, entry in tracked.items() if key not in self._ask}
        # Before the reads: the plan must not end a hold that this asked no list about.
        uptime = time.monotonic()
        # Before it does what the user said, it looks 1 last time. An answer that comes
        # during the reads waits for the next pass, which does that.
        answers = dict(self._answers)
        items_by_entity = await self._read_lists(
            to_read,
            targets=targets,
            refresh=lists_to_refresh(unasked, absent=self._absent, uptime=uptime)
            | {tracked[key]["entity_id"] for key in answers if key in tracked},
        )
        if self._stopped:
            return False
        capabilities = {
            entity_id: self._capabilities(entity_id) for entity_id in items_by_entity
        }
        self._completed, keeps = completed_shown(
            items_by_entity, since=self._completed, uptime=uptime
        )
        lists = {k: v for k, v in store.get_todo_lists().items() if k in to_read}
        lists |= {entity_id: {"shows_completed": True} for entity_id in sorted(keeps)}
        # An answer about a list that cannot be read waits for it.
        for key, tracked_entry in tracked.items():
            if tracked_entry["entity_id"] not in items_by_entity:
                answers.pop(key, None)
        for key in answers:
            del self._answers[key]
        plan = todo_list.plan_sync(
            synced=synced,
            tracked=tracked,
            desired=desired,
            items_by_entity=items_by_entity,
            capabilities=capabilities,
            now=now,
            uptime=uptime,
            absent=self._absent,
            gone=self._gone_lists(to_read),
            shown=self._shown,
            read=self._read,
            keeps_completed=[k for k, v in lists.items() if v.get("shows_completed")],
            answers=answers,
            also_gone=lines_gone(store.get_shopping_items(), items_by_entity),
        )
        self._absent, self._shown = plan.absent, plan.shown
        self._read = plan.read
        settled = await self._apply(plan, before=tracked)
        if self._stopped:
            return False
        completed = await self._complete_tasks(plan)
        rescheduled = await self._reschedule_tasks(plan, now=now)
        # Persist before settling: the settle below reconciles and refreshes, and
        # everything that wakes off it — the task events it fires, the sweep on the
        # refresh — re-enters this class. What they find should be what this pass
        # concluded, not what the one before it did.
        await store.async_set_todo_list_items(settled, lists)
        if self._stopped:
            return completed
        self._ask = {
            key
            for key, entry in settled.items()
            if todo_list.GONE_AT in entry and key in (plan.ask | self._ask) - plan.left
        }
        self._ask_user(settled)
        if not completed:
            if rescheduled:
                # A snooze moves only next_due, so a refresh is enough — the same
                # as the snooze_task service.
                await self._coordinator.async_request_refresh()
            return False
        # An inbound completion has to behave like every other completion surface —
        # consumables spent, buy reminders reconciled, entities refreshed — so it
        # goes through the same single decision point rather than a bare refresh.
        await self._coordinator.async_settle_buy_tasks()
        return True

    # ── the question ─────────────────────────────────────────────────────────
    @callback
    def _ask_user(self, tracked: dict[str, dict[str, Any]]) -> None:
        """Ask about each list whose lines are all gone, and take back old questions.

        1 repair issue for each list. It is not stored: after a restart, the marks in
        the bookkeeping bring it back when a new answer of the list shows the same.

        A user can ignore the issue, and then the tasks have no answer. Home Assistant
        hides an ignored issue until it is deleted, so a new task in the question makes
        the issue again. Else check-offs would wait for an answer that nobody can give.
        """
        gone: dict[str, set[str]] = {}
        for key in self._ask - self._answers.keys():
            gone.setdefault(tracked[key]["entity_id"], set()).add(key)
        for entity_id in self._issues.keys() - gone.keys():
            ir.async_delete_issue(self._hass, DOMAIN, gone_issue_id(entity_id))
        for entity_id, keys in gone.items():
            if keys - self._issues.get(entity_id, set()):
                ir.async_delete_issue(self._hass, DOMAIN, gone_issue_id(entity_id))
            names = {str(tracked[key]["summary"]) for key in keys}
            state = self._hass.states.get(entity_id)
            ir.async_create_issue(
                self._hass,
                DOMAIN,
                gone_issue_id(entity_id),
                data={"entity_id": entity_id},
                is_fixable=True,
                severity=ir.IssueSeverity.WARNING,
                translation_key=ISSUE_TASKS_GONE,
                translation_placeholders={
                    "list": state.name if state is not None else entity_id,
                    "tasks": "\n".join(f"- {_plain(name)}" for name in sorted(names)),
                },
            )
        self._issues = gone

    @callback
    def async_asked(self, entity_id: str) -> frozenset[str]:
        """The tasks in the question about a list now, for ``async_answer``."""
        return frozenset(self._issues.get(entity_id, ()))

    async def async_answer(self, keys: Iterable[str], *, completed: bool) -> None:
        """Do what the user said about the tasks that the question showed them.

        Only for the lines that are still gone in a new answer of the list. A task that
        went while the question was on the screen gets its own question.
        """
        self._answers |= dict.fromkeys(keys, completed)
        await self.async_sync(force=True)

    @callback
    def _take_back_questions(self) -> None:
        self._ask = set()
        self._ask_user({})

    async def _complete_tasks(self, plan: todo_list.TodoListPlan) -> bool:
        """Complete the tasks whose items the household ticked off.

        Nothing is restored to the bookkeeping here, and both failure paths mean
        it. A task deleted between plan and apply is gone, and the item somebody
        ticked off is their record of it now. A task that *refuses* remote
        completion — ``require_tag_scan``, by design — must not be quietly re-bound
        to a line already ticked off either: leaving the entry dropped puts a fresh
        open item back on the list next pass, which is honest feedback that the
        tick did not take.
        """
        store = self._coordinator.store
        completed = False
        for op in plan.complete:
            try:
                await store.complete_task(
                    op.task_id, completed_at=op.at, origin=ORIGIN_TODO_SYNC
                )
            except KeyError:
                # Deleted while the pass was in flight; its item is somebody else's
                # record now and there is nothing left to sync.
                _LOGGER.debug(
                    "Task %s was gone before the to-do list tick reached it",
                    op.task_id,
                )
            except TaskValidationError as err:
                self._warn_once(
                    f"complete:{op.task_id}",
                    "Home Keeper could not complete task %s from a to-do list (%s), "
                    "so the tick did not take and the task will reappear on the list",
                    op.task_id,
                    err,
                )
            else:
                completed = True
        return completed

    async def _reschedule_tasks(
        self, plan: todo_list.TodoListPlan, *, now: datetime
    ) -> bool:
        """Move the tasks whose items the household gave a new date.

        The move is a snooze: only ``next_due`` changes, so the schedule, the
        history and a problem sensor's claim on the task all stay as they were.
        A task that is gone or will not move keeps the new date in the
        bookkeeping all the same, so the next pass writes the task's own date
        back onto the item rather than trying again.
        """
        store = self._coordinator.store
        rescheduled = False
        for op in plan.reschedule:
            task = store.get_tasks().get(op.task_id)
            if task is None or not task.get("next_due"):
                continue
            until = todo_list.reschedule_until(str(task["next_due"]), op.due, now=now)
            try:
                await store.snooze_task(op.task_id, until, origin=ORIGIN_TODO_SYNC)
            except (KeyError, TaskValidationError) as err:
                self._warn_once(
                    f"reschedule:{op.task_id}",
                    "Home Keeper could not move task %s to %s from a to-do list "
                    "(%s), so the item gets the task's own date back",
                    op.task_id,
                    op.due,
                    err,
                )
            else:
                rescheduled = True
        return rescheduled

    # ── reading ──────────────────────────────────────────────────────────────
    def _configured_syncs(self) -> list[dict[str, Any]]:
        """The stored profiles, normalized — a sync is a profile's ``sync`` block.

        A profile whose ``sync.entity_id`` is ``""`` has its sync switched off, and
        stays in the list: the planner has to see it to take back off whatever it
        put on a list before.
        """
        return profiles.normalize_profiles(
            current_options(self._entry).get(OPTION_PROFILES, [])
        )

    def _resolve_syncs(self) -> list[dict[str, Any]]:
        """The configured profiles, with any pointed at our own list switched off.

        Syncing Home Keeper's tasks onto Home Keeper's own to-do list is a
        feedback loop, and that list declares only ``UPDATE_TODO_ITEM`` so it could
        not accept the items anyway. Blanking the target rather than dropping the
        profile keeps the planner's own rule intact: a sync the user turned off
        clears what it wrote, so anything already on that list still comes back off
        it.
        """
        ours = set(own_todo_entity_ids(self._hass))
        resolved: list[dict[str, Any]] = []
        for profile in self._configured_syncs():
            entity_id = str(profile["sync"]["entity_id"])
            if entity_id and entity_id in ours:
                self._warn_once(
                    f"own:{entity_id}",
                    "Home Keeper cannot sync its tasks onto its own to-do list "
                    "(%s); pick a different list in Settings",
                    entity_id,
                )
                profile = {**profile, "sync": {**profile["sync"], "entity_id": ""}}
            resolved.append(profile)
        return resolved

    # ── writing ──────────────────────────────────────────────────────────────
    async def _apply(
        self, plan: todo_list.TodoListPlan, *, before: dict[str, dict[str, Any]]
    ) -> dict[str, dict[str, Any]]:
        """Run the plan and return the bookkeeping that actually holds.

        *before* is what was tracked going in: an operation that fails restores its
        entry from there, so the next pass retries rather than forgetting. The add
        with the same key waits for that retry. Otherwise the old line and the new
        one are both open, and 1 entry cannot point at 2 lines. A list that does not
        support the call at all gets no retry, so the add does not wait for it.
        """
        settled = {key: dict(entry) for key, entry in plan.tracked.items()}
        failed: set[str] = set()
        added = {add.key for add in plan.add}

        def retry(key: str, entity_id: str, feature: TodoListEntityFeature) -> None:
            if key in before and (
                key not in added or not self._lacks(entity_id, feature)
            ):
                settled[key] = dict(before[key])
                failed.add(key)

        for remove in plan.remove:
            ok = await self._call(
                remove.entity_id,
                TodoListEntityFeature.DELETE_TODO_ITEM,
                "remove_item",
                {"entity_id": remove.entity_id, "item": [remove.item]},
            )
            if not ok:
                retry(
                    remove.key, remove.entity_id, TodoListEntityFeature.DELETE_TODO_ITEM
                )
        for update in plan.update:
            data: dict[str, Any] = {
                "entity_id": update.entity_id,
                "item": update.item,
            }
            # Each field is present only when the planner asked for it, and the
            # optional two are already capability-gated there — so there is nothing
            # left to strip here.
            if update.status is not None:
                data["status"] = update.status
            if update.rename is not None:
                data["rename"] = update.rename
            if update.due is not None:
                # "" is a task with no date. ``None`` clears the date of the item.
                data["due_date"] = update.due or None
            if update.description is not None:
                data["description"] = update.description
            ok = await self._call(
                update.entity_id,
                TodoListEntityFeature.UPDATE_TODO_ITEM,
                "update_item",
                data,
            )
            if not ok:
                retry(
                    update.key, update.entity_id, TodoListEntityFeature.UPDATE_TODO_ITEM
                )
        for add in plan.add:
            if add.key in failed:
                continue
            payload: dict[str, Any] = {"entity_id": add.entity_id, "item": add.summary}
            if add.due is not None:
                payload["due_date"] = add.due
            if add.description is not None:
                payload["description"] = add.description
            ok = await self._call(
                add.entity_id,
                TodoListEntityFeature.CREATE_TODO_ITEM,
                "add_item",
                payload,
            )
            if not ok:
                entry = settled.pop(add.key, None)
                if entry and entry.get(REPLACES):
                    settled[add.key] = {**entry, todo_list.NOT_ADDED: True}
        return settled
