"""J-R7.SENSOR-PHASE — direct estimator-level proof that the Stage 3.1 per-phase
aiding gate (``gnc::SimSnapshot.{gps,baro,mag}_available``) actually changes the
Kalman estimate (Rule #16 runtime reach, observed AT SOURCE).

Why not assert through the closed-loop trajectory? The closed-loop CPA
(``miss.min_range_m``) is confounded by the separate inert-fin / control-authority
issue (J-R7.CH7.13): a PN run currently flies near-ballistic, so the trajectory is
insensitive to the nav estimate even when the estimate clearly differs. The gate
ACTS on the estimator, so this test asserts the estimator output — the honest,
non-confounded observable (Rule #36 — prove the effect where it happens).

Deterministic (Rule #20): ``add_measurement_noise=False`` so the only difference
between the two runs is the gate, not RNG.

Scenario: truth ACCELERATES along +X at a constant 20 m/s² while the IMU reports
zero specific force, so the EKF predict alone keeps the X estimate near 0. With
GPS fused the position innovation pulls the estimate toward the accelerating
truth; with GPS gated off the estimate stays put. After 2 s the two X estimates
differ by tens of metres.

@req SR-SNS-PHASE-GATE-001 Rule #16 Rule #20
"""
from __future__ import annotations

import numpy as np

import m13_py

_DT_S = 0.01
_DURATION_STEPS = 201  # t = 0 .. 2.0 s inclusive
_TRUTH_ACCEL_X_M_S2 = 20.0


def _final_estimate_x(gps_available: bool) -> float:
    cfg = m13_py.gnc.EKF15NavConfig()
    cfg.add_measurement_noise = False  # deterministic — isolate the gate
    cfg.gps_update_hz = 10.0
    cfg.baro_update_hz = 0.0  # isolate the GPS gate from baro aiding
    # Disable innovation gating for THIS isolated test: the truth accelerates
    # hard (20 m/s²) so the position innovation grows fast; with the chi-square
    # gate on, large fixes get rejected and the fused estimate tracks only
    # weakly. We are proving the GATE flips fusion on/off — not testing
    # innovation rejection — so let every fix in for a clean, large divergence.
    cfg.gate_innovations = False
    nav = m13_py.gnc.EKF15Navigation(False, cfg)
    last_x = 0.0
    for k in range(_DURATION_STEPS):
        t = k * _DT_S
        x = 0.5 * _TRUTH_ACCEL_X_M_S2 * t * t
        vx = _TRUTH_ACCEL_X_M_S2 * t
        s = m13_py.gnc.SimSnapshot()
        s.position = np.array([x, 0.0, 0.0])
        s.velocity = np.array([vx, 0.0, 0.0])
        s.quaternion = np.array([1.0, 0.0, 0.0, 0.0])
        s.angular_velocity = np.array([0.0, 0.0, 0.0])
        s.accel_body = np.array([0.0, 0.0, 0.0])  # IMU reports zero specific force
        s.has_accel_body = True
        s.gps_available = gps_available
        ns = nav.update(t, s)
        last_x = float(np.asarray(ns.pos_ned)[0])
    return last_x


def test_gps_gate_changes_ekf_estimate() -> None:
    """GPS-ON fuses the position fix and tracks the accelerating truth; GPS-OFF
    (gated) dead-reckons on the zero-specific-force predict and stays near 0.
    The estimates must diverge by metres — direct proof the perPhase gate
    reaches the estimator's measurement-fusion step."""
    x_on = _final_estimate_x(gps_available=True)
    x_off = _final_estimate_x(gps_available=False)
    assert abs(x_on - x_off) > 5.0, (x_on, x_off)
    # GPS-on is the run that moved toward the (accelerating) truth.
    assert x_on > x_off


def test_gate_estimate_is_deterministic() -> None:
    """Rule #20: same gate + no measurement noise ⇒ bit-identical estimate."""
    assert _final_estimate_x(True) == _final_estimate_x(True)
    assert _final_estimate_x(False) == _final_estimate_x(False)


def test_gps_on_tracks_truth_better_than_off() -> None:
    """Sanity on the scenario: GPS-on lands meaningfully closer to the truth
    X (≈40 m at t=2 s) than GPS-off, confirming the gate's direction."""
    truth_x = 0.5 * _TRUTH_ACCEL_X_M_S2 * (2.0**2)  # = 40 m
    x_on = _final_estimate_x(True)
    x_off = _final_estimate_x(False)
    assert abs(x_on - truth_x) < abs(x_off - truth_x)
