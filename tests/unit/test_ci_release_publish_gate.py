"""The release workflow publishes only from main and release/X.Y, never a dry run.

A ``notify_dry_run`` dispatch on a branch whose manifest version had no tag ran
the full release job: it tagged the branch head, published a GitHub Release and
deployed the docs. The publish decision is now one step, run here with bash, and
every publishing step and job must read it.
"""

from __future__ import annotations

import json
import os
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
import yaml

_WORKFLOW = (
    Path(__file__).resolve().parents[2] / ".github" / "workflows" / "release.yml"
)


@pytest.fixture(autouse=True)
def _no_coverage_in_child(monkeypatch: pytest.MonkeyPatch) -> None:
    """Do not measure the child processes.

    pytest-cov 6 also measures the Python that a workflow step starts. That Python runs
    in a temporary folder with no coverage settings, and its data stops the coverage run
    with ``Can't combine statement coverage data with branch data``.
    """
    for name in list(os.environ):
        if name.startswith(("COV_CORE_", "COVERAGE_PROCESS_")):
            monkeypatch.delenv(name)


def _doc() -> dict:
    return yaml.safe_load(_WORKFLOW.read_text(encoding="utf-8"))


def _steps() -> list[dict]:
    return _doc()["jobs"]["release"]["steps"]


def _step(step_id: str) -> dict:
    return next(s for s in _steps() if s.get("id") == step_id)


def _publish(
    tmp_path: Path, event: str, ref: str, dry_run: str, version: str = "1.0.0"
) -> str:
    out = tmp_path / "out"
    out.write_text("")
    env = {
        **os.environ,
        "EVENT": event,
        "REF": ref,
        "DRY_RUN": dry_run,
        "VERSION": version,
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


@pytest.mark.parametrize(
    ("event", "ref", "dry_run", "version", "expected"),
    [
        ("push", "release/0.39", "", "0.39.1", "publish=true"),
        ("push", "release/0.39", "", "0.39.12", "publish=true"),
        ("workflow_dispatch", "release/0.39", "false", "0.39.1", "publish=true"),
        ("workflow_dispatch", "release/0.39", "true", "0.39.1", "publish=false"),
        ("pull_request", "release/0.39", "", "0.39.1", "publish=false"),
        # Not a patch of this branch.
        ("push", "release/0.39", "", "0.39.0", "publish=false"),
        ("push", "release/0.39", "", "0.39.1b1", "publish=false"),
        ("push", "release/0.39", "", "0.40.1", "publish=false"),
        ("push", "release/0.3", "", "0.39.1", "publish=false"),
        # Not a patch branch.
        ("push", "release/0.39.1", "", "0.39.1", "publish=false"),
        ("push", "release/.*", "", "0.39.1", "publish=false"),
        ("push", "release/0.39/x", "", "0.39.1", "publish=false"),
    ],
)
def test_a_release_branch_publishes_only_its_own_patch(
    tmp_path, event, ref, dry_run, version, expected
) -> None:
    ref = f"refs/heads/{ref}"
    assert _publish(tmp_path, event, ref, dry_run, version) == expected


def test_a_patch_does_not_replace_the_beta_docs() -> None:
    jobs = _doc()["jobs"]
    main = "github.ref == 'refs/heads/main'"
    assert main in jobs["deploy-docs-next"]["if"]
    assert main not in jobs["deploy-docs"]["if"]


@pytest.mark.parametrize(
    "name", ["release", "test", "lint", "integration", "e2e", "hacs"]
)
def test_the_checks_run_on_a_pr_to_a_release_branch(name: str) -> None:
    text = (_WORKFLOW.parent / f"{name}.yml").read_text(encoding="utf-8")
    # YAML reads the key `on` as true.
    triggers = yaml.safe_load(text)[True]
    assert triggers["pull_request"]["branches"] == ["main", "release/**"]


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


def test_only_the_run_that_owns_the_tag_goes_on() -> None:
    jobs = _doc()["jobs"]
    assert jobs["publish"]["outputs"] == {
        "published": "${{ steps.tag.outputs.published }}"
    }
    release = _tag_job_step("Create GitHub Release")
    assert release["if"] == "steps.tag.outputs.published == 'true'"
    for name in ("deploy-docs", "deploy-docs-next", "notify-issues"):
        assert "needs.publish.outputs.published == 'true'" in jobs[name]["if"], name


def _tag_job_step(name: str) -> dict:
    steps = _doc()["jobs"]["publish"]["steps"]
    return next(s for s in steps if s.get("name") == name)


def _git(cwd: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    )
    return done.stdout.strip()


class _Remote:
    """A bare repository in a temporary folder, with clones like those of the job."""

    def __init__(self, tmp_path: Path) -> None:
        self.tmp_path = tmp_path
        self.bare = tmp_path / "remote.git"
        self.work = tmp_path / "work"
        _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(self.bare))
        _git(tmp_path, "init", "-q", "-b", "main", str(self.work))
        _git(self.work, "remote", "add", "origin", self.bare.as_uri())
        self.runs = 0

    def merge(self, version: str) -> str:
        """Push 1 more commit with *version* to main. Return its id."""
        manifest = self.work / "custom_components" / "home_keeper" / "manifest.json"
        manifest.parent.mkdir(parents=True, exist_ok=True)
        manifest.write_text(json.dumps({"version": version}))
        _git(self.work, "add", "-A")
        _git(self.work, "commit", "-q", "--allow-empty", "-m", version)
        _git(self.work, "push", "-q", "origin", "main")
        return _git(self.work, "rev-parse", "HEAD")

    def checkout(self, commit: str) -> Path:
        """A clone with only *commit*, as actions/checkout makes it."""
        self.runs += 1
        clone = self.tmp_path / f"run{self.runs}"
        _git(self.tmp_path, "init", "-q", str(clone))
        _git(clone, "remote", "add", "origin", self.bare.as_uri())
        _git(clone, "fetch", "-q", "--depth=1", "origin", commit)
        _git(clone, "checkout", "-q", "FETCH_HEAD")
        return clone

    def tag(self, name: str) -> str:
        return _git(self.bare, "rev-parse", f"refs/tags/{name}")


def _push_tag(clone: Path, version: str) -> tuple[int, str, str]:
    """Run the tag step as Actions does. The status, the outputs and the log."""
    out = clone.parent / f"{clone.name}.out"
    out.write_text("")
    done = subprocess.run(
        ["bash", "-e", "-c", _tag_job_step("Create and push tag")["run"]],
        cwd=clone,
        env={**os.environ, "VERSION": version, "GITHUB_OUTPUT": str(out)},
        capture_output=True,
        text=True,
    )
    return done.returncode, out.read_text().strip(), done.stdout + done.stderr


@pytest.mark.parametrize("order", [(0, 1, 2), (1, 0, 2), (2, 1, 0)])
def test_3_runs_of_1_version_publish_1_time(tmp_path: Path, order) -> None:
    """The 3 merges of 0.40.0b8 came in 40 seconds, and 2 runs ended red."""
    remote = _Remote(tmp_path)
    commits = [remote.merge("0.40.0b8") for _ in range(3)]
    results = {i: _push_tag(remote.checkout(commits[i]), "0.40.0b8") for i in order}
    first = order[0]
    assert remote.tag("v0.40.0b8") == commits[first]
    for i, (status, out, log) in results.items():
        assert status == 0, log
        assert out == f"published={'true' if i == first else 'false'}"
        # Each run names the released commit, and a later run names its own too.
        assert commits[first] in log and commits[i] in log


def test_runs_at_the_same_moment_publish_1_time(tmp_path: Path) -> None:
    remote = _Remote(tmp_path)
    clones = [remote.checkout(remote.merge("1.0.0")) for _ in range(6)]
    with ThreadPoolExecutor(len(clones)) as pool:
        results = list(pool.map(lambda clone: _push_tag(clone, "1.0.0"), clones))
    assert [status for status, _out, _log in results] == [0] * len(clones), results
    outs = sorted(out for _status, out, _log in results)
    assert outs == ["published=false"] * (len(clones) - 1) + ["published=true"]


def test_a_newer_version_is_released_too(tmp_path: Path) -> None:
    remote = _Remote(tmp_path)
    old, new = remote.merge("1.0.0b1"), remote.merge("1.0.0b2")
    assert _push_tag(remote.checkout(new), "1.0.0b2")[:2] == (0, "published=true")
    assert _push_tag(remote.checkout(old), "1.0.0b1")[:2] == (0, "published=true")
    assert remote.tag("v1.0.0b1") == old and remote.tag("v1.0.0b2") == new


def test_a_second_try_of_the_same_run_can_finish_the_release(tmp_path: Path) -> None:
    remote = _Remote(tmp_path)
    commit = remote.merge("1.0.0")
    for _ in range(2):
        assert _push_tag(remote.checkout(commit), "1.0.0")[:2] == (0, "published=true")


def test_a_push_that_fails_with_no_tag_is_an_error(tmp_path: Path) -> None:
    remote = _Remote(tmp_path)
    clone = remote.checkout(remote.merge("1.0.0"))
    hook = remote.bare / "hooks" / "pre-receive"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text("#!/bin/sh\nexit 1\n")
    hook.chmod(0o755)
    status, out, log = _push_tag(clone, "1.0.0")
    assert (status, out) == (1, "") and "::error::Could not push v1.0.0" in log


def test_a_remote_that_does_not_answer_is_an_error(tmp_path: Path) -> None:
    remote = _Remote(tmp_path)
    clone = remote.checkout(remote.merge("1.0.0"))
    remote.bare.rename(tmp_path / "gone.git")
    status, out, _log = _push_tag(clone, "1.0.0")
    assert (status, out) == (1, "")


def test_a_tag_on_a_commit_of_another_version_is_an_error(tmp_path: Path) -> None:
    remote = _Remote(tmp_path)
    wrong, right = remote.merge("0.9.0"), remote.merge("1.0.0")
    _git(remote.bare, "tag", "v1.0.0", wrong)
    status, out, log = _push_tag(remote.checkout(right), "1.0.0")
    assert (status, out) == (1, "") and "which has version 0.9.0" in log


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
