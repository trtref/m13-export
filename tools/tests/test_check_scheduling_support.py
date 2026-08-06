#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Unit tests for ``tools/check_scheduling_support.py`` (Rule #46 + Rule #59).

This gate was a legacy orphan (no unit test) until J-GS.INDI-LMPC-WIRE added
**Check 4** (the Python install-path verification that closes the F-CPP-1/2/3
gap: a controller MDB-declared schedulable whose factory lambda silently drops
the gain schedule). Rule #59 requires every CI gate to have >= 5 unit tests
proving it detects the violation it claims to — these are them, focused on
Check 4 (the new, highest-value logic) plus the two textual parsers it relies
on and a live-repo smoke.

Cases:
  1. negative — factory lambda missing the install call -> error
  2. negative — loader missing the builder registration -> error
  3. negative — _CONTROL_TABLE not locatable -> structural error
  4. positive — correct loader + factory -> no error
  5. declared_but_scalar is NOT install-required -> no Check-4 error
  6. supports_scheduling=false is NOT install-required -> no Check-4 error
  7. parser — _control_table_slices splits keys correctly
  8. parser — _loader_supported_kinds resolves *_KIND -> _BUILDERS
  9. live-repo smoke — the real gate exits 0 (--check)
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import check_scheduling_support as gate  # type: ignore  # noqa: E402

GATE_PATH = ROOT / "tools" / "check_scheduling_support.py"


# --------------------------------------------------------------------------- #
# Hermetic fixtures — minimal factory + loader source strings.
# --------------------------------------------------------------------------- #
_FACTORY_OK = '''\
    _CONTROL_TABLE: dict[str, Any] = {
        "passthrough": lambda: m13_py.gnc.PassthroughAutopilot(),
        "lqr": lambda: _accel_to_attitude(_install_gain_schedule_if_available(
            _make_lqr(dt, params), preset, "lqr")),
        "adaptive": lambda: _raise_adaptive_error(),
    }
    c = (name or "passthrough").lower()
'''

_FACTORY_MISSING_INSTALL = '''\
    _CONTROL_TABLE: dict[str, Any] = {
        "lqr": lambda: _accel_to_attitude(_make_lqr(dt, params)),
    }
    c = (name or "passthrough").lower()
'''

_FACTORY_NO_TABLE = "def build_autopilot_backend(name): return None\n"

_LOADER_OK = '''\
LQR_KIND: Final[str] = "lqr"
THREE_LOOP_KIND: Final[str] = "three-loop"
_BUILDERS: Final[dict[str, Any]] = {
    LQR_KIND: _build_lqr_scheduler,
    THREE_LOOP_KIND: _build_three_loop_scheduler,
}
'''

_LOADER_MISSING_BUILDER = '''\
LQR_KIND: Final[str] = "lqr"
THREE_LOOP_KIND: Final[str] = "three-loop"
_BUILDERS: Final[dict[str, Any]] = {
    THREE_LOOP_KIND: _build_three_loop_scheduler,
}
'''


# 1. Factory lambda missing the install call -> Check 4 error.
def test_check4_factory_missing_install_errors() -> None:
    errors: list[str] = []
    gate.check_python_install_path(
        errors, {"lqr": {"supports_scheduling": True}},
        _FACTORY_MISSING_INSTALL, _LOADER_OK,
    )
    assert any("does NOT call" in e and "lqr" in e for e in errors), errors


# 2. Loader missing the builder registration -> Check 4 error.
def test_check4_loader_missing_builder_errors() -> None:
    errors: list[str] = []
    gate.check_python_install_path(
        errors, {"lqr": {"supports_scheduling": True}},
        _FACTORY_OK, _LOADER_MISSING_BUILDER,
    )
    assert any("NOT registered" in e and "lqr" in e for e in errors), errors


# 3. _CONTROL_TABLE not locatable -> structural error.
def test_check4_control_table_not_found_errors() -> None:
    errors: list[str] = []
    gate.check_python_install_path(
        errors, {"lqr": {"supports_scheduling": True}},
        _FACTORY_NO_TABLE, _LOADER_OK,
    )
    assert any("could not locate `_CONTROL_TABLE`" in e for e in errors), errors


# 4. Correct loader + factory -> no Check 4 error.
def test_check4_correct_sources_pass() -> None:
    errors: list[str] = []
    gate.check_python_install_path(
        errors, {"lqr": {"supports_scheduling": True}},
        _FACTORY_OK, _LOADER_OK,
    )
    assert errors == [], errors


# 5. declared_but_scalar is NOT install-required (Check 3 tracks its debt).
def test_check4_declared_but_scalar_not_required() -> None:
    errors: list[str] = []
    gate.check_python_install_path(
        errors, {"lqr": {"supports_scheduling": "declared_but_scalar"}},
        _FACTORY_MISSING_INSTALL, _LOADER_MISSING_BUILDER,
    )
    assert errors == [], errors


# 6. supports_scheduling=false is NOT install-required.
def test_check4_false_not_required() -> None:
    errors: list[str] = []
    gate.check_python_install_path(
        errors, {"adaptive": {"supports_scheduling": False}},
        _FACTORY_OK, _LOADER_MISSING_BUILDER,
    )
    assert errors == [], errors


# 7. Parser — _control_table_slices splits the entries by key.
def test_control_table_slices_parser() -> None:
    slices = gate._control_table_slices(_FACTORY_OK)
    assert set(slices) == {"passthrough", "lqr", "adaptive"}
    assert gate.INSTALL_CALL in slices["lqr"]
    assert gate.INSTALL_CALL not in slices["passthrough"]


# 8. Parser — _loader_supported_kinds resolves *_KIND -> _BUILDERS.
def test_loader_supported_kinds_parser() -> None:
    assert gate._loader_supported_kinds(_LOADER_OK) == {"lqr", "three-loop"}
    assert gate._loader_supported_kinds(_LOADER_MISSING_BUILDER) == {"three-loop"}


# 9. Live-repo smoke — the real gate passes on the actual codebase.
def test_live_repo_gate_passes() -> None:
    result = subprocess.run(
        [sys.executable, str(GATE_PATH), "--check"],
        capture_output=True, text=True,
    )
    assert result.returncode == 0, (
        f"live gate failed (rc={result.returncode}):\n{result.stderr}"
    )
    assert "consistent with Rule #46" in result.stderr, result.stderr
