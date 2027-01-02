"""Pure logic for the ``device_class: problem`` binary-sensor → task sync.

When the *sync problem sensors* option is on, Home Keeper mirrors every eligible
``binary_sensor`` with ``device_class: problem`` as a condition-driven
(``triggered``) task. The task is **armed** (reads as due-now) while the sensor
reports a problem and goes **dormant** when it clears. Unlike an ordinary task it
cannot be completed from inside Home Keeper — the originating integration has to
resolve the underlying problem (the sensor returns to ``off``), at which point the
sync clears the task automatically.

Each task is keyed by ``source = {"problem_sensor": {"entity_id": ...}}`` so the
reconciler exclusively owns it, and carries a ``managed_by`` block marking it as
Home-Keeper-managed, deletion-protected, and **completion-blocked**.

This module imports nothing from Home Assistant: it is a pure transformation over
plain dicts that :class:`store.HomeKeeperStore` wraps with persistence (the HA-aware
enumeration of eligible sensors and the state listener live in ``problem_sync.py``).
Keeping it pure lets the create/arm/clear/orphan branches be unit-tested directly
(see ``tests/unit/test_problem_tasks.py``).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from . import models, recurrence, steps
from .backend_i18n import resolve_string
from .const import (
    DOMAIN,
    PANEL_TITLE,
    REC_TRIGGERED,
    TASK_SOURCE_PROBLEM_SENSOR,
)

# Fields the managing sync owns; user edits to these (via the update_task service)
# are stripped by ``models.merge_update``. The panel additionally hides edit/delete
# for source-owned tasks, and ``next_due`` is driven solely by arm/clear.
_LOCKED_FIELDS = ["name", "recurrence_type", "device_id", "area_id"]


def problem_source(task: dict[str, Any]) -> dict[str, Any] | None:
    """Return a task's ``{entity_id}`` problem-sensor provenance, or ``None``."""
    source = task.get("source")
    if isinstance(source, dict) and isinstance(
        source.get(TASK_SOURCE_PROBLEM_SENSOR), dict
    ):
        return source[TASK_SOURCE_PROBLEM_SENSOR]
    return None


def problem_sensor_entity_id(task: dict[str, Any]) -> str | None:
    """The originating ``binary_sensor`` entity id of a synced task, or ``None``."""
    src = problem_source(task)
    return src.get("entity_id") if src else None


def build_managed_by(
    entity_id: str, config_entry_id: str, *, lang: str = "en"
) -> dict[str, Any]:
    """Ownership block stamped on a synced task.

    ``deletion_protected`` requires ``config_entry_id`` (see
    ``models.validate_managed_by``) so the task stays cleanable if Home Keeper is
    removed. ``completion_blocked`` tells the panel to hide the *Done* action, and
    ``completion_prompt`` explains how the problem actually clears — localized to
    *lang* (the caller's ``hass.config.language``) via ``backend_strings/<lang>.json``
    since this module has no HA import (see ``backend_i18n.py``). Like the wear-part
    task names, a language change relocalizes it (the caller reloads the entry, which
    re-reconciles and re-stamps every synced task's ``managed_by``).
    """
    return {
        "integration": DOMAIN,
        "display_name": PANEL_TITLE,
        "config_entry_id": config_entry_id,
        "deletion_protected": True,
        "locked_fields": list(_LOCKED_FIELDS),
        "completion_blocked": True,
        "completion_prompt": resolve_string(
            lang, "problem_task.completion_prompt", entity_id=entity_id
        ),
    }


def _build_task(
    entity_id: str,
    meta: dict[str, Any],
    *,
    config_entry_id: str,
    now: datetime,
    note: str = "",
    checklist: list[dict[str, Any]] | None = None,
    lang: str = "en",
) -> dict[str, Any]:
    """Create a fresh synced task dict for *entity_id*, armed per ``is_problem``.

    *note* re-hydrates the free-text note the user last attached to this sensor. It
    is persisted independently of the task (keyed by ``entity_id`` in the store), so
    a note survives the task being deleted and later recreated — turning the sync off
    and on again, or temporarily excluding the sensor — and reappears the next time
    the problem fires. *checklist* does the same for the checklist, with no checks.
    """
    task = models.build_task(
        {
            "name": meta["name"],
            "recurrence_type": REC_TRIGGERED,
            "notes": note,
            "steps": checklist,
            "device_id": meta.get("device_id"),
            "area_id": meta.get("area_id"),
            "source": {TASK_SOURCE_PROBLEM_SENSOR: {"entity_id": entity_id}},
            "managed_by": build_managed_by(entity_id, config_entry_id, lang=lang),
        },
        now=now,
    )
    # ``build_task`` arms a triggered task by default (compute_next_due -> now). Arm
    # only when the sensor is *definitely* reporting a problem; a clear (``False``)
    # or indeterminate (``None`` — unavailable/unknown/not-yet-restored) state starts
    # the mirror dormant so we never fabricate a problem we haven't observed.
    if meta.get("is_problem") is not True:
        task["next_due"] = None
    return task


def reconcile_problem_tasks(
    eligible: dict[str, dict[str, Any]],
    tasks: dict[str, dict[str, Any]],
    *,
    config_entry_id: str,
    now: datetime,
    notes_by_entity: dict[str, str] | None = None,
    steps_by_entity: dict[str, list[dict[str, Any]]] | None = None,
    lang: str = "en",
) -> tuple[dict[str, dict[str, Any]], list[tuple[str, dict[str, Any]]], bool]:
    """Compute the task map mirroring the eligible problem sensors.

    *eligible* maps ``entity_id`` -> ``{"name", "device_id", "area_id",
    "is_problem", "name_live"}`` for every sensor that should be synced (already
    filtered for the option being on, exclusions, and Home Keeper's own entities by
    the caller). ``name_live`` is false when the sensor has no live state, so its name
    comes from the registry. A new task takes that name, but a task keeps its name.

    *notes_by_entity* maps ``entity_id`` -> the durable free-text note the user last
    saved for that sensor. A freshly created task seeds its ``notes`` from it, so a
    note the user wrote last time reappears when the same problem is mirrored again
    (see :func:`_build_task`). Existing tasks keep their live ``notes`` untouched.
    *steps_by_entity* holds the checklist of each sensor and follows the same rules.
    :func:`remember` fills both maps.

    Returns ``(new_tasks, ops, changed)``:

    * ``new_tasks`` — a fresh task map (non-synced tasks carried through untouched).
    * ``ops`` — ordered ``(kind, task)`` events the store must fire: ``"created"``,
      ``"deleted"``, ``"updated"`` (the name, device, area or ``managed_by`` follows
      the sensor), ``"armed"`` (sensor went to problem) and ``"cleared"`` (sensor
      resolved). An ``"updated"`` op comes before the arm or clear of the same task.
    * ``changed`` — whether ``new_tasks`` differs from ``tasks`` (persist if true).
    """
    result = dict(tasks)
    notes_by_entity = notes_by_entity or {}
    steps_by_entity = steps_by_entity or {}
    ops: list[tuple[str, dict[str, Any]]] = []
    changed = False

    existing_by_entity: dict[str, str] = {}
    for tid, task in result.items():
        eid = problem_sensor_entity_id(task)
        if eid is not None:
            existing_by_entity[eid] = tid

    # Remove orphans: the sensor was deleted, excluded, or syncing was turned off.
    for entity_id, tid in list(existing_by_entity.items()):
        if entity_id not in eligible:
            ops.append(("deleted", result.pop(tid)))
            existing_by_entity.pop(entity_id, None)
            changed = True

    # Create or arm/clear/update the rest.
    for entity_id, meta in eligible.items():
        existing_tid = existing_by_entity.get(entity_id)
        if existing_tid is None:
            task = _build_task(
                entity_id,
                meta,
                config_entry_id=config_entry_id,
                now=now,
                note=notes_by_entity.get(entity_id, ""),
                checklist=steps_by_entity.get(entity_id),
                lang=lang,
            )
            result[task["id"]] = task
            ops.append(("created", task))
            changed = True
            continue

        task = result[existing_tid]
        # Re-derive owned metadata that follows the sensor (rename, re-home to a new
        # device/area). It is an update like any other: the store fires
        # ``task_updated`` and reloads when the device-page entities change (B18-4).
        managed_by = build_managed_by(entity_id, config_entry_id, lang=lang)
        # A name read with no live state comes from the registry, not from the
        # sensor, so the task keeps its name (#467). The name is trimmed as
        # ``models.build_task`` trims it, or a sensor name with a space at the end
        # reads as a rename on the pass after the create.
        name = str(meta["name"]).strip()
        owned = (
            *((("name", name),) if meta.get("name_live", True) else ()),
            ("device_id", meta.get("device_id")),
            ("area_id", meta.get("area_id")),
            ("managed_by", managed_by),
        )
        drift = [(field, value) for field, value in owned if task.get(field) != value]
        for field, value in drift:
            task[field] = value
        if drift:
            ops.append(("updated", task))
            changed = True

        armed = task.get("next_due") is not None
        problem = meta.get("is_problem")
        # ``problem`` is three-way: True (arm), False (clear), None (indeterminate —
        # sensor unavailable/unknown/not-yet-restored). Only transition on a definite
        # reading; leave the armed state untouched while indeterminate so a
        # device-offline blip or an early-setup reconcile can't fabricate a clear
        # (which would fire a spurious completion) or a false arm.
        if problem is True and not armed:
            task["next_due"] = now.isoformat()
            ops.append(("armed", task))
            changed = True
        elif problem is False and armed:
            before = dict(task)
            recurrence.apply_completion(task, now, now=now)
            # This completion does not go through ``store.complete_task``, so it clears
            # the steps itself.
            steps.clear_for_next_time(task, now.isoformat(), before=before)
            ops.append(("cleared", task))
            changed = True

    return result, ops, changed


def remember(
    task: dict[str, Any],
    notes_by_entity: dict[str, str],
    steps_by_entity: dict[str, list[dict[str, Any]]],
) -> bool:
    """Keep the note and the steps of a synced *task* under its sensor.

    They outlive the task, so the next mirror of the sensor gets them back. An empty
    note or list removes the entry. The checks are for 1 job, so they are not kept.
    Changes the 2 maps in place and returns whether one changed. Another task changes
    nothing.
    """
    entity_id = problem_sensor_entity_id(task)
    if entity_id is None:
        return False
    checklist = [
        {key: step[key] for key in ("id", "text", "indent") if key in step}
        for step in steps.task_steps(task)
    ]
    changed = False
    saved: tuple[tuple[dict[str, Any], Any], ...] = (
        (notes_by_entity, task.get("notes") or ""),
        (steps_by_entity, checklist),
    )
    for by_entity, value in saved:
        if (by_entity.get(entity_id) or type(value)()) == value:
            continue
        changed = True
        if value:
            by_entity[entity_id] = value
        else:
            del by_entity[entity_id]
    return changed


def rename_problem_entity(
    tasks: dict[str, dict[str, Any]],
    saved: tuple[dict[str, Any], ...],
    old_entity_id: str,
    new_entity_id: str,
) -> bool:
    """Make the mirror of *old_entity_id* follow its rename to *new_entity_id*.

    Mirrors are keyed by ``entity_id``. Without this, the next reconcile sees the old
    mirror as an orphan and the renamed sensor as new, so a rename deleted the task
    with its labels, history and note, and made an empty one (B18-2). The source key
    and each entry of the *saved* maps (see :func:`remember`) move to the new id in
    place. Returns whether anything moved.

    Nothing moves when a mirror of *new_entity_id* is already there: that task is the
    one the reconcile keeps.
    """
    if old_entity_id == new_entity_id:
        return False
    owners = {problem_sensor_entity_id(task): task for task in tasks.values()}
    task = owners.get(old_entity_id)
    if task is None or new_entity_id in owners:
        return False
    task["source"][TASK_SOURCE_PROBLEM_SENSOR]["entity_id"] = new_entity_id
    for by_entity in saved:
        if old_entity_id in by_entity:
            by_entity[new_entity_id] = by_entity.pop(old_entity_id)
    return True
