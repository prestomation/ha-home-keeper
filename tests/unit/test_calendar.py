"""Unit tests for the calendar entity's window semantics (``calendar.py``).

The calendar entity is a thin projection over the pure ``recurrence`` engine, but
it imports Home Assistant (``CalendarEntity``/``CoordinatorEntity``/``dt_util``).
Rather than pull in the full HA test harness, we load ``calendar.py`` under the
same synthetic ``hk`` package used by the other pure unit tests (see
``tests/conftest.py``), over the shared stub tree in ``ha_stubs.py``. This keeps
the high-value window-overlap logic (N6) under fast, deterministic unit
coverage; the store/entity wiring is exercised by the integration suite.

The clock comes from that tree's ``dt_util.now``, which raises until a test
patches it — so an occurrence test that forgot to say *when* it is fails loudly
rather than drifting with today's date.
"""

from __future__ import annotations

import asyncio
import importlib.util
import sys
import types
from datetime import datetime, timedelta, timezone
from pathlib import Path

from ha_stubs import install_ha_stubs
from hk_pass_memo import PassMemo

TZ = timezone(timedelta(hours=-4))


def _dt(y, mo, d, h=0, mi=0) -> datetime:
    return datetime(y, mo, d, h, mi, tzinfo=TZ)


def _load_calendar() -> types.ModuleType:
    """Load ``calendar.py`` as ``hk.calendar`` so its relative imports resolve."""
    if "hk.calendar" in sys.modules:
        return sys.modules["hk.calendar"]
    install_ha_stubs()
    # ``from .coordinator import HomeKeeperCoordinator`` — the real module pulls in
    # HA/store; the entity only needs the name for typing, so stub it.
    if "hk.coordinator" not in sys.modules:
        coord = types.ModuleType("hk.coordinator")
        coord.HomeKeeperCoordinator = type("HomeKeeperCoordinator", (), {})
        sys.modules["hk.coordinator"] = coord
    component_dir = (
        Path(__file__).resolve().parent.parent.parent
        / "custom_components"
        / "home_keeper"
    )
    spec = importlib.util.spec_from_file_location(
        "hk.calendar", str(component_dir / "calendar.py")
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["hk.calendar"] = module
    spec.loader.exec_module(module)
    return module


cal = _load_calendar()


def _entity(tasks: dict) -> object:
    """Build a calendar entity backed by an in-memory coordinator (no __init__)."""
    entity = object.__new__(cal.HomeKeeperCalendarEntity)
    entity.coordinator = types.SimpleNamespace(data=tasks, memo=PassMemo())
    return entity


def _fixed_task(anchor: datetime, freq="DAILY", interval=1, **over) -> dict:
    task = {
        "id": "t_fixed",
        "name": "Fixed chore",
        "recurrence_type": "fixed",
        "freq": freq,
        "interval": interval,
        "anchor": anchor.isoformat(),
        "enabled": True,
    }
    task.update(over)
    return task


def _floating_task(next_due: datetime, **over) -> dict:
    task = {
        "id": "t_float",
        "name": "Floating chore",
        "recurrence_type": "floating",
        "next_due": next_due.isoformat(),
        "enabled": True,
    }
    task.update(over)
    return task


# EVENT_DURATION is 1 hour in calendar.py.
DUR = cal.EVENT_DURATION
assert timedelta(hours=1) == DUR


def test_the_steps_do_not_change_the_text_of_an_event():
    """#658: a calendar event shows the name and the notes of the task."""
    steps = [{"id": "a", "text": "Drain", "done": True}]
    task = _fixed_task(_dt(2026, 6, 1, 9), notes="Use the ladder", steps=steps)
    event = cal._event_for(task, _dt(2026, 6, 15, 9))
    assert (event.summary, event.description) == ("Fixed chore", "Use the ladder")


# --- (a) event property: occurrence active during its window ----------------


def test_event_returns_in_progress_fixed_occurrence(monkeypatch):
    """A fixed occurrence that started 30 min ago is still the active event."""
    anchor = _dt(2026, 6, 1, 9)  # 09:00 daily
    now = _dt(2026, 6, 15, 9, 30)  # 30 min into the 09:00 occurrence
    monkeypatch.setattr(cal.dt_util, "now", lambda: now)

    entity = _entity({"t_fixed": _fixed_task(anchor)})
    event = entity.event

    assert event is not None
    # The active (in-progress) occurrence is 09:00 today, not tomorrow's 09:00.
    assert event.start == _dt(2026, 6, 15, 9)
    assert event.end == _dt(2026, 6, 15, 10)


def test_event_returns_in_progress_floating_occurrence(monkeypatch):
    """The floating branch keeps an in-progress occurrence active (baseline)."""
    now = _dt(2026, 6, 15, 9, 30)
    monkeypatch.setattr(cal.dt_util, "now", lambda: now)

    entity = _entity({"t_float": _floating_task(_dt(2026, 6, 15, 9))})
    event = entity.event

    assert event is not None
    assert event.start == _dt(2026, 6, 15, 9)


def test_event_skips_fixed_occurrence_after_window_ends(monkeypatch):
    """Once the window has fully passed, the next occurrence is returned."""
    anchor = _dt(2026, 6, 1, 9)
    now = _dt(2026, 6, 15, 10, 30)  # 90 min past the 09:00 start → window over
    monkeypatch.setattr(cal.dt_util, "now", lambda: now)

    entity = _entity({"t_fixed": _fixed_task(anchor)})
    event = entity.event

    assert event is not None
    # 09:00 today has ended (10:00); the soonest live occurrence is tomorrow 09:00.
    assert event.start == _dt(2026, 6, 16, 9)


# --- (b) get_events: window start falling inside an occurrence's window ------


def test_collect_events_includes_fixed_occurrence_overlapping_window_start():
    anchor = _dt(2026, 6, 1, 9)
    entity = _entity({"t_fixed": _fixed_task(anchor)})

    # Window starts at 09:30, i.e. inside the 09:00 occurrence's [09:00,10:00) window.
    start = _dt(2026, 6, 15, 9, 30)
    end = _dt(2026, 6, 15, 23)
    starts = [e.start for e in entity._collect_events(start, end)]

    assert _dt(2026, 6, 15, 9) in starts  # overlapping-start occurrence included


def test_collect_events_includes_floating_occurrence_overlapping_window_start():
    entity = _entity({"t_float": _floating_task(_dt(2026, 6, 15, 9))})

    start = _dt(2026, 6, 15, 9, 30)  # inside the [09:00,10:00) window
    end = _dt(2026, 6, 16, 0)
    starts = [e.start for e in entity._collect_events(start, end)]

    assert _dt(2026, 6, 15, 9) in starts


def test_collect_events_excludes_occurrence_ended_before_window():
    """A non-overlapping past occurrence stays excluded (no double-count/leak)."""
    anchor = _dt(2026, 6, 1, 9)
    entity = _entity({"t_fixed": _fixed_task(anchor)})

    # Window starts at 10:30 — after the 09:00 occurrence's window fully ended.
    start = _dt(2026, 6, 15, 10, 30)
    end = _dt(2026, 6, 16, 23)
    starts = [e.start for e in entity._collect_events(start, end)]

    assert _dt(2026, 6, 15, 9) not in starts  # ended (10:00) before window start
    assert _dt(2026, 6, 16, 9) in starts  # tomorrow's occurrence is inside window


def test_collect_events_normal_window_returns_each_occurrence_once():
    """A plain multi-day window lists each daily occurrence exactly once."""
    anchor = _dt(2026, 6, 1, 9)
    entity = _entity({"t_fixed": _fixed_task(anchor)})

    start = _dt(2026, 6, 15, 0)
    end = _dt(2026, 6, 18, 0)  # covers 15th, 16th, 17th 09:00 occurrences
    starts = [e.start for e in entity._collect_events(start, end)]

    assert starts == [
        _dt(2026, 6, 15, 9),
        _dt(2026, 6, 16, 9),
        _dt(2026, 6, 17, 9),
    ]


# --- (c) active season: the calendar shows only in-season occurrences --------


def test_event_skips_ahead_to_the_first_in_season_occurrence(monkeypatch):
    """A daily task in December, restricted to a single day in April."""
    anchor = _dt(2026, 6, 1, 9)
    now = _dt(2026, 12, 15, 8)
    monkeypatch.setattr(cal.dt_util, "now", lambda: now)

    task = _fixed_task(anchor, active_season=[{"start": "04-10", "end": "04-10"}])
    event = _entity({"t_fixed": task}).event

    assert event is not None
    assert event.start == _dt(2027, 4, 10, 9)


def test_event_is_none_when_the_grid_never_lands_in_the_season(monkeypatch):
    """A grid that cannot intersect its season leaves the task off the calendar.

    Every 12 months from a January anchor, in a March-only season: the grid only
    ever lands in January, so the search exhausts its iteration bound. Nothing is
    shown rather than a date outside the season being invented — the task is still
    in the panel and on the to-do list, which is where it is acted on.
    """
    anchor = _dt(2026, 1, 15, 9)
    now = _dt(2026, 6, 15, 8)
    monkeypatch.setattr(cal.dt_util, "now", lambda: now)

    task = _fixed_task(
        anchor,
        freq="MONTHLY",
        interval=12,
        active_season=[{"start": "03-01", "end": "03-31"}],
    )

    assert _entity({"t_fixed": task}).event is None


def test_collect_events_drops_occurrences_outside_every_season_window():
    """Two windows, and a stretch of the year covered by neither."""
    anchor = _dt(2026, 1, 1, 9)  # daily at 09:00
    task = _fixed_task(
        anchor,
        active_season=[
            {"start": "04-01", "end": "04-03"},
            {"start": "04-06", "end": "04-07"},
        ],
    )
    entity = _entity({"t_fixed": task})

    starts = [e.start for e in entity._collect_events(_dt(2026, 4, 1), _dt(2026, 4, 9))]

    assert starts == [
        _dt(2026, 4, 1, 9),
        _dt(2026, 4, 2, 9),
        _dt(2026, 4, 3, 9),
        _dt(2026, 4, 6, 9),
        _dt(2026, 4, 7, 9),
    ]


def test_collect_events_keeps_a_wrapping_season_across_the_new_year():
    """November through March includes both sides of the year boundary."""
    anchor = _dt(2026, 1, 1, 9)
    task = _fixed_task(anchor, active_season=[{"start": "11-01", "end": "03-31"}])
    entity = _entity({"t_fixed": task})

    starts = [
        e.start for e in entity._collect_events(_dt(2026, 12, 30), _dt(2027, 1, 3))
    ]

    assert starts == [
        _dt(2026, 12, 30, 9),
        _dt(2026, 12, 31, 9),
        _dt(2027, 1, 1, 9),
        _dt(2027, 1, 2, 9),
    ]


def test_the_season_search_stops_at_its_iteration_bound(monkeypatch):
    """The walk toward an in-season occurrence is bounded, not open-ended.

    The pathological case above proves `None` comes back; this proves *why*. A grid
    that never lands in its season would otherwise walk forever, and a calendar read
    that never returns is worse than a task that isn't on the calendar. Shrinking the
    bound makes the count observable: the walk takes exactly that many steps and
    stops.
    """
    steps = 0
    real_next = cal.recurrence.next_task_occurrence

    def counted(*args, **kwargs):
        nonlocal steps
        steps += 1
        return real_next(*args, **kwargs)

    monkeypatch.setattr(cal.recurrence, "next_task_occurrence", counted)
    monkeypatch.setattr(cal.recurrence, "MAX_SEASON_STEPS", 5)
    monkeypatch.setattr(cal.dt_util, "now", lambda: _dt(2026, 6, 15, 8))

    task = _fixed_task(
        _dt(2026, 1, 15, 9),
        freq="MONTHLY",
        interval=12,
        active_season=[{"start": "03-01", "end": "03-31"}],
    )

    assert _entity({"t_fixed": task}).event is None
    # 1 date a year for 20 years, so the step cap stops the walk, not the horizon.
    assert steps == 5


def test_collect_events_keeps_the_local_hour_across_a_dst_transition():
    """The calendar projects the anchor grid itself, so it drifts wherever the engine
    does. A stored anchor is offset-only (an ISO string has no zone identity), and
    Home Assistant hands ``async_get_events`` a window already through
    ``dt_util.as_local`` — so the window is what tells the grid which zone to hold.
    Without that, a 09:00 task would list at 08:00 for half the year and disagree with
    its own to-do entity.
    """
    from zoneinfo import ZoneInfo

    zone = ZoneInfo("America/New_York")
    stored = datetime(2026, 6, 1, 9, tzinfo=zone).isoformat()
    entity = _entity({"t_fixed": _fixed_task(datetime.fromisoformat(stored))})

    # A window on the far side of the autumn transition, in the zone HA would pass.
    start = datetime(2026, 11, 5, 0, tzinfo=zone)
    end = datetime(2026, 11, 7, 0, tzinfo=zone)
    hours = {e.start.astimezone(zone).hour for e in entity._collect_events(start, end)}

    assert hours == {9}, f"occurrences drifted off 09:00 local: {sorted(hours)}"


# --- B11-2: a fixed task follows its next_due, as every other surface does ----


def _starts(entity, start, end):
    return [e.start for e in entity._collect_events(start, end)]


def test_b11_2_a_fixed_task_done_early_shows_its_next_occurrence(monkeypatch):
    """Daily 10:00, done at 09:00: the event is tomorrow, not today at 10:00."""
    now = _dt(2026, 9, 30, 9)
    monkeypatch.setattr(cal.dt_util, "now", lambda: now)
    task = _fixed_task(_dt(2026, 9, 1, 10), next_due=_dt(2026, 10, 1, 10).isoformat())
    entity = _entity({"t_fixed": task})
    assert entity.event.start == _dt(2026, 10, 1, 10)
    assert _starts(entity, _dt(2026, 9, 30), _dt(2026, 10, 3)) == [
        _dt(2026, 10, 1, 10),
        _dt(2026, 10, 2, 10),
    ]


def test_b11_2_a_snoozed_fixed_task_shows_the_snooze_time(monkeypatch):
    now = _dt(2026, 9, 30, 9)
    monkeypatch.setattr(cal.dt_util, "now", lambda: now)
    snoozed = _dt(2026, 10, 3, 18)
    task = _fixed_task(_dt(2026, 9, 1, 10), next_due=snoozed.isoformat())
    entity = _entity({"t_fixed": task})
    assert entity.event.start == snoozed
    assert _starts(entity, _dt(2026, 9, 29), _dt(2026, 10, 5)) == [
        # The past occurrence before now stays: it is history, not the snooze.
        _dt(2026, 9, 29, 10),
        snoozed,
        _dt(2026, 10, 4, 10),
    ]


def test_b11_2_due_today_on_a_fixed_task_shows_today(monkeypatch):
    now = _dt(2026, 9, 30, 12)
    monkeypatch.setattr(cal.dt_util, "now", lambda: now)
    task = _fixed_task(_dt(2026, 9, 5, 10), freq="WEEKLY", next_due=now.isoformat())
    entity = _entity({"t_fixed": task})
    assert entity.event.start == now
    assert _starts(entity, _dt(2026, 9, 30), _dt(2026, 10, 4)) == [
        now,
        _dt(2026, 10, 3, 10),
    ]


def test_b11_2_an_overdue_fixed_task_keeps_its_grid(monkeypatch):
    """A next_due in the past removes nothing, and is not shown twice."""
    now = _dt(2026, 9, 30, 12)
    monkeypatch.setattr(cal.dt_util, "now", lambda: now)
    task = _fixed_task(_dt(2026, 9, 1, 10), next_due=_dt(2026, 9, 29, 10).isoformat())
    entity = _entity({"t_fixed": task})
    assert entity.event.start == _dt(2026, 10, 1, 10)
    assert _starts(entity, _dt(2026, 9, 29), _dt(2026, 10, 2)) == [
        _dt(2026, 9, 29, 10),
        _dt(2026, 9, 30, 10),
        _dt(2026, 10, 1, 10),
    ]


def test_b11_2_an_in_progress_next_due_is_still_the_event(monkeypatch):
    """next_due 30 minutes ago is inside its 1-hour event, like the grid case."""
    now = _dt(2026, 9, 30, 10, 30)
    monkeypatch.setattr(cal.dt_util, "now", lambda: now)
    snoozed = _dt(2026, 9, 30, 10, 0)
    task = _fixed_task(_dt(2026, 9, 1, 8), next_due=snoozed.isoformat())
    entity = _entity({"t_fixed": task})
    assert entity.event.start == snoozed
    ended = _fixed_task(
        _dt(2026, 9, 1, 8), next_due=_dt(2026, 9, 30, 9, 30).isoformat()
    )
    assert _entity({"t_fixed": ended}).event.start == _dt(2026, 10, 1, 8)


def test_b11_2_a_next_due_outside_the_window_is_not_added(monkeypatch):
    now = _dt(2026, 9, 30, 9)
    monkeypatch.setattr(cal.dt_util, "now", lambda: now)
    task = _fixed_task(_dt(2026, 9, 1, 10), next_due=_dt(2026, 10, 10, 18).isoformat())
    entity = _entity({"t_fixed": task})
    # Every grid occurrence before the snooze goes, and the snooze is past the end.
    assert _starts(entity, _dt(2026, 10, 1), _dt(2026, 10, 3)) == []
    # A window that ends before the snooze starts, and one that starts after it ends.
    assert _starts(entity, _dt(2026, 10, 10, 19), _dt(2026, 10, 12)) == [
        _dt(2026, 10, 11, 10)
    ]
    assert _dt(2026, 10, 10, 18) in _starts(
        entity, _dt(2026, 10, 10, 18, 30), _dt(2026, 10, 11)
    )
    assert _starts(entity, _dt(2026, 10, 10), _dt(2026, 10, 10, 18)) == []


# --- low-severity review fixes -----------------------------------------------


def test_b11_7_collect_events_drops_a_fixed_occurrence_that_ends_at_the_window_start():
    """A 06:00-07:00 occurrence is not in a window that starts at 07:00."""
    anchor = _dt(2026, 6, 1, 6)
    entity = _entity({"t_fixed": _fixed_task(anchor)})

    starts = [
        e.start
        for e in entity._collect_events(_dt(2026, 6, 15, 7), _dt(2026, 6, 15, 22))
    ]

    assert starts == []
    # 1 minute earlier, the occurrence is in progress and in the window.
    starts = [
        e.start
        for e in entity._collect_events(_dt(2026, 6, 15, 6, 59), _dt(2026, 6, 15, 22))
    ]
    assert starts == [_dt(2026, 6, 15, 6)]


def test_b11_8_season_walk_steps_from_the_last_occurrence(monkeypatch):
    """Each step of the walk searches from after the last date, not from the start.

    A search from the same point on each step would find the same date again and
    never move. A date out of season moves the search to 1 second before the next
    season start. Every 12 months from Jan 31 never meets an April to September season.
    """
    afters: list[datetime] = []
    found: list[datetime] = []
    real_next = cal.recurrence.next_task_occurrence

    def counted(task, *, after):
        afters.append(after)
        found.append(real_next(task, after=after))
        return found[-1]

    monkeypatch.setattr(cal.recurrence, "next_task_occurrence", counted)
    monkeypatch.setattr(cal.recurrence, "MAX_SEASON_STEPS", 4)
    now = _dt(2026, 6, 15, 8)
    monkeypatch.setattr(cal.dt_util, "now", lambda: now)

    task = _fixed_task(
        _dt(2026, 1, 31, 9),
        freq="MONTHLY",
        interval=12,
        active_season=[{"start": "04-01", "end": "09-30"}],
    )

    assert _entity({"t_fixed": task}).event is None
    assert found == [_dt(year, 1, 31, 9) for year in (2027, 2028, 2029, 2030)]
    assert afters == [
        now - cal.EVENT_DURATION,
        *(_dt(year, 4, 1) - timedelta(seconds=1) for year in (2027, 2028, 2029)),
    ]


def test_b11_8_season_walk_lands_on_the_grid(monkeypatch):
    """A day-31 schedule uses the last day of a short month: Feb 28, Mar 31, Apr 30."""
    monkeypatch.setattr(cal.dt_util, "now", lambda: _dt(2026, 1, 31, 12))

    task = _fixed_task(
        _dt(2026, 1, 31, 9),
        freq="MONTHLY",
        interval=1,
        active_season=[{"start": "04-01", "end": "09-30"}],
    )
    event = _entity({"t_fixed": task}).event

    assert event is not None
    assert event.start == _dt(2026, 4, 30, 9)


def test_b11_5_armed_sensor_and_triggered_tasks_stay_off_the_calendar(monkeypatch):
    """The guide says the calendar does not show these tasks, armed or not."""
    now = _dt(2026, 6, 15, 9, 30)
    monkeypatch.setattr(cal.dt_util, "now", lambda: now)
    armed = _dt(2026, 6, 15, 9)
    tasks = {
        "t_sensor": _floating_task(armed, id="t_sensor", recurrence_type="sensor"),
        "t_trig": _floating_task(armed, id="t_trig", recurrence_type="triggered"),
    }
    entity = _entity(tasks)

    assert entity.event is None
    assert entity._collect_events(_dt(2026, 6, 15), _dt(2026, 6, 16)) == []


def test_x13_4_the_entity_has_a_translated_name_on_the_service_device() -> None:
    """The name comes from strings.json, and the device supplies "Home Keeper"."""
    import json

    entity = cal.HomeKeeperCalendarEntity(types.SimpleNamespace(data={}))
    assert entity._attr_has_entity_name is True
    assert entity._attr_translation_key == "upcoming_tasks"
    assert entity._attr_device_info["name"] == "Home Keeper"
    assert entity._attr_device_info["identifiers"] == {("home_keeper", "service")}
    component = Path(__file__).resolve().parent.parent.parent / "custom_components"
    strings = json.loads((component / "home_keeper" / "strings.json").read_text())
    platform = "calendar"
    assert strings["entity"][platform]["upcoming_tasks"]["name"] == "Upcoming tasks"


# --- RRULE events and moved dates -------------------------------------------

from zoneinfo import ZoneInfo  # noqa: E402

import pytest  # noqa: E402


def _rule_task(**over) -> dict:
    task = {
        "id": "t_bins",
        "name": "Take trash out",
        "recurrence_type": "fixed",
        "rrule": "FREQ=WEEKLY;BYDAY=TU,FR",
        "anchor": _dt(2026, 9, 29, 7).isoformat(),
        "moved_occurrences": [],
        "next_due": _dt(2026, 10, 2, 7).isoformat(),
        "enabled": True,
    }
    task.update(over)
    return task


@pytest.fixture
def local_tz(monkeypatch):
    """Make HA's local zone the suite's fixed offset, and fix the clock.

    The calendar follows ``next_due`` from now on (B11-2). A test that needs another
    time patches ``now`` again.
    """
    monkeypatch.setattr(cal.dt_util, "as_local", lambda value: value.astimezone(TZ))
    monkeypatch.setattr(cal.dt_util, "get_default_time_zone", lambda: TZ)
    monkeypatch.setattr(cal.dt_util, "now", lambda: _dt(2026, 10, 1, 12))


def test_a_rule_task_shows_each_day_of_its_rule(local_tz):
    entity = _entity({"t_bins": _rule_task()})
    events = entity._collect_events(_dt(2026, 10, 1), _dt(2026, 10, 7))
    assert [e.start for e in events] == [_dt(2026, 10, 2, 7), _dt(2026, 10, 6, 7)]
    assert events[0].uid == f"t_bins_{_dt(2026, 10, 2, 7).isoformat()}"


def test_a_moved_date_shows_on_its_new_day(local_tz):
    task = _rule_task(
        moved_occurrences=[
            {
                "from": _dt(2026, 10, 9, 7).isoformat(),
                "to": _dt(2026, 10, 10, 7).isoformat(),
            }
        ]
    )
    events = _entity({"t_bins": task})._collect_events(
        _dt(2026, 10, 8), _dt(2026, 10, 12)
    )
    assert [e.start for e in events] == [_dt(2026, 10, 10, 7)]


def test_a_snoozed_fixed_task_shows_its_snoozed_date(local_tz, monkeypatch):
    now = _dt(2026, 10, 1, 12)
    monkeypatch.setattr(cal.dt_util, "now", lambda: now)
    snoozed = _dt(2026, 10, 3, 18)
    task = _rule_task(next_due=snoozed.isoformat())
    entity = _entity({"t_bins": task})
    events = entity._collect_events(_dt(2026, 9, 28), _dt(2026, 10, 8))
    # Tue 29 is before now and stays; Fri 2 is dealt with by the snooze; Tue 6 stays.
    assert [e.start for e in events] == [
        _dt(2026, 9, 29, 7),
        snoozed,
        _dt(2026, 10, 6, 7),
    ]
    assert entity.event.start == snoozed


def test_a_passed_snooze_does_not_hide_the_schedule(local_tz, monkeypatch):
    now = _dt(2026, 10, 5, 12)
    monkeypatch.setattr(cal.dt_util, "now", lambda: now)
    task = _rule_task(next_due=_dt(2026, 10, 3, 18).isoformat())
    events = _entity({"t_bins": task})._collect_events(
        _dt(2026, 10, 5), _dt(2026, 10, 8)
    )
    assert [e.start for e in events] == [_dt(2026, 10, 6, 7)]


def test_the_next_event_is_the_next_rule_date(local_tz, monkeypatch):
    monkeypatch.setattr(cal.dt_util, "now", lambda: _dt(2026, 10, 1, 12))
    task = _rule_task(next_due=None)
    assert _entity({"t_bins": task}).event.start == _dt(2026, 10, 2, 7)


def test_a_rule_with_no_dates_leaves_the_calendar_quiet(local_tz, monkeypatch):
    monkeypatch.setattr(cal.dt_util, "now", lambda: _dt(2026, 10, 1, 12))
    task = _rule_task(rrule="FREQ=YEARLY;BYMONTH=2;BYMONTHDAY=30", next_due=None)
    entity = _entity({"t_bins": task})
    assert entity.event is None
    assert entity._collect_events(_dt(2026, 10, 1), _dt(2027, 10, 1)) == []


def test_the_calendar_is_read_only():
    assert not getattr(_entity({}), "_attr_supported_features", 0)


def test_a_summer_anchor_is_not_a_snooze_in_winter(monkeypatch):
    # The anchor is stored at a summer offset and next_due at a winter one. Judged
    # at their own offsets the two are an hour apart, and the task read as snoozed:
    # the date showed twice.
    la = ZoneInfo("America/Los_Angeles")
    monkeypatch.setattr(cal.dt_util, "get_default_time_zone", lambda: la)
    monkeypatch.setattr(
        cal.dt_util, "now", lambda: datetime(2026, 11, 20, 12, tzinfo=la)
    )
    monkeypatch.setattr(cal.dt_util, "as_local", lambda value: value.astimezone(la))
    task = _rule_task(
        rrule="FREQ=WEEKLY;BYDAY=TU",
        anchor="2026-07-07T10:00:00-07:00",
        next_due="2026-11-24T10:00:00-08:00",
    )
    events = _entity({"t_bins": task})._collect_events(
        datetime(2026, 11, 23, tzinfo=la), datetime(2026, 11, 26, tzinfo=la)
    )
    assert len(events) == 1


# --- async_get_events runs off the event loop --------------------------------


class _ExecutorHass:
    """A ``hass`` whose ``async_add_executor_job`` uses a real worker thread."""

    def __init__(self) -> None:
        self.executor_calls = 0

    async def async_add_executor_job(self, func, *args):
        self.executor_calls += 1
        return await asyncio.get_running_loop().run_in_executor(None, func, *args)


def test_async_get_events_runs_the_work_in_an_executor_thread(monkeypatch):
    import threading

    loop_thread = threading.get_ident()
    threads: list[int] = []
    real = cal._fixed_events

    def spy(task, start, end):
        threads.append(threading.get_ident())
        return real(task, start, end)

    monkeypatch.setattr(cal, "_fixed_events", spy)
    entity = _entity({"t_fixed": _fixed_task(_dt(2026, 1, 1, 9))})
    hass = _ExecutorHass()
    start, end = _dt(2026, 3, 1), _dt(2026, 3, 8)
    events = asyncio.run(entity.async_get_events(hass, start, end))
    assert hass.executor_calls == 1
    assert threads, "the fixed task was not expanded"
    assert loop_thread not in threads
    assert [e.start for e in events] == [_dt(2026, 3, d, 9) for d in range(1, 8)]


def test_async_get_events_result_equals_the_sync_collection():
    tasks = {
        "a": _fixed_task(_dt(2026, 1, 1, 9), id="a"),
        "b": _floating_task(_dt(2026, 3, 3, 8), id="b"),
        "c": _fixed_task(_dt(2026, 1, 15, 7), freq="WEEKLY", id="c"),
        "d": _floating_task(_dt(2026, 3, 4), id="d", enabled=False),
    }
    entity = _entity(tasks)
    start, end = _dt(2026, 3, 1), _dt(2026, 3, 15)
    got = asyncio.run(entity.async_get_events(_ExecutorHass(), start, end))

    def key(events):
        return [(e.uid, e.start, e.end, e.summary) for e in events]

    assert key(got) == key(entity._collect_events(start, end))
    assert len(got) > 10
    assert [e.start for e in got] == sorted(e.start for e in got)


def test_async_get_events_ignores_a_task_changed_after_the_snapshot():
    """The worker reads a snapshot, so a later change in the loop cannot reach it."""
    tasks = {"a": _fixed_task(_dt(2026, 1, 1, 9), id="a")}
    entity = _entity(tasks)

    class _Hass:
        async def async_add_executor_job(self, func, *args):
            tasks["a"]["name"] = "Renamed"  # the loop changes the task meanwhile
            tasks["z"] = _floating_task(_dt(2026, 3, 2), id="z")
            return func(*args)

    got = asyncio.run(
        entity.async_get_events(_Hass(), _dt(2026, 3, 1), _dt(2026, 3, 3))
    )
    assert {e.summary for e in got} == {"Fixed chore"}


def test_async_get_events_ignores_nested_changes_after_the_snapshot():
    """The store edits log entries in place, so the snapshot must copy deeply."""
    task = _fixed_task(
        _dt(2026, 1, 1, 9),
        id="a",
        completions=[{"ts": "2026-02-01T09:00:00-04:00", "note": "x"}],
        skips=[],
        moved_occurrences=[],
    )
    entity = _entity({"a": task})
    seen: list[tuple] = []
    real = cal.HomeKeeperCalendarEntity._collect_from

    def spy(tasks, start, end):
        seen.append(
            (
                tasks[0]["completions"][0]["note"],
                len(tasks[0]["completions"]),
                len(tasks[0]["skips"]),
            )
        )
        return real(tasks, start, end)

    class _Hass:
        async def async_add_executor_job(self, func, *args):
            task["completions"][0]["note"] = "changed"  # entry edited in place
            task["completions"].append({"ts": "2026-02-02T09:00:00-04:00"})
            task["skips"].append({"skipped_at": "2026-02-03T09:00:00-04:00"})
            return spy(*args)

    asyncio.run(entity.async_get_events(_Hass(), _dt(2026, 3, 1), _dt(2026, 3, 3)))
    assert seen == [("x", 1, 0)]


# --- a stored date outside the window ----------------------------------------


@pytest.mark.parametrize(
    "due", ["9999-12-31T23:59:59-12:00", "0001-01-01T00:00:00+14:00"]
)
def test_a_due_outside_the_window_gives_no_event(monkeypatch, due):
    monkeypatch.setattr(cal.dt_util, "now", lambda: _dt(2026, 6, 15, 9))
    task = {
        "id": "t_far",
        "name": "Far chore",
        "recurrence_type": "floating",
        "next_due": due,
        "enabled": True,
    }
    entity = _entity({"t_far": task})
    assert entity.event is None
    assert entity._collect_events(_dt(2026, 6, 1), _dt(2026, 7, 1)) == []


# --- the next event across many tasks ---------------------------------------


def _many_tasks(now: datetime) -> dict:
    """Floating and fixed tasks, a disabled one and a triggered one."""
    tasks: dict = {}
    for i in range(20):
        tasks[f"f{i}"] = _floating_task(
            now + timedelta(days=3 + i), id=f"f{i}", name=f"Floating {i}"
        )
    tasks["x_disabled"] = _floating_task(
        now + timedelta(hours=2), id="x_disabled", enabled=False
    )
    tasks["x_trig"] = _floating_task(
        now + timedelta(hours=2), id="x_trig", recurrence_type="triggered"
    )
    tasks["x_fixed"] = _fixed_task(
        _dt(2026, 6, 1, 9), freq="WEEKLY", id="x_fixed", name="Weekly"
    )
    return tasks


def test_the_event_is_the_soonest_of_many_tasks(monkeypatch):
    now = _dt(2026, 6, 15, 12)
    monkeypatch.setattr(cal.dt_util, "now", lambda: now)
    event = _entity(_many_tasks(now)).event
    # The first floating task is on 18 June and the weekly task on 22 June. The
    # disabled and the triggered tasks at 14:00 today do not count.
    assert event.summary == "Floating 0"
    assert event.start == now + timedelta(days=3)


def test_a_tie_keeps_the_first_task(monkeypatch):
    now = _dt(2026, 6, 15, 12)
    monkeypatch.setattr(cal.dt_util, "now", lambda: now)
    due = now + timedelta(days=1)
    tasks = {
        "a": _floating_task(due, id="a", name="First"),
        "b": _floating_task(due, id="b", name="Second"),
    }
    assert _entity(tasks).event.summary == "First"


def test_the_event_builds_1_calendar_event(monkeypatch):
    """Only the soonest task becomes a ``CalendarEvent``.

    Home Assistant reads ``event`` more than once for each state write, and a config
    entry reload writes the state. Building an event for each task made a service
    call that reloads hold the event loop for a long step.
    """
    now = _dt(2026, 6, 15, 12)
    monkeypatch.setattr(cal.dt_util, "now", lambda: now)
    built = []
    real = cal.CalendarEvent

    def counting(**kwargs):
        built.append(kwargs["summary"])
        return real(**kwargs)

    monkeypatch.setattr(cal, "CalendarEvent", counting)
    assert _entity(_many_tasks(now)).event.summary == "Floating 0"
    assert built == ["Floating 0"]


def test_an_event_that_ends_during_an_update_gives_the_next_one(monkeypatch) -> None:
    """Home Assistant reads the event again for its alarms. An old one gets none."""
    la = ZoneInfo("America/Los_Angeles")
    clock = [datetime(2026, 6, 13, 8, 59, tzinfo=la)]
    monkeypatch.setattr(cal.dt_util, "now", lambda: clock[0])
    tasks = {
        str(hour): {
            "id": str(hour),
            "name": str(hour),
            "recurrence_type": "floating",
            "next_due": datetime(2026, 6, 13, hour, tzinfo=la).isoformat(),
        }
        for hour in (8, 12)
    }
    entity = _entity(tasks)
    with entity.coordinator.memo.during_pass():
        assert entity.event.summary == "8"
        clock[0] += timedelta(minutes=2)
        assert entity.event.summary == "12"
