"""Asset (appliance) model helpers for Home Keeper.

An *asset* is a physical thing you keep — a fridge, a furnace, an under-sink RO
unit — that maintenance tasks (and, later, batteries / other metadata) hang off
of. Like tasks, an asset is stored as a plain JSON-serializable ``dict`` so it
round-trips through HA's ``Store`` and the websocket/service APIs untouched.

Concerns living in one record (see ``docs/design/appliances.md``):

1. **Virtual-device provision** — when an appliance has no Home Assistant device
   to attach to, Home Keeper registers a real registry device for it
   (``kind == "virtual"``). Its registry identifier is
   ``(DOMAIN, f"{ASSET_IDENTIFIER_PREFIX}_{asset_id}")`` so it never collides with
   the per-task self-owned devices, which key on the bare task id.
2. **Asset metadata** — descriptive/temporal attributes (purchase/install/warranty
   dates, cost, vendor, manual link, notes) that can also enrich an *existing*
   device from another integration (``kind == "existing"``), without owning it.
3. **Parts / wear items** — a structured list of components (filters, bulbs, anode
   rods, shade material). A ``wear`` part with a replacement interval drives a
   maintenance task elsewhere (see ``store.reconcile_part_tasks``).
4. **Relationships** — ``parent_asset_id`` makes a virtual asset a *subdevice* of
   another virtual asset (native ``via_device`` hierarchy); ``related_device_ids``
   loosely associates arbitrary registry devices (including foreign ones HA won't
   let us reparent), surfaced only in the panel.

This module imports nothing from Home Assistant so it stays unit-testable; HA
specifics (the current time, the area/device registries) are injected or validated
by the caller.
"""

from __future__ import annotations

import copy
import decimal
import functools
import math
import re
import uuid
from collections.abc import Callable, Container, Iterable
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from babel import Locale, UnknownLocaleError
from babel.numbers import get_decimal_symbol

from .const import (
    ASSET_IDENTIFIER_PREFIX,
    ASSET_KIND_VIRTUAL,
    ASSET_KINDS,
    DOMAIN,
    MAX_COMPLETION_HISTORY,
    MAX_EXTERNAL_ID_LEN,
    MAX_INTERVAL,
    MAX_RECORD_ID_LEN,
    MAX_URL_LEN,
    MAX_USE_NOUN_LEN,
    MAX_USE_TARGET,
    MIN_USE_RETENTION,
    PART_ACTION_REPLACE,
    PART_ACTIONS,
    PART_CONSUMABLE,
    PART_REPLACE_UNITS,
    PART_ROLE_REPLACE,
    PART_ROLE_USE,
    PART_TYPES,
    PART_WEAR,
    UNIT_USES,
    UNITS,
)
from .models import TaskValidationError, normalize_tag_id


class AssetValidationError(ValueError):
    """Raised when asset input fails validation."""


# Structured text fields kept verbatim. These are special: they sync into the Home
# Assistant device registry (they title/brand/identify the device card —
# ``manufacturer``/``model`` and ``serial_number`` map onto the matching ``DeviceInfo``
# fields), so they stay first-class rather than folding into the free-form ``metadata``
# list below. ``icon`` and ``cost`` (-> the appliance report value rollup) are likewise
# structured but validated separately, as is the ``documents`` list below.
_TEXT_FIELDS = (
    "manufacturer",
    "model",
    "serial_number",
)

# Free-form prose about the appliance ("the filter is behind the kick plate…").
# Normalized exactly like ``_TEXT_FIELDS`` — stripped, absent becomes ``""`` — but kept
# in its own tuple because it deliberately does *not* sync into the device registry:
# it is long-form text the panel renders as Markdown, not an identity field that
# belongs on the device card.
_PROSE_FIELDS = ("notes",)

# Every verbatim-kept text field, in the order they are normalized.
_ALL_TEXT_FIELDS = (*_TEXT_FIELDS, *_PROSE_FIELDS)

# Free-form metadata: an ordered list of typed entries the user can shape however
# they like (serial numbers, warranty/purchase/install dates, provider, links…),
# replacing the old prescriptive per-field set. Each entry is
# ``{id, type, label, value[, track]}``. A ``date`` entry with ``track`` set becomes
# a real ``date`` sensor on the asset's device page (so e.g. "warranty expiring in
# 30 days -> notify" still works natively, but only for dates you opt in to track).
METADATA_TYPES = ("text", "link", "date")

# Per-asset documents: an ordered list of manuals / warranties / receipts. Each entry
# is EITHER an external ``link`` (an http(s) ``url``) OR an uploaded ``file`` stored on
# disk and served back through the document HTTP view. For a ``file`` entry the binary
# lives under the config dir (see ``manuals.py``); the record only carries the metadata
# (``filename``/``content_type``/``size``) needed to locate and serve it. Each entry is
# ``{id, kind, name, created[, url | filename, content_type, size]}``.
DOCUMENT_KINDS = ("link", "file")
_ALLOWED_DOC_CONTENT_TYPES = frozenset(
    {"application/pdf", "image/png", "image/jpeg", "image/webp", "image/gif"}
)
_MAX_DOC_NAME_LEN = 200
# Bound the per-asset documents list (the whole asset map is one JSON document that's
# rewritten on every save, and each file can be up to MAX_DOCUMENT_BYTES on disk).
_MAX_DOCUMENTS = 50

_MAX_URL_LEN = MAX_URL_LEN
_ICON_RE = re.compile(r"^[a-z0-9-]+:[a-z0-9-]+$")

# Spare quantities are decimal. Three places is enough for the units people actually
# keep stock in (millilitres of softener, metres of trimmer line, thirds of a bottle)
# while staying far short of the noise floor of a binary float.
_STOCK_DECIMALS = 3
# The same three places as a Decimal step, for the one place that has to round the
# way JavaScript's toFixed does rather than the way Python's round does. See
# ``format_quantity``.
_QUANTUM = Decimal(1).scaleb(-_STOCK_DECIMALS)
# Digits to quantize with. A double runs to 309 integer digits and 1074 fractional
# ones, and the default 28-digit context raises on anything past about 1e25 — which
# is a poor way for a formatter to behave, however unreachable the input.
_QUANTIZE_PRECISION = 400
# A unit is a short label rendered beside a number ("ml", "m", "bottles"), not prose.
_MAX_UNIT_LEN = 16
# Where a part is kept, in the words of the user ("basket under the sink").
_MAX_WHERE_LEN = 80


def _is_safe_basename(name: str) -> bool:
    """True when *name* is a plain filename (no path separators or traversal)."""
    return bool(name) and name not in (".", "..") and not re.search(r"[/\\]", name)


def _require(data: dict, key: str) -> Any:
    if key not in data or data[key] in (None, ""):
        raise AssetValidationError(f"missing required field: {key!r}")
    return data[key]


def asset_device_identifier(asset_id: str) -> tuple[str, str]:
    """Registry identifier for a virtual asset device.

    Prefixed so it never collides with a per-task self-owned device, which keys on
    the bare task id ``(DOMAIN, task_id)``.
    """
    return (DOMAIN, f"{ASSET_IDENTIFIER_PREFIX}_{asset_id}")


def _normalize_date(value: Any, field: str) -> str | None:
    """Validate and normalize a metadata date to an ISO ``YYYY-MM-DD`` string."""
    if value in (None, ""):
        return None
    if isinstance(value, date) and not isinstance(value, datetime):
        return value.isoformat()
    text = str(value)
    # Accept a full datetime too (panel may send one) but store just the date.
    try:
        return date.fromisoformat(text[:10]).isoformat()
    except (TypeError, ValueError) as err:
        raise AssetValidationError(
            f"invalid date for {field!r}: {value!r} (expected YYYY-MM-DD)"
        ) from err


def _normalize_cost(value: Any) -> float | None:
    if value in (None, ""):
        return None
    try:
        cost = float(value)
    except (TypeError, ValueError) as err:
        raise AssetValidationError("cost must be a number") from err
    # NaN and the infinities pass float() and every bound check below. They would
    # make the appliance report totals NaN (B05-7).
    if not math.isfinite(cost):
        raise AssetValidationError("cost must be a number")
    if cost < 0:
        raise AssetValidationError("cost must not be negative")
    return cost


def _normalize_http_url(value: Any, field: str) -> str:
    """Validate an http(s) URL: empty allowed, else http(s) within a size bound."""
    if value in (None, ""):
        return ""
    text = str(value).strip()
    if len(text) > _MAX_URL_LEN:
        raise AssetValidationError(f"{field} is too long")
    scheme = text.split("://", 1)[0].lower() if "://" in text else ""
    if scheme not in ("http", "https"):
        raise AssetValidationError(f"{field} must be an http(s) URL")
    return text


def _normalize_metadata(value: Any) -> list[dict]:
    """Validate and normalize the free-form ``metadata`` list.

    Each entry is ``{id, type, label, value[, track]}``. ``label`` is required;
    ``value`` is validated per type (date -> ISO ``YYYY-MM-DD``, link -> http(s)
    URL, text -> verbatim). ``track`` is only meaningful for a ``date`` entry (it
    opts that date into a tracked sensor). Entry ids are unique — collisions from
    a misbehaving caller are regenerated.
    """
    if value in (None, ""):
        return []
    if not isinstance(value, list):
        raise AssetValidationError("metadata must be a list")
    entries = [_normalize_metadata_entry(entry) for entry in value]
    seen: set[str] = set()
    for entry in entries:
        if entry["id"] in seen:
            entry["id"] = str(uuid.uuid4())
        seen.add(entry["id"])
    return entries


def _normalize_metadata_entry(raw: Any) -> dict:
    if not isinstance(raw, dict):
        raise AssetValidationError("each metadata entry must be an object")
    mtype = raw.get("type", "text")
    if mtype not in METADATA_TYPES:
        raise AssetValidationError(f"invalid metadata type: {mtype!r}")
    # A key that is present with null must read as empty, not as the text "None",
    # and a YAML boolean must be refused, not stored as "True" (B05-8).
    raw_label = _reject_boolean(raw.get("label"), "metadata label")
    label = "" if raw_label is None else str(raw_label).strip()
    if not label:
        raise AssetValidationError("metadata label must not be empty")
    entry: dict[str, Any] = {
        "id": _record_id(raw),
        "type": mtype,
        "label": label,
    }
    if mtype == "date":
        entry["value"] = _normalize_date(raw.get("value"), label) or ""
        entry["track"] = bool(raw.get("track"))
    elif mtype == "link":
        entry["value"] = _normalize_http_url(raw.get("value"), label)
    else:
        value = _reject_boolean(raw.get("value"), "metadata value")
        entry["value"] = "" if value is None else str(value).strip()
    return entry


def _normalize_documents(value: Any) -> list[dict]:
    """Validate and normalize the per-asset ``documents`` list.

    Each entry is ``{id, kind, name, created[, url | filename, content_type, size]}``.
    A ``link`` carries an http(s) ``url``; a ``file`` carries backend-managed
    ``filename``/``content_type``/``size`` for the on-disk blob. Entry ids are unique
    — collisions from a misbehaving caller are regenerated.
    """
    if value in (None, ""):
        return []
    if not isinstance(value, list):
        raise AssetValidationError("documents must be a list")
    if len(value) > _MAX_DOCUMENTS:
        raise AssetValidationError(
            f"an appliance can have at most {_MAX_DOCUMENTS} documents"
        )
    entries = [_normalize_document_entry(entry) for entry in value]
    seen: set[str] = set()
    for entry in entries:
        if entry["id"] in seen:
            entry["id"] = str(uuid.uuid4())
        seen.add(entry["id"])
    return entries


def _normalize_document_entry(raw: Any) -> dict:
    """Validate a single document entry (a link or an uploaded file).

    ``created`` is backend-managed (stamped by the store on add) and preserved
    verbatim when present. ``filename``/``content_type``/``size`` are likewise
    backend-managed — the binary itself is validated by ``manuals.validate_upload``
    at upload time; here we only enforce a safe basename and the type allowlist so a
    crafted ``file`` entry can't escape the storage root.
    """
    if not isinstance(raw, dict):
        raise AssetValidationError("each document must be an object")
    kind = raw.get("kind", "link")
    if kind not in DOCUMENT_KINDS:
        raise AssetValidationError(f"invalid document kind: {kind!r}")
    name = str(_reject_boolean(raw.get("name"), "document name") or "").strip()
    if len(name) > _MAX_DOC_NAME_LEN:
        raise AssetValidationError("document name is too long")
    entry: dict[str, Any] = {
        "id": _record_id(raw),
        "kind": kind,
        "created": str(raw.get("created") or ""),
    }
    if kind == "link":
        entry["url"] = _normalize_http_url(raw.get("url"), "document url")
        # A link with no name falls back to its host so the panel never renders blank.
        entry["name"] = name or _url_host(entry["url"])
    else:  # file
        filename = str(raw.get("filename", "")).strip()
        if not _is_safe_basename(filename):
            raise AssetValidationError("document filename is invalid")
        content_type = str(raw.get("content_type", "")).strip().lower()
        if content_type not in _ALLOWED_DOC_CONTENT_TYPES:
            raise AssetValidationError(f"unsupported document type: {content_type!r}")
        size = raw.get("size")
        if size is None or size == "":
            entry["size"] = 0
        else:
            try:
                entry["size"] = max(0, int(size))
            # int() of an infinite float raises OverflowError (B05-6).
            except (TypeError, ValueError, OverflowError) as err:
                raise AssetValidationError("document size must be an integer") from err
        entry["filename"] = filename
        entry["content_type"] = content_type
        entry["name"] = name or filename
    return entry


def _url_host(url: str) -> str:
    """Best-effort host of an http(s) URL for a fallback document name."""
    rest = url.split("://", 1)[-1]
    return rest.split("/", 1)[0] or url


def _merge_documents(existing: list[dict], incoming: list[dict]) -> list[dict]:
    """Reconcile a generic asset write's ``documents`` against the stored list.

    ``file`` documents own an on-disk blob, so they are **upload-only**: managed solely
    by the upload view and the ``*_asset_document`` services, never by the generic
    ``add_asset`` / ``update_asset`` write. This keeps the two in sync — a generic
    write can't inject a phantom ``file`` entry (no blob behind it) and, by always
    carrying the stored ``file`` entries through, can't orphan a blob by omitting one.
    The generic write therefore controls only the ``link`` documents.
    """
    files = [d for d in existing if d.get("kind") == "file"]
    links = [d for d in incoming if d.get("kind") == "link"]
    # A link that reuses the id of a stored file gets a new id, as in
    # append_document. Otherwise a removal of the link removes the file and its
    # blob (B05-4).
    file_ids = {d.get("id") for d in files}
    for link in links:
        if link.get("id") in file_ids:
            link["id"] = str(uuid.uuid4())
    return [*files, *links]


def _require_link_url(entry: dict) -> None:
    """Refuse a link document with no URL.

    A link with an empty URL opens nothing, and the panel and the card hide it. Only
    the paths that write one document check this (F08-5). The list normalizer does
    not: it runs on every appliance save, so a link stored empty before this check
    would make each later save of that appliance fail.
    """
    if entry["kind"] == "link" and not entry["url"]:
        raise AssetValidationError("a link document needs a url")


def append_document(asset: dict, raw: Any, *, created: str) -> dict:
    """Validate *raw* as a new document and append it to *asset* (in place).

    *created* is the ISO timestamp the store stamps on add (this module is HA-free
    and has no clock). Returns the appended entry. A colliding id is regenerated so
    the documents list stays uniquely keyed.
    """
    documents = asset.get("documents")
    if not isinstance(documents, list):
        documents = []
    if len(documents) >= _MAX_DOCUMENTS:
        raise AssetValidationError(
            f"an appliance can have at most {_MAX_DOCUMENTS} documents"
        )
    entry = _normalize_document_entry({**raw, "created": created})
    _require_link_url(entry)
    if entry["id"] in {d.get("id") for d in documents}:
        entry["id"] = str(uuid.uuid4())
    documents.append(entry)
    asset["documents"] = documents
    return entry


def remove_document(asset: dict, document_id: str) -> dict | None:
    """Remove the document with *document_id* from *asset* (in place).

    Returns the removed entry (so the caller can delete its on-disk blob), or
    ``None`` when no such document exists.
    """
    documents = asset.get("documents") or []
    for index, document in enumerate(documents):
        if document.get("id") == document_id:
            removed = documents.pop(index)
            asset["documents"] = documents
            return removed
    return None


def update_document(asset: dict, document_id: str, changes: Any) -> dict | None:
    """Edit an existing document in place; return the updated entry or ``None``.

    A ``link`` can change its ``name`` and ``url``; a ``file`` is upload-only so only
    its display ``name`` is editable (its blob/filename/type are immutable here — to
    replace the file, remove it and upload again). The entry is re-validated, its
    ``id``/``kind``/``created`` preserved. ``None`` when no such document exists.
    """
    if not isinstance(changes, dict):
        raise AssetValidationError("document changes must be an object")
    documents = asset.get("documents") or []
    for index, document in enumerate(documents):
        if document.get("id") != document_id:
            continue
        merged = dict(document)
        if "name" in changes:
            merged["name"] = changes["name"]
        if document.get("kind") == "link" and "url" in changes:
            merged["url"] = changes["url"]
        updated = _normalize_document_entry(merged)
        _require_link_url(updated)
        documents[index] = updated
        asset["documents"] = documents
        return updated
    return None


def _normalize_icon(value: Any) -> str:
    """Validate an optional MDI-style icon (e.g. ``mdi:piano``); empty allowed."""
    if value in (None, ""):
        return ""
    text = str(value).strip().lower()
    if not _ICON_RE.match(text):
        raise AssetValidationError("icon must look like 'mdi:name'")
    return text


def _normalize_interval(value: Any) -> int | None:
    if value in (None, ""):
        return None
    try:
        interval = int(value)
    # int() of an infinite float raises OverflowError (B05-6).
    except (TypeError, ValueError, OverflowError) as err:
        raise AssetValidationError("replace_interval must be an integer") from err
    if interval < 1:
        raise AssetValidationError("replace_interval must be >= 1")
    if interval > MAX_INTERVAL:
        raise AssetValidationError(f"replace_interval must be <= {MAX_INTERVAL}")
    return interval


def _round_stock(value: float) -> float:
    """Round a spare quantity, collapsing a whole result back to an ``int``.

    Quantities are decimal because a part can be measured in millilitres or metres
    as easily as in whole filters. Rounding to a fixed number of places keeps a run
    of fractional draw-downs from accumulating binary-float drift (0.1 taken ten
    times must reach exactly zero, not 1.4e-17), and handing back an ``int`` for a
    whole result keeps the ordinary count-the-spares case round-tripping through
    JSON, the panel and the event payloads exactly as it always did.
    """
    rounded = round(float(value), _STOCK_DECIMALS)
    return int(rounded) if rounded == int(rounded) else rounded


def _record_id(raw: dict[str, Any]) -> str:
    """The id of a part, a document or a metadata entry: the caller's, or a new one."""
    record_id = str(raw.get("id") or uuid.uuid4())
    if len(record_id) > MAX_RECORD_ID_LEN:
        raise AssetValidationError(f"id must be at most {MAX_RECORD_ID_LEN} characters")
    return record_id


def _normalize_stock(value: Any, field: str) -> float | None:
    """Validate an optional non-negative spare quantity (``stock`` / ``reorder_at``).

    Decimals are allowed (see :func:`_round_stock`): stock counted in millilitres,
    metres or thirds-of-a-bottle is as valid as stock counted in whole spares.
    """
    if value in (None, ""):
        return None
    try:
        count = float(value)
    except (TypeError, ValueError) as err:
        raise AssetValidationError(f"{field} must be a number") from err
    # NaN and the infinities survive float() but compare falsely against every
    # bound below, so they'd sail through as a "valid" quantity.
    if not math.isfinite(count):
        raise AssetValidationError(f"{field} must be a number")
    if count < 0:
        raise AssetValidationError(f"{field} must not be negative")
    if count > MAX_INTERVAL:
        raise AssetValidationError(f"{field} must be <= {MAX_INTERVAL}")
    return _round_stock(count)


def _normalize_consume_quantity(value: Any) -> float | None:
    """Validate the optional per-completion draw-down (must be positive).

    Unset means one whole spare (:func:`part_consume_quantity`). Zero is rejected
    rather than silently meaning "one": a completion that consumes nothing is a task
    that shouldn't be linked to the part at all, and accepting it would make the
    linked-consumable UI claim a draw-down that never happens.
    """
    quantity = _normalize_stock(value, "consume_quantity")
    if quantity is not None and quantity <= 0:
        raise AssetValidationError("consume_quantity must be greater than zero")
    return quantity


def normalize_link_quantity(value: Any) -> float | None:
    """Validate the per-task draw-down a consumable link may carry.

    A task linked to a part takes the part's own ``consume_quantity`` by default; a
    link may state its own amount instead ("this smoke alarm takes 2 of these cells").
    The rule is the part's rule — a positive, finite number — so a link can never ask
    for a draw-down the part itself would refuse. ``None`` means "use the part's
    amount", which is what a link without a quantity has always meant.
    """
    quantity = _normalize_stock(value, "quantity")
    if quantity is not None and quantity <= 0:
        raise AssetValidationError("quantity must be greater than zero")
    return quantity


def _normalize_restock_quantity(value: Any) -> float | None:
    """Validate how much completing a buy reminder puts back, folding zero to unset.

    Zero and unset already mean the same thing on read (:func:`part_restock_quantity`
    floors both to one spare), so a stored zero was a record claiming something the
    code never did. Normalizing it away makes the record honest instead.

    Unlike ``consume_quantity``, which is new and simply rejects zero, this one
    *forgives* it: the field predates this validator, and its service schema accepted
    zero, so a stored zero may already exist. Raising here would make an untouched
    part unsaveable the next time its appliance is edited.
    """
    quantity = _normalize_stock(value, "restock_quantity")
    return None if quantity == 0 else quantity


def _normalize_stock_unit(value: Any) -> str:
    """Validate the optional unit a part's stock is counted in (``ml``, ``m``…).

    Free-form and purely presentational: Home Keeper never converts between units,
    it only shows the one you chose next to the numbers. Empty means "whole spares",
    which is what every part was before units existed.
    """
    if value in (None, ""):
        return ""
    text = str(_reject_boolean(value, "stock_unit")).strip()
    if len(text) > _MAX_UNIT_LEN:
        raise AssetValidationError(
            f"stock_unit must be at most {_MAX_UNIT_LEN} characters"
        )
    return text


def _normalize_where(value: Any) -> str:
    """Validate ``where``: the place of a part, as free text. Empty is no text."""
    if value in (None, ""):
        return ""
    text = str(_reject_boolean(value, "where")).strip()
    if len(text) > _MAX_WHERE_LEN:
        raise AssetValidationError(f"where must be at most {_MAX_WHERE_LEN} characters")
    return text


def _normalize_stock_source(value: Any) -> dict[str, str] | None:
    """Validate ``stock_source``: the part whose stock this part uses, or ``None``.

    Only the shape is checked here. The part that it names is on any appliance, so
    :func:`check_stock_sources` checks the link against the whole store.
    """
    if value in (None, "", {}):
        return None
    if not isinstance(value, dict):
        raise AssetValidationError("stock_source must be an object")
    source = {}
    for key in ("asset_id", "part_id"):
        text = str(_reject_boolean(value.get(key), f"stock_source {key}") or "").strip()
        if not text:
            raise AssetValidationError(f"stock_source needs {key}")
        source[key] = text
    return source


def _normalize_area_id(value: Any, field: str = "area_id") -> str | None:
    """The area id of an appliance or a part, or ``None`` for no own area."""
    if value in (None, ""):
        return None
    if not isinstance(value, str):
        raise AssetValidationError(f"{field} must be text")
    return value


def _normalize_part_action(value: Any) -> str:
    """Validate a wear part's ``action`` — what its maintenance task is called.

    An absent or empty value is ``replace``, which is the name every wear part
    generated before actions existed. That default is the whole migration: such a part
    resolves to the same template string it already had.
    """
    if value in (None, ""):
        return PART_ACTION_REPLACE
    action = str(_reject_boolean(value, "action")).strip()
    if action not in PART_ACTIONS:
        raise AssetValidationError(f"invalid part action: {action!r}")
    return action


def _normalize_use_noun(value: Any) -> str:
    """Validate ``use_noun`` — what this part's uses are called, in the plural.

    Plural, and free text on purpose: a household counts wears, hikes, cycles, washes
    or brews, and no closed list covers that. The panel renders it verbatim beside the
    count, because pluralising arbitrary text is not something a UI in 16 languages can
    do. An empty value means the panel shows its own localized word for a use.
    """
    if value in (None, ""):
        return ""
    noun = str(_reject_boolean(value, "use_noun")).strip()
    if len(noun) > MAX_USE_NOUN_LEN:
        raise AssetValidationError(f"use_noun must be <= {MAX_USE_NOUN_LEN} characters")
    return noun


def _normalize_carried_uses(value: Any) -> int:
    """Validate ``carried_uses`` — a count that arrived with an imported part.

    Bounded by :data:`MAX_COMPLETION_HISTORY` rather than by :data:`MAX_USE_TARGET`: a
    household can legitimately let a count run past its target, so the target is the
    wrong ceiling, but ``recurrence._record_entry`` trims every completion log to 500 on
    every write — so a carry above that is a figure Home Keeper could never have
    produced, and refusing it says so.
    """
    if value in (None, ""):
        return 0
    raw = _reject_boolean(value, "carried_uses")
    try:
        # ``floor`` for a real number and ``int`` for the text a quoted YAML scalar
        # gives. ``int`` alone truncates toward zero, which turned -0.5 into an
        # acceptable 0 while -1 was refused — the same wrong file, answered 2 ways.
        carried = math.floor(raw) if isinstance(raw, float) else int(raw)
    # floor() of an infinite float raises OverflowError (B05-6).
    except (TypeError, ValueError, OverflowError) as err:
        raise AssetValidationError("carried_uses must be an integer") from err
    if carried < 0:
        raise AssetValidationError("carried_uses must be >= 0")
    if carried > MAX_COMPLETION_HISTORY:
        raise AssetValidationError(f"carried_uses must be <= {MAX_COMPLETION_HISTORY}")
    return carried


def _normalize_replace_also_every(value: Any) -> dict[str, Any] | None:
    """Validate a counted wear item's optional time backstop (``{interval, unit}``).

    "Every 25 wears, or every 12 months, whichever comes first." Same interval/unit
    rules as a floating task's cadence and as ``sensor.also_every``, so "or every 6
    months" means exactly what it does everywhere else in Home Keeper. ``unit`` comes
    from :data:`UNITS`, never :data:`PART_REPLACE_UNITS`: a backstop counted in uses
    would just be the count again.
    """
    if value in (None, "", {}):
        return None
    if not isinstance(value, dict):
        raise AssetValidationError("replace_also_every must be an object")
    raw_interval = value.get("interval", 1)
    if raw_interval in (None, ""):
        raw_interval = 1
    try:
        interval = int(raw_interval)
    # int() of an infinite float raises OverflowError (B05-6).
    except (TypeError, ValueError, OverflowError) as err:
        raise AssetValidationError(
            "replace_also_every.interval must be an integer"
        ) from err
    if interval < 1:
        raise AssetValidationError("replace_also_every.interval must be >= 1")
    if interval > MAX_INTERVAL:
        raise AssetValidationError(
            f"replace_also_every.interval must be <= {MAX_INTERVAL}"
        )
    unit = value.get("unit")
    if unit not in UNITS:
        raise AssetValidationError(f"invalid replace_also_every.unit: {unit!r}")
    return {"interval": interval, "unit": unit}


def _normalize_part_tag_id(value: Any) -> str | None:
    """Normalize a wear part's ``tag_id``: the NFC/RFID tag its task answers to.

    Uses ``models.normalize_tag_id``, so a part and a task accept the same values,
    and raises its error as the asset error type.
    """
    try:
        return normalize_tag_id(value)
    except TaskValidationError as err:
        raise AssetValidationError(str(err)) from err


_NO_OWN_STOCK: dict[str, Any] = {
    "stock": None,
    "reorder_at": None,
    "stock_unit": "",
    "create_buy_task": False,
    "restock_quantity": None,
    "area_id": None,
    "where": "",
}
"""The fields that a part with a ``stock_source`` leaves to that other part."""

STOCK_HOME_KEYS: tuple[str, ...] = (*_NO_OWN_STOCK, "stock_source")
"""The fields that say where the stock of a part is, and how much there is."""


def _normalize_part(raw: Any, *, today: date | None = None) -> dict:
    """Validate and normalize a single part dict.

    Backend-managed fields (``id``, ``last_replaced``) are preserved when present so
    a round-trip through the panel doesn't drop them; :func:`_merge_parts` reconciles
    them against the stored record. *today* is the injected clock the public entry
    points thread down (so ``last_replaced`` is validated against Home Assistant's
    timezone, not the process wall clock); it falls back to ``date.today()`` only when
    an internal caller omits it. ``file_name``/``file_content_type``/``file_size``
    (a part's single attached file) are deliberately **not** read from *raw* here —
    like an asset's ``file`` documents, they are upload-only and settable solely via
    :func:`set_part_file`/:func:`clear_part_file`; :func:`_merge_parts` always restores
    them from the stored part so a generic edit can neither inject nor drop them.
    """
    if not isinstance(raw, dict):
        raise AssetValidationError("each part must be an object")
    name = str(_reject_boolean(raw.get("name"), "part name") or "").strip()
    if not name:
        raise AssetValidationError("part name must not be empty")
    ptype = raw.get("type", PART_CONSUMABLE)
    if ptype not in PART_TYPES:
        raise AssetValidationError(f"invalid part type: {ptype!r}")

    part: dict[str, Any] = {
        "id": _record_id(raw),
        "name": name,
        "part_number": str(
            _reject_boolean(raw.get("part_number"), "part_number") or ""
        ).strip(),
        "type": ptype,
        "vendor": str(_reject_boolean(raw.get("vendor"), "vendor") or "").strip(),
        "cost": _normalize_cost(raw.get("cost")),
        "url": _normalize_http_url(raw.get("url"), "part url"),
        "notes": str(_reject_boolean(raw.get("notes"), "part notes") or "").strip(),
        # Replacement cadence (only meaningful for wear items — drives a task).
        # ``replace_unit`` also accepts ``uses``, which counts completions of a
        # generated use task instead of measuring time — see part_counts_uses.
        "replace_interval": _normalize_interval(raw.get("replace_interval")),
        "replace_unit": None,
        # The optional time backstop beside a ``uses`` target: "every 25 wears, or
        # every 12 months, whichever comes first". Only meaningful with a ``uses``
        # unit; validated (and cleared) below.
        "replace_also_every": _normalize_replace_also_every(
            raw.get("replace_also_every")
        ),
        # What the generated maintenance task is called. A wear item is not always
        # replaced: a jacket is renewed, a chain is cleaned, a blade is sharpened.
        "action": _normalize_part_action(raw.get("action")),
        # The NFC/RFID tag bound to the task this wear item generates — the use task
        # of a counted wear item, else the maintenance task (see ``part_tag_role``).
        # The reconciler copies both onto that task and clears them from its twin, so
        # the part is the one place the binding is edited. ``require_tag_scan``
        # without a tag is refused for the same reason ``models.build_task`` refuses
        # it: a task that demands a scan with nothing to scan can never be completed.
        "tag_id": _normalize_part_tag_id(raw.get("tag_id")),
        "require_tag_scan": bool(raw.get("require_tag_scan")),
        # Naming for the use task a counted wear item generates. ``use_noun`` is what
        # 1 use is called ("wear", "hike"); ``use_task_name`` overrides the whole
        # generated name. Both empty means the localized "Use {asset}" and "use".
        "use_noun": _normalize_use_noun(raw.get("use_noun")),
        "use_task_name": str(
            _reject_boolean(raw.get("use_task_name"), "use_task_name") or ""
        ).strip(),
        # A count that arrived with an imported part, because the use task holding the
        # real log does not travel. Written by an import and computed at export; never
        # maintained during ordinary use. See :func:`part_carried_uses`.
        "carried_uses": _normalize_carried_uses(raw.get("carried_uses")),
        "last_replaced": _normalize_date(raw.get("last_replaced"), "last_replaced"),
        # Spare-inventory tracking. ``stock`` is how much is on hand (drawn down when
        # a wear-part replacement or a linked task is completed); ``reorder_at`` is the
        # low-stock threshold that, when reached, fires a low-stock event. Both are
        # optional — a part without ``stock`` simply isn't tracked — and both are
        # decimal, so stock can be counted in millilitres or metres, not just in whole
        # spares. ``stock_unit`` is the label shown beside those numbers, and
        # ``consume_quantity`` is how much one completion draws down (default 1).
        "stock": _normalize_stock(raw.get("stock"), "stock"),
        "reorder_at": _normalize_stock(raw.get("reorder_at"), "reorder_at"),
        "stock_unit": _normalize_stock_unit(raw.get("stock_unit")),
        "consume_quantity": _normalize_consume_quantity(raw.get("consume_quantity")),
        # Auto-buy: when on, a "Buy {part}" task is auto-created while the part is low
        # (stock <= reorder_at) and removed once restocked above the threshold — owned
        # by the buy-task reconciler (see reconcile.reconcile_buy_tasks). Only
        # meaningful when ``reorder_at`` is set. ``restock_quantity`` is how many spares
        # completing that buy task adds back to ``stock`` (defaults to 1 at bump time
        # when unset).
        "create_buy_task": bool(raw.get("create_buy_task")),
        "restock_quantity": _normalize_restock_quantity(raw.get("restock_quantity")),
        # Where the part is kept: a Home Assistant area, free text, or both. Both
        # empty means the area of the appliance, which the reader works out. The
        # caller checks the area (:func:`unknown_part_area`).
        "area_id": _normalize_area_id(raw.get("area_id"), "part area_id"),
        "where": _normalize_where(raw.get("where")),
        # The part whose stock this part uses, when it holds none of its own.
        "stock_source": _normalize_stock_source(raw.get("stock_source")),
        # Upload-only; see the docstring. Always absent here — _merge_parts restores
        # the stored values (or set_part_file/clear_part_file set them directly).
        "file_name": None,
        "file_content_type": None,
        "file_size": None,
    }
    if part["replace_interval"] is not None:
        unit = raw.get("replace_unit") or "months"
        # PART_REPLACE_UNITS, never UNITS. The two lists differ by exactly ``uses``,
        # and UNITS is also what ``models.normalize_fields`` reads for a *task's*
        # unit — so widening UNITS here would make ``recurrence_type: "floating",
        # unit: "uses"`` a valid task that no branch of compute_next_due can compute.
        if unit not in PART_REPLACE_UNITS:
            raise AssetValidationError(f"invalid replace_unit: {unit!r}")
        part["replace_unit"] = unit
        if unit == UNIT_USES and part["replace_interval"] > MAX_USE_TARGET:
            # MAX_INTERVAL (10,000) is the wrong ceiling for a counted target.
            # ``recurrence._record_entry`` trims every completion list to
            # MAX_COMPLETION_HISTORY (500) on every write, blindly and long before the
            # use-task trim rule runs — so a larger target would silently lose the
            # entries its own count is derived from and read low forever.
            raise AssetValidationError(
                f"a replace_interval counted in uses must be <= {MAX_USE_TARGET}"
            )
    if part["replace_unit"] != UNIT_USES:
        # A time backstop only means something beside a count. Clearing it (rather
        # than rejecting it) keeps a part editable in either direction: switching the
        # unit from uses back to months drops the now-meaningless field instead of
        # failing the save with an error about a control the form just hid.
        part["replace_also_every"] = None
    if part["require_tag_scan"] and part["tag_id"] is None:
        raise AssetValidationError("require_tag_scan needs a tag_id")
    if part["stock_source"] is not None:
        # 1 count has 1 home, so a part that uses the stock of another part has no
        # stock fields and no place of its own. A count in the same call is refused,
        # because to drop it in silence would lose it. ``consume_quantity`` stays: it
        # is the amount that this part takes.
        if part["stock"] is not None:
            raise AssetValidationError(
                f"{name} uses the stock of another part, so it has no stock of its "
                "own. Change the stock on the other part, or clear stock_source."
            )
        part.update(_NO_OWN_STOCK)
    # A future "last replaced" would push the derived maintenance task far out and
    # silently hide it; it can only be a past (or today's) date.
    if part["last_replaced"] and date.fromisoformat(part["last_replaced"]) > (
        today or date.today()
    ):
        raise AssetValidationError("last_replaced must not be in the future")
    return part


def _normalize_parts(value: Any, *, today: date | None = None) -> list[dict]:
    if value in (None, ""):
        return []
    if not isinstance(value, list):
        raise AssetValidationError("parts must be a list")
    parts = [_normalize_part(p, today=today) for p in value]
    # Part ids must be unique: duplicates (from a misbehaving caller) would collapse
    # derived tasks onto one key and mis-stamp replacements. Regenerate collisions.
    seen: set[str] = set()
    for part in parts:
        if part["id"] in seen:
            part["id"] = str(uuid.uuid4())
        seen.add(part["id"])
    return parts


PART_KEEP_KEYS: tuple[str, ...] = ("area_id", "where", "stock_source")
"""The part fields that an edit keeps when it leaves them out.

A part list replaces the stored one, and most fields that it leaves out are cleared. A
caller from before these fields existed does not send them, and it must not erase them.
"""


def _keep_unsent(existing: list[dict], incoming: Any) -> Any:
    """*incoming* with each :data:`PART_KEEP_KEYS` field that it leaves out filled in.

    It runs on the raw list, because after validation a field that was not sent looks
    the same as a field that was cleared. A list that is not valid goes on unchanged,
    so the validation reports it.
    """
    if not isinstance(incoming, list):
        return incoming
    stored = {part.get("id"): part for part in existing}
    return [
        {**{key: stored[str(raw["id"])].get(key) for key in PART_KEEP_KEYS}, **raw}
        if isinstance(raw, dict) and str(raw.get("id")) in stored
        else raw
        for raw in incoming
    ]


def unknown_part_area(
    parts: Any, stored: list[dict] | None, *, exists: Callable[[str], bool]
) -> str | None:
    """The first area on *parts* that does not exist, or ``None``.

    An area that the same stored part has already is not checked. Home Assistant can
    delete an area at any time, and that must not stop a later edit of something else.
    Another part cannot take that area. *parts* can be input that is not valid yet, so
    a part that is not a mapping, or an area that is not text, is left for the
    validation.
    """
    kept = {part.get("id"): part.get("area_id") for part in stored or []}
    for part in parts if isinstance(parts, list) else []:
        area_id = part.get("area_id") if isinstance(part, dict) else None
        if not area_id or not isinstance(area_id, str):
            continue
        if area_id != kept.get(str(part.get("id"))) and not exists(area_id):
            return area_id
    return None


def _merge_parts(existing: list[dict], incoming: list[dict]) -> list[dict]:
    """Carry the stored ``last_replaced`` and attached-file fields across an edit.

    The panel can seed ``last_replaced`` when adding a wear item (so the derived
    maintenance task starts from the real date), but it is also stamped automatically
    on completion. To avoid a parts round-trip that doesn't re-send it clobbering that
    completion history, for parts that already exist (matched by ``id``) we keep the
    stored value unless the caller explicitly set one. ``stock``/``reorder_at`` are
    ordinary user-editable fields — incoming wins, including a ``None`` that clears
    them — so they are intentionally *not* preserved here (otherwise stock tracking
    could never be switched back off). ``create_buy_task``/``restock_quantity`` and
    ``stock_unit``/``consume_quantity`` are likewise ordinary incoming-wins fields (so
    auto-buy can be toggled back off, and a unit or a part-use amount can be cleared).

    ``file_name``/``file_content_type``/``file_size`` are **always** restored from the
    stored part, unconditionally — like an asset's ``file`` documents, a part's
    attached file is upload-only (see :func:`set_part_file`) and must never be
    settable through a generic write, so incoming values for these three keys (which
    ``_normalize_part`` never actually produces) are ignored outright.

    ``carried_uses`` joins them, for a reason of its own: this part already exists here,
    so its 2 derived tasks are live and their log is the whole truth. Taking an incoming
    figure would **add a document's count to a count this install already has** — the
    double count a same-install re-import would otherwise produce — and a plain parts
    round-trip through the panel, which does not render the field, would wipe it. The
    carry is only ever set where a part is *created*, which is the import case it exists
    for.
    """
    by_id = {p["id"]: p for p in existing}
    merged: list[dict] = []
    for part in incoming:
        prior = by_id.get(part["id"])
        if prior and part.get("last_replaced") is None:
            part = {**part, "last_replaced": prior.get("last_replaced")}
        if prior:
            part = {
                **part,
                "file_name": prior.get("file_name"),
                "file_content_type": prior.get("file_content_type"),
                "file_size": prior.get("file_size"),
                "carried_uses": prior.get("carried_uses", 0),
            }
        merged.append(part)
    return merged


# ── Who owns which part field ────────────────────────────────────────────────
#
# A managed appliance splits each part in two. The owning integration knows what the
# part *is* — its name, its type, how often it is replaced — and the household knows
# how many are in the drawer. The 2 tuples below are that split, and
# ``tests/unit/test_assets.py`` holds them to it: together with the identity keys they
# must equal every key :func:`_normalize_part` writes, so a new part field has to be
# given to one side or the other rather than quietly belonging to neither.

PART_USER_KEYS: tuple[str, ...] = (
    "stock",
    "reorder_at",
    "stock_unit",
    "consume_quantity",
    "create_buy_task",
    "restock_quantity",
    "area_id",
    "where",
    "stock_source",
)
"""The stock and place fields a user keeps on a managed part. An owner never writes
these."""

PART_OWNER_KEYS: tuple[str, ...] = (
    "name",
    "type",
    "notes",
    "part_number",
    "vendor",
    "url",
    "cost",
    "replace_interval",
    "replace_unit",
    "replace_also_every",
    "action",
    "use_noun",
    "use_task_name",
    "last_replaced",
    "carried_uses",
    # The tag that completes the part's wear task. It belongs to the wear schedule
    # above, which the locked editor does not offer either.
    "tag_id",
    "require_tag_scan",
)
"""What the part is, which the owning integration writes and a user cannot edit."""

PART_IDENTITY_KEYS: tuple[str, ...] = (
    "id",
    "file_name",
    "file_content_type",
    "file_size",
)
"""Neither side's to send: the key both match on, and the upload-only file fields."""


def _merge_managed_parts(stored: list[dict], incoming: list[dict]) -> list[dict]:
    """The user's edit of a managed appliance's parts: stock and place fields only.

    The stored list decides which parts exist, in which order — the owner owns that —
    so the result is always ``stored``'s parts, one for one. A stored part the caller
    also sent takes that part's :data:`PART_USER_KEYS` and nothing else; an incoming
    part matching no stored id is dropped, because adding a part to somebody else's
    appliance is the owner's call.
    """
    by_id = {p.get("id"): p for p in incoming}
    merged: list[dict] = []
    for part in stored:
        sent = by_id.get(part.get("id"))
        if sent is None:
            merged.append(part)
            continue
        merged.append({**part, **{key: sent[key] for key in PART_USER_KEYS}})
    return merged


def apply_managed_parts(
    stored: list[dict],
    incoming: Any,
    *,
    used: frozenset[str] = frozenset(),
    today: date | None = None,
) -> list[dict]:
    """The owner's edit of a managed appliance's parts: everything but the stock.

    The mirror image of :func:`_merge_managed_parts`. *incoming* is the owner's whole
    part list, matched against *stored* by ``id``:

    * a matched part keeps the user's :data:`PART_USER_KEYS`, its id and its attached
      file, and takes :data:`PART_OWNER_KEYS` from the owner;
    * an unmatched incoming part is a new part, and it starts **untracked** —
      ``stock`` is forced to ``None`` — so a part the household has never counted
      cannot open a buy reminder for a shelf nobody has looked at. It starts with no
      place of its own, because the household decides where it keeps the part;
    * a stored part the owner leaves out is removed only when it tracks no stock.
      One that does is kept, and appended after the owner's parts: the spares in the
      drawer are the household's, and a glue that miscounts its own catalog must not
      delete the count with the part. A part in *used*, whose stock another part
      uses, is kept too.

    The backend-managed fields come through :func:`_merge_parts` first, exactly as a
    panel edit does, so an owner restating its catalog cannot wipe the
    ``last_replaced`` a completion stamped or the ``carried_uses`` an import carried.
    """
    parts = _merge_parts(stored, _normalize_parts(incoming, today=today))
    by_id = {p.get("id"): p for p in stored}
    result: list[dict] = []
    seen: set[str] = set()
    for part in parts:
        prior = by_id.get(part["id"])
        if prior is None:
            fresh = {"stock": None, "area_id": None, "where": "", "stock_source": None}
            result.append({**part, **fresh})
            continue
        seen.add(part["id"])
        result.append(
            {
                **part,
                **{key: prior.get(key) for key in PART_USER_KEYS},
                **{key: prior.get(key) for key in PART_IDENTITY_KEYS},
            }
        )
    result.extend(
        part
        for part in stored
        if part.get("id") not in seen
        and (part_tracks_stock(part) or part.get("id") in used)
    )
    return result


def find_part(asset: dict[str, Any], part_id: str) -> dict[str, Any] | None:
    """The part of *asset* with id *part_id*, or None.

    Returns the stored dict itself, not a copy — callers that mutate the result
    (stock bumps, replacement stamps) rely on that.
    """
    for part in asset.get("parts") or []:
        if part.get("id") == part_id:
            return part
    return None


def set_part_file(asset: dict, part_id: str, file_meta: dict) -> dict | None:
    """Attach (or replace) *part_id*'s single file, in place; return the updated part.

    *file_meta* is ``{filename, content_type, size}`` (already validated/sniffed by
    the caller — see ``manuals.HomeKeeperPartFileView``). Returns ``None`` when no
    such part exists.
    """
    parts = asset.get("parts") or []
    for index, part in enumerate(parts):
        if part.get("id") != part_id:
            continue
        updated = {
            **part,
            "file_name": file_meta["filename"],
            "file_content_type": file_meta["content_type"],
            "file_size": file_meta["size"],
        }
        parts[index] = updated
        asset["parts"] = parts
        return updated
    return None


def dropped_part_files(before: list, after: list) -> list[tuple[str, str]]:
    """Return ``(part_id, file_name)`` for each part with a file that *after* drops.

    An update removes a part by leaving it out of the list, so its file has no
    record left. The caller deletes these files after it saves (B06-3). A part
    that is still in *after* keeps its file, even when *after* has no file on it.
    """
    kept = {part.get("id") for part in after or [] if isinstance(part, dict)}
    return [
        (part["id"], part["file_name"])
        for part in before or []
        if isinstance(part, dict)
        and part.get("id")
        and part.get("file_name")
        and part.get("id") not in kept
    ]


def clear_part_file(asset: dict, part_id: str) -> dict | None:
    """Detach *part_id*'s file, in place; return its *prior* file fields.

    The caller uses the returned ``filename`` to delete the on-disk blob. Returns
    ``None`` when no such part exists or it had no attached file.
    """
    parts = asset.get("parts") or []
    for index, part in enumerate(parts):
        if part.get("id") != part_id:
            continue
        if not part.get("file_name"):
            return None
        prior = {
            "filename": part.get("file_name"),
            "content_type": part.get("file_content_type"),
            "size": part.get("file_size"),
        }
        parts[index] = {
            **part,
            "file_name": None,
            "file_content_type": None,
            "file_size": None,
        }
        asset["parts"] = parts
        return prior
    return None


# ── 1 stock for several parts ────────────────────────────────────────────────
#
# A part can use the stock of another part (``stock_source``), on the same appliance or
# on another one. The other part, the *stock owner*, holds the only count, so there is 1
# spares number, 1 low-stock sensor and 1 buy task. A link has 1 level: a stock owner
# never uses the stock of a third part.


# parity: stock_holder
def stock_owner(
    assets_by_id: dict[str, dict], asset: dict, part: dict
) -> tuple[dict, dict]:
    """The appliance and the part that hold the stock of *part*: itself, or its source.

    A link to a part that is gone reads as no link. A load drops such a link
    (:func:`drop_broken_stock_sources`).
    """
    source = part.get("stock_source")
    if source:
        owner = assets_by_id.get(source["asset_id"])
        held = find_part(owner, source["part_id"]) if owner else None
        if owner is not None and held is not None:
            return owner, held
    return asset, part


def stock_users(
    assets_by_id: dict[str, dict], asset_id: str
) -> dict[str, list[tuple[dict, dict]]]:
    """``{part id: [(appliance, part), …]}``: who uses the stock of each part there."""
    users: dict[str, list[tuple[dict, dict]]] = {}
    for asset in assets_by_id.values():
        for part in asset.get("parts") or []:
            source = part.get("stock_source")
            if source and source["asset_id"] == asset_id:
                users.setdefault(source["part_id"], []).append((asset, part))
    return users


def _part_label(asset: dict, part: dict) -> str:
    """ "Filter (Fridge)", or only the part for an appliance with no name of its own."""
    name = asset.get("name")
    return f"{part['name']} ({name})" if name else str(part["name"])


def refuse_used_stock(
    assets_by_id: dict[str, dict], asset: dict, gone: Iterable[dict]
) -> None:
    """Raise when a part in *gone* holds the stock that a part which stays uses.

    *assets_by_id* is the store after the change, so a user that goes in the same
    change does not count. The message names each user.
    """
    users = stock_users(assets_by_id, asset["id"])
    for part in gone:
        if found := users.get(part["id"]):
            names = ", ".join(_part_label(*user) for user in found)
            raise AssetValidationError(
                f"{part['name']} holds the stock of: {names}. Give each of them "
                "another stock first."
            )


def stock_source_fault(
    assets_by_id: dict[str, dict], asset: dict, part: dict
) -> str | None:
    """Why the ``stock_source`` of *part* cannot hold its stock, or ``None``.

    *assets_by_id* is the store after the change, with *asset* in it.
    """
    source = part.get("stock_source")
    if not source:
        return None
    name = part["name"]
    owner = assets_by_id.get(source["asset_id"])
    held = find_part(owner, source["part_id"]) if owner else None
    if held is None:
        return f"the stock_source of {name} is not a part that Home Keeper has"
    if held is part:
        return f"{name} cannot be its own stock_source"
    if held.get("stock_source"):
        return (
            f"{held['name']} uses the stock of another part, so {name} cannot use "
            f"the stock of {held['name']}"
        )
    if found := stock_users(assets_by_id, asset["id"]).get(part["id"]):
        names = ", ".join(_part_label(*user) for user in found)
        return (
            f"{name} holds the stock of: {names}. It cannot use the stock of "
            "another part."
        )
    return None


def check_stock_sources(assets_by_id: dict[str, dict], asset: dict) -> None:
    """Raise when a part of *asset* has a link that :func:`stock_source_fault` finds."""
    for part in asset.get("parts") or []:
        if fault := stock_source_fault(assets_by_id, asset, part):
            raise AssetValidationError(fault)


# parity: same_unit
def same_unit(one: str, other: str) -> bool:
    """Whether 2 units are 1 unit with 2 spellings, such as ``ml`` and ``mL``."""
    return "".join(one.lower().split()) == "".join(other.lower().split())


# parity: new_unit
def parts_with_new_unit(
    before: dict[str, dict], after: dict[str, dict], *, linked: bool = False
) -> dict[tuple[str, str], str]:
    """``{(asset id, part id): old unit}``: each part whose stock has another unit now.

    *before* and *after* are the store around a change. A part that uses the stock of
    another part has the unit of that stock. A part with a new link is not here, because
    :func:`check_shared_amounts` decides about its amount. *linked* adds it: its old
    completions can still hold amounts in the old unit.
    """
    found: dict[tuple[str, str], str] = {}
    for asset_id, asset in after.items():
        was = before.get(asset_id) or {}
        for part in asset.get("parts") or []:
            old = find_part(was, part["id"])
            link = part.get("stock_source")
            if old is None:
                continue
            if link and link != old.get("stock_source") and not linked:
                continue
            unit = part_stock_unit(stock_owner(before, was, old)[1])
            now = part_stock_unit(stock_owner(after, asset, part)[1])
            if not same_unit(unit, now):
                found[(asset_id, part["id"])] = unit
    return found


def drop_old_amounts(
    before: dict[str, dict],
    after: dict[str, dict],
    moved: Container[tuple[str, str]],
    given: Container[tuple[str, str]] = (),
) -> dict[str, dict]:
    """``{asset id: new record}``: the appliances that lose an amount in an old unit.

    250 ml must not become 250 bottles. *moved* is :func:`parts_with_new_unit`. An
    amount that the change gives stays: one that is not the old number, or one of a part
    in *given*.
    """
    dropped: dict[str, dict] = {}
    for asset_id, asset in after.items():
        parts = []
        for part in asset.get("parts") or []:
            key, amount = (asset_id, part["id"]), part.get("consume_quantity")
            if key in moved and key not in given and amount is not None:
                old = find_part(before[asset_id], part["id"]) or {}
                if amount == old.get("consume_quantity"):
                    part = {**part, "consume_quantity": None}
                    dropped[asset_id] = asset
            parts.append(part)
        if asset_id in dropped:
            dropped[asset_id] = {**asset, "parts": parts}
    return dropped


def shared_amount_fault(
    held: dict,
    sent: dict,
    *,
    unit_before: str | None = None,
    amount_before: float | None = None,
    tasks: Iterable[str] = (),
) -> str | None:
    """Why an amount cannot be taken from the stock of *held*, or ``None``.

    An amount is a number with no unit of its own, so 250 (ml) on a part that gets a
    stock in bottles would take 250 bottles. *sent* is the part as the caller sent it.
    Its ``stock_unit`` says the unit of its amount. ``None`` says that it has no unit.
    Without one, an amount that is still *amount_before* is in *unit_before*, and any
    other amount is a new one. An empty text says nothing: each part with a link has one
    in the store, so a caller that sends the part back sends it too. *tasks* names the
    tasks that have their own amount of this part.
    """
    unit = part_stock_unit(held)
    moved = unit_before is not None and not same_unit(unit_before, unit)
    amount = _normalize_consume_quantity(sent.get("consume_quantity"))
    stated = part_stock_unit(sent)
    if stated or sent.get("stock_unit", "") is None:
        wrong = not same_unit(stated, unit)
    else:
        wrong = moved and amount == amount_before
    name = sent.get("name")
    if amount is not None and wrong:
        return (
            f"the consume_quantity of {name} is in {(stated or unit_before)!r}, but "
            f"the stock of {held['name']} is in {unit!r}. Send the amount in {unit!r}, "
            f"and send {repr(unit) if unit else 'null'} as stock_unit"
        )
    if moved and (found := ", ".join(tasks)):
        return (
            f"the stock of {held['name']} is in {unit!r}, and {name} was in "
            f"{unit_before!r}. First clear the amount of this part on: {found}"
        )
    return None


def check_shared_amounts(
    before: dict[str, dict],
    after: dict[str, dict],
    asset_id: str,
    sent: Iterable[dict],
    task_amounts: dict[tuple[str, str], list[str]],
) -> None:
    """Raise when a new link gives an amount another unit (:func:`shared_amount_fault`).

    *before* and *after* are the store around the change, and *sent* is the part list of
    the call. *task_amounts* is :func:`reconcile.own_amounts`.
    """
    asset = before.get(asset_id) or {}
    for raw in sent:
        part_id = str(raw.get("id") or "")
        old = find_part(asset, part_id)
        link = _normalize_stock_source(
            raw.get("stock_source", (old or {}).get("stock_source"))
        )
        if link is None:
            continue
        held = stock_owner(after, {}, {"stock_source": link})[1]
        known: dict[str, Any] = {}
        # A link that stays has its amounts in the unit of the holder already, also when
        # the same call gives that unit another name.
        if old is not None and old.get("stock_source") != link:
            known = {
                "unit_before": part_stock_unit(stock_owner(before, asset, old)[1]),
                "amount_before": old.get("consume_quantity"),
                "tasks": task_amounts.get((asset_id, part_id), ()),
            }
        if fault := shared_amount_fault(held, raw, **known):
            raise AssetValidationError(f"{fault}.")


def drop_broken_stock_sources(assets_by_id: dict[str, dict]) -> list[str]:
    """Remove each link that :func:`check_stock_sources` refuses; return the labels.

    Only a file that somebody edited by hand can hold one. The part then has no count,
    which is what it showed before.
    """
    dropped = []
    for asset in assets_by_id.values():
        for part in asset.get("parts") or []:
            if not part.get("stock_source"):
                continue
            try:
                part["stock_source"] = _normalize_stock_source(part["stock_source"])
                _, held = stock_owner(assets_by_id, asset, part)
                broken = held is part or bool(held.get("stock_source"))
            except AssetValidationError:
                broken = True
            if broken:
                part["stock_source"] = None
                dropped.append(_part_label(asset, part))
    return dropped


# parity: part_tracks_stock
def part_tracks_stock(part: dict) -> bool:
    """True when a part carries an on-hand spare count (gets a stock ``number``).

    ``stock`` is the single signal that the user opted this part into inventory
    tracking; a part without it simply isn't counted (and gets no stock entity).
    """
    return part.get("stock") is not None


def part_has_reorder(part: dict) -> bool:
    """True when a stock-tracked part also has a reorder threshold.

    Such a part gets a low-stock ``binary_sensor`` (its on/off state is
    :func:`part_is_low`); both ``stock`` and ``reorder_at`` must be set for the
    comparison to mean anything.
    """
    return part.get("stock") is not None and part.get("reorder_at") is not None


# parity: part_low
def part_is_low(part: dict) -> bool:
    """True when a stock-tracked part is at or below its reorder threshold."""
    stock = part.get("stock")
    reorder = part.get("reorder_at")
    return stock is not None and reorder is not None and stock <= reorder


def part_stock_unit(part: dict) -> str:
    """The label a part's stock is counted in (``""`` for plain whole spares)."""
    return str(part.get("stock_unit") or "").strip()


# What a part's count means right now, for an entity attribute or a service response.
# ``untracked`` is a part nobody counts; the other three follow the reorder point.
STATUS_UNTRACKED = "untracked"
STATUS_OUT = "out"
STATUS_LOW = "low"
STATUS_OK = "ok"


def part_stock_status(part: dict) -> str:
    """Return ``untracked``, ``out``, ``low`` or ``ok`` for *part*.

    ``out`` wins over ``low``: a part at zero is out whatever its reorder point, and a
    part with no reorder point can still run out. ``low`` needs a reorder point, the
    same rule as :func:`part_is_low`.
    """
    stock = part.get("stock")
    if stock is None:
        return STATUS_UNTRACKED
    if stock <= 0:
        return STATUS_OUT
    if part_is_low(part):
        return STATUS_LOW
    return STATUS_OK


def stock_delta(before: float | None, after: float | None) -> float:
    """How far a count moved from *before* to *after*, an untracked count as 0.

    Rounded like the counts themselves, so a caller that stores it and later gives it
    back lands on the exact count it started from.
    """
    return _round_stock(float(after or 0) - float(before or 0))


def stock_report(part: dict, applied_delta: float) -> dict[str, Any]:
    """The answer to a stock change: the new count and what the change really did.

    ``applied_delta`` differs from the asked delta when the count stops at zero, so a
    caller that wants to undo its change later must keep this figure, not its own.
    """
    return {
        "stock": part.get("stock"),
        "applied_delta": applied_delta,
        "reorder_at": part.get("reorder_at"),
        "unit": part_stock_unit(part),
        "status": part_stock_status(part),
    }


def _positive_quantity(value: Any, default: float) -> float:
    """A stored quantity if it is a usable positive number, else *default*.

    Both per-completion amounts (:func:`part_consume_quantity`,
    :func:`part_restock_quantity`) mean "one whole spare" when unset, and a stored
    zero / negative / junk value would silently turn a completion into a no-op (or,
    worse, an increase). Normalization keeps those out on the way in — rejected for
    ``consume_quantity``, folded to unset for ``restock_quantity`` — so this floor is
    only reached by records written before those validators existed, and by a part
    dict some other code path assembled by hand. It is deliberately total rather than
    raising: a completion is a user action, and refusing to record one because a
    field is malformed would be worse than consuming the default.
    """
    if value is None:
        return default
    try:
        quantity = float(value)
    except (TypeError, ValueError):
        return default
    if quantity <= 0 or not math.isfinite(quantity):
        return default
    return _round_stock(quantity)


def part_consume_quantity(part: dict) -> float:
    """How much of a part one completion uses up (one whole spare by default).

    This is what makes a fractional consumable work: a refill task on a part measured
    in bottles can take a third of one, instead of the flat single spare a
    replacement-style part consumes.
    """
    return _positive_quantity(part.get("consume_quantity"), 1)


def part_draw(part: dict, quantity: Any) -> float:
    """How much 1 completion takes for *part*: the *quantity* of the link, else its own.

    The amount is that of the part itself, also when the stock is on another part.
    """
    return _positive_quantity(quantity, part_consume_quantity(part))


def part_restock_quantity(part: dict) -> float:
    """How much completing a part's buy reminder puts back (one spare by default)."""
    return _positive_quantity(part.get("restock_quantity"), 1)


# parity: decimal_mark
@functools.cache
def decimal_mark(lang: str | None) -> str:
    """The decimal mark for *lang*: ``"."`` in English, ``","`` in German.

    ``None``, an empty string and a language Babel does not know all read as English.
    The panel's ``decimalMark`` (``frontend/src/utils.ts``) asks ``Intl`` the same
    question; both read CLDR, so the two agree for every language Home Keeper ships.
    """
    if not lang:
        return "."
    try:
        return str(get_decimal_symbol(Locale.parse(lang.replace("-", "_"))))
    except (UnknownLocaleError, ValueError):
        return "."


# parity: quantity_format
def format_quantity(value: float, unit: str = "", lang: str | None = None) -> str:
    """A spare quantity as text, with *unit* appended when the part has one.

    The Python twin of the panel's ``formatQuantity`` (``frontend/src/utils.ts``), and
    it has to stay one: both render the same numbers, and a household reading "500 ml"
    in the panel should not find "500.0 ml" on their shopping list. A whole result
    collapses to an ``int``, so the ordinary count-the-filters case reads "3" rather
    than "3.0". ``tests/fixtures/quantity_format_cases.json`` holds the two to it.

    The rounding is deliberately **not** :func:`_round_stock`. That uses Python's
    ``round``, which breaks a tie to the even digit, while the panel's ``toFixed``
    breaks it away from zero — so a value landing exactly halfway rendered "0.062"
    here and "0.063" there. Quantizing the exact binary value half-up reproduces
    ``toFixed`` instead (checked against it over 8000 values, 2000 of them
    deliberate halfway cases). Stock is rounded to the same three places on the way
    into storage, so in practice both sides already see a settled number. This keeps
    them identical for anything that reaches the formatter unrounded.

    The agreement is guaranteed over the range a quantity can actually hold — stock
    and its thresholds are bounded by ``MAX_INTERVAL`` on the way in, and the per-use
    amounts are floored positive by :func:`_positive_quantity`. Past about 1e21
    JavaScript switches to exponential notation and Python does not, so the two would
    part company there; nothing that far out can reach either formatter.

    Total, like :func:`_positive_quantity`: a value too large to quantize, or not a
    number at all, falls back to plain ``repr`` rather than raising. Rendering a
    number oddly is a blemish, but raising here would take down a whole
    shopping-list sync pass over one malformed part.
    """
    label = str(unit or "").strip()
    number = float(value)
    if math.isfinite(number):
        # Room for the widest double plus the three places we quantize to; the
        # default context is 28 digits, which a value past ~1e25 overruns.
        with decimal.localcontext() as ctx:
            ctx.prec = _QUANTIZE_PRECISION
            quantized = float(
                Decimal(number).quantize(_QUANTUM, rounding=decimal.ROUND_HALF_UP)
            )
        whole = int(quantized)
        text = str(whole if quantized == whole else quantized)
        text = text.replace(".", decimal_mark(lang))
    else:
        text = str(number)
    return f"{text} {label}" if label else text


def part_restock_label(part: dict, lang: str | None = None) -> str:
    """How much a buy reminder is asking for, as a short suffix — or ``""``.

    Three cases, and the empty one is the point: a part measured in something reads
    "500 ml", a part that restocks several spares at a time reads "×2", and the
    ordinary one-whole-spare part reads nothing at all. Appending "(×1)" to every
    reminder would be noise on the common case, and — because the shopping-list mirror
    matches its own lines by summary — would rewrite every line already on a
    household's list for no gain.
    """
    unit = part_stock_unit(part)
    quantity = part_restock_quantity(part)
    if unit:
        return format_quantity(quantity, unit, lang)
    if quantity > 1:
        return f"×{format_quantity(quantity, lang=lang)}"
    return ""


def part_wants_buy_task(part: dict) -> bool:
    """True when a part opts into an auto-created "buy" task while it's low.

    Requires a reorder threshold — without both ``stock`` and ``reorder_at`` there's
    no notion of "low" to drive the task (see :func:`part_has_reorder`).
    """
    return bool(part.get("create_buy_task")) and part_has_reorder(part)


def part_counts_uses(part: dict) -> bool:
    """True when a wear part measures its interval in uses rather than in time.

    Such a part generates 2 tasks instead of 1 (see ``reconcile.reconcile_part_tasks``):
    a **use task** the household completes once per use, and a **replacement task**
    that arms once enough uses accumulate. Every condition has to hold — a consumable
    part with a stray ``replace_unit`` is not a counted wear item, and neither is a
    wear part whose target was cleared.
    """
    return (
        part.get("type") == PART_WEAR
        and part.get("replace_unit") == UNIT_USES
        and bool(part.get("replace_interval"))
    )


def part_tag_role(part: dict) -> str:
    """Which of a wear part's derived tasks its ``tag_id`` completes.

    A counted wear item's tag is on the thing that is *used* — the jacket, the boots —
    so a scan records 1 use and goes to the **use task**; its replacement task is
    armed by the count, not by a tap. A time-measured part has only the maintenance
    task, so the tag goes there. One tag, one task: the reconciler clears the binding
    from the other half, so a scan never completes both.
    """
    return PART_ROLE_USE if part_counts_uses(part) else PART_ROLE_REPLACE


def part_use_target(part: dict) -> int:
    """How many uses a counted wear item runs before its replacement task arms."""
    return int(part.get("replace_interval") or 0)


def part_carried_uses(part: dict) -> int:
    """Uses counted before this part record arrived here, and 0 for a native one.

    A counted wear item's count *is* its use task's completion log, and neither derived
    task travels in the portable document — so an import rebuilt both halves empty and a
    jacket at 24 of 25 wears came back at 0 of 25, while a months-measured part survived
    on ``last_replaced``. This carries the figure the log cannot.

    It self-expires: :func:`reconcile.counted_uses` adds it only while the replacement
    task has never been completed or skipped, which is the state a freshly minted one is
    in. So there is no reset path to keep in step with anything.
    """
    return int(part.get("carried_uses") or 0)


def part_use_noun(part: dict) -> str:
    """What this part's uses are called, in the plural (``""`` when the part is silent).

    Empty on purpose rather than "use": the fallback word is localized, and the panel
    is the surface that has the viewer's language. Returning English here would put an
    untranslated word in front of every non-English household.
    """
    return str(part.get("use_noun") or "").strip()


def part_action(part: dict) -> str:
    """Which name template a part's maintenance task uses (``replace`` by default)."""
    action = str(part.get("action") or "").strip()
    return action if action in PART_ACTIONS else PART_ACTION_REPLACE


def part_replace_backstop(part: dict) -> dict[str, Any] | None:
    """A counted wear item's ``{interval, unit}`` time backstop, or ``None``.

    "Every 25 wears, **or** every 12 months, whichever comes first." Only a counted
    wear item can carry one, so a part that measures its interval in months already
    has its answer in ``replace_interval`` and gets ``None`` here.
    """
    if not part_counts_uses(part):
        return None
    backstop = part.get("replace_also_every")
    return backstop if isinstance(backstop, dict) else None


def use_retention_cap(part: dict) -> int:
    """How many use completions to keep for *part*.

    ``min(max(2 x target, MIN_USE_RETENTION), MAX_COMPLETION_HISTORY)``. The
    load-bearing window is "uses since the last replacement", so 1 target's worth is
    the floor of what correctness needs; 2 is what ``sensor_tasks.usage_interval_stats``
    needs to report a cadence. Self-scaling, so a household never sets a retention
    option. The upper clamp is the global completion cap, which
    ``recurrence._record_entry`` applies anyway — and ``MAX_USE_TARGET`` is chosen so
    that ``2 x target`` cannot exceed it, so the clamp never actually bites and the 2
    rules agree everywhere.
    """
    target = part_use_target(part)
    return min(max(2 * target, MIN_USE_RETENTION), MAX_COMPLETION_HISTORY)


# Stock-change outcomes, returned by ``stock_transition`` / ``consume_part_stock`` /
# ``adjust_part_stock``. Each maps to one bus event (or none); see store.py.
STOCK_NONE = "none"
STOCK_LOW = "low"
STOCK_OUT = "out"
STOCK_RESTOCKED = "restocked"


def stock_crossing(before: dict, after: dict) -> str:
    """Classify the change from the part *before* to the part *after* as 1 transition.

    The 1 rule behind each stock event. It compares the status of the 2 records
    (:func:`part_stock_status`), so a new count and a new ``reorder_at`` both cross.
    A part that was not counted before has no level to cross from. A part that goes
    from out to low got better but is still low, so it reports nothing.
    """
    old, new = part_stock_status(before), part_stock_status(after)
    if new == old or STATUS_UNTRACKED in (old, new):
        return STOCK_NONE
    if new == STATUS_OUT:
        return STOCK_OUT
    if new == STATUS_LOW:
        return STOCK_LOW if old == STATUS_OK else STOCK_NONE
    return STOCK_RESTOCKED if part_has_reorder(after) else STOCK_NONE


def stock_crossings(before: list[dict], after: list[dict]) -> list[tuple[str, dict]]:
    """The ``(transition, part)`` of each part that an edit of a part list moved.

    Parts match by id. A part that the edit adds or removes crosses nothing.
    """
    old = {part.get("id"): part for part in before}
    found = [
        (stock_crossing(old[part.get("id")], part), part)
        for part in after
        if part.get("id") in old
    ]
    return [(crossing, part) for crossing, part in found if crossing != STOCK_NONE]


def stock_transition(old: float, new: float, reorder_at: float | None) -> str:
    """Classify a stock change from *old* to *new* as a single edge transition.

    Returns one of ``"none" | "low" | "out" | "restocked"``. This is the pure core
    behind the edge-triggered stock events: it fires once *per crossing* rather than on
    every step. Precedence matters — ``"out"`` (reaching zero) wins over ``"low"`` so a
    single decrement that drops an already-low part to zero is reported as out-of-stock,
    not a (repeat) low-stock. Out of stock needs only a count: a part with no
    ``reorder_at`` threshold still reports it. Low and restocked need the threshold.
    Quantities may be fractional; a draw-down that lands *below* zero is clamped by
    the callers, so ``<= 0`` and ``== 0`` mean the same thing here.
    """
    return stock_crossing(
        {"stock": old, "reorder_at": reorder_at},
        {"stock": new, "reorder_at": reorder_at},
    )


def consume_part_stock(part: dict, *, quantity: float | None = None) -> str:
    """Draw a quantity off a part's on-hand ``stock`` (never below zero).

    ``quantity`` is what the task that was completed takes. ``None`` — every caller
    before consumable links carried their own amount — takes the part's
    ``consume_quantity``, one whole spare by default, so a filter replacement behaves
    exactly as before. A stated amount goes through the same floor as a stored one
    (:func:`_positive_quantity`): junk falls back to the part's figure rather than
    raising, because a completion is a user action and refusing to record one over a
    malformed number would be worse than consuming the default.

    A no-op (``STOCK_NONE``) for parts that don't track stock. Otherwise returns the
    edge transition (``stock_transition``) this consumption caused, so the caller
    emits at most one stock event per crossing rather than on every step while
    already low.
    """
    stock = part.get("stock")
    if stock is None:
        return STOCK_NONE
    per_use = part_consume_quantity(part)
    drawn = per_use if quantity is None else _positive_quantity(quantity, per_use)
    old = _round_stock(stock)
    new = _round_stock(max(0.0, old - drawn))
    part["stock"] = new
    return stock_transition(old, new, part.get("reorder_at"))


def adjust_part_stock(part: dict, delta: float) -> str:
    """Adjust a part's on-hand ``stock`` by ``delta`` (clamped to 0..MAX_INTERVAL).

    The upper clamp is the same limit ``_normalize_stock`` and the spares number
    apply. Without it a restock can store a count that every later edit of the
    appliance refuses (B15-3).

    Begins tracking from zero for a previously untracked part. ``delta`` may be
    fractional (``-0.33`` of a bottle is as valid as ``-1`` filter). Returns the edge
    transition (``stock_transition``) the adjustment caused — ``"low"`` / ``"out"`` on a
    decrease that crosses a threshold, ``"restocked"`` when a restock lifts it above
    the reorder point, else ``"none"``.
    """
    change = float(delta)
    # max() and min() return their first argument for NaN, so a NaN delta set the
    # stock to 0, and an infinite one raised OverflowError (B05-5).
    if not math.isfinite(change):
        raise AssetValidationError("delta must be a number")
    old = _round_stock(part.get("stock") or 0)
    new = _round_stock(min(float(MAX_INTERVAL), max(0.0, old + change)))
    part["stock"] = new
    return stock_transition(old, new, part.get("reorder_at"))


def normalize_fields(data: dict, *, today: date | None = None) -> dict:
    """Validate and normalize the user-supplied fields of an asset.

    Returns only the descriptive/provisioning fields (no id / created / device_id /
    identifiers — those are assigned by :func:`build_asset` and the provisioning
    layer). ``kind`` defaults to ``virtual``. *today* is threaded through to the parts
    normalizer so ``last_replaced`` is validated against the injected clock (the public
    :func:`build_asset` / :func:`merge_update` entry points pass ``now.date()``).
    """
    kind = data.get("kind", ASSET_KIND_VIRTUAL)
    if kind not in ASSET_KINDS:
        raise AssetValidationError(f"invalid kind: {kind!r}")

    fields: dict[str, Any] = {
        "kind": kind,
        "area_id": _normalize_area_id(data.get("area_id")),
    }

    if kind == ASSET_KIND_VIRTUAL:
        # We own this device, so a name is required (it titles the device page).
        name = str(_reject_boolean(_require(data, "name"), "name")).strip()
        if not name:
            raise AssetValidationError("name must not be empty")
        fields["name"] = name
        # Only a device we own can be a native subdevice of another via via_device.
        fields["parent_asset_id"] = data.get("parent_asset_id") or None
    else:  # ASSET_KIND_EXISTING — metadata attached to someone else's device.
        # The device supplies its own name; we only need to know which device.
        fields["name"] = str(_reject_boolean(data.get("name"), "name") or "").strip()
        fields["device_id"] = _require(data, "device_id")
        fields["parent_asset_id"] = None

    for key in _ALL_TEXT_FIELDS:
        value = _reject_boolean(data.get(key), key)
        fields[key] = str(value).strip() if value not in (None, "") else ""

    fields["documents"] = _normalize_documents(data.get("documents"))
    fields["icon"] = _normalize_icon(data.get("icon"))
    fields["metadata"] = _normalize_metadata(data.get("metadata"))
    fields["cost"] = _normalize_cost(data.get("cost"))
    fields["parts"] = _normalize_parts(data.get("parts"), today=today)

    related = data.get("related_device_ids") or []
    if not isinstance(related, list):
        raise AssetValidationError("related_device_ids must be a list")
    fields["related_device_ids"] = [str(d) for d in related if d]
    return fields


def _reject_boolean(value: Any, field: str) -> Any:
    """Refuse a boolean where text belongs, instead of storing its repr.

    The appliance twin of ``models._reject_boolean`` — same rule, its own exception
    type, written out here because ``assets`` and ``models`` are independent siblings.

    YAML 1.1 reads a bare ``no``, ``yes``, ``on`` and ``off`` as a boolean, and the
    import document's loader keeps that resolver so ``archived: no`` reads the way a
    writer of Home Assistant YAML expects. The cost landed on the text fields, where
    ``str()`` stored Python's repr instead: ``part_number: no`` became ``"False"``.
    """
    if isinstance(value, bool):
        raise AssetValidationError(
            f"{field} must be text. YAML reads a bare yes, no, on and off as true or "
            "false, so put quotation marks around the value."
        )
    return value


def normalize_external_id(value: Any) -> str:
    """Normalize the caller's stable key for an appliance.

    The appliance twin of ``models.normalize_external_id`` — same rules, same cap
    (``const.MAX_EXTERNAL_ID_LEN``), its own exception type so a bad key on an
    appliance reports as an appliance error. Written out here rather than imported
    because ``assets`` and ``models`` are deliberately independent siblings; the
    shared constant is the part that must not drift, and
    ``tests/unit/test_transfer_roundtrip.py`` exercises both.
    """
    if value is None:
        return ""
    text = str(_reject_boolean(value, "external_id")).strip()
    if len(text) > MAX_EXTERNAL_ID_LEN:
        raise AssetValidationError(
            f"external_id must be at most {MAX_EXTERNAL_ID_LEN} characters"
        )
    return text


def validate_source(source: Any) -> None:
    """Reject an appliance ``source`` that is not a mapping.

    The appliance twin of ``models.validate_source`` — same rule, its own exception
    type, written out here because ``assets`` and ``models`` are independent siblings
    (``tests/unit/test_transfer_roundtrip.py`` holds the two to each other).

    ``source`` is opaque provenance: Home Keeper never reads inside a namespace it
    does not own. The *shape* is not opaque, because every writer merges its own key
    into it and reads the rest back out, and a string would pass an ``isinstance``
    guard by being skipped and then break that merge long after the write.
    """
    if source is not None and not isinstance(source, dict):
        raise AssetValidationError("source must be a mapping")


def validate_managed_by(managed_by: Any) -> None:
    """Validate an appliance's optional ``managed_by`` ownership block.

    The appliance twin of ``models.validate_managed_by``, with the same rule: a
    ``deletion_protected`` appliance must record ``config_entry_id``, because that is
    how Home Keeper sees the owning integration go away and lifts the protection. A
    protected appliance without one could never be cleaned up except by ``force``.
    """
    if managed_by is None:
        return
    if not isinstance(managed_by, dict):
        raise AssetValidationError("managed_by must be a mapping")
    if managed_by.get("deletion_protected") and not managed_by.get("config_entry_id"):
        raise AssetValidationError(
            "managed_by.deletion_protected requires config_entry_id so the appliance "
            "can still be cleaned up if the managing integration is removed"
        )


def asset_is_managed(asset: dict[str, Any]) -> bool:
    """Whether an integration declares itself the owner of this appliance."""
    return isinstance(asset.get("managed_by"), dict)


def asset_locked_fields(asset: dict[str, Any]) -> frozenset[str]:
    """The appliance fields the owning integration keeps for itself.

    Empty for an ordinary appliance, and empty for a managed one that locks nothing.
    The names come from :data:`const.ASSET_LOCKED_FIELDS`; every one but ``parts`` is
    a plain strip in :func:`merge_update`, and ``parts`` keeps the user's stock fields
    (see :func:`_merge_managed_parts`).
    """
    if not asset_is_managed(asset):
        return frozenset()
    locked = asset["managed_by"].get("locked_fields") or []
    return frozenset(str(field) for field in locked)


def deletion_blocked(asset: dict, *, orphaned: bool, force: bool = False) -> bool:
    """Whether an appliance's deletion should be refused.

    The appliance twin of ``models.deletion_blocked``, and the same rule: only a
    ``deletion_protected`` managed appliance is protected, only while its owner is
    still present. Once the owner is gone — uninstalled, disabled, failing to load —
    the appliance is orphaned and must stay deletable, or the protection becomes a
    trap. A ``force`` delete bypasses it entirely.
    """
    if force:
        return False
    managed_by = asset.get("managed_by")
    if not (isinstance(managed_by, dict) and managed_by.get("deletion_protected")):
        return False
    return not orphaned


def build_asset(data: dict, *, now: datetime) -> dict:
    """Create a brand-new asset dict (with id, created, and provisioning anchors)."""
    fields = normalize_fields(data, today=now.date())
    # Files are upload-only (they own an on-disk blob, which a brand-new asset can't
    # have yet), so a create payload can only seed link documents.
    fields["documents"] = [d for d in fields["documents"] if d.get("kind") == "link"]
    validate_source(data.get("source"))
    validate_managed_by(data.get("managed_by"))
    if "parts" in asset_locked_fields(data):
        # The household decides where it keeps the parts of a managed appliance.
        for part in fields["parts"]:
            part.update(area_id=None, where="", stock_source=None)
    asset_id = str(uuid.uuid4())
    asset: dict[str, Any] = {
        "id": asset_id,
        "created": now.isoformat(),
        # device_id is the registry anchor: for an existing-device asset it is the
        # user-chosen target; for a virtual asset it is filled in once the device
        # is provisioned. identifiers/connections snapshot the device for
        # reconciliation when another integration recreates it under a new id.
        "device_id": fields.pop("device_id", None),
        "identifiers": [],
        "connections": [],
        # An author-chosen stable key for import/export. Normalized here rather than
        # in ``normalize_fields`` so an update can only set it when actually sent.
        "external_id": normalize_external_id(data.get("external_id")),
        # Optional provenance, echoed verbatim: ``{namespace: payload}`` saying which
        # integration made this appliance and what it means to that integration. Home
        # Keeper reads nothing inside a namespace it does not own.
        "source": data.get("source"),
        # Optional well-known ownership block Home Keeper *does* read: which fields
        # the owner keeps, whether the appliance is deletion-protected, and how to
        # name the owner in the panel. Create-only, like a task's.
        "managed_by": data.get("managed_by"),
        **fields,
    }
    if asset["kind"] == ASSET_KIND_VIRTUAL:
        asset["identifiers"] = [list(asset_device_identifier(asset_id))]
    return asset


def merge_update(existing: dict, updates: dict, *, now: datetime) -> dict:
    """Return *existing* updated with *updates*, re-validating the whole record.

    ``kind`` and the virtual-device identifier are immutable after creation — an
    asset cannot switch between owning a device and decorating someone else's.

    When an integration owns the appliance (``managed_by`` with ``locked_fields``),
    those fields are dropped from *updates* before the merge, so a user edit or an
    automation never overwrites the owner's values. ``parts`` is the one locked field
    that is not simply dropped: the owner owns the list, and the user still owns every
    stock field on each part (:func:`_merge_managed_parts`).
    """
    locked = asset_locked_fields(existing)
    if locked:
        updates = {
            key: value
            for key, value in updates.items()
            if key not in locked or key == "parts"
        }
    candidate: dict[str, Any] = {
        "kind": existing.get("kind", ASSET_KIND_VIRTUAL),
        "name": updates.get("name", existing.get("name")),
        "area_id": updates.get("area_id", existing.get("area_id")),
        "device_id": updates.get("device_id", existing.get("device_id")),
        "cost": updates.get("cost", existing.get("cost")),
        "icon": updates.get("icon", existing.get("icon")),
        "parent_asset_id": updates.get(
            "parent_asset_id", existing.get("parent_asset_id")
        ),
        # An update without ``parts`` does not touch them: the stored parts are kept
        # below as they are, never normalized again (B05-1). Equivalent mutant: the
        # default is replaced by the stored parts below, and None normalizes to [].
        "parts": _keep_unsent(
            existing.get("parts") or [],
            updates.get("parts", []),  # pragma: no mutate
        ),
        "metadata": updates.get("metadata", existing.get("metadata", [])),
        "documents": updates.get("documents", existing.get("documents", [])),
        "related_device_ids": updates.get(
            "related_device_ids", existing.get("related_device_ids", [])
        ),
    }
    for key in _ALL_TEXT_FIELDS:
        candidate[key] = updates.get(key, existing.get(key))

    fields = normalize_fields(candidate, today=now.date())
    # Preserve backend-managed part fields across the edit.
    if "parts" in updates:
        fields["parts"] = _merge_parts(existing.get("parts", []), fields["parts"])
        if "parts" in locked:
            # A managed appliance's part list belongs to its owner. The user's edit
            # reaches the stock fields of the parts that are already there, and
            # nothing else — see :func:`_merge_managed_parts`.
            fields["parts"] = _merge_managed_parts(
                existing.get("parts", []), fields["parts"]
            )
    else:
        # Normalizing a stored part again clears its file fields and can refuse a
        # value that was valid when it was stored, so keep the parts as stored.
        fields["parts"] = copy.deepcopy(existing.get("parts") or [])
    # File documents are upload-only: a generic write controls only links, and always
    # carries the stored file documents through (see _merge_documents).
    if "documents" in updates:
        fields["documents"] = _merge_documents(
            existing.get("documents", []), fields["documents"]
        )
        # _normalize_documents caps only the *incoming* payload; _merge_documents then
        # prepends the stored file documents, so the merged total can exceed the cap.
        # Enforce it on the assembled result (mirrors append_document's merged cap).
        if len(fields["documents"]) > _MAX_DOCUMENTS:
            raise AssetValidationError(
                f"an appliance can have at most {_MAX_DOCUMENTS} documents"
            )

    merged = dict(existing)
    # For a virtual asset, normalize_fields omits device_id, so the provisioned
    # device_id is preserved. For an existing-device asset it carries through the
    # (re-)chosen target. Either way the kind and virtual identifier are immutable.
    merged.update(fields)
    merged["kind"] = existing.get("kind", ASSET_KIND_VIRTUAL)
    # Only rewrite the import/export key when the caller actually sent it, so an
    # import that updates an appliance without restating the key leaves it in place.
    if "external_id" in updates:
        merged["external_id"] = normalize_external_id(updates["external_id"])
    # Ownership is create-only, with one exception: an owner that is being removed
    # clears its own block, and the appliance stays behind as an ordinary one the
    # household keeps. Any other value is ignored, so a caller cannot take an
    # appliance over by updating it.
    if "managed_by" in updates and updates["managed_by"] is None:
        merged["managed_by"] = None
    return merged


def migrate_legacy_part_numbers(asset: dict) -> bool:
    """Convert a pre-parts ``part_numbers`` string into a single consumable part.

    Returns ``True`` if the asset was changed (so the caller persists it). Keeps the
    storage document backward-compatible without a version bump.
    """
    if "parts" in asset and asset["parts"] is not None:
        legacy = asset.pop("part_numbers", None)
        if legacy:  # both present: fold legacy in, then drop it
            asset["parts"] = [*asset["parts"], _legacy_part(legacy)]
            return True
        return False
    legacy = asset.pop("part_numbers", None)
    asset["parts"] = [_legacy_part(legacy)] if legacy else []
    return True


def backfill_part_fields(asset: dict) -> None:
    """Give each stored part the place fields, empty, when an older version wrote it.

    Without them, the first edit after an upgrade that changes nothing would compare
    as a change, and would fire an updated event. Nothing needs a save for it.
    """
    for part in asset.get("parts") or []:
        part.setdefault("area_id", None)
        part.setdefault("where", "")
        part.setdefault("stock_source", None)


def migrate_documents_from_manual_url(asset: dict) -> bool:
    """Fold a legacy ``manual_url`` into the ``documents`` list.

    Returns ``True`` if the asset was changed (so the caller persists it). The old
    single manual link becomes one ``link`` document; ``manual_url`` is dropped. Keeps
    the storage document backward-compatible without a version bump, and guarantees
    every asset carries a ``documents`` list afterwards.
    """
    legacy = asset.pop("manual_url", None)
    changed = legacy is not None
    documents = asset.get("documents")
    if not isinstance(documents, list):
        documents = []
        changed = True
    if legacy:
        try:
            url = _normalize_http_url(legacy, "manual_url")
        except AssetValidationError:
            url = ""
        # Idempotent: only add when no existing document already points at this url.
        if url and not any(
            d.get("kind") == "link" and d.get("url") == url for d in documents
        ):
            documents = [
                *documents,
                {
                    "id": str(uuid.uuid4()),
                    "kind": "link",
                    "name": _url_host(url),
                    "url": url,
                    "created": "",
                },
            ]
    asset["documents"] = documents
    return changed


def _legacy_part(text: str) -> dict:
    return {
        "id": str(uuid.uuid4()),
        "name": str(text).strip(),
        "part_number": "",
        "type": PART_CONSUMABLE,
        "vendor": "",
        "cost": None,
        "notes": "",
        "replace_interval": None,
        "replace_unit": None,
        "last_replaced": None,
    }


# ── task ↔ appliance association & completion-history retention ───────────────
# These pure helpers answer "which tasks belong to this appliance" and preserve a
# deleted task's completion history on its appliance. The retention rule is
# reference-counting: a task's history outlives the task only while an appliance
# still references it (a part-derived, device-attached, or related-device task). A
# standalone task's history is dropped with it, and deleting an appliance drops the
# archive with it (it is a field on the asset record).


def _part_asset_ids(task: dict) -> list[str]:
    """The appliance ids whose parts *task* is about, strongest first.

    A wear part's derived task, or an old 1-link task, names 1 appliance in
    ``source.part``. A task linked to consumables names 1 in each entry of
    ``source.parts`` (#493), in order. ``reconcile`` imports this module, so this
    reads the 2 keys itself.
    """
    source = task.get("source")
    if not isinstance(source, dict):
        return []
    ids: list[str] = []
    part = source.get("part")
    if isinstance(part, dict) and part.get("asset_id"):
        ids.append(part["asset_id"])
    links = source.get("parts")
    for link in links if isinstance(links, list) else []:
        if isinstance(link, dict) and link.get("asset_id"):
            ids.append(link["asset_id"])
    return ids


def task_relates_to_asset(task: dict, asset: dict) -> bool:
    """True when *task* is associated with *asset*.

    A task belongs to an appliance when it is derived from one of the appliance's
    wear parts, takes one of its consumables, is attached to the appliance's device,
    or is attached to a device the appliance lists as related.
    """
    if asset.get("id") in _part_asset_ids(task):
        return True
    device_id = task.get("device_id")
    if not device_id:
        return False
    if asset.get("device_id") and device_id == asset["device_id"]:
        return True
    return device_id in (asset.get("related_device_ids") or [])


def tasks_for_asset(asset: dict, tasks: list[dict]) -> list[dict]:
    """Every task associated with *asset* (see :func:`task_relates_to_asset`)."""
    return [task for task in tasks if task_relates_to_asset(task, asset)]


def find_archiving_asset(assets_by_id: dict[str, dict], task: dict) -> dict | None:
    """The asset a deleted *task*'s history should be preserved on, or None.

    Precedence: the part-source appliance (the strong, explicit link) first, then
    the first appliance that owns or relates to the task's device. Returns None for
    a standalone task — its history is dropped on delete.
    """
    for part_asset_id in _part_asset_ids(task):
        if (part_asset := assets_by_id.get(part_asset_id)) is not None:
            return part_asset
    device_id = task.get("device_id")
    if device_id:
        for asset in assets_by_id.values():
            if asset.get("device_id") == device_id or device_id in (
                asset.get("related_device_ids") or []
            ):
                return asset
    return None


def build_archived_history(task: dict, *, archived_at: str) -> dict:
    """A ``task_history`` entry snapshotting a deleted task's completions.

    The task name and part id are snapshotted so the appliance view still reads
    correctly after the task (and possibly its wear part) is gone.
    """
    source = task.get("source")
    part_id = None
    if isinstance(source, dict) and isinstance(source.get("part"), dict):
        part_id = source["part"].get("part_id")
    elif isinstance(source, dict) and isinstance(source.get("parts"), list):
        # A task linked to consumables (#493) names its first linked part.
        part_id = next(
            (
                link.get("part_id")
                for link in source["parts"]
                if isinstance(link, dict) and link.get("part_id")
            ),
            None,
        )
    return {
        "task_id": task.get("id"),
        "task_name": task.get("name"),
        "part_id": part_id,
        "completions": list(task.get("completions", [])),
        "archived_at": archived_at,
    }


def append_task_history(asset: dict, entry: dict) -> bool:
    """Append history *entry* to *asset*'s ``task_history`` (in place).

    Skips an entry with no completions (nothing worth preserving) and a duplicate
    of an already-archived task id. Returns ``True`` when the asset was changed.
    """
    if not entry.get("completions"):
        return False
    history = asset.setdefault("task_history", [])
    if any(e.get("task_id") == entry.get("task_id") for e in history):
        return False
    history.append(entry)
    return True


def has_archived_completion(asset: dict, task_id: str, ts: str) -> bool:
    """Whether *asset*'s history has an archived completion of *task_id* at *ts*.

    The ``delete_archived_completion`` service checks this first, so a call that
    names no stored completion gets an error (B21-3).
    """
    return any(
        entry.get("task_id") == task_id
        and any(c.get("ts") == ts for c in entry.get("completions", []))
        for entry in asset.get("task_history") or []
    )


def remove_archived_completion(asset: dict, task_id: str, ts: str) -> bool:
    """Remove a single archived completion (ISO *ts*) from *asset*'s history.

    Targets the ``task_history`` entry for *task_id* and drops the first completion
    matching *ts*; if that empties the entry, the entry is removed entirely. Mutates
    *asset* in place and returns ``True`` when something changed.
    """
    history = asset.get("task_history") or []
    for index, entry in enumerate(history):
        if entry.get("task_id") != task_id:
            continue
        completions = list(entry.get("completions", []))
        for i, completion in enumerate(completions):
            if completion.get("ts") == ts:
                del completions[i]
                if completions:
                    history[index] = {**entry, "completions": completions}
                else:
                    del history[index]
                asset["task_history"] = history
                return True
        return False
    return False


def would_create_cycle(
    assets_by_id: dict[str, dict], asset_id: str, parent_asset_id: str | None
) -> bool:
    """True if setting *parent_asset_id* on *asset_id* would form a parent cycle."""
    seen = {asset_id}
    cursor = parent_asset_id
    while cursor:
        if cursor in seen:
            return True
        seen.add(cursor)
        parent = assets_by_id.get(cursor)
        cursor = parent.get("parent_asset_id") if parent else None
    return False
