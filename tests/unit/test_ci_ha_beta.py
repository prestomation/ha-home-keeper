"""The nightly workflow reports each of its jobs, and searches each stateful model.

A person closes the issue of a failed search. A later pass draws other inputs.
"""

from __future__ import annotations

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


def test_the_report_counts_each_test_job() -> None:
    assert set(_jobs()["report"]["needs"]) == _test_jobs()
    # The script names the jobs of each issue. A job that it does not name is lost.
    script = _step("report")["with"]["script"]
    for job in _test_jobs():
        assert f"'{job}'" in script, job


def test_a_passing_search_closes_no_issue_of_its_own() -> None:
    close = _jobs()["close"]
    assert set(close["needs"]) == _test_jobs() - {"stateful"}
    for job in close["needs"]:
        assert f"needs.{job}.result == 'success'" in close["if"], job
    assert "stateful-search-failure" not in _step("close")["with"]["script"]


def test_the_search_takes_each_stateful_file() -> None:
    job = _jobs()["stateful"]
    parts = job["strategy"]["matrix"]["part"]
    assert parts == list(range(1, len(parts) + 1))
    assert len(_MODELS) >= len(parts)
    (step,) = [s for s in job["steps"] if "env" in s]
    assert step["env"]["PARTS"] == "${{ strategy.job-total }}"
    assert "ls tests/unit/test_*_stateful.py" in step["run"]


@pytest.mark.parametrize("path", _MODELS, ids=lambda p: p.name)
def test_each_stateful_model_reads_the_search_switches(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    assert 'derandomize=not os.environ.get("HK_STATEFUL_SEARCH")' in text
    assert 'max_examples=int(os.environ.get("HK_STATEFUL_EXAMPLES"' in text
