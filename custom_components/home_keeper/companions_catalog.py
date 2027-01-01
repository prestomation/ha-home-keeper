"""Curated catalog of integrations Home Keeper knows how to pair with.

Home Keeper has two ways to learn about a *companion* — another integration that
works with it:

1. **Self-registration (push).** A Home-Keeper-aware integration (e.g. Pawsistant,
   or the Battery Notes *glue*) announces itself at setup via the
   ``home_keeper.register_companion`` service. Home Keeper knows nothing about it
   ahead of time. See ``companions.py`` and docs/INTEGRATING.md.

2. **Catalog detection (pull).** For a handful of *popular* integrations that are
   not themselves Home-Keeper-aware, Home Keeper ships this small curated catalog so
   it can notice the upstream is installed and *suggest* the glue that connects them.
   The classic case: the user has **Battery Notes** installed but not the
   ``home_keeper_battery_notes`` glue — Home Keeper points them at it.

This file is intentionally tiny and pure (no Home Assistant imports). Each entry maps
an *upstream* integration domain the user already has to the *glue* integration that
bridges it into Home Keeper. Detection (is the upstream installed? is the glue
present?) lives in ``companions.py``; the *suggestion copy* lives here so it stays in
one curated place.
"""

from __future__ import annotations

from typing import Any, NotRequired, TypedDict

from .backend_i18n import resolve_string


class CatalogEntry(TypedDict):
    """A detectable upstream integration and the glue that bridges it to Home Keeper."""

    upstream_domain: str  # the integration the user already has (we detect this)
    glue_domain: str  # the integration that connects it to Home Keeper
    name: str  # display name shown in the suggestion (the upstream the user knows)
    icon: str  # mdi icon for the row
    # backend_strings/<lang>.json key for the one-line "what you get" description —
    # not a literal string, since this file is pure (no HA import) and the panel
    # needs the description in hass.config.language. See backend_i18n.py.
    description_key: str
    install_url: str  # where to get the glue (a GitHub repository)
    # For an upstream with no integration domain of its own, such as a robot that comes
    # through ``mqtt``: suggest the glue only if a device of the upstream integration
    # has this manufacturer.
    device_manufacturer: NotRequired[str]


# The curated set. Keep this short and high-signal — every entry is a popular
# integration whose pairing with Home Keeper we actively want users to discover.
CATALOG: list[CatalogEntry] = [
    {
        "upstream_domain": "battery_notes",
        "glue_domain": "home_keeper_battery_notes",
        "name": "Battery Notes",
        "icon": "mdi:battery-alert-variant-outline",
        "description_key": "companion.battery_notes.description",
        "install_url": "https://github.com/prestomation/ha-home-keeper-battery-notes",
    },
    # The glue below is made outside this project, so each description names its maker.
    # ``ci/check_companion_catalog.py`` checks these repositories each week.
    {
        "upstream_domain": "ipp",
        "glue_domain": "home_keeper_ipp",
        "name": "IPP",
        "icon": "mdi:printer",
        "description_key": "companion.ipp.description",
        "install_url": "https://github.com/financelurker/ha-home-keeper-ipp",
    },
    {
        "upstream_domain": "mqtt",
        "device_manufacturer": "Valetudo",
        "glue_domain": "home_keeper_valetudo",
        "name": "Valetudo",
        "icon": "mdi:robot-vacuum",
        "description_key": "companion.valetudo.description",
        "install_url": "https://github.com/financelurker/ha-home-keeper-valetudo",
    },
]


def catalog_by_glue() -> dict[str, CatalogEntry]:
    """Index the catalog by glue domain (so a registered glue can resolve its entry)."""
    return {entry["glue_domain"]: entry for entry in CATALOG}


def device_matched_domains() -> set[str]:
    """The upstream domains for which a device manufacturer decides the suggestion."""
    return {e["upstream_domain"] for e in CATALOG if "device_manufacturer" in e}


def maker(entry: CatalogEntry) -> str:
    """The GitHub owner of the glue: who makes and maintains it."""
    return entry["install_url"].split("/")[3]


def upstream_present(
    entry: CatalogEntry,
    installed_domains: set[str],
    device_makers: set[tuple[str, str]],
) -> bool:
    """Whether the user has what *entry* connects.

    *device_makers* holds (integration domain, device manufacturer) pairs.
    """
    domain = entry["upstream_domain"]
    manufacturer = entry.get("device_manufacturer")
    if manufacturer is None:
        return domain in installed_domains
    return (domain, manufacturer) in device_makers


def as_public(entry: CatalogEntry, *, lang: str = "en") -> dict[str, Any]:
    """Project a catalog entry into the public companion shape (a *suggested* row)."""
    return {
        "domain": entry["glue_domain"],
        "name": entry["name"],
        "icon": entry["icon"],
        "description": resolve_string(
            lang, entry["description_key"], maker=maker(entry)
        ),
        "install_url": entry["install_url"],
        "upstream_domain": entry["upstream_domain"],
    }


# Status values on a public companion row.
STATUS_CONNECTED = "connected"  # self-registered, or a known glue that's installed
STATUS_SUGGESTED = "suggested"  # an upstream is installed but its glue isn't


def _connected_from_registered(domain: str, desc: dict[str, Any]) -> dict[str, Any]:
    """A *connected* row from a self-registered companion descriptor."""
    return {
        "domain": domain,
        "name": desc.get("name") or domain,
        "icon": desc.get("icon") or "mdi:puzzle",
        "description": desc.get("description") or "",
        "status": STATUS_CONNECTED,
        # The panel "Configure" button deep-links to this integration's own
        # options page; ownership of the settings stays with the companion.
        "configure_domain": domain,
        "config_entry_id": desc.get("config_entry_id"),
        "docs_url": desc.get("docs_url"),
        "capabilities": list(desc.get("capabilities") or []),
        "source": "registered",
    }


def _connected_from_catalog(entry: CatalogEntry) -> dict[str, Any]:
    """A *connected* row for a catalog glue that's installed but didn't self-register.

    Older glue builds may predate the registration handshake; if the glue domain has
    a config entry we still show it as connected (with a Configure deep-link) rather
    than nagging the user to install something they already have.
    """
    return {
        "domain": entry["glue_domain"],
        "name": entry["name"],
        "icon": entry["icon"],
        "description": "",
        "status": STATUS_CONNECTED,
        "configure_domain": entry["glue_domain"],
        "config_entry_id": None,
        "docs_url": None,
        "capabilities": [],
        "source": "catalog",
    }


def _suggested_from_catalog(entry: CatalogEntry, *, lang: str = "en") -> dict[str, Any]:
    """A *suggested* row: the upstream is installed but the glue isn't."""
    row = as_public(entry, lang=lang)
    row["status"] = STATUS_SUGGESTED
    return row


def build_companion_list(
    registered: dict[str, dict[str, Any]],
    installed_domains: set[str],
    *,
    device_makers: set[tuple[str, str]] | None = None,
    dismissed: set[str] | None = None,
    lang: str = "en",
) -> list[dict[str, Any]]:
    """Merge self-registered companions and catalog detection into public rows.

    Pure: takes plain data so it's unit-testable without Home Assistant.

    - ``registered`` maps a companion domain to its descriptor (self-registration).
    - ``installed_domains`` is the set of domains that currently have a config entry.
    - ``device_makers`` are the (domain, manufacturer) pairs of the devices, for the
      catalog entries with a ``device_manufacturer``.
    - ``dismissed`` are catalog glue domains the user dismissed; their *suggested*
      rows are hidden (a connected row is always shown — dismissal only silences a
      suggestion, never hides a working pairing).
    """
    dismissed = dismissed or set()
    device_makers = device_makers or set()
    rows: list[dict[str, Any]] = []

    # Self-registered companions show as connected — but only while their
    # integration is still installed. A companion that self-registered and was then
    # uninstalled mid-run lingers in the in-memory registry; dropping it here (its
    # domain no longer has a config entry) keeps the list honest and avoids a
    # Configure deep-link to a now-removed integration.
    for domain in sorted(registered):
        if domain in installed_domains:
            rows.append(_connected_from_registered(domain, registered[domain]))

    # Catalog detection fills in the rest, skipping anything already registered and
    # still installed. A glue that registered and was then removed has no row above,
    # so its catalog entry must still give the upstream its suggestion (B19-4).
    for entry in CATALOG:
        glue = entry["glue_domain"]
        if glue in registered and glue in installed_domains:
            continue
        if glue in installed_domains:
            rows.append(_connected_from_catalog(entry))
        elif glue not in dismissed and upstream_present(
            entry, installed_domains, device_makers
        ):
            rows.append(_suggested_from_catalog(entry, lang=lang))

    return rows
