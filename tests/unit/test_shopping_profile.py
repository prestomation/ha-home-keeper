"""The profile "Shopping" and the 2 shopping options that it replaced.

``fixtures/options_0_39_0.json`` holds options that version 0.39.0 saved.
"""

from __future__ import annotations

import asyncio
import json
import types
from pathlib import Path
from typing import Any

import hk_deprecations as deprecations  # type: ignore[import-not-found]
import hk_options as opts  # type: ignore[import-not-found]
import hk_profiles as profiles  # type: ignore[import-not-found]
import pytest

SAVED = json.loads(
    (Path(__file__).parents[1] / "fixtures" / "options_0_39_0.json").read_text("utf-8")
)
LIST = "todo.shopping_list"
OTHER = "todo.groceries"
ID = profiles.SHOPPING_PROFILE_ID


def _read(options: dict[str, Any]) -> dict[str, Any]:
    return opts.current_options(types.SimpleNamespace(options=options))


def _shopping(options: dict[str, Any]) -> dict[str, Any] | None:
    return next((p for p in options["profiles"] if p["id"] == ID), None)


def _save(options: dict[str, Any], updates: dict[str, Any]) -> tuple[Any, Any]:
    """Run ``async_set_options``. Returns the answer and what is saved."""
    entry = types.SimpleNamespace(options=options, entry_id="e1", runtime_data=None)

    class _Entries:
        def async_update_entry(self, target: Any, *, options: dict[str, Any]) -> None:
            target.options = options

        async def async_reload(self, _entry_id: str) -> None:
            return None

    hass = types.SimpleNamespace(config_entries=_Entries())
    answer = asyncio.run(opts.async_set_options(hass, entry, updates))
    # What is saved reads back as what the caller got.
    assert _read(entry.options) == answer
    return answer, entry.options


# ------------------------------------------------------------------- the upgrade


def test_the_upgrade_makes_the_profile_from_the_saved_options() -> None:
    read = _read(SAVED)
    assert _shopping(read) == {
        "id": "home_keeper_shopping",
        "name": "Shopping",
        "filter": {
            **{
                key: []
                for key in (
                    "labels",
                    "areas",
                    "devices",
                    "companions",
                    "exclude_labels",
                    "exclude_areas",
                    "exclude_devices",
                    "exclude_companions",
                )
            },
            "buy_tasks": "only",
            "exclude_shopping": False,
            "include_use_tasks": False,
            "status": "all",
        },
        "sync": {
            "entity_id": LIST,
            "two_way": True,
            "vanish_as_completed": False,
            "include_buy_tasks": False,
            "line_style": "product_only",
        },
    }
    # The user's own profile named "Shopping" stays, with its own id.
    assert [p["name"] for p in read["profiles"]] == [
        "My chores",
        "Shopping",
        "Shopping",
    ]
    assert read["shopping_list_entity"] == LIST
    assert read["shopping_line_style"] == "product_only"
    assert [n["profile_id"] for n in read["notifications"]] == ["p1"]


def test_the_upgrade_is_the_same_on_each_read() -> None:
    assert _read(SAVED) == _read(SAVED)
    assert _read(opts.stored_options(_read(SAVED))) == _read(SAVED)


def test_no_shopping_list_makes_no_profile() -> None:
    read = _read({**SAVED, "shopping_list_entity": ""})
    assert _shopping(read) is None
    assert read["shopping_list_entity"] == ""
    assert read["shopping_line_style"] == "product_only"


# ----------------------------------------------------------------- the downgrade


def test_the_saved_profile_holds_no_list() -> None:
    """An older version would put every task on a list that this profile names."""
    _, saved = _save(SAVED, {"allow_skip": False})
    assert _shopping(saved)["sync"]["entity_id"] == ""
    assert saved["shopping_list_entity"] == LIST
    # Another profile keeps its list.
    assert saved["profiles"][0]["sync"]["entity_id"] == "todo.family_chores"


def test_an_older_version_that_saved_the_profile_loses_nothing() -> None:
    """Version 0.39.0 drops the filter key and the sync keys that it does not know."""
    _, saved = _save(SAVED, {"allow_skip": False})
    shopping = _shopping(saved)
    del shopping["filter"]["buy_tasks"]
    del shopping["sync"]["line_style"]
    del shopping["sync"]["include_buy_tasks"]
    assert _shopping(_read(saved)) == _shopping(_read(SAVED))


def test_a_list_that_an_older_version_gave_the_profile_is_used() -> None:
    shopping = profiles.shopping_profile(OTHER, "product_only")
    read = _read({"shopping_line_style": "with_verb", "profiles": [shopping]})
    assert read["shopping_list_entity"] == OTHER
    assert read["shopping_line_style"] == "product_only"


def test_a_list_that_an_older_version_cleared_stays_off() -> None:
    _, saved = _save(SAVED, {"allow_skip": False})
    read = _read({**saved, "shopping_list_entity": ""})
    assert _shopping(read)["sync"]["entity_id"] == ""
    assert read["shopping_list_entity"] == ""
    assert _shopping(read)["sync"]["line_style"] == "product_only"


# --------------------------------------------------------------- a change to it


def _changed(options: dict[str, Any], **sync: Any) -> list[dict[str, Any]]:
    return [
        {**p, "sync": {**p["sync"], **sync}} if p["id"] == ID else p
        for p in _read(options)["profiles"]
    ]


def test_the_profile_changes_the_2_options() -> None:
    sent = _changed(SAVED, entity_id=OTHER, line_style="with_verb")
    answer, saved = _save(SAVED, {"profiles": sent})
    assert _shopping(answer)["sync"]["entity_id"] == OTHER
    for doc in (answer, saved):
        assert doc["shopping_list_entity"] == OTHER
        assert doc["shopping_line_style"] == "with_verb"


def test_the_2_options_change_the_profile() -> None:
    answer, saved = _save(
        SAVED, {"shopping_list_entity": OTHER, "shopping_line_style": "with_verb"}
    )
    assert _shopping(answer)["sync"]["entity_id"] == OTHER
    assert _shopping(answer)["sync"]["line_style"] == "with_verb"
    assert saved["shopping_list_entity"] == OTHER


def test_an_option_makes_the_profile() -> None:
    answer, _ = _save({}, {"shopping_list_entity": LIST})
    assert _shopping(answer) == profiles.shopping_profile(LIST, "with_verb")
    answer, _ = _save({}, {"shopping_line_style": "product_only"})
    assert _shopping(answer) is None
    assert answer["shopping_line_style"] == "product_only"


def test_a_cleared_option_turns_the_list_off_and_keeps_the_profile() -> None:
    answer, _ = _save(SAVED, {"shopping_list_entity": ""})
    assert _shopping(answer)["sync"]["entity_id"] == ""


@pytest.mark.parametrize(
    ("option", "sync", "expected"),
    [
        # Only the option changed: the profile was read and sent back.
        (OTHER, LIST, OTHER),
        # Only the profile changed.
        (LIST, OTHER, OTHER),
        # Both changed: the profile wins.
        ("todo.third", OTHER, OTHER),
    ],
)
def test_a_write_with_both_forms(option: str, sync: str, expected: str) -> None:
    updates = {
        "shopping_list_entity": option,
        "profiles": _changed(SAVED, entity_id=sync),
    }
    answer, _ = _save(SAVED, updates)
    assert answer["shopping_list_entity"] == expected
    assert _shopping(answer)["sync"]["entity_id"] == expected


@pytest.mark.parametrize(
    ("option", "sync", "expected"),
    [
        ("with_verb", "product_only", "with_verb"),
        ("product_only", "with_verb", "with_verb"),
    ],
)
def test_a_write_with_both_text_styles(option: str, sync: str, expected: str) -> None:
    updates = {
        "shopping_line_style": option,
        "profiles": _changed(SAVED, line_style=sync),
    }
    answer, _ = _save(SAVED, updates)
    assert answer["shopping_line_style"] == expected
    assert _shopping(answer)["sync"]["line_style"] == expected


def test_a_name_and_a_filter_stay_when_an_option_changes() -> None:
    renamed = [
        {**p, "name": "Groceries", "filter": {**p["filter"], "labels": ["kitchen"]}}
        if p["id"] == ID
        else p
        for p in _read(SAVED)["profiles"]
    ]
    _, saved = _save(SAVED, {"profiles": renamed})
    answer, _ = _save(saved, {"shopping_list_entity": OTHER})
    assert _shopping(answer)["name"] == "Groceries"
    assert _shopping(answer)["filter"]["labels"] == ["kitchen"]


# ----------------------------------------------------------- delete and a backup


def _others() -> list[dict[str, Any]]:
    return [p for p in _read(SAVED)["profiles"] if p["id"] != ID]


def test_the_panel_deletes_the_profile_with_the_cleared_list() -> None:
    answer, saved = _save(SAVED, {"profiles": _others(), "shopping_list_entity": ""})
    assert _shopping(answer) is None
    assert saved["shopping_list_entity"] == ""
    assert _shopping(_read(saved)) is None


def test_a_profile_list_without_shopping_keeps_it(caplog: Any) -> None:
    """An automation from before the profile sends only the profiles that it knows."""
    deprecations._warned.clear()
    before = _shopping(_read(SAVED))
    answer, saved = _save(SAVED, {"profiles": _others()})
    assert _shopping(answer) == before
    assert answer["profiles"][:-1] == _others()
    assert saved["shopping_list_entity"] == LIST
    _save(saved, {"profiles": _others()})
    [record] = [r for r in caplog.records if "Shopping" in r.getMessage()]
    assert '`shopping_list_entity: ""`' in record.getMessage()


def test_a_kept_profile_keeps_its_name_and_filter() -> None:
    mine = _shopping(_read(SAVED))
    mine = {**mine, "name": "Groceries", "filter": {**mine["filter"], "labels": ["x"]}}
    _, saved = _save(SAVED, {"profiles": [*_others(), mine]})
    answer, _ = _save(saved, {"profiles": _others()})
    assert _shopping(answer)["name"] == "Groceries"
    assert _shopping(answer)["filter"]["labels"] == ["x"]


def test_a_kept_profile_without_a_list_stays_without_a_list() -> None:
    _, saved = _save(SAVED, {"shopping_list_entity": ""})
    answer, _ = _save(saved, {"profiles": _others()})
    assert _shopping(answer)["sync"]["entity_id"] == ""


@pytest.mark.parametrize(
    ("saved", "updates"),
    [
        ({}, {"profiles": []}),
        (SAVED, {"allow_skip": True}),
        (SAVED, {"profiles": _others(), "shopping_list_entity": ""}),
        ({}, {"profiles": _others(), "shopping_list_entity": LIST}),
        (SAVED, {"profiles": _read(SAVED)["profiles"]}),
    ],
)
def test_a_write_that_drops_nothing_never_warns(
    caplog: Any, saved: dict[str, Any], updates: dict[str, Any]
) -> None:
    deprecations._warned.clear()
    _save(saved, updates)
    assert not [r for r in caplog.records if "Shopping" in r.getMessage()]


@pytest.mark.parametrize("sent", [LIST, OTHER])
def test_a_list_sent_with_no_profile_keeps_the_profile(caplog: Any, sent: str) -> None:
    """A caller from before the profile sends its profiles and the old options."""
    deprecations._warned.clear()
    updates = {"profiles": SAVED["profiles"], "shopping_list_entity": sent}
    answer, _ = _save(SAVED, updates)
    assert _shopping(answer)["sync"]["entity_id"] == sent
    assert len([r for r in caplog.records if "Shopping" in r.getMessage()]) == 1


@pytest.mark.parametrize("empty", ["", "  ", None])
def test_an_empty_list_deletes_the_profile(empty: Any) -> None:
    updates = {"profiles": _others(), "shopping_list_entity": empty}
    answer, _ = _save(SAVED, updates)
    assert _shopping(answer) is None


def test_a_list_that_is_not_an_entity_does_not_delete_the_profile(caplog: Any) -> None:
    deprecations._warned.clear()
    updates = {"profiles": _others(), "shopping_list_entity": "shopping_list"}
    answer, _ = _save(SAVED, updates)
    assert _shopping(answer)["sync"]["entity_id"] == ""
    assert len([r for r in caplog.records if "Shopping" in r.getMessage()]) == 1


def test_a_new_backup_on_an_empty_install() -> None:
    backup = _read(SAVED)
    answer, _ = _save({}, backup)
    assert _shopping(answer) == _shopping(backup)
    assert answer["shopping_list_entity"] == LIST


# ------------------------------------------------------------------- the filter


def test_the_shopping_profile_selects_every_buy_task_until_its_filter_changes() -> None:
    shopping = profiles.shopping_profile(LIST)
    assert profiles.selects_every_buy_task(shopping) is True
    changed = {**shopping, "filter": {**shopping["filter"], "labels": ["x"]}}
    assert profiles.selects_every_buy_task(changed) is False
    assert profiles.selects_every_buy_task({**shopping, "id": "p1"}) is False


def test_the_old_filter_key_of_another_profile_keeps_its_meaning() -> None:
    raw = {"id": "p1", "filter": {"exclude_shopping": False}}
    assert profiles.normalize_profile(raw)["filter"]["buy_tasks"] == "include"
    raw = {"id": ID, "filter": {"buy_tasks": "include"}}
    assert profiles.normalize_profile(raw)["filter"]["buy_tasks"] == "include"


def test_the_old_filter_key_on_the_shopping_profile_leaves_buy_tasks_out() -> None:
    raw = {"id": ID, "filter": {"exclude_shopping": True}}
    assert profiles.normalize_profile(raw)["filter"]["buy_tasks"] == "exclude"
    raw = {"id": ID, "filter": {"exclude_shopping": False}}
    assert profiles.normalize_profile(raw)["filter"]["buy_tasks"] == "only"
