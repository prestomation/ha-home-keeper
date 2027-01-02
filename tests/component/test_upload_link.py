"""The service ``sign_document_upload_url`` and the route of its links (#585).

The link writes to an appliance with no login, so most tests here are attacks. The
table in the PR body names 1 test for each. The route runs in a real aiohttp server,
with the real store, the real disk and the middleware of Home Assistant: the security
filter, the login ban, the auth and the headers.
"""

from __future__ import annotations

import asyncio
import gzip
import hashlib
import logging
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch
from urllib.parse import urlsplit

import pytest
from aiohttp import ClientResponse, FormData, web
from aiohttp.test_utils import TestClient, TestServer
from homeassistant.components.http.auth import async_setup_auth
from homeassistant.components.http.ban import setup_bans
from homeassistant.components.http.headers import setup_headers
from homeassistant.components.http.security_filter import setup_security_filter
from homeassistant.core import Context, Event, HomeAssistant, callback
from homeassistant.exceptions import ServiceValidationError, Unauthorized
from homeassistant.helpers.http import KEY_HASS
from pytest_homeassistant.common import MockUser, async_capture_events

from custom_components.home_keeper import manuals, transfer_runner, upload_links
from custom_components.home_keeper.const import (
    DOMAIN,
    MAX_DOCUMENT_BYTES,
    UPLOAD_LINK_URL,
)
from custom_components.home_keeper.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.home_keeper.transfer_bundle import FileAction, FilesPlan

from .conftest import coordinator

PDF = b"%PDF-1.7\n" + b"x" * 500
SERVICE = "sign_document_upload_url"


@pytest.fixture(autouse=True)
async def base_url(hass: HomeAssistant, tmp_path: Path) -> None:
    """A full URL for the links, and a config folder of this test only."""
    hass.config.config_dir = str(tmp_path)
    await hass.config.async_update(external_url="https://home.example")


@pytest.fixture
async def client(
    hass: HomeAssistant, hk, socket_enabled: None
) -> AsyncIterator[TestClient]:
    """An HTTP client with no login, against the 3 document routes."""
    app = web.Application()
    app[KEY_HASS] = hass
    setup_security_filter(app)
    setup_bans(hass, app, 5)
    await async_setup_auth(hass, app)
    setup_headers(app, True)
    for view in (
        manuals.HomeKeeperUploadLinkView(),
        manuals.HomeKeeperDocumentView(),
        manuals.HomeKeeperPartFileView(),
    ):
        view.register(hass, app, app.router)
    async with TestClient(TestServer(app)) as test_client:
        yield test_client


def _asset(hass: HomeAssistant) -> dict[str, Any]:
    return coordinator(hass).store.list_assets()[0]


async def _sign(
    hass: HomeAssistant, *, context: Context | None = None, **data: Any
) -> dict[str, Any]:
    data = {"asset_id": _asset(hass)["id"], "filename": "manual.pdf", **data}
    reply = await hass.services.async_call(
        DOMAIN, SERVICE, data, blocking=True, return_response=True, context=context
    )
    assert isinstance(reply, dict)
    return reply


def _path(reply: dict[str, Any]) -> str:
    """The link as the test server knows it: with no host."""
    parts = urlsplit(reply["url"])
    return f"{parts.path}?{parts.query}"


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


async def _answer(client: TestClient, url: str) -> tuple[int, str, dict[str, str]]:
    """All that a caller can see of 1 upload, except the clock."""
    response = await client.put(url, data=PDF)
    headers = {k: v for k, v in response.headers.items() if k != "Date"}
    return response.status, await response.text(), headers


async def _dead_answer(client: TestClient) -> tuple[int, str, dict[str, str]]:
    return await _answer(client, f"{UPLOAD_LINK_URL}?token=wrong")


async def _put_and_pause(
    client: TestClient, url: str, in_the_body: Callable[[], Awaitable[Any]]
) -> ClientResponse:
    """Upload, and run *in_the_body* after the first bytes are on the server."""
    ready, go = asyncio.Event(), asyncio.Event()

    async def _body() -> AsyncIterator[bytes]:
        yield PDF
        ready.set()
        await go.wait()
        yield b"tail"

    upload = asyncio.ensure_future(client.put(url, data=_body()))
    await ready.wait()
    await asyncio.sleep(0.05)
    await in_the_body()
    go.set()
    return await upload


# ── what the feature does ───────────────────────────────────────────────────
async def test_a_link_stores_1_document(hass: HomeAssistant, client) -> None:
    reply = await _sign(hass, filename="Инструкция.pdf")
    assert set(reply) == {"url", "expires_in", "method", "max_bytes"}
    assert reply["url"].startswith(f"https://home.example{UPLOAD_LINK_URL}?token=")
    assert reply["expires_in"] == 600
    assert reply["method"] == "PUT"
    assert reply["max_bytes"] == MAX_DOCUMENT_BYTES

    response = await client.put(_path(reply), data=PDF)
    assert response.status == 200
    stored = await response.json()

    [document] = _asset(hass)["documents"]
    assert stored == {
        "document_id": document["id"],
        "content_type": "application/pdf",
        "size": len(PDF),
    }
    assert document["kind"] == "file"
    assert document["name"] == "Инструкция.pdf"
    path = manuals._document_path(
        hass, _asset(hass)["id"], document["id"], document["filename"]
    )
    assert await hass.async_add_executor_job(path.read_bytes) == PDF
    assert len(_files(hass)) == 1


async def test_a_link_stores_the_file_of_a_part(hass: HomeAssistant, client) -> None:
    asset = _asset(hass)
    part = asset["parts"][1]
    # Each id field also takes a name.
    reply = await _sign(hass, asset_id=asset["name"], part_id=part["name"])
    response = await client.put(_path(reply), data=PDF)
    assert await response.json() == {
        "part_id": part["id"],
        "content_type": "application/pdf",
        "size": len(PDF),
    }
    assert _asset(hass)["parts"][1]["file_name"] == "manual.pdf"
    assert not _asset(hass)["parts"][0].get("file_name")
    assert not _asset(hass).get("documents")


async def test_the_event_names_the_admin_who_made_the_link(
    hass: HomeAssistant, client, hass_admin_user: MockUser
) -> None:
    events = async_capture_events(hass, "home_keeper_asset_updated")
    context = Context(user_id=hass_admin_user.id)
    reply = await _sign(hass, context=context)
    assert events == []
    assert (await client.put(_path(reply), data=PDF)).status == 200
    [event] = events
    assert event.context.user_id == hass_admin_user.id
    assert event.context.parent_id == context.id


async def test_a_link_works_after_an_entry_reload(
    hass: HomeAssistant, client, hk
) -> None:
    reply = await _sign(hass)
    assert await hass.config_entries.async_reload(hk.entry_id)
    assert (await client.put(_path(reply), data=PDF)).status == 200


# ── who can make a link ─────────────────────────────────────────────────────
async def test_a_user_who_is_not_an_admin_gets_no_link(
    hass: HomeAssistant, hk, hass_read_only_user: MockUser
) -> None:
    with pytest.raises(Unauthorized):
        await _sign(hass, context=Context(user_id=hass_read_only_user.id))
    assert manuals._upload_links(hass)._open == {}


@pytest.mark.parametrize("change", ["demoted", "inactive", "deleted"])
async def test_a_link_dies_with_the_rights_of_its_admin(
    hass: HomeAssistant, client, hass_admin_user: MockUser, change: str
) -> None:
    url = _path(await _sign(hass, context=Context(user_id=hass_admin_user.id)))
    if change == "demoted":
        hass_admin_user.groups = []
        hass_admin_user.invalidate_cache()
    elif change == "inactive":
        hass_admin_user.is_active = False
        hass_admin_user.invalidate_cache()
    else:
        await hass.auth.async_remove_user(hass_admin_user)
    assert await _answer(client, url) == await _dead_answer(client)
    assert _files(hass) == []


async def test_an_upload_stops_when_its_admin_loses_the_rights(
    hass: HomeAssistant, client, hass_admin_user: MockUser
) -> None:
    """A long body does not keep the rights that its start had."""
    url = _path(await _sign(hass, context=Context(user_id=hass_admin_user.id)))

    async def _demote() -> None:
        hass_admin_user.groups = []
        hass_admin_user.invalidate_cache()

    response = await _put_and_pause(client, url, _demote)
    status, text, _headers = await _dead_answer(client)
    assert (response.status, await response.text()) == (status, text)
    assert not _asset(hass).get("documents")
    assert _files(hass) == []


async def test_a_wrong_login_does_not_log_the_link(
    hass: HomeAssistant, client, caplog: pytest.LogCaptureFixture
) -> None:
    """The login ban logs the URL of a 401. This route gives no 401."""
    url = _path(await _sign(hass))
    response = await client.put(url, data=PDF, headers={"Authorization": "Bearer no"})
    assert response.status == 200
    assert url.split("token=")[1] not in caplog.text


# ── a used, expired or wrong link ───────────────────────────────────────────
async def test_a_used_an_expired_and_a_wrong_link_get_the_same_answer(
    hass: HomeAssistant, client
) -> None:
    used = _path(await _sign(hass))
    assert (await client.put(used, data=PDF)).status == 200
    expired = _path(await _sign(hass))
    wrong = f"{UPLOAD_LINK_URL}?token="
    dead = (used, f"{wrong}wrong", f"{wrong}%ff%00", wrong + "a" * 6000, wrong)
    answers = [await _answer(client, url) for url in (*dead, UPLOAD_LINK_URL)]
    later = manuals.time.monotonic() + upload_links.LINK_LIFETIME_S
    with patch.object(manuals.time, "monotonic", return_value=later):
        answers.append(await _answer(client, expired))
    assert all(answer == answers[0] for answer in answers)
    assert answers[0][0] == 404
    assert len(_asset(hass)["documents"]) == 1


async def test_2_requests_at_the_same_time_store_1_file(
    hass: HomeAssistant, client
) -> None:
    url = _path(await _sign(hass))
    responses = await asyncio.gather(*(client.put(url, data=PDF) for _ in range(5)))
    assert sorted(r.status for r in responses) == [200, 404, 404, 404, 404]
    assert len(_asset(hass)["documents"]) == 1
    assert len(_files(hass)) == 1


async def test_a_refused_file_uses_the_link(hass: HomeAssistant, client) -> None:
    url = _path(await _sign(hass))
    assert (await client.put(url, data=b"#!/bin/sh")).status == 400
    assert (await client.put(url, data=PDF)).status == 404


async def test_a_request_inside_the_body_of_a_dead_link_does_not_run(
    hass: HomeAssistant, client
) -> None:
    inner = (
        f"PUT {_path(await _sign(hass))} HTTP/1.1\r\nHost: x\r\n"
        f"Content-Length: {len(PDF)}\r\n\r\n"
    ).encode() + PDF
    response = await client.put(f"{UPLOAD_LINK_URL}?token=wrong", data=inner)
    assert response.status == 404
    await client.get("/")
    assert not _asset(hass).get("documents")


@pytest.mark.parametrize(
    "method", ["GET", "HEAD", "POST", "DELETE", "PATCH", "OPTIONS", "TRACE"]
)
async def test_only_put_uses_a_link(hass: HomeAssistant, client, method: str) -> None:
    """A link preview in a chat app reads the URL. It must not use the link."""
    url = _path(await _sign(hass))
    assert (await client.request(method, url)).status == 405
    assert (await client.put(url, data=PDF)).status == 200


async def test_a_link_opens_no_other_route(hass: HomeAssistant, client) -> None:
    asset = _asset(hass)
    query = urlsplit((await _sign(hass))["url"]).query
    for route in ("document", "part_document"):
        url = f"/api/home_keeper/{route}/{asset['id']}/{asset['parts'][0]['id']}"
        for method in ("GET", "POST"):
            assert (await client.request(method, f"{url}?{query}")).status == 401


# ── the limits of an upload ─────────────────────────────────────────────────
@pytest.mark.parametrize(
    "body", [b"", b"<html><script>", b"PK\x03\x04", b"MZ", b"x%PDF-1.7"]
)
async def test_only_a_pdf_or_an_image_is_stored(
    hass: HomeAssistant, client, body: bytes
) -> None:
    url = _path(await _sign(hass))
    response = await client.put(
        url, data=body, headers={"Content-Type": "application/pdf"}
    )
    assert response.status == 400
    assert not _asset(hass).get("documents")
    assert _files(hass) == []


async def test_a_form_upload_is_refused(hass: HomeAssistant, client) -> None:
    form = FormData()
    form.add_field("file", PDF, filename="other.pdf", content_type="application/pdf")
    assert (await client.put(_path(await _sign(hass)), data=form)).status == 400
    assert _files(hass) == []


async def test_a_compressed_body_is_refused(hass: HomeAssistant, client) -> None:
    """A small body can unpack to a very large file."""
    response = await client.put(
        _path(await _sign(hass)),
        data=gzip.compress(PDF),
        headers={"Content-Encoding": "gzip"},
    )
    assert response.status == 400
    assert _files(hass) == []
    response = await client.put(
        _path(await _sign(hass)), data=PDF, headers={"Content-Encoding": "identity"}
    )
    assert response.status == 200


async def test_a_file_over_the_limit_is_refused(hass: HomeAssistant, client) -> None:
    url = _path(await _sign(hass))
    body = PDF + b"0" * 5000
    real = manuals._stream_to_temp
    with patch.object(
        manuals, "_stream_to_temp", lambda hass, body: real(hass, body, 1000)
    ):
        response = await client.put(url, data=body)
    assert response.status == 413
    assert "100 MB" in (await response.json())["message"]
    assert _files(hass) == []


@contextmanager
def _body_must_stay_unread() -> Iterator[None]:
    """A client with a large file gets the error at once."""
    with patch.object(manuals, "_stream_to_temp") as read:
        yield
    read.assert_not_called()


async def test_a_full_appliance_takes_no_document(hass: HomeAssistant, client) -> None:
    documents = [
        {"id": str(i), "kind": "link", "name": "n", "url": "https://e.com"}
        for i in range(50)
    ]
    _asset(hass)["documents"] = documents[:49]
    url = _path(await _sign(hass))
    _asset(hass)["documents"] = documents
    with _body_must_stay_unread():
        response = await client.put(url, data=PDF)
    assert response.status == 400
    assert "50 documents" in (await response.json())["message"]
    with pytest.raises(ServiceValidationError) as err:
        await _sign(hass)
    assert err.value.translation_key == "invalid_asset"
    assert len(_asset(hass)["documents"]) == 50
    # The limit is for the documents of the appliance, not for the file of a part.
    url = _path(await _sign(hass, part_id=_asset(hass)["parts"][0]["id"]))
    assert (await client.put(url, data=PDF)).status == 200


async def test_an_appliance_that_fills_up_during_the_upload(
    hass: HomeAssistant, client
) -> None:
    async def _fill() -> None:
        _asset(hass)["documents"] = [
            {"id": str(i), "kind": "link", "name": "n", "url": "https://e.com"}
            for i in range(50)
        ]

    response = await _put_and_pause(client, _path(await _sign(hass)), _fill)
    assert response.status == 400
    assert len(_asset(hass)["documents"]) == 50
    assert _files(hass) == []


@pytest.mark.parametrize(
    "filename", ["../../../etc/passwd", "/etc/passwd", "..\\..\\x.pdf", "..", "a\x00b"]
)
async def test_a_file_name_cannot_leave_the_folder(
    hass: HomeAssistant, client, filename: str
) -> None:
    response = await client.put(_path(await _sign(hass, filename=filename)), data=PDF)
    assert response.status == 200
    [stored] = _files(hass)
    folder, name = stored.split("/")
    assert folder == _asset(hass)["id"]
    assert name.endswith(".pdf")
    assert len(_files_under(Path(hass.config.config_dir))) == 1


@pytest.mark.parametrize("filename", ["", "  ", "/", "\x00"])
async def test_an_empty_file_name_gets_no_link(
    hass: HomeAssistant, hk, filename: str
) -> None:
    with pytest.raises(ServiceValidationError) as err:
        await _sign(hass, filename=filename)
    assert err.value.translation_key == "upload_filename_empty"
    assert manuals._upload_links(hass)._open == {}


async def test_at_most_10_links_are_open(hass: HomeAssistant, client) -> None:
    replies = [await _sign(hass) for _ in range(10)]
    with pytest.raises(ServiceValidationError) as err:
        await _sign(hass)
    assert err.value.translation_key == "too_many_upload_links"
    assert err.value.translation_placeholders == {"count": "10", "minutes": "10"}
    assert (await client.put(_path(replies[0]), data=PDF)).status == 200
    await _sign(hass)


# ── the checksum ────────────────────────────────────────────────────────────
@pytest.mark.parametrize("upper", [False, True])
async def test_a_file_with_the_right_checksum(
    hass: HomeAssistant, client, upper: bool
) -> None:
    checksum = hashlib.sha256(PDF).hexdigest()
    url = _path(await _sign(hass, sha256=checksum.upper() if upper else checksum))
    assert (await client.put(url, data=PDF)).status == 200


async def test_a_file_with_a_wrong_checksum(hass: HomeAssistant, client) -> None:
    url = _path(await _sign(hass, sha256=hashlib.sha256(PDF).hexdigest()))
    response = await client.put(url, data=PDF + b"!")
    assert response.status == 400
    assert "SHA-256" in (await response.json())["message"]
    assert not _asset(hass).get("documents")
    assert _files(hass) == []


@pytest.mark.parametrize("checksum", ["", "abc", "g" * 64, "a" * 65, "a" * 64 + "\n"])
async def test_a_bad_checksum_gets_no_link(
    hass: HomeAssistant, hk, checksum: str
) -> None:
    with pytest.raises(Exception, match="sha256"):
        await _sign(hass, sha256=checksum)
    assert manuals._upload_links(hass)._open == {}


# ── the target ──────────────────────────────────────────────────────────────
async def test_an_unknown_target_gets_no_link(hass: HomeAssistant, hk) -> None:
    with pytest.raises(ServiceValidationError) as err:
        await _sign(hass, asset_id="nothing")
    assert err.value.translation_key == "asset_not_found"
    with pytest.raises(ServiceValidationError) as err:
        await _sign(hass, part_id="nothing")
    assert err.value.translation_key == "unknown_part"
    assert manuals._upload_links(hass)._open == {}


async def test_a_part_with_a_file_keeps_it(hass: HomeAssistant, client) -> None:
    part = _asset(hass)["parts"][0]
    first = _path(await _sign(hass, part_id=part["id"], filename="first.pdf"))
    second = _path(await _sign(hass, part_id=part["id"], filename="second.pdf"))
    assert (await client.put(first, data=PDF)).status == 200
    with _body_must_stay_unread():
        response = await client.put(second, data=PDF + b"2")
    assert response.status == 409
    assert "remove_part_file" in (await response.json())["message"]
    with pytest.raises(ServiceValidationError) as err:
        await _sign(hass, part_id=part["id"])
    assert err.value.translation_key == "part_has_file"
    assert _asset(hass)["parts"][0]["file_name"] == "first.pdf"
    [stored] = _files(hass)
    assert stored.endswith("first.pdf")


async def test_2_links_to_1_part_store_1_file(hass: HomeAssistant, client) -> None:
    """Both uploads find the part empty before their body. Only 1 can win."""
    part_id = _asset(hass)["parts"][0]["id"]
    urls = [
        _path(await _sign(hass, part_id=part_id, filename=f"{i}.pdf")) for i in range(2)
    ]
    ready: list[asyncio.Event] = [asyncio.Event(), asyncio.Event()]
    go = asyncio.Event()

    async def _slow_body(i: int) -> AsyncIterator[bytes]:
        yield PDF
        ready[i].set()
        await go.wait()
        yield str(i).encode()

    uploads = [
        asyncio.ensure_future(client.put(url, data=_slow_body(i)))
        for i, url in enumerate(urls)
    ]
    for event in ready:
        await event.wait()
    await asyncio.sleep(0.05)
    real = manuals.async_store_part_file

    async def _slow_store(*args: Any) -> None:
        # Time for the other upload to find the part empty, if no lock stops it.
        await asyncio.sleep(0.2)
        await real(*args)

    with patch.object(manuals, "async_store_part_file", _slow_store):
        go.set()
        statuses = [response.status for response in await asyncio.gather(*uploads)]
    assert sorted(statuses) == [200, 409]
    winner = f"{statuses.index(200)}.pdf"
    assert _asset(hass)["parts"][0]["file_name"] == winner
    [stored] = _files(hass)
    assert stored.endswith(winner)


async def test_an_upload_waits_for_the_delete_of_the_old_file(
    hass: HomeAssistant, client
) -> None:
    """The delete of a file must not take a new file with the same name."""
    part_id = _asset(hass)["parts"][0]["id"]
    url = _path(await _sign(hass, part_id=part_id, filename="a.pdf"))
    assert (await client.put(url, data=PDF)).status == 200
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
        url = _path(await _sign(hass, part_id=part_id, filename="a.pdf"))
        response = await client.put(url, data=PDF + b"new")
        await delete
    assert response.status == 200
    assert _asset(hass)["parts"][0]["file_name"] == "a.pdf"
    [path] = _files_under(Path(hass.config.path(manuals.MANUALS_SUBDIR)))
    assert await hass.async_add_executor_job(path.read_bytes) == PDF + b"new"


@pytest.mark.parametrize("gone", ["appliance", "part"])
async def test_a_target_that_is_deleted_before_the_upload(
    hass: HomeAssistant, client, gone: str
) -> None:
    asset = _asset(hass)
    url = _path(await _sign(hass, part_id=asset["parts"][0]["id"]))
    store = coordinator(hass).store
    if gone == "appliance":
        await store.delete_asset(asset["id"])
    else:
        await store.update_asset(asset["id"], {"parts": []})
    assert (await client.put(url, data=PDF)).status == 404
    assert _files(hass) == []


@pytest.mark.parametrize("to_part", [False, True])
async def test_a_target_that_is_deleted_during_the_upload(
    hass: HomeAssistant, client, to_part: bool
) -> None:
    asset = _asset(hass)
    data = {"part_id": asset["parts"][0]["id"]} if to_part else {}
    url = _path(await _sign(hass, **data))
    store = coordinator(hass).store
    response = await _put_and_pause(
        client, url, lambda: store.delete_asset(asset["id"])
    )
    assert response.status == 400
    assert _files(hass) == []


async def test_an_import_waits_for_an_upload_to_the_same_part(
    hass: HomeAssistant, client, tmp_path: Path
) -> None:
    """An import between the check and the record would mix 2 files."""
    asset = _asset(hass)
    part_id = asset["parts"][0]["id"]
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    (bundle / "a.pdf").write_bytes(PDF)
    action = FileAction(0, "part_file", asset["id"], part_id, "a.pdf", "a.pdf")
    async with manuals.part_file_lock(hass):
        run = asyncio.ensure_future(
            transfer_runner._async_apply_file(hass, coordinator(hass), bundle, action)
        )
        await asyncio.sleep(0.1)
        assert not _asset(hass)["parts"][0].get("file_name")
        assert _files(hass) == []
    await run
    assert _asset(hass)["parts"][0]["file_name"] == "a.pdf"
    assert len(_files(hass)) == 1


async def test_an_import_keeps_a_file_that_came_after_its_plan(
    hass: HomeAssistant, client, tmp_path: Path
) -> None:
    asset = _asset(hass)
    part_id = asset["parts"][0]["id"]
    (tmp_path / "bundle").mkdir()
    (tmp_path / "bundle" / "a.pdf").write_bytes(PDF)
    action = FileAction(0, "part_file", asset["id"], part_id, "a.pdf", "a.pdf")
    url = _path(await _sign(hass, part_id=part_id, filename="link.pdf"))
    assert (await client.put(url, data=PDF)).status == 200
    created, problems = await transfer_runner._async_apply_files(
        hass, coordinator(hass), tmp_path / "bundle", FilesPlan((action,))
    )
    assert created == 0
    assert "the part has a file" in problems[0].message
    assert _asset(hass)["parts"][0]["file_name"] == "link.pdf"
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
    data = {"part_id": asset["parts"][0]["id"]} if kind == "part_file" else {}
    url = _path(await _sign(hass, filename="a.pdf", **data))
    stored = await (await client.put(url, data=PDF)).json()
    item_id = stored.get("document_id") or stored["part_id"]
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


@pytest.mark.parametrize("to_part", [False, True])
async def test_an_upload_stops_when_the_entry_reloads(
    hass: HomeAssistant, client, hk, to_part: bool
) -> None:
    """The store of the start is gone, so a write to it would be lost."""
    data = {"part_id": _asset(hass)["parts"][0]["id"]} if to_part else {}
    url = _path(await _sign(hass, **data))
    response = await _put_and_pause(
        client, url, lambda: hass.config_entries.async_reload(hk.entry_id)
    )
    assert response.status == 404
    assert "loaded" in (await response.json())["message"]
    assert _files(hass) == []


@pytest.mark.parametrize("to_part", [False, True])
async def test_an_unload_before_the_record_leaves_no_file(
    hass: HomeAssistant, client, hk, to_part: bool
) -> None:
    """The file is in place, and then the store refuses the record."""
    data = {"part_id": _asset(hass)["parts"][0]["id"]} if to_part else {}
    url = _path(await _sign(hass, **data))
    name = "async_store_part_file" if to_part else "async_store_document"
    real = getattr(manuals, name)

    async def _move_and_unload(*args: Any) -> None:
        await real(*args)
        assert await hass.config_entries.async_unload(hk.entry_id)

    with patch.object(manuals, name, _move_and_unload):
        response = await client.put(url, data=PDF)
    assert response.status == 404
    assert "loaded" in (await response.json())["message"]
    assert _files(hass) == []


async def test_an_upload_with_no_loaded_entry(hass: HomeAssistant, client, hk) -> None:
    url = _path(await _sign(hass))
    assert await hass.config_entries.async_unload(hk.entry_id)
    assert (await client.put(url, data=PDF)).status == 404
    assert _files(hass) == []


# ── an upload that stops ────────────────────────────────────────────────────
async def test_a_damaged_body_leaves_nothing(hass: HomeAssistant, client) -> None:
    url = _path(await _sign(hass))
    reader, writer = await asyncio.open_connection(client.host, client.port)
    head = f"PUT {url} HTTP/1.1\r\nHost: x\r\nTransfer-Encoding: chunked\r\n\r\n"
    writer.write(head.encode() + b"5\r\n%PDF-\r\nZZ\r\n")
    await writer.drain()
    async with asyncio.timeout(5):
        assert b" 400 " in await reader.readline()
    writer.close()
    await _until(lambda: not _files(hass))
    assert not _asset(hass).get("documents")


@pytest.mark.allowed_log(
    "Failed to write an upload of a link", reason="the disk is full"
)
async def test_a_full_disk_gets_an_error(
    hass: HomeAssistant, client, caplog: pytest.LogCaptureFixture
) -> None:
    url = _path(await _sign(hass))
    full = OSError(28, "No space left on device", "/config/secret-path")
    with patch.object(manuals, "_append", side_effect=full):
        response = await client.put(url, data=PDF)
    assert response.status == 500
    assert "secret-path" not in await response.text()
    assert _files(hass) == []
    assert url.split("token=")[1] not in caplog.text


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
        upload = asyncio.ensure_future(
            manuals._stream_to_temp(hass, manuals._RawBody(MagicMock()))
        )
        await started.wait()
        upload.cancel()
        with pytest.raises(asyncio.CancelledError):
            await upload
        await asyncio.sleep(0.3)  # The disk work ends also with no cleanup.
    assert _files(hass) == []


async def test_an_upload_that_stops_leaves_nothing(hass: HomeAssistant, client) -> None:
    url = _path(await _sign(hass))
    _reader, writer = await asyncio.open_connection(client.host, client.port)
    writer.write(
        f"PUT {url} HTTP/1.1\r\nHost: x\r\nContent-Length: 9000\r\n\r\n".encode() + PDF
    )
    await writer.drain()
    await _until(lambda: bool(_files(hass)))
    writer.close()
    await _until(lambda: not _files(hass))
    assert not _asset(hass).get("documents")
    assert (await client.put(url, data=PDF)).status == 404


async def test_an_upload_that_sends_nothing_ends(hass: HomeAssistant, client) -> None:
    url = _path(await _sign(hass))

    async def _stalled() -> AsyncIterator[bytes]:
        yield PDF
        await asyncio.sleep(30)

    with patch.object(manuals, "_LINK_UPLOAD_MAX_S", 0.2):
        response = await client.put(url, data=_stalled())
    assert response.status == 404
    assert _files(hass) == []


async def test_a_client_that_hangs_up_late_leaves_a_whole_document(
    hass: HomeAssistant, client
) -> None:
    """A hang-up after the last byte leaves no file that no record names."""
    url = _path(await _sign(hass))
    moving = asyncio.Event()
    real = manuals.async_store_document

    async def _slow_move(*args: Any) -> None:
        await real(*args)
        moving.set()
        await asyncio.sleep(0.1)

    with patch.object(manuals, "async_store_document", _slow_move):
        upload = asyncio.ensure_future(client.put(url, data=PDF))
        await moving.wait()
        upload.cancel()
        await asyncio.sleep(0.05)
        await hass.async_block_till_done()
    [document] = _asset(hass)["documents"]
    [stored] = _files(hass)
    assert document["id"] in stored


# ── where the link can show ─────────────────────────────────────────────────
async def test_the_link_is_in_no_log_event_or_diagnostics(
    hass: HomeAssistant, client, hk, caplog: pytest.LogCaptureFixture
) -> None:
    """Also with the debug log on, and for a link that gets an error."""
    caplog.set_level(logging.DEBUG)
    # The access log is off in Home Assistant, which sets its level to WARNING.
    logging.getLogger("aiohttp.access").setLevel(logging.WARNING)
    events: list[Event] = []

    @callback
    def _collect(event: Event) -> None:
        events.append(event)

    hass.bus.async_listen("*", _collect)
    good, bad = _path(await _sign(hass)), _path(await _sign(hass))
    still_open = _path(await _sign(hass))
    assert (await client.put(good, data=PDF)).status == 200
    assert (await client.put(good, data=PDF)).status == 404
    assert (await client.put(bad, data=b"no")).status == 400
    await hass.async_block_till_done()
    diagnostics = await async_get_config_entry_diagnostics(hass, hk)
    assert any(e.event_type == "home_keeper_asset_updated" for e in events)
    assert UPLOAD_LINK_URL in caplog.text
    seen = "\n".join(
        [caplog.text, repr([e.as_dict() for e in events]), repr(diagnostics)]
    )
    for url in (good, bad, still_open):
        assert url.split("token=")[1] not in seen


async def test_the_reply_of_an_upload_holds_no_appliance_data(
    hass: HomeAssistant, client
) -> None:
    """The holder of a link is unknown, so the reply names only the new file."""
    asset = _asset(hass)
    await coordinator(hass).store.update_asset(
        asset["id"], {"serial_number": "SECRET-1"}
    )
    part_id = _asset(hass)["parts"][0]["id"]
    for data in ({}, {"part_id": part_id}):
        response = await client.put(_path(await _sign(hass, **data)), data=PDF)
        text = await response.text()
        assert response.status == 200
        assert "SECRET-1" not in text
        assert asset["name"] not in text


async def test_a_restart_closes_each_link(
    hass: HomeAssistant, client, hass_storage: dict[str, Any]
) -> None:
    """The links are in the memory of 1 run. Nothing writes them to the disk."""
    url = _path(await _sign(hass))
    token = url.split("token=")[1]
    await coordinator(hass).store.update_asset(_asset(hass)["id"], {"notes": "saved"})
    await hass.async_block_till_done()
    saved = repr(hass_storage)
    assert "'notes': 'saved'" in saved
    assert token not in saved
    assert hashlib.sha256(token.encode()).hexdigest() not in saved
    hass.data.pop(manuals._UPLOAD_LINKS_KEY)  # A new process starts with no data.
    assert await _answer(client, url) == await _dead_answer(client)
