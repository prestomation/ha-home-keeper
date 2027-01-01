"""The catalog check must name each way in which a suggested repository breaks."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

_SPEC = importlib.util.spec_from_file_location(
    "check_companion_catalog",
    Path(__file__).resolve().parents[2] / "ci" / "check_companion_catalog.py",
)
ccc = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(ccc)

ENTRY = {"glue_domain": "hk_x", "install_url": "https://github.com/someone/hk-x"}
REPO = f"{ccc.API}/someone/hk-x"
FILES = f"{ccc.RAW}/someone/hk-x/v1.0.0"
MANIFEST = f"{FILES}/custom_components/hk_x/manifest.json"


def _pages(**changes):
    """The replies of GitHub for a good repository, with *changes* by short name."""
    pages = {
        "repo": {"full_name": "someone/hk-x", "archived": False},
        "release": {"tag_name": "v1.0.0", "assets": [{"name": "hk_x.zip"}]},
        "hacs": {"zip_release": True, "filename": "hk_x.zip"},
        "manifest": {"domain": "hk_x"},
        **changes,
    }
    urls = {
        "repo": REPO,
        "release": f"{REPO}/releases/latest",
        "hacs": f"{FILES}/hacs.json",
        "manifest": MANIFEST,
    }
    return {urls[name]: page for name, page in pages.items()}.get


def test_a_good_repository_has_no_problem():
    assert ccc.problems(ENTRY, _pages()) == []


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({"repo": None}, "gone or private"),
        ({"repo": {"full_name": "someone/hk-x", "archived": True}}, "archived"),
        ({"release": None}, "no full release"),
        ({"release": {"tag_name": "v1.0.0", "assets": []}}, "has no hk_x.zip"),
        ({"manifest": None}, "has no integration hk_x"),
        ({"manifest": {"domain": "other"}}, "has no integration hk_x"),
    ],
)
def test_each_break_is_named(changes, expected):
    (found,) = ccc.problems(ENTRY, _pages(**changes))
    assert expected in found


def test_a_new_owner_is_named():
    # GitHub redirects, so the reads work, but another person can take the old name.
    pages = _pages(repo={"full_name": "other/hk-x", "archived": False})

    def get(url):
        return pages(url.replace("other/hk-x", "someone/hk-x"))

    assert ccc.problems(ENTRY, get) == ["the repository is now other/hk-x"]


def test_a_release_without_a_zip_is_good_if_hacs_reads_the_source():
    pages = _pages(hacs=None, release={"tag_name": "v1.0.0", "assets": []})
    assert ccc.problems(ENTRY, pages) == []


def test_a_new_manufacturer_name_upstream_is_named():
    entry = {"glue_domain": "home_keeper_valetudo", "device_manufacturer": "Valetudo"}
    good = {"x": 'manufacturer: "Valetudo",'}
    url, _ = ccc.MANUFACTURER_SOURCES["home_keeper_valetudo"]
    assert (
        ccc.manufacturer_problems(entry, lambda u: good["x"] if u == url else 0) == []
    )
    for page in (None, 'manufacturer: "Hypfer",'):
        (found,) = ccc.manufacturer_problems(entry, lambda u, page=page: page)
        assert "does not set the manufacturer Valetudo" in found
    assert ccc.manufacturer_problems(ENTRY, lambda u: None) == []


def test_each_manufacturer_entry_has_a_source():
    matched = {e["glue_domain"] for e in ccc._catalog() if "device_manufacturer" in e}
    assert matched == set(ccc.MANUFACTURER_SOURCES)


def test_an_odd_reply_is_a_problem_of_that_entry_only():
    pages = _pages(release={"tag_name": "v1.0.0"})
    assert "assets" in ccc.check([ENTRY], pages)["hk_x"][0]


def test_a_failed_read_is_a_problem_and_the_next_entry_is_still_checked():
    other = {**ENTRY, "glue_domain": "hk_y"}
    good = _pages()
    calls = []

    def get(url):
        calls.append(url)
        if len(calls) == 1:
            raise OSError("no network")
        return good(url)

    result = ccc.check([ENTRY, other], get)
    assert result["hk_x"] == ["the check did not finish: OSError('no network')"]
    assert result["hk_y"] == ["release v1.0.0 has no integration hk_y"]


def test_the_shipped_catalog_loads_without_home_assistant():
    assert "home_keeper_ipp" in {entry["glue_domain"] for entry in ccc._catalog()}
