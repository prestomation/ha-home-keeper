"""The search in the text of documents (``document_search.py``)."""

from __future__ import annotations

import pytest
from hk import document_search as search

MANUAL = [
    "Dishwasher DW 500\nUser manual for the machine",
    "Clean the filter\nTurn the filter to the left and wash it with warm water.",
    "Error codes\nE15 The water protection is active. Close the water tap.\n"
    "E24 The drain hose is blocked.",
    "Salt\nFill the salt container when the light of the machine is on.",
]
GERMAN = [
    "Waschmaschine WM 7\nGebrauchsanleitung",
    "Das Flusensieb reinigen\nÖffnen Sie die Klappe. Spülen Sie das Sieb.",
    "Fehlercodes\nE 18 Die Laugenpumpe ist verstopft.",
]


def _pages(question: str, *documents: tuple[str, list[str]]) -> list[tuple[str, int]]:
    found = search.find_passages(documents or [("Manual", MANUAL)], question)
    return [(passage.document, passage.page) for passage in found]


@pytest.mark.parametrize(
    ("question", "page"),
    [
        ("What does error E15 mean?", 3),
        ("error e 15", 3),
        ("E-24", 3),
        ("How do I clean the filter?", 2),
        ("salt light is on", 4),
    ],
)
def test_an_english_question_finds_its_page(question: str, page: int) -> None:
    assert _pages(question)[0] == ("Manual", page)


@pytest.mark.parametrize(
    ("question", "page"),
    [
        ("Wie reinige ich das Sieb?", 2),
        ("flusensieb OFFNEN", 2),
        ("Was bedeutet E18", 3),
        ("Pumpe verstopft", 3),
    ],
)
def test_a_german_question_finds_its_page(question: str, page: int) -> None:
    assert _pages(question, ("Anleitung", GERMAN))[0] == ("Anleitung", page)


def test_the_best_document_comes_first() -> None:
    found = _pages("E18 Laugenpumpe", ("Manual", MANUAL), ("Anleitung", GERMAN))
    assert found[0] == ("Anleitung", 3)


def test_a_passage_has_its_text() -> None:
    first = search.find_passages([("Manual", MANUAL)], "E15")[0]
    assert first == search.Passage("Manual", 3, MANUAL[2])


@pytest.mark.parametrize("question", ["", "?!", "xylophone"])
def test_no_passage_fits(question: str) -> None:
    assert _pages(question) == []


def test_no_document_gives_nothing() -> None:
    assert search.find_passages([], "filter") == []
    assert search.find_passages([("Empty", ["", "  \n "])], "filter") == []


def test_at_most_4_passages_and_equal_ones_in_order() -> None:
    assert _pages("pump", ("Long", ["The pump."] * 9)) == [
        ("Long", page) for page in (1, 2, 3, 4)
    ]


def test_a_rare_word_counts_more_than_a_common_one() -> None:
    pages = ["water water water water", "water E15", "water", "water", "water"]
    assert _pages("water E15", ("Manual", pages))[0] == ("Manual", 2)


def test_a_full_word_counts_more_than_a_part_of_a_word() -> None:
    pages = ["The filterholder", "The filter", "Nothing"]
    assert _pages("filter", ("M", pages)) == [("M", 2), ("M", 1)]


def test_a_short_word_does_not_fit_inside_a_longer_one() -> None:
    assert _pages("the", ("M", ["other", "then"])) == []
    assert _pages("other", ("M", ["the"])) == []
    assert _pages("pump", ("M", ["pumps"])) == [("M", 1)]
    assert _pages("pumps", ("M", ["pump"])) == [("M", 1)]


def test_a_passage_with_2_words_of_the_question_wins() -> None:
    pages = ["pump pump pump pump pump", "pump hose", "hose", "x", "y"]
    assert _pages("pump hose", ("M", pages))[0] == ("M", 2)


@pytest.mark.parametrize(
    ("text", "tokens"),
    [
        ("E-15", ["e", "15", "e15"]),
        ("E15", ["e15"]),
        ("DW 500", ["dw", "500", "dw500"]),
        ("turn 90 degrees", ["turn", "90", "degrees"]),
        ("1 2", ["1", "2"]),
        ("清洗滤网", ["清洗", "洗滤", "滤网"]),
        ("水", ["水"]),
        ("", []),
    ],
)
def test_tokens(text: str, tokens: list[str]) -> None:
    assert search.tokens(text) == tokens


def test_a_chinese_question_finds_its_page() -> None:
    pages = ["安全说明", "如何清洗滤网:用温水", "故障代码"]
    assert _pages("滤网怎么清洗", ("说明书", pages))[0] == ("说明书", 2)


def test_a_long_page_is_cut_at_the_ends_of_its_lines() -> None:
    lines = [f"Line {n} " + "x" * 90 for n in range(20)]
    parts = search.split_page("\n".join(lines))
    assert "\n".join(parts).split("\n") == lines
    assert len(parts) == 3
    assert all(len(part) <= search.PASSAGE_CHARS for part in parts)


def test_a_very_long_line_is_cut() -> None:
    size = search.PASSAGE_CHARS
    assert search.split_page("a" * (size + 5)) == ["a" * size, "aaaaa"]
    assert search.split_page("a" * size) == ["a" * size]
    assert search.split_page(f"{'a' * (size - 2)}\nb") == [f"{'a' * (size - 2)}\nb"]
    assert search.split_page(f"{'a' * (size - 1)}\nb") == ["a" * (size - 1), "b"]


def test_spaces_and_empty_lines_go_away() -> None:
    assert search.split_page("  one \t two\n\n  \nthree ") == ["one two\nthree"]
    assert search.split_page(" \n ") == []
