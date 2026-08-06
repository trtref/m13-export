/**
 * J-R7.5.3 — Design Reviewer Studio API client.
 *
 * Mirrors `py_glue/m13_py/server/design_tools.py` (the six Stevens design
 * endpoints wired in J-R7.5.1/2). Every endpoint is **synchronous**:
 * the C++ utilities return in <1 s for textbook-sized problems, so we
 * do not need job-id polling / SSE here — the server replies with the
 * full result in a single POST.
 *
 * The six tools follow the Stevens chapter-and-verse numbering:
 *
 *   • hinf           (G3)  — mixed-sensitivity weight synthesis
 *   • ltr            (G2)  — Doyle-Stein LTR recovery
 *   • eig            (G4)  — eigenstructure assignment
 *   • word_length    (G6)  — fixed-point quantisation analyser
 *   • truncation     (G10) — Moore (1981) balanced truncation
 *   • arx            (G9)  — ARX least-squares system identification
 *
 * Per `AGENTS.md` Rule #1 (Backend-First) the UI consumes only what the
 * backend exposes — no client-side computation of γ, K, L, or HSVs.
 *
 * @req SR-DSN-STEV-G234-001 SR-DSN-STEV-G6910-001
 */
import { api } from './client'

// ---------------------------------------------------------------------------
// Tool registry
// ---------------------------------------------------------------------------

export type DesignTool =
  | 'hinf'
  | 'ltr'
  | 'eig'
  | 'word_length'
  | 'truncation'
  | 'arx'

export const DESIGN_TOOL_ORDER: readonly DesignTool[] = [
  // Stability margins, frequency response, and acceleration saturation
  // moved to the GNC Live Lab (bound to the active vehicle —
  // J-MARGINS-MIGRATE). The Studio now hosts the synthesis / analysis
  // tools that operate on operator-supplied plants.
  'hinf',
  'ltr',
  'word_length',
  'arx',
  'truncation',
  'eig',
] as const

export interface DesignToolMeta {
  id: DesignTool
  label: string
  stevens: string
  endpoint: string
  icon: string
}

export const DESIGN_TOOL_META: Record<DesignTool, DesignToolMeta> = {
  hinf: {
    id: 'hinf',
    label: 'H∞ Weights',
    stevens: 'G3',
    endpoint: '/design/hinf/synthesize',
    icon: 'sigma',
  },
  ltr: {
    id: 'ltr',
    label: 'LTR Recovery',
    stevens: 'G2',
    endpoint: '/design/ltr/recover',
    icon: 'undo',
  },
  word_length: {
    id: 'word_length',
    label: 'Word-Length',
    stevens: 'G6',
    endpoint: '/design/word-length/analyze',
    icon: 'hash',
  },
  arx: {
    id: 'arx',
    label: 'ARX SysID',
    stevens: 'G9',
    endpoint: '/design/arx/identify',
    icon: 'activity',
  },
  truncation: {
    id: 'truncation',
    label: 'Balanced Truncation',
    stevens: 'G10',
    endpoint: '/design/balanced-trunc/reduce',
    icon: 'scissors',
  },
  eig: {
    id: 'eig',
    label: 'Eigenstructure',
    stevens: 'G4',
    endpoint: '/design/eig/assign',
    icon: 'target',
  },
}

// ---------------------------------------------------------------------------
// Request types — one per endpoint, mirroring the Pydantic schemas in
// design_tools.py exactly so a schema drift lights up TypeScript first.
// ---------------------------------------------------------------------------

export type WeightShape = 'low_pass' | 'high_pass'

export interface HinfRequest {
  K_dc: number
  K_inf: number
  omega_c: number
  weight_type: WeightShape
  omega_grid_min: number
  omega_grid_max: number
  omega_grid_n: number
}

export interface LtrRequest {
  A: number[][]
  B: number[][]
  C: number[][]
  Q_lqr: number[][]
  R_lqr: number[][]
  Q_w: number[][]
  R_v: number[][]
  rho: number
}

export interface EigRequest {
  A: number[][]
  B: number[][]
  C: number[][]
  desired_eigenvalues_real: number[]
  desired_eigenvalues_imag: number[]
  desired_eigenvectors_real: number[][]
  desired_eigenvectors_imag?: number[][] | null
  imag_tolerance: number
  projection_warning_threshold: number
}

export interface WordLengthRequest {
  reference: number[]
  range: number
  bit_widths: number[]
  quantized?: number[] | null
  tolerance?: number | null
  max_bits: number
}

export interface BalancedTruncRequest {
  A: number[][]
  B: number[][]
  C: number[][]
  target_order: number
  stability_tol: number
  min_hankel_sv: number
}

export interface ArxRequest {
  u: number[]
  y: number[]
  n_a: number
  n_b: number
  delay: number
}

// ---------------------------------------------------------------------------
// Response types
// ---------------------------------------------------------------------------

export interface StateSpace {
  A: number[][]
  B: number[][]
  C: number[][]
  D: number[][]
}

export interface HinfResponse {
  state_space: StateSpace
  h_inf_norm: number
  peak_omega: number
  weight_type: WeightShape
}

export interface LtrResponse {
  K: number[][]
  L: number[][]
  P: number[][]
  M: number[][]
  Q_w_aug: number[][]
  control_dare_iters: number
  filter_dare_iters: number
  control_residual: number
  filter_residual: number
  rho: number
}

export interface AchievedEigenvalue {
  real: number
  imag: number
}

export interface EigResponse {
  K: number[][]
  achieved_eigenvalues: AchievedEigenvalue[]
  projection_quality: number[]
  feasible: boolean
}

export interface WordLengthVerdict {
  n_bits: number
  range: number
  lsb: number
  peak_error_abs: number
  rms_error: number
  saturation_count: number
  sample_count: number
}

export interface WordLengthResponse {
  sweep: WordLengthVerdict[]
  range: number
  sample_count: number
  recommended_bits?: number
  tolerance?: number
}

export interface BalancedTruncResponse {
  A_r: number[][]
  B_r: number[][]
  C_r: number[][]
  hankel_singular_values: number[]
  approximation_error_h_inf: number
  reduced_order: number
  original_order: number
}

export interface ArxResponse {
  a: number[]
  b: number[]
  residual_variance: number
  r_squared: number
  condition: number
  samples_used: number
  covariance: number[][]
  spec: {
    n_a: number
    n_b: number
    delay: number
  }
}

export interface BodeArrays {
  omega: number[]
  magnitude_db: number[]
  phase_rad: number[]
}

export interface NyquistArrays {
  omega: number[]
  real: number[]
  imag: number[]
}

// ---------------------------------------------------------------------------
// J-GNC-SURFACE Work D (part 2) — three-loop frequency response.
// Backend: /api/design/frequency-response (design_tools.py). The returned
// gain/phase margins ARE the three-loop AcceptanceReport margins (parity-
// tested in test_design_frequency_response.py). All request fields are
// optional — omitted fields use the canonical acceptance airframe + gains.
// ---------------------------------------------------------------------------
export interface AcceptanceAirframeSpec {
  z_alpha?: number
  m_alpha?: number
  m_q?: number
  z_delta?: number
  m_delta?: number
  velocity_mps?: number
}

export interface ThreeLoopGainsSpec {
  ka?: number
  ki?: number
  kr?: number
  actuator_tau_s?: number
}

/** Complete request contract for the canonical and vehicle-backed endpoint. */
export interface FrequencyResponseRequest {
  airframe?: AcceptanceAirframeSpec | null
  gains?: ThreeLoopGainsSpec | null
  control_backend?: string | null
  control_params?: Record<string, unknown> | null
  preset_id?: string | null
  mach?: number | null
  altitude_m?: number
  command_g?: number
  omega_grid_min?: number
  omega_grid_max?: number
  omega_grid_n?: number
  step_duration_s?: number
  step_dt_s?: number
}

export interface ComplexPole {
  re: number
  im: number
}

export type DesignResponse =
  | HinfResponse
  | LtrResponse
  | EigResponse
  | WordLengthResponse
  | BalancedTruncResponse
  | ArxResponse

// ---------------------------------------------------------------------------
// Defaults — every tab seeds itself with a canonical Stevens textbook
// problem so the operator can hit "Synthesize" on first visit and see a
// real result, then iterate from there.
// ---------------------------------------------------------------------------

export function defaultHinfRequest(): HinfRequest {
  return {
    K_dc: 100,
    K_inf: 0.1,
    omega_c: 10,
    weight_type: 'low_pass',
    omega_grid_min: 0.01,
    omega_grid_max: 1000,
    omega_grid_n: 200,
  }
}

export function defaultLtrRequest(): LtrRequest {
  // 2-state SISO Stevens §6.5 example: integrator + first-order lag.
  return {
    A: [
      [0, 1],
      [-1, -1.4],
    ],
    B: [[0], [1]],
    C: [[1, 0]],
    Q_lqr: [
      [1, 0],
      [0, 1],
    ],
    R_lqr: [[1]],
    Q_w: [
      [0.01, 0],
      [0, 0.01],
    ],
    R_v: [[0.1]],
    rho: 1.0,
  }
}

export function defaultEigRequest(): EigRequest {
  return {
    A: [
      [0, 1],
      [-1, -0.5],
    ],
    B: [[0], [1]],
    C: [
      [1, 0],
      [0, 1],
    ],
    desired_eigenvalues_real: [-2, -3],
    desired_eigenvalues_imag: [0, 0],
    desired_eigenvectors_real: [
      [1, 0],
      [0, 1],
    ],
    desired_eigenvectors_imag: null,
    imag_tolerance: 1e-6,
    projection_warning_threshold: 0.95,
  }
}

export function defaultWordLengthRequest(): WordLengthRequest {
  const N = 64
  const reference: number[] = []
  for (let i = 0; i < N; i++) {
    reference.push(Math.sin((2 * Math.PI * i) / N))
  }
  return {
    reference,
    range: 1.2,
    bit_widths: [8, 12, 16, 24],
    quantized: null,
    tolerance: null,
    max_bits: 32,
  }
}

export function defaultBalancedTruncRequest(): BalancedTruncRequest {
  // 3-state SISO Stevens §6.7 reduction example.
  return {
    A: [
      [-1, 0, 0],
      [0, -2, 0],
      [0, 0, -10],
    ],
    B: [[1], [1], [1]],
    C: [[1, 1, 0.01]],
    target_order: 2,
    stability_tol: 1e-9,
    min_hankel_sv: 1e-12,
  }
}

export function defaultArxRequest(): ArxRequest {
  // Synthetic chirp + response — Ljung §4.2 worked example pattern.
  const N = 200
  const u: number[] = []
  const y: number[] = []
  let yPrev1 = 0
  let yPrev2 = 0
  for (let i = 0; i < N; i++) {
    const ui = Math.sin((2 * Math.PI * i) / 25)
    u.push(ui)
    const yi = 0.7 * yPrev1 - 0.12 * yPrev2 + 0.5 * ui
    y.push(yi)
    yPrev2 = yPrev1
    yPrev1 = yi
  }
  return {
    u,
    y,
    n_a: 2,
    n_b: 1,
    delay: 1,
  }
}

// ---------------------------------------------------------------------------
// Endpoint wrappers — thin axios calls. Errors surface as the axios
// rejection (caught + stored by the Pinia store).
// ---------------------------------------------------------------------------

export async function synthesizeHinf(req: HinfRequest): Promise<HinfResponse> {
  const { data } = await api.post<HinfResponse>('/design/hinf/synthesize', req)
  return data
}

export async function recoverLtr(req: LtrRequest): Promise<LtrResponse> {
  const { data } = await api.post<LtrResponse>('/design/ltr/recover', req)
  return data
}

export async function assignEig(req: EigRequest): Promise<EigResponse> {
  const { data } = await api.post<EigResponse>('/design/eig/assign', req)
  return data
}

export async function analyzeWordLength(
  req: WordLengthRequest,
): Promise<WordLengthResponse> {
  const { data } = await api.post<WordLengthResponse>(
    '/design/word-length/analyze',
    req,
  )
  return data
}

export async function reduceBalancedTrunc(
  req: BalancedTruncRequest,
): Promise<BalancedTruncResponse> {
  const { data } = await api.post<BalancedTruncResponse>(
    '/design/balanced-trunc/reduce',
    req,
  )
  return data
}

export async function identifyArx(req: ArxRequest): Promise<ArxResponse> {
  const { data } = await api.post<ArxResponse>('/design/arx/identify', req)
  return data
}

// ---------------------------------------------------------------------------
// J-MARGINS-MIGRATE — Stage 3 GNC Live-Lab vehicle stability sweep.
// Backend: POST /api/design/vehicle-stability-sweep (design_tools.py).
// GM/PM across the VEHICLE'S OWN aero-CSV Mach axis with the OPERATOR'S
// controller backend + `control_params` run-wire gains (Rule #100/#101 —
// the sweep judges exactly what the run would fly). Field names mirror the
// Pydantic model (Rule #14).
// ---------------------------------------------------------------------------

/** Wire sentinel for "no crossover = infinite margin" (matches
 * `_MARGIN_INF_SENTINEL` in design_tools.py). Check the `*_found` flags —
 * never plot this value. */
export const MARGIN_INF_SENTINEL = 1e308

export interface VehicleStabilitySweepRequest {
  preset_id: string
  control_backend: string
  /** run-wire ControlParams subset (same keys the RunRequest carries) */
  control_params?: Record<string, unknown> | null
  /** explicit [mach, altitude_m] pairs; omitted → vehicle aero-CSV Mach axis */
  flight_points?: [number, number][] | null
  altitude_m?: number
  omega_grid_min?: number
  omega_grid_max?: number
  omega_grid_n?: number
}

export interface StabilitySweepPoint {
  mach: number
  altitude_m: number
  /** dB — MARGIN_INF_SENTINEL when gm_found === false */
  gm_db: number
  /** deg — MARGIN_INF_SENTINEL when pm_found === false */
  pm_deg: number
  gm_found: boolean
  pm_found: boolean
  gm_omega_rad_s: number
  pm_omega_rad_s: number
}

export interface VehicleStabilitySweepResponse {
  preset_id: string
  control_backend: string
  sweep: StabilitySweepPoint[]
  worst_gm: { mach: number; gm_db: number } | null
  worst_pm: { mach: number; pm_deg: number } | null
  meets_jackson: boolean
  all_crossovers_found: boolean
  required_gm_db: number
  required_pm_deg: number
  /** approximate-linearisation / missing-servo-lag honesty notes (Rule #36) */
  notes: string[]
  vehicle_airframe: {
    preset_id: string
    mass_kg: number
    iyy_kgm2: number
  }
  advisory: true
  decision_class: 'advisory_only'
  source: string
}

export async function sweepVehicleStability(
  req: VehicleStabilitySweepRequest,
): Promise<VehicleStabilitySweepResponse> {
  const { data } = await api.post<VehicleStabilitySweepResponse>(
    '/design/vehicle-stability-sweep',
    req,
  )
  return data
}

// §9.4 drill-down — the same /design/frequency-response endpoint with the
// vehicle fields set returns the operator-controller × vehicle-airframe Bode
// at ONE (Mach, altitude) point. `gains`/`step` are null on this path
// (honest absence — the three-loop gains echo / step model do not apply).
export interface VehicleFrequencyResponseRequest {
  preset_id: string
  control_backend: string
  control_params?: Record<string, unknown> | null
  mach: number
  altitude_m?: number
  omega_grid_min?: number
  omega_grid_max?: number
  omega_grid_n?: number
}

export interface VehicleFrequencyResponse {
  command_kind: 'vehicle_open_loop'
  airframe: Required<AcceptanceAirframeSpec>
  gains: null
  vehicle: {
    preset_id: string
    control_backend: string
    mach: number
    altitude_m: number
    q_bar_pa: number
    tau_servo_s: number | null
  }
  gain_margin_db: number
  gain_margin_found: boolean
  omega_phase_crossover_rad_s: number
  phase_margin_deg: number
  phase_margin_found: boolean
  omega_gain_crossover_rad_s: number
  bode: BodeArrays
  nyquist: NyquistArrays
  open_loop_poles: ComplexPole[]
  closed_loop_poles: ComplexPole[]
  step: null
}

export async function fetchVehicleFrequencyResponse(
  req: VehicleFrequencyResponseRequest,
): Promise<VehicleFrequencyResponse> {
  const { data } = await api.post<VehicleFrequencyResponse>(
    '/design/frequency-response',
    req,
  )
  return data
}

// ---------------------------------------------------------------------------
// Plan §F.1 (J-MARGINS-MIGRATE) — vehicle-derived Zarchan Ch.5 saturation.
// Backend: POST /api/design/vehicle-acceleration-saturation. n_available_g
// is DERIVED from the vehicle (aero tables + fin servo cap + mission g gate)
// — the request never carries a hand-typed capability (Rule #37).
// ---------------------------------------------------------------------------
export interface VehicleSaturationRequest {
  preset_id: string
  mach: number
  altitude_m?: number
  target_maneuver_g?: number
  nav_ratio?: number
  tau_s?: number | null
  closing_velocity_mps?: number | null
  flight_time_s?: number | null
}

export interface VehicleAuthorityWire {
  n_available_g: number
  n_aero_g: number
  n_actuator_g: number
  mission_g_gate: number | null
  binding_constraint: 'aero' | 'actuator' | 'mission_gate'
  trim_deflection_deg: number
  delta_max_deg: number
  delta_max_source: 'catalog_fin_servo' | 'default_30deg'
  q_bar_pa: number
  notes: string[]
}

export interface DerivedProvenance {
  value: number
  source: string
  binding_constraint?: string
}

export interface VehicleSaturationResponse {
  preset_id: string
  mach: number
  altitude_m: number
  authority: VehicleAuthorityWire
  derived: {
    n_available_g: DerivedProvenance
    tau_s: DerivedProvenance
    closing_velocity_mps: DerivedProvenance
    flight_time_s: DerivedProvenance
  }
  saturation: AccelerationSaturationResponse
  advisory: true
  decision_class: 'advisory_only'
  source: string
}

export async function analyzeVehicleSaturation(
  req: VehicleSaturationRequest,
): Promise<VehicleSaturationResponse> {
  const { data } = await api.post<VehicleSaturationResponse>(
    '/design/vehicle-acceleration-saturation',
    req,
  )
  return data
}

/** Per-point sweep badge (green / red / grey) — same semantics as the
 * Design Studio `gainMarginBadge`/`phaseMarginBadge` but for a sweep point.
 * `no_crossover` on GM = infinite margin (green-ish); on PM = unknown. */
export function sweepPointGmBadge(
  p: StabilitySweepPoint,
  requiredGmDb: number,
): MarginBadgeState {
  if (!p.gm_found) return 'no_crossover'
  return p.gm_db >= requiredGmDb ? 'pass' : 'fail'
}

export function sweepPointPmBadge(
  p: StabilitySweepPoint,
  requiredPmDeg: number,
): MarginBadgeState {
  if (!p.pm_found) return 'no_crossover'
  return p.pm_deg >= requiredPmDeg ? 'pass' : 'fail'
}

// ---------------------------------------------------------------------------
// Margin badge state — three-state green/red/grey gate shared by the vehicle
// stability sweep badges (`sweepPointGmBadge` / `sweepPointPmBadge`).
//
//   'pass'         — measured >= threshold (green)
//   'fail'         — measured  < threshold, crossover exists (red)
//   'no_crossover' — crossover never occurs in the grid. GM ⇒ "stable,
//                    infinite GM" (green per stability_analyzer.cpp:209-211);
//                    PM ⇒ "no 0-dB crossing" (grey/unknown — widen the grid).
// ---------------------------------------------------------------------------
export type MarginBadgeState = 'pass' | 'fail' | 'no_crossover'

// ---------------------------------------------------------------------------
// Zarchan Ch.5 — acceleration-saturation margin (covariance analysis of the
// single-lag homing loop). Backend: /api/design/acceleration-saturation.
// ---------------------------------------------------------------------------
export interface AccelerationSaturationResponse {
  sigma_miss: number
  peak_sigma_nl_g: number
  n_available_g: number
  p_saturate: number
  demand_vs_target_ratio: number | null
  time_s: number[]
  sigma_nl_g: number[]
  sigma_y: number[]
  /**
   * Zarchan Ch.6 SYSTEM ORDER honesty (Risk #3): the realistic fifth-order
   * (binomial) WORST-CASE optimal-evasive miss. `sigma_miss` above is the
   * OPTIMISTIC single-lag estimate; Ch.6 shows single/zero-lag models seriously
   * under-estimate the maneuver-induced miss. `underestimate_factor` =
   * worst_case_evasive_miss / sigma_miss makes that gap explicit.
   * Backed by APPROXIMATION_REGISTRY::binomial_homing_adjoint.
   */
  system_order: {
    model: string
    nav_ratio_used: number
    optimal_evasive_coeff: number
    worst_case_evasive_miss: number | null
    single_lag_sigma_miss: number
    underestimate_factor: number | null
  }
}

// Saturation-risk badge (Ch.5 "32 % at the 1-σ capability" is the reference).
//   'pass' — P(saturate) < 5 %  (≥ ~2-σ capability margin)
//   'warn' — 5 % ≤ P < 32 %     (below the Ch.5 1-σ reference but tolerable)
//   'fail' — P ≥ 32 %           (1-σ demand meets/exceeds capability)
export type SaturationBadgeState = 'pass' | 'warn' | 'fail'

export function saturationBadge(p_saturate: number): SaturationBadgeState {
  if (!Number.isFinite(p_saturate) || p_saturate >= 0.32) return 'fail'
  if (p_saturate >= 0.05) return 'warn'
  return 'pass'
}

// ---------------------------------------------------------------------------
// Export helpers — turn a result into a downloadable JSON blob. The
// server-side `gain_table.bin` exporter does not yet exist (deferred
// to J-R7.6); until then we ship a JSON dump so the operator can hand
// the result off to offline tooling without losing data.
// ---------------------------------------------------------------------------

export function resultToJsonBlob(result: DesignResponse): Blob {
  const text = JSON.stringify(result, null, 2)
  return new Blob([text], { type: 'application/json' })
}
