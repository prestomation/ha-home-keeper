"""Lines that are gone from 1 list that both syncs use (``todo_gone.py``).

The real drivers of both syncs run on the same fake list: 1 line of a task and 1 line of
a buy task. ``test_todo_list_sync.py`` has the rule for 1 sync.
"""

from __future__ import annotations

import asyncio
import os
import types
from datetime import timedelta

import hk_todo_gone as tg
import pytest
from fakes import FakeIssues, questions
from hypothesis import given, settings
from hypothesis import strategies as st
from test_shopping_sync import ORIGIN as BOUGHT
from test_shopping_sync import _buy_task, _plain_clock, shopping_sync  # noqa: F401
from test_todo_list_sync import (
    ISSUE,
    LIST,
    M1,
    NOW,
    ORIGIN,
    T1,
    _build,
    _FakeHass,
    _FakeStore,
    _item,
    _synced_profile,
    _task,
    _tracked,
    registry,  # noqa: F401
    todo_list_sync,
)

BUY = "asset1:part1"
BUY_NAME = "Buy Anode rod"


def _buy_line(**extra):
    line = {"entity_id": LIST, "summary": BUY_NAME, "uid": "b1", "task_id": "b"}
    return {BUY: {**line, **extra}}


class _World:
    """Both syncs on 1 list, at the same time."""

    def __init__(self, monkeypatch, **buy_line) -> None:
        self.uptime = 50.0
        clock = types.SimpleNamespace(monotonic=lambda: self.uptime)
        for module in (todo_list_sync, shopping_sync):
            monkeypatch.setattr(module, "time", clock)
        same = types.SimpleNamespace(effective_filter_tasks=lambda _hass, tasks: tasks)
        monkeypatch.setattr(shopping_sync, "notifier", same)
        self.issues = FakeIssues()
        monkeypatch.setattr(questions(), "ir", self.issues)
        self.store = _FakeStore({T1: _task(), "b": _buy_task("b")}, _tracked())
        self.store._shopping = _buy_line(**buy_line)
        self.hass = _FakeHass(lists={LIST: []})
        profile = _synced_profile(filt={"buy_tasks": "include"}, include_buy_tasks=True)
        self.tasks, coordinator = _build(self.hass, self.store, synced=[profile])
        self.buys = shopping_sync.ShoppingListSync(
            self.hass, self.tasks._entry, coordinator
        )

    def use_shopping_list(self):
        """The buy task is on the shopping list setting, not in the profile."""
        options = self.tasks._entry.options
        options["shopping_list_entity"] = LIST
        sync = options["profiles"][0]["sync"]
        sync["include_buy_tasks"] = False
        return sync

    def read(self, *items, seconds=300):
        """Both syncs read the list, and show that it has *items*."""
        self.uptime += seconds
        self.hass.services._lists[LIST] = list(items)
        for sync in (self.tasks, self.buys):
            asyncio.run(sync.async_sync(force=True))

    def answer(self, *, completed):
        for sync in (self.tasks, self.buys):
            asyncio.run(sync.async_answer(sync.async_asked(LIST), completed=completed))

    def question(self):
        issue = self.issues.open.get(ISSUE)
        return issue and issue["translation_placeholders"]["tasks"].split("\n")


TASK_LINE = _item()
BUY_LINE = _item(BUY_NAME, uid="b1")


def test_1_line_of_each_sync_asks_1_question(monkeypatch):
    """Each sync has only 1 line, so each one alone reads it as a check-off."""
    world = _World(monkeypatch)
    world.read(TASK_LINE, BUY_LINE)
    world.read()
    assert world.question() is None
    world.read()
    world.read(seconds=36000)
    assert world.store.completed == []
    assert world.question() == [f"- {BUY_NAME}", f"- {TASK_LINE['summary']}"]


@pytest.mark.parametrize("outage", [True, False])
def test_no_question_about_a_list_that_the_profile_left(monkeypatch, outage):
    world = _World(monkeypatch)
    world.read(TASK_LINE, BUY_LINE)
    for _ in range(2):
        world.read()
    assert len(world.question()) == 2
    error = RuntimeError("offline") if outage else None
    world.hass.services.get_items_error = error
    world.tasks._entry.options["profiles"][0]["sync"]["entity_id"] = "todo.other"
    world.read(seconds=0)
    assert world.question() is None
    assert world.store.completed == []


def test_the_answer_completes_the_tasks_of_both_syncs(monkeypatch):
    world = _World(monkeypatch)
    world.read(TASK_LINE, BUY_LINE)
    world.read()
    world.read()
    world.answer(completed=True)
    assert world.store.completed == [(T1, ORIGIN), ("b", BOUGHT)]
    assert world.question() is None


def test_put_back_adds_each_line_and_the_old_ones_go_when_they_return(monkeypatch):
    world = _World(monkeypatch)
    world.read(TASK_LINE, BUY_LINE)
    world.read()
    world.read()
    world.answer(completed=False)
    added = [d["item"] for s, d in world.hass.services.calls if s == "add_item"]
    assert sorted(added) == [BUY_NAME, TASK_LINE["summary"]]
    world.hass.services.calls.clear()
    new = [_item(uid="n1"), _item(BUY_NAME, uid="n2")]
    world.read(TASK_LINE, BUY_LINE, *new)
    world.read(TASK_LINE, BUY_LINE, *new)
    gone = {d["item"][0] for s, d in world.hass.services.calls if s == "remove_item"}
    assert gone == {TASK_LINE["uid"], "b1"}
    assert world.store.completed == []


def test_a_line_of_the_other_sync_is_proof(monkeypatch):
    world = _World(monkeypatch)
    world.read(TASK_LINE, BUY_LINE)
    world.read(TASK_LINE)
    world.read(TASK_LINE)
    assert world.store.completed == [("b", BOUGHT)]
    assert world.question() is None


def test_a_question_of_the_other_sync_makes_a_check_off_wait(monkeypatch):
    """The line of the task is marked, so the list proves nothing for the buy task."""
    world = _World(monkeypatch)
    entry = world.store._todo_list_items[f"{M1}:{T1}"]
    entry[tg.GONE_AT] = "2026-06-15T08:00:00-04:00"
    milk = _item("Milk", uid="m")
    world.read(milk, BUY_LINE)
    world.read(milk)
    world.read(milk)
    assert world.store.completed == []
    assert world.question() == [f"- {BUY_NAME}", f"- {TASK_LINE['summary']}"]


def test_an_unload_of_1_sync_keeps_the_question_of_the_other(monkeypatch):
    world = _World(monkeypatch)
    world.read(TASK_LINE, BUY_LINE)
    world.read()
    world.read()
    world.tasks._take_back_questions()
    world.buys._ask_user(world.store._shopping)
    assert world.question() == [f"- {BUY_NAME}"]
    world.buys._take_back_questions()
    assert world.question() is None


def test_a_list_that_shows_completed_items_buys_nothing_when_a_line_is_gone(
    monkeypatch,
):
    world = _World(monkeypatch)
    done = _item("Old", uid="old", status="completed")
    world.read(done, TASK_LINE, BUY_LINE)
    world.read(done, TASK_LINE, BUY_LINE)
    assert world.store.get_todo_lists() == {LIST: {"shows_completed": True}}
    world.read(done, TASK_LINE)
    world.read(done, TASK_LINE)
    assert world.store.completed == []
    assert world.store._shopping[BUY]["dismissed"] is True
    assert world.question() is None


def test_what_1_sync_learned_stays_while_the_other_one_uses_the_list(monkeypatch):
    world = _World(monkeypatch)
    world.store._todo_lists = {
        LIST: {"shows_completed": True},
        "todo.unused": {"shows_completed": True},
    }
    world.tasks._entry.options["profiles"] = []
    world.store._todo_list_items = {}
    asyncio.run(world.tasks.async_sync(force=True))
    assert world.store.get_todo_lists() == {LIST: {"shows_completed": True}}


def test_what_1_sync_learns_stays_when_the_other_one_writes_then(monkeypatch):
    """The sync of the buy tasks learns of a list during a write of the other sync."""
    world = _World(monkeypatch)
    learned = {LIST: {"shows_completed": True}}
    call = world.hass.services.async_call

    async def async_call(domain, service, data, **kwargs):
        if service == "add_item":
            world.store._todo_lists = learned
        return await call(domain, service, data, **kwargs)

    world.hass.services.async_call = async_call
    world.store._tasks["t2"] = _task("t2", name="Sweep the chimney")
    world.hass.services._lists[LIST] = [TASK_LINE, BUY_LINE]
    asyncio.run(world.tasks._sync_once(force=True))
    assert world.store.get_todo_lists() == learned


def test_a_failed_add_keeps_the_earlier_lines_of_a_buy_task(monkeypatch):
    world = _World(monkeypatch)
    world.read(TASK_LINE, BUY_LINE)
    world.read()
    world.read()
    world.hass.services.fail = {"add_item"}
    world.answer(completed=False)
    entry = world.store._shopping[BUY]
    assert (entry[tg.NOT_ADDED], entry["replaces"]) == (True, ["b1"])
    world.hass.services.fail = set()
    world.read()
    entry = world.store._shopping[BUY]
    assert tg.NOT_ADDED not in entry
    assert entry["replaces"] == ["b1"]


def test_an_item_that_came_in_the_loss_proves_nothing(monkeypatch):
    world = _World(monkeypatch)
    milk, bread = _item("Milk", uid="m"), _item("Bread", uid="n")
    world.read(TASK_LINE, BUY_LINE)
    world.read(milk)
    world.read(milk, bread)
    world.read(milk, bread)
    assert world.store.completed == []
    assert len(world.question()) == 2


def test_an_outage_in_the_loss_keeps_the_mark(monkeypatch):
    world = _World(monkeypatch)
    world.read(TASK_LINE, BUY_LINE)
    world.read()
    world.hass.services.get_items_error = RuntimeError("offline")
    world.read()
    assert tg.GONE_AT in world.store._shopping[BUY]
    world.hass.services.get_items_error = None
    # Only the line of the task is back. That is no proof for the buy task.
    world.read(TASK_LINE)
    world.read(TASK_LINE)
    assert world.store.completed == []
    assert world.question() == [f"- {BUY_NAME}"]


def test_an_outage_keeps_the_proof(monkeypatch):
    world = _World(monkeypatch)
    milk = _item("Milk", uid="m")
    world.read(milk, TASK_LINE, BUY_LINE)
    world.read(milk)
    world.hass.services.get_items_error = RuntimeError("offline")
    world.read(milk)
    world.hass.services.get_items_error = None
    world.read(milk)
    world.read(milk)
    assert world.store.completed == [(T1, ORIGIN), ("b", BOUGHT)]


def test_an_outage_makes_no_proof_of_an_item_that_came_in_the_loss(monkeypatch):
    world = _World(monkeypatch)
    milk = _item("Milk", uid="m")
    world.read(TASK_LINE, BUY_LINE)
    world.read(milk)
    world.hass.services.get_items_error = RuntimeError("offline")
    world.read(milk)
    world.hass.services.get_items_error = None
    world.store._todo_list_items = {}
    world.store._shopping |= {"asset1:p2": {**_buy_line(uid="b2")[BUY]}}
    world.store._shopping[BUY].pop(tg.GONE_AT)
    world.read(milk)
    world.read(milk)
    assert ("b", BOUGHT) not in world.store.completed


def test_a_bound_line_keeps_the_uids_of_its_earlier_lines(monkeypatch):
    world = _World(monkeypatch, replaces=["old"])
    world.read(TASK_LINE, BUY_LINE)
    assert world.store._shopping[BUY]["replaces"] == ["old"]


def test_a_line_that_a_person_took_off_stays_off(monkeypatch):
    """It went while that did not mean "bought", so it never counts later."""
    world = _World(monkeypatch, dismissed=True)
    world.read(TASK_LINE)
    world.read(TASK_LINE)
    assert world.store.completed == []
    assert world.store._shopping[BUY]["dismissed"] is True


@pytest.mark.parametrize(
    ("entry", "counts"),
    [
        ({"uid": "gone"}, True),
        ({"uid": None, "summary": "Not there"}, True),
        ({"uid": "here"}, False),
        ({"uid": None, "summary": "Here"}, False),
        ({"uid": "gone", "dismissed": True}, False),
        ({"uid": None, "summary": "Late", "added_at": "2026-06-15T09:00:00"}, False),
        ({"uid": None, "summary": "Not there", tg.NOT_ADDED: True}, False),
        ({"uid": "gone", "entity_id": "todo.unread"}, False),
    ],
)
def test_lines_gone(entry, counts):
    tracked = {"k": {"entity_id": LIST, "summary": "Other", **entry}}
    gone = tg.lines_gone(tracked, {LIST: [_item("Here", uid="here")]})
    assert gone == ({LIST: [tracked["k"]]} if counts else {})


def test_a_buy_task_goes_only_after_a_new_answer_of_the_list(monkeypatch):
    """A list that gives an old answer from memory proves nothing."""
    world = _World(monkeypatch)
    world.use_shopping_list()
    world.read(TASK_LINE, BUY_LINE)
    world.read(TASK_LINE)
    assert world.hass.services.refreshes == []
    world.hass.services.on_refresh = lambda _entity_id: False
    world.read(TASK_LINE)
    assert world.hass.services.refreshes == [LIST]
    assert "dismissed" not in world.store._shopping[BUY]
    world.hass.services.on_refresh = lambda _entity_id: True
    world.read(TASK_LINE)
    world.read(TASK_LINE)
    assert world.store._shopping[BUY]["dismissed"] is True
    world.hass.services.refreshes.clear()
    world.read(TASK_LINE)
    assert world.hass.services.refreshes == []


def test_a_mark_stays_while_the_option_is_off(monkeypatch):
    """The buy task of the shopping list means nothing when it is gone, so it counts
    only for a short time. The line of the task must not complete it after that."""
    world = _World(monkeypatch)
    sync = world.use_shopping_list()
    world.read(TASK_LINE, BUY_LINE)
    for _ in range(3):
        world.read()
    assert world.store._shopping[BUY]["dismissed"] is True
    world.hass.services.get_items_error = RuntimeError("offline")
    for on in (False, True):
        sync["vanish_as_completed"] = on
        world.read()
    world.hass.services.get_items_error = None
    for _ in range(3):
        world.read()
    assert world.store.completed == []
    assert world.question() == [f"- {TASK_LINE['summary']}"]


@pytest.mark.parametrize("added_at", ["2026-06-01T00:00:00-04:00", NOW.isoformat()])
def test_a_buy_task_whose_line_never_came_counts_for_nothing(monkeypatch, added_at):
    world = _World(monkeypatch, uid=None, added_at=added_at)
    world.read(TASK_LINE)
    for _ in range(2):
        world.read()
    assert world.store.completed == [(T1, ORIGIN)]
    assert world.question() is None


def test_2_lines_with_the_same_text_are_2_lines():
    """The line that is there is the one of the entry with its uid."""
    first = {"entity_id": LIST, "summary": "Here", "uid": None}
    tracked = {"a": first, "b": {**first, "uid": "here"}}
    found = tg.lines_gone(tracked, {LIST: [_item("Here", uid="here")]})
    assert found == {LIST: [first]}


class _Home(_World):
    """Both syncs on a list that keeps what they write. No person checks off a line."""

    def __init__(self, monkeypatch, tasks: int, *, shopping_list: bool) -> None:
        super().__init__(monkeypatch)
        self.now = NOW
        for module in (todo_list_sync, shopping_sync):
            clock = types.SimpleNamespace(now=lambda: self.now)
            monkeypatch.setattr(module, "dt_util", clock)
        if tasks == 2:
            self.store._tasks["t2"] = _task("t2", name="Sweep the chimney")
        self.sync = self.tasks._entry.options["profiles"][0]["sync"]
        if shopping_list:
            self.use_shopping_list()
        self.lost: list[dict] = []
        self.uids = 0
        self.lines = [TASK_LINE, BUY_LINE]
        self._serve()
        for _ in range(2):
            self.passes(300)

    def _serve(self) -> None:
        services = self.hass.services
        services._lists[LIST] = self.lines
        call = services.async_call

        async def async_call(domain, service, data, **kwargs):
            answer = await call(domain, service, data, **kwargs)
            if service == "add_item":
                self.adds(data["item"])
            elif service == "remove_item":
                items = data["item"]
                gone = items if isinstance(items, list) else [items]
                self.lines[:] = [x for x in self.lines if x["uid"] not in gone]
            return answer

        services.async_call = async_call

    def adds(self, summary: str) -> None:
        self.uids += 1
        self.lines.append(_item(summary, uid=f"new{self.uids}"))

    def passes(self, seconds: int) -> None:
        self.uptime += seconds
        self.now += timedelta(seconds=seconds)
        for sync in (self.tasks, self.buys):
            asyncio.run(sync.async_sync(force=True))

    def step(self, name: str) -> None:
        options = self.tasks._entry.options
        if name == "lose":
            # 1 line that goes reads as a check-off, so the list must have 2 or more.
            store = self.store
            entries = [*store._todo_list_items.values(), *store._shopping.values()]
            if len({x["uid"] for x in self.lines} & {e["uid"] for e in entries}) > 1:
                self.lost, self.lines[:] = list(self.lines), []
        elif name == "come back":
            self.lines.extend(self.lost)
            self.lost = []
        elif name in ("offline", "online"):
            error = RuntimeError(name) if name == "offline" else None
            self.hass.services.get_items_error = error
        elif name == "milk":
            self.adds("Milk")
        elif name == "restart":
            self.uptime = 10.0
            entry, coordinator = self.tasks._entry, self.tasks._coordinator
            self.tasks = todo_list_sync.TodoListSync(self.hass, entry, coordinator)
            self.buys = shopping_sync.ShoppingListSync(self.hass, entry, coordinator)
            self.tasks._started = self.buys._started = True
        elif name == "shopping list":
            on = options.get("shopping_list_entity")
            options["shopping_list_entity"] = "" if on else LIST
        else:
            self.sync[name] = not self.sync[name]


_STEPS = [
    "lose",
    "come back",
    "offline",
    "online",
    "milk",
    "restart",
    "shopping list",
    "vanish_as_completed",
    "two_way",
    "include_buy_tasks",
]


@settings(
    # Fixed in CI. ``HK_STATEFUL_EXAMPLES`` lets a developer search longer by hand.
    max_examples=int(os.environ.get("HK_STATEFUL_EXAMPLES", "150")),
    derandomize=not os.environ.get("HK_STATEFUL_SEARCH"),
    deadline=None,
)
@given(
    tasks=st.sampled_from([1, 2]),
    shopping_list=st.booleans(),
    steps=st.lists(
        st.tuples(st.sampled_from(_STEPS), st.sampled_from([0, 300, 4000])),
        max_size=14,
    ),
)
def test_no_person_did_something_so_nothing_is_completed(tasks, shopping_list, steps):
    with pytest.MonkeyPatch.context() as monkeypatch:
        home = _Home(monkeypatch, tasks, shopping_list=shopping_list)
        for name, seconds in steps:
            home.step(name)
            home.passes(seconds)
            home.passes(0)
            assert home.store.completed == []
