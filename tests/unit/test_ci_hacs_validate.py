"""The HACS check tries again only after a failed read of hacs.json.

HACS gives 1 text for a hacs.json that it could not download and for one that is not
JSON. A new attempt after any other failure could hide a real error.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
_SPEC = importlib.util.spec_from_file_location(
    "hacs_validate", ROOT / "ci" / "hacs_validate.py"
)
hv = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(hv)

INFO = "::INFO:: <Validation topics> completed\n"
# The lines of a run that failed on a good hacs.json.
UNREADABLE = (
    "::ERROR:: <Validation hacsjson> failed:  The repository has an invalid "
    "'hacs.json' file (More info: https://hacs.xyz/docs/publish/include"
    "#check-hacs-manifest )\n"
    "::ERROR:: <Integration owner/repo> 1/10 checks failed\n"
)
WRONG_KEY = (
    "::ERROR:: <Validation hacsjson> failed:  extra keys not allowed @ data['x']. "
    "Got 1 (More info: https://hacs.xyz/docs/publish/include#check-hacs-manifest )\n"
)
NO_TOPICS = (
    "::ERROR:: <Validation topics> failed:  The repository has no valid topics "
    "(More info: https://hacs.xyz/docs/publish/include#check-repository )\n"
)
NOT_LOADED = "::ERROR:: Repository owner/repo not loaded properly in HACS.\n"

GOOD = '{"name": "Home Keeper"}'


@pytest.fixture
def run(tmp_path, monkeypatch):
    """Run ``main`` on a list of container results. Give the exit code and the waits."""

    def _run(results, manifest=GOOD):
        path = tmp_path / "hacs.json"
        path.write_text(manifest)
        waits = []
        left = list(results)
        monkeypatch.setattr(hv, "MANIFEST", path)
        monkeypatch.setattr(hv, "run_hacs", lambda: left.pop(0))
        monkeypatch.setattr(hv.time, "sleep", waits.append)
        code = hv.main()
        assert not left, "each result is used"
        return code, waits

    return _run


def test_a_pass_runs_once(run):
    assert run([(0, INFO)]) == (0, [])


def test_a_failed_read_runs_again_and_shows_no_error(run, capsys):
    assert run([(1, INFO + UNREADABLE), (0, INFO)]) == (0, [20])
    out = capsys.readouterr().out
    assert "::ERROR::" not in out
    assert "::WARNING:: <Validation hacsjson> failed" in out


def test_a_read_that_always_fails_is_an_error(run, capsys):
    assert run([(1, UNREADABLE)] * 3) == (1, [20, 60])
    assert "::ERROR:: <Validation hacsjson> failed" in capsys.readouterr().out


@pytest.mark.parametrize(
    "output",
    [WRONG_KEY, NO_TOPICS, UNREADABLE + NO_TOPICS, NOT_LOADED, ""],
    ids=["wrong key", "other check", "2 checks", "not loaded", "no output"],
)
def test_every_other_failure_ends_at_once(run, output):
    assert run([(1, output)]) == (1, [])


def test_a_different_failure_after_a_failed_read_ends_the_run(run):
    assert run([(1, UNREADABLE), (1, NO_TOPICS)]) == (1, [20])


@pytest.mark.parametrize("manifest", ['{"name": ', "", "[]", "\ufeff{}"])
def test_a_file_that_is_not_a_json_object_ends_at_once(run, manifest):
    assert run([(1, UNREADABLE)], manifest) == (1, [])


def test_a_missing_file_ends_at_once(tmp_path):
    assert not hv.is_failed_read(UNREADABLE, tmp_path / "hacs.json")


def test_the_token_is_not_in_the_command(monkeypatch):
    seen = {}

    def fake_run(command, **_):
        seen["command"] = command
        return hv.subprocess.CompletedProcess(command, 3, stdout="text")

    monkeypatch.setenv("GITHUB_EVENT_PATH", "/tmp/event.json")
    monkeypatch.setenv("INPUT_GITHUB_TOKEN", "secret-value")
    monkeypatch.setattr(hv.subprocess, "run", fake_run)
    assert hv.run_hacs() == (3, "text")
    assert "INPUT_GITHUB_TOKEN" in seen["command"]
    assert not any("secret-value" in part for part in seen["command"])
    assert seen["command"][-1] == hv.IMAGE


@pytest.mark.parametrize(
    ("workflow", "job"), [("hacs.yml", "hacs"), ("test.yml", "test")]
)
def test_the_workflows_run_the_script(workflow, job):
    text = (ROOT / ".github" / "workflows" / workflow).read_text(encoding="utf-8")
    assert "uses: hacs/action@" not in text
    steps = yaml.safe_load(text)["jobs"][job]["steps"]
    (step,) = [s for s in steps if "ci/hacs_validate.py" in s.get("run", "")]
    assert step["env"] == {
        "INPUT_CATEGORY": "integration",
        "INPUT_GITHUB_TOKEN": "${{ github.token }}",
    }
    assert "continue-on-error" not in step
