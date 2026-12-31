"""The docs deploy keeps the live site, the next/ build and the PR previews apart.

The live site of the last stable is the root of the gh-pages branch. The build of
the last release, beta or stable, is under next/, and a beta issue comment links
it. A deploy of 1 target must never delete the files of another.
"""

from __future__ import annotations

import shlex
from pathlib import Path

import yaml

_WORKFLOWS = Path(__file__).resolve().parents[2] / ".github" / "workflows"


def _load(name: str) -> dict:
    return yaml.safe_load((_WORKFLOWS / name).read_text(encoding="utf-8"))


def _steps() -> dict[str, dict]:
    job = _load("docs-deploy.yml")["jobs"]["build-deploy"]
    return {step.get("name"): step for step in job["steps"]}


def _publish_args(step: dict) -> list[str]:
    args = shlex.split(step["run"].replace("\\\n", " "))
    assert args[:2] == ["bash", "_publish/ci/publish-gh-pages.sh"]
    return args[2:]


def test_the_target_input_defaults_to_live() -> None:
    # PyYAML reads the `on:` key as True.
    triggers = _load("docs-deploy.yml")[True]
    assert triggers["workflow_call"]["inputs"]["target"]["default"] == "live"
    dispatch = triggers["workflow_dispatch"]["inputs"]["target"]
    assert dispatch["options"] == ["live", "next"]
    job = _load("docs-deploy.yml")["jobs"]["build-deploy"]
    assert job["env"]["TARGET"] == "${{ inputs.target || 'live' }}"


def test_the_live_deploy_keeps_next_and_the_previews() -> None:
    live = _steps()["Deploy the live site to gh-pages"]
    assert live["if"] == "env.TARGET == 'live'"
    args = _publish_args(live)
    assert "--root" in args
    assert "--target" not in args
    kept = {args[i + 1] for i, arg in enumerate(args) if arg == "--keep"}
    assert kept == {"pr-preview", "pr-preview-media", "next"}
    assert args[args.index("--folder") + 1] == "website/build"


def test_the_next_deploy_cleans_only_next() -> None:
    nxt = _steps()["Deploy the next build to gh-pages"]
    assert nxt["if"] == "env.TARGET == 'next'"
    args = _publish_args(nxt)
    assert "--root" not in args
    assert args[args.index("--target") + 1] == "next"
    assert args[args.index("--folder") + 1] == "website/build"


def test_the_script_comes_from_the_commit_of_the_workflow() -> None:
    # The build can be of an old release tag, which has no script.
    steps = _load("docs-deploy.yml")["jobs"]["build-deploy"]["steps"]
    checkouts = [
        s["with"] for s in steps if s.get("uses", "").startswith("actions/checkout@")
    ]
    build, script = checkouts
    assert "path" not in build
    assert (script["path"], script["ref"]) == ("_publish", "${{ github.sha }}")
    # The npm packages of the build do not get the write token.
    assert build["persist-credentials"] is script["persist-credentials"] is False


def test_the_next_build_has_its_own_base_url() -> None:
    env = _steps()["Build"]["env"]
    assert env["DOCS_BASE_URL"] == (
        "/${{ github.event.repository.name }}/"
        "${{ env.TARGET == 'next' && 'next/' || '' }}"
    )
    assert env["DOCS_CHANNEL"] == "${{ env.TARGET }}"
    config = (_WORKFLOWS.parents[1] / "website" / "docusaurus.config.ts").read_text()
    assert "const isNext = process.env.DOCS_CHANNEL === 'next';" in config
    assert "noIndex: isNext," in config


def test_a_bad_target_stops_the_job() -> None:
    check = _steps()["Check the target"]["run"]
    assert "live|next)" in check
    assert "exit 1" in check


def test_each_target_has_its_own_queue() -> None:
    concurrency = _load("docs-deploy.yml")["concurrency"]
    assert concurrency == {
        "group": "docs-deploy-${{ inputs.target || 'live' }}",
        "cancel-in-progress": False,
    }


def test_every_release_deploys_next_after_live() -> None:
    jobs = _load("release.yml")["jobs"]
    live, nxt = jobs["deploy-docs"], jobs["deploy-docs-next"]
    assert live["with"] == {"ref": "v${{ needs.release.outputs.version }}"}
    assert "needs.release.outputs.prerelease == 'false'" in live["if"]
    assert nxt["with"] == {
        "ref": "v${{ needs.release.outputs.version }}",
        "target": "next",
    }
    # Every published release, beta or stable. It waits for the live deploy, which
    # a beta skips, so `!cancelled()` keeps it alive then.
    assert "deploy-docs" in nxt["needs"]
    assert "prerelease" not in nxt["if"]
    assert "!cancelled()" in nxt["if"]
    assert "needs.publish.result == 'success'" in nxt["if"]
