"""The previews on gh-pages are small, none is lost, and only a needed one is made.

Several workflows push to the 1 gh-pages branch at the same time. These tests read the
workflow files and run their shell steps, because no PR run shows a lost preview.
"""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github" / "workflows"
SCRIPT = "ci/publish-gh-pages.sh"
PREVIEWS = ("walkthrough-preview.yml", "docs-preview.yml")
PUBLISHERS = (*PREVIEWS, "docs-deploy.yml")


def _load(name: str) -> dict:
    return yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))


def _step(workflow: str, job: str, step_id: str) -> dict:
    steps = _load(workflow)["jobs"][job]["steps"]
    return next(s for s in steps if s.get("id") == step_id)


def _publish_steps(workflow: str) -> list[tuple[dict, dict]]:
    """Each step that runs the publish script, with its job."""
    return [
        (job, step)
        for job in _load(workflow)["jobs"].values()
        for step in job.get("steps", [])
        if SCRIPT in step.get("run", "")
    ]


def test_only_the_script_pushes_to_gh_pages() -> None:
    # The deploy actions can report a push that failed with an HTTP 500 as a success.
    for path in WORKFLOWS.glob("*.yml"):
        text = path.read_text(encoding="utf-8")
        assert "github-pages-deploy-action@" not in text, path.name
        assert "rossjrw/pr-preview-action@" not in text, path.name
        assert bool(_publish_steps(path.name)) == (path.name in PUBLISHERS), path.name


@pytest.mark.parametrize("workflow", PREVIEWS)
def test_previews_of_two_prs_share_no_concurrency_group(workflow: str) -> None:
    # GitHub cancels the older pending run of a group, so a shared group loses previews.
    wf = _load(workflow)
    assert "github.event.number" in wf["concurrency"]["group"]
    assert all("concurrency" not in job for job in wf["jobs"].values())


@pytest.mark.parametrize("workflow", PREVIEWS)
def test_the_job_with_the_write_token_runs_no_code_of_the_pr(workflow: str) -> None:
    ((job, step),) = _publish_steps(workflow)
    assert job["permissions"]["contents"] == "write"
    (checkout,) = [
        s["with"]
        for s in job["steps"]
        if s.get("uses", "").startswith("actions/checkout@")
    ]
    assert checkout["ref"] == "${{ github.event.repository.default_branch }}"
    assert checkout["persist-credentials"] is False
    # An artifact of the PR never lands on top of the script.
    paths = [
        s["with"]["path"]
        for s in job["steps"]
        if s.get("uses", "").startswith("actions/download-artifact@")
    ]
    assert paths
    assert not [p for p in paths if p.split("/")[0] in (".", "ci", "")]
    # The other jobs run the code of the PR.
    assert step["env"]["GITHUB_TOKEN"] == "${{ github.token }}"
    others = [j for j in _load(workflow)["jobs"].values() if j != job]
    assert all(j["permissions"] == {"contents": "read"} for j in others)


def _run_publish(
    tmp_path: Path, workflow: str, action: str, script: str | None
) -> tuple[int, str, str]:
    """Run the publish step with *script* as the script of the default branch."""
    ((_job, step),) = _publish_steps(workflow)
    (tmp_path / "ci").mkdir()
    (tmp_path / "website" / "build").mkdir(parents=True)
    if script is not None:
        (tmp_path / SCRIPT).write_text(script)
    output = tmp_path / "output"
    output.touch()
    done = subprocess.run(
        ["bash", "-e", "-c", step["run"]],
        cwd=tmp_path,
        env={
            **os.environ,
            "EVENT_ACTION": action,
            "NUMBER": "7",
            "HEAD_SHA": "abc",
            "GITHUB_OUTPUT": str(output),
        },
        capture_output=True,
        text=True,
    )
    return done.returncode, done.stdout, output.read_text().strip()


@pytest.mark.parametrize(
    ("workflow", "target", "folder"),
    [
        ("walkthrough-preview.yml", "pr-preview-media/pr-7", "_walkthrough_out"),
        ("docs-preview.yml", "pr-preview/pr-7", "website/build"),
    ],
)
@pytest.mark.parametrize("action", ["synchronize", "closed"])
def test_a_preview_publishes_or_removes_its_own_folder(
    tmp_path: Path, workflow: str, target: str, folder: str, action: str
) -> None:
    code, out, output = _run_publish(
        tmp_path, workflow, action, 'printf "%s\\n" "$@"\n'
    )
    args = out.splitlines()
    assert args[args.index("--target") + 1] == target
    assert ("--remove" in args) == (action == "closed")
    if action != "closed":
        assert args[args.index("--folder") + 1] == folder
    assert (code, output) == (0, "published=true")


@pytest.mark.parametrize("workflow", PREVIEWS)
def test_a_failed_publish_is_red_and_never_reads_as_published(
    tmp_path: Path, workflow: str
) -> None:
    assert _run_publish(tmp_path, workflow, "opened", "exit 1") == (1, "", "")


@pytest.mark.parametrize("workflow", PREVIEWS)
def test_the_pr_that_adds_the_script_publishes_nothing(
    tmp_path: Path, workflow: str
) -> None:
    code, out, output = _run_publish(tmp_path, workflow, "opened", None)
    assert (code, output) == (0, "")
    assert out.startswith("::warning::")
    # Only that PR: the script is in the repository.
    assert (ROOT / SCRIPT).is_file()


@pytest.mark.parametrize("workflow", PREVIEWS)
def test_a_preview_never_fetches_gh_pages_history(workflow: str) -> None:
    for job in _load(workflow)["jobs"].values():
        for step in job["steps"]:
            if step.get("uses", "").startswith("actions/checkout@"):
                assert step["with"].get("fetch-depth", 1) != 0


def test_the_capture_always_runs_and_stays_a_hard_gate() -> None:
    job = _load("walkthrough-preview.yml")["jobs"]["walkthrough"]
    assert "scope" not in job["if"]
    assert "if" not in _step("walkthrough-preview.yml", "walkthrough", "capture")
    gate = job["steps"][-1]
    assert gate["if"] == "${{ !cancelled() && steps.capture.outcome == 'failure' }}"
    assert "exit 1" in gate["run"]


def _run_scope(tmp_path: Path, workflow: str, job: str, changed: str) -> str:
    """Run the `scope` step on a merge commit in which the PR changed 1 file."""
    env = {
        **os.environ,
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@example.com",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.com",
        "GITHUB_OUTPUT": str(tmp_path / "output"),
    }
    repo = tmp_path / "repo"
    repo.mkdir()

    def git(*args: str) -> None:
        subprocess.run(
            ["git", *args], cwd=repo, env=env, check=True, capture_output=True
        )

    def commit(path: str) -> None:
        file = repo / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text("x")
        git("add", ".")
        git("commit", "-m", path)

    git("init", "-b", "main")
    commit("README.md")
    git("checkout", "-b", "pr")
    commit(changed)
    git("checkout", "main")
    # The base moved after the PR started. Its files are not the PR's files.
    commit("custom_components/home_keeper/frontend/src/base-only.ts")
    git("merge", "--no-ff", "-m", "merge", "pr")

    run = _step(workflow, job, "scope")["run"]
    subprocess.run(["bash", "-e", "-c", run], cwd=repo, env=env, check=True)
    return (tmp_path / "output").read_text().strip()


@pytest.mark.parametrize(
    ("changed", "publish"),
    [
        ("custom_components/home_keeper/frontend/src/panel.ts", "true"),
        ("custom_components/home_keeper/store.py", "true"),
        ("tests/e2e/walkthrough.capture.ts", "true"),
        ("tests/e2e/tests/helpers.ts", "true"),
        ("tests/integration/ha_config/.storage/home_keeper", "true"),
        ("tests/integration/docker-compose.yml", "true"),
        ("ci/transcode-video.sh", "true"),
        # The files of a PR that changes only the test installs.
        ("constraints-test.txt", "false"),
        ("ci/install-deps.sh", "false"),
        ("ci/setup-ci-deps.sh", "false"),
        (".github/workflows/pytest_coverage.yml", "false"),
        ("tests/e2e/tests/panel.spec.ts", "false"),
        ("tests/e2e/package-lock.json", "false"),
        ("tests/integration/test_events.py", "false"),
        ("docs/guide/user/tasks.txt", "false"),
    ],
)
def test_media_is_published_only_for_a_change_to_the_panel(
    tmp_path: Path, changed: str, publish: str
) -> None:
    out = _run_scope(tmp_path, "walkthrough-preview.yml", "walkthrough", changed)
    assert out == f"publish={publish}"


def _tour_files() -> set[str]:
    """Each local file that the walkthrough imports, direct or through another file."""
    e2e = ROOT / "tests" / "e2e"
    todo = [e2e / "walkthrough.capture.ts", e2e / "walkthrough.config.ts"]
    seen: set[Path] = set()
    pattern = r"""(?:from|import|require(?:\.resolve)?\()\s*['"](\.[^'"]+)['"]"""
    while todo:
        file = todo.pop()
        if file in seen:
            continue
        seen.add(file)
        for name in re.findall(pattern, file.read_text(encoding="utf-8")):
            todo.append((file.parent / f"{name.removesuffix('.ts')}.ts").resolve())
    return {str(f.relative_to(ROOT)) for f in seen}


def test_the_publish_list_has_each_file_that_the_tour_imports() -> None:
    files = _tour_files()
    # Found through the config, and through a second level of imports.
    assert "tests/e2e/global-setup.ts" in files
    assert "tests/e2e/tests/helpers.ts" in files
    run = _step("walkthrough-preview.yml", "walkthrough", "scope")["run"]
    listed = re.search(r"'(\^\(.*\))'", run)
    assert listed
    assert {f for f in files if not re.search(listed[1], f)} == set()


@pytest.mark.parametrize(
    ("changed", "capture"),
    [("docs/guide/user/tasks.txt", "true"), ("CHANGELOG.md", "false")],
)
def test_the_docs_scope_reads_the_merge_commit(
    tmp_path: Path, changed: str, capture: str
) -> None:
    out = _run_scope(tmp_path, "docs-preview.yml", "scope", changed)
    assert out == f"capture={capture}"


def _transcode(
    tmp_path: Path, tours: tuple[str, ...], gif: int = 1000, mp4: int = 2000
) -> subprocess.CompletedProcess[str]:
    """Run the script with a fake ffmpeg that writes *gif* or *mp4* bytes."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    ffmpeg = bin_dir / "ffmpeg"
    ffmpeg.write_text(
        '#!/bin/bash\nout="${!#}"\n'
        f'case "$out" in *.gif) n={gif};; *.mp4) n={mp4};; *) n=1;; esac\n'
        'head -c "$n" /dev/zero > "$out"\n'
    )
    ffmpeg.chmod(0o755)
    media = tmp_path / "media"
    media.mkdir()
    for tour in tours:
        (media / f"{tour}.webm").write_bytes(b"x")
    return subprocess.run(
        ["bash", str(ROOT / "ci" / "transcode-video.sh"), str(media)],
        env={**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}"},
        capture_output=True,
        text=True,
    )


def test_small_media_passes(tmp_path: Path) -> None:
    done = _transcode(tmp_path, ("walkthrough", "walkthrough-phone"))
    assert done.returncode == 0, done.stderr
    names = {p.name for p in (tmp_path / "media").iterdir() if p.suffix != ".webm"}
    assert names == {
        "walkthrough.gif",
        "walkthrough.mp4",
        "walkthrough-phone.gif",
        "walkthrough-phone.mp4",
    }


@pytest.mark.parametrize(
    ("gif", "mp4", "named"),
    [
        (5_000_000, 8_000_000, []),
        (5_000_001, 8_000_000, ["walkthrough.gif"]),
        (5_000_000, 8_000_001, ["walkthrough.mp4"]),
        (5_000_001, 8_000_001, ["walkthrough.gif", "walkthrough.mp4"]),
    ],
)
def test_a_file_above_its_limit_fails(
    tmp_path: Path, gif: int, mp4: int, named: list[str]
) -> None:
    done = _transcode(tmp_path, ("walkthrough",), gif, mp4)
    assert done.returncode == (1 if named else 0)
    errors = [ln for ln in done.stdout.splitlines() if ln.startswith("::error::")]
    assert sorted(e.split("::")[2].split(" ")[0] for e in errors) == named


def test_no_recording_at_all_fails(tmp_path: Path) -> None:
    assert _transcode(tmp_path, ()).returncode == 1


def test_the_capture_script_uses_the_checked_transcode() -> None:
    text = (ROOT / "ci" / "capture-video.sh").read_text(encoding="utf-8")
    assert "set -euo pipefail" in text
    assert text.rstrip().endswith('bash ci/transcode-video.sh "$VIDEO_DIR"')
