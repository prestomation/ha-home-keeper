"""Integration coverage for the declarative-companion reconciler (real HA container).

A declarative companion is a spec, not a task. The reconciler reads the **entity
registry**, matches it against the companion's filters, renders the Jinja name/notes
templates against live state, and materializes one managed sensor task per match.
Every part of that rests on a Home Assistant framework contract — the registry, the
template engine, the state machine, the dispatcher signal the store fires after a
spec write — so a unit test with plain dicts cannot see it. That is what this suite
covers (see AGENTS.md, "Anything resting on an HA framework contract").

The container config ships two template binary sensors this suite drives:

* ``binary_sensor.hk_demo_water_tank_low`` (device_class ``moisture``) follows
  ``input_boolean.hk_demo_flag``, so a test can make a real off -> on transition.
* ``binary_sensor.hk_demo_remote_battery`` (device_class ``battery``) is always
  ``on``, so a companion that selects it meets its trigger condition from the start.

The config also ships one template update entity,
``update.hk_demo_router_firmware``, whose latest version differs from its installed
version. A second one, ``update.hk_demo_bare_firmware``, is never available, so it has
no ``latest_version`` attribute (#653). They are the only 2 ``update`` entities in the
container, so the shipped **Firmware update available** preset matches both and
nothing else.

None of the 3 has a device, so a task made from any of them owns no per-task entities
and the reconciler asks the coordinator for a refresh instead of reloading the entry.
The **device-backed** path matters just as much, and it is the harder one: a task with
per-task entities forces an entry reload, the reload re-runs setup, and setup
baselines the sensor watcher. ``sensor.e2e_battery_device_battery`` (the Battery
Notes stub's static 42%, on a real registry device) is what this suite points at for
that case.

Every spec this suite creates is removed again in the ``specs`` fixture: the
container's store is the committed seed fixture, so a leak is a permanent addition
to it.
"""

import time

import pytest
import requests
from conftest import HA_URL, call_service, list_states, poll_state
from ha_registry import ws_send
from presets_loader import load_declarative_presets

TANK = "binary_sensor.hk_demo_water_tank_low"
BATTERY = "binary_sensor.hk_demo_remote_battery"
FLAG = "input_boolean.hk_demo_flag"
# The available update entity in the container. The Firmware update available preset
# selects the whole ``update`` domain, so it also matches ``FIRMWARE_BARE``.
FIRMWARE = "update.hk_demo_router_firmware"
# An update that is never available, so it has no ``latest_version`` attribute.
FIRMWARE_BARE = "update.hk_demo_bare_firmware"
# The one entity in the container that has a real device AND is not Home Keeper's own.
DEVICE_BATTERY = "sensor.e2e_battery_device_battery"


# How long a reconcile pass may take to show up in the task list. The store fires a
# dispatcher signal, the reconciler schedules a task, and the coordinator refresh
# behind it is debounced, so none of this is synchronous with the service call.
SETTLE = 45


declarative_presets = load_declarative_presets()


# ── service helpers ──────────────────────────────────────────────────────────


def _list_tasks(ha):
    resp = call_service(ha, "home_keeper", "list_tasks", {}, return_response=True)
    return resp.get("service_response", resp)["tasks"]


def _list_specs(ha):
    resp = call_service(
        ha, "home_keeper", "list_declarative_companions", {}, return_response=True
    )
    return resp.get("service_response", resp)["companions"]


def _add_spec(ha, spec):
    resp = call_service(
        ha, "home_keeper", "add_declarative_companion", spec, return_response=True
    )
    return resp.get("service_response", resp)["companion"]


def _update_spec(ha, spec_id, updates):
    resp = call_service(
        ha,
        "home_keeper",
        "update_declarative_companion",
        {"id": spec_id, **updates},
        return_response=True,
    )
    return resp.get("service_response", resp)["companion"]


def _delete_spec(ha, spec_id):
    call_service(ha, "home_keeper", "delete_declarative_companion", {"id": spec_id})


def _set_flag(ha, on):
    """Flip the helper, then wait for the template sensor to follow it.

    ``binary_sensor.hk_demo_water_tank_low`` is a template of the helper, so the
    service call returning does not mean the sensor has moved yet. Waiting here
    keeps "the tank is fine" a fact rather than a hope.
    """
    call_service(
        ha, "input_boolean", "turn_on" if on else "turn_off", {"entity_id": FLAG}
    )
    poll_state(ha, TANK, lambda state: state == ("on" if on else "off"))


# ── polling helpers ──────────────────────────────────────────────────────────


def _spec_tasks(ha, spec_id):
    """Every task the reconciler materialized for *spec_id*.

    Raises if the task list cannot be read. An unreadable list is not an empty
    list: swallowing the transient "No active coordinator" (HTTP 500) the entry
    answers with mid-reload would make every "the task is gone" assertion pass for
    the wrong reason. :func:`_poll_spec_tasks` retries instead.
    """
    found = []
    for task in _list_tasks(ha):
        src = (task.get("source") or {}).get("declarative_companion")
        if src and src.get("spec_id") == spec_id:
            found.append(task)
    return found


def _poll_spec_tasks(ha, spec_id, predicate, timeout=SETTLE):
    """Wait until the spec's task list satisfies *predicate*, then return it."""
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        try:
            last = _spec_tasks(ha, spec_id)
        except Exception:
            time.sleep(1)
            continue
        if predicate(last):
            return last
        time.sleep(1)
    raise AssertionError(
        f"tasks for spec {spec_id} never satisfied the predicate; last={last}"
    )


def _one_task(ha, spec_id, timeout=SETTLE):
    """Wait for the spec to materialize exactly one task, and return it."""
    return _poll_spec_tasks(ha, spec_id, lambda tasks: len(tasks) == 1, timeout)[0]


def _poll_task(ha, spec_id, predicate, timeout=SETTLE):
    """Wait until the spec's single task satisfies *predicate*, then return it."""
    tasks = _poll_spec_tasks(
        ha,
        spec_id,
        lambda found: len(found) == 1 and predicate(found[0]),
        timeout,
    )
    return tasks[0]


def _let_the_watcher_subscribe():
    """Give the sensor watcher time to point its listener at the new task's entity.

    The watcher re-subscribes at the start of each evaluation, and the evaluation
    runs on a coordinator refresh. The reconciler requests that refresh, but the
    request is debounced, so a flag flip made the instant the task appears can land
    before the subscription exists — and then only the five-minute tick would see
    it. Waiting here keeps the arm a fact about the watcher, not about timing.
    """
    time.sleep(5)


# ── spec bodies ──────────────────────────────────────────────────────────────


def _tank_spec(**overrides):
    """A ``state``-mode companion that matches the one moisture sensor in the config."""
    spec = {
        "name": "Water tank",
        "description": "One task per water-tank sensor",
        "selection": {"domain": "binary_sensor", "device_class": "moisture"},
        "trigger": {"mode": "state", "state": "on", "clear_on_recover": True},
        "task_template": {
            "name_template": "Fill {{ friendly_name }}",
            "notes_template": "Reported by {{ entity_id }}.",
        },
    }
    spec.update(overrides)
    return spec


def _battery_spec(**overrides):
    """A ``state``-mode companion that matches the one battery sensor in the config.

    ``binary_sensor.hk_demo_remote_battery`` is already ``on`` when the companion is
    added, so this companion covers the case where the trigger condition holds from
    the first evaluation. The sensor has no device.
    """
    spec = {
        "name": "Remote battery",
        "description": "One task per low battery sensor",
        "selection": {"domain": "binary_sensor", "device_class": "battery"},
        "trigger": {"mode": "state", "state": "on", "clear_on_recover": True},
        "task_template": {
            "name_template": "Replace {{ device_name or friendly_name }} battery",
            "notes_template": "",
        },
    }
    spec.update(overrides)
    return spec


def _device_battery_spec(**overrides):
    """A ``threshold`` companion matching the one device-backed sensor in the config.

    The sensor reads a static 42%, so the condition (``<= 50``) is **already true**
    when the companion is added. The task it makes carries the sensor's device, which is
    what forces the entry reload the arming tests below are about.
    """
    spec = {
        "name": "Device battery",
        "description": "One task per device battery below half",
        "selection": {
            "domain": "sensor",
            "target_integration": "home_keeper_battery_notes",
        },
        "trigger": {"mode": "threshold", "comparison": "<=", "value": 50},
        "task_template": {
            "name_template": "Change the {{ device_name }} battery",
            "notes_template": "{{ friendly_name }} reads {{ state }}%.",
        },
    }
    spec.update(overrides)
    return spec


def _reload_entry(ha):
    """Reload the Home Keeper config entry — the code path an HA restart takes."""
    call_service(
        ha,
        "homeassistant",
        "reload_config_entry",
        {"entity_id": "todo.home_keeper_tasks"},
    )


@pytest.fixture
def specs(ha):
    """Create declarative-companion specs and remove every one of them afterwards.

    The container's store is the committed seed fixture, so a spec left behind
    becomes part of it. Deleting the spec also deletes the tasks it materialized,
    which is the only way to remove them: they are deletion-protected.
    """
    created = []

    def _create(spec):
        stored = _add_spec(ha, spec)
        created.append(stored["id"])
        return stored

    yield _create

    for spec_id in reversed(created):
        try:
            _delete_spec(ha, spec_id)
        except Exception:
            pass
    _set_flag(ha, False)


# ── (a) materialization ──────────────────────────────────────────────────────


def test_a_state_companion_materializes_one_managed_task_per_matching_entity(ha, specs):
    """The spec reaches the registry, renders its templates, and owns the result."""
    _set_flag(ha, False)
    spec = specs(_tank_spec())
    task = _one_task(ha, spec["id"])

    # Rendered from the live entity, not copied from the template source.
    assert task["name"] == "Fill HK demo water tank low"
    assert task["notes"] == f"Reported by {TANK}."

    # Provenance: which companion made it, and which registry entry it follows.
    src = task["source"]["declarative_companion"]
    assert src["spec_id"] == spec["id"]
    assert src["entity_id"] == TANK
    assert src["entity_registry_id"]

    # It is an ordinary sensor task, so the existing watcher can arm it.
    assert task["recurrence_type"] == "sensor"
    assert task["sensor"]["entity_id"] == TANK
    assert task["sensor"]["mode"] == "state"
    assert task["sensor"]["state"] == "on"
    assert task["sensor"]["clear_on_recover"] is True

    # Ownership: Home Keeper made it, the reconciler rewrites these fields, and a
    # user may neither delete nor complete it. This companion clears on recover, so
    # Home Keeper owns the completion and the panel greys Done with a reason.
    managed_by = task["managed_by"]
    assert managed_by["integration"] == "home_keeper"
    assert managed_by["display_name"] == "Water tank"
    assert managed_by["deletion_protected"] is True
    assert managed_by["completion_blocked"] is True
    assert "Water tank" in managed_by["completion_prompt"]
    assert "name" in managed_by["locked_fields"]

    # Born dormant: the tank is fine, so there is nothing to do yet.
    assert task["next_due"] is None


def test_a_materialized_task_cannot_be_deleted_by_hand(ha, specs):
    """Deletion protection holds while Home Keeper is loaded (the spec owns it)."""
    _set_flag(ha, False)
    spec = specs(_tank_spec())
    task = _one_task(ha, spec["id"])

    r = ha.post(
        f"{HA_URL}/api/services/home_keeper/delete_task",
        json={"task_id": task["id"]},
    )
    assert r.status_code >= 400, (
        "a declarative-companion task should be deletion-protected, "
        f"got {r.status_code}"
    )
    assert len(_spec_tasks(ha, spec["id"])) == 1


# ── (b) arm and clear ────────────────────────────────────────────────────────


def test_the_bound_sensor_arms_the_task_and_recovery_clears_it(ha, specs):
    """A real state change drives the materialized task, like any sensor task."""
    _set_flag(ha, False)
    spec = specs(_tank_spec())
    task = _one_task(ha, spec["id"])
    assert task["next_due"] is None
    _let_the_watcher_subscribe()

    # The tank empties: a genuine off -> on crossing arms the task.
    _set_flag(ha, True)
    armed = _poll_spec_tasks(
        ha,
        spec["id"],
        lambda tasks: any(
            t["id"] == task["id"] and t.get("next_due") is not None for t in tasks
        ),
    )
    assert any(t["id"] == task["id"] for t in armed), "arming must not replace the task"

    # Somebody fills it. ``clear_on_recover`` completes the task itself and records
    # a real completion, so the work still shows in history.
    _set_flag(ha, False)
    cleared = _poll_task(ha, spec["id"], lambda t: t.get("next_due") is None)
    assert cleared["last_completed"] is not None
    assert len(cleared["completions"]) == 1


def test_a_task_that_clears_on_recover_refuses_a_skip_by_hand(ha, specs):
    """Skip is refused like Done (#370, #377).

    A skip sends the armed task dormant, and the watcher does not re-arm while the
    condition stays true, so it dismisses the condition the same way a Done would.
    """
    _set_flag(ha, False)
    spec = specs(_tank_spec())
    task = _one_task(ha, spec["id"])
    _let_the_watcher_subscribe()
    _set_flag(ha, True)
    _poll_task(ha, spec["id"], lambda t: t.get("next_due") is not None)

    with pytest.raises(requests.HTTPError):
        call_service(ha, "home_keeper", "skip_task", {"task_id": task["id"]})
    still = _poll_task(ha, spec["id"], lambda t: t["id"] == task["id"])
    assert still["next_due"] is not None
    assert not still.get("skips")

    # The sensor recovering is still the one way out.
    _set_flag(ha, False)
    cleared = _poll_task(ha, spec["id"], lambda t: t.get("next_due") is None)
    assert len(cleared["completions"]) == 1


def test_the_notes_are_rendered_again_from_the_reading_that_armed_the_task(ha, specs):
    """The note must describe the reading that armed the task, not an older one.

    Notes are rendered by the reconcile pass, which runs on registry changes — not on
    state changes. A note that quotes the entity ("{{ state }} hours left") therefore
    froze at whatever the entity read when the task was made. The watcher re-renders
    it on the arm transition, so the note a person opens matches the reason it is
    there.
    """
    _set_flag(ha, False)
    spec = specs(
        _tank_spec(
            name="Water tank reading",
            task_template={
                "name_template": "Fill {{ friendly_name }}",
                "notes_template": "{{ entity_id }} reads {{ state }}.",
            },
        )
    )
    task = _one_task(ha, spec["id"])
    assert task["notes"] == f"{TANK} reads off."
    _let_the_watcher_subscribe()

    _set_flag(ha, True)
    armed = _poll_task(ha, spec["id"], lambda t: t.get("next_due") is not None)
    assert armed["notes"] == f"{TANK} reads on.", (
        "the note still quotes the reading from creation time"
    )


def test_a_label_change_on_the_spec_reaches_its_task_and_keeps_a_hand_added_label(
    ha, specs
):
    """Saving the spec's task labels adds and removes them on the task it made.

    The diff runs in the store at save time, the one place both label sets are
    known. A label a person put on the task by hand is not the spec's, so it stays
    (#378).
    """
    template = {"name_template": "Fill {{ friendly_name }}", "notes_template": ""}
    spec = specs(
        _tank_spec(
            name="Water tank labels",
            task_template={**template, "labels": ["hk_leak"]},
        )
    )
    task = _one_task(ha, spec["id"])
    assert task["labels"] == ["hk_leak"]
    assert "labels" not in task["managed_by"]["locked_fields"]

    call_service(
        ha,
        "home_keeper",
        "update_task",
        {"task_id": task["id"], "labels": ["hk_leak", "hk_upstairs"]},
    )
    _poll_task(ha, spec["id"], lambda t: "hk_upstairs" in t["labels"])

    _update_spec(
        ha, spec["id"], {"task_template": {**template, "labels": ["hk_urgent"]}}
    )
    after = _poll_task(ha, spec["id"], lambda t: "hk_urgent" in t["labels"])
    assert after["labels"] == ["hk_upstairs", "hk_urgent"]


def test_a_hand_written_note_survives_a_pass_when_the_spec_has_no_notes_template(
    ha, specs
):
    """A spec with no notes template no longer owns the notes, so it keeps them.

    Before, each pass wrote the empty render onto the task, and a note a person
    wrote was gone at the next registry event.
    """
    spec = specs(_battery_spec(name="Remote battery notes"))
    task = _one_task(ha, spec["id"])
    assert "notes" not in task["managed_by"]["locked_fields"]

    call_service(
        ha,
        "home_keeper",
        "update_task",
        {"task_id": task["id"], "notes": "Spare cells are in the hall drawer"},
    )
    _poll_task(
        ha, spec["id"], lambda t: t["notes"] == "Spare cells are in the hall drawer"
    )

    # A spec save runs a reconcile pass over the task.
    _update_spec(ha, spec["id"], {"description": "Renamed description"})
    _let_the_watcher_subscribe()
    kept = _one_task(ha, spec["id"])
    assert kept["notes"] == "Spare cells are in the hall drawer"


def test_a_spec_with_a_notes_template_locks_the_notes(ha, specs):
    """The template rewrites the notes, so a hand edit is refused rather than lost."""
    _set_flag(ha, False)
    spec = specs(_tank_spec(name="Water tank locked notes"))
    task = _one_task(ha, spec["id"])
    assert "notes" in task["managed_by"]["locked_fields"]

    call_service(
        ha, "home_keeper", "update_task", {"task_id": task["id"], "notes": "by hand"}
    )
    assert _one_task(ha, spec["id"])["notes"] == f"Reported by {TANK}."


def test_a_profile_selects_the_tasks_of_one_declarative_companion(ha, specs):
    """``home_keeper:declarative:<spec_id>`` in a Profile selects that spec's tasks.

    Checked through the Profile's count sensor, which the backend matcher feeds, so
    a real Profile over a real materialized task is what is counted (#378).
    """
    from conftest import get_state
    from ha_registry import entity_registry

    spec = specs(_battery_spec(name="Remote battery profile"))
    # A Profile counts only a task with a due date, and the battery flag is already
    # on, so the watcher arms the task on its first evaluation.
    _poll_task(ha, spec["id"], lambda t: t.get("next_due") is not None)
    before = call_service(ha, "home_keeper", "list_profiles", {}, return_response=True)
    saved = before.get("service_response", before).get("profiles", [])
    key = f"home_keeper:declarative:{spec['id']}"
    probe = {
        "id": "it_declarative_profile",
        "name": "Declarative probe",
        "filter": {"status": "all", "companions": [key]},
    }
    excluded = {
        "id": "it_declarative_excluded",
        "name": "Declarative excluded",
        "filter": {
            "status": "all",
            "companions": ["home_keeper"],
            "exclude_companions": [key],
        },
    }

    def _count(unique_id):
        for entry in entity_registry(ha):
            if entry.get("unique_id") == unique_id:
                state = get_state(ha, entry["entity_id"])
                return state and state["attributes"].get("total")
        return None

    call_service(
        ha, "home_keeper", "set_options", {"profiles": [*saved, probe, excluded]}
    )
    try:
        deadline = time.monotonic() + SETTLE
        total = None
        while time.monotonic() < deadline:
            total = _count("home_keeper_profile_it_declarative_profile_tasks")
            if total == 1:
                break
            time.sleep(1)
        assert total == 1, f"the Profile should count the one task, got {total}"
        tasks_of_spec = {t["id"] for t in _spec_tasks(ha, spec["id"])}
        home_keeper_tasks = [
            t
            for t in _list_tasks(ha)
            if (t.get("managed_by") or {}).get("integration") == "home_keeper"
            and t.get("enabled", True)
            and t.get("next_due")
            and t["id"] not in tasks_of_spec
        ]
        excluded_total = _count("home_keeper_profile_it_declarative_excluded_tasks")
        assert excluded_total == len(home_keeper_tasks), (
            "excluding the spec key drops its task and keeps every other one"
        )
    finally:
        call_service(ha, "home_keeper", "set_options", {"profiles": saved})


def test_a_device_backed_companion_arms_on_a_condition_that_is_already_true(ha, specs):
    """A companion made for a condition standing right now must arm, device or not.

    This is the case the device-less tests above cannot see. The battery reads 42%,
    the companion wants ``<= 50``, and the task it makes owns per-task entities — so the
    reconciler reloads the entry, the reload re-runs setup, and setup calls
    ``SensorTaskWatcher.async_baseline``. That pass records every already-matching
    sensor task as met-without-a-crossing, which is right after a restart and wrong
    for a task made a second ago: it would eat the rising edge and leave the task
    dormant until the battery recovered and dropped again.

    The reconciler therefore names the ids it materialized
    (``sensor_watcher.async_mark_tasks_new``, held on ``hass.data`` so it survives the
    reload) and the baseline leaves their edge unset. The first evaluation then reads
    the standing 42% as a fresh crossing and arms.
    """
    spec = specs(_device_battery_spec())
    task = _one_task(ha, spec["id"])
    assert task["source"]["declarative_companion"]["entity_id"] == DEVICE_BATTERY
    assert task["device_id"], (
        "the whole point of this test is the device-backed reload path; "
        "without a device the reconciler never reloads"
    )
    # The other half of the completion contract: this companion does not clear on
    # recover, so nothing else will ever close the task and Done stays the user's.
    assert task["managed_by"]["completion_blocked"] is False
    assert "completion_prompt" not in task["managed_by"]

    armed = _poll_task(ha, spec["id"], lambda t: t.get("next_due") is not None)
    assert armed["id"] == task["id"], "arming must not replace the task"


def _rename_entity(ha, entity_id, new_entity_id):
    """Change an entity id in the registry, as a person does in the entity settings."""
    token = ha.headers["Authorization"].split(" ", 1)[1]
    reply = ws_send(
        token,
        {
            "type": "config/entity_registry/update",
            "entity_id": entity_id,
            "new_entity_id": new_entity_id,
        },
    )
    assert reply.get("success"), reply


def test_a_companion_matches_by_translation_key_and_keeps_the_task_on_a_rename(
    ha, specs
):
    """The key the integration sets is what matches, not the entity id.

    The stub's battery sensor carries ``translation_key = "battery_level"``. The spec
    names no domain and no regex, only the key, and its ``task_names`` table gives the
    task its name through ``{{ task_name }}``. Renaming the entity id must leave the
    same task in place, bound to the new id: that is the whole reason to match on the
    key.
    """
    spec = specs(
        _device_battery_spec(
            selection={
                "target_integration": "home_keeper_battery_notes",
                "translation_keys": ["battery_level"],
            },
            task_template={
                "name_template": "{{ task_name }} on {{ device_name }}",
                "notes_template": "Key {{ translation_key }}",
                "task_names": {"battery_level": "Swap the battery"},
            },
        )
    )
    assert spec["selection"]["translation_keys"] == ["battery_level"]
    task = _one_task(ha, spec["id"])
    assert task["source"]["declarative_companion"]["entity_id"] == DEVICE_BATTERY
    assert task["name"].startswith("Swap the battery on "), task["name"]
    assert task["notes"] == "Key battery_level"

    renamed = "sensor.e2e_battery_renamed_for_test"
    _rename_entity(ha, DEVICE_BATTERY, renamed)
    try:
        moved = _poll_task(
            ha,
            spec["id"],
            lambda t: t["source"]["declarative_companion"]["entity_id"] == renamed,
        )
        assert moved["id"] == task["id"], "a rename must not replace the task"
        assert moved["sensor"]["entity_id"] == renamed
    finally:
        _rename_entity(ha, renamed, DEVICE_BATTERY)


def test_the_key_list_names_the_keys_of_an_integration(ha):
    """The dialog's key list reads the real entity registry.

    The Battery Notes stub's one sensor has ``translation_key = "battery_level"``, so
    the list for that integration holds that key, once, with the sensor as example.
    """
    token = ha.headers["Authorization"].split(" ", 1)[1]
    reply = ws_send(
        token,
        {
            "type": "home_keeper/list_entity_keys",
            "integration": "home_keeper_battery_notes",
        },
    )
    assert reply.get("success"), reply
    keys = reply["result"]["keys"]
    assert [k["key"] for k in keys] == ["battery_level"], keys
    assert keys[0]["count"] == 1
    assert keys[0]["example_entity_id"] == DEVICE_BATTERY
    # A domain the stub has no entity in gives an empty list, not an error.
    reply = ws_send(
        token,
        {
            "type": "home_keeper/list_entity_keys",
            "integration": "home_keeper_battery_notes",
            "domain": "binary_sensor",
        },
    )
    assert reply["result"] == {"keys": [], "without_key": 0}


def test_the_preset_list_counts_the_entities_each_integration_preset_matches(ha):
    """The picker puts an integration preset first only when an entity matches it.

    The Tuya Local stub has one sensor with the ``filter_life`` key, so its preset
    matches 1 entity. The container has no device for the other integration presets,
    so each of those counts 0. A general preset carries its count too, for the Tasks
    tab's suggestions (see the test below); the picker does not sort by it. The
    preset that the Pawsistant stub registers is counted the same way.
    """
    token = ha.headers["Authorization"].split(" ", 1)[1]
    reply = ws_send(token, {"type": "home_keeper/list_declarative_presets"})
    assert reply.get("success"), reply
    rows = reply["result"]["presets"]
    companion = {p["id"]: p["matches"] for p in rows if p["source"] == "companion"}
    assert companion == {"pawsistant/home_keeper_battery_notes_percent_low": 1}
    presets = [p for p in rows if p["source"] == "builtin"]
    integration = [p for p in presets if p["group"] == "integration"]
    general = [p for p in presets if p["group"] == "general"]
    assert len(integration) > 50
    counted = {p["id"]: p["matches"] for p in integration}
    assert counted.pop("tuya_local_percent_low") == 1
    assert set(counted.values()) == {0}
    assert general and all(isinstance(p["matches"], int) for p in general)


def test_only_these_devices_selects_the_entities_of_one_device(ha, specs):
    first = specs(_device_battery_spec())
    device_id = _one_task(ha, first["id"])["device_id"]
    assert device_id
    spec = specs(
        _device_battery_spec(
            name="Only one device",
            selection={"domain": "sensor", "device_ids": [device_id]},
        )
    )
    task = _one_task(ha, spec["id"])
    assert task["source"]["declarative_companion"]["entity_id"] == DEVICE_BATTERY


def test_a_task_that_survived_a_reload_stays_dormant_while_the_sensor_is_still_met(
    ha, specs
):
    """The rule the fix above must not break, on the same device-backed task.

    Once a task exists, an already-true condition at setup is history the user has
    dealt with: the battery is still 42% after every reload, and a task completed at
    42% must not come back each time Home Assistant restarts. Only the pass that
    *made* the task skips the baseline, and the set of just-made ids is consumed by
    the first baseline that reads it — so the second reload gets the ordinary
    treatment.

    ``test_sensor_watcher.test_a_reload_with_the_sensor_already_on_does_not_rearm``
    pins the same rule for a hand-made sensor task.
    """
    spec = specs(_device_battery_spec(name="Device battery (reload)"))
    task = _one_task(ha, spec["id"])
    _poll_task(ha, spec["id"], lambda t: t.get("next_due") is not None)

    # Somebody changes the battery. The sensor is a stub and stays at 42%.
    call_service(ha, "home_keeper", "complete_task", {"task_id": task["id"]})
    _poll_task(ha, spec["id"], lambda t: t.get("next_due") is None)

    _reload_entry(ha)
    time.sleep(20)
    after = _poll_task(ha, spec["id"], lambda t: t["id"] == task["id"])
    assert after["next_due"] is None, (
        "a reload with the sensor still below the threshold must not re-arm a task "
        "the user already dealt with"
    )


# ── (b2) device-page entities (#377) ────────────────────────────────────────


def _next_due_sensor(ha, task_id, predicate=lambda s: True, timeout=SETTLE):
    """The next-due sensor state of *task_id* once *predicate* holds for it."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        for s in list_states(ha):
            attrs = s.get("attributes", {})
            if (
                s["entity_id"].startswith("sensor.")
                and attrs.get("task_id") == task_id
                and predicate(s)
            ):
                return s
        time.sleep(2)
    raise AssertionError(f"no next-due sensor for task {task_id} matched in time")


def _mark_done_buttons(ha, label):
    """Friendly names of Mark done buttons whose entity name starts with *label*."""
    return [
        s["attributes"].get("friendly_name", "")
        for s in list_states(ha)
        if s["entity_id"].startswith("button.")
        and s["attributes"].get("friendly_name", "").endswith(f"{label}: Mark done")
    ]


def test_device_page_entities_are_named_after_the_companion(ha, specs):
    """The entity names start with the companion name, not the rendered task name.

    The task name here is "Change the <device> battery", so the old prefix put the
    device name in twice. A companion rename renames the entities as well: an
    ``updated`` reconcile op whose entity-set key changed reloads the entry.
    """
    spec = specs(_device_battery_spec(name="HK battery companion"))
    task = _one_task(ha, spec["id"])
    sensor = _next_due_sensor(ha, task["id"])
    name = sensor["attributes"]["friendly_name"]
    assert name.endswith(" HK battery companion: Next due"), name
    assert task["name"] not in name
    # This companion does not clear on recover, so the button stays.
    assert len(_mark_done_buttons(ha, "HK battery companion")) == 1

    _update_spec(ha, spec["id"], {"name": "HK battery renamed"})
    renamed = _next_due_sensor(
        ha,
        task["id"],
        lambda s: (
            s["attributes"]
            .get("friendly_name", "")
            .endswith(" HK battery renamed: Next due")
        ),
    )
    assert renamed["entity_id"] == sensor["entity_id"], "the entity_id must not change"


def test_a_companion_that_clears_itself_has_no_mark_done_button(ha, specs):
    """No button, and the service refuses a completion by hand (#377).

    The companion completes the task when the condition recovers. A Done pressed while
    the battery is still low would record work nobody did.
    """
    spec = specs(
        _device_battery_spec(
            name="HK self-clearing battery",
            trigger={
                "mode": "threshold",
                "comparison": "<=",
                "value": 50,
                "clear_on_recover": True,
            },
        )
    )
    task = _one_task(ha, spec["id"])
    assert task["managed_by"]["completion_blocked"] is True
    # The next-due sensor is the proof the per-task entities were made.
    _next_due_sensor(ha, task["id"])
    assert _mark_done_buttons(ha, "HK self-clearing battery") == []

    # Home Assistant's REST API answers a ServiceValidationError with an error
    # status; the store refused it, so no completion was recorded.
    with pytest.raises(requests.HTTPError):
        call_service(ha, "home_keeper", "complete_task", {"task_id": task["id"]})
    after = _poll_task(ha, spec["id"], lambda t: True)
    assert after.get("last_completed") == task.get("last_completed")


# ── (c) re-selection ─────────────────────────────────────────────────────────


def test_narrowing_the_selection_removes_the_task_and_widening_makes_a_new_one(
    ha, specs
):
    """The match set is the task set — and losing a match is a delete, not a pause.

    Widening again re-creates the task, but it is a **fresh** task: the orphan pass
    deletes, it does not tombstone, so completions recorded before the narrowing do
    not come back. Narrowing a live companion therefore throws history away, which is
    what this pins.
    """
    _set_flag(ha, False)
    spec = specs(_tank_spec())
    first = _one_task(ha, spec["id"])

    # Record a completion so the history has something to lose. The companion clears on
    # recover, so Done by hand is refused (#377): arm it and let the recovery clear it.
    _let_the_watcher_subscribe()
    _set_flag(ha, True)
    _poll_task(ha, spec["id"], lambda t: t.get("next_due") is not None)
    _set_flag(ha, False)
    _poll_task(ha, spec["id"], lambda t: len(t.get("completions") or []) == 1)

    # Narrow: exclude the only entity that matched. The task is orphaned and gone.
    _update_spec(
        ha,
        spec["id"],
        {
            "selection": {
                "domain": "binary_sensor",
                "device_class": "moisture",
                "exclude_entity_ids": [TANK],
            }
        },
    )
    _poll_spec_tasks(ha, spec["id"], lambda tasks: tasks == [])

    # Widen back: the entity matches again, so the companion materializes it again.
    _update_spec(
        ha,
        spec["id"],
        {"selection": {"domain": "binary_sensor", "device_class": "moisture"}},
    )
    second = _one_task(ha, spec["id"])
    assert second["id"] != first["id"], "the re-created task is a new task"
    assert second["completions"] == []
    assert second["last_completed"] is None
    assert second["name"] == "Fill HK demo water tank low"


def test_disabling_the_spec_switches_its_tasks_off_and_keeps_their_history(ha, specs):
    """``enabled: false`` stops the companion without throwing away what it recorded.

    The tasks used to be deleted, so a companion switched off for a week came back with
    every completion on its tasks gone. A disabled task is already ignored by the
    watcher and by every due-date surface, which is all "off" has to mean.
    """
    _set_flag(ha, False)
    spec = specs(_tank_spec())
    task = _one_task(ha, spec["id"])
    _let_the_watcher_subscribe()

    # Record real history first: the tank empties and is filled again, and the
    # companion's own clear-on-recover writes the completion.
    _set_flag(ha, True)
    _poll_task(ha, spec["id"], lambda t: t.get("next_due") is not None)
    _set_flag(ha, False)
    _poll_task(ha, spec["id"], lambda t: len(t.get("completions") or []) == 1)

    _update_spec(ha, spec["id"], {"enabled": False})
    off = _poll_task(ha, spec["id"], lambda t: t.get("enabled") is False)
    assert off["id"] == task["id"], "the task must survive, not be remade"
    assert len(off["completions"]) == 1, "the history must survive the switch"
    stored = [s for s in _list_specs(ha) if s["id"] == spec["id"]]
    assert stored and stored[0]["enabled"] is False, "the companion itself must survive"

    _update_spec(ha, spec["id"], {"enabled": True})
    back = _poll_task(ha, spec["id"], lambda t: t.get("enabled") is True)
    assert back["id"] == task["id"]
    assert len(back["completions"]) == 1


# ── (d) deletion ─────────────────────────────────────────────────────────────


def test_deleting_the_spec_removes_the_companion_and_every_task_it_made(ha, specs):
    _set_flag(ha, False)
    spec = specs(_tank_spec())
    _one_task(ha, spec["id"])

    _delete_spec(ha, spec["id"])

    _poll_spec_tasks(ha, spec["id"], lambda tasks: tasks == [])
    assert all(s["id"] != spec["id"] for s in _list_specs(ha))


# ── (e) already-true conditions, and a shipped preset ────────────────────────


def test_a_battery_companion_materializes_and_arms_on_the_battery_sensor(ha, specs):
    """A ``state`` companion on a live registry, on a sensor that is already ``on``.

    ``binary_sensor.hk_demo_remote_battery`` is already ``on`` when the companion is
    added, and the task **arms**. The sensor has no device, so this companion never
    reloads the entry and the first evaluation reads the standing ``on`` as a fresh
    crossing.
    ``test_a_device_backed_companion_arms_on_a_condition_that_is_already_true`` covers
    the harder path, where the reload runs the baseline in between.

    The other half of the same rule is covered by
    ``test_a_task_that_survived_a_reload_stays_dormant_while_the_sensor_is_still_met``
    and by ``test_sensor_watcher``'s
    ``test_a_reload_with_the_sensor_already_on_does_not_rearm``: once a task exists,
    a battery that is still low does not resurrect it.
    """
    spec = specs(_battery_spec())

    task = _one_task(ha, spec["id"])
    src = task["source"]["declarative_companion"]
    assert src["entity_id"] == BATTERY
    # The sensor has no device, so ``{{ device_name or friendly_name }}`` falls back.
    assert "HK demo remote battery" in task["name"]
    assert task["sensor"] == {
        "entity_id": BATTERY,
        "mode": "state",
        "state": "on",
        "clear_on_recover": True,
    }

    armed = _poll_task(ha, spec["id"], lambda t: t.get("next_due") is not None)
    assert armed["id"] == task["id"]


def test_a_shipped_preset_installs_and_materializes_as_the_picker_installs_it(
    ha, specs
):
    """A catalog preset's ``default_spec``, saved unchanged, reaches a real task.

    This is the one test that installs a **shipped** preset the way the panel's
    picker does. It reads ``default_spec`` from the catalog and hands it straight to
    ``add_declarative_companion``. A default_spec whose selection matches nothing, or
    whose trigger the store rejects, fails here instead of shipping green.

    ``test_every_preset_normalizes`` already runs every shipped default_spec through
    ``normalize_declarative_companion``, and so through ``normalize_sensor``. This
    test covers the other half: the companion materializes a task on a live registry,
    and the task arms.

    ``update.hk_demo_router_firmware`` reports ``on`` from the start, because its latest
    version differs from its installed version. ``update.hk_demo_bare_firmware`` is the
    second update entity: it has no ``latest_version``, so its notes say "unknown" and
    Home Assistant must not log a template warning for it (#653).
    """
    preset = declarative_presets.preset_by_id("firmware_update_available")
    assert preset is not None, "the firmware_update_available preset must ship"
    spec = specs(dict(preset["default_spec"]))
    assert spec["preset_id"] == "firmware_update_available"

    both = _poll_spec_tasks(ha, spec["id"], lambda tasks: len(tasks) == 2)
    by_entity = {t["source"]["declarative_companion"]["entity_id"]: t for t in both}
    assert set(by_entity) == {FIRMWARE, FIRMWARE_BARE}
    assert by_entity[FIRMWARE_BARE]["notes"] == "Latest version: unknown"
    task = by_entity[FIRMWARE]
    src = task["source"]["declarative_companion"]
    assert src["entity_id"] == FIRMWARE
    # What the preset's own ``name_template`` renders for this entity.
    assert task["name"] == "Update HK demo router firmware"
    assert task["sensor"] == {
        "entity_id": FIRMWARE,
        "mode": "state",
        "state": "on",
        "clear_on_recover": True,
    }

    armed = _poll_spec_tasks(
        ha,
        spec["id"],
        lambda tasks: any(
            t["id"] == task["id"] and t.get("next_due") is not None for t in tasks
        ),
    )
    assert any(t["id"] == task["id"] for t in armed)


# ── (f) lifecycle: disabled entities and a deleted device-backed companion ─────


def _set_entity_disabled(ha, entity_id, disabled):
    """Disable or enable an entity in the registry, as a person does in its settings."""
    token = ha.headers["Authorization"].split(" ", 1)[1]
    reply = ws_send(
        token,
        {
            "type": "config/entity_registry/update",
            "entity_id": entity_id,
            "disabled_by": "user" if disabled else None,
        },
    )
    assert reply.get("success"), reply


def _wait_for_state(ha, entity_id, timeout=120):
    """Wait until *entity_id* has a real state again (its entry reloads on enable).

    A re-enabled entity can show an ``unavailable`` placeholder before its integration
    reloads (Home Assistant 2026.11 does), so a state that exists is not enough: the
    tests that run next read the reading.
    """
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if any(
            s["entity_id"] == entity_id and s["state"] != "unavailable"
            for s in list_states(ha)
        ):
            return
        time.sleep(2)
    raise AssertionError(f"{entity_id} did not come back after it was enabled")


def test_b12_1_a_disabled_entity_pauses_its_task_and_keeps_its_history(ha, specs):
    """Disabling the matched entity switches its task off; it does not delete it.

    Home Assistant disables every entity of a device or integration that a person
    disables. The reconcile pass treated the disabled entity as gone, so it deleted
    the task and its history, and enabling the entity made a new, empty task.
    """
    spec = specs(_device_battery_spec(name="HK battery disable"))
    task = _one_task(ha, spec["id"])
    # Only a task with history is paused (#454), so record a completion first.
    call_service(ha, "home_keeper", "complete_task", {"task_id": task["id"]})
    _poll_task(ha, spec["id"], lambda t: len(t.get("completions") or []) == 1)

    _set_entity_disabled(ha, DEVICE_BATTERY, True)
    try:
        off = _poll_task(ha, spec["id"], lambda t: t.get("enabled") is False)
        assert off["id"] == task["id"], "a disabled entity must not delete the task"
        assert off["source"]["declarative_companion"].get("paused") is True
        assert len(off["completions"]) == 1, "the history must survive the disable"
    finally:
        _set_entity_disabled(ha, DEVICE_BATTERY, False)
    # Home Assistant reloads the entry of an entity that is enabled again only after
    # 30 s (RELOAD_AFTER_UPDATE_DELAY). SETTLE left 15 s for the reload and the
    # reconcile pass, and a slow CI runner went past it.
    back = _poll_task(ha, spec["id"], lambda t: t.get("enabled") is True, timeout=90)
    assert back["id"] == task["id"], "enabling the entity must bring the same task back"
    assert len(back["completions"]) == 1
    _wait_for_state(ha, DEVICE_BATTERY)


def test_454_a_disabled_entity_removes_its_task_with_no_history(ha, specs):
    """A task with no history is removed, and enabling the entity makes a new one.

    A paused task with nothing to keep only cluttered the task list (#454).
    """
    spec = specs(_device_battery_spec(name="HK battery no history"))
    task = _one_task(ha, spec["id"])

    _set_entity_disabled(ha, DEVICE_BATTERY, True)
    try:
        _poll_spec_tasks(ha, spec["id"], lambda tasks: not tasks)
    finally:
        _set_entity_disabled(ha, DEVICE_BATTERY, False)
    # The same 30 s reload delay as above.
    back = _one_task(ha, spec["id"], timeout=90)
    assert back["id"] != task["id"], "enabling the entity must make a new task"
    assert back.get("enabled", True) is True
    _wait_for_state(ha, DEVICE_BATTERY)


def test_b03_2_deleting_a_device_backed_companion_removes_its_entities(ha, specs):
    """The next-due sensor of a removed task goes at once, not at the next reload.

    The store reported that the entity set changed, and the delete did not reload,
    so the device page kept a Next due sensor and a Mark done button for a task
    that no longer existed.
    """
    spec = specs(_device_battery_spec(name="HK battery delete"))
    task = _one_task(ha, spec["id"])
    _next_due_sensor(ha, task["id"])

    _delete_spec(ha, spec["id"])

    deadline = time.monotonic() + SETTLE
    while time.monotonic() < deadline:
        left = [
            s["entity_id"]
            for s in list_states(ha)
            if s.get("attributes", {}).get("task_id") == task["id"]
        ]
        if not left:
            return
        time.sleep(2)
    raise AssertionError(f"entities of the deleted task are still there: {left}")


def test_the_preset_list_counts_the_entities_each_preset_matches(ha):
    """``list_declarative_presets`` counts each preset's matches from the registry.

    The Tasks tab suggests a preset only when it matches something, so the count has
    to come from Home Assistant's real entity registry, for the general presets as
    well as the integration ones. The container has two update entities, no Device
    Pulse and no ``_last_seen`` sensor.
    """
    token = ha.headers["Authorization"].split(" ", 1)[1]
    reply = ws_send(token, {"type": "home_keeper/list_declarative_presets"})
    assert reply.get("success"), reply
    general = ("device_pulse", "firmware_update_available", "device_stopped_reporting")
    counts = {
        p["id"]: p["matches"] for p in reply["result"]["presets"] if p["id"] in general
    }
    assert counts == {
        "device_pulse": 0,
        "firmware_update_available": 2,
        "device_stopped_reporting": 0,
    }
