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

The plain tests at the end keep each sequence that the machine found as 1 step test.

Run just these: `pytest tests/unit -m property`.
"""

from __future__ import annotations

import itertools
import os
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

import hk_lifecycle as lifecycle
import hk_models as models
import hk_recurrence as r
import hk_sensor_tasks as sensor_tasks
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

    Each value is used 1 time only, so 2 events are never equal by accident.
    """

    @initialize()
    def add(self):
        self.values = itertools.count(1)
        self.now = _START
        self.start = next(self.values) + 0.25
        self.events: list[dict] = []
        self.logged: dict[tuple[str, str], float | None] = {}
        self.cleared: set[tuple[str, str]] = set()
        self.task = models.build_task(
            {
                "name": "x",
                "recurrence_type": "sensor",
                "sensor": self._binding(self.start),
            },
            now=self.now,
        )

    @staticmethod
    def _binding(baseline: float) -> dict:
        return {
            "entity_id": "sensor.probe",
            "mode": "usage",
            "target": 100,
            "baseline": baseline,
        }

    def _value(self) -> float:
        return next(self.values) + 0.25

    def _reading(self, known: bool) -> float | None:
        """The reading of a new entry, or None while the sensor is not available."""
        return self._value() if known else None

    def _tick(self, log: str) -> str:
        """The next moment. A skip is never at the same instant as a completion."""
        self.now += timedelta(minutes=10)
        return (self.now + timedelta(seconds=30 * (log == "skips"))).isoformat()

    # ── the model ──

    def _entries(self) -> list[dict]:
        return [event for event in self.events if event["log"]]

    def _event(self, log: str, ts: str) -> dict | None:
        return next(
            (e for e in self._entries() if (e["log"], e["ts"]) == (log, ts)), None
        )

    def _stamps(self) -> list[str]:
        return [e["ts"] for log in _LOGS for e in self.task[log]]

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
        event = self._event(log, ts)
        if event:
            if value is not None or event is self._entries()[-1]:
                self._model_set(event, value)
        elif ts == max(self._stamps()):
            self.logged.pop((log, ts), None)
            self.events.append({"log": log, "ts": ts, "value": value})
        else:
            self.logged[(log, ts)] = value

    def _model_drop(self, log: str, ts: str) -> None:
        self.cleared.discard((log, ts))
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
        sensor_tasks.delete_decision(self.task, entry, before=before)
        self._model_drop(log, entry["ts"])

    def _draw(self, data) -> tuple[str, dict]:
        return data.draw(
            st.sampled_from([(log, e) for log in _LOGS for e in self.task[log]])
        )

    has_log = precondition(lambda self: self._stamps())

    # ── the actions ──

    @rule(known=_KNOWN)
    def done(self, known):
        self._done(self._tick("completions"), self._reading(known))

    @rule(back=st.integers(1, 90), known=_KNOWN)
    def late_done(self, back, known):
        self._tick("completions")
        ts = (self.now - timedelta(minutes=back)).isoformat()
        self._done(ts, self._reading(known))

    @precondition(lambda self: self.task["completions"])
    @rule(data=st.data(), known=_KNOWN)
    def second_done_at_the_same_instant(self, data, known):
        ts = data.draw(st.sampled_from(self.task["completions"]))["ts"]
        self._done(ts, self._reading(known))

    @precondition(lambda self: self.task["sensor"]["baseline"] is None)
    @rule()
    def the_watcher_reads_the_meter_again(self):
        """Each latest entry with no value gets the first reading after it."""
        value = self._value()
        sensor_tasks.set_baseline(self.task, value)
        for event in reversed(self.events):
            if event["value"] is not None:
                break
            event["value"] = value

    @rule(known=_KNOWN)
    def skip(self, known):
        ts, value, before = self._tick("skips"), self._reading(known), dict(self.task)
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
        if entry.get("reading") is not None:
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
        elif self.logged[(log, ts)] is None and ts == max(self._stamps()):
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
        latest = self.now + timedelta(seconds=30 * (log == "skips"))
        new_ts = (latest - timedelta(minutes=back)).isoformat()
        change = r.move_completion if log == "completions" else r.move_skip
        change(self.task, old["ts"], new_ts, now=self.now)
        sensor_tasks.move_decision(self.task, log, old, new_ts, before=before)
        [moved] = [e for e in self.task[log] if e["ts"] == new_ts]
        assert moved.get("reading") == reading
        if new_ts == old["ts"]:
            return
        if new_ts in [e["ts"] for e in before[log]]:
            self._model_drop(log, new_ts)
        if (log, old["ts"]) in self.cleared:
            self.cleared.remove((log, old["ts"]))
            self.cleared.add((log, new_ts))
        event = self._event(log, old["ts"])
        if event is None:
            self.logged[(log, new_ts)] = self.logged.pop((log, old["ts"]))
            return
        others = [e for e in self._entries() if e is not event]
        was = sum(e["ts"] < old["ts"] for e in others)
        place = sum(e["ts"] < new_ts for e in others)
        event["ts"] = new_ts
        if was != place:
            self.events.remove(event)
            at = (
                len(self.events)
                if place == len(others)
                else self.events.index(others[place])
            )
            self.events.insert(at, event)

    @precondition(lambda self: self.task["sensor"]["baseline"] is not None)
    @rule()
    def set_the_meter(self):
        value = self._value()
        sensor_tasks.set_baseline(self.task, value)
        self.events.append({"log": None, "ts": None, "value": value})

    @rule()
    def change_the_type_and_back(self):
        """A floating task keeps typed readings, and they are not of the meter."""
        floating = {"recurrence_type": "floating", "interval": 3, "unit": "days"}
        self.task = models.merge_update(self.task, floating, now=self.now)
        self.start = self._value()
        ts, value = self._tick("completions"), self._value()
        before = dict(self.task)
        r.apply_completion(
            self.task, self.now, now=self.now, metadata={"reading": value}
        )
        sensor_tasks.record_decision(self.task, "completions", ts, value, before=before)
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
            assert self.task["sensor"]["baseline"] == self._expected()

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

    def teardown(self):
        """An undo of everything gives the first baseline, or the last one by hand."""
        if not hasattr(self, "task"):
            return
        while entries := [(log, e) for log in _LOGS for e in self.task[log]]:
            self._delete(*entries[len(entries) // 2])
            self.the_baseline_is_the_value_of_the_last_event()
        by_hand = [e["value"] for e in self.events]
        assert self.task["sensor"]["baseline"] == [self.start, *by_hand][-1]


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
