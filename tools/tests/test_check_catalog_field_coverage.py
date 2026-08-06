"""Unit tests for tools/check_catalog_field_coverage.py.

Rule #59 coverage for J-CAT-SCEN.4's reverse UI -> catalog source gate.
"""
from __future__ import annotations

import json
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
TOOLS_DIR = ROOT / "tools"
sys.path.insert(0, str(TOOLS_DIR))

import check_catalog_field_coverage as gate  # noqa: E402


def _write_yaml(path: Path, body: str) -> None:
    path.write_text(textwrap.dedent(body), encoding="utf-8")


def _valid_reach(path: Path) -> None:
    _write_yaml(
        path,
        """\
        entries:
          - id: recommended-gnc-block
          - id: recommended-mission-block
          - id: launch-block
          - id: frg-gain-schedule-block
          - id: frg-guidance-block
        """,
    )


def _empty_allow(path: Path) -> None:
    _write_yaml(path, "entries: []\n")


def _patch_paths(
    monkeypatch: pytest.MonkeyPatch,
    *,
    coverage: Path,
    reach: Path,
    allow: Path,
) -> None:
    monkeypatch.setattr(gate, "COVERAGE_PATH", coverage)
    monkeypatch.setattr(gate, "REACH_PATH", reach)
    monkeypatch.setattr(gate, "REACH_ALLOW_PATH", allow)


def _base_entry(**overrides) -> dict:
    entry = {
        "id": "mission-launch-site",
        "stage": "mission",
        "ui_field": "mission.launchSite.{lat_deg,lon_deg,alt_m}",
        "ui_files": ["web/src/views/stage2/Page22LaunchSite.vue"],
        "owner": "catalog-owned",
        "catalog_paths": ["rocket_properties.recommended_mission.launch.site"],
        "catalog_registry_ids": ["recommended-mission-block"],
        "missing_policy": "missing-catalog-input",
        "completion_gap": "missing-catalog-input: recommended_mission.launch.site",
        "required_for": ["catalog-reference-direct-run"],
        "zero_zero_zero_policy": "reject_as_catalog_truth",
    }
    entry.update(overrides)
    return entry


def _audit_one(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, entry: dict):
    coverage = tmp_path / "coverage.yaml"
    reach = tmp_path / "reach.yaml"
    allow = tmp_path / "allow.yaml"
    _write_yaml(coverage, "entries:\n")
    with coverage.open("a", encoding="utf-8") as fh:
        import yaml

        yaml.safe_dump([entry], fh, sort_keys=False)
    _valid_reach(reach)
    _empty_allow(allow)
    _patch_paths(monkeypatch, coverage=coverage, reach=reach, allow=allow)
    return gate.run_audit()


def test_negative_missing_required_fields(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    result = _audit_one(tmp_path, monkeypatch, {"id": "incomplete"})

    assert any("missing required fields" in issue for issue in result["issues"])


def test_negative_invalid_owner(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    result = _audit_one(tmp_path, monkeypatch, _base_entry(owner="catalogish"))

    assert any("invalid owner" in issue for issue in result["issues"])


def test_negative_ui_file_must_exist(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    result = _audit_one(
        tmp_path,
        monkeypatch,
        _base_entry(ui_files=["web/src/views/stage2/NoSuchPage.vue"]),
    )

    assert any("ui_file does not exist" in issue for issue in result["issues"])


def test_negative_target_cannot_source_from_envelope_range(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    result = _audit_one(
        tmp_path,
        monkeypatch,
        _base_entry(
            id="bad-target",
            ui_field="mission.target.relativeRangeCrossAltitude",
            catalog_paths=["rocket_properties.envelope.range_max_km"],
        ),
    )

    assert any("target fields must not source from envelope range" in issue for issue in result["issues"])


def test_negative_geo_field_requires_zero_policy(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entry = _base_entry()
    entry.pop("zero_zero_zero_policy")
    result = _audit_one(tmp_path, monkeypatch, entry)

    assert any("must reject 0/0/0" in issue for issue in result["issues"])


def test_negative_catalog_owned_gnc_must_source_recommended_gnc(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    result = _audit_one(
        tmp_path,
        monkeypatch,
        _base_entry(
            id="bad-gnc-control",
            stage="gnc",
            ui_field="gnc.control.backend",
            ui_files=["web/src/components/gnc/GncControlCard.vue"],
            catalog_paths=["rocket_properties.capabilities.control"],
            catalog_registry_ids=["recommended-gnc-block"],
        ),
    )

    assert any("catalog-owned GNC fields must source recommended_gnc" in issue for issue in result["issues"])


@pytest.mark.parametrize(
    "predicate",
    [
        "fused_reserve",
        {},
        {"path": "recommended_gnc.gnc_mode", "operator": "equals", "value": "fused_reserve"},
        {"path": "rocket_properties.recommended_gnc.gnc_mode", "operator": "contains", "value": "fused_reserve"},
        {"path": "rocket_properties.recommended_gnc.gnc_mode", "operator": "equals", "value": ""},
        {"path": "rocket_properties.recommended_gnc.gnc_mode", "operator": "equals", "value": "fused_reserve", "extra": True},
    ],
)
def test_negative_applies_when_is_a_closed_fail_loud_predicate(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    predicate: object,
) -> None:
    result = _audit_one(
        tmp_path,
        monkeypatch,
        _base_entry(applies_when=predicate),
    )

    assert any("applies_when" in issue for issue in result["issues"])


def test_negative_frg_gnc_path_requires_exact_fused_reserve_predicate(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    result = _audit_one(
        tmp_path,
        monkeypatch,
        _base_entry(
            id="unscoped-frg-gains",
            stage="gnc",
            ui_field="gnc.fusedReserve.gains",
            ui_files=["web/src/components/gnc/FrgGainScheduleCard.vue"],
            catalog_paths=["rocket_properties.frg_gain_schedule"],
            catalog_registry_ids=["frg-gain-schedule-block"],
        ),
    )

    assert any("fused_reserve-conditional frg_*" in issue for issue in result["issues"])


def test_positive_frg_gnc_path_with_exact_fused_reserve_predicate(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    result = _audit_one(
        tmp_path,
        monkeypatch,
        _base_entry(
            id="fused-frg-gains",
            stage="gnc",
            ui_field="gnc.fusedReserve.gains",
            ui_files=["web/src/components/gnc/FrgGainScheduleCard.vue"],
            catalog_paths=["rocket_properties.frg_gain_schedule"],
            catalog_registry_ids=["frg-gain-schedule-block"],
            applies_when={
                "path": "rocket_properties.recommended_gnc.gnc_mode",
                "operator": "equals",
                "value": "fused_reserve",
            },
        ),
    )

    assert result["issues"] == [], result["issues"]


def test_negative_gains_require_gain_table_manifest(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    result = _audit_one(
        tmp_path,
        monkeypatch,
        _base_entry(
            id="bad-gains",
            stage="gnc",
            ui_field="gnc.control.gains",
            ui_files=["web/src/components/gnc/GncControlCard.vue"],
            catalog_paths=["rocket_properties.recommended_gnc.control"],
            catalog_registry_ids=["recommended-gnc-block"],
        ),
    )

    assert any(
        "GNC gains require recommended_gnc.control_gain_table or control_tuning"
        in issue
        for issue in result["issues"]
    )


def test_positive_valid_entry(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    result = _audit_one(tmp_path, monkeypatch, _base_entry())

    assert result["issues"] == [], result["issues"]


def test_live_repo_smoke_clean() -> None:
    result = gate.run_audit()

    assert result["issues"] == [], result["issues"]
    assert result["summary"]["entries"] >= 10
    assert result["summary"]["direct_run_entries"] >= 6


def test_cli_modes() -> None:
    gate_path = TOOLS_DIR / "check_catalog_field_coverage.py"

    check = subprocess.run(
        [sys.executable, str(gate_path), "--check"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert check.returncode == 0, check.stdout + check.stderr

    report = subprocess.run(
        [sys.executable, str(gate_path), "--report"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert report.returncode == 0

    js = subprocess.run(
        [sys.executable, str(gate_path), "--json"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert js.returncode == 0
    payload = json.loads(js.stdout)
    assert "summary" in payload
    assert "issues" in payload
