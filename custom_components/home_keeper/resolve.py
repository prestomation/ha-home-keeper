"""Resolve a service call's ``*_id`` field from either an id or a name.

Home Keeper's ids are ``uuid4`` strings (``models.build_task``,
``assets.build_asset``). They are exactly right for an integration holding a
reference across restarts and exactly wrong for a person writing YAML: nothing in
the panel shows them, so ``complete_task`` used to mean "go dig a uuid out of a
``list_tasks`` dump first".

Home Assistant's own answer to this is one field that takes either form, with the
id winning — ``todo.update_item``'s ``item`` is labelled "Item name or UID" and
resolved by ``_find_by_uid_or_summary``. This module is that resolution, kept
free of Home Assistant imports so ``tests/unit`` can drive it directly. The
callers in ``__init__.py`` translate the two exceptions below into a localized
``ServiceValidationError``.

One deliberate departure from core: core takes the *first* name match and never
mentions the others. Home Keeper raises :class:`AmbiguousName` instead, because
names here are not unique by design (``docs/INTEGRATING.md`` tells contributors to
expect collisions) and the services reached this way include ``delete_task`` and
``delete_asset``. Silently deleting one of two identically named tasks is a worse
outcome than an error naming both ids.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import Any


class ResolveError(Exception):
    """Base for a reference that named no object, or more than one."""

    def __init__(self, key: str) -> None:
        super().__init__(key)
        self.key = key


class NotFound(ResolveError):
    """No object carries this id or name."""


class AmbiguousName(ResolveError):
    """Several objects share this name, so the caller must use an id."""

    def __init__(self, key: str, ids: Iterable[str]) -> None:
        super().__init__(key)
        self.ids = sorted(ids)


def _norm(value: str) -> str:
    """Fold a name for the last-chance match: trimmed and case-insensitive."""
    return value.strip().casefold()


def _folds_to(value: Any, wanted: str) -> bool:
    """Whether a stored name folds to *wanted*, tolerating bad stored data.

    The type check lives here rather than inside :func:`_norm` returning a
    sentinel for a non-string. A sentinel is only unmatchable while every *key*
    is a string too, and one non-string key would make it match every object
    whose name is also non-string — a trap not worth leaving for the next caller.
    """
    return isinstance(value, str) and _norm(value) == wanted


def _hits(
    candidates: Iterable[tuple[str, Any]], key: str, field: str, *, exact: bool
) -> list[str]:
    """The ids whose *field* equals *key*: as it is, or folded when not *exact*."""
    if not isinstance(key, str) or not key.strip():
        return []
    wanted = _norm(key)
    return [
        obj_id
        for obj_id, obj in candidates
        if (obj.get(field) == key if exact else _folds_to(obj.get(field), wanted))
    ]


def _by_name(candidates: Sequence[tuple[str, Any]], key: str, field: str) -> str | None:
    """The single id whose *field* equals *key*, exactly then case-folded.

    Takes a sequence, not an iterator: it makes two passes over the candidates.
    Returns ``None`` when nothing matched at either strength, so the caller can
    distinguish "no such name" from "too many". Ambiguity is judged per pass: two
    tasks named "Filter" and "filter" are told apart by the exact pass and only
    collide if the caller types neither exactly.
    """
    for exact in (True, False):
        hits = _hits(candidates, key, field, exact=exact)
        if len(hits) > 1:
            raise AmbiguousName(key, hits)
        if hits:
            return hits[0]
    return None


def _resolve(objects: Iterable[tuple[str, Any]], key: str, field: str) -> str:
    """The id of the one object *key* names, by id first and then by *field*."""
    pairs = list(objects)
    for obj_id, _obj in pairs:
        if obj_id == key:
            return obj_id
    if (found := _by_name(pairs, key, field)) is not None:
        return found
    raise NotFound(key)


def match_by_name(objects: Mapping[str, Any], key: str) -> str | None:
    """The id of the single object named *key*, or ``None`` when none is.

    The name step on its own, without the id step :func:`_resolve` runs first and
    without its "nothing matched" exception. The import document's primary-key ladder
    (``transfer.plan_import``) needs exactly that: it has already decided that the id
    and the ``external_id`` did not match, and "no name match either" means *create*
    rather than *fail*. Ambiguity still raises, because there it means the same thing
    it means in a service call — two records answer to this name, so say which.
    """
    return _by_name(list(objects.items()), key, "name")


def resolve_task_id(tasks: Mapping[str, Any], key: str) -> str:
    """The id of the task *key* refers to, by id or by name."""
    return _resolve(tasks.items(), key, "name")


def resolve_task_ref(
    tasks: Mapping[str, Any], key: str, old_names: Callable[[], Mapping[str, Any]]
) -> str:
    """:func:`resolve_task_id`, which also finds a made task by its old name.

    Before 0.41.0 each made task of an appliance with no name of its own said
    "(Appliance)", and an automation can still hold that text. *old_names* gives every
    made task by id, with the name from that time. It is called only for a name.

    * An exact match comes before one that ignores the case, for an old name too.
    * In each of these 2 steps, a present name comes before an old one. But if the task
      that has it now is a made task that always had it, the other tasks with that old
      name count too. The call was ambiguous then, and it still is.
    """
    if key in tasks:
        return key
    old = old_names()
    for exact in (True, False):
        hits = set(_hits(tasks.items(), key, "name", exact=exact))
        had_it = set(_hits(old.items(), key, "name", exact=exact))
        if not hits or hits & had_it:
            hits |= had_it
        if len(hits) > 1:
            raise AmbiguousName(key, hits)
        if hits:
            return hits.pop()
    raise NotFound(key)


def resolve_asset_id(assets: Mapping[str, Any], key: str) -> str:
    """The id of the appliance *key* refers to, by id or by name."""
    return _resolve(assets.items(), key, "name")


def _entries(asset: Any, collection: str) -> list[tuple[str, Any]]:
    """The ``(id, entry)`` pairs of one of an asset's nested collections."""
    raw = asset.get(collection) if isinstance(asset, Mapping) else None
    if not isinstance(raw, (list, tuple)):
        return []
    return [
        (str(entry.get("id")), entry)
        for entry in raw
        if isinstance(entry, Mapping) and entry.get("id")
    ]


def resolve_part_id(asset: Any, key: str) -> str:
    """The id of a part *key* refers to, scoped to one appliance.

    Scoping is what makes the name form workable here: two appliances may each
    have a "Filter", but one appliance rarely has two.
    """
    return _resolve(_entries(asset, "parts"), key, "name")


def resolve_document_id(asset: Any, key: str) -> str:
    """The id of a document *key* refers to, scoped to one appliance.

    A document's name is never blank — ``assets._normalize_document_entry`` falls
    back to the link's host or the uploaded filename — so every document is
    reachable by name.
    """
    return _resolve(_entries(asset, "documents"), key, "name")


def resolve_archived_task_id(asset: Any, key: str) -> str:
    """The id of a deleted task in an appliance's archived history (B21-3).

    An archived completion belongs to a task that was deleted, so a live task never
    has its name. This resolves *key* against the ``task_history`` entries of
    *asset*: first the stored ``task_id``, then the ``task_name`` snapshot.
    """
    raw = asset.get("task_history") if isinstance(asset, Mapping) else None
    entries = [
        (str(entry.get("task_id")), entry)
        for entry in (raw if isinstance(raw, (list, tuple)) else [])
        if isinstance(entry, Mapping) and entry.get("task_id")
    ]
    return _resolve(entries, key, "task_name")


def resolve_step_id(task: Any, key: str) -> str:
    """The id of the step *key* refers to, by id or by text, in 1 task (#658)."""
    return _resolve(_entries(task, "steps"), key, "text")


def looks_like_id(key: Any) -> bool:
    """Whether *key* has the form of a stored id, a ``uuid4`` string.

    ``delete_task`` and ``delete_asset`` use this for a key that matches no
    record (B02-7). A key in the form of an id can be a record that is already
    deleted, and the integrator cleanup loop in ``docs/INTEGRATING.md`` relies on
    that call to succeed. Any other key is a name that matches no record, so the
    call raises a not-found error.
    """
    if not isinstance(key, str):
        return False
    try:
        return str(uuid.UUID(key)) == key.lower()
    except ValueError:
        return False
