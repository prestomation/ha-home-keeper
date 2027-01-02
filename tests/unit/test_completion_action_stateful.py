"""The life of the runs of a completion action, as a model of the pure rules (#660).

The model keeps its own record of each run: its state, its entity and its completion.
It then checks that ``completion_actions.py`` gives the same record after each step,
from each state. ``tests/component/test_completion_action_stateful.py`` does the same
in real Home Assistant, but it is slow, so it tries fewer orders.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import hk_completion_actions as ca
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, invariant, precondition, rule

pytestmark = pytest.mark.property

ENTITIES = ("input_boolean.a", "counter.b", "script.c")
FINAL = (ca.DONE, ca.FAILED)


@dataclass
class Run:
    ts: str
    entity: str
    state: str
    due: datetime
    error: str | None = None


class CompletionRuns(RuleBasedStateMachine):
    def __init__(self) -> None:
        super().__init__()
        self.now = datetime(2026, 12, 31, 12, tzinfo=UTC)
        self.count = 0
        self.choice: str | None = ENTITIES[0]
        self.runs: dict[str, Run] = {}
        self.calls: list[str] = []
        self.active: set[str] = set()
        self.task: dict = {
            "completion_action": {"entity_id": self.choice},
            "completions": [],
        }

    def _name(self, kind: str) -> str:
        self.count += 1
        return f"{kind}{self.count}"

    def _in(self, *states: str) -> list[str]:
        return [key for key, run in self.runs.items() if run.state in states]

    # ── what a user does ─────────────────────────────────────────────────────
    @rule()
    def done(self) -> None:
        # 2 completions never have the same moment.
        self.now += timedelta(milliseconds=1)
        entry: dict = {"ts": self._name("ts")}
        self.task["completions"].append(entry)
        assert ca.starts_run(self.task, None) is (self.choice is not None)
        if self.choice is not None:
            run = self._name("run")
            entry["action_result"] = ca.new_result(self.choice, run, now=self.now)
            due = self.now + timedelta(seconds=10)
            self.runs[run] = Run(entry["ts"], self.choice, "waiting", due)

    @precondition(lambda self: self.task["completions"])
    @rule(data=st.data())
    def undo(self, data: st.DataObject) -> None:
        entries = self.task["completions"]
        entry = entries.pop(data.draw(st.integers(0, len(entries) - 1)))
        self.runs = {k: run for k, run in self.runs.items() if run.ts != entry["ts"]}

    @rule(choice=st.sampled_from([None, *ENTITIES]))
    def choose(self, choice: str | None) -> None:
        self.choice = choice
        action = {"entity_id": choice} if choice else None
        self.task = {**self.task, "completion_action": action}

    @precondition(lambda self: self.choice is not None)
    @rule()
    def rename(self) -> None:
        old, new = self.choice, f"{self.choice}x"
        ca.rename_entity(self.task, new)
        self.choice = new
        for run in self.runs.values():
            if run.entity == old:
                run.entity = new

    # ── what Home Keeper does ────────────────────────────────────────────────
    @rule(seconds=st.sampled_from([1, 9, 11, 299, 301]))
    def time_passes(self, seconds: int) -> None:
        self.now += timedelta(seconds=seconds)

    def _newest(self) -> str | None:
        waiting = self._in("waiting")
        return max(waiting, key=lambda key: self.runs[key].due, default=None)

    @rule()
    def the_timer_ends(self) -> None:
        pair = ca.waiting_run(self.task)
        newest = self._newest()
        assert (pair[1]["context_id"] if pair else None) == newest
        if newest is None:
            return
        left = (self.runs[newest].due - self.now).total_seconds()
        delay = ca.start_delay(pair[1], now=self.now)
        assert delay == pytest.approx(max(left, 0), abs=0.001)
        if delay:
            return
        self._start(newest)

    @precondition(lambda self: self.runs)
    @rule(data=st.data())
    def a_start_of_any_run(self, data: st.DataObject) -> None:
        """An old timer must not start a run again, or one that a new Done replaced."""
        self._start(data.draw(st.sampled_from(sorted(self.runs))))

    def _start(self, key: str) -> None:
        run = self.runs[key]
        starts = run.state == "waiting" and run.entity == self.choice
        before = self.task
        self.task = ca.start_run(self.task, key, now=self.now)
        assert ca.action_entity(before) == self.choice
        # This run replaces each other run that waits.
        for other in self._in("waiting"):
            if other != key or not starts:
                del self.runs[other]
        if starts:
            run.state = "started"
            self.calls.append(key)
            self.active.add(key)

    @rule(data=st.data(), error=st.sampled_from([None, "missing", "error"]))
    def a_run_ends(self, data: st.DataObject, error: str | None) -> None:
        """Also after an undo, and the result then has no place."""
        if not self.active:
            return
        key = data.draw(st.sampled_from(sorted(self.active)))
        self.active.discard(key)
        self._finish(key, error)

    def _finish(self, key: str, error: str | None) -> None:
        changes = ca.finished(error, now=self.now)
        updated = ca.with_result(self.task, key, changes)
        assert (updated is not None) is (key in self.runs)
        if updated is not None:
            self.task = updated
            self.runs[key].state = "done" if error is None else "failed"
            self.runs[key].error = error

    @rule()
    def home_keeper_reloads(self) -> None:
        self._close_lost()

    @rule(minutes=st.sampled_from([0, 1, 10]))
    def home_assistant_restarts(self, minutes: int) -> None:
        """The active scripts are gone, and nobody knows how far they came."""
        self.now += timedelta(minutes=minutes)
        self.active.clear()
        self._close_lost()
        assert self._in("started") == []

    def _close_lost(self) -> None:
        late = self.now - timedelta(minutes=5)
        lost = [
            key
            for key, run in self.runs.items()
            if key not in self.active
            and (run.state == "started" or (run.state == "waiting" and run.due < late))
        ]
        found = ca.lost_runs(self.task, self.active, now=self.now)
        assert sorted(found) == sorted(lost)
        for key in lost:
            self._finish(key, "interrupted")

    # ── what always holds ────────────────────────────────────────────────────
    @invariant()
    def the_task_agrees_with_the_model(self) -> None:
        stored = {
            result["context_id"]: (
                entry["ts"],
                result["entity_id"],
                result["state"],
                result.get("error"),
            )
            for entry, result in ca.results(self.task)
        }
        model = {
            key: (run.ts, run.entity, run.state, run.error)
            for key, run in self.runs.items()
        }
        assert stored == model

    @invariant()
    def each_run_makes_at_most_1_call(self) -> None:
        assert len(set(self.calls)) == len(self.calls)

    @invariant()
    def the_last_result_is_of_the_present_choice(self) -> None:
        ended = ca.last_ended(self.task)
        candidates = {
            key
            for key in self._in(*FINAL)
            if self.choice is not None and self.runs[key].entity == self.choice
        }
        assert bool(ended) is bool(candidates)
        assert not ended or ended["context_id"] in candidates

    @invariant()
    def a_deleted_task_keeps_only_the_ends(self) -> None:
        kept = ca.without_open_results(self.task["completions"])
        states = [e["action_result"]["state"] for e in kept if "action_result" in e]
        assert len(states) == len(self._in(*FINAL))
        assert set(states) <= set(FINAL)


CompletionRuns.TestCase.settings = settings(
    # Fixed in CI. `HK_STATEFUL_EXAMPLES` lets a developer search longer by hand.
    max_examples=int(os.environ.get("HK_STATEFUL_EXAMPLES", "100")),
    stateful_step_count=25,
    deadline=None,
    # `HK_STATEFUL_SEARCH=1` draws new sequences on each run for a long search.
    derandomize=not os.environ.get("HK_STATEFUL_SEARCH"),
    database=None,
)
TestCompletionRuns = CompletionRuns.TestCase


# ── The loop guard ───────────────────────────────────────────────────────────
@given(st.data())
def test_the_chain_is_each_child_that_it_saw(data: st.DataObject) -> None:
    """A context joins if it, or its parent, is in the chain. Nothing else does."""
    chain = ca.Chain()
    chain.add("run", "cause")
    model = {"run": "cause"}
    for number in range(data.draw(st.integers(0, 12))):
        known = [*model, *(f"c{i}" for i in range(number)), "cause", "unknown"]
        parent = data.draw(st.none() | st.sampled_from(known))
        again = data.draw(st.sampled_from([False, False, True]))
        context = data.draw(st.sampled_from(known)) if again else f"c{number}"
        joins = context in model or parent in model
        assert chain.joins(context, parent) is joins
        if joins:
            model[context] = parent
    assert dict(chain.parents) == model
    assert chain.parent("run") == model["run"]
    assert chain.parent("nobody") is None
