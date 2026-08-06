// SPDX-License-Identifier: Apache-2.0
// web/src/stores/useGncLiveComparison.ts
//
// Stage 3 — GNC Live Comparison Lab — slice 1.A (engine-only, no UI).
//
// Implements `J-GNC-LIVE-LAB.1.A` from `PENDING_PLAN.md::R7.GNC-LIVE-LAB`
// (full plan: `GNC_LIVE_COMPARISON_PLAN.md` §5.1). Founding compliance
// site for Rule #94 (Operator Decision-Support / Usability) — turns the
// GNC stage from "tune 90 fields blind" into a causal comparison between the
// role-specific Guidance Reference Contract, the current response, and a
// separately labelled no-control diagnostic baseline.
//
// Responsibilities (engine layer only — the editing UI + the comparison
// panel are slice 1.B+):
//   * Run a FIXED diagnostic baseline = vehicle + mission with the GNC
//     stack absent. This selects the server's native open-loop path instead
//     of paying for four inert GNC calls on every integration tick.
//   * Re-run the baseline WHENEVER `referenceKey` changes (= vehicle or
//     mission state that affects flight dynamics). NEVER re-run on GNC
//     edits — the reference is the anchor (§3 of the plan).
//   * Run the CURRENT trajectory = the canonical projection of vehicle +
//     mission + GNC + sim settings, in a debounced loop so every meaningful
//     input change reflects on the chart within ~1 s when auto-run is enabled.
//     Manual mode queues the latest request until the operator runs it.
//   * Honour Rule #73 (cancellation): a newer run invalidates older
//     in-flight results so a fast operator never sees a stale curve.
//   * Honour Rule #36 (fail-loud): on a run error, clear the trajectory
//     + set the error ref. The UI MUST hide the curve while error is set
//     instead of showing a stale chart.
//   * Honour Rule #38 + §14-E (gap E): the reference run carries
//     `stop_on_ground_impact: true` so a tumbling naked rocket lands
//     instead of integrating forever.
//   * Provide `loadReferenceFromTelemetry()` so a later slice
//     (`J-GNC-LIVE-LAB.TELEM-REF`) can swap the reference for a real
//     flight recording — the panel stays source-agnostic (Rule #23).
//
// Test seam: every action takes an optional `RunRequest` override so the
// unit suite can drive the cancellation + state machine without
// reconstructing the (slice 2+) intent→Q/R assembly. Production callers
// use `buildReferenceRequest()` (internal helper) or pass their own
// request from the layout.
//
// Out of scope for slice 1.A (intentional, see §7 of the plan):
//   * No watchers wired by default — `wireWatchers(buildCurrent)` is
//     called from the layout in slice 1.B. Keeping watcher setup
//     explicit lets the unit tests run actions in isolation without
//     phantom debounce timers firing.
//   * No comparison panel — that's `GncLiveComparisonPanel.vue` in
//     slice 1.B. The store exposes refs; the panel reads them.
//   * No intent→Q/R mapping — gap C in §14 of the plan, deferred to
//     slice 2 with the Control card.
//   * No 3D chart — gap A in §14 (extending mapRunResponse) is a
//     prerequisite for slice 4 CHARTS.
//
// @req SR-DSN-SANDBOX-WARN-004 Rule #1 Rule #23 Rule #34 Rule #36 Rule #38 Rule #73 Rule #94
import { defineStore } from "pinia";
import {
  computed,
  ref,
  shallowRef,
  watch,
  type ComputedRef,
  type Ref,
  type WatchStopHandle,
} from "vue";
import { useStorage } from "@vueuse/core";

import * as mcapApi from "@/api/mcap";
import { fetchGeneratedReferenceTrajectory } from "@/api/referenceTrajectory";
import * as simApi from "@/api/sim";
import { buildSharedRunContext } from "@/composers/buildSharedRunContext";
import { resolveGncDiscreteCommandsForRun } from "@/composers/gncDiscreteCommands";
import {
  applyGncDesignCase,
  DEFAULT_GNC_DESIGN_CASE,
  designCaseHasOverrides,
  type GncDesignCaseDraft,
} from "@/composers/gncDesignCase";
import {
  buildMissionReferenceSeries,
  type MissionReferenceBindingIdentity,
  type MissionReferenceSeries,
} from "@/composers/missionReferenceSeries";
import { stableStringify } from "@/lib/hash";
import { mcapToTelemetryDataset } from "@/lib/mcap-to-telemetry";
import type { TelemetryDataset } from "@/lib/mock-telemetry";
import { formatRunError, formatRunErrorDetail } from "@/lib/runErrorMessage";
import {
  DEFAULT_ROUND_EARTH_GRAVITY_MODEL,
  DEFAULT_SIM_DT_S,
  DEFAULT_SIM_INTEGRATOR,
  resolveEarthRotationMode,
  type EarthRotationMode,
  type Integrator,
  type RoundEarthGravityModel,
} from "@/types/sim";
import {
  GNC_CURRENT_RUN_OPERATION,
  GNC_CURRENT_RUN_WINDOW_MAX,
  type GncCurrentRunLifecycleEvent,
  type GncCurrentRunOutcome,
} from "@/types/gncOperatorInterface";

import { useSimulationScenarioStore } from "./useSimulationScenarioStore";
import { useVehicleStore } from "./useVehicleStore";
import { useGncStore } from "./useGncStore";

/**
 * Which source feeds `referenceTrajectory`.
 *
 * - `sim_naked` (default): a server simulation with the GNC stack
 *   switched OFF (native open-loop). Re-runs when `referenceKey` changes
 *   (= vehicle or mission state shifts).
 * - `telemetry`: an externally-loaded `TelemetryDataset` from an MCAP
 *   recording or a prior signed run. Frozen — NEVER re-simulated, even
 *   if `referenceKey` changes (Rule #36: a real flight is a fact, not a
 *   function of the current draft).
 */
export type ReferenceSource = "sim_naked" | "telemetry";
export type GncEarthRotationMode = EarthRotationMode;

export type GncTrajectorySourceIdentity =
  | {
      source_kind: "simulation";
      preset: string;
      run_snapshot: simApi.RunSnapshot | null;
    }
  | {
      source_kind: "mcap";
      archive: Pick<
        mcapApi.ArchiveSummary,
        | "archive_id"
        | "label"
        | "profile"
        | "library"
        | "created_at"
        | "finalized_at"
      >;
    };

/**
 * Run-identity-bound sidecars used by the pinned-moment explanation. The
 * object is swapped atomically with the winning current result so a limit or
 * violation flag can never survive from an older trajectory (Rule #73).
 */
export interface GncCurrentRunSidecars {
  gLoad: simApi.GLoadReport | null;
  envelope: simApi.EnvelopeReport | null;
}

/**
 * Optional authoritative dispatcher for a current run.
 *
 * Locked catalog scenarios use the backend Scenario -> RunRequest builder
 * instead of rebuilding that request independently in TypeScript.  The
 * identity key still participates in the Rule #73 stale-result guard, while
 * the returned payload is the ordinary `/api/runs` response consumed by this
 * store.
 */
export interface GncCurrentRunDispatchOptions {
  identityKey: string;
  dispatch: (
    signal: AbortSignal,
    transport?: {
      operationGroup: string;
      responseProfile: "full";
    },
  ) => Promise<simApi.RunResponse>;
}

/**
 * J-GNC-LIVE-LAB.SIM-SETTINGS-GATE (2026-06-09) — operator-chosen
 * numerical integration settings for the Live Lab.
 *
 * BEFORE this slice the reference + current runs both used the server's
 * Pydantic defaults (dt=0.01, duration=30, integrator=RK4) silently —
 * the operator never saw nor controlled them (Fajwa #2). A long-range
 * missile whose flight exceeds 30 s was silently truncated at the
 * duration cap (Fajwa #3), and no warning surfaced (Fajwa #1).
 *
 * AFTER: a confirmation gate (`GncSimSettingsGate.vue`) collects the
 * numerical settings and Earth-rotation mode BEFORE the Lab starts. The
 * SAME settings anchor BOTH the reference and the current run so the two
 * trajectories integrate with identical numerics + apparent acceleration
 * terms — comparing curves built with different physics would be
 * physically misleading (Rule #36).
 *
 * `integrator` honesty (Rule #36 / Rule #38): the 6-DOF Simulator
 * honours `rk4`, `rk45`, and `fixed-euler`; only
 * `dop853` returns
 * HTTP 422 (`integrator_not_supported`). The gate offers the one
 * unsupported option DISABLED so the operator sees the real backend
 * reach without being able to pick a broken option.
 */
export interface GncSimSettings {
  integrator: Integrator;
  /** Fixed integration timestep, seconds. */
  dtS: number;
  /** Total integration horizon, seconds. */
  durationS: number;
  /** Earth-rotation apparent acceleration mode for reference + current runs. */
  earthRotationMode: GncEarthRotationMode;
  /** J2 gravity convention used by round-Earth ECEF propagation. */
  roundEarthGravityModel?: RoundEarthGravityModel;
}

/**
 * Server-default-aligned settings (schemas.py: dt=0.01, duration=30,
 * integrator='rk4').
 *
 * J-CAT-SIM-SEED.2 (2026-07-04, J-M130-YAW-FIX follow-up) — the Live-Lab
 * default `durationS` is raised from 30 s → **60 s**. The Live Lab always
 * posts with `stop_on_ground_impact: true`, so a longer horizon does NOT
 * waste compute on ballistic runs (they terminate on impact); it only
 * changes the ceiling for GNC runs that need more than 30 s to complete
 * (e.g. Qabthah1's pn-biased HIT at ~19 s, some catalog references at
 * 33 s–55 s). The 30 s default silently truncated any catalog whose
 * `sim_policy.end_time_s` exceeded 30 s when the operator's stored value
 * was left at the default (Rule #36 output-provenance violation) — the
 * 60 s default covers every current catalog's authored `end_time_s`. The
 * `seedSimSettingsFromConfig` path still auto-raises further when a
 * catalog demands more (e.g. long-cruise families).
 */
export const DEFAULT_GNC_SIM_SETTINGS: GncSimSettings = Object.freeze({
  integrator: DEFAULT_SIM_INTEGRATOR,
  dtS: DEFAULT_SIM_DT_S,
  durationS: 60,
  // The system Earth-model default is ECEF, whose effective rotation physics
  // is Coriolis + centrifugal. This value is display/persistence truth; the
  // authoritative frame remains SimulationScenarioDraft.integrationFrame.
  earthRotationMode: "full",
  roundEarthGravityModel: DEFAULT_ROUND_EARTH_GRAVITY_MODEL,
});

/**
 * Sanitise operator-supplied settings. A non-finite / non-positive dt
 * or duration falls back to the default (Rule #13 — never POST a
 * physics-impossible timestep that would 422 or diverge). An unknown
 * integrator falls back to RK4 (the system default; `rk45` +
 * `fixed-euler` are also honoured, only `dop853` 422s).
 */
export function sanitizeGncSimSettings(
  s: Partial<GncSimSettings> | null | undefined,
): GncSimSettings {
  const dt =
    typeof s?.dtS === "number" && Number.isFinite(s.dtS) && s.dtS > 0
      ? s.dtS
      : DEFAULT_GNC_SIM_SETTINGS.dtS;
  const duration =
    typeof s?.durationS === "number" &&
    Number.isFinite(s.durationS) &&
    s.durationS > 0
      ? s.durationS
      : DEFAULT_GNC_SIM_SETTINGS.durationS;
  const integrator: GncSimSettings["integrator"] =
    s?.integrator === "rk4" ||
    s?.integrator === "rk45" ||
    s?.integrator === "dop853" ||
    s?.integrator === "fixed-euler"
      ? s.integrator
      : DEFAULT_GNC_SIM_SETTINGS.integrator;
  const earthRotationMode: GncEarthRotationMode =
    s?.earthRotationMode === "coriolis" || s?.earthRotationMode === "full"
      ? s.earthRotationMode
      : DEFAULT_GNC_SIM_SETTINGS.earthRotationMode;
  const roundEarthGravityModel: RoundEarthGravityModel =
    s?.roundEarthGravityModel === "wgs84_j2" ||
    s?.roundEarthGravityModel === "firing_frame_j2"
      ? s.roundEarthGravityModel
      : (DEFAULT_GNC_SIM_SETTINGS.roundEarthGravityModel ??
        DEFAULT_ROUND_EARTH_GRAVITY_MODEL);
  return {
    integrator,
    dtS: dt,
    durationS: duration,
    earthRotationMode,
    roundEarthGravityModel,
  };
}

/**
 * Public handle returned by the store. Mirrors the §5.1 shape from the
 * plan one-for-one so the comparison panel + the layout wire to a
 * stable surface.
 */
export interface GncLiveComparisonHandle {
  referenceTrajectory: Ref<TelemetryDataset | null>;
  currentTrajectory: Ref<TelemetryDataset | null>;
  /** Adopted Mission Page 2.9 reference; intentionally not telemetry. */
  missionReference: Ref<MissionReferenceSeries | null>;
  missionReferenceLoading: Ref<boolean>;
  missionReferenceError: Ref<Error | null>;
  /** Provenance captured with the winning reference result; never inferred. */
  referenceExportIdentity: Ref<GncTrajectorySourceIdentity | null>;
  /** Provenance captured with the winning current result; never inferred. */
  currentExportIdentity: Ref<GncTrajectorySourceIdentity | null>;
  referenceSource: Ref<ReferenceSource>;
  referenceLabel: Ref<string>;
  referenceKey: Ref<string>;
  referenceKeyDerived: ComputedRef<string>;
  /**
   * M3 — true when the reference is a frozen telemetry recording AND the
   * operator has changed vehicle/mission state since loading the MCAP.
   * The UI surfaces a banner so the operator knows the reference curve
   * won't update (Rule #13 + #94).
   */
  referenceFrozenDiverged: ComputedRef<boolean>;
  /**
   * J-GNC-REF-MANUAL — true when a naked-sim reference HAS been generated
   * (via the operator's explicit button) but the vehicle/mission/GNC state
   * has changed since, so the drawn baseline is out of date. The reference
   * is manual (button-driven, never auto-re-run), so this flag drives a
   * "re-generate" badge instead of silently re-simulating (Rule #13 + #94
   * + #36 — the operator can tell a fresh baseline from a stale one).
   */
  referenceStale: ComputedRef<boolean>;
  runningReference: Ref<boolean>;
  runningCurrent: Ref<boolean>;
  referenceError: Ref<Error | null>;
  currentError: Ref<Error | null>;
  /**
   * M4 — inspector section ID that owns the field which caused the last
   * 422 error, or `null` when the error has no field-level detail. The
   * UI watches this to auto-open + highlight the offending section.
   */
  errorSectionId: Ref<string | null>;
  /** M4 — dotted Pydantic `loc` path (e.g. `control_params.pid_kp`). */
  errorFieldPath: Ref<string | null>;
  /**
   * J-GNC-LIVE-LAB.CHARTS — Rule #17 acceptance metrics from the current
   * run. `null` when:
   *  - no current run has resolved yet,
   *  - the backend skipped the acceptance pass (passthrough / dead-stick
   *    runs deliberately produce no controller step response), or
   *  - the operator is in `referenceSource=telemetry` mode (a recorded
   *    flight is not a controller step test).
   *
   * The reference trajectory deliberately has NO acceptance — the
   * naked-flight baseline is native open-loop by construction
   * (`buildReferenceRequestImpl`). Only the current (operator-tuned)
   * trajectory carries it, so the panel shows a single 8-metric column
   * graded against Jackson §VII thresholds.
   */
  currentAcceptance: Ref<simApi.AcceptanceReport | null>;
  currentRunSidecars: Ref<GncCurrentRunSidecars | null>;
  /** Raw winning responses retained for provenance checks and Cinema replay. */
  referenceRunResponse: Ref<simApi.RunResponse | null>;
  currentRunResponse: Ref<simApi.RunResponse | null>;
  /** Separate, simulation-only mission variation; never mutates SimulationScenarioDraft. */
  designCase: Ref<GncDesignCaseDraft>;
  designCaseActive: ComputedRef<boolean>;
  designComparisonMismatch: ComputedRef<boolean>;
  setDesignCase: (value: GncDesignCaseDraft) => void;
  resetDesignCase: () => void;
  applyDesignCase: (request: simApi.RunRequest) => simApi.RunRequest;
  /**
   * J-GNC-LIVE-LAB.TELEM-REF — true while the picker is mid-import of an
   * MCAP archive (fetch + parse + adapter). The panel disables the
   * source-picker controls while this is set so the operator can't
   * stack imports. `loadReferenceFromTelemetry` (synchronous, used for
   * tests + future "previous-run" path) doesn't set it.
   */
  loadingReference: Ref<boolean>;
  /**
   * J-GNC-LIVE-LAB.SIM-SETTINGS-GATE — operator-chosen numerical
   * settings (dt / duration / integrator). Anchors BOTH the reference
   * and the current run. Confirmed via `confirmSimSettings`.
   */
  simSettings: Ref<GncSimSettings>;
  /**
   * `false` until the operator confirms the settings gate. The layout
   * (`GncFlowView`) shows ONLY the gate while this is `false`, then
   * reveals the full Lab. Persists across page reloads via `useStorage`
   * (M2 fix) so the gate only shows on a fresh browser session.
   */
  simSettingsConfirmed: Ref<boolean>;
  /**
   * Non-blocking advisories from the reference run's
   * `RunResponse.warnings[]` (Rule #13 — surfaced, never dropped).
   */
  referenceWarnings: Ref<simApi.RunWarning[]>;
  /** Non-blocking advisories from the current run's `RunResponse.warnings[]`. */
  currentWarnings: Ref<simApi.RunWarning[]>;
  /**
   * Operator-selected current-run mode. `true` preserves the original Live
   * Lab behavior (draft edit → debounced /api/runs). `false` queues the
   * latest built request until `runPendingCurrent()` is invoked.
   */
  autoRunCurrent: Ref<boolean>;
  /** Restore the system default when a new Live-Lab visit begins. */
  restoreDefaultRunMode: () => void;
  /**
   * True when the live vehicle/mission/GNC/settings projection has produced a
   * newer semantic RunRequest than the last successfully-applied trajectory.
   */
  pendingCurrentRun: Ref<boolean>;
  /**
   * M6 (J-GNC-LIVE-LAB.RUN-BUDGET) — how many current-trajectory 6-DOF
   * runs this session has SPENT (counted at POST time, NOT at resolve, so
   * a cancelled/superseded request still counts the backend cost it incurred).
   * The panel renders it so the operator SEES that auto-mode editing
   * silently spends heavy backend runs (Rule #94 decision-support +
   * Rule #13 — the cost is no longer invisible).
   */
  currentRunCount: Ref<number>;
  /**
   * M6 — how many current runs were SUPERSEDED before they resolved (a
   * newer request cancelled them while pending). A non-zero value means the
   * operator's auto-mode editing pace outran the backend — the panel
   * surfaces it as a throttle hint ("N runs cancelled — switch to Manual").
   */
  currentRunSuperseded: Ref<number>;
  /**
   * J-GNC-UI-07 — bounded client-observed lifecycle ledger for the only
   * proven operation in this surface: current design-run dispatch. Each row
   * owns its start, settlement, duration and outcome. This is host service
   * timing (including transport), never simulator time or target WCET.
   */
  currentRunLifecycleEvents: Ref<readonly GncCurrentRunLifecycleEvent[]>;
  /**
   * M5 (J-GNC-LIVE-LAB.RUN-PROGRESS) — wall-clock seconds elapsed for the
   * in-flight run(s); `0` when idle. The panel renders this beside the
   * "running" label so the operator distinguishes a 2 s run from a 30 s
   * stall (Rule #94). Real wall-clock — no fabricated % (Rule #36); the
   * closed-loop WS path is post-hoc replay, so live sim-time/phase is not
   * available during the compute (see RUN_TICK_MS block).
   */
  runElapsedSeconds: ComputedRef<number>;
  /**
   * M5 — true while a run is in flight AND has exceeded the stall
   * threshold. The panel turns the indicator amber + appends a "taking
   * longer than usual" hint (Rule #94 decision-support).
   */
  runStalled: ComputedRef<boolean>;
  /** Persist the operator's gate choice + flip `simSettingsConfirmed`. */
  confirmSimSettings: (settings: GncSimSettings) => void;
  /**
   * Re-open the sim-settings gate (flip `simSettingsConfirmed` back to
   * false) so the operator can revise a setting after confirming it once
   * (Rule #94 — operator decision-support: every setting stays reachable).
   */
  reopenSimSettings: () => void;
  seedSimSettingsFromConfig: (
    config: {
      dt_s?: number | null;
      end_time_s?: number | null;
      /** Legacy catalog payloads may contain this; it is intentionally ignored. */
      integrator?: string | null;
      history_min_dt?: number | null;
    } | null,
  ) => void;
  /** Cancel any in-flight run so a post-navigation resolve can't crash. */
  cancelInFlight: () => void;
  runReference: (overrideRequest?: simApi.RunRequest) => Promise<void>;
  runCurrent: (
    request: simApi.RunRequest,
    options?: GncCurrentRunDispatchOptions,
  ) => Promise<void>;
  queueCurrentRun: (request: simApi.RunRequest, delayMs?: number) => void;
  /** Synchronously detach visible current results from an edited input. */
  invalidateCurrentResultForInputChange: () => void;
  scheduleRunCurrent: (request: simApi.RunRequest, delayMs?: number) => void;
  runPendingCurrent: () => Promise<void>;
  setAutoRunCurrent: (enabled: boolean) => void;
  /** M6 — reset the session run-budget counters (e.g. on stage re-entry). */
  resetRunBudget: () => void;
  loadReferenceFromTelemetry: (
    dataset: TelemetryDataset,
    label: string,
  ) => void;
  /** Load and identity-check the Mission-owned adopted reference artifact. */
  syncMissionReference: (
    binding: MissionReferenceBindingIdentity | null,
  ) => Promise<void>;
  clearMissionReference: () => void;
  /**
   * J-GNC-LIVE-LAB.TELEM-REF — import an MCAP archive as the reference
   * trajectory. Fetches the archive's records, validates that channel
   * `/sim/state` is present + payloads match `TelemetrySample`, and on
   * success calls `loadReferenceFromTelemetry` under the hood.
   *
   * On failure the source stays at its previous value (does NOT silently
   * flip to telemetry mode with a broken dataset). The error is stored
   * in `referenceError` for the panel to surface (Rule #13).
   *
   * @param archiveId  Archive identifier from `mcapApi.listArchives`.
   * @param labelOverride  Operator-supplied label (optional). When
   *                       omitted the adapter derives one from the
   *                       archive label + created_at.
   * @throws  `McapNotSimStateError` when the archive does not satisfy
   *          the importer contract (no `/sim/state` topic, malformed
   *          payload, empty stream). The caller in the picker dialog
   *          surfaces this verbatim.
   */
  loadReferenceFromMcap: (
    archiveId: string,
    labelOverride?: string,
  ) => Promise<void>;
  /**
   * J-GNC-LIVE-LAB.TELEM-REF — revert the reference to the live
   * "naked simulated" mode. Clears the imported dataset + the label +
   * any error, and (when watchers are wired) triggers a fresh
   * `runReference()` on the next reference-key tick.
   *
   * Idempotent — calling it twice does no extra work beyond a single
   * `runReference()` schedule.
   */
  resetReferenceToSimNaked: () => Promise<void>;
  wireWatchers: (
    buildCurrentRequest: () => simApi.RunRequest,
    debounceMs?: number,
    prepareCurrentRun?: () => Promise<void>,
  ) => void;
  /** Stop the request watcher when the GNC route unmounts. */
  unwireWatchers: () => void;
  buildReferenceRequest: () => simApi.RunRequest;
  _testCancelPendingDebounce: () => void;
  _testResetWired: () => void;
}

// J-GNC-UI-07 §perf — live-edit responsiveness. A tuning edit schedules the
// run via this debounce; the operator sees NOTHING happen until it elapses,
// so a full second felt like a "strange" dead gap (the Live Lab's whole value
// is "see the trajectory move under your hand"). 300 ms still coalesces a
// continuous slider drag into ONE run (the timer resets on every input and
// only fires ~300 ms after the drag pauses), while cutting ~700 ms of dead
// time before feedback. Safe to lower: a superseding edit aborts the prior
// in-flight run via AbortController (M6) and same-content requests are deduped
// by request fingerprint, so a shorter window never stacks backend 6-DOF runs.
const DEFAULT_DEBOUNCE_MS = 300;
export const GNC_CURRENT_RUN_LIFECYCLE_WINDOW = GNC_CURRENT_RUN_WINDOW_MAX;

const REFERENCE_LABEL_SIM_NAKED = "خط أساس تشخيصي — محاكاة بلا تحكّم";
// J-GNC-REF-LABEL (Rule #15 root-cause) — this sentinel used to be the literal
// em-dash "—". Every consumer guards it with `lab.referenceLabel || t(...)`, and
// "—" is TRUTHY, so all six of those fallbacks were dead code: the legend, the
// navigation-diagnostics header, the end-state card and the operator view model
// each rendered a bare dangling dash instead of their own "No baseline yet"
// copy. `gncLiveLab.refIdle` was translated into both locales and unreachable.
// An empty string is the only sentinel that makes "absent" behave as absent.
const REFERENCE_LABEL_IDLE = "";

/**
 * Canonical identity of the physics/configuration actually sent to `/api/runs`.
 *
 * JSON normalisation intentionally mirrors the wire: optional `undefined`
 * fields disappear and non-finite numbers become `null` before object keys are
 * sorted. Draft-version fields are provenance only; a save/rehydrate that
 * leaves every run input unchanged must not spend another 6-DOF run.
 */
export function currentRunRequestFingerprint(
  request: simApi.RunRequest,
): string {
  const {
    vehicle_draft_version: _vehicleDraftVersion,
    mission_draft_version: _missionDraftVersion,
    ...semanticRequest
  } = request;
  const wireJson = JSON.stringify(semanticRequest);
  if (wireJson === undefined) {
    throw new Error("RunRequest is not JSON-serializable");
  }
  return stableStringify(JSON.parse(wireJson) as unknown);
}

/**
 * Build the "naked flight" RunRequest — Slice 2.
 *
 * The no-control diagnostic baseline MUST represent **the operator's current
 * rocket + current mission, with the GNC stack switched off** — not
 * "the catalog rocket at default vertical launch with no target". The
 * pre-fix Slice 1 implementation forwarded only `cloneSource` + the inert
 * backend chain + `stop_on_ground_impact`, which made the
 * baseline uselessly identical for every wizard configuration:
 *
 *   * the operator's wizard-authored frame / mass / stage edits never
 *     reached the run (server fell back to the catalog preset's
 *     on-disk geometry/mass),
 *   * the operator's launch attitude from Stage 2.3 never reached the
 *     run (server defaulted to vertical 90° from horizontal),
 *   * the operator's launch site + target + launch mode + payload
 *     mass + propulsion override never reached the run.
 *
 * Catastrophic display symptom: every diagnostic baseline plotted as
 * a near-vertical ballistic loft (~2.5 km altitude × ~250 m range)
 * regardless of vehicle type — operators on a Qabthah1 anti-tank
 * missile saw the same "vertical SAM" curve as operators on a
 * sounding rocket. The "live comparison" was uselessly comparing
 * their tuned GNC against an unrelated reference.
 *
 * J-LIVE-LAB.REF-SLICE-2 (2026-06-08) — propagate every
 * trajectory-shaping input from `useVehicleStore` + `useSimulationScenarioStore`
 * into the reference RunRequest, mirroring the same projection
 * `useSimStore.startMockRun()` uses for the live Stage 4 run. The
 * GNC + termination fields stay hardcoded so the reference remains
 * the canonical "no-control passive flight" baseline (Rule #23 —
 * the GNC contract is the only differentiator between this and the
 * `useSimStore` build).
 *
 * **What this propagates** (matches `RunRequest` fields by name):
 *
 *  - `preset` + `vehicle_id` — catalog identity + signed-vehicle pin.
 *    `vehicle_id` is forwarded ONLY when the vehicle record is signed;
 *    unsigned drafts run through the overrides path (Rule #80).
 *  - `geometry_override` + `mass_override` + `stages_override` +
 *    every wizard-authored vehicle edit so the
 *    reference flies the OPERATOR'S rocket, not the catalog default.
 *  - `launch_site` + `launch_pitch_deg` (converted from Stage 2.3
 *    `attitude_deg` via `attitudeDegToElevation`) + `launch_heading_deg` +
 *    `launch_altitude_m` + `launch_latitude_deg` + `launch_mode` —
 *    every Stage 2 launch parameter (Rule #41 quantity handoff:
 *    Stage 2 establishes, the reference run consumes).
 *  - `target_pose` — via the shared `buildTargetPoseForRun` composer
 *    (informational in passthrough; the closed-loop pickup happens in
 *    `useSimStore`'s build, not here).
 *
 * **What this does NOT propagate** (intentional — these are GNC-only
 * knobs that have no effect in an open-loop reference):
 *
 *  - `sensors` / `*_params` / `*_fault` / `seeker_*` / `autothrottle`
 *    / `actuator_override` / `rcs_override` — all GNC tuning,
 *    silenced by the absent-GNC contract.
 *  - `success_*` / `min_terminal_velocity_mps` / `flight_envelope` — acceptance
 *    and reporting gates, not trajectory inputs. `target_radius_m` is deliberately
 *    propagated because it is physical first-contact termination.
 *
 * **What this DOES propagate when `settings` is supplied**
 * (J-GNC-LIVE-LAB.SIM-SETTINGS-GATE — 2026-06-09):
 *
 *  - `dt` / `duration` / `integrator` — the operator's gate choices.
 *    BEFORE this slice these used the server's Pydantic defaults
 *    unconditionally, which silently truncated long-range flights at
 *    the 30 s cap (Fajwa #3) and gave the operator no control (Fajwa
 *    #2). The reference + current run now share the SAME settings so
 *    the two compared curves integrate with identical numerics
 *    (Rule #36 — comparing different-dt curves is misleading). When
 *    `settings` is omitted (legacy / test callers), the server's
 *    Pydantic defaults still apply (Rule #20 bit-exact).
 *
 * @param settings  Optional operator-chosen numerical settings. When
 *                   omitted the run uses server Pydantic defaults.
 * @returns A `RunRequest` ready to POST to `/api/runs`. Server-side
 * Pydantic defaults fill every absent optional field exactly like
 * `useSimStore.startMockRun()` does (Rule #20 bit-exact for the
 * silently-defaulted fields).
 */
function buildReferenceRequestImpl(
  settings?: GncSimSettings,
  designCase?: GncDesignCaseDraft,
): simApi.RunRequest {
  const vehicle = useVehicleStore();
  const mission = useSimulationScenarioStore();
  const gnc = useGncStore();
  const discreteCommands = resolveGncDiscreteCommandsForRun(
    gnc.draft.discreteCommands,
    vehicle.draft,
    gnc.signedAt !== null,
  );

  // J-LIVELAB-SHARED-RUN-CONTEXT (2026-06-12) — mission + vehicle
  // propagation extracted into the shared composer so the gray
  // reference, the cyan live run (`GncFlowView.buildCurrentRequest`),
  // and Stage 4 Verify (`useSimStore.startMockRun`) cannot diverge on
  // launch IC / vehicle overrides / target_pose. The composer is pure;
  // this site only adds open-loop termination + sim-settings overrides
  // that distinguish the reference from the live run.
  const ctx = buildSharedRunContext({
    vehicleDraft: vehicle.draft,
    signedVehicleId: vehicle.signedAt !== null ? vehicle.serverId : null,
    missionDraft: mission.draft,
    catalogVehicleBaseline: vehicle.baseline,
  });

  // ── Assembly ─────────────────────────────────────────────────────────
  // Rule #23 + Rule #26: absent backend ids are the authoritative open-loop
  // contract. The former inert passthrough chain generated the same plant
  // trajectory but needlessly executed four virtual calls on every tick.
  const req: simApi.RunRequest = {
    // Deliberately omit all four backend ids: this selects Simulator::run()
    // instead of constructing a ClosedLoopRunner for an inert chain.
    // Gap E (§14-E of the plan): a naked rocket WILL tumble + fall.
    // Land it instead of integrating to the duration cap so the
    // reference chart ends honestly at impact rather than at a clipped
    // timeout. `strict_physics_check` defaults false (R7.34 sandbox),
    // so open-loop flight on a marginal/unstable rocket runs and warns
    // instead of returning 422.
    stop_on_ground_impact: true,

    // Vehicle identity + overrides + mission propagation + target_pose
    // — every wizard-authored field that must match the live cyan run
    // bit-for-bit (Rule #20 + Rule #23 via the shared composer).
    vehicle_id: ctx.vehicle_id,
    geometry_override: ctx.geometry_override,
    wing_override: ctx.wing_override,
    mass_override: ctx.mass_override,
    stages_override: ctx.stages_override,
    gnc_discrete_commands: discreteCommands,
    stage_mass_semantics: ctx.stage_mass_semantics,
    launch_mode: ctx.launch_mode,
    launch_pitch_deg: ctx.launch_pitch_deg,
    launch_heading_deg: ctx.launch_heading_deg,
    launch_altitude_m: ctx.launch_altitude_m,
    launch_latitude_deg: ctx.launch_latitude_deg,
    // J-GNC-LIVELAB-WIRE-GUARD (2026-06-29) — launch longitude (display-only
    // geodetic anchor) mirrors the cyan run + Stage 4. null ⇒ server omits
    // geodetic_lla (bit-exact). Pre-fix the shared context dropped it.
    launch_longitude_deg: ctx.launch_longitude_deg,
    // GEODETIC_TARGET_ECEF §6 — system/operator Earth-model selector. ECEF is
    // the default; flat_ned is an explicit compatibility choice.
    integration_frame: ctx.integration_frame,
    round_earth_gravity_model:
      (ctx.integration_frame ?? "ecef") === "ecef"
        ? (settings?.roundEarthGravityModel ??
          DEFAULT_ROUND_EARTH_GRAVITY_MODEL)
        : null,
    target_pose: ctx.target_pose,
    target_geodetic: ctx.target_geodetic,
    target_radius_m: ctx.target_radius_m,

    // J-GNC-LIVELAB-PHYSICS-PARITY (2026-06-29) — trajectory-shaping physics
    // cluster (Page 1.7 aero / 1.8 thermal / 2.4 environment / 1.3
    // propulsion) via the shared composer. The naked reference must fly the
    // SAME rocket through the SAME air as the cyan run — only the GNC stack
    // (the 4 backend ids above) differs. Pre-fix the reference dropped this
    // whole cluster, so the gray baseline ignored the operator's wind / CA /
    // ablation / spin / liquid-engine authoring and diverged from Stage 4.
    // Qualification thresholds (g_load_max / geofence / max_q_pa) are deliberately NOT
    // here — a naked baseline must end on ground impact, not abort early.
    enable_high_mach_corrections: ctx.enable_high_mach_corrections,
    high_mach_cone_half_angle_deg: ctx.high_mach_cone_half_angle_deg,
    stabilization_mode: ctx.stabilization_mode,
    initial_spin_rate_rad_s: ctx.initial_spin_rate_rad_s,
    spin_body_diameter_m: ctx.spin_body_diameter_m,
    spin_magnus_coefficient: ctx.spin_magnus_coefficient,
    spin_rolling_damping_coefficient: ctx.spin_rolling_damping_coefficient,
    reference_diameter_m: ctx.reference_diameter_m,
    reference_area_m2: ctx.reference_area_m2,
    ca_angle_policy: ctx.ca_angle_policy,
    ca_multiplier: ctx.ca_multiplier,
    sideslip_angle_policy: ctx.sideslip_angle_policy,
    aero_override: ctx.aero_override,
    aero_table_overrides: ctx.aero_table_overrides,
    aero_damping_units: ctx.aero_damping_units,
    enable_ablation: ctx.enable_ablation,
    ablation_material: ctx.ablation_material,
    tps_thickness_mm: ctx.tps_thickness_mm,
    nose_radius_m: ctx.nose_radius_m,
    wind_profile: ctx.wind_profile,
    surface_temperature_c: ctx.surface_temperature_c,
    surface_pressure_hpa: ctx.surface_pressure_hpa,
    humidity_pct: ctx.humidity_pct,
    // J-ENV-MSIS Phase 5E — the naked reference flies through the SAME
    // climatology column as the cyan run + Stage 4 Verify (Rule #100
    // convergence). Pre-fix the Live Lab silently flew ISA while Stage 4
    // flew the operator's MSIS profile.
    propulsion_override: ctx.propulsion_override,
  };
  if (ctx.atmosphere_profile_id != null) {
    req.atmosphere_profile_id = ctx.atmosphere_profile_id;
  }

  // Optional fields: only set when the operator authored them (null
  // sentinel values would still be sent as keys, polluting the wire).
  if (ctx.preset) req.preset = ctx.preset;
  // J-GNC-LIVELAB-WIRE-GUARD (2026-06-29) — preset provenance enum mirrors
  // the cyan run + Stage 4 (`RunSnapshot.preset_source`, Rule #80). The
  // shared composer derives it; pre-fix both Live-Lab builders dropped it.
  if (ctx.preset_source != null) req.preset_source = ctx.preset_source;

  // J-GNC-LIVE-LAB.SIM-SETTINGS-GATE — operator-chosen numerical
  // settings anchor the reference too (see the function docblock). Only
  // applied when supplied; omitting them keeps the server's Pydantic
  // defaults (Rule #20 bit-exact for legacy / test callers).
  //
  // A confirmed positive duration is operator authority on the gray
  // reference exactly as it is on the cyan current run. Catalog horizons may
  // seed an unconfirmed gate, but request construction never raises the value.
  if (settings) {
    if (Number.isFinite(settings.dtS) && settings.dtS > 0)
      req.dt = settings.dtS;
    if (Number.isFinite(settings.durationS) && settings.durationS > 0)
      req.duration = settings.durationS;
    if (settings.integrator) req.integrator = settings.integrator;
    const effectiveEarthRotation = resolveEarthRotationMode(
      ctx.integration_frame,
      settings.earthRotationMode,
    );
    if (effectiveEarthRotation === "coriolis") {
      req.enable_coriolis_force = true;
      req.enable_centrifugal_force = false;
    } else if (effectiveEarthRotation === "full") {
      req.enable_coriolis_force = true;
      req.enable_centrifugal_force = true;
    }
  }
  return designCase ? applyGncDesignCase(req, designCase) : req;
}

/**
 * M4 — Map a Pydantic `loc` path (e.g. `["navigation_params","ekf_q_diag"]`)
 * to the inspector section ID that owns the offending field, so the UI can
 * auto-open + highlight that section instead of displacing the chart with
 * a generic alert (Rule #13 + #94).
 */
function locToSectionId(loc: string[] | null): string | null {
  if (!loc || loc.length === 0) return null;
  const root = loc[0];
  const _LOC_TO_SECTION: Record<string, string> = {
    navigation_params: "nav",
    guidance_params: "guidance",
    guidance_program: "guidance",
    control_params: "control",
    gain_schedule_enabled: "control",
    allocation_params: "allocation",
    allocation_backend: "allocation",
    discrete_commands: "discrete-commands",
    sensors: "sensors",
    seeker_override: "seeker",
    seeker_los_noise: "seeker",
    actuator_faults: "faults",
    gps_dropout_fault: "faults",
    imu_saturate_fault: "faults",
    imu_bias_fault: "faults",
    baro_bias_fault: "faults",
    radar_jam_fault: "faults",
    plume_impingement_fault: "faults",
    tumble_fault: "faults",
    separation_fault: "faults",
    autothrottle: "guidance",
  };
  return _LOC_TO_SECTION[root] ?? null;
}

/**
 * M6 (J-GNC-LIVE-LAB.RUN-BUDGET) — true when an error is an intentional
 * AbortController cancellation rather than a real run failure. Axios
 * surfaces an aborted request as a `CanceledError` (`code === 'ERR_CANCELED'`),
 * and the underlying fetch/XHR path as a DOMException named `AbortError`.
 * Both are expected when a newer current run supersedes an in-flight one,
 * so the store swallows them instead of clearing the chart + setting a
 * fail-loud error (Rule #36).
 */
function isAbortError(e: unknown): boolean {
  if (e instanceof DOMException && e.name === "AbortError") return true;
  if (typeof e === "object" && e !== null) {
    const code = (e as { code?: unknown }).code;
    const name = (e as { name?: unknown }).name;
    if (code === "ERR_CANCELED") return true;
    if (name === "CanceledError" || name === "AbortError") return true;
  }
  return false;
}

// M5 (J-GNC-LIVE-LAB.RUN-PROGRESS, 2026-06-29) — wall-clock run-progress
// constants. Tick interval drives the visible elapsed counter; the stall
// threshold is the wall-clock point past which the indicator turns amber
// ("taking longer than usual") so the operator can distinguish a healthy
// ~2 s run from a stalled ~30 s one.
//
// WHY wall-clock (not sim-time / phase): the closed-loop WS path runs the
// FULL `run_sim` to completion inside `asyncio.to_thread` BEFORE replaying
// the history frames (app.py:4829) — there are NO live sim-time/phase
// frames during the expensive compute, so streaming could not distinguish
// a fast run from a stalled one either, and a phase that flashes through
// at the end (post-hoc replay) would mislead (Rule #36). A client-side
// wall-clock counter climbs during the blocking `await` (which yields the
// event loop, so `setInterval` keeps firing) — honest, zero result-path
// change, zero regression.
const RUN_TICK_MS = 100;
const STALL_THRESHOLD_MS = 10_000;
// Trajectory-only diagnostic baseline sampling. This changes response
// retention only, never integration dt or physics. Simulator terminal and
// stage-transition samples bypass the rate limiter, so event boundaries remain
// present while a 60 s baseline no longer returns thousands of giant snapshots.
export const REFERENCE_HISTORY_MIN_DT_S = 0.5;

export const useGncLiveComparison = defineStore("gncLiveComparison", () => {
  const liveLabRunGroup = simApi.createRunOperationId("gnc-live-lab");
  // ── Public state ────────────────────────────────────────────────────
  // `shallowRef` for the two datasets — they can carry 10K samples each
  // and the panel only ever swaps them wholesale (Rule #20: deterministic
  // reference, never mutated in place).
  const referenceTrajectory = shallowRef<TelemetryDataset | null>(null);
  const currentTrajectory = shallowRef<TelemetryDataset | null>(null);
  const missionReference = shallowRef<MissionReferenceSeries | null>(null);
  const missionReferenceLoading = ref<boolean>(false);
  const missionReferenceError = shallowRef<Error | null>(null);
  const referenceExportIdentity =
    shallowRef<GncTrajectorySourceIdentity | null>(null);
  const currentExportIdentity = shallowRef<GncTrajectorySourceIdentity | null>(
    null,
  );
  const referenceSource = ref<ReferenceSource>("sim_naked");
  const referenceLabel = ref<string>(REFERENCE_LABEL_IDLE);
  const referenceKey = ref<string>("");
  // M3 — snapshot of referenceKeyDerived at the moment telemetry was
  // loaded. When the operator edits vehicle/mission after loading an
  // MCAP, referenceKeyDerived diverges from this snapshot — that
  // divergence is the signal for the frozen-reference banner.
  const referenceFrozenKey = ref<string>("");
  const runningReference = ref<boolean>(false);
  const runningCurrent = ref<boolean>(false);
  // J-GNC-LIVE-LAB.TELEM-REF — async picker import state. Kept SEPARATE
  // from `runningReference` (which guards the SIMULATOR run path) so a
  // slow MCAP fetch doesn't look like a slow sim — the panel renders a
  // distinct spinner for each.
  const loadingReference = ref<boolean>(false);
  const referenceError = ref<Error | null>(null);
  const currentError = ref<Error | null>(null);
  // M4 — field-level error pointing: when a 422 carries a Pydantic `loc`,
  // we map it to the inspector section + field path so the UI can
  // highlight the offending input instead of displacing the chart with
  // a generic alert (Rule #13 + #94).
  const errorSectionId = ref<string | null>(null);
  const errorFieldPath = ref<string | null>(null);
  // J-GNC-LIVE-LAB.CHARTS — Rule #17 acceptance report from the
  // backend's RunResponse.acceptance (populated when the operator's
  // controller responded to a step command — passthrough runs leave
  // it null). Cleared on every new runCurrent() so a stale grade
  // never sits next to a fresh trajectory (Rule #36).
  const currentAcceptance = shallowRef<simApi.AcceptanceReport | null>(null);
  const currentRunSidecars = shallowRef<GncCurrentRunSidecars | null>(null);
  const referenceRunResponse = shallowRef<simApi.RunResponse | null>(null);
  const currentRunResponse = shallowRef<simApi.RunResponse | null>(null);
  const designCase = useStorage<GncDesignCaseDraft>("jihad.gnc.designCase.v1", {
    ...DEFAULT_GNC_DESIGN_CASE,
    targetPositionNed: [null, null, null],
    windNed: [null, null, null],
  });
  const designCaseActive = computed(() =>
    designCaseHasOverrides(designCase.value),
  );
  const designComparisonMismatch = computed(() => {
    if (!designCaseActive.value) return false;
    const referenceHash =
      referenceRunResponse.value?.run_snapshot?.design_case_hash;
    const currentHash =
      currentRunResponse.value?.run_snapshot?.design_case_hash;
    return Boolean(
      referenceHash && currentHash && referenceHash !== currentHash,
    );
  });
  function setDesignCase(value: GncDesignCaseDraft): void {
    designCase.value = {
      ...value,
      targetPositionNed: [...value.targetPositionNed],
      windNed: [...value.windNed],
    };
    if (
      designCaseHasOverrides(designCase.value) &&
      referenceSource.value === "telemetry"
    ) {
      // A recording is immutable and cannot be made to represent an altered
      // mission geometry. Switch explicitly back to the simulated naked
      // reference so the two compared curves share the design case.
      void resetReferenceToSimNaked();
    }
  }
  function resetDesignCase(): void {
    setDesignCase({
      ...DEFAULT_GNC_DESIGN_CASE,
      targetPositionNed: [null, null, null],
      windNed: [null, null, null],
    });
  }
  function applyDesignCase(request: simApi.RunRequest): simApi.RunRequest {
    return applyGncDesignCase(request, designCase.value);
  }

  // M2 — simSettings + simSettingsConfirmed now persist via useStorage
  // so F5 no longer wipes the operator's gate choice. The gate still
  // shows on a fresh browser (no localStorage key yet), but a reload
  // after confirmation skips it and restores the chosen dt/duration/integrator.
  //
  // J-CAT-SIM-SEED.2 (2026-07-04, J-M130-YAW-FIX follow-up) — key
  // version bumped v1 → v2. The v1 store persisted a `durationS` that
  // silently truncated catalog references whose `sim_policy.end_time_s`
  // exceeded 30 s (Qabthah1 needs 19 s for the pn-biased HIT; the
  // catalog authored 55 s). Any operator whose v1 stored value was
  // shorter than the current catalog's demand (measured live: 5.9 s
  // in the reporting session) received a false "Miss 3130 m / stopped
  // at simulation horizon" verdict — Rule #36 output-provenance
  // violation. Bumping the key forces every browser to start from the
  // new 60 s default; the seed logic below (auto-raise + gate re-open
  // when catalog demands more) then adapts per-rocket.
  const SIM_SETTINGS_KEY = "jihad.gnc.simSettings.v2";
  const SIM_CONFIRMED_KEY = "jihad.gnc.simSettingsConfirmed.v2";
  // J-CAT-SIM-SEED.CLEANUP (2026-07-04) — purge the v1 keys so stale
  // durationS values cannot leak into any code path that still reads
  // them (defence-in-depth against HMR partial-reload or legacy imports).
  try {
    localStorage.removeItem("jihad.gnc.simSettings");
    localStorage.removeItem("jihad.gnc.simSettingsConfirmed");
  } catch {
    /* non-fatal — private browsing mode may throw */
  }
  const simSettings = useStorage<GncSimSettings>(SIM_SETTINGS_KEY, {
    ...DEFAULT_GNC_SIM_SETTINGS,
  });
  const simSettingsConfirmed = useStorage<boolean>(SIM_CONFIRMED_KEY, false);
  // J-GNC-LIVE-LAB.SIM-SETTINGS-GATE (Fajwa #1) — non-blocking advisories
  // from each run's `RunResponse.warnings[]`. Pre-fix these were dropped
  // on the floor; the panel now renders them via `<RunWarningsBanner>`
  // (Rule #13 fail-loud + Rule #23 reuse). shallowRef — replaced
  // wholesale each run, never mutated in place.
  const referenceWarnings = shallowRef<simApi.RunWarning[]>([]);
  const currentWarnings = shallowRef<simApi.RunWarning[]>([]);
  // J-GNC-LIVE-LAB.MANUAL-RUN (2026-06-09) — operator control over
  // whether GNC draft edits immediately spend backend 6-DOF run budget.
  // Auto remains the default so existing Live Lab behavior is preserved.
  const autoRunCurrent = ref<boolean>(true);
  const pendingCurrentRun = ref<boolean>(false);
  const pendingCurrentRequest = shallowRef<simApi.RunRequest | null>(null);
  // M6 (J-GNC-LIVE-LAB.RUN-BUDGET, 2026-06-29) — session run-budget
  // visibility. `currentRunCount` increments at POST time (the moment the
  // backend cost is incurred, NOT at resolve), so the operator sees the
  // true number of heavy 6-DOF runs auto-mode editing spends.
  // `currentRunSuperseded` counts runs displaced by a newer operator intent,
  // whether the old request is aborted by the replacement dispatch or its
  // response arrives during the replacement's debounce window. A non-zero
  // value is the throttle signal that edit pace outran useful backend work
  // (Rule #94 + Rule #13: the cost is no longer invisible).
  const currentRunCount = ref<number>(0);
  const currentRunSuperseded = ref<number>(0);
  // J-GNC-UI-07 — authoritative browser-side operation ledger. This is
  // intentionally a bounded immutable array so timing evidence cannot grow
  // for the lifetime of a Pinia session and consumers never observe a
  // half-mutated row. The operation is the current design-run dispatch only;
  // reference runs and imaginary queue/decode/database phases are excluded.
  const currentRunLifecycleEvents = shallowRef<
    readonly GncCurrentRunLifecycleEvent[]
  >([]);
  let activeCurrentRunLifecycleRequestId: number | null = null;

  function startCurrentRunLifecycle(
    requestId: number,
    startedAtMs: number,
  ): void {
    currentRunLifecycleEvents.value = [
      ...currentRunLifecycleEvents.value,
      {
        operationId: GNC_CURRENT_RUN_OPERATION,
        requestId,
        startedAtMs,
        settledAtMs: null,
        durationMs: null,
        outcome: null,
      },
    ].slice(-GNC_CURRENT_RUN_LIFECYCLE_WINDOW);
    activeCurrentRunLifecycleRequestId = requestId;
  }

  function settleCurrentRunLifecycle(
    requestId: number,
    outcome: GncCurrentRunOutcome,
    settledAtMs: number,
  ): void {
    let settled = false;
    currentRunLifecycleEvents.value = currentRunLifecycleEvents.value.map(
      (event) => {
        if (
          event.requestId !== requestId ||
          event.outcome !== null ||
          event.settledAtMs !== null
        ) {
          return event;
        }
        settled = true;
        const durationMs = Math.max(0, settledAtMs - event.startedAtMs);
        return {
          ...event,
          settledAtMs,
          durationMs,
          outcome,
        };
      },
    );
    if (settled && activeCurrentRunLifecycleRequestId === requestId) {
      activeCurrentRunLifecycleRequestId = null;
    }
  }

  // M5 (J-GNC-LIVE-LAB.RUN-PROGRESS, 2026-06-29) — wall-clock elapsed for
  // the in-flight run(s). `0` when idle. Climbs in real time during the
  // blocking `await simApi.runSim(...)` (the await yields the event loop so
  // the `setInterval` below keeps firing + Vue re-renders reactively). This
  // is the honest signal that distinguishes a 2 s run from a 30 s stall —
  // the pre-fix binary spinner could not (Rule #94 decision-support +
  // Rule #36 no fabricated %).
  const runElapsedMs = ref<number>(0);
  let runTickerHandle: ReturnType<typeof setInterval> | null = null;
  let runStartedAtMs = 0;

  /**
   * Start the wall-clock ticker on the FIRST in-flight run. A concurrent
   * run (reference re-run overlapping a current re-run) is a no-op — the
   * single clock reflects continuous in-flight wall-time, which is the more
   * useful stall signal for a rapid-edit operator (if edits keep
   * superseding and nothing ever completes, the counter keeps climbing).
   */
  function beginRunTiming(): void {
    if (runTickerHandle !== null) return;
    runStartedAtMs = Date.now();
    runElapsedMs.value = 0;
    runTickerHandle = setInterval(() => {
      runElapsedMs.value = Date.now() - runStartedAtMs;
    }, RUN_TICK_MS);
  }

  /**
   * Stop the ticker + reset the counter ONLY when both run flags are idle.
   * Called in each run's `finally`; a superseded older run finds the newer
   * run still `running*` and correctly leaves the clock running.
   */
  function endRunTimingIfIdle(): void {
    if (runningReference.value || runningCurrent.value) return;
    if (runTickerHandle !== null) {
      clearInterval(runTickerHandle);
      runTickerHandle = null;
    }
    runElapsedMs.value = 0;
  }

  /** Seconds form of `runElapsedMs` (panel formats to 1 decimal). */
  const runElapsedSeconds = computed<number>(() => runElapsedMs.value / 1000);

  /**
   * True while a run is in flight AND has exceeded `STALL_THRESHOLD_MS`.
   * The panel turns the indicator amber + appends a "taking longer than
   * usual" hint so the operator can tell a healthy run from a stalled one
   * (Rule #94). Gated on the running flags so it never lingers after a run
   * resolves.
   */
  const runStalled = computed<boolean>(
    () =>
      (runningReference.value || runningCurrent.value) &&
      runElapsedMs.value >= STALL_THRESHOLD_MS,
  );

  // The reference identity is the canonical naked-flight request itself.
  // This catches every vehicle/mission/sim-setting field that can change the
  // gray trajectory, while ignoring autosave timestamps and version-only
  // rehydrates. GNC fields are absent by construction, so tuning the
  // controller never invalidates the fixed naked reference.
  const referenceKeyDerived = computed<string>(() =>
    currentRunRequestFingerprint(
      // design-case changes are mission-geometry changes for BOTH curves.
      // They invalidate the naked reference even though they never mutate the
      // signed mission store.
      buildReferenceRequestImpl(simSettings.value, designCase.value),
    ),
  );

  // M3 — true when the reference is a frozen telemetry recording AND the
  // operator has edited vehicle/mission since loading it. The banner
  // surfaces this so the operator understands why the reference curve
  // isn't moving (Rule #13 fail-loud + Rule #94 operator decision-support).
  const referenceFrozenDiverged = computed<boolean>(
    () =>
      referenceSource.value === "telemetry" &&
      referenceFrozenKey.value !== "" &&
      referenceKeyDerived.value !== referenceFrozenKey.value,
  );

  // J-GNC-REF-MANUAL — true when a naked-sim baseline was generated but the
  // vehicle/mission/sim-settings request has drifted since (the operator edited
  // the design). GNC-only edits intentionally do not affect the naked anchor.
  // The reference is MANUAL: entering the stage no longer draws
  // it, and edits no longer silently re-simulate it. This flag surfaces the
  // "reference out of date — re-generate" badge so the stale baseline is never
  // mistaken for a fresh one (Rule #36 provenance + #94 decision-support).
  const referenceStale = computed<boolean>(
    () =>
      referenceSource.value === "sim_naked" &&
      referenceTrajectory.value !== null &&
      referenceKey.value !== "" &&
      referenceKeyDerived.value !== referenceKey.value,
  );

  /**
   * Persist the operator's gate choice (sanitised) and flip the
   * confirmed flag so the layout reveals the Lab. Idempotent — calling
   * twice just re-stores the (possibly edited) settings.
   */
  function confirmSimSettings(settings: GncSimSettings): void {
    simSettings.value = sanitizeGncSimSettings(settings);
    simSettingsConfirmed.value = true;
    rebuildCurrentRequestFromBuilder();
  }

  /**
   * Re-open the sim-settings gate: flip `simSettingsConfirmed` back to false so
   * the layout re-renders `GncSimSettingsGate` with the previously-confirmed
   * `simSettings` still loaded (the operator revises, then re-confirms).
   * Rule #94 — operator decision-support: every setting stays reachable after
   * the first confirmation, not locked behind a one-time gate.
   */
  function reopenSimSettings(): void {
    simSettingsConfirmed.value = false;
    cancelPendingDebounce();
    pendingCurrentRun.value = false;
    pendingCurrentRequest.value = null;
  }

  /**
   * J-CAT-SIM-SEED (2026-06-11) — pre-fill the gate's sim settings from the
   * Stage-4 sim config. A catalog reference fills that config from the
   * rocket's `sim_policy` (`end_time_s` → durationS, `dt_s` → dtS,
   * `integrator`). Without this the gate showed the generic 30 s default and
   * SILENTLY TRUNCATED any flight longer than 30 s (e.g. Qabthah1's ≈33.6 s)
   * before impact — while the gate copy promises "both trajectories use the
   * same settings".
   *
   * Catalog values are recommendations only. They may pre-fill a fresh,
   * unconfirmed gate, but once the operator confirms a positive duration this
   * function is a no-op regardless of whether the catalog horizon is longer
   * or shorter. This keeps later hydration and cross-tab updates from
   * replacing an explicit request.
   */
  function seedSimSettingsFromConfig(
    config: {
      dt_s?: number | null;
      end_time_s?: number | null;
      integrator?: string | null;
      history_min_dt?: number | null;
    } | null,
  ): void {
    if (!config) return;
    const catalogEndTimeS =
      typeof config.end_time_s === "number" && config.end_time_s > 0
        ? config.end_time_s
        : null;
    if (simSettingsConfirmed.value) return;
    simSettings.value = sanitizeGncSimSettings({
      // Numerical integration belongs to the system/operator. Catalog
      // hydration may seed timestep/horizon, but cannot change this choice.
      integrator: simSettings.value.integrator,
      dtS:
        typeof config.dt_s === "number" && config.dt_s > 0
          ? config.dt_s
          : simSettings.value.dtS,
      durationS:
        catalogEndTimeS !== null
          ? Math.max(catalogEndTimeS, simSettings.value.durationS)
          : simSettings.value.durationS,
      earthRotationMode: simSettings.value.earthRotationMode,
      roundEarthGravityModel: simSettings.value.roundEarthGravityModel,
    } as GncSimSettings);
  }

  // ── Private cancellation state (Rule #73 + M6 run-budget) ───────────
  // Each run gets a monotonic id; on completion we drop the result if a
  // newer run has started. AbortControllers cancel the HTTP request so
  // the backend stops computing stale runs (both reference + current).
  let referenceRunId = 0;
  let currentRunId = 0;
  let referenceImportId = 0;
  let missionReferenceRequestId = 0;
  let debounceTimer: ReturnType<typeof setTimeout> | null = null;
  let watchersWired = false;
  let stopCurrentRequestWatcher: WatchStopHandle | null = null;
  // Semantic request identity state (Rule #73/#99). These survive route
  // unmounts so re-entry can distinguish "same result, same inputs" from an
  // upstream vehicle/mission edit made while the Lab was closed.
  let desiredCurrentRequestKey = "";
  let lastResolvedCurrentRequestKey = "";
  let inFlightCurrentRequestKey = "";
  // M6 (J-GNC-LIVE-LAB.RUN-BUDGET) — AbortControllers for in-flight
  // runs. A newer run aborts the prior one so heavy 6-DOF runs do NOT
  // stack on the server (the pre-fix Rule #73 token dropped only the
  // result; the backend kept computing). Null when no run is in flight.
  let referenceRunAbort: AbortController | null = null;
  let currentRunAbort: AbortController | null = null;
  let activeCurrentDispatchRequest: simApi.RunRequest | null = null;
  // J-GNC-LIVE-LAB.MANUAL-RUN-ON-DEMAND (2026-06-12) — the current-request
  // builder captured by `wireWatchers`. Retained so `runPendingCurrent()` can
  // build a request ON DEMAND in MANUAL mode even when the operator has not
  // edited anything yet (the catalog-projected draft is already runnable —
  // always rebuild the latest full projection on demand). Null until wired.
  let currentRequestBuilder: (() => simApi.RunRequest) | null = null;
  // Rule #70/#81 — optional workflow gate supplied by GncFlowView. It drains
  // the GNC draft's debounced/in-flight server writes before a current run is
  // committed, then runCurrent rebuilds from the live builder. Bare store
  // callers/tests may omit it; production wires it once with the builder.
  let currentRunPreparation: (() => Promise<void>) | null = null;

  /**
   * J-GNC-LIVE-LAB.SIM-SETTINGS-CURRENT-REBUILD (2026-07-01) — simulation
   * settings are part of the run request. Keep this synchronous rebuild so a
   * confirmation immediately refreshes the retained request before the
   * post-flush semantic watcher callback. Without it, a longer duration
   * could leave a stale pending/current request at the old short horizon; the
   * chart then looked like the trajectory was cut in half. Rebuild from the
   * live request builder whenever settings are confirmed so manual and auto
   * modes both carry the same visible settings into `/api/runs`.
   */
  function rebuildCurrentRequestFromBuilder(
    delayMs: number = DEFAULT_DEBOUNCE_MS,
  ): void {
    if (currentRequestBuilder === null) {
      pendingCurrentRun.value = false;
      pendingCurrentRequest.value = null;
      return;
    }
    try {
      queueCurrentRun(currentRequestBuilder(), delayMs);
    } catch (e) {
      invalidateCurrentResultForInputChange();
      currentError.value = e instanceof Error ? e : new Error(String(e));
    }
  }

  /**
   * J-GNC-LIVE-LAB.TEARDOWN-RACE (2026-06-11) — cancel any in-flight run.
   *
   * `runReference`/`runCurrent` only drop their result when a NEWER run has
   * bumped the token (Rule #73). Navigating AWAY (Stage 3 → back) bumps
   * nothing, so an in-flight run resolves AFTER the component unmounts and
   * mutates `referenceTrajectory`/`currentTrajectory`. That reactive write
   * re-renders a component that is mid-teardown — Vue throws "Cannot read
   * properties of null (reading 'parentNode')" and the whole route freezes.
   *
   * Bumping both tokens makes the post-`await` `myId !== xRunId` guard drop
   * the stale result, and clearing the debounce stops a queued current run
   * from firing into the void. Called from `GncFlowView.onBeforeUnmount`.
   */
  function cancelInFlight(): void {
    if (
      currentRunAbort !== null &&
      activeCurrentRunLifecycleRequestId !== null
    ) {
      settleCurrentRunLifecycle(
        activeCurrentRunLifecycleRequestId,
        "cancelled",
        Date.now(),
      );
    }
    referenceRunId++;
    currentRunId++;
    runningReference.value = false;
    runningCurrent.value = false;
    // M5 — stop the elapsed ticker on teardown/cancel. The run's own
    // `finally` won't fire until its (now-orphaned) promise resolves, so
    // clear it here directly to avoid a leaked interval (teardown-race).
    endRunTimingIfIdle();
    // M6 — abort any in-flight HTTP requests so navigating away STOPS
    // the backend 6-DOF runs instead of leaving them computing for the
    // full ≈1-2 min after the operator left the stage.
    if (referenceRunAbort !== null) {
      referenceRunAbort.abort();
      referenceRunAbort = null;
    }
    if (currentRunAbort !== null) {
      currentRunAbort.abort();
      currentRunAbort = null;
    }
    activeCurrentDispatchRequest = null;
    inFlightCurrentRequestKey = "";
    if (debounceTimer) {
      clearTimeout(debounceTimer);
      debounceTimer = null;
    }
    pendingCurrentRun.value = false;
    pendingCurrentRequest.value = null;
  }

  /**
   * M6 — reset the session run-budget counters. Called on stage re-entry
   * so the count reflects the CURRENT visit, not a cumulative all-time
   * total that would alarm needlessly.
   */
  function resetRunBudget(): void {
    currentRunCount.value = 0;
    currentRunSuperseded.value = 0;
    currentRunLifecycleEvents.value = [];
    activeCurrentRunLifecycleRequestId = null;
  }

  /**
   * Run the reference trajectory (native open-loop). Skips entirely when
   * `referenceSource === 'telemetry'` — a real recording is immutable.
   *
   * @param overrideRequest  Optional pre-built RunRequest (test seam).
   *                         Production callers pass nothing; the impl
   *                         calls `buildReferenceRequestImpl()`.
   */
  async function runReference(
    overrideRequest?: simApi.RunRequest,
  ): Promise<void> {
    if (referenceSource.value === "telemetry") return;
    // Reference and current share one server single-flight group. Abort the
    // current transport proactively as well, so its store branch observes an
    // intentional supersession instead of a server-side 499. The latest
    // current request remains pending and is resumed after the reference.
    if (currentRunAbort !== null && runningCurrent.value) {
      currentRunSuperseded.value++;
      if (activeCurrentRunLifecycleRequestId !== null) {
        settleCurrentRunLifecycle(
          activeCurrentRunLifecycleRequestId,
          "superseded",
          Date.now(),
        );
      }
      if (activeCurrentDispatchRequest !== null) {
        pendingCurrentRequest.value = activeCurrentDispatchRequest;
      }
      pendingCurrentRun.value = pendingCurrentRequest.value !== null;
      currentRunAbort.abort();
    }
    // M6 — abort any still-in-flight reference run so multiple passthrough
    // runs don't stack on the server when the operator changes vehicle/
    // mission rapidly (mirrors the currentRunAbort pattern).
    if (referenceRunAbort !== null && runningReference.value) {
      referenceRunAbort.abort();
    }
    const abort = new AbortController();
    referenceRunAbort = abort;
    runningReference.value = true;
    referenceRunResponse.value = null;
    beginRunTiming(); // M5 — start the wall-clock elapsed counter.
    referenceError.value = null;
    errorSectionId.value = null;
    errorFieldPath.value = null;
    const myId = ++referenceRunId;
    // Bind the response to the exact live vehicle/mission/settings projection
    // present at dispatch. A later edit must not let an old response stamp
    // itself with the NEW key and masquerade as fresh (Rule #73).
    const dispatchedReferenceKey = referenceKeyDerived.value;
    try {
      // J-GNC-LIVE-LAB.SIM-SETTINGS-GATE — anchor the reference with the
      // operator's chosen numerical settings so it integrates identically
      // to the current run (Rule #36).
      const baseRequest =
        overrideRequest ??
        buildReferenceRequestImpl(simSettings.value, designCase.value);
      const request: simApi.RunRequest = {
        ...baseRequest,
        history_min_dt: Math.max(
          baseRequest.history_min_dt ?? 0,
          REFERENCE_HISTORY_MIN_DT_S,
        ),
      };
      const response = await simApi.runSim(request, {
        signal: abort.signal,
        operationGroup: liveLabRunGroup,
        responseProfile: "trajectory",
      });
      if (myId !== referenceRunId) return; // newer run started — drop (Rule #73)
      if (
        overrideRequest === undefined &&
        dispatchedReferenceKey !== referenceKeyDerived.value
      ) {
        return; // upstream inputs changed while this reference was computing
      }
      if (
        designCaseActive.value &&
        (!response.run_snapshot?.design_case_hash ||
          response.run_snapshot.flight_workflow_eligible !== false)
      ) {
        throw new Error(
          "Backend returned a GNC design reference without simulation-only provenance",
        );
      }
      referenceTrajectory.value = simApi.mapRunResponse(response);
      referenceRunResponse.value = response;
      referenceExportIdentity.value = {
        source_kind: "simulation",
        preset: response.preset,
        run_snapshot: response.run_snapshot ?? null,
      };
      // Fajwa #1 — surface the backend's non-blocking advisories (e.g.
      // a dt-adequacy or duration-truncation warning) instead of
      // dropping them (Rule #13 fail-loud).
      //
      // J-GNC-LIVE-LAB.NAKED-REF-DIVERGENCE-NOISE (2026-06-12) — EXCEPT the
      // `rule-98-recommended-gnc-divergence` advisory: the naked baseline is
      // native open-loop (all backend ids absent) BY
      // CONSTRUCTION, so it ALWAYS diverges from the catalog's recommended
      // stack (ekf15/three-loop/fins). Surfacing that on the FIXED baseline is
      // tautological noise that confuses the operator (their actual design IS
      // ekf15 — the divergence advisory still fires correctly on the CURRENT
      // run via `currentWarnings`). Drop it from the reference run only; every
      // other reference advisory (dt/duration/physics) is kept (Rule #13).
      referenceWarnings.value = (response.warnings ?? []).filter(
        (w) => w.rule !== "rule-98-recommended-gnc-divergence",
      );
      referenceLabel.value = REFERENCE_LABEL_SIM_NAKED;
      referenceKey.value = dispatchedReferenceKey;
    } catch (e) {
      // M6 — an aborted reference run is intentional supersession, not failure.
      if (isAbortError(e)) return;
      if (myId !== referenceRunId) return;
      // Rule #36 — clear stale advisories alongside the cleared chart.
      referenceWarnings.value = [];
      // Rule #13 + J-GNC-LIVE-LAB.SEEKER-TARGET-BRIDGE (2026-06-08):
      // unpack the FastAPI/Pydantic envelope so the operator sees the
      // ACTUAL backend message ("target_pose must be supplied when
      // seeker_override is set") instead of the generic Axios shell
      // ("Request failed with status code 422"). The shared helper
      // (Rule #23) mirrors `useSimStore.simErrorMessage` so both
      // stores surface 422 detail consistently.
      referenceError.value = formatRunError(e);
      // M4 — extract field-level loc so the UI can point to the offending section.
      const detail = formatRunErrorDetail(e);
      errorSectionId.value = locToSectionId(detail.loc);
      errorFieldPath.value = detail.loc ? detail.loc.join(".") : null;
      // Rule #36 — do NOT keep a stale chart visible while the error
      // ref is set. The panel hides the line; the operator sees the
      // error.
      referenceTrajectory.value = null;
      referenceRunResponse.value = null;
      referenceExportIdentity.value = null;
      referenceLabel.value = REFERENCE_LABEL_IDLE;
    } finally {
      if (myId === referenceRunId) {
        runningReference.value = false;
        if (referenceRunAbort === abort) referenceRunAbort = null;
      }
      endRunTimingIfIdle(); // M5 — stop the counter once both runs idle.
      if (
        myId === referenceRunId &&
        autoRunCurrent.value &&
        pendingCurrentRun.value &&
        pendingCurrentRequest.value !== null &&
        !runningCurrent.value
      ) {
        queueCurrentRun(pendingCurrentRequest.value, DEFAULT_DEBOUNCE_MS);
      }
    }
  }

  async function runCurrent(
    request: simApi.RunRequest,
    options?: GncCurrentRunDispatchOptions,
  ): Promise<void> {
    let dispatchRequest = request;
    if (options === undefined && currentRunPreparation !== null) {
      try {
        await currentRunPreparation();
        // The operator may edit again while the PATCH is in flight. The drain
        // recursively persists that edit; rebuild only AFTER it finishes so
        // the POST body and server record describe the same visible state.
        if (currentRequestBuilder !== null) {
          dispatchRequest = currentRequestBuilder();
          // A run that absorbed a newer queued intent owns it; suppress the
          // older timer so it cannot spend a duplicate backend run later.
          cancelPendingDebounce();
        }
      } catch (e) {
        invalidateCurrentResultForInputChange();
        const detail = e instanceof Error ? e.message : String(e);
        currentError.value = new Error(
          `Run blocked: pending GNC changes could not be saved (${detail}). Retry after the save succeeds.`,
        );
        return;
      }
    }
    const runKey =
      options?.identityKey ?? currentRunRequestFingerprint(dispatchRequest);
    const semanticChange = runKey !== desiredCurrentRequestKey;
    // Every explicit invocation is the newest intent. Debounced watcher calls
    // are guarded by scheduleDesiredCurrentRun before reaching here, so an old
    // timer cannot overwrite a newer key; direct callers can safely supersede
    // an in-flight request (Rule #73).
    desiredCurrentRequestKey = runKey;
    pendingCurrentRequest.value = dispatchRequest;
    pendingCurrentRun.value = true;
    // A manually requested baseline owns the shared server slot. Retain only
    // the newest current intent and let runReference's finally block dispatch
    // it after the baseline settles; never cancel the explicit baseline from an
    // Auto watcher tick.
    if (runningReference.value) {
      return;
    }
    if (semanticChange && runKey !== lastResolvedCurrentRequestKey) {
      currentTrajectory.value = null;
      currentRunResponse.value = null;
      currentExportIdentity.value = null;
      currentAcceptance.value = null;
      currentRunSidecars.value = null;
      currentWarnings.value = [];
      currentError.value = null;
    }
    // M6 — abort any still-in-flight current run so two heavy 6-DOF runs
    // never compute in parallel on the server. The pre-fix Rule #73 token
    // dropped the stale RESULT but the backend kept running for the full
    // ≈1-2 min; a fast operator could stack a dozen. Counting the
    // supersession surfaces the throttle pressure (Rule #94 + #13).
    if (currentRunAbort !== null && runningCurrent.value) {
      currentRunSuperseded.value++;
      if (activeCurrentRunLifecycleRequestId !== null) {
        settleCurrentRunLifecycle(
          activeCurrentRunLifecycleRequestId,
          "superseded",
          Date.now(),
        );
      }
      currentRunAbort.abort();
    }
    const abort = new AbortController();
    currentRunAbort = abort;
    activeCurrentDispatchRequest = dispatchRequest;
    runningCurrent.value = true;
    beginRunTiming(); // M5 — start the wall-clock elapsed counter.
    currentError.value = null;
    errorSectionId.value = null;
    errorFieldPath.value = null;
    // Rule #36 — clear acceptance before the new run lands. A stale
    // grade beside a fresh trajectory would mislead the operator into
    // reading the OLD controller's gain margin alongside a NEW design.
    currentAcceptance.value = null;
    currentRunSidecars.value = null;
    // M6 — count the run at POST time (the backend cost is incurred the
    // moment we fire, regardless of whether the result survives the
    // Rule #73 token). The operator sees the TRUE number of runs spent.
    currentRunCount.value++;
    const myId = ++currentRunId;
    startCurrentRunLifecycle(myId, Date.now());
    inFlightCurrentRequestKey = runKey;
    try {
      const response = options
        ? await options.dispatch(abort.signal, {
            operationGroup: liveLabRunGroup,
            responseProfile: "full",
          })
        : await simApi.runSim(dispatchRequest, {
            signal: abort.signal,
            operationGroup: liveLabRunGroup,
            responseProfile: "full",
          });
      if (myId !== currentRunId) return; // newer run started — drop (Rule #73)
      if (runKey !== desiredCurrentRequestKey) {
        // A newer semantic intent is queued but has not necessarily reached
        // dispatch yet (Auto debounce or Manual mode). This response cannot
        // become visible, but it still consumed a real backend operation.
        // Close the ledger row here; otherwise no later abort owns it and the
        // percentile window retains a permanent pending sample.
        currentRunSuperseded.value++;
        settleCurrentRunLifecycle(myId, "superseded", Date.now());
        return;
      }
      if (
        designCaseActive.value &&
        (!response.run_snapshot?.design_case_hash ||
          response.run_snapshot.flight_workflow_eligible !== false)
      ) {
        throw new Error(
          "Backend returned a GNC design run without simulation-only provenance",
        );
      }
      const referenceDesignHash =
        referenceRunResponse.value?.run_snapshot?.design_case_hash;
      if (
        designCaseActive.value &&
        referenceDesignHash &&
        response.run_snapshot?.design_case_hash !== referenceDesignHash
      ) {
        throw new Error(
          "Reference and current runs used different GNC design-case identities",
        );
      }
      currentTrajectory.value = simApi.mapRunResponse(response);
      currentRunResponse.value = response;
      currentExportIdentity.value = {
        source_kind: "simulation",
        preset: response.preset,
        run_snapshot: response.run_snapshot ?? null,
      };
      // RunResponse.acceptance is null for passthrough/dead-stick runs
      // (the backend skipped the step injection). Forward verbatim — the
      // panel reads `null` as "no metrics this run" and shows the
      // Rule #36 dash sentinel instead of fabricated zeros.
      currentAcceptance.value = response.acceptance ?? null;
      currentRunSidecars.value = {
        gLoad: response.g_load ?? null,
        envelope: response.envelope ?? null,
      };
      // Fajwa #1 — surface the operator's run advisories (Rule #13).
      currentWarnings.value = response.warnings ?? [];
      lastResolvedCurrentRequestKey = runKey;
      pendingCurrentRun.value = false;
      // A resolved HTTP request is not a completed operator run until its
      // provenance is accepted, mapping succeeds, and every visible
      // run-bound sidecar has been applied atomically. Any exception above is
      // a failed lifecycle event, never a completed one.
      settleCurrentRunLifecycle(myId, "completed", Date.now());
    } catch (e) {
      // M6 — an aborted run is an INTENTIONAL supersession, not a failure.
      // Swallow it silently: the newer run already owns the UI, and
      // surfacing "canceled" as a red fail-loud error would mislead the
      // operator into thinking their design 422'd (Rule #36 — only real
      // failures clear the chart + set the error).
      if (isAbortError(e)) {
        settleCurrentRunLifecycle(myId, "cancelled", Date.now());
        return;
      }
      settleCurrentRunLifecycle(myId, "failed", Date.now());
      if (myId !== currentRunId) return;
      if (runKey !== desiredCurrentRequestKey) return;
      // Rule #13 + J-GNC-LIVE-LAB.SEEKER-TARGET-BRIDGE (2026-06-08):
      // unpack the FastAPI/Pydantic envelope (see runReference for the
      // full rationale + the founding incident).
      currentError.value = formatRunError(e);
      // M4 — extract field-level loc so the UI can point to the offending section.
      const detail = formatRunErrorDetail(e);
      errorSectionId.value = locToSectionId(detail.loc);
      errorFieldPath.value = detail.loc ? detail.loc.join(".") : null;
      currentTrajectory.value = null;
      currentRunResponse.value = null;
      currentExportIdentity.value = null;
      currentAcceptance.value = null;
      currentRunSidecars.value = null;
      currentWarnings.value = [];
      // A failed run is not a valid resolved result for this key. Preserve the
      // pending intent and allow a same-key retry instead of deduping it away.
      lastResolvedCurrentRequestKey = "";
    } finally {
      if (myId === currentRunId) {
        runningCurrent.value = false;
        if (inFlightCurrentRequestKey === runKey) {
          inFlightCurrentRequestKey = "";
        }
        // M6 — only the winning run clears the shared controller handle so
        // a late-resolving superseded run can't null out the live one's.
        if (currentRunAbort === abort) {
          currentRunAbort = null;
          activeCurrentDispatchRequest = null;
        }
      }
      endRunTimingIfIdle(); // M5 — stop the counter once both runs idle.
      // Whichever operation (reference or cancelled current) settles last
      // owns the resume. This closes the race where the reference finishes
      // before the aborted current's promise reaches its finally block.
      if (
        autoRunCurrent.value &&
        pendingCurrentRun.value &&
        pendingCurrentRequest.value !== null &&
        !runningReference.value &&
        !runningCurrent.value
      ) {
        queueCurrentRun(pendingCurrentRequest.value, DEFAULT_DEBOUNCE_MS);
      }
    }
  }

  function cancelPendingDebounce(): void {
    if (debounceTimer !== null) {
      clearTimeout(debounceTimer);
      debounceTimer = null;
    }
  }

  /**
   * Debounced trigger for `runCurrent`. Replaces any pending timer so
   * rapid slider drags collapse into a single eventual run.
   */
  function scheduleRunCurrent(
    request: simApi.RunRequest,
    delayMs: number = DEFAULT_DEBOUNCE_MS,
  ): void {
    cancelPendingDebounce();
    debounceTimer = setTimeout(() => {
      debounceTimer = null;
      void runCurrent(request);
    }, delayMs);
  }

  /** Schedule the latest request only while it still represents live intent. */
  function scheduleDesiredCurrentRun(
    requestKey: string,
    delayMs: number,
  ): void {
    cancelPendingDebounce();
    debounceTimer = setTimeout(() => {
      debounceTimer = null;
      const latest = pendingCurrentRequest.value;
      if (
        latest === null ||
        !pendingCurrentRun.value ||
        desiredCurrentRequestKey !== requestKey
      ) {
        return;
      }
      void runCurrent(latest);
    }, delayMs);
  }

  /**
   * Mode-aware entry point for watcher-built current requests. Auto mode
   * schedules the run exactly as before; manual mode stores the latest
   * request and waits for the operator's explicit Run action.
   */
  function queueCurrentRun(
    request: simApi.RunRequest,
    delayMs: number = DEFAULT_DEBOUNCE_MS,
  ): void {
    const requestKey = currentRunRequestFingerprint(request);
    const semanticChange = requestKey !== desiredCurrentRequestKey;
    desiredCurrentRequestKey = requestKey;
    if (semanticChange) {
      // Detach the old result before retaining/scheduling the replacement.
      invalidateCurrentResultForInputChange();
    }
    pendingCurrentRequest.value = request;
    pendingCurrentRun.value =
      requestKey !== lastResolvedCurrentRequestKey ||
      currentTrajectory.value === null;
    if (!pendingCurrentRun.value) {
      cancelPendingDebounce();
      return;
    }

    if (autoRunCurrent.value) {
      // A same-content rehydrate updates the retained envelope but neither
      // restarts the debounce nor duplicates an in-flight run.
      if (
        semanticChange ||
        (debounceTimer === null && inFlightCurrentRequestKey !== requestKey)
      ) {
        scheduleDesiredCurrentRun(requestKey, delayMs);
      }
    } else {
      cancelPendingDebounce();
    }
  }

  /**
   * Shared synchronous invalidation for every operator input identity change.
   * Event handlers call this in the same click stack; queue/watch paths call
   * the same helper as a backstop (Rule #23). A stale cyan curve or benchmark
   * must never survive until the debounce or a later 422.
   */
  function invalidateCurrentResultForInputChange(): void {
    cancelPendingDebounce();
    pendingCurrentRun.value = false;
    pendingCurrentRequest.value = null;
    currentTrajectory.value = null;
    // The response carries operator-facing backend evidence (including the
    // seeker lock report), so it belongs to the exact same request identity as
    // the cyan trajectory. Keeping it after a draft edit would label evidence
    // from the previous request as the latest current run (Rule #73).
    currentRunResponse.value = null;
    currentExportIdentity.value = null;
    currentAcceptance.value = null;
    currentRunSidecars.value = null;
    currentWarnings.value = [];
    currentError.value = null;
  }

  async function runPendingCurrent(): Promise<void> {
    // J-GNC-LIVE-LAB.RUN-CLICK-ATOMICITY — the watcher runs on Vue's queued
    // flush. A checkbox can therefore already display its new state while
    // pendingCurrentRequest still contains the preceding fault payload. The
    // operator's Run click is the authority boundary: always rebuild from the
    // live draft synchronously when a builder is available, then dispatch
    // those exact bytes. Fall back to the pending request only for bare store
    // callers/tests that intentionally did not wire a builder.
    let request = pendingCurrentRequest.value;
    if (currentRequestBuilder !== null) {
      try {
        request = currentRequestBuilder();
        queueCurrentRun(request);
      } catch (e) {
        invalidateCurrentResultForInputChange();
        currentError.value = e instanceof Error ? e : new Error(String(e));
        return;
      }
    }
    if (request === null) return;
    cancelPendingDebounce();
    await runCurrent(request);
  }

  function setAutoRunCurrent(enabled: boolean): void {
    if (autoRunCurrent.value === enabled) return;
    autoRunCurrent.value = enabled;
    if (!enabled) {
      cancelPendingDebounce();
      return;
    }
    const request = pendingCurrentRequest.value;
    if (pendingCurrentRun.value && request !== null) {
      if (
        debounceTimer !== null ||
        inFlightCurrentRequestKey === desiredCurrentRequestKey
      ) {
        return;
      }
      scheduleDesiredCurrentRun(desiredCurrentRequestKey, DEFAULT_DEBOUNCE_MS);
    }
  }

  function restoreDefaultRunMode(): void {
    // Manual is a per-visit operator action, not persisted simulation policy.
    // Route teardown already cancels retained/debounced requests, so restoring
    // the next visit to Auto cannot dispatch bytes from the previous visit.
    autoRunCurrent.value = true;
  }

  /**
   * Swap the reference for a real telemetry recording (slice
   * `J-GNC-LIVE-LAB.TELEM-REF`). After this, the reference is FROZEN —
   * `runReference()` becomes a no-op and the watchers stop triggering
   * re-simulations. The label is rendered verbatim on the chart (Rule
   * #36: the operator must always be able to tell a recorded reference
   * from a simulated one).
   */
  function loadReferenceFromTelemetry(
    dataset: TelemetryDataset,
    label: string,
  ): void {
    referenceImportId += 1;
    referenceRunId += 1;
    referenceRunAbort?.abort();
    referenceRunAbort = null;
    runningReference.value = false;
    referenceTrajectory.value = dataset;
    referenceExportIdentity.value = null;
    referenceSource.value = "telemetry";
    referenceLabel.value = label;
    referenceError.value = null;
    // M3 — capture the vehicle/mission signature at freeze time so we
    // can detect divergence and warn the operator that their edits won't
    // re-simulate the reference (the recording is immutable).
    referenceFrozenKey.value = referenceKeyDerived.value;
    // referenceKey stays at its last value — telemetry recordings are
    // immutable, so the "what could change the reference" signature is
    // moot for this source.
  }

  function clearMissionReference(): void {
    missionReferenceRequestId += 1;
    missionReference.value = null;
    missionReferenceLoading.value = false;
    missionReferenceError.value = null;
  }

  /**
   * Load the exact artifact adopted on Mission Page 2.9 and project only its
   * physically available channels into the plot store. The ordinary
   * `referenceTrajectory` remains the diagnostic sim/telemetry comparison;
   * this is a separate Mission-owned overlay and never changes that source.
   */
  async function syncMissionReference(
    binding: MissionReferenceBindingIdentity | null,
  ): Promise<void> {
    if (binding === null) {
      clearMissionReference();
      return;
    }
    const current = missionReference.value?.identity;
    if (
      current?.generationSha256 === binding.generationSha256 &&
      current.rocketId === binding.rocketId &&
      current.caseId === binding.caseId &&
      current.missionSolveRequestSha256 === binding.missionSolveRequestSha256
    ) {
      return;
    }

    const requestId = ++missionReferenceRequestId;
    missionReference.value = null;
    missionReferenceError.value = null;
    missionReferenceLoading.value = true;
    try {
      const artifact = await fetchGeneratedReferenceTrajectory(
        binding.generationSha256,
      );
      if (requestId !== missionReferenceRequestId) return;
      missionReference.value = buildMissionReferenceSeries(artifact, binding);
    } catch (error) {
      if (requestId !== missionReferenceRequestId) return;
      missionReference.value = null;
      missionReferenceError.value =
        error instanceof Error ? error : new Error(String(error));
    } finally {
      if (requestId === missionReferenceRequestId) {
        missionReferenceLoading.value = false;
      }
    }
  }

  /**
   * J-GNC-LIVE-LAB.TELEM-REF — import an MCAP archive as the reference
   * trajectory. See `GncLiveComparisonHandle.loadReferenceFromMcap` for
   * the contract.
   *
   * Failure mode (Rule #13): on ANY error (network, parse, adapter
   * contract), the source stays at its previous value (does NOT flip
   * to a broken telemetry state). The error is captured in
   * `referenceError` AND re-thrown so the picker can render an inline
   * diagnostic next to the offending archive.
   */
  async function loadReferenceFromMcap(
    archiveId: string,
    labelOverride?: string,
  ): Promise<void> {
    if (loadingReference.value) {
      // Reentrancy guard — the panel disables the picker while busy,
      // but a programmatic caller (or a future "double-click on a row"
      // race) shouldn't be able to stack imports.
      throw new Error("an MCAP reference import is already in flight");
    }
    loadingReference.value = true;
    const myImportId = ++referenceImportId;
    // Clear stale error BEFORE the await so the operator doesn't see
    // last-attempt's red text while the new fetch is mid-flight.
    referenceError.value = null;
    try {
      const [summary, records] = await Promise.all([
        mcapApi.getArchive(archiveId),
        mcapApi.fetchAllRecords(archiveId),
      ]);
      if (myImportId !== referenceImportId) return;
      const { dataset, label } = mcapToTelemetryDataset(records, summary);
      // Hand off to the sync path — keeps a SINGLE place where source
      // flips to "telemetry" + the dataset goes live (Rule #23).
      loadReferenceFromTelemetry(dataset, labelOverride?.trim() || label);
      referenceExportIdentity.value = {
        source_kind: "mcap",
        archive: {
          archive_id: summary.archive_id,
          label: summary.label,
          profile: summary.profile,
          library: summary.library,
          created_at: summary.created_at,
          finalized_at: summary.finalized_at,
        },
      };
    } catch (e) {
      if (myImportId !== referenceImportId) return;
      const err = e instanceof Error ? e : new Error(String(e));
      referenceError.value = err;
      // Re-throw so the picker can show the message inline AND so the
      // McapNotSimStateError type survives for callers that want to
      // branch on it.
      throw err;
    } finally {
      loadingReference.value = false;
    }
  }

  /**
   * J-GNC-LIVE-LAB.TELEM-REF — revert the reference to the live
   * "naked simulated" mode. See `GncLiveComparisonHandle.resetReferenceToSimNaked`.
   */
  async function resetReferenceToSimNaked(): Promise<void> {
    // No-op when already on the naked-sim source.
    if (
      referenceSource.value === "sim_naked" &&
      referenceTrajectory.value !== null
    ) {
      return;
    }
    referenceImportId += 1;
    referenceSource.value = "sim_naked";
    referenceTrajectory.value = null;
    referenceExportIdentity.value = null;
    referenceLabel.value = REFERENCE_LABEL_IDLE;
    referenceError.value = null;
    referenceFrozenKey.value = "";
    // Trigger a fresh sim-naked reference run NOW so the operator sees
    // the chart re-populate immediately (without waiting for the next
    // reference-key change). Errors are captured via runReference's own
    // try/catch — propagating from here would force the picker dialog
    // to handle a sim-runner failure, which is not its job.
    await runReference();
  }

  /**
   * Wire the production request watcher. Idempotent — calling twice refreshes
   * the retained builder without adding another watcher. Kept separate from
   * store setup so tests and non-view callers can drive actions without
   * phantom debounce timers unless they explicitly opt into wiring.
   *
   * @param buildCurrentRequest  Callback the layout provides — it
   *                             reads `useGncStore.draft` + vehicle +
   *                             mission and builds a current RunRequest.
   *                             Kept as a callback so the store stays
   *                             free of GNC-draft assembly knowledge.
   * @param debounceMs           Auto-mode delay before `runCurrent` fires
   *                             after a draft edit. Manual mode still
   *                             records the latest request immediately.
   */
  function wireWatchers(
    buildCurrentRequest: () => simApi.RunRequest,
    debounceMs: number = DEFAULT_DEBOUNCE_MS,
    prepareCurrentRun?: () => Promise<void>,
  ): void {
    if (watchersWired) {
      // Recreate rather than merely swapping the closure: Vue must collect the
      // new builder's reactive dependencies, including any fields the previous
      // projection did not read.
      unwireWatchers();
    }
    currentRequestBuilder = buildCurrentRequest;
    currentRunPreparation = prepareCurrentRun ?? null;
    watchersWired = true;
    // J-GNC-REF-MANUAL — the naked-sim reference is NO LONGER auto-re-run when
    // the vehicle/mission signature changes. It is generated only by the
    // operator's explicit "Generate reference" button (see GncFlowView
    // `runReferenceNow`). `referenceStale` flags the drawn baseline as out of
    // date after an edit so the operator knows to re-generate. Only the
    // current-trajectory watcher below stays live (the cyan "your design" run,
    // itself gated by Auto/Manual mode).
    stopCurrentRequestWatcher = watch(
      () => {
        if (!simSettingsConfirmed.value || currentRequestBuilder === null) {
          return null;
        }
        try {
          const request = currentRequestBuilder();
          return {
            kind: "request" as const,
            request,
            key: currentRunRequestFingerprint(request),
          };
        } catch (e) {
          return {
            kind: "error" as const,
            error: e instanceof Error ? e : new Error(String(e)),
          };
        }
      },
      (snapshot) => {
        if (snapshot === null) {
          cancelPendingDebounce();
          pendingCurrentRun.value = false;
          pendingCurrentRequest.value = null;
          return;
        }
        if (snapshot.kind === "error") {
          // Never let a request built before an invalid mid-edit remain queued.
          cancelPendingDebounce();
          pendingCurrentRun.value = false;
          pendingCurrentRequest.value = null;
          invalidateCurrentResultForInputChange();
          currentError.value = snapshot.error;
          // Invalidate any in-flight response built before this malformed
          // state. Clearing the resolved key ensures that undoing/fixing the
          // edit triggers a fresh run even when it returns to the old values.
          desiredCurrentRequestKey = "";
          lastResolvedCurrentRequestKey = "";
          return;
        }
        // The watch getter executes the real request projection, so Vue tracks
        // every reactive dependency it reads: vehicle, mission, GNC, numerical
        // settings, and future inputs added to the builder. The canonical queue
        // key suppresses same-content rehydrate/autosave noise.
        queueCurrentRun(snapshot.request, debounceMs);
      },
      { immediate: true, flush: "post" },
    );
  }

  function unwireWatchers(): void {
    stopCurrentRequestWatcher?.();
    stopCurrentRequestWatcher = null;
    watchersWired = false;
    currentRequestBuilder = null;
    currentRunPreparation = null;
  }

  // Test seams — kebab-prefixed to mark "internal" intent.
  function _testCancelPendingDebounce(): void {
    cancelPendingDebounce();
  }

  function _testResetWired(): void {
    unwireWatchers();
  }

  return {
    referenceTrajectory,
    currentTrajectory,
    missionReference,
    missionReferenceLoading,
    missionReferenceError,
    referenceExportIdentity,
    currentExportIdentity,
    referenceSource,
    referenceLabel,
    referenceKey,
    runningReference,
    runningCurrent,
    loadingReference,
    referenceError,
    currentError,
    errorSectionId,
    errorFieldPath,
    currentAcceptance,
    currentRunSidecars,
    referenceRunResponse,
    currentRunResponse,
    designCase,
    designCaseActive,
    designComparisonMismatch,
    setDesignCase,
    resetDesignCase,
    applyDesignCase,
    simSettings,
    simSettingsConfirmed,
    referenceWarnings,
    currentWarnings,
    autoRunCurrent,
    restoreDefaultRunMode,
    pendingCurrentRun,
    currentRunCount,
    currentRunSuperseded,
    currentRunLifecycleEvents,
    runElapsedSeconds,
    runStalled,
    confirmSimSettings,
    reopenSimSettings,
    seedSimSettingsFromConfig,
    cancelInFlight,
    resetRunBudget,
    referenceKeyDerived,
    referenceFrozenDiverged,
    referenceStale,
    runReference,
    runCurrent,
    queueCurrentRun,
    invalidateCurrentResultForInputChange,
    scheduleRunCurrent,
    runPendingCurrent,
    setAutoRunCurrent,
    loadReferenceFromTelemetry,
    syncMissionReference,
    clearMissionReference,
    loadReferenceFromMcap,
    resetReferenceToSimNaked,
    wireWatchers,
    unwireWatchers,
    // J-GNC-LIVE-LAB.SIM-SETTINGS-GATE — the public builder applies the
    // operator's confirmed settings so callers (+ tests) that build a
    // reference request see the same dt / duration / integrator the live
    // run uses. With default settings this mirrors the server-owned RK4
    // default (dt=0.01 / integrator=rk4).
    buildReferenceRequest: () =>
      buildReferenceRequestImpl(simSettings.value, designCase.value),
    _testCancelPendingDebounce,
    _testResetWired,
  } satisfies GncLiveComparisonHandle;
});
