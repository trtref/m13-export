from __future__ import annotations

from pathlib import Path

from tools import check_gain_table_lipschitz as gate
from tools.tests._gain_table_gate_test_support import lqr_sidecar, make_rocket


def _check(tmp_path: Path, gain1: float, bound: float) -> list[str]:
    rocket = make_rocket(tmp_path, lqr_sidecar(gain1=gain1))
    return gate.check_rocket(
        rocket,
        mach_bound=bound,
        alt_bound=1.0,
        three_loop_mach_bound=bound,
        three_loop_alt_bound=1.0,
    )


def test_negative_gain_jump_over_bound_is_rejected(tmp_path: Path) -> None:
    errors = _check(tmp_path, gain1=10.0, bound=1.0)
    assert any("Lipschitz violated" in error for error in errors)


def test_positive_smooth_gain_table_passes(tmp_path: Path) -> None:
    assert _check(tmp_path, gain1=0.1, bound=1.0) == []


def test_edge_ragged_matrix_has_no_frobenius_norm() -> None:
    assert gate._frobenius_norm([[1.0], [1.0, 2.0]]) is None


def test_smoke_live_repository_scan_completes() -> None:
    checked, violations = gate.run(
        gate.DEFAULT_CATALOG_ROOT,
        mach_bound=50.0,
        alt_bound=0.01,
        three_loop_mach_bound=50.0,
        three_loop_alt_bound=0.01,
        bounds_table=gate._load_bounds_yaml(gate.DEFAULT_BOUNDS_YAML),
    )
    assert checked >= 0
    assert isinstance(violations, list)


def test_negative_unknown_controller_kind_is_rejected(tmp_path: Path) -> None:
    sidecar = lqr_sidecar()
    sidecar["controller_kind"] = "unknown-controller"
    errors = gate.check_rocket(
        make_rocket(tmp_path, sidecar),
        mach_bound=1.0,
        alt_bound=1.0,
        three_loop_mach_bound=1.0,
        three_loop_alt_bound=1.0,
    )
    assert any("controller_kind" in error for error in errors)
