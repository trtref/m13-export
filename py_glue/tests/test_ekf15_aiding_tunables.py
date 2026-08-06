"""EKF15 aiding + FDIR reacquire operator-tunable influence tests
(J-EKF15-AIDING, Rule #99).

Proves the eleven wizard-exposed EKF15 aiding knobs actually reach the C++
``EKF15NavConfig`` struct via ``_apply_ekf15_robustness`` in
``gnc_factories.py:392``. These knobs were hardcoded server-side pre-fix
(Rule #36 provenance gap) and un-tunable (Rule #99 gap).

Groups:
  * Covariance floors — cov_floor_att / cov_floor_gyro_bias / cov_floor_accel_bias
  * NHC (velocity-vector attitude aid) — velocity_attitude_aoa_tol / min_speed
  * Gravity leveling — gravity_leveling_accel_tol / sigma
  * FDIR reacquire — reacquire_att_sigma / gyro_bias_sigma / accum_threshold / decay

Pins:
  * Rule #20 bit-exact default path (params=None or fields absent) reproduces
    the pre-J-EKF15-AIDING legacy trajectory byte-identical.
  * Rule #47 audience discipline — these are aviator-grade EKF15 aiding
    tunables (all ``operator``), not solver numerics (Rule #47 ``expert``).
  * The factory gate on sensor mode ∈ {library, custom} is preserved:
    ``ideal`` mode leaves the config at the pre-flooring defaults regardless
    of any operator override (safety property; the ideal path was already
    Rule #20 bit-exact and stays so).
"""
from __future__ import annotations

import pytest

import m13_py
from m13_py.server.gnc_factories import _apply_ekf15_robustness
from m13_py.server.schemas import NavigationParams

gnc = m13_py.gnc


class _LibrarySensors:
    mode = "library"


class _IdealSensors:
    mode = "ideal"


def _fresh_cfg():
    return gnc.EKF15NavConfig()


# ─── Rule #20 bit-exact default path ───────────────────────────────────────

def test_params_none_reproduces_qabthah1_defaults():
    """params=None ⇒ every field equals its documented Qabthah1 default."""
    cfg = _fresh_cfg()
    _apply_ekf15_robustness(cfg, _LibrarySensors(), None)
    assert cfg.cov_floor_att_rad == pytest.approx(0.0175)
    assert cfg.cov_floor_gyro_bias_rad_s == pytest.approx(0.02)
    assert cfg.cov_floor_accel_bias_m_s2 == pytest.approx(0.1)
    assert cfg.velocity_attitude_aoa_tol_rad == pytest.approx(0.105)
    assert cfg.velocity_attitude_min_speed_m_s == pytest.approx(30.0)
    assert cfg.gravity_leveling_accel_tol_m_s2 == pytest.approx(2.0)
    assert cfg.gravity_leveling_sigma_m_s2 == pytest.approx(0.5)
    assert cfg.reacquire_att_sigma_rad == pytest.approx(0.5)
    assert cfg.reacquire_gyro_bias_sigma_rad_s == pytest.approx(0.05)
    assert cfg.reacquire_rejection_accum_threshold == pytest.approx(30.0)
    assert cfg.reacquire_rejection_decay == pytest.approx(0.9)


def test_empty_params_reproduces_defaults():
    """NavigationParams() with every ekf15_* absent ⇒ same defaults."""
    cfg = _fresh_cfg()
    _apply_ekf15_robustness(cfg, _LibrarySensors(), NavigationParams())
    assert cfg.cov_floor_att_rad == pytest.approx(0.0175)
    assert cfg.reacquire_rejection_decay == pytest.approx(0.9)


def test_explicit_q_is_never_rewritten_by_robustness_defaults():
    """The authored run-wire Q is authoritative even when it is numerically
    below the factory fallback.  This prevents catalog/result lineage drift.
    """
    cfg = _fresh_cfg()
    explicit_gyro_bias_rw = 1.0e-6
    pn = cfg.process_noise
    pn.gyro_bias_random_walk = explicit_gyro_bias_rw
    cfg.process_noise = pn
    params = NavigationParams(
        ekf_q_diag=[0.05, 0.005, 0.0001, explicit_gyro_bias_rw],
    )
    _apply_ekf15_robustness(cfg, _LibrarySensors(), params)
    assert cfg.process_noise.gyro_bias_random_walk == pytest.approx(
        explicit_gyro_bias_rw,
    )


def test_ideal_sensor_mode_skips_apply():
    """Rule #20 safety: ideal mode short-circuits BEFORE any override reaches
    the config — matches pre-J-EKF15-AIDING behaviour. We prove this by
    (a) setting an operator override and (b) verifying it did NOT flow to
    the cfg (which stays at whatever the C++ ``EKF15NavConfig`` default was).
    """
    cfg = _fresh_cfg()
    baseline_att = cfg.cov_floor_att_rad
    p = NavigationParams(ekf15_cov_floor_att_rad=0.05)
    _apply_ekf15_robustness(cfg, _IdealSensors(), p)
    # The operator's 0.05 override must NOT have reached the config.
    assert cfg.cov_floor_att_rad == baseline_att
    assert cfg.cov_floor_att_rad != 0.05


# ─── Group A: Covariance floors ────────────────────────────────────────────

def test_cov_floor_att_flows_to_cfg():
    cfg = _fresh_cfg()
    _apply_ekf15_robustness(
        cfg, _LibrarySensors(),
        NavigationParams(ekf15_cov_floor_att_rad=0.035),
    )
    assert cfg.cov_floor_att_rad == pytest.approx(0.035)


def test_cov_floor_gyro_bias_flows_to_cfg():
    cfg = _fresh_cfg()
    _apply_ekf15_robustness(
        cfg, _LibrarySensors(),
        NavigationParams(ekf15_cov_floor_gyro_bias_rad_s=0.05),
    )
    assert cfg.cov_floor_gyro_bias_rad_s == pytest.approx(0.05)


def test_cov_floor_accel_bias_flows_to_cfg():
    cfg = _fresh_cfg()
    _apply_ekf15_robustness(
        cfg, _LibrarySensors(),
        NavigationParams(ekf15_cov_floor_accel_bias_m_s2=0.25),
    )
    assert cfg.cov_floor_accel_bias_m_s2 == pytest.approx(0.25)


# ─── Group B: NHC ──────────────────────────────────────────────────────────

def test_nhc_aoa_tol_flows_to_cfg():
    cfg = _fresh_cfg()
    _apply_ekf15_robustness(
        cfg, _LibrarySensors(),
        NavigationParams(ekf15_velocity_attitude_aoa_tol_rad=0.175),
    )
    assert cfg.velocity_attitude_aoa_tol_rad == pytest.approx(0.175)


def test_nhc_min_speed_flows_to_cfg():
    cfg = _fresh_cfg()
    _apply_ekf15_robustness(
        cfg, _LibrarySensors(),
        NavigationParams(ekf15_velocity_attitude_min_speed_m_s=50.0),
    )
    assert cfg.velocity_attitude_min_speed_m_s == pytest.approx(50.0)


def test_nhc_disable_via_zero_aoa():
    """AoA tol = 0 (envelope allows ge=0) disables the NHC — legal edge case."""
    cfg = _fresh_cfg()
    _apply_ekf15_robustness(
        cfg, _LibrarySensors(),
        NavigationParams(ekf15_velocity_attitude_aoa_tol_rad=0.0),
    )
    assert cfg.velocity_attitude_aoa_tol_rad == 0.0


# ─── Group C: Gravity leveling ─────────────────────────────────────────────

def test_gravity_accel_tol_flows_to_cfg():
    cfg = _fresh_cfg()
    _apply_ekf15_robustness(
        cfg, _LibrarySensors(),
        NavigationParams(ekf15_gravity_leveling_accel_tol_m_s2=3.0),
    )
    assert cfg.gravity_leveling_accel_tol_m_s2 == pytest.approx(3.0)


def test_gravity_sigma_flows_to_cfg():
    cfg = _fresh_cfg()
    _apply_ekf15_robustness(
        cfg, _LibrarySensors(),
        NavigationParams(ekf15_gravity_leveling_sigma_m_s2=0.25),
    )
    assert cfg.gravity_leveling_sigma_m_s2 == pytest.approx(0.25)


# ─── Group D: FDIR reacquire ───────────────────────────────────────────────

def test_reacquire_att_sigma_flows_to_cfg():
    cfg = _fresh_cfg()
    _apply_ekf15_robustness(
        cfg, _LibrarySensors(),
        NavigationParams(ekf15_reacquire_att_sigma_rad=1.0),
    )
    assert cfg.reacquire_att_sigma_rad == pytest.approx(1.0)


def test_reacquire_gyro_bias_sigma_flows_to_cfg():
    cfg = _fresh_cfg()
    _apply_ekf15_robustness(
        cfg, _LibrarySensors(),
        NavigationParams(ekf15_reacquire_gyro_bias_sigma_rad_s=0.1),
    )
    assert cfg.reacquire_gyro_bias_sigma_rad_s == pytest.approx(0.1)


def test_reacquire_threshold_flows_to_cfg():
    cfg = _fresh_cfg()
    _apply_ekf15_robustness(
        cfg, _LibrarySensors(),
        NavigationParams(ekf15_reacquire_rejection_accum_threshold=60.0),
    )
    assert cfg.reacquire_rejection_accum_threshold == pytest.approx(60.0)


def test_reacquire_decay_flows_to_cfg():
    cfg = _fresh_cfg()
    _apply_ekf15_robustness(
        cfg, _LibrarySensors(),
        NavigationParams(ekf15_reacquire_rejection_decay=0.5),
    )
    assert cfg.reacquire_rejection_decay == pytest.approx(0.5)


# ─── Independence: overriding one field leaves the rest at defaults ────────

def test_per_field_independence():
    cfg = _fresh_cfg()
    _apply_ekf15_robustness(
        cfg, _LibrarySensors(),
        NavigationParams(ekf15_cov_floor_att_rad=0.05),
    )
    # Overridden
    assert cfg.cov_floor_att_rad == pytest.approx(0.05)
    # Untouched (still at Qabthah1 defaults)
    assert cfg.cov_floor_gyro_bias_rad_s == pytest.approx(0.02)
    assert cfg.cov_floor_accel_bias_m_s2 == pytest.approx(0.1)
    assert cfg.velocity_attitude_aoa_tol_rad == pytest.approx(0.105)
    assert cfg.reacquire_rejection_decay == pytest.approx(0.9)


# ─── Adversarial (Rule #12/#32) ────────────────────────────────────────────

def test_cov_floor_att_rejects_negative():
    with pytest.raises(Exception):
        NavigationParams(ekf15_cov_floor_att_rad=-0.01)


def test_cov_floor_att_rejects_beyond_envelope():
    """envelope: le=0.5 rad ⇒ 1.0 rejected."""
    with pytest.raises(Exception):
        NavigationParams(ekf15_cov_floor_att_rad=1.0)


def test_nhc_min_speed_rejects_below_5():
    """envelope: ge=5 m/s ⇒ 3 m/s rejected."""
    with pytest.raises(Exception):
        NavigationParams(ekf15_velocity_attitude_min_speed_m_s=3.0)


def test_reacquire_decay_rejects_ge_1():
    """envelope: lt=1 ⇒ 1.0 rejected (stability: decay must be < 1)."""
    with pytest.raises(Exception):
        NavigationParams(ekf15_reacquire_rejection_decay=1.0)


def test_reacquire_threshold_rejects_below_1():
    """envelope: ge=1 ⇒ 0.5 rejected."""
    with pytest.raises(Exception):
        NavigationParams(ekf15_reacquire_rejection_accum_threshold=0.5)


# ─── End-to-end: EKF15Navigation construction survives operator values ─────

def test_ekf15_nav_construction_survives_operator_values():
    """The factory closure must consume the operator values without throwing
    (the copy path proves the pybind ``def_readwrite`` on the scalar members
    stayed intact and the EKF15 accepts the whole flooring block).
    """
    cfg = _fresh_cfg()
    _apply_ekf15_robustness(
        cfg, _LibrarySensors(),
        NavigationParams(
            ekf15_cov_floor_att_rad=0.03,
            ekf15_cov_floor_gyro_bias_rad_s=0.05,
            ekf15_cov_floor_accel_bias_m_s2=0.2,
            ekf15_velocity_attitude_aoa_tol_rad=0.14,
            ekf15_velocity_attitude_min_speed_m_s=40.0,
            ekf15_gravity_leveling_accel_tol_m_s2=1.5,
            ekf15_gravity_leveling_sigma_m_s2=0.3,
            ekf15_reacquire_att_sigma_rad=0.75,
            ekf15_reacquire_gyro_bias_sigma_rad_s=0.07,
            ekf15_reacquire_rejection_accum_threshold=50.0,
            ekf15_reacquire_rejection_decay=0.85,
        ),
    )
    nav = gnc.EKF15Navigation(False, cfg)
    assert nav is not None
