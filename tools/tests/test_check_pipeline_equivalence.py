"""Rule #59 tests for ``tools/check_pipeline_equivalence.py``.

The gate enforces Rule #101 registry hygiene. These tests exercise the
gate itself, not the host-replay helper tests that live under
``py_glue/tests``.
"""
from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
GATE_PATH = REPO_ROOT / "tools" / "check_pipeline_equivalence.py"


def _load_gate():
    spec = importlib.util.spec_from_file_location("check_pipeline_equivalence", GATE_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _entry(tmp_path: Path, *, status: str = "wired", field: str = "control.pid.kp") -> dict:
    test_file = tmp_path / "test_pipeline_equivalence_pid_kp.py"
    test_file.write_text("def test_x():\n    assert 'pid_kp'\n", encoding="utf-8")
    return {
        "id": "pid-kp-fin-command",
        "audience_field": field,
        "failure_mode": "silent_backdoor",
        "baseline_scenario": "qabthah1_reference",
        "perturbation": {"baseline": 2.5, "perturbed": 5.0},
        "observable": "fin_cmd_deg",
        "expected_delta_threshold": 0.5,
        "tolerance_pct": 10.0,
        "test_path": str(test_file),
        "status": status,
    }


def _write_yaml(path: Path, payload: dict) -> Path:
    path.write_text(yaml.safe_dump(payload, sort_keys=False), encoding="utf-8")
    return path


def _run_with(
    tmp_path: Path,
    registry_payload: dict,
    allow_payload: dict | None = None,
    *,
    scope: list[str] | None = None,
):
    gate = _load_gate()
    registry = _write_yaml(tmp_path / "PIPELINE_EQUIVALENCE_REGISTRY.yaml", registry_payload)
    allow = _write_yaml(
        tmp_path / "PIPELINE_EQUIVALENCE_ALLOW_LIST.yaml",
        allow_payload or {"schema_version": 1, "entries": []},
    )
    gate.REGISTRY_PATH = registry
    gate.ALLOW_LIST_PATH = allow
    gate.COVERAGE_SCOPE_OVERRIDE = scope if scope is not None else []
    return gate.run_checks()


def test_live_registry_passes() -> None:
    gate = _load_gate()
    summary = gate.run_checks()
    assert summary["issues"] == []
    assert summary["registry_entry_count"] >= 1


def test_live_scope_is_active_gnc_not_contained_execution_or_run_request() -> None:
    gate = _load_gate()
    fields = gate._discover_active_qualified_package_fields()
    assert "flight_gnc.runtime_parameters.path" in fields
    assert not any(field.startswith("flight_execution.") for field in fields)
    assert "launch_pitch_deg" not in fields
    assert "mission_type" not in fields


def test_active_scope_discovery_does_not_boot_server_auth(monkeypatch) -> None:
    gate = _load_gate()
    monkeypatch.delenv("JIHAD_AUTH_SECRET", raising=False)
    fields = gate._discover_active_qualified_package_fields()
    assert "flight_gnc.schema_version" in fields
    assert not any(field.startswith("flight_execution.") for field in fields)


def test_negative_wired_entry_requires_existing_test_path(tmp_path: Path) -> None:
    entry = _entry(tmp_path)
    entry["test_path"] = str(tmp_path / "missing.py")
    summary = _run_with(tmp_path, {"schema_version": 1, "entries": [entry]})
    assert any("test_path does not exist" in issue for issue in summary["issues"])


def test_negative_wired_test_must_reference_field_token(tmp_path: Path) -> None:
    entry = _entry(tmp_path, field="guidance.pn_gain")
    summary = _run_with(tmp_path, {"schema_version": 1, "entries": [entry]})
    assert any("does not reference field token" in issue for issue in summary["issues"])


def test_negative_baseline_and_perturbed_must_differ(tmp_path: Path) -> None:
    entry = _entry(tmp_path, status="pending")
    entry["perturbation"] = {"baseline": 2.5, "perturbed": 2.5}
    summary = _run_with(tmp_path, {"schema_version": 1, "entries": [entry]})
    assert summary["issues"] == []
    assert any("baseline == perturbation.perturbed" in issue for issue in summary["soft_issues"])


def test_negative_zero_threshold_is_rejected(tmp_path: Path) -> None:
    entry = _entry(tmp_path)
    entry["expected_delta_threshold"] = 0
    summary = _run_with(tmp_path, {"schema_version": 1, "entries": [entry]})
    assert any("expected_delta_threshold must be > 0" in issue for issue in summary["issues"])


def test_negative_invalid_tolerance_is_rejected(tmp_path: Path) -> None:
    entry = _entry(tmp_path)
    entry["tolerance_pct"] = 0
    summary = _run_with(tmp_path, {"schema_version": 1, "entries": [entry]})
    assert any("tolerance_pct must be in" in issue for issue in summary["issues"])


def test_negative_allow_list_requires_meaningful_rationale(tmp_path: Path) -> None:
    allow_payload = {
        "schema_version": 1,
        "entries": [
            {
                "id": "display-chip",
                "audience_field": "ui.display_only",
                "audience": "display_only",
                "rationale": "short",
            }
        ],
    }
    summary = _run_with(tmp_path, {"schema_version": 1, "entries": []}, allow_payload)
    assert any("rationale too short" in issue for issue in summary["issues"])


def test_coverage_prefixes_count_as_audited(tmp_path: Path) -> None:
    allow_payload = {
        "schema_version": 1,
        "entries": [
            {
                "id": "sim-timing-controls",
                "audience_field": "dt",
                "audience": "sim_only",
                "rationale": "Simulation time-step controls do not enter the flight binary.",
            },
            {
                "id": "guidance-params-family",
                "audience_field": "guidance_params",
                "covered_prefixes": ["guidance_params"],
                "audience": "expert_only",
                "rationale": "Guidance scalars are tracked as a family until per-law adapters close.",
                "permanent": False,
                "remove_by_session": "J-PIPELINE.E2E.17.7.GUIDANCE-WIDER-SWEEP",
            },
        ],
    }
    summary = _run_with(
        tmp_path,
        {"schema_version": 1, "entries": []},
        allow_payload,
        scope=["dt", "guidance_params.pn_gain", "guidance_params.accel_cmd_max"],
    )
    assert summary["issues"] == []
    assert summary["coverage"]["coverage_pct"] == 100.0


def test_negative_coverage_below_threshold_blocks(tmp_path: Path) -> None:
    allow_payload = {
        "schema_version": 1,
        "entries": [
            {
                "id": "sim-timing-controls",
                "audience_field": "dt",
                "audience": "sim_only",
                "rationale": "Simulation time-step controls do not enter the flight binary.",
            }
        ],
    }
    summary = _run_with(
        tmp_path,
        {"schema_version": 1, "entries": []},
        allow_payload,
        scope=["dt", "duration", "guidance_params.pn_gain"],
    )
    assert any("coverage below threshold" in issue for issue in summary["issues"])
    assert summary["coverage"]["coverage_pct"] == 33.33


def test_cli_json_emits_live_summary() -> None:
    result = subprocess.run(
        [sys.executable, str(GATE_PATH), "--json"],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0
    assert '"rule": "Rule #101' in result.stdout
