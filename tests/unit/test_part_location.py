"""Where a part is kept: 2 user fields that no edit, owner or old store can erase."""

import copy
from datetime import UTC, datetime

import hk_assets as a
import hk_transfer as tr
import pytest
from hypothesis import settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, invariant, rule
from property_strategies import places

NOW = datetime(2026, 3, 2, 12, tzinfo=UTC)
AREAS = {"Garage": "garage", "Lounge": "lounge"}
NAMES = {area_id: name for name, area_id in AREAS.items()}


def _asset(*parts, **fields):
    return a.build_asset({"name": "Boiler", "parts": list(parts), **fields}, now=NOW)


def _place(part):
    return part["area_id"], part["where"]


def _edit(asset, *parts):
    return a.merge_update(asset, {"parts": list(parts)}, now=NOW)["parts"]


# ── the 2 fields ─────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("sent", "stored"),
    [
        ({}, (None, "")),
        ({"area_id": None, "where": None}, (None, "")),
        ({"area_id": "", "where": ""}, (None, "")),
        ({"area_id": "garage"}, ("garage", "")),
        ({"where": "  Shelf 2 "}, (None, "Shelf 2")),
        ({"area_id": "garage", "where": "Shelf 2"}, ("garage", "Shelf 2")),
    ],
)
def test_a_part_holds_an_area_a_text_or_both(sent, stored):
    (part,) = _asset({"name": "Anode", **sent})["parts"]
    assert _place(part) == stored


def test_the_text_has_a_limit_and_is_not_a_switch():
    assert _asset({"name": "P", "where": "x" * 80})["parts"][0]["where"] == "x" * 80
    with pytest.raises(a.AssetValidationError, match=r"^where must be at most 80 char"):
        _asset({"name": "P", "where": "x" * 81})
    with pytest.raises(a.AssetValidationError, match="where"):
        _asset({"name": "P", "where": True})


# ── an edit ──────────────────────────────────────────────────────────────────


def test_an_edit_that_does_not_send_the_place_keeps_it():
    asset = _asset(
        {"name": "Anode", "area_id": "garage", "where": "Shelf 2"}, {"name": "Bolt"}
    )
    anode, bolt = asset["parts"]
    edited = _edit(
        asset,
        {"id": bolt["id"], "name": "Bolt M6"},
        {"id": anode["id"], "name": "Anode", "stock": 2},
        {"name": "New"},
    )
    assert [_place(part) for part in edited] == [
        (None, ""),
        ("garage", "Shelf 2"),
        (None, ""),
    ]
    # Each field stands alone: to send 1 keeps the other.
    (moved,) = _edit(asset, {"id": anode["id"], "name": "Anode", "area_id": "lounge"})
    assert _place(moved) == ("lounge", "Shelf 2")


def test_null_or_empty_clears_the_place():
    asset = _asset({"name": "Anode", "area_id": "garage", "where": "Shelf 2"})
    part = asset["parts"][0]
    (cleared,) = _edit(asset, {**part, "area_id": None, "where": ""})
    assert _place(cleared) == (None, "")


def test_the_order_of_the_sent_list_is_kept():
    asset = _asset({"name": "A"}, {"name": "B"}, {"name": "C"})
    edited = _edit(asset, *reversed(asset["parts"]))
    assert [part["name"] for part in edited] == ["C", "B", "A"]


@pytest.mark.parametrize("parts", ["Anode", [7], [{"name": ""}]])
def test_a_part_list_that_is_not_valid_is_still_refused(parts):
    asset = _asset({"name": "Anode", "area_id": "garage"})
    with pytest.raises(a.AssetValidationError):
        a.merge_update(asset, {"parts": parts}, now=NOW)


# ── an integration that owns the parts ───────────────────────────────────────


def _managed(*parts):
    return _asset(
        *parts,
        managed_by={
            "integration": "glue",
            "display_name": "Glue",
            "config_entry_id": "entry1",
            "locked_fields": ["name", "parts"],
        },
    )


_DRAWER = {"area_id": "garage", "where": "Drawer"}


def test_the_user_places_a_managed_part_and_the_owner_cannot_change_it():
    asset = _managed({"name": "AA"})
    part_id = asset["parts"][0]["id"]
    (placed,) = _edit(asset, {**asset["parts"][0], "name": "Mine", **_DRAWER})
    assert (placed["name"], *_place(placed)) == ("AA", "garage", "Drawer")
    owner = [
        {"id": part_id, "name": "AA cell", "area_id": "lounge", "where": "Here"},
        {"name": "AAA", "area_id": "lounge", "where": "Here"},
    ]
    kept, new = a.apply_managed_parts([placed], owner)
    assert (kept["name"], *_place(kept)) == ("AA cell", "garage", "Drawer")
    assert (new["name"], *_place(new)) == ("AAA", None, "")


# ── a store from before the fields ───────────────────────────────────────────


def test_an_old_part_gets_empty_fields_so_an_edit_with_no_change_is_no_change():
    asset = _asset({"name": "Anode", "stock": 2})
    for key in ("area_id", "where"):
        del asset["parts"][0][key]
    a.backfill_part_fields(asset)
    assert _place(asset["parts"][0]) == (None, "")
    before = copy.deepcopy(asset["parts"])
    assert _edit(asset, *before) == before


def test_the_backfill_keeps_a_place_and_takes_an_appliance_with_no_parts():
    asset = _asset({"name": "Anode", "area_id": "garage", "where": "Shelf"})
    a.backfill_part_fields(asset)
    assert _place(asset["parts"][0]) == ("garage", "Shelf")
    for bare in ({}, {"parts": None}):
        before = dict(bare)
        a.backfill_part_fields(bare)
        assert bare == before


# ── import and export ────────────────────────────────────────────────────────


def _plan(*parts, assets=None, area_ids=AREAS, **fields):
    document = {
        "home_keeper": {"format": 1},
        "appliances": [{"name": "Boiler", "parts": list(parts), **fields}],
    }
    return tr.plan_import(
        document, tasks={}, assets=assets or {}, now=NOW, area_ids=area_ids
    )


def test_an_export_names_the_area_and_another_install_finds_it_by_name():
    asset = _asset(
        {"name": "Anode", "area_id": "garage", "where": "Shelf 2"}, {"name": "Bolt"}
    )
    document = tr.build_document([], [asset], area_names=NAMES, now=NOW)
    anode, bolt = document["appliances"][0]["parts"]
    assert (anode["area"], anode["area_id"]) == ("Garage", "garage")
    assert "area" not in bolt
    plan = tr.plan_import(
        document, tasks={}, assets={}, now=NOW, area_ids={"Garage": "other_id"}
    )
    assert plan.problems == ()
    parts = plan.records[0].payload["parts"]
    assert _place(parts[0]) == ("other_id", "Shelf 2")
    assert all("area" not in part for part in parts)


def test_an_area_with_no_name_here_exports_its_id():
    asset = _asset({"name": "Anode", "area_id": "gone"})
    document = tr.build_document([], [asset], area_names=NAMES, now=NOW)
    assert document["appliances"][0]["parts"][0]["area"] == "gone"


def test_an_unknown_area_name_is_kept_and_the_warning_names_the_part():
    plan = _plan({"name": "Bolt"}, {"name": "Anode", "area": "Attic"})
    assert plan.ok
    assert plan.records[0].payload["parts"][1]["area_id"] == "Attic"
    (problem,) = plan.problems
    assert (problem.severity, problem.section, problem.index, problem.path) == (
        "warning",
        "appliances",
        0,
        "appliances[0].parts[1].area",
    )


def test_an_unknown_area_id_names_the_part_too():
    (problem,) = _plan({"name": "Anode", "area_id": "attic"}).problems
    assert problem.path == "appliances[0].parts[0].area_id"


@pytest.mark.parametrize(
    ("old_file", "place"), [(False, (None, "")), (True, ("garage", "Shelf 2"))]
)
def test_an_import_removes_a_place_only_when_the_file_says_it_is_empty(old_file, place):
    """An export states an empty place. A file from before the fields erases nothing."""
    bare = _asset({"name": "Anode"})
    document = tr.build_document([], [bare], area_names=NAMES, now=NOW)
    part = bare["parts"][0]
    stated = document["appliances"][0]["parts"][0]
    assert (stated["area_id"], stated["where"]) == ("", "")
    if old_file:
        del stated["area_id"], stated["where"]
    placed = a.merge_update(
        bare,
        {"parts": [{**part, "area_id": "garage", "where": "Shelf 2"}]},
        now=NOW,
    )
    plan = tr.plan_import(
        document, tasks={}, assets={bare["id"]: placed}, now=NOW, area_ids=AREAS
    )
    assert plan.ok
    (record,) = plan.records
    assert record.action == "update"
    assert _place(record.payload["parts"][0]) == place


def test_a_known_area_id_wins_over_a_different_area_name():
    part = {"name": "Anode", "area_id": "garage", "area": "Lounge"}
    plan = _plan(part)
    assert plan.problems == ()
    assert plan.records[0].payload["parts"][0]["area_id"] == "garage"


def test_an_owner_cannot_set_the_place_when_it_makes_the_appliance():
    part = {"name": "AA", "area_id": "garage", "where": "Drawer"}
    owner = {"integration": "glue", "display_name": "Glue"}
    locked = _asset(part, managed_by={**owner, "locked_fields": ["parts"]})
    assert _place(locked["parts"][0]) == (None, "")
    shared = _asset(part, managed_by={**owner, "locked_fields": ["name"]})
    assert _place(shared["parts"][0]) == ("garage", "Drawer")


@pytest.mark.parametrize("area", [{"a": 1}, ["x"], 7, True])
def test_an_area_id_is_text(area):
    with pytest.raises(a.AssetValidationError, match=r"^part area_id must be text$"):
        _asset({"name": "P", "area_id": area})
    with pytest.raises(a.AssetValidationError, match=r"^area_id must be text$"):
        _asset({"name": "P"}, area_id=area)


def test_a_part_that_is_no_mapping_is_an_error_and_not_a_crash():
    plan = _plan("Anode")
    assert not plan.ok


# ── an area that Home Assistant does not have ────────────────────────────────

_STORED = [{"id": "a", "area_id": "deleted"}, {"id": "b", "area_id": None}]


@pytest.mark.parametrize(
    ("parts", "unknown"),
    [
        (
            [{"id": "b", "area_id": "garage"}, {"name": "New", "area_id": "garage"}],
            None,
        ),
        ([{"id": "a", "area_id": "deleted"}, {"id": "b"}], None),
        # The area that was deleted stays on its part and goes to no other part.
        ([{"id": "b", "area_id": "deleted"}], "deleted"),
        ([{"name": "New", "area_id": "deleted"}], "deleted"),
        ([{"id": "a", "area_id": "attic"}], "attic"),
        ([{"id": "a"}, {"id": "b", "area_id": "x"}, {"area_id": "y"}], "x"),
        # Left for the validation, which names the field.
        ([7, {"area_id": ["x"]}, {"area_id": {"a": 1}}, {"area_id": 7}], None),
        ([{"area_id": ""}, {"area_id": None}], None),
        ("Anode", None),
        (None, None),
    ],
)
def test_only_the_part_that_has_a_deleted_area_can_keep_it(parts, unknown):
    found = a.unknown_part_area(
        parts, _STORED, exists={"garage", "lounge"}.__contains__
    )
    assert found == unknown


def test_a_new_appliance_has_no_stored_parts():
    parts = [{"name": "Anode", "area_id": "attic"}]
    assert a.unknown_part_area(parts, None, exists=lambda _: False) == "attic"


# ── model tests: a list of parts through edits, its owner and import ─────────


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


TestOwnParts = pytest.mark.property(_OwnParts.TestCase)
TestManagedParts = pytest.mark.property(_ManagedParts.TestCase)
for _case in (TestOwnParts, TestManagedParts):
    _case.settings = settings(max_examples=60, stateful_step_count=12, deadline=None)
