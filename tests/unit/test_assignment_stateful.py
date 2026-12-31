"""The rotation of a task as a state machine (#561).

The machine does what a household does with 1 task: Done with or without a known
person, a skip, an undo, a pick by hand, a new person, a new mode, and the removal of a
person in Home Assistant. The model is a list of the persons who had the task, 1 for
each completion that is still in the log. It does not read ``assignment``.

It checks after each step:

1. A task with a rotation has a person, and that person is never one that left.
2. Only a completion, an undo or a pick by hand moves the task.
3. An undo straight after Done gives back the task as it was.
4. Taking turns goes through the list in order.
5. With the fewest completions, no other person has a lower count than the next one.

Run just these: ``pytest tests/unit -m property``.
"""

from __future__ import annotations

import os
from collections import Counter
from datetime import UTC, datetime, timedelta

import hk_assignment as a
import hk_models as models
import hk_recurrence as r
import pytest
from hypothesis import settings
from hypothesis import strategies as st
from hypothesis.stateful import (
    RuleBasedStateMachine,
    initialize,
    invariant,
    precondition,
    rule,
)

pytestmark = pytest.mark.property

_START = datetime(2026, 3, 1, 12, tzinfo=UTC)
_PEOPLE = [f"person.p{i}" for i in range(5)]


class RotationMachine(RuleBasedStateMachine):
    @initialize(
        mode=st.sampled_from(["round_robin", "fewest"]),
        members=st.lists(st.sampled_from(_PEOPLE), min_size=1, unique=True),
    )
    def make(self, mode, members):
        self.now = _START
        self.gone: set[str] = set()
        self.members = list(members)
        self.since = 0
        self.log: list[str] = []
        self.task = models.build_task(
            {
                "name": "x",
                "interval": 1,
                "unit": "days",
                "rotation": {"mode": mode, "members": members},
            },
            now=self.now,
        )
        self.expected = members[0]

    def _edit(self, **updates):
        self.task = models.merge_update(self.task, updates, now=self.now)

    @precondition(lambda self: self.task["rotation"])
    @rule(who=st.sampled_from([None, "person.guest", *_PEOPLE]))
    def done(self, who):
        self.now += timedelta(hours=1)
        before = self.task
        held = before["assignee"]
        ts = self.now.isoformat()
        after = r.apply_completion(
            dict(before),
            self.now,
            now=self.now,
            metadata={"who": who} if who else {},
        )
        a.advance(after, ts, gone=self.gone)
        # The model: the persons after the one who had it, then that person.
        cut = self.members.index(held) + 1 if held in self.members else 0
        order = self.members[cut:] + self.members[:cut]
        order = [person for person in order if person not in self.gone]
        self.log.append(who or held)
        counts = Counter(self.log[self.since :])
        if before["rotation"]["mode"] == "round_robin":
            self.expected = order[0] if order else None
        elif order:
            fewest = min(counts[person] for person in order)
            self.expected = next(p for p in order if counts[p] == fewest)
        else:
            self.expected = None
        # An undo straight after gives the task back.
        if not self.gone & {*self.members, held}:
            back = r.remove_completion(dict(after), ts, now=self.now)
            a.undo(after, back, ts)
            assert back["assignee"] == held
            assert back["rotation"] == before["rotation"]
        self.members = [person for person in self.members if person not in self.gone]
        self.task = after

    @rule()
    def skip(self):
        self.now += timedelta(hours=1)
        self.task = r.skip_occurrence(dict(self.task), now=self.now)

    @precondition(lambda self: self.task["rotation"])
    @rule(person=st.sampled_from(["person.guest", *_PEOPLE]))
    def pick(self, person):
        self._edit(assignee=person)
        self.expected = person

    @precondition(lambda self: self.task["rotation"])
    @rule(mode=st.sampled_from(["round_robin", "fewest"]))
    def change_mode(self, mode):
        self._edit(rotation={"mode": mode, "members": self.members})

    @precondition(lambda self: self.task["rotation"])
    @rule(person=st.sampled_from(_PEOPLE))
    def add_person(self, person):
        self.now += timedelta(hours=1)
        if person in self.members or person in self.gone:
            return
        self.members.append(person)
        self.since = len(self.log)
        mode = self.task["rotation"]["mode"]
        self._edit(rotation={"mode": mode, "members": self.members})

    @rule(person=st.sampled_from(_PEOPLE))
    def delete_in_home_assistant(self, person):
        self.gone.add(person)

    @invariant()
    def the_task_is_with_the_expected_person(self):
        if not hasattr(self, "task"):
            return
        assert self.task["assignee"] == self.expected
        rotation = self.task["rotation"]
        assert (rotation or {}).get("members", []) == self.members
        assert not rotation or self.task["assignee"]


RotationMachine.TestCase.settings = settings(
    max_examples=int(os.environ.get("HK_STATEFUL_EXAMPLES", "600")),
    stateful_step_count=30,
    derandomize=not os.environ.get("HK_STATEFUL_SEARCH"),
    deadline=None,
)
TestRotation = RotationMachine.TestCase
