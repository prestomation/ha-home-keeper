"""Files that go into an appliance: an upload, and a file of the media folders (#585).

An upload runs in a real aiohttp server and a media file goes through the real media
source, both with the real store and the real disk. ``tests/unit/test_documents.py`` has
the property tests for the names and the paths.
"""

from __future__ import annotations

import asyncio
import io
import json
import logging
import os
import random
import threading
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from contextlib import ExitStack, contextmanager, suppress
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from aiohttp import ClientResponse, FormData, web
from aiohttp.test_utils import TestClient, TestServer
from homeassistant.components.http.auth import async_setup_auth
from homeassistant.components.media_source import PlayMedia
from homeassistant.components.websocket_api.connection import ActiveConnection
from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import ServiceValidationError, Unauthorized
from homeassistant.helpers.http import KEY_HASS
from homeassistant.setup import async_setup_component
from PIL import Image
from pytest_homeassistant.common import MockUser, async_capture_events

from custom_components.home_keeper import manuals, task_photos, transfer_runner
from custom_components.home_keeper.const import DOMAIN
from custom_components.home_keeper.transfer_bundle import FileAction, FilesPlan

from .conftest import coordinator

PDF = b"%PDF-1.7\n" + b"x" * 500
BOILER = "media-source://media_source/local/manuals/boiler.pdf"


@pytest.fixture(autouse=True)
def config_folder(hass: HomeAssistant, tmp_path: Path) -> None:
    """A config folder of this test only."""
    hass.config.config_dir = str(tmp_path)


@pytest.fixture
async def client(
    hass: HomeAssistant, hk, socket_enabled: None, hass_access_token: str
) -> AsyncIterator[TestClient]:
    """An HTTP client of an admin, against the document routes."""
    app = web.Application()
    app[KEY_HASS] = hass
    await async_setup_auth(hass, app)
    for view in (
        manuals.HomeKeeperDocumentView(),
        manuals.HomeKeeperPartFileView(),
        manuals.HomeKeeperTaskPhotoView(),
    ):
        view.register(hass, app, app.router)
    headers = {"Authorization": f"Bearer {hass_access_token}"}
    async with TestClient(TestServer(app), headers=headers) as test_client:
        yield test_client


@pytest.fixture
async def media(hass: HomeAssistant, hk, tmp_path: Path) -> Path:
    """The media folder ``local``, with 1 manual in it."""
    folder = tmp_path / "media"
    (folder / "manuals").mkdir(parents=True)
    (folder / "manuals" / "boiler.pdf").write_bytes(PDF)
    hass.config.media_dirs = {"local": str(folder)}
    assert await async_setup_component(hass, "media_source", {})
    return folder


def _asset(hass: HomeAssistant) -> dict[str, Any]:
    return coordinator(hass).store.list_assets()[0]


def _files_under(root: Path) -> list[Path]:
    return sorted(p for p in root.rglob("*") if p.is_file())


def _files(hass: HomeAssistant) -> list[str]:
    """Each stored file, and each temp file that an upload left behind."""
    root = Path(hass.config.path(manuals.MANUALS_SUBDIR))
    return [str(p.relative_to(root)) for p in _files_under(root)]


async def _until(condition: Callable[[], bool]) -> None:
    async with asyncio.timeout(5):
        while not condition():  # noqa: ASYNC110 - the disk has no event
            await asyncio.sleep(0.01)


def _url(hass: HomeAssistant, *, to_part: bool = False) -> str:
    asset = _asset(hass)
    if to_part:
        return manuals.part_file_path(asset["id"], asset["parts"][0]["id"])
    return manuals.document_path(asset["id"], "new")


def _form(data: Any = PDF, filename: str = "manual.pdf") -> FormData:
    form = FormData()
    form.add_field("file", data, filename=filename)
    return form


async def _post_and_pause(
    client: TestClient, url: str, in_the_body: Callable[[], Awaitable[Any]]
) -> ClientResponse:
    """Upload, and run *in_the_body* after the first bytes are on the server."""
    ready, go = asyncio.Event(), asyncio.Event()

    async def _body() -> AsyncIterator[bytes]:
        yield PDF
        ready.set()
        await go.wait()
        yield b"tail"

    upload = asyncio.ensure_future(client.post(url, data=_form(_body())))
    await ready.wait()
    await asyncio.sleep(0.05)
    await in_the_body()
    go.set()
    return await upload


def _links(count: int) -> list[dict[str, str]]:
    link = {"kind": "link", "name": "n", "url": "https://e.com"}
    return [{"id": str(i), **link} for i in range(count)]


@contextmanager
def _body_must_stay_unread() -> Iterator[None]:
    """A client with a large file gets the error at once."""
    with patch.object(manuals, "_stream_to_temp") as read:
        yield
    read.assert_not_called()


# ── an upload ───────────────────────────────────────────────────────────────
async def test_an_upload_stores_a_document(hass: HomeAssistant, client) -> None:
    response = await client.post(_url(hass), data=_form())
    assert response.status == 200
    document = (await response.json())["document"]
    assert document["name"] == "manual.pdf"
    assert _asset(hass)["documents"] == [document]
    assert _files(hass) == [f"{_asset(hass)['id']}/{document['id']}__manual.pdf"]


async def test_a_full_appliance_takes_no_upload(hass: HomeAssistant, client) -> None:
    _asset(hass)["documents"] = _links(50)
    with _body_must_stay_unread():
        response = await client.post(_url(hass), data=_form())
    assert response.status == 400
    assert "50 documents" in (await response.json())["message"]
    # The limit is for the documents of the appliance, not for the file of a part.
    response = await client.post(_url(hass, to_part=True), data=_form())
    assert response.status == 200


@pytest.mark.parametrize("gone", ["appliance", "part"])
async def test_an_upload_to_an_unknown_target_reads_no_body(
    hass: HomeAssistant, client, gone: str
) -> None:
    asset = _asset(hass)
    ids = ("x", "x") if gone == "appliance" else (asset["id"], "x")
    with _body_must_stay_unread():
        response = await client.post(manuals.part_file_path(*ids), data=_form())
    assert response.status == 404
    message = (await response.json())["message"].lower()
    assert ("part" in message) is (gone == "part")


async def test_an_appliance_that_fills_up_during_the_upload(
    hass: HomeAssistant, client
) -> None:
    async def _fill() -> None:
        _asset(hass)["documents"] = _links(50)

    response = await _post_and_pause(client, _url(hass), _fill)
    assert response.status == 400
    assert len(_asset(hass)["documents"]) == 50
    assert _files(hass) == []


async def test_2_uploads_to_1_part_leave_1_file(hass: HomeAssistant, client) -> None:
    """Without the lock, both find the part empty and no record names the first file."""
    real = manuals.async_store_part_file
    started = 0

    async def _slow_store(*args: Any) -> None:
        nonlocal started
        started += 1
        await asyncio.sleep(0.2)
        await real(*args)

    with patch.object(manuals, "async_store_part_file", _slow_store):
        responses = await asyncio.gather(
            *(
                client.post(_url(hass, to_part=True), data=_form(filename=f"{i}.pdf"))
                for i in range(2)
            )
        )
    assert [response.status for response in responses] == [200, 200]
    assert started == 2
    [stored] = _files(hass)
    assert stored.endswith(f"__{_asset(hass)['parts'][0]['file_name']}")


async def test_an_upload_waits_for_the_delete_of_the_old_file(
    hass: HomeAssistant, client
) -> None:
    """The delete of a file must not take a new file with the same name."""
    part_id = _asset(hass)["parts"][0]["id"]
    url = _url(hass, to_part=True)
    assert (await client.post(url, data=_form())).status == 200
    deleting = asyncio.Event()
    real = manuals.async_delete_part_file

    async def _slow_delete(*args: Any) -> None:
        deleting.set()
        await asyncio.sleep(0.2)
        await real(*args)

    with patch.object(manuals, "async_delete_part_file", _slow_delete):
        delete = asyncio.ensure_future(
            hass.services.async_call(
                DOMAIN,
                "remove_part_file",
                {"asset_id": _asset(hass)["id"], "part_id": part_id},
                blocking=True,
            )
        )
        await deleting.wait()
        response = await client.post(url, data=_form(PDF + b"new"))
        await delete
    assert response.status == 200
    assert _asset(hass)["parts"][0]["file_name"] == "manual.pdf"
    [path] = _files_under(Path(hass.config.path(manuals.MANUALS_SUBDIR)))
    assert await hass.async_add_executor_job(path.read_bytes) == PDF + b"new"


@pytest.mark.parametrize("to_part", [False, True])
async def test_a_target_that_is_deleted_during_the_upload(
    hass: HomeAssistant, client, to_part: bool
) -> None:
    store, asset_id = coordinator(hass).store, _asset(hass)["id"]
    response = await _post_and_pause(
        client, _url(hass, to_part=to_part), lambda: store.delete_asset(asset_id)
    )
    assert response.status == 400
    assert _files(hass) == []


@pytest.mark.parametrize("to_part", [False, True])
async def test_an_upload_waits_for_the_save_of_a_removal(
    hass: HomeAssistant, client, to_part: bool
) -> None:
    """The removal must not delete a new file with the same id and name."""
    item_id = _asset(hass)["parts"][0]["id"] if to_part else str(uuid.uuid4())
    path = manuals.part_file_path if to_part else manuals.document_path
    url = path(_asset(hass)["id"], item_id)
    assert (await client.post(url, data=_form())).status == 200
    store, saving, go = coordinator(hass).store, asyncio.Event(), asyncio.Event()
    real = store._save

    async def _slow_save() -> None:
        saving.set()
        await go.wait()
        await real()

    with patch.object(store, "_save", _slow_save):
        removal = asyncio.ensure_future(_remove(hass, to_part))
        await saving.wait()
        upload = asyncio.ensure_future(client.post(url, data=_form(PDF + b"new")))
        await asyncio.sleep(0.2)
        go.set()
        await removal
        response = await upload
    assert response.status == 200
    stored = (await response.json())["part" if to_part else "document"]
    assert stored["id"] == item_id
    [stored_path] = _files_under(Path(hass.config.path(manuals.MANUALS_SUBDIR)))
    assert await hass.async_add_executor_job(stored_path.read_bytes) == PDF + b"new"


@pytest.mark.parametrize("fails", [False, True])
@pytest.mark.allowed_log("Failed to write document", reason="the rename is refused")
async def test_a_link_takes_the_id_of_an_upload_during_the_move(
    hass: HomeAssistant, client, fails: bool
) -> None:
    """The file gets a new id. If that fails, the upload leaves nothing."""
    document_id = str(uuid.uuid4())
    store, asset_id = coordinator(hass).store, _asset(hass)["id"]
    link = {"id": document_id, "kind": "link", "name": "n", "url": "https://e.com"}
    real = manuals.async_store_document

    async def _move_and_link(*args: Any) -> None:
        await real(*args)
        await store.add_asset_document(asset_id, link)

    refused = OSError(28, "No space left on device")
    delete = manuals.async_delete_document

    async def _delete_after_the_record(*args: Any) -> None:
        """A cancelled call must leave a file, and not a record without a file."""
        assert len(_asset(hass)["documents"]) == 1
        await delete(*args)

    with (
        patch.object(manuals, "async_delete_document", _delete_after_the_record),
        patch.object(manuals, "async_store_document", _move_and_link),
        patch.object(manuals, "async_rename_document", side_effect=refused)
        if fails
        else patch.object(manuals, "_sentinel", create=True),
    ):
        async with asyncio.timeout(10):
            response = await client.post(
                manuals.document_path(asset_id, document_id), data=_form()
            )
    assert response.status == (500 if fails else 200)
    kinds = [document["kind"] for document in _asset(hass)["documents"]]
    assert kinds == (["link"] if fails else ["link", "file"])
    assert len(_files(hass)) == (0 if fails else 1)
    if not fails:
        assert _asset(hass)["documents"][1]["id"] in _files(hass)[0]


@pytest.mark.parametrize("kind", ["document", "part_file"])
async def test_an_import_waits_for_a_change_of_a_file(
    hass: HomeAssistant, client, tmp_path: Path, kind: str
) -> None:
    """An import between the check and the record would mix 2 files."""
    asset = _asset(hass)
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    (bundle / "a.pdf").write_bytes(PDF)
    item_id = asset["parts"][0]["id"] if kind == "part_file" else str(uuid.uuid4())
    action = FileAction(0, kind, asset["id"], item_id, "a.pdf", "a.pdf")
    async with manuals.stored_file_lock(hass):
        run = asyncio.ensure_future(
            transfer_runner._async_apply_file(hass, coordinator(hass), bundle, action)
        )
        await asyncio.sleep(0.1)
        assert _files(hass) == []
    await run
    assert _names_a_file(hass, kind == "part_file")
    assert len(_files(hass)) == 1


async def test_an_import_keeps_a_file_that_came_after_its_plan(
    hass: HomeAssistant, client, tmp_path: Path
) -> None:
    asset = _asset(hass)
    part_id = asset["parts"][0]["id"]
    (tmp_path / "bundle").mkdir()
    (tmp_path / "bundle" / "a.pdf").write_bytes(PDF)
    action = FileAction(0, "part_file", asset["id"], part_id, "a.pdf", "a.pdf")
    response = await client.post(_url(hass, to_part=True), data=_form())
    assert response.status == 200
    created, problems = await transfer_runner._async_apply_files(
        hass, coordinator(hass), tmp_path / "bundle", FilesPlan((action,))
    )
    assert created == 0
    assert "the part has a file" in problems[0].message
    assert _asset(hass)["parts"][0]["file_name"] == "manual.pdf"
    assert len(_files(hass)) == 1


@pytest.mark.parametrize("kind", ["document", "part_file"])
async def test_an_import_after_a_reload_keeps_the_file_of_an_upload(
    hass: HomeAssistant, client, hk, tmp_path: Path, kind: str
) -> None:
    """The store of the import is closed, and the new one names the same path."""
    asset = _asset(hass)
    old = coordinator(hass)
    (tmp_path / "bundle").mkdir()
    (tmp_path / "bundle" / "a.pdf").write_bytes(PDF + b"import")
    assert await hass.config_entries.async_reload(hk.entry_id)
    url = _url(hass, to_part=kind == "part_file")
    stored = await (await client.post(url, data=_form(filename="a.pdf"))).json()
    item_id = (stored.get("document") or stored["part"])["id"]
    action = FileAction(0, kind, asset["id"], item_id, "a.pdf", "a.pdf")
    created, problems = await transfer_runner._async_apply_files(
        hass, old, tmp_path / "bundle", FilesPlan((action,))
    )
    assert created == 0
    assert "reloaded" in problems[0].message
    root = Path(hass.config.path(manuals.MANUALS_SUBDIR))
    [path] = _files_under(root)
    assert await hass.async_add_executor_job(path.read_bytes) == PDF


@pytest.mark.parametrize("kind", ["document", "part_file"])
async def test_an_unload_before_the_record_of_an_import_leaves_no_file(
    hass: HomeAssistant, hk, tmp_path: Path, kind: str
) -> None:
    asset = _asset(hass)
    (tmp_path / "bundle").mkdir()
    (tmp_path / "bundle" / "a.pdf").write_bytes(PDF)
    item_id = asset["parts"][0]["id"] if kind == "part_file" else uuid.uuid4().hex
    action = FileAction(0, kind, asset["id"], item_id, "a.pdf", "a.pdf")
    store = coordinator(hass).store
    real = transfer_runner._place_file

    def _place_and_close(source: Path, target: Path) -> None:
        real(source, target)
        store.close()

    with patch.object(transfer_runner, "_place_file", _place_and_close):
        created, problems = await transfer_runner._async_apply_files(
            hass, coordinator(hass), tmp_path / "bundle", FilesPlan((action,))
        )
    assert (created, len(problems)) == (0, 1)
    assert _files(hass) == []


async def test_an_import_after_a_reload_places_no_photo(
    hass: HomeAssistant, hk, tmp_path: Path
) -> None:
    old = coordinator(hass)
    task = old.store.list_tasks()[0]
    (tmp_path / "bundle").mkdir()
    photo = tmp_path / "bundle" / "a.png"
    await hass.async_add_executor_job(Image.new("RGB", (9, 9)).save, photo, "PNG")
    action = FileAction(0, "task_photo", task["id"], uuid.uuid4().hex, "a.png", "a.png")
    assert await hass.config_entries.async_reload(hk.entry_id)
    with patch.object(transfer_runner, "_place_photo") as place:
        created, problems = await transfer_runner._async_apply_files(
            hass, old, tmp_path / "bundle", FilesPlan((action,))
        )
    assert created == 0
    assert "reloaded" in problems[0].message
    place.assert_not_called()


@pytest.mark.parametrize(
    ("to_part", "has_file"), [(False, False), (True, False), (True, True)]
)
async def test_an_upload_stops_when_the_entry_reloads(
    hass: HomeAssistant, client, hk, to_part: bool, has_file: bool
) -> None:
    """The store of the start is gone, so a write to it would be lost."""
    url = _url(hass, to_part=to_part)
    if has_file:
        assert (await client.post(url, data=_form(PDF + b"old"))).status == 200
    response = await _post_and_pause(
        client, url, lambda: hass.config_entries.async_reload(hk.entry_id)
    )
    assert response.status == 404
    assert "loaded" in (await response.json())["message"]
    paths = _files_under(Path(hass.config.path(manuals.MANUALS_SUBDIR)))
    contents = [await hass.async_add_executor_job(path.read_bytes) for path in paths]
    assert contents == ([PDF + b"old"] if has_file else [])


@pytest.mark.parametrize("to_part", [False, True])
async def test_an_unload_before_the_record_leaves_no_file(
    hass: HomeAssistant, client, hk, to_part: bool
) -> None:
    """The file is in place, and then the store refuses the record."""
    url = _url(hass, to_part=to_part)
    name = "async_store_part_file" if to_part else "async_store_document"
    real = getattr(manuals, name)

    async def _move_and_unload(*args: Any) -> None:
        await real(*args)
        assert await hass.config_entries.async_unload(hk.entry_id)

    with patch.object(manuals, name, _move_and_unload):
        response = await client.post(url, data=_form())
    assert response.status == 404
    assert "loaded" in (await response.json())["message"]
    assert _files(hass) == []


async def test_an_upload_with_no_loaded_entry(hass: HomeAssistant, client, hk) -> None:
    url = _url(hass)
    assert await hass.config_entries.async_unload(hk.entry_id)
    assert (await client.post(url, data=_form())).status == 404
    assert _files(hass) == []


@pytest.mark.parametrize("disk_full", [False, True])
async def test_a_cancel_while_the_temp_file_is_made_leaves_nothing(
    hass: HomeAssistant, disk_full: bool
) -> None:
    """The disk work goes on after a cancel, and nothing else knows the file."""
    started = asyncio.Event()
    real = manuals._make_temp

    def _slow(root: Path) -> Path:
        hass.loop.call_soon_threadsafe(started.set)
        time.sleep(0.1)
        if disk_full:
            raise OSError(28, "No space left on device")
        return real(root)

    with patch.object(manuals, "_make_temp", _slow):
        upload = asyncio.ensure_future(manuals._stream_to_temp(hass, MagicMock()))
        await started.wait()
        upload.cancel()
        with pytest.raises(asyncio.CancelledError):
            await upload
        await asyncio.sleep(0.3)  # The disk work ends also with no cleanup.
    assert _files(hass) == []


async def test_an_unload_keeps_the_old_file_of_the_same_name(
    hass: HomeAssistant, client
) -> None:
    """The record still names that path, so the cleanup must not delete it."""
    url = _url(hass, to_part=True)
    assert (await client.post(url, data=_form())).status == 200
    before = _files(hass)
    coordinator(hass).store.close()
    assert (await client.post(url, data=_form(PDF + b"new"))).status == 404
    assert _files(hass) == before


def _remove(hass: HomeAssistant, to_part: bool) -> Awaitable[dict[str, Any]]:
    """Remove the one file of the appliance or of its part."""
    asset, store = _asset(hass), coordinator(hass).store
    if to_part:
        return store.remove_part_file(asset["id"], asset["parts"][0]["id"])
    return store.remove_asset_document(asset["id"], asset["documents"][0]["id"])


def _names_a_file(hass: HomeAssistant, to_part: bool) -> bool:
    asset = _asset(hass)
    return bool(asset["parts"][0]["file_name"] if to_part else asset["documents"])


@pytest.mark.parametrize("to_part", [False, True])
async def test_a_removal_that_cannot_save_keeps_the_file(
    hass: HomeAssistant, client, to_part: bool
) -> None:
    assert (await client.post(_url(hass, to_part=to_part), data=_form())).status == 200
    before, store = _files(hass), coordinator(hass).store
    full = OSError(28, "No space left on device")
    with patch.object(store, "_save", side_effect=full), pytest.raises(OSError):
        await _remove(hass, to_part)
    assert _files(hass) == before
    assert len(before) == 1


@pytest.mark.parametrize("to_part", [False, True])
@pytest.mark.allowed_log("Failed to delete a file", reason="the delete is refused")
async def test_a_file_that_cannot_be_deleted_does_not_fail_the_removal(
    hass: HomeAssistant, client, caplog: pytest.LogCaptureFixture, to_part: bool
) -> None:
    """The caller must not see a path of the host."""
    assert (await client.post(_url(hass, to_part=to_part), data=_form())).status == 200
    refused = PermissionError(13, "Permission denied", "/config/x")
    with patch.object(manuals, "_unlink", side_effect=refused):
        assert (await _remove(hass, to_part))["id"] == _asset(hass)["id"]
    assert not _names_a_file(hass, to_part)
    assert "Failed to delete a file" in caplog.text


@pytest.mark.parametrize("to_part", [False, True])
async def test_a_removal_that_is_cancelled_in_the_save_deletes_the_file(
    hass: HomeAssistant, client, to_part: bool
) -> None:
    assert (await client.post(_url(hass, to_part=to_part), data=_form())).status == 200
    store, saving, go = coordinator(hass).store, asyncio.Event(), asyncio.Event()
    real = store._save

    async def _slow_save() -> None:
        saving.set()
        await go.wait()
        await real()

    with patch.object(store, "_save", _slow_save):
        removal = asyncio.ensure_future(_remove(hass, to_part))
        await saving.wait()
        removal.cancel()
        with pytest.raises(asyncio.CancelledError):
            await removal
        go.set()
        await hass.async_block_till_done()
    assert not _names_a_file(hass, to_part)
    assert _files(hass) == []


# ── a file of the media folders ─────────────────────────────────────────────
async def _add(
    hass: HomeAssistant,
    media_content_id: str = BOILER,
    *,
    context: Context | None = None,
    **document: Any,
) -> None:
    data = {
        "asset_id": _asset(hass)["id"],
        "document": {"name": "Boiler manual", **document},
        "media_content_id": media_content_id,
    }
    await hass.services.async_call(
        DOMAIN, "add_asset_document", data, blocking=True, context=context
    )


async def _refusal(hass: HomeAssistant, *args: Any, **document: Any) -> str:
    """The key of the error. Each refusal leaves the appliance and the disk as is."""
    before = len(_asset(hass).get("documents") or [])
    with pytest.raises(ServiceValidationError) as err:
        await _add(hass, *args, **document)
    assert len(_asset(hass).get("documents") or []) == before
    assert _files(hass) == []
    assert hass.config.config_dir not in str(err.value)
    return str(err.value.translation_key)


async def test_a_media_file_becomes_a_document(
    hass: HomeAssistant, media: Path, hass_admin_user: MockUser
) -> None:
    events = async_capture_events(hass, "home_keeper_asset_updated")
    context = Context(user_id=hass_admin_user.id)
    # More than 1 read, and not a multiple of the size of a read.
    body = PDF + os.urandom(2 * manuals._FLUSH_BYTES + 7)
    manual = media / "manuals" / "boiler.pdf"
    await hass.async_add_executor_job(manual.write_bytes, body)
    await _add(hass, context=context)
    [document] = _asset(hass)["documents"]
    assert document["kind"] == "file"
    assert document["name"] == "Boiler manual"
    assert document["filename"] == "boiler.pdf"
    assert document["content_type"] == "application/pdf"
    assert document["size"] == len(body)
    root = Path(hass.config.path(manuals.MANUALS_SUBDIR))
    [stored] = _files_under(root)
    assert await hass.async_add_executor_job(stored.read_bytes) == body
    # The original stays.
    assert await hass.async_add_executor_job(manual.read_bytes) == body
    [event] = events
    assert event.context.user_id == hass_admin_user.id


async def test_a_media_file_with_no_name_shows_its_file_name(
    hass: HomeAssistant, media: Path
) -> None:
    await hass.async_add_executor_job((media / "Инструкция (1).pdf").write_bytes, PDF)
    await _add(hass, "media-source://media_source/local/Инструкция (1).pdf", name=" ")
    [document] = _asset(hass)["documents"]
    assert document["name"] == "Инструкция (1).pdf"


async def test_a_user_who_is_not_an_admin_adds_no_media_file(
    hass: HomeAssistant, media: Path, hass_read_only_user: MockUser
) -> None:
    with pytest.raises(Unauthorized):
        await _add(hass, context=Context(user_id=hass_read_only_user.id))
    assert _files(hass) == []


@pytest.mark.parametrize(
    "media_content_id",
    [
        "media-source://tts/cloud?message=hi",
        "media-source://image_upload/abc",
        "media-source://camera/camera.door",
        "media-source://",
        "https://example.com/manual.pdf",
        "file:///config/secrets.yaml",
        "/config/secrets.yaml",
    ],
)
async def test_only_the_media_folders_are_asked(
    hass: HomeAssistant, media: Path, media_content_id: str
) -> None:
    """Another source can fetch a web address, or make speech that costs money."""
    with patch.object(manuals.media_source, "async_resolve_media") as resolve:
        assert await _refusal(hass, media_content_id) == "media_not_local"
    resolve.assert_not_called()


@pytest.mark.parametrize(
    "location",
    [
        "local/manuals/other.pdf",
        "local/manuals",
        "local/noextension",
        "local/../configuration.pdf",
        "local//etc/passwd.pdf",
        "other/manuals/boiler.pdf",
        "local/pipe.pdf",
        "",
    ],
)
async def test_an_id_with_no_file(
    hass: HomeAssistant, media: Path, tmp_path: Path, location: str
) -> None:
    def _make() -> None:
        (tmp_path / "configuration.pdf").write_bytes(PDF)
        (media / "noextension").write_bytes(PDF)
        os.mkfifo(media / "pipe.pdf")

    await hass.async_add_executor_job(_make)
    async with asyncio.timeout(5):
        key = await _refusal(hass, f"media-source://media_source/{location}")
    assert key == "media_not_found"


async def test_a_link_out_of_the_media_folders_is_refused(
    hass: HomeAssistant, media: Path, tmp_path: Path
) -> None:
    def _make() -> None:
        outside = tmp_path / "private"
        outside.mkdir()
        (outside / "a.pdf").write_bytes(PDF)
        (media / "file.pdf").symlink_to(outside / "a.pdf")
        (media / "folder").symlink_to(outside)
        # A folder whose name starts with the name of the media folder.
        (tmp_path / "media2").mkdir()
        (tmp_path / "media2" / "a.pdf").write_bytes(PDF)
        (media / "near.pdf").symlink_to(tmp_path / "media2" / "a.pdf")
        (media / "inside.pdf").symlink_to(media / "manuals" / "boiler.pdf")

    await hass.async_add_executor_job(_make)
    prefix = "media-source://media_source/local"
    for name in ("file.pdf", "folder/a.pdf", "near.pdf"):
        assert await _refusal(hass, f"{prefix}/{name}") == "media_outside_folders"
    await _add(hass, f"{prefix}/inside.pdf")
    assert _asset(hass)["documents"][0]["filename"] == "inside.pdf"


@pytest.mark.parametrize("what", ["file", "folder"])
async def test_a_link_that_comes_after_the_check_is_refused(
    hass: HomeAssistant, media: Path, tmp_path: Path, what: str
) -> None:
    """The file, or its folder, changes to a link between the check and the open."""
    real = manuals.documents.resolve_media_file

    def _swap(path: Path, roots: Any) -> Path:
        checked = real(path, roots)
        private = tmp_path / "private"
        private.mkdir()
        (private / "boiler.pdf").write_bytes(PDF)
        if what == "file":
            checked.unlink()
            checked.symlink_to(private / "boiler.pdf")
        else:
            checked.parent.rename(tmp_path / "old")
            checked.parent.symlink_to(private)
        return checked

    with patch.object(manuals.documents, "resolve_media_file", _swap):
        assert await _refusal(hass) == "media_not_found"


@pytest.mark.parametrize("content", [b"", b"MZ\x90", b"password: secret\n"])
async def test_a_media_file_of_another_type_is_refused(
    hass: HomeAssistant, media: Path, content: bytes
) -> None:
    await hass.async_add_executor_job(
        (media / "manuals" / "boiler.pdf").write_bytes, content
    )
    assert await _refusal(hass) == "invalid_asset"


@pytest.mark.parametrize("grows", [False, True])
async def test_a_media_file_over_the_limit_is_refused(
    hass: HomeAssistant, media: Path, grows: bool
) -> None:
    """Also if the file grows after the check of its size."""
    with patch.object(manuals, "MAX_DOCUMENT_BYTES", len(PDF)):
        await _add(hass)
    await coordinator(hass).store.remove_asset_document(
        _asset(hass)["id"], _asset(hass)["documents"][0]["id"]
    )
    size = MagicMock(st_size=1, st_mode=0o100644)
    with (
        patch.object(manuals, "MAX_DOCUMENT_BYTES", len(PDF) - 1),
        patch.object(manuals, "_copy_to_temp", wraps=manuals._copy_to_temp) as copy,
        patch.object(manuals.os, "fstat", return_value=size)
        if grows
        else patch.object(manuals, "_sentinel", create=True),
    ):
        assert await _refusal(hass) == "file_too_large"
    assert copy.called is grows


async def test_a_full_appliance_takes_no_media_file(
    hass: HomeAssistant, media: Path
) -> None:
    _asset(hass)["documents"] = _links(50)
    with patch.object(manuals, "_open_media") as read:
        assert await _refusal(hass) == "invalid_asset"
    read.assert_not_called()


@pytest.mark.parametrize(
    "field",
    [{"kind": "link"}, {"filename": "x.pdf"}, {"id": "x"}],
)
async def test_a_media_file_takes_a_name_only(
    hass: HomeAssistant, media: Path, field: dict[str, str]
) -> None:
    assert await _refusal(hass, **field) == "media_document_fields"


async def test_a_document_has_exactly_1_source(
    hass: HomeAssistant, media: Path, hass_admin_user: MockUser
) -> None:
    both = await _refusal(hass, url="https://e.com")
    none = await _refusal(hass, "")
    assert (both, none) == ("one_document_source", "one_document_source")
    replies = [
        await _ws_add(hass, hass_admin_user, document={"url": "https://e.com"}),
        await _ws_add(hass, hass_admin_user, media_content_id=""),
    ]
    for reply in replies:
        assert reply["error"]["code"] == "invalid_asset"
        assert "exactly 1 source" in reply["error"]["message"]
    assert _asset(hass).get("documents", []) == []


async def test_media_with_no_local_path_is_refused(
    hass: HomeAssistant, media: Path
) -> None:
    play = PlayMedia("https://example.com/a.pdf", "application/pdf")
    with patch.object(manuals.media_source, "async_resolve_media", return_value=play):
        assert await _refusal(hass) == "media_not_found"


async def test_a_home_assistant_with_no_media_source(hass: HomeAssistant, hk) -> None:
    assert await _refusal(hass) == "media_not_found"


async def test_a_reload_during_the_copy_leaves_no_file(
    hass: HomeAssistant, media: Path, hk
) -> None:
    started, go = asyncio.Event(), threading.Event()
    real = manuals._copy_to_temp

    def _slow(*args: Any) -> Any:
        hass.loop.call_soon_threadsafe(started.set)
        go.wait(5)
        return real(*args)

    with patch.object(manuals, "_copy_to_temp", _slow):
        add = asyncio.ensure_future(_refusal(hass))
        await started.wait()
        assert await hass.config_entries.async_reload(hk.entry_id)
        go.set()
        assert await add == "integration_not_loaded"


async def test_a_cancelled_call_leaves_a_whole_document(
    hass: HomeAssistant, media: Path
) -> None:
    """A script that stops must not leave a file that no record names."""
    started, go = asyncio.Event(), threading.Event()
    real = manuals._copy_to_temp

    def _slow(*args: Any) -> Any:
        hass.loop.call_soon_threadsafe(started.set)
        go.wait(5)
        return real(*args)

    with patch.object(manuals, "_copy_to_temp", _slow):
        add = asyncio.ensure_future(
            manuals.async_attach_media_document(
                hass, coordinator(hass), _asset(hass)["id"], BOILER, {"name": "M"}
            )
        )
        await started.wait()
        add.cancel()
        with pytest.raises(asyncio.CancelledError):
            await add
        go.set()
        await hass.async_block_till_done()
    [document] = _asset(hass)["documents"]
    [stored] = _files(hass)
    assert document["id"] in stored


@pytest.mark.allowed_log("Failed to copy a media file", reason="the disk is full")
async def test_a_full_disk_leaves_no_media_copy(
    hass: HomeAssistant, media: Path
) -> None:
    source = MagicMock()
    source.fileno.return_value = 0
    source.read.side_effect = OSError(28, "No space left on device")
    with patch.object(manuals, "_open_media", return_value=source):
        assert await _refusal(hass) == "failed_to_store_file"


def test_a_copy_reads_the_file_in_parts(tmp_path: Path) -> None:
    """A whole 100 MB manual in memory is too much for a small computer."""
    source = MagicMock()
    source.read.side_effect = [PDF, b"rest", b""]
    uploaded = manuals._copy_to_temp(source, tmp_path)
    assert uploaded is not None
    assert uploaded.path.read_bytes() == PDF + b"rest"
    assert {call.args for call in source.read.call_args_list} == {(1024 * 1024,)}


async def _ws_add(hass: HomeAssistant, user: MockUser, **data: Any) -> dict[str, Any]:
    """The reply of the websocket twin to *user*."""
    replies: asyncio.Queue[Any] = asyncio.Queue()
    connection = ActiveConnection(
        logging.getLogger(__name__),
        hass,
        replies.put_nowait,
        user,
        MagicMock(id="token"),
        "127.0.0.1",
    )
    message = {
        "id": 1,
        "type": "home_keeper/add_asset_document",
        "asset_id": _asset(hass)["id"],
        "document": {"name": "Boiler manual"},
        "media_content_id": BOILER,
        **data,
    }
    connection.async_handle(message)
    async with asyncio.timeout(5):
        reply = await replies.get()
    return reply if isinstance(reply, dict) else json.loads(reply)


async def test_the_websocket_twin_has_the_same_gate_and_rules(
    hass: HomeAssistant,
    media: Path,
    hass_admin_user: MockUser,
    hass_read_only_user: MockUser,
) -> None:
    async def _code(user: MockUser = hass_admin_user, **data: Any) -> str:
        reply = await _ws_add(hass, user, **data)
        assert not reply["success"]
        assert _files(hass) == []
        return str(reply["error"]["code"])

    assert await _code(hass_read_only_user) == "unauthorized"
    assert await _code(asset_id="x") == "not_found"
    assert await _code(media_content_id="media-source://tts/x") == "invalid_asset"
    assert await _code(document={"url": "https://e.com"}) == "invalid_asset"
    assert await _code(document={"name": True}) == "invalid_asset"
    reply = await _ws_add(hass, hass_admin_user)
    assert reply["success"]
    [document] = reply["result"]["asset"]["documents"]
    assert document["name"] == "Boiler manual"
    assert len(_files(hass)) == 1


# ── a caller that stops ─────────────────────────────────────────────────────
def _png() -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (9, 9)).save(buffer, "PNG")
    return buffer.getvalue()


PNG = _png()


def _task(hass: HomeAssistant) -> dict[str, Any]:
    return coordinator(hass).store.list_tasks()[0]


def _stored(hass: HomeAssistant) -> dict[str, int]:
    """The size of each file on the disk. A thumbnail has no size in its record."""
    return {
        str(path.relative_to(hass.config.config_dir)): (
            0 if path.name.startswith("thumb_") else path.stat().st_size
        )
        for folder in (manuals.MANUALS_SUBDIR, manuals.TASK_PHOTOS_SUBDIR)
        for path in _files_under(Path(hass.config.path(folder)))
    }


def _recorded(hass: HomeAssistant) -> dict[str, int]:
    """The path and the size that each record names."""
    found: dict[Path, int] = {}
    for asset in coordinator(hass).store.list_assets():
        for document in asset["documents"]:
            path = manuals._document_path(
                hass, asset["id"], document["id"], document["filename"]
            )
            found[path] = document["size"]
        for part in asset["parts"]:
            if part.get("file_name"):
                path = manuals._document_path(
                    hass, asset["id"], f"part_{part['id']}", part["file_name"]
                )
                found[path] = part["file_size"]
    root = manuals._photo_root(hass)
    for task in coordinator(hass).store.list_tasks():
        for photo in task.get("photos") or []:
            ids = (root, task["id"], photo["id"])
            found[task_photos.photo_path(*ids, photo["filename"])] = photo["size"]
            found[task_photos.thumb_path(*ids)] = 0
    top = Path(hass.config.config_dir).resolve()
    return {str(path.relative_to(top)): size for path, size in found.items()}


def _upload(
    hass: HomeAssistant, client: TestClient, kind: str, tail: bytes = b"", name="a.pdf"
) -> Awaitable[Any]:
    if kind == "photo":
        url = manuals.task_photo_path(_task(hass)["id"], str(uuid.uuid4()))
        return client.post(url, data=_form(PNG + tail, "a.png"))
    url = _url(hass, to_part=kind == "part")
    return client.post(url, data=_form(PDF + tail, name))


def _take_away(hass: HomeAssistant, kind: str) -> Awaitable[Any]:
    if kind == "photo":
        task = _task(hass)
        store = coordinator(hass).store
        return store.remove_task_photo(task["id"], task["photos"][0]["id"])
    return _remove(hass, to_part=kind == "part")


def _attach_media(hass: HomeAssistant) -> Awaitable[Any]:
    return manuals.async_attach_media_document(
        hass, coordinator(hass), _asset(hass)["id"], BOILER, {"name": "M"}
    )


@contextmanager
def _pause_at(hass: HomeAssistant, point: str) -> Iterator[tuple[asyncio.Event, Any]]:
    """Stop the first file change, or the first save, until the test lets it go."""
    reached, go = asyncio.Event(), threading.Event()
    store = coordinator(hass).store

    def _slow(real: Callable[..., Any]) -> Callable[..., Any]:
        def _call(*args: Any) -> Any:
            hass.loop.call_soon_threadsafe(reached.set)
            go.wait(5)
            return real(*args)

        return _call

    real_save = store._save

    async def _slow_save() -> None:
        reached.set()
        await hass.async_add_executor_job(go.wait, 5)
        await real_save()

    targets = {
        "record": [(store, "_save", _slow_save)],
        "file": [
            (owner, name, _slow(getattr(owner, name)))
            for owner, name in (
                (manuals, "_move"),
                (manuals, "_unlink"),
                (manuals, "_rmtree"),
                (transfer_runner, "_place_file"),
                (transfer_runner, "_place_photo"),
            )
        ],
    }[point]
    with ExitStack() as stack:
        for owner, name, slow in targets:
            stack.enter_context(patch.object(owner, name, slow))
        yield reached, go


async def _stop_at(
    hass: HomeAssistant, point: str, call: Callable[[], Awaitable[Any]]
) -> None:
    with _pause_at(hass, point) as (reached, go):
        running = asyncio.ensure_future(call())
        async with asyncio.timeout(5):
            await reached.wait()
        running.cancel()
        with pytest.raises(asyncio.CancelledError):
            await running
        await asyncio.sleep(0.05)  # The server sees the lost connection.
        go.set()
        await hass.async_block_till_done()


@pytest.mark.parametrize("point", ["file", "record"])
@pytest.mark.parametrize(
    ("action", "kind"),
    [
        ("add", "document"),
        ("add", "part"),
        ("add", "photo"),
        ("add", "media"),
        ("replace", "part"),
        ("rename", "part"),
        ("remove", "document"),
        ("remove", "part"),
        ("remove", "photo"),
        ("delete", "document"),
        ("drop", "part"),
    ],
)
async def test_a_caller_that_stops_leaves_files_and_records_that_agree(
    hass: HomeAssistant, client, media: Path, point: str, action: str, kind: str
) -> None:
    """The caller is gone, and the work still runs to its end."""
    if action != "add":
        assert (await _upload(hass, client, kind)).status == 200
        assert _stored(hass) == _recorded(hass) != {}

    store, asset_id = coordinator(hass).store, _asset(hass)["id"]
    added = {"photo": 2}.get(kind, 1)

    def _call() -> Awaitable[Any]:
        if action == "remove":
            return _take_away(hass, kind)
        if action == "delete":
            return store.delete_asset(asset_id)
        if action == "drop":
            return store.update_asset(asset_id, {"parts": []})
        if kind == "media":
            return _attach_media(hass)
        name = "b.pdf" if action == "rename" else "a.pdf"
        return _upload(hass, client, kind, b"new", name)

    fired = [
        async_capture_events(hass, f"home_keeper_{name}")
        for name in ("asset_updated", "asset_deleted", "task_updated")
    ]
    await _stop_at(hass, point, _call)
    assert sum(map(len, fired)) >= 1
    stored = _stored(hass)
    assert stored == _recorded(hass)
    assert len(stored) == (0 if action in ("remove", "delete", "drop") else added)


async def test_an_upload_during_the_removal_of_a_photo_gets_a_new_id(
    hass: HomeAssistant, client
) -> None:
    """The removal deletes the files of its id after the save."""
    assert (await _upload(hass, client, "photo")).status == 200
    task = _task(hass)
    url = manuals.task_photo_path(task["id"], task["photos"][0]["id"])
    with _pause_at(hass, "record") as (reached, go):
        removal = asyncio.ensure_future(_take_away(hass, "photo"))
        await reached.wait()
        upload = asyncio.ensure_future(client.post(url, data=_form(PNG, "a.png")))
        await asyncio.sleep(0.1)
        go.set()
        await removal
        assert (await upload).status == 200
    assert len(_stored(hass)) == 2
    assert _stored(hass) == _recorded(hass)


@pytest.mark.parametrize(
    ("first", "point"), [("removal", "record"), ("import", "file")]
)
async def test_an_import_and_a_change_of_the_same_photo_id(
    hass: HomeAssistant, client, tmp_path: Path, first: str, point: str
) -> None:
    """The removal and the import each hold the id until files and record agree."""
    photo_id = str(uuid.uuid4())
    task_id = _task(hass)["id"]
    url = manuals.task_photo_path(task_id, photo_id)
    (tmp_path / "a.png").write_bytes(PNG + b"import")
    action = FileAction(0, "task_photo", task_id, photo_id, "a.png", "a.png")

    def _import() -> Awaitable[Any]:
        return transfer_runner._async_apply_file(
            hass, coordinator(hass), tmp_path, action
        )

    if first == "removal":
        assert (await client.post(url, data=_form(PNG, "a.png"))).status == 200
    with _pause_at(hass, point) as (reached, go):
        one = _take_away(hass, "photo") if first == "removal" else _import()
        running = asyncio.ensure_future(one)
        await reached.wait()
        two = (
            _import()
            if first == "removal"
            else client.post(url, data=_form(PNG, "a.png"))
        )
        second = asyncio.ensure_future(two)
        await asyncio.sleep(0.2)
        go.set()
        await asyncio.gather(running, second)
    photos = _task(hass)["photos"]
    assert len({photo["id"] for photo in photos}) == (1 if first == "removal" else 2)
    assert _stored(hass) == _recorded(hass)
    assert len(_stored(hass)) == 2 * len(photos)
    assert manuals._photo_uploads(hass) == []


@pytest.mark.parametrize("point", ["file", "record"])
async def test_a_caller_that_stops_gets_its_whole_import(
    hass: HomeAssistant, client, tmp_path: Path, point: str
) -> None:
    """The bundle stays on the disk until the import is at its end."""
    kinds = ("document", "part", "photo")
    for kind in kinds:
        assert (await _upload(hass, client, kind)).status == 200
    before, bundle = _stored(hass), tmp_path / "bundle.zip"
    for task in coordinator(hass).store.list_tasks():
        # The store of the tests puts entries here that an import refuses.
        task.pop("history", None)
    await transfer_runner.async_export_bundle(
        hass, coordinator(hass), {}, zip_path=bundle
    )
    for kind in kinds:
        await _take_away(hass, kind)
    assert _stored(hass) == {}

    await _stop_at(
        hass,
        point,
        lambda: transfer_runner.async_import_bundle(
            hass, coordinator(hass), bundle, {}
        ),
    )
    assert sorted(_stored(hass).values()) == sorted(before.values())
    assert _stored(hass) == _recorded(hass)
    assert _files_under(transfer_runner.runs_root(hass)) == []


async def test_a_second_removal_of_a_photo_does_not_give_its_id_back(
    hass: HomeAssistant, client
) -> None:
    """The first removal still deletes the files of that id."""
    assert (await _upload(hass, client, "photo")).status == 200
    task, store = _task(hass), coordinator(hass).store
    photo_id = task["photos"][0]["id"]
    with _pause_at(hass, "record") as (reached, go):
        removal = asyncio.ensure_future(store.remove_task_photo(task["id"], photo_id))
        await reached.wait()
        with pytest.raises(KeyError):
            await store.remove_task_photo(task["id"], photo_id)
        assert (task["id"], photo_id) in manuals._photo_uploads(hass)
        go.set()
        await removal
    assert manuals._photo_uploads(hass) == []


async def test_a_photo_id_is_free_after_its_last_holder(hass: HomeAssistant) -> None:
    """A removal can start in the save of the upload and end after it."""
    upload, removal = (manuals.reserved_photo(hass, "t", "p") for _ in range(2))
    upload.__enter__()
    removal.__enter__()
    upload.__exit__(None, None, None)
    assert ("t", "p") in manuals._photo_uploads(hass)
    removal.__exit__(None, None, None)
    assert manuals._photo_uploads(hass) == []


@pytest.mark.parametrize(
    ("error", "logged"),
    [(KeyError("x"), False), (OSError(28, "No space left on device"), True)],
)
@pytest.mark.allowed_log("Failed after the caller stopped", reason="the disk is full")
async def test_an_error_after_the_caller_stops_is_in_the_log(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    error: Exception,
    logged: bool,
) -> None:
    """A wrong input is the error of a caller that is gone, so it is no log."""
    go = asyncio.Event()

    async def _work() -> None:
        await go.wait()
        raise error

    run = asyncio.ensure_future(manuals.async_run_to_end(hass, _work(), "test"))
    await asyncio.sleep(0)
    run.cancel()
    with pytest.raises(asyncio.CancelledError):
        await run
    go.set()
    await hass.async_block_till_done()
    bad = [r.exc_info[1] for r in caplog.records if r.levelno >= logging.ERROR]
    assert bad == [error] * logged


async def test_an_import_that_stops_in_the_extract_leaves_nothing(
    hass: HomeAssistant, hk, tmp_path: Path
) -> None:
    """The thread goes on after the cancel, so the cleanup waits for it."""
    started, go = asyncio.Event(), threading.Event()

    def _slow(_zip: Path, root: Path) -> None:
        hass.loop.call_soon_threadsafe(started.set)
        go.wait(5)
        root.mkdir(parents=True)
        (root / "a.pdf").write_bytes(PDF)

    with patch.object(transfer_runner.transfer_bundle, "safe_extract", _slow):
        run = asyncio.ensure_future(
            transfer_runner.async_import_bundle(
                hass, coordinator(hass), tmp_path / "x.zip", {}
            )
        )
        await started.wait()
        for _ in range(2):  # Also a second cancel, in the cleanup.
            run.cancel()
            await asyncio.sleep(0.05)
        go.set()
        with pytest.raises(asyncio.CancelledError):
            await run
        await hass.async_block_till_done()
    assert list(transfer_runner.runs_root(hass).iterdir()) == []


@pytest.mark.parametrize("seed", range(6))
async def test_changes_and_stops_in_any_order_keep_files_and_records_equal(
    hass: HomeAssistant, client, media: Path, seed: int
) -> None:
    pick = random.Random(seed)

    async def _change() -> None:
        kind = pick.choice(("document", "part", "photo"))
        await asyncio.sleep(pick.random() / 20)
        if pick.random() < 0.4:
            # Nothing to remove is an error of the caller.
            with suppress(KeyError, IndexError):
                await _take_away(hass, kind)
        elif kind == "document" and pick.random() < 0.3:
            await _attach_media(hass)
        else:
            tail, name = b"x" * pick.randrange(9), pick.choice(("a.pdf", "b.pdf"))
            await _upload(hass, client, kind, tail, name)

    async def _change_or_stop() -> None:
        with suppress(TimeoutError):
            async with asyncio.timeout(pick.choice((None, pick.random() / 20))):
                await _change()

    for _round in range(3):
        await asyncio.gather(*(_change_or_stop() for _ in range(10)))
        await asyncio.sleep(0.05)
        await hass.async_block_till_done()
        assert _stored(hass) == _recorded(hass)
