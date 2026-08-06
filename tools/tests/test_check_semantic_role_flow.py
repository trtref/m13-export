"""Rule #59 — unit tests for `tools/check_semantic_role_flow.py` (Rule #110).

The gate validates `docs/system/SEMANTIC_ROLE_REGISTRY.yaml`: every
value-carrying edge across a semantic boundary must respect the causal-role
flow matrix, or declare + test an explicit semantic_conversion. The founding
incident — an `evaluation_threshold` (success_radius_m) fanned out onto a
`physical_geometry`/`termination_condition` (target.radius_m) — is frozen here
as a malicious fixture so the gate proves it would reject the general form.

Includes the mandatory malicious fixtures (plan Phase 4):
  * role swap / incompatible-role edge
  * fan-out to two conflicting roles (the founding anti-pattern)
  * declared conversion without a negative test
  * allow-list entry without remove_by_session
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
GATE_PATH = REPO_ROOT / "tools" / "check_semantic_role_flow.py"


def _load_gate():
    spec = importlib.util.spec_from_file_location("check_semantic_role_flow", GATE_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture()
def gate():
    return _load_gate()


# Minimal flow matrix mirroring the registry defaults for isolated edge tests.
FLOW = {
    "evaluation_threshold": ["evaluation_threshold", "verdict", "display_only"],
    "physical_geometry": [
        "physical_geometry",
        "termination_condition",
        "plant_input",
        "verdict",
        "display_only",
    ],
    "measurement": ["measurement", "derived_metric", "verdict", "display_only"],
    "termination_condition": [
        "termination_condition",
        "measurement",
        "verdict",
        "display_only",
    ],
}


def _field(**overrides):
    base = {
        "id": "f",
        "field": "RunRequest.success_radius_m",
        "causal_role": "evaluation_threshold",
        "means": "accuracy threshold",
        "does_not_mean": "footprint",
        "allowed_sinks": ["evaluation_threshold", "verdict", "display_only"],
        "forbidden_sinks": [
            "plant_input",
            "control_command",
            "initial_condition",
            "termination_condition",
            "physical_geometry",
            "measurement",
        ],
        "status": "enforced",
    }
    base.update(overrides)
    return base


def _mapping(**overrides):
    base = {
        "id": "m",
        "source": "MissReport.miss_distance_m",
        "source_role": "measurement",
        "sink": "MissReport.hit",
        "sink_role": "verdict",
        "site": "py_glue/m13_py/server/app.py::_build_miss_report",
        "semantic_conversion": None,
        "status": "enforced",
    }
    base.update(overrides)
    return base


# ── 1. Positive: the live registry passes ──────────────────────────────────
def test_live_registry_has_no_blocking_issues(gate) -> None:
    summary = gate.run_checks()
    assert summary["issues"] == [], summary["issues"]


# ── 2. Taxonomy integrity ──────────────────────────────────────────────────
def test_bad_taxonomy_is_flagged(gate) -> None:
    issues = gate._check_taxonomy({"roles": ["only_one"], "flow_matrix": {}})
    assert any("taxonomy" in i for i in issues)


def test_flow_matrix_unknown_role_flagged(gate) -> None:
    reg = {
        "roles": gate.CANONICAL_ROLES,
        "flow_matrix": {"evaluation_threshold": ["not_a_role"]},
    }
    issues = gate._check_taxonomy(reg)
    assert any("not in taxonomy" in i for i in issues)


# ── 3. Field entry validation ──────────────────────────────────────────────
def test_missing_field_keys_flagged(gate) -> None:
    hard, _ = gate._check_field_entry({"id": "x"}, "")
    assert any("missing required keys" in i for i in hard)


def test_unknown_causal_role_flagged(gate) -> None:
    hard, _ = gate._check_field_entry(_field(causal_role="bogus"), "")
    assert any("not in taxonomy" in i for i in hard)


def test_allowed_forbidden_overlap_flagged(gate) -> None:
    hard, _ = gate._check_field_entry(
        _field(allowed_sinks=["verdict"], forbidden_sinks=["verdict"]), ""
    )
    assert any("cannot be both" in i for i in hard)


def test_evaluation_threshold_must_forbid_execution_roles(gate) -> None:
    # MALICIOUS: an evaluation_threshold that forgets to forbid termination.
    hard, _ = gate._check_field_entry(
        _field(forbidden_sinks=["plant_input"]), ""
    )
    assert any("must forbid every" in i for i in hard)


# ── 4. Flow compatibility (role swap / incompatible edge) ──────────────────
def test_measurement_to_verdict_is_allowed(gate) -> None:
    hard, _ = gate._check_mapping_entry(_mapping(), FLOW)
    assert hard == []


def test_threshold_to_termination_edge_is_forbidden(gate) -> None:
    # MALICIOUS role-swap: evaluation_threshold -> termination_condition.
    bad = _mapping(
        id="role-swap",
        source="RunRequest.success_radius_m",
        source_role="evaluation_threshold",
        sink="StationaryTargetSpec.radius_m",
        sink_role="termination_condition",
    )
    hard, _ = gate._check_mapping_entry(bad, FLOW)
    assert any("Forbidden causal edge" in i for i in hard)


def test_conversion_without_negative_test_flagged(gate) -> None:
    # A declared re-interpretation must be proven non-circular.
    bad = _mapping(
        id="unproven-conversion",
        source_role="evaluation_threshold",
        sink_role="physical_geometry",
        semantic_conversion="reinterpret CEP as footprint",
        negative_test=None,
    )
    hard, _ = gate._check_mapping_entry(bad, FLOW)
    assert any("no negative_test" in i for i in hard)


# ── 5. Fan-out to conflicting roles (the founding anti-pattern) ────────────
def test_fanout_to_conflicting_roles_flagged(gate) -> None:
    # MALICIOUS: one source used BOTH as grading threshold AND as termination.
    mappings = [
        _mapping(
            id="a",
            source="RecommendedMission.acceptance.success_radius_m",
            source_role="evaluation_threshold",
            sink="MissReport.hit",
            sink_role="verdict",
        ),
        _mapping(
            id="b",
            source="RecommendedMission.acceptance.success_radius_m",
            source_role="evaluation_threshold",
            sink="StationaryTargetSpec.radius_m",
            sink_role="termination_condition",
        ),
    ]
    issues = gate._check_fanout(mappings)
    assert any("founding circular-verdict anti-pattern" in i for i in issues)


def test_no_fanout_when_roles_consistent(gate) -> None:
    mappings = [
        _mapping(id="a", sink_role="verdict"),
        _mapping(id="b", sink_role="display_only"),
    ]
    assert gate._check_fanout(mappings) == []


# ── 6. Allow-list sunset ───────────────────────────────────────────────────
def test_allow_entry_without_remove_by_session_flagged(gate) -> None:
    # MALICIOUS: a permanent semantic-role exemption.
    entry = {
        "id": "perma",
        "edge": "A.x -> B.y",
        "mapping_id": "m",
        "reason": "we will fix it later, promise, this is a long enough reason",
        "risk": "circular verdict",
        "owner": "someone",
        # remove_by_session deliberately absent
    }
    issues = gate._check_allow_entry(entry)
    assert any("remove_by_session is mandatory" in i for i in issues)


def test_allow_entry_short_reason_flagged(gate) -> None:
    entry = {
        "id": "short",
        "edge": "A.x -> B.y",
        "mapping_id": "m",
        "reason": "too short",
        "risk": "x",
        "owner": "y",
        "remove_by_session": "J-FUTURE.1",
    }
    issues = gate._check_allow_entry(entry)
    assert any("reason too short" in i for i in issues)


# ── 7. forbidden_reproducer sanity ─────────────────────────────────────────
def test_forbidden_reproducer_that_is_actually_allowed_flagged(gate) -> None:
    # A "reproducer" whose edge is legal does not demonstrate a rejection.
    entry = _mapping(
        id="fake-repro",
        source_role="measurement",
        sink_role="verdict",
        status="forbidden_reproducer",
    )
    hard, _ = gate._check_mapping_entry(entry, FLOW)
    assert any("does not demonstrate a rejected edge" in i for i in hard)


# ── 8. Smoke: CLI runs on the live repo ────────────────────────────────────
def test_cli_report_mode_exits_zero(gate) -> None:
    assert gate.main(["--report"]) == 0


def test_cli_json_mode_exits_zero(gate) -> None:
    assert gate.main(["--json"]) == 0
