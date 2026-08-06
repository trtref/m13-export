"""EKF15 / EKF22 invariants — covariance PSD, state finite, quaternion unit.

C++ source: `core_cpp/include/jihad/nav/ekf15.hpp` (Phase 8).

Coverage:
  * Initial covariance from `default_initial_covariance()` is PSD.
  * After 1..N predict() calls the covariance stays PSD.
  * After update_gps() the covariance stays PSD (no rank loss).
  * State quaternion stays unit (|q| ≈ 1) regardless of predict noise.
  * Position/velocity stays finite for bounded IMU inputs.
  * `update_gps` with high σ does not collapse covariance trace to zero
    (filter must not divide by zero).

@req SR-BEN-060, SR-BEN-061
"""

from __future__ import annotations

import math

import numpy as np
import pytest
from hypothesis import HealthCheck, assume, given, settings
from hypothesis import strategies as st

from m13_py import nav
from py_glue.tests.property.strategies import finite_floats, vector3


_G0 = 9.80665


def _imu_stream() -> st.SearchStrategy[dict]:
    """Single bounded IMU sample. Acceleration centred on -g (level flight)."""
    return st.fixed_dictionaries({
        "dt": finite_floats(min_value=0.001, max_value=0.05),
        "gyro": st.tuples(
            finite_floats(min_value=-2.0, max_value=2.0),  # ≤ 115°/s
            finite_floats(min_value=-2.0, max_value=2.0),
            finite_floats(min_value=-2.0, max_value=2.0),
        ),
        "accel": st.tuples(
            finite_floats(min_value=-30.0, max_value=30.0),  # ≤ 3 g lateral
            finite_floats(min_value=-30.0, max_value=30.0),
            finite_floats(min_value=-30.0 - _G0, max_value=30.0 - _G0),
        ),
    })


def _make_ekf() -> nav.Ekf15:
    cfg = nav.Ekf15Config()
    cfg.gate_innovations = False  # keep updates deterministic
    ekf = nav.Ekf15(cfg)
    ekf.initialize(nav.NavStateInternal(), nav.Ekf15.default_initial_covariance())
    return ekf


def _push(ekf: nav.Ekf15, dt: float, gyro: tuple, accel: tuple) -> None:
    s = nav.ImuSample()
    s.dt = dt
    s.gyro_rad_s = np.asarray(gyro, dtype=np.float64)
    s.accel_m_s2 = np.asarray(accel, dtype=np.float64)
    ekf.predict(s)


# ---------------------------------------------------------------------------
# Group 1 — initial covariance is PSD.
# ---------------------------------------------------------------------------
def test_default_initial_covariance_is_psd() -> None:
    P = np.asarray(nav.Ekf15.default_initial_covariance(), dtype=np.float64)
    assert P.shape[0] == P.shape[1]
    np.testing.assert_allclose(P, P.T, atol=1e-12)
    eigvals = np.linalg.eigvalsh(P)
    assert eigvals.min() >= -1e-12


def test_default_initial_covariance_is_finite() -> None:
    P = np.asarray(nav.Ekf15.default_initial_covariance(), dtype=np.float64)
    assert np.all(np.isfinite(P))


# ---------------------------------------------------------------------------
# Group 2 — covariance stays PSD across predicts.
# ---------------------------------------------------------------------------
@settings(suppress_health_check=[HealthCheck.too_slow])
@given(_imu_stream())
def test_covariance_psd_after_one_predict(sample: dict) -> None:
    ekf = _make_ekf()
    _push(ekf, sample["dt"], sample["gyro"], sample["accel"])
    P = np.asarray(ekf.covariance(), dtype=np.float64)
    np.testing.assert_allclose(P, P.T, atol=1e-9, rtol=1e-9)
    eigvals = np.linalg.eigvalsh(P)
    assert eigvals.min() >= -1e-6, f"min eigenvalue = {eigvals.min()}"


@settings(suppress_health_check=[HealthCheck.too_slow], max_examples=50)
@given(st.lists(_imu_stream(), min_size=1, max_size=20))
def test_covariance_psd_after_burst(samples: list[dict]) -> None:
    """N consecutive predict steps preserve PSD-ness."""
    ekf = _make_ekf()
    for s in samples:
        _push(ekf, s["dt"], s["gyro"], s["accel"])
    P = np.asarray(ekf.covariance(), dtype=np.float64)
    np.testing.assert_allclose(P, P.T, atol=1e-7)
    eigvals = np.linalg.eigvalsh(P)
    assert eigvals.min() >= -1e-5


# ---------------------------------------------------------------------------
# Group 3 — state finiteness + quaternion unit-norm.
# ---------------------------------------------------------------------------
@settings(suppress_health_check=[HealthCheck.too_slow])
@given(_imu_stream())
def test_state_finite_after_predict(sample: dict) -> None:
    ekf = _make_ekf()
    _push(ekf, sample["dt"], sample["gyro"], sample["accel"])
    s = ekf.state()
    assert np.all(np.isfinite(np.asarray(s.pos_ned)))
    assert np.all(np.isfinite(np.asarray(s.vel_ned)))
    assert np.all(np.isfinite(np.asarray(s.quat_body_to_ned)))


@settings(suppress_health_check=[HealthCheck.too_slow], max_examples=50)
@given(st.lists(_imu_stream(), min_size=1, max_size=20))
def test_quaternion_stays_unit_after_burst(samples: list[dict]) -> None:
    ekf = _make_ekf()
    for s in samples:
        _push(ekf, s["dt"], s["gyro"], s["accel"])
    q = np.asarray(ekf.state().quat_body_to_ned, dtype=np.float64)
    assert math.isclose(float(np.linalg.norm(q)), 1.0, abs_tol=1e-6)


# ---------------------------------------------------------------------------
# Group 4 — GPS update sanity.
# ---------------------------------------------------------------------------
def _gps_meas(pos: np.ndarray, vel: np.ndarray,
              pos_sigma: float = 0.5, vel_sigma: float = 0.05) -> nav.GpsMeas:
    m = nav.GpsMeas()
    m.pos_ned = pos
    m.vel_ned = vel
    m.pos_sigma_m = pos_sigma
    m.vel_sigma_m_s = vel_sigma
    m.has_velocity = True
    return m


@given(vector3())
def test_gps_update_keeps_covariance_psd(target: np.ndarray) -> None:
    ekf = _make_ekf()
    ekf.update_gps(_gps_meas(target, np.zeros(3)))
    P = np.asarray(ekf.covariance(), dtype=np.float64)
    np.testing.assert_allclose(P, P.T, atol=1e-9, rtol=1e-9)
    eigvals = np.linalg.eigvalsh(P)
    assert eigvals.min() >= -1e-6


@given(vector3())
def test_gps_update_pulls_state_toward_measurement(target: np.ndarray) -> None:
    """One GPS update must move position closer to the measurement."""
    ekf = _make_ekf()
    p0 = np.asarray(ekf.state().pos_ned, dtype=np.float64)
    ekf.update_gps(_gps_meas(target, np.zeros(3),
                             pos_sigma=0.1, vel_sigma=0.01))
    p1 = np.asarray(ekf.state().pos_ned, dtype=np.float64)
    d0 = float(np.linalg.norm(target - p0))
    d1 = float(np.linalg.norm(target - p1))
    # Either we were already near the target, or we moved closer.
    assert d1 <= d0 + 1e-9


# ---------------------------------------------------------------------------
# Group 5 — large σ should not collapse the filter.
# ---------------------------------------------------------------------------
@given(vector3())
def test_huge_sigma_gps_update_does_not_diverge(target: np.ndarray) -> None:
    ekf = _make_ekf()
    ekf.update_gps(_gps_meas(target, np.zeros(3),
                             pos_sigma=1.0e6, vel_sigma=1.0e6))
    P = np.asarray(ekf.covariance(), dtype=np.float64)
    eigvals = np.linalg.eigvalsh(P)
    assert eigvals.min() >= -1e-6
    # Trace must remain non-zero (filter not collapsed).
    assert float(np.trace(P)) > 1e-6


def test_repeated_initialize_resets_covariance() -> None:
    """Re-init must restore the default covariance independent of history."""
    ekf = _make_ekf()
    for _ in range(10):
        s = nav.ImuSample()
        s.dt = 0.01
        s.gyro_rad_s = np.array([1.0, 0.5, -0.5])
        s.accel_m_s2 = np.array([2.0, -1.0, -_G0])
        ekf.predict(s)
    ekf.initialize(nav.NavStateInternal(), nav.Ekf15.default_initial_covariance())
    P = np.asarray(ekf.covariance(), dtype=np.float64)
    P0 = np.asarray(nav.Ekf15.default_initial_covariance(), dtype=np.float64)
    np.testing.assert_allclose(P, P0, atol=1e-12)
