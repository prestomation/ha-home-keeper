"""Pure helpers for actionable **notifications** — the delivery layer (no HA imports).

A *notification* is a delivery binding: it references a **profile** (the saved filter
in ``profiles.py`` that decides *which* tasks) by ``profile_id`` and adds *how* to
deliver them — mobile targets, the button set, snooze duration, style (walk/digest),
automatic triggers, and how loudly it lands (channel + urgency, expanded into both the
Android and iOS payload vocabularies by :func:`payload_data`). This module owns only
that delivery concern: notification normalization, the mobile-app **payload builders**,
and the **action-string**
encode/decode that routes a notification tap back to the right task and notification
(and tells a fresh tap from a stale one — see :func:`is_current_action`).
The filter/queue live in ``profiles.py``; HA-aware sending in ``notifier.py``.

See ``docs/design/profiles-notifications.md``.
"""

from __future__ import annotations

import functools
import hashlib
import json
import logging
import re
import uuid
from collections.abc import Iterable
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from babel import Locale
from babel.core import UnknownLocaleError

from .backend_i18n import language_chain
from .const import MAX_SNOOZE_HOURS, ORIGIN_NOTIFICATION_ACTION
from .tags import completion_allowed
from .transitions import DUE_SOON_WINDOW

_LOGGER = logging.getLogger(__name__)

# The notify services Home Keeper delivers to. Actionable payloads go to the
# companion app's legacy per-device ``notify.mobile_app_*`` services (the newer
# notify entity API doesn't carry ``data.actions``, which every button rides on);
# ``persistent_notification`` is allowed alongside them as the one sink that stays
# *inside* Home Assistant — it drops the buttons but shows the text, and it cannot
# carry anything off the instance.
TARGET_PREFIX = "mobile_app_"
TARGET_PERSISTENT = "persistent_notification"

# Notification action verbs (the button behaviours). ``open`` is a client-side URI
# deep-link (no backend callback).
#
# Deliberately does NOT include Pull forward. A notification only ever surfaces a
# task that is already overdue or due-soon (that's what triggers it), so "move the
# due date to today" is nearly a no-op there and just confusing — it earns its
# place on the panel/dashboard card, where a task not due for weeks is exactly what
# it's for. See docs/EVENTS.md and the `home_keeper.set_due_today` service,
# which stays available either way.
ACTION_COMPLETE = "complete"
ACTION_SNOOZE = "snooze"
ACTION_SKIP = "skip"
ACTION_OPEN = "open"
ACTIONS = (ACTION_COMPLETE, ACTION_SNOOZE, ACTION_SKIP, ACTION_OPEN)
DEFAULT_ACTIONS = [ACTION_COMPLETE, ACTION_SNOOZE, ACTION_OPEN]

# Per-notification delivery style.
STYLE_WALK = "walk"  # one task at a time; each action advances to the next
STYLE_DIGEST = "digest"  # a single informational summary of everything due
STYLES = (STYLE_WALK, STYLE_DIGEST)

DEFAULT_SNOOZE_HOURS = 24

# What a send does when its profile matches nothing. The default keeps the long-
# standing promise that ``home_keeper.notify`` costs nothing on a quiet day, so an
# automation that runs every 30 minutes stays silent. ``all_clear`` is what the panel's
# Test button asks for: a delivery that always lands, so the target, the channel and
# the urgency can be checked before any task is due.
WHEN_EMPTY_SKIP = "skip"
WHEN_EMPTY_ALL_CLEAR = "all_clear"
WHEN_EMPTY = (WHEN_EMPTY_SKIP, WHEN_EMPTY_ALL_CLEAR)
DEFAULT_WHEN_EMPTY = WHEN_EMPTY_SKIP

# How loudly a notification lands. Home Keeper stores one platform-neutral value and
# expands it into *both* vocabularies at payload-build time (see :func:`payload_data`),
# because the two platforms model this differently and neither name belongs in the
# panel: Android has notification *channels* carrying an ``importance``, and iOS has no
# channels at all, only a per-notification ``interruption-level``.
URGENCY_QUIET = "quiet"
URGENCY_NORMAL = "normal"
URGENCY_HIGH = "high"
URGENCY_CRITICAL = "critical"
URGENCIES = (URGENCY_QUIET, URGENCY_NORMAL, URGENCY_HIGH, URGENCY_CRITICAL)
DEFAULT_URGENCY = URGENCY_NORMAL

# Android channel importance, and iOS interruption level, per urgency. ``normal`` is
# absent from both tables on purpose: it is each platform's own default, so a
# notification nobody has configured sends exactly the payload it sent before these
# fields existed.
_ANDROID_IMPORTANCE = {
    URGENCY_QUIET: "low",
    URGENCY_HIGH: "high",
    URGENCY_CRITICAL: "max",
}
_IOS_INTERRUPTION = {
    URGENCY_QUIET: "passive",
    URGENCY_HIGH: "time-sensitive",
    URGENCY_CRITICAL: "critical",
}
# Urgencies that must not wait for the next maintenance window. Android batches a
# normal-priority FCM message on an idle phone, which is the opposite of what these two
# mean; ``ttl: 0`` plus ``priority: high`` is the companion app's documented way to say
# "deliver this now or not at all".
_WAKE_URGENCIES = (URGENCY_HIGH, URGENCY_CRITICAL)
# iOS demotes a critical alert to a normal one unless the user has granted Critical
# Alerts to the Home Assistant app, so this is a request rather than a guarantee. Full
# volume because an alert worth overriding the mute switch is worth hearing.
_IOS_CRITICAL_SOUND = {"name": "default", "critical": 1, "volume": 1.0}

# How a notification *looks*: one Material Design Icon name and one accent color, both
# stored platform-neutrally the way the urgency ladder above is. Unlike every other key
# here the two platforms do not merely ignore each other's vocabulary — they render the
# same value differently, which is documented on :func:`payload_data`.
#
# An empty value is not "no icon", it is "the app's own default", so both normalizers
# clamp anything unusable to ``""`` and ``payload_data`` then omits the key entirely.
# That matters more than it looks: the companion app draws *nothing at all* for an icon
# name it cannot resolve, and says nothing about it, so a typo that reached the phone
# would silently cost the user the Home Assistant icon they had before.
ICON_PREFIX = "mdi:"
# ``notification_icon_color`` is deliberately never sent. The Home Assistant docs
# describe it as an iOS-only glyph colour, but the Android app reads it *first* and
# falls back to ``color`` only when it is absent:
#
#     val colorString = data[NOTIFICATION_ICON_COLOR] ?: data[COLOR]   // handleColor
#
# so sending the iOS default of white would set the Android accent to white and throw
# the user's colour away. White is already the iOS default, so the key buys nothing on
# either platform. Do not re-add it without re-reading that function.
_ICON_NAME = re.compile(r"^[a-z0-9-]+$")
_HEX_COLOR = re.compile(r"^#[0-9a-f]{6}$")

# Action-string scheme:
# ``home_keeper::<verb>::<task_id>::<notification_id>::<due_token>``. The action string
# is the only field reliably echoed back in ``mobile_app_notification_action``, so the
# verb, task, notification and a freshness token are all encoded into it. The prefix
# scopes ours on a global event bus that also carries other integrations' actions.
#
# The trailing ``due_token`` is the task's ``next_due`` at send time (see
# :func:`due_token`), which makes the button a snapshot that can be checked against the
# live task on tap — see :func:`is_current_action`. Notifications delivered *before*
# tokens existed carry the older four-field form, which still decodes (with no token)
# so buttons already sitting on someone's phone keep working.
#
# The Open button is the exception: see ``_URI_ACTION``. A card that an older version
# sent still has an ``open`` action string, so that verb still decodes.
_ACTION_PREFIX = "home_keeper"
_ACTION_SEP = "::"

# The reserved action of the companion apps for a button that opens its ``uri``. Android
# reads the ``uri`` only with this exact value. iOS opens the ``uri`` with any value.
_URI_ACTION = "URI"


def due_token(task: dict[str, Any]) -> str:
    """The freshness token for *task* — its ``next_due``, verbatim.

    Raw rather than hashed on purpose: ISO-8601 never contains the ``::`` separator,
    the values compare as exact strings with no parsing or timezone normalization, and
    it reads plainly in a debug log or a hand-written test action string.
    """
    return str(task.get("next_due") or "")


def is_current_action(
    task: dict[str, Any], token: str | None, *, tokenless_ok: bool
) -> bool:
    """Whether a tapped action still matches the task state its button was built from.

    *token* is the ``next_due`` snapshot the button carried. A mismatch means the task
    moved between the send and the tap — completed, snoozed, skipped or rescheduled,
    whether from this notification, a second card for the same task, or another surface
    entirely — so the tap is stale and must not act on the task again.

    Comparing against the task's *live* ``next_due`` (rather than anything scoped to the
    notification the tap came from) is what makes two independent cards for one task
    invalidate each other: they encode the same token, so whichever is tapped first
    advances the task and strands the other.

    A notification delivered before tokens existed carries ``token is None``. There is
    nothing to compare, so the caller's own due-state check (*tokenless_ok*) decides.
    """
    if token is None:
        return tokenless_ok
    return token == due_token(task)


def encode_action(verb: str, task_id: str, notification_id: str, token: str) -> str:
    """Build the action identifier carried on a notification button.

    *token* is the task's freshness token — see :func:`due_token`.
    """
    return _ACTION_SEP.join((_ACTION_PREFIX, verb, task_id, notification_id, token))


def decode_action(action: str | None) -> tuple[str, str, str, str | None] | None:
    """Parse an action string into ``(verb, task_id, notification_id, due_token)``.

    Accepts both the current five-field form and the legacy four-field one, whose
    ``due_token`` comes back as ``None``. Returns ``None`` for anything that isn't a
    well-formed Home Keeper action (a foreign integration's action, or a
    malformed/empty value) so the listener can ignore it.
    """
    if not action:
        return None
    parts = action.split(_ACTION_SEP)
    if len(parts) not in (4, 5) or parts[0] != _ACTION_PREFIX:
        return None
    verb, task_id, notification_id = parts[1], parts[2], parts[3]
    token = parts[4] if len(parts) == 5 else None
    if verb not in ACTIONS or not task_id or not notification_id:
        return None
    if token is not None and not token:
        # Our builder always encodes a real ``next_due`` (a task only reaches a
        # notification with one), so an empty token is malformed, not legacy.
        return None
    return verb, task_id, notification_id, token


# ── notification normalization ───────────────────────────────────────────────────


def _str_list(value: Any) -> list[str]:
    if not isinstance(value, (list, tuple)):
        return []
    return [str(v) for v in value if v not in (None, "")]


def is_allowed_target(target: str) -> bool:
    """Whether Home Keeper may deliver to the ``notify.<target>`` service."""
    return target.startswith(TARGET_PREFIX) or target == TARGET_PERSISTENT


def split_targets(value: Any) -> tuple[list[str], list[str]]:
    """Partition raw notify targets into ``(accepted, rejected)``.

    The picker in the panel offers only these allowed services, but that is a
    UI courtesy — nothing stopped a stored notification (or a ``target:`` override on
    ``home_keeper.notify``) from naming *any* notify service the admin has set up:
    SMTP, Telegram, a webhook. That turns Home Keeper into a confused deputy, relaying
    text an unprivileged caller controls out through a channel they could not reach
    themselves. So the allowlist is enforced where the value is *stored*, not only
    where it is displayed.

    ``persistent_notification`` is allowed because it is the one destination that
    never leaves the instance: what it delivers, an HA user could already read.
    """
    accepted: list[str] = []
    rejected: list[str] = []
    for target in _str_list(value):
        (accepted if is_allowed_target(target) else rejected).append(target)
    return accepted, rejected


# parity: icon
def normalize_icon(value: Any) -> str:
    """Coerce *value* to a stored ``mdi:<name>`` icon, or to ``""``.

    Clamps rather than raises, because :func:`normalize_notification` never rejects a
    stored document — it repairs one. ``""`` means "the companion app's own icon", which
    is the safe fallback: a name the app cannot resolve draws nothing at all.

    The name is restricted to the character set Material Design Icons actually uses,
    so a value that reaches an HTML attribute in the panel, or a JSON payload on the
    wire, cannot carry a quote, a space, or a colon of its own.

    A non-string is rejected outright rather than coerced: nothing but a string is ever
    a valid icon, so ``str()`` on one only produces a name that fails the check below.
    """
    if not isinstance(value, str):
        return ""
    icon = value.strip().lower()
    if not icon.startswith(ICON_PREFIX):
        return ""
    return icon if _ICON_NAME.match(icon[len(ICON_PREFIX) :]) else ""


def normalize_color(value: Any) -> str:
    """Coerce *value* to a stored ``#rrggbb`` accent color, or to ``""``.

    Lower-cased so one color has one stored spelling. A named color such as ``red`` is
    not accepted: the panel picks from a color wheel, and one format on the wire beats
    two. ``""`` means the app's own accent. A non-string is rejected for the same reason
    :func:`normalize_icon` rejects one.
    """
    if not isinstance(value, str):
        return ""
    color = value.strip().lower()
    return color if _HEX_COLOR.match(color) else ""


def _notification_snooze_hours(value: Any) -> int | None:
    """The stored snooze length of a notification; ``None`` uses the default option."""
    if value is None or value == "":
        return None
    try:
        hours = int(value)
    except (TypeError, ValueError):
        return DEFAULT_SNOOZE_HOURS
    if hours < 1:
        return DEFAULT_SNOOZE_HOURS
    # A longer snooze overflows the date math, so cut it to the longest one.
    return min(hours, MAX_SNOOZE_HOURS)


def normalize_notification(raw: Any, *, warn: bool = True) -> dict[str, Any]:
    """Coerce one raw notification to its stored, fully-defaulted shape.

    A notification references a profile (``profile_id``) and carries delivery: an id
    (stable, referenced by action strings), a name, mobile ``targets``, the ordered
    ``actions`` button set (clamped to known verbs, de-duplicated), ``snooze_hours``,
    ``style`` (walk/digest), ``auto`` triggers, how it lands on the phone —
    ``channel`` (the Android notification channel, threading reminders on iOS) and
    ``urgency`` (clamped to :data:`URGENCIES`) — and how it looks: ``icon`` and
    ``color``, each clamped to ``""`` when unusable.

    An explicit empty ``snooze_hours`` (``None`` or ``""``) is stored as ``None``: the
    notification uses the ``default_snooze_hours`` option (#664). A missing key and an
    unusable value still read as :data:`DEFAULT_SNOOZE_HOURS`, as they did before that
    option, so no notification that exists changes its length.

    *warn* logs a warning for each target the allowlist drops. A read of the stored
    options sets it to ``False``, because a read runs on each refresh and the same
    warning then fills the log (B16-11).
    """
    raw = raw if isinstance(raw, dict) else {}
    actions: list[str] = []
    for a in _str_list(raw.get("actions")):
        if a in ACTIONS and a not in actions:
            actions.append(a)
    auto = raw.get("auto") if isinstance(raw.get("auto"), dict) else {}
    snooze_hours = _notification_snooze_hours(
        raw.get("snooze_hours", DEFAULT_SNOOZE_HOURS)
    )
    style = raw.get("style")
    urgency = raw.get("urgency")
    targets, rejected = split_targets(raw.get("targets"))
    if rejected and warn:
        _LOGGER.warning(
            "Home Keeper dropped notify target(s) %s: only %s* and %s are supported",
            ", ".join(rejected),
            TARGET_PREFIX,
            TARGET_PERSISTENT,
        )
    return {
        "id": str(raw.get("id") or uuid.uuid4().hex),
        "name": str(raw.get("name") or "Notification"),
        "profile_id": str(raw["profile_id"]) if raw.get("profile_id") else None,
        "targets": targets,
        "actions": actions or list(DEFAULT_ACTIONS),
        "snooze_hours": snooze_hours,
        "style": style if style in STYLES else STYLE_WALK,
        "channel": str(raw.get("channel") or "").strip(),
        "urgency": urgency if urgency in URGENCIES else DEFAULT_URGENCY,
        "icon": normalize_icon(raw.get("icon")),
        "color": normalize_color(raw.get("color")),
        "auto": {
            "overdue": bool(auto.get("overdue", False)),
            "due_soon": bool(auto.get("due_soon", False)),
        },
    }


def sends_when_empty(when_empty: Any) -> bool:
    """Whether a queue that matched nothing should still deliver the all-clear.

    A predicate rather than a clamp because the service schema validates the field
    against :data:`WHEN_EMPTY` before it reaches here, so there is nothing left to
    coerce. It lives in this module rather than inline in ``notifier`` so the decision
    sits on the mutation-scored surface: the same comparison written in ``notifier.py``
    would never be mutated, and "an empty queue still sends" is exactly the branch worth
    proving a test would catch.
    """
    return when_empty == WHEN_EMPTY_ALL_CLEAR


def normalize_notifications(raw: Any, *, warn: bool = True) -> list[dict[str, Any]]:
    """Coerce the stored notification list, dropping non-dict entries.

    *warn* is passed to :func:`normalize_notification`.
    """
    if not isinstance(raw, (list, tuple)):
        return []
    return [normalize_notification(n, warn=warn) for n in raw if isinstance(n, dict)]


def resolve_notification(
    notifications: list[dict[str, Any]], key: str | None
) -> dict[str, Any] | None:
    """Find a notification by ``id`` (preferred) or, failing that, by ``name``."""
    if not key:
        return None
    for notification in notifications:
        if notification.get("id") == key:
            return notification
    for notification in notifications:
        if notification.get("name") == key:
            return notification
    return None


# ── route ids: a send to targets that no saved notification holds ────────────────
#
# A ``home_keeper.notify`` call can send with a ``target:`` override, or with no saved
# notification at all. The id of that send goes into the tag and into each button
# action. A random id made a new tag on each call, so the cards stacked on the phone,
# and a tap found no notification to go on with (B16-7). The saved id with the
# override made a tap go on at the saved targets, not at the phone that was sent to
# (B16-8). A route id holds the base and the targets, so it is the same for each call
# to the same targets, and a tap can make the notification again from it.

#: The base of a route id for a send with no saved notification.
ADHOC_ID = "adhoc"
_ROUTE_SEP = "@"
_ADHOC_PROFILE_SEP = "."
_TARGET_SEP = ","


def route_id(base: str, targets: list[str]) -> str:
    """The notification id for a send of *base* to *targets*."""
    return f"{base}{_ROUTE_SEP}{_TARGET_SEP.join(targets)}"


def adhoc_base(profile_id: str | None) -> str:
    """The route base for a send with no saved notification, over *profile_id*."""
    if profile_id:
        return f"{ADHOC_ID}{_ADHOC_PROFILE_SEP}{profile_id}"
    return ADHOC_ID


def resolve_tap_notification(
    saved: list[dict[str, Any]], notification_id: str
) -> dict[str, Any] | None:
    """The notification a button tap with *notification_id* goes on with.

    A saved notification with that id comes first. Else a route id gives the saved
    notification of its base with the targets of the route, or, for an ad hoc base, a
    new notification over the profile in the base. A route with a target that the
    allowlist does not accept gives ``None``, so a tap cannot send to a new service.
    """
    found = resolve_notification(saved, notification_id)
    if found is not None:
        return found
    base, sep, joined = notification_id.rpartition(_ROUTE_SEP)
    if not sep:
        return None
    targets, rejected = split_targets(joined.split(_TARGET_SEP))
    if rejected or not targets:
        return None
    if base == ADHOC_ID or base.startswith(ADHOC_ID + _ADHOC_PROFILE_SEP):
        profile_id = base[len(ADHOC_ID) + len(_ADHOC_PROFILE_SEP) :]
        return normalize_notification(
            {
                "id": notification_id,
                "name": "ad-hoc",
                "profile_id": profile_id or None,
                "targets": targets,
                "snooze_hours": None,
            }
        )
    found = resolve_notification(saved, base)
    if found is None:
        return None
    return {**found, "id": notification_id, "targets": targets}


# ── per-task button sets ────────────────────────────────────────────────────────


def is_completion_blocked(task: dict[str, Any]) -> bool:
    """Whether nothing in Home Keeper can mark *task* done.

    Reads ``managed_by.completion_blocked`` rather than the ``problem_sensor`` source,
    matching what the panel and the card already use to hide *Done*, so a future
    completion-blocked source is covered without another edit here.
    """
    managed_by = task.get("managed_by")
    return isinstance(managed_by, dict) and bool(managed_by.get("completion_blocked"))


def actions_for(
    task: dict[str, Any],
    actions: list[str],
    *,
    allow_snooze: bool = True,
    allow_skip: bool = True,
) -> list[str]:
    """The subset of *actions* that can actually act on *task*, in configured order.

    Two filters, in order. First the integration-wide switches: *allow_snooze* and
    *allow_skip* are the ``allow_snooze`` / ``allow_skip`` options, and a verb turned
    off there is not offered on any button set. They are passed in rather than read
    here so this stays a pure function of its inputs — the caller
    (:func:`build_notification`) holds the entry.

    Then the per-task one. A completion-blocked task (today, a ``problem``-sensor
    mirror) rejects *Mark done* and *Skip* in the store: both assert the problem is
    dealt with, and only the originating integration can decide that. Offering buttons
    the store will refuse is worse than offering none — ``notifier`` swallows the
    rejection, so the tap reads as a dead button.

    *Snooze* is the one mutating verb that stays honest on such a task: it defers the
    reminder and leaves the problem standing. So it is offered here **even when the
    notification's own button set leaves it out** — a walk advances only on a
    successful action, and without Snooze one of these at the head of the queue would
    re-send forever and never reach the tasks behind it (#248).

    That injection also **outranks a disabled** *allow_snooze*, the one place the
    switch does not have the last word. The alternative is a notification with no verb
    that can move it on, which is not "snooze is off" but "this reminder is now
    unanswerable" — a worse outcome than one button the user asked not to see. The
    setting's help text says so.
    """
    blocked = is_completion_blocked(task)
    # A task with ``require_tag_scan`` refuses *Mark done* from a notification, but
    # accepts *Skip* and *Snooze* (B16-4).
    # Equivalent mutant: ``None`` is refused the same way as this origin.
    allowed = completion_allowed(task, ORIGIN_NOTIFICATION_ACTION)  # pragma: no mutate
    scan_only = not allowed
    kept = [
        verb
        for verb in actions
        if (allow_snooze or verb != ACTION_SNOOZE)
        and (allow_skip or verb != ACTION_SKIP)
        and (not blocked or verb in (ACTION_SNOOZE, ACTION_OPEN))
        and (not scan_only or verb != ACTION_COMPLETE)
    ]
    # If *Mark done* was the only verb that moves a walk on, Snooze takes its place,
    # for the same reason as for a blocked task below.
    stuck_scan = (
        scan_only
        and ACTION_COMPLETE in actions
        and ACTION_SNOOZE not in kept
        and ACTION_SKIP not in kept
    )
    if (blocked or stuck_scan) and ACTION_SNOOZE not in kept:
        # Deliberately overriding both the user's button set and the allow_snooze
        # switch — the one place this function adds rather than subtracts. `open` is a
        # client-side URI that never calls back, so a set of only `open` (or an empty
        # one) leaves a walk with nothing that advances it and it re-sends this task
        # forever. One button the user did not ask for beats a notification that can
        # never be got past.
        kept.insert(0, ACTION_SNOOZE)
    return kept


# ── payload text translation ─────────────────────────────────────────────────────
#
# Notification payloads go straight to the mobile app, outside HA's own frontend
# translation loading, so the strings must be resolved here rather than left for the
# frontend to localize. They are NOT part of strings.json/translations/<lang>.json —
# hassfest validates that tree against a fixed set of categories (config, services,
# entity, ...) and rejects anything else — so they get their own bundled
# ``notification_strings/<lang>.json`` files, flat dotted-key tables read directly
# (no HA import, keeping this module pure), the same convention
# ``frontend/src/locales/*.json`` uses for the panel. Pluralization uses Babel's CLDR
# plural rules (one/few/many/other) the same way ``frontend/src/i18n.ts`` uses the
# browser's ``Intl.PluralRules``: a pluralizable key is stored as ``<key>.<category>``
# and looked up by the category *n* resolves to, falling back to ``<key>.other``.

_DEFAULT_LANG = "en"
_STRINGS_DIR = Path(__file__).parent / "notification_strings"
_TOKEN_RE = re.compile(r"\{(\w+)\}")


@functools.cache
def _notification_strings(lang: str) -> dict[str, str]:
    """Load the flat notification string table for *lang*, caching by language."""
    path = _STRINGS_DIR / f"{lang}.json"
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


@functools.cache
def _babel_locale(lang: str) -> Locale:
    try:
        return Locale.parse(lang.replace("-", "_"))
    except (UnknownLocaleError, ValueError):
        return Locale.parse(_DEFAULT_LANG)


def _interpolate(template: str, params: dict[str, Any]) -> str:
    return _TOKEN_RE.sub(
        lambda m: str(params[m.group(1)]) if m.group(1) in params else m.group(0),
        template,
    )


def _t(lang: str, key: str, **params: Any) -> str:
    """Translate a plain (non-plural) string, falling back to the key.

    The tables are tried in the order of :func:`backend_i18n.language_chain`: the
    exact tag, the base language, then English (B16-10).
    """
    template = next(
        (
            t
            for name in language_chain(lang)
            if (t := _notification_strings(name).get(key))
        ),
        key,
    )
    return _interpolate(template, params)


def _tn(lang: str, key: str, n: int, **params: Any) -> str:
    """Translate a pluralizable string, selecting the CLDR category for *n*.

    Each table of the language chain is tried for the category, then for ``other``.
    """
    category = _babel_locale(lang).plural_form(n)
    template = next(
        (
            t
            for name in language_chain(lang)
            for form in (category, "other")
            if (t := _notification_strings(name).get(f"{key}.{form}"))
        ),
        key,
    )
    return _interpolate(template, params)


# ── payload building ────────────────────────────────────────────────────────────


#: The longest tag in bytes. The iOS push service refuses a collapse id above 64 bytes.
TAG_MAX_BYTES = 64


def notification_tag(notification_id: str) -> str:
    """The stable mobile-app ``tag`` for a notification's rolling message.

    One tag per notification means a fresh send (the next task in a walk, or a rebuilt
    digest) *replaces* the previous notification in place rather than stacking, and
    lets the listener clear it when the queue empties.
    """
    tag = f"home_keeper_{notification_id}"
    if len(tag.encode()) <= TAG_MAX_BYTES:
        return tag
    # A long id (a route id for a send to many targets) would break the iOS limit.
    # Hash it: the tag stays stable and unique. A short id keeps its readable tag.
    digest = hashlib.sha256(notification_id.encode()).hexdigest()[:32]
    return f"home_keeper_{digest}"


def payload_data(
    notification: dict[str, Any], *, actions: list[dict[str, Any]] | None = None
) -> dict[str, Any]:
    """The shared mobile-app ``data`` block every payload in this module carries.

    Home Keeper stores one platform-neutral ``(channel, urgency)`` pair and emits *both*
    vocabularies here: Android reads ``channel`` and ``importance``, iOS reads
    ``push.thread-id`` and ``push.interruption-level``, and each app ignores the keys it
    does not know. That is what lets the panel ask "how urgent is this?" once instead of
    asking which phone the household carries.

    An unconfigured notification (no channel, ``normal`` urgency) adds nothing, so it
    sends byte-for-byte what it sent before these fields existed — the tables above
    leave ``normal`` out precisely so this stays true.

    One caveat worth knowing when reading this: on Android a channel's importance is
    fixed when the channel is *created*. Raising the urgency later re-sends the key, but
    the phone keeps the setting the channel already has (only the user can change it, in
    the phone's own settings). Renaming the channel is what starts one over.

    ``icon`` and ``color`` are the one place the "each app ignores what it does not
    know" rule above does *not* hold. Both platforms read them, and render them
    differently:

    * ``notification_icon`` is Android's status bar icon. On iOS it is the *sender*
      icon, which restyles the whole thing as a communication notification.
    * ``color`` is Android's accent, painting the small icon and the app name in the
      shade. It never reaches the status bar, which is always monochrome. On iOS it is
      the circle drawn *behind* the glyph.

    Android resolves the icon name through the Iconics font the app bundles, not through
    the set the panel's picker offers, and it falls back to the *Home Assistant* icon
    when the name is not in it. A name from a newer release therefore looks like the
    feature doing nothing. That is a property of the app, not something to validate
    here: the store cannot know which app version a household runs.

    So the accent is the glyph on one platform and the ground on the other. Home Keeper
    sends one value and lets each phone draw its own native shape rather than force a
    match, because ``color`` is the only accent Android reads: pinning it to a neutral
    to make the iOS circle pale would cost Android its color entirely.
    """
    data: dict[str, Any] = {
        "tag": notification_tag(notification["id"]),
        # Every Home Keeper notification stacks together in the shade regardless of
        # channel: the channel decides how a reminder *behaves*, the group decides where
        # it *sits*, and splitting the pile per channel was not what was asked for.
        "group": "home_keeper",
    }
    if actions is not None:
        data["actions"] = actions
    push: dict[str, Any] = {}
    channel = str(notification.get("channel") or "")
    if channel:
        data["channel"] = channel  # Android: the notification channel, created on use
        push["thread-id"] = channel  # iOS: no channels, so thread by the same name
    urgency = notification.get("urgency") or DEFAULT_URGENCY
    if importance := _ANDROID_IMPORTANCE.get(urgency):
        data["importance"] = importance
    if level := _IOS_INTERRUPTION.get(urgency):
        push["interruption-level"] = level
    if urgency in _WAKE_URGENCIES:
        data["ttl"] = 0
        data["priority"] = "high"
    if urgency == URGENCY_CRITICAL:
        push["sound"] = dict(_IOS_CRITICAL_SOUND)
    if icon := normalize_icon(notification.get("icon")):
        data["notification_icon"] = icon
    if color := normalize_color(notification.get("color")):
        data["color"] = color
    if push:
        data["push"] = push
    return data


def _overdue_phrase(
    task: dict[str, Any],
    *,
    now: datetime,
    lang: str = _DEFAULT_LANG,
    window: timedelta = DUE_SOON_WINDOW,
) -> str:
    """The one-line body of a walk notification: how late, or how far off, *task* is.

    Three cases, in the order a reader meets them: already due, due inside the
    due-soon *window*, or further out than that.

    The third case is the reason *window* is a parameter. Until a notification could
    carry a task that is not due yet, "not overdue" and "due soon" were the same
    thing and everything else read "Due soon." — including a task due in six months.
    ``home_keeper.notify`` can now be asked for every task a profile covers
    (``status: all``), which makes that the common case rather than a corner, so
    anything past the window says how far off it is instead. The window is threaded
    through rather than read from the module so this agrees with
    ``profiles.matches_filter``, which takes it the same way and decides what
    "due soon" means for the queue this phrase describes.
    """
    next_due = datetime.fromisoformat(task["next_due"])
    if now >= next_due:
        days = (now - next_due).days
        if days <= 0:
            return _t(lang, "due_now")
        return _tn(lang, "overdue", days, days=days)
    remaining = next_due - now
    if remaining <= window:
        return _t(lang, "due_soon")
    # Floored, matching the overdue side above: a task 3.5 days out reads "3 days",
    # the same way one 3.5 days late reads "overdue by 3 days".
    days = remaining.days
    return _tn(lang, "due_in", days, days=days)


# parity: snooze_order
def first_snooze_hours(lengths: Iterable[Any]) -> int | None:
    """The first usable length in *lengths*, or ``None`` when none is usable.

    A usable length is a whole number of hours of 1 or more. A stored value that is
    not one is passed over.
    """
    for hours in lengths:
        if isinstance(hours, int) and not isinstance(hours, bool) and hours >= 1:
            return hours
    return None


# parity: snooze_hours
def snooze_hours_for(
    task: dict[str, Any] | None,
    notification: dict[str, Any] | None,
    default_hours: int | None = None,
) -> int:
    """How many hours a notification's Snooze moves *task*.

    The task's own ``snooze_hours`` wins when it has one: a task that wants a 1-hour
    snooze wants it on every surface, not only in the panel. Then the notification's
    ``snooze_hours`` applies, then *default_hours*, which is the
    ``default_snooze_hours`` option, then :data:`DEFAULT_SNOOZE_HOURS`. The notification
    is ``None`` for a tap on a card whose notification was deleted since.
    """
    lengths = (
        (task or {}).get("snooze_hours"),
        (notification or {}).get("snooze_hours"),
        default_hours,
    )
    return first_snooze_hours(lengths) or DEFAULT_SNOOZE_HOURS


def service_snooze_hours(
    hours: int | None, task: dict[str, Any] | None, default_hours: int | None
) -> int:
    """How many hours ``home_keeper.snooze_task`` moves *task* with no ``until``.

    The ``hours`` of the call win. With a ``default_snooze_hours`` option, the order is
    then the same as that of a notification with no length. With no default it is
    :data:`DEFAULT_SNOOZE_HOURS`, also for a task with its own length, so an automation
    from before the option keeps its result. An older version stored any length, so the
    result is cut to :data:`MAX_SNOOZE_HOURS`.
    """
    own = first_snooze_hours((hours,))
    if own is None and first_snooze_hours((default_hours,)) is not None:
        own = snooze_hours_for(task, None, default_hours)
    return min(own or DEFAULT_SNOOZE_HOURS, MAX_SNOOZE_HOURS)


def _open_uri(task: dict[str, Any]) -> str:
    return f"/home-keeper/tasks/{task['id']}"


def _action_button(
    verb: str,
    task: dict[str, Any],
    notification: dict[str, Any],
    *,
    lang: str = _DEFAULT_LANG,
    default_snooze_hours: int | None = None,
) -> dict[str, Any]:
    """Build one mobile-app action button for *verb* on *task*."""
    if verb == ACTION_OPEN:
        # A link into the panel. The phone opens it, and the backend does nothing.
        return {
            "action": _URI_ACTION,
            "title": _t(lang, "action_open"),
            "uri": _open_uri(task),
        }
    action_id = encode_action(verb, task["id"], notification["id"], due_token(task))
    if verb == ACTION_COMPLETE:
        return {"action": action_id, "title": _t(lang, "action_complete")}
    if verb == ACTION_SNOOZE:
        hours = snooze_hours_for(task, notification, default_snooze_hours)
        title = _t(lang, "action_snooze", hours=hours)
        return {"action": action_id, "title": title}
    return {"action": action_id, "title": _t(lang, "action_skip")}


def build_notification(
    task: dict[str, Any],
    *,
    notification: dict[str, Any],
    now: datetime,
    lang: str = _DEFAULT_LANG,
    allow_snooze: bool = True,
    allow_skip: bool = True,
    default_snooze_hours: int | None = None,
    window: timedelta = DUE_SOON_WINDOW,
) -> dict[str, Any]:
    """Build the ``notify`` service data for a single task in a *walk* notification.

    *allow_snooze* / *allow_skip* are the integration-wide switches; they default to
    on so a caller that does not care about them (every test that builds one payload)
    need not thread them through. See :func:`actions_for`. *default_snooze_hours* is
    the option of that name, for the text of the Snooze button.
    """
    actions = [
        _action_button(
            v,
            task,
            notification,
            lang=lang,
            default_snooze_hours=default_snooze_hours,
        )
        for v in actions_for(
            task,
            notification["actions"],
            allow_snooze=allow_snooze,
            allow_skip=allow_skip,
        )
    ]
    return {
        "title": str(task.get("name") or "Home Keeper"),
        "message": _overdue_phrase(task, now=now, lang=lang, window=window),
        "data": payload_data(notification, actions=actions),
    }


def build_digest(
    queue: list[dict[str, Any]],
    *,
    notification: dict[str, Any],
    now: datetime,
    lang: str = _DEFAULT_LANG,
) -> dict[str, Any]:
    """Build a single summary ``notify`` payload listing everything due."""
    names = [str(t.get("name") or "?") for t in queue]
    shown = names[:5]
    more = len(names) - len(shown)
    body = "\n".join(_t(lang, "digest_item", name=n) for n in shown)
    if more > 0:
        body += "\n" + _t(lang, "digest_more", more=more)
    count = len(queue)
    return {
        "title": _tn(lang, "digest_title", count, count=count),
        "message": body,
        "data": payload_data(notification),
    }


def build_all_clear(
    notification: dict[str, Any], *, lang: str = _DEFAULT_LANG
) -> dict[str, Any]:
    """The closing notification when a walk empties its queue."""
    return {
        "title": _t(lang, "all_clear_title"),
        "message": _t(lang, "all_clear_message"),
        "data": payload_data(notification),
    }
