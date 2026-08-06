from __future__ import annotations

import os
from pathlib import Path

from tools import check_gain_table_derived as gate
from tools.tests._gain_table_gate_test_support import make_rocket


def _valid_sidecar() -> dict:
    return {
        "derived": True,
        "derived_at": "2100-01-01T00:00:00Z",
        "derived_by": "tools/build_gain_schedule.py",
        "derived_from": ["source.txt"],
    }


def test_negative_unapproved_generator_is_rejected(tmp_path: Path) -> None:
    sidecar = _valid_sidecar()
    sidecar["derived_by"] = "tools/hand_edit.py"
    errors = gate.check_rocket(make_rocket(tmp_path, sidecar))
    assert any("derived_by" in error for error in errors)


def test_positive_valid_derive_cache_contract_passes(tmp_path: Path) -> None:
    rocket = make_rocket(tmp_path, _valid_sidecar())
    os.utime(rocket.rocket_dir / "source.txt", (1, 1))
    assert gate.check_rocket(rocket) == []


def test_edge_malformed_sidecar_fails_loudly(tmp_path: Path) -> None:
    errors = gate.check_rocket(make_rocket(tmp_path, "{not-json"))
    assert len(errors) == 1
    assert "could not parse" in errors[0]


def test_smoke_live_repository_scan_completes() -> None:
    checked, violations = gate.run(gate.DEFAULT_CATALOG_ROOT)
    assert checked >= 0
    assert isinstance(violations, list)


def test_negative_stale_source_is_detected(tmp_path: Path) -> None:
    sidecar = _valid_sidecar()
    sidecar["derived_at"] = "2000-01-01T00:00:00Z"
    errors = gate.check_rocket(make_rocket(tmp_path, sidecar))
    assert any("STALE" in error for error in errors)
