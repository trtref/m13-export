from __future__ import annotations

import copy
import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest
import yaml


ROOT = Path(__file__).resolve().parents[2]
MODULE_PATH = ROOT / "tools" / "check_frg_truth_spec.py"
SPEC = ROOT / "docs" / "system" / "FRG_LEGACY_TRUTH_SPEC_R2.yaml"
MANIFEST = ROOT / "docs" / "system" / "FRG_LEGACY_SNAPSHOT_MANIFEST.yaml"
DEPS = ROOT / "docs" / "system" / "FRG_LEGACY_DEPENDENCY_INVENTORY.yaml"
STATE = ROOT / "docs" / "system" / "FRG_LEGACY_STATE_INVENTORY.yaml"
G0_DECISION = ROOT / "docs" / "system" / "FRG_G0_RECOVERY_DECISION.yaml"
PORTABLE_DIAGNOSTIC = ROOT / "docs" / "system" / "FRG_PORTABLE_DIAGNOSTIC_CONTRACT.yaml"
PORTABLE_REPORT = ROOT / "docs" / "system" / "FRG_PORTABLE_DIAGNOSTIC_REPORT.json"
PORTABLE_SOURCE_CLOSURE = ROOT / "docs" / "system" / "FRG_PORTABLE_DIAGNOSTIC_SOURCE_CLOSURE.yaml"
PORTABLE_RUNTIME_IO_CLOSURE = (
    ROOT / "docs" / "system" / "FRG_PORTABLE_DIAGNOSTIC_RUNTIME_IO_CLOSURE.yaml"
)
PORTABLE_DYNAMIC_IO_PROVENANCE = (
    ROOT / "docs" / "system" / "FRG_PORTABLE_DIAGNOSTIC_DYNAMIC_IO_PROVENANCE.yaml"
)

spec = importlib.util.spec_from_file_location("check_frg_truth_spec", MODULE_PATH)
assert spec is not None and spec.loader is not None
gate = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = gate
spec.loader.exec_module(gate)


def load(path: Path) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def legacy_root() -> Path:
    return gate.discover_legacy_root(ROOT, "simulator_rajeh_v4")


def test_negative_forbidden_stale_claim_is_detected() -> None:
    document = load(SPEC)
    document["facts"].append(
        {
            "semantic_id": "test.stale",
            "claim": "The legacy integrator uses RK2.",
        }
    )
    findings = gate.check_forbidden_claims(document)
    assert any("stale-rk2" in finding for finding in findings)


def test_positive_canonical_claims_have_no_forbidden_match() -> None:
    assert gate.check_forbidden_claims(load(SPEC)) == []


def test_snapshot_only_artifact_is_an_explicit_hash_drift_exemption(tmp_path: Path) -> None:
    (tmp_path / "legacy_simulator_rajeh_v4").mkdir()
    artifact = tmp_path / "mutable.txt"
    artifact.write_text("changed", encoding="utf-8")
    manifest = {
        "taxonomy": {
            "kind": ["plan_snapshot"],
            "verification": ["strict_current", "snapshot_only"],
        },
        "isolation": {"historical_binary_read_only": True},
        "artifacts": [
            {
                "id": "phase-start-plan",
                "kind": "plan_snapshot",
                "location": "repo:mutable.txt",
                "sha256": "0" * 64,
                "size_bytes": 1,
                "mode": "0000",
                "verification": "snapshot_only",
            }
        ],
    }
    assert gate.check_manifest(tmp_path, tmp_path / "legacy_simulator_rajeh_v4", manifest) == []


def test_strict_artifact_hash_drift_is_detected(tmp_path: Path) -> None:
    legacy = tmp_path / "legacy_simulator_rajeh_v4"
    legacy.mkdir()
    artifact = legacy / "mex.bin"
    artifact.write_bytes(b"historical")
    manifest = {
        "taxonomy": {
            "kind": ["historical_binary"],
            "verification": ["strict_current", "snapshot_only"],
        },
        "isolation": {"historical_binary_read_only": True},
        "artifacts": [
            {
                "id": "mex",
                "kind": "historical_binary",
                "location": "legacy:mex.bin",
                "sha256": "0" * 64,
                "size_bytes": len(b"historical"),
                "mode": f"{artifact.stat().st_mode & 0o777:04o}",
                "verification": "strict_current",
            }
        ],
    }
    findings = gate.check_manifest(tmp_path, legacy, manifest)
    assert "manifest:mex: SHA-256 drift" in findings


def test_malformed_yaml_fails_closed(tmp_path: Path) -> None:
    malformed = tmp_path / "bad.yaml"
    malformed.write_text("facts: [unterminated", encoding="utf-8")
    with pytest.raises(gate.GateInputError, match="cannot load"):
        gate._load_yaml(malformed)


def test_missing_required_semantic_id_is_detected() -> None:
    document = load(SPEC)
    document["facts"] = [
        fact for fact in document["facts"]
        if fact["semantic_id"] != "phase.priority_order"
    ]
    findings = gate.check_spec(ROOT, legacy_root(), document)
    assert any("phase.priority_order" in finding and "missing required" in finding for finding in findings)


def test_missing_state_inventory_member_is_detected() -> None:
    document = load(STATE)
    document["entries"] = [
        entry for entry in document["entries"]
        if entry["semantic_id"] != "state.guidance.flgm_5"
    ]
    findings = gate.check_state_inventory(ROOT, legacy_root(), document)
    assert any("state.guidance.flgm_5" in finding and "missing required" in finding for finding in findings)


def test_missing_dependency_bytes_cannot_be_guessed() -> None:
    dependencies = copy.deepcopy(load(DEPS))
    target = next(entry for entry in dependencies["entries"] if entry["id"] == "bl5t1-generation-transcript")
    target["path"] = "legacy:looks-similar.dat"
    findings = gate.check_dependencies(ROOT, legacy_root(), dependencies, load(SPEC))
    assert any("missing bytes must not be guessed" in finding for finding in findings)


def test_recovered_raw_bundle_is_verified_by_content() -> None:
    findings = gate.verify_bundle(ROOT, ROOT / gate.DEFAULT_RAW_BUNDLE)
    assert findings == []


def test_g0_decision_matches_live_blockers() -> None:
    findings = gate.check_g0_recovery_decision(load(G0_DECISION), load(DEPS), load(SPEC))
    assert findings == []


def test_g0_decision_cannot_be_promoted_to_ready() -> None:
    decision = copy.deepcopy(load(G0_DECISION))
    decision["g0_status"] = "RECOVERED"
    decision["ready_for_0B"] = True
    findings = gate.check_g0_recovery_decision(decision, load(DEPS), load(SPEC))
    assert any("BLOCKED_INDEFINITE" in finding for finding in findings)
    assert any("ready_for_0B must remain false" in finding for finding in findings)


def test_secondary_evidence_cannot_be_promoted_to_oracle() -> None:
    decision = copy.deepcopy(load(G0_DECISION))
    decision["secondary_evidence"]["role"] = "historical_oracle"
    decision["secondary_evidence"]["forbidden_claims"] = []
    findings = gate.check_g0_recovery_decision(decision, load(DEPS), load(SPEC))
    assert any("diagnostic_only" in finding for finding in findings)
    assert any("forbid oracle/parity" in finding for finding in findings)


def test_g0_decision_rejects_blocker_drift() -> None:
    decision = copy.deepcopy(load(G0_DECISION))
    decision["unresolved_dependencies"].remove("bl5t1-generating-matlab-driver")
    findings = gate.check_g0_recovery_decision(decision, load(DEPS), load(SPEC))
    assert any("must equal the live Phase 0B blockers" in finding for finding in findings)


def test_g0_decision_rejects_unclassified_evidence() -> None:
    decision = copy.deepcopy(load(G0_DECISION))
    decision["evidence"][0]["disposition"] = "looks_close_enough"
    findings = gate.check_g0_recovery_decision(decision, load(DEPS), load(SPEC))
    assert any("invalid disposition" in finding for finding in findings)


def test_portable_diagnostic_contract_matches_g0_decision() -> None:
    findings = gate.check_portable_diagnostic_contract(load(PORTABLE_DIAGNOSTIC), load(G0_DECISION))
    assert findings == []


def test_portable_diagnostic_cannot_be_promoted_to_parity() -> None:
    contract = copy.deepcopy(load(PORTABLE_DIAGNOSTIC))
    contract["claim_class"] = "historical_oracle"
    contract["eligibility"]["v4_parity"] = True
    findings = gate.check_portable_diagnostic_contract(contract, load(G0_DECISION))
    assert any("diagnostic_only" in finding for finding in findings)
    assert any("eligibility must remain false" in finding for finding in findings)


def test_portable_diagnostic_cannot_substitute_missing_runtime_input() -> None:
    contract = copy.deepcopy(load(PORTABLE_DIAGNOSTIC))
    contract["runtime_preflight"]["substitution_forbidden"] = False
    findings = gate.check_portable_diagnostic_contract(contract, load(G0_DECISION))
    assert any("fail closed without substitution" in finding for finding in findings)


def test_portable_diagnostic_freshness_cannot_drop_second_build() -> None:
    contract = copy.deepcopy(load(PORTABLE_DIAGNOSTIC))
    contract["freshness"]["reproducibility_runs"] = 1
    findings = gate.check_portable_diagnostic_contract(contract, load(G0_DECISION))
    assert any("two exact same-environment builds" in finding for finding in findings)


def test_portable_diagnostic_contract_requires_fail_closed_source_closure() -> None:
    contract = copy.deepcopy(load(PORTABLE_DIAGNOSTIC))
    contract["source_closure"]["unlisted_dependency_action"] = "ignore"
    findings = gate.check_portable_diagnostic_contract(contract, load(G0_DECISION))
    assert any("missing or unlisted compiler inputs" in finding for finding in findings)


def test_portable_diagnostic_contract_requires_fail_closed_runtime_io() -> None:
    contract = copy.deepcopy(load(PORTABLE_DIAGNOSTIC))
    contract["runtime_io_closure"]["dynamic_path_action"] = "allow"
    findings = gate.check_portable_diagnostic_contract(contract, load(G0_DECISION))
    assert any("runtime I/O closure must fail closed" in finding for finding in findings)


def test_portable_diagnostic_contract_requires_complete_dynamic_io_provenance() -> None:
    contract = copy.deepcopy(load(PORTABLE_DIAGNOSTIC))
    contract["dynamic_io_provenance"]["unclassified_callsite_action"] = "ignore"
    findings = gate.check_portable_diagnostic_contract(contract, load(G0_DECISION))
    assert any("dynamic I/O provenance must be complete" in finding for finding in findings)


def test_portable_diagnostic_report_matches_live_harness() -> None:
    findings = gate.check_portable_diagnostic_report(
        ROOT, load(PORTABLE_REPORT), load(PORTABLE_DIAGNOSTIC), load(G0_DECISION)
    )
    assert findings == []


def test_portable_diagnostic_report_cannot_claim_an_executed_oracle() -> None:
    report = copy.deepcopy(load(PORTABLE_REPORT))
    report["oracle_eligible"] = True
    report["run"]["attempted"] = True
    findings = gate.check_portable_diagnostic_report(
        ROOT, report, load(PORTABLE_DIAGNOSTIC), load(G0_DECISION)
    )
    assert any("eligibility must remain false" in finding for finding in findings)
    assert any("must not execute main1" in finding for finding in findings)


def test_portable_diagnostic_report_requires_compiler_identity() -> None:
    report = copy.deepcopy(load(PORTABLE_REPORT))
    report["compiler"].pop("version")
    findings = gate.check_portable_diagnostic_report(
        ROOT, report, load(PORTABLE_DIAGNOSTIC), load(G0_DECISION)
    )
    assert any("compiler path, version, and flags" in finding for finding in findings)


def test_portable_diagnostic_report_requires_runtime_io_scanner_identity() -> None:
    report = copy.deepcopy(load(PORTABLE_REPORT))
    report["source"]["runtime_io_scanner_sha256"] = "0" * 64
    findings = gate.check_portable_diagnostic_report(
        ROOT, report, load(PORTABLE_DIAGNOSTIC), load(G0_DECISION)
    )
    assert any("runtime I/O scanner hash drift" in finding for finding in findings)


def test_portable_source_closure_matches_live_files_and_report() -> None:
    findings = gate.check_portable_source_closure(
        ROOT,
        legacy_root(),
        load(PORTABLE_SOURCE_CLOSURE),
        load(PORTABLE_REPORT),
        load(PORTABLE_DIAGNOSTIC),
    )
    assert findings == []


def test_portable_source_closure_detects_file_hash_drift() -> None:
    manifest = copy.deepcopy(load(PORTABLE_SOURCE_CLOSURE))
    manifest["closure"]["files"][0]["sha256"] = "0" * 64
    closure = manifest["closure"]
    report = {"source_closure": {
        field: closure[field]
        for field in ("captured", "aggregate_sha256", "file_count", "alias_count")
    }}
    findings = gate.check_portable_source_closure(
        ROOT, legacy_root(), manifest, report, load(PORTABLE_DIAGNOSTIC)
    )
    assert any("SHA-256 drift" in finding for finding in findings)
    assert any("aggregate SHA-256 drift" in finding for finding in findings)


def test_portable_source_closure_rejects_uncovered_alias_target() -> None:
    manifest = copy.deepcopy(load(PORTABLE_SOURCE_CLOSURE))
    manifest["closure"]["aliases"][0]["target"] = "legacy:not-in-closure.dat"
    closure = manifest["closure"]
    report = {"source_closure": {
        field: closure[field]
        for field in ("captured", "aggregate_sha256", "file_count", "alias_count")
    }}
    findings = gate.check_portable_source_closure(
        ROOT, legacy_root(), manifest, report, load(PORTABLE_DIAGNOSTIC)
    )
    assert any("target lacks case_alias_target coverage" in finding for finding in findings)


def test_portable_runtime_io_closure_matches_live_source_and_report() -> None:
    findings = gate.check_portable_runtime_io_closure(
        ROOT,
        legacy_root(),
        load(PORTABLE_RUNTIME_IO_CLOSURE),
        load(PORTABLE_SOURCE_CLOSURE),
        load(PORTABLE_REPORT),
        load(PORTABLE_DIAGNOSTIC),
    )
    assert findings == []


def test_portable_runtime_io_closure_detects_unlisted_callsite() -> None:
    manifest = copy.deepcopy(load(PORTABLE_RUNTIME_IO_CLOSURE))
    manifest["closure"]["aggregate_sha256"] = "0" * 64
    findings = gate.check_portable_runtime_io_closure(
        ROOT,
        legacy_root(),
        manifest,
        load(PORTABLE_SOURCE_CLOSURE),
        load(PORTABLE_REPORT),
        load(PORTABLE_DIAGNOSTIC),
    )
    assert any("aggregate_sha256 drift" in finding for finding in findings)


def test_portable_runtime_io_closure_requires_dynamic_blocker() -> None:
    report = copy.deepcopy(load(PORTABLE_REPORT))
    report["blockers"].remove("runtime_io_dynamic_path_unresolved")
    findings = gate.check_portable_runtime_io_closure(
        ROOT,
        legacy_root(),
        load(PORTABLE_RUNTIME_IO_CLOSURE),
        load(PORTABLE_SOURCE_CLOSURE),
        report,
        load(PORTABLE_DIAGNOSTIC),
    )
    assert any("dynamic path blocker is missing" in finding for finding in findings)


def check_dynamic_provenance(manifest: dict, report: dict | None = None) -> list[str]:
    return gate.check_portable_dynamic_io_provenance(
        ROOT,
        legacy_root(),
        manifest,
        load(PORTABLE_RUNTIME_IO_CLOSURE),
        load(PORTABLE_SOURCE_CLOSURE),
        report or load(PORTABLE_REPORT),
        load(PORTABLE_DIAGNOSTIC),
    )


def test_portable_dynamic_io_provenance_matches_every_dynamic_callsite() -> None:
    assert check_dynamic_provenance(load(PORTABLE_DYNAMIC_IO_PROVENANCE)) == []


def test_portable_dynamic_io_provenance_rejects_unclassified_callsite() -> None:
    manifest = copy.deepcopy(load(PORTABLE_DYNAMIC_IO_PROVENANCE))
    manifest["closure"]["entries"].pop()
    findings = check_dynamic_provenance(manifest)
    assert any("do not exactly match" in finding for finding in findings)
    assert any("classified callsite count drift" in finding for finding in findings)


def test_portable_dynamic_io_provenance_cannot_guess_unavailable_root() -> None:
    manifest = copy.deepcopy(load(PORTABLE_DYNAMIC_IO_PROVENANCE))
    entry = next(
        item for item in manifest["closure"]["entries"]
        if item["source"] == "legacy:M273N.CPP" and item["line"] == 1407
    )
    entry["provenance_status"] = "resolved"
    entry["resolved_paths"] = ["guessed/zm.dat"]
    entry["unresolved_roots"] = []
    findings = check_dynamic_provenance(manifest)
    assert any("safe relative basenames" in finding for finding in findings)
    assert any("provenance status counts drift" in finding for finding in findings)


def test_portable_dynamic_io_provenance_cannot_promote_execution_safety() -> None:
    manifest = copy.deepcopy(load(PORTABLE_DYNAMIC_IO_PROVENANCE))
    manifest["closure"]["execution_safe"] = True
    findings = check_dynamic_provenance(manifest)
    assert any("must not relax execution safety" in finding for finding in findings)


def test_portable_dynamic_io_provenance_detects_evidence_tamper() -> None:
    manifest = copy.deepcopy(load(PORTABLE_DYNAMIC_IO_PROVENANCE))
    manifest["evidence"]["harness_invocation"]["proof_tokens"] = ["main1_guess();"]
    findings = check_dynamic_provenance(manifest)
    assert any("proof token absent" in finding for finding in findings)
    assert any("aggregate SHA-256 drift" in finding for finding in findings)


def test_live_repository_gate_passes_with_explicit_not_ready_verdict() -> None:
    findings, ready_for_0B = gate.run_checks(ROOT)
    assert findings == []
    assert ready_for_0B is False


def test_cli_live_repository_smoke() -> None:
    result = subprocess.run(
        [sys.executable, str(MODULE_PATH), "--check"],
        cwd=ROOT,
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "PASS (ready_for_0B=false)" in result.stdout
