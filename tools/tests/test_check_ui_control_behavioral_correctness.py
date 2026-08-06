from __future__ import annotations

from copy import deepcopy
from pathlib import Path

import pytest
import yaml

from tools import check_ui_control_behavioral_correctness as gate


@pytest.fixture(scope="module")
def live_documents():
    loader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)

    def load(path: Path):
        return yaml.load(path.read_text(encoding="utf-8"), Loader=loader)

    return tuple(
        load(path)
        for path in (
            gate.CORRECTNESS_PATH,
            gate.BASELINE_PATH,
            gate.INVENTORY_PATH,
            gate.CLASSIFICATION_PATH,
            gate.STRUCTURAL_PATH,
            gate.INFLUENCE_PATH,
            gate.CONTRACTS_PATH,
            gate.EVIDENCE_PATH,
        )
    )


def test_positive_live_document_and_baseline_are_valid(live_documents):
    document, baseline, inventory, classification, structural, influence, contracts, evidence = (
        live_documents
    )
    assert (
        gate.validate_document(
            document, inventory, classification, structural, influence, contracts, evidence
        )
        == []
    )
    assert gate.validate_baseline(document, baseline) == []


def test_negative_tampered_correctness_digest_is_rejected(live_documents):
    document, _, inventory, classification, structural, influence, contracts, evidence = (
        live_documents
    )
    tampered = deepcopy(document)
    tampered["correctness_sha256"] = "0" * 64
    issues = gate.validate_document(
        tampered, inventory, classification, structural, influence, contracts, evidence
    )
    assert any("correctness_sha256" in issue for issue in issues)


def test_negative_duplicate_instance_identity_is_rejected(live_documents):
    document, _, inventory, classification, structural, influence, contracts, evidence = (
        live_documents
    )
    tampered = deepcopy(document)
    tampered["instance_correctness"].append(deepcopy(tampered["instance_correctness"][0]))
    issues = gate.validate_document(
        tampered, inventory, classification, structural, influence, contracts, evidence
    )
    assert any("coverage" in issue or "duplicate" in issue for issue in issues)


def test_negative_unreviewed_verified_status_is_rejected(live_documents):
    document, _, inventory, classification, structural, influence, contracts, evidence = (
        live_documents
    )
    tampered = deepcopy(document)
    row = tampered["definition_correctness"][0]
    row["status"] = "verified_correct"
    row["verification_boundary"] = "full_behavioral_correctness"
    issues = gate.validate_document(
        tampered, inventory, classification, structural, influence, contracts, evidence
    )
    assert any("dimensions" in issue or "contract" in issue for issue in issues)


def test_edge_new_unverified_identity_is_blocked_by_ratchet():
    previous = {"findings": []}
    current = {"findings": [{"instance_id": "new", "status": "unverified"}]}
    assert gate.compare_with_base(current, previous) == [
        "new not-verified behavioral identity: new"
    ]


def test_negative_status_regression_is_blocked_by_ratchet():
    previous = {"findings": [{"instance_id": "x", "status": "influence_evidence_only"}]}
    current = {"findings": [{"instance_id": "x", "status": "evidence_failed"}]}
    issues = gate.compare_with_base(current, previous)
    assert issues == ["behavioral status regression: x influence_evidence_only->evidence_failed"]


def test_positive_status_improvement_is_allowed_by_ratchet():
    previous = {"findings": [{"instance_id": "x", "status": "evidence_failed"}]}
    current = {"findings": [{"instance_id": "x", "status": "influence_evidence_only"}]}
    assert gate.compare_with_base(current, previous) == []


def test_edge_tampered_evidence_source_hash_is_rejected(live_documents):
    document, _, inventory, classification, structural, influence, contracts, evidence = (
        live_documents
    )
    tampered = deepcopy(evidence)
    tampered["suites"][0]["source_sha256"] = "0" * 64
    issues = gate.validate_document(
        document, inventory, classification, structural, influence, contracts, tampered
    )
    assert any("source hash stale" in issue for issue in issues)


def test_smoke_live_baseline_contains_all_unverified_instances(live_documents):
    document, baseline, *_ = live_documents
    assert baseline["count"] == len(gate.unresolved_findings(document))
    assert baseline["findings"] == gate.unresolved_findings(document)
