from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest
import yaml


ROOT = Path(__file__).resolve().parents[2]
GATE_PATH = ROOT / "tools" / "check_goz_asset_disposition.py"


def _load_gate(name: str):
    spec = importlib.util.spec_from_file_location(name, GATE_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _write(path: Path, text: str = "fixture\n") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _fixture_tree(tmp_path: Path) -> tuple[Path, Path]:
    source = tmp_path / "goz"
    _write(source / "donor" / "firmware" / "board" / "board_mpilot_h753.h")
    _write(source / "donor" / "firmware" / "hal" / "drv_servo.cpp")
    _write(source / "donor" / "DOCS" / "REPORTS" / "review.md")
    _write(source / "RealFlightDB" / "raw_logs" / "flight-1" / "3100")
    registry = tmp_path / "GOZ_ASSET_DISPOSITION.yaml"
    return source, registry


def _generate(gate, source: Path, registry: Path) -> dict:
    payload = gate.build_registry(source)
    gate.write_registry(payload, registry)
    return payload


def test_positive_complete_inventory_passes(tmp_path: Path) -> None:
    gate = _load_gate("goz_gate_positive")
    source, registry = _fixture_tree(tmp_path)
    payload = _generate(gate, source, registry)

    result = gate.run_checks(source, registry)

    assert result["issues"] == []
    assert result["classified_files"] == 4
    assert payload["summary"]["by_disposition"]["port"] == 2
    assert payload["summary"]["by_disposition"]["evidence"] == 1


def test_negative_new_source_file_is_unclassified(tmp_path: Path) -> None:
    gate = _load_gate("goz_gate_new_file")
    source, registry = _fixture_tree(tmp_path)
    _generate(gate, source, registry)
    _write(source / "donor" / "firmware" / "proto" / "ghp.c")

    result = gate.run_checks(source, registry)

    assert any("unclassified donor file" in issue for issue in result["issues"])
    assert any(issue.endswith("goz/donor/firmware/proto/ghp.c") for issue in result["issues"])


def test_negative_source_hash_drift_is_detected(tmp_path: Path) -> None:
    gate = _load_gate("goz_gate_hash")
    source, registry = _fixture_tree(tmp_path)
    _generate(gate, source, registry)
    _write(
        source / "donor" / "firmware" / "hal" / "drv_servo.cpp",
        "changed bytes\n",
    )

    result = gate.run_checks(source, registry)

    assert any("source hash drift" in issue for issue in result["issues"])


def test_explicit_node_modules_exclusion_is_honored(tmp_path: Path) -> None:
    gate = _load_gate("goz_gate_exclusion")
    source, registry = _fixture_tree(tmp_path)
    _generate(gate, source, registry)
    _write(source / "donor" / "app" / "node_modules" / "pkg" / "index.js")

    result = gate.run_checks(source, registry)

    assert result["issues"] == []


def test_negative_malformed_yaml_fails_loud(tmp_path: Path) -> None:
    gate = _load_gate("goz_gate_malformed")
    source, registry = _fixture_tree(tmp_path)
    registry.write_text("entries: [unterminated\n", encoding="utf-8")

    result = gate.run_checks(source, registry)

    assert any("cannot be parsed" in issue for issue in result["issues"])


def test_negative_taxonomy_drift_is_rejected(tmp_path: Path) -> None:
    gate = _load_gate("goz_gate_taxonomy")
    source, registry = _fixture_tree(tmp_path)
    payload = _generate(gate, source, registry)
    payload["taxonomy"]["disposition"].append("copy")
    registry.write_text(
        yaml.safe_dump(payload, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )

    result = gate.run_checks(source, registry, registry_only=True)

    assert any("taxonomy block" in issue for issue in result["issues"])


def test_negative_inventory_self_hash_tamper_is_rejected(tmp_path: Path) -> None:
    gate = _load_gate("goz_gate_digest")
    source, registry = _fixture_tree(tmp_path)
    payload = _generate(gate, source, registry)
    payload["entries"][0]["classification_reason"] = "tampered"
    registry.write_text(
        yaml.safe_dump(payload, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )

    result = gate.run_checks(source, registry, registry_only=True)

    assert any("inventory_sha256" in issue for issue in result["issues"])
    assert any("diverges from policy" in issue for issue in result["issues"])


def test_negative_symlink_is_rejected_instead_of_hashing_outside_root(
    tmp_path: Path,
) -> None:
    gate = _load_gate("goz_gate_symlink")
    source, _registry = _fixture_tree(tmp_path)
    outside = tmp_path / "outside.txt"
    _write(outside, "secret\n")
    link = source / "donor" / "linked.txt"
    link.symlink_to(outside)

    with pytest.raises(gate.InventoryError, match="symbolic links are forbidden"):
        gate.build_registry(source)


def test_registry_only_mode_does_not_require_untracked_donor_tree(
    tmp_path: Path,
) -> None:
    gate = _load_gate("goz_gate_registry_only")
    source, registry = _fixture_tree(tmp_path)
    _generate(gate, source, registry)

    result = gate.run_checks(
        tmp_path / "deliberately-absent-goz",
        registry,
        registry_only=True,
    )

    assert result["issues"] == []
    assert result["mode"] == "registry-only"


def test_policy_matrix_routes_representative_assets(tmp_path: Path) -> None:
    gate = _load_gate("goz_gate_policies")
    source, _registry = _fixture_tree(tmp_path)
    _write(source / "donor" / "PX4_DRIVERS" / "imu" / "driver.cpp")
    _write(source / "donor" / "GCS" / "vendor" / "bundle.min.js")
    _write(source / "donor" / "scripts" / "imu_allan_capture.py")
    payload = gate.build_registry(source)
    policies = {
        entry["source_path"]: entry["policy_id"] for entry in payload["entries"]
    }

    assert policies["goz/donor/PX4_DRIVERS/imu/driver.cpp"] == "third_party_audit"
    assert policies["goz/donor/GCS/vendor/bundle.min.js"] == "vendor_bundle_reject"
    assert policies["goz/donor/scripts/imu_allan_capture.py"] == "bench_tool_port"
    assert (
        policies["goz/RealFlightDB/raw_logs/flight-1/3100"]
        == "realflight_evidence"
    )


def test_cli_reports_failure_for_stale_registry(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    gate = _load_gate("goz_gate_cli")
    source, registry = _fixture_tree(tmp_path)
    _generate(gate, source, registry)
    _write(source / "donor" / "new.txt")

    status = gate.main(
        [
            "--check",
            "--source-root",
            str(source),
            "--registry",
            str(registry),
        ]
    )

    assert status == 1
    assert "unclassified donor file" in capsys.readouterr().out


def test_live_repository_inventory_passes() -> None:
    gate = _load_gate("goz_gate_live")
    source = ROOT / "goz"
    result = gate.run_checks(
        source,
        ROOT / "docs/system/GOZ_ASSET_DISPOSITION.yaml",
        registry_only=not source.is_dir(),
    )
    assert result["issues"] == []
    assert result["classified_files"] >= 1_000
