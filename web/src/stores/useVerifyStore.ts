/**
 * Pinia store backing Stage 5 — Verify.
 *
 * Phase 13 J-13.4 rewires this store to drive the real orchestrator
 * exposed at ``/api/verify/*``. The legacy mock/Celery stub paths are
 * gone; each suite run is now a real backend job and the draft holds
 * the aggregated report + audit row id so Stage 5.5 Review can sign
 * a genuine artifact.
 */
import { defineStore } from "pinia";
import { computed, ref, watch } from "vue";
import type {
  SuiteId,
  SuiteResult,
  SuiteStatus,
  VerifyDraft,
  VerifyIssue,
} from "@/types/verify";
import { freshSuiteResult, freshVerifyDraft } from "@/types/verify";
import * as verifyApi from "@/api/verify";
import { useVehicleStore } from "./useVehicleStore";
import { useSimulationScenarioStore } from "./useSimulationScenarioStore";
import { useGncStore } from "./useGncStore";
import { resolveLineagePresetId } from "@/composers/lineage";

const STORAGE_KEY = "jihad.verify.draft.v1";

// One end-to-end deadline governs both transports. WebSocket is an
// optimisation; REST polling is the authority-preserving recovery path.
export const VERIFY_WS_OPEN_TIMEOUT_MS = 5_000;
export const VERIFY_WS_SILENCE_TIMEOUT_MS = 15_000;
export const VERIFY_POLL_INTERVAL_MS = 250;
export const VERIFY_JOB_TIMEOUT_MS = 120_000;
const VERIFY_AGGREGATE_SUITES: readonly SuiteId[] = [
  "property",
  "differential",
  "sentinel",
  "sanitizer",
];

interface ActiveVerifyRun {
  token: number;
  jobId: string | null;
  suites: readonly SuiteId[];
  aggregate: boolean;
  startedAt: string;
  deadlineAtMs: number;
}

function cloneSuiteResult(result: SuiteResult): SuiteResult {
  return {
    ...result,
    metrics: { ...result.metrics },
    issues: result.issues.map((issue) => ({ ...issue })),
  };
}

function delay(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function assertAggregateReportIdentity(
  report: verifyApi.VerifyJobReport,
  expectedJobId: string,
): void {
  const suiteIds = report.suites.map((suite) => suite.suite);
  const uniqueSuiteIds = new Set(suiteIds);
  const exactSuiteSet =
    report.job_id === expectedJobId &&
    suiteIds.length === VERIFY_AGGREGATE_SUITES.length &&
    uniqueSuiteIds.size === suiteIds.length &&
    VERIFY_AGGREGATE_SUITES.every((suite) => uniqueSuiteIds.has(suite));
  if (!exactSuiteSet) {
    throw new Error(
      `Verify aggregate identity mismatch for job ${expectedJobId}; the durable report must contain each of the four suites exactly once.`,
    );
  }
}

async function withTimeout<T>(
  promise: Promise<T>,
  timeoutMs: number,
  message: string,
): Promise<T> {
  let timer: ReturnType<typeof setTimeout> | null = null;
  try {
    return await Promise.race([
      promise,
      new Promise<never>((_, reject) => {
        timer = setTimeout(() => reject(new Error(message)), timeoutMs);
      }),
    ]);
  } finally {
    if (timer !== null) clearTimeout(timer);
  }
}

/**
 * Load + migrate the persisted draft.
 *
 * Migration: pre-J-13.4 builds stored the sanitizer suite under a
 * ``tsan`` key. We read that into the new ``sanitizer`` slot and drop
 * any extra ``tsan`` field so the shape matches ``freshVerifyDraft``.
 */
function load(): VerifyDraft {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (!raw) return freshVerifyDraft();
    const parsed = JSON.parse(raw) as {
      createdAt?: string;
      lastEditedAt?: string;
      lastAggregateJobId?: string | null;
      lastOverallStatus?: SuiteStatus | null;
      lastAuditId?: string | null;
      acceptanceTargets?: {
        riseTimeMaxS?: number | null;
        settlingTimeMaxS?: number | null;
        commandToMotionLagMaxMs?: number | null;
      };
      fleetAcceptance?: {
        jobId?: string | null;
        status?: VerifyDraft["fleetAcceptance"]["status"];
        failedCells?: number;
        error?: string | null;
      };
      fleetAcceptanceFailCount?: number | null;
      suites?: Record<string, Partial<SuiteResult> | undefined>;
    };
    const out = freshVerifyDraft();
    if (parsed.createdAt) out.createdAt = parsed.createdAt;
    if (parsed.lastEditedAt) out.lastEditedAt = parsed.lastEditedAt;
    if (parsed.lastAggregateJobId)
      out.lastAggregateJobId = parsed.lastAggregateJobId;
    if (parsed.lastOverallStatus)
      out.lastOverallStatus = parsed.lastOverallStatus;
    if (parsed.lastAuditId) out.lastAuditId = parsed.lastAuditId;
    if (parsed.acceptanceTargets) {
      const targets = parsed.acceptanceTargets;
      out.acceptanceTargets = {
        riseTimeMaxS:
          typeof targets.riseTimeMaxS === "number"
            ? targets.riseTimeMaxS
            : null,
        settlingTimeMaxS:
          typeof targets.settlingTimeMaxS === "number"
            ? targets.settlingTimeMaxS
            : null,
        commandToMotionLagMaxMs:
          typeof targets.commandToMotionLagMaxMs === "number"
            ? targets.commandToMotionLagMaxMs
            : null,
      };
    }
    if (parsed.fleetAcceptance?.jobId) {
      out.fleetAcceptance = {
        jobId: parsed.fleetAcceptance.jobId,
        status: parsed.fleetAcceptance.status ?? "error",
        failedCells: parsed.fleetAcceptance.failedCells ?? 0,
        error: parsed.fleetAcceptance.error ?? null,
      };
    } else if (typeof parsed.fleetAcceptanceFailCount === "number") {
      // Legacy count had no durable job identity and can never authorize a
      // new signature. Preserve only an explicit blocking state.
      out.fleetAcceptance = {
        jobId: null,
        status: parsed.fleetAcceptanceFailCount > 0 ? "fail" : "error",
        failedCells: parsed.fleetAcceptanceFailCount,
        error:
          "Legacy Fleet result has no durable server job; re-run Fleet Acceptance.",
      };
    }
    // Signing authority is deliberately never restored from localStorage.
    // ``hydrateFromServer`` must re-fetch a cryptographically validated
    // durable report before the lock CTA can become armed (Rule #66).
    const suites = parsed.suites ?? {};
    for (const key of ["property", "differential", "sentinel"] as const) {
      const s = suites[key];
      if (s) out.suites[key] = { ...freshSuiteResult(), ...s };
    }
    // Migration — old ``tsan`` name.
    const migrated = suites["sanitizer"] ?? suites["tsan"];
    if (migrated) out.suites.sanitizer = { ...freshSuiteResult(), ...migrated };
    return out;
  } catch {
    return freshVerifyDraft();
  }
}

/** Map a backend ``SuiteReport`` to the store's ``SuiteResult`` shape. */
function reportToResult(
  report: verifyApi.SuiteReport,
  startedAt: string,
): SuiteResult {
  const status = report.status as SuiteStatus;
  const now = new Date().toISOString();
  return {
    status,
    total: report.cases_total,
    passed: report.cases_passed,
    failed: report.cases_failed,
    skipped: report.cases_skipped,
    durationSec: Math.round((report.duration_s ?? 0) * 100) / 100,
    startedAt,
    endedAt: now,
    note: report.summary ?? null,
    metrics: (report.metrics as Record<string, unknown>) ?? {},
    issues: (report.issues as VerifyIssue[]) ?? [],
    jobId: null,
  }
}

function extractVerifyError(error: unknown): string {
  const candidate = error as {
    response?: { data?: { detail?: { message?: unknown } | string } }
  }
  const detail = candidate.response?.data?.detail
  if (typeof detail === 'string') return detail
  if (detail && typeof detail === 'object' && typeof detail.message === 'string') {
    return detail.message
  }
  return error instanceof Error ? error.message : String(error)
}

function extractVerifyErrorReason(error: unknown): string | null {
  const candidate = error as {
    response?: { data?: { detail?: { reason?: unknown } } }
  }
  const reason = candidate.response?.data?.detail?.reason
  return typeof reason === 'string' ? reason : null
}

export const useVerifyStore = defineStore('verify', () => {
  const draft = ref<VerifyDraft>(load())

  /** Last fetched aggregate report — used by Page 5.5. */
  const lastReport = ref<verifyApi.VerifyJobReport | null>(null)
  /** Last error surfaced by a run invocation (network/orchestrator). */
  const lastError = ref<string | null>(null)
  /** Currently-active job id — non-null while a run is in flight. */
  const activeJobId = ref<string | null>(null)
  /** Includes the enqueue round-trip, before a server job id exists. */
  const runInFlight = ref<boolean>(false)
  /** True only for the terminal-evidence retention quota (not active-job limits). */
  const retainedCapacityReached = ref<boolean>(false)
  const archivingCompletedJobs = ref<boolean>(false)
  const archiveCompletedJobsSucceeded = ref<boolean>(false)
  let activeRun: ActiveVerifyRun | null = null
  let nextRunToken = 1
  let runAuthorityPreparationInFlight = false

  // ── J-PIPELINE.STAGE5-UI — sign-report state ────────────────────────────
  /** True while a ``signReport`` POST is in flight — disables the button. */
  const signing = ref<boolean>(false)
  /**
   * Operator-facing error from the last ``signReport`` call.
   *
   * Mirrors the 4 backend 409 reasons (verify_not_passed / report not
   * ready / already signed / unknown job) plus transport errors. Cleared
   * whenever a fresh sign attempt starts so a successful retry doesn't
   * leave stale red text on screen.
   */
  const signError = ref<string | null>(null);
  /** Exact server-frozen bytes currently under operator review. */
  const signingPayload = ref<verifyApi.VerifySigningPayload | null>(null);
  const preparingSigningPayload = ref<boolean>(false);
  const signingAcknowledged = ref<boolean>(false);

  function clearSigningPreparation(): void {
    signingPayload.value = null;
    signingAcknowledged.value = false;
  }

  function setSigningAcknowledged(value: boolean): void {
    signingAcknowledged.value = value && signingPayload.value !== null;
  }

  function mirrorAcceptanceTargets(report: verifyApi.VerifyJobReport): void {
    const thresholds = report.gnc_acceptance?.thresholds;
    if (!thresholds) return;
    draft.value.acceptanceTargets = {
      riseTimeMaxS: thresholds.rise_time_max_s,
      settlingTimeMaxS: thresholds.settling_time_max_s,
      commandToMotionLagMaxMs: thresholds.command_to_motion_lag_max_ms,
    };
  }

  function mirrorFleetAcceptance(report: verifyApi.VerifyJobReport): void {
    const fleet = report.fleet_acceptance;
    if (!fleet) {
      draft.value.fleetAcceptance = {
        jobId: null,
        status: "error",
        failedCells: 0,
        error: "Signed Verify report has no durable Fleet Acceptance evidence.",
      };
      return;
    }
    draft.value.fleetAcceptance = {
      jobId: fleet.fleet_job_id,
      status: fleet.overall_pass
        ? "pass"
        : fleet.evaluation_status === "evaluated"
          ? "fail"
          : "error",
      failedCells: fleet.report?.n_fail ?? 0,
      error: fleet.blockers.length ? fleet.blockers.join("; ") : null,
    };
  }

  function persist() {
    try {
      const nonAuthoritativeDraft = {
        ...draft.value,
        lastSignedAt: null,
        lastSignedBy: null,
        lastSignedHash: null,
      };
      localStorage.setItem(STORAGE_KEY, JSON.stringify(nonAuthoritativeDraft));
    } catch {
      /* ignore */
    }
  }

  watch(
    draft,
    (next) => {
      next.lastEditedAt = new Date().toISOString();
      persist();
    },
    { deep: true },
  );

  /**
   * Shallow-merge a partial patch into the verify draft.
   *
   * J-R7.FINDING11-SIBLING (Rule #34 sandbox philosophy) — DELIBERATELY
   * no signed-draft guard. The verify draft does NOT carry its own
   * `signed_at` field; per Rule #34 only mission + vehicle stores
   * (which carry their OWN `signed_at`) freeze on sign. Verify, sim,
   * gnc, hardware, and validate drafts all stay editable for
   * sandbox experimentation. UI surfaces that visually disable
   * controls based on an upstream sign do so as a UX cue ONLY — the
   * store layer never rejects the mutation. Mirrors the same pattern
   * documented in useSimStore.ts + useGncStore.ts (Rule #23 — one
   * sandbox contract, every non-locked store follows it).
   */
  function update(patch: Partial<VerifyDraft>) {
    Object.assign(draft.value, patch);
  }

  function ensureCreated() {
    if (!draft.value.createdAt) {
      draft.value.createdAt = new Date().toISOString();
      persist();
    }
  }

  /**
   * Re-establish server authority after a reload.
   *
   * The backend validates the persisted hash, embedded Ed25519 signature,
   * and signed audit approval before returning a signed report. Until that
   * succeeds the local sign mirror remains empty, so stale browser storage
   * cannot authorize Mission lock.
   */
  async function hydrateFromServer(): Promise<void> {
    clearSigningPreparation();
    draft.value.lastSignedAt = null;
    draft.value.lastSignedBy = null;
    draft.value.lastSignedHash = null;
    lastReport.value = null;
    const jobId = draft.value.lastAggregateJobId;
    if (!jobId) return;

    try {
      const report = await verifyApi.getVerifyReport(jobId);
      assertAggregateReportIdentity(report, jobId);
      const startedAt = new Date(report.started_at * 1000).toISOString();
      lastReport.value = report;
      mirrorAcceptanceTargets(report);
      mirrorFleetAcceptance(report);
      draft.value.lastOverallStatus = report.overall_status;
      draft.value.lastAuditId = report.audit_id;
      for (const suiteReport of report.suites) {
        const id = suiteReport.suite as SuiteId;
        draft.value.suites[id] = {
          ...reportToResult(suiteReport, startedAt),
          jobId,
        };
      }
      if (
        report.signed_at != null &&
        report.signed_by != null &&
        report.signed_hash != null &&
        report.signature != null &&
        report.signing_public_key_b64 != null &&
        report.sign_audit_id != null
      ) {
        draft.value.lastSignedAt = report.signed_at;
        draft.value.lastSignedBy = report.signed_by;
        draft.value.lastSignedHash = report.signed_hash;
      }
      lastError.value = null;
    } catch (e) {
      const err = e as { response?: { status?: number } };
      if (err.response?.status === 404) {
        draft.value.lastAggregateJobId = null;
        draft.value.lastOverallStatus = null;
        draft.value.lastAuditId = null;
      }
      lastError.value = e instanceof Error ? e.message : String(e);
    }
  }

  // Kept for backwards compat with Differential page picker — the
  // golden-driven path is now superseded by the real backend Differential
  // suite but some views still bind the scenario id for audit metadata.
  const selectedGoldenScenarioId = ref<string | null>(null);
  function selectGoldenScenario(id: string | null): void {
    selectedGoldenScenarioId.value = id;
  }

  // ---------------------------------------------------------------------
  // Real-backend runners
  // ---------------------------------------------------------------------

  /**
   * Launch a verify job covering ``suites`` and stream updates into the
   * draft as WebSocket events arrive. Returns the job id immediately so
   * callers can correlate auditing / navigation.
   *
   * On transport errors (no backend, 5xx) the suites we asked for are
   * left in their previous state and ``lastError`` carries the detail.
   */
  async function runSuites(
    suites: readonly SuiteId[],
    extra: verifyApi.VerifyRunRequest = {},
  ): Promise<string | null> {
    if (runInFlight.value || activeRun !== null) {
      lastError.value = activeJobId.value
        ? `Verify job ${activeJobId.value} is still running. Wait for its terminal result before starting another suite.`
        : "A Verify job is being created. Wait for the server response before starting another suite.";
      return null;
    }

    const uniqueSuites = [...new Set(suites)];
    if (uniqueSuites.length === 0 || uniqueSuites.length !== suites.length) {
      lastError.value =
        "Verify requires a non-empty suite list with no duplicates.";
      return null;
    }

    lastError.value = null;
    retainedCapacityReached.value = false;
    archiveCompletedJobsSucceeded.value = false;
    const startedAt = new Date().toISOString();
    const previousSuites = new Map(
      uniqueSuites.map((id) => [id, cloneSuiteResult(draft.value.suites[id])]),
    );
    const context: ActiveVerifyRun = {
      token: nextRunToken++,
      jobId: null,
      suites: uniqueSuites,
      aggregate:
        uniqueSuites.length === VERIFY_AGGREGATE_SUITES.length &&
        VERIFY_AGGREGATE_SUITES.every((suite) => uniqueSuites.includes(suite)),
      startedAt,
      deadlineAtMs: Date.now() + VERIFY_JOB_TIMEOUT_MS,
    };
    activeRun = context;
    runInFlight.value = true;

    // Eagerly mark the targeted suites as running so the UI shows
    // progress instantly (the POST roundtrip is ~20ms even on local).
    for (const id of uniqueSuites) {
      draft.value.suites[id] = {
        ...freshSuiteResult(),
        status: "running",
        startedAt,
        note: "queued…",
      };
    }

    let created: verifyApi.VerifyJobCreated;
    try {
      created = await verifyApi.startVerifyJob({
        ...extra,
        suites: uniqueSuites,
      });
    } catch (e) {
      if (activeRun?.token === context.token) {
        for (const id of uniqueSuites) {
          draft.value.suites[id] = previousSuites.get(id)!;
        }
        lastError.value = extractVerifyError(e);
        retainedCapacityReached.value =
          extractVerifyErrorReason(e) === "verify_retained_capacity_limit";
        activeRun = null;
        activeJobId.value = null;
        runInFlight.value = false;
      }
      return null;
    }

    // Invalidate the old pin only after the server accepts and identifies
    // the replacement job. A rejected POST is transactionally read-only.
    draft.value.lastSignedAt = null;
    draft.value.lastSignedBy = null;
    draft.value.lastSignedHash = null;
    signError.value = null;
    clearSigningPreparation();

    context.jobId = created.job_id;
    activeJobId.value = created.job_id;
    for (const id of uniqueSuites) {
      draft.value.suites[id].jobId = created.job_id;
    }
    // Aggregate runs (>1 suite) stamp the aggregate id so Page 5.5 can
    // fetch the final report. Single-suite runs still write the job id
    // onto that suite slot for forensics.
    if (context.aggregate) {
      draft.value.lastAggregateJobId = created.job_id;
      draft.value.lastOverallStatus = null;
      draft.value.lastAuditId = null;
      lastReport.value = null;
    }

    void streamJob(context).catch((err: unknown) => {
      failActiveRun(context, extractVerifyError(err));
    });
    return created.job_id;
  }

  /**
   * Build the identity-bound Verify request from authoritative wizard state.
   *
   * A hard refresh restores durable ids before their server signature state.
   * Property, differential, and sentinel all fail closed on missing identity,
   * so posting during that hydration window creates a misleading 0/0 report.
   * Refresh incomplete identities here, at the shared action boundary, before
   * taking the request snapshot. Sanitizer is intentionally identity-free.
   */
  async function buildRunExtra(
    requireAcceptance = false,
    requireIdentity = false,
  ): Promise<verifyApi.VerifyRunRequest> {
    const vehicle = useVehicleStore();
    const mission = useSimulationScenarioStore();
    const gnc = useGncStore();
    const extra: verifyApi.VerifyRunRequest = {};

    const refreshes: Array<Promise<{ authority: string; ok: boolean }>> = [];
    if (
      requireIdentity &&
      vehicle.serverId != null &&
      (vehicle.signatureVerificationPending ||
        vehicle.signedAt == null ||
        vehicle.signedHash == null)
    ) {
      refreshes.push(
        vehicle
          .rehydrateServerRecord()
          .then((ok) => ({ authority: "vehicle", ok })),
      );
    }
    if (
      requireIdentity &&
      mission.serverId != null &&
      (mission.signedAt == null || mission.signedHash == null)
    ) {
      refreshes.push(
        mission
          .rehydrateServerRecord()
          .then((ok) => ({ authority: "mission", ok })),
      );
    }
    if (
      requireAcceptance &&
      gnc.serverId != null &&
      (gnc.signedAt == null || gnc.signedHash == null)
    ) {
      refreshes.push(
        gnc.rehydrateServerRecord().then((ok) => ({ authority: "GNC", ok })),
      );
    }
    const failedRefreshes = (await Promise.all(refreshes))
      .filter(({ ok }) => !ok)
      .map(({ authority }) => authority);
    if (failedRefreshes.length > 0) {
      throw new Error(
        `Could not refresh the authoritative signed ${failedRefreshes.join(" and ")} record before Verify. Restore the server connection, then retry.`,
      );
    }

    const vehicleIsSigned =
      vehicle.serverId != null &&
      vehicle.signedAt != null &&
      vehicle.signedHash != null;
    const missionIsSigned =
      mission.serverId != null &&
      mission.signedAt != null &&
      mission.signedHash != null;
    if (vehicleIsSigned) {
      extra.vehicle_id = vehicle.serverId;
    }
    if (missionIsSigned) {
      extra.simulation_scenario_id = mission.serverId;
    }
    const rocketId = resolveLineagePresetId(vehicle.draft);
    if (rocketId != null && rocketId !== "") {
      extra.rocket_id = rocketId;
    }
    if (requireIdentity) {
      const missingAuthorities: string[] = [];
      if (extra.rocket_id == null)
        missingAuthorities.push("catalog rocket lineage");
      if (!vehicleIsSigned) missingAuthorities.push("signed Vehicle");
      if (!missionIsSigned) missingAuthorities.push("signed Mission");
      if (missingAuthorities.length > 0) {
        throw new Error(
          `Verify requires a catalog-backed rocket plus durable signed Vehicle and Mission records. Missing: ${missingAuthorities.join(", ")}. Select a library rocket and sign Stages 1–2, then retry.`,
        );
    }
    }
    const gncIsSigned =
      gnc.signedAt != null && gnc.signedHash != null && gnc.serverId != null;
    if (requireAcceptance && !gncIsSigned) {
      throw new Error(
        "Verify requires a durable signed GNC configuration. Sign Stage 3 before running the acceptance gate.",
      );
    }
    if (gncIsSigned) extra.gnc_id = gnc.serverId!;

    const fleet = draft.value.fleetAcceptance;
    if (fleet.jobId != null) extra.fleet_job_id = fleet.jobId;
    if (requireAcceptance && fleet.jobId == null) {
      throw new Error(
        "Run Fleet Acceptance to a durable terminal result before running Verify.",
      );
    }
    if (requireAcceptance && !["pass", "fail"].includes(fleet.status)) {
      throw new Error(
        `Fleet Acceptance is ${fleet.status}; wait for a durable PASS/FAIL result or re-run it.`,
      );
    }

    const targets = draft.value.acceptanceTargets;
    const values = [
      targets.riseTimeMaxS,
      targets.settlingTimeMaxS,
      targets.commandToMotionLagMaxMs,
    ];
    const targetsAreValid = values.every(
      (value) =>
        typeof value === "number" && Number.isFinite(value) && value > 0,
    );
    if (requireAcceptance && !targetsAreValid) {
      throw new Error(
        "Enter positive rise-time, settling-time, and command-to-motion-lag limits before running Verify.",
      );
    }
    if (targetsAreValid) {
      extra.acceptance_targets = {
        rise_time_max_s: targets.riseTimeMaxS!,
        settling_time_max_s: targets.settlingTimeMaxS!,
        command_to_motion_lag_max_ms: targets.commandToMotionLagMaxMs!,
      };
      }
    return extra;
  }

  /**
   * Convenience wrapper — the wizard's "Run all" button on Page 5.5 and
   * the SuiteRunnerPage "Run suite" action share this entry.
   */
  async function runWithAuthority(
    suites: readonly SuiteId[],
    requireAcceptance: boolean,
  ): Promise<string | null> {
    if (runInFlight.value || activeRun !== null) return await runSuites(suites);
    retainedCapacityReached.value = false;
    archiveCompletedJobsSucceeded.value = false;
    if (runAuthorityPreparationInFlight) {
      lastError.value =
        "Verify is still refreshing signed run authority. Wait for that check to finish, then retry.";
      return null;
    }
    runAuthorityPreparationInFlight = true;
    try {
      const requireIdentity = suites.some((suite) => suite !== "sanitizer");
      const extra = await buildRunExtra(requireAcceptance, requireIdentity);
      return await runSuites(suites, extra);
    } catch (error) {
      lastError.value = error instanceof Error ? error.message : String(error);
      return null;
    } finally {
      runAuthorityPreparationInFlight = false;
    }
  }

  function runSuite(id: SuiteId): Promise<string | null> {
    return runWithAuthority([id], false);
  }

  function runAllSuites(): Promise<string | null> {
    return runWithAuthority(
      ["property", "differential", "sentinel", "sanitizer"],
      true,
    );
  }

  async function archiveCompletedJobs(): Promise<boolean> {
    if (archivingCompletedJobs.value || runInFlight.value) return false;
    archivingCompletedJobs.value = true;
    archiveCompletedJobsSucceeded.value = false;
    try {
      await verifyApi.archiveCompletedVerifyJobs();
      retainedCapacityReached.value = false;
      lastError.value = null;
      archiveCompletedJobsSucceeded.value = true;
      return true;
    } catch (error) {
      lastError.value = extractVerifyError(error);
      retainedCapacityReached.value =
        extractVerifyErrorReason(error) === "verify_retained_capacity_limit";
      return false;
    } finally {
      archivingCompletedJobs.value = false;
    }
  }

  function isCurrentRun(context: ActiveVerifyRun): boolean {
    return activeRun?.token === context.token;
  }

  function finishActiveRun(context: ActiveVerifyRun): void {
    if (!isCurrentRun(context)) return;
    activeRun = null;
    activeJobId.value = null;
    runInFlight.value = false;
  }

  function failActiveRun(context: ActiveVerifyRun, message: string): void {
    if (!isCurrentRun(context)) return;
    const endedAt = new Date().toISOString();
    for (const id of context.suites) {
      const current = draft.value.suites[id];
      if (current.jobId === context.jobId || current.status === "running") {
        draft.value.suites[id] = {
          ...current,
          status: "error",
          endedAt,
          note: message,
          jobId: context.jobId,
        };
        }
      }
    lastError.value = message;
    finishActiveRun(context);
  }

  /**
   * Consume one correlated WebSocket. Any non-terminal close, error,
   * malformed frame, open timeout, or silence timeout returns ``fallback``
   * so the same job continues through authenticated REST polling.
   */
  async function consumeWebSocket(
    context: ActiveVerifyRun,
  ): Promise<"terminal" | "fallback"> {
    const jobId = context.jobId;
    if (jobId === null) return "fallback";

    let ws: WebSocket;
    try {
      const streamTicket = await withTimeout(
        verifyApi.requestVerifyStreamTicket(jobId),
        VERIFY_WS_OPEN_TIMEOUT_MS,
        `Timed out requesting a WebSocket ticket for Verify job ${jobId}.`,
      );
      ws = new WebSocket(verifyApi.verifyJobWsUrl(jobId, streamTicket.ticket));
    } catch {
      return "fallback";
    }

    return await new Promise<"terminal" | "fallback">((resolve) => {
      let settled = false;
      let openTimer: ReturnType<typeof setTimeout> | null = null;
      let silenceTimer: ReturnType<typeof setTimeout> | null = null;

      const clearTimers = () => {
        if (openTimer !== null) clearTimeout(openTimer);
        if (silenceTimer !== null) clearTimeout(silenceTimer);
      };
      const settle = (outcome: "terminal" | "fallback") => {
        if (settled) return;
        settled = true;
        clearTimers();
        ws.onopen = null;
        ws.onmessage = null;
        ws.onerror = null;
        ws.onclose = null;
        try {
          ws.close();
        } catch {
          /* transport is already unusable */
      }
        resolve(outcome);
      };
      const armSilenceTimer = () => {
        if (silenceTimer !== null) clearTimeout(silenceTimer);
        silenceTimer = setTimeout(
          () => settle("fallback"),
          VERIFY_WS_SILENCE_TIMEOUT_MS,
        );
      };

      openTimer = setTimeout(
        () => settle("fallback"),
        VERIFY_WS_OPEN_TIMEOUT_MS,
      );
      ws.onopen = () => {
        if (openTimer !== null) clearTimeout(openTimer);
        openTimer = null;
        armSilenceTimer();
      };
      ws.onmessage = (event) => {
        if (!isCurrentRun(context)) {
          settle("terminal");
          return;
        }
        if (openTimer !== null) clearTimeout(openTimer);
        openTimer = null;
        armSilenceTimer();
        let message: verifyApi.VerifyEvent;
        try {
          message = JSON.parse(event.data) as verifyApi.VerifyEvent;
        } catch {
          settle("fallback");
          return;
      }
        if (handleEvent(message, context)) settle("terminal");
      };
      ws.onerror = () => settle("fallback");
      ws.onclose = () => settle("fallback");
    });
  }

  async function pollJob(context: ActiveVerifyRun): Promise<void> {
    const jobId = context.jobId;
    if (jobId === null)
      throw new Error("Verify polling started without a server job id.");
    let lastPollError: string | null = null;

    while (isCurrentRun(context) && Date.now() < context.deadlineAtMs) {
      const remainingMs = context.deadlineAtMs - Date.now();
      await delay(Math.min(VERIFY_POLL_INTERVAL_MS, Math.max(0, remainingMs)));
      if (!isCurrentRun(context)) return;
      try {
        const status = await verifyApi.getVerifyJob(jobId);
        lastPollError = null;
        if (status.status === "failed") {
          handleEvent(
            {
              type: "failed",
              error:
                status.error ?? `Verify job ${jobId} failed without detail.`,
            },
            context,
          );
          return;
        }
        if (status.status === "done") {
          try {
            const report = await verifyApi.getVerifyReport(jobId);
            handleEvent({ type: "done", report }, context);
            return;
          } catch (error) {
            lastPollError = `Report fetch failed: ${extractVerifyError(error)}`;
          }
        }
      } catch (error) {
        lastPollError = extractVerifyError(error);
      }
    }

    if (!isCurrentRun(context)) return;
    const suffix = lastPollError ? ` Last polling error: ${lastPollError}` : "";
    throw new Error(
      `Verify job ${jobId} did not reach a terminal state within ${VERIFY_JOB_TIMEOUT_MS / 1000} seconds.${suffix}`,
    );
  }

  async function streamJob(context: ActiveVerifyRun): Promise<void> {
    const outcome = await consumeWebSocket(context);
    if (outcome === "terminal" || !isCurrentRun(context)) return;
    await pollJob(context);
  }

  /** Project one correlated WebSocket/REST event onto the draft. */
  function handleEvent(
    event: verifyApi.VerifyEvent,
    context: ActiveVerifyRun,
  ): boolean {
    if (!isCurrentRun(context) || context.jobId === null) return true;
    const jobId = context.jobId;
    switch (event.type) {
      case "started":
        if (event.job_id !== jobId) {
          failActiveRun(
            context,
            `Verify stream identity mismatch: expected ${jobId}, received ${event.job_id}.`,
          );
          return true;
        }
        return false;
      case "suite": {
        const id = event.report.suite as SuiteId;
        if (!context.suites.includes(id)) {
          failActiveRun(
            context,
            `Verify job ${jobId} emitted unexpected suite ${id}.`,
          );
          return true;
        }
        draft.value.suites[id] = {
          ...reportToResult(event.report, context.startedAt),
          jobId,
        };
        return false;
      }
      case "done": {
        const actualSuites = event.report.suites.map((report) => report.suite);
        const uniqueActualSuites = new Set(actualSuites);
        const expectedSuites = new Set(context.suites);
        const exactSuiteSet =
          actualSuites.length === context.suites.length &&
          uniqueActualSuites.size === actualSuites.length &&
          actualSuites.every((suite) => expectedSuites.has(suite));
        if (event.report.job_id !== jobId || !exactSuiteSet) {
          failActiveRun(
            context,
            `Verify terminal report identity mismatch for job ${jobId}; expected suites ${context.suites.join(", ")}.`,
          );
          return true;
        }

        clearSigningPreparation();
        for (const suiteReport of event.report.suites) {
          const id = suiteReport.suite as SuiteId;
          draft.value.suites[id] = {
            ...reportToResult(suiteReport, context.startedAt),
            jobId,
          };
        }

        // Only an aggregate run is certification authority. A diagnostic
        // single-suite result never overwrites the last atomic report,
        // its acceptance evidence, audit id, or overall verdict.
        if (context.aggregate) {
          lastReport.value = event.report;
          mirrorAcceptanceTargets(event.report);
          mirrorFleetAcceptance(event.report);
          draft.value.lastOverallStatus = event.report
            .overall_status as SuiteStatus;
          draft.value.lastAuditId = event.report.audit_id;
        }
        lastError.value = null;
        finishActiveRun(context);
        return true;
      }
      case "failed":
        failActiveRun(
          context,
          event.error || `Verify job ${jobId} failed without detail.`,
        );
        return true;
    }
  }

  // ---------------------------------------------------------------------
  // Sign the durable Stage-5 verification evidence.
  // ---------------------------------------------------------------------

  async function prepareSigningPayload(
    jobId?: string,
  ): Promise<verifyApi.VerifySigningPayload | null> {
    const id = jobId ?? draft.value.lastAggregateJobId;
    clearSigningPreparation();
    if (!id) {
      signError.value = "no verify job to prepare — run all suites first";
      return null;
    }
    preparingSigningPayload.value = true;
    signError.value = null;
    try {
      const prepared = await verifyApi.prepareVerifySigningPayload(id);
      signingPayload.value = prepared;
      return prepared;
    } catch (error) {
      signError.value = extractVerifyError(error);
      clearSigningPreparation();
      return null;
    } finally {
      preparingSigningPayload.value = false;
    }
  }

  /**
   * Sign the exact durable Stage-5 verification report.
   *
   * Calls ``POST /api/verify/jobs/{job_id}/sign`` for the supplied
   * ``jobId`` (or the last aggregate job id from the draft if omitted)
   * and mirrors the 3 operator-visible signing fields onto the draft so
   * Page 5.5 can render the signed identity and FlightRelease can later
   * bind the same server-side evidence through its own authority service.
   *
   * Failure handling (Rule #13 fail-loud):
   *
   *   * No jobId + no draft aggregate → ``signError = "no verify job
   *     to sign — run all suites first"`` and returns ``null``. The
   *     UI surfaces this so the operator doesn't think they clicked
   *     into the void.
   *   * Backend 409 → ``signError`` carries the structured envelope's
   *     ``message`` (the 4 documented reasons: report not ready,
   *     overall_status !== 'pass', already signed, vehicle/mission
   *     mismatch). The store does NOT mutate ``lastSigned*`` on
   *     failure — pre-fix pin stays untouched.
   *   * Transport / 5xx → ``signError`` carries the axios error
   *     message; nothing mutates.
   *
   * Returns the populated ``VerifyJobReport`` on success, ``null`` on
   * any failure (the caller component reads ``signError`` for the
   * operator-facing string).
   */
  async function signReport(
    jobId?: string,
    summary: string = "",
  ): Promise<verifyApi.VerifyJobReport | null> {
    const id = jobId ?? draft.value.lastAggregateJobId;
    if (!id) {
      signError.value =
        "no verify job to sign — run all suites first, then sign the aggregate report";
      return null;
    }
    const prepared = signingPayload.value;
    if (prepared == null || prepared.job_id !== id) {
      signError.value =
        "Prepare and review the exact server canonical payload before signing.";
      clearSigningPreparation();
      return null;
    }
    if (!signingAcknowledged.value) {
      signError.value =
        "Acknowledge that the displayed canonical bytes and SHA-256 are the artifact to sign.";
      return null;
    }
    signing.value = true;
    signError.value = null;
    try {
      const report = await verifyApi.signVerifyReport(
        id,
        prepared.preparation_id,
        prepared.payload_sha256,
        summary,
      );
      // Mirror the 3 operator-visible signing fields onto the draft.
      // We deliberately do NOT mirror ``signature`` (the base64 Ed25519
      // bytes) — it's >100 chars and only the verify-chain endpoint
      // needs it; localStorage stays small. The lock body needs
      // ``signed_hash`` only (it's the pin).
      draft.value.lastSignedAt = report.signed_at;
      draft.value.lastSignedBy = report.signed_by;
      draft.value.lastSignedHash = report.signed_hash;
      // Refresh the in-memory full report so Page 5.5 can show every
      // new signing field (signature included) without a fetch.
      lastReport.value = report;
      return report;
    } catch (e) {
      // Surface the backend's 409 envelope ``message`` if present;
      // fall through to the bare error message otherwise (transport
      // failure, 401, 500, etc.).
      signError.value = extractVerifyError(e);
      clearSigningPreparation();
      return null;
    } finally {
      signing.value = false;
    }
  }

  // ---------------------------------------------------------------------
  // Derived state
  // ---------------------------------------------------------------------

  const aggregateSuiteIds = VERIFY_AGGREGATE_SUITES;
  const aggregateReportCoherent = computed(() => {
    const jobId = draft.value.lastAggregateJobId;
    const report = lastReport.value;
    if (
      jobId === null ||
      report === null ||
      report.job_id !== jobId ||
      report.overall_status !== "pass" ||
      draft.value.lastOverallStatus !== "pass" ||
      report.suites.length !== aggregateSuiteIds.length
    )
      return false;
    const reportSuites = new Map(
      report.suites.map((suite) => [suite.suite, suite]),
    );
    if (reportSuites.size !== aggregateSuiteIds.length) return false;
    return aggregateSuiteIds.every(
      (id) =>
        reportSuites.get(id)?.status === "pass" &&
        draft.value.suites[id].status === "pass" &&
        draft.value.suites[id].jobId === jobId,
    );
  });
  const allPass = computed(() => aggregateReportCoherent.value);
  const acceptanceTargetsValid = computed(() => {
    const targets = draft.value.acceptanceTargets;
    return [
      targets.riseTimeMaxS,
      targets.settlingTimeMaxS,
      targets.commandToMotionLagMaxMs,
    ].every(
      (value) =>
        typeof value === "number" && Number.isFinite(value) && value > 0,
    );
  });
  const passedCount = computed(() => {
    const jobId = draft.value.lastAggregateJobId;
    const report = lastReport.value;
    if (jobId === null || report?.job_id !== jobId) return 0;
    const reportSuites = new Map(
      report.suites.map((suite) => [suite.suite, suite]),
    );
    return aggregateSuiteIds.filter(
      (id) =>
        reportSuites.get(id)?.status === "pass" &&
        draft.value.suites[id].status === "pass" &&
        draft.value.suites[id].jobId === jobId,
    ).length;
  });
  const anyFail = computed(() =>
    (Object.keys(draft.value.suites) as SuiteId[]).some((k) => {
      const s = draft.value.suites[k].status;
      return s === "fail" || s === "error";
    }),
  );

  return {
    draft,
    update,
    ensureCreated,
    hydrateFromServer,
    runSuite,
    runSuites,
    runAllSuites,
    lastReport,
    lastError,
    activeJobId,
    runInFlight,
    retainedCapacityReached,
    archivingCompletedJobs,
    archiveCompletedJobsSucceeded,
    archiveCompletedJobs,
    selectedGoldenScenarioId,
    selectGoldenScenario,
    allPass,
    aggregateReportCoherent,
    anyFail,
    passedCount,
    acceptanceTargetsValid,
    // J-PIPELINE.STAGE5-UI — Rule #75 verify link sealer
    signReport,
    signing,
    signError,
    prepareSigningPayload,
    signingPayload,
    preparingSigningPayload,
    signingAcknowledged,
    setSigningAcknowledged,
    clearSigningPreparation,
  };
});
