"""Lines that are gone from a list that both syncs use.

The real drivers run on the same fake list: 1 line of a task, which a profile syncs, and
1 line of a buy task, which the shopping list setting puts there. A missing buy task
never counts as bought, but it counts as a line that the list lost.
``test_todo_list_sync.py`` has the rule for 1 sync.
"""

from __future__ import annotations

import asyncio
import os
import types
from datetime import timedelta

import hk_todo_items as ti
import pytest
from fakes import FakeIssues
from hypothesis import given, settings
from hypothesis import strategies as st
from test_shopping_sync import _buy_task, shopping_sync
from test_todo_list_sync import (
    ISSUE,
    LIST,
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
TASK_LINE = _item()
BUY_LINE = _item(BUY_NAME, uid="b1")


class _World:
    """Both syncs on 1 list, at the same time."""

    def __init__(self, monkeypatch, **buy_line) -> None:
        self.uptime = 50.0
        clock = types.SimpleNamespace(monotonic=lambda: self.uptime)
        for module in (todo_list_sync, shopping_sync):
            monkeypatch.setattr(module, "time", clock)
        self.issues = FakeIssues()
        monkeypatch.setattr(todo_list_sync, "ir", self.issues)
        self.store = _FakeStore({T1: _task(), "b": _buy_task("b")}, _tracked())
        line = {"entity_id": LIST, "summary": BUY_NAME, "uid": "b1"}
        self.store._shopping = {BUY: {**line, **buy_line}}
        self.hass = _FakeHass(lists={LIST: []})
        self.tasks, coordinator = _build(
            self.hass, self.store, synced=[_synced_profile()]
        )
        self.tasks._entry.options["shopping_list_entity"] = LIST
        self.buys = shopping_sync.ShoppingListSync(
            self.hass, self.tasks._entry, coordinator
        )

    def read(self, *items, seconds=300):
        """Both syncs read the list, and show that it has *items*."""
        self.uptime += seconds
        self.hass.services._lists[LIST] = list(items)
        for sync in (self.tasks, self.buys):
            asyncio.run(sync.async_sync(force=True))

    def question(self):
        issue = self.issues.open.get(ISSUE)
        return issue and issue["translation_placeholders"]["tasks"]


def test_1_task_and_1_buy_task_that_are_gone_ask_about_the_task(monkeypatch):
    world = _World(monkeypatch)
    world.read(TASK_LINE, BUY_LINE)
    world.read()
    assert world.question() is None
    world.read()
    world.read(seconds=36000)
    assert world.store.completed == []
    assert world.question() == f"- {TASK_LINE['summary']}"


def test_the_order_of_the_reads_does_not_matter(monkeypatch):
    world = _World(monkeypatch)
    world.read(TASK_LINE, BUY_LINE)
    for _ in range(3):
        world.uptime += 300
        world.hass.services._lists[LIST] = []
        for sync in (world.buys, world.tasks):
            asyncio.run(sync.async_sync(force=True))
    assert world.store.completed == []
    assert world.question() is not None


def test_a_line_that_is_still_there_is_proof(monkeypatch):
    world = _World(monkeypatch)
    world.read(TASK_LINE, BUY_LINE)
    world.read(BUY_LINE)
    world.read(BUY_LINE)
    assert world.store.completed == [(T1, ORIGIN)]
    assert world.question() is None


def test_a_buy_task_that_a_person_took_off_earlier_does_not_count(monkeypatch):
    world = _World(monkeypatch)
    for _ in range(3):
        world.read(TASK_LINE)
    assert world.store._shopping[BUY]["dismissed"] is True
    world.read()
    world.read()
    assert world.store.completed == [(T1, ORIGIN)]
    assert world.question() is None


def test_a_buy_task_that_comes_back_counts_again(monkeypatch):
    world = _World(monkeypatch, dismissed=True)
    world.read(TASK_LINE, BUY_LINE)
    assert "dismissed" not in world.store._shopping[BUY]
    world.read()
    world.read()
    assert world.store.completed == []
    assert world.question() is not None


def test_a_buy_task_goes_only_after_a_new_answer_of_the_list(monkeypatch):
    """A list that gives an old answer from memory proves nothing."""
    world = _World(monkeypatch)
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
    """The buy task counts only for a short time. The task must not complete then."""
    world = _World(monkeypatch)
    sync = world.tasks._entry.options["profiles"][0]["sync"]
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
    assert world.question() is not None


@pytest.mark.parametrize("added_at", ["2026-06-01T00:00:00-04:00", NOW.isoformat()])
def test_a_buy_task_whose_line_never_came_counts_for_nothing(monkeypatch, added_at):
    world = _World(monkeypatch, uid=None, added_at=added_at)
    world.read(TASK_LINE)
    world.read()
    world.read()
    assert world.store.completed == [(T1, ORIGIN)]


@pytest.mark.parametrize(
    ("entry", "count"),
    [
        ({"uid": "gone"}, 1),
        ({"uid": None, "summary": "Not there"}, 1),
        ({"uid": "here"}, 0),
        ({"uid": None, "summary": "Here"}, 0),
        ({"uid": "gone", "dismissed": True}, 0),
        ({"uid": None, "summary": "Late", "added_at": "2026-06-15T09:00:00"}, 0),
        ({"uid": "gone", "entity_id": "todo.unread"}, 0),
    ],
)
def test_lines_gone(entry, count):
    tracked = {"k": {"entity_id": LIST, "summary": "Other", **entry}}
    gone = ti.lines_gone(tracked, {LIST: [_item("Here", uid="here")]})
    assert gone == ({LIST: 1} if count else {})


def test_2_lines_with_the_same_text_are_2_lines():
    """The line that is there is the one of the entry with its uid."""
    first = {"entity_id": LIST, "summary": "Here", "uid": None}
    here = {LIST: [_item("Here", uid="here")]}
    assert ti.lines_gone({"a": first, "b": {**first, "uid": "here"}}, here) == {LIST: 1}
    assert ti.lines_gone({"a": first, "b": first}, here) == {LIST: 1}
    assert ti.lines_gone(
        {"a": {**first, "uid": "x"}, "b": {**first, "uid": "y"}}, {LIST: []}
    ) == {LIST: 2}


class _Home(_World):
    """Both syncs on a list that keeps what they write. No person checks off a line."""

    def __init__(self, monkeypatch, tasks: int) -> None:
        super().__init__(monkeypatch)
        self.now = NOW
        for module in (todo_list_sync, shopping_sync):
            clock = types.SimpleNamespace(now=lambda: self.now)
            monkeypatch.setattr(module, "dt_util", clock)
        if tasks == 2:
            self.store._tasks["t2"] = _task("t2", name="Sweep the chimney")
        self.sync = self.tasks._entry.options["profiles"][0]["sync"]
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
]


@settings(
    # Fixed in CI. ``HK_STATEFUL_EXAMPLES`` lets a developer search longer by hand.
    max_examples=int(os.environ.get("HK_STATEFUL_EXAMPLES", "150")),
    derandomize=not os.environ.get("HK_STATEFUL_SEARCH"),
    deadline=None,
)
@given(
    tasks=st.sampled_from([1, 2]),
    steps=st.lists(
        st.tuples(st.sampled_from(_STEPS), st.sampled_from([0, 300, 4000])),
        max_size=14,
    ),
)
def test_no_person_did_something_so_nothing_is_completed(tasks, steps):
    with pytest.MonkeyPatch.context() as monkeypatch:
        home = _Home(monkeypatch, tasks)
        for name, seconds in steps:
            home.step(name)
            home.passes(seconds)
            home.passes(0)
            assert home.store.completed == []
