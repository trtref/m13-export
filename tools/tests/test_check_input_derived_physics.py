"""Rule #59 — unit tests for `tools/check_input_derived_physics.py`
(Rule #37 / J-R7.40.1).

The gate flags ASSIGNMENTS of a physical-suffixed lvalue (e.g.
`burnout_altitude_m`, `payload_mass_kg`) to a numeric literal in physics-
scope C++ code. The founding instance: `d.burnout_altitude_m = 50000.0` —
a value that MUST depend on the rocket / range / geometry, but was a
hardcoded literal.

The 5 mandatory test cases per Rule #59:
 1. negative — `payload_mass_kg = 100.0;` is detected.
 2. positive — `auto x = compute_x();` (no literal RHS) passes;
 `constexpr double kFoo_m = 1.5;` (declaration) is skipped;
 trivial literals (0, 1, 2, 0.5) are not flagged.
 3. waiver — `// allow-hardcoded-physics: <reason>` suppresses.
 4. edge — bench / tests / generated files skipped; non-cpp ignored.
 5. smoke — `scan_tree(REPO_ROOT)` runs without crashing on the real
 codebase; CLI returns documented exit codes.
"""
from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
GATE_PATH = REPO_ROOT / "tools" / "check_input_derived_physics.py"


def _load_gate():
 spec = importlib.util.spec_from_file_location("check_input_derived_physics", GATE_PATH)
 assert spec is not None and spec.loader is not None
 mod = importlib.util.module_from_spec(spec)
 sys.modules[spec.name] = mod
 spec.loader.exec_module(mod)
 return mod


@pytest.fixture()
def gate():
 return _load_gate()


# ---------------------------------------------------------------------------
# 1. Negative — physical-suffixed assignment to literal is flagged
# ---------------------------------------------------------------------------


def test_negative_burnout_altitude_hardcoded(tmp_path: Path, gate) -> None:
 """The founding instance: `d.burnout_altitude_m = 50000.0`."""
 f = tmp_path / "targeting.cpp"
 f.write_text(
 "void update(D& d) {\n"
 " d.burnout_altitude_m = 50000.0;\n"
 "}\n",
 encoding="utf-8",
 )
 hits = gate.scan_file(f)
 assert len(hits) == 1
 assert hits[0]["lvalue"] == "d.burnout_altitude_m"
 assert hits[0]["literal"] == "50000.0"


def test_negative_payload_mass_kg_hardcoded(tmp_path: Path, gate) -> None:
 f = tmp_path / "mass.cpp"
 f.write_text(" payload_mass_kg = 100.0;\n", encoding="utf-8")
 hits = gate.scan_file(f)
 assert len(hits) == 1
 assert hits[0]["lvalue"] == "payload_mass_kg"


def test_negative_pressure_pa_hardcoded(tmp_path: Path, gate) -> None:
 """`_pa` suffix is in PHYS_SUFFIXES."""
 f = tmp_path / "env.cpp"
 f.write_text(" inlet_pressure_pa = 101325.0;\n", encoding="utf-8")
 hits = gate.scan_file(f)
 assert len(hits) == 1
 assert hits[0]["lvalue"] == "inlet_pressure_pa"


# ---------------------------------------------------------------------------
# 2. Positive — declarations, function calls, trivial literals
# ---------------------------------------------------------------------------


def test_positive_declaration_skipped(tmp_path: Path, gate) -> None:
 """`constexpr double kFoo_m = 1.5;` is a declaration — NOT a run-time
 assignment to a derived quantity. The DECL_PREFIX_RE filter skips it."""
 f = tmp_path / "consts.cpp"
 f.write_text(
 "constexpr double kReferenceLength_m = 1.5;\n"
 "double design_max_q_pa = 50000.0;\n", # also a declaration
 encoding="utf-8",
 )
 assert gate.scan_file(f) == []


def test_positive_function_call_rhs_passes(tmp_path: Path, gate) -> None:
 """An assignment whose RHS is a CALL (not a literal) is the correct
 derivation pattern — not flagged."""
 f = tmp_path / "ok.cpp"
 f.write_text(
 " d.burnout_altitude_m = estimate_burnout(rocket, range);\n",
 encoding="utf-8",
 )
 assert gate.scan_file(f) == []


def test_positive_trivial_literals_skipped(tmp_path: Path, gate) -> None:
 """Trivial values (0, 1, -1, 2, 0.5) are universal sentinels — NEVER
 flagged regardless of context. They're in ALLOWED_LITERALS."""
 f = tmp_path / "trivial.cpp"
 f.write_text(
 " x_m = 0.0;\n"
 " y_kg = 1;\n"
 " z_s = -1;\n"
 " w_rad = 0.5;\n",
 encoding="utf-8",
 )
 assert gate.scan_file(f) == []


# ---------------------------------------------------------------------------
# 3. Waiver — `// allow-hardcoded-physics: <reason>` suppresses
# ---------------------------------------------------------------------------


def test_waiver_marker_suppresses_hit(tmp_path: Path, gate) -> None:
 f = tmp_path / "waived.cpp"
 f.write_text(
 " design_throat_area_m = 0.012; // allow-hardcoded-physics: MOCK_DEBT::xyz (J-R7.x)\n",
 encoding="utf-8",
 )
 assert gate.scan_file(f) == []


# ---------------------------------------------------------------------------
# 4. Edge — bench/tests/generated/non-cpp skipped; scope filter
# ---------------------------------------------------------------------------


def test_edge_test_path_filtered_in_scan_tree(gate) -> None:
 """`_is_test_or_bench` filters out test paths."""
 assert gate._is_test_or_bench(Path("core_cpp/src/nav/tests/foo.cpp"))
 assert gate._is_test_or_bench(Path("core_cpp/src/nav/bench/foo.cpp"))
 assert gate._is_test_or_bench(Path("core_cpp/src/nav/__tests__/foo.cpp"))
 assert gate._is_test_or_bench(Path("test_nav.cpp"))
 assert not gate._is_test_or_bench(Path("core_cpp/src/nav/ekf15.cpp"))


def test_edge_excluded_dirs_filtered(gate) -> None:
 """`_is_excluded` filters _deps, build*, .git, __pycache__, 6DOF_v4_pure."""
 assert gate._is_excluded(Path("a/_deps/foo.cpp"))
 assert gate._is_excluded(Path("a/build/foo.cpp"))
 assert gate._is_excluded(Path("a/build-arm/foo.cpp"))
 assert gate._is_excluded(Path("a/6DOF_v4_pure/foo.cpp"))
 assert not gate._is_excluded(Path("a/core_cpp/foo.cpp"))


def test_edge_empty_file_no_hits(tmp_path: Path, gate) -> None:
 f = tmp_path / "empty.cpp"
 f.write_text("", encoding="utf-8")
 assert gate.scan_file(f) == []


# ---------------------------------------------------------------------------
# 5. Smoke — live repo + CLI exit codes
# ---------------------------------------------------------------------------


def test_smoke_scan_tree_runs_on_live_repo(gate) -> None:
 """`scan_tree(REPO_ROOT)` produces a list (possibly empty, possibly
 some hits) without crashing."""
 hits = gate.scan_tree(REPO_ROOT)
 assert isinstance(hits, list)


def test_smoke_cli_report_mode_always_exits_zero() -> None:
 result = subprocess.run(
 [sys.executable, str(GATE_PATH), "--report", str(REPO_ROOT)],
 capture_output=True,
 text=True,
 cwd=str(REPO_ROOT),
 timeout=60,
 )
 assert result.returncode == 0


def test_smoke_cli_json_mode_emits_json() -> None:
 import json
 result = subprocess.run(
 [sys.executable, str(GATE_PATH), "--json", str(REPO_ROOT)],
 capture_output=True,
 text=True,
 cwd=str(REPO_ROOT),
 timeout=60,
 )
 assert result.returncode == 0
 payload = json.loads(result.stdout)
 assert isinstance(payload, list)
