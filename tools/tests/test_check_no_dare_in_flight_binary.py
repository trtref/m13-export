"""Rule #59 — unit tests for `tools/check_no_dare_in_flight_binary.py`
(Rule #6 / J-R7.3.4b).

The gate runs `nm -C` on `libjihad_core_flight.a` and asserts the binary-level
boundary the Rule #6 source-set split established: `load_from_table` MUST be
present, while every DARE kernel/wrapper and DARE-backed LQR factory MUST be
absent. `noexcept` does not make online synthesis flight-safe.

The 5 mandatory test cases per Rule #59:
 1. negative — a leaked forbidden symbol fails `check_gate`.
 2. positive — a symbol list with required-present + zero-forbidden passes.
 3. allow-list — the allow / forbid lists are the source of truth (the
 gate has no per-file waiver; the rationale is in AGENTS.md Rule #6).
 4. edge — missing required symbol fails; nm not on PATH errors clearly.
 5. smoke — `discover_flight_library()` skips gracefully when no build is
 present (so the test runs even on a fresh checkout).
"""
from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
GATE_PATH = REPO_ROOT / "tools" / "check_no_dare_in_flight_binary.py"


def _load_gate():
 spec = importlib.util.spec_from_file_location("check_no_dare_in_flight_binary", GATE_PATH)
 assert spec is not None and spec.loader is not None
 mod = importlib.util.module_from_spec(spec)
 sys.modules[spec.name] = mod
 spec.loader.exec_module(mod)
 return mod


@pytest.fixture()
def gate():
 return _load_gate()


def _fake_nm_script(tmp_path: Path, symbols: list[str]) -> Path:
 """Build a fake `nm` executable that prints the supplied symbols, in the
 `<addr> <type> <symbol>` format that real nm emits."""
 fake = tmp_path / "fake-nm"
 # Emit a shell script that ignores its args and prints the symbols.
 lines = [f"0000 T {s}" for s in symbols]
 content = (
 "#!/bin/sh\n"
 # Print every symbol — args are ignored.
 + "cat <<'EOF'\n"
 + "\n".join(lines) + "\n"
 + "EOF\n"
 )
 fake.write_text(content, encoding="utf-8")
 fake.chmod(0o755)
 return fake


# ---------------------------------------------------------------------------
# 1. Negative — leaked forbidden symbol fails the gate
# ---------------------------------------------------------------------------


def test_negative_leaked_forbidden_symbol_fails(tmp_path: Path, gate) -> None:
 """A library containing `solve_dare` (the throwing DARE wrapper) fails
 the gate even if every allowed symbol is also present."""
 # Build a fake library file (the gate just passes it to nm).
 fake_lib = tmp_path / "libjihad_core_flight.a"
 fake_lib.write_text("", encoding="utf-8")
 symbols = list(gate.ALLOWED_PRESENT_FLIGHT) + [
 "jihad::math::solve_dare(...)" # leaked throwing wrapper
 ]
 nm_bin = _fake_nm_script(tmp_path, symbols)

 result = gate.check_gate(fake_lib, str(nm_bin))
 assert result.passed is False
 assert len(result.forbidden_leaked) >= 1
 assert any("solve_dare" in pat for pat, _ in result.forbidden_leaked)


# ---------------------------------------------------------------------------
# 2. Positive — every required present, zero forbidden = pass
# ---------------------------------------------------------------------------


def test_positive_clean_library_passes(tmp_path: Path, gate) -> None:
 """A library with every `ALLOWED_PRESENT_FLIGHT` symbol + zero leaks
 passes the gate cleanly."""
 fake_lib = tmp_path / "libjihad_core_flight.a"
 fake_lib.write_text("", encoding="utf-8")
 nm_bin = _fake_nm_script(tmp_path, list(gate.ALLOWED_PRESENT_FLIGHT))

 result = gate.check_gate(fake_lib, str(nm_bin))
 assert result.passed is True
 assert len(result.allowed_found) == len(gate.ALLOWED_PRESENT_FLIGHT)
 assert result.forbidden_leaked == []


# ---------------------------------------------------------------------------
# 3. Allow-list — the symbol contract is the source of truth
# ---------------------------------------------------------------------------


def test_allow_list_symbol_contracts_are_stable(gate) -> None:
 """The gate's contract is the two lists. They define the binary boundary
 the J-R7.3.4b split established; any unintended drift here is the same
 class as the original F-class founding bug. Pin both lists' membership."""
 assert "jihad::gnc::LqrController::load_from_table" in gate.ALLOWED_PRESENT_FLIGHT

 assert "jihad::math::try_solve_dare" in gate.FORBIDDEN_IN_FLIGHT
 assert "jihad::math::dare_status_name" in gate.FORBIDDEN_IN_FLIGHT
 assert "jihad::math::solve_dare(" in gate.FORBIDDEN_IN_FLIGHT
 assert "jihad::gnc::LqrController::try_from_params" in gate.FORBIDDEN_IN_FLIGHT
 assert "jihad::gnc::LqrController::recompute_gain" in gate.FORBIDDEN_IN_FLIGHT
 assert "jihad::design::design_lqg_ltr" in gate.FORBIDDEN_IN_FLIGHT


# ---------------------------------------------------------------------------
# 4. Edge — missing required symbol, nm not found
# ---------------------------------------------------------------------------


def test_edge_missing_required_symbol_fails(tmp_path: Path, gate) -> None:
 """A library missing `load_from_table` (the required flight factory)
 fails the gate even if zero forbidden symbols are present."""
 fake_lib = tmp_path / "libjihad_core_flight.a"
 fake_lib.write_text("", encoding="utf-8")
 partial: list[str] = []
 nm_bin = _fake_nm_script(tmp_path, partial)

 result = gate.check_gate(fake_lib, str(nm_bin))
 assert result.passed is False
 assert any("load_from_table" in p for p in result.allowed_missing)


def test_negative_noexcept_dare_kernel_is_still_forbidden(
 tmp_path: Path, gate
) -> None:
 """A `try_solve_dare` definition is a flight leak despite noexcept."""
 fake_lib = tmp_path / "libjihad_core_flight.a"
 fake_lib.write_text("", encoding="utf-8")
 symbols = list(gate.ALLOWED_PRESENT_FLIGHT) + [
     "jihad::math::try_solve_dare(...)"
 ]
 nm_bin = _fake_nm_script(tmp_path, symbols)
 result = gate.check_gate(fake_lib, str(nm_bin))
 assert result.passed is False
 assert any("try_solve_dare" in pat for pat, _ in result.forbidden_leaked)


def test_edge_nm_binary_missing_raises_runtime_error(tmp_path: Path, gate) -> None:
 """A non-existent nm binary path errors via `RuntimeError` (NOT a silent
 fallback — Rule #13 fail-loud)."""
 fake_lib = tmp_path / "libjihad_core_flight.a"
 fake_lib.write_text("", encoding="utf-8")
 with pytest.raises(RuntimeError): gate.dump_symbols(fake_lib, "nonexistent-nm-binary-12345")


# ---------------------------------------------------------------------------
# 5. Smoke — discover + CLI graceful when no build is present
# ---------------------------------------------------------------------------


def _safe_discover(gate_mod) -> tuple[Path | None, str | None]:
 """Wrap `discover_flight_library` to return (path|None, err|None) so the
 test can assert without using nested try/except blocks (which the editor
 tooling collapses indent for)."""
 try: return (gate_mod.discover_flight_library(), None)
 except FileNotFoundError as exc: return (None, str(exc))


def test_smoke_discover_or_skip_gracefully() -> None:
 """`discover_flight_library` either returns a build artefact or raises
 `FileNotFoundError`. On a fresh checkout (CI without a build), the
 FileNotFoundError is the canonical "no build yet" signal — main()
 turns it into exit code 2."""
 gate_mod = _load_gate()
 lib, err = _safe_discover(gate_mod)
 if lib is not None: assert lib.is_file()
 if err is not None: assert "libjihad_core_flight.a" in err


def test_smoke_cli_returns_documented_exit_codes() -> None:
 """The CLI on a fresh tree returns 0/1/2 — never a Python traceback."""
 result = subprocess.run(
 [sys.executable, str(GATE_PATH)],
 capture_output=True,
 text=True,
 cwd=str(REPO_ROOT),
 timeout=60,
 )
 # 0 = pass, 1 = leak detected, 2 = usage error (no build, nm missing).
 assert result.returncode in (0, 1, 2)
