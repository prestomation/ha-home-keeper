"""Lines that are gone from 1 list that both syncs use (``todo_gone.py``).

The real drivers of both syncs run on the same fake list: 1 line of a task and 1 line of
a buy task. ``test_todo_list_sync.py`` has the rule for 1 sync.
"""

from __future__ import annotations

import asyncio
import types

import hk_todo_gone as tg
import pytest
from fakes import FakeIssues, questions
from test_shopping_sync import ORIGIN as BOUGHT
from test_shopping_sync import _buy_task, _plain_clock, shopping_sync  # noqa: F401
from test_todo_list_sync import (
    ISSUE,
    LIST,
    M1,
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
        ({"uid": None, "summary": "Not there", tg.NOT_ADDED: True}, False),
        ({"uid": "gone", "entity_id": "todo.unread"}, False),
    ],
)
def test_lines_gone(entry, counts):
    tracked = {"k": {"entity_id": LIST, "summary": "Other", **entry}}
    gone = tg.lines_gone(tracked, {LIST: [_item("Here", uid="here")]})
    assert gone == ({LIST: [tracked["k"]]} if counts else {})
