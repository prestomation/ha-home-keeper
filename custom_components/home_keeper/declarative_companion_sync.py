"""Home-Assistant-aware orchestration for declarative companions.

Builds a plain-dict projection of the entity registry, feeds it to the pure
selection pass in :mod:`declarative_companions`, renders each match's Jinja
name/notes templates against live entity state, and drives the store reconciler
that materializes managed sensor tasks. Live state watching on the materialized
tasks is delegated to :class:`SensorTaskWatcher` — this module reads 1 state event only,
the first reading of an entity whose task was written while it had none
(``_watch_first_readings``); it re-reconciles on
registry-shaped changes (adds/renames/removes, device/area edits) and on the store's own
spec-changed dispatcher signal.

Mirrors the shape of ``problem_sync.ProblemSensorSync``: single initial pass on
setup, listeners registered via ``entry.async_on_unload`` so teardown is
automatic, entity-set changes wait for the platforms to add or remove the
device-page entities that each managed task owns.

Every registry event goes through ``_reconcile_debouncer``, so a burst — one event
per entity when an integration loads — costs one prompt pass and one trailing pass
rather than one full pass per event.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from typing import TYPE_CHECKING, Any, NamedTuple

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import (
    CALLBACK_TYPE,
    Event,
    EventStateChangedData,
    HomeAssistant,
    callback,
)
from homeassistant.helpers import (
    area_registry as ar,
)
from homeassistant.helpers import (
    device_registry as dr,
)
from homeassistant.helpers import (
    entity_registry as er,
)
from homeassistant.helpers.debounce import Debouncer
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.event import (
    async_call_later,
    async_track_state_change_event,
)
from homeassistant.helpers.template import TemplateError

from . import (
    declarative_companions,
    declarative_presets,
    sensor_tasks,
    sensor_watcher,
    template_context,
)
from .const import (
    DOMAIN,
    SENSOR_MODE_TEMPLATE,
    SIGNAL_DECLARATIVE_SPECS_CHANGED,
)

if TYPE_CHECKING:
    from .coordinator import HomeKeeperCoordinator

_LOGGER = logging.getLogger(__name__)

# How long the reconciler waits for a burst of registry events to finish before it
# runs the trailing pass. Long enough to fold one integration's entity load into a
# single pass, short enough that a rename shows on the task within a breath.
RECONCILE_DEBOUNCE_SECONDS = 5.0

# The most render errors ``_render_one`` remembers before it starts again.
_RENDER_ERRORS_MAX = 1024


def _project_entry(
    entry: er.RegistryEntry, dev_reg: dr.DeviceRegistry
) -> dict[str, Any]:
    """Project one entity-registry entry into the plain-dict shape the pure pass reads.

    Kept as a free function so the whole-registry snapshot and the single-entity
    lookup that re-renders one task's notes cannot describe an entity differently.
    ``area_id`` is the entity's effective area: its own, else its device's.
    """
    device = dev_reg.async_get(entry.device_id) if entry.device_id else None
    return {
        "entity_registry_id": entry.id,
        "entity_id": entry.entity_id,
        "platform": entry.platform,
        "domain": entry.domain,
        "device_class": entry.device_class,
        "original_device_class": entry.original_device_class,
        "device_id": entry.device_id,
        "area_id": declarative_companions.effective_area_id(
            entry.area_id, device.area_id if device else None
        ),
        "labels": declarative_companions.effective_labels(
            entry.labels, device.labels if device else None
        ),
        "disabled": bool(entry.disabled),
        "name": entry.name,
        "original_name": entry.original_name,
        # The key the integration gives the entity in its own code. A rename, the
        # Home Assistant language and a change to how Home Assistant builds entity ids
        # all leave it alone, so it is what ``selection.translation_keys`` matches.
        "translation_key": entry.translation_key,
    }


async def async_settle(coordinator: HomeKeeperCoordinator) -> None:
    """Wait for the reconcile pass, and its entities, that a spec change started.

    See :meth:`DeclarativeCompanionSync.async_wait_for_spec_change`. The services and
    the websocket commands that change a spec call this before they answer.
    """
    if (sync := coordinator.declarative_sync) is not None:
        await sync.async_wait_for_spec_change()


class _Texts(NamedTuple):
    """The texts of one match. ``no_*`` says that the text needs a missing reading."""

    name: str
    notes: str
    raw_name: str
    raw_notes: str
    no_name: bool
    no_notes: bool


_Inputs = tuple[Any, ...]


class DeclarativeCompanionSync:
    """Materializes managed sensor tasks for every declarative-companion spec."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        coordinator: HomeKeeperCoordinator,
    ) -> None:
        self._hass = hass
        self._entry = entry
        self._coordinator = coordinator
        self._unsub_registry: CALLBACK_TYPE | None = None
        self._unsub_device_registry: CALLBACK_TYPE | None = None
        self._unsub_area_registry: CALLBACK_TYPE | None = None
        self._unsub_specs: CALLBACK_TYPE | None = None
        # Passes run one at a time: the debounced registry pass and the pass a spec
        # change starts both read the specs and write the store.
        self._pass_lock = asyncio.Lock()
        # The pass the last spec change started, and the entity update a pass asked
        # for. A call that changes a spec waits for both (see
        # :meth:`async_wait_for_spec_change`).
        self._spec_pass: asyncio.Task[None] | None = None
        self._entities_task: asyncio.Task[None] | None = None
        # Set when the entry unloads. A pass that waited on ``_pass_lock`` past that
        # point would write the store the reload replaced, and the setup that follows
        # reconciles every spec again anyway.
        self._stopped = False
        # How many entities each shipped preset matches, kept until a registry event
        # clears it. The panel reads it on every refresh, and a registry projection
        # per refresh is waste when the registry has not changed.
        self._preset_counts: dict[str, int] | None = None
        self._preset_selections: dict[str, Any] | None = None
        # The last render error logged per (entity id, template source), so a broken
        # name or notes template is reported once instead of on every pass and every
        # preview keystroke. See ``_render_one``. The source is part of the key: name
        # and notes render one after the other for the same entity, so with the entity
        # alone a working notes template cleared the record of a broken name, and the
        # name logged again on every pass. An entry goes when that pair renders
        # cleanly again, and the whole map is capped by ``_RENDER_ERRORS_MAX``.
        self._render_errors: dict[tuple[str, str], str] = {}
        # (spec id, entity id) pairs whose blank task name was logged, so the warning
        # shows once and not on every pass. Capped like ``_render_errors``.
        self._blank_names: set[tuple[str, str]] = set()
        # The entities whose task holds a text that was written with no reading, and
        # the listener and the timer that rewrite it after the first reading.
        self._awaiting: frozenset[str] = frozenset()
        self._unsub_first_reading: CALLBACK_TYPE | None = None
        self._cancel_first_reading_pass: CALLBACK_TYPE | None = None
        self._listening = False
        # What the texts of each match were last made from (see ``_render_match``). An
        # edit of a template while its entity has no reading shows as a difference.
        self._text_inputs_seen: dict[tuple[str, str], _Inputs] = {}
        # One reconcile per burst of registry events. Home Assistant fires an entity
        # registry event per entity, so an integration loading 50 of them used to run
        # 50 full passes — each one walking every spec over every entity, rendering
        # Jinja per match and writing the store. ``immediate`` keeps the first pass
        # prompt and folds the rest of the burst into one trailing pass. A spec change
        # does not come through here (see ``_handle_specs_changed``).
        self._reconcile_debouncer = Debouncer(
            hass,
            _LOGGER,
            cooldown=RECONCILE_DEBOUNCE_SECONDS,
            immediate=True,
            function=self._async_reconcile_and_maybe_reload,
        )

    # ── lifecycle ────────────────────────────────────────────────────────────
    async def async_initial_reconcile(self) -> None:
        """Reconcile every spec once during setup (before platforms forward).

        Runs before the coordinator publishes its first refresh so entities for
        newly-materialized tasks are registered by the time platforms fetch the
        task list. Never reloads — the entry is still setting up.

        A task made here did not exist before setup, so the watcher's baseline pass
        (which runs later in the same setup) must leave its edge unset — the entity
        may have started matching while Home Assistant was down.
        """
        _entity_set_changed, created = await self._reconcile_all()
        sensor_watcher.async_mark_tasks_new(self._hass, self._entry.entry_id, created)

    @callback
    def async_start_listeners(self) -> None:
        """Begin reacting to registry updates and spec-change signals.

        Registered via ``entry.async_on_unload`` so teardown is automatic on
        unload/reload — no explicit stop needed.
        """
        # Three thin wrappers rather than one shared handler: HA's event bus is
        # strictly typed per event kind (entity vs device vs area registry each
        # carry a different data mapping), and a single ``Event[Mapping[str,Any]]``
        # signature fails mypy. Each wrapper is a per-event-kind adapter that
        # discards the payload and calls the shared reconcile trigger.
        self._entry.async_on_unload(
            self._hass.bus.async_listen(
                er.EVENT_ENTITY_REGISTRY_UPDATED,
                self._on_entity_registry_updated,
            )
        )
        self._entry.async_on_unload(
            self._hass.bus.async_listen(
                dr.EVENT_DEVICE_REGISTRY_UPDATED,
                self._on_device_registry_updated,
            )
        )
        self._entry.async_on_unload(
            self._hass.bus.async_listen(
                ar.EVENT_AREA_REGISTRY_UPDATED,
                self._on_area_registry_updated,
            )
        )
        self._unsub_specs = async_dispatcher_connect(
            self._hass,
            SIGNAL_DECLARATIVE_SPECS_CHANGED,
            self._handle_specs_changed,
        )
        self._entry.async_on_unload(self._unsub_specs)
        # A pass still pending when the entry unloads would run against the objects
        # the reload replaced, so the debouncer is shut down with the listeners.
        self._entry.async_on_unload(self._reconcile_debouncer.async_shutdown)
        self._entry.async_on_unload(self._stop)
        self._listening = True
        # The initial pass read the registry earlier in this setup, and these listeners
        # start only now. A registry change in between has no listener: an entity
        # enabled while the entry reloads after a pause left its task off until the
        # next registry event. One catch-up pass covers that window.
        self._trigger_reconcile()

    # ── snapshot builders ────────────────────────────────────────────────────
    def _registry_snapshot(self) -> dict[str, Any]:
        """Project the entity registry into the plain-dict shape ``expand_spec`` reads.

        Everything the pure selection pass needs sits in this snapshot; no
        further HA access is made inside :func:`declarative_companions.expand_spec`.
        The labels and the area are the effective ones (the device's are included),
        so an entity matches a filter set on its device, as in Problem sensor sync.
        """
        ent_reg = er.async_get(self._hass)
        dev_reg = dr.async_get(self._hass)
        entries = [
            _project_entry(entry, dev_reg) for entry in ent_reg.entities.values()
        ]
        return {"entities": entries}

    def _entry_for_entity(self, entity_id: str) -> dict[str, Any]:
        """The snapshot projection of one entity, by entity id.

        Falls back to a projection carrying only the ``entity_id``. A managed task
        always names its entity, but the registry entry can already be gone (the
        entity was removed and the reconcile pass that drops the task has not run
        yet). The templates that read ``{{ entity_id }}`` and the live state still
        render from that.
        """
        ent_reg = er.async_get(self._hass)
        found = ent_reg.async_get(entity_id)
        if found is None:
            return {"entity_id": entity_id}
        return _project_entry(found, dr.async_get(self._hass))

    # ── rendering ────────────────────────────────────────────────────────────
    def _template_variables(self, entry: dict[str, Any]) -> dict[str, Any]:
        """The Jinja render context for one matched entity.

        Delegates to :func:`template_context.template_variables`, which the
        ``template``-mode sensor trigger renders against as well, so a companion's task
        name and the trigger that opened it always read the same ``{{ state }}``.
        """
        return template_context.template_variables(self._hass, entry)

    def _task_variables(
        self, task_template: dict[str, Any], entry: dict[str, Any]
    ) -> dict[str, Any]:
        """The render context for a companion's task name and notes.

        The shared context plus ``task_name``, which only a task template can read:
        it comes from the spec's ``task_names`` table, and the trigger template that
        the sensor watcher renders has no spec in scope.
        """
        variables = self._template_variables(entry)
        variables["task_name"] = declarative_companions.task_name_for(
            task_template, entry, str(variables.get("friendly_name") or "")
        )
        return variables

    def _task_template(self, spec: dict[str, Any]) -> dict[str, Any]:
        """*spec*'s task template, with unchanged preset text in the HA language."""
        return declarative_presets.localized_task_template(
            spec, self._hass.config.language
        )

    def _render_one(self, source: str, variables: dict[str, Any]) -> str:
        """Render one Jinja template, returning the source on any error.

        A broken template on one entity must not poison the whole reconcile pass
        — log the error, fall back to the raw source. The preview surface (see
        the WS ``preview_declarative_companion`` command) reports the template
        error explicitly so the user can fix it before saving.

        Logged once per (entity, source, message) rather than per render. This runs
        per matched entity per reconcile pass, and the preview runs it for 10 sampled
        entities on every keystroke of the Add dialog's debounce, so one broken name
        template used to write the same line hundreds of times while the user was
        still typing it.
        """
        if not source:
            return ""
        try:
            rendered = str(
                template_context.cached_template(self._hass, source).async_render(
                    variables, parse_result=False
                )
            )
        except TemplateError as err:
            entity_id = str(variables.get("entity_id") or "")
            message = str(err)
            key = (entity_id, source)
            if self._render_errors.get(key) != message:
                if len(self._render_errors) >= _RENDER_ERRORS_MAX:
                    # Each preview draft is a new source, so typing a broken template
                    # adds keys that never render cleanly again. Start again rather
                    # than grow: the worst case is one repeated warning.
                    self._render_errors.clear()
                self._render_errors[key] = message
                _LOGGER.warning(
                    "Declarative-companion template render failed for %s: %s",
                    entity_id,
                    message,
                )
            return source
        self._render_errors.pop((str(variables.get("entity_id") or ""), source), None)
        return rendered

    def _render_texts(
        self,
        template: dict[str, Any],
        variables: dict[str, Any],
        trigger: dict[str, Any],
    ) -> _Texts:
        """Render the name and notes of *template* for one entity.

        An entity with no state, or one that is ``unknown`` or ``unavailable``, has no
        reading to show. A name that needs the reading is then the entity name, and such
        notes are empty. ``_watch_first_readings`` gives the normal texts later.
        """
        name_source = template.get("name_template", "")
        notes_source = template.get("notes_template", "")
        name = self._render_one(name_source, variables)
        notes = self._render_one(notes_source, variables)
        entity_id = variables["entity_id"]
        state = variables["state"]
        if self._has_reading(entity_id) or (
            state is not None and declarative_companions.triggers_on_no_reading(trigger)
        ):
            return _Texts(name, notes, name, notes, False, False)
        attributes = variables["attributes"]
        no_name = declarative_companions.lacks_reading(name_source, attributes)
        no_notes = declarative_companions.lacks_reading(notes_source, attributes)
        unused = state == STATE_UNKNOWN and declarative_companions.unknown_is_unused(
            entity_id.partition(".")[0]
        )
        return _Texts(
            str(variables["friendly_name"]) if no_name and not unused else name,
            "" if no_notes and not unused else notes,
            name,
            notes,
            no_name,
            no_notes,
        )

    def _render_match(
        self, spec: dict[str, Any], match: dict[str, Any]
    ) -> tuple[_Texts, _Inputs]:
        """Return the texts of one match, and what gave them besides the reading."""
        template = self._task_template(spec)
        entry = match["entity"]
        variables = self._task_variables(template, entry)
        inputs = (
            template.get("name_template"),
            template.get("notes_template"),
            (template.get("task_names") or {}).get(entry.get("translation_key")),
            entry["entity_id"],
            entry.get("name") or entry.get("original_name"),
            variables["device_name"],
            variables["area_name"],
        )
        texts = self._render_texts(template, variables, spec.get("trigger") or {})
        return texts, inputs

    # ── reconcile ────────────────────────────────────────────────────────────
    async def _reconcile_all(self) -> tuple[bool, list[str]]:
        """Re-materialize every enabled spec against the current registry.

        Returns ``(entity_set_changed, created_task_ids)``. The flag says whether
        *any* spec's entity set changed (a task was created or removed) so the caller
        can decide between waiting for the entities and a plain refresh. The ids
        name the tasks this pass made, which the sensor watcher needs so its next
        baseline pass leaves their edge unset (see
        :func:`sensor_watcher.async_mark_tasks_new`).

        Complexity: the snapshot is built once per pass, then each spec walks
        every entity to apply its filters (O(N specs x M entities)). For the
        expected load (~10 specs, ~500 entities) that's ~5,000 predicate
        evaluations per pass, plus a Jinja render per match and a store write.
        ``_reconcile_debouncer`` is what keeps a burst of registry events to 2 of
        those passes rather than one per event. If users report slowness with
        many specs, index the snapshot by domain/platform/device_class once and
        filter the pre-indexed subset per spec.
        """
        snapshot = self._registry_snapshot()
        entity_set_changed = False
        created: list[str] = []
        awaiting: set[str] = set()
        specs = self._coordinator.store.get_declarative_companions()
        for spec in list(specs.values()):
            # One spec that fails must not stop the pass for the specs after it, and
            # at setup it must not stop Home Keeper from loading (B12-2).
            try:
                changed, made = await self._reconcile_spec(spec, snapshot, awaiting)
            except Exception:
                _LOGGER.exception(
                    "Could not reconcile declarative companion %s (%s)",
                    spec.get("id"),
                    spec.get("name"),
                )
                continue
            entity_set_changed = entity_set_changed or changed
            created.extend(made)
        self._text_inputs_seen = {
            key: inputs
            for key, inputs in self._text_inputs_seen.items()
            if key[0] in specs
        }
        self._watch_first_readings(frozenset(awaiting))
        return entity_set_changed, created

    async def _reconcile_spec(
        self, spec: dict[str, Any], snapshot: dict[str, Any], awaiting: set[str]
    ) -> tuple[bool, list[str]]:
        """Reconcile one spec; the same return shape as :meth:`_reconcile_all`.

        Adds to *awaiting* each entity whose task still needs a reading.
        """
        store = self._coordinator.store
        if not spec.get("enabled", True):
            # A disabled spec's managed tasks are switched off rather than
            # removed, so a companion can be turned off for a week without losing
            # the completions recorded on the tasks it made. Re-enabling the
            # companion brings them back (see ``pause_spec_tasks``). A paused task
            # on a device loses its device-page entities, so the entity set changes.
            return await store.pause_declarative_companion_tasks(spec["id"]), []
        matches = declarative_companions.expand_spec(spec, snapshot)
        existing = {
            declarative_companions.task_key(task): task
            for task in store.get_tasks().values()
        }
        rendered: dict[tuple[str, str], tuple[str, str]] = {}
        stale: set[tuple[str, str]] = set()
        for key, match in matches.items():
            texts, inputs = self._render_match(spec, match)
            name, notes = texts.name, texts.notes
            entity_id = match["entity"]["entity_id"]
            task = existing.get(key)
            if self._awaits_reading(key, texts, task, inputs):
                awaiting.add(entity_id)
            if task is not None:
                # A text that needs the reading stays as it is while there is none.
                if texts.no_name:
                    name = task["name"]
                if texts.no_notes:
                    notes = task.get("notes") or ""
            rendered[key] = (name, notes)
            if not name.strip():
                self._warn_blank_name(spec, entity_id)
            if not self._has_live_state(entity_id):
                stale.add(key)
        return await store.reconcile_declarative_companion_tasks(
            spec,
            matches,
            rendered,
            config_entry_id=self._entry.entry_id,
            dormant=declarative_companions.dormant_keys(spec, snapshot),
            stale=stale,
        )

    def _awaits_reading(
        self,
        key: tuple[str, str],
        texts: _Texts,
        task: dict[str, Any] | None,
        inputs: _Inputs,
    ) -> bool:
        """Whether *task* (or the task that this pass makes) needs a pass later.

        It does if a text was written with no reading, or if the template or a name in
        it changed since then. It uses the texts of this pass and renders no template.
        """
        if not (texts.no_name or texts.no_notes):
            self._text_inputs_seen[key] = inputs
            return False
        if task is None:
            self._text_inputs_seen[key] = inputs
            return True
        if self._text_inputs_seen.setdefault(key, inputs) != inputs:
            return True
        awaits = declarative_companions.awaits_reading
        return (
            texts.no_name and awaits(task.get("name"), texts.name, texts.raw_name)
        ) or (
            texts.no_notes and awaits(task.get("notes"), texts.notes, texts.raw_notes)
        )

    # ── first reading of an entity ───────────────────────────────────────────
    @callback
    def _watch_first_readings(self, awaiting: frozenset[str]) -> None:
        """Wait for the first reading of each entity in *awaiting*.

        Nothing is watched before the listeners start: the pass that starts with them
        calls this again. A reading that arrived while the pass ran is not lost.
        """
        if not self._listening or self._stopped:
            return
        if awaiting != self._awaiting:
            self._unwatch_first_readings()
            self._awaiting = awaiting
            if awaiting:
                self._unsub_first_reading = async_track_state_change_event(
                    self._hass, list(awaiting), self._on_awaited_reading
                )
        if any(self._has_reading(entity_id) for entity_id in awaiting):
            self._schedule_first_reading_pass()

    @callback
    def _unwatch_first_readings(self) -> None:
        if self._unsub_first_reading is not None:
            self._unsub_first_reading()
            self._unsub_first_reading = None
        self._awaiting = frozenset()

    @callback
    def _on_awaited_reading(self, event: Event[EventStateChangedData]) -> None:
        if self._has_reading(event.data["entity_id"]):
            self._schedule_first_reading_pass()

    @callback
    def _schedule_first_reading_pass(self) -> None:
        """Book 1 pass for all the first readings of the next few seconds.

        An integration writes the first reading of all its entities at about the same
        time. The pass writes the texts, so the entities are no longer awaited and
        their next states start no pass.
        """
        if self._cancel_first_reading_pass is None:
            self._cancel_first_reading_pass = async_call_later(
                self._hass, RECONCILE_DEBOUNCE_SECONDS, self._run_first_reading_pass
            )

    @callback
    def _run_first_reading_pass(self, _now: datetime) -> None:
        self._cancel_first_reading_pass = None
        self._hass.async_create_task(self._async_reconcile_and_maybe_reload())

    def _has_live_state(self, entity_id: str) -> bool:
        """Whether *entity_id* has a state that its integration wrote (B12-3).

        During Home Assistant start an entity has no state until its integration
        loads, and Home Assistant then writes a ``restored`` placeholder for an
        entity that did not come back. A template renders ``friendly_name`` from the
        registry and ``state`` as ``None`` then, so that render must not replace
        the name and notes a task already has.
        """
        state = self._hass.states.get(entity_id)
        return state is not None and not state.attributes.get("restored")

    def _has_reading(self, entity_id: str) -> bool:
        """Whether *entity_id* has a live state that is a reading of the device."""
        state = self._hass.states.get(entity_id)
        return (
            state is not None
            and self._has_live_state(entity_id)
            and state.state not in (STATE_UNAVAILABLE, STATE_UNKNOWN)
        )

    def _warn_blank_name(self, spec: dict[str, Any], entity_id: str) -> None:
        """Log once that *spec*'s name template is blank for *entity_id* (B12-2)."""
        key = (spec.get("id") or "", entity_id)
        if key in self._blank_names:
            return
        if len(self._blank_names) >= _RENDER_ERRORS_MAX:
            self._blank_names.clear()
        self._blank_names.add(key)
        _LOGGER.warning(
            "The name template of declarative companion %s is blank for %s; "
            "no task is made for this entity",
            spec.get("name"),
            entity_id,
        )

    # ── notes refresh (called by the sensor watcher on an arm) ───────────────
    async def async_refresh_task_notes(self, task_id: str) -> None:
        """Re-render one managed task's notes from the live entity.

        The sensor watcher calls this the moment it arms a declarative-companion
        task. Notes are otherwise rendered only by the reconcile pass — at creation,
        and on registry changes after that — so a template that quotes the reading
        ("{{ state }} hours left") describes the value from that moment. A brush that
        went from 145 hours to 3 arrived with a note reading 145. Rendering again
        here makes the note describe the reading that armed the task.

        Does nothing for a task no declarative companion manages, for a spec that has
        gone away, for a spec with no notes template, and when the render matches
        what is stored.

        A spec with a notes template owns the notes: ``notes`` is one of the task's
        ``managed_by.locked_fields`` then, so no hand edit exists to lose. The write
        goes through ``store.async_set_declarative_notes`` for that reason, because
        ``update_task`` would drop a locked field. A spec with no template does not
        own the notes and returns early above.
        """
        store = self._coordinator.store
        task = store.get_tasks().get(task_id)
        if task is None:
            return
        source = declarative_companions.declarative_source(task)
        if source is None:
            return
        spec = store.get_declarative_companion(source.get("spec_id") or "")
        if spec is None:
            return
        template = self._task_template(spec).get("notes_template") or ""
        if not template:
            return
        entity_id = sensor_tasks.bound_entity_id(task)
        if not entity_id:
            return
        task_template = self._task_template(spec)
        variables = self._task_variables(
            task_template, self._entry_for_entity(entity_id)
        )
        texts = self._render_texts(
            task_template, variables, sensor_tasks.sensor_config(task) or {}
        )
        if not texts.no_notes:
            await store.async_set_declarative_notes(task_id, texts.notes)

    # ── event handlers ───────────────────────────────────────────────────────
    @callback
    def _on_entity_registry_updated(
        self, event: Event[er.EventEntityRegistryUpdatedData]
    ) -> None:
        """Entity added/removed/rehomed/relabeled may match a different spec now."""
        self._trigger_reconcile()

    @callback
    def _on_device_registry_updated(
        self, event: Event[dr.EventDeviceRegistryUpdatedData]
    ) -> None:
        """Device renamed/relabeled/rehomed rerenders templated names."""
        self._trigger_reconcile()

    @callback
    def _on_area_registry_updated(
        self, event: Event[ar.EventAreaRegistryUpdatedData]
    ) -> None:
        """Area renamed rerenders every task template that reads ``area_name``."""
        self._trigger_reconcile()

    @callback
    def _trigger_reconcile(self) -> None:
        """Ask the debouncer for a pass (shared by every registry-event wrapper)."""
        self._preset_counts = None
        self._hass.async_create_task(self._reconcile_debouncer.async_call())

    @callback
    def _handle_specs_changed(self) -> None:
        """Store fired ``SIGNAL_DECLARATIVE_SPECS_CHANGED`` after a spec CRUD.

        Not through the debouncer. The debouncer drops a call while a pass runs and
        holds one for up to its cooldown, so a spec saved then was reconciled late or
        not at all. A spec change is one event, not a burst, so it gets its own pass;
        ``_pass_lock`` puts it after a pass that is running.
        """
        self._spec_pass = self._hass.async_create_task(
            self._async_reconcile_and_maybe_reload()
        )

    async def async_wait_for_spec_change(self) -> None:
        """Wait for the pass of the last spec change and for the entities it changed.

        A spec change that makes or removes a task with device-page entities waits
        for the platforms. The service and websocket calls that change a spec await
        this before they answer, as ``delete_task`` waits, so the caller sees the new
        task set and its entities.

        Shielded: a caller that goes away must not cancel an update that has started.
        """
        if (spec_pass := self._spec_pass) is not None:
            await asyncio.shield(spec_pass)
        if (entities := self._entities_task) is not None:
            await asyncio.shield(entities)

    @callback
    def _stop(self) -> None:
        self._stopped = True
        self._unwatch_first_readings()
        if self._cancel_first_reading_pass is not None:
            self._cancel_first_reading_pass()
            self._cancel_first_reading_pass = None

    async def _async_reconcile_and_maybe_reload(self) -> None:
        async with self._pass_lock:
            if self._stopped:
                return
            await self._async_reconcile_pass()

    async def _async_reconcile_pass(self) -> None:
        entity_set_changed, _created = await self._reconcile_all()
        if entity_set_changed:
            # The platforms add the device-page entities of the new tasks. There is
            # no reload and so no baseline pass: the watcher has never seen these
            # ids, and its next evaluation reads a standing condition as a fresh
            # crossing.
            if self._entities_task is None or self._entities_task.done():
                self._entities_task = self._hass.async_create_task(
                    self._async_settle_entities()
                )
        else:
            await self._coordinator.async_request_refresh()

    async def _async_settle_entities(self) -> None:
        # A caller of :meth:`async_wait_for_spec_change` awaits this task. Its spec
        # is saved, so a failure is logged here; the call does not fail for it.
        try:
            await self._coordinator.async_refresh_entities()
        except Exception:
            _LOGGER.exception(
                "Could not update the Home Keeper entities after a companion change"
            )

    # ── preview (used by the panel's live-preview UX) ────────────────────────
    def entity_keys(self, integration: str, domain: str | None) -> dict[str, Any]:
        """The WS ``list_entity_keys`` payload: the keys of *integration*'s entities."""
        return declarative_companions.summarize_keys(
            self._registry_snapshot(), integration, domain
        )

    def match_counts(self, selections: dict[str, dict[str, Any]]) -> dict[str, int]:
        """How many entities each of *selections* matches, from one registry read."""
        return declarative_companions.count_matches(
            selections, self._registry_snapshot()
        )

    def preview(self, spec: dict[str, Any]) -> dict[str, Any]:
        """Return the WS ``preview_declarative_companion`` payload for *spec*.

        Same expand + render passes as the reconcile path, but returns match
        detail (up to the first 10 entries) plus the total count so the panel can
        show "matches out of N" as the user edits. Never writes. Runs on a spec
        that has NOT been persisted — the caller normalizes first, this fails at
        the edge for malformed specs (raises the pure validator's error).
        """
        snapshot = self._registry_snapshot()
        warnings: list[str] = []
        try:
            matches = declarative_companions.expand_spec(spec, snapshot)
        except declarative_companions.DeclarativeCompanionValidationError as err:
            # Hard cap tripped — surface for the panel to show its red banner.
            return {
                "matched": [],
                "count": None,
                "warnings": [str(err)],
                "over_cap": True,
            }
        count = len(matches)
        if count > 50:
            warnings.append("too_many_matches")
        trigger = spec.get("trigger") or {}
        # A template trigger is the one condition a user cannot check by reading it:
        # `{{ state > 24 }}` against a string state renders false forever and opens
        # nothing. So the preview renders it too, per sampled entity, and the panel
        # draws the verdict beside the task name. The other modes say what they do on
        # their face and get `None`, which the panel reads as "draw no chip".
        # An **empty** template renders nothing, and the preview says nothing about it.
        # A draft has an empty box the instant the user picks Template mode, and that
        # is not a mistake to report — it is a form they have not filled in. The
        # command used to refuse outright there (``normalize_sensor`` raised), which
        # threw away the match list at the one moment the user most wants to see which
        # entities they are about to write a template against. Now the rows come back
        # with no verdict, and the panel draws a neutral hint instead of a red alert.
        template_source = str(trigger.get("template") or "").strip()
        is_template = trigger.get("mode") == SENSOR_MODE_TEMPLATE and bool(
            template_source
        )
        # Sample the first 10 for the preview panel (deterministic order — dicts
        # are insertion-ordered and expand_spec walks the registry in registry
        # order, which is stable across boots for the same HA config).
        sample: list[dict[str, Any]] = []
        for (_spec_id_key, ent_reg_id), match in list(matches.items())[:10]:
            template = self._task_template(spec)
            variables = self._task_variables(template, match["entity"])
            texts = self._render_texts(template, variables, trigger)
            trigger_now: bool | None = None
            trigger_error: str | None = None
            if is_template:
                # The watcher's own renderer, not a second one: what the preview says
                # is true is what will arm the task.
                trigger_now, trigger_error = sensor_watcher.render_template_result(
                    self._hass, template_source, variables
                )
            sample.append(
                {
                    "entity_id": match["entity"]["entity_id"],
                    "entity_registry_id": ent_reg_id,
                    "translation_key": match["entity"].get("translation_key"),
                    "rendered_name": texts.name,
                    "rendered_notes": texts.notes,
                    "device_name": variables["device_name"],
                    "area_name": variables["area_name"],
                    "trigger_now": trigger_now,
                    "trigger_error": trigger_error,
                    # The reading now, so a user sees how far each entity is from
                    # its limit before saving.
                    "state": variables["state"],
                    "unit": variables["attributes"].get("unit_of_measurement"),
                }
            )
        return {
            "matched": sample,
            "count": count,
            "warnings": warnings,
            "over_cap": False,
        }

    def preset_match_counts(
        self, presets: list[declarative_presets.PresetDefinition]
    ) -> dict[str, int]:
        """How many entities each of *presets* matches now, by preset id.

        Every preset, shipped and registered alike: the picker sorts by it, and the
        Tasks tab suggests the presets that match. One registry projection serves them
        all, and the result is kept until an entity, device or area registry event
        clears it, or the set of presets changes, because the panel asks on every
        refresh.
        """
        selections = {
            preset["id"]: preset["default_spec"]["selection"] for preset in presets
        }
        if self._preset_counts is None or self._preset_selections != selections:
            self._preset_counts = self.match_counts(selections)
            self._preset_selections = selections
        return dict(self._preset_counts)

    def installed_integrations(self) -> list[str]:
        """Distinct ``platform`` values in the entity registry, excluding Home Keeper.

        Used by the panel's integration picker so users can point a spec at an
        installed integration without typing the domain by hand. Excludes
        Home Keeper itself so the loop guard doesn't need to shadow it in the
        UI. Returns sorted for stable rendering.
        """
        ent_reg = er.async_get(self._hass)
        platforms = {
            entry.platform for entry in ent_reg.entities.values() if entry.platform
        }
        platforms.discard(DOMAIN)
        return sorted(platforms)
