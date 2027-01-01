"""The checklist of steps in a task (#658): ``steps.py``, its input rules, the store.

The sequences of Done, Skip, undo and check are in ``test_task_lifecycle_stateful.py``.
"""

from __future__ import annotations

import asyncio
import copy
import sys

import hk_events as events
import hk_models as models
import hk_resolve as resolve
import hk_steps as steps
import pytest
from hk_const import (
    EVENT_TASK_COMPLETED,
    EVENT_TASK_STEP_CHECKED,
    EVENT_TASK_UPDATED,
    MAX_STEP_ID_LEN,
    MAX_STEP_TEXT_LEN,
    MAX_TASK_STEPS,
)
from hypothesis import given
from hypothesis import strategies as st
from test_store_consumable import NOW, _run, _task, store, store_mod  # noqa: F401

TS = NOW.isoformat()
PREP = {
    "name": "Prep",
    "recurrence_type": "floating",
    "interval": 1,
    "unit": "months",
}


def _steps(*done: bool) -> list[dict]:
    return [{"id": f"s{i}", "text": f"Step {i}", "done": d} for i, d in enumerate(done)]


def _done(task: dict) -> list[bool]:
    return [step["done"] for step in task["steps"]]


# ── reading and checking ─────────────────────────────────────────────────────


@pytest.mark.parametrize("raw", [None, "abc", {"id": "s0"}, []])
def test_a_task_with_no_list_has_no_steps(raw):
    assert steps.task_steps({"steps": raw}) == []
    assert steps.step_counts({"steps": raw}) == {"done": 0, "total": 0}


def test_an_entry_that_is_no_step_is_left_out():
    assert steps.task_steps({"steps": ["x", *_steps(True)]}) == _steps(True)


def test_find_step_reads_the_id():
    task = {"steps": _steps(False, True)}
    assert steps.find_step(task, "s1") == task["steps"][1]
    assert steps.find_step(task, "Step 1") is None


def test_check_changes_1_step_and_makes_a_new_list():
    task = {"steps": _steps(False, False, True)}
    stored = task["steps"]
    before = copy.deepcopy(stored)
    assert steps.check(task, "s1", True) is True
    assert _done(task) == [False, True, True]
    assert stored == before


def test_check_sets_a_value_and_never_toggles():
    task = {"steps": _steps(True, False)}
    assert steps.check(task, "s0", True) is False
    assert steps.check(task, "s1", False) is False
    assert _done(task) == [True, False]
    assert steps.check(task, "s0", False) is True
    assert _done(task) == [False, False]


def test_check_refuses_a_step_that_the_task_does_not_have():
    with pytest.raises(KeyError) as err:
        steps.check({"steps": _steps(False)}, "gone", True)
    assert err.value.args == ("gone",)


# ── clear and restore ────────────────────────────────────────────────────────


def test_clear_keeps_the_ids_on_the_entry_of_that_time():
    task = {
        "steps": _steps(True, False, True),
        "completions": [{"ts": "earlier"}, {"ts": TS}],
        "skips": [{"ts": TS}],
    }
    stored = task["steps"]
    steps.clear_for_next_time(task, TS)
    assert _done(task) == [False, False, False]
    assert _done({"steps": stored}) == [True, False, True]
    assert task["completions"] == [
        {"ts": "earlier"},
        {"ts": TS, "steps_checked": ["s0", "s2"], "steps_total": 3},
    ]
    assert task["skips"] == [{"ts": TS}]


def test_clear_writes_a_skip_to_the_skip_log():
    task = {"steps": _steps(True), "completions": [{"ts": TS}], "skips": [{"ts": TS}]}
    steps.clear_for_next_time(task, TS, log="skips")
    assert task["completions"] == [{"ts": TS}]
    assert task["skips"] == [{"ts": TS, "steps_checked": ["s0"], "steps_total": 1}]


def test_clear_of_a_task_with_no_steps_leaves_the_entry_as_it_is():
    task = {"steps": [], "completions": [{"ts": TS}]}
    steps.clear_for_next_time(task, TS)
    assert task == {"steps": [], "completions": [{"ts": TS}]}


def test_clear_with_no_log_only_clears():
    task = {"steps": _steps(True)}
    steps.clear_for_next_time(task, TS)
    assert task == {"steps": _steps(False)}


def test_a_replaced_entry_gives_its_ids_to_the_new_one_1_time():
    task = {"steps": _steps(True, True, False), "completions": [{"ts": TS}]}
    replaced = {"ts": TS, "steps_checked": ["s2", "s0"], "steps_total": 3}
    steps.clear_for_next_time(task, TS, replaced=replaced)
    assert task["completions"][0]["steps_checked"] == ["s2", "s0", "s1"]


def test_restore_checks_the_steps_of_the_entry_and_keeps_later_checks():
    task = {"steps": _steps(False, True, False)}
    steps.restore(task, {"steps_checked": ["s0", "removed"], "steps_total": 3})
    assert _done(task) == [True, True, False]


@pytest.mark.parametrize("entry", [{}, {"steps_checked": []}, {"steps_checked": "s0"}])
def test_restore_with_no_ids_changes_nothing(entry):
    task = {"steps": _steps(False)}
    steps.restore(task, entry)
    assert task == {"steps": _steps(False)}


@pytest.mark.parametrize(
    ("entry", "record"),
    [
        ({}, {}),
        ({"steps_total": 0, "steps_checked": ["a"]}, {}),
        ({"steps_total": True}, {}),
        ({"steps_total": "3"}, {}),
        ({"steps_total": 1}, {"steps_checked": [], "steps_total": 1}),
        (
            {"steps_total": 2, "steps_checked": ["a", 5], "note": "x"},
            {"steps_checked": ["a"], "steps_total": 2},
        ),
    ],
)
def test_the_record_that_an_import_reads(entry, record):
    assert steps.log_record(entry) == record


# ── the input ────────────────────────────────────────────────────────────────


def test_a_new_step_gets_an_id_and_no_check():
    out = models.normalize_steps([{"text": "  Drain \n the  hose "}, {"text": "B"}])
    assert [s["text"] for s in out] == ["Drain the hose", "B"]
    assert [s["done"] for s in out] == [False, False]
    assert all(s["id"] for s in out)
    assert out[0]["id"] != out[1]["id"]


def test_a_service_keeps_the_marker_of_a_text():
    # Only the panel reads a pasted list, so it alone removes bullets and numbers.
    texts = ["- Drain", "- [x] Refill", "1. Test"]
    out = models.normalize_steps([{"text": text} for text in texts])
    assert [(s["text"], s["done"]) for s in out] == [(t, False) for t in texts]


def test_a_step_keeps_the_check_of_its_id():
    out = models.normalize_steps(
        [
            {"id": "s1", "text": "New text"},
            {"id": "s0", "text": "Step 0"},
            {"text": "N"},
        ],
        [*_steps(True, False), "not a step"],
    )
    assert [(s["id"], s["done"]) for s in out[:2]] == [("s1", False), ("s0", True)]
    assert out[2]["done"] is False


def test_a_step_with_no_indent_keeps_the_stored_one_or_gets_0():
    stored = [
        {"id": "a", "text": "A", "done": False},
        {"id": "b", "text": "B", "done": True, "indent": 1},
        {"id": "c", "text": "C", "done": False, "indent": 1},
    ]
    sent = [
        {"id": "a", "text": "A"},
        {"id": "b", "text": "New text"},
        {"id": "c", "text": "C", "indent": 0},
        {"text": "D"},
        {"text": "E", "indent": 1},
    ]
    out = models.normalize_steps(sent, stored)
    assert [s["indent"] for s in out] == [0, 1, 0, 0, 1]
    assert [s["done"] for s in out] == [False, True, False, False, False]


def test_the_first_step_has_no_indent():
    sent = [{"id": "b", "text": "B", "indent": 1}, {"text": "C", "indent": 1}]
    assert [s["indent"] for s in models.normalize_steps(sent)] == [0, 1]
    # An edit that removes the first step makes the next one the first.
    kept = models.normalize_steps(
        [{"id": "b", "text": "B"}],
        [{"id": "a", "text": "A"}, {"id": "b", "text": "B", "indent": 1}],
    )
    assert kept == [{"id": "b", "text": "B", "done": False, "indent": 0}]


def test_the_count_and_the_clear_read_no_indent():
    task = {"steps": _steps(True, True, False), "completions": [{"ts": TS}]}
    task["steps"][1]["indent"] = 1
    assert steps.step_counts(task) == {"done": 2, "total": 3}
    steps.clear_for_next_time(task, TS)
    assert task["steps"][1] == {
        "id": "s1",
        "text": "Step 1",
        "done": False,
        "indent": 1,
    }
    steps.restore(task, task["completions"][0])
    assert _done(task) == [True, True, False]
    assert task["steps"][1]["indent"] == 1


def test_an_import_sets_the_check():
    out = models.normalize_steps(
        [
            {"id": "s0", "text": "A", "done": False},
            {"id": "n", "text": "B", "done": True},
        ],
        _steps(True),
    )
    assert [s["done"] for s in out] == [False, True]


@pytest.mark.parametrize("value", [None, []])
def test_no_steps_is_an_empty_list(value):
    assert models.normalize_steps(value, _steps(True)) == []


@pytest.mark.parametrize("raw_id", [None, "", "  "])
def test_an_empty_id_is_a_new_step(raw_id):
    (step,) = models.normalize_steps([{"id": raw_id, "text": "A"}])
    assert step["id"].strip()


@pytest.mark.parametrize(
    ("value", "message"),
    [
        ("Drain", "steps must be a list"),
        (["Drain"], "steps[0] must be an object"),
        ([{"text": "A"}, {"text": "  "}], "steps[1] needs a text"),
        ([{"text": ""}], "steps[0] needs a text"),
        ([{"id": "a"}], "steps[0] needs a text"),
        ([{"id": 5, "text": "A"}], "steps[0].id must be text"),
        (
            [{"id": "a", "text": "A", "done": 1}],
            "steps[0].done must be true or false",
        ),
        *(
            ([{"text": "A", "indent": indent}], "steps[0].indent must be 0 or 1")
            for indent in (2, -1, True, "1", 1.0)
        ),
        (
            [{"id": "a", "text": "A"}, {"id": "a", "text": "B"}],
            "steps[1] has the id of another step",
        ),
    ],
)
def test_a_bad_step_is_refused(value, message):
    with pytest.raises(models.TaskValidationError) as err:
        models.normalize_steps(value)
    assert str(err.value) == message


def test_the_limits():
    full = [{"text": "x" * MAX_STEP_TEXT_LEN}] * MAX_TASK_STEPS
    assert len(models.normalize_steps(full)) == MAX_TASK_STEPS
    with pytest.raises(models.TaskValidationError) as err:
        models.normalize_steps([*full, {"text": "1 more"}])
    assert str(err.value) == f"a task has at most {MAX_TASK_STEPS} steps"
    for bad, field in (
        ({"text": "x" * (MAX_STEP_TEXT_LEN + 1)}, "steps[0].text"),
        ({"id": "i" * (MAX_STEP_ID_LEN + 1), "text": "A"}, "steps[0].id"),
    ):
        with pytest.raises(models.TaskValidationError) as err:
            models.normalize_steps([bad])
        assert field in str(err.value)
    assert models.normalize_steps([{"id": "i" * MAX_STEP_ID_LEN, "text": "A"}])


@pytest.mark.parametrize("done", [True, False, None])
def test_an_add_or_edit_with_a_check_is_refused(done):
    with pytest.raises(models.TaskValidationError) as err:
        models.refuse_step_checks(
            {"steps": [{"text": "A"}, {"text": "B", "done": done}]}
        )
    assert str(err.value) == (
        "steps cannot set done here; use check_step to check off a step"
    )


@pytest.mark.parametrize("data", [{}, {"steps": None}, {"steps": ["done"]}])
def test_an_edit_with_no_check_passes(data):
    models.refuse_step_checks(data)


def test_an_edit_of_another_field_keeps_the_steps():
    task = models.build_task(PREP, now=NOW)
    assert task["steps"] == []
    task["steps"] = _steps(True, False)
    renamed = models.merge_update(task, {"name": "Winter"}, now=NOW)
    assert renamed["steps"] == _steps(True, False)
    assert models.merge_update(task, {"steps": None}, now=NOW)["steps"] == []


_IDS = st.sampled_from(["s0", "s1", "s2", "s3"])


@pytest.mark.property
@given(
    ops=st.lists(
        st.one_of(
            st.tuples(st.just("check"), _IDS, st.booleans()),
            st.tuples(st.just("edit"), st.lists(_IDS, unique=True), st.integers(0, 2)),
        ),
        max_size=12,
    )
)
def test_an_edit_never_changes_the_check_of_a_step_that_stays(ops):
    task = models.build_task(PREP, now=NOW)
    task["steps"] = _steps(False, False, False, False)
    checks = {s["id"]: False for s in task["steps"]}
    for op, what, value in ops:
        if op == "check":
            if what in checks:
                steps.check(task, what, value)
                checks[what] = value
            continue
        sent = [{"id": i, "text": f"{i} v{value}"} for i in what]
        new = [{"text": f"New {n}"} for n in range(value)]
        task = models.merge_update(task, {"steps": sent + new}, now=NOW)
        ids = [s["id"] for s in task["steps"]]
        assert ids[: len(what)] == what
        assert len(ids) == len(what) + value
        # A step that comes back after a removal has no check.
        checks = {i: checks.get(i, False) for i in ids}
    assert {s["id"]: s["done"] for s in task["steps"]} == checks


# ── the step that a service call names ───────────────────────────────────────


def test_an_id_wins_over_the_text_of_another_step():
    task = {"steps": [{"id": "a", "text": "b"}, {"id": "b", "text": "c"}]}
    assert resolve.resolve_step_id(task, "b") == "b"
    assert resolve.resolve_step_id(task, "c") == "b"


# ── events ───────────────────────────────────────────────────────────────────


def test_the_event_data_of_a_check():
    step = {"id": "s0", "text": "Drain", "done": True}
    counts = {"done": 7, "total": 20}
    assert events.step_checked_extra(step, counts, origin="glue") == {
        "step_id": "s0",
        "step_text": "Drain",
        "done": True,
        "steps_done": 7,
        "steps_total": 20,
        "origin": "glue",
    }


# ── the store ────────────────────────────────────────────────────────────────


@pytest.fixture
def prep(store):  # noqa: F811
    task = _task(store, name="Winter prep")
    task["steps"] = _steps(False, True)
    return task


def test_the_store_saves_1_check_and_fires_1_event(store, prep):  # noqa: F811
    saves = store._store.saves
    out = _run(store.check_step(prep["id"], "s0", True, origin="glue"))
    assert _done(out) == [True, True]
    assert _done(store._tasks[prep["id"]]) == [True, True]
    assert store._store.saves == saves + 1
    # All steps are done, and the task stays open.
    assert store._hass.bus.of(EVENT_TASK_COMPLETED) == []
    assert out["next_due"] == prep["next_due"]

    again = _run(store.check_step(prep["id"], "s0", True))
    assert _done(again) == [True, True]
    assert store._store.saves == saves + 1
    (data,) = store._hass.bus.of(EVENT_TASK_STEP_CHECKED)
    assert data["task_id"] == prep["id"]
    assert data["name"] == "Winter prep"
    assert (data["step_id"], data["step_text"], data["done"]) == ("s0", "Step 0", True)
    assert (data["steps_done"], data["steps_total"]) == (2, 2)
    assert data["origin"] == "glue"


def test_the_store_refuses_a_task_or_a_step_that_is_not_there(store, prep):  # noqa: F811
    with pytest.raises(KeyError):
        _run(store.check_step("gone", "s0", True))
    with pytest.raises(KeyError):
        _run(store.check_step(prep["id"], "gone", True))
    assert store._hass.bus.fired == []


def test_an_edit_of_the_steps_names_them_in_changed_fields(store, prep):  # noqa: F811
    _run(store.update_task(prep["id"], {"steps": [{"id": "s1", "text": "Step 1"}]}))
    (data,) = store._hass.bus.of(EVENT_TASK_UPDATED)
    assert data["changed_fields"] == ["steps"]
    assert store._tasks[prep["id"]]["steps"] == [
        {**_steps(False, True)[1], "indent": 0}
    ]


def test_the_store_refuses_a_check_in_an_add_or_an_edit(store, prep):  # noqa: F811
    refused = sys.modules["hk.models"].TaskValidationError
    checked = [{"id": "s0", "text": "Step 0", "done": True}]
    with pytest.raises(refused):
        _run(store.update_task(prep["id"], {"steps": checked}))
    with pytest.raises(refused):
        _run(store.add_task({**PREP, "steps": checked}))
    assert _done(store._tasks[prep["id"]]) == [False, True]
    assert len(store._tasks) == 1


def test_2_checks_at_the_same_time_both_stay(store, prep):  # noqa: F811
    prep["steps"] = _steps(*[False] * 20)

    async def all_at_once() -> None:
        await asyncio.gather(
            *(store.check_step(prep["id"], f"s{i}", True) for i in range(20))
        )

    _run(all_at_once())
    assert _done(store._tasks[prep["id"]]) == [True] * 20
    counts = [d["steps_done"] for d in store._hass.bus.of(EVENT_TASK_STEP_CHECKED)]
    assert counts == list(range(1, 21))
