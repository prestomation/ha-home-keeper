"""Who a task is assigned to, and who gets it next (#561).

A task holds an ``assignee`` (a ``person`` entity id) and an optional ``rotation``:
the persons that take turns, and the mode that picks the next one. Only a completion
moves a task to the next person. :func:`advance` does that, and :func:`undo` puts the
person back when the user removes that completion.

Pure. The caller says which persons are gone, because only Home Assistant can tell.
"""

from __future__ import annotations

import re
from collections.abc import Collection
from datetime import datetime
from typing import Any

from .const import (
    COMPLETION_ASSIGNEE,
    MAX_ENTITY_ID_LEN,
    MAX_ROTATION_MEMBERS,
    REC_ONE_OFF,
    ROTATION_FEWEST,
    ROTATION_MODES,
    ROTATION_ROUND_ROBIN,
)

_PERSON_ID = re.compile(r"person\.[a-z0-9_]+")


def normalize_assignee(value: Any) -> str | None:
    """A ``person`` entity id, or ``None`` for an empty value. Else ``ValueError``."""
    if value in (None, ""):
        return None
    if (
        not isinstance(value, str)
        or len(value) > MAX_ENTITY_ID_LEN
        or not _PERSON_ID.fullmatch(value)
    ):
        raise ValueError(f"not a person entity id: {value!r}")
    return value


def normalize_rotation(
    value: Any, *, stored: dict[str, Any] | None, now: datetime
) -> dict[str, Any] | None:
    """The stored shape of a rotation, or ``None`` for one with no members.

    ``since`` is the time from which the fewest-completions mode counts. It moves to
    *now* when the list gets a person that *stored* does not have. All persons then
    start equal, and a new person does not get each task for months. A *value* that
    names its own ``since``, such as an imported one, keeps it.
    """
    if value in (None, ""):
        return None
    if not isinstance(value, dict):
        raise ValueError("rotation must be a mapping")
    mode = value.get("mode") or ROTATION_ROUND_ROBIN
    if mode not in ROTATION_MODES:
        raise ValueError(f"invalid rotation mode: {mode!r}")
    raw = value.get("members") or []
    if not isinstance(raw, (list, tuple)):
        raise ValueError("rotation members must be a list")
    members = list(dict.fromkeys(filter(None, map(normalize_assignee, raw))))
    if len(members) > MAX_ROTATION_MEMBERS:
        raise ValueError(f"a rotation has at most {MAX_ROTATION_MEMBERS} members")
    if not members:
        return None
    if value.get("since"):
        since = datetime.fromisoformat(str(value["since"]))
        if since.tzinfo is None:
            since = since.replace(tzinfo=now.tzinfo)
    elif stored and set(members) <= set(stored["members"]):
        since = datetime.fromisoformat(stored["since"])
    else:
        since = now
    return {"mode": mode, "members": members, "since": since.isoformat()}


def persons_of(task: dict[str, Any]) -> set[str]:
    """Each person that the assignee and the rotation of *task* name."""
    members = (task.get("rotation") or {}).get("members", [])
    return {person for person in (*members, task.get("assignee")) if person}


def _counts(task: dict[str, Any], since: datetime) -> dict[str, int]:
    """How many completions each person has from *since*.

    A completion with no ``who`` counts for the person who had the task. Without that,
    a person whose completions come from a wall button keeps the lowest count, and so
    keeps the task.
    """
    counts: dict[str, int] = {}
    for entry in task.get("completions") or []:
        person = entry.get("who") or entry.get(COMPLETION_ASSIGNEE)
        if person and datetime.fromisoformat(entry["ts"]) >= since:
            counts[person] = counts.get(person, 0) + 1
    return counts


def next_assignee(
    task: dict[str, Any], current: str | None, *, gone: Collection[str] = ()
) -> str | None:
    """The person after *current* in the rotation of *task*, or ``None``.

    The candidates start after *current* in the list and end with *current*. Taking
    turns picks the first one. Fewest completions picks the lowest count, and the same
    order decides a tie. A person in *gone* is never picked.
    """
    rotation = task.get("rotation")
    if not rotation:
        return None
    members = rotation["members"]
    start = members.index(current) + 1 if current in members else 0
    order = [p for p in members[start:] + members[:start] if p not in gone]
    if not order:
        return None
    if rotation["mode"] == ROTATION_FEWEST:
        counts = _counts(task, datetime.fromisoformat(rotation["since"]))
        return min(order, key=lambda person: counts.get(person, 0))
    return order[0]


def advance(task: dict[str, Any], ts: str, *, gone: Collection[str] = ()) -> None:
    """Move *task* to its next person after the completion at *ts*, in place.

    ``recurrence.apply_completion`` runs first. A completion that only fills in the log
    moves no person, as it moves no due date. The entry records who had the task. A
    person in *gone* leaves the task here (#561). A one-off is done for good, so it
    stays with its person.
    """
    if task.get("last_completed") != ts:
        return
    held = task.get("assignee")
    if held is None:
        return
    for entry in task["completions"]:
        if entry["ts"] == ts:
            entry[COMPLETION_ASSIGNEE] = held
    if task.get("recurrence_type") == REC_ONE_OFF:
        return
    rotation = task.get("rotation")
    if rotation is None:
        if held in gone:
            task["assignee"] = None
        return
    task["assignee"] = next_assignee(task, held, gone=gone)
    members = [person for person in rotation["members"] if person not in gone]
    task["rotation"] = {**rotation, "members": members} if members else None


def undo(before: dict[str, Any], after: dict[str, Any], ts: str) -> None:
    """Give *after* back to the person who had the task before the completion at *ts*.

    *before* still has the completion and *after* does not. Only the latest completion
    moved the task to the person who has it now. If a user picked another person since
    then, the pick stays.
    """
    if before.get("last_completed") != ts or not before.get("rotation"):
        return
    held = next(
        (e.get(COMPLETION_ASSIGNEE) for e in before["completions"] if e["ts"] == ts),
        None,
    )
    if held and next_assignee(before, held) == before.get("assignee"):
        after["assignee"] = held


def rename_person(task: dict[str, Any], old: str, new: str) -> list[str]:
    """Follow the rename of the person *old* to *new*, in place.

    The history follows too. Else the fewest-completions mode counts 0 for the person,
    and gives them each task. Returns the changed fields, for the update event.
    """
    changed: list[str] = []
    if task.get("assignee") == old:
        task["assignee"] = new
        changed.append("assignee")
    rotation = task.get("rotation")
    if rotation and old in rotation["members"]:
        members = [new if person == old else person for person in rotation["members"]]
        task["rotation"] = {**rotation, "members": list(dict.fromkeys(members))}
        changed.append("rotation")
    for log in ("completions", "skips"):
        entries = task.get(log) or []
        renamed = [
            {
                key: new
                if key in ("who", COMPLETION_ASSIGNEE) and value == old
                else value
                for key, value in entry.items()
            }
            for entry in entries
        ]
        if renamed != entries:
            task[log] = renamed
            changed.append(log)
    return changed
