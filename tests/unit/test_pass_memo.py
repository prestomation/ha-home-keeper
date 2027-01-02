"""The values that the entities share in 1 update of the coordinator (``pass_memo``)."""

from __future__ import annotations

from functools import partial

import hk_pass_memo as pass_memo
import pytest
from hypothesis import given
from hypothesis import strategies as st

_KEYS = ("records", "event")

# A step of a scenario. An update holds the steps that run during it.
_STEPS = st.recursive(
    st.sampled_from([*_KEYS, "change"]),
    lambda steps: st.lists(steps, max_size=6),
    max_leaves=30,
)


@pytest.mark.property
@given(steps=st.lists(_STEPS, max_size=8))
def test_a_read_is_never_stale_and_an_update_makes_a_value_once(steps) -> None:
    """Model test: reads, changes of the data, and updates in updates, in any order.

    The listeners of 1 update read the data as it was at the start of the update, or
    after it. So a read can only be older than the last change if the same update read
    the value before that change, with no inner update after it.
    """
    memo = pass_memo.PassMemo()
    data = [0]
    made: list[str] = []

    def make(key: str) -> int:
        made.append(key)
        return data[0]

    def run(steps, shared: dict[str, int] | None) -> None:
        for step in steps:
            if isinstance(step, list):
                with memo.during_pass():
                    run(step, {})
                if shared is not None:
                    shared.clear()
            elif step == "change":
                data[0] += 1
            else:
                before = len(made)
                value = memo.once(step, partial(make, step))
                known = shared is not None and step in shared
                assert value == (shared[step] if known else data[0])
                assert len(made) - before == (0 if known else 1)
                if shared is not None:
                    shared[step] = value

    run(steps, None)


def test_a_value_of_none_is_also_made_once() -> None:
    """No upcoming event is an answer too."""
    memo, made = pass_memo.PassMemo(), []
    with memo.during_pass():
        for _ in range(3):
            assert memo.once("event", lambda: made.append(1)) is None
    assert made == [1]


def test_an_update_that_fails_shares_nothing_after_it() -> None:
    memo = pass_memo.PassMemo()
    with pytest.raises(RuntimeError), memo.during_pass():
        memo.once("event", lambda: "old")
        raise RuntimeError
    assert memo.once("event", lambda: "new") == "new"
