"""The docs workflows build the site from the captures, never from committed images.

These tests read the workflow files. They check the order of the jobs and the
tokens, which no PR run shows: `docs-deploy.yml` runs only on a stable release.
"""

from __future__ import annotations

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github" / "workflows"


def _load(name: str) -> dict:
    return yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))


def _uses(job: dict) -> list[str]:
    return [step.get("uses", "") for step in job["steps"]]


def test_deploy_runs_the_captures_before_the_build() -> None:
    wf = _load("docs-deploy.yml")
    jobs = wf["jobs"]
    assert wf["permissions"] == {"contents": "read"}
    assert "./.github/actions/docs-shots" in _uses(jobs["shots"])
    assert jobs["shots"]["permissions"] == {"contents": "read"}
    assert jobs["shots"]["strategy"]["matrix"]["shard"] == [1, 2, 3]
    # A failed capture skips the deploy, so gh-pages keeps the last good site.
    assert jobs["build-deploy"]["needs"] == "shots"
    assert "if" not in jobs["build-deploy"]
    assert jobs["build-deploy"]["permissions"] == {
        "actions": "write",  # Starts pages-publish.yml.
        "contents": "write",
    }


def test_deploy_checks_the_images_and_builds_from_them() -> None:
    steps = _load("docs-deploy.yml")["jobs"]["build-deploy"]["steps"]
    names = [s.get("name", "") for s in steps]
    check = names.index("Check that each guide image is there")
    assert "--produced" in steps[check]["run"]
    assert "DOCS_SHOT_DIR=" in steps[check]["run"]
    build = names.index("Build")
    assert check < build
    # Both targets (live and next) deploy only after the build.
    deploys = [i for i, n in enumerate(names) if n.startswith("Deploy ")]
    assert len(deploys) == 2 and min(deploys) > build


def test_shots_build_from_the_same_ref_as_the_site() -> None:
    jobs = _load("docs-deploy.yml")["jobs"]
    refs = {
        name: next(
            s for s in job["steps"] if s.get("uses", "").startswith("actions/checkout")
        )["with"]["ref"]
        for name, job in jobs.items()
    }
    assert set(refs.values()) == {"${{ inputs.ref || github.ref }}"}


def test_preview_captures_only_for_a_change_that_can_change_an_image() -> None:
    jobs = _load("docs-preview.yml")["jobs"]
    assert jobs["shots"]["needs"] == "scope"
    assert jobs["shots"]["if"] == "needs.scope.outputs.capture == 'true'"
    assert jobs["preview"]["needs"] == ["scope", "shots"]
    assert "needs.shots.result == 'skipped'" in jobs["preview"]["if"]
    run = next(s for s in jobs["scope"]["steps"] if s.get("id") == "scope")["run"]
    for path in ("frontend/src/", "docs/guide/", "image-manifest", "tests/e2e/"):
        assert path in run
    for job in ("scope", "shots", "preview"):
        assert jobs[job]["permissions"] == {"contents": "read"}


def test_the_action_resets_home_assistant_for_each_capture() -> None:
    action = yaml.safe_load(
        (ROOT / ".github" / "actions" / "docs-shots" / "action.yml").read_text()
    )
    runs = " ".join(s.get("run", "") for s in action["runs"]["steps"])
    assert "ci/capture-docs.sh" in runs
    capture = (ROOT / "ci" / "capture-docs.sh").read_text()
    assert "bash ci/reset-e2e-ha.sh" in capture
