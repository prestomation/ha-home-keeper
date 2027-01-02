"""Each way into Home Keeper waits in each step of a real entry reload."""

from __future__ import annotations

import asyncio
import zipfile
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from unittest.mock import patch

import pytest
from aiohttp import MultipartWriter, payload
from homeassistant.config_entries import ConfigEntryDisabler, ConfigEntryState
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.setup import async_setup_component
from pytest_homeassistant.common import MockConfigEntry, async_capture_events

from custom_components.home_keeper import (
    companions,
    manuals,
    transfer_http,
    transfer_runner,
    websocket_api,
)
from custom_components.home_keeper.coordinator import (
    entry_is_reloading,
    find_coordinator,
)
from custom_components.home_keeper.store import HomeKeeperStore

from .conftest import LoopSteps


async def test_a_reload_counts_as_reloading_in_each_step(
    hass: HomeAssistant, hk
) -> None:
    """No step of a reload looks like an entry that does not come back.

    The states come from Home Assistant, so a state that it adds fails here.
    """
    entry = hass.config_entries.async_entries("home_keeper")[0]
    seen: dict[ConfigEntryState, bool] = {}

    @callback
    def record() -> None:
        seen[entry.state] = entry_is_reloading(hass)

    entry.async_on_state_change(record)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()

    assert seen.pop(ConfigEntryState.LOADED) is False
    assert ConfigEntryState.UNLOAD_IN_PROGRESS in seen
    assert ConfigEntryState.SETUP_IN_PROGRESS in seen
    assert all(seen.values()), seen
    assert find_coordinator(hass) is not None


async def test_a_service_call_in_each_step_of_a_reload_gets_its_answer(
    hass: HomeAssistant, hk
) -> None:
    """Home Assistant reloads the entry 30 s after a person enables an entity.

    An automation that calls a service at that moment must not stop with an error.
    """
    entry = hass.config_entries.async_entries("home_keeper")[0]
    calls: dict[ConfigEntryState, asyncio.Task] = {}

    async def add(name: str) -> dict:
        return await hass.services.async_call(
            "home_keeper",
            "add_task",
            {
                "name": name,
                "recurrence_type": "floating",
                "interval": 1,
                "unit": "months",
            },
            blocking=True,
            return_response=True,
        )

    @callback
    def call() -> None:
        if entry.state is not ConfigEntryState.LOADED:
            calls[entry.state] = hass.async_create_task(add(entry.state.value))

    entry.async_on_state_change(call)
    assert await hass.config_entries.async_reload(entry.entry_id)
    added = await asyncio.gather(*calls.values())

    assert {
        ConfigEntryState.UNLOAD_IN_PROGRESS,
        ConfigEntryState.SETUP_IN_PROGRESS,
    } <= set(calls)
    # The new store holds each task, so no call wrote to the store that closed.
    coord = find_coordinator(hass)
    assert coord is not None
    assert {a["task_id"] for a in added} <= set(coord.store.get_tasks())


async def test_a_service_call_with_a_disabled_entry_fails_at_once(
    hass: HomeAssistant, hk
) -> None:
    """A disabled entry does not come back in a moment, so there is no wait."""
    entry = hass.config_entries.async_entries("home_keeper")[0]
    await hass.config_entries.async_set_disabled_by(
        entry.entry_id, ConfigEntryDisabler.USER
    )
    async with asyncio.timeout(1):
        with pytest.raises(HomeAssistantError) as err:
            await hass.services.async_call(
                "home_keeper", "list_tasks", {}, blocking=True, return_response=True
            )
    assert err.value.translation_key == "integration_not_loaded"


@pytest.mark.parametrize(
    "lookup",
    [
        manuals._coordinator_after_reload,
        transfer_http._coordinator,
        websocket_api._coordinator,
    ],
    ids=["files", "transfer", "websocket"],
)
async def test_each_lookup_of_a_view_or_a_command_waits_for_the_reload(
    hass: HomeAssistant, hk, lookup
) -> None:
    """A tap in the panel and an upload work in the gap, as a service call does."""
    entry = hass.config_entries.async_entries("home_keeper")[0]
    lookups: list[asyncio.Task] = []

    @callback
    def look() -> None:
        if entry.state is not ConfigEntryState.LOADED:
            lookups.append(hass.async_create_task(lookup(hass)))

    entry.async_on_state_change(look)
    assert await hass.config_entries.async_reload(entry.entry_id)
    found = await asyncio.gather(*lookups)

    assert len(found) >= 2
    assert set(found) == {find_coordinator(hass)}


async def test_a_companion_that_registers_during_the_setup_is_not_new(
    hass: HomeAssistant, hk
) -> None:
    """Home Keeper asks the companions to register while it sets up.

    The answer must arrive in the setup. After it, the registry is live, and the event
    ``home_keeper_companion_connected`` would run the automations of the user.
    """
    MockConfigEntry(domain="acme_glue").add_to_hass(hass)
    entry = hass.config_entries.async_entries("home_keeper")[0]
    assert await hass.config_entries.async_unload(entry.entry_id)
    hass.data.pop(companions.DATA_COMPANIONS, None)
    connected = async_capture_events(hass, "home_keeper_companion_connected")
    states: list[ConfigEntryState] = []

    async def register(_event: Event) -> None:
        await hass.services.async_call(
            "home_keeper",
            "register_companion",
            {"domain": "acme_glue", "name": "Acme"},
            blocking=True,
        )
        states.append(entry.state)

    hass.bus.async_listen("home_keeper_register_companions", register)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert states == [ConfigEntryState.SETUP_IN_PROGRESS]
    assert connected == []


# The fixture ``hk`` replaces these 2 functions, so keep the real ones.
REGISTER_FILES = manuals.async_register_http
REGISTER_TRANSFER = transfer_http.async_register_http


@pytest.fixture
async def http(
    hass: HomeAssistant, hk, loop_steps: LoopSteps, tmp_path: Path
) -> AsyncIterator[None]:
    """The real HTTP server with the views, in place of the fake of ``hk``."""
    set.remove(hass.config.components, "http")
    assert await async_setup_component(hass, "http", {})
    assert await async_setup_component(hass, "websocket_api", {})
    REGISTER_FILES(hass)
    REGISTER_TRANSFER(hass)
    with patch.object(hass.config, "config_dir", str(tmp_path)):
        await loop_steps.start_over()
        yield


async def test_a_websocket_command_during_a_reload_gets_its_answer(
    hass: HomeAssistant, hk, http: None, hass_ws_client
) -> None:
    """A real command, so it goes through the wrapper of each command."""
    entry = hass.config_entries.async_entries("home_keeper")[0]
    client = await hass_ws_client(hass)
    loading, go_on = asyncio.Event(), asyncio.Event()
    load = HomeKeeperStore.load

    async def slow_load(self: HomeKeeperStore) -> None:
        loading.set()
        await go_on.wait()
        await load(self)

    with patch.object(HomeKeeperStore, "load", slow_load):
        reload = hass.async_create_task(
            hass.config_entries.async_reload(entry.entry_id)
        )
        await loading.wait()
        assert find_coordinator(hass) is None
        await client.send_json_auto_id({"type": "home_keeper/get_tasks"})
        answer = asyncio.ensure_future(client.receive_json())
        # Without the wait, the error comes in this time.
        await asyncio.wait([answer], timeout=0.2)
        assert not answer.done(), answer.result()
        go_on.set()
        assert await reload
    message = await answer
    assert message["success"], message
    assert message["result"]["tasks"]


PDF = b"%PDF-1.4\n" + b"x" * 64
PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010802000000907753de"
    "0000000c49444154789c63f8cfc0000003010100c9fe92ef0000000049454e44ae426082"
)
YAML = b"home_keeper: {format: 1}\ntasks:\n  - name: Sweep the chimney\n"
NEW_ID = "3f2c8a1e-5b6d-4c7e-8f90-a1b2c3d4e5f6"


def _names(hass: HomeAssistant) -> dict[str, list[str]]:
    """What the loaded store holds after the uploads, by the kind of the upload."""
    coord = find_coordinator(hass)
    assert coord is not None
    assets = coord.store.get_assets().values()
    tasks = coord.store.get_tasks().values()
    return {
        "document": [d["filename"] for a in assets for d in a.get("documents") or []],
        "part": [
            p["file_name"] for a in assets for p in a["parts"] if p.get("file_name")
        ],
        "photo": [p["filename"] for t in tasks for p in t.get("photos") or []],
        "import": [t["name"] for t in tasks if t["name"] == "Sweep the chimney"],
    }


@pytest.mark.parametrize(
    ("kind", "filename", "data"),
    [
        ("document", "a.pdf", PDF),
        ("part", "a.pdf", PDF),
        ("photo", "a.png", PNG),
        ("import", "Sweep the chimney", YAML),
    ],
)
async def test_an_upload_that_spans_a_reload_lands_in_the_new_store(
    hass: HomeAssistant,
    hk,
    http: None,
    hass_client: Callable,
    kind: str,
    filename: str,
    data: bytes,
) -> None:
    """The reload comes after the first half of the file."""
    old = find_coordinator(hass)
    assert old is not None
    asset = next(iter(old.store.get_assets().values()))
    task = next(iter(old.store.get_tasks().values()))
    part_id = asset["parts"][0]["id"]
    url = {
        "document": f"{manuals.DOCUMENT_URL_PREFIX}/{asset['id']}/{NEW_ID}",
        "part": f"{manuals.PART_FILE_URL_PREFIX}/{asset['id']}/{part_id}",
        "photo": f"{manuals.TASK_PHOTO_URL_PREFIX}/{task['id']}/{NEW_ID}",
        "import": transfer_http.IMPORT_UPLOAD_URL,
    }[kind]
    entry = hass.config_entries.async_entries("home_keeper")[0]

    async def body() -> AsyncIterator[bytes]:
        yield data[:20]
        await asyncio.sleep(0.1)  # the view is in the body now
        assert await hass.config_entries.async_reload(entry.entry_id)
        yield data[20:]

    form = MultipartWriter("form-data")
    part = payload.AsyncIterablePayload(body())
    part.set_content_disposition("form-data", name="file", filename=filename)
    form.append_payload(part)
    client = await hass_client()
    answer = await client.post(url, data=form)

    assert answer.status == 200, await answer.text()
    assert find_coordinator(hass) is not old
    assert _names(hass)[kind] == [filename]
    # The record is on the disk too, so the next load has it.
    assert await hass.config_entries.async_reload(entry.entry_id)
    assert _names(hass)[kind] == [filename]


BUNDLE_YAML = """
home_keeper: {format: 1}
appliances:
  - {id: 0b0e3b1a-0000-4000-8000-000000000001, name: Furnace, kind: virtual}
tasks:
  - {name: Sweep the chimney, appliance: Furnace}
files:
  - path: files/home_keeper/manual.pdf
    kind: document
    appliance: 0b0e3b1a-0000-4000-8000-000000000001
    id: 0b0e3b1a-0000-4000-8000-000000000002
    name: Manual
"""


@pytest.mark.parametrize("step", ["_async_apply_tasks", "_async_apply_file"])
async def test_a_bundle_import_that_spans_a_reload_is_complete(
    hass: HomeAssistant, hk, tmp_path: Path, step: str
) -> None:
    """The reload comes between the appliances and the tasks, or before the file."""
    entry = hass.config_entries.async_entries("home_keeper")[0]
    original = getattr(transfer_runner, step)
    reloads: list[bool] = []

    async def reload_first(*args, **kwargs):
        if not reloads:
            reloads.append(await hass.config_entries.async_reload(entry.entry_id))
        return await original(*args, **kwargs)

    def write_bundle() -> Path:
        path = tmp_path / "home.zip"
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("home_keeper.yaml", BUNDLE_YAML)
            archive.writestr("files/home_keeper/manual.pdf", PDF)
        return path

    path = await hass.async_add_executor_job(write_bundle)
    with (
        patch.object(hass.config, "config_dir", str(tmp_path)),
        patch.object(transfer_runner, step, reload_first),
    ):
        report = await transfer_runner.async_import_bundle(
            hass, find_coordinator(hass), path, {}
        )
    assert reloads == [True]
    assert report["ok"] is True, report["problems"]
    assert report["partial"] is False

    def stored_files() -> list[str]:
        root = tmp_path / "home_keeper" / "documents"
        return [f.name for f in root.rglob("*") if f.is_file()]

    files = await hass.async_add_executor_job(stored_files)
    for _ in range(2):
        coord = find_coordinator(hass)
        assert coord is not None
        (asset,) = (a for a in coord.store.list_assets() if a["name"] == "Furnace")
        (task,) = (
            t for t in coord.store.list_tasks() if t["name"] == "Sweep the chimney"
        )
        assert asset["device_id"] and task["device_id"] == asset["device_id"]
        assert files == [f"{d['id']}__{d['filename']}" for d in asset["documents"]]
        # Then the same again from the disk.
        assert await hass.config_entries.async_reload(entry.entry_id)
