# SPDX-License-Identifier: Apache-2.0
"""Contract tests for ``tools/check_integer_operators.py`` (Rule #43).

Pins the SHAPE of the JSF-AV §4.21 AV 162-167 integer-operator gate.
NOTE: Primary enforcement is compiler flags; this gate is a secondary
pattern-based catch.

@req J-R7.44.x (Rule #43 — Integer Operator Safety)
@req Rule #11 (Session Closure — gates that already exist cannot regress)
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest
import yaml

_REPO_ROOT = Path(__file__).resolve().parents[2]
_TOOLS = _REPO_ROOT / "tools"


def _load_tool(name: str):
    path = _TOOLS / f"{name}.py"
    mod_name = f"_test_{name}"
    spec = importlib.util.spec_from_file_location(mod_name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod  # required by dataclass under Py3.10
    spec.loader.exec_module(mod)
    return mod


gate = _load_tool("check_integer_operators")


def _write_allow_list(repo: Path, entries: list[dict] | None = None) -> Path:
    sys_dir = repo / "docs" / "system"
    sys_dir.mkdir(parents=True, exist_ok=True)
    path = sys_dir / "INTEGER_OPS_ALLOW_LIST.yaml"
    payload = {"schema_version": 1, "allow_list": entries or []}
    path.write_text(yaml.safe_dump(payload), encoding="utf-8")
    return path


def _write_cpp(repo: Path, rel: str, content: str) -> Path:
    p = repo / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")
    return p


def test_vacuous_pass_when_scope_empty(tmp_path: Path):
    _write_allow_list(tmp_path)
    hits = gate.scan(tmp_path, gate.load_allow_list(tmp_path))
    assert hits == []


def test_fail_on_unary_minus_uint32(tmp_path: Path):
    """-static_cast<uint32_t>(x) is flagged (AV 165)."""
    _write_allow_list(tmp_path)
    _write_cpp(tmp_path, "core_cpp/src/nav/x.cpp",
               'void f(int v) {\n'
               '  auto neg = -static_cast<uint32_t>(v);\n'
               '}\n')
    hits = gate.scan(tmp_path, gate.load_allow_list(tmp_path))
    assert any(h.kind == "unary_minus_unsigned" for h in hits)


def test_skip_unary_minus_int32(tmp_path: Path):
    """-static_cast<int32_t>(x) is NOT flagged — signed."""
    _write_allow_list(tmp_path)
    _write_cpp(tmp_path, "core_cpp/src/nav/x.cpp",
               'void f(uint32_t v) {\n'
               '  auto neg = -static_cast<int32_t>(v);\n'
               '}\n')
    hits = gate.scan(tmp_path, gate.load_allow_list(tmp_path))
    assert hits == []


def test_allow_list_broad_scope_covers_protocols(tmp_path: Path):
    """Files under embedded/protocols/ are covered by broad scope entry."""
    _write_allow_list(tmp_path, [
        {
            "id": "protocol-shifts",
            "scope": "embedded/protocols/",
            "pattern": "shift",
            "permanent": True,
            "justification": "test",
        },
    ])
    _write_cpp(tmp_path, "embedded/protocols/x.cpp",
               'void f(uint32_t v) {\n'
               '  auto neg = -static_cast<uint32_t>(v);\n'
               '}\n')
    hits = gate.scan(tmp_path, gate.load_allow_list(tmp_path))
    assert hits == []  # broad scope coverage


def test_allow_list_rejects_missing_permanent_and_remove(tmp_path: Path):
    _write_allow_list(tmp_path, [
        {
            "id": "broken",
            "scope": "embedded/foo/",
            "pattern": "anything",
            "justification": "missing both",
        },
    ])
    with pytest.raises(SystemExit) as exc_info:
        gate.load_allow_list(tmp_path)
    assert exc_info.value.code == 2


def test_skip_marker_lines(tmp_path: Path):
    """Lines containing // allow-int-op or static_assert are skipped."""
    _write_allow_list(tmp_path)
    _write_cpp(tmp_path, "core_cpp/src/nav/x.cpp",
               'void f(int v) {\n'
               '  auto neg = -static_cast<uint32_t>(v);  // allow-int-op: test case\n'
               '}\n')
    hits = gate.scan(tmp_path, gate.load_allow_list(tmp_path))
    assert hits == []


def test_smoke_live_repository_gate_passes():
    hits = gate.scan(_REPO_ROOT, gate.load_allow_list(_REPO_ROOT))
    assert hits == []
