"""The rules of the AI agent tools: find, read, complete and create."""

from __future__ import annotations

from datetime import UTC, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from custom_components.home_keeper import agent_tools as tools
from custom_components.home_keeper import (
    api_surface,
    assets,
    models,
    recurrence,
    steps,
)

NOW = datetime(2026, 12, 31, 12, 0, tzinfo=UTC)


def _ago(days: float) -> str:
    return (NOW - timedelta(days=days)).isoformat()


def _task(name: str, *, last: float | None = 30, **data: Any) -> dict[str, Any]:
    """A monthly task that was done *last* days ago."""
    data = {"interval": 1, "unit": "months", **data}
    if last is not None:
        data["last_completed"] = _ago(last)
    return models.build_task({"name": name, **data}, now=NOW)


def _once(name: str, days: float, **data: Any) -> dict[str, Any]:
    return models.build_task({"name": name, "due": _ago(-days), **data}, now=NOW)


def _asset(name: str, **data: Any) -> dict[str, Any]:
    asset = assets.build_asset({"name": name, "kind": "virtual", **data}, now=NOW)
    asset["device_id"] = f"device-{name}"
    return asset


def _home(*records: dict[str, Any], now: datetime = NOW) -> tools.Home:
    """A home with *records*: an appliance has parts, a task has none."""
    return tools.Home(
        tasks={r["id"]: r for r in records if "parts" not in r},
        assets={r["id"]: r for r in records if "parts" in r},
        now=now,
        areas={"attic": "Attic"},
    )


def _tasks(reply: tools.Reply, key: str = "tasks") -> list[str]:
    return [row["task"] for row in reply.data[key]]


# ── Names ────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("search", "name", "fits"),
    [
        ("furnace filter", "Replace furnace filter", True),
        ("FILTER furnace", "Replace furnace-filter!", True),
        ("air filter", "Replace water filter", False),
        ("dryer filter", "Replace water filter", False),
        ("filter", "Filters", False),
        ("nettoyer evier", "Nettoyer l'évier", True),
        ("ölfilter", "Olfilter wechseln", True),
        ("straße", "STRASSE fegen", True),
        ("滤芯", "更换空调滤芯", True),
        ("滤网", "更换空调滤芯", False),
        ("フィルター", "エアコンのフィルター掃除", True),
        ("กรอง", "เปลี่ยนไส้กรองน้ำ", True),
        ("фильтр", "Заменить фильтр", True),
        ("फ़िल्टर", "फ़िल्टर बदलें", True),
        ("מסנן", "תנקה מְסַנֵּן", True),
        ("الفلتر", "تنظيف الفِلْتَر", True),
        ("ضبط الانذار", "أعد ضبط الإنذار", True),
        ("", "Replace water filter", False),
        ("?!", "Replace water filter", False),
    ],
)
def test_a_search_needs_each_word(search: str, name: str, fits: bool) -> None:
    assert tools.has_all(search, name) is fits


@pytest.mark.parametrize(
    ("search", "name"),
    [
        ("ガス点検", "カス点検"),
        ("はし", "ばし"),
        ("मल साफ", "मूल साफ"),
        ("ไม", "ไม้"),
    ],
)
def test_a_mark_makes_a_different_word(search: str, name: str) -> None:
    assert not tools.is_name(search, name)
    assert tools.is_name(search, search)
    assert not tools.has_all(name, search)


def test_an_emoji_is_no_word() -> None:
    assert tools.is_name("clean filter", "Clean filter ⚙️")


def test_a_mark_is_a_part_of_its_word() -> None:
    assert tools.words("फ़िल्टर बदलें") == tools.words("फ़िल्टर") + tools.words("बदलें")
    assert len(tools.words("फ़िल्टर")) == 1


@pytest.mark.parametrize(
    ("one", "other", "same"),
    [
        ("Clean gutters", "clean the gutters", True),
        ("Clean the gutters", "Clean gutters", True),
        ("Change water filter", "Replace water filter", True),
        ("Filter", "Replace water filter", True),
        ("更换滤芯", "更换空调滤芯", True),
        ("清洁窗户", "更换空调滤芯", False),
        ("Clean dryer", "Clean dishwasher", False),
        ("Mow lawn", "Clean gutters", False),
        ("!", "?", False),
    ],
)
def test_similar_names(one: str, other: str, same: bool) -> None:
    assert tools.similar(one, other) is same


def test_near_gives_the_best_name_first() -> None:
    records = [
        {"name": "Mow lawn"},
        {"name": "Wash filter"},
        {"name": "Clean water filters"},
        {"name": "Air filter"},
    ]
    found = tools.near(records, "water filter", lambda r: r["name"])
    assert [r["name"] for r in found] == [
        "Clean water filters",
        "Air filter",
        "Wash filter",
    ]


@pytest.mark.parametrize(
    ("search", "name", "close"),
    [
        ("Filter", "Luftfilter wechseln", True),
        ("gutters", "Clean gutter", True),
        ("the cat", "Update catalog", False),
        ("滤", "更换滤芯", True),
    ],
)
def test_near_looks_inside_a_long_word(search: str, name: str, close: bool) -> None:
    assert bool(tools.near([{"name": name}], search, lambda r: r["name"])) is close


# ── Reads ────────────────────────────────────────────────────────────────────


def test_a_task_row_has_computed_days() -> None:
    furnace = _asset("Furnace")
    task = _task(
        "Replace filter",
        last=40,
        unit="weeks",
        interval=3,
        device_id=furnace["device_id"],
        area_id="attic",
    )
    reply = tools.find_tasks(_home(furnace, task), search="furnace")
    assert reply == tools.Reply(
        {
            "today": "2026-12-31",
            "total": 1,
            "tasks": [
                {
                    "task": "Replace filter",
                    "appliance": "Furnace",
                    "area": "Attic",
                    "due": "2026-12-12",
                    "due_in_days": -19,
                    "overdue": True,
                    "last_done": "2026-11-21",
                    "last_done_days_ago": 40,
                    "every": "3 weeks",
                }
            ],
        }
    )


def test_a_task_with_no_data_gives_short_rows() -> None:
    use = _task("Use pan", last=None)
    use.update(next_due=None, recurrence_type="use")
    assert _home(use).row(use) == {"task": "Use pan", "due": None, "last_done": None}
    once = _once("Paint", 2)
    assert _home(once).row(once)["due_in_days"] == 2
    assert "every" not in _home(once).row(once)
    month = _task("Wash")
    assert _home(month).row(month)["every"] == "1 month"


@pytest.mark.parametrize(
    ("zone", "due", "last"),
    [
        ("UTC", "2026-12-31", "2026-12-30"),
        ("Pacific/Auckland", "2026-12-31", "2026-12-31"),
        ("America/Los_Angeles", "2026-12-30", "2026-12-30"),
    ],
)
def test_the_days_are_local(zone: str, due: str, last: str) -> None:
    now = datetime(2026, 12, 31, 9, tzinfo=UTC).astimezone(ZoneInfo(zone))
    task = _once("Paint", 0)
    task["next_due"] = "2026-12-31T05:00:00+00:00"
    task["last_completed"] = "2026-12-30T20:00:00+00:00"
    row = _home(task, now=now).row(task)
    assert (row["due"], row["last_done"]) == (due, last)
    assert row["due_in_days"] == (0 if due == str(now.date()) else -1)


def test_find_tasks_sorts_limits_and_leaves_disabled_out() -> None:
    off = _task("Off")
    off["enabled"] = False
    dormant = _once("No date", 1)
    dormant["next_due"] = None
    home = _home(off, dormant, _once("B", 1), _once("A", 1), _once("Late", -3))
    reply = tools.find_tasks(home)
    assert _tasks(reply) == ["Late", "A", "B", "No date"]
    assert "similar_names" not in reply.data
    assert _tasks(tools.find_tasks(home, due_within_days=1)) == ["Late", "A", "B"]
    assert _tasks(tools.find_tasks(home, due_within_days=0)) == ["Late"]


def test_an_empty_answer_names_similar_tasks() -> None:
    home = _home(_task("Clean gutter"), _task("Mow lawn"))
    reply = tools.find_tasks(home, search="gutters")
    assert reply.data == {
        "today": "2026-12-31",
        "total": 0,
        "tasks": [],
        "similar_names": ["Clean gutter"],
    }
    assert "similar_names" not in tools.find_tasks(home, search="boiler").data
    # The task fits and is not due soon, so it is not a wrong name.
    later = tools.find_tasks(
        _home(_once("Paint", 90)), search="paint", due_within_days=1
    )
    assert later.data == {"today": "2026-12-31", "total": 0, "tasks": []}


def test_a_large_home_gives_a_small_reply() -> None:
    home = _home(*(_once(f"Check detector {i}", i) for i in range(300)))
    reply = tools.find_tasks(home)
    assert reply.data["total"] == 300
    assert len(reply.data["tasks"]) == tools.MAX_ROWS == 20
    asked = tools.complete_task(home, task="detector")
    assert asked.data["total"] == 300
    assert len(asked.data["choices"]) == tools.MAX_CHOICES == 5
    near = tools.find_tasks(home, search="detectors")
    assert len(near.data["similar_names"]) == 5


def test_history_is_the_newest_first_and_has_deleted_tasks() -> None:
    fridge = _asset("Fridge")
    task = _task("Replace filter", device_id=fridge["device_id"])
    task["completions"] = [
        {"ts": _ago(60), "note": "x" * 600, "cost": 12, "who": "person.a"},
        {"ts": _ago(30)},
        {"ts": "bad"},
    ]
    fridge["task_history"] = [
        {"task_id": "old", "task_name": "Old coil", "completions": [{"ts": _ago(2)}]}
    ]
    home = _home(fridge, task, _task("Mow lawn"))
    reply = tools.get_history(home, search="fridge", limit=5)
    assert reply.data == {
        "today": "2026-12-31",
        "total": 3,
        "history": [
            {
                "date": "2026-12-29",
                "days_ago": 2,
                "task": "Old coil",
                "appliance": "Fridge",
            },
            {
                "date": "2026-12-01",
                "days_ago": 30,
                "task": "Replace filter",
                "appliance": "Fridge",
            },
            {
                "date": "2026-11-01",
                "days_ago": 60,
                "task": "Replace filter",
                "appliance": "Fridge",
                "note": "x" * 500,
            },
        ],
    }
    short = tools.get_history(home, search="fridge", limit=1)
    assert (short.data["total"], len(short.data["history"])) == (3, 1)


def test_history_with_no_record() -> None:
    home = _home(_task("Clean gutter"), _task("New task", last=None))
    assert tools.get_history(home, search="boiler", limit=5).data == {
        "today": "2026-12-31",
        "total": 0,
        "history": [],
    }
    close = tools.get_history(home, search="gutters", limit=5)
    assert close.data["similar_names"] == ["Clean gutter"]
    # The name fits, so there is no wrong name to correct.
    assert "similar_names" not in tools.get_history(home, search="new", limit=5).data


def _full_asset() -> dict[str, Any]:
    """An appliance with a value in each field that must stay in the home."""
    asset = _asset(
        "Dishwasher",
        manufacturer="Bosch",
        model="SMS6",
        serial_number="SECRET-serial",
        cost=999.5,
        notes="Filter is at the bottom.",
        metadata=[
            {"type": "text", "label": "Serial", "value": "SECRET-text"},
            {"type": "link", "label": "Shop", "value": "https://SECRET.example"},
            {"type": "date", "label": "Warranty until", "value": "2028-05-01"},
        ],
        documents=[
            {"kind": "link", "name": "Manual", "url": "https://SECRET.example/a"}
        ],
        parts=[
            {
                "name": "Filter",
                "type": "consumable",
                "part_number": "F-1",
                "cost": 777,
                "url": "https://SECRET.example/b",
                "stock": 1,
                "reorder_at": 1,
                "stock_unit": "boxes",
            },
            {"name": "Seal", "type": "consumable"},
        ],
    )
    asset["parts"][0]["last_replaced"] = "2026-06-01"
    return asset


def test_1_appliance_gives_its_parts_dates_and_note() -> None:
    asset = _full_asset()
    late = _once("Clean it", -2, device_id=asset["device_id"])
    today = _once("Wipe it", 0, device_id=asset["device_id"])
    home = _home(asset, late, today, _asset("Fridge"), _once("Mow lawn", -2))
    filter_row = {
        "part": "Filter",
        "part_number": "F-1",
        "last_replaced": "2026-06-01",
        "stock": 1,
        "unit": "boxes",
        "reorder_at": 1,
        "low": True,
    }
    reply = tools.find_appliances(home, search="bosch")
    assert reply.data == {
        "today": "2026-12-31",
        "total": 1,
        "appliances": [
            {
                "appliance": "Dishwasher",
                "brand": "Bosch",
                "model": "SMS6",
                "task_count": 2,
                "overdue_count": 2,
                "part_count": 2,
                "parts": [filter_row, {"part": "Seal"}],
                "dates": {"Warranty until": "2028-05-01"},
                "note": "Filter is at the bottom.",
            }
        ],
    }
    assert tools.list_low_stock(home).data == {
        "total": 1,
        "parts": [{**filter_row, "appliance": "Dishwasher"}],
    }
    both = tools.find_appliances(home).data
    assert [row["appliance"] for row in both["appliances"]] == ["Dishwasher", "Fridge"]
    assert both["appliances"][1] == {
        "appliance": "Fridge",
        "task_count": 0,
        "overdue_count": 0,
        "part_count": 0,
    }


def test_an_archived_appliance_stays_out() -> None:
    asset = _full_asset()
    asset["archived_at"] = _ago(1)
    home = _home(asset, _asset("Dishwasher two"))
    assert tools.find_appliances(home).data["total"] == 1
    assert tools.list_low_stock(home).data == {"total": 0, "parts": []}
    miss = tools.find_appliances(home, search="dishwashers").data
    assert miss["similar_names"] == ["Dishwasher two"]
    assert miss["appliances"] == []


def test_low_stock_is_sorted_and_limited() -> None:
    parts = [
        {"name": f"P{i:02}", "type": "consumable", "stock": 0, "reorder_at": 1}
        for i in reversed(range(15))
    ]
    home = _home(_asset("B", parts=parts), _asset("A", parts=parts))
    reply = tools.list_low_stock(home).data
    assert reply["total"] == 30
    assert len(reply["parts"]) == 20
    assert (reply["parts"][0]["appliance"], reply["parts"][0]["part"]) == ("A", "P00")
    assert reply["parts"][15]["appliance"] == "B"


# ── Complete ─────────────────────────────────────────────────────────────────


def test_1_match_is_completed() -> None:
    task = _task("Replace water filter")
    reply = tools.complete_task(_home(task, _task("Mow lawn")), task="water filter")
    assert reply == tools.Reply({"done": True}, write={"task_id": task["id"]})
    noted = tools.complete_task(_home(task), task="water", note="n" * 600)
    assert noted.write == {"task_id": task["id"], "note": "n" * 500}


def test_2_similar_names_give_a_question() -> None:
    first, attic = (
        _task("Replace furnace filter"),
        _task("Replace furnace filter (attic)"),
    )
    home = _home(first, attic)
    # Also for the full name of 1 of them.
    reply = tools.complete_task(home, task="Replace furnace filter")
    assert reply.asked
    assert reply.write is None
    assert not reply.error
    assert reply.data["done"] is False
    assert reply.data["ask_user"] == "Which task is done?"
    assert reply.data["total"] == 2
    assert reply.data["choices"] == [
        {"task_id": first["id"], **home.row(first)},
        {"task_id": attic["id"], **home.row(attic)},
    ]
    chosen = tools.complete_task(home, task_id=attic["id"])
    assert chosen.write == {"task_id": attic["id"]}


@pytest.mark.parametrize("said", ["air filter", "dryer filter", "the water filter"])
def test_a_part_match_is_never_a_guess(said: str) -> None:
    task = _task("Replace water filter")
    reply = tools.complete_task(_home(task), task=said)
    assert reply.asked
    assert reply.write is None
    assert _tasks(reply, "choices") == ["Replace water filter"]
    assert reply.data["ask_user"].startswith("No task has all of these words")


@pytest.mark.parametrize("call", [{"task": "boiler"}, {"task_id": "nope"}, {}])
def test_no_match_changes_nothing(call: dict[str, str]) -> None:
    reply = tools.complete_task(_home(_task("Mow lawn")), **call)
    assert reply == tools.Reply(
        {"done": False, "error": "No open task fits. Nothing changed."}, error=True
    )


def test_a_task_that_is_not_open_is_not_completed() -> None:
    off, dormant = _task("Off task"), _once("Dormant task", 1)
    off["enabled"] = False
    dormant["next_due"] = None
    for task in (off, dormant):
        home = _home(task)
        assert tools.complete_task(home, task_id=task["id"]).error
        assert tools.complete_task(home, task=task["name"]).error


@pytest.mark.parametrize(
    ("minutes", "again"), [(0, True), (9, True), (10, False), (-5, False)]
)
def test_a_second_completion_soon_after_changes_nothing(
    minutes: float, again: bool
) -> None:
    task = _task("Wash", last=None)
    task["last_completed"] = (NOW - timedelta(minutes=minutes)).isoformat()
    task["next_due"] = _ago(-30)
    home = _home(task)
    reply = tools.complete_task(home, task="wash")
    if again:
        assert reply == tools.Reply(
            {"done": True, "already_done": True, **home.row(task)}
        )
    else:
        assert reply.write == {"task_id": task["id"]}


def test_each_use_of_a_use_task_counts() -> None:
    task = _task("Use pan")
    task.update(recurrence_type="use", next_due=None, last_completed=NOW.isoformat())
    assert tools.complete_task(_home(task), task="pan").write == {"task_id": task["id"]}


# ── Create ───────────────────────────────────────────────────────────────────


def test_a_one_off_task_takes_the_time_of_now_or_the_set_time() -> None:
    reply = tools.create_task(
        _home(), name="  Paint fence ", due="2027-01-05", note="2 coats"
    )
    assert reply == tools.Reply(
        {"done": True},
        write={
            "name": "Paint fence",
            "recurrence_type": "one-off",
            "due": "2027-01-05T12:00:00+00:00",
            "notes": "2 coats",
        },
    )
    timed = tools.create_task(
        _home(), name="Paint", due="2026-12-31", due_time=time(18, 30)
    )
    assert timed.write is not None
    assert timed.write["due"] == "2026-12-31T18:30:00+00:00"


@pytest.mark.parametrize(
    ("every", "unit", "interval", "stored"),
    [
        (1, "days", 1, "days"),
        (2, "weeks", 2, "weeks"),
        (3, "months", 3, "months"),
        (2, "years", 24, "months"),
        (10, "years", 120, "months"),
        (3650, "days", 3650, "days"),
    ],
)
def test_an_interval(every: int, unit: str, interval: int, stored: str) -> None:
    reply = tools.create_task(_home(), name="Wash", every=every, unit=unit)
    assert reply.write == {
        "name": "Wash",
        "recurrence_type": "floating",
        "interval": interval,
        "unit": stored,
    }
    # The model accepts it, and it is due now, as in the panel.
    assert models.build_task(reply.write, now=NOW)["next_due"] == NOW.isoformat()


@pytest.mark.parametrize(
    ("call", "text"),
    [
        ({}, "Give due for a task"),
        ({"due": "2027-01-01", "every": 1, "unit": "days"}, "Give due for a task"),
        ({"due": "2027-01-01", "unit": "days"}, "Give due for a task"),
        ({"due": "next week"}, "due must be a date such as"),
        (
            {"due": "2026-12-30"},
            "due must be from today to 3650 days from today. Today is 2026-12-31.",
        ),
        ({"due": "2036-12-29"}, "due must be from today"),
        (
            {"every": 3},
            "Give every and unit. unit must be one of days, weeks, months, years.",
        ),
        ({"unit": "days"}, "Give every and unit."),
        ({"every": 3, "unit": "hours"}, "Give every and unit."),
        ({"every": 0, "unit": "days"}, "every must be 1 or more"),
        ({"every": 11, "unit": "years"}, "every must be 1 or more"),
        ({"every": 3651, "unit": "days"}, "every must be 1 or more"),
        ({"name": "  ", "due": "2027-01-01"}, "name must not be empty."),
    ],
)
def test_a_wrong_call_makes_no_task(call: dict[str, Any], text: str) -> None:
    reply = tools.create_task(_home(), **{"name": "Wash", **call})
    assert reply.error
    assert reply.write is None
    # The agent can correct its call in the same request.
    assert not reply.asked
    assert reply.data["error"].startswith(text)
    assert reply.data["done"] is False


def test_the_last_permitted_due_date() -> None:
    assert tools.create_task(_home(), name="Wash", due="2036-12-28").write is not None


def test_a_similar_task_gives_a_question() -> None:
    off = _task("Clean gutters (back)")
    off["enabled"] = False
    gutters = _task("Clean gutters")
    home = _home(gutters, off, _task("Mow lawn"))
    reply = tools.create_task(home, name="clean the gutters", due="2027-01-05")
    assert reply == tools.Reply(
        {
            "done": False,
            "ask_user": "A similar task exists. Must I add a new task?",
            "total": 2,
            "choices": [home.row(gutters), {**home.row(off), "disabled": True}],
        },
        asked=True,
    )
    forced = tools.create_task(
        home, name="clean the gutters", due="2027-01-05", create_anyway=True
    )
    assert forced.write is not None


def test_a_completed_one_off_task_is_no_duplicate() -> None:
    done, open_one = _once("Paint fence", 1), _once("Paint fence", 1)
    done["next_due"] = None
    call = {"name": "Paint fence", "due": "2027-01-05"}
    assert tools.create_task(_home(done), **call).write is not None
    assert tools.create_task(_home(open_one), **call).asked
    # A dormant sensor task has no date, and it is not over.
    armed = _task("Paint fence")
    armed.update(recurrence_type="triggered", next_due=None)
    assert tools.create_task(_home(armed), **call).asked


def test_the_server_finds_the_appliance() -> None:
    bosch = _asset("Dishwasher", manufacturer="Bosch", model="SMS6")
    small = _asset("Dishwasher small")
    home = _home(bosch, small)
    call: dict[str, Any] = {"name": "Descale", "every": 3, "unit": "months"}
    which = tools.create_task(home, appliance="dishwasher", **call)
    assert which.asked
    assert which.data["ask_user"] == "Which appliance is the task for?"
    assert which.data["choices"] == [
        {
            "appliance_id": bosch["id"],
            "appliance": "Dishwasher",
            "brand": "Bosch",
            "model": "SMS6",
        },
        {"appliance_id": small["id"], "appliance": "Dishwasher small"},
    ]
    close = tools.create_task(home, appliance="bosch oven", **call)
    assert close.asked
    assert [row["appliance"] for row in close.data["choices"]] == ["Dishwasher"]
    assert close.data["ask_user"].startswith("No appliance has all of these words")
    for given in ({"appliance": "bosch"}, {"appliance_id": bosch["id"]}):
        reply = tools.create_task(home, **given, **call)
        assert reply.write is not None
        assert reply.write["device_id"] == bosch["device_id"]
    for wrong in ({"appliance": "boiler"}, {"appliance_id": "nope"}):
        reply = tools.create_task(home, **wrong, **call)
        assert reply.error
        assert reply.data["error"] == (
            "No appliance fits. Nothing changed. You can leave it out."
        )


def test_an_appliance_with_no_device_gives_no_link() -> None:
    asset = _asset("Boiler")
    asset["device_id"] = None
    reply = tools.create_task(
        _home(asset), name="Bleed", appliance="boiler", due="2027-01-05"
    )
    assert reply.write is not None
    assert "device_id" not in reply.write


def test_2_appliances_can_have_equal_tasks() -> None:
    upper, lower = _asset("Upper oven"), _asset("Lower oven")
    task = _task("Clean oven", device_id=upper["device_id"])
    home = _home(upper, lower, task)
    call = {"name": "Clean oven", "due": "2027-01-05"}
    assert tools.create_task(home, appliance="lower", **call).write is not None
    assert tools.create_task(home, appliance="upper", **call).asked
    assert tools.create_task(home, **call).asked
    loose = _home(upper, _task("Clean oven"))
    assert tools.create_task(loose, appliance="upper", **call).asked


# ── The 1 question in each request ───────────────────────────────────────────


_WRITE = tools.Reply({"done": True}, write={"task_id": "1"})


def test_the_gate_forgets_the_oldest_request() -> None:
    gate = tools.Gate()
    for i in range(tools.MAX_REQUESTS + 1):
        gate.close(str(i), tools.WAIT)
    assert gate.decide(str(tools.MAX_REQUESTS), lambda: _WRITE) is tools.WAIT
    assert gate.decide("1", lambda: _WRITE) is tools.WAIT
    assert gate.decide("0", lambda: _WRITE) is _WRITE


def test_a_caller_with_no_context_is_not_held() -> None:
    gate = tools.Gate()
    gate.close(None, tools.WAIT)
    for _ in range(tools.MAX_WRITES + 1):
        assert gate.decide(None, lambda: _WRITE) is _WRITE


def test_the_first_reply_of_the_gate_stays() -> None:
    gate = tools.Gate()
    other = tools.Reply({"done": False})
    gate.close("a", tools.WAIT)
    gate.close("a", other)
    gate.close("b", other)
    assert gate.decide("a", lambda: _WRITE) is tools.WAIT
    assert gate.decide("b", lambda: _WRITE) is other


def test_a_request_has_a_limit_of_writes() -> None:
    """Words in a note can tell an agent to complete each task."""
    gate = tools.Gate()
    nothing = tools.Reply({"done": True, "already_done": True})
    for _ in range(tools.MAX_WRITES):
        assert gate.decide("a", lambda: nothing) is nothing
        assert gate.decide("a", lambda: _WRITE) is _WRITE
    assert gate.decide("a", lambda: _WRITE) is tools.LIMIT
    assert gate.decide("b", lambda: _WRITE) is _WRITE
    assert tools.LIMIT.error
    assert tools.LIMIT.data["done"] is False
    assert tools.LIMIT.data["error"].startswith("Nothing changed. An agent can try 5 ")


def test_the_wait_reply_says_that_nothing_changed() -> None:
    assert tools.WAIT.error
    assert tools.WAIT.write is None
    assert tools.WAIT.data["done"] is False
    assert tools.WAIT.data["error"].startswith("Nothing changed.")


# ── Steps ────────────────────────────────────────────────────────────────────


def _prep(*done: str, name: str = "Winter prep", **data: Any) -> dict[str, Any]:
    """A task with 2 loose steps and a group. *done* names the checked steps."""
    steps = [
        ("Drain the hose", 0),
        ("Kitchen", 0),
        ("Clean hood", 1),
        ("Clean oven", 1),
        ("Close shutters", 0),
    ]
    return _task(
        name,
        steps=[
            {
                "id": f"{name}-{text}",
                "text": text,
                "indent": indent,
                "done": text in done,
            }
            for text, indent in steps
        ],
        **data,
    )


def test_1_task_gives_its_steps_and_a_list_gives_the_counts() -> None:
    task = _prep("Clean hood")
    (row,) = tools.find_tasks(_home(task, _task("Mow")), search="winter").data["tasks"]
    assert (row["steps_checked"], row["steps_total"]) == (1, 4)
    assert row["steps"] == [
        {"step": "Drain the hose", "checked": False},
        {"step": "Clean hood", "group": "Kitchen", "checked": True},
        {"step": "Clean oven", "group": "Kitchen", "checked": False},
        {"step": "Close shutters", "checked": False},
    ]
    rows = tools.find_tasks(_home(task, _task("Mow"))).data["tasks"]
    assert [row.get("steps_total") for row in rows] == [None, 4]
    assert not any("steps" in row for row in rows)
    (plain,) = tools.find_tasks(_home(_task("Mow"))).data["tasks"]
    assert not {"steps", "steps_checked", "steps_total"} & set(plain)


@pytest.mark.parametrize(
    ("said", "text"),
    [
        ("hose", "Drain the hose"),
        ("clean hood", "Clean hood"),
        ("kitchen", "Kitchen"),
        ("hood kitchen", "Clean hood"),
        ("winter shutters", "Close shutters"),
    ],
)
def test_the_words_of_the_user_find_1_step(said: str, text: str) -> None:
    task = _prep()
    reply = tools.check_step(_home(task, _task("Mow lawn")), step=said)
    assert reply.write == {
        "task_id": task["id"],
        "step_id": f"Winter prep-{text}",
        "done": True,
    }
    assert (reply.data["step"], reply.data["checked"]) == (text, True)


def test_the_reply_has_the_counts_after_the_check() -> None:
    task = _prep("Clean hood")
    home = _home(task)
    one = tools.check_step(home, step="oven")
    assert one.data == {
        "done": True,
        "step": "Clean oven",
        "group": "Kitchen",
        "checked": True,
        "steps_checked": 2,
        "steps_total": 4,
    }
    off = tools.check_step(home, step="hood", checked=False)
    assert (off.data["checked"], off.data["steps_checked"]) == (False, 0)
    assert off.write and off.write["done"] is False
    # The rule reads the stored task, and never changes it.
    assert [step["done"] for step in task["steps"]] == [
        False,
        False,
        True,
        False,
        False,
    ]


def test_a_check_that_is_there_changes_nothing() -> None:
    reply = tools.check_step(_home(_prep("Clean hood")), step="hood")
    assert reply.write is None
    assert not reply.error
    assert reply.data["already_done"] is True
    assert reply.data["task"] == "Winter prep"


def test_2_steps_give_a_question() -> None:
    home = _home(_prep(), _prep(name="Spring prep"))
    asked = tools.check_step(home, step="clean", task="winter")
    assert asked.asked
    assert asked.write is None
    assert asked.data["ask_user"] == "Which step is it?"
    assert [row["step"] for row in asked.data["choices"]] == [
        "Clean hood",
        "Clean oven",
    ]
    both = tools.check_step(home, step="hood")
    assert [row["task"] for row in both.data["choices"]] == [
        "Winter prep",
        "Spring prep",
    ]
    choice = both.data["choices"][1]
    done = tools.check_step(home, step_id=choice["step_id"], task_id=choice["task_id"])
    assert done.write == {
        "task_id": choice["task_id"],
        "step_id": choice["step_id"],
        "done": True,
    }


def test_equal_step_ids_in_2_tasks_are_not_mixed() -> None:
    """A copied task can keep the ids of its steps."""
    one, other = _prep(), _prep(name="Spring prep")
    other["steps"] = [dict(step) for step in one["steps"]]
    home = _home(one, other)
    step_id = one["steps"][0]["id"]
    assert tools.check_step(home, step_id=step_id).asked
    reply = tools.check_step(home, step_id=step_id, task_id=other["id"])
    assert reply.write and reply.write["task_id"] == other["id"]


def test_a_near_step_is_a_question() -> None:
    reply = tools.check_step(_home(_prep()), step="clean the hoods")
    assert reply.asked
    assert reply.write is None
    assert reply.data["ask_user"].startswith("No step has all")
    assert reply.data["choices"][0]["step"] == "Clean hood"


@pytest.mark.parametrize(
    "call",
    [
        {"step": "boiler"},
        {"step_id": "nope"},
        {"step": "hood", "task": "boiler"},
        {"step": "hood", "task_id": "nope"},
        {},
    ],
)
def test_no_step_fits(call: dict[str, str]) -> None:
    reply = tools.check_step(_home(_prep()), **call)
    assert reply.error
    assert reply.write is None
    assert reply.data["error"] == "No step fits. Nothing changed."


def test_a_step_of_a_disabled_task_is_not_found() -> None:
    task = _prep()
    task["enabled"] = False
    assert tools.check_step(_home(task), step="hood").error


def test_a_step_of_a_completed_one_off_task_is_history() -> None:
    old = _prep(name="Old prep") | {"recurrence_type": "one-off", "next_due": None}
    assert tools.check_step(_home(old), step="hood").error
    new = _prep()
    reply = tools.check_step(_home(old, new), step="hood")
    assert reply.write and reply.write["task_id"] == new["id"]


def test_words_that_fit_steps_of_2_tasks_give_a_question() -> None:
    care = _task("Dishwasher care", steps=[{"text": "Clean filter"}])
    dryer = _task("Clean dryer filter", steps=[{"text": "Pull out"}])
    full = tools.check_step(_home(care, dryer), step="filter clean")
    assert full.write and full.write["task_id"] == care["id"]
    pump = _task("Pool pump", steps=[{"text": "Clean"}])
    fish = _task("Aquarium", steps=[{"text": "Clean pool pump"}])
    reply = tools.check_step(_home(pump, fish), step="clean pump")
    assert reply.write is None
    assert [row["task"] for row in reply.data["choices"]] == ["Aquarium", "Pool pump"]


def test_a_completion_names_the_open_steps_and_does_not_ask() -> None:
    """Nobody can answer a question of an automation, so Done is Done."""
    reply = tools.complete_task(_home(_prep("Clean hood")), task="winter prep")
    assert reply.write
    assert not reply.asked
    assert reply.data == {
        "done": True,
        "steps_total": 4,
        "steps_open": 3,
        "open_steps": [
            {"step": "Drain the hose"},
            {"step": "Clean oven", "group": "Kitchen"},
            {"step": "Close shutters"},
        ],
    }
    full = _prep("Drain the hose", "Clean hood", "Clean oven", "Close shutters")
    all_done = tools.complete_task(_home(full), task="winter prep").data
    assert all_done == {"done": True, "steps_total": 4, "steps_open": 0}


def test_a_long_list_of_open_steps_is_limited() -> None:
    task = _task("Prep", steps=[{"text": f"Step {n}"} for n in range(30)])
    reply = tools.complete_task(_home(task), task="prep")
    assert len(reply.data["open_steps"]) == tools.MAX_ROWS
    assert (reply.data["steps_total"], reply.data["steps_open"]) == (30, 30)


def test_a_second_done_names_the_steps_from_the_log() -> None:
    """The first Done cleared the steps, and its reply can be lost."""
    task = _prep("Clean hood")
    task["completions"] = []
    first = tools.complete_task(_home(task), task="winter").data
    recurrence.apply_completion(task, NOW, now=NOW)
    steps.clear_for_next_time(task, NOW.isoformat(), before={})
    assert not any(step["done"] for step in task["steps"])
    again = tools.complete_task(_home(task), task="winter").data
    assert again["already_done"] is True
    assert again["open_steps"] == first["open_steps"]
    assert (again["steps_open"], again["steps_total"]) == (3, 4)


def test_a_second_done_of_a_one_off_task_is_the_same_one() -> None:
    """It is not open any more, and a similar task must not take its place."""
    done = _once("Clean roof gutter", 1)
    done |= {"next_due": None, "last_completed": _ago(0.001)}
    other = _once("Clean gutter guard", 5)
    home = _home(done, other)
    for call in ({"task": "roof gutter"}, {"task_id": done["id"]}):
        reply = tools.complete_task(home, **call)
        assert reply.write is None
        assert reply.data["already_done"] is True
        assert reply.data["task"] == "Clean roof gutter"
    # The full name of the completed task is this task, also beside an open one.
    guard = _once("Clean roof gutter guard", 5)
    beside = _home(done, guard)
    again = tools.complete_task(beside, task="Clean roof gutter")
    assert (again.write, again.data["already_done"]) == (None, True)
    twin = _once("Clean roof gutter", 5)
    reply = tools.complete_task(_home(done, twin, guard), task="Clean roof gutter")
    assert [row["task_id"] for row in reply.data["choices"]] == [done["id"], twin["id"]]
    by_id = tools.complete_task(_home(done, twin), task_id=twin["id"])
    assert by_id.write == {"task_id": twin["id"]}
    # Else an open task that fits comes first, and an old completion is history.
    assert tools.complete_task(home, task="clean gutter").write
    old = done | {"last_completed": _ago(1)}
    assert tools.complete_task(_home(old, other), task="roof gutter").asked
    off = done | {"enabled": False}
    assert tools.complete_task(_home(off), task="roof gutter").error


@pytest.mark.parametrize("closed", ["done", "disabled"])
def test_the_full_name_of_a_closed_task_is_not_a_longer_open_name(closed: str) -> None:
    gutters = _once("Clean gutters", -2, device_id="device-House")
    gutters |= (
        {"next_due": None, "last_completed": _ago(2)}
        if closed == "done"
        else {"enabled": False}
    )
    shed = _once("Clean gutters on the shed", 1)
    home = _home(_asset("House"), gutters, shed)
    for said in ("clean gutters", "gutters clean"):
        reply = tools.complete_task(home, task=said)
        assert reply.asked and reply.write is None
        assert [row["task_id"] for row in reply.data["choices"]] == [shed["id"]]
        assert reply.data["ask_user"].startswith("The task with this name is not open.")
    # These words are not the full name, and the answer to the question is an id.
    assert tools.complete_task(home, task="gutters").write == {"task_id": shed["id"]}
    for call in ({"task_id": shed["id"]}, {"task": "clean gutters on the shed"}):
        assert tools.complete_task(home, **call).write == {"task_id": shed["id"]}


def test_a_longer_name_that_was_just_done_does_not_answer() -> None:
    off = _once("Winterize", 1) | {"enabled": False}
    boat = _once("Winterize boat", -2)
    boat |= {"next_due": None, "last_completed": _ago(0.001)}
    reply = tools.complete_task(_home(off, boat), task="winterize")
    assert reply.error and reply.write is None
    assert "already_done" not in reply.data
    assert tools.complete_task(_home(off, boat), task="boat").data["already_done"]


def test_a_step_of_a_task_with_a_longer_name_is_a_question() -> None:
    plain = _once("Winterize", 1, steps=[{"text": "Cover grill"}])
    boat = _once("Winterize boat", 1, steps=[{"text": "Drain hose"}])
    home = _home(plain, boat)
    reply = tools.check_step(home, task="winterize", step="drain hose")
    assert reply.asked and reply.write is None
    assert [row["task_id"] for row in reply.data["choices"]] == [boat["id"]]
    # With no task, the words for the step can be the name of a task too.
    empty = _once("Winterize", 1)
    assert tools.check_step(_home(empty, boat), step="winterize").asked
    pump = _once("Garden", 1, steps=[{"text": "Winterize pump"}])
    assert tools.check_step(_home(empty, pump), step="winterize").asked
    assert tools.check_step(_home(empty, pump), step="winterize", task="garden").write
    for call in (
        {"task": "winterize boat", "step": "drain hose"},
        {"task": "boat", "step": "hose"},
        {"step": "drain hose"},
        {"task_id": boat["id"], "step": "hose"},
    ):
        reply = tools.check_step(home, **call)
        assert reply.write and reply.write["task_id"] == boat["id"]


def test_the_name_of_an_archived_appliance_is_not_a_longer_active_name() -> None:
    old = _asset("Dishwasher", manufacturer="Bosch") | {"archived_at": _ago(5)}
    cabin = _asset("Dishwasher cabin", manufacturer="Bosch")
    home = _home(old, cabin)
    for said in ("dishwasher", "bosch dishwasher"):
        reply = tools.create_task(home, name="Salt", due="2027-02-01", appliance=said)
        assert reply.asked and reply.write is None
        assert [r["appliance_id"] for r in reply.data["choices"]] == [cabin["id"]]
    for call in (
        {"appliance": "cabin"},
        {"appliance": "dishwasher cabin"},
        {"appliance": "dishwasher cabin bosch"},
        {"appliance_id": cabin["id"]},
    ):
        assert tools.create_task(home, name="Salt", due="2027-02-01", **call).write


def test_a_name_with_no_word_names_nothing() -> None:
    assert not tools.names_another("", ["Oven"], ["⚙️"])
    assert tools.names_another("oven", ["Oven door"], ["Oven", "Oven door"])
    assert not tools.names_another("oven", ["Oven door"], ["Oven door"])


def test_the_appliance_is_a_part_of_the_full_name() -> None:
    off = _once("Clean filter", 1, device_id="device-Dryer") | {"enabled": False}
    lint = _once("Clean lint filter", 1, device_id="device-Dryer")
    home = _home(_asset("Dryer"), off, lint)
    assert tools.complete_task(home, task="clean dryer filter").asked


@pytest.mark.parametrize("call", [{"step": "hose"}, {"step": "drain hose"}])
def test_a_step_of_a_closed_task_is_not_a_longer_open_one(call: dict[str, str]) -> None:
    old = _once("Prep", -2, steps=[{"text": "Drain hose"}])
    old |= {"next_due": None, "last_completed": _ago(200)}
    new = _once("Prep for spring", 1, steps=[{"text": "Drain hose of the pump"}])
    home = _home(old, new)
    full = call["step"] == "drain hose"
    assert tools.check_step(home, **call).asked is full
    assert tools.check_step(home, step="hose", task="prep").asked
    (step,) = new["steps"]
    for known in (
        {"step": "hose", "task": "prep for spring"},
        {"step": "drain hose", "task_id": new["id"]},
        {"step_id": step["id"]},
        {"step": "drain hose of the pump"},
    ):
        reply = tools.check_step(home, **known)
        assert reply.write and reply.write["task_id"] == new["id"]


def test_a_completed_task_does_not_answer_for_another_one() -> None:
    done = _once("Clean oven", 1)
    done |= {"next_due": None, "last_completed": _ago(0.001)}
    other = _once("Mow lawn", 1)
    home = _home(done, other)
    for call in ({"task": "mow lawn"}, {"task_id": other["id"]}, {"task": "lawn"}):
        assert tools.complete_task(home, **call).write == {"task_id": other["id"]}
    for call in ({"task": "piano"}, {"task_id": "gone"}):
        reply = tools.complete_task(home, **call)
        assert reply.error
        assert "already_done" not in reply.data


def test_the_same_job_of_last_year_gives_no_question() -> None:
    steps = [{"text": "Drain hose"}]
    old = _once("Winter prep", -2, steps=steps)
    old |= {"next_due": None, "last_completed": _ago(365)}
    new = _once("Winter prep", 1, steps=steps)
    home = _home(old, new)
    for call in (
        {"step": "drain hose"},
        {"step": "drain hose", "task": "winter prep"},
        {"step": "hose", "task": "winter prep"},
    ):
        reply = tools.check_step(home, **call)
        assert reply.write and reply.write["task_id"] == new["id"]
    done = tools.complete_task(home, task="winter prep")
    assert done.write == {"task_id": new["id"]}


@pytest.mark.parametrize("kind", ["triggered", "sensor"])
def test_a_task_that_is_due_again_has_new_work(kind: str) -> None:
    task = _task("Empty bin") | {"recurrence_type": kind, "last_completed": _ago(0.005)}
    waits = task | {"next_due": None}
    assert tools.complete_task(_home(waits), task="bin").data["already_done"] is True
    for due in (_ago(0.001), _ago(-1)):
        again = task | {"next_due": due}
        assert tools.complete_task(_home(again), task="bin").write


def test_a_task_that_the_user_moved_to_today_has_new_work() -> None:
    task = _task("Mow lawn") | {"last_completed": _ago(0.005)}
    later = task | {"next_due": _ago(-30)}
    assert tools.complete_task(_home(later), task="lawn").data["already_done"] is True
    today = task | {"next_due": _ago(0.001)}
    assert tools.complete_task(_home(today), task="lawn").write


def test_a_second_done_of_a_triggered_task_is_the_same_one() -> None:
    task = _task("Empty bin", recurrence_type="triggered")
    task |= {"next_due": None, "last_completed": _ago(0.001)}
    assert tools.complete_task(_home(task), task="bin").data["already_done"] is True


@pytest.mark.parametrize("bad", ["soon", "2026-12-01T00:00:00"])
def test_a_damaged_date_does_not_stop_the_answer(bad: str) -> None:
    asset = _asset("Boiler")
    task = _once("Wipe", 1, device_id=asset["device_id"]) | {"next_due": bad}
    (row,) = tools.find_tasks(_home(asset, task)).data["tasks"]
    assert "overdue" not in row
    (row,) = tools.find_appliances(_home(asset, task)).data["appliances"]
    assert row["overdue_count"] == 0


def test_a_task_is_overdue_from_its_exact_time() -> None:
    early, late = _once("Early", -4 / 24), _once("Late", 4 / 24)
    rows = tools.find_tasks(_home(early, late)).data["tasks"]
    assert [(row["task"], row["due_in_days"], row.get("overdue")) for row in rows] == [
        ("Early", 0, True),
        ("Late", 0, None),
    ]
    asset = _asset("Boiler")
    for task in (early, late):
        task["device_id"] = asset["device_id"]
    (row,) = tools.find_appliances(_home(asset, early, late)).data["appliances"]
    assert (row["task_count"], row["overdue_count"]) == (2, 1)


def test_history_has_the_number_of_checked_steps() -> None:
    task = _task("Prep")
    task["completions"] = [
        {"ts": _ago(5), "steps_checked": ["a", "b"], "steps_total": 3},
        {"ts": _ago(9)},
    ]
    new, old = tools.get_history(_home(task), search="prep", limit=5).data["history"]
    assert (new["steps_checked"], new["steps_total"]) == (2, 3)
    assert "steps_total" not in old


# ── The declared surface ─────────────────────────────────────────────────────


def _keys(value: Any) -> set[str]:
    """Each key in *value*, at each level. ``dates`` has the labels of the user."""
    if isinstance(value, list):
        return set().union(*map(_keys, value))
    if not isinstance(value, dict):
        return set()
    return set(value).union(*(_keys(v) for k, v in value.items() if k != "dates"))


def test_only_declared_keys_go_out_and_no_private_value() -> None:
    """A new field of the store stays out until a developer adds it to the model."""
    asset = _full_asset()
    task = _task("Clean it", device_id=asset["device_id"], area_id="attic")
    task["completions"] = [
        {
            "ts": _ago(30),
            "note": "ok",
            "cost": 555.5,
            "who": "person.SECRET",
            "photo": "/SECRET.png",
        }
    ]
    task["notes"] = "SECRET task note"
    for record in (asset, task):
        record["new_field"] = "SECRET new field"
    off = _task("Clean it too")
    off["enabled"] = False
    home = _home(asset, task, off, _asset("Dishwasher two"))
    create: dict[str, Any] = {"name": "Clean it", "due": "2027-01-05"}
    just = {**task, "last_completed": NOW.isoformat()}
    replies = {
        "find_tasks": [
            tools.find_tasks(home),
            tools.find_tasks(home, search="cleaning"),
            tools.find_tasks(_home(_prep("Clean hood"))),
        ],
        "get_history": [
            tools.get_history(home, search="clean", limit=20),
            tools.get_history(home, search="dishwashers", limit=20),
        ],
        "find_appliances": [
            tools.find_appliances(home),
            tools.find_appliances(home, search="bosch"),
            tools.find_appliances(home, search="dishwashers"),
        ],
        "list_low_stock": [tools.list_low_stock(home)],
        "complete_task": [
            tools.complete_task(home, task="clean them"),
            tools.complete_task(_home(just), task_id=just["id"]),
            tools.complete_task(home, task="boiler"),
            tools.complete_task(_home(_prep()), task="prep"),
        ],
        "check_step": [
            tools.check_step(_home(_prep("Clean hood")), step=said)
            for said in ("clean", "hood", "oven", "boiler")
        ],
        "create_task": [
            tools.create_task(home, **create),
            tools.create_task(home, appliance="dishwasher", **create),
            tools.create_task(home, name="Wash"),
        ],
    }
    declared = {spec.name: set(spec.reply) for spec in api_surface.AGENT_TOOLS}
    # tests/component/test_ai_agent_documents.py checks the 2 document tools.
    documents = {"home_keeper__search_documents", "home_keeper__get_document_link"}
    assert {f"home_keeper__{name}" for name in replies} == set(declared) - documents
    for name, given in replies.items():
        seen = set().union(*(_keys(reply.data) for reply in given))
        assert seen <= declared[f"home_keeper__{name}"], name
        text = repr([reply.data for reply in given])
        for secret in ("SECRET", "999.5", "777", "555.5"):
            assert secret not in text, (name, secret)
    assert "already_done" in replies["complete_task"][1].data


# ── Documents ────────────────────────────────────────────────────────────────


def _with_documents(count: int = 1) -> dict[str, Any]:
    files = [
        {
            "id": f"d{n}",
            "kind": "file",
            "name": f"Manual {n}",
            "filename": f"m{n}.pdf",
            "content_type": "application/pdf",
            "size": 10 + n,
        }
        for n in range(count)
    ]
    web = {"id": "w", "kind": "link", "name": "Web", "url": "https://example.com/m"}
    part = {
        "id": "p1",
        "name": "Filter",
        "file_name": "filter.png",
        "file_content_type": "image/png",
        "file_size": 7,
    }
    parts = [part, {"id": "p2", "name": "Hose", "file_name": None}]
    return {**_asset("Oven"), "documents": [*files, web], "parts": parts}


def test_the_documents_of_an_appliance_and_its_parts() -> None:
    asset = _with_documents()
    expected = [
        tools.Document(
            id="d0",
            name="Manual 0",
            filename="m0.pdf",
            content_type="application/pdf",
            size=10,
        ),
        tools.Document(id="w", name="Web", url="https://example.com/m"),
        tools.Document(
            id="p1",
            name="Filter (filter.png)",
            part=True,
            filename="filter.png",
            content_type="image/png",
            size=7,
        ),
    ]
    home = _home(asset, _asset("Boiler"))
    assert tools.find_documents(home, "oven", None) == (asset, expected)
    assert tools.find_documents(home, None, asset["id"]) == (asset, expected)


def test_a_file_from_an_old_store_has_no_size() -> None:
    old = {"id": "d", "kind": "file", "name": "M", "url": "https://example.com/x"}
    part = {"id": "p", "name": "Filter", "file_name": "f.pdf"}
    oven = {**_asset("Oven"), "documents": [old], "parts": [part]}
    found = tools.find_documents(_home(oven), "oven", None)
    assert isinstance(found, tuple)
    assert found[1] == [
        tools.Document(id="d", name="M"),
        tools.Document(id="p", name="Filter (f.pdf)", part=True, filename="f.pdf"),
    ]


def test_an_appliance_with_no_document() -> None:
    home = _home(_asset("Oven"))
    assert tools.find_documents(home, "oven", None) == tools.Reply(
        {"appliance": "Oven", "documents": []}
    )


def test_the_document_tools_ask_for_the_appliance() -> None:
    home = _home(_asset("Oven (kitchen)"), _asset("Oven (cabin)"))
    missing = "No appliance fits. Use the words of the user for the appliance."
    for words, appliance_id in ((None, None), ("boiler", None), (None, "gone")):
        reply = tools.find_documents(home, words, appliance_id)
        assert isinstance(reply, tools.Reply)
        assert reply.error
        assert reply.data["error"] == missing
    reply = tools.find_documents(home, "oven", None)
    assert isinstance(reply, tools.Reply)
    assert reply.asked
    assert reply.data["ask_user"] == "Which appliance do you mean?"
    assert len(reply.data["choices"]) == 2


def test_the_links_have_a_limit_and_name_the_others() -> None:
    found = tools.find_documents(_home(_with_documents(30)), "oven", None)
    assert isinstance(found, tuple)
    chosen, others = tools.choose_links(found[1], None)
    assert [item.id for item in chosen] == ["d0", "d1", "d2", "d3", "d4"]
    assert others == [f"Manual {n}" for n in range(5, 25)]
    chosen, others = tools.choose_links(found[1], "manual 7")
    assert [item.id for item in chosen] == ["d7"]
    assert others[:2] == ["Manual 0", "Manual 1"]
    # The name of the file also fits.
    assert [d.id for d in tools.choose_links(found[1], "m9")[0]] == ["d9"]
    assert tools.choose_links(found[1], "receipt")[0] == []


def test_the_documents_with_the_same_reason_share_a_row() -> None:
    assert tools.not_read([("a", "scan"), ("b", "link"), ("c", "scan")]) == [
        {"reason": "scan", "documents": ["a", "c"]},
        {"reason": "link", "documents": ["b"]},
    ]
    (row,) = tools.not_read((str(n), "off") for n in range(30))
    assert row["documents"] == [str(n) for n in range(20)]
    assert tools.not_read([]) == []
