// @req SR-UX-050
import axios from 'axios'
import yaml from 'js-yaml'
import type {
  FinSet,
  RocketInertiaTensorV2,
  RocketSpec,
  RocketYamlAny,
  RocketYamlRaw,
  RocketYamlV2,
} from '@/types/rocket'
import type { WingSetSpec } from '@/types/vehicle'
import { isRocketYamlV2 } from '@/types/rocket'
import type {
  FrgCausalControlProfileDraft,
  FrgSaturationDraft,
  FrgStageMachineDraft,
  FrgTerminalDraft,
  RecommendedGnc,
} from '@/types/gnc'
import type { RecommendedMission } from '@/types/simulationScenario'
import { isQabthahFamily } from '@/composers/buildRocket'
import { wingSetToMidBodyFins } from '@/composers/wingSetToFinSet'
import { defaultCanardFinSet } from '@/composers/defaultFinGeometry'
import { api } from './client'

// ──────────────────────────────────────────────────────────────────────────────
// Phase 11.4.3 — server-side `/api/rockets/*` bindings.
//
// These functions are the **canonical** path for any new code that needs
// rocket data; the legacy ``fetchRocketManifest`` / ``fetchRocketSpec`` block
// below stays alive only until the J-11.4.5 wizard cleanup wires the existing
// pages onto ``useRocketStore``. Do **not** add new client-side YAML parsers.
// ──────────────────────────────────────────────────────────────────────────────

export type RocketKind = 'single_stage' | 'multi_stage'

export interface RocketSummary {
  id: string
  display_name: string
  kind: RocketKind
  stages: string[]
  mass_dry_kg: number
  length_m: number
}

export interface MassProperties {
  mass_dry_kg: number
  mass_propellant_kg: number
  cg_x_m: number
  inertia_dry: [number, number, number]
  inertia_full: [number, number, number]
}

export interface Dimensions {
  length_m: number
  diameter_m: number
  nose_length_m: number | null
  fin_count: number | null
}

/**
 * J-FRG — one Fused Reserve GNC gain channel as a rational num(q̄)/den(q̄),
 * coefficients ASCENDING power. A scalar `k` normalizes to num=[k], den=[0,1]
 * (= k/q̄). Mirrors the Python `FrgGainSpec` (Rule #14).
 */
export interface FrgGainRational {
  num: number[]
  den: number[]
}

export interface RocketProperties {
  id: string
  display_name: string
  mass: MassProperties
  dimensions: Dimensions
  aero_table_path: string | null
  /**
   * Catalog seed for the temporary CP-station shift used only by the
   * zero-actuator open-plant reference-trajectory authoring pass.
   */
  reference_authoring_cp_shift_m?: number
  notes: string | null
  /**
   * J-R7.21.19 — Rule #18 Physics-Architecture Coupling. Declared
   * compatibility list of launcher archetypes the rocket may legally
   * launch from. Optional for backwards compatibility with legacy
   * pre-migration rockets; the FastAPI server returns `[]` rather than
   * 500 when the field is absent in the catalog YAML.
   */
  applicable_launcher_types?: string[]
  /**
   * Rule #18 — aerodynamic-table static-margin envelope, written by
   * tools/compute_rocket_stability.py. Drives the
   * Stage 3.3/3.4 controller/guidance physics-compatibility filter. Optional
   * for legacy rockets whose YAML predates the derivation.
   */
  stability?: {
    derived: boolean
    derived_by: string | null
    method: 'aero_coefficient_slopes' | null
    source: 'catalog_aero' | null
    aero_coeffs_csv: string | null
    moment_reference_semantics: 'fixed_reference_station' | null
    moment_reference_point_m: number | null
    mach_min: number | null
    mach_max: number | null
    critical_mach: number | null
    critical_loading: 'full' | 'dry' | null
    cn_alpha_per_rad: number | null
    cm_alpha_reference_per_rad: number | null
    x_cp_m_from_nose: number | null
    x_cg_full_m_from_nose: number | null
    x_cg_dry_m_from_nose: number | null
    static_margin_full_calibers: number | null
    static_margin_dry_calibers: number | null
    static_margin_calibers: number | null
    classification: 'stable' | 'marginal' | 'unstable' | null
    response_type: 'minimum_phase' | 'non_minimum_phase' | null
  } | null
  /**
   * J-FRG — Fused Reserve GNC per-phase gain schedule (from the catalog
   * `frg_gain_schedule`). Consumed by the fused-reserve run path; exposed so
   * the wizard can show + tune the per-phase three-loop gains and their
   * q-division forms (Rule #113 catalog→UI reach). Each gain is normalized to
   * a rational num(q̄)/den(q̄) (ascending power) — a scalar `k` arrives as
   * num=[k], den=[0,1] (= k/q̄). Mirrors the Python `FrgGainScheduleSpec`
   * (Rule #14 — snake_case verbatim). null ⇒ no fused-reserve schedule.
   */
  frg_gain_schedule?: {
    authored_by: string | null
    notes: string | null
    phases: Record<
      string,
      {
        form: 'none' | 'q_norm_scalar' | 'q_rational' | string
        k_att: FrgGainRational | null
        k_rate: FrgGainRational | null
        k_int: FrgGainRational | null
        k_roll: FrgGainRational | null
        q_floor_pa: number
      }
    >
  } | null
  /** Typed causal FRG policy exposed from the selected rocket catalog. */
  frg_control_profile?: FrgCausalControlProfileDraft | null
  /** Typed projection of catalog frg_guidance.terminal for operator truth. */
  frg_terminal_guidance?: FrgTerminalDraft | null
  /**
   * Typed projection of catalog frg_guidance.stage_machine — the thresholds
   * that decide WHEN Boost1/Boost2/midcourse end, so they are authorable
   * beside the per-phase pages they gate.
   */
  frg_stage_machine?: FrgStageMachineDraft | null
  /** Effective per-phase limits returned from the backend's runtime source. */
  frg_saturation?: FrgSaturationDraft | null
  /**
   * WING_LIFTING_SURFACE_MODELING_PLAN.md — optional fixed lifting surface
   * (a WING) from the catalog `geometry.wing_set`. Lets the wizard show /
   * preload a cloned rocket's wing. Pure snake_case, mirrors the Python
   * `WingSetSpec` + the TS `WingSetSpec` in `@/types/vehicle` (Rule #14).
   */
  wing_set?: WingSetSpec | null
  /**
   * J-AIR.6 — derived mission envelope (empirical reach + air-launch regime,
   * written by tools/compute_rocket_mission_envelope.py). Drives the Stage-2
   * mission-type filter (J-AIR.6.1) + the air-launch envelope display
   * (J-AIR.6.2). Optional for legacy rockets without a derived block; each
   * scalar is null when the tool could not measure it (Rule #38). Mirrors the
   * Python `MissionEnvelopeSpec` (Rule #14 — snake_case verbatim).
   */
  mission_envelope?: {
    status: string | null
    allowed_regimes: string[]
    launch_modes: string[]
    air_launch_regime: string | null
    air_launch_guidance: string | null
    max_range_m: number | null
    /** Only validated_upper_bound may drive an in/out or strict verdict. */
    range_limit_kind?:
      | 'empirical_sweep_benchmark'
      | 'validated_upper_bound'
      | null
    range_basis?: string | null
    max_altitude_m: number | null
    release_altitude_m: number | null
    release_speed_mps: number | null
    thrust_to_weight: number | null
    /**
     * J-ENV-MSIS Phase 5F — the empirical-atmosphere climatology the
     * envelope was measured through (Rule #88 disclosure). null / absent on
     * pre-algorithm-v2 blocks (measured under the legacy ISA table).
     */
    atmosphere_profile_id?: string | null
  } | null
  /**
   * J-ATH — best-effort propulsion-kind tag for the autothrottle gating
   * (Rule #18). Air-breathing (turbofan/turbojet/ramjet/scramjet) ⇒ speed-hold
   * applies; rocket (solid/liquid/hybrid) ⇒ greyed out. Catalog fallback; the
   * DRAFT composer is the primary gate. Mirror of `rockets.py::propulsion_type`.
   */
  propulsion_type?: string | null
  /**
   * J-LAUNCH-ELEVATION-UNIFY (2026-06-12) — surfaces the catalog's
   * `recommended_mission.launch` block (mode + elevation + azimuth +
   * launcher_type) so the wizard can seed Page 2.3 with the rocket's
   * verified loft instead of falling back to the family default when
   * the operator opens a locked catalog reference. Optional: rockets
   * without a derived `recommended_mission` block omit it entirely
   * (Rule #36 honest absence). Mirrors the Python `RecommendedMission`
   * model in `m13_py.server.rockets` (Rule #14 schema parity).
   */
  recommended_mission?: {
    launch?: {
      mode: string
      elevation_deg: number
      azimuth_deg: number
      aiming_azimuth_offset_deg?: number | null
      launcher_type?: string | null
    } | null
  } | null
}

export interface ThrustCurvePoint {
  t_s: number
  thrust_n: number
  mdot_kg_s: number
}

export interface ThrustCurve {
  id: string
  stage: string
  points: ThrustCurvePoint[]
  burn_time_s: number
  peak_thrust_n: number
  total_impulse_n_s: number
}

/** Full rocket catalog (one entry per discovered rocket directory). */
export async function fetchRockets(): Promise<RocketSummary[]> {
  const res = await api.get<RocketSummary[]>('/rockets')
  return res.data
}

/** Single rocket summary or 404. */
export async function fetchRocket(id: string): Promise<RocketSummary> {
  const res = await api.get<RocketSummary>(`/rockets/${encodeURIComponent(id)}`)
  return res.data
}

/** Full mass + dimensions block for the rocket's booster stage. */
export async function fetchRocketProperties(
  id: string,
): Promise<RocketProperties> {
  const res = await api.get<RocketProperties>(
    `/rockets/${encodeURIComponent(id)}/properties`,
  )
  return res.data
}

/**
 * Thrust curve for one stage. Defaults to the booster (``main`` for
 * single-stage, ``stage1`` for multi-stage) when ``stage`` is omitted.
 */
export async function fetchThrustCurve(
  id: string,
  stage?: string,
): Promise<ThrustCurve> {
  const res = await api.get<ThrustCurve>(
    `/rockets/${encodeURIComponent(id)}/thrust-curve`,
    { params: stage ? { stage } : undefined },
  )
  return res.data
}

// ──────────────────────────────────────────────────────────────────────────
// J-CINEMA.1.1-AERO-C (2026-06-05) — Catalog WASM aero config endpoint.
//
// Rule #14 cross-language schema parity with `py_glue/m13_py/server/
// rockets.py::WasmAeroConfig + WasmAeroGrid + WasmInertiaTensor`. The TS
// shape MUST stay byte-identical to the Pydantic models (same field
// names, same nesting) — the wire-level pytest in
// `py_glue/tests/test_rockets_wasm_aero_config.py` will hard-fail if
// they drift.
//
// Consumed by `web/src/views/stage4/Page44Cinema.vue` (via the Cinema's
// vehicle watcher) to fetch the catalog-truth aero grid + reference areas
// + inertia tensor for a SAVED vehicle so the in-browser WASM Simulator
// runs against the SAME data the REST `/api/runs` path consumes
// (Rule #51 KPI truth source + Rule #85 visual-physics coupling
// `spec_in_constructor` + `aero_in_constructor` mechanisms).
//
// Unsaved drafts skip this fetch — Cinema stays on the J-CINEMA.1.2
// scalar-only path (Option د) with the Rule #85 advisory banner visible.
// ──────────────────────────────────────────────────────────────────────────

/** Mach × alpha aero coefficient grid (server-side ``WasmAeroGrid``). */
export interface WasmAeroGrid {
  /** Mach numbers, strictly increasing. */
  mach_axis: number[]
  /** Angle-of-attack samples in degrees. */
  alpha_axis_deg: number[]
  /** Axial-force coefficient grid, row-major Mach-major. */
  ca_grid: number[]
  /** Normal-force coefficient grid, row-major Mach-major. */
  cn_grid: number[]
  /** Pitching-moment coefficient grid, row-major Mach-major. */
  cm_grid: number[]
  /** Provenance — always 'catalog_csv' (Rule #13: server refuses synthetic). */
  source: 'catalog_csv'
}

/** Body-frame inertia tensor + axial CG (server-side ``WasmInertiaTensor``). */
export interface WasmInertiaTensor {
  ixx_full_kg_m2: number
  iyy_full_kg_m2: number
  izz_full_kg_m2: number
  ixx_empty_kg_m2: number
  iyy_empty_kg_m2: number
  izz_empty_kg_m2: number
  xcg_full_m: number
  xcg_empty_m: number
}

/** Full WASM aero config bundle (server-side ``WasmAeroConfig``). */
export interface WasmAeroConfig {
  rocket_id: string
  display_name: string
  aero: WasmAeroGrid
  /** Reference area S_ref = π·D²/4. */
  s_ref_m2: number
  /** Reference length L_ref = D_body (caliber convention). */
  l_ref_m: number
  /** Body main diameter. */
  d_body_m: number
  mass_dry_kg: number
  mass_propellant_kg: number
  burn_time_s: number
  inertia: WasmInertiaTensor
}

/**
 * J-CINEMA.1.1-AERO-C — Fetch the catalog-truth WASM aero config for the
 * given rocket. The Cinema page passes this to the WASM
 * `createSimulatorFromSpecAndAero` so the in-browser Simulator runs
 * against the same aero CSV the REST `/api/runs` path uses (Rule #51 +
 * Rule #85).
 *
 * Server can fail with:
 *   * 404 — unknown rocket id
 *   * 422 — catalog aero_coeffs.csv missing or malformed (Rule #13 — no
 *           silent synthetic fall-back)
 *   * 503 — runtime catalog integrity check failed (Rule #92 — tampered
 *           catalog between CI and runtime)
 *
 * The Cinema page handles all three by falling back to the scalar-only
 * Option (د) path and showing the appropriate Rule #85 banner state.
 */
export async function fetchWasmAeroConfig(id: string): Promise<WasmAeroConfig> {
  const res = await api.get<WasmAeroConfig>(
    `/rockets/${encodeURIComponent(id)}/wasm-aero-config`,
  )
  return res.data
}

/**
 * Convert the server-side snake_case `WasmAeroConfig` into the camelCase
 * `WasmAeroOverrides` shape the WASM Embind value-object expects. Kept
 * in this module so the wire shape stays internal to the API client.
 */
export function wasmAeroConfigToOverrides(cfg: WasmAeroConfig): {
  machAxis: number[]
  alphaAxisDeg: number[]
  caGrid: number[]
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
} {
  return {
    machAxis: cfg.aero.mach_axis,
    alphaAxisDeg: cfg.aero.alpha_axis_deg,
    caGrid: cfg.aero.ca_grid,
    cnGrid: cfg.aero.cn_grid,
    cmGrid: cfg.aero.cm_grid,
    sRefM2: cfg.s_ref_m2,
    lRefM: cfg.l_ref_m,
    dBodyM: cfg.d_body_m,
    ixxFullKgM2: cfg.inertia.ixx_full_kg_m2,
    iyyFullKgM2: cfg.inertia.iyy_full_kg_m2,
    izzFullKgM2: cfg.inertia.izz_full_kg_m2,
    ixxEmptyKgM2: cfg.inertia.ixx_empty_kg_m2,
    iyyEmptyKgM2: cfg.inertia.iyy_empty_kg_m2,
    izzEmptyKgM2: cfg.inertia.izz_empty_kg_m2,
    xcgFullM: cfg.inertia.xcg_full_m,
    xcgEmptyM: cfg.inertia.xcg_empty_m,
  }
}

// ──────────────────────────────────────────────────────────────────────────
// J-AERO-UI-VISIBILITY (2026-06-03) — Catalog aero data pre-flight status.
//
// Rule #14 cross-language schema parity with `py_glue/m13_py/server/rockets.py
// ::CatalogCsvStatus + AeroStatus`. The TS shape MUST stay byte-identical to
// the Pydantic models (same field names, same enum values) — the wire-level
// pytest in `py_glue/tests/test_aero_status_endpoint.py` will hard-fail if
// they drift.
//
// Consumed by `web/src/views/stage1/CatalogDataStatusPanel.vue` (the new
// Page 1.7 banner that closes the Rule #36 + Rule #16 gap: pre-fix the
// operator had no UI affordance for "the catalog CSV is loaded and ready"
// before pressing Run — only the post-run AeroReportPanel surfaced it).
// ──────────────────────────────────────────────────────────────────────────

/** Per-CSV pre-flight load state row. Mirror of Pydantic `CatalogCsvStatus`. */
export interface CatalogCsvStatus {
  /** Which catalog CSV family this row describes. */
  kind:
    | 'aero_coeffs'
    | 'damping_coeffs'
    | 'roll_aero'
    | 'ca_3d_motor_on'
    | 'ca_3d_motor_off'
    | 'fin_deflection'
    | 'fin_deflection_drag'
    | 'launcher_support_caa'
    | 'thrust_curve'
  /**
   * Pre-flight load state:
   *   * `loaded`    — file exists + parses cleanly within the J-R-CSV-ENV
   *                   envelope. The runtime will consume it directly.
   *   * `missing`   — file is not declared in the manifest OR not on disk.
   *                   For required tables (aero_coeffs, thrust_curve) this
   *                   means synthetic fall-back.
   *   * `malformed` — file exists but fails the parser. Synthetic fall-back
   *                   silently in the runtime; surfaced LOUDLY here.
   */
  status: 'loaded' | 'missing' | 'malformed'
  /** On-disk filename (relative to the rocket folder) if declared. */
  filename: string | null
  /** Number of data rows after comment stripping; null if not loaded. */
  rows: number | null
  /** Human-readable grid label (e.g. `'16 Mach × 11 α'`). */
  grid_dims: string | null
  /** Peak / range label for at-a-glance sanity. */
  peak_label: string | null
  /** Parser diagnostic when `status === 'malformed'`. */
  error_detail: string | null
  /** Damping-derivative rate basis; null for non-damping CSV rows. */
  coefficient_rate_units: 'per_radian' | 'per_degree' | null
  /** Provenance of the effective rate basis. */
  coefficient_rate_units_source: 'catalog' | 'default' | null
}

export interface AeroRuntimeCapability {
  kind: 'fin_control' | 'fin_drag' | 'hinge_moment' | 'bending_load'
  state: 'runtime_live' | 'not_provided' | 'unsupported'
  source_kind: CatalogCsvStatus['kind'] | null
  filename: string | null
  reason: string | null
}

/** Aggregate pre-flight status. Mirror of Pydantic `AeroStatus`. */
export interface AeroStatus {
  rocket_id: string
  /** Canonical on-disk stage identity, independent of the editable UI label. */
  stage_id: string
  /** Zero-based catalog stage index selected by Page 1.5. */
  stage_index: number
  /**
   * Aggregate verdict driving the wizard banner colour:
   *   * `catalog_ready`   — every required CSV loaded cleanly (green)
   *   * `partial`         — some optional missing OR ≥1 malformed (amber)
   *   * `synthetic_only`  — no aero_coeffs available (red — synthetic fall-back)
   */
  overall: 'catalog_ready' | 'partial' | 'synthetic_only'
  files: CatalogCsvStatus[]
  /** Runtime-channel truth; never included in file counters. */
  capabilities: AeroRuntimeCapability[]
  /** Operator-readable advisory; names the consequence of `overall`. */
  advisory: string | null
  /**
   * J-RULE113.AERO-SEMANTICS — coefficient-deck moment reduction station
   * (m from nose) that transfers aero moments to the live CG. `null` when
   * defaulted to the wet-vehicle CG. Read-only reference beside the aero deck.
   */
  moment_reference_point_m: number | null
  /** Provenance of the effective moment reference station. */
  moment_reference_point_source: 'catalog' | 'default'
  /** Whether the moment deck needs a fixed-station-to-live-CG transfer. */
  moment_reference_semantics:
    | 'fixed_reference_station'
    | 'coefficient_about_live_cg'
  /** Provenance of the effective moment-reference meaning. */
  moment_reference_semantics_source: 'catalog' | 'default'
  /**
   * Effective aerodynamic coefficient reference diameter D_body (m).
   * This is deliberately independent from the physical geometry diameter.
   */
  reference_diameter_m: number
  /** Provenance of the effective coefficient reference diameter. */
  reference_diameter_source: 'catalog' | 'default'
  /** Effective aerodynamic coefficient reference area S_ref (m²). */
  reference_area_m2: number
  /** Provenance of the effective coefficient reference area. */
  reference_area_source: 'catalog' | 'default'
  /** Physical stage body diameter from geometry.diameter_m. */
  geometry_diameter_m: number
  /** How the aero deck is evaluated below its lowest tabulated Mach. */
  low_mach_policy: 'hold_lowest_slice' | 'linear_extrapolate_first_interval'
  /** Provenance of the effective low-Mach policy. */
  low_mach_policy_source: 'catalog' | 'default'
  /** Static CN/CM behavior outside the authored alpha axis. */
  static_alpha_policy:
    | 'hold_authored_envelope'
    | 'linear_extrapolate_boundary_intervals'
  /** Provenance of the effective static-alpha boundary policy. */
  static_alpha_policy_source: 'catalog' | 'default'
  /** Definition of aerodynamic sideslip beta. */
  sideslip_angle_policy: 'three_dimensional_velocity' | 'axial_yaw_plane'
  /** Provenance of the effective sideslip-angle definition. */
  sideslip_angle_policy_source: 'catalog' | 'default'
  /** How coefficient totals are converted to body-axis forces. */
  force_application_policy:
    | 'crossflow_energy_guard'
    | 'direct_body_coefficients'
  /** Provenance of the effective coefficient-to-force policy. */
  force_application_policy_source: 'catalog' | 'default'
  /** Meaning of the third coordinate in Reynolds-aware CA tables. */
  ca_reynolds_coordinate: 'dimensionless' | 'rho_velocity_over_mu_per_m'
  /** Provenance of the effective CA Reynolds-coordinate meaning. */
  ca_reynolds_coordinate_source: 'catalog' | 'default'
  /**
   * J-RULE113.PARSER-REACH — the remaining interpretation scalars the parser
   * reads with defaults. They change the physics even when no catalog authors
   * them, so the operator sees the effective value + provenance beside the
   * aero deck (the catalog only *assigns a value*; the field always exists).
   */
  damping_rate_reference: 'coordinate_relative' | 'inertial'
  /** Provenance of the effective damping-rate reference frame. */
  damping_rate_reference_source: 'catalog' | 'default'
  /** Variable-mass inertia interpolation policy (dynamics block). */
  inertia_interpolation: 'cholesky_spd' | 'linear_tensor'
  /** Provenance of the effective inertia-interpolation policy. */
  inertia_interpolation_source: 'catalog' | 'default'
  /** Whether the rotational plant includes the inertia time-derivative term. */
  use_inertia_derivative: boolean
  /** Provenance of the effective inertia-derivative toggle. */
  use_inertia_derivative_source: 'catalog' | 'default'
}

/**
 * Pre-flight status of every catalog aero CSV the runtime will consume for
 * `rocketId`. Returns `null` for an unknown id (matches the `fetchRecommended*`
 * conventions — 404 → null) so the wizard can render an "uncloned" state
 * without surfacing it as an error.
 *
 * Any other error PROPAGATES so the Rule #13 fail-loud path catches it.
 *
 * @req SR-AERO-UI-VISIBILITY-001 Rule #14 + Rule #16 + Rule #36
 */
export async function fetchAeroStatus(
  rocketId: string,
  stageIndex?: number,
): Promise<AeroStatus | null> {
  try {
    const res = await api.get<AeroStatus>(
      `/rockets/${encodeURIComponent(rocketId)}/aero-status`,
      {
        params:
          stageIndex === undefined ? undefined : { stage_index: stageIndex },
      },
    )
    return res.data
  } catch (err) {
    // Only a typed unknown-rocket response is an honest empty state.
    // Invalid stage identity must propagate into the panel's visible error.
    if (axios.isAxiosError(err) && err.response?.status === 404) {
      const detail = (err.response.data as { detail?: unknown } | undefined)
        ?.detail
      if (
        detail &&
        typeof detail === 'object' &&
        (detail as { reason?: string }).reason === 'unknown_rocket'
      ) {
        return null
      }
    }
    throw err
  }
}

/**
 * Rule #113 propulsion analogue of `AeroStatus`: effective values used by the
 * pressure-thrust and thrust-moment-arm runtime paths, with per-stage identity
 * and provenance. Defaults are resolved by the backend from the same sources
 * as the simulator; the browser never re-creates those fallbacks.
 */
export interface PropulsionStatus {
  rocket_id: string
  stage_id: string
  stage_index: number
  nozzle_exit_pressure_pa: number
  nozzle_exit_pressure_source: 'catalog' | 'default'
  nozzle_exit_station_from_nose_m: number
  nozzle_exit_station_source: 'catalog' | 'default'
}

/**
 * Fetch effective nozzle semantics for one catalog stage. Only a typed
 * unknown-rocket 404 becomes an honest empty state; invalid stage identity and
 * all other failures propagate into the co-located UI error disclosure.
 */
export async function fetchPropulsionStatus(
  rocketId: string,
  stageIndex = 0,
): Promise<PropulsionStatus | null> {
  try {
    const res = await api.get<PropulsionStatus>(
      `/rockets/${encodeURIComponent(rocketId)}/propulsion-status`,
      { params: { stage_index: stageIndex } },
    )
    return res.data
  } catch (err) {
    if (axios.isAxiosError(err) && err.response?.status === 404) {
      const detail = (err.response.data as { detail?: unknown } | undefined)
        ?.detail
      if (
        detail &&
        typeof detail === 'object' &&
        (detail as { reason?: string }).reason === 'unknown_rocket'
      ) {
        return null
      }
    }
    throw err
  }
}

// ──────────────────────────────────────────────────────────────────────────────
// J-CAT-BROWSE — Catalog CSV row-browser binding.
//
// Mirrors the Pydantic `CatalogCsvPayload` model (Rule #14). Lets the wizard's
// CatalogDataStatusPanel expand a loaded row into the actual values backing
// the cloned rocket, pinned to the file's SHA-256 + the catalog manifest's
// `catalog_root_sha256` so the operator can prove which catalog revision is
// in view (Rule #68 + Rule #92).
// ──────────────────────────────────────────────────────────────────────────────

export type CatalogCsvKind =
  | 'aero_coeffs'
  | 'damping_coeffs'
  | 'roll_aero'
  | 'ca_3d_motor_on'
  | 'ca_3d_motor_off'
  | 'fin_deflection'
  | 'fin_deflection_drag'
  | 'launcher_support_caa'
  | 'thrust_curve'

/** One catalog CSV exposed as structured rows. Mirror of Pydantic `CatalogCsvPayload`. */
export interface CatalogCsvPayload {
  rocket_id: string
  stage_id: string
  stage_index: number
  kind: CatalogCsvKind
  filename: string
  header: string[]
  /** Numeric grid; non-numeric cells are `null` (NaN-equivalent on the wire). */
  rows: Array<Array<number | null>>
  /** Row count on disk BEFORE truncation. */
  total_rows: number
  /** True when `max_rows` clipped the view. */
  truncated: boolean
  /** Per-file SHA-256 (Rule #68 hash). */
  sha256: string
  /** Catalog manifest's `catalog_root_sha256` — null when no manifest on disk. */
  catalog_root_sha256: string | null
  /** Damping-derivative rate basis; null for unrelated CSV kinds. */
  coefficient_rate_units: 'per_radian' | 'per_degree' | null
  /** Whether the rate basis is catalog-authored or the modern default. */
  coefficient_rate_units_source: 'catalog' | 'default' | null
}

/**
 * Fetch the raw header + parsed rows for one catalog CSV. The viewer is
 * read-only — operators edit via `Page17Aerodynamics.vue` `selectOverride()`
 * + the customize-mode scenario fork.
 *
 * Server can fail with:
 *   * 404 — unknown rocket OR `kind` not declared in the manifest
 *   * 422 — declared filename not on disk or unparseable
 *   * 503 — Rule #92 runtime integrity drift / missing manifest
 *
 * 404 maps to `null` ONLY when the backend explicitly tags the response
 * with `detail.reason === 'csv_not_declared'` (honest absence — the
 * catalog YAML did not declare this CSV). A bare 404 (route not registered
 * — typically an outdated dev server without uvicorn `--reload`) is RAISED
 * so the operator sees a real error instead of a silent "no data" panel
 * that masquerades as an empty disk. §54 honesty: server-outdated and
 * catalog-empty must not look identical.
 */
export async function fetchCatalogCsv(
  rocketId: string,
  kind: CatalogCsvKind,
  maxRows?: number,
  stageIndex?: number,
): Promise<CatalogCsvPayload | null> {
  try {
    const res = await api.get<CatalogCsvPayload>(
      `/rockets/${encodeURIComponent(rocketId)}/catalog-csv/${encodeURIComponent(kind)}`,
      {
        params:
          stageIndex === undefined && maxRows === undefined
            ? undefined
            : {
                ...(stageIndex === undefined
                  ? {}
                  : { stage_index: stageIndex }),
                ...(maxRows === undefined ? {} : { max_rows: maxRows }),
              },
      },
    )
    return res.data
  } catch (err) {
    if (axios.isAxiosError(err) && err.response?.status === 404) {
      const detail = (err.response?.data as { detail?: unknown } | undefined)
        ?.detail
      if (
        detail &&
        typeof detail === 'object' &&
        (detail as { reason?: string }).reason === 'csv_not_declared'
      ) {
        return null
      }
    }
    throw err
  }
}

/**
 * Derived recommended GNC stack for a rocket (J-GNC.2.3).
 *
 * `GET /api/rockets/{id}/recommended-gnc`. The server writes a
 * `recommended_gnc:` block into `rocket_properties.yaml` only after a
 * verified Phase-1 design+verify campaign (`tools/gnc_design_campaign.py`,
 * Rule #18 derive-cache-verify). A rocket may legitimately ship WITHOUT one,
 * so the endpoint answers `404` both for an unknown id and for a known rocket
 * whose YAML carries no block. Either case is a valid "no verified combo"
 * state — NOT a failure — so it collapses to `null` here; the wizard then
 * falls back to canonical GNC defaults (scratch authoring).
 *
 * Any OTHER error (500, network outage, malformed body) PROPAGATES so the
 * caller's Rule #13 fail-loud path surfaces it. A real failure must never be
 * laundered into a silent `null` — that would let the baseline/diff layer
 * hallucinate "no recommendation" when the truth is "the server broke".
 */
export async function fetchRecommendedGnc(
  id: string,
): Promise<RecommendedGnc | null> {
  try {
    const res = await api.get<RecommendedGnc>(
      `/rockets/${encodeURIComponent(id)}/recommended-gnc`,
    )
    return res.data
  } catch (err) {
    if (axios.isAxiosError(err) && err.response?.status === 404) {
      return null
    }
    throw err
  }
}

/**
 * Derived recommended mission for a rocket (J-MIS.2.1).
 *
 * `GET /api/rockets/{id}/recommended-mission`. The server writes a
 * `recommended_mission:` block into `rocket_properties.yaml` only after a
 * verified mission-design campaign (`tools/mission_design_campaign.py`,
 * Rule #18-extended derive-cache-verify) proves a rocket-proportionate
 * mission flies end-to-end (M1–M6). A rocket may legitimately ship WITHOUT
 * one — the envelope may admit no ground-launchable mission yet
 * (air-launch-only families are deferred per the campaign plan §10), or the
 * campaign simply has not run for it. So the endpoint answers `404` both for
 * an unknown id and for a known rocket whose YAML carries no block. Either
 * case is a valid "no recommended mission" state — NOT a failure — so it
 * collapses to `null` here; the wizard then falls back to scratch authoring
 * (`freshSimulationScenarioDraft()`).
 *
 * Any OTHER error (500, network outage, malformed body) PROPAGATES so the
 * caller's Rule #13 fail-loud path surfaces it. A real failure must never be
 * laundered into a silent `null` — that would let the baseline/diff layer
 * hallucinate "no recommendation" when the truth is "the server broke".
 */
export async function fetchRecommendedMission(
  id: string,
): Promise<RecommendedMission | null> {
  try {
    const res = await api.get<RecommendedMission>(
      `/rockets/${encodeURIComponent(id)}/recommended-mission`,
    )
    return res.data
  } catch (err) {
    if (axios.isAxiosError(err) && err.response?.status === 404) {
      return null
    }
    throw err
  }
}

// ──────────────────────────────────────────────────────────────────────────────
// LEGACY — client-side YAML parsing path (Phase 5 bootstrap).
//
// Still consumed by the Stage 1 wizard, RocketLibraryView, HomeView, and the
// Stage 4 Page44Cinema simulation review. (The GCS live preview previously
// consumed this path via CinemaPane; that consumer was retired in
// J-GCS.LIVE-HORIZON 2026-06-05 when the live view switched to a 2D
// AttitudeHorizon that needs no rocket spec.) Slated for removal in
// J-11.4.5 once the remaining pages migrate onto ``useRocketStore`` +
// ``fetchRocketProperties`` above.
//
// New code MUST use the ``/api/rockets`` bindings; do not extend this block.
// ──────────────────────────────────────────────────────────────────────────────

export interface RocketManifestEntry {
  id: string
  name: string
  /**
   * Canonical family from `rocket_properties.yaml::meta.family`
   * (e.g. `anti_tank_atgm`, `hypersonic_glide_vehicle`,
   * `cruise_missile`). Mirrors the YAML byte-for-byte so consumers
   * that need the precise classification — the wizard's
   * `LIFT_TO_DRAG_BY_FAMILY[family]`, the controller physics filter,
   * the certification chain — read the same value the catalog
   * declares.
   *
   * F-4 closure (J-F4.INDEX-CANONICAL-FAMILY, 2026-06-05): pre-fix this
   * field was the legacy 3-bucket label (`tactical`/`glide`), so any
   * consumer that fell back to the manifest hit the lossy 3-to-1
   * coercion in `MANIFEST_LABEL_TO_CANONICAL` (Qabthah1's true
   * `anti_tank_atgm` with L/D 0.8 became `single_stage_tactical`
   * with L/D 0.5 — wrong range badge by ~38 %). Typed as `string`
   * rather than the closed `CanonicalFamily` enum so a catalog
   * authoring a brand-new family before the TS taxonomy is
   * regenerated doesn't break the build; the canonical-parity CI
   * gate (`tools/check_index_canonical_family_parity.py`) enforces
   * the wire shape per-rocket.
   */
  family: string
  /**
   * Legacy short bucket — `tactical`, `glide`. Used by the library
   * carousel + grid filters that group rockets visually. Derived
   * from `family` via `tools/regenerate_index_json.py::FAMILY_BUCKETS`.
   * Library consumers should read THIS field, not `family`.
   */
  display_family: 'tactical' | 'sounding' | 'glide'
  config: 'canard' | 'tail' | 'tvc' | 'multi'
  stages: number
  status: 'flight-cert' | 'verified' | 'draft'
  description?: string
}

interface RocketManifest {
  version: number
  rockets: RocketManifestEntry[]
}

export async function fetchRocketManifest(): Promise<RocketManifestEntry[]> {
  const res = await fetch('/data/rocket_models/index.json', {
    headers: { Accept: 'application/json' },
  })
  if (!res.ok)
    throw new Error(`Failed to load rocket manifest (HTTP ${res.status})`)
  const data = (await res.json()) as RocketManifest
  return data.rockets ?? []
}

/**
 * Loads a rocket spec from
 * `/data/rocket_models/<id>/rocket_properties.yaml` (served verbatim out of
 * `web/public/`), parses it, and fills in geometry the YAML doesn't carry yet
 * (nose, fins, motor case) using sensible defaults derived from
 * `ref_diameter_m` / `ref_length_m` and the `fin_location` / `config_type`
 * flags.
 *
 * As of the ROCKET_DATA_SSOT migration the on-disk YAMLs ship the v2
 * UniversalSpec schema (`schema_version.major === 2`); this parser detects v2
 * and flattens it down to the legacy `RocketYamlRaw` shape so the existing
 * `inferGeometry()` keeps working unchanged. The full v2 payload is attached
 * to `spec._v2` for callers that want richer metadata (display_name,
 * envelope, capabilities, …).
 *
 * In sub-phase 5b the wizard will write these fields explicitly; until then,
 * `inferGeometry()` keeps the Composer rendering real rockets out of the box.
 */
export async function fetchRocketSpec(
  id: string,
  displayName?: string,
  signal?: AbortSignal,
): Promise<RocketSpec> {
  // J-CINEMA.4.1 (F-EXPERT-7) — the optional AbortSignal lets a caller (the
  // Cinema's async setupScene) cancel this network fetch on unmount so the
  // request is torn down instead of resolving into a disposed scene.
  const url = `/data/rocket_models/${id}/rocket_properties.yaml`
  const res = await fetch(url, {
    headers: { Accept: 'text/yaml,application/yaml,text/plain' },
    signal,
  })
  if (!res.ok)
    throw new Error(`Failed to load rocket "${id}" (HTTP ${res.status})`)
  const text = await res.text()
  return parseRocketYaml(text, id, displayName)
}

/**
 * Synchronous parser used when the YAML text is already in hand
 * (e.g. piped through a future /api/rockets endpoint).
 */
export function parseRocketYaml(
  text: string,
  id: string,
  displayName?: string,
): RocketSpec {
  // Some generated catalog YAMLs carry an authored `recommended_gnc` block
  // followed by a later campaign-generated block with the same key. js-yaml's
  // default duplicate-key guard drops the whole rocket, which made multi-stage
  // library cards render "missing yaml". `json: true` follows JSON semantics:
  // duplicate keys are allowed and the last value wins.
  const loaded = (yaml.load(text, { json: true }) ?? {}) as RocketYamlAny
  if (isRocketYamlV2(loaded)) {
    const flat = v2ToV1Flat(loaded)
    const effectiveName = displayName ?? loaded.meta?.display_name
    const family = loaded.meta?.family ?? ''
    const spec = inferGeometry(flat, id, effectiveName, family)
    spec._v2 = loaded
    // J-R7.11.3 Phase D — populate stage_geometries for multi-stage
    // catalog rockets so `buildRocket` renders stacked segments.
    spec.stage_geometries = stageGeometriesFromV2(loaded, spec)
    return spec
  }
  return inferGeometry(loaded as RocketYamlRaw, id, displayName)
}

/**
 * J-R7.11.3 Phase D — Derive per-stage 3D geometry from a v2 YAML.
 *
 * Strategy:
 *   1. For a two-stage catalog, each `stages[].geometry.length_m` is a
 *      complete configuration snapshot (intact vehicle, then surviving upper
 *      vehicle). Convert the overlapping snapshots into non-overlapping render
 *      segments: booster segment = L0-L1; upper cylinder = L1-nose.
 *   2. When 2+ inline stages exist but per-stage geometry is missing,
 *      split the rocket-level `geometry.length_m` proportionally to
 *      per-stage `mass_dry_kg + mass_propellant_kg` (heavier stages
 *      get longer cylinders — slender-cylinder volume ≈ mass / ρ).
 *      Stages without mass blocks fall back to equal-split.
 *   3. Single-stage rockets return `undefined` (the existing single-
 *      body code path renders bit-exact).
 *
 * The booster's `nozzle_exit_area_m2` carries through to the rocket-
 * level `spec.motor` so the bottom of the stack still draws the bell.
 */
function stageGeometriesFromV2(
  v2: RocketYamlV2,
  spec: RocketSpec,
): import('@/types/rocket').StageGeometrySpec[] | undefined {
  const stages = v2.stages
  if (!Array.isArray(stages) || stages.length < 2) return undefined
  const totalLength = spec.body.length_m // body alone (nose is above the top stage)
  const radius = spec.body.radius_m

  const snapshotLengths = stages.map((stage) => stage.geometry?.length_m)
  const hasTwoStageSnapshots =
    v2.stage_mass_semantics === 'configuration_snapshots' &&
    stages.length === 2 &&
    snapshotLengths.every(
      (length): length is number =>
        typeof length === 'number' && Number.isFinite(length) && length > 0,
    ) &&
    snapshotLengths[0] > snapshotLengths[1]

  // Mass-weighted split: each stage gets a slice proportional to its
  // total mass (dry + propellant). Stages without mass blocks default
  // to equal-weighted contribution.
  const weights: number[] = stages.map((s) => {
    const m = s.mass
    if (!m) return 1.0
    return (m.mass_dry_kg ?? 0) + (m.mass_propellant_kg ?? 0)
  })
  const sumW = weights.reduce((a, b) => a + b, 0)
  // Fall back to equal split when every stage lacks mass info.
  const fractions =
    sumW > 0
      ? weights.map((w) => w / sumW)
      : weights.map(() => 1.0 / stages.length)

  const renderLengths = hasTwoStageSnapshots
    ? [
        Math.max(0.05, snapshotLengths[0] - snapshotLengths[1]),
        Math.max(0.05, snapshotLengths[1] - spec.nose.length_m),
      ]
    : fractions.map((fraction) => Math.max(0.05, totalLength * fraction))

  return stages.map((s, idx) => ({
    name: s.stage_id ?? (idx === 0 ? 'Booster' : `Stage ${idx + 1}`),
    length_m: renderLengths[idx],
    radius_m:
      typeof s.geometry?.diameter_m === 'number' && s.geometry.diameter_m > 0
        ? s.geometry.diameter_m / 2
        : radius,
    fin_set_id: s.geometry?.fin_set_id ?? v2.geometry?.fin_set_id ?? null,
    fin_location_kind:
      s.geometry?.fin_location_kind === 'tail' ||
      s.geometry?.fin_location_kind === 'canard' ||
      s.geometry?.fin_location_kind === 'both'
        ? s.geometry.fin_location_kind
        : null,
    // Per-stage motor inference is intentionally null in Phase D — the
    // booster's nozzle still renders via the rocket-level `spec.motor`.
    // Phase F (advanced archetypes) will add per-stage nozzle visuals
    // when the catalog ships per-stage motor blocks.
    motor: null,
  }))
}

/**
 * Reshape a UniversalSpec v2 YAML payload into the legacy `RocketYamlRaw`
 * flat shape `inferGeometry()` consumes.
 *
 * Only the visualization-relevant subset is forwarded — the rest of v2
 * (stages, seekers, envelope, capabilities) stays on `spec._v2` for callers
 * that ask for it explicitly.
 */
function v2ToV1Flat(v2: RocketYamlV2): RocketYamlRaw {
  const geometry = v2.geometry
  const mass = v2.mass
  const firstStage = v2.stages?.[0]
  const nozzleExitArea = firstStage?.solid?.nozzle_exit_area_m2

  const finConfig = geometry?.fin_config_type
  const finLocation = geometry?.fin_location_kind

  // Rule #16 + Rule #14 Gap #1 closure — forward structural wall thickness
  // from the catalog so the clone path (specToDraft) can
  // honour the catalog value instead of snapping to a hard-coded 2 mm. The
  // v2 schema permits either SI (``wall_thickness_m``) or millimetre
  // (``wall_thickness_mm``) form; SI wins when both are set per the
  // ``shared/schemas/universal_spec_v2.json`` contract.
  let wallThicknessM: number | undefined
  if (typeof geometry?.wall_thickness_m === 'number') {
    wallThicknessM = geometry.wall_thickness_m
  } else if (typeof geometry?.wall_thickness_mm === 'number') {
    wallThicknessM = geometry.wall_thickness_mm * 1e-3
  }

  return {
    stage_mass_semantics: v2.stage_mass_semantics,
    ref_length_m: geometry?.length_m,
    ref_diameter_m: geometry?.diameter_m,
    ref_area_m2: geometry?.ref_area_m2,
    nozzle_exit_area_m2: nozzleExitArea,
    wall_thickness_m: wallThicknessM,
    wing_set: geometry?.wing_set ?? undefined,
    mass_dry_kg: mass?.mass_dry_kg,
    propellant_mass_kg: mass?.mass_propellant_kg,
    cg_dry_body_m: mass?.cg_dry_body_m,
    cg_full_body_m: mass?.cg_full_body_m,
    cg_propellant_body_m: mass?.cg_propellant_body_m,
    inertia_dry_kgm2: tensorToVec(mass?.inertia_dry),
    inertia_full_kgm2: tensorToVec(mass?.inertia_full),
    config_type:
      finConfig === '+' || finConfig === 'X'
        ? (finConfig as RocketYamlRaw['config_type'])
        : undefined,
    fin_location:
      finLocation === 'tail' ||
      finLocation === 'canard' ||
      finLocation === 'both'
        ? (finLocation as RocketYamlRaw['fin_location'])
        : undefined,
    fin_location_m: geometry?.fin_location_m,
    num_stages: v2.stages?.length,
    thrust_multiplier: 1.0,
    CA_multiplier: 1,
  }
}

function tensorToVec(
  t: RocketInertiaTensorV2 | undefined,
): [number, number, number] | undefined {
  if (!t) return undefined
  if (
    typeof t.Ixx !== 'number' ||
    typeof t.Iyy !== 'number' ||
    typeof t.Izz !== 'number'
  ) {
    return undefined
  }
  return [t.Ixx, t.Iyy, t.Izz]
}

// ──────────────────────────────────────────────────────────────────────────────
// Geometry inference — defaults rooted in classical missile-design rules of
// thumb (Barrowman / NASA-1135). Keeps visualisations honest while wizard 5b is
// still building the explicit editor.
// ──────────────────────────────────────────────────────────────────────────────

function inferGeometry(
  raw: RocketYamlRaw,
  id: string,
  displayName?: string,
  family?: string,
): RocketSpec {
  const ref_diameter_m = raw.ref_diameter_m ?? 0.13
  const ref_length_m = raw.ref_length_m ?? 1.094
  const ref_area_m2 = raw.ref_area_m2 ?? Math.PI * (ref_diameter_m / 2) ** 2
  const nozzle_exit_area_m2 = raw.nozzle_exit_area_m2 ?? 0.000_8
  // Rule #16 + Rule #14 Gap #1 closure — preserve the catalog wall thickness
  // through to the spec. The 2 mm default keeps every pre-existing rocket
  // bit-exact (Qabthah1 ships ``wall_thickness_m: 0.002`` explicitly, every
  // other catalog YAML omits the field today). Downstream consumers
  // ``specToDraft.ts`` multiplies by 1e3 to land on
  // the wizard's millimetre ``FrameSpec.wallThicknessMm``.
  const wall_thickness_m = raw.wall_thickness_m ?? 0.002
  const config_type = raw.config_type ?? 'X'
  const fin_location = raw.fin_location ?? 'tail'
  const num_stages = raw.num_stages ?? 1
  const stage_mass_semantics =
    raw.stage_mass_semantics ?? 'component_stack'
  const radius = ref_diameter_m / 2
  const fam = (family ?? '').toLowerCase()

  const isQabthah = isQabthahFamily(id)
  const isJavelin = (() => {
    const n = id.replace(/[-_ ]/g, '').toLowerCase()
    return n.startsWith('javelin') || n.startsWith('fgm148')
  })()
  const isQabthahLike = isQabthah || isJavelin
  const isCruise = fam.includes('cruise')
  const isHGV = fam.includes('hypersonic') || fam.includes('glide')
  // isLaunchVehicle REMOVED J-R7.7.5.23 — launch_vehicle family out of scope.
  const isAAM = fam.includes('air_to_air') || fam === 'aam'
  const isATGM = fam.includes('anti_tank')

  let nose_type: 'ogive' | 'hemispherical' | 'conical' | 'parabolic' | 'haack' =
    'ogive'
  let nose_length: number

  if (isQabthahLike) {
    nose_type = 'hemispherical'
    nose_length = Math.min(ref_length_m * 0.1, ref_diameter_m * 1.0)
  } else if (isHGV) {
    nose_type = 'conical'
    nose_length = Math.min(ref_length_m * 0.08, ref_diameter_m * 0.5)
  } else if (isCruise) {
    nose_type = 'parabolic'
    nose_length = Math.min(ref_length_m * 0.15, ref_diameter_m * 3.0)
  } else if (isATGM) {
    nose_type = 'conical'
    nose_length = Math.min(ref_length_m * 0.12, ref_diameter_m * 2.0)
  } else {
    nose_length = Math.min(ref_length_m * 0.25, ref_diameter_m * 5.0)
  }

  const body_length = Math.max(0.001, ref_length_m - nose_length)

  // `fin_location` describes physical hardware, not merely the coefficient
  // reference used by aerodynamics.  The old catalog renderer always created
  // tail fins, then added canards for `canard`, so one shared canard→tail set
  // appeared twice on the intact two-stage vehicle.  Apply the same closed
  // truth table as draftToSpec: only an explicit `both` may create two sets.
  const wantsTailFins = fin_location === 'tail' || fin_location === 'both'
  const wantsCanardFins = fin_location === 'canard' || fin_location === 'both'

  let tailFins: FinSet | null
  if (!wantsTailFins) {
    tailFins = null
  } else if (isJavelin) {
    tailFins = makeJavelinTailFinsSmall(
      ref_diameter_m,
      body_length,
      config_type,
    )
  } else if (isQabthah) {
    tailFins = makeJavelinTailFins(ref_diameter_m, body_length, config_type)
  } else if (isHGV) {
    tailFins = null
  } else if (isCruise) {
    tailFins = makeTailFins(ref_diameter_m, body_length, config_type, 0.6)
  } else {
    tailFins = makeTailFins(ref_diameter_m, body_length, config_type)
  }

  const canardFins: FinSet | null = wantsCanardFins
    ? makeCanardFins(
        ref_diameter_m,
        nose_length,
        body_length,
        ref_length_m,
        config_type,
        raw.fin_location_m,
      )
    : null

  let midBodyFins: FinSet | null = wingSetToMidBodyFins(
    raw.wing_set,
    ref_length_m,
    body_length,
    radius,
    config_type,
  )
  if (!midBodyFins) {
    if (isJavelin) {
      midBodyFins = makeMidBodyFins(ref_diameter_m, body_length, config_type)
    } else if (isCruise) {
      midBodyFins = makeCruiseWings(ref_diameter_m, body_length)
    } else if (isAAM && ref_length_m > 3.0) {
      midBodyFins = makeStrakes(ref_diameter_m, body_length)
    }
  }

  const motor_case_length = body_length * 0.4
  const motor_case_radius = radius * 0.985
  const exit_radius_m = Math.sqrt(nozzle_exit_area_m2 / Math.PI)
  const motor_length = Math.max(ref_diameter_m * 0.6, exit_radius_m * 2.4)

  return {
    id,
    name: displayName ?? id,

    mass_dry_kg: raw.mass_dry_kg ?? 0,
    propellant_mass_kg: raw.propellant_mass_kg ?? 0,
    cg_dry_body_m: raw.cg_dry_body_m ?? [ref_length_m * 0.55, 0, 0],
    cg_full_body_m: raw.cg_full_body_m,
    cg_propellant_body_m: raw.cg_propellant_body_m ?? [
      ref_length_m * 0.6,
      0,
      0,
    ],
    inertia_dry_kgm2: raw.inertia_dry_kgm2 ?? [0, 0, 0],
    inertia_full_kgm2: raw.inertia_full_kgm2 ?? [0, 0, 0],

    ref_diameter_m,
    ref_length_m,
    ref_area_m2,
    nozzle_exit_area_m2,
    wall_thickness_m,

    config_type,
    fin_location,
    num_stages,
    stage_mass_semantics,
    wing_set: raw.wing_set ?? null,

    nose: {
      type: nose_type,
      length_m: nose_length,
      base_radius_m: radius,
    },
    body: {
      length_m: body_length,
      radius_m: radius,
    },
    tailFins,
    canardFins,
    midBodyFins,
    motor: {
      case_length_m: motor_case_length,
      case_radius_m: motor_case_radius,
      exit_radius_m,
      throat_radius_m: exit_radius_m * 0.45,
      length_m: motor_length,
    },
  }
}

function makeTailFins(
  diameter: number,
  body_length: number,
  config: 'X' | '+',
  scale = 1.0,
): FinSet {
  const root_chord = Math.min(body_length * 0.22, diameter * 4.5) * scale
  return {
    count: 4,
    root_chord_m: root_chord,
    tip_chord_m: root_chord * 0.45,
    span_m: diameter * 1.05 * scale,
    sweep_deg: 30,
    thickness_m: diameter * 0.03,
    // The Composer renders chord downstream from the LE (towards −y), so the
    // LE must sit *above* the tail by `root_chord` to keep the trailing edge
    // exactly at the tail line — otherwise fins float below the body.
    position_from_tail_m: root_chord,
    roll_phase_rad: config === 'X' ? Math.PI / 4 : 0,
  }
}

/**
 * Mid-body fins — FGM-148 Javelin pop-out wings.
 *
 * Reference (designation-systems.net, militaryfactory.com):
 *   • SIX small wings (not four) flip out at the mid-body.
 *   • They are perpendicular to the body — zero leading-edge sweep.
 *   • Wing semi-span ≈ 0.8× body diameter (small flip-out blades).
 *   • Chord roughly equal to diameter, slight taper to the tip.
 *   • Thin section (≈ 2.5 % of diameter).
 */
function makeMidBodyFins(
  diameter: number,
  body_length: number,
  config: 'X' | '+',
): FinSet {
  // FGM-148 Javelin — 4 flat rectangular blades. Span (≈ 2.6 × diameter)
  // dominates chord (≈ 1.0 × diameter). Zero sweep, very thin. Sits
  // across the lower stage joint so the brass ring shows between blades.
  const root_chord = diameter * 1.05
  return {
    count: 4,
    root_chord_m: root_chord,
    tip_chord_m: root_chord * 0.95,
    span_m: diameter * 2.6,
    sweep_deg: 0,
    thickness_m: diameter * 0.04,
    position_from_tail_m: body_length * 0.32,
    roll_phase_rad: config === 'X' ? Math.PI / 4 : 0,
  }
}

/**
 * Tail fins specifically for the Qabthah1 silhouette: small,
 * near-rectangular, minimal sweep (≈10°), riding right at the body tail.
 * Kept distinct from the Javelin tail fins so changes to either silhouette
 * stay isolated.
 */
function makeJavelinTailFins(
  diameter: number,
  body_length: number,
  config: 'X' | '+',
): FinSet {
  const root_chord = Math.min(body_length * 0.1, diameter * 1.6)
  return {
    count: 4,
    root_chord_m: root_chord,
    tip_chord_m: root_chord * 0.85, // nearly rectangular blade
    span_m: diameter * 0.55, // small fixed tail fin
    sweep_deg: 10,
    thickness_m: diameter * 0.025,
    position_from_tail_m: root_chord, // trailing edge sits at the tail
    roll_phase_rad: config === 'X' ? Math.PI / 4 : 0,
  }
}

/**
 * Tail fins specifically for FGM-148 Javelin — very small stubby blades,
 * sitting flush with the tail. The mid-body paddle wings carry the
 * stabilisation, so the tail fins are visual filler only.
 */
function makeJavelinTailFinsSmall(
  diameter: number,
  body_length: number,
  config: 'X' | '+',
): FinSet {
  const root_chord = Math.min(body_length * 0.08, diameter * 1.2)
  return {
    count: 4,
    root_chord_m: root_chord,
    tip_chord_m: root_chord * 0.75,
    span_m: diameter * 0.95,
    sweep_deg: 12,
    thickness_m: diameter * 0.04,
    position_from_tail_m: root_chord * 1.05,
    roll_phase_rad: config === 'X' ? Math.PI / 4 : 0,
  }
}

/**
 * Catalog fallback for a canard whose planform is not explicitly authored.
 *
 * These formulas intentionally mirror both
 * `tools/compute_rocket_stability.py::_build_design_spec` and
 * `draftToDesignSpec.ts`. Keeping a single geometric meaning across
 * YAML -> draft -> WASM prevents a catalog clone from changing CP merely
 * because it crossed the TypeScript boundary.
 */
function makeCanardFins(
  diameter: number,
  nose_length: number,
  body_length: number,
  total_length: number,
  config: 'X' | '+',
  authored_position_from_nose?: number,
): FinSet {
  const position_from_nose =
    authored_position_from_nose != null &&
    Number.isFinite(authored_position_from_nose) &&
    authored_position_from_nose >= 0 &&
    authored_position_from_nose <= total_length
      ? authored_position_from_nose
      : nose_length + body_length * 0.1
  return defaultCanardFinSet({
    diameter_m: diameter,
    body_length_m: body_length,
    position_from_tail_m: total_length - position_from_nose,
    config_type: config,
  })
}

/**
 * Cruise missile wings — 2 large rectangular mid-body wings (Tomahawk /
 * Storm Shadow). Real missiles fold these from the body; they deploy
 * after launch and provide subsonic lift.
 */
function makeCruiseWings(diameter: number, body_length: number): FinSet {
  const root_chord = body_length * 0.22
  return {
    count: 2,
    root_chord_m: root_chord,
    tip_chord_m: root_chord * 0.65,
    span_m: diameter * 4.5,
    sweep_deg: 18,
    thickness_m: diameter * 0.04,
    position_from_tail_m: body_length * 0.55,
    roll_phase_rad: 0,
  }
}

/**
 * AAM mid-body strakes — 4 small fixed fins at ~45% body length (AMRAAM,
 * Meteor). Provide roll stability at high alpha.
 */
function makeStrakes(diameter: number, body_length: number): FinSet {
  const root_chord = diameter * 1.2
  return {
    count: 4,
    root_chord_m: root_chord,
    tip_chord_m: root_chord * 0.4,
    span_m: diameter * 0.35,
    sweep_deg: 40,
    thickness_m: diameter * 0.02,
    position_from_tail_m: body_length * 0.45,
    roll_phase_rad: Math.PI / 4,
  }
}

// makeGridFins REMOVED J-R7.7.5.23 — was only used for launch_vehicle (Falcon 9), now out of scope.
