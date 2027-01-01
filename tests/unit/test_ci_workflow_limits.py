"""A CI job never downloads the whole repository, and a hung job stops early.

``gh-pages`` keeps each walkthrough video that a PR published, about 50 GB. A checkout
with ``fetch-depth: 0`` got all of it, which took 6 to 40 minutes for each job.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

_WORKFLOWS = sorted(
    (Path(__file__).resolve().parents[2] / ".github" / "workflows").glob("*.yml")
)


def _jobs(path: Path) -> dict[str, dict]:
    return yaml.safe_load(path.read_text(encoding="utf-8"))["jobs"]


def test_the_workflows_are_found() -> None:
    assert {"lint.yml", "mutation.yml", "release.yml"} <= {p.name for p in _WORKFLOWS}


@pytest.mark.parametrize("path", _WORKFLOWS, ids=lambda p: p.name)
def test_a_full_history_checkout_gets_no_old_file_contents(path: Path) -> None:
    for name, job in _jobs(path).items():
        for step in job.get("steps", []):
            options = step.get("with", {})
            if (
                step.get("uses", "").startswith("actions/checkout@")
                and options.get("fetch-depth") == 0
            ):
                assert options.get("filter") == "blob:none", name


@pytest.mark.parametrize("path", _WORKFLOWS, ids=lambda p: p.name)
def test_each_job_has_a_time_limit(path: Path) -> None:
    for name, job in _jobs(path).items():
        # A job that calls a reusable workflow cannot have a limit of its own.
        if "uses" not in job:
            assert "timeout-minutes" in job, name


@pytest.mark.parametrize(
    ("job", "check"),
    [
        ("docs-audit", "ci/docs.py check"),
        ("changelog-release-gap", "ci/check-changelog-release-gap.py"),
    ],
)
def test_a_check_that_hides_a_failed_read_gets_its_files_first(
    job: str, check: str
) -> None:
    lint = next(p for p in _WORKFLOWS if p.name == "lint.yml")
    runs = [step.get("run", "") for step in _jobs(lint)[job]["steps"]]
    get = next(i for i, run in enumerate(runs) if run.startswith("git diff "))
    assert get < next(i for i, run in enumerate(runs) if check in run)


_PR_CHECKS = {
    "companions.yml",
    "e2e.yml",
    "hacs.yml",
    "integration.yml",
    "lint.yml",
    "pytest_coverage.yml",
    "test.yml",
}


@pytest.mark.parametrize("name", sorted(_PR_CHECKS))
def test_only_a_pr_run_is_cancelled_by_a_newer_run(name: str) -> None:
    path = next(p for p in _WORKFLOWS if p.name == name)
    concurrency = yaml.safe_load(path.read_text(encoding="utf-8"))["concurrency"]
    # A run that is not for a PR gets a group of its own from the run id, so a newer
    # run cannot cancel it, also not while it waits in the queue.
    assert concurrency["group"].endswith(
        "-${{ github.event.pull_request.number || github.run_id }}"
    )
    assert (
        concurrency["cancel-in-progress"]
        == "${{ github.event_name == 'pull_request' }}"
    )


def test_no_two_workflows_share_a_concurrency_group() -> None:
    groups = [
        workflow["concurrency"]["group"].split("${{")[0]
        for path in _WORKFLOWS
        if "concurrency" in (workflow := yaml.safe_load(path.read_text("utf-8")))
    ]
    assert len(groups) >= len(_PR_CHECKS)
    assert all(groups)
    assert len(groups) == len(set(groups))


def test_discord_starts_no_job_for_a_sender_that_it_skips() -> None:
    path = next(p for p in _WORKFLOWS if p.name == "notify-discord.yml")
    condition = _jobs(path)["notify"]["if"]
    skipped = json.loads(condition.split("fromJSON('")[1].split("')")[0])
    # The SKIP_USERS list of the pinned shared workflow. A sender that is only in our
    # list loses its messages.
    assert skipped == [
        "prestomation",
        "dependabot[bot]",
        "github-actions[bot]",
        "renovate[bot]",
        "pre-commit-ci[bot]",
        "amazon-q-developer[bot]",
    ]
    assert "github.event.sender.login" in condition


def test_the_coverage_data_jobs_wait_for_each_other() -> None:
    path = next(p for p in _WORKFLOWS if p.name == "pytest_coverage.yml")
    # 2 jobs that push to the data branch at the same time make the second push fail.
    # `queue: max` keeps each waiting job. The default cancels the older one.
    assert _jobs(path)["coverage-data"]["concurrency"] == {
        "group": "coverage-data",
        "cancel-in-progress": False,
        "queue": "max",
    }
