"""The links that upload 1 file with no login (``upload_links.py``, #585)."""

from __future__ import annotations

import base64

import hk_upload_links as links
import pytest

NOW = 5000.0


def _target(**changes) -> links.UploadTarget:
    values = {
        "asset_id": "a1",
        "part_id": None,
        "filename": "manual.pdf",
        "sha256": None,
        "user_id": "ann",
        "context_id": "c1",
    }
    return links.UploadTarget(**{**values, **changes})


def test_the_limits() -> None:
    """The guide and the service texts name these numbers."""
    assert links.LINK_LIFETIME_S == 600
    assert links.MAX_OPEN_LINKS == 10


def test_a_link_gives_its_target_1_time() -> None:
    state = links.UploadLinks()
    target = _target(part_id="p1", sha256="ab")
    token = state.open(target, NOW)
    assert state.take(token, NOW) is target
    assert state.take(token, NOW) is None


def test_a_link_expires() -> None:
    state = links.UploadLinks()
    last = state.open(_target(), NOW)
    late = state.open(_target(), NOW)
    assert state.take(last, NOW + 599.9) is not None
    assert state.take(late, NOW + 600) is None
    # An expired link does not come back, also if the clock is wrong later.
    assert state.take(late, NOW) is None


@pytest.mark.parametrize("token", ["", "wrong", "\udcff", "é" * 5000])
def test_a_wrong_token_gives_nothing_and_closes_nothing(token: str) -> None:
    state = links.UploadLinks()
    good = state.open(_target(), NOW)
    assert state.take(token, NOW) is None
    assert state.take(good, NOW) is not None


def test_each_link_has_its_own_target() -> None:
    state = links.UploadLinks()
    first = state.open(_target(asset_id="a1"), NOW)
    second = state.open(_target(asset_id="a2"), NOW)
    found = state.take(second, NOW)
    assert found is not None and found.asset_id == "a2"
    found = state.take(first, NOW)
    assert found is not None and found.asset_id == "a1"


def test_a_token_is_256_random_bits() -> None:
    state = links.UploadLinks()
    tokens = [state.open(_target(), NOW) for _ in range(5)]
    assert len(set(tokens)) == 5
    for token in tokens:
        assert len(base64.urlsafe_b64decode(token + "=")) == 32


def test_the_limit_of_open_links() -> None:
    state = links.UploadLinks()
    tokens = [state.open(_target(), NOW) for _ in range(10)]
    with pytest.raises(links.TooManyLinksError):
        state.open(_target(), NOW)
    # The refusal closes no link, and a used link makes room for 1 more.
    assert state.take(tokens[0], NOW) is not None
    state.open(_target(), NOW)
    with pytest.raises(links.TooManyLinksError):
        state.open(_target(), NOW)


def test_expired_links_do_not_count() -> None:
    state = links.UploadLinks()
    for _ in range(10):
        state.open(_target(), NOW)
    with pytest.raises(links.TooManyLinksError):
        state.open(_target(), NOW + 599.9)
    token = state.open(_target(), NOW + 600)
    assert state.take(token, NOW + 600) is not None


def test_the_state_holds_no_token() -> None:
    """A log line or a dump of the state cannot show a link that works."""
    state = links.UploadLinks()
    token = state.open(_target(), NOW)
    assert token not in repr(vars(state))
