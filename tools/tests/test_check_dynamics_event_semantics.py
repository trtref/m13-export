"""Rule #59 tests for Rule #116's dynamics-event semantics gate."""

from __future__ import annotations

import copy
import sys
from pathlib import Path

import pytest
import yaml


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import check_dynamics_event_semantics as gate  # noqa: E402


def _taxonomy() -> dict[str, list[str]]:
    return {
        "event_kind": sorted(gate.REQUIRED_KINDS),
        "status": ["enforced", "temporary_debt"],
        "predicate_operator": [
            "greater_than",
            "greater_than_or_equal",
            "less_than",
            "less_than_or_equal",
            "boolean_true",
        ],
        "evaluation_phase": [
            "pre_step",
            "post_state_update",
            "post_step",
            "substage",
            "root_solved",
            "control_tick_boundary",
        ],
        "cadence": [
            "launcher_step",
            "outer_integrator_step",
            "propulsion_step",
            "guidance_tick",
        ],
        "crossing_policy": [
            "frozen_until_next_step",
            "fire_on_first_observed_true",
            "root_solved",
            "single_transition_per_tick",
        ],
        "equality_policy": [
            "enters_on_exact",
            "holds_on_exact",
            "not_applicable",
        ],
        "visibility_phase": [
            "same_step_output",
            "next_outer_step",
            "same_control_tick",
            "next_control_tick",
        ],
    }


def _entry(kind: str, suffix: str) -> dict[str, object]:
    return {
        "id": f"test.{suffix}",
        "event_kind": kind,
        "status": "enforced",
        "owner": "test::Owner",
        "predicate": {
            "expression": "x >= threshold",
            "operator": "greater_than_or_equal",
            "source_ref": "core_cpp/src/gnc/guidance.cpp:return nav.t >= v",
        },
        "evaluation": {
            "phase": "pre_step",
            "cadence": "outer_integrator_step",
            "crossing_policy": "fire_on_first_observed_true",
            "equality_policy": "enters_on_exact",
            "visibility_phase": "same_step_output",
        },
        "ownership": {
            "before": "owner_before",
            "during": "event_boundary",
            "after": "owner_after",
        },
        "boundary_cases": {
            "below": {
                "delta_steps": -1,
                "expected_fire": False,
                "test_ref": "core_cpp/tests/test_gnc_guidance.cpp:TimeSinceStartGuardAdvances",
            },
            "exact": {
                "delta_steps": 0,
                "expected_fire": True,
                "test_ref": "core_cpp/tests/test_gnc_guidance.cpp:RangeGuardUsesTimeAlignedTargetAndEstimatedNav",
            },
            "above": {
                "delta_steps": 1,
                "expected_fire": True,
                "test_ref": "core_cpp/tests/test_gnc_guidance.cpp:AdvancesOnAltitudeAbove",
            },
        },
        "dense_trace": {
            "samples_before": 2,
            "samples_after": 2,
            "dt_source_ref": "core_cpp/tests/test_gnc_guidance.cpp:make_nav_t_alt",
            "required_fields": ["time_s", "event_value", "owner", "visible_state"],
            "proof_ref": "core_cpp/tests/test_gnc_guidance.cpp:AtMostOneAuthoredTransitionPerTick",
        },
        "legacy_parity": {"required": False},
    }


def _registry() -> dict[str, object]:
    return {
        "schema_version": 1,
        "taxonomy": _taxonomy(),
        "required_event_kinds": sorted(gate.REQUIRED_KINDS),
        "scope_roots": ["core_cpp/src/sim", "core_cpp/src/dynamics", "core_cpp/src/gnc"],
        "entries": [
            _entry(kind, kind.replace("_", "-")) for kind in sorted(gate.REQUIRED_KINDS)
        ],
    }


def _write(path: Path, data: object) -> None:
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")


def test_positive_complete_registry_passes(tmp_path: Path) -> None:
    path = tmp_path / "registry.yaml"
    _write(path, _registry())
    assert gate.run_audit(path)["issues"] == []


def test_negative_missing_required_kind_is_detected(tmp_path: Path) -> None:
    data = _registry()
    data["entries"] = data["entries"][:-1]  # type: ignore[index]
    path = tmp_path / "registry.yaml"
    _write(path, data)
    issues = gate.run_audit(path)["issues"]
    assert any("lack an enforced contract" in issue for issue in issues)


def test_negative_invalid_taxonomy_is_detected(tmp_path: Path) -> None:
    data = _registry()
    data["taxonomy"]["event_kind"].append("free_form_event")  # type: ignore[index]
    path = tmp_path / "registry.yaml"
    _write(path, data)
    issues = gate.run_audit(path)["issues"]
    assert any("closed Rule #116 founding set" in issue for issue in issues)


def test_negative_boundary_triplet_and_signs_are_detected() -> None:
    entry = _entry("burnout", "burnout")
    entry["boundary_cases"]["below"]["delta_steps"] = 0  # type: ignore[index]
    entry["boundary_cases"].pop("above")  # type: ignore[union-attr]
    issues = gate._validate_entry(entry, _taxonomy())
    assert any("exactly below/exact/above" in issue for issue in issues)


def test_negative_exact_equality_mismatch_is_detected() -> None:
    entry = _entry("ignition", "ignition")
    entry["boundary_cases"]["exact"]["expected_fire"] = False  # type: ignore[index]
    issues = gate._validate_entry(entry, _taxonomy())
    assert any("enters_on_exact requires" in issue for issue in issues)


def test_negative_strict_operator_cannot_enter_on_exact() -> None:
    entry = _entry("guidance_mode_switch", "guidance")
    entry["predicate"]["operator"] = "greater_than"  # type: ignore[index]
    issues = gate._validate_entry(entry, _taxonomy())
    assert any("strict predicate operator conflicts" in issue for issue in issues)


def test_negative_dense_trace_requires_two_samples_and_fields() -> None:
    entry = _entry("launcher_transition", "launcher")
    entry["dense_trace"]["samples_before"] = 1  # type: ignore[index]
    entry["dense_trace"]["required_fields"] = ["time_s"]  # type: ignore[index]
    issues = gate._validate_entry(entry, _taxonomy())
    assert any("samples_before" in issue for issue in issues)
    assert any("required_fields" in issue for issue in issues)


def test_negative_missing_source_fragment_is_detected() -> None:
    entry = _entry("separation", "separation")
    entry["predicate"]["source_ref"] = (  # type: ignore[index]
        "core_cpp/src/gnc/guidance.cpp:not_a_real_rule_116_fragment"
    )
    issues = gate._validate_entry(entry, _taxonomy())
    assert any("fragment" in issue and "absent" in issue for issue in issues)


def test_positive_temporary_debt_is_exact_and_dated() -> None:
    entry = _entry("burnout", "burnout-debt")
    entry.update(
        status="temporary_debt",
        tracker="MOCK_DEBT::event-boundary-proof",
        remove_by_session="J-RULE116.BURNOUT-PROOF",
        rationale=(
            "The physical bench trace is unavailable; the exact source and "
            "boundary tests remain registered until the named session."
        ),
    )
    assert gate._validate_entry(entry, _taxonomy()) == []


def test_negative_temporary_debt_cannot_be_permanent() -> None:
    entry = _entry("burnout", "burnout-debt")
    entry["status"] = "temporary_debt"
    issues = gate._validate_entry(entry, _taxonomy())
    assert any("requires tracker" in issue for issue in issues)
    assert any("remove_by_session" in issue for issue in issues)
    assert any("rationale" in issue for issue in issues)


def test_duplicate_id_is_detected(tmp_path: Path) -> None:
    data = _registry()
    data["entries"][1]["id"] = data["entries"][0]["id"]  # type: ignore[index]
    path = tmp_path / "registry.yaml"
    _write(path, data)
    assert any("duplicate registry id" in issue for issue in gate.run_audit(path)["issues"])


def test_malformed_yaml_fails_loud(tmp_path: Path) -> None:
    path = tmp_path / "registry.yaml"
    path.write_text("entries: [unterminated", encoding="utf-8")
    issues = gate.run_audit(path)["issues"]
    assert any("malformed" in issue and "ParserError" in issue for issue in issues)


def test_cli_check_report_and_json_modes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    data = _registry()
    broken = copy.deepcopy(data)
    broken["entries"] = []
    path = tmp_path / "registry.yaml"
    _write(path, broken)
    assert gate.main(["--check", "--registry", str(path)]) == 1
    assert "F116" in capsys.readouterr().out
    assert gate.main(["--report", "--registry", str(path)]) == 0
    assert gate.main(["--json", "--registry", str(path)]) == 0


def test_live_repo_smoke() -> None:
    result = gate.run_audit()
    assert result["issues"] == [], result["issues"]
    assert result["summary"]["entries"] >= len(gate.REQUIRED_KINDS)
    assert result["summary"]["debt"] == 0
