"""Drift guard: the panel's copy of the upload ceiling must match ``const.py``.

The panel refuses an oversized file *before* uploading it (so a 30 MB pick fails
instantly instead of after a long transfer), which means it needs the byte ceiling
client-side. TypeScript can't import a Python constant, so
``frontend/src/limits.ts`` mirrors ``MAX_DOCUMENT_BYTES`` — and this test fails the
build if the two ever disagree, which would otherwise show up as the panel happily
accepting a file the backend then rejects with a 413 (or vice versa).

Pure file reading: no Home Assistant, no frontend toolchain, runs under a bare
``pytest tests/unit``.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[2]
_COMPONENT = _ROOT / "custom_components" / "home_keeper"
_CONST_PY = _COMPONENT / "const.py"
_LIMITS_TS = _COMPONENT / "frontend" / "src" / "limits.ts"

# Only integer arithmetic is allowed on the right-hand side, so the values below can be
# evaluated without executing arbitrary code from either source file.
_ARITHMETIC_ONLY = re.compile(r"^[\d\s*+]+$")


def _eval_arithmetic(expr: str, *, source: str) -> int:
    """Evaluate a whitespace/digit/``*``/``+`` expression like ``25 * 1024 * 1024``.

    ``ast.literal_eval`` can't be used — that's a ``BinOp``, not a literal — so the
    expression is pattern-checked first and then evaluated in an empty namespace.
    """
    assert _ARITHMETIC_ONLY.match(expr), f"{source}: unexpected expression {expr!r}"
    value = eval(expr, {"__builtins__": {}}, {})
    assert isinstance(value, int), f"{source}: {expr!r} is not an int"
    return value


def _python_limit(name: str = "MAX_DOCUMENT_BYTES") -> int:
    match = re.search(rf"^{name}\s*=\s*(.+)$", _CONST_PY.read_text("utf-8"), re.M)
    assert match, f"{name} not found in const.py"
    return _eval_arithmetic(match.group(1).strip(), source="const.py")


def _typescript_limit(name: str = "MAX_DOCUMENT_BYTES") -> int:
    match = re.search(
        rf"^export const {name}\s*=\s*(.+);$",
        _LIMITS_TS.read_text("utf-8"),
        re.M,
    )
    assert match, f"{name} not exported from frontend/src/limits.ts"
    return _eval_arithmetic(match.group(1).strip(), source="limits.ts")


def test_panel_upload_limit_matches_backend() -> None:
    """limits.ts and const.py must agree, or the panel's pre-check lies to the user."""
    assert _typescript_limit() == _python_limit(), (
        "frontend/src/limits.ts MAX_DOCUMENT_BYTES has drifted from const.py — "
        "update both together."
    )


def test_panel_task_photo_limits_match_backend() -> None:
    """The photo size and count the panel checks are the ones the backend enforces."""
    for name in ("MAX_TASK_PHOTO_BYTES", "MAX_TASK_PHOTOS"):
        assert _typescript_limit(name) == _python_limit(name), (
            f"frontend/src/limits.ts {name} has drifted from const.py"
        )
    assert _python_limit("MAX_TASK_PHOTO_BYTES") % (1024 * 1024) == 0


def test_panel_bundle_limit_matches_backend() -> None:
    """The panel refuses a bundle over the size that the upload view takes."""
    assert _typescript_limit("MAX_BUNDLE_BYTES") == _python_limit("MAX_BUNDLE_BYTES"), (
        "frontend/src/limits.ts MAX_BUNDLE_BYTES has drifted from const.py"
    )
    assert _python_limit("MAX_BUNDLE_BYTES") % (1024 * 1024) == 0


def test_upload_limit_is_a_whole_number_of_megabytes() -> None:
    """The limit is rendered as '{mb} MB' in both the backend error (strings.json
    ``file_too_large``) and the panel's pre-check message, so a fractional value would
    round to a number that doesn't match what's actually enforced."""
    assert _python_limit() % (1024 * 1024) == 0


# ── The websocket ceiling ────────────────────────────────────────────────────
#
# Found by pasting a 5 MB document into the panel: Home Assistant closed the
# connection ("Decompressed message exceeds size limit 4194304") and the card showed
# a generic failure, because ``MAX_IMPORT_BYTES`` had been written on the assumption
# that 8 MiB "stays under Home Assistant's own websocket message limit". It is twice
# that limit. These tests pin the correction so it cannot be assumed back.


def test_the_service_ceiling_is_mirrored_too() -> None:
    """The panel names the service's ceiling in its refusal message, so it holds that
    number as well and it has to be the backend's."""
    assert _typescript_limit("MAX_IMPORT_BYTES") == _python_limit("MAX_IMPORT_BYTES")


def test_panel_websocket_limit_matches_backend() -> None:
    """The panel refuses the send, so its number has to be the backend's number."""
    assert _typescript_limit("MAX_IMPORT_WS_BYTES") == _python_limit(
        "MAX_IMPORT_WS_BYTES"
    ), (
        "frontend/src/limits.ts MAX_IMPORT_WS_BYTES has drifted from const.py — "
        "update both together."
    )


def test_the_websocket_ceiling_is_aiohttps_own_default() -> None:
    """4 MiB, because Home Assistant builds its ``WebSocketResponse`` without passing
    ``max_msg_size``. If Home Assistant ever passes one, this is the test that should
    fail and send somebody to read the new value rather than guess it."""
    assert _python_limit("MAX_IMPORT_WS_BYTES") == 4 * 1024 * 1024


def test_the_panel_ceiling_is_below_the_services_ceiling() -> None:
    """The two are different on purpose: a document between them imports through
    ``home_keeper.import_data`` and cannot be pasted into the panel. An edit that made
    the panel's the larger of the two would restore the dropped connection."""
    assert _python_limit("MAX_IMPORT_WS_BYTES") < _python_limit("MAX_IMPORT_BYTES")


def test_both_import_ceilings_are_whole_megabytes() -> None:
    """Both are rendered as a whole number of MB in a message, so a fractional value
    would round to a number that is not the one enforced."""
    for name in ("MAX_IMPORT_BYTES", "MAX_IMPORT_WS_BYTES"):
        assert _python_limit(name) % (1024 * 1024) == 0, name


# ── The one-off retention ceiling (B19-1) ────────────────────────────────────


def test_b19_1_panel_retention_ceiling_matches_backend() -> None:
    """The General card's number box stops where the backend clamps."""
    assert _typescript_limit("MAX_ONE_OFF_RETENTION_DAYS") == _python_limit(
        "MAX_ONE_OFF_RETENTION_DAYS"
    )


def test_b19_1_every_write_path_names_the_retention_ceiling() -> None:
    """The service schema, the options flow and the service UI selector agree."""
    ceiling = _python_limit("MAX_ONE_OFF_RETENTION_DAYS")
    init_py = (_COMPONENT / "__init__.py").read_text("utf-8")
    assert "vol.Range(min=0, max=MAX_ONE_OFF_RETENTION_DAYS)" in init_py
    flow_py = (_COMPONENT / "config_flow.py").read_text("utf-8")
    assert "max=MAX_ONE_OFF_RETENTION_DAYS" in flow_py
    services = (_COMPONENT / "services.yaml").read_text("utf-8")
    block = services.split("    one_off_retention_days:", 1)[1].split(
        "\n    shopping", 1
    )[0]
    assert f"max: {ceiling}" in block


# ── The limits of a checklist (#658) ─────────────────────────────────────────


@pytest.mark.parametrize("name", ["MAX_TASK_STEPS", "MAX_STEP_TEXT_LEN"])
def test_the_step_editor_stops_where_the_backend_refuses(name: str) -> None:
    assert _typescript_limit(name) == _python_limit(name)
