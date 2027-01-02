"""The upload links as a state machine (#585).

Links open, get used, expire and lose their target in any order. The model keeps its
own list of the open links and its own count of the stored documents, so it does not
read the answer from the code under test. The rules say:

1. A token gives its target 1 time at most, and never at 600 seconds or later.
2. At most 10 links are open. A refused open closes no link.
3. A link adds only: a part keeps its file, and an appliance has 50 documents at most.
   ``assets.upload_refusal`` says so before the upload, with the same answer as the
   functions that store the file.

Run just these: `pytest tests/unit -m property`.
"""

from __future__ import annotations

import os
from datetime import UTC, datetime

import hk_assets as assets_model
import hk_upload_links as links
import pytest
from hypothesis import settings
from hypothesis import strategies as st
from hypothesis.stateful import (
    RuleBasedStateMachine,
    initialize,
    invariant,
    precondition,
    rule,
)

pytestmark = pytest.mark.property

_NOW = datetime(2026, 1, 10, 12, tzinfo=UTC)
_LIFETIME = 600
_MAX_OPEN = 10
_MAX_DOCUMENTS = 50
_FILE = {"filename": "a.pdf", "content_type": "application/pdf", "size": 9}
_TARGETS = st.sampled_from([None, "p1", "p2"])


class OpenLinks(RuleBasedStateMachine):
    """1 appliance with 2 parts, and the links that upload to it."""

    @initialize(documents=st.sampled_from([0, 47, 49, 50]))
    def start(self, documents):
        self.state = links.UploadLinks()
        self.now = 1000.0
        self.asset = assets_model.build_asset(
            {
                "name": "Dishwasher",
                "parts": [{"id": "p1", "name": "A"}, {"id": "p2", "name": "B"}],
                "documents": [
                    {"kind": "link", "name": "n", "url": "https://e.com"}
                    for _ in range(documents)
                ],
            },
            now=_NOW,
        )
        self.documents = documents
        self.parts = {"p1": False, "p2": False}  # part id -> has a file
        self.open_links: dict[str, tuple[float, links.UploadTarget]] = {}
        self.dead = ["", "wrong"]
        self.count = 0

    def _live(self):
        return {t: v for t, v in self.open_links.items() if self.now < v[0]}

    def _refused(self, part_id):
        if self.asset is None:
            return "asset_not_found"
        if part_id is None:
            return "invalid_asset" if self.documents >= _MAX_DOCUMENTS else None
        if part_id not in self.parts:
            return "unknown_part"
        return "part_has_file" if self.parts[part_id] else None

    def _check_refusal(self, part_id):
        """The pure rule agrees with the model. Returns whether it refuses."""
        refusal = assets_model.upload_refusal(self.asset, "a1", part_id, adds_only=True)
        assert (refusal and refusal[0]) == self._refused(part_id)
        return refusal is not None

    @rule(part_id=_TARGETS)
    def open(self, part_id):
        """A service call. It opens a link, or a refusal changes nothing."""
        if self._check_refusal(part_id):
            return
        self.count += 1
        target = links.UploadTarget(
            "a1", part_id, "a.pdf", None, "ann", str(self.count)
        )
        if len(self._live()) >= _MAX_OPEN:
            with pytest.raises(links.TooManyLinksError):
                self.state.open(target, self.now)
            return
        token = self.state.open(target, self.now)
        assert token not in self.open_links and token not in self.dead
        self.open_links[token] = (self.now + _LIFETIME, target)

    @precondition(lambda self: self.open_links)
    @rule(data=st.data())
    def use(self, data):
        """An upload with a link that is open or expired."""
        token = data.draw(st.sampled_from(list(self.open_links)))
        expires, target = self.open_links.pop(token)
        self.dead.append(token)
        found = self.state.take(token, self.now)
        if self.now >= expires:
            assert found is None
            return
        assert found is target
        if self._check_refusal(target.part_id):
            return
        if target.part_id is None:
            raw = {"kind": "file", "name": "a", **_FILE}
            assets_model.append_document(self.asset, raw, created="2026-01-10")
            self.documents += 1
        else:
            stored = assets_model.set_part_file(self.asset, target.part_id, _FILE)
            assert stored is not None
            self.parts[target.part_id] = True

    @rule(data=st.data())
    def use_a_dead_link(self, data):
        token = data.draw(st.sampled_from(self.dead))
        assert self.state.take(token, self.now) is None

    @rule(seconds=st.sampled_from([0.5, 1, 299.5, 599.5, 600]))
    def time_goes_on(self, seconds):
        self.now += seconds

    @rule(part_id=st.sampled_from(["p1", "p2"]))
    def delete_a_file(self, part_id):
        if self.asset is not None and part_id in self.parts:
            assets_model.clear_part_file(self.asset, part_id)
            self.parts[part_id] = False

    @rule(part_id=st.sampled_from(["p1", "p2"]))
    def delete_a_part(self, part_id):
        if self.asset is not None and self.parts.pop(part_id, None) is not None:
            self.asset["parts"] = [p for p in self.asset["parts"] if p["id"] != part_id]

    @precondition(lambda self: len(self.open_links) > 3)
    @rule()
    def delete_the_appliance(self):
        self.asset = None

    @invariant()
    def the_limits_hold(self):
        if not hasattr(self, "state"):
            return
        assert len(self._live()) <= _MAX_OPEN
        if self.asset is not None:
            assert len(self.asset["documents"]) == self.documents <= _MAX_DOCUMENTS
            found = {p["id"]: bool(p.get("file_name")) for p in self.asset["parts"]}
            assert found == self.parts

    def teardown(self):
        """Each link that the model holds open still works, and only those."""
        if not hasattr(self, "state"):
            return
        live = self._live()
        for token, (_expires, target) in self.open_links.items():
            expected = target if token in live else None
            assert self.state.take(token, self.now) is expected


OpenLinks.TestCase.settings = settings(
    # Fixed in CI. `HK_STATEFUL_EXAMPLES` lets a developer search longer by hand.
    max_examples=int(os.environ.get("HK_STATEFUL_EXAMPLES", "300")),
    # Enough steps to open 10 links and then 1 more.
    stateful_step_count=40,
    deadline=None,
    # `HK_STATEFUL_SEARCH=1` draws new sequences on each run for a long search.
    derandomize=not os.environ.get("HK_STATEFUL_SEARCH"),
    database=None,
)
TestOpenLinks = OpenLinks.TestCase


def test_the_panel_can_replace_a_file_and_gets_the_same_missing_errors() -> None:
    asset = {"parts": [{"id": "p1", "file_name": "a.pdf"}], "documents": [{}] * 50}
    refusal = assets_model.upload_refusal
    assert refusal(asset, "a1", "p1") is None
    assert refusal(asset, "a1", None) is None
    assert refusal(None, "a1", "p1") == ("asset_not_found", {"asset_id": "a1"})
    unknown = ("unknown_part", {"asset_id": "a1", "part_id": "p9"})
    assert refusal(asset, "a1", "p9") == unknown
    assert refusal(asset, "a1", "p9", adds_only=True) == unknown
    taken = ("part_has_file", {"part_id": "p1"})
    assert refusal(asset, "a1", "p1", adds_only=True) == taken
    full = ("invalid_asset", {"error": "an appliance can have at most 50 documents"})
    assert refusal(asset, "a1", None, adds_only=True) == full
