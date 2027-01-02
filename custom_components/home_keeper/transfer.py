"""The portable Home Keeper document: one YAML shape export writes and import reads.

Home Keeper's data has always been easy to *reach* — every action is a service — and
hard to *move*. Somebody arriving from a spreadsheet, from a dead app, or from years of
notes in OneNote had no way in but the panel, one task at a time; somebody moving to a
new Home Assistant had no way out at all. This module is that road, in both directions.

Three properties are the whole design, and each one is load-bearing:

**Symmetry.** Export emits exactly what import accepts. Hand somebody (or something)
one exported file and "make me twelve more like this" is a complete instruction — the
example *is* the schema.

**The record is the service payload.** A ``tasks`` record is an ``add_task`` payload
plus a handful of document-only keys; an ``appliances`` record is an ``add_asset``
payload. So ``services.yaml`` — and the API reference generated from it — already
documents every field, and keeps doing so for free.

**Derive, never restate.** The export names the fields it *excludes*, not the ones it
emits (:data:`EXCLUDED_TASK_KEYS`, :data:`EXCLUDED_ASSET_KEYS`). Add a field to
``models.build_task`` tomorrow and it travels in both directions with no edit here,
because import feeds the record straight back into ``models.normalize_fields``, which
already knows it. A hand-maintained allowlist would have been stale by the second
release; the only way a new field fails to travel is if somebody deliberately excludes
it, with a reason, in one line. ``tests/unit/test_transfer_roundtrip.py`` is what makes
that enforceable.

Pure, like ``appliance_report.py``: imports nothing from Home Assistant, so the whole
planning pass — validation, matching, id remapping, history folding — is unit-testable
with an injected clock and runs to completion *before* anything reaches disk.
"""

from __future__ import annotations

import uuid
from collections.abc import Container
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from functools import lru_cache
from typing import Any

from . import assets as assets_model
from . import models, reconcile, recurrence, resolve, steps, task_photos
from .const import (
    ASSET_KIND_EXISTING,
    COMPLETION_ENTRY_FIELDS,
    MAX_COMPLETION_HISTORY,
    MAX_IMPORT_BYTES,
    MAX_IMPORT_RECORDS,
    REC_FIXED,
    SKIP_ENTRY_FIELDS,
    TASK_SOURCE_BUY,
    TASK_SOURCE_DECLARATIVE_COMPANION,
    TASK_SOURCE_PART,
    TASK_SOURCE_PARTS,
    TASK_SOURCE_PROBLEM_SENSOR,
    TRANSFER_FORMAT,
    TRANSFER_SCHEMA_URL,
)

# ── What does not travel ─────────────────────────────────────────────────────
#
# The only field lists in this module. Everything not named here rides along, in
# both directions, with no code change — see the module docstring.

EXCLUDED_TASK_KEYS: tuple[tuple[str, str], ...] = (
    ("id", "carried in the envelope's own slot, not as an ordinary field"),
    (
        "created",
        "stamped fresh on import; a copied timestamp would claim the record "
        "was made on another install's clock",
    ),
    ("next_due", "derived from the schedule and the history, recomputed on import"),
    (
        "deferred_from",
        "the occurrence a snooze moved; it has a meaning only next to `next_due`, "
        "which does not travel",
    ),
    (
        "due_cause",
        "why the task is due; it has a meaning only next to `next_due`, which does "
        "not travel",
    ),
    ("last_completed", "derived from the history, restated by replaying it"),
    ("completions", "re-shaped as `history`, keyed like the complete_task service"),
    ("skips", "re-shaped as `skips`, keyed like the completion entries"),
    (
        "source",
        "only its reserved namespaces: a task carrying one of those is not "
        "exported, except the consumable links the user made, which are dropped and "
        "counted in `skipped`. The namespaces of an integration travel.",
    ),
    ("managed_by", "an owning integration's block; such a task is not exported"),
    (
        "photos",
        "uploaded files, which a text document has no room for; a bundle carries "
        "them in its `files` section, and a YAML export counts them in `skipped`",
    ),
)
"""``(key, reason)`` for every stored task key the document deliberately drops.

A reason is mandatory, and ``tests/unit/test_transfer_coverage.py`` enforces it: the
next person to exclude a field has to say why, in the place the decision lives.
"""

EXCLUDED_ASSET_KEYS: tuple[tuple[str, str], ...] = (
    ("id", "carried in the envelope's own slot, not as an ordinary field"),
    ("created", "stamped fresh on import, like a task's"),
    (
        "identifiers",
        "a registry snapshot of *this* install's device, meaningless on "
        "another one; provisioning rebuilds it",
    ),
    ("connections", "the same registry snapshot"),
    (
        "device_id",
        "re-resolved on import — restated readably as `appliance`/`area` "
        "and re-emitted as `device_id` only so a same-install re-import is exact",
    ),
    (
        "task_history",
        "completions archived from deleted tasks; the tasks that made "
        "them are gone, so there is nothing on the other side to attach them to",
    ),
    (
        "source",
        "the integration that made the appliance; one carrying a source is not "
        "exported, because that integration makes it again on the other side",
    ),
    (
        "managed_by",
        "an owning integration's block; such an appliance is not exported",
    ),
)

EXCLUDED_PART_KEYS: tuple[tuple[str, str], ...] = (
    (
        "file_name",
        "the part's single uploaded file, which a text document has no room for; "
        "a bundle carries it in its `files` section, and a YAML export counts it "
        "in the envelope's `skipped`",
    ),
    ("file_content_type", "the same uploaded file, its media type"),
    ("file_size", "the same uploaded file, its size"),
)
"""Keys a stored part holds that the document leaves out, and why.

A part is a record inside a record, and it gets the same treatment: exported through
:func:`_strip`, so it states only what is true of it. The parts list went past
untouched from the first export, and a stored part holds up to ten nulls that
``_normalize_part`` writes — which the published JSON Schema types as ``number``, so
a real export of an ordinary wear part failed the schema Home Keeper writes for it.
Nothing said so: the one gate that saw it reported green through the failure.

These 3 are also exactly the keys ``_PART_SCHEMA`` refuses, so emitting them made
``home_keeper.update_asset`` answer 400 for an automation replaying an export.
``tests/unit/test_transfer_coverage.py`` holds both halves of that to account.
"""

EXCLUDED_STORE_KEYS: tuple[tuple[str, str], ...] = (
    (
        "problem_notes",
        "keyed by a live entity_id, which names nothing on another install",
    ),
    ("problem_steps", "the same"),
    (
        "shopping_items",
        "bookkeeping for a mirror on someone else's to-do list, rebuilt by the sync",
    ),
    ("todo_list_items", "the same — a mirror's bookkeeping, rebuilt by the sync"),
    ("todo_lists", "the same — the sync learns it again from the lists"),
    (
        "declarative_companions",
        "deferred to a later `declarative_companions:` section rather than "
        "dropped; format 1 leaves the top level open for it",
    ),
)
"""Top-level keys of the storage document that no section covers, and why.

``tests/unit/test_transfer_coverage.py`` parses ``store._save`` and fails when a new
key appears in neither this table nor :data:`SECTIONS`. That is the gate for a whole
new *feature* — which is how ``declarative_companions`` and ``todo_list_items``
arrived — rather than for a new field on an existing one.
"""

SECTIONS: tuple[str, ...] = ("appliances", "tasks")
"""The document's data sections, in the order import applies them.

Appliances first: a task points at an appliance's *device*, and a virtual appliance
has no device id until it is provisioned.
"""

# Reserved ``source`` namespaces. A task carrying one belongs to a reconciler that
# regenerates it from a part, a sensor or a declarative companion — all of which the
# document either carries (parts) or deliberately does not (declarative companions).
# Exporting such a task would promise to restore something the reconciler would
# immediately overwrite or delete.
_RECONCILER_SOURCES = frozenset(
    {
        TASK_SOURCE_PART,
        TASK_SOURCE_PARTS,
        TASK_SOURCE_BUY,
        TASK_SOURCE_PROBLEM_SENSOR,
        TASK_SOURCE_DECLARATIVE_COMPANION,
    }
)

# Document-only keys on a record: everything that is not simply a service field.
_TASK_EXTRA_KEYS = frozenset(
    {"external_id", "appliance", "area", "history", "skips", "moved_occurrences"}
)
_ASSET_EXTRA_KEYS = frozenset({"external_id", "area", "archived"})

# The two ``add_task`` fields the published schema does not offer. ``normalize_fields``
# accepts either, so a document setting one is not refused — but the task it creates is
# one :func:`is_portable_task` then declines to export, which makes it a trap rather
# than a feature. The schema is permissive, so leaving them out hides them from an
# editor's completions without rejecting a file that has them.
UNPORTABLE_TASK_KEYS: tuple[str, ...] = ("source", "managed_by")

# The same 2 fields on an appliance, withheld from the published schema for the same
# reason: ``add_asset`` accepts them, and an appliance that has them is one
# :func:`is_portable_asset` declines to export.
UNPORTABLE_ASSET_KEYS: tuple[str, ...] = ("source", "managed_by")


# ── Results ──────────────────────────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class Problem:
    """One reason a document, or one record in it, cannot be applied as written."""

    section: str
    index: int | None
    path: str
    message: str
    severity: str = "error"
    """``"error"`` blocks the whole import; ``"warning"`` is reported and applied.

    Forward compatibility rides on this distinction. A key this version has never
    heard of is a warning — an older Home Keeper must be able to read a newer
    document — but it is a *named* warning, because silently discarding something the
    author wrote is how a migration loses data without anybody noticing.
    """

    def as_dict(self) -> dict[str, Any]:
        return {
            "section": self.section,
            "index": self.index,
            "path": self.path,
            "message": self.message,
            "severity": self.severity,
        }


@dataclass(frozen=True, slots=True)
class PlannedRecord:
    """One record's resolved fate: what it will become, and why it matched."""

    section: str
    index: int
    record_id: str
    external_id: str
    name: str
    action: str
    """``"create"`` or ``"update"``."""
    matched_by: str | None
    """``"id"`` / ``"external_id"`` / ``"name"``, or ``None`` for a create."""
    payload: dict[str, Any]
    """The built record (create) or the updates mapping (update)."""

    def as_dict(self) -> dict[str, Any]:
        return {
            "section": self.section,
            "index": self.index,
            "id": self.record_id,
            "external_id": self.external_id,
            "name": self.name,
            "action": self.action,
            "matched_by": self.matched_by,
        }


@dataclass(frozen=True, slots=True)
class ImportPlan:
    """Everything the applier needs, decided before a single write happens."""

    records: tuple[PlannedRecord, ...] = ()
    problems: tuple[Problem, ...] = ()
    completions: int = 0
    skips: int = 0
    asset_refs: dict[str, str] = field(default_factory=dict, compare=False, repr=False)
    """The appliance references of the document, for :func:`replan_tasks`."""
    shared_refs: dict[str, set[str]] = field(
        default_factory=dict, compare=False, repr=False
    )
    """The references that several appliances answer to, for :func:`replan_tasks`."""

    @property
    def ok(self) -> bool:
        """Whether the plan may be applied: no problem at ``error`` severity."""
        return not any(p.severity == "error" for p in self.problems)

    def for_section(self, section: str) -> tuple[PlannedRecord, ...]:
        return tuple(r for r in self.records if r.section == section)

    def as_report(self, *, dry_run: bool) -> dict[str, Any]:
        """The service response: counts, per-record outcomes, and every problem."""
        counts: dict[str, Any] = {}
        for section in SECTIONS:
            planned = self.for_section(section)
            counts[section] = {
                "created": sum(1 for r in planned if r.action == "create"),
                "updated": sum(1 for r in planned if r.action == "update"),
            }
        counts["completions"] = self.completions
        counts["skips"] = self.skips
        return {
            "ok": self.ok,
            "dry_run": dry_run,
            "counts": counts,
            "records": [r.as_dict() for r in self.records],
            "problems": [p.as_dict() for p in self.problems],
        }


# ── Export ───────────────────────────────────────────────────────────────────


def is_portable_task(task: dict[str, Any]) -> bool:
    """Whether *task* is the user's to move, rather than an integration's to rebuild.

    A reconciler-owned task (a wear part's replacement reminder, a buy reminder, a
    problem-sensor mirror, a declarative companion's task) and a task an integration
    declares itself the owner of are both regenerated on the other side from the
    things that *are* in the document — the appliance and its parts — or by the
    integration itself. Copying them across would restore a record that the next
    reconcile pass deletes.
    """
    source = task.get("source")
    # The consumable links the user made by hand (B09-4) are in ``parts``. The task
    # is the user's own: the reconciler does not touch it. The task travels, and its
    # links are left behind and counted.
    if isinstance(source, dict) and (_RECONCILER_SOURCES - {TASK_SOURCE_PARTS}) & set(
        source
    ):
        return False
    return not task.get("managed_by")


def is_portable_asset(asset: dict[str, Any]) -> bool:
    """Whether *asset* is the user's to move, rather than an integration's to rebuild.

    An appliance an integration made and owns — the battery pool a battery glue keeps,
    with one part per battery type — is rebuilt on the other side by that integration
    from the devices it reads. Copying it across would restore an appliance the next
    reconcile pass rewrites, and its parts would arrive with a list the owner then
    replaces. The household's own appliances travel as they always did.
    """
    if asset.get("managed_by"):
        return False
    return not asset.get("source")


def _strip(
    record: dict[str, Any], excluded: tuple[tuple[str, str], ...]
) -> dict[str, Any]:
    """*record* minus the excluded keys, with empty-but-meaningless values dropped.

    Dropping ``""``/``[]``/``None`` keeps a hand-edited file readable — a task that
    sets nothing optional exports as four lines rather than thirty — and costs
    nothing on the way back in, because every normalizer already treats an absent key
    and an empty one the same way.
    """
    drop = {key for key, _reason in excluded}
    return {
        key: value
        for key, value in record.items()
        if key not in drop and value not in (None, "", [], {})
    }


def _entry_out(
    entry: dict[str, Any], *, when_key: str, allowed: list[str]
) -> dict[str, Any]:
    """One completion/skip log entry in document form: ``ts`` renamed, rest verbatim."""
    out: dict[str, Any] = {when_key: entry.get("ts")}
    for key in allowed:
        value = entry.get(key)
        if value not in (None, ""):
            out[key] = value
    # Written by Home Keeper at the Done or the Skip, and read by an undo (#658).
    return {**out, **steps.log_record(entry)}


def _task_out(
    task: dict[str, Any],
    *,
    area_names: dict[str, str],
    asset_by_device: dict[str, dict[str, Any]],
    shared_names: frozenset[str] = frozenset(),
) -> dict[str, Any]:
    """One stored task as a document record."""
    out = _strip(task, EXCLUDED_TASK_KEYS)
    out["id"] = task["id"]
    if foreign := _foreign_source(task):
        out["source"] = foreign
    if external_id := task.get("external_id"):
        out["external_id"] = external_id
    if area_id := task.get("area_id"):
        # Both, deliberately: the id makes a same-install re-import exact, the name
        # makes the file mean something on an install that has never seen that id.
        # Import prefers the id and falls back to the name, so stripping the ids out
        # of a hand-written copy still works.
        out["area"] = area_names.get(area_id, area_id)
    if (device_id := task.get("device_id")) and (
        owner := asset_by_device.get(device_id)
    ):
        out["appliance"] = _appliance_ref(owner, shared_names)
    if history := task.get("completions"):
        out["history"] = [
            _entry_out(e, when_key="completed_at", allowed=COMPLETION_ENTRY_FIELDS)
            for e in history
        ]
    if skips := task.get("skips"):
        out["skips"] = [
            _entry_out(e, when_key="skipped_at", allowed=SKIP_ENTRY_FIELDS)
            for e in skips
        ]
    return out


def _foreign_source(task: dict[str, Any]) -> dict[str, Any]:
    """The namespaces of ``source`` that Home Keeper does not reserve (X03-9).

    An integration finds its own tasks by its namespace in ``source``. Import accepts
    these namespaces, so they travel, and a restore keeps the link. A reserved
    namespace on an exported task is a consumable link the user made, and it does not
    travel (see :func:`count_consumable_links`).
    """
    source = task.get("source")
    if not isinstance(source, dict):
        return {}
    return {
        key: value for key, value in source.items() if key not in _RECONCILER_SOURCES
    }


def _appliance_ref(owner: dict[str, Any], shared_names: frozenset[str]) -> str:
    """How a task names its appliance in the document.

    The ``external_id`` first, then the name, then the appliance id. Import keeps
    the id of a new appliance, so the id resolves on another install too. A device id
    does not: it names nothing there (B04-2).

    A name that 2 appliances share is not a reference, because import cannot tell
    which one it means (B04-3). Such a task names its appliance by id. An appliance
    an integration owns keeps its name, because that integration builds it again
    with a new id on the other side.
    """
    if external_id := owner.get("external_id"):
        return str(external_id)
    name = owner.get("name")
    if name and (name not in shared_names or not is_portable_asset(owner)):
        return str(name)
    return str(owner["id"])


def _shared_names(assets: list[dict[str, Any]]) -> frozenset[str]:
    """The appliance names that more than one appliance has."""
    seen: set[str] = set()
    shared: set[str] = set()
    for asset in assets:
        if name := asset.get("name"):
            (shared if name in seen else seen).add(name)
    return frozenset(shared)


def count_consumable_links(tasks: list[dict[str, Any]]) -> int:
    """How many consumable links the document leaves behind (B09-4).

    A task the user linked to consumables by hand travels, but its links do not:
    import refuses the reserved ``parts`` and ``part`` namespaces of ``source``. Each
    link counts in the envelope, like an uploaded file, so somebody restoring onto a
    new install knows to link them again.
    """
    return sum(
        len(reconcile.consumable_links(task))
        for task in tasks
        if is_portable_task(task)
    )


def _counted_uses_by_part(
    assets: list[dict[str, Any]], tasks: list[dict[str, Any]]
) -> dict[tuple[str, str], int]:
    """The live count of every counted wear item, keyed by ``(asset_id, part_id)``.

    The one computed value in the exporter, and a deliberate exception to this module's
    "derive, never restate" rule. The count *is* the use task's completion log, and
    neither derived task is portable — so restating it on the part is the only way it
    survives the document at all. It is computed by :mod:`reconcile`, not here, so the
    figure in the file is the same one the reminder acts on.
    """
    by_id = {a["id"]: a for a in assets if a.get("id")}
    by_tid = {t["id"]: t for t in tasks if t.get("id")}
    counts: dict[tuple[str, str], int] = {}
    for asset, part, use_task, replace_task in reconcile.counted_part_pairs(
        by_id, by_tid
    ):
        counts[(asset["id"], part["id"])] = reconcile.counted_uses(
            use_task, replace_task, part
        )
    return counts


def _asset_out(
    asset: dict[str, Any],
    *,
    area_names: dict[str, str],
    counted_uses: dict[tuple[str, str], int] | None = None,
) -> dict[str, Any]:
    """One stored appliance as a document record, link documents only."""
    out = _strip(asset, EXCLUDED_ASSET_KEYS)
    out["id"] = asset["id"]
    if external_id := asset.get("external_id"):
        out["external_id"] = external_id
    if area_id := asset.get("area_id"):
        out["area"] = area_names.get(area_id, area_id)
    if device_id := asset.get("device_id"):
        # Only meaningful for an ``existing``-kind appliance decorating somebody
        # else's device; a virtual one is re-provisioned and gets a new id anyway.
        out["device_id"] = device_id
    if asset.get("archived_at"):
        out["archived"] = True
    out.pop("archived_at", None)
    documents = [
        dict(doc) for doc in asset.get("documents") or [] if doc.get("kind") == "link"
    ]
    if documents:
        out["documents"] = documents
    else:
        out.pop("documents", None)
    # Restate each counted wear item's live count on its part, and only when there is
    # one to state, so an ordinary export stays readable. An importing install rebuilds
    # both derived tasks empty, and this is what it counts from until the replacement
    # task is first completed or skipped there.
    #
    # Each part goes through ``_strip`` as well, because a part is a record too. That
    # also makes the copy this loop needs: ``_strip`` on the asset is shallow, so
    # ``out["parts"]`` is the *stored* list holding the *stored* dicts, and stamping one
    # in place wrote the export's figure into live storage, where ``_merge_parts`` then
    # read it back on a re-import and the household's own file doubled its own count.
    if parts := out.get("parts"):
        counts = counted_uses or {}
        stamped = []
        for stored_part in parts:
            # The computed figure when this part has its derived pair, and whatever
            # carry it already holds when it does not. A part mid-reconcile, or one in
            # a hand-edited store, has no pair to count from, and dropping a carry it
            # still holds would lose the very cycle this field exists to keep.
            count = counts.get(
                (asset["id"], stored_part.get("id")),
                int(stored_part.get("carried_uses") or 0),
            )
            part = _strip(stored_part, EXCLUDED_PART_KEYS)
            if count:
                part["carried_uses"] = count
            else:
                # A part with nothing to carry says nothing, rather than putting
                # `carried_uses: 0` on every wear item in every file.
                part.pop("carried_uses", None)
            # An edit keeps these fields when it leaves them out, so the file states
            # them when they are empty too (as "", so the file has no null).
            # Without that, a restore keeps a newer value. A file from an older version
            # does not have them, and its import erases nothing.
            for key in assets_model.PART_KEEP_KEYS:
                part[key] = stored_part.get(key) or ""
            if area_id := stored_part.get("area_id"):
                part["area"] = area_names.get(area_id, area_id)
            stamped.append(part)
        out["parts"] = stamped
    return out


def count_file_documents(assets: list[dict[str, Any]]) -> int:
    """How many uploaded files the document leaves behind.

    Reported in the envelope rather than passed over in silence: a text document has no
    room for a blob, and somebody restoring onto a new install needs to know that
    three manuals are waiting to be re-uploaded, not discover it a month later.

    A part's own attached file counts here too. It is lost by the same rule and left
    behind by the same table (:data:`EXCLUDED_PART_KEYS`), so counting only the
    appliance's documents made the figure quietly low.
    """
    return sum(
        1
        for asset in assets
        for doc in asset.get("documents") or []
        if doc.get("kind") == "file"
    ) + sum(
        1
        for asset in assets
        for part in asset.get("parts") or []
        if part.get("file_name")
    )


def count_task_photos(tasks: list[dict[str, Any]]) -> int:
    """How many task photos the document leaves behind (see count_file_documents).

    Only the tasks the document carries count: a task that does not travel does not
    leave its photos behind either.
    """
    return sum(
        len(task_photos.photos_of(task)) for task in tasks if is_portable_task(task)
    )


def build_document(
    tasks: list[dict[str, Any]],
    assets: list[dict[str, Any]],
    *,
    area_names: dict[str, str] | None = None,
    version: str = "",
    now: datetime,
    include: tuple[str, ...] | list[str] | None = None,
    files_travel: bool = False,
) -> dict[str, Any]:
    """Render the store's tasks and appliances as one portable document.

    *include* names the sections to write. ``None`` writes every section, and a name
    that is not in :data:`SECTIONS` is ignored. *files_travel* is set for a bundle,
    which carries the uploaded files, so the envelope does not count them.
    """
    wanted = SECTIONS if include is None else tuple(include)
    names = area_names or {}
    document: dict[str, Any] = {
        "home_keeper": {
            "format": TRANSFER_FORMAT,
            "version": version,
            "exported_at": now.isoformat(),
        }
    }
    stored_assets = [a for a in assets if a.get("id")]
    portable_assets = [a for a in stored_assets if is_portable_asset(a)]
    skipped: dict[str, int] = {}
    if "appliances" in wanted:
        counted = _counted_uses_by_part(portable_assets, tasks)
        document["appliances"] = [
            _asset_out(a, area_names=names, counted_uses=counted)
            for a in portable_assets
        ]
        if not files_travel and (files := count_file_documents(portable_assets)):
            skipped["file_documents"] = files
    if "tasks" in wanted:
        # Every stored appliance, not only the portable ones: a task attached to an
        # appliance an integration owns still states which appliance it means, and the
        # name resolves against the appliance that integration rebuilds on the other
        # side. A device id would not.
        by_device = {a["device_id"]: a for a in stored_assets if a.get("device_id")}
        shared = _shared_names(stored_assets)
        document["tasks"] = [
            _task_out(
                t, area_names=names, asset_by_device=by_device, shared_names=shared
            )
            for t in tasks
            if is_portable_task(t)
        ]
        if links := count_consumable_links(tasks):
            skipped["consumable_links"] = links
        if not files_travel and (photos := count_task_photos(tasks)):
            skipped["task_photos"] = photos
    if skipped:
        document["home_keeper"]["skipped"] = skipped
    return document


# The implicit resolver the loader drops. Spelled out rather than reached for
# through yaml.resolver, so the reason sits next to the name.
_TIMESTAMP_TAG = "tag:yaml.org,2002:timestamp"
# The tags whose values are not JSON values. The loader has no constructor for them.
_NON_JSON_TAGS = frozenset(
    f"tag:yaml.org,2002:{name}" for name in ("binary", "set", "omap", "pairs")
) | {_TIMESTAMP_TAG}


@lru_cache(maxsize=1)
def _yaml_dialect() -> tuple[Any, Any]:
    """The ``(Dumper, Loader)`` pair this document is written and read with.

    Built once, and PyYAML is imported here rather than at module scope for the same
    reason ``ci/generate_api_docs.py`` does it: the pure modules are loaded at test
    collection, and ``pytest PyYAML Babel hypothesis`` is documented as four *optional*
    installs. A top-level import would make every transfer test need PyYAML to run.

    PyYAML is not in ``manifest.json``. Home Assistant reads ``configuration.yaml``
    with it, so it cannot boot without it — the same class as ``voluptuous``, which
    this integration also imports and does not declare. Declaring it would only add a
    pip resolution at setup that could move Home Assistant's own pinned version.
    """
    import yaml

    class _Dumper(yaml.SafeDumper):
        """Block YAML that reads like the worked example in the README."""

        def increase_indent(self, flow: bool = False, indentless: bool = False) -> Any:
            # PyYAML writes ``tasks:\n- name:``. Forcing ``indentless`` off puts the
            # dash under its key, which is how a person writes YAML by hand.
            return super().increase_indent(flow=flow, indentless=False)

        def ignore_aliases(self, data: Any) -> bool:
            # Never emit ``&a``/``*a``. The loader below refuses an alias, so a
            # document that used one would be unreadable by the code that wrote it.
            return True

    def _represent_str(dumper: Any, data: str) -> Any:
        # A multi-line note as a literal block instead of a quoted scalar with blank
        # lines in it. PyYAML falls back to a quoted form by itself when a line has
        # trailing whitespace, which a block scalar cannot hold, so this needs no guard.
        style = "|" if "\n" in data else None
        return dumper.represent_scalar("tag:yaml.org,2002:str", data, style=style)

    _Dumper.add_representer(str, _represent_str)

    class _Loader(yaml.SafeLoader):
        """Safe YAML, minus two behaviours this format has no use for.

        **Aliases are refused.** The format never needed anchors, and refusing them is
        what stops a billion-laughs expansion bomb: the attack is pure alias expansion,
        and :data:`MAX_IMPORT_RECORDS` cannot see it because a document is already
        expanded in memory by the time there are records to count. Refusing an alias
        also removes merge keys (``<<: *base``), which the format has never used.

        **Bare timestamps stay text.** The rule is that the document's scalars are
        JSON's scalars. Stock ``SafeLoader`` reads ``completed_at: 2026-03-04`` as a
        ``date`` and ``due: 2026-01-15T09:00:00`` as a ``datetime``; the second reaches
        ``datetime.fromisoformat`` and raises ``TypeError``, and either one inside a
        free-form ``metadata`` value would reach the store, where ``json.dumps`` cannot
        write it. Dropping the resolver makes both load as the exact strings the same
        document carried when it was JSON.

        The YAML 1.1 *boolean* resolver stays. Home Assistant's own loader keeps it and
        people write Home Assistant YAML every day, so ``enabled: no`` meaning false is
        what a reader expects; dropping it would make ``"no"`` a truthy string, which
        fails in the more surprising direction. The cost falls only on a hand-written
        file, because the exporter quotes such a value by itself.
        """

        def compose_node(self, parent: Any, index: Any) -> Any:
            if self.check_event(yaml.events.AliasEvent):
                event = self.peek_event()
                raise yaml.constructor.ConstructorError(
                    None,
                    None,
                    "a Home Keeper document cannot use an anchor or an alias",
                    event.start_mark,
                )
            return super().compose_node(parent, index)

    _Loader.yaml_implicit_resolvers = {
        first: [(tag, regexp) for tag, regexp in resolvers if tag != _TIMESTAMP_TAG]
        for first, resolvers in _Loader.yaml_implicit_resolvers.items()
    }
    # An explicit tag can still ask for a type that JSON does not have: ``!!binary``
    # gives bytes, ``!!set`` a set, ``!!timestamp`` a date. The store file cannot
    # hold one, so a later save fails and every change after the import is lost at
    # the next restart (B04-8). Without its constructor, such a tag is a syntax
    # error with a line and a column.
    _Loader.yaml_constructors = {
        tag: constructor
        for tag, constructor in _Loader.yaml_constructors.items()
        if tag not in _NON_JSON_TAGS
    }

    return _Dumper, _Loader


def document_to_yaml(document: dict[str, Any]) -> str:
    """The document as a file a person can read and an assistant can copy.

    The first line is a ``yaml-language-server`` modeline naming the published schema,
    so an exported file validates and completes itself in an editor. It is a comment,
    so every parser skips it and the round trip is unaffected.
    """
    import yaml

    dumper, _loader = _yaml_dialect()
    body = yaml.dump(
        document,
        Dumper=dumper,
        sort_keys=False,
        default_flow_style=False,
        allow_unicode=True,
        indent=2,
        # Only affects where a long scalar wraps; every width round-trips, so no
        # assertion can tell one from another.
        width=100,  # pragma: no mutate
    )
    return f"# yaml-language-server: $schema={TRANSFER_SCHEMA_URL}\n{body}"


class DocumentSyntaxError(ValueError):
    """The text is not YAML at all, so there is no document to validate."""

    def __init__(self, message: str, *, line: int | None, column: int | None) -> None:
        super().__init__(message)
        self.message = message
        self.line = line
        self.column = column

    def as_problem(self) -> Problem:
        """The failure as an ordinary problem row, with somewhere to look."""
        where = "home_keeper"
        if self.line is not None and self.column is not None:
            where = f"line {self.line}, column {self.column}"
        return Problem(
            section="home_keeper", index=None, path=where, message=self.message
        )


def parse_document(text: str) -> Any:
    """Read a document from text. The partner of :func:`document_to_yaml`.

    Every JSON document is also YAML, so a file written before the format was YAML
    still reads — with one exception worth stating: YAML forbids a tab as indentation,
    so hand-written tab-indented JSON is refused. No exported file was ever indented
    that way.

    Returns whatever the text held, which is not necessarily a mapping.
    :func:`plan_import` is what rejects a list or a scalar, so there is one rule about
    that and not two.
    """
    import yaml

    if len(text.encode("utf-8")) > MAX_IMPORT_BYTES:
        raise DocumentSyntaxError(
            f"this file is larger than {MAX_IMPORT_BYTES // (1024 * 1024)} MB, "
            "so it was not read. Split the migration into several documents.",
            line=None,
            column=None,
        )

    _dumper, loader = _yaml_dialect()
    try:
        return yaml.load(text, Loader=loader)
    # RecursionError is a RuntimeError, not a YAMLError: deeply nested flow
    # collections exhaust PyYAML's recursive-descent parser, and catching only
    # YAMLError would let that escape into the websocket handler.
    except (yaml.YAMLError, RecursionError) as err:
        mark = getattr(err, "problem_mark", None)
        detail = getattr(err, "problem", None) or "the file could not be read"
        # PyYAML counts from zero; a person's editor counts from one.
        # The message carries PyYAML's own complaint and stops. It used to append
        # "Check the indentation.", which is good advice for exactly one class of
        # failure and wrong for the rest: an anchor refusal read "a Home Keeper
        # document cannot use an anchor or an alias. Check the indentation." and sent
        # the reader to look at the one thing that was fine.
        raise DocumentSyntaxError(
            f"this file is not valid YAML: {detail}.",
            line=mark.line + 1 if mark is not None else None,
            column=mark.column + 1 if mark is not None else None,
        ) from err


# ── Import ───────────────────────────────────────────────────────────────────


@dataclass
class _Matcher:
    """The primary-key ladder for one section, over the records already stored.

    id, then ``external_id``, then name — first hit wins, and the steps are
    independent: a record that states an id nobody has is a *create*, not a
    fall-through to a name match that would quietly write over a different record.
    """

    stored: dict[str, dict[str, Any]]
    claimed: set[str] = field(default_factory=set)
    """Ids already taken by an earlier record in this document, so two records
    cannot both upsert onto the same stored one."""

    def match(self, record: dict[str, Any]) -> tuple[str | None, str | None]:
        """``(stored_id, matched_by)``, or ``(None, None)`` when this is new."""
        # A record already claimed by an earlier record in this document is out of
        # the running. Otherwise two rows sharing a name would both upsert onto the
        # same stored record, and the file would silently import as one — the second
        # row overwriting the first rather than becoming its own task.
        available = {
            key: obj for key, obj in self.stored.items() if key not in self.claimed
        }
        if (record_id := record.get("id")) and record_id in available:
            return record_id, "id"
        if record_id:
            return None, None
        if external_id := record.get("external_id"):
            hits = [
                key
                for key, obj in available.items()
                if obj.get("external_id") == external_id
            ]
            if len(hits) == 1:
                return hits[0], "external_id"
            if hits:
                raise resolve.AmbiguousName(external_id, hits)
        if name := record.get("name"):
            # The same exact-then-folded ladder the *_id service fields use, so
            # "Furnace filter" means the same thing in a document as in a service
            # call — including that two matches raise rather than pick one.
            found = resolve.match_by_name(available, str(name))
            if found is not None:
                return found, "name"
        return None, None


def _iso(value: Any, *, tz: Any) -> datetime:
    """Parse a document timestamp, qualifying a bare date with the caller's zone.

    ``2026-03-04`` is what a person writes and what a spreadsheet exports, so it has
    to work — and it has to land aware, because one naive datetime in the history
    poisons every later comparison in the store.
    """
    if isinstance(value, datetime):
        parsed = value
    else:
        parsed = datetime.fromisoformat(str(value))
    aware = parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=tz)
    return models.check_datetime(aware, "date")


def apply_history(
    task: dict[str, Any],
    history: list[dict[str, Any]],
    skips: list[dict[str, Any]],
    *,
    now: datetime,
) -> tuple[int, int]:
    """Fold a record's past onto *task*, a freshly built one or a stored one.

    Returns ``(completions, skips)``.

    **A stored task keeps its own past** (B04-4). An update merges the document's
    entries into the ones the task already has, by date, and the history cap then
    keeps the newest 500 of the merged log. When the stored task was done at or after
    the newest date in the document, its ``last_completed`` and ``next_due`` stay as
    they are: running a migration file again after the task was done must not move
    the task back to the date the file ends on.

    **Chronologically**, and that is not a detail. ``recurrence.apply_completion``
    stamps ``last_completed`` from whichever entry it is handed, and the history cap
    keeps the *tail* of the list — so replaying 2019 last would leave a task claiming
    it was serviced seven years ago and, past 500 entries, would keep the oldest half
    of the log instead of the newest.

    Completions replay through the live recurrence math, so a floating task's final one
    computes ``next_due`` exactly as it would have. A **fixed** task's schedule is
    restated from its anchor afterwards instead: a live completion advances it past the
    occurrence it was showing, which replayed once per entry would put an imported task
    as many occurrences into the future as it carries history. Skips are *logged* in
    place
    (``recurrence.record_skip``) without moving the due date: a skip from 2019 says an
    occurrence was passed over then, and running its schedule math against today's
    clock would invent a date nobody ever saw.

    The replay does not clear the steps of the task. A new task has them as the file has
    them, and a stored task keeps its own checks (``steps.for_import``). Each entry
    keeps the step record that the file gives it.

    No event is fired for any of this, by design. Backfilling a decade is not a
    decade of completions happening now, and firing one per entry would replay
    through notifications and to-do sync as if it were.
    """
    stored_completions = list(task.get("completions") or [])
    stored_skips = list(task.get("skips") or [])
    stored_last = task.get("last_completed")
    stored_due = task.get("next_due")
    # The replay adds each document entry at the end of the log, where the cap cuts
    # the oldest *position* and not the oldest *date*. So the stored entries are
    # merged back in by date afterwards, and the cap applies to that merged log.
    events: list[tuple[datetime, bool, dict[str, Any]]] = []
    records_reading = models.task_records_reading(task)
    for entry in history:
        when = _iso(entry["completed_at"], tz=now.tzinfo)
        metadata = models.normalize_completion_metadata(
            {k: v for k, v in entry.items() if k != "completed_at"},
            allow_reading=records_reading,
        )
        metadata.update(steps.log_record(entry))
        events.append((when, True, metadata))
    for entry in skips:
        when = _iso(entry["skipped_at"], tz=now.tzinfo)
        metadata = models.normalize_completion_metadata(
            {k: v for k, v in entry.items() if k != "skipped_at"},
            allow_reading=records_reading,
        )
        metadata.update(steps.log_record(entry))
        events.append((when, False, metadata))
    # Sort on the timestamp alone (never on the metadata dict, which is unorderable);
    # a completion and a skip at the same instant keep their relative document order.
    events.sort(key=lambda item: item[0])
    for when, is_completion, metadata in events:
        if is_completion:
            recurrence.apply_completion(task, when, now=now, metadata=metadata)
        else:
            recurrence.record_skip(task, when, metadata=metadata)
    if history and task.get("recurrence_type") == REC_FIXED:
        # A completion moves a fixed task one occurrence on — it clears the occurrence
        # the task is showing. Right for a press today, wrong for a replay: a decade of
        # imported history would walk the schedule a decade into the future, one step
        # per entry. ``EXCLUDED_TASK_KEYS`` already says ``next_due`` is derived rather
        # than carried, so restate it from the anchor once the fold is done. Guarded on
        # *history* so an import carrying none cannot snap a stored (e.g. snoozed) due
        # date back onto the grid.
        task["next_due"] = recurrence.compute_next_due(task, now=now).isoformat()
        # The replay stamped each replayed entry with a due date that no user saw.
        # Remove it, so an undo calculates the due date from the anchor again. A
        # stored entry keeps its own, because that one is a real due date.
        stored_ids = {id(entry) for entry in stored_completions}
        for entry in task.get("completions") or []:
            if id(entry) not in stored_ids:
                entry.pop(recurrence.PRIOR_DUE, None)
                entry.pop(recurrence.PRUNED_MOVES, None)
    # A task stored by an older release can have no ``skips`` key at all.
    task["completions"] = _merge_log(stored_completions, task.get("completions") or [])
    task["skips"] = _merge_log(stored_skips, task.get("skips") or [])
    replayed_last = task.get("last_completed")
    if stored_last and (
        not replayed_last
        or datetime.fromisoformat(stored_last) >= datetime.fromisoformat(replayed_last)
    ):
        task["last_completed"] = stored_last
        task["next_due"] = stored_due
    return len(history), len(skips)


def _merge_log(
    stored: list[dict[str, Any]], replayed: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """One ``ts``-keyed log from a stored one and a replayed one, oldest first.

    An entry at the same ``ts`` as a stored one replaces it, as a live completion at
    that instant does (``recurrence._record_entry``). The cap keeps the newest
    entries by date.
    """
    by_ts = {entry["ts"]: entry for entry in stored}
    by_ts.update((entry["ts"], entry) for entry in replayed)
    merged = sorted(
        by_ts.values(), key=lambda entry: datetime.fromisoformat(entry["ts"])
    )
    return merged[-MAX_COMPLETION_HISTORY:]


_PROBE_NOW = datetime(2026, 1, 1, tzinfo=None).replace(
    tzinfo=datetime.now().astimezone().tzinfo
)
"""A fixed clock for the key probes below. Never used for a stored value."""

# One minimal record per shape, so the probes below see every field that only exists
# for one of them — a floating task never grows an ``rrule``, and a virtual appliance
# never grows a ``device_id``. Derived by *building* records rather than by listing
# keys, for the same reason the export is a denylist: a list would go stale.
_TASK_PROBES: tuple[dict[str, Any], ...] = (
    {"name": "probe", "recurrence_type": "floating", "interval": 1, "unit": "days"},
    {
        "name": "probe",
        "recurrence_type": "fixed",
        "rrule": "FREQ=MONTHLY;INTERVAL=1",
        "anchor": "2026-01-15T09:00:00",
    },
    # The legacy shape of a fixed task. A document exported before schedules were
    # RRULEs carries it, and ``add_task`` still accepts it, so import must too.
    {
        "name": "probe",
        "recurrence_type": "fixed",
        "interval": 1,
        "freq": "MONTHLY",
        "anchor": "2026-01-15T09:00:00",
    },
    {"name": "probe", "recurrence_type": "one-off", "due": "2026-01-15T09:00:00"},
    {"name": "probe", "recurrence_type": "triggered"},
    {"name": "probe", "recurrence_type": "use"},
    {
        "name": "probe",
        "recurrence_type": "sensor",
        "sensor": {"entity_id": "sensor.probe", "mode": "usage", "target": 1},
    },
)

_ASSET_PROBES: tuple[dict[str, Any], ...] = (
    {"name": "probe"},
    {"name": "probe", "kind": "existing", "device_id": "probe"},
)


@lru_cache(maxsize=1)
def _known_task_keys() -> frozenset[str]:
    """Every key a task record may carry: the service's fields plus the extras.

    Probed, not enumerated, so a field added to ``models.build_task`` is recognized
    here the moment it exists — otherwise import would greet each new field with a
    "this is not a field Home Keeper reads" warning and drop it.
    """
    keys: set[str] = set()
    for probe in _TASK_PROBES:
        keys |= set(models.build_task(probe, now=_PROBE_NOW))
        keys |= set(probe)
    return frozenset(keys) | _TASK_EXTRA_KEYS


@lru_cache(maxsize=1)
def _known_asset_keys() -> frozenset[str]:
    """Every key an appliance record may carry, probed the same way."""
    keys: set[str] = set()
    for probe in _ASSET_PROBES:
        keys |= set(assets_model.build_asset(probe, now=_PROBE_NOW))
        keys |= set(probe)
    return frozenset(keys) | _ASSET_EXTRA_KEYS


def _is_uuid(value: Any) -> bool:
    """Whether *value* is a well-formed uuid we can safely reuse as a record id."""
    try:
        uuid.UUID(str(value))
    except (ValueError, AttributeError, TypeError):
        return False
    return True


def plan_import(
    document: Any,
    *,
    tasks: dict[str, dict[str, Any]],
    assets: dict[str, dict[str, Any]],
    area_ids: dict[str, str] | None = None,
    device_ids: Container[str] | None = None,
    match: str = "auto",
    now: datetime,
) -> ImportPlan:
    """Validate a document against the current store and decide every record's fate.

    Nothing is written and nothing is mutated: the whole pass runs on copies, so the
    caller can show the result as a preview and apply exactly the same plan
    afterwards. A single ``error`` problem means the store is left untouched — which
    is what makes a plain (non-dry-run) import safe to hand a generated file, and
    gives whoever generated it a clean fix-and-retry loop.
    """
    problems: list[Problem] = []
    # Reading the text is part of validating it. The panel and the service both hand
    # over whatever the user pasted, so a syntax error arrives as an ordinary problem
    # row with a line and a column, through the same report as every other problem.
    if isinstance(document, str):
        try:
            document = parse_document(document)
        except DocumentSyntaxError as err:
            return ImportPlan(problems=(err.as_problem(),))
    if not isinstance(document, dict):
        return ImportPlan(problems=(_bad("the document must be a mapping"),))

    envelope = document.get("home_keeper")
    if not isinstance(envelope, dict):
        return ImportPlan(
            problems=(
                _bad('the document needs a "home_keeper" block naming its format'),
            )
        )
    declared = envelope.get("format", TRANSFER_FORMAT)
    # ``bool`` is an ``int`` in Python, and YAML 1.1 reads a bare ``yes`` as one — so
    # ``format: yes`` arrived as ``True``, which is ``1``, and passed for format 1.
    if isinstance(declared, bool) or not isinstance(declared, int):
        # A separate message, because the advice is different. "Update Home Keeper"
        # answers a document from a later version; it answers nothing for a value that
        # is not a version at all, which is the one a hand-written file produces.
        return ImportPlan(
            problems=(
                _bad(
                    f"this document declares format {declared!r}, which is not a "
                    f"format number. Write `format: {TRANSFER_FORMAT}`."
                ),
            )
        )
    if declared > TRANSFER_FORMAT:
        return ImportPlan(
            problems=(
                _bad(
                    f"this document declares format {declared!r}, and this version of "
                    f"Home Keeper reads format {TRANSFER_FORMAT}. Update Home Keeper."
                ),
            )
        )
    if match not in ("auto", "none"):
        return ImportPlan(problems=(_bad(f"unknown match mode: {match!r}"),))

    for key in document:
        if key != "home_keeper" and key not in SECTIONS:
            problems.append(
                Problem(
                    section=key,
                    index=None,
                    path=key,
                    message=(
                        f'"{key}" is not a section this version of Home Keeper '
                        "reads, so it was left alone"
                    ),
                    severity="warning",
                )
            )

    areas = area_ids or {}
    check_area_ids = area_ids is not None
    # ``None`` means "do not check"; an empty set means "this install has no
    # devices", which must reject a stated id rather than wave it through.
    # Only ``in`` is asked of it, so the caller can answer from the registry itself
    # (child devices included) rather than build a set of every device (B04-1).
    known_devices = device_ids
    asset_matcher = _Matcher(dict(assets))
    planned: list[PlannedRecord] = []

    # Appliances first, and their planned ids are what a task's ``appliance``
    # reference resolves against — so a document can describe an appliance and the
    # tasks on it in one go, before either exists.
    doc_assets = _keyed_records(
        _section(document, "appliances", problems), "appliances", problems
    )
    asset_refs: dict[str, str] = {}
    # A reference that more than one planned appliance answers to, with the ids it
    # names. Refused where it is used, rather than resolved to the first (B04-3).
    shared_refs: dict[str, set[str]] = {}
    for index, record in enumerate(doc_assets):
        if record is None:
            continue
        entry = _plan_asset(
            record,
            index=index,
            matcher=asset_matcher,
            stored=assets,
            areas=areas,
            check_area_ids=check_area_ids,
            known_devices=known_devices,
            asset_refs=asset_refs,
            shared_refs=shared_refs,
            match=match,
            now=now,
            problems=problems,
        )
        if entry is None:
            continue
        planned.append(entry)
        # The ids as well as the readable keys (B04-2). An export names a parent, and
        # the appliance of a task, by id when it has nothing better, and a restore
        # onto an empty install finds that id only here: it is not in the store yet.
        # The stated device_id is for a file an older version wrote, which named an
        # unnamed appliance by its device.
        refs = (
            record.get("id"),
            entry.record_id,
            record.get("device_id"),
            record.get("external_id"),
            record.get("name"),
        )
        for ref in {str(ref) for ref in refs if ref}:
            owner = asset_refs.setdefault(ref, entry.record_id)
            if owner != entry.record_id:
                shared_refs.setdefault(ref, {owner}).add(entry.record_id)

    # Both post-passes need the whole section decided before they can see anything:
    # one collision and one loop each look like an ordinary record on its own.
    if clashed := _colliding_external_ids(planned, "appliances", doc_assets, problems):
        planned = [r for r in planned if r.record_id not in clashed]
        asset_refs = {k: v for k, v in asset_refs.items() if v not in clashed}

    # Only now, with every parent link in the document decided, can a loop be seen.
    if looped := _looping_parents(planned, assets, problems):
        planned = [r for r in planned if r.record_id not in looped]
        asset_refs = {k: v for k, v in asset_refs.items() if v not in looped}

    _settle_stock_sources(
        planned,
        assets,
        asset_refs=asset_refs,
        shared_refs=shared_refs,
        records=document.get("appliances") or [],
        task_amounts=reconcile.own_amounts(tasks.values()),
        problems=problems,
    )
    _settle_old_amounts(
        planned, assets, tasks, document.get("appliances") or [], problems
    )

    planned_tasks, completions, skips = _plan_task_section(
        document,
        tasks=tasks,
        areas=areas,
        check_area_ids=check_area_ids,
        known_devices=known_devices,
        asset_refs=asset_refs,
        shared_refs=shared_refs,
        stored_assets=assets,
        match=match,
        now=now,
        problems=problems,
    )
    return ImportPlan(
        records=(*planned, *planned_tasks),
        problems=tuple(problems),
        completions=completions,
        skips=skips,
        asset_refs=asset_refs,
        shared_refs=shared_refs,
    )


def _plan_task_section(
    document: dict[str, Any],
    *,
    tasks: dict[str, dict[str, Any]],
    areas: dict[str, str],
    check_area_ids: bool,
    known_devices: Container[str] | None,
    asset_refs: dict[str, str],
    shared_refs: dict[str, set[str]],
    stored_assets: dict[str, dict[str, Any]],
    match: str,
    now: datetime,
    problems: list[Problem],
) -> tuple[list[PlannedRecord], int, int]:
    """Plan the ``tasks`` section: ``(records, completions, skips)``."""
    matcher = _Matcher(dict(tasks))
    planned: list[PlannedRecord] = []
    completions = skips = 0
    doc_tasks = _keyed_records(_section(document, "tasks", problems), "tasks", problems)
    for index, record in enumerate(doc_tasks):
        if record is None:
            continue
        entry, counted = _plan_task(
            record,
            index=index,
            matcher=matcher,
            stored=tasks,
            areas=areas,
            check_area_ids=check_area_ids,
            known_devices=known_devices,
            asset_refs=asset_refs,
            shared_refs=shared_refs,
            stored_assets=stored_assets,
            match=match,
            now=now,
            problems=problems,
        )
        if entry is None:
            continue
        planned.append(entry)
        completions += counted[0]
        skips += counted[1]

    if clashed := _colliding_external_ids(planned, "tasks", doc_tasks, problems):
        planned = [r for r in planned if r.record_id not in clashed]
    return planned, completions, skips


def replan_tasks(
    document: dict[str, Any],
    plan: ImportPlan,
    *,
    tasks: dict[str, dict[str, Any]],
    assets: dict[str, dict[str, Any]],
    area_ids: dict[str, str] | None = None,
    device_ids: Container[str] | None = None,
    match: str = "auto",
    now: datetime,
) -> ImportPlan:
    """*plan* with its ``tasks`` section planned again against the store as it is now.

    The applier writes the appliances and provisions their devices before it writes
    the tasks, and each of those steps waits for a save. A task that changed in that
    time (a completion, a snooze, a sensor that armed it) was written back as it was
    when the plan was made, and a task deleted in that time came back (X03-6). The
    applier calls this just before it writes the tasks, so each task merges into the
    stored task as it is at that moment.

    The appliance references resolve as they did in *plan*, so a task still attaches
    to an appliance the same document created. A task created again keeps the id that
    *plan* gave it, so the report matches what was written.
    """
    problems: list[Problem] = []
    planned_tasks, completions, skips = _plan_task_section(
        document,
        tasks=tasks,
        areas=area_ids or {},
        check_area_ids=area_ids is not None,
        known_devices=device_ids,
        asset_refs=plan.asset_refs,
        shared_refs=plan.shared_refs,
        stored_assets=assets,
        match=match,
        now=now,
        problems=problems,
    )
    first = {r.index: r for r in plan.for_section("tasks")}
    kept: list[PlannedRecord] = []
    for record in planned_tasks:
        before = first.get(record.index)
        if (
            record.action == "create"
            and before is not None
            and before.action == "create"
        ):
            payload = {**record.payload, "id": before.record_id}
            record = replace(record, record_id=before.record_id, payload=payload)
        kept.append(record)
    return ImportPlan(
        records=(*plan.for_section("appliances"), *kept),
        problems=(*(p for p in plan.problems if p.section != "tasks"), *problems),
        completions=completions,
        skips=skips,
        asset_refs=plan.asset_refs,
        shared_refs=plan.shared_refs,
    )


def _colliding_external_ids(
    planned: list[PlannedRecord],
    section: str,
    raw: list[dict[str, Any] | None],
    problems: list[Problem],
) -> set[str]:
    """Record ids to drop because two records in one document claim one key.

    ``external_id`` is the author's own primary key, and the reason a migration script
    can be run twice: step 2 of the ladder matches on it so the second run *updates*.
    That promise only holds while the key is unique, and nothing else enforces it —
    :attr:`_Matcher.claimed` stops two records upserting onto the same *stored* record,
    but two records that are both new, or one update beside one create, each looked
    harmless alone and wrote two records carrying one key.

    The cost landed on the *next* run rather than this one, which is what made it worth
    catching here: with two stored records answering to the key, every later import of
    that document failed with "matches several tasks" and could not be repaired by
    re-running it. So a collision is an error, not a warning — the document is asking
    for one record twice, and the document is what has to say which.

    Checked against the plan rather than the text, so it sees the key a record arrives
    with *and* the key it inherits from the stored record it matched.

    **Only when the key is what a later run would have to match on.** A shared key is
    harmless while every record in the group also states its own ``id``, because the
    ladder tries the id first and never reaches step 2. That is not a corner case: an
    export writes an ``id`` on every record, and a store is free to hold two tasks
    with one ``external_id`` already (nothing upstream makes it unique). Refusing the
    group outright made an export of such a store impossible to import again, which
    broke restoring a backup — the one job this format exists for. A property test
    caught it, having generated exactly that store.

    So the rule is the damage rather than the shape: refuse when at least one record
    in the group would fall through to the key, and leave the rest alone.
    """
    by_key: dict[str, list[PlannedRecord]] = {}
    for record in planned:
        if record.section == section and record.external_id:
            by_key.setdefault(record.external_id, []).append(record)
    dropped: set[str] = set()
    for key, group in by_key.items():
        if len(group) < 2:
            continue
        # A stated uuid is what `_claim_id` keeps, so it is also what a re-run matches
        # on. Anything else (absent, or not a uuid) is replaced by a fresh id the
        # document does not carry, leaving `external_id` as the only way back.
        if all(_is_uuid((raw[r.index] or {}).get("id")) for r in group):
            continue
        where = ", ".join(f"{section}[{r.index}]" for r in group)
        for record in group:
            problems.append(
                Problem(
                    section=section,
                    index=record.index,
                    path=f"{section}[{record.index}].external_id",
                    message=(
                        f'"{key}" is the external_id of {len(group)} records in this '
                        f"document ({where}). An external_id names one record, so "
                        "give each of these one of its own."
                    ),
                )
            )
            dropped.add(record.record_id)
    return dropped


def _bad(message: str) -> Problem:
    """A problem with the document as a whole, rather than with one record."""
    return Problem(
        section="home_keeper", index=None, path="home_keeper", message=message
    )


def _section(
    document: dict[str, Any], name: str, problems: list[Problem]
) -> list[dict[str, Any]]:
    """One section's records, or an empty list with a problem logged."""
    raw = document.get(name)
    if raw is None:
        return []
    if not isinstance(raw, list):
        problems.append(Problem(name, None, name, f'"{name}" must be a list'))
        return []
    if len(raw) > MAX_IMPORT_RECORDS:
        problems.append(
            Problem(
                name,
                None,
                name,
                f'"{name}" has {len(raw)} records; at most {MAX_IMPORT_RECORDS} can '
                "be imported at once. Split the document.",
            )
        )
        return []
    records: list[dict[str, Any]] = []
    for index, record in enumerate(raw):
        if not isinstance(record, dict):
            problems.append(
                Problem(
                    name, index, f"{name}[{index}]", "each record must be a mapping"
                )
            )
            continue
        records.append(record)
    return records


# The record keys that the import uses as dictionary keys and set members.
_KEY_FIELDS = ("id", "external_id", "device_id")


def _keyed_records(
    records: list[dict[str, Any]], section: str, problems: list[Problem]
) -> list[dict[str, Any] | None]:
    """*records*, with ``None`` in place of each record whose keys are unusable.

    A key field that holds a list or a mapping cannot be looked up, and the planner
    raised ``TypeError`` on it (B04-10). It is reported here at its path instead.

    Two records that state one ``id`` are both reported (B04-5). The second could not
    take the id, so it got a new one, and each new run of the file added one more
    copy of it.
    """
    out: list[dict[str, Any] | None] = []
    by_id: dict[str, list[int]] = {}
    for index, record in enumerate(records):
        bad = [key for key in _KEY_FIELDS if isinstance(record.get(key), (dict, list))]
        for key in bad:
            problems.append(
                Problem(
                    section,
                    index,
                    f"{section}[{index}].{key}",
                    f'"{key}" must be text, not a list or a mapping',
                )
            )
        out.append(None if bad else record)
        if not bad and record.get("id"):
            by_id.setdefault(str(record["id"]), []).append(index)
    for record_id, indexes in by_id.items():
        if len(indexes) < 2:
            continue
        where = ", ".join(f"{section}[{index}]" for index in indexes)
        for index in indexes:
            problems.append(
                Problem(
                    section,
                    index,
                    f"{section}[{index}].id",
                    f'"{record_id}" is the id of {len(indexes)} records in this '
                    f"document ({where}). An id names one record, so remove the id "
                    "from the copies.",
                )
            )
    return out


def _warn_unknown(
    record: dict[str, Any],
    known: frozenset[str],
    *,
    section: str,
    index: int,
    problems: list[Problem],
) -> None:
    """Report — but do not reject — keys this version does not recognize."""
    for key in sorted(set(record) - known):
        problems.append(
            Problem(
                section=section,
                index=index,
                path=f"{section}[{index}].{key}",
                message=(
                    f'"{key}" is not a field this version of Home Keeper reads, so '
                    "it was ignored"
                ),
                severity="warning",
            )
        )


def _resolve_area(
    record: dict[str, Any],
    areas: dict[str, str],
    *,
    section: str,
    index: int,
    problems: list[Problem],
    check_ids: bool = True,
    path: str | None = None,
) -> str | None:
    """The record's area id: a stated ``area_id`` first, then ``area`` by name.

    A stated ``area_id`` is kept only when the area is on this install (B04-6). Area
    ids differ between installs when an area was renamed, so on another install the
    ``area`` name is what finds the area. ``check_ids=False`` keeps every stated id,
    for a caller that has no area registry to check against. *path* names a record
    inside the record, such as a part.

    A name that matches no area on this install is kept verbatim, because the panel
    falls back to showing an unknown area id as its own text and the author's word for
    the room is better text than nothing. But it is *named*, the way an unresolvable
    ``device_id`` is: the record reads as filed under that area in the panel while Home
    Assistant has no such area, so nothing scoped to areas outside Home Keeper — an
    automation, a dashboard filter — will ever see it. Saying so is the difference
    between a migration the reader can finish and one that looks complete.
    """
    where = path or f"{section}[{index}]"
    stated = record.get("area_id")
    if stated and (check_ids is False or str(stated) in areas.values()):
        return str(stated)
    key = record.get("area")
    if not key:
        if stated:
            # An area id that is not on this install, and no name to find the
            # area by (B04-6).
            problems.append(
                Problem(
                    section=section,
                    index=index,
                    path=f"{where}.area_id",
                    message=(
                        f'no area with the id "{stated}" exists here, so the record '
                        "keeps the id as written. Set the area again to attach it."
                    ),
                    severity="warning",
                )
            )
            return str(stated)
        return None
    key = str(key)
    if key in areas.values():
        return key
    for name, area_id in areas.items():
        if name.strip().casefold() == key.strip().casefold():
            return area_id
    problems.append(
        Problem(
            section=section,
            index=index,
            path=f"{where}.area",
            message=(
                f'no area called "{key}" exists here, so the record keeps the name as '
                "written. Create the area and set it again to attach it."
            ),
            severity="warning",
        )
    )
    return key


def _claim_id(record: dict[str, Any], taken: set[str]) -> str:
    """The id a new record takes: its own when it is a free uuid, else a fresh one.

    Keeping the stated id is what makes a restore onto an empty install a true
    restore — entity unique_ids are anchored to the task id, so a remap would hand
    every task new entities and orphan every automation pointing at the old ones.
    """
    stated = record.get("id")
    if _is_uuid(stated) and str(stated) not in taken:
        return str(stated)
    return str(uuid.uuid4())


def _with_part_area(
    part: Any,
    areas: dict[str, str],
    index: int,
    position: int,
    problems: list[Problem],
    check_ids: bool,
) -> Any:
    """*part* with its area name resolved to an id (see :func:`_resolve_area`)."""
    if not isinstance(part, dict):
        return part  # the validation of the part refuses it
    resolved = {key: value for key, value in part.items() if key != "area"}
    area_id = _resolve_area(
        part,
        areas,
        section="appliances",
        index=index,
        problems=problems,
        check_ids=check_ids,
        path=f"appliances[{index}].parts[{position}]",
    )
    if area_id is not None:
        resolved["area_id"] = area_id
    return resolved


def _drop_counts_of_shared_stock(
    payload: dict[str, Any],
    stored: dict[str, Any],
    index: int,
    problems: list[Problem],
) -> None:
    """Keep the shared stock of a part when the file says nothing about it.

    A file from before ``stock_source`` can state a count for a part that uses the
    stock of another part now. The link stays, as each field that the file leaves out,
    so the count has no place to go. Its amount for 1 completion is in the unit of that
    count, so the stored amount stays too. The warning names both. In a file with no
    count and no unit, the amount is in the unit of the shared stock.
    """
    shared = {p["id"]: p for p in stored.get("parts") or [] if p.get("stock_source")}
    parts = payload.get("parts")
    for position, part in enumerate(parts if isinstance(parts, list) else []):
        if not isinstance(part, dict) or "stock_source" in part:
            continue
        old = shared.get(str(part.get("id")))
        if old is None:
            continue
        stock, unit = part.pop("stock", None), part.pop("stock_unit", None)
        if stock is None and not unit:
            continue
        kept = old.get("consume_quantity")
        amount = part.get("consume_quantity")
        part["consume_quantity"] = kept
        if stock is not None or amount not in (None, kept):
            problems.append(
                Problem(
                    "appliances",
                    index,
                    f"appliances[{index}].parts[{position}].stock",
                    "this part uses the stock of another part, so its own count and "
                    "its consume_quantity in the file are not used.",
                    severity="warning",
                )
            )


def _plan_asset(
    record: dict[str, Any],
    *,
    index: int,
    matcher: _Matcher,
    stored: dict[str, dict[str, Any]],
    areas: dict[str, str],
    check_area_ids: bool = True,
    known_devices: Container[str] | None = None,
    asset_refs: dict[str, str],
    shared_refs: dict[str, set[str]],
    match: str,
    now: datetime,
    problems: list[Problem],
) -> PlannedRecord | None:
    """Decide one appliance record, or log why it cannot be applied."""
    _warn_unknown(
        record,
        _known_asset_keys(),
        section="appliances",
        index=index,
        problems=problems,
    )
    if not is_portable_asset(record):
        problems.append(
            Problem(
                "appliances",
                index,
                f"appliances[{index}]"
                + (".managed_by" if record.get("managed_by") else ".source"),
                "this appliance names an integration as its owner, so that "
                "integration creates it rather than an import.",
            )
        )
        return None
    payload = {k: v for k, v in record.items() if k not in ("area", "archived", "id")}
    if (
        area_id := _resolve_area(
            record,
            areas,
            section="appliances",
            index=index,
            problems=problems,
            check_ids=check_area_ids,
        )
    ) is not None:
        payload["area_id"] = area_id
    if isinstance(parts := payload.get("parts"), list):
        # A part names its area as an appliance does.
        payload["parts"] = [
            _with_part_area(part, areas, index, position, problems, check_area_ids)
            for position, part in enumerate(parts)
        ]
    # A subdevice names its parent the same readable way a task names its appliance,
    # and against the same two places: this document first, then the store. Without
    # this a document describing a nested appliance tree would carry the *author's*
    # parent key straight through as an id, and `_clean_relationship_links` would
    # quietly null it on the next load — losing the tree with nothing said.
    if parent := payload.get("parent_asset_id"):
        try:
            resolved = _parent_id(str(parent), asset_refs, shared_refs, stored)
        except resolve.AmbiguousName as err:
            problems.append(
                _shared_ref_problem(
                    err, "appliances", index, f"appliances[{index}].parent_asset_id"
                )
            )
            return None
        if resolved is None:
            problems.append(
                Problem(
                    "appliances",
                    index,
                    f"appliances[{index}].parent_asset_id",
                    f'no appliance called "{parent}" is in this document or in Home '
                    "Keeper, so this one has nothing to sit under. List the parent "
                    "before its children.",
                )
            )
            return None
        payload["parent_asset_id"] = resolved

    try:
        matched, matched_by = (None, None) if match == "none" else matcher.match(record)
    except resolve.AmbiguousName as err:
        problems.append(
            Problem(
                "appliances",
                index,
                f"appliances[{index}]",
                f'"{err.key}" matches several appliances ({", ".join(err.ids)}). '
                "Give the record an id, or a name that is not shared.",
            )
        )
        return None

    try:
        if matched is not None:
            matcher.claimed.add(matched)
            _drop_counts_of_shared_stock(payload, stored[matched], index, problems)
            merged = assets_model.merge_update(stored[matched], payload, now=now)
            # An explicit ``archived`` applies to an update too (B04-11). A record
            # that leaves it out keeps the stored value.
            if "archived" in record:
                if not record["archived"]:
                    merged["archived_at"] = None
                elif not merged.get("archived_at"):
                    merged["archived_at"] = now.isoformat()
            _check_existing_device(merged, known_devices, index, problems)
            return PlannedRecord(
                "appliances",
                index,
                matched,
                str(merged.get("external_id") or ""),
                str(merged.get("name") or ""),
                "update",
                matched_by,
                # The *merged record*, never the updates that made it. The applier
                # writes a payload into the store as-is, so handing it a bare updates
                # mapping would replace a whole appliance with a fragment that has no
                # id — and the next device reconcile would trip over it.
                merged,
            )
        built = assets_model.build_asset(payload, now=now)
    except assets_model.AssetValidationError as err:
        problems.append(Problem("appliances", index, f"appliances[{index}]", str(err)))
        return None

    built["id"] = _claim_id(record, set(stored) | matcher.claimed)
    if built["kind"] == assets_model.ASSET_KIND_VIRTUAL:
        # The identifier is derived from the id, which we may have just replaced.
        built["identifiers"] = [list(assets_model.asset_device_identifier(built["id"]))]
    if record.get("archived"):
        built["archived_at"] = now.isoformat()
    _check_existing_device(built, known_devices, index, problems)
    matcher.claimed.add(built["id"])
    return PlannedRecord(
        "appliances",
        index,
        built["id"],
        str(built.get("external_id") or ""),
        str(built.get("name") or ""),
        "create",
        None,
        built,
    )


def _check_existing_device(
    asset: dict[str, Any],
    known_devices: Container[str] | None,
    index: int,
    problems: list[Problem],
) -> None:
    """Warn when an appliance of kind ``existing`` names a device not on this install.

    The appliance and the tasks on it keep the id, and Home Assistant has no device
    with it (B04-7). Device ids differ between installs, so a move to a new install
    needs each such appliance pointed at its device again.
    """
    device_id = asset.get("device_id")
    if (
        known_devices is None
        or asset.get("kind") != ASSET_KIND_EXISTING
        or not device_id
        or device_id in known_devices
    ):
        return
    problems.append(
        Problem(
            "appliances",
            index,
            f"appliances[{index}].device_id",
            f'no device "{device_id}" exists here, so this appliance and its tasks '
            "point at a device that is not on this install. Open the appliance and "
            "select its device.",
            severity="warning",
        )
    )


def _plan_task(
    record: dict[str, Any],
    *,
    index: int,
    matcher: _Matcher,
    stored: dict[str, dict[str, Any]],
    areas: dict[str, str],
    check_area_ids: bool = True,
    known_devices: Container[str] | None,
    asset_refs: dict[str, str],
    shared_refs: dict[str, set[str]],
    stored_assets: dict[str, dict[str, Any]],
    match: str,
    now: datetime,
    problems: list[Problem],
) -> tuple[PlannedRecord | None, tuple[int, int]]:
    """Decide one task record, or log why it cannot be applied."""
    path = f"tasks[{index}]"
    _warn_unknown(
        record, _known_task_keys(), section="tasks", index=index, problems=problems
    )

    reserved = (
        _RECONCILER_SOURCES & set(record["source"])
        if isinstance(record.get("source"), dict)
        else set()
    )
    if reserved:
        # Consumable links (#493) are the user's own and nothing rebuilds them.
        message = (
            "this task carries consumable links (source.parts), and import does not "
            "take them. Remove the parts key from the file, import the task, and "
            "link the parts again."
            if reserved == {TASK_SOURCE_PARTS}
            else "this task claims a source Home Keeper's own reconcilers own. Import "
            "the appliance and its parts instead; the task is rebuilt from them."
        )
        problems.append(Problem("tasks", index, f"{path}.source", message))
        return None, (0, 0)
    if record.get("managed_by"):
        problems.append(
            Problem(
                "tasks",
                index,
                f"{path}.managed_by",
                "this task declares another integration as its owner, so that "
                "integration creates it rather than an import.",
            )
        )
        return None, (0, 0)

    payload = {
        k: v
        for k, v in record.items()
        if k not in ("area", "appliance", "history", "skips", "id")
    }
    if (
        area_id := _resolve_area(
            record,
            areas,
            section="tasks",
            index=index,
            problems=problems,
            check_ids=check_area_ids,
        )
    ) is not None:
        payload["area_id"] = area_id
    # A task attaches to an *appliance*, but stores the appliance's device id — which
    # is this install's id and means nothing on another one. So a stated device_id is
    # kept only when it is real here (that is what makes a same-install re-import
    # exact), and otherwise the readable ``appliance`` reference decides.
    stated_device = payload.get("device_id")
    device_known = stated_device and (
        known_devices is None or stated_device in known_devices
    )
    if stated_device and not device_known:
        payload.pop("device_id")
    if not payload.get("device_id") and (appliance := record.get("appliance")):
        try:
            device_id = _appliance_device(
                str(appliance), asset_refs, shared_refs, stored_assets
            )
        except resolve.AmbiguousName as err:
            problems.append(
                _shared_ref_problem(err, "tasks", index, f"{path}.appliance")
            )
            return None, (0, 0)
        if device_id is None:
            problems.append(
                Problem(
                    "tasks",
                    index,
                    f"{path}.appliance",
                    f'no appliance called "{appliance}" is in this document or in '
                    "Home Keeper, so the task has nothing to attach to.",
                )
            )
            return None, (0, 0)
        payload["device_id"] = device_id
    elif stated_device and not device_known:
        # No appliance to fall back on: import the task standalone rather than
        # pointing it at a device that is not here, and say so.
        problems.append(
            Problem(
                "tasks",
                index,
                f"{path}.device_id",
                f'no device "{stated_device}" exists here, so the task was imported '
                "without an appliance. Name the appliance instead.",
                severity="warning",
            )
        )

    history = _entries(
        record,
        "history",
        "completed_at",
        "tasks",
        index,
        problems,
        allowed=COMPLETION_ENTRY_FIELDS,
    )
    skip_entries = _entries(
        record,
        "skips",
        "skipped_at",
        "tasks",
        index,
        problems,
        allowed=SKIP_ENTRY_FIELDS,
    )

    try:
        matched, matched_by = (None, None) if match == "none" else matcher.match(record)
    except resolve.AmbiguousName as err:
        problems.append(
            Problem(
                "tasks",
                index,
                path,
                f'"{err.key}" matches several tasks ({", ".join(err.ids)}). Give the '
                "record an id, or a name that is not shared.",
            )
        )
        return None, (0, 0)

    try:
        if matched is not None:
            matcher.claimed.add(matched)
            if "steps" in payload:
                sent = steps.for_import(payload["steps"], stored[matched])
                payload = {**payload, "steps": sent}
            merged = models.merge_update(stored[matched], payload, now=now)
            counted = apply_history(merged, history, skip_entries, now=now)
            return (
                PlannedRecord(
                    "tasks",
                    index,
                    matched,
                    str(merged.get("external_id") or ""),
                    str(merged.get("name") or ""),
                    "update",
                    matched_by,
                    merged,
                ),
                counted,
            )
        built = models.build_task(payload, now=now)
        counted = apply_history(built, history, skip_entries, now=now)
    except (models.TaskValidationError, ValueError, OverflowError) as err:
        problems.append(Problem("tasks", index, path, str(err)))
        return None, (0, 0)

    built["id"] = _claim_id(record, set(stored) | matcher.claimed)
    matcher.claimed.add(built["id"])
    return (
        PlannedRecord(
            "tasks",
            index,
            built["id"],
            str(built.get("external_id") or ""),
            str(built.get("name") or ""),
            "create",
            None,
            built,
        ),
        counted,
    )


def _parent_id(
    key: str,
    asset_refs: dict[str, str],
    shared_refs: dict[str, set[str]],
    stored_assets: dict[str, dict[str, Any]],
) -> str | None:
    """The asset id a ``parent_asset_id`` reference names, document before store.

    Unlike a task's ``appliance`` this resolves to the *asset* id rather than a
    device id, so a parent planned earlier in the same document needs no placeholder
    — its id is already decided by the time its children are read. Which is also why
    a parent has to be listed before its children: ``asset_refs`` only holds what has
    been planned so far.

    Raises ``resolve.AmbiguousName`` when *key* names more than one appliance, in the
    document or in the store.
    """
    if ids := shared_refs.get(key):
        raise resolve.AmbiguousName(key, ids)
    if asset_id := asset_refs.get(key):
        return asset_id
    for asset_id, asset in stored_assets.items():
        if key in (asset_id, asset.get("external_id")):
            return asset_id
    return resolve.match_by_name(stored_assets, key)


def _refuse_or_drop_faulty_link(
    fault: str,
    record: PlannedRecord,
    position: int,
    part: dict[str, Any],
    stored: dict[str, dict[str, Any]],
) -> Problem:
    """Handle a planned link that ``assets.stock_source_fault`` refuses.

    The link has cleared the stock that the part has here. So the link is an error when
    the stored part has a count, a link or a place, and the import writes nothing. Any
    other part has nothing to lose: its link is dropped with a warning.
    """
    asset = stored.get(record.record_id) or {}
    old = assets_model.find_part(asset, part["id"]) or {}
    # A count of 0 is a count, so it is not "empty" here.
    kept = [old.get(key) for key in assets_model.STOCK_HOME_KEYS]
    loses = any(value not in (None, "") and value is not False for value in kept)
    part["stock_source"] = None
    return Problem(
        "appliances",
        record.index,
        f"appliances[{record.index}].parts[{position}].stock_source",
        f"{fault.rstrip('.')}, so this part "
        + (
            "would lose the stock that it has here. Correct stock_source, or remove "
            "this appliance from the file."
            if loses
            else "has no stock. Select the stock again."
        ),
        severity="error" if loses else "warning",
    )


def _shared_amount_fault(
    after: dict[str, dict[str, Any]],
    stored: dict[str, dict[str, Any]],
    record: PlannedRecord,
    part: dict[str, Any],
    raw: list[dict[str, Any]],
    task_names: list[str],
) -> str | None:
    """``assets.shared_amount_fault`` for a planned *part*, which is *raw* in the file.

    An amount in a file is in the unit that the file states, or in the unit of the stock
    that it links to, as in an export. So an amount that is equal to the stored one is
    no sign of an old unit.
    """
    link = part["stock_source"]
    asset = stored.get(record.record_id) or {}
    old = assets_model.find_part(asset, part["id"])
    was = None
    if old is not None and old.get("stock_source") != link:
        held = assets_model.stock_owner(stored, asset, old)[1]
        was = assets_model.part_stock_unit(held)
    linked = raw[0] if raw and "stock_source" in raw[0] else {}
    return assets_model.shared_amount_fault(
        assets_model.stock_owner(after, {}, part)[1],
        {**linked, "name": part["name"]},
        unit_before=was,
        tasks=task_names,
    )


def _settle_stock_sources(
    planned_assets: list[PlannedRecord],
    stored: dict[str, dict[str, Any]],
    *,
    asset_refs: dict[str, str],
    shared_refs: dict[str, set[str]],
    records: list[dict[str, Any]],
    task_amounts: dict[tuple[str, str], list[str]],
    problems: list[Problem],
) -> None:
    """Point each planned ``stock_source`` at a part that is there after the import.

    It runs when each appliance has its id, because a part can use the stock of an
    appliance further down in the document. A link that cannot work is an error
    or a warning (:func:`_refuse_or_drop_faulty_link`). To remove a
    part whose stock another part still uses is an error, as in each other edit.
    """
    after = {**stored, **{r.record_id: r.payload for r in planned_assets}}
    links = [
        (record, position, part)
        for record in planned_assets
        for position, part in enumerate(record.payload["parts"])
        if part["stock_source"]
    ]
    for _record, _position, part in links:
        source = part["stock_source"]
        try:
            asset_id = _parent_id(source["asset_id"], asset_refs, shared_refs, stored)
            part_id = resolve.resolve_part_id(
                after.get(asset_id or ""), source["part_id"]
            )
        except resolve.ResolveError:
            continue  # the check below reports the link as it was written
        part["stock_source"] = {"asset_id": asset_id, "part_id": part_id}
    for record, position, part in links:
        if fault := assets_model.stock_source_fault(after, record.payload, part):
            problems.append(
                _refuse_or_drop_faulty_link(fault, record, position, part, stored)
            )
            continue
        raw = (records[record.index].get("parts") or [])[position:][:1]
        names = task_amounts.get((record.record_id, part["id"]), [])
        if fault := _shared_amount_fault(after, stored, record, part, raw, names):
            problems.append(
                Problem(
                    "appliances",
                    record.index,
                    f"appliances[{record.index}].parts[{position}].consume_quantity",
                    f"{fault}.",
                )
            )
    for record in planned_assets:
        kept = {part["id"] for part in record.payload["parts"]}
        before = stored.get(record.record_id) or {}
        gone = [p for p in before.get("parts") or [] if p["id"] not in kept]
        try:
            assets_model.refuse_used_stock(after, record.payload, gone)
        except assets_model.AssetValidationError as err:
            path = f"appliances[{record.index}].parts"
            message = f"{err} To keep a part, state its id in the file."
            problems.append(Problem("appliances", record.index, path, message))


def _settle_old_amounts(
    planned_assets: list[PlannedRecord],
    stored: dict[str, dict[str, Any]],
    tasks: dict[str, dict[str, Any]],
    records: list[dict[str, Any]],
    problems: list[Problem],
) -> None:
    """Remove each amount in an old unit from the plan, with a warning for each.

    An amount in the file is in the unit of the file, so it stays. The store removes the
    amounts of the records that the file does not have, and those of the tasks.
    """
    after = {**stored, **{r.record_id: r.payload for r in planned_assets}}
    index = {r.record_id: r.index for r in planned_assets}
    given = set()
    for record in planned_assets:
        raw = records[record.index].get("parts") or []
        for part, sent in zip(record.payload["parts"], raw, strict=False):
            # `_drop_counts_of_shared_stock` can keep the stored amount instead.
            try:
                amount = sent.get("consume_quantity")
                stated = assets_model.normalize_link_quantity(amount)
            except assets_model.AssetValidationError:
                continue
            if stated == part.get("consume_quantity"):
                given.add((record.record_id, part["id"]))
    moved = assets_model.parts_with_new_unit(stored, after)
    lost: list[tuple[int | None, str]] = []
    for asset_id, asset in assets_model.drop_old_amounts(
        stored, after, moved, given
    ).items():
        old = after[asset_id]["parts"]
        for part, left in zip(old, asset["parts"], strict=True):
            if part != left:
                lost.append((index.get(asset_id), f"{part['name']} ({asset['name']})"))
        if asset_id in index:
            after[asset_id]["parts"] = asset["parts"]
    for task in reconcile.drop_old_amounts(tasks, moved).values():
        lost.append((None, f"the task {task['name']}"))
    for at, name in lost:
        problems.append(
            Problem(
                "appliances",
                at,
                "appliances" if at is None else f"appliances[{at}].parts",
                f"the unit of a stock changes, so the amount for each completion is "
                f"removed from {name}. Enter a new amount.",
                severity="warning",
            )
        )


def _looping_parents(
    planned_assets: list[PlannedRecord],
    stored: dict[str, dict[str, Any]],
    problems: list[Problem],
) -> set[str]:
    """The ids whose ``parent_asset_id`` closes a loop once the document is applied.

    Every other write path refuses a loop through ``store._validate_parent``, and
    ``devices`` walks the parent chain to provision parents before their children.
    An import writes built records straight into the store, so without this it is the
    one path that can break that invariant — and the damage outlives the import:
    ``_clean_relationship_links`` only nulls a parent that does not *exist*, so a loop
    between two real appliances is kept, and every later reconcile logs a cyclic-chain
    error against a tree the user cannot see is broken.

    The check has to run against the *projected* graph rather than the stored one,
    because a single document can re-parent both halves of a loop in the same run:
    taken one at a time, each edge looks harmless, and only the pair is wrong. Both
    ends are reported, because either one can be changed to open the loop.

    The store's own definition of a loop is reused rather than restated, so the two
    can never come to disagree about what one is.
    """
    projected: dict[str, dict[str, Any]] = {
        asset_id: {"parent_asset_id": asset.get("parent_asset_id")}
        for asset_id, asset in stored.items()
    }
    for record in planned_assets:
        projected[record.record_id] = {
            "parent_asset_id": record.payload.get("parent_asset_id")
        }
    looped: set[str] = set()
    for record in planned_assets:
        parent = record.payload.get("parent_asset_id")
        if not parent or not assets_model.would_create_cycle(
            projected, record.record_id, str(parent)
        ):
            continue
        looped.add(record.record_id)
        problems.append(
            Problem(
                "appliances",
                record.index,
                f"appliances[{record.index}].parent_asset_id",
                f'"{record.name}" would sit under itself through this parent link, '
                "and an appliance cannot be its own parent. Point one appliance in "
                "the loop at a different parent.",
            )
        )
    return looped


def _appliance_device(
    key: str,
    asset_refs: dict[str, str],
    shared_refs: dict[str, set[str]],
    stored_assets: dict[str, dict[str, Any]],
) -> str | None:
    """The device id a task's ``appliance`` reference points at.

    The document wins over the store, so a file describing an appliance and its tasks
    together attaches them to each other rather than to a same-named appliance that
    happens to already exist. A planned virtual appliance has no device id yet — the
    applier provisions it and fills this in — so returning its *asset* id would be
    wrong; the applier resolves the placeholder instead.

    Raises ``resolve.AmbiguousName`` when *key* names more than one appliance, in the
    document or in the store.
    """
    if ids := shared_refs.get(key):
        raise resolve.AmbiguousName(key, ids)
    if asset_id := asset_refs.get(key):
        return _PLANNED_ASSET_PREFIX + asset_id
    for asset_id, asset in stored_assets.items():
        if key in (asset_id, asset.get("external_id")) and asset.get("device_id"):
            return str(asset["device_id"])
    found = resolve.match_by_name(stored_assets, key)
    if found is not None and stored_assets[found].get("device_id"):
        return str(stored_assets[found]["device_id"])
    return None


def _shared_ref_problem(
    err: resolve.AmbiguousName, section: str, index: int, path: str
) -> Problem:
    """The error for a reference that more than one appliance answers to (B04-3)."""
    return Problem(
        section,
        index,
        path,
        f'"{err.key}" names several appliances ({", ".join(err.ids)}), so Home '
        "Keeper cannot tell which one this means. Use the appliance's id or its "
        "external_id.",
    )


_PLANNED_ASSET_PREFIX = "hk-planned-asset:"
"""Marks a ``device_id`` that is really "the device of the appliance this document is
about to create". The applier swaps it for the real one after provisioning, which is
the only moment a virtual appliance's device id exists."""


def planned_asset_id(device_id: Any) -> str | None:
    """The asset id behind a placeholder ``device_id``, or ``None`` if it is real."""
    if isinstance(device_id, str) and device_id.startswith(_PLANNED_ASSET_PREFIX):
        return device_id[len(_PLANNED_ASSET_PREFIX) :]
    return None


def _entries(
    record: dict[str, Any],
    key: str,
    when_key: str,
    section: str,
    index: int,
    problems: list[Problem],
    *,
    allowed: list[str],
) -> list[dict[str, Any]]:
    """A record's history/skip list, with malformed entries reported and dropped.

    An entry's unrecognized keys are *named*, the same way a record's are. They are
    still dropped — ``models.normalize_completion_metadata`` keeps only the fields it
    knows — but silence here was the one place the document broke its own promise that
    "a field nobody read is data that did not arrive, and it is named". A migration
    writing ``notes`` for ``note``, or ``price`` for ``cost``, lost a whole column of
    a spreadsheet with nothing said, on the one import that was meant to carry it.
    """
    raw = record.get(key)
    if raw is None:
        return []
    if not isinstance(raw, list):
        problems.append(
            Problem(
                section, index, f"{section}[{index}].{key}", f'"{key}" must be a list'
            )
        )
        return []
    out: list[dict[str, Any]] = []
    for position, entry in enumerate(raw):
        path = f"{section}[{index}].{key}[{position}]"
        if not isinstance(entry, dict) or entry.get(when_key) in (None, ""):
            problems.append(
                Problem(section, index, path, f'each entry needs a "{when_key}" date')
            )
            continue
        try:
            when = datetime.fromisoformat(str(entry[when_key]))
        except ValueError:
            problems.append(
                Problem(
                    section,
                    index,
                    f"{path}.{when_key}",
                    f'"{entry[when_key]}" is not a date. Use 2026-03-04, or a full '
                    "timestamp.",
                )
            )
            continue
        # A bare date gets the caller's zone later. UTC is near enough for the window.
        if not recurrence.in_window(
            when if when.tzinfo is not None else when.replace(tzinfo=UTC)
        ):
            problems.append(
                Problem(
                    section,
                    index,
                    f"{path}.{when_key}",
                    f'"{entry[when_key]}" must be between '
                    f"{recurrence.DATETIME_MIN.year} and "
                    f"{recurrence.DATETIME_MAX.year} UTC.",
                )
            )
            continue
        known = {when_key, *steps.LOG_KEYS, *allowed}
        for unknown in sorted(set(entry) - known):
            problems.append(
                Problem(
                    section=section,
                    index=index,
                    path=f"{path}.{unknown}",
                    message=(
                        f'"{unknown}" is not a field this version of Home Keeper '
                        "reads, so it was ignored"
                    ),
                    severity="warning",
                )
            )
        out.append(entry)
    return out


# ── Companion and bundle sections ────────────────────────────────────────────
#
# A document can hold more than the 2 Home Keeper sections. A companion that
# registers the ``import_export`` capability owns a top-level section with the key of
# its domain (docs/INTEGRATING.md §11). The settings sections and the ``files`` section
# are Home Keeper's own, and ``transfer_bundle.py`` reads them. The functions below
# only sort the keys and merge the reports. They call no service.

SETTINGS_SECTIONS: tuple[str, ...] = ("profiles", "notifications", "options")
"""The sections of the settings. A bundle writes them, and an import reads them only
when the caller sets ``include_settings``."""

FILES_SECTION = "files"
"""The list of the uploaded files in a bundle. Only a bundle import reads it."""

SETTINGS_INCLUDE = "settings"
"""The ``include`` name that selects the 3 :data:`SETTINGS_SECTIONS`."""

RESERVED_SECTIONS: tuple[str, ...] = (
    "home_keeper",
    *SECTIONS,
    *SETTINGS_SECTIONS,
    FILES_SECTION,
)
"""The top-level keys that Home Keeper owns. A companion domain with 1 of these names
cannot have a section."""

COMPANION_READY = "ready"
COMPANION_NO_CAPABILITY = "no_import_export"
COMPANION_NO_SERVICE = "no_service"
COMPANION_FAILED = "failed"
"""The reasons in ``home_keeper.skipped.companions``, and the states of a companion."""


@dataclass(frozen=True, slots=True)
class DocumentParts:
    """A document, sorted by the owner of each top-level key."""

    home_keeper: dict[str, Any]
    """The envelope and the Home Keeper sections, for :func:`plan_import`."""
    companions: dict[str, Any]
    """The section of each ready companion, in the order of registration."""
    settings: dict[str, Any]
    """The settings sections that the document has."""
    files: Any = None
    """The ``files`` section, or ``None`` when the document has none."""
    problems: tuple[Problem, ...] = ()


def split_document(
    document: dict[str, Any], *, companions: dict[str, str]
) -> DocumentParts:
    """Sort the top-level keys of *document* by their owner.

    *companions* maps each registered companion domain to its state
    (:data:`COMPANION_READY`, :data:`COMPANION_NO_CAPABILITY` or
    :data:`COMPANION_NO_SERVICE`), in the order of registration. A section of a
    companion that is not ready, or that is not installed, gets a warning and is
    skipped. A companion section that is not a mapping is an error.
    """
    home_keeper: dict[str, Any] = {}
    found: dict[str, Any] = {}
    settings: dict[str, Any] = {}
    files: Any = None
    problems: list[Problem] = []
    for key, value in document.items():
        if key == "home_keeper" or key in SECTIONS:
            home_keeper[key] = value
        elif key in SETTINGS_SECTIONS:
            settings[key] = value
        elif key == FILES_SECTION:
            files = value
        elif companions.get(key) == COMPANION_READY:
            if isinstance(value, dict):
                found[key] = value
            else:
                problems.append(
                    Problem(key, None, key, f'the "{key}" section must be a mapping')
                )
        else:
            problems.append(_skipped_section(key, companions.get(key)))
    ordered = {domain: found[domain] for domain in companions if domain in found}
    return DocumentParts(
        home_keeper=home_keeper,
        companions=ordered,
        settings=settings,
        files=files,
        problems=tuple(problems),
    )


def _skipped_section(key: str, state: str | None) -> Problem:
    """The warning for a top-level key that no reader takes."""
    if state == COMPANION_NO_CAPABILITY:
        message = (
            f'"{key}" is the section of a companion that does not support import '
            "and export, so it was skipped"
        )
    elif state == COMPANION_NO_SERVICE:
        message = (
            f'"{key}" is the section of a companion that has no import_data '
            "service, so it was skipped"
        )
    else:
        message = (
            f'"{key}" is not a section this version of Home Keeper reads, and no '
            "companion with that domain is installed, so it was skipped"
        )
    return Problem(key, None, key, message, severity="warning")


def resolve_include(
    include: list[str] | tuple[str, ...] | None,
    *,
    companions: list[str] | tuple[str, ...],
    bundle: bool,
) -> tuple[tuple[str, ...], tuple[str, ...], bool, tuple[str, ...]]:
    """Split the ``include`` of an export into its parts.

    Returns the Home Keeper sections, the companion domains, whether to write the
    settings, and the names that match no section. ``None`` or an empty list selects
    every section and every companion in *companions*. Then a bundle writes the
    settings, and a YAML document does not.
    """
    if not include:
        return SECTIONS, tuple(companions), bundle, ()
    wanted = list(dict.fromkeys(str(name) for name in include))
    sections = tuple(name for name in SECTIONS if name in wanted)
    domains = tuple(domain for domain in companions if domain in wanted)
    settings = SETTINGS_INCLUDE in wanted
    known = {*SECTIONS, SETTINGS_INCLUDE, *companions}
    unknown = tuple(name for name in wanted if name not in known)
    return sections, domains, settings, unknown


def companion_problems(domain: str, report: Any) -> list[Problem]:
    """The problems of a companion's import report, in the shape of Home Keeper's.

    A companion problem is ``{level, path, message}`` with a path that starts at its
    own document. The path gets the prefix ``<domain>.``, so 1 report can hold the
    problems of all sections. A report that is not a mapping, or that says
    ``ok: false`` with no error, is an error, because the import cannot be applied.
    """
    if not isinstance(report, dict):
        return [
            Problem(
                domain,
                None,
                domain,
                f"the companion {domain} returned no import report",
            )
        ]
    problems: list[Problem] = []
    raw = report.get("problems")
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict):
            continue
        level = item.get("level")
        path = str(item.get("path") or "")
        problems.append(
            Problem(
                section=domain,
                index=None,
                path=f"{domain}.{path}" if path else domain,
                message=str(item.get("message") or ""),
                severity="warning" if level == "warning" else "error",
            )
        )
    if report.get("ok") is False and not any(p.severity == "error" for p in problems):
        problems.append(
            Problem(
                domain,
                None,
                domain,
                f"the companion {domain} reported that its section cannot be applied",
            )
        )
    return problems


def merge_reports(
    report: dict[str, Any],
    *,
    sections: dict[str, Any],
    problems: list[Problem] | tuple[Problem, ...] = (),
) -> dict[str, Any]:
    """Add the companion reports and more problems to a Home Keeper report.

    The keys of :meth:`ImportPlan.as_report` stay as they are. ``sections`` maps each
    companion domain to its own report, as is. *problems* are the problems that the
    Home Keeper plan did not find: the split, the settings, the files and the
    companion problems from :func:`companion_problems`. ``ok`` is false if 1 problem
    of all of them is an error. ``partial`` is false: only the runner sets it, on an
    import that wrote data before an error.
    """
    merged = dict(report)
    merged.setdefault("partial", False)
    merged["problems"] = [
        *report.get("problems", []),
        *(problem.as_dict() for problem in problems),
    ]
    merged["sections"] = dict(sections)
    merged["ok"] = not any(p.get("severity") == "error" for p in merged["problems"])
    return merged
