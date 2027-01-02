"""Task life cycle as a state machine: add, complete, undo, skip, move and edit.

Each rule is one user action on a fixed task. After every step, the invariants say that
the task shows a time the user can explain: a date of the schedule (a move counts), or a
snooze or due-today target. An undo straight after a completion gives back the exact
state from before it, including the moved dates that the completion pruned (goal G4,
"defer without loss").

``belongs_to_skip`` is the model of 1 more rule: a completion of a skipped date keeps
the next date. A move of an entry never changes the due date.

Run just these: `pytest tests/unit -m property`.
"""

from __future__ import annotations

import copy
import os
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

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

_ZONES = ("America/New_York", "Europe/London", "Australia/Lord_Howe", "UTC")
_RULES = ("FREQ=DAILY", "FREQ=WEEKLY;BYDAY=MO,TH", "FREQ=DAILY;INTERVAL=3")
_START = datetime(2026, 1, 1, 12, tzinfo=ZoneInfo("UTC"))


class TaskLifeCycle(RuleBasedStateMachine):
    """One fixed task, driven by the same pure functions that the store calls."""

    @initialize(
        zone=st.sampled_from(_ZONES),
        rrule=st.sampled_from(_RULES),
        hour=st.integers(0, 23),
        minute=st.sampled_from((0, 30)),
    )
    def add(self, zone, rrule, hour, minute):
        self.tz = ZoneInfo(zone)
        self.now = _START.astimezone(self.tz)
        anchor = datetime(2025, 10, 31, hour, minute, tzinfo=self.tz)
        self.task = models.build_task(
            {
                "name": "x",
                "recurrence_type": "fixed",
                "rrule": rrule,
                "anchor": anchor.isoformat(),
            },
            now=self.now,
        )
        # Instants that a snooze or a due-today put off the grid on purpose.
        self.deferred: set[str] = set()
        # The task from before the last action, when that action was a completion.
        self.before_completion: dict | None = None
        # The model of the 2 logs: each completion, and each skip with the date that the
        # task showed then.
        self.done: list[datetime] = []
        self.skipped: list[tuple[datetime, datetime | None]] = []

    def belongs_to_skip(self, when: datetime, due: datetime) -> bool:
        """Whether a completion at *when* keeps the date *due* of the task.

        Each skipped date can have 1 completion, and as many completions as possible
        have one. So a new completion gets a date if the others can still keep theirs.
        """
        skips = [s for s in self.skipped if s[0] <= self.now]
        if any(when < at for at, _ in skips):
            return True
        if when.astimezone(self.tz).date() >= due.date():
            return False
        users: dict[datetime, datetime] = {}

        def allowed(done: datetime, at: datetime, shown: datetime | None) -> bool:
            # A date that the skip did not move the task past is not the skipped one.
            days = [at] + ([shown] if shown and shown.date() < due.date() else [])
            day = done.astimezone(self.tz).date()
            return at <= done and any(day <= d.date() for d in days)

        def find_date(done: datetime, tried: set[datetime]) -> bool:
            for at, shown in skips:
                if at not in tried and allowed(done, at, shown):
                    tried.add(at)
                    if at not in users or find_date(users[at], tried):
                        users[at] = done
                        return True
            return False

        for done in sorted(d for d in self.done if d < when):
            find_date(done, set())
        return find_date(when, set())

    def _tick(self, minutes: int) -> None:
        self.now = self.now + timedelta(minutes=minutes)

    def _shown(self) -> datetime:
        return datetime.fromisoformat(self.task["next_due"]).astimezone(self.tz)

    @rule(minutes=st.integers(1, 60 * 24 * 6))
    def tick(self, minutes):
        self._tick(minutes)
        self.before_completion = None

    @rule(
        minutes=st.integers(1, 60 * 24 * 6),
        late=st.just(0) | st.integers(1, 60 * 24 * 6),
    )
    def complete(self, minutes, late):
        """Record a completion, now or *late* minutes after the work."""
        self._tick(minutes)
        when = self.now - timedelta(minutes=late)
        if when in [*self.done, *(at for at, _ in self.skipped)]:
            return
        before = self.before_completion = copy.deepcopy(self.task)
        due = self._shown()
        only_log = self.belongs_to_skip(when, due) or any(d > when for d in self.done)
        r.apply_completion(self.task, when, now=self.now)
        self.done.append(when)
        assert self.task["last_completed"] == max(self.done).isoformat()
        assert (self.task["completions"][-1].get(r.PRIOR_DUE) is None) == only_log
        if only_log:
            self._same_schedule(before)
        else:
            assert self._shown() > self.now

    def _same_schedule(self, before: dict) -> None:
        assert self.task["next_due"] == before["next_due"]
        # The rows are keyed by their original date, so their order is not part of the
        # state.
        assert sorted(
            self.task.get("moved_occurrences") or [], key=lambda m: m["from"]
        ) == sorted(before.get("moved_occurrences") or [], key=lambda m: m["from"])

    @precondition(
        lambda self: (
            self.before_completion is not None
            # An undo does not go back past a skip that the user moved to the future.
            and all(at < self.now for at, _ in self.skipped)
        )
    )
    @rule()
    def undo(self):
        before = self.before_completion
        r.remove_completion(self.task, self.done.pop().isoformat(), now=self.now)
        self._same_schedule(before)
        assert self.task.get("last_completed") == before["last_completed"]
        assert len(self.task["completions"]) == len(before["completions"])
        self.before_completion = None

    @precondition(lambda self: self.done)
    @rule(minutes=st.integers(-60 * 24 * 6, 60 * 24 * 6))
    def move_completion(self, minutes):
        """Correct the time of the latest completion. The schedule stays."""
        old = max(self.done)
        new = min(old + timedelta(minutes=minutes), self.now)
        if new in self.done:
            return
        before = copy.deepcopy(self.task)
        r.move_completion(self.task, old.isoformat(), new.isoformat(), now=self.now)
        self._same_schedule(before)
        self.done[self.done.index(old)] = new
        assert self.task["last_completed"] == max(self.done).isoformat()
        self.before_completion = None

    @precondition(lambda self: self.skipped)
    @rule()
    def undo_skip(self):
        """A delete of a skip keeps the due date."""
        last = max(self.skipped)
        before = copy.deepcopy(self.task)
        r.remove_skip(self.task, last[0].isoformat())
        self._same_schedule(before)
        self.skipped.remove(last)
        self.before_completion = None

    @precondition(lambda self: self.skipped)
    @rule(minutes=st.integers(-60 * 24 * 3, 60 * 24 * 9))
    def move_skip(self, minutes):
        """Correct the time of the last skip. It can go to the future."""
        last = max(self.skipped)
        new = last[0] + timedelta(minutes=minutes)
        if new in [at for at, _ in self.skipped]:
            return
        before = copy.deepcopy(self.task)
        r.move_skip(self.task, last[0].isoformat(), new.isoformat(), now=self.now)
        self._same_schedule(before)
        self.skipped[self.skipped.index(last)] = (new, last[1])
        self.before_completion = None

    @rule(minutes=st.integers(1, 60 * 24 * 6))
    def skip(self, minutes):
        self._tick(minutes)
        if self.now in [at for at, _ in self.skipped]:
            return
        count = len(self.task["completions"])
        shown = [self._shown()]
        if self.task.get(r.DEFERRED_FROM):
            shown.append(datetime.fromisoformat(self.task[r.DEFERRED_FROM]))
        r.skip_occurrence(self.task, now=self.now)
        # A snooze can go past the next date. Then the date before the snooze counts.
        shown = [d.astimezone(self.tz) for d in shown if d < self._shown()]
        self.skipped.append((self.now, shown[0] if shown else None))
        assert len(self.task["completions"]) == count
        self.before_completion = None

    @rule(minutes=st.integers(1, 60 * 24 * 6), snooze=st.integers(1, 60 * 24 * 3))
    def defer(self, minutes, snooze):
        self._tick(minutes)
        until = r.snooze_from(self.task, self.now) + timedelta(minutes=snooze)
        r.defer(self.task, until, now=self.now)
        self.deferred.add(self.task["next_due"])
        self.before_completion = None

    @rule(shift=st.integers(1, 60 * 24) | st.integers(-60 * 24 * 3, -1))
    def move(self, shift):
        """Move the shown date. A date that is done or skipped does not come back."""
        shown = self._shown()
        chosen = self.task["next_due"] in self.deferred
        target = shown + timedelta(minutes=shift)
        try:
            r.move_occurrence(self.task, shown, target, now=self.now)
        except ValueError:
            return  # A refused move leaves the task as it was.
        if shift < 0 and not chosen:
            assert self._shown() == target
        elif not chosen:
            assert shown < self._shown() <= target
        self.before_completion = None

    @rule(rrule=st.sampled_from(_RULES))
    def edit_rule(self, rrule):
        shown = self.task["next_due"]
        self.task = models.merge_update(self.task, {"rrule": rrule}, now=self.now)
        if datetime.fromisoformat(shown) <= self.now or shown in self.deferred:
            # A missed date and a date that the user chose are not the new schedule's.
            assert self.task["next_due"] == shown
            self.deferred.add(shown)
        self.before_completion = None

    @rule(name=st.text(alphabet="abcxyz", min_size=1, max_size=8))
    def edit_name(self, name):
        shown = self.task["next_due"]
        self.task = models.merge_update(self.task, {"name": name}, now=self.now)
        assert self.task["next_due"] == shown
        self.before_completion = None

    @invariant()
    def shown_date_is_explained(self):
        if not hasattr(self, "task"):
            return
        due = self.task["next_due"]
        assert due is not None
        when = self._shown()
        assert when.tzinfo is not None
        if due in self.deferred:
            return
        assert r.is_task_occurrence(self.task, when, tz=self.tz), (
            f"next_due {due} is on no schedule date and has no move"
        )


TaskLifeCycle.TestCase.settings = settings(
    # Fixed in CI. 200 examples missed a removed undo restore of moved dates (#529).
    # `HK_STATEFUL_EXAMPLES` lets a developer search longer by hand.
    max_examples=int(os.environ.get("HK_STATEFUL_EXAMPLES", "600")),
    stateful_step_count=12,
    deadline=None,
    # `HK_STATEFUL_SEARCH=1` draws new sequences on each run for a long search.
    derandomize=not os.environ.get("HK_STATEFUL_SEARCH"),
    database=None,
)
TestTaskLifeCycle = TaskLifeCycle.TestCase
