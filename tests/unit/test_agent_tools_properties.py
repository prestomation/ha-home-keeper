"""No write of an AI agent tool is a guess, for all names and all searches."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from hypothesis import given
from hypothesis import strategies as st

from custom_components.home_keeper import agent_tools as tools
from custom_components.home_keeper import models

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
