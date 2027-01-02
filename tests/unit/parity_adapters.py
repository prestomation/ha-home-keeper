"""The adapters of the parity registry (``tests/fixtures/parity.json``).

1 call of the shipped Python function per rule id. ``test_shared_cases.py`` and
``test_parity_corpus.py`` both use them; ``frontend/test/parity-adapters.js`` is the
TypeScript twin. An adapter only turns a case into the function's arguments and its
result into the form that the case file states. It holds no rule of its own.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

import hk_assets as assets
import hk_notifications as notifications
import hk_profiles as profiles
import hk_reconcile as reconcile
import hk_sensor_tasks as sensor_tasks

ROOT = Path(__file__).resolve().parents[2]
REGISTRY = json.loads((ROOT / "tests/fixtures/parity.json").read_text())

# A notification length that no task carries, so the adapter can tell "the task's own
# length" from "the fallback" in what snooze_hours_for returns.
_FALLBACK_HOURS = 9999


def _when(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def _profile(case: dict[str, Any], data: dict[str, Any]) -> bool:
    now = _when(case.get("now") or data["now"])
    return profiles.matches_filter(case["task"], case["filter"], now=now)


def _quantity(case: dict[str, Any], _data: dict[str, Any]) -> str:
    return assets.format_quantity(case["value"], case["unit"], case.get("lang") or "en")


def _snooze(case: dict[str, Any], _data: dict[str, Any]) -> int | None:
    hours = notifications.snooze_hours_for(
        case["input"], {"snooze_hours": _FALLBACK_HOURS}
    )
    return None if hours == _FALLBACK_HOURS else hours


def _use_count(case: dict[str, Any], _data: dict[str, Any]) -> int:
    return reconcile.uses_since_replacement(
        case["input"]["use"], case["input"]["replace"] or {}
    )


def _usage(case: dict[str, Any], _data: dict[str, Any]) -> dict[str, float]:
    task = {
        "recurrence_type": "sensor",
        "sensor": {"mode": "usage"},
        "completions": case["input"],
    }
    return sensor_tasks.usage_interval_stats(task)


def _meter_effect(case: dict[str, Any], _data: dict[str, Any]) -> str | None:
    now = _when("2026-06-01T12:00:00Z")
    given = case["input"]
    task = {
        "recurrence_type": "sensor",
        "created": now.isoformat(),
        **given["task"],
    }
    cfg = task["sensor"]
    before, after = given["now"], given["next"]
    if cfg["mode"] == "usage":
        # The watcher has seen the reading of now, so a low one is a first report.
        low = before is not None and before < cfg["baseline"]
        action = sensor_tasks.evaluate_usage(
            task, reading=after, reset_candidate=before if low else None, now=now
        )["action"]
        return None if action == sensor_tasks.ACTION_KEEP else action
    met = before is not None and sensor_tasks.compare(
        before, cfg["comparison"], cfg["value"]
    )
    action = sensor_tasks.evaluate_threshold(
        task,
        reading=after,
        condition_met_prev=None if before is None else met,
        crossed_at=None,
        now=now,
    )["action"]
    # A kept task and a task with no action look the same in the dialog.
    return None if action == sensor_tasks.ACTION_KEEP else action


ADAPTERS: dict[str, Callable[[dict[str, Any], dict[str, Any]], Any]] = {
    "profile_filter": _profile,
    "companion_keys": lambda c, _d: sorted(profiles.companion_keys(c["input"])),
    "quantity_format": _quantity,
    "decimal_mark": lambda c, _d: assets.decimal_mark(c["input"]),
    "part_low": lambda c, _d: assets.part_is_low(c["input"]),
    "part_tracks_stock": lambda c, _d: assets.part_tracks_stock(c["input"]),
    "icon": lambda c, _d: notifications.normalize_icon(c["input"]),
    "snooze_hours": _snooze,
    "buy_task": lambda c, _d: reconcile.buy_source(c["input"]) is not None,
    "use_count": _use_count,
    "usage_intervals": _usage,
    "edge_sensor_modes": lambda c, _d: sensor_tasks.holds_edge_state(c["input"]),
    "meter_effect": _meter_effect,
}
