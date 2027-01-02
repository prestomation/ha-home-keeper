"""The rules of the completion action (``completion_actions.py``, #660)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import hk_completion_actions as ca
import hk_transfer as tr
import pytest

TZ = ZoneInfo("America/Los_Angeles")
NOW = datetime(2026, 12, 31, 12, tzinfo=TZ)
HELPER = "input_boolean.filter_dirty"


def _result(run: str, state: str = ca.WAITING, **extra) -> dict:
    base = {"entity_id": HELPER, "state": state, "at": NOW.isoformat()}
    return {**base, "context_id": run, **extra}


def _task(*results: dict | None, entity_id: str | None = HELPER) -> dict:
    return {
        "id": "t1",
        "completion_action": {"entity_id": entity_id} if entity_id else None,
        "completions": [
            {"ts": f"ts{i}"} | ({"action_result": r} if r else {})
            for i, r in enumerate(results)
        ],
    }


def _states(task: dict) -> list[str | None]:
    return [e.get("action_result", {}).get("state") for e in task["completions"]]


# ── The stored value ─────────────────────────────────────────────────────────
@pytest.mark.parametrize(
    "value", [None, {}, "", {"entity_id": None}, {"entity_id": ""}]
)
def test_an_empty_value_means_no_action(value):
    assert ca.normalize(value) is None


@pytest.mark.parametrize("domain", list(ca.SERVICES))
def test_each_domain_is_accepted_and_cleaned(domain):
    assert ca.normalize({"entity_id": f"  {domain}.Reset "}) == {
        "entity_id": f"{domain}.reset"
    }


@pytest.mark.parametrize(
    ("value", "text"),
    [
        ("button.reset", "completion_action must be a map with an entity_id"),
        ([HELPER], "completion_action must be a map with an entity_id"),
        (
            {"entity_id": HELPER, "delay": 1, "also": 2},
            "completion_action has unknown keys: also, delay",
        ),
        ({"entity_id": [HELPER]}, "completion_action.entity_id must be text"),
        *(
            (
                {"entity_id": entity_id},
                "completion_action.entity_id must be 1 entity of these domains: "
                "button, input_button, input_boolean, counter, script",
            )
            for entity_id in ("light.hall", "button", "button.", "button.a.b", "x")
        ),
    ],
)
def test_a_wrong_value_is_refused(value, text):
    with pytest.raises(ValueError) as err:
        ca.normalize(value)
    assert str(err.value) == text


@pytest.mark.parametrize(
    ("action", "entity_id"),
    [
        ({"entity_id": HELPER}, HELPER),
        ({"entity_id": ""}, None),
        ({"entity_id": 5}, None),
        ({}, None),
        (HELPER, None),
        (None, None),
    ],
)
def test_action_entity_reads_only_a_good_value(action, entity_id):
    assert ca.action_entity({"completion_action": action}) == entity_id


def test_action_entity_of_a_task_from_an_old_version():
    assert ca.action_entity({}) is None


# ── Who can change it ────────────────────────────────────────────────────────
@pytest.mark.parametrize(
    ("task", "fields", "changes"),
    [
        (None, {}, False),
        (None, {"completion_action": None}, False),
        (None, {"completion_action": {}}, False),
        (None, {"completion_action": {"entity_id": HELPER}}, True),
        (_task(), {"name": "x"}, False),
        (_task(), {"completion_action": {"entity_id": HELPER}}, False),
        (_task(), {"completion_action": {"entity_id": "script.x"}}, True),
        (_task(), {"completion_action": None}, True),
        (_task(entity_id=None), {"completion_action": None}, False),
        ({}, {"completion_action": None}, False),
        ({"completion_action": {}}, {"completion_action": None}, False),
        (None, {"completion_action": "button.x"}, True),
    ],
)
def test_changes_action(task, fields, changes):
    assert ca.changes_action(task, fields) is changes


# ── What starts a run ────────────────────────────────────────────────────────
@pytest.mark.parametrize(
    ("origin", "starts"),
    [
        (None, True),
        ("anything", True),
        ("home_keeper_sensor_recover", False),
        ("home_keeper_problem_sensor_sync", False),
    ],
)
def test_starts_run(origin, starts):
    assert ca.starts_run(_task(), origin) is starts
    assert ca.starts_run(_task(entity_id=None), origin) is False


def test_a_new_result_waits_for_10_seconds():
    assert ca.new_result(HELPER, "run", now=NOW) == {
        "entity_id": HELPER,
        "state": "waiting",
        "at": (NOW + timedelta(seconds=10)).isoformat(),
        "context_id": "run",
    }


# ── The runs of a task ───────────────────────────────────────────────────────
def test_results_gives_only_the_completions_with_a_result():
    task = _task(None, _result("a"), None, _result("b"))
    task["completions"][2]["action_result"] = "broken"
    assert [(e["ts"], r["context_id"]) for e, r in ca.results(task)] == [
        ("ts1", "a"),
        ("ts3", "b"),
    ]
    assert ca.results({}) == ca.results({"completions": None}) == []


def test_waiting_run_is_the_newest_that_waits():
    later = (NOW + timedelta(seconds=5)).isoformat()
    latest = (NOW + timedelta(seconds=9)).isoformat()
    task = _task(
        _result("new", at=later),
        _result("old"),
        _result("ended", ca.DONE, at=latest),
        _result("bad time", at="x"),
    )
    entry, result = ca.waiting_run(task)
    assert (entry["ts"], result["context_id"]) == ("ts0", "new")
    assert ca.waiting_run(_task(None, _result("a", ca.STARTED))) is None


def test_with_result_changes_1_run_in_a_copy():
    task = _task(_result("a"), None, _result("b"))
    changed = ca.with_result(task, "b", {"state": ca.DONE})
    assert _states(changed) == ["waiting", None, "done"]
    assert changed["completions"][2]["action_result"] == _result("b", ca.DONE)
    assert changed["id"] == "t1"
    assert _states(task) == ["waiting", None, "waiting"]


def test_with_result_can_remove_a_run():
    task = _task(_result("a"), _result("b"))
    assert ca.with_result(task, "a", None)["completions"] == [
        {"ts": "ts0"},
        {"ts": "ts1", "action_result": _result("b")},
    ]
    assert "action_result" in task["completions"][0]


def test_with_result_finds_no_run_after_an_undo():
    assert ca.with_result(_task(None, _result("b")), "a", {}) is None
    assert ca.with_result({}, "a", {}) is None


def test_keep_result():
    entry = {"ts": "t", "note": "new"}
    result = _result("a", ca.DONE)
    assert ca.keep_result(None, entry) == entry
    assert ca.keep_result({"ts": "t"}, entry) == entry
    assert ca.keep_result({"ts": "t", "action_result": result}, entry) == {
        **entry,
        "action_result": result,
    }
    assert "action_result" not in entry


def test_start_run_starts_1_run_and_drops_the_others_that_wait():
    later = NOW + timedelta(seconds=10)
    task = _task(_result("old"), _result("ended", ca.DONE), _result("new"))
    started = ca.start_run(task, "new", now=later)
    assert _states(started) == [None, "done", "started"]
    assert started["completions"][2]["action_result"]["at"] == later.isoformat()
    assert _states(task) == ["waiting", "done", "waiting"]


def test_start_run_drops_a_run_of_an_old_choice():
    task = _task(_result("a"), entity_id="counter.x")
    assert _states(ca.start_run(task, "a", now=NOW)) == [None]
    assert _states(ca.start_run(_task(_result("a"), entity_id=None), "a", now=NOW)) == [
        None
    ]


def test_finished():
    at = NOW.isoformat()
    assert ca.finished(None, now=NOW) == {"state": "done", "at": at}
    assert ca.finished("timeout", now=NOW) == {
        "state": "failed",
        "at": at,
        "error": "timeout",
    }
    assert ca.finished("error", "x" * 300, now=NOW)["message"] == "x" * 255


def test_rename_entity_also_renames_the_results():
    task = _task(
        _result("waits"),
        _result("ended", ca.DONE),
        _result("other", entity_id="counter.x"),
    )
    task["completion_action"]["later_key"] = 1
    ca.rename_entity(task, "input_boolean.new")
    assert task["completion_action"] == {
        "entity_id": "input_boolean.new",
        "later_key": 1,
    }
    assert [r["entity_id"] for _e, r in ca.results(task)] == [
        "input_boolean.new",
        "input_boolean.new",
        "counter.x",
    ]
    # The last result still tells about the choice.
    assert ca.last_ended(task)["context_id"] == "ended"


# ── A stop of Home Assistant ─────────────────────────────────────────────────
@pytest.mark.parametrize(
    ("state", "late", "running", "lost"),
    [
        (ca.WAITING, timedelta(minutes=5), (), False),
        (ca.WAITING, timedelta(minutes=5, seconds=1), (), True),
        (ca.WAITING, timedelta(seconds=-10), (), False),
        (ca.STARTED, timedelta(0), (), True),
        (ca.STARTED, timedelta(days=1), ("run",), False),
        (ca.STARTED, timedelta(0), ("other",), True),
        (ca.DONE, timedelta(days=1), (), False),
        (ca.FAILED, timedelta(days=1), (), False),
    ],
)
def test_lost_runs(state, late, running, lost):
    task = _task(None, _result("run", state))
    assert ca.lost_runs(task, running, now=NOW + late) == (["run"] if lost else [])


@pytest.mark.parametrize("at", ["", None, "no time"])
def test_a_run_with_a_broken_time_is_lost(at):
    assert ca.lost_runs(_task(_result("run", at=at)), (), now=NOW) == ["run"]


def test_without_open_results_keeps_the_last_results():
    entries = _task(
        None,
        _result("a"),
        _result("b", ca.STARTED),
        _result("c", ca.DONE),
        _result("d", ca.FAILED),
    )["completions"]
    entries.append({"ts": "ts5", "note": "n", "action_result": "broken"})
    out = ca.without_open_results(entries)
    assert [e.get("action_result", {}).get("state") for e in out] == [
        None,
        None,
        None,
        "done",
        "failed",
        None,
    ]
    assert out[5] == {"ts": "ts5", "note": "n"}
    assert "action_result" in entries[1]


# ── The check after the call ─────────────────────────────────────────────────
def _read(state: str, **attributes) -> ca.Reading:
    return ca.Reading(state, attributes)


@pytest.mark.parametrize(
    ("entity_id", "before", "after", "error"),
    [
        (HELPER, _read("on"), _read("off"), None),
        (HELPER, _read("off"), _read("off"), None),
        (HELPER, _read("on"), _read("on"), "no_change"),
        (HELPER, _read("on"), None, "no_change"),
        ("button.x", _read("unknown"), _read("2026"), None),
        ("button.x", _read("2026"), _read("2026"), "no_change"),
        ("input_button.x", _read("2026"), _read("2027"), None),
        ("counter.x", _read("5"), _read("0"), None),
        ("counter.x", _read("5"), _read("5"), "no_change"),
        ("counter.x", _read("5"), _read("3", initial=3), None),
        ("counter.x", _read("5"), _read("0", initial=3), "no_change"),
        ("counter.x", _read("5"), _read("2", minimum=2), None),
        ("counter.x", _read("5"), _read("0", minimum=0, maximum=9), None),
        ("counter.x", _read("-5"), _read("-1", maximum=-1), None),
        ("counter.x", _read("5"), _read("3", initial=3, minimum=1, maximum=9), None),
        ("script.x", _read("off"), _read("off", last_triggered=1), None),
        (
            "script.x",
            _read("on", last_triggered=1),
            _read("off", last_triggered=2),
            None,
        ),
        (
            "script.x",
            _read("on", last_triggered=1),
            _read("on", last_triggered=1),
            "not_started",
        ),
        ("script.x", _read("off"), None, "no_change"),
    ],
)
def test_verify(entity_id, before, after, error):
    assert ca.verify(entity_id, before, after) == error


# ── The actions of a script ──────────────────────────────────────────────────
def test_script_calls_finds_the_actions_in_each_kind_of_step():
    sequence = [
        {"action": " Light.Turn_On ", "data": {"action": "not.this"}},
        {"service": "switch.turn_off", "target": {"service": "not.this"}},
        {"if": [{"condition": "state"}], "then": [{"action": "a.then"}]},
        {"choose": [{"conditions": [], "sequence": [{"action": "a.choose"}]}]},
        {"default": ({"action": "a.default"},)},
        {"repeat": {"count": 2, "sequence": [{"action": "a.repeat"}]}},
        {"parallel": [{"sequence": [{"action": "a.parallel"}]}]},
        {"action": "a.disabled", "enabled": False},
        {"action": "a.enabled", "enabled": True},
        {"action": "no_domain"},
        {"action": "a.b.c"},
        {"delay": 5},
        *(
            {key: {"action": "not.this"}}
            for key in ("data_template", "metadata", "variables", "event_data")
        ),
    ]
    calls = ca.script_calls(sequence)
    assert calls.actions == {
        "light.turn_on",
        "switch.turn_off",
        "a.then",
        "a.choose",
        "a.default",
        "a.repeat",
        "a.parallel",
        "a.enabled",
    }
    assert calls.has_template is False


@pytest.mark.parametrize(
    "step",
    [
        {"action": "{{ 'light.' ~ x }}"},
        {"service": "{% if a %}a.b{% endif %}"},
        {"service_template": "{{ x }}"},
        {"action": object()},
    ],
)
def test_script_calls_says_that_a_template_names_an_action(step):
    calls = ca.script_calls([step, {"action": "a.b"}])
    assert calls == ca.ScriptCalls(frozenset({"a.b"}), True)


@pytest.mark.parametrize("sequence", [None, [], "text", 5])
def test_script_calls_of_no_steps(sequence):
    assert ca.script_calls(sequence) == ca.ScriptCalls(frozenset(), False)


# ── The last result ──────────────────────────────────────────────────────────
def test_last_ended_is_the_newest_result_of_the_present_choice():
    def at(minutes: int) -> str:
        return (NOW + timedelta(minutes=minutes)).isoformat()

    missing = _result("new", ca.FAILED, at=at(5), error="missing")
    task = _task(
        missing,
        _result("old", ca.DONE, at=at(1)),
        _result("waits", at=at(9)),
        _result("other", ca.FAILED, at=at(8), error="error", entity_id="counter.x"),
    )
    assert ca.last_ended(task)["error"] == "missing"
    assert ca.unknown_action(ca.last_ended(task)) is None
    missing["state"] = ca.DONE
    del missing["error"]
    assert ca.last_ended(task).get("error") is None
    assert ca.last_ended(_task()) == {}


def test_unknown_action():
    def task(**extra) -> dict:
        return _task(_result("a", ca.FAILED, **extra))

    gone = task(error="unknown_action", message="light.gone")
    assert ca.unknown_action(ca.last_ended(gone)) == "light.gone"
    assert ca.unknown_action(ca.last_ended(task(error="error", message="x"))) is None
    assert ca.unknown_action(ca.last_ended(task(error="unknown_action"))) is None


def test_each_error_code_is_listed_1_time():
    codes = [v for k, v in vars(ca).items() if k.startswith("ERROR_")]
    assert sorted(codes) == sorted(ca.ERRORS)
    assert len(set(codes)) == len(codes)


@pytest.mark.parametrize(
    ("trace", "expected"),
    [
        ({"script_execution": "finished", "trace": {}}, None),
        ({"script_execution": "failed_single", "trace": {}}, None),
        ({}, None),
        ({"script_execution": "cancelled"}, ("stopped", None)),
        ({"script_execution": "aborted"}, ("stopped", None)),
        ({"script_execution": "aborted", "trace": {}}, ("stopped", None)),
        (
            {"script_execution": "aborted", "trace": {"sequence/0": []}},
            ("stopped", None),
        ),
        (
            {"script_execution": "aborted", "trace": {"sequence/0": [3]}},
            ("stopped", None),
        ),
        (
            {"script_execution": "aborted", "trace": {"sequence/0": [{}]}},
            ("stopped", None),
        ),
    ],
)
def test_script_stop(trace, expected):
    assert ca.script_stop(trace) == expected


@pytest.mark.parametrize(
    ("last", "expected"),
    [
        ({"stop": "Pump is off", "error": True}, ("stopped", "Pump is off")),
        ({"stop": "", "error": True}, ("stopped", None)),
        ({"wait": {"completed": False}, "timeout": True}, ("stopped", None)),
        ({"result": False}, None),
        ({"result": True}, ("stopped", None)),
    ],
)
def test_script_stop_reads_the_last_step(last, expected):
    """Only a condition that is not true ends a script on purpose."""
    steps = {
        "sequence/0": [{"result": {"result": not last.get("result", False)}}],
        "sequence/1": [{"result": {"result": True}}, {"result": last}],
    }
    trace = {"script_execution": "aborted", "trace": steps}
    assert ca.script_stop(trace) == expected


def test_script_hash_changes_with_the_script():
    one = ca.script_hash({"a": {"sequence": [1]}, "b": None})
    assert one == ca.script_hash({"b": None, "a": {"sequence": [1]}})
    assert one != ca.script_hash({"a": {"sequence": [2]}, "b": None})
    assert len(one) == 16
    assert ca.script_hash({"a": datetime(2026, 1, 1)}) != one


def test_finished_keeps_the_hash_of_the_script():
    now = datetime(2026, 1, 1, tzinfo=UTC)
    out = ca.finished("unknown_action", "light.gone", "abc", now=now)
    assert out["script_hash"] == "abc"
    assert "script_hash" not in ca.finished("unknown_action", "light.gone", now=now)


def test_is_after():
    at = datetime(2026, 1, 1, 12, tzinfo=UTC)
    assert ca.is_after({"at": at.isoformat()}, at)
    assert ca.is_after({"at": at.isoformat()}, at - timedelta(seconds=1))
    assert not ca.is_after({"at": at.isoformat()}, at + timedelta(seconds=1))
    assert not ca.is_after({}, at)


def test_keep_results_gives_a_replaced_completion_its_result():
    old = {"state": "done", "context_id": "1"}
    before = {"completions": [{"ts": "a", "action_result": old}, {"ts": "b"}]}
    after = {
        "completions": [
            {"ts": "a", "action_result": {"state": "waiting"}},
            {"ts": "b"},
            {"ts": "c", "action_result": {"state": "waiting"}},
        ]
    }
    ca.keep_results(before, after)
    assert after["completions"] == [
        {"ts": "a", "action_result": old},
        {"ts": "b"},
        {"ts": "c", "action_result": {"state": "waiting"}},
    ]
    empty: dict = {}
    ca.keep_results(before, empty)
    assert empty == {}


# ── Import ───────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("stored", [False, True])
def test_an_import_refuses_an_entity_of_home_keeper(stored):
    now = datetime(2026, 1, 1, tzinfo=UTC)
    record = {"name": "Filter", "interval": 1, "unit": "months"}
    tasks = {}
    if stored:
        task = tr.models.build_task(record, now=now)
        tasks = {task["id"]: task}
    record["completion_action"] = {"entity_id": "button.done"}
    plan = tr.plan_import(
        {"home_keeper": {"format": 1}, "tasks": [record]},
        tasks=tasks,
        assets={},
        own_entities={"button.done"},
        now=now,
    )
    (problem,) = plan.problems
    assert problem.path == "tasks[0].completion_action"
    assert problem.severity == "error"
    assert problem.message == (
        "button.done is an entity of Home Keeper. Use another entity."
    )
    assert plan.records == ()


# ── The loop guard and the target ────────────────────────────────────────────
def test_the_chain_forgets_the_oldest_context():
    chain = ca.Chain()
    for number in range(ca.MAX_CONTEXTS + 1):
        chain.add(f"c{number}", None)
    assert len(chain.parents) == ca.MAX_CONTEXTS == 1000
    assert not chain.joins("c0", None)
    assert chain.joins("x", "c1")


def test_the_chain_sees_1_step_only():
    """Home Assistant gives 1 parent, so a step that nobody reported cuts the chain."""
    chain = ca.Chain()
    chain.add("run", None)
    # The first automation has the parent "run" and presses a button. Home Keeper does
    # not see that. The second automation has the first one as its parent.
    assert not chain.joins("second", "first")
    assert chain.joins("first", "run")
    assert chain.joins("second", "first")


@pytest.mark.parametrize(
    ("state", "own", "restored", "may_come_back", "error"),
    [
        (None, False, False, False, "missing"),
        (None, True, True, True, "missing"),
        ("on", False, False, False, None),
        ("on", False, True, False, None),
        ("unknown", False, False, False, None),
        ("on", True, False, False, "own_entity"),
        ("unavailable", True, True, False, "own_entity"),
        ("unavailable", False, False, False, "unavailable"),
        ("unavailable", False, False, True, "unavailable"),
        ("unavailable", False, True, True, "unavailable"),
        ("unavailable", False, True, False, "missing"),
    ],
)
def test_target_error(state, own, restored, may_come_back, error):
    found = ca.target_error(
        state, own=own, restored=restored, may_come_back=may_come_back
    )
    assert found == error


@pytest.mark.parametrize(
    ("at", "delay"),
    [
        (NOW + timedelta(seconds=10), 10),
        (NOW + timedelta(seconds=4), 4),
        (NOW, 0),
        (NOW - timedelta(minutes=4), 0),
        # The clock of the computer went back.
        (NOW + timedelta(hours=1), 10),
        ("no date", 0),
    ],
)
def test_start_delay(at, delay):
    text = at if isinstance(at, str) else at.isoformat()
    assert ca.start_delay({"at": text}, now=NOW) == delay
