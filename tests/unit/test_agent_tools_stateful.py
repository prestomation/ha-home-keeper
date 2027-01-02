"""An AI agent that calls the write tools in any order, over many requests."""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from hypothesis import settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, initialize, invariant, rule

from custom_components.home_keeper import agent_tools as tools
from custom_components.home_keeper import models, recurrence

pytestmark = pytest.mark.property

_START = datetime(2026, 12, 31, 12, 0, tzinfo=UTC)
_NAMES = ("Mow lawn", "Mow lawn at the shed", "Clean oven", "Clean hood", "Wash car")
_SAID = st.sampled_from([*_NAMES, "mow", "clean", "oven", "car", "piano"])


class AgentWrites(RuleBasedStateMachine):
    """The model knows which requests are closed, and how often each one wrote."""

    @initialize(kinds=st.lists(st.booleans(), min_size=5, max_size=5))
    def start(self, kinds: list[bool]) -> None:
        self.now = _START
        self.gate = tools.Gate()
        self.tasks: dict[str, dict[str, Any]] = {}
        for name, once in zip(_NAMES, kinds, strict=True):
            when = {"due": _START.isoformat()} if once else {"interval": 1}
            data = {"name": name, **when, **({} if once else {"unit": "months"})}
            task = models.build_task(data, now=self.now)
            self.tasks[task["id"]] = task
        self.request = 0
        self.closed = False
        self.writes = 0

    def _home(self) -> tools.Home:
        return tools.Home(self.tasks, {}, self.now, {})

    def _call(self, **call: str) -> tools.Reply:
        """1 call of the tool: the gate decides, and then the store writes."""
        reply = self.gate.decide(
            str(self.request), lambda: tools.complete_task(self._home(), **call)
        )
        if self.closed:
            assert reply.write is None
            assert reply.error
            assert reply.data["error"].startswith("Nothing changed.")
        if reply.write is not None:
            task = self.tasks[reply.write["task_id"]]
            recurrence.apply_completion(task, self.now, now=self.now)
            self.writes += 1
        self.closed = self.closed or reply.asked or self.writes == tools.MAX_WRITES
        return reply

    @rule(said=_SAID)
    def complete(self, said: str) -> None:
        self._call(task=said)

    @rule(said=_SAID)
    def complete_2_times(self, said: str) -> None:
        """The second Done of a task writes nothing, whoever sends it."""
        reply = self._call(task=said)
        if reply.write is not None:
            count = self._completions()
            again = self._call(task_id=reply.write["task_id"])
            assert again.write is None
            assert self._completions() == count

    @rule()
    def the_user_speaks(self) -> None:
        self.request += 1
        self.closed = False
        self.writes = 0

    @rule()
    def other_requests_ask(self) -> None:
        """So many other requests that the gate forgets this one."""
        self.gate.close(str(self.request), tools.WAIT)
        for number in range(tools.MAX_REQUESTS):
            self.gate.close(f"other {number}", tools.WAIT)
        nothing = tools.Reply({"done": True})
        assert self.gate.decide(str(self.request), lambda: nothing) is nothing
        assert self.gate.decide("other 99", lambda: nothing) is tools.WAIT
        self.the_user_speaks()

    @rule(minutes=st.integers(1, 60 * 24 * 40))
    def time_goes_on(self, minutes: int) -> None:
        self.now += timedelta(minutes=minutes)

    @rule(said=_SAID)
    def a_new_request_works(self, said: str) -> None:
        self.the_user_speaks()
        fresh = tools.complete_task(self._home(), task=said)
        assert self._call(task=said) == fresh

    def _completions(self) -> int:
        return sum(len(task["completions"]) for task in self.tasks.values())

    @invariant()
    def a_request_has_a_limit(self) -> None:
        if hasattr(self, "writes"):
            assert self.writes <= tools.MAX_WRITES
            assert len(self.gate._requests) <= tools.MAX_REQUESTS


TestAgentWrites = AgentWrites.TestCase
TestAgentWrites.settings = settings(
    max_examples=int(os.environ.get("HK_STATEFUL_EXAMPLES", "100")),
    stateful_step_count=30,
    deadline=None,
    derandomize=not os.environ.get("HK_STATEFUL_SEARCH"),
)
