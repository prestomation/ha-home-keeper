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
