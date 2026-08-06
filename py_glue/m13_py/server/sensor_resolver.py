"""Sensor Resolver (J-R7.9.1) — translates SensorsConfig (UI authoring) into
absolute per-sensor sigmas suitable for ``NoisyTruthConfig`` in C++.

Layer between:
  * UI authoring (SensorsConfig: mode + chip_refs + overrides + per-phase matrix)
  * Sensor library (sensor_library.yaml: datasheet values for known chips)
  * C++ NoisyTruthConfig (flat sigma fields: sig_accel_noise, sig_gyro_noise, ...)

Resolution algorithm:
  1. If mode == 'ideal':
       Return all-zero sigmas (force ground-truth feedthrough).
  2. If mode == 'library':
       Load chip spec from library for each non-None slot.
       Map datasheet units → NoisyTruthConfig units.
  3. If mode == 'custom':
       Resolve as 'library' (if chip_ref present) OR use C++ defaults baseline.
       Apply overrides field-by-field (None means "use baseline").

Then the resulting per-sensor sigmas are still multiplied by
``noise_multipliers`` (the legacy stress slider) so the UI's per-sensor
1.0-to-10x slider continues to work in every mode (Rule #16 — no UI
field silently ignored).

@req SR-SNS-RESOLVER-001 (DAL B)
@req SR-SNS-LIBRARY-001
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, Optional

from .gnc_config import SensorsConfig

# Optional dependency on sensor_library (Agent 1's domain).
# Use lazy import to keep this module loadable even if sensor_library
# is not yet present (graceful degradation in tests).
try:
    from . import sensor_library as _lib  # type: ignore
    _HAS_LIBRARY = True
except ImportError:
    _HAS_LIBRARY = False


@dataclass
class ResolvedSigmas:
    """Absolute sigmas ready to be applied to NoisyTruthConfig.

    None means "use NoisyTruthConfig C++ default unchanged".
    A numeric value REPLACES the default.
    """

    sig_accel_noise: Optional[float] = None
    sig_gyro_noise: Optional[float] = None
    sig_accel_bias_x: Optional[float] = None
    sig_accel_bias_y: Optional[float] = None
    sig_accel_bias_z: Optional[float] = None
    sig_gyro_bias_x: Optional[float] = None
    sig_gyro_bias_y: Optional[float] = None
    sig_gyro_bias_z: Optional[float] = None
    sig_pos_noise: Optional[float] = None
    sig_vel_noise: Optional[float] = None
    # GPS fix cadence (Hz). None → keep the C++ NoisyTruthConfig default
    # (10 Hz). Drives rate gating so the injected GPS noise energy is
    # invariant to the simulator step dt (Zarchan Ch.4 — see
    # _convert_gps_chip_to_sigmas). 0.0 = every tick (no gating).
    gps_update_hz: Optional[float] = None
    sig_quat_noise: Optional[float] = None
    # J-NAV-MAG-15 — magnetometer fusion wiring in DATASHEET units. The EKF
    # wrappers (EKF15 + EKF22) consume the mag in nT (``mag_sigma_nt``) at the
    # chip's update cadence (``mag_update_hz``); ``sig_quat_noise`` above stays
    # the legacy rad-equivalent proxy for the noisy backend. None ⇒ mag fusion
    # stays disabled in the EKF wrapper (bit-exact legacy).
    sig_mag_noise_nt: Optional[float] = None
    mag_update_hz: Optional[float] = None
    # J-R7.SENSOR-PHASE-BARO — Kalman altitude-measurement sigma (m) derived
    # from the selected baro chip's pressure noise (Pa). The EKF (EKF15/EKF22/
    # UKF15/CKF15) is what fuses baro; NoisyTruthConfig has no baro channel, so
    # this drives the EKF wrapper's ``baro_sigma_m`` (both the injected baro
    # noise AND the measurement R). None ⇒ EKF default (bit-exact).
    sig_baro_noise_m: Optional[float] = None
    # F10 (2026-07-13, Rule #108) — raw baro chip pressure noise (Pa),
    # forwarded verbatim to the EKF wrapper's ``baro_sigma_pa`` so the
    # Pa→m conversion happens IN C++ at the current altitude
    # (σ_h = σ_P/(ρ(h)·g0), ρ(h) from the US-Std-1976 SSOT table).
    # ``sig_baro_noise_m`` above keeps the sea-level conversion for
    # display/back-compat only.
    sig_baro_noise_pa: Optional[float] = None
    accel_scale_factor_x: Optional[float] = None
    accel_scale_factor_y: Optional[float] = None
    accel_scale_factor_z: Optional[float] = None
    gyro_scale_factor_x: Optional[float] = None
    gyro_scale_factor_y: Optional[float] = None
    gyro_scale_factor_z: Optional[float] = None
    accel_nonortho_xy: Optional[float] = None
    accel_nonortho_xz: Optional[float] = None
    accel_nonortho_yz: Optional[float] = None
    gyro_nonortho_xy: Optional[float] = None
    gyro_nonortho_xz: Optional[float] = None
    gyro_nonortho_yz: Optional[float] = None
    gyro_g_sens_x: Optional[float] = None
    gyro_g_sens_y: Optional[float] = None
    gyro_g_sens_z: Optional[float] = None
    accel_bias_drift_per_c: Optional[float] = None
    gyro_bias_drift_per_c: Optional[float] = None
    # J-R7.65 — bias random-walk densities (Zarchan Ch.4). None → static bias.
    gyro_bias_rw_density: Optional[float] = None
    accel_bias_rw_density: Optional[float] = None
    # IMU signal-chain fidelity. Limits are expressed in the C++ model's SI
    # units; update rate and bandwidth remain Hz.
    imu_bandwidth_hz: Optional[float] = None
    imu_update_hz: Optional[float] = None
    imu_accel_limit_m_s2: Optional[float] = None
    imu_gyro_limit_rad_s: Optional[float] = None
    # J-SENSOR-CALIB-WIRE — GPS antenna lever-arm (body-frame m). None →
    # keep C++ default (0,0,0 = antenna at CG). Consumed at runtime by the
    # lever-arm-aware GPS sample in NoisyTruthNavigation::update.
    gps_lever_arm_x_m: Optional[float] = None
    gps_lever_arm_y_m: Optional[float] = None
    gps_lever_arm_z_m: Optional[float] = None
    # J-SENSOR-CALIB-WIRE — GPS measurement latency (s). None → 0 (no lag).
    # The reported fix lags the truth position by v·τ (first-order delay).
    gps_latency_s: Optional[float] = None
    # J-SENSOR-CALIB-WIRE — magnetometer soft-iron 3x3 (row-major,
    # dimensionless). None → identity (no distortion). Folded into the mag
    # heading error consumed by NoisyTruthNavigation::update.
    mag_soft_iron_xx: Optional[float] = None
    mag_soft_iron_xy: Optional[float] = None
    mag_soft_iron_xz: Optional[float] = None
    mag_soft_iron_yx: Optional[float] = None
    mag_soft_iron_yy: Optional[float] = None
    mag_soft_iron_yz: Optional[float] = None
    mag_soft_iron_zx: Optional[float] = None
    mag_soft_iron_zy: Optional[float] = None
    mag_soft_iron_zz: Optional[float] = None
    # J-SENSOR-CALIB-WIRE — magnetometer hard-iron body-frame bias (nT).
    # None → 0 (no bias).
    mag_hard_iron_x_nt: Optional[float] = None
    mag_hard_iron_y_nt: Optional[float] = None
    mag_hard_iron_z_nt: Optional[float] = None
    resolved_from: Dict[str, str] = field(default_factory=dict)
    """Map sensor_kind → resolution source: 'ideal' | 'library:bmi088' |
    'custom:bmi088+overrides' | 'custom:overrides-only' | 'default'."""


# Datasheet unit conversions to NoisyTruthConfig sigma units.

_DPS_TO_RAD_PER_S = 0.017453292519943295  # π/180
_DPH_TO_RAD_PER_S = _DPS_TO_RAD_PER_S / 3600.0
_MG_TO_M_PER_S2 = 9.80665e-3  # 1 mg = 9.80665e-3 m/s²
_G_TO_M_PER_S2 = 9.80665
_NT_TO_RAD = 1e-9 * 50000.0  # ≈ 50 µT earth field; 1° heading per ~870 nT
# Sea-level barometric gradient dP/dh = ρ₀·g₀ (US Standard Atmosphere 1976 sea
# level: ρ₀ = 1.225 kg/m³, g₀ = 9.80665 m/s²) ≈ 12.01 Pa/m. Converts a baro
# chip's pressure noise (Pa) to an altitude-measurement sigma (m): σ_h = σ_P/(ρ₀g₀).
#
# F10 (2026-07-13, Rule #108): this SEA-LEVEL conversion is display/back-compat
# only (``sig_baro_noise_m``). It understates the altitude sigma ~13.8× at
# 20 km where the true gradient is ρ(20km)·g₀ ≈ 0.87 Pa/m. The altitude-true
# conversion now lives in C++ (navigation.cpp::baro_altitude_sigma_m), fed by
# ``sig_baro_noise_pa`` → ``cfg.baro_sigma_pa``.
_PA_PER_M_SEA_LEVEL = 1.225 * 9.80665  # ≈ 12.0131 Pa/m


def _convert_imu_chip_to_sigmas(chip, dt_s: float) -> Dict[str, float]:
    """Map ImuSpec datasheet fields → NoisyTruthConfig per-step sigma units.

    White-noise discretisation (Zarchan, *Tactical and Strategic Missile
    Guidance*, Ch.4, Listing 4.4). A continuous white process of amplitude
    spectral density ``N`` [units/√Hz] injected once per integration step
    ``h`` produces a per-step standard deviation::

        σ_step = N · √(1/h) = N / √dt        (σ = √(F/h),  F = N²)

    so the effective injected PSD ``σ_step² · dt`` equals ``N²``
    independently of the integration step. The IMU corruption model is
    sampled once per simulator tick (``ClosedLoopRunner`` feeds the
    simulated IMU at the integration rate), so the sample interval ``h``
    is the simulator step ``dt_s`` (= ``1 / sample_rate_hz``).

    The previous implementation multiplied by ``√bandwidth_hz`` (the
    chip's analog filter bandwidth), which is the wrong quantity: it gives
    a dt-independent sigma, so the modelled noise PSD silently scaled with
    the integration step. The chip ``bandwidth_hz`` field stays in the
    library (datasheet/UI) but no longer drives the noise conversion.

    Conversions:
      * gyro noise:  density (dps/√Hz) / √dt → rad/s per step.
      * accel noise: density (µg/√Hz)  / √dt × 9.80665 m/s² per g → m/s² per step.
      * gyro bias:   bias_stability_dph converted from degree/hour to rad/s and
                     applied to each axis as a static per-realisation offset.
      * accel bias:  bias_stability_mg applied to each axis (static DC offset).
    """
    # √(sample rate) = √(1/dt) — Zarchan σ = √(F/h), h = dt_s.
    sqrt_fs = (1.0 / dt_s) ** 0.5
    sig_gyro = float(chip.gyro_noise_density_dps_rthz) * sqrt_fs * _DPS_TO_RAD_PER_S
    sig_accel = float(chip.accel_noise_density_ug_rthz) * 1e-6 * _G_TO_M_PER_S2 * sqrt_fs
    gyro_bias_rad = float(chip.gyro_bias_stability_dph) * _DPH_TO_RAD_PER_S
    accel_bias_ms2 = float(chip.accel_bias_stability_mg) * _MG_TO_M_PER_S2
    return {
        "sig_gyro_noise": sig_gyro,
        "sig_accel_noise": sig_accel,
        "sig_gyro_bias_x": gyro_bias_rad,
        "sig_gyro_bias_y": gyro_bias_rad,
        "sig_gyro_bias_z": gyro_bias_rad,
        "sig_accel_bias_x": accel_bias_ms2,
        "sig_accel_bias_y": accel_bias_ms2,
        "sig_accel_bias_z": accel_bias_ms2,
        "imu_bandwidth_hz": float(chip.bandwidth_hz),
        "imu_update_hz": float(chip.update_rate_hz),
        "imu_accel_limit_m_s2": float(chip.accel_dynamic_range_g) * _G_TO_M_PER_S2,
        "imu_gyro_limit_rad_s": float(chip.gyro_dynamic_range_dps) * _DPS_TO_RAD_PER_S,
    }


def _convert_gps_chip_to_sigmas(chip) -> Dict[str, float]:
    """Map GpsSpec datasheet fields → NoisyTruthConfig GPS units.

    Unlike the IMU white noise (which is a continuous spectral density and so
    must be discretised σ = density/√dt, Zarchan Ch.4 Listing 4.4), the GPS
    pos/vel noise is a *per-fix* error (the receiver already low-pass filters
    internally), so it maps 1:1 to the per-sample sigma and is NOT scaled by
    dt. What IS dt-relevant is the *cadence*: a real receiver emits a fix at
    ``update_rate_hz`` (10 Hz for the BOM u-blox ZED-F9P), not once per
    integration step. Carrying ``gps_update_hz`` through to the rate gate keeps
    the injected GPS noise ENERGY invariant to the simulator step (Zarchan Ch.4
    — a fix re-drawn every tick would inject 100× the noise at dt=1 ms vs a
    10 Hz sensor). @req SR-SNS-RESOLVER-001
    """
    return {
        "sig_pos_noise": float(chip.pos_noise_m),
        "sig_vel_noise": float(chip.vel_noise_mps),
        "gps_update_hz": float(chip.update_rate_hz),
        # J-SENSOR-CALIB-WIRE — datasheet fix latency (ms → s). The receiver
        # reports a position aged by the acquisition/filter delay; the sim
        # models it as a v·τ position lag. Absent/zero ⇒ no lag (bit-exact).
        "gps_latency_s": float(getattr(chip, "latency_ms", 0.0) or 0.0) / 1000.0,
    }


def _convert_mag_chip_to_sigmas(chip) -> Dict[str, float]:
    return {
        "sig_quat_noise": float(chip.noise_rms_nt) * _NT_TO_RAD,
        # J-NAV-MAG-15 — datasheet-unit wiring for the EKF mag fusion: the
        # noise stays in nT (the MagMeas/R unit) and the chip's update rate
        # drives the wrapper's rate gate. The rad proxy above remains for the
        # noisy backend's quaternion-noise channel (legacy stand-in).
        "sig_mag_noise_nt": float(chip.noise_rms_nt),
        "mag_update_hz": float(chip.update_rate_hz),
    }


def _apply_imu_overrides(
    base: Dict[str, float],
    overrides,  # ImuOverrides
    dt_s: float,
) -> Dict[str, float]:
    """Layer overrides on top of base sigmas (None fields fall through).

    Noise-density overrides use the same σ = density/√dt discretisation as
    :func:`_convert_imu_chip_to_sigmas` (Zarchan Ch.4 σ=√(F/h)).
    """
    out = dict(base)
    if overrides is None:
        return out
    # √(sample rate) = √(1/dt) — matches the library-chip conversion above.
    sqrt_fs = (1.0 / dt_s) ** 0.5
    if overrides.gyro_noise_density_dps_rthz is not None:
        out["sig_gyro_noise"] = (
            float(overrides.gyro_noise_density_dps_rthz)
            * sqrt_fs
            * _DPS_TO_RAD_PER_S
        )
    if overrides.accel_noise_density_ug_rthz is not None:
        out["sig_accel_noise"] = (
            float(overrides.accel_noise_density_ug_rthz)
            * 1e-6
            * _G_TO_M_PER_S2
            * sqrt_fs
        )
    if overrides.gyro_bias_stability_dph is not None:
        bias_rad = float(overrides.gyro_bias_stability_dph) * _DPH_TO_RAD_PER_S
        out["sig_gyro_bias_x"] = bias_rad
        out["sig_gyro_bias_y"] = bias_rad
        out["sig_gyro_bias_z"] = bias_rad
    if overrides.accel_bias_stability_mg is not None:
        bias_ms2 = float(overrides.accel_bias_stability_mg) * _MG_TO_M_PER_S2
        out["sig_accel_bias_x"] = bias_ms2
        out["sig_accel_bias_y"] = bias_ms2
        out["sig_accel_bias_z"] = bias_ms2
    if overrides.bandwidth_hz is not None:
        out["imu_bandwidth_hz"] = float(overrides.bandwidth_hz)
    if overrides.update_rate_hz is not None:
        out["imu_update_hz"] = float(overrides.update_rate_hz)
    if overrides.accel_dynamic_range_g is not None:
        out["imu_accel_limit_m_s2"] = (
            float(overrides.accel_dynamic_range_g) * _G_TO_M_PER_S2
        )
    if overrides.gyro_dynamic_range_dps is not None:
        out["imu_gyro_limit_rad_s"] = (
            float(overrides.gyro_dynamic_range_dps) * _DPS_TO_RAD_PER_S
        )
    if overrides.accel_scale_factor_x is not None:
        out["accel_scale_factor_x"] = float(overrides.accel_scale_factor_x)
    if overrides.accel_scale_factor_y is not None:
        out["accel_scale_factor_y"] = float(overrides.accel_scale_factor_y)
    if overrides.accel_scale_factor_z is not None:
        out["accel_scale_factor_z"] = float(overrides.accel_scale_factor_z)
    if overrides.gyro_scale_factor_x is not None:
        out["gyro_scale_factor_x"] = float(overrides.gyro_scale_factor_x)
    if overrides.gyro_scale_factor_y is not None:
        out["gyro_scale_factor_y"] = float(overrides.gyro_scale_factor_y)
    if overrides.gyro_scale_factor_z is not None:
        out["gyro_scale_factor_z"] = float(overrides.gyro_scale_factor_z)
    if overrides.accel_nonortho_xy is not None:
        out["accel_nonortho_xy"] = float(overrides.accel_nonortho_xy)
    if overrides.accel_nonortho_xz is not None:
        out["accel_nonortho_xz"] = float(overrides.accel_nonortho_xz)
    if overrides.accel_nonortho_yz is not None:
        out["accel_nonortho_yz"] = float(overrides.accel_nonortho_yz)
    if overrides.gyro_nonortho_xy is not None:
        out["gyro_nonortho_xy"] = float(overrides.gyro_nonortho_xy)
    if overrides.gyro_nonortho_xz is not None:
        out["gyro_nonortho_xz"] = float(overrides.gyro_nonortho_xz)
    if overrides.gyro_nonortho_yz is not None:
        out["gyro_nonortho_yz"] = float(overrides.gyro_nonortho_yz)
    if overrides.gyro_g_sens_x is not None:
        out["gyro_g_sens_x"] = float(overrides.gyro_g_sens_x) / _G_TO_M_PER_S2
    if overrides.gyro_g_sens_y is not None:
        out["gyro_g_sens_y"] = float(overrides.gyro_g_sens_y) / _G_TO_M_PER_S2
    if overrides.gyro_g_sens_z is not None:
        out["gyro_g_sens_z"] = float(overrides.gyro_g_sens_z) / _G_TO_M_PER_S2
    if overrides.accel_bias_drift_per_c is not None:
        out["accel_bias_drift_per_c"] = float(overrides.accel_bias_drift_per_c)
    if overrides.gyro_bias_drift_per_c is not None:
        out["gyro_bias_drift_per_c"] = float(overrides.gyro_bias_drift_per_c)
    if overrides.gyro_bias_rw_density is not None:
        out["gyro_bias_rw_density"] = float(overrides.gyro_bias_rw_density)
    if overrides.accel_bias_rw_density is not None:
        out["accel_bias_rw_density"] = float(overrides.accel_bias_rw_density)
    return out


def resolve_sigmas(cfg: SensorsConfig, dt_s: float = 0.01) -> ResolvedSigmas:
    """Resolve SensorsConfig → absolute sigmas for NoisyTruthConfig.

    ``dt_s`` is the simulator integration step (seconds) — the interval at
    which the simulated IMU is sampled. IMU white-noise densities are
    discretised as ``σ_step = density / √dt_s`` (Zarchan Ch.4 σ=√(F/h)),
    so the caller MUST pass the same ``dt`` used to build the simulator
    (``RunRequest.dt``). The default (0.01 s = 100 Hz) is the canonical
    ``SimConfig.dt`` for legacy/test callers.

    See module docstring for the per-mode resolution algorithm.

    Raises ``ValueError`` if ``dt_s`` is non-positive (Rule #13 fail-loud
    + Rule #32: a non-physical step must never silently default).
    """
    if not (dt_s > 0.0):
        raise ValueError(
            f"resolve_sigmas: dt_s must be > 0 (got {dt_s!r}); "
            "white-noise discretisation σ = density/√dt requires a "
            "positive integration step."
        )
    out = ResolvedSigmas()

    if cfg.mode == "ideal":
        # All sigmas forced to 0.0 — EKF sees ground truth.
        for fname in (
            "sig_accel_noise", "sig_gyro_noise",
            "sig_accel_bias_x", "sig_accel_bias_y", "sig_accel_bias_z",
            "sig_gyro_bias_x", "sig_gyro_bias_y", "sig_gyro_bias_z",
            "sig_pos_noise", "sig_vel_noise", "sig_quat_noise",
        ):
            setattr(out, fname, 0.0)
        for k in ("imu", "gps", "mag", "baro"):
            out.resolved_from[k] = "ideal"
        return out

    # mode = library or custom — resolve per slot.

    # IMU
    if cfg.imu is not None:
        chip = (
            _lib.get_imu(cfg.imu.chip_ref)
            if (_HAS_LIBRARY and cfg.imu.chip_ref)
            else None
        )
        if chip is not None:
            base = _convert_imu_chip_to_sigmas(chip, dt_s)
            source = f"library:{chip.id}"
        else:
            base = {}
            if cfg.imu.overrides is not None:
                source = "custom:overrides-only"
            else:
                source = "default"
        if cfg.mode == "custom":
            base = _apply_imu_overrides(base, cfg.imu.overrides, dt_s)
            if chip is not None and cfg.imu.overrides is not None:
                source = f"custom:{chip.id}+overrides"
        for fname, val in base.items():
            setattr(out, fname, val)
        out.resolved_from["imu"] = source

    # GPS
    if cfg.gps is not None:
        chip = (
            _lib.get_gps(cfg.gps.chip_ref)
            if (_HAS_LIBRARY and cfg.gps.chip_ref)
            else None
        )
        if chip is not None:
            for fname, val in _convert_gps_chip_to_sigmas(chip).items():
                setattr(out, fname, val)
            out.resolved_from["gps"] = f"library:{chip.id}"
        if cfg.mode == "custom" and cfg.gps.overrides is not None:
            ov = cfg.gps.overrides
            if ov.pos_noise_m is not None:
                out.sig_pos_noise = float(ov.pos_noise_m)
            if ov.vel_noise_mps is not None:
                out.sig_vel_noise = float(ov.vel_noise_mps)
            if ov.update_rate_hz is not None:
                out.gps_update_hz = float(ov.update_rate_hz)
            # J-SENSOR-CALIB-WIRE — GPS latency (ms → s) + antenna lever-arm.
            if ov.latency_ms is not None:
                out.gps_latency_s = float(ov.latency_ms) / 1000.0
            if ov.lever_arm_x_m is not None:
                out.gps_lever_arm_x_m = float(ov.lever_arm_x_m)
            if ov.lever_arm_y_m is not None:
                out.gps_lever_arm_y_m = float(ov.lever_arm_y_m)
            if ov.lever_arm_z_m is not None:
                out.gps_lever_arm_z_m = float(ov.lever_arm_z_m)
            if "gps" not in out.resolved_from:
                out.resolved_from["gps"] = "custom:overrides-only"
            elif chip is not None:
                out.resolved_from["gps"] = f"custom:{chip.id}+overrides"

    # MAG
    if cfg.mag is not None:
        chip = (
            _lib.get_mag(cfg.mag.chip_ref)
            if (_HAS_LIBRARY and cfg.mag.chip_ref)
            else None
        )
        if chip is not None:
            for fname, val in _convert_mag_chip_to_sigmas(chip).items():
                setattr(out, fname, val)
            out.resolved_from["mag"] = f"library:{chip.id}"
        if cfg.mode == "custom" and cfg.mag.overrides is not None:
            ov = cfg.mag.overrides
            if ov.noise_rms_nt is not None:
                out.sig_quat_noise = float(ov.noise_rms_nt) * _NT_TO_RAD
                out.sig_mag_noise_nt = float(ov.noise_rms_nt)
            # J-SENSOR-CALIB-WIRE — soft-iron 3x3 (row-major) + hard-iron bias.
            for axis in ("xx", "xy", "xz", "yx", "yy", "yz", "zx", "zy", "zz"):
                sval = getattr(ov, f"soft_iron_{axis}", None)
                if sval is not None:
                    setattr(out, f"mag_soft_iron_{axis}", float(sval))
            if ov.hard_iron_x_nt is not None:
                out.mag_hard_iron_x_nt = float(ov.hard_iron_x_nt)
            if ov.hard_iron_y_nt is not None:
                out.mag_hard_iron_y_nt = float(ov.hard_iron_y_nt)
            if ov.hard_iron_z_nt is not None:
                out.mag_hard_iron_z_nt = float(ov.hard_iron_z_nt)
            if "mag" not in out.resolved_from:
                out.resolved_from["mag"] = "custom:overrides-only"
            elif chip is not None:
                out.resolved_from["mag"] = f"custom:{chip.id}+overrides"

    # BARO (J-R7.SENSOR-PHASE-BARO) — the chip's pressure noise (Pa) → an
    # altitude-measurement sigma (m) consumed by the EKF's baro fusion (mirrors
    # the GPS/mag chip→sigma pattern above). NoisyTruthConfig has no baro slot,
    # so this lands on the EKF wrapper's baro_sigma_m in the factory, NOT here.
    if cfg.baro is not None:
        baro_chip = (
            _lib.get_baro(cfg.baro.chip_ref)
            if (_HAS_LIBRARY and cfg.baro.chip_ref)
            else None
        )
        if baro_chip is not None:
            out.sig_baro_noise_m = (
                float(baro_chip.noise_rms_pa) / _PA_PER_M_SEA_LEVEL
            )
            # F10: raw Pa sigma → C++ altitude-true conversion (Rule #108).
            out.sig_baro_noise_pa = float(baro_chip.noise_rms_pa)
            out.resolved_from["baro"] = f"library:{baro_chip.id}"
        elif cfg.baro.chip_ref:
            # chip_ref set but library unavailable — track source, no sigma.
            out.resolved_from["baro"] = f"library:{cfg.baro.chip_ref}"
        if cfg.mode == "custom" and cfg.baro.overrides is not None:
            ov = cfg.baro.overrides
            if ov.noise_rms_pa is not None:
                out.sig_baro_noise_m = (
                    float(ov.noise_rms_pa) / _PA_PER_M_SEA_LEVEL
                )
                # F10: raw Pa sigma → C++ altitude-true conversion (Rule #108).
                out.sig_baro_noise_pa = float(ov.noise_rms_pa)
            if "baro" not in out.resolved_from:
                out.resolved_from["baro"] = "custom:overrides-only"
            elif baro_chip is not None:
                out.resolved_from["baro"] = f"custom:{baro_chip.id}+overrides"

    return out


def apply_sensor_faults_to_noisy_config(cfg: object, sensors_cfg: SensorsConfig) -> None:
    """J-SENSOR-FAULT-INJECTION — wire SensorsConfig.faults → C++ NoisyTruthConfig.

    Reads the four optional fault sub-blocks (``gyroStuck`` / ``gpsDropout`` /
    ``magAnomaly`` / ``imuSaturate``) from the parsed ``SensorsConfig`` and
    constructs the matching pybind-bound C++ fault struct on the passed
    ``NoisyTruthConfig`` instance. None / empty → no fault attached (the
    C++ ``std::optional<...>`` stays ``std::nullopt`` and the corruption
    pipeline is identity → Rule #20 bit-exact for legacy callers).

    Rule #12 (adversarial robustness): this is the adversarial input
    wire — the fault scenarios authored by the operator (via the API
    today; via a wizard editor in a future session — see
    ``MOCK_DEBT::sensors-faults-wizard-editor-pending``) reach the 6-DOF
    sensor models via this function.

    Rule #14 (cross-language parity): the Pydantic ``SensorFaultInjection``
    fields map 1:1 to the C++ ``ImuGyroStuckFault`` /
    ``ImuSaturateFault`` / ``GpsDropoutFault`` / ``MagAnomalyFault``
    structs exposed by the binding (see
    ``py_glue/bindings/jihad_py_module.cpp`` ImuGyroStuckFault etc).

    Rule #20 (determinism): the fault constructors take no RNG; the
    C++ implementations also draw no extra RNG. The full corruption
    sequence is preserved when no fault is set (the default), so every
    seed-pinned regression test stays bit-identical.

    Axis string mapping (``"x"`` / ``"y"`` / ``"z"`` → ``0`` / ``1`` / ``2``)
    matches the C++ ``ImuModel::corrupt`` convention.
    """
    faults = getattr(sensors_cfg, "faults", None)
    if faults is None:
        return

    # Lazy import (we only need m13_py at the C++-wiring point, not at
    # module-import time — keeps unit tests that mock the binding loadable).
    from m13_py import gnc as _cppgnc  # type: ignore[import-not-found]

    axis_map = {"x": 0, "y": 1, "z": 2}

    gs = faults.gyro_stuck
    if gs is not None:
        fault = _cppgnc.ImuGyroStuckFault()
        fault.t_start_s = float(gs.t_start_s)
        fault.axis = axis_map[gs.axis]
        cfg.gyro_stuck_fault = fault  # type: ignore[attr-defined]

    sat = faults.imu_saturate
    if sat is not None:
        fault = _cppgnc.ImuSaturateFault()
        fault.t_start_s = float(sat.t_start_s)
        fault.t_end_s = float(sat.t_end_s)
        # Envelope defaults (±100 m/s² ≈ ±10 g, ±50 rad/s ≈ ±2800 °/s)
        # come from the C++ struct's defaults — operator does not override
        # them today. The wizard authoring surface (future session) can
        # expose them as optional fields if needed.
        cfg.imu_saturate_fault = fault  # type: ignore[attr-defined]

    drop = faults.gps_dropout
    if drop is not None:
        fault = _cppgnc.GpsDropoutFault()
        fault.t_start_s = float(drop.t_start_s)
        fault.t_end_s = float(drop.t_end_s)
        cfg.gps_dropout_fault = fault  # type: ignore[attr-defined]

    mag = faults.mag_anomaly
    if mag is not None:
        fault = _cppgnc.MagAnomalyFault()
        fault.t_start_s = float(mag.t_start_s)
        fault.magnitude_deg = float(mag.magnitude_deg)
        cfg.mag_anomaly_fault = fault  # type: ignore[attr-defined]

    # J-FAULT.1.5 (Phase 1, 2026-06-06) — A.5 imu_bias_walk fault.
    # Mirror the 4 existing branches: read the Pydantic sub-block,
    # build the matching pybind-bound C++ struct, attach to the
    # NoisyTruthConfig. The 6 per-axis drift rates fan out 1:1.
    bw = faults.imu_bias_walk
    if bw is not None:
        fault = _cppgnc.ImuBiasWalkFault()
        fault.t_start_s = float(bw.t_start_s)
        fault.accel_drift_x_m_s2_per_s = float(bw.accel_drift_x_m_s2_per_s)
        fault.accel_drift_y_m_s2_per_s = float(bw.accel_drift_y_m_s2_per_s)
        fault.accel_drift_z_m_s2_per_s = float(bw.accel_drift_z_m_s2_per_s)
        fault.gyro_drift_x_rad_s_per_s = float(bw.gyro_drift_x_rad_s_per_s)
        fault.gyro_drift_y_rad_s_per_s = float(bw.gyro_drift_y_rad_s_per_s)
        fault.gyro_drift_z_rad_s_per_s = float(bw.gyro_drift_z_rad_s_per_s)
        cfg.imu_bias_walk_fault = fault  # type: ignore[attr-defined]

    # J-FAULT.1.6 (Phase 1, 2026-06-06) — A.6 gps_position_jump fault.
    # Same translation pattern as the other 4 sensor fault branches.
    # The 3 NED offsets fan out 1:1 into the pybind-bound C++ struct;
    # the resolved struct is attached to NoisyTruthConfig.gps_position_jump_fault
    # which truth_navigation.cpp::make_gps_cfg then forwards into
    # GpsConfig.position_jump_fault — where the GpsModel ctor builds
    # the matching GpsPositionJumpFaultInjector lazily.
    jump = faults.gps_position_jump
    if jump is not None:
        fault = _cppgnc.GpsPositionJumpFault()
        fault.t_start_s = float(jump.t_start_s)
        fault.delta_n_m = float(jump.delta_n_m)
        fault.delta_e_m = float(jump.delta_e_m)
        fault.delta_d_m = float(jump.delta_d_m)
        cfg.gps_position_jump_fault = fault  # type: ignore[attr-defined]

    # J-FAULT.1.7 (Phase 1, 2026-06-06) — A.7 baro_drift fault.
    # SCOPE NOTE: the field round-trips through pybind onto
    # NoisyTruthConfig.baro_drift_fault, but NoisyTruthNavigation does
    # NOT yet read it (BaroModel is not instantiated — J-R7.9.6 wires
    # it into the EKF altitude channel). The fault is end-to-end
    # functionally verified at the BaroModel layer via the C++ test
    # suite (test_sensor_fault_injection.cpp::BaroFault.* cases) —
    # this branch ensures the wire works so that when J-R7.9.6 lands
    # the model instantiation, the fault data is already in place.
    bd = faults.baro_drift
    if bd is not None:
        fault = _cppgnc.BaroDriftFault()
        fault.t_start_s = float(bd.t_start_s)
        fault.pressure_drift_pa_per_s = float(bd.pressure_drift_pa_per_s)
        fault.altitude_drift_m_per_s = float(bd.altitude_drift_m_per_s)
        cfg.baro_drift_fault = fault  # type: ignore[attr-defined]

    # J-FAULT.1.8 (Phase 1, 2026-06-06) — A.8 pitot_blocked fault.
    # Same scope note as baro_drift above — wire-attached, not yet
    # consumed by NoisyTruthNavigation.
    pb = faults.pitot_blocked
    if pb is not None:
        fault = _cppgnc.PitotBlockedFault()
        fault.t_start_s = float(pb.t_start_s)
        fault.blocked_pressure_pa = float(pb.blocked_pressure_pa)
        cfg.pitot_blocked_fault = fault  # type: ignore[attr-defined]


def resolved_to_multiplier_dict(
    resolved: ResolvedSigmas,
    base_cpp_defaults: Optional[Dict[str, float]] = None,
) -> Dict[str, float]:
    """Translate ResolvedSigmas → the legacy multiplier dict shape
    consumed by ``_apply_noisy_truth_multipliers``.

    Why: the existing factory call site already loops over a
    {imu_accel, imu_gyro, gps_pos, gps_vel, mag} dict. We collapse the
    per-axis sigmas back to a per-sensor scale relative to the C++
    defaults so the existing wire continues to work unchanged.

    base_cpp_defaults: optional dict of {field_name: default} used to
    normalize. Defaults to the canonical NoisyTruthConfig values:
        sig_accel_noise = 0.02
        sig_gyro_noise  = 0.001
        sig_pos_noise   = 1.0
        sig_vel_noise   = 0.1
        sig_quat_noise  = 0.0005
    """
    defaults = base_cpp_defaults or {
        "sig_accel_noise": 0.02,
        "sig_gyro_noise": 0.001,
        "sig_pos_noise": 1.0,
        "sig_vel_noise": 0.1,
        "sig_quat_noise": 0.0005,
    }
    out: Dict[str, float] = {}
    if resolved.sig_accel_noise is not None:
        out["imu_accel"] = resolved.sig_accel_noise / defaults["sig_accel_noise"]
    if resolved.sig_gyro_noise is not None:
        out["imu_gyro"] = resolved.sig_gyro_noise / defaults["sig_gyro_noise"]
    if resolved.sig_pos_noise is not None:
        out["gps_pos"] = resolved.sig_pos_noise / defaults["sig_pos_noise"]
    if resolved.sig_vel_noise is not None:
        out["gps_vel"] = resolved.sig_vel_noise / defaults["sig_vel_noise"]
    if resolved.sig_quat_noise is not None:
        out["mag"] = resolved.sig_quat_noise / defaults["sig_quat_noise"]
    return out
