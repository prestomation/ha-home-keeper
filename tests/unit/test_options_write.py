"""``async_set_options`` — the one write path for the config-entry options.

Every surface that changes options goes through here: the ``set_options`` service,
the panel's websocket command, and (indirectly) the Configure dialog. So this is
where the profile-in-use guard sits, and where the awaited-apply contract is kept.

``options.py`` imports Home Assistant only under ``TYPE_CHECKING``, so a fake entry
and a fake ``hass`` are enough — the same trick ``test_coordinator_purge.py`` and
``test_device_heal.py`` use. Keeping this in the unit tier is not a convenience:
``ci/mutation_scope.py`` maps a changed line to its whole enclosing function, and
mutmut runs ``tests/unit`` only, so without these the mutants in ``async_set_options``
would all survive.
"""

from __future__ import annotations

import asyncio
from typing import Any

import hk_const as const  # type: ignore[import-not-found]
import hk_options as opts  # type: ignore[import-not-found]
import pytest


class _FakeConfigEntries:
    """Records the two calls ``async_set_options`` makes, in order."""

    def __init__(self, on_reload: Any = None) -> None:
        self.updated: list[tuple[str, dict[str, Any]]] = []
        self.reloaded: list[str] = []
        # Called inside ``async_reload``, so a test can look at the reloading flag
        # while the reload is in flight rather than only after it.
        self._on_reload = on_reload

    def async_update_entry(self, entry: Any, *, options: dict[str, Any]) -> None:
        self.updated.append((entry.entry_id, options))
        entry.options = options

    async def async_reload(self, entry_id: str) -> None:
        self.reloaded.append(entry_id)
        if self._on_reload is not None:
            self._on_reload()


class _FakeHass:
    def __init__(self, on_reload: Any = None) -> None:
        self.config_entries = _FakeConfigEntries(on_reload)


class _FakeEntry:
    """An entry that is not loaded: it has no ``runtime_data``."""

    def __init__(self, options: dict[str, Any]) -> None:
        self.entry_id = "entry-1"
        self.options = options


class _FakeCoordinator:
    """Records each ``async_apply_options`` call and the options it saw."""

    def __init__(self, entry: Any, on_apply: Any = None) -> None:
        self._entry = entry
        self.applied: list[dict[str, Any]] = []
        self._on_apply = on_apply

    async def async_apply_options(self) -> None:
        self.applied.append(dict(self._entry.options))
        if self._on_apply is not None:
            self._on_apply()


def _loaded_entry(options: dict[str, Any], on_apply: Any = None) -> _FakeEntry:
    entry = _FakeEntry(options)
    entry.runtime_data = _FakeCoordinator(entry, on_apply)  # type: ignore[attr-defined]
    return entry


_P1 = {"id": "p1", "name": "My chores", "filter": {"status": "overdue"}}
_N_ON_P1 = {"id": "n1", "name": "Walk", "profile_id": "p1", "targets": []}


def _set(hass: Any, entry: Any, updates: dict[str, Any]) -> dict[str, Any]:
    return asyncio.run(opts.async_set_options(hass, entry, updates))


# ------------------------------------------------------------------ the write itself


def test_a_real_change_on_a_loaded_entry_is_written_then_applied() -> None:
    """The merged document is persisted, then the coordinator's apply is awaited.

    The await is the contract: the caller has to see the reconciled task set by the
    time this returns. The coordinator decides between a live apply and a reload
    (#467), so this path never reloads by itself.
    """
    hass = _FakeHass()
    entry = _loaded_entry({})
    merged = _set(hass, entry, {const.OPTION_SYNC_PROBLEM_SENSORS: True})
    assert merged[const.OPTION_SYNC_PROBLEM_SENSORS] is True
    assert hass.config_entries.updated == [("entry-1", merged)]
    # Applied after the write, so the coordinator reads the new options.
    assert entry.runtime_data.applied == [merged]
    assert hass.config_entries.reloaded == []


def test_a_real_change_on_an_entry_that_is_not_loaded_reloads() -> None:
    """With no coordinator to apply it, the reload sets the entry up again."""
    hass, entry = _FakeHass(), _FakeEntry({})
    merged = _set(hass, entry, {const.OPTION_SYNC_PROBLEM_SENSORS: True})
    assert hass.config_entries.updated == [("entry-1", merged)]
    assert hass.config_entries.reloaded == ["entry-1"]


def test_a_save_that_changes_nothing_writes_nothing() -> None:
    """No write, and no apply — the panel saves on each debounced keystroke.

    So most saves that reach here are already what is stored.
    """
    hass = _FakeHass()
    entry = _loaded_entry({const.OPTION_SYNC_PROBLEM_SENSORS: True})
    merged = _set(hass, entry, {const.OPTION_SYNC_PROBLEM_SENSORS: True})
    assert merged == opts.current_options(entry)
    assert hass.config_entries.updated == []
    assert entry.runtime_data.applied == []
    assert hass.config_entries.reloaded == []


def test_the_caller_applying_flag_is_set_during_the_apply_and_cleared_after() -> None:
    """The update listener reads this flag to skip a second apply of the change.

    Asserted from *inside* the fake apply, because a check after the call cannot
    tell a flag that was set from one that never was.
    """
    seen: list[bool] = []
    entry = _loaded_entry(
        {}, on_apply=lambda: seen.append(opts.caller_is_applying("entry-1"))
    )
    _set(_FakeHass(), entry, {const.OPTION_SYNC_PROBLEM_SENSORS: True})
    assert seen == [True]
    assert opts.caller_is_applying("entry-1") is False


def test_the_flag_is_set_during_the_fallback_reload_too() -> None:
    seen: list[bool] = []
    hass = _FakeHass(on_reload=lambda: seen.append(opts.caller_is_applying("entry-1")))
    _set(hass, _FakeEntry({}), {const.OPTION_SYNC_PROBLEM_SENSORS: True})
    assert seen == [True]
    assert opts.caller_is_applying("entry-1") is False


def test_the_flag_is_cleared_even_when_the_apply_raises() -> None:
    """Otherwise one failed apply leaves the listener muted for the rest of the run."""

    def boom() -> None:
        raise RuntimeError("apply failed")

    entry = _loaded_entry({}, on_apply=boom)
    with pytest.raises(RuntimeError):
        _set(_FakeHass(), entry, {const.OPTION_SYNC_PROBLEM_SENSORS: True})
    assert opts.caller_is_applying("entry-1") is False


# -------------------------------------------------------- the profile-in-use guard


def test_removing_a_profile_a_notification_uses_is_refused() -> None:
    """And nothing is written: a refused save leaves the stored options as they were.

    This is what the panel, the ``set_options`` service and the websocket command all
    sit behind, so the guard has to be here rather than in any one of them.
    """
    hass = _FakeHass()
    entry = _FakeEntry(
        {const.OPTION_PROFILES: [_P1], const.OPTION_NOTIFICATIONS: [_N_ON_P1]}
    )
    with pytest.raises(opts.ProfileInUseError) as caught:
        _set(hass, entry, {const.OPTION_PROFILES: []})
    assert caught.value.profiles == "My chores"
    assert caught.value.notifications == "Walk"
    assert hass.config_entries.updated == []
    assert hass.config_entries.reloaded == []
    assert entry.options[const.OPTION_PROFILES] == [_P1]


def test_removing_a_profile_with_its_notifications_is_written() -> None:
    """One call carrying both empty lists is the supported way to clear a profile."""
    hass = _FakeHass()
    entry = _FakeEntry(
        {const.OPTION_PROFILES: [_P1], const.OPTION_NOTIFICATIONS: [_N_ON_P1]}
    )
    merged = _set(
        hass, entry, {const.OPTION_PROFILES: [], const.OPTION_NOTIFICATIONS: []}
    )
    assert merged[const.OPTION_PROFILES] == []
    assert merged[const.OPTION_NOTIFICATIONS] == []
    assert hass.config_entries.reloaded == ["entry-1"]


def test_a_save_that_leaves_a_dangling_profile_id_alone_still_writes() -> None:
    """The guard fires on a profile *this save* removes, not on one already missing.

    A notification can already name a profile that is not there. That document has to
    keep saving, or the person can never edit their way out of it.
    """
    hass = _FakeHass()
    entry = _FakeEntry(
        {
            const.OPTION_PROFILES: [],
            const.OPTION_NOTIFICATIONS: [
                {"id": "n1", "name": "Ghost", "profile_id": "gone", "targets": []}
            ],
        }
    )
    _set(hass, entry, {const.OPTION_SYNC_PROBLEM_SENSORS: True})
    assert hass.config_entries.reloaded == ["entry-1"]


def test_the_guard_does_not_fire_on_a_save_that_changes_nothing() -> None:
    """It sits after the no-op short-circuit, so re-sending what is stored is safe.

    Without that order, an install that already holds a dangling id could not save
    even a document identical to the one it has.
    """
    hass = _FakeHass()
    stored = opts.current_options(
        _FakeEntry(
            {const.OPTION_PROFILES: [_P1], const.OPTION_NOTIFICATIONS: [_N_ON_P1]}
        )
    )
    entry = _FakeEntry(stored)
    merged = _set(hass, entry, stored)
    assert merged == stored
    assert hass.config_entries.updated == []


# -------------------------------------------------- lowered retention (X12-1)


def test_x12_1_a_write_that_lowers_retention_grants_the_grace() -> None:
    """X12-1: the reload of a write that lowers the retention must not purge."""
    hass, entry = _FakeHass(), _FakeEntry({const.OPTION_ONE_OFF_RETENTION_DAYS: 30})
    entry.entry_id = "x12-lower"
    _set(hass, entry, {const.OPTION_ONE_OFF_RETENTION_DAYS: 3})
    assert opts.take_retention_grace("x12-lower") is True


def test_x12_1_a_write_that_raises_retention_grants_no_grace() -> None:
    hass, entry = _FakeHass(), _FakeEntry({const.OPTION_ONE_OFF_RETENTION_DAYS: 3})
    entry.entry_id = "x12-raise"
    _set(hass, entry, {const.OPTION_ONE_OFF_RETENTION_DAYS: 30})
    assert opts.take_retention_grace("x12-raise") is False


def test_x12_1_a_write_that_leaves_retention_alone_grants_no_grace() -> None:
    hass, entry = _FakeHass(), _FakeEntry({const.OPTION_ONE_OFF_RETENTION_DAYS: 3})
    entry.entry_id = "x12-other"
    _set(hass, entry, {const.OPTION_SYNC_PROBLEM_SENSORS: True})
    assert opts.take_retention_grace("x12-other") is False


def test_b19_1_a_huge_retention_is_stored_clamped() -> None:
    """B19-1: the service and the panel had no maximum, so a huge value was stored."""
    hass, entry = _FakeHass(), _FakeEntry({})
    entry.entry_id = "b19-huge"
    merged = _set(hass, entry, {const.OPTION_ONE_OFF_RETENTION_DAYS: 9999999})
    # 0 -> 3650 lowers the retention, so this write granted a grace. Take it, so no
    # later test inherits it.
    assert opts.take_retention_grace("b19-huge") is True
    assert (
        merged[const.OPTION_ONE_OFF_RETENTION_DAYS] == const.MAX_ONE_OFF_RETENTION_DAYS
    )
    assert entry.options[const.OPTION_ONE_OFF_RETENTION_DAYS] == 3650


_N_LEGACY = {"id": "n1", "name": "Old", "targets": ["mobile_app_a", "telegram_x"]}


def test_b16_11_a_read_does_not_warn_about_a_dropped_target(caplog) -> None:
    entry = _FakeEntry({const.OPTION_NOTIFICATIONS: [_N_LEGACY]})
    read = opts.current_options(entry)
    assert read[const.OPTION_NOTIFICATIONS][0]["targets"] == ["mobile_app_a"]
    assert "telegram_x" not in caplog.text


def test_b16_11_a_write_warns_about_a_dropped_target(caplog) -> None:
    hass, entry = _FakeHass(), _FakeEntry({})
    merged = _set(hass, entry, {const.OPTION_NOTIFICATIONS: [_N_LEGACY]})
    assert merged[const.OPTION_NOTIFICATIONS][0]["targets"] == ["mobile_app_a"]
    assert "dropped notify target(s) telegram_x" in caplog.text


# ------------------------------------------------------------------ list values


@pytest.mark.parametrize(
    "key",
    [
        const.OPTION_PROBLEM_SENSOR_EXCLUDE_ENTITIES,
        const.OPTION_PROBLEM_SENSOR_EXCLUDE_DEVICES,
        const.OPTION_PROBLEM_SENSOR_EXCLUDE_AREAS,
        const.OPTION_PROBLEM_SENSOR_EXCLUDE_LABELS,
        const.OPTION_DISMISSED_COMPANIONS,
        const.OPTION_HIDDEN_PANEL_TABS,
    ],
)
def test_a_string_for_a_list_option_is_refused(key: str) -> None:
    """A string is not split into 1-character ids. The stored list stays."""
    hass, entry = _FakeHass(), _FakeEntry({key: ["kept"]})
    merged = _set(hass, entry, {key: "sensor.abc"})
    assert merged[key] == ["kept"]
    assert hass.config_entries.updated == []
    merged = _set(hass, entry, {key: {"a": 1}})
    assert merged[key] == ["kept"]
    # A real list and a cleared value still write.
    assert _set(hass, entry, {key: ["a"]})[key] == ["a"]
    assert _set(hass, entry, {key: None})[key] == []


# ------------------------------------------------------------ a person who is renamed


class _FakeStore:
    """Records the options at the time that the tasks change."""

    def __init__(self, entry: Any, changed: bool) -> None:
        self._entry = entry
        self._changed = changed
        self.renames: list[tuple[str, str, Any, bool]] = []

    async def async_rename_person(self, old: str, new: str) -> bool:
        self.renames.append(
            (
                old,
                new,
                self._entry.options.get(const.OPTION_PROFILES),
                opts.caller_is_applying(self._entry.entry_id),
            )
        )
        return self._changed


def _rename(options: dict[str, Any], *, changed: bool = True) -> tuple[Any, Any, bool]:
    hass, entry = _FakeHass(), _loaded_entry(options)
    entry.runtime_data.store = _FakeStore(entry, changed)
    result = asyncio.run(
        opts.async_rename_person(hass, entry, "person.ana", "person.ana_maria")
    )
    assert not opts.caller_is_applying(entry.entry_id)
    return hass, entry, result


@pytest.mark.parametrize("changed", [True, False])
def test_a_renamed_person_moves_in_the_profiles_before_the_tasks(changed: bool) -> None:
    other = {"id": "p2", "filter": {"labels": ["person.ana"]}}
    hass, entry, result = _rename(
        {
            const.OPTION_SYNC_PROBLEM_SENSORS: True,
            const.OPTION_PROFILES: [
                {"id": "p1", "filter": {"assignees": ["person.ana", "person.ben"]}},
                other,
                {"id": "p3", "filter": {"exclude_assignees": ["person.ana"]}},
            ],
        },
        changed=changed,
    )
    moved = [
        {"id": "p1", "filter": {"assignees": ["person.ana_maria", "person.ben"]}},
        other,
        {"id": "p3", "filter": {"exclude_assignees": ["person.ana_maria"]}},
    ]
    written = {const.OPTION_SYNC_PROBLEM_SENSORS: True, const.OPTION_PROFILES: moved}
    assert hass.config_entries.updated == [("entry-1", written)]
    # The tasks change after the options, and the listener of the write does not apply
    # them in between.
    store = entry.runtime_data.store
    assert store.renames == [("person.ana", "person.ana_maria", moved, True)]
    assert entry.runtime_data.applied == [written]
    assert result is changed


@pytest.mark.parametrize("changed", [True, False])
def test_a_renamed_person_in_no_profile_writes_no_options(changed: bool) -> None:
    options = {const.OPTION_PROFILES: [{"id": "p1", "filter": {"assignees": []}}]}
    hass, entry, result = _rename(dict(options), changed=changed)
    assert hass.config_entries.updated == []
    assert entry.runtime_data.applied == []
    assert entry.runtime_data.store.renames == [
        ("person.ana", "person.ana_maria", options[const.OPTION_PROFILES], False)
    ]
    assert result is changed
