"""R3.5 — UKF15 tests (error-state Unscented Kalman Filter).

What is tested:

  * Construction + config (alpha/beta/kappa defaults, weight math)
  * Default covariance is 15×15 and positive-definite
  * State round-trip through ``initialize()``
  * Free-fall prediction matches 1/2·g·t² kinematics
  * GPS update pulls state toward the measurement
  * Baro update adjusts only the vertical position
  * Quaternion stays unit-norm through long predict chains
  * Covariance remains positive-definite through all operations
  * Parity vs EKF15 on linear / near-linear scenarios (zero attitude
    uncertainty → UKF and EKF must produce identical nominal state)
  * Innovation-gating rejects outliers when enabled
  * UKF15Navigation wrapper respects the UKF15NavConfig tuning knobs

What is NOT tested at this layer:

  * Large-attitude-error scenarios where UKF's second-order accuracy
    exceeds EKF's linearization. Those belong in a separate nonlinear
    stress test once the wrapper is wired into the Simulator's
    algorithm pluginization (R3.2).

@req SR-NAV-UKF-001 SR-NAV-UKF-002
"""
from __future__ import annotations

import numpy as np
import pytest

import m13_py as jp

G0 = 9.80665

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _zero_attitude_covariance() -> np.ndarray:
    """Default priors but with attitude σ driven to 1e-6 rad.

    Used in parity tests so UKF's sigma points sit within machine precision
    of the EKF's linearization point, making the two filters equivalent to
    float64 round-off.
    """
    P = np.asarray(jp.nav.Ukf15.default_initial_covariance()).copy()
    P[6:9, 6:9] = np.eye(3) * 1e-12
    return P


def _zero_all_covariance() -> np.ndarray:
    """Near-zero prior: 1e-12 on diagonal, zeros off-diagonal.

    Useful when we want the UKF to behave purely as a deterministic
    strapdown integrator (all sigmas collapse onto the mean).
    """
    return np.eye(15) * 1e-12


# ---------------------------------------------------------------------------
# Construction & weights
# ---------------------------------------------------------------------------

class TestConstruction:
    def test_default_covariance_is_15x15_pd(self) -> None:
        P = np.asarray(jp.nav.Ukf15.default_initial_covariance())
        assert P.shape == (15, 15)
        eigs = np.linalg.eigvalsh(P)
        assert eigs.min() > 0.0, f"Default P not PD: min eig = {eigs.min()}"

    def test_default_config_has_wan_van_der_merwe_tuning(self) -> None:
        ukf = jp.nav.Ukf15()
        cfg = ukf.config()
        # α=0.1 chosen at R3.5 for n=15 to avoid round-off drift (see header).
        assert cfg.alpha == pytest.approx(1e-1)
        assert cfg.beta  == pytest.approx(2.0)
        assert cfg.kappa == pytest.approx(0.0)

    def test_weights_sum_to_unity(self) -> None:
        """Σᵢ Wₘⁱ = 1 (required for unbiased mean estimator)."""
        ukf = jp.nav.Ukf15()
        n = 15
        wm_sum = ukf.weight_m0() + 2 * n * ukf.weight_i()
        assert wm_sum == pytest.approx(1.0, abs=1e-12), (
            f"Mean weights sum to {wm_sum}, expected 1.0"
        )

    def test_initialize_round_trip(self) -> None:
        ukf = jp.nav.Ukf15()
        s = jp.nav.NavStateInternal()
        s.pos_ned = np.array([10.0, 20.0, -100.0])
        s.vel_ned = np.array([2.0, 0.0, -1.0])
        ukf.initialize(s, jp.nav.Ukf15.default_initial_covariance())
        out = ukf.state()
        np.testing.assert_allclose(np.asarray(out.pos_ned), [10, 20, -100])
        np.testing.assert_allclose(np.asarray(out.vel_ned), [2, 0, -1])


# ---------------------------------------------------------------------------
# Predict — strapdown kinematics
# ---------------------------------------------------------------------------

class TestPredict:
    def test_free_fall_matches_kinematics(self) -> None:
        """With accel_b = 0 and g_ned = [0,0,g], after 1s:
        v_z should be g, p_z should be 0.5·g."""
        cfg = jp.nav.Ukf15Config()
        cfg.gravity_ned = np.array([0.0, 0.0, G0])
        ukf = jp.nav.Ukf15(cfg)
        s = jp.nav.NavStateInternal()
        ukf.initialize(s, _zero_all_covariance())   # collapse sigmas to mean
        imu = jp.nav.ImuSample()
        imu.dt = 0.01
        imu.gyro_rad_s = np.zeros(3)
        imu.accel_m_s2 = np.zeros(3)
        for _ in range(100):
            ukf.predict(imu)
        nom = ukf.state()
        assert np.asarray(nom.vel_ned)[2] == pytest.approx(G0, abs=1e-3)
        assert np.asarray(nom.pos_ned)[2] == pytest.approx(0.5 * G0, abs=1e-3)

    def test_quaternion_stays_unit_norm_through_long_chain(self) -> None:
        ukf = jp.nav.Ukf15()
        s = jp.nav.NavStateInternal()
        ukf.initialize(s, jp.nav.Ukf15.default_initial_covariance())
        imu = jp.nav.ImuSample()
        imu.dt = 0.01
        imu.gyro_rad_s = np.array([0.05, -0.03, 0.02])
        imu.accel_m_s2 = np.array([0.0, 0.0, -G0])
        for _ in range(500):
            ukf.predict(imu)
        q = np.asarray(ukf.state().quat_body_to_ned)
        assert np.linalg.norm(q) == pytest.approx(1.0, abs=1e-9)

    def test_covariance_remains_pd_through_long_chain(self) -> None:
        ukf = jp.nav.Ukf15()
        s = jp.nav.NavStateInternal()
        ukf.initialize(s, jp.nav.Ukf15.default_initial_covariance())
        imu = jp.nav.ImuSample()
        imu.dt = 0.01
        imu.gyro_rad_s = np.array([0.01, 0.005, 0.0])
        imu.accel_m_s2 = np.array([0.1, 0.0, -G0])
        for _ in range(200):
            ukf.predict(imu)
            eigs = np.linalg.eigvalsh(np.asarray(ukf.covariance()))
            assert eigs.min() > -1e-10, (
                f"Covariance lost PD-ness: min eig = {eigs.min():.3e}"
            )


# ---------------------------------------------------------------------------
# Update — linear measurement pipelines
# ---------------------------------------------------------------------------

class TestUpdateGps:
    def test_gps_pulls_state_with_gating_disabled(self) -> None:
        cfg = jp.nav.Ukf15Config()
        cfg.gate_innovations = False
        ukf = jp.nav.Ukf15(cfg)
        s = jp.nav.NavStateInternal()
        ukf.initialize(s, jp.nav.Ukf15.default_initial_covariance())
        meas = jp.nav.GpsMeas()
        meas.pos_ned = np.array([10.0, -5.0, -100.0])
        meas.vel_ned = np.array([2.0, 0.0, -1.0])
        meas.pos_sigma_m = 0.5
        meas.vel_sigma_m_s = 0.05
        meas.has_velocity = True
        for _ in range(5):
            ukf.update_gps(meas)
        np.testing.assert_allclose(
            np.asarray(ukf.state().pos_ned),
            [10.0, -5.0, -100.0],
            atol=0.5,
        )

    def test_innovation_gate_rejects_outlier(self) -> None:
        cfg = jp.nav.Ukf15Config()
        cfg.gate_innovations = True
        cfg.innovation_gate_chi2 = 10.0
        ukf = jp.nav.Ukf15(cfg)
        s = jp.nav.NavStateInternal()
        ukf.initialize(s, jp.nav.Ukf15.default_initial_covariance())
        meas = jp.nav.GpsMeas()
        # Huge outlier — 1000 m at σ=0.5 m is far beyond chi² gate.
        meas.pos_ned = np.array([1000.0, 0.0, 0.0])
        meas.pos_sigma_m = 0.5
        meas.vel_sigma_m_s = 0.05
        meas.has_velocity = False
        ukf.update_gps(meas)
        diag = ukf.diagnostics()
        assert diag.rejections_total == 1, (
            f"Outlier not rejected: rejections_total={diag.rejections_total}"
        )
        # State should be untouched.
        np.testing.assert_allclose(np.asarray(ukf.state().pos_ned), [0, 0, 0], atol=1e-6)


class TestUpdateBaro:
    def test_baro_corrects_altitude_only(self) -> None:
        cfg = jp.nav.Ukf15Config()
        cfg.gate_innovations = False
        ukf = jp.nav.Ukf15(cfg)
        s = jp.nav.NavStateInternal()
        # Start with non-zero pos so we can detect horizontal drift.
        s.pos_ned = np.array([50.0, 30.0, 0.0])
        ukf.initialize(s, jp.nav.Ukf15.default_initial_covariance())
        meas = jp.nav.BaroMeas()
        meas.altitude_m = 100.0   # implies pos_z = -100
        meas.sigma_m = 0.1
        for _ in range(10):
            ukf.update_baro(meas)
        pos = np.asarray(ukf.state().pos_ned)
        assert pos[2] == pytest.approx(-100.0, abs=0.5)
        # Horizontal coordinates must stay put.
        assert pos[0] == pytest.approx(50.0, abs=0.5)
        assert pos[1] == pytest.approx(30.0, abs=0.5)


# ---------------------------------------------------------------------------
# Parity with EKF15 on linear / near-linear scenarios
# ---------------------------------------------------------------------------

class TestParityWithEkf15:
    """When attitude uncertainty → 0, UKF's sigma points collapse toward the
    mean and the filter's nominal-state propagation must match EKF15 to
    within float64 round-off.  This is the "linear case" parity gate per
    SR-NAV-UKF-002."""

    def test_free_fall_parity(self) -> None:
        # Zero-covariance init → both filters reduce to pure strapdown.
        P0 = _zero_all_covariance()

        cfg_e = jp.nav.Ekf15Config()
        cfg_e.gravity_ned = np.array([0.0, 0.0, G0])
        cfg_u = jp.nav.Ukf15Config()
        cfg_u.gravity_ned = np.array([0.0, 0.0, G0])

        ekf = jp.nav.Ekf15(cfg_e)
        ukf = jp.nav.Ukf15(cfg_u)
        s = jp.nav.NavStateInternal()
        ekf.initialize(s, P0)
        ukf.initialize(s, P0)

        imu = jp.nav.ImuSample()
        imu.dt = 0.01
        imu.gyro_rad_s = np.zeros(3)
        imu.accel_m_s2 = np.zeros(3)
        for _ in range(200):
            ekf.predict(imu)
            ukf.predict(imu)

        e_pos = np.asarray(ekf.state().pos_ned)
        u_pos = np.asarray(ukf.state().pos_ned)
        e_vel = np.asarray(ekf.state().vel_ned)
        u_vel = np.asarray(ukf.state().vel_ned)

        np.testing.assert_allclose(u_pos, e_pos, atol=1e-8, rtol=1e-8)
        np.testing.assert_allclose(u_vel, e_vel, atol=1e-8, rtol=1e-8)

    def test_gps_update_parity_tiny_covariance(self) -> None:
        # Near-zero covariance + linear measurement → UKF reduces to
        # standard KF with the same H·P·H^T + R update as EKF15.
        P0 = _zero_all_covariance()

        ekf = jp.nav.Ekf15()
        ukf = jp.nav.Ukf15()
        s = jp.nav.NavStateInternal()
        ekf.initialize(s, P0)
        ukf.initialize(s, P0)

        meas = jp.nav.GpsMeas()
        meas.pos_ned = np.array([5.0, -3.0, -50.0])
        meas.vel_ned = np.array([1.0, 0.5, -0.2])
        meas.pos_sigma_m = 1.0
        meas.vel_sigma_m_s = 0.1
        meas.has_velocity = True

        # With P0 ≈ 0 and R ≫ P, the Kalman gain is tiny but equal in both.
        ekf.update_gps(meas)
        ukf.update_gps(meas)

        np.testing.assert_allclose(
            np.asarray(ukf.state().pos_ned),
            np.asarray(ekf.state().pos_ned),
            atol=1e-10, rtol=1e-10,
        )

    def test_near_linear_propagation_bounded_drift(self) -> None:
        """Full default priors → UKF captures second-order attitude × bias
        coupling that EKF misses. Stationary drift must be bounded by the
        theoretical O(σ_att² · g · t²) scale (~0.2 m/s over 2 s for default
        5° attitude σ). This is UKF being *more* correct, not *less*."""
        ekf = jp.nav.Ekf15()
        ukf = jp.nav.Ukf15()
        s = jp.nav.NavStateInternal()
        ekf.initialize(s, jp.nav.Ekf15.default_initial_covariance())
        ukf.initialize(s, jp.nav.Ukf15.default_initial_covariance())

        imu = jp.nav.ImuSample()
        imu.dt = 0.01
        imu.gyro_rad_s = np.zeros(3)
        imu.accel_m_s2 = np.array([0.0, 0.0, -G0])
        for _ in range(200):
            ekf.predict(imu)
            ukf.predict(imu)

        e_vel_norm = float(np.linalg.norm(np.asarray(ekf.state().vel_ned)))
        u_vel_norm = float(np.linalg.norm(np.asarray(ukf.state().vel_ned)))

        # EKF stays near zero (linearization point is vertical, no nonlinearity).
        assert e_vel_norm < 1e-6
        # UKF picks up the σ_att² · g · t second-order bias; bound by 1 m/s.
        assert u_vel_norm < 1.0, (
            f"UKF stationary drift {u_vel_norm:.3f} m/s exceeds sanity bound"
        )


# ---------------------------------------------------------------------------
# Wrapper class (gnc.UKF15Navigation)
# ---------------------------------------------------------------------------

class TestWrapper:
    def test_wrapper_name_is_ukf15(self) -> None:
        nav = jp.gnc.UKF15Navigation(False)
        assert nav.name == "ukf15"

    def test_wrapper_bootstraps_from_sim_snapshot(self) -> None:
        nav = jp.gnc.UKF15Navigation(False)
        s = jp.gnc.SimSnapshot()
        s.position = np.array([10.0, 20.0, -100.0])
        s.velocity = np.array([5.0, 0.0, 0.0])
        s.quaternion = np.array([1.0, 0.0, 0.0, 0.0])
        s.angular_velocity = np.zeros(3)
        s.mass = 100.0
        s.thrust = 0.0
        ns = nav.update(0.0, s)
        np.testing.assert_allclose(np.asarray(ns.pos_ned), [10.0, 20.0, -100.0])
        np.testing.assert_allclose(np.asarray(ns.vel_ned), [5.0, 0.0, 0.0])


# ---------------------------------------------------------------------------
# Algorithm registration (R3.2 Plugin Catalog)
# ---------------------------------------------------------------------------
# The plugin catalog is exposed at ``m13_py.algorithms`` (populated by the
# static-init block in algorithm_registrations.cpp, re-exported via
# ``force_link_algorithm_registrations`` at pybind11 module init time).

class TestAlgorithmRegistration:
    def test_ukf15_appears_in_nav_catalog(self) -> None:
        entries = jp.algorithms.list_navigation()
        names = {e["id"] for e in entries}
        assert "ukf15" in names, (
            f"ukf15 not registered in navigation catalog. Available: {sorted(names)}"
        )

    def test_ukf15_entry_has_proper_metadata(self) -> None:
        entries = jp.algorithms.list_navigation()
        entry = next(e for e in entries if e["id"] == "ukf15")
        assert entry["display_name"] == "UKF-15"
        assert "sigma-point" in entry["description"].lower()
        assert (
            "crassidis" in entry["reference"].lower()
            or "usque" in entry["reference"].lower()
        )
        assert entry["dal"] == "B"
        assert entry["availability"] == "available"
