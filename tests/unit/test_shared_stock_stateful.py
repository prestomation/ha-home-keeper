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
import pytest
from hypothesis import settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, invariant, rule
from test_stock_events_stateful import EXPECTED, STOCK_EVENTS
from test_store_consumable import NOW, _FakeHass, _FakeStore, _run, _task, store_mod

_KEYS = st.sampled_from("ABC")
_COUNTS = st.integers(min_value=0, max_value=6)
_UNITS = st.sampled_from(["", "ml"])
_AMOUNTS = {"A": 1, "B": 2, "C": 3}


@dataclass
class _Part:
    asset_id: str
    part_id: str
    task_id: str
    stock: int | None = 0
    reorder_at: int = 0
    unit: str = ""
    holder: str | None = None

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
        #: (task id, completion time, part id that gave the stock, amount)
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
        asset = _run(self.store.add_asset({"name": key, "parts": [part]}))
        part_id = asset["parts"][0]["id"]
        task_id = _task(self.store)["id"]
        _run(self.store.set_task_consumable(task_id, asset["id"], part_id))
        self.parts[key] = _Part(asset["id"], part_id, task_id, stock, reorder_at, unit)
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
            fields["stock_unit"] = holder.unit
        same_unit = (state_unit and holder.unit) or self.held(key).unit == holder.unit
        allowed = part.holder == to or (
            key != to
            and holder.holder is None
            and not self.users(key)
            and bool(same_unit)
        )

        def apply():
            part.holder = to

        self.do(self.edit(key, **fields), apply if allowed else None)

    @rule(key=_KEYS, stock=_COUNTS, reorder_at=_COUNTS, unit=_UNITS)
    def own_stock(self, key, stock, reorder_at, unit):
        """Remove the link, or edit the count of a part that holds its own stock."""
        part = self.parts[key]

        def apply():
            part.holder = None
            part.stock, part.reorder_at, part.unit = stock, reorder_at, unit

        fields = {"stock": stock, "reorder_at": reorder_at, "stock_unit": unit}
        fields |= {"create_buy_task": True, "stock_source": None}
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
        for user in users:
            # Nobody knows the count of these parts, so they have none.
            (left,) = self.store.get_asset(self.parts[user].asset_id)["parts"]
            assert (left["stock_source"], left["stock"]) == (None, None)
            self.parts[user].holder = self.parts[user].stock = None
            self.own_stock(user, stock, 1, "")
        self.add(key, stock, 2, "")

    @rule(key=_KEYS, delta=st.integers(min_value=-3, max_value=3))
    def adjust(self, key, delta):
        part, held = self.parts[key], self.held(key)

        def apply():
            held.stock = max(0, held.stock + delta)

        self.do(self.store.adjust_part_stock(part.asset_id, part.part_id, delta), apply)

    @rule(key=_KEYS)
    def done(self, key):
        part, held = self.parts[key], self.held(key)
        took = min(held.stock, _AMOUNTS[key])
        self.ticks += 1
        when = NOW.replace(microsecond=self.ticks)

        def apply():
            held.stock -= took

        self.do(self.store.complete_task(part.task_id, when), apply)
        entry = self.store._tasks[part.task_id]["completions"][-1]
        self.log.append((part.task_id, entry["ts"], held.part_id, took))

    @rule(data=st.data())
    def undo(self, data):
        """The stock goes back to the part that it came from, if it has a count."""
        if not self.log:
            return
        entry = data.draw(st.sampled_from(self.log))
        self.log.remove(entry)
        task_id, ts, part_id, took = entry

        def apply():
            for part in self.parts.values():
                if part.part_id == part_id and not part.holder:
                    part.stock += took

        self.do(self.store.delete_completion(task_id, ts), apply)

    @rule()
    def buy(self):
        for task in self.reminders():
            if not task["next_due"]:
                continue
            bought = task["source"]["buy"]["part_id"]
            self.ticks += 1

            def apply(part_id=bought):
                for part in self.parts.values():
                    if part.part_id == part_id:
                        part.stock += 1

            when = NOW.replace(microsecond=self.ticks)
            self.do(self.store.complete_task(task["id"], when), apply)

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
            assert stored["consume_quantity"] == _AMOUNTS[key]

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
