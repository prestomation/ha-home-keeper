"""Model tests of the place of a part: edits, its owner, an export and an import.

The nightly search in `ha-beta.yml` runs each `test_*_stateful.py` with random inputs.
"""

import copy
import os

import hk_assets as a
import hk_transfer as tr
import pytest
from hypothesis import settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, invariant, rule
from property_strategies import places
from test_part_location import AREAS, NAMES, NOW, _asset, _managed, _place


def _shuffled(draw, asset):
    """The parts of *asset* in another order, some of them removed."""
    order = draw(st.permutations(asset["parts"]))
    return order[: draw(st.integers(0, len(order)))]


class _Places(RuleBasedStateMachine):
    """The model is the expected (id, area, text) of each part, in order."""

    def __init__(self):
        super().__init__()
        self.asset = self.start()
        self.model = self.rows(self.asset["parts"])

    def rows(self, parts):
        return [(part["id"], *_place(part)) for part in parts]

    def expected(self, sent):
        """The rows for a *sent* part list: a field that is not sent keeps its value."""
        now = {part_id: (area, where) for part_id, area, where in self.model}
        rows = []
        for part in sent:
            area, where = now.get(part["id"], (None, ""))
            rows.append(
                (part["id"], part.get("area_id", area), part.get("where", where))
            )
        return rows

    def edit(self, sent):
        self.asset = a.merge_update(self.asset, {"parts": sent}, now=NOW)

    def draw_edit(self, data):
        return [
            {"id": part["id"], "name": part["name"], **data.draw(places())}
            for part in _shuffled(data.draw, self.asset)
        ]

    @invariant()
    def each_part_has_the_place_of_the_model(self):
        assert self.rows(self.asset["parts"]) == self.model


class _OwnParts(_Places):
    """The parts of the user: an edit decides the list, the order and the places."""

    def start(self):
        self.saved = []
        return _asset({"name": "Anode", "area_id": "garage"}, {"name": "Bolt"})

    @rule(data=st.data(), added=st.lists(places(), max_size=2))
    def edit_reorder_remove_and_add(self, data, added):
        sent = self.draw_edit(data)
        new = [{"id": a.uuid.uuid4().hex, "name": "New", **place} for place in added]
        sent = [*new, *sent]
        self.model = self.expected(sent)
        self.edit(sent)

    @rule()
    def export(self):
        document = tr.build_document([], [self.asset], area_names=NAMES, now=NOW)
        self.saved.append((document, self.model))

    @rule(old_file=st.booleans())
    def import_the_last_export(self, old_file):
        if not self.saved:
            return
        document, model = self.saved[-1]
        document = copy.deepcopy(document)
        if old_file:
            parts = document["appliances"][0].get("parts", [])
            for part in parts:
                for key in ("area", "area_id", "where"):
                    part.pop(key, None)
            model = self.expected(parts) if parts else self.model
        elif not model:
            model = self.model  # an export leaves out an empty list of parts
        plan = tr.plan_import(
            document,
            tasks={},
            assets={self.asset["id"]: self.asset},
            now=NOW,
            area_ids=AREAS,
        )
        assert plan.problems == ()
        self.asset = plan.records[0].payload
        self.model = model


class _ManagedParts(_Places):
    """The parts of an integration: it decides the list, and the user the places."""

    def start(self):
        return _managed({"name": "AA"}, {"name": "AAA"})

    @rule(data=st.data())
    def user_edit(self, data):
        sent = self.draw_edit(data)
        rows = {row[0]: row for row in self.expected(sent)}
        self.model = [rows.get(row[0], row) for row in self.model]
        self.edit(sent)

    @rule(data=st.data(), added=st.lists(places(), max_size=2))
    def owner_sync(self, data, added):
        kept = self.draw_edit(data)
        new = [{"id": a.uuid.uuid4().hex, "name": "New", **place} for place in added]
        places_now = {row[0]: row for row in self.model}
        parts = a.apply_managed_parts(self.asset["parts"], [*new, *kept])
        self.asset = {**self.asset, "parts": parts}
        self.model = [
            *((part["id"], None, "") for part in new),
            *(places_now[part["id"]] for part in kept),
        ]


_SETTINGS = settings(
    # Fixed in CI. `HK_STATEFUL_EXAMPLES` and `HK_STATEFUL_SEARCH=1` search longer.
    max_examples=int(os.environ.get("HK_STATEFUL_EXAMPLES", "60")),
    stateful_step_count=12,
    deadline=None,
    derandomize=not os.environ.get("HK_STATEFUL_SEARCH"),
    database=None,
)
_OwnParts.TestCase.settings = _SETTINGS
_ManagedParts.TestCase.settings = _SETTINGS
TestOwnParts = pytest.mark.property(_OwnParts.TestCase)
TestManagedParts = pytest.mark.property(_ManagedParts.TestCase)
