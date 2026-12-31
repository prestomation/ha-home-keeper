"""The person of a task in the store, and the Home Assistant persons behind it (#561).

``persons.py`` runs here against a fake registry and fake states. The component tier
(``tests/component/test_persons.py``) runs it against the real ``person`` integration.
"""

from __future__ import annotations

import sys
import types
from datetime import timedelta

import hk_caller as caller
import pytest
from asserts import raises_exactly
from hk_const import (
    ORIGIN_NOTIFICATION_ACTION,
    ORIGIN_PROBLEM_SENSOR_SYNC,
    ORIGIN_SENSOR_RECOVER,
    ORIGIN_SHOPPING_LIST,
    ORIGIN_TAG_SCAN,
    ORIGIN_TODO_SYNC,
)
from test_store_consumable import (  # noqa: F401
    NOW,
    TaskValidationError,
    _run,
    _task,
    store,
    store_mod,
)

persons = store_mod.persons
ANA, BEN, CY = "person.ana", "person.ben", "person.cy"
ROTATION = {"mode": "round_robin", "members": [ANA, BEN, CY]}


@pytest.fixture
def home(store, monkeypatch):  # noqa: F811
    """A home with 3 persons. Ana has the user ``u-ana``."""
    registry = {ANA, BEN, CY}
    monkeypatch.setattr(
        persons,
        "er",
        types.SimpleNamespace(
            async_get=lambda hass: types.SimpleNamespace(
                async_get=lambda entity_id: entity_id if entity_id in registry else None
            )
        ),
    )
    states = {
        ANA: types.SimpleNamespace(entity_id=ANA, attributes={"user_id": "u-ana"}),
        BEN: types.SimpleNamespace(entity_id=BEN, attributes={}),
    }
    store._hass.states = types.SimpleNamespace(
        get=states.get,
        async_all=lambda domain: list(states.values()) if domain == "person" else [],
    )
    return types.SimpleNamespace(store=store, registry=registry, states=states)


def _complete(home, task, *, user=None, **kwargs):
    async def _go():
        context = types.SimpleNamespace(user_id=user) if user != "none" else None
        with caller.caller(context):
            return await home.store.complete_task(task["id"], **kwargs)

    return _run(_go())


def _who(task):
    return task["completions"][-1].get("who")


# ── who did it ───────────────────────────────────────────────────────────────


def test_the_user_of_done_is_the_person_who_did_it(home):
    task = _task(home.store)
    done = _complete(home, task, user="u-ana")
    assert _who(done) == ANA
    [event] = home.store._hass.bus.of("home_keeper_task_completed")
    assert event["who"] == ANA


@pytest.mark.parametrize("user", [None, "none", "u-with-no-person"])
def test_a_call_with_no_person_records_none(home, user):
    assert _who(_complete(home, _task(home.store), user=user)) is None


def test_a_stated_person_wins(home):
    done = _complete(home, _task(home.store), user="u-ana", metadata={"who": BEN})
    assert _who(done) == BEN


def test_a_cleared_person_stays_empty(home):
    done = _complete(home, _task(home.store), user="u-ana", metadata={"who": ""})
    assert _who(done) is None


def test_other_detail_does_not_stop_the_fill(home):
    done = _complete(home, _task(home.store), user="u-ana", metadata={"note": "x"})
    assert done["completions"][-1]["note"] == "x"
    assert _who(done) == ANA


@pytest.mark.parametrize(
    ("origin", "expected"),
    [
        ("my_automation", ANA),
        (ORIGIN_NOTIFICATION_ACTION, ANA),
        (ORIGIN_TAG_SCAN, ANA),
        (ORIGIN_SENSOR_RECOVER, None),
        (ORIGIN_PROBLEM_SENSOR_SYNC, None),
        (ORIGIN_SHOPPING_LIST, None),
        (ORIGIN_TODO_SYNC, None),
    ],
)
def test_a_completion_that_home_keeper_makes_has_no_person(home, origin, expected):
    done = _complete(home, _task(home.store), user="u-ana", origin=origin)
    assert _who(done) == expected


# ── the rotation ─────────────────────────────────────────────────────────────


def test_a_completion_event_names_both_persons(home):
    task = _task(home.store, rotation=ROTATION)
    done = _complete(home, task)
    assert done["assignee"] == BEN
    [event] = home.store._hass.bus.of("home_keeper_task_completed")
    assert (event["previous_assignee"], event["assignee"]) == (ANA, BEN)


def test_an_undo_gives_the_task_back(home):
    task = _task(home.store, rotation=ROTATION)
    done = _complete(home, task)
    back = _run(home.store.delete_completion(task["id"], done["last_completed"]))
    assert back["assignee"] == ANA


def test_a_moved_completion_keeps_the_person_and_names_the_old_one(home):
    task = _task(home.store, rotation=ROTATION)
    done = _complete(home, task)
    earlier = (NOW - timedelta(days=1)).isoformat()
    moved = _run(
        home.store.move_completion(task["id"], done["last_completed"], earlier)
    )
    assert moved["assignee"] == BEN
    event = home.store._hass.bus.of("home_keeper_task_completed")[-1]
    assert (event["previous_assignee"], event["assignee"]) == (ANA, BEN)


def test_a_deleted_person_leaves_at_the_next_completion(home):
    task = _task(home.store, rotation=ROTATION)
    home.registry.discard(BEN)
    del home.states[BEN]
    assert home.store.get_task(task["id"])["rotation"]["members"] == [ANA, BEN, CY]
    done = _complete(home, task)
    assert done["assignee"] == CY
    assert done["rotation"]["members"] == [ANA, CY]


def test_a_person_with_no_state_yet_stays(home):
    """A start-up race: the registry has the person, and the state is not there yet."""
    task = _task(home.store, rotation=ROTATION)
    home.states.clear()
    done = _complete(home, task)
    assert done["rotation"]["members"] == [ANA, BEN, CY]
    assert done["assignee"] == BEN


def test_a_person_with_a_state_and_no_registry_entry_stays(home):
    home.registry.clear()
    assert persons.gone(home.store._hass, [ANA, BEN, CY]) == {CY}


# ── the check of a new person ────────────────────────────────────────────────


def test_an_unknown_person_is_refused(home):
    payload = {"name": "Bins", "assignee": "person.zed", "rotation": {"members": [ANA]}}
    with raises_exactly(TaskValidationError, "no person has the entity id person.zed"):
        _run(home.store.add_task(payload))
    assert home.store.list_tasks() == []
    task = _task(home.store)
    with raises_exactly(
        TaskValidationError, "no person has the entity id person.yan, person.zed"
    ):
        _run(
            home.store.update_task(
                task["id"], {"rotation": {"members": ["person.zed", "person.yan"]}}
            )
        )


def test_an_edit_can_send_a_deleted_person_back(home):
    task = _task(home.store, rotation=ROTATION)
    home.registry.discard(BEN)
    del home.states[BEN]
    edited = _run(
        home.store.update_task(task["id"], {"name": "Bins", "rotation": ROTATION})
    )
    assert edited["name"] == "Bins"
    assert edited["rotation"]["members"] == [ANA, BEN, CY]


def test_a_change_of_person_fires_the_update_event(home):
    task = _task(home.store, assignee=ANA)
    _run(home.store.update_task(task["id"], {"assignee": BEN}))
    [event] = home.store._hass.bus.of("home_keeper_task_updated")
    assert event["changed_fields"] == ["assignee"]
    assert event["assignee"] == BEN


# ── a new entity id ──────────────────────────────────────────────────────────


def test_a_rename_saves_once_and_fires_for_each_task_with_the_person(home):
    first = _task(home.store, assignee=ANA)
    second = _task(home.store, rotation=ROTATION, assignee=BEN)
    log_only = _task(home.store)
    log_only["completions"] = [{"ts": NOW.isoformat(), "who": ANA}]
    _task(home.store, assignee=CY)
    saves = home.store._store.saves

    assert _run(home.store.async_rename_person(ANA, "person.anna")) is True

    assert home.store._store.saves == saves + 1
    events = home.store._hass.bus.of("home_keeper_task_updated")
    assert [(e["task_id"], e["changed_fields"]) for e in events] == [
        (first["id"], ["assignee"]),
        (second["id"], ["rotation"]),
    ]
    assert log_only["completions"][0]["who"] == "person.anna"


def test_a_rename_of_an_unused_person_saves_nothing(home):
    _task(home.store, assignee=CY)
    saves = home.store._store.saves
    assert _run(home.store.async_rename_person(ANA, "person.anna")) is False
    assert home.store._store.saves == saves


def test_the_store_uses_the_same_caller_module():
    assert store_mod.caller is sys.modules["hk.caller"]
