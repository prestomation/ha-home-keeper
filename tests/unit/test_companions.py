"""Unit tests for the pure companion-discovery model (companions_catalog).

The merge logic decides which integrations show as *connected* vs *suggested* in
the panel's Settings → Companions section, from two inputs: self-registered
companions (the push path) and which integration domains have a config entry (the
pull/catalog path). Pure — no Home Assistant runtime.
"""

import json
from pathlib import Path

import hk_companions_catalog as cat
import pytest

BN = cat.CATALOG[0]
UPSTREAM = BN["upstream_domain"]  # "battery_notes"
GLUE = BN["glue_domain"]  # "home_keeper_battery_notes"


def _by_domain(rows):
    return {r["domain"]: r for r in rows}


def test_self_registered_companion_is_connected():
    registered = {
        "pawsistant": {
            "domain": "pawsistant",
            "name": "Pawsistant",
            "icon": "mdi:paw",
            "description": "Pet care schedules.",
            "config_entry_id": "entry123",
            "capabilities": ["care_schedules"],
        }
    }
    rows = cat.build_companion_list(registered, installed_domains={"pawsistant"})
    row = _by_domain(rows)["pawsistant"]
    assert row["status"] == cat.STATUS_CONNECTED
    assert row["configure_domain"] == "pawsistant"
    assert row["config_entry_id"] == "entry123"
    assert row["capabilities"] == ["care_schedules"]


def test_upstream_present_without_glue_is_suggested():
    rows = cat.build_companion_list({}, installed_domains={UPSTREAM})
    row = _by_domain(rows)[GLUE]
    assert row["status"] == cat.STATUS_SUGGESTED
    assert row["upstream_domain"] == UPSTREAM
    assert row["install_url"]  # there's somewhere to go install it


def test_no_upstream_means_no_row():
    rows = cat.build_companion_list({}, installed_domains={"light", "switch"})
    assert rows == []


def test_glue_installed_is_connected_not_suggested():
    # Glue present (config entry) but it hasn't self-registered: still connected,
    # never suggested — don't nag users to install what they already have.
    rows = cat.build_companion_list({}, installed_domains={UPSTREAM, GLUE})
    row = _by_domain(rows)[GLUE]
    assert row["status"] == cat.STATUS_CONNECTED
    assert row["configure_domain"] == GLUE


def test_registered_glue_wins_over_catalog_suggestion():
    # Once the glue self-registers, the catalog must not also emit a suggestion.
    registered = {
        GLUE: {"domain": GLUE, "name": "Battery Notes", "config_entry_id": "e1"}
    }
    rows = cat.build_companion_list(registered, installed_domains={UPSTREAM, GLUE})
    glue_rows = [r for r in rows if r["domain"] == GLUE]
    assert len(glue_rows) == 1
    assert glue_rows[0]["status"] == cat.STATUS_CONNECTED


def test_dismissed_suggestion_is_hidden():
    rows = cat.build_companion_list({}, installed_domains={UPSTREAM}, dismissed={GLUE})
    assert rows == []


def test_registered_companion_uninstalled_is_dropped():
    # A companion that self-registered and was then uninstalled (its domain no longer
    # has a config entry) must not linger as a stale "connected" row.
    registered = {
        "pawsistant": {
            "domain": "pawsistant",
            "name": "Pawsistant",
            "config_entry_id": "e1",
        }
    }
    rows = cat.build_companion_list(registered, installed_domains=set())
    assert rows == []


def test_dismiss_does_not_hide_a_connected_pairing():
    # Dismissal only silences a *suggestion*; a connected glue is always shown.
    rows = cat.build_companion_list(
        {}, installed_domains={UPSTREAM, GLUE}, dismissed={GLUE}
    )
    assert _by_domain(rows)[GLUE]["status"] == cat.STATUS_CONNECTED


def test_b19_4_a_removed_registered_glue_gives_back_the_suggestion():
    # The registry keeps a stale registration after the glue is removed. The
    # upstream must still get its suggestion row.
    registered = {GLUE: {"domain": GLUE, "name": "Battery Notes"}}
    rows = cat.build_companion_list(registered, installed_domains={UPSTREAM})
    assert [(r["domain"], r["status"]) for r in rows] == [(GLUE, cat.STATUS_SUGGESTED)]


def test_b19_4_a_removed_registered_glue_with_no_upstream_has_no_row():
    registered = {GLUE: {"domain": GLUE, "name": "Battery Notes"}}
    assert cat.build_companion_list(registered, installed_domains=set()) == []


IPP = "home_keeper_ipp"
VALETUDO = "home_keeper_valetudo"
VALETUDO_DEVICE = {("mqtt", "Valetudo")}
_STRINGS = (
    Path(__file__)
    .resolve()
    .parents[2]
    .joinpath("custom_components", "home_keeper", "backend_strings")
)


def test_an_ipp_printer_suggests_its_companion():
    (row,) = cat.build_companion_list({}, installed_domains={"ipp"})
    assert row["domain"] == IPP
    assert row["status"] == cat.STATUS_SUGGESTED
    assert row["install_url"] == "https://github.com/financelurker/ha-home-keeper-ipp"


@pytest.mark.parametrize(
    "makers",
    [None, set(), {("mqtt", "Tasmota")}, {("mqtt", None)}, {("zha", "Valetudo")}],
)
def test_mqtt_without_a_valetudo_robot_suggests_nothing(makers):
    assert (
        cat.build_companion_list({}, installed_domains={"mqtt"}, device_makers=makers)
        == []
    )


def test_a_valetudo_robot_suggests_its_companion():
    (row,) = cat.build_companion_list(
        {}, installed_domains={"mqtt"}, device_makers=VALETUDO_DEVICE
    )
    assert row["domain"] == VALETUDO
    assert row["status"] == cat.STATUS_SUGGESTED
    assert row["upstream_domain"] == "mqtt"


def test_a_valetudo_suggestion_can_be_dismissed_and_ends_with_the_install():
    def rows(**kwargs):
        kwargs = {"installed_domains": {"mqtt"}, **kwargs}
        return cat.build_companion_list({}, device_makers=VALETUDO_DEVICE, **kwargs)

    assert rows(dismissed={VALETUDO}) == []
    (row,) = rows(installed_domains={"mqtt", VALETUDO})
    assert row["status"] == cat.STATUS_CONNECTED


def test_only_mqtt_needs_a_device():
    assert cat.device_matched_domains() == {"mqtt"}


@pytest.mark.parametrize("lang", sorted(p.stem for p in _STRINGS.glob("*.json")))
def test_an_outside_companion_names_its_maker_in_each_language(lang):
    strings = json.loads((_STRINGS / f"{lang}.json").read_text(encoding="utf-8"))
    outside = [e for e in cat.CATALOG if cat.maker(e) != "prestomation"]
    assert {e["glue_domain"] for e in outside} == {IPP, VALETUDO}
    for entry in outside:
        assert "{maker}" in strings[entry["description_key"]]
        assert cat.maker(entry) in cat.as_public(entry, lang=lang)["description"]
