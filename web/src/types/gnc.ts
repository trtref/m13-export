/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
/**
 * GNC draft — `gnc.yaml` artifact built across Stage 3's 7-page wizard
 * (DESIGN_VISION §5).
 *
 * Each backend is a string id (engine-stable) + a free-form `params` map for
 * tuning knobs. The Review page (3.7) emits the full configuration.
 */

// ── Backend enums ────────────────────────────────────────────────────────────

// All GNC enums are derived from the canonical YAML at
// shared/schemas/enums/gnc.yaml via tools/enum_codegen.py.
// The UI MUST import from the generated module so drift is impossible.
// See SR-DSN-ENUMS-001..003.
import type {
  NavigationBackend as _NavigationBackend,
  GuidanceBackend as _GuidanceBackend,
  ControlBackend as _ControlBackend,
  AllocationBackend as _AllocationBackend,
  SensorKind as _SensorKind,
  SensorPhase as _SensorPhase,
  AvailabilityStatus as _AvailabilityStatus,
  GuidanceOutputDomain as _GuidanceOutputDomain,
  GuidanceOutputComposition as _GuidanceOutputComposition,
  GuidanceReferenceRole as _GuidanceReferenceRole,
  GuidanceNormativeQuantity as _GuidanceNormativeQuantity,
} from "./enums/gnc.generated";
export type NavigationBackend = _NavigationBackend;
export type GuidanceBackend = _GuidanceBackend;
export type ControlBackend = _ControlBackend;
export type AllocationBackend = _AllocationBackend;
export type SensorKind = _SensorKind;
export type SensorPhase = _SensorPhase;
export type AvailabilityStatus = _AvailabilityStatus;
export type GuidanceOutputDomainName = _GuidanceOutputDomain;
export type GuidanceOutputCompositionName = _GuidanceOutputComposition;
export type GuidanceReferenceRoleName = _GuidanceReferenceRole;
export type GuidanceNormativeQuantityName = _GuidanceNormativeQuantity;

/** Named guidance command domains carried on JSON wires.
 *
 * C++ stores these as a bit mask, but Python and TypeScript exchange names so
 * numeric enum ordinals can never leak into operator-facing state. No-command
 * is `[]` plus composition `none`; legacy `dynamic` is not a wire value.
 */
export {
  NAVIGATION_BACKENDS,
  GUIDANCE_BACKENDS,
  CONTROL_BACKENDS,
  ALLOCATION_BACKENDS,
  SENSOR_KINDS,
  SENSOR_PHASES,
  AVAILABILITY_STATUSES,
  GUIDANCE_OUTPUT_DOMAINS,
  GUIDANCE_OUTPUT_COMPOSITIONS,
  GUIDANCE_REFERENCE_ROLES,
  GUIDANCE_NORMATIVE_QUANTITIES,
} from "./enums/gnc.generated";

/**
 * Algorithm option as exposed by the wizard's dropdowns.
 *
 * R3.2's ``AlgorithmRegistry`` will replace this with a richer struct
 * (param schema, required capabilities, …); R3.0 only needs enough to
 * gate vaporware. Keep the field set minimal so the migration is a
 * superset rather than a rewrite.
 */
export interface AlgorithmMeta {
  value:
    | GuidanceBackend
    | ControlBackend
    | NavigationBackend
    | AllocationBackend;
  label: string;
  availability: AvailabilityStatus;
}

// ── Specs ───────────────────────────────────────────────────────────────────

/**
 * Sensor realism mode (J-R7.9.1).
 *
 * `ideal`   — sensors are noise-free; the EKF sees ground truth.
 *             Default for fast iteration; the Navigation backend should
 *             collapse to `truth` when this is the chosen mode.
 * `library` — pick a real chip from `/api/sensors/library`; the
 *             datasheet sigmas drive `NoisyTruthConfig`.
 * `custom`  — manual overrides for every sigma (sensitivity sweeps).
 */
export type SensorMode = "ideal" | "library" | "custom";

export const SENSOR_MODES: readonly SensorMode[] = [
  "ideal",
  "library",
  "custom",
] as const;

/**
 * Per-sensor override slot. Every field is optional — when null/undefined
 * the resolver falls through to the library chip default (or the C++
 * canonical default when mode='custom' without a chip_ref base).
 *
 * Keys are snake_case to align with Pydantic `populate_by_name=True` +
 * the camelCase alias gateway (Rule #14 — no half-camel mixing).
 */
export interface ImuOverrides {
  gyroNoiseDensityDpsRtHz?: number;
  accelNoiseDensityUgRtHz?: number;
  gyroBiasStabilityDph?: number;
  accelBiasStabilityMg?: number;
  gyroDynamicRangeDps?: number;
  accelDynamicRangeG?: number;
  bandwidthHz?: number;
  updateRateHz?: number;
  accelScaleFactorX?: number;
  accelScaleFactorY?: number;
  accelScaleFactorZ?: number;
  gyroScaleFactorX?: number;
  gyroScaleFactorY?: number;
  gyroScaleFactorZ?: number;
  accelNonorthoXy?: number;
  accelNonorthoXz?: number;
  accelNonorthoYz?: number;
  gyroNonorthoXy?: number;
  gyroNonorthoXz?: number;
  gyroNonorthoYz?: number;
  gyroGSensX?: number;
  gyroGSensY?: number;
  gyroGSensZ?: number;
  accelBiasDriftPerC?: number;
  gyroBiasDriftPerC?: number;
  // J-R7.65 — bias instability / random walk (Zarchan Ch.4). Amplitude
  // spectral density of the white noise driving the bias: gyro (rad/s)/√s,
  // accel (m/s²)/√s. Omitted ⇒ static bias.
  gyroBiasRwDensity?: number;
  accelBiasRwDensity?: number;
}

export interface BaroOverrides {
  noiseRmsPa?: number;
  biasDriftPaPerS?: number;
  updateRateHz?: number;
}

export interface MagOverrides {
  noiseRmsNt?: number;
  biasNt?: number;
  updateRateHz?: number;
  // J-SENSOR-CALIB-WIRE — soft-iron 3x3 distortion matrix (row-major,
  // dimensionless; identity = no distortion) + hard-iron body-frame DC
  // bias (nT). Consumed by the mag heading-error model in
  // NoisyTruthNavigation::update. Envelopes: soft ±2, hard ±500000 nT.
  softIronXx?: number;
  softIronXy?: number;
  softIronXz?: number;
  softIronYx?: number;
  softIronYy?: number;
  softIronYz?: number;
  softIronZx?: number;
  softIronZy?: number;
  softIronZz?: number;
  hardIronXNt?: number;
  hardIronYNt?: number;
  hardIronZNt?: number;
}

export interface GpsOverrides {
  posNoiseM?: number;
  velNoiseMps?: number;
  updateRateHz?: number;
  latencyMs?: number;
  // J-SENSOR-CALIB-WIRE — GPS antenna lever-arm offset from CG in the body
  // frame (m; envelope ±5). Consumed at runtime by the lever-arm-aware GPS
  // sample in NoisyTruthNavigation::update. Zero = antenna at CG.
  leverArmXM?: number;
  leverArmYM?: number;
  leverArmZM?: number;
}

/** Per-sensor config slot. `chipRef` is required in 'library' mode. */
export interface ImuConfig {
  chipRef?: string | null;
  overrides?: ImuOverrides | null;
}
export interface BaroConfig {
  chipRef?: string | null;
  overrides?: BaroOverrides | null;
}
export interface MagConfig {
  chipRef?: string | null;
  overrides?: MagOverrides | null;
}
export interface GpsConfig {
  chipRef?: string | null;
  overrides?: GpsOverrides | null;
}
/**
 * Fault-injection slot — optional stress scenarios for adversarial runs
 * (Rule #12). Empty/undefined means a clean run.
 */
export interface SensorFaultInjection {
  /** Gyro stuck at a fixed reading from `tStartS` onward. */
  gyroStuck?: { tStartS: number; axis: "x" | "y" | "z" } | null;
  /** GPS dropout window. */
  gpsDropout?: { tStartS: number; tEndS: number } | null;
  /** Magnetic anomaly injection (sudden bias). */
  magAnomaly?: { tStartS: number; magnitudeDeg: number } | null;
  /** IMU saturation window (forces the chip to its dynamic-range clip). */
  imuSaturate?: { tStartS: number; tEndS: number } | null;
  /**
   * J-FAULT.1.5 (Phase 1, taxonomy A.5, 2026-06-06) — linear bias drift on
   * the IMU. From `tStartS` onward, each axis gets `drift = rate * (t - tStartS)`
   * added to accel (m/s²) / gyro (rad/s). The Pydantic validator requires at
   * least one non-zero rate (all-zero is a no-op + fails loud at the boundary —
   * Rule #13 mirror). The current model is DETERMINISTIC linear drift; the true
   * Brownian random walk is a future upgrade requiring (dt, rng) to be threaded
   * through ISensorFaultInjector.
   */
  imuBiasWalk?: {
    tStartS: number;
    accelDriftXMS2PerS: number;
    accelDriftYMS2PerS: number;
    accelDriftZMS2PerS: number;
    gyroDriftXRadSPerS: number;
    gyroDriftYRadSPerS: number;
    gyroDriftZRadSPerS: number;
  } | null;
  /**
   * J-FAULT.1.6 (Phase 1, taxonomy A.6, 2026-06-06) — GPS position
   * jump (multipath / urban-canyon simulation). From `tStartS`
   * onward, GpsModel adds the NED offset `(deltaNM, deltaEM,
   * deltaDM)` to the published position. Velocity is unaffected
   * (Doppler is independent of the pseudorange that multipath
   * corrupts). No end time — the jump persists until end of run
   * (pair with `gpsDropout` to bound a window). The Pydantic
   * validator requires at least one non-zero offset (all-zero
   * is a no-op + fails loud at the boundary — Rule #13 mirror).
   * Tests the EKF innovation chi² gate (if too loose, the EKF
   * position state takes a step that destabilises guidance).
   */
  gpsPositionJump?: {
    tStartS: number;
    deltaNM: number;
    deltaEM: number;
    deltaDM: number;
  } | null;
  /**
   * J-FAULT.1.7 (Phase 1, taxonomy A.7, 2026-06-06) — Barometer
   * linear drift fault. From `tStartS` onward, BaroModel sample is
   * offset by `pressureDriftPaPerS · (t - tStartS)` on the pressure
   * channel and (independently) `altitudeDriftMPerS · (t - tStartS)`
   * on the altitude channel. Tests the EKF altitude channel without
   * GPS aiding. Pydantic validator requires at least one non-zero
   * rate (Rule #13 mirror).
   *
   * SCOPE NOTE: operator-authorable + wire-tested + C++-verified at
   * the BaroModel layer; NoisyTruthNavigation does NOT yet
   * instantiate BaroModel (J-R7.9.6 will wire it). Until then the
   * fault round-trips through the wire but doesn't yet affect the
   * live EKF altitude state.
   */
  baroDrift?: {
    tStartS: number;
    pressureDriftPaPerS: number;
    altitudeDriftMPerS: number;
  } | null;
  /**
   * J-FAULT.1.8 (Phase 1, taxonomy A.8, 2026-06-06) — Pitot static-
   * line blockage fault. From `tStartS` onward, PitotModel sample's
   * `diff_pressure_pa` is FORCED (replaced, not added) to
   * `blockedPressurePa` (default 0 = total blockage). Tests the EKF
   * airspeed channel + FDIR airspeed-anomaly detector.
   *
   * UNLIKE the other 5 sensor faults, `blockedPressurePa = 0` is
   * VALID (canonical "total blockage" — the pitot can't sense ram
   * pressure). Only `tStartS < 0` is rejected at the Pydantic
   * boundary.
   *
   * SCOPE NOTE: same as `baroDrift` — wire-tested + C++-verified at
   * the PitotModel layer; PitotModel not yet consumed by
   * NoisyTruthNavigation (J-R7.9.6 scope).
   */
  pitotBlocked?: {
    tStartS: number;
    blockedPressurePa: number;
  } | null;
}

/**
 * J-FAULT.2.1 (Phase 2 founding, taxonomy B.1, 2026-06-06) — actuator
 * fault injection scenarios. Sibling of `SensorFaultInjection` but lives
 * in `AllocationConfig.faults` (actuator side of the runtime pipeline,
 * downstream of the EKF) rather than `SensorSelectionSpec.faults`.
 *
 * Backend chain: this interface mirrors Pydantic
 * `gnc_config.ActuatorFaultInjection` → `actuator_resolver.build_actuator_
 * fault_config` → C++ `ActuatorFaultConfig` → `Simulator::set_actuator_
 * fault_config` → `ActuatorFaultManager::step` (called BEFORE
 * `actuator_->update` each tick).
 *
 * Run-wire mirror: `RunRequest.actuatorFaults` carries the same shape
 * over POST `/api/runs` (Rule #14). `useSimStore.runSim` maps
 * `gnc.draft.allocation.faults` → `runReq.actuatorFaults`.
 *
 * Phase 2 follow-up sub-sessions add `servoRunaway` (B.2),
 * `servoRateLimited` (B.3), `tvcStuck` (B.4) here. Today only B.1
 * `servoStuck` is wired end-to-end.
 */
export interface ActuatorFaultInjection {
  /**
   * B.1 servo_stuck — single fin servo locks at `jamAngleRad` from
   * `tStartS` onward. Reuses the existing R4.4.3 `ActuatorModel::
   * jam_fin(idx, angle)` primitive (the injector is the trigger, the
   * dynamics path is the mechanism — Rule #23). Tests cross-axis
   * allocator compensation + Rule #18 controller robustness to
   * actuator loss.
   *
   * Bounds: `finIdx` ∈ [0, 3] (n_actuators is hard-clamped to 4 in
   * presets.build_simulator); `jamAngleRad` ∈ ±90° at the Pydantic
   * boundary; the C++ ActuatorModel further clamps to its own
   * `delta_max`/`delta_min` so the saturation flags stay honest.
   */
  servoStuck?: {
    tStartS: number;
    finIdx: number;
    jamAngleRad: number;
  } | null;

  /**
   * J-FAULT.2.1B (Phase 2 sub-session 2, taxonomy B.2, 2026-06-06).
   *
   * B.2 servo_runaway — single fin servo drives to its mechanical stop
   * (±delta_max) ignoring commands from `tStartS` onward. Worst-case
   * control authority drain scenario per AIAA-G-077 §5.4.
   *
   * REUSES the same jam_fin mechanism as servoStuck — the only
   * difference is the target angle: instead of an operator-chosen
   * `jamAngleRad`, the runaway fault always targets the mechanical
   * stop. The C++ injector queries the live ActuatorModel's
   * `delta_max()` / `delta_min()` at apply time so per-rocket
   * envelopes are honoured (tactical missile ±15° vs HGV ±30°).
   *
   * Operator chooses only the `direction` (+1 ⇒ delta_max, -1 ⇒
   * delta_min). 0 is rejected at the Pydantic boundary (would be a
   * silent no-op).
   */
  servoRunaway?: {
    tStartS: number;
    finIdx: number;
    direction: 1 | -1;
  } | null;

  /**
   * J-FAULT.2.1C (Phase 2 sub-session 3, taxonomy B.3, 2026-06-06).
   *
   * B.3 servo_rate_limited — single fin servo's per-tick rate ceiling
   * drops to `rateMaxRadS` from `tStartS` onward. Tests the controller's
   * response to degraded actuator bandwidth (PWM jitter, motor brown-
   * out, mechanical binding, commanded slew rate exceeds available
   * current). The fin still follows commands — it's just slower.
   *
   * UNLIKE servoStuck + servoRunaway (which reuse the R4.4.3 jam_fin
   * mechanism), this uses a NEW per-fin rate cap on ActuatorModel
   * (`set_fin_rate_max(idx, rate)` overrides nominal rate_max for the
   * named fin; `clear_fin_rate_max(idx)` reverts on Monte Carlo
   * reset). The injector is the trigger, the override is the mechanism.
   *
   * `rateMaxRadS` must be > 0 (a zero cap would freeze the fin — that's
   * servoStuck's job). The Pydantic boundary enforces this via `gt=0`
   * + `@model_validator` that rejects NaN/Inf (Rule #13).
   */
  servoRateLimited?: {
    tStartS: number;
    finIdx: number;
    rateMaxRadS: number;
  } | null;

  /**
   * J-FAULT.2.2 (Phase 2 sub-session 4, taxonomy B.4, 2026-06-06).
   *
   * B.4 tvc_stuck — Thrust-Vector Control nozzle locks at a 2-axis
   * (pitch + yaw) target from `tStartS` onward. Tests controller +
   * allocator robustness to TVC actuator loss, especially on TVC-
   * primary vehicles (HGV / cruise sustainer) where the gimbal is the
   * dominant moment authority.
   *
   * DIFFERENT target model from B.1-B.3 (which all target the fin
   * `ActuatorModel`) — B.4 targets the separate `TvcModel` (a
   * flight_essential stub today, full Simulator integration deferred
   * to J-FAULT.2.2.WIDER-SWEEP per
   * `core_cpp/include/jihad/dynamics/tvc_model.hpp`). REUSES the
   * `TvcModel::jam_at(pitch, yaw)` mechanism (Rule #23 — same pattern
   * as B.1/B.2 reusing ActuatorModel::jam_fin).
   *
   * **Honest scope**: the current JIHAD catalog (38/38 rockets per
   * AGENTS.md §6.3) uses fin-only actuation — the
   * `ActuatorFaultManager` constructs the injector but its
   * `tvc_model` pointer is nullptr, so the runtime dispatch is a
   * silent no-op. The operator's intent still round-trips through
   * the wire (Pydantic → resolver → C++ struct → audit log) so the
   * authoring decision is captured honestly. When a TVC archetype
   * lands in the catalog, a non-null pointer in the manager ctor
   * activates the dispatch — no schema or wire change required.
   *
   * Bounds: both `jamAnglePitchRad` + `jamAngleYawRad` are bounded
   * `±π/4` rad (≈ ±45°) at the Pydantic boundary — typical upper
   * bound for thrust-vectoring warheads per Sutton & Biblarz §16.4
   * (medium-class launchers typically gimbal ±10° to ±20°).
   */
  tvcStuck?: {
    tStartS: number;
    jamAnglePitchRad: number;
    jamAngleYawRad: number;
  } | null;

  /**
   * J-FAULT.2.4 (Phase 2 sub-session 6, taxonomy B.6, 2026-06-06).
   *
   * B.6 rcs_stuck_open — single RCS thruster's valve fails open from
   * `tStartS` onward, bleeding gas continuously at `forceN` regardless
   * of the controller's command. Tests the allocator's response to an
   * uncommanded body force + torque (the stuck thruster's
   * `position_body × forceN` moment couples into the attitude loop) +
   * Rule #18 controller robustness to a permanent disturbance.
   *
   * DIFFERENT target model from B.1-B.4 (which target `ActuatorModel`
   * or `TvcModel`) — B.6 targets `ColdGasRcsModel` (flight_optional
   * per `core_cpp/include/jihad/dynamics/cold_gas_rcs.hpp`). REUSES
   * the `ColdGasRcsModel::stick_open(idx, force_N)` mechanism
   * (Rule #23 — same trigger-vs-mechanism pattern as B.1/B.2/B.4).
   *
   * **Honest scope**: most catalog rockets today do not attach an
   * `ColdGasRcsModel` (RCS is typical only on exo-atmospheric vehicles
   * + upper stages + bus platforms), so the
   * `ActuatorFaultManager` constructs the injector but its
   * `rcs_model` pointer is nullptr ⇒ runtime dispatch is a silent
   * no-op. The operator's intent still round-trips through the wire
   * (Pydantic → resolver → C++ struct → audit log) so the authoring
   * decision is captured honestly. When the rocket attaches an RCS
   * archetype (via `Simulator::attach_rcs_model`), the manager's
   * pointer is set at `set_actuator_fault_config` time + the
   * dispatch activates automatically — no schema or wire change.
   *
   * Bounds: `thrusterIdx` ∈ [0, 15] (typical SLV bus + tac-missile
   * attitude RCS have 4-12 thrusters; 15 is a safety margin — the
   * C++ model further bounds-checks against the live `n_thrusters()`).
   * `forceN` ∈ (0, 1e4] — > 10 kN exceeds any tactical RCS thruster
   * (Sutton & Biblarz §18.5 typical attitude thrusters: 1-100 N for
   * missiles, 100-1000 N for SLV bus modules). The Pydantic boundary
   * rejects `forceN <= 0` (Rule #13 — a zero-force stuck valve is a
   * silent no-op).
   */
  rcsStuckOpen?: {
    tStartS: number;
    thrusterIdx: number;
    forceN: number;
  } | null;

  /**
   * J-FAULT.2.4 (Phase 2 sub-session 7, taxonomy B.7, 2026-06-06).
   *
   * B.7 rcs_failed_off — single RCS thruster stops responding to ON
   * commands entirely (failed-closed valve, frozen solenoid, blown
   * driver). The thruster produces zero thrust + zero propellant
   * flow until the fault is cleared. Tests loss of control authority
   * in the direction served by the failed thruster + Rule #18
   * controller robustness to permanent actuator-loss.
   *
   * Companion to `rcsStuckOpen` — both target `ColdGasRcsModel`.
   * Two fields only (no `forceN` / magnitude — the fault IS the
   * absence of thrust). Same nullable-host contract as B.6.
   *
   * **Composition**: setting BOTH `rcsStuckOpen` AND `rcsFailedOff`
   * on the SAME `thrusterIdx` is a state contradiction. The C++
   * model resolves it by letting `failedOff` WIN (matches real
   * hardware — a blown driver is dead even if the valve is
   * mechanically stuck open). The default UI seeds pick different
   * `thrusterIdx` values so the operator can arm both faults on
   * distinct thrusters simultaneously to exercise compound failure
   * scenarios.
   */
  rcsFailedOff?: {
    tStartS: number;
    thrusterIdx: number;
  } | null;
}

/**
 * Page 3.1 — Sensor Suite payload (J-R7.9.1 expands the original
 * SensorSelectionSpec with realism modes + per-chip config).
 *
 * Backward compatibility: when `mode` is absent, callers must treat the
 * payload as `mode='ideal'`. The `useGncStore` STORAGE_KEY bump from v1
 * to v2 invalidates legacy persisted drafts so this default is honoured.
 */
export interface SensorSelectionSpec {
  /** J-R7.9.1 — realism mode. Default 'ideal'. */
  mode: SensorMode;
  /** Which sensors are fused per flight phase. */
  perPhase: Record<SensorPhase, Record<SensorKind, boolean>>;
  /** Per-sensor noise multiplier; 1.0 = nominal. */
  noiseMultipliers: Record<SensorKind, number>;
  /** Per-chip configuration. Required when mode != 'ideal'. */
  imu?: ImuConfig | null;
  baro?: BaroConfig | null;
  mag?: MagConfig | null;
  gps?: GpsConfig | null;
  /** Optional fault injection scenarios (Rule #12). */
  faults?: SensorFaultInjection | null;
}

// Alias kept for forward-naming clarity — the wizard treats them as the
// same shape. Future deprecation of `SensorSelectionSpec` is non-breaking.
export type SensorSuiteSpec = SensorSelectionSpec;

// ── Canonical sensor-suite defaults + densifier (J-GNC-SENSOR-DENSIFY) ──────
//
// Root-cause guard for the "noise_multipliers must list every sensor" /
// "per_phase must list every sensor" HTTP 422 class (server
// `gnc_config.SensorsConfig._multipliers_positive` / `_per_phase_dense`).
//
// The server validators demand a COMPLETE spec — every canonical `SensorKind`
// in `noiseMultipliers`, every `SensorPhase` × `SensorKind` in `perPhase`.
// A partial spec can enter the store from three sources: a catalog
// `reference_scenario.sensors` that authored only a subset (e.g. Qabthah1's
// `noise_multipliers: { imu: 1.0 }`), a pre-enum-shrink persisted draft, or a
// saved Scenario record. The Sensors CARD masked the gap by merging defaults
// for DISPLAY only, so the operator saw four complete sliders while the wire
// carried the partial `{ imu }` → 422 on every Live-Lab refresh.
//
// `densifySensorSpec` is the single normaliser (Rule #23) every WRITE boundary
// into `gnc.draft.sensors` funnels through, so the store never holds a partial
// spec and EVERY reader (display AND wire) is complete by construction
// (Rule #15 — a new wire path added tomorrow inherits the guarantee).
// Idempotent: a clean spec round-trips value-identical (Rule #20).

/** Nominal per-sensor noise multiplier (1.0 = datasheet sigma unchanged). */
export const DEFAULT_SENSOR_NOISE_MULTIPLIERS: Readonly<
  Record<SensorKind, number>
> = Object.freeze({ imu: 1.0, gps: 1.0, baro: 1.0, mag: 1.0 });

/**
 * Canonical library-mode fallback chips. Mirrors the first flight-reference
 * entries in ``py_glue/m13_py/server/sensor_library.yaml`` so stale drafts
 * cannot keep ``mode='library'`` with an active sensor but no datasheet part.
 * Authored chip refs always win.
 */
export const DEFAULT_LIBRARY_SENSOR_CHIP_REFS: Readonly<
  Record<SensorKind, string>
> = Object.freeze({
  imu: "bmi088",
  gps: "ublox-zed-f9p",
  baro: "bmp388",
  mag: "bmm150",
});

/**
 * Canonical per-flight-phase aiding schedule. Bit-exact mirror of the server
 * seed (`gnc_config.default_sensors()`) + Page 3.1 `DEFAULTS` (Rule #14
 * cross-language parity): GPS suppressed in boost (plume), baro+mag dropped in
 * terminal (pressure / magnetic disturbance).
 */
export const DEFAULT_SENSOR_PER_PHASE: Readonly<
  Record<SensorPhase, Record<SensorKind, boolean>>
> = Object.freeze({
  boost: { imu: true, gps: false, baro: true, mag: false },
  coast: { imu: true, gps: true, baro: true, mag: true },
  terminal: { imu: true, gps: true, baro: false, mag: false },
});

const _CANONICAL_SENSOR_KIND_LIST = Object.keys(
  DEFAULT_SENSOR_NOISE_MULTIPLIERS,
) as SensorKind[];
const _CANONICAL_SENSOR_PHASE_LIST = Object.keys(
  DEFAULT_SENSOR_PER_PHASE,
) as SensorPhase[];
const _CANONICAL_SENSOR_SLOT_KEYS: ReadonlySet<string> = new Set<string>(
  _CANONICAL_SENSOR_KIND_LIST,
);

type _SensorSlotShape = {
  chipRef?: string | null;
  overrides?: unknown;
};

function _chipRefOrNull(
  slot: _SensorSlotShape | null | undefined,
): string | null {
  const chipRef = slot?.chipRef;
  return typeof chipRef === "string" && chipRef.trim() ? chipRef.trim() : null;
}

function _hasOverrides(slot: _SensorSlotShape | null | undefined): boolean {
  if (slot?.overrides == null) return false;
  if (typeof slot.overrides !== "object") return true;
  return Object.keys(slot.overrides as Record<string, unknown>).length > 0;
}

function _isSensorActive(
  perPhase: Record<SensorPhase, Record<SensorKind, boolean>>,
  kind: SensorKind,
): boolean {
  return _CANONICAL_SENSOR_PHASE_LIST.some(
    (phase) => perPhase[phase]?.[kind] === true,
  );
}

function _disableSensorInEveryPhase(
  perPhase: Record<SensorPhase, Record<SensorKind, boolean>>,
  kind: SensorKind,
): void {
  for (const phase of _CANONICAL_SENSOR_PHASE_LIST) {
    perPhase[phase][kind] = false;
  }
}

/**
 * Normalise a (possibly partial or legacy) `SensorSelectionSpec` into a
 * COMPLETE one:
 *
 *  - `noiseMultipliers` — every canonical kind present; a missing / non-finite
 *    entry falls back to the nominal `1.0`; non-canonical kinds (e.g. the
 *    removed `pitot`) are dropped.
 *  - `perPhase` — every phase × kind present; a missing entry falls back to the
 *    canonical aiding schedule; non-canonical kinds/phases dropped.
 *  - legacy chip slots named after a removed kind (e.g. `sensors.pitot`) are
 *    dropped (they would otherwise trip the server's `extra="forbid"`).
 *
 *  - `mode='ideal'` clears chip / override slots, matching the server contract.
 *  - `mode='library'` fills an active slot from the canonical baseline when
 *    its chip is missing. A null slot is "sensor absent" only when its entire
 *    phase column is also off; this disambiguates an authored absence from
 *    legacy drafts that stored null placeholders beside an active schedule.
 *  - `mode='custom'` keeps authored overrides / chips. An override-only slot
 *    remains a real generic sensor; an explicitly-null slot with no overrides
 *    means absent and is disabled in every phase.
 *
 * `faults` pass through untouched. Idempotent — a clean spec returns a
 * value-identical copy.
 */
export function densifySensorSpec(
  spec: SensorSelectionSpec,
): SensorSelectionSpec {
  const srcMults = (spec.noiseMultipliers ?? {}) as Record<string, unknown>;
  const noiseMultipliers = {} as Record<SensorKind, number>;
  for (const kind of _CANONICAL_SENSOR_KIND_LIST) {
    const v = srcMults[kind];
    noiseMultipliers[kind] =
      typeof v === "number" && Number.isFinite(v)
        ? v
        : DEFAULT_SENSOR_NOISE_MULTIPLIERS[kind];
  }

  const srcPhases = (spec.perPhase ?? {}) as Record<
    string,
    Record<string, unknown>
  >;
  const perPhase = {} as Record<SensorPhase, Record<SensorKind, boolean>>;
  for (const phase of _CANONICAL_SENSOR_PHASE_LIST) {
    const srcRow = (srcPhases[phase] ?? {}) as Record<string, unknown>;
    const row = {} as Record<SensorKind, boolean>;
    for (const kind of _CANONICAL_SENSOR_KIND_LIST) {
      const v = srcRow[kind];
      row[kind] =
        typeof v === "boolean" ? v : DEFAULT_SENSOR_PER_PHASE[phase][kind];
    }
    perPhase[phase] = row;
  }

  const out = { ...spec, noiseMultipliers, perPhase } as SensorSelectionSpec &
    Record<string, unknown>;
  for (const key of Object.keys(out)) {
    if (
      _CANONICAL_SENSOR_SLOT_KEYS.has(key) ||
      key === "mode" ||
      key === "perPhase" ||
      key === "noiseMultipliers" ||
      key === "faults"
    ) {
      continue;
    }
    const v = out[key];
    const isSlotShape =
      v === null ||
      (typeof v === "object" &&
        v !== null &&
        ("chipRef" in (v as Record<string, unknown>) ||
          "overrides" in (v as Record<string, unknown>)));
    if (isSlotShape) delete out[key];
  }
  if (out.mode === "ideal") {
    for (const kind of _CANONICAL_SENSOR_KIND_LIST) {
      (out as Record<string, unknown>)[kind] = null;
    }
  } else if (out.mode === "library") {
    for (const kind of _CANONICAL_SENSOR_KIND_LIST) {
      const slot = out[kind] as _SensorSlotShape | null | undefined;
      const active = _isSensorActive(perPhase, kind);
      const explicitlyAbsent =
        Object.prototype.hasOwnProperty.call(out, kind) &&
        (slot === null || _chipRefOrNull(slot) === null) &&
        !active;
      if (explicitlyAbsent && kind !== "imu") {
        (out as Record<string, unknown>)[kind] = null;
        _disableSensorInEveryPhase(perPhase, kind);
        continue;
      }
      if (!active) continue;
      (out as Record<string, unknown>)[kind] = {
        chipRef: _chipRefOrNull(slot) ?? DEFAULT_LIBRARY_SENSOR_CHIP_REFS[kind],
      };
    }
  } else if (out.mode === "custom") {
    for (const kind of _CANONICAL_SENSOR_KIND_LIST) {
      const slot = out[kind] as _SensorSlotShape | null | undefined;
      const active = _isSensorActive(perPhase, kind);
      const explicitlyAbsent =
        Object.prototype.hasOwnProperty.call(out, kind) &&
        (slot === null || (!_chipRefOrNull(slot) && !_hasOverrides(slot))) &&
        !active;
      if (explicitlyAbsent && kind !== "imu") {
        (out as Record<string, unknown>)[kind] = null;
        _disableSensorInEveryPhase(perPhase, kind);
        continue;
      }
      if (!active) continue;
      if (_chipRefOrNull(slot) || _hasOverrides(slot)) continue;
      (out as Record<string, unknown>)[kind] = {
        ...(slot ?? {}),
        chipRef: DEFAULT_LIBRARY_SENSOR_CHIP_REFS[kind],
      };
    }
  }
  return out as SensorSelectionSpec;
}

// ── Estimator chain ─────────────────────────────────────────────────────────

export type NavigationChainChildBackend = Extract<
  NavigationBackend,
  "ekf15" | "ekf22" | "ukf15" | "ckf15"
>;

export interface NavigationChainStage {
  backend: NavigationChainChildBackend;
  phase: SensorPhase | null;
  enabled: boolean;
}

export interface NavigationChainConfig {
  stages: NavigationChainStage[];
  /** Persisted design intent; the current runtime consumes stages only. */
  policy: "phase_priority" | "wcet_only";
  /** Persisted design budget; not forwarded to the runtime until implemented. */
  wcetBudgetUs: number;
}

export function defaultNavigationChainConfig(): NavigationChainConfig {
  return {
    stages: [
      { backend: "ekf15", phase: "boost", enabled: true },
      { backend: "ukf15", phase: "coast", enabled: true },
    ],
    policy: "phase_priority",
    wcetBudgetUs: 2000,
  };
}

export interface NavigationSpec {
  backend: NavigationBackend;
  /** Required exactly when `backend === "chain"` (atomic discriminator pair). */
  chain?: NavigationChainConfig;
  /**
   * EKF process-noise COVARIANCE diagonal (Q). 15-state layout for
   * ekf15/ukf15/ckf15, 22-state for ekf22 — the persist/validate
   * representation enforced by `gnc_config.NavigationConfig`.
   *
   * **Audience (Rule #47 + Rule #83): `design_time`.** The closed-loop run
   * consumes process-noise SPECTRAL DENSITIES (`RunRequest.navigation_params
   * .ekf_q_diag`, 4/7 entries) — an incompatible representation with no
   * faithful conversion. `useSimStore` deliberately does NOT route this
   * diagonal into the run-wire (see the comment block there + the regression
   * guard in `gnc_param_wireup.spec.ts`). The persist-side `q` survives only
   * as a documentation seed on the signed GNC YAML — design reference, no
   * flight effect.
   *
   * Founding instance for Rule #83 (Semantic Audience Audit Discipline):
   * the legacy `operator` tag was a semantic lie because every Page 3.2
   * tweak the operator made on this field had ZERO effect on the trajectory.
   * The dedicated operator-tunable run-wire surface lives in `ekfQDiag`
   * below.
   */
  q: number[];
  /**
   * EKF measurement-noise COVARIANCE diagonal (R). See `q` for the
   * design-time semantics — same Rule #83 founding instance.
   */
  r: number[];
  /**
   * J-UI-REACH-PH1.5 — run-wire EKF process-noise SPECTRAL DENSITIES.
   *
   * NOT the persist-wire `q`. These are the operator-authored densities the
   * closed-loop runner injects into `RunRequest.navigation_params.ekf_q_diag`
   * (consumed by `gnc_factories.build_navigation_backend` → applied dt-safe as
   * `Q = diag(density²)·dt`, Zarchan Ch.4 — invariant to the integration step).
   *
   * Layout per backend (matches `schemas.NavigationParams.ekf_q_diag` +
   * `gnc_factories._Q_DENSITY_FIELDS_15` / `_Q_DENSITY_FIELDS_22`):
   *   ekf15/ukf15/ckf15 — 4 entries:
   *     [accel_noise_density, gyro_noise_density,
   *      accel_bias_random_walk, gyro_bias_random_walk]
   *   ekf22             — 7 entries: above plus
   *     [mag_earth_random_walk, mag_bias_random_walk, baro_bias_random_walk]
   *
   * Strictly positive, finite. `null` / `undefined` ⇒ run-wire OMITS the field
   * ⇒ filter's calibrated defaults (bit-exact legacy, Rule #20). `useSimStore`
   * also drops partial authoring (any null/non-positive entry) silently rather
   * than 422 the run — operator's incomplete edit falls through to the default
   * which is the visible-honest behaviour (Rule #13: prefer a visible-default
   * over a silent 422 the operator can't diagnose).
   *
   * Stripped from the persist/validate POST by `api/gnc.ts::validateGncConfig`
   * so the StrictModel `gnc_config.NavigationConfig` (extra="forbid") does not
   * reject the draft — this field belongs to the run-wire alone.
   */
  ekfQDiag?: number[] | null;
  /**
   * J-UI-REACH-PH1.5 — run-wire EKF per-sensor measurement VARIANCES (R is
   * isotropic per sensor; the C++ wrapper applies σ=√var per measurement).
   *
   * Layout per backend (matches `schemas.NavigationParams.ekf_r_diag`):
   *   ekf15/ukf15/ckf15 — 3 entries: [gps_pos_var, gps_vel_var, baro_var]
   *   ekf22             — 4 entries: above plus [mag_var]
   *
   * Units: m², (m/s)², m², nT². Same null/strip semantics as `ekfQDiag`.
   */
  ekfRDiag?: number[] | null;
  /**
   * J-UKF15-SIGMA (2026-07-10) — UKF sigma-point tuning. Applied ONLY when
   * `backend === 'ukf15'` (structurally meaningless for ekf15/ckf15/ekf22).
   * `null` ⇒ C++ default (α=0.1, β=2, κ=0). Mirror of Pydantic
   * `NavigationParams.ukf15_{alpha,beta,kappa}` (Rule #14).
   */
  ukfAlpha?: number | null;
  ukfBeta?: number | null;
  ukfKappa?: number | null;
  /**
   * J-EKF15-AIDING (2026-07-10) — EKF15 aiding + FDIR recovery tunables.
   * Consumed ONLY when `backend === 'ekf15'` AND sensor mode is library or
   * custom (mirrors the ``_apply_ekf15_stability_flooring`` gate). ``null`` ⇒
   * the tuned Qabthah1 default (Rule #20 bit-exact). Mirrors Pydantic
   * ``NavigationParams.ekf15_*`` (Rule #14 schema parity).
   */
  ekf15CovFloorAttRad?: number | null;
  ekf15CovFloorGyroBiasRadS?: number | null;
  ekf15CovFloorAccelBiasMS2?: number | null;
  ekf15VelocityAttitudeAoaTolRad?: number | null;
  ekf15VelocityAttitudeMinSpeedMS?: number | null;
  ekf15GravityLevelingAccelTolMS2?: number | null;
  ekf15GravityLevelingSigmaMS2?: number | null;
  ekf15ReacquireAttSigmaRad?: number | null;
  ekf15ReacquireGyroBiasSigmaRadS?: number | null;
  ekf15ReacquireRejectionAccumThreshold?: number | null;
  ekf15ReacquireRejectionDecay?: number | null;
}

/**
 * Canonical EKF covariance seed (15-state Q / 6-measurement R), mirroring
 * `gnc_config.NavigationConfig.default_navigation_ekf15()`. Shared by Page 3.2
 * (the wizard seed) and Page 3.6 (the auto-design "apply" fallback) so the two
 * never drift (Rule #23) and never emit a malformed diagonal that 422s the
 * persist/validate wire.
 */
export function defaultNavigationSpec(): NavigationSpec {
  // J-D2.RULE83.1 — bias-state Q diagonals corrected from 0.0 to physically
  // plausible MEMS-tactical values (BMI088 / ADIS16470 class). The legacy
  // seed wrote zero variance for every bias state, encoding "the IMU bias is
  // perfectly known and never drifts" — a singular Q if ever consumed (the
  // Kalman gain on the bias subspace collapses to zero, the EKF freezes the
  // bias estimate at its initial value while the true bias drifts unbounded).
  // The seed survived only because the run-wire never consumed it
  // (`useSimStore.startMockRun` deliberately drops `navigation.q`/`.r` — see
  // the comment block there + the regression guard in
  // `gnc_param_wireup.spec.ts`). Mirror of
  // `gnc_config.default_navigation_ekf15` — Rule #14 cross-language parity.
  //
  // Q layout (15-state covariance diagonal — design reference per Rule #83;
  // the runtime EKF consumes `NavigationParams.ekfQDiag` not this):
  //
  //   q[0:3]   position variance       (1e-2 m²)
  //   q[3:6]   velocity variance       (1e-3 (m/s)²)
  //   q[6:9]   attitude variance       (1e-4 rad²)
  //   q[9:12]  accel-bias variance     (1e-8 (m/s²)² — was 0)
  //   q[12:15] gyro-bias  variance     (1e-12 (rad/s)² — was 0)
  return {
    backend: "ekf15",
    q: [
      // position variance (m²)
      1.0e-2, 1.0e-2, 1.0e-2,
      // velocity variance ((m/s)²)
      1.0e-3, 1.0e-3, 1.0e-3,
      // attitude variance (rad²)
      1.0e-4, 1.0e-4, 1.0e-4,
      // accel-bias variance ((m/s²)² — J-D2.RULE83.1)
      1.0e-8, 1.0e-8, 1.0e-8,
      // gyro-bias variance ((rad/s)² — J-D2.RULE83.1)
      1.0e-12, 1.0e-12, 1.0e-12,
    ],
    r: [1.0, 1.0, 1.0, 0.1, 0.1, 0.1],
  };
}

/** Guard (exit condition) names for a guidance-program segment — snake_case
 *  wire, mirrors core_cpp guidance.hpp::GuidanceGuard + the Python RunRequest
 *  `guidance_program[].guard` Literal (schemas._GUIDANCE_GUARD_LITERAL). */
export type GuidanceGuard =
  | "immediate"
  | "time_since_start"
  | "time_since_ignition"
  | "altitude_above"
  | "altitude_below"
  | "velocity_above"
  | "velocity_below"
  | "burnout"
  | "flight_phase_reached"
  | "range_to_go_below"
  | "manual";

/** Guards that REQUIRE a numeric threshold; the rest ignore `guardValue`
 *  (mirrors schemas._GUIDANCE_GUARDS_NEEDING_VALUE). */
export const GUIDANCE_GUARDS_NEEDING_VALUE: ReadonlySet<GuidanceGuard> =
  new Set<GuidanceGuard>([
    "time_since_start",
    "time_since_ignition",
    "altitude_above",
    "altitude_below",
    "velocity_above",
    "velocity_below",
    "flight_phase_reached",
    "range_to_go_below",
  ]);

/** Guards that auto-advance immediately or wait for the operator — valid as
 *  the LAST segment's guard (it runs to end-of-flight). */
export const GUIDANCE_TERMINAL_GUARDS: ReadonlySet<GuidanceGuard> =
  new Set<GuidanceGuard>(["immediate", "manual"]);

/** SSOT cap mirrored from core_cpp guidance.hpp::kMaxGuidanceSegments
 *  (= MAX_GUIDANCE_SEGMENTS in gnc_factories.py, = runtime::kMaxGuidanceSegments
 *  in mission.hpp). */
export const MAX_GUIDANCE_SEGMENTS = 16;

export type GuidanceReferenceEpoch =
  | "law_default"
  | "mission_start"
  | "launch"
  | "segment_entry";
export type GuidancePreactivationPolicy =
  | "law_default"
  | "none"
  | "initialize_only"
  | "full_state_evolution";
export type GuidanceResetPolicy =
  | "law_default"
  | "mission_start"
  | "segment_entry";
export type GuidanceHandoffType = "immediate" | "crossfade";

/** SSOT cap for the Tabulated pitch-program schedule (J-GNC-PITCHTAB), mirrored
 *  from core_cpp guidance.hpp::PitchProgramConfig::kMaxSchedulePoints
 *  (= schemas._MAX_PITCH_SCHEDULE_POINTS = runtime::kMaxPitchSchedulePoints). */
export const MAX_PITCH_SCHEDULE_POINTS = 256;

/** One knot of a Tabulated pitch-program schedule (J-GNC-PITCHTAB): an explicit
 *  (time-since-boost-start, pitch-above-horizon) pair. Serialized on the
 *  run-wire as parallel `pitch_program_schedule_s` / `_deg` array entries. */
export interface PitchScheduleRow {
  /** Time since boost start (s). Strictly increasing across the schedule. */
  timeS: number;
  /** Commanded pitch above horizon (deg) at this knot. [-90, 90] (Rule #32). */
  pitchDeg: number;
  /** Optional commanded bearing/yaw (deg clockwise from north) at this knot. */
  bearingDeg?: number;
}

/** J-SEEKER-ACTIVATION — the seeker "uncage" guard reuses the guidance guards
 *  PLUS `range_to_go_below` (valid for the seeker: its tick has slant range to
 *  target, unlike the guidance compute site). Mirrors the Python
 *  `_SEEKER_ACTIVATION_GUARD_LITERAL`. */
export type SeekerActivationGuard = GuidanceGuard | "range_to_go_below";

/** Seeker-activation guards that REQUIRE a numeric threshold (mirrors
 *  schemas._SEEKER_ACTIVATION_GUARDS_NEEDING_VALUE). */
export const SEEKER_ACTIVATION_GUARDS_NEEDING_VALUE: ReadonlySet<SeekerActivationGuard> =
  new Set<SeekerActivationGuard>([
    ...GUIDANCE_GUARDS_NEEDING_VALUE,
    "range_to_go_below",
  ]);

/** One segment of a user-authored guidance program (J-GNC-PROGRAM): the flight
 *  runs `lawId` until `guard` fires on the live telemetry, then the sequencer
 *  advances to the next segment. `guardValue` is the threshold
 *  (s / m / m·s⁻¹ / phase-id), `null` for the no-threshold guards
 *  (immediate / manual / burnout). Sent on the wire as one
 *  `guidance_program` entry `{law_id, guard, guard_value}`. */
export interface GuidancePhase {
  lawId: GuidanceBackend;
  guard: GuidanceGuard;
  guardValue: number | null;
  /** State/reference lifecycle contract. Missing values migrate to the law's
   *  declared defaults, preserving older saved drafts without guessing. */
  referenceEpoch?: GuidanceReferenceEpoch;
  preactivationPolicy?: GuidancePreactivationPolicy;
  resetPolicy?: GuidanceResetPolicy;
  /** Continuous guard qualification and authority-transfer continuity. */
  guardDwellS?: number;
  handoffType?: GuidanceHandoffType;
  handoffDurationS?: number;
  handoffSlewRateMps3?: number;
  /** J-APE (Per-Phase Law Applicability Enforcement) — explicit operator
   *  acknowledgement that this segment's law runs in a phase outside its
   *  declared applicability (an experimental / range-engineering case). When
   *  true the server's misapplied-guidance check DOWNGRADES from an error
   *  (sandbox-warn / strict-422) to an acknowledged advisory. Optional; absent
   *  ⇒ false (the Python `GuidancePhaseSpec.force_phase_override` default).
   *  Sent on the wire as `force_phase_override` (Rule #14 snake_case). */
  forcePhaseOverride?: boolean;
}

export interface GuidanceSpec {
  /** DEPRECATED tombstone (J-GNC-FP §6.1/§3.1). The legacy boost/coast/terminal
   *  per-phase schedule is no longer an authoring or run path: the UI no longer
   *  exposes the 3-phase pickers, the run wire never sends `guidance_per_phase`
   *  (the server 422s it), and any persisted/scenario value is migrated to
   *  `program` on load (`composers/guidanceProgram.migrateGuidancePerPhaseToProgram`).
   *  Kept OPTIONAL only so that migration code + old persisted drafts still
   *  type-check while being converted; nothing writes it. */
  perPhase?: Partial<Record<"boost" | "coast" | "terminal", GuidanceBackend>>;
  /** J-GNC-PROGRAM — the operator's authored guidance state machine: an ordered
   *  list of segments, each with an explicit transition guard. This is the ONLY
   *  sequencing path (plan §3.1): when present it is sent as the run-wire
   *  `guidance_program`. A single law is authored as a one-segment program
   *  (plan §6.2). Max `MAX_GUIDANCE_SEGMENTS` segments; the last segment's
   *  guard must be a GUIDANCE_TERMINAL_GUARD (immediate / manual). */
  program?: GuidancePhase[];
  /** PN gain N′ (for pn/apn backends). Floor 2.0, ceiling 10.0. */
  pnGain: number;
  // ── Advanced guidance tuning (J-R7.GUID-FORM, Rule #31 cat 3) ──
  // All optional: an untouched knob is OMITTED from the run-wire so the run
  // falls through to the C++ canonical default (bit-exact, null guidance_params
  // when none authored). Bounds mirror schemas.GuidanceParams +
  // gnc_config.GuidanceConfig so the UI can never offer a value the run/validate
  // 422s (Rule #14 + #32).
  /** Lateral accel command cap (m/s²) for pn/apn/optimal-pn. C++ default 100. */
  accelCmdMax?: number;
  /** Optimal-PN navigation ratio N′ (Bryson 1969). C++ default 3. */
  optimalPnNPrime?: number;
  /** Zarchan §8 LOS-rate filter cutoff (Hz) for pn/apn. Server default 5.0;
   * an explicit 0.0 disables the filter (deliberate zero-lag). */
  losRateFilterCutoffHz?: number;
  // ── Boost pitch-program (J-R7.RULE41.2, Zarchan Ch.12/24) ──
  /** Boost ascent pitch-program mode (when boost phase uses `pitch-program`).
   * 'gravity-turn' (default) aligns thrust with velocity from the launch angle
   * γ₀ (Zarchan Ch.12); 'programmed' ramps θ from γ₀ to burnout over the burn
   * time (Zarchan Ch.24); 'tabulated' follows an operator-authored multi-point
   * θ(t) schedule (piecewise-linear + clamp-hold, J-GNC-PITCHTAB). γ₀ is seeded
   * from the mission launch angle (Rule #41), NOT a hardcoded 45°. Omitted ⇒
   * gravity-turn. */
  pitchProgramMode?: "gravity-turn" | "programmed" | "tabulated";
  /** Programmed-mode target pitch above horizon (deg) at burnout. [-90, 90]
   * (Rule #32). Only used when pitchProgramMode='programmed'. OPTIONAL OVERRIDE:
   * omitted (undefined) ⇒ the run DERIVES the burnout from the rocket's thrust +
   * burn time + γ₀ (gravity-turn ODE, Rule #37), falling back to 45° only when
   * that data is unavailable — so the UI shows "Auto (derived)" when unset, never
   * a fabricated 45°. A number ⇒ an explicit operator override (F2). */
  pitchProgramBurnoutPitchDeg?: number;
  /** Tabulated-mode θ(t) schedule (J-GNC-PITCHTAB): an ordered list of knots,
   * each an explicit (time-since-boost-start s, pitch-above-horizon deg) pair.
   * Only used when pitchProgramMode='tabulated'. Times must be strictly
   * increasing; pitch ∈ [-90, 90] (Rule #32); ≤ MAX_PITCH_SCHEDULE_POINTS knots;
   * ≥ 2 required for the mode to engage (fewer ⇒ the run holds γ₀). Serialized
   * to the run-wire as parallel `pitch_program_schedule_s` / `_deg` arrays. */
  pitchSchedule?: PitchScheduleRow[];
  // ── Bang-Bang RCS (Wertz §18.6) — when a phase uses `bang-bang` ──
  /** Sliding-surface gain λ (s = ẏ + λ·y). C++ default 0.5. */
  bangBangLambda?: number;
  /** RCS thrust acceleration when firing (m/s²). Pair with an rcs/blended
   * allocator (Rule #18 guidance↔actuator). C++ default 20. */
  bangBangUMaxMps2?: number;
  /** Dead-zone half-width ε (m/s); Wertz §18.6.3 ≈ 0.02·U_max/λ. C++ default 0.4. */
  bangBangEpsilon?: number;
  // ── The 5 backends that previously had no operator tunable (J-R7.GUIDANCE-
  // PARAMS, closes guidance-config-params-ui-reach). All optional → omitted
  // when untouched (bit-exact C++ default). Bounds mirror schemas.GuidanceParams
  // (Rule #14 + #32). ──
  /** CLOS beam-rider proportional gain Kp (m/s² per m). C++ default 5. */
  closKp?: number;
  /** CLOS beam-rider derivative gain Kd (m/s² per m/s). C++ default 2.5. */
  closKd?: number;
  /** IGC PN-fallback navigation gain N. C++ default 4. */
  igcN?: number;
  /** IGC angular-acceleration command limit (rad/s²). C++ default 10. */
  igcAngularAccelMaxRadS2?: number;
  /** Impact-angle PN gain N₁ (Ryoo optimal 6). C++ default 6. */
  impactAngleN1?: number;
  /** Impact-angle correction gain N₂ (pairs with N₁=6). C++ default 4. */
  impactAngleN2?: number;
  /** Desired terminal flight-path angle (deg; negative = diving). [-90, 90].
   * Converted to rad server-side. C++ default ≈ -80°. */
  impactAngleGammaDeg?: number;
  /** Sliding-mode robust gain K (m/s²; exceed target maneuver). C++ default 50. */
  smcK?: number;
  /** Sliding-mode boundary-layer thickness Φ (rad/s). C++ default 0.05. */
  smcPhi?: number;
  /** Pure-pursuit / lead-collision heading-rate gain K (rad/s). C++ default 2. */
  purePursuitK?: number;
  // ── J-AIR.2/3 glide / cruise law tunables (air-launch glide & cruise) ──
  /** Equilibrium-glide L/D for GlideGuidance (sets the Sänger best-glide
   * slope). C++ default 3.0. Range [0.5, 20]. */
  liftDragRatio?: number;
  /** Cruise hold altitude (m AGL) for CruiseGuidance — the level cruise band
   * the missile descends to before the terminal dive. C++ default = captured
   * handoff altitude. Range [0, 30000]. */
  cruiseAltitudeM?: number;
  /** Sea-skim cruise altitude (m) — a low terrain/sea-following hold altitude
   * that overrides cruiseAltitudeM (anti-ship / land-attack profile). Range
   * [0, 5000]. */
  seaSkimAltitudeM?: number;
  /** J-M130-FIX2 — boost-phase climb / hold height above launch (m AGL) for
   * BoostAltHoldGuidance (M130 _altitude_autopilot mirror). C++ default =
   * capture at first guided call; MSL navigation adds the surveyed launch-site
   * altitude at runtime. Range [0, 60000]. */
  boostAltHoldAltitudeM?: number;
  /** J-BOOST-ALT-HOLD-CASCADE-ROUTE — BoostAltHoldGuidance output routing.
   * false (default) ⇒ cascade path (accel twin drives autopilot+allocator, Rule #18).
   * true ⇒ direct fin write (M130 _altitude_autopilot literal — opt-in for airframes
   * explicitly tuned to M130 kp_per_qbar_kgf). */
  boostAltHoldDirectFinOutput?: boolean;
  /** J-QABTHAH1-WINGLESS-FIX — M130 altitude-hold PID proportional gain
   * (rad per unit norm-err per kgf/cm² of q̄). Default 0.15075. Range [0.001, 2]. */
  boostAltHoldKp?: number;
  /** M130 altitude-hold PID integral gain. Default 0.034. Range [0, 1]. */
  boostAltHoldKi?: number;
  /** M130 altitude-hold PID derivative gain. Default 0.25. Range [0, 2]. */
  boostAltHoldKd?: number;
  /** M130 altitude-hold PID output saturation (rad). Default 0.174533 (10°). Range [0.01, 1]. */
  boostAltHoldCmdLimitRad?: number;
  /** J-QABTHAH1-BOOST-RATE-LOOP — inner body-pitch-rate damping gain for
   * BoostAltHoldGuidance (rad fin per rad/s pitch rate). Quiets the wingless
   * Qabthah1 boost desaturation ring the M130 port dropped. Default 0 ⇒ inert.
   * Range [0, 1]. */
  boostAltHoldKRateDamp?: number;
  /** J-M130-FIX3 — desired terminal flight-path angle (deg, up-positive;
   * negative = diving) for PnBiasedGuidance (M130 pn2 mirror). Seeds the Bref
   * bias reference. C++ default = -60. Range [-89, 89]. */
  impactAngleDeg?: number;
  /** J-M130-FIX3 — Bref bias-decay time constant (s) for PnBiasedGuidance.
   * Larger ⇒ a gentler, longer loft. C++ default = 15. Range (0, 60]. */
  tauBiasS?: number;
  // ── J-INFLUENCE.3.UI — accel-path guidance gains (Rule #99). Expert-only.
  // These reach the acceleration command consumed by the default three-loop
  // autopilot. Before this session they were hard-coded literals in
  // guidance.cpp (0.5 / 1.5 / 2.0), so tuning them via the attitude-path
  // siblings (kAlt / kVz / kGamma — not exposed) had zero effect under the
  // crash-free default. Unset ⇒ C++ default = legacy literal ⇒ bit-exact.
  /** Cruise altitude-hold ACCEL-path gain (m/s² per metre of altitude error).
   * Drives a_z in the three-loop accel command. C++ default 0.5. Range [0, 10]. */
  kAltAccelMps2PerM?: number | null;
  /** Cruise altitude-hold ACCEL-path damping gain (m/s² per m/s of climb rate).
   * Drives a_z in the three-loop accel command. C++ default 1.5. Range [0, 10]. */
  kVzAccelMps2PerMps?: number | null;
  /** Glide / cruise-dive γ-tracking ACCEL-path gain (dimensionless, × g). Drives
   * the perpendicular-lift correction in the three-loop accel command during
   * glide + cruise dive. C++ default 2.0. Range [0, 20]. */
  kGammaAccel?: number | null;
  // ── J-GUIDANCE-ATT-GAINS (2026-07-10) — attitude-path gains (Rule #99).
  // Twin of the accel-path gains above for the attitude / quaternion path.
  // Consumed by the Cruise/Glide/PnBiased laws when the attitude autopilot is
  // active. Each null/undefined ⇒ C++ default (Rule #20 bit-exact).
  /** CruiseGuidance attitude-path trim α (deg). C++ default 3.0. */
  cruiseAlphaTrimDeg?: number | null;
  /** CruiseGuidance attitude-path altitude-hold gain (rad α per m). C++ default 0.002. */
  cruiseKAlt?: number | null;
  /** CruiseGuidance attitude-path climb-rate damping (rad α per m/s). C++ default 0.02. */
  cruiseKVz?: number | null;
  /** CruiseGuidance integral-as-trim (rad α per m·s). C++ default 0.0 (pure PD). */
  cruiseKI?: number | null;
  /** GlideGuidance attitude-path trim α (deg). C++ default 4.0. */
  glideAlphaTrimDeg?: number | null;
  /** GlideGuidance attitude-path γ-tracking gain (dimensionless). C++ default 0.5. */
  glideKGamma?: number | null;
  /** PnBiasedGuidance nose trim added to commanded elevation (deg). C++ default 0.0. */
  pnBiasedAlphaTrimDeg?: number | null;
  /** PnBiasedGuidance attitude-twin influence (rad per m/s²). C++ default 0.02. */
  pnBiasedKAttRadPerMps2?: number | null;
  /** PnBiasedGuidance attitude-twin bias envelope (rad). C++ default 0.349 ≈ 20°. */
  pnBiasedAttBiasLimitRad?: number | null;
}

export interface ControlSpec {
  backend: ControlBackend;
  /** Outer/inner gains for cascade-style controllers. */
  gains?: { kp: number; ki: number; kd: number };
  /**
   * J-GNC-CTRL-START-DELAY (Rule #105) — GNC control-start delay t_ctrl (s),
   * the M130 launch-guard equivalent. General to EVERY controller (not a
   * cascade/LQR/guidance knob), so it lives at the ControlSpec top level. The
   * runner holds guidance/control/allocation un-fired and the actuators
   * neutral until sim time reaches this value — enforced at the
   * ClosedLoopRunner tick (the sole convergence point covering both the
   * direct-fin and cascade output paths), NOT the autopilot factory.
   * `undefined` / 0 ⇒ control armed from t=0 (bit-exact legacy). Wire field
   * on schemas.ControlParams: `control_start_delay_s`. Surfaced on Page 3.4's
   * control card.
   */
  controlStartDelayS?: number;
  /**
   * J-R-CTRL-1-WIRE-pid-cascade — the operator's Static⟷Schedule mode for
   * the per-rocket Mach×altitude gain schedule. Maps 1:1 to the run-request
   * `gain_schedule_enabled` flag (Rule #14):
   *   * `undefined` is a legacy persisted state normalized by current run
   *     builders to `false`; it is displayed and executed as STATIC.
   *   * `false` ⇒ STATIC mode: the controller flies on its static baseline
   *     gains (`gains` above); a sidecar, even if present, is NOT installed.
   *     The gain-schedule editor is locked (read-only).
   *   * `true` ⇒ SCHEDULED mode: the schedule drives the controller per
   *     (Mach, altitude); the static `gains` become the runtime fallback and
   *     the inline gain inputs are shown read-only as "(fallback)".
   */
  gainScheduleEnabled?: boolean;
  /**
   * J-UI-REACH-PH1.2 — Per-axis PID rate-loop overrides. Each entry is
   * applied AFTER the broadcast `gains.{kp,ki,kd}` so a per-axis value
   * WINS for its axis while the broadcast still serves the other two.
   * `undefined` ⇒ fall through to the broadcast triple ⇒ fall through
   * to the C++ canonical default. Wire fields:
   * `kp_pitch / ki_pitch / kd_pitch / kp_yaw / ki_yaw / kd_yaw /
   *  kp_roll / ki_roll / kd_roll` on schemas.ControlParams. Surfaced on
   * Page 3.4's collapsible "Per-axis tuning" panel.
   */
  perAxisGains?: {
    kpPitch?: number;
    kiPitch?: number;
    kdPitch?: number;
    kpYaw?: number;
    kiYaw?: number;
    kdYaw?: number;
    kpRoll?: number;
    kiRoll?: number;
    kdRoll?: number;
  };
  /**
   * J-UI-REACH-PH2.1 — Outer attitude-loop tuning (cascade middle layer).
   * The C++ PIDCascadeParams middle layer between guidance accel and
   * inner rate loop. Each `undefined` ⇒ C++ canonical default ⇒
   * bit-exact pre-PH2.1 path. Wire fields on schemas.ControlParams:
   * `k_att_{pitch,yaw,roll}` (P gains, default 4.0)
   * `k_att_i_{pitch,yaw,roll}` (I gains, default 0.0)
   * `att_integrator_clamp_{roll,pitch,yaw}` (anti-windup clamps,
   *   default 1.0 rad·s)
   * `att_integrator_leak_hz` (leak rate, default 0.0 = pure integrator)
   * `omega_cmd_max` (body-rate saturation, default 5.0 rad/s)
   * Surfaced on Page 3.4's collapsible "Attitude-loop tuning" panel.
   */
  attitudeLoop?: {
    kAttPitch?: number;
    kAttYaw?: number;
    kAttRoll?: number;
    kAttIPitch?: number;
    kAttIYaw?: number;
    kAttIRoll?: number;
    attIntegratorClampRoll?: number;
    attIntegratorClampPitch?: number;
    attIntegratorClampYaw?: number;
    attIntegratorLeakHz?: number;
    omegaCmdMax?: number;
  };
  /**
   * J-UI-REACH-PH2.2 — Rate-loop tuning (cascade inner layer).
   * The C++ PIDCascadeParams inner-loop fields acting on the body-rate
   * feedback from the gyro. Each `undefined` ⇒ C++ canonical default
   * ⇒ bit-exact pre-PH2.2 path. Wire fields on schemas.ControlParams:
   * `omega_lpf_alpha` (legacy fixed-α scalar, default 0.7)
   * `omega_lpf_cutoff_hz` (dt-aware Zarchan cutoff, default 0 = legacy)
   * `moment_max_{roll,pitch,yaw}` (per-axis saturation, default {0.5,5,5})
   * `integrator_clamp_{roll,pitch,yaw}` (per-axis clamp, default {1,5,5})
   * Surfaced on Page 3.4's collapsible "Rate-loop tuning" panel.
   */
  rateLoop?: {
    omegaLpfAlpha?: number;
    omegaLpfCutoffHz?: number;
    momentMaxRoll?: number;
    momentMaxPitch?: number;
    momentMaxYaw?: number;
    integratorClampRoll?: number;
    integratorClampPitch?: number;
    integratorClampYaw?: number;
  };
  /**
   * J-ALPHA-AUTH — alpha-hold authority (pitch/yaw). Gives the pid-cascade
   * the moment authority to sustain a commanded angle-of-attack against the
   * airframe's weathercock (static-stability) restoring moment. Each field
   * `undefined`/0 ⇒ feature OFF ⇒ bit-exact legacy path (Rule #20). The four
   * aero terms (Cm_α, Cn_β, S_ref, d_ref) are NOT authored here — they are
   * catalog-derived at runtime from the airframe aero tables (Rule #37).
   * Wire fields on schemas.ControlParams:
   *   `alpha_trim_ff_gain`             (trim feed-forward k_ff∈[0,1], default 0)
   *   `integral_authority_qbar_coeff`  (q̄-scaled integrator authority, default 0)
   *   `moment_max_qbar_coeff`          (q̄-scaled moment saturation, default 0)
   *   `alpha_ff_limit_rad`             (FF α/β magnitude limit, default 0.349)
   * Surfaced on Page 3.4's collapsible "Alpha-hold authority" panel.
   */
  alphaAuth?: {
    alphaTrimFfGain?: number;
    integralAuthorityQbarCoeff?: number;
    momentMaxQbarCoeff?: number;
    alphaFfLimitRad?: number;
  };
  /**
   * J-CTRL-ALT-HOLD — control-layer altitude-hold PID. The q̄-scheduled
   * altitude autopilot moved out of BoostAltHoldGuidance and INTO the
   * pid-cascade controller (Rule #102 guidance=WHERE / control=HOW;
   * Rule #104 catalog controller = PID). Guidance hands the target altitude
   * down (GuidanceCmd.alt_setpoint_m); this loop closes it on fin authority.
   * Each field `undefined`/0 ⇒ feature OFF ⇒ bit-exact legacy autopilot
   * (Rule #20). Wire fields on schemas.ControlParams.alt_hold_*. Surfaced on
   * Page 3.4's collapsible "Altitude-hold PID" panel. `directFinOutput=true`
   * emits ControlCmd.fin_cmd_direct (single-loop fin write, runner bypasses
   * the allocator) — reproduces the boost-alt-hold direct-fin behaviour from
   * the control layer.
   */
  altHold?: {
    kpPerQbar?: number;
    ki?: number;
    kd?: number;
    errNormScale?: number;
    integralClamp?: number;
    pTermClampRad?: number;
    dTermClampRad?: number;
    kRateDamp?: number;
    rateFilterBeta?: number;
    cmdLimitRad?: number;
    directFinOutput?: boolean;
  };
  /** Three-loop autopilot tuning (J-R7.CH7.14). Present only when the
   * operator picks the `three-loop` backend; each field is optional and
   * falls through to the C++ ThreeLoopAutopilotParams default when omitted.
   * `momentMax` is [roll, pitch, yaw] N·m — raise it to the airframe's real
   * control authority so the autopilot is not throttled to a sliver. */
  /**
   * J-UI-REACH-PH3.1 — INDI operator-tunable knobs (Incremental
   * Nonlinear Dynamic Inversion). The 3×3 control_effectiveness
   * matrix stays design-time (IndiInspectorPane R3.3.9, read-only
   * SVD preview); these 5 are the run-time operator surface. Each
   * `undefined` ⇒ C++ canonical default ⇒ bit-exact pre-PH3.1.
   * Wire fields on schemas.ControlParams:
   *   `indi_omega_dot_cutoff_hz`     (ω̇ LPF Hz, default 50.0)
   *   `indi_throw_on_singular_g`     (DAL-B fail-loud, default false)
   *   `indi_moment_max_{roll,pitch,yaw}` (saturation N·m, default {0.5,5,5})
   * Surfaced on Page 3.4's "INDI operator tuning" collapsible
   * panel alongside the existing IndiInspectorPane G-matrix preview.
   */
  indi?: {
    omegaDotCutoffHz?: number;
    throwOnSingularG?: boolean;
    momentMaxRoll?: number;
    momentMaxPitch?: number;
    momentMaxYaw?: number;
  };
  /**
   * J-UI-REACH-PH3.2 — SMC (Sliding-Mode Control) controller operator
   * tuning. NOTE: the SMC GUIDANCE law has separate `smcK`/`smcPhi`
   * scalars on GncSpec.guidance — different surface, do not confuse.
   * The 3×3 Lambda matrix stays design_time (built from aero). Each
   * `undefined` ⇒ C++ canonical default ⇒ bit-exact pre-PH3.2.
   * Wire fields on schemas.ControlParams:
   *   `smc_k_{roll,pitch,yaw}`   (robust gain Vector3, default {5,5,5})
   *   `smc_phi_{roll,pitch,yaw}` (boundary layer Vector3, default {.1,.1,.1})
   *   `smc_eta`                  (linear reaching gain scalar, default 5.0)
   *   `smc_moment_max_{roll,pitch,yaw}` (saturation Vector3, default {.5,5,5})
   * Surfaced on Page 3.4's "SMC operator tuning" collapsible panel
   * (only when `controlBackend === 'sliding-mode-control'`).
   */
  smc?: {
    kRoll?: number;
    kPitch?: number;
    kYaw?: number;
    phiRoll?: number;
    phiPitch?: number;
    phiYaw?: number;
    eta?: number;
    momentMaxRoll?: number;
    momentMaxPitch?: number;
    momentMaxYaw?: number;
  };
  /**
   * J-UI-REACH-PH3.3 — Linear MPC integral attitude trim
   * (J-R7.10.2-INTEGRAL-ARCH-UNIFIED). The standard LMPC with state
   * [δθ, ω] minimises deviation from the origin (not the reference),
   * so SS-attitude-error is ~94% on the canonical pitch plant.
   * Setting `attitudeIntegralGain > 0` enables the integral output
   * correction trim that drives SS → 0 (Maciejowski §3.5 /
   * Camacho-Bordons §4.5).
   *
   * Each `undefined` ⇒ C++ canonical default ⇒ bit-exact pre-PH3.3.
   * Wire fields on schemas.ControlParams (snake_case):
   *   `lmpc_attitude_integral_gain`            (scalar, default 0)
   *   `lmpc_attitude_integral_clamp_{roll,pitch,yaw}` (Vector3, default 1)
   *   `lmpc_attitude_integral_leak_hz`         (scalar, default 0)
   * Surfaced on Page 3.4's "LMPC integral attitude trim" collapsible.
   * The QP-solver knobs (max_iters/eps_pri/eps_dual/rho) are expert
   * (API-only) and NOT on this block — they live as wire fields only.
   */
  lmpc?: {
    attitudeIntegralGain?: number;
    attitudeIntegralClampRoll?: number;
    attitudeIntegralClampPitch?: number;
    attitudeIntegralClampYaw?: number;
    attitudeIntegralLeakHz?: number;
  };
  threeLoop?: {
    kA?: number;
    kQ?: number;
    kD?: number;
    kRoll?: number;
    momentMax?: [number, number, number];
    // J-UI-REACH-PH2.3 — outer accel-loop tuning (Jackson-class).
    // Each undefined ⇒ C++ canonical default ⇒ bit-exact pre-PH2.3.
    // Wire fields on schemas.ControlParams:
    //  `three_loop_t_a`   (lead time constant, default 0.0 ⇒ pure-P)
    //  `three_loop_k_i_a` (integrator gain, default 0.0 ⇒ no integral)
    //  `three_loop_accel_int_clamp` (anti-windup bound, default 1.0 m/s)
    //  `three_loop_q_cmd_max` (rate-command limiter, default 5.0 rad/s)
    //  `three_loop_accel_authority_qbar_coeff` (qbar authority coefficient,
    //   default 0.0 ⇒ disabled)
    //  `three_loop_accel_authority_floor_mps2` (authority floor, default
    //   5.0 m/s²)
    tA?: number;
    kIA?: number;
    accelIntClamp?: number;
    qCmdMax?: number;
    accelAuthorityQbarCoeff?: number;
    accelAuthorityFloorMps2?: number;
  };
  /**
   * LQR state-weight diagonal — length 6 for the canonical `[δθ_roll,
   * δθ_pitch, δθ_yaw, ω_roll, ω_pitch, ω_yaw]` state vector.
   * `null`/undefined ⇒ the C++ canonical default
   * `LqrControllerParams::make_default(dt)` (Q=[2,2,2,1,1,1]). Operator-
   * authored on Page 3.4 (LQR Weights panel, J-UI-REACH-PH1.3); reaches
   * the Python factory verbatim as `lqr_q_diag` and re-solves DARE. Wire
   * contract: when present, MUST be length 6 with strictly positive finite
   * entries (Pydantic `_q_shape` validator enforces the same).
   */
  lqrQDiag?: number[] | null;
  /** LQR control-weight diagonal — length 3 (body moments
   *  `[M_roll, M_pitch, M_yaw]`). `null`/undefined ⇒ C++ default
   *  R=[0.1,0.1,0.1]. Same wire contract as `lqrQDiag`. */
  lqrRDiag?: number[] | null;
  /**
   * J-CTRL-SDRE — SDRE (State-Dependent Riccati Equation) attitude-weight
   * diagonal — length 3 `[δθ_roll, δθ_pitch, δθ_yaw]`. `null`/undefined ⇒
   * C++ default `SdreControllerParams::make_default(dt)` Q_attitude=[10,10,10].
   * Reaches the Python factory verbatim as `sdre_q_attitude`. When present,
   * MUST be length 3 with strictly positive finite entries.
   * NOTE: the factory rolls off the roll channel (Rule #104) — the authored
   * roll entry is overridden to 0 for tactical bodies with no roll authority.
   */
  sdreQAttitude?: number[] | null;
  /** SDRE body-rate-weight diagonal — length 3 `[ω_roll, ω_pitch, ω_yaw]`.
   *  `null`/undefined ⇒ C++ default Q_rate=[1,1,1]. Wire: `sdre_q_rate`. */
  sdreQRate?: number[] | null;
  /** SDRE control-weight diagonal — length 3 (body moments). `null`/undefined
   *  ⇒ C++ default R_control=[1,1,1]. Wire: `sdre_r_control`. */
  sdreRControl?: number[] | null;
  /** SDRE online SD-DARE re-solve toggle (Path B). `null`/undefined/false ⇒
   *  tabulated Path A (mcu-safe). Wire: `sdre_online_solve`. Rejected 422 on
   *  `mcu` boards (Rule #8). */
  sdreOnlineSolve?: boolean | null;
  /** J-SDRE-TERMINAL (2026-07-10) — SDRE per-phase weight schedule toggle.
   *  When true the C++ controller applies the *_terminal weights in the
   *  terminal phase; when false/null the steady-state weights fly across
   *  the whole run. Wire: `sdre_per_phase_weights`. */
  sdrePerPhaseWeights?: boolean | null;
  /** J-SDRE-TERMINAL — terminal-phase Q_attitude diag length 3
   *  `[roll, pitch, yaw]`. `null` ⇒ C++ default [2.5, 2.5, 2.5].
   *  Wire: `sdre_q_attitude_terminal`. */
  sdreQAttitudeTerminal?: number[] | null;
  /** J-SDRE-TERMINAL — terminal-phase Q_rate diag length 3. `null` ⇒ C++
   *  default [0.25, 0.25, 0.25]. Wire: `sdre_q_rate_terminal`. */
  sdreQRateTerminal?: number[] | null;
  /** J-SDRE-TERMINAL — terminal-phase R_control diag length 3. `null` ⇒
   *  C++ default [3, 3, 3]. Wire: `sdre_r_control_terminal`. */
  sdreRControlTerminal?: number[] | null;
  /**
   * J-HINF-MOMENT-MAX (2026-07-10) — H∞ per-axis body-moment saturation
   * [M_roll, M_pitch, M_yaw] (N·m). `null` ⇒ C++ default [0.5, 5, 5].
   * Wire: `h_infinity_moment_max`. Consumed by the factory (applied to
   * both the designed-from-aero path and the LQG/LTR default fallback).
   */
  hInfinityMomentMax?: number[] | null;
}

/**
 * J-FAULT.2.1 (Phase 2, taxonomy B) — actuator fault injection scenarios
 * (Rule #12 adversarial). Operator-authored on the GNC Live Lab Fault
 * panel (Actuators group). Mirror of the Pydantic `ActuatorFaultInjection`
 * (Rule #14 cross-language parity). Backend: `actuator_resolver.build_
 * actuator_fault_config` → C++ `Simulator.set_actuator_fault_config`.
 *
 * NOTE: This interface is declared twice in this file (search for
 * `export interface ActuatorFaultInjection`). TypeScript declaration
 * merging fuses them — both must stay in sync for documentation clarity.
 * The earlier declaration around line 272 carries the primary docs +
 * detailed JSDoc; this one is the AllocationSpec-side mirror.
 */
export interface ActuatorFaultInjection {
  /**
   * B.1 servo_stuck — a single fin servo locks at `jamAngleRad` from
   * `tStartS` onward (R4.4.3 jam_fin mechanism). `finIdx` is 0-based and
   * must be in `[0, 3]` (4 fins). `jamAngleRad` is bounded ±90° (the C++
   * ActuatorModel further clamps to its own delta_max/delta_min). Tests
   * cross-axis allocator compensation + Rule #18 controller robustness to
   * actuator loss.
   */
  servoStuck?: { tStartS: number; finIdx: number; jamAngleRad: number } | null;
  /**
   * B.2 servo_runaway (J-FAULT.2.1B) — single fin drives to ±delta_max
   * (mechanical stop) ignoring commands. `direction ∈ {-1, +1}` picks
   * delta_min/delta_max; 0 is rejected at the Pydantic boundary.
   */
  servoRunaway?: { tStartS: number; finIdx: number; direction: 1 | -1 } | null;
  /**
   * B.3 servo_rate_limited (J-FAULT.2.1C) — single fin's per-tick rate
   * ceiling drops to `rateMaxRadS` from `tStartS` onward. NEW per-fin
   * rate cap mechanism on ActuatorModel (not jam_fin reuse like B.1/B.2).
   * `rateMaxRadS` must be > 0 — a zero cap would freeze the fin (that's
   * servoStuck's job, not rate_limited's).
   */
  servoRateLimited?: {
    tStartS: number;
    finIdx: number;
    rateMaxRadS: number;
  } | null;
  /**
   * B.4 tvc_stuck (J-FAULT.2.2) — TVC nozzle locks at a 2-axis target
   * (pitch + yaw) from `tStartS` onward. DIFFERENT target model (TvcModel
   * stub vs fin ActuatorModel). Runtime dispatch is silent no-op until a
   * TVC archetype lands in the catalog (J-FAULT.2.2.WIDER-SWEEP); the
   * authoring decision still round-trips through the wire + audit log.
   * Both angles bounded ±π/4 rad at the Pydantic boundary.
   */
  tvcStuck?: {
    tStartS: number;
    jamAnglePitchRad: number;
    jamAngleYawRad: number;
  } | null;
  /**
   * B.6 rcs_stuck_open (J-FAULT.2.4) — RCS thruster valve fails open
   * from `tStartS` onward, bleeding gas at `forceN` regardless of
   * commands. DIFFERENT target model (ColdGasRcsModel — flight_optional;
   * runtime dispatch is silent no-op when the host has no RCS attached,
   * which is the case for most catalog rockets today). `forceN` must be
   * > 0 (Pydantic rejects 0 as silent no-op); `thrusterIdx` ∈ [0, 15].
   * REUSES the `ColdGasRcsModel::stick_open(idx, force_N)` mechanism.
   */
  rcsStuckOpen?: {
    tStartS: number;
    thrusterIdx: number;
    forceN: number;
  } | null;
  /**
   * B.7 rcs_failed_off (J-FAULT.2.4) — RCS thruster stops responding to
   * ON commands entirely from `tStartS` onward (failed-closed valve /
   * blown solenoid). Two fields only — the fault IS the absence of
   * thrust. Same nullable-host contract as B.6. Composition note:
   * armed on the SAME `thrusterIdx` as `rcsStuckOpen` makes failed_off
   * WIN (matches real hardware — a blown driver is dead regardless of
   * valve state).
   */
  rcsFailedOff?: { tStartS: number; thrusterIdx: number } | null;
  /**
   * B.5 fin_loss (J-FAULT.2.3) — PERMANENT structural physics: at
   * `tLossS` a single fin physically detaches from the airframe. The
   * CN_α + Cm_q + Cn_r reductions + asymmetric CG shift persist for
   * the rest of the run (NO Monte Carlo release like B.1-B.4 transient
   * injectors). DIFFERENT category: CATEGORY: flight_essential in
   * `core_cpp/src/dynamics/fin_loss.cpp` — the FCS + FDIR must be
   * aware. Routed through `Simulator.set_fin_loss_event` (NOT
   * `ActuatorFaultConfig`). UI shows a "Permanent physics" banner
   * because there is no per-run revert.
   *
   * Bounds: `tLossS` ≥ 0, `finIdx` ∈ [0, 3]. Approximation contract
   * (Rule #34): linear `CN_α' = (num_active / 4) · CN_α` is
   * advisory_only until J-FAULT.2.3.WIDER-SWEEP wires CFD parity.
   */
  finLoss?: { tLossS: number; finIdx: number } | null;
  // J-FAULT.3.4 — Pogo (taxonomy C.6) intentionally NOT placed on
  // ActuatorFaultInjection. It's permanent structural-propulsion
  // physics (sibling of fin_loss in spirit but engine-adjacent, not
  // actuator-adjacent) so it lives on GncDraft.pogoFault + travels to
  // the run-wire as RunRequest.pogoFault via useSimStore.runSim.
  // See the standalone `PogoFault` interface below.
  // J-FAULT.3.0 + J-FAULT.3.1 — Engine faults (C.1 flameout + C.7
  // combustion_instability) intentionally NOT placed on
  // ActuatorFaultInjection either. They target the IPropulsionSource
  // (engine), not the actuator. They live on a sibling
  // `EngineFaultInjection` holder declared below + travel to the
  // run-wire as `RunRequest.engineFaults` via `useSimStore.runSim`.
}

/**
 * J-FAULT.3.0 + J-FAULT.3.1 (Phase 3 founding, taxonomy C, 2026-06-06) —
 * engine / propulsion fault injection scenarios. Sibling of
 * `ActuatorFaultInjection` and `SensorFaultInjection`; lives on
 * `GncDraft.engineFaults` (NOT `AllocationSpec.faults` or
 * `SensorSelectionSpec.faults`) because engine faults target the live
 * `IPropulsionSource`, not the actuator or sensor pipelines.
 *
 * Backend chain: this interface mirrors Pydantic
 * `gnc_config.EngineFaultInjection` → `engine_resolver.build_engine_
 * fault_config` → C++ `EngineFaultConfig` → `Simulator::set_engine_
 * fault_config` → `EngineFaultManager::step` (called BEFORE
 * `propulsion_->evaluate(prop_in)` each tick so Pattern A direct
 * engine mutation — e.g. flameout via `set_burn_terminator_s` — takes
 * effect on the same tick that crosses `t_start_s`).
 *
 * Run-wire mirror: `RunRequest.engineFaults` carries the same shape
 * over POST `/api/runs` (Rule #14). `useSimStore.runSim` maps
 * `gnc.draft.engineFaults` → `runReq.engineFaults`.
 *
 * Phase 3 follow-up sub-sessions add `combustionInstability` (C.7),
 * `thrustAnomaly` (C.2/C.3/C.4), `nozzleBurnThrough` (C.5) here.
 * Today only C.1 `flameout` is wired end-to-end.
 *
 * C.6 Pogo is PERMANENT physics — lives on the standalone `PogoFault`
 * interface below, NOT in this holder (same separation as the B.5
 * `fin_loss` / `ActuatorFaultInjection.finLoss` split).
 */
export interface EngineFaultInjection {
  /**
   * C.1 flameout (J-FAULT.3.1) — engine quits at `tStartS` (motor
   * clock). Forces zero thrust + zero mass flow via the
   * `IPropulsionSource::set_burn_terminator_s` hook (REUSES Rule #23
   * the existing PropulsionModel cutoff path). Tests the controller's
   * response to sudden loss of propulsion authority + FDIR's flameout
   * detection + Rule #17 trajectory metrics under early cutoff.
   *
   * Bounds: `tStartS` ≥ 0 (Pydantic boundary rejects negative + NaN/
   * Inf — Rule #13 mirror). `tStartS = 0` is a legitimate "flameout at
   * ignition" scenario (catastrophic case the operator may want to
   * test).
   */
  flameout?: { tStartS: number } | null;

  /**
   * C.7 combustion_instability (J-FAULT.3.5) — high-frequency
   * chamber-pressure oscillation modulating thrust by
   * `amplitude_pct · sin(2π·frequency_hz·(t-tStartS)) +
   * noise_sigma_pct · η(t)` where η ~ N(0,1) is drawn from the
   * EngineFaultManager's deterministic RNG. Pattern B (scalar
   * multiplier accumulator). Tests autopilot notch filter design +
   * structural-mode observer robustness.
   *
   * Bounds: `tStartS` ≥ 0, `tEndS` ≥ 0 (0 ⇒ persistent),
   * `frequencyHz` ∈ (0, 5000], `amplitudePct` ∈ [0, 0.5],
   * `noiseSigmaPct` ∈ [0, 0.5]. Pydantic boundary rejects NaN/Inf.
   */
  combustionInstability?: {
    tStartS: number;
    tEndS: number;
    frequencyHz: number;
    amplitudePct: number;
    noiseSigmaPct: number;
  } | null;

  /**
   * C.2 under-performance (scale<1) + C.3 over-performance (scale>1)
   * combined (J-FAULT.3.2) — engine thrust + mass flow scaled by a
   * constant factor over [tStartS, tEndS] (tEndS=0 ⇒ persistent).
   * Pattern A (direct engine mutation via
   * `IPropulsionSource::set_thrust_scale_override`). Isp is preserved
   * because both thrust + mass_flow scale by the same factor.
   *
   * Tests the controller's response to graceful thrust drop/surge +
   * Rule #17 trajectory metrics under reduced/elevated propulsion
   * authority + FDIR's performance-anomaly detection.
   *
   * Operator picks the direction via the SCALAR `scale` value:
   *   - scale ∈ (0, 1)  ⇒ C.2 under-performance
   *   - scale == 1.0    ⇒ no-op degenerate
   *   - scale ∈ (1, 5]  ⇒ C.3 over-performance
   *
   * Bounds: `tStartS` ≥ 0, `tEndS` ≥ 0, `scale` ∈ (0, 5]. Pydantic
   * boundary rejects NaN/Inf and inverted windows.
   */
  thrustScale?: {
    tStartS: number;
    tEndS: number;
    scale: number;
  } | null;

  /**
   * C.4 thrust asymmetry (J-FAULT.3.2) — multi-nozzle differential
   * producing a body-frame lateral side-force vector (Y, Z components
   * in Newtons). Pattern C (NEW dispatch — body-frame side-force
   * accumulator via `apply_side_force` on `IEngineFaultInjector`).
   * The autopilot must trim out the resulting moment via fin/TVC/RCS
   * allocation.
   *
   * Most catalog rockets are single-nozzle today, so C.4 is primarily
   * a TEST of the autopilot's trim-out logic + Rule #17 cross-coupling
   * metric. The Simulator-side body-force consumption is OPEN
   * (tracked in `MOCK_DEBT::thrust-asymmetry-simulator-wire-pending`
   * for the J-FAULT.3.2-WIRE-SIMULATOR follow-up). Backend, Pydantic,
   * pybind, and Vue UI are closed end-to-end; only the final
   * Simulator body-force addition is deferred.
   *
   * Bounds: `tStartS` ≥ 0, `tEndS` ≥ 0 (0 ⇒ persistent),
   * `sideForceBodyYN` / `sideForceBodyZN` ∈ [-1e6, +1e6] N.
   * Pydantic boundary rejects NaN/Inf and inverted windows.
   */
  thrustAsymmetry?: {
    tStartS: number;
    tEndS: number;
    sideForceBodyYN: number;
    sideForceBodyZN: number;
  } | null;

  /**
   * C.5 nozzle_burn_through (J-FAULT.3.3) — nozzle erosion / heat
   * soak progressively reduces effective thrust at `ratePerS`
   * fractional loss per second from `tStartS` onward, clamped at
   * 99% cumulative loss. Pattern A (direct engine mutation via
   * `IPropulsionSource::set_isp_degradation_rate`). Both thrust +
   * mass flow scale by `(1 - cumulative_drop)` so the propellant-
   * out-the-throat-at-lower-velocity narrative is preserved (first-
   * order linearisation of nozzle erosion physics — exhaust velocity
   * declines, so the SAME propellant mass exits at lower velocity ⇒
   * less thrust + numerically same Isp because both F and m_dot
   * scale by the same factor).
   *
   * DISTINCT from companion engine faults:
   *   * C.1 `flameout` — instantaneous cutoff at one motor-clock
   *     instant ⇒ thrust + mass_flow drop to zero. C.5 is GRADUAL.
   *   * C.2/C.3 `thrustScale` — constant factor over a window ⇒
   *     thrust steady at the scaled level. C.5 is TIME-VARYING.
   *   * C.7 `combustionInstability` — sinusoidal + noise modulation
   *     in chamber pressure. C.5 is MONOTONIC (strictly accumulating).
   *
   * Tests the controller's response to gradually decaying thrust
   * authority + FDIR's nozzle-erosion detection + Rule #17 trajectory
   * metrics under progressive thrust loss.
   *
   * Bounds: `tStartS` ≥ 0, `ratePerS` ∈ (0, 1.0]. Pydantic boundary
   * rejects NaN/Inf. Approximation contract (Rule #34): linear
   * cumulative drop with 99% clamp is advisory_only until
   * J-FAULT.3.3.WIDER-SWEEP wires CFD/empirical parity — see
   * `docs/system/APPROXIMATION_REGISTRY.yaml::
   * nozzle_burn_through_linear_thrust_loss`.
   */
  nozzleBurnThrough?: {
    tStartS: number;
    ratePerS: number;
  } | null;
}

export interface AllocationSpec {
  backend: AllocationBackend;
  /**
   * Mixer descriptor consumed engine-side. J-GNC.ALLOC-BLENDED-EDITOR
   * (2026-06-04): when `backend === 'blended'` the Vue layer
   * auto-derives this from `blenderQLowPa` + `blenderQHighPa` in the
   * canonical format `q_crossover:q_low=<lo>,q_high=<hi>` (where
   * lo/hi default to 100/1000 when null) so the persist-side
   * `AllocationConfig._blended_needs_mixer` validator is always
   * satisfied without the operator typing the string by hand.
   * Single-channel backends (fins/tvc/rcs) ignore this field.
   */
  mixer: string | null;
  /**
   * Lower dynamic-pressure switching threshold (Pa) for the blended
   * allocator's q-crossover scheduler. Below this q, the blender
   * hands authority to the RCS / cold-gas channel.
   * `null` ⇒ C++ default 100 Pa. Must be strictly less than
   * `blenderQHighPa` (validator at the persist + run-wire boundaries).
   * Mirror of Pydantic `AllocationConfig.blender_q_low_pa` (Rule #14).
   * Consumed only when `backend === 'blended'`.
   */
  blenderQLowPa?: number | null;
  /**
   * Upper dynamic-pressure switching threshold (Pa). Above this q, the
   * blender hands authority to the aerodynamic fin channel.
   * `null` ⇒ C++ default 1000 Pa. Must be strictly greater than
   * `blenderQLowPa`. Mirror of Pydantic
   * `AllocationConfig.blender_q_high_pa` (Rule #14).
   */
  blenderQHighPa?: number | null;
  /**
   * J-FINALLOC-UI (2026-07-10) — FinAllocator dynamic-pressure floor (Pa)
   * below which the fins emit zero deflection. `null` ⇒ C++ default 50 Pa.
   * Consumed when `backend === 'fins' | 'blended'`. Mirror of Pydantic
   * `AllocationParams.fin_q_dyn_floor_pa` (Rule #14).
   */
  finQDynFloorPa?: number | null;
  /**
   * J-FINALLOC-UI — per-fin trim bias [d1, d2, d3, d4] (deg), each in
   * [-30, 30]. `null` ⇒ C++ default {0,0,0,0}. Mirror of Pydantic
   * `AllocationParams.fin_delta_trim_deg` (Rule #14).
   */
  finDeltaTrimDeg?: number[] | null;
  /**
   * J-FINALLOC-UI — per-fin effectiveness multiplier [s1, s2, s3, s4], each
   * in [0, 3]. `null` ⇒ C++ default {1,1,1,1}. Mirror of Pydantic
   * `AllocationParams.fin_delta_scale` (Rule #14).
   */
  finDeltaScale?: number[] | null;
  /**
   * J-TVC-UI (2026-07-10) — TVC gimbal moment arm (m). `null` ⇒ C++
   * default 0.5. Consumed when `backend === 'tvc' | 'blended'`. Mirror of
   * Pydantic `AllocationParams.tvc_l_arm_m` (Rule #14).
   */
  tvcLArmM?: number | null;
  /**
   * J-TVC-UI — TVC gimbal deflection limit (deg, symmetric ±). `null` ⇒
   * C++ default 8°. Mirror of Pydantic `AllocationParams.tvc_gimbal_max_deg`.
   */
  tvcGimbalMaxDeg?: number | null;
  /**
   * J-TVC-UI — TVC thrust floor (N). `null` ⇒ C++ default 50 N. Mirror of
   * Pydantic `AllocationParams.tvc_thrust_floor_n`.
   */
  tvcThrustFloorN?: number | null;
  /**
   * J-RCS-UI (2026-07-10) — RCS moment per thruster at 100% duty (N·m).
   * `null` ⇒ C++ default 5 N·m. Consumed when `backend === 'rcs' |
   * 'blended'`. Mirror of Pydantic `AllocationParams.rcs_moment_per_thruster_nm`.
   */
  rcsMomentPerThrusterNm?: number | null;
  /**
   * J-RCS-UI — RCS moment deadband (N·m). `null` ⇒ C++ default 0.05 N·m.
   * Mirror of Pydantic `AllocationParams.rcs_deadband_nm`.
   */
  rcsDeadbandNm?: number | null;
  /**
   * J-FAULT.2.1 (Phase 2, taxonomy B) — actuator fault injection holder.
   * `null` ⇒ no fault (Rule #20 byte-exact). The GNC Live Lab Fault panel
   * (Actuators group) authors this; `useSimStore.runSim` maps it to the
   * run-wire `RunRequest.actuatorFaults`. Mirror of the Pydantic
   * `AllocationConfig.faults` (Rule #14).
   */
  faults?: ActuatorFaultInjection | null;
}

// ── Seeker (3.3b) ───────────────────────────────────────────────────────────
//
// J-ARCH-SEEKER-MOVE — Seeker design moved from Stage 1.5b (Vehicle) to
// Stage 3.3b (GNC) because the seeker is a guidance subsystem, not a
// physical rocket property. The `seekerEnabled` toggle makes the choice
// explicit: sounding rockets / artillery skip it; tactical missiles
// enable it and author the full SeekerOverrideRequest.
//
// The SeekerOverrideRequest type is imported from @/api/sim — the wire
// contract is unchanged, only the store that owns the data moved.
//
// @req SR-SEE-WIRE-001 SR-SEE-WIRE-002 SR-SEE-WIRE-003

import type { SeekerOverrideRequest, SeekerLosNoiseRequest } from "@/api/sim";
export type { SeekerOverrideRequest, SeekerLosNoiseRequest };

export interface SeekerSpec {
  enabled: boolean;
  config: SeekerOverrideRequest | null;
  /**
   * J-R7.46 (Zarchan Ch.4) — realistic homing-loop LOS-rate noise. `null`
   * ⇒ the closed-loop runner feeds proportional navigation the IDEAL
   * geometric LOS rate (bit-exact deterministic default, Rule #20). When
   * set, the runner replaces it with a noisy seeker measurement so the
   * simulated miss reflects real seeker imperfection. `useSimStore`
   * forwards this verbatim as `RunRequest.seeker_los_noise`. Independent
   * of `enabled` (which gates the post-run SNR/FOV analyser): a PN missile
   * still has a seeker measuring the LOS rate even without that analysis.
   */
  losNoise?: SeekerLosNoiseRequest | null;
}

// ── Actuator subsystems (J-ARCH-TVC-RCS-MOVE) ──────────────────────────────
//
// TVC and RCS toggles + config moved from Page 1.4 (Components) to
// Stage 3 (GNC) because they are control/allocation subsystems, not
// vehicle physical properties. The allocator (Page 3.5) needs to know
// which actuator modes are available to filter its backend list.
//
// RcsConfigUi is imported from components.ts (wire shape unchanged).
//
// @req SR-RCS-WIRE-001 SR-RCS-WIRE-002

import type { RcsConfigUi } from "@/types/components";
export type { RcsConfigUi };

/**
 * J-ACT-MODEL — Simulation fin-servo model (Stage 3.5 GNC).
 *
 * This is the actuator MODEL the simulator integrates every tick (the
 * plant the autopilot is designed against), NOT the real hardware servo
 * picked in Stage 6.0 Components (procurement, post-sim). Mirrors the
 * subset of the canonical `actuator_library.yaml` that the first-order
 * `jihad::dynamics::ActuatorModel` consumes. Degrees on the wire to
 * match the actuator library + hardware.yaml; the server converts to rad.
 *
 * Wire shape mirrors Python `schemas.ActuatorOverride` (Rule #14).
 *
 * @req SR-DSN-ACTUATOR-MODEL-WIRE-001
 */
export type FinServoModelSource = "catalog" | "custom" | "ideal";

export interface FinServoModelSpec {
  /**
   * Provenance / execution mode. Absent only on pre-migration persisted
   * drafts and is interpreted as `custom` without changing their numbers.
   */
  source?: FinServoModelSource;
  /** Stable catalog provenance when source is `catalog`. */
  catalogRef?: string | null;
  /** First-order servo time constant (s). XQ-BLS8145C ≈ 0.031. */
  tauServoS: number;
  /** Max fin deflection (deg, positive). */
  deltaMaxDeg: number;
  /** Min fin deflection (deg, negative). */
  deltaMinDeg: number;
  /** Max slew rate (deg/s). */
  rateMaxDps: number;
}

/**
 * Generic default fin-servo model — bit-exact with the `presets.py`
 * hard-coded fallback (tau=0.025 s, ±15°, 300°/s). An untouched draft
 * therefore reproduces every pre-J-ACT-MODEL trajectory exactly.
 */
export function freshFinServoModel(): FinServoModelSpec {
  return {
    source: "custom",
    catalogRef: null,
    tauServoS: 0.025,
    deltaMaxDeg: 15.0,
    deltaMinDeg: -15.0,
    rateMaxDps: 300.0,
  };
}

export interface ActuatorSubsystems {
  hasTVC: boolean;
  hasRCS: boolean;
  rcsConfig: RcsConfigUi | null;
  /**
   * J-ACT-MODEL — Simulation fin-servo model. `null` (or absent on a
   * pre-J-ACT-MODEL persisted draft) ⇒ the simulator uses its generic
   * default actuator dynamics (bit-exact legacy). `useSimStore` forwards
   * a non-null model as `RunRequest.actuator_override`.
   */
  finServoModel: FinServoModelSpec | null;
}

// ── Aggregate ───────────────────────────────────────────────────────────────

/**
 * J-ATH — speed-hold autothrottle (cruise Mach-hold). Mirror of
 * `py_glue/m13_py/server/schemas.py::AutothrottleParams`. Applies ONLY to
 * air-breathing propulsion (turbofan/turbojet/ramjet/scramjet) — a rocket has
 * no continuous throttle (Rule #18). camelCase here; serialised to snake_case
 * (`{ enabled, target_mach, kp, ki }`) at the `/api/runs` boundary.
 */
export interface AutothrottleSpec {
  enabled: boolean;
  /** Commanded cruise Mach. Subsonic ~0.8 for turbofan/turbojet. */
  targetMach: number;
  kp: number;
  ki: number;
  // J-UI-REACH-PH3.4 — Throttle envelope limits + Mach deadband.
  // Each undefined ⇒ C++ canonical default ⇒ bit-exact pre-PH3.4.
  /** Minimum throttle command floor (∈ [0, 1]). undefined ⇒ 0.0 (engine may be off). */
  throttleMin?: number;
  /** Maximum throttle command ceiling (∈ [0, 1]). undefined ⇒ 1.0 (stoichiometric). */
  throttleMax?: number;
  /**
   * Mach error deadband (|err| < this ⇒ throttle holds, no micro-corrections).
   * **STAGED**: schema is shipped + UI authors it, but `app.py` rejects any
   * non-zero value with HTTP 422 because the C++ runner does not yet honour
   * a deadband (tracked in MOCK_DEBT::simulator-autothrottle-deadband-
   * pending). Default 0.0 ⇒ bit-exact pre-PH3.4 (every err treated).
   */
  deadbandMach?: number;
}

/**
 * J-FAULT.3.4 (Phase 3 sub-section C.6, 2026-06-06) — Pogo longitudinal
 * coupled propellant-structure-combustion oscillation. PERMANENT
 * structural-propulsion physics — sibling of fin_loss (B.5) in spirit
 * but engine-adjacent rather than actuator-adjacent.
 *
 * At `tStartS` the propellant supply line dynamics couple with the
 * structural mode and modulate the thrust scalar by:
 *
 *     thrust_actual = thrust_nominal * (1 + amplitudeFraction
 *                                          * exp(-dampingRatio * ω * dt)
 *                                          * sin(2π * frequencyHz * dt))
 *
 * where `dt = t_now - tOnsetS` (clamped >= 0). NOT routed through
 * `ActuatorFaultConfig` or any `EngineFaultConfig` — this is
 * flight_essential permanent physics in `core_cpp/src/dynamics/
 * pogo_oscillation.cpp` (CATEGORY: flight_essential per Rule #6 — the
 * FCS + FDIR must be aware of the modulation: the autopilot must NOT
 * chase the periodic axial perturbation, and the navigator must
 * interpret the body-X accel oscillation as Pogo, not as a commanded
 * acceleration). Routed through `Simulator.set_pogo_event(PogoFault)`.
 * UI shows a "Permanent physics" banner because there is no per-run
 * revert; Monte Carlo reset clears the event.
 *
 * Bounds (mirror the Pydantic `_FaultPogo` envelope — Rule #14):
 *   * `tOnsetS` ≥ 0
 *   * `frequencyHz` ∈ (0, 100] (above is combustion instability — C.7)
 *   * `amplitudeFraction` ∈ [0, 0.5]
 *   * `dampingRatio` ∈ [0, 1]
 *
 * Approximation contract (Rule #34): closed-form damped sine is
 * `decision_class: advisory_only` until J-FAULT.3.4.WIDER-SWEEP wires
 * the CFD-coupled or Apollo TM-X-1419 (1968) telemetry parity test —
 * see `docs/system/APPROXIMATION_REGISTRY.yaml::
 * pogo_oscillation_simple_sinusoid`.
 */
export interface PogoFault {
  tOnsetS: number;
  frequencyHz: number;
  amplitudeFraction: number;
  dampingRatio: number;
}

/**
 * J-FAULT.4.1 (Phase 4, taxonomy D.1, 2026-06-07) — Recontact tracking
 * permanent post-separation physics. Sibling of `PogoFault` (C.6) and
 * `ActuatorFaultInjection.finLoss` (B.5) in lifecycle (PERMANENT —
 * no per-run revert, no Monte Carlo release) but SEPARATION-ADJACENT
 * rather than actuator- or engine-adjacent, so it lives on
 * `GncDraft.recontactFault` directly (NOT inside any
 * `ActuatorFaultInjection` / `EngineFaultInjection` / future
 * `SeparationFaultInjection` holder — there is no holder framework
 * for separation faults yet; the J-FAULT.5.x sub-sessions land a
 * holder for the D.4-D.7 transient injectors at which point this
 * field can migrate behind it).
 *
 * Backend chain: this interface mirrors Pydantic
 * `gnc_config._FaultRecontactTracking` → Pydantic
 * `RunRequest.recontact_fault` → `recontact_resolver.apply_
 * recontact_to_simulator` → C++ `Simulator.set_recontact_tracking_
 * event` → `SeparatedBodyDynamics.update()` called each tick after
 * the propulsion + aero advance.
 *
 * Rule #41 quantity handoff (separation event → recontact state): the
 * Simulator's `set_recontact_tracking_event` auto-captures the
 * current upper-stage world position + velocity at the schedule time
 * + uses them to seed the separated body's initial state. The
 * operator's authored Δv (3 NED components in m/s) is added to the
 * captured velocity to produce the separated body's initial velocity.
 *
 * Approximation contract (Rule #34): explicit Euler ballistic
 * propagation with constant CD·A is `decision_class: advisory_only`
 * until parity test against a 6-DOF separated-stage propagation
 * (Falcon 9 grasshopper / Atlas-V SRB analysis) lands — see
 * `docs/system/APPROXIMATION_REGISTRY.yaml::
 * recontact_tracking_ballistic_propagation`.
 */
export interface RecontactTrackingFault {
  /** Separation event time (s, ≥ 0). Typically matches the
   *  Simulator's mass-model separation event. */
  tSeparationS: number;
  /** Initial separation Δv NED-X component applied to the LOWER
   *  stage (m/s, ∈ [-20, +20]). Negative = booster pushed backward
   *  relative to upper stage (the typical case for cold staging). */
  initialDeltaVBodyXMS: number;
  /** Initial separation Δv NED-Y component (m/s, ∈ [-20, +20]).
   *  Zero is the typical case for clean coaxial separation. */
  initialDeltaVBodyYMS: number;
  /** Initial separation Δv NED-Z component (m/s, ∈ [-20, +20]).
   *  Zero is the typical case for clean coaxial separation. */
  initialDeltaVBodyZMS: number;
  /** Mass of the SEPARATED body (kg, > 0). Typical: 50-500 kg for
   *  tactical, 1000-50000 kg for space launchers. */
  massKg: number;
  /** CD × reference area (m², ≥ 0). Typical booster CD·A:
   *  0.3-0.8 m² for tactical, 5-20 m² for space launchers. */
  cdAM2: number;
  /** Safety threshold (m, > 0). When the running-minimum distance
   *  falls below this, recontact_warning flips true. Typical: 5 m
   *  for tactical, 50 m for space launchers (Falcon 9 grasshopper
   *  recontact analysis used 50 m as the engineering safety
   *  margin). */
  recontactThresholdM: number;
  /** Maximum tracking duration after tSeparationS (s, > 0).
   *  Typical: 30-60 s — longer than that and the bodies are
   *  kilometres apart, recontact impossible. */
  maxTrackDurationS: number;
}

/**
 * J-FAULT.4.2 (Phase 4, taxonomy D.2, 2026-06-07) — Plume impingement
 * permanent post-separation physics. Sibling of `PogoFault` (C.6) +
 * `RecontactTrackingFault` (D.1) + `ActuatorFaultInjection.finLoss`
 * (B.5) in lifecycle (PERMANENT — no per-run revert, no Monte Carlo
 * release) and SEPARATION-ADJACENT (computes the upper-stage plume's
 * thermal + pressure load on the separated lower-stage booster).
 * Lives on `GncDraft.plumeImpingementFault` directly (same separation
 * -from-holder pattern as `pogoFault` + `recontactFault`).
 *
 * D.1 dependency: the model needs a separated-body position to
 * evaluate the cone geometry. The Simulator wires it from
 * `recontact_tracker_->separated_body_position_m()` when D.1 is
 * armed; otherwise a sentinel non-finite vector is passed and the
 * plume model's update short-circuits (Rule #12 NaN-safe). The
 * model captures intent + survives reset but produces no flux until
 * D.1 is also armed. The wizard's fault panel surfaces this via an
 * info badge ("Requires D.1 recontact tracking active to compute
 * impingement").
 *
 * Backend chain: this interface mirrors Pydantic
 * `gnc_config._FaultPlumeImpingement` → Pydantic
 * `RunRequest.plume_impingement_fault` → `plume_resolver.apply_
 * plume_to_simulator` → C++ `Simulator.set_plume_impingement_event`
 * → `PlumeImpingementModel.update()` called each tick AFTER the
 * D.1 recontact tracker update.
 *
 * Rule #41 quantity handoff: the upper-stage ignition event
 * (`tIgnitionS`) is the establisher; per-tick thermal flux +
 * dynamic pressure + cumulative heat are the commanded quantities
 * consumed by the separated body's thermal accumulator + structural
 * FDIR.
 *
 * Approximation contract (Rule #34): inverse-square law within a
 * constant-half-angle cone is `decision_class: advisory_only` until
 * parity test against Saturn V S-IC retro-rocket plume CFD lands —
 * see `docs/system/APPROXIMATION_REGISTRY.yaml::
 * plume_impingement_inverse_square_cone`.
 */
export interface PlumeImpingementFault {
  /** Upper-stage ignition time (s, ≥ 0) — when the plume begins.
   *  Rule #41 quantity handoff establisher. */
  tIgnitionS: number;
  /** Plume end time (s, ≥ 0). 0 = persist until the separated body
   *  exits the cone naturally (the canonical case for a staging
   *  event); finite values let the operator simulate a bounded
   *  ignition window. When > 0 the server validates
   *  `tEndS >= tIgnitionS` (a window in the past is meaningless). */
  tEndS: number;
  /** Plume cone half-angle (degrees, ∈ (0, 90)). Typical liquid
   *  rocket: 10-20°. Solid grain plumes can be wider (~30°). */
  plumeHalfAngleDeg: number;
  /** Distance from upper-stage CG to nozzle exit plane along body
   *  -X (m, ∈ [0, 50]). Tactical: ~0.5 m; large liquid: ~5-10 m. */
  plumeOriginOffsetM: number;
  /** Reference thermal flux on the plume axis at 1 m distance
   *  (W/m², ∈ (0, 1e7]). The inverse-square law gives q(d) = q₀/d².
   *  Typical: 10 kW/m² (tactical) to 1 MW/m² (Saturn V F-1). */
  thermalFluxAt1mWM2: number;
  /** Reference dynamic pressure on the plume axis at 1 m (Pa, ∈
   *  (0, 1e6]). Same inverse-square decay as the flux. Typical: 100
   *  Pa (small tactical) to 10 kPa (large liquid). */
  dynamicPressureAt1mPa: number;
  /** Exposed area of the separated body's face intercepting the
   *  plume (m², ∈ (0, 100]). Tactical booster forebody: ~0.1 m². */
  boosterExposedAreaM2: number;
  /** Thermal limit (W/m², ∈ (0, 1e8]) of the booster's exposed
   *  surface. When the current flux exceeds this,
   *  thermal_limit_exceeded flips true (the flight-relevant alarm
   *  the FDIR + post-flight reviewer consume). Typical: 200 kW/m²
   *  (mild steel) to 5 MW/m² (carbon-carbon). */
  boosterThermalLimitWM2: number;
}

/**
 * J-FAULT.4.3 (Phase 4, taxonomy D.3, 2026-06-07) — Tumble dynamics
 * permanent post-separation physics. At tStartS the separated body's
 * angular state is seeded from the operator-authored initial angular
 * rate; thereafter the model integrates linear damping (ω_dot =
 * -damping·ω) + Hamilton quaternion kinematics each tick, producing
 * a decaying tumble envelope readable via angular_rate_rad_s +
 * orientation accessors on TumbleModel.
 *
 * SIBLING of RecontactTrackingFault (D.1) + PlumeImpingementFault
 * (D.2) + ActuatorFaultInjection.finLoss (B.5) + GncDraft.pogoFault
 * (C.6) in lifecycle (PERMANENT — no per-run revert, no Monte Carlo
 * release) and SEPARATION-ADJACENT (models the residual angular
 * dynamics after stage cutoff). Routes through
 * gnc.draft.tumbleFault → RunRequest.tumble_fault →
 * Simulator.set_tumble_event (NOT through ActuatorFaultConfig or
 * EngineFaultConfig).
 *
 * The wire shape mirrors Pydantic `_FaultTumble` (Rule #14 cross-
 * language parity): camelCase TypeScript field names map 1:1 to
 * snake_case Pydantic alias names via the alias-conscious binding.
 *
 * Rule #34 approximation: decision_class: advisory_only —
 * see `docs/system/APPROXIMATION_REGISTRY.yaml::
 * tumble_dynamics_rigid_body_decay`. Linear damping + diagonal
 * inertia assumption is a first-order model (25% error budget).
 * Full Euler's equations with cross-product coupling deferred to
 * J-FAULT.4.3.WIDER-SWEEP.
 */
/**
 * J-FAULT.5 (Phase 5 — taxonomy D.4-D.7, 2026-06-07) — separation
 * fault injection wire shape. Mirrors Pydantic `_FaultSeparation`
 * holder + the 4 sub-faults (`_FaultAsymmetricSeparation` +
 * `_FaultBoltFailure` + `_FaultFairingFailure` +
 * `_FaultDropTankFailure`). Routed through
 * `gnc.draft.separationFault` → `runReq.separation_fault` →
 * `Simulator.set_separation_fault_config` (NOT through any actuator /
 * engine fault holder — separation faults are their own injector
 * family per Rule #24 open-closed).
 *
 * All 4 sub-faults are independent + optional — operator can arm
 * any subset on the same run.
 */
export interface AsymmetricSeparationFault {
  /** Activation time (s, ≥ 0) — typically matches the Simulator's
   *  scheduled separation event time. */
  tStartS: number;
  /** Body-frame angular rate kick (rad/s, ∈ [-0.5, 0.5] per axis).
   *  Operator authors the *resulting* angular kick at the first
   *  successful separation after tStartS. The C++ injector adds
   *  these directly to the state vector's omega slot. */
  deltaOmegaBodyXRadS: number;
  deltaOmegaBodyYRadS: number;
  deltaOmegaBodyZRadS: number;
}

export interface BoltFailureFault {
  /** Activation time (s, ≥ 0). Past this time, ANY Cold/Hot/MIRV/
   *  Parallel separation event is suppressed (Fairing + DropTank
   *  pass through — they have their own injectors). */
  tStartS: number;
}

export interface FairingFailureFault {
  /** Activation time (s, ≥ 0). Past this time, ANY Fairing
   *  separation event is suppressed (other modes pass through). */
  tStartS: number;
}

export interface DropTankFailureFault {
  /** Activation time (s, ≥ 0). Past this time, ANY DropTank
   *  separation event is suppressed (other modes pass through). */
  tStartS: number;
  /** J-FAULT.5.WIDER-SWEEP (2026-06-08) — operator-armed lateral
   *  CG asymmetry. When null/omitted the failure is mass-only
   *  (bit-exact pre-WIDER-SWEEP). When present, the offsets are
   *  applied ONE-SHOT via `MassPropertiesModel::shift_cg(0, y, z)`
   *  on the first suppression event — the FCS sees a constant
   *  rolling moment + Y-axis CG offset for the rest of the
   *  trajectory. Rule #34 advisory_only (operator-authored). */
  geometryOverride?: DropTankFailureGeometryOverride | null;
}

/** J-FAULT.5.WIDER-SWEEP (2026-06-08) — lateral CG offset that the
 *  FAILED-RELEASE drop-tank introduces on the airframe.
 *
 *  Body-frame convention (matches `MassPropertiesModel::shift_cg`):
 *    +Y = right side (operator's view from tail)
 *    +Z = downward (body-fixed)
 *
 *  Realistic envelope ±2.0 m:
 *    * Tactical drop-tanks (AIM-7 class):     0.1-0.5 m
 *    * Cruise/AGM-86 wingtip pods:            0.5-1.0 m
 *    * Strategic outboard pylons (B-52):      up to 1.5 m
 */
export interface DropTankFailureGeometryOverride {
  /** Body-Y lateral CG offset (m, ±2.0 envelope). +Y = right side. */
  cgOffsetYM: number;
  /** Body-Z vertical CG offset (m, ±2.0 envelope). +Z = down.
   *  Rare for drop-tanks (typically side-mounted); defaults to 0. */
  cgOffsetZM: number;
}

/**
 * Holder bundling the 4 separation faults. All fields independent +
 * optional. Wire field name on RunRequest is `separation_fault`
 * (snake_case); this TypeScript interface uses camelCase per the
 * project convention; the alias-conscious binding maps both.
 */
export interface SeparationFault {
  asymmetric: AsymmetricSeparationFault | null;
  boltFailure: BoltFailureFault | null;
  fairingFailure: FairingFailureFault | null;
  dropTankFailure: DropTankFailureFault | null;
}

// ────────────────────────────────────────────────────────────────────
// J-FAULT.9 — Phase 9: FCS Computer Fault types (taxonomy H.1-H.4)
// Memory ECC error was removed permanently 2026-06-19 (host sim cannot model STM32H7 ECC)
// Rule #14 schema parity ↔ Python `_FaultFcs` + `_FaultWatchdogTimeout`
// + `_FaultMathNan` + `_FaultStackOverflow` + `_FaultWcetViolation`.
// ────────────────────────────────────────────────────────────────────

/** H.1 watchdog_timeout — hardware watchdog asserts FCS reset.
 * `tStartS` ≥ 0 = reset onset; `recoveryDelayS` ∈ [0.01, 5.0] is the
 * window during which autopilot output is held at zero (IWDG reset +
 * RTOS boot + EKF warm-up). */
export interface WatchdogTimeoutFault {
  tStartS: number;
  recoveryDelayS: number;
}

/** H.2 math_nan — NaN injection into a chosen SimSnapshot field.
 * `target` picks which downstream Rule #12 sanitisation barrier is
 * tested. Default `'velocity'` matches the most common EKF gate path. */
export interface MathNanFault {
  tStartS: number;
  target: "position" | "velocity" | "attitude" | "angularRate";
}

/** H.3 stack_overflow — RTOS task kill. `target` picks the affected
 * subsystem; `recoveryTicks` ∈ [1, 1000] is the freeze duration before
 * re-initialisation. */
export interface StackOverflowFault {
  tStartS: number;
  target: "navigation" | "guidance" | "control" | "allocator";
  recoveryTicks: number;
}

/** H.4 wcet_violation — tick exceeds WCET budget. `delayFactor` ∈
 * [1.1, 10.0] is the dt multiplier; `affectedTicks` ∈ [1, 100] is the
 * window. `mode='stretch'` perturbs dt only; `'skip'` also zeroes the
 * controller output for one tick. */
export interface WcetViolationFault {
  tStartS: number;
  delayFactor: number;
  affectedTicks: number;
  mode: "stretch" | "skip";
}

/** Holder for the 4 operator-armable FCS faults (sibling of
 * `EngineFaultInjection` + `SeparationFault`). Lives on
 * `GncDraft.fcsFault`; useSimStore maps it to `RunRequest.fcs_fault`
 * (Rule #14 wire mirror of Pydantic `RunRequest.fcs_fault` ↔
 * `_FaultFcs`). null ⇒ no fault armed ⇒ Simulator never attaches the
 * manager (Rule #20 byte-exact). Memory ECC error removed 2026-06-19. */
export interface FcsFault {
  watchdogTimeout: WatchdogTimeoutFault | null;
  mathNan: MathNanFault | null;
  stackOverflow: StackOverflowFault | null;
  wcetViolation: WcetViolationFault | null;
}

// ── J-FAULT.7 (Phase 7, 2026-06-07) — Communications fault types ─────
//
// Mirror of the C++ side under `core_cpp/include/jihad/sim/fault_
// injection/comms_faults/`. The 5 fault PODs land on `GncDraft.
// commsFault` (a `CommsFault | null` holder); useSimStore maps it to
// `RunRequest.comms_fault` (Rule #14 wire mirror of Pydantic `_Fault
// Comms`). null ⇒ no fault armed ⇒ Simulator never attaches the
// CommsFaultManager (Rule #20 byte-exact).
//
// HONEST SCOPE (Rule #36): callsite wiring (actual CAN drop / UART
// frame mangle / WS suppression / EKF GPS-skip / nav delta addition)
// is wider sweep — MOCK_DEBT::comms-* entries. Today the manager
// exposes observable behaviour via flags + counters only.

/** F.1 can_bus_drop — CAN bus packet loss for the [tStartS, tEndS]
 *  window. `busId` ∈ [0, 4] picks the FDCAN peripheral. */
export interface CanBusDropFault {
  tStartS: number;
  tEndS: number;
  busId: number;
}

/** F.2 uart_corruption — probabilistic UART bit-flip events on a
 *  chosen UART id during the window. `corruptionProb` ∈ [0, 1] is the
 *  per-tick firing probability; the C++ manager owns the RNG. */
export interface UartCorruptionFault {
  tStartS: number;
  tEndS: number;
  uartId: number;
  corruptionProb: number;
}

/** F.3 telemetry_loss — ground-link downlink packet loss for a window
 *  on a chosen channel. */
export interface TelemetryLossFault {
  tStartS: number;
  tEndS: number;
  channel: "rest" | "ws" | "both";
}

/** F.4 gps_spoofing — GPS coordinates perturbed by an NED-frame offset
 *  derived from lat/lon/alt deltas. The C++ injector uses a WGS-84
 *  equator approximation (Rule #34 documented ±0.5% lat error). */
export interface GpsSpoofingFault {
  tStartS: number;
  tEndS: number;
  deltaLatDeg: number;
  deltaLonDeg: number;
  deltaAltM: number;
}

/** F.5 gps_jamming — GPS signal-blocking. Binary threshold today
 *  (`jammingStrength` ≥ 0.5 ⇒ jammed); progressive degradation is
 *  reserved for the wider sweep. */
export interface GpsJammingFault {
  tStartS: number;
  tEndS: number;
  jammingStrength: number;
}

/** Holder for the 5 operator-armable communications faults (sibling of
 *  `FcsFault` + `EngineFaultInjection` + `SeparationFault`). Lives on
 *  `GncDraft.commsFault`; useSimStore maps it to
 *  `RunRequest.comms_fault` (Rule #14 wire mirror). */
export interface CommsFault {
  canBusDrop: CanBusDropFault | null;
  uartCorruption: UartCorruptionFault | null;
  telemetryLoss: TelemetryLossFault | null;
  gpsSpoofing: GpsSpoofingFault | null;
  gpsJamming: GpsJammingFault | null;
}

// ── J-FAULT.8 (Phase 8, 2026-06-07) — Power fault types ──────────────
//
// Mirror of the C++ side under `core_cpp/include/jihad/sim/fault_
// injection/power_faults/`. Lives on `GncDraft.powerFault`; useSimStore
// maps it to `RunRequest.power_fault` (Rule #14 wire mirror of Pydantic
// `_FaultPower`). null ⇒ no fault armed ⇒ Simulator never attaches the
// PowerFaultManager (Rule #20 byte-exact). Zero RNG by design.
//
// HONEST SCOPE (Rule #36): the wider-sweep SimInaSource HAL hook that
// feeds the FCS brownout monitor is deferred — MOCK_DEBT::power-fault-
// fcs-brownout-wire-pending. The perturbed voltage is observable via
// the manager's `bus_voltage_V` + `is_brownout` accessors only.

/** G.1 battery_sag — linear LiPo discharge from vStartV to vEndV over
 *  [tStartS, tEndS]. `cellsFailed` ∈ [0, 4] subsumes the original
 *  battery_cell_failure scenario via a per-cell ~4.2 V reduction. */
export interface BatterySagFault {
  tStartS: number;
  tEndS: number;
  vStartV: number;
  vEndV: number;
  cellsFailed: number;
}

/** G.2 bus_undervoltage — power bus voltage forced to `vBrownoutV` for
 *  the window. Tests FCS brownout detection. */
export interface BusUndervoltageFault {
  tStartS: number;
  tEndS: number;
  vBrownoutV: number;
}

/** G.3 power_surge — transient over-voltage spike. `durationS` ∈
 *  [0.001, 1.0] (1 ms to 1 s); `surgeMagnitudeV` ∈ [0, 20] V (additive
 *  on top of the post-G.1/G.2 bus voltage). */
export interface PowerSurgeFault {
  tStartS: number;
  durationS: number;
  surgeMagnitudeV: number;
}

/** Holder for the 3 operator-armable power faults. Lives on
 *  `GncDraft.powerFault`; useSimStore maps it to `RunRequest.power_
 *  fault` (Rule #14 wire mirror). */
export interface PowerFault {
  batterySag: BatterySagFault | null;
  busUndervoltage: BusUndervoltageFault | null;
  powerSurge: PowerSurgeFault | null;
}

// ── J-FAULT.10 (Phase 10, 2026-06-07) — Environment fault types ──────
//
// Mirror of the C++ side under `core_cpp/include/jihad/sim/fault_
// injection/environment_faults/`. Lives on `GncDraft.environmentFault`;
// useSimStore maps it to `RunRequest.environment_fault` (Rule #14 wire
// mirror of Pydantic `_FaultEnvironment`). null ⇒ no fault armed ⇒
// Simulator never attaches the EnvironmentFaultManager (Rule #20
// byte-exact). Zero RNG by design.
//
// HONEST SCOPE (Rule #36): the manager exposes `wind_perturbation_ned`
// + `density_multiplier` + `is_sensor_jammed` + `solar_severity`
// accessors. Callsite wiring (aero wind input + atmo density lookup +
// sensor noise + GPS skip + mag noise + ECC rate) is wider sweep —
// MOCK_DEBT::env-fault-* entries (6 entries).

/** I.1 wind_gust — additive NED-frame wind step at tStartS for
 *  durationS. Typical max-Q gust 3-10 s, magnitude 10-30 m/s. */
export interface WindGustFault {
  tStartS: number;
  durationS: number;
  gustNorthMps: number;
  gustEastMps: number;
  gustDownMps: number;
}

/** I.2 thermal_layer — density step above transitionAltitudeM during
 *  the window. densityMultiplier < 1.0 = drop (typical inversion),
 *  > 1.0 = doubling (catastrophic). */
export interface ThermalLayerFault {
  tStartS: number;
  durationS: number;
  transitionAltitudeM: number;
  densityMultiplier: number;
}

/** I.3 emi_interference — broadband noise floor on a chosen sensor
 *  channel for [tStartS, tEndS]. noiseFloorDB ∈ [0, 120]. */
export interface EmiInterferenceFault {
  tStartS: number;
  tEndS: number;
  channel: "imu" | "gps" | "mag" | "baro" | "pitot" | "all";
  noiseFloorDB: number;
}

/** I.4 solar_flare — sustained X-class storm event. severity ∈ [0, 1]
 *  (0 = quiet, 1 = X-class peak). durationS typical 10-60 min for real
 *  flares, but envelope allows 1s-2hrs. */
export interface SolarFlareFault {
  tStartS: number;
  durationS: number;
  severity: number;
}

/** Holder for the 4 operator-armable environment faults. Lives on
 *  `GncDraft.environmentFault`; useSimStore maps it to
 *  `RunRequest.environment_fault` (Rule #14 wire mirror). */
export interface EnvironmentFault {
  windGust: WindGustFault | null;
  thermalLayer: ThermalLayerFault | null;
  emiInterference: EmiInterferenceFault | null;
  solarFlare: SolarFlareFault | null;
}

export interface TumbleFault {
  /** Tumble onset time (s, ≥ 0). Typically matches the Simulator's
   *  mass-model separation event tick. Rule #41 quantity handoff
   *  establisher. */
  tStartS: number;
  /** Initial body-frame angular rate (rad/s, ∈ [-50, 50] per
   *  component) at onset. Operator authors based on residual
   *  gimbal/RCS torque before stage cutoff. Typical magnitude:
   *  0.1-10 rad/s for tactical classes. */
  initialAngularRateBodyXRadS: number;
  initialAngularRateBodyYRadS: number;
  initialAngularRateBodyZRadS: number;
  /** Linear aerodynamic damping coefficient (1/s, ∈ (0, 10]).
   *  Drives the exponential decay envelope: ω(t) = ω₀ · exp(-damping·t).
   *  Typical: 0.1-1.0/s. */
  aeroDampingCoeffPerS: number;
  /** Separated body mass (kg, ∈ (0, 1e6]). Kept for wire-shape
   *  consistency with D.1 RecontactTrackingFault; not currently used
   *  by the tumble integration. */
  massKg: number;
  /** Diagonal inertia tensor components (kg·m², each ∈ (0, 1e6]).
   *  Cross-product inertia (Ixy/Ixz/Iyz) OUT OF SCOPE per Rule #34
   *  contract — the model assumes diagonal inertia. */
  inertiaDiagXxKgm2: number;
  inertiaDiagYyKgm2: number;
  inertiaDiagZzKgm2: number;
}

export interface GuidanceReferenceRuntimeAcceptance {
  schema: "jih-m13-guidance-reference-runtime-acceptance.v1";
  runtimeStatus: "accepted";
  verificationScope: "software_sil";
  hardwareValidationStatus: "hil_deferred";
}

export interface GuidanceReferencePackageBinding {
  schema: "jih-m13-guidance-reference-package-binding.v1";
  rocketId: string;
  caseId: string;
  artifactSha256: string;
  /** Catalog/oracle artifact used to measure the generated candidate. */
  sourceArtifactSha256?: string;
  /** Exact Mission Page 2.9 solve request bound at explicit adoption. */
  missionSolveRequestSha256?: string;
  /** Current project-scope acceptance; absent only on migrated bindings. */
  runtimeAcceptance?: GuidanceReferenceRuntimeAcceptance;
  readyForGuidanceReplay: boolean;
  readyForControlTuningReference: boolean;
  appliedComponents: string[];
  missingComponents: string[];
}

// J-FRG-CLOSED-LOOP-BACKEND-PARITY (Phase 3, Rule #73/#89) — execution-derived
// Fused Reserve identity echoed on the run result. Field names mirror the
// Pydantic `RunResponse.frg_execution` wire 1:1 (snake_case). The `executed_*`
// / `has_fin_cmd_direct` fields are proven from the C++ runner trace, and
// `core_*` are read back from the executed FusedGnc instance — NOT the request.
// The UI renders these read-only (Rule #57: no browser re-computation).
export interface FrgExecution {
  requested_mode: string;
  executed_mode: string;
  topology: string;
  authority_owner: string;
  has_fin_cmd_direct: boolean;
  direct_fin_sample_count: number;
  gnc_sample_count: number;
  verified_from_trace: boolean;
  frg_config_hash: string;
  reference_package_artifact_sha256?: string | null;
  core_name?: string | null;
  core_output_domain?: string | null;
  core_output_composition?: string | null;
  core_contract_verified: boolean;
}

// J-FRG (Fused Reserve GNC, PLANS/FUSED_RESERVE_GNC/) — the GNC execution
// mode. 'separated' (default) = the pluggable guidance + autopilot + allocator
// chain. 'fused-reserve' = the opt-in MERGED v4-clone core (direct-fin). The UI
// picker lives in GncModeCard.vue (Stage 3.3). Mirrors Pydantic
// `RunRequest.gnc_mode` (Rule #14) — the wire value is snake-case
// 'fused_reserve'; the mapping happens in useSimStore.
export type GncMode = "separated" | "fused-reserve";

// J-FRG — Inline control overrides plus the active mission's adopted
// tetac/psic/zm package. Only control policy may override catalog values;
// mission tables have no catalog fallback.
export interface FrgPhaseGainsDraft {
  form: "q_rational" | "q_norm_scalar" | "none";
  // Rational form:
  k_att_num?: number[];
  k_att_den?: number[];
  k_rate_num?: number[];
  k_rate_den?: number[];
  k_int_num?: number[];
  k_int_den?: number[];
  k_roll_num?: number[];
  k_roll_den?: number[];
  k_att_yaw_num?: number[];
  k_att_yaw_den?: number[];
  k_rate_yaw_num?: number[];
  k_rate_yaw_den?: number[];
  k_int_yaw_num?: number[];
  k_int_yaw_den?: number[];
  k_inner_pitch_num?: number[];
  k_inner_pitch_den?: number[];
  k_inner_yaw_num?: number[];
  k_inner_yaw_den?: number[];
  k_roll_att_num?: number[];
  k_roll_att_den?: number[];
  k_roll_int_num?: number[];
  k_roll_int_den?: number[];
  gain_surfaces?: Partial<
    Record<
      | "k_att"
      | "k_rate"
      | "k_int"
      | "k_roll"
      | "k_att_yaw"
      | "k_rate_yaw"
      | "k_int_yaw"
      | "k_inner_pitch"
      | "k_inner_yaw"
      | "k_roll_att"
      | "k_roll_int",
      {
        mach_axis: number[];
        altitude_axis_m: number[];
        values: number[];
        /** Finite non-zero multiplier applied after 2D interpolation. */
        output_scale?: number;
      }
    >
  >;
  /** Post-evaluation |K| limits; omitted channels are unbounded. */
  gain_max_abs?: Partial<
    Record<
      | "k_att"
      | "k_rate"
      | "k_int"
      | "k_roll"
      | "k_att_yaw"
      | "k_rate_yaw"
      | "k_int_yaw"
      | "k_inner_pitch"
      | "k_inner_yaw"
      | "k_roll_att"
      | "k_roll_int",
      number
    >
  >;
  // Scalar form:
  k_att?: number;
  k_rate?: number;
  k_int?: number;
  k_roll?: number;
  q_floor_pa: number;
  q_min_pa?: number;
  q_max_pa?: number;
  transition_blend_s?: number;
  /** Causal clock used to measure transition progress at regime entry. */
  transition_time_origin?: "regime_entry" | "previous_sample_boundary";
  /** Selective legacy transition seed; omitted channels apply immediately. */
  transition_from_explicit?: Partial<
    Record<
      | "k_att"
      | "k_rate"
      | "k_int"
      | "k_roll"
      | "k_att_yaw"
      | "k_rate_yaw"
      | "k_int_yaw"
      | "k_inner_pitch"
      | "k_inner_yaw"
      | "k_roll_att"
      | "k_roll_int",
      number
    >
  >;
  /**
   * Maximum fraction of the previous-to-destination transition reached by
   * each selected channel. Omitted channels enter immediately when this map
   * is present; the partial blend remains capped after the duration.
   */
  transition_blend_max_fraction?: Partial<
    Record<
      | "k_att"
      | "k_rate"
      | "k_int"
      | "k_roll"
      | "k_att_yaw"
      | "k_rate_yaw"
      | "k_int_yaw"
      | "k_inner_pitch"
      | "k_inner_yaw"
      | "k_roll_att"
      | "k_roll_int",
      number
    >
  >;
  /**
   * Seed this channel's transition from a scaled channel captured at the
   * preceding causal edge. The live destination expression remains the ramp
   * target, so q-band changes may select a different scale without a new edge.
   */
  transition_from_previous_edge_source?: Partial<
    Record<
      | "k_att"
      | "k_rate"
      | "k_int"
      | "k_roll"
      | "k_att_yaw"
      | "k_rate_yaw"
      | "k_int_yaw"
      | "k_inner_pitch"
      | "k_inner_yaw"
      | "k_roll_att"
      | "k_roll_int",
      {
        source_channel:
          | "k_att"
          | "k_rate"
          | "k_int"
          | "k_roll"
          | "k_att_yaw"
          | "k_rate_yaw"
          | "k_int_yaw"
          | "k_inner_pitch"
          | "k_inner_yaw"
          | "k_roll_att"
          | "k_roll_int";
        scale: number;
      }
    >
  >;
  /**
   * Capture the previously resolved channel at a pressure-regime/phase edge,
   * multiply by this scale, and hold the result for the destination regime.
   * This is an immediate causal latch, not a q-scheduled value or ramp seed.
   */
  regime_entry_latched_scale?: Partial<
    Record<
      | "k_att"
      | "k_rate"
      | "k_int"
      | "k_roll"
      | "k_att_yaw"
      | "k_rate_yaw"
      | "k_int_yaw"
      | "k_inner_pitch"
      | "k_inner_yaw"
      | "k_roll_att"
      | "k_roll_int",
      number
    >
  >;
  /**
   * Capture a different source channel from the previously resolved page and
   * hold source×scale as this destination channel for the new regime.
   */
  regime_entry_latched_from?: Partial<
    Record<
      | "k_att"
      | "k_rate"
      | "k_int"
      | "k_roll"
      | "k_att_yaw"
      | "k_rate_yaw"
      | "k_int_yaw"
      | "k_inner_pitch"
      | "k_inner_yaw"
      | "k_roll_att"
      | "k_roll_int",
      {
        source_channel:
          | "k_att"
          | "k_rate"
          | "k_int"
          | "k_roll"
          | "k_att_yaw"
          | "k_rate_yaw"
          | "k_int_yaw"
          | "k_inner_pitch"
          | "k_inner_yaw"
          | "k_roll_att"
          | "k_roll_int";
        scale: number;
        /**
         * Keep a snapshot taken at an EARLIER causal edge instead of
         * re-capturing at this one.
         *
         * Raj freezes `K_p_integ_acc11` while still in Boost-1 pre-peak
         * (PILOT.CPP:317) and then re-scales that same value in Boost-1
         * post-peak (×0.5) and across Boost-2 (×1.205 / ×2.905). Re-capturing
         * at the Boost-2 edge would square the ×0.5.
         */
        retain_previous_snapshot?: boolean;
      }
    >
  >;
}

export type FrgPressureRegime =
  | "nominal"
  | "pre_peak_low_q"
  | "pre_peak_high_q"
  | "post_peak"
  | "terminal_rising_q"
  | "terminal_falling_q";

export interface FrgProfileRateFilterDraft extends FrgRateFilterDraft {
  kind: "ema" | "passthrough" | "lead_second_order";
  initial_state: "first_sample" | "zero_state";
  lead_state_feedback: number;
  lead_output_prev: number;
  lead_output_raw: number;
}

export interface FrgControlFrameDraft {
  rate_axis_convention: "body_y_pitch_body_z_yaw" | "legacy_wz_pitch_wy_yaw";
  yaw_command_axis_convention:
    | "canonical_frd_positive_yaw_right"
    | "legacy_fur_positive_yaw_left";
  angular_rate_reference: "launch_fixed_local" | "body_relative_inertial";
  roll_attitude_reference: "launch_fixed_local" | "launch_inertial";
  pitch_rate_feedback: "body_rate" | "alpha_dot_gravity_compensated";
  rotate_rates_by_bank: boolean;
  rotate_output_by_bank: boolean;
}

export interface FrgInnerRateIntegratorDraft {
  enabled: boolean;
  /**
   * Per-axis gates, because v4 gates the two inner-rate loops independently:
   * the yaw loop runs in boost and terminal (PILOT.CPP:929) while the pitch
   * loop is terminal-only (PILOT.CPP:1016, zeroed for s_s 3 and 5). Absent
   * means enabled, so an existing single-flag draft is unchanged.
   */
  pitch_enabled?: boolean;
  yaw_enabled?: boolean;
  pitch_limit_bias_rad: number;
  pitch_limit_slope_rad_per_pa: number;
  yaw_limit_bias_rad: number;
  yaw_limit_slope_rad_per_pa: number;
}

export interface FrgControlPhaseProfileDraft {
  rate_filter: FrgProfileRateFilterDraft;
  frame: FrgControlFrameDraft;
  inner_rate_integrator: FrgInnerRateIntegratorDraft;
  roll_loop: FrgRollLoopDraft;
  accel_feedback: FrgAccelFeedbackDraft;
}

export type FrgActuatorModelDraft =
  | {
      kind: "first_order";
      tau_servo_s: number;
      delta_max_deg: number;
      delta_min_deg: number;
      rate_max_dps: number;
    }
  | {
      kind: "second_order_delay";
      natural_frequency_rad_s: number;
      damping_ratio: number;
      rate_max_dps: number;
      hard_stop_max_deg: number;
      hard_stop_min_deg: number;
      hard_stop_enabled: boolean;
      delay_steps: number;
      terminal_delay_steps: number;
      delay_buffer_size: number;
      rate_limit_mode: "velocity_state" | "position_derivative";
      integration_mode:
        | "zero_order_hold_per_update"
        | "legacy_gill_output_phase_fifo";
    };

export interface FrgOutputAllocationDraft {
  channel_budget_deg: number;
  minimum_yaw_deg: number;
  minimum_pitch_deg: number;
  minimum_roll_deg: number;
  fin_limit_deg: number;
  terminal_fin_limit_deg: number;
  terminal_fin_limit_qbar_pa: number;
  zero_pitch_yaw_in_ballistic: boolean;
  boost_alpha_roll_guard_enabled: boolean;
  boost_alpha_guard_start_s: number;
  boost_alpha_guard_qbar_pa: number;
  boost_alpha_trip_deg: number;
  boost_alpha_roll_limit_deg: number;
}

export interface FrgCausalControlProfileDraft {
  schema_version: 1;
  enabled: boolean;
  launch_gate: {
    distance_metric: "planar_distance" | "firing_frame_longitudinal";
    blend_gains_from_neutral_on_release: boolean;
    max_hold_time_s: number;
    max_hold_downrange_m: number;
  };
  pressure_tracking: {
    coordinate_semantics:
      | "physical_dynamic_pressure"
      | "recovered_v4_controller_coordinate";
    q_floor_pa: number;
    boost1_q_floor_pa: number;
    boost_low_q_threshold_pa: number;
    boost_falling_confirm_samples: number;
    terminal_falling_confirm_samples: number;
  };
  /**
   * Coordinate the `gain_surfaces` Mach axes are authored in.
   *
   * Absent means physical Mach, so omitting it preserves existing behaviour.
   * Raj v4 does not model Mach (PILOT.CPP:194 indexes by `Vm_t / 330`), and
   * its `Mach_table` is copied verbatim into the axes, so the two readings
   * select different table cells from identical numbers.
   */
  surface_mach_coordinate?: {
    semantics: "physical_mach" | "recovered_v4_fixed_reference_speed";
    reference_speed_mps: number;
  };
  actuator_model?: FrgActuatorModelDraft;
  output_allocation?: FrgOutputAllocationDraft;
  phases: Record<string, FrgControlPhaseProfileDraft>;
  regime_gains: Partial<
    Record<string, Partial<Record<FrgPressureRegime, FrgPhaseGainsDraft[]>>>
  >;
}

export interface FrgTerminalLimitCurveDraft {
  num: number[];
  den: number[];
}

export interface FrgTerminalEnvelopeBandDraft {
  q_min_pa: number;
  q_max_pa: number;
  bias_limit_g: FrgTerminalLimitCurveDraft;
  pitch_limit_g: FrgTerminalLimitCurveDraft;
  yaw_limit_g: FrgTerminalLimitCurveDraft;
}

export interface FrgTerminalCommandEnvelopeDraft {
  q_floor_pa: number;
  rising_q: FrgTerminalEnvelopeBandDraft[];
  falling_q: FrgTerminalEnvelopeBandDraft[];
}

export interface FrgTerminalDraft {
  N?: number;
  impact_angle_deg?: number;
  tau_pn_s?: number;
  accel_limit_g?: number;
  yaw_law?: "proportional_navigation" | "los_rate";
  yaw_los_rate_gain?: number;
  yaw_command_sign?: -1 | 1;
  yaw_accel_limit_g?: number;
  vertical_range_floor_m?: number;
  horizontal_range_floor_m?: number;
  pitch_axis?: "unsigned_horizontal_magnitude" | "launch_to_target_axis";
  pitch_gate?: "none" | "target_ahead_and_not_above";
  yaw_gate?: "none" | "positive_target_axis_velocity";
  gravity_compensation?: "flight_path_cosine" | "body_attitude_projection";
  command_envelope?: FrgTerminalCommandEnvelopeDraft;
  engagement_ramp_s?: number;
}

// J-FRG velocity-loss boost trim (v4 theta_p/psi_p). A guidance-level loft/
// bearing correction latched at Boost2 entry from the speed deficit vs the
// burnout-speed reference. Neutral (burnout_speed_mps=0, lateral_ref=0) ⇒
// pure table tracking. Mirrors Pydantic FrgBoostVelocityTrimWire (Rule #14).
export interface FrgBoostVelocityTrimDraft {
  burnout_speed_mps: number;
  kv: number;
  lateral_ref_speed_mps: number;
  k_lateral: number;
  reference_pitch_deg: number;
  pitch_ramp_s: number;
  shaping_model: "simple_linear" | "legacy_raj_v4";
  guided_mode: boolean;
  trajectory_raise_enabled: boolean;
  hgv_mode: boolean;
}

// J-FRG v4 M_stage() phase-machine thresholds (GUIDANCE.cpp:97). When active
// (t_boost1_end_s>0 and t_sustain_end_s>t_boost1_end_s) the reserve core
// computes its SixPhase from its OWN v4 M_stage clone (time + plant q̄ +
// vertical velocity) instead of the primary FlightPhase estimator — so the v4
// s_s==2 sustain window (which gates theta_p/psi_p + the Boost2 pages) is
// reachable on any airframe. Inactive ⇒ primary FlightPhase mapping (Rule #20).
// Mirrors Pydantic FrgStageMachineWire (Rule #14).
export interface FrgStageMachineDraft {
  t_boost1_end_s: number;
  t_sustain_end_s: number;
  terminal_qbar_pa: number;
  atmos_floor_qbar_pa: number;
  guid_start_s: number;
  midcourse_entry_command_ramp_s: number;
  pressure_sample_boundary:
    | "current_scheduler_tick"
    | "previous_scheduler_tick";
  actuator_phase_boundary:
    | "current_controller_tick"
    | "previous_controller_tick";
}

// J-FRG midcourse trajectory-shaping correction (v4 Gama_correction,
// GUIDANCE.cpp:265). An LQR-style flight-path-angle correction
// Δγ = -(L_v·δv + L_x·δx + L_y·δy)/L_gama ADDED to the coast
// (MidcourseAsc/Ballistic/DescentLowQ) pitch command from the trajectory-
// tracking error vs a nominal reference, clamped to ±clamp_rad, ramped in over
// ramp_s, active only while decelerating. Neutral (L_gama ≤ 0 or empty
// reference) ⇒ Δγ = 0 (bit-identical off). Mirrors Pydantic
// FrgGamaCorrectionWire (Rule #14).
//
// HONESTY (Rule #36): v4 DEFINED but NEVER CALLED this — a NEW opt-in
// capability that must be MEASURED, not a restored v4 behaviour.
export interface FrgGamaReferenceDraft {
  time_s: number[];
  downrange_m: number[];
  altitude_m: number[];
  speed_mps: number[];
}

export interface FrgGamaCorrectionDraft {
  L_x: number;
  L_y: number;
  L_v: number;
  L_gama: number;
  clamp_rad: number;
  ramp_s: number;
  reference?: FrgGamaReferenceDraft;
}

// J-FRG body-rate EMA filter (v4 Wx/Wy/Wz_filter, PILOT.CPP:805-807). A
// CONTROL-level first-order low-pass on the MEASURED body rates BEFORE the
// three-loop rate feedback: filtered = a·raw + (1−a)·prev per axis.
// alpha = 1 (default) ⇒ PASSTHROUGH (raw feedback, bit-identical, Rule #20);
// alpha ∈ (0,1) ⇒ smoothing (smaller = heavier); invalid ⇒ passthrough.
// Mirrors Pydantic FrgRateFilterWire (Rule #14).
//
// HONESTY (Rule #34/#36): v4 runs this EVERY tick (not dead code) but
// PHASE-schedules the coefficients (boost a≈0.25; coast roll a≈0.10,
// pitch/yaw a≈0.048) + a 2nd-order terminal lead. This single per-axis EMA is
// a declared simplification whose effect (noise rejection vs phase lag) must
// be MEASURED, not assumed equal to v4.
export interface FrgRateFilterDraft {
  alpha_roll: number;
  alpha_pitch: number;
  alpha_yaw: number;
}

// J-FRG roll-ANGLE PI loop (v4 PILOT.CPP:898-906) — the wings-level regulator.
// v4's roll channel is PI-on-ANGLE + rate, NOT rate-only: a banked airframe is
// driven back to φ = 0 (du_compensate1 = out_integ_roll + K_p·du_roll,
// subtracted from the fin at l.906). FRG carried only the rate term; this block
// ADDS the PI so a static bank is corrected, not just rate-damped (CONTROL).
// The PI gains are authored Q-INVARIANT (k = K·q_design); the loop divides by
// max(q̄, q_floor_pa) to recover physical authority ∝ q̄ (v4 K = base/q). BOTH
// k_p_qinv AND k_i_qinv = 0 (default) ⇒ INACTIVE (rate-only roll, bit-identical
// off, Rule #20). SEMANTIC CORRECTION (Rule #15): angle_sat_* clamps the ANGLE
// error (v4 Roll_sat, l.901), NOT the fin. Mirrors Pydantic FrgRollLoopWire
// (Rule #14).
//
// HONESTY (Rule #34/#36/#108): v4 q-SCHEDULES K_p/K_i by phase + gates the
// tighter ±0.01 integrator limit on Boost1; this port uses a single
// q-normalised pair + a q̄-only low-regime gate — declared simplifications that
// must be MEASURED, not assumed equal to v4.
export interface FrgRollLoopDraft {
  k_p_qinv: number;
  k_i_qinv: number;
  q_floor_pa: number;
  angle_sat_bias_rad: number;
  angle_sat_slope_rad_per_pa: number;
  angle_sat_knee_qbar_pa: number;
  angle_sat_cap_rad: number;
  integ_limit_rad: number;
  integ_limit_lowq_rad: number;
  integ_lowq_qbar_pa: number;
}

// J-FRG accelerometer feedback (v4 Azb/Ayb_filter, PILOT.CPP:851-853 +
// GUIDANCE.cpp:971-972). The acceleration (OUTER) loop of the three-loop
// autopilot: low-pass the MEASURED body load factor and SUBTRACT it from the
// terminal PN accel command — du_pitch = ac_pitch − gain·n_filtered (CONTROL,
// not guidance). gain = 0 (default) ⇒ OPEN loop (command passes through,
// bit-identical off, Rule #20); gain > 0 closes the loop (v4 = 1.0). alpha is
// the EMA weight on the load factor (v4 = 0.25). Mirrors Pydantic
// FrgAccelFeedbackWire (Rule #14).
//
// The causal per-phase profile selects bank rotation, phase activation, and
// command signs explicitly. The yaw-law FUR↔FRD convention belongs to the
// enclosing FrgControlFrameDraft because it remains active even when this
// feedback loop is open. Needs a real accelerometer on the board — opens
// (bit-identical) when absent.
export interface FrgAccelFeedbackDraft {
  alpha: number;
  gain: number;
  normalization_gravity_mps2: number;
  rotate_by_bank: boolean;
  pitch_command_sign: -1 | 1;
  yaw_command_sign: -1 | 1;
  output_semantics:
    | "current_boundary"
    | "recovered_previous_boundary"
    | "latched_previous_plant_boundary";
}

// J-FRG terminal glide-cruise (v4 control_altitude + homing_phase,
// GUIDANCE.cpp:646 + 940). GUIDANCE: makes the Terminal phase GLIDING — hold a
// cruise altitude (altitude-hold) until the slant range to the target falls
// below homing_range_m, then blend to biased-PN. INACTIVE (bit-identical off,
// Rule #20) when cruise_altitude_m ≤ 0 OR homing_range_m ≤ 0. Mirrors Pydantic
// FrgGlideCruiseWire (Rule #14).
//
// HONESTY (Rule #34/#36): the range-only homing gate is a declared
// simplification that must be MEASURED, not assumed equal to v4 (v4 also gates
// on tgo, closing speed and downrange deviation).
export interface FrgGlideCruiseDraft {
  cruise_altitude_m: number;
  homing_range_m: number;
  k_alt: number;
  k_alt_rate: number;
  accel_limit_g: number;
  blend_s: number;
  // Recovered-source shape. Omitted ⇒ the generic law, bit-identical (Rule #20).
  outer_scale?: number;
  low_q_outer_scale?: number;
  low_q_qbar_pa?: number;
  gravity_reference?: "flight_path_cosine" | "body_attitude_projection";
  gravity_normalized_by_g?: boolean;
  post_clamp_scale?: number;
  inner_limit?: FrgGlideCruiseLimitEnvelopeDraft;
}

// One contiguous q̄ band of the glide inner acceleration clamp v4 applies BEFORE
// its fixed cap. Mirrors Pydantic FrgGlideCruiseLimitBandWire (Rule #14).
export interface FrgGlideCruiseLimitBandDraft {
  q_min_pa: number;
  q_max_pa: number;
  limit_g: { num: number[]; den?: number[] };
}

// v4's q-scheduled glide clamp, selected by the falling-q latch then by band.
// Mirrors Pydantic FrgGlideCruiseLimitEnvelopeWire (Rule #14).
export interface FrgGlideCruiseLimitEnvelopeDraft {
  q_floor_pa: number;
  rising_q?: FrgGlideCruiseLimitBandDraft[];
  falling_q?: FrgGlideCruiseLimitBandDraft[];
}

// J-FRG PILOT PER-PHASE saturation + integrator anti-windup + coast hold +
// separation reset + departure guard (v4 per-s_s clamps, PILOT.CPP:985-1035).
// CONTROL-loop hygiene. ONE PAGE per phase: pitch clamp |du_pitch| ≤
// cmd_pitch_bias + cmd_pitch_slope·q̄ (low-q̄ boost shrinks it by
// cmd_lowq_pitch_mult below cmd_lowq_qbar_pa, v4 0.1·Teta_sat); yaw clamp
// |du_yaw| ≤ cmd_yaw_bias + cmd_yaw_slope·q̄; roll clamp |δroll| ≤ roll_sat_bias
// + roll_sat_slope·q̄ capped at roll_sat_cap; anti-windup |out_integ_{pitch,yaw}|
// ≤ integ_*_limit (pitch uses integ_pitch_lowq_limit in the low-q̄ regime);
// integ_reset "free" (integrate) or "hold_zero" (v4 coast s_s 3/5 zeroing). A
// limit ≤ 0 disables that clamp. Mirrors Pydantic FrgSaturationPageWire (Rule #14).
export interface FrgSaturationPageDraft {
  cmd_pitch_bias_rad: number;
  cmd_pitch_slope_rad_per_pa: number;
  cmd_yaw_bias_rad: number;
  cmd_yaw_slope_rad_per_pa: number;
  cmd_lowq_qbar_pa: number;
  cmd_lowq_pitch_mult: number;
  integ_pitch_lowq_limit: number;
  roll_sat_bias_rad: number;
  roll_sat_slope_rad_per_pa: number;
  roll_sat_cap_rad: number;
  integ_pitch_limit: number;
  integ_yaw_limit: number;
  integ_reset: string;
}

// v4 PILOT per-phase saturation SCHEDULE + departure protection. `phases` maps a
// phase key (boost_1, boost_2, midcourse_asc, ballistic, descent_low_q,
// terminal) to its page; omitted phases are un-clamped. departure_* arm the v4
// departure guard (PILOT.CPP:1035): if the roll rate AND roll fin both exceed
// their trips the loop zeros integrators + commands neutral fins (either ≤ 0 ⇒
// OFF). All empty ⇒ INACTIVE (un-clamped loop, bit-identical off, Rule #20).
// Mirrors Pydantic FrgSaturationWire (Rule #14).
//
// HONESTY (Rule #34/#36/#108/#109): slopes are authored against the plant's real
// q̄ in Pa (v4's q is a non-ISA scaled pressure ≈ q̄_Pa·1e-4); the clamp tracks
// TRUE q̄, so it is NOT bit-exact v4 at altitude — an intentional (Rule #108
// mandates real q̄) + measured divergence (APPROXIMATION_REGISTRY::
// frg-saturation-qbar-v4-vs-isa). The UI card authors the rail-selected phase
// page and preserves catalog divergence across all other phase pages.
export interface FrgSaturationDraft {
  phases?: Record<string, FrgSaturationPageDraft>;
  departure_roll_rate_rad_s: number;
  departure_roll_fin_rad: number;
}

export interface FrgParamsDraft {
  phases?: Record<string, FrgPhaseGainsDraft>;
  control_profile?: FrgCausalControlProfileDraft;
  terminal?: FrgTerminalDraft;
  boost_pitch_schedule_s?: number[];
  boost_pitch_schedule_deg?: number[];
  boost_bearing_schedule_deg?: number[];
  boost_pre_table_pitch_hold_deg?: number;
  boost_pre_table_bearing_hold_deg?: number;
  boost_lateral_schedule_s?: number[];
  boost_lateral_position_m?: number[];
  boost_lateral_velocity_m_s?: number[];
  boost_lateral_k_vz?: number;
  boost_lateral_firing_azimuth_deg?: number;
  boost_lateral_cross_track_sign?: -1 | 1;
  /** Mission-artifact VburnOut. The vehicle profile owns gain/shaping policy. */
  boost_burnout_reference_speed_mps?: number;
  boost_velocity_trim?: FrgBoostVelocityTrimDraft;
  stage_machine?: FrgStageMachineDraft;
  gama_correction?: FrgGamaCorrectionDraft;
  rate_filter?: FrgRateFilterDraft;
  roll_loop?: FrgRollLoopDraft;
  accel_feedback?: FrgAccelFeedbackDraft;
  glide_cruise?: FrgGlideCruiseDraft;
  saturation?: FrgSaturationDraft;
}

/**
 * Logical stage-transition requests authored while designing GNC.
 *
 * This is deliberately not a FlightEventPlan and contains no board, channel,
 * squib, voltage, or pulse-width data.  The Live Lab consumes it only to
 * exercise separation and next-stage ignition in the design simulation; the
 * post-GNC release flow later reviews the qualified logical intent and binds
 * it to hardware independently.
 */
export type GncDiscreteSeparationTrigger =
  | "condition_set"
  | "burnout"
  | "manual";

/**
 * Sensor/clock facts that may initiate a logical separation sequence.
 *
 * Null numeric thresholds are disabled.  Enabled facts are combined with
 * ANY/OR semantics so the first one reached latches the one-shot sequence.
 * The default values reproduce the recovered MEX397 `Sep_func()` policy in
 * SI units (`q < 0.3 N/cm²` = `qbar < 3000 Pa`).
 */
export interface GncSeparationConditionSet {
  operator: "any";
  minimumStageElapsedS: number;
  dynamicPressureBelowPa: number | null;
  elapsedTimeAtLeastS: number | null;
  verticalVelocityBelowMS: number | null;
  burnoutEnabled: boolean;
}

/** Delays in the recovered stop-control → belt → push → separate chain. */
export interface GncSeparationCommandSequence {
  stopControlToBeltS: number;
  beltToPushS: number;
  pushToSeparationS: number;
}

export interface GncStageTransitionCommand {
  /** One-based number of the stage that separates. */
  stageNumber: number;
  separationTrigger: GncDiscreteSeparationTrigger;
  /** Present only for condition_set; null for burnout/manual. */
  conditions: GncSeparationConditionSet | null;
  /** Present for automatic triggers; null for manual. */
  sequence: GncSeparationCommandSequence | null;
  /** Next-stage ignition offset from separation; negative means overlap. */
  ignitionDelayS: number;
}

export interface GncDiscreteCommandsSpec {
  schemaVersion: "m13.gnc-discrete-commands.v2";
  transitions: GncStageTransitionCommand[];
}

export interface GncDraft {
  // 3.1
  sensors: SensorSelectionSpec | null;
  // 3.2
  navigation: NavigationSpec | null;
  // Page 2.9 → Stage 3 binding: the mission-generated reference package used
  // to seed guidance laws and control-tuning context. The package itself stays
  // in `/api/reference-trajectories`; the GNC draft pins the identity/hash.
  guidanceReferencePackage: GuidanceReferencePackageBinding | null;
  // 3.3
  guidance: GuidanceSpec | null;
  // 3.3 — speed-hold autothrottle (air-breathing cruise only, J-ATH)
  autothrottle: AutothrottleSpec | null;
  // 3.3b — Seeker design (J-ARCH-SEEKER-MOVE)
  seeker: SeekerSpec | null;
  // 3.4
  control: ControlSpec | null;
  // 3.5 — Allocation + actuator subsystems (J-ARCH-TVC-RCS-MOVE)
  allocation: AllocationSpec | null;
  actuators: ActuatorSubsystems | null;
  // Logical separation/next-ignition requests used by GNC design simulation.
  // Hardware/pyro binding remains outside GNC by construction.
  discreteCommands: GncDiscreteCommandsSpec | null;
  // J-FRG — GNC execution mode (separated default | fused-reserve merged core).
  gncMode: GncMode;
  // J-FRG — Inline operator-authored FRG params. Overrides catalog gains when
  // present. Allows FRG on ANY vehicle regardless of catalog pre-authoring.
  frgParams: FrgParamsDraft | null;
  // J-D2.TUNING-DELETE (2026-06-19) — the 3.6 "Mode-1 Fast-Tuning" slot was
  // removed: a dead placeholder, always null, never authored nor forwarded to
  // the simulator. Backend `gnc_config.TuningConfig` was deleted in lockstep;
  // legacy localStorage drafts carrying `tuning` are stripped before validate
  // (see stripNavigationRunWireFields in api/gnc.ts).

  // J-FAULT.3.4 (Phase 3 sub-session C.6) — Pogo longitudinal
  // oscillation permanent physics. Lives on GncDraft (not under any
  // ActuatorFaultInjection / EngineFaultInjection holder) because:
  //   (a) it's permanent flight_essential physics, NOT a transient
  //       injector (so the actuator-faults holder is wrong shape);
  //   (b) the engine-faults holder DOES exist (J-FAULT.3.0 founding),
  //       but Pogo's `permanent` nature still keeps it siblinged to
  //       fin_loss (both are physics events, not injectors).
  // The wizard's Live Lab Fault panel writes this field; useSimStore
  // maps `gnc.draft.pogoFault` → `runReq.pogoFault` (Rule #14 wire
  // mirror of Pydantic `RunRequest.pogo_fault` ↔ `_FaultPogo`).
  pogoFault: PogoFault | null;

  // J-FAULT.4.1 (Phase 4 sub-session D.1, 2026-06-07) — Recontact
  // tracking permanent post-separation physics. Lives on GncDraft
  // (not under any holder) because:
  //   (a) it's permanent flight_essential physics, NOT a transient
  //       injector (so the actuator-faults / engine-faults holders
  //       are the wrong shape);
  //   (b) no SeparationFaultInjection holder exists yet (deferred
  //       to J-FAULT.5.x for D.4-D.7 transient injectors); when
  //       that lands, this field can migrate behind it — same
  //       trajectory as `pogoFault`.
  // The wizard's Live Lab Fault panel writes this field; useSimStore
  // maps `gnc.draft.recontactFault` → `runReq.recontactFault` (Rule
  // #14 wire mirror of Pydantic `RunRequest.recontact_fault` ↔
  // `_FaultRecontactTracking`). Rule #41 quantity handoff: the
  // Simulator's `set_recontact_tracking_event` auto-captures the
  // current upper-stage world position + velocity at schedule time.
  recontactFault: RecontactTrackingFault | null;

  // J-FAULT.4.2 (Phase 4 sub-session D.2, 2026-06-07) — Plume
  // impingement permanent post-separation physics. Lives on GncDraft
  // (not under any holder) because:
  //   (a) it's permanent flight_essential physics, NOT a transient
  //       injector (so the actuator-faults / engine-faults holders
  //       are the wrong shape);
  //   (b) no SeparationFaultInjection holder exists yet (deferred to
  //       J-FAULT.5.x for D.4-D.7 transient injectors); when that
  //       lands, this field can migrate behind it — same trajectory
  //       as `pogoFault` + `recontactFault`.
  // The wizard's Live Lab Fault panel writes this field; useSimStore
  // maps `gnc.draft.plumeImpingementFault` → `runReq.plumeImpingement
  // Fault` (Rule #14 wire mirror of Pydantic `RunRequest.plume_
  // impingement_fault` ↔ `_FaultPlumeImpingement`). D.1 dependency:
  // the Simulator wires the separated-body position from
  // `recontact_tracker_->separated_body_position_m()` when D.1 is
  // armed; otherwise the plume model short-circuits (Rule #12 NaN-
  // safe). The fault panel surfaces this via an info badge.
  plumeImpingementFault: PlumeImpingementFault | null;

  // J-FAULT.4.3 (Phase 4 sub-session D.3, 2026-06-07) — Tumble
  // dynamics permanent post-separation physics. PERMANENT physics —
  // flight_essential per Rule #6. Routes through
  // gnc.draft.tumbleFault → RunRequest.tumble_fault →
  // Simulator.set_tumble_event (NOT through ActuatorFaultConfig or
  // EngineFaultConfig). Rule #14 schema parity: TumbleFault camelCase
  // mirrors Pydantic _FaultTumble snake_case via alias-conscious
  // binding (`RunRequest.tumble_fault` ↔ `_FaultTumble`). Rule #41
  // quantity handoff: separation event → tumble onset (tStartS) +
  // initial angular rate (3-vector). Rule #34 advisory_only.
  tumbleFault: TumbleFault | null;

  // J-FAULT.5 (Phase 5 — taxonomy D.4-D.7, 2026-06-07) — separation
  // fault injection. Bundles the 4 transient injectors that pathol-
  // ogise multi-stage separation events:
  //   * asymmetric:         D.4 — angular kick at separation
  //   * boltFailure:        D.5 — Cold/Hot/MIRV/Parallel suppress
  //   * fairingFailure:     D.6 — Fairing event suppress
  //   * dropTankFailure:    D.7 — DropTank event suppress
  // Distinct from the Phase 4 D.1-D.3 PERMANENT physics events above
  // (recontact + plume + tumble): D.4-D.7 are design-only injectors
  // that hook the existing separation event chain. Rule #14 schema
  // parity: SeparationFault camelCase ↔ _FaultSeparation snake_case
  // via alias-conscious binding (`RunRequest.separation_fault` ↔
  // `_FaultSeparation`). null ⇒ no injectors armed ⇒ Rule #20
  // byte-exact baseline (Simulator never attaches the manager).
  separationFault: SeparationFault | null;

  // J-FAULT.3.0 + J-FAULT.3.1 (Phase 3 founding, taxonomy C) — engine
  // / propulsion fault injection scenarios. Sibling of
  // `allocation.faults` (actuator faults) and `sensors.faults` (sensor
  // faults). Targets the IPropulsionSource; today carries C.1
  // flameout. The wizard's Live Lab Fault panel writes this field;
  // useSimStore maps `gnc.draft.engineFaults` → `runReq.engineFaults`
  // (Rule #14 wire mirror of Pydantic `RunRequest.engine_faults` ↔
  // `EngineFaultInjection`). null ⇒ no fault (Rule #20 byte-exact).
  engineFaults: EngineFaultInjection | null;

  // J-FAULT.9 (Phase 9, 2026-06-07, taxonomy H.1-H.4) — FCS computer
  // fault injection holder. H.1 watchdog_timeout + H.2 math_nan + H.3
  // stack_overflow + H.4 wcet_violation. Distinct from engine /
  // actuator / sensor / separation: targets the flight computer
  // itself (the EKF + control + allocator stacks). Wizard surface
  // = Live Lab Fault panel FCS group; useSimStore maps `gnc.draft.
  // fcsFault` → `runReq.fcs_fault` (Rule #14 wire mirror of Pydantic
  // `RunRequest.fcs_fault` ↔ `_FaultFcs`). null ⇒ no fault armed ⇒
  // Simulator never attaches the manager (Rule #20 byte-exact).
  // Memory ECC error was removed permanently 2026-06-19.
  fcsFault: FcsFault | null;

  // J-FAULT.7 (Phase 7, 2026-06-07, taxonomy F.1-F.5) — Communications
  // fault injection holder. F.1 can_bus_drop + F.2 uart_corruption +
  // F.3 telemetry_loss + F.4 gps_spoofing + F.5 gps_jamming. Wizard
  // surface = Live Lab Fault panel Communications group; useSimStore
  // maps `gnc.draft.commsFault` → `runReq.comms_fault` (Rule #14 wire
  // mirror of Pydantic `RunRequest.comms_fault` ↔ `_FaultComms`).
  // null ⇒ no fault armed ⇒ Simulator never attaches the manager
  // (Rule #20 byte-exact). Callsite wiring deferred (MOCK_DEBT::comms-*).
  commsFault: CommsFault | null;

  // J-FAULT.8 (Phase 8, 2026-06-07, taxonomy G.1-G.3) — Power fault
  // injection holder. G.1 battery_sag + G.2 bus_undervoltage + G.3
  // power_surge. Wizard surface = Live Lab Fault panel Power group;
  // useSimStore maps `gnc.draft.powerFault` → `runReq.power_fault`
  // (Rule #14 wire mirror of Pydantic `RunRequest.power_fault` ↔
  // `_FaultPower`). null ⇒ no fault armed ⇒ Simulator never attaches
  // the manager (Rule #20 byte-exact). SimInaSource HAL hook deferred
  // (MOCK_DEBT::power-fault-fcs-brownout-wire-pending).
  powerFault: PowerFault | null;

  // J-FAULT.10 (Phase 10, 2026-06-07, taxonomy I.1-I.4) — Environment
  // fault injection holder. I.1 wind_gust + I.2 thermal_layer + I.3
  // emi_interference + I.4 solar_flare. Wizard surface = Live Lab
  // Fault panel Environment group; useSimStore maps `gnc.draft.
  // environmentFault` → `runReq.environment_fault` (Rule #14 mirror).
  // null ⇒ no fault armed ⇒ Simulator never attaches the manager
  // (Rule #20 byte-exact). Aero + atmo + sensor noise wire deferred
  // (MOCK_DEBT::env-fault-* — 6 entries).
  environmentFault: EnvironmentFault | null;

  // J-R7.RULE82.GNC — Rule #82 (Completion-Ratio Transparency).
  // Slugs of the GNC draft authoring cards the operator opened before signing.
  // The frontend stamps each visit via `useGncStore.recordVisit` (driven by
  // the GncFlowView section watcher) and carries the sorted-uniq array on
  // the draft. Used by the completion-ratio gate to refuse a partial sign
  // unless the operator passes `acknowledgePartial=true`. NOT a physics
  // consumer (Rule #16) — it gates the HONESTY of the sign.
  visitedPages: string[];

  // FlightGncPackage qualification context. This is derived from the current
  // closed-loop Live Lab run before signing; it is not authored on the Flight
  // Execution screen and not manually typed by the operator.
  flightPackageQualification: GncFlightPackageQualification | null;

  // Authoring
  createdAt: string | null;
  lastEditedAt: string | null;
}

export interface GncQualifiedEnvelope {
  altitude_m_min: number;
  altitude_m_max: number;
  speed_m_s_min: number;
  speed_m_s_max: number;
  mach_min: number;
  mach_max: number;
  qbar_pa_min: number;
  qbar_pa_max: number;
  mass_kg_min: number;
  mass_kg_max: number;
  max_target_range_m: number;
  max_waypoints: number;
  allowed_launch_modes: Array<"ground" | "air" | "sea">;
}

export interface GncDerivedRuntimeModel {
  field_id: string;
  value: number | string | boolean | Record<string, unknown> | unknown[];
  unit: string;
  frame: string;
  derivation_id: string;
  source_hash: string;
}

export interface GncFlightPackageQualification {
  qualified_envelope: GncQualifiedEnvelope;
  derived_runtime_models: GncDerivedRuntimeModel[];
}

export function freshGncDraft(): GncDraft {
  return {
    sensors: null,
    navigation: null,
    guidanceReferencePackage: null,
    guidance: null,
    autothrottle: null,
    seeker: null,
    control: null,
    allocation: null,
    actuators: null,
    discreteCommands: null,
    // J-FRG — default 'separated' ⇒ legacy chain, wire byte-identical (Rule #20).
    gncMode: "separated",
    // J-FRG — inline FRG params (null = use catalog, no override).
    frgParams: null,
    pogoFault: null,
    // J-FAULT.4.1 (Phase 4 D.1) — recontact tracking permanent physics.
    recontactFault: null,
    // J-FAULT.4.2 (Phase 4 D.2) — plume impingement permanent physics.
    plumeImpingementFault: null,
    // J-FAULT.4.3 (Phase 4 D.3) — tumble dynamics permanent physics.
    tumbleFault: null,
    // J-FAULT.5 (Phase 5 D.4-D.7) — separation fault injection.
    separationFault: null,
    // J-FAULT.3.0 + J-FAULT.3.1 + J-FAULT.3.5 (Phase 3 founding) +
    // J-FAULT.3.2 (Phase 3 C.2/C.3/C.4) — engine faults holder. null
    // ⇒ no fault (Rule #20 byte-exact). Added during J-FAULT.3.2
    // lint cleanup (the founding sessions added the GncDraft field
    // but forgot to seed it in freshGncDraft, surfacing as
    // "Type ... is missing the following properties: engineFaults"
    // when the new RecontactTrackingFault required-field landed).
    engineFaults: null,
    // J-FAULT.9 (Phase 9 H.1-H.4) — FCS computer faults holder.
    fcsFault: null,
    // J-FAULT.7 (Phase 7 F.1-F.5) — Communications faults holder.
    commsFault: null,
    // J-FAULT.8 (Phase 8 G.1-G.3) — Power faults holder.
    powerFault: null,
    // J-FAULT.10 (Phase 10 I.1-I.4) — Environment faults holder.
    environmentFault: null,
    visitedPages: [],
    flightPackageQualification: null,
    createdAt: null,
    lastEditedAt: null,
  };
}

// ── Wizard pages ────────────────────────────────────────────────────────────

export interface GncPageMeta {
  slug: string;
  routeName: string;
  number: string;
  title: string;
  shortLabel: string;
  hint: string;
  alwaysAccessible?: boolean;
}

// J-GNC-LIVE-LAB.HARD-DELETE.PHASE-2 (2026-06-06) — SSOT trimmed.
//
// Pre-hard-delete this listed 8 entries (sensors/navigation/guidance/
// seeker/control/allocation/tuning/review) — one per wizard page.
// Every authoring surface except Tuning has been migrated into the
// Live Lab cards (`web/src/components/gnc/Gnc*Card.vue`). The 7
// retired slugs become explicit redirect routes in
// `web/src/router/index.ts::gncLegacyRedirects` for deep-link parity
// (Rule #20), but they no longer appear here because nothing iterates
// them as a wizard surface anymore.
//
// J-GNC-LIVE-LAB.FLIGHT-PARAMS (2026-06-16) — the last wizard page (Tuning,
// 3.6) was retired. Its unique surfaces (scheduler rates + signed
// ParameterStore commits/history/rollback) moved into `GncFlightParamsCard`
// inside the Live Lab; its duplicate gain sliders were dropped. No GNC route
// iterates a wizard-page list anymore (the Live Lab is a single self-contained
// surface), so this is now empty. Kept as an exported (empty) constant so any
// stale `:pages` binding degrades to "no pages" instead of a hard import error.
export const GNC_PAGES: readonly GncPageMeta[] = Object.freeze([] as const);

// J-R7.RULE82.GNC — Rule #82 (Completion-Ratio Transparency).
//
// The canonical GNC draft authoring-card slugs. Mirrors the Python
// `GNC_AUTHORING_PAGES` in `approvals.py` and the registry below. Legacy
// `/stage/gnc/tuning` remains a router redirect alias only. The live
// Flight Params card is ParameterStore-backed and signed/audited outside
// `gnc.draft`, so it is intentionally excluded from this GNC YAML gate.
//
// Rule #14 parity: this set MUST equal the Python constant exactly.
// The COMPLETION_RATIO_REGISTRY.yaml `gnc-sign.authoring_pages` entry
// is the cross-surface source of truth checked by
// `tools/check_completion_ratio_transparency.py`.
export const GNC_AUTHORING_PAGE_SLUGS = [
  "sensors",
  "navigation",
  "guidance",
  "seeker",
  "control",
  "allocation",
  "discrete-commands",
] as const;

export type GncAuthoringPageSlug = (typeof GNC_AUTHORING_PAGE_SLUGS)[number];

export const GNC_PAGE_BY_SLUG: Readonly<Record<string, GncPageMeta>> =
  Object.freeze(
    Object.fromEntries(GNC_PAGES.map((p) => [p.slug, p])) as Record<
      string,
      GncPageMeta
    >,
  );

// ── Canonical section seeds (J-GNC.2.2, Rule #23 single source of truth) ─────
//
// The wizard's Page 3.3/3.4/3.5 `watchEffect`s seed empty sections with these
// exact values; `gncSpecToDraft` reuses them so the "apply recommended stack"
// path and the page seeds never drift. Each spreads the seed and overrides only
// the field the catalog recommendation carries (the backend id + guidance plan).

/** Default control section seed — mirrors Page 3.4's `watchEffect` seed. */
export function defaultControlSpec(): ControlSpec {
  return { backend: "pid-cascade", gains: { kp: 1.5, ki: 0.05, kd: 0.4 } };
}

/** Default guidance section seed (J-GNC-FP §6.2) — the legacy boost/coast/
 *  terminal default expressed as an explicit guidance PROGRAM (the only
 *  sequencing path): pitch-program until burnout, a passthrough mid-course
 *  leg until the Terminal flight phase (11) is reached, then APN to
 *  end-of-flight. `pnGain` seeds the PN-family broadcast scalar. */
export function defaultGuidanceSpec(): GuidanceSpec {
  return {
    program: [
      {
        lawId: "pitch-program" as GuidanceBackend,
        guard: "burnout",
        guardValue: null,
      },
      {
        lawId: "passthrough" as GuidanceBackend,
        guard: "flight_phase_reached",
        guardValue: 11,
      },
      { lawId: "apn" as GuidanceBackend, guard: "manual", guardValue: null },
    ],
    pnGain: 4,
  };
}

/** Default allocation section seed — mirrors Page 3.5's `watchEffect` seed.
 *  J-GNC.ALLOC-BLENDED-EDITOR: the two q fields default to `null` so the
 *  default `fins` backend matches the pre-2026-06-04 wire byte-for-byte;
 *  the q values are populated only when the operator picks `blended` and
 *  tunes them (or accepts the C++ defaults via Reset). */
export function defaultAllocationSpec(): AllocationSpec {
  return {
    backend: "fins",
    mixer: null,
    blenderQLowPa: null,
    blenderQHighPa: null,
    finQDynFloorPa: null,
    finDeltaTrimDeg: null,
    finDeltaScale: null,
    tvcLArmM: null,
    tvcGimbalMaxDeg: null,
    tvcThrustFloorN: null,
    rcsMomentPerThrusterNm: null,
    rcsDeadbandNm: null,
    faults: null,
  };
}

// ── Catalog recommended GNC (J-GNC.2.x) ─────────────────────────────────────
//
// The per-rocket verified GNC stack saved in `rocket_properties.yaml`
// (`recommended_gnc:`) by `tools/gnc_design_campaign.py` after the design+verify
// campaign. snake_case to mirror the catalog/`RocketProperties` API exactly
// (Rule #14 parity vs the Python `RecommendedGnc` model in rockets.py — DO NOT
// camelCase these fields). The wizard loads this via `gncSpecToDraft` to seed
// the Stage 3 draft when a rocket is selected; RecommendedGncCard and
// useGncStore share it as the canonical recommendation mapping.

export type RecommendedGncStatus = "pass" | "partial" | "fail" | "pending";

/** One segment of the derived recommended guidance program — snake_case
 *  catalog mirror of the run-wire `guidance_program[]` entry + the Python
 *  `RecommendedGncGuidanceSegment` (Rule #14 parity, DO NOT camelCase). */
export interface RecommendedGncGuidanceSegment {
  law_id?: string | null;
  guard?: string | null;
  guard_value?: number | null;
  reference_epoch?: GuidanceReferenceEpoch | null;
  preactivation_policy?: GuidancePreactivationPolicy | null;
  reset_policy?: GuidanceResetPolicy | null;
  guard_dwell_s?: number | null;
  handoff_type?: GuidanceHandoffType | null;
  handoff_duration_s?: number | null;
  handoff_slew_rate_mps3?: number | null;
}

export interface RecommendedGncGuidance {
  /** J-GNC session 6 — the ordered guidance PROGRAM (the canonical sequencing
   *  path: the run wire's `guidance_program` state machine). `gncSpecToDraft`
   *  maps these snake_case segments to the camelCase `GuidanceSpec.program`
   *  (`GuidancePhase[]`). */
  program?: RecommendedGncGuidanceSegment[] | null;
  /** DEPRECATED (J-GNC session 6) — legacy boost/coast/terminal per-phase ids,
   *  retained only so catalog YAMLs written before the program migration still
   *  type-check. A freshly-regenerated block leaves these null and carries
   *  `program`. Mirrors the retained Python `RecommendedGncGuidance` fields. */
  boost?: string | null;
  coast?: string | null;
  terminal?: string | null;
}

export interface RecommendedGncEngagement {
  launch_pitch_deg?: number | null;
  target_ned?: number[] | null;
  success_radius_m?: number | null;
}

export interface RecommendedGncAcceptance {
  intercept?: "pass" | "partial" | "fail" | null;
  /**
   * F-7 closure (J-F7.ACCEPTANCE-MISS-RENAME, 2026-06-05) — achieved
   * miss distance (m) at the C1 intercept test's closest-approach
   * instant. Mirrors `recommended_mission.acceptance.miss_m` (both
   * consume the same `GNC_STATUS_MAP.json::C1_intercept.min_range_m`
   * closest-approach scalar). Pre-F-7 this field was named
   * `min_range_m` — engagement-mechanics term that implied a
   * vehicle's minimum-range capability envelope rather than the
   * achieved single-trial miss.
   */
  miss_m?: number | null;
  gain_margin_db?: number | null;
  phase_margin_deg?: number | null;
  /** Human-readable lineage; executable tests/golden remain numeric truth. */
  note?: string | null;
}

// ── Gain-table manifest (J-GS.2.1) ─────────────────────────────────────────
//
// Mirrors Python `GainTableDesignParams` + `GainTableRef` in
// `py_glue/m13_py/server/rockets.py` (snake_case crosses the wire verbatim —
// Rule #14 parity; the Pydantic constructor + this interface MUST stay
// field-for-field aligned). The actual K / P matrices are NOT inlined here
// (~22 KB per 5×4 LQR table would bloat every `/api/rockets/{id}/properties`
// payload); callers fetch the binary via `GET /api/rockets/{id}/gain-table[.bin]`
// (J-GS.2.3) when they need the gains themselves.

/**
 * J-GS.2.1 — design parameters the batch tool consumed when it solved each
 * (Mach × altitude) anchor. Lets the wizard / regenerate endpoint reproduce
 * the same schedule deterministically (Rule #20). Free-form per controller
 * kind (every field optional — Rule #24 additive):
 *
 *  - lqr        : `q_attitude` + `q_rate` + `r_scale` + `dt` +
 *                 `include_aero_stiffness` + `delta_max_deg`
 *  - three-loop : `zeta_inner` + `loop_gain` + `split_ratio` + `delta_max_deg`
 *  - h-infinity : `q_attitude` + `q_rate` + `r_scale` + `rho` + `dt` +
 *                 `delta_max_deg`
 */
export interface GainTableDesignParams {
  /** LQR + H∞ attitude-error weight (diag of Q for the attitude block). */
  q_attitude?: number | null;
  /** LQR + H∞ rate-error weight (diag of Q for the rate block). */
  q_rate?: number | null;
  /** Actuator-effort weight scale (diag of R). */
  r_scale?: number | null;
  /** Design integration step (s) the solver discretised with. */
  dt?: number | null;
  /** three-loop inner-loop damping ratio. */
  zeta_inner?: number | null;
  /** three-loop loop gain. */
  loop_gain?: number | null;
  /** three-loop inner/outer split ratio. */
  split_ratio?: number | null;
  /** H∞ mixed-sensitivity weighting `ρ`. */
  rho?: number | null;
  /** SMC sliding-manifold slope λ (1/s) — J-R-CTRL-1-WIRE-smc. */
  lambda_surface?: number | null;
  /** SMC robust gain K as a fraction of moment authority. */
  k_frac?: number | null;
  /** SMC reaching-law gain η as a fraction of pitch moment authority. */
  eta_frac?: number | null;
  /** SMC boundary-layer thickness Φ (anti-chatter). */
  phi?: number | null;
  /** Shared actuator-saturation envelope (deg). */
  delta_max_deg?: number | null;
  /** LQR aero-coupling toggle (Bryson §17). */
  include_aero_stiffness?: boolean | null;
}

/**
 * J-GS.2.1 — manifest + provenance for a per-rocket gain table. The binary
 * lives at `web/public/data/rocket_models/<rocket_id>/<path>` (typically
 * `gain_table.bin`) with an optional JSON sidecar; this struct is the
 * catalog-facing audit trail. Counts are surfaced explicitly so a wizard
 * can warn the operator when `failure_count > 0` (Rule #38 honest reporting).
 *
 * The wizard converts this to the editable `GainTableDraft` (camelCase)
 * via `gainTableSpecToDraft`.
 */
export interface GainTableRef {
  /** Format version (bumped on every schema-incompatible change). */
  schema_version: number;
  /**
   * Which scheduler / controller this table feeds.
   * `three-loop-q-normalised` is the q-INVARIANT sibling of `three-loop` added
   * by J-GS.QNORM.B (Phase B Python wrapper) + Phase C CLI flag — the on-disk
   * binary is `JTLQ` (vs `JTLS` for the classical), and the autopilot consumes
   * it via `ThreeLoopAutopilot::set_schedule_q_normalised()` (Phase D). Used by
   * cruise/SAM/SRBM/HGV airframes (J-GS.QNORM.E migration).
   */
  controller_kind:
    | "lqr"
    | "three-loop"
    | "three-loop-q-normalised"
    | "h-infinity"
    | "sliding-mode-control"
    | "pid-cascade"
    | "dynamic-inversion"
    | "linear-mpc";
  /** Binary path, relative to the rocket folder. */
  path: string;
  /** Optional companion JSON sidecar (same data, human-readable). */
  json_sidecar_path?: string | null;
  /** Anchor grid axes — sorted ascending so bilinear interp is well-defined. */
  mach_axis: number[];
  altitude_axis_m: number[];
  /** Redundant counts (= axis lengths / their product) — cross-checked by parity gate. */
  mach_count: number;
  altitude_count: number;
  anchor_count: number;
  /** Honest design outcome counters (Rule #38) — sum to `anchor_count`. */
  success_count: number;
  failure_count: number;
  /**
   * Legacy catalog runtime policy when an old external client omits
   * `gain_schedule_enabled`. Current operator-facing run builders always send
   * an explicit boolean; this metadata is retained only for artifact/API
   * backward compatibility.
   */
  runtime_default?: "auto" | "schedule" | "static" | null;
  runtime_default_reason?: string | null;
  /** Q/R / loop-shape weights the batch design solved with (Rule #20 reproducibility). */
  design_params?: GainTableDesignParams | null;
  /** SHA-256 of the binary content — JSON ↔ binary ↔ manifest parity anchor (Rule #14). */
  sha256?: string | null;
  /** Derive-cache-verify provenance (Rule #18, mirrors `StabilitySpec.derived`). */
  derived: boolean;
  /** ISO-8601 with explicit `Z` UTC suffix (Rule #20). */
  derived_at?: string | null;
  /** Tool that wrote, e.g. `tools/build_gain_schedule.py`. */
  derived_by?: string | null;
  /** Source aero CSV paths the design was derived from. */
  derived_from: string[];
}

/** J-CAT-NAV-TUNING — verified EKF/UKF/CKF tuning that paired with the
 *  recommended `navigation` backend during the campaign. snake_case to
 *  mirror the Python `RecommendedGncNavigationTuning` (Rule #14 parity). */
export interface RecommendedGncNavigationTuning {
  /** Process-noise spectral densities (4 for ekf15/ukf15/ckf15, 7 for ekf22). */
  ekf_q_diag?: number[] | null;
  /** Per-sensor measurement variances (3 for ekf15/ukf15/ckf15, 4 for ekf22). */
  ekf_r_diag?: number[] | null;
  ekf15_cov_floor_att_rad?: number | null;
  ekf15_cov_floor_gyro_bias_rad_s?: number | null;
  ekf15_cov_floor_accel_bias_m_s2?: number | null;
  ekf15_velocity_attitude_aoa_tol_rad?: number | null;
  ekf15_velocity_attitude_min_speed_m_s?: number | null;
  ekf15_gravity_leveling_accel_tol_m_s2?: number | null;
  ekf15_gravity_leveling_sigma_m_s2?: number | null;
  ekf15_reacquire_att_sigma_rad?: number | null;
  ekf15_reacquire_gyro_bias_sigma_rad_s?: number | null;
  ekf15_reacquire_rejection_accum_threshold?: number | null;
  ekf15_reacquire_rejection_decay?: number | null;
}

/** J-CAT-GUIDANCE-TUNING — catalog-pinned guidance scalars that paired with
 *  the recommended guidance program during verification. snake_case to mirror
 *  Python `RecommendedGncGuidanceTuning` and run-wire GuidanceParams. */
export interface RecommendedGncGuidanceTuning {
  pn_gain?: number | null;
  accel_cmd_max?: number | null;
  los_rate_filter_cutoff_hz?: number | null;
  optimal_pn_n_prime?: number | null;
  cruise_altitude_m?: number | null;
  boost_alt_hold_altitude_m?: number | null;
  // J-M130-FIX3 — biased-PN impact-angle constraint (deg, negative = diving
  // terminal). Mirrors schemas.GuidanceParams.impact_angle_deg.
  impact_angle_deg?: number | null;
  // J-M130-FIX3 — biased-PN bias-decay time constant (s). Mirrors
  // schemas.GuidanceParams.tau_bias_s.
  tau_bias_s?: number | null;
  // J-QABTHAH1-RADIAL-P90 — pn-biased acceleration→attitude mapping.
  // Both fields are existing operator controls on GuidanceSpec.
  pn_biased_k_att_rad_per_mps2?: number | null;
  pn_biased_att_bias_limit_rad?: number | null;
  // J-BOOST-ALT-HOLD-CASCADE-ROUTE — BoostAltHoldGuidance output routing.
  // false/absent ⇒ cascade path (airframe gains stay in control, Rule #18);
  // true ⇒ M130 direct-fin literal (catalog opt-in). Mirrors
  // schemas.GuidanceParams.boost_alt_hold_direct_fin_output.
  boost_alt_hold_direct_fin_output?: boolean | null;
  // J-QABTHAH1-WINGLESS-FIX — M130 altitude-hold PID gains.
  boost_alt_hold_kp?: number | null;
  boost_alt_hold_ki?: number | null;
  boost_alt_hold_kd?: number | null;
  boost_alt_hold_cmd_limit_rad?: number | null;
  // J-QABTHAH1-BOOST-RATE-LOOP — inner body-pitch-rate damping gain.
  // Mirrors schemas.GuidanceParams.boost_alt_hold_k_rate_damp.
  boost_alt_hold_k_rate_damp?: number | null;
  // A catalog may recommend the pitch-program mode. The mission's dense
  // tetac/psic rows never live in this catalog contract; Page 2.9 generates
  // and adopts them into GuidanceSpec.pitchSchedule.
  pitch_program_mode?: "gravity-turn" | "programmed" | "tabulated" | null;
}

/** J-CAT-ACTUATOR-MODEL — catalog-pinned simulation fin-servo model. */
export interface RecommendedGncFinServoModel {
  tau_servo_s?: number | null;
  delta_max_deg?: number | null;
  delta_min_deg?: number | null;
  rate_max_dps?: number | null;
}

/**
 * J-FINALLOC-UI-CATALOG — catalog-pinned FinAllocator operator tunables.
 * snake_case mirror of Python `RecommendedGncAllocationTuning`. Absent /
 * every field null ⇒ legacy catalog, C++ defaults (0° trim, 1.0 scale,
 * 50 Pa floor). Present ⇒ wizard hydrates `GncDraft.allocation.fin*`.
 */
export interface RecommendedGncAllocationTuning {
  fin_q_dyn_floor_pa?: number | null;
  fin_delta_trim_deg?: number[] | null;
  fin_delta_scale?: number[] | null;
  /** J-TVC-UI — catalog TVC gimbal moment arm (m). Mirror of Python. */
  tvc_l_arm_m?: number | null;
  /** J-TVC-UI — catalog TVC gimbal deflection limit (deg, symmetric ±). */
  tvc_gimbal_max_deg?: number | null;
  /** J-TVC-UI — catalog TVC thrust floor (N). */
  tvc_thrust_floor_n?: number | null;
  /** J-RCS-UI — catalog RCS moment per thruster (N·m). */
  rcs_moment_per_thruster_nm?: number | null;
  /** J-RCS-UI — catalog RCS moment deadband (N·m). */
  rcs_deadband_nm?: number | null;
}

/**
 * Catalog actuator model that paired with the recommended allocator during
 * verification. snake_case mirrors Python `RecommendedGncActuatorModel`.
 */
export interface RecommendedGncActuatorModel {
  has_tvc?: boolean | null;
  has_rcs?: boolean | null;
  rcs_config?: RcsConfigUi | null;
  fin_servo_model?: RecommendedGncFinServoModel | null;
}

export interface RecommendedGnc {
  derived: boolean;
  derived_at?: string | null;
  derived_by?: string | null;
  status?: RecommendedGncStatus | null;
  navigation?: string | null;
  control?: string | null;
  allocation?: string | null;
  /**
   * J-FRG-CATALOG-MODE (2026-07-17) — optional per-rocket GNC pipeline mode.
   * `null` / absent ⇒ the run uses the legacy separated stack (guidance +
   * autopilot + allocator built from `navigation`/`control`/`allocation`).
   * When the catalog pins `'fused_reserve'`, the run switches to the merged
   * Fused Reserve GNC core (v4-clone, direct-fin) — a real domain fact of
   * the recommended stack, next to the three backend ids. Mirrors the Python
   * `RecommendedGnc.gnc_mode` (Rule #14 parity).
   */
  gnc_mode?: "separated" | "fused_reserve" | null;
  guidance?: RecommendedGncGuidance | null;
  engagement?: RecommendedGncEngagement | null;
  acceptance?: RecommendedGncAcceptance | null;
  /**
   * J-GS.2.1 — additive Rule #24: per-rocket gain-table manifest. `null` /
   * absent ⇒ the controller flies its single-point `control` gain (the
   * legacy behaviour, bit-exact for every pre-J-GS rocket). When present the
   * C++ scheduler loads the binary at `control_gain_table.path` and
   * interpolates K(Mach, altitude) per tick.
   */
  control_gain_table?: GainTableRef | null;
  /**
   * J-CAT-NAV-TUNING — verified EKF/UKF/CKF tuning that paired with the
   * recommended `navigation` backend during the campaign. `null` / absent
   * ⇒ the wizard leaves the navigation params at C++ canonical defaults.
   * Mirrors the Python `RecommendedGncNavigationTuning` (Rule #14 parity).
   */
  navigation_tuning?: RecommendedGncNavigationTuning | null;
  /**
   * J-CAT-GUIDANCE-TUNING — performance-affecting guidance scalar tuning from
   * the catalog. `null` / absent ⇒ legacy catalogs fall through to defaults.
   * Mirrors Python `RecommendedGncGuidanceTuning` (Rule #14 parity).
   */
  guidance_tuning?: RecommendedGncGuidanceTuning | null;
  /**
   * J-CAT-ACTUATOR-MODEL — performance-affecting actuator plant from the
   * catalog. `null` / absent ⇒ legacy catalogs fall through to simulator
   * generic defaults; present ⇒ projected to `GncDraft.actuators`.
   */
  actuator_model?: RecommendedGncActuatorModel | null;
  /**
   * J-FINALLOC-UI-CATALOG — additive Rule #24: per-rocket FinAllocator
   * operator tunables. `null` / absent ⇒ legacy catalogs keep the C++
   * defaults (0° trim, 1.0 scale, 50 Pa floor); present ⇒ projected to
   * `GncDraft.allocation.fin{QDynFloorPa,DeltaTrimDeg,DeltaScale}`.
   */
  allocation_tuning?: RecommendedGncAllocationTuning | null;
  /**
   * J-CAT-PID-MIGRATION (Rule #104) — controller-agnostic run-wire autopilot
   * tuning transcribed verbatim from the winning campaign trial's
   * `control_params` (e.g. the PID roll-off recipe
   * `{kp_roll:0, ki_roll:0, kd_roll:0, k_att_roll:0}` for the catalog PID
   * airframes). `null` / absent ⇒ the controller flies its C++ canonical
   * defaults. Projected onto `GncDraft.control.params` → run-wire
   * `control_params`. Mirrors Python `RecommendedGnc.control_tuning`.
   */
  control_tuning?: Record<string, number> | null;
  /**
   * J-CAT-CONTROL.1-CONTRACT-GATE — controller-scoped completeness contract
   * for `control_tuning` (CATALOG_CONTROL_COMPLETENESS_PLAN.md §4).
   * `completeness: 'full'` guarantees every runtime-affecting field of the
   * named controller is either written in `control_tuning` (`catalog` tier)
   * or DECLARED in `inherits_cpp_default` — no implicit-default-gap. The
   * expert anti-windup families carry an explicit `expert_policy`
   * (`pinned_zero` | `{policy: 'expert_excluded', reason}`). `null` / absent
   * ⇒ legacy catalog with undeclared completeness (the gate
   * `tools/check_catalog_control_completeness.py` reports it, Rule #13).
   * Mirrors Python `RecommendedGncControlTuningContract` (Rule #14 parity).
   */
  control_tuning_contract?: RecommendedGncControlTuningContract | null;
}

/**
 * Controller-scoped completeness contract for the catalog `control_tuning`
 * block. Mirrors Python `rockets.RecommendedGncControlTuningContract`
 * field-for-field (Rule #14 cross-language schema parity).
 */
export interface RecommendedGncControlTuningContract {
  /** Must equal `recommended_gnc.control` (e.g. 'pid-cascade'). */
  controller?: string | null;
  /** 'full' | 'partial' — plan §3 completeness levels. */
  completeness?: string | null;
  /** Provenance of the materialization (backend / source / generated_by). */
  materialized_from?: Record<string, unknown> | null;
  /** Fields deliberately left on the C++ canonical default (declared tier). */
  inherits_cpp_default?: string[] | null;
  /** Expert family → 'pinned_zero' | {policy: 'expert_excluded', reason}. */
  expert_policy?: Record<string, unknown> | null;
  /** Fields the winning campaign trial authored (vs materialized defaults). */
  campaign_authored?: string[] | null;
}
