"""The meter of a usage task as version 0.40.0 kept it. Do not change this file.

The functions are a copy of that version: ``sensor_tasks.py``, ``undo_chain.py`` and the
store. Only the docstrings, the log lines and ``self`` are gone. ``test_meter_log.py``
compares the conversion of ``meter_log`` with them. The actions at the end call them in
the order of the store.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import hk_recurrence as recurrence

REC_SENSOR = "sensor"
SENSOR_MODE_USAGE = "usage"


@dataclass
class Link:
    at: datetime
    before: Any
    after: Any


def chain_remove(links: Iterable[Link], removed: Link) -> None:
    later = [link for link in links if link.at > removed.at]
    if later:
        following = min(later, key=lambda link: link.at)
        if following.before == removed.after:
            following.before = removed.before


def chain_move(links: Iterable[Link], old: Link, new: Link, current: Any) -> Any:
    chain = sorted(links, key=lambda link: link.at)
    was = sum(link.at < old.at for link in chain)
    place = sum(link.at < new.at for link in chain)
    value = new.after if was == place else old.before
    if was < len(chain):
        if chain[was].before == old.after:
            chain[was].before = value
    elif current == old.after:
        current = value
    if was == place:
        return current
    if place < len(chain):
        new.before, chain[place].before = chain[place].before, new.after
        return current
    new.before = current
    return new.after


def sensor_config(task: dict[str, Any]) -> dict[str, Any] | None:
    if task.get("recurrence_type") != REC_SENSOR:
        return None
    cfg = task.get("sensor")
    return cfg if isinstance(cfg, dict) else None


def latest_decision_ts(task: dict[str, Any]) -> str | None:
    stamps = [
        raw
        for raw in (
            task.get("last_completed"),
            *(entry.get("ts") for entry in task.get("skips", [])),
        )
        if raw
    ]
    # ISO-8601 with a consistent offset sorts lexicographically, but a store that has
    # seen a timezone change can hold mixed offsets, so compare parsed instants.
    parsed = []
    for raw in stamps:
        try:
            when = recurrence._parse(raw)
        except ValueError:
            continue
        if when is not None:
            parsed.append((when, raw))
    return max(parsed)[1] if parsed else None


def baseline_after_delete(
    task: dict[str, Any],
    removed_entry: dict[str, Any] | None,
    *,
    was_latest: bool,
) -> tuple[bool, float | None]:
    cfg = sensor_config(task)
    if cfg is None or cfg.get("mode") != SENSOR_MODE_USAGE or not was_latest:
        return (False, None)
    if removed_entry is not None and "meter_start" in removed_entry:
        return (True, removed_entry.get("meter_start"))
    # Backward compatibility: an entry stamped before ``meter_start`` existed. The
    # baseline was anchored to the reading at the previous completion, which is the
    # latest one still in the history now.
    latest_ts = task.get("last_completed")
    latest = next(
        (c for c in task.get("completions", []) if c.get("ts") == latest_ts), None
    )
    return (True, (latest or {}).get("reading"))


def _meter_links(
    task: dict[str, Any],
) -> list[tuple[dict[str, Any], Link]]:
    entries = [*(task.get("completions") or []), *(task.get("skips") or [])]
    return [(entry, meter_link(entry)) for entry in entries if "meter_start" in entry]


def meter_link(entry: dict[str, Any]) -> Link:
    return Link(
        at=datetime.fromisoformat(entry["ts"]),
        before=entry["meter_start"],
        after=entry.get("reading"),
    )


def _store_meter_links(
    linked: list[tuple[dict[str, Any], Link]],
) -> None:
    for entry, link in linked:
        entry["meter_start"] = link.before


def unlink_meter_start(task: dict[str, Any], removed: dict[str, Any]) -> None:
    if "meter_start" not in removed:
        return
    linked = _meter_links(task)
    chain_remove([link for _entry, link in linked], meter_link(removed))
    _store_meter_links(linked)


def move_meter_start(task: dict[str, Any], old: dict[str, Any], new_ts: str) -> None:
    cfg = sensor_config(task)
    if cfg is None or cfg.get("mode") != SENSOR_MODE_USAGE or "meter_start" not in old:
        return
    linked = _meter_links(task)
    moved = next(link for entry, link in linked if entry["ts"] == new_ts)
    others = [link for _entry, link in linked if link is not moved]
    cfg["baseline"] = chain_move(others, meter_link(old), moved, cfg.get("baseline"))
    _store_meter_links(linked)


def _stamp_meter_start(
    task: dict[str, Any], when: Any, *, entries: str = "completions"
) -> None:
    cfg = sensor_config(task)
    if cfg is None or cfg.get("mode") != SENSOR_MODE_USAGE:
        return
    ts = when.isoformat()
    entry = next((c for c in task.get(entries, []) if c.get("ts") == ts), None)
    if entry is not None:
        entry["meter_start"] = cfg.get("baseline")


def _reset_usage_baseline(task: dict[str, Any], reading: float | None) -> None:
    cfg = sensor_config(task)
    if cfg is None or cfg.get("mode") != SENSOR_MODE_USAGE:
        return
    cfg["baseline"] = reading


def _reanchor_from_completion(task: dict[str, Any], ts: str) -> float | None:
    cfg = sensor_config(task)
    if cfg is None or cfg.get("mode") != SENSOR_MODE_USAGE:
        return None
    # Only the entry currently anchoring the meter re-anchors it, and a later skip
    # may hold that role — correcting the reading on a completion a skip has since
    # superseded is pure bookkeeping.
    if ts != latest_decision_ts(task):
        return None
    entry = next((c for c in task.get("completions", []) if c.get("ts") == ts), None)
    reading = (entry or {}).get("reading")
    if reading is None or reading == cfg.get("baseline"):
        return None
    cfg["baseline"] = reading
    return float(reading)


def _reanchor_from_skip(task: dict[str, Any], ts: str) -> float | None:
    cfg = sensor_config(task)
    if cfg is None or cfg.get("mode") != SENSOR_MODE_USAGE:
        return None
    if ts != latest_decision_ts(task):
        return None
    entry = next((s for s in task.get("skips", []) if s.get("ts") == ts), None)
    reading = (entry or {}).get("reading")
    if reading is None or reading == cfg.get("baseline"):
        return None
    cfg["baseline"] = reading
    return float(reading)


# ── the actions of the store ─────────────────────────────────────────────────

FIELDS = ("note", "reading")


def done(task, when, reading, now):
    metadata = {} if reading is None else {"reading": reading}
    latest = recurrence._parse(latest_decision_ts(task))
    recurrence.apply_completion(task, when, now=now, metadata=metadata)
    if latest is None or when >= latest:
        _stamp_meter_start(task, when)
        _reset_usage_baseline(task, reading)


def skip(task, when, reading):
    metadata = {} if reading is None else {"reading": reading}
    recurrence.skip_occurrence(task, now=when, metadata=metadata)
    _stamp_meter_start(task, when, entries="skips")
    _reset_usage_baseline(task, reading)


def edit(task, log, ts, reading):
    new = {"note": "n", "reading": reading}
    if log == "completions":
        recurrence.update_completion(task, ts, new, fields=FIELDS)
        _reanchor_from_completion(task, ts)
    else:
        recurrence.update_skip(task, ts, new, fields=FIELDS)
        _reanchor_from_skip(task, ts)


def delete(task, log, ts, now):
    removed = next(e for e in task[log] if e["ts"] == ts)
    was_latest = ts == latest_decision_ts(task)
    if log == "completions":
        recurrence.remove_completion(task, ts, now=now)
    else:
        recurrence.remove_skip(task, ts)
    unlink_meter_start(task, removed)
    should_set, restored = baseline_after_delete(task, removed, was_latest=was_latest)
    if should_set:
        task["sensor"]["baseline"] = restored


def move(task, log, old_ts, new_ts, now):
    old = dict(next(e for e in task[log] if e["ts"] == old_ts))
    change = recurrence.move_completion
    if log == "skips":
        change = recurrence.move_skip
    change(task, old_ts, new_ts, now=now)
    move_meter_start(task, old, new_ts)
