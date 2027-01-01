"""The gh-pages branch goes online, also when many PRs push to it.

No PR run publishes the site, so these tests read the workflow files and run their shell
steps with a fake ``gh`` and a fake ``curl``.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest
import yaml

WORKFLOWS = Path(__file__).resolve().parents[2] / ".github" / "workflows"
START = "gh workflow run pages-publish.yml"


def _load(name: str) -> dict:
    return yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))


def _jobs() -> dict:
    return _load("pages-publish.yml")["jobs"]


def _step(steps: list[dict], name: str) -> dict:
    return next(s for s in steps if s.get("name") == name)


def _run(
    tmp_path: Path, step: dict, tools: dict[str, str], **env: str
) -> tuple[int, str, str]:
    """Run a step as GitHub does: no pipefail. *tools* are fake commands."""
    tools_dir = tmp_path / "bin"
    tools_dir.mkdir(exist_ok=True)
    for name, body in tools.items():
        (tools_dir / name).write_text(f"#!/bin/bash\n{body}\n")
        (tools_dir / name).chmod(0o755)
    output = tmp_path / "output"
    output.write_text("")
    done = subprocess.run(
        ["bash", "-e", "-c", step["run"]],
        cwd=tmp_path,
        env={
            **os.environ,
            "PATH": f"{tools_dir}:{os.environ['PATH']}",
            "GITHUB_REPOSITORY": "o/r",
            "GITHUB_RUN_ID": "1",
            "GITHUB_OUTPUT": str(output),
            **env,
        },
        capture_output=True,
        text=True,
    )
    return done.returncode, done.stdout, output.read_text()


def test_a_running_publish_is_never_cancelled() -> None:
    concurrency = _load("pages-publish.yml")["concurrency"]
    assert concurrency["cancel-in-progress"] is False
    # A rehearsal of a PR does not wait for a publish, or replace one that waits.
    assert concurrency["group"] == (
        "pages-publish-${{ github.event.pull_request.number || 'gh-pages' }}"
    )


@pytest.mark.parametrize(
    ("source", "output"), [("legacy", ""), ("workflow", "ready=true\n")]
)
def test_the_setting_decides_if_a_run_publishes(
    tmp_path: Path, source: str, output: str
) -> None:
    step = _step(_jobs()["collect"]["steps"], "Read the Pages setting")
    code, out, written = _run(tmp_path, step, {"gh": f"echo {source}"})
    # A run before the setting changes is green, with a notice.
    assert (code, written) == (0, output)
    assert ("::notice::" in out) == (source == "legacy")


def test_a_failed_read_of_the_setting_is_red(tmp_path: Path) -> None:
    step = _step(_jobs()["collect"]["steps"], "Read the Pages setting")
    code, _, written = _run(tmp_path, step, {"gh": "exit 1"})
    assert code != 0
    assert written == ""


def test_only_a_dispatch_with_the_setting_publishes() -> None:
    jobs = _jobs()
    upload = _step(jobs["collect"]["steps"], "Upload the site")
    for condition in (upload["if"], jobs["deploy"]["if"]):
        assert "outputs.ready == 'true'" in condition
        assert "github.event_name == 'workflow_dispatch'" in condition
    assert "default_branch" in jobs["deploy"]["if"]
    # The job that a PR runs has no write scope, and the other one has no checkout.
    assert set(jobs["collect"]["permissions"].values()) == {"read"}
    assert jobs["deploy"]["permissions"] == {"pages": "write", "id-token": "write"}
    assert [s["uses"] for s in jobs["deploy"]["steps"]] == ["actions/deploy-pages@v5"]


def test_the_folders_of_closed_prs_are_not_published(tmp_path: Path) -> None:
    step = _step(_jobs()["collect"]["steps"], "List the folders to publish")
    code, _, written = _run(tmp_path, step, {"gh": "printf '1\\n30\\n'"})
    assert code == 0
    lines = written.splitlines()
    assert (lines[0], lines[-1]) == ("patterns<<END", "END")

    site = tmp_path / "site"
    kept = [
        "index.html",
        "img/a.png",
        "next/index.html",
        "pr-preview/pr-1/docs/a.html",
        "pr-preview-media/pr-30/walkthrough.gif",
    ]
    left_out = ["pr-preview/pr-12/a.html", "pr-preview-media/pr-3/walkthrough.gif"]
    for name in kept + left_out:
        (site / name).parent.mkdir(parents=True, exist_ok=True)
        (site / name).write_text("x")

    def git(*args: str, text: str | None = None) -> None:
        subprocess.run(
            ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
            cwd=site,
            env={**os.environ, "GIT_CONFIG_GLOBAL": os.devnull},
            input=text,
            text=True,
            check=True,
            capture_output=True,
        )

    git("init")
    git("add", ".")
    git("commit", "-m", "site")
    # The same command as actions/checkout with sparse-checkout-cone-mode: false.
    git("sparse-checkout", "set", "--no-cone", "--stdin", text="\n".join(lines[1:-1]))
    found = {
        str(p.relative_to(site))
        for p in site.rglob("*")
        if p.is_file() and ".git" not in p.parts
    }
    assert found == set(kept)


def test_a_failed_list_of_prs_publishes_nothing(tmp_path: Path) -> None:
    # An empty list would take each preview offline.
    step = _step(_jobs()["collect"]["steps"], "List the folders to publish")
    code, _, written = _run(tmp_path, step, {"gh": "exit 1"})
    assert code != 0
    assert written == ""


@pytest.mark.parametrize("missing", ["", "index.html", "next/index.html"])
def test_a_site_with_a_missing_part_is_not_published(
    tmp_path: Path, missing: str
) -> None:
    site = tmp_path / "_site"
    (site / "next").mkdir(parents=True)
    for page in ("index.html", "next/index.html"):
        if page != missing:
            (site / page).write_text("x")
    (site / "link").symlink_to("/etc/hostname")
    step = _step(_jobs()["collect"]["steps"], "Check the site")
    code, _, _ = _run(tmp_path, step, {})
    assert (code == 0) == (missing == "")
    # The upload follows links, so a link must not stay.
    assert not (site / "link").is_symlink()


@pytest.mark.parametrize(
    ("workflow", "job"),
    [
        ("docs-preview.yml", "publish"),
        ("walkthrough-preview.yml", "publish"),
        ("docs-deploy.yml", "build-deploy"),
    ],
)
def test_each_push_to_gh_pages_starts_a_publish(workflow: str, job: str) -> None:
    jobs = _load(workflow)["jobs"]
    steps = jobs[job]["steps"]
    runs = [s.get("run", "") for s in steps]
    push = max(i for i, run in enumerate(runs) if "publish-gh-pages.sh" in run)
    (start,) = [i for i, run in enumerate(runs) if START in run]
    assert push < start
    assert jobs[job]["permissions"]["actions"] == "write"
    # No job that runs the code of a PR can start a workflow.
    others = [j for name, j in jobs.items() if name != job]
    assert all("actions" not in j["permissions"] for j in others)


def test_the_release_lets_the_deploy_start_a_publish() -> None:
    calls = [
        j
        for j in _load("release.yml")["jobs"].values()
        if j.get("uses", "").endswith("/docs-deploy.yml")
    ]
    assert len(calls) == 2
    assert all(j["permissions"]["actions"] == "write" for j in calls)


@pytest.mark.parametrize(
    ("workflow", "job", "red"),
    [
        ("docs-preview.yml", "publish", False),
        ("walkthrough-preview.yml", "publish", False),
        ("docs-deploy.yml", "build-deploy", True),
    ],
)
def test_only_a_release_is_red_when_the_publish_does_not_start(
    tmp_path: Path, workflow: str, job: str, red: bool
) -> None:
    step = _step(_load(workflow)["jobs"][job]["steps"], "Start the Pages publish")
    code, out, _ = _run(tmp_path, step, {"gh": "exit 1"}, MAIN="main")
    assert (code != 0) == red
    assert ("::warning::" in out) != red


@pytest.mark.parametrize(
    ("answers", "live"),
    [(["old", "new"], True), (["", "new"], True), (["old", "old", "old"], False)],
)
def test_the_comment_says_live_only_for_the_commit_of_the_pr(
    tmp_path: Path, answers: list[str], live: bool
) -> None:
    steps = _load("docs-preview.yml")["jobs"]["publish"]["steps"]
    (tmp_path / "answers").write_text("\n".join(answers) + "\n")
    # An empty answer is a page that is not there.
    curl = (
        "a=$(head -1 answers); sed -i 1d answers\n"
        'echo "$@" >> calls; [ -n "$a" ] || exit 22; echo "$a"'
    )
    code, out, written = _run(
        tmp_path,
        _step(steps, "Wait until the preview is live"),
        # The clock of the step moves only with a sleep of 1 s.
        {"curl": curl, "sleep": "/bin/sleep 1"},
        URL="https://o.github.io/r/pr-preview/pr-7/preview-commit.txt",
        HEAD_SHA="new",
        # With a limit of 1 s, a second that starts in the first try ends the wait there.
        LIMIT="60" if live else "2",
        PAUSE="1",
    )
    assert code == 0  # Not live is not an error.
    assert written == ("live=true\n" if live else "")
    assert ("::notice::" in out) != live
    calls = (tmp_path / "calls").read_text().splitlines()
    assert len(calls) == len(set(calls)) >= 2


def test_the_preview_has_the_commit_that_the_wait_looks_for() -> None:
    steps = _load("docs-preview.yml")["jobs"]["publish"]["steps"]
    deploy = _step(steps, "Deploy or remove the preview")
    wait = _step(steps, "Wait until the preview is live")
    comment = _step(steps, "Sticky comment with the preview URL")
    write = deploy["run"].index("website/build/preview-commit.txt")
    assert write < deploy["run"].index("--folder website/build")
    assert wait["env"]["URL"].endswith("/preview-commit.txt")
    shas = {s["env"]["HEAD_SHA"] for s in (deploy, wait, comment)}
    assert shas == {"${{ github.event.pull_request.head.sha }}"}
    assert comment["env"]["LIVE"] == "${{ steps.live.outputs.live }}"


def test_the_walkthrough_gif_does_not_wait_for_a_publish() -> None:
    steps = _load("walkthrough-preview.yml")["jobs"]["publish"]["steps"]
    script = _step(steps, "Sticky comment with the walkthrough")["with"]["script"]
    lines = [line.strip() for line in script.splitlines()]
    assert (
        "const raw = `https://raw.githubusercontent.com/${owner}/${repo}"
        "/gh-pages/pr-preview-media/pr-${n}`;"
    ) in lines
    for gif in ("walkthrough", "walkthrough-phone"):
        assert any(f"`${{raw}}/{gif}.gif${{query}}`" in line for line in lines)
        # The raw host sends an mp4 as a download, so a browser does not play it.
        assert any(f"`${{base}}/{gif}.mp4`" in line for line in lines)
