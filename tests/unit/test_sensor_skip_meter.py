"""Skipping a usage task actually defers it (issue #268).

Before this, skipping a meter task was a no-op that bounced straight back: it cleared
``next_due`` but left ``sensor.baseline`` alone, so ``evaluate_usage`` still saw the
target exceeded and re-armed the task on the very next watcher tick. Fixing it takes
two halves, and only doing the first leaves the bug half-alive — with the default
``combinator: "any"``, an elapsed time backstop re-arms the task no matter where the
meter stands. These tests pin both halves and the undo path.
"""

from datetime import datetime, timedelta, timezone
from itertools import pairwise

import hk_recurrence as r
import hk_sensor_tasks as st

TZ = timezone(timedelta(hours=-4))
NOW = datetime(2026, 8, 30, 9, tzinfo=TZ)


def usage_task(**sensor_over):
    """ "Change the oil every 5,000 miles", meter last anchored at 25,000."""
    sensor = {
        "mode": "usage",
        "entity_id": "sensor.odometer",
        "target": 5000,
        "baseline": 25000,
    }
    sensor.update(sensor_over)
    return {
        "id": "t1",
        "recurrence_type": "sensor",
        "created": "2026-01-01T00:00:00-04:00",
        "last_completed": None,
        "completions": [],
        "skips": [],
        "next_due": NOW.isoformat(),
        "sensor": sensor,
    }


def skip(task, *, now=NOW, reading=None):
    """What ``store.skip_task`` does: advance the schedule, then reset the meter."""
    metadata = {"reading": reading} if reading is not None else {}
    out = r.skip_occurrence(dict(task), now=now, metadata=metadata)
    out["sensor"] = dict(task["sensor"])
    if reading is not None:
        out["skips"][-1]["meter_start"] = out["sensor"].get("baseline")
        out["sensor"]["baseline"] = reading
    return out


# ── the regression ──────────────────────────────────────────────────────────


def test_an_unskipped_usage_task_arms_once_the_meter_passes_its_target():
    task = usage_task()
    task["next_due"] = None  # dormant, waiting on the meter
    assert st.evaluate_usage(task, reading=30000, now=NOW)["action"] == st.ACTION_ARM


def test_skipping_a_usage_task_does_not_re_arm_it_on_the_next_tick():
    """The bug: with the baseline left behind, this returned ``arm`` immediately."""
    out = skip(usage_task(), reading=30000)
    assert out["sensor"]["baseline"] == 30000
    assert st.evaluate_usage(out, reading=30000, now=NOW)["action"] is None


def test_a_skipped_usage_task_comes_due_one_full_interval_later():
    out = skip(usage_task(), reading=30000)
    assert st.evaluate_usage(out, reading=34999, now=NOW)["action"] is None
    assert st.evaluate_usage(out, reading=35000, now=NOW)["action"] == st.ACTION_ARM


# ── the time backstop, the other half ───────────────────────────────────────


def test_the_backstop_measures_from_the_skip_not_the_creation_date():
    """A skip is a decision about the task, so the calendar half defers with it.

    Without this, "every 5,000 miles or 6 months" would re-arm the moment the original
    six months elapsed, however recently the user skipped it — the meter half deferred
    and the calendar half not.
    """
    task = usage_task(also_every={"interval": 6, "unit": "months"})
    out = skip(task, reading=30000)
    due = st.backstop_due(out, out["sensor"])
    assert due == r.add_interval(NOW, 6, "months")


def test_a_skipped_task_with_a_backstop_stays_quiet_until_the_backstop_elapses():
    task = usage_task(also_every={"interval": 6, "unit": "months"})
    out = skip(task, reading=30000)
    # Five months on, meter untouched: neither half is met.
    assert (
        st.evaluate_usage(out, reading=30000, now=NOW + timedelta(days=150))["action"]
        is None
    )
    # Past six months: the backstop alone arms it, which is what `any` means.
    assert (
        st.evaluate_usage(out, reading=30000, now=NOW + timedelta(days=200))["action"]
        == st.ACTION_ARM
    )


def test_the_backstop_still_falls_back_to_created_when_nothing_has_happened():
    task = usage_task(also_every={"interval": 6, "unit": "months"})
    assert st.backstop_due(task, task["sensor"]) == r.add_interval(
        datetime(2026, 1, 1, tzinfo=TZ), 6, "months"
    )


def test_a_completion_still_wins_when_it_is_the_most_recent_decision():
    task = usage_task(also_every={"interval": 6, "unit": "months"})
    task = skip(task, now=datetime(2026, 3, 1, tzinfo=TZ), reading=27000)
    task["last_completed"] = "2026-05-01T00:00:00-04:00"
    assert st.latest_decision_ts(task) == "2026-05-01T00:00:00-04:00"


def test_a_skip_wins_when_it_is_the_most_recent_decision():
    task = usage_task()
    task["last_completed"] = "2026-05-01T00:00:00-04:00"
    out = skip(task, now=datetime(2026, 7, 1, tzinfo=TZ), reading=28000)
    assert st.latest_decision_ts(out) == datetime(2026, 7, 1, tzinfo=TZ).isoformat()


def test_no_decision_yet_reads_as_none():
    assert st.latest_decision_ts(usage_task()) is None


def test_an_unparseable_stamp_is_ignored_rather_than_raising():
    task = usage_task()
    task["skips"] = [{"ts": "not a date"}]
    task["last_completed"] = "2026-05-01T00:00:00-04:00"
    assert st.latest_decision_ts(task) == "2026-05-01T00:00:00-04:00"


def test_a_corrupt_stamp_does_not_hide_the_good_ones_after_it():
    """One unreadable value skips that value, not the rest of the list.

    A hand-edited store can hold a corrupt ``last_completed``; abandoning the scan
    there would lose every valid skip behind it and silently re-anchor the backstop
    to the task's creation date.
    """
    task = usage_task()
    task["last_completed"] = "not a date"
    task["skips"] = [{"ts": "2026-07-01T00:00:00-04:00"}]
    assert st.latest_decision_ts(task) == "2026-07-01T00:00:00-04:00"


# ── undo ────────────────────────────────────────────────────────────────────


def test_deleting_the_anchoring_skip_restores_the_meter_it_moved():
    """Otherwise the partial progress the user had stays lost at the skip's reading."""
    out = skip(usage_task(), reading=30000)
    removed = out["skips"][0]
    after = r.remove_skip(dict(out), removed["ts"])
    should_set, restored = st.baseline_after_delete(after, removed, was_latest=True)
    assert (should_set, restored) == (True, 25000)


def test_deleting_an_older_skip_leaves_the_meter_alone():
    task = skip(usage_task(), now=datetime(2026, 6, 1, tzinfo=TZ), reading=27000)
    older = task["skips"][0]
    task = skip(task, now=datetime(2026, 7, 1, tzinfo=TZ), reading=29000)
    after = r.remove_skip(dict(task), older["ts"])
    # The later skip is the anchor now, so undoing the older row is bookkeeping only.
    assert st.baseline_after_delete(after, older, was_latest=False) == (False, None)


def test_an_entry_predating_meter_start_falls_back_to_the_previous_reading():
    """A completion stamped before ``meter_start`` existed carries no baseline to
    restore, so the anchor falls back to the reading on the completion now latest."""
    task = usage_task()
    task["completions"] = [
        {"ts": "2026-05-01T00:00:00-04:00", "reading": 24000},
    ]
    task["last_completed"] = "2026-05-01T00:00:00-04:00"
    removed = {"ts": "x", "reading": 25000}
    assert st.baseline_after_delete(task, removed, was_latest=True) == (True, 24000)


def test_a_task_with_no_completion_log_at_all_clears_the_baseline():
    """Nothing left to measure from, so the watcher re-anchors on its next reading
    rather than counting from a figure that no longer means anything."""
    task = usage_task()
    del task["completions"]
    removed = {"ts": "x", "reading": 25000}
    assert st.baseline_after_delete(task, removed, was_latest=True) == (True, None)


def test_a_non_usage_task_never_moves_its_baseline():
    task = usage_task()
    task["sensor"]["mode"] = "threshold"
    out = skip(task, reading=30000)
    assert st.baseline_after_delete(out, out["skips"][0], was_latest=True) == (
        False,
        None,
    )


def test_an_old_entry_with_no_reading_gives_its_meter_start_back():
    """An earlier version recorded a Done while the sensor was unavailable.

    The watcher then set 25000, and nothing on the entry says so.
    """
    entry = {"ts": NOW.isoformat(), "meter_start": 100}
    for start, baseline in ((100, 100), (None, 25000)):
        task = {**usage_task(), "completions": []}
        removed = {**entry, "meter_start": start}
        before = {**task, "completions": [removed]}
        st.delete_decision(task, "completions", removed, before=before)
        assert task["sensor"]["baseline"] == baseline


def test_the_first_reading_after_a_done_belongs_to_that_done():
    task = {**usage_task(baseline=100), "completions": []}
    for hours in (2, 1):
        before = {**task, "completions": list(task["completions"])}
        ts = (NOW - timedelta(hours=hours)).isoformat()
        task["completions"].append({"ts": ts})
        st.record_decision(task, "completions", ts, None, before=before)
    assert task["sensor"]["baseline"] is None
    st.set_baseline(task, 500)
    first, second = task["completions"]
    assert (first["meter_start"], first["meter_set"]) == (100, 500)
    assert (second["meter_start"], second["meter_set"]) == (500, 500)
    # A meter reset moves the baseline later, and the entries keep what they set.
    st.set_baseline(task, 700)
    assert first["meter_set"] == second["meter_set"] == 500
    assert task["sensor"]["baseline"] == 700


def test_set_baseline_leaves_a_task_with_no_meter_alone():
    task = {"recurrence_type": "floating", "completions": [{"ts": NOW.isoformat()}]}
    st.set_baseline(task, 5)
    assert task["completions"] == [{"ts": NOW.isoformat()}]
    assert "sensor" not in task


def test_an_entry_with_a_value_does_not_take_the_first_reading():
    """The user can clear the baseline of the task by hand."""
    entry = {"ts": NOW.isoformat(), "reading": 300, "meter_start": None}
    task = {**usage_task(baseline=None), "completions": [dict(entry)]}
    st.set_baseline(task, 500)
    assert task["completions"] == [entry]
    assert task["sensor"]["baseline"] == 500


def test_a_second_done_keeps_that_the_first_had_no_reading():
    old = {"ts": NOW.isoformat(), "meter_start": 100, "meter_set": None}
    later = {"ts": (NOW + timedelta(hours=1)).isoformat(), "meter_start": None}
    entry = {"ts": NOW.isoformat()}
    task = {**usage_task(), "completions": [entry, {**later, "reading": 25000}]}
    before = {**task, "completions": [old, task["completions"][1]]}
    st.record_decision(task, "completions", entry["ts"], None, before=before)
    assert entry == old
    assert task["sensor"]["baseline"] == 25000


def _chain(*values):
    """A log of 1 completion an hour, where each one set the next of *values*."""
    return [
        {
            "ts": (NOW + timedelta(hours=i)).isoformat(),
            "meter_start": start,
            "reading": value,
        }
        for i, (start, value) in enumerate(pairwise(values))
    ]


def test_a_move_onto_an_older_entry_closes_the_chain():
    first, second, third = _chain(0, 100, 200, 300)
    before = {**usage_task(baseline=300), "completions": [first, second, third]}
    moved = {**first, "ts": second["ts"]}
    task = {**before, "completions": [moved, third]}
    st.move_decision(task, "completions", dict(first), second["ts"], before=before)
    assert (moved["meter_start"], third["meter_start"]) == (0, 100)
    assert task["sensor"]["baseline"] == 300


def test_a_meter_reset_is_not_the_reading_of_an_older_done():
    """The Done had no reading, the user set 25000, and then the meter started again."""
    entry = {"ts": NOW.isoformat(), "meter_start": 100, "meter_set": None}
    task = {**usage_task(), "completions": [dict(entry)]}
    st.set_baseline(task, 3)
    assert task["completions"] == [entry]
    assert task["sensor"]["baseline"] == 3


def test_a_new_reading_takes_the_place_of_a_cleared_one():
    [entry] = _chain(0, 25000)
    task = {**usage_task(), "completions": [entry]}
    old = dict(entry)
    del entry["reading"]
    assert st.edit_reading(task, "completions", entry["ts"], old) is None
    assert entry["meter_set"] == 25000
    old = dict(entry)
    entry["reading"] = 26000
    assert st.edit_reading(task, "completions", entry["ts"], old) == 26000
    assert "meter_set" not in entry


def test_a_start_by_hand_stops_the_first_reading_after_a_later_done():
    """Done with no reading, a start by hand, and a second Done with no reading."""
    task = {**usage_task(baseline=100), "completions": []}
    for hour, by_hand in ((0, 200), (1, None)):
        before = {**task, "completions": list(task["completions"])}
        ts = (NOW + timedelta(hours=hour)).isoformat()
        task["completions"].append({"ts": ts})
        st.record_decision(task, "completions", ts, None, before=before)
        task["sensor"]["baseline"] = by_hand
    st.set_baseline(task, 300)
    first, second = task["completions"]
    assert (first["meter_start"], first["meter_set"]) == (100, None)
    assert (second["meter_start"], second["meter_set"]) == (200, 300)


def test_an_old_entry_is_not_the_reading_before_a_legacy_one():
    """The legacy entry set the baseline, and the one before it is of another meter."""
    old = {"ts": NOW.isoformat(), "reading": 1.5, "old_meter": ""}
    task = {**usage_task(), "completions": [old], "last_completed": old["ts"]}
    removed = {"ts": "x", "reading": 25000}
    assert st.baseline_after_delete(task, removed, was_latest=True) == (True, None)
    same = {**old, "reading": 25000}
    assert st.baseline_after_delete(task, same, was_latest=True) == (False, None)


def test_each_reading_keeps_the_meter_that_it_is_from():
    """The attribute is a part of the meter, and the first meter comes back."""
    task = {**usage_task(), "completions": [{"ts": "a", "reading": 1}]}
    other = {**task, "sensor": {**task["sensor"], "attribute": "trip"}}
    st.change_meter(other, task)
    assert other["completions"] == [
        {"ts": "a", "reading": 1, "old_meter": "sensor.odometer"}
    ]
    assert task["completions"] == [{"ts": "a", "reading": 1}]
    other["completions"].append({"ts": "b", "reading": 2, "meter_start": 1})
    back = {**task, "completions": other["completions"]}
    st.change_meter(back, other)
    assert back["completions"] == [
        {"ts": "a", "reading": 1},
        {"ts": "b", "reading": 2, "old_meter": "sensor.odometer:trip"},
    ]


def test_a_skip_that_moves_onto_the_time_of_a_completion_comes_before_it():
    done = {"ts": "2026-03-02T00:00:00+00:00", "reading": 200, "meter_start": 100}
    skip = {"ts": "2026-03-03T00:00:00+00:00", "reading": 300, "meter_start": 200}
    moved = {**skip, "ts": done["ts"]}
    before = {**usage_task(baseline=300), "completions": [done], "skips": [skip]}
    task = {
        **before,
        "sensor": dict(before["sensor"]),
        "completions": [dict(done)],
        "skips": [moved],
    }
    st.move_decision(task, "skips", skip, done["ts"], before=before)
    assert task["sensor"]["baseline"] == 200
    assert moved["meter_start"] == 100
    assert task["completions"][0]["meter_start"] == 300


def test_a_late_number_on_a_skip_at_the_time_of_a_completion_moves_no_meter():
    """The completion is the later one of the 2, so the meter starts from it."""
    ts = "2026-03-02T00:00:00+00:00"
    task = usage_task(baseline=200)
    task["last_completed"] = ts
    task["completions"] = [{"ts": ts, "reading": 200, "meter_start": 100}]
    before = {**task, "skips": []}
    task["skips"] = [{"ts": ts}]
    st.record_decision(task, "skips", ts, None, before=before)
    assert task["skips"] == [{"ts": ts}]
    task["skips"][0]["reading"] = 300
    assert st.edit_reading(task, "skips", ts, {"ts": ts}) is None
    assert task["skips"] == [{"ts": ts, "reading": 300}]
    assert task["sensor"]["baseline"] == 200


def test_a_renamed_sensor_keeps_its_old_readings():
    names = ["sensor.a", "sensor.a:trip", "sensor.ab", "", "sensor.a"]
    log = [{"ts": str(i), "old_meter": name} for i, name in enumerate(names)]
    task = {"completions": [*log[:2], {"ts": "x"}], "skips": log[2:]}
    assert st.rename_meter(task, "sensor.a", "sensor.b") is True
    entries = [*task["completions"], *task["skips"]]
    found = [e.get("old_meter") for e in entries]
    assert found == ["sensor.b", "sensor.b:trip", None, "sensor.ab", "", "sensor.b"]
    assert st.rename_meter(task, "sensor.a", "sensor.b") is False


def test_a_move_onto_an_older_entry_takes_its_place_in_the_chain():
    first = {"ts": "2026-03-01T00:00:00+00:00", "reading": 100, "meter_start": 5}
    last = {"ts": "2026-03-02T00:00:00+00:00", "reading": 200, "meter_start": 100}
    before = {**usage_task(baseline=200), "completions": [first, last]}
    moved = {**last, "ts": first["ts"]}
    task = {**before, "sensor": dict(before["sensor"]), "completions": [moved]}
    st.move_decision(task, "completions", last, first["ts"], before=before)
    assert moved["meter_start"] == 5
    assert task["sensor"]["baseline"] == 200


def test_the_first_number_of_the_latest_entry_keeps_the_baseline_from_before_it():
    ts = "2026-03-02T00:00:00+00:00"
    entry = {"ts": ts, "reading": 600}
    task = {**usage_task(baseline=500), "completions": [entry], "last_completed": ts}
    assert st.edit_reading(task, "completions", ts, {"ts": ts}) == 600
    assert entry["meter_start"] == 500
