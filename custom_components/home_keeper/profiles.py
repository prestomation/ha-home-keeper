"""Pure helpers for **profiles** — named, reusable task filters (no HA imports).

A *profile* is a saved filter (``{id, name, filter, sync}``) that answers "which tasks
am I interested in" — a status (overdue / due-soon / all) plus optional
label/area/device filters. It is deliberately **decoupled from notifications**:
notifications (``notifications.py``) are one consumer that references a profile by id,
but the same profile also drives the panel's admin list filter and the Lovelace card.

The ``sync`` block is a second consumer living *inside* the profile rather than beside
it: it names one external ``todo.*`` list the profile's tasks are synced onto, so a
household gets at most one list per profile and no second id to keep in step. Clearing
``entity_id`` is the off switch — and the delete. ``todo_list.py`` reads it.

Everything here is HA-free so it's unit-testable in isolation (like ``recurrence.py``).
The filter semantics are the single source of truth that the TS side (``card-filter``)
must match — see ``tests/fixtures/profile_filter_cases.json`` and
``docs/design/profiles-notifications.md``.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from datetime import datetime, timedelta
from typing import Any

from . import recurrence
from .const import (
    COMPANION_KEY_DECLARATIVE_PREFIX,
    COMPANION_KEY_PROBLEM_SENSORS,
    DOMAIN,
    REC_USE,
    TASK_SOURCE_DECLARATIVE_COMPANION,
    TASK_SOURCE_PROBLEM_SENSOR,
)
from .reconcile import buy_source
from .shopping import normalize_line_style, normalize_target
from .transitions import DUE_SOON_WINDOW

# Filter status: which due-state a task must be in to belong to a profile's list.
STATUS_ALL = "all"  # any active (enabled, scheduled) task
STATUS_OVERDUE = "overdue"  # only overdue
STATUS_DUE_SOON = "due_soon"  # overdue or within the due-soon window
STATUSES = (STATUS_ALL, STATUS_OVERDUE, STATUS_DUE_SOON)

# A fourth status that selects nothing. It is deliberately **absent** from STATUSES,
# so ``normalize_filter`` rejects it and no saved profile can be set to match nothing —
# a profile that selects nothing is a broken profile, not a useful one. It exists for
# one caller: ``home_keeper.notify``, where "match nothing" plus
# ``when_empty: all_clear`` is how the panel asks for the "All caught up" card on
# demand. See SERVICE_STATUSES.
STATUS_NONE = "none"

# The status vocabulary the ``home_keeper.notify`` service accepts on a single call.
# Wider than STATUSES by exactly STATUS_NONE, which is what keeps the service able to
# ask for something a stored profile is not allowed to be.
SERVICE_STATUSES = (*STATUSES, STATUS_NONE)

# What a filter does with the auto-created buy tasks. The values are stored and accepted
# by ``set_options``, so they are a contract.
BUY_INCLUDE = "include"
BUY_EXCLUDE = "exclude"
BUY_ONLY = "only"
BUY_FILTERS = (BUY_INCLUDE, BUY_EXCLUDE, BUY_ONLY)

# The profile that is always there. Its list is Home Keeper's own to-do list.
# ``with_built_in`` adds it to each answer, and ``normalize_profiles`` drops it, so it
# is never stored and a user cannot change or delete it.
BUILT_IN_ALL_TASKS_ID = "home_keeper_all_tasks"
# The name in actions. The panel and the card show a translated name.
BUILT_IN_ALL_TASKS_NAME = "All tasks"

# The profile that replaced the shopping list setting. It is a normal profile, and the
# fixed id is how the 2 deprecated shopping options find it (``link_shopping_*``).
SHOPPING_PROFILE_ID = "home_keeper_shopping"
SHOPPING_PROFILE_NAME = "Shopping"


def _str_list(value: Any) -> list[str]:
    if not isinstance(value, (list, tuple)):
        return []
    return [str(v) for v in value if v not in (None, "")]


# parity: buy_filter
def buy_filter(filt: dict[str, Any]) -> str:
    """What *filt* does with buy tasks: 1 of :data:`BUY_FILTERS`.

    ``buy_tasks`` wins. A filter without it, or with an unknown value, is from before
    the key existed and has only the deprecated ``exclude_shopping``.
    """
    choice = filt.get("buy_tasks")
    if choice in BUY_FILTERS:
        return str(choice)
    return BUY_EXCLUDE if filt.get("exclude_shopping") else BUY_INCLUDE


def normalize_filter(raw: Any) -> dict[str, Any]:
    """Coerce a profile ``filter`` block to its stored shape.

    This rebuilds the block from a fixed key set rather than merging, so it doubles as
    the allowlist: a key absent here never survives a save. The ``exclude_*`` keys are
    additive and default to off, which is why a profile stored before they existed
    needs no migration — ``options.current_options`` re-normalizes on every read.

    The status clamp is checked against :data:`STATUSES`, which leaves
    :data:`STATUS_NONE` out. That is the boundary that keeps "match nothing" a
    per-call option on ``home_keeper.notify`` and never a saved profile: a stored
    ``none`` reads back as ``overdue`` here rather than as a profile that selects
    nothing.
    """
    raw = raw if isinstance(raw, dict) else {}
    status = raw.get("status")
    buy = buy_filter(raw)
    return {
        "labels": _str_list(raw.get("labels")),
        "areas": _str_list(raw.get("areas")),
        "devices": _str_list(raw.get("devices")),
        "companions": _str_list(raw.get("companions")),
        "exclude_labels": _str_list(raw.get("exclude_labels")),
        "exclude_areas": _str_list(raw.get("exclude_areas")),
        "exclude_devices": _str_list(raw.get("exclude_devices")),
        "exclude_companions": _str_list(raw.get("exclude_companions")),
        "buy_tasks": buy,
        # Deprecated: a reader or an older version that knows only this key.
        "exclude_shopping": buy == BUY_EXCLUDE,
        "include_use_tasks": bool(raw.get("include_use_tasks")),
        "status": status if status in STATUSES else STATUS_OVERDUE,
    }


def normalize_sync(raw: Any) -> dict[str, Any]:
    """Coerce a profile's ``sync`` block — the to-do list it syncs onto — to shape.

    Rebuilt from a fixed key set like :func:`normalize_filter`, so a profile saved
    before the block existed reads back as sync **off** and needs no migration.
    ``entity_id`` goes through ``shopping.normalize_target``, the same coercion the
    shopping list's target uses: anything unusable — a cleared picker, an entity
    outside the ``todo`` domain, a typo — collapses to ``""``, which is both the off
    switch and, since a sync *is* its profile, the delete. Both toggles default on,
    because a household that picks a list means the obvious thing by it.
    ``include_buy_tasks`` defaults off, because a list had no buy tasks before the key
    existed. ``line_style`` is how a buy task reads on the list.
    """
    raw = raw if isinstance(raw, dict) else {}
    return {
        "entity_id": normalize_target(raw.get("entity_id")),
        "two_way": bool(raw.get("two_way", True)),
        "vanish_as_completed": bool(raw.get("vanish_as_completed", True)),
        "include_buy_tasks": bool(raw.get("include_buy_tasks")),
        "line_style": normalize_line_style(raw.get("line_style")),
    }


def normalize_profile(raw: Any) -> dict[str, Any]:
    """Coerce one raw profile to the stored ``{id, name, filter, sync}``.

    Generates a stable ``id`` when absent (so notifications/cards can reference it
    across edits — and so the sync's bookkeeping keys survive an edit) and defaults
    every field so forms and consumers never special-case a missing key.
    """
    raw = raw if isinstance(raw, dict) else {}
    filt = raw.get("filter")
    if (
        raw.get("id") == SHOPPING_PROFILE_ID
        and isinstance(filt, dict)
        and "buy_tasks" not in filt
        and not filt.get("exclude_shopping")
    ):
        # An older version saved the profile and dropped the key it does not know.
        filt = {**filt, "buy_tasks": BUY_ONLY}
    return {
        "id": str(raw.get("id") or uuid.uuid4().hex),
        "name": str(raw.get("name") or "Tasks"),
        "filter": normalize_filter(filt),
        "sync": normalize_sync(raw.get("sync")),
    }


def normalize_profiles(raw: Any) -> list[dict[str, Any]]:
    """Coerce the stored profile list, dropping non-dict entries.

    The built-in profile is dropped too. A caller that reads the list and sends it
    back sends that profile along.
    """
    if not isinstance(raw, (list, tuple)):
        return []
    return [
        normalize_profile(p)
        for p in raw
        if isinstance(p, dict) and p.get("id") != BUILT_IN_ALL_TASKS_ID
    ]


def with_built_in(
    profiles: list[dict[str, Any]], todo_entity_id: str | None = None
) -> list[dict[str, Any]]:
    """*profiles* with the built-in "All tasks" profile in front.

    *todo_entity_id* is Home Keeper's own to-do list, which reads the tasks itself.
    The list sync works from the stored profiles, so it never writes to that list.
    """
    built_in = normalize_profile(
        {
            "id": BUILT_IN_ALL_TASKS_ID,
            "name": BUILT_IN_ALL_TASKS_NAME,
            "filter": {"status": STATUS_ALL, "include_use_tasks": True},
            "sync": {"entity_id": todo_entity_id, "vanish_as_completed": False},
        }
    )
    return [built_in, *profiles]


def shopping_profile(
    entity_id: str = "", line_style: str | None = None
) -> dict[str, Any]:
    """The profile "Shopping" as the upgrade makes it, for the list *entity_id*.

    It works as the shopping list setting did: each buy task is on the list, a tick
    buys the part, and a line that somebody removed counts as nothing.
    """
    return normalize_profile(
        {
            "id": SHOPPING_PROFILE_ID,
            "name": SHOPPING_PROFILE_NAME,
            "filter": {"status": STATUS_ALL, "buy_tasks": BUY_ONLY},
            "sync": {
                "entity_id": entity_id,
                "vanish_as_completed": False,
                "line_style": line_style,
            },
        }
    )


def selects_every_buy_task(profile: dict[str, Any]) -> bool:
    """Whether a normalized *profile* selects each buy task, a disabled one too.

    The shopping list setting never read the ``enabled`` flag, so the profile that
    replaced it does not either, until the user changes its filter.
    """
    return bool(
        profile["id"] == SHOPPING_PROFILE_ID
        and profile["filter"] == shopping_profile()["filter"]
    )


def _find_shopping(profiles: list[dict[str, Any]]) -> dict[str, Any] | None:
    return next((p for p in profiles if p["id"] == SHOPPING_PROFILE_ID), None)


def _with_list(profile: dict[str, Any], entity_id: str, style: str) -> dict[str, Any]:
    """A copy of *profile* that syncs onto *entity_id* with the text *style*."""
    return {
        **profile,
        "sync": {**profile["sync"], "entity_id": entity_id, "line_style": style},
    }


def _replaced(
    profiles: list[dict[str, Any]], shopping: dict[str, Any]
) -> list[dict[str, Any]]:
    """*profiles* with *shopping* in place of the entry with its id, or at the end."""
    if _find_shopping(profiles) is None:
        return [*profiles, shopping]
    return [shopping if p["id"] == SHOPPING_PROFILE_ID else p for p in profiles]


def link_shopping_read(
    profiles: list[dict[str, Any]], entity_id: str, style: str
) -> tuple[list[dict[str, Any]], str, str]:
    """The profile "Shopping" and the 2 shopping options, read from storage.

    All arguments are normalized. The options hold the list and the text style, and
    the saved profile has no list (:func:`unlink_shopping`). A set list with no
    profile is an install from before the profile existed, so the profile is made
    here. Returns the profiles and the 2 option values.
    """
    stored = _find_shopping(profiles)
    if stored is not None and not entity_id:
        # An older version can give this profile a list. Else both are empty.
        entity_id = stored["sync"]["entity_id"]
        style = stored["sync"]["line_style"] if entity_id else style
    if stored is None and not entity_id:
        return profiles, entity_id, style
    shopping = _with_list(stored or shopping_profile(), entity_id, style)
    return _replaced(profiles, shopping), entity_id, style


def link_shopping_write(
    before: tuple[list[dict[str, Any]], str, str],
    after: tuple[list[dict[str, Any]], str, str],
    *,
    cleared: bool,
) -> tuple[list[dict[str, Any]], str, str]:
    """Bring the profile "Shopping" and the 2 options together in a write.

    *before* is the linked state, and *after* holds the values of the write: the
    profiles, the list and the text style. A caller can use the profile or the old
    options. The profile wins, unless only the option changed. A write that drops the
    profile deletes it only if it also sends an empty list (*cleared*), as the panel
    does. Else the caller can be an automation that does not know the profile, so the
    profile stays.
    """
    profiles, entity_id, style = after
    old = _find_shopping(before[0])
    new = _find_shopping(profiles)
    if new is None:
        if not entity_id and (old is None or cleared):
            return profiles, "", style
        new = _with_list(old or shopping_profile(), entity_id, style)
        return _replaced(profiles, new), entity_id, style
    was = (old or shopping_profile())["sync"]
    if new["sync"]["entity_id"] != was["entity_id"] or entity_id == before[1]:
        entity_id = new["sync"]["entity_id"]
    if new["sync"]["line_style"] != was["line_style"] or style == before[2]:
        style = new["sync"]["line_style"]
    return _replaced(profiles, _with_list(new, entity_id, style)), entity_id, style


def clears_shopping_list(updates: Mapping[str, Any]) -> bool:
    """Whether the write *updates* sends an empty list, and not a wrong entity id."""
    key = "shopping_list_entity"
    return key in updates and not str(updates[key] or "").strip()


def shopping_kept(before: list[dict[str, Any]], updates: Mapping[str, Any]) -> bool:
    """Whether the write *updates* drops "Shopping" from *before*, but keeps it."""
    if "profiles" not in updates or clears_shopping_list(updates):
        return False
    sent = normalize_profiles(updates["profiles"])
    return _find_shopping(before) is not None and _find_shopping(sent) is None


def unlink_shopping(profiles: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """*profiles* as they are stored: "Shopping" without its list.

    The option ``shopping_list_entity`` holds the list. An older version knows no buy
    task filter, so with a list in the profile it would put every task on it.
    """
    return [
        {**p, "sync": {**p["sync"], "entity_id": ""}}
        if p["id"] == SHOPPING_PROFILE_ID
        else p
        for p in profiles
    ]


def synced_profiles(profiles: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The profiles that actually sync onto a list — the rest have sync off.

    What the driver needs to answer "is any list worth watching", which is a
    different question from what the planner needs: a profile whose picker was
    cleared still has items out there to take back off.
    """
    return [p for p in profiles if str(p["sync"]["entity_id"])]


def syncs_buy_tasks(profile: dict[str, Any]) -> bool:
    """Whether the list of a normalized *profile* gets its buy tasks.

    A profile that selects only buy tasks always puts them on its list, or the list
    would stay empty.
    """
    sync = profile["sync"]
    if not sync["entity_id"]:
        return False
    choice = buy_filter(profile["filter"])
    return choice == BUY_ONLY or (choice == BUY_INCLUDE and sync["include_buy_tasks"])


def resolve_profile(
    profiles: list[dict[str, Any]], key: str | None
) -> dict[str, Any] | None:
    """Find a profile by ``id`` (preferred) or, failing that, by ``name``.

    A user's profile wins a name that the built-in profile has too, so an automation
    that names it keeps its meaning.
    """
    if not key:
        return None
    for profile in profiles:
        if profile.get("id") == key:
            return profile
    named = [profile for profile in profiles if profile.get("name") == key]
    return min(named, key=lambda p: p.get("id") == BUILT_IN_ALL_TASKS_ID, default=None)


def with_status(filt: dict[str, Any], status: str | None) -> dict[str, Any]:
    """Return *filt* with its ``status`` replaced by *status*, for one call only.

    This is how ``home_keeper.notify`` widens (or empties) a saved profile's filter
    without editing the profile: the caller says "send me everything this profile
    covers, not only what is overdue" and the stored profile is untouched. It returns
    a copy for that reason — the profile dict it is handed comes straight out of
    ``current_options``, and mutating it in place would leak a per-call override into
    every later reader.

    *status* is clamped against :data:`SERVICE_STATUSES` rather than :data:`STATUSES`,
    so :data:`STATUS_NONE` is accepted here and nowhere else. Anything unknown — and
    ``None``, the ordinary case of a call that did not ask for an override — leaves the
    filter as it was, matching how every other unrecognized value in this module falls
    back rather than raising.
    """
    if status not in SERVICE_STATUSES:
        return filt
    return {**filt, "status": status}


# ── filtering & queueing ────────────────────────────────────────────────────────


# parity: companion_keys
def companion_keys(task: dict[str, Any]) -> set[str]:
    """The Profile ``companions`` values that name the source of *task*.

    The first is the integration in the task's ``managed_by`` block, the ownership
    contract a companion sets on ``add_task`` (docs/INTEGRATING.md). Only a task
    Home Keeper owns has its ``source`` read: an outside integration's ``source`` is
    its own namespace and stays opaque.

    Home Keeper's own sources add a narrower key, because they all share the
    ``home_keeper`` domain and a Profile must be able to name one of them:

    * a declarative-companion task adds ``home_keeper:declarative:<spec_id>``;
    * a synced problem-sensor task adds ``home_keeper:problem_sensors``.

    Both come from the provenance block Home Keeper itself wrote on the task, so no
    new field is stored. The domain key stays, so a Profile saved with
    ``home_keeper`` keeps every task it had.
    """
    keys: set[str] = set()
    integration = (task.get("managed_by") or {}).get("integration")
    if integration:
        keys.add(str(integration))
    source = task.get("source")
    if integration != DOMAIN or not isinstance(source, dict):
        return keys
    declarative = source.get(TASK_SOURCE_DECLARATIVE_COMPANION)
    if isinstance(declarative, dict) and declarative.get("spec_id"):
        keys.add(f"{COMPANION_KEY_DECLARATIVE_PREFIX}{declarative['spec_id']}")
    if isinstance(source.get(TASK_SOURCE_PROBLEM_SENSOR), dict):
        keys.add(COMPANION_KEY_PROBLEM_SENSORS)
    return keys


# parity: profile_filter
def matches_filter(
    task: dict[str, Any],
    filt: dict[str, Any],
    *,
    now: datetime,
    window: timedelta = DUE_SOON_WINDOW,
) -> bool:
    """Whether *task* belongs to a profile's list under *filt* at *now*.

    A task qualifies only if it is live now: enabled and scheduled (a non-``None``
    ``next_due``). A use task has no date, so it qualifies only with
    ``include_use_tasks``, under each ``status``. On top of that it must clear the
    label/area/device filters (each is an OR within the list, AND across the lists; an
    empty list means "any") and the
    ``status`` due-state.

    A ``problem``-sensor-synced task is an ordinary member of that set. It is armed —
    ``next_due`` set to the moment the sensor went bad, so it reads as overdue — while
    the sensor reports a problem, and dormant (``next_due is None``, excluded by the
    check above) once the sensor clears. Dropping the armed ones outright hid a whole
    class of overdue work from every Profile, in the panel and on the card, under every
    status (#248). Walk notifications keep them too, and
    ``notifications.actions_for`` gives them a Snooze button.

    The ``exclude_labels``/``exclude_areas``/``exclude_devices``/``exclude_companions``
    lists then subtract: any hit drops the task even when it satisfied every include
    list, so exclusions win.
    An empty exclude list excludes nothing. Exclusions read the same **effective** ids
    as the include lists, so excluding a label also drops a task that merely inherits
    it from its device or area.

    ``companions`` scopes by the source that owns the task, read through
    :func:`companion_keys` — so "only the battery tasks" is one profile rather than a
    label every companion has to learn to apply. A task matches a list when any of its
    keys is in it. A task no source claims has no keys: a ``companions`` list never
    selects it, and an ``exclude_companions`` list never drops it.

    ``buy_tasks`` works by *kind*, read through :func:`buy_filter`: it leaves out the
    auto-created "Buy {part}" reminders, which have no id of their own to name, or
    leaves out every other task. The default keeps them all.

    This pure matcher reads the ``labels``/``area_id``/
    ``device_id``/``managed_by`` on the task dict; the HA-aware caller
    (``notifier.effective_filter_tasks``) enriches those with **effective**
    (device/area-inherited) ids before calling, so a Profile selects the same tasks here
    as it does on the panel/card, which resolve inheritance inline. The shared
    ``tests/fixtures/profile_filter_cases.json`` pins this agreement.
    """
    if not task.get("enabled", True):
        return False
    status = filt.get("status", STATUS_OVERDUE)
    # A per-call override from ``home_keeper.notify`` (never a saved profile — see
    # STATUS_NONE). Answered before the date work below because no task can satisfy it.
    if status == STATUS_NONE:
        return False
    if task.get("next_due") is None:
        if not filt.get("include_use_tasks") or task.get("recurrence_type") != REC_USE:
            return False
    else:
        overdue = recurrence.is_overdue(task, now=now)
        if status == STATUS_OVERDUE and not overdue:
            return False
        if status == STATUS_DUE_SOON and not (
            overdue or recurrence.is_due_soon(task, window, now=now)
        ):
            return False

    task_labels = set(task.get("labels") or [])
    area_id = task.get("area_id")
    device_id = task.get("device_id")
    # Every companion key this task answers to. A task nobody claims has none, so a
    # ``companions`` list never selects it.
    companions_of_task = companion_keys(task)

    labels = filt.get("labels") or []
    if labels and not (task_labels & set(labels)):
        return False
    areas = filt.get("areas") or []
    if areas and area_id not in areas:
        return False
    devices = filt.get("devices") or []
    if devices and device_id not in devices:
        return False
    companions = filt.get("companions") or []
    if companions and not companions_of_task & set(companions):
        return False

    # Exclusions are applied last and win: a task that cleared every include list is
    # still dropped if it carries an excluded label, sits in an excluded area, or hangs
    # off an excluded device. That's what makes "everything I can do myself" expressible
    # as one profile instead of labelling every task that *isn't* a call-out.
    # An unset area/device/companion can never be listed: ``_str_list`` drops
    # ``None``/``""``, so a task with no area — or one no integration claims — is not
    # swept up by a non-empty ``exclude_areas`` / ``exclude_companions``.
    if task_labels & set(filt.get("exclude_labels") or []):
        return False
    if area_id in (filt.get("exclude_areas") or []):
        return False
    if device_id in (filt.get("exclude_devices") or []):
        return False
    # Buy tasks go by *kind* rather than by id, because an auto-created buy
    # reminder carries no label or area of its own to name — it inherits the
    # appliance's. Without this the only way to keep "Buy softener" out of a spoken
    # digest was a script filtering on ``source.buy`` by hand (#220).
    buy = buy_filter(filt)
    if buy != BUY_INCLUDE and (buy == BUY_ONLY) != (buy_source(task) is not None):
        return False
    return not companions_of_task & set(filt.get("exclude_companions") or [])


def _due_key(task: dict[str, Any]) -> tuple[datetime, str]:
    # next_due is guaranteed non-None by due_queue; earliest first = most overdue
    # first, with the name as a stable tiebreak.
    return (datetime.fromisoformat(task["next_due"]), str(task.get("name") or ""))


def due_queue(
    tasks: list[dict[str, Any]],
    filt: dict[str, Any],
    *,
    now: datetime,
    window: timedelta = DUE_SOON_WINDOW,
) -> list[dict[str, Any]]:
    """The ordered list of dated tasks a profile surfaces, most-overdue first.

    A use task has no date and never ends. A walk through this queue would never
    reach its end with one in it, so the queue leaves use tasks out.
    """
    matched = [
        t
        for t in tasks
        if t.get("next_due") is not None
        and matches_filter(t, filt, now=now, window=window)
    ]
    return sorted(matched, key=_due_key)
