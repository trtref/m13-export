"""Phase 12.6 J-12.6.1 — GNC Config Pydantic schemas.

Mirrors the TypeScript draft in ``web/src/types/gnc.ts`` so the Stage 3
wizard's localStorage payload can be:

    1. Validated server-side (currently Stage 3 is *all* localStorage —
       a Backend-First Discipline violation flagged in PROGRESS.md).
    2. Persisted as a real artefact (`gnc.yaml`) consumable by Stage 4
       sim runs and Phase 13 Verify backends.
    3. Cross-validated for physical plausibility (e.g. PN guidance only
       in the terminal phase, EKF-22 needs a 22-element Q diagonal).

Naming convention
-----------------

The UI ships **camelCase** (TypeScript convention). The server speaks
**snake_case** (Python convention). Each model accepts both via field
aliases (``populate_by_name=True``); ``model_dump(by_alias=True)`` emits
camelCase for the UI round-trip. Pure server callers can stay in
snake_case and never see the alias layer.

DAL / SR coverage
-----------------

@req SR-GNC-001 (DAL B): GNC stack defined by signed `gnc.yaml`.
@req SR-GNC-002 (DAL B): EKF dimensions match the configured backend.
@req SR-GNC-003 (DAL B): Guidance backend compatible with phase.
@req SR-GNC-004 (DAL C): Allocation `blended` requires a mixer matrix.
@req SR-NAV-CHAIN-001 (DAL C): NavigationChainConfig coherence + child whitelist.

This file ships **schemas only** — the router that serves
``POST /api/gnc/config`` lands in J-12.6.2.
"""
from __future__ import annotations

import math
from typing import Any, Callable, ClassVar, Dict, List, Literal, Optional, Tuple

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_serializer,
    model_validator,
)

from ._aliasing import StrictModel
from ._audience import audience
from .reference_runtime_acceptance import (
    GuidanceReferenceRuntimeAcceptance,
)

# ---------------------------------------------------------------------------
# Backend enums — re-exported from the generated single source of truth.
# Source: shared/schemas/enums/gnc.yaml. Regenerate via tools/enum_codegen.py.
# See SR-DSN-ENUMS-001..003 (no hand-written enums in server/).
# ---------------------------------------------------------------------------

from .enums.gnc_generated import (  # noqa: E402  (grouped with sub-types)
    AllocationBackend,
    ControlBackend,
    GuidanceBackend,
    NavigationBackend,
    SENSOR_KINDS,
    SENSOR_PHASES,
    SensorPhase,
)
from .enums.flight_phase_generated import FlightPhase as _FlightPhase

ALL_SENSOR_KINDS: tuple[str, ...] = SENSOR_KINDS
ALL_SENSOR_PHASES: tuple[str, ...] = SENSOR_PHASES

# Per-backend EKF state size (Q diagonal length). Mirror the engine's
# state-vector layouts:
#   ekf15 → [pos₃, vel₃, att₃, accel_bias₃, gyro_bias₃]   = 15
#   ekf22 → ekf15 ⊕ [wind₃, baro_bias₁, mag_bias₃]         = 22
EKF_STATE_SIZE: Dict[str, int] = {
    "ekf15": 15,
    "ukf15": 15,
    "ckf15": 15,
    "ekf22": 22,
}

# Measurement vector size (R diagonal length) for the canonical sensor
# fusion configuration. ekf22 adds wind + altimeter measurements.
EKF_MEASUREMENT_SIZE: Dict[str, int] = {
    "ekf15": 6,
    "ukf15": 6,
    "ckf15": 6,
    "ekf22": 10,
}

# Which guidance backends are physically meaningful in which phase.
# Mirrors ``backendOptions`` in ``Page33Guidance.vue`` — keep them in
# sync; this dict is the SoT now that the schema enforces it.
GUIDANCE_PHASE_COMPAT: Dict[str, frozenset] = {
    "passthrough": frozenset({"boost", "coast", "terminal"}),
    "pitch-program": frozenset({"boost"}),
    "waypoint-3d": frozenset({"coast", "terminal"}),
    "pn": frozenset({"terminal"}),
    "apn": frozenset({"terminal"}),
    "optimal-pn": frozenset({"terminal"}),
    "pure-pursuit": frozenset({"coast", "terminal"}),
    "lead-collision": frozenset({"coast", "terminal"}),
    "clos": frozenset({"coast", "terminal"}),
    "igc": frozenset({"terminal"}),
    "bang-bang": frozenset({"coast", "terminal"}),
    "sliding-mode-guidance": frozenset({"terminal"}),
    "impact-angle": frozenset({"terminal"}),
    "lambert": frozenset({"coast"}),
    # F-BE-2 (this session) — `ballistic`, `glide`, `cruise` are valid
    # `GuidanceBackend` enum values (enums/gnc_generated.py) but were MISSING
    # from this dict. The legacy per_phase validator subscripts it raw
    # (`GUIDANCE_PHASE_COMPAT[backend]`), so authoring any of these three in a
    # per_phase map raised `KeyError` → an unhandled HTTP 500 on the
    # "/api/gnc-config/validate" endpoint whose contract is "always 200, verdict
    # in the body" (Rule #13 fail-loud-but-graceful + Rule #84 dispatch
    # consistency — the run-wire accepts these laws, so the pre-flight must too).
    # Phases mirror the law descriptions (ballistic = unguided / any phase, like
    # passthrough; glide + cruise = midcourse range-management with a PN terminal
    # handoff, so coast→terminal). The subscript is now `.get(...)` (fail-loud
    # ValueError, never KeyError) — see `GuidanceConfig._program_or_per_phase`.
    "ballistic": frozenset({"boost", "coast", "terminal"}),
    "glide": frozenset({"coast", "terminal"}),
    "cruise": frozenset({"coast", "terminal"}),
    # J-M130-FIX2 — boost-phase climb / altitude-hold (M130 _altitude_autopilot):
    # authored in the BOOST bucket (drives the nose during powered ascent, exits
    # at the `burnout` program guard, then hands to a PN terminal segment).
    "boost-alt-hold": frozenset({"boost"}),
    # J-M130-FIX3 — biased PN + impact-angle (M130 pn2): the Bref loft runs from
    # launch and converges through terminal impact, so it is valid in every
    # authoring bucket (boost lead-in, coast midcourse, or terminal endgame).
    "pn-biased": frozenset({"boost", "coast", "terminal"}),
}


# ---------------------------------------------------------------------------
# Page 3.1 — Sensors (J-R7.9.1 — Sensor Suite + Realism Mode)
# ---------------------------------------------------------------------------


# J-R7.9.1 — Sensor realism modes. Mirrors `SensorMode` in TS.
SENSOR_MODES: tuple[str, ...] = ("ideal", "library", "custom")
SensorMode = Literal["ideal", "library", "custom"]


class ImuOverrides(StrictModel):
    """Optional per-IMU overrides (J-R7.9.1).

    Every field is optional. When `mode='custom'`, only the supplied
    fields override the (optional) `chip_ref` baseline; missing fields
    fall through to the chip default or, lacking a chip_ref, to the
    `NoisyTruthConfig` C++ canonical default.
    """

    gyro_noise_density_dps_rthz: Optional[float] = Field(
        None, gt=0, alias="gyroNoiseDensityDpsRtHz", **audience("operator")
    )
    accel_noise_density_ug_rthz: Optional[float] = Field(
        None, gt=0, alias="accelNoiseDensityUgRtHz", **audience("operator")
    )
    gyro_bias_stability_dph: Optional[float] = Field(
        None, ge=0, alias="gyroBiasStabilityDph", **audience("operator")
    )
    accel_bias_stability_mg: Optional[float] = Field(
        None, ge=0, alias="accelBiasStabilityMg", **audience("operator")
    )
    gyro_dynamic_range_dps: Optional[float] = Field(
        None, gt=0, alias="gyroDynamicRangeDps", **audience("operator")
    )
    accel_dynamic_range_g: Optional[float] = Field(
        None, gt=0, alias="accelDynamicRangeG", **audience("operator")
    )
    bandwidth_hz: Optional[float] = Field(None, gt=0, alias="bandwidthHz", **audience("operator"))
    update_rate_hz: Optional[float] = Field(None, gt=0, alias="updateRateHz", **audience("operator"))
    # J-R7.20.3 — Sim-faithfulness extensions. All default to None
    # (caller omitted) so legacy behavior remains bit-identical.
    accel_scale_factor_x: Optional[float] = Field(
        None, alias="accelScaleFactorX", allow_inf_nan=False,
        description=(
            "Accelerometer X-axis scale factor (advanced IMU calibration coefficient). "
            "Consumer: py_glue/tests/test_imu_calibration_advanced.py + advanced "
            "sensor calibration notebooks (J-R7.20.3 sim-faithfulness extensions). "
            "Not surfaced in Stage 3.1 wizard — wizard exposes 1st-tier noise/bias "
            "knobs only; scale-factor calibration is a lab-bench workflow."
        ),
        **audience("expert"),
    )
    accel_scale_factor_y: Optional[float] = Field(
        None, alias="accelScaleFactorY", allow_inf_nan=False,
        description=(
            "Accelerometer Y-axis scale factor (advanced IMU calibration coefficient). "
            "Consumer: py_glue/tests/test_imu_calibration_advanced.py + advanced "
            "sensor calibration notebooks. Not surfaced in Stage 3.1 wizard."
        ),
        **audience("expert"),
    )
    accel_scale_factor_z: Optional[float] = Field(
        None, alias="accelScaleFactorZ", allow_inf_nan=False,
        description=(
            "Accelerometer Z-axis scale factor (advanced IMU calibration coefficient). "
            "Consumer: py_glue/tests/test_imu_calibration_advanced.py + advanced "
            "sensor calibration notebooks. Not surfaced in Stage 3.1 wizard."
        ),
        **audience("expert"),
    )
    gyro_scale_factor_x: Optional[float] = Field(
        None, alias="gyroScaleFactorX", allow_inf_nan=False,
        description=(
            "Gyroscope X-axis scale factor (advanced IMU calibration coefficient). "
            "Consumer: py_glue/tests/test_imu_calibration_advanced.py + advanced "
            "sensor calibration notebooks. Not surfaced in Stage 3.1 wizard."
        ),
        **audience("expert"),
    )
    gyro_scale_factor_y: Optional[float] = Field(
        None, alias="gyroScaleFactorY", allow_inf_nan=False,
        description=(
            "Gyroscope Y-axis scale factor (advanced IMU calibration coefficient). "
            "Consumer: py_glue/tests/test_imu_calibration_advanced.py + advanced "
            "sensor calibration notebooks. Not surfaced in Stage 3.1 wizard."
        ),
        **audience("expert"),
    )
    gyro_scale_factor_z: Optional[float] = Field(
        None, alias="gyroScaleFactorZ", allow_inf_nan=False,
        description=(
            "Gyroscope Z-axis scale factor (advanced IMU calibration coefficient). "
            "Consumer: py_glue/tests/test_imu_calibration_advanced.py + advanced "
            "sensor calibration notebooks. Not surfaced in Stage 3.1 wizard."
        ),
        **audience("expert"),
    )
    accel_nonortho_xy: Optional[float] = Field(
        None, alias="accelNonorthoXy", allow_inf_nan=False,
        description=(
            "Accelerometer XY-axis non-orthogonality (rad, small-angle). "
            "Consumer: py_glue/tests/test_imu_calibration_advanced.py + research "
            "notebooks. Not surfaced in Stage 3.1 wizard — advanced calibration only."
        ),
        **audience("expert"),
    )
    accel_nonortho_xz: Optional[float] = Field(
        None, alias="accelNonorthoXz", allow_inf_nan=False,
        description=(
            "Accelerometer XZ-axis non-orthogonality (rad, small-angle). "
            "Consumer: py_glue/tests/test_imu_calibration_advanced.py + research "
            "notebooks. Not surfaced in Stage 3.1 wizard."
        ),
        **audience("expert"),
    )
    accel_nonortho_yz: Optional[float] = Field(
        None, alias="accelNonorthoYz", allow_inf_nan=False,
        description=(
            "Accelerometer YZ-axis non-orthogonality (rad, small-angle). "
            "Consumer: py_glue/tests/test_imu_calibration_advanced.py + research "
            "notebooks. Not surfaced in Stage 3.1 wizard."
        ),
        **audience("expert"),
    )
    gyro_nonortho_xy: Optional[float] = Field(
        None, alias="gyroNonorthoXy", allow_inf_nan=False,
        description=(
            "Gyroscope XY-axis non-orthogonality (rad, small-angle). "
            "Consumer: py_glue/tests/test_imu_calibration_advanced.py + research "
            "notebooks. Not surfaced in Stage 3.1 wizard."
        ),
        **audience("expert"),
    )
    gyro_nonortho_xz: Optional[float] = Field(
        None, alias="gyroNonorthoXz", allow_inf_nan=False,
        description=(
            "Gyroscope XZ-axis non-orthogonality (rad, small-angle). "
            "Consumer: py_glue/tests/test_imu_calibration_advanced.py + research "
            "notebooks. Not surfaced in Stage 3.1 wizard."
        ),
        **audience("expert"),
    )
    gyro_nonortho_yz: Optional[float] = Field(
        None, alias="gyroNonorthoYz", allow_inf_nan=False,
        description=(
            "Gyroscope YZ-axis non-orthogonality (rad, small-angle). "
            "Consumer: py_glue/tests/test_imu_calibration_advanced.py + research "
            "notebooks. Not surfaced in Stage 3.1 wizard."
        ),
        **audience("expert"),
    )
    gyro_g_sens_x: Optional[float] = Field(
        None, alias="gyroGSensX", allow_inf_nan=False,
        description=(
            "Gyroscope X-axis g-sensitivity coefficient (rad/s per g). "
            "Consumer: py_glue/tests/test_imu_g_sensitivity.py + Zarchan Ch.4 "
            "advanced sensor research. Not surfaced in Stage 3.1 wizard — researcher knob."
        ),
        **audience("expert"),
    )
    gyro_g_sens_y: Optional[float] = Field(
        None, alias="gyroGSensY", allow_inf_nan=False,
        description=(
            "Gyroscope Y-axis g-sensitivity coefficient (rad/s per g). "
            "Consumer: py_glue/tests/test_imu_g_sensitivity.py + Zarchan Ch.4 "
            "advanced sensor research. Not surfaced in Stage 3.1 wizard."
        ),
        **audience("expert"),
    )
    gyro_g_sens_z: Optional[float] = Field(
        None, alias="gyroGSensZ", allow_inf_nan=False,
        description=(
            "Gyroscope Z-axis g-sensitivity coefficient (rad/s per g). "
            "Consumer: py_glue/tests/test_imu_g_sensitivity.py + Zarchan Ch.4 "
            "advanced sensor research. Not surfaced in Stage 3.1 wizard."
        ),
        **audience("expert"),
    )
    accel_bias_drift_per_c: Optional[float] = Field(
        None, alias="accelBiasDriftPerC", allow_inf_nan=False,
        description=(
            "Accelerometer bias temperature coefficient (m/s² per °C). "
            "Consumer: py_glue/tests/test_imu_thermal_bias_drift.py + thermal "
            "calibration notebooks (R5 §7.1 Tier-1 thermal bench). Not surfaced in "
            "Stage 3.1 wizard — researcher / thermal-chamber workflow."
        ),
        **audience("expert"),
    )
    gyro_bias_drift_per_c: Optional[float] = Field(
        None, alias="gyroBiasDriftPerC", allow_inf_nan=False,
        description=(
            "Gyroscope bias temperature coefficient (rad/s per °C). "
            "Consumer: py_glue/tests/test_imu_thermal_bias_drift.py + thermal "
            "calibration notebooks (R5 §7.1 Tier-1 thermal bench). Not surfaced in "
            "Stage 3.1 wizard — researcher / thermal-chamber workflow."
        ),
        **audience("expert"),
    )
    # J-R7.65 — Bias instability / random walk (Zarchan Ch.4). Amplitude
    # spectral density of the white noise driving the bias: gyro (rad/s)/√s,
    # accel (m/s²)/√s. None ⇒ static bias (bit-identical legacy).
    gyro_bias_rw_density: Optional[float] = Field(
        None, ge=0, alias="gyroBiasRwDensity", allow_inf_nan=False,
        description=(
            "Gyroscope bias random-walk amplitude spectral density ((rad/s)/√s). "
            "Consumer: py_glue/tests/test_imu_bias_random_walk.py + Zarchan Ch.4 "
            "advanced sensor research. Not surfaced in Stage 3.1 wizard — researcher knob."
        ),
        **audience("expert"),
    )
    accel_bias_rw_density: Optional[float] = Field(
        None, ge=0, alias="accelBiasRwDensity", allow_inf_nan=False,
        description=(
            "Accelerometer bias random-walk amplitude spectral density ((m/s²)/√s). "
            "Consumer: py_glue/tests/test_imu_bias_random_walk.py + Zarchan Ch.4 "
            "advanced sensor research. Not surfaced in Stage 3.1 wizard — researcher knob."
        ),
        **audience("expert"),
    )


class BaroOverrides(StrictModel):
    noise_rms_pa: Optional[float] = Field(None, ge=0, alias="noiseRmsPa", **audience("operator"))
    bias_drift_pa_per_s: Optional[float] = Field(None, ge=0, alias="biasDriftPaPerS", **audience("operator"))
    update_rate_hz: Optional[float] = Field(None, gt=0, alias="updateRateHz", **audience("operator"))


class MagOverrides(StrictModel):
    noise_rms_nt: Optional[float] = Field(None, ge=0, alias="noiseRmsNt", **audience("operator"))
    bias_nt: Optional[float] = Field(None, ge=0, alias="biasNt", **audience("operator"))
    update_rate_hz: Optional[float] = Field(None, gt=0, alias="updateRateHz", **audience("operator"))
    # J-SENSOR-CALIB-WIRE — magnetometer soft-iron 3x3 distortion matrix
    # (Renaudin et al. 2010), row-major, dimensionless. Default identity
    # ⇒ no distortion (Rule #20 bit-exact). Signed calibration terms carry
    # no tight Pydantic bound (matches the IMU g-sensitivity / non-ortho
    # convention); the physical envelope lives in PHYSICAL_ENVELOPE.yaml
    # (`mag-soft-iron-gain`) with the C++ assertion tracked pending. Only
    # NaN/Inf is rejected (Rule #12/#13). Consumed via
    # NoisyTruthConfig.mag_soft_iron_* → heading error.
    soft_iron_xx: Optional[float] = Field(None, alias="softIronXx", allow_inf_nan=False, **audience("operator"))
    soft_iron_xy: Optional[float] = Field(None, alias="softIronXy", allow_inf_nan=False, **audience("operator"))
    soft_iron_xz: Optional[float] = Field(None, alias="softIronXz", allow_inf_nan=False, **audience("operator"))
    soft_iron_yx: Optional[float] = Field(None, alias="softIronYx", allow_inf_nan=False, **audience("operator"))
    soft_iron_yy: Optional[float] = Field(None, alias="softIronYy", allow_inf_nan=False, **audience("operator"))
    soft_iron_yz: Optional[float] = Field(None, alias="softIronYz", allow_inf_nan=False, **audience("operator"))
    soft_iron_zx: Optional[float] = Field(None, alias="softIronZx", allow_inf_nan=False, **audience("operator"))
    soft_iron_zy: Optional[float] = Field(None, alias="softIronZy", allow_inf_nan=False, **audience("operator"))
    soft_iron_zz: Optional[float] = Field(None, alias="softIronZz", allow_inf_nan=False, **audience("operator"))
    # J-SENSOR-CALIB-WIRE — magnetometer hard-iron body-frame DC bias (nT).
    # Default zero ⇒ no bias (Rule #20). Signed; physical envelope
    # (`mag-hard-iron-magnitude`, ±500,000 nT) is documentary in
    # PHYSICAL_ENVELOPE.yaml (C++ assertion pending, same as the other
    # J-R-SENSOR-2 fields). Only NaN/Inf rejected here.
    hard_iron_x_nt: Optional[float] = Field(None, alias="hardIronXNt", allow_inf_nan=False, **audience("operator"))
    hard_iron_y_nt: Optional[float] = Field(None, alias="hardIronYNt", allow_inf_nan=False, **audience("operator"))
    hard_iron_z_nt: Optional[float] = Field(None, alias="hardIronZNt", allow_inf_nan=False, **audience("operator"))


class GpsOverrides(StrictModel):
    pos_noise_m: Optional[float] = Field(None, ge=0, alias="posNoiseM", **audience("operator"))
    vel_noise_mps: Optional[float] = Field(None, ge=0, alias="velNoiseMps", **audience("operator"))
    update_rate_hz: Optional[float] = Field(None, gt=0, alias="updateRateHz", **audience("operator"))
    # J-SENSOR-CALIB-WIRE — GPS fix latency (ms). Non-negative (a delay
    # cannot be negative); the upper envelope (`gps-latency`, 0–1 s) is
    # documentary in PHYSICAL_ENVELOPE.yaml. Consumed as a v·τ position lag.
    latency_ms: Optional[float] = Field(None, ge=0, alias="latencyMs", allow_inf_nan=False, **audience("operator"))
    # J-SENSOR-CALIB-WIRE — GPS antenna lever-arm offset from the CG in the
    # body frame (m) (Stengel §11). Default zero ⇒ antenna at CG (Rule #20
    # bit-exact). Signed per-axis; magnitude envelope (`gps-lever-arm-
    # magnitude`, 0–5 m) documentary in PHYSICAL_ENVELOPE.yaml. Consumed at
    # runtime by NoisyTruthNavigation::update (lever-arm-aware GPS sample).
    lever_arm_x_m: Optional[float] = Field(None, alias="leverArmXM", allow_inf_nan=False, **audience("operator"))
    lever_arm_y_m: Optional[float] = Field(None, alias="leverArmYM", allow_inf_nan=False, **audience("operator"))
    lever_arm_z_m: Optional[float] = Field(None, alias="leverArmZM", allow_inf_nan=False, **audience("operator"))


class ImuConfig(StrictModel):
    """IMU per-chip configuration slot.

    `chip_ref` MUST be present in 'library' mode; MAY be present in
    'custom' mode (acts as override baseline); MUST be None/absent in
    'ideal' mode (validated at SensorsConfig level).
    """
    chip_ref: Optional[str] = Field(None, alias="chipRef", **audience("operator"))
    overrides: Optional[ImuOverrides] = Field(default=None, **audience("operator"))


class BaroConfig(StrictModel):
    chip_ref: Optional[str] = Field(None, alias="chipRef", **audience("operator"))
    overrides: Optional[BaroOverrides] = Field(default=None, **audience("operator"))


class MagConfig(StrictModel):
    chip_ref: Optional[str] = Field(None, alias="chipRef", **audience("operator"))
    overrides: Optional[MagOverrides] = Field(default=None, **audience("operator"))


class GpsConfig(StrictModel):
    chip_ref: Optional[str] = Field(None, alias="chipRef", **audience("operator"))
    overrides: Optional[GpsOverrides] = Field(default=None, **audience("operator"))


class _FaultGyroStuck(StrictModel):
    t_start_s: float = Field(..., ge=0, alias="tStartS")
    axis: Literal["x", "y", "z"]


class _FaultGpsDropout(StrictModel):
    t_start_s: float = Field(..., ge=0, alias="tStartS")
    t_end_s: float = Field(..., gt=0, alias="tEndS")

    @model_validator(mode="after")
    def _window_valid(self) -> "_FaultGpsDropout":
        if self.t_end_s <= self.t_start_s:
            raise ValueError(
                f"t_end_s ({self.t_end_s}) must be > t_start_s ({self.t_start_s})"
            )
        return self


class _FaultMagAnomaly(StrictModel):
    t_start_s: float = Field(..., ge=0, alias="tStartS")
    magnitude_deg: float = Field(..., alias="magnitudeDeg")


class _FaultImuSaturate(StrictModel):
    t_start_s: float = Field(..., ge=0, alias="tStartS")
    t_end_s: float = Field(..., gt=0, alias="tEndS")

    @model_validator(mode="after")
    def _window_valid(self) -> "_FaultImuSaturate":
        if self.t_end_s <= self.t_start_s:
            raise ValueError(
                f"t_end_s ({self.t_end_s}) must be > t_start_s ({self.t_start_s})"
            )
        return self


class _FaultBaroDrift(StrictModel):
    """J-FAULT.1.7 (Phase 1, taxonomy A.7, 2026-06-06) — Barometer
    linear drift fault. From ``t_start_s`` onward, the BaroModel
    sample is offset by:

      sample.pressure_pa += pressure_drift_pa_per_s · (t - t_start_s)
      sample.altitude_m  += altitude_drift_m_per_s  · (t - t_start_s)

    The two rates are independent (see BaroDriftFault docblock in
    `core_cpp/include/jihad/sim/sensor_models/baro_model.hpp` for
    the rationale: pressure_drift simulates a drifting transducer
    that the EKF de-convolves via its atmosphere model;
    altitude_drift simulates a corrupted altitude estimate that
    bypasses the atmosphere model entirely — useful for testing
    EKF altitude-channel chi² gates in isolation).

    SCOPE NOTE: the fault is operator-authorable + Pydantic-
    validated + wire-tested through pybind, but
    NoisyTruthNavigation does NOT yet instantiate BaroModel
    (the EKF altitude channel reads pos_ned.z straight from
    truth — see baro_model.hpp J-R7.9.5 skeleton note). J-R7.9.6
    will wire the model into the EKF; until then the fault is
    end-to-end verified at the BaroModel layer only.

    Bounds: per-rate ``Field(..., ge=-1e4, le=1e4)`` clamps catch
    obviously-bogus values (10,000 Pa/s = a 600 kPa drift over 60s
    = 6× atmospheric pressure = operator confused about units).
    """

    t_start_s: float = Field(..., ge=0, alias="tStartS")
    pressure_drift_pa_per_s: float = Field(
        ..., ge=-1e4, le=1e4, alias="pressureDriftPaPerS",
    )
    altitude_drift_m_per_s: float = Field(
        ..., ge=-1e4, le=1e4, alias="altitudeDriftMPerS",
    )

    @model_validator(mode="after")
    def _at_least_one_rate_nonzero(self) -> "_FaultBaroDrift":
        """Reject all-zero drift configurations (the fault is then a
        no-op — the operator probably forgot to set the rates and we
        shouldn't silently drop the fault). Rule #13 mirror: fail
        loud at the Pydantic boundary, same idiom as
        _FaultImuBiasWalk + _FaultGpsPositionJump.
        """
        if self.pressure_drift_pa_per_s == 0.0 and self.altitude_drift_m_per_s == 0.0:
            raise ValueError(
                "_FaultBaroDrift requires at least one non-zero drift "
                "rate (pressure_drift_pa_per_s and altitude_drift_m_per_s "
                "both zero makes the fault a no-op; either set a rate or "
                "omit the fault block)."
            )
        return self


class _FaultPitotBlocked(StrictModel):
    """J-FAULT.1.8 (Phase 1, taxonomy A.8, 2026-06-06) — Pitot static-
    line blockage fault. From ``t_start_s`` onward, the PitotModel
    sample's ``diff_pressure_pa`` is REPLACED (not added to) with
    the configured ``blocked_pressure_pa`` value:

      sample.diff_pressure_pa = blocked_pressure_pa  # FORCE-VALUE

    Default ``blocked_pressure_pa = 0`` simulates total blockage
    (the pitot can't sense ram pressure, the diff-pressure transducer
    reads zero — the operator-typical scenario). Non-zero value
    simulates a partial static-port blockage that leaves a residual
    reading decoupled from the true dynamic pressure (e.g. an ice
    plug that fixes the reading at the moment of formation).

    Unlike `_FaultBaroDrift`, ALL-ZERO is VALID here because
    ``blocked_pressure_pa = 0`` is the meaningful "total blockage"
    case — the canonical operator scenario. Only ``t_start_s < 0``
    is rejected at the Pydantic boundary.

    SCOPE NOTE: same as `_FaultBaroDrift` above — operator-
    authorable + wire-tested but not yet consumed by
    NoisyTruthNavigation. J-R7.9.6 wires PitotModel into the EKF
    airspeed channel; until then, the fault is end-to-end
    verified at the PitotModel layer only.

    Bounds: ``blocked_pressure_pa`` clamped to ``[-1e6, 1e6]`` Pa
    — 1 MPa equals ~Mach 1 dynamic pressure at sea level, beyond
    which the operator is confused about units.
    """

    t_start_s: float = Field(..., ge=0, alias="tStartS")
    blocked_pressure_pa: float = Field(
        0.0, ge=-1e6, le=1e6, alias="blockedPressurePa",
    )


class _FaultGpsPositionJump(StrictModel):
    """J-FAULT.1.6 (Phase 1, taxonomy A.6, 2026-06-06) — GPS position
    jump fault (multipath / urban-canyon simulation). From
    ``t_start_s`` onward, ``GpsModel::sample()`` adds the NED offset
    ``(delta_n_m, delta_e_m, delta_d_m)`` to the published position.
    Velocity is unaffected (the Doppler measurement is independent of
    the pseudorange that multipath corrupts).

    No end time — the jump persists until the end of the run. To
    bound it in time, the operator pairs it with a ``_FaultGpsDropout``
    window (the dropout flips ``is_new = false`` so the EKF wrapper
    rejects the corrupted-then-suppressed sample).

    Wire shape: 4 fields (t_start_s + 3 NED deltas in metres). The
    ``_at_least_one_axis_nonzero`` validator rejects all-zero
    configurations (the fault is then a no-op; the operator probably
    forgot to set the offset and we shouldn't silently consume the
    block — Rule #13 mirror at the Pydantic boundary).

    Bounds: the per-axis ``Field(..., ge=-1e6, le=1e6)`` clamps catch
    obviously-bogus values (1000 km offset = the operator is
    confused about NED units). The C++ injector itself does not
    clamp — Rule #20 keeps the data path pure additive. The
    operator-facing wizard slider has tighter bounds (±5 km) per
    PHYSICAL_ENVELOPE.
    """

    t_start_s: float = Field(..., ge=0, alias="tStartS")
    delta_n_m: float = Field(..., ge=-1e6, le=1e6, alias="deltaNM")
    delta_e_m: float = Field(..., ge=-1e6, le=1e6, alias="deltaEM")
    delta_d_m: float = Field(..., ge=-1e6, le=1e6, alias="deltaDM")

    @model_validator(mode="after")
    def _at_least_one_axis_nonzero(self) -> "_FaultGpsPositionJump":
        """Reject all-zero offset configurations (the fault is then a
        no-op — the operator probably forgot to set the deltas and we
        shouldn't silently drop the fault). Rule #13 mirror: fail
        loud at the Pydantic boundary, don't quietly accept a no-op
        block that the C++ injector then ignores.
        """
        if (
            self.delta_n_m == 0.0
            and self.delta_e_m == 0.0
            and self.delta_d_m == 0.0
        ):
            raise ValueError(
                "_FaultGpsPositionJump requires at least one non-zero "
                "NED offset (delta_n_m, delta_e_m, delta_d_m all zero "
                "makes the fault a no-op; either set an offset or omit "
                "the fault block)."
            )
        return self


class _FaultImuBiasWalk(StrictModel):
    """J-FAULT.1.5 (Phase 1, taxonomy A.5, 2026-06-06) — IMU bias linear
    drift fault. From ``t_start_s`` onward, each accel/gyro axis drifts
    LINEARLY at the configured rate (m/s²/s for accel, rad/s/s for gyro).

    Modelling note: the FAULT_TAXONOMY.yaml A.5 description mentions
    Brownian random walk as the canonical model; we ship the
    deterministic linear variant in this session because it captures
    the same EKF bias-stationarity defeat with a stateless apply (no
    dt/rng) — see ``ImuBiasWalkFaultInjector`` design rationale.

    Envelope (per-axis drift rate): bounded to ±0.5 m/s²/s for accel
    (≈ 1.8 km/h/s of perceived horizontal-velocity drift) and ±0.5
    rad/s/s for gyro (≈ 28.6 deg/s/s of perceived attitude-rate
    drift). These are intentionally aggressive — the failure-mode
    envelope is operator-authored adversarial scenarios, not nominal
    chip degradation (which is 100-1000× smaller). The wizard slider
    caps to ±0.5 by default; API callers can request smaller values
    for nominal-degradation simulation.
    """

    t_start_s: float = Field(..., ge=0, alias="tStartS")
    # Per-axis accel drift rates (m/s²/s). Default 0 ⇒ axis inert.
    accel_drift_x_m_s2_per_s: float = Field(
        0.0, ge=-0.5, le=0.5, alias="accelDriftXMS2PerS",
    )
    accel_drift_y_m_s2_per_s: float = Field(
        0.0, ge=-0.5, le=0.5, alias="accelDriftYMS2PerS",
    )
    accel_drift_z_m_s2_per_s: float = Field(
        0.0, ge=-0.5, le=0.5, alias="accelDriftZMS2PerS",
    )
    # Per-axis gyro drift rates (rad/s/s). Default 0 ⇒ axis inert.
    gyro_drift_x_rad_s_per_s: float = Field(
        0.0, ge=-0.5, le=0.5, alias="gyroDriftXRadSPerS",
    )
    gyro_drift_y_rad_s_per_s: float = Field(
        0.0, ge=-0.5, le=0.5, alias="gyroDriftYRadSPerS",
    )
    gyro_drift_z_rad_s_per_s: float = Field(
        0.0, ge=-0.5, le=0.5, alias="gyroDriftZRadSPerS",
    )

    @model_validator(mode="after")
    def _at_least_one_axis_drifts(self) -> "_FaultImuBiasWalk":
        """Reject all-zero drift configurations (the fault is then a
        no-op — the operator probably forgot to set the rates and we
        should fail loud rather than silently drop the fault). The C++
        injector still copes with all-zero (apply() adds zero, which
        is the identity) but at the Pydantic boundary we want clear
        operator intent."""
        rates = (
            self.accel_drift_x_m_s2_per_s,
            self.accel_drift_y_m_s2_per_s,
            self.accel_drift_z_m_s2_per_s,
            self.gyro_drift_x_rad_s_per_s,
            self.gyro_drift_y_rad_s_per_s,
            self.gyro_drift_z_rad_s_per_s,
        )
        if all(r == 0.0 for r in rates):
            raise ValueError(
                "_FaultImuBiasWalk requires at least one non-zero "
                "drift rate (all six axes set to 0 makes the fault a "
                "no-op; either set a rate or omit the fault block)."
            )
        return self


class SensorFaultInjection(StrictModel):
    """Optional fault injection scenarios (Rule #12 adversarial).

    All four sub-faults became operator-facing in J-GNC-LIVE-LAB.FAULT
    (2026-06-06) via ``GncFaultInjectionPanel`` — backend hooks (Pydantic
    validator + ``sensor_resolver.apply_sensor_faults_to_noisy_config`` +
    C++ ``ImuModel`` / ``GpsModel`` / ``MagModel`` ``corrupt()``) shipped
    in J-SENSOR-FAULT-INJECTION (2026-06-04). See
    ``FAULT_INJECTION_MASTER_PLAN.md::§0.5 UI Consumer Map`` for the
    per-phase activation schedule that adds further sub-faults to the
    editor as later phases land.
    """
    gyro_stuck: Optional[_FaultGyroStuck] = Field(
        None, alias="gyroStuck",
        description=(
            "Gyro stuck-at-value fault scenario (Rule #12 adversarial). "
            "From t_start_s onward, the named axis (x/y/z) reads a frozen "
            "value (the last sample at activation), defeating EKF gyro "
            "fusion on that axis. Consumer: ``sensor_resolver.apply_sensor_"
            "faults_to_noisy_config`` → C++ ``ImuModel::corrupt`` + "
            "``GncFaultInjectionPanel`` (J-GNC-LIVE-LAB.FAULT) + "
            "``py_glue/tests/test_sensor_fault_injection.py``."
        ),
        **audience("operator"),
    )
    gps_dropout: Optional[_FaultGpsDropout] = Field(
        None, alias="gpsDropout",
        description=(
            "GPS dropout window fault scenario (Rule #12 adversarial). "
            "Between t_start_s and t_end_s, the GPS fix is rejected "
            "(simulates jamming / canopy occlusion / antenna shadowing). "
            "Consumer: ``sensor_resolver`` → C++ ``GpsModel::corrupt`` + "
            "``GncFaultInjectionPanel`` (J-GNC-LIVE-LAB.FAULT) + tests."
        ),
        **audience("operator"),
    )
    mag_anomaly: Optional[_FaultMagAnomaly] = Field(
        None, alias="magAnomaly",
        description=(
            "Magnetometer anomaly (heading bias) fault scenario (Rule #12 "
            "adversarial). From t_start_s onward, magnitude_deg is added "
            "to the magnetic heading (simulates ferrous-payload bias or "
            "local magnetic anomaly). Consumer: ``sensor_resolver`` → C++ "
            "``MagModel::corrupt`` + ``GncFaultInjectionPanel`` + tests."
        ),
        **audience("operator"),
    )
    imu_saturate: Optional[_FaultImuSaturate] = Field(
        None, alias="imuSaturate",
        description=(
            "IMU saturation window fault scenario (Rule #12 adversarial). "
            "Between t_start_s and t_end_s, both accel and gyro outputs "
            "clip at the chip's dynamic-range limits (simulates a hard "
            "manoeuvre exceeding the FSR). Consumer: ``sensor_resolver`` → "
            "C++ ``ImuModel::corrupt`` saturation branch + "
            "``GncFaultInjectionPanel`` (J-GNC-LIVE-LAB.FAULT) + tests."
        ),
        **audience("operator"),
    )
    imu_bias_walk: Optional[_FaultImuBiasWalk] = Field(
        None, alias="imuBiasWalk",
        description=(
            "J-FAULT.1.5 — IMU bias linear drift fault scenario "
            "(taxonomy A.5, Rule #12 adversarial). From t_start_s "
            "onward, each accel/gyro axis is offset by "
            "`rate · (t_now - t_start_s)` — a slow LINEAR drift that "
            "defeats the EKF bias-state stationarity assumption. "
            "Models chip degradation accumulating over the run. "
            "Consumer: ``sensor_resolver.apply_sensor_faults_to_noisy_config`` "
            "→ C++ ``ImuBiasWalkFaultInjector::apply`` (called by "
            "``ImuModel::corrupt`` as the FIRST fault layer, before "
            "gyro_stuck + saturate — matches the physical signal-path "
            "order: bias drift sits in the analog signal, FSR clipping "
            "is the last thing the ADC applies) + "
            "``GncFaultInjectionPanel`` (J-FAULT.1.5 UI sub-section) + "
            "``test_sensor_fault_injection.py``. The deterministic "
            "linear model is shipped today; a future J-FAULT.1.5-"
            "BROWNIAN follow-up may add the true random-walk variant "
            "from the taxonomy parenthetical."
        ),
        **audience("operator"),
    )
    baro_drift: Optional[_FaultBaroDrift] = Field(
        None, alias="baroDrift",
        description=(
            "J-FAULT.1.7 — Barometer linear drift fault scenario "
            "(taxonomy A.7, Rule #12 adversarial). From t_start_s "
            "onward, BaroModel sample is offset by "
            "`pressure_drift_pa_per_s · (t - t_start_s)` on the "
            "pressure channel and (independently) "
            "`altitude_drift_m_per_s · (t - t_start_s)` on the "
            "altitude channel. Tests the EKF altitude channel "
            "without GPS aiding — a 1 Pa/s drift over 60s = ~5m "
            "altitude error, which biases the EKF below typical "
            "3-sigma gates. Consumer: ``sensor_resolver.apply_"
            "sensor_faults_to_noisy_config`` → C++ "
            "``BaroDriftFaultInjector::apply`` (called by "
            "``BaroModel::sample`` after the passthrough write) + "
            "``GncFaultInjectionPanel`` (J-FAULT.1.7 UI sub-section) "
            "+ ``test_sensor_fault_injection.py``. **SCOPE NOTE**: "
            "the fault is operator-authorable, wire-validated, and "
            "C++-functionally tested at the BaroModel layer, but "
            "NoisyTruthNavigation does NOT yet instantiate "
            "BaroModel (J-R7.9.6 wires the model into the EKF "
            "altitude channel). Until J-R7.9.6 lands, the fault is "
            "verified at the model layer only — it does not yet "
            "affect the live EKF altitude state in a run. All-zero "
            "rates rejected at the Pydantic boundary (Rule #13 "
            "mirror — fail loud on no-op fault config)."
        ),
        **audience("operator"),
    )
    pitot_blocked: Optional[_FaultPitotBlocked] = Field(
        None, alias="pitotBlocked",
        description=(
            "J-FAULT.1.8 — Pitot static-line blockage fault scenario "
            "(taxonomy A.8, Rule #12 adversarial). From t_start_s "
            "onward, PitotModel sample's ``diff_pressure_pa`` is "
            "FORCED (replaced, not added) to ``blocked_pressure_pa`` "
            "(default 0 = total blockage; non-zero = partial "
            "blockage simulating an ice plug freezing the reading "
            "at a fixed value). Tests the EKF airspeed channel + "
            "the FDIR airspeed-anomaly detector (Phase 12) — when "
            "the EKF relies on pitot for true airspeed, a sudden "
            "zero or fixed reading should be caught by an SNR / "
            "rate-of-change gate before it destabilises the "
            "controller (which divides by airspeed for lift "
            "coefficient). Consumer: ``sensor_resolver.apply_"
            "sensor_faults_to_noisy_config`` → C++ "
            "``PitotBlockedFaultInjector::apply`` (called by "
            "``PitotModel::sample`` after the passthrough write) + "
            "``GncFaultInjectionPanel`` (J-FAULT.1.8 UI sub-section) "
            "+ ``test_sensor_fault_injection.py``. **EXECUTION GATE**: "
            "NoisyTruthNavigation does not instantiate PitotModel, so "
            "POST /api/runs rejects this block with 422 rather than "
            "claiming an EKF airspeed effect. The UI disables new "
            "authoring while allowing a persisted legacy block to be "
            "disarmed. The typed model remains readable for draft and "
            "model-level test compatibility."
        ),
        **audience("operator"),
    )
    gps_position_jump: Optional[_FaultGpsPositionJump] = Field(
        None, alias="gpsPositionJump",
        description=(
            "J-FAULT.1.6 — GPS position-jump fault scenario "
            "(taxonomy A.6, Rule #12 adversarial). From t_start_s "
            "onward, GpsModel::sample() adds a fixed NED offset "
            "(delta_n_m, delta_e_m, delta_d_m) to the published "
            "position; velocity is unaffected (Doppler is "
            "independent of the pseudorange that multipath "
            "corrupts). Simulates urban-canyon multipath / a bad "
            "ephemeris fix. Tests the EKF innovation chi² gate "
            "(if the gate is too loose, the EKF position state "
            "takes a step that destabilises downstream guidance). "
            "Consumer: ``sensor_resolver.apply_sensor_faults_to_noisy_config`` "
            "→ C++ ``GpsPositionJumpFaultInjector::apply`` (called "
            "by ``GpsModel::sample`` BEFORE the dropout injector — "
            "physical signal path: signal arrives corrupted, then "
            "an optional SNR/chi² gate decides publication) + "
            "``GncFaultInjectionPanel`` (J-FAULT.1.6 UI sub-section) + "
            "``test_sensor_fault_injection.py``. To bound in time, "
            "pair with a ``gpsDropout`` window (dropout flips "
            "is_new = false so the EKF wrapper rejects the now-"
            "corrupted sample). All-zero offset rejected at the "
            "Pydantic boundary (Rule #13 mirror — fail loud on "
            "no-op fault config)."
        ),
        **audience("operator"),
    )

    @model_validator(mode="after")
    def _reject_ambiguous_gps_publication_faults(self) -> "SensorFaultInjection":
        """A dropped fix cannot simultaneously deliver a position jump.

        The native signal order applies the jump before the dropout gate.  If
        both are armed, the result depends on window overlap and a persistent
        jump may suddenly become visible when the dropout ends.  That is not a
        single, auditable failure mode, so require two separate experiments.
        """
        if self.gps_dropout is not None and self.gps_position_jump is not None:
            raise ValueError(
                "gps_dropout and gps_position_jump cannot be armed in the same "
                "run: dropout suppresses publication of the corrupted fix. "
                "Run them as separate experiments so the filter input is unambiguous."
            )
        return self


class _FaultServoStuck(StrictModel):
    """J-FAULT.2.1 (Phase 2, taxonomy B.1, 2026-06-06) — single fin servo
    locks at a fixed angle from ``t_start_s`` onward. Tests cross-axis
    allocator compensation + Rule #18 controller robustness to actuator
    loss. Reuses the R4.4.3 ``ActuatorModel::jam_fin`` mechanism (the
    injector is the trigger, the dynamics primitive is the mechanism —
    Rule #23). Consumer: ``actuator_resolver.build_actuator_fault_config``
    → C++ ``ServoStuckFaultInjector::apply`` (called by
    ``ActuatorFaultManager::step`` BEFORE ``actuator_->update`` each tick)
    + ``GncFaultInjectionPanel`` (Actuators group) + ``py_glue/tests/
    test_actuator_fault_injection.py``.
    """

    t_start_s: float = Field(..., ge=0, alias="tStartS")
    # n_actuators is hard-clamped to 4 in presets.build_simulator (0-based),
    # so a valid fin index is 0..3 (Rule #13 — reject out-of-range at the
    # boundary before it reaches the C++ jam_fin which raises out_of_range).
    fin_idx: int = Field(..., ge=0, le=3, alias="finIdx")
    # Sanity envelope (Rule #32): ±90° covers any fin servo; the C++
    # ActuatorModel further clamps to its own delta_max / delta_min.
    jam_angle_rad: float = Field(..., ge=-1.5708, le=1.5708, alias="jamAngleRad")


class _FaultRcsStuckOpen(StrictModel):
    """J-FAULT.2.4 (Phase 2, taxonomy B.6, 2026-06-06) — single RCS
    thruster's valve fails open from ``t_start_s``, bleeding gas
    continuously at ``force_N`` regardless of the controller's command.

    Tests the allocator's response to an uncommanded body force +
    torque (the stuck thruster's position_body × force_N moment
    couples into the attitude loop) + the tank-budget invariant
    (depleted-tank check still gates the stuck-open thruster) +
    Rule #18 controller robustness to a permanent disturbance
    accumulating over the run.

    REUSES the ``ColdGasRcsModel::stick_open(idx, force_N)`` mechanism
    (the injector is the trigger, the model primitive is the
    mechanism — Rule #23). Same reuse pattern as B.1/B.2 servo_stuck/
    runaway which reuse ``ActuatorModel::jam_fin``.

    Bounds:
      * ``thruster_idx`` ∈ [0, 15] (typical SLV bus + tac-missile
        attitude RCS have 4-12 thrusters; 15 is a safety margin —
        the C++ model further bounds-checks against the live
        ``n_thrusters()``).
      * ``force_N`` ∈ (0, 1e4] — > 10 kN exceeds any tactical RCS
        thruster (Sutton & Biblarz *Rocket Propulsion Elements* §18.5
        typical attitude thrusters: 1-100 N for missiles, 100-1000 N
        for SLV bus modules). Rejecting zero is Rule #13: a zero-force
        stuck-open is a silent no-op — refuse at the boundary.

    Consumer: ``actuator_resolver.build_actuator_fault_config`` → C++
    ``RcsStuckOpenFaultInjector::apply`` (called by
    ``ActuatorFaultManager::step`` BEFORE the next RCS command tick
    when the host vehicle has an RCS model attached) +
    ``GncFaultInjectionPanel`` (Actuators group, 4th sub-section) +
    ``py_glue/tests/test_actuator_fault_injection.py``.
    """

    t_start_s: float = Field(..., ge=0, alias="tStartS")
    thruster_idx: int = Field(..., ge=0, le=15, alias="thrusterIdx")
    # force_N MUST be > 0 (Rule #13 — a zero-force stuck valve produces
    # no signature, refuse the no-op at the boundary). The upper bound
    # 1e4 N is a safety margin above typical 100-1000 N SLV-class
    # attitude thrusters (Sutton & Biblarz §18.5).
    force_N: float = Field(..., gt=0.0, le=1.0e4, alias="forceN")


class _FaultRcsFailedOff(StrictModel):
    """J-FAULT.2.4 (Phase 2, taxonomy B.7, 2026-06-06) — single RCS
    thruster's valve fails closed (or solenoid driver blows) from
    ``t_start_s``. The thruster stops responding to ON commands
    entirely.

    Tests loss of control authority in the direction served by the
    failed thruster (typical RCS layouts have 4-12 thrusters in
    ±X/±Y/±Z pairs — losing one cuts authority in that direction by
    50% or completely if no opposing thruster covers it) + the
    allocator's response to a permanent actuator-loss (Rule #18
    controller robustness — analogous to losing a fin servo but on
    the RCS axis).

    REUSES the ``ColdGasRcsModel::set_failed_off(idx, True)``
    mechanism (Rule #23 — the injector is the trigger, the model
    primitive is the mechanism). Two fields only — no ``force_N`` /
    magnitude because the fault IS the absence of thrust.

    Bounds:
      * ``thruster_idx`` ∈ [0, 15] — same envelope as
        ``_FaultRcsStuckOpen``.

    Composition contract: setting BOTH ``rcs_stuck_open`` AND
    ``rcs_failed_off`` on the SAME thruster_idx is a state
    contradiction; the C++ model resolves it by letting failed_off
    WIN (matches real hardware: a blown driver is dead even if the
    valve is mechanically stuck open — no propellant reaches the
    chamber). The default UI seeds pick different ``thruster_idx``
    values to avoid this case.

    Consumer: ``actuator_resolver.build_actuator_fault_config`` → C++
    ``RcsFailedOffFaultInjector::apply`` + ``GncFaultInjectionPanel``
    (Actuators group, 5th sub-section) +
    ``py_glue/tests/test_actuator_fault_injection.py``.
    """

    t_start_s: float = Field(..., ge=0, alias="tStartS")
    thruster_idx: int = Field(..., ge=0, le=15, alias="thrusterIdx")


class _FaultCombustionInstability(StrictModel):
    """J-FAULT.3.5 (Phase 3, taxonomy C.7, 2026-06-06) — high-frequency
    chamber-pressure oscillation modulating the thrust scalar by an
    acoustic-band sinusoid + broadband random noise component. Tests
    the autopilot's notch filter design + the structural-mode observer's
    robustness to combustion chamber pressure oscillations (longitudinal
    L*, tangential T1/T2, radial — typical 100 Hz to 5 kHz on
    liquid/hybrid engines).

    Mathematical model (mirror of C++
    ``CombustionInstabilityFaultInjector::apply_modulation``):

        multiplier(t) = amplitude_pct · sin(2π·frequency_hz·(t - t_start_s))
                        + noise_sigma_pct · η(t)

    where η(t) ~ N(0, 1) is an IID standard-normal draw from the
    EngineFaultManager's deterministic RNG (Rule #20 — two runs with the
    same operator config produce bit-identical waveforms).

    Companion to the permanent-physics C.6 ``_FaultPogo`` (lives in
    ``ActuatorFaultInjection`` because it's permanent flight_essential
    physics) — both modulate thrust, but the physics + lifetime + DAL
    classification differ:

      * Pogo (C.6, DAL A) — permanent self-excited oscillation from
        propellant-line ↔ structural feedback. Persists for the rest of
        the run. FCS / FDIR must observe + suppress.
      * Combustion instability (C.7, DAL B) — combustion chamber acoustic
        mode amplifying noise. Transient: operator picks a defined window
        via t_start_s / t_end_s. Resets cleanly on Monte Carlo trial.

    Consumer: ``engine_resolver.build_engine_fault_config`` → C++
    ``CombustionInstabilityFaultInjector`` (Pattern B — scalar multiplier
    accumulator) → ``EngineFaultManager::step`` → Simulator multiplies
    propulsion thrust by ``(1 + multiplier)`` post-evaluate.
    """

    t_start_s: float = Field(..., ge=0, alias="tStartS")
    t_end_s: float = Field(0.0, ge=0, alias="tEndS")
    # Acoustic frequency window. Below 100 Hz overlaps the Pogo regime
    # (C.6 — different physics); above 5000 Hz is past the Helmholtz +
    # tangential-mode ceiling for realistic combustion chamber geometry.
    frequency_hz: float = Field(500.0, gt=0.0, le=5000.0, alias="frequencyHz")
    # Peak amplitude as fraction of nominal thrust. 0 = no sinusoid.
    # 0.5 = ±50%, already catastrophic for any liquid rocket; we cap at
    # this value to catch unit-confusion (operator typing "10" for "10%").
    amplitude_pct: float = Field(0.10, ge=0.0, le=0.5, alias="amplitudePct")
    # Broadband random component σ (fraction of nominal thrust).
    # Independent of the sinusoid (different physical origin —
    # turbulent combustion noise vs acoustic mode resonance).
    noise_sigma_pct: float = Field(0.02, ge=0.0, le=0.5,
                                    alias="noiseSigmaPct")

    @model_validator(mode="after")
    def _validate_envelope(self) -> "_FaultCombustionInstability":
        # Rule #13 mirror — refuse non-finite + invalid envelopes at the
        # boundary so the C++ apply_modulation()'s NaN-safe guard never
        # has to fire on operator input.
        import math

        for name, value in (
            ("t_start_s", self.t_start_s),
            ("t_end_s", self.t_end_s),
            ("frequency_hz", self.frequency_hz),
            ("amplitude_pct", self.amplitude_pct),
            ("noise_sigma_pct", self.noise_sigma_pct),
        ):
            if not math.isfinite(value):
                raise ValueError(
                    f"_FaultCombustionInstability.{name} must be finite "
                    f"(got {value!r}). NaN/Inf would silently make the "
                    "fault a no-op (C++ is_active check)."
                )
        if self.t_end_s > 0.0 and self.t_end_s < self.t_start_s:
            raise ValueError(
                "_FaultCombustionInstability.t_end_s must be >= t_start_s "
                f"when > 0 (t_end_s={self.t_end_s!r} < "
                f"t_start_s={self.t_start_s!r}). Set t_end_s=0 for a "
                "persistent event."
            )
        return self


class _FaultThrustScale(StrictModel):
    """J-FAULT.3.2 (Phase 3, taxonomy C.2 + C.3 combined, 2026-06-06) —
    thrust under-performance (scale < 1.0) + over-performance (scale >
    1.0) bundled into ONE sub-fault parameterised by a scale factor.
    The operator picks the direction via the SCALAR ``scale`` value:

      * ``scale ∈ (0, 1)`` ⇒ C.2 under-performance (motor underperforms)
      * ``scale == 1.0``   ⇒ no-op degenerate (allowed for completeness)
      * ``scale ∈ (1, 5]`` ⇒ C.3 over-performance (motor overshoots)

    Pattern A injector — direct engine mutation via the NEW
    ``IPropulsionSource::set_thrust_scale_override(t_start, t_end,
    scale)`` hook (mirrors C.1 flameout's
    ``set_burn_terminator_s`` mechanism). PropulsionModel multiplies
    BOTH ``thrust`` AND ``mass_flow`` by ``scale`` inside ``evaluate()``
    so Isp = F / (m_dot · g0) is preserved (the operator authored an
    engine-performance perturbation, not a propellant chemistry change).

    Tests:
      * the controller's response to graceful thrust drop / surge
        (the autopilot must trim out the resulting trajectory deviation
        via fin/TVC/RCS allocation),
      * Rule #17 acceptance metrics under reduced/elevated propulsion
        authority (apogee + downrange shortfall/excess + max-Q shift),
      * the FDIR's performance-anomaly detection logic (motor thrust
        observable via chamber pressure when instrumented).

    Bounds:
      * ``t_start_s`` ≥ 0, ``t_end_s`` ≥ 0 (``t_end_s == 0`` ⇒ persistent
        for the rest of the burn — matches C.7 sentinel for wire-
        contract consistency).
      * ``scale`` strictly positive (must be > 0 — negative or zero
        would invert/zero the thrust which is non-physical) and bounded
        above by 5.0 (catches unit-confusion — operator typing "50" for
        "+50%" otherwise passes).
      * Pydantic validator additionally rejects NaN / Inf (Rule #13
        mirror) and inverted windows (``t_end_s < t_start_s``).

    Consumer: ``engine_resolver.build_engine_fault_config`` → C++
    ``ThrustScaleFaultInjector::apply`` (called by
    ``EngineFaultManager::step`` BEFORE the per-tick
    ``propulsion_->evaluate`` query) + ``GncFaultInjectionPanel``
    (Engine group, 3rd sub-section after flameout + combustion
    instability) + ``py_glue/tests/test_engine_fault_injection.py``.

    Why combined (C.2 + C.3 in ONE class)
    ─────────────────────────────────────

    The taxonomy splits under-performance from over-performance for
    reporting / acceptance-metric clarity, but the mechanism is byte-
    identical: both flip the SAME engine hook with the SAME data
    shape, just on opposite sides of 1.0. Spinning up two separate
    POD types + two Pydantic classes + two Vue sub-sections would
    triple the wire surface area for zero functional difference.
    Rule #23 (reusability) + Rule #24 (open-closed extension) favour
    the combined shape: the operator picks the direction via the
    SCALAR ``scale`` value, not via two parallel sub-faults. This
    matches the precedent set by other "configurable polarity"
    faults in JIHAD (e.g. ``_FaultPogo`` damping_ratio — positive =
    stable decay, negative = unstable growth, SAME POD).
    """

    t_start_s: float = Field(..., ge=0, alias="tStartS")
    t_end_s: float = Field(0.0, ge=0, alias="tEndS")
    # scale strictly positive, capped at 5× to catch unit-confusion.
    # 0 or negative would invert thrust which is non-physical; 5×
    # already represents a catastrophic over-performance (most tactical
    # motors can't exceed ~1.5× nominal without structural failure).
    scale: float = Field(1.0, gt=0.0, le=5.0, alias="scale")

    @model_validator(mode="after")
    def _validate_envelope(self) -> "_FaultThrustScale":
        # Rule #13 mirror — refuse non-finite + invalid envelopes at the
        # boundary so the C++ apply()'s defensive guards never have to
        # fire on operator input.
        import math

        for name, value in (
            ("t_start_s", self.t_start_s),
            ("t_end_s", self.t_end_s),
            ("scale", self.scale),
        ):
            if not math.isfinite(value):
                raise ValueError(
                    f"_FaultThrustScale.{name} must be finite "
                    f"(got {value!r}). NaN/Inf would silently make the "
                    "fault a no-op (C++ is_active check)."
                )
        if self.t_end_s > 0.0 and self.t_end_s < self.t_start_s:
            raise ValueError(
                "_FaultThrustScale.t_end_s must be >= t_start_s when > 0 "
                f"(t_end_s={self.t_end_s!r} < t_start_s={self.t_start_s!r}). "
                "Set t_end_s=0 for a persistent event."
            )
        return self


class _FaultThrustAsymmetry(StrictModel):
    """J-FAULT.3.2 (Phase 3, taxonomy C.4, 2026-06-06) — multi-nozzle
    differential producing a body-frame side-force vector that the
    autopilot must trim via fin/TVC/RCS allocation. Unlike C.2/C.3
    which scale a SCALAR thrust along the body X axis, C.4 injects a
    VECTOR side force on body Y and/or Z.

    Pattern C injector (NEW dispatch style added J-FAULT.3.2) —
    ``apply_side_force(t, out_force_body_N, rng)`` on
    ``IEngineFaultInjector`` (default no-op for all other injectors).
    The manager accumulates the vector each tick into
    ``side_force_body_N_`` + exposes it via
    ``EngineFaultManager::side_force_body_N()``. The Simulator-side
    consumption of the accumulated vector (adding it to the body-frame
    force before RK4 integration) is the OPEN scope for J-FAULT.3.2 —
    tracked in ``MOCK_DEBT.yaml::thrust-asymmetry-simulator-wire-
    pending`` for the J-FAULT.3.2-WIRE-SIMULATOR follow-up.

    Why a SEPARATE sub-fault (NOT folded into _FaultThrustScale)
    ────────────────────────────────────────────────────────────

    C.2 / C.3 perturb a SCALAR (engine thrust magnitude along body X).
    C.4 perturbs a VECTOR (lateral force on body Y / Z). The data
    shapes differ + the mechanism differs (set_thrust_scale_override vs
    apply_side_force accumulator). Folding C.4 into the same POD as
    C.2/C.3 would force every consumer of "thrust scale" to also
    handle 2 unused force components — Rule #23 (reusability) and
    Rule #28 (Liskov non-pure interface) favour the SEPARATE POD with
    a SEPARATE injector. The two faults DO compose: an operator can
    arm a thrust under-performance + a body-Y side force at the same
    time (each contributes to its own accumulator).

    Realism note: most catalog rockets today are single-nozzle (no
    natural source of true thrust asymmetry from "multi-nozzle
    differential"). C.4 still has value as a TEST of the autopilot's
    trim-out logic — the operator authors a known side-force step and
    verifies the controller can compensate within the acceptance
    metrics (rise time / settling time / cross-coupling — Rule #17).
    The catalog will gain multi-nozzle configurations (clustered SRBs,
    Falcon-class engine clusters) as J-CATALOG.MULTI-NOZZLE lands; C.4
    becomes the founding fault for that envelope.

    Bounds:
      * ``t_start_s`` ≥ 0, ``t_end_s`` ≥ 0 (``t_end_s == 0`` ⇒ persistent).
      * ``side_force_body_y_N`` / ``side_force_body_z_N`` ∈ [-1e6, +1e6]
        Newtons. The 1 MN ceiling is far above any tactical motor
        (Falcon 9 first stage produces ~7 MN total thrust on 9 engines
        — a "differential" larger than 1 MN per nozzle is physically
        absurd) so the cap catches unit-confusion (operator typing
        "1000000" for "1000 kN") without restricting realistic test
        scenarios.
      * Pydantic validator additionally rejects NaN / Inf and inverted
        windows.

    Consumer: ``engine_resolver.build_engine_fault_config`` → C++
    ``ThrustAsymmetryFaultInjector::apply_side_force`` (called by
    ``EngineFaultManager::step``) + ``GncFaultInjectionPanel`` (Engine
    group, 4th sub-section) + ``py_glue/tests/test_engine_fault_
    injection.py``.
    """

    t_start_s: float = Field(..., ge=0, alias="tStartS")
    t_end_s: float = Field(0.0, ge=0, alias="tEndS")
    # Lateral side-force components, bounded ±1e6 N (1 MN) to catch
    # unit-confusion. Default 0 = inert until the operator authors a
    # real value.
    side_force_body_y_N: float = Field(
        0.0, ge=-1.0e6, le=1.0e6, alias="sideForceBodyYN"
    )
    side_force_body_z_N: float = Field(
        0.0, ge=-1.0e6, le=1.0e6, alias="sideForceBodyZN"
    )

    @model_validator(mode="after")
    def _validate_envelope(self) -> "_FaultThrustAsymmetry":
        # Rule #13 mirror — refuse non-finite + invalid envelopes at the
        # boundary.
        import math

        for name, value in (
            ("t_start_s", self.t_start_s),
            ("t_end_s", self.t_end_s),
            ("side_force_body_y_N", self.side_force_body_y_N),
            ("side_force_body_z_N", self.side_force_body_z_N),
        ):
            if not math.isfinite(value):
                raise ValueError(
                    f"_FaultThrustAsymmetry.{name} must be finite "
                    f"(got {value!r}). NaN/Inf would silently make the "
                    "fault a no-op (C++ is_active check)."
                )
        if self.t_end_s > 0.0 and self.t_end_s < self.t_start_s:
            raise ValueError(
                "_FaultThrustAsymmetry.t_end_s must be >= t_start_s when > 0 "
                f"(t_end_s={self.t_end_s!r} < t_start_s={self.t_start_s!r}). "
                "Set t_end_s=0 for a persistent event."
            )
        return self


class _FaultFlameout(StrictModel):
    """J-FAULT.3.1 (Phase 3 founding, taxonomy C.1, 2026-06-06) — engine
    quits before the thrust curve naturally completes. The motor
    produces zero thrust + zero mass flow once `t_motor_clock >=
    t_start_s` (motor clock = sim time minus the drop-delay offset,
    matching `PropulsionInputs::t_s`).

    Tests:
      * the controller's response to sudden loss of propulsion
        authority (the autopilot must trim out the resulting unbalanced
        forces using fin / TVC / RCS allocation),
      * the FDIR's flameout detection logic (motor_on transition
        observable via thrust threshold + ChamberPressure when
        instrumented),
      * the trajectory degradation under early cutoff (apogee /
        downrange shortfall — Rule #17 acceptance metrics under fault).

    REUSES the ``IPropulsionSource::set_burn_terminator_s(t)`` hook
    (the injector is the trigger, the propulsion primitive is the
    mechanism — Rule #23). Today honoured by ``PropulsionModel`` (the
    static-curve concrete that covers all 38/38 catalog rockets per
    AGENTS.md §6.3); air-breathing / live-engine sources inherit the
    default no-op behaviour (wider-sweep tracker).

    Bounds:
      * ``t_start_s`` ≥ 0 — `0` is a legitimate "flameout at ignition"
        scenario (catastrophic case the operator may want to test).
      * Pydantic validator also rejects NaN / Inf (Rule #13 — non-finite
        would short-circuit the C++ ``is_active(t_now_s)`` check via
        ``std::isfinite`` but a loud refusal at the boundary is better
        than a silent runtime no-op).

    Consumer: ``engine_resolver.build_engine_fault_config`` → C++
    ``FlameoutFaultInjector::apply`` (called by
    ``EngineFaultManager::step`` BEFORE the per-tick
    ``propulsion_->evaluate`` query) + ``GncFaultInjectionPanel``
    (Engine group, 1st sub-section) +
    ``py_glue/tests/test_engine_fault_injection.py``.
    """

    t_start_s: float = Field(..., ge=0, alias="tStartS")

    @model_validator(mode="after")
    def _t_start_is_finite(self) -> "_FaultFlameout":
        # Rule #13 mirror — refuse non-finite at the boundary. The C++
        # `is_active()` already guards via `std::isfinite`, but a loud
        # refusal at the Pydantic boundary surfaces the bad input to
        # the operator instead of silently making the fault a no-op.
        import math

        if not math.isfinite(self.t_start_s):
            raise ValueError(
                "_FaultFlameout.t_start_s must be finite + >= 0 "
                f"(got {self.t_start_s!r}). NaN/Inf would silently "
                "make the flameout a no-op (C++ is_active check)."
            )
        return self


class _FaultNozzleBurnThrough(StrictModel):
    """J-FAULT.3.3 (Phase 3 sub-session C.5, 2026-06-07) — nozzle
    erosion / heat soak progressively reduces effective thrust at a
    linear rate from ``t_start_s`` onward. The engine keeps firing
    but the exhaust velocity (Isp) declines as the throat / pintle
    erode, until the cumulative drop hits 99% (the model floor — beyond
    that the structural collapse regime starts).

    DISTINCT from companion engine faults:
      * C.1 flameout (``_FaultFlameout``) — instantaneous cutoff at one
        motor-clock instant ⇒ thrust + mass_flow drop to zero on the
        same tick. C.5 is GRADUAL — thrust decays linearly over time.
      * C.2/C.3 thrust_scale (``_FaultThrustScale``) — constant scale
        factor over a window ⇒ thrust steady at the scaled level. C.5
        is TIME-VARYING — the cumulative loss accumulates each second.
      * C.7 combustion_instability (``_FaultCombustionInstability``) —
        high-frequency sinusoidal + noise modulation. C.5 is MONOTONIC
        — strictly accumulating, no oscillation.

    Tests:
      * the controller's response to gradually decaying thrust authority
        (the autopilot must trim out the resulting altitude shortfall
        + Range / apogee degradation),
      * the FDIR's nozzle-erosion detection logic (chamber pressure +
        thrust threshold crossings),
      * Rule #17 trajectory metrics under progressive thrust loss
        (apogee / downrange / max-Q shortfall as the engine degrades).

    REUSES the ``IPropulsionSource::set_isp_degradation_rate(t_start,
    rate)`` hook (the injector is the trigger, the propulsion
    primitive is the mechanism — Rule #23). Today honoured by
    ``PropulsionModel`` (the static-curve concrete that covers all
    38/38 catalog rockets per AGENTS.md §6.3); air-breathing /
    live-engine sources inherit the default no-op behaviour
    (wider-sweep tracker).

    Bounds:
      * ``t_start_s`` ≥ 0 — `0` is a legitimate "nozzle pre-damaged at
        ignition" scenario (e.g. manufacturing defect testing).
      * ``rate_per_s`` ∈ (0, 1.0] — `gt=0` (zero rate would be a silent
        no-op never producing any loss) + `le=1.0` (more than 100% loss
        per second is faster than the 100 Hz simulator tick can
        resolve meaningfully; the C++ side clamps cumulative drop at
        99% but the rate envelope protects against operator unit-
        confusion typing "100" for "100% over 100 seconds").
      * Pydantic validator also rejects NaN / Inf (Rule #13 — non-finite
        would silently arm an uncontrolled or never-firing degradation).

    Approximation contract (Rule #34): linear cumulative drop with 99%
    clamp is a first-order model — see ``APPROXIMATION_REGISTRY.yaml::
    nozzle_burn_through_linear_thrust_loss`` (decision_class:
    advisory_only until J-FAULT.3.3.WIDER-SWEEP wires parity test
    against real motor erosion data).

    Consumer: ``engine_resolver.build_engine_fault_config`` → C++
    ``NozzleBurnThroughFaultInjector::apply`` (called by
    ``EngineFaultManager::step`` BEFORE the per-tick
    ``propulsion_->evaluate`` query) + ``GncFaultInjectionPanel``
    (Engine group, 5th sub-section) +
    ``py_glue/tests/test_engine_fault_injection.py``.
    """

    t_start_s: float = Field(..., ge=0, alias="tStartS")
    rate_per_s: float = Field(..., gt=0, le=1.0, alias="ratePerS")

    @model_validator(mode="after")
    def _all_fields_are_finite(self) -> "_FaultNozzleBurnThrough":
        # Rule #13 mirror — refuse non-finite at the boundary. The C++
        # `is_active()` + `set_isp_degradation_rate` already guard via
        # `std::isfinite`, but a loud refusal at the Pydantic boundary
        # surfaces the bad input to the operator instead of silently
        # making the fault a no-op (rate_per_s = +Inf would silently
        # clamp to 99% drop immediately at t_start_s).
        import math

        if not math.isfinite(self.t_start_s):
            raise ValueError(
                "_FaultNozzleBurnThrough.t_start_s must be finite + >= 0 "
                f"(got {self.t_start_s!r}). NaN/Inf would silently "
                "make the fault a no-op (C++ is_active check)."
            )
        if not math.isfinite(self.rate_per_s):
            raise ValueError(
                "_FaultNozzleBurnThrough.rate_per_s must be finite + > 0 "
                f"(got {self.rate_per_s!r}). NaN/Inf would silently "
                "disarm the schedule (C++ set_isp_degradation_rate "
                "defensive check)."
            )
        return self


class EngineFaultInjection(StrictModel):
    """J-FAULT.3.0 + J-FAULT.3.1 (Phase 3 founding) — optional engine
    / propulsion fault injection scenarios (Rule #12 adversarial,
    taxonomy C). Operator-facing via ``GncFaultInjectionPanel`` (Engine
    group).

    Backend: ``engine_resolver.build_engine_fault_config`` → C++
    ``EngineFaultConfig`` → ``Simulator.set_engine_fault_config``
    (attaches an ``EngineFaultManager`` that steps every armed injector
    BEFORE the per-tick ``propulsion_->evaluate`` query).

    Phase 3 follow-up sub-sessions extend this with thrust_anomaly
    (C.2/C.3/C.4) / nozzle_burn_through (C.5) / combustion_instability
    (C.7). C.6 pogo is PERMANENT structural physics (CATEGORY: flight_
    essential in ``core_cpp/src/dynamics/pogo_oscillation.cpp``) and is
    NOT routed through this holder — same separation as the B.5
    fin_loss / B.1-B.4 split in ``ActuatorFaultInjection``.

    Mirror of ``ActuatorFaultInjection`` (Phase 2 sibling).
    """

    flameout: Optional[_FaultFlameout] = Field(
        None,
        alias="flameout",
        description=(
            "C.1 flameout — engine quits at tStartS (motor clock). "
            "Forces zero thrust + zero mass flow via the "
            "``IPropulsionSource::set_burn_terminator_s`` hook (REUSES "
            "Rule #23 the existing PropulsionModel cutoff path). Tests "
            "the controller's response to sudden loss of propulsion "
            "authority + FDIR's flameout detection + Rule #17 "
            "trajectory metrics under early cutoff. Consumer: "
            "``engine_resolver.build_engine_fault_config`` → C++ "
            "``FlameoutFaultInjector`` (via ``EngineFaultManager``) + "
            "``GncFaultInjectionPanel`` (J-FAULT.3.1 Engine group, "
            "1st sub-section) + ``test_engine_fault_injection.py``."
        ),
        **audience("operator"),
    )

    combustion_instability: Optional[_FaultCombustionInstability] = Field(
        None,
        alias="combustionInstability",
        description=(
            "C.7 combustion_instability — high-frequency chamber-pressure "
            "oscillation modulating thrust by amplitude·sin(2π·f·t') + "
            "noise_σ·η(t). Pattern B (scalar multiplier accumulator + "
            "deterministic RNG seeded from tStartS). Tests autopilot "
            "notch filter design + structural-mode observer robustness. "
            "Companion to C.6 pogo (permanent physics, lives in "
            "ActuatorFaultInjection); C.7 is a transient window the "
            "operator picks via tStartS / tEndS. Consumer: "
            "``engine_resolver.build_engine_fault_config`` → C++ "
            "``CombustionInstabilityFaultInjector`` (via "
            "``EngineFaultManager``) + ``GncFaultInjectionPanel`` "
            "(J-FAULT.3.5 Engine group, 2nd sub-section) + "
            "``test_engine_fault_injection.py``."
        ),
        **audience("operator"),
    )

    thrust_scale: Optional[_FaultThrustScale] = Field(
        None,
        alias="thrustScale",
        description=(
            "C.2 under-performance (scale<1) + C.3 over-performance "
            "(scale>1) combined — engine thrust + mass flow scaled by a "
            "constant factor over [tStartS, tEndS]. Pattern A (direct "
            "engine mutation via "
            "``IPropulsionSource::set_thrust_scale_override``). Isp is "
            "preserved (F and m_dot scale by the same factor). Tests "
            "the controller's response to graceful thrust drop/surge + "
            "Rule #17 trajectory metrics under reduced/elevated "
            "propulsion authority + FDIR's performance-anomaly "
            "detection. Operator picks the direction via scale ∈ (0, 5]: "
            "<1 = C.2 under-performance, >1 = C.3 over-performance. "
            "Consumer: ``engine_resolver.build_engine_fault_config`` → "
            "C++ ``ThrustScaleFaultInjector`` (via "
            "``EngineFaultManager``) + ``GncFaultInjectionPanel`` "
            "(J-FAULT.3.2 Engine group, 3rd sub-section) + "
            "``test_engine_fault_injection.py``."
        ),
        **audience("operator"),
    )

    thrust_asymmetry: Optional[_FaultThrustAsymmetry] = Field(
        None,
        alias="thrustAsymmetry",
        description=(
            "C.4 thrust asymmetry — multi-nozzle differential producing "
            "a body-frame lateral side-force vector (Y, Z components in "
            "Newtons). Pattern C (NEW dispatch — body-frame side-force "
            "accumulator via ``apply_side_force``). The autopilot must "
            "trim out the resulting moment via fin/TVC/RCS allocation. "
            "Most catalog rockets are single-nozzle today, so C.4 is "
            "primarily a TEST of the autopilot's trim-out logic + "
            "Rule #17 cross-coupling metric. The catalog's multi-nozzle "
            "envelope (clustered SRBs, Falcon-class) lands in "
            "J-CATALOG.MULTI-NOZZLE; C.4 is the founding fault for "
            "that surface. The simulator consumes the body-frame force "
            "while propulsion is live; engine-off suppresses it. This is a "
            "first-order force-only model until per-nozzle geometry provides "
            "a defensible nozzle-to-CG moment arm. Consumer: "
            "``engine_resolver.build_engine_fault_config`` → C++ "
            "``ThrustAsymmetryFaultInjector`` (via "
            "``EngineFaultManager``) + ``GncFaultInjectionPanel`` "
            "(J-FAULT.3.2 Engine group, 4th sub-section) + "
            "``test_engine_fault_injection.py``."
        ),
        **audience("operator"),
    )

    nozzle_burn_through: Optional[_FaultNozzleBurnThrough] = Field(
        None,
        alias="nozzleBurnThrough",
        description=(
            "C.5 nozzle_burn_through — nozzle erosion / heat soak "
            "progressively reduces effective thrust at ratePerS "
            "fractional loss per second from tStartS onward, clamped "
            "at 99% cumulative loss. Pattern A (direct engine mutation "
            "via ``IPropulsionSource::set_isp_degradation_rate``). "
            "Both thrust and mass flow scale by (1 - cumulative_drop) "
            "so the propellant-out-the-throat-at-lower-velocity "
            "narrative is preserved (first-order linearisation of "
            "nozzle erosion physics). DISTINCT from companion faults: "
            "C.1 flameout is instantaneous cutoff; C.2/C.3 thrust scale "
            "is constant factor; C.5 is GRADUAL + TIME-VARYING + "
            "MONOTONIC. Tests the controller's response to decaying "
            "thrust authority + FDIR's nozzle-erosion detection + "
            "Rule #17 trajectory metrics under progressive thrust loss. "
            "Approximation contract (Rule #34): linear cumulative drop "
            "with 99% clamp — see ``APPROXIMATION_REGISTRY.yaml::"
            "nozzle_burn_through_linear_thrust_loss`` (decision_class: "
            "advisory_only until J-FAULT.3.3.WIDER-SWEEP wires parity "
            "test against real motor erosion data). Consumer: "
            "``engine_resolver.build_engine_fault_config`` → C++ "
            "``NozzleBurnThroughFaultInjector`` (via "
            "``EngineFaultManager``) + ``GncFaultInjectionPanel`` "
            "(J-FAULT.3.3 Engine group, 5th sub-section) + "
            "``test_engine_fault_injection.py``."
        ),
        **audience("operator"),
    )


class _FaultServoRunaway(StrictModel):
    """J-FAULT.2.1B (Phase 2, taxonomy B.2, 2026-06-06) — single fin servo
    drives to its mechanical stop (±delta_max) ignoring commands.
    Worst-case control authority drain scenario per AIAA-G-077 §5.4
    (servo runaway = fin pinned at limit, allocator must compensate
    cross-axis or surrender).

    REUSES the same ``ActuatorModel::jam_fin(idx, angle)`` mechanism as
    B.1 servo_stuck — the only difference is the target angle: the C++
    injector queries the live model's ``delta_max()`` / ``delta_min()``
    at apply() time and passes ``direction * delta_max`` so per-rocket
    envelopes are honoured (tactical missile ±15° vs HGV ±30°).

    Unlike servo_stuck (which has an operator-chosen ``jam_angle_rad``),
    servo_runaway has NO magnitude field — the magnitude IS the
    mechanical stop. The only operator choice beyond ``t_start_s`` +
    ``fin_idx`` is the ``direction`` (±1) which picks delta_max or
    delta_min.

    Consumer: ``actuator_resolver.build_actuator_fault_config`` → C++
    ``ServoRunawayFaultInjector::apply`` (called by
    ``ActuatorFaultManager::step``) + ``GncFaultInjectionPanel``
    (Actuators group) + ``py_glue/tests/test_actuator_fault_injection.py``.
    """

    t_start_s: float = Field(..., ge=0, alias="tStartS")
    fin_idx: int = Field(..., ge=0, le=3, alias="finIdx")
    # Direction picks delta_max (+1) or delta_min (-1). 0 would be a no-op
    # (no runaway — fin stays where commanded), so the validator rejects
    # it. The Pydantic boundary enforces {+1, -1} only (Rule #13 mirror).
    direction: int = Field(..., alias="direction")

    @model_validator(mode="after")
    def _direction_is_plus_or_minus_one(self) -> "_FaultServoRunaway":
        if self.direction not in (-1, 1):
            raise ValueError(
                "_FaultServoRunaway.direction must be -1 or +1 "
                f"(got {self.direction!r}). 0 would be a silent no-op "
                "(Rule #13 — refuse no-op faults at the boundary)."
            )
        return self


class _FaultServoRateLimited(StrictModel):
    """J-FAULT.2.1C (Phase 2, taxonomy B.3, 2026-06-06) — single fin servo's
    per-tick rate ceiling drops from ``t_start_s`` onward. Tests the
    controller's response to degraded actuator bandwidth (PWM jitter,
    motor brown-out, mechanical binding, commanded slew rate exceeds
    available current). Distinct from B.1 servo_stuck (which fixes the
    fin angle) + B.2 servo_runaway (which drives the fin to the
    mechanical stop) — here the fin still follows commands, just slower.

    UNLIKE B.1 + B.2 (which reuse the R4.4.3 ``ActuatorModel::jam_fin``
    mechanism), B.3 requires a NEW per-fin rate cap on the model:
    ``ActuatorModel::set_fin_rate_max(idx, rate_max_rad_s)`` overrides
    the model's nominal ``rate_max_`` for the named fin only. The
    injector calls this once at ``t_start_s`` and ``clear_fin_rate_max
    (idx)`` once on ``reset()`` (per-trial Monte Carlo independence).

    Consumer: ``actuator_resolver.build_actuator_fault_config`` → C++
    ``ServoRateLimitedFaultInjector::apply`` (called by
    ``ActuatorFaultManager::step`` BEFORE ``actuator_->update`` each
    tick) + ``GncFaultInjectionPanel`` (Actuators group, 3rd sub-
    section) + ``py_glue/tests/test_actuator_fault_injection.py``.
    """

    t_start_s: float = Field(..., ge=0, alias="tStartS")
    # n_actuators is hard-clamped to 4 in presets.build_simulator, same
    # as B.1 + B.2.
    fin_idx: int = Field(..., ge=0, le=3, alias="finIdx")
    # Replacement rate ceiling (rad/s). Must be > 0 (a zero cap would
    # freeze the fin — that's B.1 servo_stuck's job, not B.3's). No
    # comparison with the model's nominal rate_max is enforced at the
    # Pydantic boundary because per-rocket nominals vary (a 0.5 rad/s
    # cap might already be a degradation on a 300°/s ≈ 5.24 rad/s
    # tactical missile but a boost on a 5°/s legacy hobby servo).
    rate_max_rad_s: float = Field(..., gt=0, alias="rateMaxRadS")

    @model_validator(mode="after")
    def _rate_max_is_finite_and_positive(self) -> "_FaultServoRateLimited":
        # Rule #13 mirror — refuse no-op + non-finite faults at the
        # boundary so the operator's mis-edit reaches a 422, not a
        # silently-ignored fault. The ``gt=0`` Field constraint already
        # catches <=0; this validator adds the NaN/Inf guard that the
        # constraint alone doesn't catch (Pydantic v2 rejects NaN/Inf
        # for float fields by default, but the explicit check keeps the
        # error message domain-specific).
        import math

        if not math.isfinite(self.rate_max_rad_s):
            raise ValueError(
                "_FaultServoRateLimited.rate_max_rad_s must be finite + > 0 "
                f"(got {self.rate_max_rad_s!r}). NaN/Inf would silently "
                "disable the rate cap (Rule #13 — refuse no-op faults)."
            )
        if not math.isfinite(self.t_start_s):
            raise ValueError(
                "_FaultServoRateLimited.t_start_s must be finite + >= 0 "
                f"(got {self.t_start_s!r})."
            )
        return self


class _FaultTvcStuck(StrictModel):
    """J-FAULT.2.2 (Phase 2, taxonomy B.4, 2026-06-06) — Thrust-Vector
    Control nozzle locks at a 2-axis (pitch + yaw) target from
    ``t_start_s`` onward. Tests controller + allocator robustness to
    TVC actuator loss, especially on TVC-primary vehicles (HGV,
    cruise sustainer) where the gimbal is the dominant moment
    authority. Distinct from B.1-B.3 (which all target the fin
    ``ActuatorModel``) — B.4 targets the separate ``TvcModel`` (a
    flight_essential stub today, full Simulator integration deferred
    to J-FAULT.2.2.WIDER-SWEEP per
    ``core_cpp/include/jihad/dynamics/tvc_model.hpp``).

    REUSES the ``TvcModel::jam_at(pitch, yaw)`` mechanism (Rule #23 —
    the injector is the trigger, the model primitive is the
    mechanism). Same reuse pattern as B.1+B.2 reusing
    ``ActuatorModel::jam_fin``.

    **HONEST SCOPE**: today the JIHAD catalog (38/38 rockets per
    AGENTS.md §6.3) uses fin-only actuation — the
    ``ActuatorFaultManager`` constructs the injector but its
    ``tvc_model`` pointer is nullptr, so the runtime dispatch is a
    silent no-op. The operator's intent still round-trips through
    the wire (Pydantic → resolver → C++ struct → audit log) so the
    authoring decision is captured honestly. When a TVC archetype
    lands in the catalog, a single non-null pointer in the manager
    ctor activates the dispatch — no schema or wire change required.

    Consumer: ``actuator_resolver.build_actuator_fault_config`` →
    C++ ``TvcStuckFaultInjector::apply`` (called by
    ``ActuatorFaultManager::step`` when ``tvc_model_ != nullptr``) +
    ``GncFaultInjectionPanel`` (Actuators group, 4th sub-section) +
    ``py_glue/tests/test_actuator_fault_injection.py``.
    """

    # Activation time (s). Rule #13 mirror — Pydantic rejects negative
    # before it reaches the C++ injector's is_active() gate.
    t_start_s: float = Field(..., ge=0, alias="tStartS")
    # Pitch jam target (rad). Bounded ±π/4 ≈ ±0.7854 rad ≈ ±45°
    # (typical upper bound for thrust-vectoring warheads — Sutton &
    # Biblarz *Rocket Propulsion Elements* §16.4; medium-class
    # launchers typically gimbal ±10° to ±20°). Wider ranges remain
    # available in the wider sweep when an HGV archetype with a
    # large-deflection gimbal lands.
    jam_angle_pitch_rad: float = Field(
        ..., ge=-0.7854, le=0.7854, alias="jamAnglePitchRad"
    )
    jam_angle_yaw_rad: float = Field(
        ..., ge=-0.7854, le=0.7854, alias="jamAngleYawRad"
    )

    @model_validator(mode="after")
    def _angles_are_finite(self) -> "_FaultTvcStuck":
        # Rule #13 mirror — refuse non-finite faults at the boundary so
        # the operator's mis-edit reaches a 422, not a silently-NaN
        # jam target. Both Field bounds already reject NaN/Inf, but the
        # explicit check keeps the error message domain-specific.
        import math

        if not math.isfinite(self.jam_angle_pitch_rad):
            raise ValueError(
                "_FaultTvcStuck.jam_angle_pitch_rad must be finite "
                f"(got {self.jam_angle_pitch_rad!r}). NaN/Inf would "
                "produce undefined gimbal output."
            )
        if not math.isfinite(self.jam_angle_yaw_rad):
            raise ValueError(
                "_FaultTvcStuck.jam_angle_yaw_rad must be finite "
                f"(got {self.jam_angle_yaw_rad!r}). NaN/Inf would "
                "produce undefined gimbal output."
            )
        if not math.isfinite(self.t_start_s):
            raise ValueError(
                "_FaultTvcStuck.t_start_s must be finite + >= 0 "
                f"(got {self.t_start_s!r})."
            )
        return self


class _FaultFinLoss(StrictModel):
    """J-FAULT.2.3 (Phase 2, taxonomy B.5, 2026-06-06) — PERMANENT
    structural physics. At ``t_loss_s`` a single fin physically
    detaches from the airframe. The CN_α + Cm_q + Cn_r reductions +
    asymmetric CG shift persist for the rest of the run.

    UNLIKE B.1-B.4 transient injectors (servo_stuck, servo_runaway,
    servo_rate_limited, tvc_stuck), this is NOT routed through
    ``ActuatorFaultConfig``. The destination is
    ``Simulator.set_fin_loss_event(FinLossEvent)`` which builds the
    permanent ``FinLossModel`` (CATEGORY: flight_essential, see
    ``core_cpp/include/jihad/dynamics/fin_loss.hpp``). The flight
    FCS + FDIR must be aware of the structural change — they cannot
    un-detach the fin. Monte Carlo reset clears the event + lost_mask.

    Approximation contract (Rule #34): the linear scaling
    ``CN_α' = (num_active / 4) · CN_α`` is a first-order model. Real
    asymmetric loss has nonlinear roll-yaw coupling that requires
    CFD or wind-tunnel data. ``decision_class: advisory_only`` until
    J-FAULT.2.3.WIDER-SWEEP wires the parity test.
    """

    # Activation time (s). Rule #13 mirror — Pydantic rejects negative
    # before it reaches the C++ schedule() guard.
    t_loss_s: float = Field(..., ge=0, alias="tLossS")
    # 0-based fin index in [0, 4) (today's catalog uses 4-fin
    # archetypes universally; the C++ FinLossModel caps internally
    # at kFinLossMaxFins, currently 4 per fin_loss.hpp).
    fin_idx: int = Field(..., ge=0, le=3, alias="finIdx")

    @model_validator(mode="after")
    def _t_loss_is_finite(self) -> "_FaultFinLoss":
        # Rule #13 mirror — refuse non-finite at the boundary.
        import math

        if not math.isfinite(self.t_loss_s):
            raise ValueError(
                "_FaultFinLoss.t_loss_s must be finite + >= 0 "
                f"(got {self.t_loss_s!r}). NaN/Inf would never "
                "trigger the schedule check."
            )
        return self


class _FaultPogo(StrictModel):
    """J-FAULT.3.4 (Phase 3, taxonomy C.6, 2026-06-06) — PERMANENT
    structural-propulsion feedback physics. At ``t_onset_s`` the
    propellant supply line dynamics couple with the structural mode
    and modulate the thrust scalar by ``1 + A · sin(2π · f · t') ·
    e^(-ζω · t')`` for the rest of the run.

    SIBLING of ``_FaultFinLoss`` (J-FAULT.2.3): NOT a transient
    injector on ``ActuatorFaultConfig`` / ``EngineFaultConfig``.
    The destination is ``Simulator.set_pogo_event(PogoFault)`` which
    builds the permanent ``PogoModel`` (CATEGORY: flight_essential,
    see ``core_cpp/include/jihad/dynamics/pogo_oscillation.hpp``).
    The flight FCS + FDIR must be aware of the oscillation — the
    autopilot may need to modulate the throttle to detune the
    propellant supply line dynamics (Saturn V's "POGO SUPPRESS"
    sequence, Falcon 9 early flight throttle envelope). Monte Carlo
    reset clears the event + active timer.

    Approximation contract (Rule #34): the linear damped-sine
    closed-form ``T(t) = T_nominal · (1 + A · sin(2π·f·t') ·
    e^(-ζω·t'))`` is a first-order model. Real Pogo involves
    nonlinear propellant supply dynamics + structural mode coupling
    + accumulator engagement timing — full physics requires multi-
    body dynamics + acoustic tank model (J-FAULT.3.4.WIDER-SWEEP).
    ``decision_class: advisory_only`` until parity test against
    Apollo TM-X-1419 (1968) telemetry lands.
    """

    # Activation time (s). Rule #13 mirror — Pydantic rejects negative
    # before it reaches the C++ schedule() guard.
    t_onset_s: float = Field(..., ge=0, alias="tOnsetS")
    # Oscillation frequency (Hz). gt=0 (NOT ge=0 — zero would be a
    # silent no-op via division-by-zero in the period compute). le=100
    # is the upper bound: even the smallest tactical rocket Pogo is
    # well under 100 Hz (Saturn V V-501 was 5-7 Hz; Falcon 9 ~10-15 Hz;
    # the smallest known instances are ~30 Hz). >100 Hz is more likely
    # a typo than a real Pogo onset.
    frequency_hz: float = Field(..., gt=0, le=100, alias="frequencyHz")
    # Peak modulation amplitude (fraction of nominal thrust, 0..0.5).
    # 0 = no modulation (the operator can author a null event by
    # disabling the holder). 0.5 = ±50% modulation, already
    # catastrophic for any liquid rocket; we cap at this value to
    # catch unit-confusion (operator typing "5" for "5%").
    amplitude_fraction: float = Field(
        ..., ge=0, le=0.5, alias="amplitudeFraction"
    )
    # Damping ratio (dimensionless, 0..1). 0 = undamped (worst case —
    # the oscillation persists indefinitely). 1 = critically damped
    # (the oscillation dies in one cycle). Most real Pogo scenarios
    # are lightly damped (ζ ≈ 0.05-0.15) until the accumulator
    # engages.
    damping_ratio: float = Field(..., ge=0, le=1, alias="dampingRatio")

    @model_validator(mode="after")
    def _all_fields_are_finite(self) -> "_FaultPogo":
        # Rule #13 mirror — refuse non-finite on every field. The
        # Field(..., ge=/le=) guards already catch NaN (NaN comparisons
        # are false so ge=0 rejects), but Inf would slip past
        # `frequency_hz le=100` since Inf is not < 100. We belt-and-
        # suspenders the check here for all 4 fields.
        import math

        for name, value in (
            ("t_onset_s", self.t_onset_s),
            ("frequency_hz", self.frequency_hz),
            ("amplitude_fraction", self.amplitude_fraction),
            ("damping_ratio", self.damping_ratio),
        ):
            if not math.isfinite(value):
                raise ValueError(
                    f"_FaultPogo.{name} must be finite "
                    f"(got {value!r}). NaN/Inf would never "
                    "produce a meaningful oscillation."
                )
        return self


class _FaultRecontactTracking(StrictModel):
    """J-FAULT.4.1 (Phase 4, taxonomy D.1, 2026-06-07) — PERMANENT
    post-separation physics. At ``t_separation_s`` the lower stage
    separates from the upper stage with an operator-authored Δv;
    the model then integrates the lower stage's ballistic trajectory
    (drag + gravity) + tracks the running-minimum distance to the
    still-flying upper stage (the CPA — Closest Point of Approach).
    When CPA drops below ``recontact_threshold_m`` the engineering
    diagnostic ``recontact_warning()`` flips true (catastrophic in
    real flight — the lower stage has drifted close enough to risk
    re-impact with the upper).

    SIBLING of ``_FaultFinLoss`` (J-FAULT.2.3) + ``_FaultPogo``
    (J-FAULT.3.4): NOT a transient injector on ``ActuatorFaultConfig``
    or ``EngineFaultConfig``. The destination is
    ``Simulator.set_recontact_tracking_event(RecontactTrackingEvent)``
    which builds the permanent ``SeparatedBodyDynamics`` (CATEGORY:
    flight_essential, see
    ``core_cpp/include/jihad/dynamics/separated_body_dynamics.hpp``).
    The flight FCS + FDIR must be aware of recontact risk — the
    autopilot may need to command an evasive Δv on the upper stage
    if CPA threshold is crossed (Falcon 9 grasshopper recontact
    mitigation pattern). Monte Carlo reset clears the event +
    integration state + CPA.

    Approximation contract (Rule #34): explicit Euler ballistic
    propagation with constant CD·A is a first-order model. Real
    post-separation dynamics involve tumble-aware drag (D.3
    integration), plume impingement from the upper stage motor
    (D.2 integration), + wind / atmospheric uncertainty (Phase 18).
    ``decision_class: advisory_only`` until parity test against a
    6-DOF separated-stage propagation (Falcon 9 grasshopper /
    Atlas-V SRB analysis) lands — see
    ``APPROXIMATION_REGISTRY.yaml::recontact_tracking_ballistic_propagation``.

    Rule cross-refs (operator wire):
      * Rule #12 — model rejects NaN/Inf inputs silently (this Pydantic
        layer is the loud refusal).
      * Rule #13 — boundary-level refusal with explicit error messages
        for each invalid field.
      * Rule #14 — camelCase wire aliases mirror the TS
        ``RecontactTrackingFault`` interface for the round-trip.
      * Rule #20 — None ⇒ Simulator never instantiates the model ⇒
        bit-exact pre-J-FAULT.4.1 baseline.
      * Rule #41 — quantity handoff: separation event (Simulator's
        ``mass_model_->execute_separation``) → SeparatedBodyDynamics
        initial state. The Simulator's
        ``set_recontact_tracking_event`` auto-captures the upper
        stage's world position + velocity at schedule time.
    """

    # Activation time (s). Typically matches the Simulator's
    # mass_model_->execute_separation time. Rule #13 mirror — Pydantic
    # rejects negative before the C++ schedule() guard would.
    t_separation_s: float = Field(..., ge=0, alias="tSeparationS")
    # Initial separation Δv applied to the LOWER stage in the upper
    # stage's body frame at separation (typical -0.5 to -2 m/s on X,
    # the booster pushed backward relative to the upper stage). 3
    # scalar components because Pydantic does not have a Vector3
    # type — the C++ struct holds a Vec3 + the resolver packs the
    # three values into it. Each component bounded at ±20 m/s
    # (physically meaningful Δv for chemical spring + pyro separation;
    # >20 m/s would be a typo or a model misuse).
    initial_delta_v_body_x_m_s: float = Field(
        -1.0, ge=-20.0, le=20.0, alias="initialDeltaVBodyXMS"
    )
    initial_delta_v_body_y_m_s: float = Field(
        0.0, ge=-20.0, le=20.0, alias="initialDeltaVBodyYMS"
    )
    initial_delta_v_body_z_m_s: float = Field(
        0.0, ge=-20.0, le=20.0, alias="initialDeltaVBodyZMS"
    )
    # Mass of the SEPARATED body (kg, > 0). Bounded [0.1, 1e6] —
    # 0.1 kg is the smallest sane mass for a separated component
    # (e.g. a fairing half), 1e6 kg is well above any plausible
    # tactical/space rocket lower-stage mass.
    mass_kg: float = Field(..., gt=0, le=1_000_000.0, alias="massKg")
    # CD × reference area (m², ≥ 0). Bounded [0, 100] — 0 means no
    # drag (vacuum free-fall), 100 m² is well above any plausible
    # separated booster (typical 0.3-0.8 for tactical, 5-20 for
    # space launchers like Falcon 9 booster cross-section).
    cd_a_m2: float = Field(..., ge=0, le=100.0, alias="cdAM2")
    # Safety threshold (m, > 0). Bounded [0.1, 10000] — 0.1 m is
    # the smallest meaningful "almost touching" threshold, 10 km is
    # well above any plausible recontact concern.
    recontact_threshold_m: float = Field(
        ..., gt=0, le=10_000.0, alias="recontactThresholdM"
    )
    # Maximum tracking duration after t_separation_s (s, > 0).
    # Bounded [0.1, 600] — 0.1 s is the smallest meaningful tracking
    # window, 10 minutes is well above any plausible separation
    # recontact horizon (after that the bodies are kilometers apart).
    max_track_duration_s: float = Field(
        ..., gt=0, le=600.0, alias="maxTrackDurationS"
    )

    @model_validator(mode="after")
    def _all_fields_are_finite(self) -> "_FaultRecontactTracking":
        # Rule #13 mirror — refuse non-finite on every field. The
        # Field(..., ge=/le=) guards catch NaN (NaN comparisons are
        # false so ge=0 rejects) + finite bounds catch Inf. We belt-
        # and-suspenders the check here for all 7 scalars.
        import math

        for name, value in (
            ("t_separation_s", self.t_separation_s),
            ("initial_delta_v_body_x_m_s", self.initial_delta_v_body_x_m_s),
            ("initial_delta_v_body_y_m_s", self.initial_delta_v_body_y_m_s),
            ("initial_delta_v_body_z_m_s", self.initial_delta_v_body_z_m_s),
            ("mass_kg", self.mass_kg),
            ("cd_a_m2", self.cd_a_m2),
            ("recontact_threshold_m", self.recontact_threshold_m),
            ("max_track_duration_s", self.max_track_duration_s),
        ):
            if not math.isfinite(value):
                raise ValueError(
                    f"_FaultRecontactTracking.{name} must be finite "
                    f"(got {value!r}). NaN/Inf would never produce "
                    "a meaningful recontact CPA."
                )
        return self


class _FaultPlumeImpingement(StrictModel):
    """J-FAULT.4.2 (Phase 4, taxonomy D.2, 2026-06-07) — PERMANENT
    upper-stage exhaust plume impingement on the separated lower
    stage. At ``t_ignition_s`` the upper-stage engine fires and a
    plume cone (operator-authored half-angle + reference flux +
    reference pressure at 1 m) begins. When the separated body is
    inside the cone AND behind the upper stage, the model computes
    inverse-square thermal flux + dynamic pressure on the booster's
    exposed face. Cumulative heat load is integrated; when the
    instantaneous flux exceeds the booster's declared thermal
    limit, ``thermal_limit_exceeded()`` flips true (the
    flight-relevant alarm the FDIR + post-flight reviewer consume).

    SIBLING of ``_FaultFinLoss`` (J-FAULT.2.3) + ``_FaultPogo``
    (J-FAULT.3.4) + ``_FaultRecontactTracking`` (J-FAULT.4.1):
    NOT a transient injector on ``ActuatorFaultConfig`` or
    ``EngineFaultConfig``. The destination is
    ``Simulator.set_plume_impingement_event(PlumeImpingementEvent)``
    which builds the permanent ``PlumeImpingementModel`` (CATEGORY:
    flight_essential, see
    ``core_cpp/include/jihad/dynamics/plume_impingement_model.hpp``).
    The flight FDIR must be aware of plume kicks (accel asymmetry
    from the nozzle reaction) + the post-flight thermal soak
    analysis reads the cumulative heat to decide booster
    structural integrity. Monte Carlo reset clears the event +
    cumulative heat.

    D.1 dependency: the plume model needs a separated-body
    position to evaluate the cone geometry. When D.1
    (``_FaultRecontactTracking``) is wired AND active, the
    Simulator passes the recontact tracker's
    ``separated_body_position_m()`` to the plume model's
    ``update()``. When D.1 is NOT wired, the Simulator passes a
    sentinel non-finite vector and the plume model short-circuits
    (Rule #12 NaN-safe) — the model captures intent + survives
    reset but produces no flux until D.1 is also armed.

    Approximation contract (Rule #34): the inverse-square law +
    constant-half-angle cone is a first-order model. Real plumes
    involve Method-of-Characteristics expansion fans + particle-
    laden flow (solid grain plumes carry alumina particles) +
    multi-nozzle clustered engine interference + underexpanded
    vs overexpanded plume transitions with altitude. Full physics
    requires Navier-Stokes CFD. ``decision_class: advisory_only``
    until parity test against Saturn V S-IC retro-rocket plume
    CFD lands — see
    ``APPROXIMATION_REGISTRY.yaml::plume_impingement_inverse_square_cone``.

    Rule cross-refs (operator wire):
      * Rule #6  — CATEGORY: flight_essential (FDIR + post-flight
        reviewer consume the flux + cumulative heat).
      * Rule #12 — model rejects NaN/Inf inputs silently; this
        Pydantic layer is the loud refusal.
      * Rule #13 — boundary-level refusal with explicit error
        messages for each invalid field (per-field ``Field(ge=, le=)``
        + ``@model_validator`` belt-and-suspenders for Inf
        propagation past the gt=0 guards).
      * Rule #14 — camelCase wire aliases mirror the TS
        ``PlumeImpingementFault`` interface for the round-trip.
      * Rule #20 — None ⇒ Simulator never instantiates the model
        ⇒ bit-exact pre-J-FAULT.4.2 baseline.
      * Rule #25 — every scalar carries a unit suffix
        (`_s`, `_deg`, `_m`, `_W_m2`, `_Pa`, `_m2`).
      * Rule #41 — quantity handoff: upper-stage ignition event
        (``t_ignition_s``) is the establisher; per-tick flux +
        pressure + cumulative heat are the commanded quantities
        consumed by the separated body's thermal accumulator. The
        Simulator's ``set_plume_impingement_event`` auto-captures
        the upper stage's world position at schedule time as the
        design-time nozzle position.
    """

    # Activation time (s). The upper-stage engine ignites at this
    # tick + the plume begins. Rule #13 mirror — Pydantic rejects
    # negative before the C++ schedule() guard would.
    t_ignition_s: float = Field(..., ge=0, alias="tIgnitionS")
    # End time (s, >= 0). 0 = persist until separated body exits
    # the plume cone naturally (the canonical case for a staging
    # event). Finite values let the operator simulate a bounded
    # ignition window (e.g. limited upper-stage burn duration).
    # The `@model_validator` enforces `t_end_s == 0 OR t_end_s >=
    # t_ignition_s` (a window in the past is meaningless).
    t_end_s: float = Field(0.0, ge=0, alias="tEndS")
    # Plume cone half-angle (degrees). Open interval (0, 90):
    # 0 = no plume (degenerate), 90 = hemisphere (no cone). Typical
    # liquid rocket plume at vacuum: 10-20°. Solid grain plumes can
    # be wider (~30°) due to particle dispersion.
    plume_half_angle_deg: float = Field(
        ..., gt=0, lt=90.0, alias="plumeHalfAngleDeg"
    )
    # Distance from upper-stage CG to the nozzle exit plane along
    # the body's -X axis (m, >= 0). The plume cone apex is placed
    # at this position. Tactical missiles: ~0.5 m; large liquid
    # rockets: ~5-10 m for first-stage engines. Bounded at 50 m
    # (well above any plausible rocket).
    plume_origin_offset_m: float = Field(
        ..., ge=0, le=50.0, alias="plumeOriginOffsetM"
    )
    # Reference thermal flux on the plume axis at 1 meter distance
    # (W/m²). The inverse-square law gives q(d) = q₀/d² for any
    # distance d > 0 along the axis. Typical: 10 kW/m² (tactical)
    # to 1 MW/m² (Saturn V F-1 first stage). Pydantic upper bound
    # 1e7 W/m² (10 MW/m² is well beyond any physically realisable
    # sustained engine plume at the nozzle exit).
    thermal_flux_at_1m_W_m2: float = Field(
        ..., gt=0, le=1.0e7, alias="thermalFluxAt1mWM2"
    )
    # Reference dynamic pressure on the plume axis at 1 meter (Pa).
    # Same inverse-square decay as the flux (momentum flux falls as
    # d⁻²). Typical: 100 Pa (small tactical) to 10 kPa (large
    # liquid). Pydantic upper bound 1e6 Pa (1 MPa is well beyond
    # any sustained plume).
    dynamic_pressure_at_1m_Pa: float = Field(
        ..., gt=0, le=1.0e6, alias="dynamicPressureAt1mPa"
    )
    # Exposed area of the separated body's face intercepting the
    # plume (m²). Used to compute the integrated heat power and the
    # pressure force vector. Tactical booster forebody: ~0.1 m²;
    # large booster forebody: ~10 m². Pydantic upper bound 100 m²
    # (well above any plausible booster cross-section).
    booster_exposed_area_m2: float = Field(
        ..., gt=0, le=100.0, alias="boosterExposedAreaM2"
    )
    # Thermal limit (W/m²) of the separated booster's exposed
    # surface. When the current flux exceeds this,
    # ``thermal_limit_exceeded()`` returns true. Typical: 200 kW/m²
    # (mild steel) to 5 MW/m² (carbon-carbon). Pydantic upper bound
    # 1e8 W/m² (100 MW/m² is well above any TPS material).
    booster_thermal_limit_W_m2: float = Field(
        ..., gt=0, le=1.0e8, alias="boosterThermalLimitWM2"
    )

    @model_validator(mode="after")
    def _validate_envelope(self) -> "_FaultPlumeImpingement":
        # Rule #13 mirror — refuse non-finite on every field. The
        # Field(..., gt=/le=) guards catch NaN (NaN comparisons are
        # false so gt=0 rejects) + finite bounds catch Inf. We belt-
        # and-suspenders the check here for all 8 scalars.
        import math

        for name, value in (
            ("t_ignition_s", self.t_ignition_s),
            ("t_end_s", self.t_end_s),
            ("plume_half_angle_deg", self.plume_half_angle_deg),
            ("plume_origin_offset_m", self.plume_origin_offset_m),
            ("thermal_flux_at_1m_W_m2", self.thermal_flux_at_1m_W_m2),
            ("dynamic_pressure_at_1m_Pa", self.dynamic_pressure_at_1m_Pa),
            ("booster_exposed_area_m2", self.booster_exposed_area_m2),
            ("booster_thermal_limit_W_m2", self.booster_thermal_limit_W_m2),
        ):
            if not math.isfinite(value):
                raise ValueError(
                    f"_FaultPlumeImpingement.{name} must be finite "
                    f"(got {value!r}). NaN/Inf would never produce "
                    "a meaningful plume impingement."
                )
        # Window validity: t_end_s == 0 (persistent) is canonical;
        # otherwise t_end_s must be >= t_ignition_s (a window in
        # the past is meaningless and would be silently dropped by
        # the C++ schedule() guard).
        if self.t_end_s > 0.0 and self.t_end_s < self.t_ignition_s:
            raise ValueError(
                "_FaultPlumeImpingement: t_end_s "
                f"(got {self.t_end_s!r}) must be >= t_ignition_s "
                f"(got {self.t_ignition_s!r}) when t_end_s > 0. "
                "Use t_end_s = 0 for persistent (until-body-exits) "
                "behaviour."
            )
        return self


class _FaultTumble(StrictModel):
    """J-FAULT.4.3 (Phase 4, taxonomy D.3, 2026-06-07) — PERMANENT
    post-separation tumble dynamics. At ``t_start_s`` the separated
    body's angular state is seeded from the operator-authored
    ``initial_angular_rate_rad_s`` vector; thereafter the model
    integrates linear damping (``omega_dot = -damping * omega``)
    + quaternion kinematics each tick, producing a decaying tumble
    envelope. The body-frame angular rate ω(t) ≈ ω₀ · exp(-damping·t).

    SIBLING of ``_FaultFinLoss`` (J-FAULT.2.3) + ``_FaultPogo``
    (J-FAULT.3.4) + ``_FaultRecontactTracking`` (J-FAULT.4.1) +
    ``_FaultPlumeImpingement`` (J-FAULT.4.2): NOT a transient injector
    on ``ActuatorFaultConfig`` / ``EngineFaultConfig``. The destination
    is ``Simulator.set_tumble_event(TumbleEvent)`` which builds the
    permanent ``TumbleModel`` (CATEGORY: flight_essential, see
    ``core_cpp/include/jihad/dynamics/tumble_dynamics.hpp``). The
    flight FDIR must be aware of tumble onset — the on-board gyros
    saturate on the residual rates, the body's orientation is no
    longer controllable, and recontact / plume impingement geometry
    depends on the tumble state.

    Approximation contract (Rule #34): the linear damping ODE
    ``omega_dot = -damping * omega`` integrated with explicit Euler +
    Hamilton quaternion kinematics is a first-order model. The 25 %
    error budget declared in ``APPROXIMATION_REGISTRY.yaml::
    tumble_dynamics_rigid_body_decay`` captures:
      (a) Diagonal-inertia assumption (real tumble has Ixy/Ixz/Iyz
          cross-product coupling producing precession + nutation)
      (b) Linear-damping assumption (real aero damping is nonlinear
          in ω + Mach + altitude)
      (c) No external torques (real tumble has aero moments from
          asymmetric drag — wider sweep adds CFD-informed terms)
    ``decision_class: advisory_only`` until parity test against full
    6-DOF tumble propagation lands (J-FAULT.4.3.WIDER-SWEEP).

    Rule #41 quantity handoff: separation event (mass_model_->
    execute_separation) → tumble onset (t_start_s) + initial_angular_
    rate_rad_s (the residual body-frame ω from the last gimbal /
    RCS torque before stage cutoff). The continuity is operator-
    authored: the wizard reads the gimbal max-rate spec from the
    rocket catalog + suggests a residual rate plausible for the
    chosen vehicle (future J-FAULT.4.3.WIZARD-AUTOMATE feature).
    """

    # Tumble onset time (s). Rule #13 mirror — Pydantic rejects
    # negative before it reaches the C++ schedule() guard. Typical
    # 0.5-2 s after launch for staged vehicles (matches separation
    # tick for most multi-stage rockets in the catalog).
    t_start_s: float = Field(..., ge=0, alias="tStartS")
    # Initial body-frame angular rate at onset (rad/s, 3 components).
    # Each component clamped to ±50 rad/s — beyond this the gyros
    # saturate + the model's small-angle linearisation breaks down
    # (the wider sweep adds full Euler's equations). Operator picks
    # the vector based on the residual torque before staging cutoff.
    initial_angular_rate_body_x_rad_s: float = Field(
        ..., ge=-50, le=50, alias="initialAngularRateBodyXRadS"
    )
    initial_angular_rate_body_y_rad_s: float = Field(
        ..., ge=-50, le=50, alias="initialAngularRateBodyYRadS"
    )
    initial_angular_rate_body_z_rad_s: float = Field(
        ..., ge=-50, le=50, alias="initialAngularRateBodyZRadS"
    )
    # Linear aerodynamic damping coefficient (1/s). gt=0 (zero damping
    # = oscillation persists forever, no decay envelope — not useful
    # for operator-facing sandbox exploration). Upper bound 10/s
    # catches unit-confusion (operator typing "10" for 10% drop per
    # second instead of typical 0.1-1.0/s).
    aero_damping_coeff_per_s: float = Field(
        ..., gt=0, le=10, alias="aeroDampingCoeffPerS"
    )
    # Separated body mass (kg). Kept for consistency with the
    # SeparatedBodyDynamics model (D.1) + potential future coupling
    # with drag forces. Not currently used by the tumble integration
    # (the diagonal inertia drives the angular dynamics directly),
    # but exposed for wire-shape parity.
    mass_kg: float = Field(..., gt=0, le=1.0e6, alias="massKg")
    # Diagonal inertia tensor components (kg·m²). Each gt=0 (zero
    # inertia = singular ODE). Upper bound 1e6 kg·m² covers space-
    # launcher-class boosters; tactical boosters are 1-100 kg·m².
    # Cross-product inertia (Ixy/Ixz/Iyz) is OUT OF SCOPE per the
    # Rule #34 contract — the model assumes diagonal inertia.
    inertia_diag_xx_kgm2: float = Field(
        ..., gt=0, le=1.0e6, alias="inertiaDiagXxKgm2"
    )
    inertia_diag_yy_kgm2: float = Field(
        ..., gt=0, le=1.0e6, alias="inertiaDiagYyKgm2"
    )
    inertia_diag_zz_kgm2: float = Field(
        ..., gt=0, le=1.0e6, alias="inertiaDiagZzKgm2"
    )

    @model_validator(mode="after")
    def _all_fields_are_finite(self) -> "_FaultTumble":
        # Rule #13 mirror — refuse non-finite on every field. The
        # Field(..., ge=/le=) guards already catch NaN (NaN comparisons
        # are false so ge/gt rejects), but Inf would slip past some
        # bounds (Inf is not < finite_max). Belt-and-suspenders on
        # all 9 scalars.
        import math

        for name, value in (
            ("t_start_s", self.t_start_s),
            ("initial_angular_rate_body_x_rad_s",
             self.initial_angular_rate_body_x_rad_s),
            ("initial_angular_rate_body_y_rad_s",
             self.initial_angular_rate_body_y_rad_s),
            ("initial_angular_rate_body_z_rad_s",
             self.initial_angular_rate_body_z_rad_s),
            ("aero_damping_coeff_per_s", self.aero_damping_coeff_per_s),
            ("mass_kg", self.mass_kg),
            ("inertia_diag_xx_kgm2", self.inertia_diag_xx_kgm2),
            ("inertia_diag_yy_kgm2", self.inertia_diag_yy_kgm2),
            ("inertia_diag_zz_kgm2", self.inertia_diag_zz_kgm2),
        ):
            if not math.isfinite(value):
                raise ValueError(
                    f"_FaultTumble.{name} must be finite "
                    f"(got {value!r}). NaN/Inf would never produce "
                    "a meaningful tumble decay envelope."
                )
        return self


# ─────────────────────────────────────────────────────────────────────
# J-FAULT.5 — Phase 5 separation fault injection (taxonomy D.4-D.7)
#
# Four transient injectors that pathologise multi-stage separation
# events. Distinct from the Phase 4 D.1-D.3 PERMANENT physics models
# above (recontact + plume + tumble): D.4-D.7 are DESIGN-ONLY (Rule
# #6) — they live in `core_cpp/include/jihad/sim/fault_injection/
# separation_faults/`, never in flight binaries. The Simulator
# consults the manager at TWO points each tick:
#   * BEFORE `mass_model_->execute_separation`: hook (a) — suppresses
#     the event when D.5/D.6/D.7 scope-matches the pending mode.
#   * AFTER  `mass_model_->execute_separation` succeeds: hook (b) —
#     D.4 applies an angular kick to the state vector's omega slot.
#
# Wire shape: `_FaultsHolder.separation: Optional[_FaultSeparation]`
# (added below in `_FaultsHolder`). The Pydantic envelope captures
# the 4 operator-facing fault types as 4 independent Optional
# sub-classes — operator can arm any subset.
# ─────────────────────────────────────────────────────────────────────


class _FaultAsymmetricSeparation(StrictModel):
    """D.4 — pyro bolts on the separation ring fire at slightly
    different times so the upper stage receives an unintended
    body-frame angular rate kick at the moment of separation.

    Operator authors the *resulting* angular rate kick on each body
    axis (rad/s, ±0.5 rad/s envelope = ~±28.6 deg/s — beyond this
    the FCS rate-loop trivially saturates + rejects the run). We
    don't model the bolt-by-bolt firing-time spread (needs a
    structural ring solver); the operator's mental model is "give
    me an N deg/s kick on axis X at the upper-stage separation and
    show me whether the control loop recovers".

    The kick is applied ONCE per Monte Carlo trial at the first
    successful separation event after t_start_s (the injector's
    armed_ flag suppresses re-application). For multi-stage
    rockets with multiple separation events, the kick attaches to
    the first event past t_start_s — schedule a SECOND
    `_FaultAsymmetricSeparation` instance via a separate
    `_FaultsHolder.separation` field if you want a kick on each
    event (future J-FAULT.5.WIDER-SWEEP).
    """

    # Activation time (s) — typically matches the scheduled
    # separation event time the Simulator is going to fire.
    t_start_s: float = Field(..., ge=0, alias="tStartS")
    # Body-frame angular rate kick (rad/s) per axis. Clamped
    # ±0.5 rad/s per axis at the Pydantic boundary; the C++
    # injector trusts the validated values.
    delta_omega_body_x_rad_s: float = Field(
        ..., ge=-0.5, le=0.5, alias="deltaOmegaBodyXRadS"
    )
    delta_omega_body_y_rad_s: float = Field(
        ..., ge=-0.5, le=0.5, alias="deltaOmegaBodyYRadS"
    )
    delta_omega_body_z_rad_s: float = Field(
        ..., ge=-0.5, le=0.5, alias="deltaOmegaBodyZRadS"
    )

    @model_validator(mode="after")
    def _all_fields_finite(self) -> "_FaultAsymmetricSeparation":
        import math
        for name, value in (
            ("t_start_s", self.t_start_s),
            ("delta_omega_body_x_rad_s", self.delta_omega_body_x_rad_s),
            ("delta_omega_body_y_rad_s", self.delta_omega_body_y_rad_s),
            ("delta_omega_body_z_rad_s", self.delta_omega_body_z_rad_s),
        ):
            if not math.isfinite(value):
                raise ValueError(
                    f"_FaultAsymmetricSeparation.{name} must be finite "
                    f"(got {value!r})."
                )
        return self


class _FaultBoltFailure(StrictModel):
    """D.5 — one or more pyro bolts fail to fire (hung-stage
    condition). The Simulator's `mass_model_->execute_separation`
    call is suppressed for any Cold / Hot / MIRV / Parallel
    separation event after `t_start_s` (Fairing + DropTank have
    their own dedicated D.6/D.7 injectors).

    The two stages stay physically connected — the upper engine
    pushes the entire stack, the propellant accounting keeps the
    lower stage included, the mass timeline never sees the
    expected `-mass_lower_dry` step. The test surface: does the
    flight FCS detect the missing separation (e.g. by comparing
    measured vs. expected acceleration) + does the FDIR escalate
    to range-safety in time?
    """

    t_start_s: float = Field(..., ge=0, alias="tStartS")

    @model_validator(mode="after")
    def _t_start_finite(self) -> "_FaultBoltFailure":
        import math
        if not math.isfinite(self.t_start_s):
            raise ValueError(
                f"_FaultBoltFailure.t_start_s must be finite "
                f"(got {self.t_start_s!r})."
            )
        return self


class _FaultFairingFailure(StrictModel):
    """D.6 — the protective payload fairing's mass-jet event fails.
    The upper stage keeps carrying the extra 5-15% fairing mass +
    the bluff-body aerodynamic shape into vacuum.

    Scope-matches ONLY the Fairing separation mode (Cold / Hot /
    MIRV / Parallel / DropTank pass through). The upper stage's
    mass timeline does NOT step down by `mass_fairing_kg` at the
    scheduled time; the AerodynamicsModel does NOT swap to the
    cleaner post-fairing-jet CD curve.
    """

    t_start_s: float = Field(..., ge=0, alias="tStartS")

    @model_validator(mode="after")
    def _t_start_finite(self) -> "_FaultFairingFailure":
        import math
        if not math.isfinite(self.t_start_s):
            raise ValueError(
                f"_FaultFairingFailure.t_start_s must be finite "
                f"(got {self.t_start_s!r})."
            )
        return self


class _FaultDropTankFailure(StrictModel):
    """D.7 — a strap-on drop-tank fails to release after burnout.
    The spent tank's dead mass stays attached.

    Scope-matches ONLY the DropTank separation mode. Same wire
    shape as D.6 fairing_failure for the founding fields; the
    optional `geometry_override` block (J-FAULT.5.WIDER-SWEEP,
    2026-06-08) adds operator-armed lateral CG asymmetry.

    Lateral CG asymmetry (J-FAULT.5.WIDER-SWEEP)
    ──────────────────────────────────────────────
    A REAL failed-release drop-tank sits on ONE side of the
    airframe, shifting the CG laterally by ~0.1-0.5 m for tactical
    classes (up to ~1.5 m for outboard pylons on cruise/strategic).
    The asymmetric mass distribution generates:
      * a CONSTANT rolling moment the active control loop must
        absorb (roll-fin authority sized for this is what tells
        the operator whether the FCS survives the failure);
      * a Y-axis CG offset that changes pitch/yaw dynamics
        (parallel-axis inertia shift — handled by the same R4.4.2
        machinery that processes disturbance CG shifts).

    The `geometry_override` field exposes the offset directly to
    the operator (sandbox iteration; Rule #34 advisory_only —
    operator-authored values, no catalog lookup required). When
    omitted (the default) the founding mass-only suppression
    behaviour is bit-exact (Rule #20).

    The catalog `stages[i].propulsion.drop_tank_geometry` block is
    the CANONICAL data source when the catalog carries it (today
    no archetype does — wider sweep tracked in MOCK_DEBT).
    """

    t_start_s: float = Field(..., ge=0, alias="tStartS")
    geometry_override: Optional["_DropTankFailureGeometryOverride"] = Field(
        default=None,
        alias="geometryOverride",
        description=(
            "J-FAULT.5.WIDER-SWEEP (2026-06-08) operator-armed lateral "
            "CG asymmetry. When omitted the failure is mass-only (bit-"
            "exact pre-WIDER-SWEEP). When present the offsets are "
            "applied ONE-SHOT via MassPropertiesModel::shift_cg on the "
            "first suppression event. Rule #34 advisory_only — operator-"
            "authored; the canonical catalog source is "
            "`stages[i].propulsion.drop_tank_geometry`."
        ),
    )

    @model_validator(mode="after")
    def _t_start_finite(self) -> "_FaultDropTankFailure":
        import math
        if not math.isfinite(self.t_start_s):
            raise ValueError(
                f"_FaultDropTankFailure.t_start_s must be finite "
                f"(got {self.t_start_s!r})."
            )
        return self


class _DropTankFailureGeometryOverride(StrictModel):
    """J-FAULT.5.WIDER-SWEEP (2026-06-08) — lateral CG offset that
    the failed-release drop-tank introduces on the airframe.

    Body-frame convention (matches MassPropertiesModel::shift_cg):
      * +Y = right side (operator's view from tail)
      * +Z = downward (body-fixed)

    The longitudinal (X) shift is intentionally NOT exposed — the
    mass-only suppression already keeps the dead mass at its
    nominal axial station, so the X-CG impact is captured there.

    Realistic envelope ±2.0 m:
      * Tactical drop-tanks (AIM-7 class): 0.1-0.5 m
      * Cruise/AGM-86 wingtip pods: 0.5-1.0 m
      * Strategic outboard pylons (B-52 class): up to 1.5 m
    """

    cg_offset_y_m: float = Field(
        ...,
        ge=-2.0,
        le=2.0,
        alias="cgOffsetYM",
        description=(
            "Body-Y lateral CG offset (+Y = right). Tactical: 0.1-0.5 m; "
            "cruise: 0.5-1.0 m; strategic: up to 1.5 m. Capped at ±2 m "
            "to bound the FCS authority test (anything larger is a "
            "structural failure, not a drop-tank pathology)."
        ),
    )
    cg_offset_z_m: float = Field(
        default=0.0,
        ge=-2.0,
        le=2.0,
        alias="cgOffsetZM",
        description=(
            "Body-Z vertical CG offset (+Z = down). Rare for drop-"
            "tanks (they're typically side-mounted, not belly/dorsal); "
            "defaults to 0. Same ±2 m bound as the Y offset."
        ),
    )

    @model_validator(mode="after")
    def _offsets_finite(self) -> "_DropTankFailureGeometryOverride":
        import math
        if not math.isfinite(self.cg_offset_y_m):
            raise ValueError(
                f"_DropTankFailureGeometryOverride.cg_offset_y_m must be "
                f"finite (got {self.cg_offset_y_m!r})."
            )
        if not math.isfinite(self.cg_offset_z_m):
            raise ValueError(
                f"_DropTankFailureGeometryOverride.cg_offset_z_m must be "
                f"finite (got {self.cg_offset_z_m!r})."
            )
        return self


class _FaultSeparation(StrictModel):
    """Holder for the 4 Phase 5 separation faults. All fields are
    independent + Optional — the operator can arm any subset (e.g.
    only D.4 + D.6 on the same run). Lives on `_FaultsHolder.
    separation` (added to the existing GncDraft.faults schema)."""

    asymmetric: Optional[_FaultAsymmetricSeparation] = Field(
        default=None, alias="asymmetric"
    )
    bolt_failure: Optional[_FaultBoltFailure] = Field(
        default=None, alias="boltFailure"
    )
    fairing_failure: Optional[_FaultFairingFailure] = Field(
        default=None, alias="fairingFailure"
    )
    drop_tank_failure: Optional[_FaultDropTankFailure] = Field(
        default=None, alias="dropTankFailure"
    )


# Late-bind the forward reference for Pydantic v2.
_FaultDropTankFailure.model_rebuild()


# ──────────────────────────────────────────────────────────────────────
# J-FAULT.9 — Phase 9: Flight Control System (FCS) computer faults
# (taxonomy H.1-H.4). A fifth fault, memory ECC error, was REMOVED
# permanently per operator decision 2026-06-19 — the host simulator's
# flat-memory model cannot meaningfully simulate a hardware STM32H7 ECC
# fault; it is no longer a planned fault.
# ──────────────────────────────────────────────────────────────────────


class _FaultWatchdogTimeout(StrictModel):
    """J-FAULT.9.1 (Phase 9, taxonomy H.1, 2026-06-07) — hardware
    watchdog asserts FCS reset mid-flight. The Simulator clears EKF
    state, zeros control integrators, and holds autopilot output at
    zero for `recoveryDelayS` seconds (modelling the IWDG-reset +
    RTOS-boot + EKF-warm-up window).

    Tests:
      * autopilot re-acquisition after a forced reset,
      * EKF convergence from truth-state warm-start (the host
        simulator's best approximation; a real FCS would warm-start
        from sensor readings with unknown bias).

    HONEST SCOPE (Rule #36): the host simulator does NOT actually
    reboot — it only resets the EKF + control state. Modelling the
    full RAM-clear behaviour needs the embedded twin's stm32h7_fault
    _dump driver (deferred: `MOCK_DEBT::fcs-watchdog-embedded-fidelity
    -pending`).

    Bounds:
      * `tStartS` ≥ 0 — `0` = "watchdog fires at ignition" (catastrophic
        edge case the operator may want to test).
      * `recoveryDelayS` ∈ [0.01, 5.0] — real STM32H7 IWDG reset +
        RTOS boot + EKF warm-up is ~50-200 ms; envelope covers
        best/worst case + leaves head-room for slow-boot scenarios.

    Consumer: `fcs_resolver.build_fcs_fault_config` → C++
    `WatchdogTimeoutFaultInjector::apply_reset` (via FcsFaultManager
    pre-tick step) → Simulator state reset hook + `GncFaultInjectionPanel`
    (FCS group, 1st sub-section) + `test_fcs_fault_injection.py`.
    """

    t_start_s: float = Field(..., ge=0, alias="tStartS")
    recovery_delay_s: float = Field(
        0.1, ge=0.01, le=5.0, alias="recoveryDelayS"
    )

    @model_validator(mode="after")
    def _values_finite(self) -> "_FaultWatchdogTimeout":
        import math

        if not math.isfinite(self.t_start_s) or not math.isfinite(
            self.recovery_delay_s
        ):
            raise ValueError(
                "_FaultWatchdogTimeout fields must be finite "
                f"(got t_start_s={self.t_start_s!r}, "
                f"recovery_delay_s={self.recovery_delay_s!r}). "
                "NaN/Inf would silently no-op the C++ injector."
            )
        return self


class _FaultMathNan(StrictModel):
    """J-FAULT.9.2 (Phase 9, taxonomy H.2, 2026-06-07) — NaN injection
    into a chosen SimSnapshot field at `tStartS`. NaN has the
    "infectious" IEEE-754 property: every arithmetic touching it
    produces NaN; every comparison against NaN returns false. Tests
    whether the downstream EKF + controller + allocator have Rule #12
    isfinite sanitisation barriers that catch + recover BEFORE the
    actuator receives a NaN command.

    Target field selector (operator chooses one):
      * `position`     — corrupts SimSnapshot.pos_ned[0]
      * `velocity`     — corrupts SimSnapshot.vel_ned[0] (default)
      * `attitude`     — corrupts SimSnapshot.quat[0] (scalar component)
      * `angularRate`  — corrupts SimSnapshot.omega_body[0]

    HONEST SCOPE (Rule #36): mutates ONLY the SimSnapshot the EKF +
    controller see. The underlying truth state vector is untouched
    (the physical rocket cannot have a NaN position; it's a
    measurement / estimation artefact).

    Bounds:
      * `tStartS` ≥ 0
      * `target` ∈ {"position", "velocity", "attitude", "angularRate"}.

    Consumer: `fcs_resolver.build_fcs_fault_config` → C++
    `MathNanFaultInjector::apply_nan` (via FcsFaultManager snapshot-
    corruption hook) + `GncFaultInjectionPanel` (FCS group, 2nd
    sub-section) + `test_fcs_fault_injection.py`.
    """

    t_start_s: float = Field(..., ge=0, alias="tStartS")
    target: Literal["position", "velocity", "attitude", "angularRate"] = Field(
        "velocity", alias="target"
    )

    @model_validator(mode="after")
    def _t_start_finite(self) -> "_FaultMathNan":
        import math

        if not math.isfinite(self.t_start_s):
            raise ValueError(
                "_FaultMathNan.t_start_s must be finite + >= 0 "
                f"(got {self.t_start_s!r}). NaN/Inf would silently "
                "no-op the C++ injector."
            )
        return self


class _FaultStackOverflow(StrictModel):
    """J-FAULT.9.3 (Phase 9, taxonomy H.3, 2026-06-07) — RTOS task
    kill at `tStartS`. The affected subsystem is "frozen" (output
    held at last value, or zeroed for the Control target) for
    `recoveryTicks` ticks before re-initialisation.

    Target subsystem (operator chooses one):
      * `navigation` — EKF output held at last good state
      * `guidance`   — guidance command held at last value
      * `control`    — controller output zeroed (open-loop free flight) (default)
      * `allocator`  — actuator allocator command held at last value

    HONEST SCOPE (Rule #36): real stack-canary detection lives in
    `embedded/runtime/wcet_monitor.cpp` + `embedded/runtime/rt_task.cpp`
    at the RTOS level. This injector models only the OBSERVABLE effect
    on the Simulator. Modelling the full RTOS kill-and-restart in the
    host needs an embedded twin replay (deferred: `MOCK_DEBT::fcs-
    stack-overflow-embedded-fidelity-pending`).

    Bounds:
      * `tStartS` ≥ 0
      * `recoveryTicks` ∈ [1, 1000] — single-tick blip = best case,
        ≥ 50 ticks at 1 kHz = realistic RTOS kill + re-init,
        1000 = catastrophic stress test.

    Consumer: `fcs_resolver.build_fcs_fault_config` → C++
    `StackOverflowFaultInjector::apply_task_kill` (via FcsFaultManager
    pre-tick step) + `GncFaultInjectionPanel` (FCS group, 3rd
    sub-section) + `test_fcs_fault_injection.py`.
    """

    t_start_s: float = Field(..., ge=0, alias="tStartS")
    target: Literal["navigation", "guidance", "control", "allocator"] = Field(
        "control", alias="target"
    )
    recovery_ticks: int = Field(1, ge=1, le=1000, alias="recoveryTicks")

    @model_validator(mode="after")
    def _t_start_finite(self) -> "_FaultStackOverflow":
        import math

        if not math.isfinite(self.t_start_s):
            raise ValueError(
                "_FaultStackOverflow.t_start_s must be finite + >= 0 "
                f"(got {self.t_start_s!r}). NaN/Inf would silently "
                "no-op the C++ injector."
            )
        return self


class _FaultWcetViolation(StrictModel):
    """J-FAULT.9.4 (Phase 9, taxonomy H.4, 2026-06-07) — tick takes
    longer than its Worst-Case Execution Time budget. The Simulator
    perturbs the EKF dt by `delayFactor` for `affectedTicks`
    consecutive ticks starting at `tStartS`.

    Two operator modes (Rule #56 distinct labels):
      * `stretch` — perturbed_dt = nominal_dt × delayFactor; tests
        EKF dt-robustness (filter stability under 2-5× stretched dt).
      * `skip`    — perturbed_dt + controller output zeroed for one
        tick; tests controller survival of a missed update cycle.

    HONEST SCOPE (Rule #36): the host simulator's deterministic loop
    cannot literally drop a tick — the integrator always runs at
    fixed dt. "Skip" approximates by stretching + zeroing the
    controller for one tick (the closest to "no update this tick"
    that the deterministic loop permits). Real RTOS-level tick-skip
    behaviour is captured in `embedded/runtime/wcet_monitor.cpp`;
    embedded twin replay is the highest-fidelity path (deferred:
    `MOCK_DEBT::fcs-wcet-embedded-replay-pending`).

    The Simulator exports the perturbed dt and ClosedLoopRunner consumes it
    in the navigation clock. ``skip`` additionally suppresses guidance,
    control and allocation and forces a neutral actuator command for the
    affected cycle. Runtime counters report the exact consumed tick count.

    Bounds:
      * `tStartS` ≥ 0
      * `delayFactor` ∈ [1.1, 10.0] — < 1.1 = below noise floor of
        a real RTOS jitter; > 10 = unrealistic + risks integrator
        instability. C++ clamps defensively (Rule #12 + Rule #32).
      * `affectedTicks` ∈ [1, 100] — single-tick glitch typical;
        cascading > 100 ticks ⇒ the scheduler is hung not slow ⇒
        belongs in H.1 watchdog_timeout instead.

    Consumer: `fcs_resolver.build_fcs_fault_config` → C++
    `WcetViolationFaultInjector::apply_tick_delay` (via FcsFaultManager
    dt-perturbation hook) + `GncFaultInjectionPanel` (FCS group, 4th
    sub-section) + `test_fcs_fault_injection.py`.
    """

    t_start_s: float = Field(..., ge=0, alias="tStartS")
    delay_factor: float = Field(2.0, ge=1.1, le=10.0, alias="delayFactor")
    affected_ticks: int = Field(1, ge=1, le=100, alias="affectedTicks")
    mode: Literal["stretch", "skip"] = Field("stretch", alias="mode")

    @model_validator(mode="after")
    def _values_finite(self) -> "_FaultWcetViolation":
        import math

        if not math.isfinite(self.t_start_s) or not math.isfinite(
            self.delay_factor
        ):
            raise ValueError(
                "_FaultWcetViolation numeric fields must be finite "
                f"(got t_start_s={self.t_start_s!r}, "
                f"delay_factor={self.delay_factor!r}). NaN/Inf would "
                "silently no-op the C++ injector."
            )
        return self


class _FaultFcs(StrictModel):
    """J-FAULT.9 — Phase 9 holder for the 4 operator-armable FCS faults
    (H.1-H.4). All fields are independent + Optional — the operator
    can arm any subset (e.g. only H.1 + H.2 on the same run). Lives
    on `_FaultsHolder.fcs` (added to the existing GncDraft.faults
    schema).

    Memory ECC error is intentionally absent — that fault was REMOVED
    permanently per operator decision 2026-06-19 (the host simulator's
    flat-memory model cannot meaningfully simulate hardware STM32H7
    bit-flips); it is no longer a planned fault.
    """

    watchdog_timeout: Optional[_FaultWatchdogTimeout] = Field(
        default=None, alias="watchdogTimeout"
    )
    math_nan: Optional[_FaultMathNan] = Field(default=None, alias="mathNan")
    stack_overflow: Optional[_FaultStackOverflow] = Field(
        default=None, alias="stackOverflow"
    )
    wcet_violation: Optional[_FaultWcetViolation] = Field(
        default=None, alias="wcetViolation"
    )


# ──────────────────────────────────────────────────────────────────────
# J-FAULT.7 (Phase 7, 2026-06-07) — Communications fault injection
# (taxonomy F: F.1 can_bus_drop + F.2 uart_corruption + F.3
# telemetry_loss + F.4 gps_spoofing + F.5 gps_jamming). Operator-facing
# via `GncFaultInjectionPanel` Communications group. Backend: ``comms_
# resolver.build_comms_fault_config`` → C++ ``CommsFaultConfig`` →
# ``Simulator.set_comms_fault_config``.
#
# HONEST SCOPE (Rule #36): the host simulator models the OBSERVABLE
# behaviour of these comms faults via flags + counters on the
# CommsFaultManager (`is_can_bus_down`, `is_telemetry_down`, `is_gps_
# jammed`, `gps_position_offset_ned`). The callsite wiring (actual CAN
# packet drop / UART frame mangle / WS suppression / EKF GPS-skip /
# nav delta addition) is wider sweep — see MOCK_DEBT::comms-* entries.
# Until then the injectors are observable via the manager accessors +
# audit-log entries only; runtime trajectories are bit-exact baseline.
# ──────────────────────────────────────────────────────────────────────


class _FaultCanBusDrop(StrictModel):
    """J-FAULT.7.1 (taxonomy F.1) — CAN bus packet loss for a defined
    window. Sets `is_can_bus_down(t) = True` for any CAN-routed sensor
    read or actuator command during the window.

    Bounds:
      * `tStartS` ≥ 0 (0 = drop at ignition)
      * `tEndS` ≥ tStartS (0 = never end — defensive, prefer explicit end)
      * `busId` ∈ [0, 4] — STM32H7 has 2 FDCAN peripherals (FDCAN1/2),
        extras are slot reservations for multi-bus boards.

    HONEST SCOPE: callsite wiring deferred — MOCK_DEBT::comms-can-bus-
    drop-callsite-wiring-pending.
    """

    t_start_s: float = Field(..., ge=0, alias="tStartS")
    t_end_s: float = Field(0.0, ge=0, alias="tEndS")
    bus_id: int = Field(0, ge=0, le=4, alias="busId")

    @model_validator(mode="after")
    def _values_finite(self) -> "_FaultCanBusDrop":
        import math

        if not math.isfinite(self.t_start_s) or not math.isfinite(self.t_end_s):
            raise ValueError(
                "_FaultCanBusDrop time fields must be finite "
                f"(got tStartS={self.t_start_s!r}, tEndS={self.t_end_s!r})."
            )
        return self


class _FaultUartCorruption(StrictModel):
    """J-FAULT.7.2 (taxonomy F.2) — probabilistic UART bit-flip events
    on a chosen UART id during a window. Advances the manager's
    corruption counter on each firing (caller-owned RNG, Rule #20
    deterministic with the manager's derived seed).

    Bounds:
      * `tStartS` ≥ 0
      * `tEndS` ≥ tStartS
      * `uartId` ∈ [0, 8] — typical FCS has 4-6 UARTs; 8 covers extras
      * `corruptionProb` ∈ [0, 1] — per-tick probability of a corruption
        event firing while in window.

    EXECUTION GATE: no catalog/runtime map binds ``uart_id`` to a concrete
    frame producer and consumer. POST /api/runs rejects this block with 422
    and the UI disables new authoring. The typed model remains readable only
    to load and disarm persisted drafts; an internal random counter is not
    evidence of corrupted communication.
    """

    t_start_s: float = Field(..., ge=0, alias="tStartS")
    t_end_s: float = Field(0.0, ge=0, alias="tEndS")
    uart_id: int = Field(0, ge=0, le=8, alias="uartId")
    corruption_prob: float = Field(
        0.01, ge=0.0, le=1.0, alias="corruptionProb"
    )

    @model_validator(mode="after")
    def _values_finite(self) -> "_FaultUartCorruption":
        import math

        if not all(
            math.isfinite(v)
            for v in (self.t_start_s, self.t_end_s, self.corruption_prob)
        ):
            raise ValueError(
                "_FaultUartCorruption numeric fields must be finite."
            )
        return self


class _FaultTelemetryLoss(StrictModel):
    """J-FAULT.7.3 (taxonomy F.3) — ground-link downlink packet loss for
    a window on a chosen channel (REST / WS / Both).

    Bounds:
      * `tStartS` ≥ 0, `tEndS` ≥ tStartS
      * `channel` ∈ {"rest", "ws", "both"} (mirror of C++ TelemetryChannel
        enum: Rest='R', Ws='W', Both='B').

    HONEST SCOPE: frame suppression is wired on the WS relay
    (set_telemetry_suppressed) + the FastAPI WS telemetry endpoint
    (_is_telemetry_suppressed) + the GCS REST broadcast path
    (_is_gcs_telemetry_suppressed). The channel enum (rest/ws/both)
    determines which downstream emit path is gated.
    """

    t_start_s: float = Field(..., ge=0, alias="tStartS")
    t_end_s: float = Field(0.0, ge=0, alias="tEndS")
    channel: Literal["rest", "ws", "both"] = Field("both", alias="channel")

    @model_validator(mode="after")
    def _values_finite(self) -> "_FaultTelemetryLoss":
        import math

        if not math.isfinite(self.t_start_s) or not math.isfinite(self.t_end_s):
            raise ValueError(
                "_FaultTelemetryLoss time fields must be finite."
            )
        return self


class _FaultGpsSpoofing(StrictModel):
    """J-FAULT.7.4 (taxonomy F.4) — GPS coordinates perturbed by a chosen
    NED-frame offset during a window. The C++ injector converts the
    lat/lon deltas to N/E meters using a WGS-84 equator approximation
    (Rule #34 documented limitation, ±0.5% at typical mission lats).

    Bounds:
      * `tStartS` ≥ 0, `tEndS` ≥ tStartS
      * `|deltaLatDeg|` ≤ 5.0 (~500 km — catastrophic spoofing range)
      * `|deltaLonDeg|` ≤ 5.0
      * `|deltaAltM|` ≤ 5000.0

    HONEST SCOPE: nav backend wire deferred — MOCK_DEBT::comms-gps-
    spoofing-nav-backend-wire-pending.
    """

    t_start_s: float = Field(..., ge=0, alias="tStartS")
    t_end_s: float = Field(0.0, ge=0, alias="tEndS")
    delta_lat_deg: float = Field(
        0.0, ge=-5.0, le=5.0, alias="deltaLatDeg"
    )
    delta_lon_deg: float = Field(
        0.0, ge=-5.0, le=5.0, alias="deltaLonDeg"
    )
    delta_alt_m: float = Field(
        0.0, ge=-5000.0, le=5000.0, alias="deltaAltM"
    )

    @model_validator(mode="after")
    def _values_finite(self) -> "_FaultGpsSpoofing":
        import math

        if not all(
            math.isfinite(v)
            for v in (
                self.t_start_s, self.t_end_s,
                self.delta_lat_deg, self.delta_lon_deg, self.delta_alt_m,
            )
        ):
            raise ValueError("_FaultGpsSpoofing numeric fields must be finite.")
        return self


class _FaultGpsJamming(StrictModel):
    """J-FAULT.7.5 (taxonomy F.5) — GPS signal-blocking for a window.
    Sets `is_gps_jammed(t) = True` when `jammingStrength ≥ 0.5`
    (binary today; progressive degradation reserved for wider sweep).

    Bounds:
      * `tStartS` ≥ 0, `tEndS` ≥ tStartS
      * `jammingStrength` ∈ [0, 1] — < 0.5 = no jamming, ≥ 0.5 = jammed.

    HONEST SCOPE: nav backend GPS-skip wire deferred — MOCK_DEBT::comms-
    gps-jamming-ekf-skip-pending. Also: progressive degradation model
    deferred (same entry).
    """

    t_start_s: float = Field(..., ge=0, alias="tStartS")
    t_end_s: float = Field(0.0, ge=0, alias="tEndS")
    jamming_strength: float = Field(
        1.0, ge=0.0, le=1.0, alias="jammingStrength"
    )

    @model_validator(mode="after")
    def _values_finite(self) -> "_FaultGpsJamming":
        import math

        if not all(
            math.isfinite(v)
            for v in (self.t_start_s, self.t_end_s, self.jamming_strength)
        ):
            raise ValueError("_FaultGpsJamming numeric fields must be finite.")
        return self


class _FaultComms(StrictModel):
    """J-FAULT.7 — Phase 7 holder for the 5 operator-armable communications
    faults (F.1-F.5). All fields are independent + Optional — the operator
    can arm any subset. Lives on the existing GncDraft.commsFault wire
    field (added to GncDraft) and on `RunRequest.comms_fault`.
    """

    can_bus_drop: Optional[_FaultCanBusDrop] = Field(
        default=None, alias="canBusDrop"
    )
    uart_corruption: Optional[_FaultUartCorruption] = Field(
        default=None, alias="uartCorruption"
    )
    telemetry_loss: Optional[_FaultTelemetryLoss] = Field(
        default=None, alias="telemetryLoss"
    )
    gps_spoofing: Optional[_FaultGpsSpoofing] = Field(
        default=None, alias="gpsSpoofing"
    )
    gps_jamming: Optional[_FaultGpsJamming] = Field(
        default=None, alias="gpsJamming"
    )


# ──────────────────────────────────────────────────────────────────────
# J-FAULT.8 (Phase 8, 2026-06-07) — Power fault injection
# (taxonomy G: G.1 battery_sag + G.2 bus_undervoltage + G.3 power_surge).
# Operator-facing via `GncFaultInjectionPanel` Power group. Backend:
# ``power_resolver.build_power_fault_config`` → C++ ``PowerFaultConfig``
# → ``Simulator.set_power_fault_config``.
#
# HONEST SCOPE: the PowerFaultManager exposes `bus_voltage_V()` +
# `is_brownout(threshold_V)`. The wider-sweep SimInaSource HAL hook
# that feeds the FCS brownout monitor is deferred — MOCK_DEBT::power-
# fault-fcs-brownout-wire-pending. Until then the perturbed voltage
# is observable via the manager accessor + audit-log only.
# ──────────────────────────────────────────────────────────────────────


class _FaultBatterySag(StrictModel):
    """J-FAULT.8.1 (taxonomy G.1) — battery voltage drops linearly from
    `vStartV` to `vEndV` between `tStartS` and `tEndS`. Models real LiPo
    discharge under high-current loads (motor draw + actuator surge).
    The `cellsFailed` parameter further reduces effective capacity
    (subsumes the original taxonomy G.2 battery_cell_failure scenario).

    Bounds:
      * `tStartS` ≥ 0, `tEndS` ≥ tStartS
      * `vStartV` ∈ [6.0, 28.0] — 4-cell LiPo full = 12.6 V, 7-cell = 25.2 V
      * `vEndV` ∈ [4.0, vStartV] (validator enforces ordering)
      * `cellsFailed` ∈ [0, 4] — each failed cell drops ~4.2 V from the
        effective bus voltage (LiPo nominal cell voltage).
    """

    t_start_s: float = Field(..., ge=0, alias="tStartS")
    t_end_s: float = Field(10.0, ge=0, alias="tEndS")
    v_start_V: float = Field(12.6, ge=6.0, le=28.0, alias="vStartV")
    v_end_V: float = Field(9.6, ge=4.0, le=28.0, alias="vEndV")
    cells_failed: int = Field(0, ge=0, le=4, alias="cellsFailed")

    @model_validator(mode="after")
    def _validate(self) -> "_FaultBatterySag":
        import math

        if not all(
            math.isfinite(v)
            for v in (self.t_start_s, self.t_end_s, self.v_start_V, self.v_end_V)
        ):
            raise ValueError("_FaultBatterySag numeric fields must be finite.")
        if self.v_end_V > self.v_start_V:
            raise ValueError(
                f"_FaultBatterySag.vEndV ({self.v_end_V}) must be <= vStartV "
                f"({self.v_start_V}) — discharge means voltage drops."
            )
        return self


class _FaultBusUndervoltage(StrictModel):
    """J-FAULT.8.2 (taxonomy G.2) — power bus voltage forced to
    `vBrownoutV` for a window. Tests FCS brownout detection
    (the wider-sweep INA226 monitor hook reacts to this).

    Bounds:
      * `tStartS` ≥ 0, `tEndS` > tStartS (no zero-length brownouts)
      * `vBrownoutV` ∈ [0.0, 12.0] — force-to-zero is the catastrophic case.
    """

    t_start_s: float = Field(..., ge=0, alias="tStartS")
    t_end_s: float = Field(1.0, ge=0, alias="tEndS")
    v_brownout_V: float = Field(8.0, ge=0.0, le=12.0, alias="vBrownoutV")

    @model_validator(mode="after")
    def _validate(self) -> "_FaultBusUndervoltage":
        import math

        if not all(
            math.isfinite(v)
            for v in (self.t_start_s, self.t_end_s, self.v_brownout_V)
        ):
            raise ValueError(
                "_FaultBusUndervoltage numeric fields must be finite."
            )
        if self.t_end_s <= self.t_start_s:
            raise ValueError(
                f"_FaultBusUndervoltage.tEndS ({self.t_end_s}) must be "
                f"> tStartS ({self.t_start_s})."
            )
        return self


class _FaultPowerSurge(StrictModel):
    """J-FAULT.8.3 (taxonomy G.3) — transient over-voltage spike at
    `tStartS` lasting `durationS` (default 0.01 s = 10 ms — realistic
    capacitive discharge spike). Voltage rises by `surgeMagnitudeV`.

    Bounds:
      * `tStartS` ≥ 0
      * `durationS` ∈ [0.001, 1.0] — 1 ms to 1 second spike
      * `surgeMagnitudeV` ∈ [0.0, 20.0] — 20V on a 12V bus = catastrophic.
    """

    t_start_s: float = Field(..., ge=0, alias="tStartS")
    duration_s: float = Field(0.01, ge=0.001, le=1.0, alias="durationS")
    surge_magnitude_V: float = Field(
        4.0, ge=0.0, le=20.0, alias="surgeMagnitudeV"
    )

    @model_validator(mode="after")
    def _validate(self) -> "_FaultPowerSurge":
        import math

        if not all(
            math.isfinite(v)
            for v in (self.t_start_s, self.duration_s, self.surge_magnitude_V)
        ):
            raise ValueError("_FaultPowerSurge numeric fields must be finite.")
        return self


class _FaultPower(StrictModel):
    """J-FAULT.8 — Phase 8 holder for the 3 operator-armable power
    faults (G.1-G.3). All fields are independent + Optional — the
    operator can arm any subset; the C++ manager chains G.1 → G.2 → G.3
    onto a nominal bus voltage.
    """

    battery_sag: Optional[_FaultBatterySag] = Field(
        default=None, alias="batterySag"
    )
    bus_undervoltage: Optional[_FaultBusUndervoltage] = Field(
        default=None, alias="busUndervoltage"
    )
    power_surge: Optional[_FaultPowerSurge] = Field(
        default=None, alias="powerSurge"
    )


# ──────────────────────────────────────────────────────────────────────
# J-FAULT.10 (Phase 10, 2026-06-07) — Environment fault injection
# (taxonomy I: I.1 wind_gust + I.2 thermal_layer + I.3 emi_interference
# + I.4 solar_flare). Operator-facing via `GncFaultInjectionPanel`
# Environment group. Backend: ``environment_resolver.build_environment_
# fault_config`` → C++ ``EnvironmentFaultConfig`` → ``Simulator.set_
# environment_fault_config``.
#
# HONEST SCOPE (Rule #36): the EnvironmentFaultManager exposes
# wind_perturbation_ned + density_multiplier + is_sensor_jammed +
# solar_severity accessors. Callsite wiring (aero wind input + atmo
# density lookup + sensor noise pipelines + GPS skip + mag noise + ECC
# rate) is wider sweep — see MOCK_DEBT::env-fault-* entries (6 entries).
# Until then the perturbations are observable via the manager accessors
# + audit-log only; runtime trajectories are bit-exact baseline.
# ──────────────────────────────────────────────────────────────────────


class _FaultWindGust(StrictModel):
    """J-FAULT.10.1 (taxonomy I.1) — sudden wind step at t_start_s
    lasting duration_s (typical 3-10 s for max-Q gusts). Adds an
    NED-frame wind vector (gustNorthMps + gustEastMps + gustDownMps).

    Bounds:
      * tStartS ≥ 0
      * durationS ∈ [0.1, 60.0] — 100ms to 1min gust
      * |gust_*_mps| ≤ 100.0 — 100 m/s = ~360 km/h Saturn-V class

    Runtime scope: Simulator::compute_derivative adds the gust to the NED wind
    before forming aerodynamic relative velocity. The runtime report reads the
    injector's consumer-owned application counter.
    """

    t_start_s: float = Field(..., ge=0, alias="tStartS")
    duration_s: float = Field(5.0, ge=0.1, le=60.0, alias="durationS")
    gust_north_mps: float = Field(
        10.0, ge=-100.0, le=100.0, alias="gustNorthMps"
    )
    gust_east_mps: float = Field(
        0.0, ge=-100.0, le=100.0, alias="gustEastMps"
    )
    gust_down_mps: float = Field(
        0.0, ge=-100.0, le=100.0, alias="gustDownMps"
    )

    @model_validator(mode="after")
    def _values_finite(self) -> "_FaultWindGust":
        import math

        if not all(
            math.isfinite(v)
            for v in (self.t_start_s, self.duration_s,
                      self.gust_north_mps, self.gust_east_mps, self.gust_down_mps)
        ):
            raise ValueError("_FaultWindGust numeric fields must be finite.")
        return self


class _FaultThermalLayer(StrictModel):
    """J-FAULT.10.2 (taxonomy I.2) — sudden density step at
    transitionAltitudeM (typical tropopause shoulder ~5000-12000 m).
    Above the transition, density × densityMultiplier (< 1.0 = drop,
    > 1.0 = inversion).

    Bounds:
      * tStartS ≥ 0
      * durationS ∈ [0.1, 600.0] — 100ms to 10min (transit time)
      * transitionAltitudeM ∈ [0, 100_000]
      * densityMultiplier ∈ [0.5, 2.0]

    HONEST SCOPE: AtmosphereModel density lookup wire deferred —
    MOCK_DEBT::env-fault-thermal-layer-atmo-wire-pending.
    """

    t_start_s: float = Field(..., ge=0, alias="tStartS")
    duration_s: float = Field(30.0, ge=0.1, le=600.0, alias="durationS")
    transition_altitude_m: float = Field(
        5000.0, ge=0.0, le=100000.0, alias="transitionAltitudeM"
    )
    density_multiplier: float = Field(
        0.85, ge=0.5, le=2.0, alias="densityMultiplier"
    )

    @model_validator(mode="after")
    def _values_finite(self) -> "_FaultThermalLayer":
        import math

        if not all(
            math.isfinite(v)
            for v in (self.t_start_s, self.duration_s,
                      self.transition_altitude_m, self.density_multiplier)
        ):
            raise ValueError("_FaultThermalLayer numeric fields must be finite.")
        return self


class _FaultEmiInterference(StrictModel):
    """J-FAULT.10.3 (taxonomy I.3) — broadband EMI noise floor on a
    chosen sensor channel for [tStartS, tEndS]. Operator picks a channel
    (imu/gps/mag/baro/pitot/all). Magnitude is the noise floor in dB.

    Bounds:
      * tStartS ≥ 0, tEndS ≥ tStartS
      * channel ∈ {"imu", "gps", "mag", "baro", "pitot", "all"}
      * noiseFloorDB ∈ [0.0, 120.0] — 120 dB ≈ Soviet-era radar jamming

    HONEST SCOPE: sensor noise pipeline wire deferred —
    MOCK_DEBT::env-fault-emi-sensor-noise-wire-pending.
    """

    t_start_s: float = Field(..., ge=0, alias="tStartS")
    t_end_s: float = Field(5.0, ge=0, alias="tEndS")
    channel: Literal["imu", "gps", "mag", "baro", "pitot", "all"] = Field(
        "all", alias="channel"
    )
    noise_floor_dB: float = Field(
        40.0, ge=0.0, le=120.0, alias="noiseFloorDB"
    )

    @model_validator(mode="after")
    def _values_finite(self) -> "_FaultEmiInterference":
        import math

        if not all(
            math.isfinite(v)
            for v in (self.t_start_s, self.t_end_s, self.noise_floor_dB)
        ):
            raise ValueError("_FaultEmiInterference numeric fields must be finite.")
        return self


class _FaultSolarFlare(StrictModel):
    """J-FAULT.10.4 (taxonomy I.4) — sustained solar storm event (X-class
    scale 0.0-1.0). Combines: GPS rejection probability + mag noise +
    ECC error rate (the wider sweep wires each downstream consumer).

    Bounds:
      * tStartS ≥ 0
      * durationS ∈ [1.0, 7200.0] — 1s to 2hrs (real flares 10-60min)
      * severity ∈ [0.0, 1.0] — normalised X-class intensity

    HONEST SCOPE: severity is STATIC across the window today (no time-
    varying profile). Wider sweep adds NOAA SWPC X-class envelope —
    MOCK_DEBT::env-fault-solar-flare-severity-profile-pending. Downstream
    consumer wire deferred — MOCK_DEBT::env-fault-solar-flare-sensor-
    wire-pending.
    """

    t_start_s: float = Field(..., ge=0, alias="tStartS")
    duration_s: float = Field(120.0, ge=1.0, le=7200.0, alias="durationS")
    severity: float = Field(0.5, ge=0.0, le=1.0, alias="severity")

    @model_validator(mode="after")
    def _values_finite(self) -> "_FaultSolarFlare":
        import math

        if not all(
            math.isfinite(v)
            for v in (self.t_start_s, self.duration_s, self.severity)
        ):
            raise ValueError("_FaultSolarFlare numeric fields must be finite.")
        return self


class _FaultEnvironment(StrictModel):
    """J-FAULT.10 — Phase 10 holder for the 4 operator-armable
    environment faults (I.1-I.4). All fields are independent + Optional.
    """

    wind_gust: Optional[_FaultWindGust] = Field(
        default=None, alias="windGust"
    )
    thermal_layer: Optional[_FaultThermalLayer] = Field(
        default=None, alias="thermalLayer"
    )
    emi_interference: Optional[_FaultEmiInterference] = Field(
        default=None, alias="emiInterference"
    )
    solar_flare: Optional[_FaultSolarFlare] = Field(
        default=None, alias="solarFlare"
    )


class ActuatorFaultInjection(StrictModel):
    """Optional actuator fault injection scenarios (Rule #12 adversarial,
    Phase 2 taxonomy B). Operator-facing via ``GncFaultInjectionPanel``
    (Actuators group, J-FAULT.2.1). Backend: ``actuator_resolver.build_
    actuator_fault_config`` → C++ ``ActuatorFaultConfig`` →
    ``Simulator.set_actuator_fault_config`` (attaches an
    ``ActuatorFaultManager`` that steps every armed injector before the
    per-tick ``actuator_->update``). Phase 2 follow-up sub-sessions add
    servo_runaway (B.2) / servo_rate_limited (B.3) / tvc_stuck (B.4) here.
    fin_loss (B.5) is grouped here for operator-UX reasons (lives in
    the Actuators panel) but routes through ``Simulator.set_fin_loss_
    event`` instead of ``ActuatorFaultConfig`` — see ``_FaultFinLoss``.
    """

    servo_stuck: Optional[_FaultServoStuck] = Field(
        None,
        alias="servoStuck",
        description=(
            "B.1 servo_stuck — a single fin servo locks at jamAngleRad "
            "from tStartS onward (R4.4.3 jam_fin mechanism). Tests the "
            "allocator's cross-axis compensation + controller robustness "
            "to actuator loss (Rule #18). Consumer: ``actuator_resolver."
            "build_actuator_fault_config`` → C++ ``ServoStuckFaultInjector`` "
            "(via ``ActuatorFaultManager``) + ``GncFaultInjectionPanel`` "
            "(J-FAULT.2.1 Actuators group) + ``test_actuator_fault_"
            "injection.py``."
        ),
        **audience("operator"),
    )

    servo_runaway: Optional[_FaultServoRunaway] = Field(
        None,
        alias="servoRunaway",
        description=(
            "B.2 servo_runaway — a single fin servo drives to ±delta_max "
            "(mechanical stop) ignoring commands from tStartS onward. "
            "Worst-case control authority drain per AIAA-G-077 §5.4. "
            "REUSES the jam_fin mechanism with the model's mechanical "
            "stop as the target. ``direction = +1`` ⇒ delta_max, "
            "``direction = -1`` ⇒ delta_min. Consumer: ``actuator_"
            "resolver.build_actuator_fault_config`` → C++ "
            "``ServoRunawayFaultInjector`` (via ``ActuatorFaultManager``) "
            "+ ``GncFaultInjectionPanel`` (Actuators group) + "
            "``test_actuator_fault_injection.py``."
        ),
        **audience("operator"),
    )

    servo_rate_limited: Optional[_FaultServoRateLimited] = Field(
        None,
        alias="servoRateLimited",
        description=(
            "B.3 servo_rate_limited — a single fin servo's per-tick rate "
            "ceiling drops to rateMaxRadS from tStartS onward. Tests the "
            "controller's response to degraded actuator bandwidth (PWM "
            "jitter, motor brown-out, mechanical binding, commanded slew "
            "rate exceeds available current). UNLIKE B.1 + B.2 (which "
            "reuse jam_fin), this uses a NEW per-fin rate cap mechanism "
            "on ActuatorModel — ``set_fin_rate_max(idx, rate)`` overrides "
            "the model's nominal rate_max for the named fin only; "
            "``clear_fin_rate_max(idx)`` reverts it on Monte Carlo reset. "
            "Consumer: ``actuator_resolver.build_actuator_fault_config`` "
            "→ C++ ``ServoRateLimitedFaultInjector`` (via "
            "``ActuatorFaultManager``) + ``GncFaultInjectionPanel`` "
            "(Actuators group, 3rd sub-section) + "
            "``test_actuator_fault_injection.py``."
        ),
        **audience("operator"),
    )

    tvc_stuck: Optional[_FaultTvcStuck] = Field(
        None,
        alias="tvcStuck",
        description=(
            "B.4 tvc_stuck — Thrust-Vector Control nozzle locks at a "
            "2-axis (pitch + yaw) target from tStartS onward. Tests "
            "controller + allocator robustness to TVC actuator loss "
            "(Rule #18). DIFFERENT target model from B.1-B.3 (which "
            "all target the fin ActuatorModel) — B.4 targets the "
            "separate TvcModel (flight_essential stub today; full "
            "Simulator integration deferred to J-FAULT.2.2.WIDER-SWEEP "
            "when a TVC-capable archetype lands in the catalog). The "
            "POST /api/runs rejects this block with 422 while no live "
            "TvcModel is attached; the UI disables new authoring and "
            "allows persisted legacy drafts to disarm it. Consumer when "
            "a TVC archetype exists: ``actuator_"
            "resolver.build_actuator_fault_config`` → C++ ``TvcStuck"
            "FaultInjector`` (via ``ActuatorFaultManager`` when "
            "``tvc_model != nullptr``) + ``GncFaultInjectionPanel`` "
            "(Actuators group, 4th sub-section) + "
            "``test_actuator_fault_injection.py``."
        ),
        **audience("operator"),
    )

    rcs_stuck_open: Optional[_FaultRcsStuckOpen] = Field(
        None,
        alias="rcsStuckOpen",
        description=(
            "B.6 rcs_stuck_open — a single RCS thruster's valve fails "
            "open from tStartS onward, bleeding gas continuously at "
            "forceN regardless of the controller's command. Tests the "
            "allocator's response to an uncommanded body force + torque "
            "(stuck thruster's position_body × forceN couples into the "
            "attitude loop) + the tank-budget invariant (depleted-tank "
            "check still gates the stuck-open thruster) + Rule #18 "
            "controller robustness to a permanent disturbance. DIFFERENT "
            "target model from B.1-B.4 (which target ActuatorModel or "
            "TvcModel) — B.6 targets ColdGasRcsModel (flight_optional "
            "per ``core_cpp/include/jihad/dynamics/cold_gas_rcs.hpp``). "
            "The operator's intent round-trips through the wire even on "
            "non-RCS hosts; runtime dispatch becomes a no-op when the "
            "host vehicle has no RCS archetype attached (most catalog "
            "rockets today). Consumer: ``actuator_resolver.build_"
            "actuator_fault_config`` → C++ ``RcsStuckOpenFaultInjector`` "
            "(via ``ActuatorFaultManager`` when ``rcs_model != nullptr``) "
            "+ ``GncFaultInjectionPanel`` (Actuators group, 6th sub-"
            "section) + ``test_actuator_fault_injection.py``."
        ),
        **audience("operator"),
    )

    fin_loss: Optional["_FaultFinLoss"] = Field(
        None,
        alias="finLoss",
        description=(
            "B.5 fin_loss — PERMANENT structural physics: at tLossS a "
            "single fin physically detaches from the airframe. The "
            "resulting CN_α + Cm_q + Cn_r reductions + asymmetric CG "
            "shift persist for the rest of the run (NO Monte Carlo "
            "release — unlike the B.1-B.4 transient injectors). "
            "DIFFERENT category from the actuator FAULT injectors: this "
            "is flight_essential permanent physics in "
            "``core_cpp/src/dynamics/fin_loss.cpp`` (CATEGORY required "
            "because the FDIR + autopilot must be aware of the "
            "structural change — they cannot un-detach the fin). "
            "Approximation contract (Rule #34): linear scaling of "
            "CN_α with ``(num_active_fins / 4)`` is a first-order "
            "model — see ``docs/system/APPROXIMATION_REGISTRY.yaml::"
            "fin_loss_aero_simple_multiplier`` (decision_class: "
            "advisory_only until J-FAULT.2.3.WIDER-SWEEP wires CFD "
            "parity). Consumer: ``actuator_resolver.apply_fin_loss_"
            "to_simulator`` → C++ ``Simulator.set_fin_loss_event`` → "
            "``FinLossModel`` (queried by AerodynamicsModel + "
            "MassPropertiesModel per tick) + ``GncFaultInjectionPanel`` "
            "(Actuators group, 7th sub-section with permanent banner) "
            "+ ``test_fin_loss.cpp`` (10 C++ tests). Closed by "
            "J-FAULT.2.3 (2026-06-06)."
        ),
        **audience("operator"),
    )

    rcs_failed_off: Optional[_FaultRcsFailedOff] = Field(
        None,
        alias="rcsFailedOff",
        description=(
            "B.7 rcs_failed_off — a single RCS thruster's valve fails "
            "closed (or solenoid driver blows) from tStartS onward. The "
            "thruster stops responding to ON commands entirely; commanded "
            "fires produce zero thrust + zero propellant flow. Tests loss "
            "of control authority in the direction served by the failed "
            "thruster + Rule #18 controller robustness to permanent "
            "actuator-loss. Companion to B.6 rcs_stuck_open — both share "
            "the ColdGasRcsModel target. State-contradictory case (both "
            "armed on the SAME thruster_idx) is resolved by failed_off "
            "WINNING (matches real hardware: a blown driver is dead even "
            "if the valve is mechanically stuck open). The default UI "
            "seeds pick different ``thrusterIdx`` values to avoid the "
            "contradiction case + so the operator can exercise compound "
            "failure scenarios on distinct thrusters simultaneously. "
            "Consumer: ``actuator_resolver.build_actuator_fault_config`` "
            "→ C++ ``RcsFailedOffFaultInjector`` (via "
            "``ActuatorFaultManager`` when ``rcs_model != nullptr``) + "
            "``GncFaultInjectionPanel`` (Actuators group, 7th sub-"
            "section) + ``test_actuator_fault_injection.py``."
        ),
        **audience("operator"),
    )

    @model_validator(mode="after")
    def _reject_same_fin_servo_conflicts(self) -> "ActuatorFaultInjection":
        """Reject multiple mutually-exclusive servo states on one fin.

        Native dispatch historically made the last jam command win while a
        rate cap remained active, an implementation-order accident rather
        than an operator-visible precedence contract.  Different fins remain
        valid compound-fault experiments.
        """
        owners: dict[int, str] = {}
        for field_name in ("servo_stuck", "servo_runaway", "servo_rate_limited"):
            fault = getattr(self, field_name)
            if fault is None:
                continue
            fin_idx = int(fault.fin_idx)
            previous = owners.get(fin_idx)
            if previous is not None:
                raise ValueError(
                    f"{previous} and {field_name} cannot target fin_idx={fin_idx} "
                    "in the same run; servo state precedence would be ambiguous. "
                    "Choose distinct fins or run separate experiments."
                )
            owners[fin_idx] = field_name
        return self


class SensorsConfig(StrictModel):
    """Per-phase sensor selection + per-sensor noise multipliers.

    J-R7.9.1 — extended with `mode` (ideal/library/custom) plus optional
    per-chip slots. The matrix is (3 phases × 5 sensors); both axes are
    dense (every cell must be present) so downstream models never see
    partial data.

    Mode rules (enforced by ``_validate_mode_consistency``):
      * ``ideal``   — all chip slots MUST be None (even an empty slot object
                      is rejected so one physical configuration has one
                      canonical signed representation).
      * ``library`` — every actively-fused sensor (any phase True) MUST
                      have its chip_ref set; overrides forbidden.
      * ``custom``  — every actively-fused sensor MUST have at least
                      one of {chip_ref, overrides} set.
    """

    # J-R7.9.1 — realism mode. Defaults to 'ideal' for backward compat
    # with legacy payloads that lack the field entirely.
    mode: SensorMode = Field(default="ideal", **audience("operator"))
    per_phase: Dict[str, Dict[str, bool]] = Field(alias="perPhase", **audience("operator"))
    noise_multipliers: Dict[str, float] = Field(alias="noiseMultipliers", **audience("operator"))
    # J-R7.9.1 — per-chip config slots.
    imu: Optional[ImuConfig] = Field(default=None, **audience("operator"))
    baro: Optional[BaroConfig] = Field(default=None, **audience("operator"))
    mag: Optional[MagConfig] = Field(default=None, **audience("operator"))
    gps: Optional[GpsConfig] = Field(default=None, **audience("operator"))
    # J-R7.9.1 — fault injection scenarios (Rule #12). Forward-declared on
    # the wire for TS↔Python parity (Rule #14). As of J-SENSOR-FAULT-INJECTION
    # the backend layer (C++ ImuModel/GpsModel/MagModel fault hooks +
    # ``sensor_resolver.apply_sensor_faults_to_noisy_config``) is WIRED, and as
    # of J-GNC-LIVE-LAB.FAULT (2026-06-06) the operator-facing wizard editor
    # (``web/src/components/gnc/GncFaultInjectionPanel.vue`` mounted in
    # ``GncFlowView.vue``) authors these blocks directly — see
    # ``FAULT_INJECTION_MASTER_PLAN.md::§0.5 UI Consumer Map``. Audience is
    # therefore ``operator`` (Rule #47) — the wizard knob is real, not just
    # a backend hook.
    faults: Optional[SensorFaultInjection] = Field(
        default=None,
        description=(
            "Sensor fault injection scenarios (Rule #12 adversarial). "
            "Consumer: ``sensor_resolver.apply_sensor_faults_to_noisy_config`` "
            "(wires to C++ ``ImuModel`` / ``GpsModel`` / ``MagModel`` fault "
            "hooks) + ``py_glue/tests/test_sensor_fault_injection.py`` + the "
            "Live Lab Fault button (`GncFaultInjectionPanel` in `GncFlowView`). "
            "Holder for gyroStuck/gpsDropout/magAnomaly/imuSaturate sub-fields. "
            "Backend wired in J-SENSOR-FAULT-INJECTION (2026-06-04); operator "
            "editor wired in J-GNC-LIVE-LAB.FAULT (2026-06-06) — see "
            "FAULT_INJECTION_MASTER_PLAN.md §0.5 for the per-phase activation "
            "schedule that expands this editor as later phases land."
        ),
        **audience("operator"),
    )

    @field_validator("per_phase")
    @classmethod
    def _per_phase_dense(cls, v: Dict[str, Dict[str, bool]]) -> Dict[str, Dict[str, bool]]:
        if set(v) != set(ALL_SENSOR_PHASES):
            raise ValueError(
                f"per_phase must have exactly the keys {sorted(ALL_SENSOR_PHASES)}; "
                f"got {sorted(v)}"
            )
        for phase, kinds in v.items():
            if set(kinds) != set(ALL_SENSOR_KINDS):
                raise ValueError(
                    f"per_phase['{phase}'] must list every sensor "
                    f"({sorted(ALL_SENSOR_KINDS)}); got {sorted(kinds)}"
                )
        return v

    @field_validator("noise_multipliers")
    @classmethod
    def _multipliers_positive(cls, v: Dict[str, float]) -> Dict[str, float]:
        if set(v) != set(ALL_SENSOR_KINDS):
            raise ValueError(
                f"noise_multipliers must list every sensor "
                f"({sorted(ALL_SENSOR_KINDS)}); got {sorted(v)}"
            )
        for kind, mult in v.items():
            if not (0.0 < mult <= 10.0):
                raise ValueError(
                    f"noise_multipliers['{kind}'] = {mult} out of (0, 10]"
                )
        return v

    @model_validator(mode="after")
    def _validate_mode_consistency(self) -> "SensorsConfig":
        """J-R7.9.1 — enforce mode ↔ chip-slot coherence (Rule #16)."""
        slots = {
            "imu": self.imu,
            "baro": self.baro,
            "mag": self.mag,
            "gps": self.gps,
        }
        # Which sensors are active in at least one phase.
        active = {
            kind: any(self.per_phase[phase].get(kind, False) for phase in ALL_SENSOR_PHASES)
            for kind in ALL_SENSOR_KINDS
        }

        if self.mode == "ideal":
            for name, slot in slots.items():
                if slot is not None:
                    raise ValueError(
                        f"mode='ideal' requires {name}=null; "
                        f"got {slot}"
                    )
            return self

        if self.mode == "library":
            for kind, slot in slots.items():
                if not active.get(kind, False):
                    continue
                if slot is None or not slot.chip_ref:
                    raise ValueError(
                        f"mode='library' active sensor '{kind}' requires chip_ref"
                    )
                if slot.overrides is not None:
                    raise ValueError(
                        f"mode='library' forbids overrides on '{kind}' "
                        "(use 'custom' to mix chip baseline + overrides)"
                    )
            return self

        # mode == 'custom'
        for kind, slot in slots.items():
            if not active.get(kind, False):
                continue
            if slot is None or (not slot.chip_ref and not slot.overrides):
                raise ValueError(
                    f"mode='custom' active sensor '{kind}' requires chip_ref or overrides"
                )
        return self

    @model_validator(mode="after")
    def _validate_faults_envelope(self) -> "SensorsConfig":
        """Rule #13 + #16 + #32 — positive envelope check on fault scenarios.

        Replaces the pre-J-SENSOR-FAULT-INJECTION ``_reject_unwired_faults``
        gate (which rejected ANY populated fault block because the
        sim-side hook did not exist). Now that the backend layer is
        wired (``sensor_resolver.apply_sensor_faults_to_noisy_config`` →
        C++ ``ImuModel`` / ``GpsModel`` / ``MagModel``), populated blocks
        run real adversarial physics. The validator's only remaining job
        is to enforce a positive envelope on operator-supplied values
        BEFORE they reach the C++ layer (Rule #32 physical envelope —
        prevent obvious nonsense like 720° heading anomalies that wrap
        around uselessly).

        Sub-fault envelopes already enforced by the per-sub-fault
        validators:
          * ``_FaultGyroStuck.axis``  — Literal["x","y","z"] (axis_map enforced)
          * ``_FaultGpsDropout``       — ``t_end_s > t_start_s`` via ``_window_valid``
          * ``_FaultImuSaturate``      — ``t_end_s > t_start_s`` via ``_window_valid``
          * all four                   — ``t_start_s >= 0`` via ``Field(ge=0)``

        Additional envelope checks added here:
          * ``mag_anomaly.magnitude_deg`` — bounded to |x| <= 180° because
            a heading anomaly larger than 180° wraps around to the same
            heading as (360 - magnitude), so any larger value is either
            an authoring mistake or operator confusion. Rule #32: a
            physical envelope keeps the operator inside the part of the
            input space that has unambiguous physical meaning.

        ``None`` and an all-empty block stay valid (no-op pass-through ⇒
        bit-exact Rule #20 for the default wizard payload). Empty
        ``faults: {}`` is also a no-op.
        """
        f = self.faults
        if f is None:
            return self

        # One recursive boundary guard covers every present and future sensor
        # fault.  Field bounds reject most NaN/Inf values, but an unbounded
        # scalar (historically ``mag_anomaly.magnitude_deg`` and several
        # start-times) can otherwise let NaN/Inf through because ordered
        # comparisons with NaN are false.  Such a value makes the C++
        # activation predicate silently inert, violating Rule #13.
        def require_finite(value: object, path: str) -> None:
            if isinstance(value, dict):
                for key, child in value.items():
                    require_finite(child, f"{path}.{key}")
                return
            if isinstance(value, (list, tuple)):
                for index, child in enumerate(value):
                    require_finite(child, f"{path}[{index}]")
                return
            if (
                isinstance(value, (int, float))
                and not isinstance(value, bool)
                and not math.isfinite(float(value))
            ):
                raise ValueError(f"{path} must be finite; got {value!r}")

        require_finite(f.model_dump(mode="python"), "faults")

        # A fault aimed at a sensor disabled in every phase is guaranteed to
        # be a no-op.  Reject the contradiction at authoring time instead of
        # accepting a scenario that can never influence the estimator.
        active = {
            kind: any(self.per_phase[phase][kind] for phase in ALL_SENSOR_PHASES)
            for kind in ALL_SENSOR_KINDS
        }
        fault_targets = {
            "gyro_stuck": "imu",
            "imu_saturate": "imu",
            "imu_bias_walk": "imu",
            "gps_dropout": "gps",
            "gps_position_jump": "gps",
            "mag_anomaly": "mag",
            "baro_drift": "baro",
        }
        for fault_name, sensor_kind in fault_targets.items():
            if getattr(f, fault_name) is not None and not active[sensor_kind]:
                raise ValueError(
                    f"faults.{fault_name} targets '{sensor_kind}', but that "
                    "sensor is disabled in every phase"
                )

        if f.mag_anomaly is not None:
            mag_deg = float(f.mag_anomaly.magnitude_deg)
            if abs(mag_deg) > 180.0:
                raise ValueError(
                    f"mag_anomaly.magnitude_deg = {mag_deg} out of envelope "
                    "(|magnitude_deg| <= 180; a larger heading bias wraps "
                    "around to 360-magnitude with the same physical effect)."
                )
        return self


# ---------------------------------------------------------------------------
# Page 3.2 — Navigation
# ---------------------------------------------------------------------------


# Estimator-chain composer (J-R3.5.5) — which estimators are valid as
# children of a `chain` backend.
#
# J-D6.RULE86.1 (2026-06-05) — `factor-graph` + `mht` were REMOVED from
# the child set after the user's D6 deep inspection surfaced a semantic
# contradiction: both ids are catalogued in `NAV_NON_RUNNABLE_REASON`
# (gnc_factories.py) as NOT runnable as a real-time nav backend —
# `factor-graph` is an offline post-flight batch smoother that needs the
# full trajectory before it can solve (no `predict(imu, dt)` per tick),
# `mht` is a target-state tracker that feeds guidance, not a vehicle-
# state estimator. The chain composer arbitrates between REAL-TIME
# vehicle-state estimators tick-by-tick; admitting either id was a
# Pydantic-acceptance vs runtime-feasibility mismatch the chain wrapper
# would crash on the moment it landed (calling `factor_graph.predict()`
# 100 Hz against a class that exposes only `solve(full_trajectory)`).
#
# The 4 valid children below share 3 contract requirements (Rule #86):
#   (1) real-time — produces a state estimate every tick (1-100 Hz)
#   (2) vehicle-state — estimates the missile's pos / vel / att, NOT the
#       target (mht's job) nor a smoothed post-flight reconstruction
#       (factor-graph's job)
#   (3) standalone — accepts sensor inputs and returns a state, without
#       depending on another estimator's output (factor-graph needs the
#       full sensor history; mht needs an external nav fix).
#
# The chain itself cannot be a child of another chain (no recursion).
# Open-loop oracles ('truth'/'noisy') are excluded — composing them adds
# no value (they ARE the truth, no fusion benefit) and the runtime
# arbiter expects real estimators with finite covariance.
#
# Rule #86 (Composer Child-Set Semantic Closure) invariant: every entry
# below MUST also be in `gnc_factories.RUNNABLE_NAVIGATION_BACKENDS` —
# the gate `tools/check_composer_child_set_closure.py` enforces this so
# a future maintainer cannot re-add a non-runnable id without an explicit
# `COMPOSER_CHILD_SETS.yaml` exemption + rationale.
CHAIN_CHILD_BACKENDS: frozenset[str] = frozenset({
    "ekf15",
    "ekf22",
    "ukf15",
    "ckf15",
})

CHAIN_POLICIES: tuple[str, ...] = (
    "phase_priority",
    "wcet_only",
)


class NavigationChainStage(StrictModel):
    """One node inside an EstimatorChain composer (J-R3.5.5).

    Each stage names a child estimator and (optionally) the flight phase
    where it should be the active estimator. ``phase=None`` means "any
    phase" — the WCET-only policy uses this when phase tagging is absent.
    """

    # J-R3.5.x-chain-runner — chain backend is now RUNNABLE. The
    # composer payload reaches the C++ EstimatorChainNavigation runner
    # via gnc_factories.build_navigation_backend → _chain().
    backend: NavigationBackend = Field(..., **audience("operator"))
    phase: Optional[SensorPhase] = Field(default=None, **audience("operator"))
    enabled: bool = Field(default=True, **audience("operator"))

    @model_validator(mode="after")
    def _backend_is_chain_child(self) -> "NavigationChainStage":
        if self.backend not in CHAIN_CHILD_BACKENDS:
            raise ValueError(
                f"backend '{self.backend}' is not allowed as a chain child; "
                f"valid children: {sorted(CHAIN_CHILD_BACKENDS)}"
            )
        return self


class NavigationChainConfig(StrictModel):
    """Composer payload for the `chain` navigation backend.

    Persisted in ``GncConfig.navigation.chain`` and consumed by
    ``gnc_factories.build_navigation_backend`` → ``_chain()`` which
    builds a C++ ``EstimatorChainNavigation`` runner (J-R3.5.x-chain-runner).
    """

    # J-R3.5.x-chain-runner — chain is now runnable: `stages` reaches a real
    # execution consumer (gnc_factories._chain → C++ EstimatorChainNavigation
    # via the ChainStageConfig list). `stages` is therefore genuinely operator.
    stages: List[NavigationChainStage] = Field(default_factory=list, **audience("operator"))
    # F-SEM-1 (this session) — `policy` + `wcet_budget_us` are `design_time`, NOT
    # `operator` (Rule #83 semantic-vs-structural reach). The C++
    # `EstimatorChainNavigation` ctor is (long_range_mode, stages, seed) — it has
    # NO policy / wcet_budget parameter, and `gnc_factories._chain()` reads ONLY
    # `stages` (+ seed). The chain selects the active child by `select_stage(
    # flight_phase)` (phase_priority is the only implemented policy; there is no
    # wcet_only path), so toggling `policy` or editing `wcet_budget_us` produces a
    # bit-identical run — they have no runtime execution consumer. Tagging them
    # `operator` was a false promise (the wizard knob looked live but moved
    # nothing). They remain persisted (design intent / future-runner budget) but
    # are honestly classified as design-time so Rule #83 does not require a Rule
    # #99 differential test for a knob that cannot bite.
    policy: Literal["phase_priority", "wcet_only"] = Field(
        default="phase_priority", **audience("design_time")
    )
    wcet_budget_us: float = Field(
        default=2000.0,
        ge=100.0,
        le=100_000.0,
        alias="wcetBudgetUs",
        **audience("design_time"),
    )

    @model_validator(mode="after")
    def _stages_non_empty_and_unique(self) -> "NavigationChainConfig":
        if len(self.stages) == 0:
            raise ValueError("chain.stages must contain at least one estimator")
        if len(self.stages) > 8:
            raise ValueError(
                f"chain.stages capped at 8 entries; got {len(self.stages)}"
            )
        seen: set[str] = set()
        for stage in self.stages:
            if stage.backend in seen:
                raise ValueError(
                    f"chain.stages backend '{stage.backend}' appears more "
                    "than once; each child estimator may appear at most once"
                )
            seen.add(stage.backend)
        if not any(s.enabled for s in self.stages):
            raise ValueError("chain.stages must have at least one enabled stage")
        return self


class NavigationConfig(StrictModel):
    """State-estimation backend + Q/R diagonals.

    The Q size is enforced against ``EKF_STATE_SIZE[backend]`` so that
    UI defaults can never silently desync from the engine's state vector
    layout (the legacy bug where the UI sent 15-elem Q to a 22-state EKF).

    Audience taxonomy (Rule #47 + Rule #83 — semantic-vs-structural reach):

    * ``backend`` — ``operator``: the wizard picker on Page 3.2 selects the
      estimator family; ``useSimStore.startMockRun`` forwards it as
      ``RunRequest.navigation_backend`` → ``gnc_factories.build_navigation_backend``
      → C++ ``EKF15Navigation`` / ``UKF15Navigation`` / ... . Real execution
      consumer.
    * ``q`` / ``r`` — ``design_time``: the EKF COVARIANCE diagonal is the
      persist/validate representation. It is NOT the run-wire EKF tuning —
      the closed loop consumes process-noise SPECTRAL DENSITIES via
      ``RunRequest.navigation_params.ekf_q_diag`` (a 4/7-entry array, an
      incompatible representation with no faithful covariance→density
      conversion). ``useSimStore.startMockRun`` explicitly does NOT forward
      these fields (see the comment block in ``useSimStore.ts`` and the
      regression guard in ``test_run_endpoint_nav_qr_contract.py``). They
      survive only as a documentation seed on the signed GNC YAML — design
      reference, no flight effect. Founding instance for Rule #83.
    * ``chain`` — ``operator``: the chain composer specifies a multi-stage
      estimator topology. The C++ ``EstimatorChainNavigation`` runner
      (J-R3.5.x-chain-runner) now consumes this payload via
      ``gnc_factories.build_navigation_backend`` → ``_chain()``.
    """

    backend: NavigationBackend = Field(..., **audience("operator"))
    # J-D2.RULE83.1 (Rule #83 founding) — see class docstring. The 15-element
    # EKF covariance diagonal is preserved as a design reference on the signed
    # GNC YAML. It does NOT flow into the run pipeline: the EKF/UKF/CKF
    # families consume process-noise SPECTRAL DENSITIES through
    # `NavigationParams.ekf_q_diag` (4/7 entries, strictly positive) — an
    # incompatible representation. Tagging this as `operator` (the legacy)
    # was a semantic lie: every Page 3.2 tweak the operator made on this
    # field had ZERO effect on the trajectory. Rule #83 reclassifies it as
    # `design_time` so the audit registry + future UI relabel match the
    # actual consumer graph.
    q: List[float] = Field(default_factory=list, **audience("design_time"))
    r: List[float] = Field(default_factory=list, **audience("design_time"))
    ekf_q_diag: Optional[List[float]] = Field(
        default=None, alias="ekfQDiag", **audience("expert")
    )
    ekf_r_diag: Optional[List[float]] = Field(
        default=None, alias="ekfRDiag", **audience("expert")
    )
    ukf15_alpha: Optional[float] = Field(
        default=None, alias="ukfAlpha", gt=0.0, le=1.0, **audience("operator")
    )
    ukf15_beta: Optional[float] = Field(
        default=None, alias="ukfBeta", ge=0.0, le=10.0, **audience("operator")
    )
    ukf15_kappa: Optional[float] = Field(
        default=None, alias="ukfKappa", ge=-20.0, le=10.0, **audience("operator")
    )
    ekf15_cov_floor_att_rad: Optional[float] = Field(
        default=None, alias="ekf15CovFloorAttRad", gt=0.0, le=0.5,
        **audience("operator")
    )
    ekf15_cov_floor_gyro_bias_rad_s: Optional[float] = Field(
        default=None, alias="ekf15CovFloorGyroBiasRadS", gt=0.0, le=1.0,
        **audience("operator")
    )
    ekf15_cov_floor_accel_bias_m_s2: Optional[float] = Field(
        default=None, alias="ekf15CovFloorAccelBiasMS2", gt=0.0, le=5.0,
        **audience("operator")
    )
    ekf15_velocity_attitude_aoa_tol_rad: Optional[float] = Field(
        default=None, alias="ekf15VelocityAttitudeAoaTolRad", ge=0.0, le=0.26,
        **audience("operator")
    )
    ekf15_velocity_attitude_min_speed_m_s: Optional[float] = Field(
        default=None, alias="ekf15VelocityAttitudeMinSpeedMS", ge=5.0, le=100.0,
        **audience("operator")
    )
    ekf15_gravity_leveling_accel_tol_m_s2: Optional[float] = Field(
        default=None, alias="ekf15GravityLevelingAccelTolMS2", ge=0.0, le=5.0,
        **audience("operator")
    )
    ekf15_gravity_leveling_sigma_m_s2: Optional[float] = Field(
        default=None, alias="ekf15GravityLevelingSigmaMS2", gt=0.0, le=5.0,
        **audience("operator")
    )
    ekf15_reacquire_att_sigma_rad: Optional[float] = Field(
        default=None, alias="ekf15ReacquireAttSigmaRad", ge=0.0, le=1.5,
        **audience("operator")
    )
    ekf15_reacquire_gyro_bias_sigma_rad_s: Optional[float] = Field(
        default=None, alias="ekf15ReacquireGyroBiasSigmaRadS", ge=0.0, le=0.5,
        **audience("operator")
    )
    ekf15_reacquire_rejection_accum_threshold: Optional[float] = Field(
        default=None, alias="ekf15ReacquireRejectionAccumThreshold",
        ge=1.0, le=100.0, **audience("operator")
    )
    ekf15_reacquire_rejection_decay: Optional[float] = Field(
        default=None, alias="ekf15ReacquireRejectionDecay", ge=0.5, le=0.999,
        **audience("operator")
    )
    # J-R3.5.x-chain-runner — chain is now runnable via the C++
    # EstimatorChainNavigation wrapper. The composer payload flows
    # through to the run pipeline.
    chain: Optional[NavigationChainConfig] = Field(default=None, **audience("operator"))

    @field_validator("q", "r")
    @classmethod
    def _diagonals_non_negative(cls, v: List[float]) -> List[float]:
        if any(
            (
                not isinstance(x, (int, float))
                or isinstance(x, bool)
                or not math.isfinite(float(x))
                or x < 0.0
            )
            for x in v
        ):
            raise ValueError("Q/R diagonals must be finite non-negative floats")
        return [float(x) for x in v]

    @model_validator(mode="after")
    def _check_dims_for_backend(self) -> "NavigationConfig":
        if self.backend in EKF_STATE_SIZE:
            need_q = EKF_STATE_SIZE[self.backend]
            need_r = EKF_MEASUREMENT_SIZE[self.backend]
            if len(self.q) != need_q:
                raise ValueError(
                    f"backend '{self.backend}' requires {need_q}-element Q; "
                    f"got {len(self.q)}"
                )
            if len(self.r) != need_r:
                raise ValueError(
                    f"backend '{self.backend}' requires {need_r}-element R; "
                    f"got {len(self.r)}"
                )
        # truth / noisy backends ignore Q/R; we still allow them but don't
        # enforce dimensions.
        return self

    @model_validator(mode="after")
    def _chain_present_iff_backend_chain(self) -> "NavigationConfig":
        if self.backend == "chain" and self.chain is None:
            raise ValueError(
                "navigation.chain must be present when backend == 'chain' "
                "(see SR-NAV-CHAIN-001 / J-R3.5.5)"
            )
        if self.backend != "chain" and self.chain is not None:
            raise ValueError(
                f"navigation.chain may only be set when backend == 'chain'; "
                f"backend is '{self.backend}'"
            )
        return self


# ---------------------------------------------------------------------------
# Page 3.3 — Guidance
# ---------------------------------------------------------------------------

# F-BE-1 (this session) — guidance-program guard taxonomy. MIRRORS the run-wire
# ``schemas._GUIDANCE_GUARD_LITERAL`` + ``_GUIDANCE_GUARDS_NEEDING_VALUE`` (Rule
# #14) + the frontend ``GuidanceGuard`` (web/src/types/gnc.ts) EXACTLY, so a
# program the wizard persists here can never be one the run-wire 422s. The
# persist-wire is a separate model from the run-wire (server-internal,
# IGNORED_PYTHON_CLASSES in check_ts_python_schema_parity.py), so the guard set
# is mirrored locally rather than imported (no run-wire ← persist-wire cycle).
_GUIDANCE_PROGRAM_GUARD = Literal[
    "immediate", "time_since_start", "time_since_ignition",
    "altitude_above", "altitude_below", "velocity_above", "velocity_below",
    "burnout", "flight_phase_reached", "range_to_go_below", "manual",
]
_GUIDANCE_PROGRAM_GUARDS_NEEDING_VALUE: frozenset = frozenset({
    "time_since_start", "time_since_ignition",
    "altitude_above", "altitude_below", "velocity_above", "velocity_below",
    "flight_phase_reached", "range_to_go_below",
})
_GUIDANCE_PROGRAM_TERMINAL_GUARDS: frozenset = frozenset({"immediate", "manual"})
# Mirrors schemas._MAX_GUIDANCE_SEGMENTS + web MAX_GUIDANCE_SEGMENTS (both 16).
_MAX_GUIDANCE_PROGRAM_SEGMENTS: int = 16

_GUIDANCE_PROGRAM_FLIGHT_PHASE_EMERGENCY: frozenset[int] = frozenset({
    int(_FlightPhase.SafeMode),
})
_GUIDANCE_PROGRAM_FLIGHT_PHASES_ALLOWED: frozenset[int] = frozenset(
    int(phase) for phase in _FlightPhase
    if int(phase) not in _GUIDANCE_PROGRAM_FLIGHT_PHASE_EMERGENCY
)


def _validate_guidance_program_flight_phase(value: Optional[float]) -> None:
    """Mirror the run-wire official FlightPhase guard contract (Rule #84)."""
    if (value is None or not math.isfinite(float(value))
            or float(value) != int(float(value))):
        raise ValueError(
            "guidance program guard 'flight_phase_reached' requires an "
            f"official integer flight-phase id; got {value!r}.")
    phase = int(float(value))
    if phase in _GUIDANCE_PROGRAM_FLIGHT_PHASE_EMERGENCY:
        raise ValueError(
            f"guidance program phase {_FlightPhase(phase).name} ({phase}) is "
            "owned by FDIR and cannot be a transition guard.")
    if phase not in _GUIDANCE_PROGRAM_FLIGHT_PHASES_ALLOWED:
        raise ValueError(
            f"guidance program guard has unknown flight phase {value!r}.")


class GuidanceProgramSegment(StrictModel):
    """One segment of the operator-authored guidance state machine.

    The persist-wire mirror of the run-wire ``schemas.GuidancePhaseSpec`` +
    the frontend ``GuidancePhase`` (Rule #14): the flight runs ``law_id`` until
    ``guard`` fires on the telemetry, then the sequencer advances to the next
    segment. ``guard_value`` is the threshold (s / m / m·s⁻¹ / phase-id),
    omitted for the no-threshold guards (immediate / manual / burnout).
    """

    law_id: GuidanceBackend = Field(alias="lawId", **audience("operator"))
    guard: _GUIDANCE_PROGRAM_GUARD = Field(default="immediate", **audience("operator"))
    guard_value: Optional[float] = Field(
        default=None, alias="guardValue", **audience("operator"))
    reference_epoch: Literal[
        "law_default", "mission_start", "launch", "segment_entry"
    ] = Field(
        default="law_default", alias="referenceEpoch", **audience("operator"))
    preactivation_policy: Literal[
        "law_default", "none", "initialize_only", "full_state_evolution"
    ] = Field(
        default="law_default", alias="preactivationPolicy", **audience("operator"))
    reset_policy: Literal[
        "law_default", "mission_start", "segment_entry"
    ] = Field(
        default="law_default", alias="resetPolicy", **audience("operator"))
    guard_dwell_s: float = Field(
        default=0.0, alias="guardDwellS", ge=0.0, le=60.0,
        **audience("operator"))
    handoff_type: Literal["immediate", "crossfade"] = Field(
        default="immediate", alias="handoffType", **audience("operator"))
    handoff_duration_s: float = Field(
        default=0.0, alias="handoffDurationS", ge=0.0, le=30.0,
        **audience("operator"))
    handoff_slew_rate_mps3: float = Field(
        default=0.0, alias="handoffSlewRateMps3", ge=0.0, le=10000.0,
        **audience("operator"))
    force_phase_override: bool = Field(
        default=False, alias="forcePhaseOverride", **audience("operator"))

    @model_validator(mode="after")
    def _value_required_for_threshold_guards(self) -> "GuidanceProgramSegment":
        if self.guard in _GUIDANCE_PROGRAM_GUARDS_NEEDING_VALUE and self.guard_value is None:
            raise ValueError(
                f"guidance program guard '{self.guard}' requires a guard_value "
                f"(the threshold to advance on).")
        from .guidance_reference_contracts import validate_guard_threshold_contract

        validate_guard_threshold_contract(
            self.guard, self.guard_value, location="guidance program"
        )
        if self.guard == "flight_phase_reached":
            _validate_guidance_program_flight_phase(self.guard_value)
        if self.handoff_type == "crossfade" and self.handoff_duration_s <= 0.0:
            raise ValueError(
                "guidance program crossfade requires handoff_duration_s > 0.")
        if self.handoff_type == "immediate" and self.handoff_duration_s != 0.0:
            raise ValueError(
                "guidance program immediate handoff requires "
                "handoff_duration_s = 0.")
        from .guidance_reference_contracts import (
            validate_segment_lifecycle_contract,
        )

        validate_segment_lifecycle_contract(self)
        return self


_MAX_PITCH_SCHEDULE_POINTS = 256


class GuidancePitchSchedulePoint(StrictModel):
    """One persisted UI pitch-program knot (time since boost, pitch/bearing)."""

    time_s: float = Field(
        alias="timeS", allow_inf_nan=False, **audience("operator")
    )
    pitch_deg: float = Field(
        alias="pitchDeg", ge=-90.0, le=90.0, allow_inf_nan=False,
        **audience("operator")
    )
    bearing_deg: Optional[float] = Field(
        default=None, alias="bearingDeg", allow_inf_nan=False,
        **audience("operator")
    )

    @model_serializer(mode="plain")
    def _serialize(self) -> Dict[str, float]:
        out = {"timeS": self.time_s, "pitchDeg": self.pitch_deg}
        if self.bearing_deg is not None:
            out["bearingDeg"] = self.bearing_deg
        return out


class GuidanceConfig(StrictModel):
    """Operator-authored guidance state machine + PN/APN gain.

    F-BE-1 (this session) — the Stage 3.3 "GNC Live Lab" UI authors guidance as
    an ordered ``program`` of {law, guard} segments (``GuidanceSpec.program``,
    web/src/types/gnc.ts), exactly like the run-wire ``RunRequest.guidance_program``.
    The legacy 3-bucket ``per_phase`` schedule is a deprecated tombstone — the UI
    no longer exposes the per-phase pickers and ``defaultGuidanceSpec()`` seeds a
    ``program`` only. Pre-fix this persist-wire model ONLY accepted ``per_phase``
    (required, dense) and FORBADE ``program`` (extra="forbid"), so EVERY fresh
    GNC draft 422'd on ``POST /api/gnc-config/validate`` → ``valid=False`` →
    ``isReady`` jammed false → the Stage 3.7 release gate stuck + compile-to-sim
    422 on Sign, and the signed ``gnc.yaml`` could not represent the authored
    guidance at all (Rule #1 backend-first + Rule #14 persist-wire parity + Rule
    #16 reach). Now ``program`` is the active path; ``per_phase`` stays OPTIONAL
    for migrated legacy drafts / scenarios. The cross-validator requires EXACTLY
    ONE of the two and validates whichever is present.
    """

    # Active authoring path (mirrors run-wire guidance_program, Rule #14).
    program: Optional[List[GuidanceProgramSegment]] = Field(
        default=None, **audience("operator"))
    # DEPRECATED legacy 3-bucket schedule — kept OPTIONAL only so migrated
    # drafts + saved scenarios that still carry it round-trip (the frontend
    # `composers/guidanceProgram.migrateGuidancePerPhaseToProgram` converts it
    # to `program` on load; nothing authors it new).
    per_phase: Optional[Dict[str, GuidanceBackend]] = Field(
        default=None, alias="perPhase", **audience("operator"))
    # Floor STRICT N′ > 2: PN guidance loop convergence requires `N > 2`
    # (Zarchan, "Tactical and Strategic Missile Guidance", Ch.6 — the
    # closed-loop characteristic polynomial gains a positive real root at
    # N = 2 exactly and the miss diverges). J-D5.PN-GAIN.1 (2026-06-05)
    # tightened this from `ge=2.0` to `gt=2.0` to match the inequality
    # in the comment — pre-fix the wizard accepted N = 2.0 exactly,
    # producing an oscillatory homing loop that never converged to the
    # target. Matches the run-wire `GuidanceParams.pn_gain` (also gt=2.0)
    # so a wizard value can never be one the run silently rejects.
    # Zarchan Ch.6 also: ramp targets need N > 3, parabolic N = 5.
    pn_gain: float = Field(default=4.0, alias="pnGain", gt=2.0, le=10.0, **audience("operator"))
    # J-R7.GUID-FORM (Rule #14 parity) — the Stage 3.3 advanced tuning knobs.
    # Bounds MIRROR schemas.GuidanceParams (the run-wire model) so a value the
    # wizard persists here can never be one the run-wire 422s. All optional: an
    # untouched knob is absent ⇒ the run pipeline applies the C++/server default
    # (accel_cmd_max=100, optimal_pn_n_prime=3, los cutoff resolver → 5.0 Hz).
    accel_cmd_max: Optional[float] = Field(
        default=None, alias="accelCmdMax", gt=0.0, le=500.0, **audience("operator"))
    optimal_pn_n_prime: Optional[float] = Field(
        default=None, alias="optimalPnNPrime", ge=2.0, le=10.0, **audience("operator"))
    los_rate_filter_cutoff_hz: Optional[float] = Field(
        default=None, alias="losRateFilterCutoffHz", ge=0.0, le=500.0, **audience("operator"))
    # J-R7.GUID-PERSIST-PARITY (Rule #14 / category-1 persist-wire drift) — the
    # boost pitch-program (J-R7.RULE41.2) + Bang-Bang RCS (J-R7.36.8) knobs were
    # added to the RUN-wire (schemas.GuidanceParams) + the Stage 3.3 UI but never
    # to this PERSIST-wire model. The wizard POSTs the whole draft to
    # /api/gnc-config/validate on every edit, so authoring any of these (e.g.
    # clicking the boost ascent-mode buttons — boost defaults to pitch-program)
    # tripped extra="forbid" → the guidance section was dropped from the partial
    # config → valid=False → isReady jammed false → Stage 3.7 release gate stuck +
    # compile-to-sim 422. Bounds MIRROR schemas.GuidanceParams exactly so a value
    # the wizard persists here can never be one the run-wire 422s (Rule #14 + #32).
    pitch_program_mode: Optional[
        Literal["gravity-turn", "programmed", "tabulated"]
    ] = Field(
        default=None, alias="pitchProgramMode", **audience("operator"))
    pitch_program_burnout_pitch_deg: Optional[float] = Field(
        default=None, alias="pitchProgramBurnoutPitchDeg", ge=-90.0, le=90.0, **audience("operator"))
    pitch_program_schedule_s: Optional[List[float]] = Field(
        default=None, alias="pitchProgramScheduleS", **audience("operator"))
    pitch_program_schedule_deg: Optional[List[float]] = Field(
        default=None, alias="pitchProgramScheduleDeg", **audience("operator"))
    pitch_program_bearing_schedule_deg: Optional[List[float]] = Field(
        default=None, alias="pitchProgramBearingScheduleDeg",
        **audience("operator"))
    # Native Stage-3 authoring shape. The run/lock compiler projects these
    # typed rows into the parallel fixed-capacity arrays above; accepting only
    # those internal arrays made the real UI's `pitchSchedule` fail validation.
    pitch_schedule: Optional[List[GuidancePitchSchedulePoint]] = Field(
        default=None, alias="pitchSchedule", **audience("operator"))
    bang_bang_lambda: Optional[float] = Field(
        default=None, alias="bangBangLambda", gt=0.0, le=10.0, **audience("operator"))
    bang_bang_u_max_mps2: Optional[float] = Field(
        default=None, alias="bangBangUMaxMps2", gt=0.0, le=200.0, **audience("operator"))
    bang_bang_epsilon: Optional[float] = Field(
        default=None, alias="bangBangEpsilon", gt=0.0, le=10.0, **audience("operator"))
    # J-R7.GUID-PARAMS-PERSIST (Rule #14 / category-1 persist-wire drift) — the
    # 5 backends surfaced in J-R7.GUIDANCE-PARAMS (clos / igc / impact-angle /
    # sliding-mode-guidance / pure-pursuit[+lead-collision]) added their tunables
    # to the RUN-wire (schemas.GuidanceParams) + the Stage 3.3 UI but NOT to this
    # PERSIST-wire model — reintroducing the exact F10 drift J-R7.GUID-PERSIST-
    # PARITY closed (the anti-drift gate test_guidance_persist_wire_covers_every_
    # run_wire_knob caught it red). The wizard POSTs the whole draft to
    # /api/gnc-config/validate on every edit, so authoring any of these (e.g.
    # dragging the CLOS Kp slider) tripped extra="forbid" → guidance dropped →
    # valid=False → isReady jammed → Stage 3.7 release gate stuck + compile-to-sim
    # 422. Bounds MIRROR schemas.GuidanceParams exactly (Rule #14 + #32).
    clos_kp: Optional[float] = Field(
        default=None, alias="closKp", gt=0.0, le=100.0, **audience("operator"))
    clos_kd: Optional[float] = Field(
        default=None, alias="closKd", ge=0.0, le=100.0, **audience("operator"))
    igc_n: Optional[float] = Field(
        default=None, alias="igcN", ge=2.0, le=10.0, **audience("operator"))
    igc_angular_accel_max_rad_s2: Optional[float] = Field(
        default=None, alias="igcAngularAccelMaxRadS2", gt=0.0, le=100.0, **audience("operator"))
    impact_angle_n1: Optional[float] = Field(
        default=None, alias="impactAngleN1", ge=2.0, le=10.0, **audience("operator"))
    impact_angle_n2: Optional[float] = Field(
        default=None, alias="impactAngleN2", ge=2.0, le=10.0, **audience("operator"))
    impact_angle_gamma_deg: Optional[float] = Field(
        default=None, alias="impactAngleGammaDeg", ge=-90.0, le=90.0, **audience("operator"))
    smc_k: Optional[float] = Field(
        default=None, alias="smcK", gt=0.0, le=500.0, **audience("operator"))
    smc_phi: Optional[float] = Field(
        default=None, alias="smcPhi", gt=0.0, le=10.0, **audience("operator"))
    pure_pursuit_k: Optional[float] = Field(
        default=None, alias="purePursuitK", gt=0.0, le=20.0, **audience("operator"))

    # J-R7.GUIDANCE-PERSIST-MIRROR (2026-06-03) — closes the remaining 3-field
    # F10 drift surfaced by `test_guidance_persist_wire_covers_every_run_wire_knob`.
    # The glide/cruise law tunables (lift_drag_ratio + cruise_altitude_m +
    # sea_skim_altitude_m) reached schemas.GuidanceParams + Page 3.3 UI +
    # useSimStore but NOT this persist-wire — the same drift J-R7.GUID-PARAMS-
    # PERSIST closed for the 5 guidance-backend knobs (clos/igc/impact-angle/
    # smc/pure-pursuit). Bounds MIRROR schemas.GuidanceParams exactly
    # (Rule #14 + #32). Authoring any of these on Page 3.3 used to 422 the
    # validate/sign path → guidance section dropped → isReady jammed.
    lift_drag_ratio: Optional[float] = Field(
        default=None, alias="liftDragRatio", ge=0.5, le=20.0, **audience("operator"))
    cruise_altitude_m: Optional[float] = Field(
        default=None, alias="cruiseAltitudeM", ge=0.0, le=30000.0, **audience("operator"))
    sea_skim_altitude_m: Optional[float] = Field(
        default=None, alias="seaSkimAltitudeM", ge=0.0, le=5000.0, **audience("operator"))
    # F-BE-1 family (this session) — the 3 cruise/glide accel-path gains
    # (k_alt / k_vz / k_gamma) reached schemas.GuidanceParams + Page 3.3 UI
    # (web GuidanceSpec.kAltAccelMps2PerM / kVzAccelMps2PerMps / kGammaAccel) but
    # NOT this persist-wire — the SAME F10 drift the lift_drag/cruise_altitude/
    # sea_skim block above closed (the anti-drift gate
    # test_guidance_persist_wire_covers_every_run_wire_knob was red on them).
    # Authoring any on Page 3.3 used to 422 the validate/sign path → guidance
    # section dropped → isReady jammed → Stage 3.7 release gate stuck. Bounds
    # MIRROR schemas.GuidanceParams exactly (Rule #14 + #32).
    k_alt_accel_mps2_per_m: Optional[float] = Field(
        default=None, alias="kAltAccelMps2PerM", ge=0.0, le=10.0, **audience("operator"))
    k_vz_accel_mps2_per_mps: Optional[float] = Field(
        default=None, alias="kVzAccelMps2PerMps", ge=0.0, le=10.0, **audience("operator"))
    k_gamma_accel: Optional[float] = Field(
        default=None, alias="kGammaAccel", ge=0.0, le=20.0, **audience("operator"))
    # Guidance-law contract — attitude-path twins must persist with
    # the same names and physical envelopes as schemas.GuidanceParams. These
    # values change the law's effective command, so omitting them here would
    # make the persisted GNC configuration differ from the simulated run.
    cruise_alpha_trim_deg: Optional[float] = Field(
        default=None, alias="cruiseAlphaTrimDeg", ge=-10.0, le=15.0,
        **audience("operator"))
    cruise_k_alt: Optional[float] = Field(
        default=None, alias="cruiseKAlt", ge=0.0, le=0.05,
        **audience("operator"))
    cruise_k_vz: Optional[float] = Field(
        default=None, alias="cruiseKVz", ge=0.0, le=0.5,
        **audience("operator"))
    cruise_k_i: Optional[float] = Field(
        default=None, alias="cruiseKI", ge=0.0, le=0.01,
        **audience("operator"))
    glide_alpha_trim_deg: Optional[float] = Field(
        default=None, alias="glideAlphaTrimDeg", ge=-10.0, le=20.0,
        **audience("operator"))
    glide_k_gamma: Optional[float] = Field(
        default=None, alias="glideKGamma", ge=0.0, le=5.0,
        **audience("operator"))

    # J-CTRL-ALT-HOLD-MIGRATION (2026-07-10) — the boost-alt-hold guidance
    # knobs reached schemas.GuidanceParams (run-wire) + the Stage 3.3 UI but NOT
    # this persist-wire — the SAME F10 drift the blocks above closed. Post the
    # altitude-hold-PID relocation, guidance still authors the SETPOINT
    # (boost_alt_hold_altitude_m) + the output-MODE flag
    # (boost_alt_hold_direct_fin_output); the PID GAINS now live in the control
    # layer (control.params.alt_hold_*), but the run-wire still models the
    # legacy direct-fin gains so a draft that opts into guidance-side direct-fin
    # can round-trip. Authoring any of these on Page 3.3 (or projecting the
    # Qabthah1 catalog reference) used to 422 the validate/sign path → guidance
    # section dropped → isReady jammed. Bounds MIRROR schemas.GuidanceParams
    # exactly (Rule #14 + #32).
    boost_alt_hold_altitude_m: Optional[float] = Field(
        default=None, alias="boostAltHoldAltitudeM", ge=0.0, le=60000.0, **audience("operator"))
    boost_alt_hold_direct_fin_output: Optional[bool] = Field(
        default=None, alias="boostAltHoldDirectFinOutput", **audience("operator"))
    boost_alt_hold_kp: Optional[float] = Field(
        default=None, alias="boostAltHoldKp", ge=0.001, le=2.0, **audience("operator"))
    boost_alt_hold_ki: Optional[float] = Field(
        default=None, alias="boostAltHoldKi", ge=0.0, le=1.0, **audience("operator"))
    boost_alt_hold_kd: Optional[float] = Field(
        default=None, alias="boostAltHoldKd", ge=0.0, le=2.0, **audience("operator"))
    boost_alt_hold_cmd_limit_rad: Optional[float] = Field(
        default=None, alias="boostAltHoldCmdLimitRad", ge=0.01, le=1.0, **audience("operator"))
    boost_alt_hold_k_rate_damp: Optional[float] = Field(
        default=None, alias="boostAltHoldKRateDamp", ge=0.0, le=1.0, **audience("operator"))

    # J-CTRL-ALT-HOLD-MIGRATION (2026-07-10) — the biased-PN terminal knobs
    # (PnBiasedGuidance: impact_angle_deg + tau_bias_s) reached
    # schemas.GuidanceParams (run-wire) + the Stage 3.3 UI but NOT this
    # persist-wire — the SAME F10 drift. The Qabthah1 catalog authors both
    # (impact_angle_deg=-30, tau_bias_s=5) so its reference GNC draft 422'd on
    # review/sign until mirrored here. Bounds MIRROR schemas.GuidanceParams
    # exactly (Rule #14 + #32).
    impact_angle_deg: Optional[float] = Field(
        default=None, alias="impactAngleDeg", ge=-89.0, le=89.0, **audience("operator"))
    tau_bias_s: Optional[float] = Field(
        default=None, alias="tauBiasS", gt=0.0, le=60.0, **audience("operator"))
    pn_biased_alpha_trim_deg: Optional[float] = Field(
        default=None, alias="pnBiasedAlphaTrimDeg", ge=-10.0, le=15.0,
        **audience("operator"))
    pn_biased_k_att_rad_per_mps2: Optional[float] = Field(
        default=None, alias="pnBiasedKAttRadPerMps2", ge=0.0, le=1.0,
        **audience("operator"))
    pn_biased_att_bias_limit_rad: Optional[float] = Field(
        default=None, alias="pnBiasedAttBiasLimitRad", ge=0.0, le=1.57,
        **audience("operator"))

    @field_validator(
        "pitch_program_schedule_s",
        "pitch_program_schedule_deg",
        "pitch_program_bearing_schedule_deg",
    )
    @classmethod
    def _pitch_schedule_finite_and_bounded(
        cls, value: Optional[List[float]], info
    ) -> Optional[List[float]]:
        if value is None:
            return None
        if len(value) > _MAX_PITCH_SCHEDULE_POINTS:
            raise ValueError(
                f"{info.field_name} has {len(value)} points; the maximum is "
                f"{_MAX_PITCH_SCHEDULE_POINTS}"
            )
        if not all(math.isfinite(item) for item in value):
            raise ValueError(f"{info.field_name} entries must be finite")
        if info.field_name == "pitch_program_schedule_deg" and not all(
            -90.0 <= item <= 90.0 for item in value
        ):
            raise ValueError(
                "pitch_program_schedule_deg entries must be within "
                "[-90, 90] deg"
            )
        return value

    @model_validator(mode="after")
    def _pitch_schedule_paired_and_monotonic(self) -> "GuidanceConfig":
        times_s = self.pitch_program_schedule_s
        pitches_deg = self.pitch_program_schedule_deg
        bearings_deg = self.pitch_program_bearing_schedule_deg
        if self.pitch_schedule:
            if len(self.pitch_schedule) > _MAX_PITCH_SCHEDULE_POINTS:
                raise ValueError(
                    f"pitchSchedule has {len(self.pitch_schedule)} points; "
                    f"the maximum is {_MAX_PITCH_SCHEDULE_POINTS}"
                )
            if (
                times_s is not None
                or pitches_deg is not None
                or bearings_deg is not None
            ):
                raise ValueError(
                    "pitchSchedule and the parallel pitchProgramSchedule "
                    "arrays are alternative representations; provide one"
                )
            times_s = [point.time_s for point in self.pitch_schedule]
            pitches_deg = [point.pitch_deg for point in self.pitch_schedule]
            row_bearings = [point.bearing_deg for point in self.pitch_schedule]
            if all(bearing is not None for bearing in row_bearings):
                bearings_deg = [
                    float(bearing) for bearing in row_bearings
                    if bearing is not None
                ]
        if times_s is None and pitches_deg is None:
            if bearings_deg is not None:
                raise ValueError(
                    "pitch_program_bearing_schedule_deg requires "
                    "pitch_program_schedule_s and pitch_program_schedule_deg"
                )
            return self
        if (times_s is None) != (pitches_deg is None):
            raise ValueError(
                "pitch_program_schedule_s and pitch_program_schedule_deg "
                "must be provided together"
            )
        assert times_s is not None and pitches_deg is not None
        if len(times_s) != len(pitches_deg):
            raise ValueError(
                "pitch_program_schedule_s and pitch_program_schedule_deg "
                "must have equal length"
            )
        if bearings_deg is not None and len(bearings_deg) != len(times_s):
            raise ValueError(
                "pitch_program_bearing_schedule_deg must have the same length "
                "as pitch_program_schedule_s"
            )
        if any(
            times_s[index] <= times_s[index - 1]
            for index in range(1, len(times_s))
        ):
            raise ValueError(
                "pitch_program_schedule_s must be strictly increasing"
            )
        return self

    @model_validator(mode="after")
    def _program_or_per_phase(self) -> "GuidanceConfig":
        # F-BE-1 — require EXACTLY ONE of program (new) / per_phase (legacy).
        has_program = self.program is not None and len(self.program) > 0
        has_per_phase = self.per_phase is not None and len(self.per_phase) > 0
        if has_program and has_per_phase:
            raise ValueError(
                "guidance must define EITHER 'program' (ordered segments, the "
                "current authoring path) OR the legacy 'per_phase' map — not both"
            )
        if not has_program and not has_per_phase:
            raise ValueError(
                "guidance must define a 'program' (ordered {law, guard} segments)"
            )

        if has_program:
            # Mirror the run-wire RunRequest._check_guidance_program (Rule #14):
            # segment cap + the LAST segment must run to end-of-flight.
            assert self.program is not None  # narrowed by has_program
            if len(self.program) > _MAX_GUIDANCE_PROGRAM_SEGMENTS:
                raise ValueError(
                    f"guidance.program has {len(self.program)} segments "
                    f"(max {_MAX_GUIDANCE_PROGRAM_SEGMENTS})."
                )
            from .guidance_reference_contracts import (
                validate_handoff_sequence,
                validate_program_guard_structure,
            )

            validate_program_guard_structure(self.program)
            validate_handoff_sequence(self.program, self)
            return self

        # Legacy per_phase path (migrated drafts / scenarios only).
        assert self.per_phase is not None  # narrowed by has_per_phase
        if set(self.per_phase) != set(ALL_SENSOR_PHASES):
            raise ValueError(
                f"per_phase must list every flight phase "
                f"({sorted(ALL_SENSOR_PHASES)}); got {sorted(self.per_phase)}"
            )
        for phase, backend in self.per_phase.items():
            # F-BE-2 — `.get()` not raw subscript: an unknown backend is a
            # fail-loud ValueError (surfaces as a /validate verdict, 200), never
            # an unhandled KeyError → HTTP 500 (Rule #13 + #84).
            allowed = GUIDANCE_PHASE_COMPAT.get(backend)
            if allowed is None:
                raise ValueError(
                    f"guidance backend '{backend}' has no phase-compatibility "
                    f"entry (GUIDANCE_PHASE_COMPAT); cannot validate phase use"
                )
            if phase not in allowed:
                raise ValueError(
                    f"guidance backend '{backend}' is not valid in phase "
                    f"'{phase}' (allowed phases: {sorted(allowed)})"
                )
        return self


# ---------------------------------------------------------------------------
# Page 3.4 — Control
# ---------------------------------------------------------------------------


class ControlGains(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kp: float = Field(ge=0.0, le=50.0, **audience("operator"))
    ki: float = Field(ge=0.0, le=10.0, **audience("operator"))
    kd: float = Field(ge=0.0, le=10.0, **audience("operator"))


class ThreeLoopGains(StrictModel):
    """Three-loop autopilot tuning (J-R7.CH7.14) persisted from Stage 3.4.

    J-R7.GUID-PERSIST-PARITY (Rule #14 / category-1 persist-wire drift, the
    converse of the guidance gap): the three-loop knobs reached the RUN-wire
    (schemas.ControlParams.three_loop_*) + the Stage 3.4 UI (ControlSpec.threeLoop)
    but never this PERSIST-wire model — so authoring them tripped ControlConfig's
    extra="forbid", dropped the control section, and jammed the release gate.
    Bounds MIRROR schemas.ControlParams so a persisted value can never 422 the
    run-wire. Field names carry the TS camelCase aliases the wizard ships
    (ControlSpec.threeLoop: kA/kQ/kD/kRoll/momentMax). All optional ⇒ an
    untouched knob falls through to the C++ ThreeLoopAutopilotParams default.
    """

    k_a: Optional[float] = Field(default=None, alias="kA", ge=0.0, le=1.0e4, **audience("operator"))
    k_q: Optional[float] = Field(default=None, alias="kQ", ge=0.0, le=1.0e7, **audience("operator"))
    k_d: Optional[float] = Field(default=None, alias="kD", ge=0.0, le=1.0e7, **audience("operator"))
    k_roll: Optional[float] = Field(default=None, alias="kRoll", ge=0.0, le=1.0e7, **audience("operator"))
    moment_max: Optional[List[float]] = Field(default=None, alias="momentMax", **audience("operator"))

    @field_validator("moment_max")
    @classmethod
    def _moment_max_shape(cls, v: Optional[List[float]]) -> Optional[List[float]]:
        # Mirror schemas.ControlParams._three_loop_moment_max_shape: [roll, pitch,
        # yaw], finite, strictly positive, <= 1e7 N·m (Rule #32 envelope).
        if v is None:
            return None
        if len(v) != 3:
            raise ValueError(
                f"momentMax must be length 3 ([roll, pitch, yaw]); got {len(v)}"
            )
        import math

        if not all(math.isfinite(x) and 0.0 < x <= 1.0e7 for x in v):
            raise ValueError(
                "momentMax entries must be finite, strictly positive, and "
                "<= 1e7 N·m (Rule #32 envelope)"
            )
        return v


class PerAxisGains(StrictModel):
    kp_pitch: Optional[float] = Field(default=None, alias="kpPitch", ge=0.0, le=1000.0, **audience("operator"))
    ki_pitch: Optional[float] = Field(default=None, alias="kiPitch", ge=0.0, le=1000.0, **audience("operator"))
    kd_pitch: Optional[float] = Field(default=None, alias="kdPitch", ge=0.0, le=1000.0, **audience("operator"))
    kp_yaw: Optional[float] = Field(default=None, alias="kpYaw", ge=0.0, le=1000.0, **audience("operator"))
    ki_yaw: Optional[float] = Field(default=None, alias="kiYaw", ge=0.0, le=1000.0, **audience("operator"))
    kd_yaw: Optional[float] = Field(default=None, alias="kdYaw", ge=0.0, le=1000.0, **audience("operator"))
    kp_roll: Optional[float] = Field(default=None, alias="kpRoll", ge=0.0, le=1000.0, **audience("operator"))
    ki_roll: Optional[float] = Field(default=None, alias="kiRoll", ge=0.0, le=1000.0, **audience("operator"))
    kd_roll: Optional[float] = Field(default=None, alias="kdRoll", ge=0.0, le=1000.0, **audience("operator"))


class AttitudeLoopTuning(StrictModel):
    k_att_pitch: Optional[float] = Field(default=None, alias="kAttPitch", ge=0.0, le=100.0, **audience("operator"))
    k_att_yaw: Optional[float] = Field(default=None, alias="kAttYaw", ge=0.0, le=100.0, **audience("operator"))
    k_att_roll: Optional[float] = Field(default=None, alias="kAttRoll", ge=0.0, le=100.0, **audience("operator"))
    k_att_i_pitch: Optional[float] = Field(default=None, alias="kAttIPitch", ge=0.0, le=100.0, **audience("operator"))
    k_att_i_yaw: Optional[float] = Field(default=None, alias="kAttIYaw", ge=0.0, le=100.0, **audience("operator"))
    k_att_i_roll: Optional[float] = Field(default=None, alias="kAttIRoll", ge=0.0, le=100.0, **audience("operator"))
    att_integrator_clamp_roll: Optional[float] = Field(default=None, alias="attIntegratorClampRoll", ge=0.0, le=100.0, **audience("operator"))
    att_integrator_clamp_pitch: Optional[float] = Field(default=None, alias="attIntegratorClampPitch", ge=0.0, le=100.0, **audience("operator"))
    att_integrator_clamp_yaw: Optional[float] = Field(default=None, alias="attIntegratorClampYaw", ge=0.0, le=100.0, **audience("operator"))
    att_integrator_leak_hz: Optional[float] = Field(default=None, alias="attIntegratorLeakHz", ge=0.0, le=100.0, **audience("operator"))
    omega_cmd_max: Optional[float] = Field(default=None, alias="omegaCmdMax", ge=0.0, le=100.0, **audience("operator"))


class RateLoopTuning(StrictModel):
    omega_lpf_alpha: Optional[float] = Field(default=None, alias="omegaLpfAlpha", ge=0.0, le=1.0, **audience("operator"))
    omega_lpf_cutoff_hz: Optional[float] = Field(default=None, alias="omegaLpfCutoffHz", ge=0.0, le=1000.0, **audience("operator"))
    moment_max_roll: Optional[float] = Field(default=None, alias="momentMaxRoll", ge=0.0, le=1000.0, **audience("operator"))
    moment_max_pitch: Optional[float] = Field(default=None, alias="momentMaxPitch", ge=0.0, le=1000.0, **audience("operator"))
    moment_max_yaw: Optional[float] = Field(default=None, alias="momentMaxYaw", ge=0.0, le=1000.0, **audience("operator"))
    integrator_clamp_roll: Optional[float] = Field(default=None, alias="integratorClampRoll", ge=0.0, le=100.0, **audience("operator"))
    integrator_clamp_pitch: Optional[float] = Field(default=None, alias="integratorClampPitch", ge=0.0, le=100.0, **audience("operator"))
    integrator_clamp_yaw: Optional[float] = Field(default=None, alias="integratorClampYaw", ge=0.0, le=100.0, **audience("operator"))


class AlphaAuthTuning(StrictModel):
    alpha_trim_ff_gain: Optional[float] = Field(default=None, alias="alphaTrimFfGain", ge=0.0, le=1.0, **audience("operator"))
    integral_authority_qbar_coeff: Optional[float] = Field(default=None, alias="integralAuthorityQbarCoeff", ge=0.0, le=10.0, **audience("operator"))
    moment_max_qbar_coeff: Optional[float] = Field(default=None, alias="momentMaxQbarCoeff", ge=0.0, le=10.0, **audience("operator"))
    alpha_ff_limit_rad: Optional[float] = Field(default=None, alias="alphaFfLimitRad", ge=0.0, le=1.047, **audience("operator"))


class AltHoldTuning(StrictModel):
    kp_per_qbar: Optional[float] = Field(default=None, alias="kpPerQbar", ge=0.0, **audience("operator"))
    ki: Optional[float] = Field(default=None, ge=0.0, **audience("operator"))
    kd: Optional[float] = Field(default=None, ge=0.0, **audience("operator"))
    err_norm_scale: Optional[float] = Field(default=None, alias="errNormScale", gt=0.0, **audience("operator"))
    integral_clamp: Optional[float] = Field(default=None, alias="integralClamp", ge=0.0, **audience("operator"))
    p_term_clamp_rad: Optional[float] = Field(default=None, alias="pTermClampRad", ge=0.0, **audience("operator"))
    d_term_clamp_rad: Optional[float] = Field(default=None, alias="dTermClampRad", ge=0.0, **audience("operator"))
    k_rate_damp: Optional[float] = Field(default=None, alias="kRateDamp", ge=0.0, **audience("operator"))
    rate_filter_beta: Optional[float] = Field(default=None, alias="rateFilterBeta", ge=0.0, le=1.0, **audience("operator"))
    cmd_limit_rad: Optional[float] = Field(default=None, alias="cmdLimitRad", ge=0.0, le=1.047, **audience("operator"))
    direct_fin_output: Optional[bool] = Field(default=None, alias="directFinOutput", **audience("operator"))


class ControlConfig(StrictModel):
    """Inner-loop attitude / rate controller backend + cascade gains."""

    backend: ControlBackend = Field(..., **audience("operator"))
    gains: ControlGains = Field(..., **audience("operator"))
    params: Optional[Dict[str, Any]] = Field(default=None, **audience("operator"))
    control_start_delay_s: Optional[float] = Field(
        default=None, alias="controlStartDelayS", ge=0.0, le=600.0,
        **audience("operator")
    )
    gain_schedule_enabled: Optional[bool] = Field(
        default=None, alias="gainScheduleEnabled", **audience("operator")
    )
    per_axis_gains: Optional[PerAxisGains] = Field(
        default=None, alias="perAxisGains", **audience("operator")
    )
    attitude_loop: Optional[AttitudeLoopTuning] = Field(
        default=None, alias="attitudeLoop", **audience("operator")
    )
    rate_loop: Optional[RateLoopTuning] = Field(
        default=None, alias="rateLoop", **audience("operator")
    )
    alpha_auth: Optional[AlphaAuthTuning] = Field(
        default=None, alias="alphaAuth", **audience("operator")
    )
    alt_hold: Optional[AltHoldTuning] = Field(
        default=None, alias="altHold", **audience("operator")
    )
    # J-R7.GUID-PERSIST-PARITY — three-loop autopilot tuning (J-R7.CH7.14). The
    # wizard persists ControlSpec.threeLoop when the operator picks the
    # `three-loop` backend; None ⇒ the run pipeline applies C++ defaults.
    three_loop: Optional[ThreeLoopGains] = Field(default=None, alias="threeLoop", **audience("operator"))


# ---------------------------------------------------------------------------
# Page 3.5 — Allocation
# ---------------------------------------------------------------------------


class AllocationConfig(StrictModel):
    """How controller demands distribute across actuators.

    ``blended`` requires a mixer descriptor string (parsed engine-side); the
    ``fins`` / ``tvc`` / ``rcs`` single-channel backends ignore both the
    mixer and the q-crossover fields. The ``_blended_needs_mixer`` validator
    enforces the mixer contract so a mistakenly-saved ``blended`` config
    without a mixer can't land in a sim run.

    J-GNC.ALLOC-BLENDED-EDITOR (2026-06-04) — added ``blender_q_low_pa`` and
    ``blender_q_high_pa`` so the Page 3.5 q-crossover editor authors the
    operator-tunable switching thresholds directly on the persist-side
    config (single source of truth). The Vue layer auto-derives the
    accompanying ``mixer`` string in the canonical
    ``"q_crossover:q_low=<lo>,q_high=<hi>"`` format from these q values, so
    the operator never types the descriptor by hand and the
    ``_blended_needs_mixer`` validator is always satisfied for a freshly
    picked ``blended`` backend (closes ``MOCK_DEBT::allocation-blended-mixer-orphan``).

    These persist-side q fields mirror the run-wire
    ``AllocationParams.blender_q_{low,high}_pa`` (Rule #14 cross-language
    schema parity); ``useSimStore.runSim`` reads from THIS persist-side
    field when assembling the ``RunRequest.allocation_params`` payload, so
    the wizard's editor and the run loop see identical values without a
    second authoring surface.
    """

    backend: AllocationBackend = Field(..., **audience("operator"))
    mixer: Optional[str] = Field(default=None, **audience("operator"))
    # J-GNC.ALLOC-BLENDED-EDITOR — q-crossover thresholds (persist-side).
    # Bounds mirror schemas.AllocationParams (gt=0.0, le=1_000_000.0).
    blender_q_low_pa: Optional[float] = Field(
        default=None,
        gt=0.0,
        le=1_000_000.0,
        alias="blenderQLowPa",
        description=(
            "Lower dynamic-pressure switching threshold (Pa) for the blended "
            "allocator. Below this q, the blender hands authority to the RCS "
            "/ cold-gas channel. ``None`` ⇒ C++ default 100 Pa. Must be "
            "strictly less than ``blender_q_high_pa``. Mirror of the run-wire "
            "``AllocationParams.blender_q_low_pa`` (Rule #14) — the wire-only "
            "``AllocationParams`` is constructed from THIS persist-side field "
            "by ``useSimStore.runSim`` allocation propagation. Consumed only "
            "when ``backend == 'blended'`` — silently ignored for the single-"
            "channel ``fins`` / ``tvc`` / ``rcs`` backends."
        ),
        **audience("operator"),
    )
    blender_q_high_pa: Optional[float] = Field(
        default=None,
        gt=0.0,
        le=1_000_000.0,
        alias="blenderQHighPa",
        description=(
            "Upper dynamic-pressure switching threshold (Pa) for the blended "
            "allocator. Above this q, the blender hands authority to the "
            "aerodynamic fin channel. ``None`` ⇒ C++ default 1000 Pa. Must "
            "be strictly greater than ``blender_q_low_pa``. Mirror of the "
            "run-wire ``AllocationParams.blender_q_high_pa`` (Rule #14)."
        ),
        **audience("operator"),
    )
    # J-GNC.ALLOC-PERSIST-PARITY — operator-authored allocator tunables.
    # These fields already existed on the TS draft and the runtime
    # ``schemas.AllocationParams`` wire. Their absence here meant the strict
    # persist schema rejected the Page-3.5 payload before it could be signed.
    # Bounds and aliases intentionally mirror those two contracts exactly.
    fin_q_dyn_floor_pa: Optional[float] = Field(
        default=None,
        ge=0.0,
        le=1_000_000.0,
        alias="finQDynFloorPa",
        **audience("operator"),
    )
    fin_delta_trim_deg: Optional[List[float]] = Field(
        default=None,
        min_length=4,
        max_length=4,
        alias="finDeltaTrimDeg",
        **audience("operator"),
    )
    fin_delta_scale: Optional[List[float]] = Field(
        default=None,
        min_length=4,
        max_length=4,
        alias="finDeltaScale",
        **audience("operator"),
    )
    tvc_l_arm_m: Optional[float] = Field(
        default=None,
        gt=0.0,
        le=10.0,
        alias="tvcLArmM",
        **audience("operator"),
    )
    tvc_gimbal_max_deg: Optional[float] = Field(
        default=None,
        gt=0.0,
        le=30.0,
        alias="tvcGimbalMaxDeg",
        **audience("operator"),
    )
    tvc_thrust_floor_n: Optional[float] = Field(
        default=None,
        ge=0.0,
        le=100_000.0,
        alias="tvcThrustFloorN",
        **audience("operator"),
    )
    rcs_moment_per_thruster_nm: Optional[float] = Field(
        default=None,
        gt=0.0,
        le=10_000.0,
        alias="rcsMomentPerThrusterNm",
        **audience("operator"),
    )
    rcs_deadband_nm: Optional[float] = Field(
        default=None,
        ge=0.0,
        le=10_000.0,
        alias="rcsDeadbandNm",
        **audience("operator"),
    )
    # J-FAULT.2.1 (Phase 2, taxonomy B) — actuator fault injection scenarios
    # (Rule #12 adversarial). Lives on AllocationConfig because actuator
    # faults target the ActuatorModel (the allocator's output stage). The
    # persist-side draft (`gnc.draft.allocation.faults`) is the operator
    # editor's source (GncFaultInjectionPanel Actuators group); the run-wire
    # carries it as `RunRequest.actuator_faults` (useSimStore maps the two).
    # Consumer: ``actuator_resolver.build_actuator_fault_config`` →
    # ``Simulator.set_actuator_fault_config`` + ``test_actuator_fault_
    # injection.py``. None ⇒ Rule #20 byte-exact no-fault baseline.
    faults: Optional[ActuatorFaultInjection] = Field(
        default=None,
        description=(
            "Actuator fault injection scenarios (Rule #12 adversarial, "
            "Phase 2). Holder for servoStuck (B.1) today; servo_runaway "
            "/ servo_rate_limited / tvc_stuck land in later sub-sessions. "
            "Consumer: ``actuator_resolver.build_actuator_fault_config`` → "
            "C++ ``Simulator.set_actuator_fault_config`` + the Live Lab "
            "Fault button (`GncFaultInjectionPanel` Actuators group). "
            "Mirrors the run-wire ``RunRequest.actuator_faults`` (Rule #14)."
        ),
        **audience("operator"),
    )
    # J-FAULT.3.0 + J-FAULT.3.1 (Phase 3 founding, taxonomy C) — engine
    # fault injection scenarios (Rule #12 adversarial). Lives on
    # AllocationConfig alongside the actuator faults because the
    # GncFaultInjectionPanel groups operator-authored fault scenarios on
    # the same persist surface (Actuators group + Engine group editors
    # share the panel's enable/edit lifecycle). The run wire carries it
    # as ``RunRequest.engine_faults`` (useSimStore maps the two).
    # Consumer: ``engine_resolver.build_engine_fault_config`` →
    # ``Simulator.set_engine_fault_config`` + ``test_engine_fault_
    # injection.py``. None ⇒ Rule #20 byte-exact no-fault baseline.
    engine_faults: Optional[EngineFaultInjection] = Field(
        default=None,
        alias="engineFaults",
        description=(
            "Engine fault injection scenarios (Rule #12 adversarial, "
            "Phase 3 founding). Holder for flameout (C.1) today; "
            "thrust_anomaly / nozzle_burn_through / combustion_"
            "instability land in later sub-sessions. Consumer: "
            "``engine_resolver.build_engine_fault_config`` → C++ "
            "``Simulator.set_engine_fault_config`` + the Live Lab "
            "Fault button (`GncFaultInjectionPanel` Engine group). "
            "Mirrors the run-wire ``RunRequest.engine_faults`` (Rule #14)."
        ),
        **audience("operator"),
    )

    @model_validator(mode="after")
    def _blended_needs_mixer(self) -> "AllocationConfig":
        if self.backend == "blended" and not self.mixer:
            raise ValueError(
                "allocation backend 'blended' requires a non-empty mixer string"
            )
        return self

    @model_validator(mode="after")
    def _q_low_below_q_high(self) -> "AllocationConfig":
        # Mirror of schemas.AllocationParams._q_low_below_q_high so the
        # persist-side validator catches the inversion before the wire-side
        # validator does (Rule #14 — both sides enforce the same contract).
        lo, hi = self.blender_q_low_pa, self.blender_q_high_pa
        if lo is not None and hi is not None and lo >= hi:
            raise ValueError(
                f"AllocationConfig: blender_q_low_pa ({lo}) must be "
                f"strictly less than blender_q_high_pa ({hi})"
            )
        if self.fin_delta_trim_deg is not None:
            for index, value in enumerate(self.fin_delta_trim_deg):
                if not math.isfinite(value) or abs(value) > 30.0:
                    raise ValueError(
                        "AllocationConfig: fin_delta_trim_deg"
                        f"[{index}] ({value}) must be finite and within ±30°"
                    )
        if self.fin_delta_scale is not None:
            for index, value in enumerate(self.fin_delta_scale):
                if not math.isfinite(value) or value < 0.0 or value > 3.0:
                    raise ValueError(
                        "AllocationConfig: fin_delta_scale"
                        f"[{index}] ({value}) must be finite and within [0, 3]"
                    )
        return self


# ---------------------------------------------------------------------------
# Page 3.6 — Tuning (Mode 1 Fast-Tuning sliders)
# ---------------------------------------------------------------------------
#
# NOTE: Page 3.6 currently labels these knobs as "synthetic placeholders"
# until the engine bridge ships. The schema is a real contract regardless
# — when the bridge lands, the engine reads these directly.


# ── J-D2.TUNING-DELETE — `TuningConfig` removed (2026-06-19) ──────────────
# The Page-3.6 "Mode-1 tuning" composer (outer_kp / inner_kp / integrator_ki
# / derivative_kd / q_scalar / r_scalar + a redundant pn_gain mirror) was a
# dead parallel representation: the UI never authored it (`draft.tuning` was
# always null — Page 3.6 was planned but never built), and `compile_to_run`
# never forwarded it to the simulator. Autopilot tuning lives in the wired
# `ControlParams` per-axis path + the gain-schedule, and pn_gain coherence is
# enforced on `GuidanceConfig` / `GuidanceParams` directly. Removed root-and-
# branch (schema + GncRunPlan plan fields + compile_to_sim summary + UI draft
# field) rather than left as UI theatre (Rule #1 + Rule #83).
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Page 3.3b — Seeker  (J-ARCH-SEEKER-MOVE)
# ---------------------------------------------------------------------------


class SeekerSection(StrictModel):
    """Stage 3.3b terminal-homing seeker — optional guidance subsystem.

    NOT part of the Stage 3.7 readiness gate: missiles without terminal
    homing (sounding rockets, artillery, ballistic) leave this null. The
    nested ``config`` / ``losNoise`` are the canonical RunRequest seeker
    sub-schemas (``schemas.SeekerOverride`` / ``schemas.SeekerLosNoise``)
    and are DEEP-validated at the ``/api/runs`` boundary — the single
    source of truth (Rule #23). They are accepted and round-tripped here
    verbatim so the GNC draft validates without re-declaring the seeker
    schema in a second place (a second copy would drift — Rule #14).
    ``useSimStore`` forwards them to ``/runs`` from ``gnc.draft.seeker``
    directly, never from this readiness artefact.
    """

    enabled: bool = Field(default=False, **audience("operator"))
    config: Optional[Dict[str, Any]] = Field(default=None, **audience("operator"))
    los_noise: Optional[Dict[str, Any]] = Field(default=None, alias="losNoise", **audience("operator"))


# ---------------------------------------------------------------------------
# Page 3.5 — Actuator subsystems  (J-ARCH-TVC-RCS-MOVE)
# ---------------------------------------------------------------------------


class ActuatorsSection(StrictModel):
    """Stage 3.5 TVC / RCS / fin-servo subsystems — optional.

    NOT part of the readiness gate. ``rcsConfig`` / ``finServoModel`` are
    the canonical RunRequest sub-schemas (``schemas.RcsOverride`` /
    ``schemas.ActuatorOverride``), deep-validated at ``/api/runs``;
    accepted + round-tripped here so the draft validates without a second
    schema copy (Rule #14 / #23).
    """

    has_tvc: bool = Field(default=False, alias="hasTVC", **audience("operator"))
    has_rcs: bool = Field(default=False, alias="hasRCS", **audience("operator"))
    rcs_config: Optional[Dict[str, Any]] = Field(default=None, alias="rcsConfig", **audience("operator"))
    fin_servo_model: Optional[Dict[str, Any]] = Field(
        default=None, alias="finServoModel", **audience("operator")
    )


# ---------------------------------------------------------------------------
# Top-level — `gnc.yaml` artefact
# ---------------------------------------------------------------------------


class GuidanceReferencePackageBinding(StrictModel):
    """Pinned mission-generated guidance reference package consumed by GNC.

    Page 2.9 owns generation of the reference trajectory/package. Stage 3
    binds the concrete artifact identity here, then projects the package's
    guidance tables into ``GuidanceConfig``. Keeping this top-level makes the
    signed GNC hash cover the design/tuning reference without pretending the
    whole package is only one guidance scalar.
    """

    schema_id: Literal["jih-m13-guidance-reference-package-binding.v1"] = Field(
        default="jih-m13-guidance-reference-package-binding.v1",
        alias="schema",
        **audience("operator"),
    )
    rocket_id: str = Field(alias="rocketId", min_length=1, max_length=160, **audience("operator"))
    case_id: str = Field(alias="caseId", min_length=1, max_length=160, **audience("operator"))
    artifact_sha256: str = Field(
        alias="artifactSha256",
        min_length=64,
        max_length=64,
        pattern=r"^[0-9a-f]{64}$",
        **audience("operator"),
    )
    source_artifact_sha256: Optional[str] = Field(
        default=None,
        alias="sourceArtifactSha256",
        min_length=64,
        max_length=64,
        pattern=r"^[0-9a-f]{64}$",
        **audience("operator"),
    )
    mission_solve_request_sha256: Optional[str] = Field(
        default=None,
        alias="missionSolveRequestSha256",
        min_length=64,
        max_length=64,
        pattern=r"^[0-9a-f]{64}$",
        **audience("operator"),
    )
    runtime_acceptance: Optional[
        GuidanceReferenceRuntimeAcceptance
    ] = Field(
        default=None,
        alias="runtimeAcceptance",
        **audience("operator"),
    )
    ready_for_guidance_replay: bool = Field(
        alias="readyForGuidanceReplay", **audience("operator")
    )
    ready_for_control_tuning_reference: bool = Field(
        alias="readyForControlTuningReference", **audience("operator")
    )
    applied_components: List[str] = Field(
        default_factory=list, alias="appliedComponents", **audience("operator")
    )
    missing_components: List[str] = Field(
        default_factory=list, alias="missingComponents", **audience("operator")
    )

    @model_serializer(mode="plain")
    def _serialize(self) -> Dict[str, Any]:
        """Preserve the pre-provenance wire shape for migrated GNC drafts.

        The two provenance hashes were added after the v1 binding was already
        persisted in signed artifacts.  Emitting absent values as explicit
        ``null`` would mutate that established JSON shape during a no-op
        validate/save cycle.  Present hashes remain part of the signed shape;
        absent hashes remain absent.
        """
        out: Dict[str, Any] = {
            "schema": self.schema_id,
            "rocketId": self.rocket_id,
            "caseId": self.case_id,
            "artifactSha256": self.artifact_sha256,
            "readyForGuidanceReplay": self.ready_for_guidance_replay,
            "readyForControlTuningReference": self.ready_for_control_tuning_reference,
            "appliedComponents": self.applied_components,
            "missingComponents": self.missing_components,
        }
        if self.source_artifact_sha256 is not None:
            out["sourceArtifactSha256"] = self.source_artifact_sha256
        if self.mission_solve_request_sha256 is not None:
            out["missionSolveRequestSha256"] = self.mission_solve_request_sha256
        if self.runtime_acceptance is not None:
            out["runtimeAcceptance"] = self.runtime_acceptance.model_dump(
                mode="json", by_alias=True
            )
        return out

    @field_validator("applied_components", "missing_components")
    @classmethod
    def _component_ids_clean(cls, value: List[str]) -> List[str]:
        out: List[str] = []
        for item in value:
            if not isinstance(item, str) or not item.strip():
                raise ValueError(
                    "guidance reference package component ids must be non-empty strings"
                )
            out.append(item.strip())
        return out


class GncSeparationConditionSet(StrictModel):
    """Sensor/time facts that may request one logical separation command.

    The conditions are evaluated as an OR set after the inhibit interval.
    They are GNC design authority; no board channel or pyrotechnic identity is
    represented here.
    """

    operator: Literal["any"] = Field(default="any", **audience("design_time"))
    minimum_stage_elapsed_s: float = Field(
        default=5.0,
        alias="minimumStageElapsedS",
        ge=0.0,
        le=600.0,
        **audience("operator"),
    )
    dynamic_pressure_below_pa: Optional[float] = Field(
        default=3000.0,
        alias="dynamicPressureBelowPa",
        ge=0.0,
        le=10_000_000.0,
        **audience("operator"),
    )
    elapsed_time_at_least_s: Optional[float] = Field(
        default=80.0,
        alias="elapsedTimeAtLeastS",
        gt=0.0,
        le=86_400.0,
        **audience("operator"),
    )
    vertical_velocity_below_m_s: Optional[float] = Field(
        default=0.0,
        alias="verticalVelocityBelowMS",
        ge=-20_000.0,
        le=20_000.0,
        **audience("operator"),
    )
    burnout_enabled: bool = Field(
        default=False, alias="burnoutEnabled", **audience("operator")
    )

    @model_validator(mode="after")
    def _at_least_one_fact(self) -> "GncSeparationConditionSet":
        if not (
            self.dynamic_pressure_below_pa is not None
            or self.elapsed_time_at_least_s is not None
            or self.vertical_velocity_below_m_s is not None
            or self.burnout_enabled
        ):
            raise ValueError("separation condition set must enable at least one fact")
        return self


class GncSeparationCommandSequence(StrictModel):
    """Logical command timing after a separation condition has latched."""

    stop_control_to_belt_s: float = Field(
        default=0.03,
        alias="stopControlToBeltS",
        ge=0.0,
        le=60.0,
        **audience("operator"),
    )
    belt_to_push_s: float = Field(
        default=0.05,
        alias="beltToPushS",
        ge=0.0,
        le=60.0,
        **audience("operator"),
    )
    push_to_separation_s: float = Field(
        default=0.0,
        alias="pushToSeparationS",
        ge=0.0,
        le=60.0,
        **audience("operator"),
    )

    @model_validator(mode="after")
    def _sequence_is_bounded(self) -> "GncSeparationCommandSequence":
        total = (
            self.stop_control_to_belt_s
            + self.belt_to_push_s
            + self.push_to_separation_s
        )
        if total > 60.0:
            raise ValueError("separation command sequence exceeds 60 seconds")
        return self


class GncStageTransitionCommand(StrictModel):
    """One logical GNC request across a sequential stage boundary.

    The command is design authority only.  It intentionally contains no
    board/channel/squib fields; those belong to the post-GNC event-binding
    compiler.  ``stage_number`` is one-based and identifies the stage that
    separates. ``ignition_delay_s`` applies to the following stage.
    """

    stage_number: int = Field(
        ..., alias="stageNumber", ge=1, le=31, **audience("operator")
    )
    separation_trigger: Literal["condition_set", "burnout", "manual"] = Field(
        ..., alias="separationTrigger", **audience("operator")
    )
    conditions: Optional[GncSeparationConditionSet] = Field(
        default=None, **audience("operator")
    )
    sequence: Optional[GncSeparationCommandSequence] = Field(
        default=None, **audience("operator")
    )
    ignition_delay_s: float = Field(
        default=0.0,
        alias="ignitionDelayS",
        ge=-30.0,
        le=600.0,
        **audience("operator"),
    )

    @model_validator(mode="after")
    def _trigger_payload_matches(self) -> "GncStageTransitionCommand":
        condition_set = self.separation_trigger == "condition_set"
        manual = self.separation_trigger == "manual"
        if condition_set != (self.conditions is not None):
            raise ValueError(
                "condition_set requires conditions; other triggers require conditions=null"
            )
        if manual and self.sequence is not None:
            raise ValueError("manual separation requires sequence=null")
        if not manual and self.sequence is None:
            raise ValueError("automatic separation requires a command sequence")
        return self


class GncDiscreteCommandsConfig(StrictModel):
    """Simulation-time logical separation/next-ignition design."""

    schema_version: Literal["m13.gnc-discrete-commands.v2"] = Field(
        default="m13.gnc-discrete-commands.v2",
        alias="schemaVersion",
        **audience("design_time"),
    )
    transitions: List[GncStageTransitionCommand] = Field(
        default_factory=list, max_length=31, **audience("operator")
    )

    @model_validator(mode="after")
    def _ordered_unique_boundaries(self) -> "GncDiscreteCommandsConfig":
        stage_numbers = [item.stage_number for item in self.transitions]
        if stage_numbers != sorted(stage_numbers):
            raise ValueError("discrete command transitions must be ordered by stageNumber")
        if len(stage_numbers) != len(set(stage_numbers)):
            raise ValueError("discrete command transitions contain duplicate stageNumber")
        if stage_numbers and stage_numbers != list(range(1, len(stage_numbers) + 1)):
            raise ValueError(
                "discrete command transitions must cover sequential boundaries from stage 1"
            )
        return self


def default_gnc_discrete_commands(
    stage_count: int,
) -> GncDiscreteCommandsConfig:
    """Build the system GNC baseline for a sequential stage topology.

    The policy belongs to GNC rather than to a vehicle catalog entry.  It is
    derived only from the number of physical stages, so catalog scenarios,
    editable drafts, direct API clients and reference generation all begin
    with the same typed command design.  Callers may subsequently edit and
    sign the returned transitions; an authored value always wins.
    """

    if isinstance(stage_count, bool) or not isinstance(stage_count, int):
        raise TypeError("stage_count must be an integer")
    if stage_count < 1 or stage_count > 32:
        raise ValueError("stage_count must be within 1..32")
    return GncDiscreteCommandsConfig(
        transitions=[
            GncStageTransitionCommand(
                stage_number=stage_number,
                separation_trigger="condition_set",
                conditions=GncSeparationConditionSet(),
                sequence=GncSeparationCommandSequence(),
                ignition_delay_s=0.226,
            )
            for stage_number in range(1, stage_count)
        ]
    )


class GncConfig(StrictModel):
    """Top-level GNC config produced by the Stage-3 Live Lab.

    Every sub-model is **optional** at the schema level (mirror the UI's
    "draft" semantics where the user can navigate the wizard in any
    order). The :meth:`is_ready` helper computes the Stage 3.7 release
    gate — every required backend present.
    """

    sensors: Optional[SensorsConfig] = Field(default=None, **audience("operator"))
    gnc_mode: Literal["separated", "fused-reserve"] = Field(
        default="separated", alias="gncMode", **audience("operator")
    )
    navigation: Optional[NavigationConfig] = Field(default=None, **audience("operator"))
    guidance_reference_package: Optional[GuidanceReferencePackageBinding] = Field(
        default=None, alias="guidanceReferencePackage", **audience("operator")
    )
    guidance: Optional[GuidanceConfig] = Field(default=None, **audience("operator"))
    # Page 3.3b seeker (J-ARCH-SEEKER-MOVE) — optional, not a readiness gate.
    seeker: Optional[SeekerSection] = Field(default=None, **audience("operator"))
    control: Optional[ControlConfig] = Field(default=None, **audience("operator"))
    allocation: Optional[AllocationConfig] = Field(default=None, **audience("operator"))
    # Page 3.5 actuator subsystems (J-ARCH-TVC-RCS-MOVE) — optional.
    actuators: Optional[ActuatorsSection] = Field(default=None, **audience("operator"))
    discrete_commands: Optional[GncDiscreteCommandsConfig] = Field(
        default=None, alias="discreteCommands", **audience("operator")
    )
    # J-D2.TUNING-DELETE — `tuning` (TuningConfig) removed: dead parallel
    # tuning path, never authored by the UI nor forwarded to the simulator.

    # Authoring metadata — ISO-8601 timestamps. The UI fills these in;
    # we accept them verbatim and round-trip them.
    created_at: Optional[str] = Field(default=None, alias="createdAt", **audience("operator"))
    last_edited_at: Optional[str] = Field(default=None, alias="lastEditedAt", **audience("operator"))

    # J-D2.TUNING-DELETE — the former `_cross_section_consistency` validator
    # only enforced guidance.pn_gain == tuning.pn_gain. With `TuningConfig`
    # removed there is no second pn_gain to drift against; the strict floor
    # (gt=2.0) is still enforced on GuidanceConfig.pn_gain + GuidanceParams.
    # pn_gain directly, so no cross-section invariant remains here.

    # ---- helpers -----------------------------------------------------

    # ─── J-STAGE3-CONSISTENCY.G8 (2026-06-04) — canonical readiness sections ──
    #
    # The Python mirror of `web/src/stores/useGncStore.ts::GNC_READINESS_SECTIONS`
    # (the `kind: server` entries only — the UI-only entries like `autothrottle`
    # live on the TS side because they are stripped from the validate body by
    # `stripNavigationRunWireFields` in `web/src/api/gnc.ts`).
    #
    # Each tuple is (section_attribute, is_gap_fn). Adding a new draft section
    # that needs a checklist row means appending here AND in the TS constant —
    # the parity gate `tools/check_gnc_readiness_parity.py` enforces both
    # lists carry the same section keys (Rule #14 cross-language schema parity
    # extended to the readiness checklist).
    #
    # Conditional sections (`seeker`):
    #   - Always required only when `enabled == True`.
    #   - `gap = (enabled and config is None)` — the wizard allows the operator
    #     to toggle on the seeker without authoring `config` yet, but the
    #     Stage 3.7 sign gate blocks the run until config exists (because the
    #     /api/runs validator rejects `enabled=True, config=None` combinations
    #     at the seeker boundary).
    #
    # `tuning` is INTENTIONALLY NOT required: it is the engine-bridge slot kept
    # optional until that infrastructure lands. Mirrors the historical
    # behaviour preserved by the docstring on `is_ready` below.
    #
    # The `ClassVar` annotation tells Pydantic this is NOT a model field
    # (otherwise Pydantic wraps `_*` attributes as `ModelPrivateAttr` and the
    # tuple becomes unwrappable from outside the model context — exactly what
    # the `tools/check_gnc_readiness_parity.py` gate + the wire-level tests
    # need to read directly).
    _GNC_READINESS_SECTIONS: ClassVar[Tuple[Tuple[str, Callable[["GncConfig"], bool]], ...]] = (
        # (attribute_name, gap_fn(self) -> bool)
        ("sensors", lambda s: s.sensors is None),
        ("navigation", lambda s: s.navigation is None),
        ("guidance", lambda s: s.gnc_mode != "fused-reserve" and s.guidance is None),
        ("control", lambda s: s.gnc_mode != "fused-reserve" and s.control is None),
        ("allocation", lambda s: s.gnc_mode != "fused-reserve" and s.allocation is None),
        ("discrete_commands", lambda s: s.discrete_commands is None),
        # J-ARCH-SEEKER-MOVE — conditional on `enabled`.
        ("seeker", lambda s: (
            s.seeker is not None
            and s.seeker.enabled
            and s.seeker.config is None
        )),
    )

    def is_ready(self) -> bool:
        """Stage 3.7 release gate — every required backend populated.

        ``tuning`` is intentionally NOT required: the wizard treats it as
        an optional slot until the engine bridge lands. Conditional
        sections (``seeker``) are required only when their ``enabled``
        flag is set (see ``_GNC_READINESS_SECTIONS`` above).

        Mirrors the ``checklist`` in ``Page37Review.vue`` via the canonical
        section list — Rule #14 cross-language parity enforced by
        ``tools/check_gnc_readiness_parity.py``.
        """
        return not any(gap_fn(self) for _, gap_fn in self._GNC_READINESS_SECTIONS)

    def readiness_gaps(self) -> List[str]:
        """Names of unset / unsatisfied required sections (empty ⇔ ``is_ready``)."""
        return [
            attr for attr, gap_fn in self._GNC_READINESS_SECTIONS if gap_fn(self)
        ]


# ---------------------------------------------------------------------------
# Convenience builders — used by the UI default-seed path
# ---------------------------------------------------------------------------


def default_sensors() -> SensorsConfig:
    """Mirror ``DEFAULTS`` in ``Page31Sensors.vue``."""
    return SensorsConfig(
        per_phase={
            "boost": {"imu": True, "gps": False, "baro": True, "mag": False},
            "coast": {"imu": True, "gps": True, "baro": True, "mag": True},
            "terminal": {"imu": True, "gps": True, "baro": False, "mag": False},
        },
        noise_multipliers={"imu": 1.0, "gps": 1.0, "baro": 1.0, "mag": 1.0},
    )


def default_navigation_ekf15() -> NavigationConfig:
    """Mirror the UI seed in ``Page32Navigation.vue``.

    Q layout (15-state covariance diagonal — design reference per Rule #83;
    the runtime EKF consumes ``NavigationParams.ekf_q_diag`` not this):

        q[0:3]   position variance       (1e-2 m²)
        q[3:6]   velocity variance       (1e-3 (m/s)²)
        q[6:9]   attitude variance       (1e-4 rad²)
        q[9:12]  accel-bias variance     (1e-8 (m/s²)² — was 0.0, see below)
        q[12:15] gyro-bias variance      (1e-12 (rad/s)² — was 0.0, see below)

    J-D2.RULE83.1 — bias-state variances corrected from 0.0 to physically
    plausible MEMS-tactical values. The legacy seed wrote zero variance for
    every bias state, encoding "the IMU bias is perfectly known and never
    drifts" — singular Q if ever consumed (Kalman gain on the bias subspace
    collapses to zero, the EKF freezes the bias estimate at its initial value
    while the true bias drifts unbounded). The seed survived only because the
    run-wire never consumed it; the runtime PSDs in
    ``schemas.NavigationParams.ekf_q_diag`` already carry realistic
    bias-random-walk densities. The corrected values here mirror typical
    tactical-grade MEMS IMU bias instability (BMI088 / ADIS16470 datasheet
    class):

        accel-bias 1σ ≈ 10⁻⁴ m/s² ⇒ σ² ≈ 1e-8 (m/s²)²
        gyro-bias  1σ ≈ 10⁻⁶ rad/s ⇒ σ² ≈ 1e-12 (rad/s)²

    The Q-diagonal validator (``_diagonals_non_negative``) still allows zero
    for callers who deliberately encode an unobservable bias channel; this
    helper just no longer SEEDS zero by default.
    """
    return NavigationConfig(
        backend="ekf15",
        q=[1.0e-2, 1.0e-2, 1.0e-2,    # position variance (m²)
           1.0e-3, 1.0e-3, 1.0e-3,    # velocity variance ((m/s)²)
           1.0e-4, 1.0e-4, 1.0e-4,    # attitude variance (rad²)
           1.0e-8, 1.0e-8, 1.0e-8,    # accel-bias variance ((m/s²)² — Rule #83)
           1.0e-12, 1.0e-12, 1.0e-12],  # gyro-bias variance ((rad/s)² — Rule #83)
        r=[1.0, 1.0, 1.0, 0.1, 0.1, 0.1],
    )


def default_guidance() -> GuidanceConfig:
    return GuidanceConfig(
        per_phase={"boost": "pitch-program", "coast": "lambert", "terminal": "apn"},
        pn_gain=4.0,
    )


def default_control() -> ControlConfig:
    return ControlConfig(
        backend="pid-cascade",
        gains=ControlGains(kp=1.5, ki=0.05, kd=0.4),
    )


def default_allocation() -> AllocationConfig:
    return AllocationConfig(backend="fins", mixer=None)


def default_gnc_config(stage_count: int = 1) -> GncConfig:
    """Fully-populated default — every section seeded with the UI's
    documented baseline. Useful for tests and CLI bootstrap."""
    return GncConfig(
        sensors=default_sensors(),
        navigation=default_navigation_ekf15(),
        guidance=default_guidance(),
        control=default_control(),
        allocation=default_allocation(),
        discrete_commands=default_gnc_discrete_commands(stage_count),
    )
