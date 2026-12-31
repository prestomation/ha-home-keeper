"""Each writer of the stock fires the same event for 1 crossing, and an import none."""

from __future__ import annotations

from typing import Any

import pytest
from homeassistant.core import Event, HomeAssistant

from custom_components.home_keeper.const import DOMAIN

from .conftest import coordinator

STOCK_EVENTS = ("part_low_stock", "part_out_of_stock", "part_restocked")


@pytest.fixture
def hk_store() -> dict[str, Any]:
    return {"tasks": {}, "assets": {}}


class _Home:
    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self.events: list[tuple[str, Any]] = []
        for name in STOCK_EVENTS:
            hass.bus.async_listen(f"{DOMAIN}_{name}", self._record)

    def _record(self, event: Event) -> None:
        name = event.event_type.removeprefix(f"{DOMAIN}_")
        self.events.append((name, event.data["stock"]))

    async def call(self, service: str, **data: Any) -> Any:
        response = service == "import_data"
        result = await self.hass.services.async_call(
            DOMAIN, service, data, blocking=True, return_response=response
        )
        await self.hass.async_block_till_done()
        return result

    @property
    def asset(self) -> dict[str, Any]:
        return coordinator(self.hass).store.list_assets()[0]

    @property
    def part(self) -> dict[str, Any]:
        return self.asset["parts"][0]

    def parts(self, **fields: Any) -> list[dict[str, Any]]:
        kept = {k: self.part[k] for k in ("id", "name", "type", "create_buy_task")}
        counts = {k: self.part[k] for k in ("stock", "reorder_at")}
        return [{**kept, **counts, **fields}]

    async def edit(self, **fields: Any) -> None:
        await self.call(
            "update_asset", asset_id=self.asset["id"], parts=self.parts(**fields)
        )

    @property
    def reminders(self) -> list[dict[str, Any]]:
        tasks = coordinator(self.hass).store.list_tasks()
        return [
            t for t in tasks if (t.get("source") or {}).get("buy") and t["next_due"]
        ]


@pytest.fixture
async def home(hass: HomeAssistant, hk: Any) -> _Home:
    home = _Home(hass)
    part = {"name": "Salt", "type": "consumable", "stock": 3, "reorder_at": 1}
    await home.call(
        "add_asset", name="Softener", parts=[{**part, "create_buy_task": True}]
    )
    assert home.events == []
    return home


async def test_a_form_edit_fires_1_event_for_each_crossing(home: _Home) -> None:
    await home.edit(stock=1)
    await home.edit(stock=1, name="Salt block")
    await home.edit(stock=0)
    await home.edit(stock=5)
    assert home.events == [
        ("part_low_stock", 1),
        ("part_out_of_stock", 0),
        ("part_restocked", 5),
    ]


async def test_a_changed_reorder_number_fires(home: _Home) -> None:
    await home.edit(reorder_at=3)
    await home.edit(reorder_at=1)
    assert home.events == [("part_low_stock", 3), ("part_restocked", 3)]


async def test_the_stock_service_still_fires_1_time(home: _Home) -> None:
    for delta in (-2, -1, 4):
        await home.call(
            "adjust_part_stock",
            asset_id=home.asset["id"],
            part_id=home.part["id"],
            delta=delta,
        )
    assert [name for name, _stock in home.events] == list(STOCK_EVENTS)


async def test_an_import_fires_no_stock_event(home: _Home) -> None:
    store = coordinator(home.hass).store
    exported = await home.hass.services.async_call(
        DOMAIN, "export_data", {}, blocking=True, return_response=True
    )
    await home.edit(stock=0)
    home.events.clear()
    await home.call("import_data", document=exported.get("document", exported))
    assert store.list_assets()[0]["parts"][0]["stock"] == 3
    assert home.events == []


async def test_a_new_reminder_comes_when_a_low_part_gets_lower(home: _Home) -> None:
    await home.edit(stock=0, reorder_at=2)
    (first,) = home.reminders
    await home.call("complete_task", task_id=first["id"])
    assert home.part["stock"] == 1
    assert home.reminders == []
    await home.edit(stock=0)
    (second,) = home.reminders
    assert second["id"] != first["id"]


async def test_a_done_with_no_reorder_number_does_not_stop_the_pass(
    home: _Home,
) -> None:
    """The user clears the number, completes the task and sets the number again.

    The 3 changes come before a pass, so the store writes them with no refresh.
    """
    await home.edit(stock=0)
    (task,) = home.reminders
    store = coordinator(home.hass).store
    asset_id = home.asset["id"]
    await store.update_asset(asset_id, {"parts": home.parts(reorder_at=None)})
    await store.complete_task(task["id"])
    await store.update_asset(asset_id, {"parts": home.parts(reorder_at=3)})
    await home.edit(name="Salt block")
    assert home.reminders == []
    await home.edit(stock=0)
    (new,) = home.reminders
    assert new["id"] != task["id"]
