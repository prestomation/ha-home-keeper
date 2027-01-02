"""Stateful model test of the stock events and the buy reminders.

The rule: a part fires 1 event for each crossing, whatever changed the stock. The
model works out the level of the part before and after each step on its own, and it
compares the crossing with the events of the real store.

It also works out the state of the buy reminder after each step: if it is enabled, if it
is due, and the stock status of its part. The panel makes the section from these 3
values (``isLateWork`` in ``utils.ts``), and ``late-work-surfaces.test.js`` tests that.
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta
from typing import Any

import hk_assets as assets_model
import hk_recurrence as recurrence
import pytest
from hypothesis import settings
from hypothesis import strategies as st
from hypothesis.stateful import (
    RuleBasedStateMachine,
    invariant,
    precondition,
    rule,
)
from test_store_consumable import NOW, _FakeHass, _FakeStore, _run, _task, store_mod

LOW = "home_keeper_part_low_stock"
OUT = "home_keeper_part_out_of_stock"
RESTOCKED = "home_keeper_part_restocked"
STOCK_EVENTS = {LOW, OUT, RESTOCKED}

_COUNTS = st.integers(min_value=0, max_value=6)


def _level(part: dict | None) -> str:
    if part is None:
        return "gone"
    if part["stock"] == 0:
        return "out"
    return "low" if part["stock"] <= part["reorder_at"] else "ok"


#: The event for each change of the level. Out to low has none: nothing got worse.
EXPECTED = {
    ("ok", "low"): LOW,
    ("ok", "out"): OUT,
    ("low", "out"): OUT,
    ("low", "ok"): RESTOCKED,
    ("out", "ok"): RESTOCKED,
}


def _due(task: dict) -> str:
    """Where the due date of a stored reminder is."""
    if task["next_due"] is None:
        return "none"
    return "past" if recurrence.is_overdue(task, now=NOW) else "later"


INK = {"name": "Ink", "stock": 4, "reorder_at": 2, "create_buy_task": True}


class _Home:
    """One appliance with one part, a task that uses it, and the real store."""

    def __init__(self) -> None:
        self.hass = _FakeHass()
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(store_mod, "Store", _FakeStore)
            self.store = store_mod.HomeKeeperStore(self.hass)
        self.task_id = _task(self.store)["id"]
        self.add_asset()

    def add_asset(self) -> None:
        """A new appliance with 1 full part, which the task uses."""
        asset = assets_model.build_asset({"name": "Printer", "parts": [INK]}, now=NOW)
        self.asset_id = asset["id"]
        self.store._assets[self.asset_id] = asset
        self.link()

    def link(self) -> None:
        self.part_id = self.part["id"]
        _run(self.store.set_task_consumable(self.task_id, self.asset_id, self.part_id))

    @property
    def part(self) -> dict | None:
        """The part, or None when it or its appliance is deleted."""
        parts = self.store._assets.get(self.asset_id, {}).get("parts")
        return parts[0] if parts else None

    def edit(self, **fields: Any) -> None:
        """Save the appliance form: the whole part list, with *fields* changed."""
        self.do(
            self.store.update_asset(self.asset_id, {"parts": [{**self.part, **fields}]})
        )

    def adjust(self, delta: float) -> None:
        self.do(self.store.adjust_part_stock(self.asset_id, self.part_id, delta))

    def do(self, change: Any) -> None:
        """Run 1 change, check its events, then settle the buy reminder."""
        before = _level(self.part)
        fired = len(self.hass.bus.fired)
        _run(change)
        new = [name for name, _data in self.hass.bus.fired[fired:]]
        expected = EXPECTED.get((before, _level(self.part)))
        assert [n for n in new if n in STOCK_EVENTS] == ([expected] if expected else [])
        _run(self.store.reconcile_buy_tasks())

    def tick(self) -> datetime:
        """A new completion needs a new time."""
        self.count = getattr(self, "count", 0) + 1
        return NOW.replace(microsecond=self.count)

    def complete(self, task_id: str) -> None:
        self.do(self.store.complete_task(task_id, self.tick()))

    @property
    def reminders(self) -> list[dict]:
        return [
            t for t in self.store._tasks.values() if (t.get("source") or {}).get("buy")
        ]

    @property
    def open_reminders(self) -> list[dict]:
        return [t for t in self.reminders if t["next_due"]]


with_part = precondition(lambda self: self.home.part is not None)
with_open_reminder = precondition(lambda self: self.home.open_reminders)


class StockEvents(RuleBasedStateMachine):
    def __init__(self) -> None:
        super().__init__()
        self.home = _Home()
        #: What the user did to the reminder with this id. A new reminder starts clean.
        self.reminder_id: str | None = None
        self.snoozed = self.disabled = self.bought = False

    def _sync(self) -> None:
        """Forget what the user did to a reminder that is gone."""
        found = [t["id"] for t in self.home.reminders]
        current = found[0] if found else None
        if current != self.reminder_id:
            self.reminder_id = current
            self.snoozed = self.disabled = self.bought = False

    @with_part
    @rule(stock=_COUNTS)
    def form_stock(self, stock):
        self.home.edit(stock=stock)

    @with_part
    @rule(reorder_at=_COUNTS)
    def form_reorder_at(self, reorder_at):
        self.home.edit(reorder_at=reorder_at)

    @with_part
    @rule(stock=_COUNTS, reorder_at=_COUNTS)
    def form_both(self, stock, reorder_at):
        self.home.edit(stock=stock, reorder_at=reorder_at)

    @with_part
    @rule(wanted=st.booleans())
    def form_create_buy_task(self, wanted):
        self.home.edit(create_buy_task=wanted)

    @with_part
    @rule(delta=st.integers(min_value=-3, max_value=3))
    def adjust(self, delta):
        self.home.adjust(delta)

    @with_part
    @rule()
    def delete_part(self):
        store = self.home.store
        self.home.do(store.update_asset(self.home.asset_id, {"parts": []}))
        assert self.home.part is None

    @with_part
    @rule()
    def delete_appliance(self):
        # The delete itself drops the reminder. It does not wait for the next settle.
        _run(self.home.store.delete_asset(self.home.asset_id))
        assert self.home.part is None
        assert self.home.reminders == []

    @precondition(lambda self: self.home.part is None)
    @rule()
    def add_part_again(self):
        store, asset_id = self.home.store, self.home.asset_id
        if asset_id in store._assets:
            _run(store.update_asset(asset_id, {"parts": [INK]}))
            self.home.link()
        else:
            self.home.add_asset()

    @with_open_reminder
    @rule()
    def snooze(self):
        (task,) = self.home.open_reminders
        until = NOW + timedelta(days=1)
        self.home.do(self.home.store.snooze_task(task["id"], until))
        self._sync()
        self.snoozed = True

    @with_open_reminder
    @rule(enabled=st.booleans())
    def switch_reminder(self, enabled):
        (task,) = self.home.open_reminders
        self.home.do(self.home.store.update_task(task["id"], {"enabled": enabled}))
        self._sync()
        self.disabled = not enabled

    @rule()
    def done(self):
        self.home.complete(self.home.task_id)

    @rule(data=st.data())
    def undo(self, data):
        entries = self.home.store._tasks[self.home.task_id]["completions"]
        if entries:
            ts = data.draw(st.sampled_from(entries))["ts"]
            self.home.do(self.home.store.delete_completion(self.home.task_id, ts))

    @rule()
    def buy_and_maybe_use_more(self):
        for task in self.home.open_reminders:
            self.home.complete(task["id"])
            assert self.home.open_reminders == []
            self._sync()
            self.bought = bool(self.home.reminders)
            self.snoozed = False
        if self.home.reminders and self.home.part["stock"] > 0:
            self.home.adjust(-1)
            assert len(self.home.open_reminders) == 1

    @rule()
    def undo_buy(self):
        for task in self.home.reminders:
            if task["completions"]:
                ts = task["completions"][-1]["ts"]
                self.home.do(self.home.store.delete_completion(task["id"], ts))
                assert len(self.home.open_reminders) == 1
                self._sync()
                self.bought = False

    def expected_reminders(self) -> list[tuple[bool, str, str]]:
        """Enabled, due date and stock status, from the stock and the user's steps."""
        part = self.home.part
        level = _level(part)
        if level in ("gone", "ok") or not part["create_buy_task"]:
            return []
        due = "none" if self.bought else "later" if self.snoozed else "past"
        return [(not self.disabled, due, level)]

    @invariant()
    def the_reminder_has_the_state_that_the_section_needs(self):
        self._sync()
        part = self.home.part
        found = [
            (t["enabled"], _due(t), assets_model.part_stock_status(part))
            for t in self.home.reminders
        ]
        assert found == self.expected_reminders()


StockEvents.TestCase.settings = settings(
    # Fixed in CI. `HK_STATEFUL_EXAMPLES` lets a developer search longer by hand.
    max_examples=int(os.environ.get("HK_STATEFUL_EXAMPLES", "300")),
    stateful_step_count=15,
    deadline=None,
    # `HK_STATEFUL_SEARCH=1` draws new sequences on each run for a long search.
    derandomize=not os.environ.get("HK_STATEFUL_SEARCH"),
    database=None,
)
TestStockEvents = StockEvents.TestCase


@pytest.fixture
def home():
    return _Home()


def _stock_events(home: _Home) -> list[str]:
    return [name for name, _data in home.hass.bus.fired if name in STOCK_EVENTS]


def test_a_form_edit_to_low_fires_the_event_with_the_new_count(home):
    home.edit(stock=1)
    assert _stock_events(home) == [LOW]
    (data,) = home.hass.bus.of(LOW)
    assert data["part_id"] == home.part_id
    assert (data["stock"], data["reorder_at"]) == (1, 2)


def test_an_edit_of_another_field_fires_no_stock_event(home):
    home.edit(stock=1)
    home.edit(vendor="Shop")
    assert _stock_events(home) == [LOW]


def _bought_and_still_low() -> _Home:
    home = _Home()
    home.edit(stock=0, reorder_at=3)
    home.complete(home.open_reminders[0]["id"])
    assert home.part["stock"] == 1
    assert home.open_reminders == []
    return home


def test_a_lower_stock_makes_a_new_reminder_in_place_of_the_old_one():
    home = _bought_and_still_low()
    (old,) = home.reminders
    home.adjust(-1)
    (new,) = home.reminders
    assert new["id"] != old["id"]
    assert new["next_due"]
    events = [name for name, _data in home.hass.bus.fired]
    assert events[-2:] == ["home_keeper_task_deleted", "home_keeper_task_created"]


def test_a_higher_reorder_number_makes_a_new_reminder():
    home = _bought_and_still_low()
    home.edit(reorder_at=4)
    assert len(home.open_reminders) == 1


def test_more_stock_that_is_still_low_makes_no_reminder_until_it_goes_down():
    home = _bought_and_still_low()
    home.adjust(1)
    assert home.open_reminders == []
    home.adjust(-1)
    assert len(home.open_reminders) == 1


def test_a_lower_reorder_number_counts_as_the_new_start():
    home = _bought_and_still_low()
    home.edit(reorder_at=2)
    assert home.open_reminders == []
    home.edit(reorder_at=3)
    assert len(home.open_reminders) == 1


def test_a_reminder_completed_in_an_older_version_starts_from_the_present_level():
    home = _bought_and_still_low()
    (task,) = home.reminders
    del task["completions"][-1]["buy_level"]
    _run(home.store.reconcile_buy_tasks())
    assert home.open_reminders == []
    home.adjust(-1)
    assert len(home.open_reminders) == 1


def test_a_settle_with_no_change_saves_nothing():
    home = _bought_and_still_low()
    saves = home.store._store.saves
    assert _run(home.store.reconcile_buy_tasks()) is False
    assert home.store._store.saves == saves
