"""The names of the made tasks follow the devices: the state machine.

2 appliances have no name of their own, each on a device. The user and the integrations
rename the devices, remove them and add them again, and Home Assistant restarts, in any
order. The machine runs the pure functions that the listener, the store and the services
call: ``device_event_names_tasks``, ``reconcile_part_tasks``, ``old_made_task_names``
and ``resolve_task_ref``. Between 2 steps it checks:

1. Each task has the name that its device has now, or the last one of a missing device.
2. No task is made again, and no other field of a task changes.
3. The old name finds exactly the tasks that had it before 0.41.0.

Run just these: `pytest tests/unit -m property`.
"""

from __future__ import annotations

import os
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import hk_device_compat as compat
import hk_reconcile as rc
import hk_resolve as resolve
import pytest
from hypothesis import settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, initialize, invariant, rule

pytestmark = pytest.mark.property

_NOW = datetime(2026, 3, 1, 12, tzinfo=UTC)
_OLD = "Replace Descaler (Appliance)"
_DEVICES = st.sampled_from(["d1", "d2"])
_NAMES = st.sampled_from([None, " ", "Linea ", "Micra", "appliance"])


def _asset(number: str) -> dict[str, Any]:
    part = {
        "id": "p",
        "name": "Descaler",
        "type": "wear",
        "replace_interval": 3,
        "replace_unit": "months",
    }
    return {
        "id": f"a{number}",
        "name": "",
        "device_id": f"d{number}",
        "parts": [part],
    }


class DeviceNames(RuleBasedStateMachine):
    """2 unnamed appliances, their devices and the tasks that they have."""

    @initialize(first=_NAMES, second=_NAMES)
    def start(self, first: str | None, second: str | None) -> None:
        self.assets = {a["id"]: a for a in (_asset("1"), _asset("2"))}
        self.devices: dict[str, Any] = {
            "d1": SimpleNamespace(name=first, name_by_user=None),
            "d2": SimpleNamespace(name=second, name_by_user=None),
        }
        # The model: the name that each device gave last.
        self.last: dict[str, str] = {}
        self._remember("d1")
        self._remember("d2")
        self.tasks: dict[str, dict] = {}
        self._pass()
        self.first = dict(self.tasks)

    def _pass(self) -> bool:
        names = {i: compat.device_name(d) for i, d in self.devices.items()}
        for asset_id, name in rc.device_names_to_store(self.assets, names).items():
            self.assets[asset_id]["device_name"] = name
        self.tasks, changed = rc.reconcile_part_tasks(
            self.assets, self.tasks, device_names=names, now=_NOW
        )
        return changed

    def _event(self, action: str, device_id: str, **changes: Any) -> None:
        """What ``devices.async_track_device_names`` does with an event."""
        event: dict[str, Any] = {"action": action, "device_id": device_id}
        if action == "update":
            event["changes"] = changes
        if rc.device_event_names_tasks(event, {"d1", "d2"}):
            self._pass()

    def _remember(self, device_id: str) -> None:
        device = self.devices[device_id]
        names = [(n or "").strip() for n in (device.name_by_user, device.name)]
        self.last[device_id] = names[0] or names[1] or "Appliance"

    @rule(
        device_id=_DEVICES, field=st.sampled_from(["name", "name_by_user"]), new=_NAMES
    )
    def rename(self, device_id: str, field: str, new: str | None) -> None:
        device = self.devices.get(device_id)
        if device is None or getattr(device, field) == new:
            return
        before = getattr(device, field)
        setattr(device, field, new)
        self._remember(device_id)
        self._event("update", device_id, **{field: before})

    @rule(device_id=_DEVICES)
    def remove(self, device_id: str) -> None:
        if self.devices.pop(device_id, None) is not None:
            self._event("remove", device_id)

    @rule(device_id=_DEVICES, name=_NAMES)
    def come_back(self, device_id: str, name: str | None) -> None:
        if device_id in self.devices:
            return
        self.devices[device_id] = SimpleNamespace(name=name, name_by_user=None)
        self._remember(device_id)
        self._event("create", device_id)

    @rule()
    def restart(self) -> None:
        assert self._pass() is False

    @invariant()
    def each_task_has_the_last_name_of_its_device(self) -> None:
        names = {t["device_id"]: t["name"] for t in self.tasks.values()}
        assert names == {i: f"Replace Descaler ({n})" for i, n in self.last.items()}

    @invariant()
    def only_the_name_of_a_task_changes(self) -> None:
        assert set(self.tasks) == set(self.first)
        for tid, task in self.tasks.items():
            assert {**task, "name": ""} == {**self.first[tid], "name": ""}

    def _old(self) -> dict[str, dict[str, Any]]:
        return rc.old_made_task_names(self.assets, self.tasks, now=_NOW)

    @invariant()
    def the_old_name_is_ambiguous_as_before(self) -> None:
        with pytest.raises(resolve.AmbiguousName) as err:
            resolve.resolve_task_ref(self.tasks, _OLD, self._old)
        assert err.value.ids == sorted(self.tasks)

    @invariant()
    def the_old_name_finds_the_only_task_that_had_it(self) -> None:
        for tid, task in self.tasks.items():
            found = resolve.resolve_task_ref(
                {tid: task}, _OLD, lambda tid=tid: {tid: self._old()[tid]}
            )
            assert found == tid


DeviceNames.TestCase.settings = settings(
    max_examples=int(os.environ.get("HK_STATEFUL_EXAMPLES", "200")),
    stateful_step_count=20,
    deadline=None,
    derandomize=not os.environ.get("HK_STATEFUL_SEARCH"),
)
TestDeviceNames = DeviceNames.TestCase
