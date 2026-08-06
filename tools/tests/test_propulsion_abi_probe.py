"""Rule #59 tests for the propulsion ABI and staging-authority gate."""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
PROBE_PATH = REPO_ROOT / "tools" / "propulsion_abi_probe.py"


@pytest.fixture()
def probe():
    spec = importlib.util.spec_from_file_location(
        "propulsion_abi_probe_under_test", PROBE_PATH
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _clean_findings() -> dict:
    return {
        "simulator_uses_static_curve": False,
        "simulator_uses_live_source": True,
        "simulator_propulsion_member_type": "IPropulsionSource",
        "orchestrator_referenced_in_run_pipeline": [],
        "orchestrator_absent_from_run_by_design": True,
        "orchestrator_header_category": "design_only",
        "orchestrator_source_category": "design_only",
        "orchestrator_in_flight_archive": False,
        "orchestrator_in_design_archive": True,
    }


def test_live_repository_satisfies_structural_contract(probe) -> None:
    findings = probe._structural_findings()
    assert probe._structural_violations(findings) == []


def test_static_curve_bypass_is_rejected(probe) -> None:
    findings = _clean_findings()
    findings["simulator_uses_static_curve"] = True
    assert any("bypasses" in issue for issue in probe._structural_violations(findings))


def test_non_design_category_is_rejected(probe) -> None:
    findings = _clean_findings()
    findings["orchestrator_header_category"] = "flight_optional"
    assert any("header CATEGORY" in issue for issue in probe._structural_violations(findings))


def test_flight_archive_membership_is_rejected(probe) -> None:
    findings = _clean_findings()
    findings["orchestrator_in_flight_archive"] = True
    findings["orchestrator_in_design_archive"] = False
    issues = probe._structural_violations(findings)
    assert any("jihad_core_flight" in issue for issue in issues)
    assert any("jihad_core_design" in issue for issue in issues)


def test_check_fails_when_numeric_baseline_is_unavailable(
    probe, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(probe, "_structural_findings", _clean_findings)
    monkeypatch.setattr(
        probe, "_thrust_baseline", lambda: (_ for _ in ()).throw(RuntimeError("missing"))
    )
    monkeypatch.setattr(sys, "argv", [str(PROBE_PATH), "--check"])
    assert probe.main() == 1
