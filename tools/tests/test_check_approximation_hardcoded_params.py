"""J-R7.RULE72.1 — unit tests for `tools/check_approximation_hardcoded_params.py`.

Per Rule #59 (Test-the-Tester Discipline) every CI gate carries ≥ 5 unit
tests covering: negative (the gate catches the violation it advertises),
positive (legitimate input passes), edge (degenerate input handled
gracefully), exemption (waivers / allow-lists work), live-repo smoke.

This gate enforces Rule #72 (Approximation Regime Coverage Discipline) —
the converse of Rule #34. Every hardcoded ``/*<param>=*/<literal>`` inside
``core_cpp/src/design/*.cpp`` MUST be declared in the matching registry
entry's ``hardcoded_design_params`` block.
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
GATE_PATH = REPO_ROOT / "tools" / "check_approximation_hardcoded_params.py"


def _load_gate_module():
    """Import the gate as a module so we can call internal helpers from tests
    without spawning a subprocess. Gate state (REGISTRY / DESIGN_DIR / regex
    constants) is module-level so we patch them via monkeypatch."""
    spec = importlib.util.spec_from_file_location("gate72", GATE_PATH)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def gate():
    return _load_gate_module()


@pytest.fixture
def tmp_workspace(tmp_path, gate, monkeypatch):
    """Mirror the on-disk shape the gate expects: a `docs/system/` dir + a
    `core_cpp/src/design/` dir. Each test populates the registry + cpp
    files; the gate's module-level path constants are patched to use
    repo-relative paths that resolve against the test's tmp_path cwd."""
    (tmp_path / "docs" / "system").mkdir(parents=True)
    (tmp_path / "core_cpp" / "src" / "design").mkdir(parents=True)
    # IMPORTANT: keep paths RELATIVE so the gate's printed file paths
    # match the live-repo format ("core_cpp/src/design/x.cpp"), and so
    # `entries_by_source` keys match what the gate sees in the cpp glob.
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        gate, "REGISTRY", Path("docs/system/APPROXIMATION_REGISTRY.yaml")
    )
    monkeypatch.setattr(gate, "DESIGN_DIR", Path("core_cpp/src/design"))
    monkeypatch.setattr(gate, "HELPER_ONLY_FILES", set())
    return {
        "root":     tmp_path,
        "registry": tmp_path / "docs" / "system" / "APPROXIMATION_REGISTRY.yaml",
        "design":   tmp_path / "core_cpp" / "src" / "design",
    }


# ---------------------------------------------------------------------------
# Test 1 — NEGATIVE: an undeclared hardcoded param raises a violation.
# ---------------------------------------------------------------------------
def test_undeclared_hardcoded_param_fails(tmp_workspace, gate, capsys):
    """The headline SG-8 scenario: a `/*mach=*/0.3` literal inside a design
    solver whose registry entry doesn't list it MUST trigger a violation."""
    (tmp_workspace["design"] / "static_margin.cpp").write_text(
        '#include "x.hpp"\n'
        'void f() { wing_contribution(spec.wing, /*mach=*/0.3, d); }\n',
        encoding="utf-8",
    )
    tmp_workspace["registry"].write_text(
        "approximations:\n"
        "  - id: static_margin_barrowman\n"
        "    approx_source: core_cpp/src/design/static_margin.cpp::compute_static_margin\n"
        "    truth_source: foo\n"
        "    declared_error_budget_pct: 15\n"
        "    integrator: none\n"
        "    applicable_regimes: [x]\n"
        "    consumers: [x]\n"
        "    decision_class: advisory_only\n"
        "    parity_test: null\n"
        "    convergence_test: null\n"
        # NO hardcoded_design_params block — the SG-8 pre-fix state.
        "    notes: pre-fix\n",
        encoding="utf-8",
    )
    rc = gate.main([])
    assert rc == 1
    err = capsys.readouterr().err
    assert "hardcoded /*mach=*/0.3" in err
    assert "static_margin_barrowman" in err
    assert "Rule #72" in err


# ---------------------------------------------------------------------------
# Test 2 — POSITIVE: declared hardcoded param passes.
# ---------------------------------------------------------------------------
def test_declared_hardcoded_param_passes(tmp_workspace, gate, capsys):
    """When the registry entry's `hardcoded_design_params` mentions the
    param name, the gate accepts the literal."""
    (tmp_workspace["design"] / "static_margin.cpp").write_text(
        'void f() { wing(/*mach=*/0.3, d); }\n', encoding="utf-8"
    )
    tmp_workspace["registry"].write_text(
        "approximations:\n"
        "  - id: static_margin_barrowman\n"
        "    approx_source: core_cpp/src/design/static_margin.cpp::compute_static_margin\n"
        "    truth_source: foo\n"
        "    declared_error_budget_pct: 15\n"
        "    integrator: none\n"
        "    applicable_regimes: [x]\n"
        "    consumers: [x]\n"
        "    decision_class: advisory_only\n"
        "    parity_test: null\n"
        "    convergence_test: null\n"
        "    hardcoded_design_params:\n"
        "      - param: wing Mach baseline (kDefaultDesignTimeMach = 0.3)\n"
        "        location: compute_static_margin default arg\n"
        "        valid_regime: Mach 0.25-0.4\n"
        "        outside_regime_behavior: pass Mach to overload\n",
        encoding="utf-8",
    )
    rc = gate.main([])
    assert rc == 0, capsys.readouterr().err
    out = capsys.readouterr().out
    assert "OK" in out
    assert "1 hardcoded literal" in out


# ---------------------------------------------------------------------------
# Test 3 — SCHEMA: a declared item missing required fields fails.
# ---------------------------------------------------------------------------
def test_param_block_missing_field_fails(tmp_workspace, gate, capsys):
    """The hardcoded_design_params items themselves must be schema-complete
    (param + location + valid_regime + outside_regime_behavior)."""
    (tmp_workspace["design"] / "x.cpp").write_text(
        'void f() { g(/*foo=*/1.0); }\n', encoding="utf-8"
    )
    tmp_workspace["registry"].write_text(
        "approximations:\n"
        "  - id: x\n"
        "    approx_source: core_cpp/src/design/x.cpp::g\n"
        "    truth_source: y\n"
        "    declared_error_budget_pct: 10\n"
        "    integrator: none\n"
        "    applicable_regimes: [a]\n"
        "    consumers: [a]\n"
        "    decision_class: advisory_only\n"
        "    parity_test: null\n"
        "    convergence_test: null\n"
        "    hardcoded_design_params:\n"
        "      - param: foo\n"
        # missing location / valid_regime / outside_regime_behavior
        "        location: somewhere\n",
        encoding="utf-8",
    )
    rc = gate.main([])
    assert rc == 1
    err = capsys.readouterr().err
    assert "missing fields" in err
    assert "valid_regime" in err
    assert "outside_regime_behavior" in err


# ---------------------------------------------------------------------------
# Test 4 — WAIVER: `hardcoded_design_params_waiver` skips the per-entry req.
# ---------------------------------------------------------------------------
def test_waiver_skips_param_requirement(tmp_workspace, gate, capsys):
    """An entry that documents `hardcoded_design_params_waiver: <reason>`
    is exempted from the per-param requirement — for solvers whose only
    hardcoded literals are dimensional constants, not regime knobs."""
    (tmp_workspace["design"] / "x.cpp").write_text(
        'void f() { g(/*radius=*/6371000.0); }\n', encoding="utf-8"
    )
    tmp_workspace["registry"].write_text(
        "approximations:\n"
        "  - id: x\n"
        "    approx_source: core_cpp/src/design/x.cpp::g\n"
        "    truth_source: y\n"
        "    declared_error_budget_pct: 10\n"
        "    integrator: none\n"
        "    applicable_regimes: [a]\n"
        "    consumers: [a]\n"
        "    decision_class: advisory_only\n"
        "    parity_test: null\n"
        "    convergence_test: null\n"
        '    hardcoded_design_params_waiver: "Earth radius is a constant, not a regime knob"\n',
        encoding="utf-8",
    )
    rc = gate.main([])
    assert rc == 0, capsys.readouterr().err


# ---------------------------------------------------------------------------
# Test 5 — EXEMPTION: HELPER_ONLY_FILES allow-list skips a helper file.
# ---------------------------------------------------------------------------
def test_helper_only_file_is_exempted(tmp_workspace, gate, capsys, monkeypatch):
    """Pure helper files (no top-level operator-facing approximation, just
    primitives consumed by other solvers) can be listed in
    HELPER_ONLY_FILES to skip the per-file requirement."""
    (tmp_workspace["design"] / "helper.cpp").write_text(
        'void f() { g(/*foo=*/0.5); }\n', encoding="utf-8"
    )
    tmp_workspace["registry"].write_text("approximations: []\n", encoding="utf-8")
    # No matching registry entry — would normally fail check #1.
    monkeypatch.setattr(
        gate, "HELPER_ONLY_FILES",
        {"core_cpp/src/design/helper.cpp"},
    )
    rc = gate.main([])
    assert rc == 0


# ---------------------------------------------------------------------------
# Test 6 — EDGE: a file with no hardcoded params doesn't error.
# ---------------------------------------------------------------------------
def test_no_hardcoded_params_is_silent_ok(tmp_workspace, gate, capsys):
    """A design file with no `/*<param>=*/<literal>` patterns simply has
    nothing to check (it's free to live in the registry without a
    `hardcoded_design_params` block)."""
    (tmp_workspace["design"] / "x.cpp").write_text(
        'void f() { g(1.0, 2.0); }\n', encoding="utf-8"
    )
    tmp_workspace["registry"].write_text("approximations: []\n", encoding="utf-8")
    rc = gate.main([])
    assert rc == 0
    out = capsys.readouterr().out
    assert "0 hardcoded literal" in out


# ---------------------------------------------------------------------------
# Test 7 — REGEX: the param-detector matches a real-world variant.
# ---------------------------------------------------------------------------
def test_regex_matches_real_world_call(gate):
    """Sanity-check that the regex catches the canonical JIHAD comment
    style across whitespace + signed values."""
    hits = list(gate._HARDCODED_PARAM_RE.finditer(
        "  wing(spec.wing, /*mach=*/0.3, d_ref);"
    ))
    assert len(hits) == 1
    assert hits[0].group(1) == "mach"
    assert hits[0].group(2) == "0.3"

    hits = list(gate._HARDCODED_PARAM_RE.finditer(
        "  f(/*alpha_deg=*/ -1.5, /*beta=*/2);"
    ))
    assert len(hits) == 2


# ---------------------------------------------------------------------------
# Test 8 — LIVE-REPO SMOKE: the gate succeeds on the real repo state.
# ---------------------------------------------------------------------------
def test_live_repo_passes(gate):
    """Essential Rule #59 smoke test: the gate MUST exit 0 against the
    real repo state (the SG-8 fix declared every existing hardcoded
    param in J-R7.RULE72.1)."""
    # Reload the gate module so its REGISTRY/DESIGN_DIR constants point
    # at the real repo (any prior fixture monkeypatching is scoped to
    # that test's monkeypatch fixture and reverted by now).
    real_gate = _load_gate_module()
    import os
    old_cwd = os.getcwd()
    try:
        os.chdir(REPO_ROOT)
        rc = real_gate.main([])
    finally:
        os.chdir(old_cwd)
    assert rc == 0
