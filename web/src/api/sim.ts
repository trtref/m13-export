/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
/**
 * /api/runs + /ws/telemetry client.
 *
 * Bridges the C++-backed FastAPI server to the UI's `TelemetryDataset`.
 * The server speaks NED + quaternion + flight-phase enums; the UI wants
 * lat/lon/alt/g/q/pitch/yaw/roll plus a phase string. `mapRunResponse()`
 * is the single source of truth for that conversion.
 */
import { api, wsUrl, RUN_TIMEOUT_MS, LONG_RUN_TIMEOUT_MS } from "./client";
import {
  postCancellableRun,
  type CancellableRunTransportOptions,
} from "./runCancellation";
export { createRunOperationId } from "./runCancellation";
import type {
  GncTraceSample,
  GncTraceVec3,
  GncTraceVec4,
  GroundSurfaceKind,
  TelemetryDataset,
  TelemetrySample,
} from "@/lib/mock-telemetry";
export type { GroundSurfaceKind } from "@/lib/mock-telemetry";
import type {
  SensorSelectionSpec,
  ActuatorFaultInjection,
  EngineFaultInjection,
  FcsFault,
  CommsFault,
  PowerFault,
  EnvironmentFault,
  RecontactTrackingFault,
  PlumeImpingementFault,
  TumbleFault,
  SeparationFault,
  PogoFault,
  GuidanceOutputCompositionName,
  GuidanceOutputDomainName,
  GuidanceReferencePackageBinding,
  FrgExecution,
  FrgCausalControlProfileDraft,
  GncDiscreteCommandsSpec,
} from "@/types/gnc";
import {
  DEFAULT_INTEGRATION_FRAME,
  type IntegrationFrame,
  type MissionType,
} from "@/types/simulationScenario";
import type { LauncherSelection } from "@/types/launcherConfig.generated";
import {
  DEFAULT_ROUND_EARTH_GRAVITY_MODEL,
  DEFAULT_SIM_DT_S,
  DEFAULT_SIM_INTEGRATOR,
  type Integrator,
  type RoundEarthGravityModel,
} from "@/types/sim";
import { applyGncModeAuthority } from "@/composers/frgRuntimeParams";
import { resolveHighMachCorrections } from "@/types/highMachPolicy.generated";
// J-R7.RULE57.D7 — shared NED → geographic projection (auto-switches
// flat-earth → spherical at 100 km / 85° latitude, never silently
// clamps cos(lat) at the poles).
import { nedToGeographic } from "@/lib/geo-projection";
// J-EXPERT-D7.RULE91 (2026-06-05) — Rule #91 Multi-Stage Event Preservation.
// `detectStageEvents` walks the snapshot stream for mass + thrust
// discontinuities (cold-stage separation, fairing/drop-tank, multi-stage
// ignition + burnout, pulse boundaries, dual-thrust boost→sustain).
// `stageEventIndices` extracts the sorted+deduped sample indices into
// `meta.stageEventIndices` so the downsampler (Plotly + Cesium) can pin
// them through the 10 K-cap stride.
import {
  detectStageEvents,
  stageEventIndices,
} from "@/lib/stageEventDetection";

// ── Server schemas (mirror m13_py/server/schemas.py) ────────────────────────

export type TargetProfile = "mcu" | "linux" | "accelerated";
export interface SnapshotOut {
  t: number;
  /** Provenance for a terminal sample reconstructed inside the final tick. */
  terminal_interpolated?: boolean;
  terminal_interpolation_fraction?: number;
  pos_ned: [number, number, number];
  vel_ned: [number, number, number];
  /** Active plant gravity at this sample, in launch NED (m/s²). */
  gravity_ned_m_s2: [number, number, number];
  quat: [number, number, number, number];
  omega_body: [number, number, number];
  mass: number;
  /** Height above the launch origin (m), not an absolute terrain datum. */
  altitude: number;
  /** Live WGS84 ellipsoidal height (HAE, m) on the round-Earth path. */
  geodetic_altitude_m?: number | null;
  /** Live mean-sea-level altitude used by atmosphere/GNC on ECEF runs. */
  altitude_msl_m?: number | null;
  /** Integrated reference-point/CG height above the configured collision
   * surface (m), not finite-body clearance. See `ground_surface_kind` for
   * route-DEM vs compatibility-shell provenance. */
  ground_clearance_m?: number | null;
  /** Collision/clearance surface provenance for this row. */
  ground_surface_kind?: GroundSurfaceKind | null;
  has_geodetic_altitude?: boolean;
  has_altitude_msl?: boolean;
  mach: number;
  dynamic_pressure: number;
  density?: number;
  temperature?: number;
  speed_of_sound?: number;
  thrust: number;
  mass_flow?: number;
  motor_on: boolean;
  /** Zero-based active flight configuration from the native mass model. */
  current_stage?: number;
  /** Number of authored configurations participating in this run. */
  num_stages?: number;
  /** True only on the native discontinuity row that executed separation. */
  stage_separation_event?: boolean;
  alpha?: number;
  beta?: number;
  CA?: number;
  CN?: number;
  CM?: number;
  /** Static/base contribution to CM from the native aerodynamic model. */
  CM_static?: number;
  /** Pitch-rate damping contribution to CM from the native model. */
  CM_damping?: number;
  /** Control-surface contribution to CM from the native model. */
  CM_control?: number;
  /** Fixed aero-reference-station to live-CG transfer contribution to CM. */
  CM_reference_transfer?: number;
  /** Required native wind-axis drag telemetry (N). Missing means a broken
   * C++ → pybind → Python contract, never a physical 0 N fallback. */
  drag_force_n: number;
  forces_body?: [number, number, number];
  separation_device_force_body_n?: [number, number, number];
  separation_device_moment_body_nm?: [number, number, number];
  moments_body?: [number, number, number];
  /** Native plant pitch inertia Iyy (kg*m^2), for expert diagnostics. */
  pitch_inertia_kg_m2?: number;
  /** Native executed pitch angular acceleration qdot (rad/s^2). */
  pitch_angular_accel_rad_s2?: number;
  flight_phase: number;
  fin_deflections: number[];
  fin_pos_saturated?: boolean[];
  fin_rate_saturated?: boolean[];
  any_saturated?: boolean;
  motor_anomaly?: boolean;
  structural_enabled?: boolean;
  structural_estimate_kind?:
    | "disabled"
    | "rigid_body_resultant_advisory"
    | "qualified_section_resultants";
  structural_margin_available?: boolean;
  structural_envelope_violated?: boolean;
  bending_stress_margin?: number | null;
  axial_stress_pa?: number | null;
  bending_stress_pa?: number | null;
  torsional_shear_pa?: number | null;
  combined_von_mises_stress_pa?: number | null;
  structural_wall_thickness_m?: number | null;
  structural_outer_radius_m?: number | null;
  structural_stage_index?: number | null;
  /**
   * GEODETIC_TARGET_ECEF_MASTER_PLAN §6 / §233-234 (Phase 3, item 10) —
   * dual-frame history: the launch-tangent geodetic companion to `pos_ned`,
   * `[lat_deg, lon_deg, alt_m_HAE]`. Present only when the run carried a
   * complete launch origin (`launch_latitude_deg` + `launch_longitude_deg`);
   * omitted/undefined on legacy / relative / no-launch-site runs (no
   * fabricated origin). Derived display value (NED→geodetic), not in-engine
   * round-earth state; alt is WGS84-ellipsoidal (HAE).
   */
  geodetic_lla?: [number, number, number] | null;
}

/**
 * R3.8.4 + R3.8.5 — Launch initial-condition discriminator.
 *
 * Mirror of `py_glue/m13_py/server/schemas.py::LaunchModeSpec`. The flat
 * carrier_* + vessel_* + launcher_* fields ride along regardless of
 * `mode`; the server consumes only the subset relevant for the active
 * mode (so the wizard can keep the user's previous Air-launch settings
 * around when the picker flips to Ground without losing data).
 *
 * @req SR-AER-AIR-LAUNCH-001 SR-AER-SHIP-LAUNCH-001
 */
export interface LaunchModeRequestBase {
  mode: "ground" | "air" | "ship";
  // Air-launch fields (R3.8.4)
  carrier_altitude_m?: number;
  carrier_speed_mps?: number;
  carrier_heading_deg?: number;
  carrier_pitch_deg?: number;
  carrier_bank_deg?: number;
  release_pitch_offset_deg?: number;
  release_heading_offset_deg?: number;
  release_separation_mps?: number;
  drop_delay_s?: number;
  // Ship-launch fields (R3.8.5)
  deck_altitude_m?: number;
  vessel_heading_deg?: number;
  vessel_speed_mps?: number;
  vessel_pitch_deg?: number;
  vessel_roll_deg?: number;
  canister_eject_velocity_mps?: number;
  launcher_elevation_deg?: number;
  launcher_azimuth_deg?: number;
  // J-R7.59.8 — v2.1 launcher taxonomy (Rule #14 run-wire parity). These exist
  // on `schemas.LaunchModeSpec` (the Python run wire), `missions.MissionLaunchModeSpec`
  // (the draft wire) and `mission.ts::LaunchModeSpec` (the TS draft) but were
  // MISSING here on the TS RUN wire. `useSimStore` forwards the whole
  // `mission.draft.launchMode` object verbatim as `RunRequest.launch_mode`, so
  // when Page 2.3's LauncherTypePicker authors a `launcher_type`, it rode the
  // wire untyped (TS structural typing tolerated the extra keys, but the run
  // contract was incomplete — a latent F10 drift). `LauncherArchetype` is the
  // SSOT 10-archetype union from `@/types/rocket` (no 4th re-declaration —
  // Rule #23). null/omitted ⇒ legacy mode-driven path (bit-exact).
}

/** Rule #115: run-wire launcher discriminator + payload stay correlated. */
export type LaunchModeRequest = LaunchModeRequestBase & LauncherSelection;

// ─── J-R7.1.2 — GNC tuning param payloads ────────────────────────────────────
//
// Mirror of :class:`schemas.{Guidance,Control,Navigation,Allocation}Params`
// on the server. Each field is optional; omitted ⇒ C++ canonical default.
//
// @req SR-GUI-WIRE-001 SR-CTL-WIRE-PARAMS-001
// @req SR-NAV-WIRE-PARAMS-001 SR-ALLOC-WIRE-PARAMS-001
// ─────────────────────────────────────────────────────────────────────────────

/** Optional knobs forwarded to the guidance factory. */
export interface GuidanceParamsRequest {
  /** Effective navigation ratio N for PN/APN (typical 3-5). */
  pn_gain?: number;
  /** Maximum lateral acceleration command (m/s²). */
  accel_cmd_max?: number;
  /** Optimal-PN N' (Bryson 1969). */
  optimal_pn_n_prime?: number;
  /** Boost pitch-program mode: 'gravity-turn' (default, Zarchan Ch.12),
   * 'programmed' (θ(t) ramp γ₀→burnout, Zarchan Ch.24), or 'tabulated'
   * (multi-point θ(t) lookup, piecewise-linear + clamp-hold). γ₀ seeded from
   * launch_pitch_deg. */
  pitch_program_mode?: "gravity-turn" | "programmed" | "tabulated";
  /** Programmed-mode pitch above horizon (deg) at burnout. [-90, 90]. */
  pitch_program_burnout_pitch_deg?: number;
  /** Tabulated-mode schedule knot times (s, relative to boost start), strictly
   * increasing, ≤256 points. Paired 1:1 with pitch_program_schedule_deg. */
  pitch_program_schedule_s?: number[];
  /** Tabulated-mode schedule pitch above horizon (deg) at each knot. [-90, 90]
   * (Rule #32). Paired 1:1 with pitch_program_schedule_s. */
  pitch_program_schedule_deg?: number[];
  /** Optional tabulated-mode bearing/yaw (deg clockwise from north), sharing
   * pitch_program_schedule_s knots. Omitted keeps target-derived bearing. */
  pitch_program_bearing_schedule_deg?: number[];
  /** Bang-Bang RCS tunables (Wertz §18.6): λ / U_max (m/s²) / ε (m/s). */
  bang_bang_lambda?: number;
  bang_bang_u_max_mps2?: number;
  bang_bang_epsilon?: number;
  /** Zarchan §8 LOS-rate fading-memory filter cutoff (Hz) for PN/APN.
   * Unset ⇒ server applies the realistic 5.0 Hz default; explicit 0.0 ⇒
   * filter disabled (deliberate zero-lag). */
  los_rate_filter_cutoff_hz?: number;
  // ── J-R7.GUIDANCE-PARAMS — tunables for the 5 backends that previously
  // ran on bare C++ defaults (closes guidance-config-params-ui-reach). ──
  /** CLOS beam-rider PD gains (Kp / Kd). */
  clos_kp?: number;
  clos_kd?: number;
  /** Integrated guidance-control PN gain + angular-accel limit (rad/s²). */
  igc_n?: number;
  igc_angular_accel_max_rad_s2?: number;
  /** Impact-angle gains N₁ / N₂ + desired terminal flight-path angle (deg). */
  impact_angle_n1?: number;
  impact_angle_n2?: number;
  impact_angle_gamma_deg?: number;
  /** Sliding-mode guidance robust gain K + boundary-layer thickness Φ. */
  smc_k?: number;
  smc_phi?: number;
  /** Pure-pursuit / lead-collision heading-rate gain K (rad/s). */
  pure_pursuit_k?: number;
  // ── J-CRUISE-ALT — cruise level-hold altitude (CruiseGuidance, J-AIR.3).
  // Closes the Rule #16 orphan: schemas.GuidanceParams + _make_cruise_config
  // already accept/consume these, but no UI authored them until Stage 3.3's
  // cruise altitude-hold panel. Omitted ⇒ the law holds the altitude captured
  // at guidance handoff (C++ CruiseConfig default, bit-exact). ──
  /** Cruise level-hold altitude (m AGL). Range [0, 30000] server-side; the
   * Stage 3.3 slider offers a [0, 12000] subset (Rule #14 + #32). */
  cruise_altitude_m?: number;
  /** Sea-skim hold altitude (m) — a low terrain/sea-following band that
   * overrides cruise_altitude_m (anti-ship / land-attack). Range [0, 5000].
   * Unset / 0 ⇒ disabled. */
  sea_skim_altitude_m?: number;
  // ── J-M130-FIX2 — boost-phase climb / hold altitude (BoostAltHoldGuidance,
  // the M130 _altitude_autopilot mirror). During motor burn the q̄-scaled PID
  // lofts the nose to reach + hold this MSL altitude; the program's `burnout`
  // guard hands off to the PN terminal segment. Omitted ⇒ capture the altitude
  // at the first guided call (C++ BoostAltHoldConfig default, bit-exact). ──
  /** Boost climb / hold height above launch (m AGL). Range [0, 60000]. */
  boost_alt_hold_altitude_m?: number;
  /** J-BOOST-ALT-HOLD-CASCADE-ROUTE — BoostAltHoldGuidance output routing
   * (Rule #18). false / omitted ⇒ cascade path (accel twin drives autopilot+
   * allocator); true ⇒ direct fin write (M130 _altitude_autopilot literal,
   * opt-in for airframes tuned to M130 kp_per_qbar_kgf). */
  boost_alt_hold_direct_fin_output?: boolean;
  /** J-QABTHAH1-WINGLESS-FIX — M130 altitude-hold PID proportional gain
   * (rad per unit norm-err per kgf/cm² of q̄). Default 0.15075. */
  boost_alt_hold_kp?: number;
  /** M130 altitude-hold PID integral gain. Default 0.034. */
  boost_alt_hold_ki?: number;
  /** M130 altitude-hold PID derivative gain. Default 0.25. */
  boost_alt_hold_kd?: number;
  /** M130 altitude-hold PID output saturation (rad). Default 0.174533 (10°). */
  boost_alt_hold_cmd_limit_rad?: number;
  /** J-QABTHAH1-BOOST-RATE-LOOP — inner body-pitch-rate damping gain for
   * BoostAltHoldGuidance (rad fin per rad/s pitch rate). Default 0 ⇒ inert. */
  boost_alt_hold_k_rate_damp?: number;
  // ── J-M130-FIX3 — biased-PN + impact-angle knobs (PnBiasedGuidance, the
  // M130 pn2 mirror). The Bref bias integrator lofts the round from launch
  // then converges to pure PN at the desired terminal flight-path angle.
  // Omitted ⇒ C++ PnBiasedConfig defaults (bit-exact). ──
  /** Desired terminal flight-path angle (deg, up-positive; negative = dive). Range [-89, 89]. */
  impact_angle_deg?: number;
  /** Bref bias-decay time constant (s). Range (0, 60]. */
  tau_bias_s?: number;
  // ── J-R7.RULE55.2 (D3) — Equilibrium-glide L/D for GlideGuidance.
  // Closes a sibling Rule #16 orphan to the cruise-altitude pair above:
  // the persist (gnc_config.GuidanceConfig.lift_drag_ratio) + run-wire
  // (schemas.GuidanceParams.lift_drag_ratio) + factory (gnc_factories.
  // _make_glide_config) + C++ (GlideConfig.lift_drag_ratio) chain all
  // exist, but nothing on the UI side authored the value so every glide
  // run used the C++ MVP default (3.0) regardless of vehicle class.
  // F55 wider-scope: this gap was invisible to the Rule #55 gate because
  // the gate only inspected `buildRunRequestPayload` (the outer payload
  // helper), not the inline guidance_params IIFE inside
  // useSimStore.runSim where the actual field-by-field forwarding happens.
  // Range [0.5, 20.0] server-side; the Stage 3.3 slider offers a
  // [0.5, 12.0] subset (Rule #14 + #32). Unset ⇒ C++ default 3.0.
  /** Equilibrium-glide L/D for GlideGuidance (sets the Sänger best-glide
   * slope γ = atan(1/(L/D))). Sounding rockets ~2, dart projectiles ~5,
   * spike/swarm gliders ~10. C++ default 3.0 (matches glide_solver.hpp). */
  lift_drag_ratio?: number;
  // ── J-INFLUENCE.3.UI — accel-path guidance gains (Rule #99) ──────────────
  // Before 2026-06-12 these gains lived as hard-coded literals in
  // guidance.cpp (0.5 / 1.5 / 2.0). The attitude-path siblings (k_alt /
  // k_vz / k_gamma) only fed the quat path; under the default three-loop
  // autopilot the accel path was insensitive to any operator tuning — a
  // dual-path silent backdoor. Each is now operator-tagged in Pydantic
  // (schemas.GuidanceParams) and consumed by the cruise + glide factories.
  // Unset ⇒ C++ default = legacy literal ⇒ bit-exact (Rule #20).
  /** Cruise accel-path altitude PD gain (m/s² per m). C++ default 0.5. Range [0, 10]. */
  k_alt_accel_mps2_per_m?: number;
  /** Cruise accel-path vertical-rate damping gain (m/s² per m/s). C++ default 1.5. Range [0, 10]. */
  k_vz_accel_mps2_per_mps?: number;
  /** Glide / cruise-dive accel-path γ-tracking gain (dimensionless × g). C++ default 2.0. Range [0, 20]. */
  k_gamma_accel?: number;
  // ── J-GUIDANCE-ATT-GAINS (2026-07-10) — attitude-path gains (Rule #99).
  // Twins of the accel-path gains above for the attitude / quaternion path.
  // Consumed by ``gnc_factories._make_{glide,cruise,pn_biased}_config``.
  // Each absent ⇒ C++ default ⇒ pre-fix trajectory bit-identical (Rule #20).
  /** CruiseGuidance attitude-path trim α (deg). C++ default 3.0. */
  cruise_alpha_trim_deg?: number;
  /** CruiseGuidance attitude-path altitude-hold gain (rad α per m). C++ default 0.002. */
  cruise_k_alt?: number;
  /** CruiseGuidance attitude-path climb-rate damping (rad α per m/s). C++ default 0.02. */
  cruise_k_vz?: number;
  /** CruiseGuidance integral-as-trim gain (rad α per m·s). C++ default 0.0 (pure PD). */
  cruise_k_i?: number;
  /** GlideGuidance attitude-path trim α (deg). C++ default 4.0. */
  glide_alpha_trim_deg?: number;
  /** GlideGuidance attitude-path γ-tracking gain (dimensionless). C++ default 0.5. */
  glide_k_gamma?: number;
  /** PnBiasedGuidance nose trim added to commanded elevation (deg). C++ default 0.0. */
  pn_biased_alpha_trim_deg?: number;
  /** PnBiasedGuidance attitude-twin influence (rad per m/s²). C++ default 0.02. */
  pn_biased_k_att_rad_per_mps2?: number;
  /** PnBiasedGuidance attitude-twin bias envelope (rad). C++ default 0.349 ≈ 20°. */
  pn_biased_att_bias_limit_rad?: number;
}

/** Optional knobs forwarded to the autopilot factory. */
export interface ControlParamsRequest {
  /** Outer-loop proportional gain — pid-cascade only. */
  pid_kp?: number;
  /** Outer-loop integral gain — pid-cascade only. */
  pid_ki?: number;
  /** Outer-loop derivative gain — pid-cascade only. */
  pid_kd?: number;
  // J-UI-REACH-PH1.2 — Per-axis PID rate-loop overrides. Two-stage
  // precedence applied by gnc_factories._apply_pid_gains:
  //   pid_kp/ki/kd (broadcast) → {kp,ki,kd}_{pitch,yaw,roll} (per-axis wins).
  // Omitting a per-axis field falls through to the broadcast value
  // (or the C++ default if the broadcast is also omitted). Bit-exact
  // backward compatible when all per-axis fields are undefined.
  /** Pitch-rate Kp override. undefined ⇒ broadcast ⇒ C++ default. */
  kp_pitch?: number;
  /** Pitch-rate Ki override. */
  ki_pitch?: number;
  /** Pitch-rate Kd override. */
  kd_pitch?: number;
  /** Yaw-rate Kp override. */
  kp_yaw?: number;
  /** Yaw-rate Ki override. */
  ki_yaw?: number;
  /** Yaw-rate Kd override. */
  kd_yaw?: number;
  /** Roll-rate Kp override. */
  kp_roll?: number;
  /** Roll-rate Ki override. */
  ki_roll?: number;
  /** Roll-rate Kd override. */
  kd_roll?: number;
  // J-UI-REACH-PH2.1 — Outer attitude-loop tuning (cascade middle layer).
  // The C++ ``PIDCascadeParams`` middle layer (Accel → Attitude → Rate).
  // Each ``undefined`` ⇒ C++ canonical default ⇒ bit-exact pre-PH2.1.
  /** Outer attitude P gain pitch. undefined ⇒ C++ default 4.0. */
  k_att_pitch?: number;
  /** Outer attitude P gain yaw. */
  k_att_yaw?: number;
  /** Outer attitude P gain roll. */
  k_att_roll?: number;
  /** Outer attitude I gain pitch (closes structural SS error). */
  k_att_i_pitch?: number;
  /** Outer attitude I gain yaw. */
  k_att_i_yaw?: number;
  /** Outer attitude I gain roll. */
  k_att_i_roll?: number;
  /** Attitude integrator anti-windup clamp roll (rad·s). undefined ⇒ 1.0. */
  att_integrator_clamp_roll?: number;
  /** Attitude integrator anti-windup clamp pitch. */
  att_integrator_clamp_pitch?: number;
  /** Attitude integrator anti-windup clamp yaw. */
  att_integrator_clamp_yaw?: number;
  /** Attitude integrator leak rate (Hz). undefined ⇒ 0 (pure integrator). */
  att_integrator_leak_hz?: number;
  /** Outer-loop body-rate command saturation (rad/s). undefined ⇒ 5.0. */
  omega_cmd_max?: number;
  // J-UI-REACH-PH2.2 — Rate-loop filter + saturation + clamp tuning.
  // Inner-loop gyro LPF + per-axis Vector3 saturation/clamp. Each
  // ``undefined`` ⇒ C++ canonical default ⇒ bit-exact pre-PH2.2.
  /** Rate-loop LPF alpha (legacy fixed-α). undefined ⇒ C++ default 0.7. */
  omega_lpf_alpha?: number;
  /** Rate-loop LPF cutoff Hz (Zarchan dt-aware). undefined ⇒ 0 ⇒ legacy α path. */
  omega_lpf_cutoff_hz?: number;
  /** Rate-loop moment saturation roll (N·m). undefined ⇒ C++ default 0.5. */
  moment_max_roll?: number;
  /** Rate-loop moment saturation pitch (N·m). undefined ⇒ 5.0. */
  moment_max_pitch?: number;
  /** Rate-loop moment saturation yaw (N·m). undefined ⇒ 5.0. */
  moment_max_yaw?: number;
  /** Rate-loop integrator clamp roll (rad·s). undefined ⇒ 1.0. */
  integrator_clamp_roll?: number;
  /** Rate-loop integrator clamp pitch (rad·s). undefined ⇒ 5.0. */
  integrator_clamp_pitch?: number;
  /** Rate-loop integrator clamp yaw (rad·s). undefined ⇒ 5.0. */
  integrator_clamp_yaw?: number;
  // J-ALPHA-AUTH — alpha-hold authority (pitch/yaw). Gives the cascade the
  // moment authority to sustain a commanded angle-of-attack against the
  // weathercock (static-stability) restoring moment. All four operator knobs
  // default 0/OFF ⇒ bit-exact legacy (Rule #20). The four aero terms
  // (cm_alpha_per_rad, cn_beta_per_rad, ref_area_m2, ref_length_m) are
  // catalog-derived at runtime (Rule #37, expert_excluded) — typed here for
  // schema parity (Rule #14) but not emitted by the standard wizard wire.
  /** Trim feed-forward gain k_ff∈[0,1]. undefined/0 ⇒ OFF (no trim moment). */
  alpha_trim_ff_gain?: number;
  /** q̄-scaled integrator authority coeff c_i. undefined/0 ⇒ static clamp only. */
  integral_authority_qbar_coeff?: number;
  /** q̄-scaled moment-saturation coeff c_m. undefined/0 ⇒ static moment_max only. */
  moment_max_qbar_coeff?: number;
  /** Feed-forward α/β magnitude limit (rad). undefined ⇒ C++ default 0.349 (≈20°). */
  alpha_ff_limit_rad?: number;
  /** Expert: pitch static-stability derivative Cm_α (per rad). Runtime-derived. */
  cm_alpha_per_rad?: number;
  /** Expert: yaw static-stability derivative Cn_β (per rad). Runtime-derived. */
  cn_beta_per_rad?: number;
  /** Expert: aerodynamic reference area (m²). Runtime-derived. */
  ref_area_m2?: number;
  /** Expert: aerodynamic reference length (m). Runtime-derived. */
  ref_length_m?: number;
  // J-CTRL-ALT-HOLD — control-layer altitude-hold PID (moved out of
  // BoostAltHoldGuidance into the pid-cascade controller; Rule #102/#104).
  // Guidance hands the setpoint down (GuidanceCmd.alt_setpoint_m); this loop
  // closes it on fin authority. All undefined/0 ⇒ feature OFF ⇒ bit-exact
  // legacy autopilot (Rule #20). Mirrors Python ControlParams.alt_hold_*.
  /** Altitude-hold P gain per norm-err per kgf/cm² q̄. undefined/0 ⇒ OFF. */
  alt_hold_kp_per_qbar?: number;
  /** Altitude-hold integral coeff. undefined/0 ⇒ OFF. */
  alt_hold_ki?: number;
  /** Altitude-hold derivative coeff. undefined/0 ⇒ OFF. */
  alt_hold_kd?: number;
  /** Normalised altitude-error scale. undefined ⇒ C++ default 1.8. */
  alt_hold_err_norm_scale?: number;
  /** Integral accumulator clamp. undefined ⇒ C++ default 1.5. */
  alt_hold_integral_clamp?: number;
  /** P-term clamp (rad). undefined ⇒ C++ default 0.15. */
  alt_hold_p_term_clamp_rad?: number;
  /** D-term clamp (rad). undefined ⇒ C++ default 0.3. */
  alt_hold_d_term_clamp_rad?: number;
  /** Inner pitch-rate damping (fin rad per rad/s). undefined/0 ⇒ OFF. */
  alt_hold_k_rate_damp?: number;
  /** Pitch-rate IIR pole. undefined ⇒ C++ default 0.7. */
  alt_hold_rate_filter_beta?: number;
  /** Output clamp (rad). undefined ⇒ C++ default 0.174533 (10°). */
  alt_hold_cmd_limit_rad?: number;
  /** Output mode: true ⇒ emit ControlCmd.fin_cmd_direct (single-loop fin
   * write, runner bypasses the allocator). false/undefined ⇒ fold into the
   * accel/attitude cascade. */
  alt_hold_direct_fin_output?: boolean;
  /** LQR state weight diagonal — length 6 ([δθ; ω]). */
  lqr_q_diag?: number[];
  /** LQR control weight diagonal — length 3 (body moments). */
  lqr_r_diag?: number[];
  // J-CTRL-SDRE — SDRE (State-Dependent Riccati Equation) autopilot tuning.
  // Full-state attitude controller (nonlinear generalization of LQR); the
  // online SD-DARE solve is gated to linux/accelerated profiles (Rule #8).
  // Each undefined ⇒ C++ canonical default ⇒ bit-exact (Rule #20).
  // NOTE: the roll channel is rolled off by the factory (Rule #104) — the
  // authored roll weight is overridden to 0 for tactical bodies with no
  // roll control authority, so the SD-DARE converges.
  /** SDRE attitude state weight diagonal — length 3 ([δθ_roll, δθ_pitch,
   * δθ_yaw]). undefined ⇒ C++ default [10,10,10]. */
  sdre_q_attitude?: number[];
  /** SDRE body-rate state weight diagonal — length 3 ([ω_roll, ω_pitch,
   * ω_yaw]). undefined ⇒ C++ default [1,1,1]. */
  sdre_q_rate?: number[];
  /** SDRE control weight diagonal — length 3 (body moments). undefined ⇒
   * C++ default [1,1,1]. */
  sdre_r_control?: number[];
  /** SDRE online SD-DARE re-solve toggle (Path B). false/undefined ⇒
   * tabulated Path A (mcu-safe). Rejected with 422 on `mcu` boards. */
  sdre_online_solve?: boolean;
  /** J-SDRE-TERMINAL — SDRE per-phase weight schedule toggle. true ⇒ the
   *  controller switches to the *_terminal weights in the terminal phase.
   *  false/undefined ⇒ steady-state weights fly across the whole run. */
  sdre_per_phase_weights?: boolean;
  /** J-SDRE-TERMINAL — terminal-phase attitude weight diagonal (length 3,
   *  applied only when sdre_per_phase_weights=true). Default {2.5,2.5,2.5}. */
  sdre_q_attitude_terminal?: number[];
  /** J-SDRE-TERMINAL — terminal-phase body-rate weight diagonal (length 3).
   *  Default {0.25, 0.25, 0.25}. */
  sdre_q_rate_terminal?: number[];
  /** J-SDRE-TERMINAL — terminal-phase control weight diagonal (length 3).
   *  Default {3, 3, 3}. */
  sdre_r_control_terminal?: number[];
  /** J-HINF-MOMENT-MAX (2026-07-10) — H∞ per-axis body-moment saturation
   *  [M_roll, M_pitch, M_yaw] (N·m, symmetric ±). Default {0.5, 5, 5}. */
  h_infinity_moment_max?: number[];
  // J-R7.CH7.14 — three-loop autopilot tuning (mirrors Python ControlParams).
  /** three-loop outer accel gain K_a. None ⇒ C++ default (1.0). */
  // J-UI-REACH-PH2.3 — three-loop outer accel-loop tuning (Jackson-class).
  // Each undefined ⇒ C++ canonical default ⇒ bit-exact pre-PH2.3.
  /** Outer accel lead time constant T_a (s). undefined ⇒ 0.0 (pure-P). */
  three_loop_t_a?: number;
  /** Outer accel integrator gain K_i_a. undefined ⇒ 0.0 (pure-P). */
  three_loop_k_i_a?: number;
  /** Outer accel integrator anti-windup clamp (m/s). undefined ⇒ 1.0. */
  three_loop_accel_int_clamp?: number;
  /** three-loop rate-command limiter q_cmd_max (rad/s). Bounds the accel-loop
   * rate demand before the rate loop (mirrors pid-cascade omega_cmd_max);
   * prevents the low-q̄ / hand-off departure limit-cycle (Rule #104). 0 ⇒
   * disabled. undefined ⇒ C++ default (5.0). */
  three_loop_q_cmd_max?: number;
  /** three-loop q̄-scheduled accel-authority coeff ((m/s²)/Pa). Caps the
   * lateral accel command to coeff·q̄ (M130 Acc_sat) so low-q̄ apogee coast
   * cannot command an unachievable accel and depart. ≈ S_ref·CN_max/mass
   * (catalog-derived, Rule #37). 0 ⇒ disabled. undefined ⇒ C++ default (0.0). */
  three_loop_accel_authority_qbar_coeff?: number;
  /** three-loop Acc_sat floor (m/s²) when q̄-authority capping is active.
   * undefined ⇒ C++ default (5.0). */
  three_loop_accel_authority_floor_mps2?: number;
  // J-UI-REACH-PH3.1 — INDI operator-tunable knobs. The 3×3 G matrix
  // (control_effectiveness) stays design-time per plan and is owned by
  // IndiInspectorPane (R3.3.9, read-only SVD preview). Each undefined
  // ⇒ C++ canonical default ⇒ bit-exact pre-PH3.1 (Rule #20).
  /** INDI ω̇ LPF cutoff (Hz). undefined ⇒ 50.0. */
  indi_omega_dot_cutoff_hz?: number;
  /** INDI fail-loud on singular G (DAL-B switch). undefined ⇒ false. */
  indi_throw_on_singular_g?: boolean;
  /** INDI moment saturation roll (N·m). undefined ⇒ 0.5. */
  indi_moment_max_roll?: number;
  /** INDI moment saturation pitch (N·m). undefined ⇒ 5.0. */
  indi_moment_max_pitch?: number;
  /** INDI moment saturation yaw (N·m). undefined ⇒ 5.0. */
  indi_moment_max_yaw?: number;
  // J-UI-REACH-PH3.2 — SMC operator-tunable knobs (Sliding-Mode Control
  // controller — NOT the SMC guidance law `smc_k`/`smc_phi` above).
  // Lambda 3×3 stays design_time (built from aero by design_smc).
  // Each undefined ⇒ C++ canonical default ⇒ bit-exact pre-PH3.2.
  /** SMC robust gain K roll (rad/s²). undefined ⇒ 5.0. */
  smc_k_roll?: number;
  /** SMC robust gain K pitch. undefined ⇒ 5.0. */
  smc_k_pitch?: number;
  /** SMC robust gain K yaw. undefined ⇒ 5.0. */
  smc_k_yaw?: number;
  /** SMC boundary-layer Φ roll (rad/s). undefined ⇒ 0.1. */
  smc_phi_roll?: number;
  /** SMC boundary-layer Φ pitch. undefined ⇒ 0.1. */
  smc_phi_pitch?: number;
  /** SMC boundary-layer Φ yaw. undefined ⇒ 0.1. */
  smc_phi_yaw?: number;
  /** SMC linear reaching gain η (scalar). undefined ⇒ 5.0. */
  smc_eta?: number;
  /** SMC moment saturation roll (N·m). undefined ⇒ 0.5. */
  smc_moment_max_roll?: number;
  /** SMC moment saturation pitch (N·m). undefined ⇒ 5.0. */
  smc_moment_max_pitch?: number;
  /** SMC moment saturation yaw (N·m). undefined ⇒ 5.0. */
  smc_moment_max_yaw?: number;
  // J-UI-REACH-PH3.3 — Linear MPC integral attitude trim
  // (J-R7.10.2-INTEGRAL-ARCH-UNIFIED). Closes the ~94% SS-attitude
  // error on damped plants by feeding magnified δθ to the QP gradient.
  // Each undefined ⇒ C++ canonical default ⇒ bit-exact pre-PH3.3.
  /** LMPC attitude-integral gain (dimensionless). 0 ⇒ bypass. undefined ⇒ 0.0. */
  lmpc_attitude_integral_gain?: number;
  /** LMPC integral clamp roll (rad·s). undefined ⇒ 1.0. */
  lmpc_attitude_integral_clamp_roll?: number;
  /** LMPC integral clamp pitch (rad·s). undefined ⇒ 1.0. */
  lmpc_attitude_integral_clamp_pitch?: number;
  /** LMPC integral clamp yaw (rad·s). undefined ⇒ 1.0. */
  lmpc_attitude_integral_clamp_yaw?: number;
  /** LMPC integral leak rate (Hz). undefined ⇒ 0.0 (pure integrator). */
  lmpc_attitude_integral_leak_hz?: number;
  // Expert (API-only, no UI panel — Page 3.4 hides these per Rule #47):
  /** LMPC QP max ADMM iterations. undefined ⇒ 200. */
  lmpc_qp_max_iters?: number;
  /** LMPC QP primal-residual tolerance. undefined ⇒ 1e-6. */
  lmpc_qp_eps_pri?: number;
  /** LMPC QP dual-residual tolerance. undefined ⇒ 1e-6. */
  lmpc_qp_eps_dual?: number;
  /** LMPC QP ADMM penalty ρ. undefined ⇒ 1.0. */
  lmpc_qp_rho?: number;
  three_loop_k_a?: number;
  /** three-loop rate-loop gain K_q. None ⇒ C++ default (1.0). */
  three_loop_k_q?: number;
  /** three-loop damping-loop gain K_d. None ⇒ C++ default (0.5). */
  three_loop_k_d?: number;
  /** three-loop roll-rate damping gain K_roll. None ⇒ C++ default (0.05). */
  three_loop_k_roll?: number;
  /** three-loop per-axis moment saturation [roll, pitch, yaw] N·m. None ⇒
   * C++ default {0.5, 5.0, 5.0}. Raise to the airframe's control authority. */
  three_loop_moment_max?: number[];
  /** J-GNC-CTRL-START-DELAY (Rule #105) — GNC control-start delay t_ctrl (s),
   * the M130 launch-guard equivalent. The runner holds guidance/control/
   * allocation un-fired and the actuators neutral until sim time reaches this
   * value (general to every controller, enforced at the ClosedLoopRunner tick,
   * not the autopilot factory). None ⇒ C++ default 0 (armed from t=0). */
  control_start_delay_s?: number;
}

/** Optional knobs forwarded to the navigation factory. */
export interface NavigationChainStageRequest {
  backend: "ekf15" | "ekf22" | "ukf15" | "ckf15";
  phase: "boost" | "coast" | "terminal" | null;
  enabled: boolean;
}

export interface NavigationParamsRequest {
  /** Native EstimatorChain topology; runtime intentionally consumes stages only. */
  chain?: {
    stages: NavigationChainStageRequest[];
  };
  /** EKF/UKF/CKF process-noise SPECTRAL DENSITIES (not a raw Q diagonal).
   * Consumed by the Kalman backends (J-R7.62): applied dt-safe as
   * Q=diag(density²)·dt. 4 entries [accel_noise_density, gyro_noise_density,
   * accel_bias_random_walk, gyro_bias_random_walk] for ekf15/ukf15/ckf15;
   * 7 (+mag_earth, mag_bias, baro_bias random_walk) for ekf22. */
  ekf_q_diag?: number[];
  /** EKF/UKF/CKF per-sensor measurement VARIANCES (R is isotropic per sensor;
   * σ=√var). Consumed by the Kalman backends (J-R7.62). 3 entries
   * [gps_pos_var, gps_vel_var, baro_var] for ekf15/ukf15/ckf15; 4 (+mag_var)
   * for ekf22. */
  ekf_r_diag?: number[];
  /** Synthetic navigation-sensor RNG seed. Monte Carlo owns this field and
   * assigns base_seed+i; changing it does not change EKF R. */
  sensor_noise_seed?: number;
  /** J-UKF15-SIGMA (2026-07-10) — UKF15 sigma-point spread α. Consumed ONLY
   *  when `navigation_backend === 'ukf15'`. Default 0.1. */
  ukf15_alpha?: number;
  /** J-UKF15-SIGMA — UKF15 prior-knowledge weighting β. Default 2.0. */
  ukf15_beta?: number;
  /** J-UKF15-SIGMA — UKF15 secondary scaling κ. Default 0.0. */
  ukf15_kappa?: number;
  // ── J-EKF15-AIDING (2026-07-10) — EKF15 aiding + FDIR recovery knobs ────
  // Consumed ONLY when `navigation_backend === 'ekf15'` AND sensor mode is
  // library/custom (the ``_apply_ekf15_stability_flooring`` path). Each
  // absent ⇒ the tuned Qabthah1 default (Rule #20 bit-exact legacy).
  /** EKF15 attitude covariance floor (rad; default 0.0175 ≈ 1°). */
  ekf15_cov_floor_att_rad?: number;
  /** EKF15 gyro-bias covariance floor (rad/s; default 0.02 ≈ 1.15°/s). */
  ekf15_cov_floor_gyro_bias_rad_s?: number;
  /** EKF15 accel-bias covariance floor (m/s²; default 0.1). */
  ekf15_cov_floor_accel_bias_m_s2?: number;
  /** EKF15 NHC AoA tolerance (rad; default 0.105 ≈ 6°). */
  ekf15_velocity_attitude_aoa_tol_rad?: number;
  /** EKF15 NHC min activation speed (m/s; default 30). */
  ekf15_velocity_attitude_min_speed_m_s?: number;
  /** EKF15 gravity-leveling accel band around 1 g (m/s²; default 2.0). */
  ekf15_gravity_leveling_accel_tol_m_s2?: number;
  /** EKF15 gravity-leveling measurement σ (m/s²; default 0.5). */
  ekf15_gravity_leveling_sigma_m_s2?: number;
  /** EKF15 FDIR reacquire attitude σ (rad; default 0.5 ≈ 29°). */
  ekf15_reacquire_att_sigma_rad?: number;
  /** EKF15 FDIR reacquire gyro-bias σ (rad/s; default 0.05 ≈ 2.9°/s). */
  ekf15_reacquire_gyro_bias_sigma_rad_s?: number;
  /** EKF15 FDIR sustained-rejection threshold (default 30). */
  ekf15_reacquire_rejection_accum_threshold?: number;
  /** EKF15 FDIR rejection accumulator decay per-tick (default 0.9). */
  ekf15_reacquire_rejection_decay?: number;
  /**
   * Per-sensor noise multiplier (1.0 = nominal). Consumed by the
   * noisy-truth backend to scale the simulated IMU/GPS Gaussian noise.
   * Keys: 'imu_accel', 'imu_gyro', 'gps_pos', 'gps_vel', 'baro', 'mag'.
   */
  sensor_noise_multipliers?: Record<string, number>;
}

/** Optional knobs forwarded to the allocator factory. */
export interface AllocationParamsRequest {
  /** Lower dynamic-pressure switching threshold (Pa). Default 100. */
  blender_q_low_pa?: number;
  /** Upper dynamic-pressure switching threshold (Pa). Default 1000. */
  blender_q_high_pa?: number;
  /**
   * FinAllocator dynamic-pressure floor (Pa) below which the fins emit zero
   * deflection (no authority in near-vacuum / very-low-q). Default 50.
   * Consumed by the `fins` backend + the fin leg of `blended`.
   */
  fin_q_dyn_floor_pa?: number;
  /**
   * Per-fin trim bias [d1, d2, d3, d4] (deg), each in [-30, 30]. Models a
   * rigged / mis-trimmed fin set. Default {0, 0, 0, 0}.
   */
  fin_delta_trim_deg?: number[];
  /**
   * Per-fin effectiveness multiplier [s1, s2, s3, s4], each in [0, 3]. Models
   * a degraded / oversized actuator. Default {1, 1, 1, 1}.
   */
  fin_delta_scale?: number[];
  /**
   * TVC gimbal moment arm (m). Distance from CG to the gimbal pivot; sets
   * the moment produced per radian of gimbal deflection. Default 0.5.
   */
  tvc_l_arm_m?: number;
  /**
   * TVC gimbal deflection limit (deg, symmetric ±). Mechanical stop the
   * allocator clips to. Default 8.
   */
  tvc_gimbal_max_deg?: number;
  /**
   * TVC thrust floor (N) below which the allocator emits zero gimbal
   * deflection (unpowered / tail-off). Default 50.
   */
  tvc_thrust_floor_n?: number;
  /**
   * RCS moment per thruster at 100% duty (N·m). Sets the axis authority —
   * larger ⇒ shorter pulses for the same commanded moment. Default 5.
   */
  rcs_moment_per_thruster_nm?: number;
  /**
   * RCS moment deadband (N·m). Axis commands smaller than this magnitude
   * produce no thruster pulse (bang-bang hysteresis). Default 0.05.
   */
  rcs_deadband_nm?: number;
}

// J-FRG — Inline FRG params wire types (operator-authored from UI).
export interface FrgPhaseGainsWire {
  form: "q_rational" | "q_norm_scalar" | "none";
  k_att_num?: number[];
  k_att_den?: number[];
  k_rate_num?: number[];
  k_rate_den?: number[];
  k_int_num?: number[];
  k_int_den?: number[];
  k_roll_num?: number[];
  k_roll_den?: number[];
  k_att?: number;
  k_rate?: number;
  k_int?: number;
  k_roll?: number;
  q_floor_pa?: number;
  transition_blend_s?: number;
}

export interface FrgTerminalWire {
  N?: number;
  impact_angle_deg?: number;
  tau_pn_s?: number;
  accel_limit_g?: number;
  engagement_ramp_s?: number;
}

// J-FRG midcourse trajectory-shaping correction (v4 Gama_correction). LQR-style
// Δγ added to the coast pitch command; neutral (L_gama ≤ 0 or empty reference)
// ⇒ Δγ = 0. Mirrors Pydantic FrgGamaCorrectionWire (Rule #14). v4 defined but
// never ran this — a NEW opt-in capability, not restored behaviour (Rule #36).
export interface FrgGamaReferenceWire {
  time_s: number[];
  downrange_m: number[];
  altitude_m: number[];
  speed_mps: number[];
}

export interface FrgGamaCorrectionWire {
  L_x?: number;
  L_y?: number;
  L_v?: number;
  L_gama?: number;
  clamp_rad?: number;
  ramp_s?: number;
  reference?: FrgGamaReferenceWire;
}

// J-FRG body-rate EMA filter (v4 Wx/Wy/Wz_filter). CONTROL-level low-pass on the
// measured body rates before the three-loop rate feedback; alpha = 1 (or absent)
// ⇒ passthrough (raw feedback, bit-identical). Mirrors Pydantic FrgRateFilterWire
// (Rule #14). v4 runs it every tick but phase-schedules the coefficients + adds a
// 2nd-order terminal lead — this single per-axis EMA is a declared simplification
// that must be measured (Rule #34/#36).
export interface FrgRateFilterWire {
  alpha_roll?: number;
  alpha_pitch?: number;
  alpha_yaw?: number;
}

// J-FRG roll-ANGLE PI loop (v4 PILOT.CPP:898-906) — the wings-level regulator.
// v4's roll channel is PI-on-ANGLE + rate, NOT rate-only: a banked airframe is
// driven back to φ = 0 (subtracted from the fin at l.906). FRG carried only the
// rate term; this ADDS the PI. PI gains are Q-INVARIANT (k = K·q_design); the
// loop divides by max(q̄, q_floor_pa) (v4 K = base/q). BOTH PI gains 0 (or
// absent) ⇒ INACTIVE (rate-only roll, bit-identical off). SEMANTIC CORRECTION:
// angle_sat_* clamps the ANGLE error (v4 Roll_sat), not the fin (Rule #15).
// Mirrors Pydantic FrgRollLoopWire + FrgRollLoopDraft (Rule #14). v4 q-schedules
// K_p/K_i by phase — this single q-normalised pair is a declared simplification
// that must be measured (Rule #34/#36).
export interface FrgRollLoopWire {
  k_p_qinv?: number;
  k_i_qinv?: number;
  q_floor_pa?: number;
  angle_sat_bias_rad?: number;
  angle_sat_slope_rad_per_pa?: number;
  angle_sat_knee_qbar_pa?: number;
  angle_sat_cap_rad?: number;
  integ_limit_rad?: number;
  integ_limit_lowq_rad?: number;
  integ_lowq_qbar_pa?: number;
}

// J-FRG accelerometer feedback (v4 Azb/Ayb_filter). CONTROL-level acceleration
// (outer) loop: low-pass the measured body load factor and subtract it from the
// terminal PN accel command. gain = 0 (or absent) ⇒ OPEN loop (command passes
// through, bit-identical); gain > 0 closes it (v4 = 1.0). alpha = EMA weight
// (v4 = 0.25). Mirrors Pydantic FrgAccelFeedbackWire (Rule #14). v4 runs it
// every terminal tick but this port is terminal-only + roll-stabilised + the
// yaw sign is verify-by-measurement — declared simplifications (Rule #34/#36/#108).
export interface FrgAccelFeedbackWire {
  alpha?: number;
  gain?: number;
}

// J-FRG terminal glide-cruise (v4 control_altitude + homing_phase). GUIDANCE:
// makes the Terminal phase gliding — hold a cruise altitude until the slant range
// to the target < homing_range_m, then blend to biased-PN. INACTIVE (bit-
// identical off) when cruise_altitude_m ≤ 0 or homing_range_m ≤ 0. Mirrors
// Pydantic FrgGlideCruiseWire (Rule #14). v4 glides HGV/glide vehicles
// (currently unactivated); range-only gate + cos(γ) feed-forward are declared
// simplifications that must be measured (Rule #34/#36).
export interface FrgGlideCruiseWire {
  cruise_altitude_m?: number;
  homing_range_m?: number;
  k_alt?: number;
  k_alt_rate?: number;
  accel_limit_g?: number;
  blend_s?: number;
}

// J-FRG PILOT PER-PHASE saturation + integrator anti-windup + coast hold +
// separation reset + departure guard (v4 per-s_s clamps, PILOT.CPP:985-1035).
// CONTROL hygiene. ONE page per phase (pitch/yaw command clamps with a low-q̄
// pitch shrink, roll clamp with cap, pitch/yaw anti-windup, integ_reset
// free|hold_zero). Mirrors Pydantic FrgSaturationPageWire (Rule #14). A limit
// ≤ 0 disables that clamp; an omitted phase ⇒ un-clamped.
export interface FrgSaturationPageWire {
  cmd_pitch_bias_rad?: number;
  cmd_pitch_slope_rad_per_pa?: number;
  cmd_yaw_bias_rad?: number;
  cmd_yaw_slope_rad_per_pa?: number;
  cmd_lowq_qbar_pa?: number;
  cmd_lowq_pitch_mult?: number;
  integ_pitch_lowq_limit?: number;
  roll_sat_bias_rad?: number;
  roll_sat_slope_rad_per_pa?: number;
  roll_sat_cap_rad?: number;
  integ_pitch_limit?: number;
  integ_yaw_limit?: number;
  integ_reset?: string;
}

// v4 PILOT per-phase saturation SCHEDULE + departure protection. `phases` maps a
// phase key (boost_1…terminal) to its page; omitted phases are un-clamped.
// departure_* arm the v4 departure guard (either ≤ 0 ⇒ off). All empty ⇒
// INACTIVE (un-clamped, bit-identical). Mirrors Pydantic FrgSaturationWire (Rule
// #14). q̄-slope in Pa (v4's q is a non-ISA scaled pressure); tracking TRUE q̄ is
// an intentional (Rule #108) + measured (APPROXIMATION_REGISTRY::
// frg-saturation-qbar-v4-vs-isa) divergence from v4 at altitude.
export interface FrgSaturationWire {
  phases?: Record<string, FrgSaturationPageWire>;
  departure_roll_rate_rad_s?: number;
  departure_roll_fin_rad?: number;
}

// J-FRG velocity-loss boost trim (v4 theta_p/psi_p). Mirrors Pydantic
// FrgBoostVelocityTrimWire + the TS FrgBoostVelocityTrimDraft (Rule #14).
export interface FrgBoostVelocityTrimWire {
  burnout_speed_mps?: number;
  kv?: number;
  lateral_ref_speed_mps?: number;
  k_lateral?: number;
  reference_pitch_deg?: number;
  pitch_ramp_s?: number;
  shaping_model?: "simple_linear" | "legacy_raj_v4";
  guided_mode?: boolean;
  trajectory_raise_enabled?: boolean;
  hgv_mode?: boolean;
}

// J-FRG v4 M_stage() phase-machine thresholds (GUIDANCE.cpp:97). When active the
// reserve core derives its SixPhase from its OWN v4 M_stage clone so the s_s==2
// sustain window (theta_p/psi_p gate + the Boost2 pages) is reachable on any
// airframe. Mirrors Pydantic FrgStageMachineWire + FrgStageMachineDraft (Rule
// #14). Inactive (unset / t_boost1_end_s ≤ 0) ⇒ primary FlightPhase mapping.
export interface FrgStageMachineWire {
  t_boost1_end_s?: number;
  t_sustain_end_s?: number;
  terminal_qbar_pa?: number;
  atmos_floor_qbar_pa?: number;
  guid_start_s?: number;
  midcourse_entry_command_ramp_s?: number;
  pressure_sample_boundary?:
    | "current_scheduler_tick"
    | "previous_scheduler_tick";
  actuator_phase_boundary?:
    | "current_controller_tick"
    | "previous_controller_tick";
}

export interface FrgParamsWire {
  phases?: Record<string, FrgPhaseGainsWire>;
  control_profile?: FrgCausalControlProfileDraft;
  terminal?: FrgTerminalWire;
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
  boost_velocity_trim?: FrgBoostVelocityTrimWire;
  stage_machine?: FrgStageMachineWire;
  gama_correction?: FrgGamaCorrectionWire;
  rate_filter?: FrgRateFilterWire;
  roll_loop?: FrgRollLoopWire;
  accel_feedback?: FrgAccelFeedbackWire;
  glide_cruise?: FrgGlideCruiseWire;
  saturation?: FrgSaturationWire;
}

export interface GeometryOverrideRequest {
  length_m: number;
  diameter_m: number;
  wall_thickness_mm?: number;
}

// WING_LIFTING_SURFACE_MODELING_PLAN.md — wizard-authored fixed lifting surface
// (Page 1.2). Pure snake_case mirrors the Python WingSetSpec + the catalog
// geometry.wing_set + jihad::design::WingSetGeom (Rule #14 parity).
export interface WingOverrideRequest {
  count: number;
  root_chord_m: number;
  tip_chord_m: number;
  span_m: number;
  sweep_deg: number;
  position_from_nose_m: number;
  incidence_deg: number;
  /**
   * J-WING-AERO-TOGGLE — true (default): wing aero added by the lifting-surface
   * model. false: shape-only (aero already in the base CSV, not re-injected).
   * Optional so pre-existing callers stay bit-exact. Mirrors the Pydantic
   * `WingSetSpec.aero_active`.
   */
  aero_active?: boolean;
}

/** Explicit catalog-wing deletion; null remains reserved for inheritance. */
export interface WingRemovalRequest {
  remove: true;
}

export type WingOverrideWireRequest = WingOverrideRequest | WingRemovalRequest;

export interface MassAnchorOverride {
  mass_kg: number;
  cg_x_m: number;
  /**
   * J-MC.15-PHASE17-LN (2026-06-07) — optional lateral (body-Y) +
   * vertical (body-Z) CG offsets in metres. Default 0.0 ⇒ centred
   * (bit-exact pre-J-MC.15-PHASE17-LN baseline). Models the #1
   * source of control-loss in tactical missiles (AIAA-S-120A
   * §5.2.3: asymmetric weight ⇒ permanent roll-torque + asymmetric
   * drag). Envelope ±0.5 m matches realistic build tolerance bands.
   */
  cg_y_m?: number;
  cg_z_m?: number;
  inertia_kgm2: [number, number, number];
}

export interface MassOverrideRequest {
  wet: MassAnchorOverride;
  dry: MassAnchorOverride;
}

export interface SchedulerRatesRequest {
  nav_rate_hz: number;
  guidance_rate_hz: number;
  control_rate_hz: number;
  telemetry_rate_hz: number;
  health_rate_hz: number;
}

export type RunPurpose =
  | "mission_simulation"
  | "gnc_design"
  | "gnc_campaign"
  | "gnc_robustness";

/**
 * Simulation-only mission variation used to design GNC. These values are
 * provenance mirrors: the same value must also be present in the ordinary
 * RunRequest physics field consumed by the plant. The backend rejects drift.
 */
export interface GncDesignCase {
  case_id: string;
  label: string;
  campaign_id?: string | null;
  launch_pitch_deg?: number | null;
  launch_heading_deg?: number | null;
  launch_altitude_m?: number | null;
  target_position_ned?: [number, number, number] | null;
  wind_ned?: [number, number, number] | null;
  terminal_altitude_shell_hae_m?: number | null;
  terminal_altitude_shell_min_time_s?: number | null;
}

export interface RunRequest {
  /**
   * J-R7.RULE73.1 — Rule #73 (Run-Result Identity Binding) — SG-9 closure.
   *
   * The wizard's `useVehicleStore.serverVersion` at POST time. The
   * server echoes this in `RunResponse.run_snapshot.vehicle_draft_version`
   * so the wizard can detect stale results when the operator edits the
   * vehicle after the run was POSTed. `useSimStore.runSim` populates
   * this automatically from `useVehicleStore.serverVersion`; external
   * API callers may omit it (snapshot just lacks the version field;
   * banner won't fire for that consumer).
   */
  vehicle_draft_version?: number | null;
  /**
   * J-R7.RULE73.1 — same as `vehicle_draft_version` but for the mission
   * store. Wired in J-R7.RULE73.3 sweep alongside `useSimulationScenarioStore`.
   */
  mission_draft_version?: number | null;
  /** Simulation intent. Design/campaign/robustness results cannot unlock flight. */
  run_purpose?: RunPurpose;
  /** Explicit GNC design variation; never persisted into Mission/flight artifacts. */
  design_case?: GncDesignCase | null;

  /**
   * J-FIX-WIZARD-BACKEND-IDENTITY (2026-06-04) — Rule #75 (Wizard-Store
   * ⟷ Backend-Record Identity Synchronization). When set, the server
   * uses the SIGNED vehicle record at this id as the run's authoritative
   * source; rejects 404 if unknown and 422 if the record is an unsigned
   * draft (sandbox runs without a signed vehicle backing them MUST omit
   * this field and go through the legacy preset+overrides path
   * explicitly). The server echoes the id back in
   * `RunResponse.run_snapshot.vehicle_id` so the frontend can render
   * WHICH signed vehicle the result actually represents.
   *
   * The wizard's `useSimStore.startMockRun` populates this from
   * `useVehicleStore.serverId` whenever the local draft has been signed
   * (`signedAt != null`). Drafts that are NOT yet signed run via the
   * overrides path so the operator can iterate freely on the sandbox
   * (Rule #34 sandbox philosophy preserved).
   */
  vehicle_id?: string | null;

  preset?: string;
  /**
   * J-CLONESOURCE-SEMANTIC-SPLIT Workstream C Lane C3 (2026-06-22) —
   * provenance enum for `preset`. The frontend resolves the preset id
   * through `composers/lineage.ts::resolveLineagePresetIdWithSource`
   * and tags WHICH channel produced it so the server's audit chain
   * (`RunSnapshot.preset_source`) can reconstruct WHY this preset
   * was chosen:
   *
   *   * `operator-clone`        — wizard's library-clone path
   *     (`physicsLineage.kind === 'library-clone'`).
   *   * `family-default`        — wizard's family-default reset path
   *     (`physicsLineage.kind === 'family-default'`).
   *   * `rocket-store-explicit` — operator picked a rocket via
   *     `RocketProductPageView`-style entry (drives
   *     `useRocketStore.selectedId`).
   *   * `rocket-store-default`  — catalog default (first `single_stage`).
   *   * `hardcoded-fallback`    — final fallback (`single_stage_tactical`).
   *
   * `undefined` for pre-J-CLONESOURCE callers / external API scripts
   * (Rule #14 backward compat). Closes the §54 audit-chain blindness
   * on the run-wire boundary the legacy bare-`cloneSource` channel
   * created.
   *
   * @req SR-DSN-CLONESOURCE-AUDIT-001 Rule #54 Rule #67 Rule #80
   */
  preset_source?:
    | "operator-clone"
    | "family-default"
    | "rocket-store-explicit"
    | "rocket-store-default"
    | "hardcoded-fallback"
    | "signed-vehicle";
  dt?: number;
  duration?: number;
  scheduler_rates?: SchedulerRatesRequest | null;
  /**
   * J-UI-REACH-PH1.1 — Rule #47 audience:operator. Page 4.1 selector.
   * `rk4` is the system default; `rk45` and `fixed-euler` are also wired
   * into the 6-DOF Simulator. `dop853` remains fail-loud until its
   * implementation lands.
   */
  integrator?: Integrator;
  history_min_dt?: number;
  stop_on_ground_impact?: boolean;
  wind_ned?: [number, number, number] | null;
  launch_pitch_deg?: number;
  launch_heading_deg?: number;
  initial_speed_m_s?: number;

  /**
   * J-R7.59 — Launch-site MSL altitude (m), forwarded from the Stage 2.2
   * `launchSite.alt_m`. Shifts the server's atmosphere density query so a
   * ground launch from a high-altitude site is modelled correctly (the pre-fix
   * sim always assumed sea level). 0 / omitted ⇒ bit-exact sea-level legacy.
   */
  launch_altitude_m?: number;
  /** Server-resolved WGS84 ellipsoidal launch height. Normally omitted by the
   * browser; supported for sealed/offline callers with a precomputed geoid. */
  launch_altitude_hae_m?: number | null;

  /**
   * J-R7.59.6 — Launch-site geodetic latitude (deg), forwarded from the Stage
   * 2.2 `launchSite.lat_deg`. Switches the server's body-force gravity model to
   * WGS84 Somigliana anchored at the pad so the absolute launch latitude
   * genuinely bends the trajectory (equator g≈9.780 vs pole g≈9.832) — Page 2.2
   * deep-inspection latitude physics-reach finding, the converse of the alt Finding #2. null /
   * omitted ⇒ legacy Constant gravity (bit-exact). Longitude has no WMM /
   * longitude-dependent gravity consumer today; it anchors the relative target
   * NED geometry. Earth-rotation apparent accelerations are controlled by the
   * explicit flags below and require this latitude.
   */
  launch_latitude_deg?: number | null;

  /**
   * GEODETIC_TARGET_ECEF_MASTER_PLAN §6 / §498 (Phase 3, item 10) — Launch-site
   * geodetic longitude (deg), forwarded from the Stage 2.2 `launchSite.lon_deg`.
   * DISPLAY-ONLY: it anchors the per-sample geodetic history
   * (`SnapshotOut.geodetic_lla`) and is NOT consumed by the 6-DOF EOM (gravity
   * is longitude-invariant), so it never bends a trajectory. null / omitted ⇒
   * `geodetic_lla` is omitted (no fabricated origin).
   */
  launch_longitude_deg?: number | null;

  /**
   * F-ENV-1 / J-R-ENV-3 — Enable Coriolis apparent acceleration in the 6-DOF
   * EOM. Authored first in the GNC Simulation Settings gate so the reference
   * trajectory is drawn with the selected physics. Requires
   * `launch_latitude_deg`; the backend returns 422 rather than silently assuming
   * an equator NED frame. false / omitted ⇒ legacy inertial-NED approximation.
   */
  enable_coriolis_force?: boolean;

  /**
   * F-ENV-1 / J-R-ENV-3 — Centrifugal apparent acceleration. The C++ EOM has the
   * flag; /api/runs rejects it standalone (Constant/Somigliana would double-
   * count) but accepts it via the non-effective J2 path that
   * `integration_frame: "ecef"` now selects.
   */
  enable_centrifugal_force?: boolean;

  /**
   * GEODETIC_TARGET_ECEF_MASTER_PLAN §6 (Phase 3) — operator Earth-model
   * selector (Stage 2.5). `"ecef"` selects the round-earth path (J2 gravity +
   * Coriolis + centrifugal) and requires `launch_latitude_deg`; the backend
   * returns 422 otherwise. Omitted/null ⇒ the system ECEF default;
   * `"flat_ned"` alone selects the legacy bit-exact path. Mirrors
   * `SimulationScenarioDraft.integrationFrame`.
   */
  integration_frame?: IntegrationFrame | null;

  /**
   * J2 gravity convention inside the ECEF propagator. The validated
   * source-deck firing-frame law is the shared system/UI default and
   * automatically owns the recovered firing-frame atmosphere-altitude
   * conversion. WGS-84 J2 owns the canonical geodetic conversion and remains
   * an explicit operator alternative. The server rejects this field for
   * flat-NED because it has no round-Earth consumer there.
   */
  round_earth_gravity_model?: RoundEarthGravityModel | null;

  /**
   * R7.PAGE27 — Stage 2.6 Environment surface conditions, forwarded from the
   * wizard's `draft.environment.{surface_temp_c, surface_pressure_hpa}`. They
   * scale the server's run atmosphere (constant ΔT hot/cold day + surface-
   * pressure ratio) so the operator's authored air reaches the 6-DOF density
   * the EOM integrates. Pre-fix these only fed the Page 2.9 solver hash, never
   * any flight physics (F12 partial-runtime-reach gap — Rule #16/#31/#36).
   * null / omitted ⇒ ISA identity (15 °C, 1013.25 hPa → bit-exact legacy).
   *
   * `humidity_pct` (0–100): higher RH lowers the run atmosphere density (humid
   * air is lighter — water 18 g/mol < dry air 29 g/mol). The US-Standard-1976
   * baseline is dry, so null / omitted ⇒ f_h = 1 (bit-exact). All three are
   * gated by the Page 2.6 isa/custom toggle in `useSimStore` (null in ISA mode).
   */
  surface_temperature_c?: number | null;
  surface_pressure_hpa?: number | null;
  humidity_pct?: number | null;

  /**
   * J-ENV-MSIS — Stage 2.6 empirical-atmosphere profile selector. null /
   * omitted ⇒ the legacy 7-point ISA table (bit-exact, Rule #20 — the
   * historical default). A profile id (e.g. 'midlat_avg_solaravg') makes the
   * server read the frozen, SHA-256-sealed climatology CSV from
   * web/public/data/atmosphere_profiles/ and feed the SAME AtmosphereModel the
   * ISA path uses (D3 — no analytic MSIS port). The surface conditions above
   * still scale the chosen profile. The RunResponse echoes
   * `atmosphere_provenance` (model/F10.7/Ap/seal) so the operator never
   * mistakes MSIS output for ISA (Rule #36/#88).
   */
  atmosphere_profile_id?: string | null;

  /**
   * J-ENV-MSIS (Tier-2 MC) — uniform fractional density bias applied to the
   * whole atmosphere column (ρ' = ρ·(1+frac)) inside the C++ AtmosphereModel.
   * 0 ⇒ bit-exact (Rule #20). Bounded [-0.5, 0.5] to keep the density
   * multiplier physical (positive).
   */
  atmosphere_density_offset_frac?: number;

  /**
   * R3.8.4 + R3.8.5 — Launch-mode discriminator. Null/omitted ⇒ legacy
   * ground-launch path (uses launch_pitch_deg + launch_heading_deg +
   * initial_speed_m_s). When set, the server delegates initial-condition
   * derivation to the C++ `compute_*_launch_initial_state` family.
   */
  launch_mode?: LaunchModeRequest | null;

  // Track B (J-TB.5) — closed-loop GNC backend selection. When any of
  // these is set, the server constructs a ``ClosedLoopRunner`` that
  // drives Navigation→Guidance→Autopilot→Allocator each tick. Unset
  // fields default to passthrough/truth/ballistic on the server.
  navigation_backend?: string | null;
  guidance_backend?: string | null;
  // P2 (SR-MIS-012): Stage 3.3 per-phase guidance schedule
  // {boost,coast,terminal: law_id}. DEPRECATED by guidance_program (below) but
  // kept for back-compat. When present (and guidance_program absent) the server
  // builds a PhaseDrivenGuidance running each law over its FlightPhase range.
  // Snake_case to match the Python RunRequest (Rule #14).
  guidance_per_phase?: Record<string, string> | null;
  // J-GNC-PROGRAM: the operator's authored guidance state machine — an ordered
  // list of {law_id, guard, guard_value} segments. When present the server
  // builds a GuidanceProgramGuidance that DRIVES the flight, taking precedence
  // over guidance_per_phase + guidance_backend. Mirrors the Python RunRequest
  // `guidance_program` (List[GuidancePhaseSpec], Rule #14 snake_case).
  guidance_program?: Array<{
    law_id: string;
    guard: string;
    guard_value?: number | null;
    reference_epoch?:
      | "law_default"
      | "mission_start"
      | "launch"
      | "segment_entry";
    preactivation_policy?:
      | "law_default"
      | "none"
      | "initialize_only"
      | "full_state_evolution";
    reset_policy?: "law_default" | "mission_start" | "segment_entry";
    guard_dwell_s?: number;
    handoff_type?: "immediate" | "crossfade";
    handoff_duration_s?: number;
    handoff_slew_rate_mps3?: number;
    // J-APE — per-segment phase-applicability override (Rule #14 snake_case).
    // Optional; omitted ⇒ Pydantic default False. Maps from GuidancePhase.
    force_phase_override?: boolean;
  }> | null;
  control_backend?: string | null;
  /**
   * J-FRG (Fused Reserve GNC, PLANS/FUSED_RESERVE_GNC/) — GNC execution mode.
   * 'separated' (default/omitted) = the pluggable guidance + autopilot +
   * allocator chain (byte-identical legacy path). 'fused_reserve' = the opt-in
   * MERGED v4-clone core that owns both loops and emits direct fins.
   */
  gnc_mode?: "separated" | "fused_reserve";
  /**
   * J-FRG — Inline operator-authored FRG params. Overrides catalog
   * frg_gain_schedule when present. null ⇒ catalog values.
   */
  frg_params?: FrgParamsWire | null;
  /** Adopted mission artifact that owns the fused tetac/psic/zm tables. */
  guidance_reference_package?: GuidanceReferencePackageBinding | null;
  /**
   * J-CTRL-SDRE Phase 7 (Rule #8) — intended flight target profile for
   * controller validation. null/undefined means the Live-Lab run targets the
   * server/linux profile. A caller that declares `mcu` lets the backend reject
   * SDRE online SD-DARE re-solves fail-loud instead of silently accepting an
   * MCU-unbounded path.
   */
  target_profile?: TargetProfile | null;
  allocation_backend?: string | null;

  /**
   * J-R7.48 — Stage 2.1 mission regime. When set and no explicit GNC backend
   * is chosen, the server derives a homing chain for a guided regime
   * (intercept/glide/cruise) WITH a target_pose so the 6-DOF flight actually
   * differs by regime. Ballistic/data-collection (and guided-without-target)
   * stay open-loop, bit-exact with the legacy path. Closes the Rule #16 F12
   * runtime-reach gap (the "dynamics regime" pick never reached the simulator).
   */
  mission_type?: MissionType | null;

  // J-R7.1.2 — Per-backend tuning param payloads. Each block is
  // forwarded to the matching server-side factory (gnc_factories.py)
  // which writes the supplied fields into the C++ Config struct
  // before constructing the backend. ``null`` ⇒ C++ canonical
  // defaults (bit-exact with pre-R7.1.2 callers). Mirror of
  // ``RunRequest.{guidance,control,navigation,allocation}_params``
  // on the server.
  //
  // @req SR-GUI-WIRE-001 SR-CTL-WIRE-PARAMS-001
  // @req SR-NAV-WIRE-PARAMS-001 SR-ALLOC-WIRE-PARAMS-001
  guidance_params?: GuidanceParamsRequest | null;
  control_params?: ControlParamsRequest | null;
  /**
   * J-R-CTRL-1-WIRE-pid-cascade — operator Static⟷Schedule mode for the
   * per-rocket gain schedule. null/undefined ⇒ legacy (install if a sidecar
   * exists); false ⇒ STATIC (skip the schedule, fly baseline gains); true ⇒
   * SCHEDULED (install the Mach×altitude schedule). Mirrors the Pydantic
   * `RunRequest.gain_schedule_enabled` field (Rule #14).
   */
  gain_schedule_enabled?: boolean | null;
  /** Optional content-address pin for the selected gain-table artifact. */
  gain_schedule_artifact_id?: string | null;
  /** SHA-256 of the pinned JPID binary; supplied together with the id. */
  gain_schedule_jpid_sha256?: string | null;
  navigation_params?: NavigationParamsRequest | null;
  allocation_params?: AllocationParamsRequest | null;
  sensors?: SensorSelectionSpec | null;
  // J-FAULT.2.1 (Phase 2, taxonomy B) — actuator fault injection on the
  // run wire. Mirror of Pydantic `RunRequest.actuator_faults` (Rule #14).
  // `useSimStore.runSim` maps `gnc.draft.allocation.faults` here; the
  // `buildRunRequestPayload` helper forwards it (Rule #55).
  actuator_faults?: ActuatorFaultInjection | null;
  // J-FAULT.3.0 + J-FAULT.3.1 (Phase 3 founding, taxonomy C) — engine
  // fault injection on the run wire. Mirror of Pydantic
  // `RunRequest.engine_faults` (Rule #14). `useSimStore.runSim` maps
  // `gnc.draft.engineFaults` here; the `buildRunRequestPayload` helper
  // forwards it (Rule #55). Targets the IPropulsionSource (NOT actuator
  // or sensor), so it has its own holder (`EngineFaultInjection`) and
  // its own run-wire field (sibling of `actuator_faults`). C.6 Pogo is
  // permanent physics on `pogo_fault` (NOT under this holder — same
  // separation as fin_loss / actuator_faults.fin_loss).
  engine_faults?: EngineFaultInjection | null;

  // J-FAULT.3.4 (Phase 3 sub-session C.6) — Pogo longitudinal oscillation
  // permanent physics on the run wire. Mirror of Pydantic
  // `RunRequest.pogo_fault` (alias `pogoFault`) (Rule #14). Sibling of
  // `recontact_fault` + `plume_impingement_fault` + `tumble_fault`
  // (permanent physics, no holder, lives on RunRequest directly). null ⇒
  // no Pogo (Rule #20 byte-exact — Simulator never instantiates PogoModel).
  pogo_fault?: PogoFault | null;

  // J-FAULT.9 (Phase 9, 2026-06-07, taxonomy H.1-H.4) — FCS computer
  // fault injection on the run wire. Mirror of Pydantic `RunRequest.
  // fcs_fault` (Rule #14). `useSimStore.runSim` maps `gnc.draft.
  // fcsFault` here; the `buildRunRequestPayload` helper forwards it
  // (Rule #55). Holder for: H.1 watchdog_timeout (forced FCS reset)
  // + H.2 math_nan (snapshot NaN poisoning) + H.3 stack_overflow
  // (RTOS task kill) + H.4 wcet_violation (tick stretch). Memory ECC
  // error was removed permanently 2026-06-19 (host sim cannot model
  // STM32H7 ECC). null ⇒ no FCS fault armed (Rule #20 byte-exact).
  fcs_fault?: FcsFault | null;

  // J-FAULT.7 (Phase 7, 2026-06-07, taxonomy F.1-F.5) — Communications
  // fault injection on the run wire. Mirror of Pydantic `RunRequest.
  // comms_fault` (Rule #14). `useSimStore.runSim` maps `gnc.draft.
  // commsFault` here; the `buildRunRequestPayload` helper forwards it
  // (Rule #55). Holder for F.1 can_bus_drop + F.2 uart_corruption +
  // F.3 telemetry_loss + F.4 gps_spoofing + F.5 gps_jamming. Callsite
  // wiring deferred (MOCK_DEBT::comms-* — 5 entries). null ⇒ no comms
  // fault armed (Rule #20 byte-exact).
  comms_fault?: CommsFault | null;

  // J-FAULT.8 (Phase 8, 2026-06-07, taxonomy G.1-G.3) — Power fault
  // injection on the run wire. Mirror of Pydantic `RunRequest.power_
  // fault` (Rule #14). `useSimStore.runSim` maps `gnc.draft.powerFault`
  // here; the `buildRunRequestPayload` helper forwards it (Rule #55).
  // Holder for G.1 battery_sag + G.2 bus_undervoltage + G.3 power_surge.
  // FCS brownout monitor wire deferred (MOCK_DEBT::power-fault-fcs-
  // brownout-wire-pending). null ⇒ no power fault armed (Rule #20).
  power_fault?: PowerFault | null;

  // J-FAULT.10 (Phase 10, 2026-06-07, taxonomy I.1-I.4) — Environment
  // fault injection on the run wire. Mirror of Pydantic `RunRequest.
  // environment_fault` (Rule #14). `useSimStore.runSim` maps `gnc.
  // draft.environmentFault` here; `buildRunRequestPayload` forwards it
  // (Rule #55). Holder for I.1 wind_gust + I.2 thermal_layer + I.3
  // emi_interference + I.4 solar_flare. Aero + atmo + sensor noise
  // wire deferred (MOCK_DEBT::env-fault-* — 6 entries). null ⇒ no
  // environment fault armed (Rule #20).
  environment_fault?: EnvironmentFault | null;

  // J-FAULT.4.1 (Phase 4, taxonomy D.1, 2026-06-07) — recontact
  // tracking permanent post-separation physics on the run wire.
  // Mirror of Pydantic `RunRequest.recontact_fault` (Rule #14).
  // `useSimStore.runSim` maps `gnc.draft.recontactFault` here; the
  // `buildRunRequestPayload` helper forwards it (Rule #55). Sibling
  // of `pogo_fault` (permanent physics, no holder, lives on
  // RunRequest directly). The C++ destination is the per-tick step
  // body's recontact_tracker_->update(...) call which integrates
  // the separated lower stage's ballistic trajectory + computes
  // CPA vs the upper stage. null ⇒ no recontact tracking (Rule
  // #20 byte-exact — Simulator never instantiates the model).
  recontact_fault?: RecontactTrackingFault | null;

  // J-FAULT.4.2 (Phase 4, taxonomy D.2, 2026-06-07) — plume
  // impingement permanent post-separation physics on the run wire.
  // Mirror of Pydantic `RunRequest.plume_impingement_fault` (Rule
  // #14). `useSimStore.runSim` maps `gnc.draft.plumeImpingementFault`
  // here; the `buildRunRequestPayload` helper forwards it (Rule
  // #55). Sibling of `pogo_fault` + `recontact_fault` (permanent
  // physics, no holder, lives on RunRequest directly). The C++
  // destination is the per-tick step body's
  // plume_impingement_model_->update(...) call which evaluates the
  // inverse-square law within the operator-authored cone half-angle
  // + integrates cumulative heat + flags thermal limit breach. D.1
  // dependency: the Simulator passes the separated-body position
  // from the recontact_tracker when D.1 is also armed; otherwise
  // sentinel non-finite vector → plume model short-circuits (Rule
  // #12 NaN-safe). null ⇒ no plume impingement (Rule #20 byte-exact
  // — Simulator never instantiates PlumeImpingementModel).
  plume_impingement_fault?: PlumeImpingementFault | null;

  // J-FAULT.4.3 (Phase 4 D.3) — tumble dynamics permanent post-
  // separation physics. null ⇒ no tumble (Simulator never
  // instantiates the model). Rule #14 mirror of `_FaultTumble`.
  tumble_fault?: TumbleFault | null;

  // J-FAULT.5 (Phase 5 — taxonomy D.4-D.7, 2026-06-07) — separation
  // fault injection. Bundles the 4 transient injectors that
  // pathologise multi-stage separation events. Mirror of Pydantic
  // `RunRequest.separation_fault` ↔ `_FaultSeparation` (Rule #14).
  // `useSimStore.runSim` maps `gnc.draft.separationFault` here; the
  // `buildRunRequestPayload` helper forwards it (Rule #55). Distinct
  // from `recontact_fault` + `plume_impingement_fault` + `tumble_fault`
  // (permanent physics) — separation faults are design-only transient
  // injectors that hook the existing mass_model_->execute_separation
  // event chain. null ⇒ no faults armed (Rule #20 byte-exact —
  // Simulator never attaches the manager).
  separation_fault?: SeparationFault | null;

  // R3.8.7 — Hypersonic / real-gas correction toggle. Mirror of
  // `RunRequest.enable_high_mach_corrections` on the server.
  enable_high_mach_corrections?: boolean;
  high_mach_cone_half_angle_deg?: number;

  // R3.8.8 — TPS ablation toggle. Mirror of
  // `RunRequest.enable_ablation` on the server. Setting any of these
  // to a non-default value attaches an `AblationModel` to the
  // simulator on the server side.
  enable_ablation?: boolean;
  ablation_material?: "carbon-carbon" | "pica" | "silica-phenolic" | "cork";
  tps_thickness_mm?: number;
  nose_radius_m?: number;

  // R3.8.9 — Stabilization mode + spin params. Mirror of
  // `RunRequest.stabilization_mode` on the server. Only `'spin'`
  // attaches a `SpinStabilizationModel`; the other three modes are
  // wizard-side allocator hints that do not change the engine.
  stabilization_mode?: "fin" | "spin" | "tvc" | "rcs";
  initial_spin_rate_rad_s?: number;
  spin_body_diameter_m?: number;
  spin_magnus_coefficient?: number;
  spin_rolling_damping_coefficient?: number;

  // Rule #18 closure — wizard-authored family for server-side physics-
  // compatibility validation. Mirror of `RunRequest.vehicle_family`.
  // When set, the server validates `(vehicle_family, stabilization_mode)`
  // and rejects nonsensical combos (e.g. `cruise_missile` + `spin`)
  // with a 422 + `detail.reason='physics_incompatible'` BEFORE
  // building the simulator. The wizard's `STABILIZATION_COMPAT`
  // table already filters the UI; this is the server-side mirror
  // that catches direct API calls + UI race conditions.
  // null/undefined ⇒ skip validation (legacy + direct-catalog
  // callers, bit-exact pre-fix).
  vehicle_family?: string | null;

  // J-R7.31.23 — Rule #16 secondary closure: wizard-authored mission
  // class for server-side stages_override mismatch detection. Mirror
  // of `RunRequest.vehicle_mission_class`.
  //
  // Without this field, the F12 silent single-stage-downgrade fault
  // class was invisible: the operator picks "Two-stage" on Page 1.1,
  // doesn't author stage 2's propulsion → `buildStagesOverride()`
  // returns `null` (Rule #13 partial-authoring bail) → the server
  // sees `stages_override: null` and falls back to the catalog (which
  // may be single-stage), running a DIFFERENT physics scenario than
  // the operator declared — silently.
  //
  // With this field, the server can detect the mismatch
  // (`mission_class in {two-stage, multi-stage}` AND
  // `stages_override.length < expected count`) and emit a
  // `rule-16-secondary` `RunWarning` (severity `warn`, Rule #34
  // sandbox style — non-blocking). The Stage 4 banner surfaces the
  // warning so the operator sees the discrepancy in-flow and can
  // open Page 1.3 to author the missing stage(s).
  //
  // null/undefined ⇒ no mission-class check (legacy + direct-catalog
  // callers, bit-exact pre-fix).
  //
  // @req SR-DSN-SANDBOX-WARN-004 Rule #16 + Rule #34
  vehicle_mission_class?: "single-stage" | "two-stage" | "multi-stage" | null;

  // R3.x — Variable wind profile. Mirror of `RunRequest.wind_profile`
  // on the server. Each node carries an altitude and the three NED
  // components of the wind vector at that altitude. The server
  // interpolates onto its standard atmosphere altitude grid.
  // Empty/undefined ⇒ legacy steady wind only.
  wind_profile?: WindProfileNode[];

  // R3.x — G-load envelope (multiples of g_earth). Mirror of
  // `RunRequest.g_load_max`. ``0`` (default) disables the check.
  g_load_max?: number;

  // Stage 2.7 structural-envelope (max-Q) + geofence reporting. Mirror of
  // the matching `RunRequest` fields. Each
  // ``0`` (default) disables that limit ⇒ legacy bit-exact path. The
  // cross-track reference heading for the lateral bound is derived
  // server-side from `launch_heading_deg`. @req SR-CONS-ENVELOPE-001
  max_q_pa?: number;
  geofence_max_range_m?: number;
  geofence_max_altitude_m?: number;
  geofence_lateral_bound_m?: number;

  // Wizard geometry override (Page 1.2 Frame → sim). Closes Rule #16
  // gap where frame edits drove preview + badges but not the sim.
  // When present the server replaces the catalog preset's L_ref /
  // D_body / S_ref / wall_thickness_m. @req SR-DSN-GEOMETRY-WIRE-001
  geometry_override?: GeometryOverrideRequest | null;

  // WING_LIFTING_SURFACE_MODELING_PLAN.md — Page 1.2 fixed lifting surface →
  // sim. When present the server installs the wing on the preset so its lift +
  // induced drag reach the aero grid (Rule #16). null ⇒ inherit catalog wing.
  wing_override?: WingOverrideWireRequest | null;

  // Rule #16 — Wizard mass override (Page 1.6, single-stage). Closes
  // the gap where single-stage rocket-level massProperties were
  // authored but never reached the sim. Multi-stage uses per-stage
  // mass via stages_override[].mass_properties instead.
  // @req SR-DSN-MASS-WIRE-001
  mass_override?: MassOverrideRequest | null;

  // Rule #16 — Payload mass (Page 1.3). Folded into dry mass so the
  // sim trajectory reflects the warhead/cargo weight.
  // @req SR-DSN-PAYLOAD-WIRE-001

  // J-AER-OVR — Wizard CSV upload + advanced CA multiplier. Closing the
  // Page 1.7 vaporware where both fields existed only in the wizard.
  //
  //   * `aero_override` — when present, the simulator consumes this grid
  //     verbatim (Tier 1). Otherwise it falls through to the rocket's
  //     on-disk aero_coeffs.csv (Tier 2) and finally to the analytical
  //     synthetic path (Tier 3).
  //   * `ca_multiplier` — compounds onto whichever Tier wins, applied via
  //     the C++ `AerodynamicsModel.CA_multiplier` constructor arg.
  //
  // @req SR-AER-OVR-001 SR-AER-CAM-001
  aero_override?: AeroOverrideRequest | null;
  aero_table_overrides?: AeroTableOverrideRequest[] | null;
  /**
   * Rate basis for an operator-authored damping_coeffs override. It is sent
   * only with that override; untouched catalog decks keep catalog authority.
   */
  aero_damping_units?: "per_radian" | "per_degree" | null;
  /**
   * Aerodynamic coefficient reference diameter, independent from physical
   * frame diameter. Null preserves catalog authority.
   */
  reference_diameter_m?: number | null;
  /** Explicit S_ref override (m²). Null preserves catalog stage authority. */
  reference_area_m2?: number | null;
  /**
   * Angle used to query axial-force tables. Null preserves catalog authority.
   */
  ca_angle_policy?: "total_angle" | "pitch_plane_alpha" | null;
  ca_multiplier?: number;
  sideslip_angle_policy?: "three_dimensional_velocity" | "axial_yaw_plane";

  // J-MC.15-PHASE16-K (2026-06-07) — CN + CM multipliers. Compounds onto
  // whichever aero path wins (override / catalog / synthetic). Default 1.0
  // ⇒ bit-exact baseline (Rule #20). Mirror of `schemas.py::RunRequest`
  // fields `cn_multiplier` / `cm_multiplier`.
  cn_multiplier?: number;
  cm_multiplier?: number;

  // J-MC.AERO.TIER2 (Phase 16 K Tier-2, 2026-06-07) — 10 aero multipliers
  // wired to the C++ AerodynamicsConfig. Each defaults to its identity
  // value (1.0 for multipliers, 0.0 for cp_shift_m) ⇒ Rule #20 byte-exact.
  // Mirror of `schemas.py::RunRequest` Tier-2 fields.
  cy_multiplier?: number;
  clp_multiplier?: number;
  cnr_multiplier?: number;
  cn_delta_multiplier?: number;
  cm_delta_multiplier?: number;
  cp_shift_m?: number;
  magnus_multiplier?: number;
  base_drag_multiplier?: number;
  compressibility_multiplier?: number;
  fin_effectiveness_multiplier?: number;

  // J-R3.7.4 — Liquid / Hybrid propulsion override. Closes the
  // Page 1.3 composer-vs-runtime vaporware where the user's
  // composer-side liquid / hybrid choice never reached `/api/runs`.
  // Null ⇒ legacy bit-exact solid CSV path (the preset's thrust
  // curve). When set, the server pre-bakes the real C++
  // `LiquidEngine` / `HybridEngine` `.step()` loop into a thrust +
  // mdot curve consumed by `PropulsionModel` (altitude correction
  // preserved via `nozzle_exit_area`).
  //
  // @req SR-PROP-WIRE-001 SR-PROP-WIRE-002 SR-PROP-WIRE-003
  propulsion_override?: PropulsionOverrideRequest | null;

  /**
   * J-ATH — speed-hold autothrottle (cruise Mach-hold). When set AND the
   * active propulsion is air-breathing, the runner modulates the engine
   * throttle each tick to hold `target_mach`. Mirror of
   * `schemas.py::AutothrottleParams`. null ⇒ engine at the default throttle.
   */
  autothrottle?: AutothrottleRequest | null;

  // J-R7.7.5.22 — Wizard-authored per-stage override. Closes the
  // Rule #16 / F12 gap for **wizard-authored** multi-stage rockets.
  // Until this field, `/api/runs` accepted only `preset: str` (a
  // catalog id), so a 2-stage rocket the operator built on Page 1.3
  // by hitting "Add stage" on a blank draft never reached the
  // simulator's multi-stage path — the server fell back to the
  // catalog single-stage default.
  //
  // Null / omitted ⇒ legacy bit-exact path (preset-driven catalog
  // stages used). When set, the server rebuilds `preset.stages` via
  // `presets._apply_stage_overrides`, fills inertia + CG with
  // slender-cylinder heuristics, and routes the rest of the pipeline
  // (`_mass_properties`, `_build_propulsion`, `FlightPhaseManager`,
  // `Simulator::step` separation hook) unchanged.
  //
  // @req SR-DSN-MULTISTAGE-WIRE-002
  stages_override?: StageOverrideRequest[] | null;
  /** GNC-owned logical policy for every sequential stage boundary. */
  gnc_discrete_commands?: GncDiscreteCommandsSpec | null;
  stage_mass_semantics?: "component_stack" | "configuration_snapshots";

  // J-R3.6.6 — Tactical seeker post-run analysis. Closes §1.1 row 11
  // where the wizard's Page 1.4 seeker component picker had a real
  // C++ `SeekerModel` (R3.6.3, 26 GTests + 29 parity) but no
  // production path. When set, the server walks the finished
  // `sim.history` offline, calling `SeekerModel.measure` once per
  // snapshot, and emits a `SeekerReport` in `RunResponse.seeker`.
  // `target_pose` is mandatory when `seeker_override` is set.
  //
  // @req SR-SEE-WIRE-001 SR-SEE-WIRE-002 SR-SEE-WIRE-003
  seeker_override?: SeekerOverrideRequest | null;
  target_pose?: TargetPoseRequest | null;
  /** Authoritative geographic target. Mutually exclusive with target_pose;
   * the backend derives target_pose through WGS84 + the explicit datum. */
  target_geodetic?: GeodeticTargetRequest | null;

  // J-R7.46 (Zarchan Ch.4) — Realistic homing-loop seeker LOS-rate noise.
  // null / omitted ⇒ the closed-loop runner feeds proportional navigation
  // the IDEAL geometric LOS rate computed from truth (bit-exact legacy +
  // deterministic default, Rule #20). When set, the runner replaces it
  // with a noisy, two-state fading-memory filtered seeker measurement
  // (SeekerLosModel; Zarchan Ch.7, NOT a finite difference) so the simulated
  // miss reflects real seeker imperfection (Ch.4). pn / apn / pn-biased
  // consume the LOS rate; optimal-pn honors seeker coast only, while other
  // ZEM laws (pure-pursuit / ...) ignore it and the
  // server emits a `rule-16-seeker-los-no-effect` warning if set anyway.
  // Wire shape mirrors Python `schemas.SeekerLosNoise` (snake_case, Rule #14).
  seeker_los_noise?: SeekerLosNoiseRequest | null;

  // MAJOR-4 — intercept-accuracy acceptance threshold (m). When set, the
  // backend reports RunResponse.miss.hit = (miss <= success_radius_m).
  // null ⇒ no gate (raw miss still reported).
  success_radius_m?: number | null;

  // J-R7.MISSION-TARGET-SIM-REACH — physical-footprint hit gate (Stage 2.5
  // stationary "Target radius", distinct from the accuracy CEP). When set, the
  // backend reports RunResponse.miss.physical_hit = (miss <= target_radius_m).
  // null ⇒ no physical-hit gate.
  target_radius_m?: number | null;

  // J-R7.MISSION-TARGET-SIM-REACH — time-on-target gate (Stage 2.8 timeOfFlight
  // with the Stage 2.5 tot_s fallback — resolves the Rule #15 duplicate). When
  // set, the backend reports RunResponse.miss.tof_met = (achieved ToF <=
  // success_tof_s). null ⇒ no ToF gate.
  success_tof_s?: number | null;

  // R7.PAGE29-REACH (Rule #16 F12) — Stage 2.8 terminal-speed success gate.
  // When set (>0), the backend reports RunResponse.success.terminal_velocity_met
  // = (‖vel_ned‖ at the final state >= min_terminal_velocity_mps). null ⇒ no
  // gate (raw run unaffected). Informational acceptance KPI — does not change
  // the run or the signable verdict status.
  min_terminal_velocity_mps?: number | null;

  // J-R3.6.7 — Cold-gas RCS attach. Closes §1.1 row 12 where
  // the wizard's `hasRCS` boolean drove only a capability filter
  // for the algorithm registry but never reached `/api/runs`. The
  // C++ `ColdGasRcsModel` (R3.6.5, 26 GTests + 25 parity) had zero
  // production consumers. When set, the server constructs the
  // model from the supplied thruster array + tank config and
  // attaches it via `Simulator.attach_rcs_model`. The simulator
  // then steps the RCS forces + moments into the rigid-body
  // dynamics each tick, depleting the tank in real time.
  //
  // @req SR-RCS-WIRE-001 SR-RCS-WIRE-002 SR-RCS-WIRE-003
  rcs_override?: RcsOverrideRequest | null;

  // J-ACT-MODEL — Simulation fin-servo model (Stage 3.5 GNC). When set,
  // the simulator's ActuatorModel uses these first-order dynamics
  // (tau / deflection / rate) instead of the generic hard-coded defaults.
  // Distinct from the Stage 6.0 hardware servo pick (BOM). null ⇒ generic
  // default (bit-exact legacy). @req SR-DSN-ACTUATOR-MODEL-WIRE-001 Rule #16
  actuator_override?: ActuatorOverrideRequest | null;

  // J-CWE Phase 5 — IMU calibration coefficients delivered to
  // CalibratedImu in the runner. Mirror of Pydantic
  // `schemas.CalibrationOverride`. The dispatcher's auto-wire
  // (`useSimStore.runSim`) populates this from the active durable
  // HardwareConfiguration evidence projection whenever the caller
  // hasn't set it explicitly — closing the §21 reach hole where Stage
  // 6.3 lab fits never reached the EKF on the next run. Operator
  // -typed overrides (Stage 9 Phase 4) bypass auto-wire by setting
  // this field directly. Wire shape is enforced by
  // `test_run_dispatcher_calibration_override.py::test_phase5_keys_*`.
  // null ⇒ runner uses CalibratedImu::identity_*() defaults
  // (Rule #20 bit-exact legacy path). undefined ⇒ auto-wire eligible.
  // @req SR-CAL-IMU-WIRE-001 HARDWARE_STAGE6_AUDIT §21
  calibration_override?:
    | import("./calibration_wire").CalibrationOverrideWire
    | null;

  // J-R7.34.5 — Sandbox Mode opt-in strict-physics gate.
  //
  // Default (false): Rule #18 (vehicle-controller compatibility) +
  // Rule #32 (physical envelope) violations of severity 'warn' or
  // 'error' are returned in `response.warnings[]` and the run
  // proceeds. The operator sees the physical consequence in Stage 4
  // rather than being blocked at submit.
  //
  // True (opt-in, cert pipeline): violations of severity='error'
  // are escalated to HTTP 422 with detail.reason=
  // 'strict_physics_check_failed'. `warn`/`info` warnings still
  // ship in the response. Reproduces the pre-J-R7.34 reject-on-
  // incompat behaviour required for certification workflows.
  //
  // Wire field is snake_case to match the rest of `RunRequest`
  // (`vehicle_family`, `stabilization_mode`, etc.). Pre-J-R7.34
  // clients that omit this field default to false → the behaviour
  // shift (422 → 200 + warnings) is automatic, no client change.
  //
  // @req SR-DSN-SANDBOX-STRICT-009 Rule #18 Rule #32
  strict_physics_check?: boolean;
}

/**
 * J-R7.7.5.23 — Canard panel geometry on the run wire.
 *
 * Mirror of `schemas.CanardGeomSpec`. Captures the 6 numeric fields
 * the wizard's Page 1.3 canard panel authors. Field naming: pure
 * snake_case (matching the rest of the run wire). Since J-R7.8.4 the
 * TS `CanardGeomSpec` interface is also pure snake_case, so the
 * mapping in `useSimStore.buildStagesOverride` is effectively the
 * identity (the explicit helper is preserved for finite-input gating).
 *
 * Honored downstream only when the matching stage's `fin_location`
 * is 'canard' or 'both'. When emitted for a tail-only stage, the
 * server returns 422 (model_validator on `StageOverrideSpec`).
 *
 * @req SR-DSN-CANARD-WIRE-002 Rule #16 canard wire-up
 */
export interface CanardGeomRequest {
  root_chord_m: number;
  tip_chord_m: number;
  span_m: number;
  sweep_deg: number;
  thickness_m: number;
  position_from_tail_m: number;
}

/**
 * J-R7.7.5.22 — Wizard-authored per-stage override for /api/runs.
 *
 * Mirror of `py_glue/m13_py/server/schemas.py::StageOverrideSpec`.
 * Captures the fields the wizard's Page 1.3 ‘Stages’ panel actually
 * authors today (name, masses, burn time, optional nominal thrust +
 * Isp, separation trigger). J-R7.7.5.23 extension: per-stage fin
 * authoring (`fin_location` + `fin_count` + `fin_config` +
 * `canard_geom`) now travels on the same envelope so canard
 * geometry reaches the run pipeline end-to-end.
 *
 * Per-stage inertia + CG are NOT authored per-stage yet (they live
 * at the rocket level on Page 1.6), so the server fills them with
 * slender-cylinder heuristics in `presets._apply_stage_overrides`.
 *
 * Field naming is pure snake_case both sides (no alias generator on
 * `RunRequest`) — matches the convention used by `StagePreviewInput`
 * on `/api/propulsion/preview`. Rule #14 parity verified live by
 * `tools/check_ts_python_schema_parity.py`.
 *
 * @req SR-DSN-MULTISTAGE-WIRE-002 Rule #16 wizard closure
 * @req SR-DSN-CANARD-WIRE-002 Rule #16 canard wire-up
 */
export interface StageOverrideRequest {
  /** Operator label (Booster / Sustainer / Stage 3). 1..64 chars. */
  name: string;
  /** Structural / inert mass at burnout (kg). > 0. */
  mass_dry_kg: number;
  /** Propellant load at ignition (kg). >= 0; 0 = unpowered stage. */
  mass_propellant_kg: number;
  /** Stage motor burn duration (s). >= 0. */
  burn_time_s: number;
  /**
   * Steady thrust during the flat region of the trapezoidal curve (N).
   * Null ⇒ derive from m_dot · g0 · Isp when Isp is given, else
   * fall back to the preset stage's catalog thrust curve.
   */
  nominal_thrust_n?: number | null;
  /** Specific impulse (s). 0..600. */
  isp_s?: number | null;
  /**
   * J-PROP.NOZZLE-EXIT — explicit nozzle exit area (m²) for thrust
   * altitude correction (`F_alt = F_SL + (P_SL - P_amb)·A_exit`).
   * Authored on the Propulsion composer's solid panel rather than
   * back-derived from an SL/vac thrust split. Null ⇒ inherit the
   * preset stage's catalog value; 0 ⇒ altitude correction disabled
   * (constant thrust, legacy bit-exact). 0..10 m².
   */
  nozzle_exit_area_m2?: number | null;
  /**
   * Static nozzle exit pressure Pe (Pa) for the pressure-thrust term
   * `(Pe - P_ambient) * A_exit`. Null inherits the catalog/default value.
   */
  nozzle_exit_pressure_pa?: number | null;
  /**
   * Axial nozzle exit-plane station from nose (m) for the thrust-vector
   * moment arm. Null inherits the catalog/geometry fallback.
   */
  nozzle_exit_station_from_nose_m?: number | null;
  /**
   * Runtime fallback when no composite GNC condition set is present.
   */
  separation_trigger?: "Burnout" | "Manual";
  /**
   * GNC-authored sensor/clock separation policy. This runtime projection is
   * never sourced from Vehicle Design or the rocket catalog.
   */
  gnc_separation_logic?: {
    minimum_stage_elapsed_s: number;
    dynamic_pressure_below_pa: number | null;
    elapsed_time_at_least_s: number | null;
    vertical_velocity_below_m_s: number | null;
    burnout_enabled: boolean;
    stop_control_to_belt_s: number;
    belt_to_push_s: number;
    push_to_separation_s: number;
  } | null;
  separation_device?: {
    enabled: boolean;
    thruster_count: number;
    force_per_thruster_n: number;
    duration_s: number;
    axial_cant_deg: number;
    ring_station_from_nose_m: number;
    ring_radius_m: number;
    clocking_offset_deg: number;
  } | null;
  /**
   * Per-stage axial length (m). Closes the Rule #16 F12 gap on
   * Page 1.2 multi-stage mode (discovered 2026-05-24):
   *
   *   Pre-fix, the operator could type per-stage lengths on Page 1.2
   *   (`setStageLength` writes `vehicle.draft.stages[i].length_m`).
   *   Only the 3D viewer (`buildRocket.ts`) + total-length auto-sync
   *   consumed those values; the run wire dropped them entirely
   *   because `StageOverrideRequest` had no `length_m` field.
   *
   *   Post-fix: per-stage length travels to the server alongside
   *   per-stage mass / aero / fins. The immediate server consumer is
   *   the `_apply_stage_overrides` length-sum consistency check
   *   (warns if sum != preset.L_ref within 10 mm). The C++ runtime
   *   consumer — post-separation `L_ref` recomputation so aero uses
   *   the surviving stack length — wired in J-R7.31.8 (`Simulator::step`
   *   → `set_reference_length`).
   *
   * Bounds match Page 1.2 `setStageLength` clamp: (0, 30] m.
   * Null ⇒ inherit catalog stage layout (legacy bit-exact).
   *
   * @req SR-DSN-MULTISTAGE-LENGTH-001
   */
  length_m?: number | null;
  /**
   * J-R7.7.5.23 — Per-stage fin location. Null ⇒ inherit from the
   * preset stage's catalog default (bit-exact backward compat).
   * Drives the C++ geometric fin-location classification. Signed Cnd/Cmd
   * tables remain the sole control force/moment sign authority.
   */
  fin_location?: "tail" | "canard" | "both" | null;
  /** J-R7.7.5.23 — Per-stage fin count (2..8). */
  fin_count?: number | null;
  /** J-R7.7.5.23 — Per-stage fin clocking ('X' diagonal, '+' cardinal). */
  fin_config?: "X" | "+" | null;
  /** Stable identity of the physical fin set across configuration snapshots. */
  fin_set_id?: string | null;
  /**
   * J-R7.7.5.23 — Per-stage canard panel geometry. Honored only when
   * `fin_location in ('canard', 'both')`. Null ⇒ either tail-only
   * stage or operator has not authored canard dimensions yet.
   * Field naming: pure snake_case both sides since J-R7.8.4.
   */
  canard_geom?: CanardGeomRequest | null;
  /**
   * J-R7.11.2 Phase C — v3 schema fields on the run wire. Mirror of
   * Physical role/separation mode plus the GNC-compiled following ignition
   * offset. Pass-through to `presets._apply_stage_overrides`.
   *
   * All optional / nullable; legacy callers that omit these keep
   * bit-exact behaviour.
   *
   * @req SR-DSN-MULTISTAGE-ROLE-001 SR-DSN-MULTISTAGE-SEPARATION-001
   *      SR-GNC-DISCRETE-001
   */
  role?:
    | "boost"
    | "sustain"
    | "cruise"
    | "terminal"
    | "coast"
    | "payload_bus"
    | "spacer"
    | "kick_motor"
    | null;
  separation_mode?: "hot" | "cold" | "fairing" | "mirv" | "parallel" | null;
  ignition_delay_s?: number | null;
  /**
   * J-R7.11.4 Phase E — Per-stage mass authoring.
   *
   * Mirror of Python `StageOverrideSpec.mass_properties` (which is
   * itself the run-wire mirror of `MassPropertiesSpec` from
   * `/api/vehicles`). Identical shape on both sides — Rule #14 parity.
   * Written by `useSimStore._extractStageOverride` from
   * `stage.massProperties` when non-null; consumed by
   * `_apply_stage_overrides` to replace the slender-cylinder Iyy/Izz
   * heuristic with the operator's authored numbers.
   *
   * @req SR-DSN-MULTISTAGE-MASS-001
   */
  mass_properties?: {
    wet: {
      mass_kg: number;
      cg_x_m: number;
      cg_y_m?: number; // J-MC.15-PHASE17-LN — lateral CG offset (m)
      cg_z_m?: number; // J-MC.15-PHASE17-LN — vertical CG offset (m)
      inertia_kgm2: [number, number, number];
    };
    dry: {
      mass_kg: number;
      cg_x_m: number;
      cg_y_m?: number;
      cg_z_m?: number;
      inertia_kgm2: [number, number, number];
    };
  } | null;
  /**
   * Rule #31 — Full propulsion spec for non-solid upper stages.
   * When present + kind != 'solid', the server pre-bakes a real
   * LiquidEngine / HybridEngine for this stage instead of the
   * scalar trapezoid. Stage 0 uses the separate `propulsion_override`
   * field; upper stages carry their spec here.
   *
   * @req SR-DSN-UPPER-ENGINE-WIRE-001
   */
  propulsion_spec?: import("@/api/propulsionPreview").StagePreviewInput | null;
  /**
   * Rule #31 — Explicit thrust profile for dual-thrust SRMs.
   * When present, the server uses this time-thrust curve instead of
   * the scalar trapezoidal approximation. Array of {t_s, thrust_n}
   * pairs in ascending time order.
   *
   * @req SR-DSN-DUAL-THRUST-WIRE-001
   */
  thrust_profile?: Array<{
    t_s: number;
    thrust_n: number;
    mdot_kg_s?: number | null;
  }> | null;
  /**
   * Per-stage aero preset from Page 1.7 per-stage tab. Null => use
   * the rocket-level preset (legacy). When set, the server builds a
   * distinct AerodynamicsModel per stage using this preset name.
   *
   * @req SR-DSN-MULTISTAGE-AERO-001
   */
  aero_preset?: string | null;
  /**
   * Aerodynamic coefficient reference diameter D_body (m). Null inherits the
   * stage catalog/default value; this is not the physical geometry diameter.
   */
  reference_diameter_m?: number | null;
  /** Per-stage aerodynamic coefficient reference area S_ref (m²). */
  reference_area_m2?: number | null;
  sideslip_angle_policy?:
    | "three_dimensional_velocity"
    | "axial_yaw_plane"
    | null;
  ca_angle_policy?: "total_angle" | "pitch_plane_alpha" | null;
  /**
   * Primary CA/CN/CM grid authored for this stage.  It deliberately lives
   * inside the stage envelope: a stage-2 upload must not be flattened into
   * the historical rocket-level (stage-0) override.
   */
  aero_override?: AeroOverrideRequest | null;
  /** Secondary aerodynamic decks authored for this stage only. */
  aero_table_overrides?: AeroTableOverrideRequest[] | null;
  /** Rate basis for this stage's damping table; present iff that table is. */
  aero_damping_units?: "per_radian" | "per_degree" | null;
  /**
   * Per-stage CA multiplier from Page 1.7 per-stage tab (J-R7.AERO-CA-PERSTAGE
   * closure, 2026-05-23). Null => the rocket-level `ca_multiplier`
   * applies uniformly to every stage (legacy bit-exact path). When
   * set, the server passes this value as `_make_aero(...,
   * user_ca_multiplier=...)` for THIS stage only, overriding the
   * rocket-level scalar. Same Pydantic bounds as the rocket-level
   * field: clamped server-side to [0.1, 10.0].
   *
   * Used to model "booster has draft bias +5%, sustainer is nominal"
   * via two distinct AerodynamicsModel instances on the separation
   * event. Closes the per-stage CA gap previously tracked as
   * `MOCK_DEBT::wizard-per-stage-ca-multiplier`.
   *
   * @req SR-DSN-MULTISTAGE-AERO-001 Rule #16
   */
  ca_multiplier?: number | null;
  /**
   * J-R7.11.13c — Per-stage TPS authoring from the Page 1.8 per-stage
   * tab. Closes `MOCK_DEBT::wire-per-stage-tps-ui-followup`.
   *
   * Pre-fix the Page 1.8 per-stage tabs authored distinct (material,
   * thickness) tuples that survived YAML round-trip via
   * `/api/vehicles` but were DROPPED at the wizard↔sim boundary
   * because StageOverrideRequest had no `thermal` field. The C++
   * runtime swap (`Simulator::set_per_stage_ablation_models`) shipped
   * in J-R7.11.13b but had nothing to consume — every stage used the
   * rocket-level material even when the operator typed cork for the
   * booster and carbon-carbon for the warhead.
   *
   * Post-fix: when set, the server builds a distinct AblationModel
   * for THIS stage with the authored (material, thickness, nose-
   * radius) tuple. Null ⇒ the rocket-level `enable_ablation` /
   * `ablation_material` / `tps_thickness_mm` fields apply (legacy
   * bit-exact). Mirror of Python `StageOverrideSpec.thermal` (which
   * is itself the run-wire mirror of `ThermalSpec` from
   * `/api/vehicles`) — Rule #14 parity.
   *
   * @req SR-DSN-MULTISTAGE-THERMAL-001 Rule #16
   */
  thermal?: {
    enable_ablation: boolean;
    ablation_material: "carbon-carbon" | "pica" | "silica-phenolic" | "cork";
    tps_thickness_mm: number;
    nose_radius_m: number;
  } | null;
}

/**
 * J-AER-OVR — User-supplied aerodynamic coefficient grid (NASA-1135).
 *
 * Mirror of `py_glue/m13_py/server/schemas.py::AeroOverrideSpec`. Every
 * shape rule (rectangular, strictly-ascending axes, all-finite values)
 * is also enforced server-side, but the wizard validates locally first
 * so the user gets a synchronous error rather than a 422 round-trip.
 *
 * @req SR-AER-OVR-001 SR-AER-OVR-002
 */
export interface AeroOverrideRequest {
  /** Mach axis, strictly ascending. 2–64 points. */
  mach_axis: number[];
  /** Angle-of-attack axis (degrees), strictly ascending. 2–64 points. */
  alpha_axis_deg: number[];
  /** Axial-force coefficient grid `[len(mach)][len(alpha)]` (Mach-major). */
  ca: number[][];
  /** Normal-force coefficient grid, same shape as `ca`. */
  cn: number[][];
  /** Pitching-moment coefficient grid, same shape as `ca`. */
  cm: number[][];
  /** Original CSV filename — echoed in `AeroReport.override_filename`. */
  source_filename?: string | null;
}

export type AeroTableOverrideKind =
  | "damping_coeffs"
  | "roll_aero"
  | "ca_3d_motor_on"
  | "ca_3d_motor_off"
  | "fin_deflection";

export interface AeroTableOverrideRequest {
  kind: AeroTableOverrideKind;
  header: string[];
  rows: number[][];
  source_filename?: string | null;
}

/**
 * R3.x — One wind sample on the variable-wind profile.
 * @req SR-AER-WIND-001
 */
export interface WindProfileNode {
  altitude_m: number;
  north_m_s: number;
  east_m_s: number;
  down_m_s: number;
}

/**
 * R3.8.8 — Final TPS state surfaced when ``enable_ablation === true``.
 *
 * `null` on every legacy run; populated only when the simulator
 * actually attached an ``AblationModel``. The wizard shows a TPS-health
 * panel when this is non-null and a burn-through warning when
 * ``burn_through === true``.
 */
export interface AblationReport {
  /** Zero-based active physical stage that produced this state. */
  stage_index: number;
  material: string;
  /** Nose radius actually consumed by Sutton-Graves for this stage. */
  nose_radius_m: number;
  /** Initial TPS thickness used as the fraction-remaining denominator. */
  tps_thickness_mm: number;
  final_mass_loss_kg: number;
  final_recession_m: number;
  final_cg_shift_x_m: number;
  fraction_remaining: number;
  burn_through: boolean;
}

/**
 * R3.8.9 — Final spin-stabilization state surfaced when
 * ``stabilization_mode === 'spin'``.
 *
 * `null` on every non-Spin run so the wizard can show / hide the
 * spin readout panel without an extra request. Mirrors the server's
 * ``SpinReport`` Pydantic model.
 */
export interface SpinReport {
  initial_spin_rate_rad_s: number;
  final_spin_rate_rad_s: number;
  final_stability_factor_sg: number;
  /** 1.0 - final/initial; 0.0 when initial was zero. */
  decay_fraction: number;
}

/**
 * R3.x — Wind-profile telemetry surfaced after a run.
 *
 * `null` on legacy runs (`wind_profile` was unset or empty) so the
 * wizard can show / hide the panel without an extra request.
 *
 * @req SR-AER-WIND-001
 */
export interface WindReport {
  source?: "steady" | "profile" | "steady_plus_profile";
  steady_wind_ned?: [number, number, number] | null;
  profile_active: boolean;
  nodes_supplied: number;
  max_wind_speed_m_s: number;
  max_wind_altitude_m: number;
}

/**
 * J-ENV-MSIS — sealed provenance of the empirical-atmosphere profile a run
 * consumed. `null`/omitted on legacy runs (`atmosphere_profile_id` unset ⇒ the
 * 7-point ISA table). When populated it names WHICH table produced the KPIs
 * (model, solar/geomagnetic indices, physical-validation level, SHA-256 seal)
 * so the operator never mistakes MSIS output for ISA and a sign-off can pin the
 * exact atmosphere bytes (Rule #36 / #67 / #88). Wire mirror of the Python
 * `AtmosphereProvenanceReport` — every field nullable except `profile_id`, so
 * the UI renders "—" rather than a fabricated value.
 *
 * @req SR-ENV-ATM-MSIS-001 Rule #36 Rule #88
 */
export interface AtmosphereProvenanceReport {
  profile_id: string;
  model?: string | null;
  msis_version?: string | null;
  wind_model?: string | null;
  wind_is_estimate?: boolean | null;
  date_utc?: string | null;
  lat_deg?: number | null;
  lon_deg?: number | null;
  ground_altitude_m?: number | null;
  f107?: number | null;
  f107a?: number | null;
  ap?: number | null;
  alt_min_m?: number | null;
  alt_max_m?: number | null;
  row_count?: number | null;
  physical_validation_level?: string | null;
  evaluator?: string | null;
  bundle_sha256?: string | null;
  surface_anchor_mode?: "mission_launch" | null;
  surface_anchor_altitude_m?: number | null;
  surface_anchor_temperature_K?: number | null;
  sha256?: string | null;
}

/**
 * R3.x — G-load envelope telemetry surfaced after every run.
 *
 * Populated even when `g_load_max` is zero (the envelope check is
 * disabled but the peak is still informative). `violated` records a
 * configured-envelope exceedance without stopping the run.
 *
 * @req SR-CONS-GLOAD-001
 */
export interface GLoadReport {
  g_load_max_configured: number;
  peak_g_load: number;
  peak_time_s: number;
  violated: boolean;
}

/**
 * Structural-envelope (max-Q) + geofence telemetry.
 *
 * The mirror of {@link GLoadReport} for the Stage 2.7 geofence + structural
 * envelope. Populated on every run (peaks are informative even when a limit
 * is disabled). `violated` + `violation_reason` identify the first configured
 * limit breached; neither field carries in-flight command authority.
 *
 * @req SR-CONS-ENVELOPE-001
 */
export interface EnvelopeReport {
  max_q_pa_configured: number;
  peak_q_pa: number;
  geofence_max_range_m_configured: number;
  peak_range_m: number;
  geofence_max_altitude_m_configured: number;
  peak_altitude_m: number;
  geofence_lateral_bound_m_configured: number;
  peak_lateral_m: number;
  violated: boolean;
  violation_reason:
    | ""
    | "max_q"
    | "geofence_range"
    | "geofence_altitude"
    | "geofence_lateral";
}

/**
 * J-AER-OVR — Aero consumption telemetry surfaced after every run.
 *
 * Echoes which aero path the simulator actually consumed
 * (`override` | `catalog_csv` | `synthetic`), the grid dimensions, and
 * the effective CA multiplier applied. The wizard renders this so the
 * operator can confirm their CSV upload + CA-multiplier choices were
 * honoured (the original Page 1.7 vaporware showed *no* feedback).
 *
 * @req SR-AER-OVR-001 SR-AER-CAM-001
 */
export interface AeroReport {
  source: "override" | "catalog_csv" | "synthetic";
  grid_mach_count: number;
  grid_alpha_count: number;
  /** Absolute path of the catalog CSV; populated only when source==='catalog_csv'. */
  csv_path?: string | null;
  /** Original CSV filename; populated only when source==='override'. */
  override_filename?: string | null;
  /** Effective CA multiplier applied (after clamp). */
  user_ca_multiplier: number;
  /**
   * J-R-AERO-1-WIRE (F-AERO-1 follow-up) — Number of integration ticks
   * where the C++ aero table was clamped silently because `mach_raw`
   * exceeded the table's Mach max AND `apply_high_mach_correction` was
   * off. 0 = run stayed inside the tabulated envelope (no fidelity loss).
   * >0 = the simulator returned CN/CM/CA force at table edge — the
   * result is fidelity-degraded at hypersonic speeds. The wizard renders
   * a banner in Stage 4 Verify (Page42Verify.vue) when this is > 0;
   * `strict_physics_check=true` escalates to HTTP 422 via the standard
   * R7.34 sandbox-strict path. Rule #13 fail-loud + Rule #16 runtime
   * reach + Rule #36 output provenance for the aero force path.
   */
  envelope_exceeded_count: number;
  /**
   * Mach upper bound of the consumed aero grid. Populated alongside
   * `envelope_exceeded_count` so the banner can show "clamped at
   * Mach X.YZ" without re-querying the catalog. Null when the aero
   * model is not available (defensive).
   */
  grid_mach_max?: number | null;
  /**
   * J-ACCELCAP-MIXMATRIX — fin control effectiveness the run actually
   * consumed. `fin_control_live` is true when the run loaded
   * `fin_deflection_coeffs.csv` so fin deflections produced real control
   * moments; false = synthetic / 3-D / missing table ⇒ fins were inert.
   * The GncAllocationCard mixing-matrix panel renders these read-only so
   * the operator can audit the inverse-mixer the run was matched to
   * (Rule #36 output provenance). All null/false when fins were inert.
   */
  fin_control_live: boolean;
  /** True when CAD(Mach, |δ|) contributed per-fin axial drag in C++. */
  fin_drag_live: boolean;
  /** True when CH-DEF reached the per-fin servo hinge-load channel. */
  fin_hinge_moment_live: boolean;
  /** Consumed CAD Mach-axis size; 0 when no table was active. */
  fin_drag_mach_count: number;
  /** Consumed CAD deflection-axis size; 0 when no table was active. */
  fin_drag_delta_count: number;
  /** Pitch control effectiveness ∂Cm/∂δ [1/rad] (−ve on a tail airframe). */
  fin_cm_delta_per_rad?: number | null;
  /** Source-deck normal-force effectiveness Cnd [1/rad] (not a yaw moment). */
  fin_cn_delta_per_rad?: number | null;
  /** Canonical body-yaw moment effectiveness ∂Cn_body/∂δ_yaw [1/rad]. */
  fin_yaw_moment_delta_per_rad?: number | null;
  /** Direct roll control effectiveness ∂Cll/∂δ_roll [1/rad] (signed). */
  fin_cl_delta_per_rad?: number | null;
  /** Reference area [m²] the moment coefficients are normalised to. */
  s_ref_m2?: number | null;
  /** Reference length [m] the moment coefficients are normalised to. */
  d_ref_m?: number | null;
}

/**
 * J-R3.7.4 — Liquid-engine override payload.
 *
 * Mirror of `py_glue/m13_py/server/schemas.py::LiquidPropulsionOverride`.
 * The server pre-bakes the engine `.step()` loop at the supplied
 * `throttle_command` at sea-level ambient and derives the nozzle exit
 * area from `(nominal_thrust_vac_N - nominal_thrust_sl_N) / 101325`
 * so `PropulsionModel`'s altitude correction reproduces the spec's
 * SL/vac split exactly.
 *
 * Field-level invariants (also enforced server-side, 422 on violation):
 * `nominal_thrust_vac_N >= nominal_thrust_sl_N > 0`,
 * `isp_vac_s >= isp_sl_s > 0`, `0 < min_throttle <= max_throttle <= 1`,
 * `0 <= min_throttle <= throttle_command <= max_throttle <= 1`.
 *
 * @req SR-PROP-WIRE-001
 */
/**
 * J-R3.7.4-THROTTLE — Time-indexed throttle waveform.
 *
 * Mirror of `py_glue/m13_py/server/schemas.py::LiquidThrottleProfile`.
 *
 * Validation invariants (enforced server-side as 422):
 *  - `time_s.length === throttle.length`, both ≥ 2 and ≤ 256.
 *  - `time_s[0] === 0.0` and strictly monotonic-increasing.
 *  - Every `throttle[i] ∈ [0, 1]`.
 *
 * @req SR-PROP-THROTTLE-001
 */
export interface LiquidThrottleProfileRequest {
  time_s: number[];
  throttle: number[];
  interp: "zoh" | "linear";
}

export interface LiquidPropulsionOverrideRequest {
  name: string;
  mode: "pressure_fed" | "pump_fed";
  nominal_thrust_sl_N: number;
  nominal_thrust_vac_N: number;
  isp_sl_s: number;
  isp_vac_s: number;
  min_throttle: number;
  max_throttle: number;
  throttle_rate_per_s: number;
  pump_spool_tau_s: number;
  mixture_ratio: number;
  nominal_chamber_pressure_Pa: number;
  throat_area_m2: number;
  thrust_coefficient_cf: number;
  throttle_command: number;
  /**
   * Optional time-indexed throttle waveform. When present, supersedes
   * the scalar `throttle_command`. Legacy callers leave this `null` /
   * `undefined` for bit-exact parity with pre-throttle-path runs.
   *
   * @req SR-PROP-THROTTLE-001
   */
  throttle_profile?: LiquidThrottleProfileRequest | null;
}

/**
 * J-R3.7.4 — Hybrid-engine override payload.
 *
 * Mirror of `py_glue/m13_py/server/schemas.py::HybridPropulsionOverride`.
 * `propellant_mass_kg` (top-level) is the oxidizer-tank mass; the fuel
 * grain mass is derived from `ρ_fuel · π · (R² - r₀²) · L`. The bake
 * terminates when either the tank empties, the grain reaches
 * `grain_outer_radius_m`, or `max_duration_s` elapses.
 *
 * @req SR-PROP-WIRE-002
 */
export interface HybridPropulsionOverrideRequest {
  name: string;
  fuel_density_kg_m3: number;
  grain_outer_radius_m: number;
  grain_length_m: number;
  initial_port_radius_m: number;
  regression_a_m_s: number;
  regression_n: number;
  regression_m: number;
  isp_sl_lean_s: number;
  isp_sl_design_s: number;
  isp_sl_rich_s: number;
  isp_vac_lean_s: number;
  isp_vac_design_s: number;
  isp_vac_rich_s: number;
  of_lean: number;
  of_design: number;
  of_rich: number;
  max_ox_flow_kg_s: number;
  /** Constant ox flow command for the bake. Default = `max_ox_flow_kg_s`. */
  oxidizer_flow_command_kg_s?: number;
}

/**
 * J-R3.7.4 — Discriminated propulsion override (kind ↔ payload).
 *
 * Exactly one of `liquid`/`hybrid` must be set, matching `kind`. Mirror
 * of `py_glue/m13_py/server/schemas.py::PropulsionOverride`. The server
 * validates the `kind ↔ payload` invariant before any C++ engine is
 * constructed; mismatches surface as HTTP 422 from `/api/runs`.
 *
 * @req SR-PROP-WIRE-001 SR-PROP-WIRE-002
 */
/**
 * J-PROP.B.4 — Air-breathing deck engine (turbofan / turbojet) override.
 *
 * Mirror of `py_glue/m13_py/server/schemas.py::AirBreathingPropulsionOverride`.
 * Unlike liquid/hybrid (pre-baked to a static curve), this attaches a LIVE
 * `AirBreathingDeckEngine` to the simulator whose thrust responds to the
 * commanded throttle each tick (basis for the separate autothrottle plan).
 * Optional deck coefficients default to the engine-class presets server-side
 * when omitted — the wizard need only supply `max_thrust_n`.
 */
export interface AirBreathingPropulsionOverrideRequest {
  name?: string;
  /** Sea-level static thrust at 100% throttle (N). */
  max_thrust_n: number;
  /** Throttle floor while running; commanded 0 ⇒ engine off. Default 0.15. */
  idle_throttle?: number;
  /** Thrust-specific fuel consumption (kg/(N·s)). Omit ⇒ engine-class default. */
  tsfc_kg_per_n_s?: number | null;
  /** (ρ/ρ₀)^n altitude lapse. Omit ⇒ engine-class default. */
  lapse_exponent?: number | null;
  /** ram(M)=1+c·M. Omit ⇒ engine-class default (0 fan, >0 jet). */
  ram_coeff_per_mach?: number | null;
  /** Cap on the ram factor. Default 2.5. */
  ram_max?: number;
}

/**
 * J-PROP.A.4 — Physics ramjet / scramjet (R10) reference-geometry override.
 *
 * Mirror of `py_glue/m13_py/server/schemas.py::AirBreathingPhysicsOverride`.
 * Attaches a LIVE `RamjetEngineSource`/`ScramjetEngineSource` (full inlet→
 * combustor→nozzle thermo model). `capture_area_m2` sizes the inlet; the rest
 * is the published Meteor/X-43 reference geometry. design_only (sim, not flight).
 */
export interface AirBreathingPhysicsOverrideRequest {
  name?: string;
  /** Inlet capture area (m²) — sizes ingested air mass flow ⇒ thrust. */
  capture_area_m2: number;
}

/**
 * J-ATH — speed-hold autothrottle params. Mirror of
 * `py_glue/m13_py/server/schemas.py::AutothrottleParams`. Active only for
 * air-breathing propulsion (turbofan/turbojet/ramjet/scramjet); enabling it on
 * a rocket is gated (warn/422 — Rule #18).
 */
export interface AutothrottleRequest {
  enabled: boolean;
  /** Commanded cruise Mach (subsonic ~0.8 for turbofan; higher for ram/scramjet). */
  target_mach: number;
  kp: number;
  ki: number;
  // J-UI-REACH-PH3.4 — Throttle envelope limits + Mach deadband.
  // Each undefined ⇒ C++ canonical default ⇒ bit-exact pre-PH3.4.
  /** Minimum throttle command floor (∈ [0, 1]). undefined ⇒ 0.0. */
  throttle_min?: number;
  /** Maximum throttle command ceiling (∈ [0, 1]). undefined ⇒ 1.0. */
  throttle_max?: number;
  /**
   * Mach error deadband (|err| ≤ this ⇒ throttle holds steady).
   * J-SIM-AUTOTHROTTLE-DEADBAND (2026-06-03): now LIVE in the C++
   * AutothrottleConfig — the hard-deadband short-circuit fires when
   * |target_mach − mach_now| ≤ deadband_mach AND deadband_mach > 0
   * (strict-positivity guard preserves Rule #20 bit-exact for the
   * default 0.0). Typical operator workflow: 0.01–0.05 Mach.
   */
  deadband_mach?: number;
}

export interface PropulsionOverrideRequest {
  kind: "liquid" | "hybrid" | "turbofan" | "turbojet" | "ramjet" | "scramjet";
  /** Total propellant mass loaded for the bake (kg). For air-breathing this is the fuel mass. */
  propellant_mass_kg: number;
  /** Pre-bake step size, seconds. Defaults to 0.01. (liquid/hybrid only) */
  dt?: number;
  /** Pre-bake watchdog — caps the bake length, seconds. Defaults to 600. (liquid/hybrid only) */
  max_duration_s?: number;
  liquid?: LiquidPropulsionOverrideRequest;
  hybrid?: HybridPropulsionOverrideRequest;
  /** Live turbofan/turbojet deck (kind 'turbofan' | 'turbojet'). */
  airbreathing?: AirBreathingPropulsionOverrideRequest;
  /** Live physics ramjet/scramjet (kind 'ramjet' | 'scramjet'). */
  physics?: AirBreathingPhysicsOverrideRequest;
  /**
   * J-MC.15-PHASE17-LN (2026-06-07) — Optional nominal thrust vector
   * misalignment from the body +X axis. Default 0.0 ⇒ pure axial
   * thrust (bit-exact baseline). Together with the MC sigmas
   * `thrust_misalignment_{pitch,yaw}_sigma_deg` models the #2 source
   * of control-loss in tactical missiles (AIAA-S-120A §5.2.4).
   * Envelope ±2° per axis (nominal); MC dispersion can add σ on top.
   */
  thrust_misalignment_pitch_deg?: number;
  thrust_misalignment_yaw_deg?: number;
}

/**
 * J-R3.7.4 — Propulsion-burn telemetry surfaced after every override run.
 *
 * Mirror of `py_glue/m13_py/server/schemas.py::PropulsionReport`.
 *
 * `null` on every legacy solid run (`propulsion_override` was `null`)
 * so the wizard can show / hide the audit panel without an extra
 * request. Populated otherwise with the same scalars `/api/propulsion/
 * preview` would surface for the same spec — the composer's ΔV preview
 * and the simulator's actual burn now agree by construction.
 *
 * @req SR-PROP-WIRE-003
 */
export interface PropulsionReport {
  kind: "liquid" | "hybrid" | "turbofan" | "turbojet" | "ramjet" | "scramjet";
  burn_time_s: number;
  total_impulse_Ns: number;
  avg_thrust_sl_N: number;
  avg_isp_s: number;
  /** Derived from the SL/vac split; non-zero ⇒ altitude correction on. */
  nozzle_exit_area_m2: number;
  propellant_consumed_kg: number;
  propellant_initial_kg: number;
  /** True once the engine reached its commanded steady-state thrust. */
  reached_steady_state: boolean;
  /** Hybrid-only: did the grain burn through to grain_outer_radius_m? */
  burned_to_grain_outer: boolean;
  /**
   * J-R3.7.4-THROTTLE — profile-aware telemetry. Defaults are
   * back-compat for legacy scalar runs + hybrid runs (the wizard
   * Stage-4 panel hides these readouts in those modes).
   *
   * @req SR-PROP-THROTTLE-001
   */
  used_throttle_profile?: boolean;
  profile_waypoints?: number;
  min_throttle_commanded?: number;
  max_throttle_commanded?: number;
  cutoff_below_min_throttle_count?: number;
  /** Ramjet/scramjet: operating Mach range [low, high]. */
  mach_envelope?: [number, number];
  /** Ramjet: true if the inlet has unstarted at some point during the burn. */
  inlet_unstart?: boolean;
  /** Scramjet: high-enthalpy derate fraction (0 = none, 1 = fully derated). */
  high_enthalpy_derate?: number;
  /** Scramjet: Mach number at which combustion was initiated. */
  lighting_mach?: number;
}

/**
 * J-R3.6.6 — Tactical seeker spec (wire shape).
 *
 * Mirror of `py_glue/m13_py/server/schemas.py::SeekerOverride`.
 * Field-level invariants (`max_range_m > min_range_m`,
 * `snr_saturation_db > snr_threshold_db`, `fov_half_angle_rad > 0`)
 * are enforced server-side as HTTP 422; the wizard surfaces them
 * inline before submit.
 *
 * @req SR-SEE-WIRE-001 SR-SEE-WIRE-002
 */
export type SeekerKindRequest =
  | "IR"
  | "RFActive"
  | "RFSemiActive"
  | "Optical"
  | "Multispectral";

/**
 * Mirror of `py_glue/m13_py/server/schemas.py::SmokeScreenSpec` (J-R7.CH8.5).
 * One deployed smoke-screen countermeasure that attenuates the seeker LOS
 * (Beer-Lambert). Snake_case keys (Rule #14 wire parity).
 */
export interface SmokeScreenSpec {
  kind?: "CS" | "WhitePhosphorus" | "HC" | "DieselFog";
  deploy_position_ned: number[];
  deploy_time_s?: number;
  initial_density_kg_m3?: number;
  expansion_rate_m_s?: number;
  max_radius_m?: number;
  density_decay_tau_s?: number;
}

export interface SeekerOverrideRequest {
  kind: SeekerKindRequest;
  // J-SEEKER-ACTIVATION — seeker uncage policy (snake_case wire, mirrors the
  // Python SeekerOverride). 'immediate' = armed from launch (LOBL, default);
  // a conditional guard = LOAL. 'range_to_go_below' is valid here (the seeker
  // tick has slant range to target, unlike the guidance compute site).
  activation_guard?:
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
  activation_guard_value?: number | null;
  fov_half_angle_rad?: number;
  boresight_az_rad?: number;
  boresight_el_rad?: number;
  min_range_m?: number;
  max_range_m?: number;
  snr_threshold_db?: number;
  snr_saturation_db?: number;
  reference_range_m?: number;
  nominal_snr_db?: number;
  range_snr_exponent?: number;
  arw_sigma_rad?: number;
  bias_sigma_rad?: number;
  daylight_zenith_max_rad?: number;
  sun_zenith_rad?: number;
  illuminator_on?: boolean;
  countermeasure?: boolean;
  // J-R7.CH8.4 — gimbal stabilisation (FOV cone → gimbal az/el envelope).
  is_gimballed?: boolean;
  gimbal_az_limit_rad?: number;
  gimbal_el_limit_rad?: number;
  // J-R7.CH8.5 — deployed smoke-screen countermeasures + lock threshold.
  smoke_screens?: SmokeScreenSpec[];
  low_transmittance_threshold?: number;
}

/**
 * J-R3.6.6 — Target pose (NED-launch frame).
 *
 * Mirror of `py_glue/m13_py/server/schemas.py::TargetPose`. Required
 * by `RunRequest` whenever `seeker_override` is set — the analyser
 * has nothing to lock onto otherwise.
 *
 * @req SR-SEE-WIRE-001
 */
export interface TargetPoseRequest {
  /** [N, E, D] metres in the launch-anchored NED frame. */
  position_ned: [number, number, number];
  /** [Vn, Ve, Vd] m/s. Zero ⇒ static target. */
  velocity_ned?: [number, number, number];
  /**
   * MAJOR-D (Zarchan Ch.3) — target acceleration [An, Ae, Ad] m/s². The
   * constant target maneuver is the centrepiece homing-loop disturbance;
   * the runner propagates the target with constant-acceleration kinematics
   * and APN consumes it directly. Zero ⇒ constant-velocity / static.
   */
  acceleration_ned?: [number, number, number];
  /** Hint passed to `TargetState.moving` server-side. */
  moving?: boolean;
  /**
   * Zarchan Ch.6 "Practical Evasive Maneuvers" — how `acceleration_ned`
   * (the amplitude) is shaped over time: `constant` = Ch.5 step (legacy);
   * `weave` = barrel-roll A·sin(ω·t); `vertical_s` = square wave (always
   * max-g). Time-varying kinds induce more miss than constant (J-R7.CH6.1).
   */
  maneuver_kind?: "constant" | "weave" | "vertical_s";
  /** Angular frequency ω (rad/s) for `weave` / `vertical_s`; required > 0. */
  maneuver_freq_rad_s?: number;
}

/** Geographic target preserved across the run wire. The backend resolves MSL
 * to WGS84 HAE and derives the NED target pose through its geodesy SSOT; the
 * browser never supplies a flat-earth physics approximation. */
export interface GeodeticTargetRequest {
  lat_deg: number;
  lon_deg: number;
  altitude_m: number;
  altitude_reference: "msl" | "hae";
  resolved_altitude_hae_m?: number | null;
  velocity_ned?: [number, number, number];
  acceleration_ned?: [number, number, number];
  moving?: boolean;
  is_ground_surface?: boolean;
  maneuver_kind?: "constant" | "weave" | "vertical_s";
  maneuver_freq_rad_s?: number;
}

export interface GeodeticLaunchOrigin {
  lat_deg: number;
  lon_deg: number;
  altitude_msl_m: number;
  altitude_hae_m: number;
}

/**
 * J-R7.46 (Zarchan Ch.4, Noise Analysis) — realistic homing-loop seeker
 * LOS-rate noise. Mirror of Python `schemas.SeekerLosNoise` (snake_case
 * wire keys, Rule #14). Drives the *guidance command* live in the tick
 * loop (distinct from `seeker_override`, the post-run SNR/FOV analyser).
 * pn / apn / pn-biased consume the LOS rate; optimal-pn honors seeker coast
 * only, while other laws ignore it.
 */
export interface SeekerLosNoiseRequest {
  /**
   * Per-sample white-noise one-sigma on the LOS angle (milliradians).
   * Typical tactical seeker 0.1-2 mrad. 0 ⇒ no white noise.
   */
  angle_noise_sigma_mrad: number;
  /**
   * Per-engagement constant boresight-bias one-sigma (milliradians),
   * sampled once at the start of the run. 0 ⇒ no bias.
   */
  angle_bias_sigma_mrad: number;
  /**
   * Zarchan Ch.7 two-state fading-memory factor β ∈ [0, 1) — the single
   * noise/lag knob (Table 7.1: G=1−β², H=(1−β)²). β≈0.8 Zarchan nominal;
   * higher β = less noise + more lag (Figs 7.2-7.3). β=0 ⇒ finite-difference
   * corner (NO smoothing) — a deliberate raw-seeker experiment (error-severity
   * advisory; strict 422). Omitted (null/undefined) ⇒ smart default: the
   * filter is mandatory under noise, so the server defaults β to 0.8 when
   * angle_noise_sigma_mrad > 0, else 0.0.
   */
  filter_beta?: number | null;
  /**
   * Seeker LOS sample rate Ts⁻¹ (Hz), DECOUPLED from the integration step
   * H (= RunRequest.dt). Zarchan Ch.7: Ts/H must be a large integer; the
   * server snaps Ts to the nearest integer multiple of dt and warns if it
   * differs or if Ts/H = 1 (degenerate). Omitted (null/undefined) ⇒ the
   * Zarchan nominal 10 Hz (Ts = 0.1 s) when a seeker is active, coherent
   * with the β = 0.8 nominal. Mirrors Python `schemas.SeekerLosNoise`
   * (snake_case, Rule #14).
   */
  sample_rate_hz?: number | null;
  /**
   * Run the Zarchan Ch.7 three-state target-maneuver estimator (Listing 7.4)
   * so Augmented PN consumes the ESTIMATED target acceleration (range × LOS
   * pseudo-measurement + known missile accel) instead of the truth one. Only
   * the Augmented-PN family consumes it; other laws ignore it (the server
   * emits a non-blocking advisory then). Default false. Mirrors Python
   * `schemas.SeekerLosNoise.estimate_target_maneuver` (snake_case, Rule #14).
   */
  estimate_target_maneuver?: boolean | null;
  /**
   * DEPRECATED (use `filter_beta`). Legacy first-order-IIR cutoff (Hz);
   * bridged to the Ch.7 β at the run boundary (β = exp(−π·f_c·dt)).
   * 0 ⇒ unused.
   */
  filter_cutoff_hz?: number;
  /**
   * RNG seed for the noise sequence. null/omitted ⇒ a fixed canonical
   * seed so the run stays deterministic (Rule #20).
   */
  seed?: number | null;
}

/**
 * J-R3.6.6 — Per-run seeker performance summary surfaced by /api/runs.
 *
 * Mirror of `py_glue/m13_py/server/schemas.py::SeekerReport`.
 * `null` on every legacy run (no `seeker_override` was sent) so the
 * Stage 4 panel can hide itself. Populated otherwise with the same
 * numbers the C++ `SeekerModel.measure` would produce per snapshot,
 * aggregated across the run.
 *
 * @req SR-SEE-WIRE-003
 */
export type SeekerFailReason =
  | "None"
  | "OutOfFov"
  | "OutOfRange"
  | "SnrTooLow"
  | "IlluminatorOff"
  | "Jammed"
  | "DaylightFailure";

export interface SeekerReport {
  kind: SeekerKindRequest;
  measurements_total: number;
  locked_ticks: number;
  /** First snapshot time (s) at which lock was acquired. Null when never locked. */
  lock_acquired_time_s: number | null;
  /** Last snapshot time (s) at which the seeker was locked. Null when never locked. */
  lock_lost_time_s: number | null;
  /** Cumulative seconds the seeker held lock. */
  lock_duration_s: number;
  /** Largest range while locked (m). 0 when never locked or passive. */
  max_range_during_lock_m: number;
  /** Smallest range while locked (m). 0 when never locked or passive. */
  min_range_during_lock_m: number;
  /** Peak SNR observed while locked (dB). */
  peak_snr_db: number;
  /** SNR at the last locked tick (dB). */
  final_snr_db: number;
  /** ‖LOS rate‖ at the final locked tick (deg/s). */
  final_los_rate_dps_norm: number;
  /** Number of locked → not-locked transitions. */
  lost_of_lock_count: number;
  /** Most common fail reason while not locked. */
  primary_fail_reason: SeekerFailReason;
  /** Echoed from the request. */
  target_position_ned: [number, number, number];
  /** Echoed from the request. */
  target_velocity_ned: [number, number, number];

  // ── J-R11.8.2 — Extended physics-based seeker metrics ──────────
  // All fields below are OPTIONAL and default to null/undefined when
  // the backend has not yet populated them (forward-compat with the
  // R11.0..R11.7 work-in-progress: image formation, target signature,
  // atmospheric propagation, clutter, gimbal, image processing,
  // countermeasures, multi-mode handoff). Legacy responses that only
  // populate the kinematic block above keep all 7 sections hidden.
  //
  // @req SR-PRODPAGE-EXT (placeholder — parent will assign final SR id)

  /** Per-band SNR breakdown (R11.1 target signature + R11.2 atmospheric).
   *  Keys are one of 'visible' | 'nir' | 'swir' | 'mwir' | 'lwir'. */
  per_band_snr_db?: Record<string, number> | null;

  /** Image-formation point-spread-function FWHM (R11.0). */
  psf_fwhm_arcsec?: number | null;
  /** Image-formation detector noise floor (R11.0), in raw DN. */
  detector_noise_floor_dn?: number | null;

  /** Cumulative atmospheric attenuation across the engagement (R11.2). */
  atmospheric_attenuation_db?: number | null;
  /** Weather profile fed to the atmospheric model.
   *  Expected values: 'clear' | 'haze' | 'rain' | 'fog' | 'cloud_cover' | 'humid'. */
  weather_condition?: string | null;

  /** Mean background SNR observed across locked snapshots (R11.2). */
  background_snr_mean_db?: number | null;
  /** Dominant scene type fed to the clutter model.
   *  Expected: 'sky' | 'terrain' | 'sea_calm' | 'sea_storm' | 'urban_hot' | ... */
  scene_type?: string | null;

  /** Gimbal settling time to within tolerance after a step command (R11.3). */
  gimbal_settling_time_s?: number | null;
  /** Number of gimbal slew-rate saturation events (R11.3). */
  gimbal_slew_saturation_events?: number | null;
  /** Maximum LOS rate the gimbal had to track (deg/s) (R11.3). */
  gimbal_max_los_rate_dps?: number | null;

  /** Countermeasure events fired against the seeker (R11.5, visible-only project). */
  countermeasure_events?: Array<{
    /** Time of the event (s). */
    t: number;
    /** Event kind: 'smoke_obscure' | 'flare' | 'chaff' | 'dircm'. */
    kind: string;
    /** SNR loss (dB) attributed to the event. */
    effect_db: number;
  }> | null;

  /** DSMAC scene-match correlation peak (R11.6). */
  dsmac_correlation_peak?: number | null;
  /** DSMAC position-fix error (m) — distance between fix and ground truth (R11.6). */
  dsmac_position_fix_m?: number | null;
}

/**
 * J-R3.6.7 — Cold-gas RCS thruster spec (wire shape).
 *
 * Mirror of `py_glue/m13_py/server/schemas.py::RcsThrusterSpec`.
 * The server normalises `direction_body` internally, so the wizard
 * can pass either a unit vector or any non-zero direction.
 *
 * @req SR-RCS-WIRE-001
 */
export interface RcsThrusterSpecRequest {
  name?: string;
  /** Body-frame thrust direction (3 components). Need not be unit. */
  direction_body: [number, number, number];
  /** Body-frame moment arm from CG to nozzle exit (m). */
  position_body: [number, number, number];
  nominal_thrust_N: number;
  specific_impulse_s?: number;
  min_pulse_width_s?: number;
  impulse_bit_Ns?: number;
}

/**
 * J-R3.6.7 — Tank + regulator config (wire shape).
 *
 * Mirror of `py_glue/m13_py/server/schemas.py::RcsConfigSpec`.
 * `regulator_pressure_Pa > shutoff_pressure_Pa` is enforced
 * server-side as HTTP 422.
 */
export interface RcsConfigSpecRequest {
  initial_propellant_mass_kg?: number;
  tank_volume_m3?: number;
  tank_temperature_K?: number;
  regulator_pressure_Pa?: number;
  shutoff_pressure_Pa?: number;
  /** Blowdown thermodynamic exponent. 1.0 = isothermal, 1.4 = adiabatic N2. */
  gamma_adiabatic?: number;
}

/**
 * J-ACT-MODEL — Simulation fin-servo model passed to /api/runs (wire shape).
 *
 * Mirror of `py_glue/m13_py/server/schemas.py::ActuatorOverride` (Rule #14
 * snake_case parity). Degrees on the wire (the server converts to radians).
 * This is the actuator MODEL the simulator integrates — the plant the
 * autopilot is designed against — NOT the Stage 6.0 hardware servo pick.
 *
 * @req SR-DSN-ACTUATOR-MODEL-WIRE-001 Rule #14 Rule #16
 */
export interface ActuatorOverrideRequest {
  /** Explicit simulation dynamics; omitted legacy payloads are first-order. */
  kind?: "first_order" | "ideal";
  /** First-order servo time constant (s), (0, 1]. */
  tau_servo_s: number;
  /** Max fin deflection (deg, positive), (0, 90]. */
  delta_max_deg: number;
  /** Min fin deflection (deg, negative), [-90, 0). */
  delta_min_deg: number;
  /** Max slew rate (deg/s), (0, 2000]. */
  rate_max_dps: number;
}

/**
 * J-R3.6.7 — Full RCS spec passed to /api/runs (wire shape).
 *
 * Mirror of `py_glue/m13_py/server/schemas.py::RcsOverride`.
 * When set, the simulator attaches a live `ColdGasRcsModel` and
 * fires it per tick via `Simulator.set_rcs_command`.
 *
 * @req SR-RCS-WIRE-001 SR-RCS-WIRE-002
 */
export interface RcsOverrideRequest {
  /** 1-32 thrusters. */
  thrusters: RcsThrusterSpecRequest[];
  config?: RcsConfigSpecRequest;
  initial_propellant_mass_kg: number;
}

/**
 * J-R3.6.7 — Per-run cold-gas RCS performance summary (wire shape).
 *
 * Mirror of `py_glue/m13_py/server/schemas.py::RcsReport`. `null` on
 * every legacy run so the Stage 4 panel hides itself.
 *
 * @req SR-RCS-WIRE-003
 */
export type RcsVerdictKind = "Nominal" | "Warning" | "Depleted";

export interface RcsReport {
  n_thrusters: number;
  firing_counts: number[];
  total_firings: number;
  initial_propellant_kg: number;
  final_propellant_kg: number;
  propellant_consumed_kg: number;
  propellant_fraction_remaining: number;
  final_tank_pressure_Pa: number;
  initial_tank_pressure_Pa: number;
  tank_pressure_ratio: number;
  cumulative_impulse_Ns: number;
  verdict: RcsVerdictKind;
  /** Index of the thruster with the most firings (-1 if none fired). */
  most_active_thruster: number;
  /** Per-thruster utilization (firing_counts[i] / max_counts). */
  thruster_utilization: number[];
  /** ‖last_force_body_N‖ at run end (diagnostic). */
  final_force_magnitude_N: number;
  /** ‖last_moment_body_Nm‖ at run end (diagnostic). */
  final_moment_magnitude_Nm: number;
}

/**
 * J-R7.34.5 — Sandbox Mode severity vocabulary for ``RunWarning``.
 *
 * Mirrors ``WarningSeverity`` in ``py_glue/m13_py/server/_warnings.py``.
 * Drift between the two sides fails Rule #14 (schema parity).
 *
 *   - 'info'  — educational, no design concern (e.g. "the conservative
 *               envelope is also acceptable").
 *   - 'warn'  — probable design issue, run proceeds (e.g. "PID for an
 *               unstable airframe — observe acceptance metrics").
 *   - 'error' — severe. Default mode: ships in `warnings[]` (UI may
 *               style it red). Strict mode (`strict_physics_check=true`):
 *               escalated to HTTP 422 before the run starts.
 *
 * @req SR-DSN-SANDBOX-WARN-004 Rule #14
 */
export type RunWarningSeverity = "info" | "warn" | "error";

/**
 * J-R7.34.5 — A non-blocking advisory attached to a `RunResponse`.
 *
 * Mirrors `py_glue.m13_py.server._warnings.RunWarning`. Field names
 * are single-word so `CamelAliasModel` on the Python side produces
 * aliases identical to the field names — no rename on the wire.
 *
 * @req SR-DSN-SANDBOX-WARN-004 Rule #14
 */
export interface RunWarning {
  /** Stable rule identifier, e.g. 'rule-18', 'rule-32'. */
  rule: string;
  severity: RunWarningSeverity;
  /** Human-readable, single-line, ~80 chars. */
  message: string;
  /** Rule-specific structured payload (paths, values, allowed-set, etc.). */
  details: Record<string, unknown>;
}

/**
 * Rule id the backend emits (`_warnings.collect_seeker_los_warnings`) when a
 * proportional-navigation homing loop ran on an IDEALIZED, noise-free
 * line-of-sight rate (computed from truth geometry) instead of a real, noisy,
 * fading-memory-filtered seeker measurement (Zarchan Ch.7). When this rule is
 * present the resolved miss / command-effort KPIs are OPTIMISTIC.
 */
export const SEEKER_LOS_IDEAL_RULE = "rule-16-seeker-los-ideal";

/**
 * Rule #36 (output provenance, KPI granularity) — derive the line-of-sight-rate
 * fidelity tag for the miss-distance KPI from the run's advisory list.
 *
 * Returns `'idealized (optimistic)'` when the homing loop used an idealized
 * noise-free LOS rate (backend `rule-16-seeker-los-ideal`, Zarchan Ch.7), else
 * `null` (a realistic noisy-seeker run, or not a LOS-rate homing run at all).
 * The caller attaches the label next to the miss KPI so the optimistic number
 * is never read in isolation — the separate `<RunWarningsBanner>` discloses the
 * same thing but can be collapsed or shown on a different Stage 4 tab.
 *
 * Pure + deterministic: the output is a function of the input array only
 * (Rule #20). The backend is the single source of truth for the idealization
 * decision (Rule #23) — this never re-derives it from the run request client-side.
 */
export function missLosFidelity(
  warnings: readonly RunWarning[] | null | undefined,
): "idealized (optimistic)" | null {
  if (!warnings || warnings.length === 0) return null;
  return warnings.some((w) => w.rule === SEEKER_LOS_IDEAL_RULE)
    ? "idealized (optimistic)"
    : null;
}

/**
 * Rule id the backend emits (`_warnings.collect_target_maneuver_truth_warnings`)
 * when an Augmented-PN homing loop compensated a MANEUVERING target with the
 * TRUE target acceleration (the three-state estimator was off) instead of an
 * estimate from a noisy seeker (Zarchan Ch.7). When present the resolved miss /
 * command-effort KPIs are OPTIMISTIC — APN had perfect, zero-lag maneuver
 * knowledge no real missile has.
 */
export const APN_TRUTH_ACCEL_RULE = "rule-16-apn-truth-target-accel";

/**
 * Rule #36 (output provenance, KPI granularity) — derive the TARGET-MANEUVER
 * fidelity tag for the miss-distance KPI from the run's advisory list.
 *
 * Returns `'truth (optimistic)'` when APN augmented with the true target
 * acceleration (backend `rule-16-apn-truth-target-accel`, Zarchan Ch.7), else
 * `null` (the maneuver was estimated, the target was not maneuvering, or the law
 * is not APN-family). The caller attaches the label next to the miss KPI so the
 * optimistic number is never read in isolation. This is INDEPENDENT of
 * {@link missLosFidelity}: a run can have a realistic noisy LOS rate yet still
 * feed APN a truth maneuver — both, one, or neither caveat may apply.
 *
 * Pure + deterministic (Rule #20). The backend is the single source of truth for
 * the idealization decision (Rule #23) — never re-derived client-side.
 */
export function missManeuverFidelity(
  warnings: readonly RunWarning[] | null | undefined,
): "truth (optimistic)" | null {
  if (!warnings || warnings.length === 0) return null;
  return warnings.some((w) => w.rule === APN_TRUTH_ACCEL_RULE)
    ? "truth (optimistic)"
    : null;
}

/**
 * J-R7.10.1 — 4 launcher-specific scalars (Rule #17 acceptance metrics).
 *
 * Mirrors `py_glue.m13_py.server.acceptance.LauncherReleaseMetrics`
 * 1:1. Snake_case on the wire because `acceptance.py` uses plain
 * `BaseModel` (no `_AliasModel` alias generator).
 *
 * @req SR-LAUNCH-METRICS-001 Rule #14 Rule #17
 */
export interface LauncherReleaseMetrics {
  exit_velocity_mps: number;
  tip_off_omega_rad_s: number;
  initial_dispersion_cep_m: number;
  release_time_s: number;
}

/**
 * J-R7.10.1 — Rule #17 AcceptanceReport (8 canonical + 4 launcher metrics).
 *
 * Mirrors `py_glue.m13_py.server.acceptance.AcceptanceReport` 1:1.
 * The 8 canonical fields are **required** floats per Rule #17 — a
 * `null`/missing field on the Python side would break Rule #13
 * (silent fallback); see the Pydantic model docstring for the
 * Jackson VII thresholds.
 *
 * Wire field names are snake_case (the Python model uses plain
 * `BaseModel` without an alias generator). Pre-J-R7.10.1 clients
 * that ignore this field on the response continue to work — TS
 * interfaces tolerate unknown properties.
 *
 * @req SR-LAUNCH-METRICS-001 Rule #14 Rule #17 Rule #25
 */
export interface AcceptanceReport {
  /**
   * Physical variable the controller tracks (Rule #36): the 8 metrics
   * characterise a STEP in this variable, so an attitude/rate response is never
   * read as an accel response.
   *  - `normal_accel` — acceleration autopilot (three-loop): a_z step.
   *  - `attitude`     — attitude+rate inner loop (pid/lqr/h∞/smc/lmpc/nmpc): θ step.
   *  - `angular_accel`— angular-accel inner loop (dynamic-inversion / INDI): q̇ step.
   */
  command_kind: "normal_accel" | "attitude" | "angular_accel";
  /** Time to reach 90% of step command (s). */
  rise_time_s: number;
  /** Time to settle within ±2% band (s). */
  settling_time_s: number;
  /** Peak overshoot as % of command. Threshold ≤ 30%. */
  overshoot_pct: number;
  /** Steady-state error as % of command. Threshold ≤ 5%. */
  steady_state_error_pct: number;
  /** Uncommanded axis motion as % of command axis. Threshold ≤ 10%. */
  cross_coupling_pct: number;
  /** Gain margin (dB). Threshold ≥ 6 dB (Jackson VII). ≥1e300 = unbounded
   * (no -180° crossover on the vehicle loop) — render '∞'. */
  gain_margin_db: number;
  /** Phase margin (deg). Threshold ≥ 30° (Jackson VII). */
  phase_margin_deg: number;
  /** Delay from command to first motion (ms). */
  command_to_motion_lag_ms: number;
  /** J-MARGINS-MIGRATE §E.1 — GM/PM origin stamp (Rule #90):
   * 'canonical' = controller-class characterisation on the canonical plant;
   * 'vehicle_trajectory' = worst-case of the RUN VEHICLE's linearised loop
   * at critical trajectory (Mach, altitude) points. */
  margin_source?: "canonical" | "vehicle_trajectory" | null;
  /** Trajectory (Mach, altitude) points swept (§E.1). */
  margin_points_swept?: number | null;
  /** Mach of the worst vehicle-derived gain margin. */
  margin_worst_gm_mach?: number | null;
  /** Mach of the worst vehicle-derived phase margin. */
  margin_worst_pm_mach?: number | null;
  /** False ⇒ no -180° crossover anywhere — GM unbounded (1e308 sentinel). */
  margin_gm_crossover_found?: boolean | null;
}

/**
 * MAJOR-2 (Zarchan Ch.2/Ch.3) — closest-point-of-approach miss distance.
 *
 * Mirrors the Python `MissReport`. Present on `RunResponse.miss` only when the
 * closed-loop run carried an engagement target. `intercepted` distinguishes a
 * resolved analytic CPA (sub-metre accurate) from a run that never reached a
 * clean closest approach — in which case `miss_distance_m` is null and
 * `min_range_m` carries the running closest approach observed. Every numeric
 * field is nullable so the UI renders "—" rather than a fabricated value
 * (Rule #36 output provenance).
 */
export interface MissReport {
  // J-R7.71 — provenance of the miss metric (Rule #36 self-documenting):
  // 'cpa' = closed-loop closest-point-of-approach (guided homing run);
  // 'ballistic_impact' = open-loop ground-impact-vs-aim CEP from the real
  // 6-DOF descent (unguided ballistic with a fixed aim point). Defaulted on
  // the read path for pre-J-R7.71 payloads that omit it.
  metric_kind:
    | "cpa"
    | "target_entry"
    | "running_min_range"
    | "ballistic_impact";
  intercepted: boolean;
  miss_distance_m: number | null;
  // Signed vertical (altitude) miss at CPA, +up (Zarchan Ch.3): positive ⇒
  // target above the missile, negative ⇒ below. Null unless intercepted.
  miss_vertical_m: number | null;
  time_of_cpa_s: number | null;
  min_range_m: number | null;
  target_reached?: boolean;
  time_of_target_reach_s?: number | null;
  range_at_target_reach_m?: number | null;
  // MAJOR-4 — intercept-accuracy acceptance gate. `hit` is the first-class
  // miss PASS/FAIL: achieved miss <= success_radius_m. Both null when no
  // threshold was supplied (no fabricated verdict — Rule #36).
  success_radius_m: number | null;
  hit: boolean | null;
  // J-R7.MISSION-TARGET-SIM-REACH — physical-footprint gate (Stage 2.5
  // radius_m), distinct from the accuracy gate. physical_hit = miss <=
  // target_radius_m. Both null when no threshold (Rule #36).
  target_radius_m: number | null;
  physical_hit: boolean | null;
  // J-R7.MISSION-TARGET-SIM-REACH — time-on-target gate. tof_met = achieved
  // ToF <= success_tof_s. Both null when no threshold (Rule #36).
  success_tof_s: number | null;
  tof_met: boolean | null;
}

/**
 * R7.PAGE29-REACH (Rule #16 F12) — Stage 2.8 success-criteria gates that are
 * not target-relative (terminal speed). `null` on the RunResponse unless a
 * threshold was requested; every field is nullable so the UI renders "—"
 * rather than a fabricated value (Rule #36 output provenance).
 */
export interface SuccessReport {
  min_terminal_velocity_mps: number | null;
  // Achieved terminal speed = ‖vel_ned‖ at the final simulated state.
  terminal_velocity_mps: number | null;
  // PASS/FAIL: achieved >= min_terminal_velocity_mps. null when no threshold
  // or no finite terminal speed (Rule #36).
  terminal_velocity_met: boolean | null;
}

/**
 * J-R7.RULE51.3 — D1-D closure (Rule #51 + Rule #56).
 *
 * Honest end-of-run discriminator. Mirror of Python ``schemas.ImpactEvent``.
 * Pre-J-R7.RULE51.3 the Cesium pin (`Page43Map.vue`) rendered a red "IMPACT"
 * marker at the last sample for EVERY run. The pin now reads
 * ``impact_event.kind`` so it can distinguish impact, technical failure,
 * and elapsed horizon without fabricating a verdict.
 *
 * @req SR-DSN-IMPACT-EVENT-001 Rule #36 Rule #51 Rule #56
 */
export interface ImpactEvent {
  /** `failed` is a simulation/runtime failure. Envelope violations are
   * reported separately and do not end a run. */
  kind: "ground_impact" | "target_intercept" | "failed" | "horizon";
  /** Sim time at the end-of-run sample, seconds. */
  t_s: number;
  /** Altitude above launch at the end-of-run sample, metres. NOT clamped
   * to zero — sea-skim regimes below MSL retain their sign (Rule #36). */
  altitude_m: number;
  /** Absolute WGS84 HAE and collision-surface clearance at termination. */
  geodetic_altitude_hae_m?: number | null;
  ground_clearance_m?: number | null;
  /** Collision/clearance surface provenance at termination. */
  ground_surface_kind?: GroundSurfaceKind | null;
  /** Technical failure reason for `kind='failed'`; null otherwise. */
  reason: string | null;
}

/**
 * J-GNC-FP (plan §5.5) — one segment of the effective-guidance-program
 * summary. Combines the authored segment (`law_id`/`guard`/`guard_value`) with
 * the observed activation window read back from the closed-loop trace. Mirrors
 * Python `schemas.GuidanceProgramEffectiveSegment`.
 */
export interface GuidanceProgramEffectiveSegment {
  index: number;
  law_id: string;
  /** Optional for persisted pre-v2 traces; every new v2 run supplies it. */
  possible_output_domains?: GuidanceOutputDomainName[];
  effective_output_domains?: GuidanceOutputDomainName[] | null;
  effective_output_composition?: GuidanceOutputCompositionName | null;
  reference_output_domains?: GuidanceOutputDomainName[] | null;
  guard: string;
  guard_value: number | null;
  /** Sim time (s) at which the sequencer activated this step; null if it
   *  never activated (an unreached-phase guard upstream froze the program). */
  activated_at_s: number | null;
  /** Real flight phase at activation (distinct from the guidance step). */
  activated_at_flight_phase: number | null;
  /** Sim time (s) at which the NEXT segment activated; null if this segment
   *  ran to end-of-flight (still active at the final tick) or never
   *  activated — an honest gap, never a fabricated end (Rule #36). */
  exited_at_s: number | null;
  exited_at_flight_phase: number | null;
}

/**
 * J-GNC-FP (plan §5.5) — compact summary of the guidance program that actually
 * drove the run. Lets the run result show the real flight phase SEPARATELY
 * from the active guidance step (plan §6.5) without walking the per-tick
 * `gnc_trace`. Mirrors Python `schemas.GuidanceProgramEffective`. `null` on
 * open-loop / no-guidance runs (Rule #36 — no program, no summary).
 */
export interface GuidanceProgramEffective {
  source: "authored" | "template" | "single_law_default";
  segments: GuidanceProgramEffectiveSegment[];
}

/**
 * J-GNC-UI-05 §5.9 — one node of the backend-derived subsystem health chain.
 * Mirrors Python `schemas.SubsystemNodeHealth` (Rule #14). Every status is
 * grounded in a discrete C++ verdict/count echoed in `reason_text`; missing
 * evidence is `unavailable`, never a fabricated `ok` (Rule #36).
 */
interface SubsystemNodeHealthBase {
  status:
    | "ok"
    | "degraded"
    | "warning"
    | "failed"
    | "inhibited"
    | "unavailable";
  reason_code: string;
  reason_text: string;
  source: string;
  sample_time_s?: number | null;
  causal_role:
    | "symptom"
    | "candidate_cause"
    | "confirmed_cause"
    | "not_isolated";
  linked_chart_id?: string | null;
  inhibited_by?: "navigation" | null;
}

export interface NavigationSubsystemNodeHealth extends SubsystemNodeHealthBase {
  subsystem: "navigation";
  navigation_usable: boolean | null;
  navigation_state_valid: boolean | null;
  navigation_failure_reason: number | null;
  navigation_failure_reason_name: string;
  first_invalid_time_s: number | null;
  last_valid_time_s: number | null;
  measurement_time_reference_s: number | null;
  measurement_freshness: NavigationMeasurementFreshness[];
}

export interface NonNavigationSubsystemNodeHealth extends SubsystemNodeHealthBase {
  subsystem: "sensors" | "guidance" | "control" | "allocation" | "actuation";
  navigation_state_valid?: boolean | null;
  navigation_failure_reason?: number | null;
}

export type SubsystemNodeHealth =
  | NavigationSubsystemNodeHealth
  | NonNavigationSubsystemNodeHealth;

export interface NavigationMeasurementFreshness {
  sensor: "gps" | "imu" | "baro" | "mag";
  supported: boolean;
  last_accepted_time_s: number | null;
  age_s: number | null;
  last_status: number;
}

/**
 * J-GNC-UI-05 §5.9 — the Sensors→Navigation→Guidance→Control→Allocation→
 * Actuation health chain. Mirrors Python `schemas.SubsystemHealthReport`.
 * `source` is `derived_from_gnc_trace` or `no_closed_loop_trace` (open-loop:
 * every node unavailable).
 */
export interface SubsystemHealthReport {
  source: string;
  nodes: SubsystemNodeHealth[];
}

export interface RunResponse {
  preset: string;
  duration: number;
  steps: number;
  final_time: number;
  max_altitude: number;
  flight_phase_final: number;
  /**
   * J-R7.RULE51.1 — D1-B closure (Rule #51 KPI truth-source). Peak dynamic
   * pressure computed by the C++ Simulator on integration ticks
   * (`Simulator::peak_q_pa_`). Pre-fix `mapRunResponse` re-derived
   * `max_q_pa` from `samples[].q` (subsampled history), losing 0.05 s
   * boost-coast peaks and silently signing structural-limit breaches as
   * PASS. Always populated — even when `RunRequest.max_q_pa = 0`. The
   * KPI banner in Stage 4 sign-off now ALWAYS uses this truth field.
   *
   * Optional in TS interface so legacy test fixtures (which mock
   * RunResponse by hand) don't all need a 3-field sweep — `mapRunResponse`
   * falls back to the subsampled history peak when missing, which keeps
   * the visual scaffolding alive on a stale fixture. The Python Pydantic
   * `RunResponse` model has it as REQUIRED, so the real REST round-trip
   * always carries the truth value. Wire-level parity is enforced by
   * `py_glue/tests/test_run_response_kpi_truth_source.py` (J-R7.RULE51.1).
   *
   * @req SR-CONS-ENVELOPE-001 SR-DSN-KPI-TRUTH-001 Rule #51
   */
  peak_q_pa?: number;
  /**
   * J-R7.RULE51.2 — D1-C closure (Rule #51 KPI truth-source). Peak
   * |acceleration_body| / g_earth computed by the C++ Simulator on
   * integration ticks (`Simulator::peak_g_load_`). The full vector
   * magnitude — NOT the pre-fix scalar speed derivative
   * `1 + |dvx/dt|/9.81` which lost every lateral-only g (a sustained
   * 5 g turn with constant scalar speed pre-fix read 1 g). Always
   * populated — even when `RunRequest.g_load_max = 0`.
   *
   * Optional in TS for the same fixture-compatibility reason as
   * `peak_q_pa`. Required on the Python side; wire-level parity test
   * enforces the backend always sends it.
   *
   * @req SR-CONS-GLOAD-001 SR-DSN-KPI-TRUTH-002 Rule #51
   */
  peak_lateral_g?: number;
  /**
   * J-R7.RULE51.3 — D1-D closure (Rule #51 + Rule #56). Honest end-of-run
   * event. The Cesium pin in `Page43Map.vue` renders its label + colour
   * from `kind` instead of the pre-fix unconditional "IMPACT".
   *
   * Optional in TS for fixture compatibility; required in Python; wire
   * parity enforced by `test_run_response_kpi_truth_source.py`. When
   * `mapRunResponse` sees `undefined` it falls back to a `horizon`-kind
   * event so the Cesium pin doesn't crash on stale fixtures.
   *
   * @req SR-DSN-IMPACT-EVENT-001 Rule #51 Rule #56
   */
  impact_event?: ImpactEvent;
  /** Immutable launch origin consumed by this run (both MSL and HAE). */
  launch_geodetic_at_run?: GeodeticLaunchOrigin | null;
  /** Immutable target snapshot consumed by this run (Rule #73/#89). */
  target_geodetic_at_run?: GeodeticTargetRequest | null;
  target_pose_at_run?: TargetPoseRequest | null;
  history: SnapshotOut[];
  /**
   * J-GNC-OBSERVABILITY — closed-loop GNC chain trace.
   *
   * Populated only by the C++ `ClosedLoopRunner` path. This preserves the
   * data that cannot be reconstructed from `history[]`: scheduler stage
   * firing, navigation estimate, guidance commands, control outputs,
   * allocator commands, saturation flags, and paired actual actuator/aero
   * response. `null`/omitted is an honest no-trace source (legacy fixture,
   * open-loop websocket, mock preview), never an all-zero controller.
   */
  gnc_trace?: GncTraceSample[] | null;
  /** Exact mission-generated table package accepted by this run. */
  guidance_reference_package?: GuidanceReferencePackageBinding | null;
  // J-FRG-CLOSED-LOOP-BACKEND-PARITY (Phase 3, Rule #73/#89) — execution-
  // derived Fused Reserve identity (executed mode + core read-back), proven
  // from the runner trace, not the request. null on non-fused runs (Rule #36).
  frg_execution?: FrgExecution | null;
  // J-GNC-FP (plan §5.5) — compact effective-guidance-program summary. `null`
  // on open-loop / no-guidance runs (Rule #36). Lets the run result show the
  // real flight phase separately from the active guidance step (plan §6.5).
  guidance_program_effective?: GuidanceProgramEffective | null;
  // R3.8.8 — non-null only when the run had ablation enabled.
  ablation?: AblationReport | null;
  // R3.8.9 — non-null only when stabilization_mode === 'spin'.
  spin?: SpinReport | null;
  // R3.x — non-null only when wind_profile was provided + non-empty.
  wind?: WindReport | null;
  // J-ENV-MSIS — sealed provenance of the empirical-atmosphere profile the run
  // consumed. null on legacy ISA runs (atmosphere_profile_id unset). Rule
  // #36/#88 disclosure — Page 4.5 renders the KPI-bar chip from this.
  atmosphere_provenance?: AtmosphereProvenanceReport | null;
  // R3.x — always populated (peak g-load is informative even when
  // the envelope check is disabled).
  g_load?: GLoadReport | null;
  // Always populated. Structural-envelope (max-Q) + geofence peaks and the
  // first qualification-violation reason. @req SR-CONS-ENVELOPE-001
  envelope?: EnvelopeReport | null;
  // J-AER-OVR — always populated. Reports which aero path the simulator
  // actually consumed (override / catalog / synthetic) so the wizard
  // can render an audit block confirming the user's selections.
  aero?: AeroReport | null;
  // J-R3.7.4 — non-null only when propulsion_override was supplied
  // (legacy solid runs leave this as null for bit-exact compatibility).
  propulsion?: PropulsionReport | null;
  // J-R3.6.6 — non-null only when seeker_override + target_pose were
  // supplied. Driven by the offline post-run analyser walking
  // sim.history through the C++ SeekerModel.
  seeker?: SeekerReport | null;
  // J-R3.6.7 — non-null only when rcs_override was supplied. Surfaced
  // from the live-attached ColdGasRcsModel's terminal state.
  rcs?: RcsReport | null;
  // J-R7.10.1 — Rule #17 acceptance metrics (8 canonical + 4 launcher).
  // Non-null when the verify pipeline computed step-response metrics +
  // launcher release diagnostics for the run. Pre-J-R7.10.1 + legacy
  // runs leave this null. The Compare view (J-R7.34.9) reads this
  // sidecar to build the side-by-side metrics table; legacy/null runs
  // surface "—" per missing cell so the UI never lies (Rule #13).
  // @req SR-LAUNCH-METRICS-001 Rule #17
  acceptance?: AcceptanceReport | null;
  // J-R7.62 — Rule #17 launcher release diagnostics (top-level sidecar,
  // beside spin/aero/miss). Non-null only when the run attached a non-
  // free_body launcher AND it released. Controller-independent (unlike
  // `acceptance`, which is three-loop-gated) — so a ballistic TEL launch
  // surfaces tip-off too. Null runs render no LauncherReportPanel (Rule #36 —
  // never a fabricated zero). Closes the Page 2.3 Rule #31 L7 gap.
  // @req SR-LAUNCH-METRICS-001 Rule #16 Rule #17 Rule #36
  launcher?: LauncherReleaseMetrics | null;
  // MAJOR-2 (Zarchan Ch.2/Ch.3) — closest-point-of-approach miss distance.
  // `null` on open-loop / no-target runs; populated only when the closed-loop
  // runner carried an engagement target. The UI renders the metric as
  // unavailable ("—") when this is null — never a fabricated constant
  // (Rule #36 output provenance). @req SR-CTL-TB-MISS-001
  miss?: MissReport | null;
  // R7.PAGE29-REACH (Rule #16 F12) — Stage 2.8 terminal-speed success gate.
  // null unless a min_terminal_velocity_mps threshold was requested (Rule #36).
  success?: SuccessReport | null;
  // J-R7.34.5 — Sandbox Mode advisories. Always present (defaults to
  // []) so the UI can render the banner unconditionally. Pre-J-R7.34
  // clients that ignore this field continue to work — `extra` field
  // tolerance is the TS default for interfaces.
  // @req SR-DSN-SANDBOX-WARN-004
  warnings?: RunWarning[];
  /** Authoritative echo of the strict-physics request bit. Missing legacy
   * fixtures are non-certifiable; only literal `true` may be approved. */
  strict_physics_check?: boolean;
  /** Per-fault arm, activation and runtime-consumer evidence. */
  fault_injection?: FaultInjectionReport;

  /**
   * J-GNC-UI-05 §5.9 — backend-derived Sensors→…→Actuation health chain.
   * Always sent by the server; optional in TS for legacy fixtures. Open-loop
   * runs report every node `unavailable` (Rule #36). Mirrors Python
   * `RunResponse.subsystem_health`.
   */
  subsystem_health?: SubsystemHealthReport | null;

  /**
   * J-DIVERGE (root-cause fix) — output-plausibility / numerical-divergence
   * trust flag. `false` when the C++ guard failed the run on a physically-
   * impossible OUTPUT (NaN/Inf state, dynamic pressure > 10 MPa, or lateral
   * load > 100 g — the high-Mach edge-clamp blowup fingerprint). When `false`
   * the KPI fields (apogee / peak_q_pa / peak_lateral_g) are fabricated
   * numerics and `useSimStore` renders them as "—" with an "unreliable
   * result" badge instead of a real-looking number (Rule #13 / #36).
   *
   * Optional in TS for legacy fixture compatibility; the server always sends
   * it (defaults `true`). Treat `undefined` as `true` (reliable).
   */
  reliable?: boolean;
  /** When `reliable === false`, the divergence cause: 'non_finite' | 'max_q'
   *  | 'lateral_g'. Null/undefined when reliable. */
  unreliable_reason?: string | null;

  /**
   * J-R7.RULE73.1 — Rule #73 (Run-Result Identity Binding) — SG-9 closure.
   *
   * Identity of the request that produced this run. The wizard
   * (`useSimStore.lastRunSnapshot`) caches this on every successful run
   * and compares `run_snapshot.vehicle_draft_version` against the live
   * `useVehicleStore.serverVersion` to detect stale-result divergence
   * (operator edited the vehicle / mission between POST and result
   * display). When they differ the `<RunStalenessBanner>` component
   * surfaces a workflow-level warning prompting a re-run.
   *
   * Always populated by the server post-J-R7.RULE73.1; optional in TS
   * for legacy fixture compatibility (mock RunResponse builders don't
   * have to fabricate a snapshot, the banner just stays hidden).
   *
   * @req SR-DSN-RUN-PROVENANCE-001 Rule #73 Rule #36
   */
  run_snapshot?: RunSnapshot | null;

  /**
   * J-CWE-PHASE7-CALIBRATION-ECHO — Rule #36 output provenance: echo of
   * the calibration_override applied to the runner's CalibratedImu. None
   * when no override was supplied (identity defaults used). Lets the
   * operator verify end-to-end that their lab calibration reached the EKF.
   *
   * @req SR-CAL-ECHO-001 Rule #36
   */
  calibration_echo?:
    | import("./calibration_wire").CalibrationOverrideWire
    | null;
}

export interface FaultInjectionEntry {
  path: string;
  armed: boolean;
  triggered: boolean;
  window_entered: boolean;
  fired: boolean;
  consumed: boolean;
  state_changed: boolean;
  trajectory_changed: boolean | null;
  trajectory_change_basis:
    | "not_evaluated"
    | "identity_proven"
    | "paired_baseline";
  activation_time_s: number;
  effect_status:
    | "not_triggered"
    | "connected"
    | "no_effect"
    | "unknown"
    | "suppressed"
    | "overridden";
  reason: string;
}

export interface FaultInjectionReport {
  armed_count: number;
  triggered_count: number;
  connected_count: number;
  no_effect_count: number;
  unknown_count: number;
  suppressed_count: number;
  overridden_count: number;
  entries: FaultInjectionEntry[];
}

/**
 * J-R7.RULE73.1 — Rule #73 (Run-Result Identity Binding) — SG-9 closure.
 *
 * Mirrors `py_glue/m13_py/server/schemas.py::RunSnapshot`. Wire format
 * uses snake_case (the existing `RunResponse` convention). The
 * `request_hash` is a SHA-256 hex digest computed over the canonical
 * resolved request and its signed/catalog authority (Rule #20).
 */
export interface RunSnapshot {
  /** Hash of the resolved request plus signed/catalog execution authority. */
  request_hash: string;
  /** SHA-256 of the caller-submitted request before signed resolution. */
  submitted_request_hash?: string | null;
  run_purpose?: RunPurpose;
  design_case?: GncDesignCase | null;
  design_case_hash?: string | null;
  flight_workflow_eligible?: boolean;
  /** Echoed `useVehicleStore.serverVersion` if the wizard provided one. */
  vehicle_draft_version: number | null;
  /** Echoed `useSimulationScenarioStore.serverVersion` if the wizard provided one. */
  mission_draft_version: number | null;
  /** ISO-8601 wall-clock timestamp when the API boundary captured this. */
  captured_at: string;
  /** Collision surface consumed by this run. */
  ground_surface_kind: GroundSurfaceKind;
  /** Automatic echo of every effective top-level operator-tagged request field. */
  operator_choices: Record<string, unknown>;
  /** Runtime-derived identity after mission and partial-stack defaults resolve. */
  gnc_execution: {
    closed_loop: boolean;
    mode: "open_loop" | "separated" | "fused_reserve";
    derived_from_mission_type: boolean;
    navigation_backend: string | null;
    navigation_chain_stages: NavigationChainStageRequest[] | null;
    guidance_source: "none" | "single" | "program" | "fused_reserve";
    guidance_laws: string[];
    control_backend: string | null;
    allocation_backend: string | null;
    actuator_realization?: {
      status:
        | "not_applicable"
        | "passive"
        | "fully_realized"
        | "partially_realized"
        | "unrealized";
      configured_channels: string[];
      plant_backed_channels: string[];
      unbacked_channels: string[];
      reason: string | null;
    };
  };
  /**
   * J-FIX-WIZARD-BACKEND-IDENTITY (2026-06-04) — Rule #75 echo. The
   * signed vehicle record id the run was computed against, or `null`
   * if the run used the legacy preset+overrides path (no
   * signed-vehicle backing). The Stage-4 HUD source badge reads this
   * beside the KPIs so the operator cannot silently confuse two rockets.
   */
  vehicle_id: string | null;
  /** Server-owned execution lane; never inferred from vehicle_id by clients. */
  vehicle_execution_mode?: "signed" | "sandbox" | null;
  /** Verified signed-manifest hash, null for sandbox runs. */
  signed_vehicle_hash?: string | null;
  /** Verified sign-time catalog root, null for sandbox runs. */
  catalog_snapshot_sha256?: string | null;
  /** Version of the deterministic request resolver. */
  resolver_version?: number | null;
  /**
   * J-G12.LAUNCHER-PROVENANCE (2026-06-05) — Rule #80 expansion to the
   * launcher choice. Echoed `RunRequest.launch_mode` so the wizard
   * banner can render WHICH launcher the result was computed for + flag
   * any post-Run launcher edit (the catastrophic G12 scenario: operator
   * picks `silo` → Runs → switches to `free_body` in another tab + Re-
   * runs → signs a Mission Report citing the `silo` they remember
   * picking while certification reads `free_body` KPIs).
   *
   * Carries `launcher_type` (10-archetype enum) + `launcher_config`
   * (per-archetype dimensional bag, typed via Rule #79 inner classes)
   * + the mode-driven fields (carrier altitude, vessel state) so the
   * banner can detect drift on ANY of them.
   *
   * `null` means no launcher choice was supplied. The echo reuses the
   * typed request contract so misspelled or unknown fields cannot enter
   * the result identity surface (Rule #79).
   */
  launch_mode_at_run: LaunchModeRequest | null;
  /**
   * J-PIPELINE.E2E.13.3 — scheduler-rate provenance. Echoed
   * `RunRequest.scheduler_rates` so Review/Cinema can display WHICH
   * nav/guidance/control/telemetry/health cadence produced the KPIs.
   * `null` means a legacy/default-cadence caller did not provide the
   * five-rate block on the run wire.
   */
  scheduler_rates: SchedulerRatesRequest | null;
  /** Exact steady wind vector captured at POST time, or null if absent. */
  wind_ned?: [number, number, number] | null;
  /**
   * J-CLONESOURCE-SEMANTIC-SPLIT Workstream C Lane C3 (2026-06-22) —
   * provenance enum for `preset`. Mirror of the field on `RunRequest`
   * (same Literal values) so result consumers can identify the channel
   * (operator-clone vs family-default vs rocket-store-* vs hardcoded-
   * fallback). `null` marks pre-plan callers (Rule #36 honest output
   * provenance).
   */
  preset_source:
    | "operator-clone"
    | "family-default"
    | "rocket-store-explicit"
    | "rocket-store-default"
    | "hardcoded-fallback"
    | "signed-vehicle"
    | null;
}

// ── Shared payload builder ───────────────────────────────────────────────────
//
// Rule #31 closure + Rule #15 root-cause fix (2026-05-23) — F12 WS-path gap.
//
// Pre-fix, ``runSim`` (`/api/runs`) and ``streamTelemetry`` (`/ws/telemetry`)
// each built their own POST/start payload by hand. ``runSim`` forwarded the
// full ``RunRequest`` (every wizard field — aero override, stabilization,
// high-mach, ca_multiplier, spin params, stages override, GNC params…), but
// ``streamTelemetry`` forwarded only the 9 legacy fields (preset, dt, duration,
// history_min_dt, stop_on_ground_impact, wind_ned, launch_pitch_deg,
// launch_heading_deg, launch_mode). Anything the operator authored on Page 1.7
// (Aerodynamics), Page 1.8 (Thermal), Stage 3 (GNC), Stage 2 (Mission) was
// silently dropped on the WS path — the C++ Simulator ran with server defaults
// and the operator's run-time choices were UI theatre on the live stream.
//
// This single builder is now the SSOT for the wire shape. Both REST + WS
// callers MUST go through it.
//
// HONEST CONTRACT (Rule #38 + Rule #55, post J-R7.RULE55.1, 2026-06-04):
// the implementation is an EXPLICIT enumeration, not a spread. Adding a
// new ``RunRequest`` field requires TWO steps in the same commit:
//   (a) declare the field in the ``RunRequest`` interface above, AND
//   (b) add `<field>: req.<field> ?? <default>,` to the return object below.
// A drop between (a) and (b) is a Rule #55 silent wire-drop — the
// founding instance was `autothrottle` (declared 2026-06-02, populated by
// useSimStore, but never copied here → throttle never modulated even
// though the wizard toggle and Page 4.5 readout looked alive). The CI
// gate `tools/check_wire_helper_completeness.py` + the contract test
// `does not invent keys ... AND forwards every declared key` below now
// catch that drift machine-checked.
//
// The function is intentionally a pure value-mapper (no I/O, no side
// effects) so it is trivially testable + Rule #23 reusable across:
//   - runSim()              REST POST body
//   - streamTelemetry()     WS start frame
//   - batch run client      (future)
//   - playground / SDK      (future)
//
// @req SR-CTL-WIRE-001 SR-AER-OVR-001 SR-AER-HMA-003 SR-AER-SPIN-005
// @req SR-AER-WIND-001 SR-CONS-GLOAD-001 SR-PROP-WIRE-001 SR-SEE-WIRE-001
// @req SR-RCS-WIRE-001 SR-DSN-MULTISTAGE-WIRE-002 SR-DSN-GEOMETRY-WIRE-001
// @req SR-DSN-MASS-WIRE-001 SR-DSN-PAYLOAD-WIRE-001 SR-RULE55-001
// @req Rule #15 root-cause Rule #23 reusability Rule #31 wizard-sim parity
// @req Rule #38 inspection verdict Rule #55 wire-helper field completeness

const TOP_LEVEL_FAULT_FIELDS = [
  "actuator_faults",
  "engine_faults",
  "pogo_fault",
  "fcs_fault",
  "comms_fault",
  "power_fault",
  "environment_fault",
  "recontact_fault",
  "plume_impingement_fault",
  "tumble_fault",
  "separation_fault",
] as const;

function hasArmedValue(value: unknown): boolean {
  if (value == null) return false;
  if (Array.isArray(value)) return value.some(hasArmedValue);
  if (typeof value !== "object") return true;
  return Object.values(value as Record<string, unknown>).some(hasArmedValue);
}

/** Shared fault-run provenance detection for REST, WS, and Monte Carlo. */
export function hasArmedFault(req: RunRequest): boolean {
  return (
    TOP_LEVEL_FAULT_FIELDS.some((field) => hasArmedValue(req[field])) ||
    hasArmedValue(req.sensors?.faults)
  );
}

/**
 * A signed vehicle id is the sole authority for vehicle physics.
 *
 * Browser stores can briefly retain a hydrated or stale draft while the
 * signed record is being reloaded. Forwarding any of those draft values next
 * to `vehicle_id` creates two competing authorities and the server correctly
 * rejects the request as a run-time modification. Canonicalise every field
 * owned by the signed draft to the server's neutral defaults at the shared
 * REST/WS/Monte-Carlo serialization boundary. The server then materialises
 * mass, stages, propulsion, geometry, aero, spin, and TPS exclusively from
 * the verified signed artifact.
 */
export function applySignedVehicleRunAuthority(input: RunRequest): RunRequest {
  if (input.vehicle_id == null) return input;

  return {
    ...input,
    preset: "single_stage_tactical",
    geometry_override: null,
    wing_override: null,
    mass_override: null,
    stages_override: null,
    stage_mass_semantics: "component_stack",
    propulsion_override: null,
    aero_override: null,
    aero_table_overrides: null,
    aero_damping_units: null,
    reference_diameter_m: null,
    reference_area_m2: null,
    ca_angle_policy: null,
    ca_multiplier: 1.0,
    sideslip_angle_policy: undefined,
    enable_high_mach_corrections: resolveHighMachCorrections(undefined),
    high_mach_cone_half_angle_deg: 12.0,
    stabilization_mode: "fin",
    initial_spin_rate_rad_s: 0.0,
    spin_body_diameter_m: 0.127,
    spin_magnus_coefficient: 0.3,
    spin_rolling_damping_coefficient: -0.001,
    enable_ablation: false,
    ablation_material: "carbon-carbon",
    tps_thickness_mm: 5.0,
    nose_radius_m: 0.05,
    vehicle_family: null,
    vehicle_mission_class: null,
  };
}

export function buildRunRequestPayload(
  input: RunRequest = {},
): Record<string, unknown> {
  // REST, WS and Monte Carlo share this serializer. Project the selected mode
  // here so no caller can leak the inactive separated stack into a fused run.
  const req = applySignedVehicleRunAuthority(applyGncModeAuthority(input));
  const faultArmed = hasArmedFault(req);
  const effectiveLaunchPitchDeg = req.launch_pitch_deg ?? 90;
  const effectiveRunPurpose = faultArmed
    ? "gnc_robustness"
    : (req.run_purpose ?? "mission_simulation");
  const effectiveDesignCase = faultArmed
    ? (req.design_case ?? {
        case_id: "fault-injection",
        label: "Fault injection campaign",
        launch_pitch_deg: effectiveLaunchPitchDeg,
      })
    : (req.design_case ?? null);
  const effectiveIntegrationFrame =
    req.integration_frame ?? DEFAULT_INTEGRATION_FRAME;

  return {
    // J-R7.RULE73.1 — Rule #73 (Run-Result Identity Binding). Forward
    // the wizard's current draft versions so the server's RunResponse
    // can echo them back in `run_snapshot`. `??` (not `??null`) means
    // an explicit `null` from the caller (e.g. external API client
    // signalling "no version available") survives, while a missing
    // field defaults to `null` for the deterministic wire shape.
    vehicle_draft_version: req.vehicle_draft_version ?? null,
    mission_draft_version: req.mission_draft_version ?? null,
    run_purpose: effectiveRunPurpose,
    design_case: effectiveDesignCase,

    // J-FIX-WIZARD-BACKEND-IDENTITY (2026-06-04) — Rule #75 closure.
    // Forward the signed vehicle id when the caller provided one;
    // null means "no signed-vehicle backing — server runs via the
    // legacy preset+overrides path". The server rejects 404/422 if
    // the id is unknown or unsigned (Rule #13 fail-loud).
    vehicle_id: req.vehicle_id ?? null,

    preset: req.preset ?? "single_stage_tactical",
    // J-CLONESOURCE-SEMANTIC-SPLIT Workstream C Lane C3 (2026-06-22) —
    // provenance enum forwarded explicitly per the Rule #55 contract.
    // `null` for pre-plan callers (Rule #14 backward compat); the
    // server echoes whatever we send on `RunSnapshot.preset_source`
    // (Rule #36 honest output provenance — never manufactured).
    preset_source: req.preset_source ?? null,
    dt: req.dt ?? DEFAULT_SIM_DT_S,
    // An explicit positive duration is operator authority and reaches the
    // server unchanged. 30 s is only the omitted-field default. Invalid
    // explicit values are forwarded so the server rejects them with 422;
    // they are never silently rewritten into a plausible run.
    duration: req.duration ?? 30,
    scheduler_rates: req.scheduler_rates ?? null,
    // J-UI-REACH-PH1.1 — Rule #16 F12 closure. The Page 4.1 dropdown
    // (rk4 / rk45 / fixed-euler / dop853) reaches
    // the backend. DOP853 alone remains fail-loud with HTTP 422.
    // System/operator policy: an omitted choice uses the same
    // DEFAULT_SIM_INTEGRATOR as Pydantic and is never derived from a
    // rocket catalog.
    integrator: req.integrator ?? DEFAULT_SIM_INTEGRATOR,
    history_min_dt: req.history_min_dt ?? 0.05,
    stop_on_ground_impact: req.stop_on_ground_impact ?? true,
    wind_ned: req.wind_ned ?? null,
    launch_pitch_deg: effectiveLaunchPitchDeg,
    // J-R7.SLICE-QABTHAH1.2 — aim the launcher at the target. When the operator
    // set no explicit heading (no Stage-2.6 solution + no Page-2.3 azimuth) BUT
    // an engagement target is present, send null so the backend (SoT, Rule #3)
    // resolves the heading to the target azimuth — a cross-range engagement is
    // then flown TOWARD the target instead of the arbitrary 90° default and
    // missed by the cross-range offset. No target ⇒ 90° (down-range, legacy).
    launch_heading_deg:
      req.launch_heading_deg ??
      (req.target_pose != null || req.target_geodetic != null ? null : 90),
    initial_speed_m_s: req.initial_speed_m_s ?? 0,
    // J-R7.59 — launch-site MSL altitude → atmosphere offset. 0 ⇒ sea level.
    launch_altitude_m: req.launch_altitude_m ?? 0,
    launch_altitude_hae_m: req.launch_altitude_hae_m ?? null,
    // J-R7.59.6 — launch-site latitude → server body-force gravity (WGS84
    // Somigliana at the pad). null ⇒ server keeps the legacy Constant gravity
    // (bit-exact). Forwarded for BOTH transports (REST runSim + WS
    // streamTelemetry both serialise through here).
    launch_latitude_deg: req.launch_latitude_deg ?? null,
    // GEODETIC_TARGET_ECEF §6 (item 10) — launch-site longitude → per-sample
    // geodetic history anchor (display-only; never reaches the EOM). null ⇒ the
    // server omits geodetic_lla (no fabricated origin).
    launch_longitude_deg: req.launch_longitude_deg ?? null,
    // F-ENV-1 / J-R-ENV-3 — Earth-rotation apparent accelerations. Coriolis is
    // live when a launch latitude is supplied; centrifugal remains guarded by
    // the backend until J2/J2J3J4 gravity is selectable.
    enable_coriolis_force: req.enable_coriolis_force ?? false,
    enable_centrifugal_force: req.enable_centrifugal_force ?? false,
    // System/operator Earth-model policy. Omission resolves to ECEF on both
    // sides of the wire; rocket catalogs never author this value.
    integration_frame: effectiveIntegrationFrame,
    // ECEF gravity is a visible operator/system policy, independent of rocket
    // identity. Flat-NED carries no dead round-Earth setting.
    round_earth_gravity_model:
      effectiveIntegrationFrame === "ecef"
        ? (req.round_earth_gravity_model ?? DEFAULT_ROUND_EARTH_GRAVITY_MODEL)
        : null,
    // R7.PAGE27 — Stage 2.6 surface conditions → run atmosphere (hot/cold day
    // ΔT + surface-pressure ratio). null ⇒ ISA identity (bit-exact). Closes the
    // F12 gap where Page 2.6 temp/pressure only fed the Page 2.9 solver hash.
    surface_temperature_c: req.surface_temperature_c ?? null,
    surface_pressure_hpa: req.surface_pressure_hpa ?? null,
    // R7.PAGE27 follow-up — Stage 2.6 relative humidity → run atmosphere
    // density (humid air lighter). null ⇒ dry ISA (bit-exact).
    humidity_pct: req.humidity_pct ?? null,
    // J-ENV-MSIS — Stage 2.6 empirical-atmosphere profile selector. null ⇒
    // legacy 7-point ISA (bit-exact, Rule #20). Rule #55: this field MUST be
    // forwarded here or the Stage 2.6 picker is UI theatre (the server never
    // sees the choice). A profile id makes the server read the sealed
    // climatology CSV and echo atmosphere_provenance on the response.
    atmosphere_profile_id: req.atmosphere_profile_id ?? null,
    // J-ENV-MSIS (Tier-2 MC) — uniform density bias (ρ·(1+frac)). 0 ⇒ bit-exact.
    atmosphere_density_offset_frac: req.atmosphere_density_offset_frac ?? 0,
    // R3.8.4 + R3.8.5 — Launch-mode discriminator. null ⇒ server uses the
    // legacy flat fields above for bit-exact pre-R3.8.4 trajectories.
    launch_mode: req.launch_mode ?? null,
    // Track B (J-TB.5): forward GNC backend selection only when set;
    // a null leaves the server in legacy open-loop mode for callers
    // that don't care about closed-loop GNC yet.
    navigation_backend: req.navigation_backend ?? null,
    guidance_backend: req.guidance_backend ?? null,
    guidance_per_phase: req.guidance_per_phase ?? null,
    guidance_program: req.guidance_program ?? null,
    control_backend: req.control_backend ?? null,
    // J-FRG (Fused Reserve GNC) — GNC execution mode. Explicitly re-mapped here
    // (Rule #55 wire-helper completeness) so the operator's mode choice reaches
    // the server; omitting it would silently drop the field (F55 pattern).
    // Default 'separated' ⇒ legacy chain, byte-identical (Rule #20).
    gnc_mode: req.gnc_mode ?? "separated",
    // J-FRG inline params — vehicle tuning plus the mission-generated
    // tetac/psic/zm package. Reference tables never fall back to the catalog.
    frg_params: req.frg_params ?? null,
    guidance_reference_package: req.guidance_reference_package ?? null,
    target_profile: req.target_profile ?? null,
    allocation_backend: req.allocation_backend ?? null,
    // J-R7.48 — Stage 2.1 mission regime. null ⇒ server keeps the legacy
    // open-loop default; a guided regime + target_pose derives a homing chain.
    mission_type: req.mission_type ?? null,
    // J-R7.1.2 — Per-backend tuning params. Mirror of RunRequest's
    // four optional Pydantic payloads. ``null`` ⇒ C++ canonical
    // defaults (bit-exact with pre-R7.1.2 callers).
    // @req SR-GUI-WIRE-001 SR-CTL-WIRE-PARAMS-001
    // @req SR-NAV-WIRE-PARAMS-001 SR-ALLOC-WIRE-PARAMS-001
    guidance_params: req.guidance_params ?? null,
    control_params: req.control_params ?? null,
    // J-R-CTRL-1-WIRE-pid-cascade — Static⟷Schedule mode (null ⇒ legacy).
    gain_schedule_enabled: req.gain_schedule_enabled ?? null,
    // Rule #67 — preserve an explicit gain-artifact identity pin through the
    // shared serializer. The server validates the pair all-or-nothing.
    gain_schedule_artifact_id: req.gain_schedule_artifact_id ?? null,
    gain_schedule_jpid_sha256: req.gain_schedule_jpid_sha256 ?? null,
    navigation_params: req.navigation_params ?? null,
    allocation_params: req.allocation_params ?? null,
    sensors: req.sensors ?? null,
    // J-FAULT.2.1 — forward actuator faults (Rule #55 wire-helper completeness).
    actuator_faults: req.actuator_faults ?? null,
    // J-FAULT.3.0 + J-FAULT.3.1 — forward engine faults (Rule #55).
    engine_faults: req.engine_faults ?? null,
    // J-FAULT.3.4 — forward Pogo oscillation fault (Phase 3 C.6,
    // Rule #55 wire-helper completeness). PERMANENT physics, sibling
    // pattern to recontact_fault + plume_impingement_fault + tumble_fault.
    // null ⇒ Simulator never instantiates PogoModel (Rule #20 byte-exact).
    pogo_fault: req.pogo_fault ?? null,
    // J-FAULT.9 — forward FCS computer faults (Phase 9 H.1-H.4,
    // Rule #55 wire-helper completeness). Sibling pattern to
    // actuator_faults + engine_faults + separation_fault. null ⇒
    // Simulator never attaches the FcsFaultManager (Rule #20
    // byte-exact baseline). Memory ECC error removed 2026-06-19.
    fcs_fault: req.fcs_fault ?? null,
    // J-FAULT.7 — forward Communications faults (Phase 7 F.1-F.5,
    // Rule #55). null ⇒ Simulator never attaches the
    // CommsFaultManager (Rule #20 byte-exact). Callsite wiring
    // deferred (MOCK_DEBT::comms-* — 5 entries).
    comms_fault: req.comms_fault ?? null,
    // J-FAULT.8 — forward Power faults (Phase 8 G.1-G.3, Rule #55).
    // null ⇒ Simulator never attaches the PowerFaultManager (Rule
    // #20 byte-exact). FCS brownout hook deferred
    // (MOCK_DEBT::power-fault-fcs-brownout-wire-pending).
    power_fault: req.power_fault ?? null,
    // J-FAULT.10 — forward Environment faults (Phase 10 I.1-I.4,
    // Rule #55). null ⇒ Simulator never attaches the
    // EnvironmentFaultManager (Rule #20 byte-exact). Aero + atmo +
    // sensor noise wire deferred (MOCK_DEBT::env-fault-* — 6 entries).
    environment_fault: req.environment_fault ?? null,
    // J-FAULT.4.1 — forward recontact tracking fault (Phase 4 D.1,
    // Rule #55 wire-helper completeness). PERMANENT post-separation
    // physics, sibling pattern to actuator_faults + engine_faults.
    // null ⇒ Simulator never instantiates SeparatedBodyDynamics
    // (Rule #20 byte-exact baseline).
    recontact_fault: req.recontact_fault ?? null,
    // J-FAULT.4.2 — forward plume impingement fault (Phase 4 D.2,
    // Rule #55 wire-helper completeness). PERMANENT post-separation
    // physics, sibling pattern to recontact_fault + pogo_fault.
    // null ⇒ Simulator never instantiates PlumeImpingementModel
    // (Rule #20 byte-exact baseline). D.1 dependency: when D.1
    // (recontact_fault) is also armed, the Simulator wires the
    // separated-body position from the recontact tracker; otherwise
    // the plume model short-circuits (Rule #12 NaN-safe) — the
    // model captures intent but produces no flux.
    plume_impingement_fault: req.plume_impingement_fault ?? null,
    // J-FAULT.4.3 — forward tumble dynamics fault (Phase 4 D.3).
    tumble_fault: req.tumble_fault ?? null,
    // J-FAULT.5 — forward separation fault holder (Phase 5 D.4-D.7,
    // Rule #55 wire-helper completeness). 4 transient injectors
    // bundled (asymmetric / boltFailure / fairingFailure /
    // dropTankFailure). Pre-J-FAULT.5 this field was undefined so
    // the helper omitted it from the wire (server's Pydantic
    // default is None → bit-exact baseline). With Phase 5 landing,
    // forward verbatim when present; null ⇒ Simulator never attaches
    // SeparationFaultManager (Rule #20 byte-exact preserved).
    separation_fault: req.separation_fault ?? null,
    // R3.8.7 / Rule #117 — preserve an explicit catalog/operator value.
    // Omission resolves through the generated mirror of the server policy;
    // this serializer must never invent a page-local fallback.
    enable_high_mach_corrections: resolveHighMachCorrections(
      req.enable_high_mach_corrections,
    ),
    high_mach_cone_half_angle_deg: req.high_mach_cone_half_angle_deg ?? 12.0,
    // R3.8.8 — TPS ablation toggle.
    enable_ablation: req.enable_ablation ?? false,
    ablation_material: req.ablation_material ?? "carbon-carbon",
    tps_thickness_mm: req.tps_thickness_mm ?? 5.0,
    nose_radius_m: req.nose_radius_m ?? 0.05,
    // R3.8.9 — Stabilization mode. Defaults match the server's Pydantic
    // defaults so an omitted field is bit-exact to a legacy fin run.
    stabilization_mode: req.stabilization_mode ?? "fin",
    initial_spin_rate_rad_s: req.initial_spin_rate_rad_s ?? 0.0,
    spin_body_diameter_m: req.spin_body_diameter_m ?? 0.127,
    spin_magnus_coefficient: req.spin_magnus_coefficient ?? 0.3,
    spin_rolling_damping_coefficient:
      req.spin_rolling_damping_coefficient ?? -0.001,
    // Rule #18 — vehicle family for server-side physics validation.
    // null ⇒ server skips the (family, stabilization_mode) compatibility
    // check (legacy + direct catalog runs).
    vehicle_family: req.vehicle_family ?? null,
    // J-R7.31.23 — Rule #16 secondary closure: wizard-authored mission
    // class for server-side stages_override mismatch detection. null ⇒
    // skip the check (legacy + direct-catalog runs, bit-exact pre-fix).
    // @req SR-DSN-SANDBOX-WARN-004 Rule #16 + Rule #34
    vehicle_mission_class: req.vehicle_mission_class ?? null,
    // R3.x — Variable wind profile + g-load envelope. Both default
    // to legacy bit-exact paths so unaware callers continue to get
    // pre-R3.x trajectories.
    wind_profile:
      req.wind_profile && req.wind_profile.length > 0 ? req.wind_profile : null,
    g_load_max: req.g_load_max ?? 0.0,
    // Stage 2.7 structural-envelope (max-Q) + geofence evaluation.
    // Each 0 disables the corresponding report ⇒ legacy bit-exact.
    // @req SR-CONS-ENVELOPE-001
    max_q_pa: req.max_q_pa ?? 0.0,
    geofence_max_range_m: req.geofence_max_range_m ?? 0.0,
    geofence_max_altitude_m: req.geofence_max_altitude_m ?? 0.0,
    geofence_lateral_bound_m: req.geofence_lateral_bound_m ?? 0.0,
    // J-AER-OVR — wizard CSV upload + advanced CA multiplier. Both
    // default to the legacy bit-exact path (null / 1.0). When the
    // wizard sets `aero_override` to a parsed grid, the server uses
    // that grid verbatim (Tier 1); otherwise it falls back to the
    // catalog CSV (Tier 2) and finally the synthetic path (Tier 3).
    aero_override: req.aero_override ?? null,
    aero_table_overrides:
      req.aero_table_overrides && req.aero_table_overrides.length > 0
        ? req.aero_table_overrides
        : null,
    aero_damping_units:
      req.aero_table_overrides?.some(
        (table) => table.kind === "damping_coeffs",
      ) === true
        ? (req.aero_damping_units ?? null)
        : null,
    reference_diameter_m: req.reference_diameter_m ?? null,
    reference_area_m2: req.reference_area_m2 ?? null,
    ca_angle_policy: req.ca_angle_policy ?? null,
    ca_multiplier: req.ca_multiplier ?? 1.0,
    sideslip_angle_policy: req.sideslip_angle_policy ?? null,
    // J-MC.15-PHASE16-K — CN + CM multipliers. Default 1.0 ⇒ bit-exact.
    cn_multiplier: req.cn_multiplier ?? 1.0,
    cm_multiplier: req.cm_multiplier ?? 1.0,
    // J-MC.AERO.TIER2 — Tier-2 aero multipliers. Default identity values.
    cy_multiplier: req.cy_multiplier ?? 1.0,
    clp_multiplier: req.clp_multiplier ?? 1.0,
    cnr_multiplier: req.cnr_multiplier ?? 1.0,
    cn_delta_multiplier: req.cn_delta_multiplier ?? 1.0,
    cm_delta_multiplier: req.cm_delta_multiplier ?? 1.0,
    cp_shift_m: req.cp_shift_m ?? 0.0,
    magnus_multiplier: req.magnus_multiplier ?? 1.0,
    base_drag_multiplier: req.base_drag_multiplier ?? 1.0,
    compressibility_multiplier: req.compressibility_multiplier ?? 1.0,
    fin_effectiveness_multiplier: req.fin_effectiveness_multiplier ?? 1.0,
    // J-R3.7.4 — null ⇒ legacy bit-exact solid CSV path. When set, the
    // server pre-bakes the real LiquidEngine / HybridEngine .step()
    // loop and feeds the resulting curve to PropulsionModel.
    propulsion_override: req.propulsion_override ?? null,
    // J-ATH (declared) + J-R7.RULE55.1 (wired, 2026-06-04) — speed-hold
    // autothrottle. Mirror of `schemas.py::AutothrottleParams`. null ⇒
    // engine at the default throttle (bit-exact legacy). The C++
    // ClosedLoopRunner builds an AutothrottleConfig only when this is
    // non-null AND `autothrottle.enabled === true` AND the active
    // propulsion is air-breathing (Rule #18 gate, app.py:1842 + warn
    // collector `collect_autothrottle_applicability_warnings`).
    //
    // PRE-FIX (founding Rule #55 violation): the TS interface declared
    // the field (sim.ts:643), useSimStore populated it (line 2313), the
    // Pydantic accepted it (schemas.py:4002), the C++ runner consumed
    // it (app.py:1842-1865) — but this helper's explicit enumeration
    // forgot to copy it, so the POST body arrived without the key,
    // Pydantic defaulted to None, and the autothrottle never engaged.
    // The Stage 3.3 toggle + Page 4.5 cruise-hold readout looked alive
    // but the throttle never modulated. Founding case for F55.
    //
    // @req SR-RULE55-001 Rule #14 + Rule #16 + Rule #55
    autothrottle: req.autothrottle ?? null,
    // J-R7.7.5.22 — null ⇒ catalog `preset.stages` used verbatim
    // (bit-exact). When set, the server rebuilds preset.stages from
    // wizard-authored masses / thrust / separation.
    stages_override: req.stages_override ?? null,
    gnc_discrete_commands: req.gnc_discrete_commands ?? null,
    stage_mass_semantics: req.stage_mass_semantics ?? "component_stack",
    // Rule #16 — Wizard geometry, mass, and payload overrides.
    geometry_override: req.geometry_override ?? null,
    // WING_LIFTING_SURFACE_MODELING_PLAN.md — Page 1.2 wing → run.
    wing_override: req.wing_override ?? null,
    mass_override: req.mass_override ?? null,
    // J-R3.6.6 — null ⇒ no seeker analysis (legacy bit-exact). When set,
    // the server walks sim.history through the C++ SeekerModel and
    // returns a SeekerReport.
    seeker_override: req.seeker_override ?? null,
    target_pose: req.target_pose ?? null,
    target_geodetic: req.target_geodetic ?? null,
    // J-R7.46 (Zarchan Ch.4) — null ⇒ ideal geometric LOS rate (bit-exact
    // deterministic default). When set, the runner drives PN with a noisy
    // seeker LOS-rate measurement (SeekerLosModel).
    seeker_los_noise: req.seeker_los_noise ?? null,
    // MAJOR-4 — intercept-accuracy acceptance threshold. null ⇒ no gate.
    success_radius_m: req.success_radius_m ?? null,
    // J-R7.MISSION-TARGET-SIM-REACH — physical-footprint + time-on-target
    // acceptance thresholds. null ⇒ no gate (bit-exact legacy).
    target_radius_m: req.target_radius_m ?? null,
    success_tof_s: req.success_tof_s ?? null,
    // R7.PAGE29-REACH (Rule #16 F12) — Stage 2.8 terminal-speed gate. null ⇒
    // no gate (bit-exact legacy).
    min_terminal_velocity_mps: req.min_terminal_velocity_mps ?? null,
    // J-R3.6.7 — null ⇒ no live RCS (legacy bit-exact). When set, the
    // server attaches a real ColdGasRcsModel to the simulator and
    // returns an RcsReport echoing firings + propellant depletion.
    rcs_override: req.rcs_override ?? null,
    // J-ACT-MODEL — Simulation fin-servo model (Stage 3.5 GNC). null ⇒
    // generic default actuator dynamics (bit-exact legacy).
    actuator_override: req.actuator_override ?? null,
    // J-CWE Phase 5 — IMU calibration coefficients. Default null ⇒
    // CalibratedImu::identity_*() (Rule #20 bit-exact legacy). The
    // dispatcher's auto-wire populates this BEFORE buildRunRequestPayload
    // is called when the caller hasn't set it explicitly. @req §21
    calibration_override: req.calibration_override ?? null,
    // J-R7.34.5 — Sandbox Mode opt-in strict-physics gate. Default
    // false → Rule #18 + #32 violations ship in `response.warnings[]`
    // and the run proceeds. true → severity='error' violations
    // escalate to HTTP 422 (cert pipeline). @req SR-DSN-SANDBOX-STRICT-009
    strict_physics_check: req.strict_physics_check ?? false,
  };
}

// ── REST ────────────────────────────────────────────────────────────────────

export async function runSim(
  req: RunRequest = {},
  opts?: CancellableRunTransportOptions,
): Promise<RunResponse> {
  // Full 6-DOF runs use the long-run safety budget rather than the ordinary
  // 10 s API budget or the 120 s short-run budget.  A scheduler-compatible
  // dt=0.001 s Rajeh run is measured above 120 s, so the shorter budget cuts a
  // healthy native run and leaves the operator facing a false transport
  // failure. Live-Lab supersession remains immediate through the cooperative
  // AbortSignal/native-cancel path below; this timeout is only a last-resort
  // guard for a genuinely stuck run.
  //
  // J-GNC-LIVE-LAB.RUN-BUDGET (2026-06-29, M6) — accept an optional
  // AbortSignal so a fast operator's newer run can CANCEL the older
  // in-flight HTTP request instead of leaving multiple heavy 6-DOF runs
  // stacked on the server (the store's Rule #73 token only dropped the
  // RESULT — the backend kept computing). Omitting `opts` is bit-exact
  // with the pre-fix call (Rule #20 backward compat).
  return postCancellableRun<RunResponse>(
    "/runs",
    buildRunRequestPayload(req),
    opts,
    LONG_RUN_TIMEOUT_MS,
  );
}

// ── Monte-Carlo dispersion (J-R7.MC-RUN) ─────────────────────────────────────
//
// Wire mirror of schemas.MCDispersions / MonteCarloRequest / MonteCarloResponse
// (Rule #14 parity — those are plain BaseModels using snake_case directly, so
// these interfaces use snake_case field-for-field, no camelCase alias). The
// embedded run is built via the SAME buildRunRequestPayload SSOT as runSim
// (Rule #23), so a montecarlo trial is byte-identical to a /api/runs body.

/** Per-trial physical dispersions; omitted sigmas default to 0 (no scatter).
 *
 * The 38 fields below are a wire-exact mirror of
 * `schemas.py::MCDispersions` (Rule #14). Some physical dispersions need a
 * backing override surface; the server reports those as "skipped" when the
 * current run has no such surface (Rule #36).
 */
export interface MCDispersionsRequest {
  // ── Founding 6 sigmas (J-R7.MC-RUN) ─────────────────────────────
  wind_sigma_mps?: number;
  launch_pitch_sigma_deg?: number;
  launch_heading_sigma_deg?: number;
  mass_sigma_pct?: number;
  cg_sigma_m?: number;
  aero_drag_pct?: number;
  // ── J-MC.15-PHASE15: L (mass+inertia) ───────────────────────────
  inertia_sigma_pct?: number;
  propellant_mass_sigma_pct?: number;
  // ── J-MC.15-PHASE15: M (initial conditions) ─────────────────────
  launch_altitude_sigma_m?: number;
  initial_velocity_sigma_mps?: number;
  // ── J-MC.15-PHASE15: N (thrust vector — Tier 1) ─────────────────
  thrust_magnitude_sigma_pct?: number;
  // ── J-MC.15-PHASE17-N: propulsion performance ────────────────────
  isp_sigma_pct?: number;
  burn_duration_sigma_pct?: number;
  // ── J-MC.15-PHASE15: O (atmosphere) ─────────────────────────────
  surface_temperature_sigma_c?: number;
  surface_pressure_sigma_hpa?: number;
  // ── J-MC.15-PHASE17-LN: CG asymmetry + thrust misalignment ──────
  // The #1 + #2 sources of control-loss in tactical missiles
  // (AIAA-S-120A §5.2.3-4). CG sigmas perturb MassOverride.cg_{y,z}_m;
  // thrust misalignment sigmas perturb PropulsionOverride.thrust_
  // misalignment_{pitch,yaw}_deg (additive on the operator nominal).
  cg_offset_lateral_sigma_m?: number;
  cg_offset_vertical_sigma_m?: number;
  thrust_misalignment_pitch_sigma_deg?: number;
  thrust_misalignment_yaw_sigma_deg?: number;
  // ── J-MC.15-PHASE16-K: aero CN + CM multiplier dispersions ──────
  // Tier 1 wires through existing C++ AeroConfig.{CN,CM}_multiplier
  // via RunRequest.{cn,cm}_multiplier. ±15% σ typical for wind-tunnel
  // vs CFD vs flight-test CN_alpha + CM_q uncertainty (AIAA-S-120A).
  cn_alpha_sigma_pct?: number;
  cm_q_sigma_pct?: number;
  // ── J-MC.AERO.TIER2: derivative / correction dispersions ─────────
  cy_beta_sigma_pct?: number;
  cl_p_sigma_pct?: number;
  cn_r_sigma_pct?: number;
  cn_delta_sigma_pct?: number;
  cm_delta_sigma_pct?: number;
  cp_shift_sigma_m?: number;
  magnus_sigma_pct?: number;
  base_drag_sigma_pct?: number;
  compressibility_sigma_pct?: number;
  fin_effectiveness_sigma_pct?: number;
  // ── J-MC.15-PHASE18: atmospheric Tier-1 dispersions ─────────────
  // 7 new sigmas wiring through existing RunRequest / WindProfileNode
  // surfaces (no new C++ AtmosphereModel knobs). Tier-2 (global ISA
  // density offset + per-altitude-band atmosphere dispersions + WMM
  // declination σ) is deferred to MOCK_DEBT::mc-dispersion-atmosphere-
  // phase18-wider-sweep because those need new C++ AtmosphereModel
  // fields.
  wind_direction_sigma_deg?: number;
  wind_vertical_sigma_mps?: number;
  headwind_bias_sigma_mps?: number;
  wind_profile_magnitude_sigma_pct?: number;
  wind_profile_direction_sigma_deg?: number;
  wind_shear_sigma_pct?: number;
  launch_latitude_sigma_deg?: number;
}

export interface MonteCarloRequest {
  run: RunRequest;
  n_runs: number;
  base_seed: number;
  dispersions?: MCDispersionsRequest | null;
}

export interface MonteCarloResponse {
  n_runs: number;
  n_valid: number;
  n_unreliable: number;
  base_seed: number;
  /** Identity/provenance of the first resolved trial. */
  run_snapshot?: RunSnapshot | null;
  /** Effective request hash of every executed trial, in trial order. */
  trial_request_hashes?: string[];
  noise_sources_configured: Array<"navigation_sensors" | "seeker_los">;
  miss_mean_m: number | null;
  miss_std_m: number | null;
  /**
   * **LEGACY** — alias for `miss_radial_p50_m`. The pre-J-R7.RULE-MC name
   * advertised "CEP" (RAND R-234 bivariate-Gaussian formula) but
   * implemented `median(radial distances)` — two different definitions
   * that converge only for isotropic impact distributions. Kept as an
   * alias so existing UI consumers don't break; new code should read
   * `miss_radial_p50_m` for the honest name.
   */
  miss_cep_m: number | null;
  /**
   * J-R7.RULE-MC — D3-D closure (Rule #54). 50th percentile of the
   * per-trial radial miss distances (m). HONEST name: this is NOT
   * classical CEP (per-trial impact (x, y) coordinates would be
   * required for the bivariate-Gaussian fit). Equal to `miss_cep_m`
   * (the legacy alias). `null` when `n_valid == 0`.
   */
  miss_radial_p50_m: number | null;
  /**
   * J-R7.RULE-MC — D3-C closure (Rule #36). Lower bound of the 95%
   * percentile-bootstrap CI for `miss_radial_p50_m` (Efron-Tibshirani
   * 1993). With `n_valid=10` the half-width is typically ±35% of the
   * median — surfacing this prevents a small-N point estimate from
   * being signed as a precise number. `null` when `n_valid < 2`.
   */
  miss_radial_p50_ci_low_m: number | null;
  miss_radial_p50_ci_high_m: number | null;
  /**
   * J-R7.RULE54.1 — D2 / XZ-202 closure (Rule #54: KPI name = industry
   * formula). Parametric bivariate-Gaussian CEP per Schultz 1987 / RAND
   * R-234 / MIL-STD-1235:
   *
   *     CEP ≈ 0.589 × (σ_1 + σ_2)     [σ_min/σ_max ≥ 0.3 — Pearson bound]
   *
   * σ_1 and σ_2 are the principal-axis deviations of the impact
   * covariance ellipse, so the estimate and validity guard are invariant
   * to rotation of the N/E display frame. Pure-dispersion (bias-EXCLUDING)
   * estimator computed around the empirical centroid. Pair with
   * `miss_radial_p50_m` (the bias-INCLUSIVE empirical CEP around the aim
   * point) to separate systematic bias from random dispersion:
   *
   *   * large p50 + small bivariate → biased aim, tight dispersion
   *   * large p50 + large bivariate → wide dispersion
   *   * small p50 + small bivariate → on target + tight dispersion
   *
   * `null` when fewer than 2 finite impacts OR Pearson bound violated —
   * Rule #36 honest "unavailable" rather than a fabricated approximation.
   * See `impact_xy_m` for the raw 2-D data backing the estimator.
   */
  miss_cep_bivariate_m: number | null;
  /**
   * J-R7.RULE54.1 — per-trial impact offset (Δnorth, Δeast) from the aim
   * point in the NED launch frame, metres. Same ordering as
   * `per_run_miss_m`. `null` entries ⇒ trial had no target (open-loop) or
   * no history (degenerate seed). Reviewers can recompute any CEP
   * variant from this raw 2-D data.
   */
  impact_xy_m: (number[] | null)[];
  miss_min_m: number | null;
  miss_max_m: number | null;
  per_run_miss_m: (number | null)[];
  per_run_reliable: boolean[];
  intercept_rate: number | null;
  noise_configured: boolean;
  note: string | null;
  sampling_advisory: string | null;
  // J-R7.MC-RUN — physical dispersions actually applied (Rule #36 honesty):
  // subset of {wind, launch_pitch, launch_heading, mass, cg, aero_drag}.
  // J-R7.RULE-MC D3-B — multi-stage `mass`/`cg` requests now contribute to
  // this set when at least one stage carries `mass_properties`.
  dispersions_applied: string[];
  /**
   * J-CATALOG-WIRE.5.VALIDATION-CEP-MC-WIRE — Phase 5 closure.
   * Rule #98 (Catalog Field Reach) + Rule #34 (Approximation Fidelity)
   * + Rule #19 (Industry-Baseline Anchoring). Catalog `validation.
   * reference_cep_m` carries the published spec CEP with a
   * `reference_source` citation (e.g. AGM-114K spec for AIM-9X). When
   * the measured CEP exceeds 1.5x the reference, ONE `RunWarning`
   * fires here with the drift ratio + the source citation, so the
   * certification reviewer sees WHERE the reference comes from
   * (Rule #36 honest disclosure). Severity escalates by ratio:
   * warn @ 1.5x / error @ 2.5x / error-critical @ 4.0x. Empty when
   * the rocket has no catalog reference, the MC had no aim point, or
   * the measured CEP is within spec. Same shape as `RunResponse.
   * warnings` so the same Vue component renders both lists (Rule #88
   * disclosure proximity — the warning displays alongside the CEP KPI
   * card on Page 4.5 Review, not in a separate banner).
   */
  warnings: RunWarning[];
}

export async function runMonteCarlo(
  req: MonteCarloRequest,
): Promise<MonteCarloResponse> {
  // A Monte-Carlo sweep blocks for many minutes (n_runs × per-run cost) —
  // use the long-run budget so the dispersion sweep isn't cut at 10 s.
  const res = await api.post<MonteCarloResponse>(
    "/runs/montecarlo",
    {
      run: buildRunRequestPayload(req.run),
      n_runs: req.n_runs,
      base_seed: req.base_seed,
      dispersions: req.dispersions ?? null,
    },
    {
      timeout: LONG_RUN_TIMEOUT_MS,
    },
  );
  return res.data;
}

// ── Mappers ─────────────────────────────────────────────────────────────────

// J-R7.RULE52.1 — D2 closure (Rule #52 — Enum Cross-Language Codegen).
// Pre-fix this map covered 6/17 C++ FlightPhase values with 3 REVERSED
// (`Launch` = 3 mapped to "apogee", `PoweredAscent` = 4 to "terminal",
// `Armed` = 2 to "coast") and 11 phases fell through to a silent
// "coast" fallback — the operator phase indicator lied for 65% of
// every run, the Cinema plume extinguished in the wrong phase, and
// unknown phase ids rendered as "coast" with no warning.
//
// The single source of truth is now the generated mirror of the
// C++ `enum class FlightPhase` (`flight_phase.generated.ts`).
// `flightPhaseCategory` returns the 6-bucket UI category for every
// known id, and defaults to `'safe'` for out-of-range ids so an unknown
// phase cannot masquerade as a healthy active-flight phase.
import { flightPhaseCategory } from "@/types/enums/flight_phase.generated";

/** Convert a (R,P,Y) Z-Y-X Hamilton quaternion → Euler angles in degrees. */
function quatToEulerDeg(q: [number, number, number, number]): {
  roll: number;
  pitch: number;
  yaw: number;
} {
  // Server uses Hamilton (w, x, y, z).
  const [w, x, y, z] = q;
  const sinr_cosp = 2 * (w * x + y * z);
  const cosr_cosp = 1 - 2 * (x * x + y * y);
  const roll = Math.atan2(sinr_cosp, cosr_cosp);
  const sinp = 2 * (w * y - z * x);
  const pitch =
    Math.abs(sinp) >= 1 ? Math.sign(sinp) * (Math.PI / 2) : Math.asin(sinp);
  const siny_cosp = 2 * (w * z + x * y);
  const cosy_cosp = 1 - 2 * (y * y + z * z);
  const yaw = Math.atan2(siny_cosp, cosy_cosp);
  const R2D = 180 / Math.PI;
  return { roll: roll * R2D, pitch: pitch * R2D, yaw: yaw * R2D };
}

/**
 * J-R7.RULE57.D7-A/B/C — NED → lat/lon via the shared
 * `nedToGeographic` helper. Pre-fix the local copy of this projection
 * had THREE silent failure modes:
 *
 *   1. **Polar singularity** — cos(±90°) = 0 divided the longitude
 *      by zero. The helper auto-routes any |lat₀|>85° through the
 *      spherical destination formula which handles the pole
 *      correctly (Williams 2011 Aviation Formulary §VII).
 *   2. **Long-range drift** — equirectangular projection lies by
 *      ~3 % for a 1500 km eastward shot from lat 30°. The helper
 *      auto-switches to the great-circle path above 100 km, accurate
 *      to ≲ 0.2 % at ICBM ranges.
 *   3. **Cross-meridian wrap** — `lon₀ + dLon = 195°` is illegal in
 *      Cesium (draws a polyline cut across the globe). The helper
 *      wraps every output through `wrapLongitudeDeg` into the
 *      canonical (-180°, 180°] window.
 *
 * Same call signature as the pre-fix local helper so every
 * `samples[i] = {...nedToLatLon(...)}` site reads through
 * `nedToGeographic` instead — Rule #23 reusability (one source of
 * truth for NED→geographic across `sim.ts`, `geo-projection.ts`,
 * `Page43Map.vue` indirectly via meta, and any future renderer).
 */
function nedToLatLon(
  pos: [number, number, number],
  origin: { lat: number; lon: number },
): { lat: number; lon: number } {
  // The pos triple is [north_m, east_m, down_m] (NED convention from
  // the C++ Simulator); `nedToGeographic` accepts the same fields.
  const result = nedToGeographic(origin, {
    north_m: pos[0],
    east_m: pos[1],
    // down_m intentionally omitted — sim.ts's per-sample `alt` is
    // computed separately from `s.pos_ned[2]` (with the right sign
    // flip) at the caller, NOT from `nedToGeographic`'s altitude.
  });
  return { lat: result.lat, lon: result.lon };
}

interface GeoPoint {
  lat: number;
  lon: number;
  alt: number;
}

const DEFAULT_RUN_LAUNCH_SITE: GeoPoint = {
  lat: 28.6082,
  lon: -80.6041,
  alt: 5,
};

function geodeticPointFromSnapshot(s: SnapshotOut): GeoPoint | null {
  const geo = s.geodetic_lla;
  if (!Array.isArray(geo) || geo.length !== 3) return null;
  const [lat, lon, alt] = geo;
  if (
    !Number.isFinite(lat) ||
    !Number.isFinite(lon) ||
    !Number.isFinite(alt) ||
    Math.abs(lat) > 90 ||
    Math.abs(lon) > 180
  ) {
    return null;
  }
  return { lat, lon, alt };
}

function firstGeodeticPoint(history: readonly SnapshotOut[]): GeoPoint | null {
  for (const sample of history) {
    const point = geodeticPointFromSnapshot(sample);
    if (point) return point;
  }
  return null;
}

function isLaunchOriginSample(s: SnapshotOut): boolean {
  const [north_m, east_m, down_m] = s.pos_ned;
  if (
    !Number.isFinite(north_m) ||
    !Number.isFinite(east_m) ||
    !Number.isFinite(down_m)
  ) {
    return false;
  }
  return Math.hypot(north_m, east_m, down_m) <= 1e-6;
}

function launchGeodeticPoint(history: readonly SnapshotOut[]): GeoPoint | null {
  for (const sample of history) {
    if (!isLaunchOriginSample(sample)) continue;
    const point = geodeticPointFromSnapshot(sample);
    if (point) return point;
  }
  return firstGeodeticPoint(history);
}

function cloneGeoPoint(point: GeoPoint): GeoPoint {
  return { lat: point.lat, lon: point.lon, alt: point.alt };
}

function cloneVec3(v: GncTraceVec3): GncTraceVec3 {
  return [...v] as GncTraceVec3;
}

function cloneVec4(v: GncTraceVec4): GncTraceVec4 {
  return [...v] as GncTraceVec4;
}

function cloneGncTrace(
  trace: GncTraceSample[] | null | undefined,
): GncTraceSample[] | null {
  if (trace == null) return null;
  return trace.map((s) => ({
    ...s,
    nav: {
      ...s.nav,
      pos_ned: cloneVec3(s.nav.pos_ned),
      vel_ned: cloneVec3(s.nav.vel_ned),
      quat: cloneVec4(s.nav.quat),
      omega_body: cloneVec3(s.nav.omega_body),
      accel_body: cloneVec3(s.nav.accel_body),
      actuator_positions: [...s.nav.actuator_positions],
      los_rate_meas_ned: cloneVec3(s.nav.los_rate_meas_ned),
      target_accel_est_ned: cloneVec3(s.nav.target_accel_est_ned),
    },
    guidance: {
      ...s.guidance,
      accel_cmd_raw_ned:
        s.guidance.accel_cmd_raw_ned == null
          ? s.guidance.accel_cmd_raw_ned
          : cloneVec3(s.guidance.accel_cmd_raw_ned),
      accel_cmd_ned: cloneVec3(s.guidance.accel_cmd_ned),
      quat_cmd: cloneVec4(s.guidance.quat_cmd),
      omega_cmd: cloneVec3(s.guidance.omega_cmd),
      los_los_rate: cloneVec3(s.guidance.los_los_rate),
      angular_accel_cmd_body: cloneVec3(s.guidance.angular_accel_cmd_body),
      fin_cmd_direct:
        s.guidance.fin_cmd_direct == null
          ? s.guidance.fin_cmd_direct
          : cloneVec4(s.guidance.fin_cmd_direct),
      opn_zem: cloneVec3(s.guidance.opn_zem),
      controller_selected_output_domains:
        s.guidance.controller_selected_output_domains == null
          ? s.guidance.controller_selected_output_domains
          : [...s.guidance.controller_selected_output_domains],
      frg_reference:
        s.guidance.frg_reference == null
          ? s.guidance.frg_reference
          : {
              ...s.guidance.frg_reference,
              control_input_cmd: [
                ...s.guidance.frg_reference.control_input_cmd,
              ],
              active_gains: [...s.guidance.frg_reference.active_gains],
              virtual_fin_cmd: [...s.guidance.frg_reference.virtual_fin_cmd],
            },
    },
    control: {
      ...s.control,
      moment_body: cloneVec3(s.control.moment_body),
      force_body: cloneVec3(s.control.force_body),
      omega_integrator: cloneVec3(s.control.omega_integrator),
      attitude_integrator: cloneVec3(s.control.attitude_integrator),
      sliding_surface: cloneVec3(s.control.sliding_surface),
      unsat_moment_body: cloneVec3(s.control.unsat_moment_body),
      // J-GNC-GAINTRACE — deep-clone the live-gain vector (aliases otherwise).
      active_gains: [...(s.control.active_gains ?? [])],
    },
    actuator: {
      ...s.actuator,
      fin_cmd: [...s.actuator.fin_cmd],
      tvc_gimbal: [...s.actuator.tvc_gimbal],
    },
    actual: {
      ...s.actual,
      fin_deflections: [...s.actual.fin_deflections],
      fin_pos_saturated: [...s.actual.fin_pos_saturated],
      fin_rate_saturated: [...s.actual.fin_rate_saturated],
      forces_body: cloneVec3(s.actual.forces_body),
      moments_body: cloneVec3(s.actual.moments_body),
      // J-GNC-HINGE — deep-clone the per-fin hinge-moment vector.
      hinge_moment_per_fin_Nm: [...(s.actual.hinge_moment_per_fin_Nm ?? [])],
    },
  }));
}

/**
 * Map a server `RunResponse` into the UI's `TelemetryDataset`.
 *
 * Modern `/api/runs` responses carry `SnapshotOut.geodetic_lla`, the backend's
 * launch-origin projection of each NED sample. Use that truth when present.
 * The Cape Canaveral default remains only for legacy hand-built fixtures that
 * predate the geodetic companion.
 */
export function mapRunResponse(
  run: RunResponse,
  launch = DEFAULT_RUN_LAUNCH_SITE,
): TelemetryDataset {
  const launchSite = launchGeodeticPoint(run.history) ?? cloneGeoPoint(launch);
  // J-R7.RULE51 D1-E closure — DO NOT clamp `alt` to >= 0. Sea-skim
  // regimes (Page 2.9 + Page 3.3 cruise altitude < 0, e.g. a Harpoon
  // sliding under a wave crest) keep their sign so the chart can render
  // the dip below MSL and the operator sees the regime they authored.
  // Pre-fix `Math.max(0, s.altitude)` silently snapped these to zero,
  // erasing information the operator-authored Rule #16 regime depends on.
  const samples: TelemetrySample[] = run.history.map((s) => {
    const { roll, pitch, yaw } = quatToEulerDeg(s.quat);
    const geodeticPoint = geodeticPointFromSnapshot(s);
    const { lat, lon } = geodeticPoint ?? nedToLatLon(s.pos_ned, launchSite);
    // Vertical speed: NED uses +Z = down, so v_z (UI sign convention up = +)
    // is the negative of the third component.
    const vz = -s.vel_ned[2];
    const speed = Math.hypot(...s.vel_ned);
    // J-R7.RULE51.2 D1-C — per-sample `g` is now the FULL acceleration
    // VECTOR magnitude from finite differences of `vel_ned`, divided by
    // g_earth. Pre-fix it was `1 + |dvx|/9.81` where `dvx = next.speed -
    // prev.speed` (scalar speed derivative), which lost every lateral g.
    // The sample-level g is still subsampled (consumed by the scrubber
    // readout for "g at t=X.Xs"); the SIGN-OFF KPI reads
    // `meta.maxG` which is wired to backend full-rate truth below.
    return {
      t: s.t,
      alt: s.altitude,
      speed,
      vz,
      g: 1, // refined below from |dv⃗/dt|/g_earth
      q: s.dynamic_pressure,
      thrust: s.thrust,
      density: s.density,
      temperature: s.temperature,
      speed_of_sound: s.speed_of_sound,
      mass_flow: s.mass_flow,
      // Multi-stage visual truth.  These native fields used to stop at the
      // SnapshotOut interface, so Cinema replayed the full-stack GLB forever
      // even though the mass/aero runtime had advanced to the warhead.
      current_stage: s.current_stage ?? 0,
      num_stages: s.num_stages ?? 1,
      stage_separation_event: s.stage_separation_event ?? false,
      // J-CINEMA.MASS-FIX (2026-06-17) — forward the absolute vehicle mass so the
      // 3D HUD shows the real airframe mass + a correct fuel fraction instead of
      // the synthetic full-tank default. Sibling of mass_flow above; both come
      // from the same SnapshotOut sample.
      mass: s.mass,
      alpha: s.alpha,
      beta: s.beta,
      CA: s.CA,
      CN: s.CN,
      CM: s.CM,
      CM_static: s.CM_static,
      CM_damping: s.CM_damping,
      CM_control: s.CM_control,
      CM_reference_transfer: s.CM_reference_transfer,
      drag_force_n: s.drag_force_n,
      forces_body: s.forces_body
        ? ([...s.forces_body] as [number, number, number])
        : undefined,
      moments_body: s.moments_body
        ? ([...s.moments_body] as [number, number, number])
        : undefined,
      pitch,
      roll,
      yaw,
      // Preserve the source quaternion for 3D attitude. Reconstructing it from
      // Euler angles is singular at a vertical launch and can visibly rotate
      // the body away from effects that still follow the source orientation.
      quat_body_to_launch_ned: [...s.quat] as GncTraceVec4,
      // J-GNC-LIVE-LAB.CHARTS — forward the raw per-sample wire fields
      // so the Live Lab mini-charts can render omega/fin/Mach traces
      // without a Page 4.2 detour. Pre-CHARTS these silently dropped
      // here; the Python `SnapshotOut` has carried them all along.
      mach: s.mach,
      // Guarded like forces_body / fin_pos_saturated below: these wire fields
      // are OPTIONAL on SnapshotOut (the Python model always sends them, but
      // hand-built test fixtures + legacy/partial samples may omit them).
      // An unguarded `[...undefined]` here threw inside startMockRun and was
      // swallowed into a 'fail' verdict (Rule #13 — never crash the mapper on
      // a partial sample).
      omega_body: s.omega_body
        ? ([...s.omega_body] as [number, number, number])
        : undefined,
      fin_deflections: s.fin_deflections ? [...s.fin_deflections] : undefined,
      fin_pos_saturated: s.fin_pos_saturated
        ? [...s.fin_pos_saturated]
        : undefined,
      fin_rate_saturated: s.fin_rate_saturated
        ? [...s.fin_rate_saturated]
        : undefined,
      any_saturated: s.any_saturated,
      motor_anomaly: s.motor_anomaly,
      vel_ned: [...s.vel_ned] as [number, number, number],
      lat,
      lon,
      // Absolute world altitude is carried separately from the simulator's
      // pad-relative `s.altitude`. The datum-neutral name preserves the
      // backend's geodetic value without inventing an MSL↔HAE conversion;
      // charts/HUD keep using the unchanged relative `alt` quantity.
      alt_world_m:
        geodeticPoint?.alt ??
        (s.has_geodetic_altitude
          ? (s.geodetic_altitude_m ?? undefined)
          : undefined),
      alt_msl_m: s.has_altitude_msl
        ? (s.altitude_msl_m ?? undefined)
        : undefined,
      // Reference-point/CG clearance is not the finite mesh clearance. Cinema
      // consumes it together with the authored body envelope; charts/HUD keep
      // the raw value and never receive the visual-only contact correction.
      ground_clearance_m: s.ground_clearance_m ?? undefined,
      ground_surface_kind: s.ground_surface_kind ?? undefined,
      terminal_interpolated: s.terminal_interpolated ?? false,
      terminal_interpolation_fraction: s.terminal_interpolation_fraction ?? 1,
      // J-AIR.6.3/6.4 — keep the NED horizontal position (north/east of launch)
      // so the Simulate review can derive the achieved glide/cruise L/D and the
      // 3D replay can draw the real horizontal track (the mapper already has it
      // from s.pos_ned; the previous code dropped it after deriving lat/lon).
      north_m: s.pos_ned[0],
      east_m: s.pos_ned[1],
      // J-R7.RULE52.1 — D2 closure. The category mapping comes from the
      // generated C++ FlightPhase mirror so every known phase is mapped
      // correctly (the pre-fix "coast" silent fallback is gone). The
      // explicit `'safe'` default for an out-of-range id ensures an
      // unexpected wire value cannot masquerade as active flight.
      phase: flightPhaseCategory(s.flight_phase) as TelemetrySample["phase"],
    };
  });

  // Second pass: per-sample g-load from |Δv⃗/Δt| / g_earth (Rule #51 D1-C
  // root-cause fix). Uses central differences on the FULL velocity vector
  // — same finite-difference formula the backend uses on tick-rate state
  // (Simulator::peak_g_load_), just on subsampled history so scrubber
  // readouts can show "g at scrubber position". The SIGN-OFF peak comes
  // from `run.peak_lateral_g` below.
  const G_EARTH_M_S2 = 9.80665;
  for (let i = 0; i < samples.length; i++) {
    const prev = run.history[Math.max(0, i - 1)];
    const next = run.history[Math.min(run.history.length - 1, i + 1)];
    const dt = Math.max(1e-3, next.t - prev.t);
    const ax = (next.vel_ned[0] - prev.vel_ned[0]) / dt;
    const ay = (next.vel_ned[1] - prev.vel_ned[1]) / dt;
    const az = (next.vel_ned[2] - prev.vel_ned[2]) / dt;
    const aMag = Math.hypot(ax, ay, az);
    samples[i].g = aMag / G_EARTH_M_S2;
  }

  // Roll-up scrubber indices + subsampled fallbacks. The INDICES
  // (apogeeIndex + maxQIndex) serve the Page 4.2 / 4.3 / 4.4 scrubber
  // "Jump to peak" UX — landing on the closest subsampled snapshot to
  // the real tick-time peak. D1-A is scoped to scrubber UX only: the
  // KPI banner reads truth.
  //
  // The subsampled VALUE rollups (`subsampledMaxQ`, `subsampledMaxG`)
  // exist as DEFENSIVE FALLBACKS for legacy test fixtures that mock a
  // `RunResponse` by hand without the new J-R7.RULE51 truth fields
  // (TS interface keeps the truth fields optional for that reason).
  // Production never touches them — the Python Pydantic `RunResponse`
  // declares all three as REQUIRED, so a real `/api/runs` round-trip
  // always lands `run.peak_q_pa` / `peak_lateral_g` / `impact_event`
  // (wire-level enforced by `test_run_response_kpi_truth_source.py`).
  let apogeeIndex = 0;
  let apogeeSubsampled = -Infinity;
  let maxQIndex = 0;
  let subsampledMaxQ = 0;
  let subsampledMaxG = 0;
  let minAltitudeM = Number.POSITIVE_INFINITY;
  for (let i = 0; i < samples.length; i++) {
    if (samples[i].alt > apogeeSubsampled) {
      apogeeSubsampled = samples[i].alt;
      apogeeIndex = i;
    }
    if (samples[i].q > subsampledMaxQ) {
      subsampledMaxQ = samples[i].q;
      maxQIndex = i;
    }
    if (samples[i].g > subsampledMaxG) subsampledMaxG = samples[i].g;
    if (samples[i].alt < minAltitudeM) minAltitudeM = samples[i].alt;
  }
  if (!Number.isFinite(minAltitudeM)) minAltitudeM = 0;
  const last = samples[samples.length - 1] ?? {
    lat: launchSite.lat,
    lon: launchSite.lon,
    alt: 0,
  };

  // J-R7.RULE51.3 — defensive impact_event fallback for stale test
  // fixtures. Real backend always sends one (Pydantic required); the
  // fallback kind is 'horizon' (the safest neutral marker — never lies
  // with a false ground_impact / failure verdict). Altitude comes from
  // the last subsampled snapshot (lossy by D1-A's nature, but the
  // fallback only fires for legacy fixtures).
  const impactEventResolved: ImpactEvent = run.impact_event ?? {
    kind: "horizon",
    t_s: run.final_time,
    altitude_m: "alt" in last ? (last as TelemetrySample).alt : 0,
    reason: null,
  };
  // MAJOR-2 (Zarchan Ch.2/Ch.3) + J-R7.71 — the resolved miss. For a closed-
  // loop CPA: the analytic miss when intercepted, else the running closest
  // approach (`min_range_m`). For an open-loop ballistic_impact: the
  // ground-impact-vs-aim CEP lives in `miss_distance_m` (`min_range_m` is null
  // there). `miss_distance_m ?? min_range_m` covers both AND is bit-exact for
  // legacy CPA payloads (a non-intercepted CPA leaves `miss_distance_m` null ⇒
  // falls through to `min_range_m`). Null when the run had no engagement
  // target — the KPI surface renders "—", NEVER a fabricated constant
  // (Rule #36 output provenance).
  const missDistanceM =
    run.miss == null
      ? null
      : (run.miss.miss_distance_m ?? run.miss.min_range_m);
  // Signed vertical miss (+up): positive ⇒ target above missile (Zarchan
  // Ch.3). Only meaningful on a resolved intercept; null otherwise — never
  // fabricated (Rule #36).
  const missVerticalM =
    run.miss != null && run.miss.intercepted ? run.miss.miss_vertical_m : null;
  const targetGeo = run.target_geodetic_at_run ?? null;
  const targetWorldAltitudeM =
    targetGeo?.resolved_altitude_hae_m ??
    (targetGeo?.altitude_reference === "hae" ? targetGeo.altitude_m : null);
  const targetSite =
    targetGeo != null && targetWorldAltitudeM != null
      ? {
          lat: targetGeo.lat_deg,
          lon: targetGeo.lon_deg,
          alt: targetWorldAltitudeM,
        }
      : null;
  const targetPoseNed = run.target_pose_at_run?.position_ned ?? null;

  // J-R7.FINDING6 (Rule #14 / #16) — derive the typical history sample
  // spacing from the run's actual samples so Stage 4 scrubbers
  // (Page 4.2 / 4.3 / 4.4) snap to real sample boundaries instead of the
  // pre-fix hardcoded 0.05. Matches whatever `RunRequest.history_min_dt`
  // was (Pydantic default 0.05, `audience: expert`).
  const dtHistorySec =
    samples.length >= 2 ? Math.max(1e-4, samples[1].t - samples[0].t) : 0.05;

  // J-EXPERT-D7.RULE91 (2026-06-05) — Rule #91 Multi-Stage Event
  // Preservation. Walk the snapshot stream and find stage-transition
  // events (ignition + burnout + separation + thrust step) so the
  // downsampler (Plotly chart on Page 4.2, Cesium track on Page 4.3)
  // can pin them through the 10 K-cap stride. Pre-Rule-91 a multi-
  // stage ZO_n run's stage-2 ignition spike (0 → 80 kN in one tick)
  // would land between stride boundaries and render as a smooth
  // ramp — F-EXPERT-D7 catastrophic misleading-analysis case.
  //
  // The detector is HEURISTIC (mass + thrust discontinuities on the
  // subsampled history we just built). The wider sweep
  // (MOCK_DEBT::rule-91-backend-stage-events-pending) adds an
  // authoritative event log to `RunResponse.stage_events` from the
  // C++ Simulator's existing `mass_model_->execute_separation(t_)`
  // hook so the chart can label sub-kinds (cold-stage vs fairing vs
  // MIRV-spawn). For now the heuristic catches every multi-stage
  // discontinuity the operator can see on a chart, since both the
  // heuristic AND the wider sweep go through the same
  // RequiredSampleIndices.stageEvents pin once it lands.
  const stageEventIndicesArr = stageEventIndices(
    detectStageEvents(run.history),
  );

  return {
    samples,
    gncTrace: cloneGncTrace(run.gnc_trace),
    meta: {
      durationSec: run.final_time,
      // J-GNC-FP (plan §5.5/§6.5) — effective-program summary (source + per-
      // segment activation window). null on open-loop / no-guidance runs.
      // Deep-cloned so the dataset does not alias the server payload.
      guidanceProgramEffective:
        run.guidance_program_effective == null
          ? null
          : {
              source: run.guidance_program_effective.source,
              segments: run.guidance_program_effective.segments.map((s) => ({
                ...s,
              })),
            },
      guidanceReferencePackage:
        run.guidance_reference_package == null
          ? null
          : {
              ...run.guidance_reference_package,
              runtimeAcceptance:
                run.guidance_reference_package.runtimeAcceptance === undefined
                  ? undefined
                  : {
                      ...run.guidance_reference_package.runtimeAcceptance,
                    },
              appliedComponents: [
                ...run.guidance_reference_package.appliedComponents,
              ],
              missingComponents: [
                ...run.guidance_reference_package.missingComponents,
              ],
            },
      // J-FRG-CLOSED-LOOP-BACKEND-PARITY (Phase 3) — execution-derived reserve
      // identity, deep-cloned so the dataset does not alias the server payload.
      // Rendered read-only (Rule #57: the browser never re-derives it).
      frgExecution: run.frg_execution == null ? null : { ...run.frg_execution },
      // J-R7.RULE51.1/2 D1-B + D1-C closure (Rule #51 KPI truth-source).
      // All three peaks are now backend full-rate truth from the C++
      // Simulator tick-rate accumulators (peak_geofence_altitude_m,
      // peak_q_pa, peak_g_load). Pre-fix `apogee_m` was already wired to
      // truth, but `max_q_pa` and `maxG` were re-derived from the
      // subsampled `samples[]` loop — a 0.05 s peak transient escaped
      // when `history_min_dt > 0.05`, and `maxG` used a SCALAR speed
      // derivative that lost lateral g entirely. The KPI banner +
      // Page45Review sign-off chain (Rule #50 validator) all consume
      // these `meta.*` values, so the fix removes the silent false-PASS
      // backdoor for max-Q and g-load envelope breaches.
      apogee_m: run.max_altitude,
      apogeeIndex,
      max_q_pa: run.peak_q_pa ?? subsampledMaxQ,
      maxQIndex,
      maxG: run.peak_lateral_g ?? subsampledMaxG,
      // J-DIVERGE (root-cause fix) — output-plausibility trust flag. `false`
      // ⇒ the run failed on a non-physical output and apogee_m / max_q_pa /
      // maxG above are fabricated; the verdict builder blanks those KPIs to
      // "—" + shows an unreliable badge. `undefined` (legacy fixtures) is
      // treated as reliable (`!== false`).
      reliable: run.reliable !== false,
      unreliableReason: run.unreliable_reason ?? null,
      flight_time_s: run.final_time,
      // J-R7.FINDING6 — actual sample spacing (s) from the run.
      dtHistorySec,
      // J-R7.RULE51.3 D1-D closure (Rule #51 + Rule #56). The Cesium pin
      // in `Page43Map.vue` reads `impactEvent.kind` to pick its label +
      // icon, so a failed run no longer plants a red "IMPACT" marker.
      impactEvent: impactEventResolved,
      // J-R7.RULE51 D1-E — minimum altitude across the run (m). Sea-skim
      // regimes below MSL retain their sign so the chart can render the
      // dip instead of pre-fix `Math.max(0, alt)` silently snapping to
      // zero. Page42Charts (J-R7.RULE51.UI) shows a "below MSL" annotation
      // when this is < 0.
      minAltitudeM,
      missDistanceM: missDistanceM ?? null,
      missVerticalM: missVerticalM ?? null,
      timeOfCpaS: run.miss?.time_of_cpa_s ?? null,
      targetReached: run.miss?.target_reached ?? false,
      timeOfTargetReachS: run.miss?.time_of_target_reach_s ?? null,
      rangeAtTargetReachM: run.miss?.range_at_target_reach_m ?? null,
      launchWorldAltitudeM:
        run.launch_geodetic_at_run?.altitude_hae_m ??
        samples[0]?.alt_world_m ??
        null,
      endWorldAltitudeM: samples[samples.length - 1]?.alt_world_m ?? null,
      targetWorldAltitudeM,
      targetSite,
      targetPoseNed:
        targetPoseNed == null
          ? null
          : ([...targetPoseNed] as [number, number, number]),
      // J-R7.71 — miss provenance so the KPI can self-document whether the
      // number is a closed-loop CPA or an open-loop ballistic impact CEP
      // (Rule #36). Null on no-target / mock runs.
      missMetricKind: run.miss?.metric_kind ?? null,
      // J-R7.CH6.7 — distinguish an analytic intercept CPA from the running
      // closest-approach fallback (miss_distance_m null ⇒ min_range_m used).
      missIntercepted: run.miss?.intercepted ?? null,
      // MAJOR-4 — intercept-accuracy gate (null when no threshold/target).
      missHit: run.miss?.hit ?? null,
      missSuccessRadiusM: run.miss?.success_radius_m ?? null,
      // J-R7.MISSION-TARGET-SIM-REACH — physical-footprint + time-on-target
      // gates (null when no threshold/target — Rule #36, never fabricated).
      missPhysicalHit: run.miss?.physical_hit ?? null,
      missTargetRadiusM: run.miss?.target_radius_m ?? null,
      missTofMet: run.miss?.tof_met ?? null,
      // R7.PAGE29-REACH (Rule #16 F12) — Stage 2.8 terminal-speed gate.
      // null unless a threshold was requested (Rule #36, never fabricated).
      terminalVelocityMps: run.success?.terminal_velocity_mps ?? null,
      terminalVelocityMet: run.success?.terminal_velocity_met ?? null,
      launchSite,
      // J-R7.RULE51.3 D1-D — `impactSite` keeps the legacy lat/lon (last
      // sample's projected ground track) for backward compatibility with
      // existing consumers that just need a map anchor, but the ALTITUDE
      // now reflects the honest end-of-run state via `impactEvent.altitude_m`
      // — pre-fix this was hardcoded to 0 even for failed runs.
      // The new conditional Cesium pin in `Page43Map.vue` reads
      // `impactEvent` directly for the label + colour, so `impactSite` is
      // an internal coordinate only (Rule #36 — the operator-visible
      // verdict comes from `impactEvent`).
      impactSite: {
        lat: last.lat,
        lon: last.lon,
        alt: impactEventResolved.altitude_m,
      },
      // J-EXPERT-D7.RULE91 — pinned indices for the downsampler
      // (chart + map) so multi-stage transitions live through the
      // 10 K-cap stride sweep. See `stageEventDetection.ts` for the
      // heuristic + the wider-sweep tracker for the backend
      // authoritative event log.
      stageEventIndices: stageEventIndicesArr,
      // J-ENV-MSIS Phase 5E — sealed atmosphere provenance, forwarded
      // verbatim so comparison surfaces can disclose which climatology this
      // dataset flew through (Rule #36 — never re-derived client-side).
      // null on legacy ISA runs; the mock generator leaves it absent.
      atmosphereProvenance: run.atmosphere_provenance ?? null,
      // J-GNC-UI-05 §5.9 — backend-derived subsystem health chain, forwarded
      // verbatim (Rule #36 — never re-derived client-side). null on legacy
      // fixtures; open-loop runs carry six `unavailable` nodes.
      subsystemHealth: run.subsystem_health ?? null,
    },
  };
}

// ── WebSocket helper ────────────────────────────────────────────────────────

/**
 * Open a /ws/telemetry stream and pipe SnapshotOut frames to `onFrame`.
 *
 * Returns an `AbortController`-like object whose `close()` ends the run
 * (the server detects the disconnect and stops stepping).
 *
 * J-R7.RULE53.1 — D4-A + D4-B closure (cross-protocol response parity).
 * Pre-fix `onDone` carried only `{final_time, max_altitude}` while the
 * REST `RunResponse` returned 50+ fields including 11 sidecar reports +
 * the 3 Rule #51 truth peaks. A Cinema Live mode operator watching a
 * 6-DOF run with a max-Q violation saw a green "successful" frame
 * because the envelope verdict never crossed the wire. The `done` event
 * now carries the full `RunResponse` in `data` (open-loop sidecars
 * populated; closed-loop sidecars are documented `null` follow-ups
 * tracked at `MOCK_DEBT::ws-done-closed-loop-sidecars`).
 *
 * Backward compatibility: the 3 legacy top-level fields (`final_time`,
 * `flight_phase`, `max_altitude`) stay populated, so pre-J-R7.RULE53
 * consumers continue to work bit-exactly.
 */
export interface TelemetryStreamHandle {
  close(): void;
}

/**
 * J-R7.RULE53.1 — D4-A/B done event payload. Mirrors the REST
 * `RunResponse` shape via `data` (so a consumer can pipe it through
 * `mapRunResponse` 1:1 in the Live → Cinema replay path). The 3 legacy
 * top-level fields stay populated for pre-fix consumers.
 */
export interface TelemetryDoneInfo {
  final_time: number;
  max_altitude: number;
  flight_phase?: number;
  /** Full `RunResponse`-shaped sidecar payload (J-R7.RULE53.1).
   *  Optional because the fallback path on the server (when the
   *  aggregation helpers fail at the WS boundary) returns the legacy
   *  3-field shape. Consumers should treat absence as "Live run
   *  succeeded but the server fell back; fetch the run via REST for
   *  the full sidecars". */
  data?: RunResponse;
}

export function streamTelemetry(
  req: RunRequest,
  handlers: {
    onFrame: (snap: SnapshotOut) => void;
    onDone?: (info: TelemetryDoneInfo) => void;
    onError?: (msg: string) => void;
  },
): TelemetryStreamHandle {
  const ws = new WebSocket(wsUrl("/ws/telemetry"));
  ws.addEventListener("open", () => {
    // Rule #31 closure (2026-05-23) — share the wire shape with `runSim`
    // via `buildRunRequestPayload`. Pre-fix, this start-frame only
    // forwarded 9 fields (preset, dt, duration, history_min_dt,
    // stop_on_ground_impact, wind_ned, launch_pitch_deg,
    // launch_heading_deg, launch_mode) so every Page 1.7 / 1.8 / Stage 3
    // wizard choice was silently dropped on the live-telemetry path
    // (F12 fault class — UI option without runtime consumer).
    //
    // The ``type: 'start'`` discriminator preserves the WS protocol's
    // intake guard (see app.py ``telemetry`` handler) while the rest of
    // the payload now reaches the same ``RunRequest`` model that
    // ``/api/runs`` parses — bit-exact wire parity REST ↔ WS.
    //
    // @req SR-CTL-WIRE-001 SR-AER-OVR-001 SR-AER-HMA-003 SR-AER-SPIN-005
    // @req Rule #16 runtime reach Rule #31 wizard-sim parity
    ws.send(
      JSON.stringify({
        type: "start",
        ...buildRunRequestPayload(req),
      }),
    );
  });
  ws.addEventListener("message", (ev) => {
    try {
      const msg = JSON.parse(ev.data);
      if (msg.type === "snapshot") handlers.onFrame(msg.data as SnapshotOut);
      else if (msg.type === "done") handlers.onDone?.(msg);
      else if (msg.type === "error")
        handlers.onError?.(msg.detail ?? "stream error");
    } catch (e) {
      handlers.onError?.((e as Error).message);
    }
  });
  ws.addEventListener("error", () => handlers.onError?.("socket error"));
  return {
    close() {
      try {
        ws.close();
      } catch {
        /* ignore */
      }
    },
  };
}

/** Optional provenance stamp for the archival flight-report PDF cover. */
export interface FlightReportProvenance {
  vehicle_id?: string | null;
  signed_vehicle_hash?: string | null;
  catalog_snapshot_sha?: string | null;
  atmosphere_profile?: string | null;
  binary_version?: string | null;
}

export interface FlightReportRequest {
  run: RunResponse;
  provenance?: FlightReportProvenance | null;
  title?: string | null;
}

export interface FlightReportPdfBlob {
  blob: Blob;
  filename: string;
  canonicalSha256: string | null;
}

/**
 * J-REPORT-DISP Work C — render and download the archival flight-report PDF.
 *
 * POSTs the verbatim `RunResponse` (echoed from `POST /api/runs`) back to
 * the server. The canonical SHA in `X-Flight-Report-SHA256` hashes the
 * source payload, not the PDF bytes (Rule #20/#67).
 */
export async function downloadFlightReportPdf(
  req: FlightReportRequest,
): Promise<FlightReportPdfBlob> {
  const res = await api.post("/runs/report.pdf", req, {
    responseType: "blob",
    timeout: RUN_TIMEOUT_MS,
  });
  const headers = res.headers as Record<string, string | undefined>;
  const headerSha = headers["x-flight-report-sha256"] ?? null;
  const disposition = headers["content-disposition"] ?? "";
  const match = /filename="([^"]+)"/.exec(disposition);
  const filename = match?.[1] ?? "flight_report.pdf";
  return {
    blob: res.data as Blob,
    filename,
    canonicalSha256: headerSha,
  };
}
