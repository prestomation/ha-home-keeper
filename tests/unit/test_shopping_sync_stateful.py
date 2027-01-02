"""The sync of buy reminders on 2 lists that misbehave: the state machine.

The real driver (``shopping_sync.ShoppingListSync``) runs against 2 fake lists. 1 is the
shopping list, and a profile can use the other one or the same one. In any order, parts
get low, people tick, delete, rename and write lines, top the stock up by hand, and buy
on 2 lists before 1 pass. The lists go away, come back, give a wrong answer for some
minutes, lose all of their lines for hours, show a new line late, and refuse a call. 1
list also holds a line of the other sync. Home Keeper restarts and gets other lists. The
machine checks:

1. **Not more restocks than purchases.** A reminder completes from a list only if a
   person ticked its line, deleted it where that means "bought", or answered **Complete
   them**, while that reminder was open. A purchase for an earlier reminder never
   counts for it.
2. Home Keeper never puts a second open line for a part on a list.
3. When the lists behave again, each open reminder is on each list that wants it, except
   where a person took its line off.

See ``test_todo_list_sync_stateful.py`` for what a wrong read just before an add does.

Run just these: `pytest tests/unit -m property`.
"""

from __future__ import annotations

import asyncio
import os
import sys
import types
from datetime import datetime, timedelta, timezone
from typing import Any

import hk_todo_list as tm
import pytest
from fakes import FakeIssues, FakeSyncCoordinator, questions
from hypothesis import settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, initialize, precondition, rule
from test_shopping_sync import (
    _ALL_FEATURES,
    ORIGIN,
    TaskValidationError,
    _buy_task,
    _FakeStore,
    _profile,
    shopping_sync,
)
from test_todo_list_sync_stateful import (
    NO_TIME,
    OTHERS,
    SERVICES,
    SHAPES,
    SWEEP,
    A,
    B,
    _List,
    _LoudLog,
    _Services,
)

pytestmark = pytest.mark.property

# A line of the profile sync on list B.
CHORE = "Sweep the chimney"
PARTS = {"p1": "Buy Anode rod", "p2": "Buy Softener"}
START = datetime(2026, 6, 15, 9, 0, tzinfo=timezone(timedelta(hours=-4)))
OPEN, DONE = tm.STATUS_NEEDS_ACTION, tm.STATUS_COMPLETED


class _Driver(shopping_sync.ShoppingListSync):
    _logger = _LoudLog("test")


class _Store(_FakeStore):
    """Real purchases, each one checked against what people did."""

    world: ShoppingSyncWorld

    def get_tasks(self):
        return self.world.tasks

    async def complete_task(self, task_id, completed_at=None, *, origin=None):
        assert origin == ORIGIN
        name = self.world.tasks[task_id]["name"]
        assert not self.world.tasks[task_id]["last_completed"], f"{name!r} twice"
        assert task_id in self.world.bought, f"nobody did {name!r}"
        if self.world.refuses:
            raise TaskValidationError("not now")
        self.world.finish(task_id)

    def retire_bought(self) -> None:
        self.world.retire_bought()


class ShoppingSyncWorld(RuleBasedStateMachine):
    """2 parts, 2 lists, and the people who shop."""

    @initialize(
        two_way=st.sampled_from([True, True, False]),
        vanish=st.sampled_from([True, True, False]),
        drops_ticked=st.booleans(),
        poll=st.booleans(),
    )
    def start(
        self, two_way: bool, vanish: bool, drops_ticked: bool, poll: bool
    ) -> None:
        self.now, self.uptime = START, 50.0
        self.two_way, self.vanish = two_way, vanish
        self.lists = {
            k: _List(drops_ticked=drops_ticked, poll=poll, skips=False) for k in (A, B)
        }
        self.shop, self.other = A, B
        self.made = self.reminders = 0
        self.broken: list[str] = []
        self.tasks: dict[str, dict[str, Any]] = {}
        # The reminders that a person bought on a list while they were open.
        self.bought: set[str] = set()
        # The same on a list with two-way sync off. It counts if the lists change.
        self.quiet: set[str] = set()
        self.refuses = False
        # The lines that a person took off or ticked: (reminder, list).
        self.touched: set[tuple[str, str]] = set()
        # The parts for which 1 purchase is not enough, so they stay low.
        self.stays_low: set[str] = set()
        self.store = _Store()
        self.store.world = self
        module, driver = shopping_sync, sys.modules["hk.todo_sync_driver"]
        self._saved = [
            (module, "dt_util", module.dt_util),
            (module, "time", module.time),
            (module, "er", module.er),
            (module, "notifier", module.notifier),
            (driver, "er", driver.er),
            (questions(), "ir", questions().ir),
        ]
        module.dt_util = types.SimpleNamespace(now=lambda: self.now)
        module.time = types.SimpleNamespace(monotonic=lambda: self.uptime)
        # The tasks here have no device, so they have no labels to take from one.
        module.notifier = types.SimpleNamespace(
            effective_filter_tasks=lambda _hass, tasks: list(tasks)
        )
        module.er = driver.er = types.SimpleNamespace(
            async_get=lambda _hass: types.SimpleNamespace(
                entities=dict.fromkeys((A, B), OTHERS)
            )
        )
        self.write_line(B, CHORE, ours=True)
        self.store._todo_list_items = {
            "m1:c1": {"entity_id": B, "uid": "u1", "summary": CHORE}
        }
        self.restart()
        self.gets_low(part="p1")
        self.sync()

    def teardown(self) -> None:
        for module, name, value in getattr(self, "_saved", []):
            setattr(module, name, value)

    # ── the world ────────────────────────────────────────────────────────────

    def _state(self, entity_id: str) -> Any:
        return types.SimpleNamespace(
            state="unavailable" if self.lists[entity_id].away else "0",
            attributes={"supported_features": _ALL_FEATURES},
            name=entity_id,
            last_reported=self.lists[entity_id].reported,
        )

    def write_line(
        self, entity_id: str, name: str, *, ours: bool, due: str | None = None
    ) -> None:
        fake = self.lists[entity_id]
        part = next((key for key, text in PARTS.items() if text == name), "")
        same = [line for line in self._open(entity_id) if line["part"] == part]
        if ours and any(line["ours"] and not line["unsure"] for line in same):
            # The driver survives each error of a list, so ``sync`` raises it.
            self.broken.append(f"a second line for {name!r} on {entity_id}")
        self.made += 1
        blind = ours and fake.was_wrong
        fake.lines.append(
            {
                "uid": f"u{self.made}",
                "summary": name,
                "status": OPEN,
                "due": due,
                "description": "",
                "part": part,
                "ours": ours,
                "blind": blind,
                "unsure": bool(same) or blind,
                "shows_at": self.now + (fake.lag if ours else timedelta(0)),
            }
        )

    def _reminder(self, part: str) -> str | None:
        """The reminder of a part, open or completed."""
        for task_id, task in self.tasks.items():
            if task["source"]["buy"]["part_id"] == part:
                return task_id
        return None

    def _open_reminder(self, part: str) -> str | None:
        task_id = self._reminder(part)
        done = task_id is None or self.tasks[task_id]["last_completed"]
        return None if done else task_id

    def finish(self, task_id: str) -> None:
        self.tasks[task_id] = {
            **self.tasks[task_id],
            "next_due": None,
            "last_completed": self.now.isoformat(),
        }

    def retire_bought(self) -> None:
        for task_id, task in list(self.tasks.items()):
            part = task["source"]["buy"]["part_id"]
            if task["last_completed"] and part not in self.stays_low:
                del self.tasks[task_id]

    def _open(self, entity_id: str) -> list[dict[str, Any]]:
        return [line for line in self.lists[entity_id].lines if line["status"] == OPEN]

    def _visible(self) -> list[tuple[str, dict[str, Any]]]:
        return [(k, x) for k in (A, B) for x in self._open(k) if x["part"]]

    def _touch(self, entity_id: str, line: dict[str, Any], *, buys: bool) -> None:
        task_id = self._open_reminder(line["part"])
        if task_id is not None:
            self.touched.add((task_id, entity_id))
            answers = self.two_way or entity_id != self.other or entity_id == self.shop
            if buys:
                (self.bought if answers else self.quiet).add(task_id)

    # ── Home Keeper ──────────────────────────────────────────────────────────

    def sync(self) -> None:
        asyncio.run(self.driver.async_sync(force=True))
        assert self.broken == []

    def _wait(self, time: timedelta) -> None:
        self.now += time
        self.uptime += time.total_seconds()

    @rule(minutes=st.sampled_from([0, 1, 4]))
    def a_pass(self, minutes: int) -> None:
        self._wait(timedelta(minutes=minutes))
        self.sync()

    @rule(count=st.integers(1, 3))
    def sweeps(self, count: int) -> None:
        for _ in range(count):
            self._wait(SWEEP)
            self.sync()

    @rule(reboot=st.booleans(), minutes=st.sampled_from([0, 2, 30]))
    def restart(self, reboot: bool = False, minutes: int = 0) -> None:
        self._wait(timedelta(minutes=minutes))
        if reboot:
            self.uptime = 10.0
        hass = types.SimpleNamespace(
            states=types.SimpleNamespace(get=self._state),
            services=_Services(self),
            config=types.SimpleNamespace(language="en"),
        )
        questions().ir = FakeIssues()
        self.entry = types.SimpleNamespace(options=self._options())
        self.driver = _Driver(hass, self.entry, FakeSyncCoordinator(self.store))
        self.driver._started = True

    def _options(self) -> dict[str, Any]:
        profile = _profile(
            self.other, two_way=self.two_way, vanish_as_completed=self.vanish
        )
        return {"shopping_list_entity": self.shop, "profiles": [profile]}

    @rule(shop=st.sampled_from([A, B, ""]), other=st.sampled_from([A, B, ""]))
    def other_lists(self, shop: str, other: str) -> None:
        self.shop, self.other = shop, other
        self.bought |= self.quiet
        self.entry.options = self._options()
        self.sync()

    @rule(part=st.sampled_from(list(PARTS)))
    def gets_low(self, part: str) -> None:
        """A part that is still low after a purchase gets a new reminder too."""
        if self._open_reminder(part) is None:
            self.tasks.pop(self._reminder(part) or "", None)
            self.stays_low.discard(part)
            self.reminders += 1
            task = _buy_task(f"t{self.reminders}", PARTS[part])
            task["source"] = {"buy": {"asset_id": "asset1", "part_id": part}}
            self.tasks[task["id"]] = task
            # The entity can still show a line that a person took off before this. Home
            # Keeper cannot know that they did it for the last reminder.
            for entity_id, fake in self.lists.items():
                there = {line["uid"] for line in self._open(entity_id)}
                old = [x for x in fake.memory[0] if x["uid"] not in there]
                if any((x["summary"], x["status"]) == (PARTS[part], OPEN) for x in old):
                    self.touched.add((task["id"], entity_id))
                    self.bought.add(task["id"])

    @rule(part=st.sampled_from(list(PARTS)))
    def needs_more_than_1_purchase(self, part: str) -> None:
        self.stays_low.add(part)

    @rule(part=st.sampled_from(list(PARTS)))
    def topped_up_by_hand(self, part: str) -> None:
        self.tasks.pop(self._reminder(part) or "", None)

    @rule(part=st.sampled_from(list(PARTS)), settles=st.booleans())
    def completed_in_home_keeper(self, part: str, settles: bool) -> None:
        if (task_id := self._open_reminder(part)) is not None:
            self.finish(task_id)
            if settles:
                self.retire_bought()

    @rule(refuses=st.booleans())
    def refuses_a_completion(self, refuses: bool) -> None:
        self.refuses = refuses

    # ── people ───────────────────────────────────────────────────────────────

    @precondition(lambda self: self._visible())
    @rule(data=st.data())
    def tick(self, data: st.DataObject) -> None:
        entity_id, line = data.draw(st.sampled_from(self._visible()))
        line["status"] = DONE
        self._touch(entity_id, line, buys=True)

    @rule(part=st.sampled_from(list(PARTS)))
    def tick_on_both_lists(self, part: str) -> None:
        for entity_id, line in self._visible():
            if line["part"] == part:
                line["status"] = DONE
                self._touch(entity_id, line, buys=True)

    @precondition(lambda self: self._visible())
    @rule(data=st.data())
    def delete(self, data: st.DataObject) -> None:
        entity_id, line = data.draw(st.sampled_from(self._visible()))
        self.lists[entity_id].lines.remove(line)
        self._touch(entity_id, line, buys=self.vanish or line["blind"])

    @precondition(lambda self: self._visible())
    @rule(data=st.data())
    def rename(self, data: st.DataObject) -> None:
        entity_id, line = data.draw(st.sampled_from(self._visible()))
        line["summary"], line["unsure"] = f"Our words {line['uid']}", True
        self._touch(entity_id, line, buys=line["blind"])

    @rule(part=st.sampled_from(list(PARTS)), entity_id=st.sampled_from([A, B]))
    def write_a_line(self, part: str, entity_id: str) -> None:
        """Nobody writes what the list shows already."""
        if all(line["summary"] != PARTS[part] for line in self._open(entity_id)):
            self.write_line(entity_id, PARTS[part], ours=False)

    # ── the lists ────────────────────────────────────────────────────────────

    @rule(entity_id=st.sampled_from([A, B]), away=st.booleans())
    def goes_away_or_comes_back(self, entity_id: str, away: bool) -> None:
        self.lists[entity_id].away = away

    @rule(
        entity_id=st.sampled_from([A, B]),
        shape=st.sampled_from(sorted(SHAPES)),
        minutes=st.sampled_from([1, 4]),
    )
    def gives_wrong_answers(self, entity_id: str, shape: str, minutes: int) -> None:
        """For less than 5 minutes, and 1 right answer before the next time."""
        fake = self.lists[entity_id]
        if not fake.was_wrong and fake.wrong_until <= self.now:
            fake.shape, fake.wrong_for = shape, timedelta(minutes=minutes)

    @rule(
        entity_id=st.sampled_from([A, B]),
        shape=st.sampled_from(["empty", "new"]),
        milk=st.booleans(),
        restarts=st.booleans(),
    )
    def is_empty_for_hours(
        self, entity_id: str, shape: str, milk: bool, restarts: bool
    ) -> None:
        """Nothing tells that the answer is wrong. 2 lines or more were open."""
        fake = self.lists[entity_id]
        open_now = {self._open_reminder(part) for part in PARTS}
        if fake.wrong_until > self.now or open_now & (self.bought | self.quiet):
            # No earlier action may explain a purchase after the loss.
            return
        fake.away, fake.lag, fake.wrong_for = False, NO_TIME, NO_TIME
        fake.fail.clear()
        fake.read_at = None
        self.sync()
        fake.read_at = None
        self.sync()
        tracked = [*self.store._shopping.values()]
        tracked += self.store._todo_list_items.values()
        held = {entry["uid"] for entry in tracked if entry["entity_id"] == entity_id}
        if len(held & {line["uid"] for line in self._open(entity_id)}) < 2:
            return
        for line in fake.lines:
            line["unsure"] = True
        fake.shape, fake.wrong_until = shape, self.now + timedelta(hours=3)
        fake.newest = self.made
        if milk:
            self.write_line(entity_id, "Milk", ours=False)
        if restarts:
            self.restart()
        fake.read_at = None
        self.sync()

    @precondition(lambda self: self._asked())
    @rule(completed=st.booleans())
    def answers(self, completed: bool) -> None:
        for entity_id, keys in self._asked().items():
            if completed:
                items = self.store.get_shopping_items()
                self.bought |= {items[key]["task_id"] for key in keys}
            asyncio.run(self.driver.async_answer(keys, completed=completed))
            assert self.broken == []
            assert not keys & self.driver.async_asked(entity_id)

    def _asked(self) -> dict[str, frozenset[str]]:
        asked = {k: self.driver.async_asked(k) for k in (A, B)}
        return {entity_id: keys for entity_id, keys in asked.items() if keys}

    @rule(entity_id=st.sampled_from([A, B]), minutes=st.sampled_from([0, 3, 15]))
    def shows_new_lines_late(self, entity_id: str, minutes: int) -> None:
        self.lists[entity_id].lag = timedelta(minutes=minutes)

    @rule(
        entity_id=st.sampled_from([A, B]),
        service=st.sampled_from(SERVICES),
    )
    def refuses_a_call(self, entity_id: str, service: str) -> None:
        self.lists[entity_id].fail.add(service)

    # ── the end ──────────────────────────────────────────────────────────────

    @rule()
    def all_is_well_again(self) -> None:
        for fake in self.lists.values():
            fake.away, fake.lag = False, NO_TIME
            fake.wrong_for, fake.wrong_until = NO_TIME, self.now
            fake.fail.clear()
        self.refuses = False
        self.sweeps(14)
        self.answers(completed=False)
        self.sweeps(3)
        assert not self._asked()
        for part, name in PARTS.items():
            task_id = self._open_reminder(part)
            if task_id is None:
                continue
            for entity_id in {self.shop, self.other} - {""}:
                if (task_id, entity_id) not in self.touched:
                    lines = [x for x in self._open(entity_id) if x["part"] == part]
                    assert lines, f"{name!r} is not on {entity_id}"


ShoppingSyncWorld.TestCase.settings = settings(
    max_examples=int(os.environ.get("HK_STATEFUL_EXAMPLES", "600")),
    stateful_step_count=30,
    deadline=None,
    derandomize=not os.environ.get("HK_STATEFUL_SEARCH"),
)
TestShoppingSyncWorld = ShoppingSyncWorld.TestCase


# ── fixed sequences ──────────────────────────────────────────────────────────
#
# The random search seldom gets to these in the time that CI has.


@pytest.fixture
def world():
    """List B has 1 line of a profile, 1 line of the other sync, and hides ticks."""
    world = ShoppingSyncWorld()
    world.start(two_way=True, vanish=True, drops_ticked=True, poll=False)
    yield world
    world.teardown()


@pytest.mark.parametrize("completed", [True, False])
@pytest.mark.parametrize("restarts", [True, False])
@pytest.mark.parametrize(("shape", "milk"), [("empty", False), ("new", True)])
def test_a_list_loses_the_lines_of_both_syncs(world, shape, milk, restarts, completed):
    world.is_empty_for_hours(entity_id=B, shape=shape, milk=milk, restarts=restarts)
    world.sweeps(3)
    assert list(world._asked()) == [B]
    world.answers(completed=completed)
    world.all_is_well_again()
    if completed:
        assert world._open_reminder("p1") is None
    else:
        assert [x["summary"] for x in world._open(B) if x["part"]] == [PARTS["p1"]]


def test_a_list_of_2_buy_tasks_loses_both(world):
    world.store._todo_list_items = {}
    world.gets_low(part="p2")
    world.sweeps(1)
    world.is_empty_for_hours(entity_id=B, shape="empty", milk=False, restarts=False)
    world.sweeps(3)
    assert len(world._asked()[B]) == 2
    world.all_is_well_again()


def test_an_option_goes_off_and_on_in_a_loss(world):
    world.is_empty_for_hours(entity_id=B, shape="new", milk=True, restarts=False)
    for on in (False, True):
        world.vanish = on
        world.entry.options = world._options()
        world.sync()
    world.sweeps(3)
    world.all_is_well_again()


def test_the_list_goes_away_in_a_loss(world):
    world.is_empty_for_hours(entity_id=B, shape="new", milk=True, restarts=False)
    for away in (True, False):
        world.goes_away_or_comes_back(entity_id=B, away=away)
        world.sweeps(2)
    world.all_is_well_again()


def test_1_line_that_a_person_ticks_off_completes_its_reminder(world):
    world.sweeps(1)
    line = next(line for line in world._open(B) if line["part"])
    line["status"] = DONE
    world._touch(B, line, buys=True)
    world.sweeps(3)
    assert world._asked() == {}
    assert world._open_reminder("p1") is None
