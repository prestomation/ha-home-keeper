"""Properties of Automatic skip (#280) over time zones, clock changes and long stops.

Run just these: `pytest tests/unit -m property`.
"""

from __future__ import annotations

import copy
from datetime import UTC, datetime, timedelta

import hk_automatic_skip as automatic_skip
import hk_models as models
import hk_recurrence as r
import pytest
from hypothesis import given
from hypothesis import strategies as st
from property_strategies import tasks, zones

pytestmark = pytest.mark.property

_TIMES = st.builds("{:02d}:{:02d}".format, st.integers(0, 23), st.integers(0, 59))
# 2 years hold each clock change of each zone 2 times.
_MINUTES = st.integers(0, 60 * 24 * 730)


def _clock(moment: datetime) -> str:
    return f"{moment:%H:%M}"


@given(zone=zones(), minutes=_MINUTES, at=_TIMES)
def test_the_limit_is_the_first_instant_that_shows_the_time(zone, minutes, at):
    """A walk over each minute after the date gives the same limit."""
    start = datetime(2026, 1, 1, tzinfo=zone).timestamp()
    date = datetime.fromtimestamp(start + minutes * 60, zone)
    limit = automatic_skip.limit_after(date, at)
    gap = limit.timestamp() - date.timestamp()
    assert 0 < gap < timedelta(hours=26).total_seconds()
    shown = datetime.fromtimestamp(limit.timestamp(), zone)
    minute = date.timestamp() + 60
    while minute < limit.timestamp():
        passed = datetime.fromtimestamp(minute, zone)
        # Only the second pass of a repeated hour shows the time before the limit: the
        # date is in that hour, and the limit is on the next day.
        assert _clock(passed) != at or passed.fold == 1
        minute += 60
    if _clock(shown) != at:
        # The clock skips that time on this day. The limit is as much later as the
        # clock jumped.
        before = datetime.fromtimestamp(limit.timestamp() - 7200, zone)
        assert shown.utcoffset() > before.utcoffset()


@given(
    zone=zones(),
    hour=st.integers(0, 23),
    minute=st.sampled_from((0, 30)),
    rule=st.sampled_from(("FREQ=DAILY", "FREQ=WEEKLY", "FREQ=MONTHLY")),
    at=_TIMES,
    minutes=_MINUTES,
)
def test_1_skip_ends_at_the_first_date_that_is_still_open(
    zone, hour, minute, rule, at, minutes
):
    now = datetime(2026, 1, 1, 12, tzinfo=zone)
    task = models.build_task(
        {
            "name": "x",
            "recurrence_type": "fixed",
            "rrule": rule,
            "anchor": datetime(2025, 12, 1, hour, minute, tzinfo=zone).isoformat(),
            "automatic_skip": {"at": at},
        },
        now=now,
    )
    first = task["next_due"]
    now = datetime.fromtimestamp(now.timestamp() + minutes * 60, zone)
    late = automatic_skip.due_to_skip(task, now=now)
    if late is None:
        assert automatic_skip.limit_of(task, now=now).timestamp() > now.timestamp()
        return
    r.skip_occurrence(task, now=now, past=late.past)
    due = r.local_date_of(task["next_due"], now)
    assert due.timestamp() > datetime.fromisoformat(first).timestamp()
    assert automatic_skip.limit_after(due, at).timestamp() > now.timestamp()
    assert automatic_skip.limit_after(late.past, at).timestamp() <= now.timestamp()
    assert len(task["skips"]) == 1


_START = datetime(2026, 1, 1, 12, tzinfo=UTC)


@given(task=tasks(now=_START), days=st.integers(0, 4000))
def test_time_alone_never_changes_a_task_without_the_setting(task, days):
    now = _START + timedelta(days=days)
    before = copy.deepcopy(task)
    assert automatic_skip.due_to_skip(task, now=now) is None
    assert automatic_skip.limit_of(task, now=now) is None
    assert task == before
