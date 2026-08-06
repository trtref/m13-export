"""J-R7.31.25 — Wire-level tests for Rule #16 G2 closure (StageRole).

Locks the contract that:

1. Per-stage `role` declared by the operator (Page 1.3 Advanced staging
   dropdown) travels through the wire as a Pydantic Literal[8 values]
   → reaches `StagePreset.role` (Python dataclass string) → reaches
   `StagePropertiesConfig.role` (C++ StageRole enum) via the pybind
   binding added in J-R7.31.25.

2. `_warnings.collect_stage_role_warnings` emits exactly the right
   warnings for the two declared-vs-physical mismatches the audit
   surfaced:
     (a) role=coast/spacer with mass_propellant_kg > 0 → coherence warn
     (b) role=payload_bus → physics-unimplemented warn (RCS regime
         still tracked as MOCK_DEBT::pbv-post-boost-vehicle)

3. Both warnings ship in `RunResponse.warnings[]` with the right rule
   id, severity, message, and details payload so the Stage 4 banner
   surfaces the gap for in-flow self-diagnosis.

Rule #29 essential coverage for this DAL D session:
    1. Adversarial      → test_collector_adversarial_inputs
    2. Baseline         → n/a (no algorithm change, detection rule)
    3. 4-axis           → n/a (Python-only path; C++ enum is storage-only)
    4. Wire schema      → test_rest_endpoint_*_returns_200_with_warning
    5. Acceptance       → test_collector_healthy_*_no_warning
    6. Fault-inject     → test_collector_handles_non_dict_stage +
                          test_collector_handles_missing_role
    7. Journey          → covered by the test_rest_endpoint_* tests
                          (e2e from RunRequest → warnings[])
    8. Physics          → orthogonal (storage-only metadata)
    9. Repro            → test_same_payload_twice_returns_same_warnings

Plus 2 backward-compat tests:
    A. stages_override=None (catalog path) → no warning, bit-exact
       pre-J-R7.31.25 behaviour for every catalog-driven run.
    B. Healthy roles (boost/sustain/cruise/terminal/kick_motor) →
       no warning regardless of propellant.

@req SR-DSN-SANDBOX-WARN-004 SR-DSN-MULTISTAGE-ROLE-001 Rule #13 Rule #16 G2 Rule #34
"""
from __future__ import annotations

from typing import Any, Dict, List

import pytest
from fastapi.testclient import TestClient

from m13_py.server._warnings import (
    RunWarning,
    collect_stage_role_warnings,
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

    Mirrors `test_mission_class_warning.py::_base_payload` so the test
    file shares the same baseline shape (Rule #23).
    """
    base: Dict[str, Any] = {
        "preset": "Qabthah1",
        "dt": 0.01,
        "duration": 1.0,
        "stop_on_ground_impact": True,
    }
    base.update(overrides)
    return base


def _stage(name: str, role: str, prop_kg: float = 0.0, **extra: Any) -> Dict[str, Any]:
    """Build a minimal StageOverrideSpec dict for collector inputs."""
    out: Dict[str, Any] = {
        "name": name,
        "role": role,
        "mass_propellant_kg": prop_kg,
    }
    out.update(extra)
    return out


def _warnings_of_rule(
    warnings: List[Dict[str, Any]], rule_id: str,
) -> List[Dict[str, Any]]:
    return [w for w in warnings if w["rule"] == rule_id]


# ---------------------------------------------------------------------------
# Essential 1 — Adversarial inputs to the collector
# ---------------------------------------------------------------------------


def test_collector_adversarial_inputs() -> None:
    """The collector must not crash on None / empty / malformed inputs.

    Documented behaviour for each adversarial input:
      stages_override=None              → 0 warnings (catalog path).
      stages_override=[]                → 0 warnings (no stages to check).
      stages_override=[non-dict]        → entry skipped silently
                                          (defensive — Pydantic upstream
                                          already validates shape).
      stages_override=[no-role]         → entry skipped (role unknown).
      stages_override=[role=None]       → entry skipped.
      stages_override=[role='']         → entry skipped.
      stages_override=[unknown role]    → entry skipped (no warning;
                                          Pydantic Literal catches at
                                          API boundary).

    @req SR-DSN-SANDBOX-WARN-004 Rule #12 Rule #16 G2
    """
    # None / empty stages_override always return 0 warnings
    assert collect_stage_role_warnings(stages_override=None) == []
    assert collect_stage_role_warnings(stages_override=[]) == []
    # Non-dict entries are silently skipped (defensive — upstream Pydantic
    # already validates shape; this is belt-and-braces for direct callers)
    assert collect_stage_role_warnings(stages_override=["string"]) == []  # type: ignore[list-item]
    assert collect_stage_role_warnings(stages_override=[None]) == []  # type: ignore[list-item]
    # Missing or empty role is implicit — no warning emitted
    assert collect_stage_role_warnings(
        stages_override=[{"name": "X", "mass_propellant_kg": 100.0}],
    ) == []
    assert collect_stage_role_warnings(
        stages_override=[{"name": "X", "role": None, "mass_propellant_kg": 100.0}],
    ) == []
    assert collect_stage_role_warnings(
        stages_override=[{"name": "X", "role": "", "mass_propellant_kg": 100.0}],
    ) == []


# ---------------------------------------------------------------------------
# The substantive rule — coherence + payload_bus detection
# ---------------------------------------------------------------------------


def test_collector_coast_with_propellant_warns() -> None:
    """The flagship coherence case: role=coast but propellant > 0."""
    out = collect_stage_role_warnings(
        stages_override=[
            _stage("Booster", "boost", prop_kg=100.0),
            _stage("Coast", "coast", prop_kg=50.0),  # ← contradictory
        ],
    )
    assert len(out) == 1
    w = out[0]
    assert isinstance(w, RunWarning)
    assert w.rule == "rule-16-g2-coherence"
    assert w.severity == "warn"
    assert "Coast" in w.message
    assert "coast" in w.message
    assert w.details["reason"] == "role_propellant_mismatch"
    assert w.details["stage_index"] == 1
    assert w.details["stage_name"] == "Coast"
    assert w.details["declared_role"] == "coast"
    assert w.details["mass_propellant_kg"] == 50.0
    assert w.details["rule"] == "Rule #16 G2"
    assert "Page 1.3" in w.details["fix_hint"]


def test_collector_spacer_with_propellant_warns() -> None:
    """Spacer is the second case: inert stage cannot have propellant."""
    out = collect_stage_role_warnings(
        stages_override=[
            _stage("Booster", "boost", prop_kg=100.0),
            _stage("InterstageAdapter", "spacer", prop_kg=10.0),
        ],
    )
    assert len(out) == 1
    assert out[0].details["declared_role"] == "spacer"
    assert out[0].details["mass_propellant_kg"] == 10.0


def test_collector_coast_with_zero_propellant_no_warning() -> None:
    """The happy path: coast stage with propellant=0 raises nothing."""
    out = collect_stage_role_warnings(
        stages_override=[
            _stage("Booster", "boost", prop_kg=100.0),
            _stage("CoastGap", "coast", prop_kg=0.0),
            _stage("Sustainer", "sustain", prop_kg=80.0),
        ],
    )
    assert out == []


def test_collector_payload_bus_emits_unimplemented_warning() -> None:
    """payload_bus declares a physics regime the C++ side has not yet
    implemented. The warning surfaces the gap explicitly so the operator
    does not silently assume the trajectory reflects PBV deployment.

    Note: payload_bus is intentionally NOT in the coherence set
    {coast, spacer} because a PBV legitimately carries residual fuel
    for its RCS thrusters. Only the physics-unimplemented warning
    fires; coherence stays silent."""
    out = collect_stage_role_warnings(
        stages_override=[
            _stage("Booster", "boost", prop_kg=200.0),
            _stage("PBV", "payload_bus", prop_kg=5.0),
        ],
    )
    assert len(out) == 1, f"expected only payload_bus warn, got {[w.rule for w in out]}"
    w = out[0]
    assert w.rule == "rule-16-g2-payload-bus"
    assert w.severity == "warn"
    assert "PBV" in w.message
    assert w.details["reason"] == "payload_bus_physics_unimplemented"
    assert w.details["stage_index"] == 1
    assert w.details["stage_name"] == "PBV"
    assert w.details["declared_role"] == "payload_bus"
    assert w.details["mock_debt_id"] == "pbv-post-boost-vehicle"
    assert "RCS" in w.details["fix_hint"]


def test_collector_healthy_roles_no_warning() -> None:
    """boost/sustain/cruise/terminal/kick_motor with propellant=any
    raise NO warnings regardless of propellant value. These roles have
    no physics regime branching today — they are pure metadata."""
    healthy_roles = ["boost", "sustain", "cruise", "terminal", "kick_motor"]
    for role in healthy_roles:
        out = collect_stage_role_warnings(
            stages_override=[_stage("X", role, prop_kg=100.0)],
        )
        assert out == [], f"role={role!r} unexpectedly emitted: {out}"


def test_collector_multiple_offenders_emits_one_per_stage() -> None:
    """When two stages both violate coherence, two warnings fire (one
    per stage). This is deliberate — the Stage 4 banner shows them
    grouped by stage so the operator can fix each independently."""
    out = collect_stage_role_warnings(
        stages_override=[
            _stage("CoastA", "coast", prop_kg=10.0),
            _stage("SpacerB", "spacer", prop_kg=20.0),
        ],
    )
    assert len(out) == 2
    assert out[0].details["stage_index"] == 0
    assert out[1].details["stage_index"] == 1
    assert out[0].details["declared_role"] == "coast"
    assert out[1].details["declared_role"] == "spacer"


# ---------------------------------------------------------------------------
# Essential 6 — Fault-injection (Rule #13 fail-loud on malformed inputs)
# ---------------------------------------------------------------------------


def test_collector_handles_non_finite_propellant() -> None:
    """Non-finite or non-numeric propellant in a coast stage should NOT
    fire the coherence warning (the value is not > 0 in any sane sense)
    + should NOT crash. The Pydantic ge=0/le=100000 bound catches this
    at the API boundary; the collector is defensive against direct
    callers (pybind, tests, scripts) that bypass Pydantic."""
    # Negative propellant — physically impossible but the collector should
    # not crash; it returns no warning because the check is `> 0`.
    out = collect_stage_role_warnings(
        stages_override=[_stage("Coast", "coast", prop_kg=-1.0)],
    )
    assert out == []
    # String propellant (somehow leaked past upstream validation)
    out = collect_stage_role_warnings(
        stages_override=[{"name": "Coast", "role": "coast", "mass_propellant_kg": "abc"}],
    )
    assert out == []
    # Missing propellant key (treated as zero/unknown)
    out = collect_stage_role_warnings(
        stages_override=[{"name": "Coast", "role": "coast"}],
    )
    assert out == []


# ---------------------------------------------------------------------------
# Essential 4 — Wire-level (FastAPI TestClient round-trip)
# ---------------------------------------------------------------------------


def test_rest_endpoint_payload_bus_returns_200_with_warning(
    client: TestClient,
) -> None:
    """The full payload_bus user-story end-to-end:

      1. operator picks "Payload bus" on Page 1.3 Advanced staging
      2. wizard serialises into stages_override[].role
      3. POST /api/runs in default (non-strict) mode
      4. server returns 200 with one rule-16-g2-payload-bus warning
      5. Stage 4 banner surfaces it for in-flow self-diagnosis
    """
    payload = _base_payload(
        stages_override=[
            {
                "name": "Booster",
                "mass_dry_kg": 50.0,
                "mass_propellant_kg": 200.0,
                "burn_time_s": 6.0,
                "nominal_thrust_n": 9000.0,
                "isp_s": 240.0,
                "separation_trigger": "Burnout",
                "role": "boost",
            },
            {
                "name": "PBV",
                "mass_dry_kg": 30.0,
                # PBV carries residual fuel for its (future) RCS — non-zero
                # propellant + burn_time keeps the C++ invariant happy.
                # The mock-physics burn does NOT model PBV deployment;
                # that's exactly the gap the warning surfaces.
                "mass_propellant_kg": 5.0,
                "burn_time_s": 1.0,
                "nominal_thrust_n": 100.0,
                "isp_s": 200.0,
                "separation_trigger": "Burnout",
                "role": "payload_bus",
            },
        ],
    )
    r = client.post("/api/runs", json=payload)
    assert r.status_code == 200, r.text
    body = r.json()
    payload_bus_warns = _warnings_of_rule(
        body["warnings"], "rule-16-g2-payload-bus",
    )
    assert len(payload_bus_warns) == 1
    w = payload_bus_warns[0]
    assert w["severity"] == "warn"
    # `details` is Dict[str, Any] in the Pydantic model so its inner keys
    # are NOT subject to the alias_generator — they round-trip verbatim
    # in snake_case the way the collector emits them.
    assert w["details"]["stage_name"] == "PBV"
    assert w["details"]["mock_debt_id"] == "pbv-post-boost-vehicle"


def test_rest_endpoint_coast_with_propellant_returns_200_with_warning(
    client: TestClient,
) -> None:
    """The coherence hazard end-to-end: coast stage with propellant."""
    payload = _base_payload(
        stages_override=[
            {
                "name": "Booster",
                "mass_dry_kg": 50.0,
                "mass_propellant_kg": 200.0,
                "burn_time_s": 6.0,
                "nominal_thrust_n": 9000.0,
                "isp_s": 240.0,
                "separation_trigger": "Burnout",
                "role": "boost",
            },
            {
                "name": "FakeCoast",
                "mass_dry_kg": 20.0,
                "mass_propellant_kg": 50.0,  # ← contradicts coast
                # C++ invariant: burn_time must be > 0 when propellant > 0.
                # That's the whole point of the coherence warning — the
                # operator's "coast" intent is contradicted by the physics
                # (the stage will actually burn). Add a non-zero burn so
                # the request reaches the warning-emission path; the
                # coherence warn surfaces the contradiction.
                "burn_time_s": 1.0,
                "nominal_thrust_n": 1000.0,
                "isp_s": 200.0,
                "separation_trigger": "Burnout",
                "role": "coast",
            },
        ],
    )
    r = client.post("/api/runs", json=payload)
    assert r.status_code == 200, r.text
    body = r.json()
    coh_warns = _warnings_of_rule(body["warnings"], "rule-16-g2-coherence")
    assert len(coh_warns) == 1
    w = coh_warns[0]
    assert w["severity"] == "warn"
    # `details` is Dict[str, Any] in the Pydantic model so its inner keys
    # are NOT subject to the alias_generator — they round-trip verbatim
    # in snake_case the way the collector emits them.
    assert w["details"]["stage_name"] == "FakeCoast"
    assert w["details"]["declared_role"] == "coast"
    assert w["details"]["mass_propellant_kg"] == 50.0


def test_rest_endpoint_healthy_roles_no_warning(client: TestClient) -> None:
    """boost + sustain healthy two-stage emits NO Rule #16 G2 warnings.

    Other warnings (Rule #18 physics, Rule #32 envelope) may emit but
    none of the rule-16-g2-* family should fire."""
    payload = _base_payload(
        stages_override=[
            {
                "name": "Booster", "mass_dry_kg": 50.0,
                "mass_propellant_kg": 200.0, "burn_time_s": 6.0,
                "nominal_thrust_n": 9000.0, "isp_s": 240.0,
                "separation_trigger": "Burnout", "role": "boost",
            },
            {
                "name": "Sustainer", "mass_dry_kg": 20.0,
                "mass_propellant_kg": 50.0, "burn_time_s": 8.0,
                "nominal_thrust_n": 3500.0, "isp_s": 250.0,
                "separation_trigger": "Burnout", "role": "sustain",
            },
        ],
    )
    r = client.post("/api/runs", json=payload)
    assert r.status_code == 200, r.text
    body = r.json()
    g2_warns = [w for w in body["warnings"] if w["rule"].startswith("rule-16-g2")]
    assert g2_warns == [], f"unexpected G2 warnings: {g2_warns}"


# ---------------------------------------------------------------------------
# Essential 9 — Reproducibility (Rule #20)
# ---------------------------------------------------------------------------


def test_same_payload_twice_returns_same_warnings(client: TestClient) -> None:
    """Rule #20 — same inputs → same warnings, byte-identical."""
    payload = _base_payload(
        stages_override=[
            {
                "name": "Booster", "mass_dry_kg": 50.0,
                "mass_propellant_kg": 200.0, "burn_time_s": 6.0,
                "nominal_thrust_n": 9000.0, "isp_s": 240.0,
                "separation_trigger": "Burnout", "role": "boost",
            },
            {
                "name": "PBV", "mass_dry_kg": 30.0,
                "mass_propellant_kg": 5.0, "burn_time_s": 1.0,
                "nominal_thrust_n": 100.0, "isp_s": 200.0,
                "separation_trigger": "Burnout", "role": "payload_bus",
            },
        ],
    )
    r1 = client.post("/api/runs", json=payload)
    r2 = client.post("/api/runs", json=payload)
    assert r1.status_code == 200 and r2.status_code == 200
    w1 = _warnings_of_rule(r1.json()["warnings"], "rule-16-g2-payload-bus")
    w2 = _warnings_of_rule(r2.json()["warnings"], "rule-16-g2-payload-bus")
    assert w1 == w2


# ---------------------------------------------------------------------------
# Backward-compat
# ---------------------------------------------------------------------------


def test_catalog_path_no_stages_override_no_warning(client: TestClient) -> None:
    """When stages_override is omitted (catalog path), 0 G2 warnings.

    Catalog YAMLs have their roles author-vetted upstream; the collector
    only scrutinises wizard-authored overrides. This preserves bit-exact
    behaviour for every pre-J-R7.31.25 catalog-only caller.
    """
    payload = _base_payload()  # no stages_override
    r = client.post("/api/runs", json=payload)
    assert r.status_code == 200, r.text
    body = r.json()
    g2_warns = [w for w in body["warnings"] if w["rule"].startswith("rule-16-g2")]
    assert g2_warns == []


def test_implicit_role_no_warning(client: TestClient) -> None:
    """A stage with no `role` field (omitted entirely) is `Implicit`
    on the C++ side and triggers NO warning. This is the legacy
    bit-exact path for every pre-J-R7.31.25 wizard payload."""
    payload = _base_payload(
        stages_override=[
            {
                "name": "Booster", "mass_dry_kg": 50.0,
                "mass_propellant_kg": 200.0, "burn_time_s": 6.0,
                "nominal_thrust_n": 9000.0, "isp_s": 240.0,
                "separation_trigger": "Burnout",
                # no `role` key — Pydantic Optional[Literal[...]] = None
            },
        ],
    )
    r = client.post("/api/runs", json=payload)
    assert r.status_code == 200, r.text
    g2_warns = [
        w for w in r.json()["warnings"] if w["rule"].startswith("rule-16-g2")
    ]
    assert g2_warns == []
