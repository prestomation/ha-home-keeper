"""Task life cycle of every recurrence type as a state machine.

Each rule is 1 action that the store accepts: tick, Done, skip, snooze, due today,
trigger, undo of the latest Done, delete of any completion or skip, and a move of any
completion. The preconditions copy the gates of the store. After each step the
invariants say:

1. ``last_completed`` is the latest completion ``ts``, or None.
2. A one-off is due only when its completion log and its skip log are both empty.
3. An undo straight after Done gives back the ``next_due`` from before Done (goal G4).
4. Every stored date is aware.

A second machine, ``TaskStepsLifeCycle``, does the same for the checklist of a task
(#658), through the store.

The plain tests at the end keep each sequence that the machine found as 1 step test.

Run just these: `pytest tests/unit -m property`.
"""

from __future__ import annotations

import copy
import json
import os
import types
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

import hk_lifecycle as lifecycle
import hk_models as models
import hk_recurrence as r
import hk_steps as steps_mod
import hk_transfer as transfer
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
from test_store_consumable import _FakeHass, _FakeStore, _run, store_mod

pytestmark = pytest.mark.property

_ZONES = ("America/New_York", "Europe/London", "Australia/Lord_Howe", "UTC")
_START = datetime(2026, 3, 1, 12, tzinfo=ZoneInfo("UTC"))
_TYPES = ("floating", "fixed", "one-off", "triggered", "sensor")
_MINUTES = st.integers(1, 60 * 24 * 4)


def _payload(rec_type: str, now: datetime) -> dict:
    """The add_task data for 1 task of *rec_type*."""
    if rec_type == "floating":
        return {"name": "x", "interval": 3, "unit": "days"}
    if rec_type == "fixed":
        anchor = (now - timedelta(days=10)).replace(hour=9, minute=0)
        return {
            "name": "x",
            "recurrence_type": "fixed",
            "rrule": "FREQ=WEEKLY",
            "anchor": anchor.isoformat(),
        }
    if rec_type == "one-off":
        return {
            "name": "x",
            "recurrence_type": "one-off",
            "due": (now + timedelta(days=2)).isoformat(),
        }
    if rec_type == "sensor":
        return {
            "name": "x",
            "recurrence_type": "sensor",
            "sensor": {"entity_id": "sensor.probe", "mode": "usage", "target": 100},
        }
    return {"name": "x", "recurrence_type": rec_type}


def _aware(value: object) -> bool:
    return value is None or datetime.fromisoformat(str(value)).tzinfo is not None


class TaskLifeCycleAllTypes(RuleBasedStateMachine):
    """1 task of any type, driven by the pure functions that the store calls."""

    @initialize(
        rec_type=st.sampled_from(_TYPES),
        zone=st.sampled_from(_ZONES),
        set_time=st.booleans(),
    )
    def add(self, rec_type, zone, set_time):
        self.tz = ZoneInfo(zone)
        self.now = _START.astimezone(self.tz)
        self.due_time = time(9, 0) if set_time else None
        self.task = models.build_task(
            _payload(rec_type, self.now), now=self.now, due_time=self.due_time
        )
        # The state before the last action, when that action was Done.
        self.before_done: dict | None = None

    @property
    def armed(self) -> bool:
        return self.task.get("next_due") is not None

    def allows(self, action: str) -> bool:
        """The gate of the store, read from the life cycle table."""
        return lifecycle.allows(self.task, action)

    def _act(self, minutes: int) -> None:
        self.now = self.now + timedelta(minutes=minutes)
        self.before_done = None

    @rule(minutes=_MINUTES)
    def tick(self, minutes):
        self._act(minutes)

    @rule(minutes=_MINUTES)
    def complete(self, minutes):
        self._act(minutes)
        before = {
            "next_due": self.task.get("next_due"),
            "last_completed": self.task.get("last_completed"),
            "count": len(self.task["completions"]),
        }
        r.apply_completion(self.task, self.now, now=self.now, due_time=self.due_time)
        self.done_ts = self.task["completions"][-1]["ts"]
        self.before_done = before

    @rule(minutes=_MINUTES)
    def skip(self, minutes):
        self._act(minutes)
        r.skip_occurrence(self.task, now=self.now, due_time=self.due_time)

    @precondition(lambda self: self.allows(lifecycle.SNOOZE))
    @rule(minutes=_MINUTES, length=st.integers(1, 60 * 24 * 5))
    def snooze(self, minutes, length):
        self._act(minutes)
        until = r.snooze_from(self.task, self.now) + timedelta(minutes=length)
        if self.task["recurrence_type"] == "floating":
            until = r.snap_to_due_time(until, self.due_time, round_up=True)
        r.defer(self.task, until, now=self.now)

    @precondition(lambda self: self.allows(lifecycle.DUE_TODAY))
    @rule(minutes=_MINUTES)
    def due_today(self, minutes):
        self._act(minutes)
        r.defer(self.task, self.now, now=self.now)

    @precondition(lambda self: self.allows(lifecycle.TRIGGER))
    @rule(minutes=_MINUTES)
    def trigger(self, minutes):
        self._act(minutes)
        lifecycle.arm(self.task, now=self.now)

    @precondition(lambda self: self.before_done is not None)
    @rule()
    def undo(self):
        before = self.before_done
        r.remove_completion(
            self.task, self.done_ts, now=self.now, due_time=self.due_time
        )
        assert self.task.get("next_due") == before["next_due"]
        assert self.task.get("last_completed") == before["last_completed"]
        assert len(self.task["completions"]) == before["count"]
        self.before_done = None

    @precondition(lambda self: self.task["completions"])
    @rule(data=st.data())
    def delete_completion(self, data):
        entry = data.draw(st.sampled_from(self.task["completions"]))
        self._act(1)
        r.remove_completion(
            self.task, entry["ts"], now=self.now, due_time=self.due_time
        )

    @precondition(lambda self: self.task.get("skips"))
    @rule(data=st.data())
    def delete_skip(self, data):
        entry = data.draw(st.sampled_from(self.task["skips"]))
        self._act(1)
        r.remove_skip(self.task, entry["ts"])

    @precondition(lambda self: self.task["completions"])
    @rule(data=st.data(), back=st.integers(1, 60 * 24 * 20))
    def move_completion(self, data, back):
        entry = data.draw(st.sampled_from(self.task["completions"]))
        self._act(1)
        new_ts = datetime.fromisoformat(entry["ts"]) - timedelta(minutes=back)
        r.move_completion(
            self.task,
            entry["ts"],
            new_ts.isoformat(),
            now=self.now,
            due_time=self.due_time,
        )

    @invariant()
    def last_completed_is_the_latest_completion(self):
        if not hasattr(self, "task"):
            return
        stamps = [datetime.fromisoformat(e["ts"]) for e in self.task["completions"]]
        latest = self.task.get("last_completed")
        if not stamps:
            assert latest is None
        else:
            assert datetime.fromisoformat(latest) == max(stamps)

    @invariant()
    def one_off_is_due_only_with_empty_logs(self):
        if not hasattr(self, "task") or self.task["recurrence_type"] != "one-off":
            return
        if self.armed:
            assert not self.task["completions"]
            assert not self.task.get("skips")

    @invariant()
    def every_date_is_aware(self):
        if not hasattr(self, "task"):
            return
        assert _aware(self.task.get("next_due"))
        assert _aware(self.task.get("last_completed"))
        for entry in self.task["completions"] + list(self.task.get("skips") or []):
            assert _aware(entry["ts"])
            assert _aware(entry.get(r.PRIOR_DUE))


class TaskStepsLifeCycle(RuleBasedStateMachine):
    """The checklist of 1 task (#658), driven through the store.

    ``levels`` and ``shown`` are the model of the list: the order with the indents, and
    the check that each step shows. ``log`` holds each Done and Skip that the store has,
    with the record of the steps that it cleared.
    """

    def __init__(self) -> None:
        super().__init__()
        self._prior = store_mod.Store, store_mod.dt_util
        store_mod.Store = _FakeStore
        self.store = store_mod.HomeKeeperStore(_FakeHass())
        self.now = _START
        self._set_clock()
        self.task_id = self._add()["id"]
        # The model: the order with the indents, and the check that each step shows.
        self.levels: dict[str, int] = dict.fromkeys(self.ids, 0)
        self.shown: dict[str, bool] = dict.fromkeys(self.ids, False)
        self.log: list[dict] = []
        self.file = ""

    def teardown(self) -> None:
        store_mod.Store, store_mod.dt_util = self._prior

    def _add(self) -> dict:
        steps = [{"id": f"s{i}", "text": f"Step {i}"} for i in range(4)]
        payload = {**_payload("floating", self.now), "steps": steps}
        return _run(self.store.add_task(payload))

    def _set_clock(self) -> None:
        now = self.now
        store_mod.dt_util = types.SimpleNamespace(
            **{**vars(store_mod.dt_util), "now": lambda: now}
        )

    def _act(self, minutes: int) -> None:
        self.now += timedelta(minutes=minutes)
        self._set_clock()

    @property
    def task(self) -> dict:
        return self.store.get_task(self.task_id)

    @property
    def ids(self) -> list[str]:
        return [s["id"] for s in self.task["steps"]]

    @property
    def latest(self) -> dict | None:
        return max(self.log, key=lambda e: e["at"], default=None)

    @precondition(lambda self: self.ids)
    @rule(data=st.data(), done=st.booleans())
    def check(self, data, done):
        step_id = data.draw(st.sampled_from(self.ids))
        before = dict(self.shown)
        self.store._hass.bus.fired.clear()
        _run(self.store.check_step(self.task_id, step_id, done))
        for target in self.groups.get(step_id) or [step_id]:
            self.shown[target] = done
        self._sum_up()
        # The event gives the count, and a check that changes nothing has no event.
        events = self.store._hass.bus.of("home_keeper_task_step_checked")
        count = (sum(self.shown[i] for i in self.counted), len(self.counted))
        assert [(e["steps_done"], e["steps_total"]) for e in events] == (
            [count] if self.shown != before else []
        )

    @property
    def groups(self) -> dict[str, list[str]]:
        """Each step at the first level, with its sub-steps."""
        out: dict[str, list[str]] = {}
        for step_id, level in self.levels.items():
            if level:
                out[next(reversed(out))].append(step_id)
            else:
                out[step_id] = []
        return out

    @property
    def counted(self) -> set[str]:
        """The steps with no sub-steps."""
        return {i for i in self.levels if not self.groups.get(i)}

    def _sum_up(self) -> None:
        for step_id, subs in self.groups.items():
            if subs:
                self.shown[step_id] = all(self.shown[sub] for sub in subs)

    @rule(
        keep=st.permutations(["s0", "s1", "s2", "s3"]),
        count=st.integers(0, 4),
        levels=st.lists(st.sampled_from([None, 0, 1]), min_size=4, max_size=4),
    )
    def edit(self, keep, count, levels):
        """Remove, move, indent or add again some steps. Each keeps what it showed."""
        before, shown = self.levels, self.shown
        sent, self.levels = [], {}
        for index, (step_id, level) in enumerate(
            zip(keep[:count], levels, strict=False)
        ):
            sent.append({"id": step_id, "text": f"Step {step_id}"})
            if level is not None:
                sent[-1]["indent"] = level
            wanted = before.get(step_id, 0) if level is None else level
            self.levels[step_id] = wanted if index else 0
        self.shown = {i: shown.get(i, False) for i in self.levels}
        self._sum_up()
        _run(self.store.update_task(self.task_id, {"steps": sent}))

    @rule(minutes=st.just(0) | _MINUTES)
    def done(self, minutes):
        self._act(minutes)
        _run(self.store.complete_task(self.task_id))
        self._cleared("completions", self.now)

    @rule(minutes=st.just(0) | _MINUTES)
    def skip(self, minutes):
        self._act(minutes)
        _run(self.store.skip_task(self.task_id))
        self._cleared("skips", self.now)

    def _cleared(self, log: str, at: datetime) -> None:
        """The model of a Done or a Skip that is the latest decision."""
        entry = self._take(log, at) or {"at": at, "log": log, "record": None}
        if self.ids:
            old = entry["record"] or {"checked": set(), "groups": set()}
            shown = {i for i, done in self.shown.items() if done}
            checked = old["checked"] | (shown & self.counted)
            entry["record"] = {
                "checked": checked,
                "groups": old["groups"] | (shown - self.counted),
                "total": max(len(self.counted), len(checked)),
            }
        self.log.append(entry)
        self.shown = dict.fromkeys(self.levels, False)

    def _take(self, log: str, at: datetime) -> dict | None:
        """Take the entry of *log* at *at* out of the model."""
        found = next((e for e in self.log if (e["log"], e["at"]) == (log, at)), None)
        if found is not None:
            self.log.remove(found)
        return found

    @precondition(lambda self: self.log)
    @rule(data=st.data(), back=st.integers(0, 60 * 24 * 20))
    def backdated_done(self, data, back):
        """A Done from before the latest Done or Skip only fills in the history.

        It can also be at the instant of an entry, and then it replaces that entry. The
        record of the steps stays.
        """
        at = data.draw(st.sampled_from(self.log))["at"] - timedelta(minutes=back)
        latest = at >= self.latest["at"]
        _run(self.store.complete_task(self.task_id, at))
        if latest:
            self._cleared("completions", at)
            return
        entry = self._take("completions", at)
        record = entry["record"] if entry else None
        self.log.append({"at": at, "log": "completions", "record": record})

    @precondition(lambda self: self.log)
    @rule(data=st.data(), back=st.integers(0, 60 * 24 * 20))
    def move(self, data, back):
        """Give an entry another time. It takes its record of the steps with it."""
        entry = data.draw(st.sampled_from(self.log))
        new = self.now - timedelta(minutes=back)
        move = {
            "completions": self.store.move_completion,
            "skips": self.store.move_skip,
        }[entry["log"]]
        _run(move(self.task_id, entry["at"].isoformat(), new.isoformat()))
        self.log.remove(entry)
        self._take(entry["log"], new)
        self.log.append({**entry, "at": new})

    @precondition(lambda self: self.log)
    @rule(data=st.data(), note=st.sampled_from(["", "Used the blue hose"]))
    def amend(self, data, note):
        """Change the note of an entry."""
        entry = data.draw(st.sampled_from(self.log))
        amend = {
            "completions": self.store.update_completion,
            "skips": self.store.update_skip,
        }[entry["log"]]
        _run(amend(self.task_id, entry["at"].isoformat(), {"note": note}))

    @rule()
    def restart(self):
        """Read the document again, as after a restart of Home Assistant."""
        document = json.loads(json.dumps(self.store._store.data))
        self.store = store_mod.HomeKeeperStore(_FakeHass())
        self.store._store.data = document
        _run(self.store.load())

    def _plan(self, text: str, tasks: dict) -> dict:
        plan = transfer.plan_import(text, tasks=tasks, assets={}, now=self.now)
        assert plan.ok, [p.as_dict() for p in plan.problems]
        (record,) = plan.records
        return record.payload

    def _export(self) -> str:
        document = transfer.build_document([self.task], [], now=self.now)
        return transfer.document_to_yaml(document)

    @rule()
    def export(self):
        self.file = self._export()

    @rule()
    def import_the_same_file(self):
        """An import of the file of now changes nothing, and a new home gets it all."""
        text = self._export()
        new = self._plan(text, {})
        assert new["steps"] == self.task["steps"]
        for log in ("completions", "skips"):
            assert self._records(new, log) == self._records(self.task, log)
        self.store._tasks[self.task_id] = self._plan(text, self.store._tasks)

    @precondition(lambda self: self.file)
    @rule()
    def an_older_file_keeps_the_checks(self):
        task = self._plan(self.file, copy.deepcopy(self.store._tasks))
        groups = steps_mod.task_steps(task)
        for index, step in enumerate(groups):
            if not steps_mod.sub_steps(groups, index):
                assert step["done"] == self.shown.get(step["id"], False)

    @precondition(lambda self: self.log)
    @rule(data=st.data())
    def undo(self, data):
        """Delete any entry. Only the latest one gives its checks back."""
        entry = data.draw(st.sampled_from(self.log))
        latest = self.latest["at"] == entry["at"]
        remove = {
            "completions": self.store.delete_completion,
            "skips": self.store.delete_skip,
        }[entry["log"]]
        _run(remove(self.task_id, entry["at"].isoformat()))
        self.log.remove(entry)
        if latest and (record := entry["record"]):
            # Each step shows again what it showed at the Done, except that the
            # sub-steps of today decide for a group.
            for step_id in (record["checked"] | record["groups"]) & set(self.levels):
                self.shown[step_id] = True
            self._sum_up()

    @staticmethod
    def _records(task: dict, log: str) -> dict:
        """The record of the steps on each entry of *log*, by date."""
        return {
            entry["ts"]: (
                {
                    "checked": set(entry["steps_checked"]),
                    "groups": set(entry.get("steps_groups_checked", [])),
                    "total": entry["steps_total"],
                }
                if "steps_total" in entry
                else None
            )
            for entry in task.get(log) or []
        }

    @invariant()
    def each_entry_keeps_its_record(self):
        for log in ("completions", "skips"):
            assert self._records(self.task, log) == {
                e["at"].isoformat(): e["record"] for e in self.log if e["log"] == log
            }

    @invariant()
    def the_list_is_that_of_the_model(self):
        stored = self.task["steps"]
        assert {s["id"]: s["done"] for s in stored} == self.shown
        assert [(s["id"], s.get("indent", 0)) for s in stored] == list(
            self.levels.items()
        )

    @invariant()
    def a_group_is_done_exactly_when_its_sub_steps_are(self):
        done = {s["id"]: s["done"] for s in self.task["steps"]}
        for step_id, subs in self.groups.items():
            if subs:
                assert done[step_id] == all(done[sub] for sub in subs)

    @invariant()
    def the_count_is_that_of_the_steps_with_no_sub_steps(self):
        counts = steps_mod.step_counts(self.task)
        assert counts["total"] == len(self.counted)
        assert counts["done"] == sum(self.shown[i] for i in self.counted)
        assert 0 <= counts["done"] <= counts["total"]


TaskStepsLifeCycle.TestCase.settings = settings(
    max_examples=int(os.environ.get("HK_STATEFUL_EXAMPLES", "300")),
    stateful_step_count=15,
    deadline=None,
    derandomize=not os.environ.get("HK_STATEFUL_SEARCH"),
    database=None,
)
TestTaskStepsLifeCycle = TaskStepsLifeCycle.TestCase


TaskLifeCycleAllTypes.TestCase.settings = settings(
    # Fixed in CI. `HK_STATEFUL_EXAMPLES` lets a developer search longer by hand.
    max_examples=int(os.environ.get("HK_STATEFUL_EXAMPLES", "600")),
    stateful_step_count=15,
    deadline=None,
    # `HK_STATEFUL_SEARCH=1` draws new sequences on each run for a long search.
    derandomize=not os.environ.get("HK_STATEFUL_SEARCH"),
    database=None,
)
TestTaskLifeCycleAllTypes = TaskLifeCycleAllTypes.TestCase


# ── Sequences that the machine found ─────────────────────────────────────────

_NOW = datetime(2026, 3, 1, 12, tzinfo=ZoneInfo("UTC"))


def _one_off() -> dict:
    return models.build_task(_payload("one-off", _NOW), now=_NOW)


def test_one_off_skip_done_undo_stays_dormant():
    task = _one_off()
    r.skip_occurrence(task, now=_NOW)
    later = _NOW + timedelta(hours=1)
    r.apply_completion(task, later, now=later)
    r.remove_completion(task, later.isoformat(), now=later)
    assert task["next_due"] is None
    assert len(task["skips"]) == 1


def test_one_off_snooze_done_undo_gives_back_the_snooze_date():
    task = _one_off()
    snoozed = _NOW + timedelta(days=5)
    r.defer(task, snoozed, now=_NOW)
    later = _NOW + timedelta(hours=1)
    r.apply_completion(task, later, now=later)
    r.remove_completion(task, later.isoformat(), now=later)
    assert task["next_due"] == snoozed.isoformat()


def test_a_task_with_no_type_completes_as_floating():
    task = {"interval": 3, "unit": "days", "next_due": _NOW.isoformat()}
    r.apply_completion(task, _NOW, now=_NOW)
    assert task["next_due"] == (_NOW + timedelta(days=3)).isoformat()


def test_a_log_edit_on_a_task_with_no_log_key():
    task = {"recurrence_type": "floating", "interval": 3, "unit": "days"}
    assert r.remove_completion(task, _NOW.isoformat(), now=_NOW)["completions"] == []
    with pytest.raises(ValueError, match="no completion"):
        r.move_completion(
            {"recurrence_type": "floating"}, _NOW.isoformat(), "x", now=_NOW
        )
