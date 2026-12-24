"""The companion check must fail on a break, and must say if the break is new."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
_SPEC = importlib.util.spec_from_file_location(
    "companion_contract", ROOT / "ci" / "companion_contract.py"
)
cc = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = cc
_SPEC.loader.exec_module(cc)

PASS = '<testcase classname="t" name="ok"/>'
FAIL = '<testcase classname="t" name="bad"><failure/></testcase>'
ERROR = '<testcase classname="" name="t.py"><error/></testcase>'
SKIP = '<testcase classname="t" name="old"><skipped type="pytest.skip"/></testcase>'
XFAIL = '<testcase classname="t" name="x"><skipped type="pytest.xfail"/></testcase>'


def _read(*cases: str, code: int = 0):
    return cc.read_report(f"<testsuites>{''.join(cases)}</testsuites>", code)


def test_a_report_with_only_passes_and_xfails_is_clean():
    assert _read(PASS, XFAIL) == cc.Result(passed=1)


def test_failures_errors_and_skips_are_named():
    result = _read(PASS, FAIL, ERROR, SKIP, code=1)
    assert result.failures == {"t::bad", "t.py"}
    assert result.skips == {"t::old"}


def test_a_run_with_no_passed_test_fails():
    for report in (_read(code=5), _read(SKIP), _read(XFAIL)):
        assert report.failures == {"no test passed"}


def test_a_bad_exit_code_with_no_failed_test_fails():
    assert _read(PASS, code=3).failures == {"pytest stopped with exit code 3"}


def test_a_skip_blocks_only_when_it_is_new():
    head = _read(PASS, SKIP)
    assert cc.blocking(head, _read(PASS, SKIP)) == frozenset()
    assert cc.blocking(head, _read(PASS)) == {"t::old"}
    assert cc.blocking(head, None) == {"t::old"}


def test_a_failure_that_is_on_main_still_blocks_and_says_so():
    head = _read(PASS, FAIL)
    assert cc.blocking(head, head) == {"t::bad"}
    assert "This change did not cause them" in cc.verdict(head, head)
    assert "- failed, also on main: `t::bad`" in cc.summary("c", "0" * 40, head, head)


def test_a_new_failure_is_named_as_new():
    head = _read(PASS, FAIL, ERROR)
    assert "This change breaks it" in cc.verdict(head, _read(PASS))
    assert "adds a new failure or a new skip" in cc.verdict(head, _read(PASS, FAIL))
    assert "not known" in cc.verdict(head, None)
    assert "- failed, new: `t.py`" in cc.summary("c", "0" * 40, head, _read(PASS, FAIL))


def test_a_new_skip_is_never_called_a_failure_of_main():
    head = _read(PASS, SKIP)
    # The test that skips now failed on main. This change did alter the result.
    failed_on_main = cc.Result(passed=1, failures=frozenset({"t::old"}))
    assert "adds a new failure or a new skip" in cc.verdict(head, failed_on_main)
    # main has another failure, and this change adds only the skip.
    assert "adds a new failure or a new skip" in cc.verdict(head, _read(PASS, FAIL))
    # main is clean, so the skip is the only problem.
    assert "This change breaks it" in cc.verdict(head, _read(PASS))


def test_the_workflow_runs_each_companion_as_a_hard_gate():
    text = (ROOT / ".github" / "workflows" / "companions.yml").read_text()
    job = yaml.safe_load(text)["jobs"]["companion"]
    assert sorted(job["strategy"]["matrix"]["companion"]) == sorted(cc.COMPANIONS)
    assert "continue-on-error" not in text
