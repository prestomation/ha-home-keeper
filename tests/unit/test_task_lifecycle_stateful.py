"""Task life cycle of every recurrence type as a state machine.

Each rule is 1 action that the store accepts: tick, Done, skip, snooze, due today,
trigger, undo of the latest Done, delete of any completion or skip, and a move of any
completion. The preconditions copy the gates of the store. After each step the
invariants say:

1. ``last_completed`` is the latest completion ``ts``, or None.
2. A one-off is due only when its completion log and its skip log are both empty.
3. An undo straight after Done gives back the ``next_due`` from before Done (goal G4).
4. Every stored date is aware.

A second machine, ``MeterLog``, drives the log of a usage task with readings. It
compares the baseline of the meter and each ``meter_start`` with a plain list of events.

A third machine, ``TaskStepsLifeCycle``, does the same for the checklist of a task
(#658), through the store.

The plain tests at the end keep each sequence that the machine found as 1 step test.

Run just these: `pytest tests/unit -m property`.
"""

from __future__ import annotations

import copy
import itertools
import json
import os
import types
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

import hk_lifecycle as lifecycle
import hk_models as models
import hk_recurrence as r
import hk_sensor_tasks as sensor_tasks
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

    @precondition(lambda self: self.before_done is not None)
    @rule()
    def complete_again_at_the_same_instant(self):
        # The second Done takes the place of the first, so an undo removes both.
        r.apply_completion(self.task, self.now, now=self.now, due_time=self.due_time)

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


# ── The meter of a usage task ────────────────────────────────────────────────

_LOGS = ("completions", "skips")
_FIELDS = ("note", "reading")
# Whether the sensor is available. It is, most of the time.
_KNOWN = st.sampled_from([True, True, True, False])


class MeterLog(RuleBasedStateMachine):
    """The log of 1 usage task, driven by the pure functions that the store calls.

    The model is a list of events in the order of their effect: each log entry that set
    the meter, and each time that the user set it by hand. The baseline is the value of
    the last event, and an entry replaced the value of the event before it. An entry
    that only fills in the log is in ``logged`` and not in the list. An entry with no
    reading has the value None until the watcher gives the first reading after it.

    ``meters`` has the meter of each entry, and ``""`` for a time with no meter. An
    entry of another meter moves nothing and is in no usage figure.

    Each value is used 1 time only, so 2 events are never equal by accident. 1 of the
    first values is 0, which is a reading like each other one.
    """

    @initialize(zero_at=st.integers(0, 6))
    def add(self, zero_at):
        self.values = (n + 0.25 if n != zero_at else 0.0 for n in itertools.count())
        self.now = _START
        self.start = self._value()
        self.events: list[dict] = []
        self.logged: dict[tuple[str, str], float | None] = {}
        self.cleared: set[tuple[str, str]] = set()
        self.meter = "sensor.probe"
        self.meters: dict[tuple[str, str], str] = {}
        self.task = models.build_task(
            {
                "name": "x",
                "recurrence_type": "sensor",
                "sensor": self._binding(self.start),
            },
            now=self.now,
        )

    def _binding(self, baseline: float) -> dict:
        return {
            "entity_id": self.meter,
            "mode": "usage",
            "target": 100,
            "baseline": baseline,
        }

    def _value(self) -> float:
        return next(self.values)

    def _reading(self, known: bool) -> float | None:
        """The reading of a new entry, or None while the sensor is not available."""
        return self._value() if known else None

    def _tick(self) -> str:
        """The next moment."""
        self.now += timedelta(minutes=10)
        return self.now.isoformat()

    # ── the model ──

    def _entries(self) -> list[dict]:
        return [event for event in self.events if event["log"]]

    def _event(self, log: str, ts: str) -> dict | None:
        return next(
            (e for e in self._entries() if (e["log"], e["ts"]) == (log, ts)), None
        )

    def _stamps(self) -> list[tuple[str, bool]]:
        return [self._order(log, e["ts"]) for log in _LOGS for e in self.task[log]]

    @staticmethod
    def _order(log: str, ts: str) -> tuple[str, bool]:
        """A skip is before a completion at the same instant."""
        return (ts, log == "completions")

    def _expected(self, upto: int | None = None) -> float | None:
        events = self.events[:upto]
        return events[-1]["value"] if events else self.start

    def _model_set(self, event: dict, value: float | None) -> None:
        """A new value of the latest entry wins over a later setting by hand."""
        event["value"] = value
        if event is self._entries()[-1]:
            del self.events[self.events.index(event) + 1 :]

    def _model_record(self, log: str, ts: str, value: float | None) -> None:
        self.cleared.discard((log, ts))
        self.meters[(log, ts)] = self.meter
        event = self._event(log, ts)
        if event:
            if value is not None or event is self._entries()[-1]:
                self._model_set(event, value)
        elif self._order(log, ts) == max(self._stamps()):
            self.logged.pop((log, ts), None)
            self.events.append({"log": log, "ts": ts, "value": value})
        else:
            self.logged[(log, ts)] = value

    def _model_drop(self, log: str, ts: str) -> None:
        self.cleared.discard((log, ts))
        del self.meters[(log, ts)]
        event = self._event(log, ts)
        if event:
            self.events.remove(event)
        else:
            del self.logged[(log, ts)]

    # ── the store ──

    def _done(self, ts: str, value: float | None) -> None:
        before = dict(self.task)
        when = datetime.fromisoformat(ts)
        metadata = {} if value is None else {"reading": value}
        r.apply_completion(self.task, when, now=self.now, metadata=metadata)
        sensor_tasks.record_decision(self.task, "completions", ts, value, before=before)
        self._model_record("completions", ts, value)

    def _edit(self, log: str, entry: dict, reading: float | None) -> float | None:
        old = dict(entry)
        edit = r.update_completion if log == "completions" else r.update_skip
        edit(self.task, entry["ts"], {"note": "n", "reading": reading}, fields=_FIELDS)
        return sensor_tasks.edit_reading(self.task, log, entry["ts"], old)

    def _delete(self, log: str, entry: dict) -> None:
        before = dict(self.task)
        if log == "completions":
            r.remove_completion(self.task, entry["ts"], now=self.now)
        else:
            r.remove_skip(self.task, entry["ts"])
        sensor_tasks.delete_decision(self.task, log, entry, before=before)
        self._model_drop(log, entry["ts"])

    def _draw(self, data) -> tuple[str, dict]:
        return data.draw(
            st.sampled_from([(log, e) for log in _LOGS for e in self.task[log]])
        )

    has_log = precondition(lambda self: self._stamps())

    # ── the actions ──

    @rule(known=_KNOWN)
    def done(self, known):
        self._done(self._tick(), self._reading(known))

    @rule(back=st.integers(1, 90), known=_KNOWN)
    def late_done(self, back, known):
        self._tick()
        ts = (self.now - timedelta(minutes=back)).isoformat()
        self._done(ts, self._reading(known))

    @precondition(lambda self: self.task["completions"])
    @rule(data=st.data(), known=_KNOWN)
    def second_done_at_the_same_instant(self, data, known):
        ts = data.draw(st.sampled_from(self.task["completions"]))["ts"]
        self._done(ts, self._reading(known))

    @precondition(lambda self: self.task["sensor"].get("baseline") is None)
    @rule()
    def the_watcher_reads_the_meter_again(self):
        """Each latest entry with no value gets the first reading after it."""
        value = self._value()
        sensor_tasks.set_baseline(self.task, value)
        for event in reversed(self.events):
            if event["value"] is not None:
                break
            event["value"] = value

    @rule(known=_KNOWN, wait=st.booleans())
    def skip(self, known, wait):
        """With no wait, the skip can be at the same instant as a completion."""
        ts = self.now.isoformat()
        if wait or ts in [e["ts"] for e in self.task["skips"]]:
            ts = self._tick()
        value, before = self._reading(known), dict(self.task)
        when = datetime.fromisoformat(ts)
        metadata = {} if value is None else {"reading": value}
        r.skip_occurrence(self.task, now=when, metadata=metadata)
        sensor_tasks.record_decision(self.task, "skips", ts, value, before=before)
        self._model_record("skips", ts, value)

    @has_log
    @rule(data=st.data())
    def edit_only_the_note(self, data):
        log, entry = self._draw(data)
        assert self._edit(log, entry, entry.get("reading")) is None

    @has_log
    @rule(data=st.data())
    def clear_a_reading(self, data):
        log, entry = self._draw(data)
        if self.meters[(log, entry["ts"])] != self.meter:
            self.logged[(log, entry["ts"])] = None
        elif entry.get("reading") is not None:
            self.cleared.add((log, entry["ts"]))
        assert self._edit(log, entry, None) is None

    @has_log
    @rule(data=st.data())
    def set_or_correct_a_reading(self, data):
        log, entry = self._draw(data)
        ts, value, before = entry["ts"], self._value(), self._expected()
        moved = self._edit(log, entry, value)
        self.cleared.discard((log, ts))
        event = self._event(log, ts)
        if event:
            self._model_set(event, value)
        elif (
            self.logged[(log, ts)] is None
            and self.meters[(log, ts)] == self.meter
            and self._order(log, ts) == max(self._stamps())
        ):
            # The first number that the user gives to the latest entry is a reading of
            # this meter.
            self._model_record(log, ts, value)
        else:
            self.logged[(log, ts)] = value
        assert moved == (value if self._expected() != before else None)

    @has_log
    @rule(data=st.data())
    def delete(self, data):
        self._delete(*self._draw(data))

    @has_log
    @rule(data=st.data(), back=st.integers(0, 120))
    def move(self, data, back):
        log, entry = self._draw(data)
        old, before, reading = dict(entry), dict(self.task), entry.get("reading")
        # A whole number of 10 minutes can be the instant of a different entry.
        new_ts = (self.now - timedelta(minutes=back)).isoformat()
        change = r.move_completion if log == "completions" else r.move_skip
        change(self.task, old["ts"], new_ts, now=self.now)
        sensor_tasks.move_decision(self.task, log, old, new_ts, before=before)
        [moved] = [e for e in self.task[log] if e["ts"] == new_ts]
        assert moved.get("reading") == reading
        if new_ts == old["ts"]:
            return
        if new_ts in [e["ts"] for e in before[log]]:
            self._model_drop(log, new_ts)
        self.meters[(log, new_ts)] = self.meters.pop((log, old["ts"]))
        if (log, old["ts"]) in self.cleared:
            self.cleared.remove((log, old["ts"]))
            self.cleared.add((log, new_ts))
        event = self._event(log, old["ts"])
        if event is None:
            self.logged[(log, new_ts)] = self.logged.pop((log, old["ts"]))
            return
        others = [e for e in self._entries() if e is not event]
        places = [self._order(e["log"], e["ts"]) for e in others]
        was = sum(at < self._order(log, old["ts"]) for at in places)
        place = sum(at < self._order(log, new_ts) for at in places)
        event["ts"] = new_ts
        if was != place:
            self.events.remove(event)
            at = (
                len(self.events)
                if place == len(others)
                else self.events.index(others[place])
            )
            self.events.insert(at, event)

    @rule()
    def set_the_meter(self):
        value = self._value()
        self.task["sensor"]["baseline"] = value
        self.events.append({"log": None, "ts": None, "value": value})

    @rule()
    def change_the_type_and_back(self):
        """A floating task keeps typed readings, and they are not of the meter."""
        floating = {"recurrence_type": "floating", "interval": 3, "unit": "days"}
        self.task = models.merge_update(self.task, floating, now=self.now)
        self.start = self._value()
        ts, value = self._tick(), self._value()
        before = dict(self.task)
        r.apply_completion(
            self.task, self.now, now=self.now, metadata={"reading": value}
        )
        sensor_tasks.record_decision(self.task, "completions", ts, value, before=before)
        self.meters[("completions", ts)] = ""
        self._new_meter()

    @rule(entity=st.sampled_from(["sensor.probe", "sensor.other"]))
    def change_the_sensor(self, entity):
        """A wrong sensor and back: the old entries count again."""
        if entity != self.meter:
            self.meter, self.start = entity, self._value()
            self._new_meter()

    @rule()
    def edit_the_task(self):
        """An edit with the same meter changes nothing in the log."""
        edit = {"name": "y", "sensor": {**self.task["sensor"], "target": 200}}
        self.task = models.merge_update(self.task, edit, now=self.now)

    def _new_meter(self):
        usage = {"recurrence_type": "sensor", "sensor": self._binding(self.start)}
        self.task = models.merge_update(self.task, usage, now=self.now)
        self.events = []
        self.cleared = set()
        self.logged = {
            (log, e["ts"]): e.get("reading") for log in _LOGS for e in self.task[log]
        }

    # ── the rules ──

    @invariant()
    def the_baseline_is_the_value_of_the_last_event(self):
        if hasattr(self, "task"):
            assert self.task["sensor"].get("baseline") == self._expected()

    @invariant()
    def each_entry_keeps_the_value_that_it_replaced(self):
        if not hasattr(self, "task"):
            return
        for log in _LOGS:
            for entry in self.task[log]:
                key = (log, entry["ts"])
                event = self._event(*key)
                if event is None:
                    assert "meter_start" not in entry
                    value = self.logged[key]
                else:
                    at = self.events.index(event)
                    assert entry["meter_start"] == self._expected(at)
                    value = event["value"]
                shown = entry.get("reading", entry.get(sensor_tasks.METER_SET))
                assert shown == value
                if key in self.cleared:
                    assert "reading" not in entry
                meter = self.meters[key]
                assert entry.get("old_meter") == (
                    None if meter == self.meter else meter
                )

    @invariant()
    def the_usage_figures_are_of_this_meter_only(self):
        if not hasattr(self, "task"):
            return
        gaps, last = [], None
        for entry in sorted(
            self.task["completions"], key=lambda e: datetime.fromisoformat(e["ts"])
        ):
            if self.meters[("completions", entry["ts"])] != self.meter:
                last = None
            elif "reading" in entry:
                if last is not None and entry["reading"] >= last:
                    gaps.append(entry["reading"] - last)
                last = entry["reading"]
        assert sensor_tasks.usage_intervals(self.task) == gaps

    def teardown(self):
        """An undo of everything gives the first baseline, or the last one by hand."""
        if not hasattr(self, "task"):
            return
        while entries := [(log, e) for log in _LOGS for e in self.task[log]]:
            self._delete(*entries[len(entries) // 2])
            self.the_baseline_is_the_value_of_the_last_event()
        by_hand = [e["value"] for e in self.events]
        assert self.task["sensor"].get("baseline") == [self.start, *by_hand][-1]


MeterLog.TestCase.settings = TaskLifeCycleAllTypes.TestCase.settings
TestMeterLog = MeterLog.TestCase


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
