"""A change of the interval of a wear part keeps what the user wrote: the state machine.

1 wear part goes between no interval, a time interval and a count of uses, in any order,
with the pure functions that the store calls. Between those edits the user writes notes
and completes the tasks. The machine checks after each step:

1. Each task that the part ever had is still there, under its first id.
2. Its notes, photos and completions are those that the user wrote.
3. Exactly the tasks that the part needs now are enabled.
4. A second pass changes nothing.
5. A new replacement date gives the task its final due date at once, with the set due
   time. The store fires its event with that date, and the pass after it has no event.

Run just these: `pytest tests/unit -m property`.
"""

from __future__ import annotations

import os
from datetime import UTC, datetime, time, timedelta

import hk_reconcile as rc
import hk_recurrence as recurrence
import pytest
from hypothesis import settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, initialize, invariant, rule

pytestmark = pytest.mark.property

_START = datetime(2026, 3, 1, 12, tzinfo=UTC)
_INTERVALS = {
    None: (),
    ("months", 3): ("replace",),
    ("months", 12): ("replace",),
    ("uses", 2): ("replace", "use"),
    ("uses", 25): ("replace", "use"),
}


def _asset(
    interval: tuple[str, int] | None,
    name: str = "Boiler",
    last_replaced: str | None = None,
) -> dict:
    unit, every = interval or (None, None)
    part = {
        "id": "p1",
        "name": "Anode",
        "type": "wear",
        "replace_interval": every,
        "replace_unit": unit,
        "last_replaced": last_replaced,
    }
    return {"id": "a1", "name": name, "parts": [part]}


class WearTaskKeepsContent(RuleBasedStateMachine):
    """1 wear part and the tasks that the reconciler makes for it."""

    @initialize(
        interval=st.sampled_from(list(_INTERVALS)),
        due_time=st.sampled_from([None, time(8)]),
    )
    def start(self, interval: tuple[str, int] | None, due_time: time | None) -> None:
        self.now = _START
        self.due_time = due_time
        self.interval = interval
        self.asset = _asset(interval)
        self.tasks: dict[str, dict] = {}
        self.written: dict[str, dict] = {}
        self._pass()

    def _pass(self) -> None:
        self.now += timedelta(hours=1)
        self.tasks, _ = rc.reconcile_part_tasks(
            {"a1": self.asset}, self.tasks, now=self.now, due_time=self.due_time
        )
        self._settle()
        for tid in self.tasks:
            self.written.setdefault(tid, {"notes": "", "photos": [], "done": []})

    def _settle(self) -> None:
        armed, _ = rc.settle_use_tasks({"a1": self.asset}, self.tasks, now=self.now)
        for tid in armed:
            self.tasks[tid] = {**self.tasks[tid], "next_due": self.now.isoformat()}

    @rule(interval=st.sampled_from(list(_INTERVALS)), name=st.sampled_from(["A", "B"]))
    def edit_part(self, interval: tuple[str, int] | None, name: str) -> None:
        after = _asset(interval, name, self.asset["parts"][0]["last_replaced"])
        for step in (rc.resume_part_tasks, rc.clear_unreached_limits):
            self.tasks.update(step(self.asset, after, self.tasks, now=self.now))
        self.asset, self.interval = after, interval
        self._pass()

    @rule(interval=st.sampled_from([i for i in _INTERVALS if i]))
    def clear_and_set(self, interval: tuple[str, int]) -> None:
        self.edit_part(None, "A")
        self.edit_part(interval, "A")

    @rule(days=st.integers(0, 400))
    def set_replacement_date(self, days: int) -> None:
        day = (self.now - timedelta(days=days)).date().isoformat()
        after = _asset(self.interval, self.asset["name"], day)
        before = {tid: task["next_due"] for tid, task in self.tasks.items()}
        moved = rc.reanchor_edited_parts(
            self.asset, after, self.tasks, now=self.now, due_time=self.due_time
        )
        told = {tid: task["next_due"] for tid, task in moved.items()}
        if self.due_time is not None:
            # A past date too: an overdue task has the set time.
            for tid, due in told.items():
                if due != before[tid]:
                    assert datetime.fromisoformat(due).time() == self.due_time
        self.tasks.update(moved)
        self.asset = after
        self._pass()
        assert told == {tid: self.tasks[tid]["next_due"] for tid in told}

    @rule(text=st.sampled_from(["", "Turn off the gas", "Use tape"]), data=st.data())
    def write(self, text: str, data: st.DataObject) -> None:
        if self.tasks:
            tid = data.draw(st.sampled_from(sorted(self.tasks)))
            photos = [{"id": text}] if text else []
            self.tasks[tid] = {**self.tasks[tid], "notes": text, "photos": photos}
            self.written[tid].update(notes=text, photos=photos)

    @rule(role=st.sampled_from(["use", "replace"]), times=st.integers(1, 3))
    def complete(self, role: str, times: int) -> None:
        live = [t for t in self.tasks.values() if t["enabled"]]
        for tid in [t["id"] for t in live if rc.part_role(t) == role] * times:
            self.now += timedelta(hours=1)
            task = self.tasks[tid]
            self.tasks[tid] = recurrence.apply_completion(
                dict(task), self.now, now=self.now, due_time=self.due_time
            )
            self.written[tid]["done"].append(self.now.isoformat())
            self._settle()

    @invariant()
    def content_stays(self) -> None:
        assert set(self.tasks) == set(self.written)
        for tid, wrote in self.written.items():
            task = self.tasks[tid]
            assert (task.get("notes") or "") == wrote["notes"]
            assert (task.get("photos") or []) == wrote["photos"]
            assert [entry["ts"] for entry in task["completions"]] == wrote["done"]

    @invariant()
    def only_needed_tasks_are_on(self) -> None:
        on = sorted(rc.part_role(t) for t in self.tasks.values() if t["enabled"])
        assert on == sorted(_INTERVALS[self.interval])

    @invariant()
    def a_counted_item_is_due_only_at_its_limit(self) -> None:
        pairs = rc.counted_part_pairs({"a1": self.asset}, self.tasks)
        for _owner, part, use, replace in pairs:
            reached = rc.replacement_is_due(part, use, replace, now=self.now)
            assert (replace["next_due"] is not None) is reached

    @invariant()
    def a_measured_date_has_the_set_time(self) -> None:
        for task in self.tasks.values():
            part_date = self.asset["parts"][0]["last_replaced"]
            measured = task["last_completed"] and task["recurrence_type"] == "floating"
            if self.due_time and measured and part_date:
                due = datetime.fromisoformat(task["next_due"])
                assert due.time() == self.due_time, task

    @invariant()
    def a_second_pass_changes_nothing(self) -> None:
        again, changed = rc.reconcile_part_tasks(
            {"a1": self.asset}, self.tasks, now=self.now, due_time=self.due_time
        )
        assert not changed
        assert again == self.tasks


WearTaskKeepsContent.TestCase.settings = settings(
    max_examples=int(os.environ.get("HK_STATEFUL_EXAMPLES", "200")),
    stateful_step_count=20,
    deadline=None,
    derandomize=not os.environ.get("HK_STATEFUL_SEARCH"),
)
TestWearTaskKeepsContent = WearTaskKeepsContent.TestCase
