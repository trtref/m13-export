"""Phase 12 J-12.5 — Tests for the EstimatorChain (Track A).

Covers:

  * The pure :class:`EstimatorChain` Python class — happy path, prior
    seeding, IMM configuration, policy fallback under WCET overrun,
    diagnostics roll-up.
  * The HTTP surface ``POST /api/nav/chain/update`` — body parsing,
    policy switching, error envelope.

Note: Wall-clock-based assertions are flaky in CI. We inject a
deterministic clock for the WCET tests so the policy decisions are
reproducible regardless of host load.

@req SR-NAV-006, SR-NAV-007
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

from m13_py.server.app import create_app  # noqa: E402
from m13_py.server.estimator_chain import (  # noqa: E402
    ChainSample,
    EstimatorChain,
    ImmModeSpec,
    PhasePriorityPolicy,
    WcetOnlyPolicy,
)


# ---------------------------------------------------------------------------
# Test helpers
# ---------------------------------------------------------------------------


def _stationary_sample(
    *,
    phase_tag: int = 0,
    with_gps: bool = False,
    wcet_budget_us: float | None = None,
) -> ChainSample:
    """A 10 ms IMU sample at rest (1g down). Optionally attaches a GPS fix."""
    return ChainSample(
        imu_accel_body=np.array([0.0, 0.0, -9.80665]),
        imu_gyro_body=np.zeros(3),
        dt=0.01,
        gps_pos_ned=np.array([0.0, 0.0, 0.0]) if with_gps else None,
        gps_vel_ned=np.zeros(3) if with_gps else None,
        phase_tag=phase_tag,
        wcet_budget_us=wcet_budget_us,
    )


class _FakeClock:
    """Monotonic clock that advances by a fixed delta per call.

    Each call returns ``base + step * delta`` where ``step`` increments
    after every call. Used by the WCET tests so the per-estimator
    timings are reproducible: every estimator block is exactly two
    clock reads (start + end), so the wall-clock per block is
    ``delta`` seconds.
    """

    def __init__(self, delta_s: float) -> None:
        self.delta_s = delta_s
        self.step = 0

    def __call__(self) -> float:
        out = self.step * self.delta_s
        self.step += 1
        return out


# ---------------------------------------------------------------------------
# 1. Construction + happy-path step
# ---------------------------------------------------------------------------


def test_chain_runs_all_three_estimators_per_step() -> None:
    chain = EstimatorChain()
    chain.set_prior(np.zeros(3), np.zeros(3), np.array([1.0, 0.0, 0.0, 0.0]))
    # Without IMM modes, IMM should NOT be ticked — its timing stays None.
    r = chain.step(_stationary_sample(with_gps=True))

    # EKF and MHE always tick.
    assert r.ekf_us is not None and r.ekf_us >= 0.0
    assert r.mhe_us is not None and r.mhe_us >= 0.0
    # IMM has no modes → skipped.
    assert r.imm_us is None
    # Default policy with phase_tag=0 → "ekf" priority.
    assert r.active == "ekf"
    assert r.switched is False  # first step never counts as a switch


def test_chain_with_imm_ticks_all_three() -> None:
    chain = EstimatorChain()
    chain.configure_imm(
        modes=[
            ImmModeSpec(name="BOOST", phase_tag=1, pos_ned=np.zeros(3)),
            ImmModeSpec(name="COAST", phase_tag=3, pos_ned=np.zeros(3)),
        ],
        transition_matrix=np.array([[0.95, 0.05], [0.05, 0.95]]),
    )
    chain.set_prior(np.zeros(3), np.zeros(3), np.array([1.0, 0.0, 0.0, 0.0]))
    r = chain.step(_stationary_sample(phase_tag=3, with_gps=True))

    assert r.ekf_us is not None
    assert r.mhe_us is not None
    assert r.imm_us is not None
    # Coast → IMM preferred (if budget unset, top of priority list wins
    # on the first step where last_timings is empty).
    assert r.active == "imm"


# ---------------------------------------------------------------------------
# 2. Phase-based selection
# ---------------------------------------------------------------------------


def test_phase_priority_policy_selects_mhe_in_boost() -> None:
    p = PhasePriorityPolicy()
    # Empty timings → falls through to top priority for the phase.
    assert p.select(_stationary_sample(phase_tag=1), {}) == "mhe"
    assert p.select(_stationary_sample(phase_tag=2), {}) == "mhe"


def test_phase_priority_policy_selects_imm_in_coast_terminal() -> None:
    p = PhasePriorityPolicy()
    assert p.select(_stationary_sample(phase_tag=3), {}) == "imm"
    assert p.select(_stationary_sample(phase_tag=4), {}) == "imm"


def test_phase_priority_policy_falls_back_to_ekf_for_unknown_phase() -> None:
    p = PhasePriorityPolicy()
    assert p.select(_stationary_sample(phase_tag=0), {}) == "ekf"
    assert p.select(_stationary_sample(phase_tag=99), {}) == "ekf"


# ---------------------------------------------------------------------------
# 3. WCET fallback (deterministic clock)
# ---------------------------------------------------------------------------


def test_wcet_overrun_drops_mhe_to_imm_in_boost() -> None:
    """Inject a clock that makes every estimator block cost 100 μs.

    With the budget at 50 μs, the policy must drop from MHE (top of the
    BOOST priority) to IMM (next), then to EKF (last). Confirm the
    chosen estimator on the SECOND step (the first step's policy
    decision uses empty last_timings, so it picks the top priority).
    """
    clock = _FakeClock(delta_s=100e-6)  # 100 μs per perf_counter delta
    chain = EstimatorChain(policy=PhasePriorityPolicy(), clock=clock)
    chain.configure_imm(
        modes=[ImmModeSpec(name="BOOST", phase_tag=1)],
        transition_matrix=np.array([[1.0]]),
    )
    chain.set_prior(np.zeros(3), np.zeros(3), np.array([1.0, 0.0, 0.0, 0.0]))

    # Step 1 — last_timings empty → policy picks MHE (top of boost prio).
    r1 = chain.step(_stationary_sample(phase_tag=1, wcet_budget_us=50.0))
    assert r1.active == "mhe"

    # Step 2 — last_timings = {ekf:100, mhe:100, imm:100}, budget=50 →
    # everyone over budget → policy walks the priority and falls
    # through to the last entry (ekf for boost).
    r2 = chain.step(_stationary_sample(phase_tag=1, wcet_budget_us=50.0))
    assert r2.active == "ekf"
    assert r2.switched is True
    assert r2.wcet_overrun is True


def test_wcet_only_policy_picks_cheapest_within_budget() -> None:
    """``wcet_only`` ignores phase entirely.

    With a 1-second budget, every estimator fits → top of the WcetOnly
    priority (ekf) is chosen.
    """
    chain = EstimatorChain(policy=WcetOnlyPolicy())
    chain.set_prior(np.zeros(3), np.zeros(3), np.array([1.0, 0.0, 0.0, 0.0]))
    r = chain.step(
        _stationary_sample(phase_tag=1, wcet_budget_us=1_000_000.0)
    )
    assert r.active == "ekf"  # WcetOnly priority always starts at ekf.


# ---------------------------------------------------------------------------
# 4. Diagnostics roll-up
# ---------------------------------------------------------------------------


def test_diagnostics_counts_active_steps_and_switches() -> None:
    chain = EstimatorChain()
    chain.configure_imm(
        modes=[ImmModeSpec(name="BOOST", phase_tag=1)],
        transition_matrix=np.array([[1.0]]),
    )
    chain.set_prior(np.zeros(3), np.zeros(3), np.array([1.0, 0.0, 0.0, 0.0]))

    # Two boost samples → both should pick MHE (no budget).
    chain.step(_stationary_sample(phase_tag=1))
    chain.step(_stationary_sample(phase_tag=1))
    # Then a coast sample → switch to IMM.
    chain.step(_stationary_sample(phase_tag=3))
    # And a prelaunch sample → switch to EKF.
    chain.step(_stationary_sample(phase_tag=0))

    d = chain.diagnostics()
    assert d.steps == 4
    assert d.mhe_active_steps == 2
    assert d.imm_active_steps == 1
    assert d.ekf_active_steps == 1
    # Switches: mhe→mhe (no), mhe→imm (yes), imm→ekf (yes) = 2.
    assert d.switches == 2
    assert d.policy == "phase_priority"
    # Means populated only for estimators that actually ran on at least
    # one step. EKF + MHE always tick → both > 0. IMM ticked too.
    assert d.ekf_mean_us > 0.0
    assert d.mhe_mean_us > 0.0
    assert d.imm_mean_us > 0.0


def test_chain_state_reflects_active_estimator() -> None:
    """The chain's reported state must come from the active estimator,
    not a hardcoded one."""
    chain = EstimatorChain()
    chain.configure_imm(
        modes=[ImmModeSpec(name="ATX", phase_tag=3, pos_ned=np.array([7.0, 0, 0]))],
        transition_matrix=np.array([[1.0]]),
    )
    # Seed EKF at a different position so we can tell them apart.
    chain.set_prior(
        np.array([100.0, 0, 0]), np.zeros(3), np.array([1.0, 0, 0, 0])
    )

    # Coast phase → IMM active. Combined IMM state = the only mode's
    # state ≈ (7, 0, 0); EKF would have predicted ≈ (100, 0, ~0).
    r = chain.step(_stationary_sample(phase_tag=3))
    assert r.active == "imm"
    # IMM is at (7, 0, 0); not the EKF's (100, 0, …).
    assert abs(r.state.pos_ned[0] - 7.0) < 1e-3


# ---------------------------------------------------------------------------
# 5. HTTP — POST /api/nav/chain/update
# ---------------------------------------------------------------------------


@pytest.fixture()
def client() -> TestClient:
    return TestClient(create_app())


def test_chain_endpoint_runs_minimal_payload(client: TestClient) -> None:
    """Smallest valid request: just the IMU samples — no IMM modes,
    no prior, default policy."""
    body = {
        "samples": [
            {
                "imu_accel_body": {"x": 0, "y": 0, "z": -9.80665},
                "imu_gyro_body": {},
                "dt": 0.01,
            }
        ] * 5,
    }
    r = client.post("/api/nav/chain/update", json=body)
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["active_estimator_final"] == "ekf"
    assert len(out["per_step"]) == 5
    assert out["diagnostics"]["steps"] == 5
    assert out["diagnostics"]["policy"] == "phase_priority"


def test_chain_endpoint_with_imm_modes_uses_imm_in_coast(client: TestClient) -> None:
    body = {
        "modes": [
            {"name": "BOOST", "phase_tag": 1,
             "init_state": {"pos_ned": {"x": 0, "y": 0, "z": 0}}},
            {"name": "COAST", "phase_tag": 3,
             "init_state": {"pos_ned": {"x": 50, "y": 0, "z": 0}}},
        ],
        "transition_matrix": [[0.95, 0.05], [0.05, 0.95]],
        "samples": [
            {
                "imu_accel_body": {"x": 0, "y": 0, "z": -9.80665},
                "imu_gyro_body": {},
                "dt": 0.01,
                "phase_tag": 3,
                "gps": {"pos_ned": {"x": 50, "y": 0, "z": 0}, "pos_sigma_m": 2.0},
            }
        ] * 6,
    }
    r = client.post("/api/nav/chain/update", json=body)
    assert r.status_code == 200, r.text
    out = r.json()
    # Coast phase + IMM modes configured → policy picks IMM.
    assert out["active_estimator_final"] == "imm"
    # Final IMM combined state should converge near (50, 0, 0).
    final = out["final_state"]
    assert abs(final["pos_ned"]["x"] - 50.0) < 5.0


def test_chain_endpoint_rejects_unknown_policy(client: TestClient) -> None:
    body = {
        "samples": [
            {"imu_accel_body": {"z": -9.80665}, "imu_gyro_body": {}, "dt": 0.01},
        ],
        "policy": {"kind": "imm_only_premium"},  # not registered
    }
    r = client.post("/api/nav/chain/update", json=body)
    assert r.status_code == 400
    assert "phase_priority" in r.json()["detail"]


def test_chain_endpoint_rejects_empty_samples(client: TestClient) -> None:
    r = client.post("/api/nav/chain/update", json={"samples": []})
    assert r.status_code == 400


def test_chain_endpoint_supports_wcet_only_policy(client: TestClient) -> None:
    body = {
        "samples": [
            {
                "imu_accel_body": {"z": -9.80665},
                "imu_gyro_body": {},
                "dt": 0.01,
                "phase_tag": 1,
                "wcet_budget_us": 1_000_000.0,
            }
        ] * 3,
        "policy": {"kind": "wcet_only"},
    }
    r = client.post("/api/nav/chain/update", json=body)
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["diagnostics"]["policy"] == "wcet_only"
    # With a budget that always fits, EKF (top of WcetOnly priority) wins.
    assert out["active_estimator_final"] == "ekf"


def test_chain_endpoint_rejects_wrong_size_transition_matrix(client: TestClient) -> None:
    body = {
        "modes": [
            {"name": "A", "phase_tag": 1,
             "init_state": {"pos_ned": {"x": 0}}},
            {"name": "B", "phase_tag": 2,
             "init_state": {"pos_ned": {"x": 0}}},
        ],
        "transition_matrix": [[0.5, 0.5, 0.0]],  # wrong shape
        "samples": [
            {"imu_accel_body": {"z": -9.80665}, "imu_gyro_body": {}, "dt": 0.01},
        ],
    }
    r = client.post("/api/nav/chain/update", json=body)
    assert r.status_code == 400
    assert "transition_matrix" in r.json()["detail"]


# ---------------------------------------------------------------------------
# 6. GNC schema integration — the new 'chain' backend round-trips
# ---------------------------------------------------------------------------


def test_navigation_backend_chain_passes_validate(client: TestClient) -> None:
    """The Stage 3 wizard's GNC validator must accept ``backend='chain'``
    end-to-end once the run-wire Python factory was fixed.

    Lifecycle:
      * J-R3.5.5 (2026-05-10) — original test: ``chain`` passes /validate
        + the chain payload is required.
      * J-GNC-STRUCT.1 (2026-06-29) — J-CPP-4 registered the native
        ``EstimatorChainNavigation`` constructor and fixed its pybind wiring,
        so ``chain`` is now runnable at /api/runs and no longer emits a
        navigation dispatch-drift error.
      * J-D6.RULE86.1 (2026-06-05) — the children themselves are now
        constrained by ``CHAIN_CHILD_BACKENDS`` ⊆ ``RUNNABLE_NAVIGATION_
        BACKENDS`` (Rule #86). The Pydantic ``NavigationChainStage`` layer
        accepts only ekf15/ekf22/ukf15/ckf15 — the round-trip below
        proves the chain-stages payload still loads structurally.

    Post-fix expectations:
      * HTTP 200 (Pydantic-structural acceptance).
      * ``body['valid']`` is **True** — chain is now runnable after
        the J-GNC-STRUCT.1 fixes.
      * The chain structure round-trips into ``body['config']`` unchanged
        so the operator can see what they posted.
    """
    payload = {
        "navigation": {
            "backend": "chain",
            "q": [],
            "r": [],
            "chain": {
                "stages": [
                    {"backend": "ekf15", "phase": "boost"},
                    {"backend": "ekf22", "phase": "coast"},
                ],
                "policy": "phase_priority",
                "wcetBudgetUs": 2000.0,
            },
        },
    }
    r = client.post("/api/gnc-config/validate", json=payload)
    assert r.status_code == 200, r.text
    body = r.json()

    # J-GNC-STRUCT.1: ``chain`` now builds successfully in the run-wire.
    assert body["valid"] is True, "chain is now runnable and must validate true"
    assert all(
        err.get("type") != "dispatch_drift.navigation_backend_not_runnable"
        for err in body.get("errors", [])
    )

    # Structural round-trip — the chain payload still loads through the
    # Pydantic layer (children are valid Rule #86 ekf15/ekf22), so the
    # operator can see what they posted. Chain is accepted here now;
    # there is no navigation dispatch-drift rejection.
    assert body["config"]["navigation"]["backend"] == "chain"
    assert len(body["config"]["navigation"]["chain"]["stages"]) == 2
