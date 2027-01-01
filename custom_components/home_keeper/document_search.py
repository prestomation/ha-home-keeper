"""Find the passages of a manual that answer a question.

Pure: no Home Assistant import. ``document_text.py`` gives the text of each page, and
``llm.py`` gives the result to an AI agent. The search compares words. It uses no AI
model, so nothing leaves the home for the search itself.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from .agent_tools import is_no_space_script, words

#: The most passages in 1 reply.
MAX_PASSAGES = 4
#: About how many characters a passage has. A page is cut at the ends of its lines.
PASSAGE_CHARS = 700
# A word inside a longer word, such as "filter" in "Wasserfilter", counts less.
_INSIDE_SCORE = 0.5
_MIN_INSIDE = 4
# How much a second and a third use of a word in the same passage adds (BM25).
_K1 = 1.2


@dataclass(frozen=True, slots=True)
class Passage:
    """A piece of 1 page of a document."""

    document: str
    page: int
    text: str


def tokens(text: str) -> list[str]:
    """The words of *text* for a search.

    A code such as ``E-15`` or ``E 15`` also gives ``e15``, because a manual and a user
    write it in different ways. A script with no spaces gives each pair of characters.
    """
    found: list[str] = []
    before = ""
    for word in words(text):
        if any(map(is_no_space_script, word)):
            pairs = [word[i : i + 2] for i in range(len(word) - 1)]
            found.extend(pairs or [word])
        else:
            found.append(word)
        if word.isdigit() and before.isalpha() and len(before) <= 2:
            found.append(before + word)
        before = word
    return found


def split_page(text: str) -> list[str]:
    """The passages of a page. A line stays whole, except a very long one."""
    parts: list[str] = []
    held = ""
    for raw in text.splitlines():
        line = re.sub(r"\s+", " ", raw).strip()
        while line:
            head, line = line[:PASSAGE_CHARS], line[PASSAGE_CHARS:]
            if held and len(held) + len(head) >= PASSAGE_CHARS:
                parts.append(held)
                held = ""
            held = f"{held}\n{head}" if held else head
    if held:
        parts.append(held)
    return parts


def find_passages(
    documents: Iterable[tuple[str, Sequence[str]]], question: str
) -> list[Passage]:
    """The passages that fit *question* the best, the best first.

    *documents* is the name and the pages of each document. A word that few passages
    have counts more, so "the" adds almost nothing and "E15" decides.
    """
    asked = set(tokens(question))
    if not asked:
        return []
    passages: list[Passage] = []
    hits: list[dict[str, float]] = []
    # Each different word of the documents is compared with the question 1 time.
    fits: dict[str, list[tuple[str, float]]] = {}
    for name, pages in documents:
        for number, page in enumerate(pages, start=1):
            for part in split_page(page):
                found: dict[str, float] = {}
                for token, count in Counter(tokens(part)).items():
                    if token not in fits:
                        fits[token] = _fits(asked, token)
                    for word, weight in fits[token]:
                        found[word] = found.get(word, 0.0) + weight * count
                passages.append(Passage(name, number, part))
                hits.append(found)
    have = Counter(word for found in hits for word in found)
    rare = {
        word: math.log(1 + (len(passages) - count + 0.5) / (count + 0.5))
        for word, count in have.items()
    }
    scored = [
        (sum(rare[w] * n * (_K1 + 1) / (n + _K1) for w, n in found.items()), at)
        for at, found in enumerate(hits)
        if found
    ]
    scored.sort(key=lambda pair: (-pair[0], pair[1]))
    return [passages[at] for _score, at in scored[:MAX_PASSAGES]]


def _fits(asked: set[str], token: str) -> list[tuple[str, float]]:
    """The words of the question that *token* answers, each with its weight."""
    result = []
    for word in asked:
        if word == token:
            result.append((word, 1.0))
        elif (word in token and len(word) >= _MIN_INSIDE) or (
            token in word and len(token) >= _MIN_INSIDE
        ):
            result.append((word, _INSIDE_SCORE))
    return result
