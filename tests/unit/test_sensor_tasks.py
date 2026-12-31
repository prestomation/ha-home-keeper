"""Unit tests for the pure sensor-task evaluators (usage meter / threshold / state).

These cover the arming math in isolation (no Home Assistant): the meter delta and
re-baseline on reset, the threshold rising-edge + hold detection, and the ``state``
mode that lets a binary sensor drive a task. The HA-aware reading enumeration and
state subscription (sensor_watcher) are exercised by the integration suite.
"""

from datetime import UTC, datetime, timedelta, timezone

import hk_sensor_tasks as s

TZ = timezone(timedelta(hours=-4))


def dt(y, m, d, hh=0, mm=0, ss=0):
    return datetime(y, m, d, hh, mm, ss, tzinfo=TZ)


def _usage(target, baseline=None, *, armed=False, **over):
    sensor = {"entity_id": "sensor.odometer", "mode": "usage", "target": target}
    if baseline is not None:
        sensor["baseline"] = baseline
    task = {
        "recurrence_type": "sensor",
        "sensor": sensor,
        "next_due": dt(2026, 1, 1).isoformat() if armed else None,
    }
    task.update(over)
    return task


def _state(
    state,
    *,
    entity_id="binary_sensor.vacuum_water_tank_low",
    for_seconds=0,
    clear_on_recover=False,
    armed=False,
    **over,
):
    sensor = {"entity_id": entity_id, "mode": "state", "state": state}
    if for_seconds:
        sensor["for_seconds"] = for_seconds
    if clear_on_recover:
        sensor["clear_on_recover"] = True
    task = {
        "recurrence_type": "sensor",
        "sensor": sensor,
        "next_due": dt(2026, 1, 1).isoformat() if armed else None,
    }
    task.update(over)
    return task


def _threshold(comparison, value, *, for_seconds=0, armed=False, **over):
    sensor = {
        "entity_id": "sensor.humidity",
        "mode": "threshold",
        "comparison": comparison,
        "value": value,
    }
    if for_seconds:
        sensor["for_seconds"] = for_seconds
    task = {
        "recurrence_type": "sensor",
        "sensor": sensor,
        "next_due": dt(2026, 1, 1).isoformat() if armed else None,
    }
    task.update(over)
    return task


# ── config accessors ─────────────────────────────────────────────────────────
def test_sensor_config_and_bound_entity():
    task = _usage(100)
    assert s.sensor_config(task)["mode"] == "usage"
    assert s.bound_entity_id(task) == "sensor.odometer"
    assert s.sensor_config({"recurrence_type": "floating"}) is None
    assert s.bound_entity_id({"recurrence_type": "floating"}) is None


def test_parse_reading():
    assert s.parse_reading("41230.5") == 41230.5
    assert s.parse_reading(12) == 12.0
    assert s.parse_reading("unavailable") is None
    assert s.parse_reading(None) is None
    assert s.parse_reading("") is None


def test_compare_all_operators():
    assert s.compare(5, ">=", 5)
    assert s.compare(6, ">=", 5)
    assert not s.compare(4, ">=", 5)
    assert s.compare(4, "<=", 5)
    assert s.compare(6, ">", 5)
    assert not s.compare(5, ">", 5)
    assert s.compare(4, "<", 5)
    assert s.compare(5, "==", 5)
    assert s.compare(5, "!=", 6)


# ── usage (meter) ────────────────────────────────────────────────────────────
def test_usage_no_baseline_rebaselines():
    now = dt(2026, 6, 1)
    out = s.evaluate_usage(_usage(15000, baseline=None), reading=41230, now=now)
    assert out == {"action": "rebaseline", "baseline": 41230, "reset_candidate": None}


def test_usage_arms_when_delta_reaches_target():
    now = dt(2026, 6, 1)
    task = _usage(15000, baseline=41000)
    assert s.evaluate_usage(task, reading=55999, now=now)["action"] is None
    assert s.evaluate_usage(task, reading=56000, now=now)["action"] == "arm"  # exact
    assert s.evaluate_usage(task, reading=60000, now=now)["action"] == "arm"


def test_usage_already_armed_does_not_rearm():
    now = dt(2026, 6, 1)
    task = _usage(15000, baseline=41000, armed=True)
    assert s.evaluate_usage(task, reading=99000, now=now)["action"] is None


def test_usage_meter_reset_rebaselines_not_arms():
    now = dt(2026, 6, 1)
    # Reading dropped below the baseline (odometer replaced / counter reset).
    # Debounced: a single below-baseline reading only records a candidate; a second
    # consecutive one confirms the reset and re-baselines.
    task = _usage(15000, baseline=41000)
    first = s.evaluate_usage(task, reading=12, now=now)
    assert first == {"action": None, "reset_candidate": 12}
    out = s.evaluate_usage(
        task, reading=12, reset_candidate=first["reset_candidate"], now=now
    )
    assert out == {"action": "rebaseline", "baseline": 12, "reset_candidate": None}


def test_usage_single_low_reading_does_not_rebaseline():
    now = dt(2026, 6, 1)
    # A momentary blip to 0 (or any transient dip) below the baseline must NOT
    # re-anchor on its own — it only arms a candidate.
    task = _usage(15000, baseline=41000)
    out = s.evaluate_usage(task, reading=0, now=now)
    assert out == {"action": None, "reset_candidate": 0}


def test_usage_low_then_recovered_clears_candidate():
    now = dt(2026, 6, 1)
    # Below-baseline once, then the reading recovers to/above the baseline: the
    # candidate is cleared, so no rebaseline (it was a blip).
    task = _usage(15000, baseline=41000)
    first = s.evaluate_usage(task, reading=0, now=now)
    assert first["reset_candidate"] == 0
    recovered = s.evaluate_usage(
        task, reading=41500, reset_candidate=first["reset_candidate"], now=now
    )
    assert recovered == {"action": None, "reset_candidate": None}


def test_usage_two_consecutive_low_readings_rebaseline():
    now = dt(2026, 6, 1)
    # Two consecutive below-baseline readings confirm a genuine meter reset.
    task = _usage(15000, baseline=41000)
    first = s.evaluate_usage(task, reading=100, now=now)
    assert first == {"action": None, "reset_candidate": 100}
    second = s.evaluate_usage(
        task, reading=150, reset_candidate=first["reset_candidate"], now=now
    )
    assert second == {"action": "rebaseline", "baseline": 150, "reset_candidate": None}


def test_usage_arm_clears_reset_candidate():
    now = dt(2026, 6, 1)
    # Arming (at/above baseline, delta reached) also carries a cleared candidate.
    task = _usage(15000, baseline=41000)
    out = s.evaluate_usage(task, reading=60000, reset_candidate=None, now=now)
    assert out == {"action": "arm", "reset_candidate": None}


# ── usage with a time backstop ("or every N months, whichever first") ────────
def _backstop(target, baseline, interval, unit, *, combinator="any", **over):
    task = _usage(target, baseline, **over)
    task["sensor"]["also_every"] = {"interval": interval, "unit": unit}
    task["sensor"]["combinator"] = combinator
    return task


def test_backstop_due_anchors_to_last_completed_then_created():
    task = _backstop(300, 660, 6, "months", created=dt(2026, 1, 15).isoformat())
    # Never completed: the clock runs from creation.
    assert s.backstop_due(task, task["sensor"]) == dt(2026, 7, 15)
    # Once completed, that wins — the backstop measures time since the last service.
    task["last_completed"] = dt(2026, 3, 31).isoformat()
    # September has 30 days, so the March 31 anchor clamps to September 30.
    assert s.backstop_due(task, task["sensor"]) == dt(2026, 9, 30)


def test_backstop_due_is_none_without_also_every():
    task = _usage(300, 660, created=dt(2026, 1, 15).isoformat())
    assert s.backstop_due(task, task["sensor"]) is None


def test_backstop_arms_on_time_alone_when_meter_has_not_moved():
    task = _backstop(300, 660, 6, "months", created=dt(2026, 1, 15).isoformat())
    # Meter has barely moved, but six months have passed -> "whichever comes first".
    assert s.evaluate_usage(task, reading=662, now=dt(2026, 7, 14))["action"] is None
    assert s.evaluate_usage(task, reading=662, now=dt(2026, 7, 15))["action"] == "arm"


def test_backstop_arms_with_no_reading_at_all():
    # The printer has been unplugged for a year; its annual service is still due.
    task = _backstop(300, 660, 6, "months", created=dt(2026, 1, 15).isoformat())
    out = s.evaluate_usage(task, reading=None, now=dt(2027, 1, 1))
    assert out == {"action": "arm", "reset_candidate": None}


def test_no_reading_leaves_baseline_and_candidate_alone():
    task = _backstop(300, 660, 6, "months", created=dt(2026, 1, 15).isoformat())
    out = s.evaluate_usage(task, reading=None, reset_candidate=12.0, now=dt(2026, 2, 1))
    assert out == {"action": None, "reset_candidate": 12.0}


def test_backstop_any_still_arms_on_the_meter_before_the_clock():
    task = _backstop(300, 660, 6, "months", created=dt(2026, 1, 15).isoformat())
    assert s.evaluate_usage(task, reading=960, now=dt(2026, 2, 1))["action"] == "arm"


def test_backstop_all_requires_both():
    task = _backstop(
        300, 660, 1, "months", combinator="all", created=dt(2026, 1, 15).isoformat()
    )
    # Meter reached, clock not: not yet.
    assert s.evaluate_usage(task, reading=960, now=dt(2026, 1, 20))["action"] is None
    # Clock reached, meter not: not yet either.
    assert s.evaluate_usage(task, reading=662, now=dt(2026, 3, 1))["action"] is None
    # Both: arm.
    assert s.evaluate_usage(task, reading=960, now=dt(2026, 3, 1))["action"] == "arm"


def test_backstop_does_not_rearm_while_armed():
    task = _backstop(
        300, 660, 6, "months", armed=True, created=dt(2026, 1, 15).isoformat()
    )
    assert s.evaluate_usage(task, reading=None, now=dt(2030, 1, 1))["action"] is None


def test_meter_reset_still_wins_over_the_backstop():
    # A confirmed meter reset re-baselines rather than arming, even though the
    # backstop has elapsed — otherwise one tick would both reset and fire.
    task = _backstop(300, 660, 6, "months", created=dt(2026, 1, 15).isoformat())
    out = s.evaluate_usage(task, reading=5, reset_candidate=5.0, now=dt(2027, 1, 1))
    assert out == {"action": "rebaseline", "baseline": 5, "reset_candidate": None}


def test_backstop_ignores_unparseable_anchor():
    task = _backstop(300, 660, 6, "months", created="not-a-timestamp")
    assert s.backstop_due(task, task["sensor"]) is None
    assert s.evaluate_usage(task, reading=662, now=dt(2030, 1, 1))["action"] is None


# ── threshold ────────────────────────────────────────────────────────────────
def test_threshold_arms_on_rising_edge_only():
    now = dt(2026, 6, 1, 10)
    task = _threshold("<", 60)  # filter: airflow below 60%
    # Was below 60 last tick? No -> this is the rising edge -> arm.
    out = s.evaluate_threshold(
        task, reading=55, condition_met_prev=False, crossed_at=None, now=now
    )
    assert out["action"] == "arm"
    assert out["condition_met"] is True


def test_threshold_no_rearm_while_still_true():
    now = dt(2026, 6, 1, 10)
    task = _threshold("<", 60)
    # Steady-true (no unconsumed crossing: crossed_at None, as after an arm/completion
    # or a startup baseline) -> no new edge -> no arm.
    out = s.evaluate_threshold(
        task, reading=50, condition_met_prev=True, crossed_at=None, now=now
    )
    assert out["action"] is None
    assert out["condition_met"] is True


def test_threshold_arming_consumes_the_crossing():
    now = dt(2026, 6, 1, 10)
    task = _threshold("<", 60)
    out = s.evaluate_threshold(
        task, reading=55, condition_met_prev=False, crossed_at=None, now=now
    )
    assert out["action"] == "arm"
    # The crossing is consumed so a subsequent still-true tick won't re-arm.
    assert out["crossed_at"] is None


def test_threshold_clears_edge_when_recovers():
    now = dt(2026, 6, 1, 10)
    task = _threshold("<", 60)
    out = s.evaluate_threshold(
        task, reading=70, condition_met_prev=True, crossed_at=now, now=now
    )
    assert out == {
        "action": None,
        "condition_met": False,
        "crossed_at": None,
        "hold_due_at": None,
    }


def test_threshold_armed_stays_armed_no_action():
    now = dt(2026, 6, 1, 10)
    task = _threshold("<", 60, armed=True)
    # Already armed and still met: no further action (it clears on completion).
    out = s.evaluate_threshold(
        task, reading=50, condition_met_prev=True, crossed_at=now, now=now
    )
    assert out["action"] is None


def test_b14_5_a_crossing_while_armed_is_consumed():
    # B14-5: the battery flaps 21 -> 19 while the task is armed. That crossing must not
    # stay, or the pass after Done arms the task again on it.
    now = dt(2026, 6, 1, 10)
    out = s.evaluate_threshold(
        _threshold("<", 20, armed=True),
        reading=19,
        condition_met_prev=False,
        crossed_at=None,
        now=now,
    )
    assert out == {
        "action": None,
        "condition_met": True,
        "crossed_at": None,
        "hold_due_at": None,
    }
    # Done is pressed, and the sensor still reads 19: the task stays dormant.
    later = now + timedelta(minutes=5)
    after = s.evaluate_threshold(
        _threshold("<", 20),
        reading=19,
        condition_met_prev=out["condition_met"],
        crossed_at=out["crossed_at"],
        now=later,
    )
    assert after["action"] is None
    # A carried crossing on an armed task is dropped too, with a hold or not.
    held = s.evaluate_state(
        _state("on", for_seconds=300, armed=True),
        state="on",
        condition_met_prev=True,
        crossed_at=now,
        now=later,
    )
    assert held["crossed_at"] is None
    assert held["action"] is None


def test_b14_1_the_first_reading_after_an_unknown_baseline_does_not_arm():
    # B14-1: the entity was not loaded when the baseline was taken. Its first real
    # reading is a baseline, not a crossing, in every edge mode.
    now = dt(2026, 6, 1, 10)
    silent = {
        "action": None,
        "condition_met": True,
        "crossed_at": None,
        "hold_due_at": None,
    }
    assert (
        s.evaluate_state(
            _state("on"), state="on", condition_met_prev=None, crossed_at=None, now=now
        )
        == silent
    )
    assert (
        s.evaluate_threshold(
            _threshold("<", 20),
            reading=5,
            condition_met_prev=None,
            crossed_at=None,
            now=now,
        )
        == silent
    )
    avail = _state("on")
    avail["sensor"] = {"entity_id": "sensor.x", "mode": "availability"}
    assert (
        s.evaluate_availability(
            avail,
            status=s.AVAILABILITY_UNAVAILABLE,
            condition_met_prev=None,
            crossed_at=None,
            now=now,
        )
        == silent
    )
    # A not-met reading records "not met", so the next crossing arms as usual.
    out = s.evaluate_state(
        _state("on"), state="off", condition_met_prev=None, crossed_at=None, now=now
    )
    assert out["condition_met"] is False
    assert out["action"] is None
    armed = s.evaluate_state(
        _state("on"), state="on", condition_met_prev=False, crossed_at=None, now=now
    )
    assert armed["action"] == "arm"


def test_b14_1_an_unknown_baseline_stays_unknown_without_a_reading():
    now = dt(2026, 6, 1, 10)
    out = s.evaluate_state(
        _state("on"), state=None, condition_met_prev=None, crossed_at=None, now=now
    )
    assert out["condition_met"] is None
    assert out["action"] is None


def test_b14_1_an_armed_task_still_clears_after_an_unknown_baseline():
    # The clear is level-triggered: a device that came back while Home Assistant was
    # down still completes a clear_on_recover task.
    now = dt(2026, 6, 1, 10)
    out = s.evaluate_state(
        _state("on", clear_on_recover=True, armed=True),
        state="off",
        condition_met_prev=None,
        crossed_at=None,
        now=now,
    )
    assert out["action"] == "clear"


def test_threshold_hold_delays_arming():
    cross = dt(2026, 6, 1, 10, 0, 0)
    task = _threshold(">", 90, for_seconds=300)  # must stay >90 for 5 minutes
    # Rising edge: starts the timer, not yet held long enough.
    out = s.evaluate_threshold(
        task, reading=95, condition_met_prev=False, crossed_at=None, now=cross
    )
    assert out["action"] is None
    assert out["crossed_at"] == cross
    # 4 minutes later, still not enough.
    out = s.evaluate_threshold(
        task,
        reading=95,
        condition_met_prev=True,
        crossed_at=cross,
        now=cross + timedelta(minutes=4),
    )
    assert out["action"] is None
    # 5 minutes later: the hold elapsed -> arm.
    out = s.evaluate_threshold(
        task,
        reading=95,
        condition_met_prev=True,
        crossed_at=cross,
        now=cross + timedelta(minutes=5),
    )
    assert out["action"] == "arm"


def _held(task, cross, *, seconds=300):
    return s.evaluate_threshold(
        task,
        reading=95,
        condition_met_prev=True,
        crossed_at=cross,
        now=cross + timedelta(seconds=seconds),
    )


def test_done_or_skip_during_a_hold_consumes_the_crossing():
    cross = dt(2026, 6, 1, 10, 0, 0)
    after = (cross + timedelta(seconds=60)).isoformat()
    done = _threshold(">", 90, for_seconds=300, last_completed=after)
    out = _held(done, cross)
    assert out["action"] is None
    assert out["crossed_at"] is None
    assert out["hold_due_at"] is None
    assert out["condition_met"] is True
    at_cross = _threshold(">", 90, for_seconds=300, last_completed=cross.isoformat())
    assert _held(at_cross, cross)["action"] is None
    skipped = _threshold(">", 90, for_seconds=300, skips=[{"ts": after}])
    assert _held(skipped, cross, seconds=600)["action"] is None
    # The rule compares instants, not text in 2 zones.
    utc = _threshold(
        ">", 90, for_seconds=300, last_completed=cross.astimezone(UTC).isoformat()
    )
    assert _held(utc, cross)["action"] is None


def test_a_decision_before_the_crossing_keeps_the_hold():
    cross = dt(2026, 6, 1, 10, 0, 0)
    before = (cross - timedelta(seconds=1)).isoformat()
    for task in (
        _threshold(">", 90, for_seconds=300, last_completed=before),
        _threshold(">", 90, for_seconds=300, skips=[{"ts": before}]),
        _threshold(">", 90, for_seconds=300),
        _threshold(">", 90, for_seconds=300, last_completed="not a date"),
    ):
        assert _held(task, cross)["action"] == "arm"
    pending = _held(
        _threshold(">", 90, for_seconds=300, last_completed=before), cross, seconds=60
    )
    assert pending["crossed_at"] == cross
    assert pending["hold_due_at"] == cross + timedelta(seconds=300)


def test_threshold_no_reading_ends_a_pending_hold_and_decides_nothing():
    # The reporter's mode (#336). A missing / unavailable / non-numeric entity reads
    # as None. It never arms on bad data, and the seconds it spent unreadable are not
    # seconds the reading was over the threshold, so the pending hold ends.
    cross = dt(2026, 6, 1, 10, 0, 0)
    task = _threshold(">", 90, for_seconds=300)
    out = s.evaluate_threshold(
        task,
        reading=None,
        condition_met_prev=True,
        crossed_at=cross,
        now=cross + timedelta(seconds=60),
    )
    assert out == {
        "action": None,
        "condition_met": False,
        "crossed_at": None,
        "hold_due_at": None,
    }


def test_threshold_hold_starts_again_after_a_gap_in_the_readings():
    # The whole bug: the entity came back over the threshold after a long silence and
    # armed at once, because the silence had been banked as hold time.
    cross = dt(2026, 6, 1, 10, 0, 0)
    task = _threshold(">", 90, for_seconds=300)
    gap = s.evaluate_threshold(
        task,
        reading=None,
        condition_met_prev=True,
        crossed_at=cross,
        now=cross + timedelta(seconds=60),
    )
    back = cross + timedelta(hours=1)
    out = s.evaluate_threshold(
        task,
        reading=95,
        condition_met_prev=gap["condition_met"],
        crossed_at=gap["crossed_at"],
        now=back,
    )
    assert out["action"] is None, "an hour with no reading is not an hour over 90"
    assert out["crossed_at"] == back


def test_threshold_no_reading_never_clears_an_armed_clear_on_recover_task():
    # The mirror of the state mode's dropout trap: no reading is not a recovery, so
    # an armed task that clears on recover must survive the entity going away.
    now = dt(2026, 6, 1, 10)
    task = _threshold(">", 90, armed=True)
    task["sensor"]["clear_on_recover"] = True
    out = s.evaluate_threshold(
        task, reading=None, condition_met_prev=True, crossed_at=None, now=now
    )
    assert out["action"] is None
    assert out["condition_met"] is True


def test_threshold_hold_resets_if_it_dips_below():
    cross = dt(2026, 6, 1, 10, 0, 0)
    task = _threshold(">", 90, for_seconds=300)
    # Crossed, then dipped below before the hold elapsed -> edge cleared.
    out = s.evaluate_threshold(
        task,
        reading=80,
        condition_met_prev=True,
        crossed_at=cross,
        now=cross + timedelta(minutes=2),
    )
    assert out["crossed_at"] is None
    # New crossing starts a fresh timer.
    later = cross + timedelta(minutes=10)
    out = s.evaluate_threshold(
        task, reading=95, condition_met_prev=False, crossed_at=None, now=later
    )
    assert out["action"] is None
    assert out["crossed_at"] == later


# ── state mode (binary sensors) ──────────────────────────────────────────────
def test_state_arms_on_rising_edge_only():
    now = dt(2026, 6, 1, 10)
    task = _state("on")  # robot vacuum: "water tank low"
    out = s.evaluate_state(
        task, state="on", condition_met_prev=False, crossed_at=None, now=now
    )
    assert out["action"] == "arm"
    assert out["condition_met"] is True
    # And the crossing is consumed, so a still-on tick can't re-arm it.
    assert out["crossed_at"] is None


def test_state_no_rearm_while_still_on():
    now = dt(2026, 6, 1, 10)
    task = _state("on")
    out = s.evaluate_state(
        task, state="on", condition_met_prev=True, crossed_at=None, now=now
    )
    assert out["action"] is None
    assert out["condition_met"] is True


def test_state_non_matching_state_clears_the_edge():
    now = dt(2026, 6, 1, 10)
    task = _state("on")
    out = s.evaluate_state(
        task, state="off", condition_met_prev=True, crossed_at=now, now=now
    )
    assert out == {
        "action": None,
        "condition_met": False,
        "crossed_at": None,
        "hold_due_at": None,
    }


def test_state_matches_any_state_string_not_just_on_off():
    # The mode compares the state *string*, so it is not binary-sensor-only.
    now = dt(2026, 6, 1, 10)
    task = _state("docked", entity_id="vacuum.rosie")
    assert (
        s.evaluate_state(
            task, state="docked", condition_met_prev=False, crossed_at=None, now=now
        )["action"]
        == "arm"
    )
    assert (
        s.evaluate_state(
            task, state="cleaning", condition_met_prev=False, crossed_at=None, now=now
        )["action"]
        is None
    )


def test_state_armed_stays_armed_without_clear_on_recover():
    now = dt(2026, 6, 1, 10)
    task = _state("on", armed=True)
    # Recovered, but the binding didn't opt in: it waits to be completed by hand.
    out = s.evaluate_state(
        task, state="off", condition_met_prev=True, crossed_at=None, now=now
    )
    assert out["action"] is None
    assert out["condition_met"] is False


def test_state_hold_delays_arming():
    cross = dt(2026, 6, 1, 10, 0, 0)
    task = _state("on", for_seconds=600)  # door open for 10 minutes
    out = s.evaluate_state(
        task, state="on", condition_met_prev=False, crossed_at=None, now=cross
    )
    assert out["action"] is None
    assert out["crossed_at"] == cross
    # Still on once the hold has elapsed -> arm.
    later = cross + timedelta(minutes=10)
    out = s.evaluate_state(
        task, state="on", condition_met_prev=True, crossed_at=cross, now=later
    )
    assert out["action"] == "arm"
    assert out["crossed_at"] is None


def test_state_hold_resets_if_it_recovers_first():
    cross = dt(2026, 6, 1, 10, 0, 0)
    task = _state("on", for_seconds=600)
    out = s.evaluate_state(
        task,
        state="off",
        condition_met_prev=True,
        crossed_at=cross,
        now=cross + timedelta(minutes=2),
    )
    assert out["crossed_at"] is None


# ── the unavailable / dropout trap ───────────────────────────────────────────
def test_state_none_ends_a_pending_hold_and_decides_nothing():
    # `unavailable`/`unknown`/missing arrives as None. It is neither a match nor a
    # recovery, so it decides nothing — and it ends the pending hold, because a hold
    # counts time the condition was true and this is not that time (#336).
    cross = dt(2026, 6, 1, 10, 0, 0)
    task = _state("on", for_seconds=600)
    out = s.evaluate_state(
        task,
        state=None,
        condition_met_prev=True,
        crossed_at=cross,
        now=cross + timedelta(minutes=2),
    )
    assert out == {
        "action": None,
        "condition_met": False,
        "crossed_at": None,
        "hold_due_at": None,
    }


def test_state_hold_starts_again_after_a_dropout():
    # The reporter's case (#336): the entity dropped out mid-hold and came back in
    # the trigger state. It has been on for one second, so the 10-minute hold has to
    # run from the return, not from the crossing an hour ago.
    cross = dt(2026, 6, 1, 10, 0, 0)
    task = _state("on", for_seconds=600)
    gap = s.evaluate_state(
        task,
        state=None,
        condition_met_prev=True,
        crossed_at=cross,
        now=cross + timedelta(minutes=2),
    )
    back = cross + timedelta(hours=1)
    out = s.evaluate_state(
        task,
        state="on",
        condition_met_prev=gap["condition_met"],
        crossed_at=gap["crossed_at"],
        now=back,
    )
    assert out["action"] is None, "the blackout must not count toward the hold"
    assert out["crossed_at"] == back
    assert out["hold_due_at"] == back + timedelta(seconds=600)
    # And it still arms once the entity really does hold the state that long.
    out = s.evaluate_state(
        task,
        state="on",
        condition_met_prev=True,
        crossed_at=back,
        now=back + timedelta(minutes=10),
    )
    assert out["action"] == "arm"


def test_state_none_leaves_a_task_with_no_pending_crossing_alone():
    # No crossing to break: the condition was met without one (baselined at startup)
    # or an arm consumed it. Carrying `condition_met` is what stops a dropout from
    # re-arming a task the user already dealt with.
    now = dt(2026, 6, 1, 10)
    task = _state("on", for_seconds=600)
    out = s.evaluate_state(
        task, state=None, condition_met_prev=True, crossed_at=None, now=now
    )
    assert out == {
        "action": None,
        "condition_met": True,
        "crossed_at": None,
        "hold_due_at": None,
    }
    # Still met and still without a crossing, so the return to the state arms nothing.
    out = s.evaluate_state(
        task, state="on", condition_met_prev=True, crossed_at=None, now=now
    )
    assert out["action"] is None


def test_state_none_never_arms_a_dormant_task():
    now = dt(2026, 6, 1, 10)
    task = _state("on")
    out = s.evaluate_state(
        task, state=None, condition_met_prev=False, crossed_at=None, now=now
    )
    assert out["action"] is None


def test_state_none_never_clears_an_armed_clear_on_recover_task():
    # The trap this guards: reading a Zigbee dropout as "the condition went away"
    # would silently complete the task the first time the device fell off the mesh.
    now = dt(2026, 6, 1, 10)
    task = _state("on", armed=True, clear_on_recover=True)
    out = s.evaluate_state(
        task, state=None, condition_met_prev=True, crossed_at=None, now=now
    )
    assert out["action"] is None
    assert out["condition_met"] is True


# ── clear_on_recover ─────────────────────────────────────────────────────────
def test_state_clear_on_recover_clears_an_armed_task():
    now = dt(2026, 6, 1, 10)
    task = _state("on", armed=True, clear_on_recover=True)
    out = s.evaluate_state(
        task, state="off", condition_met_prev=True, crossed_at=None, now=now
    )
    assert out["action"] == "clear"
    assert out["condition_met"] is False
    assert out["crossed_at"] is None


def test_state_clear_on_recover_is_a_no_op_while_dormant():
    # Nothing to clear: a dormant task recovering is just the ordinary false branch.
    now = dt(2026, 6, 1, 10)
    task = _state("on", clear_on_recover=True)
    out = s.evaluate_state(
        task, state="off", condition_met_prev=True, crossed_at=None, now=now
    )
    assert out["action"] is None


def test_state_clear_on_recover_does_not_fire_while_still_matching():
    now = dt(2026, 6, 1, 10)
    task = _state("on", armed=True, clear_on_recover=True)
    out = s.evaluate_state(
        task, state="on", condition_met_prev=True, crossed_at=None, now=now
    )
    assert out["action"] is None


def test_threshold_clear_on_recover_clears_an_armed_task():
    # The flag lives in the shared edge helper, so threshold mode gets it too.
    now = dt(2026, 6, 1, 10)
    task = _threshold(">", 90, armed=True)
    task["sensor"]["clear_on_recover"] = True
    out = s.evaluate_threshold(
        task, reading=70, condition_met_prev=True, crossed_at=None, now=now
    )
    assert out["action"] == "clear"


def test_threshold_without_clear_on_recover_still_stays_armed():
    now = dt(2026, 6, 1, 10)
    task = _threshold(">", 90, armed=True)
    out = s.evaluate_threshold(
        task, reading=70, condition_met_prev=True, crossed_at=None, now=now
    )
    assert out["action"] is None


# ── availability mode ────────────────────────────────────────────────────────
def _availability(*, armed=False, for_seconds=0, clear_on_recover=True):
    sensor = {"entity_id": "sensor.zwave_node", "mode": "availability"}
    if for_seconds:
        sensor["for_seconds"] = for_seconds
    if clear_on_recover:
        sensor["clear_on_recover"] = True
    return {
        "recurrence_type": "sensor",
        "sensor": sensor,
        "next_due": dt(2026, 1, 1).isoformat() if armed else None,
    }


def test_availability_arms_on_unavailable_with_no_hold():
    now = dt(2026, 6, 1, 10)
    task = _availability()
    out = s.evaluate_availability(
        task,
        status=s.AVAILABILITY_UNAVAILABLE,
        condition_met_prev=False,
        crossed_at=None,
        now=now,
    )
    assert out["action"] == "arm"
    assert out["condition_met"] is True
    # Crossing consumed so a steady-unavailable entity never re-arms.
    assert out["crossed_at"] is None


def test_availability_waits_for_hold():
    now = dt(2026, 6, 1, 10)
    task = _availability(for_seconds=300)
    # First tick: unavailable observed.
    out = s.evaluate_availability(
        task,
        status=s.AVAILABILITY_UNAVAILABLE,
        condition_met_prev=False,
        crossed_at=None,
        now=now,
    )
    assert out["action"] is None
    assert out["crossed_at"] == now
    # Second tick 60 s later: hold not yet met.
    out = s.evaluate_availability(
        task,
        status=s.AVAILABILITY_UNAVAILABLE,
        condition_met_prev=True,
        crossed_at=now,
        now=now + timedelta(seconds=60),
    )
    assert out["action"] is None
    # Third tick past the hold: arms.
    out = s.evaluate_availability(
        task,
        status=s.AVAILABILITY_UNAVAILABLE,
        condition_met_prev=True,
        crossed_at=now,
        now=now + timedelta(seconds=301),
    )
    assert out["action"] == "arm"


def test_availability_clears_on_recover_when_armed():
    now = dt(2026, 6, 1, 10)
    task = _availability(armed=True, clear_on_recover=True)
    out = s.evaluate_availability(
        task,
        status=s.AVAILABILITY_AVAILABLE,
        condition_met_prev=True,
        crossed_at=None,
        now=now,
    )
    assert out["action"] == "clear"
    assert out["condition_met"] is False


def test_availability_missing_status_is_indeterminate():
    """A not-yet-restored entity must never fabricate an arm or clear."""
    now = dt(2026, 6, 1, 10)
    task = _availability(armed=True, clear_on_recover=True)
    out = s.evaluate_availability(
        task,
        status=s.AVAILABILITY_MISSING,
        condition_met_prev=True,
        crossed_at=None,
        now=now,
    )
    # The whole return dict is asserted so a mutated key name (e.g. ``crossed_at`` →
    # ``CROSSED_AT``) fails the equality even without a direct key read.
    assert out == {
        "action": None,
        "condition_met": True,
        "crossed_at": None,
        # The arm consumed the crossing, so no hold waits on a re-evaluation.
        "hold_due_at": None,
    }


def test_availability_missing_ends_a_pending_hold():
    # The entity left the state machine part-way through the hold. That decides
    # nothing, and it ends the hold: an entity nobody can see is not an entity that
    # is unavailable for 10 minutes, so the clock restarts when it comes back (#336).
    cross = dt(2026, 6, 1, 10, 0, 0)
    task = _availability(for_seconds=600)
    out = s.evaluate_availability(
        task,
        status=s.AVAILABILITY_MISSING,
        condition_met_prev=True,
        crossed_at=cross,
        now=cross + timedelta(minutes=2),
    )
    assert out == {
        "action": None,
        "condition_met": False,
        "crossed_at": None,
        "hold_due_at": None,
    }
    # The hold runs from the return, so an hour of "missing" arms nothing.
    back = cross + timedelta(hours=1)
    out = s.evaluate_availability(
        task,
        status=s.AVAILABILITY_UNAVAILABLE,
        condition_met_prev=False,
        crossed_at=None,
        now=back,
    )
    assert out["action"] is None
    assert out["crossed_at"] == back


def test_availability_dormant_missing_never_arms():
    now = dt(2026, 6, 1, 10)
    task = _availability()
    out = s.evaluate_availability(
        task,
        status=s.AVAILABILITY_MISSING,
        condition_met_prev=False,
        crossed_at=None,
        now=now,
    )
    assert out == {
        "action": None,
        "condition_met": False,
        "crossed_at": None,
        "hold_due_at": None,
    }


# ── template mode ────────────────────────────────────────────────────────────
def _template(
    source="{{ (now() - as_datetime(state)) >= timedelta(hours=24) }}",
    *,
    armed=False,
    for_seconds=0,
    clear_on_recover=False,
):
    sensor = {
        "entity_id": "sensor.hub_last_seen",
        "mode": "template",
        "template": source,
    }
    if for_seconds:
        sensor["for_seconds"] = for_seconds
    if clear_on_recover:
        sensor["clear_on_recover"] = True
    return {
        "recurrence_type": "sensor",
        "sensor": sensor,
        "next_due": dt(2026, 1, 1).isoformat() if armed else None,
    }


def test_template_arms_on_a_true_render_with_no_hold():
    now = dt(2026, 6, 1, 10)
    out = s.evaluate_template(
        _template(),
        result=True,
        condition_met_prev=False,
        crossed_at=None,
        now=now,
    )
    assert out == {
        "action": "arm",
        "condition_met": True,
        # Consumed by the arm, so a template that stays true does not re-arm.
        "crossed_at": None,
        "hold_due_at": None,
    }


def test_template_does_not_rearm_while_it_stays_true():
    # The condition being true is not the signal — becoming true is. A task the user
    # completed must not reopen on the next pass just because nothing changed.
    now = dt(2026, 6, 1, 10)
    out = s.evaluate_template(
        _template(),
        result=True,
        condition_met_prev=True,
        crossed_at=None,
        now=now,
    )
    assert out["action"] is None
    assert out["condition_met"] is True


def test_template_waits_for_its_hold():
    crossed = dt(2026, 6, 1, 10)
    task = _template(for_seconds=600)
    early = s.evaluate_template(
        task,
        result=True,
        condition_met_prev=True,
        crossed_at=crossed,
        now=crossed + timedelta(seconds=599),
    )
    assert early["action"] is None
    assert early["crossed_at"] == crossed
    assert early["hold_due_at"] == crossed + timedelta(seconds=600)
    late = s.evaluate_template(
        task,
        result=True,
        condition_met_prev=True,
        crossed_at=crossed,
        now=crossed + timedelta(seconds=600),
    )
    assert late["action"] == "arm"


def test_template_clears_on_recover_when_armed():
    now = dt(2026, 6, 1, 10)
    out = s.evaluate_template(
        _template(armed=True, clear_on_recover=True),
        result=False,
        condition_met_prev=True,
        crossed_at=None,
        now=now,
    )
    assert out["action"] == "clear"
    assert out["condition_met"] is False


def test_template_keeps_an_armed_task_when_auto_clear_is_off():
    now = dt(2026, 6, 1, 10)
    out = s.evaluate_template(
        _template(armed=True),
        result=False,
        condition_met_prev=True,
        crossed_at=None,
        now=now,
    )
    assert out["action"] is None
    assert out["condition_met"] is False


def test_template_that_did_not_render_never_clears_an_armed_task():
    # The dangerous half of the indeterminate rule. Reading a broken template as "the
    # condition went away" would complete every clear_on_recover task a companion made,
    # across every entity it matched, and the completions would look like real ones.
    now = dt(2026, 6, 1, 10)
    out = s.evaluate_template(
        _template(armed=True, clear_on_recover=True),
        result=None,
        condition_met_prev=True,
        crossed_at=None,
        now=now,
    )
    assert out == {
        "action": None,
        # The carried answer survives: no reading is not a recovery.
        "condition_met": True,
        "crossed_at": None,
        "hold_due_at": None,
    }


def test_template_that_did_not_render_never_arms_a_dormant_task():
    now = dt(2026, 6, 1, 10)
    out = s.evaluate_template(
        _template(),
        result=None,
        condition_met_prev=False,
        crossed_at=None,
        now=now,
    )
    assert out == {
        "action": None,
        "condition_met": False,
        "crossed_at": None,
        "hold_due_at": None,
    }


def test_template_that_did_not_render_ends_a_pending_hold():
    # Time with no render is not time the condition was true. Banking it would arm the
    # task the moment the template rendered again, whatever the hold said (#336).
    crossed = dt(2026, 6, 1, 10)
    out = s.evaluate_template(
        _template(for_seconds=600),
        result=None,
        condition_met_prev=True,
        crossed_at=crossed,
        now=crossed + timedelta(seconds=300),
    )
    assert out == {
        "action": None,
        "condition_met": False,
        "crossed_at": None,
        "hold_due_at": None,
    }


# ── the hold's own timer (a hold ends while the entity is quiet) ─────────────


# ── the fingerprint that retires carried edge state ─────────────────────────


def test_the_fingerprint_reads_the_keys_that_state_the_condition():
    # Stated as a value, not as a comparison between two fingerprints: 2 sides of a
    # comparison move together, so a fingerprint that read the wrong key — or read
    # them in another order — would still agree with itself.
    task = _threshold(">", 90)
    task["sensor"]["attribute"] = "damp"
    assert s.condition_fingerprint(task) == (
        "sensor.humidity",
        "damp",
        "threshold",
        ">",
        90,
        None,
        None,
    )
    tank = _state("on")
    assert s.condition_fingerprint(tank) == (
        "binary_sensor.vacuum_water_tank_low",
        None,
        "state",
        None,
        None,
        "on",
        None,
    )
    stale = _template("{{ state != 'ok' }}")
    assert s.condition_fingerprint(stale) == (
        "sensor.hub_last_seen",
        None,
        "template",
        None,
        None,
        None,
        "{{ state != 'ok' }}",
    )


def test_the_fingerprint_changes_with_every_part_of_the_condition():
    # Carried edge state is an answer about one condition. Change the condition and
    # the answer is about a question nobody is asking, so the watcher starts over.
    base = _threshold(">", 90)
    assert s.condition_fingerprint(base) == s.condition_fingerprint(_threshold(">", 90))
    for changed in (
        _threshold(">", 50),  # a different limit
        _threshold("<", 90),  # a different comparison
        _state("on"),  # a different mode entirely
    ):
        assert s.condition_fingerprint(changed) != s.condition_fingerprint(base)
    # A template binding keeps its whole condition in one string, and no other field
    # moves with it. Leave `template` out of the fingerprint and every edit to it is
    # invisible, so a task stays dormant against the question the user stopped asking.
    edited = _template("{{ state != 'ok' }}")
    assert s.condition_fingerprint(edited) != s.condition_fingerprint(
        _template("{{ state == 'ok' }}")
    )
    moved = _threshold(">", 90)
    moved["sensor"]["entity_id"] = "sensor.another"
    assert s.condition_fingerprint(moved) != s.condition_fingerprint(base)
    attributed = _threshold(">", 90)
    attributed["sensor"]["attribute"] = "humidity"
    assert s.condition_fingerprint(attributed) != s.condition_fingerprint(base)


def test_the_fingerprint_ignores_what_does_not_decide_the_condition():
    # A longer hold applies to the crossing already running; auto-clear decides what
    # happens after the condition, not whether it is true. Neither retires the edge.
    base = _threshold(">", 90)
    longer = _threshold(">", 90, for_seconds=600)
    clearing = _threshold(">", 90)
    clearing["sensor"]["clear_on_recover"] = True
    assert s.condition_fingerprint(longer) == s.condition_fingerprint(base)
    assert s.condition_fingerprint(clearing) == s.condition_fingerprint(base)


def test_the_fingerprint_of_a_task_with_no_binding_is_still_comparable():
    # A task that stopped being a sensor task has no condition. It must not raise:
    # the watcher fingerprints whatever it is handed.
    assert s.condition_fingerprint({"recurrence_type": "floating"}) == (
        None,
        None,
        None,
        None,
        None,
        None,
        None,
    )


def test_hold_due_at_reports_the_moment_a_pending_hold_completes():
    # The watcher books a re-evaluation for this moment. Without it a hold only ran
    # out when the entity happened to send another state change.
    cross = dt(2026, 6, 1, 10, 0, 0)
    task = _threshold(">", 90, for_seconds=300)
    assert s.hold_due_at(task, crossed_at=cross, now=cross) == cross + timedelta(
        seconds=300
    )
    # Still pending one second before it is due.
    late = cross + timedelta(seconds=299)
    assert s.hold_due_at(task, crossed_at=cross, now=late) == cross + timedelta(
        seconds=300
    )


def test_hold_due_at_is_none_for_a_hold_that_is_already_due():
    # Exactly due counts as due: the same evaluation arms the task, so a timer for a
    # moment that has arrived would only re-book itself.
    cross = dt(2026, 6, 1, 10, 0, 0)
    task = _threshold(">", 90, for_seconds=300)
    due = cross + timedelta(seconds=300)
    assert s.hold_due_at(task, crossed_at=cross, now=due) is None
    assert s.hold_due_at(task, crossed_at=cross, now=due + timedelta(hours=2)) is None


def test_hold_due_at_is_none_without_a_hold_or_a_crossing():
    now = dt(2026, 6, 1, 10, 0, 0)
    # A mode with no hold: the crossing arms the task at once, so nothing waits.
    assert s.hold_due_at(_state("on"), crossed_at=now, now=now) is None
    assert s.hold_due_at(_threshold(">", 90), crossed_at=now, now=now) is None
    # No crossing to hold, and no sensor binding at all.
    task = _state("on", for_seconds=300)
    assert s.hold_due_at(task, crossed_at=None, now=now) is None
    assert (
        s.hold_due_at({"recurrence_type": "floating"}, crossed_at=now, now=now) is None
    )


def test_hold_due_at_is_none_for_an_armed_task():
    # An armed task cannot arm again on this crossing, so it needs no timer.
    cross = dt(2026, 6, 1, 10, 0, 0)
    task = _state("on", for_seconds=300, armed=True)
    assert s.hold_due_at(task, crossed_at=cross, now=cross) is None


def test_a_pending_hold_rides_on_the_edge_decision():
    # Each mode reports the hold on its own decision, which is what the watcher books.
    cross = dt(2026, 6, 1, 10, 0, 0)
    due = cross + timedelta(seconds=300)
    out = s.evaluate_threshold(
        _threshold(">", 90, for_seconds=300),
        reading=95,
        condition_met_prev=False,
        crossed_at=None,
        now=cross,
    )
    assert out["action"] is None and out["hold_due_at"] == due
    out = s.evaluate_state(
        _state("on", for_seconds=300),
        state="on",
        condition_met_prev=False,
        crossed_at=None,
        now=cross,
    )
    assert out["action"] is None and out["hold_due_at"] == due
    out = s.evaluate_availability(
        _availability(for_seconds=300),
        status=s.AVAILABILITY_UNAVAILABLE,
        condition_met_prev=False,
        crossed_at=None,
        now=cross,
    )
    assert out["action"] is None and out["hold_due_at"] == due


def test_arming_leaves_no_hold_to_wait_for():
    # The arm consumes the crossing, so the booked re-evaluation is dropped with it.
    cross = dt(2026, 6, 1, 10, 0, 0)
    out = s.evaluate_availability(
        _availability(for_seconds=300),
        status=s.AVAILABILITY_UNAVAILABLE,
        condition_met_prev=True,
        crossed_at=cross,
        now=cross + timedelta(seconds=300),
    )
    assert out["action"] == "arm"
    assert out["crossed_at"] is None
    assert out["hold_due_at"] is None


# ── baseline_after_delete (undoing a usage completion) ───────────────────────


def _completion(ts, *, reading=None, meter_start=..., **extra):
    entry = {"ts": ts}
    if reading is not None:
        entry["reading"] = reading
    if meter_start is not ...:
        entry["meter_start"] = meter_start
    entry.update(extra)
    return entry


def test_baseline_after_delete_restores_meter_start_of_only_completion():
    # 45,000-start task, completed at 48,000 (meter_start recorded the 45,000). Undo
    # must revert the baseline to 45,000, not leave it at 48,000 (progress back to
    # "3,000 of 10,000", not stuck at zero). This is the reported bug.
    ts = dt(2026, 6, 1, 10).isoformat()
    task = _usage(10_000, baseline=48_000, completions=[], last_completed=None)
    removed = _completion(ts, reading=48_000, meter_start=45_000)
    assert s.baseline_after_delete(task, removed, was_latest=True) == (True, 45_000)


def test_baseline_after_delete_restores_prior_completion_baseline():
    # Two completions; undoing the latest reverts to the baseline it replaced, which
    # equals the earlier completion's reading.
    ts1 = dt(2026, 5, 1, 10).isoformat()
    task = _usage(
        10_000,
        baseline=55_000,
        completions=[_completion(ts1, reading=48_000, meter_start=45_000)],
        last_completed=ts1,
    )
    removed = _completion(
        dt(2026, 6, 1, 10).isoformat(), reading=55_000, meter_start=48_000
    )
    assert s.baseline_after_delete(task, removed, was_latest=True) == (True, 48_000)


def test_baseline_after_delete_leaves_older_row_alone():
    # Undoing a non-anchor (older) completion must not touch the meter.
    ts_latest = dt(2026, 6, 1, 10).isoformat()
    task = _usage(
        10_000,
        baseline=55_000,
        completions=[_completion(ts_latest, reading=55_000, meter_start=48_000)],
        last_completed=ts_latest,
    )
    removed = _completion(
        dt(2026, 5, 1, 10).isoformat(), reading=48_000, meter_start=45_000
    )
    assert s.baseline_after_delete(task, removed, was_latest=False) == (False, None)


def test_baseline_after_delete_ignores_non_usage_task():
    task = _threshold(">", 90)
    removed = _completion(dt(2026, 6, 1, 10).isoformat(), reading=95)
    assert s.baseline_after_delete(task, removed, was_latest=True) == (False, None)


def test_baseline_after_delete_falls_back_to_latest_remaining_reading():
    # A pre-``meter_start`` entry (recorded before the field existed). Fall back to
    # the now-latest remaining completion's reading.
    ts1 = dt(2026, 5, 1, 10).isoformat()
    task = _usage(
        10_000,
        baseline=55_000,
        completions=[_completion(ts1, reading=48_000)],
        last_completed=ts1,
    )
    removed = _completion(dt(2026, 6, 1, 10).isoformat(), reading=55_000)
    assert s.baseline_after_delete(task, removed, was_latest=True) == (True, 48_000)


def test_baseline_after_delete_clears_when_no_completion_remains():
    # No ``meter_start`` and nothing left in history: clear the baseline (None) so the
    # watcher re-anchors on its next reading rather than measuring from a stale figure.
    task = _usage(10_000, baseline=48_000, completions=[], last_completed=None)
    removed = _completion(dt(2026, 6, 1, 10).isoformat(), reading=48_000)
    assert s.baseline_after_delete(task, removed, was_latest=True) == (True, None)


def test_baseline_after_delete_restores_none_meter_start():
    # A completion whose meter_start was itself None (entity was unavailable at
    # creation) clears the baseline, distinct from the missing-key fallback.
    task = _usage(10_000, baseline=48_000, completions=[], last_completed=None)
    removed = _completion(
        dt(2026, 6, 1, 10).isoformat(), reading=48_000, meter_start=None
    )
    assert s.baseline_after_delete(task, removed, was_latest=True) == (True, None)


# ── which modes carry edge state ─────────────────────────────────────────────


def test_holds_edge_state_is_true_for_every_rising_edge_mode():
    # The watcher baselines edge state on startup, and skips that baseline for a task
    # made after the last pass. This is the test that says which tasks have an edge to
    # skip, so each mode has to answer for itself.
    assert s.holds_edge_state("threshold") is True
    assert s.holds_edge_state("state") is True
    assert s.holds_edge_state("availability") is True
    assert s.holds_edge_state("template") is True


def test_holds_edge_state_is_false_for_a_usage_meter():
    # A usage meter compares the live reading against a persisted baseline, so it
    # carries nothing between evaluations and the baseline pass must still anchor it.
    assert s.holds_edge_state("usage") is False


def test_holds_edge_state_treats_an_unknown_mode_as_a_meter():
    # The watcher's baseline pass reads an unknown mode as ``usage`` (it is the else
    # branch), so this must agree — otherwise a malformed binding would be skipped by
    # one and anchored by the other.
    assert s.holds_edge_state("banana") is False
    assert s.holds_edge_state(None) is False
    assert s.holds_edge_state("") is False


def test_b07_4_backstop_counts_on_the_ha_wall_clock():
    """B07-4: 1 month from 23:30 PST on Feb 20 is 23:30 PDT on Mar 20."""
    from zoneinfo import ZoneInfo

    la = ZoneInfo("America/Los_Angeles")
    task = _backstop(300, 660, 1, "months", created=dt(2026, 1, 15).isoformat())
    task["last_completed"] = datetime(2026, 2, 20, 23, 30, tzinfo=la).isoformat()
    assert s.backstop_due(task, task["sensor"], tz=la) == datetime(
        2026, 3, 20, 23, 30, tzinfo=la
    )
    # Without a zone the stored offset is used, as before.
    assert s.backstop_due(task, task["sensor"]) == datetime(
        2026, 3, 21, 0, 30, tzinfo=la
    )


def test_b07_4_the_watcher_arms_the_backstop_on_the_ha_wall_clock():
    """At 00:00 PDT on Mar 21 the 1-month backstop from 23:30 PST is due."""
    from zoneinfo import ZoneInfo

    la = ZoneInfo("America/Los_Angeles")
    task = _backstop(300, 660, 1, "months", created=dt(2026, 1, 15).isoformat())
    task["last_completed"] = datetime(2026, 2, 20, 23, 30, tzinfo=la).isoformat()
    now = datetime(2026, 3, 21, 0, 0, tzinfo=la)
    assert s.evaluate_usage(task, reading=661, now=now)["action"] == "arm"


# ── low-severity review fixes ────────────────────────────────────────────────
def test_b14_9_parse_reading_treats_nan_and_infinity_as_no_reading():
    # A NaN compares false to every limit and an infinity arms every meter, so a
    # non-finite value is indeterminate, the same as ``unavailable``.
    for raw in ("nan", "NaN", "inf", "-inf", "Infinity", float("nan"), float("inf")):
        assert s.parse_reading(raw) is None, raw
    # Finite values at the edge still parse.
    assert s.parse_reading("-0.5") == -0.5
    assert s.parse_reading("1e308") == 1e308


def _new_york():
    from zoneinfo import ZoneInfo

    return ZoneInfo("America/New_York")


def test_x04_8_hold_counts_real_seconds_across_spring_dst():
    # 01:50 EST, then 03:05 EDT is 15 real minutes, not 75. A 1-hour hold must not
    # arm yet.
    ny = _new_york()
    cross = datetime(2027, 3, 14, 1, 50, tzinfo=ny)
    now = datetime(2027, 3, 14, 3, 5, tzinfo=ny)
    task = _threshold(">", 90, for_seconds=3600)
    out = s.evaluate_threshold(
        task, reading=95, condition_met_prev=True, crossed_at=cross, now=now
    )
    assert out["action"] is None
    assert out["crossed_at"] == cross
    # The hold ends 1 real hour after the crossing.
    assert out["hold_due_at"] == datetime(2027, 3, 14, 7, 50, tzinfo=UTC)
    # 1 real hour after the crossing, it arms.
    out = s.evaluate_threshold(
        task,
        reading=95,
        condition_met_prev=True,
        crossed_at=cross,
        now=datetime(2027, 3, 14, 3, 50, tzinfo=ny),
    )
    assert out["action"] == "arm"


def test_x04_8_hold_counts_real_seconds_across_autumn_dst():
    # 01:50 EDT plus 30 real minutes is 01:20 EST. A 10-minute hold is done.
    ny = _new_york()
    cross = datetime(2026, 11, 1, 1, 50, tzinfo=ny)  # fold=0: EDT
    now = datetime(2026, 11, 1, 1, 20, fold=1, tzinfo=ny)  # EST
    task = _threshold(">", 90, for_seconds=600)
    out = s.evaluate_threshold(
        task, reading=95, condition_met_prev=True, crossed_at=cross, now=now
    )
    assert out["action"] == "arm"
    # The hold is due 10 real minutes after the crossing.
    assert s.hold_due_at(task, crossed_at=cross, now=cross) == datetime(
        2026, 11, 1, 6, 0, tzinfo=UTC
    )


# ── an edit of a usage task's limits ─────────────────────────────────────────
_NOW = dt(2026, 6, 1)


def _clears(before, after, reading):
    return s.target_edit_clears(before, after, reading=reading, now=_NOW)


def test_a_raised_target_clears_only_below_the_new_target():
    old = _usage(100, 0, armed=True)
    assert _clears(old, _usage(500, 0, armed=True), 120) is True
    assert _clears(old, _usage(120, 0, armed=True), 120) is False
    assert _clears(old, _usage(121, 0, armed=True), 120) is True


def test_a_usage_task_that_a_person_made_due_survives_an_edit():
    old = _usage(100, 0, armed=True)
    assert _clears(old, _usage(500, 0, armed=True), 99) is False
    assert _clears(old, _usage(500, 0, armed=True), None) is False


def test_a_dormant_usage_task_has_no_due_date_to_clear():
    assert _clears(_usage(100, 0), _usage(500, 0), 120) is False


def test_a_raised_time_limit_clears_with_no_reading():
    def task(months):
        built = _usage(100, 0, armed=True, created=dt(2026, 1, 1).isoformat())
        built["sensor"]["also_every"] = {"interval": months, "unit": "months"}
        return built

    assert _clears(task(3), task(12), None) is True
    assert _clears(task(3), task(4), None) is False


def test_an_edit_to_another_meter_or_mode_clears_nothing():
    old = _usage(100, 0, armed=True)
    other = _usage(500, 0, armed=True)
    other["sensor"]["entity_id"] = "sensor.other"
    assert _clears(old, other, 120) is False
    attribute = _usage(500, 0, armed=True)
    attribute["sensor"]["attribute"] = "km"
    assert _clears(old, attribute, 120) is False
    new = _usage(500, 0, armed=True)
    same_entity = {"entity_id": "sensor.odometer"}
    edge = _threshold("above", 10, armed=True)
    edge["sensor"].update(same_entity)
    assert _clears(old, edge, 120) is False
    assert _clears(edge, new, 120) is False
    assert _clears(edge, edge, 120) is False
    floating = {"recurrence_type": "floating", "next_due": old["next_due"]}
    assert _clears(floating, new, 120) is False
    assert _clears(old, floating, 120) is False
