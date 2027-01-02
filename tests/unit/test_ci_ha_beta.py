"""The nightly workflow reports each of its jobs, and searches each stateful model.

A person closes the issue of a failed search. A later pass draws other inputs.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest
import yaml

_ROOT = Path(__file__).resolve().parents[2]
_MODELS = sorted((_ROOT / "tests" / "unit").glob("test_*_stateful.py"))


def _jobs() -> dict:
    path = _ROOT / ".github" / "workflows" / "ha-beta.yml"
    return yaml.safe_load(path.read_text(encoding="utf-8"))["jobs"]


def _test_jobs() -> set[str]:
    return set(_jobs()) - {"report", "close"}


def _step(name: str) -> dict:
    (step,) = _jobs()[name]["steps"]
    return step


def _search_step() -> dict:
    (step,) = [s for s in _jobs()["stateful"]["steps"] if "env" in s]
    return step


def _run_search(
    tmp_path: Path, part: int, parts: int, output: str = "1 passed", code: int = 0
) -> tuple[int, list[str]]:
    """Run the search step with a fake ``python``. Give its exit code and files."""
    fake = tmp_path / "python"
    fake.write_text(
        '#!/bin/sh\nprintf "%s\\n" "$@" > "$ARGS"\necho "$OUTPUT"\nexit "$CODE"\n',
        encoding="utf-8",
    )
    fake.chmod(0o755)
    run = _search_step()["run"]
    assert "/tmp/stateful.log" in run
    args = tmp_path / "args"
    env = {
        **os.environ,
        "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}",
        "PART": str(part),
        "PARTS": str(parts),
        "ARGS": str(args),
        "OUTPUT": output,
        "CODE": str(code),
    }
    # GitHub runs a step with no `shell` key as `bash -e`, with no pipefail.
    done = subprocess.run(
        ["bash", "-e", "-c", run.replace("/tmp/stateful.log", str(tmp_path / "log"))],
        cwd=_ROOT,
        env=env,
        capture_output=True,
        check=False,
    )
    taken = args.read_text(encoding="utf-8").split()
    return done.returncode, [a for a in taken if a.endswith(".py")]


def test_the_report_counts_each_test_job() -> None:
    assert set(_jobs()["report"]["needs"]) == _test_jobs()
    # The script names the jobs of each issue. A job that it does not name is lost.
    script = _step("report")["with"]["script"]
    for job in _test_jobs():
        assert f"'{job}'" in script, job
    # A job that timed out ends as `cancelled`.
    assert "['failure', 'cancelled'].includes(needs[job].result)" in script


def test_a_passing_search_closes_no_issue_of_its_own() -> None:
    close = _jobs()["close"]
    assert set(close["needs"]) == _test_jobs() - {"stateful"}
    for job in close["needs"]:
        assert f"needs.{job}.result == 'success'" in close["if"], job
    assert "stateful-search-failure" not in _step("close")["with"]["script"]


def test_the_search_takes_each_stateful_file(tmp_path: Path) -> None:
    job = _jobs()["stateful"]
    parts = job["strategy"]["matrix"]["part"]
    assert parts == list(range(1, len(parts) + 1))
    assert len(_MODELS) >= len(parts)
    assert _search_step()["env"]["PARTS"] == "${{ strategy.job-total }}"
    taken: list[str] = []
    for part in parts:
        code, files = _run_search(tmp_path, part, len(parts))
        assert code == 0, part
        taken += files
    assert sorted(taken) == [p.relative_to(_ROOT).as_posix() for p in _MODELS]


def test_the_search_draws_new_and_more_inputs() -> None:
    env = _search_step()["env"]
    assert env["HK_STATEFUL_SEARCH"] == "1"
    # More than any model draws in a PR check.
    assert int(env["HK_STATEFUL_EXAMPLES"]) >= 1000


@pytest.mark.parametrize(
    ("output", "code"),
    [("1 failed", 1), ("3 passed, 1 skipped", 0)],
    ids=["failure", "skip"],
)
def test_the_search_fails_on(tmp_path: Path, output: str, code: int) -> None:
    assert _run_search(tmp_path, 1, 4, output, code)[0] != 0


@pytest.mark.parametrize("path", _MODELS, ids=lambda p: p.name)
def test_each_stateful_model_reads_the_search_switches(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    assert 'derandomize=not os.environ.get("HK_STATEFUL_SEARCH")' in text
    assert 'max_examples=int(os.environ.get("HK_STATEFUL_EXAMPLES"' in text
