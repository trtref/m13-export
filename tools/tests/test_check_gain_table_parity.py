from __future__ import annotations

import hashlib
from pathlib import Path

from tools import check_gain_table_parity as gate
from tools.tests._gain_table_gate_test_support import lqr_sidecar, make_rocket


def _sidecar(binary: bytes) -> dict:
    sidecar = lqr_sidecar()
    sidecar["sha256"] = hashlib.sha256(binary).hexdigest()
    return sidecar


def test_negative_sha_mismatch_is_rejected(tmp_path: Path) -> None:
    errors = gate.check_rocket(
        make_rocket(tmp_path, _sidecar(b"expected"), binary=b"actual")
    )
    assert any("sha256 mismatch" in error for error in errors)


def test_positive_matching_binary_and_shape_pass(tmp_path: Path) -> None:
    binary = b"gain-table"
    assert gate.check_rocket(
        make_rocket(tmp_path, _sidecar(binary), binary=binary)
    ) == []


def test_edge_boolean_count_is_not_an_integer_count(tmp_path: Path) -> None:
    binary = b"gain-table"
    sidecar = _sidecar(binary)
    sidecar["mach_count"] = True
    errors = gate.check_rocket(make_rocket(tmp_path, sidecar, binary=binary))
    assert any("mach_count" in error for error in errors)


def test_smoke_live_repository_scan_completes() -> None:
    checked, violations = gate.run(gate.DEFAULT_CATALOG_ROOT)
    assert checked >= 0
    assert isinstance(violations, list)


def test_positive_non_lqr_without_deferred_binary_passes(tmp_path: Path) -> None:
    sidecar = lqr_sidecar()
    sidecar["controller_kind"] = "three-loop"
    assert gate.check_rocket(make_rocket(tmp_path, sidecar)) == []
