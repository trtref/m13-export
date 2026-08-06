from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "tools" / "codegen_hardware_approval_gate.py"


def _module():
    spec = importlib.util.spec_from_file_location("hardware_approval_codegen", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_contract_declares_identity_and_server_authored_waiver_fields() -> None:
    contract = _module().load_contract()
    assert [field["name"] for field in contract["identity_fields"]] == [
        "configurationId",
        "version",
        "configurationHash",
        "topologyFingerprint",
        "signedHash",
    ]
    assert contract["waiver"]["server_authored_fields"] == ["actor", "timestamp"]


def test_contract_forbids_error_waiver_and_requires_warning_reason() -> None:
    contract = _module().load_contract()
    assert contract["finding"]["forbidden_severity"] == "error"
    assert contract["finding"]["waivable_severity"] == "warning"
    assert contract["waiver"]["reason_min_length"] == 1
    assert contract["waiver"]["reason_max_length"] == 500


def test_parity_corpus_is_adversarial_and_uniquely_named() -> None:
    corpus = _module().load_contract()["parity_corpus"]
    names = [case["name"] for case in corpus]
    assert len(corpus) >= 10
    assert len(names) == len(set(names))
    assert {"boolean-version", "error-is-never-waivable", "unknown-waiver"} <= set(names)


def test_typescript_is_generated_with_contract_and_corpus() -> None:
    output = _module().render_typescript()
    assert "validateHardwareApprovalPayload" in output
    assert "HARDWARE_APPROVAL_PARITY_CORPUS" in output
    assert "ALLOWED_WAIVER_KEYS" in output
    assert "actor" not in output.split("const ALLOWED_WAIVER_KEYS", 1)[1].split(";", 1)[0]


def test_python_is_generated_with_same_contract_and_corpus() -> None:
    module = _module()
    contract = module.load_contract()
    output = module.render_python(contract)
    assert "validate_hardware_approval_payload" in output
    assert contract["contract_id"] in output
    assert all(case["name"] in output for case in contract["parity_corpus"])


def test_invalid_contract_field_kind_fails_loud(tmp_path: Path) -> None:
    module = _module()
    contract = module.load_contract()
    contract["identity_fields"][0]["kind"] = "opaque"
    path = tmp_path / "invalid.json"
    path.write_text(json.dumps(contract), encoding="utf-8")
    with pytest.raises(RuntimeError, match="unsupported identity field kind"):
        module.load_contract(path)


def test_missing_or_stale_generated_output_is_detected(tmp_path: Path) -> None:
    module = _module()
    path = tmp_path / "generated.ts"
    assert module._is_current(path, "expected") is False
    path.write_text("stale", encoding="utf-8")
    assert module._is_current(path, "expected") is False
    path.write_text("expected", encoding="utf-8")
    assert module._is_current(path, "expected") is True


def test_committed_generated_outputs_are_current() -> None:
    assert _module().main(["--check"]) == 0
