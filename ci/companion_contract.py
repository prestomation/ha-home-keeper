#!/usr/bin/env python3
"""Run the Home Keeper tests of a companion against the Home Keeper of this tree.

A change here can break a companion that we also own, and no test of this repository
sees it. This script clones the companion, installs this tree as the Home Keeper of its
tests, and runs them. It needs no Docker.

    python3 ci/companion_contract.py pawsistant
    python3 ci/companion_contract.py battery-notes --companion-ref <branch, tag or SHA>

Each of these fails the run: a failed test, a run in which no test passed, and a Home
Keeper that does not import. After a failure, the same companion commit runs against
Home Keeper ``main``, and the report says which failures are new. The exit code is 1 in
both cases, so a failure that is also on ``main`` stays visible.

A skip also starts the run against ``main``. A test that skips there too passes the
gate, because a companion can keep tests for an older Home Keeper. A new skip fails the
run: a name that this change removed can cause it.

Use a Python at or above the floor of Home Assistant (CI has 3.14). On an older one, pip
installs an old Home Assistant that cannot import Home Keeper, and the run fails.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GITHUB = "https://github.com/prestomation"
HOME_KEEPER = f"{GITHUB}/ha-home-keeper"
IMPORT_CHECK = "import home_keeper.testing"
HARNESS = "pytest-homeassistant-custom-component"


@dataclass(frozen=True)
class Companion:
    """Where the cheap Home Keeper tests of 1 companion are, and what they need."""

    repo: str
    tests: tuple[str, ...]
    packages: tuple[str, ...]
    #: Extra environment. ``{home_keeper}`` becomes the folder of the component.
    env: dict[str, str] = field(default_factory=dict)
    #: False if the tests load the Home Keeper source by path, with no Home Assistant.
    installs_home_keeper: bool = True


COMPANIONS = {
    "pawsistant": Companion(
        repo="Pawsistant",
        tests=("tests/test_cross_integration.py",),
        packages=("-r", "requirements-test.txt", HARNESS),
        env={"REQUIRE_HOME_KEEPER": "1"},
    ),
    "battery-notes": Companion(
        repo="ha-home-keeper-battery-notes",
        tests=("tests/integration",),
        packages=("-r", "requirements-test.txt"),
    ),
    "bambu-lab": Companion(
        repo="ha-home-keeper-bambu-lab",
        tests=("tests/integration",),
        packages=("-r", "requirements-test.txt"),
    ),
    # Only the preset check uses Home Keeper code here. The component tier of Car
    # Keeper has a Home Keeper fake of its own.
    "car-keeper": Companion(
        repo="ha-car-keeper",
        tests=("tests/unit/test_presets.py",),
        packages=("pytest", "PyYAML", "hypothesis", "python-dateutil"),
        env={"CK_HK_VALIDATOR": "{home_keeper}"},
        installs_home_keeper=False,
    ),
}


@dataclass(frozen=True)
class Result:
    """What 1 run of the tests gave."""

    passed: int = 0
    failures: frozenset[str] = frozenset()
    skips: frozenset[str] = frozenset()


def read_report(xml: str, exit_code: int) -> Result:
    """Read a JUnit report of pytest. A run in which no test passed is a failure."""
    passed = 0
    failures = set()
    skips = set()
    for case in ET.fromstring(xml).iter("testcase"):
        name = "::".join(p for p in (case.get("classname"), case.get("name")) if p)
        skipped = case.find("skipped")
        if case.find("failure") is not None or case.find("error") is not None:
            failures.add(name)
        elif skipped is None:
            passed += 1
        elif skipped.get("type") != "pytest.xfail":
            skips.add(name)
    if not passed:
        failures.add("no test passed")
    if exit_code and not failures:
        failures.add(f"pytest stopped with exit code {exit_code}")
    return Result(passed, frozenset(failures), frozenset(skips))


def blocking(head: Result, base: Result | None) -> frozenset[str]:
    """The failures and the new skips of *head*. *base* is None if it did not run."""
    return head.failures | (head.skips - (base.skips if base else frozenset()))


def verdict(head: Result, base: Result | None) -> str:
    """Say if *head* passes, and if not, whether the problem is new."""
    if not blocking(head, base):
        return f"Passed: {head.passed} tests."
    if base is None:
        return (
            "Failed. The run with Home Keeper main did not work, so it is not known "
            "if this failure is new."
        )
    if head.failures <= base.failures and head.skips <= base.skips:
        return (
            "Failed, and the same failures are on Home Keeper main. This change did "
            "not cause them. Correct the companion, or Home Keeper main, first."
        )
    if base.failures:
        return (
            "Failed. Home Keeper main has failures too, and this change adds a new "
            "failure or a new skip."
        )
    return "Failed. The companion passes with Home Keeper main. This change breaks it."


def summary(name: str, commit: str, head: Result, base: Result | None) -> str:
    """The report as Markdown, for the terminal and for the job summary."""
    lines = [f"### {name} ({commit[:12]})", "", verdict(head, base), ""]
    for kind, now, before in (
        ("failed", head.failures, base.failures if base else frozenset()),
        ("skipped", head.skips, base.skips if base else frozenset()),
    ):
        for test_id in sorted(now):
            mark = "also on main" if test_id in before else "new" if base else "unknown"
            lines.append(f"- {kind}, {mark}: `{test_id}`")
    return "\n".join(lines).rstrip() + "\n"


def run(*command: str | Path, cwd: Path | None = None) -> None:
    print("+", *command, flush=True)
    subprocess.run([str(part) for part in command], cwd=cwd, check=True)


def fetch(url: str, ref: str, dest: Path) -> str:
    """Get 1 commit of *url*, by branch, tag or full SHA. Return the SHA."""
    run("git", "init", "--quiet", dest)
    run("git", "fetch", "--quiet", "--depth", "1", url, ref, cwd=dest)
    run("git", "checkout", "--quiet", "FETCH_HEAD", cwd=dest)
    head = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=dest, check=True, capture_output=True
    )
    return head.stdout.decode().strip()


def install(companion: Companion, checkout: Path, python: Path) -> None:
    """Install what the tests need, without the Home Keeper that the companion pins."""
    packages = []
    for package in companion.packages:
        if package.endswith(".txt"):
            lines = (checkout / package).read_text(encoding="utf-8").splitlines()
            kept = [line for line in lines if not line.startswith("home-keeper")]
            path = checkout / f".without-home-keeper-{package}"
            path.write_text("\n".join(kept) + "\n", encoding="utf-8")
            package = str(path)
        packages.append(package)
    limits = ROOT / "constraints-test.txt"
    run(python, "-m", "pip", "install", "-q", "-c", limits, *packages)


def test(companion: Companion, checkout: Path, python: Path, source: Path) -> Result:
    """Run the tests of the companion with the Home Keeper in *source*."""
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    with tempfile.TemporaryDirectory() as tmp:
        # A copy, because a pip install writes build files into the source folder.
        copy = Path(tmp) / "home-keeper"
        component = copy / "custom_components" / "home_keeper"
        shutil.copytree(
            source / "custom_components" / "home_keeper",
            component,
            ignore=shutil.ignore_patterns("node_modules", "__pycache__"),
        )
        shutil.copy(source / "pyproject.toml", copy)
        if companion.installs_home_keeper:
            run(python, "-m", "pip", "uninstall", "-q", "-y", "home-keeper")
            run(python, "-m", "pip", "install", "-q", copy)
            check = subprocess.run([python, "-c", IMPORT_CHECK], cwd=tmp, env=env)
            if check.returncode:
                return Result(failures=frozenset({IMPORT_CHECK}))
        for key, value in companion.env.items():
            env[key] = value.format(home_keeper=component)
        report = Path(tmp) / "report.xml"
        command = [str(python), "-m", "pytest", *companion.tests, "-ra", "--tb=short"]
        command += ["-p", "no:cacheprovider", f"--junitxml={report}"]
        code = subprocess.run(command, cwd=checkout, env=env).returncode
        if not report.is_file():
            stop = f"pytest stopped with exit code {code} and no report"
            return Result(failures=frozenset({stop}))
        return read_report(report.read_text(encoding="utf-8"), code)


def main() -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    parser.add_argument("companion", choices=sorted(COMPANIONS))
    parser.add_argument("--companion-ref", default="main", help="default: main")
    parser.add_argument(
        "--home-keeper", type=Path, default=ROOT, help="default: this checkout"
    )
    args = parser.parse_args()
    companion = COMPANIONS[args.companion]
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        checkout = work / "companion"
        commit = fetch(f"{GITHUB}/{companion.repo}", args.companion_ref, checkout)
        run(sys.executable, "-m", "venv", work / "venv")
        python = work / "venv" / "bin" / "python"
        install(companion, checkout, python)
        head = test(companion, checkout, python, args.home_keeper.resolve())
        base = None
        if head.failures or head.skips:
            print("\nThe same tests now run with Home Keeper main.", flush=True)
            try:
                fetch(HOME_KEEPER, "main", work / "main")
                base = test(companion, checkout, python, work / "main")
            except subprocess.CalledProcessError as error:
                print(f"The run with Home Keeper main did not work: {error}")
    text = summary(args.companion, commit, head, base)
    print(f"\n{text}")
    if path := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(path, "a", encoding="utf-8") as out:
            out.write(text)
    failed = bool(blocking(head, base))
    if failed and os.environ.get("GITHUB_ACTIONS"):
        print(f"::error title={args.companion}::{verdict(head, base)}")
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
