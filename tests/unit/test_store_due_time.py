"""The store side of the set due time for floating tasks (#438).

The pure rules are in ``test_recurrence_due_time.py``. This file checks that the store
passes the set due time on: to a completion, a skip and a snooze, and to the stored
dates when setup applies the option. It uses the fake ``Store`` and ``hass`` of
``test_store_consumable.py``.
"""

from __future__ import annotations

from datetime import datetime, time, timedelta

import pytest
from test_store_consumable import NOW, TZ, _FakeHass, _FakeStore, _run, store_mod

EIGHT = time(8, 0)
UPDATED = "home_keeper_task_updated"


@pytest.fixture
def store():
    """A store with no records, its ``Store`` replaced by the fake."""
    prior = store_mod.Store
    store_mod.Store = _FakeStore
    try:
        yield store_mod.HomeKeeperStore(_FakeHass())
    finally:
        store_mod.Store = prior


def at(y, m, d, hh=0, mm=0):
    return datetime(y, m, d, hh, mm, tzinfo=TZ)


def _floating(store, **extra):
    data = {"name": "Furnace filter", "interval": 90, "unit": "days", **extra}
    return _run(store.add_task(data))


def test_apply_due_time_moves_future_floating_dates_once(store):
    task = _floating(store, last_completed=at(2026, 6, 1, 22, 42).isoformat())
    assert task["next_due"] == at(2026, 8, 30, 22, 42).isoformat()
    saves = store._store.saves

    _run(store.async_apply_due_time(EIGHT))

    assert store._tasks[task["id"]]["next_due"] == at(2026, 8, 30, 8).isoformat()
    assert store._store.saves == saves + 1
    assert [e["changed_fields"] for e in store._hass.bus.of(UPDATED)] == [["next_due"]]

    # A second apply finds nothing to move: no save, no event.
    _run(store.async_apply_due_time(EIGHT))
    assert store._store.saves == saves + 1
    assert len(store._hass.bus.of(UPDATED)) == 1


def test_apply_completion_mode_moves_nothing(store):
    task = _floating(store, last_completed=at(2026, 6, 1, 22, 42).isoformat())
    saves = store._store.saves
    _run(store.async_apply_due_time(None))
    assert store._tasks[task["id"]]["next_due"] == at(2026, 8, 30, 22, 42).isoformat()
    assert store._store.saves == saves


def test_the_return_to_completion_mode_gives_the_old_time_back(store):
    task = _floating(store, last_completed=at(2026, 6, 1, 22, 42).isoformat())
    _run(store.async_apply_due_time(EIGHT))
    _run(store.async_apply_due_time(None))
    assert store._tasks[task["id"]]["next_due"] == at(2026, 8, 30, 22, 42).isoformat()
    changed = [e["changed_fields"] for e in store._hass.bus.of(UPDATED)]
    assert changed == [["next_due"], ["next_due"]]


def test_a_snooze_does_not_end_early_at_the_set_time(store):
    task = _floating(store, last_completed=at(2026, 6, 1, 22, 42).isoformat())
    until = at(2026, 6, 20, 18)
    _run(store.snooze_task(task["id"], until))
    _run(store.async_apply_due_time(EIGHT))
    assert store._tasks[task["id"]]["next_due"] == until.isoformat()


def test_new_task_is_due_now_and_a_seeded_task_snaps(store):
    _run(store.async_apply_due_time(EIGHT))
    assert _floating(store)["next_due"] == NOW.isoformat()
    seeded = _floating(store, last_completed=at(2026, 6, 1, 22, 42).isoformat())
    assert seeded["next_due"] == at(2026, 8, 30, 8).isoformat()


def test_completion_and_skip_use_the_set_due_time(store):
    _run(store.async_apply_due_time(EIGHT))
    task = _floating(store)
    done = _run(store.complete_task(task["id"]))
    assert done["next_due"] == (NOW + timedelta(days=90)).replace(hour=8).isoformat()
    skipped = _run(store.skip_task(task["id"]))
    assert skipped["next_due"] == done["next_due"]


def test_snooze_rounds_up_to_the_set_due_time(store):
    _run(store.async_apply_due_time(EIGHT))
    task = _floating(store)
    snoozed = _run(store.snooze_task(task["id"], at(2026, 6, 13, 22)))
    assert snoozed["next_due"] == at(2026, 6, 14, 8).isoformat()
    snoozed = _run(store.snooze_task(task["id"], at(2026, 6, 20, 6)))
    assert snoozed["next_due"] == at(2026, 6, 20, 8).isoformat()


def test_snooze_of_a_fixed_task_keeps_its_time(store):
    _run(store.async_apply_due_time(EIGHT))
    task = _run(
        store.add_task(
            {
                "name": "Bins",
                "recurrence_type": "fixed",
                "freq": "WEEKLY",
                "interval": 1,
                "anchor": at(2026, 6, 1, 19).isoformat(),
            }
        )
    )
    snoozed = _run(store.snooze_task(task["id"], at(2026, 6, 20, 22)))
    assert snoozed["next_due"] == at(2026, 6, 20, 22).isoformat()


def test_due_today_stays_now(store):
    _run(store.async_apply_due_time(EIGHT))
    task = _floating(store, last_completed=at(2026, 6, 1, 22, 42).isoformat())
    moved = _run(store.set_due_today(task["id"]))
    assert moved["next_due"] == NOW.isoformat()


def test_due_today_on_an_overdue_task_sends_no_second_overdue_push(store):
    """A service call of due today on an overdue task keeps the overdue date.

    The panel and the card do not offer due today on a task that is due. A service
    call moved the date to now, and the next refresh read the new date as a new
    overdue crossing: a second overdue push for a task that had one already.
    """
    import hk_transitions as transitions

    task = _floating(store, last_completed=at(2026, 3, 1, 9).isoformat())
    overdue_since = task["next_due"]
    assert datetime.fromisoformat(overdue_since) < NOW
    _, state = transitions.detect_transitions({}, dict(store._tasks), now=NOW)
    assert state[task["id"]]["overdue_fired"] is True
    saves = store._store.saves

    kept = _run(store.set_due_today(task["id"]))

    assert kept["next_due"] == overdue_since
    assert store._store.saves == saves
    assert store._hass.bus.of("home_keeper_task_due_today_set") == []
    fired, _ = transitions.detect_transitions(state, dict(store._tasks), now=NOW)
    assert transitions.auto_crossings(state, fired) == []


# ── an event has the due date that the store keeps ───────────────────────────


def _wear(last_replaced):
    return {
        "id": "p1",
        "name": "Filter",
        "type": "wear",
        "replace_interval": 90,
        "replace_unit": "days",
        "last_replaced": last_replaced,
    }


def _furnace(store, **extra):
    """An appliance with 1 wear item, and the task of that item."""
    data = {"name": "Furnace", "parts": [_wear("2026-05-01")], **extra}
    asset = _run(store.add_asset(data))
    _run(store.reconcile_part_tasks())
    return asset, next(iter(store._tasks))


def _edit(store, asset, parts):
    _run(store.update_asset(asset["id"], {"parts": parts}))


def _owner_edit(store, asset, parts):
    _run(store.update_managed_asset(asset["id"], parts=parts))


def _import(store, asset, parts):
    record = {**asset, "parts": parts}
    _run(
        store.async_import_records(
            assets_to_write=[(asset["id"], record, False)], tasks_to_write=[]
        )
    )


@pytest.mark.parametrize(
    ("write", "extra"),
    [
        (_edit, {}),
        (_owner_edit, {"managed_by": {"integration": "glue", "display_name": "Glue"}}),
        (_import, {}),
    ],
)
def test_the_event_of_a_new_replacement_date_has_the_set_due_time(store, write, extra):
    """The event said 00:00, and the reconcile after it stored 08:00 with no event."""
    _run(store.async_apply_due_time(EIGHT))
    asset, task_id = _furnace(store, **extra)
    part = {**asset["parts"][0], "last_replaced": "2026-06-01"}

    write(store, asset, [part])

    [event] = store._hass.bus.of(UPDATED)
    assert event["changed_fields"] == ["last_completed", "next_due"]
    assert event["next_due"] == at(2026, 8, 30, 8).isoformat()
    _run(store.reconcile_part_tasks())
    assert store._tasks[task_id]["next_due"] == event["next_due"]


def test_an_overdue_new_replacement_date_has_the_set_due_time(store):
    _run(store.async_apply_due_time(EIGHT))
    asset, task_id = _furnace(store)

    _edit(store, asset, [{**asset["parts"][0], "last_replaced": "2026-01-01"}])

    [event] = store._hass.bus.of(UPDATED)
    assert event["next_due"] == at(2026, 4, 1, 8).isoformat()
    assert store._tasks[task_id]["next_due"] == event["next_due"]


@pytest.mark.parametrize("is_new", [True, False])
def test_the_event_of_an_imported_task_has_the_set_due_time(store, is_new):
    """``transfer`` builds its records with no set time."""
    _run(store.async_apply_due_time(EIGHT))
    task = _floating(store, last_completed=at(2026, 5, 1, 9).isoformat())
    done = at(2026, 6, 1, 22, 42)
    record = {
        **task,
        "name": "Furnace filter, 16x25",
        "last_completed": done.isoformat(),
        "next_due": (done + timedelta(days=90)).isoformat(),
    }
    if is_new:
        store._tasks.clear()
        store._hass.bus.fired.clear()

    _run(
        store.async_import_records(
            assets_to_write=[], tasks_to_write=[(task["id"], record, is_new)]
        )
    )

    [event] = store._hass.bus.of("home_keeper_task_created" if is_new else UPDATED)
    assert event["next_due"] == at(2026, 8, 30, 8).isoformat()
    assert store._tasks[task["id"]]["next_due"] == event["next_due"]
