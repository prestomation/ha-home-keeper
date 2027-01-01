"""Rules of the document search that hold for each text."""

from __future__ import annotations

import pytest

pytest.importorskip("hypothesis")

from hk import document_search as search
from hypothesis import given
from hypothesis import strategies as st

TEXT = st.text(alphabet=st.sampled_from("aeE15 -\nöß滤网.x"), max_size=300)


@given(st.lists(TEXT, max_size=5), TEXT)
def test_the_reply_is_small_and_quotes_the_page(
    pages: list[str], question: str
) -> None:
    found = search.find_passages([("M", pages)], question)
    assert len(found) <= search.MAX_PASSAGES
    for passage in found:
        assert 0 < len(passage.text) <= search.PASSAGE_CHARS
        page = "".join(pages[passage.page - 1].split())
        assert "".join(passage.text.split()) in page


@given(TEXT)
def test_split_keeps_each_character(text: str) -> None:
    assert "".join("".join(search.split_page(text)).split()) == "".join(text.split())
