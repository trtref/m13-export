"""Phase 8 — Sensor Calibration + EKF Nav binding tests.

These tests exercise the C++ implementation through the pybind11 module to:
  * Verify all modules are exposed and work end-to-end.
  * Lock in the behavior at the C++ ↔ Python boundary (regression).
  * Validate physical correctness (truth-vs-estimate over short horizons).

There is no Python reference implementation to compare against, so we focus on
physical-correctness assertions (dimensions, signs, ranges) rather than
bit-exact parity.

@req SR-TIM-003 @req SR-PER-005 @req SR-FDI-002
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "m13_py"))

import jihad_py as jp  # noqa: E402

DEG = math.pi / 180.0
G0 = 9.80665


# ===========================================================================
# WMM
# ===========================================================================

class TestWMM:
    def test_field_at_riyadh(self):
        f = jp.nav.wmm_field(24.7136 * DEG, 46.6753 * DEG, 612.0)
        assert 20_000 < f.total_nt < 70_000
        assert math.isfinite(f.declination_rad)
        assert math.isfinite(f.inclination_rad)

    def test_field_ned_matches_struct(self):
        v = jp.nav.wmm_field_ned(45.0 * DEG, -90.0 * DEG, 0.0)
        f = jp.nav.wmm_field(45.0 * DEG, -90.0 * DEG, 0.0)
        assert v[0] == pytest.approx(f.north_nt)
        assert v[1] == pytest.approx(f.east_nt)
        assert v[2] == pytest.approx(f.down_nt)

    def test_declination_self_consistent(self):
        f = jp.nav.wmm_field(20.0 * DEG, -100.0 * DEG, 1000.0)
        expected = math.atan2(f.east_nt, f.north_nt)
        assert f.declination_rad == pytest.approx(expected, abs=1e-12)

    def test_field_decreases_with_altitude(self):
        sfc = jp.nav.wmm_field(40.0 * DEG, 30.0 * DEG, 0.0)
        k300 = jp.nav.wmm_field(40.0 * DEG, 30.0 * DEG, 300_000.0)
        assert sfc.total_nt > k300.total_nt
        assert k300.total_nt > 0.4 * sfc.total_nt


# ===========================================================================
# Lever-arm
# ===========================================================================

class TestLeverArm:
    def test_zero_lever_no_op(self):
        I = np.eye(3)
        lever = np.zeros(3)
        pos = np.array([100.0, 200.0, -50.0])
        np.testing.assert_allclose(jp.nav.compensate_position(pos, I, lever), pos)

    def test_velocity_circular_motion(self):
        # Sensor 1 m along +X, body rotating about Z at 1 rad/s → sensor sees +1 m/s on Y.
        lever = np.array([1.0, 0.0, 0.0])
        omega = np.array([0.0, 0.0, 1.0])
        v = jp.nav.project_velocity(np.zeros(3), np.eye(3), omega, lever)
        np.testing.assert_allclose(v, [0.0, 1.0, 0.0], atol=1e-12)

    def test_specific_force_centripetal(self):
        # ω×(ω×r) = (-2, 0, 0) for ω=(0,0,2), r=(0.5,0,0).
        lever = np.array([0.5, 0.0, 0.0])
        omega = np.array([0.0, 0.0, 2.0])
        a = jp.nav.project_specific_force(np.array([0.0, 0.0, G0]),
                                            omega, np.zeros(3), lever)
        np.testing.assert_allclose(a, [-2.0, 0.0, G0], atol=1e-12)


# ===========================================================================
# Air Data Computer
# ===========================================================================

class TestAirData:
    def test_zero_pitot_zero_speed(self):
        cfg = jp.nav.AirDataConfig()
        ad = jp.nav.compute_air_data(0.0, cfg.p0, cfg.T0, cfg)
        assert ad.ias_m_s == 0.0
        assert ad.tas_m_s == 0.0
        assert ad.mach == 0.0
        assert ad.valid

    def test_negative_pitot_invalid(self):
        cfg = jp.nav.AirDataConfig()
        ad = jp.nav.compute_air_data(-100.0, cfg.p0, cfg.T0, cfg)
        assert not ad.valid

    def test_ias_incompressible_formula(self):
        cfg = jp.nav.AirDataConfig()
        q = 1000.0
        ad = jp.nav.compute_air_data(q, cfg.p0, cfg.T0, cfg)
        assert ad.ias_m_s == pytest.approx(math.sqrt(2 * q / cfg.rho0))

    def test_supersonic_mach(self):
        cfg = jp.nav.AirDataConfig()
        target = 2.0
        e1 = cfg.gamma / (cfg.gamma - 1.0)
        e2 = 1.0 / (cfg.gamma - 1.0)
        M2 = target * target
        t1 = ((cfg.gamma + 1.0) * M2 / 2.0) ** e1
        t2 = ((cfg.gamma + 1.0) / (2.0 * cfg.gamma * M2 - (cfg.gamma - 1.0))) ** e2
        q = cfg.p0 * (t1 * t2 - 1.0)
        ad = jp.nav.compute_air_data(q, cfg.p0, cfg.T0, cfg)
        assert ad.mach == pytest.approx(target, abs=1e-4)


# ===========================================================================
# Initial Alignment
# ===========================================================================

class TestAlignment:
    def test_coarse_level_pitched(self):
        pitch = 30.0 * DEG
        a = np.array([-G0 * math.sin(pitch), 0.0, G0 * math.cos(pitch)])
        al = jp.nav.coarse_level(a)
        assert al.ok
        assert al.pitch_rad == pytest.approx(pitch, abs=1e-9)
        assert al.roll_rad == pytest.approx(0.0, abs=1e-9)

    def test_magnetic_heading_with_declination(self):
        a = np.array([0.0, 0.0, G0])
        m = np.array([20_000.0, 0.0, 50_000.0])
        dec = 10.0 * DEG
        al = jp.nav.magnetic_heading(a, m, dec)
        assert al.ok
        assert al.heading_observable
        assert al.yaw_rad == pytest.approx(dec, abs=1e-9)

    def test_gyrocompass_mid_latitude(self):
        OMEGA_E = 7.2921151467e-5
        phi = 30.0 * DEG
        psi = 45.0 * DEG
        a = np.array([0.0, 0.0, G0])
        oh = OMEGA_E * math.cos(phi)
        od = -OMEGA_E * math.sin(phi)
        omega = np.array([oh * math.cos(psi), -oh * math.sin(psi), od])
        al = jp.nav.gyrocompass(a, omega, phi)
        assert al.ok
        assert al.yaw_rad == pytest.approx(psi, abs=1e-6)


# ===========================================================================
# Calibration
# ===========================================================================

class TestCalibration:
    def test_gyro_static_bias(self):
        samples = [np.array([0.001, -0.002, 0.003]) for _ in range(50)]
        b = jp.calibration.fit_static_bias(samples)
        np.testing.assert_allclose(b, [0.001, -0.002, 0.003], atol=1e-12)

    def test_gyro_t_comp_linear(self):
        temps = [float(i) for i in range(50)]
        samples = [np.array([0.001 + 0.0005 * t, 0.0, 0.0]) for t in temps]
        m = jp.calibration.fit_t_comp_quadratic(temps, samples)
        assert m.x.c0 == pytest.approx(0.001, abs=1e-9)
        assert m.x.c1 == pytest.approx(0.0005, abs=1e-9)
        assert m.x.c2 == pytest.approx(0.0, abs=1e-9)
        assert m.residual_rms < 1e-9

    def test_accel_six_position_recovers_bias(self):
        Rs = jp.calibration.canonical_six_orientations()
        true_bias = np.array([0.05, -0.03, 0.02])
        g_ned = np.array([0.0, 0.0, G0])
        poses = []
        for R in Rs:
            R_arr = np.asarray(R)
            p = jp.calibration.AccelPose()
            p.orientation_body_to_ned = R_arr
            p.accel_meas = R_arr.T @ g_ned + true_bias
            poses.append(p)
        cal = jp.calibration.fit_six_position(poses)
        np.testing.assert_allclose(np.asarray(cal.bias), true_bias, atol=1e-9)

    def test_mag_sphere_fit(self):
        rng = np.random.default_rng(42)
        true_b = np.array([0.5, -0.3, 0.2])
        samples = []
        while len(samples) < 200:
            d = rng.uniform(-1, 1, size=3)
            n = np.linalg.norm(d)
            if n < 1e-3:
                continue
            samples.append(d / n + true_b)
        cal = jp.calibration.fit_sphere(samples)
        np.testing.assert_allclose(np.asarray(cal.hard_iron_bias), true_b, atol=1e-6)
        assert cal.field_magnitude == pytest.approx(1.0, abs=1e-6)

    def test_pitot_temperature_compensation(self):
        temps = [float(i) for i in range(-20, 61)]
        samples = [1.0 + 0.05 * t for t in temps]
        cal = jp.calibration.fit_zero_offset_with_temperature(samples, temps)
        assert cal.has_temperature_fit
        assert cal.offset_pa == pytest.approx(1.0, abs=1e-9)
        assert cal.offset_slope_pa_per_c == pytest.approx(0.05, abs=1e-9)


# ===========================================================================
# EKF15 — full pipeline (Python ↔ C++ via bindings)
# ===========================================================================

class TestEkf15:
    def test_default_covariance_pd(self):
        P = jp.nav.Ekf15.default_initial_covariance()
        eigvals = np.linalg.eigvalsh(np.asarray(P))
        assert eigvals.min() > 0.0

    def test_initialize_and_state_round_trip(self):
        ekf = jp.nav.Ekf15()
        s = jp.nav.NavStateInternal()
        s.pos_ned = np.array([10.0, 20.0, -100.0])
        s.vel_ned = np.array([2.0, 0.0, -1.0])
        ekf.initialize(s, jp.nav.Ekf15.default_initial_covariance())
        out = ekf.state()
        np.testing.assert_allclose(np.asarray(out.pos_ned), [10, 20, -100])
        np.testing.assert_allclose(np.asarray(out.vel_ned), [2, 0, -1])

    def test_stationary_under_correct_accel(self):
        # Stationary upright vehicle: accel reads -g_z (support force opposing gravity).
        ekf = jp.nav.Ekf15()
        s = jp.nav.NavStateInternal()
        ekf.initialize(s, jp.nav.Ekf15.default_initial_covariance())
        imu = jp.nav.ImuSample()
        imu.dt = 0.01
        imu.gyro_rad_s = np.zeros(3)
        imu.accel_m_s2 = np.array([0.0, 0.0, -G0])
        for _ in range(200):
            ekf.predict(imu)
        nom = ekf.state()
        assert np.linalg.norm(np.asarray(nom.vel_ned)) < 1e-9
        assert np.linalg.norm(np.asarray(nom.pos_ned)) < 1e-9

    def test_free_fall(self):
        cfg = jp.nav.Ekf15Config()
        cfg.gravity_ned = np.array([0.0, 0.0, G0])
        ekf = jp.nav.Ekf15(cfg)
        s = jp.nav.NavStateInternal()
        ekf.initialize(s, jp.nav.Ekf15.default_initial_covariance())
        imu = jp.nav.ImuSample()
        imu.dt = 0.01
        imu.gyro_rad_s = np.zeros(3)
        imu.accel_m_s2 = np.zeros(3)  # free-fall: accel reads zero
        for _ in range(100):
            ekf.predict(imu)
        nom = ekf.state()
        assert np.asarray(nom.vel_ned)[2] == pytest.approx(G0, abs=0.5)
        assert np.asarray(nom.pos_ned)[2] == pytest.approx(0.5 * G0, abs=0.5)

    def test_gps_pulls_state_with_gating_disabled(self):
        cfg = jp.nav.Ekf15Config()
        cfg.gate_innovations = False
        ekf = jp.nav.Ekf15(cfg)
        s = jp.nav.NavStateInternal()
        ekf.initialize(s, jp.nav.Ekf15.default_initial_covariance())
        meas = jp.nav.GpsMeas()
        meas.pos_ned = np.array([10.0, -5.0, -100.0])
        meas.vel_ned = np.array([2.0, 0.0, -1.0])
        meas.pos_sigma_m = 0.5
        meas.vel_sigma_m_s = 0.05
        meas.has_velocity = True
        for _ in range(5):
            outcome = ekf.update_gps(meas)
            assert outcome == jp.nav.MeasurementUpdateOutcome.Accepted
        np.testing.assert_allclose(np.asarray(ekf.state().pos_ned),
                                    [10.0, -5.0, -100.0], atol=0.5)


# ===========================================================================
# EKF22 — adds mag + baro bias
# ===========================================================================

class TestEkf22:
    def test_default_covariance_22x22(self):
        P = jp.nav.Ekf22.default_initial_covariance()
        arr = np.asarray(P)
        assert arr.shape == (22, 22)
        assert np.linalg.eigvalsh(arr).min() > 0.0

    def test_full_stationary_soak(self):
        cfg = jp.nav.Ekf22Config()
        cfg.gate_innovations = True
        cfg.innovation_gate_chi2 = 50.0
        ekf = jp.nav.Ekf22(cfg)
        s = jp.nav.NavStateInternal()
        s.mag_earth_nt = np.array([20_000.0, 0.0, 50_000.0])
        ekf.initialize(s, jp.nav.Ekf22.default_initial_covariance())

        rng = np.random.default_rng(7)
        a_truth = np.array([0.0, 0.0, -G0])
        dt = 0.01

        for k in range(2000):
            imu = jp.nav.ImuSample()
            imu.dt = dt
            imu.gyro_rad_s = rng.normal(0, 0.005, size=3)
            imu.accel_m_s2 = a_truth + rng.normal(0, 0.05, size=3)
            ekf.predict(imu)

            if k % 100 == 0:
                g = jp.nav.GpsMeas()
                g.pos_ned = rng.normal(0, 0.5, size=3)
                g.vel_ned = rng.normal(0, 0.05, size=3)
                g.pos_sigma_m = 0.5
                g.vel_sigma_m_s = 0.05
                ekf.update_gps(g)

            if k % 50 == 0:
                b = jp.nav.BaroMeas()
                b.altitude_m = rng.normal(0, 0.5)
                b.sigma_m = 0.5
                ekf.update_baro(b)

            if k % 50 == 0:
                m = jp.nav.MagMeas()
                m.field_body_nt = np.array([20_000.0, 0.0, 50_000.0]) + rng.normal(0, 100, size=3)
                m.sigma_nt = 100.0
                ekf.update_mag(m)

        nom = ekf.state()
        assert np.linalg.norm(np.asarray(nom.pos_ned)) < 5.0
        assert np.linalg.norm(np.asarray(nom.vel_ned)) < 0.5
        # Quaternion remains unit-norm.
        assert np.linalg.norm(np.asarray(nom.quat_body_to_ned)) == pytest.approx(1.0, abs=1e-6)
