/**
 * `/api/validate/*` client — Phase 14 J-14.1.
 *
 * Stage 7 fires HW-bridge probes against a (vehicle, mission) pair.
 * The orchestrator runs four probe types — sensor calibration,
 * actuator latency, power budget, telemetry link — and aggregates
 * their reports into a single verdict that gates progression into
 * Burn (Stage 8).
 *
 * Wire format mirrors ``py_glue/m13_py/server/validate.py``:
 * snake_case field names, ``status`` strings as plain enums, and a
 * discriminated WS event stream identical in shape to the verify
 * orchestrator.
 */
import { api, wsUrl } from './client'

// ---------------------------------------------------------------------------
// Probe + status enums
// ---------------------------------------------------------------------------

export type ProbeId =
  | 'sensor_calibration'
  | 'actuator_latency'
  | 'power_budget'
  | 'telemetry_link'

export type ProbeStatus = 'pass' | 'fail' | 'skip' | 'error'

export const ALL_PROBES: readonly ProbeId[] = Object.freeze([
  'sensor_calibration',
  'actuator_latency',
  'power_budget',
  'telemetry_link',
])

export type MeasurementComparator = 'lt' | 'gt' | 'none'

// ---------------------------------------------------------------------------
// Wire types — mirror Pydantic models in ``validate.py``.
// ---------------------------------------------------------------------------

export interface ProbeMeasurement {
  name: string
  value: number
  unit: string
  threshold: number | null
  comparator: MeasurementComparator
  passed: boolean
}

export interface ProbeIssue {
  severity: 'error' | 'warning' | 'info'
  code: string
  message: string
  artifact: string | null
}

export interface ProbeReport {
  probe: ProbeId
  status: ProbeStatus
  duration_s: number
  measurements: ProbeMeasurement[]
  issues: ProbeIssue[]
  metrics: Record<string, unknown>
  summary: string
}

export interface ValidateJobStatus {
  job_id: string
  status: 'queued' | 'running' | 'done' | 'failed'
  probes_total: number
  probes_done: number
  started_at: number | null
  finished_at: number | null
  error: string | null
}

export interface ValidateJobReport {
  job_id: string
  overall_status: ProbeStatus
  started_at: number
  finished_at: number
  duration_s: number
  vehicle_id: string | null
  simulation_scenario_id: string | null
  probes: ProbeReport[]
  audit_id: string | null
}

export interface ValidateJobCreated {
  job_id: string
  status: string
  probes_total: number
}

export interface ValidateJobsList {
  jobs: ValidateJobStatus[]
}

// ---------------------------------------------------------------------------
// WebSocket event union — type-narrow on ``type``.
// ---------------------------------------------------------------------------

export type ValidateEvent =
  | { type: 'started'; job_id: string; probes_total: number }
  | { type: 'probe'; report: ProbeReport }
  | { type: 'done'; report: ValidateJobReport }
  | { type: 'failed'; error: string }

// ---------------------------------------------------------------------------
// Request type
// ---------------------------------------------------------------------------

export interface ValidateRunRequest {
  vehicle_id?: string | null
  simulation_scenario_id?: string | null
  probes?: ProbeId[]
}

// ---------------------------------------------------------------------------
// REST wrappers
// ---------------------------------------------------------------------------

export async function startValidateJob(
  body: ValidateRunRequest,
): Promise<ValidateJobCreated> {
  const r = await api.post<ValidateJobCreated>('/validate/run', body)
  return r.data
}

export async function getValidateJob(jobId: string): Promise<ValidateJobStatus> {
  const r = await api.get<ValidateJobStatus>(
    `/validate/jobs/${encodeURIComponent(jobId)}`,
  )
  return r.data
}

export async function getValidateReport(
  jobId: string,
): Promise<ValidateJobReport> {
  const r = await api.get<ValidateJobReport>(
    `/validate/jobs/${encodeURIComponent(jobId)}/report`,
  )
  return r.data
}

export async function listValidateJobs(): Promise<ValidateJobsList> {
  const r = await api.get<ValidateJobsList>('/validate/jobs')
  return r.data
}

// ---------------------------------------------------------------------------
// WebSocket helper
// ---------------------------------------------------------------------------

export function validateJobWsUrl(jobId: string): string {
  return wsUrl(`/api/validate/jobs/${encodeURIComponent(jobId)}/stream`)
}
