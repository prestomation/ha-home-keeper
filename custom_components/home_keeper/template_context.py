"""The Jinja render context Home Keeper hands every user-written template.

Two surfaces render user templates, and they must see the same names:

* a declarative companion's ``name_template`` / ``notes_template``, rendered per
  matched entity by :mod:`declarative_companion_sync`;
* a ``template``-mode sensor binding's trigger, rendered per evaluation pass by
  :mod:`sensor_watcher`.

The context lived in ``DeclarativeCompanionSync`` while only the first surface
existed. It moved here rather than growing a second copy, because
``declarative_companion_sync`` imports ``sensor_watcher`` (for
``async_mark_tasks_new``), so the watcher cannot import it back. A second copy is
worse than the import cycle it avoids: the two would drift, and a companion's task name
would then read a different ``{{ state }}`` from the trigger that opened it.

HA-bound: it reads the entity, device and area registries. The pure side never calls
it.
"""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers import (
    area_registry as ar,
)
from homeassistant.helpers import (
    device_registry as dr,
)
from homeassistant.helpers import (
    entity_registry as er,
)
from homeassistant.helpers.template import Template
from homeassistant.util.hass_dict import HassKey

from .declarative_companions import effective_area_id
from .device_compat import device_name as shown_device_name
from .device_compat import resolve_device

# Templates Home Keeper has already compiled, per config entry's Home Assistant.
#
# Home Assistant caches compiled template code on its shared environment, but
# ``TemplateEnvironment.template_cache`` is a **WeakValueDictionary**: the only strong
# reference to the compiled code is the ``Template`` object's own ``_compiled_code``.
# Build a fresh ``Template`` for each entity and the previous one is collected, the
# cache entry goes with it, and every render re-parses the Jinja source.
#
# That is 90x the cost of the render it precedes — ~500us to parse against ~6us to
# render — so a companion at the 500-entity cap spent about a quarter of a second of
# event-loop time parsing one unchanged expression, on every pass. Holding the
# ``Template`` keeps Home Assistant's own cache warm and the parse happens once.
#
# Capped, because the companion preview renders on every keystroke and each draft is a
# different source: without a bound, typing a template would grow this forever.
#
# Keyed by ``(strict, source)`` rather than by source alone. ``Template`` asserts that
# ``strict`` never changes for one object, and the two callers disagree: a trigger
# renders strict so a typo cannot read as false, while a task name renders lax so
# ``{{ attributes.latest_version or 'unknown' }}`` falls back. Sharing one object
# between them would trip that assertion the first time a user wrote the same text in
# both boxes.
_TEMPLATE_CACHE: HassKey[dict[tuple[bool, str], Template]] = HassKey(
    "home_keeper_template_cache"
)
_TEMPLATE_CACHE_MAX = 64


def cached_template(
    hass: HomeAssistant, source: str, *, strict: bool = False
) -> Template:
    """A ``Template`` for *source*, reused across entities and evaluation passes.

    Reuse is safe because rendering does not mutate the template: ``async_render``
    takes its variables per call, which is how Home Assistant drives its own
    config-defined templates. Callers must keep the render flags constant, though —
    ``Template`` asserts that ``limited`` and ``strict`` never change for one object —
    so *strict* is part of the cache key and callers pass the same value every time.

    Kept on ``hass.data`` rather than in a module-level dict so the cache cannot
    outlive the Home Assistant it is bound to.
    """
    cache = hass.data.get(_TEMPLATE_CACHE)
    if cache is None:
        cache = hass.data[_TEMPLATE_CACHE] = {}
    key = (strict, source)
    template = cache.get(key)
    if template is None:
        if len(cache) >= _TEMPLATE_CACHE_MAX:
            # Plain FIFO rather than an LRU: the entries worth keeping are the handful
            # of saved companions that render every pass, and they are re-added the next
            # time they render. The churn this bounds is a preview draft, which is
            # never rendered twice.
            cache.pop(next(iter(cache)))
        template = cache[key] = Template(source, hass)
    return template


def ensure_valid(hass: HomeAssistant, source: str) -> None:
    """Raise ``TemplateError`` when *source* does not compile.

    A check only, so it uses no cache entry: a draft that is never saved must not
    push a saved template out of the cache.
    """
    Template(source, hass).ensure_valid()


def registry_projection(hass: HomeAssistant, entity_id: str) -> dict[str, Any]:
    """The registry fields :func:`template_variables` needs, for *entity_id*.

    Falls back to a projection carrying only the ``entity_id``. A managed task always
    names its entity, but the registry entry can already be gone (the entity was
    removed and the reconcile pass that drops the task has not run yet), and a
    template-mode task can be bound to an entity that has no registry entry at all.
    The templates that read ``{{ entity_id }}`` and the live state still render.
    """
    found = er.async_get(hass).async_get(entity_id)
    if found is None:
        return {"entity_id": entity_id}
    device = dr.async_get(hass).async_get(found.device_id) if found.device_id else None
    return {
        "entity_id": found.entity_id,
        "device_id": found.device_id,
        # The effective area, as a companion's selection pass projects it: most entities
        # take their area from their device. With the entity's own area alone, a
        # trigger that reads ``area_id`` would disagree with the companion preview and
        # with the task notes for the same entity.
        "area_id": effective_area_id(found.area_id, device.area_id if device else None),
        "platform": found.platform,
        "name": found.name,
        "original_name": found.original_name,
        "translation_key": found.translation_key,
    }


class Attributes(dict[str, Any]):
    """The ``attributes`` of a task template: a dict where a missing key reads ``None``.

    Home Assistant logs a "Template variable warning" for each read of a key that a
    plain dict lacks, so ``{{ attributes.latest_version or 'unknown' }}`` filled the log
    for an update entity with no such attribute (#653). Here ``attributes.foo`` and
    ``attributes['foo']`` give ``None`` and log nothing, and ``.get()``, ``in``,
    iteration and real keys work as on a dict. Reading a key does not add it.

    Only the lax name and notes render gets this object. A strict trigger render takes
    a plain dict (``sensor_watcher.render_template_result``): there a missing key is the
    indeterminate case and must stay an error, not read as ``0`` or ``False``.
    """

    def __missing__(self, key: str) -> None:
        return None


def template_variables(hass: HomeAssistant, entry: dict[str, Any]) -> dict[str, Any]:
    """Assemble the Jinja render context for one entity.

    *entry* is a registry projection — either the one a declarative companion's
    selection pass already built, or the one :func:`registry_projection` builds for a
    lone entity id. Only the keys listed below are read, so both shapes fit.

    The context flattens registry + state + device + area lookups so a template writer
    only ever sees ``{{ device_name }}`` — never ``{{ device.name_by_user or
    device.name }}``. Attribute access on the entity's state is exposed as
    ``attributes.<key>`` so a Firmware Update template can say
    ``{{ attributes.latest_version }}``. A missing key reads ``None`` and logs nothing
    (:class:`Attributes`). Shipped presets still use ``.get()``, as a second guard.

    These names are a public contract: they appear in the panel's helper text, in the
    User Guide, and in every declarative companion a user has already saved. Add to
    them freely; never rename one.
    """
    entity_id = entry["entity_id"]
    state = hass.states.get(entity_id)
    friendly = None
    state_value: Any = None
    attributes = Attributes()
    if state is not None:
        state_value = state.state
        attributes = Attributes(state.attributes)
        friendly = attributes.get("friendly_name")
    friendly = friendly or entry.get("name") or entry.get("original_name") or entity_id
    device_name = None
    if entry.get("device_id"):
        device = resolve_device(dr.async_get(hass), entry["device_id"])
        device_name = shown_device_name(device) or None
    area_name = None
    if entry.get("area_id"):
        area = ar.async_get(hass).async_get_area(entry["area_id"])
        if area:
            area_name = area.name
    return {
        "entity_id": entity_id,
        "friendly_name": friendly,
        "device_id": entry.get("device_id"),
        "device_name": device_name,
        "area_id": entry.get("area_id"),
        "area_name": area_name,
        "integration": entry.get("platform"),
        "translation_key": entry.get("translation_key"),
        "state": state_value,
        "attributes": attributes,
    }
