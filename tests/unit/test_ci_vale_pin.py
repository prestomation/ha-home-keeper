"""The local vale is the version that the ``vale`` job in ``lint.yml`` uses.

An old vale misses errors that the job reports. ``ci/setup-ci-deps.sh`` thus reads the
version from the workflow, and holds no version of its own.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import yaml

_ROOT = Path(__file__).resolve().parents[2]
_SCRIPT = _ROOT / "ci" / "setup-ci-deps.sh"


def _ci_version() -> str:
    lint = yaml.safe_load((_ROOT / ".github/workflows/lint.yml").read_text("utf-8"))
    (step,) = [
        step
        for step in lint["jobs"]["vale"]["steps"]
        if step.get("uses", "").startswith("vale-cli/vale-action@")
    ]
    return step["with"]["version"]


def test_the_vale_job_names_an_exact_version() -> None:
    assert re.fullmatch(r"\d+\.\d+\.\d+", _ci_version())


def test_the_setup_script_reads_the_version_of_the_vale_job() -> None:
    script = _SCRIPT.read_text("utf-8")
    function = re.search(r"^read_vale_pin\(\) \{\n.*?^\}\n", script, re.M | re.S)
    assert function
    result = subprocess.run(
        ["bash", "-c", function[0] + "read_vale_pin"],
        cwd=_ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    assert result.stdout.strip() == _ci_version()
    assert 'VALE_VERSION="${VALE_VERSION:-$(read_vale_pin)}"' in script
