"""The start of a usage meter, calculated from the log of the task.

A usage task counts from a start value: "3,000 of 10,000 km since 84,000". The start is
the value of the latest item in time. An item is:

* a completion or a skip with a reading, or
* ``count_start`` of the task: the first start, or the last one that was set by hand.

Nothing else stores the start, so an edit, a move, a delete and an import of an entry
need no correction. An entry keeps an extra key in 2 cases only:

* ``meter_set``: the meter value after this entry, when it is not the reading. The
  sensor was unavailable, the user removed the reading, or the meter went back to a
  lower value. ``None`` means that the next reading of the sensor is the value.
* ``old_meter``: the reading is of a different meter than the one of now. The value
  names that meter (:func:`meter_id`).

``sensor.baseline`` and the ``meter_start`` of each entry are output
(:func:`write_output`): the API shows the first one, and an older version reads both.
:func:`convert` reads them 1 time, for a task that an older version stored.

Pure: no Home Assistant import, and the time comes in as an argument.
"""

from __future__ import annotations

import copy
from datetime import datetime, timedelta
from typing import Any

from .const import REC_SENSOR, SENSOR_MODE_USAGE

COUNT_START = "count_start"
METER_SET = "meter_set"
OLD_METER = "old_meter"
METER_START = "meter_start"
LOGS = ("completions", "skips")

Entry = dict[str, Any]


def usage_binding(task: dict[str, Any]) -> dict[str, Any] | None:
    """The sensor binding of *task* if it counts the use of a meter, else ``None``."""
    cfg = task.get("sensor")
    if task.get("recurrence_type") != REC_SENSOR or not isinstance(cfg, dict):
        return None
    return cfg if cfg.get("mode") == SENSOR_MODE_USAGE else None


def meter_id(task: dict[str, Any]) -> str:
    """Which meter a usage *task* reads: its entity and attribute, else ``""``."""
    cfg = usage_binding(task)
    if cfg is None:
        return ""
    return ":".join(filter(None, (cfg.get("entity_id"), cfg.get("attribute"))))


def entry_at(task: dict[str, Any], log: str, ts: str) -> Entry | None:
    """The entry of *log* (``completions`` or ``skips``) at *ts*."""
    return next((e for e in task.get(log) or [] if e.get("ts") == ts), None)


def _moment(raw: Any) -> datetime | None:
    """A stored time, or ``None`` if nothing can be ordered against it."""
    try:
        when = datetime.fromisoformat(raw)
    except (TypeError, ValueError):
        return None
    return when if when.tzinfo else None


def _entries(task: dict[str, Any]) -> list[tuple[datetime, bool, str, Entry]]:
    """Each log entry with its time, oldest first.

    At 1 instant, a skip is before a completion. An entry with a time that is not
    valid has no place in the order, so it is left out.
    """
    found = []
    for log in LOGS:
        entries = task.get(log)
        for entry in entries if isinstance(entries, list) else []:
            when = _moment(entry.get("ts")) if isinstance(entry, dict) else None
            if when is not None:
                found.append((when, log == "completions", log, entry))
    return sorted(found, key=lambda item: item[:2])


def _value(entry: Entry) -> Any:
    """The value of the meter after *entry*."""
    return entry[METER_SET] if METER_SET in entry else entry.get("reading")


def _says(entry: Entry) -> bool:
    """Whether *entry* set the meter of now. With no reading and no mark it did not."""
    return OLD_METER not in entry and (
        METER_SET in entry or entry.get("reading") is not None
    )


def _since(task: dict[str, Any]) -> datetime | None:
    """The time of ``count_start``. ``None`` is before each entry."""
    return _moment((task.get(COUNT_START) or {}).get("ts"))


def _items(task: dict[str, Any]) -> list[Entry]:
    """The entries that set the meter later than ``count_start``, oldest first."""
    since = _since(task)
    return [
        entry
        for when, _done, _log, entry in _entries(task)
        if (since is None or when >= since) and _says(entry)
    ]


def baseline(task: dict[str, Any]) -> Any:
    """The value that usage *task* counts from, or ``None`` if the sensor gives it next.

    A task with no ``count_start`` is not converted, so its stored value holds.
    """
    cfg = usage_binding(task)
    if cfg is None:
        return None
    start = task.get(COUNT_START)
    if start is None:
        return cfg.get("baseline")
    items = _items(task)
    return _value(items[-1]) if items else start.get("value")


# ── the changes ──────────────────────────────────────────────────────────────


def set_start(task: dict[str, Any], value: float | None, now: datetime) -> None:
    """Count from *value*. It is later than each entry that the log has now.

    The time is *now*, or directly after an entry at that time. An entry with a date in
    the future gets the value too. So the value counts at once, and it stays when the
    user corrects that date.
    """
    since = now
    for when, _done, _log, entry in _entries(task):
        if when == now:
            since = now + timedelta(microseconds=1)
        elif when > now and _says(entry):
            entry[METER_SET] = value
    task[COUNT_START] = {"value": value, "ts": since.isoformat()}


def watcher_start(task: dict[str, Any], value: float) -> None:
    """Count from *value*, a reading that the watcher took.

    There was no start, or the meter went back to a lower value. The value belongs to
    the latest entry, so it goes away with that entry. Entries with no value before it
    get it too: it is the first reading after each of them.
    """
    items = _items(task)
    for entry in reversed(items):
        known = _value(entry) is not None
        if known and entry is not items[-1]:
            return
        entry[METER_SET] = value
        if known:
            return
    start = task.get(COUNT_START) or {}
    if not items or start.get("value") is None:
        task[COUNT_START] = {**start, "value": value}


def record(task: dict[str, Any], log: str, ts: str, before: dict[str, Any]) -> None:
    """Follow the new entry at *ts* in *log*.

    The latest entry sets the start, also if its date is before the time of a start that
    was set by hand or by a change of the sensor: the user records earlier work.

    With no reading, the next reading of the sensor is the start. An older entry with no
    reading says nothing about the meter. If it takes the place of an entry (*before* is
    the task with that one), it keeps the value of that entry.
    """
    entry = entry_at(task, log, ts)
    if entry is None or usage_binding(task) is None:
        return
    when, *_rest, latest = _entries(task)[-1]
    since = _since(task)
    if latest is entry and since is not None and when < since:
        _set_since(task, when)
    if entry.get("reading") is not None:
        return
    first = entry_at(before, log, ts) or {}
    if latest is entry:
        entry[METER_SET] = None
    elif _says(first):
        entry[METER_SET] = _value(first)


def _set_since(task: dict[str, Any], when: datetime) -> None:
    """Move the time of ``count_start`` to *when*. Its value stays."""
    task[COUNT_START] = {**task[COUNT_START], "ts": when.isoformat()}


def after_move(task: dict[str, Any], log: str, ts: str, old_ts: str) -> None:
    """Follow a move of an entry of *log* from *old_ts* to *ts*.

    An entry that becomes the latest one sets the start, as a new one does. When the
    latest one goes back, a value of it that is not its reading stays the start, because
    it is the state of the meter now. Else the order decides, and not only the dates:
    the entry goes past ``count_start`` only if it goes past a different entry too.
    """
    entry, when, was = entry_at(task, log, ts), _moment(ts), _moment(old_ts)
    if usage_binding(task) is None or entry is None or when is None or was is None:
        return
    entries, since = _entries(task), _since(task)
    others = [at for at, *_rest, other in entries if other is not entry]
    past_others = OLD_METER not in entry and bool(others)
    if past_others and was < others[-1] and entries[-1][3] is entry:
        entry.pop(METER_SET, None)
        record(task, log, ts, {})
        return
    counted = since is None or was >= since
    back = past_others and counted and when < others[-1] <= was
    if back and _value(entry) != entry.get("reading"):
        value = entry.pop(METER_SET)
        items = [item for item in _items(task) if item is not entry]
        if items:
            items[-1][METER_SET] = value
        else:
            task[COUNT_START] = {**task[COUNT_START], "value": value}
    if since is None:
        return
    first = max((at for at in others if at < since), default=None)
    last = min((at for at in others if at >= since), default=None)
    if (first is not None and when <= first) or (last is not None and when >= last):
        return
    if counted and when < since:
        _set_since(task, when)
    elif not counted and when >= since:
        _set_since(task, when + timedelta(microseconds=1))


def date_start(task: dict[str, Any], now: datetime) -> None:
    """Keep the start of a stored *task* when an import adds old work to its log.

    If no entry set the meter, the start is from now, so no entry of the file moves it.
    Else an entry of the file from before the log does not move it.
    """
    start = task.get(COUNT_START)
    if start is None:
        return
    items = _items(task)
    if not items:
        _set_since(task, max(now, _since(task) or now))
    elif "ts" not in start:
        _set_since(task, _moment(items[0]["ts"]) or now)


def after_edit(task: dict[str, Any], entry: Entry, old: Entry) -> None:
    """Follow an edit of the reading of *entry*. *old* is the entry from before it.

    A removed reading stays the value of the meter, because the user gave no new one. A
    typed reading is the value, and the first one of an entry is of the meter of now.
    """
    was, reading = old.get("reading"), entry.get("reading")
    if reading == was:
        return
    other = OLD_METER in entry
    if reading is None and not other and usage_binding(task) is not None:
        entry.setdefault(METER_SET, was)
        return
    entry.pop(METER_SET, None)
    if was is None or reading is None:
        entry.pop(OLD_METER, None)


def after_import(
    task: dict[str, Any], replaced: list[tuple[str, Entry]], sent: Any, now: datetime
) -> None:
    """Follow an import of a log into *task*.

    *replaced* has the stored entries that an entry of the file took the place of.
    *sent* is the start that the file gives, or ``None``. The file has no
    ``count_start``, so a start that the log does not give is set at *now*.
    """
    for log, stored in replaced:
        entry = entry_at(task, log, stored["ts"])
        if entry is None:
            continue
        for key in (METER_SET, OLD_METER):
            entry.pop(key, None)
            if key in stored:
                entry[key] = stored[key]
        after_edit(task, entry, stored)
    if usage_binding(task) is not None and sent is not None and baseline(task) != sent:
        set_start(task, sent, now)


def change_meter(task: dict[str, Any], before: dict[str, Any], now: datetime) -> None:
    """Follow an edit of the task. *before* is the task from before it.

    With the same meter, only a different start in the edit changes the start. With a
    different meter, the count starts now, each reading of the old meter gets
    :data:`OLD_METER`, and the readings of the new one, from an earlier time, lose it.
    The logs are new lists, so *before* does not change.
    """
    old, new = meter_id(before), meter_id(task)
    cfg = usage_binding(task)
    sent = (cfg or {}).get("baseline")
    for log in LOGS:
        if task.get(log):
            task[log] = [_marked(entry, old, new) for entry in task[log]]
    if old != new:
        task.pop(COUNT_START, None)
        if cfg is not None:
            set_start(task, sent, now)
    elif cfg is not None:
        start = baseline(before)
        if sent is not None and sent != start:
            set_start(task, sent, now)
        elif start is not None:
            cfg["baseline"] = start


def _marked(entry: Entry, old: str, new: str) -> Entry:
    """A copy of *entry* with the mark for a task that read *old* and reads *new*."""
    if old == new:
        return {**entry}
    meter = entry.get(OLD_METER, old)
    entry = {key: value for key, value in entry.items() if key != OLD_METER}
    if _value(entry) is None:
        # It waited for the sensor of that time, which gives no value now.
        entry.pop(METER_SET, None)
    return entry if meter == new else {**entry, OLD_METER: meter}


def rename_meter(task: dict[str, Any], old_id: str, new_id: str) -> bool:
    """Follow a renamed entity in the :data:`OLD_METER` names of *task*.

    Returns whether a name changed.
    """
    changed = False
    for log in LOGS:
        for entry in task.get(log) or []:
            entity, colon, attribute = str(entry.get(OLD_METER, "")).partition(":")
            if entity == old_id:
                entry[OLD_METER] = f"{new_id}{colon}{attribute}"
                changed = True
    return changed


def transfer_record(entry: Entry) -> dict[str, Any]:
    """The :data:`OLD_METER` key of a log *entry*, or ``{}`` if it has none."""
    meter = entry.get(OLD_METER)
    return {OLD_METER: meter} if isinstance(meter, str) else {}


# ── older versions ───────────────────────────────────────────────────────────


def write_output(task: dict[str, Any]) -> None:
    """Write the calculated start where the API and an older version read it.

    ``meter_start`` is the value from before the entry, which an older version puts back
    when the user deletes the entry.
    """
    cfg = usage_binding(task)
    if cfg is None or COUNT_START not in task:
        return
    items = {id(entry) for entry in _items(task)}
    value = task[COUNT_START].get("value")
    for _when, _done, _log, entry in _entries(task):
        entry[METER_START] = value
        if id(entry) in items:
            value = _value(entry)
    # ``None`` after a change of the meter goes in an export: the log has readings.
    if value is not None or "baseline" in cfg or "ts" in task[COUNT_START]:
        cfg["baseline"] = value


def convert(task: dict[str, Any]) -> bool:
    """Give a task of an older version its ``count_start``. Returns whether it changed.

    The start stays as it is, and so does the start after each undo. For each entry,
    from the latest one back, the value after it is what that version had before the
    next entry. Where the reading is a different number, ``meter_set`` keeps the value.

    A converted task that an older version changed after a downgrade is converted again:
    then its stored start or a ``meter_start`` is not the one of :func:`write_output`.
    """
    cfg = usage_binding(task)
    if cfg is None:
        return False
    value = cfg.get("baseline")
    if COUNT_START in task:
        calculated = copy.deepcopy(task)
        write_output(calculated)
        entries, since = _entries(task), _since(task)
        other = bool(entries) and OLD_METER in entries[-1][3]
        # The older version moved an entry of a different meter past the start.
        moved = other and since is not None and entries[-1][0] >= since
        if calculated == task and not (moved and not _items(task)):
            return False
        if other:
            # No entry of this meter is the latest one, so the start is later than all.
            set_start(task, value, entries[-1][0])
            return True
    entries = [item for item in _entries(task) if OLD_METER not in item[3]]
    for place, (_when, _done, _log, entry) in reversed(list(enumerate(entries))):
        reading = entry.get("reading")
        latest = place == len(entries) - 1
        if METER_START in entry or latest or reading == value:
            done = [e for _w, is_done, _l, e in entries[:place] if is_done]
            older = _older_undo(entry, done)
        else:
            # A completion that the user added later with an earlier date. It never set
            # the meter, so the start from before it is the one from after it.
            older = value
        entry.pop(METER_SET, None)
        if reading is None:
            # An entry with ``meter_start`` set the meter, also with no reading. And
            # the latest entry holds the start.
            marked = METER_START in entry or latest or older != value
        else:
            marked = reading != value
        if marked:
            entry[METER_SET] = value
        value = older
    task[COUNT_START] = {"value": value}
    return True


def keep_start(task: dict[str, Any], now: datetime) -> None:
    """Give *task* its stored start from *now* on, and do not read its log."""
    value = (usage_binding(task) or {}).get("baseline")
    task[COUNT_START] = {"value": value, "ts": now.isoformat()}


def _older_undo(entry: Entry, completions: list[Entry]) -> Any:
    """The start after an undo of the latest *entry* in version 0.40.

    An entry from before ``meter_start`` existed gives the reading of the latest one of
    *completions*, the completions that stay.
    """
    if METER_START in entry:
        return entry[METER_START]
    return completions[-1].get("reading") if completions else None
