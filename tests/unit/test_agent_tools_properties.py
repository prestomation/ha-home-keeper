"""No write of an AI agent tool is a guess, for all names and all searches."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from hypothesis import given
from hypothesis import strategies as st

from custom_components.home_keeper import agent_tools as tools
from custom_components.home_keeper import models, steps

pytestmark = pytest.mark.property

NOW = datetime(2026, 12, 31, 12, 0, tzinfo=UTC)
_WORDS = st.sampled_from(
    [
        "clean",
        "the",
        "filter",
        "filters",
        "water",
        "évier",
        "Filter",
        "滤芯",
        "更换滤芯",
    ]
)
_NAMES = st.lists(_WORDS, min_size=1, max_size=4).map(" ".join)


def _home(names: list[str]) -> tools.Home:
    made = [
        models.build_task(
            {
                "name": name,
                "interval": 1,
                "unit": "months",
                "last_completed": (NOW - timedelta(days=3)).isoformat(),
            },
            now=NOW,
        )
        for name in names
    ]
    return tools.Home({task["id"]: task for task in made}, {}, NOW, {})


@given(names=st.lists(_NAMES, max_size=5), said=_NAMES)
def test_a_write_needs_exactly_1_full_match(names: list[str], said: str) -> None:
    """Kills each mutant that completes a task on 0 or 2 matches."""
    home = _home(names)
    fits = [name for name in names if tools.has_all(said, name)]
    reply = tools.complete_task(home, task=said)
    assert (reply.write is not None) == (len(fits) == 1)
    if reply.write:
        assert home.tasks[reply.write["task_id"]]["name"] == fits[0]
    else:
        assert reply.data["done"] is False
        assert reply.asked != reply.error


@given(names=st.lists(_NAMES, max_size=5), name=_NAMES)
def test_an_equal_name_never_makes_a_second_task(names: list[str], name: str) -> None:
    """Kills each mutant that skips the question for a name that is there."""
    reply = tools.create_task(_home(names), name=name, every=1, unit="months")
    if any(set(tools.words(n)) == set(tools.words(name)) for n in names):
        assert reply.asked
        assert reply.write is None
    assert reply.asked == any(tools.similar(name, n) for n in names)


@given(one=_NAMES, other=_NAMES)
def test_similar_is_the_same_in_both_directions(one: str, other: str) -> None:
    assert tools.similar(one, other) == tools.similar(other, one)
    assert tools.similar(one, one)


@given(
    rows=st.lists(st.tuples(_NAMES, st.integers(0, 1), st.booleans()), max_size=6),
    said=_NAMES,
    checked=st.booleans(),
)
def test_a_step_reply_is_what_the_store_then_shows(
    rows: list[tuple[str, int, bool]], said: str, checked: bool
) -> None:
    """Kills each mutant that checks a wrong step or gives a wrong count."""
    home = _home(["prep"])
    (task,) = home.tasks.values()
    task["steps"] = models.normalize_steps(
        [{"text": text, "indent": indent, "done": done} for text, indent, done in rows],
    )
    fits = [s for s in task["steps"] if tools.has_all(said, s["text"])]
    reply = tools.check_step(home, step=said, checked=checked)
    if len(fits) != 1:
        assert len(fits) == 0 or (reply.asked and reply.write is None)
        return
    if reply.write is None:
        assert reply.data["already_done"] is True
    else:
        assert reply.write["step_id"] == fits[0]["id"]
        assert steps.check(task, reply.write["step_id"], reply.write["done"])
    step = steps.find_step(task, fits[0]["id"])
    counts = steps.step_counts(task)
    assert step is not None
    assert reply.data["checked"] is step["done"] is checked
    assert reply.data["steps_checked"] == counts["done"]
    assert reply.data["steps_total"] == counts["total"]
