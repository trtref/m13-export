/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
import { defineStore } from "pinia";
import type { AxiosError } from "axios";
import { computed, ref, watch } from "vue";
import type { RunVerdict, SimDraft } from "@/types/sim";
import {
  DEFAULT_ROUND_EARTH_GRAVITY_MODEL,
  DEFAULT_SIM_DT_S,
  DEFAULT_SIM_INTEGRATOR,
  freshSimDraft,
  resolveEarthRotationMode,
} from "@/types/sim";
import {
  generateMockTelemetry,
  type TelemetryDataset,
} from "@/lib/mock-telemetry";
import * as simApi from "@/api/sim";
import { composerStageToOverride } from "@/lib/propulsionOverride";
import { controllerConsumesScheduleAtTick } from "@/lib/gncScheduleSupport";
// J-ENV-MSIS (D8) — empirical-atmosphere climatology auto-derive + typed id.
import {
  atmosphereProfileAllowsSurfaceOverride,
  deriveAtmosphereProfileId,
  type AtmosphereProfileId,
} from "@/lib/atmosphere/defaults";
import { windLayersToProfile, type MissionWindLayer } from "@/lib/windProfile";
import { buildTargetPoseForRun } from "@/composers/buildTargetPoseForRun";
import { buildWingOverride } from "@/composers/buildVehicleRunOverrides";
import { sanitizeControlParamsPassthrough } from "@/composers/controlParamsPassthrough";
import { buildNavigationParams } from "@/composers/navigationParams";
import { buildFrgRuntimeParams } from "@/composers/frgRuntimeParams";
import { finServoModelToActuatorOverride } from "@/composers/finServoModel";
import {
  assertAllocationPlantRealizable,
  buildRcsOverrideForRun,
} from "@/composers/rcsOverride";
// J-GNC-STAGES-OVERRIDE-EXTRACT (2026-07-11) — the wizard multi-stage →
// `RunRequest.stages_override` transform moved to this pure, store-free module
// (Rule #23) so `buildSharedRunContext` can converge the GNC Live-Lab
// reference/cyan builders onto the SAME projection Stage 4 Verify uses without
// importing this store. Re-exported below for existing callers.
import { buildStagesOverride } from "@/composers/buildStagesOverride";
import { resolveGncDiscreteCommandsForRun } from "@/composers/gncDiscreteCommands";
import {
  guidancePhaseToWire,
  perPhaseToProgram,
  type GuidanceProgramWireSegment,
} from "@/composers/guidanceProgram";
import { resolveLineagePresetIdWithSource } from "@/composers/lineage";
import { SOURCE_TAG, type SourceTagValue } from "@/lib/runSourceTag";
import { deepClone } from "@/lib/deepClone";
import type { ReplayAxisConvention } from "@/lib/replayAxisConvention";
import { useVehicleStore } from "@/stores/useVehicleStore";
import { useSimulationScenarioStore } from "@/stores/useSimulationScenarioStore";
import { DEFAULT_INTEGRATION_FRAME } from "@/types/simulationScenario";
import { useMissionVehicleBindingStore } from "@/stores/useMissionVehicleBindingStore";
import { useGncStore } from "@/stores/useGncStore";
import { useRocketStore } from "@/stores/useRocketStore";
import { useToastStore } from "@/stores/useToastStore";
import { useHardwareStore } from "@/stores/useHardwareStore";
import { autoWireCalibration } from "@/api/calibration_wire";
import type { GuidanceBackend, GuidancePhase } from "@/types/gnc";
import { getDefaultLaunchAngleDeg } from "@/composers/familyDesignProfile";
import type { VehicleDraft, VehicleFamily } from "@/types/vehicle";
import {
  DEFAULT_ENABLE_HIGH_MACH_CORRECTIONS,
  resolveHighMachCorrections,
} from "@/types/highMachPolicy.generated";
import type {
  AuthoredLaunchSite,
  ExternalReplayGeodeticOrigin,
} from "@/lib/cesium/replayLaunchSite";
import {
  physicalLaunchHeadingDeg,
  resolveLaunchAzimuth,
} from "@/lib/launchAzimuth";

const STORAGE_KEY = "jihad.sim.draft.v1";

export interface ExternalReplaySource {
  kind: "run-response" | "telemetry-archive" | "gnc-design";
  label: string;
  hasRunSnapshot: boolean;
  hasVehicleIdentity: boolean;
  geodeticOrigin: ExternalReplayGeodeticOrigin;
  visualSelection: ExternalReplayVisualSelection;
}

export interface ExternalReplayVisualSelection {
  source: "current" | "catalog";
  id: string | null;
  label: string;
  identityMatch: boolean;
  axisConvention: ReplayAxisConvention;
  /** Immutable replay-local snapshot; never aliases the mutable Stage 1 draft. */
  draft: VehicleDraft;
}

function freezeDeep<T>(value: T): Readonly<T> {
  if (value !== null && typeof value === "object" && !Object.isFrozen(value)) {
    for (const child of Object.values(value as Record<string, unknown>)) {
      freezeDeep(child);
    }
    Object.freeze(value);
  }
  return value;
}

function snapshotExternalVisualSelection(
  selection: ExternalReplayVisualSelection,
): ExternalReplayVisualSelection {
  if (
    selection == null ||
    typeof selection !== "object" ||
    (selection.source !== "current" && selection.source !== "catalog") ||
    !selection.label?.trim() ||
    (selection.axisConvention !== "ned-frd" &&
      selection.axisConvention !== "ned-frd-reverse-longitudinal") ||
    selection.draft == null ||
    typeof selection.draft !== "object"
  ) {
    throw new TypeError("External replay visual selection is invalid");
  }
  return freezeDeep(deepClone(selection)) as ExternalReplayVisualSelection;
}

function snapshotExternalWarnings(
  value: unknown,
): readonly simApi.RunWarning[] {
  if (value == null) return Object.freeze([]);
  if (
    !Array.isArray(value) ||
    !value.every(
      (item) =>
        item !== null &&
        typeof item === "object" &&
        typeof item.rule === "string" &&
        (item.severity === "info" ||
          item.severity === "warn" ||
          item.severity === "error") &&
        typeof item.message === "string" &&
        item.details !== null &&
        typeof item.details === "object" &&
        !Array.isArray(item.details),
    )
  ) {
    throw new TypeError(
      "External replay warnings must be an array of RunWarning objects",
    );
  }
  return freezeDeep(deepClone(value)) as readonly simApi.RunWarning[];
}

/**
 * Defend the canonical replay boundary. External adapters may only commit a
 * complete, finite TelemetryDataset; missing optionals remain absent rather
 * than being fabricated. The check is pure so a rejection cannot mutate the
 * currently playing run.
 */
export function assertExternalTelemetryDataset(
  candidate: unknown,
): asserts candidate is TelemetryDataset {
  if (candidate == null || typeof candidate !== "object") {
    throw new TypeError("External replay must be a TelemetryDataset object");
  }
  const dataset = candidate as Partial<TelemetryDataset>;
  if (!Array.isArray(dataset.samples) || dataset.samples.length === 0) {
    throw new TypeError(
      "External replay must contain at least one telemetry sample",
    );
  }
  const requiredNumeric = [
    "t",
    "alt",
    "speed",
    "vz",
    "g",
    "q",
    "thrust",
    "pitch",
    "roll",
    "yaw",
    "lat",
    "lon",
  ] as const;
  let previousT = Number.NEGATIVE_INFINITY;
  for (let index = 0; index < dataset.samples.length; index += 1) {
    const sample = dataset.samples[index] as unknown as Record<string, unknown>;
    for (const field of requiredNumeric) {
      if (
        typeof sample[field] !== "number" ||
        !Number.isFinite(sample[field])
      ) {
        throw new TypeError(
          `External replay sample #${index + 1} has invalid "${field}"`,
        );
      }
    }
    const timeS = sample.t as number;
    if (timeS < previousT) {
      throw new TypeError(
        `External replay sample #${index + 1} is out of time order`,
      );
    }
    previousT = timeS;
  }
  if (dataset.meta == null || typeof dataset.meta !== "object") {
    throw new TypeError("External replay is missing telemetry metadata");
  }
  for (const field of [
    "durationSec",
    "apogee_m",
    "max_q_pa",
    "maxG",
    "flight_time_s",
  ] as const) {
    const value = dataset.meta[field];
    if (typeof value !== "number" || !Number.isFinite(value)) {
      throw new TypeError(`External replay metadata has invalid "${field}"`);
    }
  }
}

export function runHasRecordedGeodeticHistory(
  run: simApi.RunResponse,
): boolean {
  return run.history.some((sample) => {
    const point = sample.geodetic_lla;
    return (
      Array.isArray(point) &&
      point.length === 3 &&
      point.every(
        (value) => typeof value === "number" && Number.isFinite(value),
      )
    );
  });
}

function _familyLaunchAngle(family: VehicleFamily | null): number {
  return getDefaultLaunchAngleDeg(family);
}

/**
 * Surface a human-readable error message from any thrown value.
 *
 * Handles the 4 backend `detail` shapes that all land here via Axios:
 *
 *   1. **string**                — `HTTPException(422, detail="...")` /
 *                                  `HTTPException(404, detail="unknown preset 'X'")`
 *   2. **structured dict**       — `HTTPException(422, detail={reason, message,
 *                                  requested, supported})` — our `/api/runs`
 *                                  pattern (app.py:625-640, 658-680). Surfaces
 *                                  `.message` when present.
 *   3. **Pydantic ValidationError** — `{detail: [{type, loc, msg, input}, ...]}`
 *                                  FastAPI's auto-422 when the request body
 *                                  fails Pydantic validation BEFORE the
 *                                  endpoint body runs. Formats first item as
 *                                  `loc.path: msg`.
 *   4. **anything else**         — `JSON.stringify(detail)` so the operator at
 *                                  least sees the shape (never the literal
 *                                  `"[object Object]"`).
 *
 * Pre-fix the function did `String(detail)` for shapes 2-4, which renders the
 * literal `"[object Object]"` on the toast — Rule #13 fail-loud was honoured
 * (the failure was visible) but Rule #36 output-provenance was not (the
 * message was a fabricated string with no signal). Mirrors a now-stronger
 * helper than the duplicates in `useSimulationScenarioStore` /
 * `useScenarioStore` / `useVehicleStore` — those carry the same gap and are
 * tracked for unification in `MOCK_DEBT.yaml::reusability_debt`.
 *
 * @req Rule #13 (fail-loud at DAL D) + Rule #36 (no fabricated error text)
 */
function simErrorMessage(e: unknown): string {
  if (!e) return "unknown error";
  const err = e as AxiosError<{ detail?: unknown }>;
  const detail = err?.response?.data?.detail;
  const fromDetail = formatDetail(detail);
  if (fromDetail) return fromDetail;
  if (err?.message) return err.message;
  return String(e);
}

/** Unpack a FastAPI `{detail: ...}` envelope into a human-readable string. */
function formatDetail(detail: unknown): string {
  if (detail == null || detail === "") return "";
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    // Pydantic ValidationError envelope: `[{type, loc, msg, input}, ...]`.
    // Multiple field failures land in a single response; surface the first
    // (the toast is one line) and append `(+N more)` so the operator knows
    // a Network-tab visit will reveal the rest.
    const items = detail.filter(
      (x) => x != null && typeof x === "object",
    ) as Record<string, unknown>[];
    if (items.length === 0) return "";
    const head = formatValidationItem(items[0]);
    if (items.length === 1) return head;
    return `${head} (+${items.length - 1} more)`;
  }
  if (typeof detail === "object") {
    const obj = detail as Record<string, unknown>;
    // Our `/api/runs` structured detail: `{reason, message, requested, supported}`.
    if (typeof obj.message === "string" && obj.message.length > 0) {
      return obj.message;
    }
    // Single Pydantic error escaped from a manual `HTTPException(detail={...})`
    // (rare — most code wraps the dict, not a raw Pydantic error).
    if (typeof obj.msg === "string" && obj.msg.length > 0) {
      return formatValidationItem(obj);
    }
    // Last-resort: stable JSON so the operator sees the shape, not
    // `"[object Object]"`. Guarded against circular refs (defensive — our
    // backend never returns one, but `JSON.stringify` throws on cycles).
    try {
      return JSON.stringify(detail);
    } catch {
      return "unrecognised error shape";
    }
  }
  return String(detail);
}

/** Format a single Pydantic ValidationError item as `loc.path: msg`. */
function formatValidationItem(item: Record<string, unknown>): string {
  const msg = typeof item.msg === "string" ? item.msg : "";
  const locParts = Array.isArray(item.loc)
    ? item.loc
        .filter((x) => x !== "body" && x !== "__root__")
        .map((x) => String(x))
    : [];
  const locPath = locParts.join(".");
  if (locPath && msg) return `${locPath}: ${msg}`;
  return msg || locPath || "request failed";
}

// ---------------------------------------------------------------------------
// J-GNC-STAGES-OVERRIDE-EXTRACT (2026-07-11) — `buildStagesOverride` + its
// pure per-stage helpers (`_extractStageOverride`, `_canardGeomToWire`,
// `_operatorCurveToWire`, `_operatorCurveSummary`, `_isSolidDefault`) moved to
// the store-free module `@/composers/buildStagesOverride` (Rule #23) so
// `buildSharedRunContext` can converge the GNC Live-Lab reference + cyan
// builders onto the SAME per-stage projection Stage 4 Verify uses, without
// importing this store. `buildStagesOverride` is imported at the top of this
// file (for `startMockRun`) and re-exported below so existing callers that
// `import { buildStagesOverride } from "@/stores/useSimStore"` keep working.
export { buildStagesOverride };

// ---------------------------------------------------------------------------
// R3.x — Variable-wind + g-load envelope mappers
//
// `windLayersToProfile` + `MissionWindLayer` moved to the pure module
// `@/lib/windProfile` (Rule #23) so `buildSharedRunContext` can converge the
// Live-Lab reference/cyan builders onto the SAME wind transform Stage 4 uses,
// without importing this store. Re-exported here so existing callers that
// `import { windLayersToProfile } from "@/stores/useSimStore"` keep working.
// ---------------------------------------------------------------------------

export { windLayersToProfile };
export type { MissionWindLayer };

/**
 * J-R7.MC-RUN.3 — options for a Monte-Carlo dispersion run. The build is
 * shared with the single-run path (the SAME RunRequest is assembled once,
 * then sent to /api/runs/montecarlo instead of /api/runs), so a MC run is
 * config-identical to the baseline run plus per-trial dispersions.
 */
export interface McRunOptions {
  nRuns: number;
  baseSeed: number;
  dispersions?: simApi.MCDispersionsRequest | null;
}

export const useSimStore = defineStore("sim", () => {
  const draft = ref<SimDraft>(load());

  /**
   * Cached telemetry — populated by `startMockRun()`. Lives in memory only;
   * re-runs replace it. Charts / Map / Cinema all read from this.
   */
  const telemetry = ref<TelemetryDataset | null>(null);

  /** Persistent, operator-visible provenance for an imported recording. */
  const externalReplaySource = ref<ExternalReplaySource | null>(null);

  /**
   * J-REPORT-DISP Work C — the RAW `RunResponse` from the most recent
   * real run (`/api/runs`), retained verbatim for the archival flight-
   * report PDF export (`POST /api/runs/report.pdf`).
   *
   * The wizard decomposes the response into `telemetry` + `verdict` for
   * rendering, but the PDF endpoint needs the EXACT object the server
   * produced — echoing it back untouched keeps the report's provenance
   * honest (Rule #36 / #89): no client-side reconstruction that could
   * drift from what the sim actually reported. `null` until the first
   * real run, and on every mock-only run (mocks have no server response
   * to archive — the export button then stays hidden, Rule #36).
   */
  const lastRunResponse = ref<simApi.RunResponse | null>(null);

  /** Time scrubber position, seconds. Driven by the visualisation pages. */
  const scrubberT = ref(0);

  /**
   * J-R7.34.6 — Sandbox Mode advisories from the most recent run.
   *
   * Populated by `startMockRun()` from `RunResponse.warnings[]` on
   * success. Reset to `[]` at the start of every run so a stale
   * banner from the previous attempt never lingers across re-runs.
   * The array is frozen so consumers (e.g. `<RunWarningsBanner>`)
   * cannot mutate it inadvertently — Rule #20 deterministic readers.
   *
   * @req SR-DSN-SANDBOX-WARNBAR-005
   */
  const lastRunWarnings = ref<readonly simApi.RunWarning[]>(Object.freeze([]));

  /**
   * J-R7.RULE73.1 — Rule #73 (Run-Result Identity Binding) — SG-9 closure.
   *
   * Identity of the most recent run, captured at POST-success time:
   *   * `requestHash`        — SHA-256 of the resolved request plus its
   *                            signed/catalog execution authority.
   *   * `vehicleVersionAtRun` — wizard's `useVehicleStore.serverVersion`
   *                            at POST time.
   *   * `missionVersionAtRun` — same for `useSimulationScenarioStore.serverVersion`
   *                            (wired in the J-R7.RULE73.3 sweep).
   *   * `capturedAt`          — ISO-8601 timestamp from the server.
   *
   * The `runResultIsStale` getter below compares `vehicleVersionAtRun`
   * to the LIVE `useVehicleStore.serverVersion` and signals divergence.
   * The `<RunStalenessBanner>` reads the getter; Page 4.5 + every KPI
   * surface mounts the banner so the SG-9 scenario (edit vehicle while
   * sim is in flight → return to Stage 4 → see old results next to new
   * UI panel) gets a workflow-level warning instead of silent confusion.
   *
   * Null on the initial mount + every failed run + every legacy run
   * whose response lacked `run_snapshot` (graceful for fixtures —
   * pre-J-R7.RULE73.1 mocked RunResponse objects).
   *
   * @req SR-DSN-RUN-PROVENANCE-001 Rule #73 Rule #36
   */
  interface RunSnapshotState {
    requestHash: string;
    submittedRequestHash?: string | null;
    vehicleVersionAtRun: number | null;
    missionVersionAtRun: number | null;
    capturedAt: string;
    vehicleExecutionModeAtRun?: "signed" | "sandbox" | null;
    signedVehicleHashAtRun?: string | null;
    catalogSnapshotHashAtRun?: string | null;
    resolverVersionAtRun?: number | null;
    /**
     * Immutable client-side copy of the exact vehicle draft bound when the
     * run request was submitted. Cinema uses this instead of the mutable
     * Stage-1 store, so post-run edits cannot silently replace the replay
     * mesh while the telemetry remains from the older vehicle.
     *
     * External/legacy responses do not embed a draft and therefore leave this
     * null. Their explicit replay visual selection or the legacy live-draft
     * fallback remains responsible for choosing a display mesh.
     */
    vehicleDraftAtRun?: VehicleDraft | null;
    /**
     * J-FIX-WIZARD-BACKEND-IDENTITY (2026-06-04) — Rule #75 echo.
     * The signed vehicle id the run was computed against, or null
     * if it used the legacy preset+overrides path. The Stage-4 HUD uses
     * it to label the KPI source instead of leaving the operator to guess.
     */
    vehicleIdAtRun?: string | null;
    /**
     * J-G12.LAUNCHER-PROVENANCE (2026-06-05) — Rule #80 expansion to
     * the launcher choice. The whole `mission.draft.launchMode` object
     * that was POSTed as `RunRequest.launch_mode`. Pre-G12 the snapshot
     * carried only the vehicle id — the LAUNCHER (silo / rail / tube /
     * tower / etc.) was nowhere on the run-result side, leaving the
     * operator to mentally remember WHICH launcher each historic Run
     * was for. Post-G12 the banner displays the launcher chip + flags
     * any post-Run launcher edit (the catastrophic SG-12 scenario).
     *
     * `null` ⇒ legacy ground-launch path (pre-J-R7.21.x callers /
     * mocked fixtures). The banner stays hidden in that case (same
     * graceful degradation as `vehicleIdAtRun`).
     */
    launchModeAtRun?: simApi.LaunchModeRequest | null;
    /**
     * J-PIPELINE.E2E.13.3 — the exact scheduler cadence echoed by
     * `RunResponse.run_snapshot.scheduler_rates`. KPI surfaces render
     * this value beside the numbers, so an operator can see whether a
     * run used the default cadence or a tuned guidance/control rate.
     */
    schedulerRatesAtRun?: simApi.SchedulerRatesRequest | null;
    runPurposeAtRun?: simApi.RunPurpose;
    designCaseAtRun?: simApi.GncDesignCase | null;
    designCaseHashAtRun?: string | null;
    flightWorkflowEligibleAtRun?: boolean;
    operatorChoicesAtRun?: Record<string, unknown>;
    gncExecutionAtRun?: simApi.RunSnapshot["gnc_execution"];
  }

  function runSnapshotState(
    snapshot: simApi.RunSnapshot,
    vehicleDraftAtRun: VehicleDraft | null = null,
  ): RunSnapshotState {
    return {
      requestHash: snapshot.request_hash,
      submittedRequestHash: snapshot.submitted_request_hash ?? null,
      vehicleVersionAtRun: snapshot.vehicle_draft_version,
      missionVersionAtRun: snapshot.mission_draft_version,
      capturedAt: snapshot.captured_at,
      vehicleExecutionModeAtRun: snapshot.vehicle_execution_mode ?? null,
      signedVehicleHashAtRun: snapshot.signed_vehicle_hash ?? null,
      catalogSnapshotHashAtRun: snapshot.catalog_snapshot_sha256 ?? null,
      resolverVersionAtRun: snapshot.resolver_version ?? null,
      vehicleDraftAtRun,
      vehicleIdAtRun: snapshot.vehicle_id ?? null,
      launchModeAtRun: snapshot.launch_mode_at_run ?? null,
      schedulerRatesAtRun: snapshot.scheduler_rates ?? null,
      runPurposeAtRun: snapshot.run_purpose ?? "mission_simulation",
      designCaseAtRun: snapshot.design_case ?? null,
      designCaseHashAtRun: snapshot.design_case_hash ?? null,
      flightWorkflowEligibleAtRun: snapshot.flight_workflow_eligible ?? true,
      operatorChoicesAtRun: snapshot.operator_choices ?? {},
      gncExecutionAtRun: snapshot.gnc_execution,
    };
  }
  const lastRunSnapshot = ref<RunSnapshotState | null>(null);

  /**
   * J-R7.MC-RUN.3 — aggregated Monte-Carlo dispersion result from the most
   * recent Monte-Carlo run (Stage 4 run-mode = 'monte-carlo'). Null for a
   * baseline/single run. Cleared at the start of every run so a stale CEP
   * never lingers. Page41Run renders the CEP / σ / dispersions-applied panel
   * from this.
   */
  const mcResult = ref<simApi.MonteCarloResponse | null>(null);

  function persist() {
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(draft.value));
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
   * Shallow-merge a partial patch into the simulate draft.
   *
   * J-R7.FINDING11 (Rule #34 sandbox philosophy + Rule #15 sibling
   * documentation gap) — DELIBERATELY no signed-draft guard. The sim
   * draft does NOT carry its own `signed_at` field; per Rule #34 the
   * ONLY drafts that freeze are those carrying their OWN `signed_at`
   * (mission + vehicle stores). Sim, GNC, hardware, validate, and
   * verify drafts all stay editable for sandbox experimentation —
   * «كُلّ شَيء editable دائماً — لا أَقفال».
   *
   * Pages that visually disable inputs based on `mission.signedAt`
   * (Page41Run uses `:disabled="isSigned"` on lines 504-556) do so as
   * a UX cue ONLY — the store layer never rejects the mutation. This
   * is intentional: the operator can still load a scenario or trigger
   * an auto-default `watchEffect` (Page41Run:57-76 populates config
   * when null) without fighting a hard lock. The mission audit chain
   * is protected at the wire boundary (mission store's `update()`
   * rejects + `flush()` skips when `signedAt` is set), not at every
   * downstream store.
   *
   * This mirrors `useGncStore.update()` (lines 57-76) — same Rule #34
   * sandbox semantics, same no-guard implementation, now with the same
   * explicit documentation so a future audit doesn't mistake the
   * missing guard for a defect (Rule #38 honest scope: it is NOT a
   * bug, it is the documented Rule #34 contract).
   *
   * NOTE: If a future feature needs a HARD enforcement boundary (e.g.
   * cross-stage sign-off chain that locks sim once mission is signed),
   * add a separate sibling function (`updateGuarded()`) rather than
   * a `guard: 'enforce' | 'allow'` parameter on this one — a flag
   * defaults to a footgun (callers pick the wrong default + accidentally
   * defeat Rule #34 sandbox).
   */
  function update(patch: Partial<SimDraft>) {
    Object.assign(draft.value, patch);
  }

  function reset() {
    draft.value = freshSimDraft();
    draft.value.createdAt = new Date().toISOString();
    persist();
  }

  function clearResult() {
    telemetry.value = null;
    lastRunResponse.value = null;
    scrubberT.value = 0;
    lastRunWarnings.value = Object.freeze([]);
    lastRunSnapshot.value = null;
    mcResult.value = null;
    externalReplaySource.value = null;
    update({ verdict: null });
  }

  function ensureCreated() {
    if (!draft.value.createdAt) {
      draft.value.createdAt = new Date().toISOString();
      persist();
    }
  }

  /**
   * Kick a sim run. Calls `POST /api/runs` against the real C++-backed
   * server; on any failure (offline / 5xx) falls back to the deterministic
   * in-browser generator so the rest of the wizard keeps working.
   *
   * R3.8.7 / R3.8.8 — pulls the wizard's HighMach + Ablation toggles from
   * `useVehicleStore` and forwards them to the server. Without this the
   * toggles in `Page17Aerodynamics.vue` and `Page18Thermal.vue` would be
   * UX lies — Rule #1.
   */
  const finalize = (
    data: TelemetryDataset,
    source: SourceTagValue,
    startedAt: string,
    ablation: simApi.AblationReport | null = null,
    spin: simApi.SpinReport | null = null,
    wind: simApi.WindReport | null = null,
    gLoad: simApi.GLoadReport | null = null,
    aero: simApi.AeroReport | null = null,
    propulsion: simApi.PropulsionReport | null = null,
    seeker: simApi.SeekerReport | null = null,
    rcs: simApi.RcsReport | null = null,
    launcher: simApi.LauncherReleaseMetrics | null = null,
    envelope: simApi.EnvelopeReport | null = null,
    acceptance: simApi.AcceptanceReport | null = null,
    // J-GNC-SURFACE Work B — miss + success sidecars (on the wire via
    // RunResponse.miss / .success; previously only meta.missDistanceM
    // was plumbed, so the structured reports never reached Stage 4).
    miss: simApi.MissReport | null = null,
    success: simApi.SuccessReport | null = null,
    warningsForKpis: readonly simApi.RunWarning[] = lastRunWarnings.value,
    strictPhysicsCheck = false,
  ) => {
    // Rule #36 (Output Provenance) + Rule #51 (KPI Truth-vs-Derivation)
    // closure (J-R7.RULE51.1/2/3, D1-A/B/C/D/E). Every KPI that flows
    // into the Stage 4.5 sign-off chain MUST trace to a C++ Simulator
    // tick-rate truth field — NEVER re-derived in the frontend from
    // the subsampled `history` snapshots.
    //
    // Provenance ladder (all four read `data.meta.*` which `mapRunResponse`
    // wires DIRECTLY to the backend `RunResponse`):
    //   apogee_m       ← RunResponse.max_altitude          (truth, always)
    //   max_q_pa       ← RunResponse.peak_q_pa             (truth, J-R7.RULE51.1)
    //   max_g          ← RunResponse.peak_lateral_g        (truth, J-R7.RULE51.2)
    //   flight_time_s  ← RunResponse.final_time            (truth, always)
    //
    // Pre-fix `max_q_pa` was re-derived from the 20 Hz `samples[].q`
    // loop in `mapRunResponse`, losing 0.05 s boost-coast peaks
    // (a structural-limit breach could silently sign as PASS).
    // Pre-fix `max_g` used `1 + |dvx/dt|/9.81` (scalar speed
    // derivative), losing every lateral g (a 5 g turn read 1 g).
    // The fix lifts both to backend full-rate truth via the C++
    // Simulator::peak_q_pa_ + Simulator::peak_g_load_ accumulators.
    //
    // `miss_distance_m` is bound to the closed-loop runner's analytic
    // closest-point-of-approach (MAJOR-2 closure: Zarchan Ch.2/Ch.3
    // CPA wired through RunResponse.miss → mapRunResponse →
    // meta.missDistanceM). When the run carried no engagement target
    // (open-loop, or mock preview) the value is null → the miss KPI
    // shows an explicit "—" sentinel instead of a fabricated constant.
    // The old hardcoded `6.2` is gone for good.
    // J-EXPERT-D6.RULE90 (2026-06-05) — Rule #90 Origin-Stamp
    // Integrity. Use the canonical SOURCE_TAG constant (Rule #23
    // single source of truth) instead of inline magic numbers. The
    // stamp paired with these values is REAL_BACKEND when this
    // method drove `/api/runs` end-to-end, MOCK_PREVIEW for the
    // sandbox mock path. The third source (WASM_LIVE) is stamped
    // in `Page44Cinema.vue::handleCrashSave` — never here.
    // J-DIVERGE (root-cause fix) — when the run failed on a non-physical
    // output (RunResponse.reliable === false), apogee / max-Q / max-G are
    // fabricated numerics. Render them as the honest "—" sentinel (same as
    // miss_distance_m's "unavailable") instead of a real-looking number; the
    // divergence warning already flows through `lastRunWarnings` →
    // `RunWarningsBanner` (red), and SimWizardLayout adds the badge. A
    // healthy run (reliable !== false) is unchanged.
    const _resultReliable = data.meta.reliable !== false;
    const kpis: Record<string, number | string> = {
      apogee_m: _resultReliable ? Math.round(data.meta.apogee_m) : "—",
      max_q_pa: _resultReliable ? Math.round(data.meta.max_q_pa) : "—",
      max_g: _resultReliable ? Number(data.meta.maxG.toFixed(2)) : "—",
      flight_time_s: data.meta.flight_time_s,
      source,
    };
    if (!_resultReliable) {
      // Surface the cause to the UI badge (SimWizardLayout reads this).
      kpis.unreliable = data.meta.unreliableReason ?? "divergence";
    }
    // J-R7.71 — the miss KPI is ALWAYS present so the operator sees an
    // explicit "—" when no miss was resolved (no engagement target, or a
    // ballistic shot that never returned through the aim altitude), instead
    // of a silently-dropped row. A real value traces to RunResponse.miss —
    // a closed-loop CPA (metric_kind='cpa') or an open-loop ground-impact
    // CEP (metric_kind='ballistic_impact'). The "—" sentinel is the honest
    // "unavailable", never a fabricated constant (Rule #36 — the old
    // hard-coded 6.2 stays gone).
    const _resolvedRange =
      data.meta.missDistanceM != null &&
      Number.isFinite(data.meta.missDistanceM)
        ? Number(data.meta.missDistanceM.toFixed(2))
        : null;
    kpis.miss_distance_m =
      data.meta.missMetricKind === "target_entry"
        ? "—"
        : (_resolvedRange ?? "—");
    if (
      data.meta.missMetricKind === "target_entry" &&
      _resolvedRange !== null
    ) {
      kpis.target_entry_range_m = _resolvedRange;
    }
    // J-R7.CH6.7 — disambiguate WHAT the miss number is (the same key fed
    // CPA, ballistic CEP, and the min-range fallback indistinguishably). Only
    // when a real value exists; omitted for the "—" sentinel (no provenance to
    // label). 'cpa' + intercepted ⇒ analytic intercept CPA; 'cpa' without ⇒
    // the running closest-approach fallback; 'ballistic_impact' ⇒ open-loop
    // ground-impact-vs-aim CEP (Rule #36 output provenance).
    if (
      data.meta.missDistanceM != null &&
      Number.isFinite(data.meta.missDistanceM)
    ) {
      kpis.miss_metric =
        data.meta.missMetricKind === "ballistic_impact"
          ? "ground CEP"
          : data.meta.missMetricKind === "target_entry"
            ? "target-radius entry"
            : data.meta.missIntercepted
              ? "CPA (intercept)"
              : "closest approach";
    }
    // Signed vertical miss (+up): positive ⇒ target above the missile at
    // closest approach, negative ⇒ below (Zarchan Ch.3 sign convention).
    // Surfaced only when the backend resolved an intercept (finite) —
    // otherwise the key is omitted (no fabricated sign — Rule #36).
    if (
      data.meta.missVerticalM != null &&
      Number.isFinite(data.meta.missVerticalM)
    ) {
      kpis.miss_vertical_m = Number(data.meta.missVerticalM.toFixed(2));
    }
    // MAJOR-4 — intercept-accuracy acceptance gate. Surface PASS/FAIL as a
    // 1/0 KPI (mirrors the `source` flag convention) ONLY when the backend
    // actually evaluated a gate (missHit != null) — otherwise omit the key
    // (no fabricated verdict — Rule #36).
    if (data.meta.missHit != null) {
      kpis.intercept_hit = data.meta.missHit ? 1 : 0;
    }
    // J-R7.MISSION-TARGET-SIM-REACH — physical-footprint + time-on-target
    // gates as 1/0 KPIs, surfaced ONLY when the backend evaluated each gate
    // (Rule #36 — omit the key rather than fabricate a verdict). These are
    // independent of intercept_hit: a run can strike the footprint yet miss
    // the tighter CEP, or arrive on time yet miss, etc.
    if (data.meta.missPhysicalHit != null) {
      kpis.physical_hit = data.meta.missPhysicalHit ? 1 : 0;
    }
    if (data.meta.missTofMet != null) {
      kpis.tof_met = data.meta.missTofMet ? 1 : 0;
    }
    // R7.PAGE29-REACH (Rule #16 F12) — Stage 2.8 terminal-speed success gate.
    // Surface the achieved terminal speed + PASS/FAIL ONLY when the backend
    // evaluated the gate (operator set min_terminal_velocity_mps > 0 AND a
    // finite terminal state existed) — otherwise omit the keys (no fabricated
    // verdict — Rule #36). Informational like intercept_hit / tof_met: it
    // never flips verdict.status, so it cannot block signing.
    if (
      data.meta.terminalVelocityMps != null &&
      Number.isFinite(data.meta.terminalVelocityMps)
    ) {
      kpis.terminal_velocity_mps = Number(
        data.meta.terminalVelocityMps.toFixed(1),
      );
    }
    if (data.meta.terminalVelocityMet != null) {
      kpis.terminal_velocity_met = data.meta.terminalVelocityMet ? 1 : 0;
    }
    // Rule #36 (output provenance — KPI granularity) — tie the line-of-sight
    // rate FIDELITY to the miss KPI. When a homing run resolved a real miss
    // but the backend flagged `rule-16-seeker-los-ideal` (proportional
    // navigation drove on an idealized, noise-free truth LOS rate instead of
    // a noisy fading-memory-filtered seeker measurement — Zarchan Ch.7), the
    // miss distance + command-effort KPIs are OPTIMISTIC. The separate
    // `<RunWarningsBanner>` already says so, but it can be collapsed or live
    // on another Stage 4 tab; surfacing the caveat as a sibling KPI ties it
    // to the number itself so an acceptance / compare decision is never made
    // on the optimistic value in isolation. Derived from the canonical
    // backend signal (`lastRunWarnings`, set immediately before finalize) —
    // never recomputed on the client (Rule #23 single source). Only when a
    // real miss exists; absent for realistic-noise / open-loop / mock runs
    // (no fabricated provenance — Rule #36).
    if (
      data.meta.missDistanceM != null &&
      Number.isFinite(data.meta.missDistanceM)
    ) {
      const losFidelity = simApi.missLosFidelity(warningsForKpis);
      if (losFidelity) kpis.los_fidelity = losFidelity;
      // Companion provenance (Rule #36) — independent of the LOS-rate caveat:
      // when Augmented PN compensated a maneuvering target with the TRUTH
      // target acceleration (the Zarchan Ch.7 three-state estimator was off,
      // backend `rule-16-apn-truth-target-accel`), the miss is optimistic
      // because APN had perfect zero-lag maneuver knowledge. A run can carry
      // both, one, or neither fidelity caveat.
      const maneuverFidelity = simApi.missManeuverFidelity(warningsForKpis);
      if (maneuverFidelity) kpis.maneuver_fidelity = maneuverFidelity;
    }
    // Envelope/geofence/G-load exceedances are evaluation results. Surface
    // them without changing run state or pretending that the run ended early.
    const violationReasons: string[] = [];
    if (envelope?.violated) {
      switch (envelope.violation_reason) {
        case "max_q":
          violationReasons.push(
            `Max-Q exceeded (peak ${Math.round(envelope.peak_q_pa)} Pa > ` +
              `${Math.round(envelope.max_q_pa_configured)} Pa)`,
          );
          break;
        case "geofence_range":
          violationReasons.push(
            `Geofence range exceeded (peak ${Math.round(envelope.peak_range_m)} m > ` +
              `${Math.round(envelope.geofence_max_range_m_configured)} m)`,
          );
          break;
        case "geofence_altitude":
          violationReasons.push(
            `Geofence altitude exceeded (peak ${Math.round(envelope.peak_altitude_m)} m > ` +
              `${Math.round(envelope.geofence_max_altitude_m_configured)} m)`,
          );
          break;
        case "geofence_lateral":
          violationReasons.push(
            `Geofence lateral bound exceeded (peak ${Math.round(envelope.peak_lateral_m)} m > ` +
              `${Math.round(envelope.geofence_lateral_bound_m_configured)} m)`,
          );
          break;
        default:
          violationReasons.push("Structural / geofence envelope exceeded");
      }
    }
    if (gLoad?.violated) {
      violationReasons.push(
        `Max-G exceeded (peak ${gLoad.peak_g_load.toFixed(1)} g > ` +
          `${gLoad.g_load_max_configured.toFixed(1)} g)`,
      );
    }
    if (violationReasons.length > 0) {
      kpis.envelope_violations = violationReasons.join(" + ");
    }
    const finished: RunVerdict = {
      status: _resultReliable ? "pass" : "fail",
      startedAt,
      endedAt: new Date().toISOString(),
      kpis,
      error: _resultReliable
        ? null
        : (data.meta.unreliableReason ?? "simulation output is unreliable"),
      strictPhysicsCheck,
      ablation,
      spin,
      wind,
      gLoad,
      envelope,
      aero,
      propulsion,
      seeker,
      rcs,
      launcher,
      // J-R7.71-ACCEPT — Rule #17 controller-acceptance report (8 canonical
      // Jackson §VII metrics). `null` on unsupported controllers / open-loop
      // runs so the Stage 4.5 panel hides itself (Rule #36, no fabricated card).
      acceptance,
      // J-GNC-SURFACE Work B — miss + success sidecars (Rule #16 reach).
      miss,
      success,
    };
    telemetry.value = data;
    scrubberT.value = 0;
    update({ verdict: finished });
  };

  async function startMockRun(mcOpts?: McRunOptions) {
    const startedAt = new Date().toISOString();
    const verdict: RunVerdict = {
      status: "running",
      startedAt,
      endedAt: null,
      kpis: {},
      ablation: null,
      spin: null,
      wind: null,
      gLoad: null,
      aero: null,
      propulsion: null,
      seeker: null,
      rcs: null,
      launcher: null,
      acceptance: null,
    };
    update({ verdict });
    lastRunWarnings.value = Object.freeze([]);
    lastRunResponse.value = null;
    mcResult.value = null;

    try {
      const cfg = draft.value.config;
      // R3.8.7 / R3.8.8 — read the wizard toggles. The vehicle store is
      // populated by Page17 (aero) + Page18 (thermal) when the operator
      // walks Stage 1; if either is null we fall back to the server's
      // Pydantic defaults (legacy bit-exact run).
      const vehicle = useVehicleStore();
      const gnc = useGncStore();
      // R3.x — variable wind + g-load envelope come from the mission
      // store (Stage 2.6 environment + Stage 2.7 constraints). Either
      // can be null if the operator hasn't reached the page yet — we
      // fall back to the legacy bit-exact path.
      const mission = useSimulationScenarioStore();
      const missionVehicleBindingStore = useMissionVehicleBindingStore();
      missionVehicleBindingStore.ensureEarlyPin();
      const requestedPinnedVehicleId = mission.draft.vehicleId;
      if (requestedPinnedVehicleId != null) {
        // Direct Stage-4 entry can race the MissionWizardLayout pin loader.
        // Resolve the explicit mission pin before any bound physics or visual
        // snapshot is read. Falling through to the live Stage-1 draft here
        // would make the backend run vehicle B while Cinema displays vehicle A.
        await missionVehicleBindingStore.loadPinnedRecord(
          requestedPinnedVehicleId,
        );
        const resolvedPin = missionVehicleBindingStore.binding;
        if (
          resolvedPin.source !== "signed-pin" ||
          resolvedPin.vehicleId !== requestedPinnedVehicleId ||
          resolvedPin.vehicleDraft == null
        ) {
          const detail =
            missionVehicleBindingStore.pinnedLoadError ??
            "signed vehicle record did not resolve";
          throw new Error(
            `Pinned mission vehicle ${requestedPinnedVehicleId} is unavailable: ${detail}`,
          );
        }
      }
      // Resolve every vehicle-owned field from one immutable authority. A
      // mission pin may name signed vehicle B while Stage 1 still displays
      // vehicle A; reading even one field from the live store after this point
      // would create a physically impossible A/B hybrid.
      const boundVehicle = missionVehicleBindingStore.binding;
      if (
        requestedPinnedVehicleId != null &&
        (boundVehicle.source !== "signed-pin" ||
          boundVehicle.vehicleId !== requestedPinnedVehicleId ||
          boundVehicle.vehicleDraft == null ||
          boundVehicle.signedHash == null)
      ) {
        throw new Error(
          `Pinned mission vehicle ${requestedPinnedVehicleId} has no complete signed authority`,
        );
      }
      const executionVehicleDraft = boundVehicle.vehicleDraft ?? vehicle.draft;
      const aero = executionVehicleDraft.aerodynamics;
      const thermal = executionVehicleDraft.thermal;
      const integrationFrame =
        mission.draft.integrationFrame ?? DEFAULT_INTEGRATION_FRAME;
      const earthRotationMode = resolveEarthRotationMode(
        integrationFrame,
        cfg?.earthRotationMode,
      );
      const roundEarthGravityModel =
        integrationFrame === "ecef"
          ? (cfg?.roundEarthGravityModel ?? DEFAULT_ROUND_EARTH_GRAVITY_MODEL)
          : null;
      const env = mission.draft.environment as {
        atmosphere?: "isa" | "custom";
        // J-ENV-MSIS (D8) — empirical-atmosphere climatology selection. null ⇒
        // auto-derive from launch latitude (deriveAtmosphereProfileId); an
        // explicit id is the operator's Change. `isa_standard` ⇒ the run stays
        // on the (extended) US-Standard reference.
        atmosphereProfileId?: AtmosphereProfileId | null;
        windLayers?: MissionWindLayer[];
        surface_temp_c?: number;
        surface_pressure_hpa?: number;
        humidityPct?: number;
      } | null;
      const constraints = mission.draft.constraints as {
        maxG?: number;
        max_q_pa?: number;
        geofence?: {
          max_range_km?: number;
          max_altitude_m?: number;
          lateral_bound_km?: number;
        };
      } | null;
      const windProfile = windLayersToProfile(env?.windLayers ?? null);
      // R7.PAGE27 — Stage 2.6 surface conditions → run atmosphere (Rule
      // #16/#31/#36 F12 closure: pre-fix surface_temp_c/surface_pressure_hpa only
      // reached only Page 2.9 provenance, humidityPct nothing at all, never the
      // 6-DOF density). The isa/custom TOGGLE is the master switch (the page
      // header's "ISA is the standard reference; switch to custom when surface
      // conditions deviate"): in ISA mode the authored values are the reference
      // display only, so we forward null (pure dry US-Standard-1976 → bit-exact,
      // Rule #20) regardless of what sits in the draft; in custom mode the
      // authored deviations apply. Gating here (not server-side) keeps the
      // server API minimal (apply-if-present) and mirrors the Page 2.9 reference
      // mapper (missionEnvironmentFromDraft), so the run and the preview agree
      // on the same air. Wind is NOT gated — it is a separate Wind-profile
      // section, always applied. Forward the raw values; the server owns the
      // ISA-ref ΔT + pressure-ratio + humidity-factor math (single source).
      // Finite-guarded so a corrupt cached draft can't poison the wire (the
      // server 422s on out-of-envelope values via Field(ge/le) regardless).
      const surfaceOverrideAllowed =
        env?.atmosphereProfileId != null
          ? atmosphereProfileAllowsSurfaceOverride(env.atmosphereProfileId)
          : true;
      const isCustomAtmosphere =
        env?.atmosphere === "custom" && surfaceOverrideAllowed;
      const finiteOrNull = (v: unknown): number | null =>
        typeof v === "number" && Number.isFinite(v) ? v : null;
      const surfaceTemperatureC = isCustomAtmosphere
        ? finiteOrNull(env?.surface_temp_c)
        : null;
      const surfacePressureHpa = isCustomAtmosphere
        ? finiteOrNull(env?.surface_pressure_hpa)
        : null;
      const humidityPct = isCustomAtmosphere
        ? finiteOrNull(env?.humidityPct)
        : null;
      // J-UI-REACH-PH1.4 — Legacy saved-scenario overrides. The retired
      // Stage-4 editor no longer authors these values. Precedence on the wire:
      //   saved override > mission-derived value > 0/null Pydantic default
      // `undefined`/`null` ⇒ no override and fall through to the mission chain.
      // See
      // web/src/types/sim.ts::RunOverridesSpec for the full semantics.
      const runOverrides = draft.value.runOverrides ?? {};
      const _operatorGLoad =
        typeof runOverrides.gLoadMax === "number" &&
        Number.isFinite(runOverrides.gLoadMax)
          ? Math.max(0, Math.min(200, runOverrides.gLoadMax))
          : null;
      const gLoadMax =
        _operatorGLoad !== null
          ? _operatorGLoad
          : Number.isFinite(constraints?.maxG)
            ? Math.max(0, Math.min(200, constraints!.maxG ?? 0))
            : 0;
      // Stage 2.7 structural-envelope (max-Q) + geofence reporting.
      // Each 0 disables the corresponding evaluation (legacy bit-exact).
      // Values are finite-guarded + clamped to
      // the RunRequest Field caps so a corrupt cached draft can't 422 the
      // run. Geofence km → m. The lateral cross-track reference heading is
      // derived server-side from launch_heading_deg. @req SR-CONS-ENVELOPE-001
      const geo = constraints?.geofence;
      const clampNonNeg = (v: unknown, max: number): number =>
        typeof v === "number" && Number.isFinite(v)
          ? Math.max(0, Math.min(max, v))
          : 0;
      const maxQPa = clampNonNeg(constraints?.max_q_pa, 1.0e7);
      const geofenceMaxRangeM = clampNonNeg(geo?.max_range_km, 2.0e4) * 1000;
      const geofenceMaxAltitudeM = clampNonNeg(geo?.max_altitude_m, 2.0e6);
      const geofenceLateralBoundM =
        clampNonNeg(geo?.lateral_bound_km, 2.0e4) * 1000;
      // R3.8.4 + R3.8.5 — Forward the launch-mode picker from
      // Page22LaunchSite. null ⇒ ground-launch legacy path on the server.
      // For air/ship modes the server delegates to the C++
      // compute_*_launch_initial_state family.
      const launchMode = mission.draft.launchMode;
      // J-R7.21.21 — Forward the full launchMode when a non-free launcher
      // archetype is picked, even for a GROUND launch. Pre-fix this dropped
      // launchMode whenever mode==='ground', so the Page 2.3
      // LauncherTypePicker selection never reached `/api/runs` (F12
      // runtime-reach gap, MOCK_DEBT launcher-model-missing-port). The server
      // still derives the ground IC from the flat launch_pitch/heading fields
      // when mode==='ground'; it reads launcher_type/launcher_config
      // separately to attach the ILauncherModel constraint on the early
      // flight phase. Air/ship modes forward exactly as before.
      // @req SR-LAUNCH-IFACE-001 Rule #16
      const hasLauncherArchetype =
        launchMode != null &&
        launchMode.launcher_type != null &&
        launchMode.launcher_type !== "free_body";
      const forwardedLaunchMode =
        launchMode && (launchMode.mode !== "ground" || hasLauncherArchetype)
          ? launchMode
          : null;
      // J-R7.59 — launch-site MSL altitude → server atmosphere offset
      // (Finding #2 of the Page 2.2 deep inspection). Pre-fix the sim always
      // queried the atmosphere at sea level; forward the authored site altitude
      // so a ground launch from a plateau sees the correct (thinner) air
      // density. null launchSite (operator hasn't reached Page 2.2) ⇒ 0 (sea
      // level, bit-exact legacy). Finite-guarded so a corrupt cached draft
      // can't poison the run (the server would 422 on NaN regardless).
      const rawLaunchAltM = mission.draft.launchSite?.alt_m;
      const launchAltitudeM =
        typeof rawLaunchAltM === "number" && Number.isFinite(rawLaunchAltM)
          ? rawLaunchAltM
          : 0;
      // J-R7.59.6 — launch-site latitude → server body-force gravity (latitude physics-reach finding
      // of the Page 2.2 deep inspection, the converse of the alt Finding #2
      // above). Pre-fix the absolute launch latitude reached NO physics: body
      // gravity was a flat-earth Constant 9.80665 and the atmosphere density is
      // table-interpolated by geometric altitude, so a pad at the equator flew
      // bit-identically to one at the pole. Forwarding the latitude switches the
      // server to WGS84 Somigliana gravity at the pad so the trajectory really
      // shifts (equator g≈9.780 → higher apogee; pole g≈9.832 → lower).
      // UNDEFINED when no launch site is authored (operator hasn't reached
      // Page 2.2) ⇒ the server keeps Constant gravity (bit-exact, Rule #20) —
      // unlike altitude, the legacy default is NOT 0, so we send the null
      // sentinel rather than a 0 fallback. Finite-guarded so a corrupt cached
      // draft can't reach the wire (the server 422s on NaN via Field(ge=-90,
      // le=90) regardless).
      const rawLaunchLatDeg = mission.draft.launchSite?.lat_deg;
      const launchLatitudeDeg =
        typeof rawLaunchLatDeg === "number" && Number.isFinite(rawLaunchLatDeg)
          ? rawLaunchLatDeg
          : undefined;
      // J-ENV-MSIS (D8 + Phase 5A) — resolve the empirical-atmosphere profile
      // the run consumes. Precedence: an explicit operator selection wins; a
      // null selection auto-derives from the launch latitude band (tropical /
      // midlat / polar). The result is ALWAYS a concrete id, so a fresh mission
      // that never touched Stage 2.6 still flies a documented climatology (the
      // server maps `isa_standard` and null identically to the extended
      // US-Standard reference; a non-ISA id switches to the MSIS column).
      // Rule #20: the derive is a pure function of the (static) latitude — no
      // wall clock, no RNG — so the same draft → the same profile → bit-exact.
      const atmosphereProfileId = env?.atmosphereProfileId
        ? env.atmosphereProfileId
        : deriveAtmosphereProfileId(launchLatitudeDeg ?? null);
      // GEODETIC_TARGET_ECEF §6 (item 10) — launch longitude → per-sample
      // geodetic history anchor (display-only; never reaches the EOM). Same
      // finite-guard as latitude; undefined ⇒ serializer sends null ⇒ the server
      // omits geodetic_lla (no fabricated origin).
      const rawLaunchLonDeg = mission.draft.launchSite?.lon_deg;
      const launchLongitudeDeg =
        typeof rawLaunchLonDeg === "number" && Number.isFinite(rawLaunchLonDeg)
          ? rawLaunchLonDeg
          : undefined;
      // System/operator Earth-model policy. New or unset editable work uses
      // ECEF; flat_ned survives only as an explicit compatibility choice.
      // Page 2.3 owns the launch initial condition. The generated Page 2.9
      // reference is consumed by GNC as an immutable table/path package; it
      // never smuggles a second launch-state authority into this run request.
      // The Page 2.3 value wins, followed by the family default.
      // Pre-fix the Verify quick-run
      // read NEITHER launchSetup field, so an operator who set attitude=45° /
      // azimuth=270° on Page 2.3 flew at
      // the family default — the displayed value was silently ignored (F12
      // partial runtime-reach; the canonical scenario compiler already honoured it,
      // the /runs Verify path did not). Mapping mirrors the server ground-launch
      // quaternion launch-angle conversion exactly (J-LAUNCH-ELEVATION-UNIFY,
      // 2026-06-12 — the field is now elevation_deg, ° from HORIZONTAL, so the
      // launch pitch flows through UNCHANGED with no 90 − x converter):
      //   launch_pitch_deg (elevation) = elevation_deg (° from horizontal)
      //   launch_heading_deg           = azimuth_deg   (compass, 0 = N)
      // launchSetup is null until the operator visits Page 2.3, so a run that
      // never touched 2.3 stays bit-exact on the family default. Page 2.3's
      // default elevation is itself family-aware (getDefaultLaunchAngleDeg),
      // so even "visited 2.3, untouched" reproduces the family default.
      // @req SR-LAUNCH-UI-001 Rule #16 Rule #31
      const launchSetup = mission.draft.launchSetup as {
        elevation_deg?: number;
        azimuth_mode?: "target" | "manual";
        azimuth_deg?: number;
        aiming_azimuth_offset_deg?: number;
      } | null;
      const setupPitchDeg =
        launchSetup != null && Number.isFinite(launchSetup.elevation_deg)
          ? (launchSetup.elevation_deg as number)
          : undefined;
      const setupAimingOffsetDeg =
        launchSetup != null &&
        Number.isFinite(launchSetup.aiming_azimuth_offset_deg)
          ? (launchSetup.aiming_azimuth_offset_deg as number)
          : 0;
      const setupFiringAzimuthDeg =
        launchSetup?.azimuth_mode === "target" && setupAimingOffsetDeg !== 0
          ? (resolveLaunchAzimuth(
              mission.draft.launchSetup,
              mission.draft.launchSite,
              mission.draft.target,
            ).azimuthDeg ?? undefined)
          : launchSetup != null &&
              launchSetup.azimuth_mode !== "target" &&
              Number.isFinite(launchSetup.azimuth_deg)
            ? (launchSetup.azimuth_deg as number)
            : undefined;
      const setupHeadingDeg =
        setupFiringAzimuthDeg !== undefined
          ? physicalLaunchHeadingDeg(
              setupFiringAzimuthDeg,
              setupAimingOffsetDeg,
            )
          : undefined;
      const effLaunchPitchDeg =
        setupPitchDeg !== undefined
          ? setupPitchDeg
          : _familyLaunchAngle(executionVehicleDraft.family);
      // No manual heading falls through to the run-payload default.
      const effLaunchHeadingDeg = setupHeadingDeg;
      const effInitialSpeedMps = undefined;
      // MAJOR-4 — intercept-accuracy acceptance threshold from the mission
      // success criteria (Stage 2.8 Success). Forwarded so the backend
      // can return RunResponse.miss.hit. null ⇒ no gate (raw miss still
      // reported). The block is stored loosely typed in the draft.
      // R7.PAGE29-REACH — min_terminal_velocity_mps joins the read here (Rule
      // #16 F12 closure for the Page 2.8 deep-inspection finding): the Stage
      // 2.9 "Terminal velocity ≥" criterion now reaches the run as
      // RunRequest.min_terminal_velocity_mps instead of dying in the draft.
      // Unit-suffix success fields use snake_case. Legacy drafts are
      // forward-migrated at load and obsolete termination fields are dropped.
      const missionSuccess = mission.draft.success as {
        success?: {
          miss_distance_m?: number;
          time_of_flight_s?: number;
          min_terminal_velocity_mps?: number;
        };
      } | null;
      const explicitSuccessRadiusM =
        missionSuccess?.success?.miss_distance_m != null &&
        Number.isFinite(missionSuccess.success.miss_distance_m)
          ? Math.max(0, missionSuccess.success.miss_distance_m as number)
          : null;
      // Rule #16 (Page 2.5 deep-inspection closure) — the stationary target's
      // "CEP required" (mission.draft.target.cep_m) is the per-target accuracy
      // requirement. Before this it reached only mission provenance and the
      // mission.yaml contract, never the Stage-4 sim hit/miss gate — so the
      // operator's authored CEP did not gate the run (a misleading near-orphan
      // field). Use it as the fallback success radius when no explicit Stage 2.8
      // success criterion is set; the Stage 2.8 missDistance_m (when present)
      // still takes precedence, so every draft that visited Page 2.8 — which
      // bootstraps success — is bit-exact (Rule #20). cep_m=0 ⇒ no gate
      // (a 0 m radius means "perfect-or-miss", never a useful verdict).
      const stationaryCepM =
        mission.draft.target?.type === "stationary" &&
        Number.isFinite(mission.draft.target.cep_m) &&
        mission.draft.target.cep_m > 0
          ? mission.draft.target.cep_m
          : null;
      // J-R7.80 — an area circle's authored radius is the analogous accuracy
      // gate (did the missile land within the area?). Mirrors the stationary
      // cep_m fallback so the Page 2.5 circle radius reaches the run instead of
      // being a near-orphan (Rule #16). geometry = [lat, lon, radius]; radius=0
      // ⇒ no gate (same "perfect-or-miss" rule as cep_m=0 — Rule #36).
      const areaCircleRadiusM =
        mission.draft.target?.type === "area" &&
        mission.draft.target.shape === "circle" &&
        Number.isFinite(mission.draft.target.geometry?.[2]) &&
        (mission.draft.target.geometry[2] as number) > 0
          ? (mission.draft.target.geometry[2] as number)
          : null;
      const _missionSuccessRadiusM =
        explicitSuccessRadiusM ?? stationaryCepM ?? areaCircleRadiusM;
      // J-UI-REACH-PH1.4 — Saved override > mission-derived chain.
      // A finite number (incl. 0) is an explicit override; `null`/absent
      // falls through to the mission chain so a cleared input is treated
      // as "never touched".
      const successRadiusM =
        typeof runOverrides.successRadiusM === "number" &&
        Number.isFinite(runOverrides.successRadiusM)
          ? runOverrides.successRadiusM
          : _missionSuccessRadiusM;
      // J-R7.MISSION-TARGET-SIM-REACH — the stationary target's PHYSICAL
      // footprint ("Target radius", target.radius_m) gates a `physical_hit`
      // verdict DISTINCT from the accuracy CEP gate (success_radius_m). Before
      // this radius_m reached only the mission.yaml contract, never the 6-DOF
      // run. An area circle is also a physical footprint: its radius both gates
      // the area-accuracy verdict and defines first target contact. radius=0 ⇒
      // no physical termination (Rule #36: no fabricated point-target sphere).
      const targetRadiusM =
        mission.draft.target?.type === "stationary" &&
        Number.isFinite(mission.draft.target.radius_m) &&
        mission.draft.target.radius_m > 0
          ? mission.draft.target.radius_m
          : areaCircleRadiusM;
      // J-R7.MISSION-TARGET-SIM-REACH — time-on-target acceptance gate. The
      // wizard sends ONE threshold = Stage 2.8 time_of_flight_s (precedence) ??
      // the Stage 2.5 stationary target tot_s (fallback). This gives tot_s a
      // live-sim consumer AND resolves the Rule #15 tot_s↔Stage-2.9 duplicate
      // (MOCK_DEBT::mission-target-tot-sim-reach) by collapsing both to a single
      // gate. The backend compares it to the achieved ToF (CPA / impact time).
      // 0 ⇒ no gate (a 0 s deadline is never a useful verdict; Rule #36).
      const explicitSuccessTofS =
        missionSuccess?.success?.time_of_flight_s != null &&
        Number.isFinite(missionSuccess.success.time_of_flight_s) &&
        (missionSuccess.success.time_of_flight_s as number) > 0
          ? (missionSuccess.success.time_of_flight_s as number)
          : null;
      const stationaryTotS =
        mission.draft.target?.type === "stationary" &&
        mission.draft.target.tot_s != null &&
        Number.isFinite(mission.draft.target.tot_s) &&
        (mission.draft.target.tot_s as number) > 0
          ? (mission.draft.target.tot_s as number)
          : null;
      const _missionSuccessTofS = explicitSuccessTofS ?? stationaryTotS;
      // J-UI-REACH-PH1.4 — Saved override > mission-derived chain
      // (same `undefined`/`null` semantics as successRadiusM above).
      const successTofS =
        typeof runOverrides.successTofS === "number" &&
        Number.isFinite(runOverrides.successTofS)
          ? runOverrides.successTofS
          : _missionSuccessTofS;
      // R7.PAGE29-REACH (Rule #16 F12) — Stage 2.8 terminal-speed success gate.
      // > 0 ⇒ active (mirrors time_of_flight_s precedence convention); 0 / unset
      // ⇒ no gate (the backend leaves RunResponse.success null — Rule #36). The
      // backend compares the achieved terminal speed (‖vel_ned‖ at impact) to
      // this; the verdict surfaces a `terminal_velocity_met` KPI (informational,
      // never blocks signing — like intercept_hit / tof_met).
      const minTerminalVelocityMps =
        missionSuccess?.success?.min_terminal_velocity_mps != null &&
        Number.isFinite(missionSuccess.success.min_terminal_velocity_mps) &&
        (missionSuccess.success.min_terminal_velocity_mps as number) > 0
          ? (missionSuccess.success.min_terminal_velocity_mps as number)
          : null;
      // J-AER-OVR — repackage the parsed CSV grid (camelCase in the
      // vehicle store) into the snake_case wire shape the server's
      // ``AeroOverrideSpec`` expects. ``null`` ⇒ legacy bit-exact path
      // (server falls through to catalog CSV / synthetic).
      const aeroOverride =
        aero?.csvGrid != null
          ? {
              mach_axis: aero.csvGrid.machAxis,
              alpha_axis_deg: aero.csvGrid.alphaAxisDeg,
              ca: aero.csvGrid.ca,
              cn: aero.csvGrid.cn,
              cm: aero.csvGrid.cm,
              source_filename: aero.csvFilename,
            }
          : null;
      const aeroTableOverrides: simApi.AeroTableOverrideRequest[] | null =
        aero?.aeroTableOverrides && aero.aeroTableOverrides.length > 0
          ? aero.aeroTableOverrides.map((table) => ({
              kind: table.kind,
              header: [...table.header],
              rows: table.rows.map((row) => [...row]),
              source_filename: table.sourceFilename,
            }))
          : null;
      const aeroDampingUnits: "per_radian" | "per_degree" | null =
        aeroTableOverrides?.some((table) => table.kind === "damping_coeffs") ===
        true
          ? (aero?.dampingUnits ?? "per_radian")
          : null;
      // J-R3.7.4 + J-R7.7.5.22 — propulsion + multi-stage wire-through.
      //
      // The Page 1.3 composer wrote its per-stage choices into
      // `vehicle.draft.stages[*].propulsion` (see Page13Stages.vue
      // `onComposerStagesUpdate`). We forward them on two channels:
      //
      //   1. **`propulsion_override`** (J-R3.7.4) — the host Simulator
      //      drives ONE engine class instance. We take the booster
      //      (index 0) and let `composerStageToOverride` filter out
      //      the legacy solid path (returns null on solid). For
      //      multi-stage rockets the upper stages use the legacy CSV /
      //      synthetic thrust curve path through `_build_propulsion`
      //      — liquid/hybrid upper stages with live engine pre-bake
      //      remain a follow-up (R3.7.6 in the original plan).
      //
      //   2. **`stages_override`** (J-R7.7.5.22) — wizard-authored
      //      multi-stage. When the operator built a 2+ stage rocket
      //      from a BLANK draft (no `cloneSource` → catalog SSOT
      //      doesn't carry their per-stage masses), this array
      //      carries per-stage mass / thrust / burn / separation so
      //      the simulator does not silently fall back to the
      //      single-stage catalog default.
      //
      //      Gating: only emitted when (a) the operator has 2+ stages
      //      AND (b) every stage carries a populated `propulsion`
      //      object AND (c) there is no `cloneSource` (catalog clones
      //      already drive `_mass_properties` end-to-end from the
      //      on-disk SSOT). Catalog clones therefore stay bit-exact
      //      and untouched by this wire — only blank/custom multi-
      //      stage rockets get the override.
      //
      // @req SR-PROP-WIRE-001 SR-PROP-WIRE-002 SR-PROP-WIRE-003
      // @req SR-DSN-MULTISTAGE-WIRE-002 Rule #16 wizard closure
      const firstStagePropulsion =
        executionVehicleDraft.stages[0]?.propulsion ?? null;
      const propulsionOverride = firstStagePropulsion
        ? composerStageToOverride(firstStagePropulsion)
        : null;
      const stagesOverride = buildStagesOverride(executionVehicleDraft);
      const discreteCommands = resolveGncDiscreteCommandsForRun(
        gnc.draft.discreteCommands,
        executionVehicleDraft,
        gnc.signedAt !== null,
      );
      // J-ARCH-SEEKER-MOVE — Seeker config now lives in the GNC store
      // (Stage 3.3b) with an explicit enable/disable toggle. The seeker
      // is a guidance subsystem, not a vehicle property.
      //
      // Historical VehicleDraft.seekerConfig / components.seekerKind fields
      // remain readable for signed-record compatibility, but have no runtime
      // authority. Stage 3.3b is the sole seeker authoring surface.
      //
      // Target position comes only from the Mission store: the immutable
      // catalog-native pose or the Stage 2.4/2.5 geographic target. Hidden
      // vehicle.components target fields are deliberately ignored.
      //
      // @req SR-SEE-WIRE-001 SR-SEE-WIRE-002 SR-SEE-WIRE-003
      const gncSeeker = gnc.draft.seeker;
      const seekerOverride =
        gncSeeker?.enabled === true && gncSeeker.config != null
          ? gncSeeker.config
          : null;
      // ── Engagement target → target_pose (NED, launch-anchored) ───────────
      //
      // PRIMARY (J-R7.55 — Rule #16 F12 closure): the Stage 2.4/2.5 mission
      // target wins. Seeker fail-safe: a seeker_override
      // without a target_pose would 422 via `_seeker_requires_target`, so
      // the helper drops the seeker silently when no target is resolvable.
      //
      // J-GNC-LIVE-LAB.SEEKER-TARGET-BRIDGE (2026-06-08) — extracted into the
      // `buildTargetPoseForRun` composer (Rule #23) so the new GNC Flow View
      // (`web/src/views/stage3/GncFlowView.vue`) consumes the SAME pair via a
      // single helper instead of duplicating this 50-line contract (the
      // founding fault: the Flow View's parallel `buildCurrentRequest`
      // forwarded the seeker but never built `target_pose`, 422-ing every
      // live re-run the moment the operator enabled the seeker on Stage 3.3b).
      const {
        targetPose: targetPoseRequest,
        targetGeodetic: targetGeodeticRequest,
        seekerOverrideForRun,
      } = buildTargetPoseForRun({
        missionTargetPose: mission.draft.targetPose,
        missionTarget: mission.draft.target,
        missionLaunchSite: mission.draft.launchSite,
        seekerOverride,
      });
      // J-ARCH-TVC-RCS-MOVE — RCS config now lives in the GNC store
      // (Stage 3.5 Allocation) with the TVC/RCS toggles. Historical
      // vehicle.components values are persisted only; they never command
      // the simulator.
      // @req SR-RCS-WIRE-001 SR-RCS-WIRE-002 SR-RCS-WIRE-003
      const gncActuators = gnc.draft.actuators;
      // J-ACT-MODEL — Simulation fin-servo model (Stage 3.5 GNC). Forward
      // the operator-authored plant dynamics (camelCase UI → snake_case
      // wire, Rule #14) so the simulator's ActuatorModel matches the plant
      // the autopilot was designed against. null ⇒ generic default
      // actuator dynamics (bit-exact legacy). DISTINCT from the Stage 6.0
      // hardware servo pick (BOM) — this is the sim model, not procurement.
      // @req SR-DSN-ACTUATOR-MODEL-WIRE-001 Rule #9 Rule #16
      const actuatorOverrideRequest = finServoModelToActuatorOverride(
        gncActuators?.finServoModel,
      );
      // R7.1.1 — Fissure B closure: forward the Stage 3 GNC picks to
      // /api/runs. Until this wire-up, useSimStore read useVehicleStore
      // + useSimulationScenarioStore but NOT useGncStore — so the operator's
      // Stage 3 controller/guidance/nav choices were silently dropped
      // and the server fell back to the open-loop path. The Pydantic
      // shape on the server (RunRequest.{navigation_backend,
      // guidance_backend, control_backend, allocation_backend}) was
      // already wired in Track B / J-TB.5; only the frontend leg was
      // missing. Each field stays optional — when the operator hasn't
      // touched Stage 3 yet, the corresponding sub-draft is null and
      // we forward `null`, which the server treats as the legacy
      // open-loop path (bit-exact with pre-R7.1.1 runs).
      // @req SR-CTL-WIRE-001 SR-CTL-WIRE-002 SR-CTL-WIRE-003
      const navigationBackend = gnc.draft.navigation?.backend ?? null;
      const controlBackend = gnc.draft.control?.backend ?? null;
      const allocationBackend = gnc.draft.allocation?.backend ?? null;
      // J-FRG (Fused Reserve GNC) — the opt-in merged v4-clone mode. Draft
      // uses kebab 'fused-reserve'; the wire (Pydantic RunRequest.gnc_mode)
      // is snake 'fused_reserve'. Default 'separated' ⇒ byte-identical legacy
      // chain (Rule #20). See PLANS/FUSED_RESERVE_GNC/.
      const gncModeWire =
        (gnc.draft.gncMode ?? "separated") === "fused-reserve"
          ? "fused_reserve"
          : "separated";
      // J-ATH — speed-hold autothrottle (Stage 3.3). Forwarded only when the
      // operator enabled it; the server (and C++ runner) gate it to air-breathing
      // propulsion (Rule #18). null ⇒ engine at the simulator default throttle.
      const athSpec = gnc.draft.autothrottle;
      const autothrottleReq: simApi.AutothrottleRequest | null =
        athSpec && athSpec.enabled
          ? {
              enabled: true,
              target_mach: athSpec.targetMach,
              kp: athSpec.kp,
              ki: athSpec.ki,
              // J-UI-REACH-PH3.4 — throttle envelope + deadband. Each
              // undefined ⇒ omitted from wire ⇒ C++ default ⇒ bit-exact
              // pre-PH3.4 (Rule #20).
              ...(Number.isFinite(athSpec.throttleMin)
                ? { throttle_min: athSpec.throttleMin }
                : {}),
              ...(Number.isFinite(athSpec.throttleMax)
                ? { throttle_max: athSpec.throttleMax }
                : {}),
              ...(Number.isFinite(athSpec.deadbandMach)
                ? { deadband_mach: athSpec.deadbandMach }
                : {}),
            }
          : null;
      // Stage 3.3 stores guidance per flight phase (boost/coast/terminal) for
      // legacy drafts. `guidance_backend` is still sent (collapsed
      // terminal→coast→boost) as the single-law fallback for callers/paths
      // that ignore the program (backward compatible).
      const guidancePerPhase = gnc.draft.guidance?.perPhase ?? null;
      const guidanceBackend: GuidanceBackend | null =
        guidancePerPhase?.terminal ??
        guidancePerPhase?.coast ??
        guidancePerPhase?.boost ??
        null;
      // J-GNC-FP (GNC_FLIGHT_PHASE_GUIDANCE_PROGRAM_PLAN §3.1/§6) —
      // `guidance_program` is the ONLY sequencing wire. The legacy
      // boost/coast/terminal `perPhase` buckets are NO LONGER sent as
      // `guidance_per_phase` (the server now rejects that field with 422);
      // they are converted here into an explicit single-decision program:
      //   boost → runs until Burnout, coast → until Terminal(11) is reached,
      // and the LAST present bucket runs to end-of-flight (`manual`, so the
      // program satisfies the server's "last segment is immediate/manual"
      // rule). An operator-authored `program` always wins over the buckets.
      // camelCase draft → snake_case wire (Rule #14).
      const guidanceProgramDraft = gnc.draft.guidance?.program ?? null;
      const guidanceProgramWire: GuidanceProgramWireSegment[] | null = (() => {
        let segs: GuidancePhase[] = [];
        if (guidanceProgramDraft && guidanceProgramDraft.length > 0) {
          segs = guidanceProgramDraft.map((seg) => ({
            lawId: seg.lawId,
            guard: seg.guard,
            guardValue: seg.guardValue ?? null,
            // J-APE — carry the per-segment phase-applicability override.
            forcePhaseOverride: seg.forcePhaseOverride === true,
            referenceEpoch: seg.referenceEpoch,
            preactivationPolicy: seg.preactivationPolicy,
            resetPolicy: seg.resetPolicy,
            guardDwellS: seg.guardDwellS,
            handoffType: seg.handoffType,
            handoffDurationS: seg.handoffDurationS,
            handoffSlewRateMps3: seg.handoffSlewRateMps3,
          }));
        } else if (guidancePerPhase) {
          // Legacy boost/coast/terminal buckets → explicit program via the
          // shared converter (Rule #23 SSOT — same logic the saved-scenario
          // migration uses): boost→burnout, coast→Terminal(11), last bucket
          // forced to a terminal guard.
          segs = perPhaseToProgram(guidancePerPhase);
        }
        const filtered = segs.filter(
          (seg) => typeof seg.lawId === "string" && seg.lawId.length > 0,
        );
        if (filtered.length === 0) return null;
        return filtered.map((seg) => guidancePhaseToWire(seg));
      })();
      // J-R7.1.2 — Fissure C closure: forward the operator's rocket
      // selection to the server. Until this wire-up, /api/runs always
      // received `preset: 'single_stage_tactical'` (the legacy alias
      // resolving to Qabthah1) regardless of which rocket the operator
      // picked from the library — so every simulation ran the same
      // mass / aero / propulsion irrespective of UI choices. The server
      // already accepts ANY catalog rocket id as the preset name (see
      // `presets._registry()` — fleet ids and aliases share one map),
      // so we only need to forward the right id.
      //
      // J-CLONESOURCE-SEMANTIC-SPLIT (2026-06-22) — resolution order
      // tightened to honour the lineage split. The pre-plan order had
      // `vehicle.draft.cloneSource` at position #1 unconditionally; a
      // family-default draft (cloneSource silently set by
      // IdentityFamilyPicker reset) would route through the catalog
      // preset for the rep rocket — meaning the operator who "started
      // blank" actually ran Qabthah1's mass/aero/propulsion at
      // simulator level (§54 silent-data-leak at the wire). Post-plan
      // the lineage drives which channel feeds the preset:
      //
      //   1. library-clone → ``vehicle.draft.cloneSource`` (operator's
      //      explicit catalog pick — same priority as pre-plan).
      //   2. family-default → ``physicsLineage.representativeId`` so
      //      the simulator still runs the rep's physics (the operator
      //      DID seed from it) but the source channel is honest. The
      //      run wire's outgoing audit envelope (Workstream D) will
      //      tag preset_source='family-default-via-<repId>' so a
      //      verifier can distinguish this from an explicit clone.
      //   3. ``rocketStore.selectedId`` — set by future entry points
      //      (e.g. RocketProductPageView "Select" button) once they
      //      adopt the central selection state.
      //   4. ``rocketStore.defaultRocketId`` — catalog default (first
      //      single_stage rocket). Honours the operator's *implicit*
      //      preference when no explicit selection has been made.
      //   5. ``'single_stage_tactical'`` — final fallback for callers
      //      that mount useSimStore before the catalog has loaded
      //      (e.g. unit tests). Resolves to Qabthah1 server-side.
      //
      // The chain reduces to the pre-plan order when lineage='scratch'
      // (resolveLineagePresetId returns null on that arm, so resolution
      // falls through to rocketStore — bit-exact with pre-plan behaviour
      // for scratch authoring).
      //
      // @req SR-SIM-WIRE-001
      const rocketStore = useRocketStore();
      const lineageResolution = resolveLineagePresetIdWithSource(
        executionVehicleDraft,
      );
      // J-CLONESOURCE-SEMANTIC-SPLIT Workstream C Lane C3 (2026-06-22) —
      // resolve presetId AND tag WHICH channel produced it, so the
      // outgoing RunRequest carries the provenance enum to the server's
      // audit chain (preset_source). The branch that supplies presetId
      // is the same branch that names preset_source so the two stay
      // strictly coherent (Rule #20 — the canonical-JSON RunRequest
      // hash now folds preset_source in, so any divergence would break
      // request_hash determinism).
      let presetId: string;
      let presetSource:
        | "operator-clone"
        | "family-default"
        | "rocket-store-explicit"
        | "rocket-store-default"
        | "hardcoded-fallback";
      if (lineageResolution.presetId !== null) {
        presetId = lineageResolution.presetId;
        presetSource =
          lineageResolution.source === "library-clone"
            ? "operator-clone"
            : "family-default";
      } else if (rocketStore.selectedId != null) {
        presetId = rocketStore.selectedId;
        presetSource = "rocket-store-explicit";
      } else if (rocketStore.defaultRocketId != null) {
        presetId = rocketStore.defaultRocketId;
        presetSource = "rocket-store-default";
      } else {
        presetId = "single_stage_tactical";
        presetSource = "hardcoded-fallback";
      }
      // J-R7.1.2 — Phase B closure: forward the GNC tuning knobs from
      // Stage 3's slider panels. Until R7.1.2 the wizard's
      // ``guidance.pnGain``, ``control.gains``, ``navigation.q/r``,
      // and ``sensors.noiseMultipliers`` were UI theatre — the
      // factories on the server received only the *backend id* and
      // ignored every numeric tuning. Each ``*_params`` block below
      // is built only when the wizard has authored at least one field
      // for it; otherwise we send `null` so the server's factory
      // falls back to C++ canonical defaults (bit-exact with pre-
      // R7.1.2 callers). Allocation params are not yet wired on the
      // wizard side — the existing ``AllocationSpec.mixer`` is a
      // free-form string that does not map to the C++ blender's
      // q_low_pa / q_high_pa thresholds. A dedicated UI panel is
      // tracked as a follow-up; until then this stays null.
      // @req SR-GUI-WIRE-001 SR-CTL-WIRE-PARAMS-001 SR-NAV-WIRE-PARAMS-001
      // J-R7.GUID-FORM — forward the full Stage 3.3 guidance tuning surface
      // (pn_gain + accel_cmd_max + optimal_pn_n_prime + los_rate_filter_cutoff_hz).
      // Each knob is included ONLY when the operator authored a finite value, so
      // an untouched panel still emits `null` guidance_params → C++ canonical
      // defaults (bit-exact with pre-form callers). @req SR-GUI-WIRE-001 Rule #16
      const guidanceSpec = gnc.draft.guidance;
      const guidanceParams: simApi.GuidanceParamsRequest | null = (() => {
        if (!guidanceSpec) return null;
        const gp: simApi.GuidanceParamsRequest = {};
        if (guidanceSpec.pnGain != null && Number.isFinite(guidanceSpec.pnGain))
          gp.pn_gain = guidanceSpec.pnGain;
        if (
          guidanceSpec.accelCmdMax != null &&
          Number.isFinite(guidanceSpec.accelCmdMax)
        )
          gp.accel_cmd_max = guidanceSpec.accelCmdMax;
        if (
          guidanceSpec.optimalPnNPrime != null &&
          Number.isFinite(guidanceSpec.optimalPnNPrime)
        )
          gp.optimal_pn_n_prime = guidanceSpec.optimalPnNPrime;
        if (
          guidanceSpec.losRateFilterCutoffHz != null &&
          Number.isFinite(guidanceSpec.losRateFilterCutoffHz)
        )
          gp.los_rate_filter_cutoff_hz = guidanceSpec.losRateFilterCutoffHz;
        // J-R7.RULE41.2 — boost pitch-program mode + burnout pitch. γ₀ itself is
        // seeded server-side from launch_pitch_deg (Rule #41), so only the
        // operator's MODE choice + programmed burnout pitch travel here.
        if (guidanceSpec.pitchProgramMode != null)
          gp.pitch_program_mode = guidanceSpec.pitchProgramMode;
        if (
          guidanceSpec.pitchProgramBurnoutPitchDeg != null &&
          Number.isFinite(guidanceSpec.pitchProgramBurnoutPitchDeg)
        )
          gp.pitch_program_burnout_pitch_deg =
            guidanceSpec.pitchProgramBurnoutPitchDeg;
        // J-GNC-PITCHTAB — Tabulated θ(t) schedule. Only travels when the mode
        // is 'tabulated' and the operator authored knots; serialized as parallel
        // (s, deg) arrays paired 1:1 (mirrors the server model_validator).
        if (
          guidanceSpec.pitchProgramMode === "tabulated" &&
          guidanceSpec.pitchSchedule != null &&
          guidanceSpec.pitchSchedule.length > 0
        ) {
          const rows = guidanceSpec.pitchSchedule.filter(
            (r) => Number.isFinite(r.timeS) && Number.isFinite(r.pitchDeg),
          );
          if (rows.length > 0) {
            gp.pitch_program_schedule_s = rows.map((r) => r.timeS);
            gp.pitch_program_schedule_deg = rows.map((r) => r.pitchDeg);
            if (rows.every((r) => Number.isFinite(r.bearingDeg))) {
              gp.pitch_program_bearing_schedule_deg = rows.map(
                (r) => r.bearingDeg!,
              );
            }
          }
        }
        // Bang-Bang RCS tunables (Wertz §18.6) — λ / U_max / ε.
        if (
          guidanceSpec.bangBangLambda != null &&
          Number.isFinite(guidanceSpec.bangBangLambda)
        )
          gp.bang_bang_lambda = guidanceSpec.bangBangLambda;
        if (
          guidanceSpec.bangBangUMaxMps2 != null &&
          Number.isFinite(guidanceSpec.bangBangUMaxMps2)
        )
          gp.bang_bang_u_max_mps2 = guidanceSpec.bangBangUMaxMps2;
        if (
          guidanceSpec.bangBangEpsilon != null &&
          Number.isFinite(guidanceSpec.bangBangEpsilon)
        )
          gp.bang_bang_epsilon = guidanceSpec.bangBangEpsilon;
        // J-R7.GUIDANCE-PARAMS — clos / igc / impact-angle / sliding-mode /
        // pure-pursuit tunables. Each included only when authored + finite.
        if (guidanceSpec.closKp != null && Number.isFinite(guidanceSpec.closKp))
          gp.clos_kp = guidanceSpec.closKp;
        if (guidanceSpec.closKd != null && Number.isFinite(guidanceSpec.closKd))
          gp.clos_kd = guidanceSpec.closKd;
        if (guidanceSpec.igcN != null && Number.isFinite(guidanceSpec.igcN))
          gp.igc_n = guidanceSpec.igcN;
        if (
          guidanceSpec.igcAngularAccelMaxRadS2 != null &&
          Number.isFinite(guidanceSpec.igcAngularAccelMaxRadS2)
        )
          gp.igc_angular_accel_max_rad_s2 =
            guidanceSpec.igcAngularAccelMaxRadS2;
        if (
          guidanceSpec.impactAngleN1 != null &&
          Number.isFinite(guidanceSpec.impactAngleN1)
        )
          gp.impact_angle_n1 = guidanceSpec.impactAngleN1;
        if (
          guidanceSpec.impactAngleN2 != null &&
          Number.isFinite(guidanceSpec.impactAngleN2)
        )
          gp.impact_angle_n2 = guidanceSpec.impactAngleN2;
        if (
          guidanceSpec.impactAngleGammaDeg != null &&
          Number.isFinite(guidanceSpec.impactAngleGammaDeg)
        )
          gp.impact_angle_gamma_deg = guidanceSpec.impactAngleGammaDeg;
        if (guidanceSpec.smcK != null && Number.isFinite(guidanceSpec.smcK))
          gp.smc_k = guidanceSpec.smcK;
        if (guidanceSpec.smcPhi != null && Number.isFinite(guidanceSpec.smcPhi))
          gp.smc_phi = guidanceSpec.smcPhi;
        if (
          guidanceSpec.purePursuitK != null &&
          Number.isFinite(guidanceSpec.purePursuitK)
        )
          gp.pure_pursuit_k = guidanceSpec.purePursuitK;
        // J-CRUISE-ALT — cruise level-hold (CruiseGuidance). Closes the Rule #16
        // orphan: the fields existed end-to-end (GuidanceSpec → schemas →
        // _make_cruise_config → CruiseConfig) but no producer mapped them.
        // Unset ⇒ omitted ⇒ the law holds the captured handoff altitude (C++
        // default, bit-exact); sea_skim_altitude_m > 0 overrides it (anti-ship).
        if (
          guidanceSpec.cruiseAltitudeM != null &&
          Number.isFinite(guidanceSpec.cruiseAltitudeM)
        )
          gp.cruise_altitude_m = guidanceSpec.cruiseAltitudeM;
        if (
          guidanceSpec.seaSkimAltitudeM != null &&
          Number.isFinite(guidanceSpec.seaSkimAltitudeM)
        )
          gp.sea_skim_altitude_m = guidanceSpec.seaSkimAltitudeM;
        // J-M130-FIX2 — boost-phase climb / hold altitude forward
        // (BoostAltHoldGuidance). Unset ⇒ omitted ⇒ capture-at-first-call
        // (C++ default, bit-exact).
        if (
          guidanceSpec.boostAltHoldAltitudeM != null &&
          Number.isFinite(guidanceSpec.boostAltHoldAltitudeM)
        )
          gp.boost_alt_hold_altitude_m = guidanceSpec.boostAltHoldAltitudeM;
        // J-BOOST-ALT-HOLD-CASCADE-ROUTE — routing flag (Rule #18). false ⇒
        // cascade path (catalog default); true ⇒ direct-fin M130 literal.
        if (typeof guidanceSpec.boostAltHoldDirectFinOutput === "boolean")
          gp.boost_alt_hold_direct_fin_output =
            guidanceSpec.boostAltHoldDirectFinOutput;
        // J-QABTHAH1-WINGLESS-FIX — direct-fin PID gains forward.
        if (
          guidanceSpec.boostAltHoldKp != null &&
          Number.isFinite(guidanceSpec.boostAltHoldKp)
        )
          gp.boost_alt_hold_kp = guidanceSpec.boostAltHoldKp;
        if (
          guidanceSpec.boostAltHoldKi != null &&
          Number.isFinite(guidanceSpec.boostAltHoldKi)
        )
          gp.boost_alt_hold_ki = guidanceSpec.boostAltHoldKi;
        if (
          guidanceSpec.boostAltHoldKd != null &&
          Number.isFinite(guidanceSpec.boostAltHoldKd)
        )
          gp.boost_alt_hold_kd = guidanceSpec.boostAltHoldKd;
        if (
          guidanceSpec.boostAltHoldCmdLimitRad != null &&
          Number.isFinite(guidanceSpec.boostAltHoldCmdLimitRad)
        )
          gp.boost_alt_hold_cmd_limit_rad =
            guidanceSpec.boostAltHoldCmdLimitRad;
        // J-QABTHAH1-BOOST-RATE-LOOP — inner pitch-rate damping gain forward.
        if (
          guidanceSpec.boostAltHoldKRateDamp != null &&
          Number.isFinite(guidanceSpec.boostAltHoldKRateDamp)
        )
          gp.boost_alt_hold_k_rate_damp = guidanceSpec.boostAltHoldKRateDamp;
        // J-M130-FIX3 — biased-PN impact-angle + Bref decay forward
        // (PnBiasedGuidance). Unset ⇒ omitted ⇒ C++ PnBiasedConfig defaults
        // (bit-exact, Rule #20).
        if (
          guidanceSpec.impactAngleDeg != null &&
          Number.isFinite(guidanceSpec.impactAngleDeg)
        )
          gp.impact_angle_deg = guidanceSpec.impactAngleDeg;
        if (
          guidanceSpec.tauBiasS != null &&
          Number.isFinite(guidanceSpec.tauBiasS)
        )
          gp.tau_bias_s = guidanceSpec.tauBiasS;
        // J-R7.RULE55.2 (D3) — equilibrium-glide L/D forward. Closes the
        // sibling Rule #16 orphan to cruise-altitude above. The persist
        // (gnc_config.GuidanceConfig.lift_drag_ratio) + run-wire
        // (schemas.GuidanceParams.lift_drag_ratio) + factory
        // (_make_glide_config) + C++ (GlideConfig.lift_drag_ratio) chain
        // already existed but this inline builder dropped the field so
        // every glide run pinned to the C++ MVP default (3.0). F55 wider-
        // scope blind spot: the founding Rule #55 gate inspected only
        // `buildRunRequestPayload` (outer payload helper), not this inline
        // guidance_params IIFE where the actual field-by-field copy
        // happens. Rule #55 expansion below registers this builder + the
        // 3 siblings (control/navigation/allocation) so the same dropout
        // pattern is machine-checked going forward.
        if (
          guidanceSpec.liftDragRatio != null &&
          Number.isFinite(guidanceSpec.liftDragRatio)
        )
          gp.lift_drag_ratio = guidanceSpec.liftDragRatio;
        // J-INFLUENCE.3.UI — accel-path guidance gains (Rule #99). Close the
        // dual-path silent backdoor: until 2026-06-12 the cruise altitude-hold
        // and glide γ-tracking accel commands consumed by the default three-
        // loop autopilot used hard-coded literals (0.5 / 1.5 / 2.0), while the
        // attitude-path siblings (k_alt / k_vz / k_gamma) reached only the
        // quat-tracking autopilots — so operator tuning had zero effect under
        // the crash-free default. Each field is forwarded only when authored +
        // finite; unset ⇒ omitted ⇒ C++ default = legacy literal ⇒ bit-exact.
        if (
          guidanceSpec.kAltAccelMps2PerM != null &&
          Number.isFinite(guidanceSpec.kAltAccelMps2PerM)
        )
          gp.k_alt_accel_mps2_per_m = guidanceSpec.kAltAccelMps2PerM;
        if (
          guidanceSpec.kVzAccelMps2PerMps != null &&
          Number.isFinite(guidanceSpec.kVzAccelMps2PerMps)
        )
          gp.k_vz_accel_mps2_per_mps = guidanceSpec.kVzAccelMps2PerMps;
        if (
          guidanceSpec.kGammaAccel != null &&
          Number.isFinite(guidanceSpec.kGammaAccel)
        )
          gp.k_gamma_accel = guidanceSpec.kGammaAccel;
        // ── J-GUIDANCE-ATT-GAINS (2026-07-10) — attitude-path gains
        // (Rule #36 provenance + Rule #99 tunability). Twins of the
        // accel-path gains above; consumed by the Cruise/Glide/PnBiased
        // config builders when the operator picks that law. Each
        // absent ⇒ C++ default ⇒ pre-fix trajectory bit-identical.
        if (
          guidanceSpec.cruiseAlphaTrimDeg != null &&
          Number.isFinite(guidanceSpec.cruiseAlphaTrimDeg)
        )
          gp.cruise_alpha_trim_deg = guidanceSpec.cruiseAlphaTrimDeg;
        if (
          guidanceSpec.cruiseKAlt != null &&
          Number.isFinite(guidanceSpec.cruiseKAlt)
        )
          gp.cruise_k_alt = guidanceSpec.cruiseKAlt;
        if (
          guidanceSpec.cruiseKVz != null &&
          Number.isFinite(guidanceSpec.cruiseKVz)
        )
          gp.cruise_k_vz = guidanceSpec.cruiseKVz;
        if (
          guidanceSpec.cruiseKI != null &&
          Number.isFinite(guidanceSpec.cruiseKI)
        )
          gp.cruise_k_i = guidanceSpec.cruiseKI;
        if (
          guidanceSpec.glideAlphaTrimDeg != null &&
          Number.isFinite(guidanceSpec.glideAlphaTrimDeg)
        )
          gp.glide_alpha_trim_deg = guidanceSpec.glideAlphaTrimDeg;
        if (
          guidanceSpec.glideKGamma != null &&
          Number.isFinite(guidanceSpec.glideKGamma)
        )
          gp.glide_k_gamma = guidanceSpec.glideKGamma;
        if (
          guidanceSpec.pnBiasedAlphaTrimDeg != null &&
          Number.isFinite(guidanceSpec.pnBiasedAlphaTrimDeg)
        )
          gp.pn_biased_alpha_trim_deg = guidanceSpec.pnBiasedAlphaTrimDeg;
        if (
          guidanceSpec.pnBiasedKAttRadPerMps2 != null &&
          Number.isFinite(guidanceSpec.pnBiasedKAttRadPerMps2)
        )
          gp.pn_biased_k_att_rad_per_mps2 = guidanceSpec.pnBiasedKAttRadPerMps2;
        if (
          guidanceSpec.pnBiasedAttBiasLimitRad != null &&
          Number.isFinite(guidanceSpec.pnBiasedAttBiasLimitRad)
        )
          gp.pn_biased_att_bias_limit_rad =
            guidanceSpec.pnBiasedAttBiasLimitRad;
        return Object.keys(gp).length ? gp : null;
      })();
      const controlSpec = gnc.draft.control;
      const controlGains = controlSpec?.gains;
      const controlParamsPassthrough = sanitizeControlParamsPassthrough(
        (
          controlSpec as unknown as
            | { params?: Record<string, unknown> }
            | null
            | undefined
        )?.params,
      );
      const hasControlParamsPassthrough = controlParamsPassthrough !== null;
      // Pid-cascade is the only autopilot wired to the (kp, ki, kd)
      // triple right now. For other backends (lqr, three-loop, ...)
      // the wizard's gains panel is repurposed — sending the gains
      // when the operator has not picked pid-cascade would be a
      // mis-mapping. Gate accordingly.
      const isPidLikeControl =
        controlBackend === "pid-cascade" || controlBackend === null;
      // J-R7.CH7.14 — three-loop tuning (Ka/Kq/Kd/Kroll + per-axis
      // moment_max). Only emitted when the operator picked the three-loop
      // backend; each knob is forwarded only when finite so an untouched
      // panel stays bit-exact with the C++ defaults (Rule #20).
      const tl = controlSpec?.threeLoop;
      const threeLoopParams: simApi.ControlParamsRequest | null =
        controlBackend === "three-loop" && tl
          ? {
              ...(Number.isFinite(tl.kA) ? { three_loop_k_a: tl.kA } : {}),
              ...(Number.isFinite(tl.kQ) ? { three_loop_k_q: tl.kQ } : {}),
              ...(Number.isFinite(tl.kD) ? { three_loop_k_d: tl.kD } : {}),
              ...(Number.isFinite(tl.kRoll)
                ? { three_loop_k_roll: tl.kRoll }
                : {}),
              ...(Array.isArray(tl.momentMax) &&
              tl.momentMax.length === 3 &&
              tl.momentMax.every((m) => Number.isFinite(m) && m > 0)
                ? { three_loop_moment_max: [...tl.momentMax] }
                : {}),
              // J-UI-REACH-PH2.3 — outer accel-loop tuning. Each
              // undefined ⇒ skip ⇒ C++ default ⇒ bit-exact pre-PH2.3.
              ...(Number.isFinite(tl.tA) ? { three_loop_t_a: tl.tA } : {}),
              ...(Number.isFinite(tl.kIA) ? { three_loop_k_i_a: tl.kIA } : {}),
              ...(Number.isFinite(tl.accelIntClamp)
                ? { three_loop_accel_int_clamp: tl.accelIntClamp }
                : {}),
              ...(Number.isFinite(tl.qCmdMax)
                ? { three_loop_q_cmd_max: tl.qCmdMax }
                : {}),
              ...(Number.isFinite(tl.accelAuthorityQbarCoeff)
                ? {
                    three_loop_accel_authority_qbar_coeff:
                      tl.accelAuthorityQbarCoeff,
                  }
                : {}),
              ...(Number.isFinite(tl.accelAuthorityFloorMps2)
                ? {
                    three_loop_accel_authority_floor_mps2:
                      tl.accelAuthorityFloorMps2,
                  }
                : {}),
            }
          : null;
      // J-UI-REACH-PH1.2 — Per-axis PID rate-loop overrides applied
      // AFTER the broadcast triple. The backend's gnc_factories.
      // _apply_pid_gains() implements the same two-stage precedence
      // (broadcast first, per-axis wins on its axis). Forwarding here
      // ONLY when at least one per-axis is finite so a wire with only
      // the broadcast triple stays byte-identical to pre-PH1.2.
      const perAxis = controlSpec?.perAxisGains;
      const perAxisHasAny =
        perAxis !== undefined &&
        perAxis !== null &&
        (Number.isFinite(perAxis.kpPitch) ||
          Number.isFinite(perAxis.kiPitch) ||
          Number.isFinite(perAxis.kdPitch) ||
          Number.isFinite(perAxis.kpYaw) ||
          Number.isFinite(perAxis.kiYaw) ||
          Number.isFinite(perAxis.kdYaw) ||
          Number.isFinite(perAxis.kpRoll) ||
          Number.isFinite(perAxis.kiRoll) ||
          Number.isFinite(perAxis.kdRoll));
      const broadcastHasAny =
        controlGains !== undefined &&
        controlGains !== null &&
        (Number.isFinite(controlGains.kp) ||
          Number.isFinite(controlGains.ki) ||
          Number.isFinite(controlGains.kd));
      // J-UI-REACH-PH2.1 — Outer attitude-loop overrides (cascade middle
      // layer). The C++ PIDCascadeParams attitude-loop fields. Forwarded
      // ONLY when at least one is finite so a wire with neither rate nor
      // attitude overrides stays byte-identical to pre-PH2.1.
      const attLoop = controlSpec?.attitudeLoop;
      const attLoopHasAny =
        attLoop !== undefined &&
        attLoop !== null &&
        (Number.isFinite(attLoop.kAttPitch) ||
          Number.isFinite(attLoop.kAttYaw) ||
          Number.isFinite(attLoop.kAttRoll) ||
          Number.isFinite(attLoop.kAttIPitch) ||
          Number.isFinite(attLoop.kAttIYaw) ||
          Number.isFinite(attLoop.kAttIRoll) ||
          Number.isFinite(attLoop.attIntegratorClampRoll) ||
          Number.isFinite(attLoop.attIntegratorClampPitch) ||
          Number.isFinite(attLoop.attIntegratorClampYaw) ||
          Number.isFinite(attLoop.attIntegratorLeakHz) ||
          Number.isFinite(attLoop.omegaCmdMax));
      // J-UI-REACH-PH2.2 — Rate-loop overrides (cascade inner layer).
      // The C++ PIDCascadeParams rate-loop fields: LPF scalars +
      // per-axis moment saturation + per-axis integrator clamp.
      // Forwarded ONLY when at least one is finite so a wire with no
      // rate-loop overrides stays byte-identical to pre-PH2.2.
      const rateLoop = controlSpec?.rateLoop;
      const rateLoopHasAny =
        rateLoop !== undefined &&
        rateLoop !== null &&
        (Number.isFinite(rateLoop.omegaLpfAlpha) ||
          Number.isFinite(rateLoop.omegaLpfCutoffHz) ||
          Number.isFinite(rateLoop.momentMaxRoll) ||
          Number.isFinite(rateLoop.momentMaxPitch) ||
          Number.isFinite(rateLoop.momentMaxYaw) ||
          Number.isFinite(rateLoop.integratorClampRoll) ||
          Number.isFinite(rateLoop.integratorClampPitch) ||
          Number.isFinite(rateLoop.integratorClampYaw));
      // J-ALPHA-AUTH — alpha-hold authority (cascade pitch/yaw trim + q̄
      // authority). The C++ PIDCascadeParams alpha-hold operator knobs.
      // Forwarded ONLY when at least one is finite so a wire with no
      // alpha-hold overrides stays byte-identical to pre-J-ALPHA-AUTH.
      const alphaAuth = controlSpec?.alphaAuth;
      const alphaAuthHasAny =
        alphaAuth !== undefined &&
        alphaAuth !== null &&
        (Number.isFinite(alphaAuth.alphaTrimFfGain) ||
          Number.isFinite(alphaAuth.integralAuthorityQbarCoeff) ||
          Number.isFinite(alphaAuth.momentMaxQbarCoeff) ||
          Number.isFinite(alphaAuth.alphaFfLimitRad));
      // J-CTRL-ALT-HOLD — control-layer altitude-hold PID (moved out of
      // BoostAltHoldGuidance into the pid-cascade controller). Forwarded
      // ONLY when at least one field is finite (or the direct-fin flag is
      // set) so a wire with no altitude-hold overrides stays byte-identical
      // to pre-J-CTRL-ALT-HOLD (Rule #20).
      const altHold = controlSpec?.altHold;
      const altHoldHasAny =
        altHold !== undefined &&
        altHold !== null &&
        (Number.isFinite(altHold.kpPerQbar) ||
          Number.isFinite(altHold.ki) ||
          Number.isFinite(altHold.kd) ||
          Number.isFinite(altHold.errNormScale) ||
          Number.isFinite(altHold.integralClamp) ||
          Number.isFinite(altHold.pTermClampRad) ||
          Number.isFinite(altHold.dTermClampRad) ||
          Number.isFinite(altHold.kRateDamp) ||
          Number.isFinite(altHold.rateFilterBeta) ||
          Number.isFinite(altHold.cmdLimitRad) ||
          typeof altHold.directFinOutput === "boolean");
      const pidParams: simApi.ControlParamsRequest | null =
        isPidLikeControl &&
        (broadcastHasAny ||
          perAxisHasAny ||
          attLoopHasAny ||
          rateLoopHasAny ||
          alphaAuthHasAny ||
          altHoldHasAny)
          ? {
              // Stage 1: canonical broadcast triple.
              ...(!hasControlParamsPassthrough &&
              controlGains &&
              Number.isFinite(controlGains.kp)
                ? { pid_kp: controlGains.kp }
                : {}),
              ...(!hasControlParamsPassthrough &&
              controlGains &&
              Number.isFinite(controlGains.ki)
                ? { pid_ki: controlGains.ki }
                : {}),
              ...(!hasControlParamsPassthrough &&
              controlGains &&
              Number.isFinite(controlGains.kd)
                ? { pid_kd: controlGains.kd }
                : {}),
              // Stage 2: per-axis rate-loop overrides (wins per axis on the wire).
              ...(perAxis && Number.isFinite(perAxis.kpPitch)
                ? { kp_pitch: perAxis.kpPitch }
                : {}),
              ...(perAxis && Number.isFinite(perAxis.kiPitch)
                ? { ki_pitch: perAxis.kiPitch }
                : {}),
              ...(perAxis && Number.isFinite(perAxis.kdPitch)
                ? { kd_pitch: perAxis.kdPitch }
                : {}),
              ...(perAxis && Number.isFinite(perAxis.kpYaw)
                ? { kp_yaw: perAxis.kpYaw }
                : {}),
              ...(perAxis && Number.isFinite(perAxis.kiYaw)
                ? { ki_yaw: perAxis.kiYaw }
                : {}),
              ...(perAxis && Number.isFinite(perAxis.kdYaw)
                ? { kd_yaw: perAxis.kdYaw }
                : {}),
              ...(perAxis && Number.isFinite(perAxis.kpRoll)
                ? { kp_roll: perAxis.kpRoll }
                : {}),
              ...(perAxis && Number.isFinite(perAxis.kiRoll)
                ? { ki_roll: perAxis.kiRoll }
                : {}),
              ...(perAxis && Number.isFinite(perAxis.kdRoll)
                ? { kd_roll: perAxis.kdRoll }
                : {}),
              // Stage 3: outer attitude-loop overrides (PH2.1).
              ...(attLoop && Number.isFinite(attLoop.kAttPitch)
                ? { k_att_pitch: attLoop.kAttPitch }
                : {}),
              ...(attLoop && Number.isFinite(attLoop.kAttYaw)
                ? { k_att_yaw: attLoop.kAttYaw }
                : {}),
              ...(attLoop && Number.isFinite(attLoop.kAttRoll)
                ? { k_att_roll: attLoop.kAttRoll }
                : {}),
              ...(attLoop && Number.isFinite(attLoop.kAttIPitch)
                ? { k_att_i_pitch: attLoop.kAttIPitch }
                : {}),
              ...(attLoop && Number.isFinite(attLoop.kAttIYaw)
                ? { k_att_i_yaw: attLoop.kAttIYaw }
                : {}),
              ...(attLoop && Number.isFinite(attLoop.kAttIRoll)
                ? { k_att_i_roll: attLoop.kAttIRoll }
                : {}),
              ...(attLoop && Number.isFinite(attLoop.attIntegratorClampRoll)
                ? { att_integrator_clamp_roll: attLoop.attIntegratorClampRoll }
                : {}),
              ...(attLoop && Number.isFinite(attLoop.attIntegratorClampPitch)
                ? {
                    att_integrator_clamp_pitch: attLoop.attIntegratorClampPitch,
                  }
                : {}),
              ...(attLoop && Number.isFinite(attLoop.attIntegratorClampYaw)
                ? { att_integrator_clamp_yaw: attLoop.attIntegratorClampYaw }
                : {}),
              ...(attLoop && Number.isFinite(attLoop.attIntegratorLeakHz)
                ? { att_integrator_leak_hz: attLoop.attIntegratorLeakHz }
                : {}),
              ...(attLoop && Number.isFinite(attLoop.omegaCmdMax)
                ? { omega_cmd_max: attLoop.omegaCmdMax }
                : {}),
              // Stage 4: rate-loop overrides (PH2.2).
              ...(rateLoop && Number.isFinite(rateLoop.omegaLpfAlpha)
                ? { omega_lpf_alpha: rateLoop.omegaLpfAlpha }
                : {}),
              ...(rateLoop && Number.isFinite(rateLoop.omegaLpfCutoffHz)
                ? { omega_lpf_cutoff_hz: rateLoop.omegaLpfCutoffHz }
                : {}),
              ...(rateLoop && Number.isFinite(rateLoop.momentMaxRoll)
                ? { moment_max_roll: rateLoop.momentMaxRoll }
                : {}),
              ...(rateLoop && Number.isFinite(rateLoop.momentMaxPitch)
                ? { moment_max_pitch: rateLoop.momentMaxPitch }
                : {}),
              ...(rateLoop && Number.isFinite(rateLoop.momentMaxYaw)
                ? { moment_max_yaw: rateLoop.momentMaxYaw }
                : {}),
              ...(rateLoop && Number.isFinite(rateLoop.integratorClampRoll)
                ? { integrator_clamp_roll: rateLoop.integratorClampRoll }
                : {}),
              ...(rateLoop && Number.isFinite(rateLoop.integratorClampPitch)
                ? { integrator_clamp_pitch: rateLoop.integratorClampPitch }
                : {}),
              ...(rateLoop && Number.isFinite(rateLoop.integratorClampYaw)
                ? { integrator_clamp_yaw: rateLoop.integratorClampYaw }
                : {}),
              // Stage 5: alpha-hold authority overrides (J-ALPHA-AUTH). The
              // four aero terms stay server-derived (Rule #37) — only the
              // operator policy knobs cross the wire here.
              ...(alphaAuth && Number.isFinite(alphaAuth.alphaTrimFfGain)
                ? { alpha_trim_ff_gain: alphaAuth.alphaTrimFfGain }
                : {}),
              ...(alphaAuth &&
              Number.isFinite(alphaAuth.integralAuthorityQbarCoeff)
                ? {
                    integral_authority_qbar_coeff:
                      alphaAuth.integralAuthorityQbarCoeff,
                  }
                : {}),
              ...(alphaAuth && Number.isFinite(alphaAuth.momentMaxQbarCoeff)
                ? { moment_max_qbar_coeff: alphaAuth.momentMaxQbarCoeff }
                : {}),
              ...(alphaAuth && Number.isFinite(alphaAuth.alphaFfLimitRad)
                ? { alpha_ff_limit_rad: alphaAuth.alphaFfLimitRad }
                : {}),
              // Stage 6: control-layer altitude-hold PID (J-CTRL-ALT-HOLD).
              // Guidance hands the setpoint down; this loop closes it on fin
              // authority. Each field forwarded only when finite so a wire
              // without altitude-hold stays byte-identical (Rule #20).
              ...(altHold && Number.isFinite(altHold.kpPerQbar)
                ? { alt_hold_kp_per_qbar: altHold.kpPerQbar }
                : {}),
              ...(altHold && Number.isFinite(altHold.ki)
                ? { alt_hold_ki: altHold.ki }
                : {}),
              ...(altHold && Number.isFinite(altHold.kd)
                ? { alt_hold_kd: altHold.kd }
                : {}),
              ...(altHold && Number.isFinite(altHold.errNormScale)
                ? { alt_hold_err_norm_scale: altHold.errNormScale }
                : {}),
              ...(altHold && Number.isFinite(altHold.integralClamp)
                ? { alt_hold_integral_clamp: altHold.integralClamp }
                : {}),
              ...(altHold && Number.isFinite(altHold.pTermClampRad)
                ? { alt_hold_p_term_clamp_rad: altHold.pTermClampRad }
                : {}),
              ...(altHold && Number.isFinite(altHold.dTermClampRad)
                ? { alt_hold_d_term_clamp_rad: altHold.dTermClampRad }
                : {}),
              ...(altHold && Number.isFinite(altHold.kRateDamp)
                ? { alt_hold_k_rate_damp: altHold.kRateDamp }
                : {}),
              ...(altHold && Number.isFinite(altHold.rateFilterBeta)
                ? { alt_hold_rate_filter_beta: altHold.rateFilterBeta }
                : {}),
              ...(altHold && Number.isFinite(altHold.cmdLimitRad)
                ? { alt_hold_cmd_limit_rad: altHold.cmdLimitRad }
                : {}),
              ...(altHold && typeof altHold.directFinOutput === "boolean"
                ? { alt_hold_direct_fin_output: altHold.directFinOutput }
                : {}),
            }
          : null;
      // J-UI-REACH-PH1.3 — LQR Q/R weights operator-override.
      //
      // Closes the Rule #47 quadrant-4 F12 instance for `lqr_q_diag` /
      // `lqr_r_diag`: schemas.ControlParams already validates the shapes
      // (length 6 / 3 + strict positivity) and `gnc_factories.
      // _apply_lqr_weights` already re-solves DARE on them — but no
      // producer had been wiring the wizard's authored arrays onto the
      // /api/runs body. Page 3.4's LQR Weights panel (J-UI-REACH-PH1.3)
      // is the new producer; this builder is the matching consumer side.
      //
      // Both arrays are forwarded ONLY when the operator picked the lqr
      // backend AND at least one passes full-length validation here
      // (length 6 + length 3 + strict-positive finite). Shipping a
      // partial / sparse / non-positive array would 422 server-side
      // under Pydantic `_q_shape` / `_r_shape`; we collapse such a
      // malformed local field to "absent" so the run still proceeds
      // against the C++ canonical default (bit-exact, Rule #20).
      const lqrParams: simApi.ControlParamsRequest | null = (() => {
        if (controlBackend !== "lqr") return null;
        const q = controlSpec?.lqrQDiag;
        const r = controlSpec?.lqrRDiag;
        const qValid =
          Array.isArray(q) &&
          q.length === 6 &&
          q.every((v) => Number.isFinite(v) && v > 0);
        const rValid =
          Array.isArray(r) &&
          r.length === 3 &&
          r.every((v) => Number.isFinite(v) && v > 0);
        if (!qValid && !rValid) return null;
        const out: simApi.ControlParamsRequest = {};
        if (qValid) out.lqr_q_diag = [...(q as number[])];
        if (rValid) out.lqr_r_diag = [...(r as number[])];
        return out;
      })();
      // J-UI-REACH-PH3.1 — INDI operator-tunable knobs (visible only
      // when controlBackend === 'dynamic-inversion'). Forwarded ONLY
      // when at least one knob is set so a wire with no INDI overrides
      // stays byte-identical to pre-PH3.1.
      const indi = controlSpec?.indi;
      const indiHasAny =
        indi !== undefined &&
        indi !== null &&
        (Number.isFinite(indi.omegaDotCutoffHz) ||
          typeof indi.throwOnSingularG === "boolean" ||
          Number.isFinite(indi.momentMaxRoll) ||
          Number.isFinite(indi.momentMaxPitch) ||
          Number.isFinite(indi.momentMaxYaw));
      const indiParams: simApi.ControlParamsRequest | null =
        controlBackend === "dynamic-inversion" && indiHasAny && indi
          ? {
              ...(Number.isFinite(indi.omegaDotCutoffHz)
                ? { indi_omega_dot_cutoff_hz: indi.omegaDotCutoffHz }
                : {}),
              ...(typeof indi.throwOnSingularG === "boolean"
                ? { indi_throw_on_singular_g: indi.throwOnSingularG }
                : {}),
              ...(Number.isFinite(indi.momentMaxRoll)
                ? { indi_moment_max_roll: indi.momentMaxRoll }
                : {}),
              ...(Number.isFinite(indi.momentMaxPitch)
                ? { indi_moment_max_pitch: indi.momentMaxPitch }
                : {}),
              ...(Number.isFinite(indi.momentMaxYaw)
                ? { indi_moment_max_yaw: indi.momentMaxYaw }
                : {}),
            }
          : null;
      // J-UI-REACH-PH3.2 — SMC controller operator-tunable knobs
      // (visible only when controlBackend === 'sliding-mode-control').
      // The SMC GUIDANCE `smcK`/`smcPhi` scalars on GncSpec.guidance are
      // a completely separate surface — handled in the guidance section
      // above. Forwarded ONLY when ≥1 is finite so a wire with no
      // SMC overrides stays byte-identical to pre-PH3.2.
      const smc = controlSpec?.smc;
      const smcHasAny =
        smc !== undefined &&
        smc !== null &&
        (Number.isFinite(smc.kRoll) ||
          Number.isFinite(smc.kPitch) ||
          Number.isFinite(smc.kYaw) ||
          Number.isFinite(smc.phiRoll) ||
          Number.isFinite(smc.phiPitch) ||
          Number.isFinite(smc.phiYaw) ||
          Number.isFinite(smc.eta) ||
          Number.isFinite(smc.momentMaxRoll) ||
          Number.isFinite(smc.momentMaxPitch) ||
          Number.isFinite(smc.momentMaxYaw));
      const smcParams: simApi.ControlParamsRequest | null =
        controlBackend === "sliding-mode-control" && smcHasAny && smc
          ? {
              ...(Number.isFinite(smc.kRoll) ? { smc_k_roll: smc.kRoll } : {}),
              ...(Number.isFinite(smc.kPitch)
                ? { smc_k_pitch: smc.kPitch }
                : {}),
              ...(Number.isFinite(smc.kYaw) ? { smc_k_yaw: smc.kYaw } : {}),
              ...(Number.isFinite(smc.phiRoll)
                ? { smc_phi_roll: smc.phiRoll }
                : {}),
              ...(Number.isFinite(smc.phiPitch)
                ? { smc_phi_pitch: smc.phiPitch }
                : {}),
              ...(Number.isFinite(smc.phiYaw)
                ? { smc_phi_yaw: smc.phiYaw }
                : {}),
              ...(Number.isFinite(smc.eta) ? { smc_eta: smc.eta } : {}),
              ...(Number.isFinite(smc.momentMaxRoll)
                ? { smc_moment_max_roll: smc.momentMaxRoll }
                : {}),
              ...(Number.isFinite(smc.momentMaxPitch)
                ? { smc_moment_max_pitch: smc.momentMaxPitch }
                : {}),
              ...(Number.isFinite(smc.momentMaxYaw)
                ? { smc_moment_max_yaw: smc.momentMaxYaw }
                : {}),
            }
          : null;
      // J-UI-REACH-PH3.3 — Linear MPC integral attitude trim
      // (visible only when controlBackend === 'linear-mpc'). Closes
      // the ~94% SS-attitude error on damped plants. Forwarded ONLY
      // when ≥1 field is finite so a wire with no LMPC overrides
      // stays byte-identical to pre-PH3.3.
      const lmpc = controlSpec?.lmpc;
      const lmpcHasAny =
        lmpc !== undefined &&
        lmpc !== null &&
        (Number.isFinite(lmpc.attitudeIntegralGain) ||
          Number.isFinite(lmpc.attitudeIntegralClampRoll) ||
          Number.isFinite(lmpc.attitudeIntegralClampPitch) ||
          Number.isFinite(lmpc.attitudeIntegralClampYaw) ||
          Number.isFinite(lmpc.attitudeIntegralLeakHz));
      const lmpcParams: simApi.ControlParamsRequest | null =
        controlBackend === "linear-mpc" && lmpcHasAny && lmpc
          ? {
              ...(Number.isFinite(lmpc.attitudeIntegralGain)
                ? { lmpc_attitude_integral_gain: lmpc.attitudeIntegralGain }
                : {}),
              ...(Number.isFinite(lmpc.attitudeIntegralClampRoll)
                ? {
                    lmpc_attitude_integral_clamp_roll:
                      lmpc.attitudeIntegralClampRoll,
                  }
                : {}),
              ...(Number.isFinite(lmpc.attitudeIntegralClampPitch)
                ? {
                    lmpc_attitude_integral_clamp_pitch:
                      lmpc.attitudeIntegralClampPitch,
                  }
                : {}),
              ...(Number.isFinite(lmpc.attitudeIntegralClampYaw)
                ? {
                    lmpc_attitude_integral_clamp_yaw:
                      lmpc.attitudeIntegralClampYaw,
                  }
                : {}),
              ...(Number.isFinite(lmpc.attitudeIntegralLeakHz)
                ? {
                    lmpc_attitude_integral_leak_hz: lmpc.attitudeIntegralLeakHz,
                  }
                : {}),
            }
          : null;
      // J-CTRL-SDRE — SDRE (State-Dependent Riccati Equation) autopilot
      // operator-tunable knobs (visible only when controlBackend ===
      // 'sdre'). Q_attitude / Q_rate / R_control are the LQR-family cost
      // weights the online SD-DARE re-solves against; `sdre_online_solve`
      // toggles Path B (online solve, linux/accelerated only — the
      // endpoint rejects it with 422 on `mcu` boards, Rule #8). Each field
      // forwarded ONLY when valid so a wire with no SDRE overrides stays
      // byte-identical to the C++ canonical default (Rule #20). The three
      // weight arrays must be length 3 + strictly-positive-finite or they
      // 422 server-side under Pydantic; a malformed local array collapses
      // to "absent" here (same policy as `lqrParams`).
      const sdreQAtt = controlSpec?.sdreQAttitude;
      const sdreQRate = controlSpec?.sdreQRate;
      const sdreRCtrl = controlSpec?.sdreRControl;
      const sdreOnline = controlSpec?.sdreOnlineSolve;
      // J-SDRE-TERMINAL — per-phase weight schedule.
      const sdrePerPhase = controlSpec?.sdrePerPhaseWeights;
      const sdreQAttT = controlSpec?.sdreQAttitudeTerminal;
      const sdreQRateT = controlSpec?.sdreQRateTerminal;
      const sdreRCtrlT = controlSpec?.sdreRControlTerminal;
      const sdreVec3Valid = (v: unknown): v is number[] =>
        Array.isArray(v) &&
        v.length === 3 &&
        v.every((x) => Number.isFinite(x) && (x as number) > 0);
      // J-HINF-MOMENT-MAX (2026-07-10) — per-axis moment saturation clamp.
      // The H∞ K matrix is a design-time frozen gain table (Stevens §11
      // mixed-sensitivity, NOT operator-editable), but `moment_max` IS a
      // legitimate per-airframe runtime tunable and was frozen at the C++
      // default {0.5, 5, 5} N·m pre-wire (the audit's real Rule #99 gap).
      const hinfMomentMax = (
        controlSpec as { hInfinityMomentMax?: number[] } | undefined
      )?.hInfinityMomentMax;
      const hinfParams: simApi.ControlParamsRequest | null = (() => {
        if (controlBackend !== "h-infinity") return null;
        if (
          !Array.isArray(hinfMomentMax) ||
          hinfMomentMax.length !== 3 ||
          !hinfMomentMax.every((x) => Number.isFinite(x) && x >= 0)
        )
          return null;
        const out: simApi.ControlParamsRequest = {};
        out.h_infinity_moment_max = [...hinfMomentMax];
        return out;
      })();
      const sdreParams: simApi.ControlParamsRequest | null = (() => {
        if (controlBackend !== "sdre") return null;
        const qAttValid = sdreVec3Valid(sdreQAtt);
        const qRateValid = sdreVec3Valid(sdreQRate);
        const rValid = sdreVec3Valid(sdreRCtrl);
        const onlineValid = typeof sdreOnline === "boolean";
        const ppValid = typeof sdrePerPhase === "boolean";
        const qAttTValid = sdreVec3Valid(sdreQAttT);
        const qRateTValid = sdreVec3Valid(sdreQRateT);
        const rTValid = sdreVec3Valid(sdreRCtrlT);
        if (
          !qAttValid &&
          !qRateValid &&
          !rValid &&
          !onlineValid &&
          !ppValid &&
          !qAttTValid &&
          !qRateTValid &&
          !rTValid
        )
          return null;
        const out: simApi.ControlParamsRequest = {};
        if (qAttValid) out.sdre_q_attitude = [...(sdreQAtt as number[])];
        if (qRateValid) out.sdre_q_rate = [...(sdreQRate as number[])];
        if (rValid) out.sdre_r_control = [...(sdreRCtrl as number[])];
        if (onlineValid) out.sdre_online_solve = sdreOnline as boolean;
        if (ppValid) out.sdre_per_phase_weights = sdrePerPhase as boolean;
        if (qAttTValid)
          out.sdre_q_attitude_terminal = [...(sdreQAttT as number[])];
        if (qRateTValid)
          out.sdre_q_rate_terminal = [...(sdreQRateT as number[])];
        if (rTValid)
          out.sdre_r_control_terminal = [...(sdreRCtrlT as number[])];
        return out;
      })();
      // J-R7.RULE55.6 (2026-06-05, XZ-206 closure) — `controlParams`
      // is a Rule #55 `helper_kind: composition` registered in
      // `docs/system/WIRE_HELPER_REGISTRY.yaml`. The 7-way `??` chain
      // selects the first non-null sub-builder at runtime (mutually
      // exclusive: each sub-builder above gates on
      // `controlBackend === "<its-id>"`, so exactly one operand is
      // non-null per request). The Rule #55 gate
      // (`tools/check_wire_helper_completeness.py`) walks the chain,
      // unions the keys forwarded by all 7 sub-builders, and verifies
      // the union covers `ControlParamsRequest` minus the 4 PERMANENT
      // expert exclusions (`lmpc_qp_max_iters` / `_eps_pri` /
      // `_eps_dual` / `_rho` — Rule #47 `audience: expert`, API-only).
      //
      // If you add a new control-backend sub-builder, you MUST chain it
      // here AND make sure it forwards every interface field its
      // backend owns. The gate will fail loud at PR time if you forget.
      //
      // If you add a new field to `ControlParamsRequest`, you MUST
      // wire it into the matching sub-builder above (or declare it as
      // a permanent expert exclusion in WIRE_HELPER_REGISTRY.yaml).
      // The gate will fail loud at PR time if neither path is taken.
      const structuredControlParams =
        threeLoopParams ??
        pidParams ??
        lqrParams ??
        indiParams ??
        smcParams ??
        lmpcParams ??
        sdreParams ??
        hinfParams;
      const controlParams: simApi.ControlParamsRequest | null =
        controlParamsPassthrough || structuredControlParams
          ? {
              ...(controlParamsPassthrough ?? {}),
              ...(structuredControlParams ?? {}),
            }
          : null;
      // One canonical projection is shared by Live Lab, Stage 4, and mission
      // lock. This prevents a field from being live in one run path and dead
      // in another (Rules #23/#55/#100).
      const sensorsSpec = gnc.draft.sensors;
      const navigationParams = buildNavigationParams(gnc.draft);
      assertAllocationPlantRealizable(
        allocationBackend,
        gncActuators,
        (controlBackend != null && controlBackend !== "passthrough") ||
          Boolean(
            guidanceProgramDraft?.some(
              (segment) =>
                !["passthrough", "lambert"].includes(segment.lawId),
            ),
          ),
      );
      const rcsOverrideRequest = buildRcsOverrideForRun(
        gncActuators,
        allocationBackend,
      );
      // J-R7.RULE55.5 — Rule #55 inline IIFE extraction. Pre-fix this
      // builder was an anonymous IIFE inlined into `runReq.allocation_params:
      // ((): ... => {...})()`, which the Rule #55 gate's extractor
      // could not parse (it requires the canonical
      // `const NAME = (() => {...})()` opener). Naming the const makes
      // the builder structurally identical to `guidanceParams` +
      // `navigationParams`, so a future drop of any AllocationParamsRequest
      // field (`blender_q_low_pa`, `blender_q_high_pa`, future additions)
      // is machine-checked the same way `lift_drag_ratio` (J-R7.RULE55.2
      // founding) is now caught. Behaviour is byte-identical.
      const allocationParams: simApi.AllocationParamsRequest | null = (() => {
        const alloc = gnc.draft.allocation;
        const backend = alloc?.backend;
        // FinAllocator tunables (q-floor / trim / scale) route through the
        // `fins` backend directly + the fin leg of `blended`; TVC tunables
        // route through `tvc` + the TVC leg of `blended`; the blender
        // q-thresholds apply to `blended` only. Any other backend ⇒ null
        // (Rule #20 bit-exact legacy path).
        if (
          backend !== "fins" &&
          backend !== "blended" &&
          backend !== "tvc" &&
          backend !== "rcs"
        )
          return null;
        const ap: simApi.AllocationParamsRequest = {};
        if (backend === "blended") {
          const lo = alloc?.blenderQLowPa;
          const hi = alloc?.blenderQHighPa;
          if (typeof lo === "number" && Number.isFinite(lo))
            ap.blender_q_low_pa = lo;
          if (typeof hi === "number" && Number.isFinite(hi))
            ap.blender_q_high_pa = hi;
        }
        const fins_leg = backend === "fins" || backend === "blended";
        const tvc_leg = backend === "tvc" || backend === "blended";
        if (fins_leg) {
          const floor = alloc?.finQDynFloorPa;
          if (typeof floor === "number" && Number.isFinite(floor) && floor >= 0)
            ap.fin_q_dyn_floor_pa = floor;
          const trim = alloc?.finDeltaTrimDeg;
          if (
            Array.isArray(trim) &&
            trim.length === 4 &&
            trim.every((x) => typeof x === "number" && Number.isFinite(x))
          )
            ap.fin_delta_trim_deg = [...trim];
          const scale = alloc?.finDeltaScale;
          if (
            Array.isArray(scale) &&
            scale.length === 4 &&
            scale.every((x) => typeof x === "number" && Number.isFinite(x))
          )
            ap.fin_delta_scale = [...scale];
        }
        if (tvc_leg) {
          const l_arm = alloc?.tvcLArmM;
          if (typeof l_arm === "number" && Number.isFinite(l_arm) && l_arm > 0)
            ap.tvc_l_arm_m = l_arm;
          const gimbal = alloc?.tvcGimbalMaxDeg;
          if (
            typeof gimbal === "number" &&
            Number.isFinite(gimbal) &&
            gimbal > 0
          )
            ap.tvc_gimbal_max_deg = gimbal;
          const t_floor = alloc?.tvcThrustFloorN;
          if (
            typeof t_floor === "number" &&
            Number.isFinite(t_floor) &&
            t_floor >= 0
          )
            ap.tvc_thrust_floor_n = t_floor;
        }
        const rcs_leg = backend === "rcs" || backend === "blended";
        if (rcs_leg) {
          const moment = alloc?.rcsMomentPerThrusterNm;
          if (
            typeof moment === "number" &&
            Number.isFinite(moment) &&
            moment > 0
          )
            ap.rcs_moment_per_thruster_nm = moment;
          const deadband = alloc?.rcsDeadbandNm;
          if (
            typeof deadband === "number" &&
            Number.isFinite(deadband) &&
            deadband >= 0
          )
            ap.rcs_deadband_nm = deadband;
        }
        return Object.keys(ap).length > 0 ? ap : null;
      })();

      // J-R7.MC-RUN.3 — the assembled RunRequest is captured as a named const
      // so BOTH the single run (/api/runs) and the Monte-Carlo dispersion run
      // (/api/runs/montecarlo) reuse the IDENTICAL build (Rule #23 — one wire
      // shape, no divergence). The branch below picks the endpoint.
      const runReq: simApi.RunRequest = {
        preset: presetId,
        // J-CLONESOURCE-SEMANTIC-SPLIT Workstream C Lane C3 (2026-06-22)
        // — provenance enum for `preset`. The server echoes it back on
        // `RunSnapshot.preset_source` so result consumers can explain WHY
        // the preset was chosen (operator-clone vs
        // family-default vs rocket-store vs fallback). Closes the §54
        // audit-chain blindness on the run-wire boundary.
        preset_source: presetSource,
        dt: cfg?.dt_s ?? DEFAULT_SIM_DT_S,
        duration: cfg?.end_time_s ?? 30,
        // J-UI-REACH-PH1.1 — Rule #16 F12 closure. The Page 4.1 dropdown
        // (RunConfigSpec.integrator) reaches /api/runs. RK4, RK45, fixed
        // Euler are live; DOP853 alone
        // returns the structured unsupported response.
        // The system default is shared with the API/store types and is never
        // hydrated from a rocket catalog.
        integrator: cfg?.integrator ?? DEFAULT_SIM_INTEGRATOR,
        // J-GNC-LIVE-LAB.SIM-SETTINGS-GATE → Stage 4 Cinema bridge.
        // The 3D replay auto-runs through this store, not the Live Lab store,
        // so the confirmed Earth-rotation setting must ride the Stage 4 draft
        // config all the way onto /api/runs. `off` remains legacy bit-exact.
        enable_coriolis_force:
          earthRotationMode === "coriolis" || earthRotationMode === "full",
        enable_centrifugal_force: earthRotationMode === "full",
        history_min_dt: 0.05,
        // R7.1.1 — Fissure B closure: GNC backend ids from Stage 3.
        // When all four are null the server falls back to its legacy
        // open-loop path (sim.run()), so unaware test fixtures stay
        // bit-exact. When at least one is set, the server builds a
        // C++ ClosedLoopRunner per Track B / J-TB.5.
        // @req SR-CTL-WIRE-001
        navigation_backend: navigationBackend,
        guidance_backend: guidanceBackend,
        // J-GNC-FP — the legacy per-phase schedule is converted to
        // `guidance_program` above and NEVER sent here; the server rejects a
        // non-null `guidance_per_phase` with 422 (plan §3.1/§5.1).
        guidance_per_phase: null,
        guidance_program: guidanceProgramWire,
        control_backend: controlBackend,
        allocation_backend: allocationBackend,
        // J-FRG — GNC execution mode. 'separated' (default) ⇒ legacy chain
        // byte-identical; 'fused_reserve' ⇒ the merged v4-clone core.
        gnc_mode: gncModeWire,
        // J-FRG — control overrides plus the active mission's sealed
        // tetac/psic/zm arrays. Fused execution fails loudly when the adopted
        // package binding or its exact arrays are absent; there is no catalog
        // fallback for mission tables.
        frg_params:
          gncModeWire === "fused_reserve"
            ? buildFrgRuntimeParams(gnc.draft.frgParams)
            : null,
        guidance_reference_package:
          gncModeWire === "fused_reserve"
            ? (gnc.draft.guidanceReferencePackage ?? null)
            : null,
        // J-R7.48 — Stage 2.1 mission regime. When the operator picked a
        // guided regime (intercept/glide/cruise) + a target but left Stage 3
        // GNC untouched, the server derives a homing chain so the flight
        // actually differs by regime (Rule #16 closure). null ⇒ open-loop.
        // @req SR-GUI-WIRE-001 Rule #16 Rule #18
        mission_type: mission.draft.missionType,
        // J-R7.1.2 — Phase B: per-backend tuning params from Stage 3.
        // null ⇒ server uses C++ canonical defaults (bit-exact path).
        // @req SR-GUI-WIRE-001 SR-CTL-WIRE-PARAMS-001 SR-NAV-WIRE-PARAMS-001
        guidance_params: guidanceParams,
        control_params: controlParams,
        // J-R-CTRL-1-WIRE-pid-cascade — the operator's Static⟷Schedule mode.
        // The current UI is binary: true ⇒ SCHEDULED; false or a legacy
        // undefined draft ⇒ explicit STATIC. Omitted-wire catalog policy is
        // accepted by the backend only for old external clients/artifacts; it
        // is not an operator mode (Rule #31 parity with the Live Lab).
        //
        // F-SCHEDENABLE: gate the flag on the controller ACTUALLY consuming a
        // schedule at the tick (the 'full' bucket). A scalar/none-bucket
        // controller (indi / linear-mpc / l1-adaptive / nonlinear-mpc /
        // autothrottle) whose draft carries a stale `gainScheduleEnabled: true`
        // — e.g. enabled on a full backend, then switched — must NOT tell the
        // backend "scheduled" while its C++ tick ignores the schedule.
        gain_schedule_enabled:
          controlSpec?.gainScheduleEnabled === true &&
          controllerConsumesScheduleAtTick(controlSpec?.backend),
        navigation_params: navigationParams,
        // J-GNC.ALLOC-BLENDED-EDITOR (2026-06-04) — propagate the
        // operator-tunable q-crossover thresholds from the persist-
        // side AllocationConfig (authored on Page 3.5) into the
        // run-wire AllocationParams. The persist + run-wire shapes
        // are Rule #14 mirrors of each other; this is the single
        // wire that bridges them so the C++ BlendedAllocator sees
        // the operator's choice instead of the C++ defaults.
        //   null ⇒ both q values are null (or backend ≠ 'blended')
        //          ⇒ legacy bit-exact path: AllocationParams=null,
        //          gnc_factories._make_blender_params returns the
        //          default BlenderParams(100, 1000) Pa.
        //   present ⇒ at least one q value was authored; pass it
        //          through (Pydantic AllocationParams accepts None
        //          per-field, so partial overrides are legal).
        allocation_params: allocationParams,
        sensors: sensorsSpec ?? null,
        // J-FAULT.2.1 (Phase 2, taxonomy B) — actuator fault injection.
        // The operator authors `gnc.draft.allocation.faults` (servoStuck
        // B.1 today) on the GNC Live Lab Fault panel (Actuators group);
        // this is the single run-wire that bridges the persist-side
        // `AllocationConfig.faults` to `RunRequest.actuator_faults`
        // (Rule #14 mirrors). null ⇒ no fault (Rule #20 byte-exact).
        actuator_faults: gnc.draft.allocation?.faults ?? null,
        // J-FAULT.3.0 + J-FAULT.3.1 + J-FAULT.3.5 (Phase 3, taxonomy C) —
        // engine fault injection. The operator authors
        // `gnc.draft.engineFaults` (flameout C.1 + combustion_instability
        // C.7) on the GNC Live Lab Fault panel (Engine group); this is
        // the single run-wire that bridges the persist-side
        // `EngineFaultInjection` to `RunRequest.engine_faults` (Rule #14
        // mirrors). null ⇒ no fault (Rule #20 byte-exact baseline).
        engine_faults: gnc.draft.engineFaults ?? null,
        // J-FAULT.3.4 (Phase 3 sub-session C.6) — Pogo longitudinal
        // oscillation permanent physics. The operator authors
        // `gnc.draft.pogoFault` on the GNC Live Lab Fault panel (Engine
        // group, Pogo sub-section); this is the single run-wire bridging
        // the persist-side `PogoFault` to `RunRequest.pogo_fault`
        // (Rule #14 mirror of Pydantic `_FaultPogo`). Sibling pattern to
        // recontact_fault + plume_impingement_fault + tumble_fault
        // (permanent physics, no holder). null ⇒ no fault (Rule #20
        // byte-exact — Simulator never instantiates PogoModel).
        pogo_fault: gnc.draft.pogoFault ?? null,
        // J-FAULT.9 (Phase 9, 2026-06-07, taxonomy H.1-H.4) — FCS
        // computer fault injection. The operator authors `gnc.draft.
        // fcsFault` on the GNC Live Lab Fault panel (FCS group). H.1
        // watchdog_timeout + H.2 math_nan + H.3 stack_overflow + H.4
        // wcet_violation; memory ECC error was removed permanently
        // 2026-06-19 (host sim cannot model STM32H7 ECC). null ⇒ no fault
        // (Rule #20 byte-exact baseline). Rule #14 mirrors the
        // persist-side `_FaultFcs` to the run-wire `RunRequest.fcs_
        // fault`. Rule #23 sibling pattern to engine_faults +
        // separation_fault + actuator_faults wires above.
        fcs_fault: gnc.draft.fcsFault ?? null,
        // J-FAULT.7 (Phase 7, 2026-06-07, taxonomy F.1-F.5) —
        // Communications fault injection. The operator authors
        // `gnc.draft.commsFault` on the GNC Live Lab Fault panel
        // (Communications group); this is the single run-wire bridging
        // the persist-side `_FaultComms` (Pydantic) to the run-wire
        // `RunRequest.comms_fault` (Rule #14 mirror). Sibling pattern
        // to engine_faults + fcs_fault + separation_fault. null ⇒ no
        // fault (Rule #20 byte-exact). Callsite wiring deferred
        // (MOCK_DEBT::comms-* — 5 entries).
        comms_fault: gnc.draft.commsFault ?? null,
        // J-FAULT.8 (Phase 8, 2026-06-07, taxonomy G.1-G.3) — Power
        // fault injection. The operator authors `gnc.draft.powerFault`
        // on the GNC Live Lab Fault panel (Power group); this is the
        // single run-wire bridging the persist-side `_FaultPower`
        // (Pydantic) to the run-wire `RunRequest.power_fault` (Rule
        // #14 mirror). Sibling pattern to comms_fault + fcs_fault.
        // null ⇒ no fault (Rule #20 byte-exact). SimInaSource HAL
        // hook deferred (MOCK_DEBT::power-fault-fcs-brownout-wire-pending).
        power_fault: gnc.draft.powerFault ?? null,
        // J-FAULT.10 (Phase 10, 2026-06-07, taxonomy I.1-I.4) —
        // Environment fault injection. The operator authors
        // `gnc.draft.environmentFault` on the GNC Live Lab Fault panel
        // (Environment group); this is the single run-wire bridging
        // the persist-side `_FaultEnvironment` (Pydantic) to the
        // run-wire `RunRequest.environment_fault` (Rule #14 mirror).
        // Sibling pattern to comms + power + fcs. null ⇒ no fault
        // (Rule #20 byte-exact). Aero + atmo + sensor noise wire
        // deferred (MOCK_DEBT::env-fault-* — 6 entries).
        environment_fault: gnc.draft.environmentFault ?? null,
        // J-FAULT.4.1 (Phase 4, taxonomy D.1, 2026-06-07) — recontact
        // tracking permanent post-separation physics. The operator
        // authors `gnc.draft.recontactFault` on the GNC Live Lab Fault
        // panel (Separation Physics group); this is the single run-wire
        // that bridges the persist-side `RecontactTrackingFault` to
        // `RunRequest.recontact_fault` (Rule #14 mirror of Pydantic
        // `_FaultRecontactTracking`). null ⇒ no fault (Rule #20 byte-
        // exact — Simulator never instantiates SeparatedBodyDynamics).
        // Rule #41 quantity handoff: the Simulator's
        // `set_recontact_tracking_event` auto-captures the upper-stage
        // world state at schedule time.
        recontact_fault: gnc.draft.recontactFault ?? null,
        // J-FAULT.4.2 (Phase 4, taxonomy D.2, 2026-06-07) — plume
        // impingement permanent post-separation physics. The operator
        // authors `gnc.draft.plumeImpingementFault` on the GNC Live
        // Lab Fault panel (Separation Physics group, plume sub-section
        // with permanent amber banner + info badge calling out the
        // D.1 dependency); this is the single run-wire that bridges
        // the persist-side `PlumeImpingementFault` to
        // `RunRequest.plume_impingement_fault` (Rule #14 mirror of
        // Pydantic `_FaultPlumeImpingement`). null ⇒ no fault (Rule
        // #20 byte-exact — Simulator never instantiates
        // PlumeImpingementModel). D.1 dependency: the plume model
        // needs a separated-body position; the Simulator wires it
        // from `recontact_tracker_->separated_body_position_m()`
        // when D.1 is also armed, otherwise the plume model
        // short-circuits (Rule #12 NaN-safe) — the model captures
        // intent but produces no flux. Rule #41 quantity handoff:
        // the upper-stage ignition event (tIgnitionS) is the
        // establisher.
        plume_impingement_fault: gnc.draft.plumeImpingementFault ?? null,
        // J-FAULT.4.3 (Phase 4, taxonomy D.3, 2026-06-07) — tumble
        // dynamics permanent post-separation physics. The operator
        // authors `gnc.draft.tumbleFault` on the GNC Live Lab Fault
        // panel (Separation Physics group, tumble sub-section); this
        // is the single run-wire that bridges the persist-side
        // `TumbleFault` to `RunRequest.tumble_fault` (Rule #14 mirror
        // of Pydantic `_FaultTumble`). null ⇒ no fault (Rule #20
        // byte-exact — Simulator never instantiates TumbleModel).
        // SIBLING of recontact_fault + plume_impingement_fault +
        // pogo_fault wires above. Rule #41 quantity handoff:
        // separation event → tumble onset + initial angular rate.
        tumble_fault: gnc.draft.tumbleFault ?? null,
        // J-FAULT.5 (Phase 5 — taxonomy D.4-D.7, 2026-06-07) —
        // separation fault injection. Bundles the 4 transient
        // injectors (asymmetric / boltFailure / fairingFailure /
        // dropTankFailure). The operator authors
        // `gnc.draft.separationFault` on the GNC Live Lab Fault
        // panel (future Separation Faults group); this is the single
        // run-wire that bridges the persist-side `SeparationFault`
        // to `RunRequest.separation_fault` (Rule #14 mirror of
        // Pydantic `_FaultSeparation`). null ⇒ no fault (Rule #20
        // byte-exact — Simulator never attaches the manager).
        // SIBLING of tumble_fault / plume_impingement_fault wires.
        separation_fault: gnc.draft.separationFault ?? null,
        // R3.8.7 — HighMach toggle
        enable_high_mach_corrections: resolveHighMachCorrections(
          aero?.enableHighMachCorrections,
        ),
        high_mach_cone_half_angle_deg: aero?.highMachConeHalfAngleDeg ?? 12.0,
        // R3.8.8 — Ablation toggle
        enable_ablation: thermal?.enableAblation ?? false,
        ablation_material: thermal?.ablationMaterial ?? "carbon-carbon",
        tps_thickness_mm: thermal?.tpsThicknessMm ?? 5.0,
        nose_radius_m: thermal?.noseRadiusM ?? 0.05,
        // R3.8.9 — Stabilization mode + spin params. Defaults match
        // the server's Pydantic defaults so a fin run is bit-exact.
        stabilization_mode: aero?.stabilizationMode ?? "fin",
        initial_spin_rate_rad_s: aero?.initialSpinRateRadS ?? 0.0,
        spin_body_diameter_m: aero?.spinBodyDiameterM ?? 0.127,
        spin_magnus_coefficient: aero?.spinMagnusCoefficient ?? 0.3,
        spin_rolling_damping_coefficient:
          aero?.spinRollingDampingCoefficient ?? -0.001,
        // Rule #18 closure — forward the wizard family so the server
        // can reject (family, stabilization_mode) combos that the UI
        // filter missed (curl callers, race conditions, taxonomy
        // drift). null ⇒ server skips physics validation (bit-exact
        // for catalog-only runs that have no wizard family context).
        vehicle_family: executionVehicleDraft.family ?? null,
        // J-R7.31.23 — Rule #16 secondary closure: forward the wizard
        // mission class so the server can detect the silent single-
        // stage downgrade hazard discovered in the Page 1.1 deep-
        // inspection audit. When the operator picks "two-stage" but
        // `stages_override` is null/undermatched, the server emits a
        // `rule-16-secondary` warning instead of silently running the
        // catalog preset's stage count. null ⇒ skip mismatch check
        // (bit-exact for catalog-only runs without wizard context).
        vehicle_mission_class: executionVehicleDraft.missionClass ?? null,
        // R3.x — Variable wind + g-load envelope. Both default to
        // legacy bit-exact paths.
        wind_profile: windProfile,
        g_load_max: gLoadMax,
        // Stage 2.7 structural-envelope (max-Q) + geofence evaluation.
        // Each 0 disables the corresponding report (legacy bit-exact).
        // @req SR-CONS-ENVELOPE-001
        max_q_pa: maxQPa,
        geofence_max_range_m: geofenceMaxRangeM,
        geofence_max_altitude_m: geofenceMaxAltitudeM,
        geofence_lateral_bound_m: geofenceLateralBoundM,
        // R7.PAGE27 — Stage 2.6 surface conditions → run atmosphere (hot/cold
        // day ΔT + surface-pressure ratio + humidity density factor), gated by
        // the isa/custom toggle above. null ⇒ ISA identity (bit-exact).
        surface_temperature_c: surfaceTemperatureC,
        surface_pressure_hpa: surfacePressureHpa,
        humidity_pct: humidityPct,
        // J-ENV-MSIS (D8 + Phase 5A) — the empirical-atmosphere climatology the
        // 6-DOF run reads (auto-derived from latitude or operator-selected). The
        // server resolves `isa_standard` to the extended US-Standard reference
        // and any `*_solar*` id to the sealed MSIS column (Rule #67 provenance
        // echoed back in RunResponse.atmosphere_provenance).
        atmosphere_profile_id: atmosphereProfileId,
        // R3.8.4 + R3.8.5 — Air / Ship launch initial conditions.
        launch_mode: forwardedLaunchMode,
        // Rule #16 — Launch pitch. The WASM badges use
        // getDefaultLaunchAngleDeg(family) (5° ATGM, 60° SAM, 90° TBM)
        // but the sim defaulted to 90° for everything. We forward the
        // family-derived angle so preview and sim agree — UNLESS the
        // operator selected a Stage 2.9 trajectory shape, whose solved
        // launch elevation then drives the run (J-R7.50). Air/Ship launch
        // modes override this via the launch_mode block above.
        launch_pitch_deg: effLaunchPitchDeg,
        // J-R7.50 — heading + initial speed from the selected trajectory
        // shape. `undefined` ⇒ buildRunRequestPayload defaults (90°, 0)
        // so a run without a selected shape stays bit-exact.
        launch_heading_deg: effLaunchHeadingDeg,
        initial_speed_m_s: effInitialSpeedMps,
        // J-R7.59 — Stage 2.2 launch-site altitude → atmosphere MSL offset.
        launch_altitude_m: launchAltitudeM,
        // J-R7.59.6 — Stage 2.2 launch-site latitude → server body-force gravity
        // (WGS84 Somigliana). undefined ⇒ buildRunRequestPayload sends null ⇒
        // server keeps Constant gravity (bit-exact). Applies in every launch
        // mode (Ground/Air/Ship) — gravity is latitude-dependent regardless.
        launch_latitude_deg: launchLatitudeDeg,
        // GEODETIC_TARGET_ECEF §6 (item 10) — Stage 2.2 launch-site longitude →
        // per-sample geodetic history anchor (display-only; never bends the
        // trajectory). undefined ⇒ serializer sends null ⇒ server omits geodetic_lla.
        launch_longitude_deg: launchLongitudeDeg,
        // GEODETIC_TARGET_ECEF §6 — system/operator Earth-model selector.
        // ECEF is the shared default; flat_ned is explicit compatibility.
        integration_frame: integrationFrame,
        round_earth_gravity_model: roundEarthGravityModel,
        // Rule #16 — Wizard frame geometry override (Page 1.2). When the
        // operator has authored frame dimensions, forward them so the sim
        // uses the wizard values instead of the catalog preset's on-disk
        // geometry. null ⇒ catalog L_ref / D_body used (bit-exact legacy).
        geometry_override: executionVehicleDraft.frame
          ? {
              length_m: executionVehicleDraft.frame.length_m,
              diameter_m: executionVehicleDraft.frame.diameter_m,
              wall_thickness_mm: executionVehicleDraft.frame.wallThicknessMm,
            }
          : null,
        // Page 1.2 wing → run. Geometry replaces the catalog wing;
        // `{remove:true}` explicitly removes it; null alone means inherit.
        // This distinction prevents an operator deletion from resurrecting the
        // old catalog wing inside the simulator.
        wing_override: buildWingOverride(executionVehicleDraft.frame),
        // Rule #16 — Wizard mass override (Page 1.6, single-stage).
        // When the operator has authored rocket-level massProperties on
        // a single-stage draft, forward them so the sim uses the wizard
        // values instead of the catalog preset's on-disk mass. Multi-stage
        // rockets wire mass per-stage via stages_override[].mass_properties.
        // null ⇒ catalog mass used (bit-exact legacy).
        //
        // F-STAGE-1 / J-R-MASS-1 (2026-06-02) — this `stages.length < 2`
        // gate is the wizard half of the per-stage-wins precedence policy.
        // The backend half (`_warnings.collect_mass_override_multistage_warnings`
        // + the `len(preset.stages) < 2` gate in `presets.build_simulator_with_aero_report`)
        // surfaces a structured warning to direct API callers if they ignore
        // this contract. Combined with the per-stage source of truth for
        // multi-stage (Rule #41 mass quantity handoff), the operator's authored
        // stage 0 mass is never silently clobbered by the rocket-level mirror.
        mass_override:
          executionVehicleDraft.stages.length < 2 &&
          executionVehicleDraft.massProperties
            ? {
                wet: {
                  mass_kg: executionVehicleDraft.massProperties.wet.mass_kg,
                  cg_x_m: executionVehicleDraft.massProperties.wet.cg_x_m,
                  inertia_kgm2:
                    executionVehicleDraft.massProperties.wet.inertia_kgm2,
                },
                dry: {
                  mass_kg: executionVehicleDraft.massProperties.dry.mass_kg,
                  cg_x_m: executionVehicleDraft.massProperties.dry.cg_x_m,
                  inertia_kgm2:
                    executionVehicleDraft.massProperties.dry.inertia_kgm2,
                },
              }
            : null,
        // J-AER-OVR — Wizard CSV upload + CA multiplier. Both default
        // to the legacy bit-exact path (null / 1.0) when the operator
        // hasn't touched Page 1.7 advanced settings.
        aero_override: aeroOverride,
        aero_table_overrides: aeroTableOverrides,
        aero_damping_units: aeroDampingUnits,
        reference_diameter_m: aero?.referenceDiameterM ?? null,
        reference_area_m2: aero?.referenceAreaM2 ?? null,
        ca_angle_policy: aero?.caAnglePolicy ?? null,
        ca_multiplier: aero?.caMultiplier ?? 1.0,
        sideslip_angle_policy:
          aero?.sideslipAnglePolicy ?? "three_dimensional_velocity",
        // J-R3.7.4 — Liquid/hybrid propulsion override from the Page 1.3
        // composer. null ⇒ legacy bit-exact solid CSV path.
        propulsion_override: propulsionOverride,
        // J-ATH — speed-hold autothrottle (Stage 3.3). null ⇒ engine at the
        // simulator default throttle (bit-exact). Air-breathing only (Rule #18).
        autothrottle: autothrottleReq,
        // J-R7.7.5.22 — Wizard-authored multi-stage. null ⇒ catalog
        // `preset.stages` used verbatim (bit-exact). Populated only
        // for blank/custom rockets with 2+ stages where every stage
        // carries propulsion authoring. See `buildStagesOverride`.
        // @req SR-DSN-MULTISTAGE-WIRE-002
        stages_override: stagesOverride,
        gnc_discrete_commands: discreteCommands,
        stage_mass_semantics: stagesOverride
          ? (executionVehicleDraft.stageMassSemantics ?? "component_stack")
          : "component_stack",
        // J-R3.6.6 — Tactical-seeker post-run analyser. null ⇒ no
        // seeker analysis on this run.
        seeker_override: seekerOverrideForRun,
        target_pose: targetPoseRequest,
        target_geodetic: targetGeodeticRequest,
        // J-R7.46 (Zarchan Ch.4) — realistic homing-loop LOS-rate noise
        // authored on Stage 3.3b. null ⇒ ideal geometric LOS rate (bit-
        // exact deterministic default). When set, the server drives PN
        // with a noisy seeker measurement (SeekerLosModel). Only the PN
        // family consumes it; the server warns if a ZEM law ignores it.
        seeker_los_noise: gnc.draft.seeker?.losNoise ?? null,
        // MAJOR-4 — intercept-accuracy acceptance threshold (Stage 2.8).
        success_radius_m: successRadiusM,
        // J-R7.MISSION-TARGET-SIM-REACH — physical-footprint gate (Stage 2.5
        // stationary radius_m) + time-on-target gate (Stage 2.8 timeOfFlight ??
        // Stage 2.5 tot_s). null ⇒ no gate (bit-exact legacy).
        target_radius_m: targetRadiusM,
        success_tof_s: successTofS,
        // R7.PAGE29-REACH (Rule #16 F12) — Stage 2.8 terminal-speed gate.
        // null ⇒ no gate (bit-exact legacy).
        min_terminal_velocity_mps: minTerminalVelocityMps,
        // J-R3.6.7 — Cold-gas RCS attach. null ⇒ no live RCS forces.
        rcs_override: rcsOverrideRequest,
        // J-ACT-MODEL — Simulation fin-servo model (Stage 3.5 GNC). null ⇒
        // generic default actuator dynamics (bit-exact legacy).
        actuator_override: actuatorOverrideRequest,
        // The wizard's canonical run feeds the certification approval gate,
        // so it defaults to strict. Explicit saved sandbox scenarios may opt
        // out, but their echoed result is deliberately non-signable.
        strict_physics_check: runOverrides.strictPhysicsCheck ?? true,
      };
      // J-R7.RULE73.1 — Rule #73 (Run-Result Identity Binding) — SG-9
      // closure. Forward the wizard's `useVehicleStore.serverVersion`
      // into the request so the server can echo it back in the
      // response's `run_snapshot.vehicle_draft_version`. The
      // `runResultIsStale` getter compares the echoed value to the
      // LIVE store version on read; the banner fires when the operator
      // has edited the vehicle since the POST. The fallback `?? null`
      // (vs leaving undefined) keeps the wire payload deterministic
      // (Rule #20).
      //
      // J-FIX-WIZARD-BACKEND-IDENTITY (2026-06-04) — Rule #75 closure.
      // J-GAP18 — prefer the mission's Rule #75 pin (`mission.draft.vehicleId`)
      // so Stage-4 runs the SAME signed vehicle Stage-2 reference used.
      // Fall back to the live Stage-1 signed store for linear-flow drafts that
      // have not yet written the pin. Unsigned sandbox stays vehicle_id=null.
      const _veh = useVehicleStore();
      const _missionForPin = useSimulationScenarioStore();
      const _physicsPin = missionVehicleBindingStore.binding;
      const _signedVehicleId =
        (_physicsPin.source === "signed-pin" ||
          _physicsPin.source === "live-signed") &&
        _physicsPin.signedHash != null
          ? _physicsPin.vehicleId
          : null;
      // Capture the visual identity BEFORE the asynchronous run request.
      // `deepClone` is required here because VehicleDraft is Vue-reactive;
      // `structuredClone` throws on proxies (Rule #31). `freezeDeep` makes
      // accidental mutation of the replay-local snapshot fail instead of
      // changing the Cinema mesh behind an already-completed run.
      const _vehicleDraftAtRun = freezeDeep(
        deepClone(_physicsPin.vehicleDraft ?? _veh.draft),
      ) as VehicleDraft;
      const runReqWithVersion: simApi.RunRequest = {
        ...runReq,
        // A signed run carries identity and mission inputs only. The server
        // materialises every vehicle-owned physical field from the verified
        // artifact. Neutralising the entire physical surface here prevents
        // live vehicle A from contaminating pinned vehicle B and makes the
        // browser incapable of becoming a second signed-physics authority.
        ...(_signedVehicleId != null
          ? {
              preset: "single_stage_tactical",
              preset_source: "signed-vehicle" as const,
              mass_override: null,
              stages_override: null,
              geometry_override: null,
              wing_override: null,
              aero_override: null,
              aero_table_overrides: null,
              aero_damping_units: null,
              reference_diameter_m: null,
              reference_area_m2: null,
              ca_angle_policy: null,
              ca_multiplier: 1.0,
              sideslip_angle_policy: undefined,
              propulsion_override: null,
              enable_high_mach_corrections:
                DEFAULT_ENABLE_HIGH_MACH_CORRECTIONS,
              high_mach_cone_half_angle_deg: 12.0,
              stabilization_mode: "fin" as const,
              initial_spin_rate_rad_s: 0.0,
              spin_body_diameter_m: 0.127,
              spin_magnus_coefficient: 0.3,
              spin_rolling_damping_coefficient: -0.001,
              enable_ablation: false,
              ablation_material: "carbon-carbon" as const,
              tps_thickness_mm: 5.0,
              nose_radius_m: 0.05,
              vehicle_family: null,
              vehicle_mission_class: null,
            }
          : {}),
        vehicle_draft_version:
          _signedVehicleId != null
            ? (_physicsPin.vehicleVersion ?? null)
            : (_veh.serverVersion ?? null),
        // J-R7.RULE73.3 (2026-06-17) — forward the MISSION draft version too,
        // mirroring vehicle_draft_version above. The schema (RunRequest.
        // mission_draft_version), API mapper, and server snapshot echo
        // (run_snapshot.mission_draft_version) were already provisioned, but
        // the store never SENT it — so a target / launch-setup / trajectory
        // edit after a run left Cinema replaying a stale path with no banner.
        // `runResultIsStale` now compares the echoed value (Rule #73 parity
        // with the vehicle branch). `?? null` keeps the wire deterministic.
        mission_draft_version: _missionForPin.serverVersion ?? null,
        vehicle_id: _signedVehicleId,
      };
      // J-CWE Phase 5 — auto-wire Stage 6.3 lab calibration into the
      // run request when the operator hasn't typed an explicit
      // `calibration_override` on the way in (Stage 9 Phase 4 is the
      // only UI surface that sets it explicitly today). Closes the
      // §21 reach hole: pre-Phase-5, even with a fresh accel + gyro
      // fit on `useHardwareStore`, EVERY `POST /api/run` shipped with
      // `calibration_override=undefined` ⇒ the C++ runner ran
      // `CalibratedImu::identity_*()` ⇒ EKF inherited factory noise
      // + bias defaults. The helper is pure + side-effect-free (apart
      // from a structured `console.warn` on the stale-fits branch);
      // see `web/src/api/calibration_wire.ts` for the precedence rules.
      const _hardware = useHardwareStore();
      const _wiredRunReq = autoWireCalibration(
        runReqWithVersion,
        _hardware.calibrationProjection,
        Date.now(),
      );
      // Monte-Carlo uses the exact same identity-bound request as the
      // single-run route. The previous early return happened before vehicle
      // identity, revision, calibration, and pin handling were attached.
      if (mcOpts) {
        const mc = await simApi.runMonteCarlo({
          run: _wiredRunReq,
          n_runs: mcOpts.nRuns,
          base_seed: mcOpts.baseSeed,
          dispersions: mcOpts.dispersions ?? null,
        });
        mcResult.value = mc;
        if (mc.run_snapshot) {
          lastRunSnapshot.value = runSnapshotState(
            mc.run_snapshot,
            _vehicleDraftAtRun,
          );
        } else {
          lastRunSnapshot.value = null;
        }
        const fmt = (v: number | null): number | string =>
          v != null && Number.isFinite(v) ? Number(v.toFixed(2)) : "—";
        update({
          verdict: {
            ...verdict,
            status: "pass",
            endedAt: new Date().toISOString(),
            kpis: {
              mc_runs: mc.n_runs,
              mc_valid: mc.n_valid,
              mc_cep_m: fmt(mc.miss_cep_m),
              mc_mean_m: fmt(mc.miss_mean_m),
              mc_std_m: fmt(mc.miss_std_m),
            },
          },
        });
        return;
      }
      const run = await simApi.runSim(_wiredRunReq);
      // J-REPORT-DISP Work C — retain the raw RunResponse verbatim for
      // the archival flight-report PDF export. Captured here (not
      // reconstructed from telemetry) so the PDF's numbers are exactly
      // what the server reported (Rule #36 / #89).
      lastRunResponse.value = run;
      // J-R7.34.6 — Capture Sandbox Mode advisories from the response
      // before `finalize()` flips the verdict to 'pass'. The freeze
      // gives `<RunWarningsBanner>` a stable, immutable reference so
      // its reactivity is purely a function of the prop identity.
      // @req SR-DSN-SANDBOX-WARNBAR-005
      lastRunWarnings.value = Object.freeze([...(run.warnings ?? [])]);
      // J-R7.RULE73.1 — Cache the run's identity snapshot. The
      // `runResultIsStale` getter + `<RunStalenessBanner>` read this.
      // Null on legacy fixtures that mock RunResponse without
      // `run_snapshot` (graceful — banner just stays hidden).
      if (run.run_snapshot) {
        lastRunSnapshot.value = runSnapshotState(
          run.run_snapshot,
          _vehicleDraftAtRun,
        );
      } else {
        lastRunSnapshot.value = null;
      }
      finalize(
        simApi.mapRunResponse(run),
        SOURCE_TAG.REAL_BACKEND,
        startedAt,
        run.ablation ?? null,
        run.spin ?? null,
        run.wind ?? null,
        run.g_load ?? null,
        run.aero ?? null,
        run.propulsion ?? null,
        run.seeker ?? null,
        run.rcs ?? null,
        run.launcher ?? null,
        // Carry the structural-envelope + geofence evaluation report into
        // the verdict without granting it in-flight command authority.
        run.envelope ?? null,
        // J-R7.71-ACCEPT — Rule #17 controller-acceptance report (8 canonical
        // Jackson §VII metrics). Previously dropped here (only the Compare
        // surface read RunResponse.acceptance), so a single run's acceptance was
        // invisible until added to a Compare set. Now surfaced on Stage 4.5 too.
        // @req SR-DSN-ACCEPT-001 Rule #16 Rule #17 Rule #36
        run.acceptance ?? null,
        // J-GNC-SURFACE Work B — miss + success sidecars (Rule #16 reach).
        run.miss ?? null,
        run.success ?? null,
        run.warnings ?? [],
        run.strict_physics_check === true,
      );
      externalReplaySource.value = null;
    } catch (e) {
      // Fail-loud (Rule #13 spirit, F9 fault class). Pre-J-R7.X this
      // catch silently swallowed the exception and finalised with mock
      // telemetry + status='pass' — the operator saw a green verdict
      // for a run that never reached the C++ engine. Stage 5 (Verify)
      // could then sign that fake verdict, leading to a launch keyed
      // off fabricated apogee / max-Q / max-G numbers.
      //
      // Now: surface the failure with a toast + a typed verdict the
      // Stage 4 review banner reads. The mock-telemetry generator is
      // preserved behind `runMockPreview()` for explicit opt-in (dev
      // panel / offline UX prototyping) — never as an automatic
      // fallback. See `docs/system/MOCK_DEBT.yaml`.
      //
      // @req SR-SIM-FAIL-LOUD-001
      const detail = simErrorMessage(e);
      const failed: RunVerdict = {
        status: "fail",
        startedAt: verdict.startedAt,
        endedAt: new Date().toISOString(),
        error: detail,
        kpis: {},
        ablation: null,
        spin: null,
        wind: null,
        gLoad: null,
        aero: null,
        propulsion: null,
        seeker: null,
        rcs: null,
        launcher: null,
        acceptance: null,
      };
      // Telemetry remains stale (or null) — Charts / Map / Cinema
      // surfaces stay inert, signalling there is nothing to review.
      update({ verdict: failed });
      try {
        useToastStore().error("Simulation run failed", detail);
      } catch {
        // jsdom / SSR: toast store may not be installed yet.
      }
    }
  }

  /**
   * Explicit opt-in: render the deterministic in-browser telemetry
   * generator in place of a real run. Reserved for the dev panel,
   * offline UX prototyping, and component-level smoke tests. NEVER
   * called as an automatic fallback (see `startMockRun`'s catch).
   *
   * The generated verdict is tagged with `kpis.source = 0` and
   * `error = 'mock-preview'` so any downstream consumer (Stage 5
   * verify, audit log) can refuse to sign / publish it.
   *
   * @req SR-SIM-MOCK-OPTIN-001
   */
  function runMockPreview() {
    const startedAt = new Date().toISOString();
    const data = generateMockTelemetry({ dt: 0.05, seed: 42 });
    telemetry.value = data;
    scrubberT.value = 0;
    externalReplaySource.value = null;
    const finished: RunVerdict = {
      status: "pass",
      startedAt,
      endedAt: new Date().toISOString(),
      error: "mock-preview",
      // Rule #36 / J-R7.71 — mock preview has no engagement target, so the
      // miss is unavailable. It is shown as the explicit "—" sentinel (NOT a
      // fabricated number — the banned 6.2 stays gone), matching the
      // always-present miss row a real no-target run produces in recordRun().
      // J-EXPERT-D6.RULE90 — Rule #90 Origin-Stamp Integrity. Use the
      // canonical SOURCE_TAG.MOCK_PREVIEW constant (Rule #23 single
      // source of truth) so the sign-off validator rejects this with
      // the canonical "Mock preview — cannot sign" reason.
      kpis: {
        apogee_m: Math.round(data.meta.apogee_m),
        max_q_pa: Math.round(data.meta.max_q_pa),
        max_g: Number(data.meta.maxG.toFixed(2)),
        flight_time_s: data.meta.flight_time_s,
        miss_distance_m: "—",
        source: SOURCE_TAG.MOCK_PREVIEW,
      },
      ablation: null,
      spin: null,
      wind: null,
      gLoad: null,
      aero: null,
      propulsion: null,
      seeker: null,
      rcs: null,
      launcher: null,
      acceptance: null,
    };
    update({ verdict: finished });
  }

  /**
   * Commit a validated external TelemetryDataset into the one canonical replay
   * state consumed by Cinema, Map, charts, HUD, and transport. Validation and
   * verdict construction finish before any active-run ref is changed.
   */
  function loadExternalTelemetryDataset(
    data: TelemetryDataset,
    label: string,
    geodeticOrigin: ExternalReplayGeodeticOrigin,
    visualSelection: ExternalReplayVisualSelection,
  ): void {
    const preparedData = deepClone(data);
    assertExternalTelemetryDataset(preparedData);
    const normalizedLabel = label.trim();
    if (!normalizedLabel) {
      throw new TypeError("External replay label must not be empty");
    }
    const preparedVisualSelection =
      snapshotExternalVisualSelection(visualSelection);
    const preparedWarnings = Object.freeze([]) as readonly simApi.RunWarning[];
    const preparedSource = freezeDeep({
      kind: "telemetry-archive" as const,
      label: normalizedLabel,
      hasRunSnapshot: false,
      hasVehicleIdentity: false,
      geodeticOrigin,
      visualSelection: preparedVisualSelection,
    }) as ExternalReplaySource;
    const startedAt = new Date().toISOString();
    finalize(
      preparedData,
      SOURCE_TAG.EXTERNAL_REPLAY,
      startedAt,
      null,
      null,
      null,
      null,
      null,
      null,
      null,
      null,
      null,
      null,
      null,
      null,
      null,
      preparedWarnings,
    );
    lastRunWarnings.value = preparedWarnings;
    lastRunResponse.value = null;
    lastRunSnapshot.value = null;
    mcResult.value = null;
    externalReplaySource.value = preparedSource;
  }

  /**
   * Load a saved RunResponse JSON as an external recording. Mapping + strict
   * TelemetryDataset validation happen first, so malformed JSON preserves the
   * currently playing replay byte-for-byte. The imported result is stamped
   * EXTERNAL_REPLAY and can never masquerade as a fresh backend run.
   */
  function loadFromResponseFile(
    run: simApi.RunResponse,
    label: string,
    launchSite: AuthoredLaunchSite,
    visualSelection: ExternalReplayVisualSelection,
    sourceKind: ExternalReplaySource["kind"] = "run-response",
  ): void {
    // Clone the entire untrusted payload first. Every normalization below is
    // allowed to throw; none of it observes or mutates the active replay.
    const preparedRun = deepClone(run);
    const hasRecordedGeodetic = runHasRecordedGeodeticHistory(preparedRun);
    const data = deepClone(
      simApi.mapRunResponse(preparedRun, {
        lat: launchSite.lat_deg,
        lon: launchSite.lon_deg,
        alt: launchSite.alt_m,
      }),
    );
    assertExternalTelemetryDataset(data);
    const normalizedLabel = label.trim();
    if (!normalizedLabel) {
      throw new TypeError("External replay label must not be empty");
    }
    const preparedWarnings = snapshotExternalWarnings(preparedRun.warnings);
    const preparedVisualSelection =
      snapshotExternalVisualSelection(visualSelection);
    const snapshot: RunSnapshotState | null = preparedRun.run_snapshot
      ? runSnapshotState(preparedRun.run_snapshot)
      : null;
    const preparedSnapshot = snapshot
      ? (freezeDeep(deepClone(snapshot)) as RunSnapshotState)
      : null;
    const preparedSource = freezeDeep({
      kind: sourceKind,
      label: normalizedLabel,
      hasRunSnapshot: preparedSnapshot !== null,
      hasVehicleIdentity: Boolean(preparedSnapshot?.vehicleIdAtRun),
      geodeticOrigin: hasRecordedGeodetic
        ? ("recorded" as const)
        : ("mission-rebased" as const),
      visualSelection: preparedVisualSelection,
    }) as ExternalReplaySource;
    const startedAt = new Date().toISOString();
    finalize(
      data,
      SOURCE_TAG.EXTERNAL_REPLAY,
      startedAt,
      preparedRun.ablation ?? null,
      preparedRun.spin ?? null,
      preparedRun.wind ?? null,
      preparedRun.g_load ?? null,
      preparedRun.aero ?? null,
      preparedRun.propulsion ?? null,
      preparedRun.seeker ?? null,
      preparedRun.rcs ?? null,
      preparedRun.launcher ?? null,
      preparedRun.envelope ?? null,
      preparedRun.acceptance ?? null,
      preparedRun.miss ?? null,
      preparedRun.success ?? null,
      preparedWarnings,
    );
    lastRunWarnings.value = preparedWarnings;
    // Imported JSON is not a server response from this browser session; keep
    // archival PDF/sign workflows from treating it as one.
    lastRunResponse.value = null;
    lastRunSnapshot.value = preparedSnapshot;
    mcResult.value = null;
    externalReplaySource.value = preparedSource;
  }

  function setScrubberT(t: number) {
    if (!telemetry.value) {
      scrubberT.value = 0;
      return;
    }
    const max = telemetry.value.meta.durationSec;
    scrubberT.value = Math.max(0, Math.min(max, t));
  }

  const hasConfig = computed(() => draft.value.config !== null);
  // A clean execution is necessary for signing; envelope qualification is
  // checked independently by the approval gate.
  const hasVerdict = computed(
    () =>
      draft.value.verdict?.status === "pass" &&
      lastRunSnapshot.value?.flightWorkflowEligibleAtRun !== false &&
      externalReplaySource.value?.kind !== "gnc-design",
  );
  // Review is available after a successful execution. Failures carry no
  // trustworthy terminal dataset.
  const hasResult = computed(() => draft.value.verdict?.status === "pass");

  /**
   * J-R7.MC-RUN.3 — Stage 4 Monte-Carlo dispersion run. Thin wrapper that
   * reuses startMockRun's RunRequest build (Rule #23) and routes it to
   * /api/runs/montecarlo. Result lands in `mcResult` + the verdict KPIs.
   */
  function runMonteCarloRun(opts: McRunOptions) {
    return startMockRun(opts);
  }

  // J-R7.RULE73.1 — Rule #73 (Run-Result Identity Binding) — SG-9 closure.
  // `runResultIsStale` is the reactive predicate the `<RunStalenessBanner>`
  // reads. True only when (a) we have a cached snapshot, AND (b) the
  // snapshot carried a vehicle version, AND (c) the live vehicle store's
  // serverVersion has moved past it. False on initial mount + on a fresh
  // run + on legacy runs whose snapshot lacked vehicle_draft_version.
  // The banner mounts on Page 4.5 + Cinema + every KPI surface that
  // consumes `useSimStore.verdict` (Rule #73 wider sweep adds them in
  // J-R7.RULE73.2).
  //
  // The getter intentionally uses `useVehicleStore()` lazily inside the
  // computed so the Pinia activation order is preserved (`useSimStore`
  // is mounted before `useVehicleStore` in some test scenarios).
  const runResultIsStale = computed<boolean>(() => {
    const snap = lastRunSnapshot.value;
    if (!snap) return false;
    // Vehicle staleness (Rule #73 — SG-9). Bit-exact with the pre-J-R7.
    // RULE73.3 behaviour when only the vehicle moved.
    const vehAtRun = snap.vehicleVersionAtRun;
    if (vehAtRun != null) {
      const binding = useMissionVehicleBindingStore().binding;
      const currentVehVersion =
        snap.vehicleIdAtRun != null && binding.vehicleId === snap.vehicleIdAtRun
          ? binding.vehicleVersion
          : snap.vehicleIdAtRun == null
            ? useVehicleStore().serverVersion
            : null;
      if (currentVehVersion != null && currentVehVersion > vehAtRun)
        return true;
    }
    // Mission staleness (J-R7.RULE73.3 — 2026-06-17). A target / launch-
    // setup / trajectory-shape edit after the run leaves Cinema replaying a
    // stale path next to fresh mission settings; the banner must fire just
    // as it does for a vehicle edit. Mirror of the vehicle branch — null
    // snapshot version (legacy runs / fixtures) stays non-stale (Rule #20).
    const missAtRun = snap.missionVersionAtRun;
    if (missAtRun != null) {
      const liveMiss = useSimulationScenarioStore().serverVersion;
      if (liveMiss != null && liveMiss > missAtRun) return true;
    }
    return false;
  });

  // J-FIX-WIZARD-BACKEND-IDENTITY (2026-06-04) — Rule #75 reactive
  // predicate. Returns one of three states the operator must distinguish:
  //
  //   * 'signed'   — last run was computed against a signed vehicle
  //                  record (snapshot.vehicleIdAtRun != null). The
  //                  KPIs are reproducible from a single (vehicle_id,
  //                  request_hash) pair — Rule #67 mirror on the run
  //                  side. Page 4.5 renders "Run for vehicle X".
  //   * 'sandbox'  — last run used the legacy preset+overrides path
  //                  (snapshot exists, vehicleIdAtRun == null). KPIs
  //                  are computed from the wizard's working draft —
  //                  honest sandbox iteration, NOT a signed-decision
  //                  reference. The operator should sign before
  //                  pinning a downstream decision on these numbers.
  //   * 'none'     — no run yet (or legacy fixture without snapshot).
  //                  Banner stays hidden.
  //
  // The Cinema HUD source badge reads this beside the KPIs, preventing
  // signed/sandbox provenance from becoming detached from the values.
  // @req SR-DSN-RUN-VEHICLE-IDENTITY-001 Rule #80 Rule #88
  type RunVehicleProvenance = "signed" | "sandbox" | "none";
  const runVehicleProvenance = computed<RunVehicleProvenance>(() => {
    const snap = lastRunSnapshot.value;
    if (!snap) return "none";
    if (snap.vehicleExecutionModeAtRun != null) {
      return snap.vehicleExecutionModeAtRun;
    }
    return snap.vehicleIdAtRun != null ? "signed" : "sandbox";
  });

  // ─── J-EXPERT-D4.RULE89 — Rule #89 Vehicle Identity Continuity ──────
  // SG-#89 / F-EXPERT-D4 closure. The pre-fix `runResultIsStale` getter
  // (Rule #73) only catches a VERSION bump on the SAME vehicle:
  //
  //     return live > snap.vehicleVersionAtRun;
  //
  // It is BLIND to the operator swapping to a totally different vehicle
  // (Vehicle B has a smaller version than the run's snapshot of Vehicle
  // A, so `live > snap.version` is `false` and no banner fires). The
  // 3D mesh re-renders for Vehicle B; the KPI grid keeps showing Vehicle
  // A's numbers; the provenance banner shows Vehicle A's truncated UUID
  // — and the operator has to mentally compare 8-char UUID prefixes to
  // notice the mismatch.
  //
  // `runVehicleMismatched` is the dedicated computed for THIS gap. True
  // only when ALL three conditions hold:
  //
  //   1. We have a captured snapshot from a real run (the legacy fixture
  //      path with no snapshot returns false — there is nothing to
  //      mismatch against).
  //   2. The snapshot carried a vehicleIdAtRun (the run path resolved
  //      a vehicle identity — sandbox legacy runs return null and
  //      flow through `runVehicleProvenance: 'sandbox'` instead, NOT
  //      through this mismatch).
  //   3. The live store has a serverId different from snapshot's id.
  //      The `live === null` branch returns false so a fresh `reset()`
  //      between runs does NOT fire a phantom mismatch banner against
  //      the old snapshot.
  //
  // The `<RunVehicleMismatchBanner>` reads this. The banner is RED
  // (catastrophic) — louder than the amber staleness banner because
  // a vehicle SWITCH is a strictly worse confusion than a version
  // bump (with a version bump, at least the rocket family is right).
  const runVehicleMismatched = computed<boolean>(() => {
    const snap = lastRunSnapshot.value;
    if (!snap || snap.vehicleIdAtRun == null) return false;
    const binding = useMissionVehicleBindingStore().binding;
    const currentVehicleId = binding.vehicleId ?? useVehicleStore().serverId;
    if (currentVehicleId == null) return false;
    return currentVehicleId !== snap.vehicleIdAtRun;
  });

  return {
    draft,
    telemetry,
    externalReplaySource,
    scrubberT,
    // J-R7.34.6 — Sandbox advisories from the most recent run.
    lastRunWarnings,
    // J-R7.RULE73.1 — Rule #73 (Run-Result Identity Binding) — SG-9 closure.
    // `lastRunSnapshot` carries the run's identity (server-computed hash,
    // echoed draft versions, capture timestamp). `runResultIsStale` is the
    // computed predicate the banner reads.
    lastRunSnapshot,
    runResultIsStale,
    // J-FIX-WIZARD-BACKEND-IDENTITY (2026-06-04) — Rule #75 closure.
    runVehicleProvenance,
    // J-EXPERT-D4.RULE89 (2026-06-05) — Rule #89 closure. Reactive
    // predicate that fires when the operator switched to a different
    // vehicle (different UUID, not just a version bump) between Run
    // and the current view. Read by <RunVehicleMismatchBanner>.
    runVehicleMismatched,
    // J-R7.MC-RUN.3 — aggregated Monte-Carlo dispersion (null for single run).
    mcResult,
    // J-REPORT-DISP Work C — verbatim RunResponse for archival PDF export.
    lastRunResponse,
    setScrubberT,
    update,
    reset,
    ensureCreated,
    clearResult,
    startMockRun,
    loadFromResponseFile,
    loadExternalTelemetryDataset,
    runMonteCarloRun,
    runMockPreview,
    hasConfig,
    hasVerdict,
    hasResult,
  };
});

function load(): SimDraft {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (!raw) return freshSimDraft();
    const parsed = JSON.parse(raw) as Record<string, unknown>;

    // J-SIM-LOAD-WHITELIST (2026-06-08) — defensive whitelist of the
    // CURRENT `SimDraft` top-level keys. Pre-fix this was a
    // permissive spread merge (`{ ...freshSimDraft(), ...parsed }`).
    //
    // Severity: defensive (NOT catastrophic today). The Sim store
    // never POSTs the draft verbatim — `startMockRun()` builds an
    // explicit `RunRequest` shape via `buildRunRequestPayload`
    // (`api/sim.ts:2453`) which projects the draft into the canonical
    // wire keys. The server's `RunRequest` is also a plain `BaseModel`
    // (not `StrictModel`, `schemas.py:3284`) so even if extra keys
    // slipped through they would be silently dropped by Pydantic
    // rather than tripping HTTP 422.
    //
    // BUT: same forward-protection rationale as the other persisted stores and
    // `useHardwareStore` — closing this defensively guards against
    // (a) a future refactor that flips the wire to verbatim, (b) a
    // future tightening of `RunRequest` to `StrictModel`, (c) draft
    // pollution that bloats localStorage indefinitely and confuses
    // diff panels. Rule #15 root-cause + Rule #61 universal scope.
    //
    // Rule #23 reuse: same whitelist shape as
    // `useSimulationScenarioStore.loadDraft()` (J-MIS-LOAD-WHITELIST).
    const fresh = freshSimDraft() as unknown as Record<string, unknown>;
    const allowedKeys = new Set(Object.keys(fresh));
    const sanitized: Record<string, unknown> = { ...fresh };
    for (const key of Object.keys(parsed)) {
      if (allowedKeys.has(key)) {
        sanitized[key] = parsed[key];
      }
    }
    return sanitized as unknown as SimDraft;
  } catch {
    return freshSimDraft();
  }
}
