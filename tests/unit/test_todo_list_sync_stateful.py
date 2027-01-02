"""The profile sync against lists that misbehave: the state machine.

The real driver (``todo_list_sync.TodoListSync``) runs against 2 fake lists and real
tasks. In any order, people tick, delete, rename and write lines. The lists go away,
come back, give no items or only some of them for some minutes, give an old answer from
memory, show a new line late, and fail a read, a refresh or a change. Home Keeper
restarts, completes a task itself, and gets another list for the profile. The machine
checks:

1. **No completion without an action of a person.** A task completes from a list only
   if a person ticked its line there, deleted it where that means "done", or answered
   the question of Home Keeper. This also holds for a list that is empty for hours by
   mistake, if 2 or more lines were open.
2. Home Keeper never puts a second open line for a task on a list. When the lists behave
   again, a task has at most 1 open line of the lines that Home Keeper ever knew.
3. When the lists behave again, each check-off has completed its task 1 time, and the
   list of the profile has each task.

A wrong read just before an add hides the ticked line of the last time. If a person then
deletes or renames the new line before Home Keeper saw it, that old tick counts. The
machine reads this as an action of that person.

A list can show a line from memory after a person deleted it. If Home Keeper sees that
line for the first time then, the "late" deletion counts, also after a completion in
Home Keeper.

Wrong answers last for less than 5 minutes, because that is the limit of the rule
(``todo_items.hold_absent``): a server that shows nothing for 5 minutes reads as empty.
A list that is wrong for longer is one that the person leaves for the other list.

Run just these: `pytest tests/unit -m property`.
"""

from __future__ import annotations

import asyncio
import logging
import os
import sys
import types
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Any

import hk_models as models
import hk_recurrence as recurrence
import hk_todo_list as tm
import pytest
from fakes import FakeIssues, questions
from hypothesis import settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, initialize, precondition, rule
from test_todo_list_sync import (
    ALL_FEATURES,
    ORIGIN,
    _FakeCoordinator,
    _FakeStore,
    _synced_profile,
    todo_list_sync,
)

pytestmark = pytest.mark.property

A, B = "todo.family", "todo.chores"
NAMES = ("Water plants", "Clean filter", "Check smoke alarm")
SENSOR = "Change the battery"
COMPANION_MANAGED_BY = {"integration": "home_keeper", "completion_blocked": True}
START = datetime(2026, 6, 15, 9, 0, tzinfo=timezone(timedelta(hours=-4)))
# The registry entry of a list of another integration.
OTHERS = types.SimpleNamespace(
    domain="todo", platform="local_todo", unique_id="x", config_entry_id="c"
)
SWEEP, POLL = timedelta(minutes=5), timedelta(minutes=30)
NO_TIME = timedelta(0)
# What can fail 1 time. "silent" is a refresh that fails with no error, each time.
SERVICES = (
    "add_item",
    "remove_item",
    "update_item",
    "get_items",
    "update_entity",
    "silent",
    "no adds",
)
OPEN, DONE = tm.STATUS_NEEDS_ACTION, tm.STATUS_COMPLETED


# What a wrong answer shows of the lines. Each one can also be right by chance.
SHAPES: dict[str, Callable[[list[Any]], list[Any]]] = {
    "empty": lambda shown: [],
    "each second": lambda shown: shown[1::2],
    "the others": lambda shown: shown[::2],
    "first only": lambda shown: shown[:1],
    "first page": lambda shown: shown[: len(shown) // 2],
    "last only": lambda shown: shown[-1:],
}


class _List:
    """1 list of another integration, and what goes wrong with it.

    With *poll*, its entity asks the server only each 30 minutes, and ``get_items``
    gives what it has in memory. With *skips*, it asks only "did something change?",
    and does a full read after 3 times "no", as CalDAV does.
    """

    def __init__(self, *, drops_ticked: bool, poll: bool, skips: bool) -> None:
        self.lines: list[dict[str, Any]] = []
        self.drops_ticked = drops_ticked
        self.away = False
        # The server gives wrong answers, 1 of ``SHAPES``: for this time from the next
        # question, and until this moment.
        self.shape, self.wrong_for, self.wrong_until = "empty", NO_TIME, START
        # The last answer that Home Keeper got was wrong.
        self.was_wrong = False
        self.newest = 0
        self.some: set[str] = set()
        self.lag = NO_TIME
        self.fail: set[str] = set()
        self.poll, self.skips = poll, skips
        self.memory: tuple[list[dict[str, Any]], bool] = ([], False)
        self.read_at: datetime | None = None
        self.skips_left, self.known = 0, ""
        # Home Assistant moves this when the entity reports its state.
        self.reported = 0

    def ask_server(self, now: datetime) -> None:
        truth = [
            {k: line[k] for k in ("uid", "summary", "status", "due", "description")}
            for line in self.lines
            if line["shows_at"] <= now
            and not (self.drops_ticked and line["status"] == DONE)
        ]
        if self.skips and self.skips_left and repr(truth) == self.known:
            self.skips_left -= 1
            self.read_at = now
            return
        self.skips_left, self.known = 3, repr(truth)
        if self.wrong_for:
            self.wrong_for, self.wrong_until = NO_TIME, now + self.wrong_for
        answer = truth
        if now < self.wrong_until:
            # A list that lost its items can still show the lines that are newer.
            new = [item for item in truth if int(item["uid"][1:]) > self.newest]
            some = [item for item in truth if item["uid"] in self.some]
            answer = {"new": new, "some": some}.get(self.shape)
            if answer is None:
                answer = SHAPES[self.shape](truth)
        self.memory, self.read_at = (answer, answer != truth), now

    def read(self, now: datetime) -> list[dict[str, Any]]:
        if not self.poll or self.read_at is None or now - self.read_at >= POLL:
            # The scheduled read. A list with no poll gets each change at once.
            self.skips_left = self.skips_left if self.poll else 0
            self.ask_server(now)
        answer, self.was_wrong = self.memory
        return [dict(item) for item in answer]


class _Services:
    """The ``todo`` services over the fake lists."""

    def __init__(self, world: TodoListSyncWorld) -> None:
        self._world = world

    async def async_call(self, _domain, service, data, **_kwargs):
        world = self._world
        entity_id = data["entity_id"]
        fake = world.lists[entity_id]
        if service == "update_entity" and "silent" in fake.fail:
            # Home Assistant only logs the error. The entity reports no state.
            return None
        if service == "add_item" and "no adds" in fake.fail:
            raise RuntimeError("the list takes no new items")
        if service in fake.fail:
            fake.fail.discard(service)
            raise RuntimeError("the service of the list failed")
        if service == "get_items":
            return {entity_id: {"items": fake.read(world.now)}}
        if service == "update_entity":
            fake.ask_server(world.now)
            fake.reported += 1
            return None
        if service == "add_item":
            world.write_line(
                entity_id, data["item"], ours=True, due=data.get("due_date")
            )
        elif service == "remove_item":
            fake.lines = [line for line in fake.lines if line["uid"] != data["item"][0]]
        else:
            line = next(line for line in fake.lines if line["uid"] == data["item"])
            line["status"] = data.get("status", line["status"])
            if line["status"] == DONE:
                # The task starts again, so the next add is a first add.
                for other in fake.lines:
                    if other.get("task") == line.get("task"):
                        other["empty_until"] = world.now
            line["summary"] = data.get("rename", line["summary"])
            line["due"] = data.get("due_date", line["due"])
        # A list reads itself again after a change that came from Home Assistant.
        fake.skips_left = 0
        fake.ask_server(world.now)
        return None


class _LoudLog(logging.Logger):
    """The driver logs the error of a pass and goes on. Here it fails the test."""

    def exception(self, *_args: Any, **_kwargs: Any) -> None:
        # The driver calls this in its except block.
        raise


class _Driver(todo_list_sync.TodoListSync):
    _logger = _LoudLog("test")

    @property
    def _issues(self) -> set[str]:
        """The lists with an open question."""
        return {entity_id for entity_id in (A, B) if self.async_asked(entity_id)}


class _Store(_FakeStore):
    """Real completions, each one checked against what people did."""

    world: TodoListSyncWorld

    async def complete_task(self, task_id, completed_at=None, *, origin=None):
        assert origin == ORIGIN
        name = self._tasks[task_id]["name"]
        if not self.world.acts.pop(task_id, None):
            assert task_id in self.world.late, f"nobody completed {name!r}"
            self.world.late.discard(task_id)
        self.world.finish(task_id, completed_at)
        return {}


class TodoListSyncWorld(RuleBasedStateMachine):
    """1 profile, 3 tasks, 2 lists, and the people who use them."""

    @initialize(
        two_way=st.sampled_from([True, True, False]),
        vanish=st.sampled_from([True, True, False]),
        drops_ticked=st.booleans(),
        poll=st.booleans(),
        skips=st.booleans(),
        tasks=st.sampled_from([1, 2, 3, 3, 3]),
        sensor=st.booleans(),
    )
    def start(
        self,
        two_way: bool,
        vanish: bool,
        drops_ticked: bool,
        poll: bool,
        skips: bool,
        tasks: int,
        sensor: bool,
    ) -> None:
        self.now, self.uptime = START, 50.0
        self.two_way, self.vanish = two_way, vanish
        self.lists = {
            k: _List(drops_ticked=drops_ticked, poll=poll, skips=skips) for k in (A, B)
        }
        self.target = A
        self.made = 0
        self.broken: list[str] = []
        # The uids of the lines that Home Keeper must be able to find again.
        self.known: set[str] = set()
        # Each task that a person completed on a list since its last completion.
        self.acts: dict[str, bool] = {}
        # The tasks with such an action that Home Keeper can see too late: see "late".
        self.late: set[str] = set()
        # The tasks that must complete because of that, when the lists behave again.
        self.expected: set[str] = set()
        # Fixed ids: the planner goes through them in order.
        self.tasks: dict[str, dict[str, Any]] = {}
        for number, name in enumerate(NAMES[:tasks]):
            spec = {"name": name, "interval": 3, "unit": "days"}
            task = {**models.build_task(spec, now=START), "id": f"t{number}"}
            self.tasks[task["id"]] = task
        if sensor:
            # Only its sensor completes it, so a tick on its line does nothing.
            spec = {"name": SENSOR, "interval": 3, "unit": "days"}
            task = {**models.build_task(spec, now=START), "id": "sensor"}
            self.tasks["sensor"] = {**task, "managed_by": COMPANION_MANAGED_BY}
        self.all_tasks = dict(self.tasks)
        self.by_name = {task["name"]: task["id"] for task in self.tasks.values()}
        self.store = _Store(self.tasks)
        self.store.world = self
        module, driver = todo_list_sync, sys.modules["hk.todo_sync_driver"]
        sibling = sys.modules["hk.shopping_sync"]
        self._saved = [
            (module, "dt_util", module.dt_util),
            (module, "time", module.time),
            (questions(), "ir", questions().ir),
            (sibling, "er", sibling.er),
            (driver, "er", driver.er),
        ]
        module.dt_util = types.SimpleNamespace(now=lambda: self.now)
        module.time = types.SimpleNamespace(monotonic=lambda: self.uptime)
        sibling.er = driver.er = types.SimpleNamespace(
            async_get=lambda _hass: types.SimpleNamespace(
                entities=dict.fromkeys((A, B), OTHERS)
            )
        )
        self.restart()
        self.sync()

    def teardown(self) -> None:
        for module, name, value in getattr(self, "_saved", []):
            setattr(module, name, value)

    # ── the world ────────────────────────────────────────────────────────────

    def _state(self, entity_id: str) -> Any:
        return types.SimpleNamespace(
            state="unavailable" if self.lists[entity_id].away else "0",
            attributes={"supported_features": ALL_FEATURES},
            last_reported=self.lists[entity_id].reported,
            name=entity_id,
        )

    def write_line(
        self, entity_id: str, name: str, *, ours: bool, due: str | None = None
    ) -> None:
        fake = self.lists[entity_id]
        task_id = self.by_name.get(name)
        same = [line for line in self._open(entity_id) if line["task"] == task_id]
        if ours:
            twins = [line for line in same if line["ours"] and not line["unsure"]]
            if twins:
                # The driver survives each error of a list, so ``sync`` raises it.
                self.broken.append(f"a second line for {name!r} on {entity_id}")
            held = any(line["empty_until"] > self.now for line in same)
            if held and not fake.memory[0]:
                self.broken.append(f"{name!r} is added again to an empty list")
        if same or not ours:
            # The text can find the other line, so the first one is not "gone".
            self.expected.discard(task_id)
        self.made += 1
        if ours:
            # It looks for the new line by its text, so it must find this one later. A
            # new line that it never saw before this one is lost for it.
            if all(line["uid"] in self.known for line in same):
                self.known.add(f"u{self.made}")
            self.known -= {line["uid"] for line in same if not line["seen"]}
        # An empty list reads the same as a wrong answer, but the new line is hidden.
        wrong = fake.was_wrong or fake.wrong_until > self.now
        fake.lines.append(
            {
                "uid": f"u{self.made}",
                "summary": name,
                "status": OPEN,
                "due": due,
                "description": "",
                "task": task_id,
                "ours": ours,
                # Home Keeper has only the text to find a line by until it saw the
                # line once. So a person who renames it, or who wrote the same text
                # on a list that a wrong read hid, can cause another one.
                # The read before the add was wrong, so it hid older lines as well.
                "blind": ours and fake.was_wrong,
                # A list with no items gets a repeated add only after a day.
                "seen": False,
                "empty_until": self.now + timedelta(hours=23 if ours else 0),
                "unsure": bool(same) or (ours and wrong),
                "shows_at": self.now + (fake.lag if ours else timedelta(0)),
            }
        )

    def finish(self, task_id: str, at: datetime | None = None) -> None:
        recurrence.apply_completion(
            self.all_tasks[task_id], at or self.now, now=self.now
        )
        self.acts.pop(task_id, None)
        self.expected.discard(task_id)

    def _open(self, entity_id: str) -> list[dict[str, Any]]:
        return [line for line in self.lists[entity_id].lines if line["status"] == OPEN]

    def _visible(self) -> list[tuple[str, dict[str, Any]]]:
        """The lines that a person can see in the to-do app: all of them."""
        return [(k, line) for k in (A, B) for line in self._open(k) if line["task"]]

    def _act(self, task_id: str) -> None:
        if self.two_way:
            self.acts[task_id] = True
            # Known limit: after a check-off, the earlier lines of the task can stay.
            entry = self.store.get_todo_list_items().get(f"m1:{task_id}", {})
            self.known -= set(entry.get("replaces", ()))

    def _expect(self, entity_id: str, line: dict[str, Any], *, gone: bool) -> None:
        """Home Keeper knows this line, so what a person did to it must arrive."""
        task_id = line["task"]
        if task_id not in self.tasks or task_id == "sensor":
            return
        entry = self.store.get_todo_list_items().get(tm.sync_key("m1", task_id), {})
        known = entry.get("uid") == line["uid"] and entity_id == self.target
        alone = [x["task"] for x in self._open(entity_id)].count(task_id) == 0
        done = tm.completed_since(
            entry.get("last_completed"), self.tasks[task_id]["last_completed"]
        )
        other = entry.get("uid") != line["uid"]
        if (other or entry.get("adopted")) and self.lists[entity_id].poll:
            # It can adopt the line again from memory, as an open one.
            self.late.add(task_id)
        # On a list that shows ticked lines, a line that is gone was not ticked.
        hides = self.vanish and self.lists[entity_id].drops_ticked
        # A line that a list hid for hours can have another line in its place.
        means_done = hides or not (gone or line["unsure"])
        if self.two_way and means_done and known and alone and not done:
            self.expected.add(task_id)

    # ── Home Keeper ──────────────────────────────────────────────────────────

    def sync(self) -> None:
        asyncio.run(self.driver.async_sync(force=True))
        assert self.broken == []
        for key, entry in self.store.get_todo_list_items().items():
            if entry["uid"] and entry["uid"] not in self.known:
                # It found a lost line by the text, and not the line that it added last.
                self.known -= {
                    line["uid"]
                    for _, line in self._visible()
                    if key == f"m1:{line['task']}" and not line["seen"]
                }
            # An adopted line is the line of a person for Home Keeper.
            if entry.get("adopted"):
                self.known.discard(entry["uid"])
            else:
                self.known.add(entry["uid"])
        for _, line in self._visible():
            entry = self.store.get_todo_list_items().get(f"m1:{line['task']}", {})
            if entry.get("uid"):
                # It found a line of this task, so the next add is a first add.
                line["empty_until"] = self.now
                line["seen"] |= entry["uid"] == line["uid"]
        for entity_id in self.store.get_todo_lists():
            assert not self.lists[entity_id].drops_ticked
        for entity_id in self.driver._issues:
            assert entity_id == self.target, "an answer can do nothing"

    def _answer(self, *, completed: bool, shown: frozenset[str] | None = None) -> None:
        """A person answers each question, or the one that showed them these tasks."""
        for entity_id in sorted(self.driver._issues):
            before = set(self.acts)
            keys = shown or self.driver.async_asked(entity_id)
            asked = [key.removeprefix("m1:") for key in sorted(keys)]
            fake = self.lists[entity_id]
            there = {line["uid"] for line in self._open(entity_id)}
            if fake.wrong_until > self.now or fake.wrong_for:
                there.clear()
            for task_id in asked:
                entry = self.store.get_todo_list_items()[tm.sync_key("m1", task_id)]
                if completed and entry["uid"] not in there:
                    self._act(task_id)
                    # The line is done for Home Keeper, also if it comes back later.
                    self.known -= {entry["uid"], *entry.get("replaces", ())}
                else:
                    self.expected.discard(task_id)
            # The list can show the old lines again later.
            for line in self.lists[entity_id].lines:
                line["unsure"] = True
            asyncio.run(self.driver.async_answer(keys, completed=completed))
            assert self.broken == []
            if not keys & self.driver._answers.keys():
                # It counts only for the lines that were still gone.
                for task_id in set(asked) - before:
                    self.acts.pop(task_id, None)

    @precondition(lambda self: self.target in self.driver._issues)
    @rule(entity_id=st.sampled_from([A, B, ""]), away=st.booleans(), back=st.booleans())
    def leaves_a_list_with_a_question(
        self, entity_id: str, away: bool, back: bool
    ) -> None:
        old = self.target
        self.lists[old].away = away
        self.sync()
        self.another_list(entity_id)
        if back:
            self.lists[old].away = False
            self.sweeps(2)

    @precondition(lambda self: self.driver._issues)
    @rule(completed=st.booleans())
    def answers(self, completed: bool) -> None:
        self._answer(completed=completed)

    @precondition(lambda self: self.driver._issues)
    @rule()
    def nobody_answers_for_days(self) -> None:
        for _ in range(3):
            self._wait(timedelta(hours=25))
            self.sync()

    @precondition(lambda self: self.driver._issues)
    @rule(data=st.data())
    def deletes_a_task(self, data: st.DataObject) -> None:
        task_id = data.draw(st.sampled_from(sorted(self.tasks) or [""]))
        self.tasks.pop(task_id, None)
        self.expected.discard(task_id)
        self.sync()

    @precondition(lambda self: self.target)
    @rule(
        hours=st.sampled_from([3, 100]),
        shape=st.sampled_from(["empty", "new"]),
        milk=st.booleans(),
        restarts=st.booleans(),
    )
    def is_empty_for_hours(
        self, hours: int, shape: str, milk: bool, restarts: bool
    ) -> None:
        """Nothing tells that the answer is wrong. 2 lines or more were open."""
        fake = self.lists[self.target]
        if fake.wrong_until > self.now or self.acts or self.late:
            # No earlier action may explain a completion after the loss.
            return
        fake.away, fake.lag, fake.wrong_for = False, NO_TIME, NO_TIME
        fake.fail.clear()
        fake.skips_left, fake.read_at = 0, None
        self.sync()
        shown = {x["uid"] for x in self._open(self.target) if x["shows_at"] <= self.now}
        tracked = self.store.get_todo_list_items().values()
        if sum(entry["uid"] in shown for entry in tracked) < 2:
            return
        for line in fake.lines:
            # Home Keeper adds a task again that it cannot find.
            line["unsure"] = True
        fake.shape, fake.wrong_until = shape, self.now + timedelta(hours=hours)
        fake.newest = self.made
        if milk:
            self.write_line(self.target, "Milk", ours=False)
        if restarts:
            self.restart()
        fake.skips_left, fake.read_at = 0, None
        self.sync()

    @precondition(lambda self: self.driver._issues and self.target)
    @rule(data=st.data(), empty_again=st.booleans(), milk=st.booleans())
    def shows_some_lines_again(
        self, data: st.DataObject, empty_again: bool, milk: bool
    ) -> None:
        """The list is still wrong, but not empty: that completes none of the others."""
        fake = self.lists[self.target]
        if fake.wrong_until <= self.now:
            return
        if milk:
            self.write_line(self.target, "Milk", ours=False)
        uids = [line["uid"] for line in self._open(self.target)]
        fake.some = {uid for uid in uids if data.draw(st.booleans())}
        # A list that hides 1 line and shows others reads as a check-off of that line.
        # Only the lines in the question are safe from that.
        entries = self.store.get_todo_list_items().values()
        fake.some |= {entry["uid"] for entry in entries if tm.GONE_AT not in entry}
        # It does not hide a new line while it shows the older one.
        fake.some |= {line["uid"] for line in fake.lines if not line["seen"]}
        fake.shape, fake.skips_left, fake.read_at = "some", 0, None
        self.sweeps(3)
        entries = self.store.get_todo_list_items().values()
        # If all lines came back, the list worked again, so this is a new loss.
        # An answer with some items for more than 5 minutes counts as real then.
        if empty_again and any(tm.GONE_AT in entry for entry in entries):
            # An item that came in the loss stays, and that is no proof.
            milks = {line["uid"] for line in fake.lines if line["summary"] == "Milk"}
            fake.some = {x for x in milks if int(x[1:]) > fake.newest}
            fake.skips_left, fake.read_at = 0, None
            self.sweeps(3)

    @rule(entity_id=st.sampled_from([A, B]))
    def someone_adds_milk(self, entity_id: str) -> None:
        """An item that is no task."""
        self.write_line(entity_id, "Milk", ours=False)

    @rule(minutes=st.sampled_from([0, 1, 4]))
    def a_pass(self, minutes: int) -> None:
        """A list changed its state, so a pass runs."""
        self._wait(timedelta(minutes=minutes))
        self.sync()

    @rule(count=st.integers(1, 3))
    def sweeps(self, count: int) -> None:
        for _ in range(count):
            self._wait(SWEEP)
            self.sync()

    def _wait(self, time: timedelta) -> None:
        self.now += time
        self.uptime += time.total_seconds()

    @rule(hours=st.sampled_from([1, 200]))
    def the_wall_clock_is_corrected(self, hours: int) -> None:
        self.now += timedelta(hours=hours)
        # The hold on a line that no pass saw yet is in wall clock time, because it
        # must outlive a restart. A jump can end it too soon: a second line, but
        # never a completion.
        seen = {entry["uid"] for entry in self.store.get_todo_list_items().values()}
        for entity_id in (A, B):
            for line in self._open(entity_id):
                line["unsure"] |= line["uid"] not in seen
                line["empty_until"] = self.now

    @rule(reboot=st.booleans(), minutes=st.sampled_from([0, 2, 30]))
    def restart(self, reboot: bool = False, minutes: int = 0) -> None:
        self._wait(timedelta(minutes=minutes))
        if reboot:
            self.uptime = 10.0
        hass = types.SimpleNamespace(
            states=types.SimpleNamespace(get=self._state),
            services=_Services(self),
        )
        questions().ir = FakeIssues()
        self.entry = types.SimpleNamespace(options=self._options())
        self.driver = _Driver(hass, self.entry, _FakeCoordinator(self.store))
        self.driver._started = True

    @precondition(
        lambda self: (
            not any(
                {tm.GONE_AT, "older"} & entry.keys()
                for entry in self.store.get_todo_list_items().values()
            )
        )
    )
    @rule()
    def an_older_version_ran(self) -> None:
        """Version 0.40.0 does not keep the new keys of the store.

        With a mark, it completes the tasks itself. Without ``older``, an old ticked
        line can read as a tick on the new one, as in that version.
        """
        old = {
            key: {name: value for name, value in entry.items() if name != "replaces"}
            for key, entry in self.store.get_todo_list_items().items()
        }
        if self.vanish:
            # It counts a removed item as completed on each list, and so does Home
            # Keeper until it learns again that the list shows completed items.
            there = {line["uid"] for _, line in self._visible()}
            for key, entry in old.items():
                if entry["uid"] not in there:
                    self._act(key.removeprefix("m1:"))
        asyncio.run(self.store.async_set_todo_list_items(old, {}))
        self.known.clear()
        self.restart()

    def _options(self) -> dict[str, Any]:
        profile = _synced_profile(
            entity_id=self.target,
            filt={"status": "all"},
            two_way=self.two_way,
            vanish_as_completed=self.vanish,
        )
        return {"profiles": [profile]}

    @rule(entity_id=st.sampled_from([A, B, ""]))
    def another_list(self, entity_id: str) -> None:
        if entity_id and self.lists[entity_id].wrong_until > self.now + SWEEP:
            return  # a person does not take a broken list
        if entity_id != self.target:
            self.expected.clear()
            self.known.clear()
            for _, line in self._visible():
                line["empty_until"] = self.now
            fake = self.lists.get(entity_id)
            if fake and (fake.was_wrong or fake.wrong_for):
                # Known limit: the bookkeeping of the earlier time on this list is gone,
                # and a wrong answer hides its ticked lines from the add. Such a line
                # can read as a tick on a new line that the list shows too late.
                done = [line["task"] for line in fake.lines if line["status"] == DONE]
                self.late |= {task_id for task_id in done if task_id}
        self.target = entity_id
        self.entry.options = self._options()
        self.sync()

    @precondition(lambda self: self.target)
    @rule()
    def leaves_a_broken_list(self) -> None:
        """A server that is empty for hours, so the person takes the other list."""
        other = B if self.target == A else A
        if self.lists[other].wrong_until > self.now:
            return
        fake = self.lists[self.target]
        fake.shape, fake.wrong_until = "empty", self.now + timedelta(hours=3)
        fake.skips_left, fake.read_at = 0, None
        for line in fake.lines:
            # Home Keeper cannot remove it there. A return to this list can add another
            # one, while the entity still has the empty answer in memory.
            line["unsure"] = True
        self.another_list(other)
        self.sweeps(2)

    @rule(name=st.sampled_from(NAMES))
    def completed_in_home_keeper(self, name: str) -> None:
        self._wait(timedelta(seconds=1))
        if self.by_name.get(name) in self.tasks:
            self.finish(self.by_name[name])

    # ── people ───────────────────────────────────────────────────────────────

    @precondition(lambda self: self._visible())
    @rule(data=st.data())
    def tick(self, data: st.DataObject) -> None:
        entity_id, line = data.draw(st.sampled_from(self._visible()))
        line["status"] = DONE
        self._act(line["task"])
        self._expect(entity_id, line, gone=self.lists[entity_id].drops_ticked)

    @precondition(lambda self: self._visible())
    @rule(data=st.data())
    def delete(self, data: st.DataObject) -> None:
        entity_id, line = data.draw(st.sampled_from(self._visible()))
        self.lists[entity_id].lines.remove(line)
        # Home Keeper knows that such a list shows each check-off.
        keeps = entity_id in self.store.get_todo_lists()
        if (self.vanish and not keeps) or line["blind"]:
            self._act(line["task"])
        self._expect(entity_id, line, gone=True)

    @precondition(lambda self: self._visible())
    @rule(data=st.data())
    def rename(self, data: st.DataObject) -> None:
        _, line = data.draw(st.sampled_from(self._visible()))
        line["summary"], line["unsure"] = f"Our words {line['uid']}", True
        if line["blind"]:
            self._act(line["task"])

    @rule(name=st.sampled_from(NAMES), entity_id=st.sampled_from([A, B]))
    def write_a_line(self, name: str, entity_id: str) -> None:
        """Nobody writes what the list shows already."""
        if all(line["summary"] != name for line in self._open(entity_id)):
            self.write_line(entity_id, name, ours=False)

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
        self.sweeps(14)
        if self.driver._issues:
            self._answer(completed=True)
            self.sweeps(3)
        assert not self.driver._issues
        assert not self.expected, "a check-off did not complete its task"
        if not self.target:
            return
        if not self._open(self.target):
            # A new line that nobody saw on an empty list (``EMPTY_LIST_GRACE``).
            self._wait(timedelta(days=1))
            self.sweeps(3)
        # A list with "skips" can hold an old answer for 2 hours.
        self.lists[self.target].skips_left, self.lists[self.target].read_at = 0, None
        self.sweeps(2)
        for task_id, task in self.tasks.items():
            lines = [x for x in self._open(self.target) if x["task"] == task_id]
            # With two-way sync off, a ticked line stays as it is, with no new one.
            if self.two_way:
                assert lines, f"{task['name']!r} is not on the list"
            known = [
                line["uid"]
                for line in lines
                if line["uid"] in self.known and line["summary"] == task["name"]
            ]
            assert len(known) < 2, f"{task['name']!r} is on the list {len(known)} times"


TodoListSyncWorld.TestCase.settings = settings(
    max_examples=int(os.environ.get("HK_STATEFUL_EXAMPLES", "600")),
    stateful_step_count=30,
    deadline=None,
    derandomize=not os.environ.get("HK_STATEFUL_SEARCH"),
)
TestTodoListSyncWorld = TodoListSyncWorld.TestCase


# ── fixed sequences ──────────────────────────────────────────────────────────
#
# A random run finds these only sometimes. Each one runs in the same world, so the same
# rules check it.


@contextmanager
def _world(**changes: Any) -> Iterator[TodoListSyncWorld]:
    given = {
        "two_way": True,
        "vanish": True,
        "drops_ticked": True,
        "poll": False,
        "skips": False,
        "tasks": 3,
        "sensor": False,
    }
    world = TodoListSyncWorld()
    world.start(**{**given, **changes})
    world.sweeps(1)
    try:
        yield world
        world.all_is_well_again()
    finally:
        world.teardown()


@pytest.mark.parametrize("shape", ["empty", "new"])
@pytest.mark.parametrize("refused", [False, True])
@pytest.mark.parametrize("completed", [False, True])
def test_lines_that_return_after_the_answer(completed, refused, shape):
    with _world() as world:
        world.is_empty_for_hours(hours=3, shape=shape, milk=False, restarts=False)
        world.sweeps(1)
        if refused:
            world.refuses_a_call(A, "no adds")
        world.answers(completed=completed)
        world.sweeps(1)
        world.lists[A].fail.clear()
        world.sweeps(3)


@pytest.mark.parametrize("restarts", [False, True])
@pytest.mark.parametrize("milk", [False, True])
@pytest.mark.parametrize("returned", [0, 1, 2])
@pytest.mark.parametrize("last", ["empty", "new"])
def test_a_long_loss_with_a_partial_return(last, returned, milk, restarts):
    with _world() as world:
        world.is_empty_for_hours(hours=100, shape="new", milk=milk, restarts=restarts)
        world.sweeps(3)
        fake = world.lists[A]
        fake.some = {x["uid"] for x in fake.lines[:returned]}
        fake.some |= {x["uid"] for x in fake.lines if x["summary"] == "Milk"}
        fake.shape = "some"
        world.sweeps(3)
        # The same lines go again. An item that came in the loss stays.
        fake.shape = last
        world.sweeps(3)


def test_a_line_that_completes_nothing_counts_in_a_loss():
    with _world(tasks=1, sensor=True) as world:
        world.is_empty_for_hours(hours=3, shape="empty", milk=False, restarts=False)
        world.sweeps(3)
        assert world.driver._issues


def test_the_list_is_right_again_when_the_answer_comes():
    with _world(poll=True) as world:
        world.is_empty_for_hours(hours=3, shape="empty", milk=False, restarts=False)
        world.sweeps(1)
        world.lists[A].wrong_until = world.now
        # The entity still has the empty answer in memory.
        world.answers(completed=True)


@pytest.mark.parametrize("option", ["two_way", "vanish"])
@pytest.mark.parametrize("milk", [False, True])
@pytest.mark.parametrize("minutes", [0, 5])
def test_an_option_goes_off_and_on_in_a_loss(minutes, milk, option):
    with _world() as world:
        world.is_empty_for_hours(hours=3, shape="new", milk=milk, restarts=False)
        for on in (False, True):
            setattr(world, option, on)
            world.entry.options = world._options()
            world.sync()
            world.a_pass(minutes=minutes)
        world.sweeps(3)


@pytest.mark.parametrize("completed", [False, True])
def test_a_task_goes_while_the_question_is_on_the_screen(completed):
    with _world() as world:
        world.is_empty_for_hours(hours=3, shape="new", milk=True, restarts=False)
        fake = world.lists[A]
        fake.shape, fake.some = "some", {fake.lines[0]["uid"]}
        world.sweeps(2)
        shown = world.driver.async_asked(A)
        assert len(shown) == 2
        fake.shape = "new"
        world.sweeps(2)
        assert len(world.driver.async_asked(A)) == 3
        world._answer(completed=completed, shown=shown)
        assert world.driver._issues
