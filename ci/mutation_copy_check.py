#!/usr/bin/env python3
"""Run the unit tier in a copy of the repository like the one that mutmut makes.

mutmut runs the tests in ``mutants/``, a copy that holds only the source, the tests
and the ``also_copy`` paths of ``[tool.mutmut]``. A unit test that reads another file
fails there. mutmut runs only on a PR that changes mutable Python, so the fault stayed
hidden until a later PR. ``ci/test-mutation-python.sh`` runs this check when it has no
mutable Python to score, so the PR that causes the fault fails.

It runs the tests and does not scan their source for paths. A scan cannot see a path
that a script under test builds.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import tomllib
from collections.abc import Mapping
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
# mutmut always copies these 2, with no entry in `also_copy`.
ALWAYS_COPIED = ("tests", "pyproject.toml")
# pytest-cov and coverage measure each child process when these variables are set.
COVERAGE_PREFIXES = ("COV_CORE_", "COVERAGE_PROCESS_")


def without_coverage(environ: Mapping[str, str]) -> dict[str, str]:
    """Return *environ* without the variables that start coverage in a child process.

    A run in a copy measures the copy, and it reads another configuration. Its data in
    the data file of the parent stops the parent with ``Can't combine statement
    coverage data with branch data``.
    """
    return {k: v for k, v in environ.items() if not k.startswith(COVERAGE_PREFIXES)}


def copy_like_mutmut(root: Path, target: Path, config: dict[str, Any]) -> None:
    """Copy what mutmut copies, in its order.

    As in mutmut, a bare file gets no parent directory, so a file entry that is before
    the entry that makes its directory fails here too. mutmut ignores an entry that
    does not exist.
    """
    # Installed packages and caches only make the copy slow.
    ignore = shutil.ignore_patterns("node_modules", "__pycache__")
    names = [*config["source_paths"], *config.get("also_copy", []), *ALWAYS_COPIED]
    for name in names:
        source = root / name
        if source.is_dir():
            shutil.copytree(source, target / name, ignore=ignore, dirs_exist_ok=True)
        elif source.exists():
            shutil.copy2(source, target / name)


def check(root: Path) -> int:
    """Run the unit tier in the copy. Return the exit code of pytest."""
    pyproject = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    config = pyproject["tool"]["mutmut"]
    # Below `mutants/`, because some scripts call git: there git finds the repository,
    # but ignores the copy.
    parent = root / "mutants"
    parent.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="copy-check-", dir=parent) as tmp:
        copy_like_mutmut(root, Path(tmp), config)
        code = subprocess.run(
            [
                sys.executable,
                "-m",
                "pytest",
                *config["pytest_add_cli_args_test_selection"],
                *config.get("pytest_add_cli_args", []),
                "-q",
                "--tb=short",
                "-p",
                "no:cacheprovider",
            ],
            cwd=tmp,
            env=without_coverage(os.environ),
            check=False,
        ).returncode
    if code:
        print(
            "::error::The unit tier fails in the copy that mutmut makes. If a test "
            "reads a file that is not there, add the file to `also_copy` in "
            "`[tool.mutmut]` (pyproject.toml). git lists no file in the copy."
        )
    return code


if __name__ == "__main__":
    sys.exit(check(ROOT))
