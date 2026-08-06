/**
 * `/api/verify/*` client — Phase 13 J-13.1.
 *
 * Stage 5 fires verify jobs against a (vehicle, mission, rocket) triple.
 * The orchestrator runs four classes of suites — property, differential,
 * sentinel, sanitizer — and aggregates their reports into a single
 * verdict that gates progression into Validate (Stage 7).
 *
 * Wire format mirrors ``py_glue/m13_py/server/verify.py``: snake_case
 * field names, ``status`` strings as plain enums, and a discriminated
 * WS event stream.
 */
import { api, wsUrl } from "./client";
import type { AcceptanceReport } from "./sim";
import type { BatchHarnessReport, BatchRunRequest } from "./batch";

// ---------------------------------------------------------------------------
// Suite + status enums (string literals — match Python ``SuiteId``/``SuiteStatus``)
// ---------------------------------------------------------------------------

export type SuiteId = "property" | "differential" | "sentinel" | "sanitizer";

export type SuiteStatus = "pass" | "fail" | "skip" | "error";

export const ALL_SUITES: readonly SuiteId[] = Object.freeze([
  "property",
  "differential",
  "sentinel",
  "sanitizer",
]);

// ---------------------------------------------------------------------------
// Wire types — mirror Pydantic models in ``verify.py``.
// ---------------------------------------------------------------------------

export interface SuiteIssue {
  severity: "error" | "warning" | "info";
  code: string;
  message: string;
  artifact: string | null;
}

export interface SuiteReport {
  suite: SuiteId;
  status: SuiteStatus;
  duration_s: number;
  cases_total: number;
  cases_passed: number;
  cases_failed: number;
  cases_skipped: number;
  issues: SuiteIssue[];
  metrics: Record<string, unknown>;
  summary: string;
}

export interface VerifyAcceptanceTargets {
  rise_time_max_s: number;
  settling_time_max_s: number;
  command_to_motion_lag_max_ms: number;
}

export interface VerifyAcceptanceThresholds extends VerifyAcceptanceTargets {
  overshoot_max_pct: number;
  steady_state_error_max_pct: number;
  cross_coupling_max_pct: number;
  gain_margin_min_db: number;
  phase_margin_min_deg: number;
}

export type VerifyAcceptanceMetric =
  | "rise_time_s"
  | "settling_time_s"
  | "overshoot_pct"
  | "steady_state_error_pct"
  | "cross_coupling_pct"
  | "gain_margin_db"
  | "phase_margin_deg"
  | "command_to_motion_lag_ms";

export interface VerifyAcceptanceCheck {
  metric: VerifyAcceptanceMetric;
  measured: number;
  comparator: "<=" | ">=";
  limit: number;
  passed: boolean;
}

export interface VerifyGncAcceptance {
  evaluation_status: "evaluated" | "not_evaluable";
  gnc_id: string | null;
  gnc_signed_hash: string | null;
  control_backend: string | null;
  metrics: AcceptanceReport | null;
  thresholds: VerifyAcceptanceThresholds | null;
  checks: VerifyAcceptanceCheck[];
  overall_pass: boolean;
  blockers: string[];
  metric_source: string;
  configuration_basis: string;
}

export interface VerifyFleetAcceptance {
  evaluation_status: "evaluated" | "not_evaluable";
  fleet_job_id: string | null;
  request: BatchRunRequest | null;
  report: BatchHarnessReport | null;
  evidence_sha256: string | null;
  overall_pass: boolean;
  blockers: string[];
}

export interface VerifyJobStatus {
  job_id: string;
  status: "queued" | "running" | "done" | "failed";
  suites_total: number;
  suites_done: number;
  started_at: number | null;
  finished_at: number | null;
  error: string | null;
}

export interface VerifyStreamTicket {
  ticket: string;
  expires_at: number;
}

export interface VerifyJobReport {
  job_id: string;
  overall_status: SuiteStatus;
  started_at: number;
  finished_at: number;
  duration_s: number;
  vehicle_id: string | null;
  /** Signed vehicle provenance captured by Verify; never the raw draft. */
  vehicle_signed_hash: string | null;
  simulation_scenario_id: string | null;
  rocket_id: string | null;
  gnc_id: string | null;
  request_hash: string | null;
  gnc_acceptance: VerifyGncAcceptance | null;
  fleet_acceptance: VerifyFleetAcceptance | null;
  suites: SuiteReport[];
  audit_id: string | null;
  /**
   * J-PIPELINE.RULE75.VERIFY + J-PIPELINE.STAGE5-UI — signing authority
   * populated by ``POST /api/verify/jobs/{id}/sign``. Until the operator
   * signs a passing report, the nullable fields stay ``null`` and no later
   * Flight GNC qualification authority or FlightRelease may cite it.
   *
   * After signing, ``signed_hash`` becomes immutable verification evidence
   * consumed by the qualification/release authority, not FlightGncPackage.
   */
  signed_at: number | null;
  signed_by: string | null;
  signed_hash: string | null;
  signature: string | null;
  signed_hash_algorithm_version: number;
  signing_public_key_b64: string | null;
  sign_audit_id: string | null;
}

export interface VerifyJobCreated {
  job_id: string;
  status: string;
  suites_total: number;
}

export interface VerifyJobsList {
  jobs: VerifyJobStatus[];
}

/**
 * Body of ``POST /api/verify/jobs/{job_id}/sign`` — J-PIPELINE.RULE75.VERIFY.
 *
 * Currently a single optional ``summary`` note that is written into the
 * audit row alongside the sign event. The endpoint itself requires only
 * the ``job_id`` in the URL; the body is wrapped in a typed interface so
 * future extensions (Rule #82 ``acknowledge_partial`` etc.) can be added
 * without breaking the wire shape (Rule #14 backward compat).
 */
export interface VerifySignRequest {
  preparation_id: string;
  expected_payload_sha256: string;
  summary?: string;
}

/** Exact UTF-8 artifact frozen server-side before the operator signs it. */
export interface VerifySigningPayload {
  preparation_id: string;
  job_id: string;
  canonical_json: string;
  payload_sha256: string;
  byte_length: number;
  prepared_at: number;
  prepared_by: string;
  signed_hash_algorithm_version: number;
}

// ---------------------------------------------------------------------------
// WebSocket event union — type-narrow on ``type``.
// ---------------------------------------------------------------------------

export type VerifyEvent =
  | { type: "started"; job_id: string; suites_total: number }
  | { type: "suite"; report: SuiteReport }
  | { type: "done"; report: VerifyJobReport }
  | { type: "failed"; error: string };

// ---------------------------------------------------------------------------
// Request types
// ---------------------------------------------------------------------------

export interface VerifyRunRequest {
  vehicle_id?: string | null;
  simulation_scenario_id?: string | null;
  rocket_id?: string | null;
  gnc_id?: string | null;
  fleet_job_id?: string | null;
  acceptance_targets?: VerifyAcceptanceTargets | null;
  /**
   * Suites to run. Defaults server-side to all four; the wizard usually
   * passes the full list explicitly so the UI can reflect the user's
   * choice on the SuiteRunner page.
   */
  suites?: SuiteId[];
}

// ---------------------------------------------------------------------------
// REST wrappers
// ---------------------------------------------------------------------------

/** ``POST /api/verify/run`` — enqueue a job. Returns immediately (202). */
export async function startVerifyJob(
  body: VerifyRunRequest,
): Promise<VerifyJobCreated> {
  const r = await api.post<VerifyJobCreated>("/verify/run", body);
  return r.data;
}

/** ``GET /api/verify/jobs/{id}`` — poll status. */
export async function getVerifyJob(jobId: string): Promise<VerifyJobStatus> {
  const r = await api.get<VerifyJobStatus>(
    `/verify/jobs/${encodeURIComponent(jobId)}`,
  );
  return r.data;
}

/** ``GET /api/verify/jobs/{id}/report`` — final report. 409 if not done. */
export async function getVerifyReport(jobId: string): Promise<VerifyJobReport> {
  const r = await api.get<VerifyJobReport>(
    `/verify/jobs/${encodeURIComponent(jobId)}/report`,
  );
  return r.data;
}

/** ``GET /api/verify/jobs`` — list every known job. */
export async function listVerifyJobs(): Promise<VerifyJobsList> {
  const r = await api.get<VerifyJobsList>("/verify/jobs");
  return r.data;
}

/**
 * ``POST /api/verify/jobs/archive-completed`` — move the caller's terminal
 * jobs out of retained-capacity accounting without deleting their evidence.
 */
export async function archiveCompletedVerifyJobs(): Promise<VerifyJobsList> {
  const r = await api.post<VerifyJobsList>(
    "/verify/jobs/archive-completed",
    {},
  );
  return r.data;
}

/** Exchange the authenticated REST session for a one-use WS credential. */
export async function requestVerifyStreamTicket(
  jobId: string,
): Promise<VerifyStreamTicket> {
  const r = await api.post<VerifyStreamTicket>(
    `/verify/jobs/${encodeURIComponent(jobId)}/stream-ticket`,
    {},
  );
  return r.data;
}

/**
 * ``POST /api/verify/jobs/{id}/sign`` — durable design verification evidence.
 *
 * Stamps a passing verify report as immutable evidence. The server enforces
 * the invariants below and returns a structured 409
 * envelope on any violation:
 *
 *   * 404 — unknown ``jobId``.
 *   * 409 — report not ready (job still running / queued).
 *   * 409 — ``overall_status !== 'pass'`` (only passing verifies seal).
 *   * 409 — already signed (re-signing would change its evidence identity).
 *
 * On 200 the returned report carries the populated signing fields and the
 * store mirrors them for operator display. No Stage-2 record can convert
 * this evidence into board authority.
 */
export async function prepareVerifySigningPayload(
  jobId: string,
): Promise<VerifySigningPayload> {
  const r = await api.post<VerifySigningPayload>(
    `/verify/jobs/${encodeURIComponent(jobId)}/signing-payload`,
    {},
  );
  return r.data;
}

export async function signVerifyReport(
  jobId: string,
  preparationId: string,
  expectedPayloadSha256: string,
  summary: string = "",
): Promise<VerifyJobReport> {
  const body: VerifySignRequest = {
    preparation_id: preparationId,
    expected_payload_sha256: expectedPayloadSha256,
    summary,
  };
  const r = await api.post<VerifyJobReport>(
    `/verify/jobs/${encodeURIComponent(jobId)}/sign`,
    body,
  );
  return r.data;
}

// ---------------------------------------------------------------------------
// WebSocket helper
// ---------------------------------------------------------------------------

/**
 * Build the WebSocket URL for ``WS /api/verify/jobs/{id}/stream``.
 *
 * The composable layer (``useVerifyJobWebSocket``, J-13.4) wraps this
 * with reactive state + auto-reconnect; this helper is the single
 * source of truth for the URL shape.
 */
export function verifyJobWsUrl(jobId: string, ticket: string): string {
  const query = new URLSearchParams({ ticket }).toString();
  return wsUrl(`/api/verify/jobs/${encodeURIComponent(jobId)}/stream?${query}`);
}
