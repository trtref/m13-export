"""Rule #59 tests for the Rule #95 registry and authority gate."""

from __future__ import annotations

from datetime import date
import hashlib
import json
from pathlib import Path
import sys

import pytest
import yaml


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import check_physical_validation_level as gate  # noqa: E402


def _registry_data(*, vehicle_level: str = "catalog_only") -> dict:
    return {
        "schema_version": 2,
        "taxonomy": {
            "physical_validation_level": list(gate.pv.LEVELS),
            "source_evidence_basis": list(gate.pv.SOURCE_EVIDENCE_BASES),
            "kind": [
                "vehicle",
                "board",
                "aero_csv",
                "sensor_model",
                "actuator_model",
                "driver",
                "atmosphere_profile",
            ],
            "dal": ["A", "B", "C", "D"],
        },
        "dal_minimum_levels": {
            "dal_d_sign": "catalog_only",
            "dal_c_sign": "cfd_validated",
            "dal_b_sign": "wind_tunnel_validated",
            "dal_a_sign": "pcb_fabricated",
            "dal_a_release": "hil_bench_tested",
            "field_deployment": "full_scale_flown",
        },
        "release_gate": {
            "max_catalog_only_pct": 50,
            "required_for_release_tag": "cfd_validated",
        },
        "enforcement": {"blocking_from": "2026-08-30"},
        "entries": [
            {
                "id": "rocket-a",
                "kind": "vehicle",
                "artifact_path": (
                    "web/public/data/rocket_models/rocket-a/rocket_properties.yaml"
                ),
                "physical_validation_level": vehicle_level,
                "validation_evidence": None,
                "validation_history": [],
                "dal": "B",
            },
            {
                "id": "board-a",
                "kind": "board",
                "artifact_path": "embedded/boards/board-a/board.yaml",
                "physical_validation_level": "catalog_only",
                "validation_evidence": None,
                "validation_history": [],
                "dal": "A",
            },
        ],
    }


def _write_tree(tmp_path: Path, data: dict | None = None) -> Path:
    data = data or _registry_data()
    registry_path = tmp_path / "docs/system/PHYSICAL_VALIDATION_LEVELS.yaml"
    registry_path.parent.mkdir(parents=True, exist_ok=True)
    registry_path.write_text(
        yaml.safe_dump(data, sort_keys=False), encoding="utf-8"
    )
    for relative in (
        "web/public/data/rocket_models/rocket-a/rocket_properties.yaml",
        "embedded/boards/board-a/board.yaml",
    ):
        artifact = tmp_path / relative
        artifact.parent.mkdir(parents=True, exist_ok=True)
        artifact.write_text("id: fixture\n", encoding="utf-8")
    return registry_path


def _write_source_snapshot_tree(
    tmp_path: Path,
    *,
    report_source_path: str = "DOCS/HARDWARE/mPilot_BOARD.md",
    claimed_hash: str | None = None,
    report_root: str = "goz/donor",
    supported_level: str = "pcb_fabricated",
) -> Path:
    donor_source = tmp_path / "goz/donor/DOCS/HARDWARE/mPilot_BOARD.md"
    donor_source.parent.mkdir(parents=True)
    donor_source.write_bytes(b"fixture mPilot board design\n")
    actual_hash = hashlib.sha256(donor_source.read_bytes()).hexdigest()

    goz_registry = tmp_path / "docs/system/GOZ_ASSET_DISPOSITION.yaml"
    goz_registry.parent.mkdir(parents=True, exist_ok=True)
    goz_registry.write_text(
        yaml.safe_dump(
            {
                "entries": [
                    {
                        "source_path": (
                            "goz/donor/DOCS/HARDWARE/mPilot_BOARD.md"
                        ),
                        "sha256": actual_hash,
                    }
                ]
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )

    report = tmp_path / "docs/validation/board.md"
    report.parent.mkdir(parents=True, exist_ok=True)
    report.write_text(
        "# Board evidence\n\n"
        f"- m13 validation level supported by this evidence: `{supported_level}`.\n\n"
        "## Immutable source snapshot\n\n"
        f"- Donor root (repository-relative): `{report_root}`\n"
        "- Donor HEAD: `0123456789abcdef0123456789abcdef01234567`\n\n"
        "| Source | SHA-256 | Role |\n"
        "| --- | --- | --- |\n"
        f"| `{report_source_path}` | `{claimed_hash or actual_hash}` | Board |\n\n"
        "## Boundary\n\nNo HIL claim.\n",
        encoding="utf-8",
    )

    data = _registry_data(vehicle_level="pcb_fabricated")
    entry = data["entries"][0]
    entry["validation_evidence"] = {
        "report_path": "docs/validation/board.md",
        "performed_at": "2026-07-31",
        "performed_by": "test",
        "environment": {"bench": "fixture"},
    }
    entry["validation_history"] = [
        {
            "from": "catalog_only",
            "to": "pcb_fabricated",
            "promoted_at": "2026-07-31",
            "evidence": "docs/validation/board.md",
            "reason": "fixture board evidence",
        }
    ]
    return _write_tree(tmp_path, data)


def test_positive_compliant_registry(tmp_path: Path) -> None:
    registry_path = _write_tree(tmp_path)
    issues, registry = gate.audit_registry(
        registry_path,
        repo_root=tmp_path,
        check_runtime_wiring=False,
    )
    assert issues == []
    assert registry is not None
    assert set(registry.entries) == {"rocket-a", "board-a"}


def _attach_source_evidence(tmp_path: Path, data: dict) -> None:
    artifact_path = tmp_path / data["entries"][0]["artifact_path"]
    report = tmp_path / "docs/validation/source-evidence.md"
    report.parent.mkdir(parents=True, exist_ok=True)
    report.write_text(
        "# Source evidence\n\n## Evidence boundary\n\n"
        "This records source reality only; it does not promote validation.\n",
        encoding="utf-8",
    )
    data["entries"][0]["source_evidence"] = {
        "report_path": "docs/validation/source-evidence.md",
        "recorded_at": "2026-08-04",
        "recorded_by": "fixture operator",
        "basis": "measurement_backed",
        "source_files": [
            {
                "path": data["entries"][0]["artifact_path"],
                "sha256": hashlib.sha256(artifact_path.read_bytes()).hexdigest(),
                "claim_scope": "fixture measured source",
            }
        ],
    }


def test_positive_catalog_source_evidence_is_hash_bound(tmp_path: Path) -> None:
    data = _registry_data()
    registry_path = _write_tree(tmp_path, data)
    _attach_source_evidence(tmp_path, data)
    registry_path.write_text(
        yaml.safe_dump(data, sort_keys=False), encoding="utf-8"
    )

    issues, registry = gate.audit_registry(
        registry_path,
        repo_root=tmp_path,
        check_runtime_wiring=False,
    )

    assert issues == []
    assert registry is not None
    assert registry.entries["rocket-a"].source_evidence is not None


def test_positive_catalog_source_evidence_is_visible_in_json_report(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    data = _registry_data()
    registry_path = _write_tree(tmp_path, data)
    _attach_source_evidence(tmp_path, data)
    registry_path.write_text(
        yaml.safe_dump(data, sort_keys=False), encoding="utf-8"
    )

    exit_code = gate.main(
        [
            "--check",
            "--json",
            "--skip-runtime-wiring",
            "--registry",
            str(registry_path),
            "--repo-root",
            str(tmp_path),
        ]
    )
    payload = json.loads(capsys.readouterr().out)

    assert exit_code == 0
    assert payload["source_evidence_count"] == 1
    assert payload["source_evidence_artifacts"] == ["rocket-a"]


def test_negative_catalog_source_evidence_detects_source_drift(
    tmp_path: Path,
) -> None:
    data = _registry_data()
    registry_path = _write_tree(tmp_path, data)
    _attach_source_evidence(tmp_path, data)
    registry_path.write_text(
        yaml.safe_dump(data, sort_keys=False), encoding="utf-8"
    )
    artifact_path = tmp_path / data["entries"][0]["artifact_path"]
    artifact_path.write_text("id: changed\n", encoding="utf-8")

    issues, _ = gate.audit_registry(
        registry_path,
        repo_root=tmp_path,
        check_runtime_wiring=False,
    )

    assert any("source-evidence hash mismatch" in issue for issue in issues)


def test_edge_catalog_source_evidence_requires_artifact_snapshot(
    tmp_path: Path,
) -> None:
    data = _registry_data()
    registry_path = _write_tree(tmp_path, data)
    _attach_source_evidence(tmp_path, data)
    other = tmp_path / "other-source.txt"
    other.write_text("measured\n", encoding="utf-8")
    data["entries"][0]["source_evidence"]["source_files"] = [
        {
            "path": "other-source.txt",
            "sha256": hashlib.sha256(other.read_bytes()).hexdigest(),
            "claim_scope": "unrelated source",
        }
    ]
    registry_path.write_text(
        yaml.safe_dump(data, sort_keys=False), encoding="utf-8"
    )

    issues, _ = gate.audit_registry(
        registry_path,
        repo_root=tmp_path,
        check_runtime_wiring=False,
    )

    assert any("must hash its artifact_path" in issue for issue in issues)


def test_negative_catalog_source_evidence_report_needs_boundary(
    tmp_path: Path,
) -> None:
    data = _registry_data()
    registry_path = _write_tree(tmp_path, data)
    _attach_source_evidence(tmp_path, data)
    report = tmp_path / data["entries"][0]["source_evidence"]["report_path"]
    report.write_text("# Ambiguous source report\n", encoding="utf-8")
    registry_path.write_text(
        yaml.safe_dump(data, sort_keys=False), encoding="utf-8"
    )

    issues, _ = gate.audit_registry(
        registry_path,
        repo_root=tmp_path,
        check_runtime_wiring=False,
    )

    assert any("must contain '## Evidence boundary'" in issue for issue in issues)


def test_promoted_level_without_evidence_fails(tmp_path: Path) -> None:
    registry_path = _write_tree(
        tmp_path, _registry_data(vehicle_level="cfd_validated")
    )
    issues, _ = gate.audit_registry(
        registry_path,
        repo_root=tmp_path,
        check_runtime_wiring=False,
    )
    assert any("requires validation_evidence" in issue for issue in issues)


def test_missing_discovered_vehicle_registration_fails(tmp_path: Path) -> None:
    registry_path = _write_tree(tmp_path)
    extra = (
        tmp_path
        / "web/public/data/rocket_models/rocket-b/rocket_properties.yaml"
    )
    extra.parent.mkdir(parents=True)
    extra.write_text("id: rocket-b\n", encoding="utf-8")
    issues, _ = gate.audit_registry(
        registry_path,
        repo_root=tmp_path,
        check_runtime_wiring=False,
    )
    assert any("unregistered vehicle artifact" in issue for issue in issues)


def test_negative_synthetic_promotion_rejected(tmp_path: Path) -> None:
    data = _registry_data()
    report = tmp_path / "docs/validation/aero.md"
    report.parent.mkdir(parents=True)
    report.write_text("evidence\n", encoding="utf-8")
    data["entries"].append(
        {
            "id": "synthetic-aero",
            "kind": "aero_csv",
            "artifact_path": "aero.csv",
            "physical_validation_level": "cfd_validated",
            "aero_source": "synthetic",
            "validation_evidence": {
                "report_path": "docs/validation/aero.md",
                "performed_at": "2026-07-31",
                "performed_by": "test",
                "environment": {"solver": "fixture"},
            },
            "validation_history": [],
            "dal": "B",
        }
    )
    (tmp_path / "aero.csv").write_text("mach,ca\n0,0\n", encoding="utf-8")
    registry_path = _write_tree(tmp_path, data)
    issues, _ = gate.audit_registry(
        registry_path,
        repo_root=tmp_path,
        check_runtime_wiring=False,
    )
    assert any("synthetic aero cannot be promoted" in issue for issue in issues)


def test_non_contiguous_history_fails(tmp_path: Path) -> None:
    data = _registry_data(vehicle_level="wind_tunnel_validated")
    report = tmp_path / "docs/validation/tunnel.md"
    report.parent.mkdir(parents=True)
    report.write_text("evidence\n", encoding="utf-8")
    entry = data["entries"][0]
    entry["validation_evidence"] = {
        "report_path": "docs/validation/tunnel.md",
        "performed_at": "2026-07-31",
        "performed_by": "test",
        "environment": {"tunnel": "fixture"},
    }
    entry["validation_history"] = [
        {
            "from": "cfd_validated",
            "to": "wind_tunnel_validated",
            "evidence": "docs/validation/tunnel.md",
        }
    ]
    registry_path = _write_tree(tmp_path, data)
    issues, _ = gate.audit_registry(
        registry_path,
        repo_root=tmp_path,
        check_runtime_wiring=False,
    )
    assert any("is not contiguous" in issue for issue in issues)


def test_runtime_wiring_check_is_scoped_to_named_function(tmp_path: Path) -> None:
    module = tmp_path / "endpoint.py"
    module.write_text(
        "def unrelated():\n"
        "    physical_validation.enforce_artifacts([])\n\n"
        "def sign_vehicle():\n"
        "    return True\n",
        encoding="utf-8",
    )
    assert not gate._function_calls_enforcer(module, "sign_vehicle")
    module.write_text(
        "def sign_vehicle():\n"
        "    physical_validation.enforce_artifacts([])\n",
        encoding="utf-8",
    )
    assert gate._function_calls_enforcer(module, "sign_vehicle")
    assert gate._function_enforcer_failure_mode(module, "sign_vehicle") == "block"
    module.write_text(
        "def sign_vehicle():\n"
        "    physical_validation.enforce_artifacts([], failure_mode='advisory')\n",
        encoding="utf-8",
    )
    assert gate._function_enforcer_failure_mode(module, "sign_vehicle") == "advisory"


def test_design_only_stage2_and_retired_release_paths_are_not_blocking_contracts() -> None:
    assert gate.ENDPOINT_CONTRACTS == (
        ("py_glue/m13_py/server/vehicles.py", "sign_vehicle", "advisory"),
    )


def test_advisory_becomes_hard_refusal_on_declared_date(tmp_path: Path) -> None:
    registry_path = _write_tree(tmp_path)
    registry = gate.pv.load_registry(registry_path, repo_root=tmp_path)
    advisory = gate.pv.enforce_artifacts(
        ["rocket-a"],
        action="sign",
        context="vehicles.sign",
        registry=registry,
        as_of=date(2026, 8, 29),
    )
    assert advisory[0].meets_minimum is False
    with pytest.raises(gate.pv.PhysicalValidationRefused) as caught:
        gate.pv.enforce_artifacts(
            ["rocket-a"],
            action="sign",
            context="vehicles.sign",
            registry=registry,
            as_of=date(2026, 8, 30),
        )
    assert caught.value.detail == {
        "rule": "Rule #95",
        "message": "vehicles.sign blocked: physical validation is insufficient",
        "artifact_id": "rocket-a",
        "current_level": "catalog_only",
        "required_level": "wind_tunnel_validated",
        "dal": "B",
        "action": "sign",
        "remediation": (
            "Promote 'rocket-a' with tools/promote_validation_level.py to at "
            "least wind_tunnel_validated using a real evidence report, then "
            "retry. Do not relabel simulation output as physical evidence."
        ),
    }


def test_explicit_advisory_never_blocks_vehicle_sign_after_deadline(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    registry_path = _write_tree(tmp_path)
    registry = gate.pv.load_registry(registry_path, repo_root=tmp_path)

    assessments = gate.pv.enforce_artifacts(
        ["rocket-a"],
        action="sign",
        context="vehicles.sign",
        failure_mode="advisory",
        registry=registry,
        as_of=date(2030, 1, 1),
    )

    assert assessments[0].meets_minimum is False
    assert "Rule #95 non-blocking advisory" in caplog.text
    assert "catalog_only requires wind_tunnel_validated" in caplog.text


def test_explicit_advisory_does_not_bypass_unregistered_artifact(
    tmp_path: Path,
) -> None:
    registry_path = _write_tree(tmp_path)
    registry = gate.pv.load_registry(registry_path, repo_root=tmp_path)

    with pytest.raises(gate.pv.PhysicalValidationRefused) as caught:
        gate.pv.enforce_artifacts(
            ["not-in-registry"],
            action="sign",
            context="vehicles.sign",
            failure_mode="advisory",
            registry=registry,
            as_of=date(2030, 1, 1),
        )

    assert caught.value.assessment.kind == "unregistered"


def test_vehicle_assessment_includes_registered_aero_dependency(
    tmp_path: Path,
) -> None:
    data = _registry_data()
    data["entries"].append(
        {
            "id": "rocket-a-aero",
            "kind": "aero_csv",
            "artifact_path": "web/public/data/rocket_models/rocket-a/aero.csv",
            "physical_validation_level": "catalog_only",
            "validation_evidence": None,
            "validation_history": [],
            "dal": "B",
            "aero_source": "synthetic",
        }
    )
    registry_path = _write_tree(tmp_path, data)
    aero = tmp_path / data["entries"][-1]["artifact_path"]
    aero.write_text("mach,ca\n0,0\n", encoding="utf-8")
    registry = gate.pv.load_registry(registry_path, repo_root=tmp_path)
    assessments = gate.pv.enforce_artifacts(
        ["rocket-a"],
        action="sign",
        context="vehicles.sign",
        registry=registry,
        as_of=date(2026, 8, 29),
    )
    assert [item.artifact_id for item in assessments] == [
        "rocket-a",
        "rocket-a-aero",
    ]


def test_release_mode_blocks_catalog_only_majority(tmp_path: Path) -> None:
    registry_path = _write_tree(tmp_path)
    exit_code = gate.main(
        [
            "--release",
            "--skip-runtime-wiring",
            "--registry",
            str(registry_path),
            "--repo-root",
            str(tmp_path),
        ]
    )
    assert exit_code == 1


def test_edge_duplicate_yaml_key(tmp_path: Path) -> None:
    registry_path = _write_tree(tmp_path)
    text = registry_path.read_text(encoding="utf-8")
    registry_path.write_text(
        text.replace("schema_version: 2", "schema_version: 2\nschema_version: 2"),
        encoding="utf-8",
    )
    issues, registry = gate.audit_registry(
        registry_path,
        repo_root=tmp_path,
        check_runtime_wiring=False,
    )
    assert registry is None
    assert any("duplicate key" in issue for issue in issues)


def test_smoke_live_repository() -> None:
    issues, registry = gate.audit_registry(
        gate.pv.REGISTRY_PATH,
        repo_root=ROOT,
        check_runtime_wiring=True,
    )
    assert issues == []
    assert registry is not None


def test_source_snapshot_path_and_hash_pass_against_goz_lock(
    tmp_path: Path,
) -> None:
    registry_path = _write_source_snapshot_tree(tmp_path)
    issues, registry = gate.audit_registry(
        registry_path,
        repo_root=tmp_path,
        check_runtime_wiring=False,
    )
    assert issues == []
    assert registry is not None


def test_source_snapshot_rejects_wrong_donor_relative_path(tmp_path: Path) -> None:
    registry_path = _write_source_snapshot_tree(
        tmp_path,
        report_source_path="mPilot_BOARD.md",
    )
    issues, _ = gate.audit_registry(
        registry_path,
        repo_root=tmp_path,
        check_runtime_wiring=False,
    )
    assert any(
        "source is not recorded in GOZ source lock: goz/donor/mPilot_BOARD.md"
        in issue
        for issue in issues
    )
    assert any("source snapshot file missing locally" in issue for issue in issues)


def test_source_snapshot_rejects_hash_not_bound_to_source(tmp_path: Path) -> None:
    registry_path = _write_source_snapshot_tree(
        tmp_path,
        claimed_hash="0" * 64,
    )
    issues, _ = gate.audit_registry(
        registry_path,
        repo_root=tmp_path,
        check_runtime_wiring=False,
    )
    assert any("source hash disagrees with GOZ source lock" in issue for issue in issues)
    assert any("local source bytes do not match claimed hash" in issue for issue in issues)


def test_source_snapshot_rejects_malformed_hash_row(tmp_path: Path) -> None:
    registry_path = _write_source_snapshot_tree(
        tmp_path,
        claimed_hash="not-a-sha256",
    )
    issues, _ = gate.audit_registry(
        registry_path,
        repo_root=tmp_path,
        check_runtime_wiring=False,
    )
    assert any("immutable source table row is malformed" in issue for issue in issues)
    assert any("immutable source snapshot has no source rows" in issue for issue in issues)


def test_source_snapshot_rejects_machine_absolute_donor_root(tmp_path: Path) -> None:
    registry_path = _write_source_snapshot_tree(
        tmp_path,
        report_root="/home/operator/private/donor",
    )
    issues, _ = gate.audit_registry(
        registry_path,
        repo_root=tmp_path,
        check_runtime_wiring=False,
    )
    assert any("one canonical repository-relative POSIX path" in issue for issue in issues)


def test_source_snapshot_supported_level_must_match_registry(tmp_path: Path) -> None:
    registry_path = _write_source_snapshot_tree(
        tmp_path,
        supported_level="hil_bench_tested",
    )
    issues, _ = gate.audit_registry(
        registry_path,
        repo_root=tmp_path,
        check_runtime_wiring=False,
    )
    assert any(
        "evidence supports hil_bench_tested, but registry says pcb_fabricated"
        in issue
        for issue in issues
    )
