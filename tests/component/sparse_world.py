"""The sparse world: for each preset, entities that have only what they must have.

A demo entity has every attribute, so it hides a template that reads one with no
guard. #653 came from a real home where an ``update`` entity had no
``latest_version``. This module builds the entities of such a home from the presets
themselves: 1 entity for each key that a preset selects, with a state and no
attributes.

:data:`KINDS` is the only list that a person keeps. A preset of a known kind gets its
entities with no work here. A preset of a new kind has no row, and :func:`kind_of`
fails with the row to add.
"""

from __future__ import annotations

import importlib.util
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

STUBS = Path(__file__).parents[1] / "integration" / "stubs"

#: More than each limit in the catalog (``preset_registry.MAX_LIMIT`` is 1000000).
HIGH = "9999999"
LOW = "0"

Reading = Callable[[dict[str, Any]], str]


class NoSparseEntityError(AssertionError):
    """A preset has no entity in the sparse world."""


@dataclass(frozen=True)
class Kind:
    """How to make a sparse entity for 1 kind of preset.

    ``calm`` and ``due`` give the state that keeps a task dormant and the state that
    arms it, from the trigger. ``needs`` holds the attributes without which the
    trigger cannot decide. The task must then stay as it is.
    """

    calm: Reading
    due: Reading
    object_id: str = "bare"
    needs: dict[str, str] = field(default_factory=dict)


def _always(state: str) -> Reading:
    return lambda _trigger: state


def _other_state(trigger: dict[str, Any]) -> str:
    return "on" if trigger["state"] == "off" else "off"


def _trigger_state(trigger: dict[str, Any]) -> str:
    return str(trigger["state"])


def _hours_ago(hours: int) -> Reading:
    return lambda _trigger: (dt_util.utcnow() - timedelta(hours=hours)).isoformat()


#: 1 row for each kind of preset. The key is the shape of an integration preset, or the
#: id of a general preset, and the entity domain.
KINDS: dict[tuple[str, str], Kind] = {
    ("device_pulse", "binary_sensor"): Kind(_other_state, _trigger_state),
    ("firmware_update_available", "update"): Kind(_other_state, _trigger_state),
    ("device_stopped_reporting", "sensor"): Kind(
        _hours_ago(0), _hours_ago(72), object_id="bare_last_seen"
    ),
    ("percent_low", "sensor"): Kind(_always(HIGH), _always(LOW)),
    # The unit says if the reading is a percentage or a time.
    ("life_low", "sensor"): Kind(
        _always(HIGH), _always(LOW), needs={"unit_of_measurement": "h"}
    ),
    ("wear_high", "sensor"): Kind(_always(LOW), _always(HIGH)),
    ("reading_low", "sensor"): Kind(_always(HIGH), _always(LOW)),
    ("reading_high", "sensor"): Kind(_always(LOW), _always(HIGH)),
    ("alert", "sensor"): Kind(_other_state, _trigger_state),
    ("alert", "binary_sensor"): Kind(_other_state, _trigger_state),
}


def kind_key(preset: Any) -> tuple[str, str]:
    """The key of *preset* in :data:`KINDS`."""
    return (
        preset.get("shape") or preset["id"],
        preset["default_spec"]["selection"].get("domain") or "",
    )


def kind_of(preset: Any) -> Kind:
    """The kind of *preset*, or an error that says which row to add."""
    key = kind_key(preset)
    kind = KINDS.get(key)
    if kind is None:
        raise NoSparseEntityError(
            f"Preset {preset['id']} has no sparse entity. Add a row for {key} to "
            "KINDS in tests/component/sparse_world.py, with the state that arms its "
            "task and the state that does not."
        )
    return kind


# ``attributes.x``, ``attributes['x']`` and ``attributes.get('x')`` in a template.
_READS = re.compile(
    r"\battributes(?:\.get\(\s*['\"](\w+)|\[\s*['\"](\w+)|\.(?!get\()(\w+))"
)


def none_attributes(preset: dict[str, Any]) -> dict[str, None]:
    """Each attribute that *preset* reads, and the common ones, with the value None."""
    spec = preset["default_spec"]
    texts = [
        str(spec["trigger"].get("template") or ""),
        *(str(text) for text in spec["task_template"].values()),
    ]
    names = {next(filter(None, m)) for text in texts for m in _READS.findall(text)}
    return dict.fromkeys(
        sorted(names | {"friendly_name", "device_class", "unit_of_measurement"})
    )


def add_entities(
    hass: HomeAssistant, preset: dict[str, Any], *, device: bool
) -> list[str]:
    """Register 1 entity for each key that *preset* selects. Return the entity ids.

    The registry gets only the fields that the selection reads. With *device*, all the
    entities are on 1 device that has an identifier and no name. No state is written.
    """
    kind = kind_of(preset)
    selection = preset["default_spec"]["selection"]
    platform = selection.get("target_integration") or "sparse_demo"
    entry = MockConfigEntry(domain=platform)
    entry.add_to_hass(hass)
    device_id = None
    if device:
        device_id = (
            dr.async_get(hass)
            .async_get_or_create(
                config_entry_id=entry.entry_id, identifiers={(platform, "bare")}
            )
            .id
        )
    registry = er.async_get(hass)
    return [
        registry.async_get_or_create(
            selection["domain"],
            platform,
            f"sparse_{key}",
            suggested_object_id=f"{key}_{kind.object_id}" if key else kind.object_id,
            config_entry=entry,
            device_id=device_id,
            translation_key=key,
            original_device_class=selection.get("device_class"),
        ).entity_id
        for key in selection.get("translation_keys") or [None]
    ]


def stub_registrations() -> dict[str, dict[str, Any]]:
    """The ``register_presets`` data of each companion stub in this repository."""
    found: dict[str, dict[str, Any]] = {}
    for path in sorted(STUBS.glob("*/__init__.py")):
        name = f"sparse_world_stub_{path.parent.name}"
        module_spec = importlib.util.spec_from_file_location(name, path)
        assert module_spec is not None and module_spec.loader is not None
        module = importlib.util.module_from_spec(module_spec)
        module_spec.loader.exec_module(module)
        if hasattr(module, "PRESETS"):
            found[path.parent.name] = module.PRESETS
    return found


#: A companion whose rows use every shape, with 1 limit and with a limit for each key.
#: A limit for each key makes the trigger a template that the shipped catalog has only
#: for some shapes.
SPARSE_COMPANION: dict[str, Any] = {
    "domain": "sparse_companion",
    "duty_names": {"check_it": {"en": "Check it"}},
    "rows": [
        {
            "domain": f"sparse_{name}",
            "brand": "Sparse",
            "icon": "mdi:test-tube",
            "duties": [
                *(
                    {
                        "duty": "check_it",
                        "shape": shape,
                        "keys": [f"{shape}_{limit}"],
                        "limit": limit,
                    }
                    for shape in (
                        "percent_low",
                        "life_low",
                        "wear_high",
                        "reading_low",
                        "reading_high",
                    )
                    for limit in limits
                ),
                *(
                    {
                        "duty": "check_it",
                        "shape": "alert",
                        "platform": platform,
                        "keys": [f"alert_{platform}"],
                        "state": "on",
                    }
                    for platform in ("sensor", "binary_sensor")
                ),
            ],
        }
        for name, limits in (("one_limit", (20,)), ("two_limits", (20, 30)))
    ],
}
