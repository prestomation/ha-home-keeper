"""Integration tests for appliance documents (offline manuals).

Run against the real Home Assistant Docker container. Cover the link-document
services, and the file-document HTTP view round-trip (multipart upload → authenticated
download → removal deletes the stored copy), plus the upload allowlist.
"""

import json
import re
import subprocess
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import pytest
import requests
import websockets.sync.client
import yaml
from conftest import HA_URL, call_service
from hk_const import MAX_DOCUMENT_BYTES

PDF_BYTES = b"%PDF-1.7\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"


def _assets(ha):
    resp = call_service(ha, "home_keeper", "list_assets", {}, return_response=True)
    return resp.get("service_response", resp)["assets"]


def _provision(ha, name):
    """Create a virtual appliance and return it once it has a device id."""
    call_service(ha, "home_keeper", "add_asset", {"name": name})
    for _ in range(20):
        match = next(
            (a for a in _assets(ha) if a["name"] == name and a.get("device_id")), None
        )
        if match:
            return match
        time.sleep(1)
    raise AssertionError(f"appliance {name!r} was not provisioned")


def _bearer(ha):
    return {"Authorization": ha.headers["Authorization"]}


def _incoming_temps():
    """Names of temp uploads currently spooled in the streaming staging area."""
    incoming = (
        Path(__file__).parent / "ha_config" / "home_keeper" / "documents" / ".incoming"
    )
    return (
        sorted(p.name for p in incoming.glob("upload-*")) if incoming.is_dir() else []
    )


def test_add_and_remove_link_document(ha):
    name = f"Doc link probe {uuid.uuid4().hex[:8]}"
    asset = _provision(ha, name)
    call_service(
        ha,
        "home_keeper",
        "add_asset_document",
        {
            "asset_id": asset["id"],
            "document": {"name": "Manual", "url": "https://example.com/manual.pdf"},
        },
    )
    after = next(a for a in _assets(ha) if a["id"] == asset["id"])
    docs = after.get("documents", [])
    assert len(docs) == 1 and docs[0]["kind"] == "link"
    assert docs[0]["url"] == "https://example.com/manual.pdf"
    doc_id = docs[0]["id"]

    call_service(
        ha,
        "home_keeper",
        "remove_asset_document",
        {"asset_id": asset["id"], "document_id": doc_id},
    )
    after = next(a for a in _assets(ha) if a["id"] == asset["id"])
    assert after.get("documents", []) == []
    call_service(ha, "home_keeper", "delete_asset", {"asset_id": asset["id"]})


def test_update_link_document_renames_and_changes_url(ha):
    name = f"Doc edit link {uuid.uuid4().hex[:8]}"
    asset = _provision(ha, name)
    call_service(
        ha,
        "home_keeper",
        "add_asset_document",
        {
            "asset_id": asset["id"],
            "document": {"name": "Manual", "url": "https://example.com/old.pdf"},
        },
    )
    doc_id = next(a for a in _assets(ha) if a["id"] == asset["id"])["documents"][0][
        "id"
    ]

    call_service(
        ha,
        "home_keeper",
        "update_asset_document",
        {
            "asset_id": asset["id"],
            "document_id": doc_id,
            "changes": {"name": "Owner's manual", "url": "https://example.com/new.pdf"},
        },
    )
    doc = next(a for a in _assets(ha) if a["id"] == asset["id"])["documents"][0]
    assert doc["id"] == doc_id  # id is stable across the edit
    assert doc["name"] == "Owner's manual"
    assert doc["url"] == "https://example.com/new.pdf"
    call_service(ha, "home_keeper", "delete_asset", {"asset_id": asset["id"]})


def test_update_file_document_renames_but_keeps_blob(ha):
    name = f"Doc edit file {uuid.uuid4().hex[:8]}"
    asset = _provision(ha, name)
    doc_id = uuid.uuid4().hex
    up = requests.post(
        f"{HA_URL}/api/home_keeper/document/{asset['id']}/{doc_id}",
        files={"file": ("manual.pdf", PDF_BYTES, "application/pdf")},
        data={"name": "Manual"},
        headers=_bearer(ha),
        timeout=30,
    )
    assert up.status_code == 200, up.text
    file_id = up.json()["document"]["id"]

    # A file is upload-only: only its display name is editable; its blob stays put.
    call_service(
        ha,
        "home_keeper",
        "update_asset_document",
        {
            "asset_id": asset["id"],
            "document_id": file_id,
            "changes": {"name": "Warranty card"},
        },
    )
    doc = next(
        d
        for d in next(a for a in _assets(ha) if a["id"] == asset["id"])["documents"]
        if d["id"] == file_id
    )
    assert doc["name"] == "Warranty card"
    assert doc["filename"] == "manual.pdf"
    assert doc["kind"] == "file"
    # The blob is untouched and still downloadable.
    dl = ha.get(f"{HA_URL}/api/home_keeper/document/{asset['id']}/{file_id}")
    assert dl.status_code == 200 and dl.content == PDF_BYTES
    call_service(ha, "home_keeper", "delete_asset", {"asset_id": asset["id"]})


def test_update_asset_document_unknown_id_errors(ha):
    name = f"Doc edit missing {uuid.uuid4().hex[:8]}"
    asset = _provision(ha, name)
    r = ha.post(
        f"{HA_URL}/api/services/home_keeper/update_asset_document",
        json={
            "asset_id": asset["id"],
            "document_id": "does-not-exist",
            "changes": {"name": "x"},
        },
    )
    assert r.status_code >= 400, "editing an unknown document must fail"
    call_service(ha, "home_keeper", "delete_asset", {"asset_id": asset["id"]})


def test_add_asset_document_rejects_file_kind(ha):
    name = f"Doc file-guard {uuid.uuid4().hex[:8]}"
    asset = _provision(ha, name)
    r = ha.post(
        f"{HA_URL}/api/services/home_keeper/add_asset_document",
        json={
            "asset_id": asset["id"],
            "document": {"kind": "file", "filename": "x.pdf"},
        },
    )
    assert r.status_code >= 400, "file documents must be uploaded via the HTTP view"
    call_service(ha, "home_keeper", "delete_asset", {"asset_id": asset["id"]})


def test_upload_download_and_remove_file_document(ha):
    name = f"Doc upload probe {uuid.uuid4().hex[:8]}"
    asset = _provision(ha, name)
    doc_id = uuid.uuid4().hex
    url = f"{HA_URL}/api/home_keeper/document/{asset['id']}/{doc_id}"

    # Upload a PDF via multipart (no JSON content-type — fresh headers).
    up = requests.post(
        url,
        files={"file": ("manual.pdf", PDF_BYTES, "application/pdf")},
        data={"name": "Fridge manual"},
        headers=_bearer(ha),
        timeout=30,
    )
    assert up.status_code == 200, up.text
    body = up.json()
    doc = body["document"]
    assert doc["kind"] == "file"
    assert doc["content_type"] == "application/pdf"
    assert doc["size"] == len(PDF_BYTES)
    assert doc["name"] == "Fridge manual"

    # The asset now carries the file document.
    after = next(a for a in _assets(ha) if a["id"] == asset["id"])
    assert any(d["id"] == doc["id"] and d["kind"] == "file" for d in after["documents"])

    # Download it back (authenticated header works; signed URL is for the browser).
    dl = ha.get(f"{HA_URL}/api/home_keeper/document/{asset['id']}/{doc['id']}")
    assert dl.status_code == 200
    assert dl.content == PDF_BYTES
    assert dl.headers.get("Content-Type", "").startswith("application/pdf")

    # A signed URL can be minted over websocket and is openable too.
    # (Removal deletes the stored copy: a subsequent download 404s.)
    call_service(
        ha,
        "home_keeper",
        "remove_asset_document",
        {"asset_id": asset["id"], "document_id": doc["id"]},
    )
    gone = ha.get(f"{HA_URL}/api/home_keeper/document/{asset['id']}/{doc['id']}")
    assert gone.status_code == 404
    call_service(ha, "home_keeper", "delete_asset", {"asset_id": asset["id"]})


def test_download_streams_with_content_disposition(ha):
    # N10: the blob is written to disk BEFORE the metadata is persisted / the
    # home_keeper_asset_updated event fires, so a GET immediately after the upload
    # returns 200 (no 404 gap). The GET streams from disk via aiohttp's FileResponse,
    # which sets an inline Content-Disposition naming the file and a content type.
    name = f"Doc stream probe {uuid.uuid4().hex[:8]}"
    asset = _provision(ha, name)
    doc_id = uuid.uuid4().hex
    up = requests.post(
        f"{HA_URL}/api/home_keeper/document/{asset['id']}/{doc_id}",
        files={"file": ("owner-manual.pdf", PDF_BYTES, "application/pdf")},
        headers=_bearer(ha),
        timeout=30,
    )
    assert up.status_code == 200, up.text
    file_id = up.json()["document"]["id"]

    dl = ha.get(f"{HA_URL}/api/home_keeper/document/{asset['id']}/{file_id}")
    assert dl.status_code == 200
    assert dl.content == PDF_BYTES
    disposition = dl.headers.get("Content-Disposition", "")
    assert disposition.startswith("inline")
    assert "owner-manual.pdf" in disposition
    assert dl.headers.get("Content-Type", "").startswith("application/pdf")
    call_service(ha, "home_keeper", "delete_asset", {"asset_id": asset["id"]})


def test_b06_6_upload_keeps_a_non_latin_name_for_display(ha):
    # The key on disk is ASCII only. With no name part, the document shows the
    # real name of the file, and the download carries it in filename*.
    name = f"Doc unicode probe {uuid.uuid4().hex[:8]}"
    asset = _provision(ha, name)
    doc_id = uuid.uuid4().hex
    up = requests.post(
        f"{HA_URL}/api/home_keeper/document/{asset['id']}/{doc_id}",
        files={"file": ("Инструкция.pdf", PDF_BYTES, "application/pdf")},
        headers=_bearer(ha),
        timeout=30,
    )
    assert up.status_code == 200, up.text
    doc = up.json()["document"]
    assert doc["name"] == "Инструкция.pdf"
    assert doc["filename"].isascii()

    dl = ha.get(f"{HA_URL}/api/home_keeper/document/{asset['id']}/{doc['id']}")
    assert dl.status_code == 200
    disposition = dl.headers.get("Content-Disposition", "")
    assert "filename*=UTF-8''%D0%98%D0%BD%D1%81" in disposition
    call_service(ha, "home_keeper", "delete_asset", {"asset_id": asset["id"]})


def test_upload_rejects_non_allowlisted_type(ha):
    name = f"Doc bad-type {uuid.uuid4().hex[:8]}"
    asset = _provision(ha, name)
    doc_id = uuid.uuid4().hex
    url = f"{HA_URL}/api/home_keeper/document/{asset['id']}/{doc_id}"
    r = requests.post(
        url,
        files={
            "file": ("evil.exe", b"MZ\x90\x00not a pdf", "application/octet-stream")
        },
        headers=_bearer(ha),
        timeout=30,
    )
    assert r.status_code == 400, r.text
    after = next(a for a in _assets(ha) if a["id"] == asset["id"])
    assert after.get("documents", []) == [], "a rejected upload must not add a document"
    call_service(ha, "home_keeper", "delete_asset", {"asset_id": asset["id"]})


def test_update_asset_preserves_uploaded_file_document(ha):
    # A generic update_asset that resends a documents list (links only) must NOT drop
    # an uploaded file document or orphan its blob — files are upload-only.
    name = f"Doc preserve probe {uuid.uuid4().hex[:8]}"
    asset = _provision(ha, name)
    doc_id = uuid.uuid4().hex
    up = requests.post(
        f"{HA_URL}/api/home_keeper/document/{asset['id']}/{doc_id}",
        files={"file": ("manual.pdf", PDF_BYTES, "application/pdf")},
        headers=_bearer(ha),
        timeout=30,
    )
    assert up.status_code == 200, up.text
    file_id = up.json()["document"]["id"]

    # A generic edit that also carries a documents array (a link + a phantom file).
    call_service(
        ha,
        "home_keeper",
        "update_asset",
        {
            "asset_id": asset["id"],
            "manufacturer": "Acme",
            "documents": [
                {"kind": "link", "url": "https://example.com/x"},
                {
                    "kind": "file",
                    "filename": "phantom.pdf",
                    "content_type": "application/pdf",
                },
            ],
        },
    )
    after = next(a for a in _assets(ha) if a["id"] == asset["id"])
    files = [d for d in after["documents"] if d["kind"] == "file"]
    # The original uploaded file survives; the phantom file entry was not injected.
    assert [d["id"] for d in files] == [file_id]
    # ...and its blob is still downloadable.
    dl = ha.get(f"{HA_URL}/api/home_keeper/document/{asset['id']}/{file_id}")
    assert dl.status_code == 200 and dl.content == PDF_BYTES
    call_service(ha, "home_keeper", "delete_asset", {"asset_id": asset["id"]})


def test_upload_larger_than_ha_app_limit_succeeds(ha):
    # Regression: HA's global aiohttp body cap (MAX_CLIENT_SIZE, 16 MB) is below our
    # document ceiling, so the view must raise the per-request cap — otherwise a
    # manual above 16 MB is rejected with a bare 413 before our handler runs. This
    # also exercises the streaming write path across many flush batches.
    name = f"Doc big probe {uuid.uuid4().hex[:8]}"
    asset = _provision(ha, name)
    big = b"%PDF-1.7\n" + b"0" * (17 * 1024 * 1024) + b"\n%%EOF"
    r = requests.post(
        f"{HA_URL}/api/home_keeper/document/{asset['id']}/{uuid.uuid4().hex}",
        files={"file": ("big-manual.pdf", big, "application/pdf")},
        headers=_bearer(ha),
        timeout=60,
    )
    assert r.status_code == 200, (
        f"17 MB upload rejected: {r.status_code} {r.text[:200]}"
    )
    doc = r.json()["document"]
    assert doc["size"] == len(big)
    dl = ha.get(f"{HA_URL}/api/home_keeper/document/{asset['id']}/{doc['id']}")
    assert dl.status_code == 200 and len(dl.content) == len(big)
    call_service(ha, "home_keeper", "delete_asset", {"asset_id": asset["id"]})


def test_upload_at_exactly_the_limit_round_trips(ha):
    # The boundary the panel's pre-check promises is usable: a file of *exactly*
    # MAX_DOCUMENT_BYTES must be accepted, stored whole and served back byte-for-byte.
    # This is the real proof of the streaming write — the body arrives in hundreds of
    # chunks across ~100 flush batches, and a bug in the buffering would corrupt the
    # length. It also pins the multipart framing overhead as *not* counting against
    # the view's raised `_client_max_size`, which would otherwise reject a file the
    # panel just told the user was fine.
    name = f"Doc at-limit probe {uuid.uuid4().hex[:8]}"
    asset = _provision(ha, name)
    head = b"%PDF-1.7\n"
    exact = head + b"0" * (MAX_DOCUMENT_BYTES - len(head))
    assert len(exact) == MAX_DOCUMENT_BYTES
    doc_id = uuid.uuid4().hex
    r = requests.post(
        f"{HA_URL}/api/home_keeper/document/{asset['id']}/{doc_id}",
        files={"file": ("at-limit-manual.pdf", exact, "application/pdf")},
        headers=_bearer(ha),
        timeout=180,
    )
    assert r.status_code == 200, (
        f"at-limit upload rejected: {r.status_code} {r.text[:200]}"
    )
    doc = r.json()["document"]
    assert doc["size"] == MAX_DOCUMENT_BYTES
    dl = ha.get(f"{HA_URL}/api/home_keeper/document/{asset['id']}/{doc['id']}")
    assert dl.status_code == 200
    assert len(dl.content) == MAX_DOCUMENT_BYTES
    assert dl.content[: len(head)] == head
    call_service(ha, "home_keeper", "delete_asset", {"asset_id": asset["id"]})


def test_upload_leaves_no_temp_files_behind(ha):
    # Uploads spool through <documents root>/.incoming/; every exit path must clear
    # that file, or a busy install slowly fills the config dir with 100 MB orphans.
    name = f"Doc temp probe {uuid.uuid4().hex[:8]}"
    asset = _provision(ha, name)
    url = f"{HA_URL}/api/home_keeper/document/{asset['id']}/{uuid.uuid4().hex}"
    # One accepted upload...
    ok = requests.post(
        url,
        files={"file": ("kept.pdf", PDF_BYTES, "application/pdf")},
        headers=_bearer(ha),
        timeout=30,
    )
    assert ok.status_code == 200, ok.text
    # ...and one rejected for type, which bails after the body is already on disk.
    bad = requests.post(
        f"{HA_URL}/api/home_keeper/document/{asset['id']}/{uuid.uuid4().hex}",
        files={
            "file": ("evil.exe", b"MZ\x90\x00not a pdf", "application/octet-stream")
        },
        headers=_bearer(ha),
        timeout=30,
    )
    assert bad.status_code == 400, bad.text
    # ...and a malformed body carrying two file parts, where the first temp file would
    # otherwise be orphaned when the second overwrites it.
    two = requests.post(
        f"{HA_URL}/api/home_keeper/document/{asset['id']}/{uuid.uuid4().hex}",
        files=[
            ("file", ("first.pdf", PDF_BYTES, "application/pdf")),
            ("file", ("second.pdf", PDF_BYTES, "application/pdf")),
        ],
        headers=_bearer(ha),
        timeout=30,
    )
    assert two.status_code == 200, two.text
    assert two.json()["document"]["filename"] == "second.pdf", "the last file wins"

    assert _incoming_temps() == [], f"temp uploads leaked: {_incoming_temps()}"
    call_service(ha, "home_keeper", "delete_asset", {"asset_id": asset["id"]})


def test_upload_over_document_limit_is_rejected(ha):
    # The other side of the ceiling: over the limit must come back as a 413 carrying a
    # JSON {message} that names it. The panel keys off exactly that — a JSON body means
    # "Home Keeper rejected this", while a non-JSON one means a proxy in front of HA
    # did, and the two get different advice (issue #159).
    name = f"Doc over-limit probe {uuid.uuid4().hex[:8]}"
    asset = _provision(ha, name)
    too_big = b"%PDF-1.7\n" + b"0" * (MAX_DOCUMENT_BYTES + 1024) + b"\n%%EOF"
    r = requests.post(
        f"{HA_URL}/api/home_keeper/document/{asset['id']}/{uuid.uuid4().hex}",
        files={"file": ("huge-manual.pdf", too_big, "application/pdf")},
        headers=_bearer(ha),
        timeout=120,
    )
    assert r.status_code == 413, f"expected 413, got {r.status_code} {r.text[:200]}"
    assert f"{MAX_DOCUMENT_BYTES // (1024 * 1024)} MB" in r.json()["message"]
    # Nothing was stored.
    after = next(a for a in _assets(ha) if a["id"] == asset["id"])
    assert not [d for d in after.get("documents", []) if d["kind"] == "file"]
    call_service(ha, "home_keeper", "delete_asset", {"asset_id": asset["id"]})


def test_document_view_requires_auth(ha):
    # The view is auth-gated: an unauthenticated GET is rejected.
    r = requests.get(f"{HA_URL}/api/home_keeper/document/whatever/whatever", timeout=10)
    assert r.status_code in (401, 403)


def test_sign_document_url_downloads_without_auth_header(ha):
    # Issue #161: sign_document_url is a *service*, unlike the existing
    # sign_document_url websocket command — the intended caller has no browser
    # session or websocket connection of its own (e.g. an MCP-connected agent).
    # The signed URL it returns must be fetchable with a bare, unauthenticated GET.
    name = f"Doc sign probe {uuid.uuid4().hex[:8]}"
    asset = _provision(ha, name)
    doc_id = uuid.uuid4().hex
    up = requests.post(
        f"{HA_URL}/api/home_keeper/document/{asset['id']}/{doc_id}",
        files={"file": ("manual.pdf", PDF_BYTES, "application/pdf")},
        headers=_bearer(ha),
        timeout=30,
    )
    assert up.status_code == 200, up.text

    resp = call_service(
        ha,
        "home_keeper",
        "sign_document_url",
        {"asset_id": asset["id"], "document_id": doc_id},
        return_response=True,
    )
    result = resp.get("service_response", resp)
    signed_url = result["url"]
    # Services use a shorter, service-specific TTL than the websocket-command/
    # dashboard-card path (1 hour): this URL needs no auth header, so it can end
    # up sitting in a model provider's request logs; 15 minutes is plenty for an
    # agent to fetch the file shortly after the service response.
    assert result["expires_in"] == 15 * 60
    # get_url(hass) resolves to whatever address HA considers itself reachable at
    # (e.g. the container's internal network IP), which the *test harness* may not
    # be able to reach directly even though a real client on HA's own network can.
    # Swap in the host/port this test suite talks to HA over (HA_URL) but keep the
    # signed path/query byte-for-byte, so the actual signature under test is
    # untouched — this is a test-harness networking detail, not part of what's
    # being verified.
    parsed = urlsplit(signed_url)
    assert parsed.scheme in ("http", "https")
    assert parsed.path == f"/api/home_keeper/document/{asset['id']}/{doc_id}"
    assert "authSig=" in parsed.query
    reachable_url = urlunsplit(urlsplit(HA_URL)[:2] + parsed[2:])

    # No Authorization header — a signed URL must not need one.
    dl = requests.get(reachable_url, timeout=10)
    assert dl.status_code == 200
    assert dl.content == PDF_BYTES
    call_service(ha, "home_keeper", "delete_asset", {"asset_id": asset["id"]})


BOILER = Path(__file__).parent / "media" / "manuals" / "boiler.pdf"


def test_585_a_service_call_adds_a_file_of_the_media_folders(ha):
    """The first example of the guide, for a tool that can only call services."""
    asset = _provision(ha, f"Boiler {uuid.uuid4().hex[:8]}")
    call_service(
        ha,
        "home_keeper",
        "add_asset_document",
        {
            "asset_id": asset["name"],
            "document": {"name": "Boiler manual"},
            "media_content_id": "media-source://media_source/local/manuals/boiler.pdf",
        },
    )
    [document] = next(a for a in _assets(ha) if a["id"] == asset["id"])["documents"]
    assert document["kind"] == "file"
    assert document["name"] == "Boiler manual"
    assert document["content_type"] == "application/pdf"
    served = ha.get(f"{HA_URL}/api/home_keeper/document/{asset['id']}/{document['id']}")
    assert served.content == BOILER.read_bytes()
    assert _incoming_temps() == []
    call_service(ha, "home_keeper", "delete_asset", {"asset_id": asset["id"]})


@pytest.fixture
def media_link():
    """A symlink in the media folder to a file outside it, as the container sees it."""
    link = BOILER.with_name("link.pdf")
    link.unlink(missing_ok=True)
    link.symlink_to("/config/configuration.yaml")
    yield
    link.unlink()


@pytest.mark.usefixtures("media_link")
@pytest.mark.parametrize("name", ["link.pdf", "missing.pdf", "../../etc/passwd.pdf"])
def test_585_a_media_id_with_no_usable_file_adds_nothing(ha, name):
    asset = _provision(ha, f"Boiler {uuid.uuid4().hex[:8]}")
    response = ha.post(
        f"{HA_URL}/api/services/home_keeper/add_asset_document",
        json={
            "asset_id": asset["id"],
            "document": {"name": "Boiler manual"},
            "media_content_id": f"media-source://media_source/local/manuals/{name}",
        },
    )
    assert response.status_code >= 400
    after = next(a for a in _assets(ha) if a["id"] == asset["id"])
    assert after.get("documents", []) == []
    assert _incoming_temps() == []
    call_service(ha, "home_keeper", "delete_asset", {"asset_id": asset["id"]})


GUIDE = Path(__file__).parents[2] / "docs" / "guide" / "automation" / "services.md"


@pytest.fixture
def downloader(ha):
    """The Downloader integration, set up as the guide shows it."""
    flows = f"{HA_URL}/api/config/config_entries/flow"
    flow = ha.post(flows, json={"handler": "downloader"}).json()
    folder = {"download_dir": "/media/downloads"}
    made = ha.post(f"{flows}/{flow['flow_id']}", json=folder).json()
    assert made["type"] == "create_entry", made
    yield
    entry_id = made["result"]["entry_id"]
    gone = ha.delete(f"{HA_URL}/api/config/config_entries/entry/{entry_id}")
    assert gone.status_code == 200


@pytest.fixture
def web():
    """A web server with pages that a test can change. Another path gives a 404, and
    ``/slow.pdf`` gives it after 4 seconds."""
    pages = {}

    class _Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/slow.pdf":
                time.sleep(4)
            body = pages.get(self.path)
            self.send_response(404 if body is None else 200)
            self.end_headers()
            self.wfile.write(body or b"")

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("0.0.0.0", 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://host.docker.internal:{server.server_port}", pages
    server.shutdown()
    server.server_close()


def _run_guide_script(ha, asset_id, url, file, timeout="00:05:00"):
    """Run the script of the guide with another address, and return the reply."""
    blocks = re.findall(r"```yaml\n(.*?)```", GUIDE.read_text(encoding="utf-8"), re.S)
    [block] = [b for b in blocks if "downloader.download_file" in b]
    script = (
        block.replace("https://example.com/boiler.pdf", url)
        .replace("file: boiler.pdf", f"file: {file}")
        .replace("asset_id: Boiler\n", f"asset_id: {asset_id}\n")
        .replace('timeout: "00:05:00"', f'timeout: "{timeout}"')
    )
    assert all(text in script for text in (url, file, asset_id, timeout))
    address = HA_URL.replace("http://", "ws://") + "/api/websocket"
    with websockets.sync.client.connect(address) as ws:
        ws.recv()
        token = ha.headers["Authorization"].split(" ", 1)[1]
        ws.send(json.dumps({"type": "auth", "access_token": token}))
        assert json.loads(ws.recv())["type"] == "auth_ok"
        command = {"type": "execute_script", **yaml.safe_load(script)}
        ws.send(json.dumps({"id": 1, **command}))
        return json.loads(ws.recv(timeout=60))


@pytest.mark.usefixtures("downloader")
def test_585_the_download_script_of_the_guide_adds_a_file_from_the_web(ha, web):
    """It works on a Home Assistant that waits for the download, and on one that does
    not. The same name again gives the new file, and a failed download adds nothing."""
    base, pages = web
    asset = _provision(ha, f"Boiler {uuid.uuid4().hex[:8]}")
    file = f"{uuid.uuid4().hex[:8]}.pdf"
    for body in (PDF_BYTES + b"first", PDF_BYTES + b"second"):
        pages["/a.pdf"] = body
        reply = _run_guide_script(ha, asset["id"], f"{base}/a.pdf", file)
        assert reply["success"], reply
        assert reply["result"]["response"] is None
        found = next(a for a in _assets(ha) if a["id"] == asset["id"])["documents"]
        document = found[-1]
        assert document["name"] == "Boiler manual"
        served = ha.get(
            f"{HA_URL}/api/home_keeper/document/{asset['id']}/{document['id']}"
        )
        assert served.content == body
    assert len(found) == 2
    # The file of the last download is still there, and the script must not add it.
    # The caller gets the failure: a 404, a refused connection, and a timeout.
    for url, timeout in (
        (f"{base}/missing.pdf", "00:00:30"),
        ("http://host.docker.internal:9/a.pdf", "00:00:30"),
        (f"{base}/slow.pdf", "00:00:01"),
    ):
        reply = _run_guide_script(ha, asset["id"], url, file, timeout)
        assert reply["success"], (url, reply)
        assert reply["result"]["response"] == {"error": "The download failed."}, url
    after = next(a for a in _assets(ha) if a["id"] == asset["id"])["documents"]
    assert after == found
    call_service(ha, "home_keeper", "delete_asset", {"asset_id": asset["id"]})


def _curl(ha, *args):
    """Run ``curl`` as the guide shows it."""
    command = ["curl", "--silent", "--show-error", "--fail-with-body"]
    command += ["-H", f"Authorization: {ha.headers['Authorization']}", *args]
    done = subprocess.run(command, capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stdout + done.stderr
    return json.loads(done.stdout)


def test_585_the_curl_example_of_the_guide_uploads_a_file(ha):
    """The second example of the guide, for a document and for the file of a part."""
    name = f"Boiler {uuid.uuid4().hex[:8]}"
    call_service(
        ha, "home_keeper", "add_asset", {"name": name, "parts": [{"name": "Filter"}]}
    )
    reply = _curl(
        ha,
        *("-X", "POST", "-H", "Content-Type: application/json", "-d", "{}"),
        f"{HA_URL}/api/services/home_keeper/list_assets?return_response",
    )
    assets = reply["service_response"]["assets"]
    asset = next(a for a in assets if a["name"] == name)
    file = ("-F", f"file=@{BOILER}")
    base = f"{HA_URL}/api/home_keeper"
    url = f"{base}/document/{asset['id']}/new"
    reply = _curl(ha, "-F", "name=Boiler manual", *file, url)
    uuid.UUID(reply["document"]["id"])
    assert reply["document"]["name"] == "Boiler manual"
    assert reply["asset"]["documents"] == [reply["document"]]
    part_id = asset["parts"][0]["id"]
    reply = _curl(ha, *file, f"{base}/part_document/{asset['id']}/{part_id}")
    assert reply["part"]["file_name"] == "boiler.pdf"
    call_service(ha, "home_keeper", "delete_asset", {"asset_id": asset["id"]})


def test_sign_document_url_unknown_document_errors(ha):
    name = f"Doc sign missing {uuid.uuid4().hex[:8]}"
    asset = _provision(ha, name)
    r = ha.post(
        f"{HA_URL}/api/services/home_keeper/sign_document_url",
        json={"asset_id": asset["id"], "document_id": "does-not-exist"},
    )
    assert r.status_code >= 400, "signing an unknown document must fail"
    call_service(ha, "home_keeper", "delete_asset", {"asset_id": asset["id"]})


def test_signed_url_cannot_be_used_to_upload(ha):
    """A signed URL is a *read* credential and must never become an upload primitive.

    GET and POST share one route here, and the signature is what makes the GET work
    with no auth header. Home Assistant only considers a signed request when
    ``request.method == "GET"`` (``homeassistant/components/http/auth.py``), so the
    POST should never authenticate — this pins that behaviour against the HA the
    suite actually runs, and covers the view's own check for the day it changes.
    """
    name = f"Doc signed-post probe {uuid.uuid4().hex[:8]}"
    asset = _provision(ha, name)
    doc_id = uuid.uuid4().hex
    up = requests.post(
        f"{HA_URL}/api/home_keeper/document/{asset['id']}/{doc_id}",
        files={"file": ("manual.pdf", PDF_BYTES, "application/pdf")},
        headers=_bearer(ha),
        timeout=30,
    )
    assert up.status_code == 200, up.text

    resp = call_service(
        ha,
        "home_keeper",
        "sign_document_url",
        {"asset_id": asset["id"], "document_id": doc_id},
        return_response=True,
    )
    parsed = urlsplit(resp.get("service_response", resp)["url"])
    reachable_url = urlunsplit(urlsplit(HA_URL)[:2] + parsed[2:])

    # The read the signature is for still works...
    assert requests.get(reachable_url, timeout=10).status_code == 200
    # ...but the same credential must not write.
    posted = requests.post(
        reachable_url,
        files={"file": ("planted.pdf", PDF_BYTES, "application/pdf")},
        timeout=30,
    )
    assert posted.status_code == 401, (
        f"a signed read URL was accepted for an upload: {posted.status_code}"
    )

    # And the upload really did not land: the document list is unchanged.
    after = next(a for a in _assets(ha) if a["id"] == asset["id"])
    assert len(after.get("documents", [])) == 1
    call_service(ha, "home_keeper", "delete_asset", {"asset_id": asset["id"]})
