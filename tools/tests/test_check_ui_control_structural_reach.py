"""Rule #59 tests for the UI structural-reach ratchet."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest


REPO_ROOT = Path(__file__).resolve().parents[2]
GATE_PATH = REPO_ROOT / "tools/check_ui_control_structural_reach.py"


def _load_gate():
    spec = importlib.util.spec_from_file_location("check_ui_control_structural_reach", GATE_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture()
def gate():
    return _load_gate()


def _fixture(gate, *, status: str = "partial"):
    inventory = {
        "registry_type": "generated_ui_control_inventory",
        "inventory_sha256": "a" * 64,
        "definitions": [{"id": "definition-1"}],
        "instances": [{"id": "instance-1", "definition_id": "definition-1"}],
    }
    classification = {
        "registry_type": "generated_ui_control_classification",
        "classification_sha256": "b" * 64,
    }
    document = {
        "schema_version": 1,
        "registry_type": "generated_ui_control_structural_reach",
        "source_registries": {
            "inventory_sha256": inventory["inventory_sha256"],
            "classification_sha256": classification["classification_sha256"],
        },
        "errors": [],
        "definition_reach": [
            {
                "definition_id": "definition-1",
                "effect_scope": "simulation",
                "status": status,
                "verification_boundary": "structural_only_not_behavioral_correctness",
            }
        ],
        "instance_reach": [
            {
                "instance_id": "instance-1",
                "definition_id": "definition-1",
                "effect_scope": "simulation",
                "status": status,
            }
        ],
    }
    document["reach_sha256"] = gate.builder._semantic_sha(document, {"reach_sha256"})
    return document, inventory, classification


def test_positive_valid_document_and_exact_baseline_pass(gate) -> None:
    document, inventory, classification = _fixture(gate)
    assert gate.validate_document(document, inventory, classification) == []
    baseline = gate.build_baseline(document)
    assert gate.validate_baseline(document, baseline) == []
    assert baseline["count"] == 1


def test_negative_tampered_reach_hash_and_duplicate_identity_fail(gate) -> None:
    document, inventory, classification = _fixture(gate)
    document["reach_sha256"] = "0" * 64
    document["instance_reach"].append(dict(document["instance_reach"][0]))
    issues = gate.validate_document(document, inventory, classification)
    assert any("reach_sha256" in issue for issue in issues)
    assert any("duplicate instance" in issue for issue in issues)


def test_edge_tampered_baseline_digest_is_rejected(gate) -> None:
    document, _inventory, _classification = _fixture(gate)
    baseline = gate.build_baseline(document)
    baseline["findings_sha256"] = "f" * 64
    issues = gate.validate_baseline(document, baseline)
    assert any("findings_sha256" in issue for issue in issues)


def test_negative_new_incomplete_identity_is_blocked(gate) -> None:
    document, _inventory, _classification = _fixture(gate)
    previous = gate.build_baseline(document)
    current = dict(previous)
    current["findings"] = [
        *previous["findings"],
        {
            "instance_id": "instance-new",
            "definition_id": "definition-new",
            "effect_scope": "flight",
            "status": "partial",
        },
    ]
    issues = gate.compare_with_base(current, previous)
    assert issues == ["new incomplete control instance: instance-new (partial)"]


def test_positive_resolution_or_orphan_to_partial_is_allowed(gate) -> None:
    previous = {
        "findings": [
            {"instance_id": "resolved", "status": "partial"},
            {"instance_id": "improved", "status": "orphan"},
        ]
    }
    current = {"findings": [{"instance_id": "improved", "status": "partial"}]}
    assert gate.compare_with_base(current, previous) == []


def test_negative_partial_to_wrong_consumer_is_status_regression(gate) -> None:
    previous = {"findings": [{"instance_id": "x", "status": "partial"}]}
    current = {"findings": [{"instance_id": "x", "status": "wrong_consumer"}]}
    issues = gate.compare_with_base(current, previous)
    assert issues == ["structural status regression for x: partial -> wrong_consumer"]


def test_smoke_live_repository_ratchet_passes() -> None:
    result = subprocess.run(
        [sys.executable, str(GATE_PATH), "--ratchet"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "2731 instances" in result.stdout
