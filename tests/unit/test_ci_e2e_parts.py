"""The e2e parts run the whole suite, and the required check is red if 1 fails."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest
import yaml

WORKFLOW = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "e2e.yml"


def _jobs() -> dict:
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["jobs"]


def test_the_parts_together_run_each_test() -> None:
    job = _jobs()["part"]
    parts = job["strategy"]["matrix"]["part"]
    assert parts == list(range(1, len(parts) + 1))
    # job-total is the length of the list, so a new part cannot leave tests out.
    assert list(job["strategy"]["matrix"]) == ["part"]
    (run,) = [s["run"] for s in job["steps"] if "test-e2e.sh" in s.get("run", "")]
    assert run.endswith("--shard=${{ matrix.part }}/${{ strategy.job-total }}")


def test_a_failed_part_cancels_no_other_part_and_keeps_its_own_report() -> None:
    job = _jobs()["part"]
    assert job["strategy"]["fail-fast"] is False
    (upload,) = [
        s for s in job["steps"] if s.get("uses", "").startswith("actions/upload")
    ]
    assert "${{ matrix.part }}" in upload["with"]["name"]


def test_the_required_check_is_never_skipped() -> None:
    # The ruleset of main names the check `e2e`, and a skipped check counts as passed.
    job = _jobs()["e2e"]
    assert "name" not in job
    assert job["needs"] == "part"
    assert job["if"] == "always()"
    assert "continue-on-error" not in _jobs()["part"]


@pytest.mark.parametrize("result", ["success", "failure", "cancelled", "skipped", ""])
def test_only_a_pass_of_each_part_is_green(result: str) -> None:
    (step,) = _jobs()["e2e"]["steps"]
    assert step["env"]["RESULT"] == "${{ needs.part.result }}"
    done = subprocess.run(
        ["bash", "-e", "-c", step["run"]],
        env={**os.environ, "RESULT": result},
        capture_output=True,
        check=False,
    )
    assert (done.returncode == 0) == (result == "success")
