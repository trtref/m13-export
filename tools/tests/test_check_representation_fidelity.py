"""Rule #59 tests for Rule #114's representation-fidelity gate."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import check_representation_fidelity as gate  # noqa: E402


def _valid_adequate_entry() -> dict[str, object]:
    return {
        "id": "adequate",
        "quantity_id": "control.gain_schedule.mach_alt_grid",
        "shape_class": "field_2d",
        "source_ref": "web/src/components/gain-schedule/GainScheduleHeatmap.vue:altitudeAxisM",
        "required_view_kind": "heatmap",
        "status": "shape_adequate",
        "view_component": "web/src/views/stage3/Page34bGainSchedule.vue:GainScheduleHeatmap",
        "tests": [
            "web/src/components/gain-schedule/__tests__/GainScheduleHeatmap.spec.ts:GainScheduleHeatmap"
        ],
    }


def _valid_debt_entry() -> dict[str, object]:
    return {
        "id": "debt",
        "quantity_id": "nav.innovation_chi2.time_series",
        "shape_class": "time_series",
        "source_ref": "web/src/lib/mock-telemetry.ts:innovation_chi2",
        "required_view_kind": "line_series",
        "status": "scalar_reduced_debt",
        "tracker": "MOCK_DEBT::representation-ekf-innovation-time-series-unplotted",
        "remove_by_session": "J-REP-NAV-INNOVATION-SERIES",
    }


def _write_registry(path: Path, entries: list[dict[str, object]]) -> None:
    import yaml

    path.write_text(yaml.safe_dump({"entries": entries}), encoding="utf-8")


def test_positive_valid_adequate_entry() -> None:
    assert gate._validate_entry(_valid_adequate_entry()) == []


def test_positive_valid_debt_entry() -> None:
    assert gate._validate_entry(_valid_debt_entry()) == []


def test_negative_missing_required_field() -> None:
    entry = _valid_adequate_entry()
    entry.pop("shape_class")
    issues = gate._validate_entry(entry)
    assert any("missing required fields" in issue for issue in issues)


def test_negative_invalid_shape_class() -> None:
    entry = _valid_adequate_entry()
    entry["shape_class"] = "blob"
    issues = gate._validate_entry(entry)
    assert any("invalid shape_class" in issue for issue in issues)


def test_negative_invalid_status() -> None:
    entry = _valid_adequate_entry()
    entry["status"] = "kind_of_ok"
    issues = gate._validate_entry(entry)
    assert any("invalid status" in issue for issue in issues)


def test_negative_missing_file_and_fragment() -> None:
    missing = gate._validate_path_ref("x", "source_ref", "no/such/file.ts:field")
    assert any("does not exist" in issue for issue in missing)
    no_fragment = gate._validate_path_ref(
        "x", "source_ref", "web/src/types/gnc.ts:not_a_real_fragment_114"
    )
    assert any("fragment" in issue and "absent" in issue for issue in no_fragment)


def test_negative_adequate_non_scalar_requires_view_and_tests() -> None:
    entry = _valid_adequate_entry()
    entry.pop("view_component")
    entry["tests"] = []
    issues = gate._validate_entry(entry)
    assert any("view_component" in issue for issue in issues)
    assert any("must list >=1 test" in issue for issue in issues)


def test_negative_debt_requires_tracker_and_session() -> None:
    entry = _valid_debt_entry()
    entry.pop("tracker")
    entry["remove_by_session"] = "next release"
    issues = gate._validate_entry(entry)
    assert any("tracker" in issue for issue in issues)
    assert any("remove_by_session" in issue for issue in issues)


def test_negative_scalar_cannot_be_debt() -> None:
    entry = _valid_debt_entry()
    entry["shape_class"] = "scalar"
    issues = gate._validate_entry(entry)
    assert any("scalar shape_class cannot be scalar_reduced_debt" in issue for issue in issues)


def test_positive_scalar_adequate_needs_no_view() -> None:
    entry = {
        "id": "scalar-ok",
        "quantity_id": "acceptance.miss_distance_m",
        "shape_class": "scalar",
        "source_ref": "web/src/api/sim.ts:gnc_trace",
        "required_view_kind": "number",
        "status": "shape_adequate",
    }
    assert gate._validate_entry(entry) == []


def test_duplicate_id_is_rejected(tmp_path: Path) -> None:
    registry = tmp_path / "registry.yaml"
    _write_registry(registry, [_valid_adequate_entry(), _valid_adequate_entry()])
    result = gate.run_audit(registry)
    assert any("duplicate registry id" in issue for issue in result["issues"])


def test_duplicate_quantity_id_is_rejected(tmp_path: Path) -> None:
    registry = tmp_path / "registry.yaml"
    second = _valid_debt_entry()
    second["id"] = "debt-2"
    second["quantity_id"] = _valid_adequate_entry()["quantity_id"]
    first = _valid_adequate_entry()
    _write_registry(registry, [first, second])
    result = gate.run_audit(registry)
    assert any("duplicate quantity_id" in issue for issue in result["issues"])


def test_cli_check_and_report_modes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    registry = tmp_path / "registry.yaml"
    broken = _valid_adequate_entry()
    broken.pop("source_ref")
    _write_registry(registry, [broken])
    assert gate.main(["--check", "--registry", str(registry)]) == 1
    assert "F114" in capsys.readouterr().out
    assert gate.main(["--report", "--registry", str(registry)]) == 0


def test_live_repo_smoke() -> None:
    result = gate.run_audit()
    assert result["issues"] == [], result["issues"]
    assert result["summary"]["entries"] >= 1
    assert result["summary"]["scalar_reduced_debt"] >= 1
