"""Calendar entity for Home Keeper.

Surfaces upcoming task occurrences as calendar events so users can see "what's due
when" on HA's built-in Calendar card. Floating tasks contribute a single event at
their current ``next_due``; fixed tasks are expanded across the requested range by
the recurrence engine. A fixed task's ``next_due`` replaces the schedule dates before
it, and a moved date shows on its new date. The calendar is read-only.
"""

from __future__ import annotations

import copy
from datetime import datetime, timedelta

from homeassistant.components.calendar import CalendarEntity, CalendarEvent
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from . import recurrence
from .const import DOMAIN, REC_FIXED, REC_SENSOR, REC_TRIGGERED
from .coordinator import HomeKeeperCoordinator
from .service_device import service_device_info

# Default duration shown for each task occurrence on the calendar.
EVENT_DURATION = timedelta(hours=1)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the Home Keeper calendar."""
    coordinator: HomeKeeperCoordinator = entry.runtime_data
    async_add_entities([HomeKeeperCalendarEntity(coordinator)])


def _event_for(task: dict, start: datetime) -> CalendarEvent:
    return CalendarEvent(
        summary=task["name"],
        start=start,
        end=start + EVENT_DURATION,
        uid=f"{task['id']}_{start.isoformat()}",
        description=task.get("notes") or None,
    )


def _due_ahead(
    task: dict, now: datetime | None = None
) -> tuple[datetime, datetime] | None:
    """``(next_due, now)`` while a fixed task's next event has not ended, else ``None``.

    ``next_due`` is what every other surface shows. A completion before the time of
    day, a skip, a snooze and a due-today all move it off the next schedule date, so
    the calendar follows it (B11-2). A ``next_due`` in the past is an overdue date,
    and the schedule shows from now on. The clock is read only when there is a
    ``next_due`` to judge, so a plain schedule never depends on it.
    """
    due = recurrence.stored_moment(task.get("next_due"))
    if due is None:
        return None
    now = now or dt_util.now()
    if due + EVENT_DURATION <= now:
        return None
    return due, now


def _off_schedule(task: dict, due: datetime) -> bool:
    """Whether *due* is a snoozed or due-today date, not a date of the schedule."""
    # ``next_due`` comes off storage with a bare offset; judge it in Home Assistant's
    # zone, or a summer anchor makes every winter date look like a snooze.
    return not recurrence.is_task_occurrence(
        task, due, tz=dt_util.get_default_time_zone()
    )


def _fixed_events(
    task: dict, start_date: datetime, end_date: datetime
) -> list[CalendarEvent]:
    """The events of a fixed task in ``[start_date, end_date)``.

    Moves are applied by the engine. The schedule dates from now up to ``next_due``
    are done, skipped or deferred, so they are left out. A ``next_due`` that is off
    the schedule (a snooze or a due-today) shows as its own event.
    """
    season = task.get("active_season")
    ahead = _due_ahead(task)
    events: list[CalendarEvent] = []
    # The expansion starts 1 event length early, to get a date that is in progress at
    # the window start. A date that ends exactly at the window start is not in the
    # window (B11-7).
    for occ in recurrence.expand_task_occurrences(
        task, start_date - EVENT_DURATION, end_date
    ):
        if occ + EVENT_DURATION <= start_date:
            continue
        if season and not recurrence.in_season(occ, season):
            continue
        if ahead is not None and ahead[1] - EVENT_DURATION <= occ < ahead[0]:
            continue
        events.append(_event_for(task, occ))
    if ahead is not None:
        due = ahead[0]
        if (
            due < end_date
            and due + EVENT_DURATION > start_date
            and _off_schedule(task, due)
        ):
            events.append(_event_for(task, due))
    return events


class HomeKeeperCalendarEntity(
    CoordinatorEntity[HomeKeeperCoordinator], CalendarEntity
):
    """Calendar of upcoming maintenance/chore occurrences."""

    # The entity is on the "Home Keeper" service device, so the translated name
    # composes to "Home Keeper Upcoming tasks" and the entity_id is
    # calendar.home_keeper_upcoming_tasks (X13-4).
    _attr_has_entity_name = True
    _attr_translation_key = "upcoming_tasks"
    _attr_icon = "mdi:calendar-clock"

    def __init__(self, coordinator: HomeKeeperCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{DOMAIN}_calendar"
        self._attr_device_info = service_device_info()

    @property
    def event(self) -> CalendarEvent | None:
        """Return the next upcoming event across all tasks.

        Computed directly (one occurrence per task) rather than by expanding a
        large window, so a daily fixed task doesn't generate hundreds of events
        just to find the soonest one. Only the start of each task is compared, and
        1 event is built for the soonest. Home Assistant reads this property 3 times
        for each state write, so an update of the coordinator shares the answer.
        """
        event = self.coordinator.memo.once("calendar_event", self._soonest_event)
        if event is not None and event.end_datetime_local <= dt_util.now():
            # It ended during the update. Home Assistant sets its alarms from this read.
            return self._soonest_event()
        return event

    def _soonest_event(self) -> CalendarEvent | None:
        now = dt_util.now()
        best: tuple[dict, datetime] | None = None
        for task in self.coordinator.data.values():
            if not task.get("enabled", True):
                continue
            start = self._next_start(task, now)
            if start is None:
                continue
            if best is None or start < best[1]:
                best = (task, start)
        return None if best is None else _event_for(*best)

    def _next_start(self, task: dict, now: datetime) -> datetime | None:
        """Start of the soonest upcoming event of a single task, or None."""
        # Triggered (condition-driven) and sensor-based tasks have no schedule to
        # project — they are "due now" while armed and invisible otherwise — so they
        # never belong on a forward-looking calendar.
        if task.get("recurrence_type") in (REC_TRIGGERED, REC_SENSOR):
            return None
        if task.get("recurrence_type") == REC_FIXED:
            if recurrence.stored_moment(task["anchor"]) is None:
                return None
            if (ahead := _due_ahead(task, now)) is not None:
                return ahead[0]
            return self._next_fixed_start(task, now)
        due_iso = task.get("next_due")
        due = recurrence.stored_moment(due_iso)
        # Only treat a floating task as "upcoming" while its event hasn't ended.
        if due and due + EVENT_DURATION > now:
            return due
        return None

    @staticmethod
    def _next_fixed_start(task: dict, now: datetime) -> datetime | None:
        season = task.get("active_season")
        after = now - EVENT_DURATION
        try:
            if season:
                # The first occurrence inside the season. ``clamp_season`` uses the
                # same walk, so the calendar and ``next_due`` agree (B07-9). A
                # schedule that can never land in one (every 12 months from January,
                # with a March season) exhausts the bound and leaves the task off the
                # calendar rather than inventing an out-of-season date for it — it is
                # still in the panel and on the to-do list, which is where an
                # impossible pairing gets noticed and corrected.
                return recurrence.next_in_season_occurrence(task, season, after=after)
            return recurrence.next_task_occurrence(task, after=after)
        except ValueError:
            return None

    async def async_get_events(
        self, hass: HomeAssistant, start_date: datetime, end_date: datetime
    ) -> list[CalendarEvent]:
        # A wide range of a home with many tasks takes seconds of CPU. Run it in an
        # executor, so the event loop keeps serving. The worker reads a snapshot made
        # here in the loop. It is a deep copy, because the store edits log entries and
        # lists in place. Nothing in the work writes, and ``recurrence`` and ``dt_util``
        # keep no shared mutable state.
        snapshot = [copy.deepcopy(task) for task in self.coordinator.data.values()]
        return await hass.async_add_executor_job(
            self._collect_from, snapshot, start_date, end_date
        )

    def _collect_events(
        self, start_date: datetime, end_date: datetime
    ) -> list[CalendarEvent]:
        # Reads the live task dicts, so call it on the event loop only.
        return self._collect_from(
            list(self.coordinator.data.values()), start_date, end_date
        )

    @staticmethod
    def _collect_from(
        tasks: list[dict], start_date: datetime, end_date: datetime
    ) -> list[CalendarEvent]:
        events: list[CalendarEvent] = []
        for task in tasks:
            if not task.get("enabled", True):
                continue
            if task.get("recurrence_type") in (REC_TRIGGERED, REC_SENSOR):
                continue  # no schedule to expand (see _next_event)
            if task.get("recurrence_type") == REC_FIXED:
                if recurrence.stored_moment(task["anchor"]) is None:
                    continue
                try:
                    events += _fixed_events(task, start_date, end_date)
                except ValueError:
                    continue
            else:
                due_iso = task.get("next_due")
                due = recurrence.stored_moment(due_iso)
                # Include a floating occurrence whose event overlaps the window
                # start, not only one that starts within it.
                if due and due < end_date and due + EVENT_DURATION > start_date:
                    events.append(_event_for(task, due))
        return sorted(events, key=lambda e: e.start_datetime_local)
