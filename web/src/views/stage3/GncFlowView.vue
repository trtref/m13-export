<script setup lang="ts">
/**
 * Stage 3 — GNC Flow View (single-page replacement for the 7-page wizard).
 *
 * Implements `J-GNC-LIVE-LAB.2.A` from `PENDING_PLAN.md::R7.GNC-LIVE-LAB`.
 * Minimal mount-testable shell that:
 *
 *   1. Hosts `<GncLiveComparisonPanel chrome="canvas">` as the
 *      operator-facing flight canvas inside a single-viewport cockpit.
 *   2. Kicks off the reference run on mount.
 *   3. Wires the debounced watchers so any GNC draft edit re-runs the
 *      current trajectory (the engine + cancellation tokens live in
 *      `useGncLiveComparison`).
 *   4. Provides a `buildCurrentRequest()` that bridges the GNC draft
 *      → `RunRequest` — slice 2.A scope: forwards backend ids only.
 *      Per-backend `*_params` wiring lands as each section card ships
 *      in slice 2.B onwards.
 *
 * Shell contract:
 *   - A wrapped command deck owns run state, verdict, KPIs, reference
 *     source and manual/auto execution without forcing one crowded row.
 *   - A compact shortcut strip summons one GNC or analysis category at a
 *     time; Review & Sign remains a distinct persistent command action.
 *   - The summoned category lives in a bounded floating workbench window so
 *     the comparison canvas keeps its full layout while settings are edited.
 *
 * Out of scope (intentional — later cockpit slices):
 *   - Router wiring (the existing /stage/gnc routes keep working — the
 *     flow view is mountable on its own under a feature flag in slice
 *     2.B once the first real card is hosted, and the legacy pages
 *     retire in `J-GNC-LIVE-LAB.RETIRE`).
 *   - Per-backend tuning params in `RunRequest` — gap C (§14-C, MVP
 *     decision = expose raw gains as "Basic" — slice 2.B card scope).
 *
 * @req Rule #1 Rule #23 Rule #36 Rule #38 Rule #94
 */
import {
  computed,
  nextTick,
  onBeforeUnmount,
  onMounted,
  provide,
  ref,
  watch,
} from "vue";
import { onBeforeRouteLeave } from "vue-router";
import { useRoute, useRouter } from "vue-router";
import { onClickOutside, useStorage } from "@vueuse/core";
import {
  Activity,
  AlertTriangle,
  BarChart3,
  CheckCircle2,
  ChevronDown,
  Compass,
  Crosshair,
  Database,
  FlaskConical,
  Gauge,
  GitBranch,
  GripHorizontal,
  Maximize2,
  Minimize2,
  Minus,
  Navigation,
  Play,
  Radar,
  RotateCcw,
  Satellite,
  Settings2,
  ShieldCheck,
  SlidersHorizontal,
  TrendingUp,
  Workflow,
  X,
} from "lucide-vue-next";

import GncAccelSaturationCard from "@/components/gnc/GncAccelSaturationCard.vue";
import GncAllocationCard from "@/components/gnc/GncAllocationCard.vue";
import GncControlCard from "@/components/gnc/GncControlCard.vue";
import GncDiscreteCommandsCard from "@/components/gnc/GncDiscreteCommandsCard.vue";
import GncDesignEnvelopePanel from "@/components/gnc/GncDesignEnvelopePanel.vue";
import GncFaultInjectionPanel from "@/components/gnc/GncFaultInjectionPanel.vue";
import GncFlightParamsCard from "@/components/gnc/GncFlightParamsCard.vue";
import GncGuidanceCard from "@/components/gnc/GncGuidanceCard.vue";
// J-FRG (Fused Reserve GNC) — the GNC execution-mode picker (separated |
// fused-reserve). Phase A mounts it atop the guidance section (it governs the
// guidance + control loops); Phase F promotes it to its own tool section.
import GncModeCard from "@/components/gnc/GncModeCard.vue";
// J-FRG (Rule #113) — read-only display of the catalog fused-reserve gain
// schedule (per-phase three-loop gains + q-division form + K(q̄) preview).
// Renders only when gnc_mode = fused-reserve (co-located with GncModeCard).
import FrgGainScheduleCard from "@/components/gnc/FrgGainScheduleCard.vue";
import GncGuidanceAnalysisPanel from "@/components/gnc/GncGuidanceAnalysisPanel.vue";
import GncLiveComparisonPanel from "@/components/gnc/GncLiveComparisonPanel.vue";
import GncNavigationCard from "@/components/gnc/GncNavigationCard.vue";
import GncMonteCarloPanel from "@/components/gnc/GncMonteCarloPanel.vue";
import GncExecutionMonitor from "@/components/gnc/GncExecutionMonitor.vue";
import GncOperatorStatusBar from "@/components/gnc/GncOperatorStatusBar.vue";
import GncSensitivityCard from "@/components/gnc/GncSensitivityCard.vue";
import GncStabilityMarginsCard from "@/components/gnc/GncStabilityMarginsCard.vue";
import GncReviewCard from "@/components/gnc/GncReviewCard.vue";
import GncSeekerCard from "@/components/gnc/GncSeekerCard.vue";
import GncSensorsCard from "@/components/gnc/GncSensorsCard.vue";
import GncSimSettingsGate from "@/components/gnc/GncSimSettingsGate.vue";
import GncWorkModeNav from "@/components/gnc/GncWorkModeNav.vue";
import McapReferencePicker from "@/components/gnc/McapReferencePicker.vue";
import ScenarioModeBanner from "@/components/wizard/ScenarioModeBanner.vue";
import * as simApi from "@/api/sim";
import { fetchGeneratedReferenceTrajectory } from "@/api/referenceTrajectory";
import {
  fetchGncTemplates,
  type GncValidationContext,
  type TemplateInfo,
} from "@/api/gnc";
import { fetchRecommendedGnc } from "@/api/rockets";
import { resolveLineagePresetId } from "@/composers/lineage";
import { finServoModelToActuatorOverride } from "@/composers/finServoModel";
import {
  assertAllocationPlantRealizable,
  buildRcsOverrideForRun,
} from "@/composers/rcsOverride";
import {
  buildMissionGuidanceReferencePatch,
  missionGuidanceReferencePatchIsApplied,
} from "@/composers/missionGuidanceReference";
import { buildTargetPoseForRun } from "@/composers/buildTargetPoseForRun";
import { buildSharedRunContext } from "@/composers/buildSharedRunContext";
import {
  gncDiscreteCommandsAreUninitialized,
  initializeGncDiscreteCommands,
  resolveGncDiscreteCommandsForRun,
} from "@/composers/gncDiscreteCommands";
import { buildNavigationParams } from "@/composers/navigationParams";
import {
  applyGncModeAuthority,
  buildFrgRuntimeParams,
} from "@/composers/frgRuntimeParams";
import type { MissionReferenceBindingIdentity } from "@/composers/missionReferenceSeries";
import { parseGuidanceReferenceRuntimeAcceptance } from "@/composers/referenceRuntimeAcceptance";
import { sanitizeControlParamsPassthrough } from "@/composers/controlParamsPassthrough";
import {
  assertGuidanceRunnable,
  guidanceRunIssues,
  guidancePhaseToWire,
  perPhaseToProgram,
} from "@/composers/guidanceProgram";
import { useGncOperatorViewModel } from "@/composables/useGncOperatorViewModel";
import { useGncExecutionTiming } from "@/composables/useGncExecutionTiming";
import { deriveGncExecutionMonitor } from "@/lib/gncExecutionMonitor";
import {
  GUIDANCE_TIMELINE_KEY,
  useGuidanceTimeline,
} from "@/composables/useGuidanceTimeline";
import { t, useI18n, useLocale } from "@/i18n/useI18n";
import { pluralKey } from "@/i18n/plural";
import {
  useGncLiveComparison,
  type GncSimSettings,
} from "@/stores/useGncLiveComparison";
import { useGncStore } from "@/stores/useGncStore";
import { useGainScheduleStore } from "@/stores/useGainScheduleStore";
import { useSimulationScenarioStore } from "@/stores/useSimulationScenarioStore";
import { useScenarioStore } from "@/stores/useScenarioStore";
import { useSimStore } from "@/stores/useSimStore";
import { useVehicleStore } from "@/stores/useVehicleStore";
import { useParametersStore } from "@/stores/useParametersStore";
import {
  SCHEDULER_RATE_IDS,
  SchedulerRateContractError,
  schedulerCompatibleDtS,
  schedulerRatesFromParameterStore,
} from "@/lib/schedulerRates";
import type { GncFlightPackageQualification, GuidancePhase } from "@/types/gnc";
import { GNC_WORK_MODES } from "@/types/gncOperatorInterface";
import type {
  GncAxisId,
  GncTimingDomain,
  GncTimingTrigger,
  GncWorkMode,
} from "@/types/gncOperatorInterface";
import { DEFAULT_INTEGRATION_FRAME } from "@/types/simulationScenario";
import {
  DEFAULT_ROUND_EARTH_GRAVITY_MODEL,
  resolveEarthRotationMode,
  type RunConfigSpec,
} from "@/types/sim";

const lab = useGncLiveComparison();
const gnc = useGncStore();

function finiteNumbers(values: Iterable<unknown>): number[] {
  return Array.from(values).filter(
    (value): value is number =>
      typeof value === "number" && Number.isFinite(value),
  );
}

function minMax(values: Iterable<unknown>, label: string): [number, number] {
  const nums = finiteNumbers(values);
  if (nums.length === 0) {
    throw new Error(`Cannot qualify GNC: latest run has no finite ${label}.`);
  }
  return [Math.min(...nums), Math.max(...nums)];
}

function speedMps(sample: simApi.SnapshotOut): number {
  const [n, e, d] = sample.vel_ned;
  return Math.hypot(n, e, d);
}

function horizontalRangeM(sample: simApi.SnapshotOut): number {
  const [n, e] = sample.pos_ned;
  return Math.hypot(n, e);
}

function launchModeFromRun(
  response: simApi.RunResponse,
): "ground" | "air" | "sea" {
  const mode = response.run_snapshot?.operator_choices?.launch_mode;
  return mode === "air" || mode === "sea" ? mode : "ground";
}

async function prepareFlightPackageQualification(): Promise<void> {
  const response = lab.currentRunResponse;
  if (response === null) {
    throw new Error(
      "Cannot sign GNC for FlightGncPackage: run the current closed-loop " +
        "GNC simulation first so qualification can be derived from evidence.",
    );
  }
  if (response.envelope?.violated) {
    throw new Error(
      `Cannot sign GNC: latest run violates the configured envelope ` +
        `(${response.envelope.violation_reason || "unknown"}).`,
    );
  }
  if (response.g_load?.violated) {
    throw new Error(
      "Cannot sign GNC: latest run violates the configured g-load envelope.",
    );
  }
  const history = response.history;
  if (history.length < 2) {
    throw new Error(
      "Cannot sign GNC: latest run has insufficient telemetry history.",
    );
  }

  const [altMin, altMax] = minMax(
    history.map((sample) => sample.altitude),
    "altitude samples",
  );
  const [speedMin, speedMax] = minMax(
    history.map((sample) => speedMps(sample)),
    "speed samples",
  );
  const [machMin, machMax] = minMax(
    history.map((sample) => sample.mach),
    "Mach samples",
  );
  const [qbarMin, qbarMax] = minMax(
    history.map((sample) => sample.dynamic_pressure),
    "dynamic-pressure samples",
  );
  const [massMin, massMax] = minMax(
    history.map((sample) => sample.mass),
    "mass samples",
  );
  const [, rangeMax] = minMax(
    history.map((sample) => horizontalRangeM(sample)),
    "range samples",
  );

  const qualification: GncFlightPackageQualification = {
    qualified_envelope: {
      altitude_m_min: altMin,
      altitude_m_max: altMax,
      speed_m_s_min: speedMin,
      speed_m_s_max: speedMax,
      mach_min: machMin,
      mach_max: machMax,
      qbar_pa_min: qbarMin,
      qbar_pa_max: qbarMax,
      mass_kg_min: massMin,
      mass_kg_max: massMax,
      max_target_range_m: Math.max(1, rangeMax),
      max_waypoints: Math.max(0, gnc.draft.guidance?.program?.length ?? 0),
      allowed_launch_modes: [launchModeFromRun(response)],
    },
    derived_runtime_models: [],
  };

  gnc.update({ flightPackageQualification: qualification });
  const saved = await gnc.flush();
  if (!saved) {
    throw new Error(
      "Cannot sign GNC: derived qualification context could not be saved " +
        "to the server before signing.",
    );
  }
}

// J-FRG — when fused-reserve is active, guidance/control/allocation are inert.
const isFusedReserve = computed(
  () => (gnc.draft.gncMode ?? "separated") === "fused-reserve",
);

// Seeker evidence is bound to the exact seeker draft used by the backend run.
// Some seeker fields become wire-effective only after a target is available,
// so request-projection equality alone cannot safely retain an older lock
// report. Clear the whole current-result identity in the same mutation stack;
// the post-flush request watcher then queues the replacement when runnable.
watch(
  () => gnc.draft.seeker,
  () => lab.invalidateCurrentResultForInputChange(),
  { deep: true, flush: "sync" },
);
const gainSchedule = useGainScheduleStore();
const guidanceRunIssue = computed(() =>
  isFusedReserve.value
    ? null
    : (guidanceRunIssues(gnc.draft.guidance)[0] ?? null),
);
const runtimeDispatchValidationIssue = computed(() => {
  if (isFusedReserve.value) return null;
  return (
    gnc.lastValidation?.errors.find(
      (issue) =>
        issue.type === "dispatch_drift.guidance_control_domain_incompatible" ||
        issue.type ===
          "dispatch_drift.controller_guidance_contract_unavailable" ||
        issue.type === "dispatch_drift.control_backend_not_runnable",
    )?.msg ?? null
  );
});
const runtimeDispatchRunBlock = computed<string | null>(() => {
  if (isFusedReserve.value) return null;
  if (runtimeDispatchValidationIssue.value !== null) {
    return runtimeDispatchValidationIssue.value;
  }
  if (gnc.validationError) {
    return `Compatibility validation unavailable: ${gnc.validationError}`;
  }
  if (
    gnc.validating ||
    gnc.lastValidation === null ||
    gnc.lastValidation === undefined
  ) {
    return "Validating guidance/controller command-domain compatibility…";
  }
  return null;
});
const guidanceReachabilityWarnings = computed(() =>
  (gnc.lastValidation?.warnings ?? []).filter((issue) =>
    issue.type.startsWith("reachability.guidance_phase_"),
  ),
);
const primaryGuidanceReachabilityWarning = computed<string | null>(
  () => guidanceReachabilityWarnings.value[0]?.msg ?? null,
);

/**
 * Supply the validator with the freshest admissible flight horizon. A current
 * closed-loop run is exact for the active draft; an adopted mission reference
 * is the next strongest source. The naked no-control diagnostic is excluded:
 * guidance/control authority can extend flight duration, so its impact time is
 * not an upper bound on closed-loop phase reachability. Editing the active
 * draft clears currentTrajectory, so stale evidence cannot validate a changed
 * program.
 */
const guidanceValidationContext = computed<GncValidationContext | null>(() => {
  const currentFlightEndS = lab.currentTrajectory?.meta.flight_time_s;
  if (
    typeof currentFlightEndS === "number" &&
    Number.isFinite(currentFlightEndS) &&
    currentFlightEndS > 0
  ) {
    return {
      expectedFlightEndS: currentFlightEndS,
      expectedFlightEndSource: "latest current-run result",
      expectedFlightEndBasis: "closed_loop_current",
    };
  }

  const missionPath = lab.missionReference?.path;
  const missionFlightEndS = missionPath?.[missionPath.length - 1]?.timeS;
  if (
    typeof missionFlightEndS === "number" &&
    Number.isFinite(missionFlightEndS) &&
    missionFlightEndS > 0
  ) {
    return {
      expectedFlightEndS: missionFlightEndS,
      expectedFlightEndSource: "adopted mission reference",
      expectedFlightEndBasis: "mission_reference",
    };
  }
  return null;
});

watch(
  guidanceValidationContext,
  (context) => gnc.setValidationContext(context),
  { immediate: true },
);

// GUIDANCE_ANALYSIS_COLOCATION_PLAN (Rule #106) — one shared timeline
// resolution + segment selection for every section consumer.
provide(
  GUIDANCE_TIMELINE_KEY,
  useGuidanceTimeline(
    computed(() => gnc.draft.guidance?.program),
    computed(() => lab.currentTrajectory),
  ),
);
const vehicle = useVehicleStore();
const mission = useSimulationScenarioStore();
const scenarioStore = useScenarioStore();
const sim = useSimStore();
const params = useParametersStore();
const schedulerDtAdjustedFromS = ref<number | null>(null);
const schedulerContractError = ref<string | null>(null);

function resolveSignedSchedulerRates(): simApi.SchedulerRatesRequest {
  return schedulerRatesFromParameterStore(params.get);
}

/**
 * The multirate runner can execute a cadence only when every loop lands on an
 * integration tick. Refine an incompatible dt to the nearest faster LCM tick,
 * reopen the settings gate, and disclose the adjustment before any run.
 */
function reconcileSchedulerRatesWithSimDt(): boolean {
  if (!params.loaded) return false;
  try {
    const rates = resolveSignedSchedulerRates();
    schedulerContractError.value = null;
    const requestedDtS = lab.simSettings.dtS;
    const compatibleDtS = schedulerCompatibleDtS(requestedDtS, rates);
    if (Math.abs(compatibleDtS - requestedDtS) <= 1e-15) return true;
    schedulerDtAdjustedFromS.value = requestedDtS;
    lab.simSettings.dtS = compatibleDtS;
    lab.reopenSimSettings();
    return true;
  } catch (error) {
    const detail =
      error instanceof SchedulerRateContractError
        ? error.issues.join("; ")
        : String(error);
    schedulerContractError.value = detail;
    lab.currentError = new Error(
      `Signed scheduler ParameterStore contract is unavailable: ${detail}`,
    );
    return false;
  }
}

watch(
  () => [
    params.loaded,
    params.get(SCHEDULER_RATE_IDS.nav_rate_hz)?.value,
    params.get(SCHEDULER_RATE_IDS.guidance_rate_hz)?.value,
    params.get(SCHEDULER_RATE_IDS.control_rate_hz)?.value,
    params.get(SCHEDULER_RATE_IDS.telemetry_rate_hz)?.value,
    params.get(SCHEDULER_RATE_IDS.health_rate_hz)?.value,
  ],
  () => {
    if (params.loaded) reconcileSchedulerRatesWithSimDt();
  },
  { flush: "sync" },
);
const router = useRouter();
const route = useRoute();
const designEnvelopeOpen = ref(false);

const adoptedMissionReferenceBinding =
  computed<MissionReferenceBindingIdentity | null>(() => {
    const trajectory = mission.draft.trajectory;
    if (!trajectory || typeof trajectory !== "object") return null;
    const fields = trajectory as Record<string, unknown>;
    const generationSha256 = fields.activeGncReferenceHash;
    const caseId = fields.activeGncReferenceCaseId;
    const missionSolveRequestSha256 = fields.activeGncReferenceMissionSha256;
    const rawRuntimeAcceptance = fields.activeGncReferenceRuntimeAcceptance;
    const runtimeAcceptance =
      rawRuntimeAcceptance === undefined || rawRuntimeAcceptance === null
        ? undefined
        : parseGuidanceReferenceRuntimeAcceptance(rawRuntimeAcceptance);
    const rocketId = resolveLineagePresetId(vehicle.draft);
    if (
      typeof generationSha256 !== "string" ||
      typeof caseId !== "string" ||
      typeof missionSolveRequestSha256 !== "string" ||
      runtimeAcceptance === null ||
      !rocketId
    ) {
      return null;
    }
    return {
      generationSha256,
      rocketId,
      caseId,
      missionSolveRequestSha256,
      runtimeAcceptance,
    };
  });

let adoptedMissionReferenceRequestId = 0;
watch(
  adoptedMissionReferenceBinding,
  async (binding) => {
    const requestId = ++adoptedMissionReferenceRequestId;
    await lab.syncMissionReference(binding);
    if (binding === null || requestId !== adoptedMissionReferenceRequestId) {
      return;
    }
    try {
      // Share the same authoritative create/flush/rehydrate operation used by
      // onMounted. Starting a second initialization here can finish after the
      // package projection and overwrite it with older server bytes.
      const runSourceReady = await ensureRunSourceReady();
      if (!runSourceReady) {
        throw new Error(
          "Could not refresh the GNC run source before binding the Mission reference",
        );
      }
      if (requestId !== adoptedMissionReferenceRequestId) return;
      const artifact = await fetchGeneratedReferenceTrajectory(
        binding.generationSha256,
      );
      if (requestId !== adoptedMissionReferenceRequestId) return;
      const patch = buildMissionGuidanceReferencePatch(
        artifact,
        binding,
        gnc.draft.guidance,
        gnc.draft.frgParams,
      );
      if (gnc.signedAt !== null || gnc.authoringLocked) {
        if (gnc.signedAt !== null) {
          if (
            gnc.draft.guidanceReferencePackage?.artifactSha256 !==
            binding.generationSha256
          ) {
            throw new Error(
              "The signed GNC artifact does not contain the Mission-adopted reference package",
            );
          }
          return;
        }
        if (!missionGuidanceReferencePatchIsApplied(gnc.draft, patch)) {
          gnc.hydrateLockedMissionReference(patch);
        }
        if (
          gnc.draft.guidanceReferencePackage?.artifactSha256 !==
          binding.generationSha256
        ) {
          throw new Error(
            "The locked GNC artifact does not contain the Mission-adopted reference package",
          );
        }
        return;
      }
      // This is mission-authority hydration, not an operator edit. It must
      // happen before the first Live-Lab run even when the Guidance inspector
      // is collapsed or rendered inert by fused-reserve mode.
      if (!missionGuidanceReferencePatchIsApplied(gnc.draft, patch)) {
        gnc.update(patch);
      }
    } catch (error) {
      if (requestId !== adoptedMissionReferenceRequestId) return;
      lab.missionReferenceError =
        error instanceof Error ? error : new Error(String(error));
    }
  },
  { immediate: true },
);

async function openCurrentDesignInCinema(): Promise<void> {
  const run = lab.currentRunResponse;
  if (!run || !lab.designCaseActive) return;
  const site = mission.draft.launchSite;
  sim.loadFromResponseFile(
    run,
    lab.designCase.label,
    {
      lat_deg: site?.lat_deg ?? 0,
      lon_deg: site?.lon_deg ?? 0,
      alt_m: site?.alt_m ?? 0,
    },
    {
      source: "current",
      id: vehicle.serverId,
      label: t("gncLiveLab.designEnvelope.currentReplayVehicle"),
      identityMatch: true,
      axisConvention: "ned-frd",
      draft: vehicle.draft,
    },
    "gnc-design",
  );
  await router.push({ name: "stage.simulate.cinema" });
}

function openFlightExecution(): void {
  void router.push({ name: "stage.execution" });
}

async function onDesignEnvelopeApplied(): Promise<void> {
  designEnvelopeOpen.value = false;
  const restoreAutoRun = lab.autoRunCurrent;
  if (restoreAutoRun) lab.setAutoRunCurrent(false);
  try {
    await nextTick();
    // The button promises an observable result, not merely a stored override.
    // Locked catalog analysis already runs both curves in its authoritative
    // branch. Editable mode runs the naked reference, then the current design
    // explicitly so Manual mode cannot leave the old chart on screen.
    await runReferenceNow();
    if (!isWizardLocked.value) {
      await lab.runCurrent(buildCurrentRequest());
    }
  } finally {
    // Suppress the watcher's normal debounce while the explicit pair is in
    // flight, then restore the operator's preference without spending a
    // duplicate current run.
    if (restoreAutoRun) lab.setAutoRunCurrent(true);
  }
}
const { dir: localeDirection } = useI18n();
// Countable chips read a `{zero,one,two,few,many,other}` sub-key rather than a
// flat string, so "1 run" is not rendered as "1 runs" (and Arabic gets its six
// CLDR forms instead of one).
const activeLocale = useLocale();
// J-CAT-SIM-SEED — seed the live-lab sim settings from the Stage-4 sim config
// (a catalog reference fills it from `sim_policy`: end_time_s=55 → durationS,
// etc.) SYNCHRONOUSLY in setup. This MUST run before the GncSimSettingsGate
// child sets up, because that gate copies `props.initial.durationS` into a
// local ref ONCE and never watches it — an onMounted seed (parent onMounted
// fires AFTER child setup) was too late, so a fresh reload showed the generic
// 30 s default instead of the catalog's value.
//
// J-CAT-SIM-SEED.2 (2026-07-04, J-M130-YAW-FIX follow-up) — a rocket switch
// mid-session (operator selects a different catalog without reloading) also
// needs to re-seed so the horizon reflects the NEW catalog's authored
// `sim_policy.end_time_s`. The bare setup-time call fired ONCE and then
// stayed silent when `sim.draft.config` changed (F103-class silent-truncation
// on rocket switch). Wrap it in a `watch` with `immediate: true` on the 3
// catalog-driven scalar fields (end_time_s / dt_s / integrator) so both the
// first mount AND any subsequent rocket switch re-invoke the seed. Watching
// scalar tuples (not the parent object) keeps the watcher cheap + avoids deep
// reactivity overhead.
watch(
  () => [
    sim.draft.config?.end_time_s,
    sim.draft.config?.dt_s,
    sim.draft.config?.integrator,
  ],
  () => lab.seedSimSettingsFromConfig(sim.draft.config),
  { immediate: true },
);
const {
  apogeeText,
  missText,
  missLabel,
  viewModel: operatorViewModel,
} = useGncOperatorViewModel();
const SIGNED_VEHICLE_PROVENANCE_FAILURE =
  "signed vehicle provenance verification failed";
const requiresSignedVehicleReview = computed(
  () =>
    operatorViewModel.value.dataState === "error" &&
    operatorViewModel.value.decision.firstCause.trim().toLowerCase() ===
      SIGNED_VEHICLE_PROVENANCE_FAILURE,
);

function reviewSignedVehicle(): void {
  void router.push({ name: "stage.vehicle.review" });
}

// J-GNC-UI-05 §5.11 — execution/service timing drill-down. The collector
// reads the store-owned per-dispatch lifecycle ledger (start + settlement +
// outcome); the derivation groups it by domain and shows «unavailable» +
// reason where no source exists (never a fabricated number — Rule #36).
// Opened by the Timing axis and auto-opened on a run stall.
const executionTiming = useGncExecutionTiming({
  currentRunLifecycleEvents: () => lab.currentRunLifecycleEvents,
});
const executionMonitorOpen = ref(false);
const executionMonitorSection = ref<HTMLElement | null>(null);
// J-GNC-UI-06 — focus management for the drill-down (WCAG 2.4.3). Remember the
// element to restore focus to on close; move focus into the region when it
// opens (whether by the Timing axis click or auto-opened on a stall).
let executionMonitorReturnFocus: HTMLElement | null = null;
function openExecutionMonitor(): void {
  if (executionMonitorOpen.value) return;
  executionMonitorReturnFocus =
    (document.activeElement as HTMLElement | null) ?? null;
  executionMonitorOpen.value = true;
}
function closeExecutionMonitor(): void {
  if (!executionMonitorOpen.value) return;
  executionMonitorOpen.value = false;
  const target = executionMonitorReturnFocus;
  executionMonitorReturnFocus = null;
  void nextTick(() => target?.focus?.());
}
watch(executionMonitorOpen, (open) => {
  if (open) void nextTick(() => executionMonitorSection.value?.focus());
});
const EXECUTION_UNAVAILABLE_REASONS: Readonly<Record<GncTimingDomain, string>> =
  {
    host_simulation_service: t("gncLiveLab.executionMonitor.noRun"),
    telemetry_transport: t("gncLiveLab.executionMonitor.noLiveStream"),
    browser_render: t("gncLiveLab.executionMonitor.notInstrumented"),
    flight_target_wcet: t("gncLiveLab.executionMonitor.noTargetEvidence"),
  };
const executionMonitorTrigger = computed<GncTimingTrigger>(() => {
  if (lab.runStalled) return "stall";
  if (operatorViewModel.value.dataState === "stale") return "stale";
  if (operatorViewModel.value.dataState === "superseded") return "timeout";
  return "manual";
});
const executionMonitorModel = computed(() =>
  deriveGncExecutionMonitor({
    trigger: executionMonitorTrigger.value,
    facts: executionTiming.hostFacts.value,
    unavailableReasons: EXECUTION_UNAVAILABLE_REASONS,
  }),
);
// §5.11 opens on stall/stale/timeout — auto-open the drill-down on a stall.
watch(
  () => lab.runStalled,
  (stalled) => {
    if (stalled) openExecutionMonitor();
  },
);
// J-GNC-NAV-COLLAPSE — the work mode is the page's one primary axis, so it is
// route state, not component state. With it in the URL the stage stepper and
// the mode tabs read as a single location, and a diagnosis is shareable.
function routeWorkMode(): GncWorkMode | null {
  const raw = route.params.mode;
  const value = Array.isArray(raw) ? raw[0] : raw;
  return value && (GNC_WORK_MODES as readonly string[]).includes(value)
    ? (value as GncWorkMode)
    : null;
}

const activeWorkMode = ref<GncWorkMode>(
  routeWorkMode() ?? operatorViewModel.value.defaultWorkMode,
);
type GncPrimaryEvidenceOwner =
  | "terminal-decision"
  | "trajectory-comparison"
  | "failure-health-diagnostic"
  | "provenance-execution";

const WORK_MODE_PRIMARY_EVIDENCE_OWNERS: Readonly<
  Record<GncWorkMode, GncPrimaryEvidenceOwner>
> = {
  readiness: "terminal-decision",
  compare: "trajectory-comparison",
  diagnose: "failure-health-diagnostic",
  evidence: "provenance-execution",
};

function workModeTabId(mode: GncWorkMode): string {
  return `gnc-work-mode-tab-${mode}`;
}

function workModePanelId(mode: GncWorkMode): string {
  return `gnc-work-mode-panel-${mode}`;
}

function workModeQuestion(mode: GncWorkMode): string {
  return (
    operatorViewModel.value.workModes.find((candidate) => candidate.id === mode)
      ?.question ?? ""
  );
}

const activePrimaryEvidenceOwner = computed(
  () => WORK_MODE_PRIMARY_EVIDENCE_OWNERS[activeWorkMode.value],
);
const workModeManuallySelected = ref(routeWorkMode() !== null);
watch(
  () => operatorViewModel.value.defaultWorkMode,
  (nextMode) => {
    if (!workModeManuallySelected.value) activeWorkMode.value = nextMode;
  },
);
// Browser back/forward and external deep links are authoritative over local
// state; a URL the operator did not type still has to move the view.
watch(
  () => route.params.mode,
  () => {
    const mode = routeWorkMode();
    if (mode === null || mode === activeWorkMode.value) return;
    workModeManuallySelected.value = true;
    activeWorkMode.value = mode;
  },
);
async function selectWorkMode(
  mode: GncWorkMode,
  restoreTabFocus = false,
): Promise<void> {
  workModeManuallySelected.value = true;
  activeWorkMode.value = mode;
  // `replace`, not `push`: a tab click is a view change, not a destination, so
  // it must not bury the operator's real navigation history under mode churn.
  if (routeWorkMode() !== mode) {
    await router.replace({ name: "stage.gnc.live-lab", params: { mode } });
  }
  if (restoreTabFocus) {
    // Route-backed tab selection can replace the rendered route subtree after
    // the child has focused it. Re-acquire the authoritative post-navigation
    // tab and restore focus only after Vue has committed that subtree.
    await nextTick();
    document.getElementById(workModeTabId(mode))?.focus();
  }
}

// J-GNC-UI-05 §5.8 — axis chip click navigates to the work mode that holds
// the evidence for that axis (acceptance #3: verdict→evidence in 2 clicks).
const AXIS_MODE_MAP: Readonly<Record<GncAxisId, GncWorkMode>> = {
  outcome: "readiness",
  integrity: "diagnose",
  authority: "diagnose",
  timing: "evidence",
};

function onAxisActivate(axisId: GncAxisId): void {
  const mode = AXIS_MODE_MAP[axisId];
  selectWorkMode(mode);
  // A work-mode tab changes the primary evidence preset only. A verdict-axis
  // drill-down is the explicit request for secondary detail, so that path
  // opens the matching inspector in the floating workbench.
  if (axisId !== "timing") focusWorkModeSurface(mode);
  // §5.11 — the Timing axis opens the execution/service drill-down.
  if (axisId === "timing") openExecutionMonitor();
}

let runSourceReadyPromise: Promise<boolean> | null = null;
let initialGncRunSourceReadyPromise: Promise<boolean> | null = null;
// Guards async onMounted continuations. Rehydrate/seeding can outlive a fast
// route change; no watcher may be installed after teardown has already run.
let viewActive = true;

/**
 * One initialization barrier shared by onMounted and early command-strip
 * actions. Keep a successful result for this view lifetime; clear a failed
 * attempt so the operator can retry after connectivity returns.
 */
async function ensureInitialGncRunSourceReady(): Promise<boolean> {
  if (initialGncRunSourceReadyPromise === null) {
    initialGncRunSourceReadyPromise = ensureRunSourceReady();
  }
  const pending = initialGncRunSourceReadyPromise;
  const ready = await pending;
  if (!ready && initialGncRunSourceReadyPromise === pending) {
    initialGncRunSourceReadyPromise = null;
  }
  return ready;
}

function zeroMcDispersions(): RunConfigSpec["mcDispersions"] {
  return {
    windSigmaMps: 0,
    launchPitchSigmaDeg: 0,
    launchHeadingSigmaDeg: 0,
    massSigmaPct: 0,
    cgSigmaM: 0,
    aeroDragPct: 0,
  };
}

function syncStage4RunConfigFromGncSettings(settings: GncSimSettings): void {
  const current = sim.draft.config;
  const nextConfig: RunConfigSpec = {
    preset: current?.preset ?? "baseline",
    integrator: settings.integrator,
    dt_s: settings.dtS,
    end_time_s: settings.durationS,
    earthRotationMode: settings.earthRotationMode,
    roundEarthGravityModel: settings.roundEarthGravityModel,
    monteCarloCount: current?.monteCarloCount ?? 1,
    seed: current?.seed ?? null,
    injectNoise: current?.injectNoise ?? false,
    mcDispersions: current?.mcDispersions ?? zeroMcDispersions(),
  };
  sim.update({ config: nextConfig });
  sim.clearResult();
}

const gncSimGateHasLaunchLatitude = computed(() => {
  const lat = mission.draft.launchSite?.lat_deg;
  return typeof lat === "number" && Number.isFinite(lat);
});
const gncSimGateIntegrationFrame = computed(
  () => mission.draft.integrationFrame ?? DEFAULT_INTEGRATION_FRAME,
);

// ─── J-R7.RULE94.GNC-SURFACES — KPI disclosure strip (Rules #85/#88/#89/#95)
// Inline disclosure for the gnc-command-kpis bar so the operator sees
// source + validation provenance adjacent to the KPI values (Rule #88
// Disclosure Proximity). Each element carries a data-rule-*-banner
// attribute for CI-gate grepability.
//   * Aero source (Rule #36 output provenance): the amber "synthetic aero"
//     advisory fires ONLY when the last run actually consumed the analytical
//     fallback (verdict.aero.source === 'synthetic'). A catalog_csv / override
//     run loaded a real aero table (live fins), so the advisory stays hidden;
//     the catalog_only validation caveat is the separate Rule #95 badge below.
//     (Legacy data-rule-85-banner attribute + kpiDisclosureRule85 key retained
//     for the H5 source-text contract; this REST surface is outside Rule #85
//     mesh-identity scope — it imports no useSimLoop.)
//   * Rule #88: source-tag — "live-lab" (the GNC Live Lab's own run)
//     vs "sandbox" (no signed vehicle backing).
//   * Rule #89: vehicle mismatch — fires when sim.runVehicleMismatched
//     is true (operator switched vehicles since the last run).
//   * Rule #95: physical validation level — "catalog_only" (no wind
//     tunnel, no flight test). Always true for the current catalog.
const kpiSourceLabel = computed(() =>
  vehicle.signedAt !== null
    ? t("gncLiveLab.kpiDisclosureSource")
    : t("gncLiveLab.kpiDisclosureSourceSandbox"),
);
const kpiSourceVariant = computed(() =>
  vehicle.signedAt !== null ? "live-lab" : "sandbox",
);
const runAeroSource = computed(() => sim.draft?.verdict?.aero?.source ?? null);
const kpiAeroSynthetic = computed(() => runAeroSource.value === "synthetic");
const kpiVehicleMismatched = computed(() => sim.runVehicleMismatched);
const isCatalogReference = computed(
  () => scenarioStore.currentScenarioMode === "catalog-reference",
);
const isCatalogWorkspaceLocked = computed(
  () =>
    isCatalogReference.value ||
    scenarioStore.currentScenarioMeta?.locked === true,
);
const isWizardLocked = computed(
  () => isCatalogWorkspaceLocked.value || gnc.signedAt !== null,
);
provide("wizardLocked", isWizardLocked);
provide("wizardSigned", isWizardLocked);
watch(
  isCatalogWorkspaceLocked,
  (locked) => {
    // The store already owns its signed-artifact lock. This explicit flag is
    // reserved for catalog/reference authority so a signed operator artifact
    // can be forked without accidentally entering catalog hydration.
    gnc.setAuthoringLocked(locked);
  },
  { immediate: true },
);
const forkingSignedGnc = ref(false);
const signedGncForkError = ref<string | null>(null);

async function forkSignedGncForEditing(): Promise<void> {
  if (forkingSignedGnc.value) return;
  forkingSignedGnc.value = true;
  signedGncForkError.value = null;
  try {
    const result = await gnc.forkSignedDraftForEditing();
    if (!result.ok) {
      signedGncForkError.value = result.reason;
      return;
    }
    initialGncRunSourceReadyPromise = null;
    runSourceReadyPromise = null;
  } finally {
    forkingSignedGnc.value = false;
  }
}

// ─── J-GNC.G3 (Rule #49) — "Load template" picker ──────────────────────
// Closes `ui-orphan-gnc-fetchGncTemplates`: the backend has published the
// vetted GNC starting points (`GET /api/gnc-config/templates`) since
// J-12.6.3 with a TS client + tests, but no Vue caller — a fresh-draft
// operator opened Stage 3 blank with no "load a vetted starting point"
// path. The command-strip picker lazy-fetches the templates on first
// open, then applying one OVERWRITES the whole GNC draft via
// `gnc.applyTemplate` (the backend contract). The debounced `gnc.draft`
// watcher in `useGncLiveComparison.wireWatchers` re-runs the trajectory
// afterwards (same path as any card edit — no explicit re-run needed).
//
// Disabled while the wizard is locked (catalog-reference): a full-draft
// overwrite would fight the frozen reference (Rule #34 + the locked
// catalog-reference contract that keeps every section read-only).
const templatesMenuRef = ref<HTMLElement | null>(null);
const templatesMenuOpen = ref(false);
const templates = ref<TemplateInfo[]>([]);
const templatesLoading = ref(false);
const templatesError = ref<string | null>(null);
let templatesLoaded = false;

async function ensureTemplatesLoaded(): Promise<void> {
  if (templatesLoaded || templatesLoading.value) return;
  templatesLoading.value = true;
  templatesError.value = null;
  try {
    const res = await fetchGncTemplates();
    templates.value = res.templates;
    templatesLoaded = true;
  } catch (err) {
    templatesError.value = err instanceof Error ? err.message : String(err);
  } finally {
    templatesLoading.value = false;
  }
}

async function toggleTemplatesMenu(): Promise<void> {
  if (isWizardLocked.value) return;
  templatesMenuOpen.value = !templatesMenuOpen.value;
  if (templatesMenuOpen.value) await ensureTemplatesLoaded();
}

async function applyGncTemplate(tpl: TemplateInfo): Promise<void> {
  // The initial create + authoritative rehydrate starts in onMounted, but the
  // command strip is already interactive while that request is in flight. If
  // a fast operator applied a template in that window, the older GET response
  // could land afterwards and replace the new template with stale server
  // bytes. Join the same initialization promise before committing the
  // operator action so the ordering is deterministic.
  const runSourceReady = await ensureInitialGncRunSourceReady();
  if (!runSourceReady) {
    templatesError.value =
      "The GNC draft could not be refreshed before loading the template. Retry after restoring backend connectivity.";
    return;
  }
  if (!viewActive || isWizardLocked.value) return;
  gnc.applyTemplate(tpl.config);
  templatesMenuOpen.value = false;
}

onClickOutside(templatesMenuRef, () => {
  templatesMenuOpen.value = false;
});

// J-GNC-NAV-COLLAPSE — Auto/Manual is an EXECUTION POLICY, not a view mode.
// As a standalone segmented control in the command strip it competed with the
// four genuine navigation levels for the operator's "where am I" budget. It
// now hangs off the Run button as a split-button menu: the policy lives with
// the action it governs (Rule #106 decision-support co-location).
const runModeMenuRef = ref<HTMLElement | null>(null);
const runModeMenuOpen = ref(false);

function setRunMode(auto: boolean): void {
  lab.setAutoRunCurrent(auto);
  runModeMenuOpen.value = false;
}

onClickOutside(runModeMenuRef, () => {
  runModeMenuOpen.value = false;
});
// J-CAT-SCEN.FORK-NO-DIFF + F-FE-4 (Rule #34 / Rule #38 honest) — diff is
// suppressed for every GNC child (`<ModifiedBadge>` + `<PageDiffPanel>`)
// UNCONDITIONALLY, and that is correct BY DESIGN, not an oversight:
//
//   * The GNC Live Lab's Rule #34 (immediate-feedback) mechanism is the LIVE
//     COMPARISON panel — `wireWatchers(buildCurrentRequest, 1000)` re-runs the
//     trajectory on every draft edit, so the operator sees the EFFECT of each
//     change as a reference-vs-current trajectory delta. That is strictly
//     richer feedback than a per-field yellow badge ("this knob differs"): the
//     operator sees WHAT the knob did to the flight, not merely THAT it moved.
//   * GncFlowView intentionally does NOT provide `draftDiff` / `liveDraft`
//     (the per-field baseline-diff channel the Vehicle/Mission wizards inject).
//     Un-suppressing would make every `<ModifiedBadge>` inject a diff that
//     does not exist here → it would fall back to a foreign store and paint
//     GARBAGE diffs (the F-WIZ-PATCH cross-wizard hazard). Suppression is the
//     honest state given there is no GNC per-field baseline to diff against.
//
// DO NOT "fix" this by flipping it to a conditional + wiring per-field diffs:
// that would duplicate the live comparison with a weaker, baseline-fragile
// surface. The live comparison IS the GNC change-visibility contract.
provide(
  "wizardDiffSuppressed",
  computed(() => true),
);

type LabSectionId =
  | "sensors"
  | "nav"
  | "guidance"
  | "seeker"
  | "control"
  | "allocation"
  | "discrete-commands"
  | "mc"
  | "sensitivity"
  | "margins"
  | "saturation"
  | "faults"
  | "guidance-analysis"
  | "params"
  | "review";

type FloatingWindowMode = "normal" | "minimized" | "maximized";

interface FloatingToolGeometry {
  x: number;
  y: number;
  width: number;
  height: number;
}

const OPERATIONAL_ANALYSIS_SECTIONS = new Set<LabSectionId>([
  "mc",
  "sensitivity",
  "margins",
  "saturation",
  "faults",
  "guidance-analysis",
]);

function inspectorFieldsetDisabled(sectionId: LabSectionId): boolean {
  // J-GNC-READONLY-VIEW (Rule #103 / Rule #94) — a locked catalog reference
  // must stay INSPECTABLE: the operator may open tabs, expand "Advanced", and
  // scroll every panel to SEE the catalog values; only EDITING the values is
  // blocked. A blanket `<fieldset disabled>` also froze the tab-nav + the
  // "Advanced" disclosure buttons (they are form controls too), so the user
  // could not even open them to look — the exact regression this closes. The
  // edit lock now lives per-control inside each card (every mutation handler
  // guards on `isReadOnly` + value inputs bind `:disabled/:readonly`), so the
  // wrapper never needs to disable the whole subtree. The fieldset element is
  // retained (structure + test seam) but is never disabled here.
  void sectionId;
  return false;
}

function readonlyNoticeTitle(sectionId: LabSectionId): string {
  if (gnc.signedAt !== null && !isCatalogWorkspaceLocked.value) {
    return "Signed GNC artifact — values are immutable";
  }
  return OPERATIONAL_ANALYSIS_SECTIONS.has(sectionId)
    ? t("gncFlowView.lockedOperationalInspectorTitle")
    : t("gncFlowView.readOnlyInspectorTitle");
}

function readonlyNoticeBody(sectionId: LabSectionId): string {
  if (gnc.signedAt !== null && !isCatalogWorkspaceLocked.value) {
    return "The displayed values are the exact signed run source. Use “Fork GNC to edit” above; edits are never written into the signed artifact.";
  }
  return OPERATIONAL_ANALYSIS_SECTIONS.has(sectionId)
    ? t("gncFlowView.lockedOperationalInspectorBody")
    : t("gncFlowView.readOnlyInspectorBody");
}

const pickerOpen = ref<boolean>(false);
const secondaryActionsRef = ref<HTMLElement | null>(null);
const secondaryActionsTriggerRef = ref<HTMLButtonElement | null>(null);
const secondaryActionsOpen = ref(false);
const commandDetailsOpen = ref(false);

function closeSecondaryActions(restoreFocus = false): void {
  const wasOpen = secondaryActionsOpen.value;
  secondaryActionsOpen.value = false;
  templatesMenuOpen.value = false;
  if (restoreFocus && wasOpen) {
    void nextTick(() => secondaryActionsTriggerRef.value?.focus());
  }
}

function toggleSecondaryActions(): void {
  const opening = !secondaryActionsOpen.value;
  if (opening) commandDetailsOpen.value = false;
  secondaryActionsOpen.value = opening;
}

function onCommandDetailsToggle(open: boolean): void {
  commandDetailsOpen.value = open;
  if (open) closeSecondaryActions();
}

function onCommandDeckEscape(event: KeyboardEvent): void {
  if (!secondaryActionsOpen.value && !commandDetailsOpen.value) return;
  event.preventDefault();
  event.stopPropagation();
  if (secondaryActionsOpen.value) {
    closeSecondaryActions(true);
    return;
  }
  commandDetailsOpen.value = false;
  void nextTick(() => {
    document
      .querySelector<HTMLElement>(
        '[data-testid="gnc-identity-disclosure-toggle"]',
      )
      ?.focus();
  });
}

onClickOutside(secondaryActionsRef, () => {
  closeSecondaryActions();
  commandDetailsOpen.value = false;
});
watch(isWizardLocked, (locked) => {
  if (!locked) return;
  pickerOpen.value = false;
  templatesMenuOpen.value = false;
  secondaryActionsOpen.value = false;
  commandDetailsOpen.value = false;
});

const labSections = computed(() => [
  {
    id: "sensors" as const,
    label: t("gncFlowView.sectionSensors"),
    icon: Satellite,
  },
  { id: "nav" as const, label: t("gncFlowView.sectionNav"), icon: Navigation },
  {
    id: "guidance" as const,
    label: t("gncFlowView.sectionGuidance"),
    icon: Crosshair,
  },
  { id: "seeker" as const, label: t("gncFlowView.sectionSeeker"), icon: Radar },
  {
    id: "control" as const,
    label: t("gncFlowView.sectionControl"),
    icon: SlidersHorizontal,
  },
  {
    id: "allocation" as const,
    label: t("gncFlowView.sectionAllocation"),
    icon: GitBranch,
  },
  {
    id: "discrete-commands" as const,
    label: t("gncFlowView.sectionDiscreteCommands"),
    icon: Workflow,
  },
  {
    id: "mc" as const,
    label: t("gncFlowView.sectionMonteCarlo"),
    icon: Activity,
  },
  {
    id: "sensitivity" as const,
    label: t("gncFlowView.sectionSensitivity"),
    icon: BarChart3,
  },
  {
    id: "margins" as const,
    label: t("gncFlowView.sectionMargins"),
    icon: Gauge,
  },
  {
    id: "saturation" as const,
    label: t("gncFlowView.sectionSaturation"),
    icon: TrendingUp,
  },
  {
    id: "faults" as const,
    label: t("gncFlowView.sectionFaults"),
    icon: AlertTriangle,
  },
  {
    id: "guidance-analysis" as const,
    label: t("gncFlowView.sectionGuidanceAnalysis"),
    icon: Compass,
  },
  {
    id: "params" as const,
    label: t("gncFlowView.sectionFlightParams"),
    icon: Database,
  },
  {
    id: "review" as const,
    label: t("gncFlowView.sectionReview"),
    icon: CheckCircle2,
  },
]);

const LAB_SECTION_IDS: readonly LabSectionId[] = [
  "sensors",
  "nav",
  "guidance",
  "seeker",
  "control",
  "allocation",
  "discrete-commands",
  "mc",
  "sensitivity",
  "margins",
  "saturation",
  "faults",
  "guidance-analysis",
  "params",
  "review",
];

const SECTION_SHORTCUTS = [
  { section: "sensors", key: "S", code: "KeyS" },
  { section: "nav", key: "N", code: "KeyN" },
  { section: "guidance", key: "G", code: "KeyG" },
  { section: "seeker", key: "K", code: "KeyK" },
  { section: "control", key: "C", code: "KeyC" },
  { section: "allocation", key: "A", code: "KeyA" },
  { section: "discrete-commands", key: "E", code: "KeyE" },
  { section: "mc", key: "M", code: "KeyM" },
  { section: "sensitivity", key: "Y", code: "KeyY" },
  { section: "margins", key: "R", code: "KeyR" },
  { section: "saturation", key: "T", code: "KeyT" },
  { section: "faults", key: "F", code: "KeyF" },
  { section: "guidance-analysis", key: "D", code: "KeyD" },
  { section: "params", key: "P", code: "KeyP" },
] as const satisfies ReadonlyArray<{
  section: Exclude<LabSectionId, "review">;
  key: string;
  code: string;
}>;

const SHORTCUT_SECTION_BY_CODE = new Map<string, LabSectionId>(
  SECTION_SHORTCUTS.map(({ code, section }) => [code, section]),
);

const shortcutSections = computed(() =>
  SECTION_SHORTCUTS.map((shortcut) => ({
    ...shortcut,
    label:
      labSections.value.find((section) => section.id === shortcut.section)
        ?.label ?? shortcut.section,
  })),
);

const FLOATING_STORAGE_PREFIX = "jihad.gnc.floating-workbench.v1.";
const FLOATING_INSET_PX = 10;
const FLOATING_MIN_WIDTH_PX = 360;
const FLOATING_MIN_HEIGHT_PX = 260;
const FLOATING_DEFAULT_WIDTH_PX = 560;
const FLOATING_DEFAULT_HEIGHT_PX = 640;

const DEFAULT_FLOATING_GEOMETRY = Object.fromEntries(
  LAB_SECTION_IDS.map((section, index) => [
    section,
    {
      x: 20 + (index % 4) * 12,
      y: 18 + (index % 3) * 12,
      width: FLOATING_DEFAULT_WIDTH_PX,
      height: FLOATING_DEFAULT_HEIGHT_PX,
    },
  ]),
) as Record<LabSectionId, FloatingToolGeometry>;

// Geometry is deliberately versioned separately from the retired dock and
// its older free-form prototype. Only the NORMAL rectangle is persisted;
// maximize never destroys the exact restore target.
const inspectorNormalGeometry = useStorage<
  Record<LabSectionId, FloatingToolGeometry>
>(
  FLOATING_STORAGE_PREFIX + "normal-geometry",
  Object.fromEntries(
    LAB_SECTION_IDS.map((section) => [
      section,
      { ...DEFAULT_FLOATING_GEOMETRY[section] },
    ]),
  ) as Record<LabSectionId, FloatingToolGeometry>,
  undefined,
  { mergeDefaults: true },
);
const activeInspectorSection = ref<LabSectionId | null>(null);
const inspectorWindowMode = ref<FloatingWindowMode>("normal");
const floatingWorkbenchRef = ref<HTMLElement | null>(null);
let floatingResizeObserver: ResizeObserver | null = null;
let activePointerCleanup: (() => void) | null = null;

watch(
  floatingWorkbenchRef,
  (element) => {
    floatingResizeObserver?.disconnect();
    floatingResizeObserver = null;
    if (typeof ResizeObserver === "undefined" || element === null) return;
    floatingResizeObserver = new ResizeObserver(clampActiveInspector);
    floatingResizeObserver.observe(element);
  },
  { flush: "post" },
);

const openLabSections = computed(() => {
  const active = activeInspectorSection.value;
  return active === null
    ? []
    : labSections.value.filter((section) => section.id === active);
});
const hasOpenInspectors = computed(() => activeInspectorSection.value !== null);

function finiteGeometryValue(value: number, fallback: number): number {
  return Number.isFinite(value) ? value : fallback;
}

function clampNumber(value: number, min: number, max: number): number {
  return Math.min(Math.max(value, min), max);
}

function workbenchSize(): { width: number; height: number } | null {
  const rect = floatingWorkbenchRef.value?.getBoundingClientRect();
  if (!rect || rect.width <= 0 || rect.height <= 0) return null;
  return { width: rect.width, height: rect.height };
}

function normalizedGeometry(section: LabSectionId): FloatingToolGeometry {
  const fallback = DEFAULT_FLOATING_GEOMETRY[section];
  const stored = inspectorNormalGeometry.value[section] ?? fallback;
  const raw = {
    x: finiteGeometryValue(stored.x, fallback.x),
    y: finiteGeometryValue(stored.y, fallback.y),
    width: finiteGeometryValue(stored.width, fallback.width),
    height: finiteGeometryValue(stored.height, fallback.height),
  };
  const bounds = workbenchSize();
  if (bounds === null) return raw;

  const maxWidth = Math.max(1, bounds.width - FLOATING_INSET_PX * 2);
  const maxHeight = Math.max(1, bounds.height - FLOATING_INSET_PX * 2);
  const minWidth = Math.min(FLOATING_MIN_WIDTH_PX, maxWidth);
  const minHeight = Math.min(FLOATING_MIN_HEIGHT_PX, maxHeight);
  const width = clampNumber(raw.width, minWidth, maxWidth);
  const height = clampNumber(raw.height, minHeight, maxHeight);
  return {
    x: clampNumber(
      raw.x,
      FLOATING_INSET_PX,
      Math.max(FLOATING_INSET_PX, bounds.width - width - FLOATING_INSET_PX),
    ),
    y: clampNumber(
      raw.y,
      FLOATING_INSET_PX,
      Math.max(FLOATING_INSET_PX, bounds.height - height - FLOATING_INSET_PX),
    ),
    width,
    height,
  };
}

function setNormalGeometry(
  section: LabSectionId,
  geometry: FloatingToolGeometry,
): void {
  inspectorNormalGeometry.value = {
    ...inspectorNormalGeometry.value,
    [section]: geometry,
  };
}

function clampActiveInspector(): void {
  const section = activeInspectorSection.value;
  if (section === null || inspectorWindowMode.value === "maximized") return;
  setNormalGeometry(section, normalizedGeometry(section));
}

function inspectorStyle(section: LabSectionId): Record<string, string> {
  if (inspectorWindowMode.value === "maximized") {
    return { inset: `${FLOATING_INSET_PX}px` };
  }
  const geometry = normalizedGeometry(section);
  const style: Record<string, string> = {
    left: `${geometry.x}px`,
    top: `${geometry.y}px`,
    width: `${geometry.width}px`,
  };
  if (inspectorWindowMode.value === "normal") {
    style.height = `${geometry.height}px`;
  }
  return style;
}

function recordSectionVisit(section: LabSectionId): void {
  // J-R7.RULE82.GNC — opening an authoring category keeps Review's completion
  // ratio truthful. Analysis, Flight Params, and Review have separate audit
  // paths and intentionally do not write a GNC authoring slug.
  const sectionToAuthoringSlug: Partial<Record<LabSectionId, string>> = {
    sensors: "sensors",
    nav: "navigation",
    guidance: "guidance",
    seeker: "seeker",
    control: "control",
    allocation: "allocation",
    "discrete-commands": "discrete-commands",
  };
  const slug = sectionToAuthoringSlug[section];
  if (slug) gnc.recordVisit(slug as never);
}

function showSection(section: LabSectionId): void {
  const changed = activeInspectorSection.value !== section;
  activeInspectorSection.value = section;
  inspectorWindowMode.value = "normal";
  if (changed) recordSectionVisit(section);
  void nextTick(clampActiveInspector);
}

function toggleSection(section: LabSectionId): void {
  if (activeInspectorSection.value !== section) {
    showSection(section);
    return;
  }
  inspectorWindowMode.value =
    inspectorWindowMode.value === "minimized" ? "normal" : "minimized";
}

function closeInspector(): void {
  finishPointerInteraction();
  activeInspectorSection.value = null;
  inspectorWindowMode.value = "normal";
}

function toggleInspectorMinimized(): void {
  inspectorWindowMode.value =
    inspectorWindowMode.value === "minimized" ? "normal" : "minimized";
}

function toggleInspectorMaximized(): void {
  inspectorWindowMode.value =
    inspectorWindowMode.value === "maximized" ? "normal" : "maximized";
  if (inspectorWindowMode.value === "normal") {
    void nextTick(clampActiveInspector);
  }
}

function finishPointerInteraction(): void {
  activePointerCleanup?.();
  activePointerCleanup = null;
}

function beginPointerInteraction(
  event: PointerEvent,
  section: LabSectionId,
  kind: "drag" | "resize",
): void {
  if (event.button !== 0 || inspectorWindowMode.value === "maximized") return;
  if (kind === "resize" && inspectorWindowMode.value !== "normal") return;
  event.preventDefault();
  finishPointerInteraction();

  const start = normalizedGeometry(section);
  const pointerId = event.pointerId;
  const startX = event.clientX;
  const startY = event.clientY;
  const onMove = (moveEvent: PointerEvent): void => {
    if (moveEvent.pointerId !== pointerId) return;
    const dx = moveEvent.clientX - startX;
    const dy = moveEvent.clientY - startY;
    const candidate =
      kind === "drag"
        ? { ...start, x: start.x + dx, y: start.y + dy }
        : {
            ...start,
            width: start.width + dx,
            height: start.height + dy,
          };
    setNormalGeometry(section, candidate);
    setNormalGeometry(section, normalizedGeometry(section));
  };
  const onEnd = (endEvent: PointerEvent): void => {
    if (endEvent.pointerId !== pointerId) return;
    finishPointerInteraction();
  };
  window.addEventListener("pointermove", onMove);
  window.addEventListener("pointerup", onEnd);
  window.addEventListener("pointercancel", onEnd);
  activePointerCleanup = () => {
    window.removeEventListener("pointermove", onMove);
    window.removeEventListener("pointerup", onEnd);
    window.removeEventListener("pointercancel", onEnd);
  };
}

function onInspectorDragStart(
  event: PointerEvent,
  section: LabSectionId,
): void {
  beginPointerInteraction(event, section, "drag");
}

function onInspectorResizeStart(
  event: PointerEvent,
  section: LabSectionId,
): void {
  beginPointerInteraction(event, section, "resize");
}

function onInspectorResizeKeydown(
  event: KeyboardEvent,
  section: LabSectionId,
): void {
  if (inspectorWindowMode.value !== "normal") return;
  const step = event.shiftKey ? 64 : 24;
  const geometry = normalizedGeometry(section);
  const resizeDeltas = {
    ArrowLeft: { width: -step, height: 0 },
    ArrowRight: { width: step, height: 0 },
    ArrowUp: { width: 0, height: -step },
    ArrowDown: { width: 0, height: step },
  } as const;
  const delta = resizeDeltas[event.key as keyof typeof resizeDeltas];
  if (delta === undefined) return;
  event.preventDefault();
  setNormalGeometry(section, {
    ...geometry,
    width: geometry.width + delta.width,
    height: geometry.height + delta.height,
  });
  setNormalGeometry(section, normalizedGeometry(section));
}

function keyboardEventComesFromEditableTarget(event: KeyboardEvent): boolean {
  const target = event.target;
  if (!(target instanceof Element)) return false;
  return (
    target.closest(
      'input, textarea, select, button, [contenteditable=""], [contenteditable="true"]',
    ) !== null
  );
}

function onWorkbenchShortcut(event: KeyboardEvent): void {
  if (
    event.defaultPrevented ||
    event.repeat ||
    event.isComposing ||
    event.altKey ||
    event.ctrlKey ||
    event.metaKey ||
    event.shiftKey ||
    keyboardEventComesFromEditableTarget(event)
  ) {
    return;
  }
  const section = SHORTCUT_SECTION_BY_CODE.get(event.code);
  if (section === undefined || floatingWorkbenchRef.value === null) return;
  event.preventDefault();
  toggleSection(section);
}

const WORK_MODE_INSPECTOR_TARGETS: Readonly<Record<GncWorkMode, LabSectionId>> =
  {
    readiness: "review",
    compare: "guidance-analysis",
    diagnose: "faults",
    evidence: "review",
  };

function focusWorkModeSurface(mode: GncWorkMode): void {
  const section = WORK_MODE_INSPECTOR_TARGETS[mode];
  showSection(section);
}

// M4 — when the operator clicks "go to field" on the error banner,
// auto-open the offending inspector section + focus it so the panel
// with the bad input is immediately visible (Rule #94).
function onGotoErrorSection(sectionId: string): void {
  const id = sectionId as LabSectionId;
  if (LAB_SECTION_IDS.includes(id)) showSection(id);
}

function onPickerLoaded(): void {
  pickerOpen.value = false;
}

function onPickerClose(): void {
  pickerOpen.value = false;
}

async function onResetToSimNaked(): Promise<void> {
  await lab.resetReferenceToSimNaked();
}

function onGainSourceChanged(): void {
  // The old cyan trajectory/acceptance belongs to the prior gain source.
  // Clear it in the same click stack, before Vue's post-flush watcher and
  // before any debounce/422 can occur (Rule #73 screenshot regression).
  lab.invalidateCurrentResultForInputChange();
  try {
    lab.queueCurrentRun(buildCurrentRequest(), 1000);
  } catch (error) {
    lab.currentError =
      error instanceof Error ? error : new Error(String(error));
  }
}

/**
 * Build the current RunRequest from the live GNC + vehicle drafts.
 *
 * MVP scope (slice 2.A): backend ids only. The `*_params` fields wait
 * for slice 2.B's per-section cards, which expose the raw gains as
 * "Basic" per the §14-C decision (option B — raw-first, intent layer
 * deferred to `J-GNC-LIVE-LAB.INTENT`).
 *
 * Rule #36 honesty: omits fields the draft doesn't carry rather than
 * sending a synthetic default. The server's Pydantic defaults handle
 * those omissions (= bit-exact legacy run path).
 */
function buildCurrentRequest(): simApi.RunRequest {
  // Synchronous preflight closes the edit→debounce race: malformed visible
  // separated guidance is never projected as a different/default request.
  // Fused reserve has its own sealed reference and control policy, so stale
  // primary-stack authoring must not block or validate that run.
  if (!isFusedReserve.value) {
    assertGuidanceRunnable(gnc.draft.guidance);
    if (runtimeDispatchValidationIssue.value !== null) {
      throw new Error(runtimeDispatchValidationIssue.value);
    }
  }
  // J-LIVELAB-SHARED-RUN-CONTEXT (2026-06-12) — mission + vehicle
  // propagation routes through the SAME composer the gray reference
  // (`useGncLiveComparison.buildReferenceRequestImpl`) uses. Founding
  // fault: this builder previously forwarded GNC backend ids ONLY,
  // letting the server fill mission + vehicle fields with its Pydantic
  // defaults — the cyan "live" run launched at `launch_pitch_deg = 90°`
  // (server default, perfectly vertical) regardless of the operator's
  // Stage 2.3 elevation, so a locked Qabthah1 catalog reference (33°
  // catalog elevation, 1.6 m miss via the API path) instead climbed
  // vertically to apogee 2.56 km in the Live Lab and tripped Rule 13
  // Mach-envelope advisories. Stage 1 vehicle authoring (mass /
  // geometry / wing) was silently lost too. The shared composer is
  // pure; this builder only adds GNC backend ids + sim-settings
  // overrides + per-card backend params (the ONLY axes the live
  // current run differs from the reference on).
  const ctx = buildSharedRunContext({
    vehicleDraft: vehicle.draft,
    signedVehicleId: vehicle.signedAt !== null ? vehicle.serverId : null,
    missionDraft: mission.draft,
    catalogVehicleBaseline: vehicle.baseline,
  });
  const req: simApi.RunRequest = {
    // §14-E gap: a tumbling current run still needs to land instead
    // of integrating to a duration cap. The reference run carries
    // the same flag.
    stop_on_ground_impact: true,
    // Rule #8 / J-CTRL-SDRE: the Live-Lab run executes on the server profile.
    // Firmware board compatibility is surfaced as an advisory in the control
    // card and enforced by the build/lock path, not by this server-side sim.
    target_profile: null,
  };
  // Forward the shared-context fields with CONDITIONAL assignment so
  // null sentinels stay omitted from the wire (Rule #36 — server
  // Pydantic defaults take over for untouched drafts; matches the
  // pre-J-LIVELAB-SHARED-RUN-CONTEXT bit-exact `expect(...).toBeUndefined()`
  // contract on every nullable field). `launch_altitude_m` is the only
  // always-numeric field (composer returns 0 when no launch site is
  // authored, matching the server's pre-existing default).
  if (ctx.vehicle_id != null) req.vehicle_id = ctx.vehicle_id;
  if (ctx.geometry_override != null)
    req.geometry_override = ctx.geometry_override;
  if (ctx.wing_override != null) req.wing_override = ctx.wing_override;
  if (ctx.mass_override != null) req.mass_override = ctx.mass_override;
  const discreteCommands = resolveGncDiscreteCommandsForRun(
    gnc.draft.discreteCommands,
    vehicle.draft,
    gnc.signedAt !== null,
  );
  if (ctx.stages_override != null) req.stages_override = ctx.stages_override;
  req.gnc_discrete_commands = discreteCommands;
  req.stage_mass_semantics = ctx.stage_mass_semantics;
  if (ctx.launch_mode != null) req.launch_mode = ctx.launch_mode;
  if (ctx.launch_pitch_deg !== undefined)
    req.launch_pitch_deg = ctx.launch_pitch_deg;
  if (ctx.launch_heading_deg !== undefined)
    req.launch_heading_deg = ctx.launch_heading_deg;
  req.launch_altitude_m = ctx.launch_altitude_m;
  if (ctx.launch_latitude_deg != null)
    req.launch_latitude_deg = ctx.launch_latitude_deg;
  // J-GNC-LIVELAB-WIRE-GUARD (2026-06-29) — launch longitude (display-only
  // geodetic history anchor) mirrors Stage 4. Pre-fix the shared context
  // forwarded latitude but dropped longitude, so the Live-Lab map drew the
  // pad at a default meridian. null ⇒ server omits geodetic_lla (bit-exact).
  if (ctx.launch_longitude_deg != null)
    req.launch_longitude_deg = ctx.launch_longitude_deg;
  // GEODETIC_TARGET_ECEF §6 — forward the system/operator Earth-model choice.
  // ECEF is the default; flat_ned is forwarded only when explicitly selected.
  if (ctx.integration_frame != null)
    req.integration_frame = ctx.integration_frame;
  req.round_earth_gravity_model =
    (ctx.integration_frame ?? DEFAULT_INTEGRATION_FRAME) === "ecef"
      ? lab.simSettings.roundEarthGravityModel
      : null;
  if (ctx.target_pose != null) req.target_pose = ctx.target_pose;
  if (ctx.target_geodetic != null) req.target_geodetic = ctx.target_geodetic;
  if (ctx.preset) req.preset = ctx.preset;
  // J-GNC-LIVELAB-WIRE-GUARD (2026-06-29) — preset provenance enum
  // (`operator-clone` / `family-default`). The shared composer already
  // derives it; Stage 4 forwards it onto `RunSnapshot.preset_source` for
  // the provenance banner (Rule #80). Pre-fix BOTH Live-Lab builders dropped
  // it despite the composer producing it. null ⇒ omitted (bit-exact).
  if (ctx.preset_source != null) req.preset_source = ctx.preset_source;
  // J-GNC-LIVELAB-PHYSICS-PARITY (2026-06-29) — trajectory-shaping physics
  // cluster via the shared composer (the SAME source the gray reference +
  // Stage 4 Verify use). Pre-fix the cyan run dropped this entire cluster, so
  // the operator tuned + signed the GNC against a trajectory that ignored the
  // authored wind / CA multiplier / high-Mach / ablation / spin / liquid
  // engine (F100/F101 on the TS layer). Scalars are always-present (the
  // composer applies the server's Pydantic-default fallbacks) so they forward
  // unconditionally — bit-exact with the server defaults for an untouched
  // draft (Rule #20), matching `useSimStore.startMockRun` exactly. Object +
  // environment channels keep the cyan builder's omit-null convention
  // (server default = catalog / synthetic / ISA → bit-exact).
  req.enable_high_mach_corrections = ctx.enable_high_mach_corrections;
  req.high_mach_cone_half_angle_deg = ctx.high_mach_cone_half_angle_deg;
  req.stabilization_mode = ctx.stabilization_mode;
  req.initial_spin_rate_rad_s = ctx.initial_spin_rate_rad_s;
  req.spin_body_diameter_m = ctx.spin_body_diameter_m;
  req.spin_magnus_coefficient = ctx.spin_magnus_coefficient;
  req.spin_rolling_damping_coefficient = ctx.spin_rolling_damping_coefficient;
  if (ctx.reference_diameter_m != null)
    req.reference_diameter_m = ctx.reference_diameter_m;
  if (ctx.ca_angle_policy != null) req.ca_angle_policy = ctx.ca_angle_policy;
  req.ca_multiplier = ctx.ca_multiplier;
  req.sideslip_angle_policy = ctx.sideslip_angle_policy;
  req.enable_ablation = ctx.enable_ablation;
  req.ablation_material = ctx.ablation_material;
  req.tps_thickness_mm = ctx.tps_thickness_mm;
  req.nose_radius_m = ctx.nose_radius_m;
  if (ctx.aero_override != null) req.aero_override = ctx.aero_override;
  if (ctx.aero_table_overrides != null)
    req.aero_table_overrides = ctx.aero_table_overrides;
  if (ctx.aero_damping_units != null)
    req.aero_damping_units = ctx.aero_damping_units;
  if (ctx.propulsion_override != null)
    req.propulsion_override = ctx.propulsion_override;
  if (ctx.wind_profile.length > 0) req.wind_profile = ctx.wind_profile;
  if (ctx.surface_temperature_c != null)
    req.surface_temperature_c = ctx.surface_temperature_c;
  if (ctx.surface_pressure_hpa != null)
    req.surface_pressure_hpa = ctx.surface_pressure_hpa;
  if (ctx.humidity_pct != null) req.humidity_pct = ctx.humidity_pct;
  if (ctx.atmosphere_profile_id != null) {
    req.atmosphere_profile_id = ctx.atmosphere_profile_id;
  }
  // Cyan-only qualification thresholds + validation context — mirror Stage 4 Verify so the
  // SIGNED cyan run evaluates the SAME structural / geofence envelope and
  // surfaces the SAME Rule #18 / Rule #16 warnings. NOT in the shared
  // composer: the naked gray reference remains free of qualification thresholds
  // early (Rule #23 — gates are a verdict concern, not a trajectory input,
  // mirroring the existing flight_envelope / success_* cyan-only fields). Each
  // 0 ⇒ disabled (bit-exact omit). g_load_max reads the mission constraint
  // only (legacy saved-scenario overrides are resolved by useSimStore).
  const gateConstraints = mission.draft.constraints as {
    maxG?: number;
    max_q_pa?: number;
    geofence?: {
      max_range_km?: number;
      max_altitude_m?: number;
      lateral_bound_km?: number;
    };
  } | null;
  const clampGate = (v: unknown, max: number): number =>
    typeof v === "number" && Number.isFinite(v)
      ? Math.max(0, Math.min(max, v))
      : 0;
  const gLoadMax = Number.isFinite(gateConstraints?.maxG)
    ? Math.max(0, Math.min(200, gateConstraints!.maxG ?? 0))
    : 0;
  if (gLoadMax > 0) req.g_load_max = gLoadMax;
  const maxQPa = clampGate(gateConstraints?.max_q_pa, 1.0e7);
  if (maxQPa > 0) req.max_q_pa = maxQPa;
  const geo = gateConstraints?.geofence;
  const geoRangeM = clampGate(geo?.max_range_km, 2.0e4) * 1000;
  if (geoRangeM > 0) req.geofence_max_range_m = geoRangeM;
  const geoAltM = clampGate(geo?.max_altitude_m, 2.0e6);
  if (geoAltM > 0) req.geofence_max_altitude_m = geoAltM;
  const geoLatM = clampGate(geo?.lateral_bound_km, 2.0e4) * 1000;
  if (geoLatM > 0) req.geofence_lateral_bound_m = geoLatM;
  if (ctx.vehicle_id == null && vehicle.draft.family != null)
    req.vehicle_family = vehicle.draft.family;
  if (ctx.vehicle_id == null && vehicle.draft.missionClass != null)
    req.vehicle_mission_class = vehicle.draft.missionClass;
  // J-GNC-LIVE-LAB.SIM-SETTINGS-GATE — the operator's chosen numerical
  // settings reach the current run too, so it integrates with the SAME
  // dt / duration / integrator as the reference (Rule #36 — comparing
  // curves built at different timesteps is misleading). Closes Fajwa #2
  // (visibility/control) + Fajwa #3 (duration truncation) for the live
  // run. With default settings these mirror the server Pydantic defaults
  // (Rule #20 bit-exact with the pre-gate path).
  //
  // A confirmed positive duration is operator authority. Catalog horizons
  // can pre-fill the unconfirmed settings gate, but this hot-path request
  // builder must forward the selected value without a fixed or per-catalog
  // floor. The gray reference builder uses the same rule.
  const s = lab.simSettings;
  if (Number.isFinite(s.dtS) && s.dtS > 0) req.dt = s.dtS;
  if (Number.isFinite(s.durationS) && s.durationS > 0)
    req.duration = s.durationS;
  if (s.integrator) req.integrator = s.integrator;
  const effectiveEarthRotation = resolveEarthRotationMode(
    ctx.integration_frame,
    s.earthRotationMode,
  );
  if (effectiveEarthRotation === "coriolis") {
    req.enable_coriolis_force = true;
    req.enable_centrifugal_force = false;
  } else if (effectiveEarthRotation === "full") {
    req.enable_coriolis_force = true;
    req.enable_centrifugal_force = true;
  }
  const draft = gnc.draft;
  if (draft.navigation?.backend)
    req.navigation_backend = draft.navigation.backend;
  if (draft.control?.backend) req.control_backend = draft.control.backend;
  if (draft.allocation?.backend)
    req.allocation_backend = draft.allocation.backend;
  // J-GNC-LIVE-LAB.2.B.6 — allocation_params.blender_q_{low,high}_pa
  // forwards only when backend = blended AND both values are
  // finite-positive AND low < high (Pydantic _q_crossover_ordering
  // validator mirror — Rule #14). Out of order / null / NaN → drop
  // both, fall through to C++ canonical {100, 1000} Pa (Rule #13).
  // J-GNC-LIVE-LAB.2.B.7 — sensors selection (mode + perPhase matrix
  // + noiseMultipliers). The server consumes the full spec verbatim;
  // the C++ runner normalises (empty perPhase → defaults, null
  // chip configs → datasheet sigmas in Library mode). Forward only
  // when the operator has touched the card (Rule #20 bit-exact for
  // pre-fix callers — `null` keeps the legacy passthrough path).
  if (draft.sensors) req.sensors = draft.sensors;
  // J-GNC-LIVE-LAB.2.B.8 — seeker_override + seeker_los_noise are the
  // only SEEKER-OWNED fields the live run forwards. `target_pose` is
  // mission-owned and flows through `buildSharedRunContext` above
  // (J-LIVELAB-TARGET-POSE-DECOUPLE 2026-06-12 — see the comment block
  // at the top of this function).
  //
  // The seeker master toggle on Page 3.3b gates whether the operator's
  // authored seeker hardware reaches the wire. When OFF, the server's
  // `_seeker_requires_target` validator never fires (no seeker_override
  // ⇒ no target requirement); when ON we route through the shared
  // `buildTargetPoseForRun` so the composer can drop the seeker
  // silently if no target is resolvable (Rule #13 client-side
  // fail-loud preventing the deterministic 422). `req.target_pose` is
  // already populated by the shared composer above; we re-use the
  // SAME composer here only to obtain the matched seeker_override
  // projection (the composer enforces the (seeker, target) invariant).
  const seekerEnabled = draft.seeker?.enabled === true;
  if (seekerEnabled) {
    const { seekerOverrideForRun } = buildTargetPoseForRun({
      missionTargetPose: mission.draft.targetPose,
      missionTarget: mission.draft.target,
      missionLaunchSite: mission.draft.launchSite,
      seekerOverride: draft.seeker?.config ?? null,
    });
    if (seekerOverrideForRun != null) {
      req.seeker_override = seekerOverrideForRun;
    }
    // J-R7.46 (Zarchan Ch.4) — realistic homing-loop LOS-rate noise
    // authored on Page 3.3b. pn / apn / pn-biased consume it; optimal-pn
    // honors seeker coast only and other laws ignore it; the server
    // warns if a ZEM law ignores it. The server's validator pairs LOS
    // noise with an engagement target, so accept either direct NED or the
    // authoritative geographic target that the server resolves into NED.
    if (
      draft.seeker?.losNoise != null &&
      (req.target_pose != null || req.target_geodetic != null)
    ) {
      req.seeker_los_noise = draft.seeker.losNoise;
    }
  }
  // J-GNC-LIVE-LAB.ALLOC-ADV — fin-servo actuator model.
  // `actuator_override` reaches the simulator as a non-null
  // ActuatorOverrideRequest. Forward only when the operator has
  // touched the editor (≠ generic default) so untouched drafts
  // stay bit-exact with the C++ legacy path (Rule #20).
  const actuatorOverride = finServoModelToActuatorOverride(
    draft.actuators?.finServoModel,
  );
  if (actuatorOverride !== null) req.actuator_override = actuatorOverride;
  // J-GNC-LIVE-LAB.ALLOC-ADV-MORE — RCS thruster + tank config.
  // `rcs_override` carries the full RcsOverrideRequest (thrusters
  // array + tank gas charge + regulator). The hardware itself is
  // authored on the official Stage 3.5 actuator/allocation surface; the Live
  // Lab just forwards it. Gate on `hasRCS` so a disabled subsystem doesn't
  // accidentally ship a stale rcsConfig (Rule #20 — bit-exact when
  // the operator hasn't enabled RCS).
  const hasActiveSteering = Boolean(
    (draft.control?.backend && draft.control.backend !== "passthrough") ||
      draft.guidance?.program?.some(
        (segment) => !["passthrough", "lambert"].includes(segment.lawId),
      ),
  );
  assertAllocationPlantRealizable(
    draft.allocation?.backend,
    draft.actuators,
    hasActiveSteering,
  );
  const rcsOverride = buildRcsOverrideForRun(
    draft.actuators,
    draft.allocation?.backend,
  );
  if (rcsOverride !== null) req.rcs_override = rcsOverride;
  if (draft.allocation?.backend === "blended") {
    const lo = draft.allocation.blenderQLowPa;
    const hi = draft.allocation.blenderQHighPa;
    if (
      typeof lo === "number" &&
      isFinite(lo) &&
      lo > 0 &&
      typeof hi === "number" &&
      isFinite(hi) &&
      hi > 0 &&
      lo < hi
    ) {
      req.allocation_params = { blender_q_low_pa: lo, blender_q_high_pa: hi };
    }
  }
  // J-FINALLOC-UI (2026-07-10) — FinAllocator operator tunables (q-floor /
  // per-fin trim / per-fin scale) route through the `fins` backend directly +
  // the fin leg of `blended`. Merge onto any blender-q object already built
  // above; each field is dropped when non-finite / wrong length so the C++
  // default is used (Rule #13 visible default, Rule #20 bit-exact when
  // untouched).
  if (
    draft.allocation?.backend === "fins" ||
    draft.allocation?.backend === "blended"
  ) {
    const finAp: NonNullable<typeof req.allocation_params> = {};
    const floor = draft.allocation.finQDynFloorPa;
    if (typeof floor === "number" && isFinite(floor) && floor >= 0)
      finAp.fin_q_dyn_floor_pa = floor;
    const trim = draft.allocation.finDeltaTrimDeg;
    if (
      Array.isArray(trim) &&
      trim.length === 4 &&
      trim.every((x) => typeof x === "number" && isFinite(x))
    )
      finAp.fin_delta_trim_deg = [...trim];
    const scale = draft.allocation.finDeltaScale;
    if (
      Array.isArray(scale) &&
      scale.length === 4 &&
      scale.every((x) => typeof x === "number" && isFinite(x))
    )
      finAp.fin_delta_scale = [...scale];
    if (Object.keys(finAp).length > 0)
      req.allocation_params = { ...(req.allocation_params ?? {}), ...finAp };
  }
  // J-TVC-UI (2026-07-10) — TVCAllocator operator tunables (L_tvc / gimbal /
  // thrust floor) route through the `tvc` backend directly + the TVC leg of
  // `blended`.
  if (
    draft.allocation?.backend === "tvc" ||
    draft.allocation?.backend === "blended"
  ) {
    const tvcAp: NonNullable<typeof req.allocation_params> = {};
    const lArm = draft.allocation.tvcLArmM;
    if (typeof lArm === "number" && isFinite(lArm) && lArm > 0)
      tvcAp.tvc_l_arm_m = lArm;
    const gimbal = draft.allocation.tvcGimbalMaxDeg;
    if (typeof gimbal === "number" && isFinite(gimbal) && gimbal > 0)
      tvcAp.tvc_gimbal_max_deg = gimbal;
    const tFloor = draft.allocation.tvcThrustFloorN;
    if (typeof tFloor === "number" && isFinite(tFloor) && tFloor >= 0)
      tvcAp.tvc_thrust_floor_n = tFloor;
    if (Object.keys(tvcAp).length > 0)
      req.allocation_params = { ...(req.allocation_params ?? {}), ...tvcAp };
  }
  // J-RCS-UI (2026-07-10) — RCSAllocator operator tunables (moment per thruster
  // + deadband) route through the `rcs` backend directly + the RCS leg of
  // `blended`. `n_thrusters` is intentionally NOT here — the C++ constructor
  // hard-throws on anything but 6 (Rule #103 domain fact).
  if (
    draft.allocation?.backend === "rcs" ||
    draft.allocation?.backend === "blended"
  ) {
    const rcsAp: NonNullable<typeof req.allocation_params> = {};
    const moment = draft.allocation.rcsMomentPerThrusterNm;
    if (typeof moment === "number" && isFinite(moment) && moment > 0)
      rcsAp.rcs_moment_per_thruster_nm = moment;
    const deadband = draft.allocation.rcsDeadbandNm;
    if (typeof deadband === "number" && isFinite(deadband) && deadband >= 0)
      rcsAp.rcs_deadband_nm = deadband;
    if (Object.keys(rcsAp).length > 0)
      req.allocation_params = { ...(req.allocation_params ?? {}), ...rcsAp };
  }
  // One canonical projection is shared by Live Lab, Stage 4, and the lock
  // payload. This includes expansion of card-level IMU/GPS multipliers onto
  // the runtime channels (imu_accel/imu_gyro and gps_pos/gps_vel).
  const navigationParams = buildNavigationParams(draft);
  if (navigationParams) req.navigation_params = navigationParams;
  // J-GNC-FP (GNC_FLIGHT_PHASE_GUIDANCE_PROGRAM_PLAN §3.1/§6) —
  // `guidance_program` is the ONLY sequencing wire. The legacy
  // boost/coast/terminal `perPhase` buckets are NO LONGER sent as
  // `guidance_per_phase` (the server rejects that field with 422 after
  // Session 1). An operator-authored `program` wins; a draft that still
  // carries only the legacy buckets is converted here via the shared
  // `perPhaseToProgram` SSOT (Rule #23 — the SAME logic useSimStore + the
  // saved-scenario migration use): boost→burnout, coast→Terminal(11), and
  // the last present bucket forced to a terminal guard (`manual`) so the
  // program satisfies the server's "last segment is immediate/manual" rule.
  // camelCase draft → snake_case wire (Rule #14).
  const guidanceProgramDraft = draft.guidance?.program ?? null;
  const guidanceProgramSegs: GuidancePhase[] =
    guidanceProgramDraft && guidanceProgramDraft.length > 0
      ? guidanceProgramDraft.map((seg) => ({
          lawId: seg.lawId,
          guard: seg.guard,
          guardValue: seg.guardValue ?? null,
          referenceEpoch: seg.referenceEpoch,
          preactivationPolicy: seg.preactivationPolicy,
          resetPolicy: seg.resetPolicy,
          guardDwellS: seg.guardDwellS,
          handoffType: seg.handoffType,
          handoffDurationS: seg.handoffDurationS,
          handoffSlewRateMps3: seg.handoffSlewRateMps3,
        }))
      : perPhaseToProgram(draft.guidance?.perPhase ?? null);
  const guidanceProgramWire = guidanceProgramSegs
    .filter((seg) => typeof seg.lawId === "string" && seg.lawId.length > 0)
    .map((seg) => guidancePhaseToWire(seg));
  if (guidanceProgramWire.length > 0) {
    req.guidance_program = guidanceProgramWire;
  }
  // J-FRG (Fused Reserve GNC) — the GNC execution mode. Draft uses kebab
  // 'fused-reserve'; the wire (Pydantic RunRequest.gnc_mode) is snake
  // 'fused_reserve'. Default 'separated' ⇒ the pluggable chain above runs
  // byte-identical (Rule #20). When fused-reserve is selected, the merged
  // v4-clone core (FusedGnc) owns guidance+control and emits direct fins, so
  // the separated guidance/control/allocation fields are removed at the
  // authority boundary below; the server receives one active stack only.
  const gncModeWire =
    (draft.gncMode ?? "separated") === "fused-reserve"
      ? "fused_reserve"
      : "separated";
  req.gnc_mode = gncModeWire;
  // J-FRG inline params — operator-authored control policy plus the active
  // mission's adopted tetac/psic/zm package. Control gains may override the
  // catalog; mission tables never fall back to it. The server rejects fused
  // execution when either the package binding or exact arrays are absent.
  req.frg_params =
    gncModeWire === "fused_reserve"
      ? buildFrgRuntimeParams(draft.frgParams)
      : null;
  req.guidance_reference_package =
    gncModeWire === "fused_reserve"
      ? (draft.guidanceReferencePackage ?? null)
      : null;
  // The set of guidance law ids actually in the program drives BOTH the
  // PN-gain essential and the per-family advanced gating below (J-GNC-FP —
  // reads the program, not the removed per-phase buckets).
  const programLawIds = new Set<string>(
    guidanceProgramWire.map((seg) => seg.law_id),
  );
  // J-GNC-LIVE-LAB.2.B.5 — guidance_params.pn_gain forwards only when at
  // least one PROGRAM segment uses a PN-family backend AND the gain is a
  // finite positive value within Zarchan §8 bounds [2, 10]. Outside-range /
  // NaN / no-PN → omit the field, fall through to the C++
  // `ProportionalNavigationParams.pn_gain` default (Rule #13 visible-default
  // over silent 422).
  // J-CAT-ATMOSPHERE-MATCH (Rule #16/#55) — the PN-family set MUST mirror the
  // backend union (gnc_factories.py: `pn`, `apn`, `pn-biased`, `optimal-pn`).
  // Pre-fix `pn-biased` was omitted, so the CATALOG program
  // ([boost-alt-hold → pn-biased]) silently dropped the operator's `pn_gain`
  // (Qabthah1 wants 2.7) — the Live-Lab flew the C++ default gain, diverging
  // from Stage 4 / the design measurement (F55 reach gap).
  if (draft.guidance?.pnGain != null) {
    const usesPn =
      programLawIds.has("pn") ||
      programLawIds.has("apn") ||
      programLawIds.has("pn-biased") ||
      programLawIds.has("optimal-pn");
    const gain = draft.guidance.pnGain;
    if (
      usesPn &&
      typeof gain === "number" &&
      isFinite(gain) &&
      gain >= 2 &&
      gain <= 10
    ) {
      req.guidance_params = { pn_gain: gain };
    }
  }
  // J-GNC-LIVE-LAB.GUIDANCE-ADV + GUIDANCE-ADV-MORE — universal + 10
  // family advanced wire fields. Each undefined ⇒ C++ canonical
  // default (Rule #20). Universal: forward when authored regardless
  // of which guidance backend is picked (the runner reads them on
  // every law). Per-family: gate on the relevant backend being
  // picked in any phase so we don't ship cruise_altitude_m to a
  // pure-PN run.
  if (draft.guidance) {
    const g = draft.guidance as {
      // GUIDANCE-ADV
      accelCmdMax?: number;
      losRateFilterCutoffHz?: number;
      cruiseAltitudeM?: number;
      seaSkimAltitudeM?: number;
      boostAltHoldAltitudeM?: number;
      boostAltHoldDirectFinOutput?: boolean;
      boostAltHoldKp?: number;
      boostAltHoldKi?: number;
      boostAltHoldKd?: number;
      boostAltHoldCmdLimitRad?: number;
      impactAngleDeg?: number;
      tauBiasS?: number;
      liftDragRatio?: number;
      optimalPnNPrime?: number;
      // GUIDANCE-ADV-MORE
      bangBangLambda?: number;
      bangBangUMaxMps2?: number;
      bangBangEpsilon?: number;
      closKp?: number;
      closKd?: number;
      igcN?: number;
      igcAngularAccelMaxRadS2?: number;
      impactAngleN1?: number;
      impactAngleN2?: number;
      impactAngleGammaDeg?: number;
      smcK?: number;
      smcPhi?: number;
      purePursuitK?: number;
      pitchProgramMode?: "gravity-turn" | "programmed" | "tabulated";
      pitchProgramBurnoutPitchDeg?: number;
      pitchSchedule?: {
        timeS: number;
        pitchDeg: number;
        bearingDeg?: number;
      }[];
      // J-INFLUENCE.3.UI — accel-path guidance gains (Rule #99). See the
      // forwarding block below for why these are NOT program-law gated.
      kAltAccelMps2PerM?: number;
      kVzAccelMps2PerMps?: number;
      kGammaAccel?: number;
      // J-GUIDANCE-ATT-GAINS (2026-07-10) — attitude-path gains (Rule #99).
      cruiseAlphaTrimDeg?: number | null;
      cruiseKAlt?: number | null;
      cruiseKVz?: number | null;
      cruiseKI?: number | null;
      glideAlphaTrimDeg?: number | null;
      glideKGamma?: number | null;
      pnBiasedAlphaTrimDeg?: number | null;
      pnBiasedKAttRadPerMps2?: number | null;
      pnBiasedAttBiasLimitRad?: number | null;
    };
    // J-GNC-FP — "which families are in play" reads the PROGRAM's law ids
    // (`programLawIds`), not the removed per-phase buckets, so we don't ship
    // e.g. cruise_altitude_m to a pure-PN run.
    const hasCruise = programLawIds.has("cruise");
    const hasBoostAltHold = programLawIds.has("boost-alt-hold");
    const hasPnBiased = programLawIds.has("pn-biased");
    const hasGlide = programLawIds.has("glide");
    const hasOptimalPn = programLawIds.has("optimal-pn");
    const hasBangBang = programLawIds.has("bang-bang");
    const hasClos = programLawIds.has("clos");
    const hasIgc = programLawIds.has("igc");
    const hasImpactAngle = programLawIds.has("impact-angle");
    const hasSmcGuidance = programLawIds.has("sliding-mode-guidance");
    const hasPurePursuit =
      programLawIds.has("pure-pursuit") || programLawIds.has("lead-collision");
    const hasPitchProgram = programLawIds.has("pitch-program");
    const gp: simApi.GuidanceParamsRequest = req.guidance_params ?? {};
    // Universal (every law).
    if (
      typeof g.accelCmdMax === "number" &&
      isFinite(g.accelCmdMax) &&
      g.accelCmdMax > 0
    )
      gp.accel_cmd_max = g.accelCmdMax;
    // 0 is a legitimate sentinel for the LOS filter ("disabled").
    if (
      typeof g.losRateFilterCutoffHz === "number" &&
      isFinite(g.losRateFilterCutoffHz) &&
      g.losRateFilterCutoffHz >= 0
    )
      gp.los_rate_filter_cutoff_hz = g.losRateFilterCutoffHz;
    // Cruise (only if cruise law picked).
    if (hasCruise) {
      if (
        typeof g.cruiseAltitudeM === "number" &&
        isFinite(g.cruiseAltitudeM) &&
        g.cruiseAltitudeM >= 0 &&
        g.cruiseAltitudeM <= 30000
      )
        gp.cruise_altitude_m = g.cruiseAltitudeM;
      // 0 = disabled for sea-skim (operator-meaningful sentinel).
      if (
        typeof g.seaSkimAltitudeM === "number" &&
        isFinite(g.seaSkimAltitudeM) &&
        g.seaSkimAltitudeM >= 0 &&
        g.seaSkimAltitudeM <= 5000
      )
        gp.sea_skim_altitude_m = g.seaSkimAltitudeM;
    }
    // Boost altitude-hold (J-M130-FIX2 — only if boost-alt-hold law picked).
    if (
      hasBoostAltHold &&
      typeof g.boostAltHoldAltitudeM === "number" &&
      isFinite(g.boostAltHoldAltitudeM) &&
      g.boostAltHoldAltitudeM >= 0 &&
      g.boostAltHoldAltitudeM <= 60000
    )
      gp.boost_alt_hold_altitude_m = g.boostAltHoldAltitudeM;
    // Direct-fin PID tuning (J-QABTHAH1-WINGLESS-FIX — bypasses cascade).
    if (hasBoostAltHold) {
      if (typeof g.boostAltHoldDirectFinOutput === "boolean")
        gp.boost_alt_hold_direct_fin_output = g.boostAltHoldDirectFinOutput;
      if (
        typeof g.boostAltHoldKp === "number" &&
        isFinite(g.boostAltHoldKp) &&
        g.boostAltHoldKp > 0
      )
        gp.boost_alt_hold_kp = g.boostAltHoldKp;
      if (
        typeof g.boostAltHoldKi === "number" &&
        isFinite(g.boostAltHoldKi) &&
        g.boostAltHoldKi >= 0
      )
        gp.boost_alt_hold_ki = g.boostAltHoldKi;
      if (
        typeof g.boostAltHoldKd === "number" &&
        isFinite(g.boostAltHoldKd) &&
        g.boostAltHoldKd >= 0
      )
        gp.boost_alt_hold_kd = g.boostAltHoldKd;
      if (
        typeof g.boostAltHoldCmdLimitRad === "number" &&
        isFinite(g.boostAltHoldCmdLimitRad) &&
        g.boostAltHoldCmdLimitRad > 0
      )
        gp.boost_alt_hold_cmd_limit_rad = g.boostAltHoldCmdLimitRad;
    }
    // Biased-PN impact-angle (J-M130-FIX3 — only if pn-biased law picked).
    // impactAngleDeg is up-positive (negative = diving); tauBiasS > 0.
    if (hasPnBiased) {
      if (
        typeof g.impactAngleDeg === "number" &&
        isFinite(g.impactAngleDeg) &&
        g.impactAngleDeg >= -89 &&
        g.impactAngleDeg <= 89
      )
        gp.impact_angle_deg = g.impactAngleDeg;
      if (
        typeof g.tauBiasS === "number" &&
        isFinite(g.tauBiasS) &&
        g.tauBiasS > 0 &&
        g.tauBiasS <= 60
      )
        gp.tau_bias_s = g.tauBiasS;
    }
    // Glide (only if glide law picked) — server bounds [0.5, 20].
    if (
      hasGlide &&
      typeof g.liftDragRatio === "number" &&
      isFinite(g.liftDragRatio) &&
      g.liftDragRatio >= 0.5 &&
      g.liftDragRatio <= 20
    )
      gp.lift_drag_ratio = g.liftDragRatio;
    // Optimal-PN (Bryson 1969).
    if (
      hasOptimalPn &&
      typeof g.optimalPnNPrime === "number" &&
      isFinite(g.optimalPnNPrime) &&
      g.optimalPnNPrime > 0
    )
      gp.optimal_pn_n_prime = g.optimalPnNPrime;
    // Bang-bang RCS (Wertz §18.6).
    if (hasBangBang) {
      if (
        typeof g.bangBangLambda === "number" &&
        isFinite(g.bangBangLambda) &&
        g.bangBangLambda > 0
      )
        gp.bang_bang_lambda = g.bangBangLambda;
      if (
        typeof g.bangBangUMaxMps2 === "number" &&
        isFinite(g.bangBangUMaxMps2) &&
        g.bangBangUMaxMps2 > 0
      )
        gp.bang_bang_u_max_mps2 = g.bangBangUMaxMps2;
      if (
        typeof g.bangBangEpsilon === "number" &&
        isFinite(g.bangBangEpsilon) &&
        g.bangBangEpsilon > 0
      )
        gp.bang_bang_epsilon = g.bangBangEpsilon;
    }
    // CLOS beam-rider PD.
    if (hasClos) {
      if (typeof g.closKp === "number" && isFinite(g.closKp) && g.closKp > 0)
        gp.clos_kp = g.closKp;
      if (typeof g.closKd === "number" && isFinite(g.closKd) && g.closKd >= 0)
        gp.clos_kd = g.closKd;
    }
    // IGC (integrated guidance-control).
    if (hasIgc) {
      if (typeof g.igcN === "number" && isFinite(g.igcN) && g.igcN > 0)
        gp.igc_n = g.igcN;
      if (
        typeof g.igcAngularAccelMaxRadS2 === "number" &&
        isFinite(g.igcAngularAccelMaxRadS2) &&
        g.igcAngularAccelMaxRadS2 > 0
      )
        gp.igc_angular_accel_max_rad_s2 = g.igcAngularAccelMaxRadS2;
    }
    // Impact-angle (N1 + N2 + γ_desired in [-90, 0] for downward-dive).
    if (hasImpactAngle) {
      if (
        typeof g.impactAngleN1 === "number" &&
        isFinite(g.impactAngleN1) &&
        g.impactAngleN1 > 0
      )
        gp.impact_angle_n1 = g.impactAngleN1;
      if (
        typeof g.impactAngleN2 === "number" &&
        isFinite(g.impactAngleN2) &&
        g.impactAngleN2 > 0
      )
        gp.impact_angle_n2 = g.impactAngleN2;
      if (
        typeof g.impactAngleGammaDeg === "number" &&
        isFinite(g.impactAngleGammaDeg) &&
        g.impactAngleGammaDeg >= -90 &&
        g.impactAngleGammaDeg <= 0
      )
        gp.impact_angle_gamma_deg = g.impactAngleGammaDeg;
    }
    // SMC guidance.
    if (hasSmcGuidance) {
      if (typeof g.smcK === "number" && isFinite(g.smcK) && g.smcK > 0)
        gp.smc_k = g.smcK;
      if (typeof g.smcPhi === "number" && isFinite(g.smcPhi) && g.smcPhi > 0)
        gp.smc_phi = g.smcPhi;
    }
    // Pure pursuit / lead collision (heading-rate gain shared).
    if (
      hasPurePursuit &&
      typeof g.purePursuitK === "number" &&
      isFinite(g.purePursuitK) &&
      g.purePursuitK > 0
    )
      gp.pure_pursuit_k = g.purePursuitK;
    // Pitch program (boost mode discriminator + burnout pitch).
    if (hasPitchProgram) {
      if (
        g.pitchProgramMode === "gravity-turn" ||
        g.pitchProgramMode === "programmed" ||
        g.pitchProgramMode === "tabulated"
      )
        gp.pitch_program_mode = g.pitchProgramMode;
      if (
        typeof g.pitchProgramBurnoutPitchDeg === "number" &&
        isFinite(g.pitchProgramBurnoutPitchDeg) &&
        g.pitchProgramBurnoutPitchDeg >= -90 &&
        g.pitchProgramBurnoutPitchDeg <= 90
      )
        gp.pitch_program_burnout_pitch_deg = g.pitchProgramBurnoutPitchDeg;
      // J-GNC-PITCHTAB — Tabulated θ(t) schedule → parallel (s, deg) arrays.
      if (
        g.pitchProgramMode === "tabulated" &&
        Array.isArray(g.pitchSchedule) &&
        g.pitchSchedule.length > 0
      ) {
        const rows = g.pitchSchedule.filter(
          (r) =>
            typeof r.timeS === "number" &&
            isFinite(r.timeS) &&
            typeof r.pitchDeg === "number" &&
            isFinite(r.pitchDeg),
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
    }
    // J-GNC-LIVELAB-PARITY (2026-06-17) — accel-path guidance gains
    // (Rule #99). Stage 4 (useSimStore.startMockRun) forwards these whenever
    // authored + finite; the Live Lab dropped them, so the cruise altitude-hold
    // (k_alt / k_vz) and glide γ-tracking (k_gamma) accel commands consumed by
    // the DEFAULT three-loop autopilot fell back to the C++ literals (0.5 / 1.5
    // / 2.0) and the operator's Guidance-card tuning had ZERO effect on the cyan
    // run — a silent dropout vs the real Stage 4 flight. Mirror Stage 4 EXACTLY:
    // forward on finite, with NO cruise/glide program gate (the gains are inert
    // in the C++ for any non-cruise/glide law, so an unconditional finite gate
    // is bit-exact AND avoids a re-dropout when the program is edited after the
    // value is set). Unset ⇒ omitted ⇒ C++ default = legacy literal (Rule #20).
    if (
      typeof g.kAltAccelMps2PerM === "number" &&
      isFinite(g.kAltAccelMps2PerM)
    )
      gp.k_alt_accel_mps2_per_m = g.kAltAccelMps2PerM;
    if (
      typeof g.kVzAccelMps2PerMps === "number" &&
      isFinite(g.kVzAccelMps2PerMps)
    )
      gp.k_vz_accel_mps2_per_mps = g.kVzAccelMps2PerMps;
    if (typeof g.kGammaAccel === "number" && isFinite(g.kGammaAccel))
      gp.k_gamma_accel = g.kGammaAccel;
    // J-GUIDANCE-ATT-GAINS (2026-07-10) — attitude-path gains (Rule #99).
    // Twins of the accel-path gains above. Each absent ⇒ C++ default (Rule
    // #20 bit-exact).
    if (
      typeof g.cruiseAlphaTrimDeg === "number" &&
      isFinite(g.cruiseAlphaTrimDeg)
    )
      gp.cruise_alpha_trim_deg = g.cruiseAlphaTrimDeg;
    if (
      typeof g.cruiseKAlt === "number" &&
      isFinite(g.cruiseKAlt) &&
      g.cruiseKAlt >= 0
    )
      gp.cruise_k_alt = g.cruiseKAlt;
    if (
      typeof g.cruiseKVz === "number" &&
      isFinite(g.cruiseKVz) &&
      g.cruiseKVz >= 0
    )
      gp.cruise_k_vz = g.cruiseKVz;
    if (
      typeof g.cruiseKI === "number" &&
      isFinite(g.cruiseKI) &&
      g.cruiseKI >= 0
    )
      gp.cruise_k_i = g.cruiseKI;
    if (
      typeof g.glideAlphaTrimDeg === "number" &&
      isFinite(g.glideAlphaTrimDeg)
    )
      gp.glide_alpha_trim_deg = g.glideAlphaTrimDeg;
    if (
      typeof g.glideKGamma === "number" &&
      isFinite(g.glideKGamma) &&
      g.glideKGamma >= 0
    )
      gp.glide_k_gamma = g.glideKGamma;
    if (
      typeof g.pnBiasedAlphaTrimDeg === "number" &&
      isFinite(g.pnBiasedAlphaTrimDeg)
    )
      gp.pn_biased_alpha_trim_deg = g.pnBiasedAlphaTrimDeg;
    if (
      typeof g.pnBiasedKAttRadPerMps2 === "number" &&
      isFinite(g.pnBiasedKAttRadPerMps2) &&
      g.pnBiasedKAttRadPerMps2 >= 0
    )
      gp.pn_biased_k_att_rad_per_mps2 = g.pnBiasedKAttRadPerMps2;
    if (
      typeof g.pnBiasedAttBiasLimitRad === "number" &&
      isFinite(g.pnBiasedAttBiasLimitRad) &&
      g.pnBiasedAttBiasLimitRad >= 0
    )
      gp.pn_biased_att_bias_limit_rad = g.pnBiasedAttBiasLimitRad;
    if (Object.keys(gp).length > 0) req.guidance_params = gp;
  }
  // J-GNC-LIVE-LAB.GUIDANCE-EXPERT (4/4) — autothrottle wire forward.
  // The Card writes through `gnc.draft.autothrottle` (`AutothrottleSpec`).
  // We forward when present + isAirBreathing condition is respected by
  // the Card's gate (disabled state ⇒ operator never authors the toggle
  // ON for a rocket, so this guard is belt-and-suspenders).
  if (draft.autothrottle) {
    const ath = draft.autothrottle as unknown as {
      enabled?: boolean;
      targetMach?: number;
      kp?: number;
      ki?: number;
      throttleMin?: number;
      throttleMax?: number;
      deadbandMach?: number;
    };
    if (ath.enabled === true) {
      const ap: simApi.AutothrottleRequest = {
        enabled: true,
        target_mach: typeof ath.targetMach === "number" ? ath.targetMach : 0.8,
        kp: typeof ath.kp === "number" ? ath.kp : 0.5,
        ki: typeof ath.ki === "number" ? ath.ki : 0.1,
      };
      if (typeof ath.throttleMin === "number")
        ap.throttle_min = ath.throttleMin;
      if (typeof ath.throttleMax === "number")
        ap.throttle_max = ath.throttleMax;
      if (typeof ath.deadbandMach === "number")
        ap.deadband_mach = ath.deadbandMach;
      req.autothrottle = ap;
    }
  }
  // J-GNC-LIVE-LAB.2.B.1 — control_params per the §14-C "option B"
  // MVP decision: forward raw gains (no intent→Q/R mapping). The
  // GncControlCard writes through `gnc.draft.control.{gains, lqrQDiag,
  // lqrRDiag}` (the same fields Page34Control uses today, Rule #23),
  // so reading them here means the chart reflects every essentials
  // edit verbatim.
  if (draft.control) {
    const c = draft.control as unknown as {
      backend?: string;
      gains?: { kp?: number; ki?: number; kd?: number };
      controlStartDelayS?: number;
      lqrQDiag?: number[];
      lqrRDiag?: number[];
      sdreQAttitude?: number[];
      sdreQRate?: number[];
      sdreRControl?: number[];
      sdreOnlineSolve?: boolean;
      sdrePerPhaseWeights?: boolean;
      sdreQAttitudeTerminal?: number[];
      sdreQRateTerminal?: number[];
      sdreRControlTerminal?: number[];
      hInfinityMomentMax?: number[];
      indi?: { omegaDotCutoffHz?: number };
      smc?: { eta?: number };
      lmpc?: { attitudeIntegralGain?: number };
    };
    const params: simApi.ControlParamsRequest = {};
    // J-GNC-CTRL-START-DELAY (Rule #105) — GNC control-start delay t_ctrl (s).
    // General to every controller, so projected here (backend-independent),
    // before the per-backend blocks. Only a real positive delay is forwarded;
    // 0 / undefined both mean "armed from t=0" ⇒ omit ⇒ C++ default 0 (Rule
    // #20). Consumed at the ClosedLoopRunner tick, not the autopilot factory.
    if (
      typeof c.controlStartDelayS === "number" &&
      isFinite(c.controlStartDelayS) &&
      c.controlStartDelayS > 0
    ) {
      params.control_start_delay_s = c.controlStartDelayS;
    }
    // J-CAT-PID-MIGRATION.PARAMS-PASSTHROUGH (2026-07-02, Rule #100/#101 +
    // Rule #15) — the LOCKED catalog reference draft is built SERVER-side by
    // catalog_scenarios.py, which lands recommended_gnc.control_tuning on
    // `control.params` (a flat, controller-agnostic bag of wire-format
    // ControlParams keys — for the PID catalog airframes the roll-off recipe
    // {kp_roll,ki_roll,kd_roll,k_att_roll}). scenario_run_builder forwards it
    // verbatim (`default=_pick(control,"params")`), but the Live-Lab wire built
    // here only ever read the STRUCTURED fields (gains / perAxisGains /
    // attitudeLoop / rateLoop). A locked catalog reference carries NO structured
    // per-axis/attitude fields — ONLY `control.params` — so the roll-off was
    // silently dropped from the cyan "Your design" run: Qabthah1 (Cll≡0, zero
    // roll authority) then flew the C++ default roll loop ON → integrator windup
    // → departure → g-load violation (the exact violation the operator saw while
    // the Python scenario path + catalog acceptance both hit at 84.1 m). Forward
    // the flat bag as the BASE so it reaches the wire; the explicit STRUCTURED
    // blocks below still override it (an operator per-axis/attitude edit wins
    // over the catalog default — precedence matches scenario_run_builder, where
    // an explicit `controlParams` shadows the `control.params` fallback). Each
    // finite number (0 preserved — the legitimate "loop OFF" sentinel) and each
    // complete all-finite number array passes through; NaN/Inf are dropped.
    const catalogControlParams = sanitizeControlParamsPassthrough(
      (c as unknown as { params?: Record<string, unknown> }).params,
    );
    Object.assign(params, catalogControlParams ?? {});
    const hasControlParamsPassthrough = catalogControlParams !== null;
    // PID-cascade — broadcast gains + outer attitude loop + LPF.
    // (J-GNC-LIVE-LAB.CONTROL-ADV — surfaced in-card per Rule #94, no
    // redirect to Page 3.4 anymore. Each undefined ⇒ C++ canonical
    // default ⇒ bit-exact pre-write.)
    if (
      c.backend === "pid-cascade" &&
      c.gains &&
      !hasControlParamsPassthrough
    ) {
      if (typeof c.gains.kp === "number") params.pid_kp = c.gains.kp;
      if (typeof c.gains.ki === "number") params.pid_ki = c.gains.ki;
      if (typeof c.gains.kd === "number") params.pid_kd = c.gains.kd;
    }
    // J-GNC-LIVELAB-PARITY — per-axis PID rate-loop overrides (J-OOSC).
    // GncControlCard writes control.perAxisGains.{kp,ki,kd}{Pitch,Yaw,Roll};
    // useSimStore forwards these but the Live Lab dropped them, so the
    // operator's per-axis tuning had ZERO effect on the cyan run (Rule
    // #16 + #99). Mirror useSimStore: forward each finite field; omitted
    // ⇒ absent from wire ⇒ broadcast triple wins on that axis ⇒ C++
    // default if broadcast also absent (3-level precedence, Rule #20).
    if (c.backend === "pid-cascade") {
      const pa = (
        c as unknown as {
          perAxisGains?: {
            kpPitch?: number;
            kiPitch?: number;
            kdPitch?: number;
            kpYaw?: number;
            kiYaw?: number;
            kdYaw?: number;
            kpRoll?: number;
            kiRoll?: number;
            kdRoll?: number;
          };
        }
      ).perAxisGains;
      if (pa) {
        if (typeof pa.kpPitch === "number" && isFinite(pa.kpPitch))
          params.kp_pitch = pa.kpPitch;
        if (typeof pa.kiPitch === "number" && isFinite(pa.kiPitch))
          params.ki_pitch = pa.kiPitch;
        if (typeof pa.kdPitch === "number" && isFinite(pa.kdPitch))
          params.kd_pitch = pa.kdPitch;
        if (typeof pa.kpYaw === "number" && isFinite(pa.kpYaw))
          params.kp_yaw = pa.kpYaw;
        if (typeof pa.kiYaw === "number" && isFinite(pa.kiYaw))
          params.ki_yaw = pa.kiYaw;
        if (typeof pa.kdYaw === "number" && isFinite(pa.kdYaw))
          params.kd_yaw = pa.kdYaw;
        if (typeof pa.kpRoll === "number" && isFinite(pa.kpRoll))
          params.kp_roll = pa.kpRoll;
        if (typeof pa.kiRoll === "number" && isFinite(pa.kiRoll))
          params.ki_roll = pa.kiRoll;
        if (typeof pa.kdRoll === "number" && isFinite(pa.kdRoll))
          params.kd_roll = pa.kdRoll;
      }
    }
    // J-CAT-PID-MIGRATION (2026-07-02, Rule #15/#23/#100/#101) — outer
    // attitude-loop + inner rate-loop overrides read from the CANONICAL
    // `control.attitudeLoop` / `control.rateLoop` (the SAME fields
    // gncSpecToDraft writes on catalog projection, useSimStore reads, and
    // the FlightGncPackage compiler forwards). The card previously wrote a legacy off-type
    // `control.pid` bag read here, so a catalog roll-off recipe (k_att_roll=0)
    // never reached the wire → Qabthah1 (zero roll authority) flew the C++
    // default roll loop ON → departure → g-load violation. Forward the FULL set
    // (P + I gains, clamps, leak, omega_cmd_max + rate-loop LPF/moment/clamp)
    // so the Live-Lab wire matches scenario_run_builder byte-for-byte. Each
    // finite value (including 0 — the legitimate "loop OFF" sentinel) is
    // forwarded; omitted ⇒ C++ canonical default (Rule #20 bit-exact).
    if (c.backend === "pid-cascade") {
      const attLoop = draft.control?.attitudeLoop;
      if (attLoop) {
        if (
          typeof attLoop.kAttPitch === "number" &&
          isFinite(attLoop.kAttPitch)
        )
          params.k_att_pitch = attLoop.kAttPitch;
        if (typeof attLoop.kAttYaw === "number" && isFinite(attLoop.kAttYaw))
          params.k_att_yaw = attLoop.kAttYaw;
        if (typeof attLoop.kAttRoll === "number" && isFinite(attLoop.kAttRoll))
          params.k_att_roll = attLoop.kAttRoll;
        if (
          typeof attLoop.kAttIPitch === "number" &&
          isFinite(attLoop.kAttIPitch)
        )
          params.k_att_i_pitch = attLoop.kAttIPitch;
        if (typeof attLoop.kAttIYaw === "number" && isFinite(attLoop.kAttIYaw))
          params.k_att_i_yaw = attLoop.kAttIYaw;
        if (
          typeof attLoop.kAttIRoll === "number" &&
          isFinite(attLoop.kAttIRoll)
        )
          params.k_att_i_roll = attLoop.kAttIRoll;
        if (
          typeof attLoop.attIntegratorClampRoll === "number" &&
          isFinite(attLoop.attIntegratorClampRoll)
        )
          params.att_integrator_clamp_roll = attLoop.attIntegratorClampRoll;
        if (
          typeof attLoop.attIntegratorClampPitch === "number" &&
          isFinite(attLoop.attIntegratorClampPitch)
        )
          params.att_integrator_clamp_pitch = attLoop.attIntegratorClampPitch;
        if (
          typeof attLoop.attIntegratorClampYaw === "number" &&
          isFinite(attLoop.attIntegratorClampYaw)
        )
          params.att_integrator_clamp_yaw = attLoop.attIntegratorClampYaw;
        if (
          typeof attLoop.attIntegratorLeakHz === "number" &&
          isFinite(attLoop.attIntegratorLeakHz)
        )
          params.att_integrator_leak_hz = attLoop.attIntegratorLeakHz;
        if (
          typeof attLoop.omegaCmdMax === "number" &&
          isFinite(attLoop.omegaCmdMax)
        )
          params.omega_cmd_max = attLoop.omegaCmdMax;
      }
      const rateLoop = draft.control?.rateLoop;
      if (rateLoop) {
        if (
          typeof rateLoop.omegaLpfAlpha === "number" &&
          isFinite(rateLoop.omegaLpfAlpha)
        )
          params.omega_lpf_alpha = rateLoop.omegaLpfAlpha;
        if (
          typeof rateLoop.omegaLpfCutoffHz === "number" &&
          isFinite(rateLoop.omegaLpfCutoffHz)
        )
          params.omega_lpf_cutoff_hz = rateLoop.omegaLpfCutoffHz;
        if (
          typeof rateLoop.momentMaxRoll === "number" &&
          isFinite(rateLoop.momentMaxRoll)
        )
          params.moment_max_roll = rateLoop.momentMaxRoll;
        if (
          typeof rateLoop.momentMaxPitch === "number" &&
          isFinite(rateLoop.momentMaxPitch)
        )
          params.moment_max_pitch = rateLoop.momentMaxPitch;
        if (
          typeof rateLoop.momentMaxYaw === "number" &&
          isFinite(rateLoop.momentMaxYaw)
        )
          params.moment_max_yaw = rateLoop.momentMaxYaw;
        if (
          typeof rateLoop.integratorClampRoll === "number" &&
          isFinite(rateLoop.integratorClampRoll)
        )
          params.integrator_clamp_roll = rateLoop.integratorClampRoll;
        if (
          typeof rateLoop.integratorClampPitch === "number" &&
          isFinite(rateLoop.integratorClampPitch)
        )
          params.integrator_clamp_pitch = rateLoop.integratorClampPitch;
        if (
          typeof rateLoop.integratorClampYaw === "number" &&
          isFinite(rateLoop.integratorClampYaw)
        )
          params.integrator_clamp_yaw = rateLoop.integratorClampYaw;
      }
      // J-ALPHA-AUTH — alpha-hold authority operator knobs. The four aero
      // terms stay server-derived (Rule #37); only the policy knobs cross
      // the wire. Omitted when unset ⇒ bit-exact legacy (Rule #20).
      const alphaAuth = draft.control?.alphaAuth;
      if (alphaAuth) {
        if (
          typeof alphaAuth.alphaTrimFfGain === "number" &&
          isFinite(alphaAuth.alphaTrimFfGain)
        )
          params.alpha_trim_ff_gain = alphaAuth.alphaTrimFfGain;
        if (
          typeof alphaAuth.integralAuthorityQbarCoeff === "number" &&
          isFinite(alphaAuth.integralAuthorityQbarCoeff)
        )
          params.integral_authority_qbar_coeff =
            alphaAuth.integralAuthorityQbarCoeff;
        if (
          typeof alphaAuth.momentMaxQbarCoeff === "number" &&
          isFinite(alphaAuth.momentMaxQbarCoeff)
        )
          params.moment_max_qbar_coeff = alphaAuth.momentMaxQbarCoeff;
        if (
          typeof alphaAuth.alphaFfLimitRad === "number" &&
          isFinite(alphaAuth.alphaFfLimitRad)
        )
          params.alpha_ff_limit_rad = alphaAuth.alphaFfLimitRad;
      }
      // J-CTRL-ALT-HOLD — control-layer altitude-hold PID. The q̄-scheduled
      // altitude autopilot moved out of BoostAltHoldGuidance INTO the
      // pid-cascade controller (Rule #102/#104). Omitted when unset ⇒
      // bit-exact legacy (Rule #20). directFinOutput crosses as a bool.
      const altHold = draft.control?.altHold;
      if (altHold) {
        if (
          typeof altHold.kpPerQbar === "number" &&
          isFinite(altHold.kpPerQbar)
        )
          params.alt_hold_kp_per_qbar = altHold.kpPerQbar;
        if (typeof altHold.ki === "number" && isFinite(altHold.ki))
          params.alt_hold_ki = altHold.ki;
        if (typeof altHold.kd === "number" && isFinite(altHold.kd))
          params.alt_hold_kd = altHold.kd;
        if (
          typeof altHold.errNormScale === "number" &&
          isFinite(altHold.errNormScale)
        )
          params.alt_hold_err_norm_scale = altHold.errNormScale;
        if (
          typeof altHold.integralClamp === "number" &&
          isFinite(altHold.integralClamp)
        )
          params.alt_hold_integral_clamp = altHold.integralClamp;
        if (
          typeof altHold.pTermClampRad === "number" &&
          isFinite(altHold.pTermClampRad)
        )
          params.alt_hold_p_term_clamp_rad = altHold.pTermClampRad;
        if (
          typeof altHold.dTermClampRad === "number" &&
          isFinite(altHold.dTermClampRad)
        )
          params.alt_hold_d_term_clamp_rad = altHold.dTermClampRad;
        if (
          typeof altHold.kRateDamp === "number" &&
          isFinite(altHold.kRateDamp)
        )
          params.alt_hold_k_rate_damp = altHold.kRateDamp;
        if (
          typeof altHold.rateFilterBeta === "number" &&
          isFinite(altHold.rateFilterBeta)
        )
          params.alt_hold_rate_filter_beta = altHold.rateFilterBeta;
        if (
          typeof altHold.cmdLimitRad === "number" &&
          isFinite(altHold.cmdLimitRad)
        )
          params.alt_hold_cmd_limit_rad = altHold.cmdLimitRad;
        if (typeof altHold.directFinOutput === "boolean")
          params.alt_hold_direct_fin_output = altHold.directFinOutput;
      }
    }
    // LQR — Q + R diagonals (length 6 + length 3). The Pydantic
    // `_q_shape`/`_r_shape` validators reject partial/wrong-length
    // arrays with 422, so we forward only when fully authored or
    // omit entirely to fall through to C++ defaults (Q=[2,2,2,1,1,1],
    // R=[0.1,0.1,0.1]). The advanced section in GncControlCard surfaces
    // ALL 6 + 3 slots so the operator never ships a partial array.
    if (c.backend === "lqr") {
      if (
        Array.isArray(c.lqrQDiag) &&
        c.lqrQDiag.length === 6 &&
        c.lqrQDiag.every((x) => typeof x === "number" && isFinite(x) && x > 0)
      ) {
        params.lqr_q_diag = [...c.lqrQDiag];
      }
      if (
        Array.isArray(c.lqrRDiag) &&
        c.lqrRDiag.length === 3 &&
        c.lqrRDiag.every((x) => typeof x === "number" && isFinite(x) && x > 0)
      ) {
        params.lqr_r_diag = [...c.lqrRDiag];
      }
    }
    // SDRE — Q_attitude + Q_rate + R_control diagonals (each length 3) +
    // online-solve toggle (J-CTRL-SDRE). Same wizard-path forwarding as LQR
    // (Rule #101 sim-path convergence): the Pydantic validators reject
    // partial/wrong-length/non-positive arrays with 422, so each array is
    // forwarded only when fully authored, else omitted to fall through to the
    // C++ canonical default (Q_att=[10,10,10], Q_rate=[1,1,1], R=[1,1,1]). The
    // factory rolls off the roll channel regardless (Rule #104).
    if (c.backend === "sdre") {
      const sdreVec3Ok = (v: unknown): v is number[] =>
        Array.isArray(v) &&
        v.length === 3 &&
        v.every((x) => typeof x === "number" && isFinite(x) && x > 0);
      if (sdreVec3Ok(c.sdreQAttitude))
        params.sdre_q_attitude = [...c.sdreQAttitude];
      if (sdreVec3Ok(c.sdreQRate)) params.sdre_q_rate = [...c.sdreQRate];
      if (sdreVec3Ok(c.sdreRControl))
        params.sdre_r_control = [...c.sdreRControl];
      if (typeof c.sdreOnlineSolve === "boolean") {
        params.sdre_online_solve = c.sdreOnlineSolve;
      }
      // J-SDRE-TERMINAL — per-phase weight schedule.
      if (typeof c.sdrePerPhaseWeights === "boolean") {
        params.sdre_per_phase_weights = c.sdrePerPhaseWeights;
      }
      if (sdreVec3Ok(c.sdreQAttitudeTerminal))
        params.sdre_q_attitude_terminal = [...c.sdreQAttitudeTerminal];
      if (sdreVec3Ok(c.sdreQRateTerminal))
        params.sdre_q_rate_terminal = [...c.sdreQRateTerminal];
      if (sdreVec3Ok(c.sdreRControlTerminal))
        params.sdre_r_control_terminal = [...c.sdreRControlTerminal];
    }
    // J-HINF-MOMENT-MAX (2026-07-10) — H∞ per-axis moment saturation. Only
    // forwarded when the operator picked `h-infinity`; validates length 3 +
    // strictly positive so the schema never 422s the run.
    if (c.backend === "h-infinity") {
      const mm = c.hInfinityMomentMax;
      if (
        Array.isArray(mm) &&
        mm.length === 3 &&
        mm.every((x) => typeof x === "number" && isFinite(x) && x > 0)
      )
        params.h_infinity_moment_max = [...mm];
    }
    // Three-loop — inner gains (J-DFA.1) + outer accel loop
    // (J-UI-REACH-PH2.3, Jackson §VIII).
    if (c.backend === "three-loop") {
      const tl = (
        c as unknown as {
          threeLoop?: {
            kA?: number;
            kQ?: number;
            kD?: number;
            kRoll?: number;
            momentMax?: number[];
            tA?: number;
            kIA?: number;
            accelIntClamp?: number;
            qCmdMax?: number;
            accelAuthorityQbarCoeff?: number;
            accelAuthorityFloorMps2?: number;
          };
        }
      ).threeLoop;
      if (tl) {
        // J-DFA.1 — the "Design from aero" button + the catalog projection
        // (recommended_gnc.control_tuning) write kA/kQ/kD/kRoll + momentMax
        // here; forward them so the airframe-matched gains reach the C++
        // ThreeLoopAutopilot (the run path mirror of Page34Control's
        // `control-three-loop-gains`). Each undefined ⇒ C++ canonical
        // default (Rule #20 bit-exact for un-designed drafts).
        //
        // J-CTRL-3L-KROLL-ZERO (2026-07-02, Rule #100/#101 sim-path
        // convergence) — the guard is `>= 0`, NOT `> 0`. The server
        // ThreeLoopGains envelope is `ge=0` for all four gains, and
        // `k_roll = 0` is the LEGITIMATE "roll damper OFF" value that
        // low-roll-inertia / zero-roll-authority airframes (e.g. Qabthah1)
        // REQUIRE — a non-zero damper seeds divergent roll. The prior `> 0`
        // guard silently dropped catalog `kRoll = 0`, so the Live-Lab cyan
        // run fell through to the C++ default (0.05), diverged in roll near
        // t≈10 s, and tripped the g-load violation (Miss 1061 m) — while the
        // scenario_run_builder (`is not None`) + useSimStore (`isFinite`)
        // paths forwarded 0 correctly and hit the target. Only NaN/Inf/
        // negative fall through to the C++ default now (server would 422 a
        // negative anyway).
        if (typeof tl.kA === "number" && isFinite(tl.kA) && tl.kA >= 0)
          params.three_loop_k_a = tl.kA;
        if (typeof tl.kQ === "number" && isFinite(tl.kQ) && tl.kQ >= 0)
          params.three_loop_k_q = tl.kQ;
        if (typeof tl.kD === "number" && isFinite(tl.kD) && tl.kD >= 0)
          params.three_loop_k_d = tl.kD;
        if (typeof tl.kRoll === "number" && isFinite(tl.kRoll) && tl.kRoll >= 0)
          params.three_loop_k_roll = tl.kRoll;
        // moment_max is a [roll, pitch, yaw] Vector3 — forward only a
        // complete, all-finite-positive triple (Rule #13 — never a partial
        // saturation envelope that would silently clamp one axis to 0).
        if (
          Array.isArray(tl.momentMax) &&
          tl.momentMax.length === 3 &&
          tl.momentMax.every(
            (m) => typeof m === "number" && isFinite(m) && m > 0,
          )
        ) {
          params.three_loop_moment_max = [
            tl.momentMax[0],
            tl.momentMax[1],
            tl.momentMax[2],
          ];
        }
        // 0 is the legacy pure-P sentinel for tA + kIA; pass through.
        if (typeof tl.tA === "number" && isFinite(tl.tA) && tl.tA >= 0)
          params.three_loop_t_a = tl.tA;
        if (typeof tl.kIA === "number" && isFinite(tl.kIA) && tl.kIA >= 0)
          params.three_loop_k_i_a = tl.kIA;
        if (
          typeof tl.accelIntClamp === "number" &&
          isFinite(tl.accelIntClamp) &&
          tl.accelIntClamp > 0
        ) {
          params.three_loop_accel_int_clamp = tl.accelIntClamp;
        }
        if (
          typeof tl.qCmdMax === "number" &&
          isFinite(tl.qCmdMax) &&
          tl.qCmdMax >= 0
        ) {
          params.three_loop_q_cmd_max = tl.qCmdMax;
        }
        if (
          typeof tl.accelAuthorityQbarCoeff === "number" &&
          isFinite(tl.accelAuthorityQbarCoeff) &&
          tl.accelAuthorityQbarCoeff >= 0
        ) {
          params.three_loop_accel_authority_qbar_coeff =
            tl.accelAuthorityQbarCoeff;
        }
        if (
          typeof tl.accelAuthorityFloorMps2 === "number" &&
          isFinite(tl.accelAuthorityFloorMps2) &&
          tl.accelAuthorityFloorMps2 >= 0
        ) {
          params.three_loop_accel_authority_floor_mps2 =
            tl.accelAuthorityFloorMps2;
        }
      }
    }
    // J-GNC-LIVE-LAB.2.B.3 — per-backend scalar essentials for the
    // advanced controllers. Each field gates on (a) the matched
    // backend AND (b) a finite-positive value so a partial / corrupt
    // edit falls through to the C++ canonical default (Rule #13 —
    // visible-default over silent 422; the runner's
    // `IndiAutopilotParams::omega_dot_cutoff_hz`/`SmcAutopilotParams::eta`/
    // `LinearMpcAutopilotParams::attitude_integral_gain` are the
    // canonical fallbacks).
    if (c.backend === "dynamic-inversion" && c.indi) {
      const v = c.indi.omegaDotCutoffHz;
      if (typeof v === "number" && isFinite(v) && v > 0)
        params.indi_omega_dot_cutoff_hz = v;
      // J-GNC-LIVE-LAB.CONTROL-ADV-MORE — INDI saturation + DAL-B
      // throw switch (in-card advanced section).
      const indi = c.indi as {
        momentMaxRoll?: number;
        momentMaxPitch?: number;
        momentMaxYaw?: number;
        throwOnSingularG?: boolean;
      };
      if (
        typeof indi.momentMaxRoll === "number" &&
        isFinite(indi.momentMaxRoll) &&
        indi.momentMaxRoll > 0
      )
        params.indi_moment_max_roll = indi.momentMaxRoll;
      if (
        typeof indi.momentMaxPitch === "number" &&
        isFinite(indi.momentMaxPitch) &&
        indi.momentMaxPitch > 0
      )
        params.indi_moment_max_pitch = indi.momentMaxPitch;
      if (
        typeof indi.momentMaxYaw === "number" &&
        isFinite(indi.momentMaxYaw) &&
        indi.momentMaxYaw > 0
      )
        params.indi_moment_max_yaw = indi.momentMaxYaw;
      if (typeof indi.throwOnSingularG === "boolean")
        params.indi_throw_on_singular_g = indi.throwOnSingularG;
    }
    if (c.backend === "sliding-mode-control" && c.smc) {
      const v = c.smc.eta;
      if (typeof v === "number" && isFinite(v) && v > 0) params.smc_eta = v;
      // J-GNC-LIVE-LAB.CONTROL-ADV-MORE — SMC per-axis K + Φ
      // (Vector3 robust gain + boundary layer). Each undefined ⇒
      // C++ default {K=5, Φ=0.1}.
      const smc = c.smc as {
        kRoll?: number;
        kPitch?: number;
        kYaw?: number;
        phiRoll?: number;
        phiPitch?: number;
        phiYaw?: number;
        momentMaxRoll?: number;
        momentMaxPitch?: number;
        momentMaxYaw?: number;
      };
      if (typeof smc.kRoll === "number" && isFinite(smc.kRoll) && smc.kRoll > 0)
        params.smc_k_roll = smc.kRoll;
      if (
        typeof smc.kPitch === "number" &&
        isFinite(smc.kPitch) &&
        smc.kPitch > 0
      )
        params.smc_k_pitch = smc.kPitch;
      if (typeof smc.kYaw === "number" && isFinite(smc.kYaw) && smc.kYaw > 0)
        params.smc_k_yaw = smc.kYaw;
      if (
        typeof smc.phiRoll === "number" &&
        isFinite(smc.phiRoll) &&
        smc.phiRoll > 0
      )
        params.smc_phi_roll = smc.phiRoll;
      if (
        typeof smc.phiPitch === "number" &&
        isFinite(smc.phiPitch) &&
        smc.phiPitch > 0
      )
        params.smc_phi_pitch = smc.phiPitch;
      if (
        typeof smc.phiYaw === "number" &&
        isFinite(smc.phiYaw) &&
        smc.phiYaw > 0
      )
        params.smc_phi_yaw = smc.phiYaw;
      if (
        typeof smc.momentMaxRoll === "number" &&
        isFinite(smc.momentMaxRoll) &&
        smc.momentMaxRoll >= 0
      )
        params.smc_moment_max_roll = smc.momentMaxRoll;
      if (
        typeof smc.momentMaxPitch === "number" &&
        isFinite(smc.momentMaxPitch) &&
        smc.momentMaxPitch >= 0
      )
        params.smc_moment_max_pitch = smc.momentMaxPitch;
      if (
        typeof smc.momentMaxYaw === "number" &&
        isFinite(smc.momentMaxYaw) &&
        smc.momentMaxYaw >= 0
      )
        params.smc_moment_max_yaw = smc.momentMaxYaw;
    }
    if (c.backend === "linear-mpc" && c.lmpc) {
      const v = c.lmpc.attitudeIntegralGain;
      // LMPC integral gain is the ONLY one where 0 is a valid + meaningful
      // value (= "bypass the integral output trim", explicit). Send it
      // through even when 0, but drop NaN/Inf/negative.
      if (typeof v === "number" && isFinite(v) && v >= 0)
        params.lmpc_attitude_integral_gain = v;
      // J-GNC-LIVE-LAB.CONTROL-ADV-MORE — LMPC integral clamps per
      // axis + leak rate. Each undefined ⇒ C++ default {clamp=1, leak=0}.
      const lmpc = c.lmpc as {
        attitudeIntegralClampRoll?: number;
        attitudeIntegralClampPitch?: number;
        attitudeIntegralClampYaw?: number;
        attitudeIntegralLeakHz?: number;
      };
      if (
        typeof lmpc.attitudeIntegralClampRoll === "number" &&
        isFinite(lmpc.attitudeIntegralClampRoll) &&
        lmpc.attitudeIntegralClampRoll > 0
      )
        params.lmpc_attitude_integral_clamp_roll =
          lmpc.attitudeIntegralClampRoll;
      if (
        typeof lmpc.attitudeIntegralClampPitch === "number" &&
        isFinite(lmpc.attitudeIntegralClampPitch) &&
        lmpc.attitudeIntegralClampPitch > 0
      )
        params.lmpc_attitude_integral_clamp_pitch =
          lmpc.attitudeIntegralClampPitch;
      if (
        typeof lmpc.attitudeIntegralClampYaw === "number" &&
        isFinite(lmpc.attitudeIntegralClampYaw) &&
        lmpc.attitudeIntegralClampYaw > 0
      )
        params.lmpc_attitude_integral_clamp_yaw = lmpc.attitudeIntegralClampYaw;
      // 0 is the pure-integrator sentinel for leak; pass through.
      if (
        typeof lmpc.attitudeIntegralLeakHz === "number" &&
        isFinite(lmpc.attitudeIntegralLeakHz) &&
        lmpc.attitudeIntegralLeakHz >= 0
      )
        params.lmpc_attitude_integral_leak_hz = lmpc.attitudeIntegralLeakHz;
    }
    if (Object.keys(params).length > 0) req.control_params = params;
  }
  // J-GNC-LIVELAB-PARITY (2026-06-17) — Static⟷Schedule control mode.
  // The GncControlCard's gain-mode toggle writes `gnc.draft.control.
  // gainScheduleEnabled`, and Stage 4 (useSimStore.startMockRun) forwards it
  // as the TOP-LEVEL `gain_schedule_enabled` wire (NOT inside control_params).
  // The Live Lab dropped it, so flipping the toggle had no effect on the cyan
  // run — the operator believed they A/B-tested static-vs-scheduled gains but
  // both runs used the server's legacy auto-install behavior. Mirror Stage 4's
  // binary operator semantics (server-side, scoped to the controller):
  //   false/legacy undefined ⇒ STATIC (scalar gains fly; suppress sidecars);
  //   true                   ⇒ SCHEDULED (the Mach×altitude table drives the
  //                            controller).
  // The backend still accepts omitted flags from old clients, but the current
  // authoring surface never emits an ambiguous catalog-policy mode.
  // `true` is stronger than an intent toggle: it is permission to install a
  // concrete authored table. Do not send it until the schedule store has a
  // table bound to this exact rocket/controller identity. This prevents a
  // missing table (or a stale table from the prior rocket) from masquerading
  // as a runnable mode; the thrown message reaches the Live Lab error banner
  // and clears stale KPIs through queueCurrentRun (Rules #13/#73).
  const gainScheduleEnabled = (
    draft.control as { gainScheduleEnabled?: boolean } | undefined
  )?.gainScheduleEnabled;
  if (!isFusedReserve.value) {
    if (gainScheduleEnabled === true) {
      const scheduleRocketId = resolveLineagePresetId(vehicle.draft);
      const controllerKind = draft.control?.backend ?? "";
      if (
        scheduleRocketId === null ||
        !gainSchedule.isRunnableFor(scheduleRocketId, controllerKind)
      ) {
        throw new Error(
          t("gncControlCard.scheduleNotRunnable", {
            rocket: scheduleRocketId ?? "—",
            controller: controllerKind || "—",
          }),
        );
      }
      req.gain_schedule_enabled = true;
    } else {
      req.gain_schedule_enabled = false;
    }
  }
  // J-GNC-LIVELAB-PARITY (2026-06-17) — Stage 2.1 mission regime. Stage 4
  // forwards `mission.draft.missionType`; the server derives a regime-matched
  // homing chain (intercept→pn, glide→glide, cruise→cruise → three-loop →
  // fins) ONLY when the operator authored NO GNC config at all (the server's
  // `explicit_gnc` guard includes navigation/guidance/control/allocation
  // backends AND `guidance_program`) AND a target is present. So forwarding it
  // here NEVER overrides an operator-authored program/backend — it is inert in
  // the tuning scenario — but it CLOSES the parity gap where an intercept/
  // glide/cruise mission with a target but untouched GNC flew open-loop in the
  // Live Lab while Stage 4 derived the homing chain. Honest omission (Rule #36):
  // forward only when non-null (null ≡ absent server-side ⇒ open-loop).
  if (mission.draft.missionType != null) {
    req.mission_type = mission.draft.missionType;
  }
  // J-LIVELAB-SUCCESS-CRITERIA — Rule #16 + #101 closure. The operator
  // authors success gates on Stage 2.5/2.9 (miss distance, target radius,
  // time-of-flight and terminal velocity). useSimStore
  // (Stage 4) forwards these but the Live Lab dropped them, so the cyan
  // run's verdict (hit/miss) was computed without the operator's gates.
  // Mirror useSimStore's derivation from mission.draft (Rule #23 — one
  // logic, no divergence). Each null ⇒ no gate (Rule #20 bit-exact).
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
  const stationaryCepM =
    mission.draft.target?.type === "stationary" &&
    Number.isFinite(mission.draft.target.cep_m) &&
    mission.draft.target.cep_m > 0
      ? mission.draft.target.cep_m
      : null;
  const areaCircleRadiusM =
    mission.draft.target?.type === "area" &&
    mission.draft.target.shape === "circle" &&
    Number.isFinite(mission.draft.target.geometry?.[2]) &&
    (mission.draft.target.geometry[2] as number) > 0
      ? (mission.draft.target.geometry[2] as number)
      : null;
  req.success_radius_m =
    explicitSuccessRadiusM ?? stationaryCepM ?? areaCircleRadiusM ?? null;
  req.target_radius_m =
    mission.draft.target?.type === "stationary" &&
    Number.isFinite(mission.draft.target.radius_m) &&
    mission.draft.target.radius_m > 0
      ? mission.draft.target.radius_m
      : areaCircleRadiusM;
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
  req.success_tof_s = explicitSuccessTofS ?? stationaryTotS ?? null;
  req.min_terminal_velocity_mps =
    missionSuccess?.success?.min_terminal_velocity_mps != null &&
    Number.isFinite(missionSuccess.success.min_terminal_velocity_mps) &&
    (missionSuccess.success.min_terminal_velocity_mps as number) > 0
      ? (missionSuccess.success.min_terminal_velocity_mps as number)
      : null;
  // J-FAULT.LIVE-LAB-WIRE (2026-06-29) — Rule #16 Runtime Reach + Rule
  // #99 Input Influence closure. The GncFaultInjectionPanel writes 10
  // fault categories into `gnc.draft.*Fault`, but buildCurrentRequest
  // previously forwarded NONE of them, so the cyan (live) curve flew
  // fault-free regardless of operator intent — the entire panel was
  // "theater" on this path. Mirror useSimStore.startMockRun's fault
  // forwarding verbatim (Rule #23 — one wire shape, no divergence).
  // Sensor faults are already covered by the `req.sensors` assignment
  // above (the full SensorSelectionSpec includes the `faults` holder).
  // Each `?? null` keeps the bit-exact baseline when no fault is armed
  // (Rule #20).
  req.actuator_faults = gnc.draft.allocation?.faults ?? null;
  req.engine_faults = gnc.draft.engineFaults ?? null;
  req.pogo_fault = gnc.draft.pogoFault ?? null;
  req.fcs_fault = gnc.draft.fcsFault ?? null;
  req.comms_fault = gnc.draft.commsFault ?? null;
  req.power_fault = gnc.draft.powerFault ?? null;
  req.environment_fault = gnc.draft.environmentFault ?? null;
  req.recontact_fault = gnc.draft.recontactFault ?? null;
  req.plume_impingement_fault = gnc.draft.plumeImpingementFault ?? null;
  req.tumble_fault = gnc.draft.tumbleFault ?? null;
  req.separation_fault = gnc.draft.separationFault ?? null;
  // J-PIPELINE.E2E.13.2 — the signed ParameterStore is the only authority.
  // Missing/wrongly-typed rows fail loudly; local numeric fallbacks are
  // forbidden because they would make the displayed value differ from the
  // rate that actually executes (Rules #3/#13/#16/#101).
  if (!params.loaded) {
    throw new SchedulerRateContractError([
      "ParameterStore was not loaded before RunRequest construction",
    ]);
  }
  req.scheduler_rates = resolveSignedSchedulerRates();
  // One shared design-case projection is applied AFTER the canonical mission,
  // vehicle and GNC request is complete. The naked reference uses the same
  // helper inside useGncLiveComparison, so both curves always fly the same
  // experimental geometry while the signed SimulationScenarioDraft remains untouched.
  const designRequest = lab.applyDesignCase(req);
  req.run_purpose = designRequest.run_purpose;
  req.design_case = designRequest.design_case;
  Object.assign(req, designRequest);
  Object.assign(req, applyGncModeAuthority(req));
  return req;
}

/**
 * J-GNC-LIVE-LAB.SIM-SETTINGS-GATE — the operator confirmed the numerical
 * settings gate. Persist the choice (which reveals the Lab via
 * `lab.simSettingsConfirmed`) and mirror the settings into the Stage-4 run
 * config.
 *
 * J-GNC-REF-MANUAL — the naked-sim reference is NO LONGER fired here.
 * Confirming the gate only reveals the Lab; the operator generates the
 * reference baseline explicitly via the "Generate reference" button
 * (`runReferenceNow`), in both editable and catalog-reference modes.
 */
function onConfirmSimSettings(settings: GncSimSettings): void {
  let rates: simApi.SchedulerRatesRequest;
  try {
    rates = resolveSignedSchedulerRates();
    schedulerContractError.value = null;
  } catch (error) {
    schedulerContractError.value =
      error instanceof SchedulerRateContractError
        ? error.issues.join("; ")
        : String(error);
    return;
  }
  const compatibleDtS = schedulerCompatibleDtS(settings.dtS, rates);
  if (Math.abs(compatibleDtS - settings.dtS) > 1e-15) {
    schedulerDtAdjustedFromS.value = settings.dtS;
    lab.simSettings = { ...settings, dtS: compatibleDtS };
    lab.reopenSimSettings();
    return;
  }
  schedulerDtAdjustedFromS.value = null;
  lab.confirmSimSettings(settings);
  syncStage4RunConfigFromGncSettings(lab.simSettings);
}

async function retrySchedulerContract(): Promise<void> {
  schedulerContractError.value = null;
  await params.refresh(true);
  if (!params.loaded) {
    schedulerContractError.value =
      params.initError ??
      "ParameterStore scheduler contract could not be loaded";
    return;
  }
  reconcileSchedulerRatesWithSimDt();
}

/**
 * J-GNC-REF-MANUAL — the operator-triggered naked-sim reference run. This
 * replaces the on-entry auto-run: entering the GNC no longer draws the
 * baseline automatically. In catalog-reference (locked) mode the button runs
 * the read-only analysis (reference + catalog controller acceptance metrics);
 * in the editable path it runs the naked-sim reference only. Guarded against
 * double-fire while a reference run is already in flight.
 */
async function runReferenceNow(): Promise<void> {
  if (lab.runningReference || lab.loadingReference) return;
  if (isCatalogWorkspaceLocked.value) {
    await runReferenceForCatalogAnalysis();
  } else {
    await runReferenceWhenRunSourceReady();
  }
}

async function ensureRunSourceReady(): Promise<boolean> {
  if (runSourceReadyPromise) return runSourceReadyPromise;
  const inFlight = (async () => {
    if (!isWizardLocked.value) {
      try {
        await prepareEditableGncRunSource();
      } catch {
        return false;
      }
    }
    const results = await Promise.all([
      vehicle.rehydrateServerRecord(),
      mission.rehydrateServerRecord(),
      gnc.serverId !== null
        ? gnc.rehydrateServerRecord()
        : Promise.resolve(true),
    ]);
    return results.every(Boolean);
  })();
  runSourceReadyPromise = inFlight;
  try {
    return await inFlight;
  } finally {
    // Coalesce concurrent refreshes only. A later explicit reference run must
    // be allowed to refresh the signed upstream records again.
    if (runSourceReadyPromise === inFlight) runSourceReadyPromise = null;
  }
}

/**
 * Rule #70/#81 run-authority gate.
 *
 * Creating a record can schedule a catch-up PATCH, and every card edit queues
 * an 800 ms debounced PATCH. A Generate/Run click must drain both that timer
 * and any request already in flight before any rehydrate or `/api/runs` POST;
 * otherwise the GET can overwrite the visible draft with stale server bytes.
 */
async function prepareEditableGncRunSource(): Promise<void> {
  if (isWizardLocked.value) return;
  await gnc.ensureCreated();
  if (gnc.serverId === null) {
    throw new Error(
      gnc.lastError ?? "the GNC draft record could not be created",
    );
  }
  const flushOk = await gnc.flush();
  if (!flushOk) {
    throw new Error(gnc.lastError ?? "the pending GNC save failed");
  }
}

async function runReferenceWhenRunSourceReady(): Promise<void> {
  if (isCatalogWorkspaceLocked.value) return;
  const ready = await ensureRunSourceReady();
  if (!ready) {
    lab.referenceTrajectory = null;
    lab.referenceLabel = "";
    lab.referenceError = new Error(
      "Could not refresh the signed vehicle/mission/GNC records before building the reference run. Reload or restore backend connectivity, then run again.",
    );
    return;
  }
  await lab.runReference();
}

// J-GNC-CATALOG-ANALYSIS (Option A) — the READ-ONLY analysis run for
// catalog-reference. `runReferenceWhenRunSourceReady` bails on `isWizardLocked`
// (the editable-Lab path); this sibling runs the reference AND the catalog
// controller so the LOCKED view shows the catalog GNC's real 8 acceptance
// metrics instead of an empty chart. The GNC draft is the catalog's own
// recommended stack (loaded on entry, never seeded here), so
// `buildCurrentRequest()` runs the catalog controller as-authored. Read-only:
// no draft mutation + no `gnc.ensureCreated()` (ensureRunSourceReady skips it
// while locked) — the run pins the signed catalog vehicle + preset exactly
// like the editable path. Mirrors the mission Option-A: run/analysis works,
// data stays read-only (fork to tune).
async function runReferenceForCatalogAnalysis(): Promise<void> {
  const ready = await ensureRunSourceReady();
  if (!ready) {
    lab.referenceTrajectory = null;
    lab.referenceLabel = "";
    lab.referenceError = new Error(
      "Could not refresh the signed vehicle/mission records before building the catalog analysis run. Reload or restore backend connectivity.",
    );
    return;
  }
  await lab.runReference();
  // Rule #100 / lineage authority: a locked catalog reference is executed by
  // the backend's Scenario -> RunRequest projection.  Rebuilding the same
  // scenario independently in TypeScript caused the catalog's derived
  // geodetic display seed to replace its authoritative relative execution
  // target (3500 m), producing 28.480 m here while backend replay produced
  // 21.543 m.  Keep the local request only as the pending/display snapshot;
  // the bytes that fly are built and dispatched atomically by the server.
  const scenarioId =
    scenarioStore.currentScenarioId ?? scenarioStore.currentScenarioMeta?.id;
  if (!scenarioId) {
    lab.currentError = new Error(
      "Catalog analysis cannot run because the active scenario identity is missing.",
    );
    return;
  }
  const adoptedMissionId =
    adoptedMissionReferenceBinding.value === null
      ? undefined
      : mission.serverId;
  if (
    adoptedMissionReferenceBinding.value !== null &&
    adoptedMissionId == null
  ) {
    lab.currentError = new Error(
      "Catalog analysis cannot bind the adopted reference because the durable Mission identity is missing.",
    );
    return;
  }
  await lab.runCurrent(buildCurrentRequest(), {
    identityKey: `catalog-scenario:${scenarioId}`,
    dispatch: async (signal, transport) => {
      const runTransport = transport ?? {
        operationGroup: simApi.createRunOperationId("gnc-live-lab-scenario"),
        responseProfile: "full" as const,
      };
      const replay = await scenarioStore.run(
        scenarioId,
        {
          missionId: adoptedMissionId ?? undefined,
          roundEarthGravityModel:
            gncSimGateIntegrationFrame.value === "ecef"
              ? (lab.simSettings.roundEarthGravityModel ??
                DEFAULT_ROUND_EARTH_GRAVITY_MODEL)
              : undefined,
        },
        {
          signal,
          operationGroup: runTransport.operationGroup,
          responseProfile: runTransport.responseProfile,
        },
      );
      if (!replay.runResponse) {
        throw new Error(
          `Catalog scenario ${scenarioId} returned no run response.`,
        );
      }
      return replay.runResponse;
    },
  });
}

// F-FE-1/2 (J-GNC-STRUCT.1, Rule #94 #1 — sensible starting point) — seed the
// verified per-rocket combo as the STARTING POINT on a fresh stack, so a
// from-scratch operator opens Stage 3 with the vetted nav/control/allocation/
// guidance pre-filled instead of every backend null. One-shot + fresh-guarded:
//   * `_recommendedSeedAttempted` makes it fire at most once per mount.
//   * `gnc.isStackFresh` short-circuits BEFORE the fetch so a returning /
//     edited operator pays no network cost (fast path) and is never clobbered.
//   * `gnc.seedFromRecommendedIfFresh` re-checks freshness inside the store
//     (defensive against an edit landing during the await) and lands the draft
//     exactly on its baseline (zero phantom diffs — Rule #34 sandbox).
// The fetch error is intentionally non-fatal here: the operator simply starts
// from null, and the loud error + Retry surface is owned by the
// `<RecommendedGncCard>` in the Review section (Rule #13 — the failure is
// surfaced there, not swallowed system-wide).
let _recommendedSeedAttempted = false;
async function maybeSeedRecommended(): Promise<void> {
  if (_recommendedSeedAttempted) return;
  _recommendedSeedAttempted = true;
  const presetId = resolveLineagePresetId(vehicle.draft);
  if (!presetId) return; // authored-from-scratch vehicle → no verified combo
  // Editable draft: seed the verified combo only on a FRESH stack (never
  // clobber operator edits — Rule #34 sandbox). Locked catalog reference: the
  // draft is read-only and MUST mirror the catalog's `recommended_gnc` so
  // `buildCurrentRequest` carries the SAME guidance params the catalog's
  // acceptance verdict was measured with (J-QABTHAH1-LOCKED-SEED, Rule
  // #99/#101 convergence with the backend `hydrate_catalog_reference`). Pre-
  // fix the locked path returned early here, so the Live-Lab "YOUR DESIGN"
  // run flew with EMPTY guidance (the draft was never seeded when locked —
  // `update()` is rejected while locked) → the catalog's own hit (Qabthah1
  // boost-alt-hold PID → 2.7 m) was unreproducible until the operator forked
  // (unlocks → seed) or opened the guidance page (`applyRecommended`).
  if (!isCatalogWorkspaceLocked.value && !gnc.isStackFresh) return;
  try {
    const rec = await fetchRecommendedGnc(presetId);
    if (!rec) return;
    if (isCatalogWorkspaceLocked.value) {
      // Hydration of the read-only run source (force-applied, bypasses the
      // authoring lock which blocks operator EDITS only) — lands exactly on
      // the baseline so the locked GNC cards show the real verified stack and
      // the run reproduces the catalog trajectory.
      gnc.hydrateLockedRunSource(rec);
    } else {
      gnc.seedFromRecommendedIfFresh(rec);
    }
  } catch {
    // allow-silent-except: the RecommendedGncCard (Review section) re-fetches
    // and surfaces the real error LOUD with a Retry (Rule #13). Auto-seed is a
    // best-effort starting-point convenience; on failure the operator authors
    // from null exactly as before this fix.
  }
}

function onFloatingWorkbenchResize(): void {
  clampActiveInspector();
}

function stopFloatingWorkbenchInteractions(): void {
  window.removeEventListener("keydown", onWorkbenchShortcut);
  window.removeEventListener("resize", onFloatingWorkbenchResize);
  floatingResizeObserver?.disconnect();
  floatingResizeObserver = null;
  finishPointerInteraction();
}

onMounted(async () => {
  window.addEventListener("keydown", onWorkbenchShortcut);
  window.addEventListener("resize", onFloatingWorkbenchResize);
  // System default: every new GNC Live-Lab visit starts in Auto. Manual is a
  // temporary operator choice for the current visit and must not leak across
  // route re-entry through the singleton Pinia store.
  lab.restoreDefaultRunMode();
  // F-FE-6/7 (Rule #23 consistency) — stamp the GNC draft's createdAt on
  // first stage entry, exactly like the 6 sibling wizard layouts
  // (Vehicle/Mission/Sim/Burn/Validate/Hardware) do onMounted. Pre-fix
  // GncFlowView was the lone wizard that never called ensureCreated, so GNC
  // drafts shipped with a null createdAt (the method existed but was an
  // orphan — no caller). Idempotent: only stamps when createdAt is unset.
  // J-R7.RULE70.GNC — now also creates a server-side draft record for OCC.
  await ensureInitialGncRunSourceReady();
  if (!viewActive) return;
  // Scheduler rates are part of every current-run authority closure, not a
  // lazy side effect of opening the Flight Params inspector. Loading them
  // before watcher installation guarantees that every RunRequest carries the
  // signed values and that a missing contract blocks dispatch loudly.
  await params.refresh();
  if (!viewActive) return;
  if (!params.loaded) {
    schedulerContractError.value =
      params.initError ??
      "ParameterStore scheduler contract could not be loaded";
    return;
  }
  if (!reconcileSchedulerRatesWithSimDt()) return;
  // M6 — reset the session run-budget meter on stage entry so the count
  // reflects THIS visit, not a cumulative all-time total across re-mounts.
  lab.resetRunBudget();
  // F-FE-1/2 — seed the verified combo as the starting point BEFORE the first
  // reference run so it integrates the vetted stack (not the null default).
  // Awaited: a fresh operator pays one cheap GET; a returning operator
  // short-circuits inside maybeSeedRecommended (no fetch) so the await
  // resolves immediately. For the settings-gate path the seed has already
  // completed here (onMounted fires on mount, long before the operator clicks
  // موافق), so onConfirmSimSettings's runReference uses the seeded draft.
  await maybeSeedRecommended();
  if (!viewActive) return;
  // Legacy records predate the discrete-command section. Materialize the
  // typed system default once on an editable draft, before validation or any
  // reference/current run. Signed history is never rewritten; its Fork action
  // seeds the new unsigned child in useGncStore instead.
  if (
    gnc.signedAt === null &&
    !gnc.isAuthoringLocked &&
    gncDiscreteCommandsAreUninitialized(
      gnc.draft.discreteCommands,
      vehicle.draft,
    )
  ) {
    gnc.update({
      discreteCommands: initializeGncDiscreteCommands(
        gnc.draft.discreteCommands,
        vehicle.draft,
      ),
    });
  }
  // The run builder is fail-closed until this authoritative server verdict
  // lands. It uses the executable C++ command-domain contracts, so the first
  // automatic/manual run can never race an incompatible draft into C++.
  await gnc.validate();
  if (!viewActive) return;
  // Reconcile the canonical current RunRequest only after vehicle + mission +
  // GNC rehydrate and recommended-stack seeding finish. This prevents a hybrid
  // pre-rehydrate request from racing the real one. The watcher observes every
  // reactive dependency read by buildCurrentRequest (vehicle, mission, GNC,
  // sim settings, parameters), and its immediate pass detects changes made
  // while this route was closed. A signed operator vehicle is read-only but
  // still gets automatic current-run reconciliation after vehicle/mission
  // re-signing; only a pristine catalog-reference stays explicit/read-only.
  if (!isCatalogReference.value) {
    lab.wireWatchers(buildCurrentRequest, 1000, prepareEditableGncRunSource);
  }
  // J-GNC-REF-MANUAL — the reference run is NO LONGER auto-fired on entry
  // (neither on the settings-gate confirm nor on a re-mount). Entering the
  // GNC leaves the baseline empty until the operator clicks "Generate
  // reference" (`runReferenceNow`). In catalog-reference mode we still
  // auto-confirm the current sim settings so the Lab cockpit renders
  // immediately (the gate is an operational control, not the reference run);
  // the read-only analysis then runs on the operator's explicit button press.
  if (isCatalogWorkspaceLocked.value) {
    lab.confirmSimSettings(lab.simSettings);
  }
});

// M4 — auto-open the inspector section that owns the field which
// caused a 422 error, so the operator sees the offending panel
// immediately without having to guess which section to open
// (Rule #13 + #94).
watch(
  () => lab.errorSectionId,
  (sectionId) => {
    if (sectionId) onGotoErrorSection(sectionId);
  },
);

// J-GNC-LIVE-LAB.TEARDOWN-RACE — cancel in-flight runs the MOMENT navigation
// begins. App.vue wraps the route in a cross-fade `<Transition>` (no out-in),
// so the leaving GNC view stays mounted for the whole ~200 ms fade and its
// `onBeforeUnmount` fires only AFTER the fade completes. A run resolving DURING
// that fade would write trajectory refs into a leaving component and crash the
// patch (Vue "Cannot read properties of null"). `onBeforeRouteLeave` runs at
// navigation start — before the fade — so the cancel lands in time.
onBeforeRouteLeave(() => {
  viewActive = false;
  stopFloatingWorkbenchInteractions();
  lab.unwireWatchers();
  lab.cancelInFlight();
});

onBeforeUnmount(() => {
  viewActive = false;
  stopFloatingWorkbenchInteractions();
  gnc.setValidationContext(null);
  // Belt-and-suspenders: also cancel on the actual unmount (covers teardown
  // paths that don't go through a route leave, e.g. HMR / parent v-if).
  lab.cancelInFlight();
  // Allow a clean re-mount in HMR / tests / SPA navigations. The
  // store keeps its trajectory state — only the watcher registration
  // resets so a future `wireWatchers` call wires fresh listeners.
  lab.unwireWatchers();
});
</script>

<template>
  <!--
    Single-viewport cockpit shell. The page owns no vertical document
    scroll here: the command strip is fixed in the shell, the shortcut
    hint bar stays compact, each floating tool scrolls internally, and
    the flight canvas owns its own chart scroll if needed.
  -->
  <!--
    J-GNC-LIVE-LAB.SIM-SETTINGS-GATE — the FIRST surface the operator
    sees. While `simSettingsConfirmed` is false, ONLY the settings gate
    renders (the operator's explicit request: "أول ما افتح الجي ان سي لا
    يظهر إلا إعدادات المحاكاة"). Clicking موافق persists the settings,
    fires the reference run, and reveals the full Lab below.
  -->
  <div class="min-w-0 max-w-full space-y-3 overflow-x-hidden">
    <ScenarioModeBanner v-if="isCatalogWorkspaceLocked" />
    <GncSimSettingsGate
      v-if="!lab.simSettingsConfirmed || !params.loaded"
      :key="`gnc-sim-settings-${lab.simSettings.dtS}-${schedulerDtAdjustedFromS ?? 'none'}`"
      :initial="lab.simSettings"
      :has-launch-latitude="gncSimGateHasLaunchLatitude"
      :integration-frame="gncSimGateIntegrationFrame"
      :scheduler-adjusted-from-s="schedulerDtAdjustedFromS"
      :scheduler-contract-error="schedulerContractError"
      @confirm="onConfirmSimSettings"
      @retry-scheduler="retrySchedulerContract"
    />
    <div
      v-else
      class="flex h-[calc(100vh-3rem)] min-h-0 w-full max-w-full flex-col overflow-hidden"
      data-testid="gnc-cockpit-shell"
    >
      <McapReferencePicker
        :open="pickerOpen"
        @close="onPickerClose"
        @loaded="onPickerLoaded"
      />

      <header
        ref="secondaryActionsRef"
        class="gnc-command-strip relative z-50 h-auto shrink-0 overflow-visible border-b border-line/70 bg-graphite/95"
        data-testid="gnc-command-strip"
        :data-execution-context="operatorViewModel.executionContext"
        :data-time-basis="operatorViewModel.timeBasis"
        data-command-authority="design-only"
        data-live-link-authority="none"
        data-recording-authority="none"
        :data-replay-mode="
          operatorViewModel.executionContext === 'replay'
            ? 'read-only'
            : 'not-applicable'
        "
        @keydown.esc="onCommandDeckEscape"
      >
        <div class="min-w-0" data-testid="gnc-command-status-rail">
          <GncOperatorStatusBar
            data-testid="gnc-command-identity"
            :aria-label="t('gncFlowView.subtitle')"
            :model="operatorViewModel"
            :active-work-mode="activeWorkMode"
            :miss-label="missLabel"
            :miss-text="missText"
            :apogee-text="apogeeText"
            :details-open="commandDetailsOpen"
            @axis-activate="onAxisActivate"
            @details-toggle="onCommandDetailsToggle"
          >
            <!-- Extracted child contract: GncOperatorStatusBar owns
                 data-testid="gnc-command-kpis" with the responsive
                 basis-full xl:basis-auto KPI/axis region. -->
            <template #scenario>
              <span class="contents" data-testid="gnc-command-status-group">
                <ScenarioModeBanner inline />
              </span>
            </template>

            <template #disclosures>
              <span
                class="inline-flex max-w-[8rem] items-center gap-1 truncate border border-line bg-graphite-panel px-1.5 py-0.5 text-xs text-text-muted"
                data-rule-88-banner
                :data-source="kpiSourceVariant"
                :aria-label="`Rule 88 — source: ${kpiSourceLabel}`"
                >{{ kpiSourceLabel }}</span
              >
              <span
                v-if="kpiAeroSynthetic"
                class="inline-flex max-w-[9rem] items-center gap-1 truncate border border-amber-700/40 bg-amber-900/[0.08] px-1.5 py-0.5 text-xs text-amber-200"
                data-rule-85-banner
                role="region"
                :aria-label="t('gncLiveLab.kpiDisclosureRule85Aria')"
              >
                <AlertTriangle
                  :size="9"
                  :stroke-width="1.6"
                  aria-hidden="true"
                />
                <span>{{ t("gncLiveLab.kpiDisclosureRule85") }}</span>
              </span>
              <span
                v-if="kpiVehicleMismatched"
                class="inline-flex items-center gap-1 border border-danger/60 bg-danger/10 px-1.5 py-0.5 text-xs text-danger animate-pulse"
                data-rule-89-banner
                role="alert"
                aria-live="assertive"
                :aria-label="t('gncLiveLab.kpiDisclosureRule89Aria')"
              >
                <AlertTriangle
                  :size="9"
                  :stroke-width="1.6"
                  aria-hidden="true"
                />
                <span>{{ t("gncLiveLab.kpiDisclosureRule89") }}</span>
              </span>
              <span
                class="inline-flex max-w-[9rem] items-center gap-1 truncate border border-line bg-graphite-panel px-1.5 py-0.5 text-xs text-text-muted"
                data-rule-95-banner
                :aria-label="t('gncLiveLab.kpiDisclosureRule95Aria')"
                >{{ t("gncLiveLab.kpiDisclosureRule95") }}</span
              >
            </template>

            <template #navigation>
              <GncWorkModeNav
                :model="operatorViewModel"
                :active-mode="activeWorkMode"
                @select="selectWorkMode"
              />
            </template>

            <template #primary-actions>
              <div
                class="flex min-w-0 flex-nowrap items-center justify-end gap-0.5 text-xs xl:gap-1.5"
                data-testid="gnc-run-mode-controls"
                data-mobile-lane="commands"
              >
                <button
                  type="button"
                  class="inline-flex h-11 w-11 shrink-0 items-center justify-center gap-1.5 rounded-sm border border-accent/60 bg-accent/[0.08] px-0 font-semibold text-accent transition-colors hover:bg-accent/15 focus:outline-none focus-visible:ring-2 focus-visible:ring-accent focus-visible:ring-offset-1 focus-visible:ring-offset-graphite-deeper sm:w-auto sm:px-2.5 xl:h-7"
                  :aria-pressed="activeInspectorSection === 'review'"
                  :aria-label="t('gncFlowView.reviewAndSign')"
                  :title="t('gncFlowView.reviewAndSign')"
                  :aria-controls="
                    activeInspectorSection === 'review'
                      ? 'gnc-inspector-panel-review'
                      : undefined
                  "
                  data-testid="gnc-open-review"
                  @click="showSection('review')"
                >
                  <CheckCircle2
                    :size="12"
                    :stroke-width="1.7"
                    aria-hidden="true"
                  />
                  <span class="hidden sm:inline">{{
                    t("gncFlowView.reviewAndSign")
                  }}</span>
                </button>
                <button
                  v-if="requiresSignedVehicleReview"
                  type="button"
                  class="inline-flex h-11 w-11 shrink-0 items-center justify-center gap-1.5 rounded-sm border border-accent bg-accent px-0 font-semibold text-graphite-deeper shadow-[0_0_0_1px_rgba(80,190,220,0.12),0_0_14px_rgba(80,190,220,0.12)] transition-colors hover:bg-accent/90 focus:outline-none focus-visible:ring-2 focus-visible:ring-accent focus-visible:ring-offset-1 focus-visible:ring-offset-graphite-deeper sm:w-auto sm:px-2.5 xl:h-7"
                  :aria-label="t('gncLiveLab.reviewSignedVehicle')"
                  :title="t('gncLiveLab.reviewSignedVehicle')"
                  data-testid="gnc-review-signed-vehicle"
                  @click="reviewSignedVehicle"
                >
                  <ShieldCheck
                    :size="12"
                    :stroke-width="1.7"
                    aria-hidden="true"
                  />
                  <span class="hidden sm:inline">{{
                    t("gncLiveLab.reviewSignedVehicle")
                  }}</span>
                </button>
                <div
                  v-else
                  ref="runModeMenuRef"
                  class="relative inline-flex h-11 shrink-0 items-stretch rounded border border-accent/50 bg-accent/10 text-accent xl:h-7"
                  data-testid="gnc-run-split-button"
                >
                  <button
                    type="button"
                    class="inline-flex h-11 w-11 shrink-0 items-center justify-center gap-1 rounded-s px-0 font-medium transition-colors hover:bg-accent/20 focus:outline-none focus-visible:ring-1 focus-visible:ring-accent disabled:cursor-not-allowed disabled:opacity-50 sm:w-auto sm:px-2 xl:h-auto"
                    :disabled="
                      lab.runningCurrent ||
                      guidanceRunIssue !== null ||
                      runtimeDispatchRunBlock !== null ||
                      (lab.autoRunCurrent && !lab.pendingCurrentRun)
                    "
                    :title="
                      guidanceRunIssue ??
                      runtimeDispatchRunBlock ??
                      (lab.pendingCurrentRun || !lab.autoRunCurrent
                        ? t('gncLiveLab.runCurrent')
                        : t('gncLiveLab.runCurrentNoPending'))
                    "
                    data-testid="gnc-run-current-now"
                    @click="lab.runPendingCurrent()"
                    :aria-label="t('gncLiveLab.runCurrent')"
                  >
                    <Play :size="11" :stroke-width="1.6" />
                    <span class="hidden sm:inline">{{
                      t("gncLiveLab.runCurrent")
                    }}</span>
                  </button>
                  <button
                    type="button"
                    class="inline-flex h-11 w-11 shrink-0 items-center justify-center rounded-e border-s border-accent/40 px-0 transition-colors hover:bg-accent/20 focus:outline-none focus-visible:ring-1 focus-visible:ring-accent sm:w-auto sm:px-1 xl:h-auto"
                    :aria-label="`${t('gncLiveLab.runModeLabel')}: ${
                      lab.autoRunCurrent
                        ? t('gncLiveLab.runModeAuto')
                        : t('gncLiveLab.runModeManual')
                    }`"
                    :aria-expanded="runModeMenuOpen"
                    aria-haspopup="menu"
                    data-testid="gnc-run-mode-menu-trigger"
                    @click="runModeMenuOpen = !runModeMenuOpen"
                  >
                    <span class="hidden text-3xs font-medium sm:inline">{{
                      lab.autoRunCurrent
                        ? t("gncLiveLab.runModeAuto")
                        : t("gncLiveLab.runModeManual")
                    }}</span>
                    <ChevronDown
                      :size="11"
                      :stroke-width="1.6"
                      aria-hidden="true"
                    />
                  </button>
                  <div
                    v-if="runModeMenuOpen"
                    class="absolute end-0 top-full z-50 mt-1 w-56 rounded-md border border-line bg-graphite-deeper p-1 shadow-lg"
                    role="menu"
                    :aria-label="t('gncLiveLab.runModeLabel')"
                    data-testid="gnc-run-mode-menu"
                  >
                    <button
                      type="button"
                      class="flex w-full flex-col items-start gap-0.5 rounded px-2 py-1.5 text-start transition-colors hover:bg-line/40 focus:outline-none focus-visible:ring-1 focus-visible:ring-accent"
                      :class="
                        lab.autoRunCurrent
                          ? 'bg-accent/[0.07] text-accent'
                          : 'text-text-secondary'
                      "
                      role="menuitemradio"
                      :aria-checked="lab.autoRunCurrent"
                      data-testid="gnc-run-mode-auto"
                      @click="setRunMode(true)"
                    >
                      <span class="text-xs font-medium">{{
                        t("gncLiveLab.runModeAuto")
                      }}</span>
                      <span class="text-3xs text-text-muted">{{
                        t("gncLiveLab.runModeAutoHint")
                      }}</span>
                    </button>
                    <button
                      type="button"
                      class="flex w-full flex-col items-start gap-0.5 rounded px-2 py-1.5 text-start transition-colors hover:bg-line/40 focus:outline-none focus-visible:ring-1 focus-visible:ring-accent"
                      :class="
                        !lab.autoRunCurrent
                          ? 'bg-accent/[0.07] text-accent'
                          : 'text-text-secondary'
                      "
                      role="menuitemradio"
                      :aria-checked="!lab.autoRunCurrent"
                      data-testid="gnc-run-mode-manual"
                      @click="setRunMode(false)"
                    >
                      <span class="text-xs font-medium">{{
                        t("gncLiveLab.runModeManual")
                      }}</span>
                      <span class="text-3xs text-text-muted">{{
                        t("gncLiveLab.runModeManualHint")
                      }}</span>
                    </button>
                  </div>
                </div>

                <span
                  class="inline-flex h-11 min-w-11 shrink-0 items-center justify-center gap-1 rounded-sm border border-line/70 bg-graphite-deeper px-1 text-text-muted tabular-nums sm:px-2 xl:h-7 xl:min-w-0"
                  :title="t('gncLiveLab.runBudgetTooltip')"
                  :aria-label="
                    t(
                      pluralKey(
                        'gncLiveLab.runCount',
                        activeLocale,
                        lab.currentRunCount,
                      ),
                      { count: lab.currentRunCount },
                    )
                  "
                  data-testid="gnc-run-budget"
                >
                  <Gauge :size="11" :stroke-width="1.5" />
                  <span class="sm:hidden">{{ lab.currentRunCount }}</span>
                  <span class="hidden sm:inline">{{
                    t(
                      pluralKey(
                        "gncLiveLab.runCount",
                        activeLocale,
                        lab.currentRunCount,
                      ),
                      { count: lab.currentRunCount },
                    )
                  }}</span>
                </span>
                <span
                  v-if="lab.currentRunSuperseded > 0"
                  class="inline-flex h-11 min-w-11 shrink-0 items-center justify-center gap-1 rounded border border-amber-500/40 bg-amber-500/15 px-1 text-amber-300 tabular-nums sm:px-1.5 xl:h-7 xl:min-w-0"
                  :title="
                    t('gncLiveLab.runBudgetSupersededTooltip', {
                      count: lab.currentRunSuperseded,
                    })
                  "
                  role="status"
                  data-testid="gnc-run-budget-superseded"
                >
                  <AlertTriangle :size="10" :stroke-width="1.6" />
                  <span class="sm:hidden">{{ lab.currentRunSuperseded }}</span>
                  <span class="hidden sm:inline">{{
                    t("gncLiveLab.runBudgetSuperseded", {
                      count: lab.currentRunSuperseded,
                    })
                  }}</span>
                </span>

                <div
                  class="relative shrink-0"
                  data-testid="gnc-command-actions"
                  data-command-row="tools-popover"
                  :data-actions-state="
                    secondaryActionsOpen ? 'expanded' : 'collapsed'
                  "
                >
                  <span
                    class="sr-only"
                    data-testid="gnc-command-actions-summary"
                  >
                    <span data-testid="gnc-command-actions-source-summary">
                      {{
                        lab.referenceSource === "telemetry"
                          ? `${t("gncLiveLab.sourceTelemetryShort")} · ${lab.referenceLabel}`
                          : t("gncLiveLab.sourceSimNaked")
                      }}
                    </span>
                  </span>
                  <button
                    ref="secondaryActionsTriggerRef"
                    type="button"
                    class="inline-flex h-11 w-11 shrink-0 items-center justify-center gap-1 rounded border border-line/80 bg-graphite-deeper px-0 font-medium text-text-secondary transition-colors hover:border-accent/50 hover:text-accent focus:outline-none focus-visible:ring-1 focus-visible:ring-accent sm:w-auto sm:px-2 xl:h-7"
                    :aria-expanded="secondaryActionsOpen"
                    aria-controls="gnc-command-actions-menu"
                    aria-haspopup="dialog"
                    :aria-label="t('gncLiveLab.toolsAria')"
                    data-testid="gnc-command-actions-toggle"
                    @click="toggleSecondaryActions"
                  >
                    <Settings2 :size="11" :stroke-width="1.6" />
                    <span class="hidden sm:inline">{{
                      t("gncLiveLab.tools")
                    }}</span>
                    <ChevronDown
                      :size="11"
                      :stroke-width="1.5"
                      :class="[
                        'hidden sm:block',
                        secondaryActionsOpen ? 'rotate-180' : '',
                      ]"
                      aria-hidden="true"
                    />
                  </button>
                </div>
              </div>
            </template>
          </GncOperatorStatusBar>
        </div>

        <div class="contents">
          <div
            id="gnc-command-actions-menu"
            class="absolute end-2 top-full z-[70] mt-1 max-h-[min(34rem,70vh)] w-[min(44rem,calc(100vw-1rem))] grid-cols-1 gap-2 overflow-y-auto border border-line bg-graphite-panel p-2 text-2xs shadow-2xl shadow-black/70 sm:grid-cols-2"
            :class="secondaryActionsOpen ? 'grid' : 'hidden'"
            role="dialog"
            :aria-label="t('gncLiveLab.toolsAria')"
            data-testid="gnc-command-actions-menu"
          >
            <button
              type="button"
              class="inline-flex h-11 min-w-0 items-center gap-1.5 rounded border border-line px-2 text-text-secondary transition-colors hover:bg-line/40 hover:text-text-primary focus:outline-none focus-visible:ring-1 focus-visible:ring-accent xl:h-8"
              :title="t('gncLiveLab.simSettingsButtonAria')"
              :aria-label="t('gncLiveLab.simSettingsButtonAria')"
              data-testid="gnc-reopen-sim-settings"
              @click="lab.reopenSimSettings()"
            >
              <Settings2 :size="12" :stroke-width="1.6" />
              <span>{{ t("gncLiveLab.simSettingsButton") }}</span>
            </button>
            <button
              type="button"
              class="inline-flex h-11 min-w-0 items-center gap-1 rounded border px-2 text-2xs transition-colors xl:h-8"
              :class="
                lab.designCaseActive
                  ? 'border-accent/60 bg-accent/10 text-accent'
                  : 'border-line text-text-secondary hover:bg-line/40'
              "
              data-testid="gnc-design-envelope-open"
              :disabled="isWizardLocked"
              :title="
                lab.designCaseActive
                  ? t('gncLiveLab.designEnvelope.activeCase', {
                      label: lab.designCase.label,
                    })
                  : t('gncLiveLab.designEnvelope.openHint')
              "
              @click="designEnvelopeOpen = true"
            >
              <FlaskConical :size="11" />
              <span>{{ t("gncLiveLab.designEnvelope.title") }}</span>
              <span
                v-if="lab.designCaseActive"
                class="rounded bg-accent/20 px-1"
                >{{ t("gncLiveLab.designEnvelope.simOnly") }}</span
              >
            </button>
            <button
              v-if="lab.designCaseActive && lab.currentRunResponse"
              type="button"
              class="inline-flex h-11 min-w-0 items-center gap-1 rounded border border-warning/50 bg-warning/10 px-2 text-2xs text-warning xl:h-8"
              data-testid="gnc-design-open-cinema"
              @click="openCurrentDesignInCinema"
            >
              {{ t("gncLiveLab.designEnvelope.openReplay") }}
            </button>
            <div
              class="col-span-full flex min-w-0 flex-wrap items-center gap-1 rounded border border-line/70 bg-graphite-deeper/60 p-2 text-2xs"
              data-testid="gnc-live-source-picker"
            >
              <span class="shrink-0 text-text-muted"
                >{{ t("gncLiveLab.sourcePickerLabel") }}:</span
              >
              <span
                v-if="lab.referenceSource === 'telemetry'"
                class="inline-flex h-7 max-w-[14rem] items-center truncate rounded border border-accent/40 bg-accent/10 px-2 font-medium text-accent"
                :title="lab.referenceLabel"
                data-testid="gnc-live-source-badge"
                data-source="telemetry"
              >
                {{ t("gncLiveLab.sourceTelemetryShort") }} ·
                <span class="font-normal opacity-80">{{
                  lab.referenceLabel
                }}</span>
              </span>
              <span
                v-else
                class="inline-flex h-7 shrink-0 items-center rounded border border-line bg-graphite-deeper px-2 text-text-secondary"
                data-testid="gnc-live-source-badge"
                data-source="sim_naked"
              >
                {{ t("gncLiveLab.sourceSimNaked") }}
              </span>

              <!--
                J-GNC-REF-MANUAL — explicit "Generate reference" trigger. The
                naked-sim baseline no longer runs automatically on stage entry;
                the operator runs it on demand here. Visible only for the
                naked-sim source (an imported MCAP recording is frozen). Turns
                amber + labels "re-generate" once `referenceStale` flips (the
                design changed since the drawn baseline — Rule #36 provenance +
                Rule #94 decision-support).
              -->
              <button
                v-if="lab.referenceSource === 'sim_naked'"
                type="button"
                class="inline-flex h-11 shrink-0 items-center gap-1 rounded border px-2 transition-colors focus:outline-none focus-visible:ring-1 focus-visible:ring-accent disabled:cursor-not-allowed disabled:opacity-50 xl:h-7"
                :class="
                  lab.referenceStale
                    ? 'border-warning/60 bg-warning/10 text-warning hover:bg-warning/20'
                    : 'border-line text-text-secondary hover:bg-line/40 hover:text-text-primary'
                "
                :disabled="lab.runningReference || lab.loadingReference"
                :title="
                  lab.referenceStale
                    ? t('gncLiveLab.generateReferenceStaleHint')
                    : t('gncLiveLab.generateReferenceHint')
                "
                data-testid="gnc-generate-reference"
                @click="runReferenceNow"
              >
                <Play :size="11" :stroke-width="1.6" aria-hidden="true" />
                <span>{{
                  lab.runningReference
                    ? t("gncLiveLab.generatingReference")
                    : lab.referenceStale
                      ? t("gncLiveLab.regenerateReference")
                      : t("gncLiveLab.generateReference")
                }}</span>
              </button>

              <button
                v-if="lab.referenceSource === 'telemetry'"
                type="button"
                class="grid h-11 w-11 shrink-0 place-items-center rounded border border-line text-text-secondary transition-colors hover:bg-line/40 hover:text-text-primary focus:outline-none focus-visible:ring-1 focus-visible:ring-accent disabled:cursor-not-allowed disabled:opacity-50 xl:h-7 xl:w-7"
                :disabled="lab.loadingReference || lab.runningReference"
                :title="t('gncLiveLab.sourceReset')"
                data-testid="gnc-live-source-reset"
                @click="onResetToSimNaked"
              >
                <RotateCcw :size="11" :stroke-width="1.5" />
                <span class="sr-only">{{ t("gncLiveLab.sourceReset") }}</span>
              </button>

              <button
                type="button"
                class="grid h-11 w-11 shrink-0 place-items-center rounded border border-line text-text-secondary transition-colors hover:bg-line/40 hover:text-text-primary focus:outline-none focus-visible:ring-1 focus-visible:ring-accent disabled:cursor-not-allowed disabled:opacity-50 xl:h-7 xl:w-7"
                :disabled="lab.loadingReference"
                :title="t('gncLiveLab.sourceChange')"
                :aria-label="t('gncLiveLab.sourceChange')"
                data-testid="gnc-live-source-open-picker"
                @click="pickerOpen = true"
              >
                <Database :size="11" :stroke-width="1.5" />
                <span class="sr-only">{{
                  t("gncLiveLab.sourceTelemetry")
                }}</span>
              </button>
            </div>

            <!--
              J-GNC.G3 (Rule #49) — "Load template" picker. Lazy-fetches the
              vetted GNC starting points (`fetchGncTemplates`) on first open;
              applying one overwrites the whole GNC draft (`gnc.applyTemplate`).
              Disabled on a locked catalog reference.
            -->
            <div
              ref="templatesMenuRef"
              class="relative min-w-0"
              data-testid="gnc-template-picker"
            >
              <button
                type="button"
                class="inline-flex h-11 w-full items-center gap-1 rounded border border-line px-2 text-2xs text-text-secondary transition-colors hover:bg-line/40 hover:text-text-primary focus:outline-none focus-visible:ring-1 focus-visible:ring-accent disabled:cursor-not-allowed disabled:opacity-50 xl:h-8"
                :disabled="isWizardLocked"
                :title="
                  isWizardLocked
                    ? t('gncLiveLab.templateLockedHint')
                    : t('gncLiveLab.templateHint')
                "
                :aria-expanded="templatesMenuOpen"
                aria-haspopup="menu"
                data-testid="gnc-template-picker-button"
                @click="toggleTemplatesMenu"
              >
                <SlidersHorizontal :size="11" :stroke-width="1.5" />
                {{ t("gncLiveLab.templateLoad") }}
                <ChevronDown :size="11" :stroke-width="1.5" />
              </button>

              <div
                v-if="templatesMenuOpen"
                class="absolute start-0 top-11 z-30 w-[min(18rem,calc(100vw-2rem))] rounded-md border border-line bg-graphite-panel p-1 shadow-2xl shadow-black/50 xl:top-8"
                role="menu"
                :aria-label="t('gncLiveLab.templateLoad')"
                data-testid="gnc-template-menu"
              >
                <p
                  v-if="templatesLoading"
                  class="px-2 py-2 text-3xs text-text-muted"
                  data-testid="gnc-template-loading"
                >
                  {{ t("gncLiveLab.templateLoading") }}
                </p>
                <p
                  v-else-if="templatesError"
                  class="px-2 py-2 text-3xs text-danger"
                  role="alert"
                  data-testid="gnc-template-error"
                >
                  {{ templatesError }}
                </p>
                <p
                  v-else-if="templates.length === 0"
                  class="px-2 py-2 text-3xs text-text-muted"
                  data-testid="gnc-template-empty"
                >
                  {{ t("gncLiveLab.templateEmpty") }}
                </p>
                <button
                  v-for="tpl in templates"
                  :key="tpl.name"
                  type="button"
                  class="block min-h-11 w-full rounded px-2 py-2 text-start transition-colors hover:bg-line/40 focus:outline-none focus-visible:ring-1 focus-visible:ring-accent xl:min-h-0 xl:py-1.5"
                  role="menuitem"
                  :data-template="tpl.name"
                  data-testid="gnc-template-item"
                  @click="applyGncTemplate(tpl)"
                >
                  <span class="block text-xs font-medium text-text-primary">{{
                    tpl.title
                  }}</span>
                  <span class="block text-3xs text-text-tertiary">{{
                    tpl.description
                  }}</span>
                </button>
              </div>
            </div>
          </div>
        </div>
      </header>

      <div
        v-if="
          (gnc.signedAt !== null && !isCatalogWorkspaceLocked) ||
          runtimeDispatchValidationIssue ||
          primaryGuidanceReachabilityWarning ||
          lab.referenceFrozenDiverged
        "
        class="shrink-0 space-y-1 border-b border-line/70 bg-graphite-deeper px-2 py-1"
        data-testid="gnc-command-alerts"
      >
        <div
          v-if="gnc.signedAt !== null && !isCatalogWorkspaceLocked"
          class="flex flex-wrap items-center gap-2 rounded border border-amber-400/60 bg-amber-400/10 px-3 py-2 text-xs text-amber-50"
          role="status"
          data-testid="gnc-signed-edit-lock"
        >
          <AlertTriangle
            class="shrink-0 text-amber-300"
            :size="14"
            aria-hidden="true"
          />
          <span class="min-w-[14rem] flex-1">
            This GNC artifact is signed. Its values are active for simulation
            but immutable; create an unsigned child before tuning.
          </span>
          <button
            type="button"
            class="inline-flex h-7 items-center gap-1.5 rounded border border-amber-300/60 bg-amber-300/10 px-2 text-2xs font-medium text-amber-100 transition-colors hover:bg-amber-300/20 disabled:cursor-wait disabled:opacity-60"
            data-testid="gnc-fork-signed-to-edit"
            :disabled="forkingSignedGnc"
            @click="forkSignedGncForEditing"
          >
            <GitBranch :size="12" aria-hidden="true" />
            {{ forkingSignedGnc ? "Creating fork…" : "Fork GNC to edit" }}
          </button>
          <button
            type="button"
            class="inline-flex h-7 items-center gap-1.5 rounded border border-accent/60 bg-accent/10 px-2 text-2xs font-medium text-accent transition-colors hover:bg-accent/20"
            data-testid="gnc-continue-flight-execution"
            @click="openFlightExecution"
          >
            Continue to Flight Execution
          </button>
          <span
            v-if="signedGncForkError"
            class="basis-full text-3xs text-danger"
            role="alert"
            data-testid="gnc-fork-signed-error"
          >
            {{ signedGncForkError }}
          </span>
        </div>

        <p
          v-if="runtimeDispatchValidationIssue"
          class="border-s-2 border-danger bg-danger/[0.05] px-2 py-1.5 text-xs leading-snug text-danger"
          role="alert"
          data-testid="gnc-runtime-dispatch-error"
        >
          {{ runtimeDispatchValidationIssue }}
        </p>

        <details
          v-if="primaryGuidanceReachabilityWarning"
          class="group border border-warning/35 bg-warning/[0.05] text-xs"
          data-testid="gnc-guidance-reachability-disclosure"
        >
          <summary
            class="flex min-h-7 cursor-pointer list-none items-center gap-1.5 px-2 font-medium text-warning focus:outline-none focus-visible:ring-1 focus-visible:ring-warning"
            :aria-label="t('gncLiveLab.additionalChecksAria')"
            data-testid="gnc-guidance-reachability-toggle"
          >
            <span
              class="h-1.5 w-1.5 shrink-0 rounded-full bg-warning"
              aria-hidden="true"
            />
            {{
              t("gncLiveLab.additionalChecks", {
                count: guidanceReachabilityWarnings.length,
              })
            }}
            <ChevronDown
              :size="12"
              :stroke-width="1.7"
              class="ms-auto transition-transform group-open:rotate-180"
              aria-hidden="true"
            />
          </summary>
          <p
            class="border-t border-warning/25 px-2.5 py-2 text-xs leading-snug text-warning"
            role="status"
            data-testid="gnc-guidance-reachability-warning"
          >
            {{ primaryGuidanceReachabilityWarning }}
          </p>
        </details>

        <div
          v-if="lab.referenceFrozenDiverged"
          class="flex min-h-7 items-center gap-1.5 rounded border border-warning-foreground/40 bg-warning-foreground/10 px-2 text-2xs text-warning-foreground"
          data-testid="gnc-frozen-ref-banner"
          role="alert"
          :aria-label="t('gncLiveLab.frozenRefBannerAria')"
        >
          <AlertTriangle :size="11" :stroke-width="1.5" aria-hidden="true" />
          <span>{{ t("gncLiveLab.frozenRefBanner") }}</span>
        </div>
      </div>

      <!-- J-GNC-UI-05 §5.11 — execution/service timing drill-down. Per the
           plan it is NOT a fifth work mode; it is a drill-down that lives
           INSIDE `Evidence` ("drill-down داخل Evidence") so it never crowds
           the physical decision / flight canvas in Readiness, Compare, or
           Diagnose. The Timing axis both navigates to Evidence and opens it;
           a run stall arms it so it reveals as soon as the operator is in
           Evidence, instead of squeezing the charts in every mode. -->
      <section
        v-if="executionMonitorOpen && activeWorkMode === 'evidence'"
        ref="executionMonitorSection"
        role="region"
        :aria-label="t('gncLiveLab.executionMonitor.regionLabel')"
        tabindex="-1"
        class="max-h-[min(22rem,46vh)] shrink-0 overflow-hidden border-b border-line/70 bg-graphite/95 px-2 py-2 focus:outline-none focus-visible:ring-1 focus-visible:ring-accent"
        data-testid="gnc-execution-monitor-strip"
        @keydown.esc="closeExecutionMonitor"
      >
        <div class="mb-1 flex items-center justify-end">
          <button
            type="button"
            class="text-3xs uppercase tracking-wide text-text-muted hover:text-text-primary"
            data-testid="gnc-execution-monitor-close"
            @click="closeExecutionMonitor"
          >
            {{ t("gncLiveLab.executionMonitor.close") }}
          </button>
        </div>
        <GncExecutionMonitor :model="executionMonitorModel" />
      </section>

      <!-- J-GNC-UI-06 — skip link lets keyboard users bypass the command
           controls and jump straight to the flight canvas (WCAG 2.4.1). -->
      <a
        href="#gnc-flight-canvas"
        class="sr-only focus:not-sr-only focus:absolute focus:z-[100] focus:rounded focus:bg-accent focus:px-3 focus:py-1 focus:text-graphite-deeper focus:shadow-lg"
        data-testid="gnc-skip-to-canvas"
      >
        {{ t("gncFlowView.skipToCanvas") }}
      </a>

      <section
        id="gnc-flight-canvas"
        class="relative min-h-64 min-w-0 flex-1 bg-graphite px-1 py-1 lg:px-2 lg:py-2"
        dir="ltr"
        role="region"
        :aria-label="t('gncFlowView.title')"
        :data-inspector-state="hasOpenInspectors ? 'visible' : 'hidden'"
        :data-work-mode="activeWorkMode"
        data-layout-priority="canvas"
        data-min-canvas-px="256"
        data-testid="gnc-workbench-grid"
      >
        <section
          ref="floatingWorkbenchRef"
          :dir="localeDirection"
          class="relative h-full min-h-0 min-w-0 overflow-hidden"
          data-testid="gnc-canvas-stack"
        >
          <aside
            v-for="section in openLabSections"
            :id="`gnc-inspector-panel-${section.id}`"
            :key="section.id"
            :style="inspectorStyle(section.id)"
            class="gnc-inspector-panel absolute z-30 flex min-h-0 flex-col overflow-hidden rounded-md border bg-graphite-panel shadow-[0_18px_55px_rgba(0,0,0,0.55),0_0_0_1px_rgba(80,190,220,0.12)]"
            :class="
              lab.errorSectionId === section.id
                ? 'border-danger/70'
                : 'border-accent/45'
            "
            role="dialog"
            :aria-labelledby="`gnc-inspector-title-${section.id}`"
            :data-window-mode="inspectorWindowMode"
            data-layout-policy="floating-overlay"
            :data-section="section.id"
            :data-error-highlight="
              lab.errorSectionId === section.id ? 'true' : 'false'
            "
            data-testid="gnc-inspector-panel"
          >
            <div
              class="pointer-events-none absolute inset-y-3 left-0 w-px bg-accent/80 shadow-[0_0_18px_rgba(80,190,220,0.55)]"
              aria-hidden="true"
            />
            <header
              class="flex min-h-11 shrink-0 cursor-move select-none items-center gap-2 border-b border-line/60 bg-graphite-deeper/85 px-2.5 py-1.5 touch-none"
              data-testid="gnc-inspector-drag-handle"
              @pointerdown="onInspectorDragStart($event, section.id)"
            >
              <GripHorizontal
                class="shrink-0 text-text-muted"
                :size="14"
                :stroke-width="1.6"
                aria-hidden="true"
              />
              <component
                :is="section.icon"
                class="shrink-0 text-accent"
                :size="15"
                :stroke-width="1.6"
                aria-hidden="true"
              />
              <div class="min-w-0">
                <div class="text-3xs uppercase tracking-wide text-text-muted">
                  {{ t("gncFlowView.inspector") }}
                </div>
                <h3
                  :id="`gnc-inspector-title-${section.id}`"
                  class="truncate font-display text-sm font-medium text-text-primary"
                >
                  {{ section.label }}
                </h3>
              </div>
              <div class="ms-auto flex shrink-0 items-center gap-1">
                <button
                  type="button"
                  class="grid h-7 w-7 place-items-center rounded border border-line/70 text-text-tertiary transition-colors hover:border-accent/50 hover:bg-accent/10 hover:text-accent focus:outline-none focus-visible:ring-2 focus-visible:ring-accent"
                  :aria-label="
                    inspectorWindowMode === 'minimized'
                      ? t('gncFlowView.restoreInspector')
                      : t('gncFlowView.minimizeInspector')
                  "
                  :title="
                    inspectorWindowMode === 'minimized'
                      ? t('gncFlowView.restoreInspector')
                      : t('gncFlowView.minimizeInspector')
                  "
                  data-testid="gnc-inspector-minimize"
                  @pointerdown.stop
                  @click.stop="toggleInspectorMinimized"
                >
                  <Maximize2
                    v-if="inspectorWindowMode === 'minimized'"
                    :size="13"
                    :stroke-width="1.7"
                    aria-hidden="true"
                  />
                  <Minus
                    v-else
                    :size="14"
                    :stroke-width="1.8"
                    aria-hidden="true"
                  />
                </button>
                <button
                  type="button"
                  class="grid h-7 w-7 place-items-center rounded border border-line/70 text-text-tertiary transition-colors hover:border-accent/50 hover:bg-accent/10 hover:text-accent focus:outline-none focus-visible:ring-2 focus-visible:ring-accent"
                  :aria-label="
                    inspectorWindowMode === 'maximized'
                      ? t('gncFlowView.restoreInspector')
                      : t('gncFlowView.maximizeInspector')
                  "
                  :title="
                    inspectorWindowMode === 'maximized'
                      ? t('gncFlowView.restoreInspector')
                      : t('gncFlowView.maximizeInspector')
                  "
                  data-testid="gnc-inspector-maximize"
                  @pointerdown.stop
                  @click.stop="toggleInspectorMaximized"
                >
                  <Minimize2
                    v-if="inspectorWindowMode === 'maximized'"
                    :size="13"
                    :stroke-width="1.7"
                    aria-hidden="true"
                  />
                  <Maximize2
                    v-else
                    :size="13"
                    :stroke-width="1.7"
                    aria-hidden="true"
                  />
                </button>
                <button
                  type="button"
                  class="grid h-7 w-7 place-items-center rounded border border-line/70 text-text-tertiary transition-colors hover:border-danger/60 hover:bg-danger/10 hover:text-danger focus:outline-none focus-visible:ring-2 focus-visible:ring-danger"
                  :aria-label="t('gncFlowView.closeInspector')"
                  :title="t('gncFlowView.closeInspector')"
                  data-testid="gnc-inspector-close"
                  @pointerdown.stop
                  @click.stop="closeInspector"
                >
                  <X :size="14" :stroke-width="1.8" aria-hidden="true" />
                </button>
              </div>
            </header>
            <div
              v-if="inspectorWindowMode !== 'minimized'"
              class="gnc-inspector-body min-h-0 flex-1 overflow-y-auto px-3 pb-4 pt-3"
              data-testid="gnc-inspector-body"
            >
              <div
                v-if="isWizardLocked && section.id !== 'review'"
                class="mb-3 flex items-start gap-2 rounded-md border border-amber-300/70 bg-amber-400/[0.12] px-3 py-2 text-xs text-amber-50 shadow-[inset_0_1px_0_rgba(255,255,255,0.06),0_0_22px_rgba(251,191,36,0.08)]"
                data-testid="gnc-inspector-readonly-notice"
              >
                <AlertTriangle
                  class="mt-0.5 shrink-0 text-amber-200"
                  :size="14"
                  :stroke-width="1.8"
                  aria-hidden="true"
                />
                <div class="min-w-0">
                  <div class="font-medium text-amber-100">
                    {{ readonlyNoticeTitle(section.id) }}
                  </div>
                  <p class="mt-0.5 text-3xs leading-relaxed text-amber-50/90">
                    {{ readonlyNoticeBody(section.id) }}
                  </p>
                </div>
              </div>
              <!-- J-CAT-LOCK-REVIEW-EXEMPT — catalog-reference freezes every
                   authoring and operational-control panel in Stage 3. Review
                   remains live because it is a readiness/read-only surface, not
                   a source-data editor. A `<fieldset disabled>` greys every
                   descendant button, so the review card stays outside that
                   blanket lock while all other inspectors inherit it. -->
              <fieldset
                class="m-0 min-w-0 border-0 p-0 disabled:opacity-100"
                :disabled="inspectorFieldsetDisabled(section.id)"
                data-testid="gnc-inspector-lock-fieldset"
              >
                <GncSensorsCard
                  v-if="section.id === 'sensors'"
                  active
                  :read-only="isWizardLocked"
                />
                <GncNavigationCard
                  v-else-if="section.id === 'nav'"
                  active
                  :read-only="isWizardLocked"
                />
                <template v-else-if="section.id === 'guidance'">
                  <!-- J-FRG — GNC mode picker governs the guidance/control
                       loops, so it sits atop the guidance decision surface. -->
                  <GncModeCard />
                  <FrgGainScheduleCard :read-only="isWizardLocked" />
                  <div v-if="isFusedReserve" class="gnc-flow__inert-section">
                    <GncGuidanceCard active :read-only="true" />
                  </div>
                  <GncGuidanceCard v-else active :read-only="isWizardLocked" />
                </template>
                <GncSeekerCard
                  v-else-if="section.id === 'seeker'"
                  active
                  :read-only="isWizardLocked"
                  :run-report="lab.currentRunResponse?.seeker ?? null"
                />
                <template v-else-if="section.id === 'control'">
                  <div v-if="isFusedReserve" class="gnc-flow__inert-section">
                    <GncControlCard
                      active
                      :read-only="true"
                      @gain-source-changed="onGainSourceChanged"
                    />
                  </div>
                  <GncControlCard
                    v-else
                    active
                    :read-only="isWizardLocked"
                    @gain-source-changed="onGainSourceChanged"
                  />
                </template>
                <template v-else-if="section.id === 'allocation'">
                  <div v-if="isFusedReserve" class="gnc-flow__inert-section">
                    <GncAllocationCard active :read-only="true" />
                  </div>
                  <GncAllocationCard
                    v-else
                    active
                    :read-only="isWizardLocked"
                  />
                </template>
                <GncDiscreteCommandsCard
                  v-else-if="section.id === 'discrete-commands'"
                  active
                  :read-only="isWizardLocked"
                />
                <GncMonteCarloPanel
                  v-else-if="section.id === 'mc'"
                  :build-request="buildCurrentRequest"
                  :catalog-reference-locked="isWizardLocked"
                />
                <GncSensitivityCard
                  v-else-if="section.id === 'sensitivity'"
                  :build-request="buildCurrentRequest"
                  :catalog-reference-locked="isWizardLocked"
                />
                <GncStabilityMarginsCard
                  v-else-if="section.id === 'margins'"
                  :build-request="buildCurrentRequest"
                  :catalog-reference-locked="isWizardLocked"
                />
                <GncAccelSaturationCard
                  v-else-if="section.id === 'saturation'"
                  :build-request="buildCurrentRequest"
                  :catalog-reference-locked="isWizardLocked"
                />
                <GncFaultInjectionPanel
                  v-else-if="section.id === 'faults'"
                  :catalog-reference-locked="isWizardLocked"
                />
                <GncGuidanceAnalysisPanel
                  v-else-if="section.id === 'guidance-analysis'"
                />
                <GncFlightParamsCard
                  v-else-if="section.id === 'params'"
                  active
                />
                <GncReviewCard
                  v-else
                  active
                  :prepare-flight-package-qualification="
                    prepareFlightPackageQualification
                  "
                />
              </fieldset>
            </div>
            <button
              v-if="inspectorWindowMode === 'normal'"
              type="button"
              class="gnc-inspector-resize-handle absolute bottom-0 right-0 z-10 h-6 w-6 cursor-nwse-resize touch-none rounded-tl border-l border-t border-accent/35 bg-graphite-deeper/90 focus:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-accent"
              :aria-label="t('gncFlowView.resizeInspector')"
              :title="t('gncFlowView.resizeInspector')"
              aria-keyshortcuts="ArrowLeft ArrowRight ArrowUp ArrowDown"
              data-testid="gnc-inspector-resize-handle"
              @pointerdown.stop="onInspectorResizeStart($event, section.id)"
              @keydown.stop="onInspectorResizeKeydown($event, section.id)"
            />
          </aside>

          <section
            id="gnc-primary-evidence-frame"
            class="flex h-full min-h-0 min-w-0 flex-col overflow-hidden rounded-md border border-line/70 bg-graphite-deeper px-1.5 py-2 sm:px-3 lg:px-4 lg:py-3"
            :aria-label="t('gncFlowView.title')"
            data-testid="gnc-flight-canvas"
          >
            <section
              v-for="mode in operatorViewModel.workModes"
              v-show="mode.id === activeWorkMode"
              :id="workModePanelId(mode.id)"
              :key="mode.id"
              role="tabpanel"
              :aria-labelledby="workModeTabId(mode.id)"
              :aria-owns="
                mode.id === activeWorkMode ? 'gnc-primary-evidence' : undefined
              "
              :data-primary-evidence-owner="
                mode.id === activeWorkMode
                  ? WORK_MODE_PRIMARY_EVIDENCE_OWNERS[mode.id]
                  : undefined
              "
              :data-work-mode-panel="mode.id"
              :tabindex="mode.id === activeWorkMode ? 0 : -1"
              class="sr-only"
              data-testid="gnc-work-mode-panel"
            >
              {{ mode.label }} · {{ workModeQuestion(mode.id) }}
            </section>
            <div
              id="gnc-primary-evidence"
              class="min-h-0 flex-1 overflow-hidden"
              :data-evidence-for-owner="activePrimaryEvidenceOwner"
              data-testid="gnc-primary-evidence"
            >
              <GncLiveComparisonPanel
                chrome="canvas"
                :active-work-mode="activeWorkMode"
                :active-question="workModeQuestion(activeWorkMode)"
                @goto-section="onGotoErrorSection"
              />
            </div>
          </section>

          <nav
            :dir="localeDirection"
            class="absolute inset-x-2 bottom-2 z-20 flex min-w-0 items-center gap-1.5 overflow-x-auto rounded-md border border-line/75 bg-graphite-deeper/95 px-2 py-1 shadow-[0_8px_28px_rgba(0,0,0,0.42)] backdrop-blur-sm"
            :aria-label="t('gncFlowView.shortcutHint')"
            data-testid="gnc-shortcut-hint"
          >
            <span
              class="sticky start-0 z-10 shrink-0 bg-graphite-deeper/95 pe-1 text-[9px] font-semibold uppercase tracking-[0.12em] text-text-muted"
            >
              {{ t("gncFlowView.shortcutHint") }}
            </span>
            <button
              v-for="shortcut in shortcutSections"
              :key="shortcut.section"
              type="button"
              class="inline-flex h-6 shrink-0 items-center gap-1 rounded border px-1.5 text-[10px] transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-accent"
              :class="
                activeInspectorSection === shortcut.section
                  ? 'border-accent/60 bg-accent/15 text-accent'
                  : 'border-line/70 bg-graphite-panel/85 text-text-secondary hover:border-accent/45 hover:text-accent'
              "
              :aria-pressed="activeInspectorSection === shortcut.section"
              :aria-controls="
                activeInspectorSection === shortcut.section
                  ? `gnc-inspector-panel-${shortcut.section}`
                  : undefined
              "
              :data-section="shortcut.section"
              :data-shortcut-code="shortcut.code"
              data-testid="gnc-shortcut-button"
              @click="toggleSection(shortcut.section)"
            >
              <kbd
                class="grid min-w-4 place-items-center rounded-sm border border-line bg-black/25 px-1 font-mono text-[9px] font-semibold text-text-primary"
                >{{ shortcut.key }}</kbd
              >
              <span>{{ shortcut.label }}</span>
            </button>
          </nav>
        </section>
      </section>
    </div>
  </div>
  <GncDesignEnvelopePanel
    :open="designEnvelopeOpen"
    :build-current-request="buildCurrentRequest"
    @close="designEnvelopeOpen = false"
    @applied="onDesignEnvelopeApplied"
  />
</template>

<style scoped>
.gnc-inspector-panel {
  min-height: 0;
  max-width: calc(100% - 1.25rem);
  max-height: calc(100% - 1.25rem);
}

.gnc-inspector-body,
[data-testid="gnc-shortcut-hint"] {
  scrollbar-width: thin;
  scrollbar-color: rgb(80 190 220 / 0.55) rgb(255 255 255 / 0.06);
}

.gnc-inspector-body::-webkit-scrollbar,
[data-testid="gnc-shortcut-hint"]::-webkit-scrollbar {
  width: 7px;
  height: 5px;
}

.gnc-inspector-body::-webkit-scrollbar-track,
[data-testid="gnc-shortcut-hint"]::-webkit-scrollbar-track {
  background: rgb(255 255 255 / 0.04);
  border-radius: 999px;
}

.gnc-inspector-body::-webkit-scrollbar-thumb,
[data-testid="gnc-shortcut-hint"]::-webkit-scrollbar-thumb {
  background: rgb(80 190 220 / 0.45);
  border-radius: 999px;
}

.gnc-inspector-resize-handle::before,
.gnc-inspector-resize-handle::after {
  position: absolute;
  right: 0.25rem;
  bottom: 0.25rem;
  width: 0.65rem;
  height: 1px;
  content: "";
  background: rgb(80 190 220 / 0.72);
  transform: rotate(-45deg);
  transform-origin: right center;
}

.gnc-inspector-resize-handle::after {
  width: 0.38rem;
  right: 0.22rem;
  bottom: 0.48rem;
}

@media (prefers-reduced-motion: reduce) {
  .gnc-inspector-panel,
  .gnc-inspector-panel * {
    scroll-behavior: auto !important;
    transition-duration: 0.01ms !important;
  }
}

/* J-FRG — visually dim guidance/control/allocation when fused-reserve is active */
.gnc-flow__inert-section {
  opacity: 0.4;
  pointer-events: none;
  position: relative;
}
.gnc-flow__inert-section::after {
  content: "INERT (Fused Reserve active)";
  position: absolute;
  top: 0.5rem;
  right: 0.5rem;
  font-size: 0.6rem;
  font-weight: 600;
  color: rgb(251 191 36);
  background: rgb(15 23 42 / 0.85);
  padding: 0.15rem 0.4rem;
  border-radius: 0.25rem;
  border: 1px solid rgb(251 191 36 / 0.3);
  z-index: 5;
}
</style>
