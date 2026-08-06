"""Rule #59 tests for the exhaustive UI control effect/correctness gate."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest
import yaml


REPO_ROOT = Path(__file__).resolve().parents[2]
GATE_PATH = REPO_ROOT / "tools" / "check_ui_control_effects.py"


def _load_gate():
    spec = importlib.util.spec_from_file_location("check_ui_control_effects", GATE_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture()
def gate():
    return _load_gate()


def _control(gate, control_id: str = "control:test"):
    return gate.Control(
        control_id,
        "web/src/views/TestView.vue",
        17,
        "input",
        "numeric_field",
        "v-model:modelValue=speed",
        False,
        "native_control",
        "web/src/views/TestView.vue",
        True,
        "definition:test",
    )


def _empty_baseline(gate):
    return gate._baseline_document([])


def _refs():
    return {
        "runtime_reach_ref": {"reach": {"status": "wired"}},
        "influence_ref": {"influence": {"status": "wired"}},
        "pipeline_equivalence_ref": {"equivalence": {"status": "wired"}},
        "board_payload_ref": {"payload": {"status": "wired"}},
    }


def _evidence(tmp_path: Path, prefix: str, *, oracle_kind: str = "analytic_formula") -> dict[str, str]:
    (tmp_path / "evidence.txt").write_text(
        "ui_expected sim_oracle sim_correct flight_oracle flight_correct physical_capture\n",
        encoding="utf-8",
    )
    return {
        "observable": f"{prefix}_output",
        "expected_relation": "increases",
        "units": "m/s",
        "frame": "vehicle_body",
        "regime": "finite values in the declared operating envelope",
        "tolerance": "absolute error <= 1e-6 m/s",
        "oracle_kind": oracle_kind,
        "oracle_ref": "evidence.txt::sim_oracle",
        "test_ref": "evidence.txt::sim_correct",
    }


def _verified_sim_contract(control_id: str, tmp_path: Path) -> dict:
    return {
        "id": "sim-control",
        "control_ids": [control_id],
        "effect_scope": "simulation",
        "status": "verified",
        "intent": "Command a physical simulation input.",
        "ui_behavior": {
            "expected_effect": "The edited value is committed to the run request.",
            "test_ref": "evidence.txt::ui_expected",
        },
        "runtime_reach_ref": "reach",
        "simulation": {
            "influence_ref": "influence",
            "correctness": _evidence(tmp_path, "sim"),
        },
    }


def _inventory(instance_ids: list[str], *, inventory_sha256: str = "a" * 64) -> dict:
    return {
        "schema_version": 1,
        "registry_type": "generated_ui_control_inventory",
        "inventory_sha256": inventory_sha256,
        "issues": [],
        "instances": [
            {
                "id": control_id,
                "definition_id": f"definition:{index}",
                "source": "web/src/views/TestView.vue",
                "line": index + 1,
                "tag": "button",
                "kind": "button",
                "layer": "native_control",
                "selector": {"name": "data-action", "value": f"action-{index}"},
                "route_context": "web/src/views/TestView.vue",
                "dynamic_family": False,
                "reachable": True,
            }
            for index, control_id in enumerate(instance_ids)
        ],
    }


def _classification_document(control, scope: str = "simulation") -> dict:
    core = {
        "inventory_sha256": None,
        "source_policy_assignments": [],
        "definition_classifications": [
            {
                "definition_id": control.definition_id,
                "source": control.source,
                "line": control.line,
                "kind": control.kind,
                "effect_scope": scope,
                "semantic_key": "test-control",
                "intent": "Classify the test control.",
                "consumer_domain": "test_consumer",
                "expected_consumer": "The expected test consumer.",
                "evidence_required": "runtime_reach_plus_differential_correctness",
                "classification_rule": "test-policy",
                "source_policy": "test-source-policy",
                "verification_status": "not_started",
            }
        ],
        "instance_overrides": [],
    }
    digest = hashlib.sha256(
        json.dumps(
            core,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()
    return {
        "schema_version": 1,
        "registry_type": "generated_ui_control_classification",
        **core,
        "classification_sha256": digest,
    }


def test_edge_generated_inventory_preserves_instance_metadata(gate) -> None:
    document = _inventory(["control:one", "control:two"])
    document["instances"][1]["dynamic_family"] = True
    document["instances"][1]["layer"] = "component_binding"
    controls, issues, digest = gate._controls_from_inventory(document)
    assert issues == []
    assert digest == "a" * 64
    assert controls[1].dynamic_family is True
    assert controls[1].layer == "component_binding"
    assert controls[1].line == 2


def test_negative_unreachable_inventory_instance_fails_loud(gate) -> None:
    document = _inventory(["control:orphan"])
    document["instances"][0]["reachable"] = False
    controls, issues, _digest = gate._controls_from_inventory(document)
    assert len(controls) == 1
    assert any(issue.kind == "unreachable_control_instance" for issue in issues)


def test_edge_exact_baseline_identity_rejects_count_only_substitution(gate, tmp_path) -> None:
    control = _control(gate)
    other = control.control_id + "-different"
    digest = hashlib.sha256(other.encode("utf-8")).hexdigest()
    baseline = {"baseline": {"count": 1, "sha256": digest, "identities": [other]}}
    issues, _, _, _ = gate.audit_contracts(
        [control],
        {"contracts": []},
        baseline,
        repo_root=tmp_path,
        reference_indexes=_refs(),
    )
    kinds = {issue.kind for issue in issues}
    assert "untracked_live_control" in kinds
    assert "tracked_control_not_live" in kinds


def test_positive_semantic_classification_closes_unclassified_baseline_only(gate, tmp_path) -> None:
    control = _control(gate)
    issues, contracted, classified, baseline = gate.audit_contracts(
        [control],
        {"contracts": []},
        _empty_baseline(gate),
        repo_root=tmp_path,
        reference_indexes=_refs(),
        classification_document=_classification_document(control),
    )
    assert issues == []
    assert contracted == set()
    assert classified == {control.control_id}
    assert baseline == set()


def test_negative_contract_scope_must_match_semantic_classification(gate, tmp_path) -> None:
    control = _control(gate)
    contract = _verified_sim_contract(control.control_id, tmp_path)
    issues, _, _, _ = gate.audit_contracts(
        [control],
        {"contracts": [contract]},
        _empty_baseline(gate),
        repo_root=tmp_path,
        reference_indexes=_refs(),
        classification_document=_classification_document(control, "ui_only"),
    )
    assert any(issue.kind == "contract_classification_scope_mismatch" for issue in issues)


def test_negative_tampered_classification_digest_is_rejected(gate, tmp_path) -> None:
    control = _control(gate)
    classification = _classification_document(control)
    classification["classification_sha256"] = "0" * 64
    issues, _, _, _ = gate.audit_contracts(
        [control],
        {"contracts": []},
        _empty_baseline(gate),
        repo_root=tmp_path,
        reference_indexes=_refs(),
        classification_document=classification,
    )
    assert any(issue.kind == "classification_digest_mismatch" for issue in issues)


def test_negative_classification_never_counts_as_behavioral_verification(gate, tmp_path) -> None:
    control = _control(gate)
    issues, _, _, _ = gate.audit_contracts(
        [control],
        {"contracts": []},
        _empty_baseline(gate),
        repo_root=tmp_path,
        reference_indexes=_refs(),
        classification_document=_classification_document(control),
        strict=True,
    )
    assert any(issue.kind == "classified_control_not_verified" for issue in issues)


def test_positive_verified_sim_effect_accepts_semantic_correctness(gate, tmp_path) -> None:
    control = _control(gate)
    contract = _verified_sim_contract(control.control_id, tmp_path)
    issues, _, _, baseline_ids = gate.audit_contracts(
        [control],
        {"contracts": [contract]},
        _empty_baseline(gate),
        repo_root=tmp_path,
        reference_indexes=_refs(),
        strict=True,
    )
    assert issues == []
    assert baseline_ids == set()


def test_negative_nonzero_influence_without_semantic_oracle_is_rejected(gate, tmp_path) -> None:
    control = _control(gate)
    contract = _verified_sim_contract(control.control_id, tmp_path)
    correctness = contract["simulation"]["correctness"]
    correctness.pop("expected_relation")
    correctness.pop("units")
    issues, _, _, _ = gate.audit_contracts(
        [control],
        {"contracts": [contract]},
        _empty_baseline(gate),
        repo_root=tmp_path,
        reference_indexes=_refs(),
    )
    kinds = {issue.kind for issue in issues}
    assert "expected_relation_invalid" in kinds
    assert "correctness_field_missing" in kinds


def test_negative_verified_ui_only_requires_disclosure_and_non_interference(gate, tmp_path) -> None:
    control = _control(gate)
    (tmp_path / "evidence.txt").write_text("ui_expected\n", encoding="utf-8")
    contract = {
        "id": "ui-control",
        "control_ids": [control.control_id],
        "effect_scope": "ui_only",
        "status": "verified",
        "intent": "Open a local disclosure panel.",
        "ui_behavior": {
            "expected_effect": "The panel becomes visible.",
            "test_ref": "evidence.txt::ui_expected",
        },
    }
    issues, _, _, _ = gate.audit_contracts(
        [control],
        {"contracts": [contract]},
        _empty_baseline(gate),
        repo_root=tmp_path,
        reference_indexes=_refs(),
    )
    kinds = {issue.kind for issue in issues}
    assert "disclosure_ref_unresolved" in kinds
    assert "non_interference_test_ref_unresolved" in kinds


def test_negative_verified_external_effect_requires_endpoint_and_failure_proof(gate, tmp_path) -> None:
    control = _control(gate)
    (tmp_path / "evidence.txt").write_text("ui_expected\n", encoding="utf-8")
    contract = {
        "id": "upload-control",
        "control_ids": [control.control_id],
        "effect_scope": "external_side_effect",
        "status": "verified",
        "intent": "Upload a signed image.",
        "ui_behavior": {
            "expected_effect": "The upload request is submitted.",
            "test_ref": "evidence.txt::ui_expected",
        },
    }
    issues, _, _, _ = gate.audit_contracts(
        [control],
        {"contracts": [contract]},
        _empty_baseline(gate),
        repo_root=tmp_path,
        reference_indexes=_refs(),
    )
    assert any(issue.kind == "external_evidence_missing" for issue in issues)


def test_negative_host_replay_cannot_claim_physical_board_correctness(gate, tmp_path) -> None:
    control = _control(gate)
    contract = _verified_sim_contract(control.control_id, tmp_path)
    contract.update(
        {
            "id": "flight-control",
            "effect_scope": "simulation_and_flight",
            "flight": {
                "verification_level": "host_replay",
                "board_payload_ref": "payload",
                "pipeline_equivalence_ref": "equivalence",
                "correctness": _evidence(tmp_path, "flight"),
            },
        }
    )
    issues, _, _, _ = gate.audit_contracts(
        [control],
        {"contracts": [contract]},
        _empty_baseline(gate),
        repo_root=tmp_path,
        reference_indexes=_refs(),
    )
    assert any(issue.kind == "physical_claim_without_measurement" for issue in issues)


def test_negative_hil_claim_rejects_analytic_oracle_and_unbound_capture(gate, tmp_path) -> None:
    control = _control(gate)
    contract = _verified_sim_contract(control.control_id, tmp_path)
    contract.update(
        {
            "id": "hil-control",
            "effect_scope": "simulation_and_flight",
            "flight": {
                "verification_level": "hil",
                "board_payload_ref": "payload",
                "pipeline_equivalence_ref": "equivalence",
                "correctness": _evidence(tmp_path, "flight", oracle_kind="analytic_formula"),
            },
        }
    )
    issues, _, _, _ = gate.audit_contracts(
        [control],
        {"contracts": [contract]},
        _empty_baseline(gate),
        repo_root=tmp_path,
        reference_indexes=_refs(),
    )
    kinds = {issue.kind for issue in issues}
    assert "physical_oracle_mismatch" in kinds
    assert "physical_evidence_field_missing" in kinds


def test_allowlisted_pending_contract_requires_real_disclosure_and_tracker(gate, tmp_path) -> None:
    control = _control(gate)
    disclosure = tmp_path / "docs" / "disclosure.md"
    disclosure.parent.mkdir(parents=True)
    disclosure.write_text("Pending hardware verification is visible to the operator.\n", encoding="utf-8")
    pending = {
        "id": "pending-upload",
        "control_ids": [control.control_id],
        "effect_scope": "flight",
        "status": "pending",
        "intent": "Upload the selected signed image.",
        "disclosure_ref": "docs/disclosure.md",
        "tracker": "J-HIL-UPLOAD",
        "next_step": "Exercise the upload on an instrumented target board.",
    }
    issues, _, _, _ = gate.audit_contracts(
        [control],
        {"contracts": [pending]},
        _empty_baseline(gate),
        repo_root=tmp_path,
        reference_indexes=_refs(),
    )
    assert issues == []

    disclosure.unlink()
    issues, _, _, _ = gate.audit_contracts(
        [control],
        {"contracts": [pending]},
        _empty_baseline(gate),
        repo_root=tmp_path,
        reference_indexes=_refs(),
    )
    assert any(issue.kind == "disclosure_ref_unresolved" for issue in issues)


def test_smoke_cli_consumes_committed_inventory_without_node_modules(gate, tmp_path) -> None:
    inventory_sha256 = "b" * 64
    inventory_path = tmp_path / "inventory.yaml"
    contracts_path = tmp_path / "contracts.yaml"
    baseline_path = tmp_path / "baseline.yaml"
    inventory_path.write_text(
        yaml.safe_dump(_inventory(["control:smoke"], inventory_sha256=inventory_sha256)),
        encoding="utf-8",
    )
    contracts_path.write_text(
        yaml.safe_dump(
            {
                "schema_version": 2,
                "registry_type": "ui_control_effect_contracts",
                "inventory_sha256": inventory_sha256,
                "contracts": [],
            }
        ),
        encoding="utf-8",
    )
    baseline_path.write_text(
        yaml.safe_dump(gate._baseline_document(["control:smoke"], inventory_sha256)),
        encoding="utf-8",
    )
    result = subprocess.run(
        [
            sys.executable,
            str(GATE_PATH),
            "--inventory",
            str(inventory_path),
            "--contracts",
            str(contracts_path),
            "--classification",
            str(tmp_path / "no-classification.yaml"),
            "--baseline",
            str(baseline_path),
            "--ratchet",
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "1 unclassified" in result.stdout
