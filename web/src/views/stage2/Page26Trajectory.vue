<script setup lang="ts">
/**
 * Stage 2.9 — Reference trajectory generation.
 *
 * This page has one trajectory authority: the deterministic open-plant
 * generator. It produces the immutable guidance/reference package that the
 * operator explicitly adopts for GNC. The retired geometric reachability
 * screen and its candidate-shape cache are deliberately absent.
 *
 * This page is trajectory PLANNING only. Monte-Carlo dispersion config moved
 * to the simulation page (Stage 4, Page41Run) on 2026-05-30: MC is a
 * VERIFICATION activity that needs the full vehicle + mission + GNC assembled,
 * and Stage 4 already owns the run-mode picker (baseline / monte-carlo /
 * sensitivity). It does not belong in pre-GNC planning here.
 *
 */
import {
  computed,
  nextTick,
  onBeforeUnmount,
  onMounted,
  reactive,
  ref,
  watch,
} from "vue";

import WizardFooter from "@/components/wizard/WizardFooter.vue";
import PageDiffPanel from "@/components/wizard/PageDiffPanel.vue";
import { t } from "@/i18n/useI18n";
import { SIMULATION_SCENARIO_PAGES } from "@/types/simulationScenario";
import MissionGuidanceReferenceViewer from "@/components/mission/MissionGuidanceReferenceViewer.vue";
import { useSimulationScenarioStore } from "@/stores/useSimulationScenarioStore";
import { useMissionVehicleBindingStore } from "@/stores/useMissionVehicleBindingStore";
import { useRocketStore } from "@/stores/useRocketStore";
import { useBaseline } from "@/composables/useBaseline";
import { missionDraftToReferenceInput } from "@/api/mission";
import { buildVehicleRunOverrides } from "@/composers/buildVehicleRunOverrides";
import { deriveGncDiscreteCommands } from "@/composers/gncDiscreteCommands";
import {
  authorizedGuidanceReferenceRuntimeAcceptance,
  guidanceReferenceRuntimeAcceptanceEquals,
} from "@/composers/referenceRuntimeAcceptance";
import {
  DEFAULT_FIXED_CHOICE3_GENERATOR_SETTINGS,
  adoptReferenceTrajectory,
  fetchGeneratedReferenceTrajectory,
  generateReferenceTrajectory,
  type FixedChoice3GeneratorSettings,
  type ReferenceParityAcceptanceCheck,
  type ReferencePackageStatus,
  type ReferenceTrajectory,
} from "@/api/referenceTrajectory";
import { formatRunErrorMessage } from "@/lib/runErrorMessage";
import type { GuidanceReferenceRuntimeAcceptance } from "@/types/gnc";
import { resolveHighMachCorrections } from "@/types/highMachPolicy.generated";

const mission = useSimulationScenarioStore();
const physics = useMissionVehicleBindingStore();
const rocketCatalog = useRocketStore();

// Page 2.9 is a DESIGN/COMPUTE surface, not catalog data: generating and
// adopting a reference writes a derived mission artifact, not catalog data.
// Therefore the lock predicate here is the canonical signed mission state
// ONLY (`mission.signedAt`), NOT the broader central `wizardLocked` that also
// covers read-only catalog references. A locked catalog reference (no fork)
// leaves this design page live so the operator can still explore trajectory
// shapes for the catalog rocket; only a SIGNED mission freezes it. The write
// path (`patchCfg` → `mission.updateTrajectory`) mirrors this — gated on
// `signedAt` only, bypassing the catalog-reference `authoringLocked` guard.
const isSigned = computed(() => mission.signedAt !== null);

// -- Trajectory sub-state (persisted in SimulationScenarioDraft.trajectory) -----------

interface TrajectoryConfig {
  /** Case identity assigned to the generated mission reference. */
  referenceTrajectoryCaseId?: string | null;
  /** Deterministic hash of the selected reference-trajectory artifact. */
  referenceTrajectoryHash?: string | null;
  /** Human-readable legacy case id (for UI provenance and sign review). */
  referenceTrajectoryLegacyCase?: string | null;
  /** Content identity of the persisted modern generation output. */
  referenceTrajectoryCandidateHash?: string | null;
  /** Explicit open-plant CP shift used by reference authoring only. */
  referenceAuthoringCpShiftM?: number;
  /** Rocket whose catalog supplied the current authoring seed. */
  referenceAuthoringRocketId?: string | null;
  /** Optional fixed Choice-3 override; absence selects the adaptive solver. */
  referenceGeneratorSettings?: FixedChoice3GeneratorSettings;
  /** Operator-authored terminal-error tolerance in metres. */
  referenceGeneratorRefinementToleranceM?: number;
  /** Operator-authored deterministic refinement iteration ceiling. */
  referenceGeneratorRefinementMaxIterations?: number;
  /** Migration-only spelling from the first generation slice. */
  referenceTrajectoryGenerationHash?: string | null;
  /** Explicitly adopted artifact consumed by the existing GNC surfaces. */
  activeGncReferenceHash?: string | null;
  activeGncReferenceCaseId?: string | null;
  activeGncReferenceMissionSha256?: string | null;
  activeGncReferenceRuntimeAcceptance?: GuidanceReferenceRuntimeAcceptance | null;
}

function freshTrajectory(): TrajectoryConfig {
  return {};
}

const cfg = computed<TrajectoryConfig>(() => {
  const t = mission.draft.trajectory;
  if (t && typeof t === "object") return t as unknown as TrajectoryConfig;
  return freshTrajectory();
});

function patchCfg(p: Partial<TrajectoryConfig>) {
  mission.updateTrajectory({
    ...cfg.value,
    ...p,
  } as unknown as Record<string, unknown>);
}

// Rocket id + vehicle draft come from the Rule #75 binding SSOT, not raw
// cloneSource / live store alone.
const rocketId = computed<string | null>(() => physics.binding.rocketModelId);
const boundVehicleDraft = computed(() => physics.binding.vehicleDraft);

const canGenerateReference = computed(
  () =>
    !physics.pinnedLoading &&
    physics.pinnedLoadError === null &&
    !!(
      rocketId.value &&
      mission.draft.missionType &&
      mission.draft.launchSite &&
      mission.draft.target
    ),
);

const referenceTrajectory = ref<ReferenceTrajectory | null>(null);
const referenceCaseLoading = ref(false);
const referenceLoading = ref(false);
const referenceAdopting = ref(false);
const referenceError = ref<string | null>(null);
const referenceRecoveryActive = ref(false);
const referenceElapsedSeconds = ref(0);
const referenceAuthoringCatalogCpShiftM = ref(0);
const referenceAuthoringLoading = ref(false);
const referenceAuthoringLoadedRocketId = ref<string | null>(null);

function cloneGeneratorSettings(
  source?: Partial<FixedChoice3GeneratorSettings> | null,
): FixedChoice3GeneratorSettings {
  return {
    ...DEFAULT_FIXED_CHOICE3_GENERATOR_SETTINGS,
    ...(source ?? {}),
    basePitchRangeBreaksM: Array.isArray(source?.basePitchRangeBreaksM)
      ? [...source.basePitchRangeBreaksM]
      : [...DEFAULT_FIXED_CHOICE3_GENERATOR_SETTINGS.basePitchRangeBreaksM],
  };
}

function persistedGeneratorNumber(
  value: number | undefined,
  fallback: number,
): number {
  return typeof value === "number" && Number.isFinite(value) ? value : fallback;
}

const generatorRefinementToleranceM = ref(
  persistedGeneratorNumber(
    cfg.value.referenceGeneratorRefinementToleranceM,
    100,
  ),
);
const generatorRefinementMaxIterations = ref(
  persistedGeneratorNumber(
    cfg.value.referenceGeneratorRefinementMaxIterations,
    100,
  ),
);
const generatorSettings = reactive<FixedChoice3GeneratorSettings>(
  cloneGeneratorSettings(cfg.value.referenceGeneratorSettings),
);
let applyingPersistedGeneratorSettings = false;

// These values used to live only in component memory, so a route remount or a
// late mission hydration silently restored the source defaults. Persist every
// operator edit synchronously into the mission draft, which is also the
// sign/hash authority consumed by generation and adoption.
watch(
  generatorSettings,
  () => {
    if (applyingPersistedGeneratorSettings || isSigned.value) return;
    patchCfg({
      referenceGeneratorSettings: cloneGeneratorSettings(generatorSettings),
    });
  },
  { deep: true, flush: "sync" },
);

watch(
  [generatorRefinementToleranceM, generatorRefinementMaxIterations],
  () => {
    if (applyingPersistedGeneratorSettings || isSigned.value) return;
    patchCfg({
      referenceGeneratorRefinementToleranceM:
        generatorRefinementToleranceM.value,
      referenceGeneratorRefinementMaxIterations:
        generatorRefinementMaxIterations.value,
    });
  },
  { flush: "sync" },
);

watch(
  () =>
    [
      cfg.value.referenceGeneratorSettings,
      cfg.value.referenceGeneratorRefinementToleranceM,
      cfg.value.referenceGeneratorRefinementMaxIterations,
    ] as const,
  ([persistedSettings, persistedTolerance, persistedMaxIterations]) => {
    if (
      persistedSettings === undefined &&
      persistedTolerance === undefined &&
      persistedMaxIterations === undefined
    ) {
      return;
    }
    applyingPersistedGeneratorSettings = true;
    try {
      if (persistedSettings !== undefined) {
        Object.assign(
          generatorSettings,
          cloneGeneratorSettings(persistedSettings),
        );
      }
      if (persistedTolerance !== undefined) {
        generatorRefinementToleranceM.value = persistedGeneratorNumber(
          persistedTolerance,
          100,
        );
      }
      if (persistedMaxIterations !== undefined) {
        generatorRefinementMaxIterations.value = persistedGeneratorNumber(
          persistedMaxIterations,
          100,
        );
      }
    } finally {
      applyingPersistedGeneratorSettings = false;
    }
  },
  { deep: true },
);
let referenceElapsedTimer: ReturnType<typeof setInterval> | null = null;

const generatorSettingsEdited = computed(
  () =>
    generatorRefinementToleranceM.value !== 100 ||
    generatorRefinementMaxIterations.value !== 100 ||
    JSON.stringify(generatorSettings) !==
      JSON.stringify(DEFAULT_FIXED_CHOICE3_GENERATOR_SETTINGS),
);
const fixedChoice3Enabled = computed(
  () => cfg.value.referenceGeneratorSettings !== undefined,
);

const generatorSettingsError = computed<string | null>(() => {
  if (
    !Number.isFinite(generatorRefinementToleranceM.value) ||
    generatorRefinementToleranceM.value <= 0
  ) {
    return "Acceptance tolerance must be a positive finite number.";
  }
  if (generatorRefinementToleranceM.value > 10_000) {
    return "Acceptance tolerance must not exceed 10,000 m.";
  }
  if (
    !Number.isInteger(generatorRefinementMaxIterations.value) ||
    generatorRefinementMaxIterations.value < 1 ||
    generatorRefinementMaxIterations.value > 100
  ) {
    return "Maximum iterations must be an integer from 1 to 100.";
  }
  if (!fixedChoice3Enabled.value) return null;

  const fixedPositiveValues = [
    generatorSettings.launcherNearRangeThresholdM,
    generatorSettings.launcherNearPitchGain,
    generatorSettings.launcherNearAimingGain,
    generatorSettings.launcherFarPitchGain,
    generatorSettings.launcherFarAimingGain,
    generatorSettings.stage1MaxRangeM,
    generatorSettings.basePitchStage1Gain,
    ...generatorSettings.basePitchRangeBreaksM,
    generatorSettings.basePitchGainBelow1500Km,
    generatorSettings.basePitchGainBelow1700Km,
    generatorSettings.basePitchGainBelow1900Km,
    generatorSettings.basePitchGainBelow2200Km,
    generatorSettings.basePitchGainAtOrAbove2200Km,
    generatorSettings.linearizationDelayFromBurnS,
  ];
  const boundedAngleValues = [
    generatorSettings.launcherInitialElevationDeg,
    generatorSettings.launcherInitialAimingDeg,
    generatorSettings.tableAuthoringTeta0Deg,
    generatorSettings.basePitchInitialDeg,
    generatorSettings.launcherElevationCeilingDeg,
    generatorSettings.basePitchCeilingDeg,
  ];
  if (boundedAngleValues.some((value) => !Number.isFinite(value))) {
    return "Every generator angle must be a finite number.";
  }
  if (
    fixedPositiveValues.some(
      (value) => !Number.isFinite(value) || value <= 0,
    )
  ) {
    return "Every fixed range, gain, and delay must be a positive finite number.";
  }
  if (
    generatorSettings.launcherInitialElevationDeg < 1 ||
    generatorSettings.launcherInitialElevationDeg >=
      generatorSettings.launcherElevationCeilingDeg ||
    generatorSettings.launcherElevationCeilingDeg > 90
  ) {
    return "Launcher elevation must stay from 1° to a ceiling no greater than 90°.";
  }
  if (
    generatorSettings.launcherInitialAimingDeg < -45 ||
    generatorSettings.launcherInitialAimingDeg > 45
  ) {
    return "Initial aiming angle must stay within −45° to +45°.";
  }
  if (
    generatorSettings.tableAuthoringTeta0Deg < 1 ||
    generatorSettings.tableAuthoringTeta0Deg >= 90
  ) {
    return "Table-authoring Teta0 must stay within 1° to less than 90°.";
  }
  if (
    generatorSettings.basePitchInitialDeg < 1 ||
    generatorSettings.basePitchInitialDeg >=
      generatorSettings.basePitchCeilingDeg ||
    generatorSettings.basePitchCeilingDeg > 90
  ) {
    return "Replay Teta0 must stay from 1° to a ceiling no greater than 90°.";
  }
  if (
    generatorSettings.basePitchRangeBreaksM.some(
      (value, index, values) => index > 0 && value <= values[index - 1],
    )
  ) {
    return "Teta0 range breaks must be strictly increasing.";
  }
  if (
    generatorSettings.stage1MaxRangeM >=
    generatorSettings.basePitchRangeBreaksM[0]
  ) {
    return "Stage-1 maximum range must be below the first Teta0 range break.";
  }
  return null;
});

function resetGeneratorSettings() {
  const keepFixedOverride = fixedChoice3Enabled.value;
  applyingPersistedGeneratorSettings = true;
  try {
    Object.assign(generatorSettings, DEFAULT_FIXED_CHOICE3_GENERATOR_SETTINGS);
    generatorSettings.basePitchRangeBreaksM = [
      ...DEFAULT_FIXED_CHOICE3_GENERATOR_SETTINGS.basePitchRangeBreaksM,
    ];
    generatorRefinementToleranceM.value = 100;
    generatorRefinementMaxIterations.value = 100;
  } finally {
    applyingPersistedGeneratorSettings = false;
  }
  patchCfg({
    referenceGeneratorSettings: keepFixedOverride
      ? cloneGeneratorSettings(DEFAULT_FIXED_CHOICE3_GENERATOR_SETTINGS)
      : undefined,
    referenceGeneratorRefinementToleranceM: 100,
    referenceGeneratorRefinementMaxIterations: 100,
  });
}

function useSystemAdaptiveGenerator() {
  const next = { ...cfg.value };
  delete next.referenceGeneratorSettings;
  mission.updateTrajectory(next as unknown as Record<string, unknown>);
}

function generatorSettingsRequest(): FixedChoice3GeneratorSettings {
  return {
    ...generatorSettings,
    basePitchRangeBreaksM: [...generatorSettings.basePitchRangeBreaksM],
  };
}

const referenceElapsedLabel = computed(() => {
  const minutes = Math.floor(referenceElapsedSeconds.value / 60);
  const seconds = referenceElapsedSeconds.value % 60;
  return `${String(minutes).padStart(2, "0")}:${String(seconds).padStart(2, "0")}`;
});

function stopReferenceElapsedTimer() {
  if (referenceElapsedTimer !== null) {
    clearInterval(referenceElapsedTimer);
    referenceElapsedTimer = null;
  }
}

function startReferenceElapsedTimer() {
  stopReferenceElapsedTimer();
  referenceElapsedSeconds.value = 0;
  referenceElapsedTimer = setInterval(() => {
    referenceElapsedSeconds.value += 1;
  }, 1_000);
}

onBeforeUnmount(stopReferenceElapsedTimer);

const candidateGenerationHash = computed<string | null>(
  () =>
    cfg.value.referenceTrajectoryCandidateHash ??
    cfg.value.referenceTrajectoryGenerationHash ??
    null,
);

const referenceRuntimeAcceptance = computed(() =>
  referenceTrajectory.value
    ? authorizedGuidanceReferenceRuntimeAcceptance(referenceTrajectory.value)
    : null,
);
const referenceAdoptable = computed(
  () => referenceRuntimeAcceptance.value !== null,
);
const referenceAccepted = computed(
  () => referenceRuntimeAcceptance.value !== null,
);
const referenceHasDiagnosticWarnings = computed(
  () =>
    referenceAccepted.value &&
    referenceTrajectory.value?.generation?.acceptance.checks.some(
      (check) => check.gate_role === "diagnostic" && !check.passed,
    ) === true,
);
const activeReferenceMatchesCandidate = computed(
  () =>
    candidateGenerationHash.value !== null &&
    cfg.value.activeGncReferenceHash === candidateGenerationHash.value &&
    referenceRuntimeAcceptance.value !== null &&
    guidanceReferenceRuntimeAcceptanceEquals(
      cfg.value.activeGncReferenceRuntimeAcceptance ?? undefined,
      referenceRuntimeAcceptance.value,
      referenceTrajectory.value?.generation?.acceptance.overall_pass === true,
    ),
);

function asRecord(value: unknown): Record<string, unknown> | null {
  return value && typeof value === "object"
    ? (value as Record<string, unknown>)
    : null;
}

const referenceHighMachCorrections = computed<boolean>(() => {
  const draft = asRecord(boundVehicleDraft.value);
  // MissionVehiclePhysicsBinding carries a VehicleDraft, whose canonical
  // field is `aerodynamics`. Reading the old `aero` name discarded explicit
  // catalog `false` values and silently replaced them with a page fallback.
  const aerodynamics = asRecord(draft?.aerodynamics);
  const authored = aerodynamics?.enableHighMachCorrections;
  return resolveHighMachCorrections(
    typeof authored === "boolean" ? authored : undefined,
  );
});

const referenceCatalogRocketId = computed<string | null>(() => {
  const direct = rocketId.value;
  if (direct) return direct;
  const draft = asRecord(boundVehicleDraft.value);
  const cloneSource = draft?.cloneSource;
  if (typeof cloneSource === "string" && cloneSource.length > 0) {
    return cloneSource;
  }
  const lineage = asRecord(draft?.physicsLineage);
  const representativeId = lineage?.representativeId;
  if (typeof representativeId === "string" && representativeId.length > 0) {
    return representativeId;
  }
  return direct;
});

const referenceAuthoringCpShiftM = computed<number>(() => {
  const persisted = cfg.value.referenceAuthoringCpShiftM;
  if (
    cfg.value.referenceAuthoringRocketId === referenceCatalogRocketId.value &&
    typeof persisted === "number" &&
    Number.isFinite(persisted)
  ) {
    return persisted;
  }
  return referenceAuthoringCatalogCpShiftM.value;
});

async function loadReferenceAuthoringSeed(
  rocketModelId: string | null = referenceCatalogRocketId.value,
): Promise<boolean> {
  if (!rocketModelId) return false;
  referenceAuthoringLoading.value = true;
  try {
    const properties = await rocketCatalog.propertiesFor(rocketModelId);
    if (referenceCatalogRocketId.value !== rocketModelId) return false;
    const catalogValue = properties?.reference_authoring_cp_shift_m ?? 0;
    if (
      !Number.isFinite(catalogValue) ||
      catalogValue < -0.5 ||
      catalogValue > 0.5
    ) {
      throw new Error(
        `Catalog reference-authoring CP shift is outside [-0.5, 0.5] m: ${catalogValue}`,
      );
    }
    referenceAuthoringCatalogCpShiftM.value = catalogValue;
    referenceAuthoringLoadedRocketId.value = rocketModelId;
    if (
      !isSigned.value &&
      (cfg.value.referenceAuthoringRocketId !== rocketModelId ||
        typeof cfg.value.referenceAuthoringCpShiftM !== "number" ||
        !Number.isFinite(cfg.value.referenceAuthoringCpShiftM))
    ) {
      patchCfg({
        referenceAuthoringCpShiftM: catalogValue,
        referenceAuthoringRocketId: rocketModelId,
      });
    }
    return true;
  } catch (error) {
    if (referenceCatalogRocketId.value === rocketModelId) {
      referenceError.value = formatRunErrorMessage(error);
    }
    return false;
  } finally {
    if (referenceCatalogRocketId.value === rocketModelId) {
      referenceAuthoringLoading.value = false;
    }
  }
}

function updateReferenceAuthoringCpShift(event: Event) {
  const value = Number((event.target as HTMLInputElement).value);
  if (!Number.isFinite(value) || value < -0.5 || value > 0.5) {
    referenceError.value =
      "Reference-authoring CP shift must be between -0.5 m and 0.5 m.";
    return;
  }
  referenceError.value = null;
  patchCfg({
    referenceAuthoringCpShiftM: value,
    referenceAuthoringRocketId: referenceCatalogRocketId.value,
  });
}

// The mission generator reads the signed/forked vehicle draft. The catalog
// baseline is used only to encode differential vehicle overrides; it is not a
// trajectory, table, or acceptance oracle.
const referenceCatalogBaseline = useBaseline(referenceCatalogRocketId);

const hasCatalogReferenceTrajectory = computed(
  () => referenceCatalogRocketId.value !== null,
);

function finiteEvidenceNumber(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

const referenceScheduleEvidence = computed(() => {
  const generation = referenceTrajectory.value?.generation;
  const schedule =
    generation?.generated_reference.authored_attitude_state_table;
  const lateral = generation?.generated_reference.lateral_samples;
  return {
    knots: schedule?.length ?? 0,
    startTimeS: schedule?.[0]?.time_s ?? null,
    endTimeS: schedule?.at(-1)?.time_s ?? null,
    lateralKnots: lateral?.length ?? 0,
  };
});

const referenceGenerationEvidence = computed(() => {
  const generation = referenceTrajectory.value?.generation;
  return {
    teta0Deg: finiteEvidenceNumber(
      referenceTrajectory.value?.reference_inputs?.engagement.teta0_deg,
    ),
    missM: finiteEvidenceNumber(
      generation?.launch_geometry_solution.final_miss_m,
    ),
    pathRows: generation?.generated_reference.position_samples?.length ?? 0,
    iterations: generation?.launch_geometry_solution.iterations?.length ?? 0,
    status: generation?.ascent_attitude_schedule.status ?? "not evaluated",
    algorithm: generation?.ascent_attitude_schedule.source ?? "not available",
  };
});

const referencePlot = computed(() => {
  const generated =
    referenceTrajectory.value?.generation?.generated_reference
      .position_samples ?? [];
  if (generated.length < 2) return { points: "" };
  const maxX = Math.max(0, ...generated.map((s) => s.horizontal_range_m));
  const maxY = Math.max(0, ...generated.map((s) => s.altitude_m));
  if (
    !Number.isFinite(maxX) ||
    !Number.isFinite(maxY) ||
    maxX <= 0 ||
    maxY <= 0
  ) {
    return { points: "" };
  }
  const project = (samples: Array<{ x: number; y: number }>) =>
    samples
      .filter((_, i) => i % 6 === 0 || i === samples.length - 1)
      .map((sample) => {
        const x = 8 + (sample.x / maxX) * 224;
        const y = 92 - (sample.y / maxY) * 76;
        return `${x.toFixed(2)},${y.toFixed(2)}`;
      })
      .join(" ");
  return {
    points: project(
      generated.map((s) => ({ x: s.horizontal_range_m, y: s.altitude_m })),
    ),
  };
});

const referencePackageRows = computed(() => {
  const pkg = referenceTrajectory.value?.reference_package;
  if (!pkg) return [];
  return [
    {
      id: "attitude_schedule",
      label: "Attitude schedule",
      component: pkg.attitude_schedule,
    },
    {
      id: "lateral_reference",
      label: "Lateral reference",
      component: pkg.lateral_reference,
    },
    {
      id: "reference_path",
      label: "Reference path",
      component: pkg.reference_path,
    },
    {
      id: "guidance_correction",
      label: "Guidance correction",
      component: pkg.guidance_correction,
    },
    {
      id: "burnout_reference",
      label: "Burnout reference",
      component: pkg.burnout_reference,
    },
  ];
});

function referencePackageStatusClass(status: ReferencePackageStatus | string) {
  if (status === "available")
    return "border-success/40 bg-success/[0.08] text-success";
  if (status === "partial")
    return "border-warning/40 bg-warning/[0.08] text-warning";
  return "border-line bg-graphite-deeper/80 text-text-muted";
}

const GENERATION_METRIC_LABELS: Record<string, string> = {
  terminal_miss_m: "Terminal target error",
  terminal_nonfinite_values: "Invalid terminal-state values",
  table_shape_errors: "Guidance table shape errors",
  table_nonmonotonic_pairs: "Guidance time-order errors",
  table_nonfinite_values: "Invalid guidance values",
  path_shape_errors: "Physical path shape errors",
  path_nonmonotonic_pairs: "Path time-order errors",
  path_nonfinite_values: "Invalid path values",
  max_commanded_fin_abs_rad: "Maximum commanded fin",
  max_actual_fin_abs_rad: "Maximum actual fin",
};

function generationMetricLabel(metric: string): string {
  return GENERATION_METRIC_LABELS[metric] ?? metric;
}

function generationMetricUnit(metric: string): string {
  if (metric.endsWith("_m_s")) return "m/s";
  if (metric.endsWith("_deg")) return "deg";
  if (metric.endsWith("_rad")) return "rad";
  if (metric.endsWith("_s")) return "s";
  if (metric.endsWith("_m")) return "m";
  return "";
}

function generationCheckIsDiagnostic(
  check: ReferenceParityAcceptanceCheck,
): boolean {
  return check.gate_role === "diagnostic";
}

function generationCheckVerdict(
  check: ReferenceParityAcceptanceCheck,
): string {
  if (check.passed) return "PASS";
  return generationCheckIsDiagnostic(check) ? "DIAGNOSTIC" : "FAIL";
}

function formatEvidenceNumber(value: number | null): string {
  if (value === null || !Number.isFinite(value)) return "not evaluated";
  return Math.abs(value) >= 100 ? value.toFixed(1) : value.toFixed(3);
}

/**
 * Build the immutable mission input that both generation and adoption hash.
 *
 * `missionDraftToReferenceInput()` owns the ordinary mission projection, while
 * the launcher and explicit launch-frame target are additional execution
 * authorities.  Keeping the augmentation in one helper is critical: if
 * generation includes either field but adoption omits it, the server
 * correctly rejects the candidate as belonging to different mission inputs.
 */
function buildReferenceMissionInput(
  catalogRocketId: string,
): Record<string, unknown> | null {
  const referenceInput = missionDraftToReferenceInput(
    mission.draft,
    catalogRocketId,
    boundVehicleDraft.value,
  );
  if (!referenceInput) return null;
  return {
    ...referenceInput,
    // Explicit, hashed authoring input. It perturbs only the zero-actuator
    // open plant used to author this artifact; ordinary runs are unchanged.
    reference_authoring: {
      cp_shift_m: referenceAuthoringCpShiftM.value,
    },
    // The generator must fly the same launcher selection authored on Page 2.3.
    ...(mission.draft.launchMode
      ? { launch_mode: mission.draft.launchMode }
      : {}),
    // Rule #117: the explicit launch-frame target survives a no-edit fork and
    // remains the execution authority. The geographic target in referenceInput
    // is retained as its display/mission description.
    ...(mission.draft.targetPose
      ? { target_pose: mission.draft.targetPose }
      : {}),
  };
}

async function generateCatalogReferenceTrajectory() {
  const catalogRocketId = referenceCatalogRocketId.value;
  if (!catalogRocketId || referenceLoading.value) return;
  if (
    referenceAuthoringLoadedRocketId.value !== catalogRocketId &&
    !(await loadReferenceAuthoringSeed(catalogRocketId))
  ) {
    return;
  }
  const referenceMissionInput = buildReferenceMissionInput(catalogRocketId);
  if (!referenceMissionInput) {
    referenceError.value =
      "Complete launch site and target before generating the reference trajectory.";
    return;
  }
  if (generatorSettingsError.value !== null) {
    referenceError.value = generatorSettingsError.value;
    return;
  }
  referenceLoading.value = true;
  startReferenceElapsedTimer();
  referenceError.value = null;
  try {
    if (referenceCatalogBaseline.baseline.value === null) {
      await referenceCatalogBaseline.refresh();
    }
    const catalogBaseline = referenceCatalogBaseline.baseline.value;
    if (catalogBaseline === null) {
      throw new Error(
        referenceCatalogBaseline.error.value?.message ??
          "Vehicle baseline is unavailable; generation stopped before sending ambiguous overrides.",
      );
    }
    // A mission-bound fork is authoritative when present.  Catalog-reference
    // authoring deliberately has no bound mutable draft, so its immutable
    // baseline supplies topology only; physical overrides remain null.
    const commandVehicleDraft = boundVehicleDraft.value ?? catalogBaseline;
    const ref = await generateReferenceTrajectory(
      catalogRocketId,
      "mission_generated_v1",
      referenceMissionInput,
      {
        refinementToleranceM: generatorRefinementToleranceM.value,
        refinementMaxIterations: generatorRefinementMaxIterations.value,
        generatorSettings: fixedChoice3Enabled.value
          ? generatorSettingsRequest()
          : undefined,
        enableHighMachCorrections: referenceHighMachCorrections.value,
        // Page 2 precedes GNC authoring, so reference generation records the
        // same typed starting policy that Stage 3 will materialize and expose.
        // This is GNC system policy, not a hidden catalog separation time.
        gncDiscreteCommands: deriveGncDiscreteCommands(commandVehicleDraft),
        onRecoveryStateChange: (recovering) => {
          referenceRecoveryActive.value = recovering;
        },
        vehicleOverrides: buildVehicleRunOverrides(
          boundVehicleDraft.value,
          catalogBaseline,
        ),
      },
    );
    referenceTrajectory.value = ref;
    patchCfg({
      referenceTrajectoryCaseId: ref.case_id,
      referenceTrajectoryHash: ref.artifact_sha256,
      referenceTrajectoryLegacyCase: ref.legacy_case,
      // Carries the generated-candidate identity. The deprecated
      // ``referenceTrajectoryGenerationHash`` spelling is intentionally NOT
      // emitted: writing it (even as ``null``) adds the key to the persisted
      // draft, and with the canonical hash also present the pair trips the
      // backend Rule #79 drift wall (AliasChoices consumes only one). Old
      // drafts that still carry it are coalesced server-side.
      referenceTrajectoryCandidateHash:
        ref.generation?.generation_artifact_sha256 ?? null,
    });
  } catch (err) {
    // Preserve FastAPI's actionable `detail` instead of reducing every 422
    // to Axios's opaque "Request failed with status code 422".
    referenceError.value = formatRunErrorMessage(err);
  } finally {
    referenceRecoveryActive.value = false;
    stopReferenceElapsedTimer();
    referenceLoading.value = false;
  }
}

async function adoptGeneratedReferenceForGnc() {
  const catalogRocketId = referenceCatalogRocketId.value;
  const generationHash = candidateGenerationHash.value;
  if (
    !catalogRocketId ||
    !generationHash ||
    !referenceAdoptable.value ||
    referenceAdopting.value ||
    isSigned.value
  ) {
    return;
  }
  const referenceMissionInput = buildReferenceMissionInput(catalogRocketId);
  if (!referenceMissionInput) {
    referenceError.value =
      "Complete launch site and target before adopting the reference for GNC.";
    return;
  }

  referenceAdopting.value = true;
  referenceError.value = null;
  const previousActive = {
    activeGncReferenceHash: cfg.value.activeGncReferenceHash ?? null,
    activeGncReferenceCaseId: cfg.value.activeGncReferenceCaseId ?? null,
    activeGncReferenceMissionSha256:
      cfg.value.activeGncReferenceMissionSha256 ?? null,
    activeGncReferenceRuntimeAcceptance:
      cfg.value.activeGncReferenceRuntimeAcceptance ?? null,
  };
  try {
    await mission.ensureCreated();
    const preflightSynced = await mission.flush();
    if (
      !preflightSynced ||
      !mission.serverId ||
      mission.serverVersion === null
    ) {
      throw new Error(
        mission.lastError ??
          "Save the mission before adopting its reference for GNC.",
      );
    }
    const adoption = await adoptReferenceTrajectory(
      mission.serverId,
      mission.serverVersion,
      catalogRocketId,
      generationHash,
      referenceMissionInput,
    );
    patchCfg({
      activeGncReferenceHash: adoption.generation_sha256,
      activeGncReferenceCaseId: adoption.case_id,
      activeGncReferenceMissionSha256: adoption.mission_solve_request_sha256,
      activeGncReferenceRuntimeAcceptance: adoption.runtime_acceptance,
    });
    await nextTick();
    if (!(await mission.flush())) {
      patchCfg(previousActive);
      await nextTick();
      throw new Error(
        mission.lastError ??
          "The validated reference could not be persisted to the mission.",
      );
    }
  } catch (err) {
    referenceError.value = err instanceof Error ? err.message : String(err);
  } finally {
    referenceAdopting.value = false;
  }
}

async function loadReferenceTrajectoryCases() {
  const catalogRocketId = referenceCatalogRocketId.value;
  referenceTrajectory.value = null;
  referenceError.value = null;
  if (!catalogRocketId) return;
  referenceCaseLoading.value = true;
  try {
    const generationHash = candidateGenerationHash.value;
    if (generationHash) {
      const generated = await fetchGeneratedReferenceTrajectory(generationHash);
      if (generated.rocket_id !== catalogRocketId) {
        throw new Error(
          "Saved generated reference belongs to a different rocket.",
        );
      }
      referenceTrajectory.value = generated;
    }
  } catch (err) {
    referenceError.value = err instanceof Error ? err.message : String(err);
  } finally {
    referenceCaseLoading.value = false;
  }
}

onMounted(() => {
  // Bootstrap a fresh trajectory record so downstream pages know this page has
  // been visited. A signed draft is frozen — never bootstrap it (the store
  // guard would no-op anyway; this keeps the intent explicit, Rule #31).
  if (!isSigned.value && mission.draft.trajectory === null) {
    mission.update({
      trajectory: freshTrajectory() as unknown as Record<string, unknown>,
    });
  }
  void loadReferenceTrajectoryCases();
  void loadReferenceAuthoringSeed();
});

watch(
  () => referenceCatalogRocketId.value,
  () => {
    void loadReferenceTrajectoryCases();
    void loadReferenceAuthoringSeed();
  },
);

// -- Wizard nav gating ------------------------------------------------------

const canContinue = computed(() => {
  if (isSigned.value) return true;
  return canGenerateReference.value && activeReferenceMatchesCandidate.value;
});
</script>

<template>
  <div class="space-y-10">
    <!-- ── Header ─────────────────────────────────────────────── -->
    <header class="space-y-3">
      <div class="text-2xs text-text-muted">
        {{ t("wizardChrome.pageLabel", { page: "2.9" }) }}
      </div>
      <h2
        class="font-display font-light text-text-primary"
        style="
          font-size: clamp(1.6rem, 3vw, 2.25rem);
          line-height: 1.1;
          letter-spacing: -0.025em;
        "
      >
        {{ t("stage2.page26.title") }}
      </h2>
      <p
        class="max-w-xl text-sm font-light leading-relaxed text-text-secondary"
      >
        {{ t("stage2.page26.subtitle") }}
      </p>
    </header>

    <section
      v-if="
        !isSigned &&
        (physics.pinnedLoading ||
          physics.pinnedLoadError ||
          !canGenerateReference)
      "
      class="space-y-3"
      aria-label="Reference generation readiness"
    >
      <div
        v-if="physics.pinnedLoading"
        role="status"
        data-testid="trajectory-binding-loading"
        class="rounded border border-line bg-graphite-surface/30 px-3 py-2 text-xs text-text-muted"
      >
        {{ t("trajectoryBody.bindingLoading") }}
      </div>
      <div
        v-else-if="physics.pinnedLoadError"
        role="alert"
        data-testid="trajectory-binding-error"
        class="rounded border border-danger/50 bg-danger/[0.08] px-3 py-2 text-xs text-danger"
      >
        {{
          t("trajectoryBody.bindingError", {
            reason: physics.pinnedLoadError,
          })
        }}
      </div>
      <div
        v-else-if="!canGenerateReference"
        class="rounded border border-warning/40 bg-warning/[0.06] px-3 py-2 text-xs text-warning"
      >
        Complete the mission type, launch site, target, and vehicle binding
        before generating the reference.
      </div>
    </section>

    <!-- ── Catalog reference trajectory generation ────────────── -->
    <section
      v-if="hasCatalogReferenceTrajectory"
      id="mission-guidance-reference"
      class="relative isolate overflow-hidden rounded-2xl border border-white/[0.08] bg-[linear-gradient(145deg,rgba(20,21,22,0.98),rgba(7,8,9,0.99)_48%,rgba(4,11,14,0.98))] shadow-[0_32px_90px_rgba(0,0,0,0.48),inset_0_1px_0_rgba(255,255,255,0.045)]"
      data-testid="catalog-reference-trajectory-card"
    >
      <div
        aria-hidden="true"
        class="pointer-events-none absolute -right-24 -top-32 h-80 w-80 rounded-full bg-accent/[0.07] blur-3xl"
      />
      <div
        aria-hidden="true"
        class="pointer-events-none absolute inset-x-0 top-0 h-px bg-gradient-to-r from-transparent via-accent/50 to-transparent"
      />

      <!-- Decision header: state, provenance, and the two actions belong to one surface. -->
      <div
        class="relative border-b border-white/[0.07] px-5 py-6 sm:px-7 sm:py-7"
      >
        <div
          class="grid gap-6 xl:grid-cols-[minmax(0,1fr)_17rem] xl:items-start"
        >
          <div class="min-w-0">
            <div class="mb-4 flex flex-wrap items-center gap-x-4 gap-y-2">
              <span
                class="font-mono text-[0.68rem] uppercase tracking-[0.18em] text-accent"
              >
                Stage 2.9 · Reference authority
              </span>
              <span
                class="hidden h-px w-10 bg-accent/30 sm:block"
                aria-hidden="true"
              />
              <span class="text-xs text-text-muted"
                >Generated decision artifact</span
              >
            </div>

            <div class="flex flex-wrap items-center gap-3">
              <h3
                class="font-display text-xl font-medium tracking-tight text-text-primary sm:text-[1.75rem]"
              >
                Reference trajectory generation
              </h3>
              <span
                v-if="cfg.referenceTrajectoryHash"
                class="inline-flex items-center gap-2 rounded-md border px-2.5 py-1 text-xs font-medium shadow-[inset_0_1px_0_rgba(255,255,255,0.04)]"
                :class="
                  referenceAccepted && !referenceHasDiagnosticWarnings
                    ? 'border-success/35 bg-success/[0.09] text-success'
                    : 'border-warning/35 bg-warning/[0.09] text-warning'
                "
                data-testid="reference-acceptance-badge"
              >
                <span
                  class="h-1.5 w-1.5 rounded-full"
                  :class="
                    referenceAccepted
                      ? referenceHasDiagnosticWarnings
                        ? 'bg-warning'
                        : 'bg-success shadow-[0_0_10px_rgba(39,166,68,0.8)]'
                      : 'bg-warning'
                  "
                  aria-hidden="true"
                />
                {{
                  referenceAccepted
                    ? referenceHasDiagnosticWarnings
                      ? "GNC-ready · open-plant miss is diagnostic"
                      : "software/SIL accepted · HIL deferred"
                    : "generation not valid"
                }}
              </span>
              <span
                v-if="cfg.activeGncReferenceHash"
                class="inline-flex items-center gap-2 rounded-md border px-2.5 py-1 text-xs font-medium"
                :class="
                  activeReferenceMatchesCandidate
                    ? 'border-success/35 bg-success/[0.09] text-success'
                    : 'border-warning/35 bg-warning/[0.09] text-warning'
                "
                data-testid="active-gnc-reference-badge"
              >
                <span
                  class="h-1.5 w-1.5 rounded-full"
                  :class="
                    activeReferenceMatchesCandidate
                      ? 'bg-success shadow-[0_0_10px_rgba(39,166,68,0.8)]'
                      : 'bg-warning'
                  "
                  aria-hidden="true"
                />
                {{
                  activeReferenceMatchesCandidate
                    ? "active in GNC · software/SIL"
                    : `GNC uses ${cfg.activeGncReferenceHash.slice(0, 8)}`
                }}
              </span>
            </div>

            <p
              class="mt-3 max-w-3xl text-sm font-light leading-6 text-text-secondary"
            >
              Generates launch geometry, pitch/bearing/lateral tables, and the
              physical path directly from this mission and its bound vehicle.
              The old system is not loaded or compared here. Guidance &amp;
              Control consumes the exact immutable package generated on this
              page.
            </p>

            <div
              v-if="cfg.referenceTrajectoryHash"
              class="mt-6 grid gap-y-4 border-t border-white/[0.07] pt-5 text-xs sm:grid-cols-3 sm:gap-x-6"
            >
              <div class="min-w-0 sm:border-r sm:border-white/[0.07]">
                <span class="block text-text-muted">Generation source</span>
                <div
                  class="mt-1 truncate font-mono text-[0.72rem] text-text-primary"
                >
                  {{ cfg.referenceTrajectoryLegacyCase }}
                </div>
              </div>
              <div class="min-w-0 sm:border-r sm:border-white/[0.07]">
                <span class="block text-text-muted">Artifact identity</span>
                <div class="mt-1 font-mono text-[0.72rem] text-text-primary">
                  {{ cfg.referenceTrajectoryHash?.slice(0, 12) }}
                </div>
              </div>
              <div v-if="referenceTrajectory" class="min-w-0">
                <span class="block text-text-muted">Resolved samples</span>
                <div class="mt-1 font-mono text-[0.72rem] text-text-primary">
                  {{
                    referenceTrajectory.guidance_params.pitch_program_schedule_s
                      .length
                  }}
                  pitch /
                  {{
                    referenceTrajectory.generation?.generated_reference
                      .position_samples?.length ?? 0
                  }}
                  path
                </div>
              </div>
            </div>
          </div>

          <aside
            class="space-y-3 xl:pt-1"
            aria-label="Reference trajectory actions"
          >
            <label
              class="block rounded-lg border border-white/[0.08] bg-white/[0.018] px-3 py-2.5"
            >
              <span class="block text-xs font-medium text-text-secondary">
                Open-plant authoring CP shift
              </span>
              <span
                class="mt-0.5 block text-[0.68rem] leading-relaxed text-text-muted"
              >
                Temporary centre-of-pressure station shift for this reference
                generation only. It adds no controller or actuator command and
                does not change ordinary simulation.
              </span>
              <span class="mt-2 flex items-center gap-2">
                <input
                  type="number"
                  min="-0.5"
                  max="0.5"
                  step="0.000001"
                  :value="referenceAuthoringCpShiftM"
                  :disabled="
                    referenceLoading || referenceAuthoringLoading || isSigned
                  "
                  class="min-w-0 flex-1 rounded border border-line-strong bg-black/20 px-2 py-1.5 font-mono text-xs text-text-primary outline-none focus:border-accent disabled:opacity-50"
                  data-testid="reference-authoring-cp-shift-input"
                  aria-label="Reference authoring centre-of-pressure shift in metres"
                  @change="updateReferenceAuthoringCpShift"
                />
                <span class="font-mono text-[0.68rem] text-text-muted">m</span>
              </span>
              <span
                class="mt-1.5 block font-mono text-[0.62rem] text-text-muted"
                data-testid="reference-authoring-cp-shift-source"
              >
                catalog seed
                {{ referenceAuthoringCatalogCpShiftM.toFixed(11) }} m · mission
                value is sealed into the artifact
              </span>
            </label>

            <button
              type="button"
              class="group flex w-full items-center justify-between rounded-lg border border-line-strong bg-white/[0.025] px-4 py-3 text-left text-sm text-text-secondary transition duration-250 ease-aerospace hover:border-accent/45 hover:bg-accent/[0.06] hover:text-text-primary disabled:cursor-not-allowed disabled:opacity-40"
              :disabled="
                referenceCaseLoading ||
                referenceLoading ||
                referenceAuthoringLoading ||
                generatorSettingsError !== null ||
                !canGenerateReference ||
                isSigned
              "
              data-testid="generate-reference-trajectory-button"
              @click="generateCatalogReferenceTrajectory"
            >
              <span>
                {{
                  referenceCaseLoading
                    ? "Loading reference cases…"
                    : referenceLoading
                      ? `Generating reference · ${referenceElapsedLabel} elapsed`
                      : cfg.referenceTrajectoryHash
                        ? "Regenerate from scratch"
                        : "Generate reference from scratch"
                }}
              </span>
              <span
                class="font-mono text-xs text-accent transition-transform group-hover:translate-x-0.5"
                aria-hidden="true"
                >↗</span
              >
            </button>
            <p
              v-if="referenceLoading"
              :class="
                referenceRecoveryActive
                  ? 'border-warning/35 bg-warning/[0.08] text-warning'
                  : 'border-accent/20 bg-accent/[0.045] text-text-muted'
              "
              class="rounded-lg border px-3 py-2 font-mono text-[0.7rem] leading-relaxed"
              data-testid="reference-generation-progress"
              aria-live="polite"
            >
              <template v-if="referenceRecoveryActive">
                The browser request timed out, but the server is still running
                the same durable generation request. Waiting for its saved
                result automatically — do not start a duplicate run.
              </template>
              <template v-else>
                Running deterministic launcher-geometry, table-authoring,
                Teta0-refinement, and final physical-path passes. Request
                identity and completion state are stored durably.
              </template>
            </p>

            <button
              type="button"
              class="flex w-full items-center justify-between rounded-lg border border-success/45 bg-success/[0.1] px-4 py-3 text-left text-sm font-medium text-success shadow-[inset_0_1px_0_rgba(255,255,255,0.04)] transition duration-250 ease-aerospace hover:border-success/70 hover:bg-success/[0.16] disabled:cursor-not-allowed disabled:border-line disabled:bg-transparent disabled:text-text-muted disabled:opacity-60 disabled:shadow-none"
              :disabled="
                referenceLoading ||
                referenceAdopting ||
                isSigned ||
                !candidateGenerationHash ||
                !referenceAdoptable ||
                activeReferenceMatchesCandidate
              "
              data-testid="adopt-reference-for-gnc-button"
              @click="adoptGeneratedReferenceForGnc"
            >
              <span>
                {{
                  referenceAdopting
                    ? "Adopting for Guidance & Control…"
                    : activeReferenceMatchesCandidate
                      ? "Active in Guidance & Control"
                      : "Use for Guidance & Control"
                }}
              </span>
              <span class="text-base" aria-hidden="true">→</span>
            </button>
            <p
              v-if="candidateGenerationHash && !referenceAdoptable"
              class="border-l-2 border-warning/55 bg-warning/[0.05] px-3 py-2 text-xs leading-5 text-warning"
              data-testid="reference-adoption-blocked"
            >
              This generated candidate remains available for inspection, but it
              cannot become the active GNC reference until every mission
              validity check passes.
            </p>
            <p
              v-else-if="activeReferenceMatchesCandidate"
              class="border-l-2 border-success/55 bg-success/[0.05] px-3 py-2 text-xs leading-5 text-success"
              data-testid="reference-adoption-active"
            >
              The exact tetac/psic/zm package is accepted and active in GNC
              within the current software/SIL scope. HIL remains a separate
              whole-system campaign, and control tuning follows the Phase 2.6D
              causal gate.
            </p>
          </aside>
        </div>
      </div>

      <div
        class="relative border-b border-white/[0.07] px-5 py-5 sm:px-7"
        data-testid="reference-generator-settings"
      >
        <details
          class="group rounded-xl border border-white/[0.08] bg-black/20"
        >
          <summary
            class="flex cursor-pointer list-none items-center justify-between gap-4 px-4 py-3.5"
          >
            <span>
              <span class="block text-sm font-medium text-text-primary">
                Reference generator settings
              </span>
              <span class="mt-0.5 block text-xs text-text-muted">
                Adaptive system solver by default · selected vehicle physics
              </span>
            </span>
            <span
              class="inline-flex shrink-0 items-center gap-2 rounded-md border px-2.5 py-1 font-mono text-[0.65rem] uppercase tracking-[0.12em]"
              :class="
                fixedChoice3Enabled
                  ? 'border-warning/35 bg-warning/[0.08] text-warning'
                  : 'border-accent/30 bg-accent/[0.06] text-accent'
              "
              data-testid="reference-generator-mode"
            >
              {{ fixedChoice3Enabled ? "fixed Choice-3 override" : "system adaptive" }}
            </span>
          </summary>

          <div class="space-y-4 border-t border-white/[0.07] p-4">
            <div class="flex flex-wrap items-start justify-between gap-3">
              <p class="max-w-3xl text-xs leading-5 text-text-muted">
                The normal solver measures the response of the selected
                vehicle and does not use range-band gains. Editing a fixed
                Choice-3 field below explicitly enables that override; neither
                mode changes the rocket catalog.
              </p>
              <div class="flex flex-wrap gap-2">
                <button
                  v-if="fixedChoice3Enabled"
                  type="button"
                  class="rounded-md border border-accent/35 px-3 py-1.5 text-xs text-accent transition hover:border-accent/60 disabled:cursor-not-allowed disabled:opacity-40"
                  :disabled="referenceLoading || isSigned"
                  data-testid="use-system-adaptive-generator"
                  @click="useSystemAdaptiveGenerator"
                >
                  Use system adaptive solver
                </button>
                <button
                  type="button"
                  class="rounded-md border border-line-strong px-3 py-1.5 text-xs text-text-secondary transition hover:border-accent/45 hover:text-text-primary disabled:cursor-not-allowed disabled:opacity-40"
                  :disabled="
                    referenceLoading || isSigned || !generatorSettingsEdited
                  "
                  data-testid="reset-fixed-choice3-generator-settings"
                  @click="resetGeneratorSettings"
                >
                  Restore fixed defaults
                </button>
              </div>
            </div>

            <fieldset
              class="rounded-lg border border-white/[0.07] bg-white/[0.015] p-3"
            >
              <legend
                class="px-1 font-mono text-[0.66rem] uppercase tracking-[0.14em] text-accent"
              >
                Convergence
              </legend>
              <div class="mt-2 grid gap-3 sm:grid-cols-2">
                <label class="text-xs text-text-secondary">
                  <span class="mb-1 block">Acceptance tolerance · m</span>
                  <input
                    v-model.number="generatorRefinementToleranceM"
                    type="number"
                    min="0.001"
                    max="10000"
                    step="1"
                    :disabled="referenceLoading || isSigned"
                    class="w-full rounded border border-line-strong bg-black/25 px-2.5 py-2 font-mono text-xs text-text-primary outline-none focus:border-accent disabled:opacity-50"
                    data-testid="reference-refinement-tolerance-input"
                  />
                </label>
                <label class="text-xs text-text-secondary">
                  <span class="mb-1 block">Maximum iterations · each pass</span>
                  <input
                    v-model.number="generatorRefinementMaxIterations"
                    type="number"
                    min="1"
                    max="100"
                    step="1"
                    :disabled="referenceLoading || isSigned"
                    class="w-full rounded border border-line-strong bg-black/25 px-2.5 py-2 font-mono text-xs text-text-primary outline-none focus:border-accent disabled:opacity-50"
                    data-testid="reference-max-iterations-input"
                  />
                </label>
              </div>
            </fieldset>

            <fieldset
              class="rounded-lg border border-white/[0.07] bg-white/[0.015] p-3"
            >
              <legend
                class="px-1 font-mono text-[0.66rem] uppercase tracking-[0.14em] text-accent"
              >
                Launcher solve
              </legend>
              <div class="mt-2 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
                <label class="text-xs text-text-secondary">
                  <span class="mb-1 block">Initial elevation · deg</span>
                  <input
                    v-model.number="
                      generatorSettings.launcherInitialElevationDeg
                    "
                    type="number"
                    min="1"
                    max="89.999"
                    step="0.001"
                    :disabled="referenceLoading || isSigned"
                    class="w-full rounded border border-line-strong bg-black/25 px-2.5 py-2 font-mono text-xs text-text-primary outline-none focus:border-accent disabled:opacity-50"
                    data-testid="fixed-choice3-launcher-initial-elevation-input"
                  />
                </label>
                <label class="text-xs text-text-secondary">
                  <span class="mb-1 block">Initial aiming · deg</span>
                  <input
                    v-model.number="generatorSettings.launcherInitialAimingDeg"
                    type="number"
                    min="-45"
                    max="45"
                    step="0.001"
                    :disabled="referenceLoading || isSigned"
                    class="w-full rounded border border-line-strong bg-black/25 px-2.5 py-2 font-mono text-xs text-text-primary outline-none focus:border-accent disabled:opacity-50"
                    data-testid="fixed-choice3-launcher-initial-aiming-input"
                  />
                </label>
                <label class="text-xs text-text-secondary">
                  <span class="mb-1 block">Near/far boundary · m</span>
                  <input
                    v-model.number="
                      generatorSettings.launcherNearRangeThresholdM
                    "
                    type="number"
                    min="1"
                    step="1000"
                    :disabled="referenceLoading || isSigned"
                    class="w-full rounded border border-line-strong bg-black/25 px-2.5 py-2 font-mono text-xs text-text-primary outline-none focus:border-accent disabled:opacity-50"
                    data-testid="fixed-choice3-launcher-range-threshold-input"
                  />
                </label>
                <label class="text-xs text-text-secondary">
                  <span class="mb-1 block">Elevation ceiling · deg</span>
                  <input
                    v-model.number="
                      generatorSettings.launcherElevationCeilingDeg
                    "
                    type="number"
                    min="2"
                    max="90"
                    step="0.1"
                    :disabled="referenceLoading || isSigned"
                    class="w-full rounded border border-line-strong bg-black/25 px-2.5 py-2 font-mono text-xs text-text-primary outline-none focus:border-accent disabled:opacity-50"
                    data-testid="fixed-choice3-launcher-ceiling-input"
                  />
                </label>
                <label class="text-xs text-text-secondary">
                  <span class="mb-1 block">Near pitch gain</span>
                  <input
                    v-model.number="generatorSettings.launcherNearPitchGain"
                    type="number"
                    min="0.001"
                    step="0.1"
                    :disabled="referenceLoading || isSigned"
                    class="w-full rounded border border-line-strong bg-black/25 px-2.5 py-2 font-mono text-xs text-text-primary outline-none focus:border-accent disabled:opacity-50"
                  />
                </label>
                <label class="text-xs text-text-secondary">
                  <span class="mb-1 block">Near aiming gain</span>
                  <input
                    v-model.number="generatorSettings.launcherNearAimingGain"
                    type="number"
                    min="0.001"
                    step="0.1"
                    :disabled="referenceLoading || isSigned"
                    class="w-full rounded border border-line-strong bg-black/25 px-2.5 py-2 font-mono text-xs text-text-primary outline-none focus:border-accent disabled:opacity-50"
                  />
                </label>
                <label class="text-xs text-text-secondary">
                  <span class="mb-1 block">Far pitch gain</span>
                  <input
                    v-model.number="generatorSettings.launcherFarPitchGain"
                    type="number"
                    min="0.001"
                    step="0.1"
                    :disabled="referenceLoading || isSigned"
                    class="w-full rounded border border-line-strong bg-black/25 px-2.5 py-2 font-mono text-xs text-text-primary outline-none focus:border-accent disabled:opacity-50"
                    data-testid="fixed-choice3-launcher-far-pitch-gain-input"
                  />
                </label>
                <label class="text-xs text-text-secondary">
                  <span class="mb-1 block">Far aiming gain</span>
                  <input
                    v-model.number="generatorSettings.launcherFarAimingGain"
                    type="number"
                    min="0.001"
                    step="0.1"
                    :disabled="referenceLoading || isSigned"
                    class="w-full rounded border border-line-strong bg-black/25 px-2.5 py-2 font-mono text-xs text-text-primary outline-none focus:border-accent disabled:opacity-50"
                    data-testid="fixed-choice3-launcher-far-aiming-gain-input"
                  />
                </label>
              </div>
            </fieldset>

            <fieldset
              class="rounded-lg border border-white/[0.07] bg-white/[0.015] p-3"
            >
              <legend
                class="px-1 font-mono text-[0.66rem] uppercase tracking-[0.14em] text-accent"
              >
                Table authoring and Teta0 replay
              </legend>
              <div class="mt-2 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
                <label class="text-xs text-text-secondary">
                  <span class="mb-1 block">Table-authoring Teta0 · deg</span>
                  <input
                    v-model.number="generatorSettings.tableAuthoringTeta0Deg"
                    type="number"
                    min="1"
                    max="89.999"
                    step="0.000001"
                    :disabled="referenceLoading || isSigned"
                    class="w-full rounded border border-line-strong bg-black/25 px-2.5 py-2 font-mono text-xs text-text-primary outline-none focus:border-accent disabled:opacity-50"
                    data-testid="fixed-choice3-table-teta0-input"
                  />
                </label>
                <label class="text-xs text-text-secondary">
                  <span class="mb-1 block">Replay Teta0 seed · deg</span>
                  <input
                    v-model.number="generatorSettings.basePitchInitialDeg"
                    type="number"
                    min="1"
                    max="79.999"
                    step="0.001"
                    :disabled="referenceLoading || isSigned"
                    class="w-full rounded border border-line-strong bg-black/25 px-2.5 py-2 font-mono text-xs text-text-primary outline-none focus:border-accent disabled:opacity-50"
                    data-testid="fixed-choice3-base-pitch-initial-input"
                  />
                </label>
                <label class="text-xs text-text-secondary">
                  <span class="mb-1 block">Stage-1 max range · m</span>
                  <input
                    v-model.number="generatorSettings.stage1MaxRangeM"
                    type="number"
                    min="1"
                    step="1000"
                    :disabled="referenceLoading || isSigned"
                    class="w-full rounded border border-line-strong bg-black/25 px-2.5 py-2 font-mono text-xs text-text-primary outline-none focus:border-accent disabled:opacity-50"
                    data-testid="fixed-choice3-stage1-max-range-input"
                  />
                </label>
                <label class="text-xs text-text-secondary">
                  <span class="mb-1 block">Stage-1 Teta0 gain</span>
                  <input
                    v-model.number="generatorSettings.basePitchStage1Gain"
                    type="number"
                    min="0.001"
                    step="0.1"
                    :disabled="referenceLoading || isSigned"
                    class="w-full rounded border border-line-strong bg-black/25 px-2.5 py-2 font-mono text-xs text-text-primary outline-none focus:border-accent disabled:opacity-50"
                    data-testid="fixed-choice3-stage1-teta0-gain-input"
                  />
                </label>
                <label class="text-xs text-text-secondary">
                  <span class="mb-1 block">Teta0 ceiling · deg</span>
                  <input
                    v-model.number="generatorSettings.basePitchCeilingDeg"
                    type="number"
                    min="2"
                    max="90"
                    step="0.1"
                    :disabled="referenceLoading || isSigned"
                    class="w-full rounded border border-line-strong bg-black/25 px-2.5 py-2 font-mono text-xs text-text-primary outline-none focus:border-accent disabled:opacity-50"
                  />
                </label>
                <label class="text-xs text-text-secondary">
                  <span class="mb-1 block">Linearization after burn · s</span>
                  <input
                    v-model.number="
                      generatorSettings.linearizationDelayFromBurnS
                    "
                    type="number"
                    min="0.001"
                    step="0.1"
                    :disabled="referenceLoading || isSigned"
                    class="w-full rounded border border-line-strong bg-black/25 px-2.5 py-2 font-mono text-xs text-text-primary outline-none focus:border-accent disabled:opacity-50"
                  />
                </label>
              </div>
            </fieldset>

            <details
              class="rounded-lg border border-white/[0.07] bg-white/[0.015]"
            >
              <summary
                class="cursor-pointer px-3 py-3 text-xs font-medium text-text-secondary"
              >
                Long-range Teta0 bands
              </summary>
              <div
                class="grid gap-3 border-t border-white/[0.07] p-3 sm:grid-cols-2 lg:grid-cols-3"
              >
                <label
                  v-for="(
                    _rangeBreak, index
                  ) in generatorSettings.basePitchRangeBreaksM"
                  :key="`fixed-choice3-range-break-${index}`"
                  class="text-xs text-text-secondary"
                >
                  <span class="mb-1 block"
                    >Range break {{ index + 1 }} · m</span
                  >
                  <input
                    v-model.number="
                      generatorSettings.basePitchRangeBreaksM[index]
                    "
                    type="number"
                    min="1"
                    step="1000"
                    :disabled="referenceLoading || isSigned"
                    class="w-full rounded border border-line-strong bg-black/25 px-2.5 py-2 font-mono text-xs text-text-primary outline-none focus:border-accent disabled:opacity-50"
                    :data-testid="`fixed-choice3-base-pitch-range-break-${index}`"
                  />
                </label>
                <label class="text-xs text-text-secondary">
                  <span class="mb-1 block">Gain below 1500 km band</span>
                  <input
                    v-model.number="generatorSettings.basePitchGainBelow1500Km"
                    type="number"
                    min="0.001"
                    step="0.1"
                    :disabled="referenceLoading || isSigned"
                    class="w-full rounded border border-line-strong bg-black/25 px-2.5 py-2 font-mono text-xs text-text-primary outline-none focus:border-accent disabled:opacity-50"
                  />
                </label>
                <label class="text-xs text-text-secondary">
                  <span class="mb-1 block">Gain below 1700 km band</span>
                  <input
                    v-model.number="generatorSettings.basePitchGainBelow1700Km"
                    type="number"
                    min="0.001"
                    step="0.1"
                    :disabled="referenceLoading || isSigned"
                    class="w-full rounded border border-line-strong bg-black/25 px-2.5 py-2 font-mono text-xs text-text-primary outline-none focus:border-accent disabled:opacity-50"
                  />
                </label>
                <label class="text-xs text-text-secondary">
                  <span class="mb-1 block">Gain below 1900 km band</span>
                  <input
                    v-model.number="generatorSettings.basePitchGainBelow1900Km"
                    type="number"
                    min="0.001"
                    step="0.1"
                    :disabled="referenceLoading || isSigned"
                    class="w-full rounded border border-line-strong bg-black/25 px-2.5 py-2 font-mono text-xs text-text-primary outline-none focus:border-accent disabled:opacity-50"
                  />
                </label>
                <label class="text-xs text-text-secondary">
                  <span class="mb-1 block">Gain below 2200 km band</span>
                  <input
                    v-model.number="generatorSettings.basePitchGainBelow2200Km"
                    type="number"
                    min="0.001"
                    step="0.1"
                    :disabled="referenceLoading || isSigned"
                    class="w-full rounded border border-line-strong bg-black/25 px-2.5 py-2 font-mono text-xs text-text-primary outline-none focus:border-accent disabled:opacity-50"
                  />
                </label>
                <label class="text-xs text-text-secondary">
                  <span class="mb-1 block">Gain at/above 2200 km band</span>
                  <input
                    v-model.number="
                      generatorSettings.basePitchGainAtOrAbove2200Km
                    "
                    type="number"
                    min="0.001"
                    step="0.1"
                    :disabled="referenceLoading || isSigned"
                    class="w-full rounded border border-line-strong bg-black/25 px-2.5 py-2 font-mono text-xs text-text-primary outline-none focus:border-accent disabled:opacity-50"
                  />
                </label>
              </div>
            </details>

            <p
              v-if="generatorSettingsError"
              role="alert"
              class="rounded-md border border-danger/40 bg-danger/[0.08] px-3 py-2 text-xs text-danger"
              data-testid="fixed-choice3-generator-settings-error"
            >
              {{ generatorSettingsError }}
            </p>
          </div>
        </details>
      </div>

      <div v-if="referenceTrajectory?.generation" class="relative">
        <!-- Shape-adequate decision view: the trajectory is the visual signature. -->
        <div
          class="grid border-b border-white/[0.07] xl:grid-cols-[minmax(0,1.7fr)_minmax(16rem,0.72fr)]"
        >
          <figure class="relative min-w-0 px-5 py-6 sm:px-7 sm:py-8">
            <figcaption
              class="mb-5 flex flex-wrap items-end justify-between gap-3"
            >
              <div>
                <div class="text-xs font-medium text-text-primary">
                  Generated mission trajectory
                </div>
                <div class="mt-1 text-xs text-text-muted">
                  Range / altitude profile · normalized view
                </div>
              </div>
              <div
                class="flex flex-wrap gap-x-4 gap-y-2 text-xs text-text-secondary"
              >
                <span class="inline-flex items-center gap-2">
                  <span
                    class="h-0.5 w-6 bg-accent shadow-[0_0_8px_rgba(79,184,214,0.75)]"
                    aria-hidden="true"
                  />
                  generated physical path
                </span>
              </div>
            </figcaption>

            <div
              class="relative overflow-hidden rounded-xl border border-white/[0.08] bg-[radial-gradient(circle_at_60%_12%,rgba(79,184,214,0.08),transparent_38%),linear-gradient(180deg,rgba(1,1,2,0.78),rgba(8,9,10,0.94))] shadow-[inset_0_1px_0_rgba(255,255,255,0.035)]"
            >
              <div
                class="pointer-events-none absolute inset-0 bg-[linear-gradient(rgba(255,255,255,0.025)_1px,transparent_1px),linear-gradient(90deg,rgba(255,255,255,0.025)_1px,transparent_1px)] bg-[size:40px_40px]"
                aria-hidden="true"
              />
              <svg
                v-if="referencePlot.points"
                viewBox="0 0 240 100"
                preserveAspectRatio="none"
                class="relative h-64 w-full sm:h-72 xl:h-80"
                role="img"
                aria-label="Generated mission reference trajectory"
                data-testid="reference-path-plot"
              >
                <defs>
                  <filter
                    id="reference-trajectory-glow"
                    x="-20%"
                    y="-20%"
                    width="140%"
                    height="140%"
                  >
                    <feGaussianBlur stdDeviation="1.2" result="blur" />
                    <feMerge>
                      <feMergeNode in="blur" />
                      <feMergeNode in="SourceGraphic" />
                    </feMerge>
                  </filter>
                </defs>
                <line
                  x1="8"
                  y1="92"
                  x2="232"
                  y2="92"
                  stroke="rgba(194,201,216,0.2)"
                  stroke-width="0.6"
                />
                <line
                  x1="8"
                  y1="92"
                  x2="8"
                  y2="12"
                  stroke="rgba(194,201,216,0.16)"
                  stroke-width="0.6"
                />
                <polyline
                  :points="referencePlot.points"
                  fill="none"
                  stroke="rgb(79,184,214)"
                  stroke-width="1.4"
                  stroke-linecap="round"
                  stroke-linejoin="round"
                  vector-effect="non-scaling-stroke"
                  data-testid="reference-path-generated-line"
                />
              </svg>
              <div
                v-else
                class="flex h-64 items-center justify-center px-6 text-center text-sm text-text-muted sm:h-72 xl:h-80"
              >
                Generated trajectory samples are not available.
              </div>
              <div
                class="absolute bottom-3 left-4 font-mono text-[0.62rem] uppercase tracking-[0.12em] text-text-muted"
              >
                Launch
              </div>
              <div
                class="absolute bottom-3 right-4 font-mono text-[0.62rem] uppercase tracking-[0.12em] text-text-muted"
              >
                Terminal range
              </div>
            </div>
          </figure>

          <aside
            class="border-t border-white/[0.07] bg-white/[0.018] px-5 py-6 sm:px-7 sm:py-8 xl:border-l xl:border-t-0"
            :class="
              referenceAccepted && !referenceHasDiagnosticWarnings
                ? 'shadow-[inset_3px_0_0_rgba(39,166,68,0.45)]'
                : 'shadow-[inset_3px_0_0_rgba(240,191,0,0.45)]'
            "
            data-testid="reference-generation-acceptance"
          >
            <div class="flex items-center justify-between gap-3">
              <span class="text-xs text-text-muted"
                >GNC reference handoff gate</span
              >
              <span
                class="font-mono text-[0.64rem] uppercase tracking-[0.12em] text-text-muted"
                >blocking integrity checks must pass</span
              >
            </div>
            <div
              class="mt-3 font-display text-lg font-medium"
              :class="referenceAccepted ? 'text-success' : 'text-warning'"
            >
              {{
                referenceAccepted
                  ? referenceHasDiagnosticWarnings
                    ? "GNC handoff ready · terminal miss remains diagnostic"
                    : "Software/SIL runtime accepted"
                  : "Mission reference invalid"
              }}
            </div>

            <div
              class="mt-6 divide-y divide-white/[0.07] border-y border-white/[0.07]"
            >
              <div
                v-for="check in referenceTrajectory.generation.acceptance
                  .checks"
                :key="check.metric"
                class="py-4"
                :data-testid="`reference-check-${check.metric}`"
              >
                <div class="flex items-start justify-between gap-3">
                  <span class="text-xs leading-5 text-text-secondary">{{
                    generationMetricLabel(check.metric)
                  }}</span>
                  <span
                    class="font-mono text-[0.65rem]"
                    :class="
                      check.passed
                        ? 'text-success'
                        : generationCheckIsDiagnostic(check)
                          ? 'text-warning'
                          : 'text-danger'
                    "
                  >
                    {{ generationCheckVerdict(check) }}
                  </span>
                </div>
                <div class="mt-2 flex items-baseline justify-between gap-3">
                  <span class="font-mono text-lg text-text-primary">
                    {{ formatEvidenceNumber(check.value) }}
                    <small class="text-[0.65rem] text-text-muted">{{
                      generationMetricUnit(check.metric)
                    }}</small>
                  </span>
                  <span class="font-mono text-[0.65rem] text-text-muted">
                    {{
                      generationCheckIsDiagnostic(check)
                        ? "diagnostic target ≤"
                        : "limit ≤"
                    }}
                    {{ formatEvidenceNumber(check.limit) }}
                    {{ generationMetricUnit(check.metric) }}
                  </span>
                </div>
              </div>
              <div
                v-if="
                  referenceTrajectory.generation.acceptance.checks.length === 0
                "
                class="py-5 text-xs leading-5 text-text-muted"
              >
                The generation artifact carries an accepted aggregate verdict;
                no individual metric rows were returned.
              </div>
            </div>
          </aside>
        </div>

        <MissionGuidanceReferenceViewer
          :reference="referenceTrajectory"
          :active-in-gnc="activeReferenceMatchesCandidate"
        />

        <!-- Connected generation sequence, not three independent cards. -->
        <section
          class="border-b border-white/[0.07] px-5 py-7 sm:px-7 sm:py-9"
          aria-labelledby="reference-generation-sequence-title"
        >
          <div class="mb-7 flex flex-wrap items-end justify-between gap-3">
            <div>
              <h4
                id="reference-generation-sequence-title"
                class="text-sm font-medium text-text-primary"
              >
                Generation sequence
              </h4>
              <p class="mt-1 text-xs text-text-muted">
                Three deterministic stages produce the candidate package.
              </p>
            </div>
            <span class="font-mono text-[0.65rem] text-text-muted"
              >01—03 / resolved</span
            >
          </div>

          <div class="relative grid gap-8 md:grid-cols-3 md:gap-0">
            <div
              class="absolute left-[8%] right-[8%] top-4 hidden h-px bg-gradient-to-r from-accent/45 via-accent/20 to-accent/45 md:block"
              aria-hidden="true"
            />

            <article
              class="relative min-w-0 md:pr-7"
              data-testid="launch-geometry-solution"
            >
              <div
                class="relative z-10 flex h-8 w-8 items-center justify-center rounded-full border border-accent/45 bg-graphite-panel font-mono text-[0.65rem] text-accent shadow-[0_0_18px_rgba(79,184,214,0.13)]"
              >
                01
              </div>
              <h5 class="mt-5 text-sm font-medium text-text-primary">
                Launcher geometry
              </h5>
              <div class="mt-4 grid grid-cols-2 gap-x-4 gap-y-3 text-xs">
                <div>
                  <span class="block text-text-muted">Elevation</span
                  ><strong
                    class="mt-1 block font-mono font-normal text-text-primary"
                    >{{
                      referenceTrajectory.generation.launch_geometry_solution.final_launcher_elevation_deg.toFixed(
                        3,
                      )
                    }}°</strong
                  >
                </div>
                <div>
                  <span class="block text-text-muted">Aiming</span
                  ><strong
                    class="mt-1 block font-mono font-normal text-text-primary"
                    >{{
                      referenceTrajectory.generation.launch_geometry_solution.final_aiming_angle_deg.toFixed(
                        3,
                      )
                    }}°</strong
                  >
                </div>
                <div>
                  <span class="block text-text-muted">Miss</span
                  ><strong
                    class="mt-1 block font-mono font-normal text-text-primary"
                    >{{
                      referenceTrajectory.generation.launch_geometry_solution.final_miss_m.toFixed(
                        1,
                      )
                    }}
                    m</strong
                  >
                </div>
                <div>
                  <span class="block text-text-muted">Iterations</span
                  ><strong
                    class="mt-1 block font-mono font-normal text-text-primary"
                    >{{
                      referenceTrajectory.generation.launch_geometry_solution
                        .iterations.length
                    }}</strong
                  >
                </div>
              </div>
              <div class="mt-4 text-xs text-text-secondary">
                Status:
                {{
                  referenceTrajectory.generation.launch_geometry_solution.status
                }}
              </div>
              <div
                class="mt-2 break-all font-mono text-[0.64rem] leading-4 text-text-muted"
              >
                {{
                  referenceTrajectory.generation.launch_geometry_solution
                    .algorithm
                }}
              </div>
            </article>

            <article
              class="relative min-w-0 border-white/[0.07] md:border-l md:px-7"
              data-testid="ascent-attitude-schedule"
            >
              <div
                class="relative z-10 flex h-8 w-8 items-center justify-center rounded-full border border-accent/45 bg-graphite-panel font-mono text-[0.65rem] text-accent shadow-[0_0_18px_rgba(79,184,214,0.13)]"
              >
                02
              </div>
              <h5 class="mt-5 text-sm font-medium text-text-primary">
                Attitude tables
              </h5>
              <div class="mt-4 grid grid-cols-2 gap-x-4 gap-y-3 text-xs">
                <div>
                  <span class="block text-text-muted">Knots</span
                  ><strong
                    class="mt-1 block font-mono font-normal text-text-primary"
                    >{{
                      referenceTrajectory.generation.ascent_attitude_schedule
                        .pitch_schedule.length
                    }}</strong
                  >
                </div>
                <div>
                  <span class="block text-text-muted">Lateral knots</span
                  ><strong
                    class="mt-1 block font-mono font-normal text-text-primary"
                    >{{ referenceScheduleEvidence.lateralKnots }}</strong
                  >
                </div>
                <div>
                  <span class="block text-text-muted">Start time</span
                  ><strong
                    class="mt-1 block font-mono font-normal text-text-primary"
                    >{{
                      formatEvidenceNumber(referenceScheduleEvidence.startTimeS)
                    }}
                    s</strong
                  >
                </div>
                <div>
                  <span class="block text-text-muted">End time</span
                  ><strong
                    class="mt-1 block font-mono font-normal text-text-primary"
                    >{{
                      formatEvidenceNumber(referenceScheduleEvidence.endTimeS)
                    }}
                    s</strong
                  >
                </div>
              </div>
              <div class="mt-4 text-xs text-text-secondary">
                Generated knots:
                <span class="font-mono text-text-primary">{{
                  referenceScheduleEvidence.knots
                }}</span>
              </div>
              <div
                class="mt-2 break-all font-mono text-[0.64rem] leading-4 text-text-muted"
              >
                {{
                  referenceTrajectory.generation.ascent_attitude_schedule.source
                }}
              </div>
            </article>

            <article
              class="relative min-w-0 border-white/[0.07] md:border-l md:pl-7"
              data-testid="generated-reference-path"
            >
              <div
                class="relative z-10 flex h-8 w-8 items-center justify-center rounded-full border border-accent/45 bg-graphite-panel font-mono text-[0.65rem] text-accent shadow-[0_0_18px_rgba(79,184,214,0.13)]"
              >
                03
              </div>
              <h5 class="mt-5 text-sm font-medium text-text-primary">
                Reference path
              </h5>
              <div class="mt-4 grid grid-cols-2 gap-x-4 gap-y-3 text-xs">
                <div>
                  <span class="block text-text-muted">Teta0</span
                  ><strong
                    class="mt-1 block font-mono font-normal text-text-primary"
                    >{{
                      formatEvidenceNumber(
                        referenceGenerationEvidence.teta0Deg,
                      )
                    }}°</strong
                  >
                </div>
                <div>
                  <span class="block text-text-muted">Miss</span
                  ><strong
                    class="mt-1 block font-mono font-normal text-text-primary"
                    >{{
                      formatEvidenceNumber(referenceGenerationEvidence.missM)
                    }}
                    m</strong
                  >
                </div>
                <div>
                  <span class="block text-text-muted">Path rows</span
                  ><strong
                    class="mt-1 block font-mono font-normal text-text-primary"
                    >{{ referenceGenerationEvidence.pathRows }}</strong
                  >
                </div>
                <div>
                  <span class="block text-text-muted">Iterations</span
                  ><strong
                    class="mt-1 block font-mono font-normal text-text-primary"
                    >{{ referenceGenerationEvidence.iterations }}</strong
                  >
                </div>
              </div>
              <div class="mt-4 text-xs text-text-secondary">
                Status:
                {{ referenceGenerationEvidence.status }}
              </div>
              <div
                class="mt-2 break-all font-mono text-[0.64rem] leading-4 text-text-muted"
              >
                {{ referenceGenerationEvidence.algorithm }}
              </div>
            </article>
          </div>
        </section>

        <!-- Package evidence is one coherent technical ledger. -->
        <div
          v-if="referenceTrajectory?.reference_package"
          class="border-b border-white/[0.07] px-5 py-7 sm:px-7 sm:py-9"
          data-testid="reference-package-completeness"
        >
          <div
            class="flex flex-col gap-5 sm:flex-row sm:items-end sm:justify-between"
          >
            <div>
              <h4 class="text-sm font-medium text-text-primary">
                Reference package completeness
              </h4>
              <div
                class="mt-2 flex flex-wrap gap-x-5 gap-y-2 text-xs text-text-secondary"
              >
                <span
                  >Guidance replay
                  <span
                    class="ml-1 font-medium"
                    :class="
                      referenceTrajectory.reference_package.completeness
                        .ready_for_guidance_replay
                        ? 'text-success'
                        : 'text-warning'
                    "
                  >
                    {{
                      referenceTrajectory.reference_package.completeness
                        .ready_for_guidance_replay
                        ? "ready"
                        : "incomplete"
                    }}
                  </span>
                </span>
                <span
                  >Control tuning reference
                  <span
                    class="ml-1 font-medium"
                    :class="
                      referenceTrajectory.reference_package.completeness
                        .ready_for_control_tuning_reference
                        ? 'text-success'
                        : 'text-warning'
                    "
                  >
                    {{
                      referenceTrajectory.reference_package.completeness
                        .ready_for_control_tuning_reference
                        ? "ready"
                        : "incomplete"
                    }}
                  </span>
                </span>
              </div>
            </div>
            <span class="break-all font-mono text-[0.64rem] text-text-muted">
              {{ referenceTrajectory.reference_package.schema }}
            </span>
          </div>

          <div
            class="mt-6 overflow-hidden rounded-lg border border-white/[0.07] bg-black/15"
          >
            <div
              class="hidden grid-cols-[minmax(9rem,0.8fr)_minmax(10rem,1fr)_5rem_minmax(12rem,1.2fr)_5.5rem] gap-4 border-b border-white/[0.07] bg-white/[0.025] px-4 py-2.5 text-[0.64rem] uppercase tracking-[0.1em] text-text-muted lg:grid"
            >
              <span>Component / consumer</span><span>Source</span
              ><span>Samples</span><span>Evidence note</span><span>Status</span>
            </div>
            <article
              v-for="row in referencePackageRows"
              :key="row.id"
              class="grid gap-3 border-b border-white/[0.06] px-4 py-4 text-xs last:border-b-0 lg:grid-cols-[minmax(9rem,0.8fr)_minmax(10rem,1fr)_5rem_minmax(12rem,1.2fr)_5.5rem] lg:items-start lg:gap-4"
            >
              <div class="min-w-0">
                <div class="font-medium text-text-primary">
                  {{ row.label }}
                </div>
                <div class="mt-1 break-words text-text-muted">
                  {{ row.component.consumer }}
                </div>
              </div>
              <div
                class="min-w-0 break-all font-mono text-[0.65rem] leading-4 text-text-muted"
              >
                <span class="mr-1 text-text-secondary lg:hidden">Source:</span
                >{{ row.component.source }}
              </div>
              <div class="font-mono text-text-primary">
                <span class="mr-1 text-text-secondary lg:hidden">Samples:</span
                >{{ row.component.samples }}
              </div>
              <div class="leading-5 text-text-muted">
                {{ row.component.note }}
              </div>
              <span
                class="w-fit rounded-md border px-2 py-0.5 font-mono text-[0.62rem] uppercase tracking-[0.08em]"
                :class="referencePackageStatusClass(row.component.status)"
              >
                {{ row.component.status }}
              </span>
            </article>
          </div>
        </div>

        <div
          v-if="referenceTrajectory?.generation?.stages?.length"
          class="px-5 py-7 sm:px-7"
          data-testid="reference-generation-stages"
        >
          <div class="mb-4 flex items-center justify-between gap-3">
            <h4 class="text-sm font-medium text-text-primary">
              Generation stage record
            </h4>
            <span class="font-mono text-[0.64rem] text-text-muted"
              >{{ referenceTrajectory.generation.stages.length }} stages</span
            >
          </div>
          <div
            class="divide-y divide-white/[0.06] border-y border-white/[0.07]"
          >
            <div
              v-for="stage in referenceTrajectory.generation.stages"
              :key="stage.id"
              class="grid gap-1 py-3 sm:grid-cols-[minmax(10rem,0.8fr)_minmax(12rem,1.2fr)] sm:gap-6"
            >
              <div class="text-xs font-medium text-text-primary">
                {{ stage.title }}
              </div>
              <div class="text-xs text-text-muted">
                {{ stage.modern_status }}
              </div>
            </div>
          </div>
        </div>
      </div>

      <div
        v-if="referenceError"
        role="alert"
        class="relative m-5 border-l-2 border-danger bg-danger/[0.07] px-4 py-3 text-xs leading-5 text-danger sm:mx-7"
      >
        {{ referenceError }}
      </div>
    </section>

    <!-- Monte-Carlo dispersion config lives on the simulation page (Stage 4,
         Page41Run) — it is a verification activity needing the full
         vehicle+mission+GNC, not pre-GNC trajectory planning. -->

    <!-- Sandbox Mode (J-MIS.4.3) — per-page "modified from the per-rocket
         recommended_mission baseline" panel, scoped to the `trajectory.*`
         mission section. Self-hides when no baseline is present (safe before the
         Stage 2 layout wires the mission baseline + draftDiff). -->
    <PageDiffPanel page-prefix="trajectory" />

    <WizardFooter :pages="SIMULATION_SCENARIO_PAGES" :can-continue="canContinue" />
  </div>
</template>
