"""The chain of values that log entries replaced (``undo_chain``)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import hk_undo_chain as chain
import pytest
from hypothesis import given
from hypothesis import strategies as st

T0 = datetime(2026, 3, 2, 12, tzinfo=timezone(timedelta(hours=-8)))


def _link(hour, before, after):
    return chain.Link(at=T0 + timedelta(hours=hour), before=before, after=after)


def test_the_next_entry_takes_over_the_value_of_a_removed_one():
    later, latest = _link(2, "a", "b"), _link(3, "b", "c")
    chain.remove([latest, later], _link(1, "start", "a"))
    assert (later.before, latest.before) == ("start", "b")


def test_an_older_entry_and_a_value_of_the_user_stay():
    older, later = _link(0, "x", "start"), _link(2, "set by the user", "b")
    chain.remove([older, later], _link(1, "start", "a"))
    assert (older.before, later.before) == ("x", "set by the user")
    chain.remove([older], _link(1, "start", "start"))
    assert older.before == "x"


def test_an_entry_at_the_same_time_is_not_the_next_one():
    same = _link(1, "a", "b")
    chain.remove([same], _link(1, "start", "a"))
    assert same.before == "a"


def test_a_move_that_keeps_the_order_updates_only_the_neighbor():
    older, later = _link(0, "start", "a"), _link(3, "b", "c")
    new = _link(2, "a", "b2")
    assert chain.move([later, older], _link(1, "a", "b"), new, "c") == "c"
    assert (older.before, new.before, later.before) == ("start", "a", "b2")


def test_a_move_of_the_latest_entry_that_keeps_the_order_moves_the_value():
    new = _link(2, "a", "b2")
    assert chain.move([], _link(1, "a", "b"), new, "b") == "b2"
    assert chain.move([], _link(1, "a", "b"), new, "set by the user") == (
        "set by the user"
    )
    assert new.before == "a"


def test_a_move_of_the_latest_entry_before_an_older_one():
    older, new = _link(1, "start", "a"), _link(0, "a", "b")
    assert chain.move([older], _link(2, "a", "b"), new, "b") == "a"
    assert (new.before, older.before) == ("start", "b")


def test_a_move_of_an_older_entry_to_the_end():
    later, new = _link(1, "a", "b"), _link(2, "start", "a")
    assert chain.move([later], _link(0, "start", "a"), new, "b") == "a"
    assert (later.before, new.before) == ("start", "b")


def test_a_move_between_2_entries():
    first, second, third = _link(0, "s", "a"), _link(1, "a", "b"), _link(3, "b", "c")
    new = _link(2, "s", "a")
    assert chain.move([third, second], first, new, "c") == "c"
    assert (second.before, new.before, third.before) == ("s", "b", "a")


def test_a_move_keeps_a_value_that_the_user_set_after_the_latest_entry():
    older, new = _link(1, "start", "a"), _link(0, "a", "b")
    assert chain.move([older], _link(2, "a", "b"), new, "user") == "user"


@pytest.mark.property
@given(data=st.data(), count=st.integers(1, 6))
def test_undo_in_any_order_gives_the_first_value(data, count):
    """Any moves, then an undo of every entry, give the state of "never done"."""
    links, current = [], "start"
    for hour in range(count):
        links.append(_link(hour, current, f"v{hour}"))
        current = f"v{hour}"
    for step in range(data.draw(st.integers(0, 4))):
        old = data.draw(st.sampled_from(links))
        links.remove(old)
        at = data.draw(st.integers(-1, count)) + (step + 1) / 10
        new = _link(at, old.before, old.after)
        current = chain.move(links, old, new, current)
        links.append(new)
        latest = max(links, key=lambda link: link.at)
        assert current == latest.after
    for _ in range(count):
        gone = data.draw(st.sampled_from(links))
        links.remove(gone)
        if all(link.at < gone.at for link in links):
            current = gone.before
        chain.remove(links, gone)
    assert current == "start"
