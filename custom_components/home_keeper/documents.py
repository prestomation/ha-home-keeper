"""Pure (HA-free) helpers for uploaded asset documents.

The on-disk storage and HTTP view live in ``manuals.py`` (which needs Home
Assistant); the security-critical, side-effect-free pieces — magic-byte sniffing,
filename sanitization, the upload allowlist/size guard, and the path-traversal guard —
live here so they stay unit-testable without an HA runtime (see
``tests/unit/test_documents.py``). This module imports nothing from Home Assistant.
"""

from __future__ import annotations

import os
import re
import time
import unicodedata
import uuid
from collections.abc import Iterable, Mapping
from pathlib import Path, PurePath
from typing import Any
from urllib.parse import quote

from .assets import AssetValidationError
from .const import MAX_DOCUMENT_BYTES

# content-type -> canonical extension. The key set is the upload allowlist.
TYPE_EXTENSIONS = {
    "application/pdf": ".pdf",
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/webp": ".webp",
    "image/gif": ".gif",
}

_MAX_FILENAME_LEN = 120
# The same limit as a document name in ``assets``.
_MAX_DISPLAY_NAME_LEN = 200

# How many leading bytes ``sniff_content_type`` needs. The longest signature check
# reads ``data[8:12]`` (WebP), so 16 is comfortably enough — uploads are streamed to
# disk, and this is all that's kept in memory to identify the type.
SNIFF_BYTES = 16


def sniff_content_type(data: bytes) -> str | None:
    """Return the allowlisted content type *data* matches by magic bytes, or None."""
    if data.startswith(b"%PDF-"):
        return "application/pdf"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def safe_filename(name: str, content_type: str) -> str:
    """Sanitize an uploaded filename to a plain, extension-correct basename.

    Strips any path component, collapses unusual characters, guarantees a non-empty
    stem, and forces the canonical extension for *content_type* so the served file is
    typed consistently regardless of what the client claimed.
    """
    base = PurePath(str(name)).name
    base = re.sub(r"[^A-Za-z0-9._-]", "_", base).lstrip(".")
    stem = PurePath(base).stem or "document"
    stem = stem[:_MAX_FILENAME_LEN]
    return f"{stem}{TYPE_EXTENSIONS[content_type]}"


def display_filename(name: str) -> str:
    """Return the name of an uploaded file as a user reads it (B06-6).

    :func:`safe_filename` keeps only ASCII for the key on disk, so a name such as
    ``Инструкция.pdf`` becomes ``__________.pdf``. This keeps the real name for the
    display: the path is removed, the text is NFC-normalized, control characters
    are removed, and the length is capped. An empty result gives ``""``.
    """
    base = PurePath(str(name).replace("\\", "/")).name
    text = unicodedata.normalize("NFC", base)
    text = "".join(ch for ch in text if unicodedata.category(ch)[0] != "C")
    return text.strip()[:_MAX_DISPLAY_NAME_LEN].strip()


def content_disposition(filename: str, display_name: str = "") -> str:
    """Return the ``Content-Disposition`` value to serve a stored file with.

    *filename* is the ASCII key on disk. When *display_name* is set, an RFC 6266
    ``filename*`` gives the browser the real name in UTF-8 (B06-6). The display
    name gets the extension of *filename* when it does not have it, so the saved
    file still opens.
    """
    value = f'inline; filename="{filename}"'
    display = display_filename(display_name)
    if not display:
        return value
    suffix = PurePath(filename).suffix
    if suffix and not display.lower().endswith(suffix.lower()):
        display = f"{display}{suffix}"
    # Equivalent mutants: the default ``safe`` is "/", and display_filename keeps
    # only the last path part, so the name never holds a "/".
    return f"{value}; filename*=UTF-8''{quote(display, safe='')}"  # pragma: no mutate


def validate_upload_stream(filename: str, header: bytes, size: int) -> tuple[str, str]:
    """Validate a streamed upload from its first bytes and total size.

    The counterpart to :func:`validate_upload` for uploads that are written straight
    to disk and never held in memory (see ``manuals._parse_upload``): everything the
    checks need is the leading ``header`` (at least :data:`SNIFF_BYTES`) and the byte
    count. Returns ``(content_type, safe_filename)``.

    Raises :class:`AssetValidationError` when the file is empty, over the size ceiling,
    or not a recognized allowlisted type (sniffed by magic bytes — any client-declared
    MIME is ignored entirely). The returned content type is the sniffed one, so the
    stored metadata can't be spoofed by a misleading client header.
    """
    if size <= 0:
        raise AssetValidationError("uploaded file is empty")
    if size > MAX_DOCUMENT_BYTES:
        raise AssetValidationError(
            f"file exceeds the {MAX_DOCUMENT_BYTES // (1024 * 1024)} MB limit"
        )
    content_type = sniff_content_type(header)
    if content_type is None:
        raise AssetValidationError(
            "unsupported file type (allowed: PDF, PNG, JPEG, WebP, GIF)"
        )
    return content_type, safe_filename(filename, content_type)


def validate_upload(filename: str, data: bytes) -> tuple[str, str]:
    """Validate an in-memory uploaded blob; return ``(content_type, safe_filename)``.

    Thin wrapper over :func:`validate_upload_stream` for callers that already hold the
    whole file. The HTTP upload path does *not* — it streams to disk — so prefer the
    stream variant for anything that could be large.
    """
    return validate_upload_stream(filename, data[:SNIFF_BYTES], len(data))


def upload_document_id(requested: str, taken: Iterable[str]) -> str:
    """Return the id to store a new uploaded document under (B06-2).

    The client sends the id, and the file goes on disk under it before the
    metadata is saved. So an id that another document already has, or that is not
    a uuid in hex digits and hyphens only, gets a new uuid here, before any file is
    written. An id in another shape can put 2 records on one path (``part_<id>`` is
    a part's file key, and ``__`` splits the id from the file name).
    """
    if _is_plain_uuid(requested) and requested not in set(taken):
        return requested
    return str(uuid.uuid4())


def _is_plain_uuid(value: str) -> bool:
    """Whether *value* is a uuid written with hex digits and hyphens only."""
    if not isinstance(value, str) or not _HEX_ID.fullmatch(value):
        return False
    try:
        uuid.UUID(value)
    except ValueError:
        return False
    return True


_HEX_ID = re.compile(r"[0-9a-fA-F-]+")


def purge_stale_temps(tmp_root: Path, max_age_s: float) -> None:
    """Delete temp uploads old enough that no request can still be writing them.

    Deliberately age-based rather than a blanket wipe of *tmp_root*: the caller runs
    this at setup, which re-runs on every config entry *reload* while the upload view
    stays registered — clearing the directory outright could delete the temp file an
    in-flight upload is still writing, turning it into a 500 mid-transfer.
    """
    if not tmp_root.is_dir():
        return
    cutoff = time.time() - max_age_s
    for path in tmp_root.glob("upload-*"):
        try:
            if path.stat().st_mtime < cutoff:
                path.unlink(missing_ok=True)
        except OSError:
            # Raced with the upload that owns it, or it vanished — try again next time.
            continue


#: The ids of files in the media folders of Home Assistant. Another source can fetch or
#: make its media when it is asked for it, so only this one is accepted.
LOCAL_MEDIA_PREFIX = "media-source://media_source/"


class OutsideMediaError(AssetValidationError):
    """A path of a media file leads out of the media folders."""


def document_source(call: Mapping[str, Any]) -> str | None:
    """The field that gives the content of a new document, or None.

    *call* is the data of ``add_asset_document``. It must have exactly 1 source: None
    means that it has none, or more than 1. An empty value is no source. A new source
    joins ``sources`` here, and each caller then has 1 branch more.
    """
    sources = {
        "url": call["document"].get("url"),
        "media_content_id": call.get("media_content_id"),
    }
    given = [field for field, value in sources.items() if value not in (None, "")]
    return given[0] if len(given) == 1 else None


def media_document_refusal(media_content_id: str, document: dict) -> str | None:
    """Why a media file cannot become this *document*, as an error key, or None.

    Home Keeper reads the type, the size and the file name from the file, so the
    caller gives a name only. An empty url is no source, as in :func:`document_source`.
    """
    if not media_content_id.startswith(LOCAL_MEDIA_PREFIX):
        return "media_not_local"
    allowed = {"kind", "name"} if document.get("url") else {"kind", "name", "url"}
    if document.get("kind", "file") != "file" or document.keys() - allowed:
        return "media_document_fields"
    if not isinstance(document.get("name", ""), str | None):
        return "media_document_fields"
    return None


def resolve_media_file(path: Path, roots: Iterable[str]) -> Path:
    """Follow the links in *path* and assert that it stays in 1 of the media folders.

    Home Assistant checks the text of the path only, so a link in a media folder can
    lead to a file such as ``secrets.yaml``. Raises ``OSError`` if there is no file.
    """
    # ``Path.resolve`` raises ``RuntimeError`` for a loop of links before Python 3.13.
    real = Path(os.path.realpath(path, strict=True))
    if not any(real.is_relative_to(Path(root).resolve()) for root in roots):
        raise OutsideMediaError("media path escapes the media folders")
    return real


def safe_segment(value: str) -> str:
    """Reduce an id/filename to a single safe path segment (defense in depth)."""
    seg = re.sub(r"[^A-Za-z0-9._-]", "_", PurePath(str(value)).name).lstrip(".")
    if not seg or seg in (".", ".."):
        raise AssetValidationError("invalid document path")
    return seg


def resolve_under_root(root: Path, *parts: str) -> Path:
    """Join *parts* under *root* and assert the result stays inside it.

    Each part is first reduced to a safe single segment, then the fully-resolved path
    is checked to be relative to the resolved root — a belt-and-braces guard against a
    crafted asset/document id or filename escaping the storage tree (``..``, absolute
    paths, separators).
    """
    root = root.resolve()
    candidate = root.joinpath(*(safe_segment(p) for p in parts)).resolve()
    if not candidate.is_relative_to(root):
        raise AssetValidationError("document path escapes the storage root")
    return candidate


def document_path(root: Path, asset_id: str, document_id: str, filename: str) -> Path:
    """The on-disk path for an uploaded document, guarded against traversal."""
    return resolve_under_root(
        root, asset_id, f"{document_id}__{safe_segment(filename)}"
    )
