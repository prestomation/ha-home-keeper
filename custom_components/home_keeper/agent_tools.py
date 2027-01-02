"""The rules of the tools that an AI agent of the user can call.

``llm.py`` gives these tools to Home Assistant. This module decides what a tool
answers. It is pure: the caller passes the tasks, the appliances and the time.

3 rules hold for each tool (``docs/design/ai-agent-tools.md``):

* **The server finds the record, and never guesses.** Each word of the search must be
  in the name. If 0 or 2 or more names fit, a write changes nothing and asks the user.
* **The server counts the days.** An agent repeats a number, and calculates none.
* **A reply is built from a list of permitted keys.** A new field of a task or of an
  appliance stays out until a developer adds it here.
"""

from __future__ import annotations

import unicodedata
from collections import OrderedDict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Any

from . import assets as asset_model
from . import steps as step_model
from .const import (
    REC_FLOATING,
    REC_ONE_OFF,
    REC_SENSOR,
    REC_TRIGGERED,
    REC_USE,
    UNIT_DAYS,
    UNIT_MONTHS,
    UNIT_WEEKS,
)
from .recurrence import is_overdue, stored_moment
from .todo_items import is_listed

Record = dict[str, Any]

#: The most rows in 1 reply. ``total`` always gives the full count.
MAX_ROWS = 20
#: The most choices in 1 question. A person cannot choose from a longer spoken list.
MAX_CHOICES = 5
#: The longest note in a reply, and the longest note that a tool writes.
MAX_NOTE = 500
#: The longest task name that a tool writes.
MAX_NAME = 200
#: The longest interval and the last due date of a new task, 10 years. A larger number
#: is a wrong year or a wrong unit of the agent.
MAX_DAYS = 3650
#: A second completion in this time is the same one: an agent that calls 2 times.
REPEAT_WINDOW = timedelta(minutes=10)
#: The requests that :class:`Gate` remembers.
MAX_REQUESTS = 100
#: The most writes in 1 request. A person can name this many jobs in 1 sentence.
MAX_WRITES = 5
#: A shorter word is not searched for inside a longer word.
_MIN_INSIDE = 4
#: The part of the words that 2 names share when they are "very similar".
_SIMILAR = 0.5

#: The unit that an agent gives: the stored unit, its factor and its length in days.
UNITS: dict[str, tuple[str, int, int]] = {
    "days": (UNIT_DAYS, 1, 1),
    "weeks": (UNIT_WEEKS, 1, 7),
    "months": (UNIT_MONTHS, 1, 30),
    "years": (UNIT_MONTHS, 12, 365),
}


@dataclass(frozen=True, slots=True)
class Reply:
    """The answer of a tool: what the agent reads, and what the caller must do."""

    data: Record
    error: bool = False
    """The agent made a wrong call, or no record fits."""
    asked: bool = False
    """The reply is a question to the user. No write can follow in this request."""
    write: Record | None = None
    """The data of the service call to make. None if nothing changes."""


#: The reply to a write that follows a question in the same request.
WAIT = Reply(
    {
        "done": False,
        "error": "Nothing changed. Ask the user the question, and wait for the answer.",
    },
    error=True,
)


#: The reply to a write after :data:`MAX_WRITES` writes in the same request.
LIMIT = Reply(
    {
        "done": False,
        "error": f"Nothing changed. An agent can try {MAX_WRITES} changes in 1 "
        "request. Tell the user which ones were done, and ask if you must go on.",
    },
    error=True,
)


#: The reply to a write that follows the text of a document in the same request.
CONFIRM = Reply(
    {
        "done": False,
        "error": "Nothing changed, because you read a document in this request. Tell "
        "the user what you want to change, and wait for the answer.",
    },
    error=True,
)


@dataclass(slots=True)
class _Request:
    """What the gate knows of 1 request."""

    writes: int = 0
    closed: Reply | None = None


class Gate:
    """Decides if a write tool can write, for each request.

    Home Assistant gives all tool calls of 1 request the same context. An agent that
    answers a question itself does so in the same request, before the user can speak.
    Words in a note can also tell an agent to complete each task. So a request can write
    nothing after a question or a document, and at most :data:`MAX_WRITES` times.

    The caller runs 1 write at a time: it calls :meth:`decide`, and then does the write
    of the reply before the next call.
    """

    def __init__(self) -> None:
        self._requests: OrderedDict[str, _Request] = OrderedDict()

    def _known(self, request: str) -> _Request:
        known = self._requests.setdefault(request, _Request())
        while len(self._requests) > MAX_REQUESTS:
            self._requests.popitem(last=False)
        return known

    def close(self, request: str | None, reply: Reply) -> None:
        """Give *reply* to each later write of *request*. The first reply stays.

        None is a caller with no context, and is not held.
        """
        if request is None:
            return
        known = self._known(request)
        known.closed = known.closed or reply

    def decide(self, request: str | None, rule: Callable[[], Reply]) -> Reply:
        """The reply of *rule*, or a refusal if *request* can write nothing more."""
        known = _Request() if request is None else self._known(request)
        if known.closed:
            return known.closed
        reply = rule()
        if reply.asked:
            known.closed = WAIT
        if reply.write is not None:
            known.writes += 1
            if known.writes == MAX_WRITES:
                known.closed = LIMIT
        return reply


# ── Names ────────────────────────────────────────────────────────────────────


def is_no_space_script(char: str) -> bool:
    """Whether *char* is of a script that writes no spaces between words."""
    return (
        "\u3040" <= char <= "\u30ff"  # Japanese kana
        or "\u3400" <= char <= "\u9fff"  # Chinese characters
        or "\u0e00" <= char <= "\u0e7f"  # Thai
    )


def _is_optional_mark(char: str) -> bool:
    """Whether people leave *char* out, so that it makes no different word.

    These are the accents of Latin, Greek and Cyrillic letters, the vowel points of
    Hebrew and Arabic, and the selector that makes an emoji colored.
    """
    return unicodedata.category(char) == "Mn" and any(
        first <= char <= last
        for first, last in (
            ("\u0300", "\u036f"),
            ("\u0591", "\u05c7"),
            ("\u0610", "\u061a"),
            ("\u064b", "\u065f"),
            ("\u0670", "\u0670"),
            ("\u06d6", "\u06ed"),
            ("\ufe00", "\ufe0f"),
        )
    )


def words(text: str | None) -> list[str]:
    """The words of *text*, with no case, accents or punctuation.

    The marks of Japanese, Hindi and Thai stay, because they make a different word:
    ガス is gas and カス is waste.
    """
    folded = unicodedata.normalize("NFKD", (text or "").casefold())
    kept = [
        char if char.isalnum() or unicodedata.category(char) in ("Mc", "Mn") else " "
        for char in folded
        if not _is_optional_mark(char)
    ]
    return "".join(kept).split()


def is_name(search: str | None, name: str) -> bool:
    """Whether the words of *search* are the full *name*, in any order."""
    return sorted(words(search)) == sorted(words(name))


def names_another(said: str | None, found: Iterable[str], known: Iterable[str]) -> bool:
    """Whether *said* is the full name of a different thing than the one that was found.

    *found* has the names of the match, and *known* the names of all things, also of
    those that are not open. The rule of each tool: the full name of a thing means only
    that thing. If it cannot do the action, the user must choose.
    """
    return (
        bool(words(said))
        and not any(is_name(said, name) for name in found)
        and any(is_name(said, name) for name in known)
    )


def has_all(search: str | None, text: str) -> bool:
    """Whether *text* has each word of *search*. A search with no word fits nothing."""
    have = words(text)
    wanted = words(search)
    return bool(wanted) and all(
        any(word in item for item in have)
        if any(map(is_no_space_script, word))
        else word in have
        for word in wanted
    )


def _shared(search: str | None, text: str) -> int:
    """How many words of *search* are in *text*, or are a part of a word in it."""

    def fits(word: str, item: str) -> bool:
        short, long = sorted((word, item), key=len)
        inside = len(short) >= _MIN_INSIDE or any(map(is_no_space_script, short))
        return word == item or (inside and short in long)

    have = words(text)
    return sum(any(fits(word, item) for item in have) for word in words(search))


def near(
    records: Iterable[Record], search: str | None, label: Callable[[Record], str]
) -> list[Record]:
    """The records that share a word with *search*, the best first."""
    scored = [(_shared(search, label(record)), record) for record in records]
    scored.sort(key=lambda pair: (-pair[0], label(pair[1])))
    return [record for score, record in scored if score]


def _tokens(name: str) -> set[str]:
    """The words of *name*. A script with no spaces gives 1 token for each character."""
    return {
        token
        for word in words(name)
        for token in (word if any(map(is_no_space_script, word)) else [word])
    }


def similar(one: str, other: str) -> bool:
    """Whether 2 task names can be the same task.

    True if 1 name has all words of the other, or if they share half of their words.
    The answer leads to a question, so a wrong "yes" costs 1 question only.
    """
    left, right = _tokens(one), _tokens(other)
    both = left & right
    if not both:
        return False
    return both in (left, right) or len(both) / len(left | right) >= _SIMILAR


# ── What the tools read ──────────────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class Home:
    """The data of 1 tool call."""

    tasks: Mapping[str, Record]
    assets: Mapping[str, Record]
    now: datetime
    areas: Mapping[str, str]
    """Area id to area name."""

    def appliance(self, task: Record) -> Record | None:
        """The appliance that *task* is about."""
        return asset_model.find_archiving_asset(dict(self.assets), task)

    def label(self, task: Record) -> str:
        """The text that a search for *task* reads: its name and its appliance."""
        appliance = self.appliance(task)
        return f"{task['name']} {appliance['name'] if appliance else ''}"

    def names(self, *tasks: Record) -> list[str]:
        """The full names of *tasks*, each one with and without its appliance."""
        return [name for task in tasks for name in (task["name"], self.label(task))]

    def day(self, moment: str | None) -> date | None:
        """The local date of a stored time."""
        parsed = stored_moment(moment)
        return parsed.astimezone(self.now.tzinfo).date() if parsed else None

    def overdue(self, task: Record) -> bool:
        """Whether *task* is overdue. A stored date that is damaged is no date."""
        due = stored_moment(task.get("next_due"))
        return due is not None and is_overdue(task, now=self.now)

    @property
    def today(self) -> date:
        return self.now.date()

    def row(self, task: Record) -> Record:
        """What an agent can read of *task*."""
        row: Record = {"task": task["name"]}
        if appliance := self.appliance(task):
            row["appliance"] = appliance["name"]
        if area := self.areas.get(task.get("area_id") or ""):
            row["area"] = area
        due = self.day(task.get("next_due"))
        row["due"] = due.isoformat() if due else None
        if due:
            row["due_in_days"] = (due - self.today).days
        # A task that is due today is overdue from its exact time, as in the panel.
        if self.overdue(task):
            row["overdue"] = True
        last = self.day(task.get("last_completed"))
        row["last_done"] = last.isoformat() if last else None
        if last:
            row["last_done_days_ago"] = (self.today - last).days
        if task.get("recurrence_type") == REC_FLOATING:
            row["every"] = _every(task["interval"], task["unit"])
        return row


def _every(interval: int, unit: str) -> str:
    """An interval in words, such as ``3 months`` or ``1 week``."""
    return f"{interval} {unit.removesuffix('s') if interval == 1 else unit}"


def _enabled(task: Record) -> bool:
    return bool(task.get("enabled", True))


def _progress(task: Record) -> Record:
    """How many steps of *task* are checked. Empty for a task with no steps."""
    counts = step_model.step_counts(task)
    if not counts["total"]:
        return {}
    return {"steps_checked": counts["done"], "steps_total": counts["total"]}


def _step_hits(task: Record) -> list[Record]:
    """Each step of *task*, with the text of its group or an empty text.

    ``head`` marks a group step. It counts for nothing, because its sub-steps do.
    """
    steps = step_model.task_steps(task)
    hits = []
    group = ""
    for index, step in enumerate(steps):
        head = bool(step_model.sub_steps(steps, index))
        if step.get("indent") != 1:
            group = step["text"] if head else ""
        hits.append(
            {"of": task, "step": step, "group": "" if head else group, "head": head}
        )
    return hits


def _step_row(hit: Record) -> Record:
    """What an agent can read of a step."""
    row: Record = {"step": hit["step"]["text"]}
    if hit["group"]:
        row["group"] = hit["group"]
    row["checked"] = hit["step"].get("done") is True
    return row


def _done_steps(task: Record, checked: Iterable[str] | None = None) -> Record:
    """What the reply to a completion says about the steps of *task*.

    *checked* has the ids from the log entry of a completion that is in the past. The
    completion cleared the steps, so the log is then the only record.
    """
    hits = [hit for hit in _step_hits(task) if not hit["head"]]
    if not hits:
        return {}
    if checked is None:
        checked = [hit["step"]["id"] for hit in hits if hit["step"].get("done") is True]
    done = set(checked)
    left = [hit for hit in hits if hit["step"]["id"] not in done]
    reply: Record = {"steps_total": len(hits), "steps_open": len(left)}
    if left:
        reply["open_steps"] = [
            {key: value for key, value in _step_row(hit).items() if key != "checked"}
            for hit in left[:MAX_ROWS]
        ]
    return reply


def _step_rows(task: Record) -> list[Record]:
    """The steps of *task* that count."""
    return [_step_row(hit) for hit in _step_hits(task) if not hit["head"]]


def _note(text: str | None) -> str | None:
    return (text or "")[:MAX_NOTE] or None


def _names(records: Iterable[Record]) -> list[str]:
    return [record["name"] for record in records][:MAX_CHOICES]


def _with_similar(reply: Record, names: list[str]) -> Reply:
    """*reply*, with the similar names if nothing fits the search."""
    if not reply["total"] and names:
        reply["similar_names"] = names
    return Reply(reply)


def find_tasks(
    home: Home, *, search: str | None = None, due_within_days: int | None = None
) -> Reply:
    """The enabled tasks that fit, by due date. 1 task has its steps."""
    tasks = [task for task in home.tasks.values() if _enabled(task)]
    found = (
        tasks if not search else [t for t in tasks if has_all(search, home.label(t))]
    )
    names = [] if found else _names(near(tasks, search, home.label))
    rows = [home.row(task) | _progress(task) for task in found]
    if len(found) == 1 and (steps := _step_rows(found[0])):
        rows[0]["steps"] = steps
    if due_within_days is not None:
        rows = [
            row for row in rows if row["due"] and row["due_in_days"] <= due_within_days
        ]
    rows.sort(key=lambda row: (row["due"] is None, row["due"] or "", row["task"]))
    return _with_similar(
        {
            "today": home.today.isoformat(),
            "total": len(rows),
            "tasks": rows[:MAX_ROWS],
        },
        names,
    )


def get_history(home: Home, *, search: str, limit: int) -> Reply:
    """The completions of the tasks that fit, the newest first.

    An appliance keeps the history of its deleted tasks, so they are here too.
    """
    sources: list[tuple[str, str | None, list[Record]]] = []
    for task in home.tasks.values():
        appliance = home.appliance(task)
        sources.append(
            (
                task["name"],
                appliance["name"] if appliance else None,
                task.get("completions", []),
            )
        )
    for asset in home.assets.values():
        sources.extend(
            (old.get("task_name") or "", asset["name"], old.get("completions", []))
            for old in asset.get("task_history", [])
        )

    def label(source: tuple[str, str | None, list[Record]]) -> str:
        return f"{source[0]} {source[1] or ''}"

    found = [source for source in sources if has_all(search, label(source))]
    entries = [
        (moment, entry, name, appliance)
        for name, appliance, completions in found
        for entry in completions
        if (moment := stored_moment(entry.get("ts"))) is not None
    ]
    entries.sort(key=lambda item: item[0], reverse=True)
    rows = []
    for moment, entry, name, appliance_name in entries[: min(limit, MAX_ROWS)]:
        done = moment.astimezone(home.now.tzinfo).date()
        row: Record = {
            "date": done.isoformat(),
            "days_ago": (home.today - done).days,
            "task": name,
        }
        if appliance_name:
            row["appliance"] = appliance_name
        if note := _note(entry.get("note")):
            row["note"] = note
        if record := step_model.log_record(entry):
            row["steps_checked"] = len(record[step_model.STEPS_CHECKED])
            row["steps_total"] = record[step_model.STEPS_TOTAL]
        rows.append(row)
    names: list[str] = []
    if not found:
        records = [{"name": name, "appliance": app} for name, app, _ in sources]
        names = _names(
            near(records, search, lambda r: f"{r['name']} {r['appliance'] or ''}")
        )
    return _with_similar(
        {"today": home.today.isoformat(), "total": len(entries), "history": rows}, names
    )


def _part_row(part: Record) -> Record:
    """What an agent can read of a part of an appliance."""
    row: Record = {"part": part["name"]}
    if number := part.get("part_number"):
        row["part_number"] = number
    if replaced := part.get("last_replaced"):
        row["last_replaced"] = replaced
    if part.get("stock") is not None:
        row["stock"] = part["stock"]
        if unit := asset_model.part_stock_unit(part):
            row["unit"] = unit
        if part.get("reorder_at") is not None:
            row["reorder_at"] = part["reorder_at"]
            row["low"] = asset_model.part_is_low(part)
    return row


def _active(assets: Mapping[str, Record]) -> list[Record]:
    return [asset for asset in assets.values() if not asset.get("archived_at")]


def _asset_label(asset: Record) -> str:
    return " ".join(
        str(asset.get(key) or "") for key in ("name", "manufacturer", "model")
    )


def find_appliances(home: Home, *, search: str | None = None) -> Reply:
    """The appliances that fit. 1 appliance also gives its parts, dates and note."""
    active = _active(home.assets)
    found = [a for a in active if not search or has_all(search, _asset_label(a))]
    found.sort(key=lambda asset: str(asset["name"]))
    rows = []
    for asset in found[:MAX_ROWS]:
        tasks = [
            task
            for task in asset_model.tasks_for_asset(asset, list(home.tasks.values()))
            if is_listed(task)
        ]
        row: Record = {"appliance": asset["name"]}
        if brand := asset.get("manufacturer"):
            row["brand"] = brand
        if model := asset.get("model"):
            row["model"] = model
        row["task_count"] = len(tasks)
        row["overdue_count"] = sum(map(home.overdue, tasks))
        row["part_count"] = len(asset.get("parts", []))
        rows.append(row)
    if len(found) == 1:
        asset = found[0]
        rows[0]["parts"] = [_part_row(p) for p in asset.get("parts", [])][:MAX_ROWS]
        # A text detail can hold a serial number or a name, so only dates go out.
        rows[0]["dates"] = {
            entry["label"]: entry["value"]
            for entry in asset.get("metadata", [])
            if entry.get("type") == "date"
        }
        if note := _note(asset.get("notes")):
            rows[0]["note"] = note
    return _with_similar(
        {
            "today": home.today.isoformat(),
            "total": len(found),
            "appliances": rows,
        },
        _names(near(active, search, _asset_label)),
    )


def list_low_stock(home: Home) -> Reply:
    """The parts at or below their reorder number."""
    rows = [
        {**_part_row(part), "appliance": asset["name"]}
        for asset in _active(home.assets)
        for part in asset.get("parts", [])
        if asset_model.part_is_low(part)
    ]
    rows.sort(key=lambda row: (row["appliance"], row["part"]))
    return Reply({"total": len(rows), "parts": rows[:MAX_ROWS]})


# ── What the tools write ─────────────────────────────────────────────────────


def _ask(question: str, choices: Sequence[Record], **extra: Any) -> Reply:
    return Reply(
        {
            "done": False,
            "ask_user": question,
            "total": len(choices),
            "choices": list(choices[:MAX_CHOICES]),
            **extra,
        },
        asked=True,
    )


def _wrong(message: str) -> Reply:
    return Reply({"done": False, "error": message}, error=True)


def _just_done(home: Home, task: Record) -> bool:
    """Whether a completion now is the same one again.

    Each use of a use task counts. A task that is due again since the last completion
    has new work: a condition is true again, or the user moved the date to today.
    """
    last = stored_moment(task.get("last_completed"))
    kind = task.get("recurrence_type")
    armed = kind in (REC_TRIGGERED, REC_SENSOR) and is_listed(task)
    return (
        last is not None
        and kind != REC_USE
        and not armed
        and not home.overdue(task)
        and timedelta(0) <= home.now - last < REPEAT_WINDOW
    )


def complete_task(
    home: Home,
    *,
    task: str | None = None,
    task_id: str | None = None,
    note: str | None = None,
) -> Reply:
    """Find the 1 task to complete, or ask which task it is.

    Open steps do not stop the completion, as on each surface with no dialog: a voice
    device or an automation has nobody who can answer. The reply names them, and an undo
    in the panel puts the checks back.
    """
    pool = [item for item in home.tasks.values() if is_listed(item)]
    others = [item for item in home.tasks.values() if not is_listed(item)]
    known = home.names(*home.tasks.values())

    def choices(items: Iterable[Record]) -> list[Record]:
        return [{"task_id": item["id"], **home.row(item)} for item in items]

    if task_id:
        hits = [item for item in pool if item["id"] == task_id]
    else:
        hits = [item for item in pool if has_all(task, home.label(item))]
    # Some tasks are not open after a completion, such as a one-off task. A second call
    # still means that task, also if a part of its words fits an open task.
    done = [
        item
        for item in others
        if _enabled(item)
        and _just_done(home, item)
        and (item["id"] == task_id or has_all(task, home.label(item)))
        and not names_another(task, home.names(item), known)
    ]

    def has_name(item: Record) -> bool:
        return any(is_name(task, name) for name in home.names(item))

    named = [item for item in done if has_name(item)]
    if named and not task_id:
        # An open task with the same full name gives a question.
        hits = named[:1] + [item for item in hits if has_name(item)]
    elif hits and not task_id and names_another(task, home.names(*hits), known):
        # "Clean gutters" is done or disabled, and only "Clean gutters on the shed" is
        # open. The words are the full name of the first one, so the user must choose.
        return _ask(
            "The task with this name is not open. Is it one of these?", choices(hits)
        )
    if len(hits) > 1:
        return _ask("Which task is done?", choices(hits))
    if not hits:
        hits = done[:1]
        if not hits and (close := near(pool, task, home.label)):
            return _ask(
                "No task has all of these words. Is it one of these?", choices(close)
            )
    if not hits:
        return _wrong("No open task fits. Nothing changed.")
    found = hits[0]
    if _just_done(home, found):
        entry: Record = next(
            (
                entry
                for entry in found.get("completions", [])
                if entry.get("ts") == found["last_completed"]
            ),
            {},
        )
        record = step_model.log_record(entry)
        steps = _done_steps(found, record[step_model.STEPS_CHECKED]) if record else {}
        return Reply({"done": True, "already_done": True, **home.row(found), **steps})
    data: Record = {"task_id": found["id"]}
    if note := _note(note):
        data["note"] = note
    # The completion clears the steps, so the reply takes them from before it.
    return Reply({"done": True, **_done_steps(found)}, write=data)


def check_step(
    home: Home,
    *,
    step: str | None = None,
    step_id: str | None = None,
    task: str | None = None,
    task_id: str | None = None,
    checked: bool = True,
) -> Reply:
    """Find the 1 step to check off, or ask which step it is.

    A group of steps is a step too, and a check of it sets each of its sub-steps.
    """
    fits = [
        item
        for item in home.tasks.values()
        if (not task_id or item["id"] == task_id)
        and (not task or has_all(task, home.label(item)))
    ]
    fixed = bool(task or task_id)
    closed = [item for item in fits if not _enabled(item) or _finished(item)]
    pool = [hit for item in fits if item not in closed for hit in _step_hits(item)]

    def label(hit: Record) -> str:
        """The step, its group and its task, because a user can name all 3."""
        return f"{hit['step']['text']} {hit['group']} {home.label(hit['of'])}"

    def choices(hits: Iterable[Record]) -> list[Record]:
        return [
            {
                "task_id": hit["of"]["id"],
                "step_id": hit["step"]["id"],
                "task": hit["of"]["name"],
                **_step_row(hit),
            }
            for hit in hits
        ]

    if step_id:
        hits = [hit for hit in pool if hit["step"]["id"] == step_id]
    else:
        wide = [hit for hit in pool if has_all(step, label(hit))]
        # The text of the step is first, so the name of a group fits only the group.
        # If the words also fit a step of another task, the user must choose, unless
        # they are the full text of a step.
        hits = [hit for hit in wide if has_all(step, hit["step"]["text"])]
        exact = any(is_name(step, hit["step"]["text"]) for hit in hits)
        if not hits or (not exact and len({hit["of"]["id"] for hit in wide}) > 1):
            hits += [hit for hit in wide if hit not in hits]
        if not hits and (close := near(pool, step, label)):
            return _ask(
                "No step has all of these words. Is it one of these?", choices(close)
            )
    if len(hits) > 1:
        return _ask("Which step is it?", choices(hits))
    if hits and not step_id:
        text = hits[0]["step"]["text"]
        mine = home.names(hits[0]["of"])
        tasks = home.names(*home.tasks.values())
        old = [hit["step"]["text"] for item in closed for hit in _step_hits(item)]
        if (
            names_another(task, mine, tasks)
            or names_another(step, [text], old)
            # With no task, the words for the step can be the name of a task.
            or (not fixed and names_another(step, [text, *mine], tasks))
        ):
            return _ask(
                "A different task or step has exactly this name. Is it this one?",
                choices(hits),
            )
    if not hits:
        return _wrong("No step fits. Nothing changed.")
    found = hits[0]["of"]
    wanted = hits[0]["step"]["id"]
    after = dict(found)
    changed = step_model.check(after, wanted, checked)
    reply = {"done": True, **_step_row(hits[0]), "checked": checked, **_progress(after)}
    if not changed:
        return Reply({**reply, "already_done": True, "task": found["name"]})
    return Reply(
        reply, write={"task_id": found["id"], "step_id": wanted, "done": checked}
    )


def _finished(task: Record) -> bool:
    """Whether *task* is a completed one-off task. It is history, and no duplicate."""
    return task.get("recurrence_type") == REC_ONE_OFF and task.get("next_due") is None


def _find_appliance(
    home: Home,
    appliance: str | None,
    appliance_id: str | None,
    *,
    question: str = "Which appliance is the task for?",
    missing: str = "No appliance fits. Nothing changed. You can leave it out.",
) -> Record | Reply | None:
    """The 1 appliance that fits, a question, or None if the agent gave none."""
    if not appliance and not appliance_id:
        return None
    active = _active(home.assets)

    def choices(items: Iterable[Record]) -> list[Record]:
        rows = []
        for item in items:
            row: Record = {"appliance_id": item["id"], "appliance": item["name"]}
            if brand := item.get("manufacturer"):
                row["brand"] = brand
            if model := item.get("model"):
                row["model"] = model
            rows.append(row)
        return rows

    if appliance_id:
        hits = [asset for asset in active if asset["id"] == appliance_id]
    else:
        hits = [asset for asset in active if has_all(appliance, _asset_label(asset))]
        if len(hits) > 1:
            return _ask(question, choices(hits))
        if not hits and (close := near(active, appliance, _asset_label)):
            return _ask(
                "No appliance has all of these words. Is it one of these?",
                choices(close),
            )
        known = [
            name
            for asset in home.assets.values()
            for name in (asset["name"], _asset_label(asset))
        ]
        if hits and names_another(
            appliance, [hits[0]["name"], _asset_label(hits[0])], known
        ):
            return _ask(
                "The appliance with this name is in the archive. Is it this one?",
                choices(hits),
            )
    if not hits:
        return _wrong(missing)
    return hits[0]


def _schedule(
    home: Home,
    due: str | None,
    every: int | None,
    unit: str | None,
    due_time: time | None,
) -> Record | str:
    """The schedule fields of a new task, or what is wrong with the input."""
    repeats = every is not None or unit is not None
    if bool(due) == repeats:
        return (
            "Give due for a task to do 1 time, or every and unit for a task that "
            "repeats. If the user did not say when, ask the user."
        )
    if due:
        try:
            day = date.fromisoformat(due)
        except ValueError:
            return "due must be a date such as 2027-05-31."
        if not 0 <= (day - home.today).days <= MAX_DAYS:
            return (
                f"due must be from today to {MAX_DAYS} days from today. "
                f"Today is {home.today.isoformat()}."
            )
        # A task is overdue from its exact time. The set due time applies here as it
        # does to a repeated task. With no set time, the task keeps the time of now.
        at = due_time or home.now.time()
        moment = datetime.combine(day, at, tzinfo=home.now.tzinfo)
        return {"recurrence_type": REC_ONE_OFF, "due": moment.isoformat()}
    if every is None or unit not in UNITS:
        return f"Give every and unit. unit must be one of {', '.join(UNITS)}."
    stored, factor, days = UNITS[unit]
    if not 1 <= every * days <= MAX_DAYS:
        return "every must be 1 or more, and the interval at most 10 years."
    return {"recurrence_type": REC_FLOATING, "interval": every * factor, "unit": stored}


def create_task(
    home: Home,
    *,
    name: str,
    due: str | None = None,
    every: int | None = None,
    unit: str | None = None,
    note: str | None = None,
    appliance: str | None = None,
    appliance_id: str | None = None,
    create_anyway: bool = False,
    due_time: time | None = None,
) -> Reply:
    """The new task to make, or a question if a similar task exists."""
    if not (name := name.strip()[:MAX_NAME]):
        return _wrong("name must not be empty.")
    schedule = _schedule(home, due, every, unit, due_time)
    if isinstance(schedule, str):
        return _wrong(schedule)
    owner = _find_appliance(home, appliance, appliance_id)
    if isinstance(owner, Reply):
        return owner

    def same(task: Record) -> bool:
        """Whether *task* can be the new one. 2 appliances can have equal tasks."""
        other = home.appliance(task)
        apart = owner and other and owner["id"] != other["id"]
        return not apart and not _finished(task) and similar(name, task["name"])

    if not create_anyway and (found := [t for t in home.tasks.values() if same(t)]):
        found.sort(key=lambda task: (-_shared(name, task["name"]), task["name"]))
        rows = [
            home.row(task) | ({} if _enabled(task) else {"disabled": True})
            for task in found
        ]
        return _ask("A similar task exists. Must I add a new task?", rows)
    data: Record = {"name": name, **schedule}
    if note := _note(note):
        data["notes"] = note
    if owner and owner.get("device_id"):
        data["device_id"] = owner["device_id"]
    return Reply({"done": True}, write=data)


# ── Documents ────────────────────────────────────────────────────────────────

#: The most links in 1 reply.
MAX_LINKS = 5

#: The reply of the 2 document tools while the option is off.
OFF = Reply(
    {
        "error": "AI agents cannot read documents in this home. An admin can change "
        "this in the Home Keeper panel: Settings, General, AI document access. The "
        "panel shows this switch after the upload of a PDF file."
    },
    error=True,
)


@dataclass(frozen=True, slots=True)
class Document:
    """A document of an appliance, or the file of one of its parts."""

    id: str
    name: str
    part: bool = False
    url: str | None = None
    """The address of a link. None for a file."""
    filename: str = ""
    content_type: str = ""
    size: int = 0


def find_documents(
    home: Home, appliance: str | None, appliance_id: str | None
) -> tuple[Record, list[Document]] | Reply:
    """The appliance and its documents, or a question."""
    missing = "No appliance fits. Use the words of the user for the appliance."
    asset = _find_appliance(
        home,
        appliance,
        appliance_id,
        question="Which appliance do you mean?",
        missing=missing,
    )
    if asset is None:
        return _wrong(missing)
    if isinstance(asset, Reply):
        return asset
    found = [
        Document(
            id=item["id"],
            name=item["name"],
            url=item.get("url") if item["kind"] == "link" else None,
            filename=item.get("filename") or "",
            content_type=item.get("content_type") or "",
            size=item.get("size") or 0,
        )
        for item in asset.get("documents") or []
    ]
    found += [
        Document(
            id=part["id"],
            name=f"{part['name']} ({part['file_name']})",
            part=True,
            filename=part["file_name"],
            content_type=part.get("file_content_type") or "",
            size=part.get("file_size") or 0,
        )
        for part in asset.get("parts") or []
        if part.get("file_name")
    ]
    if not found:
        return Reply({"appliance": asset["name"], "documents": []})
    return asset, found


def choose_links(
    documents: Sequence[Document], words_of_document: str | None
) -> tuple[list[Document], list[str]]:
    """The documents to give a link for, and the names of the others."""
    chosen = [
        item
        for item in documents
        if not words_of_document
        or has_all(words_of_document, f"{item.name} {item.filename}")
    ][:MAX_LINKS]
    return chosen, [item.name for item in documents if item not in chosen][:MAX_ROWS]


def not_read(reasons: Iterable[tuple[str, str]]) -> list[Record]:
    """The names of the documents with no text, for each reason 1 row."""
    rows: dict[str, list[str]] = {}
    for name, reason in reasons:
        rows.setdefault(reason, []).append(name)
    return [
        {"reason": reason, "documents": names[:MAX_ROWS]}
        for reason, names in rows.items()
    ]
