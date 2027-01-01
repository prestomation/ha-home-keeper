#!/usr/bin/env python3
"""Check the repositories that the companion catalog sends users to.

Settings -> Companions has an Install button for each entry of
``companions_catalog.CATALOG``. Other people own some of these repositories, and no
other test sees when one of them is gone, moved or cannot be installed any more. For
each entry this script reads GitHub and reports:

* a repository that is gone, archived, or has a new name or owner,
* a repository with no full release, because HACS then installs nothing,
* a release that lacks the ZIP which its ``hacs.json`` names,
* a release whose ``manifest.json`` has a different domain than the catalog, and
* an upstream whose source no longer has the ``device_manufacturer`` of the entry,
  because the suggestion then never shows.

It does not run the code of a companion, so it cannot see that a companion fails at run
time. ``companion-catalog.yml`` runs it each week, and on a PR that changes the catalog.

    python3 ci/check_companion_catalog.py

Standard library only. ``GH_TOKEN`` is optional and raises the rate limit of GitHub.
Exit status: 0 when each entry is good, 1 otherwise.
"""

from __future__ import annotations

import json
import os
import sys
import types
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
API = "https://api.github.com/repos"
RAW = "https://raw.githubusercontent.com"
TIMEOUT = 30

#: Where the upstream of an entry with a ``device_manufacturer`` sets that name, and the
#: text which must be there. ``{name}`` becomes the manufacturer.
MANUFACTURER_SOURCES = {
    "home_keeper_valetudo": (
        f"{RAW}/Hypfer/Valetudo/master/backend/lib/mqtt/homeassistant/HassController.js",
        'manufacturer: "{name}"',
    ),
}

#: Returns the JSON at a URL, or its text for a ``.js`` file, or None for a 404. Any
#: other error raises.
Fetch = Callable[[str], Any]


def fetch(url: str) -> Any:
    """Read *url*. ``urllib`` follows the redirect of a renamed repository."""
    headers = {"User-Agent": "home-keeper-companion-check"}
    token = os.environ.get("GH_TOKEN")
    if token and url.startswith(f"{API}/"):
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            text = response.read().decode("utf-8")
            return text if url.endswith(".js") else json.loads(text)
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return None
        raise


def problems(entry: dict[str, Any], get: Fetch) -> list[str]:
    """What is wrong with the repository of *entry*. An empty list is good."""
    slug = entry["install_url"].removeprefix("https://github.com/")
    repo = get(f"{API}/{slug}")
    if repo is None:
        return ["the repository is gone or private"]
    found = []
    if repo["full_name"].lower() != slug.lower():
        found.append(f"the repository is now {repo['full_name']}")
    if repo["archived"]:
        found.append("the repository is archived")
    release = get(f"{API}/{slug}/releases/latest")
    if release is None:
        return [*found, "there is no full release, so HACS cannot install it"]
    files = f"{RAW}/{repo['full_name']}/{release['tag_name']}"
    hacs = get(f"{files}/hacs.json") or {}
    assets = {asset["name"] for asset in release["assets"]}
    if hacs.get("zip_release") and hacs.get("filename") not in assets:
        found.append(f"release {release['tag_name']} has no {hacs.get('filename')}")
    domain = entry["glue_domain"]
    manifest = get(f"{files}/custom_components/{domain}/manifest.json")
    if manifest is None or manifest.get("domain") != domain:
        found.append(f"release {release['tag_name']} has no integration {domain}")
    return found


def manufacturer_problems(entry: dict[str, Any], get: Fetch) -> list[str]:
    """Whether the upstream still gives its devices the manufacturer of *entry*."""
    name = entry.get("device_manufacturer")
    if name is None:
        return []
    url, text = MANUFACTURER_SOURCES[entry["glue_domain"]]
    if text.replace("{name}", name) in (get(url) or ""):
        return []
    return [f"{url} does not set the manufacturer {name}"]


def check(catalog: list[dict[str, Any]], get: Fetch) -> dict[str, list[str]]:
    """The problems of each entry, by glue domain. A failed read is a problem too."""
    result = {}
    for entry in catalog:
        try:
            result[entry["glue_domain"]] = [
                *problems(entry, get),
                *manufacturer_problems(entry, get),
            ]
        except (OSError, ValueError, KeyError) as error:
            result[entry["glue_domain"]] = [f"cannot read GitHub: {error!r}"]
    return result


def _catalog() -> list[dict[str, Any]]:
    """The shipped catalog. Its module imports no Home Assistant code."""
    sys.path.insert(0, str(ROOT / "custom_components"))
    # A plain package, so the import does not run ``home_keeper/__init__.py``.
    package = types.ModuleType("home_keeper")
    package.__path__ = [str(ROOT / "custom_components" / "home_keeper")]
    sys.modules["home_keeper"] = package
    from home_keeper.companions_catalog import CATALOG

    return [dict(entry) for entry in CATALOG]


def main() -> int:
    result = check(_catalog(), fetch)
    lines = [
        f"- {domain}: {'; '.join(found) or 'good'}" for domain, found in result.items()
    ]
    print("\n".join(lines))
    if path := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(path, "a", encoding="utf-8") as out:
            out.write("### Companion catalog\n\n" + "\n".join(lines) + "\n")
    return int(any(result.values()))


if __name__ == "__main__":
    raise SystemExit(main())
