"""Names and identity of a task's per-task device-page entities. Pure, no HA imports.

A task attached to an existing device gets three entities on that device's page
(mark-done button, next-due sensor, overdue binary sensor). Several tasks can share
one device page, so each entity name starts with a short label for its task. Home
Assistant then puts the device name in front of the whole name, and makes the
``entity_id`` from the result the first time the entity registers.

:func:`entity_name_prefix` picks that label. :func:`entity_set_key` says when the
entities must be made again (an entry reload), because Home Assistant caches an
entity's name. :func:`update_changes_entities` is the 1 rule that the service, the
websocket command, the to-do entity and the store use for that decision.

The ``task_device_entities`` option disables or enables these entities in the entity
registry (#496). :func:`task_entity_unique_ids` names them, and
:func:`switched_disabled_by` says what each registry entry becomes.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any

from .const import DOMAIN
from .declarative_companions import declarative_source
from .notifications import is_completion_blocked
from .problem_tasks import problem_source
from .tags import completion_allowed

# Separators left over when the device name is cut off the start or end of a task
# name: "Kitchen Sensor: Check battery" -> ": Check battery" -> "Check battery".
_TRIM = " \t:-\u2013\u2014,"


def companion_name(task: dict[str, Any]) -> str | None:
    """The name of the declarative companion that owns *task*, else ``None``.

    ``build_managed_by`` stamps the companion name as ``managed_by.display_name``. A
    problem-sensor task stamps a display name too, so the companion source is what
    decides, not the display name alone.
    """
    if declarative_source(task) is None:
        return None
    managed_by = task.get("managed_by")
    if not isinstance(managed_by, dict):
        return None
    name = managed_by.get("display_name")
    if isinstance(name, str) and name.strip():
        return name.strip()
    return None


def _strip_device_name(name: str, device_name: str) -> str:
    """*name* with *device_name* cut off its start or end, as a whole word."""
    escaped = re.escape(device_name.strip())
    for pattern in (rf"^{escaped}(?!\w)", rf"(?<!\w){escaped}$"):
        name = re.sub(pattern, "", name, count=1, flags=re.IGNORECASE)
    return name.strip(_TRIM)


def _shares_companion_on_device(
    task: dict[str, Any], tasks: Iterable[dict[str, Any]]
) -> bool:
    """Whether another enabled task of *task*'s companion is on the same device."""
    source = declarative_source(task) or {}
    for other in tasks:
        if other.get("id") == task.get("id") or not other.get("enabled", True):
            continue
        if other.get("device_id") != task.get("device_id"):
            continue
        if (declarative_source(other) or {}).get("spec_id") == source.get("spec_id"):
            return True
    return False


def companion_tasks_by_device(
    tasks: Iterable[dict[str, Any]],
) -> dict[Any, list[dict[str, Any]]]:
    """The declarative companion tasks on each device id.

    :func:`entity_name_prefix` needs only the tasks of this kind on the device of its
    task. 1 walk over all tasks gives them for every task.
    """
    found: dict[Any, list[dict[str, Any]]] = {}
    for task in tasks:
        if declarative_source(task) is not None:
            found.setdefault(task.get("device_id"), []).append(task)
    return found


def entity_name_prefix(
    task: dict[str, Any],
    device_name: str | None,
    tasks: Iterable[dict[str, Any]] = (),
) -> str:
    """The label for *task* in front of its entity names on *device_name*'s page.

    A declarative companion task uses the companion name: it is short, the user chose
    it, and it says which rule opened the task. The rendered task name usually holds the
    device name, which Home Assistant adds again, so it made long, repeated names and
    entity_ids (#377). Any other task uses its name without the device name at its start
    or end, or its whole name when nothing else is left. The caller adds the ``": "``.

    *tasks* is every task, or the :func:`companion_tasks_by_device` of the device. When
    one companion has more than one enabled task on the device, as a printer preset has
    one per ink, the companion name is the same on each, so each task uses its own name
    as any other task does (B15-1).
    """
    companion = companion_name(task)
    if companion is not None and not _shares_companion_on_device(task, tasks):
        return companion
    name = str(task.get("name") or "").strip()
    if not name or not device_name or not device_name.strip():
        return name
    return _strip_device_name(name, device_name) or name


def has_mark_done_button(task: dict[str, Any]) -> bool:
    """Whether a device-attached *task* gets a mark-done button.

    The button completes the task with no origin. A task that refuses that
    completion gets no button, because each press can only fail (B15-2):

    * a problem-sensor task: the integration that owns the sensor clears it.
    * a declarative companion task that clears itself (``completion_blocked``).
    * a task with ``require_tag_scan``: only a scan of its tag completes it.
    """
    return (
        problem_source(task) is None
        and not is_completion_blocked(task)
        and completion_allowed(task, None)
    )


def owns_entities(task: dict[str, Any] | None) -> bool:
    """True when *task* has per-task entities: it is enabled and on a device."""
    return bool(task and task.get("device_id") and task.get("enabled", True))


def update_changes_entities(
    before: dict[str, Any] | None, after: dict[str, Any] | None
) -> bool:
    """Whether a change of a task from *before* to *after* changes its entities.

    The caller then waits for the platforms to add, remove or make them again
    (``coordinator.async_refresh_entities``). Only a task that has per-task entities
    before or after the change can change them, and only when its
    :func:`entity_set_key` changed. A task with no device
    has no such entities, so its rename or its switch to disabled is only a refresh
    (#467 audit, R1). ``None`` is a task that does not exist.
    """
    if not (owns_entities(before) or owns_entities(after)):
        return False
    return entity_set_key(before) != entity_set_key(after)


def entity_set_key(task: dict[str, Any] | None) -> tuple[Any, ...]:
    """Identity of a task's per-task entity set.

    Per-task entities (button/sensor/binary_sensor) exist only for an enabled,
    device-attached task. When this key changes between an update's before and after,
    the platforms create, remove or make the entities again; otherwise a plain
    coordinator refresh is enough. It is part of ``entity.task_entity_signature``.

    * ``name`` and the companion name are in the key because Home Assistant caches an
      entity's computed ``name``. Making the entity again is how a rename reaches the
      device page (and how a self-owned task device gets its new name).
    * ``completion_blocked`` and ``require_tag_scan`` are in the key because they
      decide whether the task has a mark-done button at all
      (:func:`has_mark_done_button`).
    """
    if not task:
        return (None, False, None, None, False, False)
    return (
        task.get("device_id"),
        bool(task.get("enabled", True)),
        task.get("name"),
        companion_name(task),
        is_completion_blocked(task),
        bool(task.get("require_tag_scan")),
    )


# The suffix of each per-task unique id, one for each platform. The unique id shapes
# are a one-way door (the coordinator-entities design doc).
TASK_ENTITY_DONE = "done"
TASK_ENTITY_NEXT_DUE = "next_due"
TASK_ENTITY_OVERDUE = "overdue"
TASK_ENTITY_KINDS = (TASK_ENTITY_DONE, TASK_ENTITY_NEXT_DUE, TASK_ENTITY_OVERDUE)

# The ``disabled_by`` value that the switch writes. It is the value of Home
# Assistant's ``RegistryEntryDisabler.INTEGRATION``.
DISABLED_BY_INTEGRATION = "integration"


def task_entity_unique_id(task_id: str, kind: str) -> str:
    """The unique id of the *kind* entity of the task *task_id*."""
    return f"{DOMAIN}_{task_id}_{kind}"


def task_entity_unique_ids(task_ids: Iterable[str]) -> set[str]:
    """The unique ids of every per-task entity that the tasks *task_ids* can have."""
    return {
        task_entity_unique_id(task_id, kind)
        for task_id in task_ids
        for kind in TASK_ENTITY_KINDS
    }


def switched_disabled_by(current: str | None, *, enabled: bool) -> str | None:
    """The ``disabled_by`` of a per-task entity after the switch goes to *enabled*.

    Off disables each enabled entity as the integration. On enables only the entities
    that the integration disabled. A user's choice, and each other disabler, stays.
    """
    if enabled:
        return None if current == DISABLED_BY_INTEGRATION else current
    return DISABLED_BY_INTEGRATION if current is None else current
