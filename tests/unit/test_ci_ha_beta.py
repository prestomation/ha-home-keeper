"""The nightly workflow reports each of its jobs, and searches each stateful model."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

_ROOT = Path(__file__).resolve().parents[2]
_MODELS = sorted((_ROOT / "tests" / "unit").glob("test_*_stateful.py"))


def _jobs() -> dict:
    path = _ROOT / ".github" / "workflows" / "ha-beta.yml"
    return yaml.safe_load(path.read_text(encoding="utf-8"))["jobs"]


@pytest.mark.parametrize("name", ["report", "close"])
def test_each_test_job_is_counted(name: str) -> None:
    jobs = _jobs()
    assert set(jobs[name]["needs"]) == set(jobs) - {"report", "close"}
    # The script names the jobs of each issue. A job that it does not name is lost.
    (step,) = jobs[name]["steps"]
    for job in jobs[name]["needs"]:
        assert f"'{job}'" in step["with"]["script"], job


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
