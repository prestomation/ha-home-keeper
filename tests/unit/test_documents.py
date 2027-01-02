"""Unit tests for the pure document helpers (``documents.py``).

These cover the security-critical, HA-free pieces of the offline-manuals feature:
magic-byte sniffing, filename sanitization, the upload allowlist/size guard, and the
path-traversal guard. The HA-bound storage/HTTP wiring lives in ``manuals.py`` and is
exercised by the Docker integration tests.
"""

import os
import uuid
from pathlib import Path

import hk_documents as d
import pytest
from asserts import raises_exactly
from hk_assets import AssetValidationError
from hypothesis import given, settings
from hypothesis import strategies as st

PDF = b"%PDF-1.7\n..."
PNG = b"\x89PNG\r\n\x1a\n\x00\x00"
JPEG = b"\xff\xd8\xff\xe0\x00\x10JFIF"
GIF = b"GIF89a\x01\x00"
WEBP = b"RIFF\x24\x00\x00\x00WEBPVP8 "


def test_sniff_recognizes_allowlisted_types():
    assert d.sniff_content_type(PDF) == "application/pdf"
    assert d.sniff_content_type(PNG) == "image/png"
    assert d.sniff_content_type(JPEG) == "image/jpeg"
    assert d.sniff_content_type(GIF) == "image/gif"
    assert d.sniff_content_type(WEBP) == "image/webp"


def test_sniff_rejects_unknown_bytes():
    assert d.sniff_content_type(b"MZ\x90\x00") is None  # an .exe
    assert d.sniff_content_type(b"") is None


def test_safe_filename_strips_path_and_forces_extension():
    assert d.safe_filename("../../etc/passwd", "application/pdf") == "passwd.pdf"
    out = d.safe_filename("My Manual (v2).pdf", "application/pdf")
    assert out.endswith(".pdf") and "Manual" in out and "/" not in out
    # A spoofed extension is replaced with the content type's canonical one.
    assert d.safe_filename("photo.exe", "image/png") == "photo.png"
    # An empty/dotfile name still yields a usable basename.
    assert d.safe_filename("", "application/pdf") == "document.pdf"
    assert d.safe_filename("...", "image/jpeg") == "document.jpg"


def test_safe_filename_caps_length():
    name = d.safe_filename("a" * 500 + ".pdf", "application/pdf")
    assert name.endswith(".pdf")
    assert len(name) <= 120 + len(".pdf")


def test_validate_upload_accepts_pdf_and_returns_sniffed_type():
    # The content type is sniffed from the bytes (no client-declared MIME is consulted).
    content_type, filename = d.validate_upload("manual.pdf", PDF)
    assert content_type == "application/pdf"
    assert filename == "manual.pdf"


def test_validate_upload_rejects_empty_oversized_and_unknown():
    with raises_exactly(AssetValidationError, "uploaded file is empty"):
        d.validate_upload("x.pdf", b"")
    with raises_exactly(
        AssetValidationError,
        "unsupported file type (allowed: PDF, PNG, JPEG, WebP, GIF)",
    ):
        d.validate_upload("x.exe", b"MZ\x90\x00garbage")
    # Declared via the stream variant so the ceiling can be exercised without
    # allocating MAX_DOCUMENT_BYTES of ballast in the test process.
    with raises_exactly(AssetValidationError, "file exceeds the 100 MB limit"):
        d.validate_upload_stream("big.pdf", PDF, d.MAX_DOCUMENT_BYTES + 1)


def test_validate_upload_stream_matches_the_in_memory_variant():
    # The HTTP path never holds the file, so it validates from (header, size) instead
    # of the whole blob — the two must agree on type, name and every rejection.
    assert d.validate_upload_stream("manual.pdf", PDF, len(PDF)) == d.validate_upload(
        "manual.pdf", PDF
    )
    with raises_exactly(AssetValidationError, "uploaded file is empty"):
        d.validate_upload_stream("x.pdf", PDF, 0)
    with raises_exactly(
        AssetValidationError,
        "unsupported file type (allowed: PDF, PNG, JPEG, WebP, GIF)",
    ):
        d.validate_upload_stream("x.exe", b"MZ\x90\x00garbage", 64)


def test_validate_upload_stream_accepts_exactly_the_ceiling():
    content_type, filename = d.validate_upload_stream(
        "huge.pdf", PDF, d.MAX_DOCUMENT_BYTES
    )
    assert (content_type, filename) == ("application/pdf", "huge.pdf")


def test_sniff_bytes_covers_every_signature():
    # validate_upload_stream only ever sees SNIFF_BYTES of the file, so a signature
    # that reads past it would silently stop matching.
    for sample in (PDF, PNG, JPEG, GIF, WEBP):
        assert d.sniff_content_type(sample[: d.SNIFF_BYTES]) == d.sniff_content_type(
            sample
        )


def test_purge_stale_temps_spares_uploads_still_in_flight(tmp_path):
    # The whole reason this is age-based: setup re-runs on a config entry reload while
    # the upload view stays registered, so a blanket wipe would delete the temp file a
    # live upload is still writing. A fresh file must survive; an old one must not.
    fresh = tmp_path / "upload-live"
    fresh.write_bytes(b"partial")
    stale = tmp_path / "upload-abandoned"
    stale.write_bytes(b"leftover from a crash")
    os.utime(stale, (0, 0))  # epoch — unambiguously older than any cutoff

    d.purge_stale_temps(tmp_path, max_age_s=3600)

    assert fresh.exists(), "an in-flight upload must not be deleted"
    assert not stale.exists(), "a stray temp upload must be reclaimed"


def test_purge_stale_temps_ignores_foreign_files_and_missing_dir(tmp_path):
    # Only our own upload-* temps are ours to delete...
    other = tmp_path / "something-else"
    other.write_bytes(b"not ours")
    os.utime(other, (0, 0))
    d.purge_stale_temps(tmp_path, max_age_s=0)
    assert other.exists()
    # ...and a missing directory (nothing uploaded yet) is not an error.
    d.purge_stale_temps(tmp_path / "nope", max_age_s=0)


def test_purge_stale_temps_survives_an_unremovable_entry(tmp_path):
    # An entry that can't be deleted (here a directory, which unlink refuses) must not
    # abort the sweep — the real-world version is losing a race with the upload that
    # owns the file, and the rest of the strays still need reclaiming.
    blocker = tmp_path / "upload-directory"
    blocker.mkdir()
    os.utime(blocker, (0, 0))
    stale = tmp_path / "upload-stale"
    stale.write_bytes(b"leftover")
    os.utime(stale, (0, 0))

    d.purge_stale_temps(tmp_path, max_age_s=0)

    assert blocker.is_dir(), "an undeletable entry is skipped, not fatal"
    assert not stale.exists(), "the sweep continues past it"


def test_safe_segment_reduces_or_rejects():
    assert d.safe_segment("abc-123") == "abc-123"
    # Separators are reduced to the basename (never escape via the path).
    assert d.safe_segment("/etc/passwd") == "passwd"
    assert d.safe_segment("a/b") == "b"
    # Pure traversal / empty markers have no usable basename — rejected outright.
    for bad in ("..", ".", "", "/", "../.."):
        with raises_exactly(AssetValidationError, "invalid document path"):
            d.safe_segment(bad)


def test_resolve_under_root_keeps_paths_inside_root(tmp_path: Path):
    root = tmp_path / "documents"
    p = d.resolve_under_root(root, "asset1", "doc1__manual.pdf")
    assert p.is_relative_to(root.resolve())
    assert p.name == "doc1__manual.pdf"


def test_resolve_under_root_blocks_escape(tmp_path: Path):
    root = tmp_path / "documents"
    rroot = root.resolve()
    # Components with separators are reduced to a basename, so the result stays inside
    # the root rather than escaping it.
    for asset_id in ("../../etc", "/abs", "a/b/c"):
        p = d.resolve_under_root(root, asset_id, "doc__x.pdf")
        assert p.is_relative_to(rroot)
        assert ".." not in p.parts
    # A pure traversal/empty marker has no usable basename — rejected outright.
    for asset_id in ("..", ".", ""):
        with raises_exactly(AssetValidationError, "invalid document path"):
            d.resolve_under_root(root, asset_id, "doc__x.pdf")


def test_document_path_composes_id_and_filename(tmp_path: Path):
    root = tmp_path / "documents"
    p = d.document_path(root, "asset-1", "doc-9", "manual.pdf")
    assert p.parent.name == "asset-1"
    assert p.name == "doc-9__manual.pdf"
    assert p.is_relative_to(root.resolve())


_FREE = "3f2b8c1e-6d4a-4b7e-9c2d-1a5e7f9b0c3d"
_TAKEN = "a1b2c3d4-e5f6-4a7b-8c9d-0e1f2a3b4c5d"


def _is_fresh_uuid(value: str) -> bool:
    return str(uuid.UUID(value)) == value and value not in (_FREE, _TAKEN)


@pytest.mark.parametrize("requested", [_FREE, _FREE.upper(), _FREE.replace("-", "")])
def test_b06_2_a_free_uuid_is_kept(requested):
    """B06-2: the id the panel mints (or a hex uuid a script sends) is kept."""
    assert d.upload_document_id(requested, [_TAKEN]) == requested
    assert d.upload_document_id(requested, iter([])) == requested


def test_b06_2_a_taken_id_gets_a_new_uuid_before_the_file_is_written():
    """B06-2: a re-used id must never name the path of an existing document."""
    new_id = d.upload_document_id(_TAKEN, (i for i in [_FREE, _TAKEN]))
    assert _is_fresh_uuid(new_id)


@pytest.mark.parametrize(
    "requested",
    [
        "A__B",  # the "__" delimiter: aliases another id's file name
        "part_p1",  # a part's file key
        "{" + _FREE + "}",  # a uuid to the parser, but not only hex and hyphens
        "urn:uuid:" + _FREE,
        "abc",  # hex, but not a uuid
        "-" * 36,
        "",
        None,
    ],
)
def test_b06_2_an_id_that_is_not_a_plain_uuid_is_replaced(requested):
    new_id = d.upload_document_id(requested, [])
    assert _is_fresh_uuid(new_id)
    assert new_id != requested


@pytest.mark.parametrize(
    ("raw", "shown"),
    [
        ("Инструкция.pdf", "Инструкция.pdf"),
        ("说明书.pdf", "说明书.pdf"),
        # NFD (a combining umlaut, as macOS sends it) becomes NFC.
        ("Ku\u0308hlschrank.pdf", "K\u00fchlschrank.pdf"),
        ("C:\\Users\\me\\Garantie.pdf", "Garantie.pdf"),
        ("../../etc/manual.pdf", "manual.pdf"),
        ("  bad\x00\nname\u200b.pdf  ", "badname.pdf"),
        ("", ""),
    ],
)
def test_b06_6_display_filename_keeps_the_real_name(raw, shown):
    assert d.display_filename(raw) == shown
    # The key on disk stays ASCII only.
    if raw:
        assert d.safe_filename(raw, "application/pdf").isascii()


def test_b06_6_display_filename_is_capped():
    assert d.display_filename("Ж" * 300 + ".pdf") == "Ж" * 200


def test_b06_6_content_disposition_without_a_display_name():
    assert d.content_disposition("manual.pdf") == 'inline; filename="manual.pdf"'
    assert d.content_disposition("manual.pdf", " ") == 'inline; filename="manual.pdf"'


def test_b06_6_content_disposition_carries_the_utf8_name():
    assert d.content_disposition("__________.pdf", "Инструкция.pdf") == (
        'inline; filename="__________.pdf"; '
        "filename*=UTF-8''%D0%98%D0%BD%D1%81%D1%82%D1%80%D1%83%D0%BA%D1%86%D0%B8%D1%8F.pdf"
    )


def test_b06_6_content_disposition_adds_the_missing_extension():
    assert d.content_disposition("w.PDF", "My warranty") == (
        "inline; filename=\"w.PDF\"; filename*=UTF-8''My%20warranty.PDF"
    )
    # An extension in another case is not added twice.
    assert d.content_disposition("w.pdf", "Scan.PDF").endswith("''Scan.PDF")
    # A stored name with no extension adds none.
    assert d.content_disposition("w", "Scan").endswith("''Scan")


def test_b06_9_manuals_resolves_paths_only_off_the_event_loop():
    """``Path.resolve`` reads the file system, so no coroutine may call it.

    ``_document_path`` and ``resolve_under_root`` resolve the path. In
    ``manuals.py`` they must run only in a plain function (an executor job), never
    directly in an ``async def`` body.
    """
    import ast

    source = (
        Path(__file__).resolve().parents[2]
        / "custom_components"
        / "home_keeper"
        / "manuals.py"
    ).read_text(encoding="utf-8")
    blocking = {"_document_path", "resolve_under_root"}
    offenders: list[str] = []

    def visit(node: ast.AST, in_async: bool, scope: str) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.AsyncFunctionDef):
                visit(child, True, child.name)
            elif isinstance(child, (ast.FunctionDef, ast.Lambda)):
                visit(child, False, getattr(child, "name", "lambda"))
            else:
                if isinstance(child, ast.Call):
                    func = child.func
                    name = (
                        func.attr
                        if isinstance(func, ast.Attribute)
                        else (func.id if isinstance(func, ast.Name) else "")
                    )
                    if name in blocking and in_async:
                        offenders.append(f"{scope}:{child.lineno}")
                visit(child, in_async, scope)

    visit(ast.parse(source), False, "<module>")
    assert offenders == []


# ── files of the media folders (#585) ────────────────────────────────────────
BOILER = "media-source://media_source/local/manuals/boiler.pdf"


@pytest.mark.parametrize(
    ("document", "media", "source"),
    [
        ({"url": "https://e.com"}, {}, "url"),
        ({"url": "https://e.com"}, {"media_content_id": ""}, "url"),
        ({"url": "https://e.com"}, {"media_content_id": None}, "url"),
        ({}, {"media_content_id": BOILER}, "media_content_id"),
        ({"url": ""}, {"media_content_id": BOILER}, "media_content_id"),
        ({"url": None}, {"media_content_id": BOILER}, "media_content_id"),
        ({"url": "https://e.com"}, {"media_content_id": BOILER}, None),
        ({"name": "Manual"}, {}, None),
        ({"url": ""}, {"media_content_id": ""}, None),
    ],
)
def test_a_document_has_exactly_1_source(document, media, source):
    assert d.document_source({"document": document, **media}) == source


@pytest.mark.parametrize(
    ("media_content_id", "document", "key"),
    [
        (BOILER, {"name": "Boiler"}, None),
        (BOILER, {}, None),
        (BOILER, {"kind": "file", "name": "Boiler"}, None),
        (BOILER, {"kind": "link", "name": "Boiler"}, "media_document_fields"),
        (BOILER, {"url": "https://example.com"}, "media_document_fields"),
        (BOILER, {"url": "", "name": "Boiler"}, None),
        (BOILER, {"url": None}, None),
        (BOILER, {"url": "", "size": 1}, "media_document_fields"),
        (BOILER, {"name": "x", "size": 1}, "media_document_fields"),
        (BOILER, {"name": None}, None),
        (BOILER, {"name": False}, "media_document_fields"),
        (BOILER, {"name": ["x"]}, "media_document_fields"),
        ("media-source://tts/cloud?message=x", {}, "media_not_local"),
        ("media-source://media_source", {}, "media_not_local"),
        ("media-source://media_source_2/a.pdf", {}, "media_not_local"),
        ("https://example.com/a.pdf", {}, "media_not_local"),
        ("x" + BOILER, {}, "media_not_local"),
        ("https://example.com/a.pdf", {"url": "x"}, "media_not_local"),
    ],
)
def test_media_document_refusal(media_content_id, document, key):
    assert d.media_document_refusal(media_content_id, document) == key


@pytest.fixture(scope="module")
def media_tree(tmp_path_factory):
    """2 media folders and a private folder, with links between them."""
    base = tmp_path_factory.mktemp("media_tree").resolve()
    for folder in ("media/sub", "nas", "media2", "private"):
        (base / folder).mkdir(parents=True)
        (base / folder / "a.pdf").write_bytes(PDF)
    (base / "media" / "a.pdf").write_bytes(PDF)
    for name, target in {
        "media/out": base / "private",
        "media/out.pdf": base / "private" / "a.pdf",
        "media/near": base / "media2",
        "media/nas": base / "nas",
        "media/up": base / "media" / "sub" / "..",
        "media/chain": base / "media" / "out",
        "media/loop": base / "media" / "loop",
        "media/gone": base / "media" / "missing",
        "private/back": base / "media",
        "root": base / "media",
    }.items():
        (base / name).symlink_to(target)
    return base


_NAMES = (
    "a.pdf sub out out.pdf near nas up chain loop gone back private media media2 .. ."
)
_SEGMENTS = st.sampled_from(_NAMES.split())


@pytest.mark.property
@settings(max_examples=500, deadline=None, derandomize=True, database=None)
@given(st.lists(_SEGMENTS, max_size=6), st.sampled_from(["media", "root"]))
def test_a_media_file_never_leaves_the_media_folders(media_tree, parts, root):
    """The oracle is the kernel: it opens the path and reports the file it got."""
    roots = [str(media_tree / root), str(media_tree / "nas")]
    path = Path(roots[0], *parts)
    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError:
        # Before Python 3.13, ``realpath`` accepts ``a.pdf/..``, which the kernel does
        # not. Home Assistant refuses ``..`` before this step. The result stays inside.
        refusals = (OSError, d.OutsideMediaError) if ".." in parts else OSError
        try:
            real = d.resolve_media_file(path, roots)
        except refusals:
            return
        assert ".." in parts
        assert any(real.is_relative_to(media_tree / name) for name in ("media", "nas"))
        return
    try:
        inside = {(media_tree / name) for name in ("media", "nas")}
        folders = [
            folder
            for base in inside
            for folder in (base, *base.rglob("*"))
            if not folder.is_symlink()
        ]
        allowed = any(
            os.path.samestat(os.fstat(fd), os.stat(folder)) for folder in folders
        )
    finally:
        os.close(fd)
    if allowed:
        real = d.resolve_media_file(path, roots)
        assert os.path.samefile(real, path)
        assert os.path.realpath(real) == str(real)
    else:
        with raises_exactly(
            d.OutsideMediaError, "media path escapes the media folders"
        ):
            d.resolve_media_file(path, roots)


@pytest.mark.property
@settings(max_examples=300, deadline=None, derandomize=True, database=None)
@given(st.text(max_size=300))
def test_each_file_name_stays_in_the_folder_of_its_appliance(name):
    """The name of a media file is free text, as the name of an upload is."""
    content_type, safe = d.validate_upload_stream(name, PDF, len(PDF))
    assert content_type == "application/pdf"
    assert safe.endswith(".pdf")
    assert safe.isascii() and "/" not in safe and not safe.startswith(".")
    root = Path("/store")
    path = d.document_path(root, "a1", "d1", safe)
    assert path == root / "a1" / f"d1__{safe}"
    shown = d.display_filename(name)
    assert len(shown) <= 200 and "/" not in shown and shown == shown.strip()
