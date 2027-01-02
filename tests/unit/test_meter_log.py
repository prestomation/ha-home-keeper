"""The start of a usage meter, calculated from the log (``meter_log``).

``Conversion`` runs a random history with the code of version 0.40.0 (``meter_040``),
converts the task after each step, and compares the start, the due state and each undo.
``MeterLog`` in ``test_task_lifecycle_stateful.py`` does the same for the new code.
"""

from __future__ import annotations

import copy
import os
from datetime import UTC, datetime, timedelta

import hk_meter_log as ml
import hk_recurrence as r
import hk_sensor_tasks as sensor_tasks
import meter_040 as old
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

START = datetime(2026, 3, 1, 12, tzinfo=UTC)
LOGS = ("completions", "skips")


def usage(start=None, completions=(), skips=(), **over):
    """A usage task as an older version stored it."""
    done = [e["ts"] for e in completions]
    return {
        "recurrence_type": "sensor",
        "created": START.isoformat(),
        "last_completed": max(done) if done else None,
        "completions": [dict(e) for e in completions],
        "skips": [dict(e) for e in skips],
        "next_due": None,
        "sensor": {
            "mode": "usage",
            "entity_id": "sensor.km",
            "target": 100,
            "baseline": start,
            **over,
        },
    }


def at(hour, reading=None, **keys):
    """A log entry. A key with the value ``...`` is left out."""
    entry = {"ts": (START + timedelta(hours=hour)).isoformat()}
    if reading is not None:
        entry["reading"] = reading
    return {**entry, **keys}


def converted(task):
    task = copy.deepcopy(task)
    ml.convert(task)
    ml.write_output(task)
    return task


def delete(task, log, ts, now=START):
    remove = r.remove_completion if log == "completions" else None
    if remove:
        remove(task, ts, now=now)
    else:
        r.remove_skip(task, ts)


def edit(task, log, ts, reading):
    entry = ml.entry_at(task, log, ts)
    before = dict(entry)
    change = r.update_completion if log == "completions" else r.update_skip
    change(task, ts, {"reading": reading}, fields=("reading",))
    ml.after_edit(task, ml.entry_at(task, log, ts), before)


class Conversion(RuleBasedStateMachine):
    """Random actions of version 0.40.0, and a conversion after each one."""

    @initialize(start=st.sampled_from([None, 0.0]), legacy=st.integers(0, 2))
    def add(self, start, legacy):
        """*legacy* entries are from before ``meter_start`` existed."""
        self.now, self.count = START, 1000.0
        # Each start comes from a Done or a skip of now.
        self.plain = not legacy
        # A task of a version from before ``meter_start`` has the last reading as start.
        log = [at(hour - 9, 100.0 + hour) for hour in range(legacy)]
        self.task = usage(log[-1]["reading"] if log else start, log)

    def _value(self, known=True):
        """A new number, so 2 readings are never equal by accident."""
        self.count += 1.5
        return self.count if known else None

    def _tick(self, minutes=10):
        self.now += timedelta(minutes=minutes)
        return self.now

    def _all(self, task=None):
        """Each entry, oldest first."""
        entries = [(log, e) for log in LOGS for e in (task or self.task)[log]]
        return sorted(entries, key=lambda item: datetime.fromisoformat(item[1]["ts"]))

    has_log = precondition(lambda self: self._all())

    @rule(known=st.sampled_from([True, True, False]))
    def done(self, known):
        old.done(self.task, self._tick(), self._value(known), self.now)

    @rule(known=st.sampled_from([True, True, False]))
    def skip(self, known):
        old.skip(self.task, self._tick(), self._value(known))

    @rule(back=st.integers(1, 90), known=st.booleans())
    def late_done(self, back, known):
        when = self._tick() - timedelta(minutes=back, seconds=self.count % 60)
        old.done(self.task, when, self._value(known), self.now)

    @has_log
    @rule(data=st.data(), known=st.booleans())
    def edit(self, data, known):
        self.plain = False
        log, entry = data.draw(st.sampled_from(self._all()))
        old.edit(self.task, log, entry["ts"], self._value(known))

    @has_log
    @rule(data=st.data())
    def delete(self, data):
        log, entry = data.draw(st.sampled_from(self._all()))
        old.delete(self.task, log, entry["ts"], self.now)

    @has_log
    @rule(data=st.data(), back=st.integers(0, 120))
    def move(self, data, back):
        self.plain = False
        log, entry = data.draw(st.sampled_from(self._all()))
        self._value()
        when = self._tick() - timedelta(minutes=back, seconds=self.count % 60)
        old.move(self.task, log, entry["ts"], when.isoformat(), self.now)

    @rule()
    def start_by_hand(self):
        self.plain = False
        self.task["sensor"]["baseline"] = self._value()

    @rule()
    def meter_replacement(self):
        """The watcher starts again from a lower value."""
        self.plain = False
        self._value()
        self.task["sensor"]["baseline"] = self.count / 1000

    @precondition(lambda self: self.task["sensor"]["baseline"] is None)
    @rule()
    def the_watcher_reads_the_meter_again(self):
        self.plain = False
        self.task["sensor"]["baseline"] = self._value()

    # ── the comparison ──

    @staticmethod
    def _undo_order(entries):
        """*entries* from the latest back, up to a Done with no ``meter_start``.

        Version 0.40.0 then lost the start: it used the reading of the Done before, or
        none. The start stays now (``test_an_undo_down_to_a_late_done``).
        """
        for place, (log, entry) in enumerate(reversed(entries)):
            if place and "meter_start" not in entry:
                return
            yield log, entry

    def _same(self, was, new, why):
        """The start and the due state are the same in both versions."""
        start = was["sensor"]["baseline"]
        assert ml.baseline(new) == start, why
        for reading in (None, self.count, (start or 0) + 99, (start or 0) + 100):
            args = {"reading": reading, "now": self.now + timedelta(days=1)}
            # A task with no ``count_start`` counts from the stored value.
            assert sensor_tasks.evaluate_usage(
                new, **args
            ) == sensor_tasks.evaluate_usage(was, **args), why

    @invariant()
    def the_conversion_changes_nothing(self):
        if not hasattr(self, "task"):
            return
        new = converted(self.task)
        self._same(self.task, new, "start")
        assert new["next_due"] == self.task["next_due"]
        again = copy.deepcopy(new)
        assert ml.convert(again) is False
        ml.write_output(again)
        assert again == new

        entries = self._all()
        for log, entry in entries:
            was, now = copy.deepcopy(self.task), copy.deepcopy(new)
            old.delete(was, log, entry["ts"], self.now)
            delete(now, log, entry["ts"], self.now)
            self._same(was, now, "undo of 1 entry")
        was, now = copy.deepcopy(self.task), copy.deepcopy(new)
        for log, entry in self._undo_order(entries):
            old.delete(was, log, entry["ts"], self.now)
            delete(now, log, entry["ts"], self.now)
            self._same(was, now, "undo from the latest entry back")

    @precondition(lambda self: self.plain)
    @invariant()
    def an_undo_of_an_older_entry_and_then_the_latest_is_the_same(self):
        """Also when the older one is a Done that the user added with an old date."""
        entries = self._all()
        for index, older in enumerate(entries[:-1]):
            was, now = copy.deepcopy(self.task), converted(self.task)
            rest = entries[:index] + entries[index + 1 :]
            if any("meter_start" not in entry for _log, entry in rest):
                continue
            for log, entry in [older, *self._undo_order(rest)]:
                old.delete(was, log, entry["ts"], self.now)
                delete(now, log, entry["ts"], self.now)
                self._same(was, now, "undo of an older entry, then from the latest")

    @invariant()
    def the_next_action_has_the_same_effect(self):
        if not hasattr(self, "task"):
            return
        new = converted(self.task)
        when = self.now + timedelta(minutes=1)
        for reading in (self.count + 1, None):
            was, now = copy.deepcopy(self.task), copy.deepcopy(new)
            old.done(was, when, reading, when)
            before = copy.deepcopy(now)
            metadata = {} if reading is None else {"reading": reading}
            r.apply_completion(now, when, now=when, metadata=metadata)
            ml.record(now, "completions", when.isoformat(), before)
            self._same(was, now, "done")
        if self._all():
            log, entry = self._all()[-1]
            was, now = copy.deepcopy(self.task), copy.deepcopy(new)
            old.edit(was, log, entry["ts"], self.count + 1)
            edit(now, log, entry["ts"], self.count + 1)
            self._same(was, now, "edit of the latest reading")

    @invariant()
    def an_older_version_reads_the_new_file(self):
        """A downgrade: the start and the undo of the latest entry are the same."""
        if not hasattr(self, "task"):
            return
        new = converted(self.task)
        assert new["sensor"]["baseline"] == self.task["sensor"]["baseline"]
        was = copy.deepcopy(self.task)
        for log, entry in self._undo_order(self._all()):
            old.delete(was, log, entry["ts"], self.now)
            old.delete(new, log, entry["ts"], self.now)
            assert new["sensor"]["baseline"] == was["sensor"]["baseline"]


Conversion.TestCase.settings = settings(
    max_examples=int(os.environ.get("HK_STATEFUL_EXAMPLES", "300")),
    stateful_step_count=12,
    deadline=None,
    derandomize=not os.environ.get("HK_STATEFUL_SEARCH"),
    database=None,
)
TestConversion = pytest.mark.property(Conversion.TestCase)


# ── the rule, 1 example for each case ────────────────────────────────────────


def _task(start=0.0, completions=(), skips=()):
    """A converted task, where each entry kept the value that it replaced."""
    return converted(usage(start, completions, skips))


def _plain(start=0.0, completions=(), skips=()):
    """A task of this version: the log has readings, and nothing else."""
    return {**usage(None, completions, skips), "count_start": {"value": start}}


def test_the_start_is_the_value_of_the_latest_item():
    task = _plain(5, [at(2, 200), at(1, 100)], [at(3, 300)])
    assert ml.baseline(task) == 300
    delete(task, "skips", at(3)["ts"])
    assert ml.baseline(task) == 200
    delete(task, "completions", at(1)["ts"])
    assert ml.baseline(task) == 200
    delete(task, "completions", at(2)["ts"])
    assert ml.baseline(task) == 5


def test_a_skip_is_before_a_completion_at_the_same_time():
    assert ml.baseline(_plain(0, [at(1, 100)], [at(1, 200)])) == 100


def test_an_entry_says_nothing_with_no_reading_or_with_another_meter():
    entries = [at(1, 100), at(2), at(3, 300, old_meter="sensor.old")]
    assert ml.baseline(_plain(0, entries)) == 100


def test_0_is_a_reading():
    assert ml.baseline(_plain(7, [at(1, 0)])) == 0


@pytest.mark.parametrize(
    "bad", [{"ts": "x", "reading": 9}, {"reading": 9}, None, {"ts": "2026-03-09"}]
)
def test_an_entry_with_no_valid_time_is_left_out(bad):
    task = {**_plain(0, [at(1, 100)]), "skips": [bad]}
    assert ml.baseline(task) == 100
    ml.set_start(task, 5, START)
    assert ml.baseline(task) == 5


def test_a_log_that_is_not_a_list_is_empty():
    assert ml.baseline({**_plain(4), "completions": None, "skips": {"a": 1}}) == 4


def test_only_a_usage_task_has_a_start():
    for task in (
        {**_plain(4), "recurrence_type": "floating"},
        {**_plain(4), "sensor": {"mode": "threshold", "entity_id": "sensor.km"}},
        {**_plain(4), "sensor": None},
    ):
        assert ml.usage_binding(task) is None
        assert ml.baseline(task) is None
        assert ml.meter_id(task) == ""
        before = copy.deepcopy(task)
        ml.write_output(task)
        assert ml.convert(task) is False
        assert task == before


def test_a_start_by_hand_is_later_than_each_entry():
    task = _plain(0, [at(5, 100)])
    ml.set_start(task, 40, START + timedelta(hours=5))
    after = START + timedelta(hours=5, microseconds=1)
    assert task["count_start"] == {"value": 40, "ts": after.isoformat()}
    # An edit, a delete and a late Done of an older entry leave it.
    edit(task, "completions", at(5)["ts"], 120)
    assert ml.baseline(task) == 40
    task["completions"].append(at(4, 90))
    delete(task, "completions", at(5)["ts"])
    assert ml.baseline(task) == 40
    task["completions"].append({"ts": after.isoformat(), "reading": 50})
    assert ml.baseline(task) == 50

    ml.set_start(task, 60, START + timedelta(hours=9))
    assert task["count_start"]["ts"] == at(9)["ts"]


def test_a_start_by_hand_stays_when_a_date_in_the_future_is_corrected():
    """A Done with the wrong month does not hold the start until that month."""
    task = _plain(0, [at(900, 500), at(901)])
    ml.set_start(task, 600, START)
    assert task["completions"] == [at(900, 500, meter_set=600), at(901)]
    # The edit of a task does the same, and it does not change the stored task.
    stored = _plain(0, [at(900, 500)])
    edited = {**stored, "sensor": {**stored["sensor"], "baseline": 600}}
    ml.change_meter(edited, stored, START)
    assert edited["completions"] == [at(900, 500, meter_set=600)]
    assert stored["completions"] == [at(900, 500)]
    assert ml.baseline(task) == 600
    delete(task, "completions", at(900)["ts"])
    assert ml.baseline(task) == 600
    task["completions"].append(at(1, 700))
    assert ml.baseline(task) == 700


def test_a_start_by_the_watcher_goes_away_with_the_entry():
    """The Done had a typo, 1,080,000. Then the meter shows 108,000."""
    task = _plain(100_000, [at(1, 1_080_000)])
    ml.watcher_start(task, 108_000)
    assert ml.baseline(task) == 108_000
    assert task["completions"][0]["reading"] == 1_080_000
    delete(task, "completions", at(1)["ts"])
    assert ml.baseline(task) == 100_000


def test_a_start_by_the_watcher_with_no_entry_is_the_first_start():
    task = _plain(500)
    ml.watcher_start(task, 3)
    assert task["count_start"] == {"value": 3}
    ml.set_start(task, 500, START)
    ml.watcher_start(task, 4)
    assert task["count_start"] == {"value": 4, "ts": START.isoformat()}
    unconverted = usage(None)
    ml.watcher_start(unconverted, 5)
    assert unconverted["count_start"] == {"value": 5}


def test_the_first_reading_is_the_value_of_each_entry_that_waits_for_it():
    waits = [at(hour, meter_set=None) for hour in (2, 3)]
    task = _plain(7, [at(1, 100), *waits])
    ml.watcher_start(task, 400)
    assert [e.get("meter_set") for e in task["completions"]] == [None, 400, 400]
    assert "meter_set" not in task["completions"][0]
    assert task["count_start"] == {"value": 7}

    task = _plain(None, [at(2, meter_set=None)])
    ml.watcher_start(task, 400)
    assert task["count_start"] == {"value": 400}
    assert task["completions"][0]["meter_set"] == 400


@pytest.mark.parametrize("log", LOGS)
def test_a_new_entry_with_no_reading(log):
    other = {"completions": "skips", "skips": "completions"}[log]
    entry = at(5)
    task = {**_plain(0), other: [at(1, 100)], log: [dict(entry)]}
    ml.record(task, log, entry["ts"], {log: []})
    assert task[log] == [{**entry, "meter_set": None}]
    assert ml.baseline(task) is None

    # An older one fills in the log only.
    task = {**_plain(0), other: [at(9, 100)], log: [dict(entry)]}
    ml.record(task, log, entry["ts"], {log: []})
    assert task[log] == [entry]
    # It keeps the value of an entry that it takes the place of.
    ml.record(task, log, entry["ts"], {log: [at(5, 60)]})
    assert task[log] == [{**entry, "meter_set": 60}]
    task[log] = [dict(entry)]
    ml.record(task, log, entry["ts"], {log: [at(5, meter_set=None)]})
    assert task[log] == [{**entry, "meter_set": None}]
    task[log] = [dict(entry)]
    ml.record(task, log, entry["ts"], {log: [at(5, 60, old_meter="sensor.old")]})
    assert task[log] == [entry]


def test_a_new_entry_with_a_reading_or_no_meter_needs_nothing():
    for task in (_plain(0, [at(1, 5)]), {"completions": [at(1)]}):
        before = copy.deepcopy(task)
        ml.record(task, "completions", at(1)["ts"], before)
        ml.record(task, "completions", "not in the log", before)
        assert task == before


def test_an_edit_of_a_reading():
    ts = at(1)["ts"]
    task = _plain(0, [at(1, 100)])
    edit(task, "completions", ts, None)
    assert task["completions"] == [at(1, meter_set=100)]
    assert ml.baseline(task) == 100
    edit(task, "completions", ts, 120)
    assert task["completions"] == [at(1, 120)]
    # A reading that stays the same does not remove the value of the watcher.
    ml.watcher_start(task, 9)
    edit(task, "completions", ts, 120)
    assert ml.baseline(task) == 9
    # With the reading gone, that value stays.
    edit(task, "completions", ts, None)
    assert task["completions"] == [at(1, meter_set=9)]


def test_an_edit_on_another_kind_of_task_writes_no_value():
    task = {"recurrence_type": "floating", "completions": [at(1, 5)]}
    edit(task, "completions", at(1)["ts"], None)
    assert task["completions"] == [at(1)]


def test_a_reading_that_is_typed_later_counts_in_the_figures():
    """2 entries of a floating task, which is a usage task now."""
    floating = {**usage(), "recurrence_type": "floating", "sensor": None}
    floating["completions"] = [at(1), at(2)]
    task = {**floating, "recurrence_type": "sensor", "sensor": usage(900)["sensor"]}
    ml.change_meter(task, floating, START + timedelta(hours=3))
    assert task["completions"] == [at(1, old_meter=""), at(2, old_meter="")]
    edit(task, "completions", at(1)["ts"], 40_000)
    edit(task, "completions", at(2)["ts"], 50_000)
    assert sensor_tasks.usage_intervals(task) == [10_000]
    assert ml.baseline(task) == 900


def test_each_reading_keeps_the_meter_that_it_is_from():
    """The attribute is a part of the meter, and the first meter comes back."""
    first = _plain(1, [at(1, 10), at(2), at(3, meter_set=None)], [at(4, 20)])
    trip = {**first, "sensor": {**first["sensor"], "attribute": "trip"}}
    trip["sensor"]["baseline"] = 3
    before = copy.deepcopy(first)
    ml.change_meter(trip, first, START)
    assert first == before
    assert trip["completions"] == [
        at(1, 10, old_meter="sensor.km"),
        at(2, old_meter="sensor.km"),
        at(3, old_meter="sensor.km"),
    ]
    assert trip["skips"] == [at(4, 20, old_meter="sensor.km")]
    assert ml.baseline(trip) == 3

    # An entry of the old meter does not count after a move to a later time.
    trip["skips"][0]["ts"] = at(9)["ts"]
    assert ml.baseline(trip) == 3
    trip["completions"].append(at(8, 5))
    back = {**trip, "sensor": {**first["sensor"], "baseline": None}}
    ml.change_meter(back, trip, START + timedelta(hours=10))
    assert back["completions"] == [
        at(1, 10),
        at(2),
        at(3),
        at(8, 5, old_meter="sensor.km:trip"),
    ]
    assert back["skips"] == [at(9, 20)]
    assert ml.baseline(back) is None


def test_an_entry_of_an_earlier_meter_edits():
    task = _plain(7, [at(1, 10, old_meter="sensor.old")])
    edit(task, "completions", at(1)["ts"], 12)
    assert task["completions"] == [at(1, 12, old_meter="sensor.old")]
    task["completions"][0]["meter_set"] = 3
    edit(task, "completions", at(1)["ts"], None)
    assert task["completions"] == [at(1)]
    assert ml.baseline(task) == 7


def test_a_task_with_no_meter_has_no_start():
    task = _plain(7, [at(1, 10)])
    floating = {**task, "recurrence_type": "floating", "sensor": None}
    ml.change_meter(floating, task, START)
    assert "count_start" not in floating
    assert floating["completions"] == [at(1, 10, old_meter="sensor.km")]
    empty = {"recurrence_type": "floating"}
    ml.change_meter(empty, {**empty}, START)
    assert empty == {"recurrence_type": "floating"}


def test_an_edit_with_the_same_meter_changes_only_a_different_start():
    task = _plain(7, [at(1, 10)])
    for sent, start in ((None, 10), (10, 10), (4, 4), (0, 0)):
        after = {**task, "sensor": {**task["sensor"], "baseline": sent}}
        ml.change_meter(after, task, START + timedelta(hours=2))
        assert ml.baseline(after) == after["sensor"]["baseline"] == start
        assert ("ts" in after["count_start"]) is (start != 10)
        assert after["completions"] == task["completions"]
    waits = _plain(None)
    del waits["sensor"]["baseline"]
    after = copy.deepcopy(waits)
    ml.change_meter(after, waits, START)
    assert after == waits


def test_a_renamed_sensor_keeps_its_old_readings():
    names = ["sensor.a", "sensor.a:trip", "sensor.ab", "", "sensor.a"]
    log = [{"ts": str(i), "old_meter": name} for i, name in enumerate(names)]
    task = {"completions": [*log[:2], {"ts": "x"}], "skips": log[2:]}
    assert ml.rename_meter(task, "sensor.a", "sensor.b") is True
    entries = [*task["completions"], *task["skips"]]
    found = [e.get("old_meter") for e in entries]
    assert found == ["sensor.b", "sensor.b:trip", None, "sensor.ab", "", "sensor.b"]
    assert ml.rename_meter(task, "sensor.a", "sensor.b") is False
    assert ml.rename_meter({}, "sensor.a", "sensor.b") is False


# ── older versions ───────────────────────────────────────────────────────────


def test_the_output_for_an_older_version():
    task = _plain(5, [at(1, 100), at(2)], [at(3, 300, old_meter=""), at(4, 400)])
    del task["sensor"]["baseline"]
    ml.write_output(task)
    assert [e["meter_start"] for e in task["completions"]] == [5, 100]
    assert [e["meter_start"] for e in task["skips"]] == [100, 100]
    assert task["sensor"]["baseline"] == 400
    # A start that waits for the sensor replaces a stored one only.
    for stored in ({}, {"baseline": 7}):
        waits = {**_plain(None), "sensor": {**usage()["sensor"], **stored}}
        if not stored:
            del waits["sensor"]["baseline"]
        ml.write_output(waits)
        assert waits["sensor"].get("baseline", "none") == (None if stored else "none")
    plain = usage(4, [at(1, 9)])
    before = copy.deepcopy(plain)
    ml.write_output(plain)
    assert plain == before


def test_the_conversion_keeps_a_start_that_is_not_the_reading():
    """The user set 250 after the Done, and a late Done only filled in the log."""
    log = [
        at(1, 100, meter_start=5),
        at(2, 70),
        at(3, 200, meter_start=100),
        at(4, meter_start=200),
    ]
    task = usage(250, log)
    assert ml.convert(task) is True
    assert [e.get("meter_set") for e in task["completions"]] == [None, 100, None, 250]
    assert task["count_start"] == {"value": 5}
    assert ml.convert(task) is False


def test_an_undo_down_to_a_late_done():
    """The late Done never set the meter, in any order of the undos."""
    skips = [at(1, 200, meter_start=0)]
    done = [at(9, 300, meter_start=200), at(5, 250)]
    task = converted(usage(300, done, skips))
    assert "meter_set" not in task["skips"][0]
    for order in ((9, 5), (5, 9)):
        now = copy.deepcopy(task)
        for hour in order:
            delete(now, "completions", at(hour)["ts"])
            assert ml.baseline(now) == (300 if order == (5, 9) and hour == 5 else 200)


def test_the_conversion_of_a_log_from_before_meter_start():
    task = usage(200, [at(1, 100), at(2, 200)])
    assert ml.convert(task) is True
    assert task["completions"] == [at(1, 100), at(2, 200)]
    assert task["count_start"] == {"value": None}


def test_a_task_that_an_older_version_changed_is_converted_again():
    task = _task(5, [at(1, 100, meter_start=5)])
    assert ml.baseline(task) == 5
    task["sensor"]["baseline"] = 60
    assert ml.convert(task) is True
    assert ml.baseline(task) == 60
    delete(task, "completions", at(1)["ts"])
    assert ml.baseline(task) == 5


def test_a_new_conversion_removes_the_old_mark():
    """The older version moved the start back to the reading of the entry."""
    task = converted(usage(150, [at(1, 100, meter_start=0)]))
    assert task["completions"][0]["meter_set"] == 150
    task["sensor"]["baseline"] = 100
    assert ml.convert(task) is True
    assert "meter_set" not in task["completions"][0]
    assert ml.baseline(task) == 100


def test_a_task_that_cannot_be_converted_keeps_its_start():
    task = usage(60, [at(1, 100)])
    ml.keep_start(task, START + timedelta(hours=2))
    assert ml.baseline(task) == 60
    assert ml.convert(task) is False
    task["completions"].append(at(3, 130))
    assert ml.baseline(task) == 130
