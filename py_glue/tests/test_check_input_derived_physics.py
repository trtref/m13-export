"""Unit tests for ``tools/check_input_derived_physics.py`` — Rule #37 gate.

Contract:
  * An assignment of a physical-suffixed lvalue to a non-trivial literal
    is flagged (the founding `burnout_altitude_m = 50000.0` shape).
  * A `const`/`constexpr` *declaration* of a named constant is NOT flagged
    (those are the allowed universal-constant / envelope / coefficient
    categories — Rule #25 named constants).
  * Trivial literals (0, 1, -1, 2, 0.5) are not flagged.
  * A `==` comparison is not an assignment → not flagged.
  * `// allow-hardcoded-physics:` suppresses.
  * Default mode is advisory (exit 0 even with findings).

@req SR-RULE37-GATE-001
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[2]
_TOOL_PATH = _REPO_ROOT / "tools" / "check_input_derived_physics.py"


def _load_tool():
    spec = importlib.util.spec_from_file_location("_check_idphys", _TOOL_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("_check_idphys", mod)
    spec.loader.exec_module(mod)
    return mod


_tool = _load_tool()


def _scan(tmp_path: Path, src: str) -> list[dict]:
    p = tmp_path / "fixture.cpp"
    p.write_text(src, encoding="utf-8")
    return _tool.scan_file(p)


def test_founding_pattern_flagged(tmp_path):
    hits = _scan(tmp_path, "    d.burnout_altitude_m = 50000.0;\n")
    assert len(hits) == 1
    assert hits[0]["lvalue"] == "d.burnout_altitude_m"
    assert hits[0]["literal"] == "50000.0"


def test_bare_lvalue_flagged(tmp_path):
    hits = _scan(tmp_path, "    payload_mass_kg = 100.0;\n")
    assert len(hits) == 1
    assert hits[0]["lvalue"] == "payload_mass_kg"


def test_constexpr_declaration_not_flagged(tmp_path):
    # A named constant declaration is an allowed Rule #25 category.
    assert _scan(tmp_path, "constexpr double kBurnoutAlt_m = 50000.0;\n") == []


def test_double_declaration_not_flagged(tmp_path):
    assert _scan(tmp_path, "    double altitude_m = 50000.0;\n") == []


def test_trivial_literal_not_flagged(tmp_path):
    src = "    x.thrust_n = 0.0;\n    y.mass_kg = 1.0;\n    z.bias_rad = -1.0;\n"
    assert _scan(tmp_path, src) == []


def test_comparison_not_flagged(tmp_path):
    assert _scan(tmp_path, "    if (alt_m == 50000.0) trigger();\n") == []


def test_derived_rhs_not_flagged(tmp_path):
    # RHS is a computation, not a literal — correct derivation.
    assert _scan(tmp_path, "    d.burnout_altitude_m = v_burnout * t_burn;\n") == []


def test_waiver_suppresses(tmp_path):
    src = "    s.max_q_pa = 30000.0;  // allow-hardcoded-physics: design ceiling\n"
    assert _scan(tmp_path, src) == []


def test_default_mode_is_advisory(tmp_path, monkeypatch, capsys):
    # Even with findings, default (non-strict) returns 0.
    scope = tmp_path / "core_cpp" / "src" / "mission"
    scope.mkdir(parents=True)
    (scope / "x.cpp").write_text("    d.range_m = 12345.0;\n", encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["check_input_derived_physics.py", str(tmp_path)])
    assert _tool.main() == 0


def test_strict_mode_blocks(tmp_path, monkeypatch):
    scope = tmp_path / "core_cpp" / "src" / "mission"
    scope.mkdir(parents=True)
    (scope / "x.cpp").write_text("    d.range_m = 12345.0;\n", encoding="utf-8")
    monkeypatch.setattr(
        sys, "argv", ["check_input_derived_physics.py", "--strict", str(tmp_path)])
    assert _tool.main() == 1
