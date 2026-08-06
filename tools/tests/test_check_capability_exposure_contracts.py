"""Rule #59 tests for the Rule #47 atomic capability-exposure gate."""
from __future__ import annotations

import sys
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
TOOLS = REPO_ROOT / "tools"
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

import check_capability_exposure_contracts as gate  # noqa: E402


def _ref(tmp_path: Path, relative: str, token: str) -> str:
    path = tmp_path / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"prefix {token} suffix\n", encoding="utf-8")
    return f"{relative}:{token}"


def _operator_payload(tmp_path: Path) -> dict:
    layers = {
        layer: [_ref(tmp_path, f"{layer}.txt", f"{layer}-token")]
        for layer in gate.DEFAULT_OPERATOR_LAYERS
    }
    return {
        "schema_version": 1,
        "taxonomy": {
            "kind": sorted(gate.VALID_KINDS),
            "audience": sorted(gate.VALID_AUDIENCES),
            "status": sorted(gate.VALID_STATUSES),
        },
        "required_operator_layers": list(gate.DEFAULT_OPERATOR_LAYERS),
        "entries": [
            {
                "id": "new-integrator",
                "kind": "enum_value",
                "audience": "operator",
                "status": "enforced",
                "owner": "simulation",
                "rationale": "Operator chooses this numerical method at runtime.",
                "layers": layers,
                "tests": {
                    "ui": [_ref(tmp_path, "ui_test.txt", "ui-proof")],
                    "e2e": [_ref(tmp_path, "e2e_test.txt", "e2e-proof")],
                },
                "atomic_change": True,
            }
        ],
    }


def _write_registry(tmp_path: Path, payload: dict) -> Path:
    registry = tmp_path / "registry.yaml"
    registry.write_text(yaml.safe_dump(payload, sort_keys=False), encoding="utf-8")
    return registry


def test_operator_contract_passes_with_all_layers(monkeypatch, tmp_path):
    monkeypatch.setattr(gate, "ROOT", tmp_path)
    result = gate.run_audit(_write_registry(tmp_path, _operator_payload(tmp_path)))
    assert result["issues"] == []


def test_operator_missing_binding_layer_fails(monkeypatch, tmp_path):
    monkeypatch.setattr(gate, "ROOT", tmp_path)
    payload = _operator_payload(tmp_path)
    del payload["entries"][0]["layers"]["binding"]
    result = gate.run_audit(_write_registry(tmp_path, payload))
    assert any("layers.binding" in issue for issue in result["issues"])


def test_operator_missing_ui_test_fails(monkeypatch, tmp_path):
    monkeypatch.setattr(gate, "ROOT", tmp_path)
    payload = _operator_payload(tmp_path)
    payload["entries"][0]["tests"]["ui"] = []
    result = gate.run_audit(_write_registry(tmp_path, payload))
    assert any("tests.ui" in issue for issue in result["issues"])


def test_operator_must_be_atomic(monkeypatch, tmp_path):
    monkeypatch.setattr(gate, "ROOT", tmp_path)
    payload = _operator_payload(tmp_path)
    payload["entries"][0]["atomic_change"] = False
    result = gate.run_audit(_write_registry(tmp_path, payload))
    assert any("atomic_change: true" in issue for issue in result["issues"])


def test_missing_reference_fragment_fails(monkeypatch, tmp_path):
    monkeypatch.setattr(gate, "ROOT", tmp_path)
    payload = _operator_payload(tmp_path)
    payload["entries"][0]["layers"]["server"] = ["server.txt:not-present"]
    result = gate.run_audit(_write_registry(tmp_path, payload))
    assert any("not-present" in issue for issue in result["issues"])


def _internal_payload(tmp_path: Path) -> dict:
    return {
        "schema_version": 1,
        "taxonomy": {
            "kind": sorted(gate.VALID_KINDS),
            "audience": sorted(gate.VALID_AUDIENCES),
            "status": sorted(gate.VALID_STATUSES),
        },
        "required_operator_layers": list(gate.DEFAULT_OPERATOR_LAYERS),
        "entries": [
            {
                "id": "internal-solver-probe",
                "kind": "capability",
                "audience": "internal_only",
                "status": "enforced",
                "owner": "simulation",
                "rationale": "Diagnostic probe is restricted to an offline developer workflow.",
                "implementation": [
                    _ref(tmp_path, "core/internal.cpp", "InternalSolverProbe")
                ],
                "public_leak_guard": {
                    "forbidden_tokens": ["InternalSolverProbe", "internal-solver-probe"],
                    "roots": ["public"],
                },
            }
        ],
    }


def test_internal_contract_passes_when_public_roots_are_clean(monkeypatch, tmp_path):
    monkeypatch.setattr(gate, "ROOT", tmp_path)
    (tmp_path / "public").mkdir()
    (tmp_path / "public" / "ui.ts").write_text("export const safe = true\n")
    result = gate.run_audit(_write_registry(tmp_path, _internal_payload(tmp_path)))
    assert result["issues"] == []


def test_internal_token_leak_fails_closed(monkeypatch, tmp_path):
    monkeypatch.setattr(gate, "ROOT", tmp_path)
    (tmp_path / "public").mkdir()
    (tmp_path / "public" / "ui.ts").write_text(
        "export const choice = 'internal-solver-probe'\n"
    )
    result = gate.run_audit(_write_registry(tmp_path, _internal_payload(tmp_path)))
    assert any("leaked into public surface" in issue for issue in result["issues"])


def test_internal_requires_public_leak_guard(monkeypatch, tmp_path):
    monkeypatch.setattr(gate, "ROOT", tmp_path)
    payload = _internal_payload(tmp_path)
    del payload["entries"][0]["public_leak_guard"]
    result = gate.run_audit(_write_registry(tmp_path, payload))
    assert any("requires public_leak_guard" in issue for issue in result["issues"])


def test_invalid_closed_taxonomy_fails(monkeypatch, tmp_path):
    monkeypatch.setattr(gate, "ROOT", tmp_path)
    payload = _operator_payload(tmp_path)
    payload["entries"][0]["audience"] = "sometimes-public"
    result = gate.run_audit(_write_registry(tmp_path, payload))
    assert any("invalid audience" in issue for issue in result["issues"])


def test_duplicate_ids_fail(monkeypatch, tmp_path):
    monkeypatch.setattr(gate, "ROOT", tmp_path)
    payload = _operator_payload(tmp_path)
    payload["entries"].append(dict(payload["entries"][0]))
    result = gate.run_audit(_write_registry(tmp_path, payload))
    assert any("duplicate registry id" in issue for issue in result["issues"])


def test_live_registry_passes():
    result = gate.run_audit()
    assert result["issues"] == []
    assert result["summary"]["entries"] >= 1
