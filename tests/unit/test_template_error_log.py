"""A broken trigger template is logged once, not once per evaluation pass.

A template that cannot render decides nothing — the task neither arms nor clears — so
a log line is the only thing that says why it is sitting there. But the watcher runs
on every state change of a bound entity and again on the coordinator's 5-minute pass,
and a companion materializes one task per matched entity, up to 500. One typo therefore
wrote 500 identical warnings every 5 minutes, for as long as the companion stayed
broken, and buried everything else in the log.

The bookkeeping is a plain dict on the watcher, so this drives it directly rather than
standing up Home Assistant: what is under test is "when does it log", not "does it
render".

The import is guarded by hand rather than with ``importorskip``, and both halves of
that are load-bearing.

Guarding on ``homeassistant`` is not enough. ``conftest`` installs **stub** parent
packages so the HA-importing ``__init__.py`` never runs, and the mutation lane inherits
them — so ``import homeassistant`` succeeds there while
``from homeassistant.helpers.event import async_track_point_in_time``, which
``sensor_watcher`` does at module scope, raises. The guard passed and the import under
it failed.

``importorskip`` on the real module is not enough either. It swallows the
``ImportError`` on some pytest versions and re-raises it on others, so the mutation
lane still went red on a guard that skips cleanly locally. ``try``/``except`` means the
same thing everywhere.

The distinction matters more than a skipped test usually does: a collection error is
not a skip. It aborts mutmut's stats pass, so one unimportable file takes the whole
mutation gate down instead of reporting a score.
"""

import logging
import types

import pytest

try:
    from custom_components.home_keeper import declarative_presets, sensor_watcher
except ImportError as err:  # pragma: no cover - the lane without a real HA
    pytest.skip(
        f"sensor_watcher needs a real Home Assistant: {err}", allow_module_level=True
    )

TASK = {"name": "Service the printer"}
CFG = {"entity_id": "sensor.demo_printer_hours"}


class _States:
    """The one part of ``hass.states`` that the report reads."""

    def __init__(self, state: str | None, attributes: dict[str, str | None]) -> None:
        self._state = state
        self._attributes = attributes

    def get(self, entity_id: str):
        if self._state is None:
            return None
        return types.SimpleNamespace(
            entity_id=entity_id, state=self._state, attributes=self._attributes
        )


@pytest.fixture(autouse=True)
def registry(monkeypatch) -> dict[str, types.SimpleNamespace]:
    """The entity registry that the report reads: entity id to entry. Empty at first."""
    entries: dict[str, types.SimpleNamespace] = {}
    monkeypatch.setattr(
        sensor_watcher.er,
        "async_get",
        lambda hass: types.SimpleNamespace(async_get=entries.get),
    )
    return entries


def _watcher(
    entity_state: str | None = "on", **attributes: str | None
) -> sensor_watcher.SensorTaskWatcher:
    """A watcher with the fields under test, and a ``hass`` that holds 1 state."""
    watcher = sensor_watcher.SensorTaskWatcher.__new__(sensor_watcher.SensorTaskWatcher)
    watcher._template_errors = {}
    watcher._hass = types.SimpleNamespace(states=_States(entity_state, attributes))
    return watcher


def _warnings(caplog) -> list[str]:
    return [r.message for r in caplog.records if r.levelno == logging.WARNING]


def test_the_same_error_is_reported_once(caplog):
    watcher = _watcher()
    with caplog.at_level(logging.WARNING, logger=sensor_watcher.__name__):
        for _ in range(5):
            watcher._report_template_error("t1", TASK, CFG, "'stat' is undefined")
    assert len(_warnings(caplog)) == 1


def test_the_message_names_the_task_the_entity_and_the_error(caplog):
    # The three things a reader needs to find the companion that is broken.
    watcher = _watcher()
    with caplog.at_level(logging.WARNING, logger=sensor_watcher.__name__):
        watcher._report_template_error("t1", TASK, CFG, "'stat' is undefined")
    logged = _warnings(caplog)[0]
    assert "Service the printer" in logged
    assert "sensor.demo_printer_hours" in logged
    assert "'stat' is undefined" in logged


def test_a_different_error_is_reported_again(caplog):
    # A template that starts failing differently is new information.
    watcher = _watcher()
    with caplog.at_level(logging.WARNING, logger=sensor_watcher.__name__):
        watcher._report_template_error("t1", TASK, CFG, "'stat' is undefined")
        watcher._report_template_error("t1", TASK, CFG, "division by zero")
    assert len(_warnings(caplog)) == 2


def test_each_task_is_tracked_on_its_own(caplog):
    # A companion's tasks share a template, so they share an error — but one task going
    # quiet must not silence its neighbours.
    watcher = _watcher()
    with caplog.at_level(logging.WARNING, logger=sensor_watcher.__name__):
        watcher._report_template_error("t1", TASK, CFG, "'stat' is undefined")
        watcher._report_template_error("t2", TASK, CFG, "'stat' is undefined")
    assert len(_warnings(caplog)) == 2


def test_a_good_render_clears_the_record_so_a_relapse_is_reported(caplog):
    # Breaking, being fixed, then breaking again is two separate events.
    watcher = _watcher()
    with caplog.at_level(logging.WARNING, logger=sensor_watcher.__name__):
        watcher._report_template_error("t1", TASK, CFG, "'stat' is undefined")
        watcher._report_template_error("t1", TASK, CFG, None)
        watcher._report_template_error("t1", TASK, CFG, "'stat' is undefined")
    assert len(_warnings(caplog)) == 2
    assert "t1" not in _watcher()._template_errors


def test_a_render_that_works_logs_nothing(caplog):
    watcher = _watcher()
    with caplog.at_level(logging.WARNING, logger=sensor_watcher.__name__):
        watcher._report_template_error("t1", TASK, CFG, None)
    assert _warnings(caplog) == []


def _debug_and_warnings(caplog):
    return (
        [r for r in caplog.records if r.levelno == logging.DEBUG],
        [r for r in caplog.records if r.levelno == logging.WARNING],
    )


@pytest.mark.parametrize("state", ["unavailable", "unknown"])
def test_a_dead_entity_is_logged_at_debug_not_warning(caplog, state):
    # A device that stopped reporting is the expected case for a template trigger: the
    # task stays undecided, and a warning for each quiet device buried the log (#653).
    watcher = _watcher(state)
    with caplog.at_level(logging.DEBUG, logger=sensor_watcher.__name__):
        watcher._report_template_error("t1", TASK, CFG, "'stat' is undefined")
    debug, warnings = _debug_and_warnings(caplog)
    assert warnings == []
    assert len(debug) == 1
    assert "Service the printer" in debug[0].getMessage()


def test_a_live_entity_with_a_broken_template_is_still_a_warning(caplog):
    watcher = _watcher("on")
    with caplog.at_level(logging.DEBUG, logger=sensor_watcher.__name__):
        watcher._report_template_error("t1", TASK, CFG, "'stat' is undefined")
    debug, warnings = _debug_and_warnings(caplog)
    assert len(warnings) == 1
    assert debug == []


def test_a_missing_entity_with_a_broken_template_is_still_a_warning(caplog):
    # No state object at all is not the "device went quiet" case: the template names
    # an entity that does not exist, which a user needs to hear about.
    watcher = _watcher(None)
    with caplog.at_level(logging.DEBUG, logger=sensor_watcher.__name__):
        watcher._report_template_error("t1", TASK, CFG, "'stat' is undefined")
    assert len(_debug_and_warnings(caplog)[1]) == 1


def test_a_dead_entity_error_is_logged_once(caplog):
    watcher = _watcher("unavailable")
    with caplog.at_level(logging.DEBUG, logger=sensor_watcher.__name__):
        for _ in range(4):
            watcher._report_template_error("t1", TASK, CFG, "'stat' is undefined")
    assert len(_debug_and_warnings(caplog)[0]) == 1


@pytest.mark.parametrize(("disabled", "warnings"), [(False, 0), (True, 1)])
def test_a_registered_entity_with_no_state_yet(caplog, registry, disabled, warnings):
    # Its integration has not written a state yet, so no user can correct this. A
    # disabled entity never gets a state, so the user must hear about it.
    registry[CFG["entity_id"]] = types.SimpleNamespace(disabled=disabled)
    watcher = _watcher(None)
    with caplog.at_level(logging.DEBUG, logger=sensor_watcher.__name__):
        watcher._report_template_error("t1", TASK, CFG, "float got 'None'")
    debug, warned = _debug_and_warnings(caplog)
    assert (len(debug), len(warned)) == (1 - warnings, warnings)


LIFE = declarative_presets._trigger("life_low", [{"keys": ["a"], "limit": 24}])
LIFE_CFG = {**CFG, "template": LIFE["template"]}


@pytest.mark.parametrize("attributes", [{}, {"unit_of_measurement": None}])
def test_a_life_preset_on_an_entity_with_no_unit_is_not_a_warning(caplog, attributes):
    watcher = _watcher("30", **attributes)
    with caplog.at_level(logging.DEBUG, logger=sensor_watcher.__name__):
        watcher._report_template_error("t1", TASK, LIFE_CFG, "no unit")
    debug, warnings = _debug_and_warnings(caplog)
    assert (len(debug), warnings) == (1, [])


def test_a_life_preset_on_an_entity_with_an_unknown_unit_is_still_a_warning(caplog):
    # The unit is there, and the preset cannot read it. That is a fault to report.
    watcher = _watcher("30", unit_of_measurement="fortnights")
    with caplog.at_level(logging.DEBUG, logger=sensor_watcher.__name__):
        watcher._report_template_error("t1", TASK, LIFE_CFG, "no fortnights")
    assert len(_debug_and_warnings(caplog)[1]) == 1


def test_a_typo_warns_when_the_quiet_entity_reports(caplog):
    # The first failure was on a dead entity, so it was logged at DEBUG. The same error
    # on a live entity is a fault of the template. It then warns once, also when the
    # entity goes away and comes back.
    watcher = _watcher("unavailable")
    states = watcher._hass.states
    with caplog.at_level(logging.DEBUG, logger=sensor_watcher.__name__):
        for state in ("unavailable", "on", "unavailable", "on"):
            states._state = state
            watcher._report_template_error("t1", TASK, CFG, "'stat' is undefined")
    debug, warnings = _debug_and_warnings(caplog)
    assert (len(debug), len(warnings)) == (1, 1)
