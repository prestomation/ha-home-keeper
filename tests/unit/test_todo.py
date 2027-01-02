"""Unit tests for the to-do entity's dormancy projection (``todo.py``).

The to-do entity is a thin projection over the task store, but it imports Home
Assistant (``TodoItem``/``CoordinatorEntity``/``dt_util``). Like ``test_calendar.py``
we load ``todo.py`` under the synthetic ``hk`` package used by the other pure unit
tests (see ``tests/conftest.py``), over the shared HA stub tree in ``ha_stubs.py``,
and drive it against an in-memory coordinator/store. The real store/entity wiring
is exercised by the integration suite.

What's pinned here is the dormancy rule (#221): a task with no ``next_due`` whose
kind goes dormant — a completed do-once task, an unarmed triggered/sensor task — is
off the list entirely, because the entity only ever emits ``NEEDS_ACTION`` items and
an undated one can never be cleared.
"""

from __future__ import annotations

import asyncio
import importlib.util
import sys
import types
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest
from ha_stubs import install_ha_stubs
from hk_pass_memo import PassMemo

_COMPONENT_DIR = (
    Path(__file__).resolve().parent.parent.parent / "custom_components" / "home_keeper"
)

TZ = timezone(timedelta(hours=-4))
DUE = datetime(2026, 7, 15, 9, 0, tzinfo=TZ)


def _load_todo() -> types.ModuleType:
    """Load ``todo.py`` as ``hk.todo`` so its relative imports resolve."""
    if "hk.todo" in sys.modules:
        return sys.modules["hk.todo"]
    install_ha_stubs()
    # ``from .coordinator import HomeKeeperCoordinator`` — the real module pulls in
    # HA/store; the entity only needs the name for typing, so stub it if no other
    # suite has already registered one (test_coordinator_purge.py loads the real one).
    if "hk.coordinator" not in sys.modules:
        coord = types.ModuleType("hk.coordinator")
        coord.HomeKeeperCoordinator = type("HomeKeeperCoordinator", (), {})
        sys.modules["hk.coordinator"] = coord
    spec = importlib.util.spec_from_file_location(
        "hk.todo", str(_COMPONENT_DIR / "todo.py")
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["hk.todo"] = module
    spec.loader.exec_module(module)
    return module


todo = _load_todo()
TodoItem = sys.modules["homeassistant.components.todo"].TodoItem
TodoItemStatus = sys.modules["homeassistant.components.todo"].TodoItemStatus
HomeAssistantError = sys.modules["homeassistant.exceptions"].HomeAssistantError


class FakeStore:
    """The slice of ``store.py`` the entity touches, recording what it was asked.

    Private to this suite: the entity reads one task at a time, completes without
    an origin, and renames — it shares no method signature with the store double
    the to-do sync drivers run against.
    """

    def __init__(self, tasks: dict) -> None:
        self._tasks = tasks
        self.completed: list[str] = []
        self.updated: list[tuple[str, dict]] = []
        self.raise_on_complete: Exception | None = None
        self.raise_on_update: Exception | None = None

    def get_task(self, task_id: str):
        return self._tasks.get(task_id)

    async def complete_task(self, task_id: str):
        # The real store raises KeyError for an unknown id *before* recording
        # anything (store.complete_task), so mirror that order here.
        if task_id not in self._tasks:
            raise KeyError(task_id)
        if self.raise_on_complete is not None:
            raise self.raise_on_complete
        self.completed.append(task_id)
        return self._tasks[task_id]

    async def update_task(self, task_id: str, updates: dict):
        if self.raise_on_update is not None:
            raise self.raise_on_update
        self.updated.append((task_id, updates))
        self._tasks[task_id] = {**self._tasks[task_id], **updates}
        return self._tasks[task_id]


def _entity(*tasks: dict):
    """Build a to-do entity over an in-memory coordinator/store (no __init__)."""
    by_id = {task["id"]: task for task in tasks}
    entity = object.__new__(todo.HomeKeeperTodoListEntity)
    store = FakeStore(by_id)
    calls: list[str] = []

    def _record(marker: str):
        async def _call():
            calls.append(marker)

        return _call

    def _reload(entry_id: str):
        calls.append(f"reload {entry_id}")

    hass = types.SimpleNamespace(
        config_entries=types.SimpleNamespace(async_reload=_reload),
        async_create_task=lambda job: calls.append(f"task: {job}"),
    )
    entity.coordinator = types.SimpleNamespace(
        data=by_id,
        memo=PassMemo(),
        store=store,
        hass=hass,
        entry=types.SimpleNamespace(entry_id="entry1"),
        async_settle_buy_tasks=_record("settle"),
        async_request_refresh=_record("refresh"),
        async_refresh_entities=_record("refresh entities"),
    )
    return entity, store, calls


def _task(task_id: str, rec_type: str, **over) -> dict:
    task = {
        "id": task_id,
        "name": f"Task {task_id}",
        "recurrence_type": rec_type,
        "next_due": None,
        "enabled": True,
    }
    task.update(over)
    return task


def _uids(entity) -> list[str]:
    return [item.uid for item in entity.todo_items]


# --- todo_items: the dormancy projection ------------------------------------


def test_completed_one_off_is_dropped() -> None:
    """#221: a do-once task that's done is dormant, so it leaves the list."""
    entity, _store, _calls = _entity(
        _task("done", "one-off", last_completed="2026-06-16T10:00:00-04:00")
    )
    assert _uids(entity) == []


def test_armed_one_off_is_listed_with_its_due_date() -> None:
    entity, _store, _calls = _entity(
        _task(
            "armed",
            "one-off",
            name="Renew passport",
            next_due=DUE.isoformat(),
            notes="bring photos",
        )
    )
    (item,) = entity.todo_items
    assert item.uid == "armed"
    assert item.summary == "Renew passport"
    assert item.status is TodoItemStatus.NEEDS_ACTION
    assert item.due == date(2026, 7, 15)
    assert item.description == "bring photos"


def test_the_steps_do_not_change_the_text_of_an_item() -> None:
    """#658: an edit of the item writes its text to the notes."""
    steps = [{"id": "a", "text": "Drain", "done": True}]
    over = {"next_due": DUE.isoformat()}
    entity, _store, _calls = _entity(
        _task("noted", "floating", notes="Use the ladder", steps=steps, **over),
        _task("bare", "floating", notes="", steps=steps, **over),
    )
    text = {item.uid: (item.summary, item.description) for item in entity.todo_items}
    assert text == {
        "noted": ("Task noted", "Use the ladder"),
        "bare": ("Task bare", None),
    }


# --- todo_items: the due date is a *local* calendar date (#250) ---------------


def _local_tz(monkeypatch, offset_hours: int) -> None:
    """Pin the entity's idea of "local" to a fixed offset, for one test.

    Swaps the ``dt_util`` reference on ``hk.todo`` rather than reaching into Home
    Assistant's own ``dt_util.DEFAULT_TIME_ZONE``. That global is owned by the test
    framework: ``pytest-homeassistant``'s ``verify_cleanup`` fixture
    asserts it is still UTC at teardown, and it tears down *before* monkeypatch undoes
    a patch, so setting it errors every test that does — visible only in the CI lane
    that installs real Home Assistant. Patching the module attribute keeps the whole
    substitution inside ``todo.py``'s namespace, so this behaves the same either way.

    What it pins is the unit-level contract: the entity must ask ``as_local`` for the
    zone before taking a date. That the real ``as_local`` resolves HA's configured zone
    is Home Assistant's business, asserted end-to-end by the integration suite.
    """
    zone = timezone(timedelta(hours=offset_hours))
    real = todo.dt_util
    monkeypatch.setattr(
        todo,
        "dt_util",
        types.SimpleNamespace(
            parse_datetime=real.parse_datetime,
            as_local=lambda value: value.astimezone(zone),
        ),
    )


def test_due_date_is_taken_in_home_assistants_timezone(monkeypatch) -> None:
    """#250: a ``+00:00`` next_due at local midnight showed the previous day.

    The reporter's own numbers, on Europe/London in BST. Their task's last completion
    was entered through the panel's date picker, which sends local midnight expressed
    in UTC, so ``next_due`` landed on ``+00:00``. Taking ``.date()`` in that offset
    read the 26th while the panel and ``list_tasks`` both read the 27th.
    """
    _local_tz(monkeypatch, 1)
    entity, _store, _calls = _entity(
        _task("vacuum", "floating", next_due="2026-08-26T23:00:00+00:00")
    )
    (item,) = entity.todo_items
    assert item.due == date(2026, 8, 27)


def test_due_date_shifts_back_when_local_trails_the_stored_offset(monkeypatch) -> None:
    """The opposite direction, so the conversion cannot pass by doing nothing.

    ``2026-07-15T01:00:00+01:00`` is 2026-07-14 20:00 in a UTC-4 zone, so the local
    date is the 14th even though the stored string opens with the 15th. A fix that
    only ever moved dates forward, or that read the stored offset again, fails here.
    """
    _local_tz(monkeypatch, -4)
    entity, _store, _calls = _entity(
        _task("filter", "floating", next_due="2026-07-15T01:00:00+01:00")
    )
    (item,) = entity.todo_items
    assert item.due == date(2026, 7, 14)


def test_due_date_is_unchanged_when_the_offset_already_matches_local(
    monkeypatch,
) -> None:
    """A next_due already written in the local offset keeps its date.

    This is the majority case — a completion made "now" is stored with HA's own
    offset — and it is why the bug hid for so long: those tasks were always right.
    """
    _local_tz(monkeypatch, 1)
    entity, _store, _calls = _entity(
        _task("live", "floating", next_due="2026-08-27T00:00:00+01:00")
    )
    (item,) = entity.todo_items
    assert item.due == date(2026, 8, 27)


def test_skipped_one_off_is_dropped() -> None:
    """A skipped do-once task is dormant too — no last_completed, still gone."""
    entity, _store, _calls = _entity(_task("skipped", "one-off"))
    assert _uids(entity) == []


def test_recurring_task_stays_listed_after_a_completion() -> None:
    """The skip keys on dormancy, not on "has been completed"."""
    entity, _store, _calls = _entity(
        _task(
            "float",
            "floating",
            next_due=DUE.isoformat(),
            last_completed="2026-06-16T10:00:00-04:00",
        )
    )
    assert _uids(entity) == ["float"]


def test_undated_recurring_task_stays_listed() -> None:
    """Only the dormant *kinds* are dropped: a floating task with no next_due is
    malformed data, and hiding it would make it unreachable from the card."""
    entity, _store, _calls = _entity(_task("float", "floating"))
    assert _uids(entity) == ["float"]


def test_disabled_task_is_dropped() -> None:
    entity, _store, _calls = _entity(
        _task("off", "floating", next_due=DUE.isoformat(), enabled=False)
    )
    assert _uids(entity) == []


@pytest.mark.parametrize("rec_type", ["triggered", "sensor"])
def test_dormant_triggered_and_sensor_stay_dropped(rec_type: str) -> None:
    entity, _store, _calls = _entity(_task("dormant", rec_type))
    assert _uids(entity) == []


@pytest.mark.parametrize("rec_type", ["triggered", "sensor"])
def test_armed_triggered_and_sensor_are_listed(rec_type: str) -> None:
    entity, _store, _calls = _entity(_task("armed", rec_type, next_due=DUE.isoformat()))
    assert _uids(entity) == ["armed"]


# --- async_update_todo_item: completion routing ------------------------------


def test_completing_an_already_completed_one_off_is_ignored() -> None:
    """A second check-off must not duplicate the record of work done once (#221)."""
    task = _task("done", "one-off", last_completed="2026-06-16T10:00:00-04:00")
    entity, store, calls = _entity(task)
    asyncio.run(
        entity.async_update_todo_item(
            TodoItem(uid="done", summary=task["name"], status=TodoItemStatus.COMPLETED)
        )
    )
    assert store.completed == []
    assert calls == []


def test_completing_an_armed_one_off_completes_it() -> None:
    task = _task("armed", "one-off", next_due=DUE.isoformat())
    entity, store, calls = _entity(task)
    asyncio.run(
        entity.async_update_todo_item(
            TodoItem(uid="armed", summary=task["name"], status=TodoItemStatus.COMPLETED)
        )
    )
    assert store.completed == ["armed"]
    assert calls == ["settle"]


def test_completing_a_skipped_one_off_still_completes_it() -> None:
    """Dormant but never completed: the guard is about duplicates, not dormancy."""
    task = _task("skipped", "one-off")
    entity, store, _calls = _entity(task)
    asyncio.run(
        entity.async_update_todo_item(
            TodoItem(
                uid="skipped", summary=task["name"], status=TodoItemStatus.COMPLETED
            )
        )
    )
    assert store.completed == ["skipped"]


def test_completing_a_recurring_task_still_completes_it() -> None:
    task = _task(
        "float",
        "floating",
        next_due=DUE.isoformat(),
        last_completed="2026-06-16T10:00:00-04:00",
    )
    entity, store, _calls = _entity(task)
    asyncio.run(
        entity.async_update_todo_item(
            TodoItem(uid="float", summary=task["name"], status=TodoItemStatus.COMPLETED)
        )
    )
    assert store.completed == ["float"]


def test_completing_an_unknown_uid_still_reaches_the_store() -> None:
    """Hoisting the get_task lookup must not swallow an unknown id.

    ``task`` is now bound before the COMPLETED branch, so ``None`` has to keep
    falling through to the store — which raises, as it did before the hoist.
    """
    entity, store, calls = _entity(_task("float", "floating", next_due=DUE.isoformat()))
    with pytest.raises(KeyError):
        asyncio.run(
            entity.async_update_todo_item(
                TodoItem(uid="ghost", summary="x", status=TodoItemStatus.COMPLETED)
            )
        )
    assert store.completed == []
    assert calls == []


def test_item_without_a_uid_is_ignored() -> None:
    entity, store, calls = _entity(_task("float", "floating", next_due=DUE.isoformat()))
    asyncio.run(
        entity.async_update_todo_item(
            TodoItem(uid=None, summary="x", status=TodoItemStatus.COMPLETED)
        )
    )
    assert store.completed == []
    assert store.updated == []
    assert calls == []


def test_completion_rejected_by_the_store_surfaces_as_ha_error() -> None:
    """A problem-synced task is rejected by the store; the card shows the reason."""
    task = _task("synced", "triggered", next_due=DUE.isoformat())
    entity, store, _calls = _entity(task)
    store.raise_on_complete = todo.TaskValidationError("clear the problem first")
    with pytest.raises(HomeAssistantError):
        asyncio.run(
            entity.async_update_todo_item(
                TodoItem(
                    uid="synced", summary=task["name"], status=TodoItemStatus.COMPLETED
                )
            )
        )


# --- async_update_todo_item: rename/notes path -------------------------------


def test_renaming_an_item_persists_and_refreshes() -> None:
    """The hoisted get_task lookup must leave the NEEDS_ACTION branch intact."""
    task = _task("float", "floating", next_due=DUE.isoformat(), notes="old")
    entity, store, calls = _entity(task)
    asyncio.run(
        entity.async_update_todo_item(
            TodoItem(
                uid="float",
                summary="New name",
                description="new",
                status=TodoItemStatus.NEEDS_ACTION,
            )
        )
    )
    assert store.updated == [("float", {"name": "New name", "notes": "new"})]
    assert calls == ["refresh"]


def test_unchanged_item_writes_nothing() -> None:
    task = _task("float", "floating", next_due=DUE.isoformat(), notes="keep")
    entity, store, calls = _entity(task)
    asyncio.run(
        entity.async_update_todo_item(
            TodoItem(
                uid="float",
                summary=task["name"],
                description="keep",
                status=TodoItemStatus.NEEDS_ACTION,
            )
        )
    )
    assert store.updated == []
    assert calls == []


def test_unknown_uid_on_the_rename_path_is_ignored() -> None:
    entity, store, calls = _entity(_task("float", "floating", next_due=DUE.isoformat()))
    asyncio.run(
        entity.async_update_todo_item(
            TodoItem(uid="ghost", summary="x", status=TodoItemStatus.NEEDS_ACTION)
        )
    )
    assert store.updated == []
    assert calls == []


# --- low-severity review fixes ------------------------------------------------


def test_x07_3_a_rename_saved_with_the_check_off_is_kept() -> None:
    """HA sends rename, notes and status in one update_item call."""
    task = _task("float", "floating", next_due=DUE.isoformat(), notes="old")
    entity, store, calls = _entity(task)
    asyncio.run(
        entity.async_update_todo_item(
            TodoItem(
                uid="float",
                summary="New name",
                description="new",
                status=TodoItemStatus.COMPLETED,
            )
        )
    )
    assert store.completed == ["float"]
    assert store.updated == [("float", {"name": "New name", "notes": "new"})]
    # The completion comes first, then the edit.
    assert calls == ["settle", "refresh"]


def test_x07_3_a_rejected_completion_does_not_apply_the_rename() -> None:
    task = _task("synced", "triggered", next_due=DUE.isoformat())
    entity, store, _calls = _entity(task)
    store.raise_on_complete = todo.TaskValidationError("clear the problem first")
    with pytest.raises(HomeAssistantError):
        asyncio.run(
            entity.async_update_todo_item(
                TodoItem(
                    uid="synced", summary="Renamed", status=TodoItemStatus.COMPLETED
                )
            )
        )
    assert store.updated == []


def test_x07_3_a_rename_of_a_finished_one_off_is_kept_without_a_completion() -> None:
    task = _task("done", "one-off", last_completed="2026-06-16T10:00:00-04:00")
    entity, store, calls = _entity(task)
    asyncio.run(
        entity.async_update_todo_item(
            TodoItem(uid="done", summary="Renamed", status=TodoItemStatus.COMPLETED)
        )
    )
    assert store.completed == []
    assert store.updated == [("done", {"name": "Renamed"})]
    assert calls == ["refresh"]


def test_x07_3_a_completion_that_deletes_the_task_writes_no_edit() -> None:
    """A completed buy reminder is gone after the completion."""
    task = _task("buy", "floating", next_due=DUE.isoformat())
    entity, store, _calls = _entity(task)

    async def complete_and_delete(task_id: str):
        store.completed.append(task_id)
        del store._tasks[task_id]

    store.complete_task = complete_and_delete
    asyncio.run(
        entity.async_update_todo_item(
            TodoItem(uid="buy", summary="Renamed", status=TodoItemStatus.COMPLETED)
        )
    )
    assert store.completed == ["buy"]
    assert store.updated == []


def test_x13_4_the_entity_has_a_translated_name_on_the_service_device() -> None:
    """The name comes from strings.json, and the device supplies "Home Keeper"."""
    import json

    entity = todo.HomeKeeperTodoListEntity(types.SimpleNamespace(data={}))
    assert entity._attr_has_entity_name is True
    assert entity._attr_translation_key == "tasks"
    assert entity._attr_device_info["name"] == "Home Keeper"
    assert entity._attr_device_info["identifiers"] == {("home_keeper", "service")}
    component = Path(__file__).resolve().parent.parent.parent / "custom_components"
    strings = json.loads((component / "home_keeper" / "strings.json").read_text())
    platform = "todo"
    assert strings["entity"][platform]["tasks"]["name"] == "Tasks"


def test_b15_6_renaming_a_device_task_makes_its_entities_again() -> None:
    """A rename must make the device-page entities again with the new name."""
    task = _task("dev", "floating", next_due=DUE.isoformat(), device_id="d1")
    entity, store, calls = _entity(task)
    asyncio.run(
        entity.async_update_todo_item(
            TodoItem(uid="dev", summary="New name", status=TodoItemStatus.NEEDS_ACTION)
        )
    )
    assert store.updated == [("dev", {"name": "New name"})]
    # The platforms make the entities again, with no entry reload.
    assert calls == ["refresh entities"]


def test_b15_6_notes_edit_on_a_device_task_only_refreshes() -> None:
    task = _task("dev", "floating", next_due=DUE.isoformat(), device_id="d1")
    entity, store, calls = _entity(task)
    asyncio.run(
        entity.async_update_todo_item(
            TodoItem(
                uid="dev",
                summary=task["name"],
                description="new notes",
                status=TodoItemStatus.NEEDS_ACTION,
            )
        )
    )
    assert store.updated == [("dev", {"notes": "new notes"})]
    assert calls == ["refresh"]


# --- todo_items: a due date outside the window -------------------------------


@pytest.mark.parametrize(
    "due", ["9999-12-31T23:59:59-12:00", "0001-01-01T00:00:00+14:00"]
)
def test_a_due_outside_the_window_is_listed_with_no_date(due) -> None:
    # The local date of this value overflows. The task stays on the list.
    entity, _store, _calls = _entity(_task("far", "floating", next_due=due))
    (item,) = entity.todo_items
    assert item.uid == "far"
    assert item.due is None


# --- todo_items: the order of the list (#699) ---------------------------------


def _due(day: int, hour: int = 9) -> str:
    return datetime(2026, 7, day, hour, tzinfo=TZ).isoformat()


def test_the_list_shows_the_task_that_is_due_first_at_the_top(monkeypatch) -> None:
    # A use task has no date. A buy task sorts by its stored due date.
    _local_tz(monkeypatch, -4)
    buy = {"buy": {"asset_id": "a1", "part_id": "p1"}}
    entity, _store, _calls = _entity(
        _task("wash", "use", name="Count a wash"),
        _task("far", "floating", name="A far task", next_due=_due(30)),
        _task("buy", "one-off", name="Buy filter", next_due=_due(20), source=buy),
        _task("brush", "use", name="Brush teeth"),
        _task("late", "fixed", name="Z overdue task", next_due=_due(1)),
        _task("today", "sensor", name="M today task", next_due=_due(15)),
    )
    assert _uids(entity) == ["late", "today", "buy", "far", "brush", "wash"]


def test_tasks_on_1_date_sort_by_name_and_not_by_the_hidden_time(monkeypatch) -> None:
    _local_tz(monkeypatch, -4)
    entity, _store, _calls = _entity(
        _task("1", "floating", name="fan", next_due=_due(15, 7)),
        _task("2", "floating", name="Évier", next_due=_due(15, 12)),
        _task("3", "floating", name="Dryer", next_due=_due(15, 22)),
    )
    assert _uids(entity) == ["3", "2", "1"]


def test_the_order_uses_the_local_date_near_midnight_utc(monkeypatch) -> None:
    """2 stored times on 1 UTC date can be on 2 local dates, and the reverse."""
    tasks = [
        # 21:00 on 14 July at UTC-4.
        _task("early", "floating", name="B", next_due="2026-07-15T01:00:00+00:00"),
        # 08:00 on 14 July at UTC-4.
        _task("same", "floating", name="A", next_due="2026-07-14T12:00:00+00:00"),
        # 08:00 on 15 July at UTC-4.
        _task("next", "floating", name="0", next_due="2026-07-15T12:00:00+00:00"),
    ]
    _local_tz(monkeypatch, -4)
    entity, _store, _calls = _entity(*tasks)
    assert _uids(entity) == ["same", "early", "next"]
    # In UTC, the first task is on 15 July, with the third one.
    monkeypatch.undo()
    _local_tz(monkeypatch, 0)
    assert _uids(entity) == ["same", "next", "early"]


def test_a_task_moves_when_its_due_date_changes() -> None:
    first = _task("a", "floating", next_due=_due(10))
    entity, _store, _calls = _entity(
        first, _task("b", "floating", next_due=_due(12)), _task("c", "use")
    )
    assert _uids(entity) == ["a", "b", "c"]
    first["next_due"] = _due(17)
    assert _uids(entity) == ["b", "a", "c"]


def test_a_due_outside_the_window_goes_last() -> None:
    entity, _store, _calls = _entity(
        _task("bad", "floating", name="A", next_due="0001-01-01T00:00:00+14:00"),
        _task("ok", "floating", name="B", next_due=_due(30)),
    )
    assert _uids(entity) == ["ok", "bad"]
