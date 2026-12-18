"""Unit tests for ``ci/check_images.py`` and ``ci/shift_fixture_dates.py``.

Each test builds a small repository in a temporary directory, so the checks run on
known input. The last test runs the real check on this repository.
"""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

_CI = Path(__file__).resolve().parents[2] / "ci"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, _CI / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # A dataclass looks its module up in sys.modules.
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


ci = _load("check_images")
shift = _load("shift_fixture_dates")


def _repo(
    tmp_path: Path, *, images: dict, page: str, capture: str, committed=()
) -> Path:
    (tmp_path / "docs" / "guide").mkdir(parents=True)
    (tmp_path / "docs" / "images").mkdir()
    (tmp_path / "tests" / "e2e").mkdir(parents=True)
    (tmp_path / "docs" / "guide" / "a.md").write_text(page)
    (tmp_path / "tests" / "e2e" / "shots.capture.ts").write_text(capture)
    for name in committed:
        (tmp_path / "docs" / "images" / name).write_bytes(b"png")
    manifest = {
        "version": 1,
        "pages": ["docs/guide/**/*.md"],
        "images_dir": "docs/images",
        "site_prefixes": ["/img/screenshots/"],
        "captures_dir": "tests/e2e",
        "images": images,
    }
    (tmp_path / "docs" / "image-manifest.json").write_text(json.dumps(manifest))
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True)
    return tmp_path


def _errors(root: Path, produced: str | None = None) -> list[str]:
    rep = ci.Report()
    ci.check(root, "docs/image-manifest.json", produced, rep)
    return rep.errors


GOOD_CAPTURE = "await docShot(page, 'a-shot', { fullPage: true });\n"
GOOD_PAGE = "![A](../images/a-shot.png)\n"
GUIDE = {"a-shot.png": {"kind": "guide", "capture": "shots"}}


def test_a_clean_repo_passes(tmp_path: Path) -> None:
    root = _repo(tmp_path, images=GUIDE, page=GOOD_PAGE, capture=GOOD_CAPTURE)
    assert _errors(root) == []


def test_a_typo_in_a_page_fails(tmp_path: Path) -> None:
    root = _repo(
        tmp_path,
        images=GUIDE,
        page="![A](../images/a-shoot.png)\n",
        capture=GOOD_CAPTURE,
    )
    errors = _errors(root)
    assert any("a-shoot.png is not in" in e for e in errors)
    assert any("guide image a-shot.png is in no page" in e for e in errors)


def test_an_html_img_outside_the_images_dir_fails(tmp_path: Path) -> None:
    page = '<img src="docs/images/a-shot.png" alt="A">\n'
    root = _repo(tmp_path, images=GUIDE, page=page, capture=GOOD_CAPTURE)
    assert any("does not resolve to docs/images/" in e for e in _errors(root))


def test_a_site_prefix_and_a_code_fence(tmp_path: Path) -> None:
    page = (
        '```\n![X](../images/nope.png)\n```\n<img src="/img/screenshots/a-shot.png">\n'
    )
    root = _repo(tmp_path, images=GUIDE, page=page, capture=GOOD_CAPTURE)
    assert _errors(root) == []


def test_a_site_path_with_a_directory_fails(tmp_path: Path) -> None:
    page = GOOD_PAGE + '<img src="/img/screenshots/../x/a-shot.png">\n'
    root = _repo(tmp_path, images=GUIDE, page=page, capture=GOOD_CAPTURE)
    assert any("does not resolve to docs/images/" in e for e in _errors(root))


def test_a_badge_is_not_a_guide_image(tmp_path: Path) -> None:
    page = GOOD_PAGE + "![b](https://img.shields.io/badge/x.svg)\n"
    root = _repo(tmp_path, images=GUIDE, page=page, capture=GOOD_CAPTURE)
    assert _errors(root) == []


def test_the_capture_must_have_the_shot(tmp_path: Path) -> None:
    root = _repo(
        tmp_path,
        images=GUIDE,
        page=GOOD_PAGE,
        capture="await docShot(page, 'other');\n",
    )
    assert any("has no docShot of that name" in e for e in _errors(root))


def test_a_missing_capture_fails(tmp_path: Path) -> None:
    images = {"a-shot.png": {"kind": "guide", "capture": "gone"}}
    root = _repo(tmp_path, images=images, page=GOOD_PAGE, capture=GOOD_CAPTURE)
    assert any("gone.capture.ts does not exist" in e for e in _errors(root))


@pytest.mark.parametrize(
    "capture",
    [
        "await page.screenshot({ path: 'x.png' });\n",
        "await el.screenshot({ path: 'x.png' });\n",
    ],
)
def test_a_raw_screenshot_fails(tmp_path: Path, capture: str) -> None:
    root = _repo(tmp_path, images=GUIDE, page=GOOD_PAGE, capture=GOOD_CAPTURE + capture)
    assert any("write each screenshot with docShot()" in e for e in _errors(root))


@pytest.mark.parametrize("arg", ["`a-${x}`", "name", "'a-' + x", "'A-Upper'"])
def test_a_name_that_is_not_a_literal_fails(tmp_path: Path, arg: str) -> None:
    capture = GOOD_CAPTURE + f"await docShot(page, {arg});\n"
    root = _repo(tmp_path, images=GUIDE, page=GOOD_PAGE, capture=capture)
    assert any("give docShot a string literal name" in e for e in _errors(root))


def test_a_ternary_gives_2_names(tmp_path: Path) -> None:
    capture = (
        "await docShot(page, phone ? 'a-mobile' : 'a-shot', await drawerFrame(page));\n"
    )
    root = _repo(tmp_path, images=GUIDE, page=GOOD_PAGE, capture=capture)
    rep = ci.Report()
    shots = ci.capture_shots(root, {"captures_dir": "tests/e2e"}, rep)
    assert rep.errors == []
    assert set(shots["shots"]) == {"a-mobile", "a-shot"}


def test_2_producers_of_a_guide_image_fail(tmp_path: Path) -> None:
    root = _repo(tmp_path, images=GUIDE, page=GOOD_PAGE, capture=GOOD_CAPTURE)
    (root / "tests" / "e2e" / "more.capture.ts").write_text(GOOD_CAPTURE)
    assert any("more than 1 capture makes it" in e for e in _errors(root))


def test_a_committed_image_must_be_in_the_manifest(tmp_path: Path) -> None:
    root = _repo(
        tmp_path,
        images=GUIDE,
        page=GOOD_PAGE,
        capture=GOOD_CAPTURE,
        committed=["stray.png"],
    )
    assert any("committed image stray.png is not in" in e for e in _errors(root))


def test_a_committed_guide_image_fails_unless_allowed(tmp_path: Path) -> None:
    root = _repo(
        tmp_path,
        images=GUIDE,
        page=GOOD_PAGE,
        capture=GOOD_CAPTURE,
        committed=["a-shot.png"],
    )
    assert any("the docs build makes it, so delete it" in e for e in _errors(root))
    manifest = json.loads((root / "docs/image-manifest.json").read_text())
    manifest["commit_guide_images"] = True
    (root / "docs/image-manifest.json").write_text(json.dumps(manifest))
    assert _errors(root) == []


def test_evidence_must_be_committed_and_not_shown(tmp_path: Path) -> None:
    images = dict(GUIDE, **{"ev.png": {"kind": "evidence"}})
    page = GOOD_PAGE + "![E](../images/ev.png)\n"
    root = _repo(tmp_path, images=images, page=page, capture=GOOD_CAPTURE)
    errors = _errors(root)
    assert any("ev.png is PR evidence" in e for e in errors)
    assert any("ev.png (evidence) is not committed" in e for e in errors)


def test_produced_checks_the_output(tmp_path: Path) -> None:
    root = _repo(tmp_path, images=GUIDE, page=GOOD_PAGE, capture=GOOD_CAPTURE)
    out = tmp_path / "out"
    out.mkdir()
    assert any(
        "did not make a-shot.png (capture shots)" in e for e in _errors(root, str(out))
    )
    (out / "a-shot.png").write_bytes(b"png")
    assert _errors(root, str(out)) == []


def test_list_captures_and_shards(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    images = {f"{c}.png": {"kind": "guide", "capture": c} for c in "abcde"}
    root = _repo(tmp_path, images=images, page="", capture="")
    for c in "abcde":
        shots = "".join(
            f"docShot(page, '{c}-{k}');\n" for k in range(1 + 3 * (c == "a"))
        )
        (root / "tests" / "e2e" / f"{c}.capture.ts").write_text(shots)
    # a weighs 4 and the others 1: a fills shard 1, and b to e go to shard 2.
    assert ci.main(["--root", str(root), "--list-captures", "--shard", "1/2"]) == 0
    assert capsys.readouterr().out.split() == ["a"]
    assert ci.main(["--root", str(root), "--list-captures", "--shard", "2/2"]) == 0
    assert capsys.readouterr().out.split() == ["b", "c", "d", "e"]
    assert ci.main(["--root", str(root), "--list-captures", "--shard", "3/2"]) == 1


def test_shift_moves_dates_and_keeps_offsets() -> None:
    text = json.dumps(
        {
            "a": "2026-11-28T20:36:48.522760-05:00",
            "b": "2026-06-14",
            "c": "not 2026-06-14",
            "d": "2026-02-30",
        }
    )
    new, count = shift.shift_text(text, 3)
    data = json.loads(new)
    assert data == {
        "a": "2026-12-01T20:36:48.522760-05:00",
        "b": "2026-06-17",
        "c": "not 2026-06-14",
        "d": "2026-02-30",
    }
    assert count == 2


def test_shift_main_reads_the_manifest(tmp_path: Path) -> None:
    store = tmp_path / "store.json"
    store.write_text(json.dumps({"due": "2026-11-30T09:00:00+00:00"}))
    manifest = tmp_path / "m.json"
    manifest.write_text(
        json.dumps({"fixture": {"epoch": "2026-11-30", "files": [str(store)]}})
    )
    assert shift.main(["--manifest", str(manifest), "--today", "2026-12-10"]) == 0
    assert json.loads(store.read_text()) == {"due": "2026-12-10T09:00:00+00:00"}


def test_this_repository_passes() -> None:
    root = Path(__file__).resolve().parents[2]
    rep = ci.Report()
    ci.check(root, "docs/image-manifest.json", None, rep)
    assert rep.errors == []


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
    )


def test_a_copy_under_an_ignored_folder_lists_its_files(tmp_path: Path) -> None:
    """The mutation gate runs the tests in ``mutants/``, which git ignores.

    There ``git ls-files`` lists nothing, so the check reads the files on disk. At the
    top of the checkout, git decides: a file that is not committed is not listed.
    """
    _git(tmp_path, "init", "-q")
    (tmp_path / ".gitignore").write_text("mutants/\n")
    images = tmp_path / "docs" / "images"
    images.mkdir(parents=True)
    (images / "a.png").write_bytes(b"png")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-q", "-m", "seed")
    (images / "loose.png").write_bytes(b"png")
    copy = tmp_path / "mutants" / "docs" / "images"
    copy.mkdir(parents=True)
    (copy / "a.png").write_bytes(b"png")

    assert ci.committed_images(tmp_path, "docs/images") == ["a.png"]
    assert ci.committed_images(tmp_path / "mutants", "docs/images") == ["a.png"]
