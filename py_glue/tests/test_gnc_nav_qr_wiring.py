"""J-R7.62 — wiring proof: NavigationParams.ekf_q_diag / ekf_r_diag actually
mutate the C++ filter config the backend captures (Rule #16 runtime-reach +
Rule #14 cross-language).

* ekf_q_diag = process-noise SPECTRAL DENSITIES → cfg.process_noise (the inner
  filter discretises Q = diag(density²)·dt, dt-safe — Zarchan Ch.4 σ²·dt).
* ekf_r_diag = per-sensor measurement VARIANCES → cfg per-sensor σ = √var.

Requires the compiled ``jihad_py`` extension (the binding round-trip).

@req SR-NAV-WIRE-PARAMS-001 Rule #12 Rule #14 Rule #16 Rule #20
"""
from __future__ import annotations

import math

import pytest

import m13_py.jihad_py as m13_py
from m13_py.server import gnc_factories as factories
from m13_py.server.gnc_config import (
    BaroConfig,
    GpsConfig,
    ImuConfig,
    MagConfig,
    SensorsConfig,
)
from m13_py.server.schemas import NavigationParams

# Canonical valid layouts.
_Q15 = [0.07, 0.006, 6e-4, 2e-5]                 # 4 densities (ekf15/ukf15/ckf15)
_Q22 = _Q15 + [0.1, 2e-3, 0.02]                  # +3 EKF22 extras = 7
_R15 = [4.0, 0.04, 9.0]                           # variances: gps_pos, gps_vel, baro
_R22 = _R15 + [10000.0]                            # +mag variance

_FILTER_15 = ("ekf15", "ukf15", "ckf15")


def _cfg(backend: str, **params):
    return factories.build_navigation_backend(
        backend, params=NavigationParams(**params)).config


def _library_sensors() -> SensorsConfig:
    active = {"imu": True, "gps": True, "baro": True, "mag": True}
    return SensorsConfig(
        mode="library",
        per_phase={
            "boost": dict(active),
            "coast": dict(active),
            "terminal": dict(active),
        },
        noise_multipliers={"imu": 1.0, "gps": 1.0, "baro": 1.0, "mag": 1.0},
        imu=ImuConfig(chip_ref="bmi088"),
        gps=GpsConfig(chip_ref="ublox-zed-f9p"),
        baro=BaroConfig(chip_ref="bmp388"),
        mag=MagConfig(chip_ref="bmm150"),
    )


# ---------------------------------------------------------------------------
# Q (process-noise densities) → cfg.process_noise
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("backend", _FILTER_15)
def test_q_diag_maps_to_process_noise_15(backend: str):
    pn = _cfg(backend, ekf_q_diag=_Q15).process_noise
    assert pn.accel_noise_density == pytest.approx(_Q15[0])
    assert pn.gyro_noise_density == pytest.approx(_Q15[1])
    assert pn.accel_bias_random_walk == pytest.approx(_Q15[2])
    assert pn.gyro_bias_random_walk == pytest.approx(_Q15[3])


def test_q_diag_maps_to_process_noise_22():
    pn = _cfg("ekf22", ekf_q_diag=_Q22).process_noise
    assert pn.accel_noise_density == pytest.approx(_Q22[0])
    assert pn.mag_earth_random_walk == pytest.approx(_Q22[4])
    assert pn.mag_bias_random_walk == pytest.approx(_Q22[5])
    assert pn.baro_bias_random_walk == pytest.approx(_Q22[6])


# ---------------------------------------------------------------------------
# R (per-sensor variances) → cfg σ = √var
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("backend", _FILTER_15)
def test_r_diag_maps_to_sigmas_15(backend: str):
    cfg = _cfg(backend, ekf_r_diag=_R15)
    assert cfg.gps_pos_sigma_m == pytest.approx(math.sqrt(_R15[0]))
    assert cfg.gps_vel_sigma_m_s == pytest.approx(math.sqrt(_R15[1]))
    assert cfg.baro_sigma_m == pytest.approx(math.sqrt(_R15[2]))


def test_r_diag_maps_to_sigmas_22():
    cfg = _cfg("ekf22", ekf_r_diag=_R22)
    assert cfg.gps_pos_sigma_m == pytest.approx(math.sqrt(_R22[0]))
    assert cfg.mag_sigma_nt == pytest.approx(math.sqrt(_R22[3]))


@pytest.mark.parametrize("backend", _FILTER_15)
def test_explicit_r_overrides_library_chip_sigmas(backend: str):
    """Rule #99: authored R remains authoritative with real sensor chips.

    Pre-fix the factory applied R, then replaced every value from the library
    resolver, so changing R in the Live Lab produced a bit-identical run.
    """
    params = NavigationParams(ekf_r_diag=_R15)
    cfg = factories.build_navigation_backend(
        backend,
        params=params,
        sensors=_library_sensors(),
    ).config
    assert cfg.gps_pos_sigma_m == pytest.approx(math.sqrt(_R15[0]))
    assert cfg.gps_vel_sigma_m_s == pytest.approx(math.sqrt(_R15[1]))
    assert cfg.baro_sigma_m == pytest.approx(math.sqrt(_R15[2]))
    assert cfg.baro_sigma_pa == 0.0


def test_noise_multiplier_scales_explicit_r_after_library_resolution():
    """Sensor stress composes on top of operator R, not underneath it."""
    params = NavigationParams(
        ekf_r_diag=_R15,
        sensor_noise_multipliers={"gps_pos": 3.0, "baro": 2.0},
    )
    cfg = factories.build_navigation_backend(
        "ekf15",
        params=params,
        sensors=_library_sensors(),
    ).config
    assert cfg.gps_pos_sigma_m == pytest.approx(math.sqrt(_R15[0]) * 3.0)
    assert cfg.baro_sigma_m == pytest.approx(math.sqrt(_R15[2]) * 2.0)
    assert cfg.baro_sigma_pa == 0.0


@pytest.mark.parametrize(
    ("backend", "supports_mag"),
    (("ekf15", True), ("ekf22", True), ("ukf15", False), ("ckf15", False)),
)
def test_noise_multiplier_surface_matches_concrete_wrapper(
    backend: str,
    supports_mag: bool,
):
    """Rule #16/#108: warnings/UI must mirror the actual wrapper surface."""
    sensors = _library_sensors()
    base = factories.build_navigation_backend(
        backend,
        params=NavigationParams(),
        sensors=sensors,
    ).config
    stressed = factories.build_navigation_backend(
        backend,
        params=NavigationParams(sensor_noise_multipliers={
            "imu_accel": 2.0,
            "imu_gyro": 3.0,
            "gps_pos": 4.0,
            "gps_vel": 5.0,
            "baro": 6.0,
            "mag": 7.0,
        }),
        sensors=sensors,
    ).config
    assert stressed.imu_accel_noise == pytest.approx(base.imu_accel_noise * 2.0)
    assert stressed.imu_gyro_noise == pytest.approx(base.imu_gyro_noise * 3.0)
    assert stressed.gps_pos_sigma_m == pytest.approx(base.gps_pos_sigma_m * 4.0)
    assert stressed.gps_vel_sigma_m_s == pytest.approx(base.gps_vel_sigma_m_s * 5.0)
    assert stressed.baro_sigma_m == pytest.approx(base.baro_sigma_m * 6.0)
    assert stressed.baro_sigma_pa == pytest.approx(base.baro_sigma_pa * 6.0)
    assert hasattr(stressed, "mag_sigma_nt") is supports_mag
    if supports_mag:
        assert stressed.mag_sigma_nt == pytest.approx(base.mag_sigma_nt * 7.0)


# ---------------------------------------------------------------------------
# Defaults bit-exact (None ⇒ filter built-in)
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("backend", ("ekf15", "ekf22", "ukf15", "ckf15"))
def test_defaults_bit_exact(backend: str):
    nominal = m13_py.nav.ProcessNoise()
    cfg = factories.build_navigation_backend(backend).config
    assert cfg.process_noise.accel_noise_density == nominal.accel_noise_density
    assert cfg.process_noise.gyro_noise_density == nominal.gyro_noise_density
    assert cfg.gps_pos_sigma_m == 1.0  # the wrapper-config default


def test_different_q_produces_different_config():
    a = _cfg("ekf15", ekf_q_diag=_Q15).process_noise.accel_noise_density
    b = _cfg("ekf15", ekf_q_diag=[0.5, 0.005, 6e-4, 2e-5]).process_noise.accel_noise_density
    assert a != b


# ---------------------------------------------------------------------------
# Length validation → ValueError (→ 422 via the run endpoint)
# ---------------------------------------------------------------------------
def test_q_wrong_length_15_raises():
    with pytest.raises(ValueError, match="ekf_q_diag"):
        _cfg("ekf15", ekf_q_diag=_Q22)  # 7 on a 15-state filter

def test_q_wrong_length_22_raises():
    with pytest.raises(ValueError, match="ekf_q_diag"):
        _cfg("ekf22", ekf_q_diag=_Q15)  # 4 on a 22-state filter

def test_r_wrong_length_raises():
    with pytest.raises(ValueError, match="ekf_r_diag"):
        _cfg("ekf15", ekf_r_diag=_R22)  # 4 on a 15-state filter (wants 3)


# ---------------------------------------------------------------------------
# dt-safety: the Q override reuses the filter's Q = diag(density²)·dt formula,
# so the same densities give a dt-INVARIANT covariance growth (Zarchan Ch.4).
# IMU-only predict (no GPS) isolates Q; compare velocity covariance growth over
# the same physical time at two integration steps.
# ---------------------------------------------------------------------------
def _vel_cov_growth(dt: float, n_steps: int, accel_density: float) -> float:
    cfg = m13_py.nav.Ekf15Config()
    pn = m13_py.nav.ProcessNoise()
    pn.accel_noise_density = accel_density
    cfg.process_noise = pn
    ekf = m13_py.nav.Ekf15(cfg)
    nominal = m13_py.nav.NavStateInternal()
    ekf.initialize(nominal, m13_py.nav.Ekf15.default_initial_covariance())
    imu = m13_py.nav.ImuSample()
    imu.dt = dt
    imu.accel_m_s2 = [0.0, 0.0, -9.80665]  # hover specific force (gravity-cancel)
    for _ in range(n_steps):
        ekf.predict(imu)
    P = ekf.covariance()
    # IDX_VEL = 3 → velocity-x variance.
    return float(P[3][3])


def test_q_override_is_dt_invariant():
    # Same physical time (1 s), same accel PSD; halving dt must NOT change the
    # integrated velocity-error covariance (a raw Q diagonal would double it).
    coarse = _vel_cov_growth(dt=0.01, n_steps=100, accel_density=0.5)
    fine = _vel_cov_growth(dt=0.005, n_steps=200, accel_density=0.5)
    assert coarse > 0.0
    # dt-invariant: ratio ≈ 1.0. A raw-Q regression (Q added without ×dt)
    # would give ≈ 2.0 across this 2× rate change — 0.10 rel cleanly rejects it.
    assert fine == pytest.approx(coarse, rel=0.10)
