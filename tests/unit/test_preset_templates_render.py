"""Every preset task template renders in Home Assistant without a log warning.

A preset task template runs lax on purpose: a missing attribute reads as empty and the
text falls back (``attributes.get('latest_version') or 'unknown'``). But Home Assistant
logs a "Template variable warning" for each dot access to a key that is not there
(``attributes.latest_version``), so an ``update`` entity with no ``latest_version``
filled the log on every reconcile pass (#653).

Home Assistant's own template engine is the only judge of this, so the tests render
each shipped name and notes template, in every language, against an entity with no
attributes. The scan test needs no Home Assistant: it reads the template text.
"""

import logging
import re
from typing import Any

import pytest

pytest.importorskip("homeassistant.helpers.template")
pytest.importorskip("homeassistant.util.hass_dict")
pytest.importorskip("pytest_homeassistant_custom_component")

from custom_components.home_keeper import declarative_presets as presets
from custom_components.home_keeper import template_context

FIELDS = ("name_template", "notes_template")
DOT_ACCESS = re.compile(r"\battributes\.(?!get\b)([A-Za-z_]\w*)")


def _strings(value: Any) -> list[str]:
    """Every string in *value*, which is a string or a nest of dicts and lists."""
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [s for v in value.values() for s in _strings(v)]
    if isinstance(value, list):
        return [s for v in value for s in _strings(v)]
    return []


def preset_template_texts() -> list[tuple[str, str]]:
    """``(where, source)`` for each name and notes template of each preset."""
    found: list[tuple[str, str]] = []
    for preset in presets.CATALOG_PRESETS:
        template = preset["default_spec"].get("task_template") or {}
        for field in FIELDS:
            for text in _strings(template.get(field)):
                found.append((f"{preset['id']} {field}", text))
    for table in (presets.PRESET_TASK_TEXT, presets._LEGACY_TASK_TEXT):
        for preset_id, fields in table.items():
            for field in FIELDS:
                for lang, text in (fields.get(field) or {}).items():
                    found.append((f"{preset_id} {field} [{lang}]", text))
    return found


def test_the_scan_finds_the_templates():
    # A scan that finds nothing would pass every test below for the wrong reason.
    texts = [text for _, text in preset_template_texts()]
    assert len(texts) > 100
    assert any("latest_version" in text for text in texts)


def test_no_preset_template_reads_an_attribute_with_a_dot():
    bad = [
        f"{where}: attributes.{m[1]} -> use attributes.get('{m[1]}')"
        for where, text in preset_template_texts()
        for m in DOT_ACCESS.finditer(text)
    ]
    assert not bad, (
        "A preset reads an attribute with .get(), never with a dot. Home Assistant "
        "logs a 'Template variable warning' for a dot access to a key that an entity "
        "lacks, and the shipped text must not rely on any other guard:\n"
        + "\n".join(bad)
    )


@pytest.mark.parametrize("domain", ["update", "sensor"])
async def test_every_preset_template_renders_without_a_warning(hass, caplog, domain):
    entity_id = f"{domain}.bare"
    hass.states.async_set(entity_id, "on")  # no attributes at all
    entry = {"entity_id": entity_id, "platform": "demo"}
    variables = template_context.template_variables(hass, entry)
    assert variables["attributes"] == {}
    # A plain dict, as Home Assistant itself gives a template: the shipped text must
    # not lean on ``template_context.Attributes`` to stay quiet. That object is a second
    # guard (test_template_attributes.py).
    variables["attributes"] = dict(variables["attributes"])
    variables["task_name"] = "Task"
    caplog.set_level(logging.DEBUG)
    for where, source in preset_template_texts():
        caplog.clear()
        template_context.cached_template(hass, source).async_render(
            variables, parse_result=False
        )
        noisy = [
            r.getMessage()
            for r in caplog.records
            if r.levelno >= logging.WARNING or "Template variable" in r.getMessage()
        ]
        assert not noisy, f"{where}: {source!r} logged {noisy}"
