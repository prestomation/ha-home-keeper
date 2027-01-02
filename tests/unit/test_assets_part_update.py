"""``assets.merge_part_update``: an edit of some fields of 1 part.

It must give the same record as ``merge_update`` with the full part list, because
``update_part`` and ``update_asset`` are 2 doors to the same edit.
"""

from __future__ import annotations

import copy
from datetime import UTC, datetime

import hk_assets as assets
import pytest

NOW = datetime(2026, 7, 11, 9, 0, tzinfo=UTC)

FULL_PART = {
    "id": "descaler",
    "name": "Descaler",
    "part_number": "CA6700",
    "type": "wear",
    "vendor": "Philips",
    "cost": 12.5,
    "url": "https://example.com/descaler",
    "notes": "1 bottle for each run",
    "replace_interval": 70,
    "replace_unit": "uses",
    "replace_also_every": {"interval": 12, "unit": "months"},
    "action": "service",
    "use_noun": "brews",
    "use_task_name": "Brew coffee",
    "tag_id": "tag-1",
    "require_tag_scan": True,
    "last_replaced": "2026-05-01",
    "stock": 3,
    "reorder_at": 1,
    "stock_unit": "bottles",
    "consume_quantity": 2,
    "create_buy_task": True,
    "restock_quantity": 4,
}
"""A part with a value in each field that a user can set."""

EMPTY = {
    "part_number": "",
    "vendor": "",
    "cost": None,
    "url": "",
    "notes": "",
    "replace_interval": None,
    "replace_also_every": None,
    "action": "replace",
    "use_noun": "",
    "use_task_name": "",
    "last_replaced": None,
    "stock": None,
    "reorder_at": None,
    "stock_unit": "",
    "consume_quantity": None,
    "create_buy_task": False,
    "restock_quantity": None,
    "require_tag_scan": False,
}
"""What each field holds after a clear. ``tag_id`` and ``replace_unit`` have a test."""


def _asset(*parts: dict, locked: bool = False) -> dict:
    asset = assets.build_asset(
        {"name": "Coffee machine", "parts": [copy.deepcopy(p) for p in parts]}, now=NOW
    )
    if locked:
        asset["managed_by"] = {"integration": "glue", "locked_fields": ["parts"]}
    return asset


def _update(asset: dict, part_id: str = "descaler", **changes) -> dict:
    return assets.merge_part_update(asset, part_id, changes, now=NOW)


def test_the_probe_part_has_every_field_a_user_can_set():
    fields = {*assets.PART_USER_KEYS, *assets.PART_OWNER_KEYS} - {"carried_uses"}
    assert set(FULL_PART) - {"id"} == fields


def test_only_the_field_in_the_call_changes():
    asset = _asset(FULL_PART)
    before = copy.deepcopy(asset)
    [part] = _update(asset, replace_interval=90)["parts"]
    assert part == {**before["parts"][0], "replace_interval": 90}
    # The stored record is not changed in place: the store compares it with the result.
    assert asset == before


def test_the_other_parts_stay_as_they_are_stored():
    """A stored value that the normalizer would refuse now must not stop the edit."""
    asset = _asset(FULL_PART, {"id": "old", "name": "Old filter"})
    asset["parts"][1]["cost"] = "an old value that is not a number"
    old = copy.deepcopy(asset["parts"][1])
    updated = _update(asset, stock=2)
    assert [p["id"] for p in updated["parts"]] == ["descaler", "old"]
    assert updated["parts"][0]["stock"] == 2
    assert updated["parts"][1] == old
    assert {k: v for k, v in updated.items() if k != "parts"} == {
        k: v for k, v in asset.items() if k != "parts"
    }


@pytest.mark.parametrize("empty", [None, ""])
@pytest.mark.parametrize("field", sorted(EMPTY))
def test_an_empty_value_clears_a_field(field, empty):
    [part] = _update(_asset(FULL_PART), **{field: empty})["parts"]
    assert part[field] == EMPTY[field]


@pytest.mark.parametrize("empty", [None, ""])
def test_a_tag_clears_together_with_its_scan_rule(empty):
    asset = _asset(FULL_PART)
    with pytest.raises(assets.AssetValidationError, match="require_tag_scan needs"):
        _update(asset, tag_id=empty)
    [part] = _update(asset, tag_id=empty, require_tag_scan=False)["parts"]
    assert part["tag_id"] is None


def test_a_cleared_interval_clears_the_fields_that_depend_on_it():
    [part] = _update(_asset(FULL_PART), replace_interval=None)["parts"]
    assert part["replace_unit"] is None
    assert part["replace_also_every"] is None


@pytest.mark.parametrize("field", ["name", "type"])
def test_a_name_and_a_type_cannot_be_empty(field):
    with pytest.raises(assets.AssetValidationError):
        _update(_asset(FULL_PART), **{field: ""})


@pytest.mark.parametrize("field", sorted(set(FULL_PART) - {"id"}))
def test_it_gives_the_same_record_as_the_full_part_list(field):
    """Each field through both doors, from a part that has only a name and a cadence."""
    base = {"id": "descaler", "name": "Base", "type": "wear", "tag_id": "tag-0"}
    if field == "replace_unit":
        base |= {"replace_interval": 5}
    elif field != "replace_interval":
        base |= {"replace_interval": 5, "replace_unit": "uses"}
    asset = _asset(base)
    change = {field: FULL_PART[field]}
    by_list = assets.merge_update(asset, {"parts": [{**base, **change}]}, now=NOW)
    assert _update(asset, **change) == by_list


def test_the_date_is_checked_against_the_given_day():
    asset = _asset(FULL_PART)
    [part] = _update(asset, last_replaced="2026-07-11")["parts"]
    assert part["last_replaced"] == "2026-07-11"
    with pytest.raises(assets.AssetValidationError, match="future"):
        _update(asset, last_replaced="2026-07-12")


def test_a_file_a_count_and_the_id_cannot_be_written():
    asset = _asset({**FULL_PART, "carried_uses": 7})
    assets.set_part_file(
        asset,
        "descaler",
        {"filename": "a.pdf", "content_type": "application/pdf", "size": 9},
    )
    before = copy.deepcopy(asset["parts"][0])
    [part] = _update(
        asset, id="other", carried_uses=50, file_name="b.pdf", file_size=1
    )["parts"]
    assert part == before


def test_an_unknown_part_raises():
    with pytest.raises(KeyError, match="nope"):
        _update(_asset(FULL_PART), "nope", stock=1)


# ── an appliance that an integration manages ─────────────────────────────────
def test_a_user_changes_the_stock_of_a_managed_part():
    asset = _asset(FULL_PART, locked=True)
    before = copy.deepcopy(asset["parts"][0])
    [part] = _update(asset, stock=9, stock_unit="")["parts"]
    assert part == {**before, "stock": 9, "stock_unit": ""}


def test_a_change_of_an_owner_field_is_refused_by_name():
    asset = _asset(FULL_PART, locked=True)
    with pytest.raises(
        assets.AssetValidationError,
        match=r"^the integration that manages this appliance sets name, "
        r"replace_interval$",
    ):
        _update(asset, replace_interval=90, name="Other", stock=1)


def test_the_stored_value_of_an_owner_field_is_no_change():
    asset = _asset(FULL_PART, locked=True)
    [part] = _update(asset, stock=9, replace_interval=70)["parts"]
    assert part["stock"] == 9


def test_a_dependent_owner_field_does_not_refuse_a_stock_edit():
    """Only a field in the call counts, not one that the normalizer changed."""
    asset = _asset(FULL_PART, locked=True)
    del asset["parts"][0]["use_noun"]
    [part] = _update(asset, stock=9)["parts"]
    assert part["stock"] == 9
    assert "use_noun" not in part


@pytest.mark.parametrize("empty", [None, ""])
def test_an_empty_unit_is_refused_while_the_part_has_an_interval(empty) -> None:
    """Else 70 uses would become 70 months, and the time limit would go."""
    asset = {"id": "a", "parts": [copy.deepcopy(FULL_PART)]}
    with pytest.raises(assets.AssetValidationError, match="replace_unit must not be"):
        assets.merge_part_update(asset, "descaler", {"replace_unit": empty}, now=NOW)


@pytest.mark.parametrize("empty", [None, ""])
def test_an_empty_unit_goes_with_its_interval(empty) -> None:
    asset = {"id": "a", "parts": [copy.deepcopy(FULL_PART)]}
    changes = {"replace_unit": empty, "replace_interval": empty}
    [part] = assets.merge_part_update(asset, "descaler", changes, now=NOW)["parts"]
    assert (part["replace_interval"], part["replace_unit"]) == (None, None)


@pytest.mark.parametrize(
    ("stored", "changes", "field"),
    [
        (
            {"replace_interval": 3, "replace_unit": "months"},
            {"replace_also_every": {"interval": 12, "unit": "months"}},
            "replace_also_every",
        ),
        ({}, {"replace_unit": "days"}, "replace_unit"),
        (
            {"replace_interval": 3, "replace_unit": "months"},
            {"replace_unit": "days", "replace_interval": None},
            "replace_unit",
        ),
    ],
)
def test_a_value_that_the_part_cannot_use_is_refused(stored, changes, field) -> None:
    asset = _asset({"id": "p", "name": "Filter", "type": "wear", **stored})
    with pytest.raises(assets.AssetValidationError, match=field) as err:
        assets.merge_part_update(asset, "p", changes, now=NOW)
    assert err.value.translation_key == "part_value_not_used"
    assert err.value.placeholders == {"field": field}


@pytest.mark.parametrize(
    "changes",
    [
        {"stock": 0.0004},
        {"replace_unit": ""},
        {"vendor": "  "},
        {"cost": 0},
        {"require_tag_scan": False},
        {"tag_id": ""},
    ],
)
def test_another_value_that_becomes_empty_is_not_refused(changes) -> None:
    asset = _asset({"id": "p", "name": "Filter", "type": "wear"})
    assets.merge_part_update(asset, "p", changes, now=NOW)


def test_an_error_without_a_key_has_no_placeholders() -> None:
    err = assets.AssetValidationError("bad")
    assert (str(err), err.translation_key, err.placeholders) == ("bad", None, {})
