"""Unit tests for ``ci/mutation_copy_check.py``, on a small repository."""

from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
from pathlib import Path

import pytest

_SCRIPT = Path(__file__).resolve().parents[2] / "ci" / "mutation_copy_check.py"
_spec = importlib.util.spec_from_file_location("mutation_copy_check", _SCRIPT)
assert _spec is not None and _spec.loader is not None
copy_check = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(copy_check)


def _repo(root: Path, also_copy: str) -> Path:
    """A repository where 1 unit test reads ``site/config.ts``."""
    for folder in ("src", "site/scripts", "tests/unit"):
        (root / folder).mkdir(parents=True)
    (root / "src" / "a.py").write_text("")
    (root / "site" / "config.ts").write_text("x")
    (root / "site" / "scripts" / "map.mjs").write_text("x")
    (root / "tests" / "unit" / "test_reads.py").write_text(
        "from pathlib import Path\n\n\n"
        "def test_reads():\n"
        "    root = Path(__file__).resolve().parents[2]\n"
        "    assert (root / 'site' / 'config.ts').read_text() == 'x'\n"
    )
    (root / "pyproject.toml").write_text(
        "[tool.mutmut]\n"
        'source_paths = ["src"]\n'
        f"also_copy = {also_copy}\n"
        'pytest_add_cli_args_test_selection = ["tests/unit"]\n'
        "[tool.pytest.ini_options]\n"
        'asyncio_mode = "auto"\n'
        'addopts = "-p no:respx"\n'
    )
    return root


def test_a_listed_file_passes(tmp_path: Path) -> None:
    root = _repo(tmp_path, '["site/scripts", "site/config.ts"]')
    assert copy_check.check(root) == 0
    assert list((root / "mutants").iterdir()) == []


def test_a_file_that_is_not_listed_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _repo(tmp_path, '["site/scripts"]')
    assert copy_check.check(root) == 1
    assert "add the file to `also_copy`" in capsys.readouterr().out


def test_a_bare_file_before_its_directory_fails(tmp_path: Path) -> None:
    """mutmut copies a bare file without its parent directory."""
    root = _repo(tmp_path, '["site/config.ts", "site/scripts"]')
    with pytest.raises(FileNotFoundError):
        copy_check.check(root)


def test_the_run_in_the_copy_starts_no_coverage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The child must not write its data to the data file of a parent coverage run."""
    root = _repo(tmp_path, '["site/scripts", "site/config.ts"]')
    (root / "tests" / "unit" / "test_environ.py").write_text(
        "import os\n\n\n"
        "def test_environ():\n"
        "    assert os.environ['KEPT'] == 'x'\n"
        "    assert 'COV_CORE_DATAFILE' not in os.environ\n"
        "    assert 'COVERAGE_PROCESS_START' not in os.environ\n"
    )
    monkeypatch.setenv("KEPT", "x")
    monkeypatch.setenv("COV_CORE_DATAFILE", str(tmp_path / ".coverage"))
    monkeypatch.setenv("COVERAGE_PROCESS_START", str(tmp_path / "none.toml"))
    assert copy_check.check(root) == 0


def test_the_mutation_script_runs_the_check_with_no_mutable_change(
    tmp_path: Path,
) -> None:
    """An empty scope runs the check, and a failure of the check fails the script."""
    (tmp_path / "ci").mkdir()
    shutil.copy2(_SCRIPT.parent / "test-mutation-python.sh", tmp_path / "ci")
    (tmp_path / "ci" / "mutation_scope.py").write_text("")
    (tmp_path / "ci" / "mutation_copy_check.py").write_text(
        "print('the check ran')\nraise SystemExit(1)\n"
    )
    result = subprocess.run(
        ["bash", "ci/test-mutation-python.sh"],
        cwd=tmp_path,
        env=copy_check.without_coverage(os.environ),
        capture_output=True,
        text=True,
        check=False,
    )
    assert "the check ran" in result.stdout
    assert result.returncode == 1
