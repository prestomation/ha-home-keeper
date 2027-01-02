"""How much of its limit a task or a part has used, as fields.

A usage meter task and a counted wear item answer the same question: how much is used,
what is the limit, and when does the time limit end. This module builds that answer
for the replies of ``list_tasks`` and ``list_assets``, and for the next-due sensor of a
usage meter task, so they cannot disagree. The amounts come from :mod:`reconcile` (a
count) and from the reading of the meter, and the dates from the functions that make the
task due.

Pure: the caller passes the time zone and a function that reads a meter.
"""

from __future__ import annotations

from collections.abc import Callable, Collection
from datetime import datetime, tzinfo
from typing import Any

from . import reconcile, sensor_tasks
from .assets import part_use_target
from .const import SENSOR_MODE_USAGE, UNIT_USES

USAGE_KEY = "usage"
"""The key that a reply adds to a task or a part. It is never stored."""

_READ_ONLY_PART_KEYS = (USAGE_KEY, "file_name", "file_content_type", "file_size")

Reader = Callable[[dict[str, Any]], float | None]
"""Reads the live value of a ``sensor`` block, or ``None`` when there is none."""


def _usage(
    consumed: float | None, target: float, unit: str | None, due: datetime | None
) -> dict[str, Any]:
    """The 6 fields. Each key is always there, and an unknown amount is ``None``."""
    remaining = percent = None
    if consumed is not None:
        consumed = round(consumed, 3)
        remaining = round(target - consumed, 3)
        percent = round(min(100.0, consumed / target * 100), 1)
    return {
        "consumed": consumed,
        "target": target,
        "remaining": remaining,
        "percent": percent,
        "unit": unit,
        "backstop_due": due.isoformat() if due is not None else None,
    }


def meter_usage(
    task: dict[str, Any], read: Reader, *, tz: tzinfo | None
) -> dict[str, Any] | None:
    """The usage of a usage meter task, or ``None`` for every other task.

    The amounts are ``None`` while the meter has no reading or the task has no start
    value. A target that is not a number above 0 (a hand-edited file) gives ``None``.
    """
    cfg = sensor_tasks.sensor_config(task)
    if cfg is None or cfg.get("mode") != SENSOR_MODE_USAGE:
        return None
    target = sensor_tasks.parse_reading(cfg.get("target"))
    if target is None or target <= 0:
        return None
    return _usage(
        sensor_tasks.meter_consumed(read(cfg), cfg.get("baseline")),
        target,
        cfg.get("unit") or None,
        sensor_tasks.backstop_due(task, cfg, tz=tz),
    )


def counted_usage(
    part: dict[str, Any],
    use_task: dict[str, Any],
    replace_task: dict[str, Any],
    *,
    tz: tzinfo | None,
) -> dict[str, Any]:
    """The usage of a counted wear item: its uses since the last replacement."""
    return _usage(
        reconcile.counted_uses(use_task, replace_task, part),
        part_use_target(part),
        UNIT_USES,
        reconcile.replacement_backstop_due(part, replace_task, tz=tz),
    )


def tasks_with_usage(
    assets: dict[str, dict[str, Any]],
    tasks: dict[str, dict[str, Any]],
    read: Reader,
    *,
    tz: tzinfo | None,
) -> list[dict[str, Any]]:
    """Every task, with a ``usage`` on each one that counts uses or reads a meter.

    Both tasks of a counted wear item get the same usage. A task without a count or a
    meter has no ``usage`` key, so the reply grows only for the tasks that have one.
    The stored tasks are not changed.
    """
    usages: dict[str, dict[str, Any]] = {}
    for _asset, part, use_task, replace_task in reconcile.counted_part_pairs(
        assets, tasks
    ):
        counted = counted_usage(part, use_task, replace_task, tz=tz)
        usages[use_task["id"]] = usages[replace_task["id"]] = counted
    result = []
    for task_id, task in tasks.items():
        usage = usages.get(task_id) or meter_usage(task, read, tz=tz)
        result.append(task if usage is None else {**task, USAGE_KEY: dict(usage)})
    return result


def assets_with_usage(
    assets: dict[str, dict[str, Any]],
    tasks: dict[str, dict[str, Any]],
    *,
    tz: tzinfo | None,
) -> list[dict[str, Any]]:
    """Every appliance, with a ``usage`` on each part that counts uses.

    The stored appliances and parts are not changed.
    """
    usages = {
        (asset["id"], part["id"]): counted_usage(part, use_task, replace_task, tz=tz)
        for asset, part, use_task, replace_task in reconcile.counted_part_pairs(
            assets, tasks
        )
    }
    counted = {asset_id for asset_id, _part_id in usages}
    return [
        asset
        if asset["id"] not in counted
        else {
            **asset,
            "parts": [
                {**part, USAGE_KEY: usage}
                if (usage := usages.get((asset["id"], part.get("id"))))
                else part
                for part in asset["parts"]
            ],
        }
        for asset in assets.values()
    ]


def sendable_part(value: Any, clearable: Collection[str]) -> Any:
    """A part of ``list_assets`` as the part schema takes it.

    A script reads the parts, changes 1 field and sends them to ``update_asset``. The
    reply has keys that the schema refuses: ``usage`` and the 3 file fields are
    read-only, and ``None`` is a field with no value. A part list reads a missing field
    the same as an empty one, so all of them are dropped. *clearable* holds the fields
    that can have no value: ``None`` in a different key goes to the schema, which
    refuses it. A value that is no part goes to the schema as it is.
    """
    if not isinstance(value, dict):
        return value
    return {
        key: item
        for key, item in value.items()
        if key not in _READ_ONLY_PART_KEYS and not (item is None and key in clearable)
    }
