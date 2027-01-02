"""Pure logic for declarative companions.

A **declarative companion** is a Home-Keeper-owned spec (target integration +
entity filters + sensor-task trigger + Jinja-templated task fields) that expands
into one managed sensor task per matching entity. Unlike a hand-coded glue
integration (Battery Notes, Pawsistant) it needs no separate repo — users create
them from the panel, or install one from a shipped preset (see
``declarative_presets.py``).

This module owns:

* :func:`normalize_declarative_companion` — spec validation, mirroring
  :func:`models.normalize_sensor`'s edge-fail contract.
* :func:`expand_spec` — the selection pass: which entities match the spec's
  filters, keyed by the survives-rename ``entity_registry_id``.
* :func:`reconcile_declarative_tasks` — the diff pass: creates / updates /
  removes managed tasks against the current set of matched entities. Same
  ``(new_tasks, ops, changed)`` return shape as
  :func:`problem_tasks.reconcile_problem_tasks`.
* :func:`build_managed_by` — the ownership block stamped on every managed task.

The reconciler (``declarative_companion_sync.py``) handles the HA-bound bits:
enumerating the entity registry, rendering Jinja templates for name/notes, and
firing the store hook that persists the diff. State watching is delegated:
expanded tasks look like normal sensor tasks (``recurrence_type = "sensor"`` with
a full ``sensor`` block), so the existing ``SensorTaskWatcher`` handles arm/clear.

No HA imports here — every branch is unit-testable with plain dicts (see
``tests/unit/test_declarative_companions.py``). The renderer that needs
``hass.helpers.template.Template`` lives on the HA-bound side.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Collection, Iterable, Mapping
from datetime import datetime
from typing import Any

from . import due_cause, meter_log, models
from .backend_i18n import resolve_string
from .const import (
    DOMAIN,
    MAX_DECLARATIVE_ENTITY_REGEX_LEN,
    MAX_DECLARATIVE_MATCH_HARD,
    MAX_DECLARATIVE_NAME_TEMPLATE_LEN,
    MAX_DECLARATIVE_NOTES_TEMPLATE_LEN,
    MAX_DECLARATIVE_SPEC_DESCRIPTION_LEN,
    MAX_DECLARATIVE_SPEC_NAME_LEN,
    MAX_DECLARATIVE_TASK_NAME_LEN,
    MAX_DECLARATIVE_TRANSLATION_KEY_LEN,
    MAX_DECLARATIVE_TRANSLATION_KEYS,
    MAX_ENTITY_ID_LEN,
    REC_SENSOR,
    SENSOR_MODE_AVAILABILITY,
    SENSOR_MODE_USAGE,
    TASK_SOURCE_DECLARATIVE_COMPANION,
)
from .models import TaskValidationError

# Fields the reconciler owns and rewrites from the spec on every pass; user edits
# through the update_task service are stripped by ``models.merge_update``, and the
# panel's task form leaves them out. ``notes`` joins them only when the spec has a
# notes template (see :func:`owns_notes`). ``labels`` never does: the spec adds and
# removes its own labels when it is saved (:func:`apply_template_label_diff`), and
# any other label on a task belongs to the person who put it there.
_LOCKED_FIELDS = ["name", "recurrence_type", "device_id", "area_id", "sensor"]


class DeclarativeCompanionValidationError(TaskValidationError):
    """Raised when a declarative-companion spec fails validation.

    Subclasses :class:`TaskValidationError` so callers already trapping the
    parent (the ``add_task`` service edge, ``store.async_add_task``) still catch
    it, but a caller wanting a spec-specific message can distinguish it.
    """


def _clean_str(value: Any, field: str, max_len: int, *, required: bool = False) -> str:
    """Trim *value* to a string; enforce ``max_len``; empty allowed unless *required*.

    Wrapped so every string field on a spec fails the same way and the caller
    doesn't build strings.strip() + length checks by hand at each field.
    """
    if value is None:
        text = ""
    elif isinstance(value, str):
        text = value.strip()
    else:
        raise DeclarativeCompanionValidationError(f"{field} must be a string")
    if required and not text:
        raise DeclarativeCompanionValidationError(f"{field} is required")
    if len(text) > max_len:
        raise DeclarativeCompanionValidationError(
            f"{field} must be <= {max_len} characters"
        )
    return text


def _clean_id_list(value: Any, field: str) -> list[str]:
    """Normalize a filter-list-of-ids to a de-duplicated list of stripped strings.

    Accepts a list/tuple of strings or a single string; falsy input becomes ``[]``.
    Same shape as :func:`models.normalize_labels` but reused here rather than imported
    so ``TaskValidationError`` from that helper doesn't leak through with a labels
    message on an area-id list.
    """
    if value in (None, "", []):
        return []
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, (list, tuple)):
        raise DeclarativeCompanionValidationError(f"{field} must be a list")
    if len(value) > MAX_DECLARATIVE_TRANSLATION_KEYS:
        raise DeclarativeCompanionValidationError(
            f"{field} must have <= {MAX_DECLARATIVE_TRANSLATION_KEYS} entries"
        )
    seen: set[str] = set()
    result: list[str] = []
    for item in value:
        if not isinstance(item, str):
            raise DeclarativeCompanionValidationError(
                f"{field} entries must be strings"
            )
        text = item.strip()
        if len(text) > MAX_ENTITY_ID_LEN:
            raise DeclarativeCompanionValidationError(
                f"{field} entries must be at most {MAX_ENTITY_ID_LEN} characters"
            )
        if text and text not in seen:
            seen.add(text)
            result.append(text)
    return result


def _normalize_selection(data: Any) -> dict[str, Any]:
    """Validate the entity-selection block on a spec.

    Every field is optional individually; an empty selection would match every entity
    in the HA config, which is guarded downstream by ``MAX_DECLARATIVE_MATCH_HARD``.
    The regex is only *compiled* (validated) here; the reconciler recompiles under a
    ``functools.lru_cache`` to avoid re-parsing on every reconcile pass.
    """
    if data is None:
        data = {}
    if not isinstance(data, dict):
        raise DeclarativeCompanionValidationError("selection must be a mapping")
    result: dict[str, Any] = {}
    target_integration = _clean_str(
        data.get("target_integration"), "selection.target_integration", 100
    )
    if target_integration:
        result["target_integration"] = target_integration
    domain = _clean_str(data.get("domain"), "selection.domain", 100)
    if domain:
        result["domain"] = domain
    device_class = _clean_str(data.get("device_class"), "selection.device_class", 100)
    if device_class:
        result["device_class"] = device_class
    entity_regex = _clean_str(
        data.get("entity_regex"),
        "selection.entity_regex",
        MAX_DECLARATIVE_ENTITY_REGEX_LEN,
    )
    if entity_regex:
        try:
            re.compile(entity_regex)
        except re.error as err:
            raise DeclarativeCompanionValidationError(
                f"selection.entity_regex is not a valid regex: {err}"
            ) from err
        result["entity_regex"] = entity_regex
    translation_keys = _clean_id_list(
        data.get("translation_keys"), "selection.translation_keys"
    )
    _check_translation_keys(translation_keys, "selection.translation_keys")
    if translation_keys:
        result["translation_keys"] = translation_keys
    for field in (
        "device_ids",
        "area_ids",
        "label_ids",
        "exclude_entity_ids",
        "exclude_device_ids",
        "exclude_area_ids",
        "exclude_label_ids",
    ):
        result[field] = _clean_id_list(data.get(field), f"selection.{field}")
    return result


def _check_translation_keys(keys: list[str], field: str) -> None:
    """Refuse a key list longer, or a key longer, than the limits allow."""
    if len(keys) > MAX_DECLARATIVE_TRANSLATION_KEYS:
        raise DeclarativeCompanionValidationError(
            f"{field} must have <= {MAX_DECLARATIVE_TRANSLATION_KEYS} entries"
        )
    for key in keys:
        if len(key) > MAX_DECLARATIVE_TRANSLATION_KEY_LEN:
            raise DeclarativeCompanionValidationError(
                f"{field} entries must be <= "
                f"{MAX_DECLARATIVE_TRANSLATION_KEY_LEN} characters"
            )


def _normalize_task_names(value: Any) -> dict[str, str]:
    """Validate ``task_template.task_names``: entity key -> plain-text task name.

    The table gives each matched entity its own ``{{ task_name }}``, looked up by the
    entity's ``translation_key``. A blank name is dropped rather than stored, because
    a blank name and a missing one mean the same thing: fall back to the entity name
    (see :func:`task_name_for`).
    """
    if value in (None, "", {}):
        return {}
    if not isinstance(value, dict):
        raise DeclarativeCompanionValidationError(
            "task_template.task_names must be a mapping"
        )
    result: dict[str, str] = {}
    for raw_key, raw_name in value.items():
        if not isinstance(raw_key, str):
            raise DeclarativeCompanionValidationError(
                "task_template.task_names keys must be strings"
            )
        key = raw_key.strip()
        if not key:
            continue
        name = _clean_str(
            raw_name, "task_template.task_names value", MAX_DECLARATIVE_TASK_NAME_LEN
        )
        if name:
            result[key] = name
    _check_translation_keys(list(result), "task_template.task_names")
    return result


def task_name_for(
    task_template: dict[str, Any], entry: dict[str, Any], fallback: str
) -> str:
    """The ``{{ task_name }}`` for one matched entity.

    The template's ``task_names`` entry for the entity's ``translation_key``, else
    *fallback* (the caller passes the entity's friendly name), so a template that
    reads it never renders empty. *task_template* is passed rather than the spec so
    the caller can hand in the localized copy (see
    ``declarative_presets.localized_task_template``).
    """
    names = task_template.get("task_names") or {}
    key = entry.get("translation_key")
    if key and names.get(key):
        return str(names[key])
    return fallback


def _normalize_task_template(data: Any) -> dict[str, Any]:
    """Validate the task-template block on a spec.

    Jinja source strings are validated for length and non-emptiness (``name_template``
    only) — actual template compilation happens on the HA-bound side where a
    ``hass`` object is in scope. ``labels`` passes through with a light shape check
    and is stamped onto the materialized task.

    The v1 shape also accepted ``category`` and ``priority``, and nothing ever read
    them: :func:`_build_task` stamps ``labels`` alone, and a Home Keeper task has no
    category or priority field to stamp them onto. They are dropped here rather than
    refused, because a spec written when the service still advertised them would
    otherwise fail validation on load and be dropped whole.
    """
    if data is None:
        data = {}
    if not isinstance(data, dict):
        raise DeclarativeCompanionValidationError("task_template must be a mapping")
    result: dict[str, Any] = {}
    result["name_template"] = _clean_str(
        data.get("name_template"),
        "task_template.name_template",
        MAX_DECLARATIVE_NAME_TEMPLATE_LEN,
        required=True,
    )
    notes_template = _clean_str(
        data.get("notes_template"),
        "task_template.notes_template",
        MAX_DECLARATIVE_NOTES_TEMPLATE_LEN,
    )
    result["notes_template"] = notes_template
    labels_raw = data.get("labels")
    if labels_raw in (None, "", []):
        result["labels"] = []
    else:
        result["labels"] = _clean_id_list(labels_raw, "task_template.labels")
    task_names = _normalize_task_names(data.get("task_names"))
    if task_names:
        result["task_names"] = task_names
    return result


def normalize_declarative_companion(
    data: Any, *, allow_missing_template: bool = False, draft: bool = False
) -> dict[str, Any]:
    """Validate and normalize a declarative-companion spec.

    Assigns a UUID if missing (letting a caller pre-set an ``id`` for updates).
    Mirrors :func:`models.normalize_sensor`'s edge-fail contract — raises
    :class:`DeclarativeCompanionValidationError` on any malformed field so bad
    input fails at the service edge rather than persisting.

    The trigger block is delegated to
    ``models.normalize_sensor(..., allow_missing_entity=True)`` — the spec's trigger
    is a **template** for the sensor binding stamped onto each materialized task,
    with the real ``entity_id`` filled in per matching entity by the reconciler.
    Pure — no HA imports.

    ``allow_missing_template`` is passed straight through to
    :func:`models.normalize_sensor`, and only the companion **preview** sets it — a
    draft that has just switched to Template mode has an empty box by definition, and
    the preview is more useful showing the match list than refusing to answer. Every
    path that persists a spec leaves it ``False``.

    ``draft`` is for the same preview (F06-3). It also accepts a blank ``name``, and
    an empty trigger ``target``, ``value`` or ``state``. The Add dialog opens with a
    blank name, and a switch of the trigger mode leaves the new box empty. The match
    list depends on neither.
    """
    if not isinstance(data, dict):
        raise DeclarativeCompanionValidationError(
            "a declarative companion requires a mapping"
        )
    spec_id = _clean_str(data.get("id"), "id", 100) or uuid.uuid4().hex
    name = _clean_str(
        data.get("name"), "name", MAX_DECLARATIVE_SPEC_NAME_LEN, required=not draft
    )
    description = _clean_str(
        data.get("description"), "description", MAX_DECLARATIVE_SPEC_DESCRIPTION_LEN
    )
    preset_id = _clean_str(data.get("preset_id"), "preset_id", 100) or None
    enabled = data.get("enabled")
    enabled = True if enabled is None else bool(enabled)
    selection = _normalize_selection(data.get("selection"))
    trigger = models.normalize_sensor(
        data.get("trigger"),
        allow_missing_entity=True,
        allow_missing_template=allow_missing_template,
        allow_missing_value=draft,
    )
    task_template = _normalize_task_template(data.get("task_template"))
    # ``per_entity_overrides`` is a reserved v1 field — the panel UI is deferred, but
    # the slot exists on-disk so a follow-up doesn't need a storage migration.
    overrides = data.get("per_entity_overrides")
    if overrides in (None, "", {}):
        overrides = {}
    if not isinstance(overrides, dict):
        raise DeclarativeCompanionValidationError(
            "per_entity_overrides must be a mapping"
        )
    result: dict[str, Any] = {
        "id": spec_id,
        "name": name,
        "description": description,
        "enabled": enabled,
        "preset_id": preset_id,
        "selection": selection,
        "trigger": trigger,
        "task_template": task_template,
        "per_entity_overrides": overrides,
    }
    for ts_field in ("created", "updated"):
        raw = data.get(ts_field)
        if raw is not None:
            if not isinstance(raw, str):
                raise DeclarativeCompanionValidationError(
                    f"{ts_field} must be an ISO timestamp string"
                )
            # Text that is not a time is left out, and the store writes its own
            # time. A refusal here would drop a stored spec on load.
            try:
                datetime.fromisoformat(raw)
            except ValueError:
                continue
            result[ts_field] = raw
    return result


# --- Selection (pure) --------------------------------------------------------


def effective_area_id(
    entity_area_id: str | None, device_area_id: str | None
) -> str | None:
    """The area an entity is in: its own area, else the area of its device.

    Most entities get their area from their device and have no area of their own.
    Without this fallback, an area filter or exclusion would miss them, and
    ``{{ area_name }}`` would render empty. ``problem_sync`` uses the same rule.
    """
    return entity_area_id or device_area_id


def effective_labels(
    entity_labels: Iterable[str] | None, device_labels: Iterable[str] | None
) -> set[str]:
    """The labels an entity carries: its own and the labels of its device.

    The label picker lists device labels too, so a label filter or exclusion that
    names one must reach the device's entities. ``problem_sync`` uses the same rule.
    """
    return set(entity_labels or ()) | set(device_labels or ())


def _labels_intersect(entity_labels: Any, wanted: list[str]) -> bool:
    """Whether *entity_labels* contains any of *wanted*.

    Empty *wanted* returns ``False`` — "no labels to check for" cannot intersect
    with anything. Callers that mean "no filter" (an empty include list =
    everything matches) guard the call with ``if wanted`` before delegating here;
    the exclude branch simply gets its natural "empty exclude list = nothing
    excluded" semantic.
    """
    if not wanted or not entity_labels:
        return False
    return any(label in entity_labels for label in wanted)


def _entity_matches(
    entry: dict[str, Any],
    selection: dict[str, Any],
    regex: re.Pattern[str] | None,
) -> bool:
    """Whether *entry* (a registry-snapshot dict) satisfies *selection*.

    Applies each filter as an AND. Empty filters match everything. See
    :func:`expand_spec` for how the snapshot is shaped.
    """
    if entry.get("disabled"):
        return False
    # Loop guard: never match Home Keeper's own entities. Otherwise a broad regex
    # would fan out over per-task device entities and create tasks about tasks.
    if entry.get("platform") == DOMAIN:
        return False
    target = selection.get("target_integration")
    if target and entry.get("platform") != target:
        return False
    domain = selection.get("domain")
    if domain and entry.get("domain") != domain:
        return False
    device_class = selection.get("device_class")
    if device_class:
        entry_class = entry.get("device_class") or entry.get("original_device_class")
        if entry_class != device_class:
            return False
    if regex is not None and not regex.fullmatch(entry["entity_id"]):
        return False
    translation_keys = selection.get("translation_keys")
    if translation_keys and entry.get("translation_key") not in translation_keys:
        return False
    entity_id = entry["entity_id"]
    if entity_id in selection.get("exclude_entity_ids", []):
        return False
    if entry.get("device_id") and entry["device_id"] in selection.get(
        "exclude_device_ids", []
    ):
        return False
    if entry.get("area_id") and entry["area_id"] in selection.get(
        "exclude_area_ids", []
    ):
        return False
    if _labels_intersect(entry.get("labels"), selection.get("exclude_label_ids", [])):
        return False
    device_ids = selection.get("device_ids") or []
    if device_ids and entry.get("device_id") not in device_ids:
        return False
    area_ids = selection.get("area_ids") or []
    if area_ids and entry.get("area_id") not in area_ids:
        return False
    label_ids = selection.get("label_ids") or []
    return not (label_ids and not _labels_intersect(entry.get("labels"), label_ids))


def summarize_keys(
    registry_snapshot: dict[str, Any], integration: str, domain: str | None = None
) -> dict[str, Any]:
    """The entity keys of *integration*, for the key list in the companion dialog.

    A person cannot see a ``translation_key`` anywhere in Home Assistant's own screens,
    so the dialog lists the keys the integration's entities have. Returns::

        {"keys": [{"key", "count", "example_entity_id", "example_name"}, ...],
         "without_key": <entities of the integration that have no key>}

    Sorted by key. The example is the first entity with the key, in registry order,
    and its name is the one a person gave it, else the integration's. Disabled
    entities are left out, as the selection pass leaves them out. *domain*, when set,
    narrows the list to one entity domain, as the dialog's domain box does.
    """
    keys: dict[str, dict[str, Any]] = {}
    without_key = 0
    for entry in registry_snapshot.get("entities") or []:
        if entry.get("disabled") or entry.get("platform") != integration:
            continue
        if domain and entry.get("domain") != domain:
            continue
        key = entry.get("translation_key")
        if not key:
            without_key += 1
            continue
        found = keys.get(key)
        if found is None:
            keys[key] = {
                "key": key,
                "count": 1,
                "example_entity_id": entry["entity_id"],
                "example_name": entry.get("name") or entry.get("original_name") or "",
            }
        else:
            found["count"] += 1
    return {
        "keys": [keys[key] for key in sorted(keys)],
        "without_key": without_key,
    }


def count_matches(
    selections: dict[str, dict[str, Any]], registry_snapshot: dict[str, Any]
) -> dict[str, int]:
    """How many entities each selection in *selections* matches, by the same key.

    The preset picker uses this to put first only the presets that would make a
    task: an installed integration can have none of the entities a preset selects,
    as a Tuya light has none of the parts of a Tuya vacuum. The entities are
    grouped by integration once, so a selection with a target integration reads
    only that integration's entities.
    """
    entities = registry_snapshot.get("entities") or []
    by_platform: dict[str, list[dict[str, Any]]] = {}
    # The grouping only saves work: ``_entity_matches`` checks the target integration
    # again, so a mutant that breaks the lookup gives the same counts.
    for entry in entities:
        platform = entry.get("platform") or ""  # pragma: no mutate
        by_platform.setdefault(platform, []).append(entry)
    counts: dict[str, int] = {}
    for name, selection in selections.items():
        target = selection.get("target_integration")  # pragma: no mutate
        pool = by_platform.get(target, []) if target else entities
        pattern = selection.get("entity_regex")
        regex = re.compile(pattern) if pattern else None
        counts[name] = sum(
            1 for entry in pool if _entity_matches(entry, selection, regex)
        )
    return counts


def expand_spec(
    spec: dict[str, Any], registry_snapshot: dict[str, Any]
) -> dict[tuple[str, str], dict[str, Any]]:
    """Return every ``(spec_id, entity_registry_id) -> match_meta`` the spec picks.

    *registry_snapshot* is a plain-dict projection of the HA entity registry (built
    by the HA-bound reconciler) shaped as::

        {
          "entities": [
            {"entity_registry_id": ..., "entity_id": ..., "platform": ...,
             "domain": ..., "device_class": ..., "original_device_class": ...,
             "device_id": ..., "area_id": ..., "labels": {...}, "disabled": bool,
             "name": ..., "original_name": ..., "translation_key": ...},
            ...
          ]
        }

    Each *match_meta* carries the fields the reconciler needs to build the sensor
    binding + templated name/notes: the registry entry dict itself plus the trigger
    block. Enforces ``MAX_DECLARATIVE_MATCH_HARD`` as a runaway-regex guard — raises
    :class:`DeclarativeCompanionValidationError` past the cap so a spec matching 800
    entities is rejected loudly rather than fanning out.
    """
    entities = registry_snapshot.get("entities") or []
    selection = spec.get("selection") or {}
    entity_regex_str = selection.get("entity_regex")
    regex = re.compile(entity_regex_str) if entity_regex_str else None
    spec_id = spec["id"]
    trigger = spec["trigger"]
    matches: dict[tuple[str, str], dict[str, Any]] = {}
    for entry in entities:
        if not _entity_matches(entry, selection, regex):
            continue
        ent_reg_id = entry.get("entity_registry_id") or entry.get("entity_id")
        matches[(spec_id, ent_reg_id)] = {
            "entity_registry_id": ent_reg_id,
            "entity": entry,
            "sensor": {**trigger, "entity_id": entry["entity_id"]},
        }
        if len(matches) > MAX_DECLARATIVE_MATCH_HARD:
            raise DeclarativeCompanionValidationError(
                f"spec {spec.get('name')!r} matches more than "
                f"{MAX_DECLARATIVE_MATCH_HARD} entities; narrow the selection"
            )
    return matches


def dormant_keys(
    spec: dict[str, Any], registry_snapshot: dict[str, Any]
) -> set[tuple[str, str]]:
    """The ``(spec_id, entity_registry_id)`` keys of disabled entities *spec* selects.

    A disabled entity does not match (:func:`_entity_matches`), but its registry
    entry is still there. Home Assistant disables every entity of a device or of an
    integration that a person disables, often only for a short time. The reconcile
    pass switches off the task of such an entity and keeps it with its history
    (B12-1), as :func:`pause_spec_tasks` does for a disabled companion. A task with
    no history is deleted (:func:`has_history`).
    """
    selection = spec.get("selection") or {}
    pattern = selection.get("entity_regex")
    regex = re.compile(pattern) if pattern else None
    keys: set[tuple[str, str]] = set()
    for entry in registry_snapshot.get("entities") or []:
        if not entry.get("disabled"):
            continue
        if not _entity_matches({**entry, "disabled": False}, selection, regex):
            continue
        ent_reg_id = entry.get("entity_registry_id") or entry.get("entity_id")
        keys.add((spec["id"], ent_reg_id))
    return keys


# --- Managed-by + reconcile -------------------------------------------------


def owns_notes(spec: dict[str, Any]) -> bool:
    """Whether *spec* writes the notes of its tasks.

    Only a spec with a notes template does. Without one the rendered notes are always
    empty, and writing that on each pass erased any note a person wrote on the task.
    Such a task's notes are the person's, so the field stays unlocked and the
    reconciler leaves it alone.
    """
    return bool((spec.get("task_template") or {}).get("notes_template"))


# The words that a template renders for an entity with no reading.
_NO_READING = re.compile(r"\b(?:None|unknown|unavailable)\b")
# The code of a Jinja template, without the text around it.
_JINJA = re.compile(r"\{\{.*?\}\}|\{%.*?%\}", re.DOTALL)
_READS_STATE = re.compile(r"\b(?:states?|state_attr)\b")
_READS_ATTRIBUTES = re.compile(r"\battributes\b")
_ATTRIBUTE_NAME = re.compile(
    r"\battributes(?:\.get\(\s*['\"](\w+)|\[\s*['\"](\w+)|\.(?!get\()(\w+))"
)
# In these domains ``unknown`` says that nobody used the entity yet. It can stay so for
# years, so it is a text to show. The state is the time of the last use.
_UNKNOWN_IS_UNUSED = frozenset(
    {
        "ai_task",
        "button",
        "conversation",
        "event",
        "image",
        "input_button",
        "notify",
        "scene",
        "stt",
        "tts",
        "wake_word",
    }
)


def lacks_reading(source: str, attributes: Mapping[str, Any]) -> bool:
    """Whether the template *source* reads what an entity with no reading lacks.

    The state is not there. An attribute is there only if *attributes* has a value for
    it, so a text that reads only such attributes is complete.
    """
    code = " ".join(_JINJA.findall(source))
    if _READS_STATE.search(code):
        return True
    names = ["".join(groups) for groups in _ATTRIBUTE_NAME.findall(code)]
    if len(names) < len(_READS_ATTRIBUTES.findall(code)):
        return True
    return any(attributes.get(name) is None for name in names)


def unknown_is_unused(entity_domain: str) -> bool:
    """Whether ``unknown`` is a normal long-term state in *entity_domain*."""
    return entity_domain in _UNKNOWN_IS_UNUSED


def triggers_on_no_reading(trigger: Mapping[str, Any]) -> bool:
    """Whether *trigger* watches for ``unknown`` or ``unavailable`` itself.

    Those states are then the reading that the task is about, so its texts say them.
    The ``state`` mode is not here. It reads both as no reading, so it cannot arm on
    them.
    """
    if trigger.get("mode") == SENSOR_MODE_AVAILABILITY:
        return True
    return _NO_READING.search(str(trigger.get("template") or "")) is not None


def awaits_reading(stored: str | None, *texts: str) -> bool:
    """Whether *stored* is a text that was written with no reading.

    *texts* are the texts that the template gives now, with no reading. A version before
    0.40.0b9 stored the raw word, such as "Filter: unknown".
    """
    text = (stored or "").strip()
    return text in {t.strip() for t in texts} or _NO_READING.search(text) is not None


def has_history(spec: dict[str, Any], task: dict[str, Any]) -> bool:
    """Whether *task* holds data that a person gave it.

    That is a completion, a skip, a photo, or a note that *spec* does not write. A
    task with no such data is made again, the same, when its entity matches again.
    So the reconcile pass deletes it when its entity is disabled, and pauses only a
    task with history (#454).
    """
    if task.get("completions") or task.get("skips") or task.get("photos"):
        return True
    return not owns_notes(spec) and bool((task.get("notes") or "").strip())


def build_managed_by(
    spec: dict[str, Any], config_entry_id: str, *, lang: str = "en"
) -> dict[str, Any]:
    """Ownership block stamped on a task materialized from *spec*.

    ``deletion_protected`` requires ``config_entry_id`` (see
    :func:`models.validate_managed_by`) so the task stays cleanable if Home Keeper
    is removed. ``locked_fields`` reflect that the reconciler owns
    name/device/area/sensor from the spec's template, and the notes when the spec
    has a notes template (:func:`owns_notes`).

    ``completion_blocked`` follows the trigger's ``clear_on_recover``, because that
    flag is what decides who owns the task's lifecycle:

    * **Set** — the companion owns both ends. The watcher arms on the crossing and
      completes on the recovery, so a hand-pressed Done is worse than a no-op:
      :func:`sensor_tasks._evaluate_edge` will not re-arm while the condition
      merely stays true, so completing an "Update available" task dismisses a
      firmware update that is still pending, and nothing brings it back until that
      update is installed and a *different* one appears. Done is withheld (with a
      prompt saying what does clear it) on the panel, the card, the to-do list and
      the notification — every surface reads this one flag.
    * **Clear** — nothing else ever clears the task, so Done has to stay. That
      covers a ``usage`` meter too, where completing early is the point: it
      re-anchors the baseline.

    ``lang`` localizes the prompt through ``backend_strings/<lang>.json``, the same
    way :func:`problem_tasks.build_managed_by` does; this module has no HA import,
    so the caller threads ``hass.config.language`` in.
    """
    trigger = spec.get("trigger") or {}
    auto_clears = bool(trigger.get("clear_on_recover"))
    managed_by: dict[str, Any] = {
        "integration": DOMAIN,
        "display_name": spec["name"],
        "config_entry_id": config_entry_id,
        "deletion_protected": True,
        "locked_fields": [*_LOCKED_FIELDS, *(["notes"] if owns_notes(spec) else [])],
        "completion_blocked": auto_clears,
    }
    if auto_clears:
        managed_by["completion_prompt"] = resolve_string(
            lang, "declarative_task.completion_prompt", name=spec["name"]
        )
    return managed_by


def declarative_source(task: dict[str, Any]) -> dict[str, Any] | None:
    """Return the ``{spec_id, entity_registry_id, entity_id}`` provenance, if any."""
    source = task.get("source")
    if isinstance(source, dict) and isinstance(
        source.get(TASK_SOURCE_DECLARATIVE_COMPANION), dict
    ):
        return source[TASK_SOURCE_DECLARATIVE_COMPANION]
    return None


def task_key(task: dict[str, Any]) -> tuple[str, str] | None:
    """The ``(spec_id, entity_registry_id)`` dedupe key for a materialized task.

    Survives entity renames — the entity's registry id is stable across an
    ``entity_id`` rename, which is why the reconciler keys on it rather than the
    entity id echoed into ``source`` for observability.
    """
    src = declarative_source(task)
    if not src:
        return None
    spec_id = src.get("spec_id")
    ent_reg_id = src.get("entity_registry_id")
    if not spec_id or not ent_reg_id:
        return None
    return (spec_id, ent_reg_id)


def merge_sensor_binding(existing: Any, fresh: dict[str, Any]) -> dict[str, Any]:
    """The companion's binding, keeping the meter anchor the watcher owns.

    Every key on a materialized task's ``sensor`` block belongs to the companion and
    is rewritten from it on each pass — except ``baseline``, which no companion
    writes. The sensor watcher stamps it from the first live reading and moves it
    forward on each completion, so it is the record of how far the meter has run.

    Rewriting the block wholesale dropped it, and a reconcile pass runs on **any**
    entity, device or area registry event, so a ``usage`` companion restarted its meter
    at the current reading whenever anything in Home Assistant changed. A task set to
    "every 300 hours" could never reach 300.

    A stored baseline therefore wins over the companion's, which is only a seed for a
    task that has none yet. The carry needs both sides in ``usage`` mode: ``baseline``
    is a usage-only field (see ``models.USAGE_ONLY_SENSOR_FIELDS``), so carrying it
    into a companion switched to ``threshold`` would make the binding fail validation.
    """
    if not isinstance(existing, dict):
        return fresh
    if (
        existing.get("mode") != SENSOR_MODE_USAGE
        or fresh.get("mode") != SENSOR_MODE_USAGE
        # A different attribute is a different meter.
        or existing.get("attribute") != fresh.get("attribute")
    ):
        return fresh
    baseline = existing.get("baseline")
    if baseline is None:
        return fresh
    return {**fresh, "baseline": baseline}


def _build_task(
    spec: dict[str, Any],
    match: dict[str, Any],
    *,
    rendered_name: str,
    rendered_notes: str,
    config_entry_id: str,
    now: datetime,
    lang: str = "en",
) -> dict[str, Any]:
    """Create a fresh managed sensor task for *match* under *spec*.

    Name/notes come pre-rendered (the HA-bound reconciler runs Jinja); this stays
    pure. The materialized task carries a full ``sensor`` binding, so the existing
    :class:`SensorTaskWatcher` handles arm/clear like any other sensor task.
    Baseline stance: a fresh task starts dormant (``next_due = None``) — the
    watcher's per-mode baseline pass will arm on the first genuine live crossing,
    not on an already-true condition at boot.
    """
    entry = match["entity"]
    template = spec.get("task_template") or {}
    task_input: dict[str, Any] = {
        "name": rendered_name,
        "notes": rendered_notes,
        "recurrence_type": REC_SENSOR,
        "sensor": match["sensor"],
        "device_id": entry.get("device_id"),
        "area_id": entry.get("area_id"),
        "source": {
            TASK_SOURCE_DECLARATIVE_COMPANION: {
                "spec_id": spec["id"],
                "entity_registry_id": match["entity_registry_id"],
                "entity_id": entry["entity_id"],
            }
        },
        "managed_by": build_managed_by(spec, config_entry_id, lang=lang),
    }
    if labels := template.get("labels"):
        task_input["labels"] = labels
    task = models.build_task(task_input, now=now)
    # ``build_task`` for a sensor task computes next_due=None (dormant). Keep it
    # dormant explicitly so a future default change doesn't quietly arm every fresh
    # declarative task.
    task["next_due"] = None
    return task


def reconcile_declarative_tasks(
    spec: dict[str, Any],
    matches: dict[tuple[str, str], dict[str, Any]],
    tasks: dict[str, dict[str, Any]],
    rendered_by_key: dict[tuple[str, str], tuple[str, str]],
    *,
    config_entry_id: str,
    now: datetime,
    lang: str = "en",
    dormant: Collection[tuple[str, str]] = (),
    stale: Collection[tuple[str, str]] = (),
) -> tuple[dict[str, dict[str, Any]], list[tuple[str, dict[str, Any]]], bool]:
    """Diff *spec*'s current match set against *tasks* and return the update plan.

    *matches* is the output of :func:`expand_spec`. *rendered_by_key* maps each
    match key to ``(rendered_name, rendered_notes)`` — pre-rendered because Jinja
    needs ``hass``, which this pure module doesn't have.

    Returns ``(new_tasks, ops, changed)`` — same shape as
    :func:`problem_tasks.reconcile_problem_tasks`:

    * ``new_tasks`` — a fresh task map (non-declarative tasks and tasks from other
      specs are carried through untouched).
    * ``ops`` — ordered ``(kind, task)`` events the store must fire:
      ``"created"`` / ``"deleted"`` / ``"updated"`` / ``"resumed"`` / ``"paused"``
      (see *dormant* below). A ``"resumed"``
      task is an ordinary update that also counts as freshly made, because the companion
      that had paused it is on again (see :func:`pause_spec_tasks`). Arm/clear
      transitions are not handled here — the sensor watcher owns those on the
      materialized tasks.
    * ``changed`` — whether ``new_tasks`` differs from ``tasks`` (persist if true).

    Handles four cases per match: new (create), still-there (drift-update
    name/notes/device/area from template + entity registry), rename (task's
    ``sensor.entity_id`` follows the current entity_id under the same registry id,
    ``source`` echoes the fresh id), orphaned (delete).

    *dormant* holds the keys of disabled entities the spec still selects
    (:func:`dormant_keys`). A task of such a key that has history
    (:func:`has_history`) is not an orphan: it is switched off with the ``paused``
    marker and kept, with a ``"paused"`` op, and the update path switches it on again
    when the entity matches again (B12-1). A task with no history is deleted as an
    orphan, and a new one is made when the entity matches again (#454).

    A rendered name that is blank never becomes a task name (B12-2): the match
    makes no task, and an existing task keeps its name. *stale* holds the keys whose
    entity had no live state when the templates rendered, for example during Home
    Assistant start. Their render is not trusted, so an existing task keeps its
    name and notes (B12-3).
    """
    result = dict(tasks)
    ops: list[tuple[str, dict[str, Any]]] = []
    changed = False

    # Index existing tasks belonging to THIS spec by dedupe key.
    existing_by_key: dict[tuple[str, str], str] = {}
    for tid, task in result.items():
        key = task_key(task)
        if key is None or key[0] != spec["id"]:
            continue
        existing_by_key[key] = tid

    # Orphan pass: registered entity vanished, was excluded, or the spec narrowed.
    for key, tid in list(existing_by_key.items()):
        if key in matches:
            continue
        if key in dormant and has_history(spec, result[tid]):
            task = result[tid]
            # Off already: this pass paused it before, or the person switched it off.
            # A marker on the second would make it theirs no longer to undo.
            if task.get("enabled", True):
                task["enabled"] = False
                # ``task_key`` proved the provenance block is a mapping.
                task["source"][TASK_SOURCE_DECLARATIVE_COMPANION]["paused"] = True
                ops.append(("paused", task))
                changed = True
            continue
        ops.append(("deleted", result.pop(tid)))
        changed = True

    # Create / update pass.
    for key, match in matches.items():
        rendered_name, rendered_notes = rendered_by_key.get(key, ("", ""))
        existing_tid = existing_by_key.get(key)
        if existing_tid is None:
            if not rendered_name.strip():
                # No name, so no task: ``build_task`` refuses a blank name, and one
                # entity must not stop the pass for every other one.
                continue
            task = _build_task(
                spec,
                match,
                rendered_name=rendered_name,
                rendered_notes=rendered_notes,
                config_entry_id=config_entry_id,
                now=now,
                lang=lang,
            )
            result[task["id"]] = task
            ops.append(("created", task))
            changed = True
            continue

        task = result[existing_tid]
        # Recompute reconciler-owned metadata from the spec + current entity, so
        # renames / device rehoming / spec-name edits flow through.
        entry = match["entity"]
        managed_by = build_managed_by(spec, config_entry_id, lang=lang)
        # Whether this task is off because the companion was off. Rewriting ``source``
        # below drops the marker, which is how it clears.
        was_paused = bool((declarative_source(task) or {}).get("paused"))
        # Keep every other namespace on the task. A person can link the task to a
        # consumable (``source["parts"]``), and a rewrite of the whole source would
        # drop that link with no message.
        new_source = {
            **{
                key: value
                for key, value in (task.get("source") or {}).items()
                if key != TASK_SOURCE_DECLARATIVE_COMPANION
            },
            TASK_SOURCE_DECLARATIVE_COMPANION: {
                "spec_id": spec["id"],
                "entity_registry_id": match["entity_registry_id"],
                "entity_id": entry["entity_id"],
            },
        }
        task_changed = False
        owned: list[tuple[str, Any]] = []
        # A render without live state, or a blank name, keeps what the task has.
        trusted = key not in stale
        # The name is trimmed as ``models.build_task`` trims it, or a name with a
        # space at the end reads as a rename on each pass.
        if trusted and rendered_name.strip():
            owned.append(("name", rendered_name.strip()))
        # A spec with no notes template does not own the notes: the task keeps
        # whatever a person wrote there (see :func:`owns_notes`).
        if trusted and owns_notes(spec):
            owned.append(("notes", rendered_notes))
        owned += [
            ("device_id", entry.get("device_id")),
            ("area_id", entry.get("area_id")),
            ("sensor", merge_sensor_binding(task.get("sensor"), match["sensor"])),
            ("managed_by", managed_by),
            ("source", new_source),
        ]
        for field, value in owned:
            if task.get(field) != value:
                before = {**task}
                task[field] = value
                if field == "sensor":
                    # The key of a match is a registry id, so a new entity id is a
                    # rename and not an edit of the limit.
                    old = before.get("sensor")
                    if isinstance(old, dict):
                        old = {**old, "entity_id": value.get("entity_id")}
                    due_cause.mark_edited(task, old, value)
                    # With a different attribute or mode, the count starts again.
                    meter_log.change_meter(task, {**before, "sensor": old}, now)
                task_changed = True
        # A task this companion paused (see :func:`pause_spec_tasks`) runs again, unless
        # the person switched this one task off themselves — that choice has no
        # ``paused`` marker, and it is theirs to undo.
        resumed = False
        if was_paused and not task.get("enabled", True):
            task["enabled"] = True
            task_changed = True
            resumed = True
        if task_changed:
            # ``resumed`` is an update the caller must also treat as a task made just
            # now: the watcher has to arm it on a condition that is true while the
            # companion was off, exactly as it would for a task the pass created.
            ops.append(("resumed" if resumed else "updated", task))
            changed = True

    return result, ops, changed


def pause_spec_tasks(
    spec_id: str, tasks: dict[str, dict[str, Any]]
) -> tuple[dict[str, dict[str, Any]], list[tuple[str, dict[str, Any]]], bool]:
    """Switch off every task of *spec_id* instead of removing it.

    What a disabled companion does to the tasks it made. Deleting them was tidy and it
    threw away the completions on each one, so switching a companion off for a week and
    back on lost the history of the work it had tracked. A disabled task is already
    ignored by the sensor watcher and by every due-date surface, which is the whole
    of what "off" has to mean.

    The ``paused`` marker on the task's own provenance block records who switched it
    off, so re-enabling the companion brings back the tasks it paused and leaves alone
    any task the person switched off by hand. It travels with ``source`` in an export
    like the rest of the provenance.

    Same ``(new_tasks, ops, changed)`` shape as
    :func:`reconcile_declarative_tasks`; the ops are always ``"updated"``.
    """
    result = dict(tasks)
    ops: list[tuple[str, dict[str, Any]]] = []
    changed = False
    for task in result.values():
        key = task_key(task)
        if key is None or key[0] != spec_id:
            continue
        if not task.get("enabled", True):
            # Already off: either this companion paused it on an earlier pass, or the
            # person switched this one task off. The first needs nothing, and the
            # second must not get a marker — that choice is theirs to undo.
            continue
        task["enabled"] = False
        # ``task_key`` above already proved the provenance block is a mapping.
        task["source"][TASK_SOURCE_DECLARATIVE_COMPANION]["paused"] = True
        ops.append(("updated", task))
        changed = True
    return result, ops, changed


def apply_template_label_diff(
    spec_id: str,
    old_labels: Iterable[str],
    new_labels: Iterable[str],
    tasks: dict[str, dict[str, Any]],
) -> tuple[dict[str, dict[str, Any]], list[tuple[str, dict[str, Any]]], bool]:
    """Carry a change to a spec's task labels onto the tasks it already made.

    Called when a spec is saved, the one moment both the old and the new label set are
    known. Each task of *spec_id* loses the labels the spec dropped and gains the ones
    it added. Every other label on the task is left as it is, so a label a person put
    on one task survives, and so does their removal of a spec label from one task.

    The reconcile pass never touches labels on a task that exists, which is what makes
    this the only writer: a pass that put the spec labels back each time would undo a
    person's removal on the next registry event. A task the pass *creates* takes the
    spec's current labels (:func:`_build_task`).

    Paused tasks are included, so a spec switched off and edited comes back with the
    labels it has now. Same ``(new_tasks, ops, changed)`` shape as
    :func:`pause_spec_tasks`; the ops are always ``"updated"``.
    """
    old = list(dict.fromkeys(old_labels))
    new = list(dict.fromkeys(new_labels))
    removed = set(old) - set(new)
    added = [label for label in new if label not in old]
    result = dict(tasks)
    ops: list[tuple[str, dict[str, Any]]] = []
    changed = False
    if not removed and not added:
        return result, ops, changed
    for task in result.values():
        key = task_key(task)
        if key is None or key[0] != spec_id:
            continue
        current = list(task.get("labels") or [])
        labels = [label for label in current if label not in removed]
        labels += [label for label in added if label not in labels]
        if labels == current:
            continue
        task["labels"] = labels
        ops.append(("updated", task))
        changed = True
    return result, ops, changed


def collect_orphans_for_removed_spec(
    removed_spec_id: str, tasks: dict[str, dict[str, Any]]
) -> tuple[dict[str, dict[str, Any]], list[tuple[str, dict[str, Any]]]]:
    """Drop every task belonging to *removed_spec_id* and return the plan.

    Called by the store when a spec is deleted — the reconciler would otherwise
    need to be told to run for a spec that no longer exists. Same op shape as
    :func:`reconcile_declarative_tasks`, always ``("deleted", ...)``.
    """
    result = dict(tasks)
    ops: list[tuple[str, dict[str, Any]]] = []
    for tid, task in list(result.items()):
        key = task_key(task)
        if key is not None and key[0] == removed_spec_id:
            ops.append(("deleted", result.pop(tid)))
    return result, ops
