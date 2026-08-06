/**
 * /api/gcs/* + /api/gcs/ws/{id} client.
 *
 * Schemas mirror `m13_py/server/gcs.py`. The WebSocket helper handles auth
 * via the `?token=` query string (browsers can't set headers on WS) and
 * exposes an exponential-backoff reconnect loop so the live view keeps
 * itself alive across transient drops.
 */
import { api, getAuthToken, wsUrl } from "./client";
import { DEFAULT_SIM_DT_S } from "@/types/sim";

export type FlightStatus =
  | "created"
  | "ready"
  | "armed"
  | "flying"
  | "recovering"
  | "recovered"
  | "archived";

export interface LaunchSite {
  lat: number;
  lon: number;
  alt: number;
}

export interface FlightSummary {
  flightId: string;
  rocketId: string;
  missionName: string;
  operationalMissionId: string | null;
  flightReleaseId: string | null;
  boardUid: string | null;
  operationalMissionHash: string | null;
  status: FlightStatus;
  phase: string;
  createdAt: string;
  armedAt: string | null;
  launchedAt: string | null;
  recoveredAt: string | null;
  sampleCount: number;
  launchSite: LaunchSite;
  geofenceRadiusM: number;
}

export interface ChecklistEntry {
  item: string;
  status: "green" | "yellow" | "red" | "pending";
  notes: string;
  updated_at: string | null;
}

export interface FlightDetail extends FlightSummary {
  signedCertHash: string | null;
  lastKnownPosition: {
    lat: number;
    lon: number;
    alt: number;
    source: string;
  } | null;
  checklist: ChecklistEntry[];
  lastTelemetry: TelemetryFrame | null;
  /** Last vehicle-emitted boot receipt for the CAL record used by the EKF. */
  calLoadResult: CalLoadResultFrame | null;
  /** J-RAG-PHASE5-POSTFLIGHT — pre-flight risk assessment (Rule #36). */
  riskAssessment: {
    flight_id: string;
    signals: { name: string; severity: number; reason: string }[];
    risk_index: number;
    recommendation: "GO" | "CONDITIONAL" | "NO-GO";
    assessed_at: string;
  } | null;
  /** J-RAG-PHASE5-POSTFLIGHT — operator's risk acknowledgement. */
  riskAcknowledgement: {
    flight_session_id: string;
    assessment_hash: string;
    operator_id: string;
    recommendation: string;
    signals_acknowledged: string[];
    override_to_proceed_on_no_go: boolean;
    override_reason: string | null;
    signed_at: string;
  } | null;
}

export type PhaseTransitionReason =
  | "initialization"
  | "auto_arm_initialization"
  | "free_flight_initialization"
  | "preflight_complete"
  | "armed_commanded"
  | "launch_acceleration_confirmed"
  | "launch_hold_elapsed"
  | "burnout_confirmed"
  | "burnout_hold_near_space"
  | "burnout_hold_coast"
  | "terminal_range_reached"
  | "terminal_altitude_reached"
  | "near_space_boundary_reached"
  | "exoatmosphere_boundary_reached"
  | "apogee_confirmed"
  | "apogee_hold_elapsed"
  | "descent_terminal_altitude"
  | "impact_prep_altitude"
  | "impact_altitude"
  | "impact_hold_elapsed"
  | "stage_separation_complete"
  | "navigation_failure"
  | "external_safety_request";

export interface TelemetryFrame {
  t: number;
  /** Height above the flight's launch pad, metres (not absolute MSL/HAE). */
  alt: number | null;
  speed: number | null;
  vz: number | null;
  g: number | null;
  q: number | null;
  thrust: number | null;
  pitch: number | null;
  roll: number | null;
  yaw: number | null;
  lat: number | null;
  lon: number | null;
  phase: string;
  /** Plant/air-data Mach truth; never derived by the operator client. */
  mach?: number | null;
  /** Plant/air-data speed-of-sound context in m/s. */
  speed_of_sound?: number | null;
  /** Body-axis rates [p, q, r] in rad/s. */
  omega_body?: [number, number, number] | null;
  /** Actual post-actuator fin positions in radians. */
  fin_deflections?: number[] | null;
  /**
   * J-TTS Phase 1 (2026-06-23) — server-authoritative provenance flag.
   * Mirrors the Pydantic `TelemetryFrame.mock` field on the backend.
   * `true` marks synthetic/demo data. `false` alone does not prove a
   * physical source; only the authenticated binary board endpoint can
   * assign `source='hardware'` (Rule #36).
   */
  mock?: boolean;
  source?: "hardware" | "sim" | "demo" | "replay" | "unknown";
  nav_health?: "uninitialized" | "healthy" | "degraded" | "failed" | null;
  nav_state_valid?: boolean | null;
  nav_failure_reason?: string | null;
  nav_failure_reason_code?: number | null;
  nav_reset_count?: number | null;
  nav_failed_ticks?: number | null;
  bridge_schema_version?: number | null;
  board_sample_time_us?: number | null;
  phase_start_time_s?: number | null;
  phase_epoch?: number | null;
  phase_transition_reason?: PhaseTransitionReason | null;
  phase_transition_reason_code?: number | null;
  burnout_evidence?:
    | "none"
    | "thrust_and_acceleration"
    | "scheduled_time_and_acceleration"
    | null;
  burnout_evidence_code?: number | null;
  burnout_accel_body_x_m_s2?: number | null;
  burnout_threshold_m_s2?: number | null;
  /** Launch-local ground velocity; omitted by scalar-speed-only radios/logs. */
  vel_n?: number | null;
  vel_e?: number | null;
  vel_d?: number | null;
}

export interface ReleaseVectorNed {
  north_m_s: number;
  east_m_s: number;
  down_m_s: number;
}

export interface RecordedLaunchPose {
  available: boolean;
  reason: string | null;
  flight_id: string;
  sample_index: number | null;
  sample_time_s: number | null;
  heading_deg: number | null;
  pitch_deg: number | null;
  roll_deg: number | null;
  speed_m_s: number | null;
  release_vector_ned_m_s: ReleaseVectorNed | null;
  release_vector_reason: string | null;
  provenance: "hardware" | "sim" | "demo" | "replay" | "unknown";
  derivation: string;
}

/**
 * J-CAR Phase 1 (2026-06-27) — vehicle-emitted CAL load result.
 *
 * Mirrors `py_glue/m13_py/server/gcs.py::CalLoadResultFrame` (Pydantic).
 * Emitted once at boot after `apply_calibration`. The GCS surfaces
 * this as a receipt + the checklist auto-promoter uses it to verify
 * A03 ("IMU calibration current").
 *
 * Status values:
 *   Ok                   — CAL loaded + signature verified + struct valid
 *   UninitializedFlash   — no CAL record in flash; identity calibration
 *   SignatureUnverified  — CAL record present but signature failed
 *   StructuralInvalid    — CAL record header / CRC32 invalid
 */
export type CalLoadResultStatus =
  | "Ok"
  | "UninitializedFlash"
  | "SignatureUnverified"
  | "StructuralInvalid";

export interface CalLoadResultFrame {
  boot_timestamp_us: number;
  status: CalLoadResultStatus;
  cal_key_fingerprint: string;
  gyro_applied_bias: [number, number, number];
  accel_applied_bias: [number, number, number];
  mag_applied_hard_iron: [number, number, number];
  bsp_verifier_name: string;
}

export type WsMessage =
  | { type: "joined"; flight: FlightDetail }
  | {
      type: "status";
      status: FlightStatus;
      by?: string;
      reason?: string;
      ts?: string;
    }
  | { type: "telemetry"; data: TelemetryFrame }
  // J-CAR Phase 1 (2026-06-27) — CAL load result frame from boot.
  // Surfaces on the GCS as a receipt + auto-promotes A03.
  | { type: "cal_load_result"; data: CalLoadResultFrame }
  | {
      type: "cal_load_result_invalidated";
      data: { flight_id: string; reason: string };
    }
  | {
      type: "command";
      action: string;
      by: string;
      payload?: Record<string, unknown>;
    }
  | { type: "anomaly"; level: "warning" | "critical"; detail: string }
  | { type: "error"; detail: string };

// ── REST ────────────────────────────────────────────────────────────────────

/**
 * Upload a real-flight black-box CSV. The flight lands in `recovered`
 * status with the standard analysis / diagnose pipeline immediately
 * available. Required CSV columns: t, alt, speed.
 */
export async function uploadRealFlight(opts: {
  file: File;
  rocketId: string;
  missionName: string;
  launchSite?: LaunchSite;
  geofenceRadiusM?: number;
}): Promise<FlightSummary & { uploadSamples: number; filename: string }> {
  const fd = new FormData();
  fd.append("file", opts.file);
  fd.append("rocketId", opts.rocketId);
  fd.append("missionName", opts.missionName);
  if (opts.launchSite) {
    fd.append("launchLat", String(opts.launchSite.lat));
    fd.append("launchLon", String(opts.launchSite.lon));
    fd.append("launchAlt", String(opts.launchSite.alt));
  }
  if (opts.geofenceRadiusM !== undefined) {
    fd.append("geofenceRadiusM", String(opts.geofenceRadiusM));
  }
  const res = await api.post("/gcs/flights/upload", fd, {
    headers: { "Content-Type": "multipart/form-data" },
  });
  return res.data;
}

export async function listFlights(opts?: {
  status?: FlightStatus;
  limit?: number;
}): Promise<FlightSummary[]> {
  const params: Record<string, string> = {};
  if (opts?.status) params.status = opts.status;
  if (opts?.limit) params.limit = String(opts.limit);
  const res = await api.get<FlightSummary[]>("/gcs/flights", { params });
  return res.data;
}

export async function getFlight(id: string): Promise<FlightDetail> {
  const res = await api.get<FlightDetail>(`/gcs/flights/${id}`);
  return res.data;
}

export async function getRecordedLaunchPose(
  id: string,
): Promise<RecordedLaunchPose> {
  const res = await api.get<RecordedLaunchPose>(
    `/gcs/flights/${id}/diagnostics/launch-pose`,
  );
  return res.data;
}

// J-17.1 — Pre-launch checklist canonical schema (server-authoritative).
// The Vue view fetches this list rather than hard-coding it so adding /
// renaming items is a backend-only change. ``version`` is stamped into
// every audit row by the registry — see ``preflight_checklist.py``.
export interface ChecklistItemSpec {
  id: string;
  label: string;
  detail: string;
  category: "vehicle" | "mission" | "avionics" | "range";
  criticality: "go" | "advisory";
}

export interface ChecklistSchema {
  version: string;
  totalItems: number;
  categories: ChecklistItemSpec["category"][];
  items: ChecklistItemSpec[];
}

export async function getChecklistSchema(): Promise<ChecklistSchema> {
  const res = await api.get<ChecklistSchema>(`/gcs/checklist/items`);
  return res.data;
}

export async function ingestTelemetry(
  id: string,
  frame: Partial<TelemetryFrame>,
): Promise<void> {
  await api.post(`/gcs/flights/${id}/telemetry`, frame);
}

/**
 * J-CAR Phase 1 (2026-06-27) — CAL load result ingest.
 *
 * Bench / sim emitter forwards the vehicle-emitted CalLoadResultFrame
 * to the server at boot. The server broadcasts to every WS subscriber
 * + auto-promotes checklist A03 when status=Ok.
 */
export async function ingestCalLoadResult(
  id: string,
  frame: CalLoadResultFrame,
): Promise<void> {
  await api.post(`/gcs/flights/${id}/cal-load-result`, frame);
}

/**
 * Run the C++17 6-DOF simulator and pipe its snapshots into the flight's
 * telemetry stream. Returns counts once the run completes.
 */
export async function runEngine(
  id: string,
  opts: {
    preset?: string;
    dt?: number;
    duration?: number;
    historyMinDt?: number;
    launchPitchDeg?: number;
    launchHeadingDeg?: number;
  } = {},
): Promise<{
  snapshots: number;
  anomalies: number;
  final_time: number;
  flight_phase: number;
}> {
  const body = {
    preset: opts.preset ?? "single_stage_tactical",
    dt: opts.dt ?? DEFAULT_SIM_DT_S,
    duration: opts.duration ?? 60,
    history_min_dt: opts.historyMinDt ?? 0.05,
    stop_on_ground_impact: true,
    launch_pitch_deg: opts.launchPitchDeg ?? 90,
    launch_heading_deg: opts.launchHeadingDeg ?? 0,
    initial_speed_m_s: 0,
  };
  const res = await api.post(`/gcs/flights/${id}/run-engine`, body);
  return res.data;
}

export async function recordLastKnown(
  id: string,
  body: {
    lat: number;
    lon: number;
    alt: number;
    source?: "telemetry" | "rdf" | "visual";
  },
): Promise<FlightSummary> {
  const res = await api.post<FlightSummary>(
    `/gcs/flights/${id}/recovery/last-known`,
    body,
  );
  return res.data;
}

/**
 * Fetch every telemetry frame ever recorded for a flight (post-flight replay).
 */
export async function fetchTelemetryLog(
  id: string,
): Promise<{ frames: TelemetryFrame[]; count: number }> {
  const res = await api.get<{ frames: TelemetryFrame[]; count: number }>(
    `/gcs/flights/${id}/telemetry-log`,
  );
  return res.data;
}

export interface FlightEvent {
  ts: string;
  type: string;
  [k: string]: unknown;
}

// ── Post-flight analysis ───────────────────────────────────────────────────

export interface FlightRecommendation {
  severity: "info" | "advice" | "warn";
  title: string;
  detail: string;
  action: string | null;
  tags: string[];
}

export interface FlightAnalysisReport {
  sampleCount: number;
  durationS: number;
  peakAltitudeM: number;
  apogeeT: number | null;
  maxSpeedMps: number;
  maxG: number;
  maxQpa: number;
  maxPitchDevDeg: number;
  boostDurationS: number | null;
  impulseProxy: number;
  rmsPitchDevDeg: number;
  phaseTimeline: { phase: string; t0: number; t1: number }[];
  recommendations: FlightRecommendation[];
}

/** Compute KPIs + smart recommendations from the black-box CSV. */
export async function fetchAnalysis(id: string): Promise<FlightAnalysisReport> {
  const res = await api.get<FlightAnalysisReport>(
    `/gcs/flights/${id}/analysis`,
  );
  return res.data;
}

// ── Diagnostic + auto-tuning ───────────────────────────────────────────────

export interface MetricDelta {
  key: string;
  real: number | null;
  expected: number | null;
  delta: number | null;
  deltaPct: number | null;
}

export interface PhaseDelta {
  phase: string;
  realDurationS: number;
  expectedDurationS: number;
  realPeakAlt: number;
  expectedPeakAlt: number;
  realPeakSpeed: number;
  expectedPeakSpeed: number;
}

export interface SuggestedAction {
  paramKey: string;
  direction: number;
  rationale: string;
  confidence: number;
}

export interface DiagnosticFailure {
  code: string;
  title: string;
  detail: string;
  severity: "info" | "advice" | "warn";
  rootCause: "propulsion" | "aero" | "gnc" | "mass" | "wind" | "structure";
  confidence: number;
  evidence: string[];
  suggestedActions: SuggestedAction[];
}

export interface DiagnosticReport {
  sampleCountReal: number;
  sampleCountExpected: number;
  metrics: MetricDelta[];
  phases: PhaseDelta[];
  failures: DiagnosticFailure[];
  summary: string;
}

export interface ExpectedRunSpec {
  preset: string;
  dt?: number;
  duration?: number;
  history_min_dt?: number;
  stop_on_ground_impact?: boolean;
  launch_pitch_deg?: number;
  launch_heading_deg?: number;
  initial_speed_m_s?: number;
  wind_ned?: [number, number, number];
}

/** Compare a flight's real telemetry against an expected (nominal) trajectory. */
export async function diagnoseFlight(
  flightId: string,
  body: { expectedFlightId?: string; expectedRun?: ExpectedRunSpec },
): Promise<DiagnosticReport> {
  const res = await api.post<DiagnosticReport>(
    `/gcs/flights/${flightId}/diagnose`,
    body,
  );
  return res.data;
}

export interface PatchEntry {
  paramKey: string;
  label: string;
  unit: string;
  category: "gnc" | "aero" | "mass" | "propulsion" | "structure";
  before: number;
  after: number;
  delta: number;
  deltaPct: number;
  confidence: number;
  rationale: string;
  sourceFailures: string[];
}

export interface TuningPatch {
  safetyFactor: number;
  minConfidence: number;
  summary: string;
  entries: PatchEntry[];
  skipped: { paramKey: string; reason: string; confidence?: number }[];
}

export interface MetricPrediction {
  key: string;
  real: number | null;
  expected: number | null;
  gapBeforePct: number | null;
  predictedAfter: number | null;
  gapAfterPct: number | null;
  improvementPct: number | null;
}

export interface VerificationReport {
  overallImprovementPct: number;
  overallGapBeforePct: number;
  overallGapAfterPct: number;
  verdict:
    | "no_change"
    | "strong_improvement"
    | "modest_improvement"
    | "neutral"
    | "regression_risk";
  note: string;
  contributingParams: string[];
  metrics: MetricPrediction[];
}

export interface TuningPatchResponse {
  diagnostic: DiagnosticReport;
  patch: TuningPatch;
  verification: VerificationReport;
}

// ── Iterative auto-tune ────────────────────────────────────────────────────

export interface IterationStep {
  iteration: number;
  diagnostic: DiagnosticReport;
  patch: TuningPatch;
  verification: VerificationReport;
  cumulativeParams: Record<string, number>;
  overallGapBeforePct: number;
  overallGapAfterPct: number;
}

export interface IterativeReport {
  converged: boolean;
  iterations: IterationStep[];
  finalCumulativeParams: Record<string, number>;
  initialGapPct: number;
  finalGapPct: number;
  totalImprovementPct: number;
  note: string;
}

export async function autoTune(
  flightId: string,
  body: {
    diagnostic?: DiagnosticReport;
    expectedFlightId?: string;
    expectedRun?: ExpectedRunSpec;
    safetyFactor?: number;
    minConfidence?: number;
    maxIterations?: number;
    gapTolerancePct?: number;
    paramBlocklist?: string[];
  },
): Promise<{ diagnostic: DiagnosticReport; iterative: IterativeReport }> {
  const res = await api.post<{
    diagnostic: DiagnosticReport;
    iterative: IterativeReport;
  }>(`/gcs/flights/${flightId}/auto-tune`, body);
  return res.data;
}

// ── Plain-language narration ───────────────────────────────────────────────

export interface FlightNarrative {
  headline: string;
  paragraphs: string[];
  nextSteps: string[];
  confidence: number;
  locale: "en" | "ar";
}

export async function narrateFlight(
  flightId: string,
  body: {
    diagnostic: DiagnosticReport;
    patch?: TuningPatch;
    verification?: VerificationReport;
    locale?: "en" | "ar";
  },
): Promise<FlightNarrative> {
  const res = await api.post<FlightNarrative>(
    `/gcs/flights/${flightId}/narrate`,
    body,
  );
  return res.data;
}

// ── Sensitivity sweeps ─────────────────────────────────────────────────────

export interface SensitivityCoefficient {
  paramKey: string;
  metric: string;
  coefficient: number;
  rSquared: number;
  samples: number;
}

export interface SensitivitySweepReport {
  paramKey: string;
  baselineValue: number;
  grid: number[];
  metricResponses: Record<string, number[]>;
  coefficients: SensitivityCoefficient[];
}

export async function listSensitivityKnobs(): Promise<string[]> {
  const res = await api.get<{ knobs: string[] }>("/gcs/sensitivity-knobs");
  return res.data.knobs;
}

export async function runSensitivitySweep(body: {
  paramKey: string;
  samplesPerSide?: number;
  expectedRun?: ExpectedRunSpec;
}): Promise<SensitivitySweepReport> {
  const res = await api.post<SensitivitySweepReport>(
    "/gcs/sensitivity-sweep",
    body,
  );
  return res.data;
}

// ── Smart Tuner Studio ─────────────────────────────────────────────────────

export interface TunerKnob {
  paramKey: string;
  label: string;
  unit: string;
  category: string;
  value: number;
  minValue: number;
  maxValue: number;
  step: number;
  sensitiveTo: string[];
}

export interface TunerMetric {
  key: string;
  label: string;
}

export interface TunerKnobBound {
  paramKey: string;
  low: number;
  high: number;
}

export interface TunerConstraint {
  metric: string;
  op: "<=" | "<" | ">=" | ">" | "==";
  value: number;
}

export interface TunerCandidate {
  index: number;
  gains: Record<string, number>;
  metrics: Record<string, number>;
  score: number;
  feasible: boolean;
  constraintViolations: string[];
  pareto: boolean;
}

export interface TunerSearchReport {
  objectiveMetric: string;
  objectiveDirection: "minimize" | "maximize";
  constraints: TunerConstraint[];
  iterations: number;
  strategy: string;
  seed: number;
  baselineMetrics: Record<string, number>;
  candidates: TunerCandidate[];
  topK: number[];
  paretoIndices: number[];
  note: string;
}

export async function listTunerKnobs(): Promise<TunerKnob[]> {
  const res = await api.get<{ knobs: TunerKnob[] }>("/gcs/tuner/knobs");
  return res.data.knobs;
}

export async function listTunerMetrics(): Promise<TunerMetric[]> {
  const res = await api.get<{ metrics: TunerMetric[] }>("/gcs/tuner/metrics");
  return res.data.metrics;
}

export async function runTunerSearch(
  flightId: string,
  body: {
    diagnostic?: DiagnosticReport;
    expectedFlightId?: string;
    expectedRun?: ExpectedRunSpec;
    objectiveMetric: string;
    objectiveDirection?: "minimize" | "maximize";
    searchSpace: TunerKnobBound[];
    constraints?: TunerConstraint[];
    iterations?: number;
    seed?: number;
  },
): Promise<{ diagnostic: DiagnosticReport; search: TunerSearchReport }> {
  const res = await api.post<{
    diagnostic: DiagnosticReport;
    search: TunerSearchReport;
  }>(`/gcs/flights/${flightId}/tuner/search`, body);
  return res.data;
}

export async function applyTunerCandidate(
  flightId: string,
  gains: Record<string, number>,
): Promise<{
  flightId: string;
  yamlDiff: string;
  gains: Record<string, number>;
}> {
  const res = await api.post<{
    flightId: string;
    yamlDiff: string;
    gains: Record<string, number>;
  }>(`/gcs/flights/${flightId}/tuner/apply`, { gains });
  return res.data;
}

/** Generate a parameter patch from the diagnostic findings. */
export async function fetchTuningPatch(
  flightId: string,
  body: {
    diagnostic?: DiagnosticReport;
    expectedFlightId?: string;
    expectedRun?: ExpectedRunSpec;
    safetyFactor?: number;
    minConfidence?: number;
    paramBlocklist?: string[];
  },
): Promise<TuningPatchResponse> {
  const res = await api.post<TuningPatchResponse>(
    `/gcs/flights/${flightId}/tuning-patch`,
    body,
  );
  return res.data;
}

// ── Multi-flight comparison ────────────────────────────────────────────────

export interface ComparisonColumn {
  flightId: string;
  missionName: string;
  rocketId: string;
  status: string;
  createdAt: string;
  report: FlightAnalysisReport;
}

export interface DeltaCell {
  value: number | null;
  delta: number | null;
  deltaPct: number | null;
}

export interface ComparisonDeltaRow {
  key: string;
  values: DeltaCell[];
}

export interface ComparisonRecommendationSummary {
  title: string;
  severity: "info" | "advice" | "warn";
  tags: string[];
  action: string | null;
  fired_in: string[];
}

export interface ComparisonReport {
  columns: ComparisonColumn[];
  deltas: ComparisonDeltaRow[];
  recommendationsSummary: ComparisonRecommendationSummary[];
}

/** Compare 2..6 flights side-by-side (deltas vs the first as baseline). */
export async function fetchComparison(
  ids: string[],
): Promise<ComparisonReport> {
  if (ids.length < 2 || ids.length > 6) {
    throw new Error("Pick between 2 and 6 flights to compare");
  }
  const res = await api.get<ComparisonReport>("/gcs/comparison", {
    params: { ids: ids.join(",") },
  });
  return res.data;
}

// ── Paired Monte Carlo statistics (R3.11.4) ────────────────────────────────

/** Per-KPI paired t-test result. ``null`` fields indicate the stat could not
 *  be computed (e.g. ``n < 2`` for inferential stats). */
export interface PairedMcKpi {
  key: string;
  label: string;
  unit: string;
  n: number;
  meanA: number | null;
  stdA: number | null;
  meanB: number | null;
  stdB: number | null;
  meanDelta: number | null;
  stdDelta: number | null;
  tStat: number | null;
  df: number | null;
  pValue: number | null;
  cohensDPaired: number | null;
  ci95Low: number | null;
  ci95High: number | null;
  significant5pct: boolean | null;
  skippedPairs: number;
}

export interface PairedMcGroupRef {
  flightId: string;
  missionName: string;
  rocketId: string;
}

export interface PairedMcReport {
  nPairsRequested: number;
  nPairsUsed: number;
  groupAIds: string[];
  groupBIds: string[];
  groupA: PairedMcGroupRef[];
  groupB: PairedMcGroupRef[];
  kpis: PairedMcKpi[];
  warnings: string[];
}

/**
 * Paired Monte Carlo statistics between two equal-length flight groups.
 *
 * Pairs are formed positionally — flight ``groupA[i]`` is paired with
 * ``groupB[i]``. The caller is responsible for ensuring the underlying
 * simulations used the same dispersion seeds. The endpoint enforces equal
 * length and 2 ≤ n ≤ 50 pairs.
 *
 * @req SR-CMP-PMC-001, SR-CMP-PMC-002, SR-CMP-PMC-003
 */
export async function fetchPairedMc(
  groupA: string[],
  groupB: string[],
): Promise<PairedMcReport> {
  if (groupA.length !== groupB.length) {
    throw new Error("Groups must have equal length");
  }
  if (groupA.length < 2) {
    throw new Error("Paired Monte Carlo requires at least 2 pairs");
  }
  if (groupA.length > 50) {
    throw new Error("Paired Monte Carlo capped at 50 pairs per group");
  }
  const res = await api.get<PairedMcReport>("/gcs/comparison/paired_mc", {
    params: { group_a: groupA.join(","), group_b: groupB.join(",") },
  });
  return res.data;
}

// ── PDF export (R3.11.5) ───────────────────────────────────────────────────

/**
 * Build the comparison PDF URL (absolute, with the API base prefix).
 *
 * The PDF endpoint requires auth, so the caller must download via
 * ``downloadComparisonPdf`` (sends the Bearer token) rather than using a
 * native ``<a download>`` anchor.
 *
 * @req SR-CMP-PDF-001
 */
export function comparisonPdfUrl(
  ids: string[],
  paired?: { groupA: string[]; groupB: string[] },
): string {
  const params = new URLSearchParams({ ids: ids.join(",") });
  if (paired) {
    if (paired.groupA.length !== paired.groupB.length) {
      throw new Error("paired groups must have equal length");
    }
    params.set("group_a", paired.groupA.join(","));
    params.set("group_b", paired.groupB.join(","));
  }
  return `/api/gcs/comparison/pdf?${params.toString()}`;
}

export interface ComparisonPdfBlob {
  blob: Blob;
  filename: string;
  canonicalSha256: string | null;
}

/**
 * Fetch the comparison PDF as a Blob (with auth) plus the canonical SHA-256
 * header so reviewers can quote it without re-fetching the source JSON.
 *
 * @req SR-CMP-PDF-001, SR-CMP-PDF-002
 */
export async function downloadComparisonPdf(
  ids: string[],
  paired?: { groupA: string[]; groupB: string[] },
): Promise<ComparisonPdfBlob> {
  const res = await api.get(comparisonPdfUrl(ids, paired), {
    responseType: "blob",
  });
  // The Authorization interceptor already injected the bearer token on the
  // request. Extract the canonical SHA from the response headers (axios
  // lower-cases header names per the platform default).
  const headerSha =
    (res.headers as Record<string, string | undefined>)[
      "x-jihad-canonical-sha256"
    ] ?? null;
  const disposition =
    (res.headers as Record<string, string | undefined>)[
      "content-disposition"
    ] ?? "";
  const match = /filename="([^"]+)"/.exec(disposition);
  const filename = match?.[1] ?? "jihad_comparison.pdf";
  return {
    blob: res.data as Blob,
    filename,
    canonicalSha256: headerSha,
  };
}

/** Fetch the events log (transitions + commands + anomalies). */
export async function fetchEvents(
  id: string,
): Promise<{ events: FlightEvent[]; count: number }> {
  const res = await api.get<{ events: FlightEvent[]; count: number }>(
    `/gcs/flights/${id}/events`,
  );
  return res.data;
}

export function blackboxUrl(id: string): string {
  // FileResponse — caller can window.open(...) to download.
  return `/api/gcs/flights/${id}/blackbox`;
}

export function trackKmlUrl(id: string): string {
  // KML body — caller fetches with auth header then triggers a Blob download.
  return `/api/gcs/flights/${id}/track.kml`;
}

// ── WebSocket — multi-client live stream ───────────────────────────────────

export interface GcsStreamHandle {
  close(): void;
}

/**
 * Subscribe to a flight's live stream with automatic reconnect.
 *
 * Backoff: 1s → 2s → 4s → 8s → 16s → 30s, capped. Resets on a successful
 * `joined` frame. Each frame is forwarded to `onMessage`; lifecycle events
 * fire via `onOpen`/`onClose` so the UI can paint a status pill.
 */
export function streamFlight(
  flightId: string,
  handlers: {
    onMessage: (msg: WsMessage) => void;
    onOpen?: () => void;
    onClose?: (code: number) => void;
  },
): GcsStreamHandle {
  let ws: WebSocket | null = null;
  let closed = false;
  let attempt = 0;

  function connect() {
    if (closed) return;
    const tok = getAuthToken();
    const url = `${wsUrl(`/ws/gcs/${flightId}`).replace("/ws/gcs/", "/api/gcs/ws/")}?token=${encodeURIComponent(tok ?? "")}`;
    ws = new WebSocket(url);
    ws.addEventListener("open", () => {
      attempt = 0;
      handlers.onOpen?.();
    });
    ws.addEventListener("message", (ev) => {
      try {
        handlers.onMessage(JSON.parse(ev.data) as WsMessage);
      } catch {
        /* ignore malformed frames */
      }
    });
    ws.addEventListener("close", (ev) => {
      handlers.onClose?.(ev.code);
      if (closed) return;
      const delay = Math.min(30_000, 1000 * 2 ** attempt);
      attempt = Math.min(attempt + 1, 5);
      setTimeout(connect, delay);
    });
    ws.addEventListener("error", () => {
      try {
        ws?.close();
      } catch {
        /* ignore */
      }
    });
  }

  connect();
  return {
    close() {
      closed = true;
      try {
        ws?.close();
      } catch {
        /* ignore */
      }
    },
  };
}
