/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// TypeScript type declarations for the jihad_core WASM module (Embind exports).
//
// These types MUST stay in sync with core_cpp/src/wasm/wasm_bindings.cpp.
// Any change to the Embind bindings requires an update here.
//
// Naming: matches C++ identifiers exactly (PascalCase structs, snake_case fields).

import { DEFAULT_SIM_DT_S } from '@/types/sim'

// ---------------------------------------------------------------------------
// Enums
// ---------------------------------------------------------------------------
export enum NoseShape {
  Conical = 0,
  Ogive = 1,
  Parabolic = 2,
  VonKarman = 3,
}

// ---------------------------------------------------------------------------
// Geometry value objects (Embind value_object → plain JS objects)
// ---------------------------------------------------------------------------
export interface NoseConeGeom {
  shape: NoseShape
  length_m: number
  base_diameter_m: number
}

export interface BodyTubeGeom {
  length_m: number
  diameter_m: number
}

export interface FinSetGeom {
  count: number
  root_chord_m: number
  tip_chord_m: number
  semi_span_m: number
  sweep_length_m: number
  position_from_nose_m: number
}

// WING_LIFTING_SURFACE_MODELING_PLAN.md — mirror of jihad::design::WingSetGeom.
// Unlike FinSetGeom, the wing stores the sweep ANGLE (deg) and the FULL span.
export interface WingSetGeom {
  count: number
  root_chord_m: number
  tip_chord_m: number
  span_m: number
  sweep_deg: number
  position_from_nose_m: number
  incidence_deg: number
}

export interface DesignSpec {
  nose: NoseConeGeom
  body: BodyTubeGeom
  fins_tail: FinSetGeom
  has_canard: boolean
  fins_canard: FinSetGeom
  // Optional fixed lifting surface. has_wing=false ⇒ wingless bit-exact.
  // NOTE: the currently-deployed WASM binary predates these fields and
  // ignores them on JS→C++ marshalling (Embind reads only registered fields);
  // the wing's live-preview effect is applied via the TS mirror in
  // web/src/lib/wingLift.ts until the WASM module is rebuilt with emcc
  // (MOCK_DEBT::wing-lift-wasm-rebuild).
  has_wing: boolean
  wing: WingSetGeom
  mass_dry_kg: number
  mass_propellant_kg: number
  // J-R7.10.6 — Payload (warhead/cargo) mass, separate from vehicle dry.
  // Default 0 in legacy callers (pre-J-R7.10.6) for bit-exact behaviour.
  // The WASM binary built with payload_mass_kg in the Embind value-object
  // reads this field; older WASM binaries silently ignore unknown fields
  // (Embind value_object marshalling), so the TS↔WASM contract degrades
  // gracefully if a stale WASM is shipped.
  payload_mass_kg: number
  xcg_dry_m: number
  xcg_full_m: number
  thrust_max_N: number
  burn_time_s: number
}

// ---------------------------------------------------------------------------
// Result types
// ---------------------------------------------------------------------------
export interface AeroContribution {
  CN_alpha_per_rad: number
  x_cp_m_from_nose: number
}

export interface StaticMarginResult {
  CN_alpha_total_per_rad: number
  x_cp_m_from_nose: number
  x_cg_m_from_nose: number
  static_margin_calibers: number
  d_ref_m: number
}

// ---------------------------------------------------------------------------
// Ballistic estimator types (Wave 1, N6)
// ---------------------------------------------------------------------------
export interface BallisticOptions {
  dt_s: number
  max_t_s: number
  launch_angle_deg: number
  cd_override: number
}

export interface BallisticResult {
  apogee_m: number
  max_q_pa: number
  max_g: number
  max_mach: number
  flight_time_s: number
  burnout_alt_m: number
  burnout_speed_mps: number
  impact_speed_mps: number
}

export function defaultBallisticOptions(): BallisticOptions {
  return {
    dt_s: DEFAULT_SIM_DT_S,
    max_t_s: 120.0,
    launch_angle_deg: 90.0,
    cd_override: 0.0,
  }
}

// ---------------------------------------------------------------------------
// Valid range types (Wave 3, N4)
// ---------------------------------------------------------------------------
export interface FieldRange {
  min: number
  max: number
  step: number
  constraints: string  // semicolon-delimited constraint descriptions
}

// ---------------------------------------------------------------------------
// Cross-stage coupling types (Wave 4, N7)
// ---------------------------------------------------------------------------
export enum Severity {
  Info  = 0,
  Warn  = 1,
  Error = 2,
}

export interface MissionSummary {
  launch_angle_deg: number
  has_target: boolean
  target_moving: boolean
  target_range_m: number
}

export interface GncSummary {
  has_guidance_terminal: boolean
  uses_canards: boolean
  control_bandwidth_hz: number
  pn_gain: number
  // Sprint 2 — fields driving R13/R14/R15 (GAPS §1.6 + §5.4 + §7.2).
  /** "fins" | "tvc" | "rcs" | "blended" — empty = R13 disabled. */
  allocation_backend: string
  /** Worst-case any-phase passive guidance ("passive" / "open-loop" /
   *  "drag-brake"). Empty = R14 disabled. */
  passive_guidance_backend: string
  /** Worst-case demanded lateral acceleration (g). 0 = R15 disabled. */
  n_demanded_g: number
  /** Achievable lateral acceleration (g) from the C++ control authority
   *  estimator. 0 = R15 disabled. */
  n_achievable_g: number
  // Sprint 3 — fields driving R16/R17 (GAPS §4.3 + §8 actuator_vs_hinge_moment).
  /** Hinge moment per fin (N·m). Comes from ControlAuthorityResult. */
  hinge_moment_per_fin_Nm: number
  /** Picked actuator stall torque (N·m). 0 → R16 disabled. */
  actuator_torque_max_Nm: number
  /** Picked actuator slew rate (deg/s). 0 → R17 disabled. */
  actuator_rate_max_dps: number
  /** Actuator mechanical deflection limit (deg). 0 → R17 disabled. */
  actuator_delta_max_deg: number
  /** Torque safety factor override. 0 → 1.5 default. */
  actuator_torque_safety_factor: number
}

export interface CouplingViolation {
  rule_id: string
  source_stage: string
  affected_stage: string
  description: string
  severity: number  // 0=Info, 1=Warn, 2=Error
  actual: number
  required: number
}

// ---------------------------------------------------------------------------
// Sprint 2 — Control authority (GAPS §3 + §7)
// Mirror of `jihad::design::ControlAuthority{Options,Result}` from
// core_cpp/include/jihad/design/control_authority.hpp. Field names match the
// C++ struct exactly so Embind value-object marshalling is bit-faithful.
// ---------------------------------------------------------------------------
export interface ControlAuthorityOptions {
  /** Worst-case dynamic pressure (Pa). Required > 0. */
  q_max_pa: number
  /** Trim AoA (rad). 0 → use C++ default (5°). */
  alpha_trim_rad: number
  /** Mechanical deflection cap (rad). 0 → use C++ default (30°). */
  delta_max_rad: number
  /** Lift coefficient cap. 0 → use C++ default (1.5). */
  CL_max: number
  /** Hinge moment derivative per rad. 0 → use C++ default (1.2). */
  Ch_delta_per_rad: number
  /** Override total mass (kg). 0 → use spec.mass_dry + mass_propellant. */
  mass_kg_override: number
  // Sprint 3 §6.3 — Structural g-limit clamp.
  /** Lateral structural g-limit (g). 0 → C++ default (18 g). */
  lateral_g_limit: number
  /** Structural safety factor. 0 → C++ default (1.5×). */
  structural_safety_factor: number
}

export interface ControlAuthorityResult {
  hinge_moment_Nm: number
  control_moment_Nm: number
  trim_deflection_rad: number
  trim_deflection_deg: number
  delta_max_rad: number
  maneuvering_margin: number
  n_max_aero_g: number
  n_max_actuator_g: number
  /** Sprint 3 §6.3 — structural-limited n_max (g) = lateral_g_limit/SF. */
  n_max_structural_g: number
  n_max_achievable_g: number
  authority_saturated: boolean
  /** Sprint 3 §6.3 — true iff structural is the binding constraint on n_max. */
  structural_limited: boolean
  CN_delta_per_rad: number
}

// ---------------------------------------------------------------------------
// Sprint 3 — Actuator sizing chain (GAPS §4)
// Mirror of `jihad::design::Actuator{Capability,SizingOptions,SizingResult}`
// from core_cpp/include/jihad/design/actuator_sizing.hpp.
// ---------------------------------------------------------------------------
export enum ActuatorMatchVerdict {
  Pass         = 0,
  Warn         = 1,
  Fail         = 2,
  NotEvaluated = 3,
}

export interface ActuatorCapability {
  torque_max_Nm: number
  rate_max_dps: number
  delta_max_deg: number
  /** 1 = first-order (τ), 2 = second-order (ω_n). */
  model_order: number
  tau_servo_s: number
  wn_rad_s: number
  id: string
}

export interface ActuatorSizingOptions {
  /** Hinge moment magnitude per fin (N·m). Required > 0. */
  hinge_moment_Nm: number
  /** Outer-loop control bandwidth (Hz). 0 → C++ default (5 Hz). */
  control_bandwidth_hz: number
  /** Torque safety factor. 0 → C++ default (1.5×). */
  torque_safety_factor: number
  /** Actuator-to-control bandwidth ratio. 0 → C++ default (5×). */
  bandwidth_ratio: number
}

export interface ActuatorSizingResult {
  required_torque_Nm: number
  required_rate_dps: number
  required_bandwidth_hz: number
  actuator_bandwidth_hz: number
  torque_margin: number
  rate_margin: number
  bandwidth_margin: number
  torque_verdict: ActuatorMatchVerdict
  rate_verdict: ActuatorMatchVerdict
  bandwidth_verdict: ActuatorMatchVerdict
  overall_verdict: ActuatorMatchVerdict
  torque_undersized: boolean
  rate_undersized: boolean
  bandwidth_undersized: boolean
}

export function defaultControlAuthorityOptions(): ControlAuthorityOptions {
  return {
    q_max_pa: 0,
    alpha_trim_rad: 0,
    delta_max_rad: 0,
    CL_max: 0,
    Ch_delta_per_rad: 0,
    mass_kg_override: 0,
    lateral_g_limit: 0,
    structural_safety_factor: 0,
  }
}

export function defaultActuatorCapability(): ActuatorCapability {
  return {
    torque_max_Nm: 0,
    rate_max_dps: 0,
    delta_max_deg: 0,
    model_order: 1,
    tau_servo_s: 0,
    wn_rad_s: 0,
    id: '',
  }
}

export function defaultActuatorSizingOptions(): ActuatorSizingOptions {
  return {
    hinge_moment_Nm: 0,
    control_bandwidth_hz: 0,
    torque_safety_factor: 0,
    bandwidth_ratio: 0,
  }
}

// ---------------------------------------------------------------------------
// Sprint 4 §6.2 — Max-Q envelope check (GAPS §6.2).
//
// Mirror of `jihad::design::{StructuralClass, QEnvelopeVerdict,
// QEnvelopeResult}` from core_cpp/include/jihad/design/q_envelope.hpp.
// ---------------------------------------------------------------------------

export enum StructuralClass {
  Hobby    = 0,
  Amateur  = 1,
  Sounding = 2,
  Tactical = 3,
  Exotic   = 4,
}

export enum QEnvelopeVerdict {
  Safe         = 0,
  Marginal     = 1,
  Danger       = 2,
  NotEvaluated = 3,
}

/**
 * Runtime representation returned by Embind for a registered C++ enum.
 * Some generated builds return the numeric value directly; others return an
 * enum handle with a numeric `value` member. Consumers must normalize this
 * wire shape at the WASM boundary before exposing a domain DTO.
 */
export type EmbindEnumValue<T extends number> = T | { readonly value: T }

/** Generated namespace used to pass StructuralClass into Embind functions. */
export interface StructuralClassWireNamespace {
  readonly Hobby: EmbindEnumValue<StructuralClass.Hobby>
  readonly Amateur: EmbindEnumValue<StructuralClass.Amateur>
  readonly Sounding: EmbindEnumValue<StructuralClass.Sounding>
  readonly Tactical: EmbindEnumValue<StructuralClass.Tactical>
  readonly Exotic: EmbindEnumValue<StructuralClass.Exotic>
}

/** Generated namespace exposed for QEnvelopeVerdict by Embind. */
export interface QEnvelopeVerdictWireNamespace {
  readonly Safe: EmbindEnumValue<QEnvelopeVerdict.Safe>
  readonly Marginal: EmbindEnumValue<QEnvelopeVerdict.Marginal>
  readonly Danger: EmbindEnumValue<QEnvelopeVerdict.Danger>
  readonly NotEvaluated: EmbindEnumValue<QEnvelopeVerdict.NotEvaluated>
}

/** Raw result exactly as it crosses the generated Embind boundary. */
export interface QEnvelopeWireResult {
  max_q_pa: number
  q_threshold_pa: number
  margin_ratio: number
  verdict: EmbindEnumValue<QEnvelopeVerdict>
  applied_class: EmbindEnumValue<StructuralClass>
}

/** Normalized application result. Enum fields are always plain numbers. */
export interface QEnvelopeResult {
  max_q_pa: number
  q_threshold_pa: number
  margin_ratio: number
  verdict: QEnvelopeVerdict
  applied_class: StructuralClass
}

export function defaultQEnvelopeResult(): QEnvelopeResult {
  return {
    max_q_pa: 0,
    q_threshold_pa: 0,
    margin_ratio: 0,
    verdict: QEnvelopeVerdict.NotEvaluated,
    applied_class: StructuralClass.Sounding,
  }
}

export function defaultMissionSummary(): MissionSummary {
  return { launch_angle_deg: 90, has_target: false, target_moving: false, target_range_m: 0 }
}

export function defaultGncSummary(): GncSummary {
  return {
    has_guidance_terminal: false,
    uses_canards: false,
    control_bandwidth_hz: 0,
    pn_gain: 3,
    allocation_backend: '',
    passive_guidance_backend: '',
    n_demanded_g: 0,
    n_achievable_g: 0,
    hinge_moment_per_fin_Nm: 0,
    actuator_torque_max_Nm: 0,
    actuator_rate_max_dps: 0,
    actuator_delta_max_deg: 0,
    actuator_torque_safety_factor: 0,
  }
}

// ---------------------------------------------------------------------------
// The full WASM module interface (after initialization)
// ---------------------------------------------------------------------------
// ---------------------------------------------------------------------------
// Runtime Simulator types (R4.1 — Embind for jihad::sim::Simulator)
// ---------------------------------------------------------------------------
//
// J-R4.1.6 — `SimConfig` + `SnapshotJs` + `ControlMode` are auto-generated
// from `core_cpp/src/wasm/wasm_sim_bindings.cpp` by
// `tools/sim_types_codegen.py`. We import-and-re-export here so:
//   1. The rest of the codebase keeps importing from `@/lib/wasm/types`
//      (the historical home) — no churn.
//   2. The `Simulator` + `JihadCoreModule` declarations below can still
//      reference `SimConfig` / `SnapshotJs` / `ControlMode` by short name.
import {
  ControlMode,
  type SimConfig,
  type SnapshotJs,
} from './sim-types'

export {
  ControlMode,
  defaultSimConfig,
  defaultSnapshotJs,
  type SimConfig,
  type SnapshotJs,
} from './sim-types'

/** Wraps `jihad::sim::Simulator` — the R4.0 operator-in-the-loop surface
 * is exposed verbatim so a Vue composable can latch overrides + switch
 * mode mid-flight without going through the FastAPI WS. */
export interface Simulator {
  initialize(
    pos: number[],   // length 3, NED metres
    vel: number[],   // length 3, NED m/s
    quat: number[],  // length 4, body→NED, scalar-first
    omega: number[], // length 3, body-frame rad/s
    mass: number,    // kg, or -1 to use propulsion default
  ): void
  step(finCmd: number[]): boolean        // length 4 rad; returns false at termination
  snapshot(): SnapshotJs
  time(): number
  flightPhase(): number

  // R4.0 — operator override channel.
  setFinCommand(finCmd: number[]): void   // length 4 rad; ±π/2 clipped in C++
  clearFinCommand(): void
  hasFinOverride(): boolean
  lastFinOverride(): number[]             // length 4

  setControlMode(mode: ControlMode): void
  controlMode(): ControlMode

  // J-WEP / J-PMV — launch-platform parity surface used by browser previews.
  attachLauncher(launcherId: string, cfgJson: string): void
  hasLauncher(): boolean
  launcherReleased(): boolean
  launcherReleaseMetrics(): WasmLauncherReleaseMetrics
  setThrustMisalignment(pitchRad: number, yawRad: number): void

  /** Embind value-class objects must be released to free WASM heap. */
  delete?(): void
}

export interface WasmLauncherReleaseMetrics {
  exitVelocityMps: number
  tipOffOmegaRadS: number
  initialDispersionCepM: number
  releaseTimeS: number
}


export interface JihadCoreModule {
  /** SHA-256 identity of the C++ source used to build this browser module. */
  physicsBuildFingerprint(): string

  // Enum object
  NoseShape: typeof NoseShape

  // Static margin
  compute_static_margin(spec: DesignSpec, propellant_fraction_remaining: number): StaticMarginResult
  compute_static_margin_calibers_full_tank(spec: DesignSpec): number
  compute_static_margin_calibers_dry(spec: DesignSpec): number

  // Thrust-to-weight
  compute_tw_ratio(spec: DesignSpec, propellant_fraction_remaining: number): number
  compute_tw_ratio_liftoff(spec: DesignSpec): number
  compute_tw_ratio_burnout(spec: DesignSpec): number

  // Ballistic estimator
  estimate_ballistic_3dof(spec: DesignSpec, opt: BallisticOptions): BallisticResult

  // Atmosphere helpers
  atmo_density(altitude_m: number): number
  speed_of_sound(altitude_m: number): number
  estimate_cd_from_fineness(fineness_ratio: number): number

  /**
   * J-F-G.1 (2026-06-05) — Trim L/D estimate from DesignSpec.
   *
   * Returns the 1-g trim lift-to-drag ratio at the requested
   * (Mach, altitude). The wizard's Range badge (Stage 1.2 Design
   * Constraints) consumes this via `deriveTrimLdFromSpec` in
   * `web/src/composers/familyDesignProfile.ts` for the seven
   * "horizontal" tactical families, replacing the pre-J-F-G
   * `LIFT_TO_DRAG_BY_FAMILY[family]` lookup table that ignored
   * geometry entirely (partial Rule #37 violation).
   *
   * Composes the canonical aero building blocks (Barrowman wing/
   * fin/nose contributions + Polhamus + Allen-Perkins body
   * cross-flow + Anderson §5.4 Oswald drag polar). ±20 % declared
   * budget vs the 6-DoF `mission_envelope.max_range_m` truth.
   *
   * Returns 0.0 on degenerate spec (mass ≤ 0, diameter ≤ 0,
   * mach ≤ 0, no lifting surfaces). The consumer treats 0 as
   * "fall back to family constant" — keeps the wizard responsive
   * on partial drafts while consuming the derived L/D when
   * complete.
   *
   * @param spec       Full DesignSpec (mass + geometry + wings + fins)
   * @param mach       Mach number for the aero evaluation point
   * @param altitude_m Altitude for atmo properties (default 0 = sea level)
   */
  derive_trim_ld(spec: DesignSpec, mach: number, altitude_m: number): number

  // Valid range (N4 physics sliders)
  valid_range_for_field(field_path: string, spec: DesignSpec): FieldRange

  // Cross-stage coupling (N7)
  check_couplings(vehicle: DesignSpec, mission: MissionSummary, gnc: GncSummary): CouplingViolation[]

  // Sprint 2 — Control authority (GAPS §3 + §7)
  compute_control_authority(spec: DesignSpec, opts: ControlAuthorityOptions): ControlAuthorityResult

  // Sprint 3 — Actuator sizing chain (GAPS §4)
  ActuatorMatchVerdict: typeof ActuatorMatchVerdict
  evaluate_actuator_match(cap: ActuatorCapability, opts: ActuatorSizingOptions): ActuatorSizingResult

  // Sprint 4 — Max-Q envelope check (GAPS §6.2)
  StructuralClass: StructuralClassWireNamespace
  QEnvelopeVerdict: QEnvelopeVerdictWireNamespace
  evaluate_q_envelope(
    max_q_pa: number,
    sclass: EmbindEnumValue<StructuralClass>,
  ): QEnvelopeWireResult
  q_threshold_for_class(sclass: EmbindEnumValue<StructuralClass>): number

  // Per-surface diagnostics
  nose_contribution(nose: NoseConeGeom): AeroContribution
  fins_contribution(fins: FinSetGeom, body_diameter_at_fins_m: number, d_ref_m: number): AeroContribution

  // Wing lift (lifting-surface estimator). Present only after the WASM module
  // is rebuilt with the wing bindings; until then the TS mirror in
  // web/src/lib/wingLift.ts is the live-preview source (MOCK_DEBT::wing-lift-wasm-rebuild).
  wing_contribution?(wing: WingSetGeom, mach: number, d_ref_m: number): AeroContribution
  wing_lift_curve_slope_per_rad?(wing: WingSetGeom, mach: number): number
  wing_total_area_m2?(wing: WingSetGeom): number
  wing_aspect_ratio?(wing: WingSetGeom): number
  wing_mac_m?(wing: WingSetGeom): number
  wing_cn_increment?(wing: WingSetGeom, mach: number, alpha_rad: number, d_ref_m: number): number
  wing_ca_increment?(wing: WingSetGeom, mach: number, alpha_rad: number, d_ref_m: number): number

  // R4.1 — Runtime Simulator surface.
  ControlMode: typeof ControlMode
  createDefaultSimulator(cfg: SimConfig): Simulator

  /**
   * J-CINEMA.1.1 (Rule #85 spec_in_constructor) — build the runtime
   * Simulator from the user's authored vehicle instead of the default
   * factory rocket. Option (د) pragmatic-swap: the four DesignSpec scalars
   * (mass_dry + payload / propellant / peak thrust / burn time) are swapped
   * into the Qabthah1 synthetic baseline; the aero grid + inertia tensor
   * stay synthetic (MOCK_DEBT::cinema-live-aero-from-default-factory-
   * synthetic). With the factory-default spec this is bit-exact with
   * createDefaultSimulator (Rule #20).
   */
  createSimulatorFromSpec(spec: DesignSpec, cfg: SimConfig): Simulator

  /**
   * J-CINEMA.1.1-AERO-C (Option C closure) — build the runtime Simulator
   * from BOTH the user's DesignSpec scalars (mass / thrust / burn — option
   * د carries) AND the catalog-truth aero grid + reference areas + inertia
   * tensor + CG positions (fetched via
   * `GET /api/rockets/{rocket_id}/wasm-aero-config`). Closes
   * MOCK_DEBT::cinema-live-aero-from-default-factory-synthetic for SAVED
   * vehicles — Cinema Live ↔ /api/runs KPI parity holds at the saved-
   * vehicle level (Rule #51 truth source + Rule #85 spec_in_constructor +
   * aero_in_constructor mechanisms).
   *
   * When `aero` carries empty arrays + zero scalars the build is
   * bit-equivalent to `createSimulatorFromSpec` (Rule #20). Optional in
   * the type so callers can feature-detect with `typeof`.
   */
  createSimulatorFromSpecAndAero?(
    spec: DesignSpec,
    aero: WasmAeroOverrides,
    cfg: SimConfig,
  ): Simulator
}

// ---------------------------------------------------------------------------
// J-CINEMA.1.1-AERO-C (Option C closure) — Embind value-object mirror of
// `jihad::sim::DefaultSimAeroOverrides`. Field names are camelCase to match
// the Embind binding registered in `wasm_sim_bindings.cpp`. The TS DTO
// emitted by the server's `GET /api/rockets/{id}/wasm-aero-config` uses
// snake_case (matching the existing rockets-endpoint convention); the
// Cinema's sim-api client (`fetchWasmAeroConfig`) snake_case→camelCase
// converts before passing into the WASM function.
//
// Empty arrays + zero scalars ⇒ build behaves like `createSimulatorFromSpec`
// (no aero override applied — backward-compat fall-through for tests).
// ---------------------------------------------------------------------------
export interface WasmAeroOverrides {
  machAxis: number[]
  alphaAxisDeg: number[]
  caGrid: number[]   // row-major, Mach-major
  cnGrid: number[]
  cmGrid: number[]
  sRefM2: number
  lRefM: number
  dBodyM: number
  ixxFullKgM2: number
  iyyFullKgM2: number
  izzFullKgM2: number
  ixxEmptyKgM2: number
  iyyEmptyKgM2: number
  izzEmptyKgM2: number
  xcgFullM: number
  xcgEmptyM: number
}

/** Empty WasmAeroOverrides — every field zero / empty array. The C++
 *  factory treats this as "no override" and falls through to the
 *  scalar-only Option (د) path. Used by `useSimLoop` when no aero
 *  config has been fetched yet (Rule #20 — opt-in override). */
export function emptyWasmAeroOverrides(): WasmAeroOverrides {
  return {
    machAxis: [],
    alphaAxisDeg: [],
    caGrid: [],
    cnGrid: [],
    cmGrid: [],
    sRefM2: 0,
    lRefM: 0,
    dBodyM: 0,
    ixxFullKgM2: 0,
    iyyFullKgM2: 0,
    izzFullKgM2: 0,
    ixxEmptyKgM2: 0,
    iyyEmptyKgM2: 0,
    izzEmptyKgM2: 0,
    xcgFullM: 0,
    xcgEmptyM: 0,
  }
}

// ---------------------------------------------------------------------------
// Factory function type (the default export of jihad_core.js)
// ---------------------------------------------------------------------------
export type JihadCoreFactory = () => Promise<JihadCoreModule>

// ---------------------------------------------------------------------------
// Default DesignSpec (matches C++ default member initializers)
// ---------------------------------------------------------------------------
export function defaultFinSetGeom(): FinSetGeom {
  return {
    count: 4,
    root_chord_m: 0.20,
    tip_chord_m: 0.10,
    semi_span_m: 0.12,
    sweep_length_m: 0.05,
    position_from_nose_m: 1.70,
  }
}

export function defaultWingSetGeom(): WingSetGeom {
  return {
    count: 2,
    root_chord_m: 0,
    tip_chord_m: 0,
    span_m: 0,
    sweep_deg: 0,
    position_from_nose_m: 0,
    incidence_deg: 0,
  }
}

export function defaultDesignSpec(): DesignSpec {
  return {
    nose: { shape: NoseShape.Ogive, length_m: 0.30, base_diameter_m: 0.155 },
    body: { length_m: 1.50, diameter_m: 0.155 },
    fins_tail: defaultFinSetGeom(),
    has_canard: false,
    fins_canard: { count: 0, root_chord_m: 0, tip_chord_m: 0, semi_span_m: 0, sweep_length_m: 0, position_from_nose_m: 0 },
    has_wing: false,
    wing: defaultWingSetGeom(),
    mass_dry_kg: 80.0,
    mass_propellant_kg: 50.0,
    // J-R7.10.6 — default 0 keeps every legacy unit-test golden + every
    // pre-J-R7.10.6 fixture bit-exact (Rule #20). Real composers set this
    // from draft.payloadMassKg.
    payload_mass_kg: 0.0,
    xcg_dry_m: 1.20,
    xcg_full_m: 1.50,
    thrust_max_N: 1900.0,
    burn_time_s: 6.0,
  }
}
