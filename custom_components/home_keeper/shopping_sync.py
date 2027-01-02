"""Home-Assistant-aware half of the shopping-list mirror.

Reads the configured to-do lists over ``todo.get_items``, asks the pure planner
in ``shopping.py`` what to do about it, applies the answer with
``todo.add_item`` / ``todo.update_item`` / ``todo.remove_item``, and feeds the
shopper's side of the loop — an item ticked off at the shop — back into the
store as a completion. Same split as ``problem_tasks.py`` / ``problem_sync.py``.

The parts of that both to-do syncs do identically — the re-entrancy guard and
pass budget in ``async_sync``, snapshotting lists, making a ``todo`` call that
may not be supported, warning once — live in ``TodoSyncDriver``
(``todo_sync_driver.py``), which also carries the three properties this module
owes its callers. What stays here is what is particular to mirroring buy
reminders: the lists that get them (the shopping list, and the list of each profile
that asks for them), a plan of add/tick-off/rename/remove, and a line ticked off at
the shop meaning "bought".
"""

from __future__ import annotations

import logging
import time
from typing import Any, ClassVar

from homeassistant.components.todo import TodoListEntityFeature
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.util import dt as dt_util

from . import notifier, profiles, shopping
from .const import (
    DOMAIN,
    OPTION_PROFILES,
    OPTION_SHOPPING_LINE_STYLE,
    OPTION_SHOPPING_LIST_ENTITY,
    ORIGIN_SHOPPING_LIST,
)
from .models import TaskValidationError
from .options import current_options
from .reconcile import buy_source
from .shopping import TODO_DOMAIN
from .todo_gone import NOT_ADDED
from .todo_items import REPLACES
from .todo_sync_driver import TodoSyncDriver

_LOGGER = logging.getLogger(__name__)


def own_todo_entity_ids(hass: HomeAssistant) -> list[str]:
    """Home Keeper's own to-do entities — never a valid mirror target.

    Pointing the mirror at our own list would be a feedback loop, and our list
    declares only ``UPDATE_TODO_ITEM`` so it could not accept a new item anyway.
    Resolved from the registry rather than hard-coded, so a renamed entity is
    still recognised.
    """
    registry = er.async_get(hass)
    return sorted(
        entry.entity_id
        for entry in registry.entities.values()
        if entry.domain == TODO_DOMAIN and entry.platform == DOMAIN
    )


class ShoppingListSync(TodoSyncDriver):
    """Keeps an external to-do list in step with Home Keeper's buy reminders."""

    _logger: ClassVar[logging.Logger] = _LOGGER
    _unsettled_warning: ClassVar[str] = (
        "Home Keeper's shopping-list sync did not settle in %d passes; the list "
        "may be out of step until the next change"
    )
    _failed_pass_message: ClassVar[str] = (
        "Home Keeper shopping-list sync failed; it will retry on the next change"
    )
    _missing_list_warning: ClassVar[str] = (
        "Home Keeper's shopping list %s does not exist; buy reminders are not "
        "being mirrored"
    )
    _unavailable_list_debug: ClassVar[str] = "Shopping list %s is not available yet"
    _unsupported_feature_warning: ClassVar[str] = (
        "To-do list %s does not support %s, so Home Keeper cannot keep it fully "
        "in step with its buy reminders"
    )

    # ── lifecycle ────────────────────────────────────────────────────────────
    @callback
    def async_start_listeners(self) -> None:
        """Watch the configured list so a tick-off at the shop reaches the store.

        Subscriptions go through ``entry.async_on_unload``, so unload/reload tears
        them down. An options save that changes the target moves the watch through
        ``async_apply_options``, with no reload (#467).
        """
        self._entry.async_on_unload(self._async_stop)
        self._entry.async_on_unload(self._unwatch_lists)
        self._entry.async_on_unload(self._take_back_questions)
        self._rewatch_lists()

    def _other_tracked(self) -> dict[str, dict[str, Any]]:
        return self._coordinator.store.get_todo_list_items()

    def _watched_lists(self) -> list[str]:
        return [owner.entity_id for owner in self._buy_lists([])]

    @callback
    def _rewatch_lists(self) -> None:
        self._watch_lists(async_track_state_change_event)

    @callback
    def async_schedule_sweep(self) -> None:
        """Ask for a full pass off the coordinator's periodic tick.

        A list whose outstanding count happens to land back where it started —
        one item ticked off while another was added — produces no state change at
        all, so the listener alone can miss a tick-off. With nothing on a list, the
        pass reads no list: it only looks for a reminder that a profile selects now,
        after a snooze or a new label. That look waits until Home Assistant has started,
        because a list that is not set up yet reads as missing.
        """
        if self._stopped:
            return
        tracked = bool(self._coordinator.store.get_shopping_items())
        if tracked or (self._started and self._watched_lists()):
            self._hass.async_create_task(self.async_sync(force=tracked))

    # ── the pass ─────────────────────────────────────────────────────────────
    async def _sync_once(self, *, force: bool) -> bool:
        """One plan-and-apply pass. Returns True when another pass is warranted."""
        if self._stopped:
            return False
        store = self._coordinator.store
        tracked = store.get_shopping_items()
        tasks = {
            task_id: task
            for task_id, task in store.get_tasks().items()
            if buy_source(task) is not None
        }
        lists = self._buy_lists(list(tasks.values()))
        desired = shopping.wanted_lines(
            lists,
            tasks,
            store.get_assets(),
            tracked=tracked,
            lang=self._hass.config.language,
        )
        targets = {owner.entity_id for owner in lists}
        if not force and not shopping.needs_pass(
            tracked=tracked,
            desired=desired,
            capabilities={eid: self._capabilities(eid) for eid in targets},
        ):
            return False

        to_read = shopping.lists_to_read(tracked, targets=targets)
        uptime = time.monotonic()
        reading = await self._read_for_plan(
            tracked, to_read, targets=targets, uptime=uptime
        )
        if self._stopped:
            return False
        items_by_entity = reading.items_by_entity
        plan = shopping.plan_sync(
            tracked=tracked,
            desired=desired,
            items_by_entity=items_by_entity,
            capabilities={eid: self._capabilities(eid) for eid in items_by_entity},
            now=dt_util.now(),
            uptime=uptime,
            absent=self._absent,
            gone=self._gone_lists(to_read) - targets,
            shown=self._shown,
            read=self._read,
            keeps_completed=reading.keeps_completed,
            answers=reading.answers,
            others=reading.others,
        )
        self._absent, self._shown = plan.absent, plan.shown
        self._read = plan.read
        settled = await self._apply(plan, before=tracked)
        if self._stopped:
            return False
        completed = await self._complete_reminders(plan)
        # Persist before settling: the reconcile below re-enters this class, and
        # what it finds should be what this pass concluded.
        await store.async_set_shopping_items(settled, reading.lists())
        if self._stopped:
            return bool(completed)
        self._ask_user(settled, plan.ask, plan.left)
        if not completed:
            return shopping.lines_to_move(plan, settled)
        if shopping.other_lines_to_tick(settled, bought=completed):
            await self._sync_once(force=True)
        # Completing a buy reminder restocks the part, which normally lifts it
        # back above its threshold — the reconciler then retires the reminder, and
        # the next pass tidies whatever that leaves on the list.
        await self._coordinator.async_settle_buy_tasks()
        return True

    async def _complete_reminders(self, plan: shopping.SyncPlan) -> set[str]:
        """Complete the reminders whose items were ticked off at the shop.

        Returns their task ids. As in the profile sync, a reminder that refuses the
        completion keeps no entry, so the next pass puts a fresh open line on the list.
        """
        store = self._coordinator.store
        completed: set[str] = set()
        for op in plan.complete:
            if not shopping.still_to_buy(op, tasks=store.get_tasks(), bought=completed):
                continue
            try:
                await store.complete_task(
                    op.task_id, completed_at=op.at, origin=ORIGIN_SHOPPING_LIST
                )
            except (KeyError, TaskValidationError) as err:
                self._warn_once(
                    f"complete:{op.task_id}",
                    "Home Keeper could not complete buy reminder %s from the "
                    "shopping list: %s",
                    op.task_id,
                    err,
                )
            else:
                completed.add(op.task_id)
        return completed

    # ── reading ──────────────────────────────────────────────────────────────
    def _buy_lists(self, tasks: list[dict[str, Any]]) -> list[shopping.BuyList]:
        """The lists that get buy reminders: the shopping list, then the profiles.

        *tasks* are the buy reminders. Each profile selects from them with its filter,
        on the effective labels and area, as each other reader of a profile does.
        """
        opts = current_options(self._entry)
        owners = [p for p in opts[OPTION_PROFILES] if profiles.syncs_buy_tasks(p)]
        enriched = notifier.effective_filter_tasks(self._hass, tasks) if owners else []
        now = dt_util.now()
        lists = shopping.buy_lists(
            shopping.BuyList(
                entity_id=shopping.normalize_target(opts[OPTION_SHOPPING_LIST_ENTITY]),
                style=shopping.normalize_line_style(opts[OPTION_SHOPPING_LINE_STYLE]),
            ),
            owners,
            selects=lambda profile: frozenset(
                str(task["id"])
                for task in enriched
                if profiles.matches_filter(task, profile["filter"], now=now)
            ),
        )
        ours = own_todo_entity_ids(self._hass)
        usable = []
        for owner in lists:
            if owner.entity_id in ours:
                self._warn_once(
                    f"own:{owner.entity_id}",
                    "Home Keeper cannot mirror buy reminders onto its own to-do list "
                    "(%s); pick a different list in Settings",
                    owner.entity_id,
                )
            elif owner.entity_id:
                usable.append(owner)
        return usable

    # ── writing ──────────────────────────────────────────────────────────────
    async def _apply(
        self, plan: shopping.SyncPlan, *, before: dict[str, dict[str, Any]]
    ) -> dict[str, dict[str, Any]]:
        """Run the plan and return the bookkeeping that actually holds.

        *before* is what was tracked going in: an operation that fails restores
        its entry from there, so the next pass retries rather than forgetting. A
        line that moves does not wait for an old list that cannot remove a line.
        """
        settled = {key: dict(entry) for key, entry in plan.tracked.items()}
        for remove in plan.remove:
            ok = await self._call(
                remove.entity_id,
                TodoListEntityFeature.DELETE_TODO_ITEM,
                "remove_item",
                {"entity_id": remove.entity_id, "item": [remove.item]},
            )
            retry = not remove.moved or not self._lacks(
                remove.entity_id, TodoListEntityFeature.DELETE_TODO_ITEM
            )
            if not ok and retry and remove.key in before:
                settled[remove.key] = dict(before[remove.key])
        for update in plan.update:
            data: dict[str, Any] = {
                "entity_id": update.entity_id,
                "item": update.item,
            }
            if update.status is not None:
                data["status"] = update.status
            if update.rename is not None:
                data["rename"] = update.rename
            if update.description is not None:
                data["description"] = update.description
            ok = await self._call(
                update.entity_id,
                TodoListEntityFeature.UPDATE_TODO_ITEM,
                "update_item",
                data,
            )
            if not ok and update.key in before:
                # The line stands for the reminder of now, also with its old text.
                planned = settled.get(update.key, before[update.key])
                settled[update.key] = {
                    **before[update.key],
                    "task_id": planned.get("task_id"),
                }
        for add in plan.add:
            ok = await self._call(
                add.entity_id,
                TodoListEntityFeature.CREATE_TODO_ITEM,
                "add_item",
                self._add_payload(add),
            )
            if not ok:
                entry = settled.pop(add.key, None)
                if entry and entry.get(REPLACES):
                    settled[add.key] = {**entry, NOT_ADDED: True}
        return settled

    @staticmethod
    def _add_payload(add: shopping.AddOp) -> dict[str, Any]:
        payload: dict[str, Any] = {"entity_id": add.entity_id, "item": add.summary}
        if add.description is not None:
            payload["description"] = add.description
        return payload
