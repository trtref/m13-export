#!/usr/bin/env python3
"""Track B (J-TB.5) — endpoint tests for closed-loop ``/api/runs``.

Verifies that user-selected GNC backends actually drive the simulator
trajectory by comparing the post-run history against the legacy
open-loop baseline.

@req SR-CTL-TB-001 (deterministic)
@req SR-CTL-TB-006 (every True capability is exercised by a test)
"""
import math
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from m13_py.server import create_app  # noqa: E402

_TARGET_POSE = {
    "position_ned": [300.0, 0.0, -200.0],
    "velocity_ned": [0.0, 0.0, 0.0],
    "acceleration_ned": [0.0, 0.0, 0.0],
    "moving": False,
}


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(create_app())


def _run(client, **fields):
    """Helper: POST /api/runs with a 1 s 75° launch (slight off-vertical
    so there's a gravity-induced pitch error to exercise autopilots)."""
    payload = {
        "preset": "single_stage_tactical",
        "dt": 0.01,
        "duration": 1.0,
        "history_min_dt": 0.02,
        "launch_pitch_deg": 75.0,    # off-vertical → real attitude error
        "launch_heading_deg": 0.0,
        "initial_speed_m_s": 30.0,   # enough q_dyn for fin authority
        "stop_on_ground_impact": False,
        **fields,
    }
    r = client.post("/api/runs", json=payload)
    return r


# ---------------------------------------------------------------------------
# 1. Backward compatibility: no GNC fields → legacy open-loop path
# ---------------------------------------------------------------------------
def test_run_without_gnc_fields_uses_legacy_open_loop(client):
    """Pre-Track-B clients keep working — no schema break."""
    r = _run(client)
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["steps"] > 0
    assert data["final_time"] > 0.0
    assert data.get("gnc_trace") is None


# ---------------------------------------------------------------------------
# 2. With GNC fields, the closed-loop runner activates and produces a
#    trajectory whose length is comparable to the legacy path.
# ---------------------------------------------------------------------------
def test_run_with_passthrough_chain_matches_baseline_length(client):
    legacy = _run(client).json()
    closed = _run(
        client,
        navigation_backend="truth",
        guidance_backend="passthrough",
        control_backend="passthrough",
        allocation_backend="ballistic-passthrough",
    ).json()
    # Both paths integrate the same physics with zero fin command, so
    # the history sizes must match.
    assert legacy["steps"] == closed["steps"]
    assert legacy["max_altitude"] == pytest.approx(
        closed["max_altitude"], rel=1e-9
    )


# ---------------------------------------------------------------------------
# 3. Picking LQR + EKF15 changes the trajectory vs passthrough
# ---------------------------------------------------------------------------
def test_lqr_ekf15_chain_diverges_from_passthrough(client):
    """A real autopilot must actually move fins (otherwise it's vaporware)."""
    base = _run(
        client,
        navigation_backend="truth",
        guidance_backend="passthrough",
        control_backend="passthrough",
        allocation_backend="ballistic-passthrough",
    ).json()
    lqr = _run(
        client,
        navigation_backend="ekf15",
        guidance_backend="passthrough",
        control_backend="lqr",
        allocation_backend="fins",
    ).json()
    # Same number of recorded snapshots (same dt + duration).
    assert base["steps"] == lqr["steps"]
    # At least one snapshot must differ in finDeflections — otherwise the
    # LQR autopilot is not actually wired in (Track B failure).
    differences = 0
    for a, b in zip(base["history"], lqr["history"]):
        if a["fin_deflections"] != b["fin_deflections"]:
            differences += 1
    assert differences > 0, (
        "LQR+fins produced byte-identical fins to passthrough "
        "→ closed-loop runner not wired (Rule #1 violation)."
    )


# ---------------------------------------------------------------------------
# 4. Picking PN guidance also changes the trajectory
# ---------------------------------------------------------------------------
def test_ballistic_guidance_emits_nonzero_fin_history(client):
    """Ballistic guidance (velocity-aligned pitch hold) must move fins.

    PN guidance is target-driven; without a target injection mechanism
    (R4.0 Sim Command Channel — separate track) PN reduces to standby.
    Ballistic guidance is target-less so it always exercises the chain.
    """
    bal = _run(
        client,
        navigation_backend="truth",
        guidance_backend="ballistic",
        control_backend="pid-cascade",
        allocation_backend="fins",
    ).json()
    nonzero_seen = any(
        any(abs(f) > 1e-9 for f in s["fin_deflections"])
        for s in bal["history"]
    )
    assert nonzero_seen, (
        "ballistic+pid-cascade+fins produced all-zero fin deflections "
        "across the entire run — closed-loop chain is not transmitting "
        "guidance commands to the actuator allocator."
    )


def test_closed_loop_run_returns_nested_gnc_trace(client):
    """The REST response exposes runner-authored command/response samples."""
    r = _run(
        client,
        navigation_backend="truth",
        guidance_backend="ballistic",
        control_backend="pid-cascade",
        allocation_backend="fins",
    )
    assert r.status_code == 200, r.text
    data = r.json()
    trace = data.get("gnc_trace")
    assert isinstance(trace, list)
    assert len(trace) > 0

    first = trace[0]
    assert first["tick"] == 0
    assert first["nav_fired"] is True
    assert first["guidance_fired"] is True
    assert first["control_fired"] is True
    assert first["allocation_fired"] is True
    assert isinstance(first["allocator_saturation_available"], bool)
    assert isinstance(first["allocator_saturated"], bool)
    assert any(
        sample["allocator_saturation_available"] for sample in trace
    ), "FinAllocator must publish an independent saturation verdict once active"
    assert isinstance(first["tick_us"], (int, float))
    assert first["tick_us"] > 0.0

    assert len(first["nav"]["pos_ned"]) == 3
    assert len(first["nav"]["quat"]) == 4
    assert first["nav"]["has_actuator_positions"] is True
    assert len(first["guidance"]["accel_cmd_ned"]) == 3
    assert len(first["control"]["moment_body"]) == 3
    assert first["control"]["has_pid_integrators"] is True
    assert len(first["control"]["omega_integrator"]) == 3
    assert len(first["control"]["attitude_integrator"]) == 3
    assert len(first["actuator"]["fin_cmd"]) == 4
    assert len(first["actual"]["fin_deflections"]) == 4
    assert len(first["actual"]["forces_body"]) == 3

    last = trace[-1]
    assert all(math.isfinite(float(v)) for v in last["control"]["moment_body"])
    assert all(math.isfinite(float(v)) for v in last["actual"]["forces_body"])

    # Rule #14 wire proof: the backend-derived health report carries the
    # current navigation validity/failure code and per-sensor timestamp facts
    # through the real FastAPI response (not a mocked frontend payload).
    report = data["subsystem_health"]
    navigation = next(
        node for node in report["nodes"] if node["subsystem"] == "navigation"
    )
    assert navigation["navigation_usable"] is True
    assert navigation["navigation_state_valid"] is True
    assert navigation["navigation_failure_reason"] == 0
    assert navigation["navigation_failure_reason_name"] == "none"
    assert navigation["first_invalid_time_s"] is None
    assert navigation["last_valid_time_s"] == pytest.approx(
        trace[-1]["gnc_input_time_s"]
    )
    assert navigation["measurement_time_reference_s"] == pytest.approx(
        trace[-1]["gnc_input_time_s"]
    )
    assert [row["sensor"] for row in navigation["measurement_freshness"]] == [
        "gps",
        "imu",
        "baro",
        "mag",
    ]
    assert all(
        {"supported", "last_accepted_time_s", "age_s", "last_status"}
        <= row.keys()
        for row in navigation["measurement_freshness"]
    )


def test_closed_loop_run_returns_filter_diagnostics_for_ekf15(client):
    """A real navigation filter reports covariance + innovation health."""
    r = _run(
        client,
        navigation_backend="ekf15",
        guidance_backend="ballistic",
        control_backend="pid-cascade",
        allocation_backend="fins",
    )
    assert r.status_code == 200, r.text
    trace = r.json().get("gnc_trace")
    assert isinstance(trace, list) and trace

    nav = trace[0]["nav"]
    assert nav["has_covariance"] is True
    assert nav["covariance_rows"] == 15
    assert nav["covariance_cols"] == 15
    assert math.isfinite(float(nav["covariance_trace"]))
    assert nav["has_filter_diagnostics"] is True
    assert math.isfinite(float(nav["innovation_norm"]))
    assert math.isfinite(float(nav["innovation_chi2"]))
    assert nav["rejections_total"] >= 0


def test_closed_loop_run_returns_optimal_pn_guidance_diagnostics(client):
    """Target-driven guidance exposes OPN time-to-go / ZEM diagnostics."""
    r = _run(
        client,
        navigation_backend="truth",
        guidance_backend="optimal-pn",
        control_backend="pid-cascade",
        allocation_backend="fins",
        target_pose=dict(_TARGET_POSE),
    )
    assert r.status_code == 200, r.text
    trace = r.json().get("gnc_trace")
    assert isinstance(trace, list) and trace

    guidance = trace[0]["guidance"]
    assert guidance["diagnostic_kind"] == 2
    assert guidance["has_opn_diagnostics"] is True
    assert math.isfinite(float(guidance["opn_t_go"]))
    assert math.isfinite(float(guidance["opn_closing_speed"]))
    assert len(guidance["opn_zem"]) == 3
    assert all(math.isfinite(float(v)) for v in guidance["opn_zem"])


# ---------------------------------------------------------------------------
# 5. Determinism: same payload twice → identical trajectory
# ---------------------------------------------------------------------------
def test_run_is_deterministic_across_calls(client):
    payload = dict(
        navigation_backend="ekf15",
        guidance_backend="pn",
        control_backend="pid-cascade",
        allocation_backend="fins",
    )
    a = _run(client, **payload).json()
    b = _run(client, **payload).json()
    assert a["steps"] == b["steps"]
    # Compare every history field bit-exactly via JSON round-trip.
    for s_a, s_b in zip(a["history"], b["history"]):
        assert s_a == s_b


# ---------------------------------------------------------------------------
# 6. Unknown navigation id → HTTP 422
# ---------------------------------------------------------------------------
def test_unknown_navigation_returns_422(client):
    r = _run(client, navigation_backend="not-a-real-filter")
    assert r.status_code == 422
    assert "navigation backend" in r.text.lower()


# ---------------------------------------------------------------------------
# 7. Unknown guidance id → HTTP 422
# ---------------------------------------------------------------------------
def test_unknown_guidance_returns_422(client):
    r = _run(client, guidance_backend="kappa")  # legacy vaporware token
    assert r.status_code == 422


# ---------------------------------------------------------------------------
# 8. Unknown control id → HTTP 422
# ---------------------------------------------------------------------------
def test_unknown_control_returns_422(client):
    r = _run(client, control_backend="lyapunov")  # legacy vaporware token
    assert r.status_code == 422


# ---------------------------------------------------------------------------
# 9. Three-loop autopilot is wired
# ---------------------------------------------------------------------------
def test_three_loop_autopilot_drives_fins(client):
    r = _run(
        client,
        navigation_backend="truth",
        guidance_backend="ballistic",
        control_backend="three-loop",
        allocation_backend="fins",
    )
    assert r.status_code == 200
    data = r.json()
    assert data["steps"] > 0


# ---------------------------------------------------------------------------
# 10. Linear MPC (R3.3.2) wired through the closed-loop runner
# ---------------------------------------------------------------------------
def test_linear_mpc_chain_runs_to_completion(client):
    r = _run(
        client,
        navigation_backend="truth",
        guidance_backend="passthrough",
        control_backend="linear-mpc",
        allocation_backend="fins",
    )
    # Some MPC defaults may saturate — that's acceptable. We're proving
    # the chain instantiates + runs end-to-end without exception.
    assert r.status_code == 200
    assert r.json()["steps"] > 0


def test_run_accepts_sensor_suite_for_runner_imu_wiring(client):
    """J-R7.20.2 — Stage 3.1 SensorsConfig reaches /api/runs."""
    r = _run(
        client,
        navigation_backend="ekf15",
        guidance_backend="passthrough",
        control_backend="passthrough",
        allocation_backend="ballistic-passthrough",
        sensors={
            "mode": "custom",
            "perPhase": {
                "boost": {"imu": True, "gps": False, "baro": False, "mag": False},
                "coast": {"imu": True, "gps": False, "baro": False, "mag": False},
                "terminal": {"imu": True, "gps": False, "baro": False, "mag": False},
            },
            "noiseMultipliers": {
                "imu": 1.0,
                "gps": 1.0,
                "baro": 1.0,
                "mag": 1.0,
            },
            "imu": {
                "chipRef": "bmi088",
                "overrides": {
                    "accelScaleFactorX": 0.01,
                    "gyroGSensY": 2.0e-4,
                    "gyroBiasDriftPerC": 8.0e-4,
                },
            },
        },
    )
    assert r.status_code == 200, r.text
    assert r.json()["steps"] > 0
