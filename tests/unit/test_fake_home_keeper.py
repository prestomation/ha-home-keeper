"""The protection that ``testing.FakeHomeKeeper`` shares with the real services.

Other integrations test against the fake. A call that the real Home Keeper refuses must
fail there too, with the same exception and translation key.

The fake loads over the ``hk.store`` of ``test_store_consumable.py``, so its guards are
the guards that ship. Each refusal is compared with the refusal of the real store.
"""

from __future__ import annotations

import importlib.util
import sys
import types

import pytest

pytest.importorskip("voluptuous")

from test_service_errors import _shape
from test_service_errors import errors as service_errors
from test_store_consumable import (  # noqa: F401
    _COMPONENT_DIR,
    _borrowed,
    _FakeHass,
    _run,
    _task,
    store,
    store_mod,
)

GLUE = "battery_notes"
ServiceValidationError = service_errors.ServiceValidationError
EVENT_TASK_COMPLETED = "home_keeper_task_completed"
EVENT_TASK_DELETED = "home_keeper_task_deleted"


def _load_testing() -> types.ModuleType:
    spec = importlib.util.spec_from_file_location(
        "hk.testing", str(_COMPONENT_DIR / "testing.py")
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    with _borrowed({"hk.store": store_mod, "hk.service_errors": service_errors}):
        spec.loader.exec_module(module)
    module.dt_util = store_mod.dt_util
    return module


testing = _load_testing()


class _Services:
    """``hass.services``: it keeps each handler and calls it by name."""

    def __init__(self) -> None:
        self.handlers: dict = {}

    def async_register(self, domain, name, handler, schema=None, **kwargs) -> None:
        self.handlers[name] = handler


@pytest.fixture
def hk():
    hass = _FakeHass()
    hass.services = _Services()
    return _run(testing.async_setup_fake_home_keeper(hass))


def _call(hk, name, /, **data):
    return _run(hk.hass.services.handlers[name](types.SimpleNamespace(data=data)))


def _managed(**flags) -> dict:
    return {
        "integration": GLUE,
        "display_name": "Battery Notes",
        "config_entry_id": "entry1",
        **flags,
    }


def _add(hk, **data) -> str:
    fields = {"name": "Replace battery", "interval": 6, "unit": "months", **data}
    return _call(hk, "add_task", **fields)["task_id"]


def _refusal(act) -> tuple:
    with pytest.raises(ServiceValidationError) as info:
        act()
    return _shape(info.value)


def _real_refusal(coro) -> tuple:
    """What the service handler raises when the real store refuses *coro*."""

    def act() -> None:
        with service_errors.store_errors():
            _run(coro)

    return _refusal(act)


# ── delete_task ──────────────────────────────────────────────────────────────


@pytest.mark.parametrize("extra", [{}, {"force": False}])
def test_a_protected_task_is_refused_as_the_real_service_does(hk, store, extra):  # noqa: F811
    managed = _managed(deletion_protected=True)
    task_id = _add(hk, managed_by=managed)
    real = _task(store, managed_by=managed)

    refusal = _refusal(lambda: _call(hk, "delete_task", task_id=task_id, **extra))

    assert refusal == (
        "home_keeper",
        "invalid_task",
        {
            "error": "This task is managed by Battery Notes. "
            "Delete it from Battery Notes instead."
        },
    )
    assert refusal == _real_refusal(store.delete_task(real["id"]))
    assert task_id in hk.tasks
    assert hk.hass.bus.of(EVENT_TASK_DELETED) == []


def test_force_deletes_a_protected_task(hk):
    task_id = _add(hk, managed_by=_managed(deletion_protected=True))
    _call(hk, "delete_task", task_id=task_id, force=True)
    assert task_id not in hk.tasks
    assert len(hk.hass.bus.of(EVENT_TASK_DELETED)) == 1


@pytest.mark.parametrize("state", ["NOT_LOADED", None])
def test_a_protected_task_is_deletable_when_its_owner_is_not_loaded(hk, state):
    task_id = _add(hk, managed_by=_managed(deletion_protected=True))
    states = sys.modules["homeassistant.config_entries"].ConfigEntryState
    entry = state and types.SimpleNamespace(state=getattr(states, state))
    hk.hass.config_entries.async_get_entry = lambda entry_id: entry
    _call(hk, "delete_task", task_id=task_id)
    assert task_id not in hk.tasks


@pytest.mark.parametrize("managed_by", [None, _managed()])
def test_a_task_with_no_protection_needs_no_force(hk, managed_by):
    task_id = _add(hk, managed_by=managed_by)
    _call(hk, "delete_task", task_id=task_id)
    assert task_id not in hk.tasks


def test_a_task_that_is_already_deleted_succeeds(hk):
    task_id = _add(hk)
    _call(hk, "delete_task", task_id=task_id)
    _call(hk, "delete_task", task_id=task_id)
    assert len(hk.hass.bus.of(EVENT_TASK_DELETED)) == 1


# ── complete_task ────────────────────────────────────────────────────────────


@pytest.mark.parametrize("origin", [None, "other_integration"])
def test_a_blocked_completion_is_refused_as_the_real_service_does(hk, store, origin):  # noqa: F811
    managed = _managed(completion_blocked=True)
    task_id = _add(hk, managed_by=managed)
    real = _task(store, managed_by=managed)

    refusal = _refusal(
        lambda: _call(hk, "complete_task", task_id=task_id, origin=origin)
    )

    assert refusal[:2] == ("home_keeper", "invalid_task")
    assert refusal == _real_refusal(store.complete_task(real["id"], origin=origin))
    assert hk.tasks[task_id]["completions"] == []
    assert hk.hass.bus.of(EVENT_TASK_COMPLETED) == []


def test_the_owner_completes_its_blocked_task(hk):
    task_id = _add(hk, managed_by=_managed(completion_blocked=True))
    _call(hk, "complete_task", task_id=task_id, origin=GLUE)
    assert [e["origin"] for e in hk.hass.bus.of(EVENT_TASK_COMPLETED)] == [GLUE]


def test_a_user_cannot_complete_a_blocked_task(hk):
    task_id = _add(hk, managed_by=_managed(completion_blocked=True))
    assert _refusal(lambda: hk.fire_user_completion(task_id))[1] == "invalid_task"
    assert hk.tasks[task_id]["completions"] == []


# ── check_step ───────────────────────────────────────────────────────────────

EVENT_TASK_STEP_CHECKED = "home_keeper_task_step_checked"


def _checked(hk, task_id: str) -> list[str]:
    return [s["id"] for s in hk.tasks[task_id]["steps"] if s["done"]]


def _add_prep(hk) -> str:
    steps = [{"id": "a", "text": "Drain"}, {"id": "b", "text": "Cover"}]
    return _add(hk, steps=steps)


def test_check_step_takes_an_id_or_a_text_and_fires_1_event(hk):
    task_id = _add_prep(hk)
    _call(hk, "check_step", task_id=task_id, step_id="Cover", done=True, origin="x")
    _call(hk, "check_step", task_id=task_id, step_id="b", done=True)
    assert _checked(hk, task_id) == ["b"]
    (data,) = hk.hass.bus.of(EVENT_TASK_STEP_CHECKED)
    assert data["task_id"] == task_id
    assert (data["step_id"], data["steps_done"], data["steps_total"]) == ("b", 1, 2)
    assert data["origin"] == "x"


def test_a_check_of_a_group_sets_its_sub_steps(hk):
    sub = [{"id": i, "text": i, "indent": 1} for i in ("a", "b")]
    steps = [{"id": "p", "text": "P"}, *sub, {"id": "r", "text": "R"}]
    task_id = _add(hk, steps=steps)
    _call(hk, "check_step", task_id=task_id, step_id="p", done=True)
    assert _checked(hk, task_id) == ["p", "a", "b"]
    (data,) = hk.hass.bus.of(EVENT_TASK_STEP_CHECKED)
    assert (data["step_id"], data["steps_done"], data["steps_total"]) == ("p", 2, 3)
    _call(hk, "check_step", task_id=task_id, step_id="a", done=False)
    assert _checked(hk, task_id) == ["b"]
    _call(hk, "complete_task", task_id=task_id)
    (entry,) = hk.tasks[task_id]["completions"]
    assert (entry["steps_checked"], entry["steps_total"]) == (["b"], 3)


def test_a_second_done_at_the_same_instant_clears_the_steps_too(hk):
    task_id = _add_prep(hk)
    when = "2026-09-01T09:00:00+00:00"
    for step_id in ("a", "b"):
        _call(hk, "check_step", task_id=task_id, step_id=step_id, done=True)
        _call(hk, "complete_task", task_id=task_id, completed_at=when)
        assert _checked(hk, task_id) == []
    (entry,) = hk.tasks[task_id]["completions"]
    assert entry["steps_checked"] == ["a", "b"]


def test_a_check_in_an_add_or_an_edit_is_refused(hk):
    steps = [{"text": "Drain", "done": True}]
    refused = sys.modules["hk.models"].TaskValidationError
    with pytest.raises(refused):
        _add(hk, steps=steps)
    task_id = _add_prep(hk)
    with pytest.raises(refused):
        _call(hk, "update_task", task_id=task_id, steps=steps)


def test_a_done_clears_the_steps_and_an_undo_checks_them_again(hk):
    task_id = _add_prep(hk)
    _call(hk, "check_step", task_id=task_id, step_id="a", done=True)
    _call(hk, "complete_task", task_id=task_id)
    (entry,) = hk.tasks[task_id]["completions"]
    assert (entry["steps_checked"], entry["steps_total"]) == (["a"], 2)
    assert _checked(hk, task_id) == []

    _call(hk, "check_step", task_id=task_id, step_id="b", done=True)
    earlier = "2020-01-01T09:00:00+00:00"
    _call(hk, "complete_task", task_id=task_id, completed_at=earlier)
    assert _checked(hk, task_id) == ["b"]
    for ts, left in ((earlier, ["b"]), (entry["ts"], ["a", "b"])):
        _call(hk, "delete_completion", task_id=task_id, ts=ts)
        assert _checked(hk, task_id) == left


def test_a_new_unit_of_a_stock_removes_the_old_amounts(hk):
    part = {"id": "p", "name": "Oil", "stock": 9, "stock_unit": "ml"}
    _call(hk, "add_asset", name="Cellar", parts=[part])
    (asset_id,) = hk.assets
    task_id = _add(hk)
    links = [{"asset_id": asset_id, "part_id": "p", "quantity": 250}]
    _call(hk, "set_task_consumable", task_id=task_id, parts=links)
    for unit, left in (("mL", {"quantity": 250}), ("bottles", {})):
        parts = [{**part, "stock_unit": unit, "consume_quantity": 3}]
        _call(hk, "update_asset", asset_id=asset_id, parts=parts)
        assert hk.assets[asset_id]["parts"][0]["consume_quantity"] == (
            3 if left else None
        )
        (link,) = hk.tasks[task_id]["source"]["parts"]
        assert link == {"asset_id": asset_id, "part_id": "p", **left}


@pytest.mark.parametrize(("unit", "left"), [("mL", 9), ("bottles", 6)])
def test_an_undo_gives_no_number_in_an_old_unit_back(hk, unit, left):
    part = {"id": "p", "name": "Oil", "stock": 9, "stock_unit": "ml"}
    _call(hk, "add_asset", name="Cellar", parts=[part])
    (asset_id,) = hk.assets
    task_id = _add(hk)
    links = [{"asset_id": asset_id, "part_id": "p", "quantity": 3}]
    _call(hk, "set_task_consumable", task_id=task_id, parts=links)
    _call(hk, "complete_task", task_id=task_id)
    parts = [{**part, "stock": 6, "stock_unit": unit}]
    _call(hk, "update_asset", asset_id=asset_id, parts=parts)
    (entry,) = hk.tasks[task_id]["completions"]
    _call(hk, "delete_completion", task_id=task_id, ts=entry["ts"])
    assert hk.assets[asset_id]["parts"][0]["stock"] == left
