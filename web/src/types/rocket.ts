/**
 * Rocket spec — TypeScript mirror of
 * `web/public/data/rocket_models/<id>/rocket_properties.yaml`, with optional
 * inferred geometry fields the 3D Composer needs.
 *
 * Fields that exist in the actual YAML are required; geometry fields used only
 * for visualization (nose / fins / motor dims) are optional and get populated
 * by `inferGeometry()` when missing — this lets us render real rockets today
 * while the wizard (sub-phase 5b) ships the editor that captures them.
 *
 * Two YAML payload shapes are supported in parallel during the
 * ROCKET_DATA_SSOT_PLAN migration:
 *   • `RocketYamlRaw` — legacy v1 flat schema (~15 fields, no nested groups).
 *   • `RocketYamlV2`  — UniversalSpec v2 (meta + geometry + mass + stages + …).
 * Use `RocketYamlAny` when accepting either; the API parser narrows on the
 * `schema_version` discriminator and reshapes v2 → v1 flat for the legacy
 * `inferGeometry()` path so the 3D Composer keeps working unchanged.
 */

// FinConfig + FinLocation re-exported from the canonical generated module
// (shared/schemas/enums/vehicle.yaml). NoseType remains hand-written
// for now — flagged for J-R3.1.6.3 migration.
import type {
  FinConfig as _FinConfig,
  FinLocation as _FinLocation,
} from './enums/vehicle.generated'
// Rule #18 derived recommended stacks — canonical interfaces live next to the
// stage they feed (Rule #23 reuse, not a loose re-typing). `import type` keeps
// this erased at runtime so there is no module cycle with gnc.ts / mission.ts.
import type {
  FrgCausalControlProfileDraft,
  FrgSaturationDraft,
  RecommendedGnc,
} from './gnc'
import type { RecommendedMission } from './simulationScenario'
import type { StageMassSemantics, WingSetSpec } from './vehicle'
import { LAUNCHER_ARCHETYPES } from './launcherConfig.generated'
import type {
  LauncherArchetype,
  LauncherSelection,
} from './launcherConfig.generated'
export { LAUNCHER_ARCHETYPES }
export type { LauncherArchetype }
export type FinConfig = _FinConfig
export type FinLocation = _FinLocation
export type NoseType =
  | 'ogive'
  | 'conical'
  | 'parabolic'
  | 'haack'
  | 'hemispherical'

/** Raw YAML payload — lossy, dynamic, never trust shapes blindly. */
export interface RocketYamlRaw {
  stage_mass_semantics?: StageMassSemantics
  mass_dry_kg?: number
  propellant_mass_kg?: number
  cg_dry_body_m?: [number, number, number]
  cg_full_body_m?: [number, number, number]
  cg_propellant_body_m?: [number, number, number]
  inertia_dry_kgm2?: [number, number, number]
  inertia_full_kgm2?: [number, number, number]
  ref_diameter_m?: number
  ref_length_m?: number
  ref_area_m2?: number
  nozzle_exit_area_m2?: number
  sea_level_pressure_Pa?: number
  config_type?: FinConfig
  fin_location?: FinLocation
  /** Axial fin/control-surface station measured from the nose tip (metres). */
  fin_location_m?: number
  num_stages?: number
  thrust_multiplier?: number
  CA_multiplier?: number
  /**
   * Structural wall thickness in metres (e.g. ``0.002`` = 2 mm). Optional.
   * When absent, downstream consumers default to 2 mm to preserve the
   * pre-Rule-#16-Gap-#1 bit-exact path. Schema bound: ``[0, 0.05]`` m.
   */
  wall_thickness_m?: number
  /**
   * Optional fixed lifting surface from `geometry.wing_set`. Mirrors
   * `WingSetSpec` so the library-card parser can render catalog-authored
   * wings instead of falling back to family heuristics.
   */
  wing_set?: WingSetSpec | null
}

// ──────────────────────────────────────────────────────────────────────────────
// UniversalSpec v2 — mirror of
// `web/public/data/rocket_models/_schema/universal_spec_v2.json`.
//
// Every field is optional on the TS side because Vue consumers receive the raw
// `yaml.load()` output before the JSON-Schema validator runs. The server-side
// loader (py_glue/m13_py/server/rockets.py) is the authoritative validator;
// the browser only renders / forwards. Keep these definitions narrow enough to
// give callers type hints but loose enough not to crash on partial payloads.
// ──────────────────────────────────────────────────────────────────────────────

export interface RocketSchemaVersion {
  major: number
  minor?: number
}

export interface RocketMetaV2 {
  id?: string
  display_name?: string
  family?: string
  nation?: string
  operator_class?: string
  notes?: string
  /**
   * J-R7.21.19 — Rule #18 Physics-Architecture Coupling. Declared
   * compatibility list of launcher archetypes the rocket may legally
   * launch from. The wizard's `LauncherTypePicker` greys out cards
   * outside this set; the FastAPI run endpoint returns 422 when
   * `launch.launcher_type` is not in this list.
   *
   * Optional for backwards compatibility with v2.0 documents — but
   * the CI gate `tools/check_launcher_applicability.py` blocks merges
   * that omit the field.
   */
  applicable_launcher_types?: LauncherArchetype[]
}

export interface RocketGeometryV2 {
  length_m?: number
  diameter_m?: number
  ref_area_m2?: number
  nose_length_m?: number
  fin_count?: number
  fin_location_m?: number
  fin_config_type?: FinConfig | ''
  fin_location_kind?: FinLocation | ''
  /**
   * Stable identity of one physical fin/control-surface set across flight
   * configurations. Two stage snapshots may deliberately share this id while
   * declaring different `fin_location_kind` values (for example canard on the
   * intact vehicle, tail on the separated warhead).
   */
  fin_set_id?: string
  /**
   * Structural wall thickness in metres. UniversalSpec v2 carries the SI
   * unit (``0.002`` = 2 mm). Schema bound: ``[0, 0.05]`` m.
   */
  wall_thickness_m?: number
  /**
   * Millimetre alias of ``wall_thickness_m``. The loader (``v2ToV1Flat``)
   * prefers ``wall_thickness_m`` when both are present. Schema bound:
   * ``[0, 50]`` mm.
   */
  wall_thickness_mm?: number
  /**
   * Optional fixed lifting surface. Pure snake_case mirror of the vehicle
   * wizard's `WingSetSpec` and the backend Pydantic `WingSetSpec`.
   */
  wing_set?: WingSetSpec | null
}

export interface RocketInertiaTensorV2 {
  Ixx?: number
  Iyy?: number
  Izz?: number
  Ixy?: number
  Ixz?: number
  Iyz?: number
}

export interface RocketMassV2 {
  mass_dry_kg?: number
  mass_propellant_kg?: number
  cg_dry_body_m?: [number, number, number]
  cg_full_body_m?: [number, number, number]
  cg_propellant_body_m?: [number, number, number]
  inertia_dry?: RocketInertiaTensorV2
  inertia_full?: RocketInertiaTensorV2
}

export type RocketPropellantKind =
  | 'solid'
  | 'liquid'
  | 'hybrid'
  | 'turbofan'
  | 'turbojet'
  | 'ramjet'
  | 'scramjet'
  | 'coast'

export interface RocketSolidPropulsionV2 {
  thrust_curve_csv?: string
  burn_time_s?: number
  isp_vacuum_s?: number
  isp_sea_level_s?: number
  nozzle_exit_area_m2?: number
  nozzle_exit_pressure_pa?: number
  nozzle_exit_station_from_nose_m?: number
  grain_geometry?: string
  grain_outer_radius_m?: number
  grain_inner_radius_ratio?: number
}

export interface RocketLiquidPropulsionV2 {
  thrust_curve_csv?: string
  burn_time_s?: number
  chamber_pressure_bar?: number
  of_ratio?: number
  throttle_min_pct?: number
  throttle_max_pct?: number
  thrust_nominal_n?: number
  isp_vacuum_s?: number
  feed_system?: string
  oxidiser?: string
  fuel?: string
  mass_flow_nominal_kgs?: number
}

export interface RocketHybridPropulsionV2 {
  thrust_curve_csv?: string
  burn_time_s?: number
  port_diameter_initial_m?: number
  grain_outer_diameter_m?: number
  grain_length_m?: number
  regression_rate_a?: number
  regression_rate_n?: number
  oxidiser_mass_kg?: number
  oxidiser?: string
  fuel?: string
  thrust_nominal_n?: number
  isp_vacuum_s?: number
}

export interface RocketTurbineAirBreathingPropulsionV2 {
  max_thrust_n: number
  idle_throttle?: number
  tsfc_kg_per_n_s?: number
  lapse_exponent?: number
  ram_coeff_per_mach?: number
  ram_max?: number
}

export interface RocketStageV2 {
  stage_id: string
  propellant: RocketPropellantKind
  /** Complete geometry of the flight configuration represented by this row. */
  geometry?: RocketGeometryV2
  mass?: RocketMassV2
  solid?: RocketSolidPropulsionV2
  liquid?: RocketLiquidPropulsionV2
  hybrid?: RocketHybridPropulsionV2
  turbofan?: RocketTurbineAirBreathingPropulsionV2
  turbojet?: RocketTurbineAirBreathingPropulsionV2
  ramjet?: Record<string, unknown>
  scramjet?: Record<string, unknown>
  separation_device?: {
    enabled: boolean
    thruster_count: number
    force_per_thruster_n: number
    duration_s: number
    axial_cant_deg: number
    ring_station_from_nose_m: number
    ring_radius_m: number
    clocking_offset_deg: number
  }
  // J-R7.11.1 multi-stage Schema v3 — already present in catalog YAML
  // (e.g. ZO_n ships `role: boost` + `separation_mode: cold` per-stage)
  // and accepted by the Python `StageSpec` schema, but the TS interface
  // was missing them so `specToDraft::buildStages` could not forward them
  // to the wizard draft. Rule #31 GAP A closure (Page 1.2 deep inspection
  // 2026-05-24).
  // @req SR-DSN-MULTISTAGE-ROLE-001 SR-DSN-MULTISTAGE-SEPARATION-001
  role?: string
  separation_mode?: string
  notes?: string
}

export interface RocketAeroV2 {
  aero_coeffs_csv?: string
  ca_3d_motor_on_csv?: string
  ca_3d_motor_off_csv?: string
  damping_coeffs_csv?: string
  fin_deflection_csv?: string
  roll_aero_csv?: string
  launcher_support_caa_csv?: string
  spin_stabilized?: boolean
  enable_high_mach_corrections?: boolean
  hypersonic_corrections?: boolean
  reference_diameter_m?: number
  damping_units?: 'per_radian' | 'per_degree'
  ca_angle_policy?: 'total_angle' | 'pitch_plane_alpha'
  /**
   * Temporary CP-station shift used only while authoring a reference
   * trajectory with the zero-actuator open plant. It is not applied to
   * ordinary simulation runs or folded into the nominal moment station.
   */
  reference_authoring_cp_shift_m?: number
  sideslip_angle_policy?: 'three_dimensional_velocity' | 'axial_yaw_plane'
  notes?: string
}

export type RocketLaunchMode =
  | 'ground'
  | 'air'
  | 'ship'
  | 'submarine'
  | 'shoulder'

/**
 * J-R7.21.14 — canonical 10-archetype launcher enum. Mirrors the
 * `LAUNCHER_ARCHETYPES` tuple in
 * `tools/migrate_universal_spec_v2_to_v2_1_launcher.py` and the
 * `launch.launcher_type` enum in
 * `shared/schemas/universal_spec_v2_1_launcher.json`. Order = the C++
 * `JIHAD_REGISTER_LAUNCHER` registration order = the wizard's
 * `LauncherTypePicker` card order (J-R7.21.15).
 */
export interface RocketLaunchV2Base {
  mode?: RocketLaunchMode
  altitude_m?: number
  carrier_speed_mps?: number
  carrier_mach?: number
  carrier_heading_deg?: number
  carrier_pitch_deg?: number
  rail_elevation_deg?: number
  rail_azimuth_deg?: number
  ship_roll_deg?: number
  ship_pitch_deg?: number
  latitude_deg?: number
  longitude_deg?: number
  geodetic_altitude_m?: number
}

/**
 * Rule #115 — the launcher discriminator and its per-archetype payload are
 * one compile-time state. The generated union is mirrored from the strict
 * Pydantic companions; a config bag cannot exist without its matching type.
 */
export type RocketLaunchV2 = RocketLaunchV2Base & LauncherSelection

export type RocketSeekerKind =
  | 'none'
  | 'ir'
  | 'rf_active'
  | 'rf_semiactive'
  | 'rf_passive'
  | 'laser_semiactive'
  | 'laser_beamrider'
  | 'optical'
  | 'multispectral'
  | 'tercom_dsmac'

export interface RocketSeekerV2 {
  kind?: RocketSeekerKind
  fov_half_angle_deg?: number
  lock_range_m?: number
  snr_threshold?: number
  bearing_noise_rad?: number
  range_rate_noise_mps?: number
  mode?: string
  notes?: string
}

export interface RocketCapabilitiesV2 {
  guidance?: string[]
  control?: string[]
  navigation?: string[]
  allocation?: string[]
}

export interface RocketEnvelopeV2 {
  range_min_km?: number
  range_max_km?: number
  speed_max_mach?: number
  typical_engagement_km?: number
  typical_target_g?: number
  apogee_max_km?: number
  apogee_typical_km?: number
  range_typical_km?: number
  burn_time_s?: number
  cep_m?: number
  reference_source?: string
}

export interface RocketValidationV2 {
  reference_cep_m?: number
  reference_cep_range_km?: number
  reference_source?: string
  reference_confidence?: string
}

export interface RocketProvenanceV2 {
  source?: string
  aero_data_provided?: boolean
  thrust_curve_provided?: boolean
  last_modified_iso?: string
  notes?: string
}

export interface RocketMissionEnvelopeV2 {
  derived?: boolean
  derived_at?: string
  derived_by?: string
  algorithm_version?: number
  status?: string
  family?: string
  allowed_regimes?: string[]
  launch_modes?: string[]
  thrust_to_weight?: number
  max_range_m?: number
  range_limit_kind?: 'empirical_sweep_benchmark' | 'validated_upper_bound'
  range_basis?: string
  optimal_range_loft_deg?: number
  max_altitude_m?: number
  ballistic_tof_s?: number
  /** J-ENV-MSIS Phase 5F — climatology column the envelope was measured through. */
  atmosphere_profile_id?: string
  air_launch?: boolean
  air_launch_regime?: string
  air_launch_guidance?: string
  release_altitude_m?: number
  release_speed_mps?: number
  note?: string
  control_gain_table?: Record<string, unknown>
  derived_from?: string[]
}

export interface RocketStabilityV2 {
  derived?: boolean
  derived_at?: string
  derived_by?: string
  derived_from?: string[]
  method?: 'aero_coefficient_slopes'
  source?: 'catalog_aero'
  aero_coeffs_csv?: string
  moment_reference_semantics?: 'fixed_reference_station'
  moment_reference_point_m?: number
  mach_min?: number
  mach_max?: number
  critical_mach?: number
  critical_loading?: 'full' | 'dry'
  cn_alpha_per_rad?: number
  cm_alpha_reference_per_rad?: number
  x_cp_m_from_nose?: number
  x_cg_full_m_from_nose?: number
  x_cg_dry_m_from_nose?: number
  static_margin_full_calibers?: number
  static_margin_dry_calibers?: number
  static_margin_calibers?: number
  classification?: string
  response_type?: string
  algorithm_version?: number
  notes?: string
}

/**
 * J-FRG (Fused Reserve GNC) — one gain channel authored in the catalog. Either
 * a plain number (sugar for k/q̄) or a rational num(q̄)/den(q̄) (coeffs ascending
 * power). Mirrors `universal_spec_v2.json::FrgQRational` + the union in
 * `FrgPhaseGains` (Rule #14). den omitted ⇒ [1] (pure polynomial, no q divide).
 */
export interface FrgRationalV2 {
  num: number[]
  den?: number[]
}
export type FrgGainV2 = number | FrgRationalV2

/** J-FRG — one phase page: form + the four three-loop channels + q floor. */
export interface FrgPhaseGainsV2 {
  form?: 'none' | 'q_norm_scalar' | 'q_rational'
  k_att?: FrgGainV2
  k_rate?: FrgGainV2
  k_int?: FrgGainV2
  k_roll?: FrgGainV2
  q_floor_pa?: number
}

/**
 * J-FRG — the per-phase Fused Reserve gain schedule (catalog block
 * `frg_gain_schedule`). Consumed by the fused-reserve core only; the primary
 * separated path ignores it. Mirrors `universal_spec_v2.json::frg_gain_schedule`.
 */
export interface FrgGainScheduleV2 {
  authored_by?: string
  notes?: string
  phases?: Record<string, FrgPhaseGainsV2>
}

/**
 * UniversalSpec v2 YAML payload — the SSOT shape under
 * `web/public/data/rocket_models/<id>/rocket_properties.yaml`.
 *
 * The discriminating field is `schema_version.major === 2`; loaders should
 * narrow on its presence before trusting the nested groups.
 */
export interface RocketYamlV2 {
  schema_version?: RocketSchemaVersion
  stage_mass_semantics?: StageMassSemantics
  meta?: RocketMetaV2
  geometry?: RocketGeometryV2
  mass?: RocketMassV2
  stages?: RocketStageV2[]
  aero?: RocketAeroV2
  launch?: RocketLaunchV2
  seekers?: RocketSeekerV2[]
  capabilities?: RocketCapabilitiesV2
  envelope?: RocketEnvelopeV2
  validation?: RocketValidationV2
  provenance?: RocketProvenanceV2
  mission_envelope?: RocketMissionEnvelopeV2
  stability?: RocketStabilityV2
  /**
   * J-FRG (Fused Reserve GNC) — per-phase gain schedule for the opt-in merged
   * v4-clone core. Read by the fused-reserve UI card; the primary path ignores
   * it. Mirrors `universal_spec_v2.json::frg_gain_schedule`.
   */
  frg_gain_schedule?: FrgGainScheduleV2
  /** Generic FRG vehicle-control policy; mission tables are forbidden here. */
  frg_control_profile?: FrgCausalControlProfileDraft
  /** Runtime terminal law source block; other guidance sub-blocks stay opaque. */
  frg_guidance?: {
    terminal?: import('./gnc').FrgTerminalDraft
    saturation?: FrgSaturationDraft
    [key: string]: unknown
  }
  actuators?: unknown[]
  rcs?: Record<string, unknown>
  /**
   * J-GNC.2.x (schema v2.2) — Rule #18 derived recommended GNC stack. Carried
   * verbatim from the catalog YAML; `gncSpecToDraft` maps it onto the four
   * Stage 3 stack sections. Mirrors `universal_spec_v2.json::recommended_gnc`.
   * Added in J-R7.RULE64.JSON to close the schema↔TS parity drift (the field
   * was previously only reachable through the parallel `propertiesById` typing).
   */
  recommended_gnc?: RecommendedGnc
  /**
   * J-MIS.2.x (schema v2.3) — Rule #18 derived recommended mission profile.
   * Carried verbatim from the catalog YAML; `missionSpecToDraft` maps it onto
   * the Stage 2 draft sections. Mirrors
   * `universal_spec_v2.json::recommended_mission`. Added in J-R7.RULE64.JSON.
   */
  recommended_mission?: RecommendedMission
}

/** Union accepted by the API parser — narrows on `schema_version`. */
export type RocketYamlAny = RocketYamlRaw | RocketYamlV2

/** True when `obj` carries the v2 schema discriminator. */
export function isRocketYamlV2(obj: unknown): obj is RocketYamlV2 {
  if (!obj || typeof obj !== 'object') return false
  const sv = (obj as { schema_version?: unknown }).schema_version
  if (!sv || typeof sv !== 'object') return false
  const major = (sv as { major?: unknown }).major
  return typeof major === 'number' && major >= 2
}

/** Validated, fully-defaulted spec consumed by the 3D Composer. */
export interface RocketSpec {
  // ── Identity ──
  id: string
  name: string

  // ── Mass / inertia ──
  mass_dry_kg: number
  propellant_mass_kg: number
  cg_dry_body_m: [number, number, number]
  cg_full_body_m?: [number, number, number]
  cg_propellant_body_m: [number, number, number]
  inertia_dry_kgm2: [number, number, number]
  inertia_full_kgm2: [number, number, number]

  // ── Reference dimensions ──
  ref_diameter_m: number
  ref_length_m: number
  ref_area_m2: number
  nozzle_exit_area_m2: number
  /**
   * Structural wall thickness in metres. Populated by the loader from the
   * catalog YAML (``geometry.wall_thickness_m`` in v2, ``wall_thickness_m``
   * at the root of v1) and consumed by ``specToDraft.ts`` so cloning a
   * 3 mm-wall catalog rocket produces a
   * 3 mm-wall wizard draft instead of silently snapping to the 2 mm
   * default. Bit-exact legacy fallback: ``0.002`` (2 mm) when the YAML
   * omits the field. Closes Rule #16 + Rule #14 Gap #1.
   */
  wall_thickness_m: number

  // ── Configuration ──
  config_type: FinConfig
  fin_location: FinLocation
  num_stages: number
  /** Materialized by the loader; optional only for pre-contract fixtures. */
  stage_mass_semantics?: StageMassSemantics
  /** Exact authored fixed lifting surface from catalog geometry. */
  wing_set?: WingSetSpec | null

  // ── Geometry (inferred when absent in YAML) ──
  nose: NoseSpec
  body: BodySpec
  tailFins: FinSet | null
  canardFins: FinSet | null
  /**
   * Optional mid-body fins (Javelin-style wings — pop-out wings at ~55% body
   * length). Most rockets leave this null. Currently used by `Qabthah1`.
   */
  midBodyFins: FinSet | null
  motor: MotorSpec

  /**
   * Optional escape hatch carrying the full UniversalSpec v2 payload when the
   * underlying YAML used the v2 schema. Lets richer panels (e.g. the Stage 4
   * AeroReportPanel or future fleet detail cards) read `meta.display_name`,
   * `envelope.cep_m`, `capabilities.*`, etc. without re-fetching the YAML.
   *
   * `undefined` for legacy v1-flat YAMLs (backward compat with older specs).
   */
  _v2?: RocketYamlV2

  /**
   * J-R7.11.3 Phase D — Per-stage geometry for multi-stage visualisation.
   *
   * When present and `length >= 2`, `buildRocket` renders one cylinder
   * per entry stacked nose-to-tail, with an interstage ring between
   * each pair. When `undefined` or length-1, the builder falls back to
   * the single-body layout (`spec.body` + `spec.motor`) — bit-exact
   * with the pre-J-R7.11.3 behaviour.
   *
   * Populated from two paths:
   *   1. Catalog YAML (`_v2.stages[].geometry`) via `v2ToV1Flat` when
   *      per-stage dimensions are explicit (Gehad-family rockets with
   *      ``stages/<id>/`` umbrellas).
   *   2. Wizard draft via `vehicleDraftToSpec` — heuristic split of
   *      `frame.length_m` across `draft.stages.length` so a two-stage
   *      wizard draft renders as two segments live.
   *
   * Coordinate convention: stages are listed in **launch order**
   * (booster first, terminal last). The builder stacks them with the
   * booster at the tail end (-Y) and the upper stages climbing toward
   * the nose tip (+Y). The interstage ring sits between consecutive
   * stages and uses the accent material so the operator can see where
   * separation events fire.
   *
   * `nose` (top of the stack) and `motor` (booster's bell) on the
   * parent `RocketSpec` are still used for the nose cone (rendered
   * above the top stage) and the booster nozzle (rendered below the
   * bottom stage). Mid-stack stages get their own optional `motor`
   * blob; when absent the renderer draws only the cylinder + ring,
   * no per-stage nozzle.
   *
   * @req SR-DSN-MULTISTAGE-3D-001
   */
  stage_geometries?: StageGeometrySpec[]
}

/**
 * J-R7.11.3 Phase D — One physical segment in a stacked multi-stage
 * 3D model. Used by `RocketSpec.stage_geometries[]`.
 */
export interface StageGeometrySpec {
  /** Operator label ("Booster" / "Sustainer" / catalog stage_id). */
  name: string
  /** Stage cylinder length (m). */
  length_m: number
  /**
   * Stage cylinder radius (m). Most stages share the parent rocket's
   * diameter; carrying it per-stage lets future Phase D follow-ups
   * render diameter steps (e.g. ZO_n warhead 100 mm vs booster
   * 600 mm). When equal to the rocket-level `spec.body.radius_m` the
   * builder skips the interstage adapter cone.
   */
  radius_m: number
  /** Stable physical fin-set identity carried for preview deduplication. */
  fin_set_id?: string | null
  /** Aerodynamic classification in this represented configuration. */
  fin_location_kind?: FinLocation | null
  /**
   * Optional per-stage motor (overrides the rocket-level `motor` for
   * this stage's nozzle). When `null` / omitted the stage renders
   * cylinder-only (no per-stage nozzle); the rocket-level `motor`
   * still draws the booster's bell at the bottom of the stack.
   */
  motor?: MotorSpec | null
  /** Per-stage tail fins (rendered at the tail end of this stage cylinder). */
  fins?: FinSet | null
  /** Per-stage canard fins (rendered near the nose end of this stage). */
  canardFins?: FinSet | null
}

export interface NoseSpec {
  type: NoseType
  length_m: number
  base_radius_m: number
}

export interface BodySpec {
  /** Total cylindrical body length (excluding nose). */
  length_m: number
  radius_m: number
}

export interface FinSet {
  count: number // 3 or 4 typically
  root_chord_m: number
  tip_chord_m: number
  span_m: number // semi-span from body surface
  sweep_deg: number // leading-edge sweep
  thickness_m: number
  /**
   * X-position from the tail end of the body (0 = aligned with tail).
   * For canards this is large (close to nose).
   */
  position_from_tail_m: number
  /**
   * Roll offset for the first fin: 0 for "+" config (top-bottom-left-right),
   * Math.PI/4 for "X" config.
   */
  roll_phase_rad: number
}

export interface MotorSpec {
  /** Length of the visible motor case (a sub-section of the body). */
  case_length_m: number
  /** Radius of the motor case (≤ body radius — slight inset). */
  case_radius_m: number
  /** Nozzle exit radius derived from `nozzle_exit_area_m2`. */
  exit_radius_m: number
  /** Nozzle throat radius (visual only — 0.5 × exit by default). */
  throat_radius_m: number
  /** Nozzle flare length. */
  length_m: number
}
