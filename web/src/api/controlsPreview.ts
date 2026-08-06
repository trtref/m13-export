/**
 * R3.3.9 + R3.4.8 — Controls & Guidance preview API client.
 *
 * Wraps the FastAPI ``/api/controls/preview/*`` and
 * ``/api/guidance/preview/*`` endpoints exposed by
 * ``py_glue/m13_py/server/controls_preview.py``.  Every type here is a
 * 1:1 mirror of the Pydantic response shapes — no client-side
 * fabrication, no UI-only fields.
 *
 * Backend-First Discipline (.windsurfrules القاعدة الأولى)
 * --------------------------------------------------------
 *   * Adding a new tuning field MUST be done in
 *     ``controls_preview.py`` first.
 *   * The corresponding Pydantic type then appears here verbatim.
 *   * The Vue pane consumes the TypeScript type, never builds the
 *     algorithm in JS.
 *
 * @req SR-UX-CTL-PREVIEW-001 SR-UX-GUI-DASHBOARD-001
 */
import { api } from './client'

// ─── R3.3.9 — Controller previews ────────────────────────────────────────

// 1. LQR
export interface LqrPreviewRequest {
  Q_diag: number[] // 6 entries, ≥ 0
  R_diag: number[] // 3 entries, > 0
  dt?: number // default 0.01
}

export interface LqrPreviewResponse {
  K: number[][] // 3×6
  closed_loop_poles_re: number[] // 6
  closed_loop_poles_im: number[] // 6
  gain_norm: number
  cost_to_go_trace: number
  dare_iterations: number
  stable: boolean
}

export async function previewLqr(
  req: LqrPreviewRequest,
): Promise<LqrPreviewResponse> {
  const r = await api.post<LqrPreviewResponse>(
    '/controls/preview/lqr',
    req,
  )
  return r.data
}

// 2. MPC
export interface MpcPreviewRequest {
  Q_diag: number[]
  R_diag: number[]
  horizon: number
  moment_max: number[] // 3 entries
  dt?: number
  initial_state?: number[] // 6 entries
}

export interface MpcPreviewResponse {
  horizon: number
  hessian_condition_number: number
  gradient_map_shape: number[]
  moment_max: number[]
  /** MPC open-loop optimal plan states (QP rollout), (N+1) × 6. */
  predicted_state_trajectory: number[][]
  /** MPC open-loop optimal inputs (box-QP solution), N × 3. */
  predicted_input_trajectory: number[][]
  /** True when the QP-optimal plan rides the saturation envelope. */
  saturation_hit: boolean
  /** False = ADMM hit max_iters; the plan is the best iterate (warning). */
  qp_converged: boolean
  qp_iterations: number
}

export async function previewMpc(
  req: MpcPreviewRequest,
): Promise<MpcPreviewResponse> {
  const r = await api.post<MpcPreviewResponse>(
    '/controls/preview/mpc',
    req,
  )
  return r.data
}

// 3. SMC
export type SmcAxis = 'roll' | 'pitch' | 'yaw'
export type ChatteringRisk = 'low' | 'medium' | 'high'

export interface SmcPreviewRequest {
  Lambda_diag: number[]
  K_diag: number[]
  Phi_diag: number[]
  eta: number
  moment_max: number[]
  axis: SmcAxis
  theta_range_rad?: number
  omega_range_rad_s?: number
  grid_n?: number
}

export interface SmcSurfaceSample {
  theta: number
  omega: number
  s: number
  in_boundary_layer: boolean
}

export interface SmcPreviewResponse {
  axis: SmcAxis
  Lambda_axis: number
  K_axis: number
  Phi_axis: number
  eta: number
  surface_samples: SmcSurfaceSample[]
  time_constant_s: number[] // 3 entries
  chattering_risk: ChatteringRisk
}

export async function previewSmc(
  req: SmcPreviewRequest,
): Promise<SmcPreviewResponse> {
  const r = await api.post<SmcPreviewResponse>(
    '/controls/preview/smc',
    req,
  )
  return r.data
}

// 4. INDI
export type IndiInvertibility = 'good' | 'warning' | 'critical'

export interface IndiPreviewRequest {
  G: number[][] // 3×3
  g_pinv_damping?: number
}

export interface IndiPreviewResponse {
  G: number[][]
  singular_values: number[]
  condition_number: number
  rank: number
  invertibility: IndiInvertibility
  pseudo_inverse: number[][]
}

export async function previewIndi(
  req: IndiPreviewRequest,
): Promise<IndiPreviewResponse> {
  const r = await api.post<IndiPreviewResponse>(
    '/controls/preview/indi',
    req,
  )
  return r.data
}

// ─── J-R7.CH7.15 — Three-loop "design from aero" ─────────────────────────
// Synthesises airframe-matched three-loop gains from a rocket's own aero
// tables (server: controls_design.py). The response fields use the exact
// `three_loop_*` names the wizard forwards as control_params, so the UI maps
// them verbatim into ControlSpec.threeLoop.

export interface ThreeLoopDesignRequest {
  preset: string
  zeta_inner?: number // default 0.6
  loop_gain?: number // default 2.0
  split_ratio?: number // default 2.0
  delta_max_deg?: number // default 20
}

export interface AirframeProvenance {
  velocity_mps: number
  altitude_m: number
  mach: number
  q_bar_pa: number
  iyy_kgm2: number
  cm_alpha_per_rad: number
  cn_alpha_per_rad: number
  cm_delta_per_rad: number
  cm_q_per_rad: number
  omega_af_rad_s: number
  classification: string // stable | marginal | unstable
  response_type: string // minimum_phase | non_minimum_phase
}

export interface ThreeLoopDesignResponse {
  preset: string
  three_loop_k_a: number
  three_loop_k_q: number
  three_loop_k_d: number
  three_loop_k_roll: number
  three_loop_moment_max: number[] // [roll, pitch, yaw]
  airframe: AirframeProvenance
  warnings: string[]
}

export async function designThreeLoopFromAero(
  req: ThreeLoopDesignRequest,
): Promise<ThreeLoopDesignResponse> {
  const r = await api.post<ThreeLoopDesignResponse>(
    '/controls/design/three-loop',
    req,
  )
  return r.data
}

// ─── J-R7.CH7.16/.17 — attitude-family design-from-aero (read-only summary) ──
// LQR / linear-MPC / H∞ / SMC are designed-from-aero AUTOMATICALLY at run time
// (the operator never pins their gains). This surfaces WHAT the run uses, so the
// wizard can show a "this is what runs" panel (Rule #16 transparency / Rule #36
// provenance). Mirrors `py_glue.m13_py.server.controls_preview.Attitude*`.

/** One designed gain row (label + value + unit) for the summary panel. */
export interface DesignGainRow {
  label: string
  value: number
  unit: string
}

export type AttitudeController =
  | 'lqr'
  | 'linear-mpc'
  | 'h-infinity'
  | 'sliding-mode-control'

export interface AttitudeDesignRequest {
  preset: string
  controller: AttitudeController
  dt?: number // default 0.01
}

export interface AttitudeDesignResponse {
  preset: string
  controller: string
  gains: DesignGainRow[]
  moment_max: number[] // [roll, pitch, yaw] N·m
  airframe: AirframeProvenance
  /** 'validated' = design-from-aero intercepts; 'partial' = improved-not-reliable (SMC). */
  intercept_status: 'validated' | 'partial'
  warnings: string[]
}

export async function designAttitudeFromAero(
  req: AttitudeDesignRequest,
): Promise<AttitudeDesignResponse> {
  const r = await api.post<AttitudeDesignResponse>(
    '/controls/design/attitude',
    req,
  )
  return r.data
}

// ─── R3.4.8 — Guidance previews ─────────────────────────────────────────

// 5. Proportional Navigation
export interface PnPreviewRequest {
  N: number
  range_m: number
  closing_velocity_mps: number
  los_rate_rad_s: number
  accel_cmd_max_mps2?: number
}

export interface PnPreviewResponse {
  N: number
  accel_cmd_unsaturated_mps2: number
  accel_cmd_mps2: number
  accel_in_saturation: boolean
  time_to_go_s: number
  miss_distance_pred_m: number
  closing_velocity_mps: number
  range_m: number
  los_rate_rad_s: number
}

export async function previewPn(
  req: PnPreviewRequest,
): Promise<PnPreviewResponse> {
  const r = await api.post<PnPreviewResponse>(
    '/guidance/preview/pn',
    req,
  )
  return r.data
}

// 6. Impact-Angle
export interface ImpactAnglePreviewRequest {
  N1: number
  N2: number
  gamma_desired_rad: number
  gamma_current_rad: number
  range_m: number
  closing_velocity_mps: number
  los_rate_rad_s: number
  accel_cmd_max_mps2?: number
}

export interface ImpactAnglePreviewResponse {
  accel_cmd_mps2: number
  accel_in_saturation: boolean
  time_to_go_s: number
  gamma_error_rad: number
  predicted_impact_gamma_rad: number
  on_target_envelope: boolean
}

export async function previewImpactAngle(
  req: ImpactAnglePreviewRequest,
): Promise<ImpactAnglePreviewResponse> {
  const r = await api.post<ImpactAnglePreviewResponse>(
    '/guidance/preview/impact_angle',
    req,
  )
  return r.data
}

// ─── Index endpoints ────────────────────────────────────────────────────

export interface PreviewSurfaceIndex {
  controllers?: Array<{ id: string; endpoint: string }>
  laws?: Array<{ id: string; endpoint: string }>
  bindings_ok: boolean
}

export async function fetchControlsPreviewIndex(): Promise<PreviewSurfaceIndex> {
  const r = await api.get<PreviewSurfaceIndex>('/controls/preview')
  return r.data
}

export async function fetchGuidancePreviewIndex(): Promise<PreviewSurfaceIndex> {
  const r = await api.get<PreviewSurfaceIndex>('/guidance/preview')
  return r.data
}

// ─── Reasonable defaults (used by the wizard's first-paint state) ────────

export const LQR_DEFAULT_REQUEST: LqrPreviewRequest = {
  Q_diag: [10, 10, 10, 1, 1, 1],
  R_diag: [0.1, 0.1, 0.1],
  dt: 0.01,
}

export const MPC_DEFAULT_REQUEST: MpcPreviewRequest = {
  Q_diag: [10, 10, 10, 1, 1, 1],
  R_diag: [0.1, 0.1, 0.1],
  horizon: 15,
  moment_max: [5, 5, 5],
  dt: 0.01,
  initial_state: [0.2, 0, 0, 0, 0, 0],
}

export const SMC_DEFAULT_REQUEST: SmcPreviewRequest = {
  Lambda_diag: [3, 3, 3],
  K_diag: [10, 10, 10],
  Phi_diag: [0.1, 0.1, 0.1],
  eta: 1,
  moment_max: [5, 5, 5],
  axis: 'pitch',
  theta_range_rad: 0.5,
  omega_range_rad_s: 2,
  grid_n: 21,
}

export const INDI_DEFAULT_REQUEST: IndiPreviewRequest = {
  G: [
    [1, 0, 0],
    [0, 1, 0],
    [0, 0, 1],
  ],
  g_pinv_damping: 0.001,
}

export const PN_DEFAULT_REQUEST: PnPreviewRequest = {
  N: 4,
  range_m: 1000,
  closing_velocity_mps: 300,
  los_rate_rad_s: 0.05,
  accel_cmd_max_mps2: 100,
}

export const IMPACT_ANGLE_DEFAULT_REQUEST: ImpactAnglePreviewRequest = {
  N1: 6,
  N2: 4,
  gamma_desired_rad: -1.4,
  gamma_current_rad: -0.5,
  range_m: 2000,
  closing_velocity_mps: 400,
  los_rate_rad_s: 0.02,
  accel_cmd_max_mps2: 150,
}
