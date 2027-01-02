"""Stateful model test of the stock events and the buy reminders.

The rule: a part fires 1 event for each crossing, whatever changed the stock. The
model works out the level of the part before and after each step on its own, and it
compares the crossing with the events of the real store.
"""

from __future__ import annotations

import copy
import os
from datetime import datetime
from typing import Any

import hk_assets as assets_model
import pytest
from hypothesis import settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, invariant, rule
from test_store_consumable import NOW, _FakeHass, _FakeStore, _run, _task, store_mod

LOW = "home_keeper_part_low_stock"
OUT = "home_keeper_part_out_of_stock"
RESTOCKED = "home_keeper_part_restocked"
STOCK_EVENTS = {LOW, OUT, RESTOCKED}

_STOCK_KEYS = ("last_replaced_before", "stock_drawn", "stock_added", "buy_level")

_COUNTS = st.integers(min_value=0, max_value=6)


def _level(part: dict) -> str:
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


class _Home:
    """One appliance with one part, a task that uses it, and the real store."""

    def __init__(self) -> None:
        self.hass = _FakeHass()
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(store_mod, "Store", _FakeStore)
            self.store = store_mod.HomeKeeperStore(self.hass)
        asset = assets_model.build_asset(
            {
                "name": "Printer",
                "parts": [
                    {
                        "name": "Ink",
                        "stock": 4,
                        "reorder_at": 2,
                        "create_buy_task": True,
                    }
                ],
            },
            now=NOW,
        )
        self.asset_id = asset["id"]
        self.store._assets[self.asset_id] = asset
        self.part_id = asset["parts"][0]["id"]
        self.task_id = _task(self.store)["id"]
        _run(self.store.set_task_consumable(self.task_id, self.asset_id, self.part_id))

    @property
    def part(self) -> dict:
        return self.store._assets[self.asset_id]["parts"][0]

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


class StockEvents(RuleBasedStateMachine):
    def __init__(self) -> None:
        super().__init__()
        self.home = _Home()

    @rule(stock=_COUNTS)
    def form_stock(self, stock):
        self.home.edit(stock=stock)

    @rule(reorder_at=_COUNTS)
    def form_reorder_at(self, reorder_at):
        self.home.edit(reorder_at=reorder_at)

    @rule(stock=_COUNTS, reorder_at=_COUNTS)
    def form_both(self, stock, reorder_at):
        self.home.edit(stock=stock, reorder_at=reorder_at)

    @rule(delta=st.integers(min_value=-3, max_value=3))
    def adjust(self, delta):
        self.home.adjust(delta)

    @rule()
    def done(self):
        self.home.complete(self.home.task_id)

    def _repeat(self, task_id, entry):
        """A second Done at the instant of *entry* changes nothing on the part."""
        before = copy.deepcopy(self.home.part)
        when = datetime.fromisoformat(entry["ts"])
        self.home.do(self.home.store.complete_task(task_id, when))
        assert self.home.part == before
        # It takes the place of the first Done, so an undo gives back the same.
        [now] = [
            e
            for e in self.home.store._tasks[task_id]["completions"]
            if e["ts"] == entry["ts"]
        ]
        assert {k: now.get(k) for k in _STOCK_KEYS} == {
            k: entry.get(k) for k in _STOCK_KEYS
        }

    @rule(data=st.data())
    def done_again_at_the_same_instant(self, data):
        entries = self.home.store._tasks[self.home.task_id]["completions"]
        if entries:
            self._repeat(self.home.task_id, data.draw(st.sampled_from(entries)))

    @rule()
    def buy_again_at_the_same_instant(self):
        for task in self.home.reminders:
            if task["completions"]:
                self._repeat(task["id"], task["completions"][-1])

    @rule(data=st.data())
    def undo(self, data):
        entries = self.home.store._tasks[self.home.task_id]["completions"]
        if entries:
            entry = data.draw(st.sampled_from(entries))
            drawn = sum(r["quantity"] for r in entry.get("stock_drawn", []))
            stock = self.home.part["stock"]
            self.home.do(
                self.home.store.delete_completion(self.home.task_id, entry["ts"])
            )
            assert self.home.part["stock"] == stock + drawn

    @rule()
    def buy_and_maybe_use_more(self):
        for task in self.home.open_reminders:
            self.home.complete(task["id"])
            assert self.home.open_reminders == []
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

    @invariant()
    def a_reminder_exists_only_while_low(self):
        assert len(self.home.reminders) == (_level(self.home.part) != "ok")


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


def test_a_second_done_at_the_same_instant_takes_the_part_1_time(home):
    first = home.tick()
    for _ in range(2):
        home.do(home.store.complete_task(home.task_id, first))
    assert home.part["stock"] == 3
    home.do(home.store.delete_completion(home.task_id, first.isoformat()))
    assert home.part["stock"] == 4
    assert home.part["last_replaced"] is None


def test_a_second_done_of_a_reminder_keeps_the_level_of_the_part():
    home = _bought_and_still_low()
    (task,) = home.reminders
    (first,) = task["completions"]
    # With no settle pass after it, because that pass fills in a level that is gone.
    _run(home.store.complete_task(task["id"], datetime.fromisoformat(first["ts"])))
    (again,) = home.reminders[0]["completions"]
    assert again["buy_level"] == first["buy_level"]
    assert home.part["stock"] == 1
    assert home.open_reminders == []
