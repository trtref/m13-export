"""J-R-STAGE-2 — Wire-level tests for F-STAGE-2 silent-fallback closure.

`SeparationMode::{Hot, MIRV, Parallel}` are accepted by the Pydantic
schema (vehicles.py / schemas.py Literal["hot","cold","fairing","mirv",
"parallel"]) and the C++ enum (mass_properties.hpp Cold/Hot/Fairing/
DropTank/MIRV/Parallel). Pre-J-R-STAGE-2 the C++ mass-properties path
silently fell back to Cold semantics for Hot + MIRV — the operator could
pick Hot in the wizard, the schema would validate, the run would execute,
and the simulator would treat the stage as Cold. Rule #13 silent-fallback
hazard, F-STAGE-2.

This file locks the contract that:

1. `_warnings.collect_separation_mode_runtime_warnings` emits one
   `error`-severity warning per stage whose `separation_mode` aliases
   to Cold in the C++ mass-properties path:
     * Hot       → rule-stage-2-hot-runtime-partial
     * MIRV      → rule-stage-2-mirv-runtime-partial
     * Parallel  → NO warning (J-R7.11.10b 2026-06-02 added the native
                   C++ branch + closed the strap-on-mass-cursor-followup
                   MOCK_DEBT entry — emitting a warning here would
                   fabricate a non-existent gap per Rule #36; the
                   regression test pins this honest scope so a future
                   refactor that accidentally removes the Parallel
                   branch will fail loudly)
     * Cold      → NO warning (default; Rule #20 regression)
     * Fairing   → NO warning (J-R7.11.8 closed 2026-05-22)

2. The warnings ship in `RunResponse.warnings[]` in sandbox mode (run
   proceeds; operator sees the partial-runtime banner in Stage 4) and
   escalate to HTTP 422 under `strict_physics_check` via
   `maybe_raise_on_strict` (the cert pipeline rejects). This matches
   the existing `error`-severity collectors (controller compatibility,
   guidance↔actuator, integration step) for a uniform strict-mode
   contract.

3. The MIRV warning text is more specific than Hot's — it explicitly
   notes "payload spawn yes, per-payload guidance no" so the operator
   knows that MIRV is partially wired via J-R7.11.9-S1 PayloadTrajectory
   (not just "aliases to Cold" — that would understate the actual
   runtime state which DOES propagate ballistic sub-trajectories).

Rule #29 essential coverage for this DAL B session:
    1. Adversarial      → test_collector_adversarial_inputs
    2. Baseline         → n/a (no algorithm change, fail-loud audit rule)
    3. 4-axis           → n/a (Python-only Path; C++ enum is storage-only +
                          the dispatch is already covered by the C++
                          mass_properties tests)
    4. Wire schema      → test_rest_endpoint_*_returns_*
    5. Acceptance       → test_collector_healthy_modes_no_warning
    6. Fault-inject     → test_collector_handles_non_dict_stage +
                          test_collector_handles_missing_mode
    7. Journey          → covered by the test_rest_endpoint_* tests
                          (e2e from RunRequest → warnings[])
    8. Physics          → orthogonal (this is an audit-layer warning,
                          the actual physics gaps are tracked in
                          MOCK_DEBT::mirv-payload-bus-runtime + the
                          per-mode breakdown in
                          MOCK_DEBT::separation-mode-hot-mirv-parallel-
                          runtime-partial)
    9. Repro            → test_same_payload_twice_returns_same_warnings

Plus 3 backward-compat + honest-scope tests:
    A. stages_override=None (catalog path) → no warning, bit-exact
       pre-J-R-STAGE-2 behaviour for every catalog-driven run.
    B. Cold + Fairing produce no warning regardless of other fields.
    C. Parallel produces NO warning (regression — pins J-R7.11.10b
       closure verdict; Rule #38 honest scope + Rule #36 no-fabricated-
       gaps).

@req SR-DSN-SANDBOX-WARN-004 SR-DSN-SANDBOX-STRICT-009
     SR-DSN-MULTISTAGE-SEPARATION-001
     Rule #13 Rule #16 Rule #34 Rule #38
"""
from __future__ import annotations

from typing import Any, Dict, List

import pytest
from fastapi.testclient import TestClient

from m13_py.server._warnings import (
    RunWarning,
    collect_separation_mode_runtime_warnings,
)

try:
    from m13_py.server.app import create_app
    _HAVE_APP = True
except Exception:  # pragma: no cover
    _HAVE_APP = False


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def client() -> TestClient:
    if not _HAVE_APP:
        pytest.skip("FastAPI app unavailable")
    return TestClient(create_app())


def _base_payload(**overrides: Any) -> Dict[str, Any]:
    """Minimal payload that produces a deterministic short run.

    Mirrors `test_stage_role_warning.py::_base_payload` so the test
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


def _stage(
    name: str,
    separation_mode: str,
    **extra: Any,
) -> Dict[str, Any]:
    """Build a minimal StageOverrideSpec dict for collector inputs."""
    out: Dict[str, Any] = {
        "name": name,
        "mass_dry_kg": 50.0,
        "mass_propellant_kg": 200.0,
        "burn_time_s": 6.0,
        "nominal_thrust_n": 9000.0,
        "isp_s": 240.0,
        "separation_trigger": "Burnout",
        "separation_mode": separation_mode,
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
      stages_override=[no separation_mode]  → entry skipped (implicit cold).
      stages_override=[separation_mode=None] → entry skipped.
      stages_override=[separation_mode='']   → entry skipped.
      stages_override=[unknown mode]    → entry skipped (no warning;
                                          Pydantic Literal catches at
                                          API boundary).

    @req SR-DSN-SANDBOX-WARN-004 Rule #12 Rule #13 Rule #16
    """
    # None / empty stages_override always return 0 warnings
    assert collect_separation_mode_runtime_warnings(stages_override=None) == []
    assert collect_separation_mode_runtime_warnings(stages_override=[]) == []
    # Non-dict entries are silently skipped (defensive — upstream Pydantic
    # already validates shape; this is belt-and-braces for direct callers)
    assert collect_separation_mode_runtime_warnings(
        stages_override=["string"],  # type: ignore[list-item]
    ) == []
    assert collect_separation_mode_runtime_warnings(
        stages_override=[None],  # type: ignore[list-item]
    ) == []
    # Missing or empty separation_mode is implicit cold — no warning emitted
    assert collect_separation_mode_runtime_warnings(
        stages_override=[{"name": "X"}],
    ) == []
    assert collect_separation_mode_runtime_warnings(
        stages_override=[{"name": "X", "separation_mode": None}],
    ) == []
    assert collect_separation_mode_runtime_warnings(
        stages_override=[{"name": "X", "separation_mode": ""}],
    ) == []
    # Unknown separation_mode value — Pydantic catches this at the API
    # boundary; the collector defensively skips so direct callers do not
    # crash.
    assert collect_separation_mode_runtime_warnings(
        stages_override=[{"name": "X", "separation_mode": "unknown_mode_xyz"}],
    ) == []


# ---------------------------------------------------------------------------
# Collector logic — Hot warns, MIRV warns, Parallel does NOT warn
# ---------------------------------------------------------------------------


def test_collector_hot_emits_partial_runtime_warning() -> None:
    """Hot staging → one `rule-stage-2-hot-runtime-partial` warning.

    The C++ mass-side aliases to Cold; the Python sum-of-curves merge
    (J-R7.11.7 closed 2026-05-22) handles thrust overlap. The warning
    surfaces the partial-runtime status so the operator sees the gap
    in Stage 4 instead of silently misreading the trajectory as a
    true native-C++ hot-staging run.
    """
    out = collect_separation_mode_runtime_warnings(
        stages_override=[
            _stage("Booster", "cold"),
            _stage("Sustainer", "hot", mass_dry_kg=20.0, burn_time_s=4.0),
        ],
    )
    assert len(out) == 1
    w = out[0]
    assert isinstance(w, RunWarning)
    assert w.rule == "rule-stage-2-hot-runtime-partial"
    assert w.severity == "error"
    assert "Sustainer" in w.message
    assert "hot" in w.message
    assert "PARTIAL" in w.message
    assert "Python sum-of-curves" in w.message
    assert w.details["reason"] == "separation_mode_runtime_partial_hot"
    assert w.details["stage_index"] == 1
    assert w.details["stage_name"] == "Sustainer"
    assert w.details["separation_mode"] == "hot"
    assert w.details["runtime_status"] == "partial"
    assert w.details["runtime_consumer_session"] == "J-R7.11.7"
    assert w.details["mock_debt_id"] == (
        "separation-mode-hot-mirv-parallel-runtime-partial"
    )
    assert "native C++ overlap branch" in w.details["deferred_work"]
    assert w.details["rule"] == "Rule #13 + Rule #16 + Rule #34 + Rule #38"


def test_collector_mirv_emits_specific_partial_runtime_warning() -> None:
    """MIRV → one `rule-stage-2-mirv-runtime-partial` warning with
    MORE specific text than Hot.

    Per the user's task spec: "the warning text should be more specific
    — 'MIRV runtime is partial: payload spawn yes, per-payload guidance
    no'". The MIRV warning explicitly notes:
      (a) PayloadTrajectory infrastructure IS wired (J-R7.11.9-S1)
      (b) per-payload guidance + telemetry stream + wizard UI are NOT
    so an operator does not misread "C++ aliases to Cold" as "MIRV
    is completely unimplemented".
    """
    out = collect_separation_mode_runtime_warnings(
        stages_override=[
            _stage("Booster", "cold"),
            _stage("MirvBus", "mirv", mass_dry_kg=30.0),
        ],
    )
    assert len(out) == 1
    w = out[0]
    assert w.rule == "rule-stage-2-mirv-runtime-partial"
    assert w.severity == "error"
    assert "MirvBus" in w.message
    assert "mirv" in w.message
    assert "PARTIAL" in w.message
    # The specific MIRV-vs-Hot differentiation: explicit mention of the
    # partial PayloadTrajectory wiring
    assert "payload spawn yes" in w.message
    assert "per-payload guidance" in w.message
    assert w.details["reason"] == "separation_mode_runtime_partial_mirv"
    assert w.details["stage_index"] == 1
    assert w.details["stage_name"] == "MirvBus"
    assert w.details["separation_mode"] == "mirv"
    assert w.details["runtime_status"] == "partial"
    assert w.details["runtime_consumer_session"] == "J-R7.11.9-S1"
    # MIRV's MOCK_DEBT tracker is the pre-existing per-mode entry
    assert w.details["mock_debt_id"] == "mirv-payload-bus-runtime"
    assert "Sessions 2" in w.details["deferred_work"]
    assert "wizard UI" in w.details["deferred_work"]
    assert "per-payload guidance" in w.details["deferred_work"]


def test_collector_parallel_emits_no_warning_after_full_runtime_contract() -> None:
    """Parallel has no warning only because the production ordering works.

    The runtime scans parallel child records while the non-parallel core owns
    the cursor.  The child burns and separates on its own clock; mass, CG, and
    inertia exclude it atomically, and the cursor skips parallel records when
    the core later hands off.  The behavioral proof lives in
    ``test_run_endpoint_strap_on_parallel.py`` and the native mass suite.
    """
    out = collect_separation_mode_runtime_warnings(
        stages_override=[
            _stage("CoreStage", "cold"),
            _stage("StrapOn", "parallel", mass_dry_kg=80.0),
        ],
    )
    assert out == [], (
        f"Parallel must NOT warn after the full runtime contract. "
        f"Got: {[w.rule for w in out]}"
    )


def test_collector_cold_emits_no_warning_regression() -> None:
    """Cold (default) → no warning. Rule #20 determinism regression."""
    out = collect_separation_mode_runtime_warnings(
        stages_override=[
            _stage("Booster", "cold"),
            _stage("Sustainer", "cold"),
        ],
    )
    assert out == []


def test_collector_healthy_modes_no_warning() -> None:
    """Cold + Fairing + Parallel produce no warning regardless of order.

    These are the THREE fully-wired modes today (Cold = default; Fairing
    = J-R7.11.8; Parallel = J-R7.11.10b). DropTank shares the Fairing
    dispatch in C++ but the schema enum value is `drop_tank` not
    `droptank` — see schemas.py:1713 which lists ["hot","cold","fairing",
    "mirv","parallel"] (DropTank is captured via the C++ enum on the
    catalog path through `presets.py`, not the wizard wire). The wizard
    cannot author drop_tank directly so it is not in this regression set.
    """
    healthy_modes = ["cold", "fairing", "parallel"]
    for mode in healthy_modes:
        out = collect_separation_mode_runtime_warnings(
            stages_override=[_stage("X", mode)],
        )
        assert out == [], f"mode={mode!r} unexpectedly emitted: {out}"


def test_collector_multiple_partial_modes_emits_one_per_stage() -> None:
    """When two stages BOTH use partial modes, two warnings fire (one
    per stage). This is deliberate — the Stage 4 banner shows them
    grouped by stage so the operator can fix each independently."""
    out = collect_separation_mode_runtime_warnings(
        stages_override=[
            _stage("HotSustainer", "hot"),
            _stage("MirvBus", "mirv"),
        ],
    )
    assert len(out) == 2
    assert out[0].details["stage_index"] == 0
    assert out[1].details["stage_index"] == 1
    assert out[0].details["separation_mode"] == "hot"
    assert out[1].details["separation_mode"] == "mirv"


def test_collector_mixed_partial_and_wired_emits_only_for_partial() -> None:
    """Mixed stages: Hot (partial) + Parallel (wired) + Cold (wired)
    emits one warning ONLY for Hot. Pins the honest-scope partition
    cleanly — wired modes are silent even when partial modes warn."""
    out = collect_separation_mode_runtime_warnings(
        stages_override=[
            _stage("CoreStage", "cold"),
            _stage("StrapOn", "parallel"),
            _stage("HotUpper", "hot"),
        ],
    )
    assert len(out) == 1
    assert out[0].rule == "rule-stage-2-hot-runtime-partial"
    assert out[0].details["stage_index"] == 2


# ---------------------------------------------------------------------------
# Essential 6 — Fault-injection (Rule #13 defensive on direct callers)
# ---------------------------------------------------------------------------


def test_collector_handles_non_dict_stage() -> None:
    """The collector must skip non-dict entries silently — Pydantic
    upstream validates the shape but this is belt-and-braces for direct
    pybind / test / script callers that bypass Pydantic."""
    out = collect_separation_mode_runtime_warnings(
        stages_override=[
            "string-entry",  # type: ignore[list-item]
            None,  # type: ignore[list-item]
            42,  # type: ignore[list-item]
            _stage("RealHot", "hot"),  # a real entry survives
        ],
    )
    # Only the real Hot entry emits
    assert len(out) == 1
    assert out[0].details["stage_name"] == "RealHot"
    assert out[0].details["stage_index"] == 3


def test_collector_handles_missing_mode() -> None:
    """Stage with no `separation_mode` field (omitted entirely) emits
    NO warning. Pydantic Optional[Literal[...]] = None covers this at
    the API boundary; this is the legacy bit-exact path for every
    pre-J-R-STAGE-2 wizard payload."""
    out = collect_separation_mode_runtime_warnings(
        stages_override=[
            {
                "name": "ImplicitCold",
                "mass_dry_kg": 50.0,
                "mass_propellant_kg": 200.0,
                # no `separation_mode` key — implicit cold
            },
        ],
    )
    assert out == []


def test_collector_handles_non_string_mode() -> None:
    """Non-string separation_mode (e.g. int / list / dict leaked past
    upstream validation) should NOT crash."""
    for bad_mode in [123, [], {}, True, 1.5]:
        out = collect_separation_mode_runtime_warnings(
            stages_override=[
                {"name": "X", "separation_mode": bad_mode},
            ],
        )
        assert out == [], f"bad_mode={bad_mode!r} unexpectedly emitted: {out}"


# ---------------------------------------------------------------------------
# Essential 4 — Wire-level (FastAPI TestClient round-trip)
#
# These exercise the full user-story: wizard authoring → /api/runs →
# RunResponse.warnings[]. The strict_physics_check=True path verifies
# the 422 escalation via maybe_raise_on_strict.
# ---------------------------------------------------------------------------


def _hot_payload() -> Dict[str, Any]:
    """Two-stage rocket with hot staging on the sustainer."""
    return _base_payload(
        stages_override=[
            {
                "name": "Booster",
                "mass_dry_kg": 50.0,
                "mass_propellant_kg": 200.0,
                "burn_time_s": 6.0,
                "nominal_thrust_n": 9000.0,
                "isp_s": 240.0,
                "separation_trigger": "Burnout",
                "separation_mode": "hot",
                # Negative ignition_delay = hot staging overlap window
                "ignition_delay_s": -0.5,
            },
            {
                "name": "Sustainer",
                "mass_dry_kg": 20.0,
                "mass_propellant_kg": 50.0,
                "burn_time_s": 4.0,
                "nominal_thrust_n": 3500.0,
                "isp_s": 250.0,
                "separation_trigger": "Burnout",
            },
        ],
    )


def _mirv_payload() -> Dict[str, Any]:
    """Two-stage rocket with MIRV bus on the upper stage."""
    return _base_payload(
        stages_override=[
            {
                "name": "Booster",
                "mass_dry_kg": 50.0,
                "mass_propellant_kg": 200.0,
                "burn_time_s": 6.0,
                "nominal_thrust_n": 9000.0,
                "isp_s": 240.0,
                "separation_trigger": "Burnout",
            },
            {
                "name": "MirvBus",
                "mass_dry_kg": 30.0,
                "mass_propellant_kg": 5.0,
                "burn_time_s": 1.0,
                "nominal_thrust_n": 100.0,
                "isp_s": 200.0,
                "separation_trigger": "Burnout",
                "separation_mode": "mirv",
            },
        ],
    )


def _parallel_payload() -> Dict[str, Any]:
    """Core + strap-on parallel."""
    return _base_payload(
        stages_override=[
            {
                "name": "CoreStage",
                "mass_dry_kg": 100.0,
                "mass_propellant_kg": 400.0,
                "burn_time_s": 12.0,
                "nominal_thrust_n": 12000.0,
                "isp_s": 250.0,
                "separation_trigger": "Burnout",
            },
            {
                "name": "StrapOn",
                "mass_dry_kg": 80.0,
                "mass_propellant_kg": 300.0,
                "burn_time_s": 6.0,
                "nominal_thrust_n": 18000.0,
                "isp_s": 240.0,
                "separation_trigger": "Burnout",
                "separation_mode": "parallel",
            },
        ],
    )


def _cold_payload() -> Dict[str, Any]:
    """Default cold two-stage rocket — no separation_mode field on the
    second stage (implicit cold via Pydantic default)."""
    return _base_payload(
        stages_override=[
            {
                "name": "Booster",
                "mass_dry_kg": 50.0,
                "mass_propellant_kg": 200.0,
                "burn_time_s": 6.0,
                "nominal_thrust_n": 9000.0,
                "isp_s": 240.0,
                "separation_trigger": "Burnout",
            },
            {
                "name": "Sustainer",
                "mass_dry_kg": 20.0,
                "mass_propellant_kg": 50.0,
                "burn_time_s": 8.0,
                "nominal_thrust_n": 3500.0,
                "isp_s": 250.0,
                "separation_trigger": "Burnout",
            },
        ],
    )


def test_rest_endpoint_hot_returns_200_with_warning(client: TestClient) -> None:
    """Hot staging end-to-end: sandbox mode (default) returns 200 with
    one rule-stage-2-hot-runtime-partial warning."""
    r = client.post("/api/runs", json=_hot_payload())
    assert r.status_code == 200, r.text
    body = r.json()
    hot_warns = _warnings_of_rule(
        body["warnings"], "rule-stage-2-hot-runtime-partial",
    )
    assert len(hot_warns) == 1
    w = hot_warns[0]
    assert w["severity"] == "error"
    # `details` is Dict[str, Any] in the Pydantic model so its inner keys
    # are NOT subject to the alias_generator — they round-trip verbatim
    # in snake_case the way the collector emits them.
    assert w["details"]["stage_name"] == "Booster"
    assert w["details"]["separation_mode"] == "hot"
    assert w["details"]["runtime_status"] == "partial"
    assert w["details"]["mock_debt_id"] == (
        "separation-mode-hot-mirv-parallel-runtime-partial"
    )


def test_rest_endpoint_mirv_returns_200_with_specific_warning(
    client: TestClient,
) -> None:
    """MIRV end-to-end: sandbox mode returns 200 with one
    rule-stage-2-mirv-runtime-partial warning whose text explicitly
    notes "payload spawn yes, per-payload guidance no" (more specific
    than Hot's "aliases to Cold")."""
    r = client.post("/api/runs", json=_mirv_payload())
    assert r.status_code == 200, r.text
    body = r.json()
    mirv_warns = _warnings_of_rule(
        body["warnings"], "rule-stage-2-mirv-runtime-partial",
    )
    assert len(mirv_warns) == 1
    w = mirv_warns[0]
    assert w["severity"] == "error"
    assert "payload spawn yes" in w["message"]
    assert "per-payload guidance" in w["message"]
    assert w["details"]["separation_mode"] == "mirv"
    assert w["details"]["mock_debt_id"] == "mirv-payload-bus-runtime"


def test_rest_endpoint_parallel_returns_200_with_no_separation_warning(
    client: TestClient,
) -> None:
    """Parallel end-to-end: sandbox mode returns 200 with NO
    rule-stage-2-* warning. Regression for Rule #38 honest scope.

    Other warnings (Rule #18 physics, Rule #32 envelope, Rule #16 G2
    role) may emit but none of the rule-stage-2-* family should fire.
    """
    r = client.post("/api/runs", json=_parallel_payload())
    assert r.status_code == 200, r.text
    body = r.json()
    sep_warns = [
        w for w in body["warnings"]
        if w["rule"].startswith("rule-stage-2-")
    ]
    assert sep_warns == [], (
        f"Parallel must NOT warn (J-R7.11.10b closed 2026-06-02). "
        f"Unexpected: {sep_warns}"
    )


def test_rest_endpoint_cold_returns_200_with_no_separation_warning(
    client: TestClient,
) -> None:
    """Cold (default) end-to-end: sandbox mode returns 200 with NO
    rule-stage-2-* warning. Rule #20 determinism regression."""
    r = client.post("/api/runs", json=_cold_payload())
    assert r.status_code == 200, r.text
    body = r.json()
    sep_warns = [
        w for w in body["warnings"]
        if w["rule"].startswith("rule-stage-2-")
    ]
    assert sep_warns == [], f"Cold unexpectedly emitted: {sep_warns}"


# ---------------------------------------------------------------------------
# Strict mode (422) — the cert-pipeline rejection contract
# ---------------------------------------------------------------------------


def test_rest_endpoint_hot_returns_422_under_strict(client: TestClient) -> None:
    """Hot staging + strict_physics_check=True → HTTP 422 via
    maybe_raise_on_strict (the cert pipeline rejects partial-runtime
    authoring). Matches the existing error-severity collectors
    (controller compatibility, guidance↔actuator, integration step,
    autothrottle applicability)."""
    payload = _hot_payload()
    payload["strict_physics_check"] = True
    r = client.post("/api/runs", json=payload)
    assert r.status_code == 422, r.text
    detail = r.json()["detail"]
    assert detail["reason"] == "strict_physics_check_failed"
    # The 422 payload includes the offending warnings; assert at least
    # one of them is our rule-stage-2-hot-runtime-partial.
    blocker_rules = [w["rule"] for w in detail["warnings"]]
    assert "rule-stage-2-hot-runtime-partial" in blocker_rules


def test_rest_endpoint_mirv_returns_422_under_strict(client: TestClient) -> None:
    """MIRV + strict_physics_check=True → HTTP 422."""
    payload = _mirv_payload()
    payload["strict_physics_check"] = True
    r = client.post("/api/runs", json=payload)
    assert r.status_code == 422, r.text
    detail = r.json()["detail"]
    assert detail["reason"] == "strict_physics_check_failed"
    blocker_rules = [w["rule"] for w in detail["warnings"]]
    assert "rule-stage-2-mirv-runtime-partial" in blocker_rules


def test_rest_endpoint_parallel_returns_200_under_strict(
    client: TestClient,
) -> None:
    """Parallel + strict_physics_check=True → still 200 from the
    rule-stage-2-* perspective (no partial-runtime warning for
    Parallel; J-R7.11.10b 2026-06-02 closed the native C++ branch).

    Other unrelated strict-mode warnings (e.g. envelope, controller)
    may still 422 the request, but the rule-stage-2-parallel-runtime-
    partial warning is NOT among them because it does not exist.
    Pins the Rule #38 honest verdict — Parallel is fully wired.
    """
    payload = _parallel_payload()
    payload["strict_physics_check"] = True
    r = client.post("/api/runs", json=payload)
    if r.status_code == 422:
        # An unrelated rule may have 422'd the request. Assert that the
        # rule-stage-2-parallel-runtime-partial rule is NOT in the
        # blocker set (which is the actual contract this test pins).
        detail = r.json()["detail"]
        blocker_rules = [w["rule"] for w in detail["warnings"]]
        assert "rule-stage-2-parallel-runtime-partial" not in blocker_rules, (
            f"Parallel must not emit a rule-stage-2-* blocker — "
            f"J-R7.11.10b closed the native C++ branch. Got: {blocker_rules}"
        )
    else:
        # 200 path: no rule-stage-2-* blocker exists at all.
        assert r.status_code == 200, r.text


def test_rest_endpoint_cold_returns_200_under_strict(client: TestClient) -> None:
    """Cold + strict_physics_check=True → 200 from the rule-stage-2-*
    perspective. Regression: Cold is the default and must not fire any
    partial-runtime warning."""
    payload = _cold_payload()
    payload["strict_physics_check"] = True
    r = client.post("/api/runs", json=payload)
    if r.status_code == 422:
        # Another rule may have 422'd; just assert rule-stage-2-* is not
        # the cause.
        detail = r.json()["detail"]
        blocker_rules = [w["rule"] for w in detail["warnings"]]
        for rule_id in blocker_rules:
            assert not rule_id.startswith("rule-stage-2-"), (
                f"Cold must not emit any rule-stage-2-* blocker. "
                f"Got: {blocker_rules}"
            )
    else:
        assert r.status_code == 200, r.text


# ---------------------------------------------------------------------------
# Essential 9 — Reproducibility (Rule #20)
# ---------------------------------------------------------------------------


def test_same_payload_twice_returns_same_warnings(client: TestClient) -> None:
    """Rule #20 — same inputs → same warnings, structurally identical.

    Pin the determinism contract on the warning emitter (no wall clock,
    no RNG, no hidden state in `_SEPARATION_MODE_RUNTIME_PARTIAL`)."""
    payload = _hot_payload()
    r1 = client.post("/api/runs", json=payload)
    r2 = client.post("/api/runs", json=payload)
    assert r1.status_code == 200 and r2.status_code == 200
    w1 = _warnings_of_rule(
        r1.json()["warnings"], "rule-stage-2-hot-runtime-partial",
    )
    w2 = _warnings_of_rule(
        r2.json()["warnings"], "rule-stage-2-hot-runtime-partial",
    )
    assert w1 == w2


# ---------------------------------------------------------------------------
# Backward-compat
# ---------------------------------------------------------------------------


def test_catalog_path_no_stages_override_no_separation_warning(
    client: TestClient,
) -> None:
    """When stages_override is omitted (catalog path), 0 rule-stage-2-*
    warnings. Catalog YAMLs have their separation_mode values author-
    vetted upstream; the collector only scrutinises wizard-authored
    overrides. This preserves bit-exact behaviour for every pre-J-R-
    STAGE-2 catalog-only caller."""
    payload = _base_payload()  # no stages_override (catalog preset)
    r = client.post("/api/runs", json=payload)
    assert r.status_code == 200, r.text
    body = r.json()
    sep_warns = [
        w for w in body["warnings"]
        if w["rule"].startswith("rule-stage-2-")
    ]
    assert sep_warns == [], f"Catalog path unexpectedly emitted: {sep_warns}"
