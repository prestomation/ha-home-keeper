"""The release workflow publishes only from main, and never on a dry run (X06-2).

A ``notify_dry_run`` dispatch on a branch whose manifest version had no tag ran
the full release job: it tagged the branch head, published a GitHub Release and
deployed the docs. The publish decision is now one step, run here with bash, and
every publishing step and job must read it.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest
import yaml

_WORKFLOW = (
    Path(__file__).resolve().parents[2] / ".github" / "workflows" / "release.yml"
)


def _doc() -> dict:
    return yaml.safe_load(_WORKFLOW.read_text(encoding="utf-8"))


def _steps() -> list[dict]:
    return _doc()["jobs"]["release"]["steps"]


def _step(step_id: str) -> dict:
    return next(s for s in _steps() if s.get("id") == step_id)


def _publish(tmp_path: Path, event: str, ref: str, dry_run: str) -> str:
    out = tmp_path / "out"
    out.write_text("")
    env = {
        **os.environ,
        "EVENT": event,
        "REF": ref,
        "DRY_RUN": dry_run,
        "GITHUB_OUTPUT": str(out),
    }
    subprocess.run(
        ["bash", "-c", _step("publish")["run"]],
        env=env,
        check=True,
        capture_output=True,
    )
    return out.read_text().strip()


@pytest.mark.parametrize(
    ("event", "ref", "dry_run", "expected"),
    [
        ("push", "refs/heads/main", "", "publish=true"),
        ("workflow_dispatch", "refs/heads/main", "false", "publish=true"),
        ("workflow_dispatch", "refs/heads/main", "true", "publish=false"),
        ("workflow_dispatch", "refs/heads/release-0.27.0", "true", "publish=false"),
        ("workflow_dispatch", "refs/heads/release-0.27.0", "false", "publish=false"),
        ("pull_request", "refs/pull/1/merge", "", "publish=false"),
        ("push", "refs/heads/feature", "", "publish=false"),
    ],
)
def test_x06_2_publish_decision(tmp_path, event, ref, dry_run, expected) -> None:
    assert _publish(tmp_path, event, ref, dry_run) == expected


def test_x06_2_publish_job_reads_the_decision() -> None:
    jobs = _doc()["jobs"]
    cond = jobs["publish"]["if"]
    assert "needs.release.outputs.publish == 'true'" in cond
    assert "needs.release.outputs.release == 'true'" in cond
    assert "github.event_name != 'pull_request'" not in cond
    names = {s.get("name") for s in jobs["publish"]["steps"]}
    assert {"Create and push tag", "Create GitHub Release"} <= names
    upload = next(s for s in _steps() if s.get("name") == "Upload the release files")
    assert "steps.publish.outputs.publish == 'true'" in upload["if"]


def test_x06_2_jobs_read_the_decision() -> None:
    jobs = _doc()["jobs"]
    assert (
        jobs["release"]["outputs"]["publish"] == "${{ steps.publish.outputs.publish }}"
    )
    assert "publish" in jobs["deploy-docs"]["needs"]
    assert "needs.publish.result == 'success'" in jobs["deploy-docs"]["if"]
    assert "publish" in jobs["deploy-docs-next"]["needs"]
    assert "needs.publish.result == 'success'" in jobs["deploy-docs-next"]["if"]
    assert "publish" in jobs["notify-issues"]["needs"]
    assert "needs.publish.result == 'success'" in jobs["notify-issues"]["if"]


def test_only_the_publish_jobs_can_write_contents() -> None:
    doc = _doc()
    assert doc["permissions"] == {"contents": "read"}
    jobs = doc["jobs"]
    # The build job runs on pull_request too, so it must stay read-only.
    assert jobs["release"]["permissions"] == {"contents": "read"}
    writers = {
        name
        for name, job in jobs.items()
        if job.get("permissions", {}).get("contents") == "write"
    }
    assert writers == {"publish", "deploy-docs", "deploy-docs-next"}
    # The publish job runs no build step: it attaches what the build job uploaded.
    for step in jobs["publish"]["steps"]:
        assert "npm" not in step.get("run", ""), step
        assert "bash ci/" not in step.get("run", ""), step


def _notify_step(name: str) -> dict:
    job = _doc()["jobs"]["notify-issues"]
    return next(s for s in job["steps"] if s.get("name") == name)


def test_the_comments_come_from_the_script() -> None:
    # render_comment() in ci/release-issues.py builds each body, so the unit tests
    # pin the text that ships. The script step only posts it.
    collect = _notify_step("Collect the issues this release fixes")["run"]
    assert "--comments" in collect
    assert '--prerelease "$PRERELEASE"' in collect
    assert 'SITE="https://${OWNER,,}.github.io/${REPO}/"' in collect
    assert 'DOCS_BASE="${SITE}next/"' in collect
    # The bodies go through a file, so no output size limit applies.
    assert "> /tmp/comments.json" in collect
    assert "issues=" not in collect
    script = _notify_step("Comment and close")["with"]["script"]
    assert "body: entry.body" in script
    assert "Fixed in Home Keeper" not in script
    # A dry run shows each full body and posts nothing.
    dry = script[script.index("if (dryRun)") : script.index("createComment")]
    assert "core.info(entry.body)" in dry
    assert "continue;" in dry


def test_only_the_bot_marker_counts() -> None:
    script = _notify_step("Comment and close")["with"]["script"]
    assert "comment.user.login === 'github-actions[bot]'" in script


def _target(tmp_path: Path, **env: str) -> tuple[int, str]:
    """Run the notify-issues "Resolve the version" step with bash."""
    job = _doc()["jobs"]["notify-issues"]
    step = next(s for s in job["steps"] if s.get("id") == "target")
    out = tmp_path / "out"
    out.write_text("")
    result = subprocess.run(
        ["bash", "-c", step["run"]],
        env={**os.environ, "GITHUB_OUTPUT": str(out), **env},
        capture_output=True,
        cwd=tmp_path,
    )
    return result.returncode, out.read_text()


def test_a_release_notifies_with_the_release_jobs_own_prerelease(tmp_path) -> None:
    # One source of truth: the release job published the GitHub release with this
    # flag, so the issue notices follow it, even if a second regex would disagree.
    for version, prerelease in (("0.2.0", "true"), ("0.2.0b1", "false")):
        status, out = _target(
            tmp_path,
            DISPATCH_VERSION="",
            RELEASE_VERSION=version,
            RELEASE_PRERELEASE=prerelease,
        )
        assert status == 0
        assert f"prerelease={prerelease}" in out.split()


def test_a_release_with_matching_flag_and_version_keeps_the_flag(tmp_path) -> None:
    for version, prerelease in (("0.2.0", "false"), ("0.2.0b1", "true")):
        status, out = _target(
            tmp_path,
            DISPATCH_VERSION="",
            RELEASE_VERSION=version,
            RELEASE_PRERELEASE=prerelease,
        )
        assert status == 0
        assert f"prerelease={prerelease}" in out.split()


def test_a_release_without_a_prerelease_flag_notifies_nobody(tmp_path) -> None:
    status, out = _target(
        tmp_path, DISPATCH_VERSION="", RELEASE_VERSION="0.2.0", RELEASE_PRERELEASE=""
    )
    assert status == 1
    assert "prerelease=" not in out


def test_a_dry_run_derives_prerelease_from_its_own_version(tmp_path) -> None:
    status, out = _target(
        tmp_path,
        DISPATCH_VERSION="0.1.0b2",
        RELEASE_VERSION="0.3.0",
        RELEASE_PRERELEASE="false",
    )
    assert status == 0
    assert {"version=0.1.0b2", "prerelease=true"} <= set(out.split())


def test_an_empty_version_notifies_nobody(tmp_path) -> None:
    status, out = _target(
        tmp_path, DISPATCH_VERSION="", RELEASE_VERSION="", RELEASE_PRERELEASE=""
    )
    assert status == 1
    assert out == ""
