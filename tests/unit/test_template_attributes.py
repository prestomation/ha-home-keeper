"""A missing attribute reads as ``None`` in a task template, with no log warning (#653).

``attributes`` is the state attributes of the entity. Home Assistant logs a "Template
variable warning" for each read of a key that is not there, so a template that was
saved as ``{{ attributes.latest_version }}`` filled the log for an entity without it.
The context object answers ``None`` for a missing key, so both ``attributes.foo`` and
``attributes['foo']`` stay quiet.

The strict trigger render must not. A missing key there is the indeterminate case: the
task neither arms nor clears. ``{{ attributes.level | float(0) > 5 }}`` on a dead
device would read ``0`` and decide "false", and a binding with ``clear_on_recover``
would then complete the armed task. Both paths run in Home Assistant's own template
engine, because only it says what it logs.
"""

import logging

import pytest

pytest.importorskip("homeassistant.helpers.template")
pytest.importorskip("homeassistant.util.hass_dict")
pytest.importorskip("pytest_homeassistant_custom_component")

try:
    from custom_components.home_keeper import sensor_watcher, template_context
except ImportError as err:  # pragma: no cover - the lane without a real HA
    pytest.skip(f"needs a real Home Assistant: {err}", allow_module_level=True)

ENTITY = "sensor.bare"


@pytest.fixture
def variables(hass):
    hass.states.async_set(ENTITY, "on", {"unit_of_measurement": "W"})
    return template_context.template_variables(
        hass, {"entity_id": ENTITY, "platform": "demo"}
    )


def _render(hass, source, variables):
    return template_context.cached_template(hass, source).async_render(
        variables, parse_result=False
    )


@pytest.mark.parametrize(
    "source",
    [
        "{{ attributes.latest_version }}",
        "{{ attributes['latest_version'] }}",
        "{{ attributes.latest_version or 'unknown' }}",
    ],
)
async def test_a_missing_attribute_reads_as_none_without_a_warning(
    hass, caplog, variables, source
):
    caplog.set_level(logging.DEBUG)
    rendered = _render(hass, source, variables)
    assert rendered in ("None", "unknown")
    assert "Template variable" not in caplog.text


async def test_the_attributes_still_act_as_a_dict(hass, caplog, variables):
    caplog.set_level(logging.DEBUG)
    assert _render(hass, "{{ attributes.unit_of_measurement }}", variables) == "W"
    assert (
        _render(hass, "{{ attributes.get('unit_of_measurement') }}", variables) == "W"
    )
    assert _render(hass, "{{ attributes.get('nope') }}", variables) == "None"
    assert _render(hass, "{{ 'nope' in attributes }}", variables) == "False"
    assert (
        _render(hass, "{{ 'unit_of_measurement' in attributes }}", variables) == "True"
    )
    assert (
        _render(hass, "{{ attributes | list }}", variables) == "['unit_of_measurement']"
    )
    assert "Template variable" not in caplog.text


async def test_a_missing_key_is_not_added_by_reading_it(hass, variables):
    _render(hass, "{{ attributes.nope }}", variables)
    assert "nope" not in variables["attributes"]


async def test_the_strict_trigger_render_still_fails_on_a_missing_attribute(
    hass, variables
):
    # The context object answers None, so a strict render given it as it is would read
    # 0 here and answer False. render_template_result must hand the template a plain
    # dict, so that the missing key is an error and the task stays undecided.
    result, error = sensor_watcher.render_template_result(
        hass, "{{ attributes.level | float(0) > 5 }}", variables
    )
    assert result is None
    assert error and "level" in error


async def test_the_strict_trigger_render_reads_a_real_attribute(hass, variables):
    result, error = sensor_watcher.render_template_result(
        hass, "{{ attributes.unit_of_measurement == 'W' }}", variables
    )
    assert (result, error) == (True, None)
