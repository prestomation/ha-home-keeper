"""Infinite bounds in a schema break after a warm-up count of calls.

Home Assistant 2026.10 and later use probatio as the schema library. After a warm-up
count of calls (30 to 50), probatio compiles a schema into generated code. For
``vol.Range(min=-math.inf, max=math.inf)`` that code writes the bare name ``inf``, so
each later call fails with ``NameError`` until Home Assistant restarts. This hit
``adjust_part_stock``. Older Home Assistant (2026.1.x uses voluptuous 0.15) has no
generated code and is not affected.
"""

from __future__ import annotations

import ast
import math
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

pytest.importorskip("voluptuous")
import voluptuous as vol

_COMPONENT = Path(__file__).resolve().parents[2] / "custom_components" / "home_keeper"
# Past every warm-up count of the library.
CALLS = 150


def _validator() -> Any:
    from importlib.util import module_from_spec, spec_from_file_location

    spec = spec_from_file_location(
        "hk_schema_validators", _COMPONENT / "schema_validators.py"
    )
    assert spec and spec.loader
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.finite_float


def _delta_schema(path: str) -> vol.Schema:
    """Build the real schema that holds ``delta`` from the source of ``path``.

    The modules import Home Assistant, so the unit tier reads the dict from the
    source and builds it with the real library.
    """
    source = (_COMPONENT / path).read_text()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Dict) and any(
            isinstance(key, ast.Call)
            and ast.get_source_segment(source, key.args[0]) == '"delta"'
            for key in node.keys
        ):
            segment = ast.get_source_segment(source, node)
            assert segment
            names = {
                "vol": vol,
                "cv": SimpleNamespace(string=str),
                "math": math,
                "finite_float": _validator(),
            }
            return vol.Schema(eval(segment, names))
    raise AssertionError(f"no delta schema in {path}")


@pytest.mark.parametrize(
    ("path", "extra"),
    [
        pytest.param("__init__.py", {}, id="service"),
        pytest.param(
            "websocket_api.py",
            {"type": "home_keeper/adjust_part_stock"},
            id="websocket",
        ),
    ],
)
def test_adjust_part_stock_schema_keeps_working_after_warm_up(
    path: str, extra: dict[str, str]
) -> None:
    """Kills: an infinite Range bound that fails from call 31 to 50 onward."""
    schema = _delta_schema(path)
    for i in range(CALLS):
        delta = 1 if i % 2 else "0.33"
        out = schema({"asset_id": "a", "part_id": "p", "delta": delta, **extra})
        assert out["delta"] == (1.0 if i % 2 else 0.33)
    for bad in ("nan", "inf", "-inf"):
        with pytest.raises(vol.Invalid):
            schema({"asset_id": "a", "part_id": "p", "delta": bad, **extra})


def test_finite_float_accepts_finite_numbers() -> None:
    finite_float = _validator()
    assert finite_float(1) == 1.0
    assert finite_float("-0.33") == -0.33
    assert finite_float(0) == 0.0
    assert finite_float(1e308) == 1e308


@pytest.mark.parametrize(
    ("value", "message"),
    [
        (math.nan, "value must be higher than -inf"),
        ("nan", "value must be higher than -inf"),
        (-math.inf, "value must be higher than -inf"),
        ("-inf", "value must be higher than -inf"),
        (math.inf, "value must be lower than inf"),
        ("inf", "value must be lower than inf"),
    ],
)
def test_finite_float_refuses_nan_and_infinities(value: Any, message: str) -> None:
    """Kills: dropping the NaN or infinity check (B05-5)."""
    with pytest.raises(vol.RangeInvalid, match=message):
        _validator()(value)
    # Through a schema, past the warm-up count of the library.
    schema = vol.Schema(_validator())
    for _ in range(CALLS):
        with pytest.raises(vol.Invalid, match=message):
            schema(value)


@pytest.mark.parametrize("value", ["abc", None, [], {}])
def test_finite_float_refuses_non_numbers(value: Any) -> None:
    with pytest.raises(vol.CoerceInvalid, match="expected float"):
        _validator()(value)


def _is_non_finite(node: ast.AST) -> bool:
    """True for math.inf, math.nan, -math.inf and float("inf"/"nan"/"-inf")."""
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
        return _is_non_finite(node.operand)
    if isinstance(node, ast.Attribute) and node.attr in {"inf", "nan"}:
        return True
    if isinstance(node, ast.Name) and node.id in {"inf", "nan"}:
        return True
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "float"
        and len(node.args) == 1
        and isinstance(node.args[0], ast.Constant)
        and str(node.args[0].value).lower().lstrip("+-") in {"inf", "infinity", "nan"}
    )


def _non_finite_schema_args(source: str) -> list[int]:
    lines = []
    for node in ast.walk(ast.parse(source)):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id in {"vol", "cv"}
        ):
            args = [*node.args, *(k.value for k in node.keywords)]
            if any(_is_non_finite(a) for a in args):
                lines.append(node.lineno)
    return lines


def test_guard_finds_an_infinite_bound() -> None:
    """Kills: a guard that cannot see the pattern, so the scan passes for nothing."""
    bad = "vol.Range(min=-math.inf, max=math.inf, min_included=False)"
    assert _non_finite_schema_args(bad) == [1]
    assert _non_finite_schema_args('vol.Range(max=float("inf"))') == [1]
    assert _non_finite_schema_args("vol.Range(min=1, max=10)") == []


def test_no_schema_has_an_infinite_bound() -> None:
    """Kills: an infinite or NaN bound in any schema (probatio fails on it)."""
    found = {
        path.name: lines
        for path in sorted(_COMPONENT.glob("*.py"))
        if (lines := _non_finite_schema_args(path.read_text()))
    }
    assert not found, f"use finite_float, not an infinite bound: {found}"
