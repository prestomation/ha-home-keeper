"""The preview build of a PR shows its own version in the manifest and in the panel.

No check of a PR reads the zip, so these tests run the 2 version steps of the workflow
on a copy of the real files.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
COMPONENT = Path("custom_components/home_keeper")
MANIFEST = COMPONENT / "manifest.json"
CONST = COMPONENT / "const.py"
STAMP = "Stamp the preview version"


def _build_job() -> dict:
    path = ROOT / ".github" / "workflows" / "preview-release.yml"
    return yaml.safe_load(path.read_text(encoding="utf-8"))["jobs"]["build"]


def _step(name: str) -> dict:
    steps = _build_job()["steps"]
    return next(s for s in steps if s.get("name", "").startswith(name))


def _copy(tmp_path: Path) -> None:
    (tmp_path / COMPONENT).mkdir(parents=True)
    for path in (MANIFEST, CONST):
        shutil.copy(ROOT / path, tmp_path / path)


def _run(tmp_path: Path, step: dict, **env: str) -> int:
    return subprocess.run(
        ["bash", "-e", "-c", step["run"]],
        cwd=tmp_path,
        env={**os.environ, "GITHUB_OUTPUT": str(tmp_path / "output"), **env},
        capture_output=True,
    ).returncode


def test_the_manifest_and_the_panel_get_the_same_preview_version(
    tmp_path: Path,
) -> None:
    _copy(tmp_path)
    assert _run(tmp_path, _step("Compute preview version"), PR="7") == 0
    output = dict(
        line.split("=", 1) for line in (tmp_path / "output").read_text().splitlines()
    )
    version = output["version"]
    assert version.endswith(".dev7")
    assert _run(tmp_path, _step(STAMP), VERSION=version) == 0

    before = json.loads((ROOT / MANIFEST).read_text(encoding="utf-8"))
    after = json.loads((tmp_path / MANIFEST).read_text(encoding="utf-8"))
    assert after == {**before, "version": version}

    old = (ROOT / CONST).read_text(encoding="utf-8").splitlines()
    new = (tmp_path / CONST).read_text(encoding="utf-8").splitlines()
    assert len(old) == len(new)
    changed = [line for was, line in zip(old, new, strict=True) if was != line]
    assert changed == [f'PANEL_VERSION = "{version}"']


def test_a_const_file_without_the_version_stops_the_build(tmp_path: Path) -> None:
    _copy(tmp_path)
    (tmp_path / CONST).write_text('DOMAIN = "home_keeper"\n')
    assert _run(tmp_path, _step(STAMP), VERSION="1.2.3.dev7") != 0


def test_the_stamp_is_before_the_panel_build_and_is_never_committed() -> None:
    job = _build_job()
    runs = [s.get("run", "") for s in job["steps"]]
    stamp = runs.index(_step(STAMP)["run"])
    assert stamp < runs.index("bash ci/build-panel.sh")
    assert runs.index("bash ci/build-panel.sh") < runs.index("bash ci/build-zip.sh")
    # The job that changes the files cannot push, and it runs no git command.
    assert job["permissions"] == {"contents": "read"}
    assert not any("git " in run for run in runs)
