"""The single index of every surface an integrator can build on.

Home Keeper's public API is spread across four registries that have no reason to
know about each other: services registered in ``__init__.py``, bus events named in
``const.py`` with payloads built in ``events.py``, device triggers in
``device_trigger.py``, and entity platforms in ``const.PLATFORMS``. Nothing tied
them together, so a surface could be added in one place and forgotten everywhere
else — which is exactly how ``set_task_meter`` shipped registered but absent from
the teardown list that unload used then.

This module is that tie. It declares every surface once; the runtime *consumes* it
(``device_trigger`` builds its maps from :func:`triggers_for`), the generator
``ci/generate_api_docs.py`` renders the Developer Guide reference from it, and
``tests/unit/test_api_surface.py`` fails when the source and the model disagree.

**It declares names and structure only.** Every human-readable string that Home
Assistant already localizes — service and field labels, trigger labels, entity
names, option labels, error messages — is resolved at generation time from
``services.yaml`` / ``strings.json``, so the reference and the Home Assistant UI
read from one source and cannot say different things. Never restate that prose
here. The one exception is :attr:`EventSpec.summary`: a bus event has no Home
Assistant string source, so its one-line "fires when" lives in this table.

Pure, and deliberately *light*: it imports nothing from Home Assistant and
nothing from the integration beyond ``const``, so ``tests/conftest.py`` can load
it alongside the rest of the pure core and ``ci/generate_api_docs.py`` can import
it on a docs runner that has none of the integration's dependencies installed.
"""

from __future__ import annotations

from dataclasses import dataclass

from . import const

# ── Descriptors ──────────────────────────────────────────────────────────────
#
# Every table below is a ``tuple``, never a ``set``. The generator renders them in
# order, so set iteration leaking in here would make the generated page differ
# between runs.


@dataclass(frozen=True, slots=True)
class Field:
    """One key in an event payload or entity attribute map."""

    name: str
    type: str = ""
    """Rendered verbatim (``"str | None"``, ``"list[dict]"``); never parsed."""
    note: str = ""


@dataclass(frozen=True, slots=True)
class ServiceSpec:
    """A ``home_keeper.*`` action.

    ``name`` is the one key shared by the ``hass.services.async_register`` call,
    ``services.yaml`` and ``strings.json``'s ``services`` section — all three are
    checked against it.
    """

    name: str
    admin_only: bool = False
    response: str = "none"
    """``"none"`` | ``"optional"`` | ``"only"``, mirroring ``SupportsResponse``."""


@dataclass(frozen=True, slots=True)
class EventSpec:
    """A bus event Home Keeper fires, or a Home Assistant event it listens for."""

    name: str
    """The ``const`` attribute's *value*, referenced — never a re-typed literal."""
    const_name: str
    """The ``const`` attribute holding it, so the model is pinned to ``const.py``."""
    direction: str
    """``"fired"`` | ``"listened"``."""
    payload: str
    """Which spine in :data:`PAYLOAD_SPINES`, or ``"none"``."""
    summary: str = ""
    """The "fires when" one-liner. Required for every fired event."""
    extra: tuple[Field, ...] = ()
    """Per-event keys merged onto the spine."""
    mirrored: bool = True
    """False for an event that is no trigger and no event type on the event entity:
    a change of memory for the Home Assistant run, not of Home Keeper data."""


@dataclass(frozen=True, slots=True)
class DeviceTriggerSpec:
    """A device-automation trigger wrapping one bus event."""

    type: str
    """Key under ``strings.json`` → ``device_automation.trigger_type``."""
    event: str
    scope: str
    """``"task"`` | ``"asset"`` — which devices offer it."""


@dataclass(frozen=True, slots=True)
class TriggerSpec:
    """A Home Keeper trigger (``trigger: home_keeper.<key>``) over 1 bus event."""

    key: str
    """The bus name without ``home_keeper_``. User automations store it."""
    event: str
    payload: str
    """The payload spine. It decides what a target means for the trigger."""

    @property
    def targeted(self) -> bool:
        """True when the trigger takes a target of tasks, parts or appliances."""
        return self.payload in TRIGGER_TARGET_PAYLOADS


@dataclass(frozen=True, slots=True)
class EntityPlatformSpec:
    """One entity platform and the state attributes its entities expose."""

    platform: str
    translation_keys: tuple[str, ...] = ()
    """Keys under ``strings.json`` → ``entity.<platform>``; empty when the platform
    names its entities with ``_attr_name`` instead."""
    attributes: tuple[Field, ...] = ()


@dataclass(frozen=True, slots=True)
class WebsocketSpec:
    """A panel websocket command.

    Internal: a UI-latency optimization over the equivalent service, never a
    substitute for it (see ``.amazonq/rules/services-and-events.md``). Modelled
    and tested so it can't drift; deliberately not published in the reference.
    """

    type: str
    admin_only: bool = False
    service: str | None = None
    """The ``home_keeper.*`` service it delegates to, when there is one."""


@dataclass(frozen=True, slots=True)
class HttpViewSpec:
    """An HTTP route the integration registers. Internal, like the websocket."""

    name: str
    url: str
    methods: tuple[str, ...]
    requires_auth: bool = True
    admin_methods: tuple[str, ...] = ()
    """The methods that carry ``@require_admin`` (a write is admin-only)."""


@dataclass(frozen=True, slots=True)
class CompanionCapabilitySpec:
    """A ``capabilities`` token of ``register_companion`` that Home Keeper reads."""

    name: str
    services: tuple[str, ...] = ()
    """The services ``<domain>.<name>`` that a companion with the token provides."""
    summary: str = ""
    """What Home Keeper does for a companion with the token."""


@dataclass(frozen=True, slots=True)
class AgentToolSpec:
    """A tool that ``llm.py`` gives to an AI agent, with its input and its reply.

    Instructions of users name the tool and its fields, so a rename is a break.
    """

    name: str
    fields: tuple[str, ...]
    """The input fields."""
    reply: tuple[str, ...]
    """Each key that a reply can have, at each level. Nothing else may go out."""
    writes: bool = False
    mcp_only: bool = False
    """Only an app that is connected over MCP gets it, because it can open a link."""


@dataclass(frozen=True, slots=True)
class OptionSpec:
    """A config-entry option key."""

    key: str
    in_flow: bool
    """Whether the options-flow form renders it (the rest are panel-only)."""


@dataclass(frozen=True, slots=True)
class SurfaceKind:
    """One of Home Assistant's integration surfaces, and Home Keeper's stance on it.

    The point of this table is the rows that say *no*. Listing only what we offer
    can't tell you what we forgot; listing the whole space, with a reason attached
    to every absence, can. Adding a new kind of surface means adding a row here
    first.
    """

    kind: str
    status: str
    """``"published"`` | ``"internal"`` | ``"not_applicable"`` | ``"deferred"``."""
    note: str
    """One sentence. Required."""


STATUSES = ("published", "internal", "not_applicable", "deferred")


# ── AI agent tools ───────────────────────────────────────────────────────────

_AGENT_TASK = (
    "task",
    "appliance",
    "area",
    "due",
    "due_in_days",
    "overdue",
    "last_done",
    "last_done_days_ago",
    "every",
)
_AGENT_STEPS = ("steps_checked", "steps_total")
_AGENT_PART = (
    "part",
    "part_number",
    "last_replaced",
    "stock",
    "unit",
    "reorder_at",
    "low",
)
_AGENT_QUESTION = ("done", "error", "ask_user", "total", "choices")

# Each tool is open to each signed-in user, and to a voice device with no user: it does
# only what such a user can do in the panel.
AGENT_TOOLS: tuple[AgentToolSpec, ...] = (
    AgentToolSpec(
        "home_keeper__find_tasks",
        ("search", "due_within_days"),
        (
            "today",
            "total",
            "tasks",
            "similar_names",
            *_AGENT_TASK,
            *_AGENT_STEPS,
            "steps",
            "step",
            "group",
            "checked",
        ),
    ),
    AgentToolSpec(
        "home_keeper__get_history",
        ("search", "limit"),
        (
            "today",
            "total",
            "history",
            "similar_names",
            "date",
            "days_ago",
            "task",
            "appliance",
            "note",
            *_AGENT_STEPS,
        ),
    ),
    AgentToolSpec(
        "home_keeper__find_appliances",
        ("search",),
        (
            "today",
            "total",
            "appliances",
            "similar_names",
            "appliance",
            "brand",
            "model",
            "task_count",
            "overdue_count",
            "part_count",
            "parts",
            "dates",
            "note",
            "documents",
            *_AGENT_PART,
        ),
    ),
    AgentToolSpec(
        "home_keeper__list_low_stock",
        (),
        ("total", "parts", "appliance", *_AGENT_PART),
    ),
    AgentToolSpec(
        "home_keeper__complete_task",
        ("task", "task_id", "note"),
        (
            *_AGENT_QUESTION,
            "already_done",
            "task_id",
            *_AGENT_TASK,
            "steps_total",
            "steps_open",
            "open_steps",
            "step",
            "group",
        ),
        writes=True,
    ),
    AgentToolSpec(
        "home_keeper__check_step",
        ("step", "step_id", "task", "task_id", "checked"),
        (
            *_AGENT_QUESTION,
            "already_done",
            "step",
            "checked",
            "group",
            "step_id",
            "task_id",
            *_AGENT_TASK,
            *_AGENT_STEPS,
        ),
        writes=True,
    ),
    AgentToolSpec(
        "home_keeper__create_task",
        (
            "name",
            "due",
            "every",
            "unit",
            "note",
            "appliance",
            "appliance_id",
            "create_anyway",
        ),
        (
            *_AGENT_QUESTION,
            "disabled",
            "appliance_id",
            "brand",
            "model",
            *_AGENT_TASK,
        ),
        writes=True,
    ),
    AgentToolSpec(
        "home_keeper__search_documents",
        ("question", "appliance", "appliance_id"),
        (
            *_AGENT_QUESTION,
            "appliance",
            "passages",
            "document",
            "page",
            "text",
            "not_read",
            "reason",
            "documents",
        ),
    ),
    AgentToolSpec(
        "home_keeper__get_document_link",
        ("appliance", "appliance_id", "document"),
        (
            *_AGENT_QUESTION,
            "appliance",
            "documents",
            "document",
            "file_name",
            "type",
            "size_bytes",
            "links",
            "this_connection",
            "external",
            "internal",
            "website",
            "valid_minutes",
            "other_documents",
        ),
        mcp_only=True,
    ),
)


# ── Services ─────────────────────────────────────────────────────────────────

SERVICES: tuple[ServiceSpec, ...] = (
    ServiceSpec("add_task", response="optional"),
    ServiceSpec("update_task"),
    ServiceSpec("delete_task"),
    ServiceSpec("delete_orphaned_tasks", admin_only=True, response="optional"),
    ServiceSpec("complete_task"),
    ServiceSpec("update_completion"),
    ServiceSpec("delete_completion"),
    ServiceSpec("move_completion"),
    ServiceSpec("delete_archived_completion", admin_only=True),
    ServiceSpec("trigger_task"),
    ServiceSpec("set_task_meter"),
    ServiceSpec("snooze_task"),
    ServiceSpec("skip_task"),
    ServiceSpec("check_step"),
    ServiceSpec("set_due_today"),
    ServiceSpec("move_occurrence"),
    ServiceSpec("update_skip"),
    ServiceSpec("delete_skip"),
    ServiceSpec("move_skip"),
    ServiceSpec("set_task_consumable"),
    ServiceSpec("notify", response="optional"),
    ServiceSpec("list_tasks", response="only"),
    ServiceSpec("list_profiles", response="only"),
    ServiceSpec("add_asset", admin_only=True),
    ServiceSpec("update_asset", admin_only=True),
    ServiceSpec("update_managed_asset", admin_only=True),
    ServiceSpec("delete_asset", admin_only=True),
    ServiceSpec("archive_asset", admin_only=True),
    ServiceSpec("restore_asset", admin_only=True),
    ServiceSpec("list_assets", response="only"),
    ServiceSpec("adjust_part_stock", admin_only=True, response="optional"),
    ServiceSpec("remove_part_file", admin_only=True),
    ServiceSpec("add_asset_document", admin_only=True),
    ServiceSpec("remove_asset_document", admin_only=True),
    ServiceSpec("update_asset_document", admin_only=True),
    ServiceSpec("sign_document_url", response="only"),
    ServiceSpec("sign_part_file_url", response="only"),
    ServiceSpec("remove_task_photo"),
    ServiceSpec("set_task_photo_cover"),
    ServiceSpec("sign_task_photo_url", response="only"),
    ServiceSpec("export_appliance_report", admin_only=True, response="only"),
    ServiceSpec("export_data", admin_only=True, response="only"),
    ServiceSpec("import_data", admin_only=True, response="only"),
    ServiceSpec("set_options", admin_only=True),
    ServiceSpec("register_companion", admin_only=True, response="optional"),
    ServiceSpec("register_presets", admin_only=True, response="optional"),
    ServiceSpec("unregister_presets", admin_only=True),
    ServiceSpec("list_companions", response="only"),
    ServiceSpec("add_declarative_companion", admin_only=True, response="only"),
    ServiceSpec("update_declarative_companion", admin_only=True, response="only"),
    ServiceSpec("delete_declarative_companion", admin_only=True),
    ServiceSpec("list_declarative_companions", response="only"),
)

SERVICE_NAMES: tuple[str, ...] = tuple(spec.name for spec in SERVICES)
"""Every registered service name, in registration order.

``__init__.async_setup`` registers the services once per Home Assistant run and
nothing removes them (B02-1), so no runtime code iterates this. The unit and the
integration tests of the API surface compare the registered services to it. Never
write a second hand-written list of service names: a list nobody derives is a
list somebody forgets, which is how ``set_task_meter`` once went unremoved.
"""


# ── Event payloads ───────────────────────────────────────────────────────────
#
# One entry per builder in ``events.py``. ``test_api_surface`` probes those
# builders and compares key order against these tuples, so a field added to a
# payload without being described here fails rather than shipping undocumented.

PAYLOAD_SPINES: dict[str, tuple[Field, ...]] = {
    "task": (
        Field("task_id", "str"),
        Field("name", "str"),
        Field(
            "device_id",
            "str | None",
            "the task's registry device id, or None when it's a standalone task "
            "(its entities then live on a self-owned device)",
        ),
        Field("area_id", "str | None"),
        Field(
            "recurrence_type",
            "str",
            "floating / fixed / one-off / triggered / sensor / use",
        ),
        Field(
            "next_due",
            "str | None",
            "ISO; None for a dormant triggered/sensor task or a completed one-off",
        ),
        Field("enabled", "bool"),
        Field(
            "labels",
            "list[str]",
            "HA label-registry ids attached to the task (empty when none)",
        ),
        Field("source", "dict | None", "opaque provenance, echoed verbatim"),
        Field("managed_by", "dict | None", "well-known ownership block, or None"),
        Field(
            "task_chips",
            "list[dict]",
            "integration-provided metadata chips; each has label, optional icon "
            "(mdi: name) and optional url (http(s)://)",
        ),
        Field(
            "tag_id",
            "str | None",
            "the HA tag whose scan completes the task, or None when none is linked",
        ),
        Field(
            "active_season",
            "list[dict] | None",
            "the date ranges the task is scheduled in, each a "
            '{"start": "MM-DD", "end": "MM-DD"} window, or None when it runs all year',
        ),
        Field(
            "entity_id",
            "str | None",
            "the Home Keeper to-do list entity, so the logbook shows the event on it, "
            "or None before the entity is registered",
        ),
    ),
    "stock": (
        Field("asset_id", "str"),
        Field("asset_name", "str"),
        Field("device_id", "str | None"),
        Field("part_id", "str"),
        Field("part_name", "str"),
        Field("part_number", "str"),
        Field("vendor", "str"),
        Field("stock", "float", "on-hand quantity; can be fractional"),
        Field("reorder_at", "float", "the low-stock threshold"),
        Field(
            "unit",
            "str",
            'what the part counts itself in ("ml", "bottles"), or "" for whole spares',
        ),
        Field("source", "dict | None", "the appliance's opaque provenance"),
        Field("managed_by", "dict | None", "the appliance's ownership block, or None"),
    ),
    "asset": (
        Field("asset_id", "str"),
        Field("asset_name", "str"),
        Field(
            "device_id",
            "str | None",
            "None until a virtual appliance's device is provisioned",
        ),
        Field("source", "dict | None", "opaque provenance, echoed verbatim"),
        Field("managed_by", "dict | None", "well-known ownership block, or None"),
    ),
    "companion": (
        Field("domain", "str"),
        Field("name", "str"),
        Field("status", "str", "connected / suggested"),
        Field(
            "config_entry_id",
            "str | None",
            "the companion's config entry, for a connected companion",
        ),
        Field(
            "upstream_domain",
            "str | None",
            "the detected upstream, for a catalog-suggested glue",
        ),
    ),
    "declarative_companion": (
        Field("spec_id", "str"),
        Field("name", "str"),
        Field("enabled", "bool"),
        Field(
            "preset_id",
            "str | None",
            "the bundled preset the declarative companion was seeded from, or None for "
            "one written by hand",
        ),
    ),
    "presets": (
        Field("domain", "str", "the companion that registered the presets"),
        Field(
            "preset_ids",
            "list[str]",
            "the ids, as <companion domain>/<preset id>: the new set for a "
            "registration, the removed set for a removal",
        ),
    ),
    "data_transfer": (
        Field("kind", "str", "data (a YAML document) / bundle (a zip file)"),
        Field(
            "sections",
            "dict",
            "a count for each section: the number of records in an export; "
            "created / updated in an import, and for a companion section the counts "
            "that the companion returned",
        ),
    ),
}

_MATCH_COUNT = Field(
    "match_count",
    "int",
    "present once the reconciler has run: how many entities the declarative "
    "companion selects",
)


_CHANGED_FIELDS = Field(
    "changed_fields", "list[str]", "which stored fields actually changed"
)


# ── Events ───────────────────────────────────────────────────────────────────
#
# ``summary`` is the "fires when" line the Developer Guide renders. It lives here
# rather than in docs/EVENTS.md because that table and this list were two
# hand-maintained copies of one fact; EVENTS.md now carries the semantics prose
# (edge-triggering, startup baselining, worked automations) and nothing else.

EVENTS: tuple[EventSpec, ...] = (
    EventSpec(
        const.EVENT_TASK_CREATED,
        "EVENT_TASK_CREATED",
        "fired",
        "task",
        "a task is created, from the panel, a service, a contributing integration, "
        "or as a wear-part task generated from an appliance",
    ),
    EventSpec(
        const.EVENT_TASK_UPDATED,
        "EVENT_TASK_UPDATED",
        "fired",
        "task",
        "a task actually changes, including a photo added, removed or made the cover",
        extra=(_CHANGED_FIELDS,),
    ),
    EventSpec(
        const.EVENT_TASK_DELETED,
        "EVENT_TASK_DELETED",
        "fired",
        "task",
        "a task is removed, directly or because its appliance or part was",
    ),
    EventSpec(
        const.EVENT_TASK_COMPLETED,
        "EVENT_TASK_COMPLETED",
        "fired",
        "task",
        "a task is completed from any surface: the to-do checkbox, a device button, "
        "a tag scan, or complete_task",
        extra=(
            Field("completed_at", "str", "ISO completion time"),
            Field("origin", "str | None", "the opaque caller marker"),
            Field("note", "str", "present only when the completion recorded one"),
            Field("cost", "float", "present only when the completion recorded one"),
            Field("photo", "str", "present only when the completion recorded one"),
            Field("who", "str", "present only when the completion recorded one"),
            Field(
                "reading",
                "float",
                "the bound sensor's value, captured for a usage/threshold sensor task",
            ),
        ),
    ),
    EventSpec(
        const.EVENT_TASK_UNCOMPLETED,
        "EVENT_TASK_UNCOMPLETED",
        "fired",
        "task",
        "a completion is undone and next_due is re-derived; undoing a timestamp that "
        "isn't in the history changes nothing and fires nothing",
        extra=(
            Field("ts", "str", "the removed completion's timestamp"),
            Field("origin", "str | None", "the marker the caller passed"),
        ),
    ),
    EventSpec(
        const.EVENT_TASK_COMPLETION_UPDATED,
        "EVENT_TASK_COMPLETION_UPDATED",
        "fired",
        "task",
        "a recorded completion's detail is edited after the fact; the schedule is "
        "untouched",
        extra=(
            Field("ts", "str", "the edited completion's timestamp"),
            Field(
                "meter_baseline",
                "float",
                "present when the edit re-anchored a usage task's meter",
            ),
        ),
    ),
    EventSpec(
        const.EVENT_TASK_TRIGGERED,
        "EVENT_TASK_TRIGGERED",
        "fired",
        "task",
        "a condition-driven or sensor-based task is armed, moving from dormant to "
        "due-now",
    ),
    EventSpec(
        const.EVENT_TASK_SNOOZED,
        "EVENT_TASK_SNOOZED",
        "fired",
        "task",
        "a task's due date is deferred without recording a completion; only next_due "
        "moves, the recurrence is untouched",
        extra=(
            Field("snoozed_until", "str", "the new due date, ISO"),
            Field("origin", "str | None", "the marker the caller passed"),
        ),
    ),
    EventSpec(
        const.EVENT_TASK_SKIPPED,
        "EVENT_TASK_SKIPPED",
        "fired",
        "task",
        "a task is advanced to its next occurrence without recording a completion; "
        "the skip itself is logged, and a usage task's meter is reset",
        extra=(
            Field("ts", "str", "the skip's timestamp, its identity in the skip log"),
            Field("origin", "str | None", "the marker the caller passed"),
        ),
    ),
    EventSpec(
        const.EVENT_TASK_STEP_CHECKED,
        "EVENT_TASK_STEP_CHECKED",
        "fired",
        "task",
        "a step of a task is checked off, or its check is cleared; Done and Skip clear "
        "all steps with only their own event",
        extra=(
            Field("step_id", "str"),
            Field("step_text", "str"),
            Field("done", "bool", "the new value of the step"),
            Field("steps_done", "int", "how many of the steps that count are now done"),
            Field(
                "steps_total", "int", "how many steps count: those with no sub-steps"
            ),
            Field("origin", "str | None", "the marker the caller passed"),
        ),
    ),
    EventSpec(
        const.EVENT_TASK_DUE_TODAY_SET,
        "EVENT_TASK_DUE_TODAY_SET",
        "fired",
        "task",
        "a task's due date is moved to now without recording a completion; only "
        "next_due moves, the recurrence is untouched — the mirror of a snooze",
        extra=(Field("origin", "str | None", "the marker the caller passed"),),
    ),
    EventSpec(
        const.EVENT_TASK_OCCURRENCE_MOVED,
        "EVENT_TASK_OCCURRENCE_MOVED",
        "fired",
        "task",
        "one date of a fixed task's schedule moves, or a move is undone; the other "
        "dates of the schedule do not change",
        extra=(
            Field("occurrence", "str", "the date on the rule that moved, ISO"),
            Field(
                "to",
                "str",
                "where the date is now, ISO; equal to occurrence "
                "when the move is undone",
            ),
            Field(
                "previous_to",
                "str | None",
                "where the date was before this call, or null when it was not moved",
            ),
            Field("origin", "str | None", "the marker the caller passed"),
        ),
    ),
    EventSpec(
        const.EVENT_TASK_SKIP_UPDATED,
        "EVENT_TASK_SKIP_UPDATED",
        "fired",
        "task",
        "a recorded skip's detail or date is edited after the fact; the schedule is "
        "untouched",
        extra=(
            Field("ts", "str", "the edited skip's timestamp (before a move)"),
            Field(
                "meter_baseline",
                "float",
                "present when the edit re-anchored a usage task's meter",
            ),
        ),
    ),
    EventSpec(
        const.EVENT_TASK_SKIP_REMOVED,
        "EVENT_TASK_SKIP_REMOVED",
        "fired",
        "task",
        "a recorded skip is undone; a usage task's meter returns to the baseline the "
        "skip replaced",
        extra=(Field("ts", "str", "the removed skip's timestamp"),),
    ),
    EventSpec(
        const.EVENT_TASK_OVERDUE,
        "EVENT_TASK_OVERDUE",
        "fired",
        "task",
        "a task passes its due date, at most once per due date while HA runs",
        extra=(Field("days_overdue", "int"),),
    ),
    EventSpec(
        const.EVENT_TASK_DUE_SOON,
        "EVENT_TASK_DUE_SOON",
        "fired",
        "task",
        "a task enters the three-day due-soon window, at most once per due date",
        extra=(Field("due_in_hours", "float"),),
    ),
    EventSpec(
        const.EVENT_TASK_OVERDUE_RESOLVED,
        "EVENT_TASK_OVERDUE_RESOLVED",
        "fired",
        "task",
        "a task that announced overdue is no longer overdue: completed, skipped, "
        "snoozed, moved, disabled or cleared by its sensor; once per overdue event",
        extra=(
            Field("overdue_since", "str", "the due date that went overdue"),
            Field("days_overdue", "int", "whole days from that date to the end"),
        ),
    ),
    EventSpec(
        const.EVENT_PART_LOW_STOCK,
        "EVENT_PART_LOW_STOCK",
        "fired",
        "stock",
        "a part's on-hand stock crosses down to its reorder threshold",
    ),
    EventSpec(
        const.EVENT_PART_OUT_OF_STOCK,
        "EVENT_PART_OUT_OF_STOCK",
        "fired",
        "stock",
        "a part's stock reaches zero; this wins over low stock on a single step",
    ),
    EventSpec(
        const.EVENT_PART_RESTOCKED,
        "EVENT_PART_RESTOCKED",
        "fired",
        "stock",
        "a part's stock rises back above its reorder threshold",
    ),
    EventSpec(
        const.EVENT_ASSET_CREATED,
        "EVENT_ASSET_CREATED",
        "fired",
        "asset",
        "an appliance is created",
    ),
    EventSpec(
        const.EVENT_ASSET_UPDATED,
        "EVENT_ASSET_UPDATED",
        "fired",
        "asset",
        "an appliance changes, including its documents, parts and archived history",
        extra=(_CHANGED_FIELDS,),
    ),
    EventSpec(
        const.EVENT_ASSET_DELETED,
        "EVENT_ASSET_DELETED",
        "fired",
        "asset",
        "an appliance is removed",
    ),
    EventSpec(
        const.EVENT_ASSET_ARCHIVED,
        "EVENT_ASSET_ARCHIVED",
        "fired",
        "asset",
        "an appliance is archived, hiding it without deleting its data",
    ),
    EventSpec(
        const.EVENT_ASSET_RESTORED,
        "EVENT_ASSET_RESTORED",
        "fired",
        "asset",
        "an archived appliance is restored",
    ),
    EventSpec(
        const.EVENT_COMPANION_CONNECTED,
        "EVENT_COMPANION_CONNECTED",
        "fired",
        "companion",
        "a companion integration newly becomes connected, by self-registering or by "
        "a known glue being detected installed",
    ),
    EventSpec(
        const.EVENT_COMPANION_SUGGESTED,
        "EVENT_COMPANION_SUGGESTED",
        "fired",
        "companion",
        "a curated upstream is newly detected installed while its glue isn't",
    ),
    EventSpec(
        const.EVENT_DECLARATIVE_COMPANION_ADDED,
        "EVENT_DECLARATIVE_COMPANION_ADDED",
        "fired",
        "declarative_companion",
        "a declarative companion is created; the tasks it materializes fire the "
        "ordinary task events on their own",
        extra=(_MATCH_COUNT,),
    ),
    EventSpec(
        const.EVENT_DECLARATIVE_COMPANION_UPDATED,
        "EVENT_DECLARATIVE_COMPANION_UPDATED",
        "fired",
        "declarative_companion",
        "a declarative companion changes",
        extra=(_MATCH_COUNT,),
    ),
    EventSpec(
        const.EVENT_DECLARATIVE_COMPANION_REMOVED,
        "EVENT_DECLARATIVE_COMPANION_REMOVED",
        "fired",
        "declarative_companion",
        "a declarative companion is deleted, along with every task it materialized",
        extra=(_MATCH_COUNT,),
    ),
    EventSpec(
        const.EVENT_PRESETS_REGISTERED,
        "EVENT_PRESETS_REGISTERED",
        "fired",
        "presets",
        "register_presets changes the set of presets of a companion, after Home "
        "Assistant has started",
        mirrored=False,
    ),
    EventSpec(
        const.EVENT_PRESETS_REMOVED,
        "EVENT_PRESETS_REMOVED",
        "fired",
        "presets",
        "unregister_presets removes the presets of a companion, or its last config "
        "entry unloads, after Home Assistant has started",
        mirrored=False,
    ),
    EventSpec(
        const.EVENT_DATA_EXPORTED,
        "EVENT_DATA_EXPORTED",
        "fired",
        "data_transfer",
        "export_data, its websocket twin or the bundle download writes an export, "
        "with the companion sections in it",
    ),
    EventSpec(
        const.EVENT_DATA_IMPORTED,
        "EVENT_DATA_IMPORTED",
        "fired",
        "data_transfer",
        "an import is applied; a dry run fires nothing. The records it writes also "
        "fire their own created and updated events",
    ),
    EventSpec(
        const.EVENT_REGISTER_COMPANIONS,
        "EVENT_REGISTER_COMPANIONS",
        "fired",
        "none",
        "Home Keeper has set up and asks companions to re-announce themselves by "
        "calling register_companion; carries no payload",
    ),
    EventSpec(
        const.EVENT_HA_TAG_SCANNED,
        "EVENT_HA_TAG_SCANNED",
        "listened",
        "none",
        "Home Assistant's own tag integration fired a scan; Home Keeper completes "
        "the task bound to that tag_id",
    ),
)


# ── Device triggers ──────────────────────────────────────────────────────────

DEVICE_TRIGGERS: tuple[DeviceTriggerSpec, ...] = (
    DeviceTriggerSpec("task_completed", const.EVENT_TASK_COMPLETED, "task"),
    DeviceTriggerSpec("task_overdue", const.EVENT_TASK_OVERDUE, "task"),
    DeviceTriggerSpec("task_due_soon", const.EVENT_TASK_DUE_SOON, "task"),
    DeviceTriggerSpec("task_created", const.EVENT_TASK_CREATED, "task"),
    DeviceTriggerSpec("task_updated", const.EVENT_TASK_UPDATED, "task"),
    DeviceTriggerSpec("task_snoozed", const.EVENT_TASK_SNOOZED, "task"),
    DeviceTriggerSpec("task_skipped", const.EVENT_TASK_SKIPPED, "task"),
    DeviceTriggerSpec("part_low_stock", const.EVENT_PART_LOW_STOCK, "asset"),
    DeviceTriggerSpec("part_out_of_stock", const.EVENT_PART_OUT_OF_STOCK, "asset"),
    DeviceTriggerSpec("part_restocked", const.EVENT_PART_RESTOCKED, "asset"),
)


# ── Entity platforms ─────────────────────────────────────────────────────────
#
# ``todo`` and ``calendar`` are singletons on the service device. Each has a
# translated name in the ``strings.json`` entity section.

ENTITY_PLATFORMS: tuple[EntityPlatformSpec, ...] = (
    EntityPlatformSpec("todo", ("tasks",)),
    EntityPlatformSpec("calendar", ("upcoming_tasks",)),
    EntityPlatformSpec("button", ("mark_done",)),
    EntityPlatformSpec(
        "sensor",
        (
            "next_due",
            "all_tasks",
            "profile_tasks",
            "spend_window",
            "spend_all",
            "purchases_total",
        ),
        attributes=(
            Field("task_id", "str", "next-due sensor"),
            Field("task_name", "str", "next-due sensor"),
            Field("recurrence_type", "str"),
            Field("last_completed", "str | None", "ISO"),
            Field("completions_count", "int"),
            Field(
                "last_completion_*",
                "str | float",
                "one key per recorded detail on the latest completion: "
                "last_completion_note / _cost / _photo / _who / _reading",
            ),
            Field(
                "usage_*",
                "float | str",
                "meter progress on a usage sensor task: usage_target, usage_unit, "
                "usage_baseline, usage_consumed, usage_remaining, usage_percent, "
                "plus backstop_due; and the usage between past completions as "
                "usage_last_interval, usage_avg_interval, usage_min_interval and "
                "usage_max_interval, once two completions carry a reading; absent "
                "on every other task",
            ),
            Field(
                "total",
                "int",
                "count sensors; every active scheduled task the profile scopes to, "
                "whatever its status tier",
            ),
            Field("overdue", "int", "count sensors"),
            Field(
                "due_soon",
                "int",
                "count sensors; due within the three-day window and not yet "
                "overdue, so a due-soon profile's state is overdue + due_soon",
            ),
            Field(
                "due_today",
                "int",
                "count sensors; next_due falls on today's local calendar date",
            ),
            Field(
                "next_due",
                "str | None",
                "count sensors; ISO, the earliest task in the profile's scope",
            ),
            Field("next_task_name", "str | None", "count sensors"),
            Field("next_task_id", "str | None", "count sensors"),
            Field(
                "most_overdue_days",
                "float | None",
                "count sensors; days past due for the most overdue task, to one "
                "decimal place; absent value when nothing is overdue",
            ),
            Field(
                "count",
                "int",
                "cost sensors; the completions with a cost in the total, or the "
                "appliances with a purchase cost",
            ),
            Field(
                "first",
                "str | None",
                "all-time spend sensor; ISO, the oldest completion with a cost",
            ),
        ),
    ),
    EntityPlatformSpec(
        "binary_sensor",
        ("overdue", "part_low_stock"),
        attributes=(
            Field("task_id", "str", "overdue sensor"),
            Field("due_soon", "bool", "overdue sensor; within the three-day window"),
            Field("next_due", "str | None", "overdue sensor; ISO"),
            Field("asset_id", "str", "part low-stock sensor"),
            Field("part_id", "str", "part low-stock sensor"),
            Field("stock", "float", "part low-stock sensor"),
            Field("reorder_at", "float", "part low-stock sensor"),
            Field("unit", "str", "part low-stock sensor"),
        ),
    ),
    EntityPlatformSpec(
        "event",
        ("home_keeper_events",),
        attributes=(
            Field(
                "event_type",
                "str",
                "the bus event name without the home_keeper_ prefix, for example "
                "task_completed",
            ),
            Field(
                "*",
                "",
                "the bus event payload, without the keys in "
                "EVENT_ENTITY_DROPPED_FIELDS",
            ),
        ),
    ),
    EntityPlatformSpec(
        "number",
        ("part_spares",),
        attributes=(
            Field("asset_id", "str"),
            Field("part_id", "str"),
            Field("reorder_at", "float | None", "the low-stock threshold, if set"),
            Field(
                "restock_quantity",
                "float | None",
                "what a Buy task adds when it is ticked, if set",
            ),
            Field("status", "str", "ok, low, out or untracked"),
        ),
    ),
)


# ── Internal surfaces (modelled and tested, not published) ───────────────────

WEBSOCKET_COMMANDS: tuple[WebsocketSpec, ...] = (
    # Read-only: a message with no data after each change, so an open page loads again.
    WebsocketSpec("home_keeper/subscribe"),
    WebsocketSpec("home_keeper/get_tasks", service="list_tasks"),
    WebsocketSpec("home_keeper/add_task", service="add_task"),
    WebsocketSpec("home_keeper/update_task", service="update_task"),
    WebsocketSpec("home_keeper/delete_task", service="delete_task"),
    WebsocketSpec(
        "home_keeper/delete_orphaned_tasks",
        admin_only=True,
        service="delete_orphaned_tasks",
    ),
    WebsocketSpec("home_keeper/set_task_consumable", service="set_task_consumable"),
    WebsocketSpec("home_keeper/complete_task", service="complete_task"),
    WebsocketSpec("home_keeper/update_completion", service="update_completion"),
    WebsocketSpec("home_keeper/move_completion", service="move_completion"),
    WebsocketSpec("home_keeper/delete_completion", service="delete_completion"),
    WebsocketSpec("home_keeper/snooze_task", service="snooze_task"),
    WebsocketSpec("home_keeper/skip_task", service="skip_task"),
    WebsocketSpec("home_keeper/check_step", service="check_step"),
    WebsocketSpec("home_keeper/set_due_today", service="set_due_today"),
    WebsocketSpec("home_keeper/move_occurrence", service="move_occurrence"),
    # Read-only: the next dates of a stored or draft fixed schedule, for the form
    # preview, the panel's Upcoming block and the card's "A later date" list.
    WebsocketSpec("home_keeper/upcoming_occurrences"),
    WebsocketSpec("home_keeper/update_skip", service="update_skip"),
    WebsocketSpec("home_keeper/move_skip", service="move_skip"),
    WebsocketSpec("home_keeper/delete_skip", service="delete_skip"),
    WebsocketSpec(
        "home_keeper/delete_archived_completion",
        admin_only=True,
        service="delete_archived_completion",
    ),
    WebsocketSpec("home_keeper/get_assets", service="list_assets"),
    WebsocketSpec("home_keeper/add_asset", admin_only=True, service="add_asset"),
    WebsocketSpec("home_keeper/update_asset", admin_only=True, service="update_asset"),
    WebsocketSpec("home_keeper/delete_asset", admin_only=True, service="delete_asset"),
    WebsocketSpec(
        "home_keeper/archive_asset", admin_only=True, service="archive_asset"
    ),
    WebsocketSpec(
        "home_keeper/restore_asset", admin_only=True, service="restore_asset"
    ),
    WebsocketSpec(
        "home_keeper/adjust_part_stock", admin_only=True, service="adjust_part_stock"
    ),
    WebsocketSpec(
        "home_keeper/add_asset_document", admin_only=True, service="add_asset_document"
    ),
    WebsocketSpec(
        "home_keeper/remove_asset_document",
        admin_only=True,
        service="remove_asset_document",
    ),
    WebsocketSpec(
        "home_keeper/update_asset_document",
        admin_only=True,
        service="update_asset_document",
    ),
    WebsocketSpec("home_keeper/sign_document_url", service="sign_document_url"),
    WebsocketSpec(
        "home_keeper/remove_part_file", admin_only=True, service="remove_part_file"
    ),
    WebsocketSpec("home_keeper/sign_part_file_url", service="sign_part_file_url"),
    WebsocketSpec("home_keeper/remove_task_photo", service="remove_task_photo"),
    WebsocketSpec("home_keeper/set_task_photo_cover", service="set_task_photo_cover"),
    # Signs a list, so the task list signs every cover in one round trip.
    WebsocketSpec("home_keeper/sign_task_photo_urls", service="sign_task_photo_url"),
    WebsocketSpec(
        "home_keeper/export_appliance_report",
        admin_only=True,
        service="export_appliance_report",
    ),
    WebsocketSpec("home_keeper/export_data", admin_only=True, service="export_data"),
    WebsocketSpec("home_keeper/import_data", admin_only=True, service="import_data"),
    WebsocketSpec("home_keeper/get_options"),
    # The panel's spend totals and records (#460). A read with no service twin, as
    # ``get_options``: the cost sensors give the same totals to automations.
    WebsocketSpec("home_keeper/get_spend"),
    WebsocketSpec("home_keeper/set_options", admin_only=True, service="set_options"),
    WebsocketSpec("home_keeper/get_companions", service="list_companions"),
    # The companion panel tabs. It has no service twin, because a tab is not data:
    # a companion registers it in process (``panel_tabs.async_register_panel_tab``).
    # Admin-only, because a tab is code that runs in the panel with the admin's session.
    WebsocketSpec("home_keeper/get_panel_tabs", admin_only=True),
    WebsocketSpec("home_keeper/get_profiles", service="list_profiles"),
    WebsocketSpec(
        "home_keeper/list_declarative_companions",
        service="list_declarative_companions",
    ),
    WebsocketSpec(
        "home_keeper/add_declarative_companion",
        admin_only=True,
        service="add_declarative_companion",
    ),
    WebsocketSpec(
        "home_keeper/update_declarative_companion",
        admin_only=True,
        service="update_declarative_companion",
    ),
    WebsocketSpec(
        "home_keeper/delete_declarative_companion",
        admin_only=True,
        service="delete_declarative_companion",
    ),
    # A dry-run expansion of a draft declarative companion. It writes nothing, but it
    # renders the draft's Jinja — the task name, the notes and, since 0.25, the
    # trigger — so it is admin-only like the commands that save one. See the docstring
    # on ``websocket_api.ws_preview_declarative_companion``.
    WebsocketSpec("home_keeper/preview_declarative_companion", admin_only=True),
    # Read-only helpers for the panel's Add dialog: the bundled presets, and the
    # integrations that have a config entry. Neither reads caller-supplied input.
    # The preset list carries a match count per preset for the Tasks-tab
    # suggestions; a count names no entity, so it stays open like the list.
    WebsocketSpec("home_keeper/list_declarative_presets"),
    WebsocketSpec("home_keeper/installed_integrations"),
    # The entity keys of one integration, for the dialog's key list. It names every
    # entity of that integration, so it is admin-only like the preview.
    WebsocketSpec("home_keeper/list_entity_keys", admin_only=True),
)

HTTP_VIEWS: tuple[HttpViewSpec, ...] = (
    HttpViewSpec(
        "api:home_keeper:document",
        const.DOCUMENT_URL_PREFIX + "/{asset_id}/{document_id}",
        ("GET", "POST"),
        admin_methods=("POST",),
    ),
    HttpViewSpec(
        "api:home_keeper:part_document",
        const.PART_FILE_URL_PREFIX + "/{asset_id}/{part_id}",
        ("GET", "POST"),
        admin_methods=("POST",),
    ),
    HttpViewSpec(
        "api:home_keeper:task_photo",
        const.TASK_PHOTO_URL_PREFIX + "/{task_id}/{photo_id}",
        ("GET", "POST"),
    ),
    # The bundle download and the import upload (``transfer_http.py``). Admin-only,
    # like the export_data and import_data services they share their code with.
    HttpViewSpec(
        "api:home_keeper:export_bundle",
        const.BUNDLE_EXPORT_URL,
        ("GET",),
        admin_methods=("GET",),
    ),
    HttpViewSpec(
        "api:home_keeper:import_upload",
        const.IMPORT_UPLOAD_URL,
        ("POST",),
        admin_methods=("POST",),
    ),
)


# ── Companion capabilities ───────────────────────────────────────────────────
#
# The tokens that a companion can put in ``capabilities`` of ``register_companion``
# and that change what Home Keeper does with it. Any other token is stored and shown,
# and changes nothing.

COMPANION_CAPABILITIES: tuple[CompanionCapabilitySpec, ...] = (
    CompanionCapabilitySpec(
        const.COMPANION_CAPABILITY_IMPORT_EXPORT,
        services=("export_data", "import_data"),
        summary="the companion's data is a top-level section of the Home Keeper "
        "export, keyed by its domain; Home Keeper calls <domain>.export_data and "
        "<domain>.import_data (admin-only, with a response) with the caller's "
        "context, and a bundle passes files_dir",
    ),
)


# ── Config entry options ─────────────────────────────────────────────────────
#
# ``options._empty_options()`` stays the one definition of which keys exist, and
# ``options.FLOW_OPTIONS`` of which the form renders; these are pinned to both by
# ``test_options_match_the_options_module``. They are restated rather than derived
# on purpose: importing ``options`` for two tuples of strings would pull in the
# whole normalization chain (``notifications`` → Babel), and this module has to
# stay importable by tooling — ``ci/generate_api_docs.py`` on a docs runner — that
# has none of the integration's dependencies installed. See
# ``test_api_surface_imports_stay_light``.

OPTIONS: tuple[OptionSpec, ...] = (
    OptionSpec(const.OPTION_SYNC_PROBLEM_SENSORS, in_flow=True),
    OptionSpec(const.OPTION_ALLOW_SNOOZE, in_flow=False),
    OptionSpec(const.OPTION_ALLOW_SKIP, in_flow=False),
    OptionSpec(const.OPTION_ALLOW_DUE_TODAY, in_flow=False),
    OptionSpec(const.OPTION_TASK_DEVICE_ENTITIES, in_flow=False),
    OptionSpec(const.OPTION_AI_READ_DOCUMENTS, in_flow=False),
    OptionSpec(const.OPTION_DUE_TIME_MODE, in_flow=True),
    OptionSpec(const.OPTION_DUE_TIME, in_flow=True),
    OptionSpec(const.OPTION_ONE_OFF_RETENTION_DAYS, in_flow=True),
    OptionSpec(const.OPTION_SHOPPING_LIST_ENTITY, in_flow=True),
    OptionSpec(const.OPTION_SHOPPING_LINE_STYLE, in_flow=True),
    OptionSpec(const.OPTION_PROFILES, in_flow=False),
    OptionSpec(const.OPTION_NOTIFICATIONS, in_flow=False),
    OptionSpec(const.OPTION_PROBLEM_SENSOR_EXCLUDE_ENTITIES, in_flow=True),
    OptionSpec(const.OPTION_PROBLEM_SENSOR_EXCLUDE_DEVICES, in_flow=True),
    OptionSpec(const.OPTION_PROBLEM_SENSOR_EXCLUDE_AREAS, in_flow=True),
    OptionSpec(const.OPTION_PROBLEM_SENSOR_EXCLUDE_LABELS, in_flow=True),
    OptionSpec(const.OPTION_DISMISSED_COMPANIONS, in_flow=False),
    OptionSpec(const.OPTION_HIDDEN_PANEL_TABS, in_flow=False),
    OptionSpec(const.OPTION_COST_WINDOWS, in_flow=False),
    OptionSpec(const.OPTION_COST_SUMMARY_PANEL, in_flow=False),
)


# ── Surface coverage ─────────────────────────────────────────────────────────

SURFACE_KINDS: tuple[SurfaceKind, ...] = (
    SurfaceKind(
        "Actions (services)",
        "published",
        "Every operation that mutates or exports Home Keeper data ships as a "
        "`home_keeper.*` service — the interoperability contract.",
    ),
    SurfaceKind(
        "Bus events",
        "published",
        "Every observable state change fires a `home_keeper_<noun>_<verb>` event, "
        "built by a pure function so the shipped payload and the documented one "
        "are the same object.",
    ),
    SurfaceKind(
        "Triggers",
        "published",
        "Each bus event with a payload is also a Home Keeper trigger "
        "(`trigger: home_keeper.<event>`) in the automation editor. A task, part or "
        "appliance trigger takes a target: an entity, device, area, floor or label.",
    ),
    SurfaceKind(
        "Device triggers",
        "published",
        "Ten of the bus events are offered as device triggers on Home Keeper's own "
        "appliance and task devices. Automations that use them keep working.",
    ),
    SurfaceKind(
        "Device conditions",
        "not_applicable",
        "Task state is readable from the per-task sensor and binary_sensor, so a "
        "separate condition platform would add a second way to ask one question.",
    ),
    SurfaceKind(
        "Device actions",
        "not_applicable",
        "The services cover every device-scoped operation and take a task or asset "
        "id directly.",
    ),
    SurfaceKind(
        "AI agent tools",
        "published",
        "The tools in the built-in Device control tool set, on Home Assistant 2026.8 "
        "and later, while the to-do list is exposed to the agent.",
    ),
    SurfaceKind(
        "Entity platforms",
        "published",
        "todo, calendar, sensor, binary_sensor, button, number and event — usage "
        "surfaces, next to the panel.",
    ),
    SurfaceKind(
        "Event entities",
        "published",
        "1 global event entity gets each bus event with a payload, for history and "
        "for the Event received trigger. home_keeper_register_companions is not "
        "mirrored: it asks companions to announce themselves and is not a state "
        "change.",
    ),
    SurfaceKind(
        "Entity attributes",
        "published",
        "The per-task sensors carry enough state that an automation rarely needs to "
        "call a service to read anything.",
    ),
    SurfaceKind(
        "Config entry options",
        "published",
        "Three surfaces write them — the options flow, the `set_options` service and "
        "the panel — through one merge path.",
    ),
    SurfaceKind(
        "Config flow",
        "published",
        "A single-instance UI setup flow with an options flow; no YAML configuration.",
    ),
    SurfaceKind(
        "Errors",
        "published",
        "User-facing failures raise localized exceptions keyed into strings.json, so "
        "they read in the user's language wherever they surface.",
    ),
    SurfaceKind(
        "Diagnostics",
        "published",
        "Config entry and device diagnostics download from the integration page, with "
        "serial numbers, notes and completion detail redacted.",
    ),
    SurfaceKind(
        "Companion discovery",
        "published",
        "Integrations that work with Home Keeper self-register via "
        "`register_companion`, or are detected from a curated catalog.",
    ),
    SurfaceKind(
        "Companion presets",
        "published",
        "A companion adds presets to the preset picker with the admin-only "
        "`register_presets`, in the format of the shipped catalog. The registry is "
        "memory for the Home Assistant run; its 2 bus events are not triggers and "
        "not event types, so a registration writes no logbook row.",
    ),
    SurfaceKind(
        "Companion panel tabs",
        "published",
        "A companion integration adds a tab to the panel with the in-process Python "
        "API `panel_tabs.async_register_panel_tab`; the registry is memory for the "
        "Home Assistant run, not store state, so a change fires no bus event.",
    ),
    SurfaceKind(
        "Test helper",
        "published",
        "`home_keeper.testing` ships a fake store built on the same event builders, so "
        "an integrator tests against the shipped payloads.",
    ),
    SurfaceKind(
        "Lovelace card",
        "published",
        "The dashboard task card registers itself as a Lovelace resource on "
        "storage-mode installs.",
    ),
    SurfaceKind(
        "Data portability",
        "published",
        "Tasks and appliances move as one YAML document with a published JSON "
        "Schema, which `export_data` writes and `import_data` reads, upserting on "
        "a stated primary key. A companion with the `import_export` capability "
        "adds its own section, and a bundle (a zip file) adds the uploaded files "
        "and the settings.",
    ),
    SurfaceKind(
        "WebSocket commands",
        "internal",
        "A latency optimization for the panel that delegates to the same store "
        "methods; build on the services instead, which are the contract.",
    ),
    SurfaceKind(
        "HTTP views",
        "internal",
        "Authenticated routes for document, part-file and task-photo upload and "
        "download, and for the bundle download and the import upload — a binary "
        "can't ride a service call, so these are the non-service paths.",
    ),
    SurfaceKind(
        "Sidebar panel",
        "internal",
        "The management UI, open to every user, with its write controls shown only to "
        "an admin. It is served from a static path; it is a client of the surfaces "
        "above, not one itself.",
    ),
    SurfaceKind(
        "Dispatcher signals",
        "deferred",
        "`SIGNAL_TASK_CONTRIBUTION` is reserved for a future upsert/reconcile "
        "contribution API and is not connected to anything yet; "
        "`SIGNAL_DECLARATIVE_SPECS_CHANGED` is internal, between the store and the "
        "declarative-companion reconciler.",
    ),
    SurfaceKind(
        "Intents",
        "deferred",
        "Voice control would go through the intent platform; not built, and the "
        "services are reachable from a script in the meantime.",
    ),
    SurfaceKind(
        "Repairs",
        "deferred",
        "No repair issues are raised yet; problems surface as localized exceptions "
        "and log entries.",
    ),
    SurfaceKind(
        "Conversation",
        "not_applicable",
        "Home Keeper exposes no conversation agent of its own.",
    ),
    SurfaceKind(
        "Backup platform",
        "not_applicable",
        "State is one JSON document under `.storage`, which Home Assistant's own "
        "backup already covers.",
    ),
    SurfaceKind(
        "Media source",
        "not_applicable",
        "Uploaded documents are served by the integration's own authenticated view, "
        "not browsable as media.",
    ),
)


# ── Helpers ──────────────────────────────────────────────────────────────────


def triggers_for(scope: str) -> dict[str, str]:
    """Return ``{trigger_type: event_name}`` for one device scope.

    ``device_trigger.py`` builds ``TASK_TRIGGERS`` / ``ASSET_TRIGGERS`` from this
    rather than repeating the mapping, so the triggers it offers and the ones the
    reference documents are the same dict.
    """
    return {spec.type: spec.event for spec in DEVICE_TRIGGERS if spec.scope == scope}


# ── Event entities and triggers ──────────────────────────────────────────────
#
# ``event.py`` mirrors the bus events onto the global event entity, and
# ``trigger.py`` offers 1 trigger for each bus event. Both take the list from here,
# so a new fired event with a payload is mirrored and gets a trigger with no second
# list to keep in step.

TRIGGER_TARGET_PAYLOADS: tuple[str, ...] = ("task", "stock", "asset")
"""The payloads that name a task, a part or an appliance.

A trigger over 1 of these payloads takes a target.
"""

EVENT_ENTITY_DROPPED_FIELDS: dict[str, str] = {
    "source": "opaque provenance; can be large, and is on the bus event",
    "managed_by": "ownership block; can be large, and is on the bus event",
    "entity_id": "the to-do list, for the logbook; it reads like a group attribute",
    "task_chips": "display metadata, not useful in an automation",
    "active_season": "schedule detail, not useful in an automation",
    "note": "free text of any length; the recorder keeps each event",
    "photo": "a file reference, not useful in an automation",
    "sections": "nested counts for each section; the full count is on the bus event",
}
"""Payload keys that the event entity does not copy, with the reason for each.

The recorder stores the attributes of every event, so the entity keeps the ids,
the names and the short per-event fields. The full payload stays on the bus event.
"""


def event_entity_type(event_name: str) -> str:
    """The short name of a bus event: the bus name without ``home_keeper_``.

    It is the event type on the event entity and the key of the trigger.
    """
    return event_name.removeprefix(f"{const.DOMAIN}_")


TRIGGERS: tuple[TriggerSpec, ...] = tuple(
    TriggerSpec(event_entity_type(spec.name), spec.name, spec.payload)
    for spec in EVENTS
    if spec.direction == "fired" and spec.payload != "none" and spec.mirrored
)
"""1 trigger for each fired event that has a payload, in declaration order.

``home_keeper_register_companions`` has no payload. It asks companions to announce
themselves and is not a state change, so it gets no trigger and no event type. The
2 preset registration events are not ``mirrored``: they report memory for the Home
Assistant run, not a change of Home Keeper data.
"""


def event_entity_events() -> dict[str, str]:
    """Return ``{event_type: bus_event_name}`` for the global event entity."""
    return {spec.key: spec.event for spec in TRIGGERS}


def events_by_payload(payload: str) -> tuple[EventSpec, ...]:
    """Return every fired event sharing one payload shape, in declaration order."""
    return tuple(
        spec for spec in EVENTS if spec.direction == "fired" and spec.payload == payload
    )


__all__ = [
    "AGENT_TOOLS",
    "COMPANION_CAPABILITIES",
    "DEVICE_TRIGGERS",
    "ENTITY_PLATFORMS",
    "EVENTS",
    "EVENT_ENTITY_DROPPED_FIELDS",
    "HTTP_VIEWS",
    "OPTIONS",
    "PAYLOAD_SPINES",
    "SERVICES",
    "SERVICE_NAMES",
    "STATUSES",
    "SURFACE_KINDS",
    "TRIGGERS",
    "TRIGGER_TARGET_PAYLOADS",
    "WEBSOCKET_COMMANDS",
    "AgentToolSpec",
    "CompanionCapabilitySpec",
    "DeviceTriggerSpec",
    "EntityPlatformSpec",
    "EventSpec",
    "Field",
    "HttpViewSpec",
    "OptionSpec",
    "ServiceSpec",
    "SurfaceKind",
    "TriggerSpec",
    "WebsocketSpec",
    "event_entity_events",
    "event_entity_type",
    "events_by_payload",
    "triggers_for",
]
