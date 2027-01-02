"""Recurrence engine for Home Keeper.

These are deliberately *pure* functions: they take and return timezone-aware
``datetime`` objects and plain task dicts, and import nothing from Home Assistant.
That keeps the product's core logic trivially unit-testable in isolation (the
caller is responsible for passing an aware ``now`` from ``homeassistant.util.dt``).

The task has 6 recurrence types (``const.RECURRENCE_TYPES``). The 2 clock-based ones
are below; ``docs/design/recurrence.md`` covers all 6.

* **floating** — the next due date is measured from the last completion:
  ``next_due = last_completed + interval·unit``. A task that has *never* been
  completed has no clock to measure from, so it is due immediately (``now``) rather
  than a full interval into the future — a brand-new chore you haven't done yet is
  due now, not "in N days". Completing the task (or seeding an initial completion at
  creation) starts the clock. A missed task simply stays overdue; the due date does
  not march forward on its own.

* **fixed** — the next due date follows a calendar schedule: an RFC 5545 RRULE
  (``rrule``, e.g. ``FREQ=WEEKLY;BYDAY=TU,FR``) anchored at a fixed datetime, plus
  any single dates the user moved (``moved_occurrences``). Completing an occurrence
  records history but the schedule advances independently of when the task was
  actually completed.
"""

from __future__ import annotations

import calendar as _calendar
import functools
from collections.abc import Callable, Iterable
from datetime import UTC, datetime, time, timedelta, tzinfo

from dateutil import rrule as _dateutil_rrule

from . import due_cause
from .const import (
    FREQ_DAILY,
    FREQ_MONTHLY,
    FREQ_WEEKLY,
    FREQ_YEARLY,
    MAX_COMPLETION_HISTORY,
    MAX_EXPAND_ITERATIONS,
    MAX_INTERVAL,
    MAX_MOVED_OCCURRENCES,
    MAX_RULE_LENGTH,
    MAX_SEASON_STEPS,
    REC_FIXED,
    REC_FLOATING,
    REC_ONE_OFF,
    REC_SENSOR,
    REC_TRIGGERED,
    REC_USE,
    RULE_FORBIDDEN_PARTS,
    RULE_FREQS,
    UNIT_DAYS,
    UNIT_MONTHS,
    UNIT_WEEKS,
)

PRIOR_DUE = "prior_due"
"""Log entry key: the ``next_due`` of the task before that completion or skip.

Store bookkeeping like ``meter_start``, not metadata. :func:`remove_completion` puts
it back when the completion is undone. On a skip of a fixed task it names the skipped
date (:func:`_on_skipped_date`). ``None`` on a completion of a fixed task
says that it used up no date. It does not travel in an export, because ``next_due`` does
not travel either, and an import keeps the one of a stored entry.
"""

PRUNED_MOVES = "pruned_moves"
"""Completion entry key: the ``moved_occurrences`` rows that the completion pruned.

Store bookkeeping like :data:`PRIOR_DUE`. :func:`remove_completion` puts the rows back,
so a ``prior_due`` that was a moved date is again backed by its move record.
"""

DEFERRED_FROM = "deferred_from"
"""Task key: the grid occurrence that a snooze or a due-today moved on a fixed task.

:func:`defer` writes it. :func:`_advance_fixed_schedule` reads it only while
``next_due`` is off the grid, so a value that stays after the schedule moves on has
no effect.
"""


def add_months(dt: datetime, months: int) -> datetime:
    """Return *dt* shifted by *months*, clamping the day to the month's length.

    e.g. ``add_months(Jan 31, 1) -> Feb 28`` (or Feb 29 in a leap year). The
    time-of-day and tzinfo are preserved.
    """
    if months == 0:
        return dt
    # Convert to a zero-based month index for clean arithmetic. Python's floor
    # division and non-negative modulo make this correct for negative months too
    # (e.g. Jan + (-2) months -> month_index -2 -> year-1, month 11 = November),
    # though in practice this integration only ever advances by positive months.
    month_index = dt.month - 1 + months
    year = dt.year + month_index // 12
    month = month_index % 12 + 1
    last_day = _calendar.monthrange(year, month)[1]
    day = min(dt.day, last_day)
    return dt.replace(year=year, month=month, day=day)


def add_interval(dt: datetime, interval: int, unit: str) -> datetime:
    """Return *dt* advanced by ``interval`` of ``unit`` (days/weeks/months)."""
    if interval < 1:
        raise ValueError(f"interval must be >= 1, got {interval}")
    if unit == UNIT_DAYS:
        return dt + timedelta(days=interval)
    if unit == UNIT_WEEKS:
        return dt + timedelta(weeks=interval)
    if unit == UNIT_MONTHS:
        return add_months(dt, interval)
    raise ValueError(f"unknown unit: {unit!r}")


def _parse_mmdd(mmdd: str) -> tuple[int, int]:
    """Parse ``"MM-DD"`` to ``(month, day)``."""
    parts = mmdd.split("-")
    return int(parts[0]), int(parts[1])


def _normalize_season(season: dict | list) -> list[dict]:
    """Coerce *season* to a list of ``{"start": ..., "end": ...}`` windows."""
    if isinstance(season, dict):
        return [season]
    return list(season)


def in_season(dt_val: datetime, season: dict | list) -> bool:
    """True when *dt_val*'s month-day falls inside any active-season window.

    Non-wrapping (e.g. Apr-Sep): ``start <= md <= end``.
    Wrapping (e.g. Nov-Mar): ``md >= start or md <= end``.
    """
    md = (dt_val.month, dt_val.day)
    for window in _normalize_season(season):
        s_m, s_d = _parse_mmdd(window["start"])
        e_m, e_d = _parse_mmdd(window["end"])
        start = (s_m, s_d)
        end = (e_m, e_d)
        if start <= end:
            if start <= md <= end:
                return True
        elif md >= start or md <= end:
            return True
    return False


def _next_season_start(dt_val: datetime, season: dict | list) -> datetime:
    """Earliest datetime at any window's start on or after *dt_val*.

    Clamps the day via ``calendar.monthrange`` so a season start like ``"01-31"``
    landing in February becomes Feb 28/29.
    """
    candidates: list[datetime] = []
    for window in _normalize_season(season):
        s_m, s_d = _parse_mmdd(window["start"])
        year = dt_val.year
        last_day = _calendar.monthrange(year, s_m)[1]
        day = min(s_d, last_day)
        candidate = dt_val.replace(
            month=s_m, day=day, hour=0, minute=0, second=0, microsecond=0
        )
        if candidate < dt_val:
            year += 1
            last_day = _calendar.monthrange(year, s_m)[1]
            day = min(s_d, last_day)
            candidate = dt_val.replace(
                year=year,
                month=s_m,
                day=day,
                hour=0,
                minute=0,
                second=0,
                microsecond=0,
            )
        candidates.append(candidate)
    return min(candidates)


def clamp_season(next_due: datetime, task: dict) -> datetime:
    """Push *next_due* to the next season start if it falls outside the season.

    For fixed tasks the result stays grid-aligned: the first fixed occurrence
    on or after the season start is returned instead of the bare start date.
    """
    season = task.get("active_season")
    if not season:
        return next_due
    if in_season(next_due, season):
        return next_due
    season_start = _next_season_start(next_due, season)
    rec_type = task.get("recurrence_type", REC_FLOATING)
    if rec_type == REC_FIXED:
        after = season_start - timedelta(seconds=1)
        # The first occurrence after the season start can fall after the season end
        # too, for a sparse schedule and a short season. Walk on to the first one in
        # season, the same walk as the calendar (B07-9). A schedule that never meets
        # the season keeps the first occurrence after the season start.
        found = next_in_season_occurrence(task, season, after=after)
        if found is not None:
            return found
        return next_task_occurrence(task, after=after)
    return season_start


def next_in_season_occurrence(
    task: dict, season: dict | list, *, after: datetime
) -> datetime | None:
    """First occurrence of a fixed *task* after *after* that is inside *season*.

    A date outside the season moves the walk to 1 second before the next season
    start, so each step passes at least 1 season start. The walk stops after
    ``MAX_SEASON_STEPS`` steps, or at a date more than 1 :func:`_horizon` after
    *after*. ``None`` means that the schedule does not meet the season inside that
    bound, for example every 12 months from January with a March season.
    ``clamp_season``, the calendar and ``models.normalize_fields`` use this walk, so
    ``next_due``, the calendar and the validation agree.
    """
    try:
        limit: datetime | None = after + _horizon(task_rule(task))
    except OverflowError:
        limit = None
    probe = after
    for _ in range(MAX_SEASON_STEPS):
        occ = next_task_occurrence(task, after=probe)
        if limit is not None and occ > limit:
            return None
        if in_season(occ, season):
            return occ
        # No date between *occ* and the next season start is in the season. The
        # ``max`` moves the walk on when the start is *occ* itself: a February 29
        # start is February 28 in a year with no leap day.
        probe = max(occ, _next_season_start(occ, season) - timedelta(seconds=1))
    return None


def compute_floating_next_due(
    last_completed: datetime | None,
    interval: int,
    unit: str,
    *,
    now: datetime,
) -> datetime:
    """Next due date for a floating task, measured from the last completion.

    A task that has never been completed (``last_completed is None``) is due
    immediately (``now``): there is no completion to measure an interval from, and a
    chore you have not yet done should read as due now rather than a full interval
    into the future. Seeding an initial completion opts into the measured behaviour.
    """
    if last_completed is None:
        return now
    return add_interval(last_completed, interval, unit)


def snap_to_due_time(
    value: datetime, due_time: time | None, *, round_up: bool = False
) -> datetime:
    """Return *value* moved to *due_time* on its local date (the set due time, #438).

    *due_time* ``None`` means the ``completion`` mode: *value* is returned as it is.
    The caller passes *value* in Home Assistant's zone. ``datetime.combine`` keeps the
    wall time across a daylight-saving change.

    * ``round_up=False`` keeps the date. A completion and a skip use it: 22:42 plus
      90 days becomes the set time on that date.
    * ``round_up=True`` gives the first set time at or after *value*. A snooze uses it,
      so a snooze never makes a task due earlier than the length the user chose.
    """
    if due_time is None:
        return value
    snapped = datetime.combine(value.date(), due_time, tzinfo=value.tzinfo)
    if round_up and snapped < value:
        snapped = datetime.combine(
            value.date() + timedelta(days=1), due_time, tzinfo=value.tzinfo
        )
    return snapped


def floating_due(base: datetime, task: dict, *, due_time: time | None) -> datetime:
    """*base* plus the task's interval, clamped to its season, then snapped.

    The 1 rule for a floating due date that a completion or a skip sets. The snap
    comes after the season clamp. A season starts at local midnight, so the snap
    keeps the date inside the season.
    """
    return snap_to_due_time(
        clamp_season(add_interval(base, int(task["interval"]), task["unit"]), task),
        due_time,
    )


def _regrid(anchor: datetime, probe: datetime) -> datetime:
    """*anchor* re-homed into *probe*'s timezone, so stepping keeps local wall time.

    A schedule promises a wall clock: "every day at 10:00" means 10:00 on the kitchen
    clock, on both sides of a daylight-saving transition. :func:`_step` delivers that
    — but only while the anchor carries a real zone, because ``dt + timedelta`` holds
    the *tzinfo it is given*. A fixed UTC offset is a tzinfo too, and holding one of
    those across a transition is what makes a 10:00 task read 09:00 every autumn.

    Storage is what strips the zone. An ISO string carries an offset and not a zone
    identity, so ``ZoneInfo("America/Los_Angeles")`` is written as ``-07:00`` and
    reloads as ``timezone(timedelta(hours=-7))``. Every anchor therefore comes back
    from the store offset-only, no matter how it was written — which is why writing it
    differently cannot fix this and re-homing on the way in has to.

    *probe* is the caller's clock (``after`` here, ``start`` in
    :func:`expand_fixed_occurrences`), which in this integration is always derived
    from ``dt_util.now()`` and so carries Home Assistant's configured zone. Re-homing
    keeps the instant and swaps the tzinfo, so an anchor stored as ``17:00+00:00``,
    ``10:00-07:00`` or naive-turned-``10:00-07:00`` all resolve to the same 10:00
    local and all hold it through the transition.
    """
    return anchor.astimezone(probe.tzinfo)


# ── Fixed schedules: an RRULE anchored at a datetime ─────────────────────────
#
# A fixed task stores an RFC 5545 RRULE body (``FREQ=WEEKLY;BYDAY=TU,FR``) and an
# ``anchor``. The anchor is the rule's DTSTART: it gives the time of day and the
# earliest date. ``dateutil.rrule`` expands the rule. Home Keeper adds 3 things on top:
#
# * **Wall time.** The rule is expanded on *naive local* times and each result is
#   given the caller's zone, so "every Tuesday at 07:00" stays at 07:00 on both sides
#   of a daylight-saving change (see :func:`_regrid`).
# * **Month end.** A plain ``FREQ=MONTHLY`` anchored on the 31st means "the 31st, or
#   the last day of a shorter month". RFC 5545 skips the months that have no 31st, and
#   nobody who asks for "monthly" wants that. See :func:`effective_rule`.
# * **Moves.** ``moved_occurrences`` moves single dates of the schedule and leaves the
#   rest alone. See :func:`task_moves` and :func:`move_occurrence`.

_WEEKDAYS = ("MO", "TU", "WE", "TH", "FR", "SA", "SU")
# The BY-parts that choose *which days* a rule lands on. When a rule names none of
# them, dateutil takes the day from DTSTART; :func:`effective_rule` makes that choice
# explicit so the start can be moved forward without changing the answer.
_DAY_PARTS = ("BYDAY", "BYMONTHDAY", "BYYEARDAY", "BYWEEKNO")
# How far past a probe the expansion looks before it gives up. A rule is validated to
# have an occurrence within this window of its anchor, so for a valid rule this never
# drops a real date; it only bounds a rule whose next date is centuries away.
_HORIZON = timedelta(days=366 * 20)
_FORBIDDEN_PARTS = frozenset(RULE_FORBIDDEN_PARTS)
# The length of one rule period, in days, rounded up. A rule with a long INTERVAL
# (every 30 years) needs a horizon longer than 20 years to reach its next date.
_PERIOD_DAYS = {FREQ_DAILY: 1, FREQ_WEEKLY: 7, FREQ_MONTHLY: 31, FREQ_YEARLY: 366}


def _horizon(rule: str) -> timedelta:
    """How far past a probe to look: 20 years, or 2 whole periods if that is longer."""
    parts = rule_parts(rule)
    period = _PERIOD_DAYS.get(parts.get("FREQ", ""), 366)
    interval = int(parts.get("INTERVAL", "1"))
    return max(_HORIZON, timedelta(days=period * interval * 2))


class RuleError(ValueError):
    """A fixed-schedule RRULE that Home Keeper cannot store.

    ``reason`` is a short stable key (``syntax``, ``freq``, ``forbidden``, ``empty``,
    ``length``) so the HA layer can pick a translated message.
    """

    def __init__(self, reason: str, detail: str = "") -> None:
        super().__init__(f"invalid rule ({reason}): {detail}" if detail else reason)
        self.reason = reason
        self.detail = detail


def rule_parts(rule: str) -> dict[str, str]:
    """Split an RRULE body into ``{PART: value}``, upper-cased.

    Only the shape is checked here: ``KEY=VALUE`` pairs split by ``;``. Whether the
    values mean anything is :func:`normalize_rule`'s job.
    """
    parts: dict[str, str] = {}
    for chunk in rule.split(";"):
        chunk = chunk.strip()
        if not chunk:
            continue
        key, sep, value = chunk.partition("=")
        if not sep or not key.strip() or not value.strip():
            raise RuleError("syntax", chunk)
        parts[key.strip().upper()] = value.strip().upper()
    return parts


def _join_parts(parts: dict[str, str]) -> str:
    """The inverse of :func:`rule_parts`, with FREQ first as RFC 5545 writes it."""
    ordered = [f"FREQ={parts['FREQ']}"] if "FREQ" in parts else []
    ordered += [f"{k}={v}" for k, v in parts.items() if k != "FREQ"]
    return ";".join(ordered)


def normalize_rule(rule: object) -> str:
    """Validate a user-supplied RRULE body and return its canonical text.

    Accepts an optional ``RRULE:`` prefix (a rule copied from another calendar has
    one), strips blanks and upper-cases. Refuses a rule that:

    * does not parse (``syntax``), or has no FREQ or a sub-daily one (``freq``);
    * carries COUNT, UNTIL, DTSTART or a sub-daily BY-part (``forbidden``);
    * has no occurrence within 20 years of any start (``empty``) — for example the
      30th of February. This is what lets every later expansion stop at a horizon.
    """
    if not isinstance(rule, str):
        raise RuleError("syntax", repr(rule))
    text = rule.strip()
    if text.upper().startswith("RRULE:"):
        text = text[len("RRULE:") :]
    if len(text) > MAX_RULE_LENGTH:
        raise RuleError("length", str(len(text)))
    if not text:
        raise RuleError("syntax", "")
    parts = rule_parts(text)
    freq = parts.get("FREQ")
    if freq not in RULE_FREQS:
        raise RuleError("freq", str(freq))
    forbidden = sorted(_FORBIDDEN_PARTS.intersection(parts))
    if forbidden:
        raise RuleError("forbidden", ",".join(forbidden))
    interval = parts.get("INTERVAL", "1")
    if not interval.isdigit() or not 1 <= int(interval) <= MAX_INTERVAL:
        raise RuleError("syntax", f"INTERVAL={interval}")
    canonical = _join_parts(parts)
    problem = _probe_rule(canonical)
    if problem is not None:
        raise RuleError(*problem)
    return canonical


@functools.lru_cache(maxsize=512)
def _probe_rule(canonical: str) -> tuple[str, str] | None:
    """The ``(reason, detail)`` that refuses *canonical*, or ``None`` if it has a date.

    The probe walks up to 20 years, which takes seconds for a daily rule with no
    date. The answer depends only on the text, so it is kept for each text, and
    :func:`warm_rule` can run it in an executor before the event loop asks.
    """
    # A fixed probe start. A rule that yields nothing in 20 years from here yields
    # nothing from any start: every part is periodic within a 400-year Gregorian cycle
    # except the leap day, and a leap day comes round every 4 or 8 years.
    probe = datetime(2000, 1, 1)
    try:
        expanded = _rrulestr(effective_rule(canonical, probe), dtstart=probe).replace(
            until=probe + _HORIZON
        )
        first = expanded.after(probe, inc=True)
    except (ValueError, TypeError, KeyError, OverflowError) as err:
        return ("syntax", str(err))
    if first is None:
        return ("empty", canonical)
    return None


def warm_rule(rule: object) -> None:
    """Run the probe of *rule*, so that :func:`normalize_rule` then reads the result.

    For an executor thread: the store calls it before it builds a task on the event
    loop. A rule that :func:`normalize_rule` refuses is refused again on the loop.
    """
    try:
        normalize_rule(rule)
    except RuleError:
        return


def legacy_rule(freq: str, interval: int) -> str:
    """The RRULE a legacy ``freq``/``interval`` pair means.

    Month-end handling is not written into the text: :func:`effective_rule` applies it
    to any plain monthly rule, so a migrated task and one made in the new form read the
    same, and the day buttons can show both.
    """
    if freq not in (FREQ_DAILY, FREQ_WEEKLY, FREQ_MONTHLY):
        raise RuleError("freq", str(freq))
    if interval < 1:
        raise RuleError("syntax", f"INTERVAL={interval}")
    return f"FREQ={freq};INTERVAL={int(interval)}"


def task_rule(task: dict) -> str:
    """The RRULE of a fixed *task*.

    A stored task always has ``rrule`` once the store has loaded. A dict built by hand
    (a test, an import of an old export) may still carry the legacy pair, so fall back
    to it rather than fail.
    """
    rule = task.get("rrule")
    if rule:
        return str(rule)
    return legacy_rule(task["freq"], int(task.get("interval") or 1))


def effective_rule(rule: str, start: datetime) -> str:
    """*rule* with every choice dateutil would take from DTSTART written out.

    dateutil fills an absent BYDAY / BYMONTHDAY / BYMONTH from the start date. That is
    fine until the start moves, and :func:`_fast_forward_start` moves it, so the
    choices are fixed here from the *real* anchor first.

    It is also where month end is decided. A plain monthly rule on the 29th, 30th or
    31st becomes "that day, or the last day of a shorter month"
    (``BYMONTHDAY=28,...,D;BYSETPOS=-1`` picks the latest of those days the month has).
    A plain yearly rule on February 29 becomes "February 29, or February 28".
    """
    parts = rule_parts(rule)
    freq = parts["FREQ"]
    if any(p in parts for p in _DAY_PARTS):
        return _join_parts(parts)
    if freq == FREQ_WEEKLY:
        parts["BYDAY"] = _WEEKDAYS[start.weekday()]
    elif freq == FREQ_MONTHLY:
        if start.day > 28 and "BYSETPOS" not in parts:
            parts["BYMONTHDAY"] = ",".join(str(d) for d in range(28, start.day + 1))
            parts["BYSETPOS"] = "-1"
        else:
            parts["BYMONTHDAY"] = str(start.day)
    elif freq == FREQ_YEARLY:
        parts.setdefault("BYMONTH", str(start.month))
        if (start.month, start.day) == (2, 29) and "BYSETPOS" not in parts:
            parts["BYMONTHDAY"] = "28,29"
            parts["BYSETPOS"] = "-1"
        else:
            parts["BYMONTHDAY"] = str(start.day)
    return _join_parts(parts)


def _rrulestr(text: str, *, dtstart: datetime) -> _dateutil_rrule.rrule:
    """Parse an RRULE body. A body never yields a set, so narrow the type."""
    parsed = _dateutil_rrule.rrulestr(text, dtstart=dtstart)
    assert isinstance(parsed, _dateutil_rrule.rrule)
    return parsed


def _fast_forward_start(
    start: datetime, freq: str, interval: int, target: datetime
) -> datetime:
    """A start whole periods after *start* and at or before *target*.

    dateutil walks from DTSTART, so a daily task anchored in 2019 would take thousands
    of steps on every call. Moving the start by a whole number of rule periods keeps
    every later occurrence the same, because :func:`effective_rule` has already fixed
    the days that the start used to decide. One period of margin is kept, so the moved
    start is always on the safe side of *target*.

    Daily and weekly periods are exact on naive wall times. A month or year period moves
    to the first day of its month, which is still inside the same rule period.
    """
    if target <= start:
        return start
    if freq == FREQ_DAILY:
        steps = max(0, (target - start).days // interval - 1)
        return start + timedelta(days=steps * interval)
    if freq == FREQ_WEEKLY:
        steps = max(0, (target - start).days // (7 * interval) - 1)
        return start + timedelta(weeks=steps * interval)
    if freq == FREQ_MONTHLY:
        months = (target.year - start.year) * 12 + (target.month - start.month)
        steps = max(0, months // interval - 1)
        if steps == 0:
            return start
        index = start.month - 1 + steps * interval
        return start.replace(year=start.year + index // 12, month=index % 12 + 1, day=1)
    # YEARLY
    steps = max(0, (target.year - start.year) // interval - 1)
    if steps == 0:
        return start
    return start.replace(year=start.year + steps * interval, month=1, day=1)


def _localize(naive: datetime, tz: tzinfo | None) -> datetime:
    """Give a naive local wall time the probe's zone, keeping the wall time."""
    return naive.replace(tzinfo=tz)


def _expansion(
    anchor: datetime, rule: str, probe: datetime, until: datetime | None
) -> tuple[_dateutil_rrule.rrule, tzinfo | None]:
    """The dateutil rule for *anchor*/*rule*, started near *probe*, ending at *until*.

    Returns the rule and the zone its naive results belong to. With no *until*, the
    rule ends one :func:`_horizon` after *probe*, clamped to the last representable
    year so a far horizon cannot overflow.
    """
    tz = probe.tzinfo
    start = _regrid(anchor, probe).replace(tzinfo=None)
    effective = effective_rule(rule, start)
    parts = rule_parts(effective)
    naive_probe = probe.astimezone(tz).replace(tzinfo=None)
    moved = _fast_forward_start(
        start, parts["FREQ"], int(parts.get("INTERVAL", "1")), naive_probe
    )
    if until is None:
        try:
            # From the later of probe and start, so an anchor years ahead still has
            # its first date inside the window.
            naive_until = max(naive_probe, start) + _horizon(effective)
        except OverflowError:
            naive_until = datetime(9999, 12, 31)
    else:
        naive_until = until.astimezone(tz).replace(tzinfo=None)
    expanded = _rrulestr(effective, dtstart=moved).replace(until=naive_until)
    return expanded, tz


def _instant(value: datetime) -> float:
    """A key that compares datetimes by instant, whatever their tzinfo."""
    return value.timestamp()


def _parse_move(move: object) -> tuple[datetime, datetime] | None:
    """One ``moved_occurrences`` row as ``(from, to)``, or ``None`` when it is bad."""
    if not isinstance(move, dict):
        return None
    try:
        src = datetime.fromisoformat(move["from"])
        dst = datetime.fromisoformat(move["to"])
    except (KeyError, TypeError, ValueError):
        return None
    if src.tzinfo is None or dst.tzinfo is None:
        return None
    return src, dst


def _parsed_moves(moves: Iterable[dict] | None) -> list[tuple[datetime, datetime]]:
    """``moved_occurrences`` as ``(from, to)`` datetimes. Bad rows are ignored."""
    return [pair for pair in map(_parse_move, moves or ()) if pair is not None]


def next_fixed_occurrence(
    anchor: datetime,
    rule: str,
    *,
    after: datetime,
    moves: Iterable[dict] | None = None,
) -> datetime:
    """Smallest occurrence strictly greater than *after* for a fixed schedule.

    Occurrences come from *rule* anchored at *anchor*, read at the anchor's
    time-of-day **in *after*'s timezone** (see :func:`_regrid`). *moves* takes the
    ``from`` dates off the schedule and puts the ``to`` dates on it.

    Raises ``ValueError`` when the rule has no occurrence within 20 years of *after*,
    which :func:`normalize_rule` makes unreachable for a stored rule.
    """
    parsed = _parsed_moves(moves)
    moved_from = {_instant(src) for src, _ in parsed}
    expanded, tz = _expansion(anchor, rule, after, None)
    probe = after.astimezone(tz).replace(tzinfo=None)
    candidate: datetime | None = None
    # A moved-away date is skipped, so look past at most that many rule dates. One
    # more step covers the repeated hour in autumn: a naive wall time after *probe*
    # can still be an instant before *after*.
    for _ in range(len(moved_from) + 2):
        found = expanded.after(probe)
        if found is None:
            break
        local = _localize(found, tz)
        if _instant(local) not in moved_from and _instant(local) > _instant(after):
            candidate = local
            break
        probe = found
    targets = [dst.astimezone(tz) for _, dst in parsed if dst > after]
    options = [c for c in (candidate, *targets) if c is not None]
    if not options:
        raise ValueError(
            f"fixed schedule has no occurrence after {after.isoformat()}: {rule}"
        )
    return min(options, key=_instant)


def expand_fixed_occurrences(
    anchor: datetime,
    rule: str,
    start: datetime,
    end: datetime,
    *,
    moves: Iterable[dict] | None = None,
) -> list[datetime]:
    """All fixed occurrences within the half-open range ``[start, end)``, in order.

    Occurrences read at the anchor's time-of-day in *start*'s timezone, the same rule
    :func:`next_fixed_occurrence` follows (see :func:`_regrid`). *moves* applies the
    same way. Capped at ``MAX_EXPAND_ITERATIONS`` results.
    """
    if start >= end:
        return []
    parsed = _parsed_moves(moves)
    moved_from = {_instant(src) for src, _ in parsed}
    expanded, tz = _expansion(anchor, rule, start, end)
    naive_start = start.astimezone(tz).replace(tzinfo=None)
    occurrences: list[datetime] = []
    for found in expanded.xafter(naive_start, count=MAX_EXPAND_ITERATIONS, inc=True):
        local = _localize(found, tz)
        if local >= end:
            break
        if local >= start and _instant(local) not in moved_from:
            occurrences.append(local)
    occurrences += [dst.astimezone(tz) for _, dst in parsed if start <= dst < end]
    # A move onto a date the rule already has is refused by ``move_occurrence``, but
    # an imported list is not checked that deeply. One date shows once, whatever put
    # it there twice.
    unique = {_instant(o): o for o in occurrences}
    return sorted(unique.values(), key=_instant)[:MAX_EXPAND_ITERATIONS]


# How far before a moment :func:`_on_schedule` asks the schedule. It must be more
# than a daylight-saving shift.
_OCCURRENCE_PROBE = timedelta(hours=3)


def _on_schedule(next_after: Callable[[datetime], datetime], moment: datetime) -> bool:
    """Whether *moment* is a date that *next_after* gives.

    The probe starts some hours before *moment*, not 1 microsecond before. The rule
    expands on wall time, and an occurrence in the hour that a spring-forward skips
    has the wall clock 02:30 but reads back from storage as 03:30 EDT. A probe at
    03:29 already passed it (B07-8). A moved date can be less than 3 hours from
    another date, so the walk goes on until it reaches *moment*. The dates are
    compared as instants, because 02:30 and 03:30 EDT are one instant here.
    """
    target = _instant(moment)
    try:
        found = next_after(moment - _OCCURRENCE_PROBE)
        while _instant(found) < target:
            found = next_after(found)
    except ValueError:
        return False
    return _instant(found) == target


def is_rule_occurrence(
    anchor: datetime, rule: str, moment: datetime, *, tz: tzinfo | None = None
) -> bool:
    """Whether *moment* is a date of the bare rule, with no moves applied.

    The rule is expanded in the probe's zone (see :func:`_regrid`), so *tz* must be
    Home Assistant's zone whenever *moment* came off a stored ISO string: such a
    string carries a bare offset, and an anchor from July read at a July offset in
    November lands an hour away from every November date.
    """
    if tz is not None:
        moment = moment.astimezone(tz)
    return _on_schedule(
        lambda after: next_fixed_occurrence(anchor, rule, after=after), moment
    )


def task_moves(task: dict) -> list[tuple[datetime, datetime]]:
    """A fixed *task*'s moves as ``(from, to)`` datetimes."""
    return _parsed_moves(task.get("moved_occurrences"))


def is_task_occurrence(
    task: dict, moment: datetime, *, tz: tzinfo | None = None
) -> bool:
    """Whether *moment* is a date of a fixed *task*'s schedule, moves included.

    A snooze or due-today puts ``next_due`` off the schedule; this is how the
    calendar and the engine tell the two apart. Pass Home Assistant's zone as *tz*
    for a *moment* read from storage (see :func:`is_rule_occurrence`).
    """
    anchor = _parse(task["anchor"])
    assert anchor is not None
    if tz is not None:
        moment = moment.astimezone(tz)
    return _is_occurrence(task, anchor, moment)


def next_task_occurrence(task: dict, *, after: datetime) -> datetime:
    """:func:`next_fixed_occurrence` for a fixed *task*, moves included."""
    anchor = _parse(task["anchor"])
    assert anchor is not None
    return next_fixed_occurrence(
        anchor, task_rule(task), after=after, moves=task.get("moved_occurrences")
    )


def expand_task_occurrences(
    task: dict, start: datetime, end: datetime
) -> list[datetime]:
    """:func:`expand_fixed_occurrences` for a fixed *task*, moves included."""
    anchor = _parse(task["anchor"])
    assert anchor is not None
    return expand_fixed_occurrences(
        anchor, task_rule(task), start, end, moves=task.get("moved_occurrences")
    )


def upcoming_occurrences(
    task: dict, *, now: datetime, count: int
) -> list[dict[str, str | None]]:
    """The next *count* dates of a fixed *task*, as ``{start, moved_from}`` rows.

    ``start`` is the date as the schedule now holds it; ``moved_from`` is the original
    date when that row is a move, else ``None``. The panel's Upcoming block and the
    card's "A later date" list read this, so both say exactly what the calendar says.
    With a season, each row is the next date in the season. The list stops when the
    season walk finds no date, as the calendar does.
    """
    moved_to = {
        _instant(dst): src for src, dst in _parsed_moves(task.get("moved_occurrences"))
    }
    season = task.get("active_season")
    rows: list[dict[str, str | None]] = []
    probe = now
    for _ in range(count * 4):
        if len(rows) >= count:
            break
        try:
            found = (
                next_in_season_occurrence(task, season, after=probe)
                if season
                else next_task_occurrence(task, after=probe)
            )
        except ValueError:
            break
        if found is None:
            break
        occ = found
        src = moved_to.get(_instant(occ))
        rows.append(
            {"start": occ.isoformat(), "moved_from": src.isoformat() if src else None}
        )
        probe = occ
    return rows


def move_occurrence(
    task: dict, occurrence: datetime, to: datetime, *, now: datetime
) -> tuple[dict, datetime, datetime | None]:
    """Move one date of *task*'s fixed schedule to *to*.

    Returns ``(task, original, previous_to)``: the mutated task, the date on the rule
    that moved, and where that date was before this call (``None`` when it had not
    moved).

    *occurrence* names the date on the **rule** (the original date). Moving a date that
    is already moved changes where it goes, so the badge keeps saying where it came
    from; moving it back to its own date removes the move. *occurrence* may also be
    the *current* date of a move, which is what a calendar shows and hands back.

    ``next_due`` is recomputed when the date the task is showing is the one that moved
    (or the new date comes before it). A snooze or due-today is off the schedule, so it
    is left alone.

    Raises ``ValueError`` when *occurrence* is not a date of the schedule, when *to* is
    in the past, or when *to* is already a date of the schedule.
    """
    if task.get("recurrence_type") != REC_FIXED:
        raise ValueError("only a fixed task has dates to move")
    anchor = _parse(task["anchor"])
    assert anchor is not None
    rule = task_rule(task)
    # Every instant here is judged in Home Assistant's zone (the zone of *now*). A
    # date handed in as an offset string — the panel, the card and the service all
    # send one — would otherwise be expanded at its own offset, which is an hour off
    # for half the year (see :func:`is_rule_occurrence`).
    zone = now.tzinfo
    occurrence = (
        occurrence.replace(tzinfo=zone) if occurrence.tzinfo is None else occurrence
    ).astimezone(zone)
    to = (to.replace(tzinfo=zone) if to.tzinfo is None else to).astimezone(zone)
    rows = [
        (dict(m), pair)
        for m in task.get("moved_occurrences") or []
        if (pair := _parse_move(m)) is not None
    ]
    # A calendar hands back the date it showed, which for a moved date is the ``to``.
    for _, (src, dst) in rows:
        if _instant(dst) == _instant(occurrence):
            occurrence = src.astimezone(zone)
            break
    previous_to = next(
        (
            dst.astimezone(zone)
            for _, (src, dst) in rows
            if _instant(src) == _instant(occurrence)
        ),
        None,
    )
    if not is_rule_occurrence(anchor, rule, occurrence):
        raise ValueError(f"{occurrence.isoformat()} is not a date of this schedule")
    others = [
        (m, pair) for m, pair in rows if _instant(pair[0]) != _instant(occurrence)
    ]
    keep = [m for m, _ in others]
    if _instant(to) == _instant(occurrence) and previous_to is not None and to <= now:
        # Putting a date back on its own day when that day has passed would take it
        # off every surface at once: it is behind now, and no longer moved ahead.
        raise ValueError("the original date has passed, so the move cannot be undone")
    if _instant(to) != _instant(occurrence):
        if to <= now:
            raise ValueError("a date can only move to a time in the future")
        taken = is_rule_occurrence(anchor, rule, to) or any(
            _instant(dst) == _instant(to) for _, (_, dst) in others
        )
        if taken:
            raise ValueError(f"{to.isoformat()} is already a date of this schedule")
        if len(keep) >= MAX_MOVED_OCCURRENCES:
            raise ValueError("too many moved dates on this task")
        keep.append({"from": occurrence.isoformat(), "to": to.isoformat()})
    shown = _parse(task.get("next_due"))
    if shown is not None:
        shown = shown.astimezone(zone)
    # Which date the task shows now, judged against the moves *before* this one.
    on_schedule = shown is not None and _is_occurrence(task, anchor, shown)
    task["moved_occurrences"] = keep
    # A snooze of the date that moved now stands for its new date, so a later
    # completion advances past the new date and the date does not come due twice.
    deferred = _parse(task.get("deferred_from"))
    if deferred is not None and _instant(deferred) in {
        _instant(occurrence),
        *([_instant(previous_to)] if previous_to is not None else []),
    }:
        task["deferred_from"] = to.isoformat()
    if shown is None:
        task["next_due"] = compute_next_due(task, now=now).isoformat()
    elif on_schedule and (
        _instant(shown) == _instant(occurrence)
        or any(
            _instant(shown) == _instant(dst)
            for _, (src, dst) in rows
            if _instant(src) == _instant(occurrence)
        )
        or (now < to < shown)
    ):
        # The shown date is the one that moved, or the new date comes first. A
        # snooze or due-today is not on the schedule, so it keeps its date. The dates
        # before the shown one are done or skipped, so they do not come back.
        new = min(to, next_task_occurrence(task, after=max(now, shown)))
        task["next_due"] = clamp_season(new, task).isoformat()
    return task, occurrence, previous_to


def prune_moves(task: dict, *, before: datetime) -> dict:
    """Drop the moves whose original and new dates are both before *before*.

    A move that is fully in the past changes nothing any more, and keeping it would let
    the list grow without end.
    """
    moves = task.get("moved_occurrences")
    if not moves:
        return task
    kept = []
    for move in moves:
        pair = _parse_move(move)
        if pair is not None and (pair[0] >= before or pair[1] >= before):
            kept.append(move)
    task["moved_occurrences"] = kept
    return task


#: The first instant that a task can store, in UTC.
DATETIME_MIN = datetime(1900, 1, 1, tzinfo=UTC)
#: The first instant after the last one that a task can store, in UTC. The longest
#: interval (``MAX_INTERVAL`` months) added to it stays far below year 9999.
DATETIME_MAX = datetime(2200, 1, 1, tzinfo=UTC)


def in_window(value: datetime) -> bool:
    """True when *value* is at or after ``DATETIME_MIN`` and before ``DATETIME_MAX``.

    The conversion to UTC itself overflows near year 1 and year 9999, so an
    ``OverflowError`` or ``ValueError`` there means that *value* is outside.
    """
    try:
        # Any zone gives the same instant to compare, so UTC is not a choice.
        instant = value.astimezone(UTC)  # pragma: no mutate - equivalent
    except (OverflowError, ValueError):
        return False
    return DATETIME_MIN <= instant < DATETIME_MAX


def stored_moment(value: object) -> datetime | None:
    """Parse a stored ISO datetime for a read, or ``None`` if it cannot be used.

    ``None`` comes back for an empty value, text that is not a date, a naive value
    and a value outside the window. An entity that writes its state then has no
    value to convert to UTC that can overflow.
    """
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.tzinfo is None or not in_window(parsed):
        return None
    return parsed


def _parse(value: str | datetime | None) -> datetime | None:
    """Parse an ISO string into an aware datetime (pass-through for datetimes)."""
    if value is None or isinstance(value, datetime):
        return value
    return datetime.fromisoformat(value)


def _local(value: datetime | None, now: datetime) -> datetime | None:
    """*value* moved into the zone of *now*, which is Home Assistant's zone.

    A stored ISO string keeps only a UTC offset. Interval and season arithmetic on
    that offset gives a wall clock that is 1 hour wrong across a daylight-saving
    change, and a date that is 1 day wrong near midnight (B07-4). The live path
    already does its arithmetic in the zone of ``now``, so every path does the same.
    """
    if value is None:
        return None
    return value.astimezone(now.tzinfo)


def local_date_of(value: str | None, now: datetime) -> datetime | None:
    """A stored ISO string as a date in the zone of *now*. ``None`` stays ``None``."""
    return _local(_parse(value), now)


def _latest_ts(entries: Iterable[dict]) -> datetime | None:
    """The latest ``ts`` in a completion or skip log, compared as instants."""
    stamps = [_parse(entry["ts"]) for entry in entries if entry.get("ts")]
    return max((when for when in stamps if when is not None), default=None)


def latest_completion(completions: Iterable[dict]) -> dict | None:
    """The completion with the latest ``ts``, compared as instants, else ``None``.

    The text of two ``ts`` values with different UTC offsets does not sort in time
    order, so each one is parsed (B15-7). An entry with no ``ts``, or a ``ts`` that is
    not ISO 8601, is skipped. If two entries have the same instant, the first wins.
    """
    latest: dict | None = None
    latest_at: datetime | None = None
    for entry in completions:
        ts = entry.get("ts")
        if not isinstance(ts, str):
            continue
        try:
            when = datetime.fromisoformat(ts)
        except ValueError:
            continue
        if latest_at is None or when > latest_at:
            latest, latest_at = entry, when
    return latest


def compute_next_due(
    task: dict, *, now: datetime, due_time: time | None = None
) -> datetime:
    """Compute next_due for *task* from its current state (no mutation).

    *due_time* is the set due time for floating tasks (see :func:`snap_to_due_time`).
    A floating task that was never completed is due ``now`` and does not snap.
    """
    rec_type = task.get("recurrence_type", REC_FLOATING)
    if rec_type == REC_FLOATING:
        last = _local(_parse(task.get("last_completed")), now)
        if last is None:
            return clamp_season(now, task)
        return floating_due(last, task, due_time=due_time)
    if rec_type == REC_FIXED:
        return clamp_season(next_task_occurrence(task, after=now), task)
    if rec_type in (REC_TRIGGERED, REC_SENSOR):
        # A condition/sensor-driven task has no schedule: computing a due date means
        # *arming* it (the condition is true), so it reads as due-now. Going
        # dormant is the asymmetric job of ``apply_completion`` (next_due -> None);
        # this function is only ever called to (re)arm. A sensor task is armed by the
        # watcher (``store.trigger_task``); ``build_task`` starts it dormant.
        return now
    if rec_type == REC_ONE_OFF:
        # A do-once task is due at its stored ``due`` date. Going dormant on
        # completion is ``apply_completion``'s job (next_due -> None); this function
        # only ever (re)arms it back to ``due`` (e.g. when a completion is undone).
        due = _parse(task["due"])
        assert due is not None
        return due
    if rec_type == REC_USE:
        # Every other type answers "when is this due?" with a date. A use task answers
        # it with "never": nothing arms it, so there is no correct datetime to return
        # and returning ``now`` (the triggered/sensor answer) would strand a counting
        # task as permanently overdue on every time surface. Each of the 5 callers
        # below skips a use task before reaching here, so this is a regression guard
        # rather than a live path — loud on purpose, because the silent alternative
        # ships a wrong due date.
        raise ValueError("a use task is never due; nothing arms it")
    raise ValueError(f"unknown recurrence_type: {rec_type!r}")


def _record_entry(history: Iterable[dict], entry: dict) -> list[dict]:
    """Return *history* with *entry* recorded, deduped on ``ts`` and capped.

    Shared by the completion log and the skip log: both are ``ts``-keyed lists of
    dated entries with the same identity rule, so they get the same insert. A second
    entry at the exact same instant (a double-tapped notification action, a duplicated
    automation) would otherwise create an ambiguous twin that undo/edit can't tell
    apart, so it *replaces* the entry already at that ``ts`` rather than appending.
    """
    entries = list(history)
    ts_iso = entry["ts"]
    dup = next((i for i, e in enumerate(entries) if e.get("ts") == ts_iso), None)
    if dup is not None:
        entries[dup] = entry
    else:
        entries.append(entry)
    # `>=` here would be equivalent, not a bug: at exactly the cap the slice returns
    # the same entries, so only the strict form is observable.
    if len(entries) > MAX_COMPLETION_HISTORY:  # pragma: no mutate
        entries = entries[-MAX_COMPLETION_HISTORY:]
    return entries


def _is_occurrence(task: dict, anchor: datetime, moment: datetime) -> bool:
    """Whether *moment* is one of the schedule's own occurrences.

    Asked for exactly one instant per call, so it is answered by asking the grid for
    the occurrence after the moment before *moment*: a date on the grid is its own
    answer. An off-grid date belongs to a snooze or a due-today rather than to the
    schedule, and :func:`_advance_fixed_schedule` must not move the schedule past it.

    A season is not consulted. ``clamp_season`` only ever returns a grid occurrence,
    so a clamped ``next_due`` passes here, and a raw grid date that the season would
    reject is still a date the schedule owns.
    """
    rule, moves = task_rule(task), task.get("moved_occurrences")
    return _on_schedule(
        lambda after: next_fixed_occurrence(anchor, rule, after=after, moves=moves),
        moment,
    )


def _advance_fixed_schedule(task: dict, *, now: datetime) -> str:
    """The ``next_due`` a fixed task moves to once its occurrence is dealt with.

    Shared by :func:`apply_completion` and :func:`skip_occurrence`, because completing
    an occurrence and skipping it move the schedule in exactly the same way — only the
    log each one writes is different.

    The schedule advances past ``max(now, next_due)``, and both halves earn their keep:

    * **Past ``next_due``**, because the occurrence the task is *showing* is the one
      the user just dealt with. Advancing past ``now`` alone hands that occurrence
      straight back whenever the task is completed before its time of day: a task
      anchored at 10:00 and marked done at 09:00 stayed due at 10:00 today, so the
      completion read as though it had done nothing (#331). An anchor late in the
      evening was unusable that way for nearly the whole day.
    * **Past ``now``**, because an overdue task must not crawl the grid one missed
      occurrence per press. A daily task last due a fortnight ago lands on the next
      occurrence after today, collapsing the fortnight into a single step.

    A task with no ``next_due`` has no occurrence on the board, so *now* is the whole
    answer. ``models.build_task`` reaches this state on purpose: a ``last_completed``
    seed is recorded as a completion *before* the schedule is ever computed.

    This is deliberately not what :func:`compute_next_due` does. That function derives
    a due date from a task's own state with no memory of where the schedule already
    stood, which is what makes it the right tool for *rewinding* one (see
    :func:`remove_completion`) and the wrong tool for advancing it.
    """
    anchor = _parse(task["anchor"])
    assert anchor is not None
    current = _parse(task.get("next_due"))
    # ``current`` comes off a stored ISO string, so it carries a bare offset; re-home
    # it before ``max`` so the winner always hands ``next_fixed_occurrence`` a probe in
    # Home Assistant's zone (see ``_regrid``). Comparison itself is instant-based and
    # would be correct either way — it is the *tzinfo of the winner* that matters.
    if current is not None:
        current = current.astimezone(now.tzinfo)
        # ...and only when it really is an occurrence. ``next_due`` holds a *deferred*
        # instant after a snooze or a due-today, and neither of those is a date the
        # user dealt with — advancing past a snooze target threw away every occurrence
        # between the task's own one and the target, so snoozing a Monday task a week
        # and then doing it anyway lost the Monday in between.
        #
        # The occurrence that the deferral moved is in ``deferred_from`` (see
        # :func:`defer`). That is the occurrence the user deals with, so the
        # schedule moves past it. Without it, a due-today and then Done gave back the
        # occurrence the user just did (B07-5). When there is no such record, or the
        # record is not on the grid, a deferred date reads as "no occurrence on the
        # board", which is the ``now``-only branch below.
        if not _is_occurrence(task, anchor, current):
            current = _local(_parse(task.get(DEFERRED_FROM)), now)
            if current is not None and not _is_occurrence(task, anchor, current):
                current = None
    after = max(now, current) if current is not None else now
    # Moves fully before the date being dealt with change nothing any more.
    prune_moves(task, before=min(after, now) - timedelta(days=1))
    return clamp_season(next_task_occurrence(task, after=after), task).isoformat()


def _on_skipped_date(task: dict, when: datetime, *, due: str, now: datetime) -> bool:
    """Whether a completion at *when* belongs to a skipped date of a fixed task.

    The skip moved the schedule past that date already, so such a completion goes in
    the log and the next date stays. It is 1 of these:

    * A completion from before the last skip.
    * The first completion after a skip, on or before the day of the skip or the day
      that the task showed then. For example, Monday is skipped in the morning, and the
      work is done on Monday evening. If 2 dates are skipped, each one has its own
      completion.

    *due* is the date that the completion would use up. A task that is due again on the
    day of the completion, such as after a due today, is done for *due*. A skipped day
    that is not before *due* is from an old schedule and does not count. A skip that the
    user moved to a future time does not count yet.
    """
    shown = local_date_of(due, now)
    assert shown is not None
    skips = []
    for skip in task.get("skips") or []:
        at = datetime.fromisoformat(skip["ts"]).astimezone(now.tzinfo)
        last_day = at.date()
        skipped = local_date_of(skip.get(PRIOR_DUE), now)
        if skipped is not None and skipped.date() < shown.date():
            last_day = max(last_day, skipped.date())
        if at <= now:
            skips.append((last_day, at))
    if any(when < at for _, at in skips):
        return True
    if when.astimezone(now.tzinfo).date() >= shown.date():
        return False
    skips.sort()
    done = [datetime.fromisoformat(e["ts"]) for e in task.get("completions") or []]
    for other in [*sorted(d for d in done if d < when), when]:
        # Each completion takes the first skipped date that is still free.
        day = other.astimezone(now.tzinfo).date()
        free = [s for s in skips if day <= s[0] and s[1] <= other]
        if free:
            skips.remove(free[0])
    return bool(free)


def apply_completion(
    task: dict,
    completed_at: datetime,
    *,
    now: datetime,
    metadata: dict | None = None,
    due_time: time | None = None,
) -> dict:
    """Return *task* mutated to reflect a completion at *completed_at*.

    *metadata* is an optional, pre-cleaned mapping of per-completion context
    (``note``/``cost``/``photo``/``who`` — see
    ``models.normalize_completion_metadata``). Its keys are merged into the new
    history entry alongside the mandatory ``ts``; an empty/None mapping records just
    the timestamp (the historical behaviour). This function stays agnostic about
    *which* keys are valid — cleaning/validation is the caller's job — so the pure
    recurrence math is unaffected by the metadata feature.

    Records the completion in history (capped) and recomputes ``next_due``:

    * floating  -> measured from ``completed_at`` (the clock resets)
    * fixed     -> the next scheduled occurrence after the one the task was showing
      (schedule-driven; the completion marks that occurrence done rather than
      restarting a clock — see :func:`_advance_fixed_schedule`). A completion that
      belongs to a skipped date keeps ``next_due`` (:func:`_on_skipped_date`)
    * triggered -> ``next_due = None`` (dormant): completing a condition-driven
      task *clears* the condition rather than rescheduling it, so it leaves every
      time surface until the owner re-arms it. History is still recorded, so the
      replacement cadence accumulates on the task.
    """
    # A caller-supplied ``completed_at`` may be naive (HA's ``cv.datetime`` parses
    # offset-less strings naively). Qualify it with *now*'s zone before it is
    # persisted anywhere: a naive ``last_completed``/``ts``/``next_due`` poisons the
    # store — every later aware-vs-naive comparison (``is_overdue``, history ``max``)
    # raises ``TypeError`` until the storage file is hand-edited.
    if completed_at.tzinfo is None:
        completed_at = completed_at.replace(tzinfo=now.tzinfo)
    ts_iso = completed_at.isoformat()
    rec_type = task.get("recurrence_type", REC_FLOATING)
    latest = _latest_ts(task.get("completions", []))
    # A completion older than the latest one fills in the log. It does not tell us
    # when the task was last done, so it does not move ``last_completed`` or the
    # schedule (B07-3). A later completion already did that.
    backfill = latest is not None and completed_at < latest
    due = task.get("next_due")
    entry: dict = {"ts": ts_iso}
    if metadata:
        entry.update(metadata)
    # The same completion sent again replaces its entry. It keeps the record for the
    # undo, and it must not use up 1 more date.
    log: list[dict] = task.get("completions", [])
    twin: dict = next((e for e in log if e.get("ts") == ts_iso), {})
    sent_again = rec_type == REC_FIXED and PRIOR_DUE in twin
    if sent_again:
        entry.update({k: twin[k] for k in (PRIOR_DUE, PRUNED_MOVES) if k in twin})
    keeps_date = sent_again or (
        rec_type == REC_FIXED
        and due is not None
        and _on_skipped_date(task, completed_at, due=due, now=now)
    )
    if rec_type == REC_FIXED and (backfill or keeps_date):
        # It used up no date, and its undo must know that.
        entry.setdefault(PRIOR_DUE, None)
    elif not backfill and _keeps_prior_due(task, rec_type, now=now, due_time=due_time):
        # Keep the due date this completion replaces, so that an undo can put it
        # back (B07-1).
        entry[PRIOR_DUE] = task.get("next_due")
    task["completions"] = _record_entry(task.get("completions", []), entry)
    if backfill and rec_type in (REC_FLOATING, REC_FIXED):
        return task
    if not backfill:
        task["last_completed"] = ts_iso
    if keeps_date:
        return task

    if rec_type == REC_FLOATING:
        # The interval counts on Home Assistant's wall clock (see ``_local``).
        task["next_due"] = floating_due(
            completed_at.astimezone(now.tzinfo), task, due_time=due_time
        ).isoformat()
    elif rec_type == REC_FIXED:
        moves_before = list(task.get("moved_occurrences") or [])
        task["next_due"] = _advance_fixed_schedule(task, now=now)
        # The advance prunes past moves. Keep them on the entry, so an undo can put
        # them back with the due date that they backed.
        pruned = [
            m for m in moves_before if m not in (task.get("moved_occurrences") or [])
        ]
        if pruned:
            entry[PRUNED_MOVES] = pruned
    elif rec_type in (REC_TRIGGERED, REC_ONE_OFF, REC_SENSOR, REC_USE):
        # A one-off is permanently complete; a triggered task clears its condition; a
        # sensor task's crossing has been actioned (and its meter reset by the store,
        # which has the live reading). All go dormant (every time surface drops them).
        # An undo straight after Done gives back the due date (see
        # ``remove_completion``). Else the owning integration arms a triggered task
        # again, and the watcher arms a sensor task on a fresh crossing.
        #
        # A use task is the odd one here: it was already dormant and stays dormant, so
        # this assignment changes nothing. Completing it is not "done with the thing" —
        # it is the *record of 1 use*, and the entry this call just appended to
        # ``completions`` is the whole point. The replacement task beside it is what
        # comes due, armed by ``coordinator.async_settle_use_tasks`` once enough
        # entries accumulate.
        task["next_due"] = None
    else:
        raise ValueError(f"unknown recurrence_type: {rec_type!r}")
    return task


def skip_occurrence(
    task: dict,
    *,
    now: datetime,
    metadata: dict | None = None,
    due_time: time | None = None,
) -> dict:
    """Return *task* advanced past its current occurrence with **no** completion.

    "Skip this one" — move the task forward off every time surface without recording
    that it was *done*. The maintenance log (``completions``) and ``last_completed``
    stay untouched, so a floating task's clock is not reset and every completion count,
    cadence average and "last done" reading is unaffected: a skip is the record of
    deliberately *not* doing the thing.

    The skip is still logged, in its own ``skips`` list — same ``ts``-keyed entry shape
    as a completion, carrying the same optional *metadata* (``note``/``who``, plus
    ``reading`` for a meter task) — so the panel can show it in history and the user
    can amend or undo it. Keeping the two lists apart is what makes "a skip is not a
    completion" true by construction rather than by filtering at eighteen call sites.

    ``next_due`` moves; because it does, the coordinator's edge detection re-arms the
    overdue/due-soon announcements for the new date.

    * floating  -> ``now + interval·unit`` (a fresh interval from now; the next
      completion still measures from *its* ``completed_at``).
    * fixed     -> the next scheduled occurrence strictly after ``max(now, next_due)``,
      exactly as a completion advances it (:func:`_advance_fixed_schedule`). An
      upcoming task advances exactly one occurrence; an overdue task jumps to the next
      occurrence after *now*, collapsing any already-missed occurrences rather than
      taking one skip per missed period.
    * one-off / triggered / sensor -> dormant (``next_due = None``): there is no "next"
      occurrence to advance to, so skipping clears it from every time surface (a
      triggered/sensor task is re-armed only by its owner/the watcher; a one-off stays
      done unless its completion is undone).
    """
    entry: dict = {"ts": now.isoformat()}
    if metadata:
        entry.update(metadata)
    rec_type = task.get("recurrence_type", REC_FLOATING)
    dates = [_parse(task.get(key)) for key in ("next_due", DEFERRED_FROM)]
    task["skips"] = _record_entry(task.get("skips", []), entry)

    if rec_type == REC_FLOATING:
        task["next_due"] = floating_due(now, task, due_time=due_time).isoformat()
    elif rec_type == REC_FIXED:
        task["next_due"] = _advance_fixed_schedule(task, now=now)
        # A snooze can go past the next date. Then the skipped date is the one that the
        # user snoozed.
        new = datetime.fromisoformat(task["next_due"])
        skipped = next((d for d in dates if d is not None and d < new), None)
        if skipped is not None:
            entry[PRIOR_DUE] = skipped.isoformat()
    elif rec_type in (REC_TRIGGERED, REC_ONE_OFF, REC_SENSOR, REC_USE):
        # A use task is already dormant, so this is a no-op on ``next_due``. The skip
        # is still logged: "I deliberately did not use it today" is a legitimate thing
        # to record, and it stays out of ``completions``, so it never counts as a use.
        task["next_due"] = None
    else:
        raise ValueError(f"unknown recurrence_type: {rec_type!r}")
    return task


def snooze_from(task: dict, now: datetime) -> datetime:
    """Return the instant that a snooze length counts from: *now* or the due date.

    Snooze moves the due date later. A length counted from *now* moved a task that
    is due in 30 days to 7 days from now, which is earlier (F10-2). So the length
    counts from the due date when that is later than *now*. For a task that is due
    or overdue, it counts from *now*, so the task is not due again at once.
    """
    due = _parse(task.get("next_due"))
    return now if due is None else max(due, now)


def defer(task: dict, until: datetime, *, now: datetime) -> dict:
    """Return *task* with ``next_due`` moved to *until* by a snooze or a due-today.

    No completion or skip is recorded, and the schedule does not change. On a fixed
    task the occurrence that the task showed goes in ``deferred_from``, so that a
    completion or a skip on the deferred date moves the schedule past that
    occurrence (B07-5). A second deferral keeps the first record, because the first
    one moved the occurrence off the grid.
    """
    if task.get("recurrence_type") == REC_FIXED:
        current = _parse(task.get("next_due"))
        anchor = _parse(task["anchor"])
        assert anchor is not None
        if current is not None and _is_occurrence(
            task, anchor, current.astimezone(now.tzinfo)
        ):
            task[DEFERRED_FROM] = task["next_due"]
    old_due = task.get("next_due")
    task["next_due"] = until.isoformat()
    if task.get("recurrence_type") in (REC_FIXED, REC_FLOATING):
        due_cause.set_cause(task, due_cause.CAUSE_CHOSEN)
    else:
        due_cause.follow(task, old_due)
    return task


def record_skip(
    task: dict, skipped_at: datetime, *, metadata: dict | None = None
) -> dict:
    """Return *task* with a skip **logged** at *skipped_at*, leaving ``next_due`` alone.

    The back-dated half of :func:`skip_occurrence`, for replaying a history that
    already happened (see ``transfer.py``). A skip recorded for 2019 says an
    occurrence was passed over then; running the live schedule math for it against
    today's clock would invent a due date nobody ever saw. Whatever the task does
    next is decided by the events after it, or — when it is the last one — by the
    schedule ``build_task`` already computed.

    Shares :func:`_record_entry` with the live path, so a backfilled skip gets the
    same ``ts`` dedupe and the same history cap as one taken today.
    """
    if skipped_at.tzinfo is None:
        raise ValueError("skipped_at must be timezone-aware")
    entry: dict = {"ts": skipped_at.isoformat()}
    if metadata:
        entry.update(metadata)
    task["skips"] = _record_entry(task.get("skips", []), entry)
    return task


def _rewinds(task: dict, previous: str | None, moment: datetime) -> bool:
    """Whether a log edit at *moment* must calculate ``next_due`` again.

    Only an edit that changes ``last_completed`` can change the due date that the
    log gives. An edit to an older row must not calculate it again, because the due
    date can hold a later skip, snooze, due-today or early completion that the log
    does not show (B07-2). A skip that is later than the edit keeps its due date
    for the same reason.
    """
    if task.get("last_completed") == previous:
        return False
    skipped = _latest_ts(task.get("skips", []))
    return skipped is None or skipped < moment


def _keeps_prior_due(
    task: dict, rec_type: str, *, now: datetime, due_time: time | None
) -> bool:
    """Whether a completion must record the due date it replaces.

    Only a floating task can calculate that date again from the log, and not after a
    snooze, a due today or a moved date. So a floating task records the date only
    when it is not the one that the log gives. Every other type records it, so that
    an undo straight after Done gives back the due date (goal G4). A use task is
    never due, so it records none.
    """
    due = _parse(task.get("next_due"))
    if due is None:
        return False
    if rec_type != REC_FLOATING:
        return True
    if not task.get("last_completed"):
        # A task with no completion is due since it was made, or since its season
        # started. The log holds neither.
        return due != now
    return compute_next_due(task, now=now, due_time=due_time) != due


def _restore_pruned_moves(task: dict, pruned: object) -> None:
    """Put the moves that a completion pruned back in ``moved_occurrences``.

    A row that is already there, or that has the same original date as a row there,
    is not added again. The list keeps its cap.
    """
    if not isinstance(pruned, list):
        return
    moves = list(task.get("moved_occurrences") or [])
    taken = {m.get("from") for m in moves if isinstance(m, dict)}
    for move in pruned:
        if (
            isinstance(move, dict)
            and move.get("from") not in taken
            and len(moves) < MAX_MOVED_OCCURRENCES
        ):
            moves.append(dict(move))
            taken.add(move.get("from"))
    task["moved_occurrences"] = moves


def remove_completion(
    task: dict,
    ts: str,
    *,
    now: datetime,
    due_time: time | None = None,
    start: str | None = None,
) -> dict:
    """Return *task* with the completion at ISO timestamp *ts* removed.

    Undoes an accidental completion: drops the first matching history entry,
    re-derives ``last_completed`` from the remaining history (the latest, or None),
    and recomputes ``next_due`` from that state. A fixed or floating completion that
    recorded the due date it replaced puts that date back. Else a floating task
    rewinds the clock to the prior completion. A one-off is due again only when its
    completion log and its skip log are both empty. A triggered or sensor task gets
    back the due date that the removed completion recorded, if the task is still
    dormant. Else its ``next_due`` stays, because the owner or the watcher arms it. A
    no-op when *ts* is not present.

    *start* is the date that the task counts from when no completion is left. A wear
    task has one: the date its part was last replaced. Without it, the task would be
    due now, as if nobody knew that date.
    """
    history = list(task.get("completions", []))
    removed: dict | None = None
    for index, entry in enumerate(history):
        if entry.get("ts") == ts:
            removed = history.pop(index)
            break
    task["completions"] = history
    previous = task.get("last_completed")
    if history:
        latest = max(history, key=lambda entry: datetime.fromisoformat(entry["ts"]))
        task["last_completed"] = latest["ts"]
    else:
        task["last_completed"] = start
    rec_type = task.get("recurrence_type")
    if removed is None or not _rewinds(
        task, previous, datetime.fromisoformat(removed["ts"])
    ):
        # The log changed below the latest decision, so the due date that the
        # latest completion, skip, snooze or due-today set stays (B07-2).
        return task
    prior_due = removed.get(PRIOR_DUE)
    if rec_type == REC_FIXED and PRIOR_DUE in removed and not prior_due:
        # The completion used up no date, so ``next_due`` stays.
        return task
    if rec_type in (REC_FIXED, REC_FLOATING) and prior_due:
        # Put back the due date this completion replaced. An overdue occurrence
        # comes back as overdue (B07-1), and a snoozed or moved date comes back as
        # it was.
        task["next_due"] = prior_due
        if rec_type == REC_FIXED:
            _restore_pruned_moves(task, removed.get(PRUNED_MOVES))
    elif rec_type == REC_ONE_OFF:
        # A one-off is due again only when no completion and no skip is left, the
        # same rule as ``remove_skip``. Then it gets back the date that the Done
        # replaced, so a snooze is kept, or else its ``due`` date.
        if not history and not task.get("skips"):
            # A one-off is due at its ``due`` date, whatever ``now`` is.
            due = compute_next_due(task, now=now)  # pragma: no mutate - see above
            task["next_due"] = prior_due or due.isoformat()
    elif rec_type in (REC_TRIGGERED, REC_SENSOR):
        # Only the owner or the watcher moves an armed task. An undo arms a dormant
        # task again at the date that the Done replaced.
        if prior_due and not task.get("next_due"):
            task["next_due"] = prior_due
    elif rec_type != REC_USE:
        task["next_due"] = compute_next_due(
            task, now=now, due_time=due_time
        ).isoformat()
    return task


def update_completion(
    task: dict, ts: str, metadata: dict, *, fields: tuple[str, ...]
) -> tuple[dict, str | None]:
    """Edit the metadata of the completion at ISO timestamp *ts* in place.

    Used to amend a past completion (fix a note, add a forgotten cost/photo). For
    each key in *fields* (the recognised metadata keys), a non-empty value in
    *metadata* is set on the entry and an absent/empty value clears it — so an edit
    that blanks the note removes the key rather than storing ``""``. ``ts``,
    schedule, and ``last_completed``/``next_due`` are never touched: amending a log
    entry must not rewind or re-arm a task. Raises :class:`KeyError`-free — instead a
    ``ValueError`` is raised when no entry matches *ts* so the caller can surface a
    clear error.

    Returns ``(task, replaced_photo)`` where *replaced_photo* is the previous
    ``photo`` id when the edit changed or cleared it (so the HA layer can delete the
    now-orphaned image), else ``None``.
    """
    history = list(task.get("completions", []))
    target: dict | None = None
    for entry in history:
        if entry.get("ts") == ts:
            target = entry
            break
    if target is None:
        raise ValueError(f"no completion at {ts!r}")
    old_photo = target.get("photo")
    for key in fields:
        value = metadata.get(key)
        if value in (None, ""):
            target.pop(key, None)
        else:
            target[key] = value
    task["completions"] = history
    new_photo = target.get("photo")
    replaced_photo = old_photo if old_photo and old_photo != new_photo else None
    return task, replaced_photo


def _give_back_date(
    task: dict,
    entry: dict,
    old: datetime,
    new: datetime,
    *,
    previous: str | None,
    now: datetime,
) -> None:
    """Undo what *entry* did to a fixed schedule if its move put it on a skipped date.

    *entry* moved from *old* to *new*, and *previous* is the ``last_completed`` from
    before the move. Only the latest Done or Skip decides the date that the task shows,
    so only such an entry gives back the date that it used up. A date that the user
    chose after that, or that an edit of the schedule gave, stays.
    """
    skipped = _latest_ts(task.get("skips") or [])
    decided = _parse(previous) == old and (skipped is None or skipped < old)
    prior = entry.get(PRIOR_DUE) if decided else None
    if not _on_skipped_date(task, new, due=prior or task["next_due"], now=now):
        return
    if prior:
        undone = {**task, "next_due": prior}
        _restore_pruned_moves(undone, entry.get(PRUNED_MOVES))
        if not _gives(undone, _parse(task["next_due"]), old=old, now=now):
            return
        task["next_due"] = prior
        task["moved_occurrences"] = undone["moved_occurrences"]
    entry[PRIOR_DUE] = None
    entry.pop(PRUNED_MOVES, None)


def _gives(
    undone: dict, shown: datetime | None, *, old: datetime, now: datetime
) -> bool:
    """Whether a Done at *old* on the task *undone* gives the date *shown*.

    The user recorded the Done at a time from *old* to *now*. A date of *undone* that
    is neither on the schedule nor a snooze of a date on it is from before an edit of
    the schedule.
    """
    first, last = (
        _parse(_advance_fixed_schedule(dict(undone), now=at.astimezone(now.tzinfo)))
        for at in (old, now)
    )
    if shown is None or first is None or last is None:
        return False  # pragma: no mutate - a fixed schedule always has a next date
    dates = (undone["next_due"], undone.get(DEFERRED_FROM))
    return any(
        when is not None and is_task_occurrence(undone, when)
        for when in (local_date_of(date, now) for date in dates)
    ) and (
        shown in (first, last)
        or (first < shown < last and is_task_occurrence(undone, shown, tz=now.tzinfo))
    )


def move_completion(
    task: dict,
    old_ts: str,
    new_ts: str,
    *,
    now: datetime,
    due_time: time | None = None,
) -> dict:
    """Return *task* with the completion at *old_ts* re-timestamped to *new_ts*.

    Back-dates (or corrects) an already-recorded completion — distinct from
    ``update_completion`` (which edits metadata but never ``ts``) and from deleting
    and re-adding (which would lose the entry's metadata and re-stamp it at "now").
    A caller-supplied *new_ts* may be naive (the ``move_completion`` service's
    ``new_completed_at`` field is ``cv.datetime``, which — like ``complete_task``'s
    ``completed_at`` — accepts an offset-less value); it is qualified with *now*'s
    zone the same way ``apply_completion`` does.

    Removes the entry at *old_ts* (raising ``ValueError`` if none matches — mirrors
    ``update_completion``'s missing-``ts`` behaviour) and re-inserts it at *new_ts*,
    preserving its metadata. Colliding with an existing entry already at *new_ts*
    replaces it (the same same-instant dedup ``apply_completion`` does); the moved
    entry's metadata wins and the entry it collided with is discarded.

    Triggered/sensor tasks' ``next_due`` is left untouched, and so is a **fixed**
    task's: its due date is schedule state that completing or skipping already moved
    on (:func:`_advance_fixed_schedule`), not a value derived from the log, so
    recomputing it from the anchor here would rewind the task onto an occurrence it
    has already dealt with. The exception is the latest completion that moves onto a
    skipped date (:func:`_on_skipped_date`). It gives back the date that it used up.

    Both the removal and the re-insertion happen *before* ``last_completed``/
    ``next_due`` are re-derived — re-deriving in between (as if this were
    ``remove_completion`` followed by a separate insert) would misfire for a one-off
    task: removing its only completion looks like "history now empty" and re-arms
    ``next_due`` to ``due``, which would be wrong once the moved entry lands back in
    history. Deriving once from the final, post-move history avoids that: a one-off
    with its only completion moved stays dormant (``next_due = None``), exactly as it
    was before the move. Triggered/sensor tasks' ``next_due`` is left untouched:
    their armed/dormant state is condition-driven, not history-driven, and this
    function does not validate the new timestamp against it
    (a manual history edit is not schedule-validated, same as ``update_completion``/
    ``remove_completion`` today).
    """
    history = list(task.get("completions", []))
    index = next((i for i, e in enumerate(history) if e.get("ts") == old_ts), None)
    if index is None:
        raise ValueError(f"no completion at {old_ts!r}")
    entry = dict(history[index])
    del history[index]

    new_dt = _parse(new_ts)
    assert new_dt is not None
    if new_dt.tzinfo is None:
        new_dt = new_dt.replace(tzinfo=now.tzinfo)
    new_ts_iso = new_dt.isoformat()
    entry["ts"] = new_ts_iso
    dup = next((i for i, e in enumerate(history) if e.get("ts") == new_ts_iso), None)
    if dup is not None:
        history[dup] = entry
    else:
        history.append(entry)
    task["completions"] = history

    # Unlike remove_completion, history can never be empty here: removing old_ts
    # always re-inserts (or collapses) exactly one entry, so there's always a
    # latest to derive last_completed from.
    previous = task.get("last_completed")
    latest = max(history, key=lambda e: datetime.fromisoformat(e["ts"]))
    task["last_completed"] = latest["ts"]

    rec_type = task.get("recurrence_type")
    # *old_ts* matched a stored entry, and a stored ``ts`` is always aware.
    old_dt = datetime.fromisoformat(old_ts)
    if not _rewinds(task, previous, max(old_dt, new_dt)):
        # The moved entry was not the latest and did not become the latest, so the
        # due date stays where the latest decision put it (B07-2).
        return task
    if rec_type == REC_FIXED:
        _give_back_date(task, entry, old_dt, new_dt, previous=previous, now=now)
    elif rec_type == REC_ONE_OFF:
        # A moved completion is still a completion: history is never empty here
        # (see above), so a one-off always stays dormant post-move — it only
        # re-arms via remove_completion, which can genuinely empty history.
        task["next_due"] = None
    elif rec_type not in (REC_TRIGGERED, REC_SENSOR, REC_USE):
        task["next_due"] = compute_next_due(
            task, now=now, due_time=due_time
        ).isoformat()
    return task


def update_skip(
    task: dict, ts: str, metadata: dict, *, fields: tuple[str, ...]
) -> dict:
    """Edit the metadata of the skip at ISO timestamp *ts* in place.

    The skip twin of :func:`update_completion`, with the same clear-on-empty rule: a
    non-empty value in *metadata* is set, an absent or empty one removes the key, so
    blanking a note deletes it rather than storing ``""``. ``ts`` and the schedule are
    never touched — amending the log must not re-time or re-arm anything.

    Unlike the completion twin it returns just the task: a skip carries no ``photo``,
    so there is never an orphaned upload for the caller to clean up. Raises
    ``ValueError`` when no skip matches *ts*, mirroring ``update_completion``.
    """
    skips = list(task.get("skips", []))
    target = next((e for e in skips if e.get("ts") == ts), None)
    if target is None:
        raise ValueError(f"no skip at {ts!r}")
    for key in fields:
        value = metadata.get(key)
        if value in (None, ""):
            target.pop(key, None)
        else:
            target[key] = value
    task["skips"] = skips
    return task


def remove_skip(task: dict, ts: str) -> dict:
    """Return *task* with the skip at ISO timestamp *ts* removed.

    Undoes a skip. Unlike :func:`remove_completion` there is nothing to re-derive:
    skips never set ``last_completed``, and ``next_due`` was advanced by the skip at
    the time rather than computed from the log, so re-deriving it here would be
    guesswork about a schedule the user may have since moved on from. Restoring a
    usage meter's baseline *is* real state and is the store's job (it holds the
    ``meter_start`` the skip recorded). A no-op when *ts* is not present.

    A one-off is the exception. Its due date is known, and a skip sends it dormant
    with no completion. So when the last skip of a one-off that has no completion is
    removed, the task is due again at its ``due`` date. Otherwise it stays dormant
    and is never auto-deleted (B07-7).
    """
    before = task.get("skips", [])
    task["skips"] = [e for e in before if e.get("ts") != ts]
    if (
        len(task["skips"]) < len(before)
        and not task["skips"]
        and task.get("recurrence_type") == REC_ONE_OFF
        and not task.get("next_due")
        and not task.get("last_completed")
        and task.get("due")
    ):
        due = _parse(task["due"])
        if due is not None:
            task["next_due"] = due.isoformat()
    return task


def move_skip(task: dict, old_ts: str, new_ts: str, *, now: datetime) -> dict:
    """Return *task* with the skip at *old_ts* re-timestamped to *new_ts*.

    The skip twin of :func:`move_completion`, minus the re-derivation: see
    :func:`remove_skip` for why a skip's timestamp does not drive the schedule.
    A naive *new_ts* is qualified with *now*'s zone the same way, and colliding with
    an existing skip at *new_ts* replaces it (the moved entry's metadata wins).
    Raises ``ValueError`` when no skip matches *old_ts*.
    """
    skips = list(task.get("skips", []))
    index = next((i for i, e in enumerate(skips) if e.get("ts") == old_ts), None)
    if index is None:
        raise ValueError(f"no skip at {old_ts!r}")
    entry = dict(skips[index])
    del skips[index]

    new_dt = _parse(new_ts)
    assert new_dt is not None
    if new_dt.tzinfo is None:
        new_dt = new_dt.replace(tzinfo=now.tzinfo)
    entry["ts"] = new_dt.isoformat()
    task["skips"] = _record_entry(skips, entry)
    return task


def is_overdue(task: dict, *, now: datetime) -> bool:
    """True when the task's next due date is at or before *now*.

    Convention: the due instant itself counts as overdue (``>=``). This pairs with
    :func:`is_due_soon`'s strict ``now < next_due`` lower bound so the two states
    partition cleanly at the boundary (no gap, no overlap). This is intentionally
    *not* the strict ``>`` used by :func:`next_fixed_occurrence`, which serves a
    different purpose (advancing to the next occurrence); a completion always sets
    ``next_due`` strictly in the future, so a just-completed task is never overdue.
    """
    next_due = _parse(task.get("next_due"))
    if next_due is None:
        return False
    return now >= next_due


def _latest_interval_date(
    due: datetime, interval: int, unit: str, *, now: datetime
) -> datetime:
    """The latest date at or before *now* that is whole intervals after *due*.

    *due* itself is the answer before the first full interval. Each date counts from
    *due*, not from the date before it, so a monthly task that is due on January 31
    gets February 28 and then March 31. *due* carries the zone of *now*, so a date
    keeps its wall time across a daylight-saving change.
    """
    if unit == UNIT_MONTHS:
        periods = (now.year - due.year) * 12 + now.month - due.month
    else:
        periods = (now - due).days // (7 if unit == UNIT_WEEKS else 1)
    # 1 more than the estimate, then back to the first date that is not after *now*.
    # Only the instant decides, because the wall clock repeats 1 hour in autumn.
    count = periods // interval + 1
    while count > 0:
        date = add_interval(due, count * interval, unit)
        if _instant(date) <= _instant(now):
            return date
        count -= 1
    return due


def overdue_repeat_passed(task: dict, *, since: datetime, now: datetime) -> bool:
    """True if an overdue *task* reached a repeat date after *since*, up to *now*.

    A repeat date is a date on which the interval of the task passes again while
    ``next_due`` stays on the missed date (#637):

    * floating -> each full interval after ``next_due``
    * fixed    -> each date of the schedule after ``next_due``, moves included

    Every other type has no interval of time, so it has no repeat date. The answer is
    1 yes or no for the whole period, so a long gap between 2 checks gives 1 repeat.
    A date outside the season does not count, and out of season there is no repeat.
    """
    due = _local(_parse(task.get("next_due")), now)
    if due is None:
        return False
    season = task.get("active_season")
    if season and not in_season(now, season):
        return False
    since = since.astimezone(now.tzinfo)
    rec_type = task.get("recurrence_type", REC_FLOATING)
    if rec_type == REC_FLOATING:
        latest = _latest_interval_date(
            due, int(task["interval"]), task["unit"], now=now
        )
        if season and not in_season(latest, season):
            return False
        return _instant(latest) > max(_instant(since), _instant(due))
    if rec_type != REC_FIXED:
        return False
    starts = [since, due]
    anchor = _parse(task["anchor"])
    assert anchor is not None
    moved = _local(_parse(task.get(DEFERRED_FROM)), now)
    if moved is not None and not _is_occurrence(task, anchor, due):
        # A due-today puts ``next_due`` before the occurrence that it moved. That
        # occurrence is the one that is overdue now, so it is not a repeat. A due
        # date on the schedule has no deferral, so its record is an old one.
        starts.append(moved)
    after = max(starts, key=_instant)
    # Start early, as :func:`_on_schedule` does. In spring, a date in the hour that
    # does not exist is an instant after *after*, but its wall time is before it.
    found: datetime | None = after - _OCCURRENCE_PROBE
    try:
        while found is not None and _instant(found) <= _instant(after):
            found = (
                next_in_season_occurrence(task, season, after=found)
                if season
                else next_task_occurrence(task, after=found)
            )
    except ValueError:
        return False
    return found is not None and _instant(found) <= _instant(now)


def is_due_soon(task: dict, window: timedelta, *, now: datetime) -> bool:
    """True when the task becomes due within *window* (and is not yet overdue)."""
    next_due = _parse(task.get("next_due"))
    if next_due is None:
        return False
    return now < next_due <= now + window


def one_off_completed(task: dict) -> bool:
    """True for a do-once task that is already done (dormant, not re-armed).

    Completing a one-off clears ``next_due`` permanently and stamps
    ``last_completed``; undoing that completion re-arms ``next_due``. Several
    surfaces need exactly this shape — the to-do list drops a finished one-off
    (#221), the shopping-list mirror checks a bought reminder off, and
    :func:`one_off_expired` layers a retention window on top — so it lives here
    once rather than being re-derived at each call site.
    """
    return (
        task.get("recurrence_type") == REC_ONE_OFF
        and not task.get("next_due")
        and bool(task.get("last_completed"))
    )


def one_off_expired(task: dict, retention_days: int, *, now: datetime) -> bool:
    """True when a completed one-off task is past its auto-delete retention window.

    A do-once task goes dormant on completion (``next_due is None`` with a
    ``last_completed`` stamp). With a positive *retention_days* it is eligible for
    auto-deletion once ``last_completed + retention_days`` has passed. Returns
    ``False`` for any other task kind, an uncompleted/re-armed one-off, or a
    non-positive retention (the "keep forever" default). Pure — no HA imports.
    """
    if retention_days <= 0:
        return False
    if not one_off_completed(task):
        return False
    completed = _parse(task.get("last_completed"))
    if completed is None:  # pragma: no mutate - unreachable: one_off_completed
        return False  # pragma: no mutate - already required a truthy stamp
    try:
        return now >= completed + timedelta(days=retention_days)
    except (OverflowError, ValueError):
        # The retention ends after year 9999, so it has not ended yet.
        return False
