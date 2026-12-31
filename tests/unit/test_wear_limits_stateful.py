"""The limits of a counted wear item as a state machine.

A tick, a use, Done, a skip, a snooze, a trigger by a person and an edit of the limits
run in any order. The model keeps its own count of the uses and its own start of the
cycle, so it does not read the answer from the code under test. The rules say:

1. After an edit, a task that the old limits made due is due only if a new limit is
   reached. A task that a person made due stays due, with the same date.
2. An edit records no completion and no skip.
3. After a tick, an enabled task is due if a limit is reached.

Mutants that it kills: ``and not`` to ``and`` in ``reconcile.clear_unreached_limits``,
and the old part in place of the new one.

Run just these: `pytest tests/unit -m property`.
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import hk_assets as assets_model
import hk_lifecycle as lifecycle
import hk_reconcile as rc
import hk_recurrence as r
import pytest
from dateutil.relativedelta import relativedelta
from hypothesis import settings
from hypothesis import strategies as st
from hypothesis.stateful import (
    RuleBasedStateMachine,
    initialize,
    precondition,
    rule,
)

pytestmark = pytest.mark.property

_START = datetime(2026, 1, 10, 12, tzinfo=ZoneInfo("UTC"))
_LIMITS = st.integers(1, 6)
_MONTHS = st.none() | st.integers(1, 6)
_DAYS = st.integers(1, 60)


class WearLimits(RuleBasedStateMachine):
    """1 counted wear item, driven by the pure functions that the store calls."""

    @initialize(limit=_LIMITS, months=_MONTHS)
    def add(self, limit, months):
        self.now = _START
        self.target, self.months = limit, months
        self.uses = 0
        self.cycle_start = _START
        self.asset = assets_model.build_asset(
            {"name": "Rain jacket", "parts": [self._limits()]}, now=self.now
        )
        self.tasks, _ = rc.reconcile_part_tasks(
            {self.asset["id"]: self.asset}, {}, now=self.now
        )
        self.settle()

    def _limits(self) -> dict:
        every = {"interval": self.months, "unit": "months"} if self.months else None
        return {
            "name": "Coating",
            "type": "wear",
            "replace_interval": self.target,
            "replace_unit": "uses",
            "replace_also_every": every,
        }

    def _task(self, role: str) -> dict:
        [task] = [t for t in self.tasks.values() if rc.part_role(t) == role]
        return task

    @property
    def replace(self) -> dict:
        return self._task("replace")

    def reached(self) -> bool:
        """Whether a limit is reached, from the numbers of the model only."""
        if self.uses >= self.target:
            return True
        if not self.months:
            return False
        return self.cycle_start + relativedelta(months=self.months) <= self.now

    def settle(self) -> None:
        to_arm, _ = rc.settle_use_tasks(
            {self.asset["id"]: self.asset}, self.tasks, now=self.now
        )
        for task_id in to_arm:
            lifecycle.arm(self.tasks[task_id], now=self.now)
        if self.reached() and self.replace["enabled"]:
            assert self.replace["next_due"] is not None

    def _pass_time(self, days: int) -> None:
        self.now += timedelta(days=days)

    @rule(days=_DAYS)
    def tick(self, days):
        self._pass_time(days)
        self.settle()

    @rule()
    def use(self):
        self._pass_time(1)
        r.apply_completion(self._task("use"), self.now, now=self.now)
        self.uses += 1
        self.settle()

    @rule(skip=st.booleans())
    def end_the_cycle(self, skip):
        self._pass_time(1)
        if skip:
            r.skip_occurrence(self.replace, now=self.now)
        else:
            r.apply_completion(self.replace, self.now, now=self.now)
        self.uses, self.cycle_start = 0, self.now
        self.settle()

    @precondition(lambda self: lifecycle.allows(self.replace, lifecycle.SNOOZE))
    @rule(days=_DAYS)
    def snooze(self, days):
        r.defer(self.replace, self.now + timedelta(days=days), now=self.now)

    @rule()
    def a_person_makes_it_due(self):
        lifecycle.arm(self.replace, now=self.now)

    @rule(enabled=st.booleans())
    def set_enabled(self, enabled):
        self.replace["enabled"] = enabled

    @rule(limit=_LIMITS, months=_MONTHS)
    def edit_the_limits(self, limit, months):
        by_limits, given = self.reached(), dict(self.replace)
        self.target, self.months = limit, months
        part = {**self.asset["parts"][0], **self._limits()}
        after = assets_model.merge_update(self.asset, {"parts": [part]}, now=self.now)
        cleared = rc.clear_unreached_limits(self.asset, after, self.tasks, now=self.now)
        self.asset, self.tasks = after, {**self.tasks, **cleared}

        stays = not by_limits or self.reached()
        expected = given["next_due"] if stays else None
        assert self.replace == {**given, "next_due": expected}
        self.settle()


WearLimits.TestCase.settings = settings(
    # Fixed in CI. `HK_STATEFUL_EXAMPLES` lets a developer search longer by hand.
    max_examples=int(os.environ.get("HK_STATEFUL_EXAMPLES", "600")),
    stateful_step_count=15,
    deadline=None,
    # `HK_STATEFUL_SEARCH=1` draws new sequences on each run for a long search.
    derandomize=not os.environ.get("HK_STATEFUL_SEARCH"),
    database=None,
)
TestWearLimits = WearLimits.TestCase
