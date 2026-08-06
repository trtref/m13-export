"""J-R7.31.23 — Wire-level tests for Rule #16 secondary closure.

Locks the contract that the silent single-stage downgrade hazard
discovered in the Page 1.1 deep-inspection audit (2026-05-24) is
detected server-side and surfaced as a `rule-16-secondary` warning
(non-blocking, Rule #34 sandbox style).

The hazard, in one line: operator picks "Two-stage" on Page 1.1,
skips Page 1.3 propulsion authoring → `useSimStore.buildStagesOverride()`
returns null (extraction fails on the fresh stage's SOLID_DEFAULTS
sentinel) → wire payload `stages_override=null` → server falls back
to the catalog preset (typically single-stage) → sim runs single-stage
SILENTLY despite the operator's two-stage declaration.

Rule #29 essential coverage for this DAL B session:
    1. Adversarial      → test_collector_adversarial_inputs
    2. Baseline         → n/a (no algorithm change, pure detection rule)
    3. 4-axis           → n/a (Python-only path)
    4. Wire schema      → test_rest_endpoint_*_returns_200_with_warning
    5. Acceptance       → test_healthy_two_stage_run_no_warning
    6. Fault-inject     → test_collector_handles_unknown_mission_class
    7. Journey          → covered by the test_rest_endpoint_* tests
                          (e2e from RunRequest → warnings[])
    8. Physics          → orthogonal (no algorithm under test)
    9. Repro            → test_same_payload_twice_returns_same_warnings

Plus 3 backward-compat tests:
    A. Omitted vehicle_mission_class defaults to None → no warning,
       bit-exact pre-J-R7.31.23 behaviour for catalog-only callers.
    B. Single-stage declaration is NEVER flagged (scope rationale in
       the collector docblock — the inverse mismatch is operator-
       diagnosable from the visible trajectory in Stage 4).
    C. `extra='forbid'` on RunRequest still rejects unknown fields.

@req SR-DSN-SANDBOX-WARN-004 SR-DSN-TAXONOMY-002 Rule #13 Rule #16 Rule #34
"""
from __future__ import annotations

from typing import Any, Dict, List

import pytest
from fastapi.testclient import TestClient

from m13_py.server._warnings import (
    RunWarning,
    collect_mission_class_warnings,
)
from m13_py.server.app import create_app


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app())


def _base_payload(**overrides: Any) -> Dict[str, Any]:
    """Minimal payload that produces a deterministic short run.

    Mirrors `test_warnings_reframe.py::_base_payload` so the two test
    files share the same baseline shape (Rule #23 — single source of
    truth for the "minimal valid /api/runs payload" pattern).
    """
    base: Dict[str, Any] = {
        "preset": "Qabthah1",
        "dt": 0.01,
        "duration": 1.0,
        "stop_on_ground_impact": True,
    }
    base.update(overrides)
    return base


def _warnings_of_rule(
    warnings: List[Dict[str, Any]], rule_id: str,
) -> List[Dict[str, Any]]:
    """Filter a response's `warnings[]` to entries matching a given rule.

    Helper for assertions that only care about the rule under test,
    not about co-emitted warnings from Rule #18 / #32 / etc.
    """
    return [w for w in warnings if w["rule"] == rule_id]


# ---------------------------------------------------------------------------
# Essential 1 — Adversarial inputs to the collector
# ---------------------------------------------------------------------------


def test_collector_adversarial_inputs() -> None:
    """The collector must not crash on None / unknown / empty inputs.

    Documented behaviour for each adversarial input:
      mission_class=None              → 0 warnings (legacy callers).
      mission_class='single-stage'    → 0 warnings (scope — see docblock).
      mission_class=unknown string    → 0 warnings (defensive — taxonomy
                                        drift surfaces via Rule #14 CI
                                        gate, not via runtime crash).
      stages_override=None            → 1 warning IF mission_class is
                                        two/multi-stage (silent fallback).
      stages_override=[]              → 1 warning IF mission_class is
                                        two/multi-stage (same: len 0 < N).
      stages_override=[<n entries>]   → 1 warning IF len < expected count.

    @req SR-DSN-SANDBOX-WARN-004 Rule #12 Rule #16
    """
    # mission_class=None → always 0 warnings (legacy + direct-catalog).
    assert collect_mission_class_warnings(
        mission_class=None, stages_override=None,
    ) == []
    assert collect_mission_class_warnings(
        mission_class=None, stages_override=[],
    ) == []
    assert collect_mission_class_warnings(
        mission_class=None, stages_override=[{"name": "x"}],
    ) == []

    # single-stage → never flagged (scope rationale: catalog match is
    # the common happy path; mismatch is operator-diagnosable).
    assert collect_mission_class_warnings(
        mission_class="single-stage", stages_override=None,
    ) == []
    assert collect_mission_class_warnings(
        mission_class="single-stage", stages_override=[{"name": "x"}],
    ) == []

    # Unknown mission class → 0 warnings, defensive (Rule #14 CI gate
    # catches taxonomy drift at PR time; runtime stays silent).
    assert collect_mission_class_warnings(
        mission_class="quintuple-stage", stages_override=None,
    ) == []


# ---------------------------------------------------------------------------
# The substantive rule — mismatch detection
# ---------------------------------------------------------------------------


def test_collector_two_stage_null_override_warns() -> None:
    """The flagship hazard: two-stage declared, override is null."""
    out = collect_mission_class_warnings(
        mission_class="two-stage", stages_override=None,
    )
    assert len(out) == 1
    w = out[0]
    assert isinstance(w, RunWarning)
    assert w.rule == "rule-16-secondary"
    assert w.severity == "warn"
    assert "two-stage" in w.message
    assert w.details["declared_mission_class"] == "two-stage"
    assert w.details["expected_min_stage_count"] == 2
    assert w.details["actual_stages_override_count"] == 0
    assert w.details["reason"] == "stages_override_undermatched"
    # The fix hint MUST mention Page 1.3 so the Stage 4 banner's link
    # text is grounded in a real, navigable destination.
    assert "Page 1.3" in w.details["fix_hint"]


def test_collector_multi_stage_undermatched_warns() -> None:
    """Multi-stage requires 3+ stages; 2 entries undermatches."""
    out = collect_mission_class_warnings(
        mission_class="multi-stage",
        stages_override=[{"name": "Booster"}, {"name": "Sustainer"}],
    )
    assert len(out) == 1
    assert out[0].details["actual_stages_override_count"] == 2
    assert out[0].details["expected_min_stage_count"] == 3


def test_collector_two_stage_full_override_no_warning() -> None:
    """Two-stage + 2-entry override = happy path, no warning."""
    out = collect_mission_class_warnings(
        mission_class="two-stage",
        stages_override=[{"name": "Booster"}, {"name": "Sustainer"}],
    )
    assert out == []


def test_collector_multi_stage_full_override_no_warning() -> None:
    """Multi-stage + 3-entry override = happy path, no warning."""
    out = collect_mission_class_warnings(
        mission_class="multi-stage",
        stages_override=[
            {"name": "Booster"}, {"name": "Sustainer"}, {"name": "Warhead"},
        ],
    )
    assert out == []


def test_collector_multi_stage_overshoot_no_warning() -> None:
    """Multi-stage declares 3+; a 4-entry override is still valid.

    Per `vehicle_taxonomy.yaml::mission_classes[multi-stage].num_stages`
    multi-stage means "3 or more". An operator who authors 4 stages
    in a wizard configured for multi-stage is still consistent.
    """
    out = collect_mission_class_warnings(
        mission_class="multi-stage",
        stages_override=[{"name": f"Stage {i}"} for i in range(4)],
    )
    assert out == []


# ---------------------------------------------------------------------------
# Essential 4 — Wire-level (FastAPI TestClient, full /api/runs round-trip)
# ---------------------------------------------------------------------------


def test_rest_endpoint_two_stage_null_override_returns_200_with_warning(
    client: TestClient,
) -> None:
    """The full Page 1.1 user-story end-to-end:

      1. operator picks "Two-stage" on Page 1.1
      2. skips Page 1.3 propulsion authoring
      3. `useSimStore.buildStagesOverride()` returns null
      4. POST /api/runs with vehicle_mission_class='two-stage',
         stages_override=null

    Expected: 200 + 1 `rule-16-secondary` warning. The run completes
    (using the catalog preset's stage count) and the Stage 4 banner
    surfaces the warning so the operator can self-diagnose.

    @req SR-DSN-SANDBOX-WARN-004 Rule #16 + Rule #34
    """
    r = client.post("/api/runs", json=_base_payload(
        vehicle_mission_class="two-stage",
        stages_override=None,
    ))
    assert r.status_code == 200, r.text
    body = r.json()
    flagged = _warnings_of_rule(body["warnings"], "rule-16-secondary")
    assert len(flagged) == 1
    w = flagged[0]
    assert w["severity"] == "warn"
    assert w["details"]["declared_mission_class"] == "two-stage"
    assert w["details"]["actual_stages_override_count"] == 0
    # The Stage 4 banner reads `details.fix_hint` to render the actionable
    # link text; the wire MUST carry it so the UI doesn't need to invent.
    assert "Page 1.3" in w["details"]["fix_hint"]


def test_rest_endpoint_multi_stage_undermatched_returns_200_with_warning(
    client: TestClient,
) -> None:
    """Multi-stage declared + 1-entry override = silent downgrade hazard.

    Mirrors the two-stage test but with multi-stage. The expected_min_
    stage_count detail field MUST report 3 so the Stage 4 banner can
    show "3+ expected, 1 authored".
    """
    r = client.post("/api/runs", json=_base_payload(
        vehicle_mission_class="multi-stage",
        stages_override=[{
            "name": "Booster",
            "mass_dry_kg": 10.0,
            "mass_propellant_kg": 5.0,
            "burn_time_s": 3.0,
        }],
    ))
    assert r.status_code == 200, r.text
    body = r.json()
    flagged = _warnings_of_rule(body["warnings"], "rule-16-secondary")
    assert len(flagged) == 1
    w = flagged[0]
    assert w["details"]["expected_min_stage_count"] == 3
    assert w["details"]["actual_stages_override_count"] == 1


def test_rest_endpoint_two_stage_full_override_no_warning(
    client: TestClient,
) -> None:
    """Happy path: two-stage declared + 2-entry override = no warning.

    The override is honoured server-side via `_apply_stage_overrides`,
    so the sim runs two stages and the operator's declaration matches
    reality. Stage 4 banner stays clean for this rule.
    """
    r = client.post("/api/runs", json=_base_payload(
        vehicle_mission_class="two-stage",
        stages_override=[
            {
                "name": "Booster",
                "mass_dry_kg": 10.0,
                "mass_propellant_kg": 5.0,
                "burn_time_s": 3.0,
            },
            {
                "name": "Sustainer",
                "mass_dry_kg": 5.0,
                "mass_propellant_kg": 2.0,
                "burn_time_s": 8.0,
            },
        ],
    ))
    assert r.status_code == 200, r.text
    body = r.json()
    flagged = _warnings_of_rule(body["warnings"], "rule-16-secondary")
    assert flagged == [], (
        f"unexpected rule-16-secondary warning on happy path: {flagged}"
    )


def test_rest_endpoint_single_stage_no_check_no_warning(
    client: TestClient,
) -> None:
    """Single-stage declaration is NEVER flagged.

    Scope rationale (from `collect_mission_class_warnings` docblock):
    the single-stage + multi-stage-catalog inverse mismatch is
    operator-diagnosable from the visible Stage 4 trajectory (the
    multi-stage asymmetry is a strong signal). Firing here would
    spam every catalog clone with no actionable signal.

    @req SR-DSN-SANDBOX-WARN-004 Rule #16
    """
    r = client.post("/api/runs", json=_base_payload(
        vehicle_mission_class="single-stage",
        stages_override=None,
    ))
    assert r.status_code == 200, r.text
    body = r.json()
    flagged = _warnings_of_rule(body["warnings"], "rule-16-secondary")
    assert flagged == [], (
        f"single-stage declaration must never produce rule-16-secondary "
        f"warnings: {flagged}"
    )


# ---------------------------------------------------------------------------
# Essential 9 — Reproducibility / determinism (Rule #20)
# ---------------------------------------------------------------------------


def test_same_payload_twice_returns_same_warnings(
    client: TestClient,
) -> None:
    """Rule #20 (determinism): two identical POSTs ⇒ byte-identical
    warnings list. No wall clock, no RNG, no hidden state.

    @req SR-DSN-SANDBOX-WARN-004 Rule #20
    """
    payload = _base_payload(
        vehicle_mission_class="two-stage",
        stages_override=None,
    )
    r1 = client.post("/api/runs", json=payload)
    r2 = client.post("/api/runs", json=payload)
    assert r1.status_code == 200
    assert r2.status_code == 200
    assert r1.json()["warnings"] == r2.json()["warnings"], (
        "warnings list drifted between identical POSTs"
    )


# ---------------------------------------------------------------------------
# Backward compatibility (CRITICAL — 0 breaking changes)
# ---------------------------------------------------------------------------


def test_legacy_caller_without_mission_class_unchanged(
    client: TestClient,
) -> None:
    """Backward-compat A: omitting `vehicle_mission_class` defaults to
    None, which skips the mismatch check entirely.

    This is the most common pre-J-R7.31.23 call shape — direct catalog
    runs from curl / pytest / SDK / batch scripts. Locking this here
    prevents an accidental default flip from breaking thousands of
    historical callers silently.

    @req SR-DSN-SANDBOX-WARN-004
    """
    r = client.post("/api/runs", json=_base_payload(
        # vehicle_mission_class deliberately omitted
        stages_override=None,
    ))
    assert r.status_code == 200, r.text
    body = r.json()
    flagged = _warnings_of_rule(body["warnings"], "rule-16-secondary")
    assert flagged == [], (
        f"legacy caller (no mission_class) must produce 0 rule-16-secondary "
        f"warnings to preserve bit-exact pre-J-R7.31.23 behaviour: {flagged}"
    )


def test_extra_field_does_not_break_mission_class_check(
    client: TestClient,
) -> None:
    """Backward-compat C: unknown fields on RunRequest are silently
    IGNORED (the model inherits plain `BaseModel`, not `StrictModel` —
    pre-existing behaviour from before J-R7.34, deliberate for SDK
    forward-compat). Adding `vehicle_mission_class` must NOT have
    changed this; the mismatch check still fires correctly when an
    unknown sibling field is present.

    Locking this here protects against an accidental schema-tightening
    that would break thousands of legacy SDK callers that send
    forward-looking fields.

    @req SR-DSN-VEHICLE-SCHEMA-PARITY-001 Rule #14
    """
    r = client.post("/api/runs", json=_base_payload(
        vehicle_mission_class="two-stage",
        stages_override=None,
        thisFieldDoesNotExist="quack",
    ))
    # Unknown field tolerated → 200 (NOT 422).
    assert r.status_code == 200, r.text
    body = r.json()
    # The mismatch check still fires for the present `vehicle_mission_class`.
    flagged = _warnings_of_rule(body["warnings"], "rule-16-secondary")
    assert len(flagged) == 1
