"""Stateful model test of parts that start and stop to share a stock (#589).

3 appliances have 1 part and 1 task each. The model knows for each part its own count
or the part that holds its stock. Each step must give the count, the links, the events
and the Buy reminders of the model. The nightly search in `ha-beta.yml` runs it longer.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any

import hk_assets as assets_model
import hk_transfer as transfer
import pytest
from hypothesis import settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, invariant, rule
from test_stock_events_stateful import EXPECTED, STOCK_EVENTS
from test_store_consumable import NOW, _FakeHass, _FakeStore, _run, _task, store_mod

_KEYS = st.sampled_from("ABC")
_COUNTS = st.integers(min_value=0, max_value=6)
_UNITS = st.sampled_from(["", "ml", "mL", "bottles"])
#: No new amount, or a number that no part starts with.
_NEW = st.sampled_from([None, 4, 5])
_AMOUNTS = {"A": 1, "B": 2, "C": 3}
#: What 1 purchase of each part adds.
_RESTOCK = {"A": 1, "B": 3, "C": 1}


@dataclass
class _Part:
    asset_id: str
    part_id: str
    task_id: str
    stock: int | None = 0
    reorder_at: int = 0
    unit: str = ""
    holder: str | None = None
    #: "Used per completion", and the unit that it was given in.
    amount: int | None = None
    amount_unit: str = ""
    #: The amount that the task of the part states itself.
    task_amount: int | None = None

    @property
    def level(self) -> str | None:
        if self.holder or self.stock is None:
            return None
        if self.stock == 0:
            return "out"
        return "low" if self.stock <= self.reorder_at else "ok"


class SharedStock(RuleBasedStateMachine):
    def __init__(self) -> None:
        super().__init__()
        self.hass = _FakeHass()
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(store_mod, "Store", _FakeStore)
            self.store = store_mod.HomeKeeperStore(self.hass)
        self.ticks = 0
        self.parts: dict[str, _Part] = {}
        #: (task id, completion time, part id of the stock, amount that an undo adds)
        self.log: list[tuple[str, str, str, int]] = []
        for key in _AMOUNTS:
            self.add(key, 4, 2, "")

    # ── the model ────────────────────────────────────────────────────────────

    def users(self, key: str) -> list[str]:
        return [k for k, part in self.parts.items() if part.holder == key]

    def held(self, key: str) -> _Part:
        return self.parts[self.parts[key].holder or key]

    def add(self, key: str, stock: int, reorder_at: int, unit: str) -> None:
        part = {"name": key, "consume_quantity": _AMOUNTS[key], "stock_unit": unit}
        part |= {"stock": stock, "reorder_at": reorder_at, "create_buy_task": True}
        part["restock_quantity"] = _RESTOCK[key]
        asset = _run(self.store.add_asset({"name": key, "parts": [part]}))
        part_id = asset["parts"][0]["id"]
        task_id = _task(self.store)["id"]
        _run(self.store.set_task_consumable(task_id, asset["id"], part_id))
        new = _Part(asset["id"], part_id, task_id, stock, reorder_at, unit)
        new.amount, new.amount_unit = _AMOUNTS[key], unit
        self.parts[key] = new
        _run(self.store.reconcile_buy_tasks())

    def do(self, change: Any, apply: Any = None) -> None:
        """Run 1 change and move the model. With no *apply*, the store refuses it."""
        fired = len(self.hass.bus.fired)
        if apply is None:
            with pytest.raises(assets_model.AssetValidationError):
                _run(change)
            assert len(self.hass.bus.fired) == fired
            return
        before = {part.part_id: part.level for part in self.parts.values()}
        _run(change)
        apply()
        expected = [
            (EXPECTED[step], part.part_id)
            for part in self.parts.values()
            if (step := (before.get(part.part_id), part.level)) in EXPECTED
        ]
        new = self.hass.bus.fired[fired:]
        assert expected == [(n, d["part_id"]) for n, d in new if n in STOCK_EVENTS]
        _run(self.store.reconcile_buy_tasks())

    def edit(self, key: str, **fields: Any) -> Any:
        part = self.parts[key]
        (stored,) = self.store.get_asset(part.asset_id)["parts"]
        updates = {"parts": [{**stored, **fields}]}
        return self.store.update_asset(part.asset_id, updates)

    # ── the rules ────────────────────────────────────────────────────────────

    @rule(key=_KEYS, to=_KEYS, state_unit=st.booleans())
    def link(self, key, to, state_unit):
        part, holder = self.parts[key], self.parts[to]
        fields = {"stock": None, "reorder_at": None, "create_buy_task": False}
        fields["stock_source"] = {
            "asset_id": holder.asset_id,
            "part_id": holder.part_id,
        }
        if state_unit:
            fields["stock_unit"] = holder.unit or None
        # An amount gets another unit only when the call says so. Nothing in the call
        # can say so for the amount of a task.
        fits = assets_model.same_unit(self.held(key).unit, holder.unit) or (
            part.task_amount is None and (state_unit or part.amount is None)
        )
        allowed = part.holder == to or (
            key != to and holder.holder is None and not self.users(key) and fits
        )

        def apply():
            self.forget_old_stock([key], self.held(key).unit, holder.unit)
            part.holder = to
            if state_unit:
                part.amount_unit = holder.unit

        self.do(self.edit(key, **fields), apply if allowed else None)

    def lose_old_amounts(self, keys: list[str], old: str, new: str) -> None:
        """The stock of these parts gets another unit."""
        self.forget_old_stock(keys, old, new)
        if not assets_model.same_unit(old, new):
            for key in keys:
                self.parts[key].amount = self.parts[key].task_amount = None

    def forget_old_stock(self, keys: list[str], old: str, new: str) -> None:
        """An undo must not add a number in the old unit to the stock of these parts.

        But a user who gave no amount gets no question, so an undo moves the 1 that the
        completion took, or that the purchase added. The same is true for the first unit
        of a stock.
        """
        if assets_model.same_unit(old, new) or not old:
            return
        parts = [self.parts[key] for key in keys]
        stated = any(p.amount or p.task_amount for p in parts)
        stocks = {p.part_id for p in parts}
        self.log = [
            (
                task,
                ts,
                stock,
                0 if stock in stocks and (stated or abs(took) > 1) else took,
            )
            for task, ts, stock, took in self.log
        ]

    @rule(key=_KEYS, unit=_UNITS, others=st.booleans(), rename=st.booleans())
    def import_unit(self, key, unit, others, rename):
        """Import a file in which a part with its own stock has another unit. The file
        has all the appliances or only 1, and the tasks with a new name or none."""
        part = self.parts[key]
        if part.holder:
            return
        assets = {
            p.asset_id: self.store.get_asset(p.asset_id) for p in self.parts.values()
        }
        sent = list(assets.values()) if others else [assets[part.asset_id]]
        tasks = [self.store._tasks[p.task_id] for p in self.parts.values()]
        document = transfer.build_document(tasks if rename else [], sent, now=NOW)
        for record in document["appliances"]:
            if record["name"] == key:
                record["parts"][0]["stock_unit"] = unit
        self.ticks += 1
        for record in document.get("tasks") or []:
            record["name"] = f"Job {self.ticks}"
            # An entry in the file replaces the stored one, which then has no stock
            # record. The entries that are not in the file keep theirs.
            record.pop("history", None)
        plan = transfer.plan_import(
            document, tasks=self.store._tasks, assets=assets, now=NOW
        )
        assert plan.ok
        write: dict[str, list] = {"appliances": [], "tasks": []}
        for record in plan.records:
            write[record.section].append((record.record_id, record.payload, False))

        def apply():
            names = [key, *self.users(key)]
            amounts = {name: self.parts[name].amount for name in names}
            self.lose_old_amounts(names, part.unit, unit)
            for name in names:
                # An amount in the file is in the unit of the file.
                if others or name == key:
                    self.parts[name].amount = amounts[name]
                    self.parts[name].amount_unit = unit
            part.unit = unit

        change = self.store.async_import_records(
            assets_to_write=write["appliances"], tasks_to_write=write["tasks"]
        )
        self.do(change, apply)

    @rule(key=_KEYS, stock=_COUNTS, reorder_at=_COUNTS, unit=_UNITS, amount=_NEW)
    def own_stock(self, key, stock, reorder_at, unit, amount=None):
        """Remove the link, or edit the stock of a part that holds its own, with a new
        unit, a new spelling of the unit, or the same unit. *amount* is a new amount."""
        part, old = self.parts[key], self.held(key).unit

        # The old number with a new unit says nothing, so it counts as the old amount.
        new = amount not in (None, part.amount)
        new = new or (amount and assets_model.same_unit(old, unit))

        def apply():
            self.lose_old_amounts([key, *self.users(key)], old, unit)
            if new:
                part.amount, part.amount_unit = amount, unit
            part.holder = None
            part.stock, part.reorder_at, part.unit = stock, reorder_at, unit

        fields = {"stock": stock, "reorder_at": reorder_at, "stock_unit": unit}
        fields |= {"create_buy_task": True, "stock_source": None}
        # A link removes it, as the other buy settings.
        fields["restock_quantity"] = _RESTOCK[key]
        if amount:
            fields["consume_quantity"] = amount
        self.do(self.edit(key, **fields), apply)

    @rule(key=_KEYS, force=st.booleans(), stock=_COUNTS)
    def delete_and_add_again(self, key, force, stock):
        users = self.users(key)
        change = self.store.delete_asset(self.parts[key].asset_id, force=force)
        if users and not force:
            self.do(change)
            return
        part = self.parts.pop(key)
        self.do(change, lambda: None)
        assert self.store.get_asset(part.asset_id) is None
        self.lose_old_amounts(users, part.unit, "")
        for user in users:
            # Nobody knows the count of these parts, so they have none.
            (left,) = self.store.get_asset(self.parts[user].asset_id)["parts"]
            assert (left["stock_source"], left["stock"]) == (None, None)
            self.parts[user].holder = self.parts[user].stock = None
            self.parts[user].unit = ""
            self.own_stock(user, stock, 1, "")
        self.add(key, stock, 2, "")

    @rule(key=_KEYS, amount=st.sampled_from([None, 2]))
    def amount_of_the_task(self, key, amount):
        part = self.parts[key]
        ids = (part.task_id, part.asset_id, part.part_id)

        def apply():
            part.task_amount = amount

        self.do(self.store.set_task_consumable(*ids, quantity=amount), apply)

    @rule(key=_KEYS, delta=st.integers(min_value=-3, max_value=3))
    def adjust(self, key, delta):
        part, held = self.parts[key], self.held(key)

        def apply():
            held.stock = max(0, held.stock + delta)

        self.do(self.store.adjust_part_stock(part.asset_id, part.part_id, delta), apply)

    @rule(key=_KEYS)
    def done(self, key):
        part, held = self.parts[key], self.held(key)
        took = min(held.stock, part.task_amount or part.amount or 1)
        self.ticks += 1
        when = NOW.replace(microsecond=self.ticks)

        def apply():
            held.stock -= took

        self.do(self.store.complete_task(part.task_id, when), apply)
        entry = self.store._tasks[part.task_id]["completions"][-1]
        self.log.append((part.task_id, entry["ts"], held.part_id, took))

    @rule(data=st.data())
    def undo(self, data):
        """The stock goes back to the part that it came from, if it has a count. The
        undo of a purchase takes its stock away again."""
        self.log = [entry for entry in self.log if entry[0] in self.store._tasks]
        if not self.log:
            return
        entry = data.draw(st.sampled_from(self.log))
        self.log.remove(entry)
        task_id, ts, part_id, took = entry

        def apply():
            for part in self.parts.values():
                if part.part_id == part_id and not part.holder:
                    part.stock = max(0, part.stock + took)

        self.do(self.store.delete_completion(task_id, ts), apply)

    @rule()
    def buy(self):
        for task in self.reminders():
            if not task["next_due"]:
                continue
            bought = task["source"]["buy"]["part_id"]
            self.ticks += 1

            (key,) = (k for k, p in self.parts.items() if p.part_id == bought)

            def apply(key=key):
                self.parts[key].stock += _RESTOCK[key]

            when = NOW.replace(microsecond=self.ticks)
            self.do(self.store.complete_task(task["id"], when), apply)
            if left := self.store._tasks.get(task["id"]):
                ts = left["completions"][-1]["ts"]
                self.log.append((task["id"], ts, bought, -_RESTOCK[key]))

    def reminders(self) -> list[dict]:
        tasks = self.store._tasks.values()
        return [t for t in tasks if (t.get("source") or {}).get("buy")]

    # ── what is always true ──────────────────────────────────────────────────

    @invariant()
    def each_part_is_as_in_the_model(self):
        for key, part in self.parts.items():
            (stored,) = self.store.get_asset(part.asset_id)["parts"]
            source = None
            if part.holder:
                held = self.held(key)
                source = {"asset_id": held.asset_id, "part_id": held.part_id}
            own = (
                (None, None, "") if source else (part.stock, part.reorder_at, part.unit)
            )
            found = (stored["stock"], stored["reorder_at"], stored["stock_unit"])
            assert (stored["stock_source"], found) == (source, own)
            (link,) = self.store._tasks[part.task_id]["source"]["parts"]
            amounts = (stored["consume_quantity"], link.get("quantity"))
            assert amounts == (part.amount, part.task_amount)

    @invariant()
    def no_amount_is_in_an_old_unit(self):
        for key, part in self.parts.items():
            if part.amount is not None:
                assert assets_model.same_unit(part.amount_unit, self.held(key).unit)

    @invariant()
    def only_a_low_part_with_its_own_count_has_a_reminder(self):
        found = sorted(t["source"]["buy"]["part_id"] for t in self.reminders())
        low = [p.part_id for p in self.parts.values() if p.level in ("low", "out")]
        assert found == sorted(low)


SharedStock.TestCase.settings = settings(
    # Fixed in CI. `HK_STATEFUL_EXAMPLES` and `HK_STATEFUL_SEARCH=1` search longer.
    max_examples=int(os.environ.get("HK_STATEFUL_EXAMPLES", "150")),
    stateful_step_count=20,
    deadline=None,
    derandomize=not os.environ.get("HK_STATEFUL_SEARCH"),
    database=None,
)
TestSharedStock = SharedStock.TestCase


@pytest.mark.parametrize("completed", [False, True])
def test_a_link_removes_the_buy_reminder_of_the_part(completed):
    home = SharedStock()
    home.own_stock("A", 0, 3, "")
    if completed:
        home.buy()
    (task,) = home.reminders()
    assert bool(task["next_due"]) is not completed
    home.link("A", "B", False)
    assert home.reminders() == []
    home.each_part_is_as_in_the_model()
    home.own_stock("A", 1, 3, "")
    (new,) = home.reminders()
    assert new["next_due"]


def test_a_forced_delete_of_a_holder_with_a_unit_leaves_no_old_amount():
    home = SharedStock()
    home.own_stock("A", 4, 2, "ml")
    home.link("B", "A", True)
    home.amount_of_the_task("B", 2)
    home.delete_and_add_again("A", True, 3)
    assert home.parts["B"].amount is None
    home.each_part_is_as_in_the_model()


def undo_all(home):
    """Delete each completion, newest first."""

    class Last:
        def draw(self, _strategy):
            return home.log[-1]

    while home.log:
        home.undo(Last())
        home.each_part_is_as_in_the_model()


@pytest.mark.parametrize("unit", ["ML", "bottles"])
@pytest.mark.parametrize("rename", [False, True])
def test_an_import_with_a_new_unit_and_then_an_undo(unit, rename):
    home = SharedStock()
    home.own_stock("A", 6, 6, "ml")
    home.link("B", "A", True)
    home.amount_of_the_task("B", 2)
    for key in "AB":
        home.done(key)
    home.buy()
    assert len(home.log) == 3
    home.import_unit("A", unit, False, rename)
    home.each_part_is_as_in_the_model()
    assert home.parts["B"].task_amount == (2 if unit == "ML" else None)
    undo_all(home)


@pytest.mark.parametrize("unit", ["filters", ""])
def test_an_undo_after_a_pure_change_of_the_name_gives_all_back(unit):
    home = SharedStock()
    home.own_stock("A", 4, 2, "ml")
    home.link("B", "A", True)
    home.own_stock("A", 4, 2, "filter")  # removes the amount of B
    assert home.parts["A"].amount is home.parts["B"].amount is None
    for key in "ABA":
        home.done(key)
    home.buy()
    home.own_stock("A", home.parts["A"].stock, 2, unit)
    assert [took for *_ids, took in home.log] == [1, 1, 1, -1]
    undo_all(home)
    assert home.parts["A"].stock == 4


def test_an_undo_of_a_purchase_in_an_old_unit_takes_nothing():
    """The user gave no amount, but the restock quantity of 3 is in the old unit."""
    home = SharedStock()
    home.own_stock("B", 1, 3, "ml")
    home.buy()
    home.own_stock("B", 5, 3, "bottles")
    undo_all(home)
    assert home.parts["B"].stock == 5


def test_an_undo_after_the_own_stock_was_in_another_unit():
    home = SharedStock()
    home.own_stock("B", 4, 2, "ml", 5)
    home.done("B")
    home.own_stock("A", 4, 2, "bottles")
    home.link("B", "A", True)
    home.own_stock("B", 3, 2, "bottles")
    undo_all(home)
    assert home.parts["B"].stock == 3


def test_an_undo_after_a_forced_delete_took_the_unit_away():
    home = SharedStock()
    for key in "AB":
        home.own_stock(key, 4, 2, "ml")
    home.amount_of_the_task("B", 2)
    home.done("B")
    home.link("B", "A", True)
    home.delete_and_add_again("A", True, 3)
    undo_all(home)
    assert home.parts["B"].stock == 3
