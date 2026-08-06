"""J-R7.9.1 — Tests for the sensor resolver + factory wiring.

Covers:
  * Three resolution modes: ideal / library / custom.
  * Unit conversion correctness (chip datasheets → NoisyTruthConfig sigmas).
  * Legacy multiplier-dict round-trip (so the existing factory call site
    continues to work unchanged).
  * Factory wiring through ``build_noisy_truth_config_from_sensors_config``.

@req SR-SNS-RESOLVER-001 (DAL B)
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

from m13_py.server.gnc_config import (  # noqa: E402
    BaroConfig,
    GpsConfig,
    GpsOverrides,
    ImuConfig,
    ImuOverrides,
    MagConfig,
    SensorsConfig,
    default_sensors,
)
from m13_py.server.sensor_resolver import (  # noqa: E402
    resolve_sigmas,
    resolved_to_multiplier_dict,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _phases_imu_only():
    return {
        "boost": {"imu": True, "gps": False, "baro": False, "mag": False},
        "coast": {"imu": True, "gps": False, "baro": False, "mag": False},
        "terminal": {"imu": True, "gps": False, "baro": False, "mag": False},
    }


def _all_active_phases():
    return {
        "boost": {"imu": True, "gps": True, "baro": True, "mag": True},
        "coast": {"imu": True, "gps": True, "baro": True, "mag": True},
        "terminal": {"imu": True, "gps": True, "baro": True, "mag": True},
    }


def _unit_mult():
    return {"imu": 1.0, "gps": 1.0, "baro": 1.0, "mag": 1.0}


# ---------------------------------------------------------------------------
# 1. Ideal mode — all sigmas forced to zero
# ---------------------------------------------------------------------------


def test_ideal_mode_returns_all_zeros():
    cfg = default_sensors()  # mode defaults to 'ideal'
    assert cfg.mode == "ideal"

    res = resolve_sigmas(cfg)
    assert res.sig_accel_noise == 0.0
    assert res.sig_gyro_noise == 0.0
    assert res.sig_pos_noise == 0.0
    assert res.sig_vel_noise == 0.0
    assert res.sig_quat_noise == 0.0
    for axis in ("x", "y", "z"):
        assert getattr(res, f"sig_accel_bias_{axis}") == 0.0
        assert getattr(res, f"sig_gyro_bias_{axis}") == 0.0
    for k in ("imu", "gps", "mag", "baro"):
        assert res.resolved_from[k] == "ideal"


# ---------------------------------------------------------------------------
# 2. Library mode — chip datasheets translate into sigmas
# ---------------------------------------------------------------------------


def test_library_mode_bmi088_imu():
    cfg = SensorsConfig(
        mode="library",
        per_phase=_phases_imu_only(),
        noise_multipliers=_unit_mult(),
        imu=ImuConfig(chip_ref="bmi088"),
    )
    res = resolve_sigmas(cfg)
    # BMI088 datasheet: 0.014 dps/√Hz / √dt(0.01) × π/180 = 0.014·√100·π/180
    # ≈ 0.0024 rad/s (Zarchan Ch.4 σ=√(F/h), default dt=0.01 s → 100 Hz).
    assert res.sig_gyro_noise is not None
    assert 0.001 < res.sig_gyro_noise < 0.05
    # Accel: 175 µg/√Hz / √dt(0.01) × 9.80665e-6 m/s²/µg ≈ 0.017 m/s².
    assert res.sig_accel_noise is not None
    assert 0.005 < res.sig_accel_noise < 0.2
    # Bias axes uniform from bias_stability fields.
    assert res.sig_gyro_bias_x == res.sig_gyro_bias_y == res.sig_gyro_bias_z
    # 2 degree/hour -> rad/second.  Before the unit-contract fix this was
    # interpreted as 2 degree/second, exactly 3600x too large.
    assert res.sig_gyro_bias_x == pytest.approx(math.radians(2.0) / 3600.0)
    assert res.sig_accel_bias_x == res.sig_accel_bias_y == res.sig_accel_bias_z
    assert res.resolved_from["imu"] == "library:bmi088"
    # Operator-visible signal-chain fields must not stop at the catalog.
    assert res.imu_bandwidth_hz == pytest.approx(280.0)
    assert res.imu_update_hz == pytest.approx(2000.0)
    assert res.imu_accel_limit_m_s2 == pytest.approx(24.0 * 9.80665)
    assert res.imu_gyro_limit_rad_s == pytest.approx(math.radians(2000.0))


def test_custom_imu_signal_chain_overrides_reach_resolver():
    cfg = SensorsConfig(
        mode="custom",
        per_phase=_phases_imu_only(),
        noise_multipliers=_unit_mult(),
        imu=ImuConfig(
            chip_ref="bmi088",
            overrides=ImuOverrides(
                bandwidth_hz=35.0,
                update_rate_hz=50.0,
                accel_dynamic_range_g=4.0,
                gyro_dynamic_range_dps=125.0,
            ),
        ),
    )
    res = resolve_sigmas(cfg)
    assert res.imu_bandwidth_hz == pytest.approx(35.0)
    assert res.imu_update_hz == pytest.approx(50.0)
    assert res.imu_accel_limit_m_s2 == pytest.approx(4.0 * 9.80665)
    assert res.imu_gyro_limit_rad_s == pytest.approx(math.radians(125.0))


def test_library_mode_zed_f9p_gps():
    cfg = SensorsConfig(
        mode="library",
        per_phase=_all_active_phases(),
        noise_multipliers=_unit_mult(),
        imu=ImuConfig(chip_ref="bmi088"),
        baro=BaroConfig(chip_ref="bmp388"),
        mag=MagConfig(chip_ref="bmm150"),
        gps=GpsConfig(chip_ref="ublox-zed-f9p"),
    )
    res = resolve_sigmas(cfg)
    # GPS datasheet maps 1:1 to NoisyTruthConfig units.
    assert res.sig_pos_noise == pytest.approx(1.0, rel=0.05)
    assert res.sig_vel_noise == pytest.approx(0.05, rel=0.05)
    # C1 fix (J-R7.50): the chip fix cadence flows to the rate gate so the
    # injected GPS noise energy is dt-independent (Zarchan Ch.4). u-blox
    # ZED-F9P = 10 Hz (sensor_library.yaml).
    assert res.gps_update_hz == pytest.approx(10.0)
    assert res.resolved_from["gps"] == "library:ublox-zed-f9p"
    assert res.resolved_from["imu"] == "library:bmi088"
    assert res.resolved_from["mag"] == "library:bmm150"
    assert res.resolved_from["baro"] == "library:bmp388"


def test_library_mode_bmm150_mag_to_quat_sigma():
    cfg = SensorsConfig(
        mode="library",
        per_phase=_all_active_phases(),
        noise_multipliers=_unit_mult(),
        imu=ImuConfig(chip_ref="bmi088"),
        baro=BaroConfig(chip_ref="bmp388"),
        mag=MagConfig(chip_ref="bmm150"),
        gps=GpsConfig(chip_ref="ublox-zed-f9p"),
    )
    res = resolve_sigmas(cfg)
    # 50 nT × 5e-5 = 2.5e-3 rad ≈ 0.14° heading 1-sigma at sea level.
    assert res.sig_quat_noise is not None
    assert 1e-4 < res.sig_quat_noise < 1e-2


# ---------------------------------------------------------------------------
# 3. Custom mode — chip baseline + override
# ---------------------------------------------------------------------------


def test_custom_mode_chip_plus_overrides():
    """Custom mode: chip baseline + override one field bumps the sigma."""
    cfg = SensorsConfig(
        mode="custom",
        per_phase=_phases_imu_only(),
        noise_multipliers=_unit_mult(),
        imu=ImuConfig(
            chip_ref="bmi088",
            overrides=ImuOverrides(gyro_noise_density_dps_rthz=0.050),  # ~3.6x worse
        ),
    )
    res = resolve_sigmas(cfg)
    cfg_lib = SensorsConfig(
        mode="library",
        per_phase=_phases_imu_only(),
        noise_multipliers=_unit_mult(),
        imu=ImuConfig(chip_ref="bmi088"),
    )
    res_lib = resolve_sigmas(cfg_lib)
    # 0.050/0.014 ≈ 3.57x
    assert res.sig_gyro_noise > res_lib.sig_gyro_noise * 2.5
    assert res.resolved_from["imu"] == "custom:bmi088+overrides"


def test_custom_gyro_bias_stability_uses_degree_per_hour_contract():
    cfg = SensorsConfig(
        mode="custom",
        per_phase=_phases_imu_only(),
        noise_multipliers=_unit_mult(),
        imu=ImuConfig(
            overrides=ImuOverrides(gyro_bias_stability_dph=3.6),
        ),
    )
    res = resolve_sigmas(cfg)
    assert res.sig_gyro_bias_x == pytest.approx(math.radians(3.6) / 3600.0)
    assert res.sig_gyro_bias_y == res.sig_gyro_bias_x
    assert res.sig_gyro_bias_z == res.sig_gyro_bias_x


def test_custom_mode_overrides_only_no_chip():
    """Custom mode: pure overrides, no chip baseline."""
    cfg = SensorsConfig(
        mode="custom",
        per_phase=_phases_imu_only(),
        noise_multipliers=_unit_mult(),
        imu=ImuConfig(overrides=ImuOverrides(gyro_noise_density_dps_rthz=0.020)),
    )
    res = resolve_sigmas(cfg)
    assert res.sig_gyro_noise is not None
    # 0.020 dps/√Hz / √dt(0.01) × π/180 = 0.020·√100·π/180 ≈ 0.00349 rad/s
    assert 1e-3 < res.sig_gyro_noise < 1e-2
    # No accel_noise override → field stays None (C++ default leaks through).
    assert res.sig_accel_noise is None
    assert res.resolved_from["imu"] == "custom:overrides-only"


def test_custom_mode_partial_override_preserves_chip_baseline():
    """Custom: override gyro only — accel sigma must still come from chip."""
    cfg = SensorsConfig(
        mode="custom",
        per_phase=_phases_imu_only(),
        noise_multipliers=_unit_mult(),
        imu=ImuConfig(
            chip_ref="bmi088",
            overrides=ImuOverrides(gyro_noise_density_dps_rthz=0.030),
        ),
    )
    res = resolve_sigmas(cfg)
    # Accel sigma must come from BMI088 datasheet (not None, not modified).
    assert res.sig_accel_noise is not None
    # Same accel value as pure-library BMI088.
    cfg_lib = SensorsConfig(
        mode="library",
        per_phase=_phases_imu_only(),
        noise_multipliers=_unit_mult(),
        imu=ImuConfig(chip_ref="bmi088"),
    )
    res_lib = resolve_sigmas(cfg_lib)
    assert res.sig_accel_noise == pytest.approx(res_lib.sig_accel_noise)


def test_custom_mode_imu_faithfulness_overrides_resolve():
    """J-R7.20.3 — new IMU realism knobs should survive resolver pass."""
    cfg = SensorsConfig(
        mode="custom",
        per_phase=_phases_imu_only(),
        noise_multipliers=_unit_mult(),
        imu=ImuConfig(
            chip_ref="bmi088",
            overrides=ImuOverrides(
                accel_scale_factor_x=0.01,
                accel_nonortho_xy=0.002,
                gyro_g_sens_x=1.7e-4,
                accel_bias_drift_per_c=5e-4,
            ),
        ),
    )
    res = resolve_sigmas(cfg)
    assert res.accel_scale_factor_x == pytest.approx(0.01)
    assert res.accel_nonortho_xy == pytest.approx(0.002)
    assert res.gyro_g_sens_x == pytest.approx(1.7e-4 / 9.80665)
    assert res.accel_bias_drift_per_c == pytest.approx(5e-4)


def test_custom_mode_gps_overrides_only():
    """Custom mode with GPS overrides but no chip_ref → overrides-only path."""
    phases = _phases_imu_only()
    # Enable GPS so the schema accepts the GPS slot in custom mode.
    for phase in phases:
        phases[phase]["gps"] = True
    cfg = SensorsConfig(
        mode="custom",
        per_phase=phases,
        noise_multipliers=_unit_mult(),
        imu=ImuConfig(chip_ref="bmi088"),
        gps=GpsConfig(overrides=GpsOverrides(pos_noise_m=3.0, vel_noise_mps=0.2)),
    )
    res = resolve_sigmas(cfg)
    assert res.sig_pos_noise == pytest.approx(3.0)
    assert res.sig_vel_noise == pytest.approx(0.2)
    assert res.resolved_from["gps"] == "custom:overrides-only"


# ---------------------------------------------------------------------------
# 4. resolved_to_multiplier_dict — legacy adapter
# ---------------------------------------------------------------------------


def test_resolved_to_multiplier_dict_ideal_zero():
    cfg = default_sensors()
    res = resolve_sigmas(cfg)
    mult = resolved_to_multiplier_dict(res)
    # All multipliers should be 0.0 (ideal mode forces sigmas to 0).
    assert mult
    for v in mult.values():
        assert v == 0.0


def test_resolved_to_multiplier_dict_library_nonunit():
    cfg = SensorsConfig(
        mode="library",
        per_phase=_phases_imu_only(),
        noise_multipliers=_unit_mult(),
        imu=ImuConfig(chip_ref="bmi088"),
    )
    res = resolve_sigmas(cfg)
    mult = resolved_to_multiplier_dict(res)
    assert "imu_accel" in mult
    assert "imu_gyro" in mult
    assert mult["imu_accel"] > 0
    assert mult["imu_gyro"] > 0
    # BMI088 is noisier than the C++ default (0.001 rad/s vs ~0.004),
    # so the gyro multiplier should be > 1.
    assert mult["imu_gyro"] > 1.0


def test_resolved_to_multiplier_dict_omits_unresolved_fields():
    """Sensors whose chip+override never set a sigma → key absent."""
    cfg = SensorsConfig(
        mode="custom",
        per_phase=_phases_imu_only(),
        noise_multipliers=_unit_mult(),
        imu=ImuConfig(overrides=ImuOverrides(gyro_noise_density_dps_rthz=0.020)),
    )
    res = resolve_sigmas(cfg)
    mult = resolved_to_multiplier_dict(res)
    # Only gyro got an override → no imu_accel / gps_* / mag entries.
    assert "imu_gyro" in mult
    assert "imu_accel" not in mult
    assert "gps_pos" not in mult
    assert "gps_vel" not in mult
    assert "mag" not in mult


# ---------------------------------------------------------------------------
# 5. Diagnostic tracking for baro (chip-ref source recorded in resolved_from)
# ---------------------------------------------------------------------------


def test_baro_chip_ref_tracked_in_resolved_from():
    cfg = SensorsConfig(
        mode="library",
        per_phase=_all_active_phases(),
        noise_multipliers=_unit_mult(),
        imu=ImuConfig(chip_ref="bmi088"),
        baro=BaroConfig(chip_ref="bmp388"),
        mag=MagConfig(chip_ref="bmm150"),
        gps=GpsConfig(chip_ref="ublox-zed-f9p"),
    )
    res = resolve_sigmas(cfg)
    assert res.resolved_from["baro"] == "library:bmp388"


# ---------------------------------------------------------------------------
# 7. Zarchan Ch.4 white-noise discretisation — σ = √(F/h) = density/√dt
#
# Regression guard for the bandwidth→sample-rate fix. The IMU white-noise
# sigma must scale as density/√dt (NOT density·√bandwidth). The PSD
# (σ²·dt) must be invariant to the integration step. A revert to the old
# dt-independent (bandwidth) conversion makes σ constant ⇒ σ²·dt scales
# linearly with dt ⇒ these tests fail.
# ---------------------------------------------------------------------------


def test_imu_noise_uses_sample_rate_not_bandwidth():
    """Per-step gyro sigma must equal density/√dt, not density·√bandwidth."""
    cfg = SensorsConfig(
        mode="library",
        per_phase=_phases_imu_only(),
        noise_multipliers=_unit_mult(),
        imu=ImuConfig(chip_ref="bmi088"),
    )
    dt = 0.01
    res = resolve_sigmas(cfg, dt)
    expected = 0.014 * math.sqrt(1.0 / dt) * 0.017453292519943295
    assert res.sig_gyro_noise == pytest.approx(expected, rel=1e-9)
    # The old (wrong) bandwidth-based value (0.014·√280·π/180) must NOT match.
    wrong_bandwidth = 0.014 * math.sqrt(280.0) * 0.017453292519943295
    assert res.sig_gyro_noise != pytest.approx(wrong_bandwidth, rel=0.01)


def test_imu_noise_psd_invariant_across_dt():
    """Core Zarchan Ch.4 property: σ²·dt (the injected PSD) is dt-invariant."""
    cfg = SensorsConfig(
        mode="library",
        per_phase=_phases_imu_only(),
        noise_multipliers=_unit_mult(),
        imu=ImuConfig(chip_ref="bmi088"),
    )
    res_a = resolve_sigmas(cfg, 0.01)
    res_b = resolve_sigmas(cfg, 0.001)
    # σ scales as 1/√dt → 10× smaller dt ⇒ √10× larger sigma.
    assert res_b.sig_gyro_noise == pytest.approx(
        res_a.sig_gyro_noise * math.sqrt(10.0), rel=1e-9
    )
    assert res_b.sig_accel_noise == pytest.approx(
        res_a.sig_accel_noise * math.sqrt(10.0), rel=1e-9
    )
    # Effective PSD invariant across dt: σ²·dt equal.
    psd_a = res_a.sig_gyro_noise ** 2 * 0.01
    psd_b = res_b.sig_gyro_noise ** 2 * 0.001
    assert psd_b == pytest.approx(psd_a, rel=1e-9)


def test_imu_bias_not_scaled_by_dt():
    """Bias is a static DC offset (not white noise) — dt-independent."""
    cfg = SensorsConfig(
        mode="library",
        per_phase=_phases_imu_only(),
        noise_multipliers=_unit_mult(),
        imu=ImuConfig(chip_ref="bmi088"),
    )
    res_a = resolve_sigmas(cfg, 0.01)
    res_b = resolve_sigmas(cfg, 0.001)
    assert res_a.sig_gyro_bias_x == pytest.approx(res_b.sig_gyro_bias_x)
    assert res_a.sig_accel_bias_x == pytest.approx(res_b.sig_accel_bias_x)


def test_overrides_noise_uses_sample_rate_not_bandwidth():
    """Override path applies the same σ = density/√dt discretisation."""
    cfg = SensorsConfig(
        mode="custom",
        per_phase=_phases_imu_only(),
        noise_multipliers=_unit_mult(),
        imu=ImuConfig(overrides=ImuOverrides(gyro_noise_density_dps_rthz=0.020)),
    )
    res_a = resolve_sigmas(cfg, 0.01)
    res_b = resolve_sigmas(cfg, 0.0025)  # 4× faster sampling ⇒ √4 = 2× sigma
    assert res_b.sig_gyro_noise == pytest.approx(
        res_a.sig_gyro_noise * 2.0, rel=1e-9
    )


def test_resolve_sigmas_rejects_nonpositive_dt():
    """Rule #13 fail-loud: dt ≤ 0 must raise, never silently default."""
    cfg = SensorsConfig(
        mode="library",
        per_phase=_phases_imu_only(),
        noise_multipliers=_unit_mult(),
        imu=ImuConfig(chip_ref="bmi088"),
    )
    with pytest.raises(ValueError):
        resolve_sigmas(cfg, 0.0)
    with pytest.raises(ValueError):
        resolve_sigmas(cfg, -0.01)


# ---------------------------------------------------------------------------
# 6. Factory wiring — build_noisy_truth_config_from_sensors_config
# ---------------------------------------------------------------------------

# These tests require the C++ pybind binding for m13_py.gnc (loaded as a
# sub-module attribute, not a top-level package).
try:
    import m13_py as _m13_py  # noqa: E402

    _m13_py.gnc.NoisyTruthConfig()
    _has_gnc_binding = True
except (ImportError, AttributeError):
    _has_gnc_binding = False

pytestmark_factory = pytest.mark.skipif(
    not _has_gnc_binding,
    reason="m13_py.gnc C++ binding unavailable",
)


@pytestmark_factory
def test_factory_build_from_ideal():
    from m13_py.server.gnc_factories import (
        build_noisy_truth_config_from_sensors_config,
    )
    cfg = default_sensors()
    nt_cfg = build_noisy_truth_config_from_sensors_config(cfg)
    assert nt_cfg.sig_gyro_noise == 0.0
    assert nt_cfg.sig_accel_noise == 0.0
    assert nt_cfg.sig_pos_noise == 0.0
    assert nt_cfg.sig_vel_noise == 0.0
    assert nt_cfg.sig_quat_noise == 0.0


@pytestmark_factory
def test_factory_build_from_library_bmi088():
    from m13_py.server.gnc_factories import (
        build_noisy_truth_config_from_sensors_config,
    )
    cfg = SensorsConfig(
        mode="library",
        per_phase=_phases_imu_only(),
        noise_multipliers=_unit_mult(),
        imu=ImuConfig(chip_ref="bmi088"),
    )
    nt_cfg = build_noisy_truth_config_from_sensors_config(cfg)
    # Library-derived sigmas replace the C++ defaults (0.001 / 0.02).
    assert nt_cfg.sig_gyro_noise > 0
    assert nt_cfg.sig_gyro_noise != pytest.approx(0.001, rel=0.01)
    assert nt_cfg.sig_accel_noise != pytest.approx(0.02, rel=0.01)
    # Pos/vel/quat unspecified → C++ defaults remain.
    assert nt_cfg.sig_pos_noise == pytest.approx(1.0)
    assert nt_cfg.sig_vel_noise == pytest.approx(0.1)


@pytestmark_factory
def test_factory_applies_surface_multipliers_to_physical_sensor_config():
    """Rule #99: the runner's attached IIMU must consume the Page 3.1 scale."""
    from m13_py.server.gnc_factories import (
        build_noisy_truth_config_from_sensors_config,
    )
    base_cfg = SensorsConfig(
        mode="library",
        per_phase=_phases_imu_only(),
        noise_multipliers=_unit_mult(),
        imu=ImuConfig(chip_ref="bmi088"),
        gps=GpsConfig(chip_ref="ublox-zed-f9p"),
        mag=MagConfig(chip_ref="bmm150"),
    )
    stressed_cfg = base_cfg.model_copy(update={
        "noise_multipliers": {"imu": 8.0, "gps": 5.0, "baro": 1.0, "mag": 3.0},
    })
    base = build_noisy_truth_config_from_sensors_config(base_cfg)
    stressed = build_noisy_truth_config_from_sensors_config(stressed_cfg)
    assert stressed.sig_accel_noise == pytest.approx(base.sig_accel_noise * 8.0)
    assert stressed.sig_gyro_noise == pytest.approx(base.sig_gyro_noise * 8.0)
    assert stressed.sig_pos_noise == pytest.approx(base.sig_pos_noise * 5.0)
    assert stressed.sig_vel_noise == pytest.approx(base.sig_vel_noise * 5.0)
    assert stressed.sig_quat_noise == pytest.approx(base.sig_quat_noise * 3.0)


@pytestmark_factory
def test_factory_build_from_custom_overrides_only():
    from m13_py.server.gnc_factories import (
        build_noisy_truth_config_from_sensors_config,
    )
    cfg = SensorsConfig(
        mode="custom",
        per_phase=_phases_imu_only(),
        noise_multipliers=_unit_mult(),
        imu=ImuConfig(
            overrides=ImuOverrides(
                gyro_noise_density_dps_rthz=0.025,
                accel_noise_density_ug_rthz=200.0,
            )
        ),
    )
    nt_cfg = build_noisy_truth_config_from_sensors_config(cfg)
    # Overridden fields replace defaults; non-overridden bias fields stay
    # at their C++ defaults.
    assert nt_cfg.sig_gyro_noise > 0
    assert nt_cfg.sig_accel_noise > 0
    # Bias fields untouched (override didn't set them).
    assert nt_cfg.sig_accel_bias_x == pytest.approx(0.05)
    assert nt_cfg.sig_gyro_bias_x == pytest.approx(0.002)


@pytestmark_factory
def test_factory_build_from_custom_faithfulness_overrides():
    """J-R7.20.3 — resolver/factory wires new realism fields to pybind cfg."""
    from m13_py.server.gnc_factories import (
        build_noisy_truth_config_from_sensors_config,
    )
    cfg = SensorsConfig(
        mode="custom",
        per_phase=_phases_imu_only(),
        noise_multipliers=_unit_mult(),
        imu=ImuConfig(
            chip_ref="bmi088",
            overrides=ImuOverrides(
                accel_scale_factor_x=0.015,
                accel_scale_factor_y=-0.01,
                gyro_nonortho_xz=0.003,
                gyro_g_sens_y=2.0e-4,
                gyro_bias_drift_per_c=8.0e-4,
            ),
        ),
    )
    nt_cfg = build_noisy_truth_config_from_sensors_config(cfg)
    assert nt_cfg.accel_scale_factor_x == pytest.approx(0.015)
    assert nt_cfg.accel_scale_factor_y == pytest.approx(-0.01)
    assert nt_cfg.gyro_nonortho_xz == pytest.approx(0.003)
    assert nt_cfg.gyro_g_sens_y == pytest.approx(2.0e-4 / 9.80665)
    assert nt_cfg.gyro_bias_drift_per_c == pytest.approx(8.0e-4)


@pytestmark_factory
def test_factory_psd_invariant_across_dt():
    """End-to-end: NoisyTruthConfig white-noise sigmas scale as 1/√dt.

    Wire-level guard (Zarchan Ch.4) through the actual C++ NoisyTruthConfig
    the runner consumes — not just the Python ResolvedSigmas dataclass.
    """
    from m13_py.server.gnc_factories import (
        build_noisy_truth_config_from_sensors_config,
    )
    cfg = SensorsConfig(
        mode="library",
        per_phase=_phases_imu_only(),
        noise_multipliers=_unit_mult(),
        imu=ImuConfig(chip_ref="bmi088"),
    )
    nt_a = build_noisy_truth_config_from_sensors_config(cfg, dt_s=0.01)
    nt_b = build_noisy_truth_config_from_sensors_config(cfg, dt_s=0.001)
    # 10× smaller dt ⇒ √10× larger per-step sigma (PSD held constant).
    assert nt_b.sig_gyro_noise == pytest.approx(
        nt_a.sig_gyro_noise * math.sqrt(10.0), rel=1e-6
    )
    assert nt_b.sig_accel_noise == pytest.approx(
        nt_a.sig_accel_noise * math.sqrt(10.0), rel=1e-6
    )
    # Bias (static DC offset) must NOT change with dt.
    assert nt_a.sig_gyro_bias_x == pytest.approx(nt_b.sig_gyro_bias_x)


# ---------------------------------------------------------------------------
# C1 fix (J-R7.50) — GPS fix cadence flows from the chip / override so the
# injected GPS noise energy is dt-independent (Zarchan Ch.4 Noise Analysis).
# ---------------------------------------------------------------------------


def test_gps_update_rate_flows_from_chip():
    """Library mode: the chip ``update_rate_hz`` reaches ResolvedSigmas so the
    sim rate-gates GPS at the real sensor cadence (not every tick)."""
    cfg = SensorsConfig(
        mode="library",
        per_phase=_all_active_phases(),
        noise_multipliers=_unit_mult(),
        imu=ImuConfig(chip_ref="bmi088"),
        baro=BaroConfig(chip_ref="bmp388"),
        mag=MagConfig(chip_ref="bmm150"),
        gps=GpsConfig(chip_ref="ublox-zed-f9p"),
    )
    res = resolve_sigmas(cfg)
    # u-blox ZED-F9P = 10 Hz (sensor_library.yaml). Was silently dropped before
    # the fix → GPS fired every tick → noise energy scaled with dt.
    assert res.gps_update_hz == pytest.approx(10.0)


def test_gps_update_rate_override():
    """Custom mode: the GPS ``update_rate_hz`` override reaches the resolver."""
    phases = _phases_imu_only()
    for phase in phases:
        phases[phase]["gps"] = True
    cfg = SensorsConfig(
        mode="custom",
        per_phase=phases,
        noise_multipliers=_unit_mult(),
        imu=ImuConfig(chip_ref="bmi088"),
        gps=GpsConfig(
            chip_ref="ublox-zed-f9p",
            overrides=GpsOverrides(update_rate_hz=5.0),
        ),
    )
    res = resolve_sigmas(cfg)
    # Override (5 Hz) wins over the chip default (10 Hz).
    assert res.gps_update_hz == pytest.approx(5.0)


def test_gps_update_rate_override_rejects_nonpositive():
    """Zarchan Ch.4: gps_update_hz=0 makes the GPS fire EVERY tick, so the
    injected measurement-noise energy scales with the sim dt (the C1 hazard
    documented in navigation.hpp). The wire guards against it at PARSE time —
    ``GpsOverrides.update_rate_hz`` is ``Field(gt=0)``, so 0 / negative raise
    a ValidationError (HTTP 422) rather than silently reaching the rate gate.
    This locks the only operator-reachable path to the dt-dependent regime.
    """
    from pydantic import ValidationError

    for bad in (0.0, -1.0):
        with pytest.raises(ValidationError):
            GpsOverrides(update_rate_hz=bad)


def test_gps_update_rate_none_when_no_gps_slot():
    """No GPS slot → gps_update_hz stays None → C++ default (10 Hz) untouched.

    The None sentinel means "do not override the C++ default", NOT 0.0
    (which would be every-tick = the C1 bug).
    """
    cfg = SensorsConfig(
        mode="library",
        per_phase=_phases_imu_only(),
        noise_multipliers=_unit_mult(),
        imu=ImuConfig(chip_ref="bmi088"),
    )
    res = resolve_sigmas(cfg)
    assert res.gps_update_hz is None


# ---------------------------------------------------------------------------
# F10 (2026-07-13, Rule #108) — raw baro pressure sigma (Pa) surfaces on the
# resolver and reaches the EKF wrapper's baro_sigma_pa, so the Pa→m conversion
# happens in C++ at the CURRENT altitude (σ_h = σ_P/(ρ(h)·g0)) instead of the
# frozen sea-level gradient (ρ0·g0 ≈ 12.01 Pa/m — understates σ_h ~13.8×
# at 20 km).
# ---------------------------------------------------------------------------


def _baro_library_cfg():
    return SensorsConfig(
        mode="library",
        per_phase=_all_active_phases(),
        noise_multipliers=_unit_mult(),
        imu=ImuConfig(chip_ref="bmi088"),
        baro=BaroConfig(chip_ref="bmp388"),
        mag=MagConfig(chip_ref="bmm150"),
        gps=GpsConfig(chip_ref="ublox-zed-f9p"),
    )


def test_baro_raw_pa_sigma_surfaces_on_resolver_f10():
    """Library mode: the chip's noise_rms_pa reaches ResolvedSigmas verbatim,
    and sig_baro_noise_m keeps the sea-level conversion for back-compat."""
    res = resolve_sigmas(_baro_library_cfg())
    assert res.sig_baro_noise_pa is not None
    assert res.sig_baro_noise_pa > 0.0
    # Consistency: the sea-level meter value is exactly σ_P / (ρ0·g0).
    assert res.sig_baro_noise_m == pytest.approx(
        res.sig_baro_noise_pa / (1.225 * 9.80665), rel=1e-12
    )


def test_baro_pa_sigma_none_in_ideal_mode_f10():
    """Ideal mode → no baro chip → sig_baro_noise_pa stays None → the C++
    default (baro_sigma_pa = 0) keeps the legacy path bit-exact (Rule #20)."""
    res = resolve_sigmas(default_sensors())
    assert res.sig_baro_noise_pa is None


def test_baro_pa_sigma_forwarded_to_nav_config_f10():
    """Factory wire: resolved.sig_baro_noise_pa → cfg.baro_sigma_pa."""
    from m13_py.server.gnc_factories import _apply_ekf_wire_sigmas

    class _FakeCfg:
        baro_sigma_m = 1.0
        baro_sigma_pa = 0.0
        imu_accel_noise = 0.0
        imu_gyro_noise = 0.0
        gps_pos_sigma_m = 1.0
        gps_vel_sigma_m_s = 0.1
        gps_update_hz = 10.0

    cfg = _FakeCfg()
    _apply_ekf_wire_sigmas(cfg, _baro_library_cfg(), None, 0.01, has_mag=False)
    res = resolve_sigmas(_baro_library_cfg(), 0.01)
    assert cfg.baro_sigma_pa == pytest.approx(res.sig_baro_noise_pa)
    assert cfg.baro_sigma_m == pytest.approx(res.sig_baro_noise_m)


@pytestmark_factory
def test_factory_gps_rate_reaches_noisy_config():
    """Wire-level (Rule #14/#31): the chip GPS cadence reaches the actual C++
    NoisyTruthConfig the runner consumes — not just the Python dataclass."""
    from m13_py.server.gnc_factories import (
        build_noisy_truth_config_from_sensors_config,
    )
    phases = _phases_imu_only()
    for phase in phases:
        phases[phase]["gps"] = True
    cfg = SensorsConfig(
        mode="library",
        per_phase=phases,
        noise_multipliers=_unit_mult(),
        imu=ImuConfig(chip_ref="bmi088"),
        gps=GpsConfig(chip_ref="ublox-zed-f9p"),
    )
    nt_cfg = build_noisy_truth_config_from_sensors_config(cfg)
    assert nt_cfg.gps_update_hz == pytest.approx(10.0)


@pytestmark_factory
def test_custom_imu_signal_chain_reaches_native_config():
    from m13_py.server.gnc_factories import (
        build_noisy_truth_config_from_sensors_config,
    )

    cfg = SensorsConfig(
        mode="custom",
        per_phase=_phases_imu_only(),
        noise_multipliers=_unit_mult(),
        imu=ImuConfig(
            chip_ref="bmi088",
            overrides=ImuOverrides(
                bandwidth_hz=35.0,
                update_rate_hz=50.0,
                accel_dynamic_range_g=4.0,
                gyro_dynamic_range_dps=125.0,
            ),
        ),
    )
    native = build_noisy_truth_config_from_sensors_config(cfg)
    assert native.imu_bandwidth_hz == pytest.approx(35.0)
    assert native.imu_update_hz == pytest.approx(50.0)
    assert native.imu_accel_limit_m_s2 == pytest.approx(4.0 * 9.80665)
    assert native.imu_gyro_limit_rad_s == pytest.approx(math.radians(125.0))


@pytestmark_factory
def test_default_noisy_config_gps_rate_is_physical():
    """C1 fix: the bare C++ default cadence is a real GNSS rate (10 Hz), not
    0.0 (every tick). The live ``nav="noisy"`` path builds a default config, so
    this default is what makes that path dt-independent (Zarchan Ch.4)."""
    nt_cfg = _m13_py.gnc.NoisyTruthConfig()
    assert nt_cfg.gps_update_hz == pytest.approx(10.0)
    assert nt_cfg.gps_update_hz > 0.0
