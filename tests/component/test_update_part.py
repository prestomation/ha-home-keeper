"""``home_keeper.update_part`` on the real integration.

The service changes the fields in the call and no other, and it has the effects of an
edit of the full part list.
"""

from __future__ import annotations

import copy
from datetime import UTC, datetime
from typing import Any

import pytest
import voluptuous as vol
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.exceptions import ServiceValidationError

import custom_components.home_keeper as integration
from custom_components.home_keeper import assets, reconcile
from custom_components.home_keeper.const import DOMAIN

from .conftest import coordinator

NAME = "Coffee machine"
STOCK_SUFFIXES = ("low_stock", "out_of_stock", "restocked")
PARTS = [
    {
        "name": "Descaler",
        "type": "wear",
        "replace_interval": 3,
        "replace_unit": "uses",
        "stock": 2,
        "reorder_at": 1,
        "create_buy_task": True,
        "notes": "1 bottle for each run",
    },
    {"name": "Water filter", "type": "wear", "vendor": "Philips"},
]


async def _call(hass: HomeAssistant, service: str, data: dict[str, Any]) -> None:
    await hass.services.async_call(DOMAIN, service, data, blocking=True)


async def _machine(hass: HomeAssistant) -> None:
    await _call(hass, "add_asset", {"name": NAME, "parts": copy.deepcopy(PARTS)})


def _parts(hass: HomeAssistant) -> dict[str, dict[str, Any]]:
    [asset] = [
        a for a in coordinator(hass).store.list_assets() if a.get("name") == NAME
    ]
    return copy.deepcopy({part["name"]: part for part in asset["parts"]})


def _task(hass: HomeAssistant, name: str) -> dict[str, Any] | None:
    return next(
        (t for t in coordinator(hass).store.list_tasks() if t["name"] == name), None
    )


def _events(hass: HomeAssistant) -> list[tuple[str, dict[str, Any]]]:
    seen: list[tuple[str, dict[str, Any]]] = []

    @callback
    def listen(event: Event) -> None:
        if event.event_type.startswith("home_keeper_"):
            seen.append((event.event_type, dict(event.data)))

    hass.bus.async_listen("*", listen)
    return seen


async def test_the_other_fields_and_parts_stay(hass: HomeAssistant, hk):
    await _machine(hass)
    before = _parts(hass)
    seen = _events(hass)
    await _call(
        hass,
        "update_part",
        {"asset_id": NAME, "part_id": "descaler", "replace_interval": 70},
    )
    after = _parts(hass)
    assert after["Descaler"] == {**before["Descaler"], "replace_interval": 70}
    assert after["Water filter"] == before["Water filter"]
    [(event, data)] = seen
    assert event == "home_keeper_asset_updated"
    assert data["changed_fields"] == ["parts"]


async def test_an_id_works_too_and_a_repeat_writes_nothing(hass: HomeAssistant, hk):
    await _machine(hass)
    store = coordinator(hass).store
    [asset_id] = [a["id"] for a in store.list_assets() if a.get("name") == NAME]
    call = {
        "asset_id": asset_id,
        "part_id": _parts(hass)["Water filter"]["id"],
        "vendor": "Brita",
    }
    await _call(hass, "update_part", call)
    assert _parts(hass)["Water filter"]["vendor"] == "Brita"
    seen = _events(hass)
    await _call(hass, "update_part", call)
    assert seen == []


async def test_a_new_interval_makes_the_tasks_and_a_cleared_one_stops_them(
    hass: HomeAssistant, hk
):
    await _machine(hass)
    name = f"Replace Water filter ({NAME})"
    part = {"asset_id": NAME, "part_id": "Water filter"}
    assert _task(hass, name) is None
    await _call(
        hass, "update_part", {**part, "replace_interval": 2, "replace_unit": "months"}
    )
    task = _task(hass, name)
    assert task is not None
    assert (task["interval"], task["unit"]) == (2, "months")
    await _call(hass, "update_part", {**part, "replace_interval": None})
    task = _task(hass, name)
    assert task is None or not task["enabled"]
    assert _parts(hass)["Water filter"]["replace_unit"] is None


async def test_a_cleared_date_leaves_the_dates_of_the_task(hass: HomeAssistant, hk):
    """No date is no evidence of a new one. The guide and the field text say this."""
    await _machine(hass)
    part = {"asset_id": NAME, "part_id": "Water filter"}
    data = {"replace_interval": 6, "replace_unit": "months"}
    await _call(hass, "update_part", {**part, **data, "last_replaced": "2026-01-01"})
    before = _task(hass, f"Replace Water filter ({NAME})")
    assert before is not None
    assert before["last_completed"].startswith("2026-01-01")
    await _call(hass, "update_part", {**part, "last_replaced": ""})
    assert _parts(hass)["Water filter"]["last_replaced"] is None
    assert _task(hass, f"Replace Water filter ({NAME})") == before


async def test_a_cleared_date_moves_the_time_limit_of_a_counted_part(
    hass: HomeAssistant, hk
):
    """A task with no completion and no skip: the limit starts at its creation."""
    await _machine(hass)
    part = {"asset_id": NAME, "part_id": "Descaler"}
    limit = {"replace_also_every": {"interval": 12, "unit": "months"}}
    await _call(hass, "update_part", {**part, **limit, "last_replaced": "2020-01-01"})
    await hass.async_block_till_done()
    task = _task(hass, f"Replace Descaler ({NAME})")
    assert task is not None
    stored = _parts(hass)["Descaler"]
    due = reconcile.replacement_backstop_due(stored, task, tz=UTC)
    assert due is not None
    assert due.year == 2021
    await _call(hass, "update_part", {**part, "last_replaced": None})
    task = _task(hass, f"Replace Descaler ({NAME})")
    assert task is not None
    due = reconcile.replacement_backstop_due(_parts(hass)["Descaler"], task, tz=UTC)
    assert due is not None
    assert due.year == datetime.fromisoformat(task["created"]).year + 1
    assert task["next_due"] is None


@pytest.mark.parametrize("action", ["complete", "skip"])
async def test_a_cleared_date_keeps_the_time_limit_of_a_part_with_a_history(
    hass: HomeAssistant, hk, action: str
):
    """The limit starts at the last completion or skip, not at the creation."""
    await _machine(hass)
    part = {"asset_id": NAME, "part_id": "Descaler"}
    limit = {"replace_also_every": {"interval": 12, "unit": "months"}}
    await _call(hass, "update_part", {**part, **limit, "last_replaced": "2020-01-01"})
    name = f"Replace Descaler ({NAME})"
    task = _task(hass, name)
    assert task is not None
    created = datetime(2021, 6, 1, tzinfo=UTC)
    coordinator(hass).store.get_tasks()[task["id"]]["created"] = created.isoformat()
    await _call(hass, f"{action}_task", {"task_id": name})
    task = _task(hass, name)
    assert task is not None
    before = reconcile.replacement_backstop_due(_parts(hass)["Descaler"], task, tz=UTC)
    assert before is not None
    assert task["created"] == created.isoformat()
    assert before.year > 2022
    await _call(hass, "update_part", {**part, "last_replaced": None})
    assert _parts(hass)["Descaler"]["last_replaced"] is None
    task = _task(hass, name)
    assert task is not None
    after = reconcile.replacement_backstop_due(_parts(hass)["Descaler"], task, tz=UTC)
    assert after == before


async def test_a_low_stock_makes_the_buy_task(hass: HomeAssistant, hk):
    await _machine(hass)
    part = {"asset_id": NAME, "part_id": "Descaler"}
    assert _task(hass, "Buy Descaler") is None
    await _call(hass, "update_part", {**part, "stock": 1})
    assert _task(hass, "Buy Descaler") is not None
    await _call(hass, "update_part", {**part, "stock": ""})
    assert _task(hass, "Buy Descaler") is None
    assert _parts(hass)["Descaler"]["stock"] is None


@pytest.mark.parametrize(
    ("first", "change", "events"),
    [
        ({}, {"stock": 1}, ["low_stock"]),
        ({}, {"stock": 0}, ["out_of_stock"]),
        ({"stock": 0}, {"stock": 5}, ["restocked"]),
        ({}, {"reorder_at": 2}, ["low_stock"]),
        ({}, {"reorder_at": 0}, []),
        ({}, {"stock": 3}, []),
        ({}, {"stock": ""}, []),
        ({}, {"notes": "New"}, []),
    ],
)
async def test_a_stock_change_fires_the_stock_event(
    hass: HomeAssistant, hk, first, change, events
):
    """Each writer of ``stock`` or ``reorder_at`` fires the crossing 1 time."""
    await _machine(hass)
    part = {"asset_id": NAME, "part_id": "Descaler"}
    if first:
        await _call(hass, "update_part", {**part, **first})
    seen = _events(hass)
    await _call(hass, "update_part", {**part, **change})
    stock = [(name, data) for name, data in seen if name.endswith(STOCK_SUFFIXES)]
    assert [name for name, _ in stock] == [f"home_keeper_part_{e}" for e in events]
    for _, data in stock:
        assert data["part_id"] == _parts(hass)["Descaler"]["id"]


@pytest.mark.parametrize(
    ("data", "key"),
    [
        ({"asset_id": NAME, "part_id": "Nope", "stock": 1}, "unknown_part"),
        ({"asset_id": "Nope", "part_id": "Descaler", "stock": 1}, "unknown_part"),
        ({"asset_id": NAME, "part_id": "Descaler", "name": ""}, "invalid_asset"),
        ({"asset_id": NAME, "part_id": "Descaler", "stock": -1}, "invalid_asset"),
        (
            {"asset_id": NAME, "part_id": "Water filter", "replace_unit": "days"},
            "part_value_not_used",
        ),
    ],
)
async def test_a_bad_call_raises_a_localized_error(hass: HomeAssistant, hk, data, key):
    await _machine(hass)
    before = _parts(hass)
    with pytest.raises(ServiceValidationError) as err:
        await _call(hass, "update_part", data)
    assert err.value.translation_key == key
    assert _parts(hass) == before


# ── 1 list of part fields for both services ──────────────────────────────────
def _fields(schema: Any) -> set[str]:
    return {str(field) for field in schema.schema}


def test_a_part_field_is_in_both_services_and_in_the_model():
    """A new part field must work in ``update_asset`` and in ``update_part``.

    ``update_part`` takes its fields from ``_PART_SCHEMA``, so this fails when the
    model has a field that neither takes, or when an exclusion has no reason.
    """
    listed = _fields(integration._PART_SCHEMA)
    single = _fields(integration.UPDATE_PART_SCHEMA) - {"asset_id", "part_id"}
    excluded = integration._UPDATE_PART_EXCLUDED
    assert single == listed - set(excluded)
    assert all(reason.strip() for reason in excluded.values())
    assert set(excluded) <= listed
    assert single == {*assets.PART_USER_KEYS, *assets.PART_OWNER_KEYS} - set(excluded)


@pytest.mark.parametrize("empty", [None, ""])
def test_every_field_accepts_an_empty_value(empty):
    fields = _fields(integration.UPDATE_PART_SCHEMA) - {"asset_id", "part_id"}
    data = {"asset_id": "a", "part_id": "p", **dict.fromkeys(fields, empty)}
    assert integration.UPDATE_PART_SCHEMA(data) == data


def test_a_real_value_still_goes_through_its_own_check():
    base = {"asset_id": "a", "part_id": "p"}
    schema = integration.UPDATE_PART_SCHEMA
    assert schema({**base, "stock": "2.5"})["stock"] == 2.5
    assert schema({**base, "create_buy_task": "on"})["create_buy_task"] is True
    for bad in ({"stock": "many"}, {"file_name": "a.pdf"}, {"carried_uses": 3}):
        with pytest.raises(vol.Invalid):
            schema({**base, **bad})
