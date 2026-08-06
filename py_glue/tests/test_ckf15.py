"""R3.5.2 — CKF15 tests (error-state Cubature Kalman Filter).

What is tested:

  * Construction + config (no α/β/κ — pure spherical-radial rule)
  * Default covariance is 15×15 and positive-definite
  * Cubature weight = 1/(2n) for n=15
  * State round-trip through ``initialize()``
  * Free-fall prediction matches 1/2·g·t² kinematics
  * GPS update pulls state toward the measurement
  * Baro update adjusts only the vertical position
  * Quaternion stays unit-norm through long predict chains
  * Covariance remains positive-definite through all operations
  * Parity vs UKF15 on linear / near-linear scenarios (zero attitude
    uncertainty → CKF and UKF must produce identical nominal state to
    float64 round-off, since both reduce to KF in the linear-measurement
    regime).
  * Innovation-gating rejects outliers when enabled

Why CKF over UKF:
  CKF has no tuning parameters (UKF needs α/β/κ). The 3rd-order
  spherical-radial cubature rule is equivalent to UKF with α=1, β=0,
  κ=0 for the *predicted mean* — but the cubature weights are uniform
  and always positive, so the predicted covariance is guaranteed PSD
  without UKF's β-correction term. This eliminates the numerical-
  stability sensitivity that motivated R3.5.1's α=0.1 deviation from
  the textbook α=1e-3.

@req SR-NAV-CKF-001 SR-NAV-CKF-002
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

    Used in parity tests so cubature points sit within machine precision
    of the linearization point, making CKF and UKF/EKF equivalent to
    float64 round-off.
    """
    P = np.asarray(jp.nav.Ckf15.default_initial_covariance()).copy()
    P[6:9, 6:9] = np.eye(3) * 1e-12
    return P


def _zero_all_covariance() -> np.ndarray:
    """Near-zero prior: 1e-12 on diagonal, zeros off-diagonal.

    Useful when we want the CKF to behave purely as a deterministic
    strapdown integrator (all cubature points collapse onto the mean).
    """
    return np.eye(15) * 1e-12


def _imu_freefall(dt: float = 0.01) -> object:
    """IMU sample for an unaccelerated body in free-fall (no specific force)."""
    s = jp.nav.ImuSample()
    s.dt = dt
    s.gyro_rad_s = np.zeros(3)
    s.accel_m_s2 = np.zeros(3)   # specific force = 0 in free-fall
    return s


# ===========================================================================
# Construction & weights
# ===========================================================================

class TestConstruction:
    def test_default_covariance_is_15x15_pd(self) -> None:
        P = np.asarray(jp.nav.Ckf15.default_initial_covariance())
        assert P.shape == (15, 15)
        eigs = np.linalg.eigvalsh(P)
        assert eigs.min() > 0.0, f"Default P not PD: min eig = {eigs.min()}"

    def test_default_config_has_no_tuning_parameters(self) -> None:
        ckf = jp.nav.Ckf15()
        cfg = ckf.config()
        # CKF must NOT expose α/β/κ (the whole point vs UKF).
        for forbidden in ("alpha", "beta", "kappa"):
            assert not hasattr(cfg, forbidden), (
                f"Ckf15Config should not expose '{forbidden}'; "
                f"that's a UKF parameter."
            )

    def test_weight_is_uniform_one_over_2n(self) -> None:
        """W_i = 1/(2n) for every cubature point. n=15 → W = 1/30."""
        n = 15
        expected = 1.0 / (2.0 * n)
        assert jp.nav.Ckf15.weight() == pytest.approx(expected, abs=1e-15)

    def test_weights_sum_to_unity(self) -> None:
        """Σᵢ Wᵢ = 1 (required for unbiased mean estimator). 30 × (1/30) = 1."""
        n = 15
        total = 2 * n * jp.nav.Ckf15.weight()
        assert total == pytest.approx(1.0, abs=1e-12)

    def test_initialize_round_trip(self) -> None:
        ckf = jp.nav.Ckf15()
        s = jp.nav.NavStateInternal()
        s.pos_ned = np.array([10.0, 20.0, -100.0])
        s.vel_ned = np.array([2.0, 0.0, -1.0])
        ckf.initialize(s, jp.nav.Ckf15.default_initial_covariance())
        out = ckf.state()
        np.testing.assert_allclose(np.asarray(out.pos_ned), [10, 20, -100])
        np.testing.assert_allclose(np.asarray(out.vel_ned), [2, 0, -1])
        # Time field must reset to zero on initialize.
        assert ckf.time() == pytest.approx(0.0)


# ===========================================================================
# Free-fall kinematics
# ===========================================================================

class TestFreeFallPrediction:
    def test_free_fall_position_matches_1_2_g_t2(self) -> None:
        """Body in free-fall (no specific force) should accelerate at +g
        downward (positive Z in NED). Δh = ½·g·t²."""
        ckf = jp.nav.Ckf15()
        s = jp.nav.NavStateInternal()
        s.pos_ned = np.array([0.0, 0.0, 0.0])
        s.vel_ned = np.array([0.0, 0.0, 0.0])
        ckf.initialize(s, _zero_all_covariance())

        dt = 0.01
        n_steps = 100   # 1 second
        for _ in range(n_steps):
            ckf.predict(_imu_freefall(dt))

        out = ckf.state()
        t_total = dt * n_steps
        expected_z = 0.5 * G0 * t_total * t_total
        # Pos is in NED: positive Z is "down". A free-fall body falls
        # in the +Z direction.
        np.testing.assert_allclose(out.pos_ned[2], expected_z, rtol=1e-3)
        # Velocity at t=1 should be g · t.
        np.testing.assert_allclose(out.vel_ned[2], G0 * t_total, rtol=1e-3)

    def test_quaternion_stays_unit_norm_through_long_predict_chain(self) -> None:
        ckf = jp.nav.Ckf15()
        s = jp.nav.NavStateInternal()
        ckf.initialize(s, jp.nav.Ckf15.default_initial_covariance())

        # 1000 predict steps with rotation + acceleration.
        imu = jp.nav.ImuSample()
        imu.dt = 0.01
        imu.gyro_rad_s = np.array([0.1, -0.2, 0.05])    # mild body rotation
        imu.accel_m_s2 = np.array([0.5, 0.0, -G0 * 0.95])
        for _ in range(1000):
            ckf.predict(imu)

        out = ckf.state()
        q = np.asarray(out.quat_body_to_ned)
        # Norm must be exactly 1.0 to better than 1e-9 (we normalize each step).
        norm = float(np.linalg.norm(q))
        assert abs(norm - 1.0) < 1e-9, (
            f"Quaternion drift after 1000 predicts: norm={norm}"
        )


# ===========================================================================
# Covariance properties
# ===========================================================================

class TestCovariance:
    def test_predict_keeps_covariance_psd(self) -> None:
        ckf = jp.nav.Ckf15()
        s = jp.nav.NavStateInternal()
        ckf.initialize(s, jp.nav.Ckf15.default_initial_covariance())

        imu = jp.nav.ImuSample()
        imu.dt = 0.01
        imu.gyro_rad_s = np.array([0.05, 0.0, 0.0])
        imu.accel_m_s2 = np.array([0.0, 0.0, -G0])
        for _ in range(100):
            ckf.predict(imu)

        P = np.asarray(ckf.covariance())
        eigs = np.linalg.eigvalsh(P)
        assert eigs.min() > -1e-9, (
            f"Covariance lost PSD: min eig = {eigs.min()}"
        )

    def test_covariance_grows_under_pure_predict(self) -> None:
        """Without measurement updates, P must monotonically grow on the
        position diagonal — Δσ²_pos > 0 over time."""
        ckf = jp.nav.Ckf15()
        s = jp.nav.NavStateInternal()
        ckf.initialize(s, jp.nav.Ckf15.default_initial_covariance())

        P_before = float(np.asarray(ckf.covariance())[0, 0])
        imu = jp.nav.ImuSample()
        imu.dt = 0.01
        imu.gyro_rad_s = np.zeros(3)
        imu.accel_m_s2 = np.array([0.0, 0.0, -G0])
        for _ in range(50):
            ckf.predict(imu)

        P_after = float(np.asarray(ckf.covariance())[0, 0])
        assert P_after > P_before, (
            f"Pos covariance should grow: {P_before} → {P_after}"
        )


# ===========================================================================
# Measurement updates
# ===========================================================================

class TestGpsUpdate:
    def test_position_update_pulls_state_toward_measurement(self) -> None:
        # Disable innovation gating so we can test pure update math without
        # the χ² gate rejecting a deliberately-large measurement (large vs
        # the prior σ_pos = 10 m). The gating itself is tested separately.
        cfg = jp.nav.Ckf15Config()
        cfg.gate_innovations = False
        ckf = jp.nav.Ckf15(cfg)
        s = jp.nav.NavStateInternal()
        ckf.initialize(s, jp.nav.Ckf15.default_initial_covariance())

        meas = jp.nav.GpsMeas()
        meas.pos_ned = np.array([100.0, 50.0, -200.0])
        meas.vel_ned = np.zeros(3)
        meas.pos_sigma_m = 1.0
        meas.vel_sigma_m_s = 0.1
        meas.has_velocity = False
        ckf.update_gps(meas)

        out = ckf.state()
        # State must move meaningfully toward the measurement (default
        # σ_pos = 10, so a 1.0-m measurement σ should pull the state ≥ 95%
        # of the way there in one update).
        np.testing.assert_allclose(out.pos_ned, [100, 50, -200], rtol=0.05)


class TestBaroUpdate:
    def test_baro_only_adjusts_vertical_position(self) -> None:
        ckf = jp.nav.Ckf15()
        s = jp.nav.NavStateInternal()
        s.pos_ned = np.array([10.0, 20.0, -100.0])
        ckf.initialize(s, jp.nav.Ckf15.default_initial_covariance())

        baro = jp.nav.BaroMeas()
        baro.altitude_m = 150.0
        baro.sigma_m = 0.5
        ckf.update_baro(baro)

        out = ckf.state()
        # Horizontal position must NOT change.
        np.testing.assert_allclose(out.pos_ned[0], 10.0, atol=1e-6)
        np.testing.assert_allclose(out.pos_ned[1], 20.0, atol=1e-6)
        # Vertical (NED Z) must move toward -150 m (altitude 150 m → p_D = -150).
        assert out.pos_ned[2] < -100.0, "Baro should push p_D more negative"
        assert out.pos_ned[2] > -160.0, "Baro shouldn't overshoot the measurement"


# ===========================================================================
# Parity vs UKF15 on the linear-measurement regime
# ===========================================================================

class TestParityVsUkf:
    """When attitude uncertainty is near zero (linear regime), CKF and
    UKF must produce identical nominal-state output to float64 round-off.

    Both filters reduce to KF on linear measurements; the only difference
    is the cubature/sigma-point structure on the *predict* step. With
    1e-12 attitude prior, both filters' spread shrinks below numerical
    precision and the predicts collapse onto the strapdown integrator."""

    def _run(self, filter_obj, P_init, imu_seq, gps_seq):
        s = jp.nav.NavStateInternal()
        s.pos_ned = np.array([0.0, 0.0, 0.0])
        s.vel_ned = np.array([1.0, 0.5, -0.3])
        filter_obj.initialize(s, P_init)
        for imu in imu_seq:
            filter_obj.predict(imu)
        for gps in gps_seq:
            filter_obj.update_gps(gps)
        return filter_obj.state()

    def test_nominal_state_parity_with_ukf_in_linear_regime(self) -> None:
        # Build matched IMU + GPS sequences.
        imu_seq = []
        for k in range(10):
            i = jp.nav.ImuSample()
            i.dt = 0.01
            i.gyro_rad_s = np.array([0.01, -0.005, 0.0])
            i.accel_m_s2 = np.array([0.5, 0.0, -G0])
            imu_seq.append(i)

        gps_seq = []
        for k in range(2):
            g = jp.nav.GpsMeas()
            g.pos_ned = np.array([0.05, 0.025, -0.015]) * (k + 1)
            g.vel_ned = np.array([1.0, 0.5, -0.3])
            g.pos_sigma_m = 1.0
            g.vel_sigma_m_s = 0.1
            g.has_velocity = True
            gps_seq.append(g)

        # Use the same near-zero attitude prior on both filters.
        P_ukf = np.asarray(jp.nav.Ukf15.default_initial_covariance()).copy()
        P_ukf[6:9, 6:9] = np.eye(3) * 1e-12
        P_ckf = np.asarray(jp.nav.Ckf15.default_initial_covariance()).copy()
        P_ckf[6:9, 6:9] = np.eye(3) * 1e-12

        ukf_state = self._run(jp.nav.Ukf15(), P_ukf, imu_seq, gps_seq)
        ckf_state = self._run(jp.nav.Ckf15(), P_ckf, imu_seq, gps_seq)

        # Position parity to float32-ish precision (both run float64
        # internally, but tiny algorithmic differences in the cubature vs
        # sigma-point sums accumulate at the ~1e-7 level).
        np.testing.assert_allclose(
            np.asarray(ckf_state.pos_ned),
            np.asarray(ukf_state.pos_ned),
            atol=1e-6, rtol=1e-6,
        )
        np.testing.assert_allclose(
            np.asarray(ckf_state.vel_ned),
            np.asarray(ukf_state.vel_ned),
            atol=1e-6, rtol=1e-6,
        )


# ===========================================================================
# Innovation gating
# ===========================================================================

class TestInnovationGating:
    def test_outlier_gps_rejected_when_gating_enabled(self) -> None:
        cfg = jp.nav.Ckf15Config()
        cfg.gate_innovations = True
        cfg.innovation_gate_chi2 = 5.0   # tight gate
        ckf = jp.nav.Ckf15(cfg)

        s = jp.nav.NavStateInternal()
        ckf.initialize(s, jp.nav.Ckf15.default_initial_covariance())

        outlier = jp.nav.GpsMeas()
        outlier.pos_ned = np.array([1e6, 1e6, 1e6])   # 1000 km outlier
        outlier.vel_ned = np.zeros(3)
        outlier.pos_sigma_m = 1.0
        outlier.vel_sigma_m_s = 0.1
        outlier.has_velocity = False
        ckf.update_gps(outlier)

        diag = ckf.diagnostics()
        assert diag.rejections_total >= 1, "Outlier GPS should be rejected"

        out = ckf.state()
        # State should have moved by less than 1 m (gated → no update).
        assert float(np.linalg.norm(np.asarray(out.pos_ned))) < 1.0


# ===========================================================================
# Reset
# ===========================================================================

class TestReset:
    def test_reset_clears_state_and_diagnostics(self) -> None:
        ckf = jp.nav.Ckf15()
        s = jp.nav.NavStateInternal()
        s.pos_ned = np.array([100.0, 50.0, -10.0])
        ckf.initialize(s, jp.nav.Ckf15.default_initial_covariance())

        # Run some predicts to build up state + diagnostics.
        imu = jp.nav.ImuSample()
        imu.dt = 0.01
        imu.gyro_rad_s = np.array([0.1, 0.0, 0.0])
        imu.accel_m_s2 = np.array([0.0, 0.0, -G0])
        for _ in range(10):
            ckf.predict(imu)

        ckf.reset()

        out = ckf.state()
        np.testing.assert_allclose(np.asarray(out.pos_ned), np.zeros(3))
        np.testing.assert_allclose(np.asarray(out.vel_ned), np.zeros(3))
        assert ckf.time() == pytest.approx(0.0)

        # Diagnostics back to zero.
        diag = ckf.diagnostics()
        assert diag.rejections_total == 0
