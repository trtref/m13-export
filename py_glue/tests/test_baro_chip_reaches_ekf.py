"""J-R7.SENSOR-PHASE-BARO — the Stage 3.1 baro chip selection reaches the EKF's
altitude-measurement sigma (Rule #16 runtime reach).

Closes the F12 finding "baro chip + multiplier have no runtime effect": the baro
chip's datasheet pressure noise (``noise_rms_pa``) now drives the EKF/UKF/CKF
wrapper's ``baro_sigma_m`` (both the injected baro noise AND the measurement R),
converted Pa→m via the sea-level barometric gradient ρ₀·g₀ ≈ 12.01 Pa/m. The
'baro' quick-stress multiplier scales it on top. The EKF family is what FUSES
baro (NoisyTruthConfig has no baro channel), so the assertion is on the EKF
config — deterministic, no trajectory needed (mirrors TestC2SensorChipWiring).

Pitot was removed from the GNC sensor taxonomy entirely (operator does not use
that sensor) — see J-SENSOR-PITOT-REMOVAL.

@req SR-SNS-RESOLVER-001 Rule #14 Rule #16 Rule #20
"""
from __future__ import annotations

from types import SimpleNamespace
from typing import Dict

import pytest

from m13_py.server.gnc_config import (
    BaroConfig,
    BaroOverrides,
    GpsConfig,
    ImuConfig,
    MagConfig,
    SensorsConfig,
)
from m13_py.server.gnc_factories import build_navigation_backend
from m13_py.server.sensor_resolver import resolve_sigmas

_PA_PER_M = 1.225 * 9.80665  # ≈ 12.0131 Pa/m — must match sensor_resolver


def _unit_mult() -> Dict[str, float]:
    return {"imu": 1.0, "gps": 1.0, "baro": 1.0, "mag": 1.0}


def _baro_only_phases() -> Dict[str, Dict[str, bool]]:
    # Only baro active so library mode requires a baro chip_ref ONLY (every
    # active sensor in custom/library must carry a chip_ref/overrides).
    row = {"imu": False, "gps": False, "baro": True, "mag": False}
    return {"boost": dict(row), "coast": dict(row), "terminal": dict(row)}


def _library_baro(chip_ref: str) -> SensorsConfig:
    return SensorsConfig(
        mode="library",
        per_phase=_baro_only_phases(),
        noise_multipliers=_unit_mult(),
        baro=BaroConfig(chip_ref=chip_ref),
    )


def _default_baro_sigma(backend: str = "ekf15") -> float:
    return float(build_navigation_backend(backend).config.baro_sigma_m)


def _all_active_phases() -> Dict[str, Dict[str, bool]]:
    row = {"imu": True, "gps": True, "baro": False, "mag": False}
    return {"boost": dict(row), "coast": dict(row), "terminal": dict(row)}


def _library_imu_gps(chip_ref: str = "bmi088", gps_chip_ref: str = "ublox-zed-f9p") -> SensorsConfig:
    return SensorsConfig(
        mode="library",
        per_phase=_all_active_phases(),
        noise_multipliers=_unit_mult(),
        imu=ImuConfig(chip_ref=chip_ref),
        gps=GpsConfig(chip_ref=gps_chip_ref),
    )


def _library_mag_only() -> Dict[str, Dict[str, bool]]:
    # EKF22 only: magnetic state reaches only when `mag` is active.
    row = {"imu": False, "gps": False, "baro": False, "mag": True}
    return {"boost": dict(row), "coast": dict(row), "terminal": dict(row)}


def _library_mag(chip_ref: str = "bmm150") -> SensorsConfig:
    return SensorsConfig(
        mode="library",
        per_phase=_library_mag_only(),
        noise_multipliers=_unit_mult(),
        mag=MagConfig(chip_ref=chip_ref),
    )


@pytest.mark.parametrize(
    "chip,noise_pa", [("bmp388", 4.0), ("dps310", 6.0)]
)
def test_baro_chip_sets_ekf_baro_sigma(chip: str, noise_pa: float) -> None:
    nav = build_navigation_backend("ekf15", dt_s=0.01, sensors=_library_baro(chip))
    expected_m = noise_pa / _PA_PER_M
    assert float(nav.config.baro_sigma_m) == pytest.approx(expected_m, rel=1e-9)


def test_different_baro_chips_give_different_sigma() -> None:
    quiet = build_navigation_backend(
        "ekf15", dt_s=0.01, sensors=_library_baro("bmp388")
    ).config.baro_sigma_m
    noisier = build_navigation_backend(
        "ekf15", dt_s=0.01, sensors=_library_baro("dps310")
    ).config.baro_sigma_m
    assert float(noisier) > float(quiet)


def test_no_sensors_keeps_default_baro_sigma() -> None:
    """Bit-exact legacy: no sensors ⇒ EKF default baro_sigma_m unchanged."""
    nav = build_navigation_backend("ekf15", dt_s=0.01, sensors=None)
    assert float(nav.config.baro_sigma_m) == pytest.approx(
        _default_baro_sigma(), rel=1e-12
    )
    # And the chip value must actually differ from the default (proves effect).
    chip_sigma = build_navigation_backend(
        "ekf15", dt_s=0.01, sensors=_library_baro("bmp388")
    ).config.baro_sigma_m
    assert float(chip_sigma) != pytest.approx(_default_baro_sigma(), rel=1e-6)


def test_ideal_mode_keeps_default_baro_sigma() -> None:
    """Ideal mode forbids chip_ref ⇒ no baro override ⇒ EKF default (bit-exact)."""
    cfg = SensorsConfig(
        mode="ideal",
        per_phase=_baro_only_phases(),
        noise_multipliers=_unit_mult(),
    )
    nav = build_navigation_backend("ekf15", dt_s=0.01, sensors=cfg)
    assert float(nav.config.baro_sigma_m) == pytest.approx(
        _default_baro_sigma(), rel=1e-12
    )


def test_baro_multiplier_scales_sigma() -> None:
    """The Stage 3.1 'baro' quick-stress slider scales baro_sigma_m on top of
    the chip value (default 1.0 = identity → bit-exact)."""
    params = SimpleNamespace(sensor_noise_multipliers={"baro": 2.0})
    base = build_navigation_backend(
        "ekf15", dt_s=0.01, sensors=_library_baro("bmp388")
    ).config.baro_sigma_m
    scaled = build_navigation_backend(
        "ekf15", dt_s=0.01, sensors=_library_baro("bmp388"), params=params
    ).config.baro_sigma_m
    assert float(scaled) == pytest.approx(2.0 * float(base), rel=1e-9)


def test_custom_baro_override_noise_reaches_ekf() -> None:
    cfg = SensorsConfig(
        mode="custom",
        per_phase=_baro_only_phases(),
        noise_multipliers=_unit_mult(),
        baro=BaroConfig(overrides=BaroOverrides(noise_rms_pa=12.0)),
    )
    nav = build_navigation_backend("ekf15", dt_s=0.01, sensors=cfg)
    assert float(nav.config.baro_sigma_m) == pytest.approx(12.0 / _PA_PER_M, rel=1e-9)


def test_ekf22_baro_chip_also_wired() -> None:
    """EKF22 (the other baro-fusing backend) honours the chip too."""
    nav = build_navigation_backend("ekf22", dt_s=0.01, sensors=_library_baro("dps310"))
    assert float(nav.config.baro_sigma_m) == pytest.approx(6.0 / _PA_PER_M, rel=1e-9)


@pytest.mark.parametrize("backend", ("ekf15", "ekf22", "ukf15", "ckf15"))
def test_library_imu_and_gps_reaches_ekf_family(backend: str) -> None:
    sensors = _library_imu_gps()
    resolved = resolve_sigmas(sensors, dt_s=0.01)
    nav = build_navigation_backend(backend, dt_s=0.01, sensors=sensors)
    assert float(nav.config.imu_accel_noise) == pytest.approx(
        resolved.sig_accel_noise, rel=1e-12
    )
    assert float(nav.config.imu_gyro_noise) == pytest.approx(
        resolved.sig_gyro_noise, rel=1e-12
    )
    assert float(nav.config.gps_pos_sigma_m) == pytest.approx(
        resolved.sig_pos_noise, rel=1e-12
    )
    assert float(nav.config.gps_vel_sigma_m_s) == pytest.approx(
        resolved.sig_vel_noise, rel=1e-12
    )
    assert float(nav.config.gps_update_hz) == pytest.approx(
        resolved.gps_update_hz, rel=1e-12
    )


def test_ekf15_imu_gps_multipliers_scale_on_top() -> None:
    params = SimpleNamespace(sensor_noise_multipliers={
        "imu_accel": 2.0, "imu_gyro": 3.0,
        "gps_pos": 1.5, "gps_vel": 0.25,
    })
    sensors = _library_imu_gps()
    base = build_navigation_backend("ekf15", dt_s=0.01, sensors=sensors).config
    scaled = build_navigation_backend(
        "ekf15", dt_s=0.01, sensors=sensors, params=params
    ).config
    assert float(scaled.imu_accel_noise) == pytest.approx(
        float(base.imu_accel_noise) * 2.0, rel=1e-12
    )
    assert float(scaled.imu_gyro_noise) == pytest.approx(
        float(base.imu_gyro_noise) * 3.0, rel=1e-12
    )
    assert float(scaled.gps_pos_sigma_m) == pytest.approx(
        float(base.gps_pos_sigma_m) * 1.5, rel=1e-12
    )
    assert float(scaled.gps_vel_sigma_m_s) == pytest.approx(
        float(base.gps_vel_sigma_m_s) * 0.25, rel=1e-12
    )
    assert float(base.gps_update_hz) > 0.0
    assert float(scaled.gps_update_hz) == pytest.approx(float(base.gps_update_hz))


def test_ekf22_mag_chip_reaches_mag_state() -> None:
    sensors = _library_mag("bmm150")
    resolved = resolve_sigmas(sensors, dt_s=0.01)
    nav = build_navigation_backend("ekf22", dt_s=0.01, sensors=sensors)
    assert float(nav.config.mag_sigma_nt) == pytest.approx(
        resolved.sig_mag_noise_nt, rel=1e-12
    )


def test_ekf22_mag_multiplier_scales_mag_sigma() -> None:
    sensors = _library_mag("bmm150")
    params = SimpleNamespace(sensor_noise_multipliers={"mag": 4.0})
    base = float(build_navigation_backend("ekf22", dt_s=0.01, sensors=sensors).config.mag_sigma_nt)
    scaled = float(build_navigation_backend(
        "ekf22", dt_s=0.01, sensors=sensors, params=params
    ).config.mag_sigma_nt)
    assert scaled == pytest.approx(base * 4.0, rel=1e-12)


# ---------------------------------------------------------------------------
# J-R7.NAV-FLOOR — EKF15 covariance-floor + gyro-bias process noise wiring
# (the Qabthah1 ekf15+library divergence fix). With a realistic biased IMU and
# a boost-phase GPS outage, the un-floored EKF15 over-confidently collapses the
# attitude/bias covariance, locks the χ² gate, and the nav estimate diverges to
# ~1e13 m. The covariance floor keeps the bias observable so the filter never
# enters the lockout regime. These assertions are on the EKF config
# (deterministic, no trajectory) — they would FAIL pre-fix (every floor 0).
# ---------------------------------------------------------------------------
def test_library_ekf15_sets_covariance_floor() -> None:
    cfg = build_navigation_backend(
        "ekf15", dt_s=0.01, sensors=_library_imu_gps()
    ).config
    assert float(cfg.cov_floor_att_rad) > 0.0
    assert float(cfg.cov_floor_gyro_bias_rad_s) > 0.0
    assert float(cfg.cov_floor_accel_bias_m_s2) > 0.0
    # The gyro-bias random-walk Q must be lifted off the too-small (1e-5)
    # default so the filter can track a realistic static gyro bias.
    assert float(cfg.process_noise.gyro_bias_random_walk) >= 1e-3


def test_library_ekf15_enables_velocity_attitude_aiding() -> None:
    """J-R7.NAV-NHC — library sensors enable the velocity-vector attitude
    aiding (the only strong attitude observation a GPS+baro EKF15 has). The
    aoa-tolerance knob must be a positive, physically-bounded trim angle and
    the airspeed floor must be positive (no aiding before steady flight)."""
    cfg = build_navigation_backend(
        "ekf15", dt_s=0.01, sensors=_library_imu_gps()
    ).config
    tol = float(cfg.velocity_attitude_aoa_tol_rad)
    assert tol > 0.0
    assert tol < 0.35  # < ~20°: a sane trim-AoA tolerance, not a free pass
    assert float(cfg.velocity_attitude_min_speed_m_s) > 0.0


def test_no_sensors_keeps_zero_covariance_floor() -> None:
    """Bit-exact legacy (Rule #20): no sensors ⇒ every covariance floor is 0
    and the velocity-attitude aiding stays disabled."""
    cfg = build_navigation_backend("ekf15", dt_s=0.01, sensors=None).config
    assert float(cfg.cov_floor_att_rad) == 0.0
    assert float(cfg.cov_floor_gyro_bias_rad_s) == 0.0
    assert float(cfg.cov_floor_accel_bias_m_s2) == 0.0
    assert float(cfg.velocity_attitude_aoa_tol_rad) == 0.0


def test_ideal_mode_keeps_zero_covariance_floor() -> None:
    """Ideal mode injects no sensor bias ⇒ no floor (legacy path preserved)."""
    cfg = SensorsConfig(
        mode="ideal",
        per_phase=_all_active_phases(),
        noise_multipliers=_unit_mult(),
    )
    nav_cfg = build_navigation_backend("ekf15", dt_s=0.01, sensors=cfg).config
    assert float(nav_cfg.cov_floor_att_rad) == 0.0
    assert float(nav_cfg.cov_floor_gyro_bias_rad_s) == 0.0
    assert float(nav_cfg.cov_floor_accel_bias_m_s2) == 0.0
    # Ideal sensors ⇒ no biased IMU ⇒ no velocity-attitude aiding either.
    assert float(nav_cfg.velocity_attitude_aoa_tol_rad) == 0.0
