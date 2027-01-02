"""The preview of a meter value is what the watcher then does: the state machine.

The real store and the real sensor watcher run on the tasks of 1 entity: usage tasks
with and without a time limit, threshold tasks with and without a hold, an availability
task, a state task, and a usage task that reads an attribute. The rules report values,
drop the entity, complete, skip, snooze, trigger, edit, switch off, let time pass,
reload and restart, in any order. Before each value the machine asks for the preview,
and then it compares the preview with the store.

2 rules also have a model here that shares no code with Home Keeper: when a usage task
comes due, and how long a hold takes. The step tests at the end hold 1 sequence each.

Not here: template tasks, which need the template engine of Home Assistant, and the hold
timer, which the tests replace with a pass at the right time.
"""

from __future__ import annotations

import asyncio
import copy
import operator
import os
import types
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from hypothesis import settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, rule

try:
    from homeassistant.util import dt as dt_util

    from custom_components.home_keeper import sensor_watcher
    from custom_components.home_keeper import store as store_mod
except ImportError as err:  # pragma: no cover - the lane without a real HA
    pytest.skip(
        f"the store needs a real Home Assistant: {err}", allow_module_level=True
    )

pytestmark = pytest.mark.property

METER = "input_number.odometer"
ZONE = ZoneInfo("America/New_York")
START = datetime(2026, 1, 30, 23, 30, tzinfo=ZONE)
HOLD = 600

_VALUES = st.sampled_from([0, 50, 99, 100, 101, 150, 199, 200, 201, 260, 300])
_BINDINGS: dict[str, dict[str, Any]] = {
    "plain": {"mode": "usage", "target": 100, "baseline": 100},
    "first": {"mode": "usage", "target": 100},
    "either": {
        "mode": "usage",
        "target": 100,
        "baseline": 100,
        "also_every": {"interval": 1, "unit": "months"},
        "combinator": "any",
    },
    "both": {
        "mode": "usage",
        "target": 100,
        "baseline": 100,
        "also_every": {"interval": 1, "unit": "months"},
        "combinator": "all",
    },
    "weeks": {
        "mode": "usage",
        "target": 100,
        "baseline": 100,
        "also_every": {"interval": 2, "unit": "weeks"},
        "combinator": "any",
    },
    "days": {
        "mode": "usage",
        "target": 100,
        "baseline": 100,
        "also_every": {"interval": 10, "unit": "days"},
        "combinator": "all",
    },
    "attribute": {
        "mode": "usage",
        "attribute": "total",
        "target": 100,
        "baseline": 100,
    },
    "state": {"mode": "state", "state": "200"},
    "seen": {"mode": "availability", "clear_on_recover": True},
    "limit": {"mode": "threshold", "comparison": ">=", "value": 200},
    "hold": {
        "mode": "threshold",
        "comparison": ">=",
        "value": 200,
        "for_seconds": HOLD,
        "clear_on_recover": True,
    },
}


_NAMES = st.sampled_from(list(_BINDINGS))
_THRESHOLDS = st.sampled_from(["limit", "hold"])
_COMPARE = {
    ">": operator.gt,
    ">=": operator.ge,
    "<": operator.lt,
    "<=": operator.le,
    "==": operator.eq,
    "!=": operator.ne,
}


class _Disk:
    """Home Assistant's ``Store`` helper, in memory."""

    def __init__(self, *_args: object) -> None:
        pass

    async def async_save(self, _data: dict) -> None:
        await asyncio.sleep(0)


class _Home:
    """The store and the watcher over a fake ``hass`` with 1 meter."""

    def __init__(self, start: datetime = START) -> None:
        self.now = start
        self.states: dict[str, Any] = {}
        self.hass = types.SimpleNamespace(
            data={},
            states=types.SimpleNamespace(get=self.states.get),
            bus=types.SimpleNamespace(async_fire=lambda *args, **kwargs: None),
            verify_event_loop_thread=lambda what: None,
        )
        self.clock = types.SimpleNamespace(
            **{**vars(dt_util), "now": lambda: self.now, "as_local": lambda when: when}
        )
        self.true_since: dict[str, datetime | None] = {}
        self.report(100)
        self.store: Any = self._run(self._make_store)
        self.restart()

    def _run(self, make: Any) -> Any:
        """Run 1 step with the fake disk and the fake clock."""
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(store_mod, "Store", _Disk)
            patch.setattr(store_mod, "dt_util", self.clock)
            patch.setattr(sensor_watcher, "dt_util", self.clock)
            for name in ("async_track_state_change_event", "async_track_point_in_time"):
                patch.setattr(sensor_watcher, name, lambda *args: lambda: None)
            return asyncio.run(make())

    async def _make_store(self) -> Any:
        store = store_mod.HomeKeeperStore(self.hass)
        self.ids = {}
        for name, binding in _BINDINGS.items():
            sensor = {"entity_id": METER, **copy.deepcopy(binding)}
            task = await store.add_task(
                {"name": name, "recurrence_type": "sensor", "sensor": sensor}
            )
            self.ids[name] = task["id"]
        return store

    def restart(self, *, reload: bool = False) -> None:
        """A watcher that remembers nothing, or the edge state after a reload."""

        async def start() -> None:
            if not reload:
                self.hass.data.clear()
            coordinator = types.SimpleNamespace(
                store=self.store, declarative_sync=None, async_request_refresh=None
            )
            entry: Any = types.SimpleNamespace(entry_id="e1")
            self.watcher = sensor_watcher.SensorTaskWatcher(
                self.hass, entry, coordinator
            )
            await self.watcher.async_baseline()

        self._run(start)

    def task(self, name: str) -> dict[str, Any]:
        return self.store.get_tasks()[self.ids[name]]

    def report(self, value: Any, *, total: Any = None) -> None:
        """The entity reports *value*, and the watcher did not see it yet."""
        if total is None:
            old = self.states.get(METER)
            total = old.attributes["total"] if old else 100
        self.states[METER] = types.SimpleNamespace(
            state=str(value),
            attributes={"total": total},
            last_updated=self.now,
            last_reported=self.now,
        )

    def tick(self, entity_ids: list[str] | None = None) -> None:
        """1 pass, for all tasks or for the tasks of *entity_ids*."""
        if entity_ids is None or METER in entity_ids:
            self._note_condition()
        self._run(
            lambda: self.watcher.async_evaluate(refresh=False, entity_ids=entity_ids)
        )

    def _note_condition(self) -> None:
        """Since when the condition of each threshold task is true, with no code of
        Home Keeper. A gap does not count for a due task, which stays due. Nobody
        watches a task that is switched off."""
        state = self.states[METER].state
        for name in ("limit", "hold"):
            task = self.task(name)
            cfg = task["sensor"]
            if not task["enabled"]:
                self.true_since[name] = None
                continue
            if state == "unavailable":
                if not task["next_due"]:
                    self.true_since[name] = None
            elif not _COMPARE[cfg["comparison"]](float(state), cfg["value"]):
                self.true_since[name] = None
            elif not self.true_since.get(name):
                self.true_since[name] = self.now

    def preview(
        self, value: float, attribute: str | None = None
    ) -> dict[str, dict[str, Any]]:
        """The row of each task, by name."""
        before = copy.deepcopy(
            (self.store.get_tasks(), self.watcher._edge, self.watcher._usage_reset)
        )

        async def ask() -> Any:
            return self.watcher.preview_meter(METER, attribute, value)

        reply = self._run(ask)
        # It changes nothing.
        assert before == (
            self.store.get_tasks(),
            self.watcher._edge,
            self.watcher._usage_reset,
        )
        state = self.task("state")
        named = attribute is None and state["enabled"]
        assert reply["others"] == (
            [{"id": state["id"], "name": "state"}] if named else []
        )
        rows = {row["task"]["name"]: row for row in reply["tasks"]}
        assert set(rows) == (
            {"attribute"} if attribute else set(_BINDINGS) - {"attribute", "state"}
        )
        return rows

    def set(
        self,
        value: float,
        *,
        attribute: str | None = None,
        entity_ids: list[str] | None = None,
    ) -> dict[str, dict[str, Any]]:
        """Preview *value*, set it, run a pass, and compare the 2."""
        self.now += timedelta(seconds=1)
        rows = self.preview(value, attribute)
        before = {name: copy.deepcopy(self.task(name)) for name in rows}
        if attribute:
            self.report(self.states[METER].state, total=value)
        else:
            self.report(value)
        self.tick(entity_ids)
        for name, row in rows.items():
            self.compare(row, before[name], self.task(name), value)
        return rows

    def compare(self, row: dict, before: dict, after: dict, value: float) -> None:
        """The *row* of the preview says what changed from *before* to *after*."""
        was, due = before["next_due"] is not None, after["next_due"] is not None
        done = len(after["completions"]) - len(before["completions"])
        start = before["sensor"].get("baseline")
        moved = after["sensor"].get("baseline") != start
        # was due, is due, completions
        change = (was, due, done)
        assert change in {
            "due": [(False, True, 0)],
            "complete": [(True, False, 1)],
            "wait": [(True, False, 0)],
            # An edit with no reading can leave a shorter wait to a due task.
            "hold": [(False, False, 0), (True, False, 0)],
            "none": [(False, False, 0), (True, True, 0)],
        }.get(row["result"], [(False, False, 0)])
        again = moved and start is not None and not was
        assert (row["result"] == "restart") == again
        if row["result"] == "low":
            assert value < start
        if not before["enabled"]:
            assert row["result"] == "none"
            assert after == before
            return
        if before["sensor"]["mode"] == "usage":
            assert row["used"] == max(0, value - after["sensor"]["baseline"])
            self.usage_model(row, before)
        if row["result"] == "due" and before["sensor"].get("for_seconds"):
            since = self.true_since[before["name"]]
            assert since is not None
            held = self.now.astimezone(UTC) - since.astimezone(UTC)
            assert held.total_seconds() >= before["sensor"]["for_seconds"]
        if row["hold_seconds"] is not None:
            assert 0 < row["hold_seconds"] <= before["sensor"]["for_seconds"]

    def usage_model(self, row: dict, before: dict) -> None:
        """When a dormant usage task comes due, with no code of Home Keeper."""
        cfg = before["sensor"]
        if before["next_due"] or row["result"] in ("low", "restart"):
            return
        used = row["used"] >= cfg["target"]
        late = False
        if cfg.get("also_every"):
            entries = [*before["completions"], *(before.get("skips") or [])]
            stamps = [datetime.fromisoformat(e["ts"]) for e in entries]
            since = max(stamps or [datetime.fromisoformat(before["created"])])
            late = self.now >= _later(since.astimezone(ZONE), cfg["also_every"])
        either = cfg.get("combinator") != "all"
        want = (used or late) if either else (used and late)
        assert (row["result"] == "due") == want
        assert (row["result"] == "time") == (used and not want)


def _later(when: datetime, every: dict[str, Any]) -> datetime:
    """The end of the time limit, on the clock of the home."""
    if every["unit"] == "months":
        return _a_month_later(when)
    days = {"weeks": 7, "days": 1}[every["unit"]] * every["interval"]
    return when + timedelta(days=days)


def _a_month_later(when: datetime) -> datetime:
    """The same day and time in the next month, or the last day of that month."""
    first = (when.replace(day=1) + timedelta(days=32)).replace(day=1)
    last = (first + timedelta(days=32)).replace(day=1) - timedelta(days=1)
    return first.replace(day=min(when.day, last.day))


class MeterPreviews(RuleBasedStateMachine):
    def __init__(self) -> None:
        super().__init__()
        self.home = _Home()

    @rule(value=_VALUES, only=st.booleans())
    def set_the_meter(self, value, only):
        """A pass for all tasks, or the pass that a state change starts."""
        self.home.set(value, entity_ids=[METER] if only else None)

    @rule(value=_VALUES)
    def set_the_attribute(self, value):
        """Also a new report of the state, which did not change."""
        if self.home.states[METER].state != "unavailable":
            self.home.set(value, attribute="total")

    @rule()
    def pass_for_another_entity(self):
        home = self.home
        before = copy.deepcopy(home.store.get_tasks())
        home.now += timedelta(seconds=1)
        home.tick(["sensor.other"])
        assert home.store.get_tasks() == before

    @rule(value=_VALUES, wait=st.sampled_from([0, 1, HOLD - 1, HOLD]))
    def cross_and_wait(self, value, wait):
        """A hold ends at the second that the preview says, and not before."""
        home = self.home
        row = home.set(value)["hold"]
        home.now += timedelta(seconds=wait)
        home.tick()
        if row["result"] == "hold":
            due = home.task("hold")["next_due"] is not None
            assert row["hold_seconds"] is not None
            assert due == (wait >= row["hold_seconds"])

    @rule()
    def unavailable(self):
        self.home.now += timedelta(seconds=1)
        self.home.report("unavailable")
        self.home.tick()

    @rule(minutes=st.sampled_from([1, 60, *(d * 24 * 60 for d in (1, 10, 14, 27))]))
    def time_passes(self, minutes):
        self.home.now += timedelta(minutes=minutes)
        self.home.tick()

    @rule(name=_NAMES)
    def done(self, name):
        home = self.home
        home.now += timedelta(seconds=1)
        home._run(lambda: home.store.complete_task(home.ids[name]))

    @rule(name=_NAMES)
    def triggered_by_a_person(self, name):
        home = self.home
        home.now += timedelta(seconds=1)
        home._run(lambda: home.store.trigger_task(home.ids[name]))

    def edit(self, name, **fields):
        home = self.home
        sensor = {**home.task(name)["sensor"], **fields}
        home.now += timedelta(seconds=1)
        home._run(lambda: home.store.update_task(home.ids[name], {"sensor": sensor}))

    @rule(name=_NAMES, limit=st.sampled_from([50, 100, 200]))
    def edit_the_limit(self, name, limit):
        mode = _BINDINGS[name]["mode"]
        if mode in ("usage", "threshold"):
            self.edit(name, **{"target" if mode == "usage" else "value": limit})

    @rule(name=_THRESHOLDS, comparison=st.sampled_from(list(_COMPARE)))
    def edit_the_comparison(self, name, comparison):
        self.edit(name, comparison=comparison)

    @rule(name=_THRESHOLDS, seconds=st.sampled_from([0, 60, HOLD]))
    def edit_the_hold(self, name, seconds):
        self.edit(name, for_seconds=seconds)

    @rule(name=_NAMES)
    def skip(self, name):
        home = self.home
        home.now += timedelta(seconds=1)
        home._run(lambda: home.store.skip_task(home.ids[name]))

    @rule(name=_NAMES, hours=st.sampled_from([1, 48]))
    def snooze(self, name, hours):
        home = self.home
        if home.task(name)["next_due"]:
            home.now += timedelta(seconds=1)
            until = home.now + timedelta(hours=hours)
            home._run(lambda: home.store.snooze_task(home.ids[name], until))

    @rule(name=_NAMES, start=_VALUES)
    def set_the_start_of_the_count(self, name, start):
        home = self.home
        if _BINDINGS[name]["mode"] == "usage":
            home.now += timedelta(seconds=1)
            home._run(
                lambda: home.store.set_sensor_baseline(
                    home.ids[name], start, silent=False
                )
            )

    @rule(name=_NAMES, enabled=st.booleans())
    def switch(self, name, enabled):
        home = self.home
        home.now += timedelta(seconds=1)
        home._run(lambda: home.store.update_task(home.ids[name], {"enabled": enabled}))

    @rule(reload=st.booleans())
    def restart(self, reload):
        self.home.restart(reload=reload)


MeterPreviews.TestCase.settings = settings(
    # Fixed in CI. `HK_STATEFUL_EXAMPLES` lets a developer search longer by hand.
    max_examples=int(os.environ.get("HK_STATEFUL_EXAMPLES", "300")),
    stateful_step_count=30,
    deadline=None,
    # `HK_STATEFUL_SEARCH=1` draws new sequences on each run for a long search.
    derandomize=not os.environ.get("HK_STATEFUL_SEARCH"),
    database=None,
)
TestMeterPreviews = MeterPreviews.TestCase


def _results(rows: dict[str, dict[str, Any]], *names: str) -> list[str]:
    return [rows[name]["result"] for name in names]


def test_a_second_low_value_starts_the_count_again_and_a_high_one_does_not():
    home = _Home()
    assert _results(home.set(50), "plain") == ["low"]
    assert _results(home.set(150), "plain") == ["none"]
    assert _results(home.set(50), "plain") == ["low"]
    assert _results(home.set(60), "plain") == ["restart"]
    rows = home.set(159)
    assert (rows["plain"]["result"], rows["plain"]["used"]) == ("none", 99)
    assert _results(home.set(160), "plain") == ["due"]


def test_a_low_value_with_a_drop_of_the_entity_between_is_still_the_second_one():
    home = _Home()
    home.set(50)
    home.report("unavailable")
    home.tick()
    assert _results(home.set(60), "plain") == ["restart"]


def test_a_hold_that_ends_early_and_one_that_goes_on():
    home = _Home()
    row = home.set(200)["hold"]
    assert (row["result"], row["hold_seconds"]) == ("hold", HOLD)
    home.now += timedelta(seconds=399)
    # The condition stays true, so the time that passed counts.
    row = home.set(250)["hold"]
    assert (row["result"], row["hold_seconds"]) == ("hold", HOLD - 400)
    assert _results(home.set(150), "hold") == ["none"]
    row = home.set(250)["hold"]
    assert (row["result"], row["hold_seconds"]) == ("hold", HOLD)


def test_a_hold_goes_on_after_a_reload_and_starts_again_after_a_restart():
    home = _Home()
    home.set(200)
    home.now += timedelta(seconds=99)
    home.restart(reload=True)
    assert home.set(200)["hold"]["hold_seconds"] == HOLD - 100
    home.restart()
    assert _results(home.set(200), "hold") == ["none"]


def test_a_due_task_done_while_the_condition_is_true_waits_for_a_new_crossing():
    home = _Home()
    assert _results(home.set(200), "limit") == ["due"]
    home._run(lambda: home.store.complete_task(home.ids["limit"]))
    assert _results(home.set(201), "limit") == ["none"]
    assert _results(home.set(150), "limit") == ["none"]
    assert _results(home.set(200), "limit") == ["due"]


def test_the_first_value_after_an_edit_with_no_reading_decides():
    home = _Home()
    home.set(200)
    home.report("unavailable")
    home.tick()
    sensor = {**home.task("limit")["sensor"], "value": 300}
    home._run(lambda: home.store.update_task(home.ids["limit"], {"sensor": sensor}))
    assert _results(home.set(299), "limit") == ["wait"]


def test_a_value_after_a_restart_with_no_reading_is_a_baseline():
    home = _Home()
    home.report("unavailable")
    home.restart()
    assert _results(home.set(200), "limit") == ["none"]
    # With a reading from before the gap, the same value makes the task due.
    home = _Home()
    home.tick()
    home.report("unavailable")
    home.tick()
    assert _results(home.set(200), "limit") == ["due"]


@pytest.mark.parametrize(
    ("day", "hour", "result"),
    [(28, 23, "time"), (28, 23.5, "due"), (27, 23.5, "time")],
)
def test_the_month_limit_ends_on_the_last_day_in_the_zone_of_home_assistant(
    day, hour, result
):
    # Made on 30 January at 23:30 in New York, which is 31 January in UTC.
    home = _Home()
    made = home.task("both")
    made["created"] = START.astimezone(UTC).isoformat()
    home.now = datetime(2026, 2, day, tzinfo=ZONE) + timedelta(hours=hour)
    rows = home.preview(200)
    assert _results(rows, "both") == [result]
    assert rows["both"]["time_due"] == "2026-02-28T23:30:00-05:00"
