from __future__ import annotations

from pathlib import Path

from tools import check_gain_table_envelope as gate
from tools.tests._gain_table_gate_test_support import lqr_sidecar, make_rocket


def test_negative_out_of_bounds_anchor_is_rejected(tmp_path: Path) -> None:
    sidecar = lqr_sidecar()
    sidecar["mach_axis"] = [0.0, 4.0]
    errors = gate.check_rocket(
        make_rocket(tmp_path, sidecar),
        mach_bounds=(0.0, 3.0),
        alt_bounds=(-100.0, 100.0),
    )
    assert any("outside" in error and "mach_axis" in error for error in errors)


def test_positive_anchors_inside_envelope_pass(tmp_path: Path) -> None:
    errors = gate.check_rocket(
        make_rocket(tmp_path, lqr_sidecar()),
        mach_bounds=(0.0, 3.0),
        alt_bounds=(-100.0, 100.0),
    )
    assert errors == []


def test_edge_inverted_registry_bounds_are_invalid() -> None:
    assert gate._extract_bounds({"min": 2.0, "max": 1.0}) is None


def test_smoke_live_repository_scan_completes() -> None:
    checked, violations, warnings = gate.run(
        gate.DEFAULT_CATALOG_ROOT,
        gate.DEFAULT_ENVELOPE_PATH,
    )
    assert checked >= 0
    assert isinstance(violations, list)
    assert isinstance(warnings, list)


def test_edge_missing_envelope_reports_named_warnings(tmp_path: Path) -> None:
    checked, violations, warnings = gate.run(tmp_path, tmp_path / "missing.yaml")
    assert checked == 0
    assert violations == []
    assert any(gate.MACH_ENTRY_ID in warning for warning in warnings)
