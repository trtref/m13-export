/**
 * Mock flight telemetry generator — produces a self-consistent trajectory
 * that the Charts (4.2), Map (4.3), and Cinema (4.4) views all share.
 *
 * Phases (matched to DESIGN_VISION §6 phases):
 *   • Boost   t = 0 → 6 s     thrust on, accel ~+12g, climb to ~1.5 km
 *   • Coast   6 → 30 s        unpowered ascent, peak Q ~mid-coast
 *   • Apogee  30 → 36 s       v_z ≈ 0 around peak ~14 km
 *   • Terminal 36 → 142 s     descent / terminal guidance to ground
 *
 * Outputs are deterministic given a seed so re-loads produce the exact
 * same dataset; replaced by /api/sim/run telemetry once 5e.2 lands.
 */

import type {
  GuidanceReferenceRuntimeAcceptance,
  GuidanceOutputCompositionName,
  GuidanceOutputDomainName,
  FrgExecution,
} from "@/types/gnc";

/**
 * J-R7.RULE51.3 — D1-D closure (Rule #51 + Rule #56).
 *
 * Honest end-of-run discriminator. Mirror of the TS `ImpactEvent`
 * interface in `web/src/api/sim.ts` (re-exported here so consumers that
 * only import from `mock-telemetry` get the same shape). Drives the
 * Cesium pin label + icon in `Page43Map.vue` so a failed run
 * never lies with a red "IMPACT" marker in mid-air.
 */
export type GroundSurfaceKind =
  | "route_dem_wgs84_hae"
  | "constant_hae_compatibility"
  | "flat_ned_pad_plane";

export interface ImpactEvent {
  kind: "ground_impact" | "target_intercept" | "failed" | "horizon";
  t_s: number;
  altitude_m: number;
  /** Absolute WGS84 ellipsoidal height at termination. Null for legacy NED. */
  geodetic_altitude_hae_m?: number | null;
  /** Reference-point clearance above the configured collision surface. */
  ground_clearance_m?: number | null;
  /** Collision/clearance surface provenance for the terminal row. */
  ground_surface_kind?: GroundSurfaceKind | null;
  reason: string | null;
}

export type GncTraceVec3 = [number, number, number];
export type GncTraceVec4 = [number, number, number, number];

export interface GncMeasurementDiagnostics {
  supported: boolean;
  attempts: number;
  accepted: number;
  rejected: number;
  last_attempt_time_s: number;
  last_accepted_time_s: number;
  /** 0 never, 1 accepted, 2 rejected, 3 propagated, 4 invalid, 5 unsupported. */
  last_status: number;
}

export interface GncImuDiagnostics {
  supported: boolean;
  samples: number;
  propagated: number;
  invalid: number;
  last_sample_time_s: number;
  last_propagated_time_s: number;
  last_status: number;
}

export interface GncNavTrace {
  pos_ned: GncTraceVec3;
  vel_ned: GncTraceVec3;
  quat: GncTraceVec4;
  omega_body: GncTraceVec3;
  accel_body: GncTraceVec3;
  has_accel_body: boolean;
  mass: number;
  thrust: number;
  alt: number;
  actuator_positions: number[];
  has_actuator_positions: boolean;
  los_rate_meas_ned: GncTraceVec3;
  has_los_rate_meas: boolean;
  seeker_gated: boolean;
  target_accel_est_ned: GncTraceVec3;
  has_target_accel_est: boolean;
  has_covariance: boolean;
  covariance_rows: number;
  covariance_cols: number;
  covariance_trace: number;
  has_filter_diagnostics: boolean;
  /** Navigation health enum: 0 uninitialized, 1 healthy, 2 degraded, 3 failed. */
  health: number;
  /** NavigationFailureReason ordinal; 0 means no active failure. */
  failure_reason: number;
  /** True only after initialization while the estimate remains trustworthy. */
  state_valid: boolean;
  /** Number of internal estimator resets caused by detected failures. */
  reset_count: number;
  innovation_norm: number;
  innovation_chi2: number;
  rejections_total: number;
  has_position_covariance?: boolean;
  /** Packed [NN, NE, ND, EE, ED, DD] symmetric position covariance in m². */
  position_covariance_ned_m2?: number[];
  gps: GncMeasurementDiagnostics;
  imu: GncImuDiagnostics;
  baro: GncMeasurementDiagnostics;
  mag: GncMeasurementDiagnostics;
  // J-ATM-UNIFY Phase 6 (Rule #99 observability): the exact dynamic pressure
  // the scheduler/allocator choke point consumed this tick, plus the
  // provenance ordinal (jihad::gnc::AirDataSource: 0=Unset, 1=IsaFallback,
  // 2=ProfileDensityGroundSpeed, 3=TruthReferenceVRel, 4=SensedAirData).
  q_dynamic_pa_used: number;
  /** Previous scheduler-tick q̄; valid only when the companion flag is true. */
  previous_q_dynamic_pa: number;
  has_previous_q_dynamic_pa: boolean;
  air_data_source: number;
}

export interface GncFrgReferenceTrace {
  phase: number;
  has_attitude_reference: boolean;
  attitude_lower_index: number;
  attitude_upper_index: number;
  attitude_alpha: number;
  pitch_table_rad: number;
  bearing_table_rad: number;
  pitch_trim_rad: number;
  bearing_trim_rad: number;
  pitch_effective_cmd_rad: number;
  bearing_effective_cmd_rad: number;
  pitch_measured_rad: number;
  bearing_measured_rad: number;
  pitch_error_raw_rad: number;
  pitch_error_applied_rad: number;
  bearing_error_rad: number;
  has_lateral_reference: boolean;
  lateral_lower_index: number;
  lateral_upper_index: number;
  lateral_alpha: number;
  lateral_pos_cmd_m: number;
  lateral_vel_cmd_mps: number;
  lateral_pos_measured_m: number;
  lateral_vel_measured_mps: number;
  lateral_pos_error_m: number;
  lateral_vel_error_mps: number;
  lateral_vel_error_weighted_m: number;
  lateral_gain: number;
  lateral_limit_g: number;
  lateral_accel_cmd_g: number;
  accel_feedback_pitch_g: number;
  accel_feedback_yaw_g: number;
  /** 0=proportional navigation, 1=independent LOS-rate yaw. */
  terminal_yaw_law: number;
  terminal_bias_limit_g: number;
  terminal_pitch_limit_g: number;
  terminal_yaw_limit_g: number;
  /** True when the source-backed Raj pitch geometry rejects terminal authority. */
  terminal_pitch_gate_blocked: boolean;
  /** True when target-axis velocity rejects the independent yaw law. */
  terminal_yaw_gate_blocked: boolean;
  /** Signed distance on the fixed launch-to-target horizontal axis. */
  terminal_signed_downrange_m: number;
  /** Missile velocity projected on the fixed launch-to-target axis. */
  terminal_forward_velocity_mps: number;
  launch_gate_held: boolean;
  pressure_regime: number;
  /** 0=physical qbar, 1=recovered Raj v4 pressure coordinate. */
  pressure_coordinate_semantics: number;
  surface_mach_coordinate: number;
  inner_rate_pitch_enabled: boolean;
  inner_rate_yaw_enabled: boolean;
  /** 0=canonical pitch-Y/yaw-Z, 1=explicit legacy Wz/Wy storage replay. */
  rate_axis_convention: number;
  /** 0=modern FRD +yaw-right, 1=legacy FUR +yaw-left converted at the law boundary. */
  yaw_command_axis_convention: number;
  /** 0=body relative to launch-fixed local, 1=body relative to inertial space. */
  angular_rate_reference: number;
  /** 0=bank from body-to-launch-fixed quaternion, 1=bank in launch inertial basis. */
  roll_attitude_reference: number;
  /** Bank angle actually consumed by the fused-reserve control law this tick. */
  control_bank_angle_rad: number;
  /** 0=raw body pitch rate, 1=v4 alpha-dot gravity compensation. */
  pitch_rate_feedback_mode: number;
  /** 0=current sensor boundary, 1=recovered previous filtered boundary. */
  accel_feedback_output_semantics: number;
  /** Active-stage body-pitch sign(dCmd/dδ). */
  pitch_control_sign: number;
  /** Active-stage canonical body-yaw sign(-dCmd/dδ). */
  yaw_control_sign: number;
  effective_qbar_pa: number;
  /** Dynamic-pressure sample actually consumed by the guidance law. */
  guidance_qbar_pa: number;
  has_guidance_qbar_sample: boolean;
  /** 0=current scheduler tick, 1=previous scheduler tick. */
  guidance_qbar_sample_boundary: number;
  boost_peak_latched: boolean;
  terminal_falling_latched: boolean;
  /** Final [pitch, yaw, roll] command entering the fused controller. */
  control_input_cmd: number[];
  /** Applied [K_att, K_rate, K_int, K_roll] on this tick. */
  active_gains: number[];
  /** Controller virtual [pitch, yaw, roll] fin commands in radians. */
  virtual_fin_cmd: number[];
  pitch_command_applied_rad: number;
  pitch_integrand_applied_rad: number;
  pitch_rate_filter_body_z_rad_s: number;
  pitch_rate_feedback_rad_s: number;
  pitch_outer_integrator_rad: number;
  pitch_attitude_term_rad: number;
  pitch_rate_term_rad: number;
  pitch_inner_integrator_term_rad: number;
  pitch_output_pre_rotation_rad: number;
  pitch_equation_sum_rad: number;
  pitch_equation_residual_rad: number;
  pitch_command_limit_rad: number;
  yaw_command_applied_rad: number;
  yaw_integrand_applied_rad: number;
  yaw_rate_filter_body_y_rad_s: number;
  yaw_rate_feedback_rad_s: number;
  yaw_gain_att: number;
  yaw_gain_rate: number;
  yaw_gain_int: number;
  yaw_outer_integrator_rad: number;
  yaw_attitude_term_rad: number;
  yaw_rate_term_rad: number;
  yaw_inner_integrator_term_rad: number;
  yaw_output_pre_rotation_rad: number;
  yaw_equation_sum_rad: number;
  yaw_equation_residual_rad: number;
  yaw_command_limit_rad: number;
}

export interface GncGuidanceTrace {
  mode: number;
  /** Law output before guidance/program limiting; diagnostic, never authority. */
  accel_cmd_raw_ned?: GncTraceVec3;
  has_accel_cmd_raw?: boolean;
  /** True when a guidance cap or program slew limiter changed the command. */
  accel_cmd_limited?: boolean;
  accel_cmd_ned: GncTraceVec3;
  has_accel_cmd: boolean;
  quat_cmd: GncTraceVec4;
  has_quat_cmd: boolean;
  omega_cmd: GncTraceVec3;
  has_omega_cmd: boolean;
  thrust_cmd: number;
  has_thrust_cmd: boolean;
  los_los_rate: GncTraceVec3;
  has_los_los_rate: boolean;
  time_to_go: number;
  has_time_to_go: boolean;
  angular_accel_cmd_raw_body: GncTraceVec3;
  has_angular_accel_cmd_raw: boolean;
  angular_accel_cmd_limited: boolean;
  angular_accel_cmd_body: GncTraceVec3;
  has_angular_accel_cmd: boolean;
  /** Canonicalized direct-fin authority command [fin 1..4] in radians. */
  fin_cmd_direct?: GncTraceVec4;
  has_fin_cmd_direct?: boolean;
  /** Altitude-setpoint authority channel and the datum conversion used. */
  alt_setpoint_m?: number;
  has_alt_setpoint?: boolean;
  alt_datum_m?: number;
  air_alt_msl_offset_m?: number;
  diagnostic_kind: number;
  is_augmented_pn: boolean;
  los_filter_rejections: number;
  has_min_range: boolean;
  min_range_m: number;
  has_opn_diagnostics: boolean;
  opn_t_go: number;
  opn_closing_speed: number;
  opn_zem: GncTraceVec3;
  has_bang_bang_diagnostics: boolean;
  bang_bang_switching_surface: GncTraceVec3;
  bang_bang_axis_state: number[];
  has_los_rate_diagnostics: boolean;
  los_rate_filter_enabled: boolean;
  los_rate_filter_cutoff_hz: number;
  los_rate_raw_ned: GncTraceVec3;
  los_rate_filtered_ned: GncTraceVec3;
  has_impact_angle_diagnostics: boolean;
  impact_gamma_rad: number;
  impact_gamma_desired_rad: number;
  impact_gamma_error_rad: number;
  impact_pn_accel_ned: GncTraceVec3;
  impact_correction_accel_ned: GncTraceVec3;
  has_smc_guidance_diagnostics: boolean;
  smc_sliding_surface: GncTraceVec3;
  smc_boundary_output: GncTraceVec3;
  smc_outside_boundary_layer: boolean;
  has_igc_diagnostics: boolean;
  igc_predicted_miss_ned: GncTraceVec3;
  igc_augmented_state: number[];
  has_program?: boolean;
  program_active_index?: number;
  program_segment_count?: number;
  program_active_guard?: number;
  program_active_guard_value?: number;
  program_last_transition_guard?: number;
  program_last_transition_value?: number;
  program_calculating_mask?: number;
  program_authority_index?: number;
  program_reference_epoch?: number;
  program_preactivation_policy?: number;
  /** Named contract fields decoded from C++ masks; never numeric enums. */
  program_effective_output_domains?: GuidanceOutputDomainName[] | null;
  program_effective_output_composition?: GuidanceOutputCompositionName | null;
  program_reference_output_domains?: GuidanceOutputDomainName[] | null;
  /** Controller realization selected from the effective law alternatives.
   * null/undefined = legacy trace; [] = no controller channel. Between
   * multi-rate control ticks the last selected channel is intentionally held. */
  controller_selected_output_domains?: GuidanceOutputDomainName[] | null;
  /** Design-only plant realization; distinct from controller input. */
  oracle_realization_output_domains?: GuidanceOutputDomainName[] | null;
  program_blending?: boolean;
  program_blend_from_index?: number;
  program_blend_to_index?: number;
  program_blend_alpha?: number;
  program_transition_blocked?: boolean;
  /** Exact fused-reserve runtime table/control values; null for other laws. */
  frg_reference?: GncFrgReferenceTrace | null;
}

/** Complete neutral guidance trace for tests and missing-wire normalization. */
export function emptyGncGuidanceTrace(): GncGuidanceTrace {
  return {
    mode: 0,
    accel_cmd_ned: [0, 0, 0], has_accel_cmd: false,
    quat_cmd: [1, 0, 0, 0], has_quat_cmd: false,
    omega_cmd: [0, 0, 0], has_omega_cmd: false,
    thrust_cmd: 0, has_thrust_cmd: false,
    los_los_rate: [0, 0, 0], has_los_los_rate: false,
    time_to_go: 0, has_time_to_go: false,
    angular_accel_cmd_raw_body: [0, 0, 0],
    has_angular_accel_cmd_raw: false,
    angular_accel_cmd_limited: false,
    angular_accel_cmd_body: [0, 0, 0], has_angular_accel_cmd: false,
    diagnostic_kind: 0, is_augmented_pn: false, los_filter_rejections: 0,
    has_min_range: false, min_range_m: 0,
    has_opn_diagnostics: false, opn_t_go: 0, opn_closing_speed: 0,
    opn_zem: [0, 0, 0],
    has_bang_bang_diagnostics: false,
    bang_bang_switching_surface: [0, 0, 0], bang_bang_axis_state: [],
    has_los_rate_diagnostics: false, los_rate_filter_enabled: false,
    los_rate_filter_cutoff_hz: 0, los_rate_raw_ned: [0, 0, 0],
    los_rate_filtered_ned: [0, 0, 0],
    has_impact_angle_diagnostics: false, impact_gamma_rad: 0,
    impact_gamma_desired_rad: 0, impact_gamma_error_rad: 0,
    impact_pn_accel_ned: [0, 0, 0], impact_correction_accel_ned: [0, 0, 0],
    has_smc_guidance_diagnostics: false, smc_sliding_surface: [0, 0, 0],
    smc_boundary_output: [0, 0, 0], smc_outside_boundary_layer: false,
    has_igc_diagnostics: false, igc_predicted_miss_ned: [0, 0, 0],
    igc_augmented_state: [],
  };
}

export interface GncControlTrace {
  moment_body: GncTraceVec3;
  force_body: GncTraceVec3;
  saturated: boolean;
  has_rcs_request: boolean;
  rcs_request_count: number;
  rcs_request_l1: number;
  diagnostic_kind: number;
  has_pid_integrators: boolean;
  omega_integrator: GncTraceVec3;
  attitude_integrator: GncTraceVec3;
  has_lqr_diagnostics: boolean;
  lqr_gain_rows: number;
  lqr_gain_cols: number;
  lqr_gain_fro_norm: number;
  lqr_cost_trace: number;
  lqr_dare_iterations: number;
  has_sliding_diagnostics: boolean;
  sliding_surface: GncTraceVec3;
  unsat_moment_body: GncTraceVec3;
  has_mpc_diagnostics: boolean;
  mpc_iterations: number;
  mpc_converged: boolean;
  mpc_primal_residual: number;
  mpc_dual_residual: number;
  mpc_solution_l1: number;
  has_hinf_diagnostics: boolean;
  hinf_controller_order: number;
  hinf_state_l1: number;
  // J-GNC-GAINTRACE — live individual feedback gains applied this tick. Labels
  // are resolved from `diagnostic_kind` + index (see gncGainLabels).
  has_active_gains: boolean;
  active_gain_count: number;
  active_gains: number[];
}

export interface GncActuatorTrace {
  fin_cmd: number[];
  tvc_gimbal: number[];
  rcs_pulse_count: number;
  rcs_pulse_l1: number;
}

export interface GncActualTrace {
  fin_deflections: number[];
  fin_pos_saturated: boolean[];
  fin_rate_saturated: boolean[];
  any_saturated: boolean;
  motor_anomaly: boolean;
  mach: number;
  dynamic_pressure: number;
  alpha: number;
  beta: number;
  CA: number;
  CN: number;
  CM: number;
  CM_static?: number;
  CM_damping?: number;
  CM_control?: number;
  CM_reference_transfer?: number;
  forces_body: GncTraceVec3;
  moments_body: GncTraceVec3;
  // J-GNC-HINGE — per-fin hinge moment (N·m) this tick: M_h_i = q̄·coeff·δ_i.
  has_hinge_moment: boolean;
  hinge_moment_per_fin_Nm: number[];
}

/**
 * J-GNC-FP (plan §5.5) — effective-guidance-program summary. Mirror of the TS
 * `GuidanceProgramEffective` in `web/src/api/sim.ts` (re-declared here so
 * consumers that only import from `mock-telemetry` get the same shape). Lets
 * the run result show the real flight phase separately from the active
 * guidance step (plan §6.5).
 */
export interface GuidanceProgramEffectiveSegment {
  index: number;
  law_id: string;
  /** Optional only when replaying a persisted pre-Reference-Contract-v2 run. */
  possible_output_domains?: GuidanceOutputDomainName[];
  effective_output_domains?: GuidanceOutputDomainName[] | null;
  effective_output_composition?: GuidanceOutputCompositionName | null;
  reference_output_domains?: GuidanceOutputDomainName[] | null;
  guard: string;
  guard_value: number | null;
  activated_at_s: number | null;
  activated_at_flight_phase: number | null;
  exited_at_s: number | null;
  exited_at_flight_phase: number | null;
}

export interface GuidanceProgramEffective {
  source: "authored" | "template" | "single_law_default";
  segments: GuidanceProgramEffectiveSegment[];
}

export interface GncTraceSample {
  tick: number;
  /** Plant endpoint time after the simulator integration step. */
  t: number;
  /**
   * Causal time of the navigation state consumed by GNC for this row.
   * Optional only for persisted traces created before this clock was exposed.
   */
  gnc_input_time_s?: number;
  flight_phase: number;
  nav_fired: boolean;
  guidance_fired: boolean;
  control_fired: boolean;
  allocation_fired: boolean;
  tick_us: number;
  keep_running: boolean;
  /** Legacy controller-clipping mirror; never an allocator verdict. */
  sat_flag: boolean;
  /** True only when the allocator published its own saturation verdict. */
  allocator_saturation_available: boolean;
  /** Independent allocator saturation verdict; valid only when available. */
  allocator_saturated: boolean;
  nav: GncNavTrace;
  guidance: GncGuidanceTrace;
  control: GncControlTrace;
  actuator: GncActuatorTrace;
  actual: GncActualTrace;
}

export interface TelemetrySample {
  t: number;
  /** Height above the launch pad, m (`SimSnapshot.altitude = -pos_ned.z`).
   * NOT clamped — negative values retain below-pad/sea-skim excursions instead
   * of silently snapping to zero. Charts/HUD intentionally use this relative
   * flight quantity; geospatial renderers use `alt_world_m` when available. */
  alt: number;
  /** Absolute geodetic altitude from `SnapshotOut.geodetic_lla[2]`, metres.
   * The neutral "world" name avoids asserting an MSL↔HAE conversion that did
   * not occur. Optional on mock/legacy/no-origin datasets; never replaces the
   * relative `alt` used by flight KPIs. */
  alt_world_m?: number;
  /** Mean-sea-level altitude consumed by atmosphere/GNC on ECEF runs. */
  alt_msl_m?: number;
  /**
   * Height of the integrated vehicle reference point (CG in the native 6-DOF
   * state) above the configured collision surface, metres. This is deliberately
   * distinct from finite-body clearance: at zero the CG/reference point is on
   * the surface, so a renderer must account for the authored body envelope.
   */
  ground_clearance_m?: number | null;
  /** Route DEM / compatibility shell / flat-pad provenance for the clearance. */
  ground_surface_kind?: GroundSurfaceKind | null;
  /** True when the terminal row is a bounded sub-step reconstruction. */
  terminal_interpolated?: boolean;
  terminal_interpolation_fraction?: number;
  /** Total airspeed, m/s. */
  speed: number;
  /** Vertical velocity, m/s. */
  vz: number;
  /** Acceleration g-load. */
  g: number;
  /** Dynamic pressure, Pa. */
  q: number;
  /** Thrust, N. */
  thrust: number;
  /** Zero-based active flight configuration. Optional on legacy/mock data. */
  current_stage?: number;
  /** Authored configuration count. Optional on legacy/mock data. */
  num_stages?: number;
  /** Native separation discontinuity marker for this exact sample. */
  stage_separation_event?: boolean;
  /** Pitch angle, deg (0 = horizontal). */
  pitch: number;
  /** Roll angle, deg. */
  roll: number;
  /** Yaw angle, deg. */
  yaw: number;
  /**
   * Source body→launch-NED Hamilton quaternion, scalar-first [w,x,y,z].
   * Preferred by 3D renderers because Euler reconstruction loses a degree of
   * freedom at a vertical launch (pitch=±90°). Optional for legacy/mock data.
   */
  quat_body_to_launch_ned?: GncTraceVec4;
  /** Latitude, deg. */
  lat: number;
  /** Longitude, deg. */
  lon: number;
  /**
   * NED-frame horizontal position from the run, metres (north / east of the
   * launch point). J-AIR.6.3/6.4 — kept so the Simulate review can compute the
   * achieved glide/cruise L/D (horizontal downrange ÷ altitude drop) and the 3D
   * replay can draw the real horizontal trajectory instead of a vertical-only
   * synthetic climb. Optional: the mock generator (and any non-NED source)
   * leaves them undefined, and consumers degrade gracefully (Rule #36 — no
   * fabricated horizontal track).
   */
  north_m?: number;
  east_m?: number;
  // ── J-GNC-LIVE-LAB.CHARTS — forwarded per-sample wire fields ──────
  // The Python `SnapshotOut` carries these on every history sample;
  // pre-CHARTS the mapping silently dropped them, capping the Live
  // Lab's mini-charts at 2D Range/Altitude (Gap A). Each kept
  // optional so non-`mapRunResponse` callers (mock generator,
  // synthetic fixtures, legacy datasets) stay bit-exact (Rule #20).
  /** Mach number (dimensionless). Forwarded from `SnapshotOut.mach`. */
  mach?: number;
  /** Air density (kg/m^3). Forwarded from `SnapshotOut.density`. */
  density?: number;
  /** Static temperature (K). Forwarded from `SnapshotOut.temperature`. */
  temperature?: number;
  /** Local speed of sound (m/s). Forwarded from `SnapshotOut.speed_of_sound`. */
  speed_of_sound?: number;
  /** Propellant mass flow (kg/s). Forwarded from `SnapshotOut.mass_flow`. */
  mass_flow?: number;
  /**
   * Total vehicle mass (kg). Forwarded from `SnapshotOut.mass`. J-CINEMA.MASS-FIX
   * (2026-06-17) — the mapper carried mass_flow but DROPPED the absolute mass, so
   * the 3D HUD fell back to a fixed full-tank default (DEFAULT_DRY + DEFAULT_PROP
   * ⇒ a constant 130 kg + FUEL 100% that did not match the real airframe or burn).
   * Optional: the mock generator / legacy fixtures omit it ⇒ the HUD synthesises
   * a fallback (Rule #36 — no fabricated mass when the source has none).
   */
  mass?: number;
  /** Angle of attack (rad). Forwarded from `SnapshotOut.alpha`. */
  alpha?: number;
  /** Sideslip angle (rad). Forwarded from `SnapshotOut.beta`. */
  beta?: number;
  /** Axial aerodynamic coefficient. Forwarded from `SnapshotOut.CA`. */
  CA?: number;
  /** Normal-force aerodynamic coefficient. Forwarded from `SnapshotOut.CN`. */
  CN?: number;
  /** Pitching-moment aerodynamic coefficient. Forwarded from `SnapshotOut.CM`. */
  CM?: number;
  /** Static/base contribution to CM. */
  CM_static?: number;
  /** Pitch-rate damping contribution to CM. */
  CM_damping?: number;
  /** Control-surface contribution to CM. */
  CM_control?: number;
  /** Authored aero-reference-station to live-CG transfer contribution to CM. */
  CM_reference_transfer?: number;
  /** Wind-axis drag force (N). Forwarded from `SnapshotOut.drag_force_n`. */
  drag_force_n?: number;
  /** Body-frame total force (N). Forwarded from `SnapshotOut.forces_body`. */
  forces_body?: [number, number, number];
  /** Body-frame total moment (N*m). Forwarded from `SnapshotOut.moments_body`. */
  moments_body?: [number, number, number];
  /**
   * Body-frame angular rates (rad/s, [p, q, r] = [roll, pitch, yaw]).
   * Forwarded from `SnapshotOut.omega_body`. The autopilot rate-loop
   * tracks these — operator-facing during tuning to see whether the
   * inner loop is saturated or oscillating (Rule #94 — feedback).
   */
  omega_body?: [number, number, number];
  /**
   * Fin deflections (rad, length matches `RocketPreset.fin_count`).
   * Forwarded from `SnapshotOut.fin_deflections`. Operator sees
   * the actuator's actual command sequence — a control-design knob
   * that previously required a Page 4.2 detour to inspect.
   */
  fin_deflections?: number[];
  /** Raw NED velocity vector (m/s, [vN, vE, vD]). Forwarded from
   *  `SnapshotOut.vel_ned`. The aggregate `speed` field stays as
   *  the scalar magnitude (back-compat); this exposes the components
   *  for per-axis charts (e.g. cruise downrange vs descent rate). */
  vel_ned?: [number, number, number];
  /** Per-fin position-limit saturation flags. */
  fin_pos_saturated?: boolean[];
  /** Per-fin rate-limit saturation flags. */
  fin_rate_saturated?: boolean[];
  /** Aggregate fin saturation flag from the simulator. */
  any_saturated?: boolean;
  /** Propulsion anomaly: motor_on true while thrust is effectively zero. */
  motor_anomaly?: boolean;
  /**
   * Flight phase UI display category — 6 buckets derived from the
   * canonical C++ `FlightPhase` enum via the generated mirror
   * (`flight_phase.generated.ts::FlightPhaseCategory`). Pre-fix this
   * was a 4-value union that lied for most phases (Rule #52 founding
   * defect, D2). The new categories cover the entire 16-value range:
   *
   *   preflight = SafeOnPad / Preflight / Armed
   *   boost     = Launch / PoweredAscent
   *   coast     = Burnout / CoastAscent / NearSpaceAscent /
   *               ExoatmCoast / Midcourse
   *   apogee    = Apogee
   *   terminal  = Terminal / ImpactPrep / Impact / MissionComplete
   *   safe      = SafeMode
   */
  phase: "preflight" | "boost" | "coast" | "apogee" | "terminal" | "safe";
}

export interface TelemetryDataset {
  samples: TelemetrySample[];
  /**
   * Closed-loop GNC observability trace from `RunResponse.gnc_trace`.
   * History samples describe what the vehicle did; this sidecar shows
   * which GNC stage fired and what navigation/guidance/control/allocation
   * commanded at that same tick. `null` means this dataset came from a
   * source without closed-loop trace (mock preview / MCAP legacy import /
   * websocket open-loop path), not an all-zero controller.
   */
  gncTrace?: GncTraceSample[] | null;
  meta: {
    durationSec: number;
    /** Accepted mission-generated reference identity for this exact run. */
    guidanceReferencePackage?: {
      schema: "jih-m13-guidance-reference-package-binding.v1";
      rocketId: string;
      caseId: string;
      artifactSha256: string;
      sourceArtifactSha256?: string;
      missionSolveRequestSha256?: string;
      runtimeAcceptance?: GuidanceReferenceRuntimeAcceptance;
      readyForGuidanceReplay: boolean;
      readyForControlTuningReference: boolean;
      appliedComponents: string[];
      missingComponents: string[];
    } | null;
    // J-FRG-CLOSED-LOOP-BACKEND-PARITY (Phase 3, Rule #73/#89) — execution-
    // derived Fused Reserve identity echoed from the run. null on non-fused
    // runs (Rule #36). Rendered read-only by FrgExecutionCard (Rule #57).
    frgExecution?: FrgExecution | null;
    /**
     * Peak altitude (m), backend full-rate truth (`RunResponse.max_altitude`).
     * Used by the KPI banner + sign-off chain (Rule #51 truth-source). Same
     * value as the scrubber would land on if it could resolve the integration
     * tick rate — but here it's the canonical truth, not a re-derivation.
     */
    apogee_m: number;
    /**
     * Index into `samples` of the largest `samples[].alt` (subsampled history
     * peak). D1-A — this is for the scrubber "Jump to apogee" UX only; it
     * MAY land 1 sample away from the real tick-time peak when
     * `history_min_dt > integration dt`. The KPI banner reads `apogee_m`
     * (truth) so banner and scrubber never disagree on the peak ITSELF.
     */
    apogeeIndex: number;
    /**
     * Peak dynamic pressure (Pa), backend full-rate truth
     * (`RunResponse.peak_q_pa`). D1-B closure (Rule #51) — pre-fix this
     * was the JS subsampled max, which lost 0.05 s boost-coast transients.
     * Now always the C++ tick-rate accumulator so a max-Q breach never
     * silently signs as PASS.
     */
    max_q_pa: number;
    /**
     * Index into `samples` of the largest `samples[].q` (subsampled). D1-A —
     * scrubber UX only. The peak VALUE comes from `max_q_pa` (truth).
     */
    maxQIndex: number;
    /**
     * Peak g-load (|a_body|/g_earth), backend full-rate truth
     * (`RunResponse.peak_lateral_g`). D1-C closure (Rule #51) — pre-fix this
     * was `1 + |dvx/dt|/9.81` (scalar speed derivative) which lost every
     * lateral-only g (a sustained 5 g turn pre-fix read 1 g). Now the C++
     * full-acceleration-vector magnitude on tick rate.
     */
    maxG: number;
    /**
     * J-DIVERGE (root-cause fix) — output-plausibility trust flag mirrored
     * from `RunResponse.reliable`. `false` ⇒ the run failed on a non-physical
     * output (NaN/Inf, q̄ > 10 MPa, or lateral load > 100 g) and `apogee_m` /
     * `max_q_pa` / `maxG` are fabricated numerics — the verdict builder blanks
     * those KPIs to "—" and surfaces an "unreliable result" badge. Optional /
     * `undefined` for mock-preview + legacy fixtures ⇒ treated as reliable.
     */
    reliable?: boolean;
    /** Divergence cause when `reliable === false`: 'non_finite' | 'max_q' |
     *  'lateral_g'. Null/undefined when reliable. */
    unreliableReason?: string | null;
    flight_time_s: number;
    /**
     * J-R7.RULE51.3 — D1-D closure (Rule #51 + Rule #56). Honest end-of-run
     * event from the backend. The Cesium pin in `Page43Map.vue` chooses its
     * icon + label from `impactEvent.kind` instead of always rendering
     * "IMPACT" at the last sample. `null` for mock-preview runs (no real
     * physics behind them, so no honest event to assert — Rule #36).
     */
    impactEvent: ImpactEvent | null;
    /**
     * J-R7.RULE51 D1-E closure — minimum altitude observed across the run
     * (m). Sea-skim regimes (Page 2.9 + Page 3.3 cruise altitude < 0) keep
     * their sign so a chart can detect "the operator authored an
     * under-the-geoid trajectory" and the readout doesn't silently snap to
     * zero (Rule #16 information-preservation).
     */
    minAltitudeM: number;
    // J-R7.FINDING6 (Rule #14 / #16 / Rule #23 reusability) — typical
    // history sample spacing (s), derived from `samples[1].t -
    // samples[0].t` on the wire side (`mapRunResponse`) and matched to
    // `RunRequest.history_min_dt` (`audience: expert`). Stage 4 scrubbers
    // (Page 4.2 + 4.3 + 4.4) read this for `<input type="range" :step>`
    // so the slider snaps to actual sample boundaries instead of the
    // pre-fix hardcoded 0.05 (which silently drifted whenever a run
    // selected a different `history_min_dt`). Mock preview falls back to
    // 0.05 to preserve legacy UX bit-exact (Rule #20).
    dtHistorySec: number;
    // MAJOR-2 (Zarchan Ch.2/Ch.3) — closest-approach miss distance (m).
    // `null` when the run carried no engagement target OR never reached a
    // clean CPA — the UI renders "—", never a fabricated constant (Rule #36).
    // The mock generator leaves it null (no target in a ballistic preview).
    missDistanceM: number | null;
    // Signed vertical (altitude) miss at CPA, +up (Zarchan Ch.3): positive ⇒
    // target above the missile, negative ⇒ below. null when no target /
    // unresolved intercept (mock leaves it null — no target in a preview).
    missVerticalM: number | null;
    /** Analytic closest-approach time from the backend, seconds. */
    timeOfCpaS?: number | null;
    /** Explicit first entry into the authored target radius. */
    targetReached?: boolean;
    timeOfTargetReachS?: number | null;
    rangeAtTargetReachM?: number | null;
    /** WGS84 ellipsoidal heights (HAE). Kept distinct from samples[].alt,
     * which is explicitly height above the launch origin. */
    launchWorldAltitudeM?: number | null;
    endWorldAltitudeM?: number | null;
    targetWorldAltitudeM?: number | null;
    /** Immutable target snapshot consumed by this run. */
    targetSite?: { lat: number; lon: number; alt: number } | null;
    targetPoseNed?: [number, number, number] | null;
    // MAJOR-4 — intercept-accuracy PASS/FAIL (miss <= success radius). null
    // when no engagement target / no acceptance threshold (Rule #36).
    missHit: boolean | null;
    /** Accuracy threshold echoed by the backend. Kept beside `missHit` so
     * operator labels can state the actual criterion instead of saying
     * ambiguous "Hit" (Rules #36/#56/#110). */
    missSuccessRadiusM?: number | null;
    // J-R7.MISSION-TARGET-SIM-REACH — physical-footprint PASS/FAIL (miss <=
    // target_radius_m) + time-on-target PASS/FAIL (achieved ToF <=
    // success_tof_s). null when no target / no threshold (Rule #36).
    missPhysicalHit: boolean | null;
    /** Physical target-footprint radius echoed by the backend. */
    missTargetRadiusM?: number | null;
    missTofMet: boolean | null;
    // R7.PAGE29-REACH (Rule #16 F12) — Stage 2.8 terminal-speed success gate.
    // Achieved terminal speed (‖vel_ned‖ at the final state, m/s) + PASS/FAIL
    // vs the operator's min_terminal_velocity_mps. null when no threshold was
    // requested (mock leaves them null — no success gate in a preview; Rule #36).
    terminalVelocityMps: number | null;
    terminalVelocityMet: boolean | null;
    // J-R7.71 — provenance of `missDistanceM`: 'cpa' (closed-loop closest
    // approach) vs 'ballistic_impact' (open-loop ground-impact-vs-aim CEP).
    // null when no miss was resolved (mock preview / no target).
    missMetricKind:
      | "cpa"
      | "target_entry"
      | "running_min_range"
      | "ballistic_impact"
      | null;
    // J-R7.CH6.7 — whether a 'cpa' miss is an analytic intercept CPA (true) or
    // the running closest-approach fallback when no intercept resolved (false).
    // Lets the KPI label distinguish "CPA (intercept)" vs "closest approach".
    missIntercepted: boolean | null;
    launchSite: { lat: number; lon: number; alt: number };
    impactSite: { lat: number; lon: number; alt: number };
    /**
     * Rule #91 (J-EXPERT-D7.RULE91, 2026-06-05) — F-EXPERT-D7 closure.
     *
     * Indices into `samples[]` of stage-transition events (ignition,
     * burnout, separation, thrust step) detected by
     * `detectStageEvents` in `stageEventDetection.ts`. The downsampler
     * (Plotly chart on Page 4.2, Cesium track on Page 4.3) consumes
     * this via `RequiredSampleIndices.stageEvents` so a multi-stage
     * ZO_n run's stage-2 ignition spike (0 → 80 kN in one tick) lives
     * through the 10 K-cap and renders as a marked discontinuity
     * instead of disappearing into a stride boundary.
     *
     * The mock generator emits one or two events (boost end of the
     * single-stage default profile). Real multi-stage runs populate
     * the full list via `mapRunResponse`.
     *
     * Sorted ascending + deduplicated. Empty array on legacy fixtures.
     */
    stageEventIndices: number[];
    /**
     * J-GNC-FP (plan §5.5/§6.5) — effective-guidance-program summary from
     * `RunResponse.guidance_program_effective`. Lets the run result show the
     * real flight phase separately from the active guidance step. `null` on
     * open-loop / no-guidance runs; optional / absent on mock-preview +
     * legacy fixtures (Rule #36 — no program, no summary).
     */
    guidanceProgramEffective?: GuidanceProgramEffective | null;
    /**
     * J-ENV-MSIS Phase 5E — sealed provenance of the empirical-atmosphere
     * profile the run consumed (`RunResponse.atmosphere_provenance`,
     * forwarded verbatim by `mapRunResponse`). The Live-Lab comparison
     * panel reads it to disclose which climatology each compared curve flew
     * through — when the reference and current provenance differ, the
     * apogee/max-Q deltas partly reflect ATMOSPHERE, not GNC (Rule #36 +
     * #89 coherence). `null` on legacy ISA runs; optional / absent on
     * mock-preview + MCAP legacy fixtures (no provenance, no claim).
     */
    atmosphereProvenance?: AtmosphereProvenanceLite | null;
    /**
     * J-GNC-UI-05 §5.9 — backend-derived subsystem health chain from
     * `RunResponse.subsystem_health`, forwarded verbatim by `mapRunResponse`.
     * `null` / absent on mock-preview + legacy fixtures. Six nodes on real
     * runs; open-loop runs report every node `unavailable` (Rule #36).
     */
    subsystemHealth?: SubsystemHealthReportLite | null;
  };
}

/**
 * J-ENV-MSIS Phase 5E — structural mirror of the subset of
 * `AtmosphereProvenanceReport` (api/sim.ts) the comparison surfaces
 * consume. Declared here (not imported) so `mock-telemetry` stays free of
 * the api module (this file is also loaded by pure-lib unit tests).
 * `sim.spec.ts` Rule #14 parity pins the api-side superset.
 */
export interface AtmosphereProvenanceLite {
  profile_id: string;
  model?: string | null;
  f107?: number | null;
  ap?: number | null;
  sha256?: string | null;
}

/**
 * J-GNC-UI-05 §5.9 — structural mirror of `SubsystemNodeHealth` /
 * `SubsystemHealthReport` (api/sim.ts). Re-declared here (not imported) so
 * `mock-telemetry` stays free of the api module. `sim.spec.ts` Rule #14
 * parity pins the api-side superset.
 */
interface SubsystemNodeHealthLiteBase {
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
  linked_event_id?: string | null;
  inhibited_by?: "navigation" | null;
}

export interface NavigationSubsystemNodeHealthLite extends SubsystemNodeHealthLiteBase {
  subsystem: "navigation";
  navigation_usable: boolean | null;
  navigation_state_valid: boolean | null;
  navigation_failure_reason: number | null;
  navigation_failure_reason_name: string;
  first_invalid_time_s: number | null;
  last_valid_time_s: number | null;
  measurement_time_reference_s: number | null;
  measurement_freshness: NavigationMeasurementFreshnessLite[];
}

export interface NonNavigationSubsystemNodeHealthLite extends SubsystemNodeHealthLiteBase {
  subsystem: "sensors" | "guidance" | "control" | "allocation" | "actuation";
  navigation_state_valid?: boolean | null;
  navigation_failure_reason?: number | null;
}

export type SubsystemNodeHealthLite =
  | NavigationSubsystemNodeHealthLite
  | NonNavigationSubsystemNodeHealthLite;

export interface NavigationMeasurementFreshnessLite {
  sensor: "gps" | "imu" | "baro" | "mag";
  supported: boolean;
  last_accepted_time_s: number | null;
  age_s: number | null;
  last_status: number;
}

export interface SubsystemHealthReportLite {
  source: string;
  nodes: SubsystemNodeHealthLite[];
}

const DEFAULT_LAUNCH = { lat: 28.6082, lon: -80.6041, alt: 5 };

/**
 * Generate a deterministic telemetry dataset.
 * @param dt Sample period (s). 0.05 ≈ 20 Hz.
 * @param seed RNG seed for ε noise realisation.
 */
export function generateMockTelemetry(opts?: {
  dt?: number;
  seed?: number;
  launchSite?: { lat: number; lon: number; alt: number };
}): TelemetryDataset {
  const dt = opts?.dt ?? 0.05;
  const seed = opts?.seed ?? 42;
  const launch = opts?.launchSite ?? DEFAULT_LAUNCH;
  const rand = lcg(seed);

  // Phase boundaries (s).
  const tBoostEnd = 6;
  const tCoastEnd = 30;
  const tApogeeEnd = 36;
  const tEnd = 142;

  const totalSteps = Math.ceil(tEnd / dt);
  const samples: TelemetrySample[] = [];

  // Trajectory ground track — straight east bearing, slight scatter.
  const bearingDeg = 90;
  const bearingRad = (bearingDeg * Math.PI) / 180;

  // J-CINEMA.MASS-FIX (2026-06-17) — the mock preview (the server-offline
  // fallback fired from `startMockRun`'s catch) previously omitted `mass`, so
  // the 3D HUD fell back to a fixed full-tank default — a CONSTANT 130 kg +
  // FUEL 100% that never depleted, regardless of the burn. Deplete the
  // propellant linearly over the boost phase so the mock shows a realistic mass
  // countdown + matching fuel fraction. The dry/propellant split mirrors the
  // HUD fuel defaults (80 kg dry + 50 kg propellant ⇒ 130 kg wet) so the
  // adapter's `fuelFraction` reads a clean 100% → 0% across the burn.
  const MOCK_DRY_MASS_KG = 80;
  const MOCK_PROPELLANT_KG = 50;

  for (let i = 0; i <= totalSteps; i++) {
    const t = i * dt;

    let phase: TelemetrySample["phase"] = "boost";
    if (t > tApogeeEnd) phase = "terminal";
    else if (t > tCoastEnd) phase = "apogee";
    else if (t > tBoostEnd) phase = "coast";

    // Altitude profile — piecewise smooth.
    let alt = launch.alt;
    let vz = 0;
    let g = 1;
    let thrust = 0;
    if (phase === "boost") {
      // Quadratic climb with high accel.
      const tau = t / tBoostEnd;
      alt = launch.alt + 1500 * (tau * tau);
      vz = 500 * tau;
      g = 12 - 4 * tau;
      thrust = 12000;
    } else if (phase === "coast") {
      const tau = (t - tBoostEnd) / (tCoastEnd - tBoostEnd);
      // climb decelerating (gravity drag)
      alt = 1500 + 12500 * tau * (2 - tau);
      vz = 500 * (1 - tau);
      g = 1 - 0.05 * tau;
      thrust = 0;
    } else if (phase === "apogee") {
      const tau = (t - tCoastEnd) / (tApogeeEnd - tCoastEnd);
      alt = 14000 + 200 * Math.sin(tau * Math.PI);
      vz = 50 * (1 - 2 * tau);
      g = 1;
      thrust = 0;
    } else {
      const tau = (t - tApogeeEnd) / (tEnd - tApogeeEnd);
      // Cubic descent: gentle then steepens
      alt = Math.max(0, 14000 * (1 - Math.pow(tau, 1.6)));
      vz = -260 * Math.pow(tau, 0.7);
      g = 1 + 6 * Math.pow(tau, 3); // jolt as it pulls up at terminal
      thrust = 0;
    }

    // Horizontal speed component
    const speed =
      phase === "boost"
        ? 80 + 420 * (t / tBoostEnd)
        : phase === "coast"
          ? 480 - 100 * ((t - tBoostEnd) / (tCoastEnd - tBoostEnd))
          : phase === "apogee"
            ? 380 + 30 * Math.sin(((t - tCoastEnd) / 6) * Math.PI)
            : Math.max(
                40,
                380 + (260 - 380) * ((t - tApogeeEnd) / (tEnd - tApogeeEnd)),
              );

    // Dynamic pressure ≈ 0.5 * ρ(alt) * v²
    const rho = standardDensity(alt);
    const q = 0.5 * rho * speed * speed;

    // Attitude — pitch follows gravity-turn-ish curve
    let pitch = 88;
    if (phase === "boost") pitch = 88 - 18 * (t / tBoostEnd);
    else if (phase === "coast")
      pitch = 70 - 50 * ((t - tBoostEnd) / (tCoastEnd - tBoostEnd));
    else if (phase === "apogee")
      pitch = 20 - 80 * ((t - tCoastEnd) / (tApogeeEnd - tCoastEnd));
    else pitch = -60 + 30 * ((t - tApogeeEnd) / (tEnd - tApogeeEnd));

    const roll = 8 * Math.sin(t * 0.45) * (1 - rand() * 0.05);
    const yaw = bearingDeg + 4 * Math.sin(t * 0.2) + (rand() - 0.5) * 1.5;

    // Ground track — distance proportional to integrated horiz speed.
    const range_m = integrateHorizDistance(
      t,
      tBoostEnd,
      tCoastEnd,
      tApogeeEnd,
      tEnd,
    );
    const { lat, lon } = projectAlongBearing(
      launch.lat,
      launch.lon,
      bearingRad,
      range_m,
    );

    // Propellant remaining = 1 at ignition, draining linearly to 0 at burnout
    // (boost end); constant dry mass thereafter. See the J-CINEMA.MASS-FIX note
    // by the constants above.
    const propRemainingFrac =
      phase === "boost" ? Math.max(0, 1 - t / tBoostEnd) : 0;
    const mass = MOCK_DRY_MASS_KG + MOCK_PROPELLANT_KG * propRemainingFrac;

    samples.push({
      t,
      alt,
      speed,
      vz,
      g,
      q,
      thrust,
      pitch,
      roll,
      yaw,
      lat,
      lon,
      phase,
      mass,
    });
  }

  // Roll-up KPIs. NOTE: this is the MOCK preview path — no C++ backend
  // truth available. The values are subsampled history peaks (same caveat
  // as the pre-J-R7.RULE51 live path). The mock is for visual scaffolding
  // when the server is offline and the operator is browsing the wizard
  // UX; it never enters a sign-off chain (Page45Review's gate checks
  // run source, and the mock toggles `source: 0`). The honest impact
  // event is `null` (no real physics) per Rule #36.
  let apogeeIndex = 0;
  let apogee_m = 0;
  let max_q_pa = 0;
  let maxQIndex = 0;
  let maxG = 0;
  let minAltitudeM = Number.POSITIVE_INFINITY;
  for (let i = 0; i < samples.length; i++) {
    if (samples[i].alt > apogee_m) {
      apogee_m = samples[i].alt;
      apogeeIndex = i;
    }
    if (samples[i].q > max_q_pa) {
      max_q_pa = samples[i].q;
      maxQIndex = i;
    }
    if (samples[i].g > maxG) maxG = samples[i].g;
    if (samples[i].alt < minAltitudeM) minAltitudeM = samples[i].alt;
  }
  if (!Number.isFinite(minAltitudeM)) minAltitudeM = 0;
  const last = samples[samples.length - 1];
  return {
    samples,
    gncTrace: null,
    meta: {
      durationSec: tEnd,
      apogee_m,
      apogeeIndex,
      max_q_pa,
      maxQIndex,
      maxG,
      flight_time_s: tEnd,
      // J-R7.FINDING6 — mock preview always uses dt=0.05 (passed via
      // `opts.dt`), so emit it verbatim. Live runs derive from samples
      // in `mapRunResponse` (`deriveDtHistorySec`).
      dtHistorySec: dt,
      // J-R7.RULE51.3 — mock has no real physics, so no honest end-of-run
      // event can be asserted (Rule #36 — never fabricate). Cesium pin
      // falls back to its `impactEvent == null` branch which shows a
      // grey "preview" marker instead of a misleading red "IMPACT".
      impactEvent: null,
      // J-R7.RULE51 D1-E — sea-skim min altitude (mock never authors
      // negative altitudes so this is always >= 0 here; the live path
      // surfaces real negative dips).
      minAltitudeM,
      // Mock preview has no engagement target → miss is unavailable, not
      // fabricated (Rule #36). Real runs fill this from RunResponse.miss.
      missDistanceM: null,
      terminalVelocityMps: null,
      terminalVelocityMet: null,
      missVerticalM: null,
      missHit: null,
      missSuccessRadiusM: null,
      missPhysicalHit: null,
      missTargetRadiusM: null,
      missTofMet: null,
      missMetricKind: null,
      missIntercepted: null,
      launchSite: launch,
      impactSite: { lat: last.lat, lon: last.lon, alt: 0 },
      // J-EXPERT-D7.RULE91 (2026-06-05) — mock preview is a single-
      // stage profile (boost → coast → apogee → descend). No mid-flight
      // separations or pulse boundaries, so the array stays empty for
      // bit-exact backward compat (Rule #20). Live runs go through
      // `mapRunResponse::detectStageEvents` to populate this from the
      // real snapshot stream's mass + thrust discontinuities.
      stageEventIndices: [],
    },
  };
}

// ── Helpers ──────────────────────────────────────────────────────────────────

/** ISA standard atmosphere density approximation (good to ~30 km). */
function standardDensity(alt_m: number): number {
  if (alt_m < 0) return 1.225;
  if (alt_m < 11_000) {
    return 1.225 * Math.pow(1 - 22.558e-6 * alt_m, 4.2559);
  }
  if (alt_m < 20_000) {
    return 0.36391 * Math.exp(-(alt_m - 11_000) / 6341.6);
  }
  return 0.08803 * Math.exp(-(alt_m - 20_000) / 6750);
}

/** Linear-congruential generator for deterministic noise. */
function lcg(seed: number) {
  let s = seed >>> 0;
  return () => {
    s = (s * 1664525 + 1013904223) >>> 0;
    return s / 0xffffffff;
  };
}

/** Closed-form integral of horizontal speed against the piecewise profile. */
function integrateHorizDistance(
  t: number,
  tBoostEnd: number,
  tCoastEnd: number,
  tApogeeEnd: number,
  tEnd: number,
): number {
  const segs: { until: number; vAt: (tt: number) => number }[] = [
    { until: tBoostEnd, vAt: (tt) => 80 + 420 * (tt / tBoostEnd) },
    {
      until: tCoastEnd,
      vAt: (tt) => 480 - 100 * ((tt - tBoostEnd) / (tCoastEnd - tBoostEnd)),
    },
    {
      until: tApogeeEnd,
      vAt: (tt) => 380 + 30 * Math.sin(((tt - tCoastEnd) / 6) * Math.PI),
    },
    {
      until: tEnd,
      vAt: (tt) =>
        Math.max(
          40,
          380 + (260 - 380) * ((tt - tApogeeEnd) / (tEnd - tApogeeEnd)),
        ),
    },
  ];
  let acc = 0;
  let cur = 0;
  for (const seg of segs) {
    const top = Math.min(t, seg.until);
    if (top <= cur) break;
    // Trapezoidal estimate over segment
    const N = 10;
    const dx = (top - cur) / N;
    let s = 0;
    for (let k = 0; k <= N; k++) {
      const tt = cur + k * dx;
      const w = k === 0 || k === N ? 0.5 : 1;
      s += seg.vAt(tt) * w;
    }
    acc += s * dx;
    cur = top;
    if (top >= t) break;
  }
  return acc;
}

/** Equirectangular projection — fine for ranges < few hundred km. */
function projectAlongBearing(
  lat0: number,
  lon0: number,
  bearingRad: number,
  range_m: number,
): { lat: number; lon: number } {
  const R = 6_371_000;
  const dN = range_m * Math.cos(bearingRad);
  const dE = range_m * Math.sin(bearingRad);
  const dLat = (dN / R) * (180 / Math.PI);
  const dLon = (dE / (R * Math.cos((lat0 * Math.PI) / 180))) * (180 / Math.PI);
  return { lat: lat0 + dLat, lon: lon0 + dLon };
}
