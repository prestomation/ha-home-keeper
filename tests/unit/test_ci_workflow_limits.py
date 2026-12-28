"""A CI job never downloads the whole repository, and a hung job stops early.

``gh-pages`` keeps each walkthrough video that a PR published, about 50 GB. A checkout
with ``fetch-depth: 0`` got all of it, which took 6 to 40 minutes for each job.
"""

from __future__ import annotations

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
