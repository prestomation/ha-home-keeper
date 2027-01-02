"""Unit tests for the pure declarative-companion surface.

Covers the spec-shape module (spec normalization, entity selection,
reconciler diff, dedupe key) and the shipped presets (round-tripping every
preset through the normalizer to guarantee they stay valid). The HA-bound
reconciler (``declarative_companion_sync.py``) — with its entity-registry
snapshot builder and Jinja rendering — is exercised by the integration suite.
"""

from datetime import datetime, timedelta, timezone

import hk_backend_i18n as backend_i18n
import hk_declarative_companions as dc
import hk_declarative_presets as presets
import pytest
from asserts import raises_exactly
from hk_models import TaskValidationError

TZ = timezone(timedelta(hours=-4))
NOW = datetime(2026, 6, 19, 9, tzinfo=TZ)
ENTRY = "cfg_entry_1"


# --- Fixtures ---------------------------------------------------------------


def _spec(**over):
    """Minimum viable spec dict, one field overridable at a time."""
    base = {
        "name": "Test spec",
        "selection": {
            "target_integration": "device_pulse",
            "entity_regex": r".*_total_failed_pings$",
        },
        "trigger": {
            "mode": "threshold",
            "comparison": ">",
            "value": 0,
            "for_seconds": 3600,
            "clear_on_recover": True,
        },
        "task_template": {
            "name_template": "Check on {{ friendly_name }}",
            "notes_template": "",
        },
    }
    base.update(over)
    return base


def _entity(entity_id, *, platform="device_pulse", domain="sensor", **over):
    """A registry-snapshot entry."""
    entry = {
        "entity_registry_id": f"reg_{entity_id.split('.')[-1]}",
        "entity_id": entity_id,
        "platform": platform,
        "domain": domain,
        "device_class": None,
        "original_device_class": None,
        "device_id": over.get("device_id"),
        "area_id": over.get("area_id"),
        "labels": over.get("labels", set()),
        "disabled": over.get("disabled", False),
        "name": over.get("name"),
        "original_name": over.get("original_name"),
        "translation_key": over.get("translation_key"),
    }
    entry.update({k: v for k, v in over.items() if k in entry})
    return entry


def _snapshot(*entities):
    return {"entities": list(entities)}


# --- Spec normalization -----------------------------------------------------


def test_normalize_assigns_id_if_missing():
    spec = dc.normalize_declarative_companion(_spec())
    assert spec["id"]  # uuid4 hex assigned


def test_normalize_preserves_explicit_id():
    spec = dc.normalize_declarative_companion(_spec(id="explicit-id"))
    assert spec["id"] == "explicit-id"


def test_normalize_carries_defaults():
    spec = dc.normalize_declarative_companion(_spec())
    assert spec["enabled"] is True
    assert spec["description"] == ""
    assert spec["preset_id"] is None
    assert spec["per_entity_overrides"] == {}


def test_normalize_carries_created_updated_when_present():
    spec = dc.normalize_declarative_companion(
        _spec(created="2026-01-01T00:00:00Z", updated="2026-06-01T00:00:00Z")
    )
    assert spec["created"] == "2026-01-01T00:00:00Z"
    assert spec["updated"] == "2026-06-01T00:00:00Z"


@pytest.mark.parametrize(
    "over",
    [
        {"name": ""},  # empty name
        {"name": "x" * 101},  # too long
        {"description": "y" * 501},  # description too long
        {"selection": {"entity_regex": "["}},  # invalid regex
        {"selection": {"entity_regex": "x" * 201}},  # regex too long
        {"selection": "not-a-mapping"},  # bad selection type
        {"trigger": {"mode": "bogus"}},  # bad trigger mode
        {"trigger": {}},  # missing mode fields
        {"task_template": {"name_template": ""}},  # missing name_template
        {"task_template": {"name_template": "x" * 201}},  # name_template too long
        {"task_template": {"name_template": "x", "notes_template": "y" * 2001}},
        {"per_entity_overrides": [1, 2, 3]},  # bad type
    ],
)
def test_normalize_rejects_malformed(over):
    with pytest.raises(TaskValidationError):
        dc.normalize_declarative_companion(_spec(**over))


def test_normalize_trigger_allows_missing_entity_id():
    """Spec triggers never carry entity_id — the reconciler stamps it per match."""
    spec = dc.normalize_declarative_companion(_spec())
    assert "entity_id" not in spec["trigger"]


def test_normalize_passes_allow_missing_template_through():
    """The preview reads a draft mid-typing, so an empty Jinja box is not a mistake.

    The flag has to reach ``models.normalize_sensor``: dropping it on the floor here
    would look like it worked and still fail the preview.
    """
    draft = _spec(trigger={"mode": "template", "template": ""})
    spec = dc.normalize_declarative_companion(draft, allow_missing_template=True)
    assert spec["trigger"] == {"mode": "template", "template": ""}


def test_normalize_requires_a_template_by_default():
    """Saving a spec still refuses a blank template — only the preview waives it."""
    with raises_exactly(TaskValidationError, "sensor.template is required"):
        dc.normalize_declarative_companion(
            _spec(trigger={"mode": "template", "template": ""})
        )


# ── validation-error exact messages ────────────────────────────────────────
# Every message the panel echoes back to the user is asserted verbatim so a
# mutation that swaps the string for ``None`` / ``XX...XX`` / uppercase is
# caught. Each of the ``_clean_str`` call-site tests below also pins the
# field-name argument (``"id"`` / ``"name"`` / ``"description"`` /
# ``"preset_id"``) that gets mutated independently.


def test_normalize_rejects_non_mapping_input_exact_message():
    with raises_exactly(
        TaskValidationError, "a declarative companion requires a mapping"
    ):
        dc.normalize_declarative_companion("not-a-mapping")


def test_normalize_id_non_string_names_id_field():
    with raises_exactly(TaskValidationError, "id must be a string"):
        dc.normalize_declarative_companion(_spec(id=42))


def test_normalize_id_boundary_max_100_chars():
    # ``_clean_str(..., "id", 100)`` — a mutant that shifts the max to 101
    # would accept a 101-char id; the exact-message boundary catches it.
    spec = dc.normalize_declarative_companion(_spec(id="i" * 100))
    assert spec["id"] == "i" * 100
    with raises_exactly(TaskValidationError, "id must be <= 100 characters"):
        dc.normalize_declarative_companion(_spec(id="i" * 101))


def test_normalize_name_non_string_names_name_field():
    with raises_exactly(TaskValidationError, "name must be a string"):
        dc.normalize_declarative_companion(_spec(name=42))


def test_normalize_description_non_string_names_description_field():
    with raises_exactly(TaskValidationError, "description must be a string"):
        dc.normalize_declarative_companion(_spec(description=42))


def test_normalize_preset_id_non_string_names_preset_id_field():
    with raises_exactly(TaskValidationError, "preset_id must be a string"):
        dc.normalize_declarative_companion(_spec(preset_id=42))


def test_normalize_preset_id_boundary_max_100_chars():
    spec = dc.normalize_declarative_companion(_spec(preset_id="p" * 100))
    assert spec["preset_id"] == "p" * 100
    with raises_exactly(TaskValidationError, "preset_id must be <= 100 characters"):
        dc.normalize_declarative_companion(_spec(preset_id="p" * 101))


def test_normalize_per_entity_overrides_empty_string_normalizes_to_empty_dict():
    # ``overrides in (None, "", {})`` — a mutant that swaps ``""`` for
    # ``"XXXX"`` sends a real empty string through the ``isinstance(...,
    # dict)`` gate and raises instead of the None/""/dict short-circuit.
    spec = dc.normalize_declarative_companion(_spec(per_entity_overrides=""))
    assert spec["per_entity_overrides"] == {}


def test_normalize_per_entity_overrides_non_mapping_exact_message():
    with raises_exactly(TaskValidationError, "per_entity_overrides must be a mapping"):
        dc.normalize_declarative_companion(_spec(per_entity_overrides="not-a-mapping"))


def test_normalize_created_must_be_string_exact_message():
    with raises_exactly(TaskValidationError, "created must be an ISO timestamp string"):
        dc.normalize_declarative_companion(_spec(created=1234567890))


def test_normalize_updated_must_be_string_exact_message():
    with raises_exactly(TaskValidationError, "updated must be an ISO timestamp string"):
        dc.normalize_declarative_companion(_spec(updated=1234567890))


def test_normalize_deduplicates_id_lists():
    spec = dc.normalize_declarative_companion(
        _spec(
            selection={
                "target_integration": "device_pulse",
                "exclude_entity_ids": ["a", "b", "a", "  b  ", ""],
            }
        )
    )
    assert spec["selection"]["exclude_entity_ids"] == ["a", "b"]


def test_normalize_id_list_rejects_non_strings():
    with pytest.raises(TaskValidationError):
        dc.normalize_declarative_companion(
            _spec(selection={"exclude_entity_ids": [1, 2]})
        )


def test_normalize_task_template_drops_the_keys_nothing_ever_read():
    # ``category`` and ``priority`` were validated, stored and exported, and no task
    # was ever stamped with either — a Home Keeper task has no such field. They are
    # dropped rather than refused, so a spec saved while the service still advertised
    # them still loads instead of being thrown away whole.
    spec = dc.normalize_declarative_companion(
        _spec(
            task_template={
                "name_template": "Fix {{ friendly_name }}",
                "category": "plumbing",
                "priority": "3",
            }
        )
    )
    assert spec["task_template"] == {
        "name_template": "Fix {{ friendly_name }}",
        "notes_template": "",
        "labels": [],
    }


def test_normalize_enabled_coerces_bool():
    assert dc.normalize_declarative_companion(_spec(enabled=0))["enabled"] is False
    assert dc.normalize_declarative_companion(_spec(enabled=1))["enabled"] is True


# --- Selection --------------------------------------------------------------


def _normalized_spec(**over):
    return dc.normalize_declarative_companion(_spec(**over))


def test_expand_matches_target_integration_and_regex():
    spec = _normalized_spec()
    entities = _snapshot(
        _entity("sensor.hub_total_failed_pings"),
        _entity("sensor.router_temperature"),  # regex miss
        _entity("sensor.other_total_failed_pings", platform="mqtt"),  # platform miss
    )
    matches = dc.expand_spec(spec, entities)
    assert len(matches) == 1
    (spec_id, ent_reg_id), match = next(iter(matches.items()))
    assert spec_id == spec["id"]
    assert ent_reg_id == "reg_hub_total_failed_pings"
    assert match["sensor"]["entity_id"] == "sensor.hub_total_failed_pings"
    # Sensor block carries the trigger template + stamped entity_id.
    assert match["sensor"]["mode"] == "threshold"


# --- Selection by translation key -------------------------------------------


def _keyed_spec(keys, **selection):
    return _normalized_spec(
        selection={
            "target_integration": "roborock",
            **selection,
            "translation_keys": keys,
        }
    )


def test_translation_keys_normalize_to_a_trimmed_deduped_list():
    spec = _keyed_spec([" filter_time_left ", "filter_time_left", "", "side_brush"])
    assert spec["selection"]["translation_keys"] == ["filter_time_left", "side_brush"]


def test_translation_keys_accept_a_single_string():
    spec = _keyed_spec("filter_time_left")
    assert spec["selection"]["translation_keys"] == ["filter_time_left"]


def test_empty_translation_keys_are_not_stored():
    spec = _keyed_spec([])
    assert "translation_keys" not in spec["selection"]


def test_translation_keys_refuse_a_non_list():
    with raises_exactly(
        dc.DeclarativeCompanionValidationError,
        "selection.translation_keys must be a list",
    ):
        _keyed_spec({"a": 1})


def test_translation_keys_refuse_too_many_entries():
    keys = [f"k{i}" for i in range(101)]
    with raises_exactly(
        dc.DeclarativeCompanionValidationError,
        "selection.translation_keys must have <= 100 entries",
    ):
        _keyed_spec(keys)
    # 100 is the limit, not past it.
    assert len(_keyed_spec(keys[:100])["selection"]["translation_keys"]) == 100


def test_translation_keys_refuse_a_key_that_is_too_long():
    with raises_exactly(
        dc.DeclarativeCompanionValidationError,
        "selection.translation_keys entries must be <= 100 characters",
    ):
        _keyed_spec(["k" * 101])
    assert _keyed_spec(["k" * 100])["selection"]["translation_keys"] == ["k" * 100]


def test_expand_matches_translation_key_whatever_the_entity_id():
    spec = _keyed_spec(["filter_time_left", "side_brush_time_left"])
    entities = _snapshot(
        # A German install and a renamed entity: the ids say nothing about the key.
        _entity(
            "sensor.s7_filter_verbleibende_zeit",
            platform="roborock",
            translation_key="filter_time_left",
        ),
        _entity(
            "sensor.kitchen_vacuum_brush",
            platform="roborock",
            translation_key="side_brush_time_left",
        ),
        _entity(
            "sensor.s7_battery", platform="roborock", translation_key="battery"
        ),  # other key
        _entity("sensor.s7_status", platform="roborock"),  # no key at all
        _entity(
            "sensor.other_filter_time_left",
            platform="ecovacs",
            translation_key="filter_time_left",
        ),  # other integration
    )
    matched = {
        m["entity"]["entity_id"] for m in dc.expand_spec(spec, entities).values()
    }
    assert matched == {
        "sensor.s7_filter_verbleibende_zeit",
        "sensor.kitchen_vacuum_brush",
    }


def test_translation_keys_combine_with_the_regex():
    spec = _keyed_spec(["filter_time_left"], entity_regex=r"sensor\.s7_.*")
    entities = _snapshot(
        _entity(
            "sensor.s7_filter", platform="roborock", translation_key="filter_time_left"
        ),
        _entity(
            "sensor.q5_filter", platform="roborock", translation_key="filter_time_left"
        ),
    )
    matched = {
        m["entity"]["entity_id"] for m in dc.expand_spec(spec, entities).values()
    }
    assert matched == {"sensor.s7_filter"}


# --- Task names -------------------------------------------------------------


def _named_spec(task_names):
    return _normalized_spec(
        task_template={
            "name_template": "{{ task_name }}",
            "notes_template": "",
            "task_names": task_names,
        }
    )


def test_task_names_are_trimmed_and_blank_names_dropped():
    spec = _named_spec(
        {" filter_time_left ": " Replace filter ", "side": "  ", " ": "x"}
    )
    assert spec["task_template"]["task_names"] == {"filter_time_left": "Replace filter"}


def test_empty_task_names_are_not_stored():
    assert "task_names" not in _named_spec({})["task_template"]
    assert "task_names" not in _named_spec(None)["task_template"]


def test_an_empty_string_for_task_names_stores_nothing():
    assert "task_names" not in _named_spec("")["task_template"]


def test_task_names_refuse_a_non_string_key():
    with raises_exactly(
        dc.DeclarativeCompanionValidationError,
        "task_template.task_names keys must be strings",
    ):
        _named_spec({1: "Replace filter"})


def test_a_blank_key_is_skipped_and_the_keys_after_it_are_kept():
    spec = _named_spec({"  ": "Orphan", "filter_time_left": "Replace filter"})
    assert spec["task_template"]["task_names"] == {"filter_time_left": "Replace filter"}


def test_task_names_refuse_a_non_mapping():
    with raises_exactly(
        dc.DeclarativeCompanionValidationError,
        "task_template.task_names must be a mapping",
    ):
        _named_spec(["Replace filter"])


def test_task_names_refuse_a_non_string_name():
    with raises_exactly(
        dc.DeclarativeCompanionValidationError,
        "task_template.task_names value must be a string",
    ):
        _named_spec({"filter_time_left": 3})


def test_task_names_refuse_a_name_that_is_too_long():
    with raises_exactly(
        dc.DeclarativeCompanionValidationError,
        "task_template.task_names value must be <= 100 characters",
    ):
        _named_spec({"filter_time_left": "x" * 101})
    assert _named_spec({"k": "x" * 100})["task_template"]["task_names"] == {
        "k": "x" * 100
    }


def test_task_names_refuse_too_many_entries():
    names = {f"k{i}": "Name" for i in range(101)}
    with raises_exactly(
        dc.DeclarativeCompanionValidationError,
        "task_template.task_names must have <= 100 entries",
    ):
        _named_spec(names)


def test_task_name_for_reads_the_entry_key():
    template = {"task_names": {"filter_time_left": "Replace filter"}}
    entry = _entity("sensor.a", translation_key="filter_time_left")
    assert dc.task_name_for(template, entry, "Filter time left") == "Replace filter"


def test_task_name_for_falls_back_when_the_key_has_no_name():
    template = {"task_names": {"filter_time_left": "Replace filter"}}
    other = _entity("sensor.a", translation_key="side_brush_time_left")
    keyless = _entity("sensor.b")
    assert dc.task_name_for(template, other, "Side brush") == "Side brush"
    assert dc.task_name_for(template, keyless, "Sensor B") == "Sensor B"
    assert dc.task_name_for({}, other, "Side brush") == "Side brush"


def test_expand_filters_by_device_class():
    spec = _normalized_spec(
        selection={
            "domain": "binary_sensor",
            "device_class": "battery",
        }
    )
    entities = _snapshot(
        _entity(
            "binary_sensor.motion_battery",
            platform="zha",
            domain="binary_sensor",
            device_class="battery",
        ),
        _entity(
            "binary_sensor.door_motion",
            platform="zha",
            domain="binary_sensor",
            device_class="motion",
        ),
    )
    matches = dc.expand_spec(spec, entities)
    assert len(matches) == 1
    key = next(iter(matches))
    assert matches[key]["entity"]["entity_id"] == "binary_sensor.motion_battery"


def test_expand_filters_by_original_device_class_fallback():
    """A user-overridden entity keeps the platform's original device_class."""
    spec = _normalized_spec(
        selection={"domain": "binary_sensor", "device_class": "battery"}
    )
    entities = _snapshot(
        _entity(
            "binary_sensor.foo",
            platform="mqtt",
            domain="binary_sensor",
            device_class=None,
            original_device_class="battery",
        )
    )
    matches = dc.expand_spec(spec, entities)
    assert len(matches) == 1


def test_expand_skips_disabled_entities():
    spec = _normalized_spec(selection={"target_integration": "device_pulse"})
    entities = _snapshot(
        _entity("sensor.on"),
        _entity("sensor.off", disabled=True),
    )
    matches = dc.expand_spec(spec, entities)
    assert len(matches) == 1


def test_expand_never_matches_home_keeper_own_entities():
    """Loop guard: broad regex would fan out over per-task device entities."""
    spec = _normalized_spec(selection={"entity_regex": ".*"})
    entities = _snapshot(
        _entity("sensor.hub_total_failed_pings"),
        _entity("sensor.some_task_status", platform="home_keeper"),
    )
    matches = dc.expand_spec(spec, entities)
    assert all(m["entity"]["platform"] != "home_keeper" for m in matches.values())


def test_expand_applies_exclude_lists():
    spec = _normalized_spec(
        selection={
            "target_integration": "device_pulse",
            "exclude_entity_ids": ["sensor.excluded_total_failed_pings"],
            "exclude_device_ids": ["dev_bad"],
            "exclude_area_ids": ["area_bad"],
        }
    )
    entities = _snapshot(
        _entity("sensor.kept_total_failed_pings"),
        _entity("sensor.excluded_total_failed_pings"),
        _entity("sensor.on_bad_device_total_failed_pings", device_id="dev_bad"),
        _entity("sensor.on_bad_area_total_failed_pings", area_id="area_bad"),
    )
    matches = dc.expand_spec(spec, entities)
    kept = [m["entity"]["entity_id"] for m in matches.values()]
    assert kept == ["sensor.kept_total_failed_pings"]


@pytest.mark.parametrize(
    ("own", "device", "expected"),
    [
        ("garage", "kitchen", "garage"),  # the entity's own area wins
        (None, "kitchen", "kitchen"),  # no own area: the device's area
        ("", "kitchen", "kitchen"),  # an empty own area counts as none
        (None, None, None),  # neither: no area
    ],
)
def test_effective_area_id_falls_back_to_the_device_area(own, device, expected):
    assert dc.effective_area_id(own, device) == expected


@pytest.mark.parametrize(
    ("own", "device", "expected"),
    [
        (["a"], ["b"], {"a", "b"}),  # both sets join
        (None, ["b"], {"b"}),  # no own labels: the device's labels
        (["a"], None, {"a"}),  # no device: the entity's own labels
        (None, None, set()),
    ],
)
def test_effective_labels_join_the_device_labels(own, device, expected):
    assert dc.effective_labels(own, device) == expected


def test_expand_label_exclusion_reaches_an_entity_by_its_device_label():
    """A device label excludes the device's entities, as in Problem sensor sync."""
    spec = _normalized_spec(
        selection={"target_integration": "device_pulse", "exclude_label_ids": ["skip"]}
    )
    entities = _snapshot(
        _entity(
            "sensor.garage_total_failed_pings",
            labels=dc.effective_labels(None, ["skip"]),
        ),
        _entity("sensor.hall_total_failed_pings"),
    )
    kept = [m["entity"]["entity_id"] for m in dc.expand_spec(spec, entities).values()]
    assert kept == ["sensor.hall_total_failed_pings"]


def test_expand_area_filters_reach_an_entity_in_its_device_area():
    """The sync projects the effective area, so a device-area entity is filtered.

    Before #373 the projection carried only the entity's own area, and an entity
    that took its area from its device matched no area filter at all.
    """
    in_garage = dc.effective_area_id(None, "garage")
    include = _normalized_spec(
        selection={"target_integration": "device_pulse", "area_ids": ["garage"]}
    )
    exclude = _normalized_spec(
        selection={"target_integration": "device_pulse", "exclude_area_ids": ["garage"]}
    )
    entities = _snapshot(
        _entity("sensor.garage_total_failed_pings", area_id=in_garage),
        _entity("sensor.hall_total_failed_pings", area_id="hall"),
    )
    kept_in = [
        m["entity"]["entity_id"] for m in dc.expand_spec(include, entities).values()
    ]
    kept_out = [
        m["entity"]["entity_id"] for m in dc.expand_spec(exclude, entities).values()
    ]
    assert kept_in == ["sensor.garage_total_failed_pings"]
    assert kept_out == ["sensor.hall_total_failed_pings"]


def test_expand_applies_area_and_label_include_filters():
    spec = _normalized_spec(
        selection={
            "target_integration": "device_pulse",
            "area_ids": ["office"],
            "label_ids": ["monitored"],
        }
    )
    entities = _snapshot(
        _entity(
            "sensor.office_total_failed_pings",
            area_id="office",
            labels={"monitored"},
        ),
        _entity(
            "sensor.bedroom_total_failed_pings",
            area_id="bedroom",
            labels={"monitored"},
        ),
        _entity(
            "sensor.office_unmonitored_total_failed_pings",
            area_id="office",
            labels={"other"},
        ),
    )
    matches = dc.expand_spec(spec, entities)
    kept = [m["entity"]["entity_id"] for m in matches.values()]
    assert kept == ["sensor.office_total_failed_pings"]


def test_expand_hard_caps_matches():
    spec = _normalized_spec(selection={"entity_regex": ".*"})
    # Well over MAX_DECLARATIVE_MATCH_HARD (500).
    entities = _snapshot(
        *(
            _entity(f"sensor.x_{i}_total_failed_pings", platform="device_pulse")
            for i in range(600)
        )
    )
    with pytest.raises(TaskValidationError):
        dc.expand_spec(spec, entities)


def test_expand_at_hard_cap_still_accepts():
    # ``if len(matches) > MAX`` — a mutant that shifts to ``>= MAX`` would
    # reject at exactly the cap. Pin that the cap itself is inclusive.
    spec = _normalized_spec(selection={"entity_regex": ".*"})
    entities = _snapshot(
        *(
            _entity(f"sensor.x_{i}_total_failed_pings", platform="device_pulse")
            for i in range(dc.MAX_DECLARATIVE_MATCH_HARD)
        )
    )
    matches = dc.expand_spec(spec, entities)
    assert len(matches) == dc.MAX_DECLARATIVE_MATCH_HARD


def test_expand_hard_cap_error_names_spec_and_hint():
    spec = _normalized_spec(name="My spec")
    entities = _snapshot(
        *(
            _entity(f"sensor.x_{i}_total_failed_pings", platform="device_pulse")
            for i in range(dc.MAX_DECLARATIVE_MATCH_HARD + 1)
        )
    )
    with raises_exactly(
        TaskValidationError,
        f"spec 'My spec' matches more than "
        f"{dc.MAX_DECLARATIVE_MATCH_HARD} entities; narrow the selection",
    ):
        dc.expand_spec(spec, entities)


def test_expand_continues_past_non_matching_entities():
    # The skip on a non-matching entity is ``continue``, not ``break`` — a
    # broken loop would drop every match after the first miss.
    spec = _normalized_spec()
    entities = _snapshot(
        _entity("sensor.other_state", platform="mqtt"),  # non-match first
        _entity("sensor.hub_total_failed_pings"),  # match second
    )
    matches = dc.expand_spec(spec, entities)
    assert len(matches) == 1
    (_spec_id, ent_reg_id), _ = next(iter(matches.items()))
    assert ent_reg_id == "reg_hub_total_failed_pings"


def test_expand_falls_back_to_entity_id_when_registry_id_missing():
    # ``entry.get("entity_registry_id") or entry.get("entity_id")`` — a mutant
    # that mangles the second key (``None`` / ``XX...XX`` / ``ENTITY_ID``)
    # loses the fallback path.
    spec = _normalized_spec()
    entry = _entity("sensor.hub_total_failed_pings")
    entry["entity_registry_id"] = None
    matches = dc.expand_spec(spec, _snapshot(entry))
    assert len(matches) == 1
    (((_spec_id, ent_reg_id), match),) = matches.items()
    assert ent_reg_id == "sensor.hub_total_failed_pings"
    # The dict key ``"entity_registry_id"`` on the returned meta must survive
    # (mutants 41/42 rename it).
    assert "entity_registry_id" in match
    assert match["entity_registry_id"] == "sensor.hub_total_failed_pings"


# --- Reconcile diff ---------------------------------------------------------


def _match(entity_id, spec_id):
    entry = _entity(entity_id)
    return (spec_id, entry["entity_registry_id"]), {
        "entity_registry_id": entry["entity_registry_id"],
        "entity": entry,
        "sensor": {"entity_id": entity_id, "mode": "state", "state": "on"},
    }


def _rendered(key):
    return {key: (f"Rendered {key[1]}", f"Notes for {key[1]}")}


def test_reconcile_creates_missing_tasks():
    spec = _normalized_spec()
    key, m = _match("sensor.hub_total_failed_pings", spec["id"])
    matches = {key: m}
    _new_tasks, ops, changed = dc.reconcile_declarative_tasks(
        spec,
        matches,
        tasks={},
        rendered_by_key=_rendered(key),
        config_entry_id=ENTRY,
        now=NOW,
    )
    assert changed is True
    assert len(ops) == 1
    assert ops[0][0] == "created"
    created = ops[0][1]
    assert created["name"] == "Rendered reg_hub_total_failed_pings"
    assert created["notes"] == "Notes for reg_hub_total_failed_pings"
    assert created["next_due"] is None
    assert created["source"]["declarative_companion"]["spec_id"] == spec["id"]
    assert created["managed_by"]["deletion_protected"] is True
    # The fixture's trigger sets clear_on_recover, so the companion owns the clear.
    assert created["managed_by"]["completion_blocked"] is True


def _usage_match(entity_id, spec_id):
    """A match whose binding is a meter, so the task carries a baseline."""
    key, match = _match(entity_id, spec_id)
    match["sensor"] = {"entity_id": entity_id, "mode": "usage", "target": 300}
    return key, match


def test_reconcile_keeps_the_meter_baseline_the_watcher_stamped():
    # The companion owns every key on the binding except this one: the watcher writes
    # ``baseline`` from the first live reading and moves it on each completion.
    # Rewriting the block wholesale dropped it on any registry event, so a "every 300
    # hours" companion restarted its meter over and over and could never come due.
    spec = _normalized_spec()
    key, m = _usage_match("sensor.printer_pages", spec["id"])
    stored, _ops, _changed = dc.reconcile_declarative_tasks(
        spec, {key: m}, {}, _rendered(key), config_entry_id=ENTRY, now=NOW
    )
    tid = next(iter(stored))
    stored[tid]["sensor"]["baseline"] = 1000.0

    new_tasks, ops, changed = dc.reconcile_declarative_tasks(
        spec, {key: m}, stored, _rendered(key), config_entry_id=ENTRY, now=NOW
    )
    assert new_tasks[tid]["sensor"]["baseline"] == 1000.0
    assert new_tasks[tid]["sensor"]["target"] == 300
    # Nothing else moved, so the pass reports no change and writes nothing.
    assert changed is False
    assert ops == []


def test_reconcile_drops_the_baseline_when_the_companion_leaves_meter_mode():
    # ``baseline`` is a usage-only field, so carrying it into a threshold binding
    # would make the task fail validation on its next write.
    spec = _normalized_spec()
    key, m = _usage_match("sensor.printer_pages", spec["id"])
    stored, _ops, _changed = dc.reconcile_declarative_tasks(
        spec, {key: m}, {}, _rendered(key), config_entry_id=ENTRY, now=NOW
    )
    tid = next(iter(stored))
    stored[tid]["sensor"]["baseline"] = 1000.0

    m["sensor"] = {"entity_id": "sensor.printer_pages", "mode": "state", "state": "on"}
    new_tasks, _ops, changed = dc.reconcile_declarative_tasks(
        spec, {key: m}, stored, _rendered(key), config_entry_id=ENTRY, now=NOW
    )
    assert changed is True
    assert "baseline" not in new_tasks[tid]["sensor"]


def test_reconcile_seeds_a_baseline_the_companion_states_only_on_a_fresh_task():
    # A companion may name a starting reading. It anchors the task it makes, and the
    # watcher's own anchor wins from then on — otherwise every pass would drag the
    # meter back to the seed.
    spec = _normalized_spec()
    key, m = _usage_match("sensor.printer_pages", spec["id"])
    m["sensor"]["baseline"] = 50.0
    stored, _ops, _changed = dc.reconcile_declarative_tasks(
        spec, {key: m}, {}, _rendered(key), config_entry_id=ENTRY, now=NOW
    )
    tid = next(iter(stored))
    assert stored[tid]["sensor"]["baseline"] == 50.0

    stored[tid]["sensor"]["baseline"] = 900.0
    new_tasks, _ops, _changed = dc.reconcile_declarative_tasks(
        spec, {key: m}, stored, _rendered(key), config_entry_id=ENTRY, now=NOW
    )
    assert new_tasks[tid]["sensor"]["baseline"] == 900.0


def test_reconcile_starts_the_count_again_on_another_attribute():
    """And an older reading does not count. A renamed entity changes nothing."""
    spec = _normalized_spec()
    key, m = _usage_match("sensor.printer", spec["id"])
    stored, _ops, _changed = dc.reconcile_declarative_tasks(
        spec, {key: m}, {}, _rendered(key), config_entry_id=ENTRY, now=NOW
    )
    tid = next(iter(stored))
    stored[tid]["completions"] = [{"ts": NOW.isoformat(), "reading": 1000.0}]
    dc.meter_log.write_output(stored[tid])

    def reconciled(**sensor):
        match = {**m, "sensor": {**m["sensor"], **sensor}}
        tasks, _ops, _changed = dc.reconcile_declarative_tasks(
            spec, {key: match}, stored, _rendered(key), config_entry_id=ENTRY, now=NOW
        )
        return tasks[tid]

    renamed = reconciled(entity_id="sensor.printer_2")
    assert renamed["sensor"]["baseline"] == 1000.0
    assert renamed["completions"] == stored[tid]["completions"]
    other = reconciled(attribute="color_pages")
    assert dc.meter_log.baseline(other) is None
    assert other["completions"][0]["old_meter"] == "sensor.printer"


def test_merge_sensor_binding_takes_the_fresh_block_when_there_is_nothing_to_keep():
    fresh = {"entity_id": "sensor.a", "mode": "usage", "target": 10}
    # No stored binding at all, a stored one in another mode, and one with no anchor.
    assert dc.merge_sensor_binding(None, fresh) == fresh
    assert dc.merge_sensor_binding({"mode": "state", "baseline": 5}, fresh) == fresh
    assert dc.merge_sensor_binding({"mode": "usage"}, fresh) == fresh
    other = {"mode": "usage", "attribute": "trip", "baseline": 5}
    assert dc.merge_sensor_binding(other, fresh) == fresh


def test_reconcile_deletes_orphaned_tasks():
    spec = _normalized_spec()
    key, m = _match("sensor.hub_total_failed_pings", spec["id"])
    # Round-trip: create a task, then reconcile against zero matches.
    stored, _ops, _ = dc.reconcile_declarative_tasks(
        spec,
        {key: m},
        {},
        _rendered(key),
        config_entry_id=ENTRY,
        now=NOW,
    )
    new_tasks, ops, changed = dc.reconcile_declarative_tasks(
        spec,
        matches={},
        tasks=stored,
        rendered_by_key={},
        config_entry_id=ENTRY,
        now=NOW,
    )
    assert changed is True
    assert len(ops) == 1
    assert ops[0][0] == "deleted"
    assert not any(dc.task_key(t) is not None for t in new_tasks.values())


def test_reconcile_survives_entity_rename():
    """entity_id change + registry_id stable: task stays, source echoes new id."""
    spec = _normalized_spec()
    key, m = _match("sensor.old_total_failed_pings", spec["id"])
    stored, _, _ = dc.reconcile_declarative_tasks(
        spec,
        {key: m},
        {},
        _rendered(key),
        config_entry_id=ENTRY,
        now=NOW,
    )
    original_ids = list(stored.keys())

    # Same registry_id, different entity_id
    renamed_entry = _entity("sensor.new_total_failed_pings")
    renamed_entry["entity_registry_id"] = m["entity_registry_id"]
    renamed_match = {
        (spec["id"], m["entity_registry_id"]): {
            "entity_registry_id": m["entity_registry_id"],
            "entity": renamed_entry,
            "sensor": {
                "entity_id": "sensor.new_total_failed_pings",
                "mode": "state",
                "state": "on",
            },
        }
    }
    new_tasks, ops, changed = dc.reconcile_declarative_tasks(
        spec,
        renamed_match,
        stored,
        rendered_by_key={
            (spec["id"], m["entity_registry_id"]): (
                "Rendered new",
                "Notes for new",
            )
        },
        config_entry_id=ENTRY,
        now=NOW,
    )
    # Task list length unchanged, task id preserved.
    assert list(new_tasks.keys()) == original_ids
    assert ops[0][0] == "updated"
    surviving = new_tasks[original_ids[0]]
    assert surviving["sensor"]["entity_id"] == "sensor.new_total_failed_pings"
    assert (
        surviving["source"]["declarative_companion"]["entity_id"]
        == "sensor.new_total_failed_pings"
    )
    assert changed is True


def test_reconcile_created_task_has_full_source_and_managed_by_shape():
    # Structural equality on the ``source`` / ``managed_by`` blocks: a mutant
    # that renames a key (``spec_id`` → ``SPEC_ID`` / ``XXspec_idXX``,
    # ``entity_registry_id`` → ``ENTITY_REGISTRY_ID`` / …) breaks the dict
    # equality even without a direct key read.
    spec = _normalized_spec()
    key, m = _match("sensor.hub_total_failed_pings", spec["id"])
    _new, ops, _ = dc.reconcile_declarative_tasks(
        spec,
        {key: m},
        tasks={},
        rendered_by_key=_rendered(key),
        config_entry_id=ENTRY,
        now=NOW,
    )
    created = ops[0][1]
    assert created["source"]["declarative_companion"] == {
        "spec_id": spec["id"],
        "entity_registry_id": m["entity_registry_id"],
        "entity_id": "sensor.hub_total_failed_pings",
    }
    # The fixture spec sets ``clear_on_recover``, so the companion owns the whole
    # lifecycle and Done is withheld — see the completion-ownership tests below.
    assert created["managed_by"] == {
        "integration": "home_keeper",
        "display_name": spec["name"],
        "config_entry_id": ENTRY,
        "deletion_protected": True,
        "locked_fields": ["name", "recurrence_type", "device_id", "area_id", "sensor"],
        "completion_blocked": True,
        "completion_prompt": created["managed_by"]["completion_prompt"],
    }
    assert spec["name"] in created["managed_by"]["completion_prompt"]


def test_reconcile_rerun_with_same_inputs_reports_no_change():
    # After a first pass creates the task, a second identical pass must
    # detect zero drift: the field loop's ``if task.get(field) != value``
    # gates ``task_changed``. Mutants that shift ``task_changed=False``
    # start-state to ``True`` (mutant 83) or ``None`` (82), or that mangle
    # the field-name key read (mutant 106), all flip this test red.
    spec = _normalized_spec()
    key, m = _match("sensor.hub_total_failed_pings", spec["id"])
    stored, _, _ = dc.reconcile_declarative_tasks(
        spec,
        {key: m},
        tasks={},
        rendered_by_key=_rendered(key),
        config_entry_id=ENTRY,
        now=NOW,
    )
    _new, ops, changed = dc.reconcile_declarative_tasks(
        spec,
        {key: m},
        tasks=stored,
        rendered_by_key=_rendered(key),
        config_entry_id=ENTRY,
        now=NOW,
    )
    assert changed is False
    assert ops == []


def test_reconcile_carries_through_unrelated_tasks():
    spec = _normalized_spec()
    unrelated = {
        "abc": {
            "id": "abc",
            "name": "Unrelated",
            "recurrence_type": "floating",
            "source": {"user": True},
        }
    }
    new_tasks, _ops, changed = dc.reconcile_declarative_tasks(
        spec,
        matches={},
        tasks=unrelated,
        rendered_by_key={},
        config_entry_id=ENTRY,
        now=NOW,
    )
    assert changed is False
    assert new_tasks == unrelated


def test_task_key_returns_none_when_only_spec_id_is_missing():
    # ``if not spec_id or not ent_reg_id: return None`` — a mutant that swaps
    # ``or`` for ``and`` returns the tuple when only one half is missing.
    task = {
        "source": {
            "declarative_companion": {
                "spec_id": "",
                "entity_registry_id": "reg_x",
                "entity_id": "sensor.x",
            }
        }
    }
    assert dc.task_key(task) is None


def test_task_key_returns_none_when_only_entity_registry_id_is_missing():
    task = {
        "source": {
            "declarative_companion": {
                "spec_id": "spec-1",
                "entity_registry_id": "",
                "entity_id": "sensor.x",
            }
        }
    }
    assert dc.task_key(task) is None


def test_collect_orphans_leaves_non_declarative_tasks_alone():
    # ``if key is not None and key[0] == removed_spec_id`` — a mutant that
    # swaps ``and`` for ``or`` deletes every task whose key check is None
    # (i.e. every non-declarative task), which is what this proves does not
    # happen.
    non_declarative = {
        "user-task": {
            "id": "user-task",
            "name": "Change bulb",
            "recurrence_type": "floating",
        }
    }
    new_tasks, ops = dc.collect_orphans_for_removed_spec(
        "some-spec-id", non_declarative
    )
    assert ops == []
    assert new_tasks == non_declarative


def test_collect_orphans_deletes_all_specs_tasks():
    spec = _normalized_spec()
    key, m = _match("sensor.hub_total_failed_pings", spec["id"])
    stored, _, _ = dc.reconcile_declarative_tasks(
        spec,
        {key: m},
        {},
        _rendered(key),
        config_entry_id=ENTRY,
        now=NOW,
    )
    new_tasks, ops = dc.collect_orphans_for_removed_spec(spec["id"], stored)
    assert len(ops) == 1
    assert ops[0][0] == "deleted"
    assert new_tasks == {}


# --- Pausing a disabled companion -------------------------------------------


def _stored_task(spec, entity_id="sensor.hub_total_failed_pings"):
    """One materialized task, the way the reconciler makes it."""
    key, m = _match(entity_id, spec["id"])
    stored, _ops, _changed = dc.reconcile_declarative_tasks(
        spec, {key: m}, {}, _rendered(key), config_entry_id=ENTRY, now=NOW
    )
    return stored, next(iter(stored)), key, m


def test_pausing_a_companion_switches_its_tasks_off_and_keeps_them():
    # Disabling a companion used to delete its tasks, and the completions recorded on
    # them went too. Switching a companion off for a week is not a request to forget the
    # work it tracked.
    spec = _normalized_spec()
    stored, tid, _key, _m = _stored_task(spec)
    stored[tid]["completions"] = [{"ts": NOW.isoformat()}]

    new_tasks, ops, changed = dc.pause_spec_tasks(spec["id"], stored)
    assert changed is True
    assert [kind for kind, _task in ops] == ["updated"]
    assert new_tasks[tid]["enabled"] is False
    assert new_tasks[tid]["completions"] == [{"ts": NOW.isoformat()}]
    assert new_tasks[tid]["source"]["declarative_companion"]["paused"] is True


def test_pausing_twice_reports_no_change():
    spec = _normalized_spec()
    stored, _tid, _key, _m = _stored_task(spec)
    paused, _ops, _changed = dc.pause_spec_tasks(spec["id"], stored)
    _again, ops, changed = dc.pause_spec_tasks(spec["id"], paused)
    assert changed is False
    assert ops == []


def test_pausing_leaves_another_specs_tasks_alone():
    spec = _normalized_spec()
    stored, tid, _key, _m = _stored_task(spec)
    _new_tasks, ops, changed = dc.pause_spec_tasks("another-spec", stored)
    assert (changed, ops) == (False, [])
    assert stored[tid]["enabled"] is True


def test_pausing_walks_past_a_task_that_is_already_off():
    # One of the companion's tasks was switched off by hand and sits before the rest.
    # The pass has to carry on to them.
    spec = _normalized_spec()
    off, off_tid, _key, _m = _stored_task(spec, "sensor.first_pings")
    on, on_tid, _key, _m = _stored_task(spec, "sensor.second_pings")
    off[off_tid]["enabled"] = False
    tasks = {**off, **on}

    new_tasks, ops, changed = dc.pause_spec_tasks(spec["id"], tasks)
    assert changed is True
    assert [task["id"] for _kind, task in ops] == [on_tid]
    assert new_tasks[on_tid]["enabled"] is False


def test_pausing_a_task_that_never_stated_enabled_treats_it_as_on():
    # An imported or hand-edited task can arrive without the key. Absent means on
    # everywhere else in Home Keeper, so the companion pauses it like any other.
    spec = _normalized_spec()
    stored, tid, _key, _m = _stored_task(spec)
    del stored[tid]["enabled"]

    new_tasks, _ops, changed = dc.pause_spec_tasks(spec["id"], stored)
    assert changed is True
    assert new_tasks[tid]["enabled"] is False
    assert new_tasks[tid]["source"]["declarative_companion"]["paused"] is True


def test_pausing_reaches_this_specs_tasks_past_a_foreign_one():
    # A task belonging to another companion sits first in the map. Walking past it has
    # to be a skip, not a stop, or the companion's own task keeps running.
    spec = _normalized_spec()
    other = dc.normalize_declarative_companion(_spec(name="Another companion"))
    foreign, _foreign_tid, _key, _m = _stored_task(other, "sensor.other_pings")
    mine, tid, _key, _m = _stored_task(spec)
    tasks = {**foreign, **mine}

    new_tasks, ops, changed = dc.pause_spec_tasks(spec["id"], tasks)
    assert changed is True
    assert [task["id"] for _kind, task in ops] == [tid]
    assert new_tasks[tid]["enabled"] is False


def test_enabling_the_companion_again_brings_back_the_tasks_it_paused():
    spec = _normalized_spec()
    stored, tid, key, m = _stored_task(spec)
    paused, _ops, _changed = dc.pause_spec_tasks(spec["id"], stored)

    resumed, ops, changed = dc.reconcile_declarative_tasks(
        spec, {key: m}, paused, _rendered(key), config_entry_id=ENTRY, now=NOW
    )
    assert changed is True
    # "resumed", not "updated": the watcher must treat it as a task made just now and
    # arm it on a condition that became true while the companion was off.
    assert [kind for kind, _task in ops] == ["resumed"]
    assert resumed[tid]["enabled"] is True
    assert "paused" not in resumed[tid]["source"]["declarative_companion"]


def test_a_task_switched_off_by_hand_stays_off_when_the_companion_comes_back():
    # No ``paused`` marker, so this one is the person's choice, not the companion's.
    spec = _normalized_spec()
    stored, tid, key, m = _stored_task(spec)
    stored[tid]["enabled"] = False

    paused, _ops, changed = dc.pause_spec_tasks(spec["id"], stored)
    assert changed is False
    assert "paused" not in paused[tid]["source"]["declarative_companion"]

    resumed, _ops, _changed = dc.reconcile_declarative_tasks(
        spec, {key: m}, paused, _rendered(key), config_entry_id=ENTRY, now=NOW
    )
    assert resumed[tid]["enabled"] is False


# --- Presets ----------------------------------------------------------------


def test_every_preset_normalizes():
    """Every shipped preset default_spec must round-trip validation."""
    for preset in presets.CATALOG_PRESETS:
        spec = dc.normalize_declarative_companion(preset["default_spec"])
        assert spec["preset_id"] == preset["id"]
        assert spec["enabled"] is True


def test_preset_by_id_lookup():
    device_pulse = presets.preset_by_id("device_pulse")
    assert device_pulse is not None
    assert device_pulse["requires_integration"] == "device_pulse"
    assert presets.preset_by_id("nonexistent") is None


def test_device_pulse_preset_watches_the_ping_status():
    """Device Pulse watches the per-device connectivity sensor, off for an hour.

    Not the failed-ping counter: ``*_total_failed_pings`` counts every failed ping
    until someone resets it by hand, so a task on it never closed.
    """
    spec = presets.preset_by_id("device_pulse")["default_spec"]
    assert spec["selection"]["target_integration"] == "device_pulse"
    assert spec["selection"]["domain"] == "binary_sensor"
    assert spec["selection"]["device_class"] == "connectivity"
    assert "entity_regex" not in spec["selection"]
    assert spec["trigger"] == {
        "mode": "state",
        "state": "off",
        "for_seconds": 3600,
        "clear_on_recover": True,
    }


def test_stopped_reporting_preset_reads_timestamp_sensors_two_days_stale():
    spec = presets.preset_by_id("device_stopped_reporting")["default_spec"]
    assert spec["selection"]["device_class"] == "timestamp"
    assert spec["selection"]["entity_regex"] == r".*_last_seen$"
    assert "timedelta(hours=48)" in spec["trigger"]["template"]


def test_firmware_has_no_integration_gate():
    assert (
        presets.preset_by_id("firmware_update_available")["requires_integration"]
        is None
    )


# --- Completion ownership (#231 follow-up) ----------------------------------
#
# A companion whose trigger sets ``clear_on_recover`` owns its tasks' whole
# lifecycle: the watcher arms on the crossing and completes on the recovery. A
# hand-pressed Done on such a task is worse than a no-op — ``_evaluate_edge``
# will not re-arm while the condition merely stays true, so completing an
# "Update available" task dismisses a firmware update that is still pending, and
# nothing brings it back until that update is installed and a different one
# appears. ``completion_blocked`` is what tells the panel, the card, the to-do
# list and the notification builder to withhold Done.
#
# A companion *without* ``clear_on_recover`` is the opposite case: pressing Done is
# the only way its task ever clears, so blocking it would strand the task.


def test_managed_by_blocks_completion_when_the_companion_auto_clears():
    spec = dc.normalize_declarative_companion(_spec())

    managed_by = dc.build_managed_by(spec, ENTRY)

    assert managed_by["completion_blocked"] is True
    assert managed_by["completion_prompt"]
    assert spec["name"] in managed_by["completion_prompt"]


def test_managed_by_keeps_completion_when_the_companion_does_not_auto_clear():
    spec = dc.normalize_declarative_companion(
        _spec(
            trigger={
                "mode": "threshold",
                "comparison": ">",
                "value": 0,
                "clear_on_recover": False,
            }
        )
    )

    managed_by = dc.build_managed_by(spec, ENTRY)

    assert managed_by["completion_blocked"] is False
    assert "completion_prompt" not in managed_by


def test_managed_by_keeps_completion_for_a_usage_meter():
    # A meter has no condition to recover from; completing it re-anchors the
    # baseline, which is the whole point of the mode.
    spec = dc.normalize_declarative_companion(
        _spec(trigger={"mode": "usage", "target": 300})
    )

    managed_by = dc.build_managed_by(spec, ENTRY)

    assert managed_by["completion_blocked"] is False


def test_every_auto_clearing_preset_blocks_completion():
    # Every shipped preset sets clear_on_recover, so none of them offers Done.
    for preset in presets.CATALOG_PRESETS:
        spec = dc.normalize_declarative_companion(dict(preset["default_spec"]))
        managed_by = dc.build_managed_by(spec, ENTRY)
        assert managed_by["completion_blocked"] is True, preset["id"]


# --- Localization of the completion prompt ----------------------------------
#
# The prompt is the only part of ``managed_by`` that is language-dependent, so
# ``lang`` is threaded from the store (``hass.config.language``) through
# ``reconcile_declarative_tasks`` and ``_build_task`` to ``build_managed_by``.
# Each of those three hops has its own default, and a default that quietly wins
# over the caller's value gives every household an English prompt.


def test_completion_prompt_defaults_to_english():
    spec = dc.normalize_declarative_companion(_spec())

    prompt = dc.build_managed_by(spec, ENTRY)["completion_prompt"]

    assert prompt == backend_i18n.resolve_string(
        "en", "declarative_task.completion_prompt", name=spec["name"]
    )


def test_completion_prompt_follows_the_requested_language():
    spec = dc.normalize_declarative_companion(_spec())

    german = dc.build_managed_by(spec, ENTRY, lang="de")["completion_prompt"]

    assert german == backend_i18n.resolve_string(
        "de", "declarative_task.completion_prompt", name=spec["name"]
    )
    assert german != dc.build_managed_by(spec, ENTRY, lang="en")["completion_prompt"]


def test_reconcile_carries_the_language_to_the_created_task():
    # The whole hop, so a dropped keyword at any level shows up here rather than
    # only in the function that lost it.
    spec = _normalized_spec()
    key, m = _match("sensor.hub_total_failed_pings", spec["id"])

    _new, ops, _ = dc.reconcile_declarative_tasks(
        spec,
        {key: m},
        tasks={},
        rendered_by_key=_rendered(key),
        config_entry_id=ENTRY,
        now=NOW,
        lang="de",
    )

    assert ops[0][1]["managed_by"]["completion_prompt"] == backend_i18n.resolve_string(
        "de", "declarative_task.completion_prompt", name=spec["name"]
    )


def test_reconcile_keeps_a_consumable_link_on_the_task():
    # A person can link a companion task to a part. The reconcile owns only its own
    # namespace in ``source``, so the link and its quantity survive.
    spec = _normalized_spec()
    key, m = _match("sensor.hub_total_failed_pings", spec["id"])
    tasks, _ops, _ = dc.reconcile_declarative_tasks(
        spec, {key: m}, {}, _rendered(key), config_entry_id=ENTRY, now=NOW
    )
    tid = next(iter(tasks))
    link = [{"asset_id": "a1", "part_id": "p1", "quantity": 2}]
    tasks[tid]["source"]["parts"] = [dict(x) for x in link]
    own = dict(tasks[tid]["source"][dc.TASK_SOURCE_DECLARATIVE_COMPANION])

    new_tasks, ops, changed = dc.reconcile_declarative_tasks(
        spec, {key: m}, tasks, _rendered(key), config_entry_id=ENTRY, now=NOW
    )

    assert changed is False
    assert ops == []
    assert new_tasks[tid]["source"] == {
        dc.TASK_SOURCE_DECLARATIVE_COMPANION: own,
        "parts": link,
    }


def test_reconcile_carries_the_language_to_an_updated_task():
    # The update path stamps its own ``managed_by``; it must localize too, or a
    # language change relocalizes new tasks and leaves the existing ones behind.
    spec = _normalized_spec()
    key, m = _match("sensor.hub_total_failed_pings", spec["id"])
    tasks, _ops, _ = dc.reconcile_declarative_tasks(
        spec, {key: m}, {}, _rendered(key), config_entry_id=ENTRY, now=NOW
    )

    _new, ops, changed = dc.reconcile_declarative_tasks(
        spec, {key: m}, tasks, _rendered(key), config_entry_id=ENTRY, now=NOW, lang="fr"
    )

    assert changed is True
    assert ops[0][0] == "updated"
    assert ops[0][1]["managed_by"]["completion_prompt"] == backend_i18n.resolve_string(
        "fr", "declarative_task.completion_prompt", name=spec["name"]
    )


# --- What a materialized task carries from its entity -----------------------


def test_created_task_takes_device_area_and_labels_from_the_match():
    # `_build_task` copies the entity's placement onto the task and the companion's
    # labels from the template. Nothing asserted any of the three, so a mutant
    # that read the wrong registry key produced an unplaced task in silence.
    spec = _normalized_spec(
        task_template={
            "name_template": "Check on {{ friendly_name }}",
            "notes_template": "",
            "labels": ["hk-managed"],
        }
    )
    entry = _entity("sensor.hub_total_failed_pings", device_id="dev1", area_id="area1")
    key = (spec["id"], entry["entity_registry_id"])
    match = {
        "entity_registry_id": entry["entity_registry_id"],
        "entity": entry,
        "sensor": {"entity_id": entry["entity_id"], "mode": "state", "state": "on"},
    }

    _new, ops, _ = dc.reconcile_declarative_tasks(
        spec, {key: match}, {}, _rendered(key), config_entry_id=ENTRY, now=NOW
    )

    created = ops[0][1]
    assert created["device_id"] == "dev1"
    assert created["area_id"] == "area1"
    assert created["labels"] == ["hk-managed"]


def test_created_task_has_no_labels_when_the_template_sets_none():
    spec = _normalized_spec()
    key, m = _match("sensor.hub_total_failed_pings", spec["id"])

    _new, ops, _ = dc.reconcile_declarative_tasks(
        spec, {key: m}, {}, _rendered(key), config_entry_id=ENTRY, now=NOW
    )

    assert ops[0][1]["labels"] == []


def test_reconcile_makes_no_task_for_an_unrendered_match():
    # The HA-bound caller renders every match, so a missing key is a bug on that
    # side. The `("", "")` default then gives a blank name, and the reconciler must
    # not invent a name and materialize a task nobody asked for. A default that
    # supplied real text would sail straight past this.
    spec = _normalized_spec()
    key, m = _match("sensor.hub_total_failed_pings", spec["id"])

    new_tasks, ops, changed = dc.reconcile_declarative_tasks(
        spec, {key: m}, {}, rendered_by_key={}, config_entry_id=ENTRY, now=NOW
    )
    assert (new_tasks, ops, changed) == ({}, [], False)


# --- B12-2: a blank rendered name -------------------------------------------


def test_b12_2_a_blank_name_skips_that_entity_and_not_the_others():
    # A name template that renders empty for one entity raised out of the whole pass,
    # so no entity of the spec got a task, and at setup Home Keeper failed to load.
    spec = _normalized_spec()
    blank_key, blank = _match("sensor.hub_total_failed_pings", spec["id"])
    good_key, good = _match("sensor.lab_total_failed_pings", spec["id"])
    rendered = {blank_key: ("  ", "notes"), **_rendered(good_key)}

    new_tasks, ops, changed = dc.reconcile_declarative_tasks(
        spec,
        {blank_key: blank, good_key: good},
        {},
        rendered,
        config_entry_id=ENTRY,
        now=NOW,
    )
    assert changed is True
    assert [(kind, task["name"]) for kind, task in ops] == [
        ("created", "Rendered reg_lab_total_failed_pings")
    ]
    assert [dc.task_key(t) for t in new_tasks.values()] == [good_key]


def test_b12_2_a_blank_name_keeps_the_stored_name():
    spec = _normalized_spec()
    stored, tid, key, m = _stored_task(spec)

    new_tasks, ops, changed = dc.reconcile_declarative_tasks(
        spec,
        {key: m},
        stored,
        {key: ("", "Notes for x")},
        config_entry_id=ENTRY,
        now=NOW,
    )
    assert new_tasks[tid]["name"] == "Rendered reg_hub_total_failed_pings"
    assert (ops, changed) == ([], False)


# --- B12-3: a render without live state --------------------------------------


@pytest.mark.parametrize(
    ("source", "attributes", "lacks"),
    [
        ("{{ friendly_name }}: {{ state }}", {}, True),
        ("{% if state %}\nx{% endif %}", {}, True),
        ("{{ states(entity_id) }}", {}, True),
        ("{{ state_attr(entity_id, 'x') }}", {"x": 1}, True),
        ("{{ friendly_name }} in {{ area_name }}", {}, False),
        ("Check the state of {{ device_name }} attributes", {}, False),
        ("", {}, False),
        # An attribute that is there makes the text complete, in each way to read it.
        ("{{ attributes.get('tip') }}", {"tip": "Rinse"}, False),
        ("{{ attributes['tip'] }}", {"tip": "Rinse"}, False),
        ("{{ attributes.tip }}", {"tip": 0}, False),
        ("{{ attributes.tip }}", {"tip": None}, True),
        ("{{ attributes.get('tip') or 'unknown' }}", {}, True),
        ("{{ attributes.a }} {{ attributes.b }}", {"a": 1}, True),
        # The names cannot be read here, so the text counts as not complete.
        ("{{ attributes }}", {"tip": 1}, True),
        ("{{ attributes.a }} {{ attributes }}", {"a": 1}, True),
    ],
)
def test_a_text_that_lacks_its_reading_is_found(source, attributes, lacks):
    assert dc.lacks_reading(source, attributes) is lacks


def test_unknown_is_unused_only_where_the_state_is_the_last_use():
    unused = {
        d for d in ("button", "event", "scene", "image") if dc.unknown_is_unused(d)
    }
    assert unused == {"button", "event", "scene", "image"}
    for domain in ("sensor", "binary_sensor", "update", "number"):
        assert not dc.unknown_is_unused(domain)


@pytest.mark.parametrize(
    ("trigger", "watches"),
    [
        ({"mode": "availability"}, True),
        # This mode reads both states as no reading, so it never arms on them.
        ({"mode": "state", "state": "unavailable"}, False),
        ({"mode": "template", "template": "{{ state == 'unavailable' }}"}, True),
        ({"mode": "state", "state": "on"}, False),
        ({"mode": "template", "template": "{{ state | float > 3 }}"}, False),
        ({"mode": "threshold", "comparison": "<", "value": 3}, False),
    ],
)
def test_a_trigger_on_a_missing_reading_is_found(trigger, watches):
    assert dc.triggers_on_no_reading(trigger) is watches


def test_no_shipped_preset_triggers_on_a_missing_reading():
    for preset in presets.CATALOG_PRESETS:
        assert not dc.triggers_on_no_reading(preset["default_spec"]["trigger"])


@pytest.mark.parametrize(
    ("stored", "awaits"),
    [
        ("", True),
        (None, True),
        (" Filter ", True),
        ("Version: unbekannt", True),
        ("Filter: None", True),
        ("Filter: unknown h", True),
        ("Filter: unavailable", True),
        ("Filter: 80", False),
        ("Nonetheless: 80", False),
    ],
)
def test_only_a_text_written_with_no_reading_waits_for_one(stored, awaits):
    texts = ("Filter", "", "Version: unbekannt ")
    assert dc.awaits_reading(stored, *texts) is awaits


def test_b12_3_a_stale_render_keeps_the_stored_name_and_notes():
    # At Home Assistant start the entity has no state yet, so the render reads the
    # registry name and a None state. That render must not rename the task.
    spec = _normalized_spec(
        task_template={
            "name_template": "Check on {{ friendly_name }}",
            "notes_template": "{{ state }}",
        }
    )
    stored, tid, key, m = _stored_task(spec)

    new_tasks, ops, changed = dc.reconcile_declarative_tasks(
        spec,
        {key: m},
        stored,
        {key: ("Check on Firmware", "None")},
        config_entry_id=ENTRY,
        now=NOW,
        stale={key},
    )
    assert new_tasks[tid]["name"] == "Rendered reg_hub_total_failed_pings"
    assert new_tasks[tid]["notes"] == "Notes for reg_hub_total_failed_pings"
    assert (ops, changed) == ([], False)


def test_b12_3_a_live_render_still_renames_the_task():
    spec = _normalized_spec(
        task_template={
            "name_template": "Check on {{ friendly_name }}",
            "notes_template": "{{ state }}",
        }
    )
    stored, tid, key, m = _stored_task(spec)
    other_key, _other = _match("sensor.lab_total_failed_pings", spec["id"])

    new_tasks, ops, _changed = dc.reconcile_declarative_tasks(
        spec,
        {key: m},
        stored,
        {key: ("New name", "12")},
        config_entry_id=ENTRY,
        now=NOW,
        stale={other_key},
    )
    assert new_tasks[tid]["name"] == "New name"
    assert new_tasks[tid]["notes"] == "12"
    assert [kind for kind, _task in ops] == ["updated"]


def test_b12_3_a_stale_render_still_makes_a_new_task():
    # The initial pass has to make tasks before the platforms set up, so a new match
    # takes the render it has.
    spec = _normalized_spec()
    key, m = _match("sensor.hub_total_failed_pings", spec["id"])

    _new, ops, _changed = dc.reconcile_declarative_tasks(
        spec,
        {key: m},
        {},
        _rendered(key),
        config_entry_id=ENTRY,
        now=NOW,
        stale={key},
    )
    assert [kind for kind, _task in ops] == ["created"]


# --- B12-1: a disabled entity ------------------------------------------------


def test_b12_1_dormant_keys_are_the_disabled_entities_the_spec_selects():
    spec = _normalized_spec()
    snapshot = _snapshot(
        _entity("sensor.hub_total_failed_pings", disabled=True),
        _entity("sensor.lab_total_failed_pings"),  # enabled: a match, not dormant
        _entity("sensor.router_temperature", disabled=True),  # regex miss
        _entity("sensor.x_total_failed_pings", platform="mqtt", disabled=True),
    )
    assert dc.dormant_keys(spec, snapshot) == {
        (spec["id"], "reg_hub_total_failed_pings")
    }
    assert dc.dormant_keys(spec, {}) == set()


def test_b12_1_dormant_keys_fall_back_to_the_entity_id():
    spec = _normalized_spec()
    entry = _entity("sensor.hub_total_failed_pings", disabled=True)
    entry["entity_registry_id"] = None
    assert dc.dormant_keys(spec, _snapshot(entry)) == {
        (spec["id"], "sensor.hub_total_failed_pings")
    }


def test_b12_1_a_disabled_entity_pauses_its_task_and_keeps_its_history():
    # Disabling the entity (or its device or integration) deleted the task and its
    # completions, and enabling it again made a new, empty task.
    spec = _normalized_spec()
    stored, tid, key, m = _stored_task(spec)
    stored[tid]["completions"] = [{"ts": NOW.isoformat()}]

    paused, ops, changed = dc.reconcile_declarative_tasks(
        spec, {}, stored, {}, config_entry_id=ENTRY, now=NOW, dormant={key}
    )
    assert changed is True
    assert [(kind, task["id"]) for kind, task in ops] == [("paused", tid)]
    assert paused[tid]["enabled"] is False
    assert paused[tid]["source"]["declarative_companion"]["paused"] is True
    assert paused[tid]["completions"] == [{"ts": NOW.isoformat()}]

    # A second pass while the entity stays disabled changes nothing.
    again, ops, changed = dc.reconcile_declarative_tasks(
        spec, {}, paused, {}, config_entry_id=ENTRY, now=NOW, dormant={key}
    )
    assert (ops, changed) == ([], False)
    assert again[tid]["enabled"] is False

    # Enabling the entity brings the same task back.
    resumed, ops, _changed = dc.reconcile_declarative_tasks(
        spec, {key: m}, again, _rendered(key), config_entry_id=ENTRY, now=NOW
    )
    assert [(kind, task["id"]) for kind, task in ops] == [("resumed", tid)]
    assert resumed[tid]["enabled"] is True
    assert resumed[tid]["completions"] == [{"ts": NOW.isoformat()}]


def test_454_a_disabled_entity_deletes_its_task_with_no_history():
    # A paused task with no history only cluttered the task list. A new one with the
    # same fields comes back when the entity is enabled again.
    spec = _normalized_spec()
    stored, tid, key, m = _stored_task(spec)
    stored[tid]["notes"] = ""

    new_tasks, ops, changed = dc.reconcile_declarative_tasks(
        spec, {}, stored, {}, config_entry_id=ENTRY, now=NOW, dormant={key}
    )
    assert changed is True
    assert [(kind, task["id"]) for kind, task in ops] == [("deleted", tid)]
    assert new_tasks == {}

    back, ops, _changed = dc.reconcile_declarative_tasks(
        spec, {key: m}, new_tasks, _rendered(key), config_entry_id=ENTRY, now=NOW
    )
    assert [kind for kind, _task in ops] == ["created"]
    assert [dc.task_key(t) for t in back.values()] == [key]


def test_454_a_paused_task_with_no_history_is_deleted_on_the_next_pass():
    # A task that an older version paused is cleaned up too.
    spec = _normalized_spec()
    stored, tid, key, _m = _stored_task(spec)
    stored[tid]["notes"] = ""
    stored[tid]["enabled"] = False
    stored[tid]["source"]["declarative_companion"]["paused"] = True

    new_tasks, ops, _changed = dc.reconcile_declarative_tasks(
        spec, {}, stored, {}, config_entry_id=ENTRY, now=NOW, dormant={key}
    )
    assert [(kind, task["id"]) for kind, task in ops] == [("deleted", tid)]
    assert new_tasks == {}


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("completions", [{"ts": NOW.isoformat()}]),
        ("skips", [{"ts": NOW.isoformat()}]),
        ("photos", [{"id": "p1"}]),
        ("notes", "Filter is in the garage"),
    ],
)
def test_454_has_history_counts_what_a_person_gave_the_task(field, value):
    spec = _normalized_spec()
    bare = {"completions": [], "skips": [], "photos": [], "notes": ""}
    assert dc.has_history(spec, bare) is False
    assert dc.has_history(spec, {**bare, field: value}) is True


def test_454_has_history_skips_blank_and_companion_notes():
    spec = _normalized_spec()
    assert dc.has_history(spec, {}) is False
    assert dc.has_history(spec, {"notes": None}) is False
    assert dc.has_history(spec, {"notes": "  \n"}) is False
    owner = _normalized_spec(
        task_template={"name_template": "x", "notes_template": "Hi {{ entity_id }}"}
    )
    # The companion writes these notes, so they are not the person's.
    assert dc.has_history(owner, {"notes": "Hi sensor.a"}) is False
    assert dc.has_history(owner, {"notes": "Hi", "skips": [{"ts": "x"}]}) is True


def test_b12_1_a_task_the_person_switched_off_gets_no_marker():
    spec = _normalized_spec()
    stored, tid, key, _m = _stored_task(spec)
    stored[tid]["enabled"] = False

    new_tasks, ops, changed = dc.reconcile_declarative_tasks(
        spec, {}, stored, {}, config_entry_id=ENTRY, now=NOW, dormant={key}
    )
    assert (ops, changed) == ([], False)
    assert "paused" not in new_tasks[tid]["source"]["declarative_companion"]


def test_b12_1_an_entity_that_is_gone_still_removes_its_task():
    spec = _normalized_spec()
    stored, tid, _key, _m = _stored_task(spec)
    other_key, _other = _match("sensor.lab_total_failed_pings", spec["id"])

    new_tasks, ops, changed = dc.reconcile_declarative_tasks(
        spec, {}, stored, {}, config_entry_id=ENTRY, now=NOW, dormant={other_key}
    )
    assert changed is True
    assert [(kind, task["id"]) for kind, task in ops] == [("deleted", tid)]
    assert new_tasks == {}


def test_reconcile_indexes_every_task_of_this_spec_past_a_foreign_one():
    # The index loop skips tasks belonging to other specs with `continue`. A
    # `break` there stops at the first foreign task, so a task of this spec
    # sitting after one in dict order is never seen — and gets recreated as a
    # duplicate instead of updated.
    spec = _normalized_spec()
    key, m = _match("sensor.hub_total_failed_pings", spec["id"])
    tasks, _ops, _ = dc.reconcile_declarative_tasks(
        spec, {key: m}, {}, _rendered(key), config_entry_id=ENTRY, now=NOW
    )
    mine = next(iter(tasks.values()))
    foreign = {
        "id": "foreign-1",
        "source": {
            "declarative_companion": {
                "spec_id": "other-spec",
                "entity_registry_id": "r",
            }
        },
    }
    # Foreign first, so a `break` never reaches this spec's own task.
    ordered = {"foreign-1": foreign, mine["id"]: mine}

    _new, ops, changed = dc.reconcile_declarative_tasks(
        spec, {key: m}, ordered, _rendered(key), config_entry_id=ENTRY, now=NOW
    )

    assert changed is False
    assert ops == []


# ── preset task text in the household language ────────────────────────────────


def _preset_spec(preset_id="firmware_update_available", **template):
    base = dict(presets.preset_by_id(preset_id)["default_spec"])
    base["task_template"] = {**base["task_template"], **template}
    return base


def test_every_preset_ships_its_task_text_in_every_language():
    for preset in presets.CATALOG_PRESETS:
        texts = presets.PRESET_TASK_TEXT[preset["id"]]
        for field in ("name_template", "notes_template"):
            # The English entry is the default_spec itself, so the two cannot drift.
            assert texts[field]["en"] == preset["default_spec"]["task_template"][field]
            assert sorted(texts[field]) == _LANGS


def test_every_translation_keeps_the_jinja_variables():
    import re

    for texts in presets.PRESET_TASK_TEXT.values():
        for field, variants in texts.items():
            if field == "task_names":
                continue  # plain text, no Jinja; see the task-name tests below
            english = set(re.findall(r"\{\{ ([a-z_.]+)", variants["en"]))
            for lang, text in variants.items():
                assert set(re.findall(r"\{\{ ([a-z_.]+)", text)) == english, lang


def test_an_unchanged_english_template_renders_in_german():
    template = presets.localized_task_template(_preset_spec(), "de")
    assert template["name_template"] == "{{ friendly_name }} aktualisieren"
    assert template["notes_template"] == (
        "Neueste Version: {{ attributes.get('latest_version') or 'unbekannt' }}"
    )


def test_a_companion_saved_with_the_dot_form_renders_with_get():
    # A companion saved before #653 holds the old text, which logs a Home Assistant
    # warning on each render. It is still the preset's text, so it takes the new one.
    spec = _preset_spec(
        notes_template="Latest version: {{ attributes.latest_version or 'unknown' }}"
    )
    template = presets.localized_task_template(spec, "en")
    assert template["notes_template"] == (
        "Latest version: {{ attributes.get('latest_version') or 'unknown' }}"
    )
    german = presets.localized_task_template(spec, "de")
    assert "attributes.get('latest_version')" in german["notes_template"]
    assert german["notes_template"].startswith("Neueste Version")


def test_an_edited_dot_form_template_is_rendered_as_written():
    # Only the preset's own text is healed. A template the user wrote stays theirs.
    spec = _preset_spec(notes_template="v{{ attributes.latest_version }}")
    template = presets.localized_task_template(spec, "en")
    assert template["notes_template"] == "v{{ attributes.latest_version }}"


def test_an_unchanged_template_in_another_language_follows_a_language_change():
    spec = _preset_spec(name_template="{{ friendly_name }} aktualisieren")
    template = presets.localized_task_template(spec, "fr")
    assert template["name_template"] == "Mettre à jour {{ friendly_name }}"


def test_an_edited_template_is_rendered_as_written():
    spec = _preset_spec(name_template="Flash {{ friendly_name }}")
    template = presets.localized_task_template(spec, "de")
    assert template["name_template"] == "Flash {{ friendly_name }}"
    # The other field was not edited, so it still follows the language.
    assert template["notes_template"].startswith("Neueste Version")


def test_old_device_pulse_notes_still_follow_the_language():
    """A companion saved from the failed-ping preset keeps its own notes text.

    That text is no longer the preset's, but it is still Home Keeper's text, so it
    still follows the household language rather than freezing in the one it was
    saved in.
    """
    spec = _preset_spec(
        "device_pulse",
        notes_template="Device Pulse reports {{ state }} failed pings "
        "for {{ friendly_name }}.",
    )
    template = presets.localized_task_template(spec, "de")
    assert template["notes_template"] == (
        "Device Pulse meldet {{ state }} fehlgeschlagene Pings für {{ friendly_name }}."
    )
    # The current text still wins over the old one.
    current = presets.localized_task_template(_preset_spec("device_pulse"), "de")
    assert current["notes_template"].startswith("Device Pulse hat seit einer Stunde")


def test_a_companion_without_a_preset_is_rendered_as_written():
    spec = _preset_spec()
    spec["preset_id"] = None
    template = presets.localized_task_template(spec, "de")
    assert template["name_template"] == "Update {{ friendly_name }}"


def test_localizing_does_not_mutate_the_spec():
    spec = _preset_spec()
    presets.localized_task_template(spec, "de")
    assert spec["task_template"]["name_template"] == "Update {{ friendly_name }}"


@pytest.mark.parametrize(
    ("lang", "expected"),
    [
        ("de", "{{ friendly_name }} aktualisieren"),
        ("pt-BR", "Atualizar {{ friendly_name }}"),
        ("pt-br", "Atualizar {{ friendly_name }}"),
        ("zh-Hans", "更新 {{ friendly_name }}"),
        ("de-CH", "{{ friendly_name }} aktualisieren"),
        ("xx", "Update {{ friendly_name }}"),
        (None, "Update {{ friendly_name }}"),
        ("", "Update {{ friendly_name }}"),
    ],
)
def test_the_language_is_matched_exactly_then_by_base(lang, expected):
    template = presets.localized_task_template(_preset_spec(), lang)
    assert template["name_template"] == expected


def test_the_seeded_spec_carries_the_localized_name_and_text():
    preset = presets.preset_by_id("device_pulse")
    spec = presets.localized_default_spec(preset, "de", "Gerätepuls")
    assert spec["name"] == "Gerätepuls"
    assert spec["task_template"]["name_template"] == (
        "{{ device_name or friendly_name }} prüfen"
    )
    # The shipped preset itself is untouched.
    assert preset["default_spec"]["name"] == "Device Pulse"
    assert preset["default_spec"]["task_template"]["name_template"].startswith("Check")
    # And the seeded spec still passes validation.
    dc.normalize_declarative_companion(spec)


# --- Who owns the notes -----------------------------------------------------
#
# A spec with a notes template writes the notes on every pass, so it locks them. A
# spec without one used to write an empty string on every pass, which erased any
# note a person wrote on the task. Now it leaves the notes to that person.


def test_a_spec_with_a_notes_template_owns_and_locks_the_notes():
    spec = _normalized_spec(
        task_template={"name_template": "n", "notes_template": "{{ state }}"}
    )
    assert dc.owns_notes(spec) is True
    assert dc.build_managed_by(spec, ENTRY)["locked_fields"] == [
        "name",
        "recurrence_type",
        "device_id",
        "area_id",
        "sensor",
        "notes",
    ]


def test_a_spec_without_a_notes_template_leaves_the_notes_unlocked():
    spec = _normalized_spec()
    assert dc.owns_notes(spec) is False
    assert dc.build_managed_by(spec, ENTRY)["locked_fields"] == [
        "name",
        "recurrence_type",
        "device_id",
        "area_id",
        "sensor",
    ]


def test_owns_notes_reads_a_spec_with_no_task_template_as_not_owning():
    assert dc.owns_notes({}) is False


def test_the_pass_keeps_a_hand_written_note_when_the_spec_has_no_template():
    spec = _normalized_spec()
    stored, tid, key, m = _stored_task(spec)
    stored[tid]["notes"] = "Shut-off valve is under the sink"

    new_tasks, ops, changed = dc.reconcile_declarative_tasks(
        spec, {key: m}, stored, {key: ("Rendered", "")}, config_entry_id=ENTRY, now=NOW
    )
    assert new_tasks[tid]["notes"] == "Shut-off valve is under the sink"
    # Only the name moved, so the note is not what made the pass report a change.
    assert [kind for kind, _task in ops] == ["updated"]
    assert changed is True


def test_the_pass_rewrites_the_notes_when_the_spec_has_a_template():
    spec = _normalized_spec(
        task_template={"name_template": "n", "notes_template": "{{ state }}"}
    )
    stored, tid, key, m = _stored_task(spec)
    stored[tid]["notes"] = "edited by hand"
    rendered = _rendered(key)

    new_tasks, _ops, changed = dc.reconcile_declarative_tasks(
        spec, {key: m}, stored, rendered, config_entry_id=ENTRY, now=NOW
    )
    assert changed is True
    assert new_tasks[tid]["notes"] == rendered[key][1]


def test_a_task_created_by_a_spec_with_no_template_starts_with_empty_notes():
    spec = _normalized_spec()
    key, m = _match("sensor.hub_total_failed_pings", spec["id"])
    _new, ops, _changed = dc.reconcile_declarative_tasks(
        spec, {key: m}, {}, {key: ("Rendered", "")}, config_entry_id=ENTRY, now=NOW
    )
    assert ops[0][1]["notes"] == ""


# --- Task labels carried to existing tasks on save --------------------------


def _labelled_task(spec, labels, entity_id="sensor.hub_total_failed_pings"):
    stored, tid, _key, _m = _stored_task(spec, entity_id)
    stored[tid]["labels"] = list(labels)
    return stored, tid


def test_a_label_added_to_the_spec_reaches_its_tasks():
    spec = _normalized_spec()
    stored, tid = _labelled_task(spec, ["leak"])

    new_tasks, ops, changed = dc.apply_template_label_diff(
        spec["id"], ["leak"], ["leak", "urgent"], stored
    )
    assert changed is True
    assert [kind for kind, _task in ops] == ["updated"]
    assert new_tasks[tid]["labels"] == ["leak", "urgent"]


def test_a_label_removed_from_the_spec_leaves_its_tasks():
    spec = _normalized_spec()
    stored, tid = _labelled_task(spec, ["leak", "urgent"])

    new_tasks, _ops, changed = dc.apply_template_label_diff(
        spec["id"], ["leak", "urgent"], ["leak"], stored
    )
    assert changed is True
    assert new_tasks[tid]["labels"] == ["leak"]


def test_a_label_a_person_added_to_one_task_survives_a_spec_change():
    spec = _normalized_spec()
    stored, tid = _labelled_task(spec, ["leak", "upstairs"])

    new_tasks, _ops, _changed = dc.apply_template_label_diff(
        spec["id"], ["leak"], ["urgent"], stored
    )
    assert new_tasks[tid]["labels"] == ["upstairs", "urgent"]


def test_a_spec_label_a_person_removed_stays_removed_when_another_changes():
    # The person took "leak" off this one task. A later change that only adds
    # "urgent" must not put "leak" back.
    spec = _normalized_spec()
    stored, tid = _labelled_task(spec, [])

    new_tasks, _ops, _changed = dc.apply_template_label_diff(
        spec["id"], ["leak"], ["leak", "urgent"], stored
    )
    assert new_tasks[tid]["labels"] == ["urgent"]


def test_an_added_label_the_task_already_has_is_not_repeated():
    spec = _normalized_spec()
    stored, tid = _labelled_task(spec, ["urgent"])

    new_tasks, ops, changed = dc.apply_template_label_diff(
        spec["id"], [], ["urgent"], stored
    )
    assert (changed, ops) == (False, [])
    assert new_tasks[tid]["labels"] == ["urgent"]


def test_an_unchanged_label_set_changes_nothing():
    spec = _normalized_spec()
    stored, tid = _labelled_task(spec, ["leak"])

    _new, ops, changed = dc.apply_template_label_diff(
        spec["id"], ["leak"], ["leak"], stored
    )
    assert (changed, ops) == (False, [])
    assert stored[tid]["labels"] == ["leak"]


def test_a_reordered_label_set_changes_nothing():
    spec = _normalized_spec()
    stored, _tid = _labelled_task(spec, ["a", "b"])

    _new, ops, changed = dc.apply_template_label_diff(
        spec["id"], ["a", "b"], ["b", "a"], stored
    )
    assert (changed, ops) == (False, [])


def test_the_label_diff_leaves_another_specs_tasks_alone():
    spec = _normalized_spec()
    other = dc.normalize_declarative_companion(_spec(name="Other"))
    foreign, foreign_tid = _labelled_task(other, ["leak"], "sensor.other_pings")
    mine, tid = _labelled_task(spec, ["leak"])
    tasks = {**foreign, **mine}

    new_tasks, ops, changed = dc.apply_template_label_diff(
        spec["id"], ["leak"], [], tasks
    )
    assert changed is True
    assert [task["id"] for _kind, task in ops] == [tid]
    assert new_tasks[tid]["labels"] == []
    assert new_tasks[foreign_tid]["labels"] == ["leak"]


def test_the_label_diff_skips_a_task_no_spec_owns():
    spec = _normalized_spec()
    mine, tid = _labelled_task(spec, [])
    tasks = {"plain": {"id": "plain", "labels": ["x"]}, **mine}

    new_tasks, ops, _changed = dc.apply_template_label_diff(
        spec["id"], ["x"], ["y"], tasks
    )
    assert new_tasks["plain"]["labels"] == ["x"]
    assert [task["id"] for _kind, task in ops] == [tid]


def test_the_label_diff_reaches_a_paused_task():
    spec = _normalized_spec()
    stored, tid = _labelled_task(spec, [])
    paused, _ops, _changed = dc.pause_spec_tasks(spec["id"], stored)

    new_tasks, _ops, changed = dc.apply_template_label_diff(
        spec["id"], [], ["leak"], paused
    )
    assert changed is True
    assert new_tasks[tid]["labels"] == ["leak"]


def test_the_label_diff_handles_a_task_with_no_labels_key():
    spec = _normalized_spec()
    stored, tid, _key, _m = _stored_task(spec)
    del stored[tid]["labels"]

    new_tasks, _ops, _changed = dc.apply_template_label_diff(
        spec["id"], [], ["leak"], stored
    )
    assert new_tasks[tid]["labels"] == ["leak"]


def test_the_reconcile_pass_never_puts_back_a_label_a_person_removed():
    # The pass runs on any registry event. If it restored the spec labels, removing
    # a label from one task would last only until the next one.
    spec = _normalized_spec(
        task_template={"name_template": "n", "notes_template": "", "labels": ["leak"]}
    )
    stored, tid, key, m = _stored_task(spec)
    assert stored[tid]["labels"] == ["leak"]
    stored[tid]["labels"] = []

    new_tasks, _ops, _changed = dc.reconcile_declarative_tasks(
        spec, {key: m}, stored, _rendered(key), config_entry_id=ENTRY, now=NOW
    )
    assert new_tasks[tid]["labels"] == []


def test_the_label_diff_reaches_a_task_past_one_that_needs_no_change():
    # The first task already has the added label. Walking past it has to be a skip,
    # not a stop, or the rest of the spec's tasks never get the label.
    spec = _normalized_spec()
    first, first_tid = _labelled_task(spec, ["urgent"], "sensor.first_pings")
    second, second_tid = _labelled_task(spec, [], "sensor.second_pings")
    tasks = {**first, **second}

    new_tasks, ops, changed = dc.apply_template_label_diff(
        spec["id"], [], ["urgent"], tasks
    )
    assert changed is True
    assert [task["id"] for _kind, task in ops] == [second_tid]
    assert new_tasks[second_tid]["labels"] == ["urgent"]
    assert new_tasks[first_tid]["labels"] == ["urgent"]


# --- Localized task names ---------------------------------------------------


def test_unchanged_preset_task_names_follow_the_language(monkeypatch):
    texts = {
        "name_template": {"en": "{{ task_name }}", "de": "{{ task_name }}"},
        "notes_template": {"en": "", "de": ""},
        "task_names": {
            "en": {"filter_time_left": "Replace filter"},
            "de": {"filter_time_left": "Filter ersetzen"},
        },
    }
    monkeypatch.setitem(presets.PRESET_TASK_TEXT, "demo_keys", texts)
    spec = {
        "preset_id": "demo_keys",
        "task_template": {
            "name_template": "{{ task_name }}",
            "notes_template": "",
            "task_names": {"filter_time_left": "Replace filter"},
        },
    }
    localized = presets.localized_task_template(spec, "de")
    assert localized["task_names"] == {"filter_time_left": "Filter ersetzen"}
    # An edited table is the user's and stays as written.
    spec["task_template"]["task_names"] = {"filter_time_left": "Swap the filter"}
    localized = presets.localized_task_template(spec, "de")
    assert localized["task_names"] == {"filter_time_left": "Swap the filter"}


def _demo_texts():
    return {
        "name_template": {"en": "{{ task_name }}", "de": "{{ task_name }}"},
        "notes_template": {"en": "", "de": ""},
        "task_names": {
            "en": {"filter_time_left": "Replace filter", "brush": "Replace brush"},
            "de": {"filter_time_left": "Filter ersetzen", "brush": "Bürste ersetzen"},
        },
    }


def _demo_spec(task_names):
    return {
        "preset_id": "demo_keys",
        "task_template": {"name_template": "{{ task_name }}", "task_names": task_names},
    }


def test_b13_3_task_names_follow_the_language_one_entry_at_a_time(monkeypatch):
    monkeypatch.setitem(presets.PRESET_TASK_TEXT, "demo_keys", _demo_texts())
    # Saved before the catalog added "brush", with one entry the user changed.
    spec = _demo_spec({"filter_time_left": "Replace filter", "old": "My own name"})
    localized = presets.localized_task_template(spec, "de")
    assert localized["task_names"] == {
        "filter_time_left": "Filter ersetzen",
        "old": "My own name",
    }
    # And back again, from the German text.
    spec = _demo_spec({"filter_time_left": "Filter ersetzen", "brush": "Mine"})
    localized = presets.localized_task_template(spec, "en")
    assert localized["task_names"] == {
        "filter_time_left": "Replace filter",
        "brush": "Mine",
    }


def test_b13_3_a_key_the_catalog_dropped_follows_its_duty_name(monkeypatch):
    monkeypatch.setitem(presets.PRESET_TASK_TEXT, "demo_keys", _demo_texts())
    duty = presets.DUTY_NAMES["replace_filter"]
    spec = _demo_spec({"gone_key": duty["fr"]})
    localized = presets.localized_task_template(spec, "de")
    assert localized["task_names"] == {"gone_key": duty["de"]}


def test_b13_3_the_result_is_a_new_table(monkeypatch):
    texts = _demo_texts()
    monkeypatch.setitem(presets.PRESET_TASK_TEXT, "demo_keys", texts)
    stored = dict(texts["task_names"]["en"])
    localized = presets.localized_task_template(_demo_spec(stored), "de")
    assert localized["task_names"] == texts["task_names"]["de"]
    assert localized["task_names"] is not texts["task_names"]["de"]
    localized["task_names"]["brush"] = "changed"
    assert texts["task_names"]["de"]["brush"] == "Bürste ersetzen"


def test_b13_3_a_shipped_preset_default_spec_does_not_share_its_table():
    preset = next(p for p in presets.CATALOG_PRESETS if p["id"] == "qnap_reading_high")
    spec = presets.localized_default_spec(preset, "de", "Q")
    table = presets.PRESET_TASK_TEXT["qnap_reading_high"]["task_names"]["de"]
    assert spec["task_template"]["task_names"] == table
    assert spec["task_template"]["task_names"] is not table


def test_a_preset_without_task_names_leaves_the_table_alone():
    spec = {
        "preset_id": "firmware_update_available",
        "task_template": {
            "name_template": "Update {{ friendly_name }}",
            "notes_template": "",
            "task_names": {"k": "Mine"},
        },
    }
    assert presets.localized_task_template(spec, "de")["task_names"] == {"k": "Mine"}


# --- Integration presets -----------------------------------------------------

_INTEGRATION_PRESETS = [p for p in presets.CATALOG_PRESETS if "name_args" in p]
_LANGS = sorted(
    path.stem
    for path in (
        __import__("pathlib").Path(__file__).resolve().parents[2]
        / "custom_components"
        / "home_keeper"
        / "backend_strings"
    ).glob("*.json")
)


def test_the_integration_presets_are_built_from_the_catalog():
    catalog = __import__("hk_declarative_presets_catalog").INTEGRATIONS
    assert len(catalog) > 50
    built = {p["requires_integration"] for p in _INTEGRATION_PRESETS}
    assert built == {entry["domain"] for entry in catalog}
    # The 3 general presets stay first, so the picker lists them the same way.
    assert [p["id"] for p in presets.CATALOG_PRESETS[:3]] == [
        "device_pulse",
        "firmware_update_available",
        "device_stopped_reporting",
    ]


def test_preset_ids_are_unique_and_fit_the_field():
    ids = [p["id"] for p in presets.CATALOG_PRESETS]
    assert len(ids) == len(set(ids))
    assert all(len(i) <= 100 for i in ids)


def test_every_catalog_key_reaches_exactly_one_preset_with_a_task_name():
    catalog = __import__("hk_declarative_presets_catalog").INTEGRATIONS
    names = __import__("hk_declarative_preset_text").DUTY_NAMES
    for entry in catalog:
        mine = [
            p
            for p in _INTEGRATION_PRESETS
            if p["requires_integration"] == entry["domain"]
        ]
        for duty in entry["duties"]:
            for key in duty["keys"]:
                owners = [
                    p
                    for p in mine
                    if key in p["default_spec"]["selection"]["translation_keys"]
                ]
                platform = duty.get("platform", "sensor")
                owners = [
                    p
                    for p in owners
                    if p["default_spec"]["selection"]["domain"] == platform
                ]
                assert len(owners) == 1, (entry["domain"], key)
                spec = owners[0]["default_spec"]
                assert spec["selection"]["target_integration"] == entry["domain"]
                assert (
                    spec["task_template"]["task_names"][key]
                    == names[duty["duty"]]["en"]
                )


def test_every_integration_preset_selects_by_key_and_never_by_regex():
    for preset in _INTEGRATION_PRESETS:
        selection = preset["default_spec"]["selection"]
        assert "entity_regex" not in selection, preset["id"]
        assert selection["translation_keys"], preset["id"]


def test_every_duty_has_a_name_in_every_language():
    names = __import__("hk_declarative_preset_text").DUTY_NAMES
    for duty, table in names.items():
        assert sorted(table) == _LANGS, duty
        assert all(text.strip() for text in table.values()), duty


def test_every_integration_preset_ships_its_task_names_in_every_language():
    for preset in _INTEGRATION_PRESETS:
        tables = presets.PRESET_TASK_TEXT[preset["id"]]["task_names"]
        assert sorted(tables) == _LANGS, preset["id"]
        english = preset["default_spec"]["task_template"]["task_names"]
        assert tables["en"] == english
        for lang, table in tables.items():
            assert set(table) == set(english), (preset["id"], lang)


def _per_instance_keys() -> set[str]:
    catalog = __import__("hk_declarative_presets_catalog").INTEGRATIONS
    return {
        (entry["domain"], key)
        for entry in catalog
        for duty in entry["duties"]
        if duty.get("per_instance")
        for key in duty["keys"]
    }


def test_a_preset_names_the_entity_when_two_keys_share_a_task_name():
    per_instance = _per_instance_keys()
    for preset in _INTEGRATION_PRESETS:
        template = preset["default_spec"]["task_template"]
        names = list(template["task_names"].values())
        domain = preset["requires_integration"]
        by_entity = len(set(names)) < len(names) or any(
            (domain, key) in per_instance for key in template["task_names"]
        )
        expected = "{{ friendly_name }}" if by_entity else "device_name"
        assert expected in template["name_template"], preset["id"]


def test_b13_2_a_per_instance_key_names_the_entity():
    by_id = {p["id"]: p for p in _INTEGRATION_PRESETS}
    qnap = by_id["qnap_reading_high"]["default_spec"]["task_template"]
    assert qnap["name_template"] == presets._NAME_BY_ENTITY
    assert ("qnap", "volume_percentage_used") in _per_instance_keys()
    # Synology makes one device for each volume, so the device name is enough.
    synology = by_id["synology_dsm_reading_high"]["default_spec"]["task_template"]
    assert synology["name_template"] == presets._NAME_BY_DEVICE
    assert presets.PRESET_TASK_TEXT["qnap_reading_high"]["name_template"]["de"] == (
        presets._NAME_BY_ENTITY
    )


def test_b13_1_the_lg_thinq_alert_selects_only_the_enum_sensor():
    by_id = {p["id"]: p for p in _INTEGRATION_PRESETS}
    selection = by_id["lg_thinq_alert_replace"]["default_spec"]["selection"]
    assert selection["device_class"] == "enum"
    assert selection["translation_keys"] == ["fresh_air_filter"]
    # The other LG ThinQ presets select every device class, as before.
    others = [
        p
        for p in _INTEGRATION_PRESETS
        if p["requires_integration"] == "lg_thinq"
        and p["id"] != "lg_thinq_alert_replace"
    ]
    assert others
    assert all("device_class" not in p["default_spec"]["selection"] for p in others)
    # The spec still normalizes, with the class kept.
    spec = dc.normalize_declarative_companion(
        by_id["lg_thinq_alert_replace"]["default_spec"]
    )
    assert spec["selection"]["device_class"] == "enum"


def test_b13_1_the_alert_matches_the_enum_entity_and_not_the_percentage_one():
    by_id = {p["id"]: p for p in _INTEGRATION_PRESETS}
    spec = dc.normalize_declarative_companion(
        by_id["lg_thinq_alert_replace"]["default_spec"]
    )
    snapshot = _snapshot(
        _entity(
            "sensor.fridge_fresh_air_filter",
            platform="lg_thinq",
            translation_key="fresh_air_filter",
            original_device_class="enum",
        ),
        _entity(
            "sensor.fridge_fresh_air_filter_2",
            platform="lg_thinq",
            translation_key="fresh_air_filter",
        ),
    )
    matched = dc.expand_spec(spec, snapshot)
    assert [m["entity"]["entity_id"] for m in matched.values()] == [
        "sensor.fridge_fresh_air_filter"
    ]


def test_b13_1_a_device_class_duty_gets_its_own_group(monkeypatch):
    entry = {
        "domain": "demo",
        "brand": "Demo",
        "icon": "mdi:x",
        "duties": [
            {"duty": "replace_filter", "shape": "alert", "keys": ["a"], "state": "on"},
            {
                "duty": "replace_filter",
                "shape": "alert",
                "keys": ["b"],
                "state": "on",
                "device_class": "enum",
            },
        ],
    }
    monkeypatch.setattr(presets, "INTEGRATIONS", [entry])
    built, _texts = presets._integration_presets()
    selections = [p["default_spec"]["selection"] for p in built]
    assert [s["translation_keys"] for s in selections] == [["a"], ["b"]]
    assert [s.get("device_class") for s in selections] == [None, "enum"]


def test_the_english_preset_name_matches_the_backend_string():
    for preset in _INTEGRATION_PRESETS:
        assert preset["default_spec"]["name"] == backend_i18n.resolve_string(
            "en", preset["name_key"], **preset["name_args"]
        )


def test_every_shape_string_exists_in_every_language():
    for preset in _INTEGRATION_PRESETS:
        for lang in _LANGS:
            for key in (preset["name_key"], preset["description_key"]):
                text = backend_i18n.resolve_string(lang, key, **preset["name_args"])
                assert text != key, (lang, key)
                assert preset["name_args"]["integration"] in text, (lang, key)


def test_a_single_limit_is_a_threshold_and_mixed_limits_look_up_the_key():
    one = [{"keys": ["a"], "limit": 10}, {"keys": ["b"], "limit": 10}]
    assert presets._trigger("percent_low", one) == {
        "mode": "threshold",
        "comparison": "<",
        "value": 10,
        "clear_on_recover": True,
    }
    assert presets._trigger("reading_high", one)["comparison"] == ">"
    mixed = [{"keys": ["a", "b"], "limit": 10}, {"keys": ["c"], "limit": 5}]
    trigger = presets._trigger("reading_low", mixed)
    assert trigger == {
        "mode": "template",
        "template": "{{ state | float < {'a': 10, 'b': 10, 'c': 5}[translation_key] }}",
        "clear_on_recover": True,
    }


def test_the_time_triggers_compare_in_hours():
    life = presets._trigger("life_low", [{"keys": ["a"], "limit": 24}])
    assert life["template"] == (
        "{{ state | float < 10 if attributes.unit_of_measurement == '%' "
        "else state | float * "
        + presets._TIME_FACTORS
        + "[attributes.unit_of_measurement]"
        " < 24 }}"
    )
    wear = presets._trigger("wear_high", [{"keys": ["a"], "limit": 100}])
    assert wear["template"] == (
        "{{ state | float * "
        + presets._TIME_FACTORS
        + ".get(attributes.get('unit_of_measurement'), 1) > 100 }}"
    )
    assert wear["clear_on_recover"] is True


def test_a_life_trigger_with_no_unit_is_found():
    life = presets._trigger("life_low", [{"keys": ["a"], "limit": 24}])["template"]
    per_key = [{"keys": ["a"], "limit": 24}, {"keys": ["b"], "limit": 48}]
    for template in (life, presets._trigger("life_low", per_key)["template"]):
        assert presets.lacks_life_unit(template, {})
        assert presets.lacks_life_unit(template, {"unit_of_measurement": None})
        assert not presets.lacks_life_unit(template, {"unit_of_measurement": "h"})
        assert not presets.lacks_life_unit(template, {"unit_of_measurement": "%"})
    wear = presets._trigger("wear_high", [{"keys": ["a"], "limit": 100}])["template"]
    assert not presets.lacks_life_unit(wear, {})
    assert not presets.lacks_life_unit("{{ attributes.levl > 3 }}", {})


def test_a_life_trigger_that_a_release_saved_is_still_found():
    # A saved companion keeps this text. If the start of the trigger changes, make
    # lacks_life_unit find the old and the new start. Do not edit the text here.
    saved = (
        "{{ state | float < 10 if attributes.unit_of_measurement == '%' "
        "else state | float * {'h': 1, 'd': 24}[attributes.unit_of_measurement] < 24 }}"
    )
    assert presets.lacks_life_unit(saved, {})


def test_an_alert_watches_its_state():
    assert presets._trigger("alert", [{"keys": ["a"], "state": "present"}]) == {
        "mode": "state",
        "state": "present",
        "clear_on_recover": True,
    }


def test_the_time_table_reads_every_spelling_of_a_time_unit():
    # The table is Jinja, and as a Python expression it is a plain dict literal.
    factors = eval(presets._TIME_FACTORS, {"__builtins__": {}})
    hours = {"h": 1, "hr": 1, "hrs": 1, "hours": 1}
    assert {unit: factors[unit] for unit in hours} == hours
    assert factors["minutes"] == factors["mins"] == factors["min"] == 1 / 60
    assert factors["seconds"] == factors["sec"] == factors["s"] == 1 / 3600
    assert factors["days"] == factors["day"] == factors["d"] == 24
    assert factors["weeks"] == factors["week"] == factors["w"] == 168
    assert factors["ms"] == 1 / 3600000
    # Every shipped trigger still fits the template field.
    for preset in presets.CATALOG_PRESETS:
        assert len(preset["default_spec"]["trigger"].get("template", "")) <= 1000


# --- Only these devices -----------------------------------------------------


def test_device_ids_keep_only_the_entities_of_those_devices():
    spec = _normalized_spec(
        selection={"target_integration": "roborock", "device_ids": ["dev_a", " dev_a "]}
    )
    assert spec["selection"]["device_ids"] == ["dev_a"]
    entities = _snapshot(
        _entity("sensor.a_filter", platform="roborock", device_id="dev_a"),
        _entity("sensor.b_filter", platform="roborock", device_id="dev_b"),
        _entity("sensor.no_device", platform="roborock"),
    )
    matched = {
        m["entity"]["entity_id"] for m in dc.expand_spec(spec, entities).values()
    }
    assert matched == {"sensor.a_filter"}


def test_no_device_ids_keeps_every_device():
    spec = _normalized_spec(selection={"target_integration": "roborock"})
    assert spec["selection"]["device_ids"] == []
    entities = _snapshot(
        _entity("sensor.a", platform="roborock", device_id="dev_a"),
        _entity("sensor.b", platform="roborock"),
    )
    assert len(dc.expand_spec(spec, entities)) == 2


# --- The key list -----------------------------------------------------------


def test_summarize_keys_counts_each_key_and_names_one_example():
    snapshot = _snapshot(
        _entity(
            "sensor.kitchen_filter",
            platform="roborock",
            translation_key="filter_time_left",
            original_name="Kitchen vacuum Filter time left",
        ),
        _entity(
            "sensor.upstairs_filter",
            platform="roborock",
            translation_key="filter_time_left",
            original_name="Upstairs vacuum Filter time left",
        ),
        _entity(
            "sensor.kitchen_brush",
            platform="roborock",
            translation_key="main_brush_time_left",
            name="Brush left",
            original_name="Kitchen vacuum Main brush time left",
        ),
        _entity("sensor.kitchen_raw", platform="roborock"),  # no key
        _entity(
            "sensor.off", platform="roborock", translation_key="off", disabled=True
        ),
        _entity("sensor.other", platform="ecovacs", translation_key="filter_time_left"),
    )
    assert dc.summarize_keys(snapshot, "roborock") == {
        "keys": [
            {
                "key": "filter_time_left",
                "count": 2,
                "example_entity_id": "sensor.kitchen_filter",
                "example_name": "Kitchen vacuum Filter time left",
            },
            {
                "key": "main_brush_time_left",
                "count": 1,
                "example_entity_id": "sensor.kitchen_brush",
                # The name a person gave the entity wins over the integration's.
                "example_name": "Brush left",
            },
        ],
        "without_key": 1,
    }


def test_summarize_keys_narrows_to_a_domain_and_handles_no_name():
    snapshot = _snapshot(
        _entity("sensor.a", platform="demo", translation_key="level"),
        _entity(
            "binary_sensor.b",
            platform="demo",
            domain="binary_sensor",
            translation_key="low",
        ),
    )
    only_binary = dc.summarize_keys(snapshot, "demo", "binary_sensor")
    assert [k["key"] for k in only_binary["keys"]] == ["low"]
    assert only_binary["keys"][0]["example_name"] == ""
    assert only_binary["without_key"] == 0
    assert dc.summarize_keys(snapshot, "nothing") == {"keys": [], "without_key": 0}


_SHIPPED_IDS = __import__("pathlib").Path(__file__).with_name("shipped_preset_ids.txt")


def test_shipped_preset_ids_never_change():
    # A saved companion keeps its preset_id, and the panel and the task text use it
    # to find the preset. A renamed or removed id breaks every companion that has it.
    shipped = {
        line.strip()
        for line in _SHIPPED_IDS.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.startswith("#")
    }
    current = {p["id"] for p in presets.CATALOG_PRESETS}
    assert shipped - current == set(), "a shipped preset id changed or went away"
    assert current - shipped == set(), "add the new preset id to shipped_preset_ids.txt"


def test_every_catalog_duty_has_a_known_shape_and_a_numeric_limit():
    catalog = __import__("hk_declarative_presets_catalog").INTEGRATIONS
    for entry in catalog:
        for duty in entry["duties"]:
            where = (entry["domain"], duty["duty"])
            assert duty["shape"] in presets.SHAPES, where
            assert duty.get("platform", "sensor") in {"sensor", "binary_sensor"}, where
            assert duty["keys"], where
            for key in duty["keys"]:
                assert isinstance(key, str) and key and key == key.strip(), where
            if duty["shape"] == "alert":
                assert duty.get("limit") is None, where
                state = duty.get("state")
                assert isinstance(state, str) and state, where
                assert state == state.strip(), where
            else:
                limit = duty["limit"]
                assert isinstance(limit, int | float), where
                assert not isinstance(limit, bool), where
                assert limit > 0, where
                if duty["shape"] == "percent_low":
                    assert limit < 100, where


def test_electrolux_covers_the_core_filter_state_sensors():
    # Core Electrolux has enum sensors `filter_state_air` and `filter_state_water`.
    # An enum sensor reports the option key, which is lower case: `change`.
    catalog = __import__("hk_declarative_presets_catalog").INTEGRATIONS
    entry = next(e for e in catalog if e["domain"] == "electrolux")
    assert "home-assistant/core" in entry["source"]
    by_duty = {d["duty"]: d for d in entry["duties"] if d.get("state") == "change"}
    assert by_duty["replace_filter"]["keys"] == ["filter_state_air"]
    assert by_duty["replace_water_filter"]["keys"] == ["filter_state_water"]
    assert "electrolux_alert_change" in {p["id"] for p in presets.CATALOG_PRESETS}


def test_connectlife_alert_covers_the_dryer_and_the_washer_dryer_filter():
    # A tumble dryer (type 030) reports `Clean_Filter`. The washer-dryer
    # 025-1wfj1200087d reports `DryFilterRemindFlag`.
    by_id = {p["id"]: p for p in presets.CATALOG_PRESETS}
    spec = by_id["connectlife_alert_binary_sensor_on"]["default_spec"]
    names = spec["task_template"]["task_names"]
    assert names["clean_filter"] == "Clean the filter"
    assert names["dryfilterremindflag"] == "Clean the lint filter"
    assert set(names) == set(spec["selection"]["translation_keys"])
    # Each key has its own task name, so the device name is enough in the title.
    assert "device_name" in spec["task_template"]["name_template"]


def test_vesync_filter_preset_cleans_the_pre_filter_and_replaces_the_others():
    # The VeSync status has a `preFilterLastCleanDate`: a person cleans the pre-filter.
    by_id = {p["id"]: p for p in presets.CATALOG_PRESETS}
    names = by_id["vesync_percent_low"]["default_spec"]["task_template"]["task_names"]
    assert names == {
        "filter_life": "Replace the filter",
        "hepa_filter_life": "Replace the filter",
        "carbon_filter_life": "Replace the filter",
        "pre_filter_life": "Clean the filter",
    }


def test_blanco_preset_covers_the_filter_and_the_co2_cylinder():
    by_id = {p["id"]: p for p in presets.CATALOG_PRESETS}
    preset = by_id["blanco_unit_ha_percent_low"]
    names = preset["default_spec"]["task_template"]["task_names"]
    assert names == {
        "filter_remaining": "Replace the water filter",
        "co2_remaining": "Replace the CO2 cylinder",
    }


def test_vicare_preset_opens_a_salt_task_two_weeks_before_the_salt_runs_out():
    catalog = __import__("hk_declarative_presets_catalog").INTEGRATIONS
    vicare = next(e for e in catalog if e["domain"] == "vicare")
    duties = {d["duty"]: d for d in vicare["duties"]}
    salt = duties["refill_softener_salt"]
    assert salt["shape"] == "life_low"
    assert salt["keys"] == ["salt_supply"]
    assert salt["limit"] == 336


def _ent(entity_id, platform, key=None, **over):
    return {
        "entity_id": entity_id,
        "entity_registry_id": "r-" + entity_id,
        "platform": platform,
        "domain": entity_id.split(".")[0],
        "translation_key": key,
        "disabled": False,
        **over,
    }


_COUNT_SNAPSHOT = {
    "entities": [
        # A Tuya light: the integration is installed, but it has no vacuum parts.
        _ent("light.desk", "tuya", "light"),
        _ent("sensor.vac_filter", "roborock", "filter_time_left"),
        _ent("sensor.vac_brush", "roborock", "main_brush_time_left"),
        _ent("sensor.vac_old", "roborock", "filter_time_left", disabled=True),
        _ent("binary_sensor.vac_filter", "roborock", "filter_time_left"),
        _ent("sensor.other_filter", "ecovacs", "filter_time_left"),
    ]
}


def test_count_matches_counts_each_selection_by_its_own_filters():
    counts = dc.count_matches(
        {
            "tuya_vacuum": {
                "target_integration": "tuya",
                "domain": "sensor",
                "translation_keys": ["filter_life"],
            },
            "roborock": {
                "target_integration": "roborock",
                "domain": "sensor",
                "translation_keys": ["filter_time_left", "main_brush_time_left"],
            },
            "roborock_filter_any_domain": {
                "target_integration": "roborock",
                "translation_keys": ["filter_time_left"],
            },
            "missing": {"target_integration": "nothing_here"},
        },
        _COUNT_SNAPSHOT,
    )
    # The disabled entity and the other integration's entity with the same key do
    # not count; the binary sensor counts only where no domain is set.
    assert counts == {
        "tuya_vacuum": 0,
        "roborock": 2,
        "roborock_filter_any_domain": 2,
        "missing": 0,
    }


def test_count_matches_without_a_target_reads_every_integration_and_the_regex():
    counts = dc.count_matches(
        {
            "any_filter": {"translation_keys": ["filter_time_left"]},
            "regex": {"entity_regex": r"sensor\.vac_.*"},
            "everything": {},
        },
        _COUNT_SNAPSHOT,
    )
    assert counts == {"any_filter": 3, "regex": 2, "everything": 5}


def test_count_matches_handles_an_empty_registry():
    assert dc.count_matches({"a": {"target_integration": "x"}}, {}) == {"a": 0}
    assert dc.count_matches({}, _COUNT_SNAPSHOT) == {}


def test_b12_1_dormant_keys_read_past_an_enabled_and_a_missed_entity():
    spec = _normalized_spec()
    snapshot = _snapshot(
        _entity("sensor.lab_total_failed_pings"),
        _entity("sensor.router_temperature", disabled=True),
        _entity("sensor.hub_total_failed_pings", disabled=True),
    )
    assert dc.dormant_keys(spec, snapshot) == {
        (spec["id"], "reg_hub_total_failed_pings")
    }


def test_b12_1_a_task_with_no_enabled_key_is_on_and_gets_paused():
    spec = _normalized_spec()
    stored, tid, key, _m = _stored_task(spec)
    del stored[tid]["enabled"]
    paused, ops, _changed = dc.reconcile_declarative_tasks(
        spec, {}, stored, {}, config_entry_id=ENTRY, now=NOW, dormant={key}
    )
    assert [kind for kind, _task in ops] == ["paused"]
    assert paused[tid]["enabled"] is False


def test_b12_1_the_orphan_pass_reads_past_a_matched_task():
    spec = _normalized_spec()
    kept_key, kept = _match("sensor.hub_total_failed_pings", spec["id"])
    gone_key, gone = _match("sensor.lab_total_failed_pings", spec["id"])
    rendered = {**_rendered(kept_key), **_rendered(gone_key)}
    stored, _ops, _ = dc.reconcile_declarative_tasks(
        spec,
        {kept_key: kept, gone_key: gone},
        {},
        rendered,
        config_entry_id=ENTRY,
        now=NOW,
    )
    _new, ops, _ = dc.reconcile_declarative_tasks(
        spec,
        {kept_key: kept},
        stored,
        rendered,
        config_entry_id=ENTRY,
        now=NOW,
        dormant={gone_key},
    )
    assert [(kind, dc.task_key(task)) for kind, task in ops] == [("paused", gone_key)]


def test_b12_1_a_paused_orphan_does_not_stop_the_orphan_pass():
    spec = _normalized_spec()
    off_key, off = _match("sensor.hub_total_failed_pings", spec["id"])
    gone_key, gone = _match("sensor.lab_total_failed_pings", spec["id"])
    rendered = {**_rendered(off_key), **_rendered(gone_key)}
    stored, _ops, _ = dc.reconcile_declarative_tasks(
        spec,
        {off_key: off, gone_key: gone},
        {},
        rendered,
        config_entry_id=ENTRY,
        now=NOW,
    )
    new_tasks, ops, _ = dc.reconcile_declarative_tasks(
        spec, {}, stored, {}, config_entry_id=ENTRY, now=NOW, dormant={off_key}
    )
    assert [(kind, dc.task_key(task)) for kind, task in ops] == [
        ("paused", off_key),
        ("deleted", gone_key),
    ]
    assert [dc.task_key(t) for t in new_tasks.values()] == [off_key]


# --- The general presets on the shared counter --------------------------------
#
# The Tasks-tab suggestions count every preset with ``count_matches``, the general
# ones too, so these pin what the three general presets match now.


def _general_counts(snapshot):
    general = {
        p["id"]: p["default_spec"]["selection"]
        for p in presets.CATALOG_PRESETS
        if "name_args" not in p
    }
    return dc.count_matches(general, snapshot)


def test_general_presets_count_what_they_select():
    snapshot = _snapshot(
        _entity("update.router", platform="unifi", domain="update"),
        _entity("update.hacs", platform="hacs", domain="update"),
        _entity("update.off", platform="hacs", domain="update", disabled=True),
        _entity("sensor.plug_last_seen", platform="mqtt", device_class="timestamp"),
        # A last-seen sensor that is not a timestamp (a phone, a text state).
        _entity("sensor.phone_last_seen", platform="mobile_app"),
        # Device Pulse: the ping status counts; its counters and its summary do not.
        _entity(
            "binary_sensor.nas_ping",
            domain="binary_sensor",
            device_class="connectivity",
        ),
        _entity("sensor.nas_total_failed_pings"),
        _entity(
            "binary_sensor.all_devices_online",
            domain="binary_sensor",
            device_class="problem",
        ),
        # A connectivity sensor of another integration is not a Device Pulse one.
        _entity(
            "binary_sensor.other_ping",
            platform="ping",
            domain="binary_sensor",
            device_class="connectivity",
        ),
    )
    assert _general_counts(snapshot) == {
        "device_pulse": 1,
        "firmware_update_available": 2,
        "device_stopped_reporting": 1,
    }


def test_general_presets_count_zero_without_their_entities():
    snapshot = _snapshot(
        _entity(
            "binary_sensor.other_ping",
            platform="ping",
            domain="binary_sensor",
            device_class="connectivity",
        )
    )
    assert _general_counts(snapshot) == {
        "device_pulse": 0,
        "firmware_update_available": 0,
        "device_stopped_reporting": 0,
    }


# --- Preset limits in the description -----------------------------------------


def _fake_resolve(lang, key, **params):
    """A resolver that shows what it was asked, so a test reads the call itself."""
    return f"{lang}:{key}:" + ",".join(f"{k}={params[k]}" for k in sorted(params))


def test_preset_limits_follow_the_trigger_shape():
    by_id = {p["id"]: p for p in presets.CATALOG_PRESETS}
    assert by_id["zha_wear_high"]["limit"] == {
        "kind": "hours",
        "value": 4320,
        "above": True,
    }
    assert by_id["dreo_percent_low"]["limit"] == {
        "kind": "percent",
        "value": 10,
        "above": False,
    }
    assert by_id["dantherm_life_low"]["limit"] == {
        "kind": "hours",
        "value": 168,
        "above": False,
    }
    assert by_id["synology_dsm_reading_high"]["limit"] == {
        "kind": "number",
        "value": 85,
        "above": True,
    }
    assert by_id["ondilo_ico_reading_low"]["limit"] == {
        "kind": "number",
        "value": 2700,
        "above": False,
    }
    # The Roborock tub counter counts washes, so its limit is not hours.
    assert by_id["roborock_wear_high"]["limit"]["kind"] == "number"


def test_a_preset_with_no_one_limit_has_none():
    by_id = {p["id"]: p for p in presets.CATALOG_PRESETS}
    # Its keys have different limits, so no one number describes it.
    assert "limit" not in by_id["tplink_life_low"]
    assert "limit" not in by_id["connectlife_wear_high"]
    # An alert compares with a state, not a number.
    alerts = [p for p in _INTEGRATION_PRESETS if ".alert." in p["description_key"]]
    assert alerts
    assert all("limit" not in p for p in alerts)
    # The general presets have their own text.
    assert all("limit" not in p for p in presets.CATALOG_PRESETS[:3])


@pytest.mark.parametrize(
    ("limit", "expected"),
    [
        ({"kind": "percent", "value": 10, "above": False}, "10%"),
        ({"kind": "number", "value": 2700, "above": False}, "2700"),
        ({"kind": "number", "value": 1.5, "above": False}, "1.5"),
        (
            {"kind": "hours", "value": 24, "above": False},
            "en:declarative_preset.unit.hours:n=24",
        ),
        (
            {"kind": "hours", "value": 36, "above": False},
            "en:declarative_preset.unit.hours:n=36",
        ),
        (
            {"kind": "hours", "value": 48, "above": False},
            "en:declarative_preset.unit.days:n=2",
        ),
        (
            {"kind": "hours", "value": 4320, "above": True},
            "en:declarative_preset.unit.days:n=180",
        ),
        (
            {"kind": "hours", "value": 4380, "above": True},
            "en:declarative_preset.unit.hours:n=4380",
        ),
    ],
)
def test_format_limit(limit, expected):
    assert presets.format_limit(limit, "en", _fake_resolve) == expected


def test_format_limit_says_days_only_from_two():
    # 24 hours is 1 day, and "1 days" is wrong in every language, so it stays hours.
    one_day = {"kind": "hours", "value": 24, "above": False}
    assert presets.format_limit(one_day, "en", backend_i18n.resolve_string) == (
        "24 hours"
    )
    week = {"kind": "hours", "value": 168, "above": False}
    assert presets.format_limit(week, "de", backend_i18n.resolve_string) == "7 Tage"


def test_the_zha_preset_says_its_limit():
    zha = presets.preset_by_id("zha_wear_high")
    assert zha is not None
    text = presets.preset_description(zha, "en", backend_i18n.resolve_string)
    assert text == (
        "Opens a task when a wear counter of a Zigbee (ZHA) device passes its "
        "service limit. Home Keeper completes the task when you reset the counter on "
        "the device. "
        "Limit: above 180 days."
    )
    assert presets.preset_description(zha, "de", backend_i18n.resolve_string).endswith(
        "Grenze: über 180 Tage."
    )


def test_each_shape_adds_its_own_limit_sentence():
    def call(preset_id):
        preset = presets.preset_by_id(preset_id)
        assert preset is not None
        return presets.preset_description(preset, "en", _fake_resolve)

    assert call("dreo_percent_low").startswith(
        "en:declarative_preset.limit.below:description=en:"
        "declarative_preset.shape.percent_low.description:integration=Dreo,limit=10%"
    )
    assert call("dantherm_life_low").startswith("en:declarative_preset.limit.life:")
    assert call("zha_wear_high").startswith("en:declarative_preset.limit.above:")
    assert call("ondilo_ico_reading_low").startswith(
        "en:declarative_preset.limit.below:"
    )
    assert call("synology_dsm_reading_high").startswith(
        "en:declarative_preset.limit.above:"
    )
    # No limit: the shape's own description, as it was.
    assert call("tplink_life_low") == (
        "en:declarative_preset.shape.life_low.description:"
        "integration=TP-Link Tapo vacuum"
    )
    assert call("device_pulse") == "en:declarative_preset.device_pulse.description:"


def test_a_limit_on_a_shape_with_no_limit_sentence_is_not_said():
    preset = dict(presets.CATALOG_PRESETS[3])
    preset["description_key"] = "declarative_preset.shape.alert.description"
    preset["shape"] = "alert"
    preset["limit"] = {"kind": "number", "value": 5, "above": True}
    assert presets.preset_description(preset, "en", _fake_resolve) == (
        "en:declarative_preset.shape.alert.description:"
        f"integration={preset['name_args']['integration']}"
    )


@pytest.mark.parametrize("lang", _LANGS)
def test_every_preset_description_resolves_in_every_language(lang):
    for preset in presets.CATALOG_PRESETS:
        text = presets.preset_description(preset, lang, backend_i18n.resolve_string)
        assert "{" not in text, (lang, preset["id"], text)
        assert "declarative_preset." not in text, (lang, preset["id"], text)
        limit = preset.get("limit")
        if limit is not None:
            said = presets.format_limit(limit, lang, backend_i18n.resolve_string)
            assert said in text, (lang, preset["id"], text)


def test_each_integration_preset_names_its_shape_and_brand():
    dreo = presets.preset_by_id("dreo_percent_low")
    assert dreo is not None
    assert (dreo["shape"], dreo["brand"]) == ("percent_low", "Dreo")
    for preset in presets.CATALOG_PRESETS:
        if "name_args" in preset:
            assert preset["shape"] in presets.SHAPES, preset["id"]
            assert preset["brand"] == preset["name_args"]["integration"]
            assert preset["description_key"] == (
                f"declarative_preset.shape.{preset['shape']}.description"
            )
        else:
            assert "shape" not in preset and "brand" not in preset, preset["id"]


def test_limit_text_says_the_limit_in_a_short_phrase():
    def call(preset_id):
        preset = presets.preset_by_id(preset_id)
        assert preset is not None
        return presets.limit_text(preset, "en", _fake_resolve)

    assert call("dreo_percent_low") == (
        "en:declarative_preset.limit_short.below:limit=10%"
    )
    assert call("dantherm_life_low").startswith(
        "en:declarative_preset.limit_short.life:"
    )
    assert call("zha_wear_high") == (
        "en:declarative_preset.limit_short.above:"
        "limit=en:declarative_preset.unit.days:n=180"
    )
    assert call("ondilo_ico_reading_low").startswith(
        "en:declarative_preset.limit_short.below:"
    )
    assert call("synology_dsm_reading_high").startswith(
        "en:declarative_preset.limit_short.above:"
    )
    # No limit, or a general preset: nothing to say.
    assert call("tplink_life_low") is None
    # Roborock has a different limit for each key, so it has no one number to say.
    assert call("roborock_life_low") is None
    assert call("xiaomi_miio_life_low") is None
    assert call("device_pulse") is None
    assert call("firmware_update_available") is None


def test_limit_text_reads_well_in_english_and_german():
    fumis = presets.preset_by_id("fumis_life_low")
    synology = presets.preset_by_id("synology_dsm_reading_high")
    zha = presets.preset_by_id("zha_wear_high")
    assert fumis is not None and synology is not None and zha is not None
    resolve = backend_i18n.resolve_string
    assert presets.limit_text(fumis, "en", resolve) == "less than 24 hours left"
    assert presets.limit_text(synology, "en", resolve) == "above 85"
    assert presets.limit_text(zha, "de", resolve) == "über 180 Tage"


def test_limit_text_is_none_for_a_shape_with_no_limit_sentence():
    preset = dict(presets.CATALOG_PRESETS[3])
    preset["shape"] = "alert"
    preset["limit"] = {"kind": "number", "value": 5, "above": True}
    assert presets.limit_text(preset, "en", _fake_resolve) is None


@pytest.mark.parametrize("lang", _LANGS)
def test_every_limit_text_resolves_in_every_language(lang):
    for preset in presets.CATALOG_PRESETS:
        text = presets.limit_text(preset, lang, backend_i18n.resolve_string)
        limit = preset.get("limit")
        if limit is None:
            assert text is None, (lang, preset["id"])
            continue
        assert text is not None, (lang, preset["id"])
        assert "{" not in text and "declarative_preset." not in text, (lang, text)
        said = presets.format_limit(limit, lang, backend_i18n.resolve_string)
        assert said in text, (lang, preset["id"], text)


# ── F06-3: the preview reads a draft ─────────────────────────────────────────
def test_f06_3_a_draft_accepts_a_blank_name():
    spec = dc.normalize_declarative_companion(_spec(name=""), draft=True)
    assert spec["name"] == ""


def test_f06_3_a_draft_accepts_an_empty_trigger_value():
    draft = _spec(trigger={"mode": "threshold", "comparison": ">", "value": ""})
    spec = dc.normalize_declarative_companion(draft, draft=True)
    assert spec["trigger"] == {"mode": "threshold", "comparison": ">"}


def test_f06_3_a_draft_still_caps_the_name():
    with raises_exactly(TaskValidationError, "name must be <= 100 characters"):
        dc.normalize_declarative_companion(_spec(name="x" * 101), draft=True)


@pytest.mark.parametrize(
    ("over", "message"),
    [
        ({"name": ""}, "name is required"),
        (
            {"trigger": {"mode": "usage", "target": ""}},
            "sensor.target must be a number",
        ),
    ],
)
def test_f06_3_a_save_still_needs_the_name_and_value(over, message):
    with raises_exactly(TaskValidationError, message):
        dc.normalize_declarative_companion(_spec(**over))


def test_f06_3_the_preview_reads_the_spec_as_a_draft():
    import ast
    from pathlib import Path

    source = (
        Path(__file__).resolve().parents[2]
        / "custom_components"
        / "home_keeper"
        / "websocket_api.py"
    ).read_text()
    preview = next(
        node
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.AsyncFunctionDef)
        and node.name == "ws_preview_declarative_companion"
    )
    assert (
        "dc.normalize_declarative_companion(msg['companion'], "
        "allow_missing_template=True, draft=True)"
    ) in ast.unparse(preview)


def _roborock_time_left_opens(key: str, hours: float) -> bool:
    """Whether the shipped Roborock time-left trigger opens a task for *key*."""
    import jinja2

    trigger = presets.preset_by_id("roborock_life_low")["default_spec"]["trigger"]
    env = jinja2.Environment()
    env.filters["float"] = lambda value: float(value)
    rendered = env.from_string(trigger["template"]).render(
        state=str(hours),
        translation_key=key,
        attributes={"unit_of_measurement": "h"},
    )
    return rendered == "True"


def test_roborock_sensor_cleaning_opens_only_when_the_counter_runs_out():
    # The sensor cycle is 30 h, so a 24 h limit would open the task for most of it.
    assert _roborock_time_left_opens("sensor_time_left", 20.82) is False
    assert _roborock_time_left_opens("sensor_time_left", 5) is False
    assert _roborock_time_left_opens("sensor_time_left", 0) is True
    assert _roborock_time_left_opens("sensor_time_left", -2) is True


def test_roborock_parts_keep_the_24_hour_warning():
    # Parts last 150 h or more, so 24 h is an early warning to order a part.
    assert _roborock_time_left_opens("filter_time_left", 20) is True
    assert _roborock_time_left_opens("filter_time_left", 30) is False


def _time_left_opens(preset_id: str, key: str, hours: float) -> bool:
    """Whether the shipped *preset_id* time-left trigger opens a task for *key*."""
    import jinja2

    trigger = presets.preset_by_id(preset_id)["default_spec"]["trigger"]
    env = jinja2.Environment()
    env.filters["float"] = lambda value: float(value)
    rendered = env.from_string(trigger["template"]).render(
        state=str(hours),
        translation_key=key,
        attributes={"unit_of_measurement": "h"},
    )
    return rendered == "True"


def test_xiaomi_miio_sensor_cleaning_opens_only_when_the_counter_runs_out():
    # The sensor cycle is 30 h (python-miio sensor_dirty_total), so a 24 h limit would
    # open the task for most of it.
    assert _time_left_opens("xiaomi_miio_life_low", "sensor_dirty_left", 20) is False
    assert _time_left_opens("xiaomi_miio_life_low", "sensor_dirty_left", 5) is False
    assert _time_left_opens("xiaomi_miio_life_low", "sensor_dirty_left", 0) is True
    assert _time_left_opens("xiaomi_miio_life_low", "sensor_dirty_left", -2) is True


def test_xiaomi_miio_parts_keep_the_24_hour_warning():
    # Parts last 150 h or more, so 24 h is an early warning to order a part.
    for key in ("main_brush_left", "side_brush_left", "filter_left"):
        assert _time_left_opens("xiaomi_miio_life_low", key, 20) is True, key
        assert _time_left_opens("xiaomi_miio_life_low", key, 30) is False, key


def test_tplink_cleaning_tasks_open_only_when_the_counter_runs_out():
    # Both cleaning cycles are 30 h (python-kasa), so 6 h is a fifth of each cycle.
    for key in ("sensor_remaining", "charging_contacts_remaining"):
        assert _time_left_opens("tplink_life_low", key, 5) is False, key
        assert _time_left_opens("tplink_life_low", key, 0) is True, key
        assert _time_left_opens("tplink_life_low", key, -2) is True, key


def test_tplink_parts_keep_the_24_hour_warning():
    # Parts last 200 h or more, so 24 h is an early warning to order a part.
    for key in ("main_brush_remaining", "side_brush_remaining", "filter_remaining"):
        assert _time_left_opens("tplink_life_low", key, 20) is True, key
        assert _time_left_opens("tplink_life_low", key, 30) is False, key
