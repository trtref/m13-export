"""Rule #59 — unit tests for `tools/check_binary_slim.py`
(J-PIPELINE.E2E.24.1 sliced-binary DCE gate).

The gate runs `nm -C` on a FlightGncPackage-sliced firmware ELF and asserts that every
algorithm passed `-DJIHAD_INCLUDE_<ALGO>=0` left NO symbol behind — i.e. the
`#if` guards let the linker dead-code-eliminate the dormant TU. A future edit
that re-introduces an unconditional reference would silently re-link the
sliced-out algorithm; the gate fails loud on that regression.

The 5 mandatory test cases per Rule #59:
 1. negative — a leaked sliced-out symbol fails the gate.
 2. positive — the same defines pass once the symbol is absent.
 3. allow-list — an unknown =0 macro (not in the signature map) fails (drift
    guard); a `MACRO=1` define is ignored (only =0 is a slice request).
 4. edge — no defines (all-ON) always passes; `nm` not on PATH errors clearly.
 5. smoke — the CLI runs end-to-end against a fake-nm and returns the right
    exit code.
"""
from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
GATE_PATH = REPO_ROOT / "tools" / "check_binary_slim.py"


def _load_gate():
    spec = importlib.util.spec_from_file_location("check_binary_slim", GATE_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture()
def gate():
    return _load_gate()


def _fake_nm(tmp_path: Path, symbols: list[str]) -> Path:
    """A fake `nm` executable printing the given symbols in `<addr> <type> <sym>` form."""
    fake = tmp_path / "fake-nm"
    body = "\n".join(f"echo '0000 T {s}'" for s in symbols)
    fake.write_text("#!/bin/sh\n" + body + "\n", encoding="utf-8")
    fake.chmod(0o755)
    return fake


def _elf(tmp_path: Path) -> Path:
    p = tmp_path / "jihad_firmware.elf"
    p.write_bytes(b"\x7fELF")  # content irrelevant — the fake nm ignores it
    return p


def test_negative_leaked_symbol_fails(gate, tmp_path):
    # HInf sliced out but its class symbol is still present → DCE regression.
    nm = _fake_nm(tmp_path, ["jihad::gnc::HInfController::update", "jihad::gnc::LqrController::update"])
    res = gate.check_slim(_elf(tmp_path), ["JIHAD_INCLUDE_H_INFINITY_CONTROLLER=0"], nm_bin=str(nm))
    assert not res.passed
    assert res.leaked and res.leaked[0][0] == "JIHAD_INCLUDE_H_INFINITY_CONTROLLER"


def test_positive_absent_symbol_passes(gate, tmp_path):
    # HInf sliced out AND absent → pass.
    nm = _fake_nm(tmp_path, ["jihad::gnc::LqrController::update", "jihad::gnc::EKF15Navigation::reset"])
    res = gate.check_slim(_elf(tmp_path), ["JIHAD_INCLUDE_H_INFINITY_CONTROLLER=0"], nm_bin=str(nm))
    assert res.passed
    assert not res.leaked


def test_unknown_macro_and_on_macro(gate, tmp_path):
    nm = _fake_nm(tmp_path, ["whatever"])
    # unknown =0 macro (not in signature map) → fail-loud on drift
    res = gate.check_slim(_elf(tmp_path), ["JIHAD_INCLUDE_MADE_UP=0"], nm_bin=str(nm))
    assert not res.passed and res.unknown_macros == ["JIHAD_INCLUDE_MADE_UP"]
    # a =1 define is not a slice request → ignored → pass
    res2 = gate.check_slim(_elf(tmp_path), ["JIHAD_INCLUDE_UKF15=1"], nm_bin=str(nm))
    assert res2.passed and res2.defines_off == []


def test_edge_all_on_passes_and_missing_nm_errors(gate, tmp_path):
    # all-ON: no =0 defines → trivially passes (matches the 582 836 B fat build).
    nm = _fake_nm(tmp_path, ["jihad::gnc::HInfController::update"])
    assert gate.check_slim(_elf(tmp_path), [], nm_bin=str(nm)).passed
    # nm not on PATH → clear RuntimeError, not a silent pass.
    with pytest.raises(RuntimeError):
        gate.check_slim(_elf(tmp_path), ["JIHAD_INCLUDE_UKF15=0"], nm_bin="definitely-not-a-real-nm-xyz")


def test_smoke_cli(gate, tmp_path):
    nm = _fake_nm(tmp_path, ["jihad::gnc::UKF15Navigation::reset"])
    elf = _elf(tmp_path)
    # leaked → exit 1
    rc = gate.main(["--elf", str(elf), "--define", "JIHAD_INCLUDE_UKF15=0", "--nm", str(nm)])
    assert rc == 1
    # absent → exit 0
    nm_clean = _fake_nm(tmp_path, ["jihad::gnc::LqrController::update"])
    rc2 = gate.main(["--elf", str(elf), "--define", "JIHAD_INCLUDE_UKF15=0", "--nm", str(nm_clean)])
    assert rc2 == 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(subprocess.call([sys.executable, "-m", "pytest", __file__, "-v"]))
