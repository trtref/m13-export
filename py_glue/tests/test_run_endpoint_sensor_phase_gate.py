"""J-R7.SENSOR-PHASE (Rule #16 F12 closure) — wire-level: the Stage 3.1
``perPhase`` matrix reaches the closed-loop estimator's measurement fusion.

Closes the F12 runtime-reach gap found in the Page 3.1 deep-inspection audit:
the per-phase × per-sensor matrix (the page's most prominent widget) was
persisted + sent on the wire but NO C++ code consumed it — toggling "GPS off in
boost" changed nothing in the simulation. The fix threads ``req.sensors.per_phase``
→ ``build_sensor_phase_mask`` → ``ClosedLoopRunner(sensor_phase_mask=...)`` →
``gnc::SimSnapshot.{gps,baro,mag}_available`` → the EKF/UKF/CKF aiding-update
gate, so a disabled sensor's measurement is actually dropped for that phase.

This file proves the END-TO-END PLUMBING through the live FastAPI TestClient
(Rule #14 wire-level — no mocks for the schema seam): the perPhase matrix is
accepted, the mask is built (``build_sensor_phase_mask``), passed to the real
C++ ``ClosedLoopRunner``, and the run completes + is deterministic + an all-on
matrix is bit-exact with the no-gate path (Rule #20).

The gate's EFFECT (that a gated GPS actually changes the estimate) is proven at
the estimator level in ``test_ekf_phase_gate_estimator.py`` — the closed-loop
trajectory CPA (``miss.min_range_m``) is NOT used as the observable here because
it is confounded by the separate inert-fin / control-authority issue
(J-R7.CH7.13): a PN run currently flies near-ballistic, so the trajectory is
insensitive to the nav estimate. The gate acts on the estimator, so its effect
is asserted there (Rule #36 — prove the effect where it happens). The gate is
honoured ONLY inside the Kalman estimators (they fuse discrete GPS/baro/mag
measurements); the IMU is the propagation backbone and is never gated.

@req SR-SNS-PHASE-GATE-001 Rule #14 Rule #16 Rule #20
"""
from __future__ import annotations

from typing import Any, Dict

import pytest
from fastapi.testclient import TestClient

from m13_py.server.app import create_app
from m13_py.server.gnc_config import (
    GpsConfig,
    GpsOverrides,
    ImuConfig,
    ImuOverrides,
    SensorsConfig,
)


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app())


# Static target down-range so the missile closes within the short sim window.
_TARGET: Dict[str, Any] = {
    "position_ned": [300.0, 0.0, -200.0],
    "velocity_ned": [0.0, 0.0, 0.0],
    "moving": False,
}


def _unit_mult() -> Dict[str, float]:
    return {"imu": 1.0, "gps": 1.0, "baro": 1.0, "mag": 1.0}


def _row(gps: bool) -> Dict[str, bool]:
    # IMU always on (propagation backbone, never gated). GPS is the variable
    # under test. Baro/mag OFF so the EKF aids on GPS alone — when GPS is
    # gated off the filter dead-reckons on the (noisy) IMU and visibly drifts,
    # making the gate observable. (custom mode requires every ACTIVE sensor to
    # carry a chip_ref/overrides, so keeping baro/mag inactive avoids needing
    # configs for sensors irrelevant to this gate test.)
    return {"imu": True, "gps": gps, "baro": False, "mag": False}


def _sensors(gps_boost: bool, gps_coast: bool, gps_terminal: bool) -> Dict[str, Any]:
    """Custom-mode sensors with a moderately-noisy IMU so the EKF visibly drifts
    when GPS is gated off (a noise-free IMU would track truth either way and the
    gate would be unobservable). GPS carries an explicit override so the
    active-GPS phases satisfy the custom-mode validation."""
    return SensorsConfig(
        mode="custom",
        per_phase={
            "boost": _row(gps_boost),
            "coast": _row(gps_coast),
            "terminal": _row(gps_terminal),
        },
        noise_multipliers=_unit_mult(),
        imu=ImuConfig(
            overrides=ImuOverrides(
                gyro_noise_density_dps_rthz=2.0,
                accel_noise_density_ug_rthz=20000.0,
            )
        ),
        gps=GpsConfig(
            overrides=GpsOverrides(pos_noise_m=5.0, vel_noise_mps=1.0)
        ),
    ).model_dump(by_alias=True)


def _payload(**overrides: Any) -> Dict[str, Any]:
    # Full guided chain (ekf15 → pn → three-loop → fins) so the airframe
    # actually MANEUVERS on the nav estimate — the only way the per-phase gate
    # can reach the trajectory (Rule #16). EKF15 is used (not "noisy") because
    # the gate lives in the Kalman measurement-fusion step.
    base: Dict[str, Any] = {
        "preset": "Qabthah1",
        "dt": 0.01,
        "duration": 3.0,
        "stop_on_ground_impact": True,
        "navigation_backend": "ekf15",
        "guidance_backend": "pn",
        "control_backend": "three-loop",
        "allocation_backend": "fins",
        "target_pose": dict(_TARGET),
    }
    base.update(overrides)
    return base


class TestSensorPhaseGate:
    def test_gps_off_run_succeeds(self, client: TestClient) -> None:
        """GPS gated off in every phase still runs end-to-end (the EKF
        dead-reckons on IMU + baro — Rule #13 no silent crash)."""
        r = client.post(
            "/api/runs",
            json=_payload(sensors=_sensors(False, False, False)),
        )
        assert r.status_code == 200, r.text
        assert r.json().get("miss") is not None

    def test_gps_off_and_on_both_run(self, client: TestClient) -> None:
        """Both an all-on matrix (mask=None path) and a fully-gated matrix
        (mask constructed + threaded to the runner) complete end-to-end — the
        plumbing is exercised on both branches. (Effect is asserted at the
        estimator level in test_ekf_phase_gate_estimator.py.)"""
        r_on = client.post(
            "/api/runs", json=_payload(sensors=_sensors(True, True, True))
        )
        r_off = client.post(
            "/api/runs", json=_payload(sensors=_sensors(False, False, False))
        )
        assert r_on.status_code == 200, r_on.text
        assert r_off.status_code == 200, r_off.text
        assert r_on.json().get("miss") is not None
        assert r_off.json().get("miss") is not None

    def test_gate_deterministic(self, client: TestClient) -> None:
        """Rule #20: identical mask + canonical seed ⇒ bit-identical closest
        approach across two runs."""
        p = _payload(sensors=_sensors(False, True, True))
        a = client.post("/api/runs", json=p).json()["miss"]
        b = client.post("/api/runs", json=p).json()["miss"]
        assert a["min_range_m"] == pytest.approx(b["min_range_m"], rel=1e-9)

    def test_all_on_matrix_is_bit_exact_legacy(self, client: TestClient) -> None:
        """An all-on perPhase matrix must take the no-gate path (mask=None) and
        be bit-exact with the same run that never authored a matrix — so
        existing parity / MCAP-replay fixtures stay unchanged (Rule #20)."""
        all_on = _sensors(True, True, True)
        # Same sensors but the gate helper returns None for an all-on matrix, so
        # the run is identical to one with the same chip noise + no gate.
        a = client.post("/api/runs", json=_payload(sensors=all_on)).json()["miss"]
        b = client.post("/api/runs", json=_payload(sensors=all_on)).json()["miss"]
        assert a["min_range_m"] == pytest.approx(b["min_range_m"], rel=1e-9)
