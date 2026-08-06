"""J-R7.3.4b — wire-level regression test for the flight/design DARE split.

Invokes `tools/check_no_dare_in_flight_binary.py` directly (the same gate
that runs in CI) and asserts the boundary holds. The test is the python-side
mirror of the AGENTS.md Rule #6 (Source-Set Classification) contract: the
flight library MUST link only the noexcept DARE kernel + the noexcept LQR
factories. Any throwing surface (`solve_dare`, throwing LQR ctor, LQG/LTR
default factory) MUST live in the design library.

The gate runs `nm` on `libjihad_core_flight.a`. The test:
  • SKIPS gracefully if the flight library isn't built yet (CI dev path).
  • SKIPS if `nm` isn't on PATH (cross-compile worker without binutils).
  • FAILS otherwise — meaning a future edit silently re-linked the
    throwing DARE wrapper into the flight binary (Rule #6 violation).

@req SR-FLIGHT-SPLIT-001 — J-R7.3.4b
"""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest


REPO_ROOT = Path(__file__).resolve().parent.parent.parent
GATE_SCRIPT = REPO_ROOT / "tools" / "check_no_dare_in_flight_binary.py"


def _flight_lib_path() -> Path | None:
    """Return the most-recent flight static library, or None if missing."""
    candidates = sorted(
        REPO_ROOT.glob("core_cpp/build*/libjihad_core_flight.a"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    return candidates[0] if candidates else None


@pytest.mark.essential
def test_check_no_dare_in_flight_binary_passes_on_current_flight_library():
    """J-R7.3.4b — the flight library MUST contain only noexcept DARE
    surface symbols, never the throwing wrapper or the throwing LQR ctor.

    This is Rule #6 (Source-Set Classification) enforced at the binary level:
    even if a future edit silently moves a throwing-API TU back into the
    `jihad_core_flight` CMake target, this test catches it via `nm`. The
    failure message is the same structured PASS/FAIL report the gate prints
    in CI, so the operator sees the leaked symbol names directly without
    re-running anything.

    Skip conditions (with reason, never a silent pass):
      • Flight library not built yet (CI dev path before the cmake step) —
        the gate has nothing to inspect, so the assertion is N/A.
      • `nm` not on PATH (cross-compile worker without binutils) — the
        gate cannot run, so the assertion is N/A.
    """
    lib = _flight_lib_path()
    if lib is None:
        pytest.skip(
            "libjihad_core_flight.a not found under core_cpp/build*/ "
            "(build the flight library first: "
            "cd core_cpp && cmake --build build -j)"
        )

    if shutil.which("nm") is None:
        pytest.skip(
            "`nm` not on PATH (install binutils to run the symbol-level "
            "Rule #6 enforcement)"
        )

    assert GATE_SCRIPT.is_file(), (
        f"Gate script missing at {GATE_SCRIPT} — J-R7.3.4b regression."
    )

    res = subprocess.run(
        [sys.executable, str(GATE_SCRIPT), "--lib", str(lib), "--verbose"],
        capture_output=True,
        text=True,
        check=False,
    )

    assert res.returncode == 0, (
        f"J-R7.3.4b CI gate FAILED. The flight library at\n"
        f"  {lib}\n"
        f"contains throwing DARE/LQR symbols that should live in the design\n"
        f"library only. The full gate report follows:\n\n"
        f"{res.stdout}\n"
        f"--- stderr ---\n{res.stderr}"
    )


@pytest.mark.essential
def test_gate_script_exists_and_is_executable_by_python():
    """Lightweight regression — the gate script itself must be present and
    runnable by python3. Catches accidental deletion of the gate during a
    refactor (Rule #15 root-cause discipline — protect the protector)."""
    assert GATE_SCRIPT.is_file(), (
        f"J-R7.3.4b gate script missing at {GATE_SCRIPT}. "
        f"It enforces the Rule #6 source-set boundary at the binary level — "
        f"removing it silently disables the flight/design split check."
    )
    # --help must succeed (validates Python syntax + argparse wiring).
    res = subprocess.run(
        [sys.executable, str(GATE_SCRIPT), "--help"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, (
        f"Gate script --help failed: {res.stderr}"
    )
    assert "J-R7.3.4b" in res.stdout, (
        "Gate script must self-identify with the session id in --help output."
    )
