/**
 * /api/runs/batch client — Phase 11.5 J-11.5.4.
 *
 * Wraps the FastAPI batch-run endpoints + WebSocket progress stream.
 *
 * The contract mirrors the Pydantic schemas in
 * ``py_glue/m13_py/server/batch_runs.py``. Keep them in sync.
 */
import { api, wsUrl } from './client'

// ---------------------------------------------------------------------------
// Request
// ---------------------------------------------------------------------------

export interface BatchTargetSpec {
  range_m: number
  cross_m: number
  altitude_m: number
}

export interface BatchHarnessGate {
  cep_max_m: number
  success_rate_min: number
  fleet_median_cep_max_m: number
  fleet_worst_cep_max_m: number
}

export interface BatchRunRequest {
  rocket_ids: string[]
  modes: string[]
  seeds: number
  base_seed?: number
  duration_s?: number
  dt?: number
  workers?: number
  launch_pitch_deg?: number
  target?: Partial<BatchTargetSpec>
  /** Expand one catalog-envelope target into the fixed four-range matrix. */
  range_matrix_enabled?: boolean
  /** Expand the catalog launch condition into every measured altitude slice. */
  altitude_matrix_enabled?: boolean
  /** Server-pinned target points as fractions of each independently measured
   * launch-condition range envelope. */
  range_fractions?: number[]
  /** Flattened axis for a one-rocket request (MSL ground or AGL air release). */
  launch_altitudes_m?: number[]
  /** Server-pinned, strictly ascending altitude axis for every rocket. */
  launch_altitudes_by_rocket?: Record<string, number[]>
  /** Hash of the altitude-specific measured range-envelope artifact. */
  altitude_envelope_sha256?: string
  gate?: Partial<BatchHarnessGate>
}

// ---------------------------------------------------------------------------
// Cell + Report DTOs (mirror ``CellResult`` and ``HarnessReport``)
// ---------------------------------------------------------------------------

export interface BatchCellResult {
  rocket_id: string
  mode: string
  n_runs: number
  n_success: number
  success_rate: number
  cep_50_m: number | null
  cep_90_m: number | null
  cep_99_m: number | null
  miss_max_m: number | null
  miss_mean_m: number | null
  range_bias_m: number | null
  cross_bias_m: number | null
  wall_time_s: number
  passed: boolean
  failure_reasons: string[]
  execution_source: string
  request_fingerprint_sha256: string
  radial_miss_p50_m: number | null
  radial_miss_p90_m: number | null
  radial_miss_p99_m: number | null
  target_range_m?: number | null
  target_cross_m?: number | null
  target_altitude_m?: number | null
  range_fraction?: number | null
  envelope_max_range_m?: number | null
  launch_altitude_m?: number | null
  launch_altitude_kind?: 'ground_site_msl' | 'air_release_agl' | ''
  launch_ground_reference_altitude_msl_m?: number | null
  altitude_envelope_sha256?: string
  launch_latitude_deg?: number | null
  launch_longitude_deg?: number | null
  atmosphere_profile_id?: string
  launch_site_id?: string
}

export interface BatchHarnessReport {
  seeds: number
  base_seed: number
  target: BatchTargetSpec | null
  gate: BatchHarnessGate
  n_rockets: number
  n_modes: number
  range_matrix_enabled?: boolean
  altitude_matrix_enabled?: boolean
  n_range_scenarios?: number
  n_launch_altitude_scenarios?: number
  launch_altitudes_m?: number[]
  launch_altitudes_by_rocket?: Record<string, number[]>
  altitude_envelope_sha256?: string
  n_pass: number
  n_fail: number
  fleet_median_cep_90_m: number | null
  fleet_worst_cep_90_m: number | null
  overall_pass: boolean
  failure_reasons: string[]
  wall_time_s: number
  cells: BatchCellResult[]
  evidence_version: number
  execution_source: string
  fleet_median_radial_p90_m: number | null
  fleet_worst_radial_p90_m: number | null
}

// ---------------------------------------------------------------------------
// Job lifecycle DTOs
// ---------------------------------------------------------------------------

export type BatchJobStatus =
  | 'queued'
  | 'running'
  | 'done'
  | 'failed'
  | 'cancelled'

export interface BatchJobCreated {
  job_id: string
  status: BatchJobStatus
  n_cells_total: number
  /** Zarchan Ch.4 advisory when `seeds` < 20 (per-cell CEP unreliable).
   *  Null when seeds ≥ 20. Non-blocking. */
  sampling_advisory?: string | null
}

export interface BatchJobStatusOut {
  job_id: string
  status: BatchJobStatus
  n_cells_total: number
  n_cells_done: number
  started_at: number | null
  finished_at: number | null
  error: string | null
  report: BatchHarnessReport | null
  cancel_requested?: boolean
}

export interface BatchJobsListOut {
  jobs: BatchJobStatusOut[]
}

export interface CatalogReferenceIssue {
  rocket_id: string
  gaps: string[]
}

export interface BatchCatalogReadiness {
  eligible_rocket_ids: string[]
  ineligible: CatalogReferenceIssue[]
}

// ---------------------------------------------------------------------------
// WebSocket event union
// ---------------------------------------------------------------------------

export type BatchWsEvent =
  | { type: 'started'; job_id: string; n_cells_total: number }
  | { type: 'cell'; cell: BatchCellResult }
  | { type: 'done'; report: BatchHarnessReport }
  | { type: 'failed'; error: string }
  | { type: 'cancelled' }

// ---------------------------------------------------------------------------
// REST helpers
// ---------------------------------------------------------------------------

/** Enqueue a batch run. Returns immediately with the job_id; poll
 *  ``getBatchJob`` or open ``openBatchWebSocket`` for progress. */
export async function postBatchRun(
  body: BatchRunRequest,
): Promise<BatchJobCreated> {
  const res = await api.post<BatchJobCreated>('/runs/batch', body)
  return res.data
}

/** Poll a single job. Pass ``includeReport=false`` to skip the (potentially
 *  large) ``HarnessReport`` payload while a job is still queued/running. */
export async function getBatchJob(
  jobId: string,
  opts: { includeReport?: boolean } = {},
): Promise<BatchJobStatusOut> {
  const params: Record<string, unknown> = {}
  if (opts.includeReport === false) params.include_report = false
  const res = await api.get<BatchJobStatusOut>(
    `/runs/batch/${encodeURIComponent(jobId)}`,
    { params },
  )
  return res.data
}

/** List every known job (most-recent first). Reports are omitted for
 *  payload size — fetch them per-job via ``getBatchJob``. */
export async function listBatchJobs(): Promise<BatchJobsListOut> {
  const res = await api.get<BatchJobsListOut>('/runs/batch')
  return res.data
}

/** Resolve each locked catalog mission/GNC stack without starting physics. */
export async function getCatalogReferenceReadiness(
  rocketIds: string[],
  options: {
    rangeMatrixEnabled?: boolean
    altitudeMatrixEnabled?: boolean
  } = {},
): Promise<BatchCatalogReadiness> {
  const res = await api.post<BatchCatalogReadiness>(
    '/runs/batch/catalog-reference/readiness',
    {
      rocket_ids: rocketIds,
      range_matrix_enabled: options.rangeMatrixEnabled ?? false,
      altitude_matrix_enabled: options.altitudeMatrixEnabled ?? false,
    },
  )
  return res.data
}

/** Request cooperative server-side cancellation; this stops future trials. */
export async function cancelBatchJob(
  jobId: string,
): Promise<BatchJobStatusOut> {
  const res = await api.post<BatchJobStatusOut>(
    `/runs/batch/${encodeURIComponent(jobId)}/cancel`,
  )
  return res.data
}

// ---------------------------------------------------------------------------
// WebSocket helper
// ---------------------------------------------------------------------------

/** Open a WebSocket on ``/api/runs/batch/{jobId}/ws``.
 *
 *  The server replays buffered events (including those that fired before
 *  the connection opened) so subscribers never miss earlier cells. The
 *  socket is closed by the server once the job reaches a terminal state
 *  (``done`` | ``failed`` | ``cancelled``). */
export function openBatchWebSocket(jobId: string): WebSocket {
  return new WebSocket(wsUrl(`/api/runs/batch/${encodeURIComponent(jobId)}/ws`))
}
